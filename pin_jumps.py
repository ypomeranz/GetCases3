"""Going to the place in the opinion on screen that a pin cite names."""

from __future__ import annotations

import re
import tkinter as tk
from typing import Callable, NamedTuple, Optional

import opinion_location
import pin_cites
from citations import pin_display, split_note_pin
from citing_place import CitingPlace
from latex_output import tk_ix
from opinion_notes import Note, OpinionNotes

_FLASH_MS = 1400
#: An immediate ``see`` on a window not laid out yet does nothing, and the
#: text may still be going up: wait this long, then look again, twice.
_FIRST_LOOK_MS = 200
_NEXT_LOOK_MS = 250
_LOOKS = 3


class PageTracks(NamedTuple):
    """The reporter pages marked in the text on screen.  There can be two
    sets: the star pages the copy prints — for a recent Supreme Court case,
    usually the S. Ct.'s — and the U.S. Reports' as worked out from the
    official scan."""

    #: Each page's mark in the text.
    printed: dict[int, str]
    mapped: dict[int, str]
    #: The citation whose reporter each follows.
    printed_cite: str
    mapped_cite: str
    #: The mapped page each footnote is called on, by the note's id.
    mapped_notes: dict[str, int]

    def of(self, cite: str) -> dict[int, str]:
        """The set to look up a pin in, given with *cite*'s first page: the
        one of its reporter, else whichever there is."""
        wanted = opinion_location.parse_reporter_cite(cite)
        if wanted is not None:
            for pages, copy_cite in ((self.printed, self.printed_cite),
                                     (self.mapped, self.mapped_cite)):
                copy = opinion_location.parse_reporter_cite(copy_cite)
                if (pages and copy
                        and copy.reporter_key == wanted.reporter_key):
                    return pages
        return self.printed or self.mapped


def _note_number(number) -> str:
    return str(number).strip().strip("[]().")


class PinJumps:
    """Jumps in *text*, whose footnotes are *notes*; ``tracks()`` answers its
    pages, and *status* is the line that says where a jump landed."""

    def __init__(self, text: tk.Text, notes: OpinionNotes,
                 status: tk.Variable, tracks: Callable[[], PageTracks]
                 ) -> None:
        self._text = text
        self._notes = notes
        self._status = status
        self._tracks = tracks
        # A (cite, pin) asked for and not reached yet.
        self._pending: Optional[tuple[str, str]] = None
        self._flashing = ""     # the timer that ends the highlight

    def flash(self, start: str, end: str, see: str = "") -> None:
        """Scroll to *start*, or to *see*, and highlight all from *start* to
        *end* for a moment."""
        text = self._text
        if self._flashing:
            text.after_cancel(self._flashing)   # it would end this one early
        text.see(see or start)
        text.tag_remove("jumpflash", "1.0", "end")
        text.tag_add("jumpflash", start, end)
        self._flashing = text.after(
            _FLASH_MS, lambda: text.tag_remove("jumpflash", "1.0", "end"))

    def to_line(self, index: str) -> None:
        """Scroll to *index*, and highlight its line for a moment."""
        self.flash(f"{index} linestart", f"{index} lineend", see=index)

    def to_note(self, side: str, fid: str) -> None:
        """Go to the note *fid* (*side* "fndef"), or to the marker in the
        text that calls it ("fnref")."""
        place = self._notes.marker(side, fid)
        if place:
            self.to_line(place)

    # -- where it cites another case ------------------------------------------

    def to_citing(self, place: CitingPlace, body: Callable[[], str]) -> None:
        """Go to where the opinion cites the case it was opened from, and
        flash the passage; ``body()`` is where the opinion begins, after its
        syllabus.  Of a text that has no such place it stays at the top."""
        text = self._text

        def look() -> None:
            try:
                begins = len(text.get("1.0", body()))
                words = text.get("1.0", "end-1c")
                found = place.find(words, begins)
                if found is None:
                    return
                start, end = (
                    f"{words.count(chr(10), 0, at) + 1}."
                    f"{at - (words.rfind(chr(10), 0, at) + 1)}"
                    for at in found)
                self.flash(start, end)
                self._status.set("Opened where it cites the case you came "
                                 "from.")
            except tk.TclError:
                pass                # the window closed

        text.after(_FIRST_LOOK_MS, look)

    # -- a pin cite -----------------------------------------------------------

    def to_pin(self, cite: str, pin: str) -> None:
        """Go to what *pin*, a page of *cite*'s reporter, names, and flash
        it: the whole page, from its star page to the next, or for "13 n.4"
        the note, which is what that cites, and not the page calling it.

        Remembered until it is reached: the U.S. Reports' pages can come
        later, from the official scan, and :meth:`retry` then goes there."""
        page_text, notes = split_note_pin(pin or "")
        m = re.match(r"\d+", page_text)
        page = int(m.group(0)) if m else None
        if page is None and not notes:
            return
        self._pending = (cite, pin)

        def look(looks_left: int) -> None:
            try:
                tracks = self._tracks()
                pages = tracks.of(cite)
                note = (self._note_range(notes, page, pages, tracks)
                        if notes else None)
            except tk.TclError:
                return
            if note:
                self._reached(*note, f"Jumped to {pin_display(pin)}.")
            elif page in pages:
                self._reached(
                    pages[page], self._page_end(pages[page], pages),
                    # Say where this landed, not that the note was reached.
                    f"Note {notes[0]} not found; jumped to page *{page}."
                    if notes else f"Jumped to page *{page}.")
            elif looks_left:
                self._text.after(_NEXT_LOOK_MS, look, looks_left - 1)
            else:
                self._status.set(
                    f"Note {notes[0]} not found in this text." if notes
                    else f"Page *{page} not marked in this text.")

        self._text.after(_FIRST_LOOK_MS, look, _LOOKS - 1)

    def retry(self) -> None:
        """More pages are marked now: go to the pin that was not reached, if
        there is one."""
        pending, self._pending = self._pending, None
        if pending:
            self.to_pin(*pending)

    def forget(self) -> None:
        """Leave the view where it is: the pin not reached no longer
        matters."""
        self._pending = None

    def _reached(self, start: str, end: str, said: str) -> None:
        self._pending = None
        self.flash(start, end)
        self._status.set(said)

    def _page_end(self, start: str, pages: dict[int, str]) -> str:
        """Where the page beginning at *start* ends: at the next page, or for
        the last at the footnotes, or the end of the text."""
        text = self._text
        later = [text.index(mark) for mark in pages.values()
                 if text.compare(mark, ">", start)]
        if later:
            return min(later, key=tk_ix)
        notes = text.tag_nextrange("fnhead", start)
        return notes[0] if notes else "end-1c"

    def _note_range(self, numbers: list[str], page: Optional[int],
                    pages: dict[int, str], tracks: PageTracks
                    ) -> Optional[tuple[str, str]]:
        """Where the footnote a pin names lies, or None.

        Each writing in a case may number its notes from 1.  Of several with
        the number, it is the one called on *page*, as "13 n.4" says; and
        where none is known to be, the one called nearest that page."""
        text = self._text
        wanted = {_note_number(n) for n in numbers if str(n).strip()}
        found: list[tuple[Note, Optional[int], Optional[str]]] = []
        for note in self._notes.notes:
            if _note_number(note.number) not in wanted:
                continue
            marker = (self._notes.marker("fnref", note.fid) if note.fid
                      else None)
            called_on = note.page
            if pages is tracks.mapped:
                called_on = tracks.mapped_notes.get(note.fid)
                if called_on is None and marker:
                    called_on = pin_cites.page_at(text, pages, marker)
            found.append((note, called_on, marker))
        if not found:
            return None
        if len(found) > 1 and page is not None:
            there = [f for f in found if f[1] == page]
            if not there and pages.get(page):
                line = tk_ix(text.index(pages[page]))[0]
                there = sorted(
                    (f for f in found if f[2]),
                    key=lambda f: abs(tk_ix(text.index(f[2]))[0] - line))
            found = there or found
        note = found[0][0]
        try:
            return text.index(note.start), text.index(note.end)
        except tk.TclError:
            return None
