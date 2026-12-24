"""Opening a case from its citation: the lookup for its scan, and what comes
of it.

:class:`CaseLookup` is one such lookup.  Whoever asks for a case by its
citation is after the opinion as it was printed, so the scan is what it looks
for (see scan_finder), in a window of its own (see cited_scan).  Where there
is none the caller's *fallback* opens the text.  Spotlight, the search results
and a link in a document ask for more: the scan and every text at once, the
first to come opened (see case_race), which makes this lookup the race's scan
lane.

:func:`open_from_court` and :func:`reopen_scan` open a scan whose address is
known already: an opinion on the Supreme Court's site, a bookmarked case.
"""

from __future__ import annotations

import re
import threading
import tkinter as tk
from dataclasses import dataclass, replace
from typing import Callable, Optional

import case_law_files
import case_records
import pdf_fetch
import pdf_pane
from case_law_files import (
    PAGE_INSIDE_CASE_BEFORE,
    case_law_case_containing_page,
)
from case_matching import is_the_named_case
from case_race import CaseOpenRace
from cite_forms import CITE_PARSE_RE, official_series_cites
from court_hints import SCOTUS_COURT_ID
from load_watch import reporting_to
from pdf_fetch import shared_pdf_bytes
from pdf_pages import (
    pdf_link_page_index,
    pdf_page_total,
    strip_preliminary_print_cover,
)
from pdf_window import choose_case_law_page_opinion, client_for_window
from reading_cache import bookmark_pdf_read
from scholar_cases import choices_to_ask, readings_to_ask

from window_front import bring_to_front

@dataclass(frozen=True)
class CaseWanted:
    """The case asked for, and how it is to be opened."""

    cite: str
    #: The page cited within it.
    pin: str = ""
    #: The case's name, which picks it out where several begin on the page.
    name: str = ""
    year: str = ""
    #: The case the citation was read in.  One order on a page of orders may
    #: be that case's own: "We granted certiorari, 498 U. S. 807".
    context_name: str = ""
    context_year: str = ""
    #: Whether a page of orders is to be asked about, not shown: a citation
    #: typed on its own was read in no case.
    ask_orders: bool = False
    #: Whether its text is looked for at the same time, and if so whether the
    #: scan is waited for all the same.
    race: bool = False
    prefer_scan: bool = False
    #: Google Scholar's page for it and CourtListener's record of it, where
    #: they are known; and whether to ask Scholar at all.
    scholar_url: str = ""
    known_item: Optional[dict] = None
    scholar: bool = True


class CaseLookup:
    """One case being looked for."""

    def __init__(self, app, parent, wanted: CaseWanted,
                 status: Callable[[str], None],
                 fallback: Optional[Callable[[], None]] = None,
                 race_fallback: Optional[Callable[[], None]] = None) -> None:
        """*fallback* runs where there is no scan; *race_fallback* runs in its
        place where a race finds no text either."""
        self._app = app
        self._parent = parent
        self._wanted = wanted
        self._status = status
        self._fallback = fallback
        self._race_fallback = race_fallback
        self._client = None
        self._watch = None
        self._race: Optional[CaseOpenRace] = None

    def start(self) -> None:
        """Look, on a thread of its own; for the Tk thread."""
        if self._may_be_a_page_inside_a_case():
            self._say(f"Opening {self._label}…")
            threading.Thread(target=self._find_the_case_around,
                             daemon=True).start()
        else:
            self._look()

    @property
    def _label(self) -> str:
        return self._wanted.name or self._wanted.cite

    def _say(self, text: str) -> None:
        try:
            self._status(text)
        except tk.TclError:
            pass

    def _post(self, fn: Callable, *args) -> None:
        self._app._post_root(fn, *args)

    # -- a page inside a case ----------------------------------------------------------

    def _may_be_a_page_inside_a_case(self) -> bool:
        """An old opinion may cite a case by a page inside it: Corfield v.
        Coryell's "8 Johns. 435" is Putnam v. Wyley, 8 Johns. 432.  So may
        anyone citing an old reporter by its own name: "9 Wheaton 204" is
        Gibbons v. Ogden, 22 U.S. 1, at 204."""
        read_in = str(self._wanted.context_year or "").strip()[:4]
        return ((read_in.isdigit() and int(read_in) < PAGE_INSIDE_CASE_BEFORE)
                or bool(official_series_cites(self._wanted.cite)))

    def _find_the_case_around(self) -> None:
        """Where no case begins at the page, look for the one that runs over
        it, by the volume's own list."""
        wanted = self._wanted
        try:
            around = case_law_case_containing_page(wanted.cite, wanted.name)
        except Exception as exc:
            print(f"[cite-pdf] reading {wanted.cite!r}'s volume failed: "
                  f"{exc}")
            around = None
        if around:
            cite, name = around
            page = CITE_PARSE_RE.match(wanted.cite).group(3)
            self._wanted = replace(wanted, cite=cite, name=wanted.name or name,
                                   pin=wanted.pin or page)
        self._post(self._look)

    # -- looking ---------------------------------------------------------------------------

    def _look(self) -> None:
        wanted = self._wanted
        self._client = client_for_window(self._app)
        # A case slow to come has a window saying what is being tried, where
        # the case will open.
        self._watch = self._app.watch_load(
            self._parent, (f"{wanted.name}, {wanted.cite}" if wanted.name
                           and wanted.cite not in wanted.name
                           else self._label), cite=wanted.cite)
        if wanted.race:
            self._race = CaseOpenRace(
                self._app, self._parent, cite=wanted.cite, name=wanted.name,
                pin=wanted.pin, year=wanted.year, client=self._client,
                fetcher=(self._app.scholar_fetcher() if wanted.scholar
                         else None),
                watch=self._watch, status=self._say,
                scholar_url=wanted.scholar_url, item=wanted.known_item,
                on_nothing=self._race_fallback or self._fallback,
                prefer_scan=wanted.prefer_scan)
        self._say(f"Opening {self._label}…" if wanted.race
                  else f"Looking for a PDF of {self._label}…")
        self._start_thread(self._find, f"Could not open {self._label}")
        if self._race is not None:
            self._race.start()

    def _start_thread(self, work: Callable, failure: str) -> None:
        """Run *work* where the load can be told how it goes, and never leave
        a window waiting for it."""
        def failed(problem: str) -> None:
            if self._race is not None:
                self._race.scan_missing(problem)
                return
            self._say(f"{failure}: {problem}")
            self._watch.fail(f"Something went wrong: {problem}")

        def run() -> None:
            with reporting_to(self._watch):
                try:
                    work()
                except Exception as exc:
                    print(f"[cite-pdf] {failure}: {exc}")
                    self._post(failed, str(exc) or type(exc).__name__)

        threading.Thread(target=run, daemon=True).start()

    def _find(self) -> None:
        cite = self._wanted.cite
        books = self._books_meant()
        if self._watch.cancelled:
            return
        if books:
            self._post(self._ask, books, {"citation": [cite]})
            return
        item, url = self._scan()
        if self._watch.cancelled:
            return
        if not url and item.get("_page_mates"):
            opinions = list(item.get("_page_mate_opinions") or [])
            if len(opinions) > 1:
                self._post(self._ask, opinions, item)
            else:
                self._post(self._refuse, f"{item['_page_mates']} cases begin "
                           f"at {cite} — can't tell which, so nothing opened")
            return
        # Several cases begin on the page, and nothing said which is meant:
        # the citation came alone, or with a name none of them has.
        choices = choices_to_ask(item.get("_case_law_pdf_choices"), url)
        if choices:
            self._post(self._ask, [choice.opinion for choice in choices],
                       item)
            return
        self._open(url, item)

    def _books_meant(self) -> list:
        """The cases meant by a name that two books share, "1 Charlton 13" or
        "1 Dud. 7", if both have a case there and nothing says which."""
        wanted = self._wanted
        try:
            return readings_to_ask(
                wanted.cite, wanted.name, wanted.year,
                str(wanted.context_year or "").strip()[:4])
        except Exception as exc:
            print(f"[cite-pdf] reading {wanted.cite!r}'s books failed: {exc}")
            return []

    def _scan(self) -> tuple:
        """The case's record and the address of its scan, "" if none."""
        wanted, race, item = self._wanted, self._race, {}
        try:
            if race is not None:
                # What the citation alone finds, before CourtListener answers;
                # its answer is shared with the lanes that want the text.
                found = race.official_scan() or race.case_law_scan()
                if found is not None:
                    return found
                item = race.cl_item()
                race.use_us_cite(item)
            else:
                item = case_records.cited_case_item(
                    self._client, wanted.cite, wanted.name,
                    year=str(wanted.year or "").strip()[:4])
            if wanted.context_name and not wanted.name:
                item["_context_name"] = wanted.context_name
            if wanted.ask_orders:
                item["_ask_orders"] = True
            return item, self._app.find_scan(self._client, item) or ""
        except Exception as exc:
            print(f"[cite-pdf] resolving {wanted.cite!r} failed: {exc}")
            return item, ""

    # -- opening what was found ----------------------------------------------------------------

    def _open(self, url: str, item: dict, picked: str = "",
              picked_cite: str = "") -> None:
        """Download the scan and show it (worker thread).  *picked* is the
        name of the case the reader chose, if asked, and *picked_cite* the
        citation of the book chosen."""
        wanted, watch = self._wanted, self._watch
        fetched = None
        if url:
            try:
                fetched = shared_pdf_bytes(url, client=self._client,
                                           timeout=30)
            except Exception as exc:
                print(f"[cite-pdf] fetching {url} failed: {exc}")
        if watch.cancelled:
            return
        if fetched is None:
            self._post(self._give_up, f"No PDF found for {self._label} — "
                       "opening the text instead.")
            return
        data, url = fetched
        # Measured here, since a long scan would hold up every window for
        # seconds as the viewer opened.
        page_meta = pdf_pane.measure_pdf_pages(data)
        if watch.cancelled:
            return
        # An order found on a page of them goes by its own case's name, and
        # the page shown for no one order by none.
        name = picked or ("" if item.get("_orders_page") else wanted.name
                          or str(item.get("_order_name") or ""))
        if self._race is not None:
            self._race.scan_found(data, url, page_meta, item, name)
            return
        self._post(lambda: self._app.show_cited_case(
            self._parent, data, url, picked_cite or wanted.cite, name,
            pin=wanted.pin, item=item, status=self._say, watch=watch,
            page_meta=page_meta))

    def _give_up(self, reason: str) -> None:
        if self._race is not None:
            self._race.scan_missing(reason)
            return
        self._say(reason)
        watch = self._watch
        if watch.cancelled:
            return
        if self._fallback is None:
            watch.fail("No scan of it could be found.")
            return
        watch.to_text("No scan of it could be found — looking for its text "
                      "instead…")
        try:
            self._fallback()
        except tk.TclError:
            pass
        if not watch.claimed:
            # It opened in a way that will not say how it ends.
            watch.finish()

    def _refuse(self, message: str) -> None:
        if self._race is not None:
            self._race.scan_refused(message)
            return
        self._say(message)
        self._watch.fail(message)

    # -- asking which case is meant ------------------------------------------------------------

    def _ask(self, opinions: list, item: dict) -> None:
        """Have the reader choose among *opinions*, and open that one."""
        watch = self._watch
        if watch.cancelled:
            return
        if self._race is not None:
            if not self._race.may_ask():
                # A text has opened, whose P button finds the pages.
                self._race.scan_missing("several cases begin there")
                return
            self._race = None       # the choice opens as a scan does
        try:
            host = (self._parent if self._parent.winfo_exists()
                    else self._app.root)
        except (AttributeError, tk.TclError):
            host = self._app.root
        chosen = choose_case_law_page_opinion(
            host, opinions, self._wanted.cite,
            bring_to_front=bring_to_front)
        if chosen is None:
            self._say("Case selection cancelled.")
            watch.finish()
            return
        name = (case_law_files.case_law_opinion_name(chosen)
                or str(getattr(chosen, "name", "") or ""))
        # One book of those a name may mean goes by its own citation: "1
        # T.U.P. Charlt. 13", not "1 Charlton 13".
        cite = str(getattr(chosen, "cite", "") or "")
        record = _record_of(item, name, cite)
        self._start_thread(
            lambda: self._open(chosen.url, record, name, cite),
            f"Could not open {name or self._label}")


def _record_of(item: dict, name: str, cite: str) -> dict:
    """*item*, as the record of the case *name* that was chosen — which it is
    not, if CourtListener's is of another case at the citation."""
    if name:
        known = str(item.get("caseName") or item.get("case_name") or "")
        item = (dict(item, caseName=name)
                if not known or is_the_named_case(name, known)
                else {"citation": list(item.get("citation") or []),
                      "caseName": name})
    return dict(item, citation=[cite]) if cite else item


# ---------------------------------------------------------------------------
# A scan whose address is known
# ---------------------------------------------------------------------------

def open_from_court(app, parent, url: str, name: str, *, citation: str = "",
                    docket: str = "", decided: str = "",
                    writing: str = "merits",
                    status: Callable[[str], None]) -> None:
    """Open an opinion from supremecourt.gov: a slip opinion, or with
    *writing* "order" what was written on an order.

    *citation* is the Court's own: "609 U.S. 422" once the page is fixed, and
    until then "609/2", the preliminary print it will be in, shown as "609
    U.S. ___".  The text is found by *name* and the date *decided*.  A link to
    a page of the file opens there: "26a305_4g15.pdf#page=2" is a writing
    partway into it."""
    paged = re.fullmatch(r"(\d+)\s*U\.\s?S\.\s*(\d+)", citation.strip())
    volume = re.fullmatch(r"(\d+)/\d+", citation.strip())
    if paged:
        cite = f"{paged.group(1)} U.S. {paged.group(2)}"
    elif volume:
        cite = f"{volume.group(1)} U.S. ___"
    else:
        cite = f"No. {docket}" if docket else ""
    item = {"caseName": name, "court_id": SCOTUS_COURT_ID,
            "dateFiled": decided, "docketNumber": docket,
            "citation": [cite] if paged else []}
    start = pdf_link_page_index(url)

    def fetch() -> Optional[tuple]:
        # The link counts the pages of the file as published, cover and all,
        # so the cover comes off once it is known which page that is.
        fetched = pdf_fetch.fetch_pdf_bytes(
            url.partition("#")[0], timeout=45, keep_cover=bool(start))
        if fetched is None or not start:
            return fetched and (*fetched, None)
        data, address = fetched
        clean = strip_preliminary_print_cover(data)
        page = start - (pdf_page_total(data) - pdf_page_total(clean))
        return clean, address, page if page > 0 else None

    status(f"Opening {name}…")
    _open_known(
        app, parent, name or cite, cite, name, fetch, status, item=item,
        decided=decided, writing=writing,
        missing=f"Could not load {name} from supremecourt.gov.")


def reopen_scan(app, saved: dict, label: str,
                status: Callable[[str], None]) -> None:
    """Reopen the bookmarked case *saved* (see cited_scan.CitedScanBookmark):
    from the copy kept with the bookmark; where that has gone, from wherever
    it came; and failing that by looking its citation up again."""
    url, cite, name, title = (str(saved.get(key) or "") for key in
                              ("url", "cite", "name", "title"))
    label = label or title or cite or name
    item, start = saved.get("cl_item"), saved.get("start_page")

    def fetch() -> Optional[tuple]:
        data = bookmark_pdf_read(url)
        if data is None:
            fetched = shared_pdf_bytes(url, timeout=30)
            data = fetched[0] if fetched else None
        return data and (data, url, start if isinstance(start, int)
                         and start >= 0 else None)

    def look_up() -> None:
        app.open_cited_case_pdf(app.root, ("cite", cite), name, status,
                                name=name)

    _open_known(
        app, app.root, label, cite, name, fetch, status,
        item=dict(item) if item and isinstance(item, dict) else None,
        decided=str(saved.get("decided") or ""),
        writing=str(saved.get("writing") or "merits"),
        missing=f"Could not reopen {label}.",
        otherwise=look_up if cite else None)


def _open_known(app, parent, label: str, cite: str, name: str,
                fetch: Callable[[], Optional[tuple]],
                status: Callable[[str], None], *, missing: str,
                otherwise: Optional[Callable[[], None]] = None,
                **known) -> None:
    """Show the scan ``fetch()`` brings, ``(data, address, page to open at)``,
    or say it is *missing* unless there is something to do *otherwise*."""
    watch = app.watch_load(parent, label, cite=cite)

    def not_found() -> None:
        if otherwise is None:
            status(missing)
            watch.fail(missing)
        else:
            watch.finish()
            otherwise()

    def run() -> None:
        try:
            fetched = fetch()
            if fetched is not None and not watch.cancelled:
                page_meta = pdf_pane.measure_pdf_pages(fetched[0])
        except Exception as exc:
            print(f"[cite-pdf] opening {label} failed: {exc}")
            fetched = None
        if watch.cancelled:
            return
        if fetched is None:
            app._post_root(not_found)
            return
        data, address, page = fetched
        app._post_root(lambda: app.show_cited_case(
            parent, data, address, cite, name, start_page=page,
            status=status, watch=watch, page_meta=page_meta, **known))

    def reporting() -> None:
        with reporting_to(watch):
            run()

    threading.Thread(target=reporting, daemon=True).start()
