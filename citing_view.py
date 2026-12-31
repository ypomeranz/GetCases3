"""The side panel's list of the cases citing the one in the window, with the
controls that order it and narrow it to some years or courts (what it lists
comes from citing_cases)."""

from __future__ import annotations

import re
import threading
import tkinter as tk
from dataclasses import replace
from tkinter import ttk
from typing import Callable, Optional

import citing_cases
import citing_place
import citing_warnings
import treatment_search
import us_reports_cites
import widgets
from case_treatment import NamedCase
from citing_place import CitingPlace
from citing_rows import (
    Row,
    cause_cite,
    cl_row,
    heading,
    none_found,
    scholar_ids,
    scholar_row,
)
from court_catalog import COURT_BLUEBOOK, all_court_ids, court_id_named
from court_picker import CourtPickerDialog
from kept_searches import KeptCourtListener, KeptScholar, KeptSearches
from panel_views import CaseWindow
from scholar_cases import scholar_source_cite
from side_panel import SidePanel
from widgets import ui_mini_button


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
        self._kept = KeptSearches()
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
        client, scholar = around.client(), self._scholar()
        # What they said within the week is not asked of them again.
        if client is not None:
            client = KeptCourtListener(client, self._kept)
        if scholar is not None:
            scholar = KeptScholar(scholar, self._kept)

        def target() -> Optional[citing_cases.CourtListenerTarget]:
            ids = us_reports_cites.cited_opinion_ids(
                client, dict(case.item), name, cite)
            if not ids:
                return None
            return citing_cases.CourtListenerTarget(
                client, ids,
                cites + [n for n in (name, case.record_name()) if n])

        return citing_cases.CitingLookup(
            scholar=scholar,
            scholar_ids=scholar_ids(
                case.scholar_url, around.app.opinions.get(wait=False),
                name, cites),
            citation=cite, name=name,
            year=str(case.year or "").strip() or case.record_date()[:4],
            courtlistener=target if client is not None else None)

    def _named(self) -> NamedCase:
        """The case itself, as those citing it name it."""
        case = self._around.case()
        return NamedCase([case.name, case.record_name()], case.every_cite(),
                         str(case.year or "").strip()
                         or case.record_date()[:4])

    def _new_warnings(self, lookup) -> citing_warnings.Warnings:
        """The search for the citing cases that overruled or questioned the
        case, on Google Scholar and CourtListener both, whichever the list is
        from: each finds some that the other does not."""
        around, case = self._around, self._around.case()
        court = "scotus" if case.is_scotus else court_id_named(str(
            case.court_id or case.item.get("court_id") or ""))
        named = self._named()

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

    def _look_again(self) -> None:
        """Ask for the list and its warnings anew, whatever is kept."""
        self._kept, self._lookup = KeptSearches(anew=True), None
        self._load(0)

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
            day = self._kept.day()
            if day and not self._loading and not page.failed:
                note(f"As it was on {day}.")
                panel.link("Look again", self._look_again)
                body.insert("end", "\n")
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
            row = self._scholar_row(warned.result, warned.passage)
        else:
            row = self._cl_row(warned.result, (), warned.passage)._replace(
                note=f"In a {warned.writing}" if warned.writing else "")
        return row._replace(warning=citing_warnings.says(warned.sign))

    def _scholar_row(self, case, passage: Optional[list] = None) -> Row:
        """A case on Scholar's list, quoting *passage* or what the list
        does."""
        cite = scholar_source_cite(case.source or "")
        passage = case.passage if passage is None else passage
        return scholar_row(case)._replace(
            open=(lambda: self._open_scholar_case(case, cite, passage))
            if case.url or cite else None,
            passage=passage, warning=self._says(passage))

    def _cl_row(self, result: dict, opinion_ids,
                passage: Optional[list] = None) -> Row:
        """One of CourtListener's search results, the same way."""
        row = cl_row(result, opinion_ids)
        passage = row.passage if passage is None else passage
        item = dict(result, caseName=row.name)
        return row._replace(open=lambda: self._open_cl_case(item, passage),
                            passage=passage, warning=self._says(passage))

    # -- opening one -------------------------------------------------------------

    def _seek(self, passage: list, **known) -> None:
        """The citing case *known* so is to open where it cites the case: at
        the *passage* its row quotes, if it quotes one."""
        citing_place.seek(CitingPlace(passage, self._named()), **known)

    def _open_scholar_case(self, case, cite: str, passage: list) -> None:
        """Open a case on Scholar's list the way a hit in the main window's
        Scholar column opens — its scan when the reporter view is on, else its
        text from Scholar — or, where Scholar holds only its citation, the way
        a citation in an opinion is followed."""
        app, status = self._around.app, self._around.status
        if app is None:
            return
        status(f"Opening {case.title}…")
        self._seek(passage, url=case.url, cites=[cite])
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
        cite = cause_cite(cited)
        if app is None or not cite:
            status("GetCases cannot tell where that case is reported.")
            return
        self._seek([], cites=[cite])
        app.follow_citation(self._around.window, ("cite", cite),
                            status=status, snippet=cited)

    def _open_cl_case(self, item: dict, passage: list) -> None:
        """Open a case on CourtListener's list the way the main window opens
        one of its results."""
        app, status = self._around.app, self._around.status
        if app is None:
            return
        status(f"Opening {item['caseName']}…")
        self._seek(passage, item=item)
        app.case_opener.courtlistener_result(item, status=status)
