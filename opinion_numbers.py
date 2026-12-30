"""The numbers CourtListener has a case's opinions by, at hand offline.

Its searches for the cases citing one go by them, and learning them takes one
of the requests an account is allowed, for a case whose text and record came
from elsewhere.
``opinion_numbers.tsv.gz`` (built by ``tools/build_opinion_numbers.py``) gives
them for the cases the app's indexes list.  A line is a volume: the reporter
(citations.reporter_key), the volume, and for each case its page, counted from
the last one's, and its numbers, each counted from the one before.
"""

from __future__ import annotations

import functools
import gzip
import os
import re
import sys
from typing import Optional

from citations import reporter_key

FILENAME = "opinion_numbers.tsv.gz"
_CITE_RE = re.compile(r"\s*(\d{1,4}) (\D.*?) (\d{1,5})\s*")


def key_of(cite: str) -> "Optional[tuple[str, str, str]]":
    """``(reporter, volume, page)`` of a citation, or None if it is none."""
    m = _CITE_RE.fullmatch(cite or "")
    reporter = reporter_key(m.group(2)) if m else ""
    return (reporter, m.group(1), m.group(3)) if reporter else None


def written(volumes: dict) -> str:
    """The file's text: *volumes* are ``{(reporter, volume): {page:
    numbers}}``."""
    lines, last = [], 0
    for (reporter, volume), pages in sorted(volumes.items()):
        cases, before = [], 0
        for page, numbers in sorted(pages.items()):
            steps = []
            for number in numbers:
                steps.append(str(number - last))
                last = number
            cases.append(f"{page - before}:{','.join(steps)}")
            before = page
        # Each volume can be read alone.
        last = 0
        lines.append(f"{reporter}\t{volume}\t{' '.join(cases)}\n")
    return "".join(lines)


def line_starting(filename: str, start: str) -> str:
    """The first line of one of the app's lists to begin with *start*, or
    "" where none does or the list is not there."""
    base = getattr(sys, "_MEIPASS", "") or os.path.dirname(
        os.path.abspath(__file__))
    try:
        with gzip.open(os.path.join(base, filename), "rt",
                       encoding="ascii") as lines:
            return next((line.rstrip("\n") for line in lines
                         if line.startswith(start)), "")
    except (OSError, EOFError, ValueError) as exc:
        print(f"[lists] {filename}: {exc}")
        return ""


@functools.lru_cache(maxsize=16)
def _volume(reporter: str, volume: str) -> "dict[int, tuple[int, ...]]":
    """The cases of a volume, by page."""
    start = f"{reporter}\t{volume}\t"
    pages, page, last = {}, 0, 0
    for case in line_starting(FILENAME, start)[len(start):].split():
        step, _, steps = case.partition(":")
        page += int(step)
        numbers = []
        for more in steps.split(","):
            last += int(more)
            numbers.append(last)
        pages[page] = tuple(numbers)
    return pages


def opinion_numbers(cites) -> "tuple[int, ...]":
    """CourtListener's numbers for the opinions of the case *cites* are of,
    or () where they are not known."""
    for cite in cites:
        key = key_of(str(cite))
        if key:
            numbers = _volume(key[0], key[1]).get(int(key[2]))
            if numbers:
                return numbers
    return ()
