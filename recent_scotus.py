"""The Supreme Court's recent cases, by the day they were decided.

The app's index has a case under the page of the U.S. Reports the Court gives
it.  Others are years behind: Google Scholar has the cases since volume 600
under their S. Ct. pages alone, and under no number the newest; CourtListener
has no citation at all for the writings on orders, nor for the opinions of the
last Term or so.  Asked for "606 U.S. 1126", neither knows Noem v. Vasquez
Perdomo, which both have.

What all three do have is the name and the day.  Two writings in one case are
of different days, and the index gives the day, so a page is the case's when
it is so named and prints that day.
"""

from __future__ import annotations

import re
from typing import Optional

import scotus_index
from case_matching import is_the_named_case
from court_hints import (
    SCOTUS_COURT_ID,
    scholar_source_to_court_id,
    scholar_source_year,
)

#: The first year whose cases may be missing by their U.S. citations.
_FROM_YEAR = "2013"
#: The last volume whose page numbers Google Scholar has for the Court's
#: opinions.  It has none for the writings on orders since volume 591.
_SCHOLAR_THROUGH = 600
_WRITINGS_THROUGH = 591

_DOCKET_RE = re.compile(
    r"\b(?:\d{1,3}[-‐-―−]\d{1,5}|\d{1,3}[A-Z]\d{1,5})\b", re.IGNORECASE)


def docket_tokens(value) -> "set[str]":
    """The Court's docket numbers in *value*: "No. 25–332" gives 25-332."""
    return {re.sub(r"[‐-―−]", "-", m.group(0)).upper()
            for m in _DOCKET_RE.finditer(str(value or ""))}


def case_cited(cite: str, name: str = "") -> "Optional[scotus_index.Case]":
    """The recent case the index has at *cite*, with the day it was decided;
    None for an older one, or where it is not certain which is meant."""
    case = scotus_index.case_at(cite, name)
    if case is None or not case.dated_to_the_day or case.year < _FROM_YEAR:
        return None
    return case


def scholar_lacks_page(case: "scotus_index.Case") -> bool:
    """Whether Google Scholar is known not to have *case* by its page of the
    U.S. Reports."""
    return case.vol > (_SCHOLAR_THROUGH if case.kind == scotus_index.OPINION
                       else _WRITINGS_THROUGH)


def is_us_page(cite: str) -> bool:
    return bool(re.match(r"\s*\d+\s+U\.?\s*S\.?\s+\d", cite or ""))


def spoken_name(case: "scotus_index.Case") -> str:
    """*case*'s name with its words whole where they are known, to search
    by: "National Institutes of Health", not "Nat'l Insts. of Health"."""
    return case.caption or case.name


def is_called(case: "scotus_index.Case", name: str) -> bool:
    """Whether *name* is a name of *case*, which its day already points to."""
    letters = re.sub(r"\W", "", scotus_index.fold(name or ""))
    if not letters:
        return False
    return any(
        letters == re.sub(r"\W", "", scotus_index.fold(own))
        or is_the_named_case(own, name) or is_the_named_case(name, own)
        for own in (case.name, case.caption) if own)


def is_page_of(case: "scotus_index.Case", url: str, html: str) -> bool:
    """Whether Google Scholar's page is *case*: it prints the day, and the
    docket number or the name."""
    import opinion_db

    record = opinion_db.extract_record(url, html) or {}
    return str(record.get("date_filed") or "")[:10] == case.date and bool(
        docket_tokens(case.docket)
        & docket_tokens(" ".join(record.get("dockets") or []))
        or is_called(case, str(record.get("name") or "")))


def may_list(case: "scotus_index.Case", results) -> list:
    """Those of Google Scholar's *results* that may be *case*, by the name,
    the court and the year each is listed with."""
    return [r for r in results or ()
            if getattr(r, "url", "") and is_called(case, r.title or "")
            and scholar_source_to_court_id(r.source or "") == SCOTUS_COURT_ID
            and scholar_source_year(r.source or "") in ("", case.year)]
