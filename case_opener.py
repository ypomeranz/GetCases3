"""Opening a case picked from a list — the main window's results, Spotlight's,
a case's citing cases — or known by its Google Scholar page.

Its scan and its text are looked for at once where the row says enough to find
them by (:meth:`CourtListenerGUI.reporter_open_case`).  What is here is the
rest: which source's text to show where no scan is found, and what stands in
for a page Google Scholar will not serve.

Scholar's text comes first, when it is the case's: Scholar answers a citation
with the first case it finds there, so that one is compared with
CourtListener's text of the case picked.  Next comes static.case.law's, where
the Caselaw Access Project has the case: the printed report itself — the
reporter's own pages, its head matter, its separate writings — where
CourtListener's is a transcription that need not be paginated to any reporter
at all.  CourtListener answers for everything else, which is every decision
since the Project's scans stop.
"""

from __future__ import annotations

import re
import threading
import time
import tkinter as tk
from tkinter import messagebox
from typing import Callable, NamedTuple, Optional

import case_law_files
import case_text
import pdf_window
import reader_window
import source_texts
from case_law_files import (
    case_law_pdf_for_json_url,
    cites_led_by,
    static_case_law_url,
)
from case_search import cl_item_for_citation
from cite_forms import fed_appx_cite, item_is_fed_appx, pick_citation
from scan_names import case_law_reporter_cite
from scholar_cases import SCHOLAR_MATCH_THRESHOLD, find_scholar_for_item
from source_texts import item_case_law_key
from typed_citations import case_name_and_year

#: How often, and how many seconds apart, a page Google Scholar would not
#: serve is asked for again.
RETRIES = 3
RETRY_AFTER_S = 4.0


class OtherText(NamedTuple):
    """CourtListener's text of a case."""

    parts: list
    blocks: list
    plain: str

    def __bool__(self) -> bool:
        return bool(self.parts or self.plain)


NO_TEXT = OtherText([], [], "")


def plain_name(item: dict) -> str:
    """The name of the case a search result records, without the marks round
    the words searched for."""
    return re.sub(r"<[^>]+>", "", str(
        item.get("caseName") or item.get("case_name") or "")).strip()


def _cluster(item: dict):
    return item.get("cluster_id") or item.get("id")


def _in_background(run: Callable, *args) -> None:
    threading.Thread(target=run, args=args, daemon=True).start()


class CaseOpener:
    """The cases *app* opens out of its lists."""

    def __init__(self, app) -> None:
        self._app = app

    # -- what a row opens -----------------------------------------------------

    def courtlistener_result(self, item: dict, *, name: str = "",
                             status: Optional[Callable] = None,
                             busy: Callable = lambda _on: None) -> None:
        """Open a CourtListener search result: its scan or its text, as they
        come, and with neither found that way the best text there is.
        *status* hears how that goes, and *busy* whether it is under way, on
        the Tk thread."""
        app = self._app
        fetcher, client = app.scholar_fetcher(), app.get_client()
        say = status or app.say_status

        def run() -> None:
            try:
                self.best_text(item, fetcher, client,
                               status=lambda text: app.post_root(say, text))
            finally:
                app.post_root(busy, False)

        def ordinary() -> None:
            app.post_root(busy, True)
            _in_background(run)

        if not app.reporter_open_case(app.root, item, name=name,
                                      fallback=ordinary):
            ordinary()

    def scholar_result(self, result, cite: str) -> Callable[[], None]:
        """What clicking a Google Scholar search hit does: its scan and the
        result's own page raced (see CaseOpenRace), or the page alone."""
        url, name = getattr(result, "url", ""), getattr(result, "title", "")

        def as_text() -> None:
            self.scholar_page(url, cite, name,
                              note="opened from Scholar search")

        def open_it() -> None:
            if not self._app.reporter_open_case(
                    self._app.root, cite=cite, name=name, fallback=as_text,
                    scholar_url=url):
                as_text()
        return open_it

    def case_law_citation(self, cite: str, facts: dict,
                          year: str = "") -> Callable[[], None]:
        """What clicking a case Google Scholar listed by its citation alone
        does (see scholar_citation_case_law_cite): open it from
        static.case.law — its scan, its text behind T — raced like any
        result, but without asking Scholar, which has just said it has no
        copy.  *facts* holds the case's name as it stands when clicked."""
        def open_it() -> None:
            name = str(facts.get("name") or "")
            if not self._app.reporter_open_case(
                    self._app.root, cite=cite, name=name, year=year,
                    scholar=False):
                self._app.say_status(f"Could not open {name or cite}.")
        return open_it

    def saved_opinion(self, db, scholar_id: str, cite: str,
                      item: dict) -> None:
        """Open an opinion the database holds, raced like any other case: the
        saved text is at hand at once, by its own Scholar page.  *item* is
        the case as a search result describes it."""
        app = self._app
        url = (f"https://scholar.google.com/scholar_case?case={scholar_id}"
               if scholar_id else "")

        def run() -> None:
            try:
                record = db.get_by_scholar_id(scholar_id) or {}
            except Exception as exc:
                print(f"[spotlight-db] open failed: {exc}")
                record = {}
            if record.get("html"):
                app.post_root(self._read, record.get("url") or url,
                              record["html"], dict(item=item))
            else:
                app.post_root(app.spotlight.notify,
                              "That saved opinion could not be read.")

        def as_text() -> None:
            _in_background(run)

        if not app.reporter_open_case(app.root, cite=cite,
                                      name=item["caseName"],
                                      fallback=as_text, scholar_url=url):
            as_text()

    def fed_appx(self, item: dict) -> None:
        """Open a Federal Appendix case on its scan, at the address its
        citation makes: Google Scholar has hardly any of them.  Without one,
        the reader finds it from the case's record."""
        app, cite = self._app, fed_appx_cite(item)
        url = static_case_law_url(cite) if cite else None
        if not url:
            app.say_status("Federal Appendix case — opening the PDF…")
            self._read("", "", dict(item=item))
            return
        name = plain_name(item)
        app.say_status(f"Opening {cite} (case.law)…")
        pdf_window.open_case_law_pdf(
            app.root, url, f"{name} — {cite}" if name else cite,
            app.say_status, app=app, expected_name=name)

    # -- a case on CourtListener ----------------------------------------------

    def best_text(self, item: dict, fetcher, client, *,
                  prefetch_pdf: bool = True,
                  status: Callable = lambda _text: None) -> None:
        """Open the best text of the case CourtListener records as *item*
        (worker thread): Google Scholar's first case at its citation, where
        that is this case; or else the next-best text at once, while the
        reader goes on looking for Scholar's and offers it if it comes."""
        app = self._app
        if item_is_fed_appx(item):
            app.post_root(self.fed_appx, item)
            return
        cluster = _cluster(item)
        verified = f"verified:cluster:{cluster}" if cluster else ""
        if fetcher is not None and verified:
            cached = fetcher.get_cached(verified)
            if cached:
                app.post_root(self.show_scholar, *cached, item, None,
                              "verified match (cached)", prefetch_pdf)
                return
        try:
            first = self._first_on_scholar(item, fetcher, status)
        except Exception as exc:
            print(f"[scholar] first-case fetch error: {exc}")
            self.other_text(item, client, prefetch_pdf=prefetch_pdf,
                            note="Google Scholar error")
            return
        status("Loading CourtListener text…")
        ours = self._courtlistener_text(item, client)
        if first is not None and not ours.plain:
            app.post_root(self.show_scholar, *first, item, None,
                          "unverified (no CourtListener text)", prefetch_pdf)
            return
        if first is not None and _same_case(first[1], ours.plain):
            if verified:
                fetcher.put_cached(verified, *first)
            app.post_root(self.show_scholar, *first, item, ours.plain,
                          "verified against CourtListener", prefetch_pdf)
            return
        if self._show_other(item, lambda: ours, prefetch_pdf,
                            search=fetcher is not None):
            return
        # No other text at all: every way of finding it on Scholar.
        if fetcher is not None:
            try:
                found, plain, note = find_scholar_for_item(
                    client, fetcher, item, status)
            except Exception as exc:
                print(f"[scholar] full search failed: {exc}")
                found = None
            if found:
                app.post_root(self.show_scholar, *found, item, plain, note,
                              prefetch_pdf)
                return
        app.post_root(self._say_unavailable, "")

    def other_text(self, item: dict, client, *, prefetch_pdf: bool = True,
                   note: str = "") -> None:
        """Open the best text of a case that is not Google Scholar's (worker
        thread), or say there is none."""
        if not self._show_other(
                item, lambda: self._courtlistener_text(item, client),
                prefetch_pdf, note=note):
            self._app.post_root(self._say_unavailable, note)

    @staticmethod
    def _first_on_scholar(item: dict, fetcher, status):
        """The first case Google Scholar has at the case's own citation,
        ``(url, html)``, or None."""
        cite = pick_citation(item.get("citation", []))
        if fetcher is None or not cite:
            return None
        status("Searching Google Scholar…")
        # Its name and year pick it out from any other case beginning on the
        # same page.
        name, year = case_name_and_year(item)
        return fetcher.fetch_by_citation(cite, case_name=name, year=year)

    @staticmethod
    def _courtlistener_text(item: dict, client) -> OtherText:
        if client is None or not _cluster(item):
            return NO_TEXT
        try:
            return OtherText(*case_text.assemble_case_parts(client, item)[:3])
        except Exception as exc:
            print(f"[scholar] CourtListener assembly failed: {exc}")
            return NO_TEXT

    def _show_other(self, item: dict, courtlistener: Callable,
                    prefetch_pdf: bool, *, search: bool = False,
                    note: str = "") -> bool:
        """Open static.case.law's text of the case, or else what
        *courtlistener* answers, and say whether there was either.  *search*:
        with Google Scholar's looked for behind it."""
        source = source_texts.case_law_text_source(*item_case_law_key(item))
        if source is not None:
            self._app.post_root(self.show_case_law, item, source,
                                prefetch_pdf, search)
            return True
        ours = courtlistener()
        if ours:
            self._app.post_root(self.show_courtlistener, item, ours, note,
                                prefetch_pdf, search)
        return bool(ours)

    def _say_unavailable(self, note: str) -> None:
        self._app.say_status("Could not load this case.")
        messagebox.showwarning(
            "Case Unavailable",
            "Could not load this case from Google Scholar or CourtListener."
            + (f"\n\n({note})" if note else ""))

    # -- a page of Google Scholar's -------------------------------------------

    def scholar_page(self, url: str, cite: str = "", name: str = "", *,
                     item: Optional[dict] = None, note: str = "",
                     prefetch_pdf: bool = True) -> None:
        """Open the opinion on a Google Scholar page, or what stands in for
        one that will not load."""
        app = self._app
        fetcher = app.scholar_fetcher(explain=True)
        if fetcher is None:
            return

        def run() -> None:
            page, absent = None, False
            try:
                page = fetcher.fetch_by_url(url)
                absent = not page and fetcher.last_fetch_absent()
            except Exception as exc:
                print(f"[scholar] open {url!r} failed: {exc}")
            if page:
                app.post_root(self.show_scholar, *page, item, None, note,
                              prefetch_pdf)
            else:
                app.post_root(self.instead_of_page, url, cite, name,
                              prefetch_pdf, absent)

        _in_background(run)

    def instead_of_page(self, url: str, cite: str, name: str = "",
                        prefetch_pdf: bool = True,
                        absent: bool = False) -> None:
        """A Google Scholar opinion page failed to load (Google is flaky).
        Show the next-best view found by the case's reporter citation —
        static.case.law's own report, else CourtListener's text — and retry
        the Scholar opinion in the background; the "Scholar" button lights up
        if it comes through.  With no citation to find the case by, just
        retry Scholar and open it if it returns.

        *absent* says the page answered that Scholar has no opinion there
        (see ``GoogleScholarFetcher.last_fetch_absent``): the same page is not
        asked for again, and only the case's parallel citations are tried."""
        app, cite = self._app, (cite or "").strip()
        client = app.get_client() if app._token_var.get().strip() else None
        if cite and client is not None:
            app.say_status(
                f"Google Scholar has no copy of {cite} — looking elsewhere…"
                if absent else f"Google Scholar busy — looking for {cite}…")
            _in_background(self._elsewhere, url, cite, name, client,
                           prefetch_pdf, 0 if absent else RETRIES)
        elif cite:
            app.say_status(f"Checking case.law for {cite}…")
            _in_background(self._scan_or_retry, url, cite, name, absent)
        elif absent:
            app.say_status("Google Scholar has no copy of this case.")
        else:
            app.say_status("Google Scholar busy — retrying…")
            _in_background(self._retry, url)

    def _elsewhere(self, url: str, cite: str, name: str, client,
                   prefetch_pdf: bool, attempts: int) -> None:
        """Another source's text of the case at *cite*, the reader trying
        Scholar's page again behind it, or failing that a scan (worker
        thread)."""
        app = self._app

        def show(open_window: Callable, *args) -> None:
            window = open_window(*args, prefetch_pdf=prefetch_pdf)
            if window is not None:
                window.retry_scholar(cite, url, attempts=attempts)

        try:
            source = source_texts.case_law_text_source([cite], name)
            if source is not None:
                app.post_root(show, self.show_case_law, dict(source.item),
                              source)
                return
            item = cl_item_for_citation(client, cite)
            if item:
                parts, blocks, plain, _record = case_text.assemble_case_parts(
                    client, item)
                app.post_root(show, self.show_courtlistener, item,
                              OtherText(parts, blocks, plain))
                return
            failure = f"No CourtListener match for {cite}."
        except Exception as exc:
            failure = f"CourtListener: {exc}"
        if not self._open_scan(cite, name):
            app.post_root(app.say_status, failure)

    def _scan_or_retry(self, url: str, cite: str, name: str,
                       absent: bool) -> None:
        """With no CourtListener to ask: static.case.law's scan of the case,
        or Scholar's page again (worker thread)."""
        if self._open_scan(cite, name):
            return
        self._app.post_root(
            self._app.say_status,
            "Google Scholar has no copy of this case." if absent
            else "Google Scholar busy — retrying…")
        if not absent:
            self._retry(url)

    def _open_scan(self, cite: str, name: str) -> bool:
        pdf = case_law_files.case_law_pdf_for_cite(cite)
        if pdf:
            self._app.open_case_law_scan(pdf, cite, expected_name=name)
        return bool(pdf)

    def _retry(self, url: str) -> None:
        """Ask for Scholar's page again, a few times, and open it if it comes
        (worker thread)."""
        app, answer = self._app, "still unavailable for"
        fetcher = app.scholar_fetcher()
        for _ in range(RETRIES):
            time.sleep(RETRY_AFTER_S)
            try:
                page = fetcher.fetch_by_url(url)
            except Exception as exc:
                print(f"[scholar] retrying {url!r}: {exc}")
                page = None
            if page:
                app.post_root(self.show_scholar, *page, None, None, "")
                return
            if fetcher.last_fetch_absent():
                answer = "has no copy of"
                break
        app.post_root(app.say_status, f"Google Scholar {answer} this case.")

    # -- the window it opens in -----------------------------------------------

    def _read(self, url: str, html: str, source: dict):
        """The reader on a text, or None where the app is closing."""
        try:
            return reader_window.ReaderWindow(
                self._app.root, self._app, url, html, **source)
        except tk.TclError as exc:
            print(f"[reader] could not open: {exc}")
            return None

    def show_scholar(self, url: str, html: str, item: Optional[dict],
                     cl_text: Optional[str], note: str,
                     prefetch_pdf: bool = True) -> None:
        self._app.say_status(f"Scholar text loaded — {note}" if note
                             else f"Scholar text loaded from {url}")
        self._read(url, html, dict(item=item, cl_text=cl_text, note=note,
                                   prefetch_pdf=prefetch_pdf))

    def show_case_law(self, item: Optional[dict], source,
                      prefetch_pdf: bool = True, search: bool = False):
        """Open a case on static.case.law's text — the same window a
        CourtListener-primary case opens in, named for where its text came
        from.  The search result's own metadata still identifies the case (it
        carries the cluster the PDF button and the background Scholar hunt
        both need); CAP fills in only what that result left blank.

        The reporter this text was taken from leads the citation list, so the
        scan the PDF button goes looking for is the scan of these very pages
        rather than a parallel reporter's printing of the same case."""
        merged = dict(item or {})
        for key, value in (source.item or {}).items():
            if value and not merged.get(key):
                merged[key] = value
        merged["citation"] = cites_led_by(
            merged.get("citation") or [], case_law_reporter_cite(
                case_law_pdf_for_json_url(source.source_url)))
        return self._show_other_text(
            "static.case.law", search, dict(
                item=merged, cl_text=source.text,
                cl_parts=list(source.parts), cl_blocks=list(source.blocks),
                prefetch_pdf=prefetch_pdf,
                primary_source_label=source.source_label,
                primary_source_url=source.source_url,
                primary_source_kind=source.kind))

    def show_courtlistener(self, item: Optional[dict], text: OtherText,
                           note: str = "", prefetch_pdf: bool = True,
                           search: bool = False):
        return self._show_other_text(
            "CourtListener", search, dict(
                item=item, cl_text=text.plain, note=note,
                cl_parts=text.parts or [], cl_blocks=text.blocks or [],
                prefetch_pdf=prefetch_pdf))

    def _show_other_text(self, whose: str, search: bool, source: dict):
        self._app.say_status(
            f"Loaded {whose} text"
            + (" — searching Google Scholar…" if search else "."))
        window = self._read("", "", source)
        if search and window is not None:
            window.search_scholar()
        return window


def _same_case(html: str, plain: str) -> bool:
    """Whether Google Scholar's page is of the opinion whose text is
    *plain*."""
    from google_scholar import (
        blocks_to_text, parse_opinion_blocks, text_similarity)
    alike = text_similarity(blocks_to_text(parse_opinion_blocks(html)), plain)
    print(f"[scholar] first-case similarity {alike:.2f}")
    return alike >= SCHOLAR_MATCH_THRESHOLD
