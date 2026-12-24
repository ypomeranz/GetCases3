"""The side panel's outline: an opinion's parts and the headings in them."""

from __future__ import annotations

import re
import tkinter as tk
from typing import Callable, Optional

from latex_output import BARE_HEADING_RE, tk_ix
from side_panel import SidePanel

_PART_STYLES = {"majority": "olmaj", "concurrence": "olconc",
                "dissent": "oldiss"}
_LONGEST_LABEL = 110


def heading_level(line: str, tag: str) -> Optional[int]:
    """How deep in the outline a line tagged *tag* — "heading" or "center" —
    belongs, or None when it isn't a heading (a caption line, a "* * *"
    divider…).  Headings nest roman → letter → number, the way Supreme Court
    opinions subdivide (II → A → 1); level 0 is a part's own."""
    def depth(marker: str) -> int:
        if marker.isdigit():
            return 3
        if len(marker) == 1 and marker not in "IVX":
            return 2  # a lettered subsection ("A"), not a roman numeral
        return 1
    if not line:
        return None
    if tag == "heading":
        if len(line) > 80:
            return None  # a paragraph that merely carries the tag
        m = re.match(r"([IVXLCDM]+|[A-Z]|\d{1,2})[.)]\s+\S", line)
        return depth(m.group(1)) if m else 1
    # Centered lines: only the bare section markers count ("II", "A.").
    if not BARE_HEADING_RE.match(line):
        return None
    lead = re.match(r"[IVXLCDM]+|[A-Z]|\d{1,2}", line)
    return depth(lead.group(0)) if lead else 1


def outline_of(text: tk.Text, parts: list) -> list[tuple[int, str, str, str]]:
    """The outline of the opinion in *text*, in document order: ``(level,
    panel style, words, where it is)``.  *parts* are ``(where it begins, its
    kind, its label)``."""
    entries: list[tuple[tuple[int, int], int, str, str, str]] = []
    for start, kind, label in parts:
        label = re.sub(r"\s+", " ", label or "").strip() or "Part"
        if len(label) > _LONGEST_LABEL:
            label = label[:_LONGEST_LABEL - 3] + "…"
        entries.append((tk_ix(start), 0, _PART_STYLES.get(kind, "olpart"),
                        label, start))
    for tag in ("heading", "center"):
        ranges = text.tag_ranges(tag)
        for start, end in zip(map(str, ranges[::2]), map(str, ranges[1::2])):
            offset = 0  # adjacent blocks share one tag range; walk its lines
            for line in text.get(start, end).split("\n"):
                words = re.sub(r"^(?:\*\d+\s*)+", "", line).strip()
                level = heading_level(words, tag)
                if level is not None:
                    at = text.index(f"{start}+{offset}c")
                    entries.append((tk_ix(at), level, "", words, at))
                offset += len(line) + 1
    entries.sort(key=lambda entry: entry[0])
    return [entry[1:] for entry in entries]


class OutlineView:
    """The outline of the opinion in *text*, each entry a link to its place.
    ``parts()`` answers the parts on screen, as :func:`outline_of` takes them,
    and ``jump(index)`` marks the line there for a moment."""

    def __init__(self, panel: SidePanel, text: tk.Text, parts: Callable,
                 jump: Callable[[str], None]) -> None:
        self._panel = panel
        self._text = text
        self._parts = parts
        self._jump = jump

    def show(self) -> None:
        # Read afresh each time: the places go stale whenever the text is
        # rebuilt.
        entries = outline_of(self._text, self._parts())
        lines: list[tuple] = [
            ("lbl", "Detected outline — click to jump." if entries
             else "No outline detected in this opinion.")]
        for level, style, words, at in entries:
            lines.append((style, "   " * level + words,
                          lambda at=at: self._go_to(at)))
        self._panel.show("Outline", lines)

    def _go_to(self, at: str) -> None:
        """Bring *at* to the top of the opinion, and mark its line."""
        try:
            self._text.yview(at)
        except tk.TclError:
            return
        self._jump(at)
