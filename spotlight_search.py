"""Asking every source for a case typed into Spotlight.

One :class:`SpotlightSearch` is made for each query run.  It asks Google
Scholar, CourtListener, the opinions saved on this machine and the English
Reports at once, each on a thread of its own, and hands what each finds to
:class:`spotlight_rows.SpotlightRows`, which decides what is shown.
"""

from __future__ import annotations

import re
import threading

import appeals_index
import eng_rep
import scotus_index
import states_index
from case_law_files import static_case_law_url
from case_matching import scholar_result_identity
from case_search import (
    cl_name_search_batches,
    cl_rows_as_they_come,
    item_from_cluster,
)
from citations import HAND_TYPED_CITE_RE
from cite_forms import FED_APPX_RE, citation_search_variants, pick_citation
from court_hints import (
    SCOTUS_COURT_ID,
    scholar_source_to_court_id,
    scholar_source_year,
)
from eng_rep_window import open_eng_rep_case
from pdf_window import client_for_window, open_case_law_pdf
from saved_opinion_search import (
    bluebook_saved_opinion_name,
    opinion_db_spotlight_results,
)
from scholar_cases import (
    case_law_row_details,
    scholar_citation_case_law_cite,
    scholar_result_cite,
)
from printed_record import printed_preview
from search_ranking import (
    BUCKET_CAPS,
    SAVED_SCOTUS_OPINION_BYTES,
    SPOTLIGHT_PHRASE_CL_WAIT_S,
    SPOTLIGHT_SCOTUS_HOLD_MS,
    courtlistener_full_opinion_preview,
    courtlistener_opinion_id,
    courtlistener_result_snippet,
    is_scotus_order_item,
    rank_scholar_spotlight_results,
    spotlight_query_kind,
)
from source_texts import download_scan_ahead
from spotlight_rows import SpotlightRows
from spotlight_view import ResultsView

#: The opening paragraphs already fetched for previews, by the opinion's
#: CourtListener id, for as long as the app runs.
_PREVIEWS: dict = {}
#: The most cases of one name taken from the courts of appeals' index.
INDEXED_CASES = 3


class SpotlightSearch:
    """One query, searched for on behalf of *app* (the CourtListenerGUI).

    ``current()`` says, on any thread, whether this is still the search on
    screen.  ``has_scholar`` is whether Google Scholar can be read at all
    (its libraries are installed)."""

    def __init__(self, app, query: str, current, *, has_scholar: bool) -> None:
        self._app = app
        self._query = query
        self._current = current
        self._has_scholar = has_scholar
        # A case's name, a phrase, or words that could be either: a phrase is
        # Google Scholar's alone to answer, and its page goes up as soon as it
        # is in.
        self._kind = spotlight_query_kind(query)
        self._typed_cite = HAND_TYPED_CITE_RE.search(query)
        # A nominative early-SCOTUS cite gets a modern U.S. Reports fallback.
        # Keep the full query for Scholar, but give CL's exact endpoint just
        # the citation token it expects.
        self._variants = citation_search_variants(query)
        self._cites = citation_search_variants(
            self._typed_cite.group(0) if self._typed_cite else query)
        self._client = client_for_window(app)
        self._scholar_done = threading.Event()
        self._scans_asked: set[str] = set()
        self._rows = None           # the SpotlightRows, once shown

    def show(self, popup, border, entry, *, keys, open_row,
             submit) -> ResultsView:
        """Put the dropdown up under *entry*, and start searching (see
        ResultsView for *keys*, *open_row* and *submit*)."""
        searching = ("Searching Google Scholar for this phrase…"
                     if self._kind == "phrase" else "Searching…")
        view = ResultsView(popup, border, entry, self._query, searching,
                           keys=keys, open_row=open_row, submit=submit,
                           rested=self._fetch_scan_ahead)
        self._rows = SpotlightRows(
            self._app.root, view, kind=self._kind,
            is_citation=bool(self._typed_cite), searching=searching,
            current=self._current, client=self._client,
            opener=self._app.case_opener.scholar_result,
            scholar_block=self._app.scholar.block)
        self._start()
        return view

    def _start(self) -> None:
        # Federal Appendix citations: Google Scholar and CourtListener both
        # mismatch these scans to the wrong case, so when the query *is* an
        # F. App'x citation, skip those searches and offer the static.case.law
        # PDF built straight from the citation the user typed.
        if (self._typed_cite
                and FED_APPX_RE.search(self._typed_cite.group(0))
                and self._offer_fed_appx(self._typed_cite.group(0))):
            return

        searches = [self._ask_scholar, self._ask_courtlistener]
        # A phrase is searched by Google Scholar, and by CourtListener's full
        # text only when Scholar has nothing for it.  The saved opinions and
        # the English Reports are searched by name: a phrase is not one.
        if self._kind != "phrase":
            # Never wait for the opinion database here.  When it is already
            # open it is searched as an independent source; when it is not,
            # its background open is kicked off (so later lookups have it) and
            # the others proceed without it.
            saved = self._app.opinions.get(wait=False)
            if saved is not None:
                searches.append(lambda: self._ask_saved_opinions(saved))
            searches.append(self._ask_english_reports)
            if not self._typed_cite and scotus_index.ready():
                self._add_indexed_cases()
        self._rows.expect(len(searches))
        for search in searches:
            threading.Thread(target=search, daemon=True).start()
        # A slow Scholar does not keep the held Supreme Court rows off screen.
        self._app.root.after(SPOTLIGHT_SCOTUS_HOLD_MS,
                             self._rows.release_held_late)

    def _finish(self) -> None:
        self._rows.finished()
        self._rows.post(self._rows.show_status)

    def _fetch_scan_ahead(self, row: dict) -> None:
        """A row the pointer or the arrow keys rest on is likely the one to be
        opened: its scan is downloaded while the reader decides, so the click
        finds it in hand.  Once per case, and never the text — Google Scholar
        is asked only when a case is opened."""
        cite, name, year = row["case"]
        if not cite or cite in self._scans_asked or not self._current():
            return
        self._scans_asked.add(cite)
        threading.Thread(target=download_scan_ahead, args=(cite, name, year),
                         daemon=True).start()

    # -- answered on this machine -----------------------------------------

    def _offer_fed_appx(self, cite: str) -> bool:
        url = static_case_law_url(cite)
        if not url:
            return False
        app, label = self._app, re.sub(r"\s+", " ", cite).strip()
        self._rows.post(
            self._rows.add, "appx", "", f"{label} — Federal Appendix", label,
            "", "case.law PDF",
            lambda: open_case_law_pdf(app.root, url, label,
                                      app._status_var.set, app=app))
        self._rows.post(self._rows.show_status)
        return True

    def _add_indexed_cases(self) -> None:
        """The cases of this name in the indexes on this machine: up at once,
        ahead of any source that must be asked."""
        for case in scotus_index.named(self._query, limit=3):
            self._rows.add(
                "index", SCOTUS_COURT_ID, case.name, case.full_cite, case.year,
                "Supreme Court",
                lambda c=case: self._app.spotlight.open_case(c),
                also_cites=", ".join((case.cite, *case.cites)))
        # Another court's case, when its name settles which it is: of Smith
        # v. Jones there are many, for the sources to put in order.
        for index, source in ((appeals_index, "Federal Reporter"),
                              (states_index, "State courts")):
            found = index.named(self._query, limit=INDEXED_CASES + 1)
            for case in found if len(found) <= INDEXED_CASES else ():
                self._rows.add(
                    "index", case.court, case.name, case.cite, case.year,
                    source, lambda c=case: self._app.spotlight.open_case(c),
                    also_cites=", ".join(getattr(case, "cites", ())))

    def _ask_english_reports(self) -> None:
        """English Reports name search: offline, against our own index, so a
        pre-1865 English case (which Scholar/CL often lack a clean scan of)
        surfaces by name next to the online results.  search_by_name is
        strict — a U.S. or post-1865 name returns nothing — so this row only
        appears for a genuine English Reports case."""
        app = self._app
        try:
            cases = eng_rep.search_by_name(self._query, limit=1)
        except Exception as exc:
            print(f"[spotlight] the English Reports: {exc}")
            cases = []
        for case in cases:
            # No year column: ERCase.year is CommonLII's neutral-cite year,
            # which for older cases isn't the decision year (Entick is
            # "[1799] EngR 236" but was decided 1765).  The E.R. citation
            # already identifies the case, so show it without a wrong year.
            self._rows.post(
                self._rows.add, "engrep", "engrep", case.name, case.er_cite,
                "", "English Reports",
                lambda c=case: open_eng_rep_case(
                    app.root, c, app._status_var.set, app=app))
        self._finish()

    def _ask_saved_opinions(self, db) -> None:
        """Surface saved Scholar opinions even when live Scholar succeeds.

        ``GoogleScholarFetcher.search_cases`` keeps its database lookup as an
        offline fallback.  Spotlight is different: a loaded personal corpus is
        useful in its own right, so these at-most-three rows are searched,
        Bluebook-named, ranked, and streamed independently.

        The rows go up named from their captions alone — the database is at
        hand, and they are the first the reader sees — and only then are the
        opinions read for what their text settles of a name (see
        bluebook_saved_opinion_name and SpotlightRows.rename_saved).
        """
        shown: list[tuple] = []     # (the opener's item, the hit)
        try:
            for hit in opinion_db_spotlight_results(
                    db, self._query, limit=3, read_text=False):
                shown.append((self._add_saved_opinion(db, hit), hit))
        finally:
            self._finish()
        for item, hit in shown:
            scholar_id = str(hit.get("scholar_id") or "").strip()
            if not scholar_id:
                continue
            if not self._current():
                return
            try:
                settled = bluebook_saved_opinion_name(
                    db, {**hit, "name": hit.get("stored_name") or ""}).strip()
            except Exception as exc:
                print(f"[spotlight-db] naming {scholar_id} failed: {exc}")
                continue
            if settled and settled != item["caseName"]:
                item["caseName"] = settled
                self._rows.post(self._rows.rename_saved,
                                f"scholar:{scholar_id}", settled)

    def _add_saved_opinion(self, db, hit: dict) -> dict:
        """Post a saved opinion's row; return the item its opener reads, for
        its name to be settled in."""
        name = str(hit.get("name") or "").strip()
        court_id = str(hit.get("court") or "").strip().lower()
        year = str(hit.get("year") or "").strip()
        cites = hit.get("cites") or []
        cite = str(hit.get("cite") or (cites[0] if cites else ""))
        scholar_id = str(hit.get("scholar_id") or "").strip()
        item = {
            "caseName": name,
            "citation": list(cites),
            "dateFiled": f"{year}-01-01" if year else "",
            "court_id": court_id,
        }
        # A saved merits opinion is up at once; a saved order waits for
        # Scholar like CourtListener's rows.
        add = (self._rows.add
               if int(hit.get("size") or 0) >= SAVED_SCOTUS_OPINION_BYTES
               else self._rows.add_after_scholar)
        self._rows.post(
            add, "opiniondb", court_id, name, cite, year, "Opinion database",
            lambda: self._app.case_opener.saved_opinion(
                db, scholar_id, cite, item),
            opinion_id=f"scholar:{scholar_id}" if scholar_id else "",
            snippet=str(hit.get("snippet") or ""))
        return item

    # -- Google Scholar ---------------------------------------------------

    def _ask_scholar(self) -> None:
        rows = self._rows
        try:
            fetcher = self._app.scholar_fetcher() if self._has_scholar else None
            if fetcher is not None:
                self._add_scholar_page(self._scholar_page(fetcher))
        finally:
            # Scholar has answered, one way or another: the Supreme Court
            # rows held back for it follow its own rows now.
            rows.post(rows.release_held)
            rows.finished()
            self._scholar_done.set()
            rows.post(rows.scholar_rows_up)

    def _scholar_page(self, fetcher) -> list:
        """Scholar's first page for the query.  Its rows of cases it has only
        the citation of come too ("[CITATION] Palsgraf Case"): a page of
        nothing else is kept only if no other form of the query finds an
        opinion."""
        page: list = []
        for query in self._variants:
            try:
                found = fetcher.search_cases(query, limit=10, citations=True)
            except Exception as exc:
                print(f"[spotlight] Google Scholar: {exc}")
                found = []
            if any(getattr(r, "url", "") for r in found):
                page = found
                break
            page = page or found
        last_suggestion = getattr(fetcher, "last_suggestion", None)
        if page and callable(last_suggestion):
            try:
                self._rows.scholar_suggested = str(last_suggestion() or "")
            except Exception:
                pass
        return page

    def _add_scholar_page(self, page: list) -> None:
        rows = self._rows
        rows.scholar_returned = True
        # Keep the page as Scholar ranked it, before any of our filtering: if
        # the filters leave the dropdown empty, this is what the query gets
        # read as a phrase against — its opinions, which a phrase can be found
        # in.
        rows.scholar_page = [r for r in page if getattr(r, "url", "")]
        if self._kind == "phrase":
            # Read as a phrase from the start: Scholar's page is the answer,
            # in Scholar's own order, and goes up as it is.
            rows.post(rows.show_phrase_page, True)
            return
        # A case Scholar knows only by its citation is listed when it is cited
        # often enough to be a case and static.case.law is likely to have it —
        # opened from there; any other such row is not.
        case_law_cites = {id(r): scholar_citation_case_law_cite(r)
                          for r in page if not getattr(r, "url", "")}
        results = self._rank_scholar(
            [r for r in page
             if getattr(r, "url", "") or case_law_cites.get(id(r))])
        # Scholar's own first result is a case of that name: words read as a
        # name are its name, not a phrase (see spotlight_phrase_page).
        rows.scholar_top_listed = bool(page) and any(
            r is page[0] for r in results)
        for result in results:
            case_law_cite = case_law_cites.get(id(result))
            if case_law_cite:
                self._add_case_law_citation(result, case_law_cite)
                continue
            # The case's own reporter citation sits in the source byline.
            cite = scholar_result_cite(result)
            rows.post(
                rows.add, "scholar", scholar_source_to_court_id(result.source),
                result.title, cite, scholar_source_year(result.source),
                "Scholar", self._app.case_opener.scholar_result(result, cite),
                opinion_id=scholar_result_identity(result.url),
                snippet=result.snippet)

    def _rank_scholar(self, results: list) -> list:
        if self._typed_cite:
            # A reporter citation in the query pins the case, so keep Google
            # Scholar's own relevance order (top few) — of the results that
            # are the cited case: its full-text search answers "2 Va 319" with
            # "319 U.S. 624" and opinions that merely cite the page.
            from google_scholar import bears_citation
            return [r for r in results
                    if any(bears_citation(r, c) for c in self._cites)][:3]
        # Just a name: Google Scholar, like CourtListener, ranks on the whole
        # opinion text, so rank the entire first page of its results the way
        # the CourtListener name passes are ranked: score each title's
        # closeness to the query and drop the weak ones, order by match tier
        # (the caption as typed beats a swapped caption beats a one-party
        # match) then by closeness — Scholar's own relevance order stands in
        # for CourtListener's citation-count tiebreak — and keep only the best
        # tier present; then lead each Supreme Court case with its merits
        # opinion rather than an order under the same caption.  Up to the best
        # six are shown (the scholar bucket cap); a couple of spares are kept
        # past those so a duplicate of a case another source already listed
        # can be replaced.  Results found only by the words Scholar suggested
        # are ranked against those words, not the misspelled ones typed.
        return rank_scholar_spotlight_results(
            self._rows.scholar_suggested or self._query, results,
            BUCKET_CAPS["scholar"] + 2)

    def _add_case_law_citation(self, result, case_law_cite: str) -> None:
        """A case Scholar has only the citation of.  Its name there is what it
        was cited as ("Palsgraf Case"), so the row is renamed from
        static.case.law's record once that is read — sent for now, whether the
        row stands or takes over another source's — and the case opens by the
        name it has then."""
        facts = {"name": result.title, "found": {}, "read": threading.Event()}

        def read_record() -> None:
            try:
                found = case_law_row_details(case_law_cite, facts["name"])
            except Exception as exc:
                print(f"[spot-caselaw] {case_law_cite!r}: {exc}")
                found = {}
            if found.get("name"):
                facts["name"] = found["name"]
            facts["found"] = found
            facts["read"].set()

        def details() -> dict:
            facts["read"].wait(30)
            return facts["found"]

        threading.Thread(target=read_record, daemon=True).start()
        year = scholar_source_year(result.source)
        self._rows.post(
            self._rows.add, "caselaw",
            scholar_source_to_court_id(result.source), result.title,
            case_law_cite, year, "static.case.law",
            self._app.case_opener.case_law_citation(case_law_cite, facts, year),
            details=details, also_cites=scholar_result_cite(result))

    # -- CourtListener ----------------------------------------------------

    def _ask_courtlistener(self) -> None:
        try:
            for bucket, item, at_once in cl_rows_as_they_come(
                    self._cl_batches()):
                self._add_courtlistener(bucket, item, at_once)
        finally:
            self._finish()

    def _cl_batches(self):
        """CourtListener's hits as lists of ``(bucket, item)``, *bucket* the
        court tier that caps how many of them are shown."""
        if self._client is None:
            return []
        if self._kind == "phrase":
            return [[("phrase", it) for it in self._cl_phrase()]]
        if self._typed_cite:
            return [[("cl", it) for it in self._cl_cited()]]
        # Just words (a case name): CourtListener gives the name no weight
        # over the body text, so rank by case-name closeness across the court
        # hierarchy — Supreme Court (up to 3), federal courts of appeals (up
        # to 2), state courts of last resort (up to 2) — or a single named
        # jurisdiction when the query gives one ("... (7th Cir. 2009)").  The
        # matches as captioned go up as each of its searches answers, not when
        # the slowest has.
        return cl_name_search_batches(self._client, self._query)

    def _cl_search(self, query: str, **options) -> list:
        """CourtListener's first page for *query*, without the Supreme
        Court's orders."""
        data = self._client.search(query, type="o", page_size=10, **options)
        return [it for it in (data.get("results") or [])
                if not is_scotus_order_item(it)]

    def _cl_phrase(self) -> list:
        """A phrase is Google Scholar's to answer.  CourtListener's full text
        is searched for it only when Scholar has nothing — blocked, or a
        genuine miss — or is too slow to say; its snippets, highlighted, show
        the words where they fall."""
        self._scholar_done.wait(SPOTLIGHT_PHRASE_CL_WAIT_S)
        if self._rows.scholar_page or not self._current():
            return []
        try:
            results = self._cl_search(self._query, highlight=True)
        except Exception as exc:
            print(f"[spotlight] CourtListener phrase search failed: {exc}")
            return []
        self._rows.cl_phrase_rows = bool(results)
        return results

    def _cl_cited(self) -> list:
        """A reporter citation ("2 Va. 319"): resolve it precisely via
        citation-lookup first — full-text search often mismatches a bare
        citation — and fall back to a plain search only if that finds
        nothing."""
        for cite in self._cites:
            try:
                # 300: several cases bear the citation ("2 Va. 319" is
                # Pleasants v. Pleasants and two others to CourtListener) —
                # every one of them is a row for the reader to choose from.
                found = [item_from_cluster(cluster)
                         for entry in self._client.lookup_citation(cite)
                         if entry.get("status") in (200, 300)
                         for cluster in entry.get("clusters") or []]
            except Exception as exc:
                print(f"[spotlight] CourtListener's lookup of {cite}: {exc}")
                found = []
            if found:
                return found
        for query in self._variants:
            try:
                found = self._cl_search(query)
            except Exception as exc:
                print(f"[spotlight] CourtListener: {exc}")
                found = []
            if found:
                return found[:3]
        return []

    def _add_courtlistener(self, bucket: str, item: dict,
                           at_once: bool) -> None:
        name = re.sub(
            r"<[^>]+>", "",
            item.get("caseName") or item.get("case_name") or "").strip()
        court_id = str(
            item.get("court_id") or item.get("court") or "").strip().lower()
        date = item.get("dateFiled") or item.get("date_filed") or ""
        opinion_id = courtlistener_opinion_id(item)
        # A phrase match keeps its search snippet, the words where they fall,
        # rather than the opinion's opening paragraph.
        is_phrase = bucket == "phrase"
        # A Supreme Court hit that is plainly the one opinion under its
        # caption has nothing to wait for Scholar for (at_once).
        add = self._rows.add if at_once else self._rows.add_after_scholar
        self._rows.post(
            add, bucket, court_id, name, pick_citation(item.get("citation", [])),
            date[:4] if len(date) >= 4 else "",
            "CourtListener (phrase match)" if is_phrase else "CourtListener",
            lambda: self._app.case_opener.courtlistener_result(
                item, name=name),
            opinion_id=("" if opinion_id is None
                        else f"courtlistener:{opinion_id}"),
            snippet=courtlistener_result_snippet(item),
            details=None if is_phrase else lambda: self._cl_preview(item))

    def _cl_preview(self, item: dict) -> str:
        """The opening paragraph of a CourtListener hit's opinion, kept for the
        session (worker thread)."""
        opinion_id = courtlistener_opinion_id(item)
        key = (f"opinion:{opinion_id}" if opinion_id is not None
               else f"cluster:{item.get('cluster_id') or item.get('id')}")
        preview = _PREVIEWS.get(key)
        if preview is None:
            preview = (printed_preview(item)
                       or courtlistener_full_opinion_preview(
                           self._client, item))
            if preview:
                _PREVIEWS[key] = preview
        return preview
