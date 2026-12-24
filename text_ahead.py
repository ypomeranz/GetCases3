"""A case's text, fetched while its scan is being read.

Pressing T on a scan shows the opinion's text at once, because
:class:`TextAhead` went for it as the scan opened: Google Scholar's copy, the
better typeset and the one every other view of a case prefers; or where Scholar
has none, static.case.law's text of the very pages on screen, then
CourtListener's, then whatever text the PDF itself carries.  The text names the
case as well: its caption, its other citations, its court and its date are what
the window's title is made of.
"""

from __future__ import annotations

import re
import threading
import time
from typing import Callable, Optional

import opinion_db
import source_texts
from bluebook_names import abbreviate_case_name
from case_search import cl_name_search
from cite_forms import citation_search_variants, scholar_lacks
from court_catalog import state_of_court
from court_hints import SCOTUS_COURT_ID, scholar_header_court
from scholar_caption import scholar_body_text, scholar_caption_name
from search_ranking import (
    courtlistener_main_opinion,
    page_decided_on,
    supreme_court_writing_urls,
)
from source_texts import fallback_decision_year
from text_links import scan_opinion_links_ahead
from typed_citations import case_name_and_year

#: How long Scholar alone is waited for.  After that CourtListener's text is
#: fetched too, to be shown until Scholar's comes.
_ALONE_S = 1.0


class TextAhead:
    """One case's text, on its way."""

    def __init__(self, cite: str, name: str, *, fetcher, client,
                 item: Optional[dict] = None, scan_url: str = "",
                 decided: str = "", writing: str = "merits",
                 own_text: Callable[[], object] = lambda: None, race=None,
                 on_page: Callable, on_record: Callable,
                 on_source: Callable) -> None:
        """*fetcher* is Google Scholar's and *client* CourtListener's; either
        may be None.  *item* is CourtListener's record of the case, where the
        scan was found by one, and *scan_url* the scan the text will stand
        beside: each report of a case was scanned separately, and only one
        text has the pages of that one.  *race* is the case's opening, if its
        lanes are fetching this text already (see case_race).

        *decided* is the date of a Supreme Court decision opened from the
        Court's own site, often too recent to have a page to be looked up by.
        It is found by name and date instead; *writing* "order" for what was
        written on an order, not a merits opinion.  A page that does not print
        that date is not used, since the wrong text is worse than none.
        ``own_text()`` reads the PDF's own text.

        Called on a worker thread: ``on_page(url, html)`` with Scholar's page,
        ``on_record(record)`` with what that says of the case, and
        ``on_source(source)`` with another site's text (a
        source_texts.CasePdfTextSource) — twice, if a better one follows."""
        self._cite = cite or ""
        self._name = name
        self._fetcher = fetcher
        self._client = client
        self._item = item
        self._scan_url = scan_url
        self._decided = decided
        self._writing = writing
        self._own_text = own_text
        self._race = race
        self._on_page = on_page
        self._on_record = on_record
        self._on_source = on_source
        # Two cases can begin on the cited page.  With no name on the link,
        # the record the scan was found by says which one is meant.
        self._case_name, self._year = case_name_and_year(item, name)
        # A citation with a page to look up by: not "609 U.S. ___", nor a
        # docket number.
        self._paged = bool(re.match(r"\d+\s+\D.*?\s\d+\s*$", self._cite))
        self._lock = threading.Lock()       # over the next two
        self._settled = False       # the text to show has come
        self._shown_meanwhile = None
        self._cl_lock = threading.Lock()    # over the next two
        self._cl_asked = False
        self._case_law_lock = threading.Lock()      # over the next two
        self._case_law_asked = False
        self._case_law_text = None
        self._cl_text = None

    def start(self) -> None:
        if self._cite or self._decided:
            threading.Thread(target=self._run, daemon=True).start()

    def _run(self) -> None:
        meanwhile = None
        if self._client is not None or self._race is not None:
            now = time.monotonic()
            asked = self._race.t0 if self._race is not None else now
            meanwhile = threading.Timer(max(0.0, asked + _ALONE_S - now),
                                        self._show_meanwhile)
            meanwhile.daemon = True
            meanwhile.start()
        try:
            found = self._from_scholar()
        finally:
            if meanwhile is not None:
                meanwhile.cancel()
        if not found:
            self._from_elsewhere()

    # -- Google Scholar ----------------------------------------------------------

    def _from_scholar(self) -> bool:
        """Whether Scholar had the case."""
        try:
            page = (self._race.wait("scholar") if self._race is not None
                    else self._scholar_page())
        except Exception as exc:
            print(f"[cite-pdf] warming the text of "
                  f"{self._cite or self._name!r} failed: {exc}")
            return False
        if page:
            self._take_page(page)
        return bool(page)

    def _scholar_page(self) -> Optional[tuple]:
        if self._fetcher is None:
            return None
        if self._paged and not scholar_lacks(self._cite, self._year):
            for cite in citation_search_variants(self._cite):
                page = self._fetcher.fetch_by_citation(
                    cite, case_name=self._case_name, year=self._year)
                if page:
                    return page
        if self._decided and self._name:
            found = self._fetcher.search_cases(
                self._name, limit=10, courts=[SCOTUS_COURT_ID])
            # The likeliest few are read for their date: a stay granted a
            # fortnight before the opinion wanted is not that opinion.
            for url in supreme_court_writing_urls(
                    found, self._name, self._decided, self._writing)[:3]:
                page = self._fetcher.fetch_by_url(url)
                if page and page_decided_on(page, self._decided):
                    return page
        return None

    def _take_page(self, page: tuple) -> None:
        with self._lock:
            self._settled = True
        self._on_page(*page)
        # The text is rendered later, on the Tk thread, if at all.  Its
        # citations are read here, so that will not wait for them.
        scan_opinion_links_ahead(page[1])
        record = page_record(page, self._name, self._year_elsewhere(page))
        if record:
            self._on_record(record)

    def _year_elsewhere(self, page: tuple) -> Callable[[list, str], str]:
        """For a page that prints no year ("71 U.S. 2 (____)")."""
        return lambda cites, name: fallback_decision_year(
            cites, name, page[0], fetcher=self._fetcher, client=self._client,
            item=self._item)

    # -- anywhere else ---------------------------------------------------------------

    def _show_meanwhile(self) -> None:
        """Scholar is slow: another site's text, until it answers."""
        try:
            source = self._case_law()
            if source is None:
                if self._race is not None:
                    self._race.start_cl_text()
                source = self._courtlistener()
            with self._lock:
                if source is not None and not self._settled:
                    self._shown_meanwhile = source
                    self._on_source(source)
        except Exception as exc:
            print(f"[cite-pdf] another text meanwhile failed: {exc}")

    def _from_elsewhere(self) -> None:
        source = (self._case_law() or self._courtlistener()
                  or self._own_text())
        if source is None:
            return
        with self._lock:
            self._settled = True
            if source is self._shown_meanwhile:
                return
        self._on_source(source)

    def _case_law(self):
        """static.case.law's text of the scan on screen, asked for once."""
        with self._case_law_lock:
            if not self._case_law_asked:
                self._case_law_asked = True
                self._case_law_text = self._read_case_law()
            return self._case_law_text

    def _read_case_law(self):
        if self._race is not None:
            source = self._race.case_law_for_scan(self._scan_url)
            if source is not None:
                return source
        item = self._item or {}
        cites = list(citation_search_variants(self._cite) if self._paged
                     else ())
        cites += (re.sub(r"<[^>]+>", "", str(cite or "")).strip()
                  for cite in item.get("citation") or [])
        return source_texts.case_law_text_for_scan(
            self._scan_url, list(dict.fromkeys(filter(None, cites))),
            self._name, str(item.get("dateFiled") or ""))

    def _courtlistener(self):
        """CourtListener's text, asked for once and waited for by both who
        want it."""
        with self._cl_lock:
            if self._cl_asked:
                return self._cl_text
            self._cl_asked = True
            if self._race is not None:
                self._cl_text = self._race.courtlistener_text()
            elif self._client is not None:
                item = self._item or {}
                if not (item.get("cluster_id") or item.get("id")):
                    item = self._record_by_date() or self._item
                self._cl_text = source_texts.courtlistener_text_source(
                    self._client,
                    citation_search_variants(self._cite) if self._paged
                    else [], self._name, item=item)
            return self._cl_text

    def _record_by_date(self) -> Optional[dict]:
        """CourtListener's record of what the Supreme Court wrote under this
        caption on the day.  Of several, the merits opinion cites the most: an
        order cites nothing."""
        if not (self._decided and self._name):
            return None
        that_day = [record for record in cl_name_search(
                        self._client, self._name, SCOTUS_COURT_ID, limit=10)
                    if str(record.get("dateFiled") or "")[:10]
                    == self._decided[:10]]
        if self._writing == "order":
            return next(iter(that_day), None)
        return max(that_day, default=None, key=lambda record: len(
            courtlistener_main_opinion(record).get("cites") or []))


def page_record(page: tuple, name: str = "",
                year_elsewhere: Callable[[list, str], str] = lambda *_a: "",
                ) -> Optional[dict]:
    """What Google Scholar's *page*, ``(url, html)``, says of its case, as the
    database keeps it but named as the reports name it: "Manuel v. City of
    Joliet", for the docket's "Manuel v. City of Joliet, Illinois".  *name* is
    for a page with no caption, and ``year_elsewhere(cites, name)`` for one
    with no year.  None if it cannot be read."""
    from google_scholar import parse_opinion_blocks

    def attempt(what: str, read: Callable[[], str]) -> str:
        try:
            return read() or ""
        except Exception as exc:
            print(f"[cite-pdf] reading {what} failed: {exc}")
            return ""

    record = attempt("the fetched opinion",
                     lambda: opinion_db.extract_record(*page))
    if not record:
        return None
    record = dict(record)       # the database's own is left as it is
    blocks = attempt("its paragraphs",
                     lambda: parse_opinion_blocks(page[1])) or []
    caption = attempt("the caption", lambda: scholar_caption_name(blocks))
    if not record.get("court"):
        # The stored record knows the courts that a reporter gives away.  An
        # F.3d opinion's heading names the rest: "(11th Cir. 2016)".
        record["court"] = attempt("the court",
                                  lambda: scholar_header_court(blocks))
    if caption:
        # The opinion's prose settles a given name that no list knows: "In re
        # Clennon Washington King on Habeas Corpus" is In re King.
        record["name"] = attempt(
            "the case's short name", lambda: abbreviate_case_name(
                caption, court_state=state_of_court(record["court"], ""),
                body_text=scholar_body_text(blocks))) or caption
    record["name"] = record.get("name") or name
    if not (record.get("year") or record.get("date_filed")):
        year = attempt("its year elsewhere", lambda: year_elsewhere(
            list(record.get("cites") or []), record["name"]))
        if year:
            record["year"] = year
    return record
