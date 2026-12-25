"""The scan's places in the opinion on screen, and the text's in the scan.

Once an opinion has been matched to its official scan (see scan_reading) the
scan's pages can be marked in the text — a recent Supreme Court case's U.S.
Reports pages are found no other way — and the text and the scan can each be
opened at the place the other was at.
"""

from __future__ import annotations

import tkinter as tk
from typing import Callable, Optional

import opinion_location
import pin_cites
from citations import find_case_citation
from cite_forms import US_CITE_RE
from latex_output import tk_ix
from opinion_citation import OpinionCitation
from opinion_notes import OpinionNotes
from pin_jumps import PageTracks
from text_places import Marks, TextPlaces


def _address(found):
    """The place in the text a map's anchor or page boundary is at."""
    return getattr(found, "address", found)


def can_navigate(location_map) -> bool:
    """Whether the match is good enough to go from the text to the scan by:
    a few passages found by coincidence are not."""
    return bool(getattr(location_map, "navigation_ready", False))


class ScanPlaces:
    """The places of the scan on show in *text*."""

    def __init__(self, text: tk.Text, places: TextPlaces,
                 notes: OpinionNotes, citation: OpinionCitation, *,
                 map_for: Callable, saved: Callable,
                 part: Callable[[], Optional[int]],
                 justifier, margins, jumps) -> None:
        """``map_for(url)`` answers how the copy of the opinion on screen
        lies on the scan at *url*, or on the one on show for "".  ``saved()``
        is the map made of the pages saved with the opinion, if any;
        ``part()`` the one part of it being read by itself, if one is."""
        self._text = text
        self._places = places
        self._notes = notes
        self._citation = citation
        self._map_for = map_for
        self._saved = saved
        self._part = part
        self._justifier = justifier
        self._margins = margins
        self._jumps = jumps
        self._marks = Marks(text)
        self._anchors: list[tuple[str, object]] = []
        #: The U.S. Reports pages found from the scan: each one's mark, the
        #: page each footnote is called on, and the citation they are of.
        self.pages: dict[int, str] = {}
        self._note_pages: dict[str, int] = {}
        self._cite = ""
        #: A slip opinion's pages instead: where each begins, and the page
        #: (see pin_cites.SlipPages).
        self.slip_pages: list[tuple[str, object]] = []
        self._map = None        # what they came from
        # Going to the scan: whether the place has been taken down, and it.
        self._leaving = False
        self._left_at: Optional[tuple] = None
        # Coming to the text: the place to open at, once it is on screen, and
        # a place in the scan to be found when the two have been matched.
        self.arrive_at = None
        self._wanted: Optional[tuple] = None

    # -- the pages, marked in the text ------------------------------------------

    def clear(self) -> None:
        self._marks.drop()
        self._anchors, self.pages, self._note_pages = [], {}, {}
        self._cite, self._map, self.slip_pages = "", None, []

    def install(self) -> None:
        """Mark the scan's places in the text as it now stands."""
        self.clear()
        found = self._map_for("") or self._saved()
        if found is not None:
            # An alignment addresses the text as it was written, so the
            # padding of justified type comes out while places are looked up.
            self._justifier.clear()
            for anchor in getattr(found, "anchors", ()) or ():
                mark = self._mark(_address(anchor))
                if mark is not None:
                    self._anchors.append((mark, anchor))
            # The pages need not come from the same map.  A match can be good
            # enough to go between the text and the scan by and still too
            # coarse to pin-cite from; then the pages saved with the opinion
            # are the better answer.
            pages = found
            if not self._gives_us_pages(pages):
                pages = self._saved() or found
            if self._gives_us_pages(pages):
                self._mark_pages(pages)
            elif getattr(found, "pages_ready", False):
                self._mark_slip_pages(found)
            self._map = pages
            self._justifier.schedule()
        self._margins.redraw_soon()
        # A pin cite followed into this window may have been waiting for
        # these pages, and a switch from the scan for the two to be matched.
        self._jumps.retry()
        self._retry_wanted()

    def _mark(self, address) -> Optional[str]:
        index = self._places.index(address)
        return None if index is None else self._marks.set(index)

    def _mark_pages(self, found) -> None:
        self._cite = str(found.copy_cite)
        if self._part() is not None:
            self._mark_first_page(found)
        for boundary in getattr(found, "boundaries", ()) or ():
            page = getattr(boundary, "reporter_page", None)
            mark = page and self._mark(_address(boundary))
            if mark:
                self.pages.setdefault(int(page), mark)
        # A footnote is on the page its reference is on, not the one its
        # words are set on here.
        for fid in {note.fid for note in self._notes.notes if note.fid}:
            called = self._notes.marker("fnref", fid)
            page = called and pin_cites.page_at(self._text, self.pages,
                                                called)
            if page is not None:
                self._note_pages[fid] = page

    def _mark_slip_pages(self, found) -> None:
        slip = getattr(found, "slip_pages", ())
        for boundary in sorted(found.boundaries if slip else (),
                               key=lambda each: each.pdf_page):
            mark = self._mark(_address(boundary))
            if mark:
                self.slip_pages.append((mark, slip[boundary.pdf_page]))

    def _mark_first_page(self, found) -> None:
        """Note the page the one part on screen begins on: it can begin
        halfway through a page whose boundary is in the part before it."""
        for run in getattr(found.source, "runs", ()) or ():
            address = getattr(run, "address", None)
            if (address is not None and address.part_index == self._part()
                    and not address.footnote and self._places.shows(address)):
                page = found.reporter_page(address)
                mark = None if page is None else self._mark(address)
                if mark is not None:
                    self.pages.setdefault(int(page), mark)
                return

    def _gives_us_pages(self, found) -> bool:
        """Whether *found* has U.S. Reports pages the text does not print."""
        cite = str(getattr(found, "copy_cite", "") or "")
        if not (getattr(found, "copy_ready", False)
                and US_CITE_RE.search(cite)):
            return False
        printed = opinion_location.parse_reporter_cite(self._citation.cite)
        return not (self._places.pages and printed is not None
                    and printed.reporter_key == "us")

    def _cited_to_us(self) -> bool:
        """Whether a passage is to be cited to these pages.  A citation the
        reader wrote stands: its pins are these only if it names the same
        report, or an S. Ct. pin would be put to a U.S. citation."""
        if not self._cite:
            return False
        edited = self._citation.edited
        if not edited:
            return True
        named, ours = (opinion_location.parse_reporter_cite(cite)
                       for cite in (edited, self._cite))
        return bool(named and ours and named.reporter_key == "us"
                    and (named.volume, named.page) == (ours.volume, ours.page))

    def cited_pages(self) -> Optional[pin_cites.ScanPages]:
        """The pages to cite the text on screen to, if they are the scan's:
        a quotation is cited in the pagination shown beside it."""
        if not self._cited_to_us():
            return None
        return pin_cites.ScanPages(self._text, self._cite, self.pages,
                                   self._note_pages)

    def cited_slip_pages(self) -> Optional[pin_cites.SlipPages]:
        """The slip opinion's pages, for a passage of a text that no report
        has given any to be cited by.  Not where the U.S. Reports have the
        case, or where the reader has written a report into the citation:
        their pages are other ones."""
        if (not self.slip_pages
                or US_CITE_RE.search(self._citation.facts.get("cite") or "")
                or find_case_citation(self._citation.edited,
                                      permissive=True)):
            return None
        return pin_cites.SlipPages(
            self._text, self.slip_pages,
            lambda note: self._notes.marker("fnref", note.fid))

    def numbered(self, *, reported: bool = False) -> list[tuple[int, str]]:
        """The scan's page numbers and the marks they begin at, to be shown
        beside the text.  A slip opinion's are not, where the text is
        *reported*, with a report's own pages to be cited by."""
        if self.pages or reported:
            return list(self.pages.items())
        return [(page.number, mark) for mark, page in self.slip_pages]

    def tracks(self) -> PageTracks:
        """The reporter pages marked in the text, for a pin cite to go to."""
        return PageTracks(
            printed=self._places.pages, printed_cite=self._citation.cite,
            mapped=self.pages, mapped_cite=self._cite,
            mapped_notes=self._note_pages)

    # -- from the text to the scan ----------------------------------------------

    def leave(self, url: str = "") -> None:
        """The scan at *url* has been asked for: take down where in it the
        text is being read.  A match that is ready only later does not move
        the scan once it is up."""
        self._leaving, self._left_at = True, None
        location_map = self._map_for(url)
        if not (can_navigate(location_map) and self._anchors):
            return
        try:
            top = self._text.index("@0,0")
            placed = [(tk_ix(self._text.index(mark)), anchor)
                      for mark, anchor in self._anchors]
        except tk.TclError:
            return
        before = [each for each in placed if each[0] <= tk_ix(top)]
        nearest = (max(before, key=lambda each: each[0]) if before
                   else min(placed, key=lambda each: each[0]))[1]
        address = _address(nearest)
        if address is None:
            address = getattr(nearest, "source_offset", None)
        found = location_map.pdf_location(address)
        if found is not None:
            self._left_at = int(found.pdf_page), (
                None if found.y_pt is None else float(found.y_pt))

    def left_at(self, url: str) -> Optional[tuple]:
        """The page of the scan at *url*, and the height on it, to open at."""
        if not self._leaving:
            self.leave(url)
        place, self._left_at, self._leaving = self._left_at, None, False
        return place

    # -- from the scan to the text ----------------------------------------------

    def text_at(self, url: str, viewport):
        """The place in the text of *viewport*, a page of the scan at *url*
        and a height on it; None if the match does not tell."""
        location_map = self._map_for(url)
        if viewport is None or not can_navigate(location_map):
            return None
        found = location_map.text_location(*viewport)
        return _address(found) if found else None

    def show_text_at(self, url: str, viewport) -> None:
        """Scroll the text to where the scan at *url* is open.

        Matching the two takes a moment, and this can easily be asked first.
        It is then done when they are matched — unless the reader has
        scrolled meanwhile: moving the page under someone who has begun to
        read is worse than not moving it at all."""
        self.forget()
        if viewport is None or self._go_to(url, viewport):
            return
        try:
            self._wanted = url, viewport, self._text.yview()[0]
        except tk.TclError:
            pass

    def _go_to(self, url: str, viewport) -> bool:
        address = self.text_at(url, viewport)
        if address is None:
            return False
        self.arrive_at = address
        self.arrive()
        return True

    def _retry_wanted(self) -> None:
        if self._wanted is None:
            return
        url, viewport, resting = self._wanted
        try:
            moved = abs(self._text.yview()[0] - resting) > 0.001
        except tk.TclError:
            return
        if moved or self._go_to(url, viewport):
            self.forget()

    def forget(self) -> None:
        """The text is no longer to be scrolled to the scan's place."""
        self._wanted = None

    def arrive(self) -> None:
        """Scroll to the place the text was to open at, if there is one."""
        address, self.arrive_at = self.arrive_at, None
        index = self._places.index(address)
        if index is None:
            return
        # Marked apart from the pages: those may be found afresh, and their
        # marks dropped, before the text is laid out and can be scrolled.
        marks = Marks(self._text)
        mark = marks.set(index)
        if mark is None:
            return

        def scroll(tries: int = 2) -> None:
            try:
                self._text.see(mark)
                self._text.yview(mark)
                self._margins.text_scrolled()
            except tk.TclError:
                if tries > 1:
                    self._text.after(100, scroll, tries - 1)
                    return
            marks.drop()

        self._text.after_idle(scroll)
