"""Following a link in an opinion's text to the case it cites.

The case is opened from its scan, as a citation clicked on a scanned page is.
Where it has none that can be found, its text is: Google Scholar's, or
static.case.law's or CourtListener's where Scholar has no copy or does not
answer."""

from __future__ import annotations

import contextlib
import re
import threading
import time
import tkinter as tk
import webbrowser
from typing import Callable, NamedTuple, Optional

import case_law_files
import case_search
import case_text
import source_texts
import us_reports_cites
from case_records import caption_in_link
from citation_reader import cite_action, read_url_action, url_action
from citations import cite_for_era, pin_after, pin_display
from cite_forms import FED_APPX_RE, link_cite
from opinion_links import OpinionLinks
from pdf_window import open_case_law_pdf
from scholar_cases import scholar_follow_up, scholar_gave_up, take_page_mates
from typed_citations import citation_link_name

#: How often Google Scholar is asked again for a case it could not be asked
#: for, and how long apart.
_ATTEMPTS = 3
_APART_S = 4.0

#: A call the Tk thread is to make: a function and what it is given.
Call = tuple


class Cited(NamedTuple):
    """The case a link names, by whatever of these it gives."""

    cite: str = ""
    pin: str = ""
    name: str = ""
    #: The page of Google Scholar's, or of CourtListener's, it links.
    url: str = ""
    #: The link's own words, where the citation was found in the text.  They
    #: tell apart two short opinions that begin on one page.
    words: str = ""

    @property
    def label(self) -> str:
        return self.name or self.cite or "cited case"

    @property
    def pinned(self) -> str:
        """The citation and its pin, to read."""
        return self.cite + (f" at {pin_display(self.pin)}" if self.pin
                            else "")


class LinkFollower:
    """Follows the links in the reader window *win*, whose line *status* says
    how a lookup goes.

    ``post(fn, *args)`` hands a call to the Tk thread; ``parent()`` answers a
    window that is open for others to go over, *win* or what outlives it, and
    ``say(text)`` sets the status if *win* is still there.  ``citing()``
    answers the facts of the opinion the links are in (see case_facts).
    ``open_authority(action)`` opens a citation to anything but a case, and
    says whether it was one.  ``open_reader(url, html, **known)`` opens a
    case's text in a reader of its own, and answers it."""

    def __init__(self, app, win: tk.Misc, status: tk.Variable, *,
                 post: Callable, parent: Callable, say: Callable,
                 citing: Callable[[], dict], open_authority: Callable,
                 open_reader: Callable) -> None:
        self._app = app
        self._win = win
        self._status = status
        self._post = post
        self._parent = parent
        self._say = say
        self._citing = citing
        self._open_authority = open_authority
        self._open_reader = open_reader
        # The loads waiting on a case's text, by its citation (_claim_load).
        self._loads: dict = {}

    def follow(self, links: OpinionLinks, tag: str) -> None:
        """Open what the link *tag* of *links* cites."""
        action = links.actions.get(tag)
        if not action or self._open_authority(action):
            return
        # A new request of the reader's: browsers that all failed an earlier
        # one are tried again for it.
        self._app.scholar.new_request()
        case = self._cited(action, links, tag)
        if not self._open_scan(case, lambda: self._open_text(
                case, links, tag, follow_up=True)):
            self._open_text(case, links, tag)

    def _cited(self, action: tuple, links: OpinionLinks, tag: str) -> Cited:
        """The case *action*, the link *tag*'s, names."""
        kind, value = action
        if kind == "url":
            url, said = read_url_action(value)
            case = Cited(**said, url=url)
        else:
            cite, _, pin = value.partition("@")
            words = links.words(tag)
            case = Cited(cite, pin, citation_link_name(words, cite),
                         words=words)
        # The opinion's own year says which series a reporter's name means:
        # "2 Wash. 298" in 1831 is Bushrod Washington's Virginia Reports.
        return case._replace(
            cite=cite_for_era(case.cite, self._citing().get("year", "")))

    # -- its scan -------------------------------------------------------------

    def _open_scan(self, case: Cited, as_text: Callable) -> bool:
        """Whether the scan of *case* is being looked for; *as_text* is called
        if it cannot be found.  Its text is sought beside it, by the page of
        Google Scholar's the link names, if it names one."""
        if not case.cite or FED_APPX_RE.search(case.cite):
            return False        # the Federal Appendix has a way of its own
        citing = self._citing()
        try:
            return bool(self._app.open_cited_case_pdf(
                self._parent(), cite_action(case.cite, case.pin),
                case.words or case.name, self._say, fallback=as_text,
                name=case.name, context_name=citing.get("name", ""),
                context_year=citing.get("year", ""),
                race=True, prefer_scan=True,
                scholar_url=(case.url if "scholar_case?case=" in case.url
                             else "")))
        except Exception as exc:
            print(f"[reporter] following {case.cite!r} to its scan failed: "
                  f"{exc}")
            return False

    # -- its text -------------------------------------------------------------

    def _open_text(self, case: Cited, links: OpinionLinks, tag: str,
                   follow_up: bool = False) -> None:
        """Open the text of *case*, the link *tag*'s.  A *follow_up* is asked
        for because its scan could not be found, and a load waits on it."""
        if follow_up and case.cite:
            self._claim_load(case.cite)
        if "courtlistener.com/opinion/" in case.url:
            self._open_cl_opinion(case.url)
            return
        if not case.url and FED_APPX_RE.search(case.cite):
            # Scans, which Google Scholar lacks.
            url = case_law_files.static_case_law_url(case.cite)
            if url:
                self._status.set(f"Opening {case.cite} (case.law)…")
                open_case_law_pdf(self._win, url, case.pinned,
                                  self._status.set, app=self._app)
                return
        if _is_how_cited(case.url):
            # Google Scholar matched the citation to no opinion it holds, and
            # this page of its is never one.  It may still have the case
            # under another record, found by the citation: the link's own,
            # or if the link gives none, the one on the page.
            if not case.cite:
                self._read_how_cited(case, links, tag)
                return
            case = case._replace(url="")    # not asked for by any retry
        fetcher = self._app.scholar_fetcher()
        if fetcher is not None:
            label = "cited case" if case.url else case.cite
            self._status.set(f"Fetching {label} from Google Scholar…")
            self._ask_scholar(fetcher, case, follow_up)
        elif case.cite or case.name:
            self.seek_elsewhere(case)
        else:
            self._status.set("Google Scholar is not available.")

    def _ask_scholar(self, fetcher, case: Cited, follow_up: bool) -> None:
        def run() -> None:
            result, absent, mates = None, False, []
            try:
                with (scholar_follow_up(fetcher) if follow_up
                      else contextlib.nullcontext()):
                    result = _fetch(fetcher, case)
                    if not case.url:
                        mates = take_page_mates(fetcher)
                    # Whether it answered that it has no copy, which there is
                    # no use asking it again, or could not be asked.
                    absent = not result and fetcher.last_fetch_absent()
            except Exception as exc:
                print(f"[scholar] link fetch failed: {exc}")
                result = None
            if mates:
                self._post(self._ask_page_mates, case, mates)
            else:
                self._post(self._scholar_answered, result, case, absent)

        threading.Thread(target=run, daemon=True).start()

    def _scholar_answered(self, result: Optional[tuple[str, str]],
                          case: Cited, absent: bool = False) -> None:
        if not result:
            self._scholar_failed(case, absent)
            return
        self._status.set("Cited case loaded.")
        reader = self._open_reader(*result)
        self._end_load(case.cite)
        if case.pin:
            reader.jump_to_cite_page(case.cite, case.pin)

    def _scholar_failed(self, case: Cited, absent: bool) -> None:
        """Google Scholar has no copy of *case* (*absent*), or could not be
        asked for it.  Open the next best copy, if the case can be found by
        its citation or name, and go on asking Scholar behind it: the
        window's "Scholar" button lights up if the case comes.  Once it has
        said it has none, only the case's parallel citations are tried."""
        if case.cite or (case.name and self._app.get_client() is not None):
            self.seek_elsewhere(case, retry=0 if absent else _ATTEMPTS,
                                scholar_absent=absent)
        elif case.url and not absent and self._app.scholar_fetcher() is not None:
            self._ask_scholar_again(case)
        else:
            block = self._app.scholar.block()
            self._fail(case.cite,
                       "Google Scholar has no copy of the cited case."
                       if absent else f"{block.notice}." if block else
                       "Google Scholar: cited case not found.")

    def _ask_scholar_again(self, case: Cited,
                           attempts: int = _ATTEMPTS) -> None:
        """The last resort, for a case nothing else could find: ask Google
        Scholar again a few times, and open the case if it comes."""
        fetcher = self._app.scholar_fetcher()
        if fetcher is None:
            self._fail(case.cite, "Google Scholar: cited case not found.")
            return
        self._status.set("Google Scholar busy — retrying this link…")

        def ask() -> Call:
            for _attempt in range(attempts):
                if scholar_gave_up(fetcher):
                    break
                time.sleep(_APART_S)
                try:
                    result = _fetch(fetcher, case)
                except Exception as exc:
                    print(f"[scholar] Google Scholar: {exc}")
                    result = None
                if result:
                    return self._scholar_answered, result, case
                if fetcher.last_fetch_absent():
                    return (self._fail, case.cite,
                            "Google Scholar has no copy of the cited case.")
            return (self._fail, case.cite,
                    "Google Scholar could not be reached in any browser — "
                    "gave up on this link." if scholar_gave_up(fetcher)
                    else "Google Scholar still unavailable for this link.")

        def run() -> None:
            with scholar_follow_up(fetcher):
                then = ask()
            self._post(*then)

        threading.Thread(target=run, daemon=True).start()

    # -- Google Scholar's "How cited" pages -----------------------------------

    def _read_how_cited(self, case: Cited, links: OpinionLinks,
                        tag: str) -> None:
        """Take the citation of *case* from Google Scholar's "How cited" page
        of it, its link giving none we can read ("13 Ib., 441"), and follow
        the link by that."""
        fetcher = self._app.scholar_fetcher()
        if fetcher is None:
            self._how_cited_read(case, links, tag, "")
            return
        self._status.set("Reading Google Scholar's citation for "
                         f"{case.name or 'the cited case'}…")

        def run() -> None:
            try:
                heading = fetcher.how_cited_heading(case.url)
            except Exception as exc:
                print(f"[scholar] reading {case.url!r} failed: {exc}")
                heading = ""
            self._post(self._how_cited_read, case, links, tag, heading)

        threading.Thread(target=run, daemon=True).start()

    def _how_cited_read(self, case: Cited, links: OpinionLinks, tag: str,
                        heading: str) -> None:
        # "Commonwealth v. Pierce, 138 Mass. 165 - 1884": the name and the
        # citation, then the year after the dash.
        record = re.sub(r"\s+-\s+[^-]*$", "", heading or "")
        cite = link_cite(record, {})[0] if record else ""
        name = case.name or caption_in_link(record)
        if cite:
            # The link gives this from now on: the page is read but once.
            links.actions[tag] = url_action(
                case.url, cite=cite, name=name,
                pin=case.pin or _pin_in(links.words(tag), cite))
            self.follow(links, tag)
        elif name and self._app.get_client() is not None:
            self.seek_elsewhere(Cited(pin=case.pin, name=name),
                                scholar_absent=True)
        else:
            self._status.set(
                f"Google Scholar has no opinion for {name or 'this case'}.")

    # -- the other sources ----------------------------------------------------

    def seek_elsewhere(self, case: Cited, retry: Optional[int] = None,
                       scholar_absent: bool = False) -> None:
        """Open *case* from a source other than Google Scholar (see
        :meth:`_elsewhere`).

        *retry* is how often the window that opens is to go on asking Scholar
        for its copy — 0, for its parallel citations alone — and None if it
        is not.  *scholar_absent* says Scholar has answered that it has none:
        it is not asked again when nothing else has the case either."""
        client = self._app.get_client()
        if client is None and not case.cite:
            return              # nothing to look it up by
        asking = retry is not None
        self._status.set(
            f"Google Scholar has no copy of {case.label} — looking "
            "elsewhere…" if scholar_absent
            else f"Google Scholar busy — looking for {case.label}…"
            if asking else f"Fetching {case.label}…")
        citing_year = str(self._citing().get("year") or "").strip()[:4]

        def run() -> None:
            failure = f"No match for {case.label}" + (
                " — nor has Google Scholar a copy." if scholar_absent
                else ".")
            try:
                then = self._elsewhere(client, case, retry, citing_year)
            except Exception as exc:
                failure = str(exc)
                then = self._case_law_scan(case)
            if then is None:
                then = ((self._ask_scholar_again, case, retry)
                        if asking and not scholar_absent
                        else (self._cl_failed, failure, case.cite))
            self._post(*then)

        threading.Thread(target=run, daemon=True).start()

    def _elsewhere(self, client, case: Cited, retry: Optional[int],
                   citing_year: str) -> Optional[Call]:
        """Find *case* on static.case.law or CourtListener: the call that
        opens it, or asks the reader which of several it is, or None.

        The sources come in the order of how surely each has the case *at*
        this citation: static.case.law's report, filed under the citation and
        paged as its reporter is; CourtListener, by the citation; and
        static.case.law's scan.  The name is searched for last, and loosely,
        so that a citation the others lack never opens a namesake: "5 Johns.
        37" is Kilburn v. Woodworth, and not Kilbourn v. Thompson.  No case
        cited postdates *citing_year*."""
        cite, name = case.cite, case.name
        report = (source_texts.case_law_text_source([cite], name) if cite
                  else None)
        if report is not None:
            return self._open_case_law_text, report, case, retry
        if client is None:
            return self._case_law_scan(case)
        item = None
        if cite:
            item = case_search.cl_item_for_citation(client, cite, name=name)
        if item is None and cite:
            # An old case by its volume of the official series.
            for official in case_law_files.official_series_for(cite, name):
                item = case_search.cl_item_for_citation(client, official,
                                                        name=name)
                if item is not None:
                    break
        sharing: Optional[list] = None      # the cases beginning at the cite
        if item is None and cite and name:
            # Nothing there answers to the name, though a case may be it by
            # another name: the reader picks, rather than that case opening
            # unasked, or another of the name.
            sharing = us_reports_cites.cases_beginning_at(client, cite)
            if case_search.cases_by_another_name(name, sharing,
                                                 latest=citing_year):
                return self._ask_cases_at, case, sharing, name
        if item is None:
            scan = self._case_law_scan(case)
            if scan is not None:
                return scan
        if item is None and name:
            item = case_search.cl_item_for_name(client, name, citing_year)
        if not item and cite:
            if sharing is None:
                sharing = us_reports_cites.cases_beginning_at(client, cite)
            if len(sharing) > 1:
                return self._ask_cases_at, case, sharing
        if not item:
            return None
        parts, blocks, plain, _cluster = case_text.assemble_case_parts(
            client, item)
        return self._open_cl_text, parts, blocks, plain, item, case, retry

    def _case_law_scan(self, case: Cited) -> Optional[Call]:
        """The call that opens static.case.law's scan of *case*, if it has
        one."""
        url = (case_law_files.case_law_pdf_for_cite(case.cite, case.name)
               if case.cite else "")
        return (self._open_case_law_scan, url, case) if url else None

    def _open_case_law_scan(self, url: str, case: Cited) -> None:
        self._end_load(case.cite)
        self._status.set(f"Opening {case.cite} (case.law PDF)…")
        open_case_law_pdf(self._win, url, case.pinned, self._status.set,
                          app=self._app, expected_name=case.name)

    def _open_case_law_text(self, source, case: Cited,
                            retry: Optional[int] = None) -> None:
        """Open static.case.law's report: a CasePdfTextSource, paged as the
        reporter the citation names is."""
        self._status.set("Cited case loaded from static.case.law.")
        reader = self._open_reader(
            "", "", item=dict(source.item), cl_text=source.text,
            cl_parts=list(source.parts), cl_blocks=list(source.blocks),
            primary_source_label=source.source_label,
            primary_source_url=source.source_url,
            primary_source_kind=source.kind)
        self._end_load(case.cite)
        if case.pin:
            reader.jump_to_cite_page(case.cite, case.pin)
        self._go_on_asking(reader, case, retry)

    def _open_cl_text(self, parts, blocks, plain: str, item: dict,
                      case: Cited = Cited(),
                      retry: Optional[int] = None) -> None:
        self._status.set("Cited case loaded from CourtListener.")
        reader = self._open_reader("", "", item=item, cl_text=plain,
                                   cl_parts=parts, cl_blocks=blocks)
        self._end_load(case.cite)
        self._go_on_asking(reader, case, retry)

    @staticmethod
    def _go_on_asking(reader, case: Cited, retry: Optional[int]) -> None:
        if retry is not None:
            reader.retry_scholar(case.cite, case.url, case.name, retry)

    def _cl_failed(self, message: str, cite: str = "") -> None:
        self._status.set(f"CourtListener: {message}")
        self._end_load(cite, message)

    # -- CourtListener's own links --------------------------------------------

    def open_related(self, related) -> None:
        """Open a case the side panel lists as related: by its record on
        CourtListener if it is known, else by its citation, else its page
        there in the browser."""
        client = self._app.get_client()
        if related.cluster_id and client is not None:
            item = {"cluster_id": related.cluster_id,
                    "court_id": related.court_id,
                    "caseName": related.case_name, "dateFiled": related.date}
            if related.citation:
                item["citation"] = [related.citation]
            self._status.set(
                f"Fetching {related.case_name} from CourtListener…")
            self._fetch_cl_text(client, lambda: item)
        elif related.citation:
            self.seek_elsewhere(Cited(related.citation,
                                      name=related.case_name))
        elif related.url:
            webbrowser.open(related.url)
            self._status.set("Opened on CourtListener in your browser.")

    def _open_cl_opinion(self, url: str) -> None:
        """Open the opinion on CourtListener's page *url*."""
        client = self._app.get_client()
        m = re.search(r"/opinion/(\d+)/", url)
        if client is None or not m:
            return
        self._status.set("Fetching opinion from CourtListener…")

        def find_item() -> dict:
            opinion = client.get_opinion(int(m.group(1)), fields="cluster")
            cluster = re.search(r"/(\d+)/", opinion.get("cluster") or "")
            if not cluster:
                raise LookupError("Could not resolve cluster.")
            return {"cluster_id": cluster.group(1)}

        self._fetch_cl_text(client, find_item)

    def _fetch_cl_text(self, client, find_item: Callable[[], dict]) -> None:
        """Open CourtListener's text of the case *find_item*, called on a
        worker, answers its record of."""
        def run() -> None:
            try:
                item = find_item()
                parts, blocks, plain, _cluster = case_text.assemble_case_parts(
                    client, item)
                then = self._open_cl_text, parts, blocks, plain, item
            except Exception as exc:
                then = self._cl_failed, str(exc)
            self._post(*then)

        threading.Thread(target=run, daemon=True).start()

    # -- asking which case is meant -------------------------------------------

    def _ask_page_mates(self, case: Cited, mates: list) -> None:
        """Google Scholar has several cases that begin at the citation, and
        the link names none: ask, as Spotlight does."""
        self._status.set(f"{len(mates)} cases begin at {case.cite} — "
                         "choose one.")
        self._end_load(case.cite)       # the load ends in the question
        self._app.ask_which_scholar_case(
            self._parent(), case.cite, case.pin, mates,
            self._app.scholar_fetcher(), self._client_if_token())

    def _ask_cases_at(self, case: Cited, sharing: list,
                      name: str = "") -> None:
        """The cases *sharing* the citation are several, and nothing says
        which is meant; or none answers to the link's *name*, though one may
        be the case by another name: ask."""
        self._status.set(
            f"No exact match for {name} at {case.cite} — choose a case."
            if name else
            f"{len(sharing)} cases begin at {case.cite} — choose one.")
        self._end_load(case.cite)
        self._app.ask_which_case(
            self._parent(), case.cite, case.pin, sharing,
            self._app.scholar_fetcher(), self._client_if_token(), name=name)

    def _client_if_token(self):
        app = self._app
        return app.get_client() if app._token_var.get().strip() else None

    # -- the loads that wait on a case's text ---------------------------------

    def _claim_load(self, cite: str) -> None:
        """Take up the load waiting on the text of *cite*, its scan not
        found, so that it can be told how this lookup ends."""
        watch = self._app.claim_text_load(self._parent(), cite)
        if watch is not None:
            self._loads[cite] = watch

    def _end_load(self, cite: str, failure: str = "") -> None:
        """The lookup of *cite* is over: it opened, or *failure* says why
        not.  Told to the load waiting on it; a failure no load waits on is
        told to the reader, as a load's own would be."""
        watch = self._loads.pop(cite, None) if cite else None
        if watch is not None:
            self._app.end_text_load(watch, failure)
        elif failure:
            label = f"Couldn't open {cite}. " if cite else ""
            self._app.tell_not_found(f"{label}{failure}", self._parent())

    def _fail(self, cite: str, message: str) -> None:
        self._status.set(message)
        self._end_load(cite, message)


def _fetch(fetcher, case: Cited) -> Optional[tuple[str, str]]:
    """Ask Google Scholar for *case*: the page linked, or by its citation,
    where its name tells it from others that begin on the page."""
    if case.url:
        return fetcher.fetch_by_url(case.url)
    return fetcher.fetch_by_citation(case.cite, case_name=case.name)


def _is_how_cited(url: str) -> bool:
    """Whether *url* is one of Google Scholar's "How cited" pages (see
    google_scholar.is_how_cited_url)."""
    if "about=" not in url:
        return False
    from google_scholar import is_how_cited_url
    return is_how_cited_url(url)


def _pin_in(words: str, cite: str) -> str:
    """The pin that a link's *words* give after the page *cite* begins on:
    "Wakely v. Hart, 6 Binney 316, 318" pins 318, once Google Scholar has said
    the case is 6 Binn. 316 — a reporter's name we did not know, and so a link
    read without its pin."""
    page = (cite.split() or [""])[-1]
    m = (re.search(rf"(?<!\d){page}(?!\d)", words) if page.isdigit()
         else None)
    return pin_after(words, m.end())[0] if m else ""
