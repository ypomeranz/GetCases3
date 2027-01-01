"""The pages a passage of the opinion on screen is cited to (Bluebook rule
3.2).

Three sets of pages may run through an opinion: the star pages its own text
prints (:class:`StarPages`), the U.S. Reports' pages worked out from the scan
beside it (:class:`ScanPages`), and, before a report has given it any, those of
the Supreme Court's slip opinion (:class:`SlipPages`).  Each says what page a
passage is on; :func:`pin_cite` puts the footnotes in a passage to that.
"""

from __future__ import annotations

import re
import tkinter as tk
from typing import Optional

from citations import starred_page
from latex_output import tk_ix
from opinion_notes import Note, OpinionNotes
from pin_numbers import (
    PARAGRAPH_MARK_RE,
    first_page,
    first_page_cited,
    page_range,
    paragraph_range,
    with_notes,
)


def page_at(text: tk.Text, marks: dict[int, str],
            index: str) -> Optional[int]:
    """The page *index* is on, where *marks* gives the mark each page begins
    at: the last to begin by then, or the first of all for what comes before
    any."""
    before, after = [], []
    for page, mark in marks.items():
        try:
            began = text.compare(mark, "<=", index)
            (before if began else after).append(
                (tk_ix(text.index(mark)), page))
        except tk.TclError:
            continue
    if before:
        return max(before)[1]
    return min(after)[1] if after else None


class StarPages:
    """The star pages printed in *text*, for a case cited as *bb* says.
    *begins_on* is the page in effect where the text on screen begins, when
    that is one part of the opinion by itself."""

    def __init__(self, text: tk.Text, bb: dict,
                 begins_on: Optional[int] = None) -> None:
        self._text = text
        self._bb = bb
        self._begins_on = begins_on
        self.first = first_page_cited(bb)

    def note_page(self, note: Note) -> Optional[int]:
        return note.page

    def pin(self, start: str, end: str) -> Optional[str]:
        """The pages from *start* to *end*, or the paragraphs, for a court
        whose opinions are cited by paragraph."""
        text = self._text
        if self._bb.get("pin_kind") == "paragraph":
            return self._paragraphs(start, end)
        page, marker = None, text.tag_prevrange("pagenum", start)
        while marker and page is None:      # past a second report's
            page = self._number(marker)
            marker = text.tag_prevrange("pagenum", marker[0])
        if page is None:
            page = self._begins_on
        if page is None:
            page = self.first
        if page is None:
            return None
        last = page
        while True:
            marker = text.tag_nextrange("pagenum", start, end)
            if not marker:
                return page_range(page, last)
            number = self._number(marker)
            if number is not None:
                last = number
            start = marker[1]

    def _number(self, marker: tuple) -> Optional[int]:
        return starred_page(self._text.get(*marker))

    def _paragraphs(self, start: str, end: str) -> Optional[str]:
        """The paragraph numbers a public-domain opinion prints.  Never a
        reporter's page in their place, where the jurisdiction wants
        paragraphs."""
        before = self._text.get("1.0", start)
        passed = PARAGRAPH_MARK_RE.findall(before)
        through = PARAGRAPH_MARK_RE.findall(
            before + self._text.get(start, end))
        if not through:
            return None
        return paragraph_range(int(passed[-1] if passed else through[0]),
                               int(through[-1]))


class ScanPages:
    """The pages of the report cited *cite*, each beginning in *text* at the
    mark *marks* gives; *notes* is the page each note is called on."""

    def __init__(self, text: tk.Text, cite: str, marks: dict[int, str],
                 notes: dict[str, int]) -> None:
        self._text = text
        self._marks = marks
        self._notes = notes
        self.cite = cite
        self.first = first_page(cite)

    def note_page(self, note: Note) -> Optional[int]:
        return self._notes.get(note.fid)

    def pin(self, start: str, end: str) -> Optional[str]:
        """The pages from *start* to *end*."""
        text = self._text
        page = page_at(text, self._marks, start)
        if page is None:
            page = self.first
        if page is None:
            return None
        begun = []
        for number, mark in self._marks.items():
            try:
                if text.compare(mark, ">", start) and text.compare(
                        mark, "<", end):
                    begun.append((tk_ix(text.index(mark)), number))
            except tk.TclError:
                continue
        begun.sort(key=lambda at: at[0])
        return page_range(page, begun[-1][1] if begun else page)


class SlipPages:
    """The pages of a slip opinion, which are cited until a report numbers it
    ("slip op. at 5").  *starts* are the mark in *text* each page begins at
    and the page (see slip_opinion.SlipPage), in the order they come: the
    syllabus and every opinion are numbered from 1, so a number alone does not
    say which page is meant.  ``called_at(note)`` answers where in the text a
    note is called."""

    #: The page a note is put on when the text does not say where it is called.
    first = None

    def __init__(self, text: tk.Text, starts: list, called_at) -> None:
        self._text = text
        self._starts = starts
        self._called_at = called_at

    def page_at(self, index: str):
        """The page *index* is on: the last to begin by then, or the first of
        all for what comes before any."""
        found = self._starts[0][1] if self._starts else None
        for mark, page in self._starts:
            try:
                if self._text.compare(mark, ">", index):
                    break
            except tk.TclError:
                continue
            found = page
        return found

    def note_page(self, note: Note) -> Optional[int]:
        called = self._called_at(note)
        page = called and self.page_at(called)
        return page.number if page else None

    def pin(self, start: str, end: str) -> Optional[str]:
        """The pages from *start* to *end*, as far as the opinion that it
        begins in goes."""
        first = last = self.page_at(start)
        if first is None:
            return None
        for mark, page in self._starts:
            try:
                begun = (self._text.compare(mark, ">", start)
                         and self._text.compare(mark, "<", end))
            except tk.TclError:
                continue
            if begun and page.run == first.run:
                last = page
        return page_range(first.number, last.number)


def pin_cite(text: tk.Text, notes: OpinionNotes, pages,
             start: str, end: str) -> Optional[str]:
    """The pin for the passage of *text* from *start* to *end*, by *pages*, one
    of the classes above: "12", or for what is in a
    footnote "12 n.4", and "12 & n.4" for text and a note on the one page
    (rule 3.2(b))."""
    quoted = notes.within(start, end)
    if not quoted:
        return pages.pin(start, end)

    cited = []
    for note in quoted:
        page = pages.note_page(note)
        cited.append((page if page is not None else pages.first, note.number))
    first_note = quoted[0].start
    before = (text.compare(start, "<", first_note)
              and text.get(start, first_note).strip())
    return with_notes(pages.pin(start, first_note) if before else None, cited)
