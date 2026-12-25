"""The main window: a search of CourtListener and Google Scholar side by side.

CourtListener's results are on the left, the Supreme Court's likely minor
orders apart below them, and Google Scholar's on the right.  One row is
selected in all; a double click opens its case to be read.
"""

from __future__ import annotations

import re
import threading
import tkinter as tk
from tkinter import messagebox, ttk
from typing import NamedTuple, Optional

import case_download
import scholar_access
import settings_dialogs
from cite_forms import court_result_label, pick_citation
from court_catalog import COURT_BLUEBOOK, all_court_ids
from court_hints import scholar_source_year
from court_picker import CourtPickerDialog
from courtlistener import CourtListenerError
from scholar_cases import (
    case_law_row_details,
    scholar_citation_case_law_cite,
    scholar_result_cite,
)
from search_ranking import (
    courtlistener_result_snippet,
    courtlistener_search_pages,
    has_meaning,
    main_view_scotus_order,
)
from widgets import HoverTip

#: CourtListener's columns: key, heading, width, least width, alignment.
COLUMNS = (
    ("case_name", "Case Name", 310, 150, "w"),
    ("court", "Court", 70, 50, "center"),
    ("date_filed", "Date Filed", 85, 70, "center"),
    ("citation", "Citation", 140, 80, "w"),
    ("status", "Status", 110, 70, "w"),
)
SCHOLAR_COLUMNS = (
    ("case", "Case", 250, 120, "w"),
    ("source", "Court / Year", 140, 80, "w"),
)
#: How many of Google Scholar's results are asked for.
SCHOLAR_LIMIT = 15

MEANING_TIP = (
    "Finds CourtListener's cases by what you describe, not by the words you "
    "use: ask a question, or give the facts (\"can a landlord be liable when "
    "a tenant's dog bites a visitor\"). Cases with any words you put in "
    "quotation marks come first. A case's name or citation is still searched "
    "for as typed.")


class Search(NamedTuple):
    """What a search was asked for, as it stood when it started: Google
    Scholar's runs on a thread of its own, and must not see a court picked
    midway."""

    number: int
    query: str
    courts: frozenset
    date_from: Optional[str]
    date_to: Optional[str]
    #: The most of CourtListener's results to load, or None for all.
    limit: Optional[int]
    #: Whether CourtListener goes by what the query means, not its words.
    by_meaning: bool = False


def _untagged(text) -> str:
    """*text* without the marks round the words searched for."""
    return re.sub(r"<[^>]+>", "", str(text)).strip()


def result_row(item: dict) -> tuple:
    """What a CourtListener result shows in each of :data:`COLUMNS`."""
    return (
        _untagged(item.get("caseName") or item.get("case_name")
                  or "(unknown)"),
        court_result_label(item),
        item.get("dateFiled") or item.get("date_filed") or "",
        pick_citation(item.get("citation", [])),
        item.get("status") or item.get("precedentialStatus") or "")


class MainWindow:
    """The search window, on *app*'s root."""

    def __init__(self, app) -> None:
        self._app = app
        self._results: list = []            # CourtListener's
        self._scholar_results: list = []
        # The names static.case.law gives the rows Google Scholar has only
        # the citation of, by row.
        self._case_law_names: dict = {}
        self._courts: set = set()           # empty = all courts
        self._searching: Optional[threading.Thread] = None
        self._number = 0                    # of the latest search
        self._sorted_by: dict = {}          # tree → (column, reverse)

        ttk.Style().configure("Treeview", rowheight=28)
        self._build_search(app.root)
        self._build_results(app.root)

    def focus(self) -> None:
        self._query_entry.focus_set()

    # -- building it ----------------------------------------------------------

    def _build_search(self, root: tk.Misc) -> None:
        frame = ttk.LabelFrame(root, text="Search", padding=6)
        frame.pack(fill="x", padx=10, pady=(10, 4))

        row = ttk.Frame(frame)
        row.pack(fill="x", pady=(0, 4))
        ttk.Label(row, text="Query:").pack(side="left")
        self._query_var = tk.StringVar()
        self._query_entry = ttk.Entry(row, textvariable=self._query_var)
        self._query_entry.pack(side="left", padx=6, fill="x", expand=True)
        self._query_entry.bind("<Return>", lambda _e: self.search())
        self._search_btn = ttk.Button(row, text="Search",
                                      command=self.search)
        self._search_btn.pack(side="left", padx=(0, 4))
        self._by_meaning_var = tk.BooleanVar(value=False)
        by_meaning = ttk.Checkbutton(row, text="By meaning",
                                     variable=self._by_meaning_var)
        by_meaning.pack(side="left", padx=4)
        HoverTip(by_meaning, lambda: MEANING_TIP)

        row = ttk.Frame(frame)
        row.pack(fill="x")
        self._courts_btn_var = tk.StringVar(value="Courts: All ▾")
        ttk.Button(
            row, textvariable=self._courts_btn_var,
            command=lambda: CourtPickerDialog(root, self._courts,
                                              self._courts_picked),
        ).pack(side="left", padx=(0, 12))
        self._date_from_var = self._add_date(row, "Filed from:")
        self._date_to_var = self._add_date(row, "to:")
        ttk.Label(row, text="  CourtListener results:").pack(side="left")
        self._limit_var = tk.StringVar(value="20")
        ttk.Combobox(
            row, textvariable=self._limit_var, state="normal", width=5,
            values=("5", "10", "20", "50", "100", "200", "All"),
        ).pack(side="left", padx=4)

    @staticmethod
    def _add_date(row: tk.Misc, label: str) -> tk.StringVar:
        ttk.Label(row, text=label).pack(side="left")
        var = tk.StringVar()
        ttk.Entry(row, textvariable=var, width=12).pack(side="left", padx=4)
        return var

    def _build_results(self, root: tk.Misc) -> None:
        frame = ttk.LabelFrame(root, text="Results", padding=6)
        frame.pack(fill="both", expand=True, padx=10, pady=4)

        # The status line and the buttons are packed first, so that they show
        # however short the window is; above them a strip for the preview.
        bottom = ttk.Frame(frame)
        bottom.pack(side="bottom", fill="x", pady=(4, 0))
        self._download_btn = ttk.Button(
            bottom, text="Download PDF", state="disabled",
            command=self.download)
        self._download_btn.pack(side="right", padx=4)
        self._read_btn = ttk.Button(
            bottom, state="disabled", command=self.read,
            text="Scholar Text" + ("" if scholar_access.AVAILABLE
                                   else " (needs beautifulsoup4)"))
        self._read_btn.pack(side="right", padx=4)
        ttk.Label(bottom, textvariable=self._app._status_var, anchor="w").pack(
            side="left", fill="x", expand=True)

        preview = ttk.LabelFrame(frame, text="Preview", padding=2)
        preview.pack(side="bottom", fill="x", pady=(4, 0))
        self._preview_text = tk.Text(
            preview, wrap="word", height=4, state="disabled",
            font=("TkDefaultFont", 9), relief="flat", background="#f5f5f5")
        self._preview_text.pack(fill="x", expand=True)

        columns = ttk.PanedWindow(frame, orient="horizontal")
        columns.pack(fill="both", expand=True)

        left = ttk.Frame(columns)
        columns.add(left, weight=3)
        self._heading(left, "CourtListener").pack(anchor="w")
        # A double click opens the text to be read, not a download.  No right
        # click: a case's citing cases are its window's side panel's to show.
        self._tree = self._add_tree(
            left, COLUMNS, selected=self._courtlistener_row_selected,
            opens=self.read)
        line = ttk.Frame(left)
        line.pack(fill="x", pady=(4, 0))
        ttk.Separator(line, orient="horizontal").pack(fill="x")
        self._heading(line, "Likely minor orders").pack(
            anchor="w", pady=(2, 0))
        self._orders_tree = self._add_tree(
            left, COLUMNS, selected=self._courtlistener_row_selected,
            opens=self.read, height=4)
        for tree in (self._tree, self._orders_tree):
            for key, label, *_ in COLUMNS:
                tree.heading(key, command=lambda t=tree, k=key: self._sort(
                    t, k))

        right = ttk.Frame(columns)
        columns.add(right, weight=2)
        header = ttk.Frame(right)
        header.pack(fill="x")
        self._heading(header, "Google Scholar").pack(side="left")
        self._scholar_status_var = tk.StringVar(value="")
        ttk.Label(header, textvariable=self._scholar_status_var,
                  foreground="gray").pack(side="right")
        self._scholar_tree = self._add_tree(
            right, SCHOLAR_COLUMNS, selected=self._scholar_row_selected,
            opens=self.read)

    @staticmethod
    def _heading(parent: tk.Misc, text: str) -> ttk.Label:
        return ttk.Label(parent, text=text, foreground="gray",
                         font=("TkDefaultFont", 9, "italic"))

    @staticmethod
    def _add_tree(parent: tk.Misc, columns: tuple, *, selected, opens,
                  height: int = 0) -> ttk.Treeview:
        """A list of results with its scroll bar, *height* rows tall or
        filling what room there is.  *selected* is told, with the tree, of a
        row selected in it, and a double click *opens* the row."""
        frame = ttk.Frame(parent)
        frame.pack(fill="x" if height else "both", expand=not height)
        tree = ttk.Treeview(
            frame, columns=[column[0] for column in columns],
            show="headings", selectmode="browse",
            **({"height": height} if height else {}))
        for key, label, width, least, anchor in columns:
            tree.heading(key, text=label)
            tree.column(key, width=width, minwidth=least, anchor=anchor)
        bar = ttk.Scrollbar(frame, orient="vertical", command=tree.yview)
        tree.configure(yscrollcommand=bar.set)
        tree.pack(side="left", fill="x" if height else "both", expand=True)
        bar.pack(side="right", fill="y")
        tree.bind("<Double-1>", lambda _e: opens())
        tree.bind("<<TreeviewSelect>>", lambda _e: selected(tree))
        return tree

    # -- the rows -------------------------------------------------------------

    def _sort(self, tree: ttk.Treeview, column: str) -> None:
        """Sort *tree* by *column*, the other way on a second click."""
        current, reverse = self._sorted_by.get(tree, (None, False))
        reverse = not reverse if column == current else False
        self._sorted_by[tree] = (column, reverse)
        rows = sorted(tree.get_children(""),
                      key=lambda row: tree.set(row, column).lower(),
                      reverse=reverse)
        for place, row in enumerate(rows):
            tree.move(row, "", place)
        for key, label, *_ in COLUMNS:
            arrow = ("  ▼" if reverse else "  ▲") if key == column else ""
            tree.heading(key, text=label + arrow)

    def _select_only_in(self, tree: ttk.Treeview) -> None:
        """One row is selected in all the lists together."""
        for other in (self._tree, self._orders_tree, self._scholar_tree):
            if other is not tree and other.selection():
                other.selection_remove(*other.selection())

    def _courtlistener_row_selected(self, tree: ttk.Treeview) -> None:
        if not tree.selection():
            return
        self._select_only_in(tree)
        self._download_btn.config(state="normal")
        self._read_btn.config(state="normal")
        item = self._results[int(tree.selection()[0])]
        self._preview(courtlistener_result_snippet(item)
                      or "(No preview available — download PDF for full "
                         "opinion)")

    def _scholar_row_selected(self, tree: ttk.Treeview) -> None:
        result = self._selected_on_scholar()
        if result is None:
            return
        self._select_only_in(tree)
        self._download_btn.config(state="disabled")  # no CourtListener record
        self._read_btn.config(state="normal")
        self._preview(result.snippet or "(no snippet on the results page)")

    def _selected_on_courtlistener(self) -> Optional[dict]:
        for tree in (self._tree, self._orders_tree):
            if tree.selection():
                return self._results[int(tree.selection()[0])]
        return None

    def _selected_on_scholar(self):
        chosen = self._scholar_tree.selection()
        return self._scholar_results[int(chosen[0])] if chosen else None

    def _preview(self, text: str) -> None:
        self._preview_text.config(state="normal")
        self._preview_text.delete("1.0", "end")
        self._preview_text.insert("1.0", text)
        self._preview_text.config(state="disabled")

    # -- opening and saving one -----------------------------------------------

    def read(self) -> None:
        """Open the case selected (a double click, or Scholar Text)."""
        self._app.scholar.new_request()
        result = self._selected_on_scholar()
        if result is not None:
            self._read_scholar_result(result)
            return
        item = self._selected_on_courtlistener()
        if item is None:
            messagebox.showinfo("No Selection", "Please select a case first.")
            return
        self._app.case_opener.courtlistener_result(item, busy=self._busy)

    def _read_scholar_result(self, result) -> None:
        opener = self._app.case_opener
        cite = scholar_citation_case_law_cite(result)
        if cite:
            row = self._scholar_results.index(result)
            name = self._case_law_names.get(row) or result.title
            opener.case_law_citation(cite, {"name": name},
                                     scholar_source_year(result.source))()
            return
        self._app.say_status("Fetching opinion from Google Scholar…")
        opener.scholar_page(result.url, scholar_result_cite(result),
                            result.title, note="opened from Scholar search")

    def download(self) -> None:
        item = self._selected_on_courtlistener()
        if item is None:
            messagebox.showinfo("No Selection", "Please select a case first.")
        else:
            case_download.download(self._app, item, busy=self._busy)

    def _busy(self, on: bool) -> None:
        """A case is being fetched, or has been."""
        for button in (self._download_btn, self._read_btn, self._search_btn):
            button.config(state="disabled" if on else "normal")

    # -- searching ------------------------------------------------------------

    def _courts_picked(self, courts: set) -> None:
        # Every court is the same as no filter.
        self._courts = set() if courts >= all_court_ids() else courts
        if not self._courts:
            chosen = "All"
        elif len(self._courts) == 1:
            court, = self._courts
            chosen = ("SCOTUS" if court == "scotus"
                      else COURT_BLUEBOOK.get(court, court))
        else:
            chosen = f"{len(self._courts)} selected"
        self._courts_btn_var.set(f"Courts: {chosen} ▾")

    def search(self) -> None:
        if self._searching is not None and self._searching.is_alive():
            return
        query = self._query_var.get().strip()
        if not query:
            messagebox.showwarning("Empty Query",
                                   "Please enter a search query.")
            return
        try:
            limit = _limit(self._limit_var.get())
        except ValueError:
            messagebox.showwarning(
                "Invalid Result Count",
                "CourtListener results must be a positive whole number or "
                '"All".')
            return
        app = self._app
        app.scholar.new_request()
        client = self._client()
        self._number += 1
        search = Search(
            self._number, query, frozenset(self._courts),
            self._date_from_var.get().strip() or None,
            self._date_to_var.get().strip() or None, limit,
            bool(self._by_meaning_var.get()) and has_meaning(query))

        self._clear()
        if scholar_access.AVAILABLE:
            self._scholar_status_var.set("Searching…")
            threading.Thread(
                target=self._ask_scholar, daemon=True,
                args=(app.scholar_fetcher(), search)).start()
        else:
            self._scholar_status_var.set("(needs beautifulsoup4)")
        if client is None:
            app.say_status(
                "Searching Google Scholar — CourtListener skipped (no token)."
                if scholar_access.AVAILABLE else
                "CourtListener skipped (no token); Google Scholar "
                "unavailable.")
            return
        app.say_status("Searching…")
        self._search_btn.config(state="disabled")
        self._searching = threading.Thread(
            target=self._ask_courtlistener, args=(client, search),
            daemon=True)
        self._searching.start()

    def _client(self):
        """CourtListener's client, or None without a token, which the reader
        is asked for: Google Scholar searches all the same."""
        app = self._app
        if not app._token_var.get().strip():
            if messagebox.askyesno(
                    "No CourtListener Token",
                    "No CourtListener API token is set — CourtListener "
                    "results will be skipped.\n\nGoogle Scholar will still "
                    "search.  Enter a token now to include CourtListener?"):
                settings_dialogs.edit_token(app, wait=True)
            if not app._token_var.get().strip():
                return None
        return app.get_client()

    def _clear(self) -> None:
        self._download_btn.config(state="disabled")
        self._read_btn.config(state="disabled")
        for tree in (self._tree, self._orders_tree, self._scholar_tree):
            tree.delete(*tree.get_children())
        self._results = []
        self._scholar_results = []
        self._preview("")

    def _ask_courtlistener(self, client, search: Search) -> None:
        """Worker thread: CourtListener's results, a page at a time."""
        def post(show, *args) -> None:
            self._app.post_root(show, search, *args)

        try:
            for page, done, exhausted in courtlistener_search_pages(
                    client, search.query, max_results=search.limit, type="o",
                    # Court ids, with spaces between them.
                    court=" ".join(sorted(search.courts)) or None,
                    date_filed_min=search.date_from,
                    date_filed_max=search.date_to, highlight=True,
                    semantic=search.by_meaning):
                post(self._page_came, page, done, exhausted)
        except CourtListenerError as exc:
            post(self._search_failed, str(exc))
        except Exception as exc:
            post(self._search_failed, f"Unexpected error: {exc}")

    def _page_came(self, search: Search, page: dict, done: bool,
                   exhausted: bool) -> None:
        if search.number != self._number:
            return
        for item in page.get("results", []):
            # The words searched for are marked in a citation too: cleaned
            # here, for everything that reads it from now on.
            raw = item.get("citation")
            if raw:
                item["citation"] = (
                    [_untagged(cite) for cite in raw]
                    if isinstance(raw, list) else _untagged(raw))
            # Published minor orders are a SCOTUS-only distinction.
            tree = (self._orders_tree if main_view_scotus_order(item)
                    else self._tree)
            tree.insert("", "end", iid=str(len(self._results)),
                        values=result_row(item))
            self._results.append(item)
        if done:
            self._search_btn.config(state="normal")
        self._app.say_status(_progress(
            len(self._results), page.get("count", len(self._results)),
            search.limit, done, exhausted))

    def _search_failed(self, search: Search, message: str) -> None:
        if search.number != self._number:
            return
        self._search_btn.config(state="normal")
        self._app.say_status(f"Error: {message}")
        messagebox.showerror("API Error", message)

    def _ask_scholar(self, fetcher, search: Search) -> None:
        """Worker thread: Google Scholar's results, with the cases it has only
        the citation of that static.case.law can open."""
        try:
            found = fetcher.search_cases(
                search.query, limit=SCHOLAR_LIMIT, courts=search.courts,
                citations=True)
        except Exception as exc:
            print(f"[scholar] search failed: {exc}")
            found = []
        self._app.post_root(self._scholar_came, search, found)

    def _scholar_came(self, search: Search, found: list) -> None:
        """List them.  A case Scholar has only the citation of is listed where
        Scholar put it when static.case.law is likely to have it, and opens
        from there (see scholar_citation_case_law_cite); any other such row is
        left out."""
        if search.number != self._number:
            return
        self._scholar_results = []
        self._case_law_names = {}
        for result in found:
            cite = scholar_citation_case_law_cite(result)
            if not (result.url or cite):
                continue
            row, source = len(self._scholar_results), result.source
            if cite:
                source += (" · static.case.law (Google Scholar has the "
                           "citation only)")
            self._scholar_results.append(result)
            self._scholar_tree.insert("", "end", iid=str(row),
                                      values=(result.title, source))
            if cite:
                threading.Thread(
                    target=self._name_row, daemon=True,
                    args=(search, row, cite, result.title, source)).start()
        block = self._app.scholar.block()
        self._scholar_status_var.set(
            f"{len(self._scholar_results)} results" if self._scholar_results
            else block.notice.replace("Google Scholar is ", "") if block
            else "no results")

    def _name_row(self, search: Search, row: int, cite: str, title: str,
                  source: str) -> None:
        """Worker thread: name a row that Scholar listed by its citation alone
        from static.case.law's record of the case."""
        try:
            name = case_law_row_details(cite, title).get("name") or ""
        except Exception as exc:
            print(f"[scholar] static.case.law record of {cite!r}: {exc}")
            return

        def show() -> None:
            if name and search.number == self._number:
                self._case_law_names[row] = name
                self._scholar_tree.item(str(row), values=(name, source))

        self._app.post_root(show)


def _limit(typed: str) -> Optional[int]:
    """The number of results asked for, or None for all of them.  Raises
    ValueError for anything else."""
    typed = typed.strip()
    if typed.lower() == "all":
        return None
    if int(typed) <= 0:
        raise ValueError(typed)
    return int(typed)


def _progress(loaded: int, count: int, limit: Optional[int], done: bool,
              exhausted: bool) -> str:
    """How far CourtListener's results have come."""
    if not loaded:
        return "No results found." if done else "Searching…"
    if not done:
        target = count if limit is None else min(count, limit)
        how = f"Loaded {loaded:,} of {target:,} results… "
    elif (limit is not None and count > loaded >= limit
          and exhausted is False):
        how = f"Loaded requested {loaded:,} of {count:,} matching results. "
    else:
        how = f"Loaded all {loaded:,} results. "
    return how + "Select a row and click Download PDF (or double-click)."
