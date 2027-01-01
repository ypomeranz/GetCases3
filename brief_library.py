"""Where the brief checker reads the cases a brief cites.

What a case is comes from static.case.law's lists of the reporters' volumes
and from CourtListener's index of citations, asked for all of a brief's cases
at once.  Its text is asked for in order, and only as far as is needed: the
copy of Google Scholar's kept on this computer; static.case.law's, whose pages
are the printed report's; CourtListener's; the official scan, for its pages;
and Google Scholar itself, unseen, until it refuses.
"""

from __future__ import annotations

import dataclasses
import json
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from typing import Optional

import appeals_index
import case_law_files
import courtlistener as cl_api
import pdf_fetch
import quote_match
import scotus_index
import source_texts
from brief_check import Case, Record, may_be_court, may_be_named
from brief_quotes import Cited
from case_facts import read_facts
from case_matching import is_the_named_case
from case_search import item_from_cluster
from cite_forms import CAP_SCOTUS_RE, official_series_cites
from citations import reporter_key, starred_page
from court_catalog import COURT_BLUEBOOK, court_id_named
from opinion_copies import scholar_copy
from opinion_location import parse_reporter_cite
from parallel_cites import parallel_cite
from pdf_text import extract_pdf_text_and_style
from statute_sources import STATUTE_SOURCES

#: The most cases to ask Google Scholar for while checking one brief.
SCHOLAR_LIMIT = 15
#: How many citations CourtListener is asked about at once.
_AT_ONCE = 50
#: The longest to wait when it says to ask later.
_LONGEST_WAIT_S = 90
#: The last years that reports were printed with a long s in, and that
#: CourtListener's texts were mostly read off a scan.
_LONG_S_UNTIL = 1815
_SCANNED_UNTIL = 1950


class Library:
    """The cases, statutes and rules a brief cites."""

    def __init__(self, client=None, fetcher=None, stopped=lambda: False,
                 say=lambda _text: None) -> None:
        """*say* tells the reader what is being waited for."""
        self._say = say
        self._client = client
        self._fetcher = fetcher
        self._stopped = stopped
        self._printed: dict = {}        # a citation, static.case.law's record
        self._listed: dict = {}         # a citation, CourtListener's answer
        self._asked: dict = {}          # a citation, whether that is all in
        self._scholar = threading.Lock()
        self._scholar_left = SCHOLAR_LIMIT if fetcher is not None else 0

    def case(self, cited: Cited) -> Optional[Case]:
        """What *cited* is, to be looked up when it is come to."""
        if cited.kind == "cite":
            return Case(cited, lambda: self._record(cited),
                        self._copies(cited),
                        lambda: self._scan(cited.value, cited.name,
                                           cited.year))
        if cited.kind == "recap":
            return Case(cited, lambda: Record(state=""),
                        self._unpublished(cited))
        if cited.kind in STATUTE_SOURCES:
            return Case(cited, lambda: Record(state=""),
                        self._section(cited))
        return None

    # -- what a case is ------------------------------------------------------

    def look_up(self, cites: "list[Cited]") -> None:
        """Read what each of *cites* is in static.case.law's lists, and ask
        CourtListener of the rest together."""
        wanted = [c for c in cites if c.kind == "cite"]
        for cited in wanted:
            self._asked[cited.value] = threading.Event()
        threading.Thread(target=self._look_up, args=(wanted,), daemon=True,
                         name="brief-cites").start()

    def _look_up(self, wanted: "list[Cited]") -> None:
        ask = []
        try:
            with ThreadPoolExecutor(8) as pool:
                for cited, printed in zip(wanted, pool.map(
                        self._in_the_report_or_not, wanted)):
                    self._printed[cited.value] = printed
                    if printed is not None and any(printed.years) and (
                            not cited.name
                            or may_be_named(cited.name, printed.names)):
                        self._asked[cited.value].set()
                    else:
                        ask.append(cited.value)
            for i in range(0, len(ask), _AT_ONCE):
                self._ask(ask[i:i + _AT_ONCE])
        finally:
            for cited in wanted:
                self._asked[cited.value].set()

    def _ask(self, wanted: list) -> None:
        """Ask CourtListener of the citations *wanted*, waiting when it says
        to."""
        if self._client is None:
            return
        for _again in range(3):
            try:
                answers = self._client.lookup_citation(
                    "; ".join(wanted) + ".")
                break
            except cl_api.RateLimitedError as exc:
                if not self._wait(self._client.wait_s() or 60):
                    print(f"[brief-check] CourtListener's citations: {exc}")
                    return
            except Exception as exc:
                print(f"[brief-check] CourtListener's citations: {exc}")
                return
        else:
            return
        for cite in wanted:
            self._listed[cite] = {}
        for entry in answers:
            said = {_squeezed(str(c)) for c in [
                entry.get("citation"),
                *(entry.get("normalized_citations") or [])]}
            for cite in wanted:
                if _squeezed(cite) in said or _same_cite(
                        cite, str(entry.get("citation") or "")):
                    self._listed[cite] = entry
        for cite in wanted:
            self._asked[cite].set()

    def _wait(self, seconds: float) -> bool:
        """Wait *seconds*, if that is not too long; False when it is, or when
        the check is stopped."""
        if seconds > _LONGEST_WAIT_S:
            return False
        self._say("CourtListener limits how often an account may ask; "
                  f"waiting {round(seconds) or 1} seconds for the rest…")
        until = time.monotonic() + seconds + 0.5
        while time.monotonic() < until:
            if self._stopped():
                return False
            time.sleep(0.25)
        return True

    def _answer(self, cite: str) -> dict:
        """What CourtListener says of *cite*, once it has been asked."""
        asked = self._asked.setdefault(cite, threading.Event())
        while not asked.wait(0.25):
            if self._stopped():
                break
        return self._listed.get(cite) or {}

    def _record(self, cited: Cited) -> Record:
        cite = cited.value
        listed = self._answer(cite)
        record = Record(state="")
        clusters = (listed.get("clusters") or []
                    if listed.get("status") in (200, 300) else [])
        printed = self._printed.get(cite)
        if printed is not None:
            record = dataclasses.replace(
                printed, names=list(printed.names), years=list(printed.years))
            record.courts = list(printed.courts)
        for cluster in clusters:
            record.state = "found"
            for each in (cluster.get("case_name"),
                         cluster.get("case_name_full"),
                         cluster.get("case_name_short")):
                if each and each not in record.names:
                    record.names.append(re.sub(r"<[^>]+>", "", each))
            record.years.append(str(cluster.get("date_filed") or "")[:4])
        if record.state == "found":
            if cited.name and not may_be_named(cited.name, record.names):
                record.meant = _named(cited)
            if (cited.court and len(set(record.courts)) < 2 and not any(
                    may_be_court(cited.court, c) for c in record.courts)):
                # One list may have it wrong.
                if not clusters and self._client is not None:
                    self._ask([cite])
                    clusters = (self._listed.get(cite) or {}).get(
                        "clusters") or []
                theirs = self._court_of(clusters[0]) \
                    if len(clusters) == 1 else ""
                record.courts = [c for c in (theirs, *record.courts) if c] \
                    if theirs or not record.courts else []
            return record
        if _among_orders(cite):
            record.state, record.meant = "unlisted", _named(cited)
            return record
        volume = _volume_listed(cite)
        inside = case_law_files.case_law_case_containing_page(cite) \
            if volume else _within(cite)
        if inside:
            record.state, record.inside = "absent", inside
            record.meant = _named(cited)
        elif listed.get("status") == 404:
            record.state = "absent" if volume or _well_kept(cite) \
                else "unlisted"
            if record.state == "absent":
                record.meant = _named(cited)
        elif cite in self._listed and not listed and not volume:
            record.state = "other"      # no reporter it has heard of
        return record

    def _court_of(self, cluster: dict) -> str:
        """The court of a case CourtListener found, which only the docket
        says."""
        got = str(item_from_cluster(cluster).get("court_id") or "")
        docket = cluster.get("docket_id")
        if got or not docket:
            return got
        try:
            return str(self._client.get_docket(
                docket, fields="court_id").get("court_id") or "")
        except Exception as exc:
            print(f"[brief-check] docket {docket}: {exc}")
            return ""

    def _in_the_report_or_not(self, cited: Cited) -> Optional[Record]:
        if self._stopped():
            return None
        try:
            printed = self._in_the_report(cited.value)
        except Exception as exc:
            print(f"[brief-check] {cited.value} at static.case.law: {exc}")
            printed = None
        return _indexed(cited.value, printed)

    @staticmethod
    def _in_the_report(cite: str) -> Optional[Record]:
        """What static.case.law's file of the case says."""
        there, data = [], None
        other = parallel_cite(cite)
        for form in dict.fromkeys(
                [other] if other else [cite, *official_series_cites(cite)]):
            there = case_law_files.case_law_page_cases(form)
            data = case_law_files.case_law_metadata(form)
            if data or there:
                break
        if not data and not there:
            return None
        data = data or {}
        record = Record([n for n in (
            data.get("name_abbreviation"), data.get("name"),
            *(c.name for c in there)) if n])
        record.years = [str(data.get("decision_date") or "")[:4]]
        court = data.get("court") or {}
        if isinstance(court, dict):
            abbreviated = str(court.get("name_abbreviation") or "")
            named = court_id_named(abbreviated)
            if CAP_SCOTUS_RE.match(abbreviated):
                record.courts = ["scotus"]
            elif named in COURT_BLUEBOOK:
                record.courts = [named]
        try:
            if not other and len(there) <= 1 and (
                    case_law_files.case_law_reprint_case(
                        case_law_files.case_law_json_url(cite) or "")
                    is None):
                first = int(data.get("first_page"))
                last = int(data.get("last_page"))
                begun = parse_reporter_cite(cite)
                if begun and first == begun.page and last >= first:
                    record.first, record.last = first, last
        except (TypeError, ValueError):
            pass
        return record

    # -- the text of a case --------------------------------------------------

    def _copies(self, cited: Cited):
        cite, name, year = cited.value, cited.name, cited.year
        reports = [cite, *(c.value for c in cited.parallels)]
        kept = self._kept(cite, name, year)
        if kept is not None:
            yield kept
        printed = self._case_law(reports, name)
        if printed is not None:
            printed.long_s = self._decided(cited) < _LONG_S_UNTIL
            yield printed
        if self._stopped():
            return
        theirs = self._courtlistener(cited)
        if theirs is not None:
            decided = self._decided(cited)
            # Its texts of what static.case.law has are mostly that's.
            theirs.rough = decided < _SCANNED_UNTIL or printed is not None
            theirs.long_s = decided < _LONG_S_UNTIL
            yield theirs
        have = [c for c in (kept, printed, theirs) if c is not None]
        if self._stopped():
            return
        if parse_reporter_cite(cite) and not any(
                c.paged_as(cite) for c in have):
            scan = self._scan(cite, name, year)
            if scan is not None:
                yield scan
                have.append(scan)
        if kept is None and not any(c.paged_as(cite) for c in have):
            asked = self._from_scholar(cite, name, year)
            if asked is not None:
                yield asked

    def _decided(self, cited: Cited) -> int:
        """The year of a case, or a late one where that isn't known."""
        years = [cited.year]
        printed = self._printed.get(cited.value)
        if printed is not None:
            years = [*printed.years, *years]
        for cluster in (self._listed.get(cited.value) or {}).get(
                "clusters") or []:
            years.append(str(cluster.get("date_filed") or "")[:4])
        return next((int(y) for y in years if y.isdigit()), 9999)

    def _kept(self, cite: str, name: str, year: str):
        if self._fetcher is None:
            return None
        try:
            return _of_scholar(self._fetcher.kept_copy(cite, name, year),
                               cite)
        except Exception as exc:
            print(f"[brief-check] the copy kept of {cite}: {exc}")
            return None

    @staticmethod
    def _case_law(reports: list, name: str):
        source = source_texts.case_law_text_source(
            reports, name, prefer=reports[0])
        if source is None:
            return None
        if source.parts:
            # Its pages may be those of a report the brief does not cite.
            return quote_match.copy_of_parts(
                source.parts, "static.case.law",
                _pages_followed(source.blocks, {}, [
                    *reports, *source.item["citation"][:1]]), rough=True,
                url=source.source_url)
        return quote_match.Copy("static.case.law", source.text, rough=True,
                                url=source.source_url)

    def _courtlistener(self, cited: Cited):
        if self._client is None:
            return None
        listed = self._answer(cited.value)
        if cited.value not in self._listed:
            self._ask([cited.value])    # known, till now, without it
            listed = self._listed.get(cited.value) or {}
        clusters = listed.get("clusters") or []
        if listed.get("status") != 200 \
                or len(clusters) != 1:
            return None
        reports = [cited.value, *(c.value for c in cited.parallels)]
        source = source_texts.courtlistener_text_source(
            self._client, [cited.value], cited.name,
            item=item_from_cluster(clusters[0]))
        if source is None:
            return None
        if source.parts:
            return quote_match.copy_of_parts(
                source.parts, "CourtListener",
                _pages_followed(source.blocks, source.item, reports),
                url=source.source_url)
        return quote_match.Copy("CourtListener", source.text,
                                url=source.source_url)

    def _scan(self, cite: str, name: str, year: str):
        """The official U.S. Reports' pages: of other reports,
        static.case.law's text has been read already."""
        parsed = parse_reporter_cite(cite)
        if parsed is None or parsed.reporter_key != "us":
            return None
        for url in source_texts.scan_urls_for_cite(cite, name, year):
            if self._stopped() or not url:
                return None
            try:
                got = pdf_fetch.shared_pdf_bytes(url, client=self._client,
                                                 probe=True)
                data = got[0] if isinstance(got, tuple) else got
                if not data:
                    continue
                pages, _italics = extract_pdf_text_and_style(data)
            except Exception as exc:
                print(f"[brief-check] the scan of {cite}: {exc}")
                continue
            texts = ["".join(ch for ch, _box in page) for page in pages]
            if sum(map(len, texts)) > 500:
                return quote_match.copy_of_pages(
                    texts, "the U.S. Reports", cite, rough=True, url=url)
        return None

    def _from_scholar(self, cite: str, name: str, year: str):
        """Google Scholar's page, asked for with nothing shown, and no more
        once it has refused."""
        with self._scholar:
            if self._scholar_left <= 0 or self._stopped():
                return None
            self._scholar_left -= 1
            try:
                with self._fetcher.unseen():
                    got = self._fetcher.fetch_by_citation(cite, name, year)
            except Exception as exc:
                print(f"[brief-check] Google Scholar: {exc}")
                got = None
            if got is None and not self._fetcher.last_fetch_absent():
                self._scholar_left = 0
            return _of_scholar(got, cite)

    # -- other sources -------------------------------------------------------

    def _unpublished(self, cited: Cited):
        """An opinion cited by its docket and Westlaw number: its own
        pages, which the citation doesn't name."""
        spec = json.loads(cited.value)
        if self._client is None or not spec.get("date"):
            return
        info = cl_api.find_recap_document(
            spec.get("docket") or "", spec.get("court"), spec["date"],
            session=self._client._session, case_name=spec.get("name") or None)
        if not info or not info.get("pdf_url"):
            return
        got = pdf_fetch.fetch_pdf_bytes(info["pdf_url"], client=self._client)
        if got:
            pages, _italics = extract_pdf_text_and_style(got[0])
            yield quote_match.copy_of_pages(
                ["".join(ch for ch, _box in page) for page in pages],
                "RECAP", "", url=info["pdf_url"])

    @staticmethod
    def _section(cited: Cited):
        module = STATUTE_SOURCES[cited.kind]
        title, section = (cited.value.split(":", 2) + ["", ""])[:2]
        section_text = module.load_section(title, section)
        lines = [str(getattr(section_text, "label", "") or "")]
        lines += [str(para[2]) for para in section_text.paras
                  if len(para) > 2 and para[2]]
        yield quote_match.Copy(
            str(getattr(section_text, "source_name", "") or "the source"),
            "\n".join(lines) + "\n" + " ".join(["."] * 5))


def _indexed(cite: str, printed: Optional[Record]) -> Optional[Record]:
    """*printed*, with what the app's own lists of the Supreme Court's and
    the courts of appeals' cases say of the citation."""
    ours = [(case.name, case.caption, case.year, "scotus")
            for case in scotus_index.by_cite(cite)]
    ours += [(case.name, "", case.year, case.court)
             for case in appeals_index.by_cite(cite)]
    if not ours:
        return printed
    record = printed or Record()
    for name, caption, year, court in ours:
        record.names += [each for each in (name, caption)
                         if each and each not in record.names]
        if year:
            record.years.append(year)
        if court not in record.courts:
            record.courts.append(court)
    return record


def _within(cite: str) -> tuple:
    """The Supreme Court case a page of the U.S. Reports falls inside."""
    parsed = parse_reporter_cite(cite)
    if parsed is None or parsed.reporter_key != reporter_key("U.S."):
        return ()
    case = scotus_index.index().running_over(int(parsed.volume), parsed.page)
    return (case.cite, case.name) if case else ()


def _named(cited: Cited) -> tuple:
    """Where the lists have the case of the name that *cited* gives, if they
    have one of about its year: (its citation, its name)."""
    if not cited.name:
        return ()
    found = [*scotus_index.named(cited.name, 3),
             *appeals_index.named(cited.name, 3)]
    if cited.court:
        found.reverse()
    for case in found:
        if is_the_named_case(cited.name, case.name) and (
                not cited.year or not case.year
                or abs(int(case.year) - int(cited.year)) <= 1):
            return case.cite, case.name
    return ()


def _squeezed(cite: str) -> str:
    return re.sub(r"[\s.'’]+", "", cite).lower()


def _same_cite(one: str, other: str) -> bool:
    a, b = parse_reporter_cite(one), parse_reporter_cite(other)
    return bool(a and b and a.volume == b.volume and a.page == b.page
                and a.reporter_key == b.reporter_key)


def _volume_listed(cite: str) -> bool:
    """Whether static.case.law has a list of the cases in the volume."""
    m = re.match(r"https://static\.case\.law/([^/]+)/([^/]+)/",
                 case_law_files.static_case_law_url(cite) or "")
    return bool(m and case_law_files.case_law_volume(m[1], m[2])[0])


#: The reports CourtListener has nearly every case of.
_WELL_KEPT = {reporter_key(name) for name in (
    "U.S.", "S. Ct.", "F.2d", "F.3d", "F.4th", "F. Supp. 2d", "F. Supp. 3d")}
#: The page about which a modern volume of the U.S. Reports turns from
#: opinions to orders, of which it has few.
_ORDERS_FROM = 800


def _well_kept(cite: str) -> bool:
    parsed = parse_reporter_cite(cite)
    return bool(parsed and parsed.reporter_key in _WELL_KEPT)


def _among_orders(cite: str) -> bool:
    parsed = parse_reporter_cite(cite)
    return bool(parsed and parsed.reporter_key == reporter_key("U.S.")
                and parsed.page > _ORDERS_FROM)


def _pages_followed(blocks: list, item: dict, reports: "list[str]") -> str:
    """The citation whose report's pages a text's star pages are: the first
    of *reports* that one of the first stars is an early page of."""
    stars = []
    for block in blocks:
        for span in block.spans:
            page = starred_page(span.text) if span.pagenum else None
            if page is not None:
                stars.append(page)
        if len(stars) >= 6:
            break
    for cite in reports:
        begun = parse_reporter_cite(cite)
        # Where the first pages are the syllabus, the opinion's first star
        # may be a good many on.
        if begun and any(begun.page <= star <= begun.page + 15
                         for star in stars[:4]):
            return cite
    return str(read_facts(blocks, dict(item)).get("cite") or "") \
        if stars else ""


def _of_scholar(got, cite: str):
    if not got:
        return None
    copy = scholar_copy(*got)
    if not copy.parts:
        return None
    return quote_match.copy_of_parts(
        copy.parts, "Google Scholar",
        _pages_followed(copy.blocks, {}, [cite]),
        url=copy.url)
