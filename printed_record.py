"""What a case is, by its citation, from what costs nothing to ask.

CourtListener limits how many requests an account may make, 125 a day for a
new one.  The Supreme Court's opinions are in the index this program carries,
and static.case.law, which has no limit, has a file for most other cases
printed before about 2019, with the name, the court, the date and the
parallel citations.  Only what neither can say for certain is CourtListener's
to answer: see :func:`case_records.cited_case_item`.
"""

from __future__ import annotations

import re
from typing import Optional

import case_law_files
import scotus_index
from case_matching import (
    is_the_named_case,
    match_tier,
    name_parties,
    names_a_consolidated_case,
)
from cite_forms import (
    ALL_CITES,
    CAP_SCOTUS_RE,
    NOISE_CITE_RE,
    official_series_cites,
    us_reports_cite,
)
from court_catalog import COURT_BLUEBOOK, court_id_named
from court_hints import SCOTUS_COURT_ID
from parallel_cites import parallel_cite
from search_ranking import courtlistener_opinion_preview

#: On a record: the citation it was found by here, CourtListener unasked.
FOUND_BY = "_printed_cite"

#: Reporters whose cases have no second citation to miss: the federal ones,
#: and the regional, for static.case.law files a case that a state's own
#: reports have there and not in the regional volume.
_ALONE_RE = re.compile(
    r"\d+ (?:F\.(?:2d|3d|4th)?|F\. ?Supp\.(?: ?[23]d)?|F\. ?App.?x|F\. ?Cas\."
    r"|F\.R\.D\.|B\.R\.|Fed\. ?Cl\.|M\.J\.|T\.C\."
    r"|(?:A|P|So|[NS]\. ?[EW])\. ?(?:[23]d)?) \d+")
_DAY_RE = re.compile(r"\d{4}-\d{2}-\d{2}")


def printed_record(cite: str, name: str = "", year: str = "",
                   partly: bool = False) -> Optional[dict]:
    """A search-result-shaped record of the case that begins at *cite*, or
    None where it is not certain which that is: several begin on the page,
    none does, the case there is not called *name* or was not decided in
    *year*, or the reporter's name could mean another.  A worker thread's.

    A case that static.case.law cites to a state's own reports alone may well
    have a second citation, as Palsgraf, 248 N.Y. 339, has 162 N.E. 99: that is None too,
    for CourtListener to say, unless *partly* will do."""
    cite = re.sub(r"<[^>]+>", "", cite or "").split("@", 1)[0].strip()
    name = re.sub(r"<[^>]+>", "", name or "").strip()
    year = str(year or "").strip()[:4]
    if not cite:
        return None
    try:
        record = _supreme_courts(cite, name)
        if record is None:
            other = parallel_cite(cite)
            record = _case_laws(other or cite, name)
            if record is not None and other:
                record["citation"].append(cite)
    except Exception as exc:
        print(f"[printed] looking up {cite!r} failed: {exc}")
        return None
    if record is None or not _decided_in(record, year):
        return None
    if len(record["citation"]) < 2 and not _ALONE_RE.fullmatch(
            record["citation"][0]):
        if not partly:
            return None
    else:
        record[ALL_CITES] = True
    record[FOUND_BY] = cite
    return record


def printed_preview(item: dict, limit: int = 300) -> str:
    """The opening paragraph of the opinion a search result, *item*, is of,
    as static.case.law has it; "" where it is not certain that it has the
    case.  A worker thread's."""
    name = str(item.get("caseName") or item.get("case_name") or "")
    year = str(item.get("dateFiled") or item.get("date_filed") or "")[:4]
    cites = item.get("citation") or []
    for cite in cites if isinstance(cites, list) else [cites]:
        cite = re.sub(r"<[^>]+>", "", str(cite)).strip()
        if not name or NOISE_CITE_RE.search(cite):
            continue
        record = printed_record(cite, name, year, partly=True)
        if record is None:
            continue
        found = case_law_files.case_law_text_for_cite(
            cite, record["caseName"])
        for part in found.parts if found is not None else ():
            if part.kind == "header":
                continue
            preview = courtlistener_opinion_preview("\n\n".join(
                "".join(s.text for s in block.spans if not s.pagenum)
                for block in part.blocks
                if block.kind not in ("center", "heading")), limit)
            if preview:
                return preview
    return ""


def _supreme_courts(cite: str, name: str) -> Optional[dict]:
    """An opinion in the index of the Supreme Court's, or by its name a
    writing on an order."""
    early = us_reports_cite(cite)
    if early and not name:
        return None             # "1 Cranch" is the D.C. Circuit's too
    case = scotus_index.opinion_at(early or cite) or scotus_index.case_at(
        early or cite, name)
    if case is None or not case.dated_to_the_day or not _is_named(
            name, case.name, case.caption):
        return None
    return {
        "caseName": case.name,
        "case_name": case.name,
        "case_name_full": case.caption or case.name,
        "citation": list(dict.fromkeys(filter(None, (
            case.cite, *case.cites, case.nominative)))),
        "dateFiled": case.date,
        "court_id": SCOTUS_COURT_ID,
        "docketNumber": case.docket,
    }


def _case_laws(cite: str, name: str) -> Optional[dict]:
    """A case in static.case.law's volumes."""
    if official_series_cites(cite) or case_law_files.names_two_books(cite):
        return None
    # The volume's own list says how many cases begin at the citation.
    begun = case_law_files.case_law_page_cases(cite)
    if len(begun) != 1:
        return None
    data = case_law_files.case_law_metadata(cite)
    if not isinstance(data, dict):
        return None
    cites = [re.sub(r"\s+", " ", str(row.get("cite") or "")).strip()
             for row in data.get("citations") or [] if isinstance(row, dict)]
    key = case_law_files.case_law_cite_key
    if key(cite) not in map(key, cites):
        return None
    short, full = (re.sub(r"\s+", " ", str(data.get(field) or "")).strip()
                   for field in ("name_abbreviation", "name"))
    # The earliest reports are dated by the month a term began, and by its
    # year, which is not always the decision's.
    date = str(data.get("decision_date") or "")
    if not (short or full) or not _DAY_RE.fullmatch(date) or not _is_named(
            name, short, full):
        return None
    record = {
        "caseName": short or full,
        "case_name": short,
        "case_name_full": full,
        "citation": [c for c in cites if c],
        "dateFiled": date,
    }
    court = data.get("court")
    label = str(court.get("name_abbreviation") or "") if isinstance(
        court, dict) else ""
    named = court_id_named(label)
    if CAP_SCOTUS_RE.match(label):
        record["court_id"] = SCOTUS_COURT_ID
    elif named in COURT_BLUEBOOK:
        record["court_id"] = named
    return record


def _is_named(name: str, short: str, full: str) -> bool:
    """Whether a case called *short*, or *full* in the report, answers to
    *name* — any does where there is none.  Stricter than CourtListener's
    own answers are taken: what is refused here is asked there."""
    if not name:
        return True
    if len(name_parties(name)) == 2:
        return any(held and (is_the_named_case(name, held)
                             or is_the_named_case(held, name))
                   for held in (short, full)) or bool(
                       full and names_a_consolidated_case(name, full))
    return any(held and max(match_tier(name, held),
                            match_tier(held, name)) >= 1
               for held in (short, full))


def _decided_in(record: dict, year: str) -> bool:
    """Whether *record*'s case was decided in *year*, or within one of it: a
    report may go by the day of the argument, or of the rehearing."""
    decided = str(record.get("dateFiled") or "")[:4]
    if not (year.isdigit() and decided.isdigit()):
        return True
    return abs(int(year) - int(decided)) <= 1
