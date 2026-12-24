"""
CourtListener GUI
=================
A Tkinter interface for searching US case law via the CourtListener API
and downloading opinion PDFs.

Requires:
    pip install requests

Usage:
    python courtlistener_gui.py

Token lookup order:
  1. COURTLISTENER_TOKEN environment variable
  2. ~/.config/courtlistener/config.json  (saved automatically after first use)
"""

from __future__ import annotations

import gc
import os
import queue
import re
import shutil
import subprocess
import sys

if __name__ == "__main__" and getattr(sys, "frozen", False):
    # Dispatch the embedded browser child before starting Tk or claiming
    # the primary application's single-instance lock.
    from multiprocessing import freeze_support
    freeze_support()

# This program started again to read citations off the window's process (see
# scan_process): it does that and nothing else — no window, no dependency
# check.  Before anything heavier is imported.
if __name__ == "__main__" and sys.argv[1:2] == ["--getcases-scan-worker"]:
    import scan_process
    scan_process.serve()
    sys.exit(0)

import tempfile
import threading
import time
import tkinter as tk
import webbrowser

from functools import partial
from pathlib import Path
from tkinter import filedialog, font as tkfont, messagebox, ttk
from typing import Optional


def _ensure_dependencies() -> None:
    """
    Check for the third-party packages this GUI needs and offer to
    pip-install any that are missing before the imports below run.

    ``requests`` is required; the rest enable features and declining just
    disables them: ``beautifulsoup4`` (Google Scholar / opinion parsing),
    ``pynput`` (global hotkey), ``pypdfium2`` + ``Pillow`` (the in-app PDF
    viewer), ``customtkinter`` (the modern spotlight and pop-up window styling;
    without it those windows fall back to plain Tk), and ``curl_cffi`` +
    ``browser_cookie3`` (fetching the CommonLII English Reports scans in-app
    through CloudFlare; without them E.R. cases open in the browser instead).
    """
    import importlib
    import importlib.util

    def missing_packages() -> list[str]:
        missing = [
            pip_name
            for module, pip_name in (
                ("requests", "requests"),
                ("bs4", "beautifulsoup4"),
                ("pynput", "pynput"),
                ("pypdfium2", "pypdfium2"),  # in-app PDF viewer
                ("PIL", "Pillow"),           # in-app PDF viewer (imports as PIL)
                ("customtkinter", "customtkinter"),  # modern spotlight / window chrome
                ("curl_cffi", "curl_cffi"),  # English Reports scan fetch (CloudFlare)
                ("browser_cookie3", "browser_cookie3"),  # reads Firefox clearance cookie
            )
            if importlib.util.find_spec(module) is None
        ]
        if not any(importlib.util.find_spec(module) for module in ("PySide6", "selenium")):
            missing.append("PySide6")
        return missing

    missing = missing_packages()
    if not missing:
        return
    root = tk.Tk()
    root.withdraw()
    try:
        if messagebox.askyesno(
            "Missing Packages",
            "This application needs the following Python package(s), "
            "which are not installed:\n\n    " + ", ".join(missing)
            + "\n\nInstall them now with pip?",
        ):
            proc = subprocess.run(
                [sys.executable, "-m", "pip", "install", *missing],
                capture_output=True,
                text=True,
            )
            if proc.returncode != 0:
                messagebox.showerror(
                    "Install Failed",
                    "pip install failed:\n\n" + (proc.stderr or proc.stdout)[-800:],
                )
            else:
                importlib.invalidate_caches()
                messagebox.showinfo(
                    "Packages Installed", "Installed: " + ", ".join(missing)
                )
        if importlib.util.find_spec("requests") is None:
            messagebox.showerror(
                "Missing Dependency",
                "The 'requests' package is required to run this application.\n\n"
                "Install it with:\n    pip install requests",
            )
            sys.exit(1)
    finally:
        root.destroy()


# A packaged build (PyInstaller) carries what it was built with, and pip
# cannot add to it: sys.executable is the .exe itself, which would only start
# another GetCases.
if (__name__ != "__mp_main__" and not os.environ.get("GETCASES_SKIP_DEPENDENCY_PROMPT")
        and not getattr(sys, "frozen", False)):
    _ensure_dependencies()


from bluebook_names import normal_case_caption
import scotus_index
from courtlistener import CourtListenerClient, CourtListenerError
import eng_rep
import eng_rep_pdf
import federal_register
import legislative_history
import leghist_fetch
import sec_decisions
import reader_font
import scan_finder
import slip_opinion_window
import statute_window
import settings_dialogs
import spotlight_hotkey
import scan_process
import scholar_browser
import scholar_extension
import scholar_window
import us_reports_pdf
import brief_reader
import browser_links
from reader_margins import ReaderMargins
from reader_popups import FootnoteTip
from text_justify import Justifier
from citing_view import CitingView
from court_picker import CourtPickerDialog
from outline_view import OutlineView
from panel_room import PanelRoom
from panel_views import (
    CaseDetailsView,
    CaseWindow,
    OpenCase,
    RecapDocketView,
    RecentScotusView,
    RelatedCasesView,
    ScotusDocketView,
)
from side_panel import SidePanel
from spotlight_window import SpotlightWindow
import open_links
from eng_rep_window import open_eng_rep
from citation_dialog import edit_citation
from export_dialogs import OpinionExports
from floating_pdf import (
    DETAILS_PANEL_W,
    FloatingPdfWindow,
)
from link_follower import LinkFollower
from leghist_window import open_leghist
from load_window import (
    LoadWatch,
)
from case_facts import is_state_case
from copy_finder import CopyFinder
from opinion_copies import (
    OTHER,
    OpinionCopies,
    OpinionCopy,
    scholar_copy,
)
from saved_pages import SavedPages, scholar_id_of
from case_scan import CaseScan
from scan_places import ScanPlaces
from scan_reading import ScanReadings
from scan_view import ScanView
from text_places import TextPlaces, find_reading_place, reading_place
from opinion_citation import OpinionCitation
from opinion_copy import OpinionCopier
from opinion_export import OpinionDocument
from opinion_links import OpinionLinks
from opinion_notes import OpinionNotes
from opinion_writers import OpinionWriters
from pdf_window import open_case_law_pdf
from pin_jumps import PinJumps
from view_hosts import case_view_host, EmbeddedCaseHost
import widgets
from part_rail import PartNameFlash, PDF_PART_COLORS
from reader_keys import (
    accel_sequences,
    bind_find_keys,
    bind_text_scroll_keys,
    forward_wheel,
    typing_in,
)
from text_find import (
    TextFinder,
)
from widgets import (
    ACCEL,
    ensure_modern_ttk_styles,
    fit_toplevel_geometry,
    install_status_label,
    set_ui_button_width,
    style_ui_button,
    toplevel_path,
    ui_button,
    ui_checkbox,
    ui_frame,
    ui_toplevel,
    screen_text_scale,
)
from window_front import bring_to_front, force_foreground
from window_menus import (
    add_bookmarks_cascade,
    add_window_cascade,
    install_history_menubar,
)
import pin_cites
import source_texts
import stored_opinions
from scan_names import build_default_filename, case_law_reporter_cite
from scholar_cases import (
    case_law_row_details,
    find_scholar_for_item,
    new_scholar_request,
    scholar_citation_case_law_cite,
    SCHOLAR_MATCH_THRESHOLD,
    scholar_named_hit,
    scholar_result_cite,
    take_page_mates,
)
from source_texts import CasePdfTextSource, item_case_law_key
from statute_sources import SOURCE_HOST, STATUTE_SOURCES
from typed_citations import (
    only_case_cited,
    case_name_and_year,
    citation_line_year,
    citation_link_name,
    parse_citation_line,
    parse_statute_query,
)
from latex_output import FN_BODY_MARK_RE
import recent_cases
from bookmarks import Bookmarks, toggle_bookmark
from bookmarks_menu import BookmarksMenu
from case_history import CaseHistory
from open_windows import OpenWindows
from saved_documents import SavedDocuments
import case_citation
import brief_windows
import case_chooser
import citation_opener
import case_text
import us_reports_cites
from case_text import assemble_case_text
import case_law_files
import gc_timer
import load_watch
import lookup_dialogs
import pdf_fetch
import web_session
from case_law_files import (
    case_law_pdf_for_json_url,
    cites_led_by,
    orders_only,
    static_case_law_url,
)
from load_watch import (
    in_parallel,
    load_bytes,
    load_given_up,
    load_step,
    ui_first,
)
from pdf_fetch import normalize_pdf_bytes
import case_lookup
from case_lookup import CaseLookup, CaseWanted
from case_matching import cite_state, NAME_MATCH_MIN, name_match_score
from case_search import cases_by_another_name, cl_item_for_citation
from cited_scan import CitedScan
from court_hints import scholar_source_year
from search_ranking import (
    courtlistener_result_snippet,
    courtlistener_search_pages,
    main_view_scotus_order,
)
import app_settings
from app_settings import load_config, load_saved_token, save_config, save_token
from cite_forms import (
    citation_search_variants,
    court_result_label,
    fed_appx_cite,
    FED_APPX_RE,
    item_is_fed_appx,
    normalized_us_cite,
    pick_citation,
    scholar_lacks,
)
from reading_cache import (
    blocks_to_json,
    brief_cache_entries,
    brief_cache_read,
    brief_cache_record,
    parts_to_json,
)
import opinion_location
from citations import pin_display as _pin_display
from court_catalog import (
    COURT_BLUEBOOK as _COURT_BLUEBOOK,
    all_court_ids as _all_court_ids,
)


try:
    from google_scholar import (
        SCHOLAR_ROUTES as _SCHOLAR_ROUTES,
        GoogleScholarFetcher,
        blocks_to_text,
        parse_opinion_blocks,
        text_similarity,
    )

    _SCHOLAR_AVAILABLE = True
except ImportError:
    _SCHOLAR_AVAILABLE = False

    _SCHOLAR_ROUTES = ()


def _warm_spotlight_indexes() -> None:
    """Load the indexes a citation typed into Spotlight is read against,
    so the first one typed need not wait on them (worker thread; the loaders
    are idempotent and locked)."""
    try:
        eng_rep.iter_nominate_cites("1 Ex. 1")
    except Exception as exc:
        print(f"[spotlight] warming the English Reports index failed: {exc}")
    # And the Census names every opinion's caption is read against (see
    # name_persons_by_surname), which the first case opened would otherwise
    # load on the Tk thread.
    try:
        from bluebook_names import _census_names
        _census_names()
    except Exception as exc:
        print(f"[case text] warming the Census names failed: {exc}")


def _stdin_is_tty() -> bool:
    """True when an interactive terminal is attached, so we can read the
    's' (show window) and 'q' (quit) commands the background process offers."""
    try:
        return bool(sys.stdin) and sys.stdin.isatty()
    except Exception:
        return False


class CourtListenerGUI:
    def __init__(self, root: tk.Tk) -> None:
        self.root = root
        self.root.title("CourtListener Case Law Search")
        self.root.geometry("1300x720")
        self.root.minsize(900, 500)

        self._client: Optional[CourtListenerClient] = None
        self._results: list[dict] = []
        self._scholar_results: list = []  # ScholarResult objects
        # The names static.case.law gives the Scholar column's citation-only
        # rows, by row (see _rename_case_law_row).
        self._scholar_case_law_names: dict[int, str] = {}
        self._selected_courts: set[str] = set()  # empty = all courts
        self._search_thread: Optional[threading.Thread] = None
        self._search_generation = 0
        self._scholar_init_lock = threading.Lock()
        self._scholar: Optional["GoogleScholarFetcher"] = None
        self._background_browser_available = scholar_window.available()
        self._opinion_db = None          # opinion_db.OpinionDB (lazy)
        self._opinion_db_failed = False  # don't retry a broken DB every call
        self._opinion_db_loading = False
        self._opinion_db_thread: Optional[threading.Thread] = None
        self._opinion_db_lock = threading.RLock()
        self._spotlight_snippet_cache: dict[str, str] = {}
        self._spotlight_snippet_lock = threading.Lock()

        self._preview_cache: dict[int, str] = {}  # result index → snippet text
        self._sort_state: dict[int, tuple[str, bool]] = {}  # tree id → (col, reverse)

        # Initialize token from env or saved config
        initial_token = os.environ.get("COURTLISTENER_TOKEN") or load_saved_token()
        self._token_var = tk.StringVar(value=initial_token)

        self.spotlight = SpotlightWindow(self, has_scholar=_SCHOLAR_AVAILABLE)
        self.hotkey = spotlight_hotkey.SpotlightHotkey(
            root, on_press=lambda at: self.spotlight.toggle(pressed_at=at),
            on_give_up=self._step_back_for_newer_instance)
        self._root_hidden = False

        # Viewers opened by following a citation inside a PDF; they belong to
        # no reader, so the app holds them until they are closed.
        self._cited_pdf_windows: set = set()
        self.windows = OpenWindows(self)

        self.saved_documents = SavedDocuments(self)
        self.bookmarks = Bookmarks()
        self.bookmarks_menu = BookmarksMenu(self)
        self.history = CaseHistory(self)
        self.recent_cases = recent_cases.RecentCases(
            lambda: app_settings.CONFIG_PATH.with_name("recent_cases.json"))
        # Documents the reader asked for that are still on their way, oldest
        # first (see watch_load and LoadWatch).
        self._load_watches: list = []

        self._build_ui()
        self.hotkey.listen()
        if sys.platform == "darwin":
            self._macos_keepalive()
        self.root.protocol("WM_DELETE_WINDOW", self._on_close_window)
        # If we just restarted from an update, fold the pre-update opinions
        # backup back in (shortly, so the window comes up first).
        self.root.after(100, self._apply_pending_update_merge)
        # Open the opinion database in the background now rather than on the
        # first lookup, so a search never arrives while the index is still
        # being built.  Deferred briefly so the window paints first.
        self.root.after(200, self._start_opinion_db_load)
        # Read the English Reports' nominate index now, off the Tk thread:
        # every citation typed into Spotlight is checked against it, and the
        # first would otherwise wait the better part of a second for it.
        self.root.after(1500, lambda: threading.Thread(
            target=_warm_spotlight_indexes, daemon=True).start())
        # No CourtListener token yet?  Offer to enter one.  Deferred past
        # main()'s withdraw() so the dialog can tell whether the root window is
        # actually on screen.
        self.root.after(300, settings_dialogs.offer_token, self)
        self.root.after(2000, self._warm_name_indexes)

    # ------------------------------------------------------------------
    # Windows: every document opens in the reporter interface
    # ------------------------------------------------------------------

    def open_text_reader(self, host: tk.Misc, url: str = "", html: str = "",
                         **source) -> "_ScholarTextWindow":
        """Open the reader, on *host*, for a case's text already in hand:
        Google Scholar's page, or another *source*'s text."""
        return _ScholarTextWindow(host, self, url, html, **source)

    def open_slip_opinion(self, url: str, title: str,
                          description: str = "") -> None:
        slip_opinion_window.SlipOpinionWindow(self.root, url, title, app=self,
                                              description=description)

    def open_statute(self, doc) -> None:
        """Open the statute, regulation or rule *doc*, already read."""
        statute_window.StatuteWindow(self.root, doc, app=self)

    def follow_citation(self, parent: tk.Misc, action: tuple,
                        status=lambda _s: None, snippet: str = "") -> None:
        """Open what a citation clicked in a PDF names."""
        citation_opener.follow_citation(self, parent, action, status, snippet=snippet)

    def new_case_view_host(self, parent: tk.Misc):
        """Where a new opinion's text goes: a floating viewer of its own, on
        the text side — the same window, in the same place and at the same
        size, that the case would have opened in had a scan of it been found.
        A case with no PDF should not look like a different kind of thing."""
        host = self._reporter_text_host(parent)
        if host is not None:
            return host
        return self.new_secondary_view_host(parent)

    def _reporter_text_host(self, parent: tk.Misc):
        """A text-only reporter window's body, or None if one cannot open.

        A case whose scan could not be found opens here on its text — where
        the status window of its load stands, if it was slow enough to have
        one (see _take_text_watch)."""
        watch = self._take_text_watch(parent)
        geometry = (watch.hand_off() if watch is not None else None) or ""
        try:
            viewer = FloatingPdfWindow(
                self.root, None, "", "", app=self,
                on_close=self._cited_pdf_window_closed,
                anchor=parent if parent is not self.root else None,
                geometry=geometry)
        except Exception as exc:
            print(f"[reporter] could not open a text window: {exc}")
            return None
        self._cited_pdf_windows.add(viewer)   # nothing else holds it
        return viewer.text_host()

    # ------------------------------------------------------------------
    # Documents on their way (see LoadWatch)
    # ------------------------------------------------------------------

    def watch_load(self, parent, label: str, *, cite: str = "") -> LoadWatch:
        """Start watching a document the reader asked for from *parent*'s
        window — one that is slow to come gets a window of its own, saying
        what is being tried, where the document will open."""
        watch = LoadWatch(self, parent, label, cite=cite)
        self._load_watches.append(watch)
        return watch

    def _load_watch_ended(self, watch) -> None:
        """A load is over — arrived, given up, or come to nothing."""
        try:
            self._load_watches.remove(watch)
        except ValueError:
            pass

    def claim_text_load(self, parent, cite: str) -> "Optional[LoadWatch]":
        """The load from *parent*'s window waiting on the text of *cite* —
        its scan could not be found (see LoadWatch.to_text) — taken up by
        the lookup now starting to find that text, which says how it ends
        (end_text_load).  None when no load is waiting on it."""
        path = toplevel_path(parent)
        for watch in self._load_watches:
            if (watch.phase == "text" and not watch.done
                    and not watch.claimed and watch.cite == cite
                    and watch.anchor_path == path):
                watch.claimed = True
                return watch
        return None

    @staticmethod
    def end_text_load(watch, failure: str = "") -> None:
        """How a text lookup that took up a load (claim_text_load) ended:
        *failure* says why nothing opened; without one it opened — in the
        load's own window, usually, which has already gone."""
        if watch is None:
            return
        if failure:
            watch.fail(failure)
        else:
            watch.finish()

    def _take_text_watch(self, parent) -> "Optional[LoadWatch]":
        """The load a text window now opening from *parent*'s window answers:
        the oldest of those from there still waiting on text."""
        path = toplevel_path(parent)
        for watch in self._load_watches:
            if (watch.phase == "text" and not watch.done
                    and watch.anchor_path == path):
                return watch
        return None

    def window_master(self, parent: tk.Misc) -> tk.Misc:
        """What a new window's lifetime hangs on.

        Tk destroys a top-level along with its master, so a window opened out
        of another would be closed with it.  Here every window stands on its
        own — close the scan you came from and the case, the statute and the
        second scan you opened out of it all stay exactly where they are.  So
        the application's own root owns them instead, and only quitting the
        app closes them.
        """
        try:
            root = self.root
            if root is not None and root.winfo_exists():
                return root
        except (AttributeError, tk.TclError):
            pass
        return parent

    def new_secondary_view_host(self, parent: tk.Misc):
        """Host a new non-modal view: a window of its own, owned by the app."""
        return ui_toplevel(self.window_master(parent))

    # ------------------------------------------------------------------
    # UI construction
    # ------------------------------------------------------------------

    def _build_ui(self) -> None:
        style = ttk.Style()
        style.configure("Treeview", rowheight=28)

        # --- Menubar ---
        menubar = tk.Menu(self.root)
        self.root.config(menu=menubar)
        # History first (far left) — the same recently-viewed-cases menu the
        # case windows carry, refreshed each time it opens.
        history_menu = tk.Menu(menubar, tearoff=0)
        menubar.add_cascade(label="History", menu=history_menu)
        try:
            history_menu.configure(
                postcommand=lambda m=history_menu: self.history.fill(m)
            )
        except tk.TclError:
            pass
        self.history.fill(history_menu)
        settings_menu = tk.Menu(menubar, tearoff=0)
        menubar.add_cascade(label="Settings", menu=settings_menu)
        settings_menu.add_command(
            label="API Token…", command=partial(settings_dialogs.edit_token, self))
        settings_menu.add_command(
            label="Google Scholar Browsers…",
            command=partial(settings_dialogs.choose_scholar_browsers, self),
            state="normal" if _SCHOLAR_AVAILABLE else "disabled",
        )
        settings_menu.add_command(
            label="English Reports Browsers…",
            command=partial(settings_dialogs.choose_eng_rep_browsers, self),
        )
        # Whether Google Scholar is searched once as the app starts, to find
        # a browser that gets its pages (see _scholar_at_startup).
        self._scholar_startup_var = tk.BooleanVar(
            value=load_config().get("scholar_startup_search") is not False)
        settings_menu.add_checkbutton(
            label="Warm Up Google Scholar at Startup",
            variable=self._scholar_startup_var,
            command=self._toggle_scholar_startup_search,
            state="normal" if _SCHOLAR_AVAILABLE else "disabled",
        )
        settings_menu.add_command(
            label="Spotlight Shortcut…",
            command=partial(settings_dialogs.choose_shortcut, self),
        )
        settings_menu.add_command(
            label="Print & Download Margins…",
            command=partial(settings_dialogs.choose_margins, self),
        )
        # Whether a citation clicked in Chrome, through the GetCases browser
        # extension, opens here (see browser_bridge).
        self._browser_link_var = tk.BooleanVar(
            value=load_config().get("browser_extension") is not False)
        settings_menu.add_checkbutton(
            label="Open Citations Clicked in Chrome Here",
            variable=self._browser_link_var,
            command=self._toggle_browser_bridge,
        )
        settings_menu.add_separator()
        settings_menu.add_command(
            label="Check for Updates…", command=self._check_for_updates,
        )
        lookup_menu = tk.Menu(menubar, tearoff=0)
        menubar.add_cascade(label="Look Up", menu=lookup_menu)
        lookup_menu.add_command(
            label="U.S. Code / C.F.R. Section…", accelerator=f"{ACCEL}+L",
            command=partial(lookup_dialogs.statute_lookup, self),
        )
        lookup_menu.add_command(
            label="Open Citation List…",
            command=partial(lookup_dialogs.open_citation_list, self),
        )
        # No accelerator: Ctrl/Cmd+S is the save key wherever a case is open,
        # and a lookup box is not what that key should reach for.
        lookup_menu.add_command(
            label="Quick Look Up (case or statute)…",
            command=partial(lookup_dialogs.quick_lookup, self),
        )
        lookup_menu.add_command(
            label="Search English Reports (case name)…",
            command=partial(lookup_dialogs.search_eng_rep, self),
        )
        brief_menu = tk.Menu(menubar, tearoff=0)
        menubar.add_cascade(label="Brief", menu=brief_menu)
        brief_menu.add_command(
            label="Open Brief (highlight citations)…", accelerator=f"{ACCEL}+B",
            command=self._open_brief,
        )
        brief_menu.add_command(
            label="Import PDF & Link Citations (on the page)…",
            command=self._open_linked_pdf,
        )
        # PDFs opened in the brief viewer stay cached for 30 days from their
        # last open; this submenu reopens them (restarting the clock).
        self._recent_briefs_menu = tk.Menu(
            brief_menu, tearoff=0,
            postcommand=self._fill_recent_briefs_menu,
        )
        brief_menu.add_cascade(
            label="Recent Briefs", menu=self._recent_briefs_menu,
        )
        db_menu = tk.Menu(menubar, tearoff=0)
        menubar.add_cascade(label="Database", menu=db_menu)
        db_menu.add_command(
            label="Find Opinion in Database…", command=partial(stored_opinions.find, self),
        )
        db_menu.add_separator()
        db_menu.add_command(
            label="Merge In Database File…", command=partial(stored_opinions.merge, self),
        )
        db_menu.add_command(
            label="Rebuild Search Index", command=partial(stored_opinions.rebuild, self),
        )
        # The same Bookmarks cascade the readers carry, so saved documents can
        # be reopened straight from the main window.  The root window is not a
        # document view, so this one lists the saved bookmarks without the
        # "Bookmark This …" toggle the readers show first.
        add_bookmarks_cascade(menubar, self, self.root)
        # …and the Window menu, at the far right as on every other window, to
        # go from here to any document open.
        add_window_cascade(menubar, self, self.root)
        # The Mac modifier is Cmd, and Tk keeps the two apart — the same
        # reason Ctrl-F alone never opened the find bar there (bind_find_keys).
        for key, command in (("l", partial(lookup_dialogs.statute_lookup, self)),
                             ("b", self._open_brief)):
            for seq in accel_sequences(key):
                self.root.bind(seq, lambda _e, c=command: c())

        # --- Search frame ---
        search_frame = ttk.LabelFrame(self.root, text="Search", padding=6)
        search_frame.pack(fill="x", padx=10, pady=(10, 4))

        # Row 1: query + button
        row1 = ttk.Frame(search_frame)
        row1.pack(fill="x", pady=(0, 4))
        ttk.Label(row1, text="Query:").pack(side="left")
        self._query_var = tk.StringVar()
        self._query_entry = ttk.Entry(row1, textvariable=self._query_var)
        self._query_entry.pack(side="left", padx=6, fill="x", expand=True)
        self._query_entry.bind("<Return>", lambda _e: self._do_search())
        self._search_btn = ttk.Button(row1, text="Search", command=self._do_search)
        self._search_btn.pack(side="left", padx=(0, 4))

        # Row 2: filters
        row2 = ttk.Frame(search_frame)
        row2.pack(fill="x")

        self._courts_btn_var = tk.StringVar(value="Courts: All ▾")
        ttk.Button(
            row2,
            textvariable=self._courts_btn_var,
            command=self._show_court_picker,
        ).pack(side="left", padx=(0, 12))

        ttk.Label(row2, text="Filed from:").pack(side="left")
        self._date_from_var = tk.StringVar()
        ttk.Entry(row2, textvariable=self._date_from_var, width=12).pack(
            side="left", padx=4
        )

        ttk.Label(row2, text="to:").pack(side="left")
        self._date_to_var = tk.StringVar()
        ttk.Entry(row2, textvariable=self._date_to_var, width=12).pack(
            side="left", padx=4
        )

        ttk.Label(row2, text="  CourtListener results:").pack(side="left")
        self._result_limit_var = tk.StringVar(value="20")
        self._result_limit_combo = ttk.Combobox(
            row2,
            textvariable=self._result_limit_var,
            values=("5", "10", "20", "50", "100", "200", "All"),
            state="normal",
            width=5,
        )
        self._result_limit_combo.pack(side="left", padx=4)

        # --- Results area: left trees + right preview ---
        results_frame = ttk.LabelFrame(self.root, text="Results", padding=6)
        results_frame.pack(fill="both", expand=True, padx=10, pady=4)

        # --- Status bar + action buttons — packed first so they are always
        #     visible regardless of window height.
        bottom = ttk.Frame(results_frame)
        bottom.pack(side="bottom", fill="x", pady=(4, 0))

        self._download_btn = ttk.Button(
            bottom,
            text="Download PDF",
            command=self._download_selected,
            state="disabled",
        )
        self._download_btn.pack(side="right", padx=4)

        scholar_tip = "" if _SCHOLAR_AVAILABLE else " (needs beautifulsoup4)"
        self._scholar_btn = ttk.Button(
            bottom,
            text=f"Scholar Text{scholar_tip}",
            command=self._fetch_scholar_text,
            state="disabled",
        )
        self._scholar_btn.pack(side="right", padx=4)

        self._status_var = tk.StringVar(value="Enter a query and click Search.")
        ttk.Label(bottom, textvariable=self._status_var, anchor="w").pack(
            side="left", fill="x", expand=True
        )

        # --- Compact preview strip, spans the full width above the status bar
        preview_frame = ttk.LabelFrame(results_frame, text="Preview", padding=2)
        preview_frame.pack(side="bottom", fill="x", pady=(4, 0))
        self._preview_text = tk.Text(
            preview_frame,
            wrap="word",
            height=4,
            state="disabled",
            font=("TkDefaultFont", 9),
            relief="flat",
            background="#f5f5f5",
        )
        self._preview_text.pack(fill="x", expand=True)

        paned = ttk.PanedWindow(results_frame, orient="horizontal")
        paned.pack(fill="both", expand=True)

        # -- Left pane: CourtListener results (main tree + orders tree) --
        left_frame = ttk.Frame(paned)
        paned.add(left_frame, weight=3)
        ttk.Label(
            left_frame,
            text="CourtListener",
            foreground="gray",
            font=("TkDefaultFont", 9, "italic"),
        ).pack(anchor="w")

        cols = ("case_name", "court", "date_filed", "citation", "status")

        main_tree_frame = ttk.Frame(left_frame)
        main_tree_frame.pack(fill="both", expand=True)
        self._tree = ttk.Treeview(
            main_tree_frame, columns=cols, show="headings", selectmode="browse"
        )
        self._configure_tree_columns(self._tree)
        vsb = ttk.Scrollbar(main_tree_frame, orient="vertical", command=self._tree.yview)
        self._tree.configure(yscrollcommand=vsb.set)
        self._tree.pack(side="left", fill="both", expand=True)
        vsb.pack(side="right", fill="y")
        # Double-click opens the Google Scholar text (falling back to the
        # CourtListener text, then a case.law PDF) — the reading view, not a
        # download.  "Download PDF" remains on the button below.
        self._tree.bind("<Double-1>", lambda _e: self._fetch_scholar_text())
        self._tree.bind("<<TreeviewSelect>>", lambda _e: self._on_row_select(self._tree))
        # No right-click here: a case's citing cases are its window's side
        # panel's to show ("Citing cases").

        # Orders / short-opinion section
        orders_sep = ttk.Frame(left_frame)
        orders_sep.pack(fill="x", pady=(4, 0))
        ttk.Separator(orders_sep, orient="horizontal").pack(fill="x")
        ttk.Label(
            orders_sep,
            text="Likely minor orders",
            foreground="gray",
            font=("TkDefaultFont", 9, "italic"),
        ).pack(anchor="w", pady=(2, 0))

        orders_tree_frame = ttk.Frame(left_frame)
        orders_tree_frame.pack(fill="x")
        self._orders_tree = ttk.Treeview(
            orders_tree_frame, columns=cols, show="headings", selectmode="browse", height=4
        )
        self._configure_tree_columns(self._orders_tree)
        vsb2 = ttk.Scrollbar(orders_tree_frame, orient="vertical", command=self._orders_tree.yview)
        self._orders_tree.configure(yscrollcommand=vsb2.set)
        self._orders_tree.pack(side="left", fill="x", expand=True)
        vsb2.pack(side="right", fill="y")
        self._orders_tree.bind("<Double-1>", lambda _e: self._fetch_scholar_text())
        self._orders_tree.bind(
            "<<TreeviewSelect>>", lambda _e: self._on_row_select(self._orders_tree)
        )

        # -- Right pane: Google Scholar results --
        scholar_pane = ttk.Frame(paned)
        paned.add(scholar_pane, weight=2)
        sch_header = ttk.Frame(scholar_pane)
        sch_header.pack(fill="x")
        ttk.Label(
            sch_header,
            text="Google Scholar",
            foreground="gray",
            font=("TkDefaultFont", 9, "italic"),
        ).pack(side="left")
        self._scholar_status_var = tk.StringVar(value="")
        ttk.Label(
            sch_header, textvariable=self._scholar_status_var, foreground="gray"
        ).pack(side="right")

        sch_tree_frame = ttk.Frame(scholar_pane)
        sch_tree_frame.pack(fill="both", expand=True)
        self._scholar_tree = ttk.Treeview(
            sch_tree_frame,
            columns=("case", "source"),
            show="headings",
            selectmode="browse",
        )
        self._scholar_tree.heading("case", text="Case")
        self._scholar_tree.heading("source", text="Court / Year")
        self._scholar_tree.column("case", width=250, minwidth=120)
        self._scholar_tree.column("source", width=140, minwidth=80)
        svsb = ttk.Scrollbar(
            sch_tree_frame, orient="vertical", command=self._scholar_tree.yview
        )
        self._scholar_tree.configure(yscrollcommand=svsb.set)
        self._scholar_tree.pack(side="left", fill="both", expand=True)
        svsb.pack(side="right", fill="y")
        self._scholar_tree.bind(
            "<<TreeviewSelect>>", lambda _e: self._on_scholar_row_select()
        )
        self._scholar_tree.bind(
            "<Double-1>", lambda _e: self._open_selected_scholar_result()
        )


    # ------------------------------------------------------------------
    # Window lifecycle — hide on close, keep hotkey alive
    # ------------------------------------------------------------------

    def _can_run_headless(self) -> bool:
        """True when the process can keep running without a visible window:
        the global hotkey is live (Ctrl+Space opens search), the scales in
        the taskbar's notification area bring it back (Windows), or there's
        a terminal to read 's'/'q' from."""
        if _stdin_is_tty() or self._tray is not None:
            return True
        return self.hotkey.live

    def _on_close_window(self) -> None:
        """Hide the main window instead of destroying it so the process keeps
        running in the background — the global hotkey stays live and the
        window can be reopened from the scales in the taskbar or with 's' in
        the terminal.  Only quit outright when there's no way to bring it
        back."""
        if self._can_run_headless():
            self.root.withdraw()
            self._root_hidden = True
            self._print_background_help(closed=True)
        else:
            self.root.destroy()

    def _ensure_root_exists(self) -> None:
        """Make sure the root window is usable — show it if it was hidden."""
        if self._root_hidden:
            self.root.deiconify()
            self._root_hidden = False

    def _show_main_window(self) -> None:
        """Bring the full search window to the front (the 's' command and the
        quick-search 'open the main window' path both land here)."""
        try:
            self._ensure_root_exists()
            self.root.deiconify()
            self.root.lift()
            force_foreground(self.root)
            self.root.focus_force()
            self._query_entry.focus_set()
        except tk.TclError:
            pass

    def _print_background_help(self, closed: bool = False) -> None:
        """Tell the user how to drive the background process — Ctrl+Space to
        search, 's' to open the full window, 'q' to quit."""
        intro = (
            "Window closed — GetCases is still running in the background."
            if closed
            else "GetCases is running in the background."
        )
        tips = []
        if self.hotkey.live:
            tips.append(f"Press {self.hotkey.label} anywhere to search.")
        if self._tray is not None:
            tips.append(
                "Click the scales at the right of the taskbar to search; "
                "right-click them for the full window or to quit."
            )
        if _stdin_is_tty():
            tips.append(
                "Type 's' + Enter to open the full search window, "
                "'q' + Enter to quit."
            )
        if tips:
            print("\n" + intro + "\n  " + "\n  ".join(tips))

    # ------------------------------------------------------------------
    # The scales in the Windows taskbar's notification area (see tray_icon)
    # ------------------------------------------------------------------

    _tray = None
    #: What the icon's clicks and menu ask for, (request, when), for the Tk
    #: thread to take up — see _drain_tray_requests.
    _tray_requests = None

    def _start_tray_icon(self):
        """Windows: put GetCases in the taskbar's notification area, so a
        GetCases started without a terminal — a packaged .exe — can run
        out of sight and still be reached: a click opens Spotlight, a
        right-click offers the main window and Quit.  Returns the icon, for
        :func:`main` to close on the way out, or None."""
        if sys.platform != "win32" or self._tray is not None:
            return self._tray
        import tray_icon
        requests = self._tray_requests = queue.SimpleQueue()
        tray = tray_icon.TrayIcon(
            self._tray_tooltip(),
            on_click=lambda: requests.put(("toggle", time.monotonic())),
            menu=self._tray_menu,
        )
        if not tray.start():
            tray.close()            # in case it comes up after all
            return None
        self._tray = tray
        try:
            self.root.after(50, self._drain_tray_requests)
        except tk.TclError:
            pass
        return tray

    def _stop_tray_icon(self) -> None:
        tray, self._tray = self._tray, None
        if tray is not None:
            tray.close()

    def _tray_tooltip(self) -> str:
        hotkey = self.hotkey.label if self.hotkey.live else ""
        how = f"click or press {hotkey}" if hotkey else "click"
        return f"GetCases \N{EM DASH} {how} to search"

    def _tray_menu(self) -> list:
        """The icon's right-click menu.  Built on the icon's thread at each
        right-click, so it names the shortcut as it is now; every choice
        only queues a request for the Tk thread."""
        import tray_icon
        hotkey = self.hotkey.label if self.hotkey.live else ""

        def ask(request: str):
            return lambda: self._tray_requests.put((request, time.monotonic()))

        return [
            tray_icon.MenuItem(
                "Open Spotlight" + (f"\t{hotkey}" if hotkey else ""),
                ask("spotlight"), default=True),
            tray_icon.MenuItem("Open Main Window", ask("window")),
            tray_icon.SEPARATOR,
            tray_icon.MenuItem("Quit GetCases", ask("quit")),
        ]

    def _drain_tray_requests(self) -> None:
        """The Tk thread's half of a click on the icon or a choice from its
        menu.  (The icon's thread only queues them — see
        SpotlightHotkey._heard for why nothing but the Tk thread touches Tk.)  A click toggles
        Spotlight the way the hotkey does; the menu's Open Spotlight opens
        it, or brings forward the one already open."""
        while True:
            try:
                request, at = self._tray_requests.get_nowait()
            except queue.Empty:
                break
            try:
                if request == "quit":
                    self.root.destroy()
                    return
                if request == "window":
                    self._show_main_window()
                elif request == "spotlight" and self.spotlight.popup is not None:
                    bring_to_front(self.spotlight.popup)
                elif request in ("toggle", "spotlight"):
                    self.spotlight.toggle(pressed_at=at)
            except Exception as exc:
                print(f"[tray] {request} failed: {exc}")
        try:
            self.root.after(50, self._drain_tray_requests)
        except tk.TclError:
            pass                    # shutting down

    def _macos_keepalive(self) -> None:
        """macOS: keep background work flowing when no window is visible.

        Opening a case from the spotlight destroys the popup — often the
        app's only visible window — and fetches the opinion on a worker
        thread.  With the app active but window-less, macOS App Nap
        throttles the process and the Aqua Tcl notifier can sit in its
        event wait without draining the timer/idle queues, so the fetched
        case window doesn't appear until some UI event (reopening the
        spotlight) wakes the loop.  Two measures, both cheap:

        * an NSActivity opts the process out of App Nap for as long as the
          app runs (PyObjC ships wherever pynput's hotkey works; the
          "allowing idle system sleep" level doesn't keep the Mac awake);
        * a low-frequency self-rescheduling after() tick keeps the Tcl
          event loop cycling, so callbacks posted by worker threads are
          dispatched promptly even with no window events arriving.
        """
        try:
            from Foundation import NSProcessInfo
            try:
                from Foundation import (
                    NSActivityUserInitiatedAllowingIdleSystemSleep as _opts,
                )
            except ImportError:
                _opts = 0x00FFFFFF  # UserInitiatedAllowingIdleSystemSleep
            # Keep a reference — ending the activity re-enables App Nap.
            self._macos_activity = (
                NSProcessInfo.processInfo().beginActivityWithOptions_reason_(
                    _opts, "CourtListener spotlight hotkey stays responsive"
                )
            )
        except Exception as exc:
            print(f"[macos] App Nap opt-out unavailable: {exc}")

        def tick() -> None:
            try:
                self.root.after(250, tick)
            except tk.TclError:
                pass  # app shutting down

        tick()

    def shortcut_changed(self) -> None:
        """Spotlight answers other keys: the scales' tip names them."""
        if self._tray is not None:
            self._tray.set_tooltip(self._tray_tooltip())

    # ------------------------------------------------------------------
    # One GetCases answering the hotkey at a time (see single_instance)
    # ------------------------------------------------------------------

    def _claim_instance(self):
        """Take the hotkey over from any GetCases already running — only
        when this one has a hotkey to take it with.  Returns the channel,
        for :func:`main` to close on the way out, or None."""
        if not self.hotkey.live:
            return None
        import single_instance
        channel = single_instance.InstanceChannel(
            app_settings.INSTANCE_PATH, self.hotkey.give_up)
        try:
            if channel.claim():
                print("[instance] an older GetCases was running; it has "
                      "handed over the hotkey.")
        except Exception as exc:
            print(f"[instance] could not check for another GetCases: {exc}")
        return channel

    def _step_back_for_newer_instance(self) -> bool:
        """A newer GetCases answers the hotkey now: give it up here.  With
        nothing of this one on screen — the usual case, a copy left running
        in the background — quit too, rather than linger out of reach; with
        windows open, keep them, and go when the last of them is closed.
        Returns whether it quits."""
        self.hotkey.let_go()
        # The browser extension's clicks are the newer one's too: it takes
        # the port as soon as this one lets it go.
        self._stop_browser_bridge()
        # And the taskbar has the newer one's scales.
        self._stop_tray_icon()
        self.spotlight.close()
        if self._anything_on_screen():
            print("\nA newer GetCases has started and taken over the "
                  "hotkey; this one closes with its last window.")
            return False
        print("\nA newer GetCases has started; this one is closing.")
        try:
            self.root.destroy()
        except tk.TclError:
            pass
        return True

    def _anything_on_screen(self) -> bool:
        """Whether any window of this app is showing (or minimized)."""
        stack: list = [self.root]
        while stack:
            w = stack.pop()
            try:
                if (isinstance(w, (tk.Tk, tk.Toplevel))
                        and w.state() in ("normal", "iconic", "zoomed")):
                    return True
                stack.extend(w.winfo_children())
            except tk.TclError:
                continue
        return False

    # ------------------------------------------------------------------
    # Citations clicked in Chrome, through the browser extension (see
    # browser_bridge and browser_extension/)
    # ------------------------------------------------------------------

    _browser_bridge = None
    _browser_requests = None
    #: Until when (time.monotonic()) the next window to open is brought to
    #: the front — see _on_window_mapped.
    _browser_raise_until = 0.0
    #: How long a click in Chrome may take to open its window and still
    #: have it come to the front: past the seven seconds after which a slow
    #: document's status window appears in its place.
    _BROWSER_RAISE_SECONDS = 30.0
    #: The kinds of link /open may name — what citation_opener.follow_citation opens.
    _BROWSER_KINDS = frozenset((
        "cite", "usc", "cfr", "rule", "const", "statestat", "browse",
        "statpdf", "frpdf", "leghist", "sec", "engrep", "recap", "fedcas",
        "scotus"))

    def _start_browser_bridge(self):
        """Open the port the browser extension knocks on, so that a citation
        clicked in Chrome opens here.  Returns the bridge, for :func:`main`
        to close on the way out, or None when the reader has turned it off
        (Settings ▸ Open Citations Clicked in Chrome Here)."""
        if self._browser_bridge is not None:
            return self._browser_bridge
        if self.hotkey.given_up:
            return None             # a newer GetCases has the port
        cfg = load_config()
        if cfg.get("browser_extension") is False:
            return None
        import browser_bridge
        try:
            port = int(cfg.get("browser_bridge_port")
                       or browser_bridge.DEFAULT_PORT)
        except (TypeError, ValueError):
            port = browser_bridge.DEFAULT_PORT
        if self._browser_requests is None:
            self._browser_requests = queue.SimpleQueue()
            try:
                self.root.bind_class("Toplevel", "<Map>",
                                     self._on_window_mapped, add="+")
            except tk.TclError:
                pass
            try:
                self.root.after(100, self._drain_browser_requests)
            except tk.TclError:
                pass
        # The extension also hands over what passing a check for people in
        # Chrome or Edge earns: CommonLII's CloudFlare clearance, for the
        # English Reports' scans (eng_rep_pdf), and Google's CAPTCHA
        # exemption, with the page it stood in front of, for Scholar
        # (scholar_extension).
        bridge = browser_bridge.BrowserBridge(
            self._browser_requests.put, port=port,
            on_clearance=self._extension_clearance,
            on_page=scholar_extension.deliver_page)
        self._browser_bridge = bridge
        scholar_extension.bridge = bridge
        scholar_extension.on_answered = self._raise_after_browser
        bridge.start()
        return bridge

    @staticmethod
    def _extension_clearance(data: dict):
        """What the extension hands over from a page that loaded past a check
        for people (the bridge's /clearance): Scholar's to scholar_extension,
        the rest (CommonLII's) to eng_rep_pdf."""
        if scholar_extension.handles(str(data.get("url") or "")):
            return scholar_extension.accept_clearance(data)
        return eng_rep_pdf.accept_browser_clearance(data)

    def _raise_after_browser(self) -> None:
        """The reader has answered a CAPTCHA in their browser: the window the
        page it stood in front of opens comes to the front (see
        _on_window_mapped).  Called off the Tk thread; it only sets a time."""
        self._browser_raise_until = (time.monotonic()
                                     + self._BROWSER_RAISE_SECONDS)

    def _stop_browser_bridge(self) -> None:
        """Give the extension's port up.  Off the Tk thread: the server can
        take half a second to notice."""
        bridge, self._browser_bridge = self._browser_bridge, None
        if scholar_extension.bridge is bridge:
            scholar_extension.bridge = None
        if bridge is not None:
            threading.Thread(target=bridge.close, daemon=True).start()

    def _scholar_routes(self) -> tuple:
        """The browsers Google Scholar is fetched through, in the reader's
        order: those turned on, the built-in one only with its runtime."""
        order, off = app_settings.load_routes("scholar", _SCHOLAR_ROUTES)
        return tuple(r for r in order if r not in off and (
            r != "builtin" or self._background_browser_available))

    def scholar_routes_changed(self) -> tuple:
        """The browsers were chosen anew: tell the fetcher, if there is one
        yet.  Returns those there are to be."""
        routes = self._scholar_routes()
        with self._scholar_init_lock:
            if self._scholar is not None:
                self._scholar.routes = routes
        return routes

    def _toggle_browser_bridge(self) -> None:
        """Settings ▸ Open Citations Clicked in Chrome Here."""
        on = bool(self._browser_link_var.get())
        cfg = load_config()
        cfg["browser_extension"] = on
        save_config(cfg)
        if on:
            self._start_browser_bridge()
        else:
            self._stop_browser_bridge()

    def _drain_browser_requests(self) -> None:
        """The Tk thread's half of a click in Chrome: open what has come in
        since the last look.  (The bridge's threads only queue them — see
        SpotlightHotkey._heard for why nothing but the Tk thread touches Tk.)"""
        while True:
            try:
                request = self._browser_requests.get_nowait()
            except queue.Empty:
                break
            try:
                self._open_from_browser(request)
            except Exception as exc:
                print(f"[browser] opening a citation from Chrome failed: "
                      f"{exc}")
        try:
            self.root.after(100, self._drain_browser_requests)
        except tk.TclError:
            pass                    # shutting down

    def _open_from_browser(self, request: dict) -> None:
        """Open a citation clicked in Chrome.  A link comes as its action —
        the app's own (see browser_bridge.detect), or the same kind of action
        the extension builds when it reads a page without the app — and opens
        as a link in a brief does.  Text alone (the reader's right-click on a
        selection) opens as if typed into Spotlight: a citation at once, and
        anything else, a case name say, as Spotlight's list of cases."""
        kind = request.get("kind") or ""
        value = request.get("value") or ""
        text = " ".join((request.get("text") or "").split())
        if kind and value:
            if kind not in self._BROWSER_KINDS:
                return
            if (kind in ("browse", "statpdf", "frpdf")
                    and not value.startswith(("https://", "http://"))):
                return              # only ever a web page
            self._browser_raise_until = (time.monotonic()
                                         + self._BROWSER_RAISE_SECONDS)
            action = (kind, value)
            if kind in STATUTE_SOURCES:
                # The main window is usually hidden, so a section that
                # can't be opened says so where the reader is looking; and
                # one whose source the app couldn't reach opens on the web.
                citation_opener.open_statute_action(
                    self.root, action, self._status_var.set, app=self,
                    on_missing=self._notify_lookup_miss,
                    on_unreachable=lambda message: self._open_on_web(
                        action, text, message))
                return
            citation_opener.follow_citation(self, self.root, action,
                                            self._status_var.set, snippet=text)
            return
        if not text:
            return
        self._browser_raise_until = (time.monotonic()
                                     + self._BROWSER_RAISE_SECONDS)
        if not self._open_lookup_query(text):
            self.spotlight.search(text)

    def _open_on_web(self, action: tuple, text: str, message: str) -> None:
        """Open *action*'s web page (see browser_links) after the app could
        not fetch it for itself, saying so.  *message* — the error itself —
        goes to the terminal: the reader needs only the gist."""
        print(f"[browser] {message}")
        url = browser_links.browser_url(action, text)
        if not url:
            self._notify_lookup_miss(message)
            return
        try:
            webbrowser.open(url)
        except Exception:
            pass
        kind, value = action
        try:
            label = STATUTE_SOURCES[kind].spec_label(value)
        except Exception:
            label = text or value
        host = SOURCE_HOST.get(kind, "its source")
        self._notify_lookup_miss(f"GetCases couldn't reach {host} for "
                                 f"{label}, so it is open in your browser "
                                 "instead.")

    def _on_window_mapped(self, event) -> None:
        """Bring the first window a click in Chrome opens to the front.  The
        app is in the background when the click comes, and a window it opens
        then appears behind the browser (on Windows and macOS the system
        keeps it there) unless the app puts it in front."""
        win = event.widget
        if (not self._browser_raise_until
                or not isinstance(win, tk.Toplevel)):
            return
        if time.monotonic() > self._browser_raise_until:
            self._browser_raise_until = 0.0
            return
        self._browser_raise_until = 0.0
        if win is self.spotlight.popup:
            return                  # Spotlight takes the front by itself
        try:
            win.after(0, lambda: bring_to_front(win))
        except tk.TclError:
            pass

    #: Sites a lookup reaches: their connections opened while Spotlight is
    #: being typed into, so the lookup does not wait on the handshakes.
    _WARM_HOSTS = ("https://tile.loc.gov/", "https://www.govinfo.gov/",
                   "https://static.case.law/",
                   "https://www.courtlistener.com/")
    _WARM_EVERY_S = 60.0     # connections left idle longer are closed
    _WARM_API_CONNECTIONS = 3

    def _warm_scholar(self) -> None:
        """Start browser setup off the UI thread, at most once a minute."""
        now = time.monotonic()
        if (not _SCHOLAR_AVAILABLE or
                now - getattr(self, "_scholar_warmed_at", float("-inf")) < self._WARM_EVERY_S):
            return
        self._scholar_warmed_at = now

        def run():
            try:
                self._get_scholar().warm_browser()
            except Exception as exc:
                print(f"[scholar] browser warm-up unavailable: {exc}")

        threading.Thread(target=run, name="scholar-warmup", daemon=True).start()

    def _scholar_at_startup(self) -> None:
        """As the app starts: search Google Scholar once, in the background,
        to find a browser that gets its pages, so the reader's first search
        goes straight to that browser, already started
        (GoogleScholarFetcher.find_route).  With Settings ▸ Warm Up Google
        Scholar at Startup turned off, only the first browser is prepared."""
        if not _SCHOLAR_AVAILABLE:
            return
        if load_config().get("scholar_startup_search") is False:
            self._warm_scholar()
            return
        # The search starts the browser itself: no other warm-up meanwhile.
        self._scholar_warmed_at = time.monotonic()

        def run():
            try:
                self._get_scholar().find_route()
            except Exception as exc:
                print(f"[scholar] startup search failed: {exc}")

        threading.Thread(target=run, name="scholar-startup-search",
                         daemon=True).start()

    def _toggle_scholar_startup_search(self) -> None:
        """Settings ▸ Warm Up Google Scholar at Startup (on by default)."""
        cfg = load_config()
        cfg["scholar_startup_search"] = bool(self._scholar_startup_var.get())
        save_config(cfg)

    def _warm_for_lookup(self) -> None:
        """Open connections to the case sources while the reader types.

        Runs in the background at most once a minute.
        """
        now = time.monotonic()
        if now - getattr(self, "_warmed_at", float("-inf")) < self._WARM_EVERY_S:
            return
        self._warmed_at = now
        self._warm_scholar()
        # CourtListener's API is asked through a session of its own (made
        # here: the token lives in a Tk variable).
        try:
            client = (self._get_client()
                      if self._token_var.get().strip() else None)
        except Exception:
            client = None
        api = getattr(client, "_session", None)

        def head(session, url: str) -> None:
            try:
                session.head(url, timeout=5, allow_redirects=False)
            except Exception:
                pass                # only a connection lost

        def run() -> None:
            hosts = [(web_session.anon_session, u) for u in self._WARM_HOSTS]
            if api is not None:
                # One connection for each search a name sends at once (see
                # cl_name_ranked_search): asked together, each opens its
                # own, and none of the three waits on a handshake.
                hosts.extend(
                    [(api, "https://www.courtlistener.com/api/rest/v4/")]
                    * self._WARM_API_CONNECTIONS)
            in_parallel(*(lambda s=s, u=u: head(s, u) for s, u in hosts))

        threading.Thread(target=run, daemon=True).start()

    _name_indexes_warmed = False

    def _warm_name_indexes(self) -> None:
        """Have the indexes of cases on this machine read by the time a case
        is typed: the Supreme Court's, with those the Court's own table of
        the Term has added, and the English Reports', whose names took over a
        second of the first search."""
        if self._name_indexes_warmed:
            return
        self._name_indexes_warmed = True

        def run() -> None:
            import scotus_recent
            try:
                scotus_index.index()
                eng_rep.search_by_name("warm")
                term = scotus_recent.current_term()
                for t in (term - 1, term):
                    scotus_index.add_recent(
                        scotus_recent.fetch_term_opinions(t))
            except Exception as exc:
                print(f"[scotus-index] recent cases not added: {exc}")

        threading.Thread(target=run, daemon=True).start()

    def _open_saved_opinion(self, db, scholar_id: str, cite: str,
                            item: dict) -> None:
        """Open an opinion the database holds, raced like any other case (see
        CaseOpenRace): the saved text is at hand at once, by its own Scholar
        page.  *item* is the case as a search result describes it."""
        url = (f"https://scholar.google.com/scholar_case?case={scholar_id}"
               if scholar_id else "")

        def run() -> None:
            try:
                rec = db.get_by_scholar_id(scholar_id) or {}
            except Exception as exc:
                print(f"[spotlight-db] open failed: {exc}")
                rec = {}
            html = rec.get("html") or ""
            if not html:
                self._post_root(self.spotlight.notify,
                                "That saved opinion could not be read.")
                return

            def show() -> None:
                try:
                    _ScholarTextWindow(self.root, self, rec.get("url") or url,
                                       html, item=item)
                except tk.TclError:
                    pass

            self._post_root(show)

        def ordinary() -> None:
            threading.Thread(target=run, daemon=True).start()

        if not self.reporter_open_case(
                self.root, cite=cite, name=item["caseName"],
                fallback=ordinary, scholar_url=url):
            ordinary()

    def _open_lookup_query(self, query: str,
                           before_open=lambda: None) -> bool:
        """Open *query* straight away when it is a citation Spotlight reads —
        a statute, rule or regulation, the Federal Register, legislative
        history, the SEC's or the English Reports, or a case — and say
        whether it was.  *before_open* runs just before it opens (Spotlight
        takes its popup down there).  False leaves a case name, or anything
        else, to the caller to search for.

        Spotlight and the browser extension (see :meth:`_open_from_browser`)
        both come this way, so a citation clicked in Chrome opens exactly as
        one typed into Spotlight does."""
        # 1. Federal Register: "88 Fed. Reg. 382" or "88 FR 382".
        fr_action = federal_register.parse_query(query)
        if fr_action:
            before_open()
            citation_opener.open_statute_action(
                self.root, fr_action, self._status_var.set, app=self
            )
            return True

        # 1b. Legislative history: "116 Cong. Rec. 36481", "S. Rep. No.
        # 95-797", "Cong. Globe, 39th Cong., 1st Sess. 2765".
        leg_action = legislative_history.parse_query(query)
        if leg_action:
            before_open()
            open_leghist(self.root, leg_action[1], self._status_var.set,
                         app=self)
            return True

        # 1c. The SEC's Decisions and Reports: "8 S.E.C. 893, 915" —
        # at HathiTrust, not the case search, which would read "S.E.C."
        # as a court's reporter and find nothing.
        sec_action = sec_decisions.parse_query(query)
        if sec_action:
            before_open()
            open_links.open_sec(self.root, sec_action[1], self._status_var.set,
                                app=self)
            return True

        # 1a. Statute / regulation / federal rule: "42 USC 1983(b)",
        # "29 CFR 1614.105", "Fed. R. Civ. P. 56", "Cal. Penal Code 187".
        # The section sign is optional — it can't be typed on a keyboard.
        statute = parse_statute_query(query)
        if statute:
            before_open()
            citation_opener.open_statute_action(
                self.root, statute, self._status_var.set, app=self,
                on_missing=self._notify_lookup_miss,
            )
            return True

        # 1b. English Reports citation ("156 Eng. Rep. 145", "95 E.R. 807"):
        # handle it as an E.R. cite end-to-end.  open_eng_rep opens the
        # CommonLII scan when the cite is in our index, and otherwise falls
        # back to a CommonLII search (in the browser) with a status note.
        # Either way it must NOT fall through to the Google Scholar /
        # CourtListener case search below: that treats "Eng. Rep." as a U.S.
        # reporter and spends many seconds on a doomed lookup that, after the
        # popup has already closed, looks like the app has hung.
        er_m = eng_rep.ER_CITE_RE.search(query)
        if er_m:
            before_open()
            open_eng_rep(self.root, eng_rep.cite_spec(er_m),
                         self._status_var.set, app=self)
            return True
        # ... or its original nominate-report form ("9 Exch. 341",
        # "Cro. Jac. 489").  Resolution-gated in eng_rep, so a U.S. cite
        # sharing an abbreviation falls through to the case search below.
        nom = eng_rep.iter_nominate_cites(query)
        if nom:
            before_open()
            open_eng_rep(self.root, nom[0][2], self._status_var.set,
                         app=self)
            return True

        # The opinion/brief readers recognize several case-citation forms
        # that the permissive hand-typed parser below cannot normalize on
        # its own: early federal reporters ("1 Sumner, 73", "35 Fed.
        # Rep. 665"), Federal Cases case numbers, federal slip opinions,
        # and similar special forms.  Reuse that shared detector so the
        # same citation opens directly from Spotlight too.
        detected = only_case_cited(query)
        if detected and detected[2][0] != "cite":
            before_open()
            citation_opener.follow_citation(
                self, self.root, detected[2], self._status_var.set,
            )
            return True

        # 2. Case citation: "365 U.S. 167" or "Monroe v. Pape, 365 U.S. 167, 171"
        parsed = parse_citation_line(query)
        if detected:
            start, _end, (_kind, target) = detected
            cite, _, pin = target.partition("@")
            # Preserve the broader parser's case-name fallback when it
            # found one; otherwise take the caption preceding the shared
            # detector's citation span.
            name = parsed[0] if parsed else query[:start]
            name = name.strip().rstrip(",;–—- ").strip()
            parsed = name, cite, pin
        if parsed:
            name, cite, pin = parsed
            # "(2025)" after the cite: with the name, what picks the case
            # when more than one begins on the cited page.
            year = citation_line_year(query)
            fetcher = (
                self._get_scholar() if _SCHOLAR_AVAILABLE else None
            )
            client = (
                self._get_client()
                if self._token_var.get().strip() else None
            )
            if fetcher is not None or client is not None:
                before_open()
                self._open_typed_case_citation(query, name, cite, pin, year,
                                               fetcher, client)
                return True

        return False

    def _open_typed_case_citation(self, query: str, name: str, cite: str,
                                  pin: str, year: str, fetcher, client, *,
                                  choose: bool = True) -> None:
        """Open a case citation as typed (see :meth:`_open_lookup_query`):
        its scan first, as a search result opens — the scan is up the moment
        it is found, and the text comes in behind it for T to show — and with
        no scan anywhere, its text: Google Scholar's, or failing that
        static.case.law's, or CourtListener's as the last resort.  The
        Federal Appendix keeps its own scan route, as a search result's does.

        Where nothing opens because several cases bear the citation and
        nothing typed says which — CourtListener files three under "2 Va.
        319" — the reader is asked which (*choose*), and the one picked is
        opened the same way, by its name and year."""

        def run(scholar=fetcher) -> None:
            # The popup is already gone; a citation that resolves nowhere
            # would otherwise end in silence, which reads as the app having
            # hung.  (Asked here, not there, the case picked opens as a
            # typed citation does: its scan first.)
            if self._try_open_citation(
                name, cite, pin, scholar, client, year=year, choose=False,
            ):
                return
            cases = us_reports_cites.cases_beginning_at(client, cite) if choose else []
            if cases_by_another_name(name, cases, year):
                self._post_root(self._ask_which_cited_case, query, cite,
                                pin, cases, fetcher, client, name)
                return
            if len(cases) > 1:
                self._post_root(self._ask_which_cited_case, query, cite,
                                pin, cases, fetcher, client)
                return
            label = f"{name}, {cite}" if name else cite
            self._post_root(self._notify_lookup_miss,
                            f"No case found for {label}.")

        def as_text() -> None:
            threading.Thread(target=run, daemon=True).start()

        def after_the_race() -> None:
            # Every source came back empty at once (see CaseOpenRace): the
            # rest of the text path's tries — a scan by the citation alone, a
            # page of orders, which of several cases — with Google Scholar,
            # asked already, left out.
            threading.Thread(target=run, args=(None,), daemon=True).start()

        action = ("cite", f"{cite}@{pin}" if pin else cite)
        # A page of orders typed with no name to pick the order: the reader
        # picks it (ask_orders), not the page shown named for no case.
        if FED_APPX_RE.search(cite) or not self.open_cited_case_pdf(
                self.root, action, query, self._status_var.set,
                fallback=as_text, name=name, ask_orders=True,
                race=True, year=year, race_fallback=after_the_race):
            as_text()

    def _ask_which_scholar_case(self, parent, cite: str, pin: str,
                                mates: list, fetcher, client,
                                prefetch_pdf: bool = True) -> None:
        """Ask which of the cases Google Scholar lists at *cite* is meant
        (see GoogleScholarFetcher.take_page_mates), then open that one — by
        its name and year, which pick it from the same results."""
        # Scholar's titles come in capitals as often as not ("NAT INST OF
        # HEALTH v. AM PUBLIC HEALTH ASSN").
        cases = [{"name": normal_case_caption(r.title) or r.title,
                  "year": scholar_source_year(r.source)} for r in mates]
        self._ask_which_case_at(parent, cite, pin, cases, fetcher, client,
                                prefetch_pdf)

    def _ask_which_case_at(self, parent, cite: str, pin: str, cases: list,
                           fetcher, client, prefetch_pdf: bool = True,
                           name: str = "") -> None:
        """Ask which of *cases* — the cases beginning at *cite*, ``{"name",
        "year"[, "url"]}`` — is meant, as an E.R. page's are asked, and open
        that one by its name and year; failing that, its static.case.law scan
        (``url``) where one came with it.  Asked once: a case picked that
        cannot be opened either is a miss, said so.  *name*: the name the
        citation came with, where none of them answers to it (see
        cases_by_another_name)."""
        try:
            host = parent if parent.winfo_exists() else self.root
        except (AttributeError, tk.TclError):
            host = self.root
        chosen = case_chooser.choose_cited_case(host, cite, cases,
                                                bring_to_front=bring_to_front,
                                                name=name)
        if chosen is None:
            return

        def run() -> None:
            if self._try_open_citation(
                    chosen["name"], cite, pin, fetcher, client,
                    prefetch_pdf=prefetch_pdf, view_parent=parent,
                    year=chosen.get("year", ""), choose=False):
                return
            if chosen.get("url"):
                self._post_case_law_pdf(chosen["url"], cite, pin,
                                        chosen["name"], parent=parent,
                                        expected_name=chosen["name"])
                return
            self._post_root(
                self._notify_lookup_miss,
                f"Couldn't open {chosen['name']}, {cite}.", parent)

        threading.Thread(target=run, daemon=True).start()

    def _ask_which_cited_case(self, query: str, cite: str, pin: str,
                              cases: list, fetcher, client,
                              name: str = "") -> None:
        """Ask which of *cases* the citation means, and open that one — asked
        once: if the case picked cannot be opened either, that is a miss.
        *name*: the name typed with it, where none of them answers to it."""
        chosen = case_chooser.choose_cited_case(self.root, cite, cases,
                                                bring_to_front=bring_to_front,
                                                name=name)
        if chosen is None:
            return
        self._open_typed_case_citation(
            query, chosen["name"], cite, pin, chosen.get("year", ""),
            fetcher, client, choose=False)

    def _notify_lookup_miss(self, message: str, parent=None) -> None:
        """Tell the reader that a citation they typed found nothing — "No
        case found for 145 S. Ct. 9999.", "No such provision found: 42 U.S.C.
        § 99999." — rather than leaving the lookup to end in silence.

        Asked from a window still on screen (Quick Look Up, the statute
        dialog), a message box over it.  Asked from Spotlight, whose popup is
        long closed and whose main window is often hidden, a box would have
        nothing to sit on — so the toast in Spotlight's place, held long
        enough to read."""
        self._status_var.set(message)
        try:
            shown = parent is not None and bool(parent.winfo_exists()) \
                and bool(parent.winfo_viewable())
        except (tk.TclError, AttributeError):
            shown = False
        if shown:
            try:
                messagebox.showinfo("Not Found", message, parent=parent)
                return
            except tk.TclError:
                pass
        self.spotlight.notify(message, duration_ms=8000)

    # ------------------------------------------------------------------
    # Settings dialog
    # ------------------------------------------------------------------

    def _post_root(self, fn, *args) -> None:
        try:
            self.root.after(0, fn, *args)
        except tk.TclError:
            pass

    def _post_case_law_pdf(self, url: str, cite: str, pin: str = "",
                           name: str = "", expected_name: str = "",
                           parent: "Optional[tk.Misc]" = None) -> None:
        title = f"{name} — {cite}" if name and cite else (cite or name)
        if pin:
            title += f" at {_pin_display(pin)}"
        view_parent = self.root if parent is None else parent

        def open_pdf() -> None:
            self._status_var.set(f"Opening {cite or name} (case.law PDF)…")
            open_case_law_pdf(
                view_parent, url, title, self._status_var.set, app=self,
                expected_name=expected_name,
            )

        self._post_root(open_pdf)

    # ------------------------------------------------------------------
    # Following a citation clicked inside a PDF
    # ------------------------------------------------------------------

    def open_cited_case_pdf(self, parent: tk.Misc, action: tuple,
                            snippet: str = "",
                            status=lambda _s: None, fallback=None,
                            name: str = "", context_name: str = "",
                            ask_orders: bool = False, *,
                            race: bool = False, year: str = "",
                            scholar_url: str = "",
                            known_item: "Optional[dict]" = None,
                            race_fallback=None,
                            prefer_scan: bool = False,
                            context_year: str = "",
                            scholar: bool = True) -> bool:
        """Open the case a citation names on its scan, or at once on whichever
        of its scan and its text comes first (see case_lookup, whose
        CaseWanted says what each of these means).

        *action* is a citation link's, ``("cite", "410 U.S. 113@115")``; the
        name is read from *snippet*, the words of the link, unless it is
        given.  *fallback* runs where there is no scan, and *race_fallback*
        in its place where a race finds no text either.  Returns whether it
        is a case that can be looked for; the rest comes later."""
        kind, value = action if isinstance(action, tuple) else ("", "")
        cite, _, pin = str(value).partition("@")
        cite = cite.strip()
        if kind != "cite" or not cite:
            return False
        # A search result's caption has the words searched for marked in it.
        name = (re.sub(r"<[^>]+>", "", name or "").strip()
                or citation_link_name(snippet, cite))
        CaseLookup(
            self, parent, CaseWanted(
                cite, pin, name, year, context_name=context_name,
                context_year=context_year, ask_orders=ask_orders, race=race,
                prefer_scan=prefer_scan, scholar_url=scholar_url,
                known_item=known_item, scholar=scholar),
            status, fallback, race_fallback).start()
        return True

    def reporter_open_case(self, parent, item: Optional[dict] = None,
                           cite: str = "", name: str = "",
                           fallback=None, scholar_url: str = "",
                           year: str = "", scholar: bool = True) -> bool:
        """Open a case clicked in a list of search results: its scan and its
        text looked for at once, and whichever of the scan and Google
        Scholar's text comes first opened (see CaseOpenRace).

        The one place search results — the main window's and Spotlight's —
        ask, so all of them mean the same thing by Reporter View.  What the
        row already knows goes along: a CourtListener result's cluster
        (*item*), a Google Scholar result's own page (*scholar_url*), the
        year it was decided.  ``scholar=False``: a case Scholar has said it
        has no copy of, which is not asked for it.
        Returns whether the lookup took the click; False leaves the caller to
        open the case however it normally would."""
        if item is not None:
            cite = cite or pick_citation(item.get("citation") or [])
            name = name or str(
                item.get("caseName") or item.get("case_name") or "")
            name = re.sub(r"<[^>]+>", "", name).strip()
            _name, item_year = case_name_and_year(item, name)
            year = year or item_year
        if not str(cite or "").strip():
            return False
        return self.open_cited_case_pdf(
            parent if parent is not None else self.root, ("cite", cite),
            name, self._safe_root_status, fallback=fallback, name=name,
            race=True, year=year, scholar_url=scholar_url, known_item=item,
            scholar=scholar)

    def _safe_root_status(self, text: str) -> None:
        try:
            self._status_var.set(text)
        except (AttributeError, tk.TclError):
            pass

    def open_supreme_court_pdf(self, parent, url: str, name: str, *,
                               citation: str = "", docket: str = "",
                               decided: str = "", writing: str = "merits",
                               status=None) -> None:
        """Open an opinion from the Supreme Court's own site (see
        case_lookup.open_from_court)."""
        case_lookup.open_from_court(
            self, parent, url, name, citation=citation, docket=docket,
            decided=decided, writing=writing,
            status=status or self._safe_root_status)

    def show_cited_case(self, parent, data: bytes, url: str, cite: str,
                        name: str, *, status, watch=None, page_meta=None,
                        race=None, **known) -> None:
        """Show a case's scan, its text on the way behind it (see
        cited_scan.CitedScan, which takes what else is *known*).  *watch* is
        the load that brought it: a case the reader has stopped waiting for is
        let go, and one slow enough to have had a status window opens in that
        window's place."""
        if watch is not None and watch.cancelled:
            return
        geometry = watch.hand_off() if watch is not None else None
        CitedScan(self, data, url, cite, name, status=status, **known).show(
            parent, geometry=geometry or "", page_meta=page_meta, race=race)

    def scholar_fetcher(self):
        """Google Scholar's fetcher, or None without its libraries."""
        return self._get_scholar() if _SCHOLAR_AVAILABLE else None

    def _cited_pdf_window_closed(self, window) -> None:
        self._cited_pdf_windows.discard(window)

    def _open_case_law_text(self, parent, cap: "CasePdfTextSource",
                            cite: str, pin: str, prefetch_pdf: bool = True,
                            retry_url: str = "") -> None:
        """Open static.case.law's text of a case in a window of its own, at
        the pin cite's page, and — where Google Scholar found the case but
        its page would not load — retrying Scholar's copy behind it."""
        try:
            w = _ScholarTextWindow(
                parent, self, "", "", item=dict(cap.item),
                cl_text=cap.text, cl_parts=list(cap.parts),
                cl_blocks=list(cap.blocks), prefetch_pdf=prefetch_pdf,
                primary_source_label=cap.source_label,
                primary_source_url=cap.source_url,
                primary_source_kind=cap.kind,
            )
            if pin:
                w.jump_to_cite_page(cite, pin)
            if retry_url:
                w.retry_scholar(cite, retry_url)
        except tk.TclError:
            pass

    def _try_open_citation(self, name: str, cite: str, pin: str,
                           fetcher, client, prefetch_pdf: bool = True,
                           view_parent: "Optional[tk.Misc]" = None,
                           year: str = "", choose: bool = True) -> bool:
        """Resolve one case citation and open its window (call from a
        worker thread).  Google Scholar by citation first — retrying as a
        name+citation search — with a pin-cite jump; then static.case.law's
        text of the printed report, which is paginated to the very reporter
        the citation names; then the CourtListener text.  Returns False when
        nothing was found.

        ``name`` (however much of the case name came with the citation) and
        ``year`` (from its parenthetical) pick the case when more than one
        begins on the cited page.

        ``prefetch_pdf=False`` opens the text without warming the official PDF
        in the background — used by the PDF brief viewer, where a second PDF
        load alongside the open brief can hang the app.

        Where nothing opens and several cases begin at the citation, the
        reader is asked which (*choose*), as for an E.R. page, and the one
        picked opens by its name — True then too: the lookup ended in the
        question, not in nothing.  So too where the name answers to none of
        the cases there but one may be its case by another name (see
        cases_by_another_name): the reader is told there is no exact
        match, and picks or cancels."""
        target_parent = self.root if view_parent is None else view_parent
        # Federal Appendix cases are scans Google Scholar rarely has — open the
        # static.case.law PDF built straight from the citation.
        if FED_APPX_RE.search(cite):
            url = static_case_law_url(cite)
            if url:
                title = f"{name} — {cite}" if name else cite
                self._post_root(
                    lambda u=url, t=title: open_case_law_pdf(
                        target_parent, u, t, self._status_var.set, app=self,
                    )
                )
                return True
        # Federal Cases likewise: Google Scholar finds hardly any by citation
        # (not Corfield v. Coryell, 6 F. Cas. 546, nor Ex parte Merryman, 17
        # F. Cas. 144), and asking it took four searches — some sixteen
        # seconds — before static.case.law, which holds the whole reporter,
        # answered in two.  So static.case.law is asked first — as for every
        # lower federal court's decision older than Scholar's copies of them
        # (see scholar_lacks): Loeb v. Eastman Kodak Co., 183 F. 704 (3d
        # Cir. 1910).
        if scholar_lacks(cite, year):
            cap = source_texts.case_law_text_source([cite], name, year)
            if cap is not None:
                self._post_root(lambda: self._open_case_law_text(
                    target_parent, cap, cite, pin, prefetch_pdf))
                return True
        # CourtListener's record of the case at this citation: asked for at
        # most once, by the first step that needs it.
        cl_case: dict = {}

        def cl_target() -> "Optional[dict]":
            if "item" not in cl_case:
                cl_case["item"] = None
                if client is not None and cite:
                    try:
                        cl_case["item"] = cl_item_for_citation(
                            client, cite, name=name)
                    except Exception as exc:
                        print(f"[citelist] courtlistener {cite!r}: {exc}")
            return cl_case["item"]

        def case_facts() -> tuple:
            """The case's citations, year and state, from the citation
            and CourtListener's record of it — what a hit found by its
            name alone must agree with."""
            target = cl_target() or {}
            cites = [cite, *case_law_files.official_series_for(cite, name, year),
                     *[str(c) for c in target.get("citation") or []]]
            case_year = year or str(target.get("dateFiled")
                                    or target.get("date_filed") or "")[:4]
            state = next((s for s in map(cite_state, cites) if s), "")
            return cites, case_year, state

        if fetcher is not None:
            result = None
            mates: list = []
            try:
                for lookup_cite in citation_search_variants(cite):
                    result = fetcher.fetch_by_citation(
                        lookup_cite, case_name=name, year=year)
                    # Several cases begin at it and nothing said which: the
                    # reader is asked (below), not handed Scholar's first.
                    mates = take_page_mates(fetcher)
                    if mates:
                        break
                    if not result and name:
                        result = scholar_named_hit(
                            fetcher, name, lookup_cite, year, case_facts)
                    if result:
                        break
            except Exception as exc:
                print(f"[citelist] scholar {cite!r}: {exc}")
            if mates:
                self._post_root(self._ask_which_scholar_case, target_parent,
                                cite, pin, mates, fetcher, client,
                                prefetch_pdf)
                return True
            if result:
                url, html = result

                def open_scholar() -> None:
                    try:
                        w = _ScholarTextWindow(target_parent, self, url, html,
                                               item=None,
                                               prefetch_pdf=prefetch_pdf)
                        if pin:
                            w.jump_to_cite_page(cite, pin)
                    except tk.TclError:
                        pass

                self._post_root(open_scholar)
                return True
        # Google Scholar found the case on its results page but the opinion
        # page didn't load — fall back to the next-best text now and retry this
        # exact Scholar opinion in the background (the toggle lights up if it
        # comes through).
        retry_url = ""
        if fetcher is not None:
            try:
                retry_url = fetcher.take_post_search_failure() or ""
            except Exception:
                retry_url = ""
        cap = source_texts.case_law_text_source([cite], name) if cite else None
        if cap is not None:
            self._post_root(lambda: self._open_case_law_text(
                target_parent, cap, cite, pin, prefetch_pdf, retry_url))
            return True
        if client is not None:
            try:
                target = cl_target()
                if target:
                    parts, blocks, plain, cluster = case_text.assemble_case_parts(
                        client, target,
                    )
                    if parts or plain:
                        def open_cl() -> None:
                            try:
                                w = _ScholarTextWindow(
                                    target_parent, self, "", "",
                                    item=target, cl_text=plain,
                                    cl_parts=parts, cl_blocks=blocks,
                                    prefetch_pdf=prefetch_pdf,
                                )
                                if retry_url:
                                    w.retry_scholar(cite, retry_url)
                            except tk.TclError:
                                pass

                        self._post_root(open_cl)
                        return True
            except Exception as exc:
                print(f"[citelist] courtlistener {cite!r}: {exc}")
        # The name answers to no case at the citation, though one there may
        # be its case by another name (see cases_by_another_name): the
        # reader picks, rather than that case's scan opening unasked below
        # (or, with no scan, nothing) — or, not to ask (*choose*), nothing
        # opens, and the caller asks.
        cases = (us_reports_cites.cases_beginning_at(client, cite)
                 if cite and (name or "").strip() else None)
        if cases and cases_by_another_name(name, cases, year):
            if not choose:
                return False
            self._post_root(self._ask_which_case_at, target_parent, cite,
                            pin, cases, fetcher, client, prefetch_pdf, name)
            return True
        pdf = case_law_files.case_law_pdf_for_cite(cite, name, year) if cite else None
        if pdf:
            self._post_case_law_pdf(
                pdf, cite, pin, name, parent=target_parent,
            )
            return True
        # A page of the U.S. Reports' orders is no one case's, so nothing
        # above answers for it; the page itself does — the order a name picks
        # out, or else the page named for no case (see scan_finder.find_scan).
        us = normalized_us_cite(cite)
        if us and orders_only(case_law_files.case_law_page_cases(us)):
            self._post_root(lambda: self.open_cited_case_pdf(
                target_parent, ("cite", f"{cite}@{pin}" if pin else cite),
                name, self._safe_root_status, name=name))
            return True
        # Nothing opened, and several cases begin at the citation — nothing
        # said which, or what did answers to none the sources could open:
        # the reader picks, rather than hearing that nothing was found.
        if choose and cite:
            if cases is None:
                cases = us_reports_cites.cases_beginning_at(client, cite)
            if len(cases) > 1:
                self._post_root(self._ask_which_case_at, target_parent, cite,
                                pin, cases, fetcher, client, prefetch_pdf)
                return True
        return False

    # ------------------------------------------------------------------
    # Open Brief — load a brief and highlight every citation in it
    # ------------------------------------------------------------------

    def _open_brief(self) -> None:
        """Ctrl+B / Brief menu: pick a brief and open it with its citations
        highlighted and clickable.  PDF, Word, RTF and text briefs are all read
        to text and shown in the same reader (a PDF's text layer is extracted;
        scanned PDFs with no text layer have nothing to detect)."""
        path = filedialog.askopenfilename(
            title="Open a brief",
            parent=self.root,
            filetypes=[
                ("Briefs", "*.pdf *.docx *.doc *.rtf *.txt"),
                ("PDF", "*.pdf"),
                ("Word document", "*.docx *.doc"),
                ("Rich Text", "*.rtf"),
                ("Text", "*.txt"),
                ("All files", "*.*"),
            ],
        )
        if not path:
            return
        self._open_brief_text(path)

    def _open_brief_text(self, path: str) -> None:
        try:
            text = brief_reader.extract_text(path)
        except Exception as exc:
            messagebox.showerror(
                "Open Brief", f"Could not read this file:\n\n{exc}",
                parent=self.root,
            )
            return
        if not text.strip():
            messagebox.showwarning(
                "Open Brief",
                "No selectable text was found in this file.  If it's a scanned "
                "document (images only), its citations can't be detected.",
                parent=self.root,
            )
            return
        if path.lower().endswith(".pdf"):
            try:
                with open(path, "rb") as fh:
                    brief_cache_record(fh.read(), os.path.basename(path),
                                        "text")
            except Exception as exc:
                print(f"[brief-cache] could not cache {path}: {exc}")
        brief_windows.BriefTextWindow(self.root, self, os.path.basename(path), text)

    def _open_linked_pdf(self) -> None:
        """Brief menu: import a PDF and show it *as a PDF* with its citations
        detected and drawn as clickable links on the page (cases / statutes /
        rules / regulations / Constitution open in the app).  Falls back to the
        text reader when the in-app PDF viewer libraries aren't installed."""
        path = filedialog.askopenfilename(
            title="Import a PDF to link its citations",
            parent=self.root,
            filetypes=[("PDF", "*.pdf"), ("All files", "*.*")],
        )
        if not path:
            return
        try:
            with open(path, "rb") as fh:
                data = fh.read()
        except Exception as exc:
            messagebox.showerror(
                "Import PDF", f"Could not read this file:\n\n{exc}",
                parent=self.root,
            )
            return
        pdf_data = normalize_pdf_bytes(data)
        if pdf_data is None:
            messagebox.showerror(
                "Import PDF", "That doesn't look like a PDF file.",
                parent=self.root,
            )
            return
        brief_cache_record(pdf_data, os.path.basename(path), "linked")
        brief_windows.LinkedPdfWindow(self.root, self, pdf_data, os.path.basename(path))

    def _fill_recent_briefs_menu(self) -> None:
        """Rebuild Brief ▸ Recent Briefs from the 30-day cache."""
        menu = self._recent_briefs_menu
        menu.delete(0, "end")
        entries = brief_cache_entries()
        if not entries:
            menu.add_command(
                label="(no briefs opened in the last 30 days)",
                state="disabled",
            )
            return
        for e in entries:
            opened = time.strftime(
                "%b %d", time.localtime(e.get("last_opened") or 0))
            label = f"{e.get('name') or 'brief.pdf'}   ·   {opened}"
            menu.add_command(
                label=label[:80],
                command=lambda e=e: self._reopen_recent_brief(e),
            )

    def _reopen_recent_brief(self, entry: dict) -> None:
        """Open a brief from the cache, restarting its 30-day clock."""
        data = brief_cache_read(entry)
        name = entry.get("name") or "brief.pdf"
        if data is None:
            messagebox.showwarning(
                "Recent Briefs",
                f"The cached copy of “{name}” is no longer available.",
                parent=self.root,
            )
            brief_cache_entries()  # prune
            return
        brief_cache_record(data, name, entry.get("mode") or "linked")
        if entry.get("mode") == "text":
            self._open_brief_from_bytes(data, name)
        else:
            brief_windows.LinkedPdfWindow(self.root, self, data, name)

    def _open_brief_from_bytes(self, data: bytes, name: str) -> None:
        """Text-reader fallback for an imported PDF when the in-app PDF viewer
        isn't available: write the bytes out, extract the text layer, and show
        the same clickable citations in the brief reader."""
        tmp: Optional[str] = None
        try:
            fd, tmp = tempfile.mkstemp(suffix=".pdf")
            os.close(fd)
            with open(tmp, "wb") as fh:
                fh.write(data)
            text = brief_reader.extract_text(tmp)
        except Exception as exc:
            messagebox.showerror(
                "Import PDF", f"Could not read this PDF:\n\n{exc}",
                parent=self.root,
            )
            return
        finally:
            if tmp:
                try:
                    os.unlink(tmp)
                except Exception:
                    pass
        if not text.strip():
            messagebox.showwarning(
                "Import PDF",
                "No selectable text was found in this PDF (it may be a scan).",
                parent=self.root,
            )
            return
        brief_windows.BriefTextWindow(self.root, self, name, text)

    # ------------------------------------------------------------------
    # Court picker
    # ------------------------------------------------------------------

    def _show_court_picker(self) -> None:
        CourtPickerDialog(self.root, self._selected_courts, self._on_courts_applied)

    def _on_courts_applied(self, selected: set[str]) -> None:
        # Selecting everything is the same as no filter
        if selected >= _all_court_ids():
            selected = set()
        self._selected_courts = selected
        if not selected:
            self._courts_btn_var.set("Courts: All ▾")
        elif len(selected) == 1:
            cid = next(iter(selected))
            label = "SCOTUS" if cid == "scotus" else _COURT_BLUEBOOK.get(cid, cid)
            self._courts_btn_var.set(f"Courts: {label} ▾")
        else:
            self._courts_btn_var.set(f"Courts: {len(selected)} selected ▾")

    # ------------------------------------------------------------------
    # Helpers
    # ------------------------------------------------------------------

    _COL_LABELS = {
        "case_name": "Case Name",
        "court": "Court",
        "date_filed": "Date Filed",
        "citation": "Citation",
        "status": "Status",
    }

    def _configure_tree_columns(self, tree: ttk.Treeview) -> None:
        for col, label in self._COL_LABELS.items():
            tree.heading(
                col, text=label,
                command=lambda c=col, t=tree: self._sort_tree(t, c),
            )
        tree.column("case_name", width=310, minwidth=150)
        tree.column("court", width=70, minwidth=50, anchor="center")
        tree.column("date_filed", width=85, minwidth=70, anchor="center")
        tree.column("citation", width=140, minwidth=80)
        tree.column("status", width=110, minwidth=70)

    def _sort_tree(self, tree: ttk.Treeview, col: str) -> None:
        """Sort *tree* by *col*, toggling direction on repeated clicks."""
        current_col, reverse = self._sort_state.get(id(tree), (None, False))
        reverse = (not reverse) if col == current_col else False
        self._sort_state[id(tree)] = (col, reverse)

        rows = [(tree.set(iid, col), iid) for iid in tree.get_children("")]
        rows.sort(key=lambda x: x[0].lower(), reverse=reverse)
        for idx, (_, iid) in enumerate(rows):
            tree.move(iid, "", idx)

        # Update headings to show the active sort indicator.
        for c, label in self._COL_LABELS.items():
            if c == col:
                label += "  ▼" if reverse else "  ▲"
            tree.heading(c, text=label)

    def _format_row(self, item: dict) -> tuple:
        """Return the tuple of column values for inserting a row into the tree."""
        case_name = item.get("caseName") or item.get("case_name") or "(unknown)"
        case_name = re.sub(r"<[^>]+>", "", case_name).strip()
        court = court_result_label(item)
        date_filed = item.get("dateFiled") or item.get("date_filed") or ""
        citation_str = pick_citation(item.get("citation", []))
        status = item.get("status") or item.get("precedentialStatus") or ""
        return (case_name, court, date_filed, citation_str, status)

    def _iid_to_idx(self, iid: str) -> int:
        """Convert a tree row iid to an index into self._results."""
        return int(iid)

    def _get_selected_item(self) -> Optional[tuple[int, dict]]:
        """Return (index, result-dict) for whichever tree has a selection."""
        for tree in (self._tree, self._orders_tree):
            sel = tree.selection()
            if sel:
                idx = self._iid_to_idx(sel[0])
                return idx, self._results[idx]
        return None

    def _on_row_select(self, source_tree: ttk.Treeview) -> None:
        sel = source_tree.selection()
        if not sel:
            return
        # Deselect the other trees so only one row is ever active
        other = self._orders_tree if source_tree is self._tree else self._tree
        if other.selection():
            other.selection_remove(*other.selection())
        if self._scholar_tree.selection():
            self._scholar_tree.selection_remove(*self._scholar_tree.selection())
        self._download_btn.config(state="normal")
        self._scholar_btn.configure(state="normal")
        self._show_preview(self._iid_to_idx(sel[0]))

    def _on_scholar_row_select(self) -> None:
        sel = self._scholar_tree.selection()
        if not sel:
            return
        for tree in (self._tree, self._orders_tree):
            if tree.selection():
                tree.selection_remove(*tree.selection())
        self._download_btn.config(state="disabled")  # no CourtListener record
        self._scholar_btn.configure(state="normal")
        idx = int(sel[0])
        if 0 <= idx < len(self._scholar_results):
            r = self._scholar_results[idx]
            self._set_preview(r.snippet or "(no snippet on the results page)")

    def _selected_scholar_result(self):
        sel = self._scholar_tree.selection()
        if sel:
            idx = int(sel[0])
            if 0 <= idx < len(self._scholar_results):
                return self._scholar_results[idx]
        return None

    def _get_client(self) -> Optional[CourtListenerClient]:
        token = self._token_var.get().strip()
        if not token:
            # Offer the entry dialog rather than only naming the menu it hides
            # behind.  The dialog opens on the main thread (this runs from
            # worker threads too) and this call still returns None — the token
            # arrives too late for it, but the next lookup will have it.
            if messagebox.askyesno(
                "Missing Token",
                "This needs a CourtListener API token.\n\n"
                "Enter one now?",
            ):
                try:
                    self.root.after(0, settings_dialogs.edit_token, self)
                except tk.TclError:
                    pass
            return None
        if self._client is None or self._client._session.headers.get(
            "Authorization"
        ) != f"Token {token}":
            self._client = CourtListenerClient(api_token=token)
            save_token(token)
        return self._client

    # ------------------------------------------------------------------
    # Search
    # ------------------------------------------------------------------

    def _do_search(self) -> None:
        if self._search_thread and self._search_thread.is_alive():
            return

        query = self._query_var.get().strip()
        if not query:
            messagebox.showwarning("Empty Query", "Please enter a search query.")
            return
        new_scholar_request(getattr(self, "_scholar", None))

        # A CourtListener token is needed for the CourtListener results only.
        # Without one, alert the user but still let Google Scholar (and the
        # other resources) search — just skip the CourtListener half.
        token = self._token_var.get().strip()
        if token:
            client = self._get_client()
            if client is None:
                return
        else:
            client = None
            if messagebox.askyesno(
                "No CourtListener Token",
                "No CourtListener API token is set — CourtListener results "
                "will be skipped.\n\nGoogle Scholar will still search.  "
                "Enter a token now to include CourtListener?",
            ):
                settings_dialogs.edit_token(self, wait=True)
                token = self._token_var.get().strip()
                if token:
                    client = self._get_client()

        # Snapshot the jurisdiction selection for both providers.  The Scholar
        # request runs on its own thread, so it should not observe a later
        # picker change midway through this search.
        selected_courts = frozenset(self._selected_courts)
        # CourtListener accepts space-separated court IDs; empty set = all.
        court = " ".join(sorted(selected_courts)) or None
        date_from = self._date_from_var.get().strip() or None
        date_to = self._date_to_var.get().strip() or None
        limit_text = self._result_limit_var.get().strip()
        if limit_text.lower() == "all":
            max_results = None
        else:
            try:
                max_results = int(limit_text)
                if max_results <= 0:
                    raise ValueError
            except ValueError:
                messagebox.showwarning(
                    "Invalid Result Count",
                    "CourtListener results must be a positive whole number "
                    'or "All".',
                )
                return
        self._search_generation += 1
        search_generation = self._search_generation

        # Clear previous results
        self._search_btn.config(state="disabled")
        self._download_btn.config(state="disabled")
        self._scholar_btn.configure(state="disabled")
        self._status_var.set("Searching…")
        for row in self._tree.get_children():
            self._tree.delete(row)
        for row in self._orders_tree.get_children():
            self._orders_tree.delete(row)
        for row in self._scholar_tree.get_children():
            self._scholar_tree.delete(row)
        self._results.clear()
        self._scholar_results = []
        self._preview_cache.clear()
        self._set_preview("")

        # Google Scholar search runs in parallel with the CourtListener one
        if _SCHOLAR_AVAILABLE:
            # Build the fetcher with the opinion database attached so a blocked
            # Scholar search can fall back to local results.
            fetcher = self._get_scholar()
            self._scholar_status_var.set("Searching…")

            def scholar_run() -> None:
                try:
                    # With the cases Scholar has only the citation of that
                    # static.case.law can open (see _on_scholar_search_results).
                    res = fetcher.search_cases(
                        query, limit=15, courts=selected_courts,
                        citations=True,
                    )
                except Exception as exc:
                    print(f"[scholar] search failed: {exc}")
                    res = []
                self.root.after(
                    0, self._on_scholar_search_results, res,
                    search_generation,
                )

            threading.Thread(target=scholar_run, daemon=True).start()
        else:
            self._scholar_status_var.set("(needs beautifulsoup4)")

        # No CourtListener token: the Scholar search above is all there is to
        # run, so re-enable the controls and stop here.
        if client is None:
            self._search_btn.config(state="normal")
            self._status_var.set(
                "Searching Google Scholar — CourtListener skipped (no token)."
                if _SCHOLAR_AVAILABLE else
                "CourtListener skipped (no token); Google Scholar unavailable."
            )
            return

        def run() -> None:
            try:
                for data, done, exhausted in courtlistener_search_pages(
                    client,
                    query,
                    max_results=max_results,
                    type="o",
                    court=court,
                    date_filed_min=date_from,
                    date_filed_max=date_to,
                    highlight=True,
                ):
                    self.root.after(
                        0, self._on_results_page, data, done,
                        search_generation, max_results, exhausted,
                    )
            except CourtListenerError as exc:
                self.root.after(
                    0, self._on_error, str(exc), search_generation,
                )
            except Exception as exc:
                self.root.after(
                    0, self._on_error, f"Unexpected error: {exc}",
                    search_generation,
                )

        self._search_thread = threading.Thread(target=run, daemon=True)
        self._search_thread.start()

    def _on_results_page(
        self, data: dict, done: bool = True,
        generation: Optional[int] = None,
        requested_limit: Optional[int] = None,
        exhausted: Optional[bool] = None,
    ) -> None:
        if generation is not None and generation != self._search_generation:
            return
        if done:
            self._search_btn.config(state="normal")
        results = data.get("results", [])
        count = data.get("count", len(results))
        first_index = len(self._results)
        self._results.extend(results)
        # Normalize citations from the API: strip any HTML tags (<mark>, etc.)
        # immediately so every downstream consumer gets clean plain-text strings.
        for item in results:
            raw = item.get("citation")
            if isinstance(raw, list):
                item["citation"] = [re.sub(r"<[^>]+>", "", c).strip() for c in raw]
            elif raw:
                item["citation"] = re.sub(r"<[^>]+>", "", str(raw)).strip()

        for page_index, item in enumerate(results):
            i = first_index + page_index
            text = courtlistener_result_snippet(item)
            if text:
                self._preview_cache[i] = text

            # Published minor orders are a SCOTUS-only distinction.
            row = self._format_row(item)
            if main_view_scotus_order(item):
                self._orders_tree.insert("", "end", iid=str(i), values=row)
            else:
                self._tree.insert("", "end", iid=str(i), values=row)

        loaded = len(self._results)
        if loaded:
            if done:
                stopped_at_limit = (
                    requested_limit is not None
                    and loaded >= requested_limit
                    and count > loaded
                    and exhausted is False
                )
                if stopped_at_limit:
                    progress = (
                        f"Loaded requested {loaded:,} of {count:,} "
                        "matching results. "
                    )
                else:
                    progress = f"Loaded all {loaded:,} results. "
            else:
                target = (
                    min(count, requested_limit)
                    if requested_limit is not None else count
                )
                progress = f"Loaded {loaded:,} of {target:,} results… "
            self._status_var.set(
                progress
                + "Select a row and click Download PDF (or double-click)."
            )
        elif done:
            self._status_var.set("No results found.")

    def _set_preview(self, text: str) -> None:
        self._preview_text.config(state="normal")
        self._preview_text.delete("1.0", "end")
        self._preview_text.insert("1.0", text)
        self._preview_text.config(state="disabled")

    def _show_preview(self, idx: int) -> None:
        """Populate the preview strip for CourtListener result at *idx*."""
        text = self._preview_cache.get(idx, "")
        self._set_preview(
            text if text else "(No preview available — download PDF for full opinion)"
        )

    def _on_error(
        self, message: str, generation: Optional[int] = None,
    ) -> None:
        if generation is not None and generation != self._search_generation:
            return
        self._search_btn.config(state="normal")
        self._status_var.set(f"Error: {message}")
        messagebox.showerror("API Error", message)

    # ------------------------------------------------------------------
    # Download
    # ------------------------------------------------------------------

    def _download_selected(self) -> None:
        selected = self._get_selected_item()
        if not selected:
            messagebox.showinfo("No Selection", "Please select a case first.")
            return

        idx, item = selected

        safe_name = build_default_filename(item)

        save_path = filedialog.asksaveasfilename(
            defaultextension=".pdf",
            filetypes=[("PDF files", "*.pdf"), ("All files", "*.*")],
            initialfile=f"{safe_name}.pdf",
            title="Save Opinion PDF",
        )
        if not save_path:
            return

        client = self._get_client()
        if client is None:
            return

        self._status_var.set("Resolving PDF URL…")
        self._download_btn.config(state="disabled")
        self._scholar_btn.configure(state="disabled")
        self._search_btn.config(state="disabled")

        def run() -> None:
            try:
                print(f"\n[download] raw item keys: {list(item.keys())}")
                print(f"[download] local_path   = {item.get('local_path') or item.get('localPath')!r}")
                print(f"[download] download_url = {item.get('download_url')!r}")
                print(f"[download] cluster_id   = {item.get('cluster_id') or item.get('id')!r}")

                pdf_url = self.find_scan(client, item)
                print(f"[download] resolved url = {pdf_url!r}")

                if not pdf_url:
                    # Last-ditch: assemble full case text from CourtListener
                    # (cluster metadata + all sub-opinions) and save as .txt.
                    cluster_id = item.get("cluster_id") or item.get("id")
                    if cluster_id:
                        try:
                            self.root.after(
                                0, self._status_var.set,
                                "No PDF found — fetching opinion text from CourtListener…"
                            )
                            print(f"[download] no PDF found; assembling text for cluster {cluster_id}")
                            text = assemble_case_text(client, item)
                            if text.strip():
                                txt_path = os.path.splitext(save_path)[0] + ".txt"
                                with open(txt_path, "w", encoding="utf-8") as f:
                                    f.write(text)
                                self.root.after(0, self._on_text_download_done, txt_path)
                                return
                        except Exception as exc:
                            print(f"[download] text assembly failed: {exc}")
                    self.root.after(
                        0,
                        self._on_error,
                        "No downloadable PDF or text found for this opinion.",
                    )
                    return

                self.root.after(0, self._status_var.set, f"Downloading… {pdf_url}")
                print(f"[download] fetching {pdf_url}")
                fetched = pdf_fetch.fetch_pdf_bytes(pdf_url, client=client, timeout=60)
                if fetched is None:
                    raise RuntimeError("The source returned something that isn't a PDF.")
                data, pdf_url = fetched
                with open(save_path, "wb") as f:
                    f.write(data)

                self.root.after(0, self._on_download_done, save_path)
            except Exception as exc:
                self.root.after(0, self._on_error, f"Download failed: {exc}")
            finally:
                self.root.after(0, self._restore_buttons)

        threading.Thread(target=run, daemon=True).start()

    def find_scan(self, client: Optional[CourtListenerClient],
                  item: dict) -> Optional[str]:
        """The address of the PDF of the case *item* records, or None (see
        scan_finder)."""
        return scan_finder.find_scan(
            client, item, opinions=self._get_opinion_db,
            scholar=self.scholar_fetcher)

    # ------------------------------------------------------------------
    # Google Scholar text fetch
    # ------------------------------------------------------------------

    def _get_scholar(self) -> Optional["GoogleScholarFetcher"]:
        if not _SCHOLAR_AVAILABLE:
            messagebox.showerror(
                "Missing Dependency",
                "Google Scholar fetching requires beautifulsoup4.\n\n"
                "Install it with:\n    pip install beautifulsoup4",
            )
            return None
        db = self._get_opinion_db(wait=False)
        with self._scholar_init_lock:
            if self._scholar is None:
                # Hand the fetcher the same name matcher used to rank
                # CourtListener/Scholar results, so a blocked search ranks local
                # database candidates the same way (see search_cases' fallback).
                self._scholar = GoogleScholarFetcher(
                    db=db,
                    name_scorer=name_match_score,
                    name_min=NAME_MATCH_MIN,
                    routes=self._scholar_routes(),
                )
            elif db is not None and hasattr(self._scholar, "set_opinion_db"):
                self._scholar.set_opinion_db(db)
        return self._scholar

    def _attach_opinion_db_to_scholar(self, db) -> None:
        fetcher = self._scholar
        if fetcher is not None and hasattr(fetcher, "set_opinion_db"):
            try:
                fetcher.set_opinion_db(db)
            except Exception as exc:
                print(f"[db] attaching opinion database to Scholar failed: {exc}")

    def _open_opinion_db_sync(self):
        import opinion_db
        db = opinion_db.OpinionDB()
        print(
            f"[db] opinion database ready "
            f"({db.count()} opinions) "
            f"at {db.jsonl_path}"
        )
        return db

    def _start_opinion_db_load(self) -> None:
        """Start opening the opinion DB on a background thread.

        Google Scholar searches can run without the local DB; this keeps the
        first user lookup from waiting on JSONL/index sync. Once the DB is
        ready, the existing Scholar fetcher is updated in-place.
        """
        def run() -> None:
            db = None
            failed = False
            try:
                db = self._open_opinion_db_sync()
            except Exception as exc:
                print(f"[db] opinion database unavailable: {exc}")
                failed = True
            with self._opinion_db_lock:
                self._opinion_db = db
                self._opinion_db_failed = failed
                self._opinion_db_loading = False
                self._opinion_db_thread = None
            if db is not None:
                self._attach_opinion_db_to_scholar(db)

        t = threading.Thread(target=run, daemon=True)
        with self._opinion_db_lock:
            if (self._opinion_db is not None or self._opinion_db_failed
                    or self._opinion_db_loading):
                return
            self._opinion_db_loading = True
            self._opinion_db_thread = t
        t.start()

    def _get_opinion_db(self, wait: bool = True):
        """The searchable opinion database (lazily opened). Returns the
        ``OpinionDB`` or ``None`` if it can't be opened; the app still runs,
        just without the database (opinions then come straight from Scholar).

        ``wait=False`` is for normal Scholar lookups: kick off a background
        open/sync and return immediately so the search can continue against the
        online sources. Explicit database actions keep the default blocking
        behavior because the user asked for the local database itself.
        """
        with self._opinion_db_lock:
            db = self._opinion_db
            failed = self._opinion_db_failed
            loading = self._opinion_db_loading
            thread = self._opinion_db_thread
        if db is not None or failed:
            return db
        if not wait:
            self._start_opinion_db_load()
            return None
        if loading and thread is not None:
            thread.join()
            with self._opinion_db_lock:
                return self._opinion_db
        with self._opinion_db_lock:
            if self._opinion_db is not None or self._opinion_db_failed:
                return self._opinion_db
            self._opinion_db_loading = True
        db = None
        failed = False
        try:
            db = self._open_opinion_db_sync()
        except Exception as exc:
            print(f"[db] opinion database unavailable: {exc}")
            failed = True
        with self._opinion_db_lock:
            self._opinion_db = db
            self._opinion_db_failed = failed
            self._opinion_db_loading = False
            self._opinion_db_thread = None
        if db is not None:
            self._attach_opinion_db_to_scholar(db)
        return db

    # ------------------------------------------------------------------
    # Software update  (Settings ▸ Check for Updates…)
    # ------------------------------------------------------------------

    def _check_for_updates(self) -> None:
        """Ask GitHub whether the main branch is newer than the installed
        version and, if so, offer to download it and restart."""
        if getattr(sys, "frozen", False):
            # The updater replaces the .py files beside the program; a
            # packaged build has none to replace.
            messagebox.showinfo(
                "Check for Updates",
                "This GetCases is a packaged program. To update it, build "
                "it again from the latest version of the source.")
            return
        self._status_var.set("Checking for updates…")

        def run() -> None:
            try:
                import updater
                res = updater.check(load_config().get("installed_commit"))
            except Exception as exc:
                res = {"ok": False, "error": f"Update check failed: {exc}"}
            self.root.after(0, lambda: self._on_update_check(res))

        threading.Thread(target=run, daemon=True).start()

    def _on_update_check(self, res: dict) -> None:
        if not res.get("ok"):
            self._status_var.set("Update check failed.")
            messagebox.showerror(
                "Check for Updates",
                res.get("error") or "Could not check for updates.")
            return
        if not res.get("update"):
            self._status_var.set("GetCases is up to date.")
            messagebox.showinfo(
                "Check for Updates",
                res.get("reason") or "You're running the latest version.")
            return
        date = (res.get("latest_date") or "")[:10]
        msg = (
            (res.get("reason") or "A newer version is available.")
            + (f"\nLatest change: {date}" if date else "")
            + "\n\nUpdate now? GetCases will download the latest files from "
            "GitHub and restart.\n\nYour saved opinions will be preserved."
        )
        if messagebox.askyesno("Update Available", msg):
            self._perform_update(res.get("latest_sha") or "")

    def _perform_update(self, latest_sha: str) -> None:
        """Back up saved opinions, download and install the latest files,
        record a pending merge, then relaunch.  Runs off the UI thread; every
        file is verified before anything on disk is overwritten."""
        self._status_var.set("Downloading update…")

        def run() -> None:
            import opinion_db
            import updater
            staging = None
            try:
                # 1) Back up the local opinions file *outside* the app dir, so
                #    the file replacement below cannot touch it.
                backup = None
                jsonl = opinion_db.data_dir() / "opinions.jsonl"
                if jsonl.is_file():
                    app_settings.CONFIG_PATH.parent.mkdir(parents=True, exist_ok=True)
                    backup = (app_settings.CONFIG_PATH.parent
                              / f"opinions.pre-update-{int(time.time())}.jsonl")
                    shutil.copy2(jsonl, backup)
                    # Record the pending merge *before* any file is overwritten,
                    # so even a partial failure still restores saved opinions on
                    # the next launch (the merge is a harmless no-op if the file
                    # was never actually replaced).
                    data = load_config()
                    data["pending_opinions_merge"] = str(backup)
                    save_config(data)
                # 2) Download + verify the latest tree, then copy it over the
                #    install (download_and_stage validates before we overwrite).
                staging = Path(tempfile.mkdtemp(prefix="getcases_update_"))
                root = updater.download_and_stage(staging)
                updater.apply_over(root, updater.app_dir())
                # 3) Drop the derived search index so it rebuilds cleanly from
                #    the new opinions.jsonl on next launch.
                for name in ("opinions.index.db", "opinions.index.db-wal",
                             "opinions.index.db-shm"):
                    try:
                        (opinion_db.data_dir() / name).unlink()
                    except OSError:
                        pass
                # 4) Record the new version now that the install is in place.
                data = load_config()
                data["installed_commit"] = latest_sha
                save_config(data)
                self.root.after(0, self._finish_update_relaunch)
            except Exception as exc:
                self.root.after(0, lambda e=exc: self._update_failed(e))
            finally:
                if staging is not None:
                    shutil.rmtree(staging, ignore_errors=True)

        threading.Thread(target=run, daemon=True).start()

    def _finish_update_relaunch(self) -> None:
        self._status_var.set("Update installed — restarting…")
        import updater
        try:
            updater.relaunch()
        finally:
            try:
                self.root.destroy()
            except Exception:
                pass

    def _update_failed(self, exc: Exception) -> None:
        self._status_var.set("Update failed.")
        messagebox.showerror(
            "Update Failed",
            f"The update could not be completed:\n\n{exc}\n\n"
            "Your saved opinions were not changed.")

    def _apply_pending_update_merge(self) -> None:
        """After an update+restart, merge the pre-update opinions backup into
        the freshly downloaded opinions.jsonl so locally saved cases survive,
        then delete the backup.  Non-fatal — retried next launch on failure."""
        data = load_config()
        backup = data.get("pending_opinions_merge")
        if not backup:
            return
        backup_path = Path(backup)
        try:
            if backup_path.is_file():
                db = self._get_opinion_db()
                if db is None:
                    return  # DB unavailable now; keep flag and retry next launch
                stats = db.merge_from(backup_path)
                print(f"[update] restored saved opinions: {stats}")
                self._status_var.set(
                    f"Update complete — {stats.get('added', 0)} saved "
                    "opinion(s) preserved.")
                try:
                    backup_path.unlink()
                except OSError:
                    pass
            # Clear the flag (merged, or the backup is already gone).
            data = load_config()
            data.pop("pending_opinions_merge", None)
            save_config(data)
        except Exception as exc:
            print(f"[update] post-update merge failed "
                  f"(will retry next launch): {exc}")

    def _on_scholar_search_results(
        self, results: list, generation: Optional[int] = None,
    ) -> None:
        if generation is not None and generation != self._search_generation:
            return
        # A case Scholar has only the citation of is listed where Scholar
        # put it when static.case.law is likely to have it, and opens from
        # there (see scholar_citation_case_law_cite); any other such row is
        # left out.
        results = [r for r in results if getattr(r, "url", "")
                   or scholar_citation_case_law_cite(r)]
        self._scholar_results = results
        self._scholar_case_law_names = {}
        for row in self._scholar_tree.get_children():
            self._scholar_tree.delete(row)
        for i, r in enumerate(results):
            source = r.source
            case_law_cite = ("" if getattr(r, "url", "")
                             else scholar_citation_case_law_cite(r))
            if case_law_cite:
                source = (f"{source} · static.case.law "
                          f"(Google Scholar has the citation only)")
                self._rename_case_law_row(i, case_law_cite, r.title, source,
                                          generation)
            self._scholar_tree.insert("", "end", iid=str(i),
                                      values=(r.title, source))
        self._scholar_status_var.set(
            f"{len(results)} results" if results else "no results (blocked?)"
        )

    def _rename_case_law_row(self, idx: int, cite: str, title: str,
                             source: str, generation) -> None:
        """Name row *idx* of the Scholar column — a case Scholar listed by
        its citation alone — from static.case.law's record of it, read on a
        worker."""
        def run() -> None:
            try:
                name = case_law_row_details(cite, title).get("name") or ""
            except Exception as exc:
                print(f"[scholar] static.case.law record of {cite!r}: {exc}")
                name = ""

            def apply() -> None:
                if generation is not None and (
                        generation != self._search_generation):
                    return
                self._scholar_case_law_names[idx] = name
                try:
                    self._scholar_tree.item(str(idx), values=(name, source))
                except tk.TclError:
                    pass

            if name:
                self._post_root(apply)

        threading.Thread(target=run, daemon=True).start()

    def _open_selected_scholar_result(self) -> None:
        r = self._selected_scholar_result()
        if r is None:
            return
        case_law_cite = scholar_citation_case_law_cite(r)
        if case_law_cite:
            idx = self._scholar_results.index(r)
            name = self._scholar_case_law_names.get(idx)
            self._case_law_citation_opener(
                case_law_cite, {"name": name or r.title},
                scholar_source_year(r.source))()
            return
        self._open_scholar_url(r.url, scholar_result_cite(r), r.title)

    def _open_scholar_url(self, url: str, cite: str = "",
                          name: str = "") -> None:
        """Open a Scholar case page (from the Scholar results column).  If the
        opinion page won't load, fall back to CourtListener via ``cite`` and
        retry Scholar in the background."""
        fetcher = self._get_scholar()
        if fetcher is None:
            return
        self._status_var.set("Fetching opinion from Google Scholar…")

        def run() -> None:
            absent = False
            try:
                result = fetcher.fetch_by_url(url)
                absent = not result and fetcher.last_fetch_absent()
            except Exception as exc:
                print(f"[scholar] open {url!r} failed: {exc}")
                result = None
            if result:
                self.root.after(
                    0, self._on_scholar_result, result, None, None,
                    "opened from Scholar search",
                )
            else:
                self.root.after(
                    0, self._scholar_case_fallback, url, cite, "", True, name,
                    absent,
                )

        threading.Thread(target=run, daemon=True).start()

    def _scholar_result_opener(self, result, cite: str):
        """What clicking a Google Scholar search hit does: fetch its opinion
        page on a worker and show the text, or fall back to CourtListener when
        Google will not serve the page."""
        def open_it() -> None:
            # The scan and the result's own page, raced (see CaseOpenRace).
            if self.reporter_open_case(self.root, cite=cite,
                                       name=getattr(result, "title", ""),
                                       fallback=as_text,
                                       scholar_url=getattr(result, "url", "")):
                return
            as_text()

        def as_text() -> None:
            fetcher = self._get_scholar()
            if fetcher is None:
                return

            def run() -> None:
                absent = False
                try:
                    fetched = fetcher.fetch_by_url(result.url)
                    absent = not fetched and fetcher.last_fetch_absent()
                except Exception as exc:
                    print(f"[scholar] open {result.url!r} failed: {exc}")
                    fetched = None
                if fetched:
                    url, html = fetched

                    def show(u=url, h=html) -> None:
                        try:
                            _ScholarTextWindow(self.root, self, u, h, item=None)
                        except tk.TclError:
                            pass

                    self._post_root(show)
                else:
                    # Opinion page didn't load — show CourtListener and retry
                    # Scholar in the background.
                    self._post_root(self._scholar_case_fallback, result.url,
                                    cite, "", True, result.title, absent)

            threading.Thread(target=run, daemon=True).start()

        return open_it

    def _case_law_citation_opener(self, cite: str, facts: dict,
                                  year: str = ""):
        """What clicking a case Google Scholar listed by its citation alone
        does (see scholar_citation_case_law_cite): open it from
        static.case.law — its scan, its text behind T — raced like any
        result (see CaseOpenRace), but without asking Scholar, which has
        just said it has no copy.  *facts* holds the case's name as it
        stands when clicked."""
        def open_it() -> None:
            name = str(facts.get("name") or "")
            if not self.reporter_open_case(self.root, cite=cite, name=name,
                                           year=year, scholar=False):
                self._status_var.set(f"Could not open {name or cite}.")
        return open_it

    def _scholar_case_fallback(
        self, url: str, cite: str, pin: str = "", prefetch_pdf: bool = True,
        name: str = "", absent: bool = False,
    ) -> None:
        """A Google Scholar opinion page failed to load (Google is flaky).  Show
        the next-best view located by the case's reporter citation —
        static.case.law's own report, else CourtListener's text — and retry the
        Scholar opinion in the background; the "Scholar" button lights
        up if it comes through.  With no citation to locate the case by, just
        retry Scholar and open it if it returns.

        ``absent`` says the page answered that Scholar has no opinion there
        (see ``GoogleScholarFetcher.last_fetch_absent``): the same page is not
        asked for again, and only the case's parallel citations are tried."""
        client = self._get_client() if self._token_var.get().strip() else None
        fetcher = self._get_scholar()
        cite = (cite or "").strip()
        attempts = 0 if absent else 3

        def retry() -> None:
            answered = False
            for _ in range(attempts):
                time.sleep(4.0)
                try:
                    result = fetcher.fetch_by_url(url)
                except Exception:
                    result = None
                if result:
                    r_url, html = result
                    self._post_root(
                        lambda u=r_url, h=html: _ScholarTextWindow(
                            self.root, self, u, h, item=None,
                        )
                    )
                    return
                if fetcher.last_fetch_absent():
                    answered = True
                    break
            self._post_root(
                self._status_var.set,
                "Google Scholar has no copy of this case." if answered
                else "Google Scholar still unavailable for this case.",
            )

        if cite and client is not None:
            self._status_var.set(
                f"Google Scholar has no copy of {cite} — looking elsewhere…"
                if absent else f"Google Scholar busy — looking for {cite}…"
            )

            def run() -> None:
                try:
                    cap = source_texts.case_law_text_source([cite], name)
                    if cap is not None:
                        def open_case_law(source=cap) -> None:
                            try:
                                w = self._open_case_law_window(
                                    dict(source.item), source, prefetch_pdf)
                                w.retry_scholar(cite, url, attempts=attempts)
                            except tk.TclError:
                                pass

                        self._post_root(open_case_law)
                        return
                    target = cl_item_for_citation(client, cite)
                    if not target:
                        pdf = case_law_files.case_law_pdf_for_cite(cite)
                        if pdf:
                            self._post_case_law_pdf(
                                pdf, cite, pin, expected_name=name)
                            return
                        self._post_root(
                            lambda: self._status_var.set(
                                f"No CourtListener match for {cite}."
                            )
                        )
                        return
                    parts, blocks, plain, cluster = case_text.assemble_case_parts(
                        client, target,
                    )

                    def open_cl() -> None:
                        try:
                            w = _ScholarTextWindow(
                                self.root, self, "", "", item=target,
                                cl_text=plain, cl_parts=parts, cl_blocks=blocks,
                                prefetch_pdf=prefetch_pdf,
                            )
                            w.retry_scholar(cite, url, attempts=attempts)
                        except tk.TclError:
                            pass

                    self._post_root(open_cl)
                except Exception as exc:
                    pdf = case_law_files.case_law_pdf_for_cite(cite)
                    if pdf:
                        self._post_case_law_pdf(
                            pdf, cite, pin, expected_name=name)
                        return
                    self._post_root(
                        lambda e=exc: self._status_var.set(f"CourtListener: {e}")
                    )

            threading.Thread(target=run, daemon=True).start()
            return

        if cite:
            self._status_var.set(f"Checking case.law for {cite}…")

            def try_pdf() -> None:
                pdf = case_law_files.case_law_pdf_for_cite(cite)
                if pdf:
                    self._post_case_law_pdf(
                        pdf, cite, pin, expected_name=name)
                    return
                self._post_root(
                    self._status_var.set,
                    "Could not load this case from Google Scholar."
                    if fetcher is None
                    else "Google Scholar has no copy of this case."
                    if absent else "Google Scholar busy — retrying…",
                )
                if fetcher is not None and not absent:
                    threading.Thread(target=retry, daemon=True).start()

            threading.Thread(target=try_pdf, daemon=True).start()
            return

        if fetcher is None:
            self._status_var.set("Could not load this case from Google Scholar.")
            return
        if absent:
            self._status_var.set("Google Scholar has no copy of this case.")
            return

        # No citation to locate the case on CourtListener — retry Scholar alone.
        self._status_var.set("Google Scholar busy — retrying…")
        threading.Thread(target=retry, daemon=True).start()

    def _fetch_scholar_text(self) -> None:
        new_scholar_request(getattr(self, "_scholar", None))
        # A row in the Scholar results column: open it directly, unverified.
        if self._selected_scholar_result() is not None:
            self._open_selected_scholar_result()
            return

        selected = self._get_selected_item()
        if not selected:
            messagebox.showinfo("No Selection", "Please select a case first.")
            return

        fetcher = self._get_scholar()
        if fetcher is None:
            return
        client = self._get_client()
        _, item = selected

        self._download_btn.config(state="disabled")
        self._scholar_btn.configure(state="disabled")
        self._search_btn.config(state="disabled")
        self._status_var.set("Searching Google Scholar…")

        def status_cb(msg: str) -> None:
            self.root.after(0, self._status_var.set, msg)

        def run() -> None:
            # Federal Appendix cases are scans Google Scholar almost never
            # carries — open straight on the official PDF rather than falling
            # back to the CourtListener text.
            if item_is_fed_appx(item):
                self.root.after(0, self._open_fed_appx_pdf, item)
                return
            self._scholar_first_worker(
                item, fetcher, client,
                status=status_cb, done=self._restore_buttons,
            )

        def ordinary() -> None:
            threading.Thread(target=run, daemon=True).start()

        # The reporter interface opens the report: try the scan first, and
        # fall back to the ordinary Scholar-then-CourtListener path.
        if not self.reporter_open_case(self.root, item, fallback=ordinary):
            ordinary()

    def open_search_result(self, item: dict, status=None) -> None:
        """Open a CourtListener search result the way the main window opens
        one from its list (see _fetch_scholar_text) — for a list kept
        elsewhere, a case's citing cases — leaving the main window's own
        buttons and status line alone.  *status* hears how it goes, on the
        Tk thread."""
        report = status or self._safe_root_status
        fetcher = self._get_scholar()
        if fetcher is None:
            return
        client = self._get_client()

        def run() -> None:
            if item_is_fed_appx(item):
                self._post_root(self._open_fed_appx_pdf, item)
                return
            self._scholar_first_worker(
                item, fetcher, client,
                status=lambda msg: self._post_root(report, msg))

        def ordinary() -> None:
            threading.Thread(target=run, daemon=True).start()

        if not self.reporter_open_case(self.root, item, fallback=ordinary):
            ordinary()

    def _open_fed_appx_pdf(self, item: dict) -> None:
        """Open a Federal Appendix case straight on its official PDF.  These
        are scans Google Scholar lacks, so build the static.case.law URL from
        the F. App'x citation and show it directly; if that can't be built,
        fall back to resolving the PDF from the case record."""
        self._restore_buttons()
        cite = fed_appx_cite(item)
        url = static_case_law_url(cite) if cite else None
        if url:
            name = re.sub(
                r"<[^>]+>", "",
                item.get("caseName") or item.get("case_name") or "",
            ).strip()
            title = f"{name} — {cite}" if name else cite
            self._status_var.set(f"Opening {cite} (case.law)…")
            open_case_law_pdf(
                self.root, url, title, self._status_var.set, app=self,
                expected_name=name,
            )
            return
        self._status_var.set("Federal Appendix case — opening the PDF…")
        _ScholarTextWindow(self.root, self, "", "", item=item)

    # ------------------------------------------------------------------
    # Scholar-first open: prefer Google Scholar, but only show it when its
    # first case verifies against the CourtListener text.
    # ------------------------------------------------------------------

    def _scholar_first_worker(
        self, item: dict, fetcher, client,
        prefetch_pdf: bool = True, status=None, done=None,
    ) -> None:
        """Worker-thread body for opening a CourtListener-identified case.

        Tries Google Scholar's first case (by primary citation):
          • Scholar errors           → give up, show the next-best text.
          • first case matches CL    → show the Scholar text and we're done.
          • first case doesn't match → show the next-best text now, but keep
            hunting for a matching Scholar case in the background; if one
            turns up the "Scholar" button lights up so the reader
            can switch over.

        The next-best text is static.case.law's, where the Caselaw Access
        Project has the case: it is the printed report itself — the reporter's
        own pages, its head matter, its separate writings — where
        CourtListener's is a transcription that need not be paginated to any
        reporter at all.  CourtListener answers for everything CAP does not
        hold, which is every decision since its scans stop.

        (Federal Appendix cases are handled by callers before this runs.)
        """
        def finish() -> None:
            if done is not None:
                self._post_root(done)

        cluster_id = item.get("cluster_id") or item.get("id")
        vkey = f"verified:cluster:{cluster_id}" if cluster_id else ""

        # A previously verified Scholar copy — open it straight away.
        if fetcher is not None and vkey:
            cached = fetcher.get_cached(vkey)
            if cached:
                url, html = cached
                self._post_root(
                    self._open_scholar_window, url, html, item, None,
                    "verified match (cached)", prefetch_pdf,
                )
                finish()
                return

        # Step 1 — Google Scholar's first case, by the primary citation.
        quick_result = None
        quick_error = False
        if fetcher is not None:
            primary = pick_citation(item.get("citation", []))
            if primary:
                if status:
                    status("Searching Google Scholar…")
                # The cluster's own name and year pick it out from any other
                # case beginning on the same page.
                case_name, year = case_name_and_year(item)
                try:
                    quick_result = fetcher.fetch_by_citation(
                        primary, case_name=case_name, year=year)
                except Exception as exc:
                    print(f"[scholar] first-case fetch error for {primary!r}: {exc}")
                    quick_error = True

        # An error from Google Scholar — give up right away and show whatever
        # else has this case.
        if quick_error:
            self._assemble_and_open_cl(
                item, client, prefetch_pdf, finish, search=False,
                note="Google Scholar error",
            )
            return

        # Step 2 — assemble the CourtListener case (to verify against, and to
        # show if Scholar doesn't pan out).
        cl_parts: list = []
        cl_blocks: list = []
        cl_text: Optional[str] = None
        if client is not None and cluster_id:
            if status:
                status("Loading CourtListener text…")
            try:
                cl_parts, cl_blocks, cl_plain, _ = case_text.assemble_case_parts(
                    client, item,
                )
                cl_text = cl_plain or None
            except Exception as exc:
                print(f"[scholar] CourtListener assembly failed: {exc}")

        # Step 3 — decide based on Scholar's first case vs. the CL text.
        if quick_result is not None:
            url, html = quick_result
            if cl_text is None:
                # Nothing to verify against — accept the first Scholar result.
                self._post_root(
                    self._open_scholar_window, url, html, item, None,
                    "unverified (no CourtListener text)", prefetch_pdf,
                )
                finish()
                return
            sim = text_similarity(
                blocks_to_text(parse_opinion_blocks(html)), cl_text,
            )
            print(f"[scholar] first-case similarity {sim:.2f}")
            if sim >= SCHOLAR_MATCH_THRESHOLD:
                # Matches — show it and we're done.
                if vkey and fetcher is not None:
                    fetcher.put_cached(vkey, url, html)
                self._post_root(
                    self._open_scholar_window, url, html, item, cl_text,
                    "verified against CourtListener", prefetch_pdf,
                )
                finish()
                return
            # Doesn't match — fall through to the CourtListener text below.

        # Scholar's first case either didn't match or wasn't there: open the
        # best other text now and keep looking for a Scholar match.
        search = fetcher is not None
        cap = source_texts.case_law_text_source(*item_case_law_key(item))
        if cap is not None:
            self._post_root(
                self._open_case_law_window, item, cap, prefetch_pdf, search,
            )
            finish()
            return
        if cl_parts or cl_text:
            self._post_root(
                self._open_cl_window, item, cl_parts, cl_blocks, cl_text,
                "", prefetch_pdf, search,
            )
            finish()
            return

        # No CourtListener text at all — last resort: a full Scholar search.
        if fetcher is not None:
            try:
                result, cl_text2, note = find_scholar_for_item(
                    client, fetcher, item, status or (lambda _m: None),
                )
            except Exception as exc:
                print(f"[scholar] full search failed: {exc}")
                result, cl_text2, note = None, None, ""
            if result:
                s_url, s_html = result
                self._post_root(
                    self._open_scholar_window, s_url, s_html, item,
                    cl_text2, note, prefetch_pdf,
                )
                finish()
                return
        self._post_root(self._scholar_open_failed, item, "")
        finish()

    def _assemble_and_open_cl(
        self, item: dict, client, prefetch_pdf, finish,
        search: bool = False, note: str = "",
    ) -> None:
        """Worker thread: open the case from the best text Google Scholar is
        not — static.case.law's printed report, else CourtListener's own text
        (showing a failure dialog when there's nothing to display)."""
        cap = source_texts.case_law_text_source(*item_case_law_key(item))
        if cap is not None:
            self._post_root(
                self._open_case_law_window, item, cap, prefetch_pdf, search,
            )
            finish()
            return
        parts: list = []
        blocks: list = []
        plain = ""
        if client is not None:
            try:
                parts, blocks, plain, _ = case_text.assemble_case_parts(client, item)
            except Exception as exc:
                print(f"[scholar] CourtListener assembly failed: {exc}")
        if parts or plain:
            self._post_root(
                self._open_cl_window, item, parts, blocks, plain,
                note, prefetch_pdf, search,
            )
        else:
            self._post_root(self._scholar_open_failed, item, note)
        finish()

    def _open_scholar_window(
        self, url: str, html: str, item: Optional[dict],
        cl_text: Optional[str], note: str, prefetch_pdf: bool = True,
    ) -> None:
        self._status_var.set(
            f"Scholar text loaded — {note}" if note
            else f"Scholar text loaded from {url}"
        )
        _ScholarTextWindow(
            self.root, self, url, html, item=item, cl_text=cl_text,
            note=note, prefetch_pdf=prefetch_pdf,
        )

    def _open_case_law_window(
        self, item: Optional[dict], source: "CasePdfTextSource",
        prefetch_pdf: bool = True, search: bool = False,
    ) -> "_ScholarTextWindow":
        """Open a case on static.case.law's text — the same window a
        CourtListener-primary case opens in, named for where its text came
        from.  The search result's own metadata still identifies the case (it
        carries the cluster the PDF button and the background Scholar hunt
        both need); CAP fills in only what that result left blank.

        The reporter this text was taken from leads the citation list, so the
        scan the PDF button goes looking for is the scan of these very pages
        rather than a parallel reporter's printing of the same case."""
        self._status_var.set(
            "Loaded static.case.law text — searching Google Scholar…"
            if search else "Loaded static.case.law text."
        )
        merged = dict(item or {})
        for key, value in (source.item or {}).items():
            if value and not merged.get(key):
                merged[key] = value
        merged["citation"] = cites_led_by(
            merged.get("citation") or [], case_law_reporter_cite(
                case_law_pdf_for_json_url(source.source_url)))
        win = _ScholarTextWindow(
            self.root, self, "", "", item=merged, cl_text=source.text,
            cl_parts=list(source.parts), cl_blocks=list(source.blocks),
            prefetch_pdf=prefetch_pdf,
            primary_source_label=source.source_label,
            primary_source_url=source.source_url,
            primary_source_kind=source.kind,
        )
        if search:
            win.search_scholar()
        return win

    def _open_cl_window(
        self, item: Optional[dict], parts, blocks, plain,
        note: str = "", prefetch_pdf: bool = True, search: bool = False,
    ) -> "_ScholarTextWindow":
        self._status_var.set(
            "Loaded CourtListener text — searching Google Scholar…"
            if search else "Loaded CourtListener text."
        )
        win = _ScholarTextWindow(
            self.root, self, "", "", item=item, cl_text=plain, note=note,
            cl_parts=parts or [], cl_blocks=blocks or [],
            prefetch_pdf=prefetch_pdf,
        )
        if search:
            win.search_scholar()
        return win

    def _scholar_open_failed(self, item: Optional[dict], note: str) -> None:
        self._status_var.set("Could not load this case.")
        messagebox.showwarning(
            "Case Unavailable",
            "Could not load this case from Google Scholar or CourtListener."
            + (f"\n\n({note})" if note else ""),
        )

    def _on_scholar_result(
        self,
        result: Optional[tuple[str, str]],
        item: Optional[dict] = None,
        cl_text: Optional[str] = None,
        note: str = "",
    ) -> None:
        self._restore_buttons()
        if result is None:
            target_item = dict(item) if item else {}
            has_cluster = bool(
                target_item.get("cluster_id") or target_item.get("id")
            )
            if not has_cluster:
                self._status_var.set("Google Scholar text unavailable.")
                messagebox.showwarning(
                    "Scholar Text Unavailable",
                    "Could not find a Google Scholar opinion matching this case."
                    + (f"\n\n({note})" if note else ""),
                )
                return
            self._status_var.set(
                "Scholar unavailable — loading CourtListener text…"
            )
            self._scholar_btn.configure(state="disabled")
            client = self._get_client()
            if client is None:
                self._status_var.set("Google Scholar text unavailable.")
                return

            def run() -> None:
                try:
                    parts, blocks, plain, cluster = case_text.assemble_case_parts(
                        client, target_item,
                    )
                except Exception as exc:
                    import traceback
                    traceback.print_exc()
                    parts, blocks, plain, cluster = [], [], "", {}
                self.root.after(
                    0, self._on_cl_fallback_ready,
                    parts, blocks, plain, target_item, cl_text, note,
                )

            threading.Thread(target=run, daemon=True).start()
            return

        url, html = result
        self._status_var.set(
            f"Scholar text loaded — {note}" if note else f"Scholar text loaded from {url}"
        )
        _ScholarTextWindow(
            self.root, self, url, html, item=item, cl_text=cl_text, note=note
        )

    def _on_cl_fallback_ready(
        self, parts, blocks, plain, item, cl_text, note,
    ) -> None:
        self._restore_buttons()
        if not parts and not blocks:
            self._status_var.set("Google Scholar text unavailable.")
            messagebox.showwarning(
                "Scholar Text Unavailable",
                "Could not find a Google Scholar opinion matching this case,\n"
                "and CourtListener text could not be loaded either.\n\n"
                + (f"({note})" if note else ""),
            )
            return
        self._status_var.set("Loaded CourtListener text (Scholar unavailable).")
        _ScholarTextWindow(
            self.root, self, "", "",
            item=item, cl_text=cl_text or plain, note=note,
            cl_parts=parts, cl_blocks=blocks,
        )

    def _restore_buttons(self) -> None:
        self._download_btn.config(state="normal")
        self._scholar_btn.configure(state="normal")
        self._search_btn.config(state="normal")

    def _on_download_done(self, path: str) -> None:
        self._status_var.set(f"Saved: {path}")
        if messagebox.askyesno(
            "Download Complete", f"PDF saved to:\n{path}\n\nOpen it now?"
        ):
            open_links.open_file(path)

    def _on_text_download_done(self, path: str) -> None:
        self._status_var.set(f"Saved: {path}")
        if messagebox.askyesno(
            "Text Saved",
            f"No PDF was available.\nOpinion text saved to:\n{path}\n\nOpen it now?",
        ):
            open_links.open_file(path)




# A line that is *only* a reporter citation (optionally with a year), e.g.
# "512 U.S. 477 (1994)" — the running reference at the top of an opinion.
_CITE_ONLY_LINE_RE = re.compile(
    r"^\d{1,4}\s+[A-Z][A-Za-z0-9.'’ ]{0,30}?\s+\d{1,5}(?:\s*\(\d{4}\))?$"
)


# The volume downloads and the legislative-history fetches say what they are
# doing through hooks of their own (they know nothing of the GUI); these read
# the calling thread's watch, so a download reports to the load it is part
# of, and to nothing when no load is being watched.
us_reports_pdf.on_step = leghist_fetch.on_step = load_step
scholar_browser.on_step = load_step
us_reports_pdf.on_bytes = leghist_fetch.on_bytes = load_bytes
leghist_fetch.stopped = load_given_up
# The English Reports scans' built-in browser says so too when its window
# comes forward for CloudFlare's check, and closes it when the reader stops
# waiting (see eng_rep_pdf.fetch_builtin).
eng_rep_pdf.on_step = load_step
eng_rep_pdf.stopped = load_given_up


class _ReaderText(tk.Text):
    """The opinion's Text, which can be asked where a run of indices sit on
    screen in one call.

    The page gutter asks it of every star page on each scroll.  One
    ``dlineinfo`` an index was a trip into Tcl each — sixty-odd a scroll for
    a long opinion — and every trip hands the GIL back and waits to have it
    again.  While a worker is reading the opinion's citations that wait is
    the worker's whole switch interval, so a scroll stalled for a third of
    a second or more.  Asked of Tcl all at once, it is one wait at most."""

    _DLINEINFOS = "::getcases::dlineinfos"

    # Tk on macOS measures the text a run at a time — a run ends at every
    # tag change and every mark, Tk's own among them — and before it says
    # how much of a run fits it trims any whitespace the run ends in but the
    # ASCII space: a non-breaking space with it (TkpMeasureCharsInContext,
    # tkMacOSXFont.c, in Tk 8.6 and 9 alike).  A run that ends in the space
    # binding a "§" to its number then seems not to fit: its line ends
    # before the "§", and the next line ends after it, the "§" alone on a
    # line of its own.  The run can end there at any moment — Tk keeps its
    # "current" mark on the character under the pointer and its insertion
    # mark where the reader clicked, and lays the text out afresh whenever
    # the cursor changes over a link — so the space must not be in the
    # widget at all.  On a Mac it goes in as an ordinary space, one for one
    # (every offset into the opinion still holds), and what is read back
    # out has its signs bound to their numbers again: copied or exported,
    # "§ 1983" holds together as before.  Only the line may now break after
    # a "§", as in any other text.
    _PLAIN_SPACES = sys.platform == "darwin"

    def __init__(self, master=None, **kw) -> None:
        super().__init__(master, **kw)
        # Defined afresh for each widget: it is cheap, and a proc kept per
        # interpreter would need keeping track of.
        self.tk.eval(
            "namespace eval ::getcases {}\n"
            f"proc {self._DLINEINFOS} {{w indices}} {{\n"
            "    set out {}\n"
            "    foreach i $indices {\n"
            "        if {[catch {$w dlineinfo $i} info]} {set info {}}\n"
            "        lappend out $info\n"
            "    }\n"
            "    return $out\n"
            "}")

    def insert(self, index, chars, *args):
        # ``args`` alternates tags and further text: (tags, chars, tags, …).
        if self._PLAIN_SPACES:
            chars = chars.replace(" ", " ")
            args = tuple(a.replace(" ", " ")
                         if i % 2 and isinstance(a, str) else a
                         for i, a in enumerate(args))
        return super().insert(index, chars, *args)

    def get(self, index1, index2=None):
        text = super().get(index1, index2)
        if self._PLAIN_SPACES:
            from google_scholar import bind_signs_to_numbers
            text = bind_signs_to_numbers(text)
        return text

    def dump(self, index1, index2=None, command=None, **kw):
        """Tk's dump, its text read back as :meth:`get` reads it — the signs
        bound across a tag change too: "§ " can end one run and its number
        start the next."""
        items = super().dump(index1, index2, command, **kw)
        if not self._PLAIN_SPACES or command is not None or not items:
            return items
        from google_scholar import bind_signs_to_numbers
        texts = [i for i, item in enumerate(items) if item[0] == "text"]
        full = "".join(items[i][1] for i in texts)
        bound = bind_signs_to_numbers(full)
        if bound == full:
            return items
        out = list(items)
        pos = 0
        for i in texts:
            key, value, index = items[i]
            out[i] = (key, bound[pos:pos + len(value)], index)
            pos += len(value)
        return out

    def dlineinfos(self, indices) -> list:
        """``dlineinfo`` of each of *indices*: its (x, y, width, height,
        baseline), or None where it is off screen."""
        indices = tuple(indices)
        if not indices:
            return []
        raw = self.tk.call(self._DLINEINFOS, self._w, indices)
        out: list = []
        for info in self.tk.splitlist(raw):
            values = self.tk.splitlist(info)
            out.append(tuple(self.tk.getint(v) for v in values)
                       if values else None)
        return out


class _ScholarTextWindow:
    """
    Rich viewer for a Google Scholar opinion.

    Renders the opinion with its original formatting (paragraphs, centering,
    italics, footnote markers), highlights the reporter star-pagination
    markers, makes case citations clickable (fetching the cited case from
    Scholar in a new window), and offers:
      • Copy + Cite — copies selection (or all) with formatting and appends
        a Bluebook citation pin-cited from the star pagination,
      • Export ▾ — RTF (two-column), PDF typeset with LaTeX (two columns,
        footnotes at the foot of each, reporter page range in the running head),
        or that same document as editable .tex source, each named after the
        Bluebook caption,
      • PDF — the official opinion PDF, shown in-app (Download PDF there),
      • a toggle to the CourtListener version of the text.
    """

    _PAGENUM_COLOR = "#8e44ad"   # muted purple — visible but not loud
    # The page: white, as the scans are, and type a shade off black, which
    # is easier on the eye over a long opinion than black on white.
    _READ_BG = "#ffffff"
    _READ_FG = "#1f2328"
    _READ_SELECT_BG = "#cfe0f9"          # a selection that leaves the type be
    _READ_SELECT_BG_IDLE = "#e3ebf7"     # …while the window is not in front
    #: The longest line the opinion is set to, in average characters of its
    #: body face — about the measure of the printed reporter, and well within
    #: what reads comfortably at length.  A wider window centres the column.
    _MEASURE_CHARS = 80
    #: The distance from one line to the next, in ems of the body face: type
    #: set solid reads cramped at this measure.  Faces differ in how much
    #: of it they carry already — Century Schoolbook little, Palatino more
    #: — so only the difference is added (see _apply_leading).
    _LINE_HEIGHT = 1.5
    _LINK_COLOR = "#1a56b0"
    # Top-of-window label & RTF headings.
    _DISSENT_COLOR = PDF_PART_COLORS["dissent"]
    _CONCUR_COLOR = PDF_PART_COLORS["concurrence"]
    _DISSENT_BG = "#fbeeee"      # very light red — full-view box behind a dissent
    _CONCUR_BG = "#eef7f0"       # very light green — box behind a concurrence
    _SEPARATE_COLOR = PDF_PART_COLORS["separate"]
    _SEPARATE_BG = "#f1f3f5"     # neutral gray: neither assent nor disagreement
    # In the full-opinion view the region behind a concurrence/dissent gets a
    # light background tint; the body text itself stays black and the active
    # part is named, in color, at the top of the window.
    _MAJORITY_COLOR = PDF_PART_COLORS["majority"]  # the main opinion
    _PART_BOX_TAGS = {
        "dissent": "box-dissent", "concurrence": "box-concurrence",
        "separate": "box-separate",
    }
    _PART_LABEL_COLORS = {
        "dissent": _DISSENT_COLOR, "concurrence": _CONCUR_COLOR,
        "separate": _SEPARATE_COLOR,
    }
    def __init__(
        self,
        parent: tk.Misc,
        app: "CourtListenerGUI",
        url: str,
        opinion_html: str,
        item: Optional[dict] = None,
        cl_text: Optional[str] = None,
        note: str = "",
        cl_parts: Optional[list] = None,
        cl_blocks: Optional[list] = None,
        prefetch_pdf: bool = True,
        primary_source_label: str = "CourtListener",
        primary_source_url: str = "",
        primary_source_kind: str = "courtlistener",
        history_pdf_url: str = "",
        initial_pdf: "Optional[tuple[bytes, str]]" = None,
        initial_text_target=None,
        initial_pdf_analysis: "Optional[dict]" = None,
        chromeless: bool = False,
        scan_pending: bool = False,
    ) -> None:
        # Background reading of PDFs waits while this goes up (ui_first).
        ui_first(load_watch.UI_FIRST_MAX_S)
        # ``scan_pending``: the case's opening is still looking for its scan
        # (see CaseOpenRace) and hands it over when it comes — receive_race_
        # scan, or race_scan_missing — so this window does not look as well.
        # ``chromeless``: this reader is built inside another window's body —
        # the floating PDF viewer's — whose own strip carries the controls, so
        # the button bar is left unpacked and the opinion runs to the window's
        # edge, its separate writings marked on a rail beside the scrollbar
        # rather than in a labelled strip of their own.
        self._chromeless = bool(chromeless)
        # Settled once the host is known, below: a reader built into another
        # window's body is chromeless whether or not the caller said so.
        self._standalone_embed = False
        self._app = app
        self._item = item or {}
        if cl_parts is not None and not opinion_html:
            # Opened on another source's text: Scholar failed, or was slow.
            first = OpinionCopy(
                OTHER, label=primary_source_label.strip() or "CourtListener",
                url=primary_source_url.strip(), kind=primary_source_kind,
                parts=cl_parts, blocks=cl_blocks or [], plain=cl_text or "",
                scan_url=history_pdf_url.strip(), note=note)
        else:
            first = scholar_copy(url, opinion_html, note)
        self.copies = OpinionCopies(first)
        if first.is_scholar and cl_text is not None:
            self.copies.add(OpinionCopy(OTHER, "CourtListener",
                                        kind="courtlistener", plain=cl_text))
        self._finding = CopyFinder(app, self._item, self._post)
        self._current_part: Optional[int] = None  # None = full opinion
        self._prefetch_ok = prefetch_pdf
        self._fonts: dict[str, tkfont.Font] = {}
        self.citation = OpinionCitation(first.blocks, self._item,
                                        url)
        self._writers = OpinionWriters(
            lambda: self.copies.shown.parts, self.citation.is_scotus,
            lambda: self.citation.facts.get("court_id", ""))
        # Whatever the text's source: CourtListener's and static.case.law's
        # labels name the lead opinion's author as they print it ("Opinion
        # (KAREN NELSON MOORE, Circuit Judge)"), or not at all.
        self._writers.label_lead(first.parts)
        self.scan = CaseScan(
            app, self._item, self.citation, self.copies, self._post,
            printed_cite=lambda: self._readings.printed_cite,
            changed=self._refresh_pdf_button, looked=self._scan_looked_for)
        if initial_pdf is not None:
            self.scan.start_from(*initial_pdf)
        elif scan_pending or history_pdf_url.strip():
            self.scan.expect(history_pdf_url.strip())
        # A scan is read once, in the background.  What it says serves the
        # pages' own links and search, going between the text and the scan at
        # one place, and the U.S. Reports pages of a text that prints none.
        self._readings = ScanReadings(
            self._post, sources=self._texts_to_align,
            cite_of=self.scan.reporter_cite, state_court=self._is_state_case,
            shown_url=lambda: self.scan.url,
            aligned=self._scan_aligned)
        if initial_pdf is not None and initial_pdf_analysis is not None:
            self._readings.take(*initial_pdf, initial_pdf_analysis)
        self._saved_pages = SavedPages(
            app, self._post, came=self._saved_pages_came,
            measured=lambda: self._readings.map_for("scholar") is not None)

        # Chromeless, the caller has already made the frame this reader is to
        # fill; anywhere else the app decides between a window, a tab, and —
        # in the reporter interface — the body of a floating viewer, which is
        # a frame too, and makes this reader chromeless in its turn.
        self._win = parent if self._chromeless else case_view_host(parent, app)
        if isinstance(self._win, EmbeddedCaseHost):
            self._chromeless = True
            # A reader that is its window's whole reason for existing is the
            # case's own view, not a second rendering of one already showing.
            self._standalone_embed = bool(
                getattr(self._win, "_standalone", False))
        ensure_modern_ttk_styles(self._win)
        self._win.title(
            self.citation.title() or (
                f"{first.label} Opinion Text")
        )
        self._status_var = tk.StringVar(master=self._win)
        # Before the menu bar, whose Copy menu is the copier's.
        self.copier = OpinionCopier(self._win, self._status_var,
                                    self._cite_passage, self._cite_case)
        self.exports = OpinionExports(
            self._win, self._status_var, self._opinion_rtf,
            self._opinion_latex, self._export_stem)
        # A chromeless reader has no menu bar to hang menus from — the viewer
        # it is embedded in offers the copy styles on its own Copy button.
        self._history_menubar = None if self._chromeless else (
            install_history_menubar(self._app, self._win, reader=self))
        # SCOTUS cases open the Oyez "Case details" panel by default (wired up
        # in _build_ui); widen the window by the panel's width so the opinion
        # text keeps its usual room with the panel added to the right of it.
        self.side_panel_width = round(
            DETAILS_PANEL_W * screen_text_scale(self._win))
        win_w = 860 + (self.side_panel_width if self.citation.is_scotus else 0)
        self._win.geometry(
            fit_toplevel_geometry(
                self._win, win_w, 680, min_width=430, min_height=300
            )
        )
        self._win.minsize(430, 300)
        self._build_ui()
        # A window showing the scan can hand over the place it was open at.
        self.scan_places.arrive_at = initial_text_target
        self._render(first)
        if first.is_scholar:
            # Federal Appendix cases are scans, not text (Scholar rarely has
            # the text for them), so they open on the scan — unless that is
            # left for the reader to ask for: a second PDF opening beside a
            # big brief in its viewer could hang the app.
            if prefetch_pdf and item_is_fed_appx(self.scan.record()):
                self._win.after(0, self.scan_view.view)
        if self.scan.ready:
            self._readings.show(*self.scan.ready)
        # Up: a moment more for its first screen to be drawn.
        ui_first(0.5)
        # Fill in whatever the opinion text can't give us for a proper Bluebook
        # citation — chiefly the federal-district / lower-court parenthetical and
        # a missing year — from CourtListener in the background, then refresh the
        # title.  The window opens immediately on the best-effort citation.
        self._look_up_citation()
        self._record_history()
        # Tell the window around us it now has an opinion, so its strip can
        # offer the things an opinion has (see EmbeddedCaseHost.attach_reader).
        attach = getattr(self._win, "attach_reader", None)
        if attach is not None:
            attach(self)

    # ------------------------------------------------------------------
    # Case-view history
    # ------------------------------------------------------------------

    def _history_key(self) -> str:
        """Identity of this case for the History dropdown (a re-view of the
        same case replaces its entry instead of duplicating it)."""
        other = self.copies.other
        if other is not None and other.is_case_law_scan:
            return f"pdf:{other.scan_url}"
        if self.copies.scholar_url:
            return f"scholar:{self.copies.scholar_url}"
        cluster = self._item.get("cluster_id") or self._item.get("id")
        if cluster:
            return f"cl:{cluster}"
        return f"case:{self._history_label()}"

    def _history_label(self) -> str:
        try:
            return self.citation.title() or self._win.title()
        except Exception:
            return self._win.title()

    def _record_history(self) -> None:
        """Register this view in the app-wide History dropdown.  The reopen
        callable replays this constructor with the stored ingredients, so a
        pick from the menu is instant (no refetch)."""
        app = self._app
        if app is None or not hasattr(app, "history"):
            return
        if self._chromeless and not self._standalone_embed:
            # A second rendering of a case the viewer is already showing — not
            # a case window of its own, and not something History or "bring the
            # open text forward" should find in place of the real one.  A
            # reporter window holding only the text is the opposite: it is the
            # case's own view, so it belongs in both.
            return
        url, html, given = self.copies.best.opened_on()
        given.update(item=dict(self._item), prefetch_pdf=self._prefetch_ok)
        if self.copies.best.is_case_law_scan:
            given["initial_pdf"] = self.scan.ready

        app.history.record(
            self._history_key(), self._history_label(), self._saved_case(),
            reopen=lambda: _ScholarTextWindow(app.root, app, url, html,
                                              **given))
        if hasattr(app, "recent_cases"):
            app.recent_cases.opened(self.citation.as_item())
        self._win.document_viewer = self

    def _saved_case(self) -> dict:
        """What History and a bookmark keep to open this case again."""
        copy = self.copies.best
        if copy.is_case_law_scan:
            return {"type": "pdf", "url": copy.scan_url,
                    "title": self._history_label()}
        saved = {"item": dict(self._item),
                 "prefetch_pdf": bool(self._prefetch_ok)}
        if copy.is_scholar:
            return {"type": "scholar", "url": copy.url,
                    "cite": self.citation.cite, **saved}
        # Which text this is stays with the entry: a case opened on
        # static.case.law's report must not come back labelled as
        # CourtListener's.
        return {"type": "cl", "source_label": copy.label,
                "source_url": copy.url, "source_kind": copy.kind, **saved}

    def bookmark_descriptor(self) -> Optional[dict]:
        """This case's bookmark record, with a local copy that reopens offline:
        the opinion HTML for a Scholar case, the serialized opinion blocks for a
        CourtListener-primary one, or the official PDF for a case-law scan."""
        if self._app is None:
            return None
        payload = self._saved_case()
        copy = self.copies.best
        if payload["type"] == "scholar":
            payload["html"] = copy.html
        elif payload["type"] == "cl":
            payload.update(cl_text=copy.plain or copy.words,
                           parts=parts_to_json(copy.parts),
                           blocks=blocks_to_json(copy.blocks))
        return {
            "key": self._history_key(),
            "label": self._history_label(),
            "noun": "case",
            "payload": payload,
        }

    def toggle_bookmark(self) -> None:
        scan = self.scan.ready
        toggle_bookmark(self, scan[0] if scan else None)

    # ------------------------------------------------------------------
    # UI
    # ------------------------------------------------------------------

    def _build_ui(self) -> None:
        win = self._win
        muted_style = "ModernMuted.TLabel" if widgets.CTK_AVAILABLE else "TLabel"
        entry_style = "Modern.TEntry" if widgets.CTK_AVAILABLE else "TEntry"

        # The source bar (a read-only field naming where this text came from)
        # starts hidden; the Window menu's "Show Source Bar" item packs it in
        # above the opinion via _apply_source_bar_visibility.
        url_frame = ui_frame(win)
        self._source_bar = url_frame
        self._source_bar_var = tk.BooleanVar(value=False)
        self._win._source_bar_control = self
        ttk.Label(url_frame, text="Source", style=muted_style).pack(side="left")
        self._source_var = tk.StringVar()    # said when the text goes up
        ttk.Entry(url_frame, textvariable=self._source_var, state="readonly",
                  style=entry_style).pack(
            side="left", fill="x", expand=True, padx=(8, 0)
        )

        # No part-picker row: the strip down the right names every separate
        # writing and jumps to it, and the tinted background says which one you
        # are reading — a selector and a "Viewing" label only said it again.

        text_frame = ttk.Frame(win)
        text_frame.pack(fill="both", expand=True,
                        padx=0 if self._chromeless else 8,
                        pady=0 if self._chromeless else 4)
        base = tkfont.Font(family=self._opinion_font_family(), size=reader_font.size())
        self._fonts["base"] = base
        self._family = base.actual("family")
        self._base_size = base.actual("size")
        # The opinion sits in a holder of its own, so its width can be held
        # fixed while the side panel opens beside it (see panel_room.PanelRoom).
        holder = ttk.Frame(text_frame)
        self._text_holder = holder
        txt = _ReaderText(
            holder, wrap="word", font=base, padx=14, pady=10,
            borderwidth=0, highlightthickness=0, relief="flat",
            background=self._READ_BG, foreground=self._READ_FG,
            selectbackground=self._READ_SELECT_BG,
            selectforeground=self._READ_FG,
            inactiveselectbackground=self._READ_SELECT_BG_IDLE,
        )
        self._text = txt
        self._apply_leading()
        vsb = ttk.Scrollbar(text_frame, orient="vertical", command=txt.yview)
        txt.configure(yscrollcommand=self._on_yscroll)
        # A checkbutton under the text turns this on (see below).
        self._justify_text = tk.BooleanVar(value=False)
        self._margins = ReaderMargins(
            text_frame, txt, narrow=self._chromeless, size=self._base_size,
            background=self._READ_BG,
            pages=lambda: (self._places.pages, self.scan_places.pages),
            parts=self._parts_on_screen, on_width=self._fit_reading_column)
        self._justifier = Justifier(txt, base, self._justify_text,
                                    on_reflow=self._margins.redraw_soon)

        def face() -> tuple:
            return self._family, self._base_size

        self._fn_tip = FootnoteTip(txt, face)
        self._places = TextPlaces(txt)
        self.links = OpinionLinks(
            txt, self._follow_link, self._post, self._places.block)
        self._notes = OpinionNotes(txt, self.links.actions)
        self._jumps = PinJumps(txt, self._notes, self._status_var,
                               lambda: self.scan_places.tracks())
        self.scan_places = ScanPlaces(
            txt, self._places, self._notes, self.citation,
            map_for=lambda url: self._readings.map_for(
                self.copies.shown.mode, url),
            saved=lambda: (self._saved_pages.map
                           if self.copies.shown.is_scholar else None),
            part=lambda: self._current_part, justifier=self._justifier,
            margins=self._margins, jumps=self._jumps)
        self.scan_view = ScanView(
            self._app, self._win, self._status_var, self.scan, self._item,
            self.citation, self._readings, self.scan_places,
            parent=self._live_parent, say=self._safe_status,
            busy=self._pdf_button_busy, refresh=self._refresh_pdf_button,
            build_text=self._embed_text_reader,
            # The pages are this case's: bookmarked from them, it is this
            # case that is bookmarked.
            bookmarks=self)
        self._follower = LinkFollower(
            self._app, self._win, self._status_var, post=self._post,
            parent=self._live_parent, say=self._safe_status,
            citing=lambda: self.citation.facts,
            open_authority=lambda action: citation_opener.open_authority(
                self._app, self._win, action, self._status_var.set),
            open_reader=lambda url, html, **known: _ScholarTextWindow(
                self._win, self._app, url, html, **known))
        self.copier.copy_from(txt, self._notes, face)
        page_column = self._margins.pages.canvas
        parts_strip = self._margins.parts.canvas
        page_column.pack(side="left", fill="y")
        vsb.pack(side="right", fill="y")
        # Just inside the scrollbar: the labelled map of the opinion's parts,
        # or — chromeless — the slim colour rail that replaces it, so the
        # opinion itself keeps everything the map would have taken.
        parts_strip.pack(side="right", fill="y")
        holder.pack(side="left", fill="both", expand=True)
        txt.pack(fill="both", expand=True)
        txt.bind("<Configure>", self._on_text_configure)
        # The reading column: blank space either side of the page numbers and
        # the opinion, sized so that on a wide window the text keeps to a
        # comfortable line (see _fit_reading_column).  The parts' rail and
        # the scrollbar stay at the window's edge.
        self._column_left = tk.Frame(text_frame, width=0, bg=self._READ_BG,
                                     borderwidth=0, highlightthickness=0)
        self._column_right = tk.Frame(text_frame, width=0, bg=self._READ_BG,
                                      borderwidth=0, highlightthickness=0)
        self._column_left.pack(side="left", fill="y", before=page_column)
        self._column_right.pack(side="right", fill="y", before=holder)
        text_frame.bind("<Configure>",
                        lambda _e: self._fit_reading_column(), add="+")
        # The margins scroll the opinion as the text itself does.
        for margin in (self._column_left, self._column_right, page_column):
            forward_wheel(margin, txt)
        self._text_frame, self._vsb = text_frame, vsb
        # Using the scrollbar — or the rail beside it, which scrolls the
        # opinion too — names every writing the rail maps, against the band it
        # begins at, for as long as the scrolling lasts (see PartNameFlash).
        self._part_flash = PartNameFlash(
            text_frame, self._margins.parts.names, lambda: parts_strip)
        self._part_flash.watch(vsb)
        self._part_flash.watch(parts_strip)
        # Made when it is first opened (see _make_side_panel).
        self._panel: Optional[SidePanel] = None
        self._panel_room = PanelRoom(
            win, holder, self.side_panel_width, self._show_side_panel,
            on_released=self._fit_reading_column)

        txt.tag_configure("center", justify="center")
        txt.tag_configure("blockquote", lmargin1=36, lmargin2=36, rmargin=36)
        txt.tag_configure("heading", spacing1=6, spacing3=4)
        txt.tag_configure("underline", underline=True)
        # Full-view part boxes: a light background tint, kept at the bottom of
        # the tag stack so the selection highlight, citation links and page
        # markers all show above it.  Part text is no longer colored — only
        # this subtle box and the top-of-window label distinguish the parts.
        txt.tag_configure("box-dissent", background=self._DISSENT_BG)
        txt.tag_configure("box-concurrence", background=self._CONCUR_BG)
        txt.tag_configure("box-separate", background=self._SEPARATE_BG)
        txt.tag_lower("box-dissent")
        txt.tag_lower("box-concurrence")
        txt.tag_lower("box-separate")
        fnhead_font = tkfont.Font(
            family=self._family, size=max(self._base_size - 2, 8), weight="bold"
        )
        self._fonts["fnhead"] = fnhead_font
        txt.tag_configure(
            "fnhead", font=fnhead_font, foreground="#666666", spacing1=10
        )
        # Star-pagination markers are reporter page references the app
        # interleaves into the text, not the Court's prose, so they stay in
        # the default serif even when a SCOTUS body switches to Century
        # Schoolbook.
        pagenum_font = tkfont.Font(
            family="Georgia", size=max(self._base_size - 1, 8), weight="bold"
        )
        self._fonts["pagenum"] = pagenum_font
        txt.tag_configure(
            "pagenum", font=pagenum_font, foreground=self._PAGENUM_COLOR
        )
        txt.tag_configure("citelink", foreground=self._LINK_COLOR)
        txt.tag_bind("citelink", "<Enter>", self._on_link_enter)
        txt.tag_bind("citelink", "<Leave>", self._on_link_leave)
        txt.tag_configure("jumpflash", background="#fff2a8")
        # This window shows either the text view or a PDF pane, so the find
        # keys are routed by _find_open/_find_step rather than owned by either.
        self._finder = TextFinder(win, txt, text_frame, bind_keys=False)
        # Chromeless, the window-level keys belong to the viewer around us: it
        # has the scan to route them to as well, and one owner per key beats
        # two handlers racing to answer the same press.  The Text keeps its own
        # arrow keys either way.
        if not self._chromeless:
            bind_find_keys(win, self._find_open,
                           lambda: self._find_step(+1),
                           lambda: self._find_step(-1))
        bind_text_scroll_keys(win, txt, self._scroll_reader,
                              window_keys=not self._chromeless)

        # Chromeless, this bar is built but never shown — the viewer's own
        # strip carries its controls — so it is made of plain ttk widgets,
        # which cost next to nothing, rather than CustomTkinter's, which drew
        # (and kept restyling) a row of rounded buttons nobody would see.
        if self._chromeless:
            def button(parent, text, command=None, primary=False, width=None):
                return ttk.Button(parent, text=text, command=command)

            def checkbox(parent, text, variable, command=None):
                return ttk.Checkbutton(parent, text=text, variable=variable,
                                       command=command)

            btn_frame = ttk.Frame(win)
        else:
            button, checkbox = ui_button, ui_checkbox
            btn_frame = ui_frame(win)
            btn_frame.pack(fill="x", padx=12, pady=(2, 10))
        self._btn_frame = btn_frame  # PDF/text panes pack just above this
        # (Copy-with-citation lives on Ctrl-C / Cmd-C; no button needed.)
        # In text view this drops the export menu (RTF / PDF via LaTeX /
        # .tex source); in PDF view it becomes "Download PDF".
        self._export_btn = button(
            btn_frame, "Export ▾", width=104,
            command=lambda: self.exports.post_menu(self._export_btn)
        )
        self._export_btn.pack(side="right", padx=(6, 0))
        self._toggle_btn = button(
            btn_frame, "CourtListener", command=self._toggle_source,
            primary=True, width=118,
        )
        self._toggle_btn.pack(side="right", padx=(6, 0))
        # The CourtListener text view gets its own "PDF" button (the
        # Scholar view reuses the toggle for that).  Packed in _render_cl_blocks
        # / _show_courtlistener, hidden elsewhere; enabled once a PDF is located.
        self._pdf_btn = button(
            btn_frame, "PDF", command=self.scan_view.view, width=64
        )
        try:
            self._pdf_btn.configure(state="disabled")
        except tk.TclError:
            pass
        # The Scholar text view's switch back to the CourtListener opinion (the
        # mirror of CL's "Scholar" button).  Packed in
        # _render_scholar, hidden in the CL and PDF views.
        self._cl_btn = button(
            btn_frame, "CourtListener", command=self._toggle_source,
            width=118,
        )

        # Size controls: text size in the reader, PDF zoom in the PDF view
        # (also Ctrl +/−/0 and Ctrl+mouse wheel).
        self._zoom_out_btn = button(
            btn_frame, "A−", command=lambda: self._zoom(-1), width=42
        )
        self._zoom_out_btn.pack(side="left")
        self._zoom_in_btn = button(
            btn_frame, "A+", command=lambda: self._zoom(+1), width=42
        )
        self._zoom_in_btn.pack(side="left", padx=(6, 10))
        # How Ctrl-C copies lives in the "Copy" menu at the top of the window
        # rather than on this bar — the styles do not fit in a checkbox, and
        # the bar has no room to spare.  Edit citation sits before the two
        # checkboxes so they read as a pair.
        self._edit_citation_btn = button(
            btn_frame, "Edit citation…", command=self._edit_base_citation,
            width=108,
        )
        self._edit_citation_btn.pack(side="left", padx=(0, 10))
        # On by default for Supreme Court cases, whose Oyez panel the window
        # was widened to fit.
        self._panel_on = tk.BooleanVar(value=self.citation.is_scotus)
        checkbox(
            btn_frame, "Side panel", self._panel_on, self._toggle_side_panel,
        ).pack(side="left", padx=(0, 10))
        checkbox(
            btn_frame, "Justify text", self._justify_text,
            self._justifier.toggled,
        ).pack(side="left", padx=(0, 10))
        if not self._chromeless:   # the viewer's −/+ buttons drive these
            for seq in ("<Control-plus>", "<Control-equal>", "<Control-KP_Add>"):
                win.bind(seq, lambda _e: self._zoom(+1))
            for seq in ("<Control-minus>", "<Control-KP_Subtract>"):
                win.bind(seq, lambda _e: self._zoom(-1))
            win.bind("<Control-0>", lambda _e: self._zoom(0))
            # Ctrl/Cmd+S saves the case, as it does over a scan — here that is
            # the opinion written out as Rich Text, the first thing the Export
            # menu offers.  Chromeless, the key is the viewer's, whose own save
            # already comes here (see FloatingPdfWindow._save).
            for seq in accel_sequences("s"):
                try:
                    win.bind(
                        seq, lambda _e: self.exports.save_rtf() or "break")
                except tk.TclError:
                    pass    # modifier not supported on this platform
        # Bare "s" toggles the side panel, except while a text field has focus.
        # Chromeless, the key is the viewer's: it owns a side panel that stands
        # beside the whole window, and serves the scan as well as the opinion
        # (see FloatingPdfWindow._open_details).
        if not self._chromeless:
            win.bind("<KeyPress-s>", self._side_panel_key)
        # Bare "x" cycles the persistent Ctrl-C style. Like the side-panel
        # shortcut, it stays out of fields where the user is typing.
        win.bind("<KeyPress-x>", self.copier.next_mode)
        win.bind("<KeyPress-X>", self.copier.next_mode)
        txt.bind(
            "<Control-MouseWheel>",
            lambda e: self._zoom(+1 if e.delta > 0 else -1) or "break",
        )
        txt.bind("<Control-Button-4>", lambda _e: self._zoom(+1) or "break")
        txt.bind("<Control-Button-5>", lambda _e: self._zoom(-1) or "break")
        # Ctrl-C copies with the Bluebook citation appended when the "Copy with
        # citation" box is checked, else the selection alone (the plain default
        # copy is suppressed either way); the find bar's entry keeps native
        # copy since this is bound to the text widget only.
        for seq in accel_sequences("c"):
            try:
                txt.bind(seq, lambda _e: self.copier.copy() or "break")
            except tk.TclError:
                pass  # modifier not supported on this platform

        if self._chromeless:
            ttk.Label(btn_frame, textvariable=self._status_var).pack(
                side="left")
        else:
            install_status_label(btn_frame, self._status_var)
        self._button_bar_compact: Optional[bool] = None
        btn_frame.bind("<Configure>", self._on_button_bar_configure)

        # Supreme Court cases: open the Oyez case-details panel from the start
        # (the checkbox above defaults on and the window is sized to fit it).
        # Not in the floating viewer, which opens on the page alone — "s"
        # opens the panel there, the window growing to hold it (see
        # FloatingPdfWindow._open_details).
        if self.citation.is_scotus and not self._chromeless:
            self._toggle_side_panel()

    def _set_citation(self, value: str) -> None:
        """Keep the reader's own wording of the citation, or go back to the
        automatic one."""
        old_history_key = self._history_key()
        edited = self.citation.edit(value)
        self._retitle_for_citation(old_history_key, edited=True)
        self._status_var.set(
            "Saved the custom citation for future use."
            if edited else "Restored automatic Bluebooking for this opinion."
        )

    def _edit_base_citation(self) -> None:
        """Edit the no-pincite citation used by copy and export operations."""
        # A reader embedded in the PDF viewer is a frame, not a window; the
        # dialog hangs on the window around it.
        try:
            host = self._win.winfo_toplevel()
        except (AttributeError, tk.TclError):
            host = self._win
        citation = self.citation
        edit_citation(host, citation.edited or citation.automatic(),
                      can_keep=bool(citation.keys), save=self._set_citation)

    def _on_button_bar_configure(self, event) -> None:
        compact = event.width < 760
        if compact == self._button_bar_compact:
            return
        self._button_bar_compact = compact
        self._apply_button_bar_compact()

    def _button_text(self, button) -> str:
        try:
            return str(button.cget("text") or "")
        except Exception:
            return ""

    # (normal, compact) width per button label.  The labels name only what the
    # button switches *to* — "Scholar", "CourtListener", "Text", "PDF" — which
    # is what keeps a narrow window from crowding the controls off the bar.
    _SOURCE_BUTTON_WIDTHS = {
        "PDF": (64, 54),
        "PDF ▾": (78, 66),
        "No PDF": (78, 66),
        "Text": (72, 60),
        "Scholar": (92, 76),
        "CourtListener": (118, 96),
    }

    def _source_or_pdf_widths(self, button) -> tuple[int, int]:
        text = self._button_text(button)
        known = self._SOURCE_BUTTON_WIDTHS.get(text)
        if known is not None:
            return known
        if text.startswith("Finding PDF"):
            return 104, 90
        return 118, 96

    def _export_widths(self) -> tuple[int, int]:
        text = self._button_text(self._export_btn)
        if "Download" in text:
            return 112, 92
        return 104, 82

    def _apply_button_bar_compact(self) -> None:
        if getattr(self, "_chromeless", False):
            return              # the bar is never shown (see _build_ui)
        compact = bool(getattr(self, "_button_bar_compact", False))
        toggle_normal, toggle_small = self._source_or_pdf_widths(self._toggle_btn)
        pdf_normal, pdf_small = self._source_or_pdf_widths(self._pdf_btn)
        export_normal, export_small = self._export_widths()
        widths = (
            (self._export_btn, export_normal, export_small),
            (self._toggle_btn, toggle_normal, toggle_small),
            (self._pdf_btn, pdf_normal, pdf_small),
            (self._cl_btn, *self._source_or_pdf_widths(self._cl_btn)),
            (self._zoom_out_btn, 42, 34),
            (self._zoom_in_btn, 42, 34),
            (self._edit_citation_btn, 108, 88),
        )
        for btn, normal, small in widths:
            set_ui_button_width(btn, small if compact else normal)
            if widgets.CTK_AVAILABLE:
                try:
                    btn.configure(height=30 if compact else 34)
                except tk.TclError:
                    pass

    def _find_open(self) -> None:
        """Ctrl-F / Cmd-F: search the text — and, pressed again on an open
        find bar, put it away."""
        self._finder.toggle()

    def _find_step(self, delta: int) -> None:
        self._finder.step(delta)

    def _scroll_reader(self, direction: int) -> bool:
        """Arrow-key scroll the opinion text."""
        self._text.yview_scroll(direction, "units")
        return True

    def _zoom(self, delta: int) -> None:
        """Grow/shrink every font (delta 0 resets to default); Tk re-renders
        widgets when a named Font object is reconfigured, so resizing the
        shared Font instances restyles all existing text."""
        new = reader_font.step(self._base_size, delta)
        if new == self._base_size:
            return
        self._base_size = new
        for name, f in self._fonts.items():
            if name == "base":
                f.configure(size=new)
            elif name == "fnhead":
                f.configure(size=max(new - 2, 8))
            elif name == "pagenum":
                f.configure(size=max(new - 1, 8))
            elif name.startswith("fnt_"):
                small, sup = name[6] == "1", name[7] == "1"
                f.configure(
                    size=max(new - (3 if sup else 2 if small else 0), 7)
                )
        self._margins.set_size(new)
        # And the space between lines, and the width of the column.
        self._apply_leading()
        self._fit_reading_column()
        self._justifier.schedule()
        self._margins.redraw_soon()
        self._status_var.set(f"Text size: {new} pt")

    # ------------------------------------------------------------------
    # The page: leading, the reading column, links
    # ------------------------------------------------------------------

    #: Prose whose average character stands for the body face's, in sizing
    #: the reading column.
    _MEASURE_SAMPLE = (
        "The judgment of the Court of Appeals is reversed, and the case is "
        "remanded for further proceedings consistent with this opinion.")

    def _apply_leading(self) -> None:
        """Space the lines for the body face at its present size.

        Half the gap above every line and half below: Tk splits the space
        between a paragraph's wrapped lines (spacing2) that way itself, so
        spacing1 and spacing3 at half of it make every line's box the same —
        centred on its type, which is where the page gutter sets its numbers
        (see reader_margins.PageColumn)."""
        try:
            font = self._fonts["base"]
            em = abs(float(font.cget("size")))
            if float(font.cget("size")) > 0:            # points, not pixels
                em *= float(self._text.tk.call("tk", "scaling"))
            gap = max(0, round(self._LINE_HEIGHT * em
                               - font.metrics("linespace")))
            gap += gap % 2
            self._text.configure(spacing1=gap // 2, spacing2=gap,
                                 spacing3=gap // 2)
        except (KeyError, AttributeError, ValueError, tk.TclError):
            pass

    def _measure_px(self) -> int:
        """The reading column's width for the text, in pixels: _MEASURE_CHARS
        of the body face at its present size."""
        font = self._fonts["base"]
        size = font.cget("size")
        kept = getattr(self, "_measure_kept", None)
        if kept is not None and kept[0] == size:
            return kept[1]
        sample = self._MEASURE_SAMPLE
        px = int(font.measure(sample) / len(sample) * self._MEASURE_CHARS)
        self._measure_kept = (size, px)
        return px

    def _fit_reading_column(self) -> None:
        """Centre the page numbers and the opinion between the blank margins
        either side of them, the text no wider than the reading column; a
        window narrower than that gives the text all the room there is."""
        frame = getattr(self, "_text_frame", None)
        holder = getattr(self, "_text_holder", None)
        left = getattr(self, "_column_left", None)
        right = getattr(self, "_column_right", None)
        if None in (frame, holder, left, right):
            return
        try:
            if not holder.pack_propagate():
                return      # held at its width while the side panel opens
            total = frame.winfo_width()
            if total <= 1:
                return
            # What else stands in the row: the page gutter, the parts' rail,
            # the scrollbar, the side panel when it is open.
            beside = sum(
                w.winfo_reqwidth() for w in frame.pack_slaves()
                if w not in (left, right, holder)
                and w.pack_info().get("side") in ("left", "right"))
            text_w = self._measure_px() + 2 * int(self._text.cget("padx"))
            margin = max(0, (total - beside - text_w) // 2)
            for spacer in (left, right):
                if int(spacer.cget("width")) != margin:
                    spacer.configure(width=margin)
        except (KeyError, ValueError, tk.TclError):
            pass

    # A link shows itself by the hand the pointer becomes over it, not by an
    # underline: one drawn under the citation the pointer happened to rest
    # on only flickered across the opinion as it was read.
    def _on_link_enter(self, _event=None) -> None:
        self._text.config(cursor="hand2")

    def _on_link_leave(self, _event=None) -> None:
        self._text.config(cursor="")

    # ------------------------------------------------------------------
    # Rendering
    # ------------------------------------------------------------------

    def _font_tag(self, italic: bool, bold: bool, small: bool, sup: bool,
                  family: Optional[str] = None) -> str:
        fam = family or self._family
        prefix = "fnt_" if fam == self._family else "fna_"
        name = prefix + "".join("1" if f else "0" for f in (italic, bold, small, sup))
        if name not in self._fonts:
            size = self._base_size - (3 if sup else 2 if small else 0)
            f = tkfont.Font(
                family=fam,
                size=max(size, 7),
                slant="italic" if italic else "roman",
                weight="bold" if bold else "normal",
            )
            self._fonts[name] = f
            self._text.tag_configure(name, font=f, offset=4 if sup else 0)
        return name

    # Century Schoolbook is the Supreme Court's house typeface; prefer the
    # first installed variant for SCOTUS opinions.  Names vary by platform
    # (URW "Century Schoolbook L" on Linux, the TeX Gyre Schola clone, etc.).
    _SCOTUS_FONT_FAMILIES = (
        "Century Schoolbook",
        "New Century Schoolbook",
        "Century Schoolbook L",
        "Century Schoolbook Std",
        "TeX Gyre Schola",
        "Century",
    )
    # Non-SCOTUS opinions use Palatino Linotype; the follow-on names cover
    # common Palatino-compatible installs on macOS/Linux before falling back to
    # Georgia when no Palatino family is available.
    _NON_SCOTUS_FONT_FAMILIES = (
        "Palatino Linotype",
        "Palatino",
        "Book Antiqua",
        "URW Palladio L",
        "TeX Gyre Pagella",
        "Georgia",
    )

    def _opinion_font_family(self) -> str:
        """Body font for the opinion text.

        Supreme Court decisions use Century Schoolbook variants where present;
        all other opinions prefer Palatino Linotype for consistent justification
        metrics, with compatible fallbacks for systems that lack the Windows
        font.
        """
        available = {f.lower() for f in tkfont.families(self._win)}
        families = (
            self._SCOTUS_FONT_FAMILIES
            if self.citation.is_scotus else self._NON_SCOTUS_FONT_FAMILIES
        )
        for fam in families:
            if fam.lower() in available:
                return fam
        return families[0]

    # ------------------------------------------------------------------
    # Putting the opinion on screen
    # ------------------------------------------------------------------

    def _insert_span(self, span, block_tags: tuple, neutral: bool = False,
                     link: str = "") -> None:
        """Add *span* to the text, with the tag of the *link* it is in."""
        txt = self._text
        tags = list(block_tags)
        if span.pagenum:
            m = re.search(r"\d+", span.text)
            if m:
                self._cur_page = int(m.group(0))
                self._places.begin_page(self._cur_page)
            tags.append("pagenum")
            txt.insert("end", span.text, tuple(tags))
            return
        tags.append(self._font_tag(
            span.italic, span.bold, span.small, span.sup,
            family="Georgia" if neutral else None,
        ))
        if span.underline:
            tags.append("underline")
        if span.fnref:
            # A footnote's marker in the text: a click goes to the note, and
            # the pointer over it shows the note's words.
            fid = span.fnref
            self._notes.called(fid, self._cur_page)
            link = self.links.new(("fnref", fid))
            txt.tag_bind(link, "<Enter>", lambda event: self._fn_tip.show(
                event, self._notes.words.get(fid, "")))
            txt.tag_bind(link, "<Leave>", lambda _event: self._fn_tip.hide())
        elif span.fndef:
            # The number heading a note: a click goes back to its marker.
            self._notes.headed(span.fndef)
            link = self.links.new(("fndef", span.fndef))
        if link:
            tags += ["citelink", link]
        txt.insert("end", span.text, tuple(tags))

    def _insert_plain_text(self, text: str) -> None:
        """Add an opinion that is one unstyled *text*, its citations
        linked."""
        for piece, link in self.links.plain_pieces(
                text, self._is_state_case()):
            self._text.insert("end", piece,
                              ("citelink", link) if link else ())

    def _render_footnotes(self, footnotes: list, part_tag: Optional[str]) -> None:
        """Insert a part's footnote blocks, noting where each note is and its
        number, so a passage in one can be cited to it ("12 n.4")."""
        notes = self._notes
        fid = None      # the note the blocks now belong to
        for block in footnotes:
            first = block.spans[0] if block.spans else None
            body = "".join(s.text for s in block.spans if not s.pagenum)
            num = ""
            heads = first.fndef if first is not None else ""
            if heads:
                num = first.text.strip().strip("[]")
            else:
                m = FN_BODY_MARK_RE.match(body.lstrip())
                if m:
                    num = (m.group(1) or m.group(2) or "").strip()
            # Its words, for the tip over its marker.
            body = re.sub(r"\s+", " ", body).strip()
            if heads:
                fid = heads
                notes.words[fid] = body
            elif fid is not None and body:
                notes.words[fid] += " " + body
            if num:
                notes.begin(num, heads)
            self._insert_block(block, part_tag)
        notes.finish()

    def _insert_block(self, block, part_tag: Optional[str]) -> None:
        self._places.begin_block(block)
        if block.kind == "center":
            block_tags: tuple = ("center",)
        elif block.kind == "blockquote":
            block_tags = ("blockquote",)
        elif block.kind == "heading":
            block_tags = ("heading",)
        else:
            block_tags = ()
        if part_tag:
            block_tags = block_tags + (part_tag,)
        # The reporter citation lines at the top of a SCOTUS opinion ("512
        # U.S. 477 (1994)") are reference scaffolding, not the Court's prose,
        # so keep them out of the Century Schoolbook body face.
        neutral = self.citation.is_scotus and block.kind in (
                "center", "heading") and bool(
            _CITE_ONLY_LINE_RE.match(
                re.sub(r"\s+", " ",
                       "".join(s.text for s in block.spans if not s.pagenum)).strip()
            )
        )
        for span, link in self.links.pieces(block):
            self._insert_span(span, block_tags, neutral=neutral, link=link)
        self._text.insert("end", "\n\n", block_tags)

    def _is_state_case(self) -> bool:
        return is_state_case(self._item, self.copies.best.blocks,
                             self.citation.header_cites)

    def _rendered_regions(self) -> list:
        """``(where it begins, its kind, its label)`` for each part of the
        opinion on screen."""
        parts = self.copies.shown.parts
        return [(start, parts[p].kind, parts[p].label)
                for start, _end, p in self._places.parts()
                if p < len(parts)]

    def _parts_on_screen(self) -> list:
        """The same, or nothing while one part is shown by itself."""
        return [] if self._current_part is not None else (
            self._rendered_regions())

    def _render(self, copy: OpinionCopy) -> None:
        """Put *copy* of the opinion on screen, or the part of it chosen."""
        self.copies.shown = copy
        txt = self._text
        txt.config(state="normal")
        self._justifier.text_replaced()
        self._places.clear()
        self.scan_places.clear()
        txt.delete("1.0", "end")
        self._fn_tip.hide()
        self.copier.hide_preview()
        self._notes.clear()
        self._cur_page: Optional[int] = None
        self.links.start(copy.parts, copy.words, self._is_state_case())
        if (self._current_part is not None
                and self._current_part >= len(copy.parts)):
            # Two sources can divide one opinion differently.
            self._current_part = None
        if not copy.parts:
            self._insert_plain_text(copy.words or "(no text)")
        elif self._current_part is not None:
            self._insert_part(copy, self._current_part)
        else:
            before = None
            for which, part in enumerate(copy.parts):
                box = self._PART_BOX_TAGS.get(part.kind)
                if box and part.kind == before:
                    # White between two dissents, or two concurrences, so
                    # they read as separate opinions and not one tinted block.
                    txt.insert("end", "\n")
                start = txt.index("end-1c")
                self._insert_part(copy, which)
                if box:
                    txt.tag_add(box, start, txt.index("end-1c"))
                before = part.kind
        txt.config(state="disabled")
        # Its pages may follow another reporter than those of the copy shown
        # before it did: cite the one these follow.
        self._cite_to_text_on_screen()
        self._offer_other_views(copy)
        self._zoom_out_btn.configure(text="A−")
        self._zoom_in_btn.configure(text="A+")
        self._finder.refresh()
        self._refresh_pdf_button()
        self._look_for_scan()
        self._refresh_outline()
        self._justifier.schedule()
        self._margins.redraw_soon()
        if copy.is_scholar:
            self._saved_pages.look(copy.parts, self._scholar_id(),
                                   self.citation.native_cite(copy.blocks))
        self.scan_places.install()
        self.scan_places.arrive()

    def _insert_part(self, copy: OpinionCopy, which: int) -> None:
        """Add one of the opinion's writings, with its footnotes."""
        txt, part = self._text, copy.parts[which]
        start = txt.index("end-1c")
        self._cur_page = copy.page_at(which) or self._cur_page
        for block in part.blocks:
            self._insert_block(block, None)  # body text stays black
        if part.footnotes:
            txt.insert("end", "Footnotes\n\n", ("fnhead",))
            self._render_footnotes(part.footnotes, None)
        self._places.add_part(start, which)

    def _offer_other_views(self, copy: OpinionCopy) -> None:
        """Say which copy is on screen, and offer what else there is to see:
        the scan, and the copy that is not showing."""
        version = f"{copy.label} version"
        self._status_var.set(
            f"{len(copy.plain or copy.words):,} characters | {version}"
            + (f" | {copy.note}" if copy.is_scholar and copy.note else ""))
        self._source_var.set(copy.url or (
            "CourtListener (REST API)" if copy.kind == "courtlistener"
            else "" if copy.is_scholar else copy.label))
        style_ui_button(self._toggle_btn, primary=copy.is_scholar)
        if copy.is_scholar:
            # The first button is the scan's, and the other copy has its own.
            self._toggle_btn.configure(text="Finding PDF...",
                                       command=self.scan_view.view,
                                       state="disabled")
            self._hide_pdf_button()
            self._show_cl_button()
        else:
            self._toggle_btn.configure(
                text="Scholar", command=self._toggle_source,
                state="normal" if self.copies.scholar_url else "disabled")
            self._hide_cl_button()
            self._pack_courtlistener_action_buttons()

    def _on_text_configure(self, _event=None) -> None:
        """Reflow what depends on the text's size.  The justification depends
        on its width alone and is dear to redo; the margins track its height
        too, and are cheap."""
        self._justifier.text_resized()
        self._margins.redraw_soon()

    def _on_yscroll(self, first: str, last: str) -> None:
        vsb = getattr(self, "_vsb", None)
        if vsb is not None:
            vsb.set(first, last)
        # The reader moving the opinion — wheel, keys, scrollbar — holds the
        # scan's background reading back until the scrolling stops (see
        # load_watch.ui_busy).  Told apart by the line at the top: Tk also reports here
        # while it is still measuring a long opinion's lines, which changes
        # the fractions but not what is on screen.
        try:
            top = self._text.index("@0,0")
        except tk.TclError:
            top = None
        if top != getattr(self, "_yscroll_top", None):
            self._yscroll_top = top
            load_watch.ui_busy()
        self._margins.text_scrolled()

    # ------------------------------------------------------------------
    # Bluebook citation
    # ------------------------------------------------------------------

    def _look_up_citation(self) -> None:
        """Ask, in the background, for what the opinion leaves open about its
        citation (see citation_lookup)."""
        lookup = self.citation.lookup()
        if not lookup.needed():
            return
        client = fetcher = None
        app = self._app
        if app is not None and lookup.asks_courtlistener():
            try:
                if app._token_var.get().strip():
                    client = app._get_client()
            except Exception:
                client = None
        if app is not None and lookup.year and _SCHOLAR_AVAILABLE:
            try:
                fetcher = app._get_scholar()
            except Exception:
                fetcher = None

        def run() -> None:
            learned = lookup.run(client, fetcher, self.copies.scholar_url)
            if learned is not None:
                self._post(self._citation_learned, learned)

        threading.Thread(target=run, daemon=True).start()

    def _citation_learned(self, learned) -> None:
        old_history_key = self._history_key()
        self.citation.learn(learned)
        self._retitle_for_citation(old_history_key)

    def _retitle_for_citation(self, old_history_key: str,
                              edited: bool = False) -> None:
        """Name the window by the citation as it now stands, and tell the
        windows named after this case's scan — this window's own scan viewer,
        and the viewer this opinion is built into — so their titles agree
        with the citation Copy with citation gives (see
        case_citation.with_citation_facts)."""
        try:
            title = self.citation.title()
            if title and self._win.winfo_exists():
                self._win.title(title)
                # Keep the History dropdown's label in step with the
                # citation (court/year, reporter), without re-promoting it.
                app = self._app
                if hasattr(app, "history"):
                    app.history.retitle(old_history_key, title)
                if hasattr(app, "recent_cases"):
                    app.recent_cases.learned(self.citation.as_item())
        except tk.TclError:
            pass
        self.scan_view.retitle()
        host = self._win
        if isinstance(host, EmbeddedCaseHost):
            # A reader beside a scan does not name the viewer (the scan's
            # citation does) — but an edited citation is the reader's word on
            # what the case is called, so the viewer hears of it.
            if edited:
                host.citation_edited()
            else:
                host.citation_changed()

    def _cite_to_text_on_screen(self) -> None:
        """Cite the case to the reporter whose pages the text on screen gives
        (see OpinionCitation.follow)."""
        old_history_key = self._history_key()
        if self.citation.follow(self.copies.shown.blocks,
                                self.copies.scholar_url):
            self._retitle_for_citation(old_history_key)

    def _case_citation(self, pin: Optional[str] = None, writer: str = "",
                       **wording) -> tuple[str, str]:
        """This case's citation as (plain, RTF); *wording* is the rest of
        what :func:`case_citation.case_citation` takes."""
        return case_citation.case_citation(
            self.citation.facts, pin, edited=self.citation.edited,
            en_banc=self._writers.en_banc(),
            # An opinion in chambers is cited so from anywhere in it, its
            # caption and syllabus too.
            writer=writer or self._writers.in_chambers(), **wording)

    def _cite_case(self, for_text: bool) -> tuple[str, str]:
        """The case's citation by itself, or the form a textual sentence
        gives it."""
        name = None
        if for_text:
            # An edited citation has a name of its own.
            name = "" if self.citation.edited else (
                case_citation.name_in_text(
                    self.citation.facts,
                    (self.citation.cite, *self.citation.header_cites,
                     *(self._item.get("citation") or [])),
                    self.copies.best.blocks))
        return self._case_citation(inline=True, text_name=name)

    def _cite_passage(self, passage: Optional[tuple[str, str]],
                      **wording) -> tuple[str, str]:
        """The citation for a *passage* of the text, given as where it starts
        and ends: with its page, and whose opinion it is from.  None is the
        text on screen as a whole, which has a writer if it is one part by
        itself."""
        pages = self._pages_on_screen()
        pin = None
        if passage and pages is not None:
            pin = pin_cites.pin_cite(self._text, self._notes, pages, *passage)
        parts = self.copies.shown.parts
        which = self._current_part
        if which is None and passage:
            within = self._text.compare
            which = next((part for start, end, part
                          in self._places.parts()
                          if within(passage[0], ">=", start)
                          and within(passage[0], "<", end)), None)
        writer = ""
        if which is not None and which < len(parts):
            writer = self._writers.parenthetical(parts[which])
        return self._case_citation(
            pin, writer,
            report=(pages.cite if isinstance(pages, pin_cites.ScanPages)
                    else ""), **wording)

    def _pages_on_screen(self):
        """The pages to cite the text on screen to, if it has any: the U.S.
        Reports' found from its scan, or else its own star pages — whichever
        source the text came from, so long as it prints them."""
        found = self.scan_places.cited_pages()
        if found is not None:
            return found
        copy = self.copies.shown
        if not copy.is_scholar and not self._text.tag_ranges("pagenum"):
            return None
        begins_on = None
        if self._current_part is not None:
            begins_on = copy.page_at(self._current_part)
        return pin_cites.StarPages(self._text, self.citation.facts, begins_on)

    # ------------------------------------------------------------------
    # Actions
    # ------------------------------------------------------------------

    def _export_document(self) -> OpinionDocument:
        """The text on screen, to be laid out as a document."""
        def byline(part) -> str:
            return (self._writers.lead_author(part) if part.kind == "majority"
                    else self._writers.parenthetical(part))

        return OpinionDocument(
            text=self._text, notes=self._notes,
            citation=self._case_citation()[0],
            name=case_citation.citation_name(self.citation.facts,
                                             self.citation.edited),
            cite=self.citation.cite, parts=self.copies.shown.parts,
            regions=self._places.parts(), byline=byline)

    def _opinion_rtf(self) -> str:
        """The opinion in Rich Text: all of it, for Google Scholar's copy,
        and for another the text as it is on screen."""
        if self.copies.shown.is_scholar and self.copies.shown.parts:
            return self._with_full_view(lambda: self._export_document().rtf())
        return self._export_document().rtf_undivided()

    def _opinion_latex(self) -> str:
        return self._with_full_view(lambda: self._export_document().latex())

    def _export_stem(self) -> str:
        """The name to file an export of the text under."""
        return build_default_filename(
            case_citation.named_record(self._item, self.citation.facts))

    def _with_full_view(self, build):
        """Run *build* with the full opinion rendered, restoring a
        single-part view afterwards."""
        part, copy = self._current_part, self.copies.shown
        if part is None or not copy.parts:
            return build()
        self._current_part = None
        self._render(copy)
        try:
            return build()
        finally:
            self._current_part = part
            self._render(copy)

    # ------------------------------------------------------------------
    # The side panel: the case's details, the cases citing it, its docket…
    # ------------------------------------------------------------------

    def _open_case(self) -> OpenCase:
        """The case as the side panel's views look it up."""
        copy = self.copies.best
        return OpenCase(
            name=self.citation.facts.get("name", ""), cite=self.citation.cite,
            year=self.citation.facts.get("year", ""),
            court_id=str(self.citation.facts.get("court_id") or ""),
            is_scotus=self.citation.is_scotus,
            header_cites=self.citation.header_cites,
            item=self._item, blocks=copy.blocks, parts=copy.parts,
            text=copy.words, scholar_url=self.copies.scholar_url)

    def _make_side_panel(self, parent: tk.Misc,
                         beside_scan: bool = False) -> SidePanel:
        """The side panel, in *parent*.  One *beside_scan* offers what a
        reader looking at the pages asks for, and the Court's recent opinions,
        a glance at what is new; related cases and the outline want the room a
        window has."""
        panel = self._panel = SidePanel(
            parent, self.side_panel_width, self._status_var.set,
            on_refresh=lambda: recap.look())
        around = CaseWindow(
            app=self._app, window=self._win, case=self._open_case,
            filing=self.scan.record, post=self._post,
            status=self._status_var.set)
        details = CaseDetailsView(panel, around)
        citing = CitingView(panel, around, scholar=self._scholar_fetcher)
        briefs = ScotusDocketView(panel, around)
        recent = RecentScotusView(panel, around, self._open_court_opinion)
        related = RelatedCasesView(
            panel, around, lambda case: self._follower.open_related(case))
        self._outline = OutlineView(panel, self._text, self._rendered_regions,
                                    lambda at: self._jumps.to_line(at))

        def offer() -> None:
            views = {"Case details": details, "Citing cases": citing}
            # A docket is the Supreme Court's briefs, or a lower federal
            # court's own once the RECAP archive is found to hold it.
            if self.citation.is_scotus:
                views["Docket"] = briefs
            elif recap.found is not None:
                views["Docket"] = recap
            views["Recent SCOTUS"] = recent
            if not beside_scan:
                views["Related cases"] = related
                views["Outline"] = self._outline
            panel.offer(views)

        recap = RecapDocketView(panel, around, on_found=offer)
        offer()
        return panel

    def fill_side_panel(self, host: tk.Misc) -> None:
        """Stand the side panel in *host*, a column beside the scan this
        reader is the text of (see FloatingPdfWindow._details_column)."""
        self._make_side_panel(host, beside_scan=True).frame.pack(
            fill="both", expand=True)
        self._panel_on.set(True)
        self._panel.refresh()

    def _toggle_side_panel(self) -> None:
        """Open or close the panel, as the "Side panel" checkbox now says."""
        self._panel_room.set(self._panel_on.get())

    def _show_side_panel(self, on: bool) -> None:
        """Pack or unpack the panel itself."""
        if on:
            panel = self._panel or self._make_side_panel(self._text_frame)
            panel.frame.pack(side="right", fill="y", before=self._vsb)
            panel.refresh()
        elif self._panel is not None:
            self._panel.frame.pack_forget()
        # The panel takes its width from the row the reading column is
        # centred in, wherever the window could not grow to hold it.
        self._fit_reading_column()

    def _refresh_outline(self) -> None:
        """Rebuild the outline on show after the text has been."""
        if (self._panel is not None and self._panel_on.get()
                and self._panel.view is self._outline):
            self._outline.show()

    def _scholar_fetcher(self):
        """Google Scholar's fetcher, or None where it cannot be asked."""
        if self._app is None or not _SCHOLAR_AVAILABLE:
            return None
        try:
            return self._app._get_scholar()
        except Exception as exc:
            print(f"[citing] Google Scholar unavailable: {exc}")
            return None

    def _open_court_opinion(self, url: str, name: str, **found) -> None:
        """Open an opinion the Recent SCOTUS view links to."""
        self._app.open_supreme_court_pdf(
            self._win, url, name, status=self._status_var.set, **found)

    def _side_panel_key(self, _event=None):
        """The bare "s" key opens the side panel, or closes it — unless focus
        is in a field that takes typing, such as the Find bar's."""
        if typing_in(self._win):
            return None
        self._panel_on.set(not self._panel_on.get())
        self._toggle_side_panel()
        return "break"

    def _toggle_source_bar_from_menu(self) -> None:
        """Apply the Window menu's "Show Source Bar" checkbutton, which Tk has
        already flipped in _source_bar_var by the time this runs."""
        self._apply_source_bar_visibility()

    def _apply_source_bar_visibility(self) -> None:
        """Show or hide the source bar to match _source_bar_var, keeping it
        anchored above the opinion when shown."""
        bar = getattr(self, "_source_bar", None)
        if bar is None:
            return
        try:
            if self._source_bar_var.get():
                bar.pack(fill="x", padx=12, pady=(12, 0),
                         before=self._text_frame)
            else:
                bar.pack_forget()
        except tk.TclError:
            pass

    # ------------------------------------------------------------------
    # Citation links
    # ------------------------------------------------------------------

    def _post(self, fn, *args) -> None:
        try:
            self._win.after(0, fn, *args)
        except tk.TclError:
            pass  # window closed while a background fetch was running

    def _follow_link(self, tag: str) -> None:
        kind, value = self.links.actions.get(tag) or ("", "")
        if kind in ("fnref", "fndef"):
            self._jumps.to_note("fndef" if kind == "fnref" else "fnref",
                                value)
        else:
            self._follower.follow(self.links, tag)

    def jump_to_cite_page(self, cite: str, pin: str) -> None:
        """Go to what a pin cite names (see PinJumps.to_pin)."""
        self._jumps.to_pin(cite, pin)

    # ------------------------------------------------------------------
    # The copies of the opinion, and switching between them
    # ------------------------------------------------------------------

    def _toggle_source(self) -> None:
        """Show the other source's copy, fetching CourtListener's if none is
        here yet."""
        copies = self.copies
        wanted = copies.other if copies.shown.is_scholar else copies.scholar
        if wanted is not None:
            self._render(wanted)
        elif copies.shown.is_scholar and self._finding.courtlistener(
                self.citation.cite, self.citation.facts.get("name", ""),
                self._other_copy_came, self._other_copy_failed):
            self._toggle_btn.configure(state="disabled")
            self._status_var.set("Fetching CourtListener text…")

    def _other_copy_came(self, copy: OpinionCopy) -> None:
        self.copies.add(copy)
        self._readings.align_new_copies()
        self._render(copy)

    def _other_copy_failed(self, message: str) -> None:
        self._toggle_btn.configure(state="normal")
        self._status_var.set(f"CourtListener: {message}")
        messagebox.showerror("CourtListener", message, parent=self._win)

    def search_scholar(self) -> None:
        """Another source's text is on screen because Google Scholar's first
        case didn't match: keep looking for its copy, to offer when found."""
        if _SCHOLAR_AVAILABLE:
            self._finding.scholar(self.attach_scholar)

    def retry_scholar(self, cite: str, url: str, name: str = "",
                      attempts: int = 3) -> None:
        """Another source's text is on screen because a Google Scholar link
        failed: keep trying it (see CopyFinder.scholar_again)."""
        self._finding.scholar_again(cite, url, name, self.attach_scholar,
                                    attempts)

    def attach_scholar(self, url: str, html: str, note: str = "") -> None:
        """Take Google Scholar's copy of the opinion, come after another
        source's went up, and offer to show it."""
        try:
            if not self._win.winfo_exists():
                return
        except tk.TclError:
            return
        copy = scholar_copy(url, html, note)
        if not copy.words.strip():
            return
        self.copies.add(copy)
        self._writers.label_lead(copy.parts)
        self._saved_pages.forget()
        self._readings.align_new_copies()
        shown = self.copies.shown
        if not shown.is_scholar:
            self._toggle_btn.configure(state="normal")
            self._safe_status(
                f"{len(shown.plain or shown.words):,} characters | "
                f"{shown.label} version | Google Scholar version available "
                "— use the button to switch")
        # Built into the floating viewer, this reader's own bar is never
        # shown: the viewer's strip offers the switch, on its reload button.
        arrived = getattr(self._win, "scholar_text_arrived", None)
        if callable(arrived):
            arrived()

    def show_scholar_in_place(self) -> bool:
        """Put Google Scholar's copy, found since this window opened on
        another source's (see attach_scholar), in place of the text on
        screen, at the passage being read as near as the two copies allow.
        The floating viewer's reload button.  Returns whether it did."""
        if not self.copies.scholar_waits:
            return False
        txt = self._text
        runs, fraction = reading_place(txt)
        # Nothing queued for the old text may move the view off that passage
        # once the new one is up.
        self.scan_places.forget()
        self._jumps.forget()
        self._render(self.copies.scholar)
        index = find_reading_place(txt, runs, fraction)
        mark = "__scholar_reload_place"
        if index:
            try:
                txt.mark_set(mark, index)
                txt.mark_gravity(mark, "left")
            except tk.TclError:
                index = None

        def go() -> None:
            try:
                if index:
                    txt.yview(mark)
                    txt.mark_unset(mark)
                else:
                    txt.yview_moveto(fraction)
                self._margins.text_scrolled()
            except tk.TclError:
                pass

        self._win.after_idle(go)
        return True

    # ------------------------------------------------------------------
    # The scan
    # ------------------------------------------------------------------

    def _texts_to_align(self) -> dict[str, object]:
        """The copies of the opinion as a worker can match them to a scan,
        each against the reporter its own pages follow."""
        sources: dict[str, object] = {}
        for copy in self.copies:
            cite = self.citation.native_cite(copy.blocks)
            if copy.parts:
                sources[copy.mode] = opinion_location.build_text_source(
                    copy.parts, native_cite=cite)
            elif copy.words:
                sources[copy.mode] = opinion_location.build_plain_text_source(
                    copy.words, native_cite=cite)
        return sources

    def _scan_aligned(self, maps: dict, on_show: bool) -> None:
        """Copies of the opinion have been matched to a scan of it."""
        scholar = self.copies.scholar
        if scholar is not None:
            self._saved_pages.keep(scholar.parts, self._scholar_id(),
                                   maps.get(scholar.mode))
        if on_show:
            self.scan_places.install()

    def _saved_pages_came(self) -> None:
        if self.copies.shown.is_scholar:
            self.scan_places.install()

    def _scholar_id(self) -> str:
        return scholar_id_of(self._item, self.copies.scholar_url)

    def _post_pdf_menu(self) -> None:
        btn = self._active_pdf_button()
        if btn is None:
            return
        menu = tk.Menu(self._win, tearoff=0)
        for choice in self.scan.choices:
            menu.add_command(
                label=choice.label or choice.cite,
                command=lambda c=choice: self.scan_view.choose(c),
            )
        try:
            menu.tk_popup(btn.winfo_rootx(), btn.winfo_rooty() + btn.winfo_height())
        finally:
            menu.grab_release()

    def _pack_courtlistener_action_buttons(self) -> None:
        """Pack right-side actions so View PDF stays second from the right."""
        scholar = getattr(self, "_toggle_btn", None)
        pdf = getattr(self, "_pdf_btn", None)
        if scholar is None or pdf is None:
            return
        for btn in (scholar, pdf):
            try:
                if btn.winfo_ismapped():
                    btn.pack_forget()
            except tk.TclError:
                return
        pdf.pack(side="right", padx=4)
        scholar.pack(side="right", padx=4)

    def _hide_pdf_button(self) -> None:
        btn = getattr(self, "_pdf_btn", None)
        if btn is not None and btn.winfo_ismapped():
            btn.pack_forget()

    def _can_show_courtlistener(self) -> bool:
        """Whether a CourtListener view is reachable from this Scholar window —
        the original CL opinion it opened from, or a cluster/reporter citation
        to fetch the equivalent."""
        return bool(
            self.copies.other or self._item.get("cluster_id") or self._item.get("id")
            or self.citation.cite
        )

    def _show_cl_button(self) -> None:
        """Reveal the 'CourtListener Text' button in the Scholar view when a
        CourtListener view can be reached (the mirror of _show_pdf_button)."""
        btn = getattr(self, "_cl_btn", None)
        if btn is None:
            return
        style_ui_button(btn, primary=False)
        if self._can_show_courtlistener():
            if not btn.winfo_ismapped():
                btn.pack(side="right", padx=4)
        elif btn.winfo_ismapped():
            btn.pack_forget()

    def _hide_cl_button(self) -> None:
        btn = getattr(self, "_cl_btn", None)
        if btn is not None and btn.winfo_ismapped():
            btn.pack_forget()

    def _active_pdf_button(self):
        if self.copies.shown.is_scholar:
            return getattr(self, "_toggle_btn", None)
        return getattr(self, "_pdf_btn", None)

    def _refresh_pdf_button(self) -> None:
        btn = self._active_pdf_button()
        if btn is None:
            return
        try:
            if self.scan.found:
                several = len(self.scan.choices) > 1
                style_ui_button(btn, primary=True)
                btn.configure(state="normal",
                              text="PDF ▾" if several else "PDF",
                              command=(self._post_pdf_menu if several
                                       else self.scan_view.view))
            elif self.scan.found is False:
                style_ui_button(btn, primary=False)
                btn.configure(state="disabled", text="No PDF")
            else:
                style_ui_button(btn, primary=False)
                btn.configure(state="disabled", text="Finding PDF...")
            self._apply_button_bar_compact()
        except tk.TclError:
            pass

    def _pdf_button_busy(self) -> None:
        """The scan has been asked for, and is on its way."""
        try:
            self._active_pdf_button().configure(state="disabled")
        except tk.TclError:
            pass

    def _look_for_scan(self) -> None:
        """Find the opinion's scan in the background, so that the PDF button
        is live, or greyed out, by the time it is wanted."""
        if self._chromeless and not self._standalone_embed:
            return      # built into the viewer that is showing the scan
        # The window of a text that no scan was found for shows the pages as
        # soon as they come, so they are wanted whatever *prefetch_pdf* says.
        self.scan.look(download=self._prefetch_ok or self._standalone_embed,
                       measure=self._standalone_embed)

    def _scan_looked_for(self, found: bool) -> None:
        self.scan_view.looked(found)
        window = getattr(self._win, "_window", None)
        if self._standalone_embed and hasattr(window, "attach_scan"):
            self.scan_view.show_in(window)

    def receive_race_scan(self, data: bytes, url: str, page_meta=None,
                          item: "Optional[dict]" = None) -> None:
        """The scan the case's opening was also looking for (see
        CaseOpenRace) has come, after this text opened."""
        if self._text_view_alive():
            self.scan.receive(data, url, page_meta, item)

    def race_scan_missing(self) -> None:
        """The case's opening found no scan by the citation."""
        if self._text_view_alive():
            self.scan.look_after_all(measure=self._standalone_embed)

    def _embed_text_reader(self, host):
        """Render this opinion inside the floating viewer — what its T button
        shows in place of the scan.

        Built from the ingredients this window already holds, so the text
        appears at once and nothing is fetched a second time; the copy is
        chromeless, taking its controls from the viewer's own strip.

        The scan on show and this window's analysis of it go across too — that
        analysis carries the alignment between the opinion and the pages, which
        is what lets the viewer's T and P keep the reader's place."""
        url, html, kwargs = self.copies.best.opened_on()
        kwargs.update(item=dict(self._item), prefetch_pdf=False,
                      chromeless=True)
        if self.scan.shown:
            kwargs["initial_pdf"] = self.scan.shown
            kwargs["initial_pdf_analysis"] = self._readings.hand_over(
                self.scan.shown[1])
        return _ScholarTextWindow(host, self._app, url, html, **kwargs)

    def _text_view_alive(self) -> bool:
        try:
            return bool(self._win.winfo_exists())
        except (AttributeError, tk.TclError):
            return False

    def _live_parent(self):
        """A window to hang a dialog on.  This reader's own while it is open —
        but a floating PDF viewer outlives it, and Save and Print still work
        from there, so the application root stands in once it has closed."""
        if self._text_view_alive():
            return self._win
        root = getattr(self._app, "root", None) if self._app is not None else None
        return root if root is not None else self._win

    def _safe_status(self, text: str) -> None:
        """Report progress, if there is still a status bar to report it to."""
        try:
            self._status_var.set(text)
        except tk.TclError:
            pass


#: How long a thread waits for the GIL before asking whoever holds it to let
#: go (sys.setswitchinterval).  Every Tk call gives the GIL up and must win it
#: back; while a worker computes in Python — reading a scan, ranking search
#: results, parsing a page — each call waits out this interval first, and a
#: long opinion's window makes some ten thousand of them.  Under a
#: millisecond, because Windows waits in whole milliseconds, until the system
#: timer next ticks — every 15.6 ms unless some program running has asked for
#: a finer timer — so at 1 ms (or the default 5) the same opening took a
#: second one time and ten the next.  At 15.6 ms, 3,000 Tk calls beside one
#: busy worker took 45 s, and a Spotlight click on Dobbs v. Jackson Women's
#: Health, its text in hand in 0.3 s, took 14 s to 96 s to show it.  A wait
#: under 1 ms is not waited at all: the same calls take 1 s and the click
#: 3.4 s, and the text scrolls in 5 ms while its scan is read behind it,
#: where a scroll took 44 ms and one in ten half a second.  A download waits
#: the same way at each read of its socket while the Tk thread computes: that
#: scan reached the window in 7–8 s, not 15.  Two workers computing at once
#: get through about a third less between them.
_GIL_SWITCH_INTERVAL_S = 0.0005


def main() -> None:
    root = tk.Tk()

    # Run every cyclic-GC collection on the main thread.  Automatic GC fires
    # on whichever thread crosses the allocation threshold, and tkinter
    # finalizers (PhotoImage, Variable, Font, …) call into Tcl — which is only
    # safe on the main thread; a worker-thread collection can therefore
    # deadlock or abort the process (see the Tk-image lifecycle note above
    # PdfPane).  Reference counting still frees non-cyclic objects instantly;
    # only cycle collection is deferred to the timer (gc_timer.start_gc_timer).
    gc.disable()

    # Hand the GIL back to the Tk thread at once (see _GIL_SWITCH_INTERVAL_S).
    sys.setswitchinterval(_GIL_SWITCH_INTERVAL_S)

    app = CourtListenerGUI(root)
    # A GetCases already running — in the background, from another checkout —
    # would answer the hotkey too, and the two spotlights fall out of step.
    instance = app._claim_instance()
    # The browser extension's citations open here while it runs.
    bridge = app._start_browser_bridge()
    # Google Scholar searched once, to find a browser that gets its pages.
    root.after(1000, app._scholar_at_startup)
    # Windows: the scales in the taskbar, to reach it when nothing is open.
    tray = app._start_tray_icon()
    warmers = (
        eng_rep.warm(),  # load the English Reports index in the background
        sec_decisions.warm(),  # and the SEC Decisions and Reports' page index
    )
    gc_timer.start_gc_timer(root, warmers)
    # The process that reads opinions' citations off this one's GIL (see
    # scan_process), started once the window has had a moment to come up.
    root.after(1000, scan_process.start)

    # Run in the background by default: rather than greeting the user with the
    # full search window, GetCases starts hidden and waits.  Ctrl+Space opens
    # the quick-search popup; so does a click on the scales in the taskbar
    # (Windows), whose right-click menu opens the full window or quits; and
    # from a terminal, 's' + Enter opens the full window and 'q' + Enter
    # quits.  With neither the scales nor a terminal to bring it back — a
    # Mac or Linux start from the desktop — fall back to showing the window
    # so the app stays discoverable.
    if _stdin_is_tty() or tray is not None:
        root.withdraw()
        app._root_hidden = True
        app._print_background_help()

    if _stdin_is_tty():
        # A background thread watches stdin so the user can open the window
        # ('s') or quit ('q') even while it is hidden.
        def _watch_stdin() -> None:
            try:
                for line in sys.stdin:
                    cmd = line.strip().lower()
                    if cmd == "q":
                        try:
                            root.after(0, root.destroy)
                        except Exception:
                            pass
                        return
                    if cmd == "s":
                        try:
                            root.after(0, app._show_main_window)
                        except Exception:
                            pass
            except Exception:
                pass

        threading.Thread(target=_watch_stdin, daemon=True).start()

    try:
        root.mainloop()
    finally:
        # Left behind, the icon would stay in the taskbar until the pointer
        # passed over it.
        app._stop_tray_icon()
        if app._scholar is not None:
            app._scholar.close()
        if instance is not None:
            instance.close()
        if bridge is not None:
            bridge.close()


if __name__ == "__main__":
    main()

