"""A statute's tables, fitted to the width they are read in: where each
column stands and where its cells' lines break."""

from __future__ import annotations

import heapq


#: How much of the window a table's columns may take before its last begins:
#: past that there is no room left to wrap it in (see _fit_tables).
COLUMNS_SHARE = 0.75
#: A heading longer than this cannot sit over its column, as print wraps it
#: to: it sets no column's width, and its row is set as text.
_HEADING_MAX = 40


def long_heading(cells: list[str]) -> bool:
    return any(len(cell) > _HEADING_MAX for cell in cells[:-1])


def table_limits(rows: list[tuple[bool, list[str]]]) -> list[int]:
    """How long a cell may run in each of a table's columns: half as long
    again as nine in ten of them.  Six long names among the 575 of 29 C.F.R.
    § 1910.1000's Table Z-1 would otherwise push every figure off the screen."""
    data = [cells for head, cells in rows if not head]
    limits: list[int] = []
    for column in range(max((len(cells) for cells in data), default=1) - 1):
        lengths = sorted(len(cells[column]) for cells in data
                         if column < len(cells) - 1)
        typical = lengths[int(len(lengths) * 0.9)] if lengths else 0
        limits.append(max(typical * 3 // 2, 12))
    return limits


def table_lines(cells: list[str], limits: list[int]) -> list[list[str]]:
    """The lines a row is set on: one, unless a cell runs past its column's
    limit.  That one ends a line, and the rest of the row follows on the next,
    each cell still in its column."""
    for column, limit in enumerate(limits):
        if column < len(cells) - 1 and len(cells[column]) > limit:
            rest = [""] * (column + 1) + cells[column + 1:]
            return [cells[:column + 1], *table_lines(rest, limits)]
    return [cells]


def table_stops(rows: list[tuple[bool, list[str]]], measure, start: int,
                gap: int = 18) -> list[int]:
    """Where a table's columns after the first begin, in pixels from the
    left: each past the widest cell of the one before.  *rows* holds (heading?,
    cells) per row, and *measure* gives a cell's width.

    A row's last cell has no column to clear, a heading may run on across the
    empty cells after it, spanning them, and a long one is left out (see
    _HEADING_MAX).  Only a column's longest few cells are measured, a
    table running to thousands of rows."""
    rows = [(head, cells) for head, cells in rows
            if not (head and long_heading(cells))]
    stops: list[int] = []
    edge = start
    for column in range(max((len(cells) for _head, cells in rows), default=1)
                        - 1):
        widest = heapq.nlargest(3, (
            cells[column] for head, cells in rows
            if column < len(cells) - 1 and (cells[column + 1] or not head)
        ), key=len)
        edge += max(map(measure, widest), default=0) + gap
        stops.append(edge)
    return stops
