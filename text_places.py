"""Where things are in the opinion on screen.

Justified type threads padding and hyphens through the text, and every one of
them shifts the "line.char" of all that follows.  So what has to be found
again — a paragraph, a star page, one of the opinion's writings — is held by a
mark, which Tk carries along with its text.
"""

from __future__ import annotations

import re
import tkinter as tk
from typing import Optional


class Marks:
    """Marks in *text* that are dropped together."""

    _made = 0

    def __init__(self, text: tk.Text) -> None:
        self._text = text
        self._names: list[str] = []

    def set(self, index: str) -> Optional[str]:
        """A new mark at *index*, which stays before what is typed there."""
        Marks._made += 1
        name = f"__place{Marks._made}"
        try:
            self._text.mark_set(name, index)
            self._text.mark_gravity(name, "left")
        except tk.TclError:
            return None
        self._names.append(name)
        return name

    def drop(self) -> None:
        names, self._names = self._names, []
        for name in names:
            try:
                self._text.mark_unset(name)
            except tk.TclError:
                pass


class TextPlaces:
    """The paragraphs, star pages and writings in *text*, noted as the
    opinion is put into it."""

    def __init__(self, text: tk.Text) -> None:
        self._text = text
        self._marks = Marks(text)
        #: Each star page's mark.
        self.pages: dict[int, str] = {}
        self._blocks: dict[int, str] = {}       # by the block's id
        self._parts: list[tuple[str, str, int]] = []

    def clear(self) -> None:
        """The text is about to be replaced."""
        self._marks.drop()
        self.pages, self._blocks, self._parts = {}, {}, []

    # -- noting them, at the end of the text ------------------------------------

    def begin_block(self, block) -> None:
        if id(block) not in self._blocks:
            mark = self._marks.set("end-1c")
            if mark is not None:
                self._blocks[id(block)] = mark

    def begin_page(self, page: int) -> None:
        if page not in self.pages:
            here = self._text.index("end-1c")
            self.pages[page] = self._marks.set(here) or here

    def add_part(self, start: str, which: int) -> None:
        """The opinion's part number *which* runs from *start* to here.  Its
        end stays before what is put in next, or a part would grow to take in
        the ones after it."""
        ends = self._marks.set(start), self._marks.set("end-1c")
        if None not in ends:
            self._parts.append((*ends, which))

    # -- finding them again -----------------------------------------------------

    def block(self, block) -> Optional[str]:
        """The mark where *block* begins, if it is on screen."""
        return self._blocks.get(id(block))

    def shows(self, address) -> bool:
        """Whether the block of an alignment's *address* is on screen."""
        return address.block_id in self._blocks

    def index(self, address) -> Optional[str]:
        """Where the text is that an alignment's *address* names (see
        opinion_location.TextAddress), or None if it is not on screen."""
        if address is None:
            return None
        block = getattr(address, "block_id", None)
        if block is None:
            start, offset = "1.0", getattr(address, "text_offset", 0)
        else:
            start, offset = (self._blocks.get(block),
                             getattr(address, "block_offset", 0))
            if start is None and block == 0 and not self._blocks:
                start = "1.0"       # a text in one piece
        if start is None:
            return None
        try:
            return self._text.index(f"{start}+{max(0, int(offset or 0))}c")
        except tk.TclError:
            return None

    def parts(self) -> list[tuple[str, str, int]]:
        """Where each part on screen starts and ends, and its number."""
        found = []
        for start, end, which in self._parts:
            try:
                if self._text.compare(start, "<", end):
                    found.append((self._text.index(start),
                                  self._text.index(end), which))
            except tk.TclError:
                continue
        return found


# -- the same place in another copy ----------------------------------------------

def reading_place(text: tk.Text, lines: int = 6) -> tuple[list, float]:
    """Where the reader is in *text*, in a form another copy of the same
    opinion can be searched for: the words opening each of the first few
    lines on screen, from the top one down, and how far down the text the
    view stands.  Words rather than an index, since another source's copy
    lays its headings, notes and page markers out its own way."""
    try:
        fraction = float(text.yview()[0])
        start = text.index("@0,0")
    except tk.TclError:
        return [], 0.0
    runs: list = []
    for _ in range(lines):
        try:
            line = text.get(start, f"{start} lineend")
            start = text.index(f"{start} lineend +1c")
            last = text.compare(start, ">=", "end-1c")
        except tk.TclError:
            break
        words = re.findall(r"[^\W\d_]+", line)[:8]
        if len(words) >= 4:
            runs.append(words)
        if last:
            break
    return runs, fraction


def find_reading_place(text: tk.Text, runs: list,
                       fraction: float = 0.0) -> Optional[str]:
    """The index in *text* where the first of *runs* (see reading_place) to
    be found begins — of several places it is found, the one nearest
    *fraction* of the way down.  Between two of its words anything but a
    letter may stand: punctuation, quotes either way up, a footnote's
    number, a star page."""
    try:
        total = max(1, int(text.index("end-1c").split(".")[0]))
    except tk.TclError:
        return None
    for words in runs:
        pattern = r"\m" + r"\W+(?:\w*\d\w*\W+)*".join(words)
        found: list = []
        index = "1.0"
        try:
            while len(found) < 20:
                hit = text.search(pattern, index, stopindex="end",
                                  regexp=True, nocase=True)
                if not hit:
                    break
                found.append(hit)
                index = f"{hit} +1c"
        except tk.TclError:
            continue
        if found:
            return min(found, key=lambda at: abs(
                int(at.split(".")[0]) / total - fraction))
    return None
