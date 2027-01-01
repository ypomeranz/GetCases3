"""A case's text from anywhere but Google Scholar, and the year of a case
whose own page prints none.

static.case.law is asked first, for the text of the very pages a scan shows,
then CourtListener; a slip opinion's text can be read off its own PDF.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Optional

import case_law_files
import case_text
import slip_opinion
import us_reports_scans
from case_law_files import (
    CAP_VENDOR_REPORTER_RE,
    case_law_json_url,
    case_law_named_url,
    case_law_pdf_for_json_url,
    CaseLawTextRecord,
    cites_led_by,
    static_case_law_url,
)
from case_search import cl_item_for_citation
from case_text import assemble_case_text
from cite_forms import (
    cluster_citations_to_strings,
    NOISE_CITE_RE,
    NONSTANDARD_CITE_RE,
    normalized_us_cite,
    US_CITE_RE,
)
from parallel_cites import parallel_cite
from pdf_fetch import shared_pdf_bytes
from pdf_text import extract_pdf_text_and_style
from scan_names import case_law_reporter_cite, scan_printed_cite
from scholar_caption import scholar_caption_name
from typed_citations import parse_citation_line
from us_reports_scans import LOC_PREFERRED_MAX


#: How many of a case's parallel citations to try on static.case.law before
#: giving up.  A cluster can carry a dozen (regional reporter, vendor series,
#: annotation services); the ones that matter are always near the front.
CASE_LAW_TEXT_CITE_TRIES = 6

#: The Caselaw Access Project scanned the reporters through the volumes
#: published in 2018 and stopped.  A decision handed down after that is not
#: there under any reporter, so a text lookup for one is a round trip spent
#: to be told 404 — the year is worth a look first.  Deliberately a year
#: past the last volume: a reporter's own publication year can lag the
#: decisions it prints.
CASE_LAW_LAST_YEAR = 2019


def case_law_may_hold(date_or_year) -> bool:
    """Whether static.case.law can hold a decision of this date at all.

    A missing or unreadable date answers yes: the lookup is only skipped on
    positive evidence that the decision post-dates CAP's scans.
    """
    m = re.match(r"\s*(\d{4})", str(date_or_year or ""))
    return not m or int(m.group(1)) <= CASE_LAW_LAST_YEAR


@dataclass(frozen=True)
class CasePdfTextSource:
    """A text representation discovered for a PDF-first case."""
    kind: str
    button_label: str
    source_label: str
    source_url: str
    text: str
    item: dict
    parts: list
    blocks: list
    case_law_record: "Optional[CaseLawTextRecord]" = None


def case_law_source_from_record(
    record: "CaseLawTextRecord",
) -> "CasePdfTextSource":
    """Wrap a parsed CAP record as the text source a viewer renders.

    The reporter the text was actually read from leads the item's citation
    list.  The PDF resolver walks that list in order and stops at the first
    reporter it finds a scan of, so this is what keeps a window's scan and its
    text the same printing of the case rather than two parallel reporters'.
    """
    item = dict(record.item)
    item["citation"] = cites_led_by(
        item.get("citation") or [],
        case_law_reporter_cite(case_law_pdf_for_json_url(record.json_url)),
    )
    return CasePdfTextSource(
        # Under a PDF there is only one text to switch to, so the button says
        # "Text"; source_label still names where the text came from.
        "case_law", "Text", "static.case.law",
        record.json_url, record.text, item,
        list(record.parts), list(record.blocks), record,
    )


def item_case_law_key(item: dict) -> "tuple[list[str], str, str]":
    """``(cites, case name, decision date)`` — what a search result gives
    :func:`case_law_text_source` to look the case up on static.case.law by."""
    item = item or {}
    return (
        cluster_citations_to_strings(item.get("citation") or []),
        re.sub(r"<[^>]+>", "", str(
            item.get("caseName") or item.get("case_name") or "")).strip(),
        str(item.get("dateFiled") or item.get("date_filed") or ""),
    )


def case_law_text_source(
    cites, name: str = "", date: str = "", prefer: str = "",
) -> "Optional[CasePdfTextSource]":
    """static.case.law's text of a case, found by its reporter citations.

    What the app reads when Google Scholar has no copy: the Caselaw Access
    Project's own text of the printed report, rendered from the HTML CAP
    publishes beside each case — head matter, separate writings, footnotes,
    and the reporter's own page breaks — so the text on screen is the pages
    the citation names rather than a differently-paginated transcription.

    A case commonly carries three or four parallel citations, and CAP scanned
    each reporter separately: every one of them is a different set of pages
    for the same opinion.  Which one is wanted is therefore not a matter of
    taste.  ``prefer`` is the citation whose pages the reader already has in
    front of them — the reporter the scan on screen prints — and it leads,
    whatever series it belongs to; without one, an official reporter leads
    the vendor series (S. Ct., L. Ed.), which is the same reporter the PDF
    resolver would reach for.  ``None`` when CAP holds none of the citations —
    the caller then falls back to CourtListener exactly as it did before
    asking.

    ``date`` is the decision date where it is known, which spares a decision
    too recent for CAP's scans the round trip (see :func:`case_law_may_hold`).
    """
    if not case_law_may_hold(date):
        return None
    preferred: list[str] = []
    official: list[str] = []
    vendor: list[str] = []
    seen: set[str] = set()
    prefer_key = re.sub(r"\s+", "", re.sub(
        r"<[^>]+>", "", str(prefer or ""))).lower()
    for raw in list(cites) + [prefer]:
        for cite in (
            re.sub(r"\s+", " ", re.sub(r"<[^>]+>", "", str(raw or ""))).strip(),
            *case_law_files.official_series_for(str(raw or ""), name, str(date or "")[:4]),
        ):
            key = re.sub(r"\s+", "", cite).lower()
            if not cite or key in seen:
                continue
            if (NOISE_CITE_RE.search(cite)
                    or NONSTANDARD_CITE_RE.search(cite)
                    or not case_law_json_url(cite)):
                continue
            seen.add(key)
            bucket = (
                preferred if key == prefer_key
                else vendor if CAP_VENDOR_REPORTER_RE.search(cite)
                else official
            )
            bucket.append(cite)
    for cite in (preferred + official + vendor)[:CASE_LAW_TEXT_CITE_TRIES]:
        try:
            record = case_law_files.case_law_text_for_cite(cite, name)
        except Exception as exc:
            print(f"[case.law-text] lookup failed for {cite!r}: {exc}")
            continue
        if record is not None and record.text.strip():
            print(f"[case.law-text] using static.case.law for {cite!r}")
            source = case_law_source_from_record(record)
            # Its record does not know of the reporter it did not scan.
            source.item["citation"] += [
                c for c in plain_cites(cites) if parallel_cite(c) == cite
                and c not in source.item["citation"]]
            return source
    return None


def case_law_text_for_scan(
    pdf_url: str, cites, name: str = "", date: str = "",
) -> "Optional[CasePdfTextSource]":
    """CAP's text of the pages a scan on screen actually prints.

    Text shown beside a scan has to be the *same* document, not another
    printing of the same case: a state opinion sits in an official reporter
    and a regional one, a Supreme Court opinion in three, and CAP scanned
    each separately, so the star pagination of the wrong one names pages the
    reader is not looking at and every pin cite taken from it would be wrong.

    So the scan itself decides, and it decides alone: a static.case.law scan
    is answered from its own file — same volume, same page, same numbered
    opinion — and any other scan only from CAP's copy of the reporter it
    prints.  Where CAP has not got that reporter the answer is ``None`` and
    CourtListener takes the question, because a parallel printing's pages
    would not be these pages.  ``None`` too for a scan that names no reporter
    at all — a slip opinion, CourtListener's own stored copy.

    With no scan on screen (``pdf_url`` empty) there is nothing to match, and
    the ordinary preference among the case's citations applies.
    """
    record = case_law_files.case_law_text_for_pdf_url(pdf_url)
    if record is not None and record.text.strip():
        print(f"[case.law-text] using the scan's own file: {record.json_url}")
        return case_law_source_from_record(record)
    if not pdf_url:
        return case_law_text_source(cites, name, date)
    printed = scan_printed_cite(pdf_url, cites)
    if not printed:
        return None
    return case_law_text_source([printed], name, date, prefer=printed)


def courtlistener_text_source(
    client, cites, name: str = "", *, item: "Optional[dict]" = None,
    defaults: "Optional[dict]" = None,
    case_law_record: "Optional[CaseLawTextRecord]" = None,
) -> "Optional[CasePdfTextSource]":
    """The CourtListener text of a case whose scan is already on screen.

    The one route to that text, wherever a PDF-first view needs it: a CAP
    reporter scan looking for something to show behind its T button, and a
    case opened as its scan from a CourtListener search result — or followed
    to as a citation — that Google Scholar turns out to have no copy of.

    ``item`` is a cluster already in hand (the search result the scan was
    opened from), which skips the lookup; otherwise ``cites`` are resolved in
    order until one of them names a cluster.  ``defaults`` fill metadata a
    sparse cluster lacks — CAP often has the better reporter data, and the
    window title is built from what this returns.

    ``None`` when there is no client, when nothing bears any of the citations,
    or when the cluster carries no text: the caller then falls back to
    whatever else it has, exactly as it did before asking.
    """
    if client is None:
        return None
    try:
        target = dict(item) if item else None
        if not (target and (target.get("cluster_id") or target.get("id"))):
            target = None
            for cite in cites:
                if not str(cite or "").strip():
                    continue
                found = cl_item_for_citation(client, cite, name=name)
                if found:
                    target = dict(found)
                    break
        if not target:
            return None
        for key, value in (defaults or {}).items():
            target.setdefault(key, value)
        parts, blocks, plain, _cluster = case_text.assemble_case_parts(client, target)
        text = plain or assemble_case_text(client, target)
        if not (text or "").strip():
            return None
        source_url = str(
            target.get("absolute_url")
            or target.get("cluster_absolute_url") or ""
        ).strip()
        if source_url.startswith("/"):
            source_url = "https://www.courtlistener.com" + source_url
        return CasePdfTextSource(
            # Under a PDF there is only one text to switch to, so the button
            # says "Text" and leaves the bar its room; source_label still
            # names where it came from.
            "courtlistener", "Text",
            "CourtListener", source_url, text, target,
            parts or [], blocks or [], case_law_record,
        )
    except Exception as exc:
        print(f"[pdf-text] CourtListener discovery failed: {exc}")
        return None


# The Court's own file of one writing, in its Term's folder:
# supremecourt.gov/opinions/25pdf/24-43_2b35.pdf — a slip opinion, or the
# separate writings on an order.  Not a preliminary print's orders section
# (opinions/preliminaryprint/…), a volume's worth of orders in one file.
SLIP_PDF_URL_RE = re.compile(r"supremecourt\.gov/opinions/\d{2}pdf/",
                              re.IGNORECASE)


def slip_text_source(data: bytes, url: str,
                     item: "Optional[dict]" = None,
                     ) -> "Optional[CasePdfTextSource]":
    """A Supreme Court slip opinion's text read off its own pages: the running
    heads, page numbers and divider rules taken out and the paragraphs put
    back together (:func:`slip_opinion.to_clean_text`), as the slip-opinion
    viewer's Show as Text has always done.  The T button's last resort, for
    a writing too new for Google Scholar or CourtListener to have.  ``item``
    names the case.  None for any other PDF, or one with no text layer."""
    if not (data and SLIP_PDF_URL_RE.search(url or "")):
        return None
    try:
        pages, _italics = extract_pdf_text_and_style(data)
        text = slip_opinion.to_clean_text(pages) if pages else ""
    except Exception as exc:
        print(f"[cite-pdf] reading the slip opinion's own text failed: {exc}")
        return None
    if not text.strip():
        return None
    return CasePdfTextSource(
        # Under a PDF there is only one text to switch to, so the button says
        # "Text"; source_label names where it came from.
        "slip", "Text", "supremecourt.gov", url.partition("#")[0], text,
        dict(item or {}), [], [],
    )


def scholar_decision_year(fetcher, cites, name: str = "",
                          scholar_url: str = "") -> str:
    """The year Google Scholar's results give the case (see
    GoogleScholarFetcher.decision_year), trying its first two citations.
    Worker thread; "" when Scholar gives none."""
    if fetcher is None or not hasattr(fetcher, "decision_year"):
        return ""
    for cite in plain_cites(cites)[:2]:
        try:
            year = fetcher.decision_year(cite, case_name=name,
                                         case_url=scholar_url)
        except Exception as exc:
            print(f"[year] Google Scholar lookup for {cite!r} failed: {exc}")
            continue
        if year:
            return year
    return ""


def case_law_decision_year(cites, full_date: bool = False) -> str:
    """The year of the Caselaw Access Project's decision date for the case
    at any of *cites* (its first four).  With *full_date*, only a date given
    to the day: for the early U.S. Reports CAP gives the month the case's
    term opened — "1876-10" for McCready v. Virginia, 94 U.S. 391, decided
    April 30, 1877 — the term's year, not the decision's.  Worker thread;
    "" when CAP has none."""
    for cite in plain_cites(cites)[:4]:
        cap = case_law_files.case_law_metadata(cite)
        decided = str((cap or {}).get("decision_date") or "")
        if full_date and not re.fullmatch(r"\d{4}-\d{2}-\d{2}", decided):
            continue
        if len(decided) >= 4 and decided[:4].isdigit():
            return decided[:4]
    return ""


def plain_cites(cites) -> list[str]:
    """*cites* without markup, blanks or repeats, in order."""
    plain = (re.sub(r"<[^>]+>", "", str(c or "")).strip() for c in cites or ())
    return list(dict.fromkeys(c for c in plain if c))


def cl_court_and_year(client, cite: str, item: dict,
                      name: str = "", exact_year: bool = False
                      ) -> tuple[str, str]:
    """(court_id, year) for the case from CourtListener — the cluster's
    date and its docket's court — locating the cluster by id or, failing
    that, by the reporter citation (disambiguated by ``name`` when the
    citation is ambiguous, e.g. "1 Cranch 299").  With ``exact_year``,
    a date CourtListener marks approximate gives no year: it may be the
    term's (see decision_year).  *item* is given the docket's number and the
    day, where it has none: what some states cite a case by (see
    docket_numbered)."""
    cluster_id = item.get("cluster_id") or item.get("id")
    if not cluster_id:
        t = cl_item_for_citation(client, cite, name=name)
        cluster_id = (t or {}).get("cluster_id")
    if not cluster_id:
        return "", ""
    cl = client.get_cluster(int(cluster_id),
                            fields="date_filed,date_filed_is_approximate,"
                                   "docket")
    year = (cl.get("date_filed") or "")[:4]
    if year and not (item.get("dateFiled") or item.get("date_filed")
                     or cl.get("date_filed_is_approximate")):
        item["dateFiled"] = cl["date_filed"]
    if exact_year and cl.get("date_filed_is_approximate"):
        year = ""
    court_id = ""
    docket_url = cl.get("docket")
    if docket_url:
        try:
            docket = client._get_url(
                docket_url, {"fields": "court_id,docket_number"})
            court_id = docket.get("court_id") or ""
            if docket.get("docket_number") and not (
                    item.get("docketNumber") or item.get("docket_number")):
                item["docketNumber"] = docket["docket_number"]
        except Exception as exc:
            print(f"[bb-enrich] docket lookup failed: {exc}")
    return court_id, year


def fallback_decision_year(cites, name: str = "", scholar_url: str = "",
                           fetcher=None, client=None,
                           item: "Optional[dict]" = None) -> str:
    """The year a case was decided, from outside its opinion — for one whose
    own page prints none, as the early U.S. Reports do ("71 U.S. 2 (____)"
    is Ex parte Milligan, 1866).  Google Scholar's results first, the byline
    of the very result the text came from; then CourtListener's cluster;
    then the Caselaw Access Project.  Worker thread; "" when none of them
    knows."""
    year = scholar_decision_year(fetcher, cites, name, scholar_url)
    plain = plain_cites(cites)
    if not year and client is not None and plain:
        try:
            _court, year = cl_court_and_year(
                client, plain[0], dict(item or {}), name=name)
        except Exception as exc:
            print(f"[year] CourtListener lookup failed: {exc}")
            year = ""
    return year or case_law_decision_year(plain)


def cl_text_record(source: "CasePdfTextSource") -> dict:
    """The pieces a Bluebook name is made of, read off CourtListener's text.

    The same shape :func:`opinion_db.extract_record` reads off a Google
    Scholar page, so a window named from one is named from the other without
    knowing which it got: caption, parallel citations, court and decision
    date.  The opinion's own printed caption wins over the docket caption the
    cluster carries — the reports print "Manuel v. City of Joliet" where the
    court filed "Manuel v. City of Joliet, Illinois".
    """
    item = dict(source.item or {})
    name = re.sub(
        r"<[^>]+>", "",
        str(item.get("caseName") or item.get("case_name") or ""),
    ).strip()
    try:
        caption = scholar_caption_name(list(source.blocks or ()))
    except Exception as exc:
        print(f"[cite-pdf] reading the CourtListener caption failed: {exc}")
        caption = ""
    date_filed = str(item.get("dateFiled") or item.get("date_filed") or "")
    return {
        "name": caption or name,
        "cites": cluster_citations_to_strings(item.get("citation") or []),
        "date_filed": date_filed,
        "year": date_filed[:4],
        "court": str(item.get("court_id") or item.get("court") or ""),
    }


def case_pdf_text_source(
    pdf_url: str, title: str, client=None,
) -> "Optional[CasePdfTextSource]":
    """The text behind a scan: static.case.law's, then CourtListener's.

    A CAP scan is answered from the file this exact numbered PDF was made
    from, so its text is the text on the pages the reader is looking at, page
    break for page break — which is what makes the T button a second view of
    the *same* document rather than another copy of the same case.  A U.S.
    Reports scan is answered from CAP's copy of that volume, which prints the
    same pages.  CourtListener answers for a scan whose CAP file will not
    parse, for one whose reporter CAP never held, and for one that names no
    reporter at all.
    """
    parsed = parse_citation_line(title or "")
    fallback_cite = parsed[1] if parsed else ""
    fallback_name = parsed[0] if parsed else ""
    record = case_law_files.case_law_text_for_pdf_url(pdf_url, fallback_cite)
    if record is not None:
        name = str(record.item.get("caseName") or "").strip() or fallback_name
        cites = cluster_citations_to_strings(record.item.get("citation", []))
        if record.parts:
            return case_law_source_from_record(record)
    else:
        name = fallback_name
        cites = [fallback_cite] if fallback_cite else []
        # Not a CAP scan, but the pages still belong to some reporter — a
        # U.S. Reports volume — and CAP may hold that same volume.
        scan_source = case_law_text_for_scan(pdf_url, cites, name)
        if scan_source is not None:
            return scan_source

    source = courtlistener_text_source(
        client, cites, name,
        # CAP often has better reporter metadata than a sparse CL search
        # result.  Preserve it as a fallback for the title.
        defaults=(
            {
                "caseName": record.item.get("caseName", ""),
                "citation": record.item.get("citation", []),
                "dateFiled": record.item.get("dateFiled", ""),
                "court": record.item.get("court", ""),
                "court_id": record.item.get("court_id", ""),
            }
            if record is not None else None
        ),
        case_law_record=record,
    )
    if source is not None:
        return source

    if record is None:
        return None
    return case_law_source_from_record(record)


def scan_urls_for_cite(cite: str, name: str = "",
                       year: str = "") -> list:
    """The scans *cite* names on its face, the one that would be taken
    first: the Library of Congress's copy of a U.S. Reports page through
    LOC_PREFERRED_MAX and GovInfo's after (its stable link, then the file
    itself), and for any other reporter static.case.law's.  May ask
    static.case.law which file a citation is (worker thread)."""
    us = next((u for u in map(normalized_us_cite,
                              (cite, *case_law_files.official_series_for(cite, name, year)))
               if u), "")
    if us:
        m = US_CITE_RE.search(us)
        loc = (us_reports_scans.us_reports_loc_url(us)
               if m and int(m.group(1)) <= LOC_PREFERRED_MAX else None)
        return [loc] if loc else list(us_reports_scans.us_reports_govinfo_url(us) or ())
    cite = parallel_cite(cite) or cite
    url = static_case_law_url(cite)
    if url:
        url = case_law_named_url(cite, case_law_files.case_law_listed_url(cite, url), name)
    return [url] if url else []


def download_scan_ahead(cite: str, name: str = "", year: str = "",
                        client=None, stop=None) -> str:
    """Download the scan *cite* names (see scan_urls_for_cite) before
    anyone asks for it — shared, and kept (see shared_pdf_bytes) — and say
    which it was ("" when none).  *stop()* says to give up between tries
    (worker thread)."""
    try:
        urls = scan_urls_for_cite(cite, name, year)
    except Exception as exc:
        print(f"[scan-ahead] which scan {cite!r} names: {exc}")
        return ""
    for url in urls:
        if stop is not None and stop():
            return ""
        try:
            if url and shared_pdf_bytes(url, client=client, probe=True):
                return url
        except Exception as exc:
            print(f"[scan-ahead] downloading {url} failed: {exc}")
    return ""


def decided_before_1900(year: str, cites=()) -> bool:
    """Whether a case was decided before 1900: by its *year* where that is
    known, else by a U.S. Reports volume among *cites* (175 U.S. reaches into
    January 1900, so it and every later volume are no proof)."""
    year = str(year or "").strip()[:4]
    if year.isdigit():
        return int(year) < 1900
    for cite in cites or ():
        m = US_CITE_RE.search(normalized_us_cite(str(cite or "")) or "")
        if m and int(m.group(1)) < 175:
            return True
    return False
