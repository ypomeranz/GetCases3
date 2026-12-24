"""The side panel's list of the cases citing the one in the window, with the
controls that order it and narrow it to some years or courts (what it lists
comes from citing_cases)."""

from __future__ import annotations

import re
import threading
import tkinter as tk
from dataclasses import replace
from tkinter import ttk
from typing import Callable, NamedTuple, Optional

import citing_cases
import citing_warnings
import opinion_db
import treatment_search
import us_reports_cites
import widgets
from bluebook_names import normal_case_caption
from case_matching import NAME_MATCH_MIN, name_match_score
from case_treatment import NamedCase
from cite_forms import decision_date_paren, pick_citation
from court_catalog import COURT_BLUEBOOK, all_court_ids, court_id_named
from court_hints import (
    scholar_byline_trial_court,
    scholar_source_segments,
    scholar_source_to_court_id,
    scholar_source_year,
)
from court_picker import CourtPickerDialog
from panel_views import CaseWindow
from scholar_cases import scholar_source_cite
from side_panel import SidePanel
from widgets import ui_mini_button

_SOURCES = {citing_cases.SCHOLAR: "Google Scholar",
            citing_cases.COURTLISTENER: "CourtListener"}


class Row(NamedTuple):
    """A citing case as it is listed."""

    name: str
    #: Its citation, court and date.
    where: str
    #: Scholar's bars, 0 to 3, for how much it discusses the case cited.
    depth: int
    #: What the bars mean, and what else there is to say of it.
    note: str
    #: The passage citing the case: ``(words, whether they name it)``.
    passage: list
    #: Opens it, or None where there is nothing to open it by.
    open: Optional[Callable[[], None]]
    #: What it says became of the case cited, if that: "Says it was
    #: overruled".
    warning: str = ""


def heading(page) -> str:
    """Where the list is from, how many cases it holds, which of them are on
    show, and in what order."""
    source = _SOURCES.get(page.source, "")
    if not source or not page.cases:
        return source
    first = page.index * citing_cases.PAGE_SIZE + 1
    parts = [source]
    if page.total:
        many = f"{page.total:,} citing case" + ("" if page.total == 1
                                                else "s")
        parts.append(f"about {many}" if page.total_estimated else many)
    parts.append(f"{first}–{first + len(page.cases) - 1}")
    if page.newest_first:
        parts.append("newest first")
    return " · ".join(parts)


def none_found(page, filters) -> str:
    """Why *page* has no cases on it."""
    if page.source == citing_cases.SCHOLAR and filters.courts:
        import google_scholar
        if google_scholar.scholar_jurisdiction_value(filters.courts) is None:
            return "Google Scholar does not carry the courts chosen."
    if page.index > 0:
        return "No more citing cases."
    if filters.year_from or filters.year_to or filters.courts:
        return "No citing cases in the years or courts chosen."
    return "No citing cases found."


def scholar_ids(url: str, db, name: str, cites: list[str]) -> list[str]:
    """The ids Scholar may list a case's citing cases under: that of the
    opinion open at *url*, then those the opinion database *db* holds for the
    case — the one stored at its citation that answers to its *name* (or, with
    no name to go on, the only one stored there)."""
    own = opinion_db.scholar_id_from_url(url or "")
    ids = [own] if own else []
    if db is None:
        return ids
    for cite in cites[:3]:
        try:
            hits = db.find(cite)
        except Exception as exc:
            print(f"[citing] looking for {cite} in the saved opinions: {exc}")
            continue
        for hit in hits:
            sid = str(hit.get("scholar_id") or "")
            if not sid or sid in ids:
                continue
            if (len(hits) == 1 and not name) or (
                    name and name_match_score(name, str(hit.get("name") or ""))
                    >= NAME_MATCH_MIN):
                ids.append(sid)
    return ids


class CitingView:
    """The cases citing the case in the window, ten at a time, looked for only
    when the view is first chosen.  ``scholar()`` answers the Google Scholar
    fetcher, or None where there is none to ask."""

    def __init__(self, panel: SidePanel, around: CaseWindow,
                 scholar: Callable) -> None:
        self._panel = panel
        self._around = around
        self._scholar = scholar
        self._lookup: Optional[citing_cases.CitingLookup] = None
        self._warnings: Optional[citing_warnings.Warnings] = None
        self._filters = citing_cases.Filters()
        self._page: Optional[citing_cases.CitingPage] = None
        self._loading = False
        self._asked = 0         # which request for a page is the latest
        self._bar: Optional[ttk.Frame] = None

    def show(self) -> None:
        if self._page is None and not self._loading:
            self._load(0)
        else:
            self._render()

    # -- finding them --------------------------------------------------------

    def _new_lookup(self) -> citing_cases.CitingLookup:
        """Google Scholar's list, found by the ids known for the case or by
        its citation, else CourtListener's citation graph (without a token,
        CourtListener is not asked, and the panel says so)."""
        around, case = self._around, self._around.case()
        cites = case.every_cite()
        cite = cites[0] if cites else ""
        name = case.name or case.record_name()
        client = around.client()

        def target() -> Optional[citing_cases.CourtListenerTarget]:
            ids = us_reports_cites.cited_opinion_ids(
                client, dict(case.item), name, cite)
            if not ids:
                return None
            return citing_cases.CourtListenerTarget(
                client, ids,
                cites + [n for n in (name, case.record_name()) if n])

        return citing_cases.CitingLookup(
            scholar=self._scholar(),
            scholar_ids=scholar_ids(
                case.scholar_url, around.app.opinions.get(wait=False),
                name, cites),
            citation=cite, name=name,
            year=str(case.year or "").strip() or case.record_date()[:4],
            courtlistener=target if client is not None else None)

    def _new_warnings(self, lookup) -> citing_warnings.Warnings:
        """The search for the citing cases that overruled or questioned the
        case, on Google Scholar and CourtListener both, whichever the list is
        from: each finds some that the other does not."""
        around, case = self._around, self._around.case()
        court = "scotus" if case.is_scotus else court_id_named(str(
            case.court_id or case.item.get("court_id") or ""))
        named = NamedCase([case.name, case.record_name()], case.every_cite(),
                          str(case.year or "").strip()
                          or case.record_date()[:4])

        def scholar(asked: bool) -> Optional[treatment_search.Found]:
            listed = lookup.scholar_list()
            return listed and treatment_search.find_on_scholar(
                *listed, named, court_id=court, quiet=not asked)

        def courtlistener(_asked: bool) -> Optional[treatment_search.Found]:
            target = lookup.target()
            return target and treatment_search.find(
                target.client, target.opinion_ids, named, court_id=court)

        sources = {treatment_search.SCHOLAR: scholar}
        if around.client() is not None:
            sources[treatment_search.COURTLISTENER] = courtlistener
        return citing_warnings.Warnings(named, court, sources, around.post,
                                        self._warned)

    def _warned(self) -> None:
        """There is something new in the warnings: show it."""
        try:
            if self._panel.view is not self:
                return
            # They stand at the head of a list the reader may have started
            # down: keep the line at the top of the panel there.
            text = self._panel.text
            line, lines = (int(text.index(at).split(".")[0])
                           for at in ("@0,0", "end"))
            self._render()
            if line > 1:
                now = int(text.index("end").split(".")[0])
                text.yview(f"{max(1, now - (lines - line))}.0")
        except tk.TclError:
            pass                    # the window closed while it was read

    def _load(self, index: int, first=None) -> None:
        """Read the *index*-th page under the filters set, on a worker.
        *first* — the lookup's retry_scholar or use_courtlistener — runs on
        the worker ahead of it: those wait for a page already being read."""
        self._asked += 1
        asked = self._asked
        if self._lookup is None:
            self._lookup = self._new_lookup()
            self._warnings = self._new_warnings(self._lookup)
        lookup, filters = self._lookup, self._filters
        self._loading = True
        self._render()

        def run() -> None:
            try:
                if first is not None:
                    first(lookup)
                page = lookup.page(filters, index)
            except Exception as exc:
                print(f"[citing] {exc}")
                page = citing_cases.CitingPage(
                    "", [], index, failed=True,
                    note=f"The citing cases could not be read ({exc}).")
            self._around.post(self._take, asked, page)

        threading.Thread(target=run, daemon=True).start()

    def _take(self, asked: int, page) -> None:
        """Take a page read on the worker — unless the reader has since asked
        for another — and show it if the view is still up."""
        if asked != self._asked:
            return
        self._loading = False
        self._page = page
        # After the list, which they would hold up: an account may be
        # allowed only a few requests a minute.
        if self._warnings is not None:
            self._warnings.look()
        try:
            if page.source and self._bar is not None:
                # The order the list is in, which the source chose unless the
                # reader did.
                self._sort.set("Date" if page.newest_first else "Relevance")
            if self._panel.view is self:
                self._render()
        except tk.TclError:
            pass                    # the window closed while it was read

    # -- the controls --------------------------------------------------------

    def controls(self, parent: tk.Misc) -> ttk.Frame:
        """The order the list is in (Scholar's own, by relevance, or newest
        first), the years it spans and the courts it is narrowed to."""
        if self._bar is not None:
            return self._bar
        modern = widgets.CTK_AVAILABLE
        muted = "ModernMuted.TLabel" if modern else "TLabel"
        self._bar = bar = ttk.Frame(parent)
        top = ttk.Frame(bar)
        top.pack(fill="x")
        ttk.Label(top, text="Sort", style=muted).pack(side="left")
        self._sort = ttk.Combobox(
            top, state="readonly", width=9, values=("Relevance", "Date"),
            style="Modern.TCombobox" if modern else "TCombobox")
        self._sort.current(0)
        self._sort.pack(side="left", padx=(6, 0))
        self._sort.bind("<<ComboboxSelected>>",
                        lambda _e: self._sort_chosen())
        self._courts = ui_mini_button(top, self._courts_label(),
                                      command=self._pick_courts, width=104)
        self._courts.pack(side="right")

        years = ttk.Frame(bar)
        years.pack(fill="x", pady=(4, 0))
        ttk.Label(years, text="Years", style=muted).pack(side="left")
        self._from = tk.StringVar(master=bar)
        self._to = tk.StringVar(master=bar)
        for var in (self._from, self._to):
            if var is self._to:
                ttk.Label(years, text="to", style=muted).pack(
                    side="left", padx=4)
            entry = ttk.Entry(years, width=6, textvariable=var,
                              style="Modern.TEntry" if modern else "TEntry")
            entry.pack(side="left", padx=(6, 0) if var is self._from else 0)
            entry.bind("<Return>", lambda _e: self._years_entered())
            entry.bind("<FocusOut>", lambda _e: self._years_entered())
        ui_mini_button(years, "Clear", command=self._clear,
                       width=52).pack(side="right")
        return bar

    def _courts_label(self) -> str:
        courts = self._filters.courts
        if not courts:
            return "Courts: All ▾"
        if len(courts) > 1:
            return f"Courts: {len(courts)} ▾"
        court, = courts
        label = "SCOTUS" if court == "scotus" else COURT_BLUEBOOK.get(
            court, court)
        return f"Courts: {label} ▾"

    def _narrow(self, **changes) -> None:
        """Narrow or reorder the list, back to its first page."""
        filters = replace(self._filters, **changes)
        if filters == self._filters:
            return
        self._filters = filters
        self._courts.configure(text=self._courts_label())
        self._from.set(str(filters.year_from or ""))
        self._to.set(str(filters.year_to or ""))
        self._load(0)

    def _sort_chosen(self) -> None:
        by_date = self._sort.get() == "Date"
        page = self._page
        if (self._filters.by_date is None and page is not None
                and page.source and page.newest_first == by_date):
            return          # the order the list is in already
        self._narrow(by_date=by_date)

    def _years_entered(self) -> None:
        """The years typed in, once they make a span: each blank or a year,
        the earlier first however they were typed."""
        years: list[Optional[int]] = []
        for var in (self._from, self._to):
            text = var.get().strip()
            if text and not re.fullmatch(r"1[6-9]\d\d|20\d\d", text):
                self._around.status(
                    "Citing cases: a year is four figures, like 1973.")
                return
            years.append(int(text) if text else None)
        low, high = years
        if low and high and low > high:
            low, high = high, low
        self._from.set(str(low or ""))
        self._to.set(str(high or ""))
        self._narrow(year_from=low, year_to=high)

    def _pick_courts(self) -> None:
        def chosen(selected: set) -> None:
            if selected >= all_court_ids():
                selected = set()        # every court is no narrowing
            self._narrow(courts=frozenset(selected))

        CourtPickerDialog(self._around.window, set(self._filters.courts),
                          chosen)

    def _clear(self) -> None:
        """Every year and court again (the order stays as chosen)."""
        self._from.set("")
        self._to.set("")
        self._narrow(year_from=None, year_to=None, courts=frozenset())

    # -- the list --------------------------------------------------------------

    def _render(self) -> None:
        """Write the page in hand into the panel: where the list is from, the
        cases, and the way to the pages either side."""
        panel, page = self._panel, self._page
        panel.set_title("Citing Cases")
        body = panel.begin()

        def note(text: str) -> None:
            if text:
                body.insert("end", text + "\n", ("lbl",))

        def offer(text: str, *load) -> None:
            panel.link(text, lambda: self._load(*load))
            body.insert("end", "\n")

        if self._loading:
            note("Looking for the cases citing this one…" if page is None
                 else "Loading…")
        if page is not None and self._warnings is not None:
            self._warnings.write(
                panel, body, lambda warned: self._write_row(
                    body, self._warned_row(warned)),
                self._open_cause, brief=page.index > 0)
        if page is not None:
            note(heading(page))
            note(page.note)
            scholars = page.source == citing_cases.SCHOLAR
            if page.failed:
                offer("Try again", page.index)
            if page.failed and scholars:
                offer("Show CourtListener's instead", 0,
                      citing_cases.CitingLookup.use_courtlistener)
            if self._lookup is not None and self._lookup.scholar_unanswered:
                offer("Try Google Scholar again", 0,
                      citing_cases.CitingLookup.retry_scholar)
            if not page.cases and not page.failed and page.source:
                note(none_found(page, self._filters))
            for case in page.cases:
                self._write_row(body, self._scholar_row(case) if scholars
                                else self._cl_row(case, page.opinion_ids))
            self._write_pages(body, page)
        panel.finish()

    def _write_row(self, body: tk.Text, row: Row) -> None:
        if row.open is not None:
            self._panel.link(row.name, row.open, "cname")
        else:
            body.insert("end", row.name, ("cname",))
        body.insert("end", "\n")
        if row.where:
            body.insert("end", row.where + "\n", ("lbl",))
        if row.warning:
            body.insert("end", f"⚠ {row.warning}\n", ("cwarn",))
        if row.depth:
            body.insert("end", "▮" * row.depth + "▯" * (3 - row.depth),
                        ("cdepth",))
            body.insert("end", " ")
        if row.depth or row.note:
            body.insert("end", row.note + "\n", ("lbl",))
        for words, names_it in row.passage:
            body.insert("end", words,
                        ("cpass", "chit") if names_it else ("cpass",))
        if row.passage:
            body.insert("end", "\n", ("cpass",))

    def _write_pages(self, body: tk.Text, page) -> None:
        """The way to the pages before and after."""
        if page.index > 0:
            self._panel.link("◀ Previous 10",
                             lambda: self._load(page.index - 1), "cnav")
        if page.index > 0 and page.has_next:
            body.insert("end", "      ", ("cnav",))
        if page.has_next:
            self._panel.link("Next 10 ▶",
                             lambda: self._load(page.index + 1), "cnav")
        if page.index > 0 or page.has_next:
            body.insert("end", "\n", ("cnav",))

    def _says(self, passage: list) -> str:
        """What a listed case's *passage* says became of the case, where it
        is grave."""
        if self._warnings is None or not passage:
            return ""
        sign = self._warnings.read("".join(words for words, _hit in passage))
        return citing_warnings.says(sign) if citing_warnings.grave(sign) else ""

    def _warned_row(self, warned) -> Row:
        """A case among the warnings."""
        if warned.source == treatment_search.SCHOLAR:
            row = self._scholar_row(warned.result)
        else:
            row = self._cl_row(warned.result, ())._replace(
                note=f"In a {warned.writing}" if warned.writing else "")
        return row._replace(passage=warned.passage,
                            warning=citing_warnings.says(warned.sign))

    def _scholar_row(self, case) -> Row:
        """A case on Scholar's list."""
        source = case.source or ""
        cite = scholar_source_cite(source)
        court_id = scholar_source_to_court_id(source)
        segments = scholar_source_segments(source)
        byline = re.sub(r",?\s*(1[6-9]\d{2}|20\d{2})\s*$", "",
                        segments[-1]).strip() if segments else ""
        if court_id == "scotus":
            court = "Supreme Court"
        else:
            court = (COURT_BLUEBOOK.get(court_id or "", "")
                     or scholar_byline_trial_court(byline) or byline)
        notes = []
        if case.depth:
            notes.append(re.sub(r"\bcited case\b", "it",
                                case.depth_label or "Discusses it"))
        if case.cited_by:
            notes.append(f"Cited by {case.cited_by:,}")
        return Row(
            # Scholar prints some captions in capitals ("FUND TEXAS CHOICE v.
            # DESKI"); the list reads them in ordinary case.
            normal_case_caption(case.title) or case.title,
            " · ".join(p for p in (cite, court, scholar_source_year(source))
                       if p),
            case.depth, " · ".join(notes), case.passage,
            (lambda: self._open_scholar_case(case, cite))
            if case.url or cite else None, self._says(case.passage))

    def _cl_row(self, result: dict, opinion_ids) -> Row:
        """One of CourtListener's search results."""
        clean = citing_cases.clean_text
        name = clean(result.get("caseName") or result.get("caseNameFull"))
        name = normal_case_caption(name) or name or "(untitled)"
        cites = [clean(c) for c in result.get("citation") or []]
        court_id = str(result.get("court_id") or "").strip().lower()
        court = ("Supreme Court" if court_id == "scotus"
                 else clean(result.get("court_citation_string"))
                 or COURT_BLUEBOOK.get(court_id, "")
                 or clean(result.get("court")))
        date = (decision_date_paren({"dateFiled": result.get("dateFiled")}, [])
                or str(result.get("dateFiled") or "")[:4])
        passage, writing = citing_cases.cl_passage(result, opinion_ids)
        item = dict(result, caseName=name)
        return Row(
            name,
            " · ".join(p for p in (pick_citation([c for c in cites if c]),
                                   court, date) if p),
            0, f"In a {writing}" if writing else "", passage,
            lambda: self._open_cl_case(item), self._says(passage))

    # -- opening one -------------------------------------------------------------

    def _open_scholar_case(self, case, cite: str) -> None:
        """Open a case on Scholar's list the way a hit in the main window's
        Scholar column opens — its scan when the reporter view is on, else its
        text from Scholar — or, where Scholar holds only its citation, the way
        a citation in an opinion is followed."""
        app, status = self._around.app, self._around.status
        if app is None:
            return
        status(f"Opening {case.title}…")
        if case.url:
            from google_scholar import ScholarResult
            result = ScholarResult(title=case.title, url=case.url,
                                   source=case.source)
            app.case_opener.scholar_result(result, cite)()
        else:
            app.follow_citation(self._around.window, ("cite", cite),
                                status=status,
                                snippet=f"{case.title}, {cite}")

    def _open_cause(self, cited: str) -> None:
        """Open the case that overruled this one, as it is *cited*."""
        app, status = self._around.app, self._around.status
        m = re.search(r"\d+ [A-Z][\w.'’ ]*? \d+(?!\w)", cited)
        if app is None or m is None:
            status("GetCases cannot tell where that case is reported.")
            return
        app.follow_citation(self._around.window, ("cite", m[0]),
                            status=status, snippet=cited)

    def _open_cl_case(self, item: dict) -> None:
        """Open a case on CourtListener's list the way the main window opens
        one of its results."""
        app, status = self._around.app, self._around.status
        if app is None:
            return
        status(f"Opening {item['caseName']}…")
        app.case_opener.courtlistener_result(item, status=status)
