"""Where a case's scan is, among all the places one may be.

:func:`find_scan` takes the record of a case (a CourtListener search result,
or as much of one as is known) and answers with the address of its PDF.  The
places are tried from the best to the last resort:

1. the official U.S. Reports, by a U.S. citation already known, before
   anything goes looking for one: the Library of Congress's scans through
   volume 501 and GovInfo's after, each behind the other, then the Court's own
   PDF of the volume (584 on), kept in the "US Reports" folder;
2. the same, by every other citation the case has;
3. for a U.S. Reports page of orders, static.case.law's file of the order;
4. for any other court, static.case.law's scan of the report;
5. CourtListener's stored copy, or the court's own, by the opinion's record
   and then the case's;
6. for the Supreme Court, the Court's archive of slip opinions; the
   CourtListener record of the same case, where this one said too little; and
   a U.S. citation it was given after its record was made, which later
   opinions citing it use.

What is learned on the way is left on the record:

``_us_reports_cite``
    the case's U.S. citation (taken from there too, and tried first);
``_case_law_pdf_choices``
    every scan found, for the window's PDF menu;
``_order_name``, ``_orders_page``
    the case whose order was found, or that the page is of no one case's;
``_page_mates``, ``_page_mate_opinions``
    how many cases begin on the page, and which, where nothing says which is
    meant: no scan is found then, everything further down being a guess.

It is asked for by ``_official_only`` (stop after 1), ``_context_name`` (the
case the citation was read in, which may be the order meant) and
``_ask_orders`` (a page of orders is to be asked about, not shown).
"""

from __future__ import annotations

import re
from typing import Callable, Optional

import case_law_files
import case_records
import opinion_db
import us_reports_cites
import us_reports_pdf
import us_reports_scans
import web_session
from case_law_files import match_page_opinion, orders_only, settled_choice
from cite_forms import SCT_CITE_RE, US_CITE_RE, normalized_us_cite
from load_watch import in_parallel, load_step
from pdf_fetch import (
    is_courtlistener_url,
    resolve_step_text,
    shared_pdf_answer,
    shared_pdf_bytes,
)
from us_reports_cites import us_reports_cite_via_courtlistener
from us_reports_scans import LOC_PREFERRED_MAX, us_reports_page_choice

_STORAGE = "https://storage.courtlistener.com/"


def find_scan(client, item: dict, *,
              opinions: Callable[[], object] = lambda: None,
              scholar: Callable[[], object] = lambda: None) -> Optional[str]:
    """The address of the best scan of the case *item* records, or None.

    *client* is CourtListener's, or None without a token; ``opinions()`` is
    the database of saved opinions, whose citations are used and added to, and
    ``scholar()`` Google Scholar's fetcher: either may be None.  For a worker
    thread: it asks a good many sites, and says which to the load it is part
    of (see load_watch)."""
    return ScanFinder(client, item, opinions, scholar).find()


class ScanFinder:
    """One search for one case's scan."""

    def __init__(self, client, item: dict, opinions: Callable[[], object],
                 scholar: Callable[[], object], *,
                 matched: bool = False) -> None:
        """*matched*: the record is CourtListener's own, found for a case
        whose record said too little — which is not done twice."""
        self.client = client
        self.item = item
        self._opinions = opinions
        self._scholar = scholar
        self._matched = matched
        #: The case as the record names it, which tells apart the scans of
        #: several cases that begin on one page.
        self.name = re.sub(
            r"<[^>]+>", "",
            str(item.get("caseName") or item.get("case_name") or "")).strip()
        self.is_scotus = "scotus" in str(item.get("court_id") or "")
        self.cites: list = []
        #: Its citation in the U.S. Reports, as its records give it.
        self._us_cite = ""
        #: U.S. citations that every official source has said it has no scan
        #: of, and whether the last one asked about could be answered for.
        self._no_scan: set = set()
        self._unanswered = False

    def find(self) -> Optional[str]:
        item = self.item
        item.pop("_case_law_pdf_choices", None)
        # One saved beside the opinion, or printed in its heading.
        known = normalized_us_cite(str(item.pop("_us_reports_cite", "") or ""))
        if known:
            print(f"[resolve] trying the known U.S. Reports cite first: "
                  f"{known}")
            url = self._official(known)
            if url:
                return url
        if item.get("_official_only"):
            return None
        self._gather_citations()
        for cite in self.cites:
            url = self._official(cite)
            if url:
                return url
        page_cases = self._page_cases()
        if len(page_cases) > 1:
            return self._order_among(page_cases)
        return ((None if self.is_scotus else self._case_law())
                or self._courtlistener()
                or (self._supreme_court()
                    if self.is_scotus and not self._matched else None))

    # -- the case's citations ----------------------------------------------------

    def _gather_citations(self) -> None:
        """Every citation the case goes by.  A search result often gives only
        one, and that a nominative reporter's ("19 How. 393"), where the one
        that finds a scan is on the case's own record."""
        self._add_saved_citations()
        load_step("Gathering the case's parallel citations…")
        self.cites = case_records.gather_all_citations(self.client, self.item)
        print(f"[resolve] citations to try: {self.cites}")
        self._us_cite = next(
            filter(None, map(normalized_us_cite, self.cites)), "")
        self._learned(self._us_cite)
        self.is_scotus = self.is_scotus or any(
            US_CITE_RE.search(c) or SCT_CITE_RE.search(c) for c in self.cites)
        if self.is_scotus:
            load_step("Asking CourtListener for the U.S. Reports citation…")
        # A case from Google Scholar may have its "S. Ct." citation alone.
        us = us_reports_cite_via_courtlistener(self.client, self.cites)
        if us and us not in self.cites:
            print(f"[resolve] S. Ct. cite resolved to U.S. Reports cite: {us}")
            self.cites.append(us)
            self._learned(us)

    def _add_saved_citations(self) -> None:
        """The ones saved with the opinion.  Whoever asks has usually put
        them on the record; the database may have loaded since."""
        sid = str(self.item.get("scholar_id") or "").strip()
        if not sid:
            return
        try:
            saved = self._opinions()
            stored = saved.stored_citations(sid) if saved is not None else []
        except Exception as exc:
            print(f"[db] loading saved parallel citations failed: {exc}")
            return
        cites = self.item.get("citation") or []
        cites = list(cites) if isinstance(cites, (list, tuple)) else [cites]
        cites += [c for c in dict.fromkeys(stored) if c not in cites]
        if cites:
            self.item["citation"] = cites

    def _learned(self, cite: str) -> None:
        """The case's U.S. citation: for the record, and to save."""
        cite = normalized_us_cite(cite)
        if cite and self.item.get("_us_reports_cite") != cite:
            self.item["_us_reports_cite"] = cite
            self._save(cite)

    def _save(self, cite: str) -> None:
        """Keep the case's U.S. citation with the saved opinion."""
        try:
            sid = (str(self.item.get("scholar_id") or "").strip()
                   or next(filter(None, (
                       opinion_db.scholar_id_from_url(
                           str(self.item.get(key) or ""))
                       for key in ("scholar_url", "_scholar_url", "url"))),
                       ""))
            saved = self._opinions() if sid else None
            if saved is not None and saved.save_parallel_citation(sid, cite):
                print(f"[db] saved parallel cite {cite} for Scholar opinion "
                      f"{sid}")
        except Exception as exc:
            print(f"[db] saving U.S. Reports parallel cite failed: {exc}")

    # -- the official reports ------------------------------------------------------

    def _official(self, cite: str) -> Optional[str]:
        """The official scan of the case at *cite*, if it is a U.S. one."""
        key = normalized_us_cite(cite) or cite
        if key in self._no_scan:
            return None
        self._unanswered = False
        url = self._official_scan(cite)
        if url:
            # What was opened is a page of the U.S. Reports, so the case may
            # be cited to it and its file named for it.
            self._learned(cite)
        elif not self._unanswered:
            self._no_scan.add(key)
        return url

    def _official_scan(self, cite: str) -> Optional[str]:
        m = US_CITE_RE.search(cite)
        volume = int(m.group(1)) if m else 0
        loc_first = 0 < volume <= LOC_PREFERRED_MAX
        # Both are asked at once and both answers waited for.  Which of a
        # page's opinions to open is settled after, for the one taken: what
        # that finds goes on the record.
        asked = {self._take_loc: lambda: self._probe_loc(cite, loc_first),
                 self._take_govinfo: lambda: self._probe_govinfo(cite)}
        found = dict(zip(asked, in_parallel(*asked.values())))
        for take in (found if loc_first else reversed(found)):
            try:
                answer = found[take].result()
            except Exception as exc:
                print(f"[resolve] the check for {cite!r} failed: {exc}")
                self._unanswered = True
                continue
            if answer:
                return take(cite, answer)
        if volume and (us_reports_pdf.has_volume(volume)
                       or volume >= us_reports_pdf.SC_DOWNLOAD_MIN):
            load_step(f"Looking for {cite} in the Supreme Court's own volume "
                      "of the U.S. Reports…")
        carved = us_reports_pdf.extract_citation(cite)
        if carved is None:
            return None
        print(f"[resolve] using local US Reports volume: {carved}")
        return carved.as_uri()

    def _probe_loc(self, cite: str, preferred: bool) -> Optional[str]:
        """The Library of Congress's scan, if it has one."""
        url = us_reports_scans.us_reports_loc_url(cite)
        if not url:
            return None
        if preferred:
            # Where its copy is the one wanted, the file itself is asked for:
            # its HEAD took one to three seconds, the file a fraction of one,
            # and the download is kept for the window to show.
            load_step(resolve_step_text("LOC US Reports", url))
            try:
                got = shared_pdf_bytes(url, client=self.client, probe=True)
                return url if got else None
            except Exception as exc:
                print(f"[resolve] LOC download check failed ({exc}): {url}")
        return url if self._answers(url, "LOC US Reports", pdf=True) else None

    def _probe_govinfo(self, cite: str) -> Optional[tuple]:
        """GovInfo's scan, if it has one: its lasting link, "" where only the
        file answers, and the file."""
        urls = us_reports_scans.us_reports_govinfo_url(cite)
        if not urls:
            return None
        link, direct = urls
        if self._answers(link, "GovInfo link", pdf=True):
            return link, direct
        if self._answers(direct, "GovInfo direct PDF", pdf=True):
            return "", direct
        return None

    def _take_loc(self, cite: str, url: str) -> str:
        print(f"[resolve] using LOC US Reports PDF: {url}")
        return self._opinion_on_page(cite, url)

    def _take_govinfo(self, cite: str, found: tuple) -> str:
        link, direct = found
        print(f"[resolve] using GovInfo's scan: {link or direct}")
        # The link leads to the first opinion on the page, so where there is a
        # second it is the scans themselves that are chosen between.
        chosen = self._opinion_on_page(cite, direct)
        return link if link and chosen == direct else chosen

    def _opinion_on_page(self, cite: str, url: str) -> str:
        """The scan to open of those that begin on the page; the others are
        kept for the PDF menu when the case's name does not say which."""
        chosen, choices = us_reports_page_choice(cite, url, self.name)
        if choices:
            self.item["_case_law_pdf_choices"] = choices
        return chosen

    # -- static.case.law -------------------------------------------------------------

    def _page_cases(self) -> list:
        """The cases that begin on the case's page of the U.S. Reports, once
        there is no official scan of it.  That is nearly always a page of
        orders, printed a dozen to a page: 498 U.S. 807 grants certiorari in
        eleven cases.  static.case.law files each under its case's name."""
        if not self._us_cite:
            return []
        load_step("Checking static.case.law for other cases at "
                  f"{self._us_cite}…")
        return case_law_files.case_law_page_cases(self._us_cite)

    def _order_among(self, cases: list) -> Optional[str]:
        """The order meant: the named case's, or failing that the one in the
        case the citation was read in ("We granted certiorari, 498 U. S.
        807").  Where neither is on the page, any order's file shows the page
        itself, if there is nothing but orders on it."""
        item = self.item
        chosen = (match_page_opinion(cases, self.name)
                  or match_page_opinion(cases,
                                        str(item.get("_context_name") or "")))
        if chosen is not None and self._answers(
                chosen.url, "static.case.law order", pdf=True):
            print(f"[resolve] a page of orders; {chosen.name!r}'s is "
                  f"{chosen.url}")
            item["_order_name"] = chosen.name
            return chosen.url
        if (orders_only(cases) and not item.get("_ask_orders")
                and self._answers(cases[0].url,
                                  "static.case.law page of orders", pdf=True)):
            print(f"[resolve] a page of orders in {len(cases)} cases; "
                  "showing the page itself")
            item["_orders_page"] = True
            return cases[0].url
        print(f"[resolve] {len(cases)} cases begin on the page, and nothing "
              "says which")
        item["_page_mates"] = len(cases)
        item["_page_mate_opinions"] = cases
        return None

    def _case_law(self) -> Optional[str]:
        """static.case.law's scan of the case, in the report that settles
        which case it is before one of a page of several."""
        load_step("Checking static.case.law's scans of the reports…")
        choices = case_law_files.case_law_pdf_choices_for_cites(
            self.cites, expected_name=self.name)
        if not choices:
            return None
        self.item["_case_law_pdf_choices"] = choices
        url = settled_choice(choices).url
        print(f"[resolve] using static.case.law PDF: {url}")
        return url

    # -- CourtListener -----------------------------------------------------------------

    def _courtlistener(self) -> Optional[str]:
        """The copy CourtListener keeps, which is more to be relied on than
        the court's own address for it, wherever it is recorded."""
        item = self.item
        fuller = case_records.with_courtlisteners(self.client, item)
        if fuller is not item:
            item.update(fuller)
        url = self._stored(item.get("local_path") or item.get("localPath"),
                           "search result")
        if url:
            return url
        opinion = self._opinion_record()
        return (self._stored(opinion.get("local_path"), "opinion record")
                or self._court_copy(item, "search result")
                or self._court_copy(opinion, "opinion record")
                or self._cluster_scan())

    def _opinion_record(self) -> dict:
        if not self.item.get("id"):
            return {}
        load_step("Asking CourtListener for its stored copy…")
        try:
            return self.client.get_opinion(
                int(self.item["id"]), fields="local_path,download_url") or {}
        except Exception as exc:
            print(f"[resolve] direct opinion fetch failed: {exc}")
            return {}

    def _cluster_scan(self) -> Optional[str]:
        """The scan of one of the case's opinions; or the Harvard scan, which
        CourtListener keeps on the case and not on an opinion.  Pierson v.
        Post's is there alone: static.case.law has it as 3 Cai. 175, and
        CourtListener calls that "3 Cai. Cas."."""
        cluster_id = self.item.get("cluster_id") or self.item.get("id")
        if not cluster_id:
            return None
        load_step("Going through CourtListener's record of the case…")
        try:
            cluster = self.client.get_cluster(
                int(cluster_id), fields="filepath_pdf_harvard")
            for opinion in self.client.cluster_opinions(
                    int(cluster_id), "ordering_key,type,download_url,local_path"):
                url = (self._stored(opinion.get("local_path"), "sub-opinion")
                       or self._court_copy(opinion, "sub-opinion"))
                if url:
                    return url
            return self._stored(cluster.get("filepath_pdf_harvard"),
                                "Harvard scan")
        except Exception as exc:
            print(f"[resolve] cluster walk failed: {exc}")
            return None

    def _stored(self, path, where: str) -> Optional[str]:
        if not path:
            return None
        url = _STORAGE + str(path).lstrip("/")
        return url if self._answers(url, f"local_path ({where})") else None

    def _court_copy(self, record: dict, where: str) -> Optional[str]:
        url = record.get("download_url")
        if url and self._answers(url, f"download_url ({where})"):
            return url
        return None

    # -- the Supreme Court, last of all ---------------------------------------------------

    def _supreme_court(self) -> Optional[str]:
        """The PDF the Court released, for a decision too recent to be in any
        report; or whatever a better record of the case leads to."""
        load_step("Checking the Supreme Court's slip-opinion archive…")
        return (case_records.scotus_slip_pdf_url(self.item, self.cites)
                or self._by_a_fuller_record() or self._by_a_later_citation())

    def _by_a_fuller_record(self) -> Optional[str]:
        load_step("Looking the case up on CourtListener by name and date…")
        record = case_records.courtlistener_pdf_fallback_item(
            self.client, self.item, self.cites)
        if not record:
            return None
        record = dict(record)
        url = ScanFinder(self.client, record, self._opinions, self._scholar,
                         matched=True).find()
        if url:
            print("[resolve] using the PDF of CourtListener's record of the "
                  "case")
            self._learned(str(record.get("_us_reports_cite") or ""))
        return url

    def _by_a_later_citation(self) -> Optional[str]:
        """An older decision known by its "S. Ct." citation may have been
        given its U.S. one years after Scholar and CourtListener made their
        records.  Scholar's results give it, or later opinions citing it."""
        try:
            fetcher = self._scholar()
        except Exception as exc:
            print(f"[resolve] Google Scholar fallback unavailable: {exc}")
            fetcher = None
        load_step("Looking for a U.S. Reports citation in Google Scholar and "
                  "in later opinions…")
        cite = us_reports_cites.late_scotus_us_reports_cite(
            self.client, fetcher, self.item, self.cites)
        if not cite:
            return None
        print(f"[resolve] late U.S. Reports cite recovered: {cite}")
        self._learned(cite)
        return self._official(cite)

    # -- asking a site ------------------------------------------------------------------

    def _answers(self, url: str, label: str, pdf: bool = False) -> bool:
        """Whether there is a file at *url*.  ``pdf``: a web page will not do.
        GovInfo answers for a scan it does not have by going to a "page not
        found" that itself says 200, and taken for the scan that kept the
        reader from the Library of Congress's copy."""
        load_step(resolve_step_text(label, url))
        ours = is_courtlistener_url(url)
        # One already downloading, sent for as the case was opened, answers
        # sooner than a HEAD would.
        if not ours and shared_pdf_answer(url):
            print(f"[resolve] {label} is already downloaded: {url}")
            return True
        session = web_session.anon_session
        try:
            headers = dict(session.headers)
            if ours:
                session = self.client._session
                token = getattr(session, "headers", {}).get("Authorization")
                if token:
                    headers["Authorization"] = token
            answer = session.head(url, timeout=10, allow_redirects=True,
                                  headers=headers)
        except Exception as exc:
            print(f"[resolve] {label} check failed ({exc}): {url}")
            self._unanswered = True
            return False
        if answer.status_code != 200:
            print(f"[resolve] {label} returned {answer.status_code}: {url}")
            if answer.status_code == 429 or answer.status_code >= 500:
                self._unanswered = True
            return False
        kind = str((getattr(answer, "headers", None) or {}).get(
            "Content-Type") or "").lower()
        if pdf and "html" in kind:
            print(f"[resolve] {label} is a web page, not the scan: {url}")
            return False
        return True
