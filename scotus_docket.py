"""Filtered Supreme Court docket briefs from the Court and SCOTUSblog.

The Court's public docket is authoritative for modern electronic filings and
usually exposes a separate petition appendix.  SCOTUSblog mirrors those modern
dockets and also preserves older case-file pages containing merits and cert
briefs.  This module combines both sources, removes duplicate links, and keeps
only the filings useful to an opinion reader:

* an in-forma-pauperis motion, cert petition (or jurisdictional statement),
  and the petition appendix;
* brief in opposition/response, cert reply, and cert-stage amicus briefs;
* joint appendix and party, reply, and amicus briefs on the merits.
* the oral-argument transcript, when the case page links one.

It deliberately omits certificates, proofs of service, extension motions,
waivers, orders, transcripts, records, and other docket administration.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Iterable, Optional
from urllib.parse import quote_plus, unquote, urlencode, urljoin, urlsplit

try:
    import requests
    from bs4 import BeautifulSoup
except ImportError as exc:  # pragma: no cover
    raise ImportError(
        "scotus_docket requires 'requests' and 'beautifulsoup4'."
    ) from exc


COURT_DOCKET_URL = (
    "https://www.supremecourt.gov/docket/docketfiles/html/public/{docket}.html"
)
#: Where the dockets of earlier Terms are: the file, and the page of the site
#: that shows it.
OLD_DOCKET_FILE_URL = "https://www.supremecourt.gov/docketfiles/{docket}.htm"
OLD_DOCKET_PAGE_URL = (
    "https://www.supremecourt.gov/search.aspx?filename=/docketfiles/"
    "{docket}.htm"
)
#: The first Term the Court has dockets online for — most of that one's, and
#: SCOTUSblog none from before it — and the last with any in the old files.
FIRST_TERM_ONLINE, LAST_TERM_IN_OLD_FILES = 2000, 2016
#: The most years from a case's filing to its decision.
_LONGEST_PENDING = 8
#: The most docket numbers of one case that are looked for.
_MOST_DOCKETS = 4
SCOTUSBLOG_SEARCH_URL = (
    "https://www.scotusblog.com/search/?q={query}&tab=cases"
)
SCOTUSBLOG_ROOT = "https://www.scotusblog.com/"
# SCOTUSblog's browser search is backed by a public, search-only Typesense key
# shipped in its client bundle.  The normal HTML search page is retained as a
# fallback in case SCOTUSblog moves search back to server-rendered results.
SCOTUSBLOG_TYPESENSE_HOST = "xae1s5dwogtni6f9p.a1.typesense.net"
SCOTUSBLOG_TYPESENSE_KEY = "zdhnHhyXyCBZHvm2UqvABAXXflePyMzq"
SCOTUSBLOG_CASE_QUERY_FIELDS = (
    "title,docket_number,docket_number_compact,petitioner,respondent,"
    "holding,issue,summary"
)
BOOKLET_COLOR_CHART_URL = (
    "https://www.supremecourt.gov/casehand/BookletFormatSpecificChart2026.pdf"
)

# The current SCOTUSblog palette.  Its legend links to the Supreme Court's
# booklet-format chart and applies these colors to the corresponding filings.
COVER_COLORS = {
    "white": "#ffffff",
    "orange": "#ff8432",
    "tan": "#dbc3a3",
    "cream": "#ffffd6",
    "light_blue": "#add6d6",
    "light_red": "#da6b6b",
    "yellow": "#ffffad",
    "light_green": "#add6ad",
    "dark_green": "#32ad84",
    "gray": "#dddddd",
}

_TIMEOUT = 25
# A caller's session may advertise a content coding its ``requests`` install
# cannot decode; SCOTUSblog honors Brotli, and an undecodable case page parses
# as a case with no briefs rather than as a failed fetch.  Every request from
# this module asks only for codings this install can actually read.
_ACCEPT_ENCODING = getattr(
    requests.utils, "DEFAULT_ACCEPT_ENCODING", "gzip, deflate",
)
_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64; rv:144.0) "
    "Gecko/20100101 Firefox/144.0"
)
_DASH_RE = re.compile(r"[\u2010-\u2015\u2212]")
_DOCKET_RE = re.compile(
    r"\b(?:\d{1,3}-\d{1,5}|\d{1,3}[A-Z]\d{1,5})\b", re.IGNORECASE
)
#: An original case's number as the site has it, and as it is printed.
_ORIGINAL_RE = re.compile(r"22O\d{1,3}", re.IGNORECASE)
_ORIGINAL_PRINTED_RE = re.compile(r"\b(\d{1,3}),?\s+ORIG\b")
_DATE_RE = re.compile(
    r"^(Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)"
    r"[a-z]*\s+\d{1,2},?\s+\d{4}$",
    re.IGNORECASE,
)
_EXCLUDED_LINK_RE = re.compile(
    r"certificate|proof of service|blanket consent|waiver|cover letter",
    re.IGNORECASE,
)
_GRANT_RE = re.compile(
    r"\b(?:petition (?:is )?granted|certiorari granted|"
    r"probable jurisdiction (?:is )?noted|set for (?:oral )?argument|"
    r"postponed to (?:the )?hearing on the merits)\b",
    re.IGNORECASE,
)
# "Argued. For petitioner: ... as amicus curiae, supporting the petitioner.
# For respondents: ..." records the sitting, not a filing.  SCOTUSblog hangs
# its Oyez argument page off that row, and the counsel list names both sides
# and often an amicus, so it otherwise reads as a merits amicus brief.
_ARGUMENT_SESSION_RE = re.compile(r"argued\b", re.IGNORECASE)
_BRIEF_COVER_CLASS_RE = re.compile(r"\bbg-brief-([\w-]+)\b")
_MERITS_COVER_HINTS = {
    "light_blue", "light_red", "yellow", "light_green", "dark_green",
}


@dataclass(frozen=True)
class DocketDocument:
    """One brief or appendix retained from a case docket."""

    stage: str
    kind: str
    label: str
    url: str
    cover: str
    date: str = ""
    docket: str = ""
    source: str = ""


@dataclass
class CaseDocket:
    """The filtered filings and full-docket source links for one opinion."""

    documents: list[DocketDocument]
    dockets: tuple[str, ...]
    official_urls: tuple[str, ...]
    scotusblog_url: str = ""


def _clean(value: str) -> str:
    return re.sub(
        r"\s+", " ", (value or "").replace("\xa0", " ")
    ).strip()


def normalize_docket(value: str) -> str:
    """Return one docket token using the Court site's URL spelling."""

    text = re.sub(r"\s+", "", _DASH_RE.sub("-", str(value or ""))).upper()
    match = _DOCKET_RE.search(text)
    return match.group(0).upper() if match else ""


def docket_tokens(values: str | Iterable[str]) -> tuple[str, ...]:
    """Extract distinct Supreme Court docket numbers, preserving input order."""

    if isinstance(values, str):
        values = (values,)
    out: list[str] = []
    seen: set[str] = set()
    for value in values:
        normalized = _ORIGINAL_PRINTED_RE.sub(
            r"22O\1", _DASH_RE.sub("-", str(value or "")).upper())
        for match in _DOCKET_RE.finditer(normalized):
            token = normalize_docket(match.group(0))
            if token and token not in seen:
                seen.add(token)
                out.append(token)
    return tuple(out)


def docket_term(docket: str) -> Optional[int]:
    """The Term *docket* was filed in, by its first two digits: 2008 for
    "08-205".  None for an original case ("22O141"), whose 22 is none."""
    token = normalize_docket(docket)
    if not token or _ORIGINAL_RE.fullmatch(token):
        return None
    year = int(re.match(r"\d+", token).group(0)) % 100
    return year + (1900 if year >= 60 else 2000)


def _court_addresses(docket: str) -> "list[tuple[str, str]]":
    """Where the Court may have *docket*, the likeliest first: the file to
    ask for, and the page that shows it to a reader.  None for a Term whose
    dockets are not online.

    A docket stayed where it was first put until it was next added to: one
    of the 2016 Term may be at either, and No. 08-1521 (McDonald v. City of
    Chicago) is among the new ones."""
    token = normalize_docket(docket)
    term = docket_term(token)
    if not token or (term is not None and term < FIRST_TERM_ONLINE):
        return []
    new = COURT_DOCKET_URL.format(docket=token)
    old = token.lower()
    addresses = [(new, new)]
    if term is not None and term <= LAST_TERM_IN_OLD_FILES:
        addresses.insert(0 if term < LAST_TERM_IN_OLD_FILES else 1, (
            OLD_DOCKET_FILE_URL.format(docket=old),
            OLD_DOCKET_PAGE_URL.format(docket=old)))
    return addresses


def official_docket_url(docket: str) -> str:
    """The page *docket* is most likely on, nobody having been asked."""
    return next((page for _file, page in _court_addresses(docket)), "")


def case_dockets(numbers: str, cites: Iterable[str] = (), name: str = "",
                 year: str = "", front_matter: str = "") -> tuple[str, ...]:
    """The docket numbers of a case that may be online: those its record
    gives (*numbers*), or else the index of the Court's cases by its *cites*,
    or its own *front_matter*.  A number no case decided in *year* can have
    had is none of its: an old opinion's "Nos. 12-13"."""
    tokens = docket_tokens(numbers)
    if not tokens:
        import scotus_index
        case = scotus_index.opinion_at(*cites, name=name)
        tokens = docket_tokens(case.docket if case else "")
        year = year or (case.date[:4] if case else "")
    if not tokens and front_matter:
        from citations import docket_numbers_in
        tokens = docket_tokens(docket_numbers_in(front_matter))

    def may_be(token: str) -> bool:
        term = docket_term(token)
        return bool(_court_addresses(token)) and (
            term is None or not year.isdigit()
            or term <= int(year) <= term + _LONGEST_PENDING)

    return tuple(filter(may_be, tokens))


def _label(description: str, *, appendix: bool = False) -> str:
    text = _clean(description)
    text = re.sub(
        r"\s*\((?:Response due|Distributed|Rescheduled|Due)\b[^)]*\)\s*$",
        "",
        text,
        flags=re.IGNORECASE,
    )
    text = re.sub(r"\s+filed\.?\s*$", "", text, flags=re.IGNORECASE)
    motion = re.fullmatch(
        r"Motion for leave to file (?:an? )?amicus brief filed by (.+?)\.?",
        text,
        flags=re.IGNORECASE,
    )
    if motion:
        text = f"Amicus brief of {motion.group(1)}"
    if appendix:
        if re.search(r"jurisdictional statement", text, re.IGNORECASE):
            return "Appendix to jurisdictional statement"
        return "Appendix to petition for a writ of certiorari"
    return text.rstrip(".") or "Docket document"


def _document_label(
    description: str,
    kind: str,
    *,
    link_text: str = "",
) -> str:
    """A filing-specific label when one docket row contains several files."""

    combined = _clean(f"{description} {link_text}")
    if kind == "cert_ifp_motion":
        return "Motion for leave to proceed in forma pauperis"
    if kind == "cert_petition":
        if re.search(r"jurisdictional statement", combined, re.IGNORECASE):
            return "Jurisdictional statement"
        return "Petition for a writ of certiorari"
    return _label(
        description,
        appendix=(kind == "cert_appendix"),
    )


def _link_description(link_text: str, href: str) -> str:
    """Visible link text plus its decoded filename, for ambiguous Court rows."""

    filename = unquote(urlsplit(href or "").path.rsplit("/", 1)[-1])
    filename = re.sub(r"[_+.]+", " ", filename)
    return _clean(f"{link_text} {filename}")


def _cover_hint(node) -> str:
    """SCOTUSblog's ``bg-brief-*`` cover-color class, normalized."""

    classes = " ".join(node.get("class") or [])
    match = _BRIEF_COVER_CLASS_RE.search(classes)
    return match.group(1).replace("-", "_").casefold() if match else ""


def _stage_from_text(text: str, current: str) -> str:
    low = text.casefold()
    if (
        "on the merits" in low
        or "joint appendix" in low
        or "merits brief" in low
        or "briefs on the merits" in low
    ):
        return "merits"
    return current


def _support_side(text: str, side_hint: str = "") -> str:
    low = f"{text} {side_hint}".casefold()
    if re.search(r"\b(?:respondent|appellee)s?\b", low):
        return "respondent"
    if re.search(r"\b(?:petitioner|appellant)s?\b", low):
        return "petitioner"
    return "neither"


def _classify(
    description: str,
    *,
    stage: str,
    link_text: str = "",
    section: str = "",
    side_hint: str = "",
    merits_phase: str = "",
    cover_hint: str = "",
) -> Optional[tuple[str, str, str]]:
    """Return ``(stage, kind, cover)`` or ``None`` for an unwanted filing."""

    text = _clean(f"{description} {link_text} {section}")
    low = text.casefold()
    link_low = link_text.casefold()
    stage = _stage_from_text(text, stage)
    cover_hint = cover_hint.replace("-", "_").casefold()
    if cover_hint in _MERITS_COVER_HINTS:
        stage = "merits"
    section_low = section.casefold()
    if "transcript" in low and "argument" in low:
        return ("merits", "oral_argument_transcript", "plain")
    if _ARGUMENT_SESSION_RE.match(_clean(description)):
        return None
    is_amicus = (
        bool(re.search(r"\bamic(?:us|i)\b", low))
        or "amicus brief" in section_low
    )
    procedural = any(phrase in low for phrase in (
        "extend the time",
        "extension of time",
        "waiver of",
        "blanket consent",
        "certificate of",
        "proof of service",
        "distributed for conference",
        "application to extend",
        "not accepted for filing",
        "duplicate submission",
        "returned to counsel",
    )) or ("application (" in low and "petition" in low)
    includes_amicus_brief = "motion for leave to file amicus brief" in low
    rejected = any(phrase in low for phrase in (
        "not accepted for filing",
        "duplicate submission",
        "returned to counsel",
    ))
    if rejected or (procedural and not includes_amicus_brief):
        return None

    if stage == "cert":
        if re.search(
            r"\bin forma pauperis\b|\bproceed\s+ifp\b",
            link_low,
        ):
            return ("cert", "cert_ifp_motion", "white")
        if is_amicus:
            return ("cert", "cert_amicus", "cream")
        is_appendix = (
            "appendix" in link_text.casefold()
            or (
                section_low in ("cert stage", "petition stage")
                and "appendix" in description.casefold()
            )
        )
        if is_appendix and (
            "petition" in description.casefold()
            or "jurisdictional statement" in description.casefold()
            or section_low in ("cert stage", "petition stage")
        ):
            return ("cert", "cert_appendix", "white")
        if "reply" in low:
            return ("cert", "cert_reply", "tan")
        if cover_hint == "orange":
            # Older SCOTUSblog entries often say only "Brief of respondent";
            # the orange cover is the page's authoritative opposition label.
            return ("cert", "cert_opposition", "orange")
        if any(phrase in low for phrase in (
            "brief in opposition",
            "in opposition",
            "response to petition",
            "response to the petition",
            "respondent's brief in support of certiorari",
            "respondent’s brief in support of certiorari",
            "motion to dismiss or affirm",
            "motion to affirm",
        )):
            return ("cert", "cert_opposition", "orange")
        if any(phrase in low for phrase in (
            "petition for a writ of certiorari",
            "petition for writ of certiorari",
            "petition for an extraordinary writ",
            "jurisdictional statement",
        )):
            return ("cert", "cert_petition", "white")
        return None

    if "joint appendix" in low:
        return ("merits", "joint_appendix", "tan")
    if is_amicus:
        side = _support_side(text, side_hint)
        if cover_hint == "dark_green":
            side = "respondent"
        if (
            side == "neither"
            and "neither party" not in low
        ):
            if cover_hint == "light_green":
                # Light green can mean petitioner or neither, but never
                # respondent.  Filing sequence distinguishes the petitioner
                # window; after that, retain the source's "neither" signal.
                if merits_phase == "petitioner":
                    side = "petitioner"
            elif merits_phase in ("petitioner", "respondent"):
                # The Court's docket often omits the supported side from the
                # row.  Its filing sequence distinguishes the merits windows.
                side = merits_phase
        if side == "respondent":
            cover = "dark_green"
            kind = "merits_amicus_respondent"
        else:
            # Rule 33.1(g)(viii) uses light green both for petitioner/appellant
            # and for briefs supporting neither party.
            cover = "light_green"
            kind = (
                "merits_amicus_petitioner"
                if side == "petitioner"
                else "merits_amicus_neither"
            )
        return ("merits", kind, cover)
    if "reply" in low:
        return ("merits", "merits_reply", "yellow")
    if "brief" not in low and "merits brief" not in section_low:
        return None

    side = _support_side(text, side_hint)
    if cover_hint == "light_red":
        side = "respondent"
    elif cover_hint == "light_blue":
        side = "petitioner"
    if side == "respondent":
        return ("merits", "merits_respondent", "light_red")
    if side == "petitioner":
        return ("merits", "merits_petitioner", "light_blue")
    if merits_phase == "respondent":
        return ("merits", "merits_respondent", "light_red")
    if merits_phase == "petitioner":
        return ("merits", "merits_petitioner", "light_blue")
    # A true merits-stage brief with no side stated is still responsive to the
    # user's "merits stage briefing" request; tan is the Court's catch-all.
    return ("merits", "merits_other", "tan")


def parse_official_docket(
    html: str, docket: str = ""
) -> list[DocketDocument]:
    """Parse and filter a public ``supremecourt.gov`` docket page."""

    soup = BeautifulSoup(html or "", "html.parser")
    documents: list[DocketDocument] = []
    stage = "cert"
    merits_phase = ""

    for row in soup.find_all("tr"):
        was_merits = stage == "merits"
        cells = row.find_all("td", recursive=False)
        if len(cells) < 2:
            continue
        date = _clean(cells[0].get_text(" ", strip=True))
        detail = cells[1]
        description_node = BeautifulSoup(str(detail), "html.parser")
        for links in description_node.select(".documentlinks"):
            links.decompose()
        description = _clean(description_node.get_text(" ", strip=True))

        row_stage = _stage_from_text(description, stage)
        low = description.casefold()
        if row_stage == "merits":
            stage = "merits"
        if (
            stage == "merits"
            and re.search(r"\bbrief of (?:the )?(?:petitioner|appellant)", low)
            and "amic" not in low
        ):
            merits_phase = "petitioner"
        elif (
            stage == "merits"
            and re.search(r"\bbrief of (?:the )?(?:respondent|appellee)", low)
            and "amic" not in low
        ):
            merits_phase = "respondent"

        for link in detail.find_all("a", href=True):
            link_name = _clean(link.get_text(" ", strip=True))
            href = urljoin(COURT_DOCKET_URL, link.get("href"))
            if (
                not href.lower().startswith(("http://", "https://"))
                or _EXCLUDED_LINK_RE.search(link_name)
            ):
                continue
            link_description = _link_description(link_name, href)
            classified = _classify(
                description,
                stage=row_stage,
                link_text=link_description,
                merits_phase=merits_phase,
            )
            if classified is None:
                continue
            doc_stage, kind, cover = classified
            documents.append(DocketDocument(
                stage=doc_stage,
                kind=kind,
                label=_document_label(
                    description,
                    kind,
                    link_text=link_description,
                ),
                url=href,
                cover=cover,
                date=date,
                docket=normalize_docket(docket),
                source="Supreme Court",
            ))

        # The granting row normally has no document, so it must affect the
        # rows after it rather than the classification of a document in it.
        if _GRANT_RE.search(description) and not was_merits:
            stage = "merits"
            merits_phase = ""

    return documents


def find_scotusblog_case_url(
    search_html: str, dockets: str | Iterable[str]
) -> str:
    """Return the exact-docket case result from a SCOTUSblog search page."""

    wanted = set(docket_tokens(dockets))
    if not wanted:
        return ""
    soup = BeautifulSoup(search_html or "", "html.parser")
    for link in soup.find_all("a", href=True):
        href = urljoin(SCOTUSBLOG_ROOT, link.get("href"))
        path = urlsplit(href).path.rstrip("/")
        if not re.fullmatch(r"/cases/(?:case-files/)?[^/]+", path):
            continue
        text = _clean(link.get_text(" ", strip=True))
        if wanted.intersection(docket_tokens(text)):
            return href
    return ""


def find_scotusblog_case_url_json(
    payload: dict, dockets: str | Iterable[str]
) -> str:
    """Return the exact-docket case URL from a Typesense search response."""

    wanted = set(docket_tokens(dockets))
    if not wanted or not isinstance(payload, dict):
        return ""
    for hit in payload.get("hits") or []:
        document = hit.get("document") if isinstance(hit, dict) else {}
        if not isinstance(document, dict):
            continue
        found = set(docket_tokens((
            str(document.get("docket_number") or ""),
            str(document.get("docket_number_compact") or ""),
        )))
        if not wanted.intersection(found):
            continue
        slug = _clean(str(document.get("slug") or "")).strip("/")
        if slug:
            return urljoin(SCOTUSBLOG_ROOT, f"/cases/{slug}/")
    return ""


def _valid_document_url(href: str, base_url: str) -> str:
    url = urljoin(base_url, href or "")
    parts = urlsplit(url)
    if parts.scheme not in ("http", "https") or "." not in (parts.hostname or ""):
        return ""
    if _canonical_url(url) == _canonical_url(base_url):
        return ""
    decoded_path = unquote(parts.path).casefold()
    if any(phrase in decoded_path for phrase in (
        "certificate of compliance",
        "certificate of word count",
        "proof of service",
        "affidavit of service",
    )):
        return ""
    return url


def _timeline_documents(
    soup: BeautifulSoup, base_url: str, docket: str
) -> list[DocketDocument]:
    """Parse SCOTUSblog's current color-coded proceedings timeline."""

    documents: list[DocketDocument] = []
    stage = "cert"
    merits_phase = ""
    timeline_nodes = soup.select('[class*="bg-brief-"]')
    for node in timeline_nodes:
        was_merits = stage == "merits"
        classes = " ".join(node.get("class") or [])
        if not re.search(r"\bbg-brief-[\w-]+\b", classes):
            continue
        cover_hint = _cover_hint(node)
        description = ""
        date = ""
        for child in node.find_all(["span", "p"], recursive=True):
            text = _clean(child.get_text(" ", strip=True))
            if not text:
                continue
            if not date and _DATE_RE.fullmatch(text):
                date = text
            elif len(text) > len(description):
                description = text
        if not description:
            description = _clean(node.get_text(" ", strip=True))
            if date and description.startswith(date):
                description = _clean(description[len(date):])

        row_stage = _stage_from_text(description, stage)
        if cover_hint in _MERITS_COVER_HINTS:
            row_stage = "merits"
        low = description.casefold()
        if row_stage == "merits":
            stage = "merits"
        if (
            stage == "merits"
            and re.search(r"\bbrief of (?:the )?(?:petitioner|appellant)", low)
            and "amic" not in low
        ):
            merits_phase = "petitioner"
        elif (
            stage == "merits"
            and re.search(r"\bbrief of (?:the )?(?:respondent|appellee)", low)
            and "amic" not in low
        ):
            merits_phase = "respondent"

        href = _valid_document_url(node.get("href"), base_url)
        if href:
            classified = _classify(
                description,
                stage=row_stage,
                merits_phase=merits_phase,
                cover_hint=cover_hint,
            )
            if classified is not None:
                doc_stage, kind, cover = classified
                documents.append(DocketDocument(
                    stage=doc_stage,
                    kind=kind,
                    label=_document_label(description, kind),
                    url=href,
                    cover=cover,
                    date=date,
                    docket=normalize_docket(docket),
                    source="SCOTUSblog",
                ))
        if _GRANT_RE.search(description) and not was_merits:
            stage = "merits"
            merits_phase = ""
    return documents


def _archive_section_kind(heading: str) -> str:
    low = heading.casefold()
    if "cert" in low or "petition stage" in low:
        return "cert"
    if "amicus" in low and "brief" in low:
        return "merits_amicus"
    if "merit" in low and "brief" in low:
        return "merits"
    return ""


def _archived_documents(
    soup: BeautifulSoup, base_url: str, docket: str
) -> list[DocketDocument]:
    """Parse the headed brief lists on legacy SCOTUSblog case-file pages."""

    documents: list[DocketDocument] = []
    for heading in soup.find_all(re.compile(r"^h[1-6]$")):
        section = _clean(heading.get_text(" ", strip=True))
        section_kind = _archive_section_kind(section)
        if not section_kind:
            continue
        side_hint = ""
        for sibling in heading.next_siblings:
            tag_name = getattr(sibling, "name", None)
            if tag_name and re.fullmatch(r"h[1-6]", tag_name):
                break
            if tag_name == "p":
                hint = _clean(sibling.get_text(" ", strip=True))
                if re.fullmatch(
                    r"(?:petitioner|appellant|respondent|appellee|neither party)",
                    hint,
                    flags=re.IGNORECASE,
                ):
                    side_hint = hint
            if tag_name not in ("ul", "ol"):
                continue
            for link in sibling.find_all("a", href=True):
                label = _clean(link.get_text(" ", strip=True))
                href = _valid_document_url(link.get("href"), base_url)
                if not label or not href:
                    continue
                stage = "cert" if section_kind == "cert" else "merits"
                classified = _classify(
                    label,
                    stage=stage,
                    section=section,
                    side_hint=side_hint,
                )
                if classified is None:
                    continue
                doc_stage, kind, cover = classified
                documents.append(DocketDocument(
                    stage=doc_stage,
                    kind=kind,
                    label=_document_label(label, kind),
                    url=href,
                    cover=cover,
                    docket=normalize_docket(docket),
                    source="SCOTUSblog",
                ))
    return documents


def _transcript_documents(
    soup: BeautifulSoup, base_url: str, docket: str
) -> list[DocketDocument]:
    """Find the official oral-argument transcript linked in case metadata."""

    documents: list[DocketDocument] = []
    for link in soup.find_all("a", href=True):
        href = _valid_document_url(link.get("href"), base_url)
        if not href or not re.search(
            r"/oral_arguments/argument_transcripts/[^?#]+\.pdf(?:[?#].*)?$",
            href,
            flags=re.IGNORECASE,
        ):
            continue
        documents.append(DocketDocument(
            stage="merits",
            kind="oral_argument_transcript",
            label="Oral argument transcript",
            url=href,
            cover="plain",
            docket=normalize_docket(docket),
            source="SCOTUSblog",
        ))
    return documents


def parse_scotusblog_case(
    html: str, base_url: str, docket: str = ""
) -> list[DocketDocument]:
    """Parse either a current timeline or an archived SCOTUSblog case page."""

    soup = BeautifulSoup(html or "", "html.parser")
    current = _timeline_documents(soup, base_url, docket)
    archived = _archived_documents(soup, base_url, docket)
    transcripts = _transcript_documents(soup, base_url, docket)
    return _dedupe_and_order(current + archived + transcripts)


def _canonical_url(url: str) -> str:
    parts = urlsplit(url or "")
    key = (
        f"{(parts.hostname or '').casefold()}"
        f"{unquote(parts.path).rstrip('/').casefold()}"
    )
    return f"{key}?{parts.query}" if parts.query else key


def _dedupe_and_order(
    documents: Iterable[DocketDocument],
) -> list[DocketDocument]:
    seen: set[str] = set()
    unique: list[DocketDocument] = []
    for document in documents:
        key = _canonical_url(document.url)
        if not key or key in seen:
            continue
        seen.add(key)
        unique.append(document)
    order = {"cert": 0, "merits": 1}
    return sorted(unique, key=lambda doc: order.get(doc.stage, 2))


def _session_get(session, url: str) -> str:
    try:
        response = session.get(
            url,
            timeout=_TIMEOUT,
            headers={"Accept-Encoding": _ACCEPT_ENCODING},
        )
        if int(getattr(response, "status_code", 200)) != 200:
            return ""
        return str(getattr(response, "text", "") or "")
    except Exception as exc:
        print(f"[scotus-docket] a page of the Supreme Court's: {exc}")
        return ""


def _session_get_json(session, url: str, *, headers: Optional[dict] = None) -> dict:
    try:
        response = session.get(
            url,
            timeout=_TIMEOUT,
            headers={"Accept-Encoding": _ACCEPT_ENCODING, **(headers or {})},
        )
        if int(getattr(response, "status_code", 200)) != 200:
            return {}
        data = response.json()
        return data if isinstance(data, dict) else {}
    except Exception as exc:
        print(f"[scotus-docket] a docket of the Supreme Court's: {exc}")
        return {}


def _scotusblog_case_url(session, docket: str) -> Optional[str]:
    """SCOTUSblog's page on the case, "" without one, or None when it did not
    say."""
    params = urlencode({
        "q": docket,
        "query_by": SCOTUSBLOG_CASE_QUERY_FIELDS,
        "query_by_weights": "6,8,8,6,6,2,2,1",
        "page": "1",
        "per_page": "10",
        "sort_by": "_text_match:desc,display_date:desc",
    })
    api_url = (
        f"https://{SCOTUSBLOG_TYPESENSE_HOST}:443/"
        f"collections/cases/documents/search?{params}"
    )
    payload = _session_get_json(
        session,
        api_url,
        headers={"X-TYPESENSE-API-KEY": SCOTUSBLOG_TYPESENSE_KEY},
    )
    found = find_scotusblog_case_url_json(payload, (docket,))
    if found or "hits" in payload:
        return found

    search_url = SCOTUSBLOG_SEARCH_URL.format(query=quote_plus(docket))
    html = _session_get(session, search_url)
    return find_scotusblog_case_url(html, (docket,)) if html else None


@dataclass(frozen=True)
class DocketPages:
    """The pages there are on a case's docket: the Court's, as (number,
    address), and SCOTUSblog's.  Not *certain* where a site did not answer,
    and may have one yet."""

    court: tuple = ()
    scotusblog_url: str = ""
    certain: bool = True

    def __bool__(self) -> bool:
        return bool(self.court or self.scotusblog_url)


def _is_there(session, url: str) -> Optional[bool]:
    """Whether the Court's site has *url*; None if it did not say."""
    try:
        status = int(session.head(
            url, timeout=_TIMEOUT, allow_redirects=True).status_code)
    except Exception as exc:
        print(f"[scotus-docket] asking for a docket: {exc}")
        return None
    return True if status == 200 else False if status in (404, 410) else None


def find_docket_pages(dockets: str | Iterable[str], *, session=None,
                      any_will_do: bool = False) -> DocketPages:
    """Which pages there are on the case of these *dockets*; the first found,
    where *any_will_do*.  Nobody is asked for a Term that has none online."""
    tokens = [token for token in docket_tokens(dockets)
              if _court_addresses(token)][:_MOST_DOCKETS]
    session = session or _new_session()
    court, certain = [], True
    for token in tokens:
        for file, page in _court_addresses(token):
            there = _is_there(session, file)
            certain = certain and there is not None
            if there:
                court.append((token, page))
                break
        if court and any_will_do:
            return DocketPages(tuple(court))
    blog = ""
    for token in tokens:
        blog = _scotusblog_case_url(session, token)
        certain = certain and blog is not None
        if blog:
            break
    return DocketPages(tuple(court), blog or "", certain)


def _new_session():
    session = requests.Session()
    session.headers.update({"User-Agent": _UA})
    return session


def fetch_case_docket(
    dockets: str | Iterable[str],
    *,
    name: str = "",
    session=None,
) -> CaseDocket:
    """Fetch, merge, and filter all available docket briefs for a case.

    ``name`` is accepted for caller/API clarity but exact docket numbers drive
    discovery so a common caption can never select the wrong case.
    """

    del name  # exact docket matching is intentionally the only lookup key
    tokens = docket_tokens(dockets)
    session = session or _new_session()

    official_urls: list[str] = []       # "" for one that is not there
    documents: list[DocketDocument] = []
    for token in tokens:
        for file, page in _court_addresses(token):
            html = _session_get(session, file)
            if html:
                official_urls.append(page)
                documents.extend(parse_official_docket(html, token))
                break
        else:
            official_urls.append("")

    scotusblog_url: Optional[str] = ""
    for token in filter(_court_addresses, tokens):
        scotusblog_url = _scotusblog_case_url(session, token)
        if scotusblog_url:
            page_html = _session_get(session, scotusblog_url)
            if page_html:
                documents.extend(
                    parse_scotusblog_case(page_html, scotusblog_url, token)
                )
            break

    return CaseDocket(
        documents=_dedupe_and_order(documents),
        dockets=tokens,
        official_urls=tuple(official_urls),
        scotusblog_url=scotusblog_url or "",
    )
