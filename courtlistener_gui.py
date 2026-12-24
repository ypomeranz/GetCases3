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

import contextlib
import gc
import heapq
import json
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
import urllib.parse
import uuid
import webbrowser
from dataclasses import replace as _dc_replace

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


def _forget_bookmark_copy(entry: dict) -> None:
    """Delete the local copy a bookmark reopened from, once it is no longer
    bookmarked anywhere: the scan saved beside it (a case's PDF, a slip
    opinion, a Statutes at Large page) — the only copy kept outside the
    bookmark itself."""
    payload = entry.get("payload") if isinstance(entry, dict) else None
    if isinstance(payload, dict) and payload.get("type") in (
            "pdf", "slip", "cited"):
        bookmark_pdf_delete(str(payload.get("url") or ""))


from bluebook_names import (
    apply_caption_case_reference,
    abbreviate_case_name,
    caption_case_reference_tokens,
    ejectment_case_names,
    group_case_name,
    _is_known_given_name as _judge_given_name,
    normal_case_caption,
    refine_caption_case,
    settled_case_name,
    settled_year,
    simplify_historical_entity_caption,
)
from bluebook_parentheticals import (
    decided_en_banc,
    join_parentheticals,
    judges_named,
)
from scholar_caption import (
    scholar_body_text as _scholar_body_text,
    scholar_caption_name as _scholar_caption_name,
)
from citation_overrides import (
    citation_identity_keys,
    clean_base_citation,
    edited_citation_parts,
    find_override,
    format_edited_citation,
    update_overrides,
)
import case_name_usage
import decision_year
import courtlistener as cl_api
import saved_cases
import scotus_index
import spotlight_suggest
from courtlistener import CourtListenerClient, CourtListenerError
import constitution
import ecfr
import eng_rep
import eng_rep_pdf
import fed_cas
import fed_rules
import federal_judges
import federal_register
import legislative_history
import leghist_fetch
import sec_decisions
import state_statutes
import statutes_at_large
import us_code
import scan_process
from scan_process import (
    detect_links as detect_brief_links,
)
import scholar_browser
import scholar_extension
import scholar_window
import us_reports_pdf
import brief_reader
import browser_links
from reader_margins import ReaderMargins
from reader_popups import CopyPreview, FootnoteTip
from text_justify import Justifier, padding_in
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
from spotlight_list import (
    SpotlightList,
)
from spotlight_search import SpotlightSearch
from spotlight_view import badge_color, badge_text
import eng_rep_window
import open_links
import pdf_window
from eng_rep_window import (
    eng_rep_name_search,
    eng_rep_route_settings,
    open_eng_rep,
    open_eng_rep_case,
)
from floating_pdf import (
    DETAILS_PANEL_W,
    FloatingPdfWindow,
)
from leghist_window import (
    LegHistPdfWindow,
    open_leghist,
)
from load_window import (
    LoadWatch,
)
from open_links import (
    open_citation_in_browser,
)
from pdf_window import (
    choose_case_law_page_opinion,
    client_for_window,
    open_case_law_pdf,
    stat_cite_from_url,
)
from print_dialog import (
    print_pdf_file,
)
from view_hosts import (
    case_view_host,
    EmbeddedCaseHost,
    secondary_view_host,
)
import pdf_pane
import widgets
import window_menus
from page_images import flush_tk_image_graveyard
from part_rail import PartNameFlash, PDF_PART_COLORS
from pdf_pane import (
    brief_action_category,
    BRIEF_TINTS,
    PdfPane,
)
from reader_keys import (
    accel_sequences,
    bind_find_keys,
    bind_reader_page_keys,
    bind_reader_scroll_keys,
    bind_text_scroll_keys,
    forward_wheel,
    widget_accepts_typing,
)
from strip_icons import folder_icon
from text_find import (
    TextFinder,
)
from widgets import (
    ACCEL,
    bind_recursive,
    ctk,
    ensure_modern_theme,
    ensure_modern_ttk_styles,
    fit_toplevel_geometry,
    install_status_label,
    set_ui_button_width,
    style_ui_button,
    toplevel_path,
    UI,
    ui_button,
    ui_button_enable,
    ui_checkbox,
    ui_entry,
    ui_font,
    ui_frame,
    ui_label,
    ui_toplevel,
    screen_text_scale,
    work_area,
)
from window_menus import (
    add_bookmarks_cascade,
    add_window_cascade,
    history_button,
    install_history_menubar,
    install_window_menubar,
    list_in_window_menu,
    menu_window,
    window_is_open,
    window_menu_label,
)
import pdf_printing
import case_records
import print_citation
import source_texts
from case_records import (
    caption_in_link,
    item_docket_text,
    scotus_docket_tokens,
)
from scan_names import (
    build_default_filename,
    case_law_reporter_cite,
    is_redacted_case_pdf,
    is_us_reports_pdf,
    named_temp_pdf_path,
    scan_citation_item,
    scan_page_for_pin,
)
from scholar_cases import (
    case_law_row_details,
    choices_to_ask,
    find_scholar_for_item,
    new_scholar_request,
    readings_to_ask,
    scholar_citation_case_law_cite,
    scholar_follow_up,
    scholar_gave_up,
    scholar_item_from_blocks,
    SCHOLAR_MATCH_THRESHOLD,
    scholar_named_hit,
    scholar_result_cite,
    take_page_mates,
)
from source_texts import (
    CasePdfTextSource,
    cl_text_record,
    decided_before_1900,
    download_scan_ahead,
    fallback_decision_year,
    item_case_law_key,
    scholar_decision_year,
    slip_text_source,
)
from typed_citations import (
    case_name_and_year,
    citation_line_year,
    citation_link_name,
    parse_citation_line,
    parse_statute_query,
)
import rtf_output
from latex_output import (
    compile_latex,
    dump_export_paragraphs,
    ExpPara,
    find_latex_engine,
    FN_BODY_MARK_RE,
    latex_escape,
    latex_footnote_body,
    latex_paragraphs,
    LATEX_PREAMBLE,
    section_body_ranges,
    strip_note_marker,
    tk_ix,
)
from rtf_output import (
    dump_statute_rtf,
    flip_quotes,
    flip_rtf_quotes,
    opinion_rtf_from_blocks,
    parenthetical_plain,
    parenthetical_rtf,
    QUOTE_CLOSE,
    QUOTE_OPEN,
    rtf_escape,
    RTF_HEADER,
)
import case_text
import us_reports_cites
from bylines import (
    byline_writers,
    fix_name_case,
    IN_CHAMBERS_BYLINE_RE,
    IN_CHAMBERS_HEADING_RE,
    joint_writers,
    JUSTICE_BYLINE_RE,
)
from case_text import (
    assemble_case_text,
    strip_html,
)
from front_matter import (
    front_matter_section_label,
)
from text_links import (
    federal_constitution_only,
    federal_constitution_only_pages,
    id_pin_in_range,
    parsed_opinion,
    recap_citation_ranges,
    scan_opinion_links_ahead,
    scholar_anchors,
    special_citation_ranges,
    text_indexes,
    text_opinion_link_ranges,
)
from us_reports_cites import (
    ejectment_usage_form,
    us_reports_cite_via_courtlistener,
)
import case_law_files
import load_watch
import pdf_fetch
import us_reports_scans
import web_session
from case_law_files import (
    case_law_case_containing_page,
    case_law_json_case,
    case_law_json_for_pdf_url,
    case_law_pdf_for_json_url,
    CaseLawPdfChoice,
    cites_led_by,
    match_page_opinion,
    orders_only,
    PAGE_INSIDE_CASE_BEFORE,
    settled_choice,
    static_case_law_url,
)
from load_watch import (
    in_parallel,
    load_bytes,
    load_given_up,
    load_step,
    reporting_to,
    ui_first,
    yield_to_ui,
)
from pdf_fetch import (
    is_courtlistener_url,
    normalize_pdf_bytes,
    resolve_step_text,
    shared_pdf_answer,
    shared_pdf_bytes,
)
from us_reports_scans import (
    LOC_PREFERRED_MAX,
    us_reports_page_choice,
)
from case_matching import (
    cite_state,
    is_the_named_case,
    NAME_MATCH_MIN,
    name_match_score,
    state_court_cite,
)
from case_search import (
    answers_to_name,
    cases_by_another_name,
    cl_item_for_citation,
    cl_item_for_name,
    cl_name_search,
)
from court_hints import (
    scholar_court_id,
    scholar_header_court,
    scholar_source_year,
    scholar_trial_court,
    SCOTUS_COURT_ID,
)
from search_ranking import (
    courtlistener_main_opinion,
    courtlistener_result_snippet,
    courtlistener_search_pages,
    main_view_scotus_order,
    page_decided_on,
    supreme_court_writing_urls,
)
import app_settings
from app_settings import (
    COPY_MODE_LABELS,
    COPY_MODES,
    DEFAULT_COPY_MODE,
    default_spotlight_hotkey,
    display_hotkey,
    load_config,
    load_copy_mode,
    load_copy_preview,
    load_saved_spotlight_hotkey,
    load_saved_token,
    next_copy_mode,
    OUTPUT_MARGIN_CHOICES,
    output_margins,
    OUTPUT_MARGINS_DEFAULT,
    save_config,
    save_copy_mode,
    save_copy_preview,
    save_output_margins,
    save_spotlight_hotkey,
    save_token,
    save_token_prompt_suppressed,
    token_prompt_suppressed,
)
import cite_forms
from cite_forms import (
    bluebook_display_name,
    bluebook_reporter_spelling,
    citation_search_variants,
    CITE_PARSE_RE,
    cluster_citations_to_strings,
    court_for_paren,
    court_result_label,
    decision_date_paren,
    fed_appx_cite,
    FED_APPX_RE,
    FED_CAS_CITE_RE,
    is_paginable_cite,
    item_is_fed_appx,
    link_cite,
    nominative_display_cite,
    nominative_display_component_keys,
    NONSTANDARD_CITE_RE,
    normalized_us_cite,
    official_series_cites,
    pick_citation,
    REGIONAL_REPORTER_RE,
    respace_reporter_in_cite,
    scholar_lacks,
    scholar_parallel_cites,
    SCOTUS_REPORTERS,
    SCT_CITE_RE,
    TITLE_CITE_RANK,
    US_CITE_RE,
    wisconsin_display_cite,
)
from reading_cache import (
    as_float,
    blocks_from_json,
    blocks_to_json,
    bookmark_pdf_delete,
    bookmark_pdf_path,
    bookmark_pdf_read,
    bookmark_pdf_save,
    brief_cache_entries,
    brief_cache_read,
    brief_cache_record,
    json_ready,
    parts_from_json,
    parts_to_json,
    SavedStatuteDoc,
)
import slip_opinion
import opinion_location
from pdf_pages import (
    pdf_link_page_index,
    pdf_page_total,
    strip_preliminary_print_cover,
)
from pdf_text import (
    citation_links_from_visible_pdf_text,
    extract_pdf_text_and_style,
)
from citations import (
    TEXT_CITE_RE as _TEXT_CITE_RE,
    NOMINATIVE_PARALLEL_RE as _NOMINATIVE_PARALLEL_RE,
    US_NOMINATIVE_PARALLEL_RE as _US_NOMINATIVE_PARALLEL_RE,
    NOMINATIVE_CITE_RE as _NOMINATIVE_TEXT_CITE_RE,
    cite_for_era as _cite_for_era,
    EARLY_FED_CITE_RE as _EARLY_FED_CITE_RE,
    early_fed_cite_text as _early_fed_cite_text,
    SHORT_CITE_RE as _SHORT_CITE_RE,
    ID_CITE_RE as _ID_CITE_RE,
    join_note_pin as _join_note_pin,
    note_pin_after_page as _note_pin_after_page,
    pin_after as _pin_after,
    pin_display as _pin_display,
    split_note_pin as _split_note_pin,
    reporter_key as _canonical_reporter_key,
    case_match_text as _case_match_text,
    scan_text as _scan_text,
    docket_numbers_in as _docket_numbers_in,
)
from court_catalog import (
    CIRCUIT_COURTS as _CIRCUIT_COURTS,
    COURT_BLUEBOOK as _COURT_BLUEBOOK,
    all_court_ids as _all_court_ids,
    state_of_court as _state_of_court,
)


# ---------------------------------------------------------------------------
# Brief cache: PDFs opened in the brief viewer are kept for 30 days from the
# last time they were opened (each open restarts the clock) and listed in the
# Brief ▸ Recent Briefs menu for one-click reopening.
# ---------------------------------------------------------------------------


# ---------------------------------------------------------------------------
# Bookmarks: a persistent, most-recently-accessed-first list of saved
# cases/statutes/rules, shown in the "Bookmarks" menu every reader carries and
# offered on each tab's right-click menu.  Bookmarking also stores a *local
# copy* of the document so the bookmark reopens offline (no refetch): opinion
# HTML / serialized opinion blocks for cases, the parsed section stream for
# statutes and rules, and the PDF bytes (in ``BOOKMARK_CACHE_DIR``) for
# scanned-PDF cases.
# ---------------------------------------------------------------------------


class _CitedScanBookmark:
    """What bookmarks a case's scan in the window a citation opened it in
    (see CourtListenerGUI._show_cited_case_pdf) while the pages are showing —
    the text side has the opinion's own bookmark.  The scan is saved beside
    the bookmark, so it reopens offline, in the same kind of window, with
    its text looked for behind it again."""

    def __init__(self, app, named: dict) -> None:
        self._app = app
        self._named = named

    def _label(self) -> str:
        """What the window is called now — the case in Bluebook form, once
        its text has said what that is."""
        named = self._named
        window = named.get("window")
        try:
            title = window.current_title() if window is not None else ""
        except (AttributeError, tk.TclError):
            title = ""
        name, cite = str(named.get("name") or ""), str(named.get("cite") or "")
        fallback = f"{name} — {cite}" if name and cite else (cite or name)
        return re.sub(r"\s+", " ", title or fallback).strip()

    def _bookmark_descriptor(self) -> Optional[dict]:
        named = self._named
        url = str(named.get("url") or "")
        if self._app is None or not url:
            return None
        label = self._label() or url
        start = named.get("start_page")
        cl_item = named.get("cl_item")
        return {
            "key": f"pdf:{url}",
            "label": label,
            "noun": "case",
            "payload": {
                "type": "cited", "url": url, "title": label,
                "cite": str(named.get("cite") or ""),
                "name": str(named.get("name") or ""),
                "cl_item": dict(cl_item) if isinstance(cl_item, dict) else {},
                "decided": str(named.get("decided") or ""),
                "writing": str(named.get("writing") or "merits"),
                "start_page": start if isinstance(start, int) else None,
            },
        }

    def _toggle_bookmark(self) -> None:
        app = self._app
        if app is None or not hasattr(app, "is_bookmarked"):
            return
        desc = self._bookmark_descriptor()
        if not desc:
            return
        url = desc["payload"]["url"]
        if app.is_bookmarked(desc["key"]):
            app.remove_bookmark(desc["key"])
            bookmark_pdf_delete(url)   # drop the saved local copy
        else:
            bookmark_pdf_save(url, self._named.get("data"))  # a local copy
            app.add_bookmark(desc)


def _verify_token(token: str) -> Optional[str]:
    """Try *token* against the API.  Returns ``None`` when it works, otherwise
    a one-line explanation fit for a dialog.  Called on a worker thread: the
    courts endpoint is the cheapest authenticated call CourtListener has."""
    try:
        CourtListenerClient(api_token=token, timeout=15).list_courts(page_size=1)
        return None
    except CourtListenerError as exc:
        if exc.status_code in (401, 403):
            return "CourtListener rejected that token — check for a typo."
        return f"CourtListener returned HTTP {exc.status_code}."
    except Exception:
        return "Couldn't reach CourtListener to check the token."


try:
    from google_scholar import (
        SCHOLAR_ROUTE_NAMES as _SCHOLAR_ROUTE_NAMES,
        SCHOLAR_ROUTES as _SCHOLAR_ROUTES,
        GoogleScholarFetcher,
        blocks_to_text,
        educate_quotes,
        fix_title_comma,
        is_how_cited_url as _is_how_cited_url,
        parse_opinion_blocks,
        segment_blocks,
        signed_by as _writing_signed_by,
        text_similarity,
    )

    _SCHOLAR_AVAILABLE = True
except ImportError:
    _SCHOLAR_AVAILABLE = False

    def educate_quotes(text: str) -> str:  # graceful degradation
        return text

    def fix_title_comma(text: str) -> str:  # graceful degradation
        return text

    def _is_how_cited_url(url: str) -> bool:  # graceful degradation
        return "scholar_case?" in (url or "") and "about=" in (url or "")

    def _writing_signed_by(blocks, start=0, end=None) -> str:  # degradation
        return ""

    _SCHOLAR_ROUTES = ()
    _SCHOLAR_ROUTE_NAMES = {}


def _scholar_route_settings() -> tuple[list, set]:
    """The reader's order of the browsers Google Scholar is fetched through
    (Settings ▸ Google Scholar Browsers…), and those turned off."""
    cfg = load_config()
    order = [r for r in cfg.get("scholar_route_order") or ()
             if r in _SCHOLAR_ROUTES]
    order += [r for r in _SCHOLAR_ROUTES if r not in order]
    off = cfg.get("scholar_routes_off")
    if isinstance(off, list):
        off = {r for r in off if r in _SCHOLAR_ROUTES}
    else:
        # The one setting this replaced: the built-in browser on or off.
        off = ({"builtin"} if cfg.get("scholar_background_browser") is False
               else set())
    return order, off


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


#: How long Google Scholar's text is waited for before a lesser text —
#: static.case.law's report, CourtListener's transcription — opens in its
#: place, when no scan has come either (see _CaseOpenRace).
_SCHOLAR_GRACE_S = 10.0
#: …and for a case decided before 1900 that Scholar has failed before: one
#: try, and this long.
_SCHOLAR_QUICK_GRACE_S = 3.0
#: How long before Scholar's head start runs out the lesser texts are sent
#: for.  Not at once: they are wanted only when Scholar fails or is slow, and
#: reading them is work enough to slow the scan and the window opening.
_LESSER_TEXT_LEAD_S = 4.0


class _CaseOpenRace:
    """Every source of one case asked at once, and the first good answer
    opened — how a case opens from Spotlight (a typed citation, a result
    clicked) and from the main window's results.

    Four lanes set out together the moment the case is asked for:

      * ``scan``    — the printed report: open_cited_case_pdf's own lookup,
        reporting here (official U.S. Reports, static.case.law, CourtListener's
        stored copy);
      * ``scholar`` — Google Scholar's text;
      * ``caselaw`` — static.case.law's text of the printed report;
      * ``cl``      — CourtListener's text.

    The scan and Scholar's text are equals: whichever arrives first is what
    the case opens on, and the other is handed to that window when it comes —
    the text behind a scan's T, the pages behind a text's P.  The lesser texts
    are usually worse than Scholar's, so one opens only once Scholar has come
    back empty or had its head start (``GRACE_S``), and no scan has come
    either: static.case.law's before CourtListener's.  They are sent for only
    then, or ``LESSER_LEAD_S`` before the head start runs out — reading them
    would only slow the rest.  A case decided before 1900 that Scholar has
    missed before gets one try and a short head start (``QUICK_GRACE_S``).
    When nothing comes of any of it, ``on_nothing`` runs — the caller's own
    further tries, which end in a question or a "not found".

    ``prefer_scan``: a citation followed out of a document — read as printed,
    so its scan is what opens wherever there is one, and a text only once the
    scan lookup has come to nothing.  The text lanes still set out at the
    click, so the text behind T is ready sooner, and a case with no scan
    opens on its text without waiting for the scan lookup and then for the
    text in turn.

    CourtListener's record of the case is looked up once, for every lane that
    wants it (``cl_item``); a citation that names its U.S. Reports volume and
    comes with the case's name finds its official scan without waiting for it
    (``official_scan``).  Lanes run on worker threads and report here; every
    decision is made on the Tk thread, so no two can cross."""

    LANES = ("scan", "scholar", "caselaw", "cl")
    GRACE_S = _SCHOLAR_GRACE_S
    QUICK_GRACE_S = _SCHOLAR_QUICK_GRACE_S
    LESSER_LEAD_S = _LESSER_TEXT_LEAD_S

    def __init__(self, app, parent, *, cite: str, name: str = "",
                 pin: str = "", year: str = "", client=None, fetcher=None,
                 watch=None, status=None, action=("cite", ""),
                 snippet: str = "", scholar_url: str = "",
                 item: "Optional[dict]" = None, on_nothing=None,
                 prefer_scan: bool = False) -> None:
        self.app = app
        self.prefer_scan = prefer_scan
        self.parent = parent
        self.cite = cite
        self.name = name
        self.pin = pin
        self.year = str(year or "").strip()[:4]
        self.client = client
        self.fetcher = fetcher
        self.watch = watch
        self.status = status or (lambda _text: None)
        self.action = action
        self.snippet = snippet
        self.scholar_url = scholar_url
        self.known_item = dict(item) if item else None
        self.on_nothing = on_nothing
        self.t0 = time.monotonic()
        self._lock = threading.Lock()
        self._state = {lane: "pending" for lane in self.LANES}
        self._value: dict = {lane: None for lane in self.LANES}
        self._settled = {lane: threading.Event() for lane in self.LANES}
        # What the case opened on, once it has: a lane's name; or "asked"
        # (the reader is choosing among a page's cases), "refused",
        # "nothing", "cancelled".
        self.view: Optional[str] = None
        # The text window, when a text opened first; what of the other lanes
        # has been handed to it.
        self.reader = None
        self._scan_handed = False
        self._scholar_handed = False
        # An old case Scholar has missed before (see _run_scholar).
        self.quick = False
        # The scan lookup's word that several cases begin at the citation and
        # nothing says which: nothing lesser opens in its place.
        self.refusal = ""
        self.scholar_mates: list = []
        self.scholar_retry_url = ""
        self._cl_lock = threading.Lock()
        self._cl_started = False
        self._cl_ready = threading.Event()
        self._cl_value: Optional[dict] = None
        self._cl_text_started = False
        self._lesser_started = False
        # What Scholar's lane leaves for the record of its misses (see
        # _remember_miss): the citations asked by, whether it had missed them
        # before, and whether it answered it has no copy.
        self._scholar_asked: list = []
        self._missed_before: Optional[str] = None
        self._scholar_absent = False

    # --- starting -------------------------------------------------------------

    def start(self) -> None:
        """Set Scholar's lane going beside the scan lookup the caller runs,
        and the scan the citation names downloading; the lesser texts follow
        when they may be wanted (Tk thread)."""
        self._log("asked for " + ", ".join(p for p in (self.name, self.cite)
                                           if p))
        # The reader asked for the case: a new request of Scholar's browsers.
        new_scholar_request(self.fetcher)
        threading.Thread(target=self._speculate, daemon=True).start()
        threading.Thread(target=self._lane,
                         args=("scholar", self._run_scholar),
                         daemon=True).start()
        try:
            root = self.app.root
            root.after(1000, self._cl_text_due)
            root.after(int(max(0.0, self.GRACE_S - self.LESSER_LEAD_S)
                           * 1000), self._lesser_due)
            for seconds in (self.QUICK_GRACE_S, self.GRACE_S):
                root.after(int(seconds * 1000) + 20, self._decide)
        except (AttributeError, RuntimeError, tk.TclError):
            pass

    def _cl_text_due(self) -> None:
        if self.view in (None, "scan") and not (self.watch and self.watch.cancelled):
            with self._lock:
                waiting = self._state["scholar"] == "pending"
            if waiting:
                self._start_cl_text()

    def _start_cl_text(self) -> None:
        with self._lock:
            if self._cl_text_started:
                return
            self._cl_text_started = True
        threading.Thread(target=self._lane, args=("cl", self._run_cl),
                         daemon=True).start()

    def _lesser_due(self) -> None:
        """Scholar's head start is nearly over: send for the lesser texts,
        if there is still a case to open (Tk thread)."""
        with self._lock:
            waiting = self._state["scholar"] == "pending"
        if waiting and self.view is None:
            self._start_lesser()

    def _start_lesser(self) -> None:
        """Send for static.case.law's text and CourtListener's — once."""
        with self._lock:
            if self._lesser_started:
                return
            self._lesser_started = True
        self._log("sending for the lesser texts")
        self._start_cl_text()
        threading.Thread(target=self._lane, args=("caselaw", self._run_caselaw),
                         daemon=True).start()

    def _log(self, text: str) -> None:
        print(f"[race] {time.monotonic() - self.t0:5.2f}s {self.cite}: {text}")

    def _us_cite(self) -> str:
        """The case's U.S. Reports cite, read off the citation itself — an
        early reporter's by its U.S. volume ("1 Cranch 137" is 5 U.S. 137)."""
        for cite in (self.cite,
                     *case_law_files.official_series_for(self.cite, self.name, self.year)):
            us = normalized_us_cite(cite)
            if us:
                return us
        return ""

    def _speculate(self) -> None:
        """Download the scan the citation itself names, ahead of the lookup
        that will ask for it (see shared_pdf_bytes): the lookup's check that
        the file is there, and its download of it, then wait on this one
        instead of starting their own.  Only the source that would be chosen
        — the Library of Congress's copy through LOC_PREFERRED_MAX, GovInfo's
        after — and, for any other reporter, static.case.law's."""
        with reporting_to(self.watch):
            url = download_scan_ahead(
                self.cite, self.name, self.year, client=self.client,
                stop=lambda: (self.watch is not None
                              and self.watch.cancelled))
            if url:
                self._log(f"downloaded ahead: {url}")

    # --- lanes ------------------------------------------------------------------

    def _lane(self, lane: str, run) -> None:
        with reporting_to(self.watch):
            try:
                ok, value = run()
            except Exception as exc:
                print(f"[race] the {lane} lane failed: {exc}")
                ok, value = False, None
            if lane == "scholar" and not ok:
                self._start_lesser()        # wanted now, if anything is
            self._settle(lane, ok, value)
            if lane == "scholar":
                self._remember_miss(ok)

    def _settle(self, lane: str, ok: bool, value=None) -> None:
        with self._lock:
            if self._state[lane] != "pending":
                return
            self._state[lane] = "ok" if ok else "failed"
            self._value[lane] = value if ok else None
        self._settled[lane].set()
        self._log(f"{lane} {'arrived' if ok else 'came to nothing'}")
        try:
            self.app._post_root(self._decide)
        except (AttributeError, RuntimeError, tk.TclError):
            pass

    def wait(self, lane: str, timeout: "Optional[float]" = None):
        """What *lane* brought, once it has answered — None if nothing
        (any worker thread; never the Tk thread)."""
        self._settled[lane].wait(timeout)
        with self._lock:
            return self._value[lane] if self._state[lane] == "ok" else None

    def cl_item(self) -> dict:
        """CourtListener's record of the case — looked up once, by whichever
        lane asks first, and waited for by the rest (any worker thread).  A
        search result already in hand is used as it is."""
        with self._cl_lock:
            mine = not self._cl_started
            self._cl_started = True
        if mine:
            try:
                item = self.app._cited_case_pdf_item(
                    self.client, self.cite, self.name, known=self.known_item,
                    year=self.year)
            except Exception as exc:
                print(f"[race] looking the case up on CourtListener "
                      f"failed: {exc}")
                item = {"citation": [self.cite], "caseName": self.name}
            self._cl_value = item
            self._cl_ready.set()
        else:
            self._cl_ready.wait(60)
        return self._copy(self._cl_value)

    def _cl_item_now(self) -> "Optional[dict]":
        """CourtListener's record if it has come, without waiting."""
        return self._copy(self._cl_value) if self._cl_ready.is_set() else None

    @staticmethod
    def _copy(item: "Optional[dict]") -> dict:
        item = dict(item or {})
        item["citation"] = list(item.get("citation") or [])
        return item

    def official_scan(self) -> "Optional[tuple[dict, str]]":
        """The official scan, found by the U.S. Reports cite in hand before
        CourtListener has been asked anything: ``(item, url)``, or None.
        Only for a citation that came with the case's name, which is what
        picks the opinion when two begin on the page (scan lane)."""
        us = self._us_cite()
        if not (us and self.name):
            return None
        item = {"citation": list(dict.fromkeys([self.cite, us])),
                "caseName": self.name, "court_id": SCOTUS_COURT_ID,
                "_us_reports_cite": us, "_official_only": True}
        url = self.app._resolve_pdf_url(self.client, item)
        item.pop("_official_only", None)
        if not url:
            return None
        self._log(f"the official scan, CourtListener unasked: {url}")
        return item, url

    def case_law_scan(self) -> "Optional[tuple[dict, str]]":
        """static.case.law's scan of the reporter the citation names, found
        before CourtListener has been asked anything — its record and the
        case's parallel citations took one to three seconds, and the scan of
        the very pages cited needs neither: ``(item, url)``, or None.

        A state or federal reporter's only (the Supreme Court's are the
        official reports, see official_scan), only with the case's name, and
        only a scan that settles which case it is: several beginning on the
        page go the long way, which knows whether to ask.  The case's other
        reporters' scans are not looked for here; a text window shown first
        fills its PDF menu with them afterwards (receive_race_scan)."""
        m = CITE_PARSE_RE.match(self.cite or "")
        if (not self.name or not m or self._us_cite()
                or m.group(2).strip() in SCOTUS_REPORTERS
                or FED_APPX_RE.search(self.cite)):
            return None
        cites = list(dict.fromkeys(
            [self.cite, *case_law_files.official_series_for(self.cite, self.name,
                                              self.year)]))
        choices = case_law_files.case_law_pdf_choices_for_cites(cites,
                                                  expected_name=self.name)
        if not choices:
            return None
        choice = settled_choice(choices)
        if choice.pick:
            return None
        self._log(f"static.case.law's scan, CourtListener unasked: "
                  f"{choice.url}")
        return ({"citation": cites, "caseName": self.name,
                 "_case_law_pdf_choices": choices,
                 "_other_reporters_unasked": True}, choice.url)

    def use_us_cite(self, item: dict) -> None:
        """Have the scan lookup try the U.S. Reports cite it already holds
        before gathering more from CourtListener (see _resolve_pdf_url)."""
        us = self._us_cite() or next(
            (u for u in map(normalized_us_cite,
                            map(str, item.get("citation") or ())) if u), "")
        if us:
            item.setdefault("_us_reports_cite", us)

    def _scholar_cites(self) -> list:
        """The forms of the citation Scholar is asked by — none for a volume
        or a docket number, and none for a lower federal court's decision
        older than Scholar's copies of them (see scholar_lacks; as
        _warm_case_text)."""
        paged = bool(re.match(r"\d+\s+\D.*?\s\d+\s*$", self.cite or ""))
        if not paged or scholar_lacks(self.cite, self.year):
            return []
        return list(citation_search_variants(self.cite))

    def _case_facts(self) -> tuple:
        """The case's citations, year and state — what a Scholar hit found by
        its name alone must agree with (see scholar_named_hit)."""
        target = self.cl_item()
        cites = [self.cite, *case_law_files.official_series_for(self.cite, self.name,
                                                  self.year),
                 *[str(c) for c in target.get("citation") or []]]
        year = self.year or str(target.get("dateFiled")
                                or target.get("date_filed") or "")[:4]
        state = next((s for s in map(cite_state, cites) if s), "")
        return cites, year, state

    def _known_year(self) -> str:
        """The year the case was decided, from whatever has said so."""
        if self.year:
            return self.year
        _name, year = case_name_and_year(self.cl_item(), "")
        if year:
            return year
        source = self.wait("caselaw", timeout=10)
        filed = str(((source.item if source is not None else None) or {})
                    .get("dateFiled") or "")
        return filed[:4] if filed[:4].isdigit() else ""

    def _run_scholar(self) -> tuple:
        fetcher = self.fetcher
        if fetcher is None:
            return False, None
        cites = self._scholar_cites()
        missed = None
        if cites and hasattr(fetcher, "missed_before"):
            missed = fetcher.missed_before(cites)
        self._scholar_asked = cites
        self._missed_before = missed
        if missed is not None and decided_before_1900(
                self.year or missed,
                [*cites, *case_law_files.official_series_for(self.cite, self.name,
                                               self.year)]):
            self.quick = True
            self._log(f"decided before 1900 and missed by Scholar before: "
                      f"one try, {self.QUICK_GRACE_S:g}s")
            self._start_lesser()
        # The opinion page may follow the search that finds it after a
        # second, not the usual three or more — once (see grant_quick_hop).
        grant = getattr(fetcher, "grant_quick_hop", None)
        if callable(grant):
            grant()
        result = None
        absent = False
        if self.scholar_url:
            result = fetcher.fetch_by_url(self.scholar_url)
            absent = not result and fetcher.last_fetch_absent()
        elif cites:
            name, year = self.name, self.year
            if not name:
                # Several cases can begin on a page; with no name typed,
                # CourtListener's record says which one is meant.
                name, year = case_name_and_year(self.cl_item(), "")
                year = self.year or year
            lookups = cites[:1] if self.quick else cites
            for lookup in lookups:
                result = fetcher.fetch_by_citation(
                    lookup, case_name=name, year=year)
                self.scholar_mates = take_page_mates(fetcher)
                if result or self.scholar_mates:
                    break
                absent = absent or fetcher.last_fetch_absent()
            if not (result or self.scholar_mates):
                try:
                    self.scholar_retry_url = (
                        fetcher.take_post_search_failure() or "")
                except Exception:
                    self.scholar_retry_url = ""
            if (not (result or self.scholar_mates or self.scholar_retry_url
                     or self.quick) and self.name):
                # The search by name and citation together that a typed
                # citation with no scan anywhere has always gone on to — two
                # more requests, so only once the scan has come to nothing.
                # The lesser texts may be wanted by then.
                self._start_lesser()
                self._settled["scan"].wait(self.GRACE_S * 3)
                with self._lock:
                    no_scan = self._state["scan"] == "failed"
                for lookup in lookups if no_scan else ():
                    result = scholar_named_hit(
                        fetcher, self.name, lookup, self.year,
                        self._case_facts)
                    if result:
                        break
        self._scholar_absent = absent and not result
        return bool(result), result

    def _remember_miss(self, found: bool) -> None:
        """Keep Scholar's record of the cases it has no copy of up to date
        (see GoogleScholarFetcher.note_miss) — after the lane has reported,
        as the year the miss is kept with may take a moment to learn."""
        fetcher, cites = self.fetcher, self._scholar_asked
        if fetcher is None or not cites:
            return
        try:
            if found and self._missed_before is not None:
                fetcher.forget_miss(cites)
            elif not found and self._scholar_absent:
                fetcher.note_miss(cites, self._known_year())
        except Exception as exc:
            print(f"[race] keeping Scholar's misses failed: {exc}")

    def _run_caselaw(self) -> tuple:
        if not self.cite or FED_APPX_RE.search(self.cite):
            return False, None
        source = source_texts.case_law_text_source(
            [self.cite], self.name, self.year,
            prefer=self.cite)
        return source is not None, source

    def _run_cl(self) -> tuple:
        if self.client is None:
            return False, None
        item = self.cl_item()
        if not (item.get("cluster_id") or item.get("id")):
            return False, None
        source = source_texts.courtlistener_text_source(
            self.client, [], self.name,
            item=item)
        return source is not None, source

    def case_law_for_scan(self, scan_url: str) -> "Optional[CasePdfTextSource]":
        """static.case.law's text as its lane read it, if that is the text of
        the very file the scan on screen is — so it is not read twice; None
        otherwise (see source_texts.case_law_text_for_scan).  Waits for the
        lane, when it is under way and the scan is static.case.law's own
        (worker thread)."""
        json_url = case_law_json_for_pdf_url(scan_url or "")
        if json_url and self._lesser_started:
            self._settled["caselaw"].wait(15)
        with self._lock:
            source = (self._value["caselaw"]
                      if self._state["caselaw"] == "ok" else None)
        if json_url and source is not None and source.source_url == json_url:
            return source
        return None

    # --- the scan lookup's reports ---------------------------------------------

    def scan_found(self, data: bytes, url: str, meta, item: dict,
                   shown_name: str) -> None:
        """The scan is in hand (scan lane)."""
        self._settle("scan", True, (data, url, meta, item, shown_name))

    def scan_missing(self, reason: str = "") -> None:
        """No scan could be found (any thread)."""
        if reason:
            self._log(f"no scan: {reason}")
        self._settle("scan", False)

    def scan_refused(self, message: str) -> None:
        """Several cases begin at the citation and nothing says which: the
        scan lookup will not guess, and no lesser text may either (Tk)."""
        self.refusal = message
        self._settle("scan", False)

    def may_ask(self) -> bool:
        """Whether the scan lookup may ask the reader which of a page's cases
        is meant — only while nothing has opened; the case is then theirs to
        choose, and nothing else opens (Tk thread)."""
        if self.view is not None:
            return False
        self.view = "asked"
        self._log("the reader is asked which of the page's cases")
        return True

    # --- deciding, on the Tk thread --------------------------------------------

    def _decide(self) -> None:
        """Open what there is to open, now that a lane has answered or a head
        start has run out — or hand it to what has opened already."""
        if self.view is not None:
            if self.view in ("scholar", "caselaw", "cl"):
                self._hand_over()
            return
        if self.watch is not None and self.watch.cancelled:
            self.view = "cancelled"
            return
        with self._lock:
            state = dict(self._state)
        if state["scan"] == "ok":
            self._open_scan()
            return
        if self.prefer_scan and state["scan"] == "pending":
            return                  # the scan, wherever there is one
        if state["scholar"] == "ok":
            self._open_text("scholar")
            return
        if self.refusal:
            if state["scholar"] == "failed":
                self._refuse()
            return
        grace = self.QUICK_GRACE_S if self.quick else self.GRACE_S
        late = time.monotonic() - self.t0 >= grace
        if not ((late or state["scholar"] == "failed")
                and (late or state["scan"] == "failed")):
            return
        for lane in ("caselaw", "cl"):
            if state[lane] == "ok":
                self._open_text(lane)
                return
            if state[lane] == "pending":
                return
        if "pending" in (state["scan"], state["scholar"]):
            return
        self._open_nothing()

    def _open_scan(self) -> None:
        self.view = "scan"
        data, url, meta, item, shown_name = self._value["scan"]
        self._log("opens on the scan")
        self.app._show_cited_case_pdf(
            self.parent, data, url, self.cite, self.pin, shown_name,
            self.action, self.snippet, self.status, cl_item=item,
            watch=self.watch, page_meta=meta, race=self)

    def _open_text(self, lane: str) -> None:
        """Open the case on *lane*'s text, in the window the load's status
        window stood in (see LoadWatch.to_text) — the scan, if it is still
        coming, to follow behind its P."""
        self.view = lane
        value = self._value[lane]
        with self._lock:
            scan_pending = self._state["scan"] == "pending"
        if self.watch is not None:
            self.watch.to_text("Opening the text…")
        win = None
        try:
            if lane == "scholar":
                url, html = value
                item = self._cl_item_now()
                win = _ScholarTextWindow(
                    self.parent, self.app, url, html,
                    item=item if item and (item.get("cluster_id")
                                           or item.get("id")) else None,
                    scan_pending=scan_pending)
            else:
                win = _ScholarTextWindow(
                    self.parent, self.app, "", "", item=dict(value.item),
                    cl_text=value.text, cl_parts=list(value.parts),
                    cl_blocks=list(value.blocks),
                    primary_source_label=value.source_label,
                    primary_source_url=value.source_url,
                    primary_source_kind=value.kind,
                    scan_pending=scan_pending)
        except tk.TclError:
            win = None
        finally:
            if self.watch is not None:
                self.watch.finish()
        self.reader = win
        # A scan lookup over before the window opened left it to look for
        # the pages itself, as a text window always has.
        self._scan_handed = not scan_pending
        self._log(f"opens on the {lane} text")
        if win is None:
            return
        if self.pin:
            try:
                win.jump_to_cite_page(self.cite, self.pin)
            except tk.TclError:
                pass
        self._hand_over()

    def _hand_over(self) -> None:
        """Give the text window what has come since it opened: the scan (or
        word that there is none), and Scholar's text behind a lesser one."""
        win = self.reader
        if win is None:
            return
        with self._lock:
            state = dict(self._state)
        try:
            if not self._scan_handed and state["scan"] != "pending":
                self._scan_handed = True
                if state["scan"] == "ok":
                    data, url, meta, item, _shown = self._value["scan"]
                    win.receive_race_scan(data, url, meta, item)
                else:
                    win.race_scan_missing()
            if (self.view != "scholar" and not self._scholar_handed
                    and state["scholar"] != "pending"):
                self._scholar_handed = True
                if state["scholar"] == "ok":
                    url, html = self._value["scholar"]
                    win._attach_scholar_version(
                        url, html, "Google Scholar's text has arrived")
                elif self.scholar_retry_url:
                    win._retry_scholar_link(self.cite, self.pin,
                                            self.scholar_retry_url)
        except tk.TclError:
            pass

    def _refuse(self) -> None:
        self.view = "refused"
        self.status(self.refusal)
        if self.watch is not None:
            self.watch.fail(self.refusal)

    def _open_nothing(self) -> None:
        """No lane found anything: Scholar's question which case is meant,
        or the caller's own further tries."""
        self.view = "nothing"
        self._log("nothing from any source")
        watch = self.watch
        if self.scholar_mates and self.fetcher is not None:
            if watch is not None:
                watch.finish()
            self.app._ask_which_scholar_case(
                self.parent, self.cite, self.pin, self.scholar_mates,
                self.fetcher, self.client)
            return
        if self.on_nothing is None:
            if watch is not None:
                watch.fail("No scan or text of it could be found.")
            return
        if watch is not None:
            watch.to_text("Nothing found yet — looking further…")
        try:
            self.on_nothing()
        except tk.TclError:
            pass
        if watch is not None and not watch.claimed:
            watch.finish()


try:
    from pynput import keyboard as _pynput_keyboard

    _HOTKEY_AVAILABLE = True
except ImportError:
    _HOTKEY_AVAILABLE = False


def _stdin_is_tty() -> bool:
    """True when an interactive terminal is attached, so we can read the
    's' (show window) and 'q' (quit) commands the background process offers."""
    try:
        return bool(sys.stdin) and sys.stdin.isatty()
    except Exception:
        return False


def _mac_activate_app(allow_osascript: bool = True) -> bool:
    """Bring this Python process to the foreground on macOS.

    Tk's ``focus_force`` moves focus only between this app's own windows;
    when the spotlight hotkey fires while another application is frontmost,
    macOS keeps sending keystrokes to that application until ours is
    activated.  An app may always activate *itself*, so no extra privacy
    permission is needed for the AppKit path.  pynput's macOS backend
    already depends on PyObjC, so AppKit is normally importable whenever
    the global hotkey works; the osascript fallback (which may prompt for
    Automation permission once) covers the rest."""
    try:
        from AppKit import (
            NSApplicationActivateIgnoringOtherApps,
            NSRunningApplication,
        )
        NSRunningApplication.currentApplication().activateWithOptions_(
            NSApplicationActivateIgnoringOtherApps
        )
        return True
    except Exception:
        pass
    if not allow_osascript:
        return False
    try:
        subprocess.Popen(
            ["osascript", "-e",
             'tell application "System Events" to set frontmost of '
             f"the first process whose unix id is {os.getpid()} to true"],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )
        return True
    except Exception:
        return False


def _recent_scotus_menu_rows(decisions, merits, orders, *,
                             most_opinions: int = 10,
                             most_orders: int = 5) -> "tuple[list, list]":
    """What a History menu lists of *decisions*, *merits* and *orders* (see
    scotus_recent.latest_opinions): ``(opinions, orders)``, newest first, each row the
    case name, the date as printed ("June 30, 2026") and what
    CourtListenerGUI.open_supreme_court_pdf needs to open it.  Only what the
    Court has put a PDF up for can be opened, so only that is listed."""
    import scotus_recent

    def row(name, date, url, *, docket="", decided="", citation="",
            writing="merits") -> dict:
        return {"name": name, "date": date, "url": url, "docket": docket,
                "decided": decided, "citation": citation, "writing": writing}

    # The homepage's decisions, then the Term's opinions of the Court that
    # fill the list out (all of it, when the homepage lists none).
    opinions = [row(d.name, d.date, d.opinion_url, docket=d.docket,
                    decided=scotus_recent.iso_date(d.date))
                for d in decisions if d.opinion_url]
    opinions += [row(m.name, scotus_recent.display_date(m.date),
                     m.opinion_url, docket=m.docket, decided=m.date,
                     citation=m.citation)
                 for m in merits if m.opinion_url]
    on_orders = [row(o.name, scotus_recent.display_date(o.date),
                     o.opinion_url, docket=o.docket, decided=o.date,
                     citation=o.citation, writing="order")
                 for o in orders if o.opinion_url]
    return opinions[:most_opinions], on_orders[:most_orders]


def _recent_scotus_menu_label(name: str, date: str, width: int = 72) -> str:
    """"Trump v. Slaughter — June 29, 2026": a History menu's line for one
    of the Court's opinions, the name shortened, never the date, to keep it
    within *width* — the width the menu's case history is cut to."""
    tail = f" — {date}" if date else ""
    room = max(12, width - len(tail))
    if len(name) > room:
        name = name[:room - 1].rstrip() + "…"
    return name + tail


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

        self._quick_popup: Optional[tk.Toplevel] = None
        self._spotlight_toggle_at = 0.0
        # When the last spotlight toggle was done: a press from before then
        # was made while it was still being carried out (see
        # _drain_hotkey_presses).
        self._spotlight_toggle_done = 0.0
        # Hotkey presses as the listener thread hands them over — the time of
        # each — for the Tk thread to take up (see _on_global_hotkey).
        self._hotkey_presses: "queue.SimpleQueue[float]" = queue.SimpleQueue()
        self._hotkey_poll_started = False
        # Set once a newer GetCases has taken the hotkey over (see
        # _newer_instance_started).
        self._hotkey_yielded = False
        self._step_back_requested = False
        self._hotkey_listener = None
        self._spotlight_hotkey = load_saved_spotlight_hotkey()
        self._root_hidden = False

        # Open document views, so the Bookmarks menu can find the reader
        # behind a window (see _viewer_for_host).
        self._open_case_views: dict[int, dict] = {}
        # Viewers opened by following a citation inside a PDF; they belong to
        # no reader, so the app holds them until they are closed.
        self._cited_pdf_windows: set = set()
        # Every window a document is open in, in the order they opened, for
        # the Window menu to switch between (see register_document_window).
        self._document_windows: list = []

        # Recently viewed cases, most recent first, for the "History ▾"
        # dropdown every case window carries: {"key", "label", "reopen"}.
        # Deduped by key (a re-view moves the case to the front), capped.
        self._case_history: list[dict] = self._load_case_history()
        # The Court's latest opinions and opinions relating to orders, listed
        # at the foot of every History menu (see _add_recent_scotus_to_menu):
        # (opinions, orders) once read, None before; read off the Tk thread.
        self._recent_scotus_rows: "Optional[tuple[list, list]]" = None
        self._recent_scotus_at = 0.0
        self._recent_scotus_loading = False
        # Documents the reader asked for that are still on their way, oldest
        # first (see watch_load and LoadWatch).
        self._load_watches: list = []

        # Bookmarked cases/statutes/rules, for the "Bookmarks" menu and the
        # tab right-click menu.  Each entry keeps a local copy of the document
        # (see _save_bookmarks) so it reopens offline; the menu lists them by
        # most-recent access, not by when they were bookmarked.  The folders
        # the user keeps them in load first: an entry names the folders it is
        # in, and a folder that is gone is no place to be.
        self._bookmark_folders: list[dict] = self._load_bookmark_folders()
        self._bookmarks: list[dict] = self._load_bookmarks()
        # Views of the bookmarks to refresh when they change, and the one
        # Organize Bookmarks window (see show_bookmark_organizer).
        self._bookmark_listeners: list = []
        self._bookmark_organizer = None

        self._build_ui()
        self._setup_global_hotkey()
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
        self.root.after(300, self._prompt_for_token_if_missing)
        self.root.after(2000, self._warm_name_indexes)

    # ------------------------------------------------------------------
    # Case-view history (the "History ▾" dropdown on case windows)
    # ------------------------------------------------------------------

    _CASE_HISTORY_MAX = 15

    def _load_case_history(self) -> list[dict]:
        saved = load_config().get("case_history", [])
        if not isinstance(saved, list):
            return []
        entries: list[dict] = []
        for raw in saved[:self._CASE_HISTORY_MAX]:
            if not isinstance(raw, dict):
                continue
            key = str(raw.get("key") or "").strip()
            label = re.sub(r"\s+", " ", str(raw.get("label") or "")).strip()
            payload = raw.get("payload")
            opener = self._history_opener_from_payload(payload, label)
            if key and label and opener is not None:
                entries.append({
                    "key": key, "label": label, "reopen": opener,
                    "payload": payload,
                })
        return entries

    def _save_case_history(self) -> None:
        data = load_config()
        saved: list[dict] = []
        for entry in self._case_history[:self._CASE_HISTORY_MAX]:
            payload = entry.get("payload")
            if not isinstance(payload, dict):
                continue
            saved.append({
                "key": entry.get("key", ""),
                "label": entry.get("label", ""),
                "payload": json_ready(payload),
            })
        data["case_history"] = saved
        save_config(data)

    def _history_opener_from_payload(self, payload, label: str):
        if not isinstance(payload, dict):
            return None
        kind = payload.get("type")
        if kind == "cl":
            item = dict(payload.get("item") or {})
            prefetch = bool(payload.get("prefetch_pdf", True))
            return lambda: self._open_history_cl(item, label, prefetch)
        if kind == "scholar":
            url = str(payload.get("url") or "").strip()
            if not url:
                return None
            item = dict(payload.get("item") or {})
            cite = str(payload.get("cite") or "").strip()
            prefetch = bool(payload.get("prefetch_pdf", True))
            return lambda: self._open_history_scholar(
                url, item, cite, label, prefetch
            )
        if kind == "pdf":
            url = str(payload.get("url") or "").strip()
            title = str(payload.get("title") or label or url).strip()
            if not url:
                return None
            return lambda: self._open_history_pdf(url, title)
        if kind == "leghist":
            spec = str(payload.get("spec") or "")
            if not spec:
                return None
            return lambda: LegHistPdfWindow(self.root, spec, app=self)
        if kind == "sec":
            spec = str(payload.get("spec") or "")
            if not spec:
                return None
            return lambda: open_links.open_sec(
                self.root, spec, self._status_var.set,
                app=self)
        return None

    def _open_history_cl(
        self, item: dict, label: str, prefetch_pdf: bool = True,
    ) -> None:
        client = self._get_client() if self._token_var.get().strip() else None
        # No token is only a dead end when static.case.law cannot answer
        # either: the reopen below tries the case's citations there first.
        if client is None and not (item or {}).get("citation"):
            self._status_var.set(
                "History needs a CourtListener API token for that case."
            )
            return
        self._status_var.set(f"Opening {label} from history...")

        def run() -> None:
            target = dict(item)
            if client is not None and not (
                    target.get("cluster_id") or target.get("id")):
                cite = pick_citation(target.get("citation", []))
                if cite:
                    found = cl_item_for_citation(client, cite)
                    if found:
                        target = found
            if not (target.get("cluster_id") or target.get("id")
                    or target.get("citation")):
                self._post_root(
                    self._status_var.set,
                    "Could not reopen that history item from CourtListener.",
                )
                return
            self._assemble_and_open_cl(
                target, client, prefetch_pdf, lambda: None,
                search=False,
            )

        threading.Thread(target=run, daemon=True).start()

    def _open_history_scholar(
        self, url: str, item: dict, cite: str, label: str,
        prefetch_pdf: bool = True,
    ) -> None:
        fetcher = self._get_scholar()
        if fetcher is None:
            return
        self._status_var.set(f"Opening {label} from history...")

        def run() -> None:
            absent = False
            try:
                result = fetcher.fetch_by_url(url)
                absent = not result and fetcher.last_fetch_absent()
            except Exception as exc:
                print(f"[history] Scholar reopen failed for {url!r}: {exc}")
                result = None
            if result:
                r_url, html = result
                self._post_root(
                    self._open_scholar_window, r_url, html, item or None,
                    None, "opened from history", prefetch_pdf,
                )
            else:
                item_name = re.sub(
                    r"<[^>]+>", "",
                    str((item or {}).get("caseName")
                        or (item or {}).get("case_name") or ""),
                ).strip()
                self._post_root(
                    self._scholar_case_fallback, url, cite, "", prefetch_pdf,
                    item_name, absent,
                )

        threading.Thread(target=run, daemon=True).start()

    def _open_history_pdf(self, url: str, title: str) -> None:
        self._status_var.set(f"Opening {title} from history...")
        open_case_law_pdf(
            self.root, url, title, self._status_var.set, app=self,
        )

    def record_case_view(
        self, key: str, label: str, reopen, payload: Optional[dict] = None,
    ) -> None:
        """Remember a viewed case for the History dropdowns.  ``key``
        identifies the case (so a re-view moves it to the front instead of
        duplicating it); ``reopen`` is a no-argument callable that shows the
        case again the same way it was shown before."""
        label = re.sub(r"\s+", " ", label or "").strip() or key
        self._case_history = [e for e in self._case_history if e["key"] != key]
        entry = {"key": key, "label": label, "reopen": reopen}
        if payload is not None:
            entry["payload"] = json_ready(payload)
        self._case_history.insert(0, entry)
        del self._case_history[self._CASE_HISTORY_MAX:]
        self._save_case_history()
        # A view is also an access — keep the case's bookmark (if any) at the
        # top of the access-ordered Bookmarks menu.
        self.touch_bookmark(key)

    def retitle_case_view(self, key: str, label: str) -> None:
        """Update a history entry's label in place (e.g. once the Bluebook
        citation has been enriched with the court/year) without promoting it."""
        label = re.sub(r"\s+", " ", label or "").strip()
        if not label:
            return
        self.retitle_bookmark(key, label)
        for e in self._case_history:
            if e["key"] == key:
                e["label"] = label
                self._save_case_history()
                break

    def populate_history_menu(self, menu: tk.Menu) -> None:
        """Fill *menu* with the current case-history entries, and under a
        line at its foot the Court's latest opinions (see
        _add_recent_scotus_to_menu)."""
        try:
            menu.delete(0, "end")
        except tk.TclError:
            return
        if not self._case_history:
            menu.add_command(label="No cases viewed yet", state="disabled")
        for e in self._case_history:
            label = e["label"]
            if len(label) > 72:
                label = label[:69] + "…"
            menu.add_command(label=label, command=e["reopen"])
        self._add_recent_scotus_to_menu(menu)

    def post_history_menu(self, widget: tk.Misc) -> None:
        """Drop the last-viewed-cases menu below *widget* (a History button)."""
        menu = tk.Menu(widget, tearoff=0)
        self.populate_history_menu(menu)
        try:
            menu.tk_popup(widget.winfo_rootx(),
                          widget.winfo_rooty() + widget.winfo_height())
        finally:
            try:
                menu.grab_release()
            except tk.TclError:
                pass

    # ------------------------------------------------------------------
    # The Court's latest opinions, at the foot of every History menu
    # ------------------------------------------------------------------

    #: How long the list stands before it is read again — from
    #: scotus_recent's own cache, which goes back to supremecourt.gov only
    #: every few hours, so a History menu opened days into a session still
    #: lists the Court's latest.
    _RECENT_SCOTUS_MENU_TTL = 30 * 60
    #: How long after finding nothing (offline, say) it is tried again.
    _RECENT_SCOTUS_MENU_RETRY = 5 * 60

    def _refresh_recent_scotus_menu(self, force: bool = False) -> None:
        """Read the Court's latest opinions for the History menus, off the
        Tk thread, unless a read is under way or the last one is recent.
        A menu never waits for it: it lists what was last read, and the
        next menu opened lists what this finds."""
        if self._recent_scotus_loading:
            return
        rows = self._recent_scotus_rows
        wait = (self._RECENT_SCOTUS_MENU_TTL if rows and (rows[0] or rows[1])
                else self._RECENT_SCOTUS_MENU_RETRY)
        if (not force and self._recent_scotus_at
                and time.time() - self._recent_scotus_at < wait):
            return
        self._recent_scotus_loading = True

        def run() -> None:
            import scotus_recent
            try:
                found = _recent_scotus_menu_rows(
                    *scotus_recent.latest_opinions())
            except Exception as exc:
                print(f"[history] recent Supreme Court opinions: {exc}")
                found = ([], [])
            self._post_root(self._recent_scotus_menu_read, found)

        threading.Thread(target=run, daemon=True).start()

    def _recent_scotus_menu_read(self, found: "tuple[list, list]") -> None:
        """Keep what a read found — unless it found nothing where the last
        read found something: a failed fetch is better answered by the list
        from an hour ago than by none."""
        self._recent_scotus_loading = False
        self._recent_scotus_at = time.time()
        rows = self._recent_scotus_rows
        if found[0] or found[1] or not (rows and (rows[0] or rows[1])):
            self._recent_scotus_rows = found

    def _add_recent_scotus_to_menu(self, menu: tk.Menu) -> None:
        """The foot of a History menu: under a line, the Court's latest
        opinions and then its latest opinions relating to orders — the
        Recent SCOTUS side panel's two lists — each by case name and date,
        opening in the viewer every Supreme Court opinion opens in, placed
        beside the window the menu belongs to."""
        # Once the event loop is running: the read posts its answer back
        # through it, and the main window's menu is first filled before the
        # loop has started.
        try:
            self.root.after_idle(self._refresh_recent_scotus_menu)
        except tk.TclError:
            pass
        rows = self._recent_scotus_rows
        try:
            menu.add_separator()
            if rows is None:
                menu.add_command(label="Loading recent Supreme Court opinions…",
                                 state="disabled")
                return
            opinions, orders = rows
            if not (opinions or orders):
                menu.add_command(
                    label="No recent Supreme Court opinions could be loaded",
                    state="disabled")
                return
            for heading, entries in (
                    ("Recent Supreme Court opinions", opinions),
                    ("Opinions relating to orders", orders)):
                if not entries:
                    continue
                menu.add_command(label=heading, state="disabled")
                for row in entries:
                    menu.add_command(
                        label=_recent_scotus_menu_label(row["name"], row["date"]),
                        command=lambda r=row, m=menu:
                            self._open_recent_scotus_row(r, m))
        except tk.TclError:
            pass

    def _open_recent_scotus_row(self, row: dict, menu: tk.Misc) -> None:
        """Open one of the History menu's Supreme Court opinions."""
        parent = menu_window(menu)
        try:
            if parent is None or not parent.winfo_exists():
                parent = self.root
        except tk.TclError:
            parent = self.root
        self.open_supreme_court_pdf(
            parent, row["url"], row["name"], citation=row["citation"],
            docket=row["docket"], decided=row["decided"],
            writing=row["writing"])

    # ------------------------------------------------------------------
    # Bookmarks (the "Bookmarks" menu and each tab's right-click toggle)
    # ------------------------------------------------------------------

    _BOOKMARK_MAX = 200
    #: Where a bookmark in no folder is kept: loose at the top level of the
    #: Bookmarks menu, under its folders.  A folder's own id is never empty.
    _BOOKMARK_TOP = ""

    def _load_bookmark_folders(self) -> list[dict]:
        """The folders the bookmarks are kept in: [{"id", "name"}]."""
        saved = load_config().get("bookmark_folders", [])
        if not isinstance(saved, list):
            return []
        out: list[dict] = []
        seen: set[str] = set()
        for raw in saved:
            if not isinstance(raw, dict):
                continue
            fid = str(raw.get("id") or "").strip()
            name = re.sub(r"\s+", " ", str(raw.get("name") or "")).strip()
            if not fid or not name or fid in seen:
                continue
            seen.add(fid)
            out.append({"id": fid, "name": name})
        return out

    def _load_bookmarks(self) -> list[dict]:
        saved = load_config().get("bookmarks", [])
        if not isinstance(saved, list):
            return []
        folders = {f["id"] for f in getattr(self, "_bookmark_folders", [])}
        out: list[dict] = []
        seen: set[str] = set()
        for raw in saved:
            if not isinstance(raw, dict):
                continue
            key = str(raw.get("key") or "").strip()
            payload = raw.get("payload")
            if not key or key in seen or not isinstance(payload, dict):
                continue
            seen.add(key)
            label = re.sub(r"\s+", " ", str(raw.get("label") or "")).strip()
            marked = as_float(raw.get("bookmarked_at")) or time.time()
            # Every folder it is bookmarked in, the top level included — one
            # saved before there were folders is at the top level.
            places = raw.get("folders")
            if not isinstance(places, list):
                places = [self._BOOKMARK_TOP]
            places = [p for p in dict.fromkeys(str(p) for p in places)
                      if p == self._BOOKMARK_TOP or p in folders]
            out.append({
                "key": key,
                "label": label or key,
                "noun": str(raw.get("noun") or "case"),
                "payload": payload,
                "bookmarked_at": marked,
                "last_accessed": as_float(raw.get("last_accessed")) or marked,
                "folders": places or [self._BOOKMARK_TOP],
            })
        return out[:self._BOOKMARK_MAX]

    def _save_bookmarks(self) -> None:
        data = load_config()
        saved: list[dict] = []
        for e in self._bookmarks[:self._BOOKMARK_MAX]:
            payload = e.get("payload")
            if not isinstance(payload, dict):
                continue
            saved.append({
                "key": e.get("key", ""),
                "label": e.get("label", ""),
                "noun": e.get("noun", "case"),
                "payload": json_ready(payload),
                "bookmarked_at": e.get("bookmarked_at", time.time()),
                "last_accessed": e.get("last_accessed", time.time()),
                "folders": list(self._places_of(e)),
            })
        data["bookmarks"] = saved
        data["bookmark_folders"] = [
            {"id": f["id"], "name": f["name"]}
            for f in getattr(self, "_bookmark_folders", [])]
        save_config(data)
        # Whatever is showing the bookmarks — the Organize Bookmarks window —
        # shows them as they now are.
        for listener in list(getattr(self, "_bookmark_listeners", [])):
            try:
                listener()
            except Exception as exc:
                print(f"[bookmarks] refreshing a view of them failed: {exc}")

    def _places_of(self, entry: dict) -> list[str]:
        """Every folder *entry* is bookmarked in — "" for the top level."""
        places = entry.get("folders")
        if not isinstance(places, list) or not places:
            return [self._BOOKMARK_TOP]
        return places

    def _bookmark_entry(self, key: str) -> Optional[dict]:
        return next((e for e in self._bookmarks if e.get("key") == key), None)

    def is_bookmarked(self, key: str) -> bool:
        return self._bookmark_entry(key) is not None

    def bookmark_places(self, key: str) -> list[str]:
        """Every folder the document *key* is bookmarked in ("" for the top
        level), or [] when it is not bookmarked at all."""
        entry = self._bookmark_entry(key)
        return list(self._places_of(entry)) if entry is not None else []

    def add_bookmark(self, descriptor: Optional[dict],
                     folder: str = "") -> None:
        """Store *descriptor* ({key, label, noun, payload}) as a bookmark in
        *folder* — the top level unless a folder is named — stamped
        accessed-now.  A document already bookmarked goes into that folder as
        well: it can sit in any number of folders, all one bookmark, with one
        stored copy of the document."""
        if not descriptor:
            return
        key = str(descriptor.get("key") or "").strip()
        payload = descriptor.get("payload")
        if not key or not isinstance(payload, dict):
            return
        if folder != self._BOOKMARK_TOP and self._bookmark_folder(folder) is None:
            folder = self._BOOKMARK_TOP
        now = time.time()
        label = re.sub(r"\s+", " ", str(descriptor.get("label") or "")).strip()
        entry = self._bookmark_entry(key)
        if entry is not None:
            places = self._places_of(entry)
            entry["folders"] = places if folder in places else places + [folder]
            entry["label"] = label or entry.get("label") or key
            entry["payload"] = json_ready(payload)
            entry["last_accessed"] = now
            self._save_bookmarks()
            return
        self._bookmarks.insert(0, {
            "key": key,
            "label": label or key,
            "noun": str(descriptor.get("noun") or "case"),
            "payload": json_ready(payload),
            "bookmarked_at": now,
            "last_accessed": now,
            "folders": [folder],
        })
        del self._bookmarks[self._BOOKMARK_MAX:]
        self._save_bookmarks()

    def add_bookmark_place(self, key: str, folder: str) -> None:
        """Put the bookmark *key* in *folder* as well as wherever it is."""
        entry = self._bookmark_entry(key)
        if entry is None or (folder != self._BOOKMARK_TOP
                             and self._bookmark_folder(folder) is None):
            return
        places = self._places_of(entry)
        if folder not in places:
            entry["folders"] = places + [folder]
            self._save_bookmarks()

    def remove_bookmark(self, key: str) -> Optional[dict]:
        """Drop the bookmark with *key* from every folder it is in; return the
        removed entry (or None)."""
        removed = self._bookmark_entry(key)
        if removed is None:
            return None
        self._bookmarks = [e for e in self._bookmarks if e.get("key") != key]
        self._save_bookmarks()
        return removed

    def remove_bookmark_from_folder(self, key: str,
                                    folder: str) -> Optional[dict]:
        """Take the bookmark *key* out of *folder* alone.  Out of the last
        folder it was in, it is no longer bookmarked at all — and then the
        removed entry is returned, so its stored copy can go as well."""
        entry = self._bookmark_entry(key)
        if entry is None:
            return None
        places = self._places_of(entry)
        rest = [p for p in places if p != folder]
        if not rest:
            return self.remove_bookmark(key)
        if rest != places:
            entry["folders"] = rest
            self._save_bookmarks()
        return None

    def discard_bookmark_place(self, key: str, folder: str) -> None:
        """Take the bookmark *key* out of *folder* for a window that is not
        showing the document: the stored copy the document reopens from goes
        with the last place it was in, as its own bookmark toggle drops it."""
        removed = self.remove_bookmark_from_folder(key, folder)
        if removed is not None:
            _forget_bookmark_copy(removed)

    def move_bookmark(self, key: str, source: str, target: str) -> None:
        """Move the bookmark *key* out of *source* into *target* (either one
        "" for the top level)."""
        entry = self._bookmark_entry(key)
        if entry is None or source == target:
            return
        if target != self._BOOKMARK_TOP and self._bookmark_folder(target) is None:
            return
        moved: list[str] = []
        for place in self._places_of(entry) + [target]:
            place = target if place == source else place
            if place not in moved:
                moved.append(place)
        if moved != self._places_of(entry):
            entry["folders"] = moved
            self._save_bookmarks()

    def set_bookmark_in_folder(self, owner, folder: str, on: bool) -> None:
        """Put the document *owner* is showing in *folder*, or take it out —
        the "Bookmark This Case In" checkboxes.  The first place a document
        is bookmarked goes through the owner's own bookmark toggle, which
        keeps the copy it reopens from, and so does the last place it is
        taken out of, which drops that copy."""
        try:
            desc = owner._bookmark_descriptor()
        except Exception as exc:
            print(f"[bookmarks] describing the document failed: {exc}")
            return
        if not desc:
            return
        key = desc.get("key")
        places = self.bookmark_places(key)
        if on:
            if folder in places:
                return
            if places:
                self.add_bookmark(desc, folder)
                return
            owner._toggle_bookmark()
            if self.is_bookmarked(key) and folder != self._BOOKMARK_TOP:
                self.move_bookmark(key, self._BOOKMARK_TOP, folder)
            return
        if folder not in places:
            return
        if places == [folder]:
            owner._toggle_bookmark()
        else:
            self.remove_bookmark_from_folder(key, folder)

    def touch_bookmark(self, key: str) -> None:
        """Mark a bookmark accessed-now (so it rises in the Bookmarks menu,
        which is ordered by access, not by when it was bookmarked)."""
        for e in self._bookmarks:
            if e.get("key") == key:
                e["last_accessed"] = time.time()
                self._save_bookmarks()
                return

    def retitle_bookmark(self, key: str, label: str) -> None:
        label = re.sub(r"\s+", " ", label or "").strip()
        if not label:
            return
        for e in self._bookmarks:
            if e.get("key") == key and e.get("label") != label:
                e["label"] = label
                self._save_bookmarks()
                return

    def _bookmarks_by_access(self) -> list[dict]:
        return sorted(self._bookmarks,
                      key=lambda e: e.get("last_accessed") or 0, reverse=True)

    def bookmarks_in(self, folder: str) -> list[dict]:
        """The bookmarks in *folder* ("" for the top level), the most
        recently used first."""
        return [e for e in self._bookmarks_by_access()
                if folder in self._places_of(e)]

    # -- folders -----------------------------------------------------------

    def bookmark_folders(self) -> list[dict]:
        """The bookmark folders, by name."""
        return sorted(getattr(self, "_bookmark_folders", []),
                      key=lambda f: (f["name"].casefold(), f["name"]))

    def _bookmark_folder(self, folder_id: str) -> Optional[dict]:
        return next((f for f in getattr(self, "_bookmark_folders", [])
                     if f["id"] == folder_id), None)

    def _bookmark_folder_named(self, name: str) -> Optional[dict]:
        wanted = name.casefold()
        return next((f for f in getattr(self, "_bookmark_folders", [])
                     if f["name"].casefold() == wanted), None)

    def create_bookmark_folder(self, name: str) -> Optional[str]:
        """Make a bookmark folder called *name* and return its id — the id of
        the folder already called that, if there is one, since two folders of
        one name could not be told apart on the menu.  None for no name."""
        name = re.sub(r"\s+", " ", name or "").strip()
        if not name:
            return None
        existing = self._bookmark_folder_named(name)
        if existing is not None:
            return existing["id"]
        folder = {"id": "f" + uuid.uuid4().hex[:12], "name": name}
        self._bookmark_folders.append(folder)
        self._save_bookmarks()
        return folder["id"]

    def rename_bookmark_folder(self, folder_id: str, name: str) -> bool:
        """Rename a folder — False, and nothing changed, when *name* is blank
        or is another folder's."""
        name = re.sub(r"\s+", " ", name or "").strip()
        folder = self._bookmark_folder(folder_id)
        if folder is None or not name:
            return False
        other = self._bookmark_folder_named(name)
        if other is not None and other is not folder:
            return False
        if folder["name"] != name:
            folder["name"] = name
            self._save_bookmarks()
        return True

    def delete_bookmark_folder(self, folder_id: str) -> None:
        """Delete a folder.  A folder is only where bookmarks are kept, so its
        bookmarks do not go with it: one in no other folder moves to the top
        level."""
        if self._bookmark_folder(folder_id) is None:
            return
        self._bookmark_folders = [
            f for f in self._bookmark_folders if f["id"] != folder_id]
        for e in self._bookmarks:
            places = self._places_of(e)
            if folder_id in places:
                e["folders"] = ([p for p in places if p != folder_id]
                                or [self._BOOKMARK_TOP])
        self._save_bookmarks()

    def new_bookmark_folder(self, view=None, owner=None) -> Optional[str]:
        """Ask for a name and make a folder of it — with the document *owner*
        is showing put straight into it, when there is one.  Returns the new
        folder's id, or None when the question was put away."""
        parent = self._current_window(view) or getattr(self, "root", None)
        name = window_menus.ask_name(parent, "New Folder", "Name the new bookmark folder:")
        folder = self.create_bookmark_folder(name or "")
        if folder is not None and owner is not None:
            self.set_bookmark_in_folder(owner, folder, True)
        return folder

    def show_bookmark_organizer(self, view=None) -> None:
        """Open the Organize Bookmarks window — or bring it forward, when it
        is already open."""
        organizer = getattr(self, "_bookmark_organizer", None)
        if organizer is not None and organizer.alive():
            organizer.surface()
            return
        parent = self._current_window(view) or self.root
        self._bookmark_organizer = _BookmarkOrganizer(self, parent)

    def _viewer_for_host(self, host):
        """The reader object (the ``owner``) behind a tab page or window, so
        its bookmark descriptor/toggle can be reached from the tab menu and the
        Bookmarks cascade."""
        owner = getattr(host, "_secondary_owner", None)
        if owner is not None:
            return owner
        entry = self._secondary_entry_for_view(host)
        return entry.get("owner") if entry else None

    def _bookmark_opener_from_entry(self, entry: dict):
        """A no-argument callable that reopens a bookmarked document from its
        stored local copy (no network), falling back to a refetch only when the
        local copy is missing."""
        payload = entry.get("payload")
        if not isinstance(payload, dict):
            return None
        kind = payload.get("type")
        label = entry.get("label", "")
        if kind == "scholar":
            url = str(payload.get("url") or "")
            html = str(payload.get("html") or "")
            item = dict(payload.get("item") or {})
            prefetch = bool(payload.get("prefetch_pdf", True))
            if html:
                return lambda: _ScholarTextWindow(
                    self.root, self, url, html, item=item,
                    prefetch_pdf=prefetch)
            cite = str(payload.get("cite") or "")
            return lambda: self._open_history_scholar(
                url, item, cite, label, prefetch)
        if kind == "cl":
            item = dict(payload.get("item") or {})
            prefetch = bool(payload.get("prefetch_pdf", True))
            parts = parts_from_json(payload.get("parts"))
            if parts:
                blocks = blocks_from_json(payload.get("blocks"))
                text = str(payload.get("cl_text") or "")
                # Bookmarks saved before the app read static.case.law's text
                # carry no source at all, and CourtListener is what they were.
                source_label = str(payload.get("source_label") or "")
                source_url = str(payload.get("source_url") or "")
                source_kind = str(payload.get("source_kind") or "courtlistener")
                return lambda: _ScholarTextWindow(
                    self.root, self, "", "", item=item, cl_text=text,
                    cl_parts=parts, cl_blocks=blocks, prefetch_pdf=prefetch,
                    primary_source_label=source_label,
                    primary_source_url=source_url,
                    primary_source_kind=source_kind)
            return lambda: self._open_history_cl(item, label, prefetch)
        if kind == "pdf":
            url = str(payload.get("url") or "")
            title = str(payload.get("title") or label or url)
            is_case = payload.get("is_case", True) is not False
            return lambda: pdf_window.PdfWindow(
                self.root, url, title, self._status_var.set, app=self,
                is_case=is_case, local_pdf=str(bookmark_pdf_path(url)))
        if kind == "cited":
            if not str(payload.get("url") or ""):
                return None
            saved = dict(payload)
            return lambda: self._reopen_cited_scan(saved, label)
        if kind == "statute":
            doc = payload.get("doc")
            if not isinstance(doc, dict):
                return None
            return lambda: _StatuteWindow(
                self.root, SavedStatuteDoc(doc), app=self)
        if kind == "engrep":
            fields = payload.get("case")
            if not isinstance(fields, dict):
                return None
            try:
                case = eng_rep.ERCase(
                    vol=int(fields["vol"]), page=int(fields["page"]),
                    letter=str(fields.get("letter", "")),
                    year=int(fields["year"]), num=int(fields["num"]),
                    name=str(fields.get("name", "")),
                )
            except Exception:
                return None
            # Reopens through eng_rep_pdf's own on-disk scan cache (offline).
            return lambda: eng_rep_window.EngRepPdfWindow(self.root, case, app=self)
        if kind == "leghist":
            spec = str(payload.get("spec") or "")
            if not spec:
                return None
            # Reopens through leghist_fetch's own on-disk cache (offline).
            return lambda: LegHistPdfWindow(self.root, spec, app=self)
        if kind == "slip":
            url = str(payload.get("url") or "")
            title = str(payload.get("title") or label or url)
            desc = str(payload.get("description") or "")
            return lambda: _SlipOpinionWindow(
                self.root, url, title, app=self, description=desc)
        return None

    def _reopen_cited_scan(self, payload: dict, label: str = "") -> None:
        """Reopen a case's scan bookmarked in the window a citation opened it
        in (see _CitedScanBookmark): from the copy saved with the bookmark, in
        the same kind of window, its text looked for behind it again.  Where
        that copy has gone the scan is fetched again from where it came, and
        failing that the case is looked up afresh by its citation."""
        url = str(payload.get("url") or "")
        cite = str(payload.get("cite") or "")
        name = str(payload.get("name") or "")
        cl_item = payload.get("cl_item")
        cl_item = dict(cl_item) if isinstance(cl_item, dict) and cl_item else None
        start = payload.get("start_page")
        start = start if isinstance(start, int) and start >= 0 else None
        decided = str(payload.get("decided") or "")
        writing = str(payload.get("writing") or "merits")
        label = label or str(payload.get("title") or "") or cite or name
        status = self._safe_root_status
        self.touch_bookmark(f"pdf:{url}")
        watch = self.watch_load(self.root, label, cite=cite)

        def look_up() -> None:
            watch.finish()
            if cite:
                self.open_cited_case_pdf(self.root, ("cite", cite), name,
                                         status, name=name)
            else:
                status(f"Could not reopen {label}.")

        def find() -> None:
            data = bookmark_pdf_read(url)
            if data is None:
                try:
                    fetched = shared_pdf_bytes(url, timeout=30)
                except Exception as exc:
                    print(f"[bookmark] fetching {url} again failed: {exc}")
                    fetched = None
                data = fetched[0] if fetched else None
            if watch.cancelled:
                return
            if data is None:
                self._post_root(look_up)
                return
            # Measured here, off the Tk thread (see pdf_pane.measure_pdf_pages).
            meta = pdf_pane.measure_pdf_pages(data)
            if watch.cancelled:
                return
            self._post_root(lambda: self._show_cited_case_pdf(
                self.root, data, url, cite, "", name, ("cite", cite), name,
                status, cl_item=cl_item, decided=decided, writing=writing,
                start_page=start, watch=watch, page_meta=meta))

        def run() -> None:
            with reporting_to(watch):
                try:
                    find()
                except Exception as exc:     # never leave a window waiting
                    print(f"[bookmark] reopening {label!r} failed: {exc}")
                    problem = str(exc) or type(exc).__name__
                    self._post_root(lambda: (
                        status(f"Could not reopen {label}: {problem}"),
                        watch.fail(f"Something went wrong: {problem}")))

        threading.Thread(target=run, daemon=True).start()

    def populate_bookmarks_menu(self, menu: tk.Menu, view=None,
                                owner=None) -> None:
        """Fill the Bookmarks dropdown.

        A window showing a document leads with that document: its
        bookmark/unbookmark toggle, then the folders it is in, to change.
        Then the folders, each a submenu, and the bookmarks in no folder —
        each list most recently used first — and last the entries that make
        and arrange folders.  *owner* is whatever can bookmark the document
        on screen, for a window that knows it better than the app can tell
        from *view* (the floating viewer, showing a scan or an opinion)."""
        try:
            menu.delete(0, "end")
        except tk.TclError:
            return
        window_menus.drop_menu_children(menu)
        viewer = owner
        if viewer is None and view is not None:
            viewer = self._viewer_for_host(view)
        desc = None
        if viewer is not None and hasattr(viewer, "_bookmark_descriptor"):
            try:
                desc = viewer._bookmark_descriptor()
            except Exception:
                desc = None
        current_key = None
        if desc:
            current_key = desc.get("key")
            noun = str(desc.get("noun") or "case").title()
            if self.is_bookmarked(current_key):
                menu.add_command(label=f"Remove Bookmark for This {noun}",
                                 command=viewer._toggle_bookmark)
            else:
                menu.add_command(label=f"Bookmark This {noun}",
                                 command=viewer._toggle_bookmark)
            places = window_menus.menu_child(menu)
            self._fill_bookmark_places_menu(places, viewer, current_key, view)
            menu.add_cascade(label=f"Bookmark This {noun} In", menu=places)
            menu.add_separator()
        folders = self.bookmark_folders()
        icon = self._bookmark_folder_icon()
        for folder in folders:
            sub = window_menus.menu_child(menu)
            if not self._add_bookmark_entries(
                    sub, self.bookmarks_in(folder["id"]), current_key):
                sub.add_command(label="Empty", state="disabled")
            extra = {"image": icon, "compound": "left"} if icon else {}
            menu.add_cascade(label=folder["name"], menu=sub, **extra)
        loose = self.bookmarks_in(self._BOOKMARK_TOP)
        if folders and loose:
            menu.add_separator()
        if (not self._add_bookmark_entries(menu, loose, current_key)
                and not folders):
            menu.add_command(label="No bookmarks yet", state="disabled")
        menu.add_separator()
        menu.add_command(label="New Folder…",
                         command=lambda: self.new_bookmark_folder(view))
        menu.add_command(label="Organize Bookmarks…",
                         command=lambda: self.show_bookmark_organizer(view))

    def _add_bookmark_entries(self, menu, entries: list,
                              current_key=None) -> int:
        """One entry per bookmark, each reopening it; the document the menu's
        window is showing is marked.  Returns how many went in."""
        added = 0
        for e in entries:
            opener = self._bookmark_opener_from_entry(e)
            if opener is None:
                continue
            label = e.get("label", "")
            if len(label) > 72:
                label = label[:69] + "…"
            if e.get("key") == current_key:
                label = "• " + label  # the document this view is showing
            menu.add_command(label=label, command=opener)
            added += 1
        return added

    def _fill_bookmark_places_menu(self, menu, owner, key, view=None) -> None:
        """Where the document on screen is bookmarked, as checkboxes — the top
        level ("No Folder") and every folder — each putting it in that place
        or taking it out; a document can be in any number of them.  Then a
        folder to make and put it in, in one step."""
        places = self.bookmark_places(key)
        choices = [(self._BOOKMARK_TOP, "No Folder")] + [
            (f["id"], f["name"]) for f in self.bookmark_folders()]
        marks = []
        for folder, name in choices:
            mark = tk.BooleanVar(master=menu, value=folder in places)
            marks.append(mark)
            menu.add_checkbutton(
                label=name, variable=mark, onvalue=True, offvalue=False,
                command=lambda f=folder, m=mark: self.set_bookmark_in_folder(
                    owner, f, bool(m.get())))
        # A check mark shows only while its variable lives: the menu keeps
        # them for as long as it is up.
        menu._place_marks = marks
        menu.add_separator()
        menu.add_command(
            label="New Folder…",
            command=lambda: self.new_bookmark_folder(view, owner=owner))

    def _bookmark_folder_icon(self):
        """The small folder drawn beside a folder's name, made once — or None
        where it cannot be drawn."""
        icon = getattr(self, "_folder_icon_image", None)
        if icon is None:
            # False, once it has failed: it is not tried again.
            icon = folder_icon(getattr(self, "root", None)) or False
            self._folder_icon_image = icon
        return icon or None

    # ------------------------------------------------------------------
    # Windows: every document opens in the reporter interface
    # ------------------------------------------------------------------

    def populate_window_menu(self, menu: tk.Menu, view=None) -> None:
        """Fill the Window menu a document window carries at its right-hand
        end: what can be done to this window, then every window open, to go
        to — the one this menu belongs to marked."""
        try:
            menu.delete(0, "end")
        except tk.TclError:
            return
        # Opinion viewers expose their (default-hidden) source bar here.
        source_owner = getattr(view, "_source_bar_control", None)
        if source_owner is not None and hasattr(source_owner, "_source_bar_var"):
            menu.add_checkbutton(
                label="Show Source Bar",
                variable=source_owner._source_bar_var,
                command=source_owner._toggle_source_bar_from_menu,
            )
        if view is not None and view is not getattr(self, "root", None):
            menu.add_command(label="Close Window", command=view.destroy)
        windows = self._open_windows()
        if not windows:
            return
        if source_owner is not None or (
                view is not None and view is not getattr(self, "root", None)):
            menu.add_separator()
        current = self._current_window(view)
        # One choice among the windows, so the one in front carries the
        # menu's own mark.  The variable must outlive this call, or Tk
        # forgets which entry is marked: the menu keeps it.
        choice = tk.StringVar(master=menu, value="")
        menu._window_choice = choice
        for index, win in enumerate(windows):
            if win is current:
                choice.set(str(index))
            menu.add_radiobutton(
                label=window_menu_label(win), value=str(index),
                variable=choice,
                command=lambda w=win: self.bring_window_forward(w))

    def register_document_window(self, win) -> None:
        """List the window *win* is in on every Window menu, until it closes.

        Only the windows documents open in are listed — a case, a scan, a
        statute, a brief — never the panels beside them (the case details
        standing against a viewer), a dialog, or a tip."""
        try:
            top = win.winfo_toplevel()
        except (AttributeError, tk.TclError):
            return
        if top is self.root or any(w is top for w in self._document_windows):
            return
        self._document_windows.append(top)

        def gone(event, top=top) -> None:
            if event.widget is top:
                self._document_windows = [
                    w for w in self._document_windows if w is not top]

        try:
            top.bind("<Destroy>", gone, add="+")
        except tk.TclError:
            pass

    def _open_windows(self) -> list:
        """The windows to go between: the search window while it is up, then
        every document window, in the order they opened.  A withdrawn window
        is not open as far as the reader can tell; a minimized one is."""
        windows = []
        root = getattr(self, "root", None)
        if root is not None and not getattr(self, "_root_hidden", False):
            windows.append(root)
        windows.extend(getattr(self, "_document_windows", []))
        return [w for w in windows if window_is_open(w)]

    def _current_window(self, view):
        """The window a Window menu belongs to — or, for the search window's
        own menu bar (every window's menu bar on macOS), the window in front,
        which is the one with the keyboard."""
        try:
            top = view.winfo_toplevel() if view is not None else None
        except (AttributeError, tk.TclError):
            top = None
        if top is None or top is getattr(self, "root", None):
            try:
                focus = self.root.focus_get()
                if focus is not None:
                    top = focus.winfo_toplevel()
            except (AttributeError, KeyError, tk.TclError):
                pass
        return top

    def bring_window_forward(self, win) -> None:
        """Raise *win* and give it the keyboard: a choice on the Window
        menu."""
        if win is getattr(self, "root", None) and getattr(
                self, "_root_hidden", False):
            self._show_main_window()
            return
        try:
            win.deiconify()
            win.lift()
            win.focus_force()
        except tk.TclError:
            return
        if sys.platform == "win32":
            self._win_force_foreground(win)

    def open_text_reader(self, host: tk.Misc, **source) -> "_ScholarTextWindow":
        """Open the reader, on *host*, for a case's text already in hand —
        what a window showing the case's scan found (see pdf_window)."""
        return _ScholarTextWindow(host, self, "", "", **source)

    def follow_citation(self, parent: tk.Misc, action: tuple,
                        status=lambda _s: None, snippet: str = "") -> None:
        """Open what a citation clicked in a PDF names."""
        _follow_brief_action(self, parent, action, status, snippet=snippet)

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

    def register_secondary_window(
        self, owner, view, key: str, label: str, reopen,
    ) -> None:
        """Track a view so an already-open case can be surfaced by key."""
        ident = id(view)
        self._open_case_views[ident] = {
            "owner": owner, "view": view, "key": key,
            "label": label, "reopen": reopen,
        }

        def gone(event, ident=ident, view=view) -> None:
            if event.widget is view:
                self._open_case_views.pop(ident, None)

        try:
            view.bind("<Destroy>", gone, add="+")
        except tk.TclError:
            pass

    def _secondary_entry_for_view(self, view):
        return next((
            entry for entry in self._open_case_views.values()
            if entry.get("view") is view
        ), None)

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
                postcommand=lambda m=history_menu: self.populate_history_menu(m)
            )
        except tk.TclError:
            pass
        self.populate_history_menu(history_menu)
        settings_menu = tk.Menu(menubar, tearoff=0)
        menubar.add_cascade(label="Settings", menu=settings_menu)
        settings_menu.add_command(label="API Token…", command=self._show_settings_dialog)
        settings_menu.add_command(
            label="Google Scholar Browsers…",
            command=self._show_scholar_routes_dialog,
            state="normal" if _SCHOLAR_AVAILABLE else "disabled",
        )
        settings_menu.add_command(
            label="English Reports Browsers…",
            command=self._show_eng_rep_routes_dialog,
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
            command=self._show_spotlight_shortcut_dialog,
        )
        settings_menu.add_command(
            label="Print & Download Margins…",
            command=self._show_output_margins_dialog,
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
            command=self._show_statute_lookup,
        )
        lookup_menu.add_command(
            label="Open Citation List…",
            command=self._show_citation_list_dialog,
        )
        # No accelerator: Ctrl/Cmd+S is the save key wherever a case is open,
        # and a lookup box is not what that key should reach for.
        lookup_menu.add_command(
            label="Quick Look Up (case or statute)…",
            command=self._show_quick_lookup,
        )
        lookup_menu.add_command(
            label="Search English Reports (case name)…",
            command=self._show_eng_rep_search,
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
            label="Find Opinion in Database…", command=self._show_db_find,
        )
        db_menu.add_separator()
        db_menu.add_command(
            label="Merge In Database File…", command=self._merge_db_file,
        )
        db_menu.add_command(
            label="Rebuild Search Index", command=self._rebuild_db_index,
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
        for key, command in (("l", self._show_statute_lookup),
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
        return _HOTKEY_AVAILABLE and self._hotkey_listener is not None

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
            if sys.platform == "win32":
                self._win_force_foreground(self.root)
            self.root.focus_force()
            self._query_entry.focus_set()
        except tk.TclError:
            pass

    def _print_background_help(self, closed: bool = False) -> None:
        """Tell the user how to drive the background process — Ctrl+Space to
        search, 's' to open the full window, 'q' to quit."""
        hotkey = display_hotkey(getattr(
            self, "_spotlight_hotkey", default_spotlight_hotkey()
        ))
        intro = (
            "Window closed — GetCases is still running in the background."
            if closed
            else "GetCases is running in the background."
        )
        tips = []
        if _HOTKEY_AVAILABLE and self._hotkey_listener is not None:
            tips.append(f"Press {hotkey} anywhere to search.")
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

    def _tray_hotkey_label(self) -> str:
        """The Spotlight shortcut as menus spell it, or "" with none live."""
        if not _HOTKEY_AVAILABLE or self._hotkey_listener is None:
            return ""
        return display_hotkey(getattr(
            self, "_spotlight_hotkey", default_spotlight_hotkey()))

    def _tray_tooltip(self) -> str:
        hotkey = self._tray_hotkey_label()
        how = f"click or press {hotkey}" if hotkey else "click"
        return f"GetCases \N{EM DASH} {how} to search"

    def _tray_menu(self) -> list:
        """The icon's right-click menu.  Built on the icon's thread at each
        right-click, so it names the shortcut as it is now; every choice
        only queues a request for the Tk thread."""
        import tray_icon
        hotkey = self._tray_hotkey_label()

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
        menu.  (The icon's thread only queues them — see _on_global_hotkey
        for why nothing but the Tk thread touches Tk.)  A click toggles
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
                elif request == "spotlight" and self._quick_popup is not None:
                    self._bring_to_front(self._quick_popup)
                elif request in ("toggle", "spotlight"):
                    self._toggle_quick_search_popup(pressed_at=at)
            except Exception as exc:
                print(f"[tray] {request} failed: {exc}")
        try:
            self.root.after(50, self._drain_tray_requests)
        except tk.TclError:
            pass                    # shutting down

    # ------------------------------------------------------------------
    # Global hotkey (Ctrl+Space / Cmd+Space) → quick search popup
    # ------------------------------------------------------------------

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

    def _setup_global_hotkey(self) -> None:
        if not _HOTKEY_AVAILABLE:
            return
        if self._hotkey_listener is not None:
            if sys.platform == "darwin":
                return
            try:
                self._hotkey_listener.stop()
            except Exception:
                pass
            self._hotkey_listener = None
        hotkey = getattr(
            self, "_spotlight_hotkey", default_spotlight_hotkey()
        )
        try:
            self._hotkey_listener = _pynput_keyboard.GlobalHotKeys(
                {hotkey: self._on_global_hotkey}
            )
            self._hotkey_listener.daemon = True
            self._hotkey_listener.start()
        except Exception:
            self._hotkey_listener = None
            return
        self._start_hotkey_poll()

    def _on_global_hotkey(self) -> None:
        """The listener thread's half of a hotkey press: note when it came,
        and return at once.

        Nothing here calls into Tk.  A Tk call from this thread waits until
        the Tk thread is free — for as long as it is busy building results or
        a window — and while it waits, Windows holds back every keystroke the
        keyboard hook has not yet seen, from every application, and after a
        second or so may drop the hook for good.  The Tk thread takes the
        press up at its next look (see :meth:`_drain_hotkey_presses`)."""
        if self._hotkey_yielded:
            return                  # a newer GetCases answers the hotkey now
        self._hotkey_presses.put(time.monotonic())

    def _start_hotkey_poll(self) -> None:
        """Begin looking for hotkey presses on the Tk thread (idempotent)."""
        if self._hotkey_poll_started:
            return
        self._hotkey_poll_started = True
        try:
            self.root.after(40, self._drain_hotkey_presses)
        except tk.TclError:
            self._hotkey_poll_started = False

    def _drain_hotkey_presses(self) -> None:
        """The Tk thread's half of a hotkey press: toggle the spotlight once
        for the presses that have come in since the last look.

        A press counts only if it came after the last toggle was done.  One
        made while the app was still busy closing or opening the popup was
        the reader asking again for what had not visibly happened yet — taken
        as a toggle of its own, it undid the first: the popup closed, and
        then reopened by itself.  Presses that arrive together are likewise
        one request, and a second delivery of the same press is ignored by
        the toggle itself."""
        pressed: list[float] = []
        while True:
            try:
                pressed.append(self._hotkey_presses.get_nowait())
            except queue.Empty:
                break
        if self._step_back_requested:
            self._step_back_requested = False
            self._step_back_for_newer_instance()
            if self._quit_for_newer:
                return
        fresh = [t for t in pressed if t > self._spotlight_toggle_done]
        if fresh and not self._hotkey_yielded:
            try:
                self._toggle_quick_search_popup(pressed_at=fresh[0])
            except Exception as exc:
                print(f"[spotlight] hotkey toggle failed: {exc}")
            self._spotlight_toggle_done = time.monotonic()
        try:
            self.root.after(40, self._drain_hotkey_presses)
        except tk.TclError:
            pass                    # shutting down

    # ------------------------------------------------------------------
    # One GetCases answering the hotkey at a time (see single_instance)
    # ------------------------------------------------------------------

    _quit_for_newer = False

    def _claim_instance(self):
        """Take the hotkey over from any GetCases already running — only
        when this one has a hotkey to take it with.  Returns the channel,
        for :func:`main` to close on the way out, or None."""
        if self._hotkey_listener is None:
            return None
        import single_instance
        channel = single_instance.InstanceChannel(
            app_settings.INSTANCE_PATH, self._newer_instance_started)
        try:
            if channel.claim():
                print("[instance] an older GetCases was running; it has "
                      "handed over the hotkey.")
        except Exception as exc:
            print(f"[instance] could not check for another GetCases: {exc}")
        return channel

    def _newer_instance_started(self) -> None:
        """Called on the instance channel's thread when a newer GetCases has
        started.  Its presses stop being this one's at once; the rest of
        stepping back is the Tk thread's, at its next look for presses."""
        self._hotkey_yielded = True
        self._step_back_requested = True

    def _step_back_for_newer_instance(self) -> None:
        """A newer GetCases answers the hotkey now: give it up here.  With
        nothing of this one on screen — the usual case, a copy left running
        in the background — quit too, rather than linger out of reach; with
        windows open, keep them, and go when the last of them is closed."""
        self._hotkey_yielded = True
        listener, self._hotkey_listener = self._hotkey_listener, None
        # Stopping pynput's event tap is not safe on macOS (see
        # _setup_global_hotkey); there it keeps running, and _on_global_hotkey
        # ignores what it hears.
        if listener is not None and sys.platform != "darwin":
            try:
                listener.stop()
            except Exception:
                pass
        # The browser extension's clicks are the newer one's too: it takes
        # the port as soon as this one lets it go.
        self._stop_browser_bridge()
        # And the taskbar has the newer one's scales.
        self._stop_tray_icon()
        self._close_quick_popup()
        if self._anything_on_screen():
            print("\nA newer GetCases has started and taken over the "
                  "hotkey; this one closes with its last window.")
            return
        print("\nA newer GetCases has started; this one is closing.")
        self._quit_for_newer = True
        try:
            self.root.destroy()
        except tk.TclError:
            pass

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
    #: The kinds of link /open may name — what _follow_brief_action opens.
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
        if getattr(self, "_hotkey_yielded", False):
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
        order, off = _scholar_route_settings()
        return tuple(r for r in order if r not in off and (
            r != "builtin" or self._background_browser_available))

    def _show_scholar_routes_dialog(self) -> None:
        """Settings ▸ Google Scholar Browsers…: the browsers Google Scholar is
        fetched through, the order they are tried in, and which are used at
        all (see GoogleScholarFetcher._get_serialized)."""
        order, off = _scholar_route_settings()

        def saved(order: list, off: list) -> None:
            cfg = load_config()
            cfg["scholar_route_order"] = list(order)
            cfg["scholar_routes_off"] = list(off)
            cfg.pop("scholar_background_browser", None)
            save_config(cfg)
            routes = self._scholar_routes()
            with self._scholar_init_lock:
                if self._scholar is not None:
                    self._scholar.routes = routes
            self._status_var.set(
                "Google Scholar: " + ", then ".join(
                    _SCHOLAR_ROUTE_NAMES[r] for r in routes))

        self._show_route_order_dialog(
            "Google Scholar Browsers", "Browsers for Google Scholar",
            "Tried from the top.  Each shows you Google's CAPTCHA when it asks "
            "for one;\nif a browser can't get the page, or the CAPTCHA is "
            "closed unanswered,\nthe next one is tried.",
            _SCHOLAR_ROUTES, _SCHOLAR_ROUTE_NAMES, order, off,
            missing={"builtin": not self._background_browser_available},
            on_save=saved)

    def _show_eng_rep_routes_dialog(self) -> None:
        """Settings ▸ English Reports Browsers…: the browsers an English
        Reports scan is fetched through from CommonLII, the order they are
        tried in, and which are used at all (see eng_rep_pdf.fetch_pdf)."""
        order, off = eng_rep_route_settings()

        def saved(order: list, off: list) -> None:
            cfg = load_config()
            cfg["engrep_route_order"] = list(order)
            cfg["engrep_routes_off"] = list(off)
            save_config(cfg)
            self._status_var.set(
                "English Reports: " + ", then ".join(
                    eng_rep_pdf.ROUTE_NAMES[r] for r in eng_rep_window.eng_rep_routes()))

        self._show_route_order_dialog(
            "English Reports Browsers", "Browsers for English Reports scans",
            "Tried from the top for a scan not already saved.  The GetCases "
            "browser\nfetches it itself, and comes forward when CommonLII's "
            "check wants you;\nChrome, Edge and Firefox lend the check you "
            "passed in them.\nIf one can't get the scan, or its check is "
            "closed unanswered, the next is tried.",
            eng_rep_pdf.ROUTES, eng_rep_pdf.ROUTE_NAMES, order, off,
            missing={"builtin": not eng_rep_pdf.builtin_available()},
            on_save=saved)

    def _show_route_order_dialog(self, title: str, heading: str, blurb: str,
                                 routes, names: dict, order: list, off: set,
                                 *, missing: dict, on_save) -> None:
        """A Settings dialog ordering *routes* (the browsers a source is
        fetched through, *names* naming them) and turning each on or off:
        *order* and *off* as saved, *missing* the routes not installed here.
        Save hands ``(order, routes turned off)`` to *on_save*."""
        dlg = ui_toplevel(self.root)
        dlg.title(title)
        dlg.resizable(False, False)
        dlg.transient(self.root)
        ensure_modern_ttk_styles(dlg)

        outer = ui_frame(dlg)
        outer.pack(fill="both", expand=True, padx=16, pady=14)
        ui_label(outer, heading, size=14,
                 weight="bold", anchor="w").pack(fill="x")
        ui_label(
            outer, blurb, size=11, muted=True, anchor="w",
        ).pack(fill="x", pady=(2, 10))

        order = list(order)
        on = {r: tk.BooleanVar(master=dlg, value=r not in off)
              for r in routes}
        rows = ui_frame(outer)
        rows.pack(fill="x")

        def draw() -> None:
            for child in rows.winfo_children():
                child.destroy()
            for i, route in enumerate(order):
                row = ui_frame(rows)
                row.pack(fill="x", pady=(0, 6))
                absent = bool(missing.get(route))
                box = ui_checkbox(
                    row, f"{i + 1}.  {names[route]}"
                    + ("  (not installed)" if absent else ""), on[route])
                box.pack(side="left")
                if absent:
                    box.configure(state="disabled")
                down = ui_button(row, "▼", width=34,
                                 command=lambda i=i: move(i, 1))
                down.pack(side="right")
                up = ui_button(row, "▲", width=34,
                               command=lambda i=i: move(i, -1))
                up.pack(side="right", padx=(0, 4))
                ui_button_enable(up, i > 0)
                ui_button_enable(down, i < len(order) - 1)

        def move(i: int, step: int) -> None:
            j = i + step
            if 0 <= j < len(order):
                order[i], order[j] = order[j], order[i]
                draw()

        def save() -> None:
            if not any(var.get() for var in on.values()):
                messagebox.showwarning(
                    title, "Leave at least one browser turned on.",
                    parent=dlg)
                return
            on_save(list(order), [r for r in routes if not on[r].get()])
            dlg.destroy()

        def reset() -> None:
            order[:] = routes
            for var in on.values():
                var.set(True)
            draw()

        draw()
        btns = ui_frame(dlg)
        btns.pack(fill="x", padx=16, pady=(0, 14))
        ui_button(btns, "Save", command=save, primary=True,
                  width=88).pack(side="right")
        ui_button(btns, "Cancel", command=dlg.destroy, width=88).pack(
            side="right", padx=(0, 8))
        ui_button(btns, "Reset to Default", command=reset,
                  width=132).pack(side="left")
        dlg.bind("<Return>", lambda _e: save())
        dlg.bind("<Escape>", lambda _e: dlg.destroy())
        dlg.after(50, dlg.focus_force)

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
        _on_global_hotkey for why nothing but the Tk thread touches Tk.)"""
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
            if kind in _STATUTE_SOURCES:
                # The main window is usually hidden, so a section that
                # can't be opened says so where the reader is looking; and
                # one whose source the app couldn't reach opens on the web.
                _open_statute_action(
                    self.root, action, self._status_var.set, app=self,
                    on_missing=self._notify_lookup_miss,
                    on_unreachable=lambda message: self._open_on_web(
                        action, text, message))
                return
            _follow_brief_action(self, self.root, action,
                                 self._status_var.set, snippet=text)
            return
        if not text:
            return
        self._browser_raise_until = (time.monotonic()
                                     + self._BROWSER_RAISE_SECONDS)
        if not self._open_lookup_query(text):
            self._spotlight_search(text)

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
            label = _STATUTE_SOURCES[kind].spec_label(value)
        except Exception:
            label = text or value
        host = _SOURCE_HOST.get(kind, "its source")
        self._notify_lookup_miss(f"GetCases couldn't reach {host} for "
                                 f"{label}, so it is open in your browser "
                                 "instead.")

    def _spotlight_search(self, query: str) -> None:
        """Open Spotlight with *query* typed in, and run it."""
        if self._quick_popup is not None:
            self._close_quick_popup()
        self._spotlight_toggle_at = 0.0     # not a second press of the key
        self._toggle_quick_search_popup(query=query)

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
        if win is self._quick_popup:
            return                  # Spotlight takes the front by itself
        try:
            win.after(0, lambda: self._bring_to_front(win))
        except tk.TclError:
            pass

    def _bring_to_front(self, win: tk.Misc) -> None:
        try:
            if not win.winfo_exists():
                return
            win.lift()
            if sys.platform == "win32":
                self._win_force_foreground(win)
            elif sys.platform == "darwin":
                _mac_activate_app()
            win.focus_force()
        except tk.TclError:
            pass

    def _spot_knockout_corners(self, popup: tk.Toplevel) -> None:
        """On Windows, punch the popup's square window corners out to
        transparent so the rounded CustomTkinter card reads cleanly over
        whatever is behind it.  Elsewhere this is a no-op — the corners simply
        show the card's own background colour."""
        if sys.platform != "win32":
            return
        key = "#010203"  # a colour the UI never uses, keyed out to transparent
        try:
            popup.configure(bg=key)
            popup.wm_attributes("-transparentcolor", key)
        except tk.TclError:
            pass

    def _close_quick_popup(self) -> None:
        """Take down the spotlight popup (idempotent).  The window is
        withdrawn before it is destroyed: on macOS, destroying the
        borderless ("plain"-style) popup outright can leave it painted on
        screen even though Tk has forgotten it — pressing the hotkey then
        looks like the spotlight "didn't close" (and the next press, which
        creates a fresh popup over the ghost, like it closed and instantly
        reopened).  Withdrawing unmaps it first, so every close path
        actually clears the screen."""
        popup, self._quick_popup = self._quick_popup, None
        if popup is None:
            return
        for step in (popup.withdraw, popup.destroy):
            try:
                step()
            except tk.TclError:
                pass

    def _mac_return_focus(self) -> None:
        """macOS: after the spotlight (or its not-found toast) closes with
        no other window showing, hide the app so the previous application
        becomes frontmost again.  The popup activated this app to type
        into; cancelling it would otherwise leave a window-less app
        holding the keyboard, and hiding also takes any window the Aqua
        compositor left behind off the screen.  No-op on other platforms,
        or while any of this app's windows is visible."""
        if sys.platform != "darwin":
            return
        stack = [self.root]
        while stack:
            w = stack.pop()
            try:
                if (isinstance(w, (tk.Tk, tk.Toplevel))
                        and w.state() == "normal"):
                    return
                stack.extend(w.winfo_children())
            except tk.TclError:
                continue
        try:
            from AppKit import NSApplication
            NSApplication.sharedApplication().hide_(None)
        except Exception:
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

    #: How long typing pauses before Spotlight suggests for what is typed.
    _SUGGEST_AFTER_MS = 30

    #: The cases saved in the opinion database, once read.
    _saved_cases: "Optional[saved_cases.SavedCases]" = None

    def _read_saved_cases(self) -> None:
        """Read the names of the cases in the opinion database, off the Tk
        thread: the database can be busy saving one."""
        def run() -> None:
            try:
                db = self._get_opinion_db()
                if db is not None:
                    self._saved_cases = saved_cases.SavedCases(
                        db.saved_cases())
            except Exception as exc:
                print(f"[spotlight-db] saved cases not read: {exc}")

        threading.Thread(target=run, daemon=True).start()

    def _suggested_cases(self, text: str) -> list:
        """The cases Spotlight suggests for *text*: the Supreme Court's, and
        after them those of other courts read before."""
        limit = 6
        # Until the index has been read there is nothing to suggest, and
        # typing does not wait for it.
        court = scotus_index.suggest(text, limit) if scotus_index.ready() else []
        read = self._saved_cases.suggest(text) if self._saved_cases else []
        return court[:limit - len(read)] + read

    def _open_suggested_case(self, case) -> None:
        """Open a case suggested: one of the Supreme Court index as its
        citation typed in full would be, a saved one from the database."""
        self._close_quick_popup()
        if isinstance(case, saved_cases.SavedCase):
            self._open_saved_opinion(
                self._get_opinion_db(), case.scholar_id, case.cite,
                {"caseName": case.name, "citation": list(case.cites),
                 "dateFiled": f"{case.year}-01-01" if case.year else "",
                 "court_id": case.court})
        else:
            self._open_lookup_query(f"{case.name}, {case.cite}")

    def _open_saved_opinion(self, db, scholar_id: str, cite: str,
                            item: dict) -> None:
        """Open an opinion the database holds, raced like any other case (see
        _CaseOpenRace): the saved text is at hand at once, by its own Scholar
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
                self._post_root(self._spotlight_notify,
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

    def _spotlight_suggestions(
            self, popup: tk.Toplevel, border, entry, entry_var: tk.StringVar,
            size: "tuple[int, int]") -> "spotlight_suggest.SuggestionPanel":
        """The cases suggested under Spotlight's field while a query is
        typed, until it is searched for."""
        width, height = size
        left = (popup.winfo_screenwidth() - width) // 2
        top = popup.winfo_screenheight() // 3

        def row(case) -> dict:
            if isinstance(case, saved_cases.SavedCase):
                return {
                    "court": badge_text(case.court),
                    "color": badge_color(case.court),
                    "name": case.name,
                    "detail": respace_reporter_in_cite(case.cite),
                    "snippet": "Opened before", "year": case.year,
                }
            caption = case.caption if case.caption != case.name else ""
            return {
                "court": badge_text(SCOTUS_COURT_ID),
                "color": badge_color(SCOTUS_COURT_ID),
                "name": case.name, "detail": case.full_cite,
                "snippet": normal_case_caption(caption[:110]),
                "year": case.year,
            }

        def fill(case) -> None:
            entry_var.set(case.name)
            entry.icursor(tk.END)

        def resize(rows_height: int) -> None:
            below = rows_height + 10 if rows_height else 0
            popup.geometry(f"{width}x{height + below}+{left}+{top}")

        panel = spotlight_suggest.SuggestionPanel(
            border, suggest=self._suggested_cases,
            open_case=self._open_suggested_case,
            fill=fill, row=row, resize=resize,
            make_list=lambda frame: SpotlightList(frame, width=width - 4),
            background=UI["window"] if widgets.CTK_AVAILABLE else "#f0f0f0",
            pack={"fill": "both", "expand": True, "padx": 2, "pady": (0, 8)})

        pending = [None]

        def refresh() -> None:
            pending[0] = None
            if self._spotlight_results_frame is None:
                panel.show_for(entry_var.get())

        def typed(*_args) -> None:
            # Once for a burst of keystrokes, when they pause.
            if pending[0] is not None:
                popup.after_cancel(pending[0])
            pending[0] = popup.after(self._SUGGEST_AFTER_MS, refresh)

        entry_var.trace_add("write", typed)
        return panel

    def _toggle_quick_search_popup(
            self, pressed_at: "Optional[float]" = None,
            query: str = "") -> None:
        # *query*: opening, type it in and run it (see _spotlight_search).
        # One press = one toggle: a duplicate hotkey delivery (macOS event
        # taps can fire twice for one chord) would close the popup and
        # immediately reopen it, so a burst within the debounce window is
        # a single toggle.  Measured from when the key was pressed, where
        # that is known — not from when the Tk thread got to it.
        now = time.monotonic() if pressed_at is None else pressed_at
        if now - self._spotlight_toggle_at < 0.3:
            return
        self._spotlight_toggle_at = now
        if self._quick_popup is not None:
            self._close_quick_popup()
            self._mac_return_focus()
            return

        popup = tk.Toplevel(self.root)
        self._quick_popup = popup
        self._warm_for_lookup()
        self._warm_name_indexes()
        self._read_saved_cases()
        # Reset the consecutive-empty-Return counter and dropdown generation
        # each time a fresh popup opens.
        self._spotlight_empty_returns = 0
        self._spotlight_generation = 0
        self._spotlight_results_frame = None
        # Borderless spotlight window.  On macOS an overrideredirect window
        # can never become the *key* window under Aqua Tk — the insertion
        # cursor blinks but every keystroke still goes to the previous app —
        # so the borderless look comes from the (unsupported-but-stable)
        # "plain" Mac window style instead, which does accept key focus.
        if sys.platform == "darwin":
            try:
                popup.tk.call("::tk::unsupported::MacWindowStyle",
                              "style", popup._w, "plain", "none")
            except tk.TclError:
                popup.overrideredirect(True)
        else:
            popup.overrideredirect(True)
        popup.attributes("-topmost", True)

        entry_var = tk.StringVar()

        if widgets.CTK_AVAILABLE:
            # Modern spotlight: a rounded, themed card with a large search
            # field.  `border` is the card into which the results dropdown packs
            # itself later, mirroring the plain-Tk layout below.
            ensure_modern_theme()
            pw, ph = 600, 66
            popup.configure(bg=UI["window"])
            self._spot_knockout_corners(popup)
            border = ctk.CTkFrame(
                popup, corner_radius=16, fg_color=UI["window"],
                border_width=2, border_color=UI["float_border"],
            )
            border.pack(fill="both", expand=True)
            bar = ctk.CTkFrame(border, corner_radius=12, fg_color=UI["surface"])
            bar.pack(fill="x", padx=12, pady=12)
            ctk.CTkLabel(
                bar, text="⚖", font=ui_font(20), text_color=UI["muted"],
                width=26,
            ).pack(side="left", padx=(12, 0))
            entry = ctk.CTkEntry(
                bar, textvariable=entry_var, font=ui_font(17),
                placeholder_text="Search cases, citations, statutes…",
                border_width=0, fg_color="transparent",
                text_color=UI["text"], height=42,
            )
            entry.pack(side="left", fill="x", expand=True, padx=(4, 12), pady=6)
            focus_target = entry._entry
        else:
            pw, ph = 520, 48
            popup.configure(bg="#888888")
            border = tk.Frame(popup, bg="#888888")
            border.pack(fill="both", expand=True)
            inner = tk.Frame(border, bg="#ffffff", padx=10, pady=6)
            inner.pack(fill="both", expand=True, padx=2, pady=2)
            tk.Label(
                inner, text="Search CourtListener:", bg="#ffffff",
                fg="#555555", font=("TkDefaultFont", 11),
            ).pack(side="left", padx=(0, 6))
            entry = tk.Entry(
                inner, textvariable=entry_var, font=("TkDefaultFont", 13),
                relief="flat", bg="#ffffff",
            )
            entry.pack(side="left", fill="x", expand=True)
            focus_target = entry

        sx = popup.winfo_screenwidth()
        sy = popup.winfo_screenheight()
        popup.geometry(f"{pw}x{ph}+{(sx - pw) // 2}+{sy // 3}")

        def _submit(_e=None) -> None:
            query = entry_var.get().strip()
            if not query:
                # Empty search bar: open the main window only on the second
                # consecutive Return (a deliberate "show me everything").
                self._spotlight_empty_returns += 1
                if self._spotlight_empty_returns >= 2:
                    self._open_main_from_spotlight(popup)
                return
            self._spotlight_empty_returns = 0
            if suggestions.open_picked():
                return
            suggestions.hide()

            # 1-2. A citation, of any kind Spotlight reads, opens at once.
            if self._open_lookup_query(query,
                                       before_open=self._close_quick_popup):
                return

            # 3. Fallback: show spotlight dropdown with search results
            # (keep the popup alive — it expands into the dropdown)
            self._show_spotlight_dropdown(popup, border, entry, query)

        def _dismiss(_e=None) -> None:
            self._close_quick_popup()
            self._mac_return_focus()

        # Return, Up and Down are bound once, here, and passed to the handler
        # of the moment in popup._spotlight_keys, which the results dropdown
        # takes over (see _show_spotlight_dropdown).  CTkEntry.bind always
        # adds a binding rather than replacing one, so a dropdown binding its
        # own on every search piled one more handler onto the entry each
        # time: each Return then ran the search again from every dropdown
        # shown before it — one Scholar search, then two, then four.
        popup._spotlight_keys = {
            "<Return>": _submit,
            "<Down>": lambda _e: suggestions.move(1) and "break",
            "<Up>": lambda _e: suggestions.move(-1) and "break",
        }
        suggestions = self._spotlight_suggestions(popup, border, entry,
                                                  entry_var, (pw, ph))
        entry.bind("<Tab>", lambda _e: suggestions.fill_in() and "break")

        def _key(sequence: str):
            def handle(e):
                handler = popup._spotlight_keys.get(sequence)
                return handler(e) if handler is not None else None
            return handle

        for sequence in ("<Return>", "<Up>", "<Down>"):
            entry.bind(sequence, _key(sequence))
        entry.bind("<Escape>", _dismiss)
        # For the results dropdown, which takes Return over once it shows: a
        # query edited there is still read the way a fresh one is here.
        popup._spotlight_submit = _submit

        def _grab_focus(attempt: int = 0) -> None:
            try:
                popup.deiconify()
                popup.lift()
                if not popup.winfo_viewable():
                    if attempt < 25:
                        popup.after(20, lambda: _grab_focus(attempt + 1))
                    return
                # On Windows, Tk's focus_force cannot steal the foreground
                # from another process (the OS foreground-lock blocks it),
                # so go through the Win32 API on the real top-level HWND.
                if sys.platform == "win32":
                    self._win_force_foreground(popup)
                elif sys.platform == "darwin":
                    # The hotkey fires while another app is frontmost, and
                    # focus_force only moves focus *within* this app — the
                    # Python app itself must be activated or the popup's
                    # cursor blinks without receiving a single keystroke.
                    _mac_activate_app(allow_osascript=(attempt == 0))
                popup.focus_force()
                # `focus_target` is the real Tk entry — for a CustomTkinter
                # field that is the internal widget wrapped by CTkEntry, which is
                # also what `focus_get` reports, so the identity check below holds.
                focus_target.focus_force()
                focus_target.icursor(tk.END)
                try:
                    focus_target.select_range(0, tk.END)
                except tk.TclError:
                    pass
                # The entry may not hold keyboard focus on the first try;
                # retry until it does (or we run out of attempts).
                if popup.focus_get() is not focus_target and attempt < 25:
                    popup.after(20, lambda: _grab_focus(attempt + 1))
            except tk.TclError:
                pass

        popup.after(10, _grab_focus)
        if query:
            entry_var.set(query)
            popup.after(30, _submit)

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
            _open_statute_action(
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
            _open_statute_action(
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
        detected = _spotlight_case_action(query)
        if detected and detected[2][0] != "cite":
            before_open()
            _follow_brief_action(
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
            # Every source came back empty at once (see _CaseOpenRace): the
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
        chosen = _choose_cited_case(host, cite, cases,
                                    bring_to_front=self._bring_to_front,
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
        chosen = _choose_cited_case(self.root, cite, cases,
                                    bring_to_front=self._bring_to_front,
                                    name=name)
        if chosen is None:
            return
        self._open_typed_case_citation(
            query, chosen["name"], cite, pin, chosen.get("year", ""),
            fetcher, client, choose=False)

    def _open_main_from_spotlight(
        self, popup: tk.Toplevel, query: str = "",
    ) -> None:
        """Close the spotlight popup and bring up the full search window,
        optionally seeding and running *query*."""
        self._close_quick_popup()
        self._ensure_root_exists()
        self.root.deiconify()
        self.root.lift()
        if sys.platform == "win32":
            self._win_force_foreground(self.root)
        self.root.focus_force()
        self._query_entry.focus_set()
        if query:
            self._query_var.set(query)
            self._do_search()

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
        self._spotlight_notify(message, duration_ms=8000)

    def _spotlight_notify(self, message: str,
                          duration_ms: int = 4000) -> None:
        """Transient toast in the spotlight's spot, for a spotlight lookup
        that ends with nothing to open.  By then the popup is long closed
        and the main window is often hidden, so a status-bar note would go
        unseen and the app would just go quiet.  Display-only: it never
        takes focus; a click dismisses it, and it dismisses itself after a
        few seconds."""
        self._status_var.set(message)
        try:
            toast = tk.Toplevel(self.root)
            toast.overrideredirect(True)
            toast.attributes("-topmost", True)
            pw, ph = (600, 64) if widgets.CTK_AVAILABLE else (520, 48)
            sx = toast.winfo_screenwidth()
            sy = toast.winfo_screenheight()
            toast.geometry(f"{pw}x{ph}+{(sx - pw) // 2}+{sy // 3}")
            if widgets.CTK_AVAILABLE:
                ensure_modern_theme()
                toast.configure(bg=UI["window"])
                self._spot_knockout_corners(toast)
                card = ctk.CTkFrame(
                    toast, corner_radius=16, fg_color=UI["window"],
                    border_width=2, border_color=UI["float_border"],
                )
                card.pack(fill="both", expand=True)
                ctk.CTkLabel(
                    card, text=message, font=ui_font(14),
                    text_color=UI["muted"], anchor="center",
                ).pack(fill="both", expand=True, padx=16, pady=12)
            else:
                toast.configure(bg="#888888")
                inner = tk.Frame(toast, bg="#ffffff", padx=12, pady=8)
                inner.pack(fill="both", expand=True, padx=2, pady=2)
                tk.Label(
                    inner, text=message, bg="#ffffff", fg="#555555",
                    font=("TkDefaultFont", 12), anchor="center",
                ).pack(fill="both", expand=True)

            def dismiss(_e=None) -> None:
                try:
                    toast.withdraw()
                    toast.destroy()
                except tk.TclError:
                    pass
                self._mac_return_focus()

            bind_recursive(toast, "<Button-1>", dismiss)
            toast.after(duration_ms, dismiss)
        except tk.TclError:
            pass

    def _show_spotlight_dropdown(self, popup: tk.Toplevel, border, entry,
                                 query: str) -> None:
        """Expand the popup into a dropdown of *query*'s results, streaming in
        from every source searched (see spotlight_search)."""
        new_scholar_request(getattr(self, "_scholar", None))

        # A fresh search retracts any dropdown still showing from the previous
        # query: bump the generation token so stale background callbacks are
        # ignored, and tear down the old results frame.
        self._spotlight_generation += 1
        generation = self._spotlight_generation
        if self._spotlight_results_frame is not None:
            try:
                self._spotlight_results_frame.destroy()
            except tk.TclError:
                pass

        def open_row(row: dict) -> None:
            self._close_quick_popup()
            row["open_fn"]()

        search = SpotlightSearch(
            self, query,
            current=lambda: generation == self._spotlight_generation,
            has_scholar=_SCHOLAR_AVAILABLE)
        # Return on a query edited over the results reads it the way the search
        # bar reads a fresh one: a citation opens its case ("Ex parte Merryman,
        # 17 F. Cas. 144"), a statute its section, and only a plain query is
        # searched for.
        self._spotlight_results_frame = search.show(
            popup, border, entry, open_row=open_row,
            submit=popup._spotlight_submit).frame

    @staticmethod
    def _win_force_foreground(popup: tk.Misc) -> bool:
        """Force *popup* to the foreground on Windows, defeating the
        foreground-lock that stops a background process from stealing focus.

        Returns True if the window became the foreground window.  Several
        Win32 quirks are handled here that the naive approach gets wrong:

          * 64-bit window handles must be passed through ``wintypes.HWND``
            argtypes or ctypes truncates them to 32 bits, corrupting the
            handle so ``SetForegroundWindow`` silently fails.
          * the real OS top-level window is obtained with ``GetAncestor``
            from ``winfo_id`` (``wm_frame`` is unreliable on Windows).
          * the system foreground-lock timeout is temporarily set to 0 so
            the call is honored even though we're not the active app.
        """
        try:
            import ctypes
            from ctypes import wintypes
        except Exception:
            return False

        try:
            user32 = ctypes.windll.user32
            kernel32 = ctypes.windll.kernel32

            # Signatures — critical so 64-bit HWNDs survive the call.
            user32.GetForegroundWindow.restype = wintypes.HWND
            user32.GetWindowThreadProcessId.argtypes = [
                wintypes.HWND, ctypes.POINTER(wintypes.DWORD)
            ]
            user32.GetWindowThreadProcessId.restype = wintypes.DWORD
            user32.AttachThreadInput.argtypes = [
                wintypes.DWORD, wintypes.DWORD, wintypes.BOOL
            ]
            user32.AttachThreadInput.restype = wintypes.BOOL
            user32.BringWindowToTop.argtypes = [wintypes.HWND]
            user32.SetForegroundWindow.argtypes = [wintypes.HWND]
            user32.SetForegroundWindow.restype = wintypes.BOOL
            user32.SetActiveWindow.argtypes = [wintypes.HWND]
            user32.SetActiveWindow.restype = wintypes.HWND
            user32.SetFocus.argtypes = [wintypes.HWND]
            user32.SetFocus.restype = wintypes.HWND
            user32.GetAncestor.argtypes = [wintypes.HWND, wintypes.UINT]
            user32.GetAncestor.restype = wintypes.HWND
            user32.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
            user32.IsIconic.argtypes = [wintypes.HWND]
            user32.SystemParametersInfoW.argtypes = [
                wintypes.UINT, wintypes.UINT, ctypes.c_void_p, wintypes.UINT
            ]
            user32.SystemParametersInfoW.restype = wintypes.BOOL

            GA_ROOT = 2
            SW_SHOW, SW_RESTORE = 5, 9
            SPI_GETFGLOCK, SPI_SETFGLOCK = 0x2000, 0x2001
            SPIF_SENDCHANGE = 0x0002

            # winfo_id() can be a child wrapper; GetAncestor gives the
            # actual OS top-level window SetForegroundWindow expects.
            hwnd = user32.GetAncestor(wintypes.HWND(popup.winfo_id()), GA_ROOT)
            if not hwnd:
                hwnd = popup.winfo_id()

            user32.ShowWindow(
                hwnd, SW_RESTORE if user32.IsIconic(hwnd) else SW_SHOW
            )

            # Clear the foreground-lock timeout for the duration of the call.
            old_timeout = wintypes.DWORD(0)
            user32.SystemParametersInfoW(
                SPI_GETFGLOCK, 0, ctypes.byref(old_timeout), 0
            )
            user32.SystemParametersInfoW(
                SPI_SETFGLOCK, 0, ctypes.c_void_p(0), SPIF_SENDCHANGE
            )

            fg_win = user32.GetForegroundWindow()
            fg_thread = user32.GetWindowThreadProcessId(fg_win, None)
            our_thread = kernel32.GetCurrentThreadId()

            attached = False
            if fg_thread and fg_thread != our_thread:
                attached = bool(
                    user32.AttachThreadInput(fg_thread, our_thread, True)
                )
            user32.BringWindowToTop(hwnd)
            user32.SetForegroundWindow(hwnd)
            user32.SetActiveWindow(hwnd)
            user32.SetFocus(hwnd)
            if attached:
                user32.AttachThreadInput(fg_thread, our_thread, False)

            # Restore the user's original foreground-lock timeout.
            user32.SystemParametersInfoW(
                SPI_SETFGLOCK, 0,
                ctypes.c_void_p(old_timeout.value), SPIF_SENDCHANGE,
            )
            return bool(user32.GetForegroundWindow() == hwnd)
        except Exception:
            return False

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
                            inside_checked: bool = False,
                            scholar: bool = True) -> bool:
        """Follow a citation clicked *inside a PDF* to the cited case's own
        PDF, in a viewer window of its own.

        The case's name is read off ``snippet`` — the highlighted citation,
        "NetChoice, LLC v. Fitch, 145 S. Ct. 2658" — unless the caller already
        has it on its own (a search result's caption, the name a Google
        Scholar link carries), in which case it comes as ``name``.  It is what
        picks the case when more than one begins on the cited page.

        Reading a scan and clicking through it, the reader is after the cited
        opinion as it was printed — so the scan is looked for first, by the
        routes the PDF button already uses (see ``_resolve_pdf_url``): the
        official U.S. Reports scan whenever a U.S. cite is known — including
        one recovered through CourtListener's parallel citations from a
        Supreme Court Reporter or nominative cite — the Harvard
        static.case.law scan for everything else, supremecourt.gov's
        slip-opinion archive for a decision too recent to be in any reporter
        (matched on its docket), and CourtListener's own stored copy last.

        ``fallback`` runs when none of them has a scan, so a citation with no
        PDF anywhere opens as text exactly as clicking it always did.  Returns
        whether the lookup was started; it finishes on a worker thread.

        A U.S. Reports page of orders is the exception.  Every case on it bears
        its citation, so the case a name picks out opens, named for itself;
        where the link names no case, ``context_name`` (the case the reader is
        in) may — "We granted certiorari, 498 U. S. 807", in California v.
        Acevedo, is Acevedo's own grant, one of eleven on that page.  It is
        used for nothing else.  With neither, the page itself opens named for
        no case, since any text behind it would be one order's — unless
        *ask_orders*: a citation typed into Spotlight on its own has no case
        it was read in to say which, and the reader picks the order instead.
        A page that is not all orders asks which of its cases is meant.

        ``race``: the way Spotlight and the search results open a case — the
        scan and every text looked for at once, and whichever of the scan and
        Google Scholar's text arrives first opened (see _CaseOpenRace).  The
        lookup below is then its scan lane.  ``year`` (from the citation's
        parenthetical), ``scholar_url`` (a Scholar result's own page) and
        ``known_item`` (a CourtListener result's cluster) are what the click
        already knows; ``race_fallback``, when given, runs instead of
        ``fallback`` if nothing anywhere has the case.  ``prefer_scan``: the
        scan opens wherever there is one, the text only when there is none
        (a citation followed out of a document; see _CaseOpenRace).
        ``scholar=False``: the race does not ask Google Scholar, which has
        said it has no copy of the case (see reporter_open_case).

        ``context_year``: the year of the opinion the citation was read in.
        One older than :data:`PAGE_INSIDE_CASE_BEFORE` may cite a case by a
        page inside it — Corfield v. Coryell's "8 Johns. 435" is Putnam v.
        Wyley, 8 Johns. 432 — so where no case begins at the page, the one
        static.case.law's volume says runs over it opens, at that page (see
        case_law_case_containing_page).  So does a citation by a reporter's
        own name, read anywhere: "9 Wheaton 204" is Gibbons v. Ogden, 22 U.S.
        1, at 204.  The volume's list is read first, on
        a thread of its own, and the lookup begins again by the case's own
        citation (``inside_checked``).
        """
        kind, value = action if isinstance(action, tuple) else ("", "")
        if kind != "cite":
            return False
        cite, _, pin = str(value).partition("@")
        cite = cite.strip()
        if not cite:
            return False
        # A search result's caption can carry the search's <mark> highlights.
        name = (re.sub(r"<[^>]+>", "", name or "").strip()
                or citation_link_name(snippet, cite))
        client = self._get_client() if self._token_var.get().strip() else None

        def safe_status(text: str) -> None:
            try:
                status(text)
            except tk.TclError:
                pass

        year_read = str(context_year or "").strip()[:4]
        # A reporter cited by its own name rather than the official series it
        # became ("9 Wheat. 204", "19 Pick. 234") is an old citation wherever
        # it is read, Spotlight included.
        if not inside_checked and (
                (year_read.isdigit()
                 and int(year_read) < PAGE_INSIDE_CASE_BEFORE)
                or official_series_cites(cite)):
            def check_page() -> None:
                onward, onward_name = action, name
                try:
                    inside = case_law_case_containing_page(cite, name)
                except Exception as exc:
                    print(f"[cite-pdf] reading {cite!r}'s volume failed: "
                          f"{exc}")
                    inside = None
                if inside:
                    first, held = inside
                    page = CITE_PARSE_RE.match(cite).group(3)
                    onward = ("cite", f"{first}@{pin or page}")
                    onward_name = name or held

                def go_on() -> None:
                    self.open_cited_case_pdf(
                        parent, onward, snippet, status, fallback,
                        name=onward_name, context_name=context_name,
                        ask_orders=ask_orders, race=race, year=year,
                        scholar_url=scholar_url, known_item=known_item,
                        race_fallback=race_fallback, prefer_scan=prefer_scan,
                        context_year=context_year, inside_checked=True,
                        scholar=scholar)

                self._post_root(go_on)

            safe_status(f"Opening {name or cite}…")
            threading.Thread(target=check_page, daemon=True).start()
            return True

        label = name or cite
        # Slow to come, the case gets a window of its own saying what is
        # being tried, where it will open (see LoadWatch); the lookup runs on
        # a thread of its own, so the window it was clicked in goes on
        # answering meanwhile.
        watch = self.watch_load(
            parent, f"{name}, {cite}" if name and cite not in name
            else label, cite=cite)
        # The race this lookup is the scan lane of, if any — let go of when
        # the reader is asked which case is meant, whose pick opens as a scan
        # always has.
        lanes = {"race": None}
        if race:
            lanes["race"] = _CaseOpenRace(
                self, parent, cite=cite, name=name, pin=pin, year=year,
                client=client,
                fetcher=(self._get_scholar()
                         if _SCHOLAR_AVAILABLE and scholar else None),
                watch=watch, status=safe_status, action=action,
                snippet=snippet, scholar_url=scholar_url, item=known_item,
                on_nothing=race_fallback or fallback,
                prefer_scan=prefer_scan)

        def give_up(reason: str) -> None:
            if lanes["race"] is not None:
                lanes["race"].scan_missing(reason)
                return
            safe_status(reason)
            if watch.cancelled:
                return          # the reader stopped waiting for it
            if fallback is None:
                watch.fail("No scan of it could be found.")
                return
            watch.to_text("No scan of it could be found — looking for its "
                          "text instead…")
            try:
                fallback()
            except tk.TclError:
                pass
            if not watch.claimed:
                # Opened some way that will not say how it ends: this watch
                # has nothing more it can tell.
                watch.finish()

        safe_status(f"Opening {label}…" if race
                    else f"Looking for a PDF of {label}…")

        def find() -> None:
            url = ""
            item: dict = {}
            racing = lanes["race"]
            # A reporter named by a name two books share — "1 Charlton 13",
            # "1 Dud. 7" — with a case at the page in more than one, and
            # nothing to say which: the reader picks.  The first used to
            # open, whichever case was meant.
            try:
                readings = readings_to_ask(cite, name, year, year_read)
            except Exception as exc:
                print(f"[cite-pdf] reading {cite!r}'s books failed: {exc}")
                readings = []
            if watch.cancelled:
                return
            if readings:
                mates = [CaseLawPdfChoice(cite=o.cite, url=o.url, pick=True,
                                           opinion=o) for o in readings]
                self._post_root(lambda: ask(mates, {"citation": [cite]}))
                return
            try:
                # Racing, a U.S. cite that came with its case's name has its
                # official scan looked for before CourtListener answers; the
                # record CourtListener does give is shared with the text lanes.
                found = (racing.official_scan() or racing.case_law_scan()
                         if racing is not None else None)
                if found is not None:
                    item, url = found
                else:
                    item = (racing.cl_item() if racing is not None
                            else self._cited_case_pdf_item(
                                client, cite, name,
                                year=str(year or "").strip()[:4]))
                    if racing is not None:
                        racing.use_us_cite(item)
                    if context_name and not name:
                        item["_context_name"] = context_name
                    if ask_orders:
                        item["_ask_orders"] = True
                    url = self._resolve_pdf_url(client, item) or ""
            except Exception as exc:
                print(f"[cite-pdf] resolving {cite!r} failed: {exc}")
            if watch.cancelled:
                return
            # Several cases begin on the U.S. Reports page, none an order the
            # name picks out: the reader picks, as on any other shared page —
            # nothing opened before.
            opinions = list(item.get("_page_mate_opinions") or [])
            if not url and len(opinions) > 1:
                mates = [CaseLawPdfChoice(cite=cite, url=o.url, pick=True,
                                           opinion=o) for o in opinions]
                self._post_root(lambda: ask(mates, item))
                return
            if not url and item.get("_page_mates"):
                message = (f"{item['_page_mates']} cases begin at {cite} — "
                           "can't tell which, so nothing opened")

                def refuse() -> None:
                    if lanes["race"] is not None:
                        lanes["race"].scan_refused(message)
                        return
                    # The load's window says it, or the reader is told
                    # (see LoadWatch.fail).
                    safe_status(message)
                    watch.fail(message)

                self._post_root(refuse)
                return
            # Several cases begin on the page, and nothing said which is meant
            # — the citation came bare ("18 F. App'x 81"), or with a name none
            # of them answers to: the reader picks.  The first used to open,
            # whichever case it was.
            mates = choices_to_ask(item.get("_case_law_pdf_choices"), url)
            if mates:
                self._post_root(lambda: ask(mates, item))
                return
            open_scan(url, item)

        def open_scan(url: str, item: dict, picked: str = "",
                      picked_cite: str = "") -> None:
            racing = lanes["race"]
            fetched = None
            if url:
                try:
                    # The download sent ahead may be this very one, and a
                    # scan opened before may be kept on disk.
                    fetched = shared_pdf_bytes(url, client=client,
                                                timeout=30)
                except Exception as exc:
                    print(f"[cite-pdf] fetching {url} failed: {exc}")
            if watch.cancelled:
                return
            if fetched is None:
                self._post_root(
                    lambda: give_up(f"No PDF found for {label} — "
                                    "opening the text instead."))
                return
            data, final_url = fetched
            # Measured here rather than as the viewer opens on the Tk thread,
            # where a long scan would hold up every window for seconds.
            meta = pdf_pane.measure_pdf_pages(data)
            if watch.cancelled:
                return
            # An order picked off a page of them is named for its own case;
            # the page shown for no one order in it, for none.
            shown_name = picked or (
                "" if item.get("_orders_page")
                else name or str(item.get("_order_name") or ""))
            if racing is not None:
                racing.scan_found(data, final_url, meta, item, shown_name)
                return
            # A case picked from the books a shared reporter name may mean is
            # shown by its own book's citation (see readings_to_ask).
            shown_cite = picked_cite or cite
            shown_action = (("cite", f"{picked_cite}@{pin}" if pin
                             else picked_cite) if picked_cite else action)
            # The cluster this scan was found through is worth keeping: it is
            # what the T button falls back to when Google Scholar has no copy
            # of the case, and it saves looking the citation up a second time.
            self._post_root(
                lambda: self._show_cited_case_pdf(
                    parent, data, final_url, shown_cite, pin, shown_name,
                    shown_action, snippet, safe_status, cl_item=item,
                    watch=watch, page_meta=meta,
                )
            )

        def ask(mates: list, item: dict) -> None:
            """Which of the page's cases, asked on the Tk thread; the one
            picked is fetched and opened as a found scan would be."""
            if watch.cancelled:
                return
            racing = lanes["race"]
            if racing is not None:
                if not racing.may_ask():
                    # A text has opened already: its P finds the pages.
                    racing.scan_missing("several cases begin there")
                    return
                lanes["race"] = None
            try:
                host = parent if parent.winfo_exists() else self.root
            except (AttributeError, tk.TclError):
                host = self.root
            chosen = choose_case_law_page_opinion(
                host, [c.opinion for c in mates], cite,
                bring_to_front=self._bring_to_front)
            if chosen is None:
                safe_status("Case selection cancelled.")
                watch.finish()
                return
            picked = (case_law_files.case_law_opinion_name(chosen)
                      or str(getattr(chosen, "name", "") or ""))
            # What the scan's T button looks the text up by: the case picked,
            # not whatever the bare citation could not tell apart — nor a
            # CourtListener record of another case at the citation.
            if picked:
                known = str(item.get("caseName") or item.get("case_name")
                            or "")
                item = (dict(item, caseName=picked)
                        if not known or is_the_named_case(picked, known)
                        else {"citation": list(item.get("citation") or []),
                              "caseName": picked})
            # One of the books a shared name may mean: by its own citation
            # ("1 T.U.P. Charlt. 13"), not the name it shares ("1 Charlton").
            picked_cite = str(getattr(chosen, "cite", "") or "")
            if picked_cite:
                item = dict(item, citation=[picked_cite])

            def go() -> None:
                with reporting_to(watch):
                    try:
                        open_scan(chosen.url, item, picked, picked_cite)
                    except Exception as exc:
                        print(f"[cite-pdf] opening {chosen.url} failed: {exc}")
                        problem = str(exc) or type(exc).__name__
                        self._post_root(lambda: watch.fail(
                            f"Something went wrong: {problem}"))

            threading.Thread(target=go, daemon=True).start()

        def run() -> None:
            with reporting_to(watch):
                try:
                    find()
                except Exception as exc:     # never leave a window waiting
                    print(f"[cite-pdf] looking for {cite!r} failed: {exc}")
                    problem = str(exc) or type(exc).__name__
                    if lanes["race"] is not None:
                        lanes["race"].scan_missing(problem)
                        return
                    self._post_root(lambda: (
                        safe_status(f"Could not open {label}: {problem}"),
                        watch.fail(f"Something went wrong: {problem}")))

        threading.Thread(target=run, daemon=True).start()
        if lanes["race"] is not None:
            lanes["race"].start()
        return True

    def reporter_open_case(self, parent, item: Optional[dict] = None,
                           cite: str = "", name: str = "",
                           fallback=None, scholar_url: str = "",
                           year: str = "", scholar: bool = True) -> bool:
        """Open a case clicked in a list of search results: its scan and its
        text looked for at once, and whichever of the scan and Google
        Scholar's text comes first opened (see _CaseOpenRace).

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
        """Open a Supreme Court opinion straight from supremecourt.gov — a
        slip opinion, or the separate writings on an order — in the viewer
        every other Supreme Court opinion opens in: the pages with their
        strip, the text a press of T away, the case's details a press of s.

        ``citation`` is the Court's own: "609 U.S. 422" once the page is
        fixed, before that "609/2" (the preliminary print it will be in),
        shown as "609 U.S. ___".  The text is found by name and ``decided``
        (see _warm_case_text), ``writing`` "order" for an order's separate
        writings.  A link to a page of its PDF — a writing partway into an
        order's file ("26a305_4g15.pdf#page=2"), or into a preliminary
        print's whole orders section ("606US2PP_Ord.pdf#page=143") — opens at
        that page."""
        status = status or self._safe_root_status
        paged = re.fullmatch(r"(\d+)\s*U\.\s?S\.\s*(\d+)", citation.strip())
        volume = re.fullmatch(r"(\d+)/\d+", citation.strip())
        if paged:
            cite = f"{paged.group(1)} U.S. {paged.group(2)}"
        elif volume:
            cite = f"{volume.group(1)} U.S. ___"
        else:
            cite = f"No. {docket}" if docket else ""
        pdf_url = url.partition("#")[0]
        start = pdf_link_page_index(url)
        item = {"caseName": name, "court_id": SCOTUS_COURT_ID,
                "dateFiled": decided, "docketNumber": docket,
                "citation": [cite] if paged else []}
        status(f"Opening {name}…")
        watch = self.watch_load(parent, name or cite, cite=cite)

        def fetch() -> None:
            try:
                # The page is numbered in the PDF as published, cover and
                # all: the cover comes out once the page it moves is known.
                fetched = pdf_fetch.fetch_pdf_bytes(pdf_url, timeout=45,
                                           keep_cover=bool(start))
            except Exception as exc:
                print(f"[scotus] fetching {pdf_url} failed: {exc}")
                fetched = None
            if watch.cancelled:
                return
            if fetched is None:
                failure = f"Could not load {name} from supremecourt.gov."
                self._post_root(lambda: (status(failure),
                                         watch.fail(failure)))
                return
            data, final_url = fetched
            first = start
            if first:
                clean = strip_preliminary_print_cover(data)
                first = max(0, first - (pdf_page_total(data)
                                        - pdf_page_total(clean)))
                data = clean
            # Measured here, off the Tk thread (see pdf_pane.measure_pdf_pages).
            meta = pdf_pane.measure_pdf_pages(data)
            self._post_root(lambda: self._show_cited_case_pdf(
                parent, data, final_url, cite, "", name, ("cite", cite),
                name, status, cl_item=item, decided=decided,
                writing=writing, start_page=first or None, watch=watch,
                page_meta=meta))

        def run() -> None:
            with reporting_to(watch):
                fetch()

        threading.Thread(target=run, daemon=True).start()

    def _cited_case_pdf_item(self, client, cite: str, name: str,
                             known: "Optional[dict]" = None,
                             year: str = "") -> dict:
        """A search-result-shaped record for a cited case, good enough for the
        PDF resolver.  CourtListener's own cluster at this citation when it has
        one — it carries the court, the decision date, the docket number and
        the parallel U.S. Reports cite the official scan is keyed on — else the
        citation and the case name alone.  ``known``: the cluster already in
        hand (a CourtListener search result clicked), not looked up again.
        ``year``: the decision's, from the citation's parenthetical, which
        tells a recent decision from the one below it by name (see
        cl_unreported_case)."""
        item: dict = {}
        official = case_law_files.official_series_for(cite, name, year)
        if known and (known.get("cluster_id") or known.get("id")):
            item = dict(known)
        elif client is not None:
            load_step(f"Looking {cite} up on CourtListener…")
            # The cite as printed, then — an old nominative it files under
            # another — its official form: "2 Met. 329" is 43 Mass. 329.
            for lookup in (cite, *official):
                try:
                    item = dict(cl_item_for_citation(client, lookup,
                                                      name=name,
                                                      year=year) or {})
                except Exception as exc:
                    print(f"[cite-pdf] CourtListener lookup for "
                          f"{lookup!r}: {exc}")
                if item:
                    break
        cites = [str(c) for c in (item.get("citation") or [])]

        def volume_of(c: str) -> tuple:
            m = CITE_PARSE_RE.match(c)
            return ((m.group(1), _canonical_reporter_key(m.group(2)))
                    if m else ())

        # A page inside a case the record already cites in that volume
        # (see cl_case_containing_page) is no citation of its own.
        held = {volume_of(c) for c in cites} - {()}
        # The cite as printed, and — for an old nominative cite — its modern
        # U.S. or Mass. Reports form, which is what the scans are filed under:
        # where the reporter's name could mean two states', the one whose
        # case the name names first (see case_law_files.official_series_for).
        for extra in (cite, *official):
            if extra and extra not in cites and volume_of(extra) not in held:
                cites.append(extra)
        item["citation"] = cites
        if name and not (item.get("caseName") or item.get("case_name")):
            item["caseName"] = name
        return item

    def _show_cited_case_pdf(self, parent, data: bytes, url: str, cite: str,
                             pin: str, name: str, action: tuple,
                             snippet: str, status, *,
                             cl_item: "Optional[dict]" = None,
                             decided: str = "",
                             writing: str = "merits",
                             start_page: "Optional[int]" = None,
                             watch: "Optional[LoadWatch]" = None,
                             page_meta: "Optional[list]" = None,
                             race: "Optional[_CaseOpenRace]" = None) -> None:
        """Put a cited case's scan on screen, with its text warming behind it.

        ``cl_item`` is the CourtListener cluster the scan was found through,
        when there was one: what the T button shows if Google Scholar has no
        copy of the case.  ``decided`` and ``writing`` find the text of a
        Supreme Court opinion opened straight from the Court by its date
        rather than its citation (see _warm_case_text).  ``start_page`` is a
        page of the file to open at, 0-based, where the link named one
        itself rather than a pin cite.  ``watch`` is the load that brought
        the scan (see LoadWatch): a case the reader stopped waiting for is
        let go, and one slow enough to have had a status window opens in its
        place.  ``page_meta``, the pages' measurements taken on the worker
        thread (see pdf_pane.measure_pdf_pages).  ``race``: the opening the scan won
        (see _CaseOpenRace), whose text lanes are already under way — the
        text behind T is theirs, not fetched a second time."""
        if watch is not None and watch.cancelled:
            return
        geometry = (watch.hand_off() if watch is not None else None) or ""
        title = f"{name} — {cite}" if name and cite else (cite or name or "PDF")
        margin = PdfPane._MARGIN * 3 if is_us_reports_pdf(url) else None
        host = self.root if parent is None else parent
        try:
            host = host.winfo_toplevel()
        except (AttributeError, tk.TclError):
            host = self.root
        # The window this one was opened from is where to *put* it, not what
        # owns it: closing the case you followed the citation out of must
        # leave the case you followed it to on screen.
        anchor = host if host is not self.root else None
        # What this case is called, for saving and printing.  The clicked
        # citation and the link's own caption to begin with; the opinion text
        # fetched below replaces them with the real caption, the parallel
        # citations and the decision date a Bluebook filename is built from.
        named = {"data": data, "url": url, "cite": cite, "name": name,
                 "pin": pin, "start_page": start_page, "cl_item": cl_item,
                 "record": None, "page": None, "pin_page": None,
                 "text_source": None,
                 # A page of orders opened for none of them in particular:
                 # it is the page, called by its citation alone, and has no
                 # text to show — any would be one order's, and name it.
                 "orders_page": bool((cl_item or {}).get("_orders_page")),
                 # How its text is found, kept for a bookmark to reopen by.
                 "decided": decided, "writing": writing}

        def described(record: dict) -> None:
            """The text has loaded: name the window properly."""
            named["record"] = record
            self._post_root(lambda: (self._retitle_cited_pdf(named),
                                     self._learn_cited_court(named)))

        def page_ready(page_url: str, html: str) -> None:
            """Keep the opinion page itself: the viewer's T button renders it
            in place of the scan, with nothing left to fetch — or, where T
            has shown another source's text already, its reload button."""
            named["page"] = (page_url, html)
            self._post_root(self._offer_cited_scholar_text, named)

        def text_source_ready(source: "CasePdfTextSource") -> None:
            """Google Scholar has no copy of this case, so the best other text
            is what the T button shows — static.case.law's report, or
            CourtListener's — held here already assembled, so pressing T
            renders it with nothing left to fetch.  It names the case as well:
            what it carries is the caption, the parallel citations, the court
            and the decision date a Bluebook title is made of, which the
            clicked citation cannot supply on its own."""
            named["text_source"] = source
            named["record"] = cl_text_record(source)
            self._post_root(lambda: (self._retitle_cited_pdf(named),
                                     self._learn_cited_court(named)))

        def onward() -> tk.Misc:
            """Where a citation followed *out of this window* starts from —
            this window itself, so the chain does not depend on the one it was
            opened from still being on screen."""
            window = named.get("window")
            try:
                if window is not None and window.alive():
                    return window._win
            except (AttributeError, tk.TclError):
                pass
            return self.root

        def cite_clicked(act: tuple, snip: str) -> None:
            """Follow a citation clicked on these pages.

            A *case* goes to its own scan, the reports being what this
            interface is for, and falls back to its text when no scan can be
            found.  Everything else on the page — a statute, a rule, a
            regulation, a Statutes at Large or Federal Register scan, an
            English report — is not the scan lookup's to open (it answers only
            for cases, and says so by returning False), so it opens the way it
            does everywhere else in the app.  Without that last step those
            links would click into nothing here, though the same citation in
            the text side of the very same window opens.
            """
            def as_text(a=act, s=snip) -> None:
                _follow_brief_action(self, onward(), a, status, snippet=s)

            # The case these pages are, for a citation to its own orders.
            own = str((named.get("record") or {}).get("name")
                      or named.get("name") or "")
            if not self.open_cited_case_pdf(onward(), act, snip, status,
                                            fallback=as_text,
                                            context_name=own, race=True,
                                            prefer_scan=True):
                as_text()

        # The text is fetched now rather than when the reader asks for it, so
        # the case name opens a page already in hand — and so the window can be
        # titled with the case's real citation rather than the clicked one.
        # A slip opinion may be too new for anyone else to have: then the PDF's
        # own text is the text (any other scan has none to offer).
        if not named["orders_page"]:
            self._warm_case_text(cite, name, on_record=described,
                                 on_page=page_ready,
                                 on_text_source=text_source_ready,
                                 cl_item=cl_item, scan_url=url,
                                 decided=decided, writing=writing,
                                 own_text=lambda: slip_text_source(
                                     data, url, cl_item),
                                 **({"race": race} if race is not None
                                    else {}))
        try:
            window = FloatingPdfWindow(
                self.root, data, url, title, margin=margin, app=self,
                anchor=anchor,
                on_save=lambda pane: self._save_cited_pdf(named, pane, status),
                on_print=lambda pane: self._print_cited_pdf(named, pane, status),
                on_cite=cite_clicked,
                on_cite_browser=open_citation_in_browser,
                on_build_text=None if named["orders_page"] else (
                    lambda body: self._embed_cited_case_text(body, named)),
                on_close=self._cited_pdf_window_closed,
                on_citation_edited=lambda: self._retitle_cited_pdf(named),
                bookmarks=_CitedScanBookmark(self, named),
                geometry=geometry, page_meta=page_meta,
            )
        except Exception as exc:
            status(f"Could not show the PDF of {cite}: {exc}")
            return
        named["window"] = window
        self._cited_pdf_windows.add(window)
        if named.get("record"):        # the text beat the scan on screen
            self._retitle_cited_pdf(named)
        elif not named["orders_page"]:
            # The reader's own citation for the case names it at once,
            # before the text has said anything.
            edited = self._cited_citation_override(
                named, self._cited_filename_item(named))
            if edited:
                window.set_title(edited)
        window.surface()
        self._jump_to_pin(named)
        status(f"Showing the PDF of {cite}"
               + (f" at {_pin_display(pin)}" if pin else "") + ".")
        self._request_cited_pdf_analysis(window, data, url, named,
                                         state_court=state_court_cite(cite))

    def _scan_cite_for(self, named: dict) -> str:
        """The citation the scan in *named* is itself filed under — the pages
        a pin cite would have to be counted against."""
        url = named.get("url") or ""
        printed = ""
        analysis = named.get("analysis") or {}
        if is_us_reports_pdf(url):
            printed = normalized_us_cite(
                str(analysis.get("pdf_cite") or "")) or ""
            if not printed:
                printed = next(
                    (normalized_us_cite(c) for c in
                     cluster_citations_to_strings(
                         (named.get("record") or {}).get("cites") or [])
                     if normalized_us_cite(c)), "")
            if not printed:
                printed = normalized_us_cite(named.get("cite") or "")
        if printed:
            return printed
        # A static.case.law file found by the very citation clicked is that
        # citation's own, page and all: the sure answer where its file name is
        # not — a reporter the slug table doesn't know ("6 Binn. 316"), or a
        # volume whose page labels drift from its citations ("10 Johns. 263",
        # kept as "0267-01").
        cite = named.get("cite") or ""
        clicked = static_case_law_url(cite) if cite else None
        if clicked and url and (clicked.rsplit("/case-pdfs/", 1)[0].lower()
                                == url.rsplit("/case-pdfs/", 1)[0].lower()):
            return cite
        return case_law_reporter_cite(url)

    def _jump_to_pin(self, named: dict, pdf_pages=None) -> None:
        """Open a cited scan at the page the pin cite names.

        Called twice: once as the window opens, on the arithmetic alone, and
        again once the pages' own numbers have been read — which corrects for a
        cover leaf.  The second is skipped if the reader has scrolled away in
        the meantime; where they have gone is a better answer than ours.  A
        page the link named in the file itself (``start_page``) needs no
        arithmetic, and no correcting."""
        window = named.get("window")
        pin = str(named.get("pin") or "")
        start = named.get("start_page")
        if window is None or not (pin or start is not None) \
                or not window.alive():
            return
        if start is not None:
            target = start
        else:
            target = scan_page_for_pin(
                self._scan_cite_for(named), pin, named.get("cite") or "",
                pdf_pages, url=named.get("url") or "")
        if target is None or target == named.get("pin_page"):
            return
        was = named.get("pin_page")
        if was is not None and window.viewport_page() not in (None, was):
            return          # the reader has moved on; leave them there
        named["pin_page"] = target
        window.scroll_to_page(target)

    def _retitle_cited_pdf(self, named: dict) -> None:
        """Restate a cited case's window title as its Bluebook citation, once
        the opinion text has said what that is — or as the reader has written
        it, where the citation was edited (Edit Citation), here or before."""
        window = named.get("window")
        if window is None or not window.alive():
            return
        item = self._cited_filename_item(named)
        title = (self._cited_citation_override(named, item)
                 or bluebook_display_name(item))
        if title:
            window.set_title(title)

    def _learn_cited_court(self, named: dict) -> None:
        """Ask CourtListener which court decided a cited case whose record
        names none — a court its opinion's header does not name in a form
        the header reader knows — and name the window with it, as the
        opinion beside the scan does for its own citation (see
        _ScholarTextWindow._enrich_citation).  Asked once, in the
        background, and only where the citation needs a court: never for
        the Supreme Court's reporters, nor without an API token."""
        record = named.get("record") or {}
        cite = str(named.get("cite") or "").split("@", 1)[0].strip()
        if (record.get("court") or named.get("court_asked") or not cite
                or named.get("orders_page")):
            return
        m = CITE_PARSE_RE.match(cite)
        if m and m.group(2).strip() in SCOTUS_REPORTERS:
            return
        if not self._token_var.get().strip():
            return
        client = self._get_client()
        if client is None:
            return
        named["court_asked"] = True
        cl_item = dict(named.get("cl_item") or {})
        name = str(record.get("name") or named.get("name") or "")

        def run() -> None:
            try:
                court_id, _year = source_texts.cl_court_and_year(
                    client, cite, cl_item, name=name)
            except Exception as exc:
                print(f"[cite-pdf] asking CourtListener for the court "
                      f"failed: {exc}")
                return
            if court_id:
                self._post_root(take, court_id.strip().lower())

        def take(court_id: str) -> None:
            current = named.get("record") or {}
            if current.get("court"):
                return              # the record learned it meanwhile
            named["record"] = {**current, "court": court_id}
            self._retitle_cited_pdf(named)

        threading.Thread(target=run, daemon=True).start()

    @staticmethod
    def _cited_citation_override(named: dict, item: dict) -> str:
        """The citation the reader saved for the case in *named*, if any —
        found by every identity the text window saves one under: the
        CourtListener cluster, each reporter citation, the Scholar page."""
        source = named.get("text_source")
        known = dict(getattr(source, "item", None) or named.get("cl_item")
                     or {})
        cites = [*(item.get("citation") or []),
                 *(known.get("citation") or [])]
        page = named.get("page") or ("", "")
        try:
            keys = citation_identity_keys(
                known, named.get("cite") or "", cites, page[0])
            return find_override(
                load_config().get("citation_overrides", {}), keys)
        except Exception as exc:
            print(f"[cite-pdf] reading the saved citation failed: {exc}")
            return ""

    def _embed_cited_case_text(self, host, named: dict):
        """Render a cited case's opinion inside its PDF viewer — what the T
        button shows there.  Returns None while the background fetch of the
        text is still running (or if it found nothing anywhere), which is the
        viewer's cue to stay on the scan and say so.

        Google Scholar's copy where there is one; where there is not, the
        text warmed behind the scan instead — static.case.law's own report, or
        CourtListener's — rendered from its parts exactly as a window primary
        to that source renders them.  Either way the text is already in hand,
        so T switches at once.

        The scan and what has been read off it go across as well, so the reader
        can align the two and the switch keeps the reader's place."""
        item = self._cited_filename_item(named)
        item.pop("_us_reports_cite", None)   # a filename hint, not case data
        initial_pdf = (named.get("data"), named.get("url") or "")
        page = named.get("page")
        if not page:
            source = named.get("text_source")
            if source is None:
                return None
            return _ScholarTextWindow(
                host, self, "", "", item=item, cl_text=source.text,
                cl_parts=list(source.parts), cl_blocks=list(source.blocks),
                prefetch_pdf=False, chromeless=True,
                primary_source_label=source.source_label,
                primary_source_url=source.source_url,
                primary_source_kind=source.kind,
                initial_pdf=initial_pdf,
                initial_pdf_analysis=named.get("analysis"),
            )
        page_url, html = page
        return _ScholarTextWindow(
            host, self, page_url, html, item=item, prefetch_pdf=False,
            chromeless=True,
            initial_pdf=initial_pdf,
            initial_pdf_analysis=named.get("analysis"),
        )

    def _offer_cited_scholar_text(self, named: dict) -> None:
        """Google Scholar's page for a cited case has come after the T button
        built its text from another source (CourtListener's, static.case.law's,
        shown while Scholar was slow): hand it to that text, whose window's
        reload button then offers it (see FloatingPdfWindow._reload_text)."""
        window = named.get("window")
        page = named.get("page")
        reader = getattr(window, "_reader", None)
        if (reader is None or not page or not window.alive()
                or getattr(reader, "_mode", "") != "courtlistener"
                or getattr(reader, "_scholar_url", "")):
            return
        try:
            reader._attach_scholar_version(
                *page, "Google Scholar's text has arrived")
        except tk.TclError:
            pass

    def _cited_pdf_window_closed(self, window) -> None:
        self._cited_pdf_windows.discard(window)

    def _warm_case_text(self, cite: str, name: str, on_record=None,
                        on_page=None, on_text_source=None,
                        cl_item: "Optional[dict]" = None,
                        scan_url: str = "", decided: str = "",
                        writing: str = "merits", own_text=None,
                        race: "Optional[_CaseOpenRace]" = None) -> None:
        """Fetch the cited opinion's text in the background, so the case name
        on the viewer's strip opens a page that is already in hand.  Uses the
        ordinary Google Scholar path, whose result is cached and saved to the
        opinion database — which is exactly what the click then reads.
        ``race``: the case's opening, whose lanes are fetching this text
        already (see _CaseOpenRace) — waited on here instead.

        ``on_record`` receives what that page says about the case — its
        caption, its parallel citations, its court and its decision date — the
        pieces a Bluebook filename is made of, which a citation and a link's
        visible text cannot supply on their own.  ``on_page`` receives the
        page itself, ``(url, html)``, which is what the viewer's T button
        renders in place of the scan.

        Google Scholar does not have every case — an unpublished disposition,
        a very recent decision, a state reporter it never scraped.  Then
        ``on_text_source`` receives the best copy there is instead, and the T
        button works after all: static.case.law's text of the printed report
        first, being the reporter's own pages, and CourtListener's
        transcription where CAP has nothing.  ``cl_item`` is the cluster
        already resolved, so the citation is not looked up a second time, and
        ``scan_url`` is the scan this text will stand beside — which reporter
        it prints is what decides which of the case's parallel citations the
        text is taken from, since CAP scanned each of them separately and only
        one of them paginates the pages on screen.  Scholar is still tried
        first: it is the better-typeset copy, and the one every other view of
        a case prefers.

        ``decided`` is a Supreme Court decision's date, for an opinion opened
        straight from the Court (its Recent SCOTUS list): too recent, often,
        for a citation with a page to look it up by, so it is found by name
        and date instead — ``writing`` "order" for an order's separate
        writings rather than a merits opinion (see
        :func:`supreme_court_writing_urls`).  A page is kept only if it
        prints that date: no text at all is better than the text of another
        of the case's writings.  ``own_text`` is the last resort when nobody
        has the writing yet — called on the worker, it returns the text the
        PDF itself carries (:func:`slip_text_source`), or None."""
        if not cite and not decided:
            return
        try:
            fetcher = self._get_scholar() if _SCHOLAR_AVAILABLE else None
        except Exception:
            fetcher = None
        if fetcher is None and on_text_source is None:
            return
        # Resolved here rather than on the worker: the token lives in a Tk
        # variable, which belongs to the thread the widgets are on.
        client = None
        if on_text_source is not None:
            try:
                if self._token_var.get().strip():
                    client = self._get_client()
            except Exception as exc:
                print(f"[cite-pdf] no CourtListener client for {cite!r}: {exc}")
        # Two cases can begin on the cited page; the name picks the one the
        # link means.  With none on the link, the cluster the scan was found
        # through names it — so the text is of the case whose pages are shown.
        case_name, year = case_name_and_year(cl_item, name)

        publish_lock = threading.Lock()
        preferred_ready = False

        def keep(fetched) -> None:
            nonlocal preferred_ready
            with publish_lock:
                preferred_ready = True
            if on_page is not None:
                try:
                    on_page(*fetched)
                except Exception as exc:
                    print(f"[cite-pdf] keeping the opinion page "
                          f"failed: {exc}")
                # T renders it later, on the Tk thread: its citations are
                # read now, here, so pressing T does not wait on them.
                scan_opinion_links_ahead(fetched[1])
            if on_record is not None:
                # A page that prints no year ("71 U.S. 2 (____)") gets one
                # from where the page was found, or failing that elsewhere.
                self._describe_warmed_case(
                    fetched, name, on_record,
                    year_for=lambda cites, case: fallback_decision_year(
                        cites, case, fetched[0], fetcher=fetcher,
                        client=client, item=cl_item))

        # A reporter citation with a page to look up by — not "609 U.S. ___",
        # a volume, nor "No. 25-332", a docket.
        paged = bool(re.match(r"\d+\s+\D.*?\s\d+\s*$", cite or ""))

        def scholar() -> bool:
            """Whether Google Scholar answered with a copy of the case."""
            if race is not None:
                fetched = race.wait("scholar")
                if fetched:
                    keep(fetched)
                return bool(fetched)
            if fetcher is None:
                return False
            try:
                # Not for a lower federal court's decision older than
                # Scholar's copies (the Federal Cases among them): their text
                # is static.case.law's (fallback).
                for lookup_cite in (citation_search_variants(cite)
                                    if paged and not scholar_lacks(
                                        cite, year) else ()):
                    fetched = fetcher.fetch_by_citation(
                        lookup_cite, case_name=case_name, year=year)
                    if not fetched:
                        continue
                    keep(fetched)
                    return True
                if decided and name:
                    found = fetcher.search_cases(
                        name, limit=10, courts=[SCOTUS_COURT_ID])
                    # A few of the likeliest, each read for its date: the
                    # stay granted a fortnight before a per curiam Scholar
                    # has yet to add is not the per curiam.
                    for url in supreme_court_writing_urls(
                            found, name, decided, writing)[:3]:
                        fetched = fetcher.fetch_by_url(url)
                        if fetched and page_decided_on(fetched, decided):
                            keep(fetched)
                            return True
            except Exception as exc:
                print(f"[cite-pdf] warming the text of {cite or name!r} "
                      f"failed: {exc}")
            return False

        def decided_cluster() -> "Optional[dict]":
            """CourtListener's record of the writing decided on *decided*:
            of the Supreme Court's under this caption that day, the one
            citing most (a merits opinion cites dozens, an order none)."""
            if not (decided and client is not None and name):
                return None
            same_day = [
                it for it in cl_name_search(client, name, SCOTUS_COURT_ID,
                                             limit=10)
                if str(it.get("dateFiled") or "")[:10] == decided[:10]
            ]
            if not same_day:
                return None
            if writing == "order":
                return same_day[0]
            return max(same_day, key=lambda it: len(
                courtlistener_main_opinion(it).get("cites") or []))

        cl_lock = threading.Lock()
        cl_loaded = False
        cl_source = None
        provisional_source = None

        def courtlistener():
            nonlocal cl_loaded, cl_source
            with cl_lock:
                if cl_loaded:
                    return cl_source
                cl_loaded = True
                if race is not None:
                    cl_source = race.wait("cl")
                elif client is not None:
                    item = cl_item
                    if not (item and (item.get("cluster_id") or item.get("id"))):
                        item = decided_cluster() or cl_item
                    cl_source = source_texts.courtlistener_text_source(
                        client, citation_search_variants(cite) if paged else [],
                        name, item=item)
                return cl_source

        def provisional():
            nonlocal provisional_source
            try:
                if race is not None:
                    race._start_cl_text()  # Share the lane even if the scan won first.
                source = courtlistener()
                with publish_lock:
                    if source and not preferred_ready:
                        on_text_source(source)
                        provisional_source = source
            except Exception as exc:
                print(f"[cite-pdf] background CourtListener lookup failed: {exc}")

        def fallback() -> None:
            """The copy to show when Google Scholar has none: static.case.law's
            text of the very pages on screen, then CourtListener's, then the
            PDF's own (``own_text``)."""
            cites = list(citation_search_variants(cite)) if paged else []
            for parallel in (cl_item or {}).get("citation") or []:
                parallel = re.sub(r"<[^>]+>", "", str(parallel or "")).strip()
                if parallel and parallel not in cites:
                    cites.append(parallel)
            source = (
                race.case_law_for_scan(scan_url) if race is not None else None
            ) or source_texts.case_law_text_for_scan(
                scan_url, cites, name,
                str((cl_item or {}).get("dateFiled") or ""),
            )
            if source is None:
                source = courtlistener()
            if source is None and own_text is not None:
                source = own_text()
            if source is None:
                return
            nonlocal preferred_ready
            with publish_lock:
                preferred_ready = True
                if source is provisional_source:
                    return
            try:
                on_text_source(source)
            except Exception as exc:
                print(f"[cite-pdf] keeping the {source.source_label} text "
                      f"failed: {exc}")

        def run() -> None:
            timer = None
            if on_text_source is not None and (client is not None or race is not None):
                now = time.monotonic()
                delay = max(0.0, getattr(race, "t0", now) + 1.0 - now)
                timer = threading.Timer(delay, provisional)
                timer.daemon = True
                timer.start()
            try:
                if scholar():
                    return
            finally:
                if timer is not None:
                    timer.cancel()
            if on_text_source is not None:
                fallback()

        threading.Thread(target=run, daemon=True).start()

    @staticmethod
    def _describe_warmed_case(fetched, name: str, on_record,
                              year_for=None) -> None:
        """Read the caption, citations and date off a fetched opinion page.
        ``year_for(cites, name)`` supplies the year when the page prints
        none (see fallback_decision_year)."""
        try:
            import opinion_db
            page_url, html = fetched
            record = opinion_db.extract_record(page_url, html)
        except Exception as exc:
            print(f"[cite-pdf] reading the fetched opinion failed: {exc}")
            return
        if not record:
            return
        # The reader's own caption reader names the case the way the reports
        # do, where the stored record keeps the docket caption whole: "Elijah
        # MANUEL, Petitioner v. CITY OF JOLIET, ILLINOIS, et al." is "Manuel
        # v. City of Joliet" to one and "Manuel v. City of Joliet, Illinois"
        # to the other.  The record is what the database keeps; the window is
        # named the way every other window in the app names a case.  A copy,
        # so the stored record is untouched.
        record = dict(record)
        try:
            blocks = parse_opinion_blocks(html)
            caption = _scholar_caption_name(blocks)
        except Exception as exc:
            print(f"[cite-pdf] reading the caption failed: {exc}")
            blocks, caption = [], ""
        # The court the header names, where the citation named none: a
        # circuit's F.3d or a district court's F. Supp. — the stored record
        # knows only the courts a reporter or "Supreme Court of the United
        # States" gives away, and the window's parenthetical would lose the
        # rest ("818 F.3d 1230 (11th Cir. 2016)").
        if not record.get("court"):
            try:
                record["court"] = scholar_header_court(blocks)
            except Exception as exc:
                print(f"[cite-pdf] reading the court failed: {exc}")
        if caption:
            # Abbreviated with the opinion's prose to hand, as the text window
            # abbreviates it: the prose settles a given name no list knows —
            # "In re Clennon Washington King on Habeas Corpus" is In re King.
            # (Abbreviating again later changes nothing.)
            try:
                caption = abbreviate_case_name(
                    caption,
                    court_state=_state_of_court(
                        str(record.get("court") or ""), ""),
                    body_text=_scholar_body_text(blocks)) or caption
            except Exception as exc:
                print(f"[cite-pdf] abbreviating the caption failed: {exc}")
            record["name"] = caption
        if name and not record.get("name"):
            record["name"] = name
        if (year_for is not None and not record.get("year")
                and not record.get("date_filed")):
            try:
                year = year_for(list(record.get("cites") or []),
                                str(record.get("name") or ""))
            except Exception as exc:
                print(f"[cite-pdf] finding the year elsewhere failed: {exc}")
                year = ""
            if year:
                record["year"] = year
        try:
            on_record(record)
        except Exception as exc:
            print(f"[cite-pdf] naming the case from its text failed: {exc}")

    def _cited_filename_item(self, named: dict) -> dict:
        """What to file a cited case's scan under.

        The opinion text fetched in the background carries the caption, the
        parallel citations, the court and the decision date that
        :func:`build_default_filename` turns into a Bluebook name.  Until it
        arrives — or if it never does — the clicked citation and the caption
        printed in the link stand in."""
        record = named.get("record") or {}
        cites = [str(c) for c in (record.get("cites") or []) if c]
        if named.get("cite") and named["cite"] not in cites:
            cites.append(named["cite"])
        year = str(record.get("year") or "")
        date_filed = str(record.get("date_filed") or "")
        if not date_filed and year:
            date_filed = f"{year}-01-01"
        court = str(record.get("court") or "")
        item = {
            "caseName": record.get("name") or named.get("name") or "opinion",
            "citation": cites,
            "dateFiled": date_filed,
            "court_id": court,
            "court": court,
        }
        # Once the opinion is open beside the scan, its citation — the one
        # Copy with citation gives — says what the record could not: a court
        # looked up since, the year it settled on.
        window = named.get("window")
        reader = getattr(window, "_reader", None) if window is not None else None
        facts = getattr(reader, "_with_citation_facts", None)
        if callable(facts):
            item = facts(item)
        # Filed under the pages it actually prints, whichever reporter that
        # is: the U.S. cite among those known for a U.S. Reports scan, and for
        # any other the reporter its own file names.
        return scan_citation_item(item, named.get("url") or "")

    def _save_cited_pdf(self, named: dict, pane=None,
                        status=lambda _s: None) -> None:
        """Save a cited case's scan the way the reader's own PDFs are saved:
        named for the case, and holding the pages as the viewer shows them —
        the same file printing would produce."""
        data = named.get("data")
        if not data:
            return
        item = self._cited_filename_item(named)
        # A page of orders shown for none of them is filed by its citation.
        default = ((named.get("cite") or "orders") if named.get("orders_page")
                   else build_default_filename(item))
        path = filedialog.asksaveasfilename(
            defaultextension=".pdf",
            filetypes=[("PDF files", "*.pdf"), ("All files", "*.*")],
            initialfile=f"{default}.pdf",
            title="Download Opinion PDF",
            parent=self.root,
        )
        if not path:
            return
        url = named.get("url") or ""
        whiten = is_redacted_case_pdf(url)
        header = ""
        if whiten and named.get("orders_page"):
            header = named.get("cite", "")
        elif whiten:
            try:
                header = print_citation.case_law_print_citation(
                    data, url, item=item, cite_hint=named.get("cite", ""),
                    client=(self._get_client()
                            if self._token_var.get().strip() else None))
            except Exception as exc:
                print(f"[cite-pdf] header citation failed: {exc}")
        try:
            pdf_printing.write_output_pdf(
                path, data, pane, whiten=whiten, header=header,
                clean_borders=not is_us_reports_pdf(url))
        except Exception as exc:
            messagebox.showerror("Download PDF", str(exc), parent=self.root)
            return
        try:
            status(f"Saved PDF to {path}")
        except tk.TclError:
            pass

    def _print_cited_pdf(self, named: dict, pane=None,
                         status=lambda _s: None) -> None:
        """Print a cited case's scan — the rendering on screen, with a redacted
        case.law scan whitened and re-lettered as the reader's own printing
        does."""
        data = named.get("data")
        if not data:
            return
        url = named.get("url") or ""
        item = self._cited_filename_item(named)
        whiten = is_redacted_case_pdf(url)
        header = ""
        if whiten and named.get("orders_page"):
            header = named.get("cite", "")   # the page, named for no case
        elif whiten:
            try:
                header = print_citation.case_law_print_citation(
                    data, url, item=item, cite_hint=named.get("cite", ""),
                    client=(self._get_client()
                            if self._token_var.get().strip() else None))
            except Exception as exc:
                print(f"[cite-pdf] header citation failed: {exc}")
        path = named_temp_pdf_path(
            (named.get("cite") or "orders") if named.get("orders_page")
            else build_default_filename(item))
        pdf_printing.write_output_pdf(
            path, data, pane, whiten=whiten, header=header,
            clean_borders=not is_us_reports_pdf(url))
        print_pdf_file(self.root, path, status)

    def _request_cited_pdf_analysis(self, window, data: bytes, url: str,
                                    named: Optional[dict] = None,
                                    state_court: bool = False):
        """Give a cited case's viewer the same clickable citations and text
        search the opinion reader's PDFs get.

        ``named`` also keeps the result, so the opinion text the viewer's T
        button shows can be handed the pages already read off the scan and
        align itself to them rather than extracting them a second time."""
        def run() -> None:
            pages: list = []
            italics: list = []
            links: dict = {}
            quiet: set = set()
            sections: list = []
            # The window comes first: its pages are being drawn just now.
            yield_to_ui()
            try:
                pages, italics = extract_pdf_text_and_style(
                    data, between_pages=yield_to_ui)
            except Exception as exc:
                print(f"[cite-pdf] text extraction failed: {exc}")
            if any(pages or []):
                yield_to_ui()
                try:
                    links, quiet = citation_links_from_visible_pdf_text(
                        data, pages, italics, between_pages=yield_to_ui)
                    if state_court:
                        # A state court's "Article I, § 7": its own.
                        links = federal_constitution_only_pages(links)
                except Exception as exc:
                    print(f"[cite-pdf] citation scan failed: {exc}")
                try:
                    sections = slip_opinion.detect_sections(
                        pages, between_pages=yield_to_ui)
                except Exception as exc:
                    print(f"[cite-pdf] section detection failed: {exc}")
            # What the pages call themselves, where they say: a preliminary
            # print carries its U.S. Reports citation in the running heads
            # precisely so it can be cited before the bound volume exists, and
            # that is the citation to name the window and count pins against.
            printed_cite = ""
            if any(pages or []) and is_us_reports_pdf(url):
                try:
                    printed_cite = opinion_location.us_reports_cite_from_pdf(
                        pages)
                except Exception as exc:
                    print(f"[cite-pdf] reading the printed citation "
                          f"failed: {exc}")
            result = {"url": url, "pages": pages, "links": links,
                      "quiet": quiet, "sections": sections,
                      "pdf_cite": printed_cite}
            if named is not None:
                named["analysis"] = result

            def ready() -> None:
                window.apply_analysis(result)
                if named is not None:
                    # Now that the pages have been read, the page a pin cite
                    # names can be confirmed against the numbers printed on
                    # them rather than counted out from the first page.
                    self._jump_to_pin(named, pages)

            self._post_root(ready)

        threading.Thread(target=run, daemon=True).start()
        return True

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
                w._retry_scholar_link(cite, pin, retry_url)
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
                                    w._retry_scholar_link(cite, pin, retry_url)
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
        # out, or else the page named for no case (see _resolve_pdf_url).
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

    def _show_citation_list_dialog(self) -> None:
        """Dialog that opens a batch of cases: one citation per line
        ("Monroe v. Pape, 365 U.S. 167, 171 (1961)").  Each line is
        resolved on Google Scholar first (jumping to the pin cite when
        the text is paginated by that reporter), falling back to
        static.case.law's report and then to the CourtListener text; the
        lines that resolved nowhere are listed."""
        dlg = tk.Toplevel(self.root)
        dlg.title("Open Citation List")
        dlg.geometry("560x420")
        dlg.minsize(440, 320)
        frame = ttk.Frame(dlg, padding=10)
        frame.pack(fill="both", expand=True)
        ttk.Label(
            frame,
            text="One citation per line — case name optional, pin cite "
                 "(page, or page and footnote) after the page number:",
        ).pack(anchor="w")
        ttk.Label(
            frame, foreground="gray",
            text="e.g.  Monroe v. Pape, 365 U.S. 167, 171 (1961)"
                 "   ·   Monroe v. Pape, 365 U.S. 167, 171 n.4 (1961)",
        ).pack(anchor="w", pady=(0, 4))
        box = tk.Text(frame, height=9, wrap="none", undo=True)
        box.pack(fill="both", expand=True)
        row = ttk.Frame(frame)
        row.pack(fill="x", pady=(6, 0))
        open_btn = ttk.Button(row, text="Open All")
        open_btn.pack(side="left")
        status_var = tk.StringVar()
        ttk.Label(row, textvariable=status_var, foreground="gray").pack(
            side="left", padx=8, fill="x", expand=True
        )
        fail_box = tk.Text(frame, height=4, foreground="#a31515",
                           state="disabled")

        def post(fn, *args) -> None:
            try:
                self.root.after(0, fn, *args)
            except tk.TclError:
                pass

        def set_status(s: str) -> None:
            try:
                status_var.set(s)
            except tk.TclError:
                pass

        def show_failures(lines: list[str]) -> None:
            try:
                fail_box.config(state="normal")
                fail_box.delete("1.0", "end")
                fail_box.insert("1.0", "\n".join(lines))
                fail_box.config(state="disabled")
                fail_box.pack(fill="x", pady=(6, 0))
            except tk.TclError:
                pass

        def go() -> None:
            raw = [ln.strip() for ln in box.get("1.0", "end").splitlines()]
            lines = [ln for ln in raw if ln]
            if not lines:
                status_var.set("Nothing to open.")
                return
            entries, failures = [], []
            for ln in lines:
                parsed = parse_citation_line(ln)
                if parsed:
                    entries.append((ln,) + parsed)
                else:
                    failures.append(f"{ln}   (no citation recognized)")
            fetcher = self._get_scholar() if _SCHOLAR_AVAILABLE else None
            client = (
                self._get_client()
                if self._token_var.get().strip() else None
            )
            if fetcher is None and client is None:
                status_var.set("Neither Google Scholar nor CourtListener "
                               "is available.")
                return
            open_btn.config(state="disabled")
            n, opened = len(entries), [0]

            def run() -> None:
                for i, (ln, name, cite, pin) in enumerate(entries, 1):
                    post(set_status, f"({i}/{n}) Searching {cite}…")
                    if self._try_open_citation(
                            name, cite, pin, fetcher, client,
                            year=citation_line_year(ln)):
                        opened[0] += 1
                    else:
                        failures.append(ln)

                def finish() -> None:
                    try:
                        open_btn.config(state="normal")
                    except tk.TclError:
                        return
                    if failures:
                        set_status(
                            f"Opened {opened[0]} of {len(lines)}; "
                            f"{len(failures)} not found:"
                        )
                        show_failures(failures)
                    else:
                        set_status(f"Opened all {opened[0]} citation(s).")

                post(finish)

            threading.Thread(target=run, daemon=True).start()

        open_btn.config(command=go)

    def _show_quick_lookup(self) -> None:
        """The Look Up menu's one-line lookup, taking either a case citation
        (resolved exactly like a line of the citation-list dialog, pin
        cite included) or a statute/regulation citation."""
        dlg = tk.Toplevel(self.root)
        dlg.title("Quick Look Up")
        dlg.resizable(False, False)
        frame = ttk.Frame(dlg, padding=12)
        frame.pack(fill="both", expand=True)
        ttk.Label(frame, text="Citation:").grid(row=0, column=0, sticky="w")
        query_var = tk.StringVar()
        entry = ttk.Entry(frame, textvariable=query_var, width=46)
        entry.grid(row=0, column=1, padx=6, sticky="we")
        entry.focus_set()
        status_var = tk.StringVar(
            value="e.g.  Monroe v. Pape, 365 U.S. 167, 171   ·   "
                  "42 USC 1983(b)   ·   29 CFR 1614.105(a)"
        )
        ttk.Label(frame, textvariable=status_var, foreground="gray").grid(
            row=1, column=0, columnspan=3, sticky="w", pady=(8, 0)
        )
        open_btn = ttk.Button(frame, text="Open")
        open_btn.grid(row=0, column=2)
        frame.columnconfigure(1, weight=1)

        def set_status(s: str) -> None:
            try:
                status_var.set(s)
            except tk.TclError:
                pass

        def go(_e=None) -> None:
            q = query_var.get().strip()
            if not q:
                return
            # Statute/regulation first: "42 USC 1983" would otherwise
            # read as volume 42, reporter "USC", page 1983
            statute = parse_statute_query(q)
            if statute:
                _open_statute_action(
                    self.root, statute, set_status, app=self,
                    on_missing=lambda m: self._notify_lookup_miss(m, dlg),
                )
                return
            parsed = parse_citation_line(q)
            if not parsed:
                set_status("Couldn't read that — try a reporter citation "
                           "or '42 USC 1983'.")
                return
            name, cite, pin = parsed
            fetcher = self._get_scholar() if _SCHOLAR_AVAILABLE else None
            client = (
                self._get_client()
                if self._token_var.get().strip() else None
            )
            if fetcher is None and client is None:
                set_status("Neither Google Scholar nor CourtListener "
                           "is available.")
                return
            open_btn.config(state="disabled")
            set_status(f"Searching {cite}…")

            def run() -> None:
                ok = self._try_open_citation(name, cite, pin,
                                             fetcher, client,
                                             year=citation_line_year(q))

                def finish() -> None:
                    try:
                        open_btn.config(state="normal")
                    except tk.TclError:
                        return
                    set_status(f"Opened {cite}." if ok
                               else f"Not found: {cite}")
                    if not ok:
                        label = f"{name}, {cite}" if name else cite
                        self._notify_lookup_miss(
                            f"No case found for {label}.", dlg)

                self._post_root(finish)

            threading.Thread(target=run, daemon=True).start()

        open_btn.config(command=go)
        entry.bind("<Return>", go)

    def _show_statute_lookup(self) -> None:
        """Small dialog that opens a statute, regulation or federal rule by
        typed citation ("42 USC 1983(b)", "29 CFR 1614.105(a)",
        "Fed. R. Evid. 404(b)") in the statute viewer."""
        dlg = tk.Toplevel(self.root)
        dlg.title("Look Up Statute / Regulation / Rule")
        dlg.resizable(False, False)
        frame = ttk.Frame(dlg, padding=12)
        frame.pack(fill="both", expand=True)
        ttk.Label(frame, text="Citation:").grid(row=0, column=0, sticky="w")
        query_var = tk.StringVar()
        entry = ttk.Entry(frame, textvariable=query_var, width=38)
        entry.grid(row=0, column=1, padx=6, sticky="we")
        entry.focus_set()
        status_var = tk.StringVar(
            value="e.g.  42 USC 1983(b)   ·   Fed. R. Evid. 404(b)   ·   "
                  "Cal. Penal Code 187   ·   Fla. Stat. 776.012"
        )
        ttk.Label(frame, textvariable=status_var, foreground="gray").grid(
            row=1, column=0, columnspan=3, sticky="w", pady=(8, 0)
        )

        def go(_e=None) -> None:
            parsed = parse_statute_query(query_var.get())
            if not parsed:
                status_var.set(
                    "Couldn't read that — try '42 USC 1983', "
                    "'29 CFR 1614.105(a)', 'Fed. R. Evid. 404(b)' or "
                    "'Cal. Penal Code 187'."
                )
                return
            # Parent on the root so the statute window outlives the dialog.
            # (A state we only link out to opens in the browser instead.)
            _open_statute_action(
                self.root, parsed, status_var.set, app=self,
                on_missing=lambda m: self._notify_lookup_miss(m, dlg),
            )

        ttk.Button(frame, text="Look Up", command=go).grid(row=0, column=2)
        entry.bind("<Return>", go)
        frame.columnconfigure(1, weight=1)

    def _show_eng_rep_search(self) -> None:
        """Search the English Reports by case name (or E.R. citation), listing
        every decent match — the many-results counterpart of the spotlight's
        single strict English Reports row.  Modeless: opening a case leaves
        the box up for the next search."""
        dlg = ui_toplevel(self.root)
        ensure_modern_ttk_styles(dlg)
        dlg.title("Search English Reports")
        dlg.geometry(fit_toplevel_geometry(dlg, 720, 460,
                                           min_width=520, min_height=300))
        dlg.minsize(520, 300)

        top = ui_frame(dlg)
        top.pack(fill="x", padx=14, pady=(12, 0))
        query_var = tk.StringVar()
        entry = ui_entry(top, textvariable=query_var)
        entry.pack(side="left", fill="x", expand=True)
        search_btn = ui_button(top, "Search", primary=True, width=92)
        search_btn.pack(side="left", padx=(8, 0))

        box = ui_frame(dlg, card=True)
        box.pack(fill="both", expand=True, padx=12, pady=(10, 8))
        sb_style = ("Modern.Vertical.TScrollbar" if widgets.CTK_AVAILABLE
                    else "Vertical.TScrollbar")
        lb_kw = dict(activestyle="dotbox", borderwidth=0, highlightthickness=0)
        if widgets.CTK_AVAILABLE:
            lb_kw.update(bg=UI["window"], fg=UI["text"],
                         selectbackground=UI["selection"],
                         selectforeground=UI["text"],
                         font=("TkDefaultFont", 11))
        lb = tk.Listbox(box, **lb_kw)
        sb = ttk.Scrollbar(box, orient="vertical", command=lb.yview,
                           style=sb_style)
        lb.configure(yscrollcommand=sb.set)
        pad = 8 if widgets.CTK_AVAILABLE else 0
        sb.pack(side="right", fill="y", pady=pad, padx=(0, pad))
        lb.pack(side="left", fill="both", expand=True, padx=(pad, 0), pady=pad)

        btns = ui_frame(dlg)
        btns.pack(fill="x", padx=14, pady=(0, 12))
        open_btn = ui_button(btns, "Open", primary=True, width=92)
        open_btn.pack(side="right")
        status_var = tk.StringVar(
            value="Case name (e.g. Hadley v Baxendale) or citation "
                  "(156 Eng. Rep. 145).")
        install_status_label(btns, status_var, padx=(0, 10))

        results: "list[eng_rep.ERCase]" = []   # rows behind the listbox lines
        gen = [0]                    # search generation; stale results dropped

        def show(cases: "list[eng_rep.ERCase]", note: str) -> None:
            results[:] = cases
            lb.delete(0, "end")
            for c in cases:
                lb.insert("end", f"{c.name}  ·  {c.er_cite}  ·  {c.neutral}")
            if cases:
                lb.selection_set(0)
            status_var.set(note)

        def search(_e=None) -> None:
            q = query_var.get().strip()
            if not q:
                return
            gen[0] += 1
            my_gen = gen[0]
            status_var.set("Searching…")

            def run() -> None:
                try:
                    m = eng_rep.ER_CITE_RE.search(q)
                    if m:
                        vol, page = int(m.group(1)), int(m.group(2))
                        cases = eng_rep.lookup(vol, page)
                        note = (f"{len(cases)} case(s) at {vol} E.R. {page}."
                                if cases else
                                f"{vol} Eng. Rep. {page} isn't in the index.")
                    else:
                        cap = 250
                        cases = eng_rep_name_search(q, cap)
                        if not cases:
                            note = ("No matching English Reports case."
                                    if eng_rep.is_available() else
                                    "The English Reports index isn't "
                                    "available.")
                        elif len(cases) == cap:
                            note = (f"Showing the best {cap} matches — add a "
                                    "word to narrow.")
                        else:
                            note = (f"{len(cases)} matches." if len(cases) > 1
                                    else "1 match.")
                except Exception as exc:
                    cases, note = [], f"Search failed: {exc}"

                def post() -> None:
                    if my_gen == gen[0] and lb.winfo_exists():
                        show(cases, note)

                try:
                    self.root.after(0, post)
                except tk.TclError:
                    pass  # app closed while searching

            threading.Thread(target=run, daemon=True).start()

        def open_selected(_e=None) -> None:
            sel = lb.curselection()
            if sel and results:
                # Parent on the root so the viewer outlives this box.
                open_eng_rep_case(self.root, results[sel[0]],
                                  self._status_var.set, app=self)

        search_btn.configure(command=search)
        open_btn.configure(command=open_selected)
        entry.bind("<Return>", search)
        lb.bind("<Double-Button-1>", open_selected)
        lb.bind("<Return>", open_selected)
        dlg.bind("<Escape>", lambda _e: dlg.destroy())
        entry.focus_set()

    # ------------------------------------------------------------------
    # Opinion database — find / open / merge / rebuild
    # ------------------------------------------------------------------

    def _open_db_record(self, scholar_id: str) -> None:
        """Open an opinion stored in the database, by its Scholar id — or,
        for one Google Scholar is still expected to revise, Scholar's current
        version of it, which then replaces the stored copy (see
        :meth:`GoogleScholarFetcher.current`)."""
        db = self._get_opinion_db()
        if db is None:
            return
        rec = db.get_by_scholar_id(scholar_id)
        if not rec or not rec.get("html"):
            messagebox.showwarning(
                "Not in Database",
                "That opinion is no longer in the database.",
            )
            return
        stored = (rec.get("url", ""), rec["html"])
        fetcher = self._get_scholar() if _SCHOLAR_AVAILABLE else None
        if fetcher is None or not hasattr(fetcher, "current"):
            self._open_scholar_window(*stored, None, None, "from database",
                                      True)
            return
        self._status_var.set("Opening the stored opinion…")

        def run() -> None:
            try:
                opened = fetcher.current(stored)
            except Exception as exc:
                print(f"[db] checking Scholar for a newer version failed: "
                      f"{exc}")
                opened = stored
            note = ("from database" if opened is stored
                    else "from Google Scholar (newer than the database's)")
            self._post_root(self._open_scholar_window, *opened, None, None,
                            note, True)

        threading.Thread(target=run, daemon=True).start()

    def _show_db_find(self) -> None:
        """Search the local opinion database by party name, reporter citation,
        or Google Scholar number — without touching the network."""
        db = self._get_opinion_db()
        if db is None:
            messagebox.showwarning(
                "Database Unavailable",
                "The opinion database could not be opened.",
            )
            return
        dlg = tk.Toplevel(self.root)
        dlg.title("Find Opinion in Database")
        dlg.resizable(False, False)
        frame = ttk.Frame(dlg, padding=12)
        frame.pack(fill="both", expand=True)
        ttk.Label(frame, text="Search:").grid(row=0, column=0, sticky="w")
        query_var = tk.StringVar()
        entry = ttk.Entry(frame, textvariable=query_var, width=46)
        entry.grid(row=0, column=1, padx=6, sticky="we")
        entry.focus_set()
        status_var = tk.StringVar(
            value=f"{db.count()} opinions stored   ·   "
                  "e.g.  Roe v. Wade   ·   410 U.S. 113   ·   <Scholar number>"
        )
        ttk.Label(frame, textvariable=status_var, foreground="gray").grid(
            row=1, column=0, columnspan=3, sticky="w", pady=(8, 0)
        )
        frame.columnconfigure(1, weight=1)

        def go(_e=None) -> None:
            q = query_var.get().strip()
            if not q:
                return
            try:
                hits = db.find(q)
            except Exception as exc:
                status_var.set(f"Search error: {exc}")
                return
            if not hits:
                status_var.set(f"No opinion in the database for {q!r}.")
                return
            # Even a single hit goes through the picker — it carries the
            # Open / Refresh / Delete actions for the stored opinion.
            dlg.destroy()
            _DbMatchDialog(self.root, self, hits)

        ttk.Button(frame, text="Find", command=go).grid(row=0, column=2)
        entry.bind("<Return>", go)

    def _merge_db_file(self) -> None:
        """Merge another ``opinions.jsonl`` into this one (e.g. one pulled from
        GitHub or shared by a colleague).  De-duped by Scholar number."""
        db = self._get_opinion_db()
        if db is None:
            messagebox.showwarning(
                "Database Unavailable",
                "The opinion database could not be opened.",
            )
            return
        path = filedialog.askopenfilename(
            title="Choose an opinions.jsonl to merge in",
            filetypes=[("Opinion database", "*.jsonl"), ("All files", "*.*")],
        )
        if not path:
            return
        try:
            same = Path(path).resolve() == Path(db.jsonl_path).resolve()
        except Exception:
            same = False
        if same:
            messagebox.showinfo(
                "Merge", "That is already the current database file."
            )
            return
        self._status_var.set("Merging database file…")

        def run() -> None:
            try:
                stats = db.merge_from(path)
            except Exception as exc:
                self._post_root(
                    lambda e=exc: messagebox.showerror("Merge Failed", str(e))
                )
                self._post_root(lambda: self._status_var.set("Merge failed."))
                return

            def done() -> None:
                self._status_var.set(
                    f"Merged: +{stats['added']} new, "
                    f"{stats['skipped']} already present."
                )
                msg = (
                    f"Added {stats['added']} new opinion(s).\n"
                    f"Skipped {stats['skipped']} already in the database."
                )
                if stats["errors"]:
                    msg += f"\n{stats['errors']} line(s) could not be read."
                if stats["added"]:
                    msg += (
                        f"\n\nRemember to commit {Path(db.jsonl_path).name} "
                        "to Git to sync the change."
                    )
                messagebox.showinfo("Merge Complete", msg)

            self._post_root(done)

        threading.Thread(target=run, daemon=True).start()

    def _rebuild_db_index(self) -> None:
        """Rebuild the local SQLite search index from ``opinions.jsonl`` (use
        after editing it by hand or resolving a Git merge)."""
        db = self._get_opinion_db()
        if db is None:
            messagebox.showwarning(
                "Database Unavailable",
                "The opinion database could not be opened.",
            )
            return
        self._status_var.set("Rebuilding search index…")

        def run() -> None:
            try:
                db.rebuild_index()
                n = db.count()
            except Exception as exc:
                self._post_root(
                    lambda e=exc: messagebox.showerror("Rebuild Failed", str(e))
                )
                return
            self._post_root(
                lambda: self._status_var.set(f"Search index rebuilt — {n} opinions.")
            )
            self._post_root(
                lambda: messagebox.showinfo(
                    "Index Rebuilt",
                    f"Search index rebuilt from {Path(db.jsonl_path).name}.\n"
                    f"{n} opinion(s) indexed.",
                )
            )

        threading.Thread(target=run, daemon=True).start()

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
        _BriefTextWindow(self.root, self, os.path.basename(path), text)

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
        _LinkedPdfWindow(self.root, self, pdf_data, os.path.basename(path))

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
            _LinkedPdfWindow(self.root, self, data, name)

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
        _BriefTextWindow(self.root, self, name, text)

    _HOTKEY_MODIFIERS = {
        "Shift_L", "Shift_R", "Control_L", "Control_R", "Alt_L", "Alt_R",
        "Meta_L", "Meta_R", "Command", "Command_L", "Command_R", "Win_L",
        "Win_R",
    }
    _HOTKEY_SPECIAL_KEYS = {
        "space": "space", "Return": "enter", "Escape": "esc",
        "BackSpace": "backspace", "Tab": "tab", "Delete": "delete",
        "Up": "up", "Down": "down", "Left": "left", "Right": "right",
        "Home": "home", "End": "end", "Prior": "page_up",
        "Next": "page_down", "Insert": "insert",
    }

    def _stop_global_hotkey(self) -> None:
        if self._hotkey_listener is None:
            return
        if sys.platform == "darwin":
            return
        try:
            self._hotkey_listener.stop()
        except Exception:
            pass
        self._hotkey_listener = None

    def _hotkey_from_event(self, event) -> Optional[str]:
        keysym = getattr(event, "keysym", "") or ""
        if keysym in self._HOTKEY_MODIFIERS:
            return None
        state = int(getattr(event, "state", 0) or 0)
        mods: list[str] = []
        if state & 0x0004:
            mods.append("<ctrl>")
        if state & 0x0008:
            mods.append("<alt>")
        # Tk reports Command/Windows as Mod2/Mod4 depending on platform/theme.
        if state & (0x0010 if sys.platform == "darwin" else 0x0040):
            mods.append("<cmd>")
        if state & 0x0001:
            mods.append("<shift>")

        if re.fullmatch(r"F\d{1,2}", keysym):
            key = f"<{keysym.lower()}>"
        elif keysym in self._HOTKEY_SPECIAL_KEYS:
            key = f"<{self._HOTKEY_SPECIAL_KEYS[keysym]}>"
        elif len(keysym) == 1 and keysym.isalnum():
            key = keysym.lower()
        else:
            ch = getattr(event, "char", "") or ""
            key = ch.lower() if len(ch) == 1 and ch.isprintable() else ""
        if not key:
            return ""
        if not mods and not re.fullmatch(r"<f\d{1,2}>", key):
            return ""
        return "+".join(mods + [key])

    def _apply_spotlight_hotkey(self, hotkey: str) -> bool:
        old = getattr(self, "_spotlight_hotkey", default_spotlight_hotkey())
        self._spotlight_hotkey = hotkey
        if sys.platform == "darwin" and self._hotkey_listener is not None:
            save_spotlight_hotkey(hotkey)
            return True
        self._setup_global_hotkey()
        if _HOTKEY_AVAILABLE and self._hotkey_listener is None:
            self._spotlight_hotkey = old
            self._setup_global_hotkey()
            return False
        save_spotlight_hotkey(hotkey)
        if self._tray is not None:
            self._tray.set_tooltip(self._tray_tooltip())
        return True

    def _show_spotlight_shortcut_dialog(self) -> None:
        if not _HOTKEY_AVAILABLE:
            messagebox.showinfo(
                "Spotlight Shortcut",
                "Global shortcuts need the pynput package.",
                parent=self.root,
            )
            return

        if sys.platform != "darwin":
            self._stop_global_hotkey()
        dlg = ui_toplevel(self.root)
        dlg.title("Spotlight Shortcut")
        dlg.geometry("500x190" if widgets.CTK_AVAILABLE else "480x170")
        dlg.resizable(False, False)
        dlg.grab_set()
        dlg.transient(self.root)

        outer = ui_frame(dlg)
        outer.pack(fill="both", expand=True, padx=16, pady=14)
        ui_label(outer, "Press the new shortcut", size=14, weight="bold",
                 anchor="w").pack(fill="x")
        ui_label(
            outer,
            "Use a modifier combo such as Ctrl+Alt+K, or a function key.",
            size=11, muted=True, anchor="w",
        ).pack(fill="x", pady=(2, 10))
        current_var = tk.StringVar(
            value=f"Current: {display_hotkey(self._spotlight_hotkey)}"
        )
        ui_label(outer, size=12, anchor="w", textvariable=current_var).pack(
            fill="x", pady=(0, 6)
        )
        status_var = tk.StringVar(
            value=(
                "Waiting for keys... On macOS, changes apply after relaunch."
                if sys.platform == "darwin" else "Waiting for keys..."
            )
        )
        ui_label(outer, size=11, muted=True, anchor="w",
                 textvariable=status_var).pack(fill="x")

        def close(restart: bool = True) -> None:
            try:
                dlg.grab_release()
            except tk.TclError:
                pass
            try:
                dlg.destroy()
            except tk.TclError:
                pass
            if restart:
                self._setup_global_hotkey()

        def on_key(event) -> str:
            modifier_bits = 0x0001 | 0x0004 | 0x0008 | 0x0010 | 0x0040
            if event.keysym == "Escape" and not (event.state & modifier_bits):
                close()
                return "break"
            hotkey = self._hotkey_from_event(event)
            if hotkey is None:
                return "break"
            if not hotkey:
                status_var.set("Use Ctrl, Alt, Shift, Cmd, or a function key.")
                return "break"
            if self._apply_spotlight_hotkey(hotkey):
                msg = f"Spotlight shortcut: {display_hotkey(hotkey)}"
                if sys.platform == "darwin":
                    msg += " (after relaunch)"
                self._status_var.set(msg)
                close(restart=False)
            else:
                status_var.set("That shortcut could not be registered.")
            return "break"

        btn_frame = ui_frame(dlg)
        btn_frame.pack(fill="x", padx=16, pady=(0, 14))
        ui_button(
            btn_frame, "Reset to Default", width=132,
            command=lambda: (
                self._apply_spotlight_hotkey(default_spotlight_hotkey()),
                close(restart=False),
            ),
        ).pack(side="left")
        ui_button(btn_frame, "Cancel", command=close, width=88).pack(
            side="right"
        )

        dlg.bind("<KeyPress>", on_key, add="+")
        dlg.protocol("WM_DELETE_WINDOW", close)
        dlg.after(50, dlg.focus_force)

    @staticmethod
    def _margin_choice_label(scale: float) -> str:
        """How a margin multiple reads in the margins dialog: "2×", the
        on-screen one marked."""
        text = f"{scale:g}×"
        if scale == 1.0:
            text += " (as on screen)"
        return text

    def _show_output_margins_dialog(self) -> None:
        """Settings ▸ Print & Download Margins…: how wide the margins of a
        cropped PDF are when it is saved or printed — the sides, and the top
        and foot — as multiples of the margin the viewer shows on screen
        (see :func:`output_margins`)."""
        dlg = ui_toplevel(self.root)
        dlg.title("Print & Download Margins")
        dlg.resizable(False, False)
        dlg.transient(self.root)
        ensure_modern_ttk_styles(dlg)

        outer = ui_frame(dlg)
        outer.pack(fill="both", expand=True, padx=16, pady=14)
        ui_label(outer, "Margins of saved and printed pages", size=14,
                 weight="bold", anchor="w").pack(fill="x")
        ui_label(
            outer,
            "For PDFs cropped to their text: opinions, the U.S. Reports, "
            "the Statutes at Large.\nEach is a multiple of the margin the "
            "viewer shows on screen.",
            size=11, muted=True, anchor="w",
        ).pack(fill="x", pady=(2, 10))

        labels = [self._margin_choice_label(s) for s in OUTPUT_MARGIN_CHOICES]
        by_label = dict(zip(labels, OUTPUT_MARGIN_CHOICES))
        sides, ends = output_margins()
        variables = []
        for title, value in (("Side margins", sides),
                             ("Top and bottom margins", ends)):
            row = ui_frame(outer)
            row.pack(fill="x", pady=(0, 8))
            ui_label(row, title, anchor="w").pack(side="left")
            var = tk.StringVar(master=dlg,
                               value=self._margin_choice_label(value))
            ttk.Combobox(
                row, textvariable=var, values=labels, state="readonly",
                width=18,
                style="Modern.TCombobox" if widgets.CTK_AVAILABLE else "TCombobox",
            ).pack(side="right")
            variables.append(var)

        def chosen(var, fallback: float) -> float:
            return by_label.get(var.get(), fallback)

        def save() -> None:
            new = (chosen(variables[0], sides), chosen(variables[1], ends))
            save_output_margins(*new)
            self._status_var.set(
                "Print and download margins: sides "
                f"{new[0]:g}×, top and bottom {new[1]:g}×")
            dlg.destroy()

        def reset() -> None:
            for var, value in zip(variables, OUTPUT_MARGINS_DEFAULT):
                var.set(self._margin_choice_label(value))

        btns = ui_frame(dlg)
        btns.pack(fill="x", padx=16, pady=(0, 14))
        ui_button(btns, "Save", command=save, primary=True,
                  width=88).pack(side="right")
        ui_button(btns, "Cancel", command=dlg.destroy, width=88).pack(
            side="right", padx=(0, 8))
        ui_button(btns, "Reset to Default", command=reset,
                  width=132).pack(side="left")
        dlg.bind("<Return>", lambda _e: save())
        dlg.bind("<Escape>", lambda _e: dlg.destroy())
        dlg.after(50, dlg.focus_force)

    # ------------------------------------------------------------------
    # CourtListener API token
    # ------------------------------------------------------------------

    _TOKEN_SIGNUP_URL = "https://www.courtlistener.com/sign-in/"

    def _prompt_for_token_if_missing(self) -> None:
        """First run: no token is saved anywhere, so offer to enter one now.

        Without a token every CourtListener search and text fetch is dead, and
        since the app starts hidden in the background there is nothing on
        screen to hint at what is missing — the user would otherwise meet the
        gap at their first search.  Skipped when a token is already in hand
        (config file or COURTLISTENER_TOKEN) and once the user has ticked
        "Don't ask again"."""
        if self._token_var.get().strip() or token_prompt_suppressed():
            return
        try:
            self._show_token_dialog(first_run=True)
        except tk.TclError:
            pass

    def _show_settings_dialog(self) -> None:
        self._show_token_dialog()

    def _show_token_dialog(
        self, first_run: bool = False, wait: bool = False,
    ) -> None:
        """The API-token editor, reached from Settings → API Token… and from
        startup.  ``first_run`` turns it into a welcome pane: where to get a
        token, a "Don't ask again" opt-out, and Skip in place of Cancel.
        ``wait`` blocks until the dialog closes, for callers that want to go on
        to use the token (main thread only).

        The entry edits a dialog-local variable, so the app's live token
        changes only once a token has been saved."""
        dlg = ui_toplevel(self.root)
        dlg.title("CourtListener API Token" if first_run else "Settings")
        if first_run:
            dw, dh = (540, 400) if widgets.CTK_AVAILABLE else (520, 350)
        else:
            dw, dh = (480, 240) if widgets.CTK_AVAILABLE else (460, 205)
        # Centre it ourselves: on the first run the root window is usually
        # still withdrawn, so there is no parent for the WM to centre over.
        _ax, _ay, _aw, _ah = work_area(dlg)
        dlg.geometry(
            f"{dw}x{dh}+{_ax + max(0, (_aw - dw) // 2)}"
            f"+{_ay + max(0, (_ah - dh) // 3)}"
        )
        dlg.resizable(False, False)
        # A withdrawn root — the default background start — must not become
        # this dialog's master: window managers hide a transient whose master
        # is hidden, which would leave the prompt invisible.
        if not self._root_hidden:
            dlg.transient(self.root)
        dlg.grab_set()

        token_var = tk.StringVar(master=dlg, value=self._token_var.get())
        status_var = tk.StringVar(master=dlg, value="")
        suppress_var = tk.BooleanVar(master=dlg, value=False)
        show_var = tk.BooleanVar(master=dlg, value=False)
        checking = {"busy": False}

        outer = ui_frame(dlg)
        outer.pack(fill="both", expand=True, padx=16, pady=14)
        ui_label(outer, "CourtListener API Token", size=14, weight="bold",
                 anchor="w").pack(fill="x")
        ui_label(
            outer,
            "GetCases reads case law through CourtListener, which needs a\n"
            "free API token.  Create an account, copy the token from your\n"
            "profile's API page, and paste it below.\n\n"
            "Skipping is fine — Google Scholar, the U.S. Code, the CFR, the\n"
            "Constitution, and state statutes all work without a token."
            if first_run else
            "Used for CourtListener search and text retrieval.",
            size=11, muted=True, anchor="w",
        ).pack(fill="x", pady=(2, 10))

        entry = ui_entry(outer, textvariable=token_var, show="*")
        entry.pack(fill="x")

        def _toggle() -> None:
            entry.configure(show="" if show_var.get() else "*")

        row = ui_frame(outer)
        row.pack(fill="x", pady=(8, 0))
        ui_checkbox(row, "Show token", show_var, _toggle).pack(side="left")
        ui_button(
            row, "Get a token…", width=120,
            command=lambda: webbrowser.open(self._TOKEN_SIGNUP_URL),
        ).pack(side="right")

        ui_label(outer, textvariable=status_var, size=11, muted=True,
                 anchor="w").pack(fill="x", pady=(8, 0))

        if first_run:
            ui_checkbox(outer, "Don't ask again", suppress_var).pack(
                anchor="w", pady=(6, 0))

        def close() -> None:
            if first_run and suppress_var.get():
                save_token_prompt_suppressed(True)
            try:
                dlg.grab_release()
                dlg.destroy()
            except tk.TclError:
                pass

        def commit(token: str) -> None:
            self._token_var.set(token)
            save_token(token)
            close()

        def checked(token: str, error: Optional[str]) -> None:
            checking["busy"] = False
            try:
                ui_button_enable(save_btn, True)
                entry.configure(state="normal")
            except Exception:
                return  # dialog closed under us
            if error is None:
                commit(token)
                return
            status_var.set(error)
            # A token that didn't answer isn't necessarily wrong — the network
            # may just be down — so offer to keep it rather than discard it.
            if messagebox.askyesno(
                "Token Not Verified", f"{error}\n\nSave it anyway?",
                parent=dlg,
            ):
                commit(token)

        def save() -> None:
            if checking["busy"]:
                return
            token = token_var.get().strip()
            if not token:
                # An empty box is a skip, unless it clears a saved token —
                # that is a deliberate "forget my token".
                if self._token_var.get().strip():
                    commit("")
                else:
                    close()
                return
            checking["busy"] = True
            status_var.set("Checking the token with CourtListener…")
            ui_button_enable(save_btn, False)
            entry.configure(state="disabled")  # commit what was checked

            def run() -> None:
                error = _verify_token(token)
                try:
                    self.root.after(0, lambda: checked(token, error))
                except tk.TclError:
                    pass

            threading.Thread(target=run, daemon=True).start()

        btn_frame = ui_frame(dlg)
        btn_frame.pack(fill="x", padx=16, pady=(0, 14))
        save_btn = ui_button(
            btn_frame, "Save & Close", primary=True, width=120, command=save,
        )
        save_btn.pack(side="right")
        ui_button(
            btn_frame, "Skip for now" if first_run else "Cancel",
            command=close, width=110 if first_run else 88,
        ).pack(side="right", padx=8)

        dlg.bind("<Return>", lambda _e: save())
        dlg.bind("<Escape>", lambda _e: close())
        dlg.protocol("WM_DELETE_WINDOW", close)

        def _raise() -> None:
            try:
                dlg.lift()
                if sys.platform == "win32":
                    self._win_force_foreground(dlg)
                dlg.focus_force()
                entry.focus_set()
            except tk.TclError:
                pass

        dlg.after(50, _raise)

        if wait:
            self.root.wait_window(dlg)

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
                    self.root.after(0, self._show_token_dialog)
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
                self._show_token_dialog(wait=True)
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

                pdf_url = self._resolve_pdf_url(client, item)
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

    def _save_scholar_us_reports_cite(self, item: dict, cite: str) -> bool:
        """Persist a newly known U.S. Reports cite for a Scholar opinion."""
        us_cite = normalized_us_cite(cite)
        if not us_cite:
            return False
        sid = str(item.get("scholar_id") or "").strip()
        if not sid:
            try:
                import opinion_db
                for key in ("scholar_url", "_scholar_url", "url"):
                    sid = opinion_db.scholar_id_from_url(
                        str(item.get(key) or "")
                    ) or ""
                    if sid:
                        break
            except Exception:
                return False
        if not sid:
            return False
        try:
            db = self._get_opinion_db()
            if db is not None and db.save_parallel_citation(sid, us_cite):
                print(
                    f"[db] saved parallel cite {us_cite} for "
                    f"Scholar opinion {sid}"
                )
                return True
        except Exception as exc:
            print(f"[db] saving U.S. Reports parallel cite failed: {exc}")
        return False

    def _resolve_pdf_url(
        self, client: Optional[CourtListenerClient], item: dict
    ) -> Optional[str]:
        """
        Attempt to find a PDF URL for the selected search result.

        Strategy (local_path always preferred over download_url):
        0. US Reports citation → LOC CDN preferred for vols 1-501 (GovInfo
           backup), GovInfo preferred for vols 502-583 (LOC CDN backup through
           vol 542) — the two asked at once — then an opinion carved from the
           Court's own volume PDF (vols 584+; fetched from supremecourt.gov
           once and kept in the "US Reports" folder).  Volumes on none of
           those fall through to local_path.  ``_official_only`` on the item
           stops there: the official scan of the U.S. cite it carries, or
           nothing.
        0.5. Non-SCOTUS cases: try static.case.law (Harvard CAP) first.
             Only falls through if the URL returns a non-200 response.
        1. local_path from the search result (if already present).
        2. Fetch the opinion directly by ID to get its local_path.
        3. download_url from the search result (original court source).
        4. download_url from the fetched opinion record.
        5. Walk the cluster's sub_opinions checking local_path then download_url.
        6. Recent SCOTUS case metadata → supremecourt.gov's term archive.
        7. If the sparse saved record had no CourtListener ids, resolve it on
           CourtListener by citation or by SCOTUS name + year/docket and retry
           that matched cluster's PDF fields.
        8. For a SCOTUS decision more than four years old, inspect Google
           Scholar's initial result-page parallel citations, then up to 50
           CourtListener citing cases (ten at a time, newest first) for a
           missing U.S. Reports cite and retry the official-report PDF paths.
        """
        storage_base = "https://storage.courtlistener.com/"
        item.pop("_case_law_pdf_choices", None)
        # A U.S. Reports cite the caller already holds — saved beside the
        # opinion in the database, or printed in its header.  Every official
        # report path keys on one, so this is tried before anything goes
        # looking for a cite on CourtListener or Google Scholar.
        given_us_cite = normalized_us_cite(
            str(item.pop("_us_reports_cite", "") or "")
        )
        skip_metadata_fallback = bool(
            item.get("_skip_pdf_metadata_fallback")
        )

        def _remember_us_reports_cite(cite: str) -> str:
            """Keep a discovered cite on this resolver copy and in the DB."""
            normalized = normalized_us_cite(cite)
            if (
                normalized
                and item.get("_us_reports_cite") != normalized
            ):
                item["_us_reports_cite"] = normalized
                self._save_scholar_us_reports_cite(item, normalized)
            return normalized

        # Determine whether this is a SCOTUS case.
        court_val = str(item.get("court_id") or "")
        is_scotus = "scotus" in court_val
        # The case as the record names it.  Both collections can hold more
        # than one scan for a citation — several reporters printing the same
        # case (case.law), or two opinions beginning on one U.S. Reports page
        # — and this is what tells them apart.
        expected_name = re.sub(
            r"<[^>]+>", "",
            str(item.get("caseName") or item.get("case_name") or ""),
        ).strip()

        def _head_ok(url: str, label: str, pdf_only: bool = False) -> bool:
            """Whether *url* answers.  ``pdf_only`` is for a source that
            serves its scans directly: GovInfo answers a PDF it does not hold
            by redirecting to a "page not found" that itself returns 200, and
            taken for the scan, that page stood between the reader and the
            Library of Congress copy behind it."""
            load_step(resolve_step_text(label, url))
            # A download of it already under way — sent ahead by the case's
            # opening (see _CaseOpenRace) — answers sooner than a HEAD would.
            if not is_courtlistener_url(url) and shared_pdf_answer(url):
                print(f"[resolve] {label} is already downloaded: {url}")
                return True
            try:
                session = (
                    client._session if is_courtlistener_url(url)
                    else web_session.anon_session
                )
                headers = dict(web_session.anon_session.headers)
                if session is not web_session.anon_session:
                    auth = getattr(session, "headers", {}).get("Authorization")
                    if auth:
                        headers["Authorization"] = auth
                resp = session.head(
                    url, timeout=10, allow_redirects=True, headers=headers)
                if resp.status_code == 200:
                    kind = str((getattr(resp, "headers", None) or {}).get(
                        "Content-Type") or "").lower()
                    if pdf_only and "html" in kind:
                        print(f"[resolve] {label} is a web page, not the "
                              f"scan: {url}")
                        return False
                    return True
                print(f"[resolve] {label} returned {resp.status_code}: {url}")
            except Exception as exc:
                print(f"[resolve] {label} check failed ({exc}): {url}")
            return False

        # 0. Official US Reports PDF — try every U.S.-Reports cite among them.
        #    For vols 1-501 the LOC (Library of Congress) CDN scan is preferred,
        #    with GPO's GovInfo edition only as a backup; for vols 502-583
        #    GovInfo is preferred, with the LOC CDN as backup through vol 542.
        #    Beyond that an opinion is carved out of the Court's bound-volume/
        #    preliminary-print PDF (vols 584+; downloaded from supremecourt.gov
        #    on first use, reused from the "US Reports" folder after).
        def _which_opinion(cite: str, url: str) -> str:
            """The scan to open of those beginning on the cited page, keeping
            the others for the window's PDF menu when the case name could not
            say which is which (see :func:`us_reports_page_choice`)."""
            chosen, choices = us_reports_page_choice(
                cite, url, expected_name)
            if choices:
                item["_case_law_pdf_choices"] = choices
            return chosen

        def _probe_govinfo(cite: str) -> Optional[tuple]:
            """Whether GovInfo has the scan: ``(link url, the direct PDF's
            url)`` by its stable link, ``("", direct url)`` by the file
            alone, or None."""
            gov = us_reports_scans.us_reports_govinfo_url(cite)
            if not gov:
                return None
            link_url, direct_url = gov
            if _head_ok(link_url, "GovInfo link", pdf_only=True):
                return link_url, direct_url
            if _head_ok(direct_url, "GovInfo direct PDF", pdf_only=True):
                return "", direct_url
            return None

        def _take_govinfo(cite: str, found: tuple) -> str:
            link_url, direct_url = found
            if not link_url:
                print(f"[resolve] using GovInfo direct PDF URL: {direct_url}")
                return _which_opinion(cite, direct_url)
            print(f"[resolve] using GovInfo link URL: {link_url}")
            # The stable link redirects to the first opinion on the page;
            # where a second one begins there too, the scans themselves are
            # what have to be chosen between.
            chosen = _which_opinion(cite, direct_url)
            return link_url if chosen == direct_url else chosen

        def _probe_loc(cite: str, preferred: bool = False) -> Optional[str]:
            loc_url = us_reports_scans.us_reports_loc_url(cite)
            if not loc_url:
                return None
            if preferred:
                # Where its copy is the one wanted, the Library is asked for
                # the file itself: its HEAD took one to three seconds, the
                # file a fraction of one — and the download is kept for the
                # window to show (see shared_pdf_bytes).  A download that
                # fails outright leaves it to the HEAD.
                load_step(resolve_step_text("LOC US Reports", loc_url))
                try:
                    if shared_pdf_bytes(loc_url, client=client, probe=True):
                        return loc_url
                    return None
                except Exception as exc:
                    print(f"[resolve] LOC download check failed ({exc}): "
                          f"{loc_url}")
            if _head_ok(loc_url, "LOC US Reports", pdf_only=True):
                return loc_url
            return None

        def _take_loc(cite: str, loc_url: str) -> str:
            print(f"[resolve] using LOC US Reports PDF: {loc_url}")
            return _which_opinion(cite, loc_url)

        def _try_official_us_reports(cite: str) -> Optional[str]:
            """Try every official-report source for one U.S. citation."""
            m = US_CITE_RE.search(cite)
            loc_preferred = bool(m) and int(m.group(1)) <= LOC_PREFERRED_MAX
            # Both are asked at once, and both answers waited for; the
            # preferred one that has the scan is taken.  (Which of a page's
            # opinions to open is settled after, for the source taken alone —
            # what it finds goes on the item.)
            loc, gov = in_parallel(lambda: _probe_loc(cite, loc_preferred),
                                    lambda: _probe_govinfo(cite))
            answers = {}
            for name, future in (("loc", loc), ("gov", gov)):
                try:
                    answers[name] = future.result()
                except Exception as exc:
                    print(f"[resolve] {name} check failed for {cite!r}: {exc}")
                    answers[name] = None
            sources = (
                (("loc", _take_loc), ("gov", _take_govinfo)) if loc_preferred
                else (("gov", _take_govinfo), ("loc", _take_loc))
            )
            # Every path below keys on a U.S. Reports cite, so whichever one
            # succeeds names the pages the reader is about to see.  Record it:
            # a case reached through Google Scholar's S. Ct. text often carries
            # no U.S. cite of its own, and the saved file should still be named
            # for the reporter it was carved out of (see
            # build_default_filename).
            for name, take in sources:
                if answers[name]:
                    url = take(cite, answers[name])
                    _remember_us_reports_cite(cite)
                    return url
            if m and (us_reports_pdf.has_volume(int(m.group(1)))
                      or int(m.group(1)) >= us_reports_pdf.SC_DOWNLOAD_MIN):
                load_step(f"Looking for {cite} in the Supreme Court's own "
                           "volume of the U.S. Reports…")
            local_pdf = us_reports_pdf.extract_citation(cite)
            if local_pdf is not None:
                url = local_pdf.as_uri()
                print(f"[resolve] using local US Reports volume: {url}")
                _remember_us_reports_cite(cite)
                return url
            return None

        # A U.S. Reports cite the caller already holds is tried before any
        # network lookup at all: it is what every official-report path keys on,
        # and it came from the opinion's own record.  Only when it finds
        # nothing does the search below — the cluster's parallel cites, then
        # CourtListener and Google Scholar — get a turn.
        if given_us_cite:
            print(f"[resolve] trying the known U.S. Reports cite first: "
                  f"{given_us_cite}")
            url = _try_official_us_reports(given_us_cite)
            if url is not None:
                return url
        # Asked for the official scan alone — before CourtListener has said
        # anything about the case (see _CaseOpenRace.official_scan).
        if item.get("_official_only"):
            return None

        # ``_pdf_item`` normally folds these in before starting the worker.
        # Repeat the lightweight read here so an opinion-database load that
        # completed in the meantime is still honored by this resolution pass.
        scholar_id = str(item.get("scholar_id") or "").strip()
        if scholar_id:
            try:
                db = self._get_opinion_db()
                saved_cites = (
                    db.stored_citations(scholar_id) if db is not None else []
                )
                raw_cites = item.get("citation") or []
                merged_cites = (
                    list(raw_cites)
                    if isinstance(raw_cites, (list, tuple))
                    else [raw_cites]
                )
                for cite in saved_cites:
                    if cite not in merged_cites:
                        merged_cites.append(cite)
                if merged_cites:
                    item["citation"] = merged_cites
            except Exception as exc:
                print(f"[db] loading saved parallel citations failed: {exc}")

        # Gather EVERY citation we know — the search result often exposes only
        # one (frequently a nominative reporter like "19 How. 393"), while the
        # parallel U.S./F. cite that finds a PDF lives on the cluster record.
        load_step("Gathering the case's parallel citations…")
        all_cites = case_records.gather_all_citations(client, item)
        print(f"[resolve] citations to try: {all_cites}")
        known_us = next(
            (normalized_us_cite(cite) for cite in all_cites
             if normalized_us_cite(cite)),
            "",
        )
        if known_us:
            _remember_us_reports_cite(known_us)

        # A SCOTUS opinion opened from Google Scholar sometimes carries only its
        # Supreme Court Reporter ("S. Ct.") cite, not the "U.S." cite every
        # official-PDF path below keys on.  Ask CourtListener whether that
        # S. Ct. cite has a parallel U.S. Reports cite and, if so, try it too —
        # that's what lets "PDF" reach the official opinion scan.
        is_scotus = is_scotus or any(
            US_CITE_RE.search(c) or SCT_CITE_RE.search(c)
            for c in all_cites
        )
        if is_scotus:
            load_step("Asking CourtListener for the U.S. Reports citation…")
        us_from_sct = us_reports_cite_via_courtlistener(client, all_cites)
        if us_from_sct and us_from_sct not in all_cites:
            print(f"[resolve] S. Ct. cite resolved to U.S. Reports cite: "
                  f"{us_from_sct}")
            all_cites.append(us_from_sct)
            _remember_us_reports_cite(us_from_sct)

        for cite in all_cites:
            url = _try_official_us_reports(cite)
            if url is not None:
                return url

        # 0.4. A page several cases begin on, and no official scan of it.
        #      That is nearly always a page of orders — the U.S. Reports print
        #      them a dozen to a page, and 498 U.S. 807 grants certiorari in
        #      eleven cases — which CAP files one order at a time under its
        #      own case name.  The case the item names picks the file, and
        #      failing that the case it was cited *in* (an opinion citing its
        #      own grant: "We granted certiorari, 498 U. S. 807").  Where
        #      neither does, a page of nothing but orders still opens: every
        #      order's file shows that same page, and it is named for no case
        #      (see ``_orders_page``).  Anything else stops here, every rung
        #      below being a guess — the last one opened another case.
        if known_us:
            load_step(f"Checking static.case.law for other cases at "
                       f"{known_us}…")
            page_cases = case_law_files.case_law_page_cases(known_us)
            if len(page_cases) > 1:
                chosen = (
                    match_page_opinion(page_cases, expected_name)
                    or match_page_opinion(
                        page_cases, str(item.get("_context_name") or ""))
                )
                if chosen is not None and _head_ok(
                        chosen.url, "static.case.law order", pdf_only=True):
                    print(f"[resolve] {known_us} is a page of orders; "
                          f"{chosen.name!r}'s is {chosen.url}")
                    item["_order_name"] = chosen.name
                    return chosen.url
                # (A citation typed on its own, with no case read in to
                # pick the order, asks which instead — see
                # open_cited_case_pdf's ask_orders.)
                if (orders_only(page_cases)
                        and not item.get("_ask_orders")
                        and _head_ok(page_cases[0].url,
                                     "static.case.law page of orders",
                                     pdf_only=True)):
                    print(f"[resolve] {known_us} is a page of orders in "
                          f"{len(page_cases)} cases; showing the page itself")
                    item["_orders_page"] = True
                    return page_cases[0].url
                item["_page_mates"] = len(page_cases)
                # …for the reader to choose among (see open_cited_case_pdf).
                item["_page_mate_opinions"] = page_cases
                print(f"[resolve] {len(page_cases)} cases begin at "
                      f"{known_us}, and nothing says which")
                return None

        # 0.5. Non-SCOTUS: the Harvard CAP static.case.law copy.  Try every
        #      parallel cite before giving up; when more than one reporter scan
        #      exists, keep all of them for the case window's PDF menu.
        if not is_scotus:
            load_step("Checking static.case.law's scans of the reports…")
            choices = case_law_files.case_law_pdf_choices_for_cites(
                all_cites, expected_name=expected_name)
            if choices:
                item["_case_law_pdf_choices"] = choices
                # A parallel cite that settles which case it is beats a page
                # of several the reader would have to choose among.
                url = settled_choice(choices).url
                print(f"[resolve] using static.case.law PDF: {url}")
                return url

        # 1. local_path already present on the search result
        local = item.get("local_path") or item.get("localPath") or ""
        if local:
            url = storage_base + local.lstrip("/")
            if _head_ok(url, "local_path (search result)"):
                print(f"[resolve] using local_path from search result: {local}")
                return url

        # 2. Fetch the opinion directly to get its local_path (preferred over
        #    download_url — CourtListener's stored copy is more reliable than
        #    the original court URL).
        opinion_id = item.get("id")
        fetched_op: Optional[dict] = None
        if opinion_id:
            try:
                print(f"[resolve] fetching opinion {opinion_id} for local_path")
                load_step("Asking CourtListener for its stored copy…")
                fetched_op = client.get_opinion(
                    int(opinion_id), fields="local_path,download_url")
                print(f"[resolve] opinion local_path = {fetched_op.get('local_path')!r}")
                print(f"[resolve] opinion download_url = {fetched_op.get('download_url')!r}")
                local = fetched_op.get("local_path") or ""
                if local:
                    url = storage_base + local.lstrip("/")
                    if _head_ok(url, "local_path (opinion record)"):
                        print(f"[resolve] using local_path from opinion record")
                        return url
            except Exception as exc:
                print(f"[resolve] direct opinion fetch failed: {exc}")

        # 3. download_url from the search result (original court source)
        url = item.get("download_url") or ""
        if url:
            if _head_ok(url, "download_url (search result)"):
                print(f"[resolve] using download_url from search result: {url}")
                return url

        # 4. download_url from the fetched opinion record
        if fetched_op:
            dl = fetched_op.get("download_url") or ""
            if dl:
                if _head_ok(dl, "download_url (opinion record)"):
                    print(f"[resolve] using download_url from opinion record: {dl}")
                    return dl

        # 5. Fall back to cluster → sub_opinions walk
        cluster_id = item.get("cluster_id") or item.get("id")
        if cluster_id:
            try:
                print(f"[resolve] fetching cluster {cluster_id}")
                load_step("Going through CourtListener's record of the "
                           "case…")
                cluster = client.get_cluster(
                    int(cluster_id), fields="sub_opinions,filepath_pdf_harvard")
                print(f"[resolve] sub_opinions = {cluster.get('sub_opinions')!r}")
                for op_url in cluster.get("sub_opinions", []):
                    print(f"[resolve] fetching sub-opinion {op_url}")
                    op = client._get_url(op_url, {"fields": "download_url,local_path"})
                    print(f"[resolve]   local_path={op.get('local_path')!r}  download_url={op.get('download_url')!r}")
                    local = op.get("local_path") or ""
                    if local:
                        url = storage_base + local.lstrip("/")
                        if _head_ok(url, "local_path (sub-opinion)"):
                            return url
                    dl = op.get("download_url") or ""
                    if dl:
                        if _head_ok(dl, "download_url (sub-opinion)"):
                            return dl
                # The case's Harvard scan, which CourtListener keeps on the
                # cluster rather than on an opinion — what its site's PDF
                # link serves.  Pierson v. Post's opinion has neither path;
                # its cluster's filepath_pdf_harvard is harvard_pdf/5618666.pdf.
                # (static.case.law, step 0.5, holds the same scan, but under
                # its own name for the reporter: CourtListener files Pierson
                # as "3 Cai. Cas. 175", which static.case.law has as 3 Cai.)
                harvard = cluster.get("filepath_pdf_harvard") or ""
                if harvard:
                    url = storage_base + harvard.lstrip("/")
                    if _head_ok(url, "Harvard scan (cluster)"):
                        print(f"[resolve] using the cluster's Harvard scan: "
                              f"{harvard}")
                        return url
            except Exception as exc:
                print(f"[resolve] cluster walk failed: {exc}")

        # 6. Recent Supreme Court cases may have neither a reporter scan nor a
        # downloadable path on their saved Scholar/CourtListener record.  The
        # Court's term archive is authoritative and carries the released PDF.
        if is_scotus and not skip_metadata_fallback:
            load_step("Checking the Supreme Court's slip-opinion archive…")
            slip_url = case_records.scotus_slip_pdf_url(item, all_cites)
            if slip_url:
                return slip_url

            # 7. If the saved item was too sparse to expose CourtListener ids,
            # resolve it by citation or SCOTUS name + year/docket, then rerun
            # the existing PDF ladder for that exact cluster.
            load_step("Looking the case up on CourtListener by name and "
                       "date…")
            target = case_records.courtlistener_pdf_fallback_item(
                client, item, all_cites,
            )
            if target:
                retry_item = dict(target)
                retry_item["_skip_pdf_metadata_fallback"] = True
                url = self._resolve_pdf_url(client, retry_item)
                if url:
                    if retry_item.get("_us_reports_cite"):
                        _remember_us_reports_cite(
                            str(retry_item["_us_reports_cite"])
                        )
                    print(
                        "[resolve] using PDF from metadata-matched "
                        "CourtListener cluster"
                    )
                    return url

            # 8. Older S. Ct.-only decisions sometimes acquire a U.S. Reports
            # cite years after Scholar and CourtListener created their target
            # records.  Once every ordinary PDF and slip-opinion path has
            # missed, recover that cite from Scholar's result page or from
            # later citing opinions, then retry only the official-report paths.
            fetcher = None
            if _SCHOLAR_AVAILABLE:
                try:
                    fetcher = self._get_scholar()
                except Exception as exc:
                    print(
                        "[resolve] Google Scholar fallback unavailable: "
                        f"{exc}"
                    )
            load_step("Looking for a U.S. Reports citation in Google Scholar "
                       "and in later opinions…")
            recovered_us = us_reports_cites.late_scotus_us_reports_cite(
                client, fetcher, item, all_cites,
            )
            if recovered_us:
                _remember_us_reports_cite(recovered_us)
                print(
                    "[resolve] late U.S. Reports cite recovered: "
                    f"{recovered_us}"
                )
                url = _try_official_us_reports(recovered_us)
                if url is not None:
                    return url

        return None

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
            # The scan and the result's own page, raced (see _CaseOpenRace).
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
        result (see _CaseOpenRace), but without asking Scholar, which has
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
                                w._retry_scholar_link(cite, pin, url,
                                                      attempts=attempts)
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
                            w._retry_scholar_link(cite, pin, url,
                                                  attempts=attempts)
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
            win._search_for_scholar_version(source.text)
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
            win._search_for_scholar_version(plain)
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
            self._open_file(path)

    def _on_text_download_done(self, path: str) -> None:
        self._status_var.set(f"Saved: {path}")
        if messagebox.askyesno(
            "Text Saved",
            f"No PDF was available.\nOpinion text saved to:\n{path}\n\nOpen it now?",
        ):
            self._open_file(path)

    @staticmethod
    def _open_file(path: str) -> None:
        if sys.platform == "win32":
            os.startfile(path)  # type: ignore[attr-defined]
        elif sys.platform == "darwin":
            subprocess.Popen(["open", path])
        else:
            subprocess.Popen(["xdg-open", path])


class _BookmarkOrganizer:
    """The Organize Bookmarks window: every folder and bookmark in one tree.

    A folder is a row with its bookmarks under it, and the bookmarks in no
    folder follow the folders, at the top level — the Bookmarks menu, laid
    out to be rearranged.  Drag a bookmark onto a folder (or onto a bookmark
    in it) to move it there, or onto the top level to take it out of its
    folder; hold Ctrl (Option on a Mac) as you drop it to put it there as
    well, rather than move it — a case can be in any number of folders.  The
    buttons and the right-click menu do the same, and make, rename and delete
    the folders.  Double-click a bookmark, or press Return, to open it.

    The tree is rebuilt from the app's bookmarks whenever they change, here
    or anywhere else, so it never shows a folder as it was.
    """

    _W, _H = 660, 480
    #: How far the pointer travels before a press on a row becomes a drag.
    _DRAG_SLOP = 6

    def __init__(self, app, parent: tk.Misc) -> None:
        self._app = app
        # Placed before it is made: measuring *parent* brings Tk's pending
        # work up to date, which put a window already made on screen, empty,
        # at the system's default spot until it was moved here.
        spec = f"{self._W}x{self._H}"
        try:
            parent.update_idletasks()
            x = parent.winfo_rootx() + 40
            y = parent.winfo_rooty() + 40
            spec = f"{self._W}x{self._H}+{x}+{y}"
        except (AttributeError, tk.TclError):
            pass
        self._win = ui_toplevel(app.window_master(parent))
        ensure_modern_ttk_styles(self._win)
        self._win.title("Organize Bookmarks")
        self._win.minsize(460, 300)
        try:
            self._win.geometry(spec)
        except tk.TclError:
            self._win.geometry(f"{self._W}x{self._H}")
        # tree row -> ("folder", folder id, None), ("bookmark", folder id,
        # key) or ("empty", folder id, None); rebuilt with the tree.
        self._rows: dict = {}
        self._closed: set = set()     # folders the reader has collapsed
        self._drag: Optional[dict] = None
        self._drop_row = ""
        self._icon = app._bookmark_folder_icon()
        self._build()
        app._bookmark_listeners.append(self._refresh)
        self._win.bind("<Destroy>", self._on_destroy, add="+")
        list_in_window_menu(app, self._win)
        self._refresh()

    # -- building ----------------------------------------------------------

    def _build(self) -> None:
        outer = ui_frame(self._win)
        outer.pack(fill="both", expand=True, padx=14, pady=12)
        copy_key = "Option" if sys.platform == "darwin" else "Ctrl"
        hint = ui_label(
            outer, size=12, muted=True, anchor="w",
            text=("Drag a bookmark onto a folder to move it there — hold "
                  f"{copy_key} as you drop it to add it there as well. A "
                  "case can be in any number of folders."))
        try:
            hint.configure(wraplength=self._W - 40, justify="left")
        except (tk.TclError, ValueError):
            pass
        hint.pack(fill="x", pady=(0, 8))
        body = ui_frame(outer)
        body.pack(fill="both", expand=True)
        side = ui_frame(body)
        side.pack(side="right", fill="y", padx=(12, 0))
        tree_box = ui_frame(body)
        tree_box.pack(side="left", fill="both", expand=True)
        style = "Modern.Treeview" if widgets.CTK_AVAILABLE else "Treeview"
        tree = ttk.Treeview(tree_box, show="tree", selectmode="browse",
                            style=style)
        bar = ttk.Scrollbar(tree_box, orient="vertical", command=tree.yview)
        tree.configure(yscrollcommand=bar.set)
        bar.pack(side="right", fill="y")
        tree.pack(side="left", fill="both", expand=True)
        tree.tag_configure("empty", foreground=UI["muted"])
        tree.tag_configure("drop", background=UI["selection"])
        self._tree = tree

        def button(text, command):
            btn = ui_button(side, text, command=command, width=128)
            btn.pack(fill="x", pady=(0, 6))
            return btn

        self._open_btn = button("Open", self._open)
        self._new_btn = button("New Folder…", self._new_folder)
        self._rename_btn = button("Rename…", self._rename)
        self._move_btn = button("Move To ▾", lambda: self._post_places(
            self._move_btn, move=True))
        self._add_btn = button("Also Add To ▾", lambda: self._post_places(
            self._add_btn, move=False))
        self._remove_btn = button("Remove", self._remove)
        ui_button(side, "Close", command=self._win.destroy, width=128).pack(
            side="bottom", fill="x")

        tree.bind("<<TreeviewSelect>>", lambda _e: self._sync_buttons())
        tree.bind("<Double-1>", self._double_click)
        tree.bind("<Return>", lambda _e: self._open() or "break")
        for key in ("<Delete>", "<BackSpace>"):
            tree.bind(key, lambda _e: self._remove() or "break")
        tree.bind("<F2>", lambda _e: self._rename() or "break")
        tree.bind("<ButtonPress-1>", self._press, add="+")
        tree.bind("<B1-Motion>", self._motion, add="+")
        tree.bind("<ButtonRelease-1>", self._release, add="+")
        for seq in ("<Button-3>", "<Button-2>"):   # Button-2: a Mac's right
            tree.bind(seq, self._context_menu)
        tree.bind("<<TreeviewOpen>>", lambda _e: self._folded(False))
        tree.bind("<<TreeviewClose>>", lambda _e: self._folded(True))
        for seq in ("<Escape>",) + accel_sequences("w"):
            try:
                self._win.bind(seq, lambda _e: self._win.destroy())
            except tk.TclError:
                pass    # modifier not supported on this platform

    def _refresh(self) -> None:
        """Rebuild the tree from the bookmarks as they now are, keeping the
        selection, what is folded and where the list is scrolled."""
        if not self.alive():
            return
        tree, app = self._tree, self._app
        chosen = self._rows.get(self._selected())
        top = tree.yview()[0] if tree.get_children() else 0.0
        tree.delete(*tree.get_children())
        self._rows = {}
        again = ""
        for folder in app.bookmark_folders():
            kw = {"image": self._icon} if self._icon else {}
            row = tree.insert("", "end", text=folder["name"],
                              open=folder["id"] not in self._closed, **kw)
            self._rows[row] = ("folder", folder["id"], None)
            if chosen == self._rows[row]:
                again = row
            inside = app.bookmarks_in(folder["id"])
            for entry in inside:
                again = self._insert_bookmark(row, folder["id"], entry,
                                              chosen) or again
            if not inside:
                empty = tree.insert(row, "end", text="Empty",
                                    tags=("empty",))
                self._rows[empty] = ("empty", folder["id"], None)
        for entry in app.bookmarks_in(app._BOOKMARK_TOP):
            again = self._insert_bookmark("", app._BOOKMARK_TOP, entry,
                                          chosen) or again
        if not tree.get_children():
            empty = tree.insert("", "end", text="No bookmarks yet",
                                tags=("empty",))
            self._rows[empty] = ("empty", None, None)
        if again:
            tree.selection_set(again)
            tree.see(again)
        else:
            tree.yview_moveto(top)
        self._sync_buttons()

    def _insert_bookmark(self, parent: str, folder: str, entry: dict,
                         chosen) -> str:
        """One bookmark's row; its id when it is the one to select again."""
        label = entry.get("label") or entry.get("key", "")
        row = self._tree.insert(parent, "end", text=label)
        self._rows[row] = ("bookmark", folder, entry.get("key"))
        return row if self._rows[row] == chosen else ""

    # -- what is selected, and what can be done with it --------------------

    def _selected(self) -> str:
        chosen = self._tree.selection()
        return chosen[0] if chosen else ""

    def _selected_row(self):
        return self._rows.get(self._selected(), (None, None, None))

    def _sync_buttons(self) -> None:
        kind, _folder, _key = self._selected_row()
        is_mark, is_folder = kind == "bookmark", kind == "folder"
        for btn, on in ((self._open_btn, is_mark),
                        (self._rename_btn, is_folder),
                        (self._move_btn, is_mark),
                        (self._add_btn, is_mark),
                        (self._remove_btn, is_mark or is_folder)):
            ui_button_enable(btn, on)
        try:
            self._remove_btn.configure(
                text="Delete Folder" if is_folder else "Remove")
        except tk.TclError:
            pass

    def _folded(self, closed: bool) -> None:
        kind, folder, _key = self._rows.get(self._tree.focus(),
                                            (None, None, None))
        if kind == "folder":
            (self._closed.add if closed else self._closed.discard)(folder)

    # -- the actions ---------------------------------------------------------

    def _open(self) -> None:
        kind, _folder, key = self._selected_row()
        if kind != "bookmark":
            return
        entry = self._app._bookmark_entry(key)
        opener = (self._app._bookmark_opener_from_entry(entry)
                  if entry is not None else None)
        if opener is None:
            return
        try:
            opener()
        except Exception as exc:
            messagebox.showerror("Open Bookmark", str(exc), parent=self._win)

    def _double_click(self, event) -> Optional[str]:
        row = self._tree.identify_row(event.y)
        if self._rows.get(row, (None,))[0] == "bookmark":
            self._tree.selection_set(row)
            self._open()
            return "break"   # not the folder-toggle a double-click also is
        return None

    def _new_folder(self) -> None:
        folder = self._app.new_bookmark_folder(self._win)
        if folder is not None:
            self._select(("folder", folder, None))

    def _rename(self) -> None:
        kind, folder, _key = self._selected_row()
        found = (self._app._bookmark_folder(folder)
                 if kind == "folder" else None)
        if found is None:
            return

        def taken(name: str) -> Optional[str]:
            other = self._app._bookmark_folder_named(name)
            if other is not None and other["id"] != folder:
                return f"There is already a folder called “{other['name']}”."
            return None

        name = window_menus.ask_name(
            self._win, "Rename Folder", "Rename the folder:",
            found["name"], check=taken)
        if name:
            self._app.rename_bookmark_folder(folder, name)

    def _remove(self) -> None:
        kind, folder, key = self._selected_row()
        app = self._app
        if kind == "folder":
            found = app._bookmark_folder(folder)
            if found is None:
                return
            if not messagebox.askyesno(
                    "Delete Folder",
                    f"Delete the folder “{found['name']}”?\n\nIts bookmarks "
                    "are kept: any that are in no other folder move to the "
                    "top level.", parent=self._win):
                return
            app.delete_bookmark_folder(folder)
            return
        if kind != "bookmark":
            return
        entry = app._bookmark_entry(key)
        if entry is None:
            return
        if app.bookmark_places(key) == [folder] and not messagebox.askyesno(
                "Remove Bookmark",
                f"Remove “{entry.get('label') or key}” from your bookmarks?"
                "\n\nIt is in no other folder.", parent=self._win):
            return
        app.discard_bookmark_place(key, folder)

    def _put(self, key: str, source: str, target: str, move: bool) -> None:
        """Move the bookmark *key* from *source* to *target*, or add it
        there as well — and keep it selected where it went."""
        if move:
            self._app.move_bookmark(key, source, target)
        else:
            self._app.add_bookmark_place(key, target)
        self._select(("bookmark", target, key))

    def _select(self, wanted) -> None:
        row = next((r for r, v in self._rows.items() if v == wanted), "")
        if row:
            self._tree.selection_set(row)
            self._tree.see(row)
            self._tree.focus(row)

    def _places_menu(self, key: str, source: str, move: bool) -> tk.Menu:
        """The places a bookmark could go: the top level ("No Folder") and
        every folder, those it is already in greyed out — then a new folder,
        made and filled in one step."""
        app = self._app
        menu = tk.Menu(self._win, tearoff=0)
        here = app.bookmark_places(key)
        for folder, name in [(app._BOOKMARK_TOP, "No Folder")] + [
                (f["id"], f["name"]) for f in app.bookmark_folders()]:
            menu.add_command(
                label=name, state="disabled" if folder in here else "normal",
                command=lambda f=folder: self._put(key, source, f, move))
        menu.add_separator()

        def into_new() -> None:
            folder = app.new_bookmark_folder(self._win)
            if folder is not None:
                self._put(key, source, folder, move)

        menu.add_command(label="New Folder…", command=into_new)
        return menu

    def _post_places(self, button, move: bool) -> None:
        kind, folder, key = self._selected_row()
        if kind != "bookmark":
            return
        menu = self._places_menu(key, folder, move)
        try:
            menu.tk_popup(button.winfo_rootx(),
                          button.winfo_rooty() + button.winfo_height())
        finally:
            menu.grab_release()

    def _context_menu(self, event) -> None:
        row = self._tree.identify_row(event.y)
        if row:
            self._tree.selection_set(row)
        kind, folder, key = self._rows.get(row, (None, None, None))
        menu = tk.Menu(self._win, tearoff=0)
        if kind == "bookmark":
            menu.add_command(label="Open", command=self._open)
            menu.add_cascade(label="Move To",
                             menu=self._places_menu(key, folder, True))
            menu.add_cascade(label="Also Add To",
                             menu=self._places_menu(key, folder, False))
            menu.add_separator()
            menu.add_command(label="Remove", command=self._remove)
        elif kind == "folder":
            menu.add_command(label="Rename…", command=self._rename)
            menu.add_command(label="Delete Folder", command=self._remove)
        menu.add_separator()
        menu.add_command(label="New Folder…", command=self._new_folder)
        try:
            menu.tk_popup(event.x_root, event.y_root)
        finally:
            menu.grab_release()

    # -- dragging a bookmark to another place --------------------------------

    def _press(self, event) -> None:
        row = self._tree.identify_row(event.y)
        kind, folder, key = self._rows.get(row, (None, None, None))
        self._drag = ({"key": key, "source": folder, "x": event.x,
                       "y": event.y, "active": False}
                      if kind == "bookmark" else None)

    def _motion(self, event) -> Optional[str]:
        drag = self._drag
        if drag is None:
            return None
        if not drag["active"]:
            if (abs(event.x - drag["x"]) < self._DRAG_SLOP
                    and abs(event.y - drag["y"]) < self._DRAG_SLOP):
                return None
            drag["active"] = True
            try:
                self._tree.configure(cursor="hand2")
            except tk.TclError:
                pass
        target = self._drop_target(event.y)
        self._mark_drop(self._folder_row(target))
        return "break"   # a drag is no rubber-band selection

    def _release(self, event) -> None:
        drag, self._drag = self._drag, None
        self._mark_drop("")
        try:
            self._tree.configure(cursor="")
        except tk.TclError:
            pass
        if drag is None or not drag["active"]:
            return
        target = self._drop_target(event.y)
        if target is None or target == drag["source"]:
            return
        self._put(drag["key"], drag["source"], target,
                  move=not self._copy_modifier(event.state))

    def _drop_target(self, y: int) -> Optional[str]:
        """The place a bookmark dropped at *y* goes: the folder under the
        pointer, or the folder of the bookmark there — or the top level, for
        a loose bookmark or the empty space below them all."""
        row = self._tree.identify_row(y)
        if not row:
            return self._app._BOOKMARK_TOP
        kind, folder, _key = self._rows.get(row, (None, None, None))
        if folder is None:
            return self._app._BOOKMARK_TOP
        return folder

    def _folder_row(self, folder: Optional[str]) -> str:
        return next((r for r, v in self._rows.items()
                     if v[0] == "folder" and v[1] == folder), "")

    def _mark_drop(self, row: str) -> None:
        """Tint the folder a dragged bookmark would land in."""
        if row == self._drop_row:
            return
        for old, tags in ((self._drop_row, ()), (row, ("drop",))):
            if old:
                try:
                    self._tree.item(old, tags=tags)
                except tk.TclError:
                    pass
        self._drop_row = row

    @staticmethod
    def _copy_modifier(state: int) -> bool:
        """Whether the drop was made holding the key that copies instead of
        moving: Ctrl, or Option on a Mac.  (Tk's Windows port raises Mod1 for
        Num Lock, so no other bit is trusted.)"""
        copy = 0x0004                       # Control
        if sys.platform == "darwin":
            copy |= 0x0010                  # Option
        return bool(int(state or 0) & copy)

    # -- the window ------------------------------------------------------------

    def alive(self) -> bool:
        try:
            return bool(self._win.winfo_exists())
        except tk.TclError:
            return False

    def surface(self) -> None:
        try:
            self._win.deiconify()
            self._win.lift()
            self._win.focus_force()
        except tk.TclError:
            pass

    def _on_destroy(self, event) -> None:
        if event.widget is not self._win:
            return
        listeners = getattr(self._app, "_bookmark_listeners", [])
        if self._refresh in listeners:
            listeners.remove(self._refresh)
        if getattr(self._app, "_bookmark_organizer", None) is self:
            self._app._bookmark_organizer = None


class _DbMatchDialog:
    """Pick a stored opinion from a database search and act on it: Open it,
    Refresh it (replace the stored copy with the latest Google Scholar
    version — e.g. to pick up newly added reporter pagination), or Delete it
    (after which the case is only ever reloaded from Google Scholar itself,
    never from the cache)."""

    def __init__(self, parent: tk.Misc, app: "CourtListenerGUI", candidates: list[dict]) -> None:
        self._app = app
        self._candidates = list(candidates)
        self._busy = False
        win = ui_toplevel(parent)
        self._win = win
        win.title("Opinions in Database")
        win.geometry("680x440")
        win.minsize(440, 280)
        ensure_modern_ttk_styles(win)
        frame = ui_frame(win)
        frame.pack(fill="both", expand=True, padx=14, pady=12)
        heading = ("1 opinion found" if len(candidates) == 1
                   else f"{len(candidates)} opinions match — choose one")
        ui_label(
            frame, heading, size=14, weight="bold", anchor="w",
        ).pack(anchor="w", fill="x")
        card = ui_frame(frame, card=True)
        card.pack(fill="both", expand=True, pady=(8, 6))
        pad = 8 if widgets.CTK_AVAILABLE else 0
        cols = ("name", "cite", "court", "year")
        tree = ttk.Treeview(
            card, columns=cols, show="headings", selectmode="browse", height=8,
            style="Modern.Treeview" if widgets.CTK_AVAILABLE else "Treeview",
        )
        for col, title, width in (
            ("name", "Case", 320), ("cite", "Citation", 150),
            ("court", "Court", 90), ("year", "Year", 60),
        ):
            tree.heading(col, text=title)
            tree.column(col, width=width, anchor="w")
        for i, h in enumerate(candidates):
            tree.insert(
                "", "end", iid=str(i),
                values=(h.get("name") or "(unknown)", h.get("cite", ""),
                        h.get("court", ""), h.get("year", "")),
            )
        tree.pack(fill="both", expand=True, padx=pad, pady=pad)
        self._tree = tree
        self._status_var = tk.StringVar(value="")
        ui_label(frame, muted=True, anchor="w",
                 textvariable=self._status_var).pack(fill="x", pady=(0, 6))
        btns = ui_frame(frame)
        btns.pack(fill="x")
        ui_button(btns, "Open", command=self._open, primary=True,
                  width=92).pack(side="right")
        ui_button(btns, "Cancel", command=win.destroy, width=88).pack(
            side="right", padx=(0, 8)
        )
        ui_button(btns, "Delete", command=self._delete, width=88).pack(
            side="left")
        ui_button(btns, "Refresh Opinion", command=self._refresh,
                  width=136).pack(side="left", padx=(8, 0))
        tree.bind("<Double-1>", lambda _e: self._open())
        if candidates:
            tree.selection_set("0")
            tree.focus_set()

    def _selected(self) -> Optional[tuple[str, dict]]:
        sel = self._tree.selection()
        if not sel or self._busy:
            return None
        return sel[0], self._candidates[int(sel[0])]

    def _post(self, fn, *args) -> None:
        try:
            self._win.after(0, fn, *args)
        except tk.TclError:
            pass  # dialog closed while the worker ran

    def _open(self) -> None:
        picked = self._selected()
        if picked is None:
            return
        _iid, h = picked
        self._win.destroy()
        self._app._open_db_record(h["scholar_id"])

    def _delete(self) -> None:
        """Remove the opinion from the database and scrub the query cache, so
        reopening the case can only come fresh from Google Scholar's site."""
        picked = self._selected()
        if picked is None:
            return
        iid, h = picked
        name = h.get("name") or h.get("cite") or "this opinion"
        if not messagebox.askyesno(
            "Delete Opinion",
            f"Remove “{name}” from the local database?\n\n"
            "It will not be served from any cache again — opening the case "
            "later will fetch it fresh from Google Scholar.",
            parent=self._win,
        ):
            return
        self._busy = True
        self._status_var.set("Deleting…")

        def run() -> None:
            ok, err = False, ""
            try:
                db = self._app._get_opinion_db()
                rec = db.get_by_scholar_id(h["scholar_id"]) if db else None
                ok = bool(db) and db.delete(h["scholar_id"])
                # Scrub the fetcher's query cache too, or the next open
                # would resurrect the deleted copy from there.
                if rec and rec.get("url") and _SCHOLAR_AVAILABLE:
                    fetcher = self._app._get_scholar()
                    if fetcher is not None:
                        n = fetcher.purge_cached_opinion(rec["url"])
                        if n:
                            print(f"[db] purged {n} cache entr"
                                  f"{'y' if n == 1 else 'ies'} for {name!r}")
            except Exception as exc:
                err = str(exc)

            def done() -> None:
                self._busy = False
                if not ok:
                    self._status_var.set(
                        f"Delete failed{': ' + err if err else '.'}")
                    return
                try:
                    self._tree.delete(iid)
                except tk.TclError:
                    pass
                self._status_var.set(f"Deleted {name}.")
                if not self._tree.get_children():
                    self._win.destroy()

            self._post(done)

        threading.Thread(target=run, daemon=True).start()

    def _refresh(self) -> None:
        """Replace the stored copy with the latest Google Scholar version of
        the same opinion (recent SCOTUS cases gain reporter pagination as
        the official cite is assigned)."""
        picked = self._selected()
        if picked is None:
            return
        iid, h = picked
        name = h.get("name") or h.get("cite") or "this opinion"
        if not _SCHOLAR_AVAILABLE:
            self._status_var.set(
                "Refreshing needs beautifulsoup4 (pip install beautifulsoup4).")
            return
        fetcher = self._app._get_scholar()
        db = self._app._get_opinion_db()
        if fetcher is None or db is None:
            return
        rec = db.get_by_scholar_id(h["scholar_id"])
        if not rec or not rec.get("url"):
            self._status_var.set("No Scholar URL stored for this opinion.")
            return
        self._busy = True
        self._status_var.set(
            f"Fetching the latest Google Scholar version of {name}…")

        def run() -> None:
            msg = ""
            new_summary: Optional[dict] = None
            try:
                result = fetcher.refetch_by_url(rec["url"])
                if not result:
                    msg = ("Google Scholar didn't return the opinion "
                           "(blocked or unavailable) — kept the stored copy.")
                else:
                    new_url, html = result
                    # Keeps the enrichments the page itself can't provide.
                    new_rec = db.update_opinion(new_url, html)
                    if new_rec is None:
                        msg = "The fetched page carries no Scholar id — kept the stored copy."
                    else:
                        changed = len(html) - len(rec.get("html") or "")
                        msg = (f"Updated {name} to the latest Google Scholar "
                               f"version ({changed:+,} characters).")
                        new_summary = {
                            "scholar_id": new_rec["scholar_id"],
                            "name": new_rec.get("name", ""),
                            "cite": (new_rec.get("cites") or [""])[0],
                            "court": new_rec.get("court", ""),
                            "year": new_rec.get("year", ""),
                        }
            except Exception as exc:
                msg = f"Refresh failed: {exc}"

            def done() -> None:
                self._busy = False
                self._status_var.set(msg)
                if new_summary is not None:
                    self._candidates[int(iid)] = new_summary
                    try:
                        self._tree.item(iid, values=(
                            new_summary["name"] or "(unknown)",
                            new_summary["cite"], new_summary["court"],
                            new_summary["year"]))
                    except tk.TclError:
                        pass

            self._post(done)

        threading.Thread(target=run, daemon=True).start()


_OP_ID_RE = re.compile(r"/opinions/(\d+)/?")


# The CourtListener metadata header can put all parallels on one centered
# comma-separated line.  Scan each field rather than recognizing only its
# first citation.
_HEADER_CITE_SCAN_RE = re.compile(
    r"(?<!\w)(\d{1,4})\s+([A-Z][A-Za-z0-9.'’ ]{0,24}?)\s+(\d{1,5})"
    r"(?=\s*(?:[,;(]|$))"
)

# A line that is *only* a reporter citation (optionally with a year), e.g.
# "512 U.S. 477 (1994)" — the running reference at the top of an opinion.
_CITE_ONLY_LINE_RE = re.compile(
    r"^\d{1,4}\s+[A-Z][A-Za-z0-9.'’ ]{0,30}?\s+\d{1,5}(?:\s*\(\d{4}\))?$"
)


def _ask_print_text(parent) -> Optional[str]:
    """Print, on an opinion's text, where LaTeX is installed to typeset it:
    make the PDF now ("pdf"), or save the LaTeX source to edit first and make
    the PDF from that ("tex").  None when the dialog is put away."""
    dlg = ui_toplevel(parent)
    dlg.title("Print Opinion")
    try:
        if parent is not None and parent.winfo_viewable():
            dlg.transient(parent)
    except tk.TclError:
        pass
    dlg.resizable(False, False)
    frame = ui_frame(dlg)
    frame.pack(fill="both", expand=True, padx=16, pady=14)
    ttk.Label(
        frame, justify="left", wraplength=400,
        text=("The opinion is typeset with LaTeX. Make the PDF now, or save "
              "the LaTeX source first, to edit it before it is made into the "
              "PDF?"),
    ).pack(fill="x", pady=(0, 12))
    buttons = ui_frame(frame)
    buttons.pack(fill="x")
    answer: list = [None]

    def pick(choice: str) -> None:
        answer[0] = choice
        dlg.destroy()

    ui_button(buttons, "Save as PDF…", command=lambda: pick("pdf"),
              primary=True, width=120).pack(side="right")
    ui_button(buttons, "Edit LaTeX First…", command=lambda: pick("tex"),
              width=150).pack(side="right", padx=(0, 8))
    ui_button(buttons, "Cancel", command=dlg.destroy, width=86).pack(
        side="left")
    dlg.bind("<Return>", lambda _e: pick("pdf"))
    dlg.bind("<Escape>", lambda _e: dlg.destroy())
    try:
        dlg.focus_set()
        dlg.grab_set()
    except tk.TclError:
        pass
    dlg.wait_window()
    return answer[0]


def _latex_edit_window(parent, tex_path: str, make_pdf) -> None:
    """A small window left up while the reader edits the LaTeX source saved
    at *tex_path*: Make PDF typesets the file as it then stands (*make_pdf*),
    and may be pressed again after further edits; Open Source opens it again
    should the editor have been closed.  Not modal — the reader works in the
    editor meanwhile — and gone with the window it was opened from."""
    dlg = ui_toplevel(parent)
    dlg.title("Edit the LaTeX, Then Make the PDF")
    try:
        if parent is not None and parent.winfo_viewable():
            dlg.transient(parent)
    except tk.TclError:
        pass
    dlg.resizable(False, False)
    frame = ui_frame(dlg)
    frame.pack(fill="both", expand=True, padx=16, pady=14)
    pdf_name = os.path.splitext(os.path.basename(tex_path))[0] + ".pdf"
    ttk.Label(
        frame, justify="left", wraplength=420,
        text=(f"The opinion's LaTeX source is saved to:\n{tex_path}\n\n"
              "Edit it and save your changes, then press Make PDF. The PDF is "
              f"written beside it, as {pdf_name}; press Make PDF again after "
              "further edits to make it afresh."),
    ).pack(fill="x", pady=(0, 12))
    buttons = ui_frame(frame)
    buttons.pack(fill="x")

    def open_source() -> None:
        try:
            CourtListenerGUI._open_file(tex_path)
        except OSError as exc:
            messagebox.showerror("Could Not Open the Source", str(exc),
                                 parent=dlg)

    ui_button(buttons, "Make PDF", command=make_pdf, primary=True,
              width=110).pack(side="right")
    ui_button(buttons, "Open Source", command=open_source, width=110).pack(
        side="right", padx=(0, 8))
    ui_button(buttons, "Close", command=dlg.destroy, width=86).pack(
        side="left")
    dlg.bind("<Escape>", lambda _e: dlg.destroy())


# Opinion-text font size (pt).  Remembered across windows *and* app restarts on
# this computer (persisted to config), so a reader's A+/A− choice carries over
# to the next case they open — this run or a future one.
_OPINION_FONT_MIN = 7
_OPINION_FONT_MAX = 24


def _clamp_opinion_font_pt(pt) -> int:
    """Coerce a stored/parsed value to an int within the allowed reader range."""
    try:
        pt = int(pt)
    except (TypeError, ValueError):
        pt = 11
    return max(_OPINION_FONT_MIN, min(_OPINION_FONT_MAX, pt))


def _save_opinion_font_pt(pt: int) -> None:
    """Persist the reader text size so the next opinion/statute window — this
    run or a future one — opens at the size last chosen on this computer."""
    data = load_config()
    if data.get("opinion_font_pt") != pt:
        data["opinion_font_pt"] = pt
        save_config(data)


_OPINION_FONT_PT = _clamp_opinion_font_pt(
    load_config().get("opinion_font_pt", 11))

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


def _reading_anchor(txt: tk.Text, lines: int = 6) -> tuple[list, float]:
    """Where the reader is in *txt*, in a form another copy of the same
    opinion can be searched for: the words opening each of the first few
    lines on screen, from the top one down, and how far down the text the
    view stands.  Words rather than an index, since another source's copy
    lays its headings, notes and page markers out its own way."""
    try:
        fraction = float(txt.yview()[0])
        start = txt.index("@0,0")
    except tk.TclError:
        return [], 0.0
    runs: list = []
    for _ in range(lines):
        try:
            text = txt.get(start, f"{start} lineend")
            start = txt.index(f"{start} lineend +1c")
            last = txt.compare(start, ">=", "end-1c")
        except tk.TclError:
            break
        words = re.findall(r"[^\W\d_]+", text)[:8]
        if len(words) >= 4:
            runs.append(words)
        if last:
            break
    return runs, fraction


def _find_reading_anchor(txt: tk.Text, runs, fraction: float = 0.0
                         ) -> Optional[str]:
    """The index in *txt* where the first of *runs* (see _reading_anchor) to
    be found begins — of several places it is found, the one nearest
    *fraction* of the way down.  Between two of its words anything but a
    letter may stand: punctuation, quotes either way up, a footnote's
    number, a star page."""
    try:
        total = max(1, int(txt.index("end-1c").split(".")[0]))
    except tk.TclError:
        return None
    for words in runs:
        pattern = r"\m" + r"\W+(?:\w*\d\w*\W+)*".join(words)
        found: list = []
        index = "1.0"
        try:
            while len(found) < 20:
                hit = txt.search(pattern, index, stopindex="end",
                                 regexp=True, nocase=True)
                if not hit:
                    break
                found.append(hit)
                index = f"{hit} +1c"
        except tk.TclError:
            continue
        if found:
            return min(found, key=lambda ix: abs(
                int(ix.split(".")[0]) / total - fraction))
    return None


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
        # (see _CaseOpenRace) and hands it over when it comes — receive_race_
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
        # Set while a citation that has no scan is being re-followed as text,
        # so the reporter hook in _follow_link doesn't look for it twice.
        self._following_as_text = False
        self._app = app
        self._item = item or {}
        self._scholar_url = url
        self._note = note
        self._primary_source_label = (
            primary_source_label.strip() or "CourtListener"
        )
        self._primary_source_url = primary_source_url.strip()
        self._primary_source_kind = primary_source_kind
        self._history_pdf_url = history_pdf_url.strip()
        self._header_cites: list[str] = []  # parallel reporter cites (PDF resolve)
        self._cl_primary = cl_parts is not None and not opinion_html
        if self._cl_primary:
            # Opened as a CourtListener-primary window (Scholar failed).
            self._blocks = cl_blocks or []
            try:
                self._scholar_text = blocks_to_text(self._blocks)
            except Exception:
                self._scholar_text = cl_text or ""
            self._parts = cl_parts or []
            self._cl_parts = cl_parts or []
            self._cl_blocks = cl_blocks or []
        else:
            blocks, parts = parsed_opinion(opinion_html)
            self._blocks = blocks
            self._scholar_text = (
                blocks_to_text(self._blocks) or strip_html(opinion_html)
            )
            # Copies: the parse is shared (see parsed_opinion), and the lead
            # opinion's label is refined in place (_refine_part_labels).
            self._parts = [_dc_replace(part) for part in parts]
            self._cl_parts = None
            self._cl_blocks = None
        # Kept for the History dropdown: reopening replays this constructor
        # with the original ingredients (no refetch).
        self._history_html = "" if self._cl_primary else opinion_html
        self._current_part: Optional[int] = None  # None = full opinion
        # Page in effect at the start of each part, for pin cites when a
        # single part is displayed (no preceding star marker on screen).
        self._part_start_pages: list[Optional[int]] = []
        page: Optional[int] = None
        for part in self._parts:
            self._part_start_pages.append(page)
            for b in part.blocks:
                for s in b.spans:
                    if s.pagenum:
                        m = re.search(r"\d+", s.text)
                        if m:
                            page = int(m.group(0))
        self._cl_text: Optional[str] = cl_text
        self._mode = "courtlistener" if self._cl_primary else "scholar"
        # The minimal floating viewer this window's PDFs go to; reused for
        # every scan.
        self._pdf_float_win: "Optional[FloatingPdfWindow]" = None
        # Footnote extents are bracketed by Tk marks (see _fn_region_mark);
        # this keeps their names unique across re-renders.
        self._fn_mark_seq = 0
        self._fn_regions: list[tuple[str, str, str, Optional[int]]] = []
        self._pdf_url: Optional[str] = None
        self._pdf_bytes: Optional[bytes] = None
        # Background-prefetched PDF (data, url) so "PDF" is instant; set by
        # _prefetch_pdf, consumed by _view_pdf.
        self._pdf_prefetch: Optional[tuple[bytes, str]] = None
        self._case_law_pdf_choices: list[CaseLawPdfChoice] = []
        # "583 U.S. 48" — the U.S. Reports cite whose scan the PDF view is
        # showing, learned while resolving the URL.  Names saved/printed files
        # even when this case reached us with only its S. Ct. cite.
        self._us_reports_cite: str = normalized_us_cite(
            str(self._item.get("_us_reports_cite") or "")
        )
        self._pdf_prefetch_started = False
        # CourtListener text view: whether a PDF was located anywhere (None =
        # still looking, True/False = found/not), gating its "PDF" button.
        self._pdf_located: Optional[bool] = None
        self._pdf_locate_started = False
        if initial_pdf is not None:
            self._pdf_prefetch = initial_pdf
            self._pdf_bytes, self._pdf_url = initial_pdf
            self._pdf_located = True
        elif self._history_pdf_url:
            # A PDF-first view already knows the exact numbered CAP file even
            # if its bytes are still arriving in the other window.
            self._pdf_url = self._history_pdf_url
            self._pdf_located = True
        self._prefetch_ok = prefetch_pdf
        if scan_pending and initial_pdf is None:
            self._pdf_locate_started = True
            self._pdf_prefetch_started = True
        # PDF text extraction and opinion-to-PDF alignment are shared.  A
        # prefetched PDF is analysed once in the background, then the same
        # result powers PDF selection/search, location-preserving switches, and
        # (for S. Ct.-only text) inferred U.S. Reports page boundaries.
        self._pdf_analysis_cache: dict[tuple, dict] = {}
        self._pdf_analysis_running: set[tuple] = set()
        self._pdf_analysis_waiters: dict[tuple, list] = {}
        self._pdf_url_keys: dict[str, tuple] = {}
        self._pdf_map_jobs: set[tuple[tuple, str]] = set()
        self._active_pdf_analysis_key: Optional[tuple] = None
        if initial_pdf is not None and initial_pdf_analysis is not None:
            initial_data, initial_url = initial_pdf
            initial_key = self._pdf_analysis_key(initial_data, initial_url)
            seeded = dict(initial_pdf_analysis)
            seeded["url"] = initial_url
            seeded["maps"] = dict(seeded.get("maps", {}))
            self._pdf_analysis_cache[initial_key] = seeded
            self._pdf_url_keys[initial_url] = initial_key
            self._active_pdf_analysis_key = initial_key
        self._active_text_location_map = None
        self._location_render_seq = 0
        self._location_block_marks: dict[int, str] = {}
        self._location_block_mark_names: list[str] = []
        self._location_map_mark_names: list[str] = []
        self._live_location_anchors: list[tuple[str, object]] = []
        self._mapped_us_page_pos: dict[int, str] = {}
        # The text's own star pages → marks on them (see _reset_page_marks).
        self._page_pos: dict[int, str] = {}
        self._mapped_us_note_pages: dict[str, int] = {}
        self._fn_region_fids: dict[str, str] = {}
        self._mapped_copy_cite = ""
        # Reporter pagination recovered from an official scan in an earlier
        # session and saved with the opinion: a stand-in location map that is
        # ready before any PDF is fetched, so a pin cite lands at once.  The
        # scan is still loaded in the background and replaces it (and the
        # stored copy) if the alignment has changed.
        self._stored_location_maps: dict[str, object] = {}
        self._stored_pagination_started = False
        self._saved_pagination_json: Optional[dict] = None
        self._pending_pdf_switch = False
        self._pending_pdf_target: Optional[tuple[int, float]] = None
        # A switch from a scan to this text that arrived before the two were
        # aligned: (pdf url, viewport, where the reader was left).
        self._pdf_viewport_request: Optional[tuple] = None
        # A standalone PDF-first case view can hand us the address matching
        # its viewport.  It is consumed after the first text render; when no
        # map was ready at the click, this remains None and preserves the
        # historical top-of-text behavior.
        self._pending_text_target = initial_text_target
        self._link_actions: dict[str, tuple[str, str]] = {}
        self._link_n = 0
        self._part_region_marks: list[str] = []
        # (volume, reporter) → first pages, so short forms ("410 U.S. at 152")
        # link back to the full citation's case.  Rebuilt on each render.
        self._short_cite_index: dict[tuple[str, str], list[int]] = {}
        # WL/LEXIS cite → RECAP spec, built over the whole opinion so a docket
        # printed once also powers links on later short-form occurrences.
        self._recap_spec_index: dict[str, str] = {}
        # Whole-opinion citation detections mapped back to styled source blocks.
        # The key makes part-only re-renders reuse the same document scan.
        self._text_link_cache_key: tuple[int, ...] = ()
        self._text_block_links: dict[int, list] = {}
        # The most recently emitted citation's action — a case ("cite", base),
        # a statute/publication ("usc"/"cfr"/"rule"/"const"/"statpdf"/
        # "frpdf"/…), etc. — so an "Id."
        # links back to whatever was last cited.  Reset per render.
        self._last_cite_action: Optional[tuple[str, str]] = None
        # A bare "Id." whose pin ("at N") sits in a following span — (link tag,
        # base cite) — so the pin can be attached when that span arrives.
        self._pending_id: Optional[tuple[str, str]] = None
        # A (cite, pin) this window was opened to jump to but could not reach
        # yet — the inferred U.S. Reports pages arrive after the first render.
        self._pending_pin_jump: Optional[tuple[str, str]] = None
        # Provisions of the Constitution linked already in this render (their
        # specs): each is linked only the first time the opinion cites it.
        self._const_linked: set[str] = set()
        self._fonts: dict[str, tkfont.Font] = {}
        self._fn_text: dict[str, str] = {}  # footnote id → body text (for hover tips)
        self._is_scotus = False  # set by _compute_bluebook_parts
        self._bb = self._compute_bluebook_parts()
        # The copy of the opinion the citation was read from: another put on
        # screen in its place is read again (see _cite_to_text_on_screen).
        self._bb_blocks = self._blocks
        # Each other copy's reading of the reporter its pages follow, kept
        # with the copy it was read from (see _native_cite_for).
        self._copy_cites: list = []
        self._citation_override_keys = citation_identity_keys(
            self._item,
            self._bb.get("cite", ""),
            self._header_cites,
            self._scholar_url,
        )
        self._base_citation_override = find_override(
            load_config().get("citation_overrides", {}),
            self._citation_override_keys,
        )
        # Whatever the text's source: CourtListener's and static.case.law's
        # labels name the lead opinion's author as they print it ("Opinion
        # (KAREN NELSON MOORE, Circuit Judge)"), or not at all.
        self._refine_part_labels(self._parts)
        # Whether Google Scholar actually carries the opinion text (it usually
        # doesn't for Federal Appendix cases — they're scans only).  Gates the
        # "Scholar"/"Text" toggle while the PDF is showing.
        self._scholar_has_text = (
            not self._cl_primary
            and len(re.sub(r"\s+", "", self._scholar_text or "")) >= 500
        )
        self._fed_appx = (not self._cl_primary) and self._is_fed_appx()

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
            self._title_citation() or (
                f"{self._primary_source_label} Opinion Text" if self._cl_primary
                else "Google Scholar Opinion Text"
            )
        )
        # The copy style the Copy menu offers, seeded from the last session.
        # Created before the menubar, which binds its radio items to this var.
        self._copy_mode_var = tk.StringVar(
            master=self._win, value=load_copy_mode())
        # Whether each copy shows a moment's preview of what it put on the
        # clipboard.  Also bound by the menubar, so it is created here too.
        self._copy_preview_var = tk.BooleanVar(
            master=self._win, value=load_copy_preview())
        # A chromeless reader has no menu bar to hang menus from — the viewer
        # it is embedded in offers the copy styles on its own Copy button.
        self._history_menubar = None if self._chromeless else (
            install_history_menubar(self._app, self._win, reader=self))
        # SCOTUS cases open the Oyez "Case details" panel by default (wired up
        # in _build_ui); widen the window by the panel's width so the opinion
        # text keeps its usual room with the panel added to the right of it.
        self.side_panel_width = round(
            DETAILS_PANEL_W * screen_text_scale(self._win))
        win_w = 860 + (self.side_panel_width if self._is_scotus else 0)
        self._win.geometry(
            fit_toplevel_geometry(
                self._win, win_w, 680, min_width=430, min_height=300
            )
        )
        self._win.minsize(430, 300)
        self._build_ui()
        if self._cl_primary:
            self._render_cl_blocks()
        else:
            self._render_scholar()
            # Warm the official PDF in the background so "PDF" is instant.
            # Suppressed when opened from the PDF brief viewer: a second PDF
            # being resolved/downloaded while that big pdfium view is live could
            # hang the app, so those cases open straight to the Scholar text and
            # leave the PDF to the on-demand "PDF" button.
            if prefetch_pdf:
                self._prefetch_pdf()
                # Federal Appendix cases are scans, not text — open straight on
                # the PDF (Scholar rarely has the opinion text for them).
                if self._fed_appx:
                    self._win.after(0, self._view_pdf)
        if self._pdf_prefetch is not None:
            self._active_pdf_analysis_key = self._request_pdf_analysis(
                *self._pdf_prefetch
            )
        # Up: a moment more for its first screen to be drawn.
        ui_first(0.5)
        # Fill in whatever the opinion text can't give us for a proper Bluebook
        # citation — chiefly the federal-district / lower-court parenthetical and
        # a missing year — from CourtListener in the background, then refresh the
        # title.  The window opens immediately on the best-effort citation.
        self._enrich_citation()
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
        if self._primary_source_kind == "case_law" and self._history_pdf_url:
            return f"pdf:{self._history_pdf_url}"
        if self._scholar_url:
            return f"scholar:{self._scholar_url}"
        cluster = self._item.get("cluster_id") or self._item.get("id")
        if cluster:
            return f"cl:{cluster}"
        return f"case:{self._history_label()}"

    def _history_label(self) -> str:
        try:
            return self._title_citation() or self._win.title()
        except Exception:
            return self._win.title()

    def _record_history(self) -> None:
        """Register this view in the app-wide History dropdown.  The reopen
        callable replays this constructor with the stored ingredients, so a
        pick from the menu is instant (no refetch)."""
        app = self._app
        if app is None or not hasattr(app, "record_case_view"):
            return
        if self._chromeless and not self._standalone_embed:
            # A second rendering of a case the viewer is already showing — not
            # a case window of its own, and not something History or "bring the
            # open text forward" should find in place of the real one.  A
            # reporter window holding only the text is the opposite: it is the
            # case's own view, so it belongs in both.
            return
        item = dict(self._item)
        if (self._cl_primary and self._primary_source_kind == "case_law"
                and self._history_pdf_url):
            parts, blocks = self._cl_parts, self._cl_blocks
            text = self._cl_text
            prefetch = self._prefetch_ok
            source_label = self._primary_source_label
            source_url = self._primary_source_url
            pdf_url = self._history_pdf_url
            initial_pdf = self._pdf_prefetch
            payload = {
                "type": "pdf",
                "url": pdf_url,
                "title": self._history_label(),
            }

            def reopen(
                parent=None, app=app, item=item, parts=parts, blocks=blocks,
                text=text,
                prefetch=prefetch, source_label=source_label,
                source_url=source_url, pdf_url=pdf_url,
                initial_pdf=initial_pdf,
            ) -> None:
                _ScholarTextWindow(
                    app.root if parent is None else parent,
                    app, "", "", item=item, cl_text=text,
                    cl_parts=parts, cl_blocks=blocks, prefetch_pdf=prefetch,
                    primary_source_label=source_label,
                    primary_source_url=source_url,
                    primary_source_kind="case_law",
                    history_pdf_url=pdf_url, initial_pdf=initial_pdf,
                )
        elif self._cl_primary:
            parts, blocks = self._cl_parts, self._cl_blocks
            text = self._cl_text
            prefetch = self._prefetch_ok
            # Which text this is stays with the entry: a case opened on
            # static.case.law's report must not come back from History
            # labelled as CourtListener's.
            label_, url_, kind_ = (
                self._primary_source_label, self._primary_source_url,
                self._primary_source_kind,
            )
            payload = {
                "type": "cl",
                "item": item,
                "prefetch_pdf": bool(prefetch),
                "source_label": label_,
                "source_url": url_,
                "source_kind": kind_,
            }

            def reopen(
                parent=None, app=app, item=item, parts=parts, blocks=blocks,
                text=text, prefetch=prefetch, label_=label_, url_=url_,
                kind_=kind_,
            ) -> None:
                _ScholarTextWindow(
                    app.root if parent is None else parent,
                    app, "", "", item=item, cl_text=text, cl_parts=parts,
                    cl_blocks=blocks, prefetch_pdf=prefetch,
                    primary_source_label=label_, primary_source_url=url_,
                    primary_source_kind=kind_,
                )
        else:
            url, html = self._scholar_url, self._history_html
            prefetch = self._prefetch_ok
            payload = {
                "type": "scholar",
                "url": url,
                "item": item,
                "cite": self._bb.get("cite", ""),
                "prefetch_pdf": bool(prefetch),
            }

            def reopen(parent=None, app=app, url=url, html=html, item=item,
                       prefetch=prefetch) -> None:
                _ScholarTextWindow(
                    app.root if parent is None else parent,
                    app, url, html, item=item, prefetch_pdf=prefetch,
                )

        key = self._history_key()
        label = self._history_label()
        # Kept so a floating PDF viewer that outlived this window can bring the
        # text back — the same replay History uses, with no refetch.
        self._history_reopen = reopen
        app.record_case_view(key, label, reopen, payload=payload)
        if hasattr(app, "register_secondary_window"):
            app.register_secondary_window(self, self._win, key, label, reopen)

    def _bookmark_descriptor(self) -> Optional[dict]:
        """This case's bookmark record, with a local copy that reopens offline:
        the opinion HTML for a Scholar case, the serialized opinion blocks for a
        CourtListener-primary one, or the official PDF for a case-law scan."""
        if self._app is None:
            return None
        item = dict(self._item)
        if (self._cl_primary and self._primary_source_kind == "case_law"
                and self._history_pdf_url):
            payload = {
                "type": "pdf",
                "url": self._history_pdf_url,
                "title": self._history_label(),
            }
        elif self._cl_primary:
            payload = {
                "type": "cl",
                "item": item,
                "cl_text": self._cl_text or self._scholar_text or "",
                "parts": parts_to_json(self._cl_parts),
                "blocks": blocks_to_json(self._cl_blocks),
                "prefetch_pdf": bool(self._prefetch_ok),
                "source_label": self._primary_source_label,
                "source_url": self._primary_source_url,
                "source_kind": self._primary_source_kind,
            }
        else:
            payload = {
                "type": "scholar",
                "url": self._scholar_url,
                "html": self._history_html,
                "item": item,
                "cite": self._bb.get("cite", ""),
                "prefetch_pdf": bool(self._prefetch_ok),
            }
        return {
            "key": self._history_key(),
            "label": self._history_label(),
            "noun": "case",
            "payload": payload,
        }

    def _toggle_bookmark(self) -> None:
        app = self._app
        if app is None or not hasattr(app, "is_bookmarked"):
            return
        desc = self._bookmark_descriptor()
        if not desc:
            return
        key, payload = desc["key"], desc["payload"]
        if app.is_bookmarked(key):
            app.remove_bookmark(key)
            if payload.get("type") == "pdf":
                bookmark_pdf_delete(payload.get("url", ""))
        else:
            if payload.get("type") == "pdf" and isinstance(
                self._pdf_prefetch, tuple
            ) and self._pdf_prefetch:
                # Save the prefetched official PDF for an offline reopen.
                bookmark_pdf_save(payload.get("url", ""), self._pdf_prefetch[0])
            app.add_bookmark(desc)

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
        initial_source = (
            self._primary_source_url or self._primary_source_label
            if self._cl_primary else self._scholar_url
        )
        self._source_var = tk.StringVar(value=initial_source)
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
        base = tkfont.Font(family=self._opinion_font_family(), size=_OPINION_FONT_PT)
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
            pages=lambda: (self._page_pos, self._mapped_us_page_pos),
            parts=self._parts_on_screen, on_width=self._fit_reading_column)
        self._justifier = Justifier(txt, base, self._justify_text,
                                    on_reflow=self._margins.redraw_soon)

        def face() -> tuple:
            return self._family, self._base_size

        self._fn_tip = FootnoteTip(txt, face)
        self._copy_preview = CopyPreview(txt, self._copy_preview_var, face)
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
            btn_frame, "Export ▾", command=self._post_export_menu, width=104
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
            btn_frame, "PDF", command=self._view_pdf, width=64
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
        self._panel_on = tk.BooleanVar(value=self._is_scotus)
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
                    win.bind(seq, lambda _e: self._export_rtf() or "break")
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
        win.bind("<KeyPress-x>", self._cycle_copy_mode)
        win.bind("<KeyPress-X>", self._cycle_copy_mode)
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
                txt.bind(seq, lambda _e: self._copy_formatted() or "break")
            except tk.TclError:
                pass  # modifier not supported on this platform

        self._status_var = tk.StringVar()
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
        if self._is_scotus and not self._chromeless:
            self._toggle_side_panel()

    def _automatic_base_citation(self) -> str:
        """The app-computed citation without a pinpoint or final period."""
        bb = self._bb
        name = bb.get("name", "")
        cite = bb.get("display_cite") or bb.get("cite", "")
        court, year = bb.get("court", ""), bb.get("year", "")
        if not cite and bb.get("docket_cite"):
            # Not reported yet: docket number and exact date (rule 10.8.1(b)).
            cite, court, year = bb["docket_cite"], bb["docket_paren"], ""
        value = f"{name}, {cite}" if name and cite else (name or cite)
        paren = "" if bb.get("omit_parenthetical") else " ".join(
            p for p in (court, year) if p
        )
        value = f"{value} ({paren})" if value and paren else value
        if bb.get("fedcas_no") and FED_CAS_CITE_RE.search(cite or ""):
            value += f" (No. {fed_cas.bluebook_number(bb['fedcas_no'])})"
        return value

    def _set_base_citation_override(self, value: str) -> None:
        """Persist a custom base citation, or restore the automatic one."""
        old_history_key = self._history_key()
        value = clean_base_citation(value)
        data = load_config()
        data["citation_overrides"] = update_overrides(
            data.get("citation_overrides", {}),
            self._citation_override_keys,
            value,
        )
        save_config(data)
        self._base_citation_override = value

        title = self._title_citation()
        if title:
            self._win.title(title)
            app = self._app
            if app is not None and hasattr(app, "retitle_case_view"):
                app.retitle_case_view(old_history_key, title)
        # A reader beside a scan does not name the viewer (the scan's
        # citation does) — but an edited citation is the reader's word on
        # what the case is called, so the viewer hears of it; and a text
        # window's own scan, in a viewer of its own, is renamed too.
        notify = getattr(self._win, "citation_edited", None)
        if callable(notify):
            notify()
        self._retitle_pdf_float()
        self._status_var.set(
            "Saved the custom citation for future use."
            if value else "Restored automatic Bluebooking for this opinion."
        )

    def _edit_base_citation(self) -> None:
        """Edit the no-pincite citation used by copy and export operations."""
        # A reader embedded in the PDF viewer is a frame, not a window; the
        # dialog hangs on the window around it.
        try:
            host = self._win.winfo_toplevel()
        except (AttributeError, tk.TclError):
            host = self._win
        if not self._citation_override_keys:
            messagebox.showwarning(
                "Edit Citation",
                "This opinion has no stable reporter or database identifier, so a "
                "citation override cannot yet be saved for future use.",
                parent=host,
            )
            return

        dlg = ui_toplevel(host)
        dlg.title("Edit Base Citation")
        dlg.transient(host)
        dlg.resizable(True, False)
        frame = ui_frame(dlg)
        frame.pack(fill="both", expand=True, padx=16, pady=14)
        ttk.Label(
            frame,
            text=("Edit the citation without a pinpoint page. Pinpoints and opinion "
                  "writer parentheticals will still be added automatically when you copy, "
                  "in Bluebook order among any parentheticals you give and before any "
                  "subsequent history."),
            wraplength=650,
            justify="left",
        ).pack(fill="x", pady=(0, 10))
        value = tk.StringVar(
            value=self._base_citation_override or self._automatic_base_citation()
        )
        entry = ttk.Entry(frame, textvariable=value, width=90)
        entry.pack(fill="x")
        entry.select_range(0, "end")
        entry.focus_set()

        buttons = ui_frame(frame)
        buttons.pack(fill="x", pady=(14, 0))

        def save() -> None:
            edited = clean_base_citation(value.get())
            if not edited:
                messagebox.showwarning(
                    "Edit Citation", "Enter a base citation, or choose Use Automatic.",
                    parent=dlg,
                )
                return
            self._set_base_citation_override(edited)
            dlg.destroy()

        ui_button(buttons, "Save", command=save, primary=True, width=86).pack(side="right")
        ui_button(buttons, "Cancel", command=dlg.destroy, width=86).pack(
            side="right", padx=(0, 8)
        )
        ui_button(
            buttons, "Use Automatic",
            command=lambda: (self._set_base_citation_override(""), dlg.destroy()),
            width=116,
        ).pack(side="left")
        dlg.bind("<Return>", lambda _e: save())
        dlg.bind("<Escape>", lambda _e: dlg.destroy())
        dlg.grab_set()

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
        global _OPINION_FONT_PT
        new = 11 if delta == 0 else max(
            _OPINION_FONT_MIN, min(_OPINION_FONT_MAX, self._base_size + delta)
        )
        if new == self._base_size:
            return
        self._base_size = new
        _OPINION_FONT_PT = new
        _save_opinion_font_pt(new)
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
            if self._is_scotus else self._NON_SCOTUS_FONT_FAMILIES
        )
        for fam in families:
            if fam.lower() in available:
                return fam
        return families[0]

    def _new_link(self, action: tuple[str, str]) -> str:
        self._link_n += 1
        tag = f"lnk{self._link_n}"
        self._link_actions[tag] = action
        self._text.tag_bind(
            tag, "<Button-1>", lambda _e, t=tag: self._follow_link(t)
        )
        if action[0] == "fnref":
            # Hovering an in-text footnote marker previews the note's text.
            fid = action[1]
            self._text.tag_bind(
                tag, "<Enter>", lambda e, i=fid: self._fn_tip.show(
                    e, self._fn_text.get(i, "")), add="+"
            )
            self._text.tag_bind(
                tag, "<Leave>", lambda _e: self._fn_tip.hide(), add="+"
            )
        return tag

    def on_copy_preview_toggled(self) -> None:
        """The Copy menu's preview checkbutton was used."""
        show = self._copy_preview_var.get()
        save_copy_preview(show)
        if not show:
            self._copy_preview.hide()

    # ------------------------------------------------------------------
    # Text/PDF location-map marks
    # ------------------------------------------------------------------

    def _clear_location_map_marks(self) -> None:
        txt = getattr(self, "_text", None)
        for name in getattr(self, "_location_map_mark_names", []) or []:
            try:
                txt.mark_unset(name)
            except (AttributeError, tk.TclError):
                pass
        self._location_map_mark_names = []
        self._live_location_anchors = []
        self._mapped_us_page_pos = {}
        self._mapped_us_note_pages = {}
        self._mapped_copy_cite = ""
        self._active_text_location_map = None

    def _reset_location_render_marks(self) -> None:
        """Discard marks belonging to the old rendering before replacing it."""
        self._justifier.text_replaced()
        self._clear_location_map_marks()
        txt = getattr(self, "_text", None)
        for name in getattr(self, "_location_block_mark_names", []) or []:
            try:
                txt.mark_unset(name)
            except (AttributeError, tk.TclError):
                pass
        self._location_render_seq += 1
        self._location_block_marks = {}
        self._location_block_mark_names = []
        self._fn_region_fids = {}

    def _new_location_mark(self, stem: str, index: str) -> Optional[str]:
        name = (
            f"__oploc_{self._location_render_seq}_{stem}_"
            f"{len(self._location_map_mark_names)}"
        )
        try:
            self._text.mark_set(name, index)
            self._text.mark_gravity(name, "left")
        except tk.TclError:
            return None
        self._location_map_mark_names.append(name)
        return name

    def _reset_page_marks(self) -> None:
        """Drop the star-page marks of the rendering being replaced."""
        txt = getattr(self, "_text", None)
        for name in getattr(self, "_page_mark_names", []) or []:
            try:
                txt.mark_unset(name)
            except (AttributeError, tk.TclError):
                pass
        self._page_mark_names: list[str] = []
        self._page_mark_seq = getattr(self, "_page_mark_seq", 0) + 1
        self._page_pos = {}

    def _new_page_mark(self, index: str) -> str:
        """A mark on a star page's first character.

        Justification threads padding spaces and hyphenation breaks through
        the text, and every one of them shifts the "line.char" of everything
        after it.  A star page recorded as a bare index was left pointing at
        whatever had moved into its place, which is how the reporter page
        numbers in the left margin came to sit beside the wrong lines.  Tk
        carries a mark along with its text instead — the same thing the
        inferred U.S. pages have always used.
        """
        name = f"__oppage_{self._page_mark_seq}_{len(self._page_mark_names)}"
        try:
            self._text.mark_set(name, index)
            self._text.mark_gravity(name, "left")
        except tk.TclError:
            return index    # the recorded position, drift and all
        self._page_mark_names.append(name)
        return name

    def _record_location_block_start(self, block) -> None:
        """Remember a parsed block's exact start for alignment addresses."""
        block_id = id(block)
        if block_id in self._location_block_marks:
            return
        name = (
            f"__oploc_{self._location_render_seq}_block_"
            f"{len(self._location_block_mark_names)}"
        )
        try:
            self._text.mark_set(name, "end-1c")
            self._text.mark_gravity(name, "left")
        except tk.TclError:
            return
        self._location_block_marks[block_id] = name
        self._location_block_mark_names.append(name)

    def _location_index_for_address(self, address) -> Optional[str]:
        """Translate an alignment address into this rendering's Tk index."""
        if address is None:
            return None
        block_id = getattr(address, "block_id", None)
        if block_id is not None:
            base = self._location_block_marks.get(block_id)
            if base is None and block_id == 0 and not self._location_block_marks:
                base = "1.0"
            if base is None:
                return None  # that block is outside the selected-part view
            offset = max(0, int(getattr(address, "block_offset", 0) or 0))
        else:
            base = "1.0"
            offset = max(0, int(getattr(address, "text_offset", 0) or 0))
        try:
            return self._text.index(f"{base}+{offset}c")
        except tk.TclError:
            return None

    def _location_map_for(self, mode: Optional[str] = None, url: str = ""):
        mode = mode or self._mode
        key = None
        if url:
            key = self._pdf_url_keys.get(url)
            if key is None:
                wanted = self._comparable_pdf_url(url)
                key = next(
                    (
                        known_key
                        for known_url, known_key in self._pdf_url_keys.items()
                        if self._comparable_pdf_url(known_url) == wanted
                    ),
                    None,
                )
            if key is None:
                return None
        else:
            key = self._active_pdf_analysis_key
        result = self._pdf_analysis_cache.get(key) if key is not None else None
        found = (result or {}).get("maps", {}).get(mode)
        if found is not None or url:
            # A named PDF is being asked about specifically; the pagination
            # saved with the opinion is not an answer about that file.
            return found
        return self._stored_location_maps.get(mode)

    @staticmethod
    def _location_address(value):
        return getattr(value, "address", value)

    def _mapped_pages_are_us(self, location_map) -> bool:
        """Whether this map supplies a second, inferred U.S. page track."""
        cite = str(getattr(location_map, "copy_cite", "") or "")
        if not cite or not getattr(location_map, "copy_ready", False):
            return False
        if not US_CITE_RE.search(cite):
            return False
        native = opinion_location.parse_reporter_cite(
            self._bb.get("cite", "")
        )
        if (native is not None and native.reporter_key == "us"
                 and bool(getattr(self, "_page_pos", None))):
            return False  # the visible native U.S. stars already do this job
        return True

    def _mapped_copy_is_us(self, location_map) -> bool:
        """Whether copied text should use this map's U.S. reporter and pins."""
        if not self._mapped_pages_are_us(location_map):
            return False
        edited = getattr(self, "_base_citation_override", "")
        if not edited:
            return True
        # A manual citation remains authoritative.  It may still use inferred
        # pins when the user explicitly chose the same U.S. Reports volume;
        # otherwise an S. Ct. pin would be attached to a U.S. citation.
        manual = opinion_location.parse_reporter_cite(edited)
        mapped = opinion_location.parse_reporter_cite(
            getattr(location_map, "copy_cite", "")
        )
        return bool(
            manual and mapped
            and manual.reporter_key == mapped.reporter_key == "us"
            and manual.volume == mapped.volume
            and manual.page == mapped.page
        )

    def _install_current_location_map(self) -> None:
        """Install movable anchors for the map matching the visible text."""
        if self._mode not in ("scholar", "courtlistener"):
            return
        self._clear_location_map_marks()
        location_map = self._location_map_for(self._mode)
        if location_map is None:
            self._margins.redraw_soon()
            self._retry_pending_pin_jump()
            return
        # Justification inserts display-only characters. Remove them while
        # translating source offsets, then let the normal reflow put them back;
        # the named marks installed below move with their text.
        self._justifier.clear()
        for anchor in getattr(location_map, "anchors", ()) or ():
            index = self._location_index_for_address(
                self._location_address(anchor)
            )
            if index is None:
                continue
            mark = self._new_location_mark("anchor", index)
            if mark is not None:
                self._live_location_anchors.append((mark, anchor))

        # The inferred reporter pages need not come from the same map as the
        # anchors above.  An alignment can be good enough to scroll between the
        # text and the scan and still too coarse to pin-cite from, and when it
        # is, pages already measured and saved with the opinion remain the
        # better answer for the page track.
        page_map = location_map
        if not self._mapped_pages_are_us(page_map):
            stored = self._stored_location_maps.get(self._mode)
            page_map = stored if stored is not None else location_map

        if self._mapped_pages_are_us(page_map):
            self._mapped_copy_cite = str(page_map.copy_cite)
            # A selected writing can begin halfway through a reporter page whose
            # actual boundary lives in a hidden preceding part.  Seed the page
            # in effect at the selected part's first visible source address.
            current_part = getattr(self, "_current_part", None)
            if current_part is not None:
                for run in getattr(page_map.source, "runs", ()) or ():
                    address = getattr(run, "address", None)
                    if (
                        address is None
                        or address.part_index != current_part
                        or address.footnote
                        or address.block_id not in self._location_block_marks
                    ):
                        continue
                    page = page_map.reporter_page(address)
                    index = self._location_index_for_address(address)
                    if page is not None and index is not None:
                        mark = self._new_location_mark(
                            f"uspage_{page}_part", index
                        )
                        if mark is not None:
                            self._mapped_us_page_pos.setdefault(int(page), mark)
                    break
            for boundary in getattr(page_map, "boundaries", ()) or ():
                page = getattr(boundary, "reporter_page", None)
                if page is None:
                    page = getattr(boundary, "page", None)
                try:
                    page = int(page)
                except (TypeError, ValueError):
                    continue
                index = self._location_index_for_address(
                    self._location_address(boundary)
                )
                if index is None:
                    continue
                mark = self._new_location_mark(f"uspage_{page}", index)
                if mark is not None:
                    self._mapped_us_page_pos.setdefault(page, mark)

            # A selected footnote is cited on the page where its in-text
            # reference appears, not the page where the note is rendered.
            for fid in set(self._fn_region_fids.values()):
                pos = self._fn_marker_pos("fnref", fid)
                page = self._mapped_page_at_index(pos) if pos else None
                if page is not None:
                    self._mapped_us_note_pages[fid] = page

        # Copy reads its reporter and pin cites from the map that supplied the
        # pages on screen, so a quotation is cited in the pagination the reader
        # can see beside it.
        self._active_text_location_map = page_map
        self._justifier.schedule()
        self._margins.redraw_soon()
        # A pin cite followed into this window may have been waiting for these
        # inferred reporter pages to exist.
        self._retry_pending_pin_jump()
        # …and so may a switch from a scan to this text, which cannot know
        # where in the opinion the pages were until the two are aligned.
        self._retry_pdf_viewport_request()

    def _mapped_page_at_index(self, index: str) -> Optional[int]:
        txt = self._text
        before: list[tuple[int, str]] = []
        after: list[tuple[int, str]] = []
        for page, mark in self._mapped_us_page_pos.items():
            try:
                bucket = before if txt.compare(mark, "<=", index) else after
                bucket.append((page, mark))
            except tk.TclError:
                continue
        if before:
            # The last boundary preceding the text controls its page.
            return max(before, key=lambda item: (
                self._tk_index_key(txt.index(item[1])),
                item[0],
            ))[0]
        if after:
            # Text before the first mapped boundary belongs to the first page.
            return min(after, key=lambda item: (
                self._tk_index_key(txt.index(item[1])),
                item[0],
            ))[0]
        return None

    @staticmethod
    def _short_page_range(first: int, last: int) -> str:
        if last <= first:
            return str(first)
        sa, sb = str(first), str(last)
        if len(sa) == len(sb) and len(sa) > 2 and sa[:-2] == sb[:-2]:
            sb = sb[-2:]
        return f"{sa}-{sb}"

    def _mapped_pin_for_range(self, start: str, end: str) -> Optional[str]:
        first = self._mapped_page_at_index(start)
        if first is None:
            m = CITE_PARSE_RE.match(self._mapped_copy_cite)
            first = int(m.group(3)) if m else None
        if first is None:
            return None
        last = first
        txt = self._text
        ordered: list[tuple[str, int]] = []
        for page, mark in self._mapped_us_page_pos.items():
            try:
                pos = txt.index(mark)
                if txt.compare(pos, ">", start) and txt.compare(pos, "<", end):
                    ordered.append((pos, page))
            except tk.TclError:
                continue
        for _pos, page in sorted(ordered, key=lambda item: self._tk_index_key(
                item[0])):
            last = page
        return self._short_page_range(first, last)

    @staticmethod
    def _tk_index_key(index: str) -> tuple[int, int]:
        try:
            line, char = str(index).split(".", 1)
            return int(line), int(char)
        except (TypeError, ValueError):
            return (0, 0)

    def _restore_pending_text_location(self) -> None:
        address = self._pending_text_target
        self._pending_text_target = None
        if address is None:
            return
        index = self._location_index_for_address(address)
        if index is None:
            return
        # Keep this one-shot mark outside ``_location_map_mark_names``.  A
        # second cached PDF analysis can legitimately reinstall the map before
        # this idle callback runs; clearing ordinary anchors must not erase the
        # reader's return destination.
        mark = (
            f"__oploc_{self._location_render_seq}_return_"
            f"{id(address)}"
        )
        try:
            self._text.mark_set(mark, index)
            self._text.mark_gravity(mark, "left")
        except tk.TclError:
            return

        def restore(attempt: int = 0) -> None:
            try:
                self._text.see(mark)
                self._text.yview(mark)
                self._margins.text_scrolled()
            except tk.TclError:
                if attempt < 1:
                    self._win.after(100, lambda: restore(attempt + 1))
                    return
            try:
                self._text.mark_unset(mark)
            except tk.TclError:
                pass

        self._win.after_idle(restore)

    def _insert_span(self, span, block_tags: tuple, neutral: bool = False,
                     link_tag: Optional[str] = None,
                     detect_plain: bool = True) -> None:
        txt = self._text
        tags = list(block_tags)
        if span.pagenum:
            m = re.search(r"\d+", span.text)
            if m:
                self._cur_page = int(m.group(0))
                # where each star page begins, for pin-cited link arrivals
                # and the reporter page numbers in the left margin
                if self._cur_page not in self._page_pos:
                    self._page_pos[self._cur_page] = self._new_page_mark(
                        txt.index("end-1c"))
            tags.append("pagenum")
            txt.insert("end", span.text, tuple(tags))
            return
        if span.fnref and span.fnref not in self._fnref_pages:
            # Page in effect where the footnote is referenced — that's the
            # page a Bluebook "n.N" pin cite uses.
            self._fnref_pages[span.fnref] = self._cur_page
        tags.append(self._font_tag(
            span.italic, span.bold, span.small, span.sup,
            family="Georgia" if neutral else None,
        ))
        if span.underline:
            tags.append("underline")
        if span.fnref:
            # In-text footnote marker: click jumps to the footnote body
            self._fn_ref_pos.setdefault(span.fnref, txt.index("end-1c"))
            tags += ["citelink", self._new_link(("fnref", span.fnref))]
            txt.insert("end", span.text, tuple(tags))
            return
        if span.fndef:
            # Footnote-body marker: click jumps back to the reference
            self._fn_def_pos[span.fndef] = txt.index("end-1c")
            tags += ["citelink", self._new_link(("fndef", span.fndef))]
            txt.insert("end", span.text, tuple(tags))
            return
        if span.link:
            # A Google Scholar case hyperlink.  Its click action is computed
            # from the *whole* reference (see _scholar_link_action); when the
            # link is split across several styled spans (italic case name, roman
            # reporter cite, …), _insert_block hands every span the one shared
            # *link_tag* so clicking the case name, the reporter, the year — any
            # part — does the same thing and the same CourtListener / case.law
            # fallback applies if Google Scholar fails.
            if link_tag is None:
                link_tag = self._new_link(
                    self._scholar_link_action(span.text, span.link)
                )
            tags += ["citelink", link_tag]
            txt.insert("end", span.text, tuple(tags))
            return
        # Plain text: make recognizable citations clickable.  A block covered
        # by the whole-opinion scan has already reconciled every overlap and
        # deliberately unlinked authority, so do not run the legacy per-span
        # detector over its leftover pieces.
        if detect_plain:
            self._insert_plain_with_links(span.text, tuple(tags))
        else:
            txt.insert("end", span.text, tuple(tags))

    def _scholar_link_action(self, full_text: str, href: str) -> tuple[str, str]:
        """The click action for a Google Scholar case hyperlink whose text is
        *full_text* (the whole reference — case name through reporter cite).

        Reading the cite and case name from the full text (not a styled
        fragment) means a link split across spans still resolves, and lets a
        Federal Appendix or English Reports cite be rerouted to its own better
        source.  Records this as the last cited case so a following "Id."
        resolves to it.  A short form ("Quinn, 8 F.4th at 565") is resolved back
        to the full cite via the document index; old nominative SCOTUS cites
        ("3 Dall. 386") are captured too, so a link Google can't open still
        falls back to CourtListener / case.law instead of dead-ending."""
        ref, pin = link_cite(full_text, self._short_cite_index)
        if ref:
            self._last_cite_action = ("cite", ref)
        # Federal Appendix cite Scholar hyperlinked (often to the wrong
        # scholar_case page) — open the official static.case.law PDF instead.
        if ref and FED_APPX_RE.search(ref):
            self._last_cite_action = ("cite", ref)
            return ("cite", ref + (f"@{pin}" if pin else ""))
        # An English Reports cite we hold → our CommonLII scan (Scholar's copy
        # of these old English cases is usually missing or a poor scan) —
        # the reprint's own cite or the nominate report's ("9 Exch. 341"),
        # opened at the pin page it gives.  Only on a real index match, so
        # an unknown E.R. cite keeps Scholar's link, and a U.S. cite that
        # merely looks nominate is never claimed.
        for _s, _e, er_spec in eng_rep.iter_cites(
                re.sub(r"<[^>]+>", "", full_text)):
            if eng_rep.resolve(er_spec):
                self._last_cite_action = ("engrep", er_spec)
                return ("engrep", er_spec)
        # A CourtListener opinion link whose reporter cite we recognize: prefer
        # our own citation handling (Google Scholar first, then CourtListener /
        # case.law) over CourtListener's bare /opinion/N/ link, so where CL's
        # link and ours would conflict, ours wins.  This routes the click the
        # same way a citation we detected in plain text would go.  A cite we
        # can't parse keeps CourtListener's link, so nothing stops working.
        if ref and "courtlistener.com/opinion/" in href:
            return ("cite", f"{ref}@{pin}" if pin else ref)
        # Open the Scholar opinion, carrying the pincite (so it jumps to the
        # right page), the reporter cite, and the case name so a failed/blocked
        # fetch still locates the case on CourtListener (by cite, or by name
        # when no cite parses) / case.law.
        value = href
        if pin:
            value += f"\tpin={pin}"
        if ref:
            value += f"\tcite={ref}"
        link_name = caption_in_link(full_text)
        if link_name:
            value += f"\tname={link_name}"
        return ("url", value)

    def _const_link_action(self, spec: str, matched_text: str):
        """Action for a reference to the Constitution, or None to leave it as
        plain text.  Only a citation is linked ("U.S. Const. amend. I", or one
        pinning a section, "Article I, Section 8") — never a mention in prose,
        "the First Amendment", "Article III standing" (see
        constitution.is_citation) — and each provision only the first time
        the opinion cites it."""
        if not constitution.is_citation(matched_text) or spec in self._const_linked:
            return None
        self._const_linked.add(spec)
        return ("const", spec)

    def _insert_plain_with_links(self, text: str, tags: tuple) -> None:
        """Insert text, turning case citations, U.S. Code citations, and
        C.F.R. citations into clickable links (Scholar lookup / OLRC and
        eCFR statute viewers)."""
        txt = self._text
        # A bare "Id." in the previous span may have its pin ("at N") here —
        # Scholar italicizes "Id." into its own span, splitting it from the
        # page.  Link "Id. … at N" (the already-rendered "Id." retroactively,
        # plus the pin here) only when N is a page of that reporter, not a
        # record page (see id_pin_in_range); otherwise leave it as plain text.
        pend = self._pending_id
        self._pending_id = None
        if pend:
            id_start, id_end, ref = pend
            mp = re.match(r"\s*,?\s*at\s+(\d{1,5})\b", text)
            if mp and id_pin_in_range(ref, mp.group(1)):
                # A footnote pinpoint on that page ("at 160 n.4") belongs to
                # the same link and decides where it lands.
                notes, note_end = _note_pin_after_page(text, mp.end())
                pin_end = note_end if notes else mp.end()
                link_tag = self._new_link(
                    ("cite", f"{ref}@{_join_note_pin(mp.group(1), notes)}"))
                txt.tag_add("citelink", id_start, id_end)
                txt.tag_add(link_tag, id_start, id_end)
                txt.insert("end", text[:pin_end], tags + ("citelink", link_tag))
                text = text[pin_end:]
                if not text:
                    return
        matches: list[tuple[int, int, str, re.Match]] = []
        for start, end, action in recap_citation_ranges(
                text, self._recap_spec_index):
            matches.append((start, end, "recap", action[1]))
        for m in _TEXT_CITE_RE.finditer(text):
            matches.append((m.start(), m.end(), "cite", m))
        # Early-SCOTUS nominative cites, with or without the interpolated
        # parallel U.S. volume ("4 Wheat. [17 U. S.] 438", "9 Wall. (76
        # U. S.) 136", "76 U.S. (9 Wall.) 136", bare "1 Cranch 137") —
        # pre-normalized to the two-part cite the resolvers know
        # ("4 Wheat. 438"), whose modern U.S. volume the lookup paths
        # already try via citation_search_variants.
        for pat in (_NOMINATIVE_PARALLEL_RE, _US_NOMINATIVE_PARALLEL_RE,
                    _NOMINATIVE_TEXT_CITE_RE):
            for m in pat.finditer(text):
                if any(m.start() < e and s < m.end()
                       for s, e, _k, _v in matches):
                    continue
                matches.append((m.start(), m.end(), "cite",
                                _case_match_text(m)))
        # Early lower-federal reporters ("1 Sumner, 73" -> "1 Sumn. 73",
        # "35 Fed. Rep. 665" -> "35 F. 665"), the forms CourtListener knows.
        for m in _EARLY_FED_CITE_RE.finditer(text):
            if any(m.start() < e and s < m.end()
                   for s, e, _k, _v in matches):
                continue
            matches.append((m.start(), m.end(), "cite",
                            _early_fed_cite_text(m)))
        for m in us_code.USC_CITE_RE.finditer(text):
            matches.append((m.start(), m.end(), "usc", m))
        for m in ecfr.CFR_CITE_RE.finditer(text):
            matches.append((m.start(), m.end(), "cfr", m))
        for m in fed_rules.RULE_CITE_RE.finditer(text):
            matches.append((m.start(), m.end(), "rule", m))
        for m in constitution.CONST_CITE_RE.finditer(text):
            matches.append((m.start(), m.end(), "const", m))
        # Short-form citations ("Roe, 410 U.S. at 152"): resolve to the case's
        # full citation (indexed from the opinion) so the link opens it and
        # jumps to the pin page.
        for m in _SHORT_CITE_RE.finditer(text):
            pages = self._short_cite_index.get(
                (m.group(1), _canonical_reporter_key(m.group(2))))
            if not pages:
                continue
            pin = int(m.group(3))
            below = [p for p in pages if p <= pin]
            first = max(below) if below else pages[0]
            rep = re.sub(r"\s+", " ", m.group(2)).strip().replace("U. S.", "U.S.")
            cite = f"{m.group(1)} {rep} {first}"
            notes, _note_end = _note_pin_after_page(text, m.end())
            if pin != first or notes:
                cite += "@" + _join_note_pin(str(pin), notes)
            matches.append((m.start(), m.end(), "shortcite", cite))
        # "Id. at 152" — refers to the previous citation; resolved in document
        # order in the processing loop below.
        for m in _ID_CITE_RE.finditer(text):
            matches.append((m.start(), m.end(), "idcite", m))
        for c in state_statutes.iter_cites(text):
            matches.append((c.start, c.end, "statestat", c))
        for m in statutes_at_large.STAT_CITE_RE.finditer(text):
            if statutes_at_large.url_for(m):  # only link volumes GovInfo has
                matches.append((m.start(), m.end(), "stat", m))
        for m in federal_register.FR_CITE_RE.finditer(text):
            if federal_register.url_for(m):
                matches.append((m.start(), m.end(), "fr", m))
        for s, e, spec in eng_rep.iter_cites(text):
            matches.append((s, e, "engrep", spec))
        # Federal Cases cited by case number ("Cole v. The Atlantic, Case
        # No. 2,976"; chained "The Chusan, Id. 2,717") — resolved at click
        # time via the CourtListener API from the printed name and number.
        # The span outranks the bare "Id." match at the same start.
        for s, e, spec in fed_cas.iter_cites(text):
            matches.append((s, e, "fedcas", spec))
        # Legislative history — the Record, a report, the Globe … — and the
        # SEC's Decisions and Reports ahead of the case cites, which would
        # read "116 Cong. Rec. 36481" and "8 S.E.C. 893" as a reporter's (a
        # tie goes to the match listed first).
        matches = ([(s, e, "leghist", spec) for s, e, spec
                    in legislative_history.iter_cites(text)]
                   + [(s, e, "sec", spec) for s, e, spec
                      in sec_decisions.iter_cites(text)] + matches)
        matches.sort(key=lambda t: (t[0], -t[1]))
        pos = 0
        for start, end, kind, m in matches:
            if start < pos:
                continue  # overlapping match — first/longest wins
            if start > pos:
                txt.insert("end", text[pos:start], tags)
            cite_base = ""  # set for case cites, to track the last citation
            if kind == "cite":
                # m is a regex match, or a pre-normalized string for the
                # nominative-SCOTUS pass above.
                if isinstance(m, str):
                    cite = m
                else:
                    cite = re.sub(r"\s+", " ", m.group(0)).replace("U. S.", "U.S.")
                    cite = cite.replace("’", "'")  # straight apostrophe for the search query
                cite_base = cite  # base for a following "Id. at N"
                # A pincite right after ("365 U.S. 167, 171") rides along
                # so the opened case can jump to that page — and a footnote
                # pinpoint on it ("167, 171 n.4") rides along with it, so the
                # link opens the note.  A number that opens a parallel cite
                # ("556, 510 A.2d 562") is excluded by the capital letter that
                # follows it.
                pin, _pin_end = _pin_after(text, end)
                if pin:
                    cite += "@" + pin
                action = ("cite", cite)
            elif kind == "recap":
                action = ("recap", m)  # m is the pre-built JSON spec
            elif kind == "usc":
                action = ("usc", us_code.cite_spec(m))
            elif kind == "rule":
                action = ("rule", fed_rules.cite_spec(m))
            elif kind == "const":
                action = self._const_link_action(
                    constitution.cite_spec(m), m.group(0))
            elif kind == "shortcite":
                action = ("cite", m)  # m is the pre-built "vol rep page@pin"
                cite_base = m.split("@")[0]
            elif kind == "idcite":
                # "Id., at N" → the case last cited, pinned to N — but only when
                # N is plausibly a page of that reporter (within ID_PIN_WINDOW
                # of its start), so an "Id., at 45" into the trial record isn't
                # linked to the wrong page.  A bare "Id." with no page is never
                # linked here; when its "at N" sits in the next span (Scholar
                # splits them), it's resolved by the _pending_id path above.
                la = self._last_cite_action
                pin = m.group(1)
                id_notes, _note_end = _note_pin_after_page(text, m.end())
                if pin is None or not la:
                    action = None
                elif la[0] == "cite":
                    action = (
                        ("cite", f"{la[1]}@{_join_note_pin(pin, id_notes)}")
                        if id_pin_in_range(la[1], pin) else None
                    )
                elif la[0] == "leghist":
                    # Another page of the Record volume, report or Globe
                    # session last cited.
                    action = ("leghist",
                              legislative_history.with_page(la[1], pin))
                elif la[0] == "sec":
                    # Another page of the SEC decision last cited, if it
                    # can run to it.
                    action = (("sec", sec_decisions.with_page(la[1], pin))
                              if sec_decisions.pin_in_range(la[1], pin)
                              else None)
                else:
                    action = la  # statute/regulation/rule → reopen (no pin page)
            elif kind == "leghist":
                action = ("leghist", m)  # m is legislative_history's spec
            elif kind == "sec":
                action = ("sec", m)  # m is sec_decisions' spec
            elif kind == "statestat":
                # In-app for priority states (once a parser exists), else a
                # browser link-out.  `m` here is a state_statutes.Cite record.
                action = state_statutes.action_for(m)
            elif kind == "stat":
                # Statutes at Large → free GovInfo scan, shown in the in-app
                # PDF viewer (with a Download option).
                action = ("statpdf", statutes_at_large.url_for(m))
            elif kind == "fr":
                action = ("frpdf", federal_register.url_for(m))
            elif kind == "engrep":
                # English Reports cite ("156 Eng. Rep. 145", "9 Exch. 341") →
                # the CommonLII scan; m is eng_rep's spec, pin page and all.
                action = ("engrep", m)
            elif kind == "fedcas":
                # Federal Cases case number → CourtListener lookup at click
                # time; m is the pre-built JSON spec ({"no", "name"}).
                action = ("fedcas", m)
            else:
                action = ("cfr", ecfr.cite_spec(m))
            if action is None:
                id_start = txt.index("end-1c")
                txt.insert("end", text[start:end], tags)  # plain text
                if kind == "const" and constitution.is_citation(m.group(0)):
                    # Cited, though linked above already: still the
                    # authority a following "Id." means, not a case before it.
                    self._last_cite_action = ("const", constitution.cite_spec(m))
                la = self._last_cite_action
                if (kind == "idcite" and m.group(1) is None
                        and la and la[0] == "cite"):
                    # A bare "Id." pointing at a case: render it plain for now
                    # and remember where, so it's linked from here only if its
                    # "at N" (in the next span) is in range (see _pending_id).
                    self._pending_id = (id_start, txt.index("end-1c"), la[1])
                else:
                    self._pending_id = None
            else:
                link_tag = self._new_link(action)
                txt.insert("end", text[start:end], tags + ("citelink", link_tag))
                self._pending_id = None
                # Remember this citation so a following "Id." points to it.
                if kind in ("cite", "shortcite"):
                    self._last_cite_action = ("cite", cite_base)
                elif kind != "idcite":
                    self._last_cite_action = action
            pos = end
        if pos < len(text):
            tail = text[pos:]
            txt.insert("end", tail, tags)
            # Real text after a pin-less "Id." means its pin isn't coming.
            if re.search(r"[A-Za-z0-9]", tail):
                self._pending_id = None

    def _insert_text_with_document_links(self, text: str, tags: tuple) -> None:
        """Insert an unstyled opinion through the whole-document detector.

        Parsed text opinions use :func:`text_opinion_link_ranges` so their
        formatting survives.  CourtListener's rare plain-text fallback is
        already one contiguous string, so apply those ranges directly.  If
        the shared detector ever fails, retain the older local implementation
        rather than preventing the opinion from rendering.
        """
        try:
            ranges = detect_brief_links(text)
        except Exception:
            self._insert_plain_with_links(text, tags)
            return
        if self._is_state_case():
            ranges = federal_constitution_only(ranges, text)
        pos = 0
        for start, end, action in ranges:
            if start < pos:
                continue
            if start > pos:
                self._text.insert("end", text[pos:start], tags)
            link_tag = self._new_link(action)
            self._text.insert(
                "end", text[start:end], tags + ("citelink", link_tag)
            )
            pos = end
        if pos < len(text):
            self._text.insert("end", text[pos:], tags)

    def _render_footnotes(self, footnotes: list, part_tag: Optional[str]) -> None:
        """Insert a part's footnote blocks, recording each note's rendered
        region and number so copied selections can be pin-cited (page n.N)."""
        # [start_mark, note_number, native_page, footnote_id].  The public
        # region tuple stays four-wide for export code; the id is kept in the
        # side table because separate writings routinely restart at note 1.
        open_region: Optional[list] = None

        def close_region() -> None:
            nonlocal open_region
            if open_region is not None:
                start_mark, number, page, fid = open_region
                self._fn_regions.append(
                    (start_mark, self._fn_region_mark("end", "end-1c"),
                     number, page)
                )
                if fid:
                    self._fn_region_fids[start_mark] = fid
                open_region = None

        last_fid: Optional[str] = None
        for block in footnotes:
            first = block.spans[0] if block.spans else None
            num = ""
            page: Optional[int] = None
            if first is not None and first.fndef:
                num = first.text.strip().strip("[]")
                page = self._fnref_pages.get(first.fndef)
            else:
                body_text = "".join(
                    s.text for s in block.spans if not s.pagenum
                ).lstrip()
                m = FN_BODY_MARK_RE.match(body_text)
                if m:
                    num = (m.group(1) or m.group(2) or "").strip()
            # Record the note's text, keyed by its anchor id, for hover tips.
            body = re.sub(
                r"\s+", " ",
                "".join(s.text for s in block.spans if not s.pagenum),
            ).strip()
            if first is not None and first.fndef:
                last_fid = first.fndef
                self._fn_text[last_fid] = body
            elif last_fid is not None and body:
                self._fn_text[last_fid] += " " + body
            if num:
                close_region()
                open_region = [self._fn_region_mark("start", "end-1c"),
                               num, page,
                               first.fndef if first is not None else ""]
            self._insert_block(block, part_tag)
        close_region()

    def _insert_block(self, block, part_tag: Optional[str]) -> None:
        self._record_location_block_start(block)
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
        neutral = self._is_scotus and block.kind in ("center", "heading") and bool(
            _CITE_ONLY_LINE_RE.match(
                re.sub(r"\s+", " ",
                       "".join(s.text for s in block.spans if not s.pagenum)).strip()
            )
        )
        # Parts-aware text views use the same whole-document detector as PDFs,
        # mapped back to this block.  Besides overriding Scholar links where
        # our destination is better, this preserves cross-paragraph short/Id.
        # context and gives every pin page its own link.
        if id(block) in getattr(self, "_links_waiting", ()):
            # Its citations are being read (see _prepare_text_link_ranges):
            # unlinked for now, footnote marks apart, and linked in place.
            for span in block.spans:
                if span.link and not (span.pagenum or span.fnref
                                      or span.fndef):
                    span = _dc_replace(span, link="")
                self._insert_span(span, block_tags, neutral=neutral,
                                  detect_plain=False)
            self._text.insert("end", "\n\n", block_tags)
            return
        scanned = id(block) in self._text_block_links
        link_ranges = self._text_block_links.get(id(block), [])
        if not scanned:
            # Legacy fallback for an ad-hoc block that was not part of the
            # prepared document scan.
            link_ranges = special_citation_ranges(
                block.spans, self._recap_spec_index)
        if link_ranges:
            self._insert_spans_with_links(
                block, block_tags, neutral, link_ranges,
                detect_plain=not scanned,
            )
        else:
            self._insert_spans_grouped(
                block.spans, block_tags, neutral,
                detect_plain=not scanned,
            )
        self._text.insert("end", "\n\n", block_tags)

    def _insert_spans_grouped(self, spans, block_tags: tuple,
                              neutral: bool,
                              detect_plain: bool = True) -> None:
        """Render a block's spans, giving every span of one Google Scholar case
        hyperlink — which Scholar often splits across italic/roman runs ("<i>
        Calder</i> v. <i>Bull,</i> 3 Dall. 386") — a single shared click action
        computed from the whole link text, so clicking the case name, the
        reporter, or anywhere in the link follows it and falls back identically.
        A star page inside the link does not break it (see scholar_anchors).
        Non-link spans render one at a time as before."""
        anchors = scholar_anchors(spans)
        anchor_tag: dict = {}
        pos = 0
        for span in spans:
            start, pos = pos, pos + len(span.text or "")
            ai = None
            if span.link and not (span.pagenum or span.fnref or span.fndef):
                if not span.text:
                    continue
                ai = next((k for k, (a0, a1, _h, _t) in enumerate(anchors)
                           if a0 <= start < a1), None)
            if ai is None:
                self._insert_span(span, block_tags, neutral=neutral,
                                  detect_plain=detect_plain)
                continue
            if ai not in anchor_tag:
                _a0, _a1, href, full_text = anchors[ai]
                anchor_tag[ai] = self._new_link(
                    self._scholar_link_action(full_text, href))
            self._insert_span(span, block_tags, neutral=neutral,
                              link_tag=anchor_tag[ai],
                              detect_plain=detect_plain)

    def _insert_spans_with_links(self, block, block_tags: tuple,
                                 neutral: bool, ranges: list,
                                 detect_plain: bool = True) -> None:
        """Render a block whose text contains citation runs we link ourselves
        (English Reports → CommonLII scan, Federal Appendix → case.law PDF): text
        inside a run gets one shared link (Scholar links dropped); everything
        outside renders as it normally would.

        What is left over of a Google Scholar link one of our runs overlaps —
        its parenthetical, "(concurring opinion)", or a comma between parallel
        cites — goes with that run, since it is the same reference: clicking
        it opens the case at the run's page, not at its first.  A Scholar link
        no run touches is one link however many styled pieces it is set in,
        its action read off its whole text."""
        range_tag: list = [None] * len(ranges)  # one link tag per run
        anchors = scholar_anchors(block.spans)
        anchor_tag: dict = {}                    # anchor → its one link

        def run_tag(ri: int) -> str:
            if range_tag[ri] is None:
                range_tag[ri] = self._new_link(ranges[ri][2])
            return range_tag[ri]

        def leftover_tag(at: int) -> "tuple[Optional[str], bool]":
            """The link a piece of a Scholar link outside our runs takes, and
            whether it is one of the runs'."""
            ai = next((k for k, (a0, a1, _h, _t) in enumerate(anchors)
                       if a0 <= at < a1), None)
            if ai is None:
                return None, False
            a0, a1, href, full_text = anchors[ai]
            inside = [k for k, (rs, re_, _a) in enumerate(ranges)
                      if rs < a1 and a0 < re_]
            if inside:
                before = [k for k in inside if ranges[k][0] <= at]
                ri = (max(before, key=lambda k: ranges[k][0]) if before
                      else min(inside, key=lambda k: ranges[k][0]))
                return run_tag(ri), True
            if ai not in anchor_tag:
                anchor_tag[ai] = self._new_link(
                    self._scholar_link_action(full_text, href))
            return anchor_tag[ai], False

        pos = 0
        for span in block.spans:
            s_start = pos
            s_end = pos + len(span.text)
            pos = s_end
            # Page/footnote markers never overlap a citation run — render whole.
            if span.pagenum or span.fnref or span.fndef or not span.text:
                self._insert_span(
                    span, block_tags, neutral=neutral,
                    detect_plain=detect_plain,
                )
                continue
            cur = s_start
            while cur < s_end:
                ri = next((i for i, (rs, re_, _a) in enumerate(ranges)
                           if rs <= cur < re_), None)
                if ri is None:
                    nxt = min([s_end] + [rs for rs, _e, _a in ranges
                                         if rs > cur])
                    seg = span.text[cur - s_start: nxt - s_start]
                    if seg:
                        tag, of_run = (leftover_tag(cur) if span.link
                                       else (None, False))
                        if of_run:
                            self._insert_linked_segment(seg, span, block_tags,
                                                        neutral, tag)
                        else:
                            self._insert_span(_dc_replace(span, text=seg),
                                              block_tags, neutral=neutral,
                                              link_tag=tag,
                                              detect_plain=detect_plain)
                    cur = nxt
                else:
                    rs, re_, action = ranges[ri]
                    seg_end = min(s_end, re_)
                    seg = span.text[cur - s_start: seg_end - s_start]
                    if seg:
                        self._insert_linked_segment(seg, span, block_tags,
                                                    neutral, run_tag(ri))
                    cur = seg_end

    def _insert_linked_segment(self, text: str, span, block_tags: tuple,
                               neutral: bool, link_tag: str) -> None:
        """Insert one piece of a citation run with the shared link, preserving
        the span's own formatting."""
        tags = list(block_tags)
        tags.append(self._font_tag(
            span.italic, span.bold, span.small, span.sup,
            family="Georgia" if neutral else None,
        ))
        if span.underline:
            tags.append("underline")
        tags += ["citelink", link_tag]
        self._text.insert("end", text, tuple(tags))
        # Preserve a clean antecedent for the legacy fallback.  Pin-specific
        # links must not produce a later "base@23@24" chain.
        action = self._link_actions.get(link_tag)
        if action and action[0] == "cite":
            self._last_cite_action = ("cite", action[1].split("@", 1)[0])
        elif action:
            self._last_cite_action = action

    def _prepare_text_link_ranges(self, parts) -> None:
        """Cache one whole-document citation scan for repeated part renders."""
        block_ids = tuple(
            id(block)
            for part in parts or []
            for group in (
                getattr(part, "blocks", None) or [],
                getattr(part, "footnotes", None) or [],
            )
            for block in group
        )
        if block_ids == self._text_link_cache_key:
            return
        self._text_link_cache_key = block_ids
        self._links_waiting = set()
        state_court = self._is_state_case()
        links = text_opinion_link_ranges(parts, state_court=state_court,
                                          defer_long=True)
        if links is not None:
            self._text_block_links = links
            return
        # A long opinion not read for citations yet: shown now, unlinked —
        # Google Scholar's own links too, our reading being what decides
        # them — its citations read on a worker once the window is up, and
        # linked where they lie when that is done (_link_text_in_place).  The
        # text is not drawn again.
        self._text_block_links = {block_id: [] for block_id in block_ids}
        self._links_waiting = set(block_ids)
        blocks = {
            id(block): block
            for part in parts or []
            for group in (getattr(part, "blocks", None) or [],
                          getattr(part, "footnotes", None) or [])
            for block in group
        }

        def run() -> None:
            yield_to_ui()          # the text first: it is being drawn
            try:
                found = text_opinion_link_ranges(parts,
                                                  state_court=state_court)
            except Exception as exc:
                print(f"[links] reading the opinion's citations failed: {exc}")
                found = {}
            self._post(self._link_text_in_place, block_ids, blocks, found)

        threading.Thread(target=run, daemon=True).start()

    def _link_text_in_place(self, block_ids: tuple, blocks: dict,
                            links: dict) -> None:
        """The citations of the opinion on screen, read on a worker (see
        _prepare_text_link_ranges): linked where they lie — with Google
        Scholar's links where our reading found nothing — exactly as
        _insert_block would have linked them, and nothing drawn again.
        Dropped if the window has since shown other text: that render read
        them for itself."""
        if block_ids != self._text_link_cache_key:
            return
        try:
            if not self._text.winfo_exists():
                return
        except tk.TclError:
            return
        self._text_block_links = links
        waiting, self._links_waiting = self._links_waiting, set()
        # In document order, a slice at a time (see _link_slice).
        self._link_slice([b for b in block_ids if b in waiting], blocks,
                         links, self._location_render_seq)

    #: The longest one slice of linking the opinion in place holds the Tk
    #: thread.  A long opinion has a few hundred citations, and linking them
    #: all at once was a noticeable hitch in a scroll that met it.
    _LINK_SLICE_S = 0.008

    def _link_slice(self, order: list, blocks: dict, links: dict,
                    render: int, start: int = 0) -> None:
        """Link the blocks in *order* from *start* for _LINK_SLICE_S, then
        hand the Tk thread back and carry on from there.  Stopped by the
        opinion being drawn again (*render* is the drawing it was for): that
        drawing linked every block itself."""
        if render != self._location_render_seq:
            return
        txt = self._text
        deadline = time.perf_counter() + self._LINK_SLICE_S
        i = start
        try:
            while i < len(order):
                block_id = order[i]
                i += 1
                mark = self._location_block_marks.get(block_id)
                block = blocks.get(block_id)
                if mark and block is not None:
                    self._link_block_in_place(txt, mark, block,
                                              links.get(block_id) or [])
                if time.perf_counter() >= deadline:
                    break
            if i < len(order):
                self._win.after(1, self._link_slice, order, blocks, links,
                                render, i)
        except tk.TclError:
            return

    def _link_block_in_place(self, txt, mark: str, block,
                             ranges: list) -> None:
        """Tag one block's links where its text lies, by the rules of
        _insert_spans_with_links: a citation run takes over any Google
        Scholar link it overlaps, the whole of it; a Scholar link no run
        touches is one link of its own; page and footnote marks stay as they
        are.  Counted past the justification's padding, a hyphenated word's
        visible copy linked with the rest of it, its spaces not."""
        anchors = scholar_anchors(block.spans)
        linked = [span for span in block.spans
                  if span.link and not (span.pagenum or span.fnref
                                        or span.fndef)]
        if not ranges and not linked:
            return                  # nothing in it to link
        # The padding matters only as far as the last thing linked.
        upto = max([re_ for _rs, re_, _a in ranges]
                   + [a1 for _a0, a1, _h, _t in anchors]
                   + [sum(len(span.text or "") for span in block.spans)
                      if linked else 0])
        pads = padding_in(txt, mark, upto)

        def at(offset: int) -> str:
            return (f"{mark} + "
                    f"{offset + sum(n for p, n, _sp in pads if p < offset)}"
                    f" chars")

        def tag(lo: int, hi: int, name: str) -> None:
            if lo >= hi:
                return
            start, end = at(lo), at(hi)
            txt.tag_add("citelink", start, end)
            txt.tag_add(name, start, end)
            before = 0
            for stands, length, spaces in pads:
                if spaces and lo <= stands < hi:
                    p0 = f"{mark} + {stands + before} chars"
                    p1 = f"{mark} + {stands + before + length} chars"
                    txt.tag_remove("citelink", p0, p1)
                    txt.tag_remove(name, p0, p1)
                before += length

        taken = [k for k, (a0, a1, _h, _t) in enumerate(anchors)
                 if any(rs < a1 and a0 < re_ for rs, re_, _a in ranges)]
        run_tags: list = [None] * len(ranges)
        anchor_tags: dict = {}

        def run_tag(ri: int) -> str:
            if run_tags[ri] is None:
                run_tags[ri] = self._new_link(ranges[ri][2])
            return run_tags[ri]

        def anchor_tag(k: int) -> str:
            if k not in anchor_tags:
                _a0, _a1, href, full_text = anchors[k]
                anchor_tags[k] = self._new_link(
                    self._scholar_link_action(full_text, href))
            return anchor_tags[k]

        def anchor_at(cur: int) -> "Optional[int]":
            return next((k for k, (a0, a1, _h, _t) in enumerate(anchors)
                         if a0 <= cur < a1), None)

        def leftover_run(k: int, cur: int) -> int:
            a0, a1 = anchors[k][0], anchors[k][1]
            inside = [i for i, (rs, re_, _a) in enumerate(ranges)
                      if rs < a1 and a0 < re_]
            before = [i for i in inside if ranges[i][0] <= cur]
            return (max(before, key=lambda i: ranges[i][0]) if before
                    else min(inside, key=lambda i: ranges[i][0]))

        pos = 0
        for span in block.spans:
            s_start, s_end = pos, pos + len(span.text or "")
            pos = s_end
            if span.pagenum or span.fnref or span.fndef or not span.text:
                continue
            cur = s_start
            while cur < s_end:
                ri = next((i for i, (rs, re_, _a) in enumerate(ranges)
                           if rs <= cur < re_), None)
                if ri is not None:
                    seg_end = min(s_end, ranges[ri][1])
                    tag(cur, seg_end, run_tag(ri))
                    cur = seg_end
                    continue
                nxt = min([s_end] + [rs for rs, _e, _a in ranges if rs > cur])
                if span.link:
                    k = anchor_at(cur)
                    if k is None:
                        # A Scholar link in no gathered reference: its own.
                        seg = span.text[cur - s_start: nxt - s_start]
                        tag(cur, nxt, self._new_link(
                            self._scholar_link_action(seg, span.link)))
                    elif k in taken:
                        tag(cur, nxt, run_tag(leftover_run(k, cur)))
                    else:
                        tag(cur, nxt, anchor_tag(k))
                cur = nxt

    def _is_state_case(self) -> bool:
        """Whether this is a state court's opinion — where a Constitution
        citation not naming the United States ("Article I, § 7") is as likely
        the state's own, and is not linked (see federal_constitution_only).
        Read from the court, else the case's own citations."""
        item = getattr(self, "_item", None) or {}
        court_id = str(item.get("court_id") or "").strip().lower()
        court_name = str(item.get("court") or "")
        if not court_id and getattr(self, "_blocks", None):
            try:
                court_id = scholar_court_id(self._blocks)
            except Exception:
                court_id = ""
        if court_id or court_name:
            return bool(_state_of_court(court_id, court_name))
        cites = [str(c) for c in item.get("citation") or []]
        cites += [str(c) for c in getattr(self, "_header_cites", None) or []]
        return any(state_court_cite(c) for c in cites)

    def _clear_part_region_marks(self) -> None:
        txt = getattr(self, "_text", None)
        names = list(getattr(self, "_part_region_marks", []))
        self._part_region_marks = []
        if txt is None:
            return
        for name in names:
            try:
                txt.mark_unset(name)
            except tk.TclError:
                pass

    def _record_part_region(self, start: str, end: str, part_index: int) -> None:
        txt = self._text
        serial = len(self._part_region_marks) // 2
        start_mark = f"part_region_{serial}_start"
        end_mark = f"part_region_{serial}_end"
        txt.mark_set(start_mark, start)
        txt.mark_gravity(start_mark, "left")
        txt.mark_set(end_mark, end)
        # Text.insert("end", ...) inserts at the same boundary later parts use.
        # Left gravity keeps a finished part from absorbing the next separate
        # opinion, which would duplicate dissents/concurrences during export.
        txt.mark_gravity(end_mark, "left")
        self._part_region_marks.extend([start_mark, end_mark])
        self._part_regions.append((start_mark, end_mark, part_index))

    def _part_region_indices(self) -> list[tuple[str, str, int]]:
        txt = getattr(self, "_text", None)
        if txt is None:
            return []
        regions: list[tuple[str, str, int]] = []
        for start_mark, end_mark, part_index in getattr(self, "_part_regions", []):
            try:
                start = txt.index(start_mark)
                end = txt.index(end_mark)
                if txt.compare(start, "<", end):
                    regions.append((start, end, part_index))
            except tk.TclError:
                continue
        return regions

    def _rendered_regions(self) -> list:
        """``(where it begins, its kind, its label)`` for each part of the
        opinion on screen."""
        parts = getattr(self, "_rendered_parts", None) or []
        return [(start, parts[p].kind, parts[p].label)
                for start, _end, p in self._part_region_indices()
                if p < len(parts)]

    def _parts_on_screen(self) -> list:
        """The same, or nothing while one part is shown by itself."""
        return [] if self._current_part is not None else (
            self._rendered_regions())

    def _render_scholar(self) -> None:
        txt = self._text
        txt.config(state="normal")
        self._reset_location_render_marks()
        self._clear_part_region_marks()
        txt.delete("1.0", "end")
        self._fn_tip.hide()
        self._copy_preview.hide()
        self._link_actions.clear()
        self._fn_text.clear()
        self._fnref_pages: dict[str, Optional[int]] = {}
        self._reset_fn_regions()  # unsets the marks the old notes used
        self._part_regions: list[tuple[str, str, int]] = []
        self._rendered_parts = self._parts  # parts list _part_regions indexes
        self._fn_ref_pos: dict[str, str] = {}  # footnote id → in-text marker index
        self._fn_def_pos: dict[str, str] = {}  # footnote id → body marker index
        self._reset_page_marks()   # star page → a mark on its marker
        self._cur_page: Optional[int] = None
        self._short_cite_index, self._recap_spec_index = text_indexes(
            self._scholar_text)
        self._prepare_text_link_ranges(self._parts)
        self._last_cite_action = None
        self._pending_id = None
        self._const_linked = set()
        if (self._current_part is not None
                and self._current_part >= len(self._parts)):
            # The Scholar parts can differ from the CourtListener ones when this
            # window opened on CL and later switched to a found Scholar match.
            self._current_part = None  # CL part index out of range for Scholar
        if not self._parts:
            txt.insert("1.0", self._scholar_text)
        else:
            if self._current_part is None:
                shown = list(enumerate(self._parts))
            else:
                shown = [(self._current_part, self._parts[self._current_part])]
            prev_kind: Optional[str] = None
            for pi, part in shown:
                # A white separator line between two adjacent same-kind tinted
                # parts (two dissents, or two concurrences) so they read as
                # separate opinions rather than one big coloured block.
                if (self._current_part is None
                        and part.kind in self._PART_BOX_TAGS
                        and part.kind == prev_kind):
                    txt.insert("end", "\n")
                part_start = txt.index("end-1c")
                if self._part_start_pages:
                    self._cur_page = self._part_start_pages[pi] or self._cur_page
                for block in part.blocks:
                    self._insert_block(block, None)  # body text stays black
                if part.footnotes:
                    txt.insert("end", "Footnotes\n\n", ("fnhead",))
                    self._render_footnotes(part.footnotes, None)
                part_end = txt.index("end-1c")
                self._record_part_region(part_start, part_end, pi)
                if self._current_part is None:
                    box = self._PART_BOX_TAGS.get(part.kind)
                    if box:  # light tint behind concurrences/dissents
                        txt.tag_add(box, part_start, part_end)
                prev_kind = part.kind
        txt.config(state="disabled")
        self._mode = "scholar"
        # Scholar's pages may follow another reporter than the copy shown
        # before them did: cite the one these follow.
        self._cite_to_text_on_screen()
        self._source_var.set(self._scholar_url)
        # From the Scholar view, offer the official PDF (the CourtListener text
        # is invariably worse, so it's no longer offered here).
        style_ui_button(self._toggle_btn, primary=True)
        self._toggle_btn.configure(
            text="Finding PDF...", command=self._view_pdf, state="disabled",
        )
        self._hide_pdf_button()  # Scholar view uses the toggle for the PDF
        self._show_cl_button()   # …and offers a switch to the CourtListener text
        self._export_btn.configure(text="Export ▾", command=self._post_export_menu)
        self._zoom_out_btn.configure(text="A−")
        self._zoom_in_btn.configure(text="A+")
        extra = f" | {self._note}" if self._note else ""
        self._status_var.set(
            f"{len(self._scholar_text):,} characters | Google Scholar version{extra}"
        )
        self._finder.refresh()
        self._refresh_pdf_button()
        self._locate_pdf()
        self._refresh_outline()
        self._justifier.schedule()
        self._margins.redraw_soon()
        self._start_stored_pagination_load()
        self._install_current_location_map()
        self._restore_pending_text_location()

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

    def _render_cl_blocks(self) -> None:
        """Render CourtListener opinion parts with full block formatting."""
        parts = self._cl_parts or self._parts
        txt = self._text
        txt.config(state="normal")
        self._reset_location_render_marks()
        self._clear_part_region_marks()
        txt.delete("1.0", "end")
        self._fn_tip.hide()
        self._copy_preview.hide()
        self._link_actions.clear()
        self._fn_text.clear()
        self._fnref_pages: dict[str, Optional[int]] = {}
        self._reset_fn_regions()  # unsets the marks the old notes used
        self._part_regions: list[tuple[str, str, int]] = []
        self._rendered_parts = parts  # parts list _part_regions indexes
        self._fn_ref_pos: dict[str, str] = {}
        self._fn_def_pos: dict[str, str] = {}
        self._reset_page_marks()
        self._cur_page: Optional[int] = None
        self._short_cite_index, self._recap_spec_index = text_indexes(
            self._scholar_text or self._cl_text or "")
        self._prepare_text_link_ranges(parts)
        self._last_cite_action = None
        self._pending_id = None
        self._const_linked = set()
        if not parts:
            self._insert_text_with_document_links(
                self._cl_text or "(no text)", ()
            )
        else:
            if self._current_part is None:
                shown = list(enumerate(parts))
            else:
                shown = [(self._current_part, parts[self._current_part])]
            prev_kind: Optional[str] = None
            for pi, part in shown:
                # White separator between two adjacent same-kind tinted parts.
                if (self._current_part is None
                        and part.kind in self._PART_BOX_TAGS
                        and part.kind == prev_kind):
                    txt.insert("end", "\n")
                part_start = txt.index("end-1c")
                for block in part.blocks:
                    self._insert_block(block, None)  # body text stays black
                if part.footnotes:
                    txt.insert("end", "Footnotes\n\n", ("fnhead",))
                    self._render_footnotes(part.footnotes, None)
                part_end = txt.index("end-1c")
                self._record_part_region(part_start, part_end, pi)
                if self._current_part is None:
                    box = self._PART_BOX_TAGS.get(part.kind)
                    if box:  # light tint behind concurrences/dissents
                        txt.tag_add(box, part_start, part_end)
                prev_kind = part.kind
        txt.config(state="disabled")
        self._mode = "courtlistener"
        self._cite_to_text_on_screen()   # these pages' reporter, as above
        source = self._primary_source_url or (
            "CourtListener (REST API)"
            if self._primary_source_kind == "courtlistener"
            else self._primary_source_label
        )
        self._source_var.set(source)
        style_ui_button(self._toggle_btn, primary=False)
        self._toggle_btn.configure(
            text="Scholar", command=self._toggle_source,
            state="normal" if self._scholar_url else "disabled",
        )
        self._export_btn.configure(text="Export ▾", command=self._post_export_menu)
        self._zoom_out_btn.configure(text="A−")
        self._zoom_in_btn.configure(text="A+")
        char_count = len(self._cl_text or self._scholar_text or "")
        self._status_var.set(
            f"{char_count:,} characters | {self._primary_source_label} version"
        )
        self._hide_cl_button()  # CL view uses the toggle for "Scholar"
        self._show_pdf_button()
        self._finder.refresh()
        self._refresh_outline()
        self._justifier.schedule()
        self._margins.redraw_soon()
        self._install_current_location_map()
        self._restore_pending_text_location()

    def _show_courtlistener(self) -> None:
        if self._cl_parts or self._cl_blocks:
            self._render_cl_blocks()
            return
        txt = self._text
        txt.config(state="normal")
        self._reset_location_render_marks()
        txt.delete("1.0", "end")
        self._reset_page_marks()
        self._cur_page = None
        self._fnref_pages = {}
        self._fn_ref_pos = {}
        self._fn_def_pos = {}
        self._reset_fn_regions()
        self._insert_text_with_document_links(
            self._cl_text or "(no text)", ()
        )
        txt.config(state="disabled")
        self._mode = "courtlistener"
        source = self._primary_source_url or (
            "CourtListener (assembled from the REST API)"
            if self._primary_source_kind == "courtlistener"
            else self._primary_source_label
        )
        self._source_var.set(source)
        style_ui_button(self._toggle_btn, primary=False)
        self._toggle_btn.configure(
            text="Scholar", command=self._toggle_source,
            state="normal" if self._scholar_url else "disabled",
        )
        self._export_btn.configure(text="Export ▾", command=self._post_export_menu)
        self._zoom_out_btn.configure(text="A−")
        self._zoom_in_btn.configure(text="A+")
        self._hide_cl_button()
        self._status_var.set(
            f"{len(self._cl_text or ''):,} characters | "
            f"{self._primary_source_label} version"
        )
        self._show_pdf_button()
        self._finder.refresh()
        self._refresh_outline()
        self._justifier.schedule()
        self._margins.redraw_soon()
        self._install_current_location_map()
        self._restore_pending_text_location()

    # ------------------------------------------------------------------
    # Bluebook citation
    # ------------------------------------------------------------------

    def _compute_bluebook_parts(
        self, blocks: Optional[list] = None,
    ) -> dict[str, str]:
        """The citation's parts, as the copy of the opinion this window
        opened on gives them — or, given ``blocks``, as that copy does: a
        copy from another source, put on screen since (see
        _cite_to_text_on_screen), read for the reporter its pages follow.
        Only the window's own copy settles what the window keeps of it (its
        parallel cites, whether it is a Supreme Court case); another copy's
        parallel cites come back as ``_header_cites``."""
        own = blocks is None
        if own:
            blocks = self._blocks
        item = self._item
        item_name = re.sub(
            r"<[^>]+>", "", item.get("caseName") or item.get("case_name") or ""
        ).strip()
        # The opened opinion owns its caption.  Search-result/API metadata is
        # only a fallback when no caption can be read from the opinion itself.
        name = _scholar_caption_name(blocks) or item_name

        # Scholar's header lists each parallel cite on its own line.  When
        # the page has star pagination, pick the reporter the stars follow
        # (the first star falls just past that cite's first page); without
        # stars, prefer a recognized national/regional reporter, the
        # Bluebook default for state cases.
        header = "  ".join(
            b.text() for b in blocks[:16] if b.kind in ("center", "heading")
        )
        cands: list[tuple[str, int]] = []
        header_cites: list[str] = []
        header_cite_seen: set[str] = set()
        for b in blocks[:16]:
            if b.kind not in ("center", "heading"):
                continue
            t = re.sub(r"\s+", " ", b.text()).strip()
            t = re.sub(r"\bU\.\s+S\.", "U.S.", t)
            t = re.sub(r"\b(\d{1,4})\s+US\s+(\d{1,5})\b", r"\1 U.S. \2", t)
            for m in _HEADER_CITE_SCAN_RE.finditer(t):
                vol, rep, page = m.group(1), m.group(2).strip(" ,"), m.group(3)
                candidate = f"{vol} {rep} {page}"
                key = re.sub(r"\s+", "", candidate).lower()
                if key in header_cite_seen:
                    continue
                header_cite_seen.add(key)
                header_cites.append(candidate)
                if is_paginable_cite(candidate):
                    cands.append((candidate, int(page)))
        # Every parallel reporter cite printed above the case name — Scholar
        # often lists two or three (U.S., S. Ct., L. Ed.).  Kept so the PDF
        # resolver can try them all before giving up (not just the one chosen
        # for the Bluebook citation below).
        if own:
            self._header_cites = header_cites
        # The star pagination may follow a reporter that isn't printed in the
        # opinion's own header — CourtListener's combined opinions carry no
        # parallel-cite header at all.  Fold in the cluster's parallel citations
        # so the reporter the pages actually follow can be matched; otherwise
        # the pin cite is computed against the wrong reporter (e.g. an A.3d
        # first page when the stars are really N.J. Reports pages).
        match_cands = list(cands)
        seen = {re.sub(r"\s+", "", c).lower() for c, _p in match_cands}
        for c in item.get("citation", []) or []:
            c = re.sub(r"\s+", " ", str(c)).strip()
            cm = CITE_PARSE_RE.match(c)
            if not (cm and is_paginable_cite(c)):
                continue
            key = re.sub(r"\s+", "", c).lower()
            if key in seen:
                continue
            seen.add(key)
            try:
                match_cands.append((c, int(cm.group(3))))
            except ValueError:
                pass
        cite = ""
        first_star: Optional[int] = None
        for b in blocks:
            for s in b.spans:
                if s.pagenum:
                    mm = re.search(r"\d+", s.text)
                    if mm:
                        first_star = int(mm.group(0))
                        break
            if first_star is not None:
                break
        if match_cands and first_star is not None:
            # The reporter whose first page the stars fall just past (within a
            # volume's worth of pages) is the one being paginated.  Parallel
            # cites can tie exactly — an early SCOTUS case prints "5 U.S. 299"
            # and "1 Cranch 299", the same page in both — so break ties toward
            # the recognized national reporter ("5 U.S. 299"): it's the
            # Bluebook form, and the nominative form is ambiguous downstream
            # (CourtListener resolves "1 Cranch 299" to two different cases).
            fits = [
                (first_star - p, 0 if _TEXT_CITE_RE.fullmatch(c) else 1, c)
                for c, p in match_cands
                if 0 <= first_star - p <= 400
            ]
            if fits:
                cite = min(fits)[2]
        if not cite and cands:
            cite = next(
                (c for c, _p in cands if _TEXT_CITE_RE.fullmatch(c)),
                cands[0][0],
            )
        if not cite:
            header_norm = re.sub(r"\bU\.\s+S\.", "U.S.", header)
            header_norm = re.sub(
                r"\b(\d{1,4})\s+US\s+(\d{1,5})\b", r"\1 U.S. \2", header_norm
            )
            m = _TEXT_CITE_RE.search(header_norm)
            if m:
                cite = re.sub(r"\s+", " ", m.group(0))
        if not cite:
            cite = pick_citation(item.get("citation", []))

        item_cites = cluster_citations_to_strings(item.get("citation", []))
        known_cites = list(header_cites)
        known_seen = {re.sub(r"\s+", "", c).lower() for c in known_cites}
        for candidate in item_cites:
            key = re.sub(r"\s+", "", candidate).lower()
            if key not in known_seen:
                known_seen.add(key)
                known_cites.append(candidate)

        date_filed = item.get("dateFiled") or item.get("date_filed") or ""
        year = date_filed[:4] if len(date_filed) >= 4 else ""
        # The year the opinion's own front matter gives its decision (see
        # opinion_db.decision_year_from_blocks): the year after its citation
        # ("323 U.S. 214 (1944)"), else its decision date's — never a later
        # event's the header also records ("Judgment Affirmed April 17,
        # 1978.", "Rehearing Denied January 23, 1990."), a docket line's
        # ("No. 20-794 (R46-44/OT 2020)"), or a star page's ("*2066
        # Syllabus" in Cedar Point).
        from opinion_db import decision_year_from_blocks
        header_year = decision_year_from_blocks(blocks)
        stated_year = decision_year_from_blocks(blocks, guess=False)
        if not year and header_year:
            year = header_year

        if not name and blocks:
            first = blocks[0].text().strip()
            name = re.split(r",\s*\d{1,4}\s", first)[0].strip().rstrip(",")[:120]
        opinion_body = _scholar_body_text(blocks)
        name = refine_caption_case(normal_case_caption(name), opinion_body)
        name = simplify_historical_entity_caption(name, opinion_body)
        unresolved_caption_case = caption_case_reference_tokens(
            name, opinion_body)

        court_id = str(item.get("court_id") or "").strip().lower()
        if not court_id:
            court_id = scholar_court_id(blocks)
        is_scotus = "scotus" in court_id or bool(
            re.match(r"\d+\s+(U\.S\.|S\.\s?Ct\.|L\.\s?Ed\.)", cite)
        )
        if own:
            self._is_scotus = is_scotus
        # A search result can carry a rehearing's date, or an amendment's,
        # as the decision's — CourtListener occasionally supplies the
        # rehearing-denial date as ``date_filed``.  The year the opinion's own
        # front matter states, after its citation or by its decision date,
        # therefore controls; a Supreme Court opinion's, even one the front
        # matter only suggests.
        if stated_year or (is_scotus and header_year):
            year = stated_year or header_year
        if not year:
            # The earliest U.S. Reports volumes print no year in the citation
            # line (Scholar renders "2 U.S. 409 (____)"); a centered term
            # line ("February Term, 1803.") carries the decision year.  Only
            # front-matter blocks are trusted: the reporter's statement of
            # the case narrates earlier terms ("AT the December term 1801,
            # William Marbury … moved" — Marbury was decided in 1803), so a
            # prose scan would print the wrong year, which is worse than
            # printing none.
            for b in blocks[:16]:
                if b.kind not in ("center", "heading"):
                    continue
                tm = re.search(
                    r"\b(?:January|February|March|April|May|June|July|August|"
                    r"September|October|November|December)\s+Term,?\s+"
                    r"(1[6-9]\d{2}|20\d{2})\b", b.text(), re.IGNORECASE)
                if tm:
                    year = tm.group(1)
                    break
        court_abbr = ""
        if not is_scotus:
            fallback = str(item.get("court") or court_id).strip() if court_id else ""
            court_abbr = court_for_paren(cite, court_id, fallback)
            if not court_abbr and not court_id:
                # A federal district/bankruptcy court read from the Scholar
                # header — ``scholar_court_id`` leaves those unmapped, but
                # an F. Supp. / B.R. date parenthetical requires the court
                # (rule 10.4(a)): "627 F. Supp. 3d 520 (M.D.N.C. 2022)".
                court_abbr = scholar_trial_court(blocks)
        # Rule 10.2.1(f) needs the deciding court to finish a "People of the
        # State of …" party: its own state's courts cite it as "People v.
        # Zackowitz", everyone else's as "New York v. Zackowitz".
        court_state = _state_of_court(court_id, str(item.get("court") or ""))
        # The name before it is abbreviated, for a textual sentence's form
        # of it (see _text_case_name): abbreviations cannot all be read
        # back ("Tr." is Trust or Trustee).
        caption_name = name
        # An ejectment party ("John Den, ex dem. James B. Murray") is cited
        # the way the opinions citing the case cite it — "Murray's Lessee",
        # but "Doe" in Doe v. Considine.  An answer had before is used now;
        # otherwise the caption's own form stands until _enrich_citation
        # has asked.
        ejectment = ejectment_case_names(
            name, court_state=court_state, body_text=opinion_body)
        name = abbreviate_case_name(
            name, court_state=court_state, body_text=opinion_body,
        )
        if ejectment is not None and cite:
            known = case_name_usage.remembered_form(
                case_name_usage.cache_key(cite, ejectment))
            if known is not None:
                name = ejectment.names.get(known, name)
                ejectment = None
        # Cases reported together under a name the caption leaves out are
        # cited by it — Civil Rights Cases, 109 U.S. 3 (1883) — and nothing
        # about the parties' names is left to settle.
        group = group_case_name(
            cite, *header_cites, *(item.get("citation") or []))
        if group:
            name = group
            ejectment = None
            unresolved_caption_case = ()
        # …and an ejectment case the courts settled on citing by one form
        # of its party is cited by it, without asking the citing opinions:
        # Murray's Lessee v. Hoboken Land & Improvement Co.
        settled = settled_case_name(
            name, cite, *header_cites, *(item.get("citation") or []))
        if settled:
            name = settled
            ejectment = None
        # …and a case its source dates by its term is cited by the year it
        # was decided: 59 U.S. 272 "(1855)" is Murray's Lessee (1856).  A
        # year known already is used now.  One the page gives that may be
        # its term's — no decision date printed, a term that ran into the
        # next year — is asked about by _enrich_citation (decision_year).
        all_cites = (cite, *header_cites, *(item.get("citation") or []))
        term_year = ""
        # The Supreme Court's own list of its decisions gives the year where
        # the reports give none ("5 U.S. 137 (____)") or the term's.
        listed_year = (scotus_index.decision_year(*all_cites)
                       if is_scotus else "")
        if settled_year(*all_cites):
            year = settled_year(*all_cites)
        elif listed_year:
            year = listed_year
        elif (year and year == header_year
              and decision_year.term_year_uncertain(
                  blocks, year, is_scotus=is_scotus)):
            term_year = year
            found = decision_year.remembered_decision_year(year, *all_cites)
            if found:
                year, term_year = found, ""
        # …and names a case whose caption names none: 67 U.S. 635, headed by
        # its citation alone, is the Prize Cases.
        if is_scotus and not re.search(
                r"[A-Za-z]{2}", re.sub(r"^(?:Ex parte|In re)\b", "", name)):
            listed = scotus_index.opinion_at(*all_cites)
            if listed is not None:
                name = caption_name = listed.name
        cite = respace_reporter_in_cite(cite)
        display_cite = cite
        omit_parenthetical = ""
        pin_kind = "page"
        if is_scotus:
            display_cite = nominative_display_cite(cite, known_cites) or cite
        elif first_star is None:
            # With no page markers there is no pin-pagination reason to prefer
            # a regional reporter.  A printed official state reporter in the
            # source header gives a stable citation regardless of whether the
            # case was opened through Scholar or CourtListener.
            official = next((c for c in header_cites if (
                is_paginable_cite(c)
                and not REGIONAL_REPORTER_RE.search(f" {c} ")
                and not re.search(r"\s(?:U\.S\.|S\. Ct\.|L\. Ed\.|F\.)\s", f" {c} ")
            )), "")
            if official:
                display_cite = respace_reporter_in_cite(official)

        # The reporter as the Bluebook spells it, as every other line the app
        # writes has it: "154 App. Div. 413" where the page prints the courts'
        # "154 A.D. 413", "104 Wash. 2d 677" for "104 Wn.2d 677".
        display_cite = bluebook_reporter_spelling(display_cite, court_id)
        # The court the date parenthetical names is the one the reporter cited
        # doesn't (rule 10.4(b)): the official reports a regional cite gave
        # way to may name it already — "207 N.C. 545 (1935)", never "(N.C.
        # 1935)" (Osborne v. Atl. Ice & Coal Co., read under 177 S.E. 796).
        if (not is_scotus and court_id and display_cite
                and re.sub(r"\s+", "", display_cite)
                != re.sub(r"\s+", "", cite)):
            court_abbr = court_for_paren(
                display_cite, court_id,
                str(item.get("court") or court_id).strip())
        if court_id in ("wis", "wisctapp") or court_id.startswith("wis"):
            wi_cite = wisconsin_display_cite(known_cites)
            if wi_cite:
                display_cite = wi_cite
                omit_parenthetical = "1"
                pin_kind = "paragraph"
        # An opinion the reporters have not reached yet — anything decided in
        # the last year or two — has no volume and page to be cited by, and
        # the Court itself prints "606 U. S. ____".  Rule 10.8.1(b) cites it
        # by docket number and exact date instead.  Kept apart from ``cite``,
        # which every reporter-keyed path downstream (the official-PDF
        # resolver, the pin cites, the star pagination) parses as a volume.
        docket_cite = docket_paren = ""
        if not cite:
            docket_cite = cite_forms.docket_cite(item, blocks)
            decided = decision_date_paren(item, blocks)
            if docket_cite and decided:
                court_name = "U.S." if is_scotus else court_abbr
                docket_paren = " ".join(p for p in (court_name, decided) if p)
            else:
                docket_cite = ""
        # A Federal Cases citation carries the case's number (table T1):
        # "Ex parte Merryman, 17 F. Cas. 144 (C.C.D. Md. 1861) (No. 9487)" —
        # read off the report's head matter, and checked against the volume
        # (see fed_cas.case_number_in).
        fedcas_no = ""
        fm = re.match(r"\s*(\d+)\s+F(?:ed)?\.\s?Cas\.\s", display_cite or cite)
        if fm:
            fedcas_no = fed_cas.case_number_in(
                " ".join(b.text() for b in (blocks or [])[:12]),
                fm.group(1))
        return {
            "name": name, "cite": cite, "display_cite": display_cite,
            "court": court_abbr, "year": year, "fedcas_no": fedcas_no,
            # A year the page gives that may be its term's, for
            # _enrich_citation to settle; "" when there is no doubt.
            "_term_year": term_year,
            # The caption's name unabbreviated, and the state whose courts
            # decided the case, for the textual form (_text_case_name).
            "_caption_name": caption_name, "_court_state": court_state,
            # The court "court" was abbreviated from, for a title cited to
            # another reporter, whose parenthetical may need less of it
            # (see _with_citation_facts); "" where there was no id.
            "court_id": "" if is_scotus else court_id,
            "docket_cite": docket_cite, "docket_paren": docket_paren,
            "omit_parenthetical": omit_parenthetical, "pin_kind": pin_kind,
            "_caption_case_unresolved": unresolved_caption_case,
            # The forms of an ejectment party still to be asked about.
            "_ejectment": ejectment,
            # Every parallel cite the copy read prints above its caption.
            "_header_cites": header_cites,
        }

    def _judges_named(self) -> set:
        """The judges the opinion's front matter names (see judges_named),
        in lower case, read once."""
        known = getattr(self, "_judges_named_cache", None)
        if known is None:
            parts = (getattr(self, "_rendered_parts", None)
                     or getattr(self, "_parts", None) or [])
            header = [b for p in parts if getattr(p, "kind", "") == "header"
                      for b in p.blocks]
            lead = next((p for p in parts
                         if getattr(p, "kind", "") == "majority"), None)
            try:
                known = judges_named(
                    b.text() for b in (header + (lead.blocks[:30]
                                                 if lead else []))[:60])
            except Exception:
                known = set()
            self._judges_named_cache = known
        return known

    def _decided_en_banc(self) -> bool:
        """Whether this opinion was its court's decision en banc, which its
        citation says: "(7th Cir. 2010) (en banc)" (rule 10.6.1(a)).  Read
        off the front matter of the parts on show (see decided_en_banc),
        once for each set of them.  Never the Supreme Court's: it always
        sits as one."""
        if getattr(self, "_is_scotus", False):
            return False
        parts = (getattr(self, "_rendered_parts", None)
                 or getattr(self, "_parts", None) or [])
        key = tuple(id(p) for p in parts)
        known = getattr(self, "_en_banc_known", None)
        if known is not None and known[0] == key:
            return known[1]
        header = [b for p in parts if p.kind == "header" for b in p.blocks]
        lead = next((p for p in parts if p.kind == "majority"), None)
        front = [b.text() for b in header + (lead.blocks[:3] if lead else [])]
        # Each byline, under any heading the Sixth Circuit sets between rules
        # over the writing ("_____ CONCURRENCE _____").
        openings = [next((b.text() for b in p.blocks[:3]
                          if not re.fullmatch(r"[\s_]*(?:[A-Z][A-Z ]{0,80})?"
                                              r"[\s_]*", b.text())),
                         p.blocks[0].text())
                    for p in parts
                    if p.kind not in ("header", "majority") and p.blocks]
        # The bench may follow a long list of counsel.
        opening = header + (lead.blocks if lead else [])
        benches = [b.text() for b in opening[:30]]
        found = decided_en_banc(
            front, openings, benches=benches,
            panel_court=self._bb.get("court_id", "") in _CIRCUIT_COURTS)
        self._en_banc_known = (key, found)
        return found

    def _in_chambers(self) -> str:
        """The writer parenthetical of an opinion a Justice wrote alone, in
        chambers — "Roberts, C.J., in chambers" for Maryland v. King, 567
        U.S. 1301 (2012), whose byline reads "CHIEF JUSTICE ROBERTS, Circuit
        Justice." (rule 10.6.1) — or "".  The byline says so, or a Justice's
        byline under the heading "Opinion in Chambers".  Read once for each
        set of parts on show; it is the whole decision's, so a citation
        carries it wherever it is taken from."""
        parts = (getattr(self, "_rendered_parts", None)
                 or getattr(self, "_parts", None) or [])
        key = tuple(id(p) for p in parts)
        known = getattr(self, "_in_chambers_known", None)
        if known is not None and known[0] == key:
            return known[1]
        header = [b for p in parts if getattr(p, "kind", "") == "header"
                  for b in p.blocks]
        lead = next((p for p in parts
                     if getattr(p, "kind", "") == "majority"), None)
        lines = [re.sub(r"\s+", " ", b.text()).strip()
                 for b in header[:40] + (lead.blocks[:6] if lead else [])]
        headed = any(IN_CHAMBERS_HEADING_RE.fullmatch(t) for t in lines)
        found = ""
        for t in lines:
            m = (IN_CHAMBERS_BYLINE_RE.match(t)
                 or (JUSTICE_BYLINE_RE.fullmatch(t) if headed else None))
            if m:
                surname = self._judge_surname(fix_name_case(
                    m.group("name").replace("’", "'").rstrip(".:")))
                if surname:
                    found = (f"{surname}, "
                             f"{'C.J.' if m.group('chief') else 'J.'}, "
                             "in chambers")
                break
        self._in_chambers_known = (key, found)
        return found

    def _writer_parenthetical(self, part) -> str:
        """
        Bluebook writer parenthetical for a separate opinion (rule 10.6.1):
        "Rehnquist, J., dissenting", "Story, J., separate opinion" when the
        role is unresolved, or "per curiam" for unsigned opinions.
        Empty for the header and signed majority opinions.
        """
        def block_text(b) -> str:
            # Read without the reporter's page markers, as segmentation reads
            # the byline: a marker carrying a letter ("*55B", the page Perry
            # Educ. Ass'n v. Perry Local Educators' Ass'n's dissent begins on)
            # was read as part of the dissenter's name — "(*55B Justice
            # Brennan, J., dissenting)".  The title-comma fix mirrors
            # segmentation's classification view too ("Justice, BREYER,
            # concurring." — Alleyne's Scholar text).
            spans = getattr(b, "spans", None)
            raw = ("".join(s.text for s in spans
                           if not getattr(s, "pagenum", False))
                   if spans is not None else b.text())
            t = fix_title_comma(re.sub(r"\s+", " ", raw).strip())
            # A marker left in the text itself (CourtListener's).
            return re.sub(r"^(?:\*\d+[A-Za-z]{0,2}\s+)+", "", t)

        if part.kind == "majority":
            chambers = self._in_chambers()
            if chambers:
                return chambers
            for b in part.blocks[:3]:
                bt = block_text(b)
                if re.match(r"PER\s+CURIAM\b", bt, re.IGNORECASE):
                    return "per curiam"
                # "JUSTICE O'CONNOR announced the judgment of the Court…" —
                # a lead opinion without a majority (Bluebook rule 10.6.1) —
                # unless it also delivered the opinion of the Court for all
                # but some of its parts: "JUSTICE ALITO announced the
                # judgment of the Court and delivered the opinion of the
                # Court with respect to all but Part III-A, and an opinion
                # with respect to Part III-A" (Mullin v. Doe (2026)).  That
                # is cited as the Court's; a quotation from a plurality part
                # is marked by whoever quotes it.
                if re.search(
                    r"announced the judgment of the Court", bt, re.IGNORECASE
                ):
                    if re.search(r"delivered\s+the\s+opinion\s+of\s+the\s+"
                                 r"Court", bt, re.IGNORECASE):
                        return ""
                    return "plurality opinion"
            # CourtListener sub-opinion parts carry the signal in the label.
            if re.search(r"\(per\s+curiam\)", part.label or "", re.IGNORECASE):
                return "per curiam"
            return ""
        if part.kind not in ("concurrence", "dissent", "separate") or not part.blocks:
            return ""
        neutral_role = "separate opinion" if part.kind == "separate" else (
            "dissenting" if part.kind == "dissent" else "concurring")
        # The byline, under the heading the Sixth Circuit sets between rules
        # over each writing ("CONCURRENCE", "STATEMENT").
        t = next((bt for bt in map(block_text, part.blocks[:3])
                  if not re.fullmatch(
                      r"(?:_{3,}\s*)?(?:(?=[A-Z ]{0,80}(?:CONCUR|DISSENT|"
                      r"STATEMENT|OPINION|ORDER))[A-Z][A-Z ]{0,80}?\s*"
                      r"(?:_{3,})?|_{3,})", bt)),
                 block_text(part.blocks[0]))
        # A statement respecting an order neither concurs nor dissents:
        # "JOHN K. BUSH, Circuit Judge, respecting the denial of rehearing en
        # banc." is (statement of Bush, J., respecting the denial of
        # rehearing en banc), as the Court cites its own: "(statement of
        # SOTOMAYOR, J., respecting denial of certiorari)".
        m = re.search(r"\b(?:concurring|dissenting)\b|\b(?:statement\s+)?"
                      r"respecting\s+(?:the\s+)?(?:denial|grant|dismissal|"
                      r"order|vacatur|disposition)\b", t, re.IGNORECASE)
        statement = bool(m and m.group(0)[:1].lower() in "sr"
                         and not re.match(r"concurring|dissenting",
                                          m.group(0), re.IGNORECASE))
        # A vote set as the heading of the voter's opinion (see
        # google_scholar._VOTE_LINE_RE): "Mr. Justice DANIEL dissented." is
        # (Daniel, J., dissenting); "LOBRANO, J., CONCURS IN THE RESULTS."
        # (Lobrano, J., concurring in the result); "Nolan, P. J., dissents
        # and votes to affirm, with the following memorandum:" (Nolan, P.J.,
        # dissenting).
        vm = None if m else re.match(
            r"(?:MR\.\s+|MRS\.\s+|MS\.\s+)?"
            r"(?:(CHIEF\s+)?JUSTICE\s+([A-Z][\w.'’-]+)"
            r"|([A-Z][\w.'’-]+),\s*(?:(C\.|P\.)\s*)?JJ?\.)"
            r",?\s+(?:also\s+)?(dissent|concur)(?:ed|red|s)\b"
            r"(?:\s+(in\s+the\s+(?:result|judgment)|in\s+part))?",
            t, re.IGNORECASE)
        if vm:
            title = ("C.J." if vm.group(1) or (vm.group(4) or "").upper() == "C."
                     else "P.J." if (vm.group(4) or "").upper() == "P."
                     else "J.")
            surname = fix_name_case(
                (vm.group(2) or vm.group(3)).replace("’", "'"))
            role = "dissenting" if vm.group(5).lower() == "dissent" else "concurring"
            if vm.group(6):
                role += " " + re.sub(r"\s+", " ", vm.group(6)).lower()
            return f"{surname}, {title}, {role}"
        if not m:
            # A CourtListener sub-opinion part: the opinion body has no byline
            # to parse — the type and author live in the label the assembler
            # built from the cluster ("Dissent (Brandeis)", "Concurrence in
            # Part (O'Connor)").  Same data CourtListener uses for its own
            # color-coding.
            # Or a writing's own title, as segmentation labels one its title
            # alone heads, with the judge who signs it: "Dissenting Opinion
            # (Paul C. Wilson, Judge)", "Opinion Concurring in Part and
            # Dissenting in Part (…)" (google_scholar._TITLED_WRITING_RE).
            lm = re.match(
                r"(Concurrence\s+in\s+Part\s+(?:&|and)\s+Dissent\s+in\s+Part"
                r"|Concurrence\s+in\s+Part|Concurrence|Dissent"
                r"|(?:Separate|Concurring|Dissenting|Concurring\s+and\s+"
                r"Dissenting)\s+Opinion"
                r"|(?:Opinion\s+)?(?:Concurring|Dissenting)\b[^()]*?"
                r"(?=\s*(?:\(|$)))\b"
                r"(?:.*?\(([^)]+)\))?\s*$",
                part.label or "",
            )
            if not lm:
                sm = re.match(
                    r"Separate\s+opinion\s+of\s+"
                    r"(?:MR\.\s+|MRS\.\s+|MS\.\s+)?(CHIEF\s+)?JUSTICE\s+"
                    r"([A-Z][\w.'’-]+)\s*[.:]?\s*$",
                    part.label or "", re.IGNORECASE,
                )
                if sm:
                    title = "C.J." if sm.group(1) else "J."
                    surname = fix_name_case(
                        sm.group(2).replace("’", "'").rstrip(".:")
                    )
                    return f"{surname}, {title}, {neutral_role}"
                # A bare attribution heading ("MR. JUSTICE HOLMES:",
                # "Statement of Justice Souter.") never says which way the
                # author voted, so guessing "concurring"/"dissenting" could
                # misdescribe it.  Keep a statement labeled as a statement;
                # otherwise use the neutral "separate opinion" parenthetical.
                jm = re.match(
                    r"(Statement\s+of\s+)?(?:MR\.\s+|MRS\.\s+|MS\.\s+)?"
                    r"(?:CHIEF\s+)?JUSTICE\s+([A-Z][\w.'’-]+?)\s*[.:]?\s*$",
                    part.label or "", re.IGNORECASE,
                )
                if jm:
                    surname = fix_name_case(jm.group(2).replace("’", "'"))
                    if jm.group(1):
                        return f"statement of {surname}, J."
                    return (f"{surname}, J., {neutral_role}"
                            if part.kind == "separate"
                            else f"opinion of {surname}, J.")
                # Headers that never name the role — the role was read from
                # the opinion's opening lines when the part was segmented, so
                # part.kind is trustworthy here.  A bare state-court byline
                # ("TRAYNOR, J."), a spelled-out one ("CLINTON, Judge."), a
                # joinder byline with no role word ("MR. JUSTICE BLACKMUN,
                # with whom THE CHIEF JUSTICE and MR. JUSTICE BLACK join." in
                # Cohen), or an explicit hand-off ("MR. JUSTICE FIELD
                # delivered the following separate opinion.").
                wm = re.match(
                    r"(?:MR\.\s+|MRS\.\s+|MS\.\s+)?(CHIEF\s+)?JUSTICE\s+"
                    r"([A-Z][\w.'’-]+)\s*,\s*with\s+whom\b",
                    fix_title_comma((part.label or "").strip()),
                    re.IGNORECASE,
                )
                if wm:
                    title = "C.J." if wm.group(1) else "J."
                    surname = fix_name_case(wm.group(2).replace("’", "'"))
                    return f"{surname}, {title}, {neutral_role}"
                bm = re.match(
                    r"((?:[A-Z][\w.'’-]*\s+)?[A-Z][\w.'’-]+),\s*"
                    r"(?:(C\.\s*J\.|Ch\.\s*J\.|Chief\s+(?:Justice|Judge))|"
                    r"J\.|Justice|(?:(?:Senior\s+|Presiding\s+)?"
                    r"(?:Circuit\s+|District\s+)?Judge))\s*[.:]?\s*$",
                    (part.label or "").strip(),
                )
                if bm:
                    title = "C.J." if bm.group(2) else "J."
                    surname = fix_name_case(bm.group(1).replace("’", "'"))
                    return f"{surname}, {title}, {neutral_role}"
                dm = re.match(
                    r"(?:MR\.\s+|MRS\.\s+|MS\.\s+)?(CHIEF\s+)?JUSTICE\s+"
                    r"([A-Z][\w.'’-]+)\s+delivered\s+(?:the\s+following|a)\s+"
                    r"(?:separate|concurring|dissenting)\s+opinion",
                    (part.label or "").strip(), re.IGNORECASE,
                )
                if dm:
                    title = "C.J." if dm.group(1) else "J."
                    surname = fix_name_case(dm.group(2).replace("’", "'"))
                    return f"{surname}, {title}, {neutral_role}"
                return "separate opinion" if part.kind == "separate" else ""
            key = re.sub(r"\s+", " ", lm.group(1)).strip().lower()
            phrase = {
                "concurrence": "concurring",
                "concurrence in part": "concurring in part",
                "concurrence in part & dissent in part":
                    "concurring in part and dissenting in part",
                "concurrence in part and dissent in part":
                    "concurring in part and dissenting in part",
                "dissent": "dissenting",
                "separate opinion": "separate opinion",
            }.get(key) or re.sub(
                r"\bin (result|judgment)\b", r"in the \1",
                re.sub(r"^opinion |\s*opinion$", "", key))
            author = (lm.group(2) or "").strip()
            if not author:
                return ""
            if re.search(r"per\s+curiam", author, re.IGNORECASE):
                return f"per curiam, {phrase}"
            surname = fix_name_case(
                author.split(",")[0].split()[-1].replace("’", "'"))
            role = author.partition(",")[2]
            title = ("C.J." if re.match(r"\s*(?:Chief\b|C\.\s?J\.)", role,
                                        re.IGNORECASE)
                     else "P.J." if re.match(r"\s*(?:Presiding\b|P\.\s?J\.)",
                                             role, re.IGNORECASE)
                     else "J.")
            return f"{surname}, {title}, {phrase}"
        # The byline's own footnote mark goes before its closing colon:
        # "GRIFFITH, Circuit Judge, concurring in the judgment:[1]".
        phrase = re.sub(r"\s*\[[^\]]{1,6}\]$", "", t[m.start():].rstrip())
        # The judges joining it are no part of the writer's parenthetical
        # (rule 10.6.1), even where the byline names them after the role:
        # "FLAUM, Circuit Judge, concurring, joined by CUMMINGS, BAUER (in
        # No. 96-1361), …" is (Flaum, J., concurring).
        phrase = re.sub(r",?\s+(?:joined\s+by|with\s+whom|in\s+which)\b.*$",
                        "", phrase, flags=re.IGNORECASE | re.DOTALL)
        phrase = phrase.rstrip(" .:;")
        # A role the byline sets in parentheses closes them after it:
        # "ABRAHAMSON, J. (dissenting)." is (Abrahamson, J., dissenting).
        if phrase.count(")") > phrase.count("("):
            phrase = phrase[:phrase.rindex(")")].rstrip(" .:;,")
        head = t[: m.start()].strip().rstrip(", ")
        head = re.sub(r"^(?:MR\.|MRS\.|MS\.)\s+", "", head, flags=re.IGNORECASE)
        if statement:
            phrase = re.sub(r"^statement\s+", "", phrase, flags=re.IGNORECASE)
            # "Statement of JUSTICE SOTOMAYOR respecting …", "Statement of
            # Circuit Judge TATEL respecting …".
            sm = re.match(r"Statement\s+of\s+(?:(?:MR\.|MRS\.|MS\.)\s+)?"
                          r"(?:(Chief\s+)?(?:Circuit\s+|District\s+)?Judge\s+)?",
                          head, re.IGNORECASE)
            if sm and sm.group(0):
                head = head[sm.end():] + (", Chief Judge" if sm.group(1)
                                          else "")
        # Judges writing together, each named (rule 10.6.1): "WILKINSON and
        # AGEE, Circuit Judges, with whom NIEMEYER, Circuit Judge, joins,
        # dissenting" is (Wilkinson & Agee, JJ., dissenting); Dobbs's
        # "JUSTICE BREYER, JUSTICE SOTOMAYOR, and JUSTICE KAGAN, dissenting"
        # (Breyer, Sotomayor & Kagan, JJ., dissenting).
        writers = [(self._judge_surname(fix_name_case(n)), chief)
                   for n, chief in byline_writers(head)]
        if writers and all(n for n, _chief in writers):
            joint = joint_writers(writers)
            return (f"statement of {joint}, {phrase}" if statement
                    else f"{joint}, {phrase}")
        # The chief-justice test must look only at the author's own
        # designation — "JUSTICE THOMAS, with whom THE CHIEF JUSTICE and
        # JUSTICE ALITO join, dissenting" is Thomas, J., not C.J.
        segs = [s.strip() for s in head.split(",")]
        author_seg = segs[0]
        role_seg = segs[1] if len(segs) > 1 else ""
        is_chief = bool(
            re.match(r"(?:THE\s+)?CHIEF\s+JUSTICE\b", author_seg, re.IGNORECASE)
        ) or bool(
            re.fullmatch(
                r"(?:THE\s+)?(?:Chief\s+(?:Justice|Judge)|C\.\s?J\.)",
                role_seg,
                re.IGNORECASE,
            )
        )
        title = ("C.J." if is_chief
                 else "JJ." if re.fullmatch(r"JJ\.?", role_seg, re.IGNORECASE)
                 else "J.")
        name = re.sub(
            r"^(?:THE\s+)?(?:CHIEF\s+)?JUSTICE\s+", "", author_seg, flags=re.IGNORECASE
        ).strip()
        name = fix_name_case(name)
        name = self._judge_surname(name)
        if not name:
            return ""
        if statement:
            return f"statement of {name}, {title}, {phrase}"
        return f"{name}, {title}, {phrase}"

    def _judge_surname(self, name: str) -> str:
        """The name a judge is cited by, from the name a byline prints (cased
        already): the surname, or more where the bench needs it to tell
        judges apart (see the body)."""
        # A circuit byline may print the judge's full name ("TOBY HEYTENS,
        # Circuit Judge, …"); the writer parenthetical takes the surname
        # alone, while disambiguating initials ("R. Nelson") stay.  The
        # surname is the one the opinion's own bench and list of writings
        # give the judge, where they do: "KAREN LeCRAFT HENDERSON" sits as
        # Henderson.  Otherwise only a given name goes — "Yvonne Gonzalez
        # Rogers" is Gonzalez Rogers.
        tokens = name.split()
        known = self._judges_named()
        listed = next((" ".join(tokens[k:]) for k in range(1, len(tokens))
                       if " ".join(tokens[k:]).lower() in known), None)
        # A bench that names its judges by surname, and this one in full,
        # names the judge so to tell her from another of the name: the
        # Seventh Circuit's "DIANE P. WOOD" (Judge Harlington Wood sat on it
        # too), who is cited (Diane P. Wood, J., …).  A bench that prints
        # every name in full says nothing of the kind.
        # Not where it names her by surname too: Andrx Pharms., Inc. v.
        # Biovail Corp. Int'l, 256 F.3d 799 (D.C. Cir. 2001), sits "Before:
        # HENDERSON, RANDOLPH and GARLAND", its list of writings naming
        # "KAREN LeCRAFT HENDERSON" in full.
        surnamed = sum(1 for k in known if " " not in k)
        # A federal judge the opinion names no other way goes by the surname
        # the Federal Judicial Center records: "DIANA GRIBBON MOTZ" is Motz,
        # Gribbon her maiden name; "PEDRO A. DELGADO HERNÁNDEZ" is Delgado
        # Hernández, "AMY J. ST. EVE" St. Eve (see federal_judges).  Not a
        # lone initial before the surname, which tells two judges of the
        # name apart: "R. NELSON" is R. Nelson.
        federal = ("" if len(tokens) == 2 and re.fullmatch(r"[A-Z]\.",
                                                           tokens[0])
                   else federal_judges.surname(tokens))
        if (len(tokens) > 1 and name.lower() in known
                and surnamed > len(known) / 2
                and tokens[-1].lower() not in known):
            pass
        elif listed:
            name = listed
        elif federal:
            name = federal
        elif len(tokens) > 1 and (
                _judge_given_name(tokens[0])
                # An initial goes before a given name — "E. RILEY ANDERSON"
                # — but not alone before the surname, where it tells two
                # judges of the name apart: "R. NELSON" is R. Nelson.
                or (re.fullmatch(r"[A-Z]\.", tokens[0]) and len(tokens) > 2
                    and _judge_given_name(tokens[1]))):
            # The given names go, and the initials between them and the
            # surname: "ROSEMARY S. POOLER" is Pooler, not "S. Pooler"; "E.
            # RILEY ANDERSON" is Anderson.  A byline's given names are the
            # Census files' too: "MYRNA PÉREZ" is Pérez.
            k = 1
            while k < len(tokens) - 1 and (
                    re.fullmatch(r"[A-Z]\.", tokens[k])
                    or _judge_given_name(tokens[k])):
                k += 1
            name = " ".join(tokens[k:])
        # A surname of two letters keeps the byline's capitals through the
        # case fixing, which spares "IN" and "OF": "HO" is Ho.
        if re.fullmatch(r"[A-Z]{2}", name):
            name = name[0] + name[1].lower()
        return name

    def _majority_author(self, part) -> str:
        """Running-head label for the lead opinion: 'Blackmun, J.',
        'Sykes, C.J.', 'per curiam', or '' when no author is identified.
        Case-insensitive: Google Scholar renders many opinions' attribution
        lines in mixed case ('Justice Barrett delivered the opinion…').

        The line that says who delivered the opinion can come after a court's
        caption ("CHIEF JUSTICE BLACKLOCK delivered the opinion of the Court"
        is the ninth paragraph of CourtListener's text of Werner Enters., Inc.
        v. Blake, 719 S.W.3d 525); a court that names its writer only where
        the writer signs (Missouri's "Zel M. Fischer, Judge") is read there."""
        for k, b in enumerate(part.blocks[:12]):
            t = fix_title_comma(re.sub(r"\s+", " ", b.text()).strip())
            t = re.sub(r"^(?:\*\d+\s+)+", "", t)
            # The heading a state court sets before the byline: "OPINION
            # WILLIAM M. BARKER, J., delivered the opinion of the court".
            t = re.sub(r"^OPINION\s+(?=[A-Z])", "", t)
            if k < 3 and re.match(r"PER\s+CURIAM\b", t, re.IGNORECASE):
                return "per curiam"
            m = re.match(
                r"(?:(?:MR\.|MRS\.|MS\.)\s+)?(CHIEF\s+)?JUSTICE\s+([A-Z][\w.'’-]+)\s*,?\s+"
                r"(?:delivered|announced)",
                t, re.IGNORECASE,
            )
            if m:
                title = "C.J." if m.group(1) else "J."
                return f"{fix_name_case(m.group(2))}, {title}"
            # A state court's: "E. RILEY ANDERSON, J., delivered the opinion
            # of the court, in which …" (Tennessee).
            m = re.match(
                r"((?-i:[A-Z][\w.'’-]*(?:\s+[A-Z][\w.'’-]*){0,3}))\s*,\s*"
                r"(C\.\s?J\.|P\.\s?J\.|J\.|Chief\s+Justice|Justice)\s*,?\s+"
                r"(?:delivered|announced)\b",
                t, re.IGNORECASE,
            )
            if m:
                title = ("C.J." if re.match(r"C\.|Chief", m.group(2), re.IGNORECASE)
                         else "P.J." if m.group(2).upper().startswith("P")
                         else "J.")
                return (f"{self._judge_surname(fix_name_case(m.group(1)))}"
                        f", {title}")
            # The byline alone — or, as CourtListener's text of a Sixth
            # Circuit opinion runs it on, before the first sentence: "MURPHY,
            # Circuit Judge. The plaintiff in this case …".
            m = k < 3 and re.match(
                r"([A-Z][\w.'’ -]{0,40}?),\s*((?:Chief\s+)?(?:Senior\s+)?"
                r"(?:Circuit\s+|District\s+)?Judge)\s*(?:[.:;]?\s*$|[.:]\s+"
                r"(?=[A-Z“\"]))",
                t, re.IGNORECASE,
            )
            if m:
                title = ("C.J." if re.search(r"\bChief\b", m.group(2), re.IGNORECASE)
                         else "J.")
                name = fix_name_case(m.group(1).split(",")[0])
                return f"{self._judge_surname(name)}, {title}"
        signer = _writing_signed_by(part.blocks)
        if signer:
            name, _, title = signer.rpartition(", ")
            title = ("C.J." if re.match(r"Chief\b|C\.", title, re.IGNORECASE)
                     else "P.J." if re.match(r"Presiding\b|P\.", title,
                                             re.IGNORECASE)
                     else "J.")
            # A signature runs given names first: the surname is the last,
            # with any particle before it ("Willis Van Devanter").
            words = [w for w in fix_name_case(name).split()
                     if not re.fullmatch(r"(?:Jr|Sr|II|III|IV)\.?,?", w)]
            k = len(words) - 1
            while k > 0 and words[k - 1].lower() in (
                    "van", "von", "de", "del", "della", "der", "da", "di",
                    "du", "la", "le", "st.", "mac"):
                k -= 1
            return f"{' '.join(words[k:]).rstrip(',')}, {title}"
        return ""

    @staticmethod
    def _label_author(label: str) -> "tuple[str, str]":
        """The author a source's own label names — CourtListener's
        "Opinion (Kavanaugh)", static.case.law's "Opinion (KAREN NELSON
        MOORE, Circuit Judge)", "Opinion (Justice Thomas)", "(PER CURIAM.)"
        — as ``(name, title)``, or ``("", "")``."""
        m = re.search(r"\(([^()]+)\)\s*$", label or "")
        if not m:
            return "", ""
        inner = m.group(1).strip().rstrip(".")
        if re.fullmatch(r"per\s+curiam", inner, re.IGNORECASE):
            return "per curiam", ""
        jm = re.fullmatch(r"(?:(Chief\s+)?Justice\s+)(.+)", inner,
                          re.IGNORECASE)
        if jm:
            return jm.group(2).strip(), "C.J." if jm.group(1) else "J."
        name, _, role = inner.partition(",")
        role = role.strip()
        chief = bool(re.match(r"Chief\b", role, re.IGNORECASE)
                     or re.fullmatch(r"C\.\s?J", role, re.IGNORECASE))
        return name.strip(), "C.J." if chief else "J."

    def _refine_part_labels(self, parts: list) -> None:
        """Sharpen the lead opinion's label.  ``segment_blocks`` calls every
        lead opinion "Majority Opinion", but a lead opinion that stands alone
        — no concurrences and no dissents — is simply the "Opinion" (as it is
        for a one-judge district court).  A Supreme Court lead opinion that
        only announces the judgment is a "Plurality Opinion"; otherwise it is
        the "Majority Opinion".  Each type is then followed by its author, the
        way the concurrence and dissent headers already name theirs."""
        maj = next((p for p in parts if p.kind == "majority"), None)
        if maj is None or maj.label == "Order":
            return      # an order the court issued unsigned (segment_blocks)
        has_dissent = any(p.kind == "dissent" for p in parts)
        has_concurrence = any(p.kind == "concurrence" for p in parts)
        has_separate = any(p.kind == "separate" for p in parts)
        signal = self._writer_parenthetical(maj)  # "" | per curiam | plurality
        if signal.endswith(", in chambers"):
            # "Opinion in Chambers (Roberts, C.J.)", as the reports head it.
            maj.label = f"Opinion in Chambers ({signal[:-13]})"
            return
        if signal == "plurality opinion" and self._is_scotus:
            base = "Plurality Opinion"
        elif not has_dissent and not has_concurrence and not has_separate:
            base = "Opinion"
        else:
            base = "Majority Opinion"
        author = self._majority_author(maj)  # "Name, J." | "per curiam" | ""
        if not author:
            # No byline in the text: the author the source's own label names
            # (CourtListener's sub-opinions, static.case.law's opinions), as a
            # Scholar text's byline would give it — "KAREN NELSON MOORE,
            # Circuit Judge" is Moore, J.
            named, title = self._label_author(maj.label)
            if named == "per curiam":
                author = "per curiam"
            elif named:
                author = (f"{self._judge_surname(fix_name_case(named))}, "
                          f"{title}")
        if signal == "per curiam" or author == "per curiam":
            author = "Per Curiam"
        maj.label = f"{base} ({author})" if author else base

    def _title_citation(self) -> str:
        """The window-title citation: the case name followed by every parallel
        *printed* reporter cite (the chosen reporter first, then the parallels
        from the Scholar header and the CourtListener citation list), then the
        court-year parenthetical — e.g. "Roe v. Wade, 410 U.S. 113, 93 S. Ct.
        705, 35 L. Ed. 2d 147 (1973)".  Lexis/Westlaw and neutral (year-volume)
        cites are dropped (``is_paginable_cite``)."""
        edited = getattr(self, "_base_citation_override", "")
        if edited:
            return edited
        bb = self._bb
        name = bb.get("name", "")
        display_cite = bb.get("display_cite") or bb.get("cite", "")
        seen: set = set()
        cites: list[str] = []
        display_key = re.sub(r"\s+", "", display_cite).lower()
        display_component_keys = nominative_display_component_keys(display_cite)
        source_cites = ([display_cite] + list(self._header_cites)
                        + list((self._item or {}).get("citation", []) or []))
        for pos, c in enumerate(source_cites):
            c = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", "", str(c))).strip()
            if (not c or (pos and not is_paginable_cite(c))
                    or NONSTANDARD_CITE_RE.search(c)):
                continue
            # Re-space standard reporters ("S.Ct." -> "S. Ct."), but leave a
            # reporter with a parenthetical qualifier ("Media L. Rep. (BNA)")
            # alone — re-spacing would drop the parentheses.
            if "(" not in c:
                c = bluebook_reporter_spelling(
                    respace_reporter_in_cite(c),
                    str(bb.get("court_id") or (self._item or {}).get(
                        "court_id") or ""))
            key = re.sub(r"\s+", "", c).lower()
            identity_key = re.sub(r"[^a-z0-9]", "", c.lower())
            if pos and (key in display_key
                        or identity_key in display_component_keys):
                continue
            if key not in seen:
                seen.add(key)
                cites.append(c)
        # The chosen reporter stays first; order the parallels Bluebook-style
        # (major national reporters first), keeping ties in the order seen.
        if len(cites) > 1:
            tail = cites[1:]
            tail.sort(key=lambda c: next(
                (i for i, p in enumerate(TITLE_CITE_RANK) if p.search(f" {c} ")),
                len(TITLE_CITE_RANK),
            ))
            cites = [cites[0]] + tail
        paren = "" if bb.get("omit_parenthetical") else " ".join(
            p for p in (bb.get("court", ""), bb.get("year", "")) if p
        )
        if name and cites:
            title = f"{name}, {', '.join(cites)}"
        elif cites:
            title = ", ".join(cites)
        else:
            title = name
        if title and paren:
            title += f" ({paren})"
        return title

    def _enrich_citation(self) -> None:
        """Fill missing metadata and, narrowly, unresolved entity-name casing.

        When the opinion has already supplied both values, this method returns
        before consulting another source unless an organization-like caption
        token lacks reliable casing evidence in the opinion.  In that one case,
        static.case.law may donate capitalization for the identical word; it
        can never replace the opinion's caption.

        An ejectment party is the exception that does choose the name: which
        of the caption's forms the citing opinions use — "Murray's Lessee",
        "Den", "Den ex dem. Murray" — is asked of CourtListener (see
        case_name_usage), the adverse party staying as the caption gives it.
        """
        bb = self._bb
        if not bb.get("cite"):
            return
        need_year = not bb.get("year")
        # SCOTUS takes no court parenthetical; known Supreme Court status is
        # therefore a complete court value.  For every other jurisdiction, a
        # nonempty abbreviation parsed from the opinion is sufficient.
        need_court = (not self._is_scotus) and not bb.get("court")
        unresolved_case = tuple(bb.get("_caption_case_unresolved") or ())
        need_caption_case = bool(
            unresolved_case
            and not getattr(self, "_base_citation_override", "")
        )
        ejectment = bb.get("_ejectment")
        need_usage = bool(
            ejectment is not None
            and not getattr(self, "_base_citation_override", "")
        )
        # A year that may be the term's rather than the decision's (see
        # decision_year.term_year_uncertain).
        term_year = "" if need_year else str(bb.get("_term_year") or "")
        need_decision_year = bool(
            term_year and not getattr(self, "_base_citation_override", ""))
        if not (need_year or need_court or need_caption_case or need_usage
                or need_decision_year):
            return

        cite = bb["cite"]
        case_name = bb.get("name", "")
        item = dict(self._item)
        candidate_cites = [cite, *self._header_cites, *(item.get("citation") or [])]
        client = fetcher = None
        if need_year or need_court or need_usage or need_decision_year:
            try:
                if self._app is not None and self._app._token_var.get().strip():
                    client = self._app._get_client()
            except Exception:
                client = None
        if need_year:
            try:
                if self._app is not None and _SCHOLAR_AVAILABLE:
                    fetcher = self._app._get_scholar()
            except Exception:
                fetcher = None
        scholar_url = getattr(self, "_scholar_url", "") or ""

        def run() -> None:
            reference_name = (
                case_law_files.case_law_name_for_cites(candidate_cites)
                if need_caption_case else ""
            )
            # The year the page doesn't print ("71 U.S. 2 (____)"): Google
            # Scholar's results give it first, the byline of the very result
            # the text came from; then CourtListener's cluster (asked once,
            # for the court as well); then the Caselaw Access Project.
            year = (scholar_decision_year(
                fetcher, candidate_cites, case_name, scholar_url)
                if need_year else "")
            court_id = cl_year = ""
            if client is not None and (need_court or (need_year and not year)
                                       or need_decision_year):
                try:
                    court_id, cl_year = source_texts.cl_court_and_year(
                        client, cite, item, name=case_name,
                        exact_year=need_decision_year)
                    year = year or (cl_year if need_year else "")
                except Exception as exc:
                    print(f"[bb-enrich] CourtListener lookup failed: {exc}")
            if need_year and not year:
                year = source_texts.case_law_decision_year(candidate_cites)
            if need_decision_year:
                # The year the case was decided, where the page's may be
                # its term's: first as the deciding court's own later
                # opinions cite it, then CourtListener's date, then the
                # Caselaw Access Project's (to the day only: its month-only
                # dates are the term's).  Each only if it is the page's
                # year or the next.
                own_court = (SCOTUS_COURT_ID if self._is_scotus
                             else str(bb.get("court_id") or ""))
                found, counts = (us_reports_cites.citing_decision_year(
                    client, cite, item, case_name, term_year, own_court)
                    if client is not None else ("", {}))
                source = "citing" if found else ""
                if not found and decision_year.plausible_year(term_year,
                                                              cl_year):
                    found, source = cl_year, "courtlistener"
                if not found:
                    cap_year = source_texts.case_law_decision_year(
                        candidate_cites,
                        full_date=True)
                    if decision_year.plausible_year(term_year, cap_year):
                        found, source = cap_year, "caselaw"
                if found:
                    print(f"[decision-year] {cite}: {term_year} -> {found} "
                          f"({source})")
                    decision_year.remember_year(cite, found, source,
                                                counts=counts)
                    year = found
            new_court = bb.get("court", "")
            if need_court and court_id:
                new_court = court_for_paren(
                    cite, court_id.strip().lower(), new_court
                )
            new_year = year or bb.get("year", "")
            new_name = bb.get("name", "")
            if need_usage and client is not None:
                form = ejectment_usage_form(
                    client, cite, item, ejectment, case_name)
                if form:
                    new_name = ejectment.names.get(form, new_name)
            if reference_name:
                new_name = apply_caption_case_reference(
                    new_name, reference_name, unresolved_case
                )
            if (new_court != bb.get("court", "")
                    or new_year != bb.get("year", "")
                    or new_name != bb.get("name", "")):
                # The court's id goes with its abbreviation, where one was
                # learned: a title cited to another reporter re-derives the
                # court from it (see _with_citation_facts).
                learned = (court_id,) if need_court and court_id else ()
                self._post(
                    self._apply_enriched_citation, new_court, new_year,
                    new_name, *learned,
                )

        threading.Thread(target=run, daemon=True).start()

    def _apply_enriched_citation(
        self, court: str, year: str, name: str = "", court_id: str = ""
    ) -> None:
        old_history_key = self._history_key()
        if court_id:
            court_id = court_id.strip().lower()
            # Abbreviated for the reporter cited now, which is not the one
            # asked about if the text on screen changed source meanwhile
            # (see _cite_to_text_on_screen): "(N.C. 1935)" after 177 S.E.
            # 796, where 207 N.C. 545 needed none.
            court = court_for_paren(self._bb.get("cite", ""), court_id, court)
            self._bb["court_id"] = court_id
        self._bb["court"] = court
        self._bb["year"] = year
        # A user edit always wins, including over a metadata request that began
        # before the edit dialog was saved.
        if name and not getattr(self, "_base_citation_override", ""):
            self._bb["name"] = name
        self._retitle_for_citation(old_history_key)

    def _retitle_for_citation(self, old_history_key: str) -> None:
        """Name the window by the citation as it now stands, and tell the
        windows named after this case's scan that it has changed."""
        try:
            title = self._title_citation()
            if title and self._win.winfo_exists():
                self._win.title(title)
                # Keep the History dropdown's label in step with the
                # citation (court/year, reporter), without re-promoting it.
                app = self._app
                if app is not None and hasattr(app, "retitle_case_view"):
                    app.retitle_case_view(old_history_key, title)
        except tk.TclError:
            pass
        self._citation_changed()

    def _cited_copy(self) -> Optional[list]:
        """The copy of the opinion the citation was last read from: the
        one the window opened on, until another took its place."""
        return getattr(self, "_bb_blocks", getattr(self, "_blocks", None))

    def _blocks_for(self, mode: str) -> Optional[list]:
        """The blocks *mode*'s copy of the opinion is rendered from: Google
        Scholar's, or the other source's (CourtListener's, static.case.law's)
        — None for a copy held only as plain text."""
        if mode == "scholar":
            return getattr(self, "_blocks", None)
        if mode == "courtlistener":
            return getattr(self, "_cl_blocks", None)
        return None

    def _copy_reading(self, blocks: list) -> Optional[dict]:
        """The citation's parts as *blocks* — a copy of the opinion other
        than the one the citation was read from — give them, where the copy
        has star pages and they follow one of the case's reporters.  None
        otherwise: a copy without pages of its own says nothing about which
        reporter to cite.  Read once for each copy — and a copy the citation
        was read from before another took its place keeps that citation
        (see _cite_to_text_on_screen), pages or none."""
        known = getattr(self, "_copy_cites", None)
        if known is None:
            known = self._copy_cites = []
        for held, reading in known:
            if held is blocks:
                return reading
        first_star: Optional[int] = None
        for b in blocks:
            for s in getattr(b, "spans", None) or ():
                if s.pagenum:
                    m = re.search(r"\d+", s.text)
                    if m:
                        first_star = int(m.group(0))
                        break
            if first_star is not None:
                break
        if first_star is None:
            return None
        reading = self._compute_bluebook_parts(blocks)
        # Without a cite the stars fall just past, the reading fell back on
        # the header's or the case's first cite — a guess, not the pages.
        m = CITE_PARSE_RE.match(reading.get("cite") or "")
        if not (m and 0 <= first_star - int(m.group(3)) <= 400):
            reading = None
        known.append((blocks, reading))
        return reading

    def _native_cite_for(self, mode: str) -> str:
        """The reporter cite whose pages *mode*'s copy of the opinion gives,
        which its alignment with a scan is built against (see
        opinion_location): two copies of one case can follow two reporters —
        Google Scholar's the Atlantic Reporter, CourtListener's the New
        Jersey Reports.  The citation's own for the copy it was read from,
        and for one whose pages say no other."""
        cite = (getattr(self, "_bb", None) or {}).get("cite", "")
        blocks = self._blocks_for(mode)
        if not blocks or blocks is self._cited_copy():
            return cite
        reading = self._copy_reading(blocks)
        return reading["cite"] if reading else cite

    def _cite_to_text_on_screen(self) -> None:
        """Cite the case to the reporter whose pages the text on screen gives.

        The citation is read off the copy of the opinion the window opened
        on.  Another source's copy can take its place — Google Scholar's,
        come after CourtListener's or static.case.law's went up (the reload
        button, the Scholar switch), or the other way back — and its star
        pages may follow another reporter: Scholar's the Atlantic Reporter's
        where CourtListener's followed the New Jersey Reports.  A pin read
        off those pages belongs to that reporter, so the window's title and
        the citation copied with a passage go over to it, with what goes with
        a reporter: the court the date parenthetical names (rule 10.4),
        paragraph pins, a Federal Cases number.  What was worked out about
        the case itself stays — its name, its year, the court looked up since
        (see _enrich_citation) — and so does a citation the reader edited,
        which is their word on how the case is cited.  A copy without star
        pages leaves the citation as it is."""
        blocks = self._blocks_for(self._mode)
        if not blocks or blocks is self._cited_copy():
            return
        reading = self._copy_reading(blocks)
        if reading is None:
            return
        # The copy going off screen keeps the citation it was read for: shown
        # again, it is cited as it was — even one that had no pages to say.
        outgoing = self._cited_copy()
        known = self._copy_cites
        if outgoing and not any(held is outgoing for held, _r in known):
            known.append((outgoing, dict(
                self._bb, _header_cites=list(self._header_cites))))
        self._bb_blocks = blocks
        # Every parallel cite either copy prints, for the title's parallels,
        # the PDF lookups, and the keys an edited citation is saved under.
        known = list(self._header_cites)
        seen = {re.sub(r"\s+", "", c).lower() for c in known}
        for c in reading.get("_header_cites") or ():
            key = re.sub(r"\s+", "", c).lower()
            if key not in seen:
                seen.add(key)
                known.append(c)
        self._header_cites = known
        bb = self._bb
        if (reading.get("cite", ""), reading.get("display_cite", "")) == (
                bb.get("cite", ""), bb.get("display_cite", "")):
            return
        old_history_key = self._history_key()
        # Changed in place: a lookup still running for the citation (see
        # _enrich_citation) lands on it all the same.
        for key in ("cite", "display_cite", "omit_parenthetical", "pin_kind",
                    "fedcas_no", "docket_cite", "docket_paren"):
            bb[key] = reading.get(key, "")
        court_id = str(reading.get("court_id") or bb.get("court_id") or "")
        if court_id:
            bb["court"] = court_for_paren(
                bb["display_cite"] or bb["cite"], court_id,
                str(self._item.get("court") or court_id).strip())
            bb["court_id"] = court_id
        elif reading.get("court"):
            bb["court"] = reading["court"]
        if not bb.get("year") and reading.get("year"):
            bb["year"] = reading["year"]
            bb["_term_year"] = reading.get("_term_year", "")
        keys = list(getattr(self, "_citation_override_keys", ()) or ())
        for key in citation_identity_keys(
                self._item, bb["cite"], self._header_cites,
                getattr(self, "_scholar_url", "")):
            if key not in keys:
                keys.append(key)
        self._citation_override_keys = keys
        if not getattr(self, "_base_citation_override", ""):
            self._base_citation_override = find_override(
                load_config().get("citation_overrides", {}), keys)
        print(f"[bb] cited to {bb['cite']}, whose pages the text on screen "
              f"gives")
        self._retitle_for_citation(old_history_key)

    def _citation_changed(self) -> None:
        """Say the citation has changed to the windows that name themselves
        after this case's scan — this window's own scan viewer, and the
        viewer this opinion is built into — so their titles agree with the
        citation Copy with citation gives (see _with_citation_facts)."""
        self._retitle_pdf_float()
        host = self._win
        if isinstance(host, EmbeddedCaseHost):
            host.citation_changed()

    def _citation_name(self) -> str:
        """The party-name prefix of the Bluebook citation — the portion set
        in italics (Bluebook rule 2/10).  For a manually edited citation the
        name is parsed from the override, which can differ from the stored
        caption; otherwise it is the case name."""
        edited = getattr(self, "_base_citation_override", "")
        if edited:
            _plain, name = format_edited_citation(edited, None, ())
            return name.replace("'", "’")
        return (self._bb["name"] or "").replace("'", "’")

    @staticmethod
    def _citation_rtf(
        name: str, rest: str, inline: bool,
        explanatory_rtf: str = "", history: str = "", end: str = ".",
    ) -> str:
        """The RTF for a citation, as its own paragraph or run on from the
        text.  ``inline`` is the quotation style: the citation follows the
        closing quote after a single space, the way a brief sets it.
        ``explanatory_rtf`` (already RTF) is set in a parenthetical after
        ``rest`` and before ``history``, which closes the citation, and
        ``end`` after that: "" for one a sentence goes on around."""
        italic = "{\\i " + rtf_escape(name) + "}" if name else ""
        body = italic + rtf_escape(rest)
        if explanatory_rtf:
            body += (" (" if body else "(") + explanatory_rtf + ")"
        body += rtf_escape(history + end)
        if inline:
            return " " + body
        return "\\par\\pard\\sa120 " + body + "\\par\n"

    def _bluebook_citation(
        self, pin: Optional[str], writer: str = "",
        extra_parens: tuple[str, ...] = (),
        inline: bool = False,
        cite_override: str = "",
        explanatory: tuple[str, str] = ("", ""),
        textual: bool = False,
    ) -> tuple[str, str]:
        """Return (plain, rtf-fragment) forms of the Bluebook citation.
        The writer parenthetical and `extra_parens` — e.g. "footnote
        omitted" (Bluebook rule 5.2(d)) — follow the date in rule 1.5(b)'s
        order, among any parentheticals an edited citation has of its own.
        ``explanatory`` is an explanatory parenthetical's contents as
        (plain, rtf), set after all of them and before any subsequent
        history.  ``inline`` runs the citation on from the quotation instead
        of giving it a paragraph of its own.  ``textual`` gives the case
        the name a textual sentence gives it (see _text_case_name), and no
        closing period: the sentence goes on around it."""
        # An opinion in chambers is cited so from anywhere in it — its
        # caption and syllabus too (see _in_chambers).
        writer = writer or self._in_chambers()
        edited = getattr(self, "_base_citation_override", "")
        if edited:
            name, rest, history = edited_citation_parts(
                edited, pin, (writer, *extra_parens))
        else:
            bb = self._bb
            name = self._text_case_name() if textual else bb["name"]
            cite = cite_override or bb.get("display_cite") or bb["cite"]
            court, year = bb["court"], bb["year"]
            if not cite and bb.get("docket_cite"):
                # Not reported yet: docket number and exact date (rule
                # 10.8.1(b)).
                cite, court, year = bb["docket_cite"], bb["docket_paren"], ""
            rest = ""
            if cite:
                if pin and bb.get("pin_kind") == "paragraph" and ", " in cite:
                    first, parallels = cite.split(", ", 1)
                    rest = f", {first}, {pin}, {parallels}"
                else:
                    # A pin on the case's first page repeats it (rule
                    # 3.2(a)): "104 U.S. 203, 203 (1957)".
                    rest = f", {cite}"
                    if pin:
                        rest += f", {pin}"
            paren_inner = "" if bb.get("omit_parenthetical") else " ".join(
                p for p in (court, year) if p
            )
            if paren_inner:
                rest += f" ({paren_inner})"
            if bb.get("fedcas_no") and FED_CAS_CITE_RE.search(cite or ""):
                # The Federal Cases number (table T1), after the date.
                rest += f" (No. {fed_cas.bluebook_number(bb['fedcas_no'])})"
            en_banc = "en banc" if self._decided_en_banc() else ""
            rest += join_parentheticals((en_banc, writer, *extra_parens))
            history = ""
        # Bluebook abbreviations ("Ass'n", "Int'l", "Dep't", "F. App'x"),
        # possessives, and names like O'Connor take a typographic apostrophe
        # (right single quotation mark) when copied or exported.  Not the
        # explanatory parenthetical's: a quotation keeps its own characters.
        name = name.replace("'", "’")
        rest = rest.replace("'", "’")
        history = history.replace("'", "’")
        if not name:
            rest = rest.lstrip(", ")
        explanatory_plain, explanatory_rtf = explanatory
        if explanatory_plain:
            explanatory_plain = (
                f" ({explanatory_plain})" if name or rest
                else f"({explanatory_plain})")
        end = "" if textual else "."
        plain = f"{name}{rest}{explanatory_plain}{history}{end}"
        return plain, self._citation_rtf(
            name, rest, inline, explanatory_rtf, history, end)

    def _text_case_name(self) -> str:
        """The case's name as a textual sentence gives it (rule 10.2.1(c)):
        the citation's name, but with only widely known acronyms and eight
        words abbreviated — "Guaranty Trust Co. v. York", not "Guar. Tr.
        Co. v. York".  Read from the caption's own words, not undone from
        the citation's abbreviations, which cannot all be read back ("Tr."
        is Trust or Trustee); the citation settled the rest — which case of
        a group, which form of an ejectment party, a word's capitals."""
        bb = self._bb
        cited = bb.get("name", "")
        caption = bb.get("_caption_name") or ""
        if not caption:
            return cited
        cites = (bb.get("cite", ""), *getattr(self, "_header_cites", ()),
                 *(self._item.get("citation") or []))
        group = group_case_name(*cites)
        if group:
            return group
        court_state = bb.get("_court_state", "")
        body = _scholar_body_text(self._blocks)
        name = abbreviate_case_name(caption, court_state=court_state,
                                    body_text=body, textual=True)
        # The ejectment party in the form the citation has settled on.
        forms = ejectment_case_names(caption, court_state=court_state,
                                     body_text=body)
        if forms is not None:
            form = next((f for f, n in forms.names.items() if n == cited),
                        None)
            if form is not None:
                name = ejectment_case_names(
                    caption, court_state=court_state, body_text=body,
                    textual=True).names.get(form, name)
        name = settled_case_name(name, *cites) or name
        # A word's capitals as the citation has them ("NBCUniversal").
        cased = {w.lower(): w for w in re.findall(r"[\w'’.&-]+", cited)}
        return re.sub(r"[\w'’.&-]+",
                      lambda m: cased.get(m.group(0).lower(), m.group(0)),
                      name)

    @staticmethod
    def _page_num_from(s: str) -> Optional[int]:
        m = re.search(r"\d+", s)
        return int(m.group(0)) if m else None

    def _pin_for_range(self, start: str, end: str) -> Optional[str]:
        """Pinpoint page(s) for the text between *start* and *end*, derived
        from the star-pagination markers (Bluebook-style range, e.g. 120-21)."""
        txt = self._text
        if self._bb.get("pin_kind") == "paragraph":
            # Public-domain opinions print paragraph markers in the text.
            # Use those markers and never silently substitute a reporter page
            # for a jurisdiction that requires paragraph pinpoints.
            marker_re = re.compile(r"(?:¶\s*|\[\s*¶\s*)(\d{1,5})\s*\]?")
            before = txt.get("1.0", start)
            selected = txt.get(start, end)
            prior = list(marker_re.finditer(before))
            through = list(marker_re.finditer(before + selected))
            if not through:
                return None
            first = int((prior[-1] if prior else through[0]).group(1))
            last = int(through[-1].group(1))
            if last <= first:
                return f"¶ {first}"
            return f"¶¶ {first}–{last}"
        start_page: Optional[int] = None
        prev = txt.tag_prevrange("pagenum", start)
        if prev:
            start_page = self._page_num_from(txt.get(*prev))
        else:
            # No star marker on screen before the selection: in a part view
            # use the page in effect where the part begins; otherwise the
            # text sits on the cite's first page.
            if self._current_part is not None and self._part_start_pages:
                start_page = self._part_start_pages[self._current_part]
            if start_page is None:
                start_page = self._first_page_cited()
        if start_page is None:
            return None
        end_page = start_page
        idx = start
        while True:
            rng = txt.tag_nextrange("pagenum", idx, end)
            if not rng:
                break
            p = self._page_num_from(txt.get(*rng))
            if p is not None:
                end_page = p
            idx = rng[1]
        if end_page <= start_page:
            return str(start_page)
        sa, sb = str(start_page), str(end_page)
        if len(sa) == len(sb) and len(sa) > 2 and sa[:-2] == sb[:-2]:
            sb = sb[-2:]  # Bluebook: drop repetitious digits, keep last two
        return f"{sa}-{sb}"

    def _first_page_cited(self) -> Optional[int]:
        """The first page of the report the citation names — the page a pin
        falls back on where no star page comes before the passage.

        The citation's own form, which can name another report than the one
        its pages are counted in: a copy without star pages is cited to the
        official reports its header prints, though read against the regional
        one (see _compute_bluebook_parts) — and a pin to 519 A.2d 820's first
        page after "105 N.J. 95" cites a page of another book.  A citation of
        several reports at once (Wisconsin's public-domain form) leaves that
        to the one its pages are counted in."""
        bb = self._bb
        for cite in (bb.get("display_cite") or "", bb.get("cite") or ""):
            m = CITE_PARSE_RE.match(cite) if "," not in cite else None
            if m:
                return int(m.group(3))
        return None

    @staticmethod
    def _format_note_numbers(nums: list[str]) -> str:
        """Bluebook note pins: n.4 / nn.4-5 (consecutive) / nn.4 & 6."""
        runs: list[list[str]] = []
        for n in nums:
            if (
                runs
                and n.isdigit()
                and runs[-1][-1].isdigit()
                and int(n) == int(runs[-1][-1]) + 1
            ):
                runs[-1].append(n)
            else:
                runs.append([n])
        parts = [f"{r[0]}-{r[-1]}" if len(r) > 1 else r[0] for r in runs]
        prefix = "nn." if len(nums) > 1 else "n."
        return prefix + " & ".join(parts)

    def _pin_with_footnotes(
        self, start: str, end: str, mapped_us: bool = False,
    ) -> Optional[str]:
        """
        Pinpoint for the selection, footnote-aware (Bluebook rule 3.2(b)):
        material in a footnote cites as "page n.N"; several notes as
        "nn.4-5" / "nn.4 & 6"; text plus a note on the same page as
        "page & n.N".
        """
        txt = self._text
        regions = [
            r for r in self._fn_regions
            if txt.compare(r[0], "<", end) and txt.compare(r[1], ">", start)
        ]
        if not regions:
            return (
                self._mapped_pin_for_range(start, end)
                if mapped_us else self._pin_for_range(start, end)
            )

        fallback_page: Optional[int] = None
        if mapped_us:
            m = CITE_PARSE_RE.match(self._mapped_copy_cite)
            if m:
                fallback_page = int(m.group(3))
        else:
            fallback_page = self._first_page_cited()

        # Group selected notes by the page they're cited on (document order)
        page_groups: dict[Optional[int], list[str]] = {}
        for region_start, _re, num, page in regions:
            if mapped_us:
                fid = getattr(self, "_fn_region_fids", {}).get(region_start)
                page = self._mapped_us_note_pages.get(fid) if fid else None
            page_groups.setdefault(page, []).append(num)
        note_strs = []
        for page, nums in page_groups.items():
            p = page if page is not None else fallback_page
            s = self._format_note_numbers(nums)
            note_strs.append(f"{p} {s}" if p is not None else s)
        notes = ", ".join(note_strs)

        # Does the selection also cover opinion text before the notes?
        first_rs = regions[0][0]
        text_before = (
            txt.compare(start, "<", first_rs)
            and txt.get(start, first_rs).strip() != ""
        )
        if not text_before:
            return notes
        text_pin = (
            self._mapped_pin_for_range(start, first_rs)
            if mapped_us else self._pin_for_range(start, first_rs)
        )
        if text_pin is None:
            return notes
        if len(page_groups) == 1:
            (page, nums), = page_groups.items()
            p = page if page is not None else fallback_page
            if p is not None and text_pin == str(p):
                return f"{text_pin} & {self._format_note_numbers(nums)}"
        return f"{text_pin}, {notes}"

    # ------------------------------------------------------------------
    # Actions
    # ------------------------------------------------------------------

    def copy_mode(self) -> str:
        """The copy style in force — see :data:`COPY_MODES`."""
        try:
            mode = self._copy_mode_var.get()
        except (AttributeError, tk.TclError):
            return DEFAULT_COPY_MODE
        return mode if mode in COPY_MODES else DEFAULT_COPY_MODE

    def on_copy_mode_chosen(self) -> None:
        """A Copy-menu item was picked: remember the style for next session,
        and, when there is a selection, copy it that way straight away — the
        reader chose the style in order to use it."""
        save_copy_mode(self.copy_mode())
        try:
            self._text.index("sel.first")
        except tk.TclError:
            return  # nothing selected; the choice was a preference only
        self._copy_formatted()

    def _cycle_copy_mode(self, _event=None):
        """Advance to the next Ctrl-C style and briefly identify it."""
        if widget_accepts_typing(self._focused_widget()):
            return None
        current = self.copy_mode()
        mode = next_copy_mode(current)
        self._copy_mode_var.set(mode)
        save_copy_mode(mode)
        label = dict(COPY_MODE_LABELS).get(mode, mode)
        prior = self._status_var.get()
        message = f"Copy mode: {label}"
        self._status_var.set(message)

        def restore() -> None:
            try:
                if self._status_var.get() == message:
                    self._status_var.set(prior)
            except tk.TclError:
                pass

        self._win.after(1800, restore)
        return "break"

    def _copy_citation_to_clipboard(self) -> None:
        """Copy only this case's Bluebook citation, independent of selection."""
        plain, fragment = self._bluebook_citation(None, inline=True)
        if not plain:
            self._status_var.set("No case citation is available to copy.")
            return
        fragment = fragment[1:] if fragment.startswith(" ") else fragment
        rtf = rtf_output.rtf_document("\\pard\\sa120 " + fragment + "\\par\n")
        how = rtf_output.copy_rich_clipboard(
            self._win, rtf, plain
        )
        self._status_var.set(f"Copied the case citation as {how}.")
        self._copy_preview.show(
            rtf, self._copy_preview_caption(how, "Case citation"))

    def _copy_text_citation_to_clipboard(self) -> None:
        """Copy this case's citation as a textual sentence sets it — the
        name with only "&", "Ass'n", "Bros.", "Co.", "Corp.", "Inc.",
        "Ltd.", "No." and well-known acronyms abbreviated (rule 10.2.1(c)),
        and no closing period — independent of selection."""
        plain, fragment = self._bluebook_citation(
            None, inline=True, textual=True)
        if not plain:
            self._status_var.set("No case citation is available to copy.")
            return
        fragment = fragment[1:] if fragment.startswith(" ") else fragment
        rtf = rtf_output.rtf_document("\\pard\\sa120 " + fragment + "\\par\n")
        how = rtf_output.copy_rich_clipboard(self._win, rtf, plain)
        self._status_var.set(f"Copied the case citation for use in text as "
                             f"{how}.")
        self._copy_preview.show(
            rtf, self._copy_preview_caption(how, "Case citation for text"))

    def _copy_preview_caption(self, how: str, label: str = "") -> str:
        """The preview's one-line heading: which copy style produced it, and
        a word of warning when the clipboard could only take plain text — the
        formatting on show below would not survive that paste."""
        label = label or dict(COPY_MODE_LABELS).get(
            self.copy_mode(), "Copied")
        return label if how.startswith("formatted") else f"{label} · plain text only"

    def _copy_formatted(self) -> None:
        txt = self._text
        try:
            start, end = txt.index("sel.first"), txt.index("sel.last")
            selected = True
        except tk.TclError:
            start, end = "1.0", "end-1c"
            selected = False
        # The Copy menu styles: the selection alone, the selection with the
        # citation under it, a brief-ready quotation, or a parenthetical quote.
        mode = self.copy_mode()
        quote = mode == "quote"
        parenthetical = mode == "parenthetical"
        with_cite = mode in ("cite", "quote", "parenthetical")
        plain_cite, rtf_cite = "", ""
        omit_tags: set[str] = set()
        n_omitted = 0
        if with_cite and selected:
            # Footnote references inside the copied body text: a quote-ready
            # copy drops the marker and says so in the citation ("(footnote
            # omitted)") — unless the note's own text is inside the selection
            # (then it is being copied, not omitted).
            omit_tags, n_omitted = self._omitted_footnote_tags(start, end)
        if with_cite:
            # The appended citation already carries the reporter-page pin.
            # Keeping inline ``*123`` markers in the quotation duplicates that
            # pagination and interrupts the copied prose.  A copy without a
            # citation deliberately retains the markers.
            omit_tags.add("pagenum")
        body = rtf_output.dump_to_rtf(txt, start, end, fn_links=self._fn_link_map(),
                                      omit_tags=omit_tags)
        plain = rtf_output.plain_without_layout_chars(txt, start, end,
                                                      omit_tags=omit_tags).strip()
        if with_cite:
            # Pin cites and the writer parenthetical apply whenever the opinion
            # on screen actually carries reporter page markers — the Google
            # Scholar view and any CourtListener opinion assembled with page
            # numbers (REST API included) — regardless of how the window was
            # opened.  Check the live text, not a flag fixed at open time (which
            # goes stale across a source toggle or a late Scholar match).
            scholar_like = (
                self._mode == "scholar" or bool(self._text.tag_ranges("pagenum"))
            )
            mapped_us = bool(
                getattr(self, "_mapped_copy_cite", "")
                and getattr(self, "_active_text_location_map", None) is not None
                and self._mapped_copy_is_us(self._active_text_location_map)
            )
            pin = (
                self._pin_with_footnotes(
                    start, end, mapped_us=mapped_us
                )
                if (selected and (scholar_like or mapped_us))
                else None
            )
            # The writer parenthetical ("Brandeis, J., dissenting") applies in
            # every parts-aware view — the CourtListener sub-opinion view knows
            # each part's type and author even without star pagination.
            writer = ""
            parts = getattr(self, "_rendered_parts", None) or self._parts
            if parts:
                pi = self._current_part
                if pi is None and selected:
                    for rs, rend, p in self._part_region_indices():
                        if txt.compare(start, ">=", rs) and txt.compare(start, "<", rend):
                            pi = p
                            break
                if pi is not None and pi < len(parts):
                    writer = self._writer_parenthetical(parts[pi])
            extras: tuple[str, ...] = ()
            if n_omitted:
                extras = ("footnote omitted" if n_omitted == 1
                          else "footnotes omitted",)
            explanatory = ("", "")
            if parenthetical:
                # The quotation is the citation's explanatory parenthetical,
                # last of its parentheticals (after the writer's) and ahead
                # of any subsequent history; a note about the quotation —
                # "(footnote omitted)" — nests inside it (Bluebook rule
                # 1.5(b)) rather than following the case.
                explanatory = (parenthetical_plain(plain, extras),
                               parenthetical_rtf(body, extras))
                extras = ()
            plain_cite, rtf_cite = self._bluebook_citation(
                pin, writer, extras, inline=(quote or parenthetical),
                cite_override=self._mapped_copy_cite if mapped_us else "",
                explanatory=explanatory,
            )
        if parenthetical:
            plain = plain_cite
            cite = rtf_cite[1:] if rtf_cite.startswith(" ") else rtf_cite
            rtf = rtf_output.rtf_document(cite + "\\par\n")
        elif quote:
            # A quotation: the passage's own quotation marks drop a level, the
            # whole thing goes inside double quotes, and the citation follows
            # the closing quote after one space.  The flip runs first, so the
            # quotes added here are not themselves demoted.
            body = flip_rtf_quotes(body)
            plain = QUOTE_OPEN + flip_quotes(plain) + QUOTE_CLOSE
            if plain_cite:
                plain += " " + plain_cite
            # The closing quote and the citation belong to the passage's last
            # paragraph, so they go before the break the dump ends on.
            closing = rtf_escape(QUOTE_CLOSE) + rtf_cite
            tail = "\\par\n"
            if body.endswith(tail):
                body = body[:-len(tail)] + closing + tail
            else:
                body += closing
            body = rtf_escape(QUOTE_OPEN) + body
            rtf = rtf_output.rtf_document(body)
        else:
            rtf = rtf_output.rtf_document(body + rtf_cite)
            if plain_cite:
                plain += "\n\n" + plain_cite + "\n"
        how = rtf_output.copy_rich_clipboard(self._win, rtf, plain)
        what = "selection" if selected else "full text"
        styled = {"plain": ".", "cite": "; citation appended.",
                  "quote": "; quoted with citation.",
                  "parenthetical": "; copied as a parenthetical quote."}[mode]
        self._status_var.set(f"Copied {what} as {how}{styled}")
        self._copy_preview.show(rtf, self._copy_preview_caption(how))

    def _fn_link_map(self) -> dict[str, tuple[str, str]]:
        """Link tags that anchor footnote jumps, for RTF bookmarks."""
        return {t: a for t, a in self._link_actions.items()
                if a[0] in ("fnref", "fndef")}

    # Footnote bookkeeping has to survive justification.  Padding spaces and
    # soft hyphens are inserted into the text every time the window is resized,
    # which shifts every character index recorded after them — so a position
    # noted while rendering points somewhere else by the time it is used.  Tags
    # and marks both move with the characters around them, and are used instead:
    # a marker's own link tag locates it, and a note's extent is bracketed by a
    # pair of marks.

    def _fn_region_mark(self, side: str, index: str) -> str:
        """A uniquely named mark at *index* bracketing a footnote's text.

        Both marks use left gravity.  In particular, a finished note's end
        sits at ``end-1c``, the same boundary where the full-opinion renderer
        appends the next part.  Right gravity there would make the note grow
        across the following concurrence or dissent.  Reflow edits within the
        note still move the marks with their surrounding text.
        """
        name = f"__fnreg_{side}_{self._fn_mark_seq}"
        self._fn_mark_seq += 1
        txt = self._text
        try:
            txt.mark_set(name, index)
            txt.mark_gravity(name, "left")
        except tk.TclError:
            return index  # marks unavailable — the raw index is still better
        return name

    def _reset_fn_regions(self) -> None:
        """Drop the recorded notes and the marks bracketing them, before a
        re-render lays the text out again."""
        txt = getattr(self, "_text", None)
        for region in getattr(self, "_fn_regions", []) or []:
            for name in region[:2]:
                if isinstance(name, str) and name.startswith("__fnreg_"):
                    try:
                        txt.mark_unset(name)
                    except (AttributeError, tk.TclError):
                        pass
        self._fn_regions = []
        self._fn_region_fids = {}

    def _fn_marker_pos(self, side: str, fid: str) -> Optional[str]:
        """Where a footnote's marker sits now: the in-text reference
        (``side="fnref"``) or the number heading its note (``"fndef"``).

        Read from the marker's own link tag, which Tk keeps on the same
        characters however the text is re-laid-out, rather than from the index
        recorded when it was rendered."""
        txt = self._text
        for tag, (tag_side, tag_fid) in self._fn_link_map().items():
            if tag_side != side or tag_fid != fid:
                continue
            try:
                ranges = txt.tag_ranges(tag)
            except tk.TclError:
                continue
            if ranges:
                return str(ranges[0])
        # Never rendered as a link: fall back to the recorded index.
        stored = self._fn_ref_pos if side == "fnref" else self._fn_def_pos
        return stored.get(fid)

    def _omitted_footnote_tags(self, start: str, end: str) -> tuple[set[str], int]:
        """Footnote-reference marker tags inside [start, end) whose notes a
        quote-ready copy omits, with the count of distinct omitted notes.
        A reference is omitted unless its note's body is also selected (the
        note is then being copied along, not dropped); markers inside a
        footnote body (a note citing another note) are left alone."""
        txt = self._text
        fn_regions = getattr(self, "_fn_regions", []) or []
        omit: set[str] = set()
        fids: set[str] = set()
        for tag, (side, fid) in self._fn_link_map().items():
            if side != "fnref":
                continue
            ranges = txt.tag_ranges(tag)
            for i in range(0, len(ranges), 2):
                rs, rend = str(ranges[i]), str(ranges[i + 1])
                if not (txt.compare(rs, "<", end)
                        and txt.compare(rend, ">", start)):
                    continue
                if any(txt.compare(rs, ">=", fr[0])
                       and txt.compare(rs, "<", fr[1]) for fr in fn_regions):
                    continue  # marker sits inside a note body
                body_pos = self._fn_marker_pos("fndef", fid)
                if body_pos and txt.compare(body_pos, ">=", start) \
                        and txt.compare(body_pos, "<", end):
                    continue  # the note itself is selected too
                omit.add(tag)
                fids.add(fid)
        return omit, len(fids)

    def _filename_item(self) -> dict:
        """What names this case — for the window title, and for a file saved
        or printed from it.

        The opinion's own caption, read off the page it was loaded from and
        put through the Bluebook abbreviator, is the name to use: a search
        result carries the docket caption the court filed under ("Manuel v.
        City of Joliet, Illinois") where the reports print the case ("Manuel
        v. City of Joliet").  Everything else about it — the court, the date,
        the parallel citations — still comes from the result when there is
        one; only the name is the opinion's to give, and only when it gave
        one (a window opened on a scan has no caption to read).
        """
        bb = self._bb
        if self._item:
            item = dict(self._item)
            name = bb.get("name") or ""
            if name:
                item["caseName"] = name
                item.pop("case_name", None)
            return self._with_citation_facts(item)
        return {
            "caseName": bb["name"],
            "citation": [bb["cite"]] if bb["cite"] else [],
            "dateFiled": f"{bb['year']}-01-01" if bb["year"] else "",
            "court_id": (bb.get("court_id")
                         or ("scotus" if not bb["court"] else "")),
            "court": bb["court"],
        }

    def _with_citation_facts(self, item: dict) -> dict:
        """*item* with the court and year this case's citation gives — the
        ones Copy with citation uses, read off the opinion or looked up since
        (see _enrich_citation) — where they say more than the item does: a
        court it names none of, a year other than its own (a search result
        can carry a rehearing's date, or an amendment's, as the decision's).
        A window or file named from the item then agrees with the citation
        copied from it.  The court goes by the id it was abbreviated from,
        where there is one, so a title cited to another reporter takes only
        what that reporter does not already say (rule 10.4)."""
        bb = self._bb
        out = dict(item)
        year = str(bb.get("year") or "")
        date = str(out.get("dateFiled") or out.get("date_filed") or "")
        if year and date[:4] != year:
            out["dateFiled"] = f"{year}-01-01"
            out.pop("date_filed", None)
        court = str(bb.get("court") or "")
        if court and not (out.get("court_id") or out.get("court")):
            out["court_id"] = str(bb.get("court_id") or "") or court
            out["court"] = court
        return out

    def _pdf_filename_item(self) -> dict:
        """:meth:`_filename_item` for the PDF on screen, which is filed under
        the reporter it actually shows.  Google Scholar hands a SCOTUS case
        only its S. Ct. cite often enough, and naming a U.S. Reports scan after
        the Supreme Court Reporter misdescribes every page in it.  The text
        exports keep :meth:`_filename_item` — they carry the Scholar text, and
        its star pagination, not these pages."""
        item = self._filename_item()
        us_cite = self._shown_us_reports_cite()
        if us_cite:
            item = dict(item)
            item["_us_reports_cite"] = us_cite
        return item

    def _shown_us_reports_cite(self) -> str:
        """The U.S. Reports citation the PDF on screen actually prints.

        A draft reporter reaches us from the Court's opinions page like any
        slip, so its URL says nothing about the reporter — what makes it a
        U.S. Reports scan is the pagination the Reporter of Decisions put in
        it, which the analysis reads off its running heads.  For everything
        else the URL still decides.
        """
        key = getattr(self, "_active_pdf_analysis_key", None)
        cache = getattr(self, "_pdf_analysis_cache", None) or {}
        printed = normalized_us_cite(
            str((cache.get(key) or {}).get("pdf_cite") or "") if key else ""
        )
        if printed:
            return printed
        us_cite = getattr(self, "_us_reports_cite", "")
        if us_cite and is_us_reports_pdf(getattr(self, "_pdf_url", "") or ""):
            return us_cite
        return ""

    def _export_section_list(self) -> list[tuple[str, str, str, str]]:
        """
        Sections for a full-document export, as (running-head label, start,
        end, kind): front matter the report names — a syllabus, headnotes,
        the arguments of counsel — leads as a section of its own, the header
        and majority share the next one, and each concurrence/dissent follows
        as its own.  Without parts (a plain text view) the whole widget is
        one section.
        """
        txt = self._text
        parts = getattr(self, "_rendered_parts", None) or self._parts
        regions = self._part_region_indices()
        if not parts or not regions:
            return [("", "1.0", txt.index("end-1c"), "majority")]
        main_end = -1
        for i, (_rs, _re, pi) in enumerate(regions):
            if parts[pi].kind in ("header", "majority"):
                main_end = i
            else:
                break
        main_regions = regions[: main_end + 1]
        rest_regions = regions[main_end + 1:]

        # (author label, start, end, kind)
        sections: list[tuple[str, str, str, str]] = []
        # A syllabus (or, in the early reports, the statement of the case and
        # the arguments of counsel) leads on a page of its own, under its own
        # running head, the way the reports print it.  An opinion has to
        # follow it here: a run of header parts with nothing after it is the
        # whole document, and then there is no front for it to be in front of.
        head_run = 0
        while (head_run < len(main_regions)
               and parts[main_regions[head_run][2]].kind == "header"):
            head_run += 1
        front_label = ""
        if 0 < head_run < len(main_regions):
            front_label = front_matter_section_label(
                [parts[pi] for _rs, _rend, pi in main_regions[:head_run]]
            )
        if front_label:
            front_regions = main_regions[:head_run]
            main_regions = main_regions[head_run:]
            sections.append((front_label, front_regions[0][0],
                             front_regions[-1][1], "frontmatter"))
        if main_regions:
            maj = next(
                (parts[pi] for _rs, _re, pi in main_regions
                 if parts[pi].kind == "majority"),
                None,
            )
            label = self._majority_author(maj) if maj is not None else ""
            sections.append((label, main_regions[0][0], main_regions[-1][1],
                             "majority"))
        for rs, rend, pi in rest_regions:
            sections.append((self._writer_parenthetical(parts[pi]), rs,
                             rend, parts[pi].kind))
        return sections

    def _build_export_rtf(self) -> str:
        """
        Two-column RTF of the full opinion, one section per separate
        opinion: front matter the report names (a syllabus, the arguments of
        counsel) leads, the header and majority share the next section, and
        each concurrence/dissent starts a new page (numbering continues).
        Every section carries a page-number footer and a running head with
        the Bluebook citation and the opinion's author — or the front
        matter's name.  The running head is coloured by opinion kind
        (dissent red, concurrence green); the body text is black.
        """
        txt = self._text
        case_line = self._bluebook_citation(None)[0].rstrip(".")
        sections = self._export_section_list()

        # Colour only the running heading by opinion kind (dissent red,
        # concurrence green, unresolved separate opinion neutral slate); the
        # body text of every opinion stays black.
        head_cf = {
            "dissent": "\\cf2 ", "concurrence": "\\cf3 ",
            "separate": "\\cf4 ",
        }
        out: list[str] = []
        for i, (label, rs, rend, kind) in enumerate(sections):
            out.append(
                "\\sectd\\sbknone\\cols2\\colsx432\n"
                if i == 0
                else "\\sect\\sectd\\sbkpage\\cols2\\colsx432\n"
            )
            head = f"{case_line} — {label}" if label else case_line
            out.append(
                "{\\header\\pard\\qc\\fs18\\i " + head_cf.get(kind, "")
                + rtf_escape(head) + "\\par}\n"
            )
            out.append("{\\footer\\pard\\qc\\fs18\\chpgn\\par}\n")
            out.append(rtf_output.dump_to_rtf(txt, rs, rend, part_colors=False,
                                              fn_links=self._fn_link_map()))
        return RTF_HEADER + "".join(out) + "}"

    def _export_rtf(self) -> None:
        if self._mode == "scholar" and self._parts:
            # Export the full opinion even from a single-part view
            prev = self._current_part
            if prev is not None:
                self._current_part = None
                self._render_scholar()
            try:
                rtf = self._build_export_rtf()
            finally:
                if prev is not None:
                    self._current_part = prev
                    self._render_scholar()
        else:
            body = rtf_output.dump_to_rtf(self._text, "1.0", "end-1c",
                                          fn_links=self._fn_link_map())
            rtf = rtf_output.rtf_document(body, two_columns=True, page_footer=True)
        default = build_default_filename(self._filename_item())
        path = filedialog.asksaveasfilename(
            defaultextension=".rtf",
            filetypes=[("Rich Text Format", "*.rtf"), ("All files", "*.*")],
            initialfile=f"{default}.rtf",
            title="Export Opinion as RTF (two columns)",
            parent=self._win,
        )
        if not path:
            return
        with open(path, "w", encoding="ascii", errors="replace") as f:
            f.write(rtf)
        self._status_var.set(f"Exported RTF: {path}")
        if messagebox.askyesno(
            "Export Complete", f"RTF saved to:\n{path}\n\nOpen it now?", parent=self._win
        ):
            CourtListenerGUI._open_file(path)

    # ------------------------------------------------------------------
    # LaTeX export: typeset to PDF, or saved as editable .tex
    # ------------------------------------------------------------------

    def _post_export_menu(self) -> None:
        """Drop the export-format menu under the Export button."""
        menu = tk.Menu(self._win, tearoff=0)
        menu.add_command(
            label=f"Rich Text (.rtf) — two columns…\t{ACCEL}+S",
            command=self._export_rtf)
        menu.add_command(label="PDF (.pdf) — typeset with LaTeX…",
                         command=self._export_pdf_latex)
        menu.add_command(label="LaTeX source (.tex) — edit, then typeset…",
                         command=self._export_latex_source)
        btn = self._export_btn
        try:
            menu.tk_popup(btn.winfo_rootx(),
                          btn.winfo_rooty() + btn.winfo_height())
        finally:
            menu.grab_release()

    def _with_full_view(self, build):
        """Run *build* with the full opinion rendered, restoring a
        single-part view afterwards (the same dance _export_rtf does)."""
        prev = self._current_part
        rerender = None
        if prev is not None:
            if self._mode == "scholar" and self._parts:
                rerender = self._render_scholar
            elif self._mode == "courtlistener" and (
                getattr(self, "_cl_parts", None)
                or getattr(self, "_cl_blocks", None)
            ):
                rerender = self._render_cl_blocks
        if rerender is None:
            return build()
        self._current_part = None
        rerender()
        try:
            return build()
        finally:
            self._current_part = prev
            rerender()

    def _section_note_map(
        self,
        sec_start: str,
        sec_end: str,
        fn_links: dict[str, tuple[str, str]],
    ) -> tuple[list, list[tuple[str, str, list[ExpPara]]]]:
        """
        The footnote-body regions inside a section, plus each note parsed
        into (anchor id, label, body paragraphs) with its leading marker
        stripped — used by the LaTeX writer.
        """
        txt = self._text
        # A region's endpoints are Tk *marks* (see _fn_region_mark), not raw
        # "line.char" indices, so tk_ix cannot parse them and neither can the
        # caller's section_body_ranges.  Resolve each through the widget once,
        # here, and hand back regions whose endpoints are real indices — the
        # note bodies are still dumped from the live marks first, so a mark
        # that has drifted is read where it actually sits.
        def canon(index: str) -> str:
            try:
                return str(txt.index(index))
            except tk.TclError:
                return index

        lo, hi = tk_ix(canon(sec_start)), tk_ix(canon(sec_end))
        in_section = sorted(
            (r for r in getattr(self, "_fn_regions", []) or []
             if lo <= tk_ix(canon(r[0])) < hi),
            key=lambda r: tk_ix(canon(r[0])),
        )
        regions: list = []
        parsed: list[tuple[str, str, list[ExpPara]]] = []
        for nrs, nre, num, page in in_section:
            paras = dump_export_paragraphs(txt, [(nrs, nre)], fn_links)
            fid, disp = strip_note_marker(paras)
            label = (num or disp).strip().strip("[]").rstrip(".") or "*"
            parsed.append((fid, label, paras))
            regions.append((canon(nrs), canon(nre), num, page))
        return regions, parsed

    def _build_export_latex(self) -> str:
        """
        A complete LaTeX document of the opinion: two columns, justified,
        Century Schoolbook (or the closest installed face), footnotes at
        the foot of the column that cites them, star pagination kept inline
        and echoed as a reporter page range in the running head, a page
        number in the footer, and each separate opinion — and any front
        matter the report names, such as the syllabus — starting on a fresh
        page under its own running head.
        """
        txt = self._text
        fn_links = self._fn_link_map()
        case_line = self._bluebook_citation(None)[0].rstrip(".")
        sections = self._export_section_list()

        has_marks = bool(txt.tag_ranges("pagenum"))
        reporter_prefix = ""
        first_page: Optional[int] = None
        m = CITE_PARSE_RE.match(self._bb["cite"] or "")
        if m:
            reporter_prefix = f"{m.group(1)} {m.group(2)}"
            first_page = int(m.group(3))
        if has_marks and first_page is None:
            rng = txt.tag_nextrange("pagenum", "1.0")
            if rng:
                pm = re.search(r"\d+", txt.get(*rng))
                if pm:
                    marker_page = int(pm.group(0))
                    first_page = (
                        max(1, marker_page - 1)
                        if txt.get("1.0", rng[0]).strip()
                        else marker_page
                    )

        doc: list[str] = [LATEX_PREAMBLE]
        if has_marks and reporter_prefix:
            doc.append("\\renewcommand{\\reporterhead}{%s \\reporterrange}\n"
                       % latex_escape(reporter_prefix))
        doc.append("\\begin{document}\n\\thispagestyle{plain}%\n")
        if has_marks and first_page is not None:
            doc.append("\\opfirstreporterpage=%d\\relax%%\n" % first_page)
            doc.append("\\markboth{%d}{%d}%%\n" % (first_page, first_page))
        # Bluebook rule 2/10: only the party names are italicized; the rest
        # of the citation (comma onward — reporter, court, year) is upright.
        head_name = self._citation_name()
        if head_name and case_line.startswith(head_name):
            head_cite = ("\\textit{%s}%s"
                         % (latex_escape(head_name),
                            latex_escape(case_line[len(head_name):])))
        else:
            head_cite = latex_escape(case_line)
        for i, (label, rs, rend, _kind) in enumerate(sections):
            if i:
                doc.append("\\clearpage\n")
            head = head_cite
            if label:
                head += " --- " + latex_escape(label)
            doc.append("\\renewcommand{\\opinionhead}{%s}%%\n" % head)
            doc.append(self._latex_section_body(
                rs, rend, fn_links, title_block=(i == 0)))
        doc.append("\\end{document}\n")
        return "".join(doc)

    def _latex_section_body(
        self,
        sec_start: str,
        sec_end: str,
        fn_links: dict[str, tuple[str, str]],
        title_block: bool,
    ) -> str:
        """One export section as LaTeX: its text with each footnote moved
        inline (as a real \\footnote) at its in-text reference."""
        txt = self._text
        regions, parsed = self._section_note_map(sec_start, sec_end, fn_links)
        notes: dict[str, tuple[str, str]] = {}
        ordered: list[tuple[str, str, str]] = []
        for fid, label, paras in parsed:
            body = latex_footnote_body(paras)
            if fid and fid not in notes:
                notes[fid] = (label, body)
            ordered.append((fid, label, body))

        body_paras = dump_export_paragraphs(
            txt, section_body_ranges(sec_start, sec_end, regions), fn_links
        )
        used: set[str] = set()
        out = [latex_paragraphs(body_paras, notes, used,
                                 title_block=title_block)]
        leftovers = [(label, body) for fid, label, body in ordered
                     if (not fid or fid not in used) and body]
        if leftovers:
            # Notes that were never referenced in this section's text (or
            # whose in-text anchor wasn't found) stay at the section's end.
            out.append(
                "\\bigskip\\noindent\\rule{2in}{0.4pt}\\par\\smallskip\n"
                "\\begin{footnotesize}\n"
            )
            for label, body in leftovers:
                out.append("\\noindent\\textsuperscript{%s} %s\\par\\smallskip\n"
                           % (latex_escape(label), body))
            out.append("\\end{footnotesize}\n")
        return "".join(out)

    def _print_text(self) -> None:
        """Print, on the opinion's text (the viewer's print button and its
        Ctrl/Cmd+P): the opinion is typeset with LaTeX — and where LaTeX is
        installed, the reader chooses how: the PDF now, or the LaTeX source
        first, to edit and then make the PDF from (see
        _edit_latex_then_typeset).  Where it is not, the PDF export says so
        and offers the source alone."""
        engine = find_latex_engine()
        if engine is None:
            self._no_latex_found()
            return
        choice = _ask_print_text(self._win)
        if choice == "pdf":
            self._export_pdf_latex(engine)
        elif choice == "tex":
            self._edit_latex_then_typeset(engine)

    def _no_latex_found(self) -> None:
        """No LaTeX here to typeset with: say so, and offer the source."""
        if messagebox.askyesno(
            "LaTeX Not Found",
            "Exporting to PDF needs a LaTeX installation (pdflatex, "
            "xelatex, lualatex or tectonic), and none was found on "
            "this system.\n\nSave the LaTeX source (.tex) instead?  It "
            "will typeset anywhere LaTeX is installed.",
            parent=self._win,
        ):
            self._save_latex_source()

    def _export_pdf_latex(
        self, engine: "Optional[tuple[str, str]]" = None,
    ) -> None:
        engine = engine or find_latex_engine()
        if engine is None:
            self._no_latex_found()
            return
        tex = self._with_full_view(self._build_export_latex)
        default = build_default_filename(self._filename_item())
        path = filedialog.asksaveasfilename(
            defaultextension=".pdf",
            filetypes=[("PDF", "*.pdf"), ("All files", "*.*")],
            initialfile=f"{default}.pdf",
            title="Export Opinion as PDF (typeset with LaTeX)",
            parent=self._win,
        )
        if not path:
            return
        self._status_var.set(f"Typesetting PDF with {engine[0]}…")
        try:
            self._win.update_idletasks()
        except tk.TclError:
            pass
        ok, err = compile_latex(tex, engine, path)
        if not ok:
            tex_path = os.path.splitext(path)[0] + ".tex"
            try:
                with open(tex_path, "w", encoding="utf-8") as f:
                    f.write(tex)
            except OSError:
                tex_path = ""
            self._status_var.set("PDF export failed.")
            messagebox.showerror(
                "PDF Export Failed",
                f"{engine[0]} could not build the PDF."
                + (f"\n\nThe LaTeX source was saved to:\n{tex_path}"
                   if tex_path else "")
                + (f"\n\n{err.strip()}" if err.strip() else ""),
                parent=self._win,
            )
            return
        self._status_var.set(f"Exported PDF: {path}")
        if messagebox.askyesno(
            "Export Complete", f"PDF saved to:\n{path}\n\nOpen it now?",
            parent=self._win,
        ):
            CourtListenerGUI._open_file(path)

    def _export_latex_source(self) -> None:
        """The Export menu's LaTeX source, to edit and then typeset: where
        LaTeX is installed, the same edit-then-make-the-PDF the print button
        offers; where it is not, the source alone."""
        engine = find_latex_engine()
        if engine is None:
            self._save_latex_source()
        else:
            self._edit_latex_then_typeset(engine)

    def _write_latex_source(self, title: str) -> str:
        """Ask where, and save the LaTeX document the PDF export typesets
        there; the path written, or "" when nothing was."""
        tex = self._with_full_view(self._build_export_latex)
        default = build_default_filename(self._filename_item())
        path = filedialog.asksaveasfilename(
            defaultextension=".tex",
            filetypes=[("LaTeX source", "*.tex"), ("All files", "*.*")],
            initialfile=f"{default}.tex",
            title=title,
            parent=self._win,
        )
        if not path:
            return ""
        try:
            with open(path, "w", encoding="utf-8") as f:
                f.write(tex)
        except OSError as exc:
            self._status_var.set("LaTeX export failed.")
            messagebox.showerror("Export Failed", str(exc), parent=self._win)
            return ""
        self._status_var.set(f"Exported LaTeX source: {path}")
        return path

    def _edit_latex_then_typeset(self, engine: tuple[str, str]) -> None:
        """Save the LaTeX source the PDF would be typeset from, open it for
        editing, and leave up a small window whose Make PDF typesets it — as
        edited, read back from the file — into a PDF of the same name beside
        it, as often as the reader edits and asks again."""
        path = self._write_latex_source(
            "Save LaTeX Source to Edit, Then Make the PDF")
        if not path:
            return
        try:
            CourtListenerGUI._open_file(path)
        except OSError as exc:
            # No editor for .tex files: the window names the file to open.
            print(f"[export] opening the LaTeX source failed: {exc}")
        _latex_edit_window(self._win, path,
                           lambda: self._typeset_source(path, engine))

    def _typeset_source(self, tex_path: str, engine: tuple[str, str]) -> None:
        """Typeset the LaTeX source at *tex_path*, as it now stands on disk,
        into the PDF of the same name beside it."""
        pdf_path = os.path.splitext(tex_path)[0] + ".pdf"
        try:
            with open(tex_path, encoding="utf-8") as f:
                tex = f.read()
        except (OSError, UnicodeDecodeError) as exc:
            messagebox.showerror(
                "PDF Export Failed",
                f"The LaTeX source could not be read (it must be saved as "
                f"UTF-8):\n{tex_path}\n\n{exc}",
                parent=self._win,
            )
            return
        self._status_var.set(f"Typesetting PDF with {engine[0]}…")
        try:
            self._win.update_idletasks()
        except tk.TclError:
            pass
        ok, err = compile_latex(tex, engine, pdf_path)
        if not ok:
            self._status_var.set("PDF export failed.")
            messagebox.showerror(
                "PDF Export Failed",
                f"{engine[0]} could not build the PDF from:\n{tex_path}"
                + (f"\n\n{err.strip()}" if err.strip() else ""),
                parent=self._win,
            )
            return
        self._status_var.set(f"Exported PDF: {pdf_path}")
        if messagebox.askyesno(
            "Export Complete", f"PDF saved to:\n{pdf_path}\n\nOpen it now?",
            parent=self._win,
        ):
            CourtListenerGUI._open_file(pdf_path)

    def _save_latex_source(self) -> None:
        """Save the LaTeX document the PDF export typesets, without typesetting
        it.  Same source, so it builds to the same PDF — but the reader can edit
        it first, and it needs no LaTeX installed here to be worth having."""
        path = self._write_latex_source("Export Opinion as LaTeX Source")
        if not path:
            return
        if messagebox.askyesno(
            "Export Complete",
            f"LaTeX source saved to:\n{path}\n\nOpen it now?",
            parent=self._win,
        ):
            CourtListenerGUI._open_file(path)

    # ------------------------------------------------------------------
    # The side panel: the case's details, the cases citing it, its docket…
    # ------------------------------------------------------------------

    def _open_case(self) -> OpenCase:
        """The case as the side panel's views look it up."""
        return OpenCase(
            name=self._bb.get("name", ""), cite=self._bb.get("cite", ""),
            year=self._bb.get("year", ""),
            court_id=str(self._bb.get("court_id") or ""),
            is_scotus=self._is_scotus, header_cites=self._header_cites,
            item=self._item or {}, blocks=self._blocks or [],
            parts=self._parts, text=self._scholar_text or self._cl_text or "",
            scholar_url=self._scholar_url or "")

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
            filing=self._pdf_item, post=self._post,
            status=self._status_var.set)
        details = CaseDetailsView(panel, around)
        citing = CitingView(panel, around, scholar=self._scholar_fetcher)
        briefs = ScotusDocketView(panel, around)
        recent = RecentScotusView(panel, around, self._open_court_opinion)
        related = RelatedCasesView(panel, around, self._open_related_case)
        self._outline = OutlineView(panel, self._text, self._rendered_regions,
                                    self._jump_to)

        def offer() -> None:
            views = {"Case details": details, "Citing cases": citing}
            # A docket is the Supreme Court's briefs, or a lower federal
            # court's own once the RECAP archive is found to hold it.
            if self._is_scotus:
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

    def _focused_widget(self):
        """The widget holding keyboard focus in this window, or None."""
        try:
            return self._win.focus_get()
        except (KeyError, tk.TclError):
            return None

    def _side_panel_key(self, _event=None):
        """The bare "s" key opens the side panel, or closes it — unless focus
        is in a field that takes typing, such as the Find bar's."""
        if widget_accepts_typing(self._focused_widget()):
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

    def _open_related_case(self, rc) -> None:
        """Open a related case in a new opinion window — straight from its
        CourtListener cluster when known, else by citation, else its
        courtlistener.com page in the browser."""
        client = self._app._get_client()
        if rc.cluster_id and client is not None:
            item = {"cluster_id": rc.cluster_id, "court_id": rc.court_id,
                    "caseName": rc.case_name, "dateFiled": rc.date}
            if rc.citation:
                item["citation"] = [rc.citation]
            self._status_var.set(
                f"Fetching {rc.case_name} from CourtListener…")

            def run() -> None:
                try:
                    parts, blocks, plain, _cluster = case_text.assemble_case_parts(
                        client, item)
                    self._post(self._on_cl_link_ready, parts, blocks,
                               plain, item)
                except Exception as exc:
                    self._post(self._on_cl_link_error, str(exc))

            threading.Thread(target=run, daemon=True).start()
            return
        if rc.citation:
            self._follow_cite_via_cl(rc.citation, name=rc.case_name)
        elif rc.url:
            webbrowser.open(rc.url)
            self._status_var.set("Opened on CourtListener in your browser.")

    # ------------------------------------------------------------------
    # Citation links
    # ------------------------------------------------------------------

    def _post(self, fn, *args) -> None:
        try:
            self._win.after(0, fn, *args)
        except tk.TclError:
            pass  # window closed while a background fetch was running

    def _jump_to(self, pos: str) -> None:
        txt = self._text
        txt.see(pos)
        txt.tag_remove("jumpflash", "1.0", "end")
        txt.tag_add("jumpflash", f"{pos} linestart", f"{pos} lineend")
        self._win.after(
            1400, lambda: txt.tag_remove("jumpflash", "1.0", "end")
        )

    def _flash_range(self, start: str, end: str) -> None:
        """Scroll to *start* and briefly highlight everything in ``[start,
        end)`` — used to flash a whole pin-cited page, not just its line."""
        txt = self._text
        txt.see(start)
        txt.tag_remove("jumpflash", "1.0", "end")
        txt.tag_add("jumpflash", start, end)
        self._win.after(
            1400, lambda: txt.tag_remove("jumpflash", "1.0", "end")
        )

    def _follow_link(self, tag: str) -> None:
        action = self._link_actions.get(tag)
        if not action:
            return
        kind, value = action
        if kind == "fnref":
            pos = self._fn_marker_pos("fndef", value)
            if pos:
                self._jump_to(pos)
            return
        if kind == "fndef":
            pos = self._fn_marker_pos("fnref", value)
            if pos:
                self._jump_to(pos)
            return
        if kind in _STATUTE_SOURCES:
            self._open_statute(kind, value)
            return
        if kind == "browse":
            # Link-out to an external source (e.g. a state statute we don't
            # render in-app); open it in the user's browser.
            webbrowser.open(value)
            self._status_var.set("Opened in your browser.")
            return
        if kind in ("statpdf", "frpdf"):
            pdf_window.open_statute_pdf(
                self._win, value, self._status_var.set, app=self._app
            )
            return
        if kind == "leghist":
            open_leghist(self._win, value, self._status_var.set,
                         app=self._app)
            return
        if kind == "sec":
            open_links.open_sec(self._win, value, self._status_var.set, app=self._app)
            return
        if kind == "engrep":
            open_eng_rep(self._win, value, self._status_var.set,
                         app=self._app)
            return
        if kind == "recap":
            _open_recap_citation(
                self._app, self._win, value, self._status_var.set)
            return
        if kind == "fedcas":
            _open_fedcas_citation(
                self._app, self._win, value, self._status_var.set)
            return
        if kind == "scotus":
            _open_scotus_citation(
                self._app, self._win, value, self._status_var.set)
            return
        # A case link the reader clicked is a new request: browsers that all
        # failed an earlier one are tried again for it.  Its text sought once
        # its scan was not found (as_text, below) is that request's still.
        follow_up = getattr(self, "_following_as_text", False)
        if not follow_up:
            new_scholar_request(getattr(self._app, "_scholar", None))
        # A Scholar case URL may carry a pincite, a reporter cite, and the case
        # name ("<url>\tpin=565\tcite=…\tname=…") so a failed/blocked fetch can
        # still be located on CourtListener.
        name = ""
        snippet = ""
        if kind == "url":
            pieces = value.split("\t")
            url_val = pieces[0]
            pin = ""
            cite = ""
            for piece in pieces[1:]:
                if piece.startswith("pin="):
                    pin = piece[4:]
                elif piece.startswith("cite="):
                    cite = piece[5:]
                elif piece.startswith("name="):
                    name = piece[5:]
        elif kind == "cite":
            cite, _, pin = value.partition("@")
            url_val = ""
            # The citation detector deliberately highlights the caption along
            # with the reporter cite.  Preserve that text as a disambiguator:
            # CourtListener can have two short opinions at the same first page.
            try:
                ranges = self._text.tag_ranges(tag)
                snippet = self._text.get(ranges[0], ranges[-1]) if ranges else ""
            except tk.TclError:
                snippet = ""
            name = citation_link_name(snippet, cite)
        else:
            cite, pin, url_val = value, "", ""
        # A reporter's name the opinion's own year says which series it is:
        # "2 Wash. 298" in 1831 is Bushrod Washington's Virginia Reports.
        cite = _cite_for_era(cite, (getattr(self, "_bb", None) or {}).get(
            "year", ""))
        # The reporter interface follows a link to the report itself: the same
        # scan lookup a citation clicked on a *page* gets (see _open_pdf_cite),
        # so a case reached from the T side lands where one reached from the P
        # side would.  Federal Appendix keeps its own case.law route below, and
        # a citation with no scan anywhere falls back to the text as always.
        if (cite and not FED_APPX_RE.search(cite)
                and not self._following_as_text):
            def as_text() -> None:
                self._following_as_text = True
                try:
                    self._follow_link(tag)
                finally:
                    self._following_as_text = False

            try:
                # The scan first, its text sought at once beside it (see
                # _CaseOpenRace) — by the Scholar page the link names, where
                # it names one.
                scholar_page = (url_val if "scholar_case?case=" in url_val
                                else "")
                if self._app.open_cited_case_pdf(
                    self._live_parent(),
                    ("cite", f"{cite}@{pin}" if pin else cite),
                    snippet or name, self._safe_status, fallback=as_text,
                    name=name,
                    context_name=(getattr(self, "_bb", None) or {}).get(
                        "name", ""),
                    race=True, prefer_scan=True, scholar_url=scholar_page,
                    context_year=(getattr(self, "_bb", None) or {}).get(
                        "year", ""),
                ):
                    return
            except Exception as exc:
                print(f"[reporter] following {cite!r} to its scan failed: {exc}")
        # A case whose scan could not be found: its load waits on the text
        # this finds (see LoadWatch.to_text), and hears how the lookup ends.
        if self._following_as_text and cite:
            self._claim_text_load(cite)
        # CourtListener opinion URL: fetch structured text from CL directly
        if kind == "url" and "courtlistener.com/opinion/" in url_val:
            self._follow_cl_link(url_val)
            return
        # Federal Appendix citations are scans Google Scholar lacks — open the
        # official static.case.law PDF straight from the citation rather than
        # fetching (often the wrong) Scholar text.  Covers both plain-text
        # F. App'x cites and Scholar links we rewrote to ("cite", …).
        if kind == "cite" and FED_APPX_RE.search(cite):
            appx = static_case_law_url(cite)
            if appx:
                self._status_var.set(f"Opening {cite} (case.law)…")
                open_case_law_pdf(
                    self._win, appx,
                    cite + (f" at {_pin_display(pin)}" if pin else ""),
                    self._status_var.set, app=self._app,
                )
                return
        # A "How cited" link: Scholar matched the citation to no opinion it
        # holds, and its page is never the opinion — the case may still be
        # there under another record, found by searching its citation (read
        # off Scholar's page when the link's own text gives none).
        how_cited = kind == "url" and _is_how_cited_url(url_val)
        if how_cited and not cite:
            self._follow_how_cited(tag, url_val, pin, name)
            return
        fetcher = self._app._get_scholar()
        label = cite if kind == "cite" or how_cited else "cited case"
        if fetcher is None:
            # No Google Scholar — go straight to CourtListener / case.law if we
            # have anything to locate the case with.
            if cite or name:
                self._follow_cite_via_cl(cite, pin, name=name)
            else:
                self._status_var.set("Google Scholar is not available.")
            return
        self._status_var.set(f"Fetching {label} from Google Scholar…")
        if how_cited:
            url_val = ""  # not to be asked for again, by any retry

        def run() -> None:
            # Any Google Scholar failure — a None result *or* an exception from
            # a blocked/erroring request — routes to the same CourtListener /
            # case.law fallback via _on_link_ready, told whether Scholar
            # answered that it has no copy (no use asking it again) or could
            # not be asked.
            absent = False
            mates: list = []
            scope = (scholar_follow_up(fetcher) if follow_up
                     else contextlib.nullcontext())
            try:
                with scope:
                    if url_val:
                        result = fetcher.fetch_by_url(url_val)
                    else:
                        # The caption highlighted with the cite picks the
                        # case when more than one begins on the cited page.
                        result = fetcher.fetch_by_citation(cite,
                                                           case_name=name)
                        mates = take_page_mates(fetcher)
                    absent = not result and fetcher.last_fetch_absent()
            except Exception as exc:
                print(f"[scholar] link fetch failed: {exc}")
                result = None
            if mates:
                # No caption came with it to pick the case: the reader does.
                self._post(self._ask_page_mates, cite, pin, mates)
                return
            self._post(self._on_link_ready, result, cite, pin, url_val, name,
                       absent)

        threading.Thread(target=run, daemon=True).start()

    def _ask_page_mates(self, cite: str, pin: str, mates: list) -> None:
        """Several cases begin at a citation clicked here with no caption to
        say which: ask, as Spotlight does (see
        CourtListenerGUI._ask_which_scholar_case)."""
        self._status_var.set(f"{len(mates)} cases begin at {cite} — "
                             "choose one.")
        self._end_text_load(cite)       # the load ends in the question
        app = self._app
        client = app._get_client() if app._token_var.get().strip() else None
        app._ask_which_scholar_case(self._live_parent(), cite, pin, mates,
                                    app._get_scholar(), client)

    def _ask_cases_at(self, cite: str, pin: str, cases: list,
                      name: str = "") -> None:
        """Several cases begin at a citation clicked here, and none of the
        sources could say which was meant — or none answers to the link's
        *name*, though one may be its case by another name: ask (see
        CourtListenerGUI._ask_which_case_at)."""
        self._status_var.set(
            f"No exact match for {name} at {cite} — choose a case." if name
            else f"{len(cases)} cases begin at {cite} — choose one.")
        self._end_text_load(cite)       # the load ends in the question
        app = self._app
        client = app._get_client() if app._token_var.get().strip() else None
        app._ask_which_case_at(self._live_parent(), cite, pin, cases,
                               app._get_scholar(), client, name=name)

    def _claim_text_load(self, cite: str) -> None:
        """Take up the load waiting on the text of *cite* — its scan could not
        be found — so that the lookup starting now can tell it how it ends
        (_end_text_load)."""
        claim = getattr(self._app, "claim_text_load", None)
        if claim is None:
            return
        watch = claim(self._live_parent(), cite)
        if watch is not None:
            loads = getattr(self, "_text_loads", None)
            if loads is None:
                loads = self._text_loads = {}
            loads[cite] = watch

    def _end_text_load(self, cite: str, failure: str = "") -> None:
        """The text lookup for *cite* is over: it opened, or — *failure*
        says why — it found nothing.  Told to the load waiting on it, if one
        is (see _claim_text_load); a failure no load waits on is told the
        reader directly, as a load's own would be (see LoadWatch.fail)."""
        loads = getattr(self, "_text_loads", None)
        watch = loads.pop(cite, None) if loads and cite else None
        if watch is not None:
            self._app.end_text_load(watch, failure)
        elif failure:
            label = f"Couldn't open {cite}. " if cite else ""
            self._app._notify_lookup_miss(f"{label}{failure}",
                                          self._live_parent())

    def _follow_how_cited(self, tag: str, url: str, pin: str,
                          name: str) -> None:
        """Follow a "How cited" link whose own text gives no citation the
        reader can read ("13 Ib., 441", a reporter it doesn't know): take the
        case's citation from Scholar's page — "Commonwealth v. Pierce, 138
        Mass. 165 - 1884" — and follow the link as that citation.  The page is
        read once; it is never the opinion, so it is not asked for again."""
        fetcher = self._app._get_scholar()
        if fetcher is None:
            self._on_how_cited_heading(tag, url, pin, name, "")
            return
        self._status_var.set(
            f"Reading Google Scholar's citation for {name or 'the cited case'}…")

        def run() -> None:
            try:
                heading = fetcher.how_cited_heading(url)
            except Exception as exc:
                print(f"[scholar] reading {url!r} failed: {exc}")
                heading = ""
            self._post(self._on_how_cited_heading, tag, url, pin, name,
                       heading)

        threading.Thread(target=run, daemon=True).start()

    def _on_how_cited_heading(self, tag: str, url: str, pin: str, name: str,
                              heading: str) -> None:
        # "Commonwealth v. Pierce, 138 Mass. 165 - 1884": the name and the
        # citation, then the year after the dash.
        record = re.sub(r"\s+-\s+[^-]*$", "", heading or "")
        cite, _pin = link_cite(record, {}) if record else ("", "")
        name = name or caption_in_link(record)
        if cite:
            # Scholar's heading gives the page the case begins on; a pin the
            # link's own words set after it rides along.
            pin = pin or self._pin_from_link_text(tag, cite)
            # The link, followed as a citation from now on.
            self._link_actions[tag] = ("url", "\t".join(
                [url]
                + ([f"pin={pin}"] if pin else [])
                + [f"cite={cite}"]
                + ([f"name={name}"] if name else [])))
            self._follow_link(tag)
        elif name and self._app._get_client() is not None:
            self._follow_cite_via_cl("", pin, name=name, scholar_absent=True)
        else:
            self._status_var.set(
                f"Google Scholar has no opinion for {name or 'this case'}.")

    def _pin_from_link_text(self, tag: str, cite: str) -> str:
        """The pin a link's own words set after the page *cite* begins on:
        "Wakely v. Hart, 6 Binney 316, 318 (Pa. 1814)" pins 318 once Scholar
        has said the case is 6 Binn. 316 — a reporter name the reader didn't
        know, so the link carried no pin of its own."""
        page = (cite.split() or [""])[-1]
        if not page.isdigit():
            return ""
        try:
            ranges = self._text.tag_ranges(tag)
            text = self._text.get(ranges[0], ranges[-1]) if ranges else ""
        except (AttributeError, tk.TclError):
            return ""
        m = re.search(rf"(?<!\d){page}(?!\d)", text)
        return _pin_after(text, m.end())[0] if m else ""

    def _follow_cl_link(self, url: str) -> None:
        """Open a CourtListener opinion URL with structured block rendering."""
        client = self._app._get_client()
        if client is None:
            return
        m = re.search(r"/opinion/(\d+)/", url)
        if not m:
            return
        opinion_id = m.group(1)
        self._status_var.set("Fetching opinion from CourtListener…")

        def run() -> None:
            try:
                op = client.get_opinion(
                    int(opinion_id),
                    fields="cluster,html_with_citations,html,plain_text",
                )
                cluster_url = op.get("cluster") or ""
                cm = re.search(r"/(\d+)/", cluster_url)
                if cm:
                    item = {"cluster_id": cm.group(1)}
                    parts, blocks, plain, cluster = case_text.assemble_case_parts(
                        client, item,
                    )
                    self._post(self._on_cl_link_ready, parts, blocks, plain, item)
                else:
                    self._post(self._on_cl_link_error, "Could not resolve cluster.")
            except Exception as exc:
                self._post(self._on_cl_link_error, str(exc))

        threading.Thread(target=run, daemon=True).start()

    def _on_cl_link_ready(self, parts, blocks, plain, item, retry=None,
                          cite: str = "") -> None:
        self._status_var.set("Cited case loaded from CourtListener.")
        win = _ScholarTextWindow(
            self._win, self._app, "", "",
            item=item, cl_text=plain,
            cl_parts=parts, cl_blocks=blocks,
        )
        self._end_text_load(cite)
        if retry:
            # A Google Scholar link failed; keep retrying it and light up the
            # new window's "Scholar" button if it comes through.
            win._retry_scholar_link(*retry)

    def _on_case_law_link_ready(
        self, source: "CasePdfTextSource", cite: str = "", pin: str = "",
        retry=None,
    ) -> None:
        """Open a cited case on static.case.law's report — the same window a
        CourtListener-primary case opens in, named for where its text came
        from, and jumped to the pin cite: this text is paginated to the very
        reporter the citation names."""
        self._status_var.set("Cited case loaded from static.case.law.")
        win = _ScholarTextWindow(
            self._win, self._app, "", "", item=dict(source.item),
            cl_text=source.text, cl_parts=list(source.parts),
            cl_blocks=list(source.blocks),
            primary_source_label=source.source_label,
            primary_source_url=source.source_url,
            primary_source_kind=source.kind,
        )
        self._end_text_load(cite)
        if pin:
            win.jump_to_cite_page(cite, pin)
        if retry:
            # A Google Scholar link failed; keep retrying it and light up the
            # new window's "Scholar" button if it comes through.
            win._retry_scholar_link(*retry)

    def _on_cl_link_error(self, msg: str, cite: str = "") -> None:
        self._status_var.set(f"CourtListener: {msg}")
        self._end_text_load(cite, msg)

    def _try_case_law_link_pdf(self, cite: str, pin: str = "",
                               name: str = "") -> bool:
        if not cite:
            return False
        pdf = case_law_files.case_law_pdf_for_cite(cite, name)
        if not pdf:
            return False
        self._post(self._open_cited_case_pdf, pdf, cite, pin, name)
        return True

    def _follow_cite_via_cl(self, cite: str, pin: str = "", name: str = "",
                            retry=None, scholar_absent: bool = False) -> None:
        """Follow a cited-case link Google Scholar can't supply — whether it is
        missing, flaky, or blocking.  Resolve in order of how surely each
        source is the opinion *at* the clicked cite: static.case.law's own
        report, which is filed under that very citation and paginated to that
        very reporter; then CourtListener by citation; then the
        citation-keyed static.case.law PDF; and only then a (fuzzy)
        CourtListener name search — so a cite the first three lack never opens
        a same-party namesake (clicking "5 Johns. 37", Kilburn v. Woodworth,
        must never open Kilbourn v. Thompson).

        ``retry`` (cite, pin, url, name[, attempts]) keeps trying Google
        Scholar in the background after the other view opens (used when a
        Scholar link failed rather than Scholar being absent).
        ``scholar_absent`` says Scholar answered that it has no copy of the
        case: the view that opens tries only the case's parallel citations on
        it (``attempts`` 0), and when nothing opens, Scholar is not asked
        again."""
        client = self._app._get_client()
        if client is None and not cite:
            return  # nothing to look the case up with anywhere
        label = name or cite or "cited case"
        self._status_var.set(
            f"Google Scholar has no copy of {label} — looking elsewhere…"
            if scholar_absent
            else f"Google Scholar busy — looking for {label}…"
            if retry else f"Fetching {label}…"
        )
        # What to do when nothing else has the case either: ask Scholar again
        # if it could not be asked before; else say so.
        ask_again = None if scholar_absent else retry
        not_found = (f"No match for {label}"
                     + (" — nor has Google Scholar a copy." if scholar_absent
                        else "."))
        # The opinion the link is in, which no case it cites can postdate.
        cited_by_year = str((getattr(self, "_bb", None) or {}).get("year")
                            or "").strip()[:4]

        def run() -> None:
            try:
                cap = (source_texts.case_law_text_source([cite], name)
                       if cite else None)
                if cap is not None:
                    self._post(self._on_case_law_link_ready, cap, cite, pin,
                               retry)
                    return
                if client is None:
                    # No token, so no CourtListener to ask: the case.law scan
                    # is the last thing keyed to this citation.
                    if self._try_case_law_link_pdf(cite, pin, name):
                        return
                    if ask_again:
                        self._post(self._retry_scholar_only, *ask_again)
                    else:
                        self._post(self._on_cl_link_error, not_found, cite)
                    return
                # CourtListener by the cite as printed and — for an old
                # nominative SCOTUS cite — by its modern "U.S." form; then the
                # citation-keyed case.law PDF; and only as a last resort the
                # (fuzzy) case name.
                target = (cl_item_for_citation(client, cite, name=name)
                          if cite else None)
                for alt in (case_law_files.official_series_for(cite, name)
                            if target is None and cite else ()):
                    target = cl_item_for_citation(client, alt, name=name)
                    if target is not None:
                        break
                cases = None
                if target is None and cite and name:
                    # Nothing at the citation answers to the name, though a
                    # case there may be it by another name (see
                    # cases_by_another_name): the reader picks, rather than
                    # that case opening unasked, or another of the name.
                    cases = us_reports_cites.cases_beginning_at(client, cite)
                    if cases_by_another_name(name, cases,
                                              latest=cited_by_year):
                        self._post(self._ask_cases_at, cite, pin, cases, name)
                        return
                if target is None and cite:
                    # CourtListener has no cluster at this exact citation.
                    # Prefer the citation-keyed static.case.law PDF — the
                    # opinion *at* that cite — over the name search below, which
                    # ranks by party name and can surface a different case:
                    # clicking "5 Johns. 37" (Kilburn v. Woodworth) must not
                    # open the unrelated "Kilbourn v. Thompson, 103 U.S. 168".
                    pdf = case_law_files.case_law_pdf_for_cite(cite, name)
                    if pdf:
                        self._post(
                            self._open_cited_case_pdf, pdf, cite, pin, name)
                        return
                if target is None and name:
                    target = cl_item_for_name(client, name, cited_by_year)
                if not target and cite:
                    # Several cases begin at the cite and nothing here said
                    # which: the reader picks, rather than hearing that
                    # nothing was found.
                    if cases is None:
                        cases = us_reports_cites.cases_beginning_at(client, cite)
                    if len(cases) > 1:
                        self._post(self._ask_cases_at, cite, pin, cases)
                        return
                if not target:
                    # Nothing keyed to the cite and no name match — keep
                    # retrying Google Scholar and open it if it comes through,
                    # else report nothing found.
                    if ask_again:
                        self._post(self._retry_scholar_only, *ask_again)
                    else:
                        self._post(self._on_cl_link_error, not_found, cite)
                    return
                parts, blocks, plain, cluster = case_text.assemble_case_parts(
                    client, target,
                )
                self._post(
                    self._on_cl_link_ready, parts, blocks, plain, target, retry,
                    cite,
                )
            except Exception as exc:
                if self._try_case_law_link_pdf(cite, pin, name):
                    return
                if ask_again:
                    self._post(self._retry_scholar_only, *ask_again)
                else:
                    self._post(self._on_cl_link_error, str(exc), cite)

        threading.Thread(target=run, daemon=True).start()

    def _open_cited_case_pdf(self, url: str, cite: str, pin: str = "",
                             expected_name: str = "") -> None:
        """Open a cited case's static.case.law PDF (the fallback when neither
        Google Scholar nor CourtListener has the opinion)."""
        self._end_text_load(cite)
        self._status_var.set(f"Opening {cite} (case.law PDF)…")
        open_case_law_pdf(
            self._win, url, cite + (f" at {_pin_display(pin)}" if pin else ""),
            self._status_var.set, app=self._app,
            expected_name=expected_name,
        )

    def _on_link_ready(self, result: Optional[tuple[str, str]],
                       cite: str = "", pin: str = "", url_val: str = "",
                       name: str = "", absent: bool = False) -> None:
        if not result:
            self._link_scholar_failed(cite, pin, url_val, name, absent)
            return
        url, html = result
        self._status_var.set("Cited case loaded.")
        win = _ScholarTextWindow(self._win, self._app, url, html, item=None)
        self._end_text_load(cite)
        if pin:  # cite or Scholar-URL pincite — jump once the window lays out
            win.jump_to_cite_page(cite, pin)

    def _link_scholar_failed(self, cite: str, pin: str, url_val: str,
                             name: str = "", absent: bool = False) -> None:
        """A Google Scholar opinion link failed — Scholar answered that it has
        no copy of the case (*absent*), or it could not be asked (flaky,
        blocking).  Show the next-best view now if the case can be located by
        citation or by name — static.case.law's report, CourtListener's text,
        else the case.law PDF.  Where Scholar could not be asked, keep asking
        in the background; if it comes through, the window's "Scholar" button
        lights up so the reader can switch to it.  Where it answered, asking
        again gets the same answer: the case's parallel citations are tried
        once, and that is all."""
        client = self._app._get_client()
        fetcher = self._app._get_scholar()
        if cite or (name and client is not None):
            # Open case.law / CourtListener now; retry Scholar in the background.
            self._follow_cite_via_cl(
                cite, pin, name=name,
                retry=(cite, pin, url_val, name, 0 if absent else 3),
                scholar_absent=absent,
            )
        elif fetcher is not None and (url_val or cite) and not absent:
            # Nothing to locate the case with — just keep retrying Google
            # Scholar, and open it if it comes through.
            self._retry_scholar_only(cite, pin, url_val, name)
        else:
            message = ("Google Scholar has no copy of the cited case." if absent
                       else "Google Scholar: cited case not found (or blocked).")
            self._status_var.set(message)
            self._end_text_load(cite, message)

    def _pin_page_positions(self, cite: str) -> "dict[int, str]":
        """The page → mark track a pin cite written in *cite*'s reporter should
        be looked up in.

        An opinion can carry two: the star pagination Google Scholar printed
        (whatever reporter that is — for recent SCOTUS cases, usually S. Ct.)
        and the U.S. Reports pages inferred from the official scan.  A pin cite
        names a reporter, so use the track that reporter paginates."""
        native = getattr(self, "_page_pos", None) or {}
        mapped = getattr(self, "_mapped_us_page_pos", None) or {}
        wanted = opinion_location.parse_reporter_cite(cite)
        if wanted is not None:
            native_cite = opinion_location.parse_reporter_cite(
                self._bb.get("cite", "")
            )
            mapped_cite = opinion_location.parse_reporter_cite(
                getattr(self, "_mapped_copy_cite", "")
            )
            if native_cite and native_cite.reporter_key == wanted.reporter_key \
                    and native:
                return native
            if mapped_cite and mapped_cite.reporter_key == wanted.reporter_key \
                    and mapped:
                return mapped
        return native or mapped

    def _note_jump_range(
        self, notes: "list[str]", page: "Optional[int]",
        positions: "dict[int, str]",
    ) -> "Optional[tuple[str, str]]":
        """The rendered extent of the footnote a pin cite names, or ``None``.

        Separate writings in one report each start their notes at 1, so the
        note number alone can be ambiguous.  The page the note is *called on* —
        which is what a Bluebook "13 n.4" pin gives — resolves it: prefer the
        note recorded on that page, else the candidate whose in-text reference
        sits nearest the page's position in the document.
        """
        txt = self._text
        wanted = {str(n).strip().strip("[]().") for n in notes if str(n).strip()}
        if not wanted:
            return None
        regions = getattr(self, "_fn_regions", None) or []
        mapped = positions is getattr(self, "_mapped_us_page_pos", None)
        candidates: list[tuple[tuple, Optional[int], Optional[str]]] = []
        for region in regions:
            start_mark, end_mark, number, native_page = region
            if str(number).strip().strip("[]().") not in wanted:
                continue
            fid = getattr(self, "_fn_region_fids", {}).get(start_mark, "")
            ref_pos = self._fn_marker_pos("fnref", fid) if fid else None
            note_page = native_page
            if mapped:
                note_page = getattr(self, "_mapped_us_note_pages", {}).get(fid)
                if note_page is None and ref_pos:
                    note_page = self._mapped_page_at_index(ref_pos)
            candidates.append((region, note_page, ref_pos))
        if not candidates:
            return None
        if len(candidates) > 1 and page is not None:
            exact = [c for c in candidates if c[1] == page]
            if exact:
                candidates = exact
            else:
                # No note recorded on that page: take the note referenced
                # closest to where the page itself begins.
                page_pos = positions.get(page)
                if page_pos:
                    with_ref = [c for c in candidates if c[2]]
                    if with_ref:
                        anchor = self._tk_index_key(txt.index(page_pos))
                        candidates = [min(with_ref, key=lambda c: abs(
                            self._tk_index_key(txt.index(c[2]))[0] - anchor[0]
                        ))]
        region = candidates[0][0]
        try:
            return txt.index(region[0]), txt.index(region[1])
        except tk.TclError:
            return None

    def jump_to_cite_page(self, cite: str, pin: str) -> None:
        """Scroll to what a pin cite names and briefly flash it.

        A page pin flashes the *whole* page — from its star-pagination marker to
        the next page's marker (or, on the last page, to the footnotes / end of
        the opinion) — so the cited passage stands out rather than just the
        marker's line.  A footnote pin ("200 U.S. 12, 13 n.4") flashes that
        note instead, since the note, not the page carrying its reference, is
        what the citation points at.

        Deferred until the window has laid out (an immediate ``see`` on an
        unmapped widget does nothing), with retries while the text is still
        rendering.  The pin is also remembered: the U.S. Reports page track can
        arrive later, from the stored pagination or from the official scan, and
        :meth:`_retry_pending_pin_jump` replays the jump when it does.
        """
        page_text, notes = _split_note_pin(pin or "")
        m_page = re.match(r"\d+", page_text)
        if not (m_page or notes):
            return
        page = int(m_page.group(0)) if m_page else None
        self._pending_pin_jump = (cite, pin)

        def do(attempt: int = 0) -> None:
            try:
                positions = self._pin_page_positions(cite)
            except tk.TclError:
                return
            if notes:
                span = self._note_jump_range(notes, page, positions)
                if span:
                    self._pending_pin_jump = None
                    self._flash_range(*span)
                    self._status_var.set(
                        f"Jumped to {_pin_display(pin)}."
                    )
                    return
            pos = positions.get(page) if page is not None else None
            if pos:
                self._pending_pin_jump = None
                txt = self._text
                # End of the flash: the nearest later page marker, else
                # the start of the footnotes, else the end of the text.
                later = [txt.index(p) for p in positions.values()
                         if txt.compare(p, ">", pos)]
                if later:
                    end = min(later,
                              key=lambda ix: tuple(map(int, ix.split("."))))
                else:
                    fn = txt.tag_nextrange("fnhead", pos)
                    end = fn[0] if fn else "end-1c"
                self._flash_range(pos, end)
                self._status_var.set(
                    # The note itself wasn't found; say where this actually
                    # landed rather than claim the note was reached.
                    f"Note {notes[0]} not found; jumped to page *{page}."
                    if notes else f"Jumped to page *{page}."
                )
            elif attempt < 2:
                self._win.after(250, lambda: do(attempt + 1))
            elif notes:
                self._status_var.set(
                    f"Note {notes[0]} not found in this text."
                )
            else:
                self._status_var.set(f"Page *{page} not marked in this text.")

        self._win.after(200, do)

    def _retry_pending_pin_jump(self) -> None:
        """Replay a pin jump that had nothing to land on when it was asked for.

        The inferred U.S. Reports pages — and the footnote regions that go with
        a re-render — appear after the window is already on screen, so a pin
        cite followed into a fresh window would otherwise report the page
        missing and stay put."""
        pending = getattr(self, "_pending_pin_jump", None)
        if not pending:
            return
        self._pending_pin_jump = None
        self.jump_to_cite_page(*pending)

    def _open_statute(self, kind: str, spec: str) -> None:
        """Fetch a U.S. Code (OLRC) or C.F.R. (eCFR) section and show it."""
        _fetch_statute_window(
            self._win, kind, spec, self._status_var.set, app=self._app
        )

    # ------------------------------------------------------------------
    # CourtListener toggle
    # ------------------------------------------------------------------

    def _toggle_source(self) -> None:
        if self._mode == "courtlistener":
            if self._cl_primary and not self._scholar_url:
                return
            self._render_scholar()
            return
        if self._cl_parts:
            self._render_cl_blocks()
            return
        if self._cl_text is not None:
            self._show_courtlistener()
            return
        client = self._app._get_client()
        if client is None:
            return
        self._toggle_btn.configure(state="disabled")
        self._status_var.set("Fetching CourtListener text…")
        item = dict(self._item)
        cite = self._bb["cite"]
        case_name = self._bb.get("name", "")

        def run() -> None:
            try:
                target = item
                if not (target.get("cluster_id") or target.get("id")):
                    if not cite:
                        raise RuntimeError(
                            "No citation available to locate this case on CourtListener."
                        )
                    target = cl_item_for_citation(client, cite, name=case_name)
                    if not target:
                        raise RuntimeError(f"No CourtListener match for {cite!r}.")
                parts, blocks, plain, cluster = case_text.assemble_case_parts(
                    client, target,
                )
                text = assemble_case_text(client, target) if not plain else plain
                self._post(self._on_cl_ready, text, parts, blocks)
            except Exception as exc:
                self._post(self._on_cl_error, str(exc))

        threading.Thread(target=run, daemon=True).start()

    def _on_cl_ready(self, text: str, parts=None, blocks=None) -> None:
        self._cl_text = text
        if parts:
            self._cl_parts = parts
            self._cl_blocks = blocks
            self._ensure_cached_location_maps()
            self._render_cl_blocks()
        else:
            self._ensure_cached_location_maps()
            self._show_courtlistener()

    def _on_cl_error(self, msg: str) -> None:
        self._toggle_btn.configure(state="normal")
        self._status_var.set(f"CourtListener: {msg}")
        messagebox.showerror("CourtListener", msg, parent=self._win)

    def _search_for_scholar_version(self, cl_text: Optional[str] = None) -> None:
        """The CourtListener text is showing because Google Scholar's first
        case didn't match; keep hunting for a matching Scholar opinion in the
        background and, when one turns up, light up the "Scholar"
        button so the reader can switch to it."""
        if not _SCHOLAR_AVAILABLE:
            return
        if cl_text is not None and self._cl_text is None:
            self._cl_text = cl_text
        app = self._app
        fetcher = app._get_scholar()
        if fetcher is None:
            return
        client = app._get_client()
        item = dict(self._item)
        if not (item.get("cluster_id") or item.get("id")):
            return

        def run() -> None:
            try:
                result, _cl, note = find_scholar_for_item(
                    client, fetcher, item, lambda _m: None,
                )
            except Exception as exc:
                print(f"[scholar] background match search failed: {exc}")
                result, note = None, ""
            if result:
                url, html = result
                self._post(
                    self._attach_scholar_version, url, html,
                    note or "matching Google Scholar version found",
                )

        threading.Thread(target=run, daemon=True).start()

    def _attach_scholar_version(
        self, url: str, html: str, note: str = "",
    ) -> None:
        """Wire a (later-found) matching Google Scholar opinion into a window
        that opened on the CourtListener text, and enable the toggle so the
        reader can switch over."""
        try:
            if not self._win.winfo_exists():
                return
        except tk.TclError:
            return
        blocks = parse_opinion_blocks(html)
        text = blocks_to_text(blocks) or strip_html(html)
        if not (text or "").strip():
            return
        self._scholar_url = url
        self._blocks = blocks
        self._scholar_text = text
        self._parts = segment_blocks(blocks)
        self._refine_part_labels(self._parts)
        # Per-part starting pages, for pin cites when a single part is shown.
        self._part_start_pages = []
        page: Optional[int] = None
        for part in self._parts:
            self._part_start_pages.append(page)
            for b in part.blocks:
                for s in b.spans:
                    if s.pagenum:
                        m = re.search(r"\d+", s.text)
                        if m:
                            page = int(m.group(0))
        self._scholar_has_text = len(re.sub(r"\s+", "", text or "")) >= 500
        self._cl_primary = False
        if note:
            self._note = note
        # These parts are new objects, so any pagination restored against the
        # old ones addresses blocks that no longer exist; look it up again.
        self._stored_location_maps.pop("scholar", None)
        self._stored_pagination_started = False
        self._saved_pagination_json = None
        self._ensure_cached_location_maps()
        # Showing the CourtListener text: enable the switch-to-Scholar button.
        # (If the PDF is up, its button is left alone — the Scholar text is
        # picked up when the reader returns to the text view.)
        if self._mode == "courtlistener":
            style_ui_button(self._toggle_btn, primary=False)
            self._toggle_btn.configure(
                text="Scholar", command=self._toggle_source,
                state="normal",
            )
            char_count = len(self._cl_text or self._scholar_text or "")
            try:
                self._status_var.set(
                    f"{char_count:,} characters | CourtListener version | "
                    f"Google Scholar version available — use the button to switch"
                )
            except tk.TclError:
                pass
        # Built into the floating viewer, this reader's own bar is never
        # shown: the viewer's strip offers the switch, on its reload button.
        arrived = getattr(self._win, "scholar_text_arrived", None)
        if callable(arrived):
            arrived()

    def show_scholar_in_place(self) -> bool:
        """Put Google Scholar's copy, found since this window opened on
        another source's (see _attach_scholar_version), in place of the text
        on screen, at the passage being read as near as the two copies allow.
        The floating viewer's reload button.  Returns whether it did."""
        if self._mode != "courtlistener" or not (
                self._scholar_url and self._scholar_text):
            return False
        txt = self._text
        runs, fraction = _reading_anchor(txt)
        # Nothing queued for the old text may move the view off that passage
        # once the new one is up.
        self._forget_pdf_viewport_request()
        self._pending_pin_jump = None
        self._render_scholar()
        index = _find_reading_anchor(txt, runs, fraction)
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

    def _retry_scholar_link(
        self, cite: str, pin: str, url_val: str, name: str = "",
        attempts: int = 3, delay: float = 4.0,
    ) -> None:
        """This window opened on the CourtListener text because a Google Scholar
        link failed.  First try the case's *parallel* standard-reporter
        citations — Google Scholar often holds an opinion under the regional
        or S. Ct. reporter when the cite clicked (an official state reporter,
        an old nominative form) finds nothing.  ``fetch_by_citation`` only
        accepts a result bearing the queried cite, and a parallel cite of
        this very cluster identifies exactly this case, so a hit counts as a
        verified match: it is cached under the cluster's verified key and
        wired in via ``_attach_scholar_version``, lighting up the "Google
        Scholar Text" button.  Failing that, retry the original fetch
        ``attempts`` more times, ``delay`` seconds apart — until Scholar
        answers that it has no copy, which asking again won't change.

        ``name`` — the link's own caption, else this window's case — goes
        with every citation lookup: a parallel cite can open a page on which
        another case begins as well, and the name is what tells them apart."""
        fetcher = self._app._get_scholar()
        if fetcher is None or not (url_val or cite):
            return
        client = self._app._get_client()
        item = dict(self._item) if self._item else {}
        case_name, year = case_name_and_year(item, name)

        def attach(url: str, html: str, note: str) -> None:
            cluster_id = item.get("cluster_id") or item.get("id")
            if cluster_id:
                try:
                    fetcher.put_cached(
                        f"verified:cluster:{cluster_id}", url, html)
                except Exception:
                    pass
            self._post(self._attach_scholar_version, url, html, note)

        def ask() -> None:
            for alt in scholar_parallel_cites(client, item, cite):
                if scholar_gave_up(fetcher):
                    return
                try:
                    result = fetcher.fetch_by_citation(
                        alt, case_name=case_name, year=year)
                except Exception:
                    result = None
                if result:
                    attach(*result,
                           f"Google Scholar version found at {alt}")
                    return
            for _ in range(attempts):
                if scholar_gave_up(fetcher):
                    # Every browser failed this link: not asked again.
                    return
                time.sleep(delay)
                try:
                    result = (fetcher.fetch_by_url(url_val) if url_val
                              else fetcher.fetch_by_citation(
                                  cite, case_name=case_name, year=year))
                except Exception:
                    result = None
                if result:
                    url, html = result
                    self._post(
                        self._attach_scholar_version, url, html,
                        "matching Google Scholar version found",
                    )
                    return
                if fetcher.last_fetch_absent():
                    return

        def run() -> None:
            # Follow-ups of the link's request: given up on, not taken
            # through every browser again, once they have all failed it.
            with scholar_follow_up(fetcher):
                ask()

        threading.Thread(target=run, daemon=True).start()

    def _retry_scholar_only(
        self, cite: str, pin: str, url_val: str, name: str = "",
        attempts: int = 3, delay: float = 4.0,
    ) -> None:
        """The last resort for a link nothing else could locate (a Google
        Scholar URL with no citation or name, or one CourtListener and case.law
        both lacked): retry Google Scholar a few times and open the opinion if
        it comes through — or stop, if it answers that it has no copy."""
        fetcher = self._app._get_scholar()
        if fetcher is None:
            self._status_var.set("Google Scholar: cited case not found.")
            self._end_text_load(cite, "Google Scholar: cited case not found.")
            return
        self._status_var.set("Google Scholar busy — retrying this link…")

        def gave_up(message: str) -> None:
            self._status_var.set(message)
            self._end_text_load(cite, message)

        def ask() -> None:
            for _ in range(attempts):
                if scholar_gave_up(fetcher):
                    break
                time.sleep(delay)
                try:
                    result = (fetcher.fetch_by_url(url_val) if url_val
                              else fetcher.fetch_by_citation(
                                  cite, case_name=name))
                except Exception:
                    result = None
                if result:
                    self._post(
                        self._on_link_ready, result, cite, pin, url_val, name,
                    )
                    return
                if fetcher.last_fetch_absent():
                    self._post(
                        gave_up,
                        "Google Scholar has no copy of the cited case.",
                    )
                    return
            self._post(
                gave_up,
                "Google Scholar could not be reached in any browser — "
                "gave up on this link." if scholar_gave_up(fetcher)
                else "Google Scholar still unavailable for this link.",
            )

        def run() -> None:
            with scholar_follow_up(fetcher):
                ask()

        threading.Thread(target=run, daemon=True).start()

    # ------------------------------------------------------------------
    # PDF view (official opinion PDF, shown in-app)
    # ------------------------------------------------------------------

    @staticmethod
    def _pdf_analysis_key(data: bytes, url: str) -> tuple:
        # URL alone is normally stable; the size/prefix distinguish a revised
        # file served at the same endpoint without hashing a multi-megabyte PDF.
        return (url or "", len(data), bytes(data[:32]))

    @staticmethod
    def _comparable_pdf_url(url: str) -> str:
        try:
            parsed = urllib.parse.urlsplit(url or "")
            return f"{parsed.scheme.lower()}://{parsed.netloc.lower()}{parsed.path}"
        except Exception:
            return url or ""

    def _pdf_reporter_cite(self, url: str) -> str:
        """Reporter whose physical pages the selected PDF represents."""
        if is_us_reports_pdf(url):
            candidates = [
                getattr(self, "_us_reports_cite", ""),
                str(getattr(self, "_item", {}).get("_us_reports_cite") or ""),
                getattr(self, "_bb", {}).get("cite", ""),
                *(getattr(self, "_header_cites", []) or []),
                *cluster_citations_to_strings(
                    getattr(self, "_item", {}).get("citation", [])
                ),
            ]
            for candidate in candidates:
                us_cite = normalized_us_cite(candidate)
                if us_cite:
                    return us_cite
        wanted = self._comparable_pdf_url(url)
        choices = list(getattr(self, "_case_law_pdf_choices", []) or [])
        for choice in choices:
            if self._comparable_pdf_url(choice.url) == wanted:
                return choice.cite
        if len(choices) == 1 and "case.law" in (url or "").lower():
            return choices[0].cite
        # PDF-first case.law views have not passed through the resolver that
        # populates ``_case_law_pdf_choices``.  The stable URL itself encodes
        # reporter, volume, and first page.
        return case_law_reporter_cite(url)

    def _location_sources(self) -> dict[str, object]:
        """Immutable source snapshots safe to align on a worker thread, each
        against the reporter its own pages follow."""
        sources: dict[str, object] = {}
        native_cite = self._native_cite_for("scholar")
        if not self._cl_primary:
            if self._parts:
                sources["scholar"] = opinion_location.build_text_source(
                    self._parts, native_cite=native_cite
                )
            elif self._scholar_text:
                sources["scholar"] = opinion_location.build_plain_text_source(
                    self._scholar_text, native_cite=native_cite
                )
        native_cite = self._native_cite_for("courtlistener")
        if self._cl_parts:
            sources["courtlistener"] = opinion_location.build_text_source(
                self._cl_parts, native_cite=native_cite
            )
        elif self._cl_text:
            sources["courtlistener"] = opinion_location.build_plain_text_source(
                self._cl_text, native_cite=native_cite
            )
        return sources

    def _align_location_sources(
        self, sources: dict[str, object], pages: list, pdf_cite: str,
    ) -> dict[str, object]:
        maps: dict[str, object] = {}
        parsed_pdf = opinion_location.parse_reporter_cite(pdf_cite)
        us_cite = (
            pdf_cite
            if parsed_pdf is not None and parsed_pdf.reporter_key == "us"
            else ""
        )
        for mode, source in sources.items():
            try:
                maps[mode] = opinion_location.align_opinion_locations(
                    source,
                    pages,
                    pdf_cite=pdf_cite,
                    # The reporter this copy's own pages follow, read when
                    # the source was built (see _location_sources).
                    native_cite=getattr(source, "native_cite", ""),
                    us_cite=us_cite,
                    between_pages=yield_to_ui,
                )
            except Exception as exc:
                print(f"[pdf-location] {mode} alignment failed: {exc}")
        return maps

    def _request_pdf_analysis(
        self, data: bytes, url: str, callback=None,
    ) -> tuple:
        """Analyse *data* once, optionally notifying a live PDF pane."""
        key = self._pdf_analysis_key(data, url)
        self._pdf_url_keys[url] = key
        if key in self._pdf_analysis_cache:
            self._ensure_cached_location_maps(key)
            if callback is not None:
                cached = self._pdf_analysis_cache[key]
                self._win.after_idle(lambda: callback(cached))
            return key
        if callback is not None:
            self._pdf_analysis_waiters.setdefault(key, []).append(callback)
        if key in self._pdf_analysis_running:
            return key
        self._pdf_analysis_running.add(key)
        sources = self._location_sources()
        pdf_cite = self._pdf_reporter_cite(url)
        state_court = self._is_state_case()

        def run() -> None:
            pages: list = []
            italics: list = []
            links: dict = {}
            quiet: set = set()
            sections: list = []
            # A window going up comes first (see ui_first).
            yield_to_ui()
            try:
                pages, italics = extract_pdf_text_and_style(
                    data, between_pages=yield_to_ui)
            except Exception as exc:
                print(f"[pdf-text] extraction failed: {exc}")
            cite = pdf_cite
            if any(pages or []):
                yield_to_ui()
                try:
                    links, quiet = citation_links_from_visible_pdf_text(
                        data, pages, italics, between_pages=yield_to_ui
                    )
                    if state_court:
                        # A state court's "Article I, § 7": its own.
                        links = federal_constitution_only_pages(links)
                except Exception as exc:
                    print(f"[pdf-links] citation scan failed: {exc}")
                try:
                    sections = slip_opinion.detect_sections(
                        pages, between_pages=yield_to_ui)
                except Exception as exc:
                    print(f"[pdf-parts] section detection failed: {exc}")
                if not cite:
                    # Nothing the app already knew named a reporter for these
                    # pages.  A preliminary print names one itself — that is
                    # what it is for — and an opinion published only as one
                    # has its U.S. Reports citation nowhere else yet.
                    try:
                        cite = opinion_location.us_reports_cite_from_pdf(pages)
                    except Exception as exc:
                        print(f"[pdf-location] printed cite scan failed: {exc}")
                    if cite:
                        print(f"[pdf-location] the PDF cites itself as {cite}")
            yield_to_ui()
            maps = self._align_location_sources(sources, pages, cite)
            result = {
                "pages": pages,
                "italics": italics,
                "links": links,
                "quiet": quiet,
                "sections": sections,
                "maps": maps,
                "pdf_cite": cite,
                "url": url,
            }
            # Taking the result in is Tk work too — a mark in the text for
            # every anchor found, some tens of milliseconds of a long
            # opinion's — so it waits for a scroll to finish, as a page does.
            yield_to_ui()
            self._post(self._finish_pdf_analysis, key, result)

        threading.Thread(target=run, daemon=True).start()
        return key

    def _finish_pdf_analysis(self, key: tuple, result: dict) -> None:
        self._pdf_analysis_running.discard(key)
        self._pdf_analysis_cache[key] = result
        url = result.get("url", "")
        if url:
            self._pdf_url_keys[url] = key
        if (self._active_pdf_analysis_key == key
                or self._comparable_pdf_url(self._pdf_url or "")
                == self._comparable_pdf_url(url)):
            self._active_pdf_analysis_key = key
        # A CourtListener/Scholar source may have arrived while extraction was
        # running, after the worker took its immutable source snapshot.
        self._ensure_cached_location_maps(key)
        callbacks = self._pdf_analysis_waiters.pop(key, [])
        for callback in callbacks:
            try:
                callback(result)
            except Exception as exc:
                print(f"[pdf-analysis] apply failed: {exc}")
        self._store_scholar_pagination(result.get("maps", {}).get("scholar"))
        if self._mode in ("scholar", "courtlistener"):
            self._install_current_location_map()

    def _ensure_cached_location_maps(self, key: Optional[tuple] = None) -> None:
        """Align a text source that arrived after the PDF analysis finished."""
        keys = [key] if key is not None else list(self._pdf_analysis_cache)
        sources = self._location_sources()
        for cache_key in keys:
            result = self._pdf_analysis_cache.get(cache_key)
            if not result:
                continue
            for mode, source in sources.items():
                if mode in result.get("maps", {}):
                    continue
                job = (cache_key, mode)
                if job in self._pdf_map_jobs:
                    continue
                self._pdf_map_jobs.add(job)
                pages = result.get("pages", [])
                pdf_cite = result.get("pdf_cite", "")

                def run(
                    ck=cache_key, md=mode, src=source, pgs=pages, pc=pdf_cite,
                    jb=job,
                ) -> None:
                    found = self._align_location_sources({md: src}, pgs, pc)
                    self._post(self._finish_cached_location_map, ck, md,
                               found.get(md), jb)

                threading.Thread(target=run, daemon=True).start()

    def _finish_cached_location_map(
        self, key: tuple, mode: str, location_map, job: tuple,
    ) -> None:
        self._pdf_map_jobs.discard(job)
        result = self._pdf_analysis_cache.get(key)
        if result is None or location_map is None:
            return
        result.setdefault("maps", {})[mode] = location_map
        if mode == "scholar":
            self._store_scholar_pagination(location_map)
        if key == self._active_pdf_analysis_key and self._mode == mode:
            self._install_current_location_map()

    # ------------------------------------------------------------------
    # Reporter pagination saved with the opinion
    # ------------------------------------------------------------------
    # Aligning the Court's own scan is how a recent SCOTUS opinion acquires
    # U.S. Reports pages at all — Google Scholar carries it with the Supreme
    # Court Reporter's star pagination, or with none.  That alignment needs the
    # PDF downloaded and matched, which is far too slow to keep a reader
    # waiting when they have just followed a pin cite into the case.  So the
    # pages are kept in the opinion database and reloaded with the opinion;
    # the scan still loads in the background and rewrites them if it disagrees.

    def _opinion_scholar_id(self) -> str:
        try:
            import opinion_db
        except Exception:
            return ""
        sid = str(getattr(self, "_item", {}).get("scholar_id") or "").strip()
        if sid:
            return sid
        for url in (
            getattr(self, "_scholar_url", ""),
            getattr(self, "_item", {}).get("scholar_url", ""),
            getattr(self, "_item", {}).get("url", ""),
        ):
            sid = opinion_db.scholar_id_from_url(str(url or "")) or ""
            if sid:
                return sid
        return ""

    def _start_stored_pagination_load(self) -> None:
        """Fetch this opinion's saved reporter pagination and install it."""
        if self._stored_pagination_started or self._cl_primary:
            return
        if self._app is None:
            return
        sid = self._opinion_scholar_id()
        if not sid or not self._parts:
            return
        # The native star pagination already being U.S. Reports means the
        # opinion carries the pages itself; nothing to restore.  The pages
        # saved are Google Scholar's copy's, so its own reporter is the one.
        native_cite = self._native_cite_for("scholar")
        native = opinion_location.parse_reporter_cite(native_cite)
        if native is not None and native.reporter_key == "us":
            return
        self._stored_pagination_started = True
        parts = self._parts
        app = self._app

        def run() -> None:
            try:
                db = app._get_opinion_db()
                if db is None:
                    return
                stored = db.stored_pagination(sid)
                if not stored:
                    return
                pagination = opinion_location.pagination_from_json(stored)
                location_map = opinion_location.location_map_from_pagination(
                    parts, pagination, native_cite=native_cite,
                )
            except Exception as exc:
                print(f"[pagination] loading saved pages failed: {exc}")
                return
            if location_map is not None:
                self._post(self._apply_stored_pagination, location_map, stored)

        threading.Thread(target=run, daemon=True).start()

    def _apply_stored_pagination(self, location_map, stored: dict) -> None:
        """Install saved pagination as the text view's reporter-page map."""
        # An alignment measured in this session always wins: it has the scan
        # in front of it, and may be why the stored copy is about to change.
        if self._saved_pagination_json is not None:
            return
        key = self._active_pdf_analysis_key
        cached = self._pdf_analysis_cache.get(key) if key is not None else None
        if (cached or {}).get("maps", {}).get("scholar") is not None:
            return
        self._saved_pagination_json = stored
        self._stored_location_maps["scholar"] = location_map
        cite = str(getattr(location_map, "copy_cite", "") or "")
        print(f"[pagination] restored saved {cite} pages for this opinion")
        if self._mode == "scholar":
            self._install_current_location_map()
        else:
            self._retry_pending_pin_jump()

    def _store_scholar_pagination(self, location_map) -> None:
        """Save a fresh alignment's reporter pages with the opinion.

        Called whenever a scan finishes aligning against the Scholar text; only
        a map good enough to pin-cite from is kept, and an unchanged pagination
        is not rewritten (the JSONL store is Git-synced)."""
        if location_map is None or self._cl_primary or not self._parts:
            return
        if self._app is None:
            return
        sid = self._opinion_scholar_id()
        if not sid:
            return
        try:
            pagination = opinion_location.pagination_from_map(
                self._parts, location_map,
            )
            payload = opinion_location.pagination_to_json(pagination)
        except Exception as exc:
            print(f"[pagination] preparing pages to save failed: {exc}")
            return
        if payload is None or payload == self._saved_pagination_json:
            return
        self._saved_pagination_json = payload
        # The freshly measured pages supersede whatever was restored.
        self._stored_location_maps.pop("scholar", None)
        app = self._app

        def run() -> None:
            try:
                db = app._get_opinion_db()
                if db is None:
                    return
                if db.save_pagination(sid, payload):
                    print(
                        f"[pagination] saved {payload.get('cite')} pages "
                        f"({len(payload.get('pages') or ())} boundaries) "
                        f"for Scholar opinion {sid}"
                    )
            except Exception as exc:
                print(f"[pagination] saving pages failed: {exc}")

        threading.Thread(target=run, daemon=True).start()

    @staticmethod
    def _location_map_navigation_ready(location_map) -> bool:
        """Reject coincidental low-coverage fuzzy matches for view switching."""
        if location_map is None:
            return False
        declared = getattr(location_map, "navigation_ready", None)
        if declared is not None:
            return bool(declared)
        boundaries = getattr(location_map, "boundaries", ()) or ()
        exact_count = sum(
            bool(getattr(row, "exact", False)) for row in boundaries
        )
        page_count = len({row.pdf_page for row in boundaries})
        if exact_count >= 2 or (exact_count == 1 and page_count == 1):
            return True
        anchors = [
            anchor for anchor in (getattr(location_map, "anchors", ()) or ())
            if getattr(anchor, "pdf_char", -1) >= 0
        ]
        if not anchors:
            return False
        confidence = float(getattr(location_map, "confidence", 0.0) or 0.0)
        matched_pages = {anchor.pdf_page for anchor in anchors}
        if len(matched_pages) >= 2:
            return confidence >= 0.20
        return page_count <= 1 and confidence >= 0.35

    def _begin_pdf_switch(self, url: str = "") -> None:
        """Freeze whether a ready map existed at the instant PDF was chosen."""
        self._pending_pdf_switch = True
        self._pending_pdf_target = None
        if self._mode not in ("scholar", "courtlistener"):
            return
        location_map = self._location_map_for(self._mode, url)
        if (
            not self._location_map_navigation_ready(location_map)
            or not self._live_location_anchors
        ):
            return
        try:
            top = self._text.index("@0,0")
        except tk.TclError:
            return
        preceding = []
        following = []
        for mark, anchor in self._live_location_anchors:
            try:
                bucket = (
                    preceding
                    if self._text.compare(mark, "<=", top)
                    else following
                )
                bucket.append((self._text.index(mark), anchor))
            except tk.TclError:
                continue
        if preceding:
            anchor = max(
                preceding, key=lambda item: self._tk_index_key(item[0])
            )[1]
        elif following:
            anchor = min(
                following, key=lambda item: self._tk_index_key(item[0])
            )[1]
        else:
            return
        address = self._location_address(anchor)
        source_location = (
            address
            if address is not None
            else getattr(anchor, "source_offset", None)
        )
        try:
            target = location_map.pdf_location(source_location)
            page = int(target.pdf_page)
            y_pt = target.y_pt
            self._pending_pdf_target = (
                page, float(y_pt) if y_pt is not None else None
            )
        except (AttributeError, TypeError, ValueError):
            self._pending_pdf_target = None

    def _consume_pdf_switch_target(self, url: str) -> Optional[tuple]:
        if not self._pending_pdf_switch:
            self._begin_pdf_switch(url)
        target = self._pending_pdf_target
        self._pending_pdf_switch = False
        self._pending_pdf_target = None
        return target

    def _text_target_for_viewport(
        self, viewport, mode: Optional[str] = None, url: str = "",
    ):
        """The place in the opinion matching where a PDF of it is scrolled.

        The other half of :meth:`_begin_pdf_switch`: that one turns a reading
        position in the text into a page and a height on it, this one turns a
        page and a height back into a place in the text.  ``None`` when no
        alignment good enough to navigate by is ready — the caller then leaves
        the reader where it was, which is what it has always done."""
        if viewport is None:
            return None
        location_map = self._location_map_for(mode or self._mode, url)
        if not self._location_map_navigation_ready(location_map):
            return None
        try:
            matched = location_map.text_location(*viewport)
        except Exception:
            return None
        return self._location_address(matched) if matched else None

    def _show_text_at_pdf_viewport(self, url: str, viewport) -> bool:
        """Scroll this already-rendered opinion to where *viewport* is in the
        scan — what the floating viewer's T button asks for, so flipping to the
        text lands on the passage the pages were open at.

        Aligning an opinion to a scan takes a moment on a worker thread, and
        the first press of T can easily come first.  The request is then kept
        and honoured as soon as the alignment lands — but only if the reader
        has not scrolled in the meantime, since moving the page under someone
        who has started reading is worse than not moving it at all."""
        self._pdf_viewport_request = None
        if viewport is None:
            return False
        if self._apply_pdf_viewport(url, viewport):
            return True
        try:
            resting = self._text.yview()[0]
        except tk.TclError:
            return False
        self._pdf_viewport_request = (url, viewport, resting)
        return False

    def _apply_pdf_viewport(self, url: str, viewport) -> bool:
        address = self._text_target_for_viewport(viewport, url=url)
        if address is None:
            return False
        self._pending_text_target = address
        self._restore_pending_text_location()
        return True

    def _retry_pdf_viewport_request(self) -> None:
        """An alignment has just been installed: honour a switch to the text
        that arrived before it was ready."""
        request = getattr(self, "_pdf_viewport_request", None)
        if not request:
            return
        url, viewport, resting = request
        try:
            if abs(self._text.yview()[0] - resting) > 0.001:
                self._pdf_viewport_request = None   # they have moved on
                return
        except tk.TclError:
            return
        if self._apply_pdf_viewport(url, viewport):
            self._pdf_viewport_request = None

    def _forget_pdf_viewport_request(self) -> None:
        """Drop a pending switch — the text is no longer what is on screen."""
        self._pdf_viewport_request = None

    def _pdf_analysis_for(self, url: str) -> Optional[dict]:
        """What this window has read off the scan at *url*, in the form another
        reader of the same case can be handed.

        The pages, the citation links and the detected parts travel: extracting
        them is the slow part, and they say nothing about any one rendering.
        The alignment maps do not — an address in one names its block by object
        identity, and a second reader has parsed its own — so the copy leaves
        them out and aligns the same pages against its own text instead."""
        key = self._pdf_url_keys.get(url)
        result = self._pdf_analysis_cache.get(key) if key is not None else None
        return dict(result, maps={}) if result else None

    def _pdf_item(self) -> dict:
        """The search-result-shaped dict used to resolve a PDF URL.  Falls back
        to the Bluebook citation when this window wasn't opened from a result."""
        self._adopt_stored_us_reports_cite()
        item = dict(self._item) if self._item else {}
        scholar_id = self._opinion_scholar_id()
        if scholar_id:
            # The resolver uses this identity to make any citation it discovers
            # durable.  Carry citations already learned by an earlier session
            # into the ordinary official-PDF lookup before a network fallback.
            item["scholar_id"] = scholar_id
            try:
                getter = getattr(self._app, "_get_opinion_db", None)
                try:
                    db = getter(wait=False) if getter is not None else None
                except TypeError:
                    db = getter() if getter is not None else None
                stored_cites = (
                    db.stored_citations(scholar_id) if db is not None else []
                )
            except Exception as exc:
                print(f"[db] loading saved parallel citations failed: {exc}")
                stored_cites = []
        else:
            stored_cites = []
        if not (item.get("caseName") or item.get("case_name")):
            # A Scholar-only window may have no CourtListener item, but its
            # parsed/Bluebooked caption is still authoritative enough to pick
            # the right ``-01``/``-02`` CAP opinion on a shared reporter page.
            item["caseName"] = self._bb.get("name", "")
        if self._is_scotus:
            # Saved Scholar opinions often have no CourtListener result object.
            # Preserve the metadata the archive fallback needs from the parsed
            # opinion itself: court, exact decision date, and "No. 24-123".
            item["court_id"] = "scotus"
            try:
                from opinion_db import decision_date_from_blocks
                decision_date = decision_date_from_blocks(self._blocks)
            except Exception:
                decision_date = ""
            if decision_date:
                # The text in this window is the authority for which writing
                # is loaded; overwrite search-result metadata that may describe
                # another opinion or order on the same docket.
                item["dateFiled"] = decision_date
            if not scotus_docket_tokens(item_docket_text(item)):
                # Only the docket line counts: "Argued October 18-19, 1961"
                # would otherwise read as docket No. 18-19.
                front_matter = " ".join(
                    b.text() for b in self._blocks[:16]
                )
                dockets = _docket_numbers_in(front_matter)
                if dockets:
                    item["docketNumber"] = ", ".join(sorted(dockets))
        cites: list[str] = []
        raw = item.get("citation")
        if raw:
            cites = list(raw) if isinstance(raw, list) else [raw]
        # Add every parallel reporter cite from the header and the chosen
        # Bluebook cite, so the resolver tries them all (point: Scholar cases
        # list several reporters above the case name).
        for c in (
            list(stored_cites)
            + list(self._header_cites)
            + [self._bb.get("cite", "")]
        ):
            if c and c not in cites:
                cites.append(c)
        # A U.S. Reports cite already known — saved beside this opinion in the
        # database, or printed in its header — is what every official-report
        # path keys on, so it leads.  Otherwise a case stored under its S. Ct.
        # cite would send the resolver looking for a U.S. cite on Google
        # Scholar and CourtListener that was sitting in the record all along.
        known_us = self._us_reports_cite or next(
            (normalized_us_cite(c) for c in cites if normalized_us_cite(c)),
            "",
        )
        if known_us:
            item["_us_reports_cite"] = known_us
            cites = [known_us] + [c for c in cites
                                  if normalized_us_cite(c) != known_us]
        if cites:
            item["citation"] = cites
        return item

    def _adopt_stored_us_reports_cite(self) -> None:
        """Take the U.S. Reports cite the opinion database already holds for
        this case.  An opinion saved under its Supreme Court Reporter cite
        gains its U.S. cite later; reading it here means the reader knows the
        official reporter before anything goes looking for it."""
        if self._us_reports_cite:
            return
        scholar_id = self._opinion_scholar_id()
        if not scholar_id or self._app is None:
            return
        try:
            getter = getattr(self._app, "_get_opinion_db", None)
            try:
                db = getter(wait=False) if getter is not None else None
            except TypeError:
                db = getter() if getter is not None else None
            stored = db.stored_citations(scholar_id) if db is not None else []
        except Exception as exc:
            print(f"[db] loading saved parallel citations failed: {exc}")
            return
        for cite in stored:
            normalized = normalized_us_cite(cite)
            if normalized:
                self._us_reports_cite = normalized
                return

    def _is_fed_appx(self) -> bool:
        """True if any known citation places this case in the Federal Appendix
        (a scan-only reporter that Google Scholar seldom has text for)."""
        cites = list(self._header_cites)
        if self._bb.get("cite"):
            cites.append(self._bb["cite"])
        raw = self._item.get("citation") if self._item else None
        if raw:
            cites += raw if isinstance(raw, list) else [raw]
        return any(FED_APPX_RE.search(str(c)) for c in cites)

    # ------------------------------------------------------------------
    # CourtListener-view "PDF" button
    # ------------------------------------------------------------------

    def _remember_resolved_pdf_info(self, item: dict) -> None:
        """Carry back what resolving the PDF URL discovered.  ``_pdf_item``
        hands the resolver a *copy*, so anything it learned — the reporter
        scans on offer, and the U.S. Reports cite of the pages it settled on —
        has to be read off that copy here."""
        choices = item.get("_case_law_pdf_choices") or []
        self._case_law_pdf_choices = list(choices)
        us_cite = item.get("_us_reports_cite") or ""
        if us_cite:
            self._us_reports_cite = us_cite
        self._post(self._refresh_pdf_button)

    def _post_pdf_menu(self) -> None:
        choices = list(getattr(self, "_case_law_pdf_choices", []) or [])
        if len(choices) <= 1:
            self._view_pdf()
            return
        btn = self._active_pdf_button()
        if btn is None:
            return
        menu = tk.Menu(self._win, tearoff=0)
        for choice in choices:
            menu.add_command(
                label=choice.label or choice.cite,
                command=lambda c=choice: self._view_pdf_choice(c),
            )
        try:
            menu.tk_popup(btn.winfo_rootx(), btn.winfo_rooty() + btn.winfo_height())
        finally:
            menu.grab_release()

    def _view_pdf_choice(self, choice: CaseLawPdfChoice) -> None:
        """Open a specific reporter scan chosen from the View PDF menu."""
        try:
            import pypdfium2  # noqa: F401
            from PIL import ImageTk  # noqa: F401
        except ImportError:
            self._pdf_url = choice.url
            if messagebox.askyesno(
                "PDF viewer not installed",
                "Viewing PDFs inside the app needs two Python packages:\n\n"
                "    pip install pypdfium2 Pillow\n\n"
                "Open the PDF in your web browser instead?",
                parent=self._win,
            ):
                webbrowser.open(choice.url)
            return
        self._begin_pdf_switch(choice.url)
        if self._pdf_prefetch is not None and self._pdf_prefetch[1] == choice.url:
            data, url = self._pdf_prefetch
            self._show_pdf(data, url)
            return
        busy = self._active_pdf_button()
        try:
            if busy is not None:
                busy.configure(state="disabled")
        except tk.TclError:
            pass
        self._pdf_url = choice.url
        self._status_var.set(f"Opening PDF for {choice.cite}...")
        client = self._app._get_client()

        def run() -> None:
            try:
                fetched = shared_pdf_bytes(choice.url, client=client,
                                            timeout=30)
                if fetched is None:
                    self._post(
                        self._on_pdf_error,
                        "The source returned something that isn't a PDF.",
                    )
                    return
                data, final_url = fetched
                self._pdf_url = final_url
                self._post(self._show_pdf, data, final_url)
            except Exception as exc:
                self._post(self._on_pdf_error, str(exc))

        threading.Thread(target=run, daemon=True).start()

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

    def _show_pdf_button(self) -> None:
        """Reveal the View PDF button (CourtListener text view), kicking off the
        background PDF search the first time so it ends up enabled or greyed."""
        btn = self._active_pdf_button()
        if btn is None:
            return
        self._pack_courtlistener_action_buttons()
        self._refresh_pdf_button()
        self._locate_pdf()

    def _hide_pdf_button(self) -> None:
        btn = getattr(self, "_pdf_btn", None)
        if btn is not None and btn.winfo_ismapped():
            btn.pack_forget()

    def _can_show_courtlistener(self) -> bool:
        """Whether a CourtListener view is reachable from this Scholar window —
        the original CL opinion it opened from, or a cluster/reporter citation
        to fetch the equivalent."""
        return bool(
            self._cl_parts or self._cl_text is not None
            or self._item.get("cluster_id") or self._item.get("id")
            or (self._bb.get("cite") if getattr(self, "_bb", None) else "")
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
        if getattr(self, "_mode", None) == "scholar":
            return getattr(self, "_toggle_btn", None)
        return getattr(self, "_pdf_btn", None)

    def _refresh_pdf_button(self) -> None:
        btn = self._active_pdf_button()
        if btn is None:
            return
        try:
            if self._pdf_located is True or self._pdf_prefetch is not None:
                choices = getattr(self, "_case_law_pdf_choices", []) or []
                label = "PDF ▾" if len(choices) > 1 else "PDF"
                command = self._post_pdf_menu if len(choices) > 1 else self._view_pdf
                style_ui_button(btn, primary=True)
                btn.configure(state="normal", text=label, command=command)
            elif self._pdf_located is False:
                style_ui_button(btn, primary=False)
                btn.configure(state="disabled", text="No PDF")
            else:
                style_ui_button(btn, primary=False)
                btn.configure(state="disabled", text="Finding PDF...")
            self._apply_button_bar_compact()
        except tk.TclError:
            pass

    def _locate_pdf(self) -> None:
        """Find the opinion's PDF in the background — every PDF path the app
        knows (LOC/GovInfo US Reports, static.case.law, the original court
        source), then CourtListener's stored copy — recording whether one
        exists so the View PDF button is enabled or left greyed out.  Warms the
        bytes for an instant view when that's allowed and the libs are present.
        """
        if self._chromeless and not self._standalone_embed:
            # Rendered inside the floating viewer, which is *showing* the scan:
            # there is no PDF button here to enable, and nothing to look up.
            return
        # A standalone embed is the other case: a reporter window that opened
        # on the text because the citation alone turned up no scan.  The
        # search runs anyway — against the opinion now loaded, which knows the
        # case's parallel citations, its court and its date — and its answer
        # is what the window's P button waits on.
        if (self._pdf_locate_started or self._pdf_prefetch is not None
                or (self._pdf_located is True and self._pdf_url)):
            if self._pdf_prefetch is not None or self._pdf_url:
                self._pdf_located = True
                self._refresh_pdf_button()
            return
        self._pdf_locate_started = True
        client = (self._app._get_client()
                  if self._app._token_var.get().strip() else None)
        item = self._pdf_item()

        def run() -> None:
            url = None
            try:
                url = self._app._resolve_pdf_url(client, item)
                self._remember_resolved_pdf_info(item)
            except Exception as exc:
                print(f"[pdf] resolve failed: {exc}")
            if not url:
                self._post(self._on_pdf_located, False)
                return
            self._pdf_url = url
            # Warm the bytes for an instant view (skipped when a big PDF is
            # already live — prefetch_pdf=False — or the render libs are
            # absent).  A reporter window always warms them: the pages *are*
            # what its P button shows, so there is nothing to defer them for.
            if self._prefetch_ok or self._standalone_embed:
                try:
                    import pypdfium2  # noqa: F401
                    from PIL import ImageTk  # noqa: F401
                    fetched = shared_pdf_bytes(url, client=client,
                                                timeout=30)
                    if fetched is not None:
                        data, final_url = fetched
                        if self._standalone_embed:
                            # The pages go into the window the reader is
                            # reading: measured here, not on the Tk thread
                            # (see pdf_pane.measure_pdf_pages), and kept with the
                            # very bytes they measure.
                            self._pdf_prefetch_meta = (
                                data, pdf_pane.measure_pdf_pages(data))
                        self._pdf_prefetch = (data, final_url)
                        self._pdf_url = final_url
                except ImportError:
                    pass  # no render libs; View PDF will offer the browser
                except Exception as exc:
                    print(f"[pdf] prefetch failed: {exc}")
            self._post(self._on_pdf_located, True)

        threading.Thread(target=run, daemon=True).start()

    def receive_race_scan(self, data: bytes, url: str, page_meta=None,
                          item: "Optional[dict]" = None) -> None:
        """The scan the case's opening was also looking for (see
        _CaseOpenRace) has come, after this text opened: kept for P — in a
        reporter window, put straight into it — as one found by
        :meth:`_locate_pdf` would be.  *item* is what the lookup learned on
        the way (the reporters' scans on offer, the U.S. Reports cite)."""
        try:
            if not self._win.winfo_exists():
                return
        except tk.TclError:
            return
        if item:
            self._remember_resolved_pdf_info(item)
        self._pdf_url = url
        self._pdf_prefetch = (data, url)
        if self._standalone_embed:
            self._pdf_prefetch_meta = (data, page_meta)
        self._on_pdf_located(True)
        if item and item.get("_other_reporters_unasked"):
            self._fill_pdf_choices()

    def _fill_pdf_choices(self) -> None:
        """The scan came from the cited reporter alone (see _CaseOpenRace.
        case_law_scan): find the case's other reporters' scans in the
        background, for the PDF menu.  The scan on offer stays."""
        try:
            client = (self._app._get_client()
                      if self._app._token_var.get().strip() else None)
        except Exception:
            client = None
        item = self._pdf_item()

        def run() -> None:
            try:
                self._app._resolve_pdf_url(client, item)
            except Exception as exc:
                print(f"[pdf] finding the other reporters' scans "
                      f"failed: {exc}")
                return
            choices = list(item.get("_case_law_pdf_choices") or [])
            if len(choices) > len(self._case_law_pdf_choices or []):
                self._post(self._take_pdf_choices, choices)

        threading.Thread(target=run, daemon=True).start()

    def _take_pdf_choices(self, choices: list) -> None:
        self._case_law_pdf_choices = choices
        self._refresh_pdf_button()

    def race_scan_missing(self) -> None:
        """The case's opening found no scan from the citation: look as a text
        window always has, by what the opinion now open says of itself — its
        parallel citations, its court, its date."""
        try:
            if not self._win.winfo_exists():
                return
        except tk.TclError:
            return
        self._pdf_locate_started = False
        self._pdf_prefetch_started = False
        self._locate_pdf()

    def _on_pdf_located(self, found: bool) -> None:
        self._pdf_located = found
        if found and self._pdf_prefetch is not None:
            data, url = self._pdf_prefetch
            key = self._request_pdf_analysis(data, url)
            self._active_pdf_analysis_key = key
        self._refresh_pdf_button()
        self._offer_scan_to_host(found)

    def _offer_scan_to_host(self, found: bool) -> None:
        """Give a reporter window the scan that has just been found for it.

        The window opened on the text because the citation alone turned up no
        PDF; the fuller search behind it has now answered.  Pages go straight
        into the window — its title becomes the case as *these* pages cite it,
        its P button comes alive, and the links and text layer follow when the
        analysis finishes.  An empty answer leaves P where it is, greyed."""
        if not self._standalone_embed:
            return
        window = getattr(self._win, "_window", None)
        if window is None or not hasattr(window, "attach_scan"):
            return
        if not found or self._pdf_prefetch is None:
            try:
                window.no_scan_to_find()
            except tk.TclError:
                pass
            return
        data, url = self._pdf_prefetch
        margin = PdfPane._MARGIN * 3 if is_us_reports_pdf(url) else None
        measured = getattr(self, "_pdf_prefetch_meta", None)
        page_meta = measured[1] if measured and measured[0] is data else None
        try:
            # The handlers go across with the pages: this window was built
            # around a case with no scan, so it has none of its own.
            taken = window.attach_scan(
                data, url, self._scan_window_title(url), margin=margin,
                on_save=self._download_pdf, on_print=self._print_pdf,
                on_cite=self._open_pdf_cite,
                on_cite_browser=self._open_pdf_cite_browser,
                page_meta=page_meta)
        except Exception as exc:
            print(f"[reporter] handing the scan to the window failed: {exc}")
            return
        if not taken:
            return
        # …and this reader now holds the scan those handlers act on.
        self._pdf_bytes = data
        # The pages' own citations, search and parts rail, once read.
        self._request_pdf_analysis(
            data, url,
            callback=lambda result, w=window: self._apply_host_analysis(
                w, result))

    def _apply_host_analysis(self, window, result: dict) -> None:
        try:
            window.apply_analysis(result)
        except Exception as exc:
            print(f"[reporter] attaching the text layer failed: {exc}")

    def _prefetch_pdf(self) -> None:
        """Resolve and fetch the official PDF in the background right after the
        Scholar view opens, caching the bytes so a later 'View PDF' is instant.
        Best-effort: any failure is swallowed and the on-demand path still runs.
        Skipped when the PDF libraries aren't installed."""
        if self._pdf_prefetch_started or self._pdf_locate_started:
            return
        self._pdf_prefetch_started = True
        try:
            import pypdfium2  # noqa: F401
            from PIL import ImageTk  # noqa: F401
        except ImportError:
            return
        client = self._app._get_client()
        if client is None:
            return
        item = self._pdf_item()

        def run() -> None:
            try:
                url = self._app._resolve_pdf_url(client, item)
                self._remember_resolved_pdf_info(item)
                if not url:
                    return
                fetched = shared_pdf_bytes(url, client=client, timeout=30)
                if fetched is not None:
                    data, final_url = fetched
                    self._pdf_prefetch = (data, final_url)
                    self._pdf_url = final_url
                    self._post(self._on_pdf_located, True)
            except Exception as exc:
                print(f"[prefetch] PDF prefetch failed: {exc}")

        threading.Thread(target=run, daemon=True).start()

    def _view_pdf(self) -> None:
        """Show the official PDF of the opinion inside the window — using the
        background-prefetched copy when it's ready, else resolving on demand."""
        try:
            import pypdfium2  # noqa: F401
            from PIL import ImageTk  # noqa: F401
        except ImportError:
            if messagebox.askyesno(
                "PDF viewer not installed",
                "Viewing PDFs inside the app needs two Python packages:\n\n"
                "    pip install pypdfium2 Pillow\n\n"
                "Open the PDF in your web browser instead?",
                parent=self._win,
            ):
                self._open_pdf_in_browser()
            return
        switch_url = (
            self._pdf_prefetch[1]
            if self._pdf_prefetch is not None
            else (self._pdf_url or "")
        )
        self._begin_pdf_switch(switch_url)
        if self._pdf_prefetch is not None:  # warmed in the background already
            data, url = self._pdf_prefetch
            self._pdf_url = url
            self._show_pdf(data, url)
            return
        known_url = self._pdf_url if self._pdf_located is True else None
        client = None if known_url else self._app._get_client()
        self._pdf_url = known_url
        # Disable the control that was clicked while we look (the CL view uses
        # its own View PDF button; the Scholar view reuses the toggle).
        busy = self._active_pdf_button()
        try:
            busy.configure(state="disabled")
        except tk.TclError:
            pass
        self._status_var.set("Locating a PDF of the opinion…")
        item = self._pdf_item()

        def run() -> None:
            try:
                url = known_url or (
                    self._app._resolve_pdf_url(client, item)
                    if client is not None else None
                )
                self._remember_resolved_pdf_info(item)
                if not url:
                    self._post(self._on_pdf_error,
                               "No PDF is available for this opinion.")
                    return
                self._pdf_url = url  # so a fetch failure can offer the browser
                fetched = shared_pdf_bytes(url, client=client, timeout=30)
                if fetched is None:
                    self._post(self._on_pdf_error,
                               "The source returned something that isn't a PDF.")
                    return
                data, final_url = fetched
                self._pdf_url = final_url
                self._post(self._show_pdf, data, final_url)
            except Exception as exc:
                self._post(self._on_pdf_error, str(exc))

        threading.Thread(target=run, daemon=True).start()

    def _show_pdf_floating(self, data: bytes, url: str) -> None:
        """Open the scan in the minimal floating viewer, leaving this window on
        the opinion text.  The reader keeps both: the text where it was and the
        page beside it, opened at the place the text was scrolled to."""
        switch_target = self._consume_pdf_switch_target(url)
        self._pdf_url = url
        self._pdf_bytes = data
        self._pdf_located = True
        margin = PdfPane._MARGIN * 3 if is_us_reports_pdf(url) else None
        title = self._scan_window_title(url)
        win = self._pdf_float_win
        if win is not None and not win.alive():
            win = self._pdf_float_win = None
        try:
            if win is None:
                # Owned by the application, not by this reader: closing the
                # text must leave the scan on screen (the case name on its
                # strip opens the text again).  The reader is only where to
                # put the window.
                win = FloatingPdfWindow(
                    self._float_pdf_master(), data, url, title,
                    anchor=self._float_pdf_anchor(),
                    margin=margin, app=self._app,
                    on_save=self._download_pdf,
                    on_print=self._print_pdf,
                    on_close=self._floating_pdf_closed,
                    on_cite=self._open_pdf_cite,
                    on_cite_browser=self._open_pdf_cite_browser,
                    on_build_text=self._embed_text_reader,
                    on_citation_edited=self._retitle_pdf_float,
                    # The pages are this case's: bookmarked from them, it is
                    # this case that is bookmarked.
                    bookmarks=self,
                )
                self._pdf_float_win = win
                holder = getattr(self._app, "_cited_pdf_windows", None)
                if holder is not None:
                    holder.add(win)     # nothing else holds it once we are gone
            elif not win.showing(url):
                # Another reporter's scan chosen from the PDF ▾ menu replaces
                # what the viewer holds; the same one is only re-surfaced.
                win.set_pdf(data, url, title, margin=margin)
        except Exception as exc:  # pragma: no cover - render/lib failure
            self._pdf_float_win = None
            self._on_pdf_error(str(exc))
            return
        win.surface()
        if switch_target is not None:
            page, y_pt = switch_target
            win.scroll_to_page(page, y_pt)
        # The text view never went away, so put back whichever control was
        # greyed out while the PDF was being fetched.
        self._refresh_pdf_button()
        self._status_var.set(
            "Showing the official PDF in its own window "
            f"({ACCEL}+W closes it)."
        )
        self._active_pdf_analysis_key = self._request_pdf_analysis(
            data, url,
            lambda result, w=win, u=url: (
                w.apply_analysis(result), w.set_title(self._scan_window_title(u))
            ),
        )

    def _retitle_pdf_float(self) -> None:
        """Rename the viewer holding this window's scan — after the citation
        was edited, here or in the text beside the scan."""
        win = getattr(self, "_pdf_float_win", None)
        url = getattr(self, "_pdf_url", "") or ""
        if win is None or not url:
            return
        try:
            if win.alive():
                win.set_title(self._scan_window_title(url))
        except tk.TclError:
            pass

    def _scan_window_title(self, url: str) -> str:
        """What to call a floating viewer showing this scan: the case in
        Bluebook form, cited to the reporter these pages actually print rather
        than to every parallel reporter the case carries."""
        edited = getattr(self, "_base_citation_override", "")
        if edited:
            return edited       # the reader's own citation, as written
        item = scan_citation_item(
            self._filename_item(), url, self._shown_us_reports_cite())
        return (bluebook_display_name(item)
                or self._title_citation() or self._win.title())

    def _embed_text_reader(self, host):
        """Render this opinion inside the floating viewer — what its T button
        shows in place of the scan.

        Built from the ingredients this window already holds, so the text
        appears at once and nothing is fetched a second time; the copy is
        chromeless, taking its controls from the viewer's own strip.

        The scan on show and this window's analysis of it go across too — that
        analysis carries the alignment between the opinion and the pages, which
        is what lets the viewer's T and P keep the reader's place."""
        kwargs: dict = {"item": dict(self._item), "prefetch_pdf": False,
                        "chromeless": True}
        if self._pdf_bytes is not None and self._pdf_url:
            kwargs["initial_pdf"] = (self._pdf_bytes, self._pdf_url)
            kwargs["initial_pdf_analysis"] = self._pdf_analysis_for(
                self._pdf_url)
        if self._cl_primary:
            kwargs.update(cl_text=self._cl_text, cl_parts=self._cl_parts,
                          cl_blocks=self._cl_blocks)
            if self._primary_source_kind == "case_law":
                kwargs.update(
                    primary_source_label=self._primary_source_label,
                    primary_source_url=self._primary_source_url,
                    primary_source_kind="case_law",
                    history_pdf_url=self._history_pdf_url,
                )
            url, html = "", ""
        else:
            url, html = self._scholar_url, self._history_html
        return _ScholarTextWindow(host, self._app, url, html, **kwargs)

    def _float_pdf_master(self):
        """The window that owns a floating viewer's lifetime: the application
        root, so the viewer survives this reader being closed."""
        app = self._app
        root = getattr(app, "root", None) if app is not None else None
        if root is not None:
            return root
        try:
            return self._win.winfo_toplevel()
        except (AttributeError, tk.TclError):
            return self._win

    def _float_pdf_anchor(self):
        """The window a floating viewer opens beside — this reader."""
        try:
            return self._win.winfo_toplevel()
        except (AttributeError, tk.TclError):
            return None

    def _text_view_alive(self) -> bool:
        try:
            return bool(self._win.winfo_exists())
        except (AttributeError, tk.TclError):
            return False

    def _floating_pdf_closed(self, win) -> None:
        if self._pdf_float_win is win:
            self._pdf_float_win = None
        holder = getattr(self._app, "_cited_pdf_windows", None)
        if holder is not None:
            holder.discard(win)

    def _show_pdf(self, data: bytes, url: str) -> None:
        self._show_pdf_floating(data, url)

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

    def _pdf_print_header(self, data: bytes) -> tuple[bool, str]:
        """(whiten the redaction boxes?, the running head to re-letter).

        A redacted case.law scan has its black bars erased for paper — they
        waste ink — and the reporter citation the redaction took off the
        running head put back.  Saving and printing want the same answer."""
        whiten = is_redacted_case_pdf(self._pdf_url)
        if not whiten:
            return False, ""
        cite_hint = next(
            (c.cite for c in getattr(self, "_case_law_pdf_choices", []) or []
             if getattr(c, "url", None) == self._pdf_url), "")
        try:
            return True, print_citation.case_law_print_citation(
                data, self._pdf_url, item=getattr(self, "_item", None),
                cite_hint=cite_hint, client=client_for_window(self._app))
        except Exception as exc:
            print(f"[pdf] header citation failed: {exc}")
        return True, ""

    def _download_pdf(self, pane: "Optional[PdfPane]" = None) -> None:
        """Save the PDF being viewed — the pages as the viewer shows them,
        cropped and re-centred, redactions whitened, which is the same file
        Print produces.  ``pane`` names the rendering when it is not this
        window's own (the floating viewer saves the page it is showing)."""
        data = getattr(self, "_pdf_bytes", None)
        if not data:
            return
        parent = self._live_parent()
        default = build_default_filename(self._pdf_filename_item())
        path = filedialog.asksaveasfilename(
            defaultextension=".pdf",
            filetypes=[("PDF files", "*.pdf"), ("All files", "*.*")],
            initialfile=f"{default}.pdf",
            title="Download Opinion PDF",
            parent=parent,
        )
        if not path:
            return
        whiten, header = self._pdf_print_header(data)
        try:
            pdf_printing.write_output_pdf(
                path, data, pane, whiten=whiten, header=header,
                clean_borders=not is_us_reports_pdf(self._pdf_url))
        except Exception as exc:
            messagebox.showerror("Download PDF", str(exc), parent=parent)
            return
        self._safe_status(f"Saved PDF to {path}")

    def _print_pdf(self, pane: "Optional[PdfPane]" = None) -> None:
        """Print the PDF currently being viewed — the re-spaced/centered
        rendering shown on screen, falling back to the original scan.  A
        redacted case.law scan gets its black redaction boxes whitened so
        they don't waste ink on paper, and its running-head line re-lettered
        with the Bluebook citation the redaction took away.

        ``pane`` names the rendering to print when it is not this window's own
        — the floating viewer prints the page it is showing."""
        data = getattr(self, "_pdf_bytes", None)
        if not data:
            return
        whiten, header = self._pdf_print_header(data)
        # Name the print file the same as "Download PDF" would, so a Save-As
        # from the viewer already carries the Bluebook citation.
        path = named_temp_pdf_path(
            build_default_filename(self._pdf_filename_item()))
        pdf_printing.write_output_pdf(
            path, data, pane, whiten=whiten, header=header,
            clean_borders=not is_us_reports_pdf(self._pdf_url))
        print_pdf_file(self._live_parent(), path, self._safe_status)

    def _open_pdf_cite(self, action: tuple, snippet: str) -> None:
        """Follow a citation clicked on a page of the PDF.  A reader working
        through a scan wants the cited opinion as it was printed, so its own
        PDF is looked for first and opened in a viewer of its own; a citation
        with no scan anywhere falls back to the text, as before."""
        if self._app is None:
            open_citation_in_browser(action, snippet)
            return
        parent = self._live_parent()
        # A reporter's name the opinion's own year says which series it is:
        # "4 Washington, 380" in 1873 is Washington's Circuit Court Reports.
        kind, value = action if isinstance(action, tuple) else ("", "")
        if kind == "cite":
            cite, at, pin = str(value).partition("@")
            action = ("cite", _cite_for_era(
                cite, (getattr(self, "_bb", None) or {}).get("year", ""))
                + at + pin)
        opened = self._app.open_cited_case_pdf(
            parent, action, snippet, self._safe_status,
            fallback=lambda: _follow_brief_action(
                self._app, parent, action, self._safe_status, snippet=snippet),
            context_name=(getattr(self, "_bb", None) or {}).get(
                "name", ""),
            race=True, prefer_scan=True,
            context_year=(getattr(self, "_bb", None) or {}).get("year", ""),
        )
        if not opened:      # not a case citation — a statute, a rule, a docket
            _follow_brief_action(self._app, parent, action,
                                 self._safe_status, snippet=snippet)

    def _open_pdf_cite_browser(self, action: tuple, snippet: str) -> None:
        open_citation_in_browser(action, snippet)

    def _on_pdf_error(self, msg: str) -> None:
        if self._mode == "courtlistener":
            # Failure came from the CL view's View PDF button — restore it
            # rather than turning the Scholar toggle into a "PDF".
            self._refresh_pdf_button()
        else:
            if not self._pdf_url:
                self._pdf_located = False
            self._refresh_pdf_button()
        self._status_var.set(f"PDF: {msg}")
        if self._pdf_url and messagebox.askyesno(
            "PDF", f"{msg}\n\nOpen the PDF in your web browser instead?",
            parent=self._win,
        ):
            webbrowser.open(self._pdf_url)
        elif not self._pdf_url:
            messagebox.showinfo("PDF", msg, parent=self._win)

    def _open_pdf_in_browser(self) -> None:
        """Resolve the PDF URL in the background and open it in the browser."""
        if self._pdf_url and self._pdf_located is True:
            webbrowser.open(self._pdf_url)
            self._status_var.set("Opened the PDF in your browser.")
            return
        client = self._app._get_client()
        if client is None:
            return
        self._status_var.set("Locating a PDF of the opinion…")
        item = self._pdf_item()

        def run() -> None:
            try:
                url = self._app._resolve_pdf_url(client, item)
                self._remember_resolved_pdf_info(item)
            except Exception:
                url = None
            self._post(self._after_resolve_for_browser, url)

        threading.Thread(target=run, daemon=True).start()

    def _after_resolve_for_browser(self, url: Optional[str]) -> None:
        if url:
            webbrowser.open(url)
            self._status_var.set("Opened the PDF in your browser.")
        else:
            self._status_var.set("No PDF is available for this opinion.")
            messagebox.showinfo(
                "PDF", "No PDF is available for this opinion.", parent=self._win)


# Cross-references in the U.S. Code's own style: "section 3142(f) of
# title 18", "section 102 of this title" (resolved against the open doc).
_USC_XREF_RE = re.compile(
    r"\bsections?\s+(\d+[a-zA-Z0-9]*(?:[-–—]\d+[a-zA-Z0-9]*)?)"
    r"((?:\((?:\d{1,3}|[ivxIVX]{2,4}|[a-zA-Z]{1,3})\))*)"
    r"\s+of\s+(?:[Tt]itle\s+(\d{1,2})|this\s+title)",
    re.IGNORECASE,
)

# Bare section references inside a C.F.R. provision ("§ 1614.106(a)"),
# resolved against the open title.
_CFR_SECREF_RE = re.compile(
    r"§§?\s*(\d+[a-zA-Z]?\.\d+[a-zA-Z0-9]*)"
    r"((?:\((?:\d{1,3}|[ivxIVX]{2,4}|[a-zA-Z]{1,3})\))*)"
)

_SPOTLIGHT_CASE_ACTIONS = frozenset(("cite", "engrep", "recap", "fedcas",
                                     "sec"))


def _spotlight_case_action(
    query: str,
) -> Optional[tuple[int, int, tuple[str, str]]]:
    """Return Spotlight's one unambiguous case action from the shared
    opinion/brief citation detector.

    Spotlight falls back to its ordinary results dropdown when the text has no
    case citation or has multiple case citations.  Filtering to case actions
    is important because statute and rule queries have their own earlier route.
    """
    try:
        cases = [
            (start, end, action)
            for start, end, action in detect_brief_links(query or "")
            if action[0] in _SPOTLIGHT_CASE_ACTIONS
        ]
    except Exception:
        # A convenience detector should never prevent the existing permissive
        # hand-typed parser and case-name search from getting their chance.
        return None
    return cases[0] if len(cases) == 1 else None


# Registry of statute/rule sources, keyed by the action `kind` carried on a
# citation link.  Each module exposes the same contract (a CITE_RE,
# cite_spec/spec_label, load_section(title, section), and a Doc with
# paras/label/source_name/source_note/url/kind/bluebook_cite/neighbors), so
# one viewer serves them all.  ``_SOURCE_HOST`` is only the name shown in the
# "Fetching … from <host>" status line.
_STATUTE_SOURCES: dict[str, object] = {
    "usc": us_code,
    "cfr": ecfr,
    "rule": fed_rules,
    "statestat": state_statutes,  # in-app state statutes (CA; more to follow)
    "const": constitution,        # U.S. Constitution (bundled text)
}
_SOURCE_HOST: dict[str, str] = {
    "usc": "uscode.house.gov",
    "cfr": "ecfr.gov",
    "rule": "law.cornell.edu",
    "statestat": "the official source",
    "const": "the U.S. Constitution",
}


def _fetch_statute_window(parent: tk.Misc, kind: str, spec: str,
                          status=lambda _s: None, *, app=None,
                          on_missing=None, on_unreachable=None) -> None:
    """Fetch a statute, regulation or federal rule section in a background
    thread and open a _StatuteWindow over `parent` when it arrives.

    ``on_missing`` receives a message for the reader when the section can't
    be opened — "No such provision found: 42 U.S.C. § 99999." when the
    source has no such section, or what went wrong when the source itself
    failed — so a citation never ends in silence.  Left out, as by a link
    clicked in a case or a brief, the message is told as one typed into
    Spotlight is.  ``on_unreachable``, when given, takes the second kind of
    message instead: the section may well exist, and its official page may
    open where the app's own request could not."""
    mod = _STATUTE_SOURCES[kind]
    host = _SOURCE_HOST.get(kind, "the source")
    title, section, subs = spec.split(":", 2)
    label = mod.spec_label(spec)
    if on_missing is None:
        on_missing = getattr(app, "_notify_lookup_miss", None)

    def safe_status(s: str) -> None:
        try:
            status(s)
        except tk.TclError:
            pass  # the window owning the status display was closed

    def post(fn, *args) -> None:
        try:
            parent.after(0, fn, *args)
        except tk.TclError:
            pass

    safe_status(f"Fetching {label} from {host}…")

    def run() -> None:
        try:
            doc = mod.load_section(title, section)
        except Exception as exc:
            # A LookupError is the source saying there is no such section;
            # anything else is the source (or the network) failing.
            message = (f"No such provision found: {label}."
                       if isinstance(exc, LookupError)
                       else f"Couldn't open {label}: {exc}")
            post(safe_status, message)
            if on_unreachable is not None and not isinstance(exc, LookupError):
                post(on_unreachable, message)
            elif on_missing is not None:
                post(on_missing, message)
            return

        def show() -> None:
            safe_status(f"{label} loaded.")
            _StatuteWindow(
                parent, doc, tuple(s for s in subs.split(",") if s),
                app=app,
            )

        post(show)

    threading.Thread(target=run, daemon=True).start()


def _open_statute_action(parent: tk.Misc, action: tuple[str, str],
                         status=lambda _s: None, *, app=None,
                         on_missing=None, on_unreachable=None) -> None:
    """Carry out a parsed statute-lookup action: open the in-app viewer, or —
    for a state we only link out to (N.Y., Tex., other states) — open the
    official source in the browser.  ``on_missing``, ``on_unreachable``:
    see :func:`_fetch_statute_window`."""
    kind, value = action
    if kind == "browse":
        webbrowser.open(value)
        status("Opened in your browser.")
        return
    if kind in ("statpdf", "frpdf"):
        pdf_window.open_statute_pdf(parent, value, status, app=app)
        return
    if kind == "leghist":
        open_leghist(parent, value, status, app=app)
        return
    extra = ({} if on_unreachable is None
             else {"on_unreachable": on_unreachable})
    _fetch_statute_window(parent, kind, value, status, app=app,
                          on_missing=on_missing, **extra)


def _choose_cited_case(parent: tk.Misc, cite: str,
                       cases: "list[dict]",
                       bring_to_front=None, name: str = "") -> "Optional[dict]":
    """Several cases bear one citation and nothing typed says which — let the
    reader pick, as :func:`choose_eng_rep_case` does for an E.R. page.
    *cases* are ``{"name", "year"}`` (see :func:`cases_bearing_citation`).
    *bring_to_front* puts the dialog in front of whatever the reader went to
    while the lookup ran: it comes up seconds after Spotlight closed, and
    Windows keeps a program that is not in front from putting itself there.
    *name*, the name the citation came with, where none of *cases* answers
    to it: the dialog says there is no exact match, and lists the case or
    cases bearing the citation — one may be it by another name (see
    cases_by_another_name).  Returns the chosen case, or None if cancelled
    or closed."""
    unmatched = bool(name) and not any(
        answers_to_name(name, case["name"]) for case in cases)
    dlg = ui_toplevel(parent)
    ensure_modern_ttk_styles(dlg)
    dlg.title(f"{cite} — no exact match" if unmatched
              else f"{cite} — {len(cases)} cases")
    dlg.geometry("640x380")
    # Spotlight leaves the main window withdrawn: a dialog transient to (or
    # grabbing against) a hidden window stays invisible.
    if parent.winfo_viewable():
        dlg.transient(parent)
    if unmatched:
        some = len(cases) > 1
        for text, size, pady, style in (
                (f"No exact match for “{name}” was found.", 13, (12, 0),
                 {"weight": "bold"}),
                (f"The following case{'s' if some else ''} "
                 f"{'have' if some else 'has'} this citation, {cite}. "
                 "Open one, or cancel:", 12, (2, 0), {"muted": True})):
            label = ui_label(dlg, text, size=size, anchor="w", **style)
            # A caption runs long ("Butchers' Benevolent Ass'n of New
            # Orleans v. Crescent City Live-Stock Landing & …").
            label.configure(wraplength=600, justify="left")
            label.pack(anchor="w", fill="x", padx=14, pady=pady)
    else:
        ui_label(dlg, f"{len(cases)} cases are reported at {cite}. "
                      "Pick one:",
                 size=13, weight="bold", anchor="w").pack(
            anchor="w", fill="x", padx=14, pady=(12, 0))
    box = ui_frame(dlg, card=True)
    box.pack(fill="both", expand=True, padx=12, pady=(8, 8))
    sb_style = ("Modern.Vertical.TScrollbar" if widgets.CTK_AVAILABLE
                else "Vertical.TScrollbar")
    lb_kw = dict(activestyle="dotbox", borderwidth=0, highlightthickness=0)
    if widgets.CTK_AVAILABLE:
        lb_kw.update(bg=UI["window"], fg=UI["text"],
                     selectbackground=UI["selection"],
                     selectforeground=UI["text"], font=("TkDefaultFont", 11))
    lb = tk.Listbox(box, **lb_kw)
    sb = ttk.Scrollbar(box, orient="vertical", command=lb.yview, style=sb_style)
    lb.configure(yscrollcommand=sb.set)
    pad = 8 if widgets.CTK_AVAILABLE else 0
    sb.pack(side="right", fill="y", pady=pad, padx=(0, pad))
    lb.pack(side="left", fill="both", expand=True, padx=(pad, 0), pady=pad)
    for case in cases:
        lb.insert("end", f"{case['name']}  ·  {case['year']}"
                  if case.get("year") else case["name"])
    lb.selection_set(0)
    chosen: dict[str, "Optional[dict]"] = {"case": None}

    def ok() -> None:
        sel = lb.curselection()
        chosen["case"] = cases[sel[0]] if sel else None
        dlg.destroy()

    def cancel() -> None:
        chosen["case"] = None
        dlg.destroy()

    lb.bind("<Double-Button-1>", lambda _e: ok())
    btns = ui_frame(dlg)
    btns.pack(fill="x", padx=14, pady=(0, 12))
    ui_button(btns, "Open", command=ok, primary=True, width=92).pack(side="right")
    ui_button(btns, "Cancel", command=cancel, width=88).pack(side="right", padx=8)
    dlg.bind("<Return>", lambda _e: ok())
    dlg.bind("<Escape>", lambda _e: cancel())
    dlg.update_idletasks()
    dlg.deiconify()
    dlg.lift()
    if bring_to_front is not None:
        bring_to_front(dlg)
    dlg.focus_force()
    lb.focus_set()
    try:
        dlg.grab_set()
    except tk.TclError:
        pass
    parent.wait_window(dlg)
    return chosen["case"]


class _SlipTextWindow:
    """The copyable-text view of a slip opinion: the PDF converted to clean
    text (running heads and page numbers stripped, paragraphs rebuilt — see
    :func:`slip_opinion.to_clean_text`) in a selectable Text widget, for the
    copy-paste convenience a rendered PDF page can't give."""

    def __init__(
        self, parent: tk.Misc, title: str, text: str, *, app=None,
        bookmarks=None,
    ) -> None:
        self._app = app
        self._title = title
        self._source_text = text
        # The slip opinion this is the text of: bookmarking the text
        # bookmarks it.
        self._bookmarks = bookmarks
        win = secondary_view_host(parent, app)
        ensure_modern_ttk_styles(win)
        win.title(f"{title} — Text")
        win.geometry(fit_toplevel_geometry(win, 760, 680,
                                           min_width=420, min_height=300))
        win.minsize(420, 300)
        self._win = win
        self._window_menubar = install_window_menubar(app, win)

        frame = ttk.Frame(win)
        frame.pack(fill="both", expand=True, padx=8, pady=(8, 4))
        body = tk.Text(frame, wrap="word", font=("Georgia", _OPINION_FONT_PT),
                       padx=14, pady=10, undo=False)
        vsb = ttk.Scrollbar(frame, orient="vertical", command=body.yview)
        body.configure(yscrollcommand=vsb.set)
        vsb.pack(side="right", fill="y")
        body.pack(side="left", fill="both", expand=True)
        body.insert("1.0", text)
        body.config(state="disabled")  # selectable & copyable, not editable
        self._text = body
        bind_text_scroll_keys(win, body)

        btns = ui_frame(win)
        btns.pack(fill="x", padx=12, pady=(0, 10))
        ui_button(btns, "Copy All", primary=True, width=100,
                  command=self._copy_all).pack(side="right")
        self._status_var = tk.StringVar(value=f"{len(text):,} characters")
        install_status_label(btns, self._status_var, padx=(0, 0))
        win.bind("<Control-a>", self._select_all)
        if app is not None and hasattr(app, "register_secondary_window"):
            def reopen(parent=None, app=app, source=self) -> None:
                _SlipTextWindow(
                    app.root if parent is None else parent,
                    source._title, source._source_text, app=app,
                    bookmarks=source._bookmarks,
                )
            app.register_secondary_window(
                self, win, f"slip-text:{id(self)}", f"{title} — Text",
                reopen,
            )

    def _bookmark_descriptor(self) -> Optional[dict]:
        owner = self._bookmarks
        return owner._bookmark_descriptor() if owner is not None else None

    def _toggle_bookmark(self) -> None:
        if self._bookmarks is not None:
            self._bookmarks._toggle_bookmark()

    def _select_all(self, _e=None) -> str:
        self._text.tag_add("sel", "1.0", "end-1c")
        return "break"

    def _copy_all(self) -> None:
        try:
            self._win.clipboard_clear()
            self._win.clipboard_append(self._text.get("1.0", "end-1c"))
            self._status_var.set("Copied the full text to the clipboard.")
        except tk.TclError:
            pass


def _build_pdf_parts_nav(parent, sections: list, goto) -> ttk.Frame:
    """A slim strip listing a PDF's detected opinion parts (from
    slip_opinion.detect_sections), each colored by kind; clicking a label
    calls ``goto(page, y_pt)``.  The caller packs the returned frame.

    A part that opens partway down a page — the previous opinion running on
    above it — carries the height of its opening line, and the click goes
    there rather than to the top of the page (see ``SlipSection.start_at``)."""
    nav = ttk.Frame(parent, padding=(6, 4))
    ttk.Label(nav, text="Parts", font=("TkDefaultFont", 9, "bold"),
              anchor="w").pack(fill="x", pady=(2, 4))
    for sec in sections:
        target = getattr(sec, "start_at", None) or (sec.start_page, None)
        lbl = tk.Label(
            nav, text=sec.label, anchor="w", justify="left",
            wraplength=150, cursor="hand2",
            foreground=PDF_PART_COLORS.get(sec.kind, "#333333"),
            font=("TkDefaultFont", 9, "underline"),
        )
        lbl.pack(fill="x", pady=2)
        lbl.bind("<Button-1>", lambda _e, t=target: goto(*t))
        page_no = tk.Label(nav, text=f"p. {target[0] + 1}",
                           anchor="w", foreground="#999999",
                           font=("TkDefaultFont", 8))
        page_no.pack(fill="x", padx=(8, 0))
    return nav


class _SlipOpinionWindow:
    """Viewer for a Supreme Court slip opinion straight from supremecourt.gov.

    Shows the official PDF in the cropped, zoomable pane.  Citations in the
    text are made clickable, styled as light-blue *text* rather than highlight
    boxes (``link_style="recolor"``) — the same actions as everywhere else
    (cases via Scholar/CourtListener, statutes in the statute viewer).  The
    opinion's parts (Syllabus, Opinion of the Court, each concurrence and
    dissent) are detected from the slip's running heads and listed in a strip
    on the right for one-click jumps; "Show as Text" opens the copyable-text
    conversion."""

    def __init__(self, parent: tk.Misc, url: str, title: str,
                 status=lambda _s: None, *, app=None,
                 description: str = "") -> None:
        self._url = url
        # A link into a larger PDF — a writing in a preliminary print's
        # orders section — names its page with "#page=N".
        self._start_page = pdf_link_page_index(url)
        self._title = title
        self._description = description
        self._app = app
        self._ext_status = status
        self._bytes: Optional[bytes] = None
        self._pages: Optional[list] = None   # extracted glyph data
        self._clean_text: Optional[str] = None
        self._pane: Optional[PdfPane] = None

        win = case_view_host(parent, app)
        ensure_modern_ttk_styles(win)
        win.title(f"{title} — Slip Opinion")
        win.geometry(fit_toplevel_geometry(win, 980, 900,
                                           min_width=560, min_height=360))
        win.minsize(560, 360)
        self._win = win
        self._history_menubar = install_history_menubar(app, win)

        top = ui_frame(win)
        top.pack(fill="x", padx=12, pady=(12, 4))
        ui_label(top, title, size=14, weight="bold", anchor="w").pack(
            side="left", fill="x", expand=True)

        btns = ui_frame(win)
        btns.pack(fill="x", side="bottom", padx=12, pady=(0, 10))
        ui_button(btns, "Download PDF", primary=True, width=124,
                  command=self._download).pack(side="right")
        ui_button(btns, "Show as Text…", width=124,
                  command=self._show_text).pack(side="right", padx=(0, 6))
        ui_button(btns, "Print…", width=90,
                  command=self._print).pack(side="right", padx=(0, 6))
        ui_button(btns, "−", width=42,
                  command=lambda: self._zoom(-1)).pack(side="left")
        ui_button(btns, "+", width=42,
                  command=lambda: self._zoom(+1)).pack(side="left",
                                                        padx=(6, 10))
        hist_btn = history_button(app, btns)
        if hist_btn is not None:
            hist_btn.pack(side="left", padx=(0, 8))
        self._status_var = tk.StringVar(value="Loading the slip opinion…")
        install_status_label(btns, self._status_var)

        body = ui_frame(win)
        body.pack(fill="both", expand=True)
        self._body = body
        # The parts strip is packed on the right once sections are detected.
        self._nav: Optional[ttk.Frame] = None

        for seq in ("<Control-plus>", "<Control-equal>", "<Control-KP_Add>"):
            win.bind(seq, lambda _e: self._zoom(+1))
        for seq in ("<Control-minus>", "<Control-KP_Subtract>"):
            win.bind(seq, lambda _e: self._zoom(-1))
        win.bind("<Control-0>", lambda _e: self._zoom(0))
        bind_reader_scroll_keys(
            win,
            lambda direction: (
                self._pane.scroll_key(direction)
                if self._pane is not None else False
            ),
        )
        bind_reader_page_keys(
            win,
            lambda direction: (
                self._pane.turn_page(direction)
                if self._pane is not None else False
            ),
        )

        if app is not None and hasattr(app, "record_case_view"):
            def reopen(
                parent=None, app=app, url=url, title=title,
                description=description,
            ):
                _SlipOpinionWindow(
                    app.root if parent is None else parent,
                    url, title, app=app, description=description,
                )
            key, label = f"slip:{url}", f"{title} (slip op.)"
            app.record_case_view(key, label, reopen)
            if hasattr(app, "register_secondary_window"):
                app.register_secondary_window(self, self._win, key, label,
                                              reopen)

        self._fetch()

    def _bookmark_descriptor(self) -> Optional[dict]:
        if self._app is None:
            return None
        return {
            "key": f"slip:{self._url}",
            "label": f"{self._title} (slip op.)",
            "noun": "case",
            "payload": {
                "type": "slip", "url": self._url, "title": self._title,
                "description": self._description,
            },
        }

    def _toggle_bookmark(self) -> None:
        app = self._app
        if app is None or not hasattr(app, "is_bookmarked"):
            return
        desc = self._bookmark_descriptor()
        if not desc:
            return
        if app.is_bookmarked(desc["key"]):
            app.remove_bookmark(desc["key"])
            bookmark_pdf_delete(self._url)   # drop the saved local copy
        else:
            bookmark_pdf_save(self._url, self._bytes)  # save a local copy
            app.add_bookmark(desc)

    # -- shell plumbing ------------------------------------------------------

    def _post(self, fn, *args) -> None:
        try:
            self._win.after(0, fn, *args)
        except tk.TclError:
            pass

    def _zoom(self, delta: int) -> None:
        if self._pane is not None:
            self._pane.zoom(delta)
            self._status_var.set(f"Zoom: {self._pane.zoom_percent()}%")

    def _download(self) -> None:
        if not self._bytes:
            return
        safe = re.sub(r"[^\w.-]+", "_", self._title).strip("_") or "slip_opinion"
        path = filedialog.asksaveasfilename(
            defaultextension=".pdf",
            filetypes=[("PDF files", "*.pdf"), ("All files", "*.*")],
            initialfile=f"{safe}.pdf", title="Download PDF", parent=self._win,
        )
        if not path:
            return
        try:
            # The pages as this window shows them — the same file Print makes.
            pdf_printing.write_output_pdf(path, self._bytes, self._pane)
            self._status_var.set(f"Saved PDF to {path}")
        except Exception as exc:
            messagebox.showerror("Download PDF", str(exc), parent=self._win)

    def _print(self) -> None:
        if not self._bytes:
            return
        # Same file name "Download PDF" would offer for this slip opinion.
        stem = re.sub(r"[^\w.-]+", "_", self._title).strip("_") or "slip_opinion"
        path = named_temp_pdf_path(stem)
        pdf_printing.write_output_pdf(path, self._bytes, self._pane)
        print_pdf_file(self._win, path, self._status_var.set)

    # -- load / analyze ------------------------------------------------------

    def _fetch(self) -> None:
        try:
            import pypdfium2  # noqa: F401
            from PIL import ImageTk  # noqa: F401
        except ImportError:
            if messagebox.askyesno(
                "PDF viewer not installed",
                "Viewing PDFs inside the app needs two Python packages:\n\n"
                "    pip install pypdfium2 Pillow\n\n"
                "Open the slip opinion in your web browser instead?",
                parent=self._win,
            ):
                webbrowser.open(self._url)
            self._win.destroy()
            return

        def run() -> None:
            # Bookmarked slip opinions keep a local copy — reopen from it.
            if (self._app is not None and hasattr(self._app, "is_bookmarked")
                    and self._app.is_bookmarked(f"slip:{self._url}")):
                cached = bookmark_pdf_read(self._url)
                if cached is not None:
                    self._post(self._show, cached)
                    return
            try:
                # A #page= link counts the PDF's pages as published, cover
                # and all.
                fetched = pdf_fetch.fetch_pdf_bytes(
                    self._url, timeout=45,
                    keep_cover=bool(self._start_page))
                if fetched is None:
                    raise RuntimeError("supremecourt.gov did not return a PDF")
                data, final_url = fetched
                self._url = final_url
            except Exception as exc:
                self._post(self._error, f"Could not load the opinion: {exc}")
                return
            self._post(self._show, data)

        threading.Thread(target=run, daemon=True).start()

    def _error(self, msg: str) -> None:
        self._status_var.set(msg)
        try:
            if messagebox.askyesno(
                "Slip opinion", msg + "\n\nOpen it in your browser instead?",
                parent=self._win,
            ):
                webbrowser.open(self._url)
        except tk.TclError:
            pass

    def _show(self, data: bytes) -> None:
        self._bytes = data
        try:
            width = max(560, self._win.winfo_width() - 220)
        except tk.TclError:
            width = 800
        try:
            pane = PdfPane(
                self._body, data, width=width,
                link_style="recolor", uniform_crop=True,
            )
        except Exception as exc:
            self._error(f"Could not render the PDF: {exc}")
            return
        self._pane = pane
        pane.pack(side="left", fill="both", expand=True, padx=8, pady=4)
        if self._start_page:
            # After the pages are laid out: a pane scrolled before its first
            # layout has nowhere to go.
            self._win.after(
                150, lambda: pane.scroll_to_page(self._start_page))
        self._status_var.set(
            "Scanning for citations and separate opinions…")
        threading.Thread(target=self._analyze, args=(data,),
                         daemon=True).start()

    def _analyze(self, data: bytes) -> None:
        """Worker: extract the text layer once; build citation links and the
        section list from it."""
        try:
            pages, italics = extract_pdf_text_and_style(data)
        except Exception as exc:
            print(f"[slip] text extraction failed: {exc}")
            pages, italics = [], []
        links: dict = {}
        quiet: set = set()
        sections: list = []
        if pages:
            try:
                links, quiet = citation_links_from_visible_pdf_text(
                    data, pages, italics)
            except Exception as exc:
                print(f"[slip] citation scan failed: {exc}")
            try:
                sections = slip_opinion.detect_sections(pages)
            except Exception as exc:
                print(f"[slip] section detection failed: {exc}")
        self._post(self._analyzed, pages, links, sections, quiet)

    def _analyzed(self, pages: list, links: dict, sections: list,
                  quiet: "set[int] | None" = None) -> None:
        if self._pane is None:
            return
        self._pages = pages
        self._pane.enable_find(pages)
        if links:
            self._pane.set_citation_links(
                links, self._open_cite, self._open_cite_browser,
                quiet_pages=quiet)
        self._build_nav(sections)
        n = sum(len(v) for v in links.values())
        bits = []
        if n:
            bits.append(f"{n} citation link{'s' if n != 1 else ''} "
                        "(shown in blue)")
        if len(sections) > 1:
            bits.append(f"{len(sections)} opinion parts")
        if pages:
            bits.append(f"{ACCEL}-F to search; drag to select text")
        self._status_var.set("; ".join(bits) or "Slip opinion loaded.")

    def _build_nav(self, sections: list) -> None:
        """The right-hand strip listing the opinion's parts; clicking one
        scrolls the PDF to that part's first page."""
        if len(sections) < 2 or self._pane is None:
            return
        nav = _build_pdf_parts_nav(self._body, sections, self._goto_page)
        nav.pack(side="right", fill="y", padx=(0, 8), pady=4)
        self._nav = nav

    def _goto_page(self, page: int, y_pt: Optional[float] = None) -> None:
        if self._pane is not None:
            self._pane.scroll_to_page(page, y_pt)

    # -- citation dispatch ----------------------------------------------------

    def _open_cite(self, action: tuple, snippet: str) -> None:
        if self._app is not None:
            _follow_brief_action(self._app, self._win, action,
                                 self._status_var.set, snippet=snippet)
        else:
            open_citation_in_browser(action, snippet)

    def _open_cite_browser(self, action: tuple, snippet: str) -> None:
        open_citation_in_browser(action, snippet)

    # -- text view -------------------------------------------------------------

    def _show_text(self) -> None:
        if self._clean_text is not None:
            _SlipTextWindow(
                self._win, self._title, self._clean_text, app=self._app,
                bookmarks=self,
            )
            return
        if not self._pages:
            self._status_var.set(
                "The text layer isn't ready yet — try again in a moment.")
            return
        self._status_var.set("Converting the PDF to text…")

        def run() -> None:
            try:
                text = slip_opinion.to_clean_text(self._pages)
            except Exception as exc:
                self._post(self._status_var.set, f"Text conversion failed: {exc}")
                return
            if self._description:
                text = (f"{self._title}\n\n{self._description}\n\n"
                        f"{'—' * 30}\n\n{text}")
            self._clean_text = text
            self._post(self._open_text_window)

        threading.Thread(target=run, daemon=True).start()

    def _open_text_window(self) -> None:
        self._status_var.set("Text ready.")
        if self._clean_text is not None:
            _SlipTextWindow(
                self._win, self._title, self._clean_text, app=self._app,
                bookmarks=self,
            )


# ---------------------------------------------------------------------------
# Open Brief — follow a highlighted citation to its source
# ---------------------------------------------------------------------------
# These mirror _ScholarTextWindow._follow_link but stand alone so the brief
# viewer (text or PDF) can open the same statute/regulation/rule/constitution
# viewers and the same case reader.


def _recap_opinion_is_cited(html: str, court: str, date: str) -> bool:
    """Whether a Google Scholar opinion *html*, found by the case name of a
    docket-only citation, is the one cited: decided by *court* (a
    CourtListener id, "mdd") on *date* ("2001-06-25"), as its own header
    says.  Neither stated by the header proves nothing, and is no match."""
    try:
        blocks = parse_opinion_blocks(html)
    except Exception:
        return False
    from opinion_db import decision_date_from_blocks
    header_court = scholar_header_court(blocks)
    if court and (not header_court or (
            header_court != court
            and _COURT_BLUEBOOK.get(court, "") != header_court)):
        return False
    decided = decision_date_from_blocks(blocks)
    return bool(decided) and (not date or decided == date)


def _open_recap_citation(app: "CourtListenerGUI", parent: tk.Misc,
                         spec_json: str, status=lambda _s: None) -> None:
    """Open an unpublished opinion from CourtListener's RECAP (PACER)
    archive.  The citation may print a WL/LEXIS number with a docket ("No.
    12-6371, 2024 WL 1327972 (D.N.J. Mar. 28, 2024)"), a docket alone
    ("No. 23-1971 (4th Cir. Feb. 12, 2024)"), or a WL/LEXIS number alone —
    then the case name, court and date carry the lookup.  When RECAP hasn't
    the document (or its PDF), falls back to the ordinary citation path
    (Google Scholar — by number, or by name for a docket-only citation —
    then the CourtListener opinion text).  A citation dated by its year
    alone names no day to tell the opinion from the docket's other filings
    by, so only its docket is looked for."""
    try:
        spec = json.loads(spec_json)
    except Exception:
        status("Couldn't read that citation.")
        return
    cite = spec.get("cite") or ""
    docket = spec.get("docket") or ""
    # A name read off a scan can carry its line-break marks ("Brax￾ton")
    # and a comma for a space ("United,States").
    name = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f￾­]", "",
                  spec.get("name") or "")
    name = re.sub(r"\bUnited,\s*States\b", "United States", name).strip()
    label = cite or (f"No. {docket}" if docket else name) or "unpublished opinion"
    title = f"{name} — {label}" if name and name != label else (name or label)

    def safe_status(s: str) -> None:
        try:
            status(s)
        except tk.TclError:
            pass

    safe_status(f"Looking up {label} on RECAP…")
    # Resolve these on the calling (main) thread — they touch tk variables.
    client = app._get_client() if app._token_var.get().strip() else None
    fetcher = app._get_scholar() if _SCHOLAR_AVAILABLE else None

    def run() -> None:
        info = None
        try:
            if spec.get("date"):
                info = cl_api.find_recap_document(
                    docket, spec.get("court"), spec["date"],
                    session=(client._session if client is not None
                             else None),
                    case_name=name or None,
                )
        except Exception as exc:
            print(f"[recap] lookup failed for {label!r}: {exc}")
        if info and info.get("pdf_url"):
            def open_pdf(url=info["pdf_url"], t=title):
                pdf_window.PdfWindow(parent, url, t, safe_status, app=app,
                                     is_case=True)
            app._post_root(open_pdf)
            app._post_root(lambda: safe_status(
                f"Opened {label} from RECAP ({info.get('description') or 'document'})."))
            return
        # RECAP doesn't have the PDF — fall back to the regular citation
        # path; failing that, at least point the browser at the docket.
        safe_status(f"RECAP hasn't {label} — trying Google Scholar…"
                    if spec.get("date") else
                    f"Trying Google Scholar for {label}…")
        ok = False
        if cite and (fetcher is not None or client is not None):
            try:
                ok = app._try_open_citation(name, cite, "", fetcher, client,
                                            prefetch_pdf=False,
                                            view_parent=parent,
                                            year=(spec.get("date")
                                                  or spec.get("year")
                                                  or "")[:4])
            except Exception as exc:
                print(f"[recap] scholar fallback failed for {label!r}: {exc}")
        elif name and fetcher is not None:
            # A docket-only citation has no WL/LEXIS number for Scholar to
            # resolve — search it by case name, scoped to the opinion year.
            result = None
            try:
                result = fetcher.fetch_by_name(
                    name, (spec.get("date") or "")[:4] or None)
            except Exception as exc:
                print(f"[recap] scholar name lookup failed for {label!r}: {exc}")
            # A name and a year are no proof: "United States v. Braxton,
            # 2001" brought up an opinion in another case altogether.  The
            # court and day the citation gives must be the opinion's own.
            if result and not _recap_opinion_is_cited(
                    result[1], spec.get("court") or "",
                    spec.get("date") or ""):
                print(f"[recap] Scholar's {name!r} is another court's or "
                      f"another day's opinion")
                result = None
            if result:
                def open_scholar(u=result[0], h=result[1]) -> None:
                    try:
                        _ScholarTextWindow(parent, app, u, h, item=None,
                                           prefetch_pdf=False)
                    except tk.TclError:
                        pass
                app._post_root(open_scholar)
                ok = True
        if ok:
            app._post_root(lambda: safe_status(f"Opened {label}."))
            return
        if info and info.get("web_url"):
            webbrowser.open(info["web_url"])
            app._post_root(lambda: safe_status(
                f"{label}: PDF not in RECAP — opened the docket in your "
                "browser."))
            return
        # Nothing filed that day is in RECAP — an order from before the
        # courts filed electronically, say — but the docket may be: the
        # case, at least, is something to show for the click.
        found = None
        if docket:
            try:
                found = cl_api.find_recap_docket(
                    docket, spec.get("court"), name or None,
                    session=(client._session if client is not None else None))
            except Exception as exc:
                print(f"[recap] docket lookup failed for {label!r}: {exc}")
        if found and found.get("web_url"):
            webbrowser.open(found["web_url"])
            several = found.get("count", 1) > 1
            filed = found.get("case_name") or ""
            note = (f"{label}: the opinion isn't in RECAP — opened "
                    + (f"CourtListener's {found['count']} dockets under "
                       f"{found['docket_number']}" if several
                       else f"its docket ({found['docket_number']})")
                    + " in your browser"
                    + (f", filed as {filed}." if filed and name
                       and not is_the_named_case(name, filed) else "."))
            app._post_root(lambda: safe_status(note))
            return
        # Said where it can be seen: the status line alone made a click that
        # found nothing look like one that did nothing.
        miss = (f"Couldn't find {name + ', ' if name else ''}{label}: it "
                "isn't in RECAP" + (", nor is its docket" if docket else "")
                + ", and no other copy of it turned up.")
        app._post_root(lambda: safe_status(f"Not found: {label}"))
        app._post_root(app._notify_lookup_miss, miss, parent)

    threading.Thread(target=run, daemon=True).start()


def _open_fedcas_citation(app: "CourtListenerGUI", parent: tk.Misc,
                          spec_json: str, status=lambda _s: None) -> None:
    """Open a Federal Cases citation given by case number ("Cole v. The
    Atlantic, Case No. 2,976").  No public index maps the numbers to
    reporter pages, so the case is found live on CourtListener
    (:func:`courtlistener.find_fedcas_case`): searched by the printed case
    name — forgivingly, the sources being OCR — with the winner confirmed
    by the number at the head of its headnotes or, failing that, by the
    F. Cas. volume the number's alphabetical position dictates.  When
    CourtListener doesn't hold the case at all, falls back to a Google
    Scholar name search before giving up."""
    try:
        spec = json.loads(spec_json)
    except Exception:
        status("Couldn't read that citation.")
        return
    no = str(spec.get("no") or "")
    name = spec.get("name") or ""
    pretty = fed_cas.pretty_number(no)
    label = (f"{name}, Case No. {pretty}" if name else f"Case No. {pretty}")

    def safe_status(s: str) -> None:
        try:
            status(s)
        except tk.TclError:
            pass

    safe_status(f"Looking up {label} on CourtListener…")
    # Resolve these on the calling (main) thread — they touch tk variables.
    client = app._get_client() if app._token_var.get().strip() else None
    fetcher = app._get_scholar() if _SCHOLAR_AVAILABLE else None

    def run() -> None:
        item = None
        try:
            item = cl_api.find_fedcas_case(
                no, name or None,
                session=(client._session if client is not None else None),
            )
        except Exception as exc:
            print(f"[fedcas] lookup failed for {label!r}: {exc}")
        if item and client is not None:
            try:
                parts, blocks, plain, _cluster = case_text.assemble_case_parts(
                    client, item)
            except Exception as exc:
                print(f"[fedcas] assemble failed for {label!r}: {exc}")
                parts, plain = [], ""
            if parts or plain:
                how = ("confirmed by its headnote number"
                       if item.get("matched_by") == "headnote"
                       else "matched by name and F. Cas. volume")
                cite = "; ".join(item.get("citation") or [])

                def open_cl(it=item) -> None:
                    try:
                        _ScholarTextWindow(
                            parent, app, "", "", item=it, cl_text=plain,
                            cl_parts=parts, cl_blocks=blocks,
                        )
                    except tk.TclError:
                        pass

                app._post_root(open_cl)
                app._post_root(lambda: safe_status(
                    f"Opened {label}" + (f" — {cite}" if cite else "")
                    + f" ({how})."))
                return
        # CourtListener doesn't hold the case (or no API token): try a
        # Google Scholar search by the printed name, era-scoped.
        if name and fetcher is not None:
            result = None
            try:
                result = fetcher.fetch_by_name(name, None)
            except Exception as exc:
                print(f"[fedcas] scholar name lookup failed for {label!r}: {exc}")
            if result:
                def open_scholar(u=result[0], h=result[1]) -> None:
                    try:
                        _ScholarTextWindow(parent, app, u, h, item=None,
                                           prefetch_pdf=False)
                    except tk.TclError:
                        pass
                app._post_root(open_scholar)
                app._post_root(lambda: safe_status(
                    f"CourtListener hasn't {label} — opened a Google "
                    "Scholar name match (verify it yourself)."))
                return
        app._post_root(lambda: safe_status(f"Not found: {label}"))

    threading.Thread(target=run, daemon=True).start()


def _scotus_docket_page_url(spec_json: str) -> str:
    """The supremecourt.gov docket page for a Supreme Court decision cited by
    docket number (a ``("scotus", spec)`` action), or ""."""
    return browser_links.scotus_docket_url(spec_json)


def _open_scotus_citation(app: "CourtListenerGUI", parent: tk.Misc,
                          spec_json: str, status=lambda _s: None) -> None:
    """Open a Supreme Court decision cited by docket number — "Trump v.
    California, No. 26A139, slip op. at 4 (U.S. Aug. 24, 2026)".  The Court's
    own slip opinion comes first, found in its opinion archive by the docket
    and the decision date (:func:`scotus_recent.find_slip_opinion`) and shown
    in the viewer every Supreme Court opinion opens in
    (CourtListenerGUI.open_supreme_court_pdf).  An order on an application is filed on the
    docket rather than in that archive, so failing it the case's docket page
    on supremecourt.gov — which lists every order and opinion in the case —
    opens in the browser."""
    try:
        spec = json.loads(spec_json)
    except Exception:
        status("Couldn't read that citation.")
        return
    docket = spec.get("docket") or ""
    name = spec.get("name") or ""
    label = f"{name}, No. {docket}" if name else f"No. {docket}"

    def safe_status(s: str) -> None:
        try:
            status(s)
        except tk.TclError:
            pass

    safe_status(f"Looking up {label} at the Supreme Court…")

    def run() -> None:
        match = None
        try:
            import scotus_recent
            match = scotus_recent.find_slip_opinion(
                name=name, docket=docket, date_filed=spec.get("date") or "",
                session=web_session.anon_session, name_scorer=name_match_score,
            )
        except Exception as exc:
            print(f"[scotus] slip-opinion lookup failed for {label!r}: {exc}")
        if match is not None and match.opinion_url:
            def open_slip(found=match, title=match.name or name or label
                          ) -> None:
                try:
                    if hasattr(app, "open_supreme_court_pdf"):
                        app.open_supreme_court_pdf(
                            parent, found.opinion_url, title,
                            citation=found.citation,
                            docket=found.docket or docket,
                            decided=found.date or spec.get("date") or "",
                            status=safe_status)
                    else:
                        _SlipOpinionWindow(parent, found.opinion_url, title,
                                           safe_status, app=app)
                except tk.TclError:
                    pass

            app._post_root(open_slip)
            return
        url = _scotus_docket_page_url(spec_json)
        if url:
            webbrowser.open(url)
            app._post_root(lambda: safe_status(
                f"{label}: no slip opinion in the Court's archive — opened "
                "its docket in your browser."))
        else:
            app._post_root(lambda: safe_status(f"Not found: {label}"))

    threading.Thread(target=run, daemon=True).start()


def _follow_brief_action(app: "CourtListenerGUI", parent: tk.Misc,
                         action: tuple[str, str],
                         status=lambda _s: None,
                         prefetch_pdf: bool = True,
                         snippet: str = "") -> None:
    """Open whatever a highlighted brief citation points at, reusing the exact
    paths the rest of the app uses — so briefs behave like the opinion reader
    and the Quick Look Up dialog rather than a parallel implementation:

      * statutes / rules / regulations / Constitution → ``_open_statute_action``
        (in-app viewer, or a browser link-out for link-only states),
      * cases → ``CourtListenerGUI._try_open_citation`` (Google Scholar by
        citation with a name retry, the static.case.law shortcut for Federal
        Appendix scans, then the CourtListener text), with the pincite jump.
    """
    kind, value = action
    if kind in _STATUTE_SOURCES or kind in ("browse", "statpdf", "frpdf",
                                            "leghist"):
        _open_statute_action(parent, action, status, app=app)
        return
    if kind == "sec":
        open_links.open_sec(parent, value, status, app=app)
        return
    if kind == "engrep":
        open_eng_rep(parent, value, status, app=app)
        return
    if kind == "recap":
        _open_recap_citation(app, parent, value, status)
        return
    if kind == "fedcas":
        _open_fedcas_citation(app, parent, value, status)
        return
    if kind == "scotus":
        _open_scotus_citation(app, parent, value, status)
        return
    if kind != "cite":
        status("Don't know how to open that citation.")
        return

    # A citation is followed to the *report*: the same lookup a citation
    # clicked inside a scan gets, so a case reached from the text side lands
    # where one reached from the pages would.  Falls through to the ordinary
    # path below when no scan exists anywhere.
    opener = getattr(app, "open_cited_case_pdf", None)
    if opener is not None and not getattr(app, "_following_as_text", False):
        def as_text() -> None:
            app._following_as_text = True
            try:
                _follow_brief_action(app, parent, action, status,
                                     prefetch_pdf, snippet)
            finally:
                app._following_as_text = False

        try:
            if opener(parent, action, snippet, status, fallback=as_text):
                return
        except Exception as exc:
            print(f"[reporter] following {value!r} to its scan failed: {exc}")

    cite, _, pin = value.partition("@")
    name = citation_link_name(snippet, cite)
    # A case whose scan could not be found: its load waits on the text this
    # finds (see LoadWatch.to_text), and hears how the lookup ends.
    watch = None
    claim = getattr(app, "claim_text_load", None)
    if claim is not None and getattr(app, "_following_as_text", False):
        watch = claim(parent, cite.strip())
    fetcher = app._get_scholar() if _SCHOLAR_AVAILABLE else None
    client = app._get_client() if app._token_var.get().strip() else None
    if fetcher is None and client is None:
        status("Neither Google Scholar nor CourtListener is available.")
        if watch is not None:
            app.end_text_load(
                watch, "Neither Google Scholar nor CourtListener is available.")
        return

    def safe_status(s: str) -> None:
        try:
            status(s)
        except tk.TclError:
            pass

    safe_status(f"Opening {cite}…")

    def ended(ok: bool) -> None:
        safe_status(f"Opened {cite}." if ok else f"Not found: {cite}")
        if watch is not None:
            app.end_text_load(watch, "" if ok else
                              "Neither its scan nor its text could be "
                              "found.")
        elif not ok:
            # No load to tell (see LoadWatch.fail): tell the reader.
            label = f"{name}, {cite}" if name else cite
            app._notify_lookup_miss(f"No case found for {label}.", parent)

    def run() -> None:
        ok = app._try_open_citation(name, cite, pin, fetcher, client,
                                    prefetch_pdf=prefetch_pdf,
                                    view_parent=parent)
        try:
            parent.after(0, lambda: ended(ok))
        except (tk.TclError, RuntimeError):
            if watch is not None:
                app._post_root(lambda: ended(ok))

    threading.Thread(target=run, daemon=True).start()


class _BriefTextWindow:
    """Renders a brief's text (extracted from PDF, Word, RTF or plain text) with
    every detected citation highlighted (by category) and clickable — cases open
    in the Scholar reader, statutes / rules / regulations / the Constitution in
    the statute viewer; right-click opens any citation in the web browser."""

    def __init__(self, parent: tk.Misc, app: "CourtListenerGUI",
                 name: str, text: str) -> None:
        self._app = app
        self._name = name
        self._src = text
        self._link_actions: dict[str, tuple[str, str]] = {}
        self._link_n = 0

        self._win = secondary_view_host(parent, app)
        self._win.title(f"Brief — {name}")
        self._win.geometry("860x720")
        self._win.minsize(500, 320)
        self._window_menubar = install_window_menubar(app, self._win)
        self._build_ui()
        self._render()
        if hasattr(app, "register_secondary_window"):
            def reopen(parent=None, app=app, source=self) -> None:
                _BriefTextWindow(
                    app.root if parent is None else parent,
                    app, source._name, source._src,
                )
            app.register_secondary_window(
                self, self._win, f"brief-text:{id(self)}",
                f"Brief — {name}", reopen,
            )

    def _build_ui(self) -> None:
        win = self._win
        legend = ui_frame(win)
        legend.pack(fill="x", padx=12, pady=(12, 0))
        ui_label(legend, "Citations are highlighted and clickable:",
                 muted=True).pack(side="left")
        for cat, label in (("case", "Cases"), ("statute", "Statutes / Rules"),
                           ("const", "Constitution")):
            tk.Label(legend, text=f" {label} ", background=BRIEF_TINTS[cat],
                     foreground="#222222").pack(side="left", padx=(8, 0))

        text_frame = ui_frame(win)
        text_frame.pack(fill="both", expand=True, padx=12, pady=8)
        base = tkfont.Font(family="Georgia", size=_OPINION_FONT_PT)
        txt = tk.Text(text_frame, wrap="word", font=base, padx=14, pady=10)
        self._text = txt
        vsb = ttk.Scrollbar(text_frame, orient="vertical", command=txt.yview)
        txt.configure(yscrollcommand=vsb.set)
        vsb.pack(side="right", fill="y")
        txt.pack(side="left", fill="both", expand=True)
        for cat, color in BRIEF_TINTS.items():
            txt.tag_configure(cat, background=color)
        txt.tag_configure("brieflink", underline=False)
        txt.tag_bind("brieflink", "<Enter>",
                     lambda _e: txt.config(cursor="hand2"))
        txt.tag_bind("brieflink", "<Leave>", lambda _e: txt.config(cursor=""))
        self._finder = TextFinder(win, txt, text_frame)
        bind_text_scroll_keys(win, txt)

        bottom = ui_frame(win)
        bottom.pack(fill="x", padx=12, pady=(0, 10))
        # Compile every cited authority into one downloadable zip (see
        # _download_all_cases): cases via static.case.law / Scholar / CL,
        # statutes and rules as their text, all Bluebook-named.
        self._download_btn = ui_button(
            bottom, "Download Cited Cases…", primary=True, width=188,
            command=self._download_all_cases,
        )
        self._download_btn.pack(side="right", padx=(8, 0))
        self._status_var = tk.StringVar(value="")
        install_status_label(bottom, self._status_var, padx=(0, 0))

    def _render(self) -> None:
        txt = self._text
        src = self._src
        links = detect_brief_links(src)
        pos = 0
        for start, end, action in links:
            if start < pos:
                continue
            if start > pos:
                txt.insert("end", src[pos:start])
            self._link_n += 1
            tag = f"lnk{self._link_n}"
            seg = re.sub(r"\s+", " ", _scan_text(src[start:end])).strip()
            self._link_actions[tag] = (action, seg)
            cat = brief_action_category(action[0])
            txt.insert("end", src[start:end], (cat, "brieflink", tag))
            txt.tag_bind(tag, "<Button-1>",
                         lambda _e, t=tag: self._follow(t))
            txt.tag_bind(tag, "<Button-3>",
                         lambda _e, t=tag: self._follow_browser(t))
            pos = end
        if pos < len(src):
            txt.insert("end", src[pos:])
        txt.config(state="disabled")
        n = len(links)
        self._status_var.set(
            f"{n} citation{'' if n == 1 else 's'} found — left-click to open, "
            "right-click to open in browser." if n else "No citations detected."
        )

    def _follow(self, tag: str):
        entry = self._link_actions.get(tag)
        if entry:
            _follow_brief_action(self._app, self._win, entry[0],
                                 self._status_var.set, snippet=entry[1])
        return "break"

    def _follow_browser(self, tag: str):
        entry = self._link_actions.get(tag)
        if entry:
            open_citation_in_browser(entry[0], entry[1])
        return "break"

    # ------------------------------------------------------------------
    # Download every cited authority into one zip
    # ------------------------------------------------------------------

    def _download_all_cases(self) -> None:
        """Compile every authority the brief cites into a single zip the user
        chooses, each file named with its proper Bluebook citation.  Federal
        Appendix cases come from static.case.law's JSON as text; unpublished
        opinions from RECAP; every other case is exported as RTF from the saved
        Google Scholar copy, then CourtListener, then (only if it must) a fresh
        Google Scholar search; statutes and rules as their text.  The work runs
        off-thread behind a progress dialog."""
        import brief_compiler

        authorities = brief_compiler.collect_authorities(self._src)
        if not authorities:
            self._status_var.set("No citations to download.")
            return
        n_cases = sum(1 for a in authorities if a.is_case)
        n_other = len(authorities) - n_cases
        path = filedialog.asksaveasfilename(
            parent=self._win, title="Save cited authorities as…",
            defaultextension=".zip",
            filetypes=[("Zip archive", "*.zip"), ("All files", "*.*")],
            initialfile="Cited Authorities.zip",
        )
        if not path:
            return

        # Resolve the CourtListener client and Scholar fetcher here on the main
        # thread (they read tk variables); either may be None.
        client = None
        try:
            if self._app is not None and self._app._token_var.get().strip():
                client = self._app._get_client()
        except Exception as exc:
            print(f"[compile] client unavailable: {exc}")
        fetcher = None
        try:
            if _SCHOLAR_AVAILABLE and self._app is not None:
                fetcher = self._app._get_scholar()
        except Exception as exc:
            print(f"[compile] scholar unavailable: {exc}")

        resolver = _BriefCompileResolver(client, fetcher)
        dialog = _CompileProgressDialog(
            self._win, total=len(authorities),
            subtitle=f"{n_cases} case{'' if n_cases == 1 else 's'}"
                     + (f", {n_other} statute/rule{'' if n_other == 1 else 's'}"
                        if n_other else ""))
        self._status_var.set(
            f"Downloading {len(authorities)} cited "
            f"{'authority' if len(authorities) == 1 else 'authorities'}…")

        def progress(done: int, total: int, message: str) -> None:
            dialog.post_progress(done, total, message)

        def run() -> None:
            try:
                summary = brief_compiler.compile_to_zip(
                    authorities, resolver, path,
                    progress=progress,
                    should_cancel=dialog.is_cancelled,
                )
            except Exception as exc:
                dialog.post_error(str(exc))
                self._safe_status(f"Download failed: {exc}")
                return
            dialog.post_done(summary)
            msg = (f"Saved {summary.saved} of {len(authorities)} to "
                   f"{os.path.basename(path)}"
                   + (" (cancelled)" if summary.cancelled else ""))
            self._safe_status(msg)

        threading.Thread(target=run, daemon=True).start()

    def _safe_status(self, s: str) -> None:
        try:
            self._win.after(0, self._status_var.set, s)
        except tk.TclError:
            pass


def _parse_opinion_blocks_safe(html: str):
    """``parse_opinion_blocks`` with the import and failures swallowed, for the
    compiler's worker thread."""
    try:
        from google_scholar import parse_opinion_blocks
        return parse_opinion_blocks(html or "")
    except Exception as exc:
        print(f"[compile] block parse failed: {exc}")
        return []


def _recap_stem(name: str, cite: str, docket: str, court, date: str) -> str:
    """A Bluebook file stem for an unpublished opinion:
    ``Name, No. Docket, WL-cite (Court Date)``."""
    bits = [b for b in (name, f"No. {docket}" if docket else "", cite) if b]
    stem = ", ".join(bits) or (name or "Unpublished opinion")
    court_label = ""
    try:
        import court_catalog
        court_label = court_catalog.COURT_BLUEBOOK.get(
            str(court or "").strip().lower(), "")
    except Exception:
        court_label = ""
    year = date[:4] if date and len(date) >= 4 else ""
    paren = " ".join(p for p in (court_label, year) if p)
    if paren:
        stem = f"{stem} ({paren})"
    return stem


class _BriefCompileResolver:
    """The fetching side of :mod:`brief_compiler`, built from the helpers the
    GUI already owns.  Each method does one lookup; ``brief_compiler`` decides
    the order they're tried in (so that ordering stays unit-testable)."""

    def __init__(self, client, fetcher) -> None:
        self._client = client
        self._fetcher = fetcher

    # -- cases ---------------------------------------------------------------

    def pdf_bytes(self, url: str):
        try:
            got = pdf_fetch.fetch_pdf_bytes(url, client=self._client)
        except Exception as exc:
            print(f"[compile] pdf fetch failed for {url}: {exc}")
            return None
        return got[0] if got else None

    def is_fed_appx(self, cite: str) -> bool:
        return bool(FED_APPX_RE.search(cite or ""))

    def fed_appx_text(self, cite: str):
        """(opinion text, Bluebook citation) parsed from static.case.law's
        per-case JSON, or None.  Federal Appendix scans have no reliable text
        layer, so the JSON — which carries the opinion and authoritative
        metadata — is the source."""
        try:
            return case_law_json_case(cite)
        except Exception as exc:
            print(f"[compile] case.law JSON failed for {cite!r}: {exc}")
            return None

    def case_rtf(self, cite: str, name: str):
        """(rtf, Bluebook citation, source) for a published case, or None.

        The opinion is taken, in order, from the saved Google Scholar copy, then
        CourtListener, then — only if it must — a fresh Google Scholar search.
        The citation for the file name comes from the opinion and is supplemented
        by the CourtListener API."""
        blocks = None
        item = None
        source = ""
        # 1) Saved Google Scholar copy (cache only — no network) — the case
        # the name picks when another case begins on the same page.
        if self._fetcher is not None:
            try:
                cached = self._fetcher.cached_by_citation(cite, name)
            except Exception:
                cached = None
            if cached:
                blocks = _parse_opinion_blocks_safe(cached[1])
                if blocks:
                    source = "Google Scholar (cache)"
        # 2) CourtListener.
        if not blocks and self._client is not None:
            try:
                item = cl_item_for_citation(self._client, cite, name=name)
                if item is not None:
                    _parts, cl_blocks, _plain, _cluster = case_text.assemble_case_parts(
                        self._client, item)
                    if cl_blocks:
                        blocks = cl_blocks
                        source = "CourtListener"
            except Exception as exc:
                print(f"[compile] CL text failed for {cite!r}: {exc}")
        # 3) Fresh Google Scholar search — the last resort.
        if not blocks and self._fetcher is not None:
            try:
                result = self._fetcher.fetch_by_citation(cite, case_name=name)
                if not result and name:
                    result = self._fetcher.fetch_by_name(name)
            except Exception as exc:
                print(f"[compile] scholar search failed for {cite!r}: {exc}")
                result = None
            if result:
                blocks = _parse_opinion_blocks_safe(result[1])
                if blocks:
                    source = "Google Scholar (search)"
        if not blocks:
            return None
        # Supplement the citation via CourtListener when the text came from
        # Scholar, so the file name is authoritative (skipped when CL already
        # resolved the case above).
        if item is None and self._client is not None:
            try:
                item = cl_item_for_citation(self._client, cite, name=name)
            except Exception:
                item = None
        stem = self._case_stem(item, blocks, cite, name)
        return opinion_rtf_from_blocks(blocks, stem), stem, source

    def recap_pdf(self, spec_json: str):
        """(pdf bytes, Bluebook citation) for an unpublished opinion from the
        RECAP/PACER archive, or None — reusing the app's existing RECAP
        document downloader."""
        if self._client is None:
            return None
        try:
            spec = json.loads(spec_json)
        except Exception:
            return None
        docket = spec.get("docket") or ""
        name = spec.get("name") or ""
        court = spec.get("court")
        date = spec.get("date", "")
        cite = spec.get("cite") or ""
        if not date:
            return None  # its year alone can't tell the opinion from the rest
        try:
            info = cl_api.find_recap_document(
                docket, court, date,
                session=self._client._session, case_name=name or None)
        except Exception as exc:
            print(f"[compile] recap lookup failed: {exc}")
            return None
        if not info or not info.get("pdf_url"):
            return None
        data = self.pdf_bytes(info["pdf_url"])
        if not data:
            return None
        return data, _recap_stem(name, cite, docket, court, date)

    def _case_stem(self, item, blocks, cite: str, name: str) -> str:
        """The Bluebook file stem for a case — from the CourtListener record
        when available, else scraped from the opinion's own header."""
        if item:
            stem = build_default_filename(item)
            if stem and stem != "opinion":
                return stem
        return build_default_filename(
            scholar_item_from_blocks(blocks, fallback_name=name,
                                     fallback_cite=cite))

    # -- statutes / rules / regulations / Constitution -----------------------

    def statute_text(self, kind: str, spec: str):
        mod = _STATUTE_SOURCES.get(kind)
        if mod is None:
            return None
        try:
            title, section, _subs = (spec.split(":", 2) + ["", "", ""])[:3]
            doc = mod.load_section(title, section)
            label = mod.spec_label(spec)
        except Exception as exc:
            print(f"[compile] statute load failed for {spec!r}: {exc}")
            return None
        body = _statute_doc_to_text(doc)
        if not body.strip():
            return None
        return label, body

    def statute_pdf_bytes(self, url: str):
        return self.pdf_bytes(url)

    def leghist_pdf(self, spec: str):
        """The pages a legislative-history citation names (see
        leghist_fetch), or None."""
        try:
            return leghist_fetch.fetch(spec).data
        except Exception as exc:
            print(f"[compile] legislative history failed: {exc}")
            return None

    def authority_label(self, kind: str, value: str) -> str:
        if kind in ("statpdf", "frpdf"):
            return stat_cite_from_url(value)
        if kind == "leghist":
            return legislative_history.spec_label(value, with_pin=False)
        if kind == "sec":
            return sec_decisions.spec_label(value, with_pin=False)
        mod = _STATUTE_SOURCES.get(kind)
        if mod is not None:
            try:
                return mod.spec_label(value)
            except Exception:
                pass
        return value


def _statute_doc_to_text(doc) -> str:
    """Render a loaded statute/rule/regulation document to plain text: the
    section heading, then each paragraph indented to its hierarchy level, then
    the source credit."""
    lines: list[str] = []
    label = getattr(doc, "label", "") or ""
    if label:
        lines.append(label)
        lines.append("")
    for entry in getattr(doc, "paras", []):
        try:
            _kind, indent, text = entry
        except Exception:
            continue
        if text is None:
            continue
        prefix = "    " * max(0, int(indent or 0))
        lines.append(prefix + str(text))
    credit = getattr(doc, "source_credit", "") or getattr(doc, "source_name", "")
    if credit:
        lines.append("")
        lines.append(f"Source: {credit}")
    return "\n".join(lines).strip()


class _CompileProgressDialog:
    """A small modal-ish dialog tracking the "Download Cited Cases" run: a
    progress bar, the item in flight, a scrolling log of what was found where,
    and a Cancel button that becomes Close when the run ends."""

    def __init__(self, parent: tk.Misc, total: int, subtitle: str = "") -> None:
        self._total = total
        self._cancel = threading.Event()
        self._done = False

        self._win = ui_toplevel(parent)
        self._win.title("Downloading cited authorities")
        self._win.geometry("560x420")
        self._win.minsize(420, 300)
        try:
            self._win.transient(parent.winfo_toplevel())
        except Exception:
            pass

        head = ui_frame(self._win)
        head.pack(fill="x", padx=14, pady=(14, 4))
        ui_label(head, "Compiling the brief's cited authorities", size=14,
                 weight="bold", anchor="w").pack(side="left")
        if subtitle:
            sub = ui_frame(self._win)
            sub.pack(fill="x", padx=14, pady=(0, 4))
            ui_label(sub, subtitle, muted=True, anchor="w").pack(side="left")

        self._bar = ttk.Progressbar(self._win, mode="determinate",
                                    maximum=max(1, total))
        self._bar.pack(fill="x", padx=14, pady=(6, 4))
        self._item_var = tk.StringVar(value="Starting…")
        ui_label(self._win, anchor="w", muted=True,
                 textvariable=self._item_var).pack(fill="x", padx=14)

        log_frame = ui_frame(self._win)
        log_frame.pack(fill="both", expand=True, padx=14, pady=(6, 6))
        self._log = tk.Text(log_frame, wrap="word", height=10,
                            state="disabled", padx=8, pady=6,
                            font=("TkDefaultFont", 10))
        lvsb = ttk.Scrollbar(log_frame, orient="vertical",
                             command=self._log.yview)
        self._log.configure(yscrollcommand=lvsb.set)
        lvsb.pack(side="right", fill="y")
        self._log.pack(side="left", fill="both", expand=True)
        self._log.tag_configure("ok", foreground="#15803d")
        self._log.tag_configure("miss", foreground="#a31515")

        btnrow = ui_frame(self._win)
        btnrow.pack(fill="x", padx=14, pady=(0, 12))
        self._btn = ui_button(btnrow, "Cancel", command=self._on_button,
                              width=110)
        self._btn.pack(side="right")
        self._win.protocol("WM_DELETE_WINDOW", self._on_button)

    # -- cross-thread posting -----------------------------------------------

    def _post(self, fn, *args) -> None:
        try:
            self._win.after(0, fn, *args)
        except tk.TclError:
            pass

    def post_progress(self, done: int, total: int, message: str) -> None:
        self._post(self._apply_progress, done, total, message)

    def _apply_progress(self, done: int, total: int, message: str) -> None:
        try:
            self._bar.configure(value=done)
            self._item_var.set(f"[{min(done + 1, total)}/{total}]  {message}")
        except tk.TclError:
            pass

    def post_done(self, summary) -> None:
        self._post(self._apply_done, summary)

    def _apply_done(self, summary) -> None:
        self._done = True
        try:
            self._bar.configure(value=self._total)
            self._log.config(state="normal")
            for r in summary.results:
                if r.ok:
                    self._log.insert("end", f"✓  {r.filename}\n", ("ok",))
                    self._log.insert(
                        "end", f"      {r.source}\n")
                else:
                    self._log.insert(
                        "end", f"✗  {r.authority.label()}\n", ("miss",))
                    if r.detail:
                        self._log.insert("end", f"      {r.detail}\n")
            self._log.config(state="disabled")
            self._log.see("end")
            head = (f"Done — saved {summary.saved} of "
                    f"{len(summary.results)}"
                    + (" (cancelled)" if summary.cancelled else "") + ".")
            self._item_var.set(head)
            self._btn.configure(text="Close")
        except tk.TclError:
            pass

    def post_error(self, message: str) -> None:
        self._post(self._apply_error, message)

    def _apply_error(self, message: str) -> None:
        self._done = True
        try:
            self._item_var.set(f"Failed: {message}")
            self._btn.configure(text="Close")
        except tk.TclError:
            pass

    # -- cancel / close ------------------------------------------------------

    def is_cancelled(self) -> bool:
        return self._cancel.is_set()

    def _on_button(self) -> None:
        if self._done:
            try:
                self._win.destroy()
            except tk.TclError:
                pass
            return
        self._cancel.set()
        try:
            self._item_var.set("Cancelling — finishing the current item…")
            self._btn.configure(state="disabled")
        except tk.TclError:
            pass


class _LinkedPdfWindow:
    """Show an imported PDF *as a PDF* (the zoomable, cropped pane) with every
    detected citation clickable, styled as light-blue *text* rather than
    highlight boxes (``link_style="recolor"``, the slip-opinion viewer's
    approach) — cases open in the Scholar reader, statutes/rules/regulations/
    Constitution in the statute viewer, right-click opens in the browser.

    The citation scan runs on a background thread; PDFium access (here and in the
    pane's rendering) is serialized through ``PDFIUM_LOCK`` so the scan and the
    render never call the C library at the same time — the threading conflict
    that sank the earlier attempt.  Detection produces only plain data, which is
    handed to the pane back on the main thread.
    """

    def __init__(self, parent: tk.Misc, app: "CourtListenerGUI",
                 pdf_bytes: bytes, name: str) -> None:
        self._app = app
        self._name = name
        self._bytes = pdf_bytes
        self._pane: Optional[PdfPane] = None
        self._closed = False

        self._win = secondary_view_host(parent, app)
        self._win.title(f"PDF citations — {name}")
        self._win.geometry(
            fit_toplevel_geometry(
                self._win, 860, 920, min_width=520, min_height=360,
                bottom_gap=72,
            )
        )
        self._win.minsize(520, 360)
        self._win.bind("<Destroy>", self._on_destroy)
        self._window_menubar = install_window_menubar(app, self._win)

        legend = ui_frame(self._win)
        legend.pack(fill="x", padx=12, pady=(12, 0))
        # Links are recolored blue in place (no category highlight boxes), so
        # the legend is a single line rather than the brief reader's swatches.
        self._legend_lbl = ui_label(legend, "Scanning for citations…",
                                    muted=True)
        self._legend_lbl.pack(side="left")

        self._body = ui_frame(self._win)
        self._body.pack(fill="both", expand=True)

        btns = ui_frame(self._win)
        btns.pack(fill="x", side="bottom", padx=12, pady=(0, 10))
        ui_button(btns, "Download Cropped PDF", primary=True, width=176,
                  command=self._download).pack(side="right")
        ui_button(btns, "−", width=42,
                  command=lambda: self._zoom(-1)).pack(side="left")
        ui_button(
            btns, "+", width=42,
            command=lambda: self._zoom(+1)).pack(side="left", padx=(6, 10))
        self._status_var = tk.StringVar(value="Loading PDF…")
        install_status_label(btns, self._status_var)

        for seq in ("<Control-plus>", "<Control-equal>", "<Control-KP_Add>"):
            self._win.bind(seq, lambda _e: self._zoom(+1))
        for seq in ("<Control-minus>", "<Control-KP_Subtract>"):
            self._win.bind(seq, lambda _e: self._zoom(-1))
        self._win.bind("<Control-0>", lambda _e: self._zoom(0))
        bind_reader_scroll_keys(
            self._win,
            lambda direction: (
                self._pane.scroll_key(direction)
                if self._pane is not None else False
            ),
        )
        bind_reader_page_keys(
            self._win,
            lambda direction: (
                self._pane.turn_page(direction)
                if self._pane is not None else False
            ),
        )

        if hasattr(app, "register_secondary_window"):
            def reopen(parent=None, app=app, source=self) -> None:
                _LinkedPdfWindow(
                    app.root if parent is None else parent,
                    app, source._bytes, source._name,
                )
            app.register_secondary_window(
                self, self._win, f"linked-pdf:{id(self)}",
                f"PDF citations — {name}", reopen,
            )
        self._show()

    def _post(self, fn, *args) -> None:
        if self._closed:
            return
        try:
            self._win.after(0, fn, *args)
        except tk.TclError:
            pass

    def _on_destroy(self, event: tk.Event) -> None:
        if event.widget is self._win:
            self._closed = True

    def _zoom(self, delta: int) -> None:
        if self._pane is not None:
            self._pane.zoom(delta)
            self._status_var.set(f"Zoom: {self._pane.zoom_percent()}%")

    def _show(self) -> None:
        try:
            import pypdfium2  # noqa: F401
            from PIL import ImageTk  # noqa: F401
        except ImportError:
            # No in-app PDF viewer — fall back to the text reader, which links
            # the same citations (just not drawn on the page).
            name = self._win.title().replace("PDF citations — ", "")
            self._win.destroy()
            self._app._open_brief_from_bytes(self._bytes, name)
            return
        try:
            # Citation links are painted as light-blue text on the page (the
            # slip-opinion viewer's style) — no highlight boxes.
            pane = PdfPane(self._body, self._bytes, width=780,
                           link_style="recolor")
        except Exception as exc:
            messagebox.showerror("Import PDF", str(exc), parent=self._win)
            self._win.destroy()
            return
        pane.pack(fill="both", expand=True, padx=8, pady=4)
        self._pane = pane
        self._status_var.set("Scanning for citations…")
        threading.Thread(target=self._scan, daemon=True).start()

    def _scan(self) -> None:
        try:
            # one extraction pass, text and styling together
            pages, italics = extract_pdf_text_and_style(self._bytes)
            links, quiet = citation_links_from_visible_pdf_text(
                self._bytes, pages, italics)
        except Exception as exc:
            self._post(self._scan_failed, str(exc))
            return
        self._post(self._scan_done, links, pages, quiet)

    def _scan_failed(self, msg: str) -> None:
        self._legend_lbl.configure(text="Citation scan failed:")
        self._status_var.set(msg)

    def _scan_done(self, links: dict, pages: list,
                   quiet: "set[int] | None" = None) -> None:
        if self._closed or self._pane is None:
            return
        self._pane.set_citation_links(links, self._open_cite,
                                      self._open_cite_browser,
                                      quiet_pages=quiet)
        self._pane.enable_find(pages)   # Ctrl-F searches the text layer
        n = sum(len(v) for v in links.values())
        n_quiet = sum(len(v) for pg, v in links.items() if pg in (quiet or ()))
        has_text = any(pages)
        self._legend_lbl.configure(
            text=("Citations are clickable (not colored on scanned pages)."
                  if n and n_quiet
                  else "Citations are shown in blue and clickable." if n
                  else "No citations detected."))
        msg = (f"{n} citation link{'' if n == 1 else 's'} — left-click to open, "
               "right-click for the browser." if n
               else "No citations detected in this PDF's text layer.")
        if has_text:
            msg += (f"    {ACCEL}-F searches; drag selects text "
                    f"({ACCEL}+C copies).")
        self._status_var.set(msg)

    def _open_cite(self, action: tuple, snippet: str) -> None:
        # prefetch_pdf=False: warming a second big PDF while this viewer's
        # pane is live renders/extracts in parallel and can hang the app.
        _follow_brief_action(self._app, self._win, action, self._safe_status,
                             prefetch_pdf=False, snippet=snippet)

    def _open_cite_browser(self, action: tuple, snippet: str) -> None:
        open_citation_in_browser(action, snippet)

    def _safe_status(self, s: str) -> None:
        try:
            self._status_var.set(s)
        except tk.TclError:
            pass

    def _download(self) -> None:
        if self._pane is None:
            return
        safe = re.sub(r"[^\w.-]+", "_", self._win.title()).strip("_") or "document"
        path = filedialog.asksaveasfilename(
            defaultextension=".pdf",
            filetypes=[("PDF files", "*.pdf"), ("All files", "*.*")],
            initialfile=f"{safe}.pdf", title="Download PDF", parent=self._win,
        )
        if not path:
            return
        try:
            self._pane.export_best(path)
        except Exception:
            try:
                with open(path, "wb") as fh:
                    fh.write(self._bytes)
            except Exception as exc:
                messagebox.showerror("Download PDF", str(exc), parent=self._win)
                return
        self._status_var.set(f"Saved PDF to {path}")


#: How much of the window a table's columns may take before its last begins:
#: past that there is no room left to wrap it in (see _fit_tables).
_TABLE_COLUMNS_SHARE = 0.75
#: A heading longer than this cannot sit over its column, as print wraps it
#: to: it sets no column's width, and its row is set as text.
_TABLE_HEADING_MAX = 40


def _long_heading(cells: list[str]) -> bool:
    return any(len(cell) > _TABLE_HEADING_MAX for cell in cells[:-1])


def _table_limits(rows: list[tuple[bool, list[str]]]) -> list[int]:
    """How long a cell may run in each of a table's columns: half as long
    again as nine in ten of them.  Six long names among the 575 of 29 C.F.R.
    § 1910.1000's Table Z-1 would otherwise push every figure off the screen."""
    data = [cells for head, cells in rows if not head]
    limits: list[int] = []
    for column in range(max((len(cells) for cells in data), default=1) - 1):
        lengths = sorted(len(cells[column]) for cells in data
                         if column < len(cells) - 1)
        typical = lengths[int(len(lengths) * 0.9)] if lengths else 0
        limits.append(max(typical * 3 // 2, 12))
    return limits


def _table_lines(cells: list[str], limits: list[int]) -> list[list[str]]:
    """The lines a row is set on: one, unless a cell runs past its column's
    limit.  That one ends a line, and the rest of the row follows on the next,
    each cell still in its column."""
    for column, limit in enumerate(limits):
        if column < len(cells) - 1 and len(cells[column]) > limit:
            rest = [""] * (column + 1) + cells[column + 1:]
            return [cells[:column + 1], *_table_lines(rest, limits)]
    return [cells]


def _table_stops(rows: list[tuple[bool, list[str]]], measure, start: int,
                 gap: int = 18) -> list[int]:
    """Where a table's columns after the first begin, in pixels from the
    left: each past the widest cell of the one before.  *rows* holds (heading?,
    cells) per row, and *measure* gives a cell's width.

    A row's last cell has no column to clear, a heading may run on across the
    empty cells after it, spanning them, and a long one is left out (see
    _TABLE_HEADING_MAX).  Only a column's longest few cells are measured, a
    table running to thousands of rows."""
    rows = [(head, cells) for head, cells in rows
            if not (head and _long_heading(cells))]
    stops: list[int] = []
    edge = start
    for column in range(max((len(cells) for _head, cells in rows), default=1)
                        - 1):
        widest = heapq.nlargest(3, (
            cells[column] for head, cells in rows
            if column < len(cells) - 1 and (cells[column + 1] or not head)
        ), key=len)
        edge += max(map(measure, widest), default=0) + gap
        stops.append(edge)
    return stops


class _StatuteWindow:
    """
    Reader for a statute or regulation section — U.S. Code from the
    Office of the Law Revision Counsel (uscode.house.gov) or C.F.R. from
    the eCFR (www.ecfr.gov).  Both sources are parsed into the same
    (kind, indent, text) stream, so one window serves both.

    C.F.R. formatting follows eCFR's own ``indent-N`` and inline emphasis
    markup.  Other sources use the shared statutory hierarchy: subdivision
    headings and inline enumerators are bold, and every nesting level has a
    hanging indent so wrapped lines align under their text.  When the citation
    that opened the window pin-cites a subdivision ("§ 922(g)(1)"), the view
    scrolls there and flashes it.  Source credit is shown small below the text;
    long editorial/statutory notes sit behind a toggle.
    """

    def __init__(
        self, parent: tk.Misc, doc, highlight: tuple = (), *, app=None,
    ) -> None:
        self._app = app
        self._doc = doc
        self._highlight = tuple(highlight)
        self._has_notes = any(
            entry and str(entry[0]).startswith("note")
            for entry in doc.paras
        )
        self._neighbors: tuple = (None, None)
        self._link_actions: dict[str, tuple[str, str]] = {}
        self._link_n = 0
        # Each table on show: its tag → its lines, margin, font and cell
        # limits, and how it is set out now: its column stops, and whether
        # they fit the window.
        self._tables: dict[str, tuple] = {}
        self._table_fit: dict[str, tuple[list[int], bool]] = {}
        # A U.S. Code unit's table of contents shown in place of the section
        # (us_code.UscUnit), and the section it was reached from.
        self._unit = None
        self._unit_from = ""
        self._win = secondary_view_host(parent, app)
        ensure_modern_ttk_styles(self._win)
        self._win.title(f"{doc.label} — {doc.source_name}")
        self._win.geometry("760x640")
        self._win.minsize(440, 280)
        self._base_size = _OPINION_FONT_PT
        self._window_menubar = install_window_menubar(app, self._win)
        self._build_ui()
        self._render()
        self._refresh_neighbors()
        if app is not None and hasattr(app, "register_secondary_window"):
            def reopen(parent=None, app=app, source=self) -> None:
                _StatuteWindow(
                    app.root if parent is None else parent,
                    source._doc, source._highlight, app=app,
                )
            app.register_secondary_window(
                self, self._win, f"statute:{id(self)}",
                f"{doc.label} — {doc.source_name}", reopen,
            )
        self._touch_bookmark()

    # ------------------------------------------------------------------
    # Bookmarks
    # ------------------------------------------------------------------

    def _bookmark_noun(self) -> str:
        kind = getattr(self._doc, "kind", "")
        if kind == "rule":
            return "rule"
        if kind == "const":
            return "provision"
        return "statute"

    def _bookmark_descriptor(self) -> Optional[dict]:
        """This section's bookmark record, with a local copy of the parsed
        text so it reopens offline (section navigation is disabled there)."""
        if self._app is None:
            return None
        doc = self._doc
        try:
            local = {
                "paras": json_ready([list(p) for p in doc.paras]),
                "para_styles": json_ready(
                    getattr(doc, "para_styles", []),
                ),
                "site_formatting": bool(
                    getattr(doc, "site_formatting", False),
                ),
                "url": doc.url,
                "key_url": getattr(doc, "key_url", ""),
                "kind": doc.kind,
                "title": getattr(doc, "title", ""),
                "set_key": getattr(doc, "set_key", None),
                "label": doc.label,
                "source_name": doc.source_name,
                "source_note": doc.source_note,
                "bluebook_cite": doc.bluebook_cite(),
                # where a U.S. Code section sits, for its breadcrumb bar
                "crumbs": [list(c) for c in getattr(doc, "crumbs", [])],
            }
        except Exception:
            return None
        # A U.S. Code section is filed under its OLRC address even when its
        # text came from Cornell's copy, so it is one bookmark either way.
        return {
            "key": f"statute:{getattr(doc, 'key_url', '') or doc.url}",
            "label": doc.label,
            "noun": self._bookmark_noun(),
            "payload": {"type": "statute", "doc": local},
        }

    def _toggle_bookmark(self) -> None:
        app = self._app
        if app is None or not hasattr(app, "is_bookmarked"):
            return
        desc = self._bookmark_descriptor()
        if not desc:
            return
        if app.is_bookmarked(desc["key"]):
            app.remove_bookmark(desc["key"])
        else:
            app.add_bookmark(desc)

    def _touch_bookmark(self) -> None:
        app = self._app
        if app is not None and hasattr(app, "touch_bookmark"):
            try:
                doc = self._doc
                app.touch_bookmark(
                    f"statute:{getattr(doc, 'key_url', '') or doc.url}")
            except Exception:
                pass

    def _toggle_source_bar_from_menu(self) -> None:
        """Apply the Window menu's "Show Source Bar" checkbutton, which Tk has
        already flipped in _source_bar_var by the time this runs."""
        self._apply_source_bar_visibility()

    def _apply_source_bar_visibility(self) -> None:
        """Show or hide the source display to match _source_bar_var, leaving
        the § navigation buttons on the right in place."""
        bar = getattr(self, "_source_bar", None)
        if bar is None:
            return
        try:
            if self._source_bar_var.get():
                bar.pack(side="left", fill="x", expand=True)
            else:
                bar.pack_forget()
        except tk.TclError:
            pass

    def _build_ui(self) -> None:
        win = self._win
        muted_style = "ModernMuted.TLabel" if widgets.CTK_AVAILABLE else "TLabel"
        entry_style = "Modern.TEntry" if widgets.CTK_AVAILABLE else "TEntry"
        top = ui_frame(win)
        top.pack(fill="x", padx=12, pady=(12, 0))
        # The source display (label + read-only URL) sits in its own frame so
        # the Window menu's "Show Source Bar" toggle can hide it while leaving
        # the § navigation buttons in place.  Hidden by default.
        self._source_bar = ui_frame(top)
        self._source_bar_var = tk.BooleanVar(value=False)
        self._win._source_bar_control = self
        ttk.Label(self._source_bar, text="Source",
                  style=muted_style).pack(side="left")
        self._src_var = tk.StringVar(value=self._doc.url)
        ttk.Entry(self._source_bar, textvariable=self._src_var,
                  state="readonly", style=entry_style).pack(
            side="left", fill="x", expand=True, padx=(8, 8)
        )
        ui_button(
            top, "Open in Browser",
            command=lambda: webbrowser.open(self._current_url()), width=132,
        ).pack(side="right")
        self._next_btn = ui_button(
            top, "Next § ▶", width=88, command=lambda: self._go_neighbor(1),
        )
        self._next_btn.pack(side="right", padx=(6, 8))
        self._prev_btn = ui_button(
            top, "◀ Prev §", width=88, command=lambda: self._go_neighbor(0),
        )
        self._prev_btn.pack(side="right")
        for b in (self._next_btn, self._prev_btn):
            try:
                b.configure(state="disabled")
            except tk.TclError:
                pass

        # Where a U.S. Code section sits in the Code — "Title 42 › Chapter 21
        # › Subchapter I › § 1983" — each unit above it opening its table of
        # contents here (_show_unit).  Packed by _update_crumbs when there
        # is a trail to show.
        self._crumb_bar = ui_frame(win)
        win.bind("<Alt-Up>", lambda _e: self._go_up() or "break")

        frame = ttk.Frame(win)
        frame.pack(fill="both", expand=True, padx=8, pady=4)
        self._text_frame = frame
        s = self._base_size
        fam = "Georgia"
        self._fonts = {
            "base": tkfont.Font(family=fam, size=s),
            "bold": tkfont.Font(family=fam, size=s, weight="bold"),
            "italic": tkfont.Font(family=fam, size=s, slant="italic"),
            "bolditalic": tkfont.Font(
                family=fam, size=s, weight="bold", slant="italic",
            ),
            "sechead": tkfont.Font(family=fam, size=s + 2, weight="bold"),
            "small": tkfont.Font(family=fam, size=max(s - 2, 8)),
            "smallbold": tkfont.Font(family=fam, size=max(s - 2, 8),
                                     weight="bold"),
        }
        txt = tk.Text(frame, wrap="word", font=self._fonts["base"],
                      padx=14, pady=10)
        self._text = txt
        txt.bind("<Configure>", lambda _e: self._fit_tables(), add="+")
        vsb = ttk.Scrollbar(frame, orient="vertical", command=txt.yview)
        txt.configure(yscrollcommand=vsb.set)
        vsb.pack(side="right", fill="y")
        txt.pack(side="left", fill="both", expand=True)
        self._hsb = ttk.Scrollbar(frame, orient="horizontal",
                                  command=txt.xview)
        txt.configure(xscrollcommand=self._on_xscroll)

        txt.tag_configure("sechead", font=self._fonts["sechead"],
                          spacing1=4, spacing3=12)
        txt.tag_configure("headline", font=self._fonts["bold"], spacing1=8)
        txt.tag_configure("enum", font=self._fonts["bold"])
        txt.tag_configure("inline-bold", font=self._fonts["bold"])
        txt.tag_configure("inline-italic", font=self._fonts["italic"])
        txt.tag_configure(
            "inline-bolditalic", font=self._fonts["bolditalic"],
        )
        txt.tag_configure("credit", font=self._fonts["small"],
                          foreground="#555555", spacing1=14)
        txt.tag_configure("notehead", font=self._fonts["bold"],
                          foreground="#444444", spacing1=14)
        txt.tag_configure("notebody", font=self._fonts["small"],
                          foreground="#444444")
        txt.tag_configure("tablehead", font=self._fonts["bold"])
        txt.tag_configure("notetablehead", font=self._fonts["smallbold"])
        for i in range(7):
            is_cfr = self._doc.kind == "cfr"
            if is_cfr:
                # Match eCFR's .indent-N rule: each level adds 32 px, with
                # the marker hanging 40 px left of wrapped paragraph text.
                txt.tag_configure(
                    f"ind{i}", lmargin1=22 + 32 * i,
                    lmargin2=62 + 32 * i, spacing3=6,
                )
            else:
                margin = 10 + 26 * i
                txt.tag_configure(
                    f"ind{i}", lmargin1=margin,
                    lmargin2=margin + 22, spacing3=6,
                )
        txt.tag_configure("jumpflash", background="#fff2a8")
        # the section a table of contents was opened from
        txt.tag_configure("herebg", background="#fff2a8")
        txt.tag_configure("citelink", foreground="#1a56b0")
        txt.tag_bind("citelink", "<Enter>",
                     lambda _e: txt.config(cursor="hand2"))
        txt.tag_bind("citelink", "<Leave>",
                     lambda _e: txt.config(cursor=""))
        self._finder = TextFinder(win, txt, frame)
        bind_text_scroll_keys(win, txt)

        btns = ui_frame(win)
        btns.pack(fill="x", padx=12, pady=(2, 10))
        ui_button(btns, "A−", width=42,
                  command=lambda: self._zoom(-1)).pack(side="left")
        ui_button(
            btns, "A+", width=42,
            command=lambda: self._zoom(+1)).pack(side="left", padx=(6, 10))
        self._notes_var = tk.BooleanVar(value=False)
        self._notes_btn = ui_checkbox(
            btns, "Show notes", self._notes_var, self._render,
        )
        self._notes_btn.pack(side="left", padx=(0, 8))
        if not self._has_notes:
            self._notes_btn.configure(state="disabled")
        ui_button(btns, "Copy + Cite", primary=True, width=110,
                  command=self._copy_cite).pack(side="right", padx=(6, 0))
        ui_button(btns, "Export RTF…", width=120,
                  command=self._export_rtf).pack(side="right")
        # Status doubles as the provenance note until an action overwrites it
        self._status_var = tk.StringVar(value=self._doc.source_note)
        install_status_label(btns, self._status_var)
        for seq in ("<Control-plus>", "<Control-equal>", "<Control-KP_Add>"):
            win.bind(seq, lambda _e: self._zoom(+1))
        for seq in ("<Control-minus>", "<Control-KP_Subtract>"):
            win.bind(seq, lambda _e: self._zoom(-1))
        txt.bind(
            "<Control-MouseWheel>",
            lambda e: self._zoom(+1 if e.delta > 0 else -1) or "break",
        )
        txt.bind("<Control-Button-4>", lambda _e: self._zoom(+1) or "break")
        txt.bind("<Control-Button-5>", lambda _e: self._zoom(-1) or "break")
        # Ctrl-C copies with the Bluebook citation appended, pin-cited to
        # the selection's subdivision (the plain default copy is
        # suppressed); the find bar's entry keeps native copy since this
        # is bound to the text widget only.
        for seq in accel_sequences("c"):
            try:
                txt.bind(seq, lambda _e: self._copy_cite() or "break")
            except tk.TclError:
                pass  # modifier not supported on this platform

    _ENUM_LEAD_RE = re.compile(
        r"((?:\((?:\d{1,3}[A-Za-z]{0,2}|[a-zA-Z]{1,4})\)\s*)+)")

    def _render(self) -> None:
        for tag in self._tables:
            self._text.tag_delete(tag)
        self._tables = {}
        self._table_fit = {}
        if self._unit is not None:
            self._render_unit()
            return
        txt = self._text
        txt.config(state="normal")
        txt.delete("1.0", "end")
        table_tag = ""      # the table the paragraphs are running through
        show_notes = self._notes_var.get()
        path: list[str] = []
        target = list(self._highlight)
        target_pos: Optional[str] = None
        # (position, enumerator path) per enumerated paragraph, for the
        # pin-cite jump and for citing a selection in _copy_cite
        self._anchors: list[tuple[str, tuple]] = []
        # Provisions of the Constitution linked already: each only once.
        self._const_linked: set[str] = set()
        # The U.S. Code keeps the OLRC page's own indentation, which follows
        # the printed Code ("(2)" flush with "(d)(1)"), so an indent is not a
        # depth there: each paragraph's subdivision is read from the page's
        # layout instead — flush text included, so a selection in it cites
        # the subdivision it belongs to.
        usc_paths = (
            us_code.statute_paths(self._doc.paras)
            if self._doc.kind == "usc" else None
        )
        para_styles = getattr(self._doc, "para_styles", [])
        site_formatting = bool(
            self._doc.kind == "cfr"
            and getattr(self._doc, "site_formatting", False)
        )
        for para_index, (kind, ind, text) in enumerate(self._doc.paras):
            if kind not in us_code.TABLE_KINDS:
                table_tag = ""
            if kind.startswith("note") and not show_notes:
                continue
            styles = (
                para_styles[para_index]
                if para_index < len(para_styles) else []
            )
            if not site_formatting:
                text = educate_quotes(text)
            indtag = f"ind{min(ind, 6)}"
            # Track the enumerator path: a paragraph at indent level N
            # replaces the path from depth N down.
            m = self._ENUM_LEAD_RE.match(text) if kind in ("body", "head") \
                else None
            lead = m.group(1) if m else ""
            if usc_paths is not None:
                if kind in ("body", "head", "table", "table-head"):
                    para_path = usc_paths[para_index]
                    self._anchors.append((txt.index("end-1c"), para_path))
                    if (target and target_pos is None and para_path
                            and list(para_path[:len(target)]) == target):
                        target_pos = txt.index("end-1c")
            elif lead:
                # One eCFR <P> can open several nested levels separated by
                # heading dashes, e.g. "(b) ...—(1) ..." or
                # "(v) ...—(A) ...—(1) ...".  Use the same structural reading
                # as the parser so pin-cite jumps and Copy + Cite retain the
                # complete subdivision path, not just the first marker.
                enums = (
                    ecfr._structural_enums(text)
                    if self._doc.kind == "cfr"
                    else re.findall(r"\(([^)]+)\)", lead)
                )
                path[ind:] = enums
                self._anchors.append((txt.index("end-1c"), tuple(path)))
                if (target and target_pos is None
                        and path[:len(target)] == target):
                    target_pos = txt.index("end-1c")
            if kind == "sechead":
                txt.insert("end", text + "\n", ("sechead",))
            elif kind == "head":
                # Constitution citations pin a section of an article/amendment
                # ("art. I, § 8"); jump to and flash that "Section N." heading.
                if (self._doc.kind == "const" and target and target_pos is None):
                    mh = re.match(r"Section\s+(\d+)", text)
                    if mh and mh.group(1) == target[0]:
                        target_pos = txt.index("end-1c")
                txt.insert("end", text + "\n", ("headline", indtag))
            elif kind == "body":
                if site_formatting:
                    para_start = txt.index("end-1c")
                    self._insert_refs(text, (indtag,))
                    for start, end, style in styles:
                        if style not in ("bold", "italic", "bolditalic"):
                            continue
                        try:
                            start_i, end_i = int(start), int(end)
                        except (TypeError, ValueError):
                            continue
                        if 0 <= start_i < end_i <= len(text):
                            txt.tag_add(
                                f"inline-{style}",
                                f"{para_start}+{start_i}c",
                                f"{para_start}+{end_i}c",
                            )
                elif lead:
                    txt.insert("end", lead.rstrip() + " ",
                               ("enum", indtag))
                    self._insert_refs(text[len(lead):].lstrip(), (indtag,))
                else:
                    self._insert_refs(text, (indtag,))
                txt.insert("end", "\n", (indtag,))
            elif kind == "credit":
                # The source-credit parenthetical carries the Statutes at Large
                # (and Pub. L.) cites — link them like the notes do.
                self._insert_refs(text, ("credit",))
                txt.insert("end", "\n", ("credit",))
            elif kind == "note-head":
                txt.insert("end", text + "\n", ("notehead",))
            elif kind == "note-body":
                self._insert_refs(text, ("notebody", indtag))
                txt.insert("end", "\n", ("notebody", indtag))
            elif kind in us_code.TABLE_KINDS:
                table_tag = table_tag or self._add_table(para_index, indtag)
                note = kind.startswith("note")
                head = kind.endswith("head")
                cells = text.split("\t")
                for line in ([cells] if head else _table_lines(
                        cells, self._tables[table_tag][3])):
                    # A line of one cell (a caption, a note under the table)
                    # is text at the table's margin, not the start of its
                    # columns; so is a heading too long for them.
                    tags = [indtag if len(line) == 1
                            or (head and _long_heading(line)) else table_tag]
                    if note:
                        tags.append("notebody")
                    if head:
                        tags.append("notetablehead" if note else "tablehead")
                    # The space keeps cells apart wherever a tab falls: such
                    # a heading's can end just short of the next stop.
                    self._insert_refs(" \t".join(line), tuple(tags))
                    txt.insert("end", "\n", tuple(tags))
        self._fit_tables()
        txt.config(state="disabled")
        self._finder.refresh()
        self._update_crumbs()
        if target_pos:
            txt.see(target_pos)
            txt.tag_add("jumpflash", f"{target_pos} linestart",
                        f"{target_pos} lineend")
            self._win.after(
                1800,
                lambda: txt.tag_remove("jumpflash", "1.0", "end"),
            )

    # ------------------------------------------------------------------
    # Tables
    # ------------------------------------------------------------------

    def _add_table(self, first: int, indtag: str) -> str:
        """Register the table whose first row is paragraph *first*, set at
        *indtag*'s margin, and name the tag that sets out its columns."""
        rows = []
        for kind, _ind, text in self._doc.paras[first:]:
            if kind not in us_code.TABLE_KINDS:
                break
            rows.append((kind.endswith("head"), text.split("\t")))
        limits = _table_limits(rows)
        lines = [(head, line) for head, cells in rows for line
                 in ([cells] if head else _table_lines(cells, limits))]
        note = self._doc.paras[first][0].startswith("note")
        tag = f"table-{first}"
        self._tables[tag] = (
            lines, int(self._text.tag_cget(indtag, "lmargin1")),
            self._fonts["small" if note else "base"], limits)
        return tag

    def _fit_tables(self) -> None:
        """Set each table's columns for the window as it now is: the last
        wraps where there is room for it.  A table too wide for that keeps its
        columns and runs on past the window's edge, for the scrollbar under
        the text: wrapped, a figure would lose the column that says what it
        is, and a lost column is worse than a scroll."""
        txt = self._text
        room = txt.winfo_width() * _TABLE_COLUMNS_SHARE
        for tag, (rows, margin, font, _limits) in self._tables.items():
            stops = _table_stops(rows, font.measure, margin)
            fits = not stops or stops[-1] <= room
            if self._table_fit.get(tag) == (stops, fits):
                continue    # a window being dragged asks many times over
            self._table_fit[tag] = (stops, fits)
            txt.tag_configure(
                tag, tabs=tuple(stops) or "", lmargin1=margin,
                lmargin2=stops[-1] if stops else margin + 22,
                wrap="word" if fits else "none", spacing3=3)

    def _on_xscroll(self, first: str, last: str) -> None:
        """The horizontal scrollbar, under the text only while there is
        something to scroll to: a table wider than the window."""
        self._hsb.set(first, last)
        needed = float(first) > 0 or float(last) < 1
        if needed != bool(self._hsb.winfo_manager()):
            if needed:
                self._hsb.pack(side="bottom", fill="x", before=self._text)
            else:
                self._hsb.pack_forget()

    # ------------------------------------------------------------------
    # The Code above a U.S. Code section
    # ------------------------------------------------------------------

    def _doc_section(self) -> str:
        """The number of the U.S. Code section ("1983") or federal rule
        ("12") on show, also for one reopened from a bookmark."""
        section = getattr(self._doc, "section", "")
        if section:
            return str(section)
        label = str(getattr(self._doc, "label", ""))
        if self._doc.kind == "rule":
            return label.rsplit(" ", 1)[-1] if " " in label else ""
        return label.split("§", 1)[1].strip() if "§" in label else ""

    def _contents_source(self):
        """The module whose tables of contents this window shows: the U.S.
        Code's (us_code), the C.F.R.'s (ecfr) or the federal rules'
        (fed_rules) — each offers load_unit, open_unit_entry and
        load_section."""
        return {"rule": fed_rules, "cfr": ecfr}.get(self._doc.kind, us_code)

    #: What the whole of each source is called, in a message.
    _CONTENTS_WHOLE = {"rule": "rules", "cfr": "C.F.R."}

    def _current_url(self) -> str:
        return self._unit.url if self._unit is not None else self._doc.url

    def _update_crumbs(self) -> None:
        """Show where the section or unit on show sits in the Code, or the
        rule in its set: the units above it, each a link to its table of
        contents, then itself.  Hidden for anything else."""
        bar = self._crumb_bar
        for child in bar.winfo_children():
            child.destroy()
        rules = self._doc.kind == "rule"
        if self._unit is not None:
            crumbs, here = self._unit.crumbs, self._unit.label
        elif (self._doc.kind in ("usc", "rule", "cfr")
              and getattr(self._doc, "crumbs", None)):
            crumbs = self._doc.crumbs
            here = (f"Rule {self._doc_section()}" if rules
                    else f"§ {self._doc_section()}")
        else:
            bar.pack_forget()
            return
        muted = "ModernMuted.TLabel" if widgets.CTK_AVAILABLE else "TLabel"
        for granule, label in crumbs:
            link = ttk.Label(bar, text=us_code.crumb_label(label)
                             if self._doc.kind == "usc" else label,
                             foreground="#1a56b0", cursor="hand2")
            link.bind("<Button-1>",
                      lambda _e, g=granule: self._show_unit(g))
            link.pack(side="left")
            ttk.Label(bar, text="  ›  ", style=muted).pack(side="left")
        ttk.Label(bar, text=here).pack(side="left")
        bar.pack(fill="x", padx=16, pady=(8, 0), before=self._text_frame)

    def _go_up(self) -> None:
        """Alt+Up: the table of contents of the unit one level up."""
        crumbs = (self._unit.crumbs if self._unit is not None
                  else getattr(self._doc, "crumbs", None)
                  if self._doc.kind in ("usc", "rule", "cfr") else None)
        if crumbs:
            self._show_unit(crumbs[-1][0])

    def _show_unit(self, granule: str) -> None:
        """Replace the text with a unit's table of contents, fetched in the
        background, marking the section it was reached from."""
        if self._unit is None:
            self._unit_from = self._doc_section()
        self._status_var.set("Loading the table of contents…")
        source = self._contents_source()
        whole = self._CONTENTS_WHOLE.get(self._doc.kind, "Code")

        def run() -> None:
            try:
                unit = source.load_unit(granule)
            except Exception as exc:
                self._post_status(f"Could not load that part of the "
                                  f"{whole}: {exc}")
                return
            try:
                self._win.after(0, self._open_unit, unit)
            except tk.TclError:
                pass

        threading.Thread(target=run, daemon=True).start()

    def _post_status(self, message: str) -> None:
        try:
            self._win.after(0, self._status_var.set, message)
        except tk.TclError:
            pass

    def _open_unit(self, unit) -> None:
        self._unit = unit
        kind = getattr(unit, "kind", "usc")
        rules = kind == "rule"
        if kind == "cfr":
            name = (f"{unit.title} C.F.R." if unit.granule == unit.title
                    else f"{unit.title} C.F.R. {unit.label}")
        elif not rules:
            name = f"{unit.title} U.S.C. {unit.label}"
        elif unit.granule == unit.title:
            name = unit.heading             # "Federal Rules of Civil Procedure"
        else:
            name = f"{fed_rules.RULESETS[unit.title][0]} {unit.label}"
        self._win.title(f"{name} — {self._doc.source_name}")
        self._src_var.set(unit.url)
        self._notes_btn.configure(state="disabled")
        for button in (self._prev_btn, self._next_btn):
            button.configure(state="disabled")
        count = sum(1 for e in unit.entries if e.kind == "section")
        noun = "rule" if rules else "section"
        self._status_var.set(
            f"{unit.heading} — {count} {noun}{'s' if count != 1 else ''}"
            if count else unit.heading)
        self._render()

    def _render_unit(self) -> None:
        """A unit's table of contents: its heading, then its entries — the
        groups it is divided into, each unit or section a link that opens
        here — with the section it was reached from marked."""
        unit = self._unit
        txt = self._text
        txt.config(state="normal")
        txt.delete("1.0", "end")
        self._anchors = []
        txt.insert("end", unit.heading + "\n", ("sechead",))
        here: Optional[str] = None
        for index, entry in enumerate(unit.entries):
            indtag = f"ind{min(entry.depth, 6)}"
            if entry.kind == "group":
                txt.insert("end", entry.label + "\n", ("headline", indtag))
                continue
            start = txt.index("end-1c")
            if entry.kind == "section":
                action = ("usc-sec", f"{unit.title}:{entry.section}")
            else:
                action = ("usc-unit", str(index))
            txt.insert("end", entry.label,
                       ("enum", indtag, "citelink", self._new_link(action)))
            tail = f"  {entry.heading}" if entry.heading else ""
            if entry.kind == "unit" and entry.first_section:
                tail += f"  (§ {entry.first_section} et seq.)"
            txt.insert("end", tail + "\n", (indtag,))
            if (entry.kind == "section" and self._unit_from
                    and entry.section.lower() == self._unit_from.lower()):
                here = start
        if unit.partial:
            txt.insert("end", "More follows — open this part of the Code "
                              "in your browser for the rest.\n", ("credit",))
        if not unit.entries:
            host = getattr(unit, "host", "uscode.house.gov")
            whole = self._CONTENTS_WHOLE.get(getattr(unit, "kind", "usc"),
                                             "Code")
            txt.insert("end", f"{host} lists no contents for this "
                              f"part of the {whole}.\n", ("credit",))
        txt.config(state="disabled")
        self._finder.refresh()
        self._update_crumbs()
        if here:
            txt.tag_add("herebg", f"{here} linestart", f"{here} lineend")
            txt.see(here)
        else:
            txt.yview_moveto(0.0)

    def _open_section_here(self, title: str, section: str) -> None:
        """A section (or rule) chosen from a table of contents, shown in this
        window."""
        source = self._contents_source()
        self._status_var.set(
            f"Fetching {fed_rules.spec_label(f'{title}:{section}:')}…"
            if source is fed_rules
            else f"Fetching {title} C.F.R. § {section}…" if source is ecfr
            else f"Fetching {title} U.S.C. § {section}…")

        def run() -> None:
            try:
                doc = source.load_section(title, section)
            except Exception as exc:
                self._post_status(str(exc))
                return
            try:
                self._win.after(0, self._load_doc, doc)
            except tk.TclError:
                pass

        threading.Thread(target=run, daemon=True).start()

    def _open_unit_entry(self, index: int) -> None:
        """A unit chosen from a table of contents, its own contents shown
        here."""
        parent = self._unit
        if parent is None or not (0 <= index < len(parent.entries)):
            return
        entry = parent.entries[index]
        self._status_var.set(f"Loading {entry.label}…")
        source = self._contents_source()

        def run() -> None:
            try:
                unit = source.open_unit_entry(entry, parent)
            except Exception as exc:
                self._post_status(f"Could not open {entry.label}: {exc}")
                return
            try:
                self._win.after(0, self._open_unit, unit)
            except tk.TclError:
                pass

        threading.Thread(target=run, daemon=True).start()

    def _insert_refs(self, text: str, tags: tuple) -> None:
        """Insert paragraph text, linking citations to other U.S. Code /
        C.F.R. provisions — explicit citations plus the document's own
        cross-reference style ("section 102 of title 5"; "§ 1614.106")."""
        refs: list[tuple[int, int, str, str]] = []
        for m in us_code.USC_CITE_RE.finditer(text):
            refs.append((m.start(), m.end(), "usc", us_code.cite_spec(m)))
        for m in ecfr.CFR_CITE_RE.finditer(text):
            refs.append((m.start(), m.end(), "cfr", ecfr.cite_spec(m)))
        for m in fed_rules.RULE_CITE_RE.finditer(text):
            refs.append((m.start(), m.end(), "rule", fed_rules.cite_spec(m)))
        for m in constitution.CONST_CITE_RE.finditer(text):
            # Its citations, not a mention of "the First Amendment"; each
            # provision linked the first time only (see the loop below).
            if constitution.is_citation(m.group(0)):
                refs.append((m.start(), m.end(), "const",
                             constitution.cite_spec(m)))
        for c in state_statutes.iter_cites(text):
            kind, value = state_statutes.action_for(c)
            refs.append((c.start, c.end, kind, value))
        for m in statutes_at_large.STAT_CITE_RE.finditer(text):
            url = statutes_at_large.url_for(m)
            if url:  # Statutes at Large → free GovInfo scan (in-app PDF viewer)
                refs.append((m.start(), m.end(), "statpdf", url))
        for m in federal_register.FR_CITE_RE.finditer(text):
            url = federal_register.url_for(m)
            if url:
                refs.append((m.start(), m.end(), "frpdf", url))
        if self._doc.kind == "usc":
            for m in _USC_XREF_RE.finditer(text):
                title = m.group(3) or self._doc.title
                section = (m.group(1).replace("–", "-").replace("—", "-"))
                subs = re.findall(r"\(([^)]+)\)", m.group(2) or "")
                refs.append((m.start(), m.end(), "usc",
                             f"{title}:{section}:{','.join(subs)}"))
        elif self._doc.kind == "cfr":
            for m in _CFR_SECREF_RE.finditer(text):
                subs = re.findall(r"\(([^)]+)\)", m.group(2) or "")
                refs.append((m.start(), m.end(), "cfr",
                             f"{self._doc.title}:{m.group(1)}:"
                             f"{','.join(subs)}"))
        elif self._doc.kind == "rule":
            # A bare "Rule 801" on a federal-rules page means a rule in the
            # same set (e.g. FRE 801 → fre:801).  Qualified forms ("Fed. R.
            # Evid. 801") are caught above and win the overlap.
            for m in fed_rules.BARE_RULE_RE.finditer(text):
                refs.append((m.start(), m.end(), "rule",
                             fed_rules.bare_rule_spec(m, self._doc.set_key)))
        refs.sort(key=lambda r: (r[0], -r[1]))
        txt = self._text
        pos = 0
        linked = getattr(self, "_const_linked", None)
        if linked is None:
            linked = self._const_linked = set()
        for start, end, kind, spec in refs:
            if start < pos:
                continue  # overlapping match — first/longest wins
            if start > pos:
                txt.insert("end", text[pos:start], tags)
            if kind == "const" and spec in linked:
                txt.insert("end", text[start:end], tags)
            else:
                if kind == "const":
                    linked.add(spec)
                ltags = tags + ("citelink", self._new_link((kind, spec)))
                txt.insert("end", text[start:end], ltags)
            pos = end
        if pos < len(text):
            txt.insert("end", text[pos:], tags)

    def _new_link(self, action: tuple[str, str]) -> str:
        self._link_n += 1
        tag = f"lnk{self._link_n}"
        self._link_actions[tag] = action
        self._text.tag_bind(
            tag, "<Button-1>", lambda _e, t=tag: self._follow_link(t)
        )
        return tag

    def _follow_link(self, tag: str) -> None:
        action = self._link_actions.get(tag)
        if not action:
            return
        kind, value = action
        # An entry in a U.S. Code table of contents opens in this window.
        if kind == "usc-sec":
            title, _, section = value.partition(":")
            self._open_section_here(title, section)
            return
        if kind == "usc-unit":
            self._open_unit_entry(int(value))
            return
        if kind == "browse":
            # Cross-reference to a source we don't render in-app (e.g. a state
            # statute) — open it in the user's browser.
            webbrowser.open(value)
            self._status_var.set("Opened in your browser.")
            return
        if kind in ("statpdf", "frpdf"):
            pdf_window.open_statute_pdf(
                self._win, value, self._status_var.set, app=self._app
            )
            return
        if kind == "leghist":
            open_leghist(self._win, value, self._status_var.set,
                         app=self._app)
            return
        if kind == "sec":
            open_links.open_sec(self._win, value, self._status_var.set, app=self._app)
            return
        _fetch_statute_window(
            self._win, kind, value, self._status_var.set, app=self._app
        )

    # ------------------------------------------------------------------
    # Previous/next provision
    # ------------------------------------------------------------------

    def _refresh_neighbors(self) -> None:
        """Resolve the adjacent sections in the background (the C.F.R.
        side may fetch the title's structure tree) and grey the buttons
        accordingly."""
        self._prev_btn.configure(state="disabled")
        self._next_btn.configure(state="disabled")
        doc = self._doc

        def run() -> None:
            nb = doc.neighbors()

            def apply() -> None:
                if self._doc is not doc:
                    return  # user already navigated elsewhere
                self._neighbors = nb
                try:
                    self._prev_btn.configure(
                        state="normal" if nb[0] else "disabled")
                    self._next_btn.configure(
                        state="normal" if nb[1] else "disabled")
                except tk.TclError:
                    pass  # window closed while neighbors were resolving

            try:
                self._win.after(0, apply)
            except tk.TclError:
                pass

        threading.Thread(target=run, daemon=True).start()

    def _go_neighbor(self, which: int) -> None:
        target = self._neighbors[which]
        if not target:
            return
        mod = _STATUTE_SOURCES[self._doc.kind]
        self._prev_btn.configure(state="disabled")
        self._next_btn.configure(state="disabled")
        self._status_var.set(
            f"Fetching {'previous' if which == 0 else 'next'} section…"
        )

        def run() -> None:
            try:
                doc = mod.load_section(*target)
            except Exception as exc:
                msg = str(exc)

                def fail() -> None:
                    self._status_var.set(msg)
                    self._refresh_neighbors()

                try:
                    self._win.after(0, fail)
                except tk.TclError:
                    pass
                return
            try:
                self._win.after(0, self._load_doc, doc)
            except tk.TclError:
                pass

        threading.Thread(target=run, daemon=True).start()

    def _load_doc(self, doc, highlight: tuple = ()) -> None:
        """Show another section in this same window (prev/next nav, or one
        chosen from a table of contents)."""
        self._doc = doc
        self._unit = None
        self._highlight = tuple(highlight)
        self._has_notes = any(
            entry and str(entry[0]).startswith("note")
            for entry in doc.paras
        )
        self._notes_btn.configure(
            state="normal" if self._has_notes else "disabled")
        self._win.title(f"{doc.label} — {doc.source_name}")
        self._src_var.set(doc.url)
        self._status_var.set(doc.source_note)
        self._render()
        self._text.yview_moveto(0.0)
        self._refresh_neighbors()
        self._touch_bookmark()  # navigating here counts as accessing it

    def _pin_for(self, index: str) -> tuple:
        """Enumerator path of the paragraph containing a text index, for
        a pinpoint citation of the selection."""
        txt = self._text
        best: tuple = ()
        for pos, path in self._anchors:
            if txt.compare(pos, "<=", index):
                best = path
            else:
                break
        return best

    def _copy_cite(self) -> None:
        """Copy the selection (or all) with formatting, appending the
        Bluebook citation — pin-cited to the selection's subdivision."""
        txt = self._text
        try:
            start, end = txt.index("sel.first"), txt.index("sel.last")
            selected = True
        except tk.TclError:
            start, end = "1.0", "end-1c"
            selected = False
        if self._unit is not None:
            # A table of contents has no citation of its own to append.
            body = dump_statute_rtf(txt, start, end)
            how = rtf_output.copy_rich_clipboard(
                self._win, rtf_output.rtf_document(body),
                txt.get(start, end).rstrip() + "\n")
            what = "selection" if selected else "table of contents"
            self._status_var.set(f"Copied {what} as {how}.")
            return
        subs = self._pin_for(start) if selected else ()
        # The section sign bound to its number with a non-breaking space,
        # so "42 U.S.C. § 1983" never breaks after the "§" where it is
        # pasted.
        from google_scholar import bind_signs_to_numbers
        cite = bind_signs_to_numbers(self._doc.bluebook_cite(subs) + ".")
        body = dump_statute_rtf(txt, start, end)
        rtf = rtf_output.rtf_document(body + "\\pard\\sa120 " + rtf_escape(cite)
                                      + "\\par\n")
        plain = (bind_signs_to_numbers(txt.get(start, end).rstrip())
                 + "\n\n" + cite + "\n")
        how = rtf_output.copy_rich_clipboard(self._win, rtf, plain)
        what = "selection" if selected else "full text"
        self._status_var.set(f"Copied {what} as {how}; citation appended.")

    def _export_rtf(self) -> None:
        """Export the section as RTF with a heading block: the citation,
        then provenance, then the formatted text.  A table of contents on
        show is exported the same way under its own name."""
        unit = self._unit
        title = (f"{unit.title} U.S.C. {unit.label}" if unit is not None
                 else self._doc.bluebook_cite())
        head = (
            "\\pard\\qc\\sa60{\\b\\fs30 "
            + rtf_escape(title) + "}\\par\n"
            "\\pard\\qc\\sa240{\\fs18 "
            + rtf_escape(f"{self._doc.source_note} — {self._current_url()}")
            + "}\\par\n"
        )
        body = dump_statute_rtf(self._text, "1.0", "end-1c")
        rtf = rtf_output.rtf_document(head + body)
        default = (title if unit is not None
                   else self._doc.label.replace("§", "Sec."))
        path = filedialog.asksaveasfilename(
            defaultextension=".rtf",
            filetypes=[("Rich Text Format", "*.rtf"), ("All files", "*.*")],
            initialfile=f"{default}.rtf",
            title="Export Statute as RTF",
            parent=self._win,
        )
        if not path:
            return
        with open(path, "w", encoding="ascii", errors="replace") as f:
            f.write(rtf)
        self._status_var.set(f"Exported RTF: {path}")
        if messagebox.askyesno(
            "Export Complete", f"RTF saved to:\n{path}\n\nOpen it now?",
            parent=self._win,
        ):
            CourtListenerGUI._open_file(path)

    def _zoom(self, delta: int) -> None:
        global _OPINION_FONT_PT
        new = max(_OPINION_FONT_MIN,
                  min(_OPINION_FONT_MAX, self._base_size + delta))
        if new == self._base_size:
            return
        self._base_size = new
        _OPINION_FONT_PT = new
        _save_opinion_font_pt(new)
        self._fonts["base"].configure(size=new)
        self._fonts["bold"].configure(size=new)
        self._fonts["sechead"].configure(size=new + 2)
        self._fonts["small"].configure(size=max(new - 2, 8))
        self._fonts["smallbold"].configure(size=max(new - 2, 8))
        self._fit_tables()


# Every collection the cyclic garbage collector makes stops the whole app
# until it is done, and a full one walks every container object alive: the
# English Reports index alone is some 300,000 of them, so a full collection
# took 140 ms and more — a hitch, every five seconds, in any opinion being
# scrolled.  So the timer below collects only the young generations each
# second (what was made since the last: milliseconds' work), the whole
# heap once a minute and only while the reader is still, and nothing while
# they scroll or a window goes up.  The indexes loaded at start live
# as long as the app; once they are in, everything then alive is frozen out
# of later collections' walk (gc.freeze).
_GC_TICK_MS = 1000
_GC_RECHECK_MS = 100       # how soon a collection put off for the reader looks again
_GC_PUT_OFF_MAX_S = 5.0    # longest a young collection waits on the reader
_GC_FULL_EVERY_S = 60.0
_GC_FULL_QUIET_S = 1.0     # stillness a full collection waits for
_GC_FULL_PUT_OFF_MAX_S = 300.0


def _start_gc_timer(root: tk.Misc,
                    warmers: "tuple[threading.Thread, ...]" = ()) -> None:
    """Collect cyclic garbage on *root*'s (the Tk) thread, out of the
    reader's way (see above).  *warmers* are the threads loading the
    long-lived indexes: once they are done — and while no window is open,
    whose objects die with it — the heap is frozen."""
    now = time.monotonic()
    state = {"due": now, "full": now + _GC_FULL_EVERY_S, "freeze": True}

    def tick() -> None:
        now = time.monotonic()
        # How long the reader has been still: below zero while a scroll's
        # hold or a window going up keeps the gate shut (see load_watch.ui_busy).
        quiet = now - load_watch.UI_FIRST["until"]
        freeze = (state["freeze"]
                  and not any(t.is_alive() for t in warmers)
                  and not any(isinstance(w, tk.Toplevel)
                              for w in root.winfo_children()))
        if (freeze or now >= state["full"]) and (
                quiet >= _GC_FULL_QUIET_S
                or now - state["full"] >= _GC_FULL_PUT_OFF_MAX_S):
            gc.collect()
            if freeze:
                gc.freeze()
                state["freeze"] = False
            state["full"] = time.monotonic() + _GC_FULL_EVERY_S
        elif quiet >= 0 or now - state["due"] >= _GC_PUT_OFF_MAX_S:
            gc.collect(1)
        else:
            root.after(_GC_RECHECK_MS, tick)
            return
        flush_tk_image_graveyard()
        state["due"] = time.monotonic() + _GC_TICK_MS / 1000
        root.after(_GC_TICK_MS, tick)

    root.after(_GC_TICK_MS, tick)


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
    # only cycle collection is deferred to the timer (_start_gc_timer).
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
    _start_gc_timer(root, warmers)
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

