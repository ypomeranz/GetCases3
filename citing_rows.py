"""How a citing case is listed, whoever draws the list: the desktop's side
panel (citing_view) or the phones' own (mobile_citing).  What there is to list
comes from citing_cases."""

from __future__ import annotations

import re
from typing import Callable, NamedTuple, Optional

import citing_cases
import opinion_db
from bluebook_names import normal_case_caption
from case_matching import NAME_MATCH_MIN, name_match_score
from cite_forms import decision_date_paren, pick_citation
from court_catalog import COURT_BLUEBOOK, court_as_of
from court_hints import (
    scholar_byline_trial_court,
    scholar_source_segments,
    scholar_source_to_court_id,
    scholar_source_year,
)
from scholar_cases import scholar_source_cite

_SOURCES = {citing_cases.SCHOLAR: "Google Scholar",
            citing_cases.COURTLISTENER: "CourtListener"}


class Row(NamedTuple):
    """A citing case as it is listed."""

    name: str
    #: Its citation, court and date.
    where: str
    #: Scholar's bars, 0 to 3, for how much it discusses the case cited.
    depth: int
    #: What the bars mean, and what else there is to say of it.
    note: str
    #: The passage citing the case: ``(words, whether they name it)``.
    passage: list
    #: Opens it, or None where there is nothing to open it by.
    open: Optional[Callable[[], None]] = None
    #: What it says became of the case cited, if that: "Says it was
    #: overruled".
    warning: str = ""


def counted(page) -> str:
    """Where the list is from and how many cases it holds."""
    source = _SOURCES.get(page.source, "")
    if not (source and page.cases and page.total):
        return source
    many = f"{page.total:,} citing case" + ("" if page.total == 1 else "s")
    return f"{source} · " + (f"about {many}" if page.total_estimated
                             else many)


def heading(page) -> str:
    """The same, with which of them are on show, and in what order."""
    if not (_SOURCES.get(page.source) and page.cases):
        return counted(page)
    first = page.index * citing_cases.PAGE_SIZE + 1
    parts = [counted(page), f"{first}–{first + len(page.cases) - 1}"]
    if page.newest_first:
        parts.append("newest first")
    return " · ".join(parts)


def none_found(page, filters) -> str:
    """Why *page* has no cases on it."""
    if page.source == citing_cases.SCHOLAR and filters.courts:
        import google_scholar
        if google_scholar.scholar_jurisdiction_value(filters.courts) is None:
            return "Google Scholar does not carry the courts chosen."
    if page.index > 0:
        return "No more citing cases."
    if filters.year_from or filters.year_to or filters.courts:
        return "No citing cases in the years or courts chosen."
    return "No citing cases found."


def scholar_ids(url: str, db, name: str, cites: list[str]) -> list[str]:
    """The ids Scholar may list a case's citing cases under: that of the
    opinion open at *url*, then those the opinion database *db* holds for the
    case — the one stored at its citation that answers to its *name* (or, with
    no name to go on, the only one stored there)."""
    own = opinion_db.scholar_id_from_url(url or "")
    ids = [own] if own else []
    if db is None:
        return ids
    for cite in cites[:3]:
        try:
            hits = db.find(cite)
        except Exception as exc:
            print(f"[citing] looking for {cite} in the saved opinions: {exc}")
            continue
        for hit in hits:
            sid = str(hit.get("scholar_id") or "")
            if not sid or sid in ids:
                continue
            if (len(hits) == 1 and not name) or (
                    name and name_match_score(name, str(hit.get("name") or ""))
                    >= NAME_MATCH_MIN):
                ids.append(sid)
    return ids


def scholar_row(case) -> Row:
    """A case on Scholar's list."""
    source = case.source or ""
    court_id = scholar_source_to_court_id(source)
    segments = scholar_source_segments(source)
    byline = re.sub(r",?\s*(1[6-9]\d{2}|20\d{2})\s*$", "",
                    segments[-1]).strip() if segments else ""
    if court_id == "scotus":
        court = "Supreme Court"
    else:
        court = (COURT_BLUEBOOK.get(court_id or "", "")
                 or scholar_byline_trial_court(byline) or byline)
        court = court_as_of(court, scholar_source_year(source))
    notes = []
    if case.depth:
        notes.append(re.sub(r"\bcited case\b", "it",
                            case.depth_label or "Discusses it"))
    if case.cited_by:
        notes.append(f"Cited by {case.cited_by:,}")
    return Row(
        # Scholar prints some captions in capitals ("FUND TEXAS CHOICE v.
        # DESKI"); the list reads them in ordinary case.
        normal_case_caption(case.title) or case.title,
        " · ".join(p for p in (scholar_source_cite(source), court,
                               scholar_source_year(source)) if p),
        case.depth, " · ".join(notes), case.passage)


def cl_row(result: dict, opinion_ids) -> Row:
    """One of CourtListener's search results."""
    clean = citing_cases.clean_text
    name = clean(result.get("caseName") or result.get("caseNameFull"))
    name = normal_case_caption(name) or name or "(untitled)"
    cites = [clean(c) for c in result.get("citation") or []]
    court_id = str(result.get("court_id") or "").strip().lower()
    court = ("Supreme Court" if court_id == "scotus"
             else clean(result.get("court_citation_string"))
             or COURT_BLUEBOOK.get(court_id, "")
             or clean(result.get("court")))
    court = court_as_of(court, str(result.get("dateFiled") or ""))
    date = (decision_date_paren({"dateFiled": result.get("dateFiled")}, [])
            or str(result.get("dateFiled") or "")[:4])
    passage, writing = citing_cases.cl_passage(result, opinion_ids)
    return Row(
        name,
        " · ".join(p for p in (pick_citation([c for c in cites if c]),
                               court, date) if p),
        0, f"In a {writing}" if writing else "", passage)


def cause_cite(cited: str) -> str:
    """The volume and page of the case that overruled this one, as it is
    *cited*; "" where they cannot be told."""
    m = re.search(r"\d+ [A-Z][\w.'’ ]*? \d+(?!\w)", cited)
    return m[0] if m else ""


__all__ = ["Row", "cause_cite", "cl_row", "counted", "heading", "none_found",
           "scholar_ids", "scholar_row"]
