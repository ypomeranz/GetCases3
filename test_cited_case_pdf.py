"""Following citations from a PDF, and the U.S. Reports cite already on file.

1. The case name on the floating viewer's strip opens that case's **text**.
   For a PDF opened from the opinion reader it goes back to that reader; for a
   case reached by following a citation it opens the text the ordinary way,
   warmed in the background while the reader looks at the scan.

2. A citation clicked **inside a PDF** opens the cited case's own PDF in a
   viewer of its own, resolved by the routes the PDF button already uses, and
   falls back to the text when no scan exists anywhere.

3. A U.S. Reports cite that came with the opinion — from the opinion database
   or the opinion's own header — is what the PDF resolver tries first, before
   it goes looking for one on CourtListener or Google Scholar.

4. Google Scholar has no copy of every case.  Where the scan was found through
   CourtListener, its text is what the viewer's T button shows instead, and
   what names the window — the same job the Scholar page would have done.

The real classes, over a network, a disk and a screen of tables.
"""

import ast
import pathlib
import re
import tempfile
import types
import unittest
from types import SimpleNamespace
from unittest import mock

import app_source
import citations
import source_texts
import threading
import case_law_files
import case_lookup
import case_records
import cited_scan
import courtlistener_gui
import google_scholar
import output_fakes
import output_jobs
import pdf_pane
import print_dialog
import print_citation
import text_ahead
from case_records import cited_case_item
from cited_scan import CitedScan
from courtlistener_gui import CourtListenerGUI
from text_ahead import page_record

import bookmarks
from bookmarks import Bookmarks
from saved_documents import SavedDocuments
from scan_names import pin_page_number, printed_page_numbers, scan_page_for_pin
from source_texts import CasePdfTextSource
from citation_overrides import citation_identity_keys, update_overrides


SRC = app_source.SRC
TREE = app_source.TREE


class _Tk:
    TclError = Exception
    Misc = Menu = object


class _Thread:
    """Runs the worker inline, so a test sees the whole chain at once."""

    started: list = []

    def __init__(self, target=None, daemon=False, **_kw):
        self._target = target
        _Thread.started.append(self)

    def start(self):
        if self._target is not None:
            self._target()


def _source_of(cls: str, name: str) -> str:
    body = next(n.body for n in TREE.body
                if isinstance(n, ast.ClassDef) and n.name == cls)
    for node in body:
        if isinstance(node, ast.FunctionDef) and node.name == name:
            return app_source.segment(node)
    raise AssertionError(f"{cls} has no {name}")


def _fake_static_case_law_url(cite: str):
    """The static.case.law file a citation names, as the real one builds it."""
    m = re.fullmatch(r"(\d+)\s+(.+?)\s+(\d+)", cite or "")
    if not m:
        return None
    slug = re.sub(r"[^a-z0-9]", "", m.group(2).lower())
    return (f"https://static.case.law/{slug}/{int(m.group(1))}/case-pdfs/"
            f"{int(m.group(3)):04d}-01.pdf")


# ---------------------------------------------------------------------------
# 2. A citation clicked inside a PDF opens the cited case's PDF
# ---------------------------------------------------------------------------

RESOLVED: dict = {}          # cite -> url the resolver "finds"
FETCHED: dict = {}           # url  -> (bytes, final url)
CL_ITEMS: dict = {}          # cite -> the CourtListener cluster record


def fetch_pdf_bytes(url, client=None, timeout=30):
    return FETCHED.get(url)


def cl_item_for_citation(client, cite, name="", year=""):
    CL_LOOKUPS.append((cite, name))
    return CL_ITEMS.get(cite)


CL_LOOKUPS: list = []        # (cite, name) the fallback resolved a cluster by
CL_PARTS: dict = {}          # cluster id -> (parts, blocks, plain text, meta)
CL_CAPTIONS: dict = {}       # tuple(blocks) -> the caption they read as


def assemble_case_parts(client, item):
    return CL_PARTS.get(item.get("cluster_id"), ([], [], "", {}))


def _with(func, **stand_ins):
    """The real *func*, over a copy of its module's names with these put in
    place of theirs."""
    copy = types.FunctionType(
        func.__code__, {**func.__globals__, **stand_ins}, func.__name__,
        func.__defaults__)
    copy.__kwdefaults__ = func.__kwdefaults__
    return copy


#: The real fallback, and the real reading of the Bluebook pieces off what it
#: returns — so a test exercises the rules rather than a restatement of them.
COURTLISTENER_TEXT_SOURCE = _with(
    source_texts.courtlistener_text_source,
    cl_item_for_citation=cl_item_for_citation,
    case_text=SimpleNamespace(assemble_case_parts=assemble_case_parts),
    assemble_case_text=lambda client, item: "")

CASE_LAW_TEXTS: dict = {}    # cite -> the static.case.law text found for it
CASE_LAW_SCANS: dict = {}    # scan url -> the text that scan's own file holds
CASE_LAW_LOOKUPS: list = []  # (scan url, cites, name, date) each lookup got


def case_law_text_for_scan(pdf_url, cites, name="", date=""):
    """static.case.law's text of the pages the scan at *pdf_url* prints.

    The real one is exercised against real CAP URLs in
    ``test_bluebook_citations``; here it only has to record what it was asked,
    so a test can see that the scan on screen — not the first citation
    CourtListener happens to list — is what the lookup was keyed on.
    """
    CASE_LAW_LOOKUPS.append((pdf_url, tuple(cites), name, date))
    if pdf_url in CASE_LAW_SCANS:
        return CASE_LAW_SCANS[pdf_url]
    for cite in cites:
        source = CASE_LAW_TEXTS.get(cite)
        if source is not None:
            return source
    return None


def _case_law_source(text="The static.case.law text", parts=("cap part",),
                     blocks=("PEARSON v. DODD",), item=None):
    """A CAP source shaped the way the real one comes back."""
    return CasePdfTextSource(
        "case_law", "Text", "static.case.law",
        "https://static.case.law/us/410/cases/0113-01.json",
        text, dict(item or {}), list(parts), list(blocks), None)


CL_TEXT_RECORD = _with(
    source_texts.cl_text_record,
    scholar_caption_name=lambda blocks: CL_CAPTIONS.get(tuple(blocks), ""))


class _FakeReader:
    """A ``ReaderWindow`` built inside the viewer by its T button."""

    built: list = []

    def __init__(self, host, app, url, html, **kw):
        self.host, self.app, self.url, self.html, self.kw = (
            host, app, url, html, kw)
        _FakeReader.built.append(self)


def bluebook_display_name(item):
    TITLED.append(item)
    name = item.get("caseName") or ""
    cites = item.get("citation") or []
    return f"{name}, {cites[0]}" if name and cites else name


TITLED: list = []            # every item a window title was built from


SAVED_CONFIG: dict = {}    # what load_config returns
#: cite -> (the case's own citation, its name) for a page inside a case.
INSIDE: dict = {}
#: cite -> the cases of the books a shared reporter name may mean, a case
#: at the page in each, that nothing said which (see readings_to_ask).
READINGS: dict = {}
HEADER_COURTS: dict = {}   # opinion html -> the court its header names


def _header_court(blocks):
    """HEADER_COURTS' court for a page — or, stored as a callable, what
    reading it does (raises, say)."""
    court = HEADER_COURTS.get(blocks, "")
    return court() if callable(court) else court


#: The scans kept beside bookmarks: url -> bytes, as the app's cache would
#: hold them.
BOOKMARKED_SCANS: dict = {}

class _ScanOnlyRace:
    """Stands in for CaseOpenRace here, where workers run inline: the scan
    lookup reports to it, and it opens what that lookup finds as the lookup
    always has — the race between the scan and the text, which needs real
    threads, is test_case_open_race's to check."""

    def __init__(self, app, parent, *, cite, name="", pin="", year="",
                 client=None, fetcher=None, watch=None, status=None,
                 scholar_url="", item=None, on_nothing=None,
                 prefer_scan=False):
        self.app, self.parent, self.cite, self.name = app, parent, cite, name
        self.pin, self.client, self.watch = pin, client, watch
        self.status = status
        self.on_nothing = on_nothing

    def start(self):
        pass

    def official_scan(self):
        return None

    def case_law_scan(self):
        return None

    def cl_item(self):
        return case_records.cited_case_item(self.client, self.cite,
                                            self.name)

    def use_us_cite(self, item):
        pass

    def may_ask(self):
        return True

    def scan_found(self, data, url, meta, item, shown_name):
        self.app.show_cited_case(
            self.parent, data, url, self.cite, shown_name, pin=self.pin,
            item=item, status=self.status, watch=self.watch, page_meta=meta)

    def scan_missing(self, reason=""):
        if self.on_nothing is not None:
            self.watch.to_text(reason)
            self.on_nothing()

    def scan_refused(self, message):
        self.watch.fail(message)


def _threads():
    """``threading``, with the workers run where they are started."""
    return SimpleNamespace(Thread=_Thread, Lock=threading.Lock,
                           Timer=mock.Mock())


#: What the lookup, the scan's window and the text behind it are given in
#: place of the network, the disk and the screen.
STAND_INS = {
    case_lookup: {
        "threading": _threads(),
        "CaseOpenRace": _ScanOnlyRace,
        "shared_pdf_bytes": fetch_pdf_bytes,
        "bookmark_pdf_read": lambda url: BOOKMARKED_SCANS.get(url),
        "readings_to_ask": lambda cite, name="", year="", cited_in="": list(
            READINGS.get(cite, ())),
        "case_law_case_containing_page": lambda cite, name="": INSIDE.get(
            cite.split("@")[0]),
        "choose_case_law_page_opinion": (
            lambda parent, opinions, title, bring_to_front=None:
            ASKED.append((title, [o.name for o in opinions]))
            or (PICKED[0](opinions) if PICKED else None)),
        "is_the_named_case": lambda name, other: name == other,
    },
    cited_scan: {
        "threading": _threads(),
        "FloatingPdfWindow": lambda *a, **kw: _FakeViewer(*a, **kw),
        "load_config": lambda: dict(SAVED_CONFIG),
        "read_scan": lambda data, url="", **_kw: {
            "url": url, "pages": [[("c", (0, 0, 1, 1))]], "italics": [],
            "links": {0: ["x"]}, "quiet": set(), "sections": []},
        "cite_printed_on": lambda pages: "",
        "yield_to_ui": lambda: None,
        "is_us_reports_pdf": lambda url: "usrep" in (url or "").lower(),
        "static_case_law_url": _fake_static_case_law_url,
        "bluebook_display_name": bluebook_display_name,
        "build_default_filename": lambda item: (FILENAMES.append(item)
                                                or "NAME"),
        # None of these scans is a slip opinion with its own text.
        "slip_text_source": lambda data, url, item=None: None,
        "cl_text_record": CL_TEXT_RECORD,
    },
    output_jobs: {
        "start": output_fakes.at_once,
        "still_open": lambda parent: parent,
        "filedialog": mock.Mock(),
        "messagebox": mock.Mock(),
    },
    print_dialog: {
        "named_temp_pdf_path": lambda stem: str(
            pathlib.Path(tempfile.gettempdir()) / f"{stem}.pdf"),
        "print_pdf_file": lambda parent, path, status: PRINTED.append(path),
    },
    bookmarks: {
        "bookmark_pdf_save": lambda url, data: BOOKMARKED_SCANS.__setitem__(
            url, data) or True,
        "bookmark_pdf_delete": lambda url: BOOKMARKED_SCANS.pop(url, None),
    },
    text_ahead: {
        "threading": _threads(),
        "scan_opinion_links_ahead": lambda html: None,
        "citation_search_variants": lambda cite: (cite,),
        "fallback_decision_year": lambda *_a, **_kw: "",
        "opinion_db": SimpleNamespace(extract_record=lambda url, html: None),
        "scholar_header_court": lambda blocks: _header_court(blocks),
        "scholar_caption_name": lambda blocks: CAPTIONS.get(blocks, ""),
        "scholar_body_text": lambda blocks: "",
        # The abbreviator has tests of its own; a caption comes through as
        # it is.
        "abbreviate_case_name": lambda name, **_kw: name,
    },
    courtlistener_gui: {
        "citation_link_name": lambda snippet, cite="": snippet.strip()},
    google_scholar: {"parse_opinion_blocks": lambda html: html},
    source_texts: {
        "case_law_text_for_scan": case_law_text_for_scan,
        "courtlistener_text_source": COURTLISTENER_TEXT_SOURCE,
    },
    # What the indexes and static.case.law know: tests of its own.
    case_records: {"cl_item_for_citation": cl_item_for_citation,
                   "printed_record": lambda *_a, **_kw: None},
    case_law_files: {
        "case_law_opinion_name": lambda opinion: opinion.name,
        # The official forms, with no ambiguous reporter to choose among.
        "official_series_for": lambda cite, name="", year="": (
            ["5 U.S. 137"] if "Cranch" in cite
            else citations.state_nominative_cites(cite)),
    },
    pdf_pane: {"measure_pdf_pages": lambda data: MEASURED.get(data)},
    print_citation: {"case_law_print_citation": lambda *a, **kw: "HEADER"},
}
_PATCHES: list = []


def setUpModule():
    for module, names in STAND_INS.items():
        _PATCHES.append(mock.patch.multiple(module, **names))
        _PATCHES[-1].start()


def tearDownModule():
    while _PATCHES:
        _PATCHES.pop().stop()


#: What the reader was asked (title, the cases offered), and how a test has
#: them answer: PICKED[0](opinions) -> the one chosen, or None to cancel.
ASKED: list = []
PICKED: list = []

TEXT_OPENS: list = []
FILENAMES: list = []
PRINTED: list = []
CAPTIONS: dict = {}          # opinion html -> what its caption reads as
MEASURED: dict = {}          # pdf bytes -> the pages' measurements


class _FakeWatch:
    """A slow document's status window (LoadWatch), recording what the load
    told it."""

    def __init__(self, parent, label, cite=""):
        self.parent, self.label, self.cite = parent, label, cite
        self.cancelled = False
        self.claimed = False
        self.geometry = None        # where its window stood, if it showed
        self.told: list = []        # ("to_text" | "fail" | "finish", text)

    def step(self, text):
        pass

    def hand_off(self):
        self.told.append(("hand_off", ""))
        return self.geometry

    def to_text(self, reason):
        self.told.append(("to_text", reason))

    def fail(self, message):
        self.told.append(("fail", message))

    def finish(self):
        self.told.append(("finish", ""))


class _FakeViewer:
    opened: list = []

    def __init__(self, parent, data, url, title, **kw):
        self.parent, self.data, self.url, self.title = parent, data, url, title
        self.kw = kw
        self._win = f"toplevel of {title}"   # what a click here starts from
        self.surfaced = 0
        self.analyses = []
        self.scrolled: list = []
        self.at_page = None
        self.living = True
        _FakeViewer.opened.append(self)

    def surface(self):
        self.surfaced += 1

    def set_title(self, title):
        self.title = title

    def current_title(self):
        return self.title

    def apply_analysis(self, result):
        self.analyses.append(result)

    def alive(self):
        return self.living

    def viewport_page(self):
        return self.at_page

    def scroll_to_page(self, page, y_pt=None):
        self.scrolled.append(page)
        self.at_page = page


class _FakeHost:
    def winfo_toplevel(self):
        return self


class _Bookmarks(Bookmarks):
    """The bookmarks, with the config file left alone."""

    def __init__(self):
        with mock.patch.object(bookmarks, "load_config", return_value={}):
            super().__init__()
        self.touched: list = []          # keys marked accessed-now

    def _changed(self):
        pass

    def touch(self, key):
        self.touched.append(key)


class _App:
    """The app: its own way of opening a case, over a network of tables."""

    open_cited_case_pdf = CourtListenerGUI.open_cited_case_pdf
    show_cited_case = CourtListenerGUI.show_cited_case
    cited_pdf_window_closed = CourtListenerGUI.cited_pdf_window_closed

    def __init__(self, token="tok", resolves=True, scholar=True):
        self.root = _FakeHost()
        self._token_var = mock.Mock()
        self._token_var.get.return_value = token
        self.cited_pdf_windows = set()
        self.resolved_items = []
        self._resolves = resolves
        self._scholar_has_it = scholar   # whether Scholar carries the case
        self.scholar_calls = []
        self.scholar_names = []          # (case_name, year) each call had
        self.recent_cases = mock.Mock()
        self.bookmarks = _Bookmarks()
        self.history = mock.Mock()
        self.root_status: list = []

    def say_status(self, text):
        self.root_status.append(text)

    # --- collaborators ---
    def watch_load(self, parent, label, cite=""):
        self.watches = getattr(self, "watches", []) + [
            _FakeWatch(parent, label, cite)]
        return self.watches[-1]

    def get_client(self):
        return "client"

    def find_scan(self, client, item):
        self.resolved_items.append(item)
        if not self._resolves:
            return None
        for cite in item.get("citation") or []:
            if cite in RESOLVED:
                return RESOLVED[cite]
        return None

    def post_root(self, fn, *args):
        fn(*args)

    def open_text_reader(self, host, url="", html="", **kw):
        return _FakeReader(host, self, url, html, **kw)

    def follow_citation(self, parent, action, status=None, snippet=""):
        TEXT_OPENS.append(((self, parent, action, status),
                           {"snippet": snippet}))

    def scholar_fetcher(self):
        def fetch(cite, case_name="", year=""):
            self.scholar_calls.append(cite)
            self.scholar_names.append((case_name, year))
            if not self._scholar_has_it:
                return None
            return (f"https://scholar.test/{cite}", "<html>")

        return mock.Mock(fetch_by_citation=fetch)


class PageInsideACaseTests(unittest.TestCase):
    """Corfield v. Coryell, 6 F. Cas. 546 (C.C.E.D. Pa. 1823): "So as to
    trover. … 8 Johns. 435" cites the fourth page of Putnam v. Wyley, 8
    Johns. 432, as old opinions do.  No case begins at 435."""

    SCAN = "https://static.case.law/johns/8/case-pdfs/0432-01.pdf"

    def setUp(self):
        RESOLVED.clear(); FETCHED.clear(); CL_ITEMS.clear()
        TEXT_OPENS.clear(); _FakeViewer.opened.clear(); _Thread.started.clear()
        INSIDE.clear()
        INSIDE["8 Johns. 435"] = ("8 Johns. 432", "Putnam v. Wyley")
        RESOLVED["8 Johns. 432"] = self.SCAN
        FETCHED[self.SCAN] = (b"%PDF-J", self.SCAN)
        self.app = _App()
        self.addCleanup(INSIDE.clear)

    def _click(self, year, cite="8 Johns. 435"):
        # A bare citation: the link names no case (here, an empty snippet,
        # which this harness's name reader passes through).
        return self.app.open_cited_case_pdf(
            _FakeHost(), ("cite", cite), "", lambda _s: None,
            fallback=lambda: TEXT_OPENS.append(cite), context_year=year)

    def test_the_case_the_page_is_in_opens(self):
        self.assertTrue(self._click("1823"))
        self.assertEqual(len(_FakeViewer.opened), 1)
        self.assertEqual(_FakeViewer.opened[0].data, b"%PDF-J")
        self.assertIn("Putnam v. Wyley", _FakeViewer.opened[0].title)
        self.assertIn("8 Johns. 432", _FakeViewer.opened[0].title)
        self.assertEqual(TEXT_OPENS, [])

    def test_a_modern_opinion_s_citation_is_taken_at_its_word(self):
        # Opinions cite cases by their first pages now: one that names a page
        # no case begins on is looked for there, as before.
        self.assertTrue(self._click("2015"))
        self.assertEqual(_FakeViewer.opened, [])
        self.assertEqual(TEXT_OPENS, ["8 Johns. 435"])

    def test_a_reporter_cited_by_its_own_name_wherever_it_is_read(self):
        # "1 Cranch 170" is Marbury v. Madison, 5 U.S. 137, at 170, even in a
        # modern opinion or typed into Spotlight: no one cites the early
        # reporters by their own names now.
        INSIDE["1 Cranch 170"] = ("5 U.S. 137", "Marbury v. Madison")
        RESOLVED["5 U.S. 137"] = "https://loc.test/usrep005137.pdf"
        FETCHED[RESOLVED["5 U.S. 137"]] = (b"%PDF-M", RESOLVED["5 U.S. 137"])
        for year in ("2015", ""):
            with self.subTest(year=year):
                _FakeViewer.opened.clear()
                self._click(year, "1 Cranch 170")
                self.assertEqual(_FakeViewer.opened[0].data, b"%PDF-M")
                self.assertIn("Marbury v. Madison",
                              _FakeViewer.opened[0].title)

    def test_a_page_a_case_begins_on_is_that_case(self):
        RESOLVED["8 Johns. 436"] = self.SCAN.replace("0432", "0436")
        FETCHED[RESOLVED["8 Johns. 436"]] = (b"%PDF-K", RESOLVED["8 Johns. 436"])
        self._click("1823", "8 Johns. 436")
        self.assertEqual(_FakeViewer.opened[0].data, b"%PDF-K")


class CitedCasePdfTests(unittest.TestCase):
    def setUp(self):
        RESOLVED.clear(); FETCHED.clear(); CL_ITEMS.clear()
        TEXT_OPENS.clear(); _FakeViewer.opened.clear(); _Thread.started.clear()
        RESOLVED["410 U.S. 113"] = "https://loc.test/usrep410113.pdf"
        FETCHED["https://loc.test/usrep410113.pdf"] = (
            b"%PDF-1", "https://loc.test/usrep410113.pdf")
        self.app = _App()
        self.status = []

    def _click(self, action=("cite", "410 U.S. 113"), snippet="Roe v. Wade",
               fallback=None):
        return self.app.open_cited_case_pdf(
            _FakeHost(), action, snippet, self.status.append,
            fallback=fallback)

    def test_a_case_citation_opens_the_cited_case_s_pdf(self):
        self.assertTrue(self._click())
        self.assertEqual(len(_FakeViewer.opened), 1)
        self.assertEqual(_FakeViewer.opened[0].data, b"%PDF-1")

    def test_the_viewer_is_named_for_the_case_and_cite(self):
        self._click()
        self.assertEqual(_FakeViewer.opened[0].title,
                         "Roe v. Wade — 410 U.S. 113")

    def test_it_comes_to_the_front(self):
        self._click()
        self.assertEqual(_FakeViewer.opened[0].surfaced, 1)

    MINE = "Roe v. Wade, 410 U.S. 113 (1973) (as I cite it)"

    def _save(self, citation):
        SAVED_CONFIG.clear()
        if citation:
            SAVED_CONFIG["citation_overrides"] = update_overrides(
                {}, citation_identity_keys({}, "410 U.S. 113"), citation)

    def test_a_citation_the_reader_saved_names_the_viewer(self):
        self._save(self.MINE)
        try:
            self._click()
        finally:
            self._save("")
        self.assertEqual(_FakeViewer.opened[0].title, self.MINE)

    def test_an_edit_in_the_text_beside_it_renames_the_viewer(self):
        self._click()
        viewer = _FakeViewer.opened[0]
        automatic = viewer.title
        self._save(self.MINE)
        try:
            viewer.kw["on_citation_edited"]()
            self.assertEqual(viewer.title, self.MINE)
        finally:
            self._save("")
        # Restoring automatic Bluebooking restores the automatic name.
        viewer.kw["on_citation_edited"]()
        self.assertNotEqual(viewer.title, self.MINE)
        self.assertIn("410 U.S. 113", viewer.title)
        self.assertNotEqual(automatic, "")

    def test_a_us_reports_scan_gets_the_roomier_margin(self):
        self._click()
        self.assertEqual(_FakeViewer.opened[0].kw["margin"], 18 * 3)

    def test_the_app_owns_it_and_the_window_it_came_from_only_places_it(self):
        # Closing the case the citation was in must leave this one open.
        origin = _FakeHost()
        for parent, beside in ((origin, origin), (self.app.root, None),
                               (None, None)):
            _FakeViewer.opened.clear()
            self.app.open_cited_case_pdf(parent, ("cite", "410 U.S. 113"))
            viewer, = _FakeViewer.opened
            self.assertIs(viewer.parent, self.app.root)
            self.assertIs(viewer.kw["anchor"], beside)

    def test_a_case_followed_from_it_races_its_scan_against_its_text(self):
        self._click()
        self.app.open_cited_case_pdf = mock.Mock(return_value=True)
        viewer = _FakeViewer.opened[0]
        viewer.kw["on_cite"](("cite", "381 U.S. 479"), "Griswold")
        args, given = self.app.open_cited_case_pdf.call_args
        self.assertEqual(args[:3],
                         (viewer._win, ("cite", "381 U.S. 479"), "Griswold"))
        self.assertTrue(given["race"] and given["prefer_scan"])
        self.assertEqual(given["context_name"], "Roe v. Wade")
        viewer.living = False       # it was closed as the click was made
        viewer.kw["on_cite"](("cite", "381 U.S. 479"), "Griswold")
        self.assertIs(self.app.open_cited_case_pdf.call_args.args[0],
                      self.app.root)

    def test_what_was_read_off_the_pages_goes_to_the_text(self):
        self._click()
        viewer = _FakeViewer.opened[0]
        reader = viewer.kw["on_build_text"]("body")
        self.assertIs(reader.kw["initial_pdf_analysis"], viewer.analyses[0])

    def test_scholar_is_left_out_of_a_race_where_it_has_said_no(self):
        for scholar in (True, False):
            with mock.patch.object(case_lookup, "CaseOpenRace",
                                   side_effect=_ScanOnlyRace) as race:
                self.app.open_cited_case_pdf(
                    _FakeHost(), ("cite", "410 U.S. 113"), race=True,
                    scholar=scholar)
            self.assertEqual(race.call_args.kwargs["fetcher"] is not None,
                             scholar)

    def test_it_is_put_among_the_cases_opened_lately(self):
        self._click()
        opened = self.app.recent_cases.opened.call_args.args[0]
        self.assertEqual(opened["caseName"], "Roe v. Wade")
        self.assertIn("410 U.S. 113", opened["citation"])

    def test_the_app_holds_the_window_until_it_closes(self):
        self._click()
        window = _FakeViewer.opened[0]
        self.assertIn(window, self.app.cited_pdf_windows)
        self.app.cited_pdf_window_closed(window)
        self.assertNotIn(window, self.app.cited_pdf_windows)

    def test_the_pin_is_reported_but_the_scan_is_what_opens(self):
        self._click(action=("cite", "410 U.S. 113@153"))
        self.assertEqual(len(_FakeViewer.opened), 1)
        self.assertTrue(any("153" in s for s in self.status))

    def test_and_the_scan_opens_at_the_page_the_pin_names(self):
        self._click(action=("cite", "410 U.S. 113@153"))
        # 153 is the 41st page of a scan that starts at 113.
        self.assertEqual(_FakeViewer.opened[0].scrolled[0], 40)

    def test_a_citation_with_no_pin_opens_at_the_start(self):
        self._click(action=("cite", "410 U.S. 113"))
        self.assertEqual(_FakeViewer.opened[0].scrolled, [])

    def test_a_pin_in_another_reporter_is_not_counted_against_this_one(self):
        # The link cites the Supreme Court Reporter; the scan found for it is
        # the U.S. Reports, whose pages break somewhere else entirely.
        RESOLVED["93 S. Ct. 705"] = "https://loc.test/usrep410113.pdf"
        self._click(action=("cite", "93 S. Ct. 705@710"))
        self.assertEqual(_FakeViewer.opened[0].scrolled, [])

    def test_a_pin_opens_its_page_of_a_reporter_the_slug_table_lacks(self):
        # Wakely v. Hart, 6 Binn. 316, 318, followed out of Acevedo: the
        # file's own name says nothing ("binn" is no reporter in the table),
        # but it was found by the very citation clicked.
        url = "https://static.case.law/binn/6/case-pdfs/0316-01.pdf"
        RESOLVED["6 Binn. 316"] = url
        FETCHED[url] = (b"%PDF-binn", url)
        self._click(action=("cite", "6 Binn. 316@318"), snippet="Wakely v. Hart")
        self.assertEqual(_FakeViewer.opened[0].scrolled[0], 2)

    def test_but_not_a_parallel_reporter_s_pin_on_another_s_file(self):
        # "142 N. E. 583, 585" found only in the New York Reports' file: its
        # pages break elsewhere, so no page is guessed at.
        url = "https://static.case.law/ny/237/case-pdfs/0193-01.pdf"
        RESOLVED["142 N.E. 583"] = url
        FETCHED[url] = (b"%PDF-ny", url)
        self._click(action=("cite", "142 N.E. 583@585"), snippet="People v. Chiagles")
        self.assertEqual(_FakeViewer.opened[0].scrolled, [])

    def test_no_scan_anywhere_falls_back_to_the_text(self):
        self.app._resolves = False
        fallback = mock.Mock()
        self._click(fallback=fallback)
        self.assertEqual(_FakeViewer.opened, [])
        fallback.assert_called_once_with()

    # --- a slow document's status window (see LoadWatch) ---

    def test_the_load_is_watched_under_the_case_s_name(self):
        self._click()
        (watch,) = self.app.watches
        self.assertEqual((watch.label, watch.cite),
                         ("Roe v. Wade, 410 U.S. 113", "410 U.S. 113"))

    def test_the_scan_opens_where_its_status_window_stood(self):
        watch_load = self.app.watch_load

        def slow(parent, label, cite=""):
            watch = watch_load(parent, label, cite)
            watch.geometry = "720x880+900+40"
            return watch

        self.app.watch_load = slow
        self._click()
        self.assertEqual(_FakeViewer.opened[0].kw["geometry"],
                         "720x880+900+40")
        self.assertIn(("hand_off", ""), self.app.watches[0].told)

    def test_or_where_the_viewer_would_have_gone_had_it_come_quickly(self):
        self._click()
        self.assertEqual(_FakeViewer.opened[0].kw["geometry"], "")

    def test_its_pages_are_measured_before_the_viewer_opens(self):
        MEASURED[b"%PDF-1"] = [(612.0, 792.0, (0.0, 0.0, 1.0, 1.0))]
        try:
            self._click()
        finally:
            MEASURED.clear()
        self.assertEqual(_FakeViewer.opened[0].kw["page_meta"],
                         [(612.0, 792.0, (0.0, 0.0, 1.0, 1.0))])

    def test_a_case_the_reader_stopped_waiting_for_is_let_go(self):
        watch_load = self.app.watch_load

        def given_up(parent, label, cite=""):
            watch = watch_load(parent, label, cite)
            watch.cancelled = True
            return watch

        self.app.watch_load = given_up
        fallback = mock.Mock()
        self._click(fallback=fallback)
        self.assertEqual(_FakeViewer.opened, [])
        fallback.assert_not_called()

    def test_no_scan_waits_on_the_text_that_falls_back_to(self):
        self.app._resolves = False

        def takes_it_up():
            self.app.watches[0].claimed = True   # as a text lookup does

        self._click(fallback=takes_it_up)
        told = self.app.watches[0].told
        self.assertEqual(told[0][0], "to_text")
        self.assertNotIn(("finish", ""), told)

    def test_a_fallback_that_will_not_say_how_it_ends_ends_the_wait(self):
        self.app._resolves = False
        self._click(fallback=mock.Mock())
        self.assertEqual([t for t, _ in self.app.watches[0].told],
                         ["to_text", "finish"])

    def test_no_scan_and_nothing_to_fall_back_to_says_so(self):
        self.app._resolves = False
        self._click()
        self.assertEqual(self.app.watches[0].told,
                         [("fail", "No scan of it could be found.")])

    def test_a_scan_that_will_not_download_falls_back_too(self):
        FETCHED.clear()
        fallback = mock.Mock()
        self._click(fallback=fallback)
        self.assertEqual(_FakeViewer.opened, [])
        fallback.assert_called_once_with()

    def test_a_statute_citation_is_not_ours_to_open(self):
        self.assertFalse(self._click(action=("statute", "42 U.S.C. 1983")))
        self.assertEqual(_FakeViewer.opened, [])

    def test_an_empty_citation_is_not_ours_either(self):
        self.assertFalse(self._click(action=("cite", "   ")))

    def test_the_text_is_fetched_while_the_reader_looks_at_the_scan(self):
        # So the case name on the strip opens a page already in hand.
        self._click()
        self.assertEqual(self.app.scholar_calls, ["410 U.S. 113"])

    # --- which case at the page the text lookup asks for ----------------
    # Two cases can begin on one reporter page (NetChoice, LLC v. Fitch shares
    # 145 S. Ct. 2658 with another case); the name is what tells Google
    # Scholar which is meant.

    def test_the_text_lookup_is_told_the_name_the_link_carries(self):
        self._click()
        self.assertEqual(self.app.scholar_names, [("Roe v. Wade", "")])

    def test_a_bare_cite_is_named_by_the_cluster_its_scan_came_from(self):
        # No caption on the link: the case whose pages are shown names it, so
        # the text beside the scan is of that case and not its page-mate.
        CL_ITEMS["410 U.S. 113"] = {
            "cluster_id": 1, "caseName": "Roe v. Wade",
            "citation": ["410 U.S. 113"], "dateFiled": "1973-01-22"}
        self._click(snippet="")
        self.assertEqual(self.app.scholar_names, [("Roe v. Wade", "1973")])

    def test_a_name_the_caller_has_on_its_own_is_used(self):
        # A Google Scholar link, or a search result, has the caption already —
        # not a highlighted "Name, cite" to read it from.
        CL_LOOKUPS.clear()
        RESOLVED["145 S. Ct. 2658"] = "https://loc.test/sct2658.pdf"
        FETCHED["https://loc.test/sct2658.pdf"] = (
            b"%PDF-3", "https://loc.test/sct2658.pdf")
        self.app.open_cited_case_pdf(
            _FakeHost(), ("cite", "145 S. Ct. 2658"), "", self.status.append,
            name="<mark>NetChoice</mark>, LLC v. Fitch")
        self.assertEqual(CL_LOOKUPS,
                         [("145 S. Ct. 2658", "NetChoice, LLC v. Fitch")])
        self.assertEqual(self.app.scholar_names,
                         [("NetChoice, LLC v. Fitch", "")])
        self.assertEqual(_FakeViewer.opened[0].title,
                         "NetChoice, LLC v. Fitch — 145 S. Ct. 2658")

    def test_a_citation_inside_that_scan_opens_its_case_too(self):
        # Following citations from scan to scan, not just the first hop.
        RESOLVED["381 U.S. 479"] = "https://loc.test/usrep381479.pdf"
        FETCHED["https://loc.test/usrep381479.pdf"] = (
            b"%PDF-2", "https://loc.test/usrep381479.pdf")
        self._click()
        _FakeViewer.opened[0].kw["on_cite"](
            ("cite", "381 U.S. 479"), "Griswold v. Connecticut")
        self.assertEqual(len(_FakeViewer.opened), 2)
        self.assertEqual(_FakeViewer.opened[1].data, b"%PDF-2")

    def test_a_statute_inside_that_scan_opens_as_well(self):
        # The scan lookup has no answer for anything but a case, so a statute,
        # a rule or a regulation clicked on these pages has to go on to the
        # ordinary opener rather than fall on the floor.
        self._click()
        _FakeViewer.opened[0].kw["on_cite"](
            ("usc", "42:1983:"), "42 U.S.C. § 1983")
        self.assertEqual(len(_FakeViewer.opened), 1)   # no second scan
        self.assertEqual([args[2] for args, _kw in TEXT_OPENS],
                         [("usc", "42:1983:")])

    def test_and_so_do_the_other_sources_that_are_not_cases(self):
        self._click()
        for action in (("statpdf", "https://govinfo.test/statute/14/27"),
                       ("cfr", "29:1614.105:a,1"),
                       ("engrep", "156:145")):
            _FakeViewer.opened[0].kw["on_cite"](action, "")
        self.assertEqual([args[2] for args, _kw in TEXT_OPENS],
                         [("statpdf", "https://govinfo.test/statute/14/27"),
                          ("cfr", "29:1614.105:a,1"),
                          ("engrep", "156:145")])

    def test_a_statute_click_starts_from_the_scan_it_was_clicked_in(self):
        # Not from the window that scan was opened out of, which may be gone.
        self._click()
        window = _FakeViewer.opened[0]
        window.kw["on_cite"](("usc", "42:1983:"), "")
        self.assertIs(TEXT_OPENS[0][0][1], window._win)

    def test_the_viewer_can_save_and_print_the_scan(self):
        self._click()
        kw = _FakeViewer.opened[0].kw
        self.assertIsNotNone(kw["on_save"])
        self.assertIsNotNone(kw["on_print"])

    def test_the_scan_gets_clickable_citations_and_search(self):
        self._click()
        analysis = _FakeViewer.opened[0].analyses[0]
        self.assertEqual(analysis["url"],
                         "https://loc.test/usrep410113.pdf")
        self.assertIn(0, analysis["links"])


_ORDERS_PAGE_PDF = "https://static.case.law/us/498/case-pdfs/0807-01.pdf"


class _OrdersApp(_App):
    """The resolver meeting 498 U.S. 807, where eleven cases begin: showing
    the page itself when it is all orders (``page=True``), else unable to
    choose among them."""

    def __init__(self, page=False, **kw):
        super().__init__(**kw)
        self.page = page
        self.toasts: list = []

    def find_scan(self, client, item):
        self.resolved_items.append(dict(item))
        if self.page:
            item["_orders_page"] = True
            return _ORDERS_PAGE_PDF
        item["_page_mates"] = 11
        return None

    def _spotlight_notify(self, message, duration_ms=4000):
        self.toasts.append(message)


_APPX = "18 F. App'x 81"
_MCCARTHY = "https://static.case.law/f-appx/18/case-pdfs/0081-01.pdf"
_JOHNSON = "https://static.case.law/f-appx/18/case-pdfs/0081-02.pdf"


class _PageMatesApp(_App):
    """The resolver meeting 18 F. App'x 81, where United States v. McCarthy
    and Johnson v. United States both begin, with nothing to say which: it
    offers both, the first's scan to hand (see case_law_pdf_choices_for_cites
    and us_reports_page_choice)."""

    def find_scan(self, client, item):
        self.resolved_items.append(dict(item))
        item["_case_law_pdf_choices"] = [
            SimpleNamespace(cite=_APPX, url=url, pick=True,
                            opinion=SimpleNamespace(url=url, name=name))
            for url, name in ((_MCCARTHY, "United States v. McCarthy"),
                              (_JOHNSON, "Johnson v. United States"))]
        return _MCCARTHY


class PageMatesAskTests(unittest.TestCase):
    """A citation several cases begin at, clicked in Chrome or in a case on
    screen with nothing to say which, asks — it opened the first."""

    def setUp(self):
        RESOLVED.clear(); FETCHED.clear(); CL_ITEMS.clear()
        TEXT_OPENS.clear(); _FakeViewer.opened.clear(); _Thread.started.clear()
        ASKED.clear(); PICKED.clear()
        FETCHED[_MCCARTHY] = (b"%PDF-mccarthy", _MCCARTHY)
        FETCHED[_JOHNSON] = (b"%PDF-johnson", _JOHNSON)
        self.app = _PageMatesApp()

    def _click(self):
        return self.app.open_cited_case_pdf(
            _FakeHost(), ("cite", _APPX), _APPX, lambda _s: None,
            fallback=lambda: None)

    def test_the_reader_picks_and_that_case_opens(self):
        PICKED.append(lambda opinions: opinions[1])
        self.assertTrue(self._click())
        self.assertEqual(ASKED, [(_APPX, ["United States v. McCarthy",
                                          "Johnson v. United States"])])
        (viewer,) = _FakeViewer.opened
        self.assertEqual(viewer.data, b"%PDF-johnson")
        self.assertIn("Johnson v. United States", viewer.title)

    def test_cancelling_opens_nothing(self):
        self.assertTrue(self._click())          # no answer: cancelled
        self.assertEqual(len(ASKED), 1)
        self.assertEqual(_FakeViewer.opened, [])
        self.assertEqual(self.app.watches[-1].told, [("finish", "")])

    def test_a_case_settled_by_its_name_is_not_asked_about(self):
        app = self.app

        def settled(client, item):
            app.resolved_items.append(dict(item))
            item["_case_law_pdf_choices"] = [
                SimpleNamespace(cite=_APPX, url=_JOHNSON, pick=False,
                                opinion=None)]
            return _JOHNSON

        app.find_scan = settled
        self._click()
        self.assertEqual(ASKED, [])
        self.assertEqual(_FakeViewer.opened[0].data, b"%PDF-johnson")


_RM = "https://static.case.law/charlton/1/case-pdfs/0013-01.pdf"
_TUP = "https://static.case.law/charlton-rep/1/case-pdfs/0013-01.pdf"


class SharedReporterNameAskTests(unittest.TestCase):
    """"1 Charlton 13" is Wakefield v. Limbert in R.M. Charlton's reports
    and State v. Cuthbert in T.U.P. Charlton's.  Bare, it asks which — the
    first book's case opened, whichever was meant."""

    def setUp(self):
        RESOLVED.clear(); FETCHED.clear(); CL_ITEMS.clear()
        TEXT_OPENS.clear(); _FakeViewer.opened.clear(); _Thread.started.clear()
        ASKED.clear(); PICKED.clear(); TITLED.clear(); READINGS.clear()
        self.addCleanup(READINGS.clear)
        READINGS["1 Charlton 13"] = [
            SimpleNamespace(url=_RM, name="Wakefield v. Limbert",
                            cite="1 R.M. Charlt. 13", paren="Ga. 1811"),
            SimpleNamespace(url=_TUP, name="State v. Cuthbert",
                            cite="1 T.U.P. Charlt. 13", paren="Ga. 1805")]
        FETCHED[_RM] = (b"%PDF-rm", _RM)
        FETCHED[_TUP] = (b"%PDF-tup", _TUP)
        RESOLVED["1 Charlton 13"] = _RM
        self.app = _App()

    def _click(self, cite="1 Charlton 13"):
        return self.app.open_cited_case_pdf(
            _FakeHost(), ("cite", cite), "", lambda _s: None,
            fallback=lambda: None)

    def test_the_reader_picks_the_book(self):
        PICKED.append(lambda opinions: opinions[1])
        self.assertTrue(self._click())
        self.assertEqual(ASKED, [("1 Charlton 13", ["Wakefield v. Limbert",
                                                    "State v. Cuthbert"])])
        (viewer,) = _FakeViewer.opened
        self.assertEqual(viewer.data, b"%PDF-tup")
        # Named for the case picked, by its own book's citation.
        self.assertEqual(viewer.title, "State v. Cuthbert — 1 T.U.P. Charlt. 13")
        self.assertEqual(self.app.resolved_items, [])

    def test_cancelling_opens_nothing(self):
        self.assertTrue(self._click())
        self.assertEqual(_FakeViewer.opened, [])

    def test_one_reading_is_looked_up_as_before(self):
        # Settled — by the case's name, its year, or a book with nothing at
        # the page — there is nothing to ask.
        READINGS.clear()
        self._click()
        self.assertEqual(ASKED, [])
        self.assertEqual(_FakeViewer.opened[0].data, b"%PDF-rm")


class CitedScanBookmarkTests(unittest.TestCase):
    """A case's scan, opened from a citation, bookmarked while its pages are
    what is on screen — and reopened from the bookmark."""

    URL = "https://loc.test/usrep410113.pdf"

    def setUp(self):
        RESOLVED.clear(); FETCHED.clear(); CL_ITEMS.clear()
        TEXT_OPENS.clear(); _FakeViewer.opened.clear(); _Thread.started.clear()
        BOOKMARKED_SCANS.clear()
        RESOLVED["410 U.S. 113"] = self.URL
        FETCHED[self.URL] = (b"%PDF-1", self.URL)
        CL_ITEMS["410 U.S. 113"] = {"caseName": "Roe v. Wade",
                                    "cluster_id": 108713,
                                    "citation": ["410 U.S. 113"]}
        self.app = _App()
        self.app.open_cited_case_pdf(
            _FakeHost(), ("cite", "410 U.S. 113"), "Roe v. Wade",
            lambda _s: None)
        self.viewer = _FakeViewer.opened[0]
        self.owner = self.viewer.kw["bookmarks"]

    def test_the_window_can_bookmark_the_scan_it_shows(self):
        desc = self.owner.bookmark_descriptor()
        self.assertEqual(desc["key"], f"pdf:{self.URL}")
        self.assertEqual(desc["noun"], "case")
        payload = desc["payload"]
        self.assertEqual(payload["type"], "cited")
        self.assertEqual(payload["url"], self.URL)
        self.assertEqual(payload["cite"], "410 U.S. 113")
        self.assertEqual(payload["name"], "Roe v. Wade")
        self.assertEqual(payload["cl_item"]["cluster_id"], 108713)

    def test_the_case_is_in_history_by_what_would_bookmark_it(self):
        document = self.owner.bookmark_descriptor()
        self.app.history.record.assert_called_once_with(
            document["key"], "Roe v. Wade — 410 U.S. 113",
            document["payload"])

    def test_it_is_named_as_the_window_is_now(self):
        self.viewer.set_title("Roe v. Wade, 410 U.S. 113 (1973)")
        self.assertEqual(self.owner.bookmark_descriptor()["label"],
                         "Roe v. Wade, 410 U.S. 113 (1973)")

    def test_bookmarking_keeps_the_scan_and_unbookmarking_lets_it_go(self):
        self.owner.toggle_bookmark()
        self.assertTrue(self.app.bookmarks.has(f"pdf:{self.URL}"))
        self.assertEqual(BOOKMARKED_SCANS[self.URL], b"%PDF-1")
        self.owner.toggle_bookmark()
        self.assertFalse(self.app.bookmarks.has(f"pdf:{self.URL}"))
        self.assertNotIn(self.URL, BOOKMARKED_SCANS)

    def test_the_bookmark_reopens_the_saved_scan_in_the_same_window(self):
        self.owner.toggle_bookmark()
        payload = self.app.bookmarks.entry(f"pdf:{self.URL}")["payload"]
        FETCHED.clear()          # offline: only the saved copy is to hand
        _FakeViewer.opened.clear()
        SavedDocuments(self.app).opener(payload, "Roe v. Wade")()
        self.assertEqual(len(_FakeViewer.opened), 1)
        reopened = _FakeViewer.opened[0]
        self.assertEqual(reopened.data, b"%PDF-1")
        self.assertEqual(reopened.url, self.URL)
        self.assertIn("bookmarks", reopened.kw)
        self.assertEqual(self.app.bookmarks.touched, [f"pdf:{self.URL}"])

    def test_without_the_saved_copy_the_scan_is_fetched_again(self):
        payload = self.owner.bookmark_descriptor()["payload"]
        _FakeViewer.opened.clear()
        SavedDocuments(self.app).opener(payload, "Roe v. Wade")()
        self.assertEqual([v.data for v in _FakeViewer.opened], [b"%PDF-1"])

    def test_and_failing_that_the_citation_is_looked_up_again(self):
        payload = self.owner.bookmark_descriptor()["payload"]
        payload["url"] = "https://gone.test/scan.pdf"
        _FakeViewer.opened.clear()
        SavedDocuments(self.app).opener(payload, "Roe v. Wade")()
        self.assertEqual([v.url for v in _FakeViewer.opened], [self.URL])


class OrdersPageTests(unittest.TestCase):
    """A U.S. Reports page of orders names no one case.  Unless something
    picks one out, the page opens as the page — never as the case whose order
    happens to come first, which is how Acevedo's own grant opened Carnival
    Cruise Lines — and a page that is not all orders opens nothing."""

    def setUp(self):
        RESOLVED.clear(); FETCHED.clear(); CL_ITEMS.clear()
        TEXT_OPENS.clear(); _FakeViewer.opened.clear(); _Thread.started.clear()
        FETCHED[_ORDERS_PAGE_PDF] = (b"%PDF-orders", _ORDERS_PAGE_PDF)
        self.app = _OrdersApp()
        self.status: list = []
        self.fell_back: list = []

    def _click(self, snippet="", context_name=""):
        return self.app.open_cited_case_pdf(
            _FakeHost(), ("cite", "498 U.S. 807"), snippet,
            self.status.append, fallback=lambda: self.fell_back.append(1),
            context_name=context_name)

    def test_a_page_of_orders_opens_named_for_no_case(self):
        self.app = _OrdersApp(page=True)
        self._click()
        (viewer,) = _FakeViewer.opened
        self.assertEqual(viewer.data, b"%PDF-orders")
        self.assertEqual(viewer.title, "498 U.S. 807")
        # No text behind it (any would be one order's), none fetched, and
        # nothing to rename it later.
        self.assertIsNone(viewer.kw["on_build_text"])
        self.assertEqual(self.app.scholar_calls, [])
        self.assertEqual(self.fell_back, [])

    def test_nor_named_for_a_case_the_link_names_but_the_page_lacks(self):
        self.app = _OrdersApp(page=True)
        self._click(snippet="Doe v. Roe")
        self.assertEqual(_FakeViewer.opened[0].title, "498 U.S. 807")

    def test_a_page_not_all_orders_opens_nothing_and_says_why(self):
        self.assertTrue(self._click())
        self.assertEqual(self.fell_back, [])     # no text to guess with
        self.assertEqual(_FakeViewer.opened, [])
        # Said by the load: in its window, or to the reader directly when it
        # never showed (see LoadWatch.fail) — and only once.
        self.assertEqual(
            self.app.watches[-1].told,
            [("fail", "11 cases begin at 498 U.S. 807 — can't tell which, "
                      "so nothing opened")])
        self.assertEqual(self.app.toasts, [])

    def test_a_page_whose_cases_are_known_asks_which(self):
        # 71 U.S. 2: Brobst v. Brobst and Ex parte Milligan both begin there
        # — no page of orders, and nothing to say which: the reader picks,
        # where nothing used to open.
        brobst = SimpleNamespace(
            url="https://static.case.law/us/71/case-pdfs/0002-01.pdf",
            name="Brobst v. Brobst")
        milligan = SimpleNamespace(
            url="https://static.case.law/us/71/case-pdfs/0002-02.pdf",
            name="Ex parte Milligan")
        app = self.app

        def resolve(client, item):
            app.resolved_items.append(dict(item))
            item["_page_mates"] = 2
            item["_page_mate_opinions"] = [brobst, milligan]
            return None

        app.find_scan = resolve
        FETCHED[milligan.url] = (b"%PDF-milligan", milligan.url)
        ASKED.clear()
        PICKED.clear()
        PICKED.append(lambda opinions: opinions[1])
        try:
            self.assertTrue(self._click())
        finally:
            PICKED.clear()
        self.assertEqual(ASKED, [("498 U.S. 807",
                                  ["Brobst v. Brobst", "Ex parte Milligan"])])
        (viewer,) = _FakeViewer.opened
        self.assertEqual(viewer.data, b"%PDF-milligan")
        self.assertIn("Ex parte Milligan", viewer.title)
        self.assertNotIn("fail", [k for k, _m in app.watches[-1].told])

    def test_a_citation_typed_on_its_own_asks_for_the_order(self):
        # Spotlight passes ask_orders; a link in a case does not.
        self.app.open_cited_case_pdf(
            _FakeHost(), ("cite", "498 U.S. 807"), "", self.status.append,
            fallback=lambda: None, ask_orders=True)
        self.assertTrue(self.app.resolved_items[-1].get("_ask_orders"))
        self._click()
        self.assertNotIn("_ask_orders", self.app.resolved_items[-1])

    def test_the_case_read_in_is_offered_when_the_link_names_none(self):
        self._click(context_name="California v. Acevedo")
        self.assertEqual(self.app.resolved_items[-1]["_context_name"],
                         "California v. Acevedo")

    def test_but_not_over_a_name_the_link_carries(self):
        self._click(snippet="Carnival Cruise Lines, Inc. v. Shute",
                    context_name="California v. Acevedo")
        self.assertNotIn("_context_name", self.app.resolved_items[-1])


class CitedCaseFilenameTests(unittest.TestCase):
    """What a cited case's scan is saved and printed as."""

    def setUp(self):
        FILENAMES.clear(); PRINTED.clear()
        self.scan = CitedScan(
            _App(), b"%PDF", "https://loc.test/usrep410113.pdf",
            "410 U.S. 113", "Roe v. Wade")

    def of(self, url, **record):
        """The scan is another, and the case's text says this of it."""
        self.scan.url, self.scan.record = url, record

    def test_before_the_text_arrives_the_citation_names_the_file(self):
        item = self.scan.named_item()
        self.assertEqual(item["caseName"], "Roe v. Wade")
        self.assertEqual(item["citation"], ["410 U.S. 113"])

    def test_the_opinion_text_supplies_the_bluebook_pieces(self):
        # A citation and a link caption cannot give a court or a date; the
        # fetched opinion can.
        self.scan.record = {
            "name": "Roe v. Wade", "cites": ["410 U.S. 113", "93 S. Ct. 705"],
            "date_filed": "1973-01-22", "year": "1973", "court": "scotus",
        }
        item = self.scan.named_item()
        self.assertEqual(item["caseName"], "Roe v. Wade")
        self.assertEqual(item["dateFiled"], "1973-01-22")
        self.assertEqual(item["court_id"], "scotus")
        self.assertIn("93 S. Ct. 705", item["citation"])

    def test_a_year_alone_still_dates_the_file(self):
        self.scan.record = {"name": "Roe", "cites": [], "year": "1973"}
        self.assertEqual(
            self.scan.named_item()["dateFiled"],
            "1973-01-01")

    def test_a_us_reports_scan_is_filed_under_the_pages_it_prints(self):
        self.scan.record = {"name": "Roe",
                                "cites": ["93 S. Ct. 705", "410 U.S. 113"]}
        item = self.scan.named_item()
        self.assertEqual(item["_us_reports_cite"], "410 U.S. 113")

    def test_another_reporter_s_scan_is_not(self):
        self.of(
            "https://static.case.law/f2d/500/case-pdfs/0123-01.pdf",
            name="Smith", cites=["500 F.2d 123"])
        self.assertNotIn("_us_reports_cite",
                         self.scan.named_item())

    def test_it_is_filed_under_the_reporter_its_own_file_names(self):
        # A Supreme Court Reporter scan prints S. Ct. pages: naming it by the
        # U.S. Reports pages it does not print describes the wrong document.
        self.of(
            "https://static.case.law/s-ct/93/case-pdfs/0705-01.pdf",
            name="Roe", cites=["410 U.S. 113", "93 S. Ct. 705"])
        item = self.scan.named_item()
        self.assertEqual(item["_scan_cite"], "93 S. Ct. 705")
        self.assertNotIn("_us_reports_cite", item)

    def test_the_us_reports_pages_still_win_where_they_are_what_is_shown(self):
        self.of(
            "https://static.case.law/us/410/case-pdfs/0113-01.pdf",
            name="Roe", cites=["410 U.S. 113", "93 S. Ct. 705"])
        item = self.scan.named_item()
        self.assertEqual(item["_scan_cite"], "410 U.S. 113")

    def test_a_scan_whose_file_names_no_reporter_keeps_the_usual_order(self):
        self.of(
            "https://www.supremecourt.gov/x/22-1234.pdf",
            name="Roe", cites=["410 U.S. 113"])
        item = self.scan.named_item()
        self.assertNotIn("_scan_cite", item)
        self.assertNotIn("_us_reports_cite", item)

    def test_the_clicked_citation_is_kept_when_the_text_omits_it(self):
        self.scan.record = {"name": "Roe", "cites": ["93 S. Ct. 705"]}
        self.assertIn("410 U.S. 113",
                      self.scan.named_item()["citation"])

    def test_saving_names_the_file_from_that(self):
        self.scan.save()
        self.assertEqual(len(FILENAMES), 1)
        self.assertEqual(FILENAMES[0]["caseName"], "Roe v. Wade")

    def test_printing_names_it_the_same_way(self):
        self.scan.print_pages()
        self.assertEqual(
            PRINTED,
            [str(pathlib.Path(tempfile.gettempdir()) / "NAME.pdf")])

    def test_printing_uses_the_rendering_on_screen(self):
        pane = mock.Mock()
        self.scan.print_pages(pane)
        pane.shown_pages().export_cropped_pdf.assert_called_once()

    def test_a_redacted_scan_is_whitened_and_re_lettered_for_paper(self):
        self.scan.url = "https://static.case.law/f2d/500/case-pdfs/0123-01.pdf"
        pane = mock.Mock()
        self.scan.print_pages(pane)
        kwargs = pane.shown_pages().export_cropped_pdf.call_args.kwargs
        self.assertTrue(kwargs["whiten_redactions"])
        self.assertEqual(kwargs["header_cite"], "HEADER")

    def test_a_pane_that_will_not_export_still_prints_the_original(self):
        pane = mock.Mock()
        shown = pane.shown_pages()
        shown.export_cropped_pdf.side_effect = RuntimeError("no")
        shown.export_pdf.side_effect = RuntimeError("no")
        self.scan.print_pages(pane)
        self.assertEqual(
            PRINTED,
            [str(pathlib.Path(tempfile.gettempdir()) / "NAME.pdf")])

    def test_nothing_is_saved_before_there_is_a_scan(self):
        self.scan.data = None
        self.scan.save()
        self.assertEqual(FILENAMES, [])


class WarmedCaseRecordTests(unittest.TestCase):
    """Reading the caption and citations off the opinion fetched behind it."""

    def _describe(self, record, name="Roe"):
        with mock.patch.object(text_ahead.opinion_db, "extract_record",
                               lambda url, html: record):
            return page_record(("u", "<html>"), name)

    def test_the_record_reaches_the_caller(self):
        self.assertEqual(
            self._describe({"name": "Roe v. Wade",
                            "cites": ["410 U.S. 113"]})["name"],
            "Roe v. Wade")

    def test_the_link_s_own_caption_fills_in_a_missing_one(self):
        self.assertEqual(self._describe({"name": "", "cites": []},
                                        name="Roe v. Wade")["name"],
                         "Roe v. Wade")

    def test_a_page_with_no_record_reports_nothing(self):
        self.assertIsNone(self._describe(None))


class CourtListenerFallbackTests(unittest.TestCase):
    """Google Scholar has no copy: the scan's T button shows the best text
    there is instead — static.case.law's report where the Caselaw Access
    Project has the case, CourtListener's where it does not — and that text
    names the window."""

    CLUSTER = {
        "cluster_id": 99,
        "caseName": "Roe v. Wade, Illinois",   # the docket caption
        "citation": ["410 U.S. 113", "93 S. Ct. 705"],
        "dateFiled": "1973-01-22",
        "court_id": "scotus",
        "absolute_url": "/opinion/99/roe-v-wade/",
    }

    def setUp(self):
        RESOLVED.clear(); FETCHED.clear(); CL_ITEMS.clear()
        CL_LOOKUPS.clear(); CL_PARTS.clear(); CL_CAPTIONS.clear()
        CASE_LAW_TEXTS.clear(); CASE_LAW_SCANS.clear()
        CASE_LAW_LOOKUPS.clear()
        TITLED.clear(); TEXT_OPENS.clear()
        _FakeViewer.opened.clear(); _FakeReader.built.clear()
        _Thread.started.clear()
        RESOLVED["410 U.S. 113"] = "https://loc.test/usrep410113.pdf"
        FETCHED["https://loc.test/usrep410113.pdf"] = (
            b"%PDF-1", "https://loc.test/usrep410113.pdf")
        CL_ITEMS["410 U.S. 113"] = dict(self.CLUSTER)
        CL_PARTS[99] = (["part"], ["ROE v. WADE"], "The CourtListener text", {})
        CL_CAPTIONS[("ROE v. WADE",)] = "Roe v. Wade"
        self.app = _App(scholar=False)
        self.status = []

    def _click(self, snippet="Roe v. Wade"):
        self.app.open_cited_case_pdf(
            _FakeHost(), ("cite", "410 U.S. 113"), snippet,
            self.status.append)
        return _FakeViewer.opened[0]

    def _press_t(self, viewer):
        """What the viewer's T button does: build the text beside the pages."""
        return viewer.kw["on_build_text"]("body")

    # --- the text behind the button ---------------------------------
    def test_scholar_is_still_asked_first(self):
        self._click()
        self.assertEqual(self.app.scholar_calls, ["410 U.S. 113"])

    def test_the_t_button_shows_the_courtlistener_text(self):
        reader = self._press_t(self._click())
        self.assertIsNotNone(reader)
        self.assertEqual(reader.kw["cl_text"], "The CourtListener text")
        self.assertEqual(reader.kw["cl_parts"], ["part"])
        self.assertEqual(reader.kw["cl_blocks"], ["ROE v. WADE"])

    def test_it_opens_as_a_courtlistener_window_would(self):
        # No Scholar page, so no html: the reader is CourtListener-primary,
        # and says where the text came from.
        reader = self._press_t(self._click())
        self.assertEqual((reader.url, reader.html), ("", ""))
        self.assertEqual(reader.kw["primary_source_kind"], "courtlistener")
        self.assertEqual(reader.kw["primary_source_label"], "CourtListener")
        self.assertEqual(
            reader.kw["primary_source_url"],
            "https://www.courtlistener.com/opinion/99/roe-v-wade/")

    def test_it_is_built_inside_the_viewer_beside_the_pages(self):
        viewer = self._click()
        reader = self._press_t(viewer)
        self.assertIs(reader.host, "body")
        self.assertTrue(reader.kw["chromeless"])
        self.assertFalse(reader.kw["prefetch_pdf"])
        # The scan goes across too, so T and P keep the reader's place.
        self.assertEqual(reader.kw["initial_pdf"],
                         (b"%PDF-1", "https://loc.test/usrep410113.pdf"))

    def test_the_cluster_already_in_hand_is_not_looked_up_again(self):
        self._click()
        # Once, by the PDF resolver — the fallback reuses what it found.
        self.assertEqual(CL_LOOKUPS, [("410 U.S. 113", "Roe v. Wade")])

    def test_a_case_courtlistener_does_not_have_either_stays_on_the_scan(self):
        CL_ITEMS.clear()
        viewer = self._click()
        self.assertIsNone(self._press_t(viewer))

    def test_nor_does_a_cluster_with_no_text_in_it(self):
        CL_PARTS.clear()
        self.assertIsNone(self._press_t(self._click()))

    def test_without_a_token_there_is_no_courtlistener_to_ask(self):
        self.app = _App(token="", scholar=False)
        self.assertIsNone(self._press_t(self._click()))

    def test_scholar_s_own_copy_still_wins_where_there_is_one(self):
        self.app = _App(scholar=True)
        reader = self._press_t(self._click())
        self.assertEqual(reader.url, "https://scholar.test/410 U.S. 113")
        self.assertNotIn("cl_text", reader.kw)

    # --- a slip opinion nobody else has yet -------------------------
    @staticmethod
    def _own_text(calls):
        """slip_text_source, as for a Supreme Court slip opinion."""
        def own(data, url, item=None):
            calls.append((data, url))
            return CasePdfTextSource(
                "slip", "Text", "supremecourt.gov", url,
                "The slip opinion's own text", dict(item or {}), [], [],
                None)
        return own

    def test_the_pdfs_own_text_is_the_last_resort(self):
        CL_ITEMS.clear()
        calls = []
        with mock.patch.object(cited_scan, "slip_text_source",
                               self._own_text(calls)):
            reader = self._press_t(self._click())

        self.assertEqual(calls, [(b"%PDF-1",
                                  "https://loc.test/usrep410113.pdf")])
        self.assertEqual(reader.kw["cl_text"], "The slip opinion's own text")
        self.assertEqual(reader.kw["primary_source_kind"], "slip")
        self.assertEqual(reader.kw["primary_source_label"], "supremecourt.gov")

    def test_the_pdfs_own_text_waits_for_courtlistener(self):
        calls = []
        with mock.patch.object(cited_scan, "slip_text_source",
                               self._own_text(calls)):
            reader = self._press_t(self._click())

        self.assertEqual(calls, [])
        self.assertEqual(reader.kw["primary_source_kind"], "courtlistener")

    # --- static.case.law comes before CourtListener -----------------
    def test_the_report_on_static_case_law_is_preferred_to_courtlistener(self):
        CASE_LAW_TEXTS["410 U.S. 113"] = _case_law_source()
        reader = self._press_t(self._click())
        self.assertEqual(reader.kw["cl_text"], "The static.case.law text")
        self.assertEqual(reader.kw["cl_parts"], ["cap part"])
        self.assertEqual(reader.kw["primary_source_kind"], "case_law")
        self.assertEqual(reader.kw["primary_source_label"], "static.case.law")
        self.assertEqual(
            reader.kw["primary_source_url"],
            "https://static.case.law/us/410/cases/0113-01.json")

    def test_courtlistener_still_answers_for_a_case_cap_lacks(self):
        reader = self._press_t(self._click())
        self.assertEqual(reader.kw["primary_source_kind"], "courtlistener")

    def test_scholar_is_asked_before_static_case_law(self):
        CASE_LAW_TEXTS["410 U.S. 113"] = _case_law_source()
        self.app = _App(scholar=True)
        reader = self._press_t(self._click())
        self.assertEqual(reader.url, "https://scholar.test/410 U.S. 113")
        self.assertEqual(CASE_LAW_LOOKUPS, [])

    def test_the_scan_on_screen_is_what_the_lookup_is_keyed_on(self):
        # Not the first citation CourtListener lists: CAP scanned each
        # parallel reporter separately, and only one of them paginates the
        # pages the reader is looking at.  The date travels with them, so a
        # decision CAP's scans stop short of is not asked for at all.
        self._click()
        self.assertEqual(
            CASE_LAW_LOOKUPS,
            [("https://loc.test/usrep410113.pdf",
              ("410 U.S. 113", "93 S. Ct. 705"),
              "Roe v. Wade", "1973-01-22")])

    def test_the_scans_own_text_wins_over_any_parallel_reporters(self):
        CASE_LAW_SCANS["https://loc.test/usrep410113.pdf"] = _case_law_source(
            text="The U.S. Reports text")
        CASE_LAW_TEXTS["93 S. Ct. 705"] = _case_law_source(
            text="The S. Ct. text")
        reader = self._press_t(self._click())
        self.assertEqual(reader.kw["cl_text"], "The U.S. Reports text")

    def test_a_case_neither_source_has_still_stays_on_the_scan(self):
        CL_ITEMS.clear()
        self.assertIsNone(self._press_t(self._click()))

    def test_static_case_law_names_the_window_without_a_token(self):
        CASE_LAW_TEXTS["410 U.S. 113"] = _case_law_source(
            item={"caseName": "Roe v. Wade", "citation": ["410 U.S. 113"]})
        self.app = _App(token="", scholar=False)
        reader = self._press_t(self._click())
        self.assertIsNotNone(reader)
        self.assertEqual(reader.kw["primary_source_kind"], "case_law")

    # --- and what it names the window -------------------------------
    def test_the_window_is_named_from_courtlistener(self):
        viewer = self._click()
        self.assertEqual(viewer.title, "Roe v. Wade, 410 U.S. 113")

    def test_the_opinion_s_own_caption_beats_the_docket_caption(self):
        self._click()
        self.assertEqual(TITLED[-1]["caseName"], "Roe v. Wade")

    def test_the_court_and_the_date_come_with_it(self):
        self._click()
        self.assertEqual(TITLED[-1]["dateFiled"], "1973-01-22")
        self.assertEqual(TITLED[-1]["court_id"], "scotus")

    def test_a_case_with_no_text_anywhere_keeps_the_clicked_citation(self):
        CL_ITEMS.clear()
        viewer = self._click()
        self.assertEqual(viewer.title, "Roe v. Wade — 410 U.S. 113")


class CourtListenerTextRecordTests(unittest.TestCase):
    """The Bluebook pieces read off a CourtListener cluster — the same shape
    the Google Scholar page yields, so a window is named from either."""

    def setUp(self):
        CL_CAPTIONS.clear()

    def _record(self, item, blocks=()):
        return CL_TEXT_RECORD(
            CasePdfTextSource(
                "courtlistener", "Text", "CourtListener", "", "text",
                item, [], list(blocks)))

    def test_the_caption_the_reports_print_names_the_case(self):
        CL_CAPTIONS[("ROE v. WADE",)] = "Roe v. Wade"
        record = self._record({"caseName": "Roe v. Wade, Illinois"},
                              ["ROE v. WADE"])
        self.assertEqual(record["name"], "Roe v. Wade")

    def test_an_unreadable_caption_leaves_the_cluster_s_own_name(self):
        record = self._record({"caseName": "Roe v. <em>Wade</em>"})
        self.assertEqual(record["name"], "Roe v. Wade")

    def test_the_parallel_citations_come_across(self):
        record = self._record(
            {"citation": ["410 U.S. 113", "93 S. Ct. 705"]})
        self.assertEqual(record["cites"], ["410 U.S. 113", "93 S. Ct. 705"])

    def test_the_date_dates_the_case_and_yields_its_year(self):
        record = self._record({"dateFiled": "1973-01-22"})
        self.assertEqual(record["date_filed"], "1973-01-22")
        self.assertEqual(record["year"], "1973")

    def test_the_court_id_is_what_a_bluebook_parenthetical_wants(self):
        record = self._record({"court_id": "ca2", "court": "Second Circuit"})
        self.assertEqual(record["court"], "ca2")

    def test_a_cluster_without_one_falls_back_to_the_court_s_name(self):
        record = self._record({"court": "Second Circuit"})
        self.assertEqual(record["court"], "Second Circuit")

    def test_a_bare_cluster_reports_empty_pieces_rather_than_failing(self):
        self.assertEqual(
            self._record({}),
            {"name": "", "cites": [], "date_filed": "", "year": "",
             "court": ""})


class CitedCaseItemTests(unittest.TestCase):
    """What the resolver is handed for a cited case."""

    def setUp(self):
        CL_ITEMS.clear()

    def test_the_clicked_citation_is_always_among_them(self):
        item = cited_case_item("client", "410 U.S. 113", "Roe")
        self.assertIn("410 U.S. 113", item["citation"])

    def test_the_case_name_comes_along_for_the_reporter_scans(self):
        item = cited_case_item("client", "410 U.S. 113", "Roe")
        self.assertEqual(item["caseName"], "Roe")

    def test_courtlistener_s_record_brings_the_court_date_and_docket(self):
        # What the official-report and slip-opinion paths key on.
        CL_ITEMS["410 U.S. 113"] = {
            "citation": ["410 U.S. 113", "93 S. Ct. 705"],
            "court_id": "scotus", "dateFiled": "1973-01-22",
            "docketNumber": "70-18", "caseName": "Roe v. Wade",
        }
        item = cited_case_item("client", "410 U.S. 113", "Roe")
        self.assertEqual(item["court_id"], "scotus")
        self.assertEqual(item["docketNumber"], "70-18")
        self.assertIn("93 S. Ct. 705", item["citation"])

    def test_an_old_nominative_cite_also_offers_its_modern_form(self):
        # "1 Cranch 137" is filed as "5 U.S. 137" in the official reports.
        item = cited_case_item("client", "1 Cranch 137",
                                             "Marbury")
        self.assertEqual(item["citation"], ["1 Cranch 137", "5 U.S. 137"])

    def test_and_so_does_a_massachusetts_nominative_cite(self):
        # 19 Pick. is 36 Mass.: the scans are filed under the Mass. volume.
        item = cited_case_item(None, "19 Pick. 234", "Smith")
        self.assertEqual(item["citation"], ["19 Pick. 234", "36 Mass. 234"])

    def test_without_courtlistener_the_citation_alone_will_do(self):
        item = cited_case_item(None, "410 U.S. 113", "Roe")
        self.assertEqual(item["citation"], ["410 U.S. 113"])

    def test_a_courtlistener_name_is_not_overwritten(self):
        CL_ITEMS["410 U.S. 113"] = {"caseName": "Roe v. Wade",
                                    "citation": ["410 U.S. 113"]}
        item = cited_case_item("client", "410 U.S. 113", "Roe")
        self.assertEqual(item["caseName"], "Roe v. Wade")


# ---------------------------------------------------------------------------
# 4. What names the case: its own caption, not the docket one
# ---------------------------------------------------------------------------

class WarmedCaseNameTests(unittest.TestCase):
    """What the background fetch of the opinion tells the scan's window the
    case is called."""

    HTML = "<opinion of Manuel>"

    def setUp(self):
        CAPTIONS.clear()
        CAPTIONS[self.HTML] = "Manuel v. City of Joliet"

    def _describe(self, stored_name="Manuel v. City of Joliet, Illinois",
                  fallback="Manuel v. City of Joliet, Ill.", html=None,
                  court="scotus"):
        html = self.HTML if html is None else html
        record = {"name": stored_name, "cites": ["137 S. Ct. 911"],
                  "year": "2017", "court": court}
        with mock.patch.object(text_ahead.opinion_db, "extract_record",
                               lambda url, h: dict(record)):
            return page_record(
                ("https://scholar.google.com/scholar_case?case=1", html),
                fallback)

    def test_the_caption_the_reports_print_names_the_case(self):
        # The stored record keeps the docket caption whole; the window is
        # named the way every other window in the app names a case.
        self.assertEqual(self._describe()["name"], "Manuel v. City of Joliet")

    def test_the_stored_record_itself_is_not_rewritten(self):
        # A copy goes to the window; the database keeps what it keeps.
        record = self._describe()
        self.assertEqual(record["cites"], ["137 S. Ct. 911"])
        self.assertEqual(record["court"], "scotus")

    def test_an_unreadable_caption_leaves_the_stored_name(self):
        self.assertEqual(self._describe(html="<no caption here>")["name"],
                         "Manuel v. City of Joliet, Illinois")

    def test_and_with_neither_the_clicked_name_stands_in(self):
        record = self._describe(stored_name="", html="<no caption here>")
        self.assertEqual(record["name"], "Manuel v. City of Joliet, Ill.")

    def test_the_header_names_a_court_the_citation_does_not(self):
        # United States v. Republic Steel Corp., 155 F. Supp. 442 (N.D. Ill.
        # 1957): an F. Supp. cite names no court, so the stored record had
        # none, and the window's parenthetical went without one.
        HEADER_COURTS[self.HTML] = "ilnd"
        try:
            self.assertEqual(self._describe(court="")["court"], "ilnd")
            # A court the record already has is kept.
            self.assertEqual(self._describe()["court"], "scotus")
        finally:
            HEADER_COURTS.clear()

    def test_a_court_that_will_not_read_leaves_the_caption(self):
        def unreadable():
            raise ValueError("no header")
        HEADER_COURTS[self.HTML] = unreadable
        try:
            record = self._describe(court="")
        finally:
            HEADER_COURTS.clear()
        self.assertEqual(record["name"], "Manuel v. City of Joliet")
        self.assertEqual(record["court"], "")


# ---------------------------------------------------------------------------
# 5. A pin cite, and the page of the scan that prints it
# ---------------------------------------------------------------------------


def _page_with(text: str) -> list:
    """One page of a scan's text layer, as a run of positioned glyphs."""
    return [(ch, (i * 6.0, 700.0, i * 6.0 + 5.0, 710.0))
            for i, ch in enumerate(text)]


class PinPageTests(unittest.TestCase):
    """Counting a pin cite out to a page of the file it is printed in."""

    def test_the_offset_from_the_case_s_first_page(self):
        self.assertEqual(
            scan_page_for_pin("410 U.S. 113", "153", "410 U.S. 113"), 40)

    def test_the_first_page_is_the_first_page(self):
        self.assertEqual(
            scan_page_for_pin("410 U.S. 113", "113", "410 U.S. 113"), 0)

    def test_a_pin_before_the_case_starts_is_not_in_this_file(self):
        self.assertIsNone(
            scan_page_for_pin("410 U.S. 113", "94", "410 U.S. 113"))

    def test_a_footnote_pin_still_names_its_page(self):
        self.assertEqual(
            scan_page_for_pin("410 U.S. 113", "153n4", "410 U.S. 113"), 40)

    def test_a_range_opens_at_the_first_of_it(self):
        self.assertEqual(
            scan_page_for_pin("410 U.S. 113", "153-55", "410 U.S. 113"), 40)

    def test_a_pin_naming_only_a_footnote_names_no_page(self):
        self.assertIsNone(
            scan_page_for_pin("410 U.S. 113", "n4", "410 U.S. 113"))

    def test_a_pin_in_another_reporter_is_refused(self):
        # "93 S. Ct. at 710" says nothing about where 410 U.S. breaks.
        self.assertIsNone(
            scan_page_for_pin("410 U.S. 113", "710", "93 S. Ct. 705"))

    def test_the_same_reporter_in_another_volume_is_still_refused(self):
        self.assertIsNone(
            scan_page_for_pin("410 U.S. 113", "710", "93 S.Ct. 705"))

    def test_a_link_that_names_no_reporter_is_taken_at_its_word(self):
        self.assertEqual(scan_page_for_pin("410 U.S. 113", "153"), 40)

    def test_a_scan_that_names_no_reporter_answers_nothing(self):
        self.assertIsNone(scan_page_for_pin("", "153", "410 U.S. 113"))

    def test_a_pin_past_the_end_of_the_file_is_refused(self):
        self.assertIsNone(scan_page_for_pin(
            "410 U.S. 113", "900", "410 U.S. 113",
            pdf_pages=[_page_with("113"), _page_with("114")]))

    def test_the_printed_numbers_confirm_the_arithmetic(self):
        pages = [_page_with("113  ROE v. WADE"),
                 _page_with("114  OCTOBER TERM, 1972")]
        self.assertEqual(
            scan_page_for_pin("410 U.S. 113", "114", "410 U.S. 113", pages), 1)

    def test_and_correct_it_where_a_cover_leaf_shifts_the_pages(self):
        pages = [_page_with("Supreme Court of the United States"),
                 _page_with("113  ROE v. WADE"),
                 _page_with("114  OCTOBER TERM, 1972")]
        self.assertEqual(
            scan_page_for_pin("410 U.S. 113", "114", "410 U.S. 113", pages), 2)

    def test_pages_that_print_nothing_leave_the_arithmetic_alone(self):
        pages = [_page_with(""), _page_with(""), _page_with("")]
        self.assertEqual(
            scan_page_for_pin("410 U.S. 113", "115", "410 U.S. 113", pages), 2)

    def test_a_number_read_twice_is_not_trusted_over_the_count(self):
        # Two pages both claiming 114: the arithmetic is the better answer.
        pages = [_page_with("113"), _page_with("114"), _page_with("114")]
        self.assertEqual(
            scan_page_for_pin("410 U.S. 113", "114", "410 U.S. 113", pages), 1)


class PrintedFolioTests(unittest.TestCase):
    def test_a_number_at_the_left_of_the_running_head(self):
        self.assertEqual(
            printed_page_numbers([_page_with("152  OCTOBER TERM, 1972")]),
            {0: 152})

    def test_and_one_at_the_right(self):
        self.assertEqual(
            printed_page_numbers([_page_with("ROE v. WADE  153")]), {0: 153})

    def test_figures_parted_by_the_line_reader_are_one_number(self):
        # A "1" leaves more room after its ink than the type's own advance,
        # so a page number comes off the scan as "1 13".
        self.assertEqual(
            printed_page_numbers([_page_with("ROE v. WADE  1 13")]), {0: 113})
        self.assertEqual(
            printed_page_numbers([_page_with("1 14  OCTOBER TERM, 1972")]),
            {0: 114})

    def test_a_page_printing_no_number_is_absent(self):
        self.assertEqual(printed_page_numbers([_page_with("Syllabus")]), {})

    def test_an_empty_page_is_absent_too(self):
        self.assertEqual(printed_page_numbers([[]]), {})


class PinNumberTests(unittest.TestCase):
    def test_a_plain_page(self):
        self.assertEqual(pin_page_number("153"), 153)

    def test_a_page_and_a_note(self):
        self.assertEqual(pin_page_number("153n4"), 153)

    def test_a_note_alone(self):
        self.assertIsNone(pin_page_number("n4"))

    def test_nothing_at_all(self):
        self.assertIsNone(pin_page_number(""))


if __name__ == "__main__":
    unittest.main()
