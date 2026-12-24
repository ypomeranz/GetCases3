"""The footnotes of the opinion on screen: where each stands in the text, and
where the marker that calls it is."""

from __future__ import annotations

import tkinter as tk
from typing import NamedTuple, Optional


class Note(NamedTuple):
    """A footnote as rendered."""

    # Its text lies between these: marks, which move with the text.
    start: str
    end: str
    number: str
    #: The page it is called on, where the opinion's star pages say.
    page: Optional[int]
    #: The id its marker's links carry, or "".  Separate writings in one
    #: report each number their notes from 1, so the number alone won't do.
    fid: str = ""


class OpinionNotes:
    """The footnotes in *text*.  *links* is the window's table of links,
    each tag's ``(kind, value)`` action.

    What is noted here has to survive justification.  Padding spaces and soft
    hyphens are put into the text every time the window is resized, which
    shifts every index after them — so a place noted while rendering is
    somewhere else by the time it is used.  Tags and marks both move with the
    characters around them, and are used instead: a marker's own link tag
    finds it, and a pair of marks brackets a note."""

    def __init__(self, text: tk.Text, links: dict) -> None:
        self._text = text
        self._links = links
        self._serial = 0        # keeps the marks' names apart
        self._open: Optional[Note] = None
        #: Every note, in the order rendered.
        self.notes: list[Note] = []
        #: Each note's own words by its id, for the tip over its marker.
        self.words: dict[str, str] = {}
        #: The page each note is called on, by its id.
        self.pages: dict[str, Optional[int]] = {}
        # Where each marker was rendered: the one in the text and the one
        # heading its note, by the note's id.
        self._placed: dict[str, dict[str, str]] = {"fnref": {}, "fndef": {}}

    def clear(self) -> None:
        """Forget them all, before the text is laid out afresh."""
        for note in self.notes:
            for mark in (note.start, note.end):
                try:
                    self._text.mark_unset(mark)
                except tk.TclError:
                    pass
        self.notes, self._open = [], None
        self.words.clear()
        self.pages.clear()
        for placed in self._placed.values():
            placed.clear()

    # -- as they are rendered -------------------------------------------------

    def called(self, fid: str, page: Optional[int]) -> None:
        """The text calls the note *fid* on *page*: the page a Bluebook "n.4"
        pin gives, and so the first, for a note called twice."""
        self.pages.setdefault(fid, page)
        self._placed["fnref"].setdefault(fid, self._text.index("end-1c"))

    def headed(self, fid: str) -> None:
        """The number heading the note *fid* comes next."""
        self._placed["fndef"][fid] = self._text.index("end-1c")

    def begin(self, number: str, fid: str = "") -> None:
        """A note begins at the end of the text, ending any before it."""
        self.finish()
        self._open = Note(self._mark("start"), "", number,
                          self.pages.get(fid), fid)

    def finish(self) -> None:
        """The note begun last ends at the end of the text."""
        if self._open is not None:
            self.notes.append(self._open._replace(end=self._mark("end")))
            self._open = None

    def _mark(self, side: str) -> str:
        """A mark at the end of the text, for one *side* of a note.

        Both sides have left gravity.  A finished note ends just where the
        next part of the opinion is then put in, and with right gravity it
        would grow to take in the concurrence or dissent that follows."""
        name = f"__note_{side}_{self._serial}"
        self._serial += 1
        self._text.mark_set(name, "end-1c")
        self._text.mark_gravity(name, "left")
        return name

    # -- finding them again ---------------------------------------------------

    def links(self) -> dict[str, tuple[str, str]]:
        """The links that join a marker and its note, by their tags."""
        return {tag: action for tag, action in self._links.items()
                if action[0] in ("fnref", "fndef")}

    def marker(self, side: str, fid: str) -> Optional[str]:
        """Where a note's marker is now: the one in the text (*side* "fnref")
        or the number heading the note ("fndef").  It is found by its link's
        tag; by where it was rendered, only if it was never a link."""
        for tag, action in self.links().items():
            if action == (side, fid):
                try:
                    ranges = self._text.tag_ranges(tag)
                except tk.TclError:     # the window has closed
                    return None
                if ranges:
                    return str(ranges[0])
        return self._placed[side].get(fid)

    def within(self, start: str, end: str) -> list[Note]:
        """The notes any of whose text lies between *start* and *end*."""
        compare = self._text.compare
        return [note for note in self.notes
                if compare(note.start, "<", end)
                and compare(note.end, ">", start)]

    def left_out(self, start: str, end: str) -> tuple[set[str], int]:
        """The markers a quotation of the text from *start* to *end* leaves
        out, as their tags, and how many notes those call.  A note whose own
        text is quoted too is not left out; nor is one called from inside a
        note."""
        compare = self._text.compare
        tags: set[str] = set()
        fids: set[str] = set()
        for tag, (side, fid) in self.links().items():
            if side != "fnref":
                continue
            ranges = [str(at) for at in self._text.tag_ranges(tag)]
            for first, last in zip(ranges[::2], ranges[1::2]):
                if not (compare(first, "<", end)
                        and compare(last, ">", start)):
                    continue
                if any(compare(first, ">=", note.start)
                       and compare(first, "<", note.end)
                       for note in self.notes):
                    continue
                head = self.marker("fndef", fid)
                if (head and compare(head, ">=", start)
                        and compare(head, "<", end)):
                    continue
                tags.add(tag)
                fids.add(fid)
        return tags, len(fids)
