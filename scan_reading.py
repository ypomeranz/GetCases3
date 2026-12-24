"""What a case's scan says: its words, its citations and its parts.

:func:`read_scan` is the one reading every PDF window makes of a scan, on a
worker thread.  :class:`ScanReadings` keeps the readings of one case's scans
for a reader, and matches each to the text the reader shows, so that either
can be opened at the place the other was at.
"""

from __future__ import annotations

import threading
import urllib.parse
from dataclasses import replace
from typing import Callable, Optional

import opinion_location
import slip_opinion
from load_watch import yield_to_ui
from pdf_text import (
    citation_links_from_visible_pdf_text,
    extract_pdf_text_and_style,
)
from text_links import federal_constitution_only_pages


def read_scan(data: bytes, url: str = "", *, state_court: bool = False,
              is_case: bool = True, pause: Optional[Callable] = None) -> dict:
    """The scan's ``pages`` and ``italics`` (see extract_pdf_text_and_style),
    the citation ``links`` on them, the ``quiet`` pages whose links are not
    to be coloured, and the ``sections`` the opinion divides into.  What
    cannot be read is left empty.

    A *state_court*'s "Article I, § 7" is its own constitution's, so it is
    not linked to the federal one.  A document that is not a case has only
    its text read.  *pause* is called between pages."""
    read = {"url": url, "pages": [], "italics": [], "links": {},
            "quiet": set(), "sections": []}
    try:
        read["pages"], read["italics"] = extract_pdf_text_and_style(
            data, between_pages=pause)
    except Exception as exc:
        print(f"[scan] reading the text failed: {exc}")
    pages = read["pages"]
    if not is_case or not any(pages or []):
        return read
    if pause is not None:
        pause()
    try:
        links, read["quiet"] = citation_links_from_visible_pdf_text(
            data, pages, read["italics"], between_pages=pause)
        read["links"] = (federal_constitution_only_pages(links)
                         if state_court else links)
    except Exception as exc:
        print(f"[scan] finding the citations failed: {exc}")
    try:
        read["sections"] = slip_opinion.detect_sections(
            pages, between_pages=pause)
    except Exception as exc:
        print(f"[scan] finding the parts failed: {exc}")
    return read


def cite_printed_on(pages: list) -> str:
    """The U.S. Reports citation the pages give themselves, or "".  A
    preliminary print carries it in its running heads precisely so that it
    can be cited before the bound volume exists, and an opinion published
    only as one has its citation nowhere else yet."""
    if not any(pages or []):
        return ""
    try:
        return opinion_location.us_reports_cite_from_pdf(pages) or ""
    except Exception as exc:
        print(f"[scan] reading the printed citation failed: {exc}")
        return ""


def same_file(one: str, other: str) -> bool:
    """Whether two addresses are one file's, whatever is asked of it."""
    return bare_url(one) == bare_url(other)


def bare_url(url: str) -> str:
    try:
        parsed = urllib.parse.urlsplit(url or "")
    except ValueError:
        return url or ""
    return (f"{parsed.scheme.lower()}://{parsed.netloc.lower()}"
            f"{parsed.path}")


def align(sources: dict, reading: dict) -> dict:
    """Each of *sources*, the text of a copy of the opinion by its mode,
    matched to the pages of the scan as *reading* has them, with the
    ``pdf_cite`` that cites it."""
    pages, pdf_cite = reading["pages"], reading["pdf_cite"]
    scanned = opinion_location.parse_reporter_cite(pdf_cite)
    is_us = scanned is not None and scanned.reporter_key == "us"
    maps = {}
    # One the U.S. Reports have numbered is cited by their pages.
    slip = () if is_us else slip_opinion.slip_pages(
        pages, reading.get("sections") or [])
    for mode, source in sources.items():
        try:
            found = opinion_location.align_opinion_locations(
                source, pages, pdf_cite=pdf_cite,
                # The reporter this copy's own pages follow, read when the
                # source was built.
                native_cite=getattr(source, "native_cite", ""),
                us_cite=pdf_cite if is_us else "",
                between_pages=yield_to_ui)
            maps[mode] = (replace(found, slip_pages=slip) if slip
                          else found)
        except Exception as exc:
            print(f"[scan] matching the {mode} text failed: {exc}")
    return maps


class ScanReadings:
    """The readings of one case's scans, each made once."""

    def __init__(self, post: Callable, *, sources: Callable[[], dict],
                 cite_of: Callable[[str], str],
                 state_court: Callable[[], bool],
                 shown_url: Callable[[], str],
                 aligned: Callable[[dict, bool], None]) -> None:
        """*post* runs a function on the window's own thread.  ``sources()``
        are the copies of the text to match a scan to, by mode; ``cite_of``
        is the report the scan at an address is of.  ``aligned(maps, shown)``
        hears of maps that are ready, and whether the scan is the one on
        show."""
        self._post = post
        self._sources = sources
        self._cite_of = cite_of
        self._state_court = state_court
        self._shown_url = shown_url
        self._aligned = aligned
        self._read: dict[tuple, dict] = {}
        self._keys: dict[str, tuple] = {}       # by address
        self._waiting: dict[tuple, list] = {}   # …and being read
        self._aligning: set[tuple[tuple, str]] = set()
        self._shown: Optional[tuple] = None

    @staticmethod
    def _key(data: bytes, url: str) -> tuple:
        # The address alone is normally stable; the size and first bytes tell
        # a revised file at the same one, without hashing several megabytes.
        return url or "", len(data), bytes(data[:32])

    def take(self, data: bytes, url: str, reading: dict) -> None:
        """Start from what another window has read off the scan."""
        key = self._shown = self._keys[url] = self._key(data, url)
        self._read[key] = dict(
            reading, url=url, maps=dict(reading.get("maps", {})),
            pdf_cite=reading.get("pdf_cite") or self._cite_of(url))

    def hand_over(self, url: str) -> Optional[dict]:
        """What has been read off the scan at *url*, for another reader of
        the case.  Reading the pages is the slow part, and they say nothing
        of any one text.  The maps do — an address in one names its block by
        identity, and another reader has parsed its own — so they stay."""
        reading = self._read.get(self._keys.get(url))
        return dict(reading, maps={}) if reading else None

    def show(self, data: bytes, url: str,
             then: Optional[Callable] = None) -> None:
        """Read the scan now on offer or on show (see :meth:`read`)."""
        self._shown = self._key(data, url)
        self.read(data, url, then)

    def read(self, data: bytes, url: str,
             then: Optional[Callable] = None) -> None:
        """Read the scan in the background, if that has not been done, and
        call ``then(reading)`` when it has."""
        key = self._keys[url] = self._key(data, url)
        if key in self._read:
            self.align_new_copies(key)
            if then is not None:
                self._post(then, self._read[key])
            return
        under_way = key in self._waiting
        waiting = self._waiting.setdefault(key, [])
        if then is not None:
            waiting.append(then)
        if under_way:
            return
        sources, cite = self._sources(), self._cite_of(url)
        state_court = self._state_court()

        def run() -> None:
            # A window going up comes first (see ui_first).
            yield_to_ui()
            reading = read_scan(data, url, state_court=state_court,
                                pause=yield_to_ui)
            pages = reading["pages"]
            reading["pdf_cite"] = cite or cite_printed_on(pages)
            yield_to_ui()
            reading["maps"] = align(sources, reading)
            # Taking it in is Tk work too — a mark in the text for every
            # anchor found, some tens of milliseconds of a long opinion's —
            # so it waits for a scroll to finish, as a page does.
            yield_to_ui()
            self._post(self._finish, key, reading)

        threading.Thread(target=run, daemon=True).start()

    def _finish(self, key: tuple, reading: dict) -> None:
        self._read[key] = reading
        if same_file(self._shown_url(), reading["url"]):
            self._shown = key
        # Another copy of the text may have come since the reading began.
        self.align_new_copies(key)
        for then in self._waiting.pop(key, []):
            try:
                then(reading)
            except Exception as exc:
                print(f"[scan] using the reading failed: {exc}")
        self._aligned(reading["maps"], True)

    def align_new_copies(self, key: Optional[tuple] = None) -> None:
        """Match a copy of the text that came after a scan was read to it."""
        sources = self._sources()
        for each in [key] if key is not None else list(self._read):
            reading = self._read[each]
            for mode, source in sources.items():
                job = each, mode
                if mode in reading["maps"] or job in self._aligning:
                    continue
                self._aligning.add(job)
                threading.Thread(target=self._align_one, daemon=True,
                                 args=(job, source, reading)).start()

    def _align_one(self, job: tuple, source, reading: dict) -> None:
        maps = align({job[1]: source}, reading)
        self._post(self._aligned_one, job, maps)

    def _aligned_one(self, job: tuple, maps: dict) -> None:
        self._aligning.discard(job)
        if maps:
            key, _mode = job
            self._read[key]["maps"].update(maps)
            self._aligned(maps, key == self._shown)

    def map_for(self, mode: str, url: str = ""):
        """How the *mode* copy of the text lies on the scan at *url*, or on
        the one on show; None if that is not known."""
        key = self._shown if not url else self._keys.get(url) or next(
            (key for known, key in self._keys.items()
             if same_file(known, url)), None)
        return self._read.get(key, {}).get("maps", {}).get(mode)

    @property
    def printed_cite(self) -> str:
        """The report the scan on show is of."""
        return str(self._read.get(self._shown, {}).get("pdf_cite") or "")
