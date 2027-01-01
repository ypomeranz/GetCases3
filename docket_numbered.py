"""Louisiana's and Mississippi's public-domain citations (table T1; Indigo
Book table T3), which are an opinion's docket number: "93-2345 (La. App. 1
Cir. 7/15/94); 660 So. 2d 400", "2017-CA-01472-SCT (¶ 30), 294 So. 3d 1 (Miss.
2019)".

Louisiana's rule (Sup. Ct. Gen. Admin. R. pt. G, § 8) leaves the letters out
of the number and wants the day, and the circuit of an appeal: an opinion that
does not say its circuit is cited by its reporter alone.
"""

from __future__ import annotations

import re
from typing import Optional

#: The first day's opinions so cited.
_SINCE = {"la": "1994-01-01", "lactapp": "1994-01-01",
          "miss": "1997-07-01", "missctapp": "1997-07-01"}

_NUMBER = r"\s*(?:Nos?\.?\s*)?"
_MISS_RE = re.compile(
    _NUMBER + r"(\d{2}|(?:19|20)\d\d)-([A-Z]{2})-(\d{5})[- ](SCT|COA)\b",
    re.IGNORECASE)
#: "2008-CC-2527", "98 CA 1399", "2019CA0452", "95-992", "CA 08-1210".
_LA_RE = re.compile(
    _NUMBER + r"(?:[A-Z]{1,3}[- ]?)?((?:19|20)?\d\d) ?"
    r"(?:-? ?[A-Z]{1,3} ?-? ?|[- ])(\d{1,5})(?!\d|,\d)", re.IGNORECASE)
#: The Second Circuit's, in one run from the beginning: "27,427-CA".
_LA_SECOND_RE = re.compile(
    _NUMBER + r"(\d\d),?(\d{3})-[A-Z]{2,3}\b", re.IGNORECASE)

#: One as :func:`cite` writes it, where a case's name ends.
WRITTEN_RE = re.compile(
    r"(?<=, )(?:(?:\d\d){1,2}-[A-Z]{2}-\d{5}-(?:SCT|COA)\b"
    r"|(?:\d\d,\d{3}|(?:\d\d){1,2}-\d{1,5})(?= \(La\. ))")

_CIRCUITS = ("first", "second", "third", "fourth", "fifth")
#: At the head of an opinion, not where it cites another: "COURT OF APPEAL,
#: FOURTH CIRCUIT".
_CIRCUIT_RE = re.compile(
    rf"\bcourt\s+of\s+appeals?\W+(?:(?:of|state|louisiana)\W+)*"
    rf"({'|'.join(_CIRCUITS)})\W+circuit\b", re.IGNORECASE)
_LA_APP_CITE_RE = re.compile(r"\bLa\.\s?App\.\s?([1-5])\s?Cir\b")


#: How each circuit writes its docket numbers.  The Fourth fills them to four
#: figures, and has written the year in full since 2000; the Fifth does
#: neither.
_CIRCUIT_FORMS = tuple((re.compile(form, re.IGNORECASE), number)
                       for form, number in (
    (r"\d\d,?\d{3}-[A-Z]{2,3}\b", "2"),
    (r"(?:[A-Z]{1,3} )?(?:\d\d){1,2} ?[A-Z]{2,3} ?\d{4}\b", "1"),
    (r"[A-Z]{2,3} (?:\d\d){1,2} \d{4}\b", "1"),
    (r"(?:[A-Z]{1,3}[- ]?)?(?:\d\d){1,2}-\d{2,5}\b", "3"),
    (r"(?:19|20)\d\d-[A-Z]{1,3}-\d{4}\b|9\d-[A-Z]{1,3}-0\d{3}\b", "4"),
    (r"\d\d-[A-Z]{1,3}-\d{1,3}\b|[0-2]\d-[A-Z]{1,3}-1\d{3}\b", "5"),
))


def first_docket(docket: str) -> str:
    """The first number of a *docket*, letters and all: "No. 2019-CA-0843"."""
    docket = re.sub(r"[‐‑–—]", "-", re.sub(r"\s+", " ", docket))
    m = re.match(_NUMBER + r"(\d\d,\d{3}-[A-Z]+|[^,;]+)", docket,
                 re.IGNORECASE)
    return f"No. {m[1].strip()}" if m else ""


def with_paragraph(number: str, pin: str) -> str:
    """The *number* a court gave its opinion, with the paragraphs *pin*: "2016
    UT 20, ¶ 5", and Mississippi's "2017-CA-01472-SCT (¶ 30)"."""
    return (f"{number} ({pin})" if re.search(r"-(?:SCT|COA)$", number)
            else f"{number}, {pin}")


def _circuit(docket: str, heads: "list[str]", cites: "list[str]") -> str:
    """The number of the circuit an opinion of Louisiana's Court of Appeal is
    of, by its citations, its *docket* number or the lines above it."""
    for cite in cites:
        m = _LA_APP_CITE_RE.search(cite)
        if m:
            return m[1]
    docket = re.sub(_NUMBER, "", docket, count=1, flags=re.IGNORECASE)
    for form, number in _CIRCUIT_FORMS:
        if form.match(docket):
            return number
    for head in heads:
        m = _CIRCUIT_RE.search(head)
        if m:
            return str(_CIRCUITS.index(m[1].lower()) + 1)
    return ""


def _in_step(year: str, decided: str) -> bool:
    """Whether a docket number of *year* ("95", "2017") can be of a case
    *decided* then — and is not a trial court's, or a run of its own."""
    return 0 <= (int(decided[:4]) - int(year)) % 100 <= 15


def cite(court_id: str, decided: str, docket: str, heads: "list[str]",
         cites: "list[str]", reporter: str) -> Optional[str]:
    """The citation of an opinion of *court_id* decided on *decided*
    ("1994-07-15"), by the number *docket* gives, or else its first lines,
    *heads*; None where there is none.  *cites* are all it is known by, and
    *reporter* the regional one, or ""."""
    since = _SINCE.get(court_id)
    if not since or not re.fullmatch(r"\d{4}-\d\d-\d\d", decided) or (
            decided < since):
        return None
    lines = [re.sub(r"[‐‑–—]", "-", re.sub(r"\s+", " ", line))
             for line in (docket, *heads)]
    if court_id.startswith("miss"):
        division = "SCT" if court_id == "miss" else "COA"
        for line in lines:
            m = _MISS_RE.match(line)
            if m and m[4].upper() == division and _in_step(m[1], decided):
                number = f"{m[1]}-{m[2].upper()}-{m[3]}-{division}"
                return ", ".join(filter(None, (number, reporter)))
        return None
    court = "La."
    if court_id == "lactapp":
        circuit = _circuit(lines[0], lines[1:], cites)
        if not circuit:
            return None
        court = f"La. App. {circuit} Cir."
    for n, line in enumerate(lines):
        # A line of the opinion's own begins with what it is.
        if n and not re.match(r"\s*Nos?\b", line, re.IGNORECASE):
            continue
        if court.endswith(" 2 Cir."):
            m = _LA_SECOND_RE.match(line)
            number = m and f"{m[1]},{m[2]}"
        else:
            m = _LA_RE.match(line)
            number = (m and _in_step(m[1], decided) and f"{m[1]}-{m[2]}")
        if number:
            year, month, day = decided.split("-")
            return "; ".join(filter(None, (
                f"{number} ({court} {int(month)}/{int(day)}/{year[2:]})",
                reporter)))
    return None
