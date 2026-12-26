"""A citation as somebody typed or linked it: the case's name, the reporter
citation, the pin and the year, or the statute it names."""

from __future__ import annotations

import re
from typing import Optional

import constitution
import fed_rules
import state_statutes
from citation_overrides import citation_identity_keys
from citations import HAND_TYPED_CITE_RE, pin_after, typed_reporter
from cite_forms import official_series_cites, respace_reporter_in_cite


# A citation typed all in lowercase — "486 us 1306", "morison v us, 486 us
# 1306" — read only where its reporter is one known by that spelling
# (citations.typed_reporter, loose), so "100 days 5" stays a search.
LOOSE_LINE_CITE_RE = re.compile(
    r"(\d{1,4})\s+([A-Za-z][A-Za-z0-9.'’ &]{0,24}?)\s+"
    r"(\d{1,6})(?=[\s,;.)(]|$)")


def line_cite_match(line: str) -> "Optional[re.Match]":
    """The citation in a line typed by hand: a capitalized reporter, or a
    lowercase one known by that spelling."""
    m = HAND_TYPED_CITE_RE.search(line or "")
    if m:
        return m
    for m in LOOSE_LINE_CITE_RE.finditer(line or ""):
        if typed_reporter(m.group(2), loose=True):
            return m
    return None


def parse_citation_line(line: str) -> Optional[tuple[str, str, str]]:
    """Parse "Name v. Name, 365 U.S. 167, 171 (1961)" into
    (case name, citation, pin) — name and pin may be empty.  A reporter
    typed loosely is given its proper spelling: "486 us 1306" and "486 US
    1306" are 486 U.S. 1306, the form every source is asked by."""
    m = line_cite_match(line)
    if not m:
        return None
    reporter = typed_reporter(m.group(2)) or m.group(2)
    cite = re.sub(r"\s+", " ",
                  f"{m.group(1)} {reporter} {m.group(3)}")
    cite = cite.replace("U. S.", "U.S.").replace("’", "'")
    cite = respace_reporter_in_cite(cite)
    name = line[: m.start()].strip().rstrip(",;–—- ").strip()
    pin, _pin_end = pin_after(line, m.end())
    return name, cite, pin


def citation_link_name(snippet: str, cite: str = "") -> str:
    """Case caption carried by a highlighted citation span.

    Link actions intentionally remain the stable ``("cite", "vol rep page")``
    shape used throughout the app.  The visible span already includes the name,
    so click dispatch can recover it here and pass it to CourtListener when an
    exact reporter page resolves to more than one short opinion.
    """
    parsed = parse_citation_line(re.sub(r"\s+", " ", snippet or "").strip())
    if not parsed:
        return ""
    name, parsed_cite, _pin = parsed
    if cite:
        # The span's citation, or the series it was read as: "Warder vs.
        # Arrell, 2 Wash. 298" followed as 2 Va. 298 (see _cite_for_era).
        parsed_keys = set()
        for form in (parsed_cite, *official_series_cites(parsed_cite)):
            parsed_keys.update(citation_identity_keys({}, form))
        wanted_keys = set(citation_identity_keys({}, cite.split("@", 1)[0]))
        if parsed_keys and wanted_keys and not (parsed_keys & wanted_keys):
            return ""
    return name


def case_name_and_year(item: "Optional[dict]",
                       name: str = "") -> tuple[str, str]:
    """What a Google Scholar lookup by citation can tell apart the cases that
    begin on one reporter page by: the case's name — *name* when the caller
    has one (the caption a link or a typed citation came with), else the
    CourtListener *item*'s — and the year the item was decided."""
    item = item or {}
    caption = name or item.get("caseName") or item.get("case_name") or ""
    caption = re.sub(r"<[^>]+>", "", str(caption)).strip()
    filed = str(item.get("dateFiled") or item.get("date_filed") or "").strip()
    return caption, (filed[:4] if re.match(r"\d{4}", filed) else "")


#: What an action that names a case is called (see scan_process.detect_links).
_CASES = frozenset(("cite", "engrep", "recap", "fedcas", "sec"))


def only_case_cited(text: str) -> Optional[tuple[int, int, tuple[str, str]]]:
    """The case *text* cites, as opinions and briefs are read for citations:
    where it stands and the action that opens it.  None when it cites none,
    or more than one."""
    from scan_process import detect_links
    try:
        cases = [found for found in detect_links(text or "")
                 if found[2][0] in _CASES]
    except Exception as exc:
        # What is typed can still be read less strictly, or searched as a name.
        print(f"[lookup] reading {text!r} for citations failed: {exc}")
        return None
    return cases[0] if len(cases) == 1 else None


def citation_line_year(line: str) -> str:
    """The decision year in a typed citation's parenthetical — the "2025" of
    "NetChoice, LLC v. Fitch, 145 S. Ct. 2658 (2025)", or of "(5th Cir.
    2019)" — or "" when none follows the citation."""
    m = line_cite_match(line or "")
    if not m:
        return ""
    year = re.search(r"\([^()]*?\b(1[6-9]\d\d|20\d\d)\s*\)", line[m.end():])
    return year.group(1) if year else ""


# A hand-typed statute/regulation lookup: "42 USC 1983(b)", "29 cfr
# 1614.105(a)", with or without periods and the section symbol.
_CODE_TITLE = (
    r"^\s*(?:title\s*)?(\d{1,2})\s*,?\s*"
    r"(u\.?\s*s\.?\s*c\.?\s*a?\.?"
    r"|(?:u\.?\s*s\.?|united\s+states)\s+code(?:\s+ann(?:\.|otated)?)?"
    r"|c\.?\s*f\.?\s*r\.?|code\s+of\s+federal\s+regulations)\s*,?\s*")
STATUTE_QUERY_RE = re.compile(
    _CODE_TITLE + r"(?:§§?|sec(?:tions?|t?s?\.)?|ss?\.?(?=\s*\d))?\s*"
    r"(\d[\w.–—-]*)"
    r"((?:\s*\(\w{1,4}\))*?)"
    r"(?:\s*\((?:1[89]|20)\d\d\))?\s*[.,;]?\s*$",      # "(2018)", the edition
    re.IGNORECASE,
)
# A part of the C.F.R., or a subpart: "29 CFR part 1614", "29 C.F.R. pt.
# 1614, subpt. A".  Of several ("parts 160 and 164") the first is meant.
CFR_PART_QUERY_RE = re.compile(
    _CODE_TITLE + r"(?:§§?|p(?:ar)?ts?\.?)?\s*(\d{1,5})"
    r"(?:\s*(?:,|&|and|to|[–—-])\s*(?:p(?:ar)?ts?\.?\s*)?\d{1,5})*"
    r"(?:\s*,?\s*subp(?:ar)?t\.?\s*([A-Za-z]{1,3}))?"
    r"(?:\s*\((?:1[89]|20)\d\d\))?\s*[.,;]?\s*$",
    re.IGNORECASE,
)


def parse_cfr_part_query(query: str) -> "Optional[tuple[str, str, str]]":
    """The title, part and subpart ("" for none) of the C.F.R. a typed
    citation to a whole part names, or None."""
    m = CFR_PART_QUERY_RE.match(query or "")
    if not m or not re.match(r"c\W*f|code of f", m.group(2), re.IGNORECASE):
        return None
    return str(int(m.group(1))), m.group(3), (m.group(4) or "").upper()


def parse_statute_query(query: str) -> Optional[tuple[str, str]]:
    """Parse a typed citation into ("usc"|"cfr"|"rule"|"statestat", spec), or
    None.  Federal-rule queries ("fre 404(b)", "Fed. R. Civ. P. 56") and state
    statute queries ("Cal. Penal Code § 187") never start with a volume number,
    so they can't collide with the U.S.C./C.F.R. form and are tried first."""
    rule = fed_rules.parse_query(query)
    if rule:
        return rule
    const = constitution.parse_query(query)
    if const:
        return const
    statestat = state_statutes.parse_query(query)
    if statestat:
        return statestat
    # A phone's keyboard puts a space after a period: "29 CFR 1614. 105".
    m = STATUTE_QUERY_RE.match(
        re.sub(r"(?<=\d)\s*\.\s*(?=\d)", ".", query or ""))
    if not m:
        return None
    kind = ("cfr" if re.match(r"c\W*f|code of f", m.group(2), re.IGNORECASE)
            else "usc")
    section = m.group(3).rstrip(".").replace("–", "-").replace("—", "-")
    if not section or (kind == "cfr" and "." not in section):
        return None  # CFR sections are part.section ("1614.105")
    subs = re.findall(r"\(([^)]+)\)", m.group(4) or "")
    return kind, f"{m.group(1)}:{section}:{','.join(subs)}"
