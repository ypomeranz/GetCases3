"""Opening a case: every source of it asked at once, and the first good answer
opened."""

from __future__ import annotations

import re
import threading
import time
import tkinter as tk
from typing import Optional

import case_law_files
import case_records
import source_texts
from case_law_files import case_law_json_for_pdf_url, settled_choice
from case_matching import cite_state
from cite_forms import (
    CITE_PARSE_RE,
    FED_APPX_RE,
    SCOTUS_REPORTERS,
    citation_search_variants,
    normalized_us_cite,
    scholar_lacks,
)
from court_hints import SCOTUS_COURT_ID
from load_watch import reporting_to
from parallel_cites import parallel_cite
from scholar_cases import (
    new_scholar_request,
    scholar_named_hit,
    take_page_mates,
)
from source_texts import (
    CasePdfTextSource,
    decided_before_1900,
    download_scan_ahead,
)
from typed_citations import case_name_and_year

#: How long Google Scholar's text is waited for before a lesser text —
#: static.case.law's report, CourtListener's transcription — opens in its
#: place, when no scan has come either (see CaseOpenRace).
SCHOLAR_GRACE_S = 10.0
#: …and for a case decided before 1900 that Scholar has failed before: one
#: try, and this long.
SCHOLAR_QUICK_GRACE_S = 3.0
#: How long before Scholar's head start runs out the lesser texts are sent
#: for.  Not at once: they are wanted only when Scholar fails or is slow, and
#: reading them is work enough to slow the scan and the window opening.
LESSER_TEXT_LEAD_S = 4.0


class CaseOpenRace:
    """Every source of one case asked at once, and the first good answer
    opened — how a case opens from Spotlight (a typed citation, a result
    clicked) and from the main window's results.

    Four lanes set out together the moment the case is asked for:

      * ``scan``    — the printed report: the case's lookup (see case_lookup),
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
    GRACE_S = SCHOLAR_GRACE_S
    QUICK_GRACE_S = SCHOLAR_QUICK_GRACE_S
    LESSER_LEAD_S = LESSER_TEXT_LEAD_S

    def __init__(self, app, parent, *, cite: str, name: str = "",
                 pin: str = "", year: str = "", client=None, fetcher=None,
                 watch=None, status=None, scholar_url: str = "",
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
        self._cl_text_spared = False
        self._caselaw_started = False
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
                self._start_caselaw()
                self.start_cl_text()

    def start_cl_text(self) -> None:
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
        self._start_caselaw()
        self.start_cl_text()

    def _start_caselaw(self) -> None:
        with self._lock:
            if self._caselaw_started:
                return
            self._caselaw_started = True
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
            self.app.post_root(self._decide)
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
                item = case_records.cited_case_item(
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
        url = self.app.find_scan(self.client, item)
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
        before gathering more from CourtListener (see scan_finder)."""
        us = self._us_cite() or next(
            (u for u in map(normalized_us_cite,
                            map(str, item.get("citation") or ())) if u), "")
        if us:
            item.setdefault("_us_reports_cite", us)

    def _scholar_cites(self) -> list:
        """The forms of the citation Scholar is asked by — none for a volume
        or a docket number, and none for a lower federal court's decision
        older than Scholar's copies of them (see scholar_lacks; as
        text_ahead)."""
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
            other = "" if self.quick else parallel_cite(self.cite)
            for lookup in [*lookups, *filter(None, [other])]:
                # By the case's other citation only once Scholar has said
                # that it has none by this one.
                if lookup == other and not absent:
                    break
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
                except Exception as exc:
                    print(f"[race] the page Google Scholar would not serve: "
                          f"{exc}")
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
        if self._caselaw_started:
            # static.case.law's opens before it, and costs none of the
            # requests CourtListener allows an account.
            if self.wait("caselaw") is not None:
                self._cl_text_spared = True
                return False, None
        return self._read_cl()

    def courtlistener_text(self) -> "Optional[CasePdfTextSource]":
        """CourtListener's text for one who has no use for static.case.law's
        (worker thread): asked for now if the lane left it at that."""
        source = self.wait("cl")
        if source is None and self._cl_text_spared:
            _found, source = self._read_cl()
        return source

    def _read_cl(self) -> tuple:
        item = case_records.with_courtlisteners(self.client, self.cl_item())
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
        if json_url and self._caselaw_started:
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
        data, url, meta, item, name = self._value["scan"]
        self._log("opens on the scan")
        self.app.show_cited_case(
            self.parent, data, url, self.cite, name, pin=self.pin, item=item,
            status=self.status, watch=self.watch, page_meta=meta, race=self)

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
                win = self.app.open_text_reader(
                    self.parent, url, html,
                    item=item if item and (item.get("cluster_id")
                                           or item.get("id")) else None,
                    scan_pending=scan_pending)
            else:
                win = self.app.open_text_reader(
                    self.parent, item=dict(value.item),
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
                    win.attach_scholar(
                        url, html, "Google Scholar's text has arrived")
                elif self.scholar_retry_url:
                    win.retry_scholar(self.cite, self.scholar_retry_url)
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
            self.app.ask_which_scholar_case(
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
