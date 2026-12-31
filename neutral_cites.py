"""The citations courts give their own opinions, with no reporter in them:
"2021 IL 125738", "2015-Ohio-77", "2013-NMSC-017".

About twenty states number their opinions as they file them, and several cite
one another's by the number alone, a paragraph for a pin.  A number has not a
reporter's shape — its volume is a year — so the reporters' patterns
(:mod:`citations`) leave it be, and it is read here: a year, one of the marks
below, just as its court writes it, and the number.  CourtListener looks
opinions up by them; :func:`variants` is for the ways it files them that their
courts do not write.
"""

from __future__ import annotations

import re

#: The marks that stand between year and number with a space on either side.
_SPACED = (
    r"IL App \((?:1st|2d|3d|4th|5th)\)", "IL", r"WI App", "WI", "WY", "VT",
    "ND App", "ND", r"S\.\s?D\.", "SD", "ME", "MT", "UT App", "UT", "COA",
    "CO", "OK CIV APP", "OK CR", "OK", r"P[Aa]\.? Super\.?", "MSPB", "DNH",
    "NCBC", "TSPR", r"V\.\s?I\. Super\.?", r"V\.\s?I\.", "VI Super", "VI",
    "Guam", r"N\.?Y\.? Slip Op\.?", "Ohio", "NMSC", "NMCA",
    r"Tex\. Bus\.", r"TN WC App\.", "TN WC",
)
#: Those a court writes with hyphens.
_HYPHENED = ("Ohio", "NMSC", "NMCA", "NCSC", "NCCOA")

CITE_RE = re.compile(
    r"(?<![\w.\-–§])((?:19|20)\d\d)(?:"
    r"[\s\u00a0]+(" + "|".join(_SPACED).replace(" ", r"[\s\u00a0]+") + r")"
    r"[\s\u00a0]+(\d{1,8}(?:-U\b|[\[(]U[\])])?)"
    r"|[-‑–]\s?(" + "|".join(_HYPHENED) + r")\s?[-‑–]\s?0*(\d{1,6}))"
    r"(?![\w%]|[.,]\d)")

#: An opinion's own citation, at its head or on each of its pages: "[Cite as
#: State v. Smith, 2015-Ohio-77.]"
CITE_AS_RE = re.compile(r"\bCite\s+as:?\s[^\[\]]{0,240}$", re.IGNORECASE)

#: What may stand between one of these and the reporter's citation of the same
#: opinion: a comma, with paragraphs before it or not.
TO_PARALLEL_RE = re.compile(
    r"(?:,?\s*¶+\s*\d[\d\s,¶&–\-]{0,40})?,\s*")
#: What stands before one whose mark is a place's name in full: "in 2021 Ohio
#: 12 counties" is prose.
BEFORE_RE = re.compile(r"(?:^|[,;:(\[“\"])\s*$")

WRITTEN = {"pasuper": "PA Super", "nyslipop": "NY Slip Op", "sd": "S.D.",
            "vi": "VI", "visuper": "VI Super"}


def _mark(text: str) -> str:
    """The mark *text* as its court's reporter of decisions writes it."""
    text = re.sub(r"[\s\u00a0]+", " ", text)
    return WRITTEN.get(re.sub(r"[^a-z]", "", text.lower()), text)


def iter_cites(text: str) -> "list[tuple[int, int, str]]":
    """(start, end, citation) of each in *text*, spelled one way: "2015 Ohio
    77", "2021 IL App (1st) 200500"."""
    found = []
    for m in CITE_RE.finditer(text or ""):
        year, spaced, number, hyphened, hyphen_number = m.groups()
        if CITE_AS_RE.search(text, max(0, m.start() - 260), m.start()):
            continue
        if spaced in ("Ohio", "Guam") and not BEFORE_RE.search(
                text[max(0, m.start() - 4):m.start()]):
            continue
        number = (number or hyphen_number).replace("[U]", "(U)")
        found.append((m.start(), m.end(),
                      f"{year} {_mark(spaced or hyphened)} {number}"))
    return found


def is_cite(cite: str) -> bool:
    """Whether *cite* is one of these and nothing else."""
    return CITE_RE.fullmatch((cite or "").strip()) is not None


def bluebook(cite: str) -> str:
    """*cite* as it is printed: Ohio's, New Mexico's and North Carolina's
    with hyphens, New Mexico's number of three figures."""
    m = re.fullmatch(r"(\d{4})[ -](Ohio|NMSC|NMCA|NCSC|NCCOA)[ -]0*(\d+)",
                     (cite or "").strip())
    if not m:
        return cite
    year, mark, number = m.groups()
    return f"{year}-{mark}-{number.zfill(3) if mark[:2] == 'NM' else number}"


#: How else CourtListener has a mark.
_ALSO = {"PA Super": "Pa. Super.", "S.D.": "SD", "VI": "V.I.",
         "VI Super": "V.I. Super."}


def variants(text: str) -> "list[str]":
    """*text* with the first citation in it as CourtListener may have it: as
    it is spelled here, by another mark, with New Mexico's number padded and
    not, and an Illinois order's with the "-U" that is often left off."""
    found = iter_cites(text)
    if not found:
        return []
    start, end, cite = found[0]
    year, mark, number = re.fullmatch(r"(\d{4}) (.+) (\S+)", cite).groups()
    ways = [cite]
    if mark in _ALSO:
        ways.append(f"{year} {_ALSO[mark]} {number}")
    if mark in ("NMSC", "NMCA"):
        ways.append(f"{year} {mark} {number.zfill(3)}")
    if mark.startswith("IL App") and not number.endswith("-U"):
        ways.append(f"{cite}-U")
    return [text[:start] + way + text[end:] for way in ways]
