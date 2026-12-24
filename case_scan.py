"""A case's scan: where it is, and its pages.

The finding is the app's, which knows every place a scan may be: the official
reports, static.case.law, the court that decided the case, CourtListener's
copies.  :class:`CaseScan` tells it what the opinion being read says of
itself, asks in the background, and keeps the answer for the reader.
"""

from __future__ import annotations

import threading
from typing import Callable, Optional

import pdf_pane
from case_law_files import CaseLawPdfChoice
from case_records import item_docket_text, scotus_docket_tokens
from citations import docket_numbers_in
from cite_forms import cluster_citations_to_strings, normalized_us_cite
from opinion_db import decision_date_from_blocks
from pdf_fetch import shared_pdf_bytes
from saved_pages import scholar_id_of
from scan_names import case_law_reporter_cite, is_us_reports_pdf
from scan_reading import same_file


def pages_can_be_shown() -> bool:
    """Whether the packages that draw a PDF's pages are installed."""
    try:
        import pypdfium2  # noqa: F401
        from PIL import ImageTk  # noqa: F401
    except ImportError:
        return False
    return True


def _first_us_cite(cites) -> str:
    return next(filter(None, map(normalized_us_cite, cites)), "")


class CaseScan:
    """The scan of the case a reader is open on."""

    def __init__(self, app, item: dict, citation, copies, post: Callable, *,
                 printed_cite: Callable[[], str], changed: Callable,
                 looked: Callable[[bool], None]) -> None:
        """*post* runs a function on the window's own thread.
        ``printed_cite()`` is the report the pages on show are of by their
        own account, if they say.  ``changed()`` hears that there is more to
        offer, and ``looked(found)`` that a search is over."""
        self._app = app
        self._item = item
        self._citation = citation
        self._copies = copies
        self._post = post
        self._printed_cite = printed_cite
        self._changed = changed
        self._looked = looked
        #: Whether there is a scan; None until that is known.
        self.found: Optional[bool] = None
        #: Where it is, once found.
        self.url = ""
        #: Its bytes and their address, once downloaded.
        self.ready: Optional[tuple[bytes, str]] = None
        #: Its pages' sizes, if they were measured (see measure_pdf_pages).
        self.page_meta: Optional[list] = None
        #: The scan a viewer has been given, which Save and Print are of.
        self.shown: Optional[tuple[bytes, str]] = None
        #: The scans of the reports the case is in, to choose from.
        self.choices: list[CaseLawPdfChoice] = []
        self.looking = False
        # "583 U.S. 48": the U.S. Reports citation, once known.  The case may
        # have reached us with only its S. Ct. one.
        self._us_cite = normalized_us_cite(
            str(item.get("_us_reports_cite") or ""))

    # -- what is known already --------------------------------------------------

    def start_from(self, data: bytes, url: str) -> None:
        """The reader was opened from a window showing this scan."""
        self.ready = self.shown = data, url
        self.url, self.found = url, True

    def expect(self, url: str = "") -> None:
        """Do not look: the scan is at *url*, or whoever opened the reader
        is looking, and will call :meth:`receive` or :meth:`look_after_all`."""
        if url:
            self.url, self.found = url, True
        else:
            self.looking = True

    # -- finding it -------------------------------------------------------------

    def look(self, *, download: bool = True, measure: bool = False) -> None:
        """Find the scan in the background, unless that is under way or done.
        *download* it as well, so that it opens at once when asked for, and
        *measure* its pages, for a window that will put them straight up."""
        if self.looking or self.found is not None:
            return
        self.looking = True
        client, item = self._client(), self.record()
        download = download and pages_can_be_shown()

        def run() -> None:
            url = self._resolve(client, item)
            ready = meta = None
            if url and download:
                try:
                    ready = shared_pdf_bytes(url, client=client, timeout=30)
                except Exception as exc:
                    print(f"[pdf] downloading ahead failed: {exc}")
            if ready is not None and measure:
                # Here, not while the window waits (see measure_pdf_pages).
                meta = pdf_pane.measure_pdf_pages(ready[0])
            self._post(self._take, url, item, ready, meta)

        threading.Thread(target=run, daemon=True).start()

    def look_after_all(self, **how) -> None:
        """The case's opening found no scan by the citation: look by what the
        opinion now open says of itself — its parallel citations, its court,
        its date."""
        self.looking, self.found = False, None
        self.look(**how)

    def receive(self, data: bytes, url: str, page_meta=None,
                item: Optional[dict] = None) -> None:
        """The case's opening was looking for the scan too, and has found it.
        *item* is what it learned on the way."""
        self._take(url, item or {}, (data, url), page_meta)
        if item and item.get("_other_reporters_unasked"):
            self._find_other_reports()

    def _client(self):
        token = self._app._token_var.get().strip()
        return self._app._get_client() if token else None

    def _resolve(self, client, item: dict) -> str:
        try:
            return self._app._resolve_pdf_url(client, item) or ""
        except Exception as exc:
            print(f"[pdf] finding the scan failed: {exc}")
            return ""

    def _take(self, url: str, item: dict, ready, meta) -> None:
        """A search is over; *item* carries what it learned besides."""
        self.looking, self.found = False, bool(url)
        self.choices = list(item.get("_case_law_pdf_choices") or [])
        self._us_cite = item.get("_us_reports_cite") or self._us_cite
        if ready is not None:
            self.ready, self.page_meta = ready, meta
            url = ready[1]
        self.url = url
        self._changed()
        self._looked(self.found)

    def _find_other_reports(self) -> None:
        """The scan came from the cited report alone: find the other reports
        the case is in, to be chosen from.  The scan on offer stays."""
        client, item = self._client(), self.record()

        def run() -> None:
            self._resolve(client, item)
            self._post(self._take_choices,
                       list(item.get("_case_law_pdf_choices") or []))

        threading.Thread(target=run, daemon=True).start()

    def _take_choices(self, choices: list) -> None:
        if len(choices) > len(self.choices):
            self.choices = choices
            self._changed()

    # -- downloading it ---------------------------------------------------------

    def fetch(self, url: str, got: Callable, failed: Callable) -> None:
        """Download the scan at *url*, then call ``got(data, url)`` or
        ``failed(message)``."""
        self.url, client = url, self._client()

        def run() -> None:
            try:
                fetched = shared_pdf_bytes(url, client=client, timeout=30)
            except Exception as exc:
                self._post(failed, str(exc))
                return
            if fetched is None:
                self._post(failed,
                           "The source returned something that isn't a PDF.")
            else:
                self._post(got, *fetched)

        threading.Thread(target=run, daemon=True).start()

    def show(self, data: bytes, url: str) -> None:
        """A viewer has been given this scan."""
        self.shown = data, url
        self.url, self.found = url, True

    # -- what the case is, to look for it by -------------------------------------

    def record(self) -> dict:
        """The case as a search result would describe it, with all that the
        opinion open says of itself."""
        item = dict(self._item)
        saved: list = []
        scholar_id = scholar_id_of(item, self._copies.scholar_url)
        if scholar_id:
            # What the finding learns is saved with the opinion of this id,
            # and what it learned before comes first.
            item["scholar_id"] = scholar_id
            saved = self._saved_cites(scholar_id)
            self._us_cite = self._us_cite or _first_us_cite(saved)
        if not (item.get("caseName") or item.get("case_name")):
            # It tells apart the cases that begin on one page of a report.
            item["caseName"] = self._citation.facts.get("name", "")
        if self._citation.is_scotus:
            self._add_scotus_facts(item)
        named = item.get("citation") or []
        cites = list(dict.fromkeys(filter(None, (
            *(named if isinstance(named, list) else [named]), *saved,
            *self._citation.header_cites, self._citation.cite))))
        # Every official report is found by the U.S. citation, so it leads.
        us_cite = self._us_cite or _first_us_cite(cites)
        if us_cite:
            item["_us_reports_cite"] = us_cite
            cites = [us_cite, *(cite for cite in cites
                                if normalized_us_cite(cite) != us_cite)]
        if cites:
            item["citation"] = cites
        return item

    def _saved_cites(self, scholar_id: str) -> list:
        """The citations saved with the opinion, if the database is open."""
        try:
            db = self._app._get_opinion_db(wait=False)
            return list(db.stored_citations(scholar_id)) if db else []
        except Exception as exc:
            print(f"[db] loading saved parallel citations failed: {exc}")
            return []

    def _add_scotus_facts(self, item: dict) -> None:
        """What the Court's own archive is searched by: the day of the
        decision and the docket number.  The opinion's word on its date is
        better than a search result's, which may be of another opinion or
        order in the case."""
        item["court_id"] = "scotus"
        blocks = self._copies.best.blocks
        decided = decision_date_from_blocks(blocks)
        if decided:
            item["dateFiled"] = decided
        if not scotus_docket_tokens(item_docket_text(item)):
            # Only what a "No." says: "Argued October 18-19, 1961" is not a
            # docket.
            dockets = docket_numbers_in(
                " ".join(block.text() for block in blocks[:16]))
            if dockets:
                item["docketNumber"] = ", ".join(sorted(dockets))

    # -- which report it is of --------------------------------------------------

    def reporter_cite(self, url: str) -> str:
        """The citation the pages of the scan at *url* are numbered by."""
        if is_us_reports_pdf(url):
            us_cite = _first_us_cite((
                self._us_cite, self._citation.cite,
                *self._citation.header_cites,
                *cluster_citations_to_strings(
                    self._item.get("citation") or [])))
            if us_cite:
                return us_cite
        for choice in self.choices:
            if same_file(choice.url, url):
                return choice.cite
        if len(self.choices) == 1 and "case.law" in url.lower():
            return self.choices[0].cite
        return case_law_reporter_cite(url)

    def us_cite(self, url: str) -> str:
        """The U.S. Reports citation the scan at *url* prints, or "".  Its
        address tells of a bound volume.  A preliminary print has an address
        like any slip opinion's, and its pages have to be read."""
        printed = normalized_us_cite(self._printed_cite())
        if printed:
            return printed
        return self._us_cite if is_us_reports_pdf(url) else ""
