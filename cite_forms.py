"""Which of a case's citations to show, and how the Bluebook writes them.

A case comes with parallel citations in whatever spelling its source uses.
Here the one to cite is picked (rule 10.3.1 and table T1), its reporter is
spelled and spaced, the court's parenthetical is worked out (rule 10.4), and
the nominative and public-domain forms some reporters need are built.  All of
it is text in and text out.
"""

from __future__ import annotations

import re
from typing import Optional

import name_corrections
import neutral_cites
import scotus_index
from bluebook_names import (
    abbreviate_case_name,
    group_case_name,
    settled_case_name,
)
from citations import (
    STATE_NOMINATIVE_CITE_RE,
    cite_target_from_text,
    is_federal_nominative,
    reporter_citation_variants,
    reporter_family,
    state_nominative_cites,
    washington_series_cites,
)
from court_catalog import (
    COURT_BLUEBOOK,
    bluebook_court_from_name,
    bluebook_federal_trial_court,
    court_as_of,
    state_of_court,
    undivided_court,
)
from decision_year import known_decision_year


# A U.S. Reports citation.  The space in "U. S." is not optional in practice —
# it is how the Court itself sets the reporter, and how CourtListener and
# Google Scholar hand it over — so it is tolerated here.  Without that,
# "601 U. S. 124" fell through every path keyed on this pattern (the GovInfo
# and LOC URLs, the "we already have a U.S. cite" test, the cite recorded for
# the saved file name) while us_reports_pdf's own laxer pattern still found the
# scan, which is how a U.S. Reports PDF came to be saved under its S. Ct. cite.
US_CITE_RE = re.compile(r"(\d+)\s+U\.\s?S\.\s+(\d+)")

# The Supreme Court Reporter ("93 S. Ct. 705", or "S.Ct." closed up as Google
# Scholar prints it).  Only SCOTUS opinions carry this reporter, so a match is a
# reliable "this is a Supreme Court case" signal even when court_id is blank.
SCT_CITE_RE = re.compile(r"\d+\s+S\.\s?Ct\.\s+\d+")

# Regex to parse a standard legal citation: "volume reporter page"
# Examples: "410 F.2d 1234", "12 F. Supp. 2d 567", "100 Cal. 400"
CITE_PARSE_RE = re.compile(r"^(\d+)\s+(.+)\s+(\d+)")


def cite_start_page(cite: str) -> Optional[int]:
    """The reporter start page of a citation ("3 Dall. 386" → 386), ignoring any
    "@pin" suffix; None when it doesn't parse."""
    base = re.sub(r"<[^>]+>", "", (cite or "").split("@", 1)[0]).strip()
    m = CITE_PARSE_RE.match(base)
    try:
        return int(m.group(3)) if m else None
    except (TypeError, ValueError):
        return None


CLUSTER_ID_RE = re.compile(r"/clusters/(\d+)/?")
COURT_ID_RE = re.compile(r"/courts/([^/]+)/?")


def cluster_citations_to_strings(citations) -> list[str]:
    """Convert cluster-endpoint citations (dicts or strings) to plain strings."""
    result: list[str] = []
    for c in (citations or []):
        if isinstance(c, dict):
            vol = c.get("volume", "")
            rep = c.get("reporter", "")
            page = c.get("page", "")
            if vol and rep and page:
                result.append(f"{vol} {rep} {page}")
        elif isinstance(c, str) and c.strip():
            result.append(c.strip())
    return result


# Bluebook rule 6.1(a): close up adjacent single capitals, but set a single
# capital off from a longer abbreviation with a space.  Ordinal series
# designators ("2d", "3d", "4th") count as single capitals for this purpose.
# Sources such as Google Scholar emit reporters closed up ("S.Ct.",
# "L.Ed.2d", "F.Supp.2d"); these helpers re-space them to the proper
# Bluebook form ("S. Ct.", "L. Ed. 2d", "F. Supp. 2d") while leaving cites
# that are already correct — including all-single-capital reporters like
# "U.S." and "N.Y.S.2d" — untouched.
REPORTER_UNIT_RE = re.compile(
    r"[A-Z]\.|"                     # single capital + period: F. S. N. Y.
    r"\d+(?:st|nd|rd|th|d)|"        # ordinal series designator: 2d 3d 4th
    r"[A-Za-z][A-Za-z'’]*\.?"       # longer word, optional period: Supp. Ct. So. App'x
)
SINGLE_CAP_RE = re.compile(r"[A-Z]\.")


def reporter_unit_is_tight(unit: str) -> bool:
    """A single capital ("F.") or an ordinal ("2d") closes up with its
    neighbour; longer abbreviations ("Supp.", "Ct.") take a space."""
    return bool(SINGLE_CAP_RE.fullmatch(unit)) or unit[:1].isdigit()


def respace_reporter(reporter: str) -> str:
    """Re-space a reporter abbreviation per Bluebook rule 6.1(a)."""
    units = REPORTER_UNIT_RE.findall(reporter)
    if not units:
        return reporter.strip()
    out = units[0]
    for prev, cur in zip(units, units[1:]):
        tight = reporter_unit_is_tight(prev) and reporter_unit_is_tight(cur)
        out += ("" if tight else " ") + cur
    return out


def respace_reporter_in_cite(cite: str) -> str:
    """Re-space the reporter inside a "volume reporter page" citation,
    leaving the string unchanged if it isn't a standard reporter cite."""
    m = CITE_PARSE_RE.match(cite or "")
    if not m or neutral_cites.is_cite(cite):
        return neutral_cites.bluebook(cite)
    vol, reporter, page = m.group(1), m.group(2).strip(), m.group(3)
    return f"{vol} {respace_reporter(reporter)} {page}"


# Priority-ordered patterns for picking the best citation for display,
# filenames, and Google Scholar searches.
# Order: U.S. Reports > S.Ct. > Federal Reporter (newest first) >
#        Federal Supplement > state/other reporters > anything non-Lexis.
CITE_PRIORITY = [
    re.compile(r" U\.S\. \d"),        # not "U.S. App. D.C.", "U.S. Tax Cas."
    re.compile(r" S\. Ct\. "),
    re.compile(r" F\.4th "),
    re.compile(r" F\.3d "),
    re.compile(r" F\.2d "),
    re.compile(r" F\. \d"),          # "F. " immediately before a digit (not F. Supp.)
    re.compile(r" F\. Supp\. 3d "),
    re.compile(r" F\. Supp\. 2d "),
    re.compile(r" F\. Supp\. "),
    re.compile(r" B\.R\. "),
]

NOISE_CITE_RE = re.compile(r"lexis|westlaw|\bwl\b", re.IGNORECASE)

# Annotation / specialty / looseleaf series dropped from the title's parallel
# cites — the title lists only standard reporters (U.S./S. Ct./L. Ed., the
# official state reporters, and the regional reporters).
NONSTANDARD_CITE_RE = re.compile(
    r"\bA\.\s?L\.\s?R\."           # American Law Reports (A.L.R., A.L.R.2d, …)
    r"|\bL\.\s?R\.\s?A\."          # Lawyers' Reports Annotated
    r"|\bU\.\s?S\.\s?L\.\s?W\."    # United States Law Week
    r"|\bOhio\s+Op\."             # Ohio Opinions (unofficial)
    r"|\bMedia\s+L\."            # Media Law Reporter
    r"|\((?:BNA|CCH|P-?H)\)",      # looseleaf services — (BNA), (CCH), (P-H)
    re.IGNORECASE,
)

# Reporter order for the window-title citation: the major national reporters
# first (Bluebook order), everything else after, in the order it was seen.
TITLE_CITE_RANK = [
    re.compile(r" U\.S\. \d"),
    re.compile(r" S\. ?Ct\. "),
    re.compile(r" L\. ?Ed\."),
    re.compile(r" F\.4th "),
    re.compile(r" F\.3d "),
    re.compile(r" F\.2d "),
    re.compile(r" F\. \d"),
    re.compile(r" F\. Supp\."),
    re.compile(r" B\.R\. "),
]


def pick_citation(citations) -> str:
    """
    Return the most useful citation from *citations* for display,
    filenames, and Google Scholar searches.

    Strips HTML tags, discards Lexis/Westlaw cites, then walks
    ``CITE_PRIORITY`` to find the best reporter.  Falls back to the
    first non-noise cite, or the raw first entry if everything is noise.
    """
    if not citations:
        return ""
    if isinstance(citations, str):
        citations = [citations]

    clean = [re.sub(r"<[^>]+>", "", c).strip() for c in citations]
    non_noise = [c for c in clean if c and not NOISE_CITE_RE.search(c)]

    pool = non_noise if non_noise else clean
    # Cited by the report it is in, where its court numbered it years later.
    pool = [c for c in pool if not _numbered_since(c)] or pool
    for pat in CITE_PRIORITY:
        hit = next((c for c in pool if pat.search(c)), None)
        if hit:
            return hit
    if pool and numbered_by_court(pool[0]):
        # The reporter it is in, before the number its own court gave it.
        return next((c for c in pool if REGIONAL_REPORTER_RE.match(c)),
                    pool[0])

    return pool[0] if pool else ""


def west_cite(known: "list[str] | str | None") -> str:
    """The reporter a court outside the state cites its case by: the regional
    one, or for the appellate courts of New York and California, which are
    in none, West's for the state (table T1)."""
    known = [known] if isinstance(known, str) else known or []
    found = next(filter(REGIONAL_REPORTER_RE.match, known), "")
    if not found and any(re.search(r"\d (?:A\.\s?D\.|App\. Div\.|Misc\.|"
                                   r"Cal\. App\.)", c) for c in known):
        found = next((c for c in known if re.match(
            r"\d+ (?:N\.\s?Y\.\s?S\.|Cal\. Rptr\.)", c)), "")
    return respace_reporter_in_cite(found)


def is_unpaged_cite(cite: str) -> bool:
    """Whether *cite* is of a volume whose pages are not out: "610 U.S. ___".
    Any case that will be in the volume has it, so it finds none."""
    return bool(re.search(r"_{2,}", cite or ""))


def is_paginable_cite(c: str) -> bool:
    """True for a print reporter citation whose pages a star pagination can
    follow.  Excludes neutral/electronic cites — a year-volume cite (e.g.
    ``2011 N.J. LEXIS 87``) or a LEXIS/Westlaw reporter — whose numbers are
    unrelated to a print reporter's pages, so they're never matched against the
    star pagination."""
    m = CITE_PARSE_RE.match(c or "")
    if not m:
        return False
    vol, rep = m.group(1), m.group(2)
    if re.fullmatch(r"(?:1[6-9]|20)\d{2}", vol):  # year-volume = neutral cite
        return False
    return not re.search(r"\b(?:LEXIS|WL|Westlaw)\b", rep, re.IGNORECASE)


#: On a record: it has every citation its source knows the case by, and need
#: not be asked about again.
ALL_CITES = "_all_cites"


def scholar_parallel_cites(client, item: dict, exclude: str) -> list[str]:
    """A CourtListener case's parallel *standard-reporter* citations — the
    same set the window title shows (print reporters only: no Lexis/Westlaw
    or neutral cites, no annotation/looseleaf series) — excluding *exclude*
    (the cite that already failed on Google Scholar).  Used to retry Scholar
    under an alternate cite when the clicked one found nothing."""
    def key(c: str) -> str:
        return re.sub(r"[^a-z0-9]", "", (c or "").lower())

    raw = item.get("citation", [])
    cites = list(raw) if isinstance(raw, list) else [raw] if raw else []
    cluster_id = item.get("cluster_id") or item.get("id")
    if client is not None and cluster_id and not item.get(ALL_CITES):
        try:
            rec = client.get_cluster(int(cluster_id), fields="citations")
            cites += cluster_citations_to_strings(rec.get("citations"))
        except Exception as exc:
            print(f"[scholar-alt] cluster citations fetch failed: {exc}")

    seen = {key(exclude)}
    out: list[str] = []
    for c in cites:
        c = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", "", str(c))).strip()
        if (not c or not is_paginable_cite(c)
                or NOISE_CITE_RE.search(c)
                or NONSTANDARD_CITE_RE.search(c)):
            continue
        k = key(c)
        if k in seen:
            continue
        seen.add(k)
        out.append(c)
    return out[:4]


# Strip reporter series designators ("2d", "4th") and volume/page digits
# before comparing reporter words against a court abbreviation.
REPORTER_SERIES_RE = re.compile(r"\b\d*(?:2d|3d|4th|5th|6th)\b\.?|\b\d+\b")

# Reporters whose titles convey more than their abbreviations spell out, keyed
# by the reporter's words (series dropped): the leading words of the court
# abbreviation each one already says, and so leaves out of the parenthetical
# (rule 10.4(b)).  The Appellate Division Reports are that court's own —
# "154 App. Div. 413 (1913)"; the Miscellaneous Reports are New York's,
# leaving which of its courts decided — "50 Misc. 2d 5 (Sup. Ct. 1966)"; the
# Superior Court Reports leave the division — "(App. Div. 1990)".
REPORTER_CONVEYS: dict[tuple, str] = {
    ("App.", "Div."): "N.Y. App. Div.",
    ("A.D.",): "N.Y. App. Div.",
    ("Misc.",): "N.Y.",
    ("N.J.", "Super."): "N.J. Super. Ct.",
    ("Tex.", "Crim."): "Tex. Crim. App.",
    ("Okla.", "Crim."): "Okla. Crim. App.",
    ("Md.", "App."): "Md. Ct. Spec. App.",
    ("Cal.", "App.", "Supp."): "Cal. App. Dep't Super. Ct.",
    ("App.", "D.C."): "D.C. Cir.",
    ("Mass.", "App.", "Div."): "Mass. Dist. Ct. App. Div.",
    ("U.S.", "App.", "D.C."): "D.C. Cir.",
}

SCOTUS_REPORTERS = {"U.S.", "S. Ct.", "S.Ct.", "L. Ed.", "L. Ed. 2d", "L.Ed.", "L.Ed.2d"}


def court_result_label(item: dict) -> str:
    """Short court label for a CourtListener result-table row.

    Search results carry both a formal court name (often much too long for the
    main table) and a stable CourtListener court ID.  Prefer the repository's
    Bluebook map for that ID, then CourtListener's own citation string, then
    derive a Bluebook abbreviation from the formal name.
    """
    raw_id = str(item.get("court_id") or "").strip().lower()
    raw_name = str(item.get("court") or "").strip()
    if not raw_id and raw_name.lower() in COURT_BLUEBOOK:
        raw_id = raw_name.lower()

    if raw_id == "scotus" or CAP_SCOTUS_RE.match(raw_name):
        return "SCOTUS"

    mapped = COURT_BLUEBOOK.get(raw_id, "")
    if mapped:
        filed = str(item.get("dateFiled") or item.get("date_filed") or "")
        return court_as_of(mapped, filed)

    supplied = str(
        item.get("court_citation_string")
        or item.get("court_abbreviation")
        or ""
    ).strip()
    if supplied:
        return supplied

    derived = (
        bluebook_court_from_name(raw_name)
        or bluebook_federal_trial_court(raw_name)
    )
    if derived:
        return derived

    # A short value is likely already an abbreviation.  Retain a formal name
    # only as the last resort; it is more intelligible than an unknown opaque
    # court ID.
    return raw_name or raw_id.upper()


def court_for_paren(citation: str, court_id: str, fallback: str = "") -> str:
    """
    Court abbreviation for a Bluebook date parenthetical, omitting or
    trimming whatever the reporter title already conveys (rule 10.4):

      60 Fed. Cl. 600        → ()          reporter names the court
      306 Md. 556            → ()          official state reporter, highest court
      100 Cal. App. 4th 454  → ()          official reporter names the court
      154 App. Div. 413      → ()          the Appellate Division's own reports
      75 Cal. Rptr. 2d 1     → (Ct. App.)  reporter conveys the state only
      12 N.Y.S.2d 345        → (App. Div.) reporter conveys the state only
      400 N.Y.S.2d 5         → ()          ... and the highest court needs none
      100 N.J. Super. 5      → (App. Div.) reporter conveys the court, not its division
      510 A.2d 562           → (Md.)       regional reporter conveys nothing
    """
    court_id = (court_id or "").strip().lower()
    m = CITE_PARSE_RE.match(citation or "")
    reporter = m.group(2).strip() if m else ""
    if "scotus" in court_id or reporter in SCOTUS_REPORTERS:
        return ""
    if numbered_by_court(citation):
        # All but Ohio's numbers say which of the state's courts it was:
        # "2021-Ohio-726 (Ct. App. 2021)".
        return "Ct. App." if undivided_court(court_id) == "ohioctapp" else ""
    abbr = (COURT_BLUEBOOK.get(court_id, "")
            or COURT_BLUEBOOK.get(undivided_court(court_id), ""))
    if not abbr:
        # An id outside the catalog: bluebook the court *name* CourtListener
        # supplied ("Court of Appeals of Ohio" → "Ohio Ct. App.",
        # "United States Bankruptcy Court, S.D. Texas" → "Bankr. S.D.
        # Tex.") rather than printing it raw; keep the raw fallback only
        # when the name isn't recognizable.  A fallback that is just the
        # court id ("circtsdny") is never printed — "(circtsdny 1904)" is
        # worse than no court at all.
        name = (fallback or "").strip()
        abbr = (bluebook_court_from_name(name)
                or bluebook_federal_trial_court(name)
                or name)
        if abbr and (abbr == court_id
                     or re.fullmatch(r"[a-z0-9]{2,}", abbr)):
            return ""
    if not abbr or not reporter:
        return abbr
    # Compared as the Bluebook spells it: "Wn.2d" is the Washington Reports
    # and "Pa. Cmwlth." the Commonwealth Court's, whatever the letters.
    family = reporter_family(reporter)
    if family is not None:
        reporter = family.canonical
    rep_tokens = [t for t in REPORTER_SERIES_RE.sub(" ", reporter).split() if t]
    ct_tokens = abbr.split()
    conveyed = REPORTER_CONVEYS.get(tuple(rep_tokens), "").split()
    if conveyed and ct_tokens[:len(conveyed)] == conveyed:
        return " ".join(ct_tokens[len(conveyed):])
    meaningful = [t for t in ct_tokens if t != "Ct."]
    if meaningful and all(t in rep_tokens for t in meaningful):
        return ""
    if (
        rep_tokens
        and rep_tokens[0].replace(".", "").lower().startswith(
            ct_tokens[0].replace(".", "").lower()
        )
    ):
        # The reporter names the state, leaving the court — none at all
        # for the state's highest court: "400 N.Y.S.2d 5 (1977)".
        return " ".join(ct_tokens[1:])
    return abbr


#: Reporters whose Bluebook abbreviation (table T1) is not the spelling the
#: app files them under: Caines' Reports is "Cai. R." — kept apart from
#: Caines' Cases, "Cai. Cas." — though static.case.law calls it "Cai.".
BLUEBOOK_REPORTER_SPELLING = {"Cai.": "Cai. R."}

#: The N.Y. Supreme Court of Judicature, which Caines' Reports reported.
CAINES_REPORTS_COURTS = frozenset({"nysupct"})


def bluebook_reporter_spelling(cite: str, court_id: str = "") -> str:
    """*cite* with its reporter spelled the Bluebook way where the app knows
    that reporter by another name: Washington's courts, and Google Scholar
    after them, write "104 Wn.2d 677", which the Bluebook cites as "104 Wash.
    2d 677" — and, being that state's official reporter, without the court in
    the parenthetical.  Reporters with no such alias pass through as given.

    CourtListener files Caines' Reports under Caines' Cases: the reporters
    database it reads takes static.case.law's "Cai." for "Cai. Cas.", so
    Pierson v. Post, 3 Cai. R. 175 (N.Y. Sup. Ct. 1805), is "3 Cai. Cas. 175"
    there.  A "Cai. Cas." from the Supreme Court (*court_id*), or in a third
    volume — Caines' Cases ran to two — is Caines' Reports."""
    m = re.fullmatch(r"\s*(\d{1,4})\s+(.+?)\s+(\d{1,6})\s*", cite or "")
    if m and re.sub(r"[^a-z]", "", m.group(2).lower()) == "caicas" and (
            int(m.group(1)) >= 3
            or str(court_id or "").strip().lower() in CAINES_REPORTS_COURTS):
        return f"{m.group(1)} Cai. R. {m.group(3)}"
    if neutral_cites.is_cite(cite or ""):
        return cite     # "2016 ME 156" is no volume of the Maine Reports
    family = reporter_family(m.group(2)) if m else None
    if family is None:
        return cite
    spelled = BLUEBOOK_REPORTER_SPELLING.get(family.canonical,
                                              family.canonical)
    return f"{m.group(1)} {spelled} {m.group(3)}"


def bluebook_display_name(item: dict) -> str:
    """
    The opinion's Bluebook citation as a line of text.

    Format: ``Case Name, Reporter Cite (Court YEAR)``
    The court abbreviation follows Bluebook rule 10.4 — omitted for SCOTUS
    and whenever the reporter already conveys it (e.g. ``60 Fed. Cl. 600``).
    Falls back gracefully when citation or date are missing.
    """
    # Case name, abbreviated per Bluebook rule 10.2.2 (table T6/T10); the
    # deciding court settles the "People of"/"State of" party (rule
    # 10.2.1(f)).
    case_name = abbreviate_case_name(
        re.sub(
            r"<[^>]+>", "",
            item.get("caseName") or item.get("case_name") or "opinion"
        ).strip(),
        court_state=state_of_court(
            str(item.get("court_id") or ""), str(item.get("court") or "")),
    )

    # Best citation (U.S. Reports > S.Ct. > Federal Reporters > others).
    # A U.S. Reports scan resolved for this case names its own volume and page
    # (recorded by scan_finder), and that is the citation to file it
    # under — Google Scholar frequently gives a SCOTUS case only its S. Ct.
    # cite, which pick_citation would otherwise have to settle for even
    # though the pages on screen are U.S. Reports pages.
    # ``_scan_cite`` says the same thing for a scan of any other reporter:
    # a Supreme Court Reporter file prints S. Ct. pages, and calling it by the
    # U.S. Reports pages it does not print misdescribes what is on screen.
    citation_str = (item.get("_us_reports_cite")
                    or item.get("_scan_cite")
                    or pick_citation(item.get("citation", [])))
    # Spaced as the Bluebook spaces it — Google Scholar writes "55 Cal.2d
    # 663", the text window "55 Cal. 2d 663" — except around a parallel
    # volume ("5 U.S. (1 Cranch) 137"), whose parentheses respacing would
    # drop.
    if "(" not in citation_str and ", " not in citation_str:
        citation_str = respace_reporter_in_cite(citation_str)
    citation_str = bluebook_reporter_spelling(
        citation_str, str(item.get("court_id") or ""))
    # Cases reported together under one name are cited by it (see
    # group_case_name), whatever the parties' captions say — and an old
    # ejectment case by the party the courts settled on (settled_case_name).
    cites = (citation_str, *(item.get("citation") or []))
    case_name = (group_case_name(*cites)
                 or settled_case_name(case_name, *cites)
                 or name_corrections.corrected_for_item(
                     case_name, item, *cites))

    # Year from date filed — or the year a case its source dates by its
    # term was decided, where that is known (see decision_year).
    date_filed = item.get("dateFiled") or item.get("date_filed") or ""
    year = date_filed[:4] if len(date_filed) >= 4 else ""
    year = known_decision_year(
        year, *cites, name=str(item.get("caseName") or item.get("case_name")
                               or "")) or year

    # Court abbreviation — omitted when SCOTUS or conveyed by the reporter
    court_id = str(item.get("court_id") or item.get("court") or "").strip().lower()
    court_abbr = court_for_paren(
        citation_str, court_id, str(item.get("court") or court_id).strip()
    )
    court_abbr = court_as_of(court_abbr, year, item)

    # Build the parenthetical: (Court YEAR) or (YEAR) for SCOTUS
    if numbered_by_court(citation_str) and not court_abbr:
        paren = ""      # "2016 UT 20" says both
    elif court_abbr and year:
        paren = f"({court_abbr} {year})"
    elif year:
        paren = f"({year})"
    elif court_abbr:
        paren = f"({court_abbr})"
    else:
        paren = ""

    # The early U.S. Reports are cited with their reporter's own volume where
    # the case carries it (table T1): "71 U.S. (4 Wall.) 2", as the text
    # window writes it.
    citation_str = (nominative_display_cite(
        citation_str, item.get("citation") or []) or citation_str)

    # Assemble parts, skipping empty ones.
    # Join case name + citation with a comma, then append the parenthetical
    # with a space only (no comma before it).
    main_parts = [p for p in [case_name, citation_str] if p]
    raw_name = ", ".join(main_parts)
    if paren:
        raw_name = f"{raw_name} {paren}" if raw_name else paren
    return raw_name


def normalized_us_cite(citation: str) -> str:
    """The bare "583 U.S. 48" inside *citation*, or "" when it holds none.
    Drops any pincite, parallel cite, or case name the string carries."""
    m = US_CITE_RE.search(citation or "")
    return f"{m.group(1)} U.S. {m.group(2)}" if m else ""


# --- Early-SCOTUS "nominative" reporters -------------------------------------
# Before 1875 the U.S. Reports were cited by the Reporter of Decisions' name
# ("3 Dall. 386", "1 Cranch 137").  Google Scholar prints these old SCOTUS cites
# in nominative form, which the standard citation parser doesn't recognize and
# static.case.law doesn't slug — yet CourtListener resolves them and case.law
# files the opinion under the modern "U.S." volume.  Each reporter maps to the
# offset from its volume to the U.S.-Reports volume (the page is unchanged):
# Dallas 1-4 → U.S. 1-4, Cranch 1-9 → U.S. 5-13, Wheaton 1-12 → U.S. 14-25,
# Peters 1-16 → U.S. 26-41, Howard 1-24 → U.S. 42-65, Black 1-2 → U.S. 66-67,
# Wallace 1-23 → U.S. 68-90.
NOMINATIVE_US_OFFSET = {
    "dall": 0, "dallas": 0, "cranch": 4, "wheat": 13, "wheaton": 13,
    "pet": 25, "peters": 25, "how": 41, "howard": 41, "black": 65,
    "wall": 67, "wallace": 67, "otto": 90,
}
NOMINATIVE_CANON = {
    "dall": "Dall.", "dallas": "Dall.", "cranch": "Cranch", "wheat": "Wheat.",
    "wheaton": "Wheat.", "pet": "Pet.", "peters": "Pet.", "how": "How.",
    "howard": "How.", "black": "Black", "wall": "Wall.", "wallace": "Wall.",
    "otto": "Otto",
}
# Case-sensitive on purpose: a reporter abbreviation is capitalized in a real
# cite, so the digits-around requirement plus the capital keeps common words
# ("how", "black", "wall") in prose from being mistaken for a citation.
US_NOMINATIVE_CITE_RE = re.compile(
    r"\b(\d{1,2})\s+(Dall|Dallas|Cranch|Wheat|Wheaton|Pet|Peters|How|Howard|"
    r"Black|Wall|Wallace|Otto)\.?\s+(\d{1,4})\b"
)
NOMINATIVE_DISPLAY_RE = re.compile(
    r"^\s*(\d+)\s+U\.S\.\s+\((\d+)\s+"
    r"(Dall|Dallas|Cranch|Wheat|Wheaton|Pet|Peters|How|Howard|"
    r"Black|Wall|Wallace|Otto)\.?\)\s+(\d+)\s*$",
    re.IGNORECASE,
)


def nominative_display_cite(us_cite: str, citations) -> str:
    """Bluebook's dual modern/nominative form for early U.S. Reports.

    ``3 U.S. 199`` plus ``3 Dall. 199`` becomes
    ``3 U.S. (3 Dall.) 199``.  The relationship is verified through the
    reporter-volume offset table so an unrelated parallel cannot be inserted.
    """
    um = re.fullmatch(r"(\d+)\s+U\.S\.\s+(\d+)", us_cite or "")
    if not um:
        return ""
    for raw in citations or []:
        text = re.sub(r"\s+", " ", str(raw or "")).strip()
        nm = US_NOMINATIVE_CITE_RE.fullmatch(text)
        if not nm or us_reports_cite(text) != us_cite:
            continue
        reporter = NOMINATIVE_CANON.get(nm.group(2).lower(), nm.group(2))
        return f"{um.group(1)} U.S. ({nm.group(1)} {reporter}) {um.group(2)}"
    return ""


def nominative_display_component_keys(display_cite: str) -> set[str]:
    """Normalized component cites represented by a combined nominative cite.

    ``5 U.S. (1 Cranch) 299`` already conveys both ``5 U.S. 299`` and
    ``1 Cranch 299``.  Returning their identity keys lets the case-window title
    suppress those redundant standalone parallels while retaining them when a
    combined display cite could not be built.
    """
    m = NOMINATIVE_DISPLAY_RE.fullmatch(display_cite or "")
    if not m:
        return set()
    reporter = NOMINATIVE_CANON.get(m.group(3).lower(), m.group(3))
    components = (
        f"{m.group(1)} U.S. {m.group(4)}",
        f"{m.group(2)} {reporter} {m.group(4)}",
    )
    return {
        re.sub(r"[^a-z0-9]", "", component.lower())
        for component in components
    }


#: The states whose courts number their own opinions to be cited by (table
#: T1): the number's mark, what the state's court ids begin with, the first
#: year so cited, and the state's own reports where they are cited after it.
_PUBLIC_DOMAIN = tuple(
    (re.compile(rf"((?:19|20)\d\d) (?:{mark}) \d+[A-Z]?(?:-U)?"), state, since,
     re.compile(rf"\d+ (?:{own}) \d+") if own else None)
    for mark, state, since, own in (
        (r"WI(?: App)?", "wis", 2000, r"Wis\.(?: 2d)?"),
        (r"IL(?: App \(\d\w\w\))?", "ill", 2011, ""),
        (r"Ohio", "ohio", 2002, r"Ohio (?:St|App)\. 3d"),
        (r"MT", "mont", 1998, r"Mont\."),
        (r"VT", "vt", 2003, r"Vt\."),
        (r"UT(?: App)?", "utah", 1999, ""),
        (r"COA?", "colo", 2012, ""),
        (r"OK(?: CR| CIV APP)?", "okla", 1997, ""),
        (r"NMSC|NMCA", "nm", 1996, ""),
        (r"NCSC|NCCOA", "nc", 2021, ""),
        (r"ND(?: App)?", "nd", 1997, ""),
        (r"S\.D\.", "sd", 1996, ""),
        (r"ME", "me", 1997, ""),
        (r"WY", "wyo", 2004, ""),
        (r"PA Super", "pa", 1999, ""),
        (r"Guam", "guam", 1996, ""),
        (r"MP", "nmariana", 1996, ""),
        (r"TSPR", "prsupreme", 1998, ""),
        (r"Ark\.(?: App\.)?", "ark", 2009, ""),
    ))


#: The marks a record can spell as the state's reports: "2015 Vt. 75".
_SPELLED_AS_REPORTS = {"Vt.": "VT", "Me.": "ME", "N.D.": "ND", "Mont.": "MT"}


def public_domain_cite(citations, court_id: str) -> str:
    """The citation of a case by the number its own court gave it, with the
    reports it is in after that (rule 10.3.3; Indigo R11.1.1): "2016 UT 20,
    372 P.3d 629", "2021 WI 64, 397 Wis. 2d 719, 960 N.W.2d 869".  "" for a
    court that gives none."""
    clean = [
        re.sub(r"\s+", " ", re.sub(r"<[^>]+>", "", str(c or ""))).strip()
        for c in citations or []]
    court_id = undivided_court(court_id)
    for written in clean:
        written = re.sub(
            r"(?<=^(?:19|20)\d\d )(Vt\.|Me\.|N\.D\.|Mont\.)(?= \d+$)",
            lambda m: _SPELLED_AS_REPORTS[m[1]], written)
        read = neutral_cites.iter_cites(written)
        number = (read[0][2] if read and read[0][:2] == (0, len(written))
                  else written)
        for form, state, since, own in _PUBLIC_DOMAIN:
            m = form.fullmatch(number)
            if (m and court_id.startswith(state)
                    and int(m.group(1)) >= since):
                reports = (next((c for c in clean if own and own.fullmatch(c)),
                                ""),
                           next((respace_reporter_in_cite(c) for c in clean
                                 if REGIONAL_REPORTER_RE.match(c)), ""))
                return ", ".join((neutral_cites.bluebook(number),
                                  *filter(None, reports)))
    return ""


def numbered_by_court(cite: str) -> bool:
    """Whether *cite* begins with the number a court gave its opinion, which
    says the court and the year: no parenthetical repeats them."""
    first = (cite or "").split(", ", 1)[0].replace("-", " ")
    return any(form.fullmatch(first) for form, *_rest in _PUBLIC_DOMAIN)


def _numbered_since(cite: str) -> bool:
    """Whether *cite* is a number given to an opinion of the years before its
    court cited by them: "1990 OK 5"."""
    for form, _state, since, _own in _PUBLIC_DOMAIN:
        m = form.fullmatch(cite or "")
        if m:
            return int(m.group(1)) < since
    return False


def us_reports_cite(cite: str) -> str:
    """A nominative early-SCOTUS citation in its modern "U.S." form
    ("3 Dall. 386" → "3 U.S. 386", "1 Cranch 137" → "5 U.S. 137"), which
    CourtListener and static.case.law index under; "" when *cite* names no
    nominative reporter."""
    m = US_NOMINATIVE_CITE_RE.search(cite or "")
    if not m:
        return ""
    off = NOMINATIVE_US_OFFSET.get(m.group(2).lower())
    return f"{int(m.group(1)) + off} U.S. {m.group(3)}" if off is not None else ""


def official_series_cites(cite: str) -> list[str]:
    """A nominative citation in the numbered official series it was folded
    into — the U.S. Reports for the early Supreme Court reporters ("1 Cranch
    137" → "5 U.S. 137"), a state's own Reports for its early reporters ("19
    Pick. 234" → "36 Mass. 234", "4 Heisk. 20" → "51 Tenn. 20") — which is
    how CourtListener and static.case.law mostly index them.  More than one
    where an abbreviation names two states' reporters ("4 Met." is 45 Mass.
    or 61 Ky.).  A plain "Wash." in its first volumes may also be one of
    Bushrod Washington's ("2 Wash. 298" → 2 Va. 298, 2 Wash. C.C. 298; see
    citations.washington_series_cites).  [] for any other citation."""
    us = us_reports_cite(cite) or scotus_index.us_cite(cite)
    return ([us] if us else state_nominative_cites(cite)
            or washington_series_cites(cite))


def official_series_cite(cite: str) -> str:
    """The first of :func:`official_series_cites`, or ""."""
    return next(iter(official_series_cites(cite)), "")


# The docket line a report prints under the caption: "No. 25-52.",
# "Nos. 24-1287, 25-250.", "No. 24A1007 24-1177."  Consolidated dockets keep
# only the first — rule 10.8.1(b) cites one.
DOCKET_LINE_RE = re.compile(
    r"^Nos?\.\s*(\d{1,3}[-‐‑–—]\d{1,5}|\d{2,3}A\d{1,5})", re.IGNORECASE)
# "Decided November 24, 2025." on its own line under the docket.
DECIDED_LINE_RE = re.compile(
    r"\b(?:Decided|Filed|Released|Entered)\b[^A-Za-z0-9]{0,4}"
    r"(January|February|March|April|May|June|July|August|September|"
    r"October|November|December)\s+(\d{1,2}),?\s+(1[6-9]\d{2}|20\d{2})",
    re.IGNORECASE,
)
# …or the date alone, as an order is headed: "October 20, 2025." under
# "Supreme Court of the United States."
DATE_LINE_RE = re.compile(
    r"\W*(January|February|March|April|May|June|July|August|September|"
    r"October|November|December)\s+(\d{1,2}),?\s+(1[6-9]\d{2}|20\d{2})\W*",
    re.IGNORECASE)
#: Bluebook table T12: the months, as a citation abbreviates them.
T12_MONTHS = {
    "january": "Jan.", "february": "Feb.", "march": "Mar.", "april": "Apr.",
    "may": "May", "june": "June", "july": "July", "august": "Aug.",
    "september": "Sept.", "october": "Oct.", "november": "Nov.",
    "december": "Dec.",
}


def _docket_lines(blocks: list) -> "list[str]":
    """The lines at the head of an opinion that can give its docket number
    and its date: the centered ones, and the one line of a slip opinion that
    has both ("No. 25-459. Argued October 14, 2026—Decided December 9, 2026"),
    which CourtListener's text sets as a paragraph."""
    lines = []
    for b in (blocks or [])[:16]:
        line = re.sub(r"\s+", " ", b.text()).strip()
        if getattr(b, "kind", "") in ("center", "heading") or (
                len(line) < 200 and DOCKET_LINE_RE.match(line)
                and DECIDED_LINE_RE.search(line)):
            lines.append(line)
    return lines


def docket_cite(item: dict, blocks: list) -> str:
    """The "No. 25-52" a not-yet-reported opinion is cited by (rule
    10.8.1(b)), from the opinion's own docket line or the search result."""
    for line in _docket_lines(blocks):
        m = DOCKET_LINE_RE.match(line)
        if m:
            return f"No. {m.group(1).replace('‐', '-').replace('–', '-')}"
    raw = re.sub(r"\s+", " ", str(item.get("docketNumber")
                                  or item.get("docket_number") or "")).strip()
    m = DOCKET_LINE_RE.match(raw) or DOCKET_LINE_RE.match(f"No. {raw}")
    return f"No. {m.group(1)}" if m else ""


def decision_date(item: dict, blocks: list) -> str:
    """The day of decision ("2025-11-24"), from the opinion's "Decided …"
    line, or the date an order is headed by, else the search result's filing
    date.  "" when only a year is known."""
    lines = _docket_lines(blocks)
    # (The first date alone, past which one may be a rehearing's.)
    for m in ([DECIDED_LINE_RE.search(line) for line in lines]
              + [DATE_LINE_RE.fullmatch(line) for line in lines]):
        if m:
            month = list(T12_MONTHS).index(m.group(1).lower()) + 1
            return f"{m.group(3)}-{month:02}-{int(m.group(2)):02}"
    filed = str(item.get("dateFiled") or item.get("date_filed") or "")
    m = re.match(r"\d{4}-\d{2}-\d{2}", filed)
    return m.group() if m else ""


def decision_date_paren(item: dict, blocks: list) -> str:
    """The same as a citation parenthetical prints it, "Nov. 24, 2025"; "" when
    only a year is known: a bare year belongs to a reported citation, not a
    docket one."""
    decided = decision_date(item, blocks)
    if not decided:
        return ""
    year, month, day = decided.split("-")
    return f"{list(T12_MONTHS.values())[int(month) - 1]} {int(day)}, {year}"


def citation_search_variants(query: str) -> tuple[str, ...]:
    """Equivalent citation spellings, with the query as entered first.

    Search services do not agree on which side of a dual citation they index:
    a user may type ``8 Wall. 168`` while CourtListener or Google Scholar only
    recognizes ``75 U.S. 168``.  Washington opinions likewise alternate
    between ``Wash. 2d`` and ``Wn. 2d``.  Preserve surrounding case-name and
    pincite text so a full query remains just as specific, and retain the typed
    form as the authoritative first attempt.
    """
    query = re.sub(r"\s+", " ", query or "").strip()
    if not query:
        return ()
    variants = list(reporter_citation_variants(query))
    for pattern in (US_NOMINATIVE_CITE_RE, STATE_NOMINATIVE_CITE_RE):
        m = pattern.search(query)
        for official in (official_series_cites(m.group(0)) if m else ()):
            expanded = query[:m.start()] + official + query[m.end():]
            if expanded not in variants:
                variants.append(expanded)
    variants += [way for way in neutral_cites.variants(query)
                 if way not in variants]
    return tuple(variants)


def link_cite(text: str, short_cite_index) -> tuple[str, str]:
    """(reporter cite, pincite) for a cited-case hyperlink's text, recognizing
    the old nominative SCOTUS reporters the standard parser misses ("Calder v.
    Bull, 3 Dall. 386, 388" → ("3 Dall. 386", "388")) so a Scholar link Google
    can't open can still be located on CourtListener or static.case.law."""
    cite, pin = cite_target_from_text(text, short_cite_index)
    if cite:
        return cite, pin
    plain = re.sub(r"<[^>]+>", "", text or "")
    m = US_NOMINATIVE_CITE_RE.search(plain)
    if m:
        rep = NOMINATIVE_CANON.get(m.group(2).lower(), m.group(2))
        cite = f"{m.group(1)} {rep} {m.group(3)}"
        pm = re.match(r"[\s,]+(\d{1,5})\b", plain[m.end():])
        return cite, (pm.group(1) if pm else "")
    return "", ""


# CAP writes the Supreme Court's abbreviation as "U.S."; the app's own id for
# it is "scotus", which is also what gives the badge its accent colour.
CAP_SCOTUS_RE = re.compile(
    r"^(?:U\.\s?S\.|Supreme Court of the United States)$", re.IGNORECASE)


# Federal Appendix reporter: "F. App'x", "F.App'x", "Fed. Appx.", etc.
# (straight or typographic apostrophe).  These cases are scans — Google Scholar
# rarely has the text — so the app opens them straight on the official PDF.
FED_APPX_RE = re.compile(r"F(?:ed)?\.?\s*App['’]?x\.?", re.IGNORECASE)
# A Federal Cases citation, however the reporter is written: "17 F. Cas. 144",
# "17 Fed. Cas. 144", "17 F.Cas. 144".
FED_CAS_CITE_RE = re.compile(r"^\s*\d+\s+F(?:ed)?\.\s?Cas\.\s+\d+",
                              re.IGNORECASE)
# The Federal Reporter's first series ("183 F. 704"), not its later ones.
FED_FIRST_SERIES_RE = re.compile(r"^\s*(\d{1,3})\s+F\.\s?(\d{1,4})(?!\w)")
#: Where Google Scholar's copies of the lower federal courts' decisions begin.
SCHOLAR_FEDERAL_FROM = 1923


def scholar_lacks(cite: str, year: str = "") -> bool:
    """Whether Google Scholar is known to hold no copy of the case at *cite*:
    a lower federal court's decision from before its coverage of them begins
    — the Federal Cases and the circuit reporters reprinted in them ("12
    Blatchf. 553"), and the Federal Reporter's first series up to 1922
    ("Loeb v. Eastman Kodak Co., 183 F. 704 (3d Cir. 1910)", searched for in
    vain; for "85 F. 271" Scholar answers with the Supreme Court's opinion
    that reviewed it).  Without a year, the first series' volumes through 280
    are the ones decided before 1923."""
    cite = (cite or "").split("@", 1)[0]
    if FED_CAS_CITE_RE.search(cite):
        return True
    m = CITE_PARSE_RE.match(cite.strip())
    if m and is_federal_nominative(m.group(2)):
        return True
    first = FED_FIRST_SERIES_RE.match(cite)
    if not first:
        return False
    y = str(year or "")[:4]
    if y.isdigit():
        return int(y) < SCHOLAR_FEDERAL_FROM
    return int(first.group(1)) <= 280


def item_is_fed_appx(item: dict) -> bool:
    """True if any citation on a search-result item is to the Federal Appendix."""
    return fed_appx_cite(item) is not None


def fed_appx_cite(item: dict) -> Optional[str]:
    """The Federal Appendix citation on an item (HTML-stripped), or None."""
    raw = (item or {}).get("citation")
    cites = raw if isinstance(raw, list) else [raw] if raw else []
    for c in cites:
        if FED_APPX_RE.search(str(c)):
            return re.sub(r"<[^>]+>", "", str(c)).strip()
    return None


#: The regional reporters, which print only state courts' opinions.
REGIONAL_REPORTER_RE = re.compile(
    r"^\s*\d{1,4}\s+(?:A|N\.\s?E|N\.\s?W|P|S\.\s?E|S\.\s?W|So)\.\s?"
    r"(?:2d|3d|4th)?\s+\d{1,5}\b")
