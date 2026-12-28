"""Fetch and parse Code of Federal Regulations sections from the eCFR
(www.ecfr.gov), the GPO/OFR's continuously updated official edition.

The versioner API serves one section as XML:

    https://www.ecfr.gov/api/versioner/v1/full/{date}/title-{T}.xml
        ?part={P}&section={S}

with {date} taken from /api/versioner/v1/titles.json ("up_to_date_as_of").
A section's human-readable page supplies the eCFR's authoritative
``indent-N`` classes and inline emphasis.  The XML endpoint supplies source
credits and remains the formatting fallback; because its <P>/<FP> elements do
not mark indentation, that fallback infers nesting from the enumerators using
the CFR drafting convention (a) -> (1) -> (i) -> (A) -> (1) -> (i).

``parse_section_xml`` emits the same (kind, indent, text) stream as
``us_code.parse_section`` so one viewer window renders both sources.
"""

from __future__ import annotations

import datetime as _dt
import html as _html
import re
import threading
import xml.etree.ElementTree as _ET
from dataclasses import dataclass, field
from html.parser import HTMLParser as _HTMLParser

# ---------------------------------------------------------------------------
# Citation recognition
# ---------------------------------------------------------------------------

# "29 C.F.R. § 1614.105(a)(1)", "40 CFR 261.4(b)", "12 C. F. R. §226.18".
# The dotted part.section number is required, so "29 C.F.R. Part 1910"
# (a whole part, often enormous) is deliberately not matched.
CFR_CITE_RE = re.compile(
    r"\b(\d{1,2})\s+C\.?\s?F\.?\s?R\.?\s*"
    r"(?:§§?|[Ss]ec(?:tions?)?\.?)?\s*"
    r"(\d+[a-zA-Z]?\.\d+[a-zA-Z0-9]*"
    r"(?:[-–—]\d+[a-zA-Z0-9]*(?:\.\d+[a-zA-Z0-9]*)*)?)"
    r"((?:\s?\((?:\d{1,3}|[ivxIVX]{2,4}|[a-zA-Z]{1,3})\))*)"
)


def cite_spec(m: re.Match) -> str:
    """Compact "title:section:sub,sub" spec from a CFR_CITE_RE match."""
    section = m.group(2).replace("–", "-").replace("—", "-")
    subs = re.findall(r"\(([^)]+)\)", m.group(3) or "")
    return f"{m.group(1)}:{section}:{','.join(subs)}"


def spec_label(spec: str) -> str:
    title, section, subs = spec.split(":", 2)
    tail = "".join(f"({s})" for s in subs.split(",") if s)
    return f"{title} C.F.R. § {section}{tail}"


# ---------------------------------------------------------------------------
# Fetching
# ---------------------------------------------------------------------------

_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/124.0 Safari/537.36"
    ),
    "Accept": "application/xml",
}
_HTML_HEADERS = {
    **_HEADERS,
    "Accept": "text/html,application/xhtml+xml",
}

_API = "https://www.ecfr.gov/api/versioner/v1"


@dataclass
class CfrSection:
    title: str
    section: str
    url: str          # human-readable eCFR page, for "Open in Browser"
    date: str         # the issue date the text reflects
    paras: list[tuple[str, int, str]] = field(default_factory=list)
    # Inline style ranges per paragraph: (start, end, bold|italic|bolditalic).
    # Keeping these separate preserves the shared three-field ``paras``
    # contract used by the other statute sources and older saved records.
    para_styles: list[list[tuple[int, int, str]]] = field(default_factory=list)
    site_formatting: bool = False
    # Where the section sits in its title, outermost first, as (unit id,
    # label): [("29", "Title 29"), ("29/chapter:XIV", "Chapter XIV"), …] —
    # each a table of contents the viewer can show (see load_unit).
    crumbs: list[tuple[str, str]] = field(default_factory=list)

    @property
    def label(self) -> str:
        return f"{self.title} C.F.R. § {self.section}"

    @property
    def source_name(self) -> str:
        return "eCFR (GPO/OFR)"

    @property
    def source_note(self) -> str:
        return f"eCFR official edition, current as of {self.date}"

    def bluebook_cite(self, subs: tuple = ()) -> str:
        """Bluebook citation (rule 14.2): C.F.R. cites carry the year of
        the edition cited — here the eCFR currency date's year."""
        tail = "".join(f"({s})" for s in subs)
        return f"{self.title} C.F.R. § {self.section}{tail} ({self.date[:4]})"

    @property
    def kind(self) -> str:
        return "cfr"

    def neighbors(self) -> tuple[tuple[str, str] | None,
                                 tuple[str, str] | None]:
        """Adjacent sections in the title, from the (cached) structure
        tree.  Network failures simply yield (None, None)."""
        try:
            order = _section_order(self.title, self.date)
            i = order.index(self.section)
        except Exception as exc:
            print(f"[ecfr] the sections beside {self.section}: {exc}")
            return None, None
        prev = (self.title, order[i - 1]) if i > 0 else None
        nxt = (self.title, order[i + 1]) if i + 1 < len(order) else None
        return prev, nxt


_dates: dict[str, str] = {}
_cache: dict[tuple[str, str], CfrSection] = {}
_lock = threading.Lock()


def _issue_date(title: str) -> str:
    """Latest issue date for a title from titles.json; today on failure."""
    with _lock:
        if title in _dates:
            return _dates[title]
    date = _dt.date.today().isoformat()
    try:
        import requests

        resp = requests.get(f"{_API}/titles.json", headers=_HEADERS,
                            timeout=20)
        resp.raise_for_status()
        for entry in resp.json().get("titles", []):
            if str(entry.get("number")) == str(int(title)):
                date = (entry.get("up_to_date_as_of")
                        or entry.get("latest_issue_date") or date)
                break
    except Exception as exc:
        # fall back to today; the full endpoint accepts recent dates
        print(f"[ecfr] the date title {title} is current to: {exc}")
    with _lock:
        _dates[title] = date
    return date


class SectionNotFound(RuntimeError, LookupError):
    """The CFR has no such section — as against eCFR failing to answer,
    which stays a plain RuntimeError."""


def load_section(title: str, section: str) -> CfrSection:
    """Fetch and parse a CFR section, cached.  For a range ("1.1-1.5"),
    falls back to the first section.  Raises RuntimeError on failure."""
    title, section = str(title).strip(), str(section).strip()
    key = (title, section)
    with _lock:
        if key in _cache:
            return _cache[key]

    import requests

    candidates = [section]
    if "-" in section:
        candidates.append(section.split("-", 1)[0])

    def human_url(cand: str) -> str:
        return f"https://www.ecfr.gov/current/title-{title}/section-{cand}"

    def site_page(cand: str) -> dict:
        """The section's page on ecfr.gov, fetched on a thread of its own
        beside the API's XML (the two used to be asked one after the other):
        its ``paras``/``styles``, or the ``error`` asking it raised."""
        box: dict = {"paras": [], "styles": [], "error": None}

        def run() -> None:
            try:
                site_resp = requests.get(
                    human_url(cand), headers=_HTML_HEADERS, timeout=30,
                )
                if site_resp.status_code != 404:
                    site_resp.raise_for_status()
                    box["paras"], box["styles"] = parse_section_html(
                        site_resp.text, cand,
                    )
            except Exception as exc:
                box["error"] = exc

        box["thread"] = threading.Thread(target=run, daemon=True)
        box["thread"].start()
        return box

    # The page needs no issue date, so it is sent for while the date is.
    first_page = site_page(candidates[0])
    date = _issue_date(title)
    # Where the section sits in the title, asked beside its text.
    place: dict = {"crumbs": []}

    def find_place() -> None:
        try:
            place["crumbs"] = section_crumbs(title, candidates[0], date)
        except Exception as exc:
            # its place is a nicety, not the section
            print(f"[ecfr] the place of {candidates[0]}: {exc}")
    place_thread = threading.Thread(target=find_place, daemon=True)
    place_thread.start()
    last_err = "section not found"
    unreachable = False   # a failure that says nothing about the section
    for index, cand in enumerate(candidates):
        part = cand.split(".", 1)[0]
        page = first_page if index == 0 else site_page(cand)

        api_url = (f"{_API}/full/{date}/title-{title}.xml"
                   f"?part={part}&section={cand}")
        xml_paras: list[tuple[str, int, str]] = []
        xml_missing = False
        xml_error: "Exception | None" = None
        try:
            resp = requests.get(api_url, headers=_HEADERS, timeout=30)
            if resp.status_code == 404:
                xml_missing = True
            else:
                resp.raise_for_status()
                # The API omits the charset in its Content-Type; the XML
                # declaration itself identifies the payload as UTF-8.
                xml_paras = parse_section_xml(
                    resp.content.decode("utf-8", "replace")
                )
        except Exception as exc:
            xml_error = exc

        page["thread"].join(65)
        site_paras: list[tuple[str, int, str]] = page["paras"]
        site_styles: list[list[tuple[int, int, str]]] = page["styles"]
        if page["error"] is not None:
            last_err = str(page["error"])
            unreachable = True
        if xml_missing:
            last_err = f"no such section {title} C.F.R. § {cand}"
        if xml_error is not None:
            if not site_paras:
                raise RuntimeError(f"ecfr.gov: {xml_error}") from xml_error
            last_err = str(xml_error)
            unreachable = True

        if site_paras:
            # The website supplies authoritative indentation and inline
            # emphasis; retain credits/notes that are available only in XML.
            extras = [
                para for para in xml_paras
                if para[0] in ("credit", "note-head", "note-body")
            ]
            paras = [*site_paras, *extras]
            para_styles = [*site_styles, *([[]] * len(extras))]
        else:
            paras = xml_paras
            para_styles = [[] for _para in paras]
        if paras:
            # Its place came with the text, or soon after; never at the cost
            # of the section waiting on a stalled eCFR.
            place_thread.join(3)
            doc = CfrSection(
                title=title, section=cand, date=date,
                url=human_url(cand),
                paras=paras,
                para_styles=para_styles,
                site_formatting=bool(site_paras),
                crumbs=list(place["crumbs"]) if index == 0 else [],
            )
            with _lock:
                _cache[key] = doc
            return doc
    if unreachable:
        raise RuntimeError(f"ecfr.gov: {last_err}")
    raise SectionNotFound(f"ecfr.gov: {last_err}")


_order_cache: dict[str, list[str]] = {}


def _sections_from_structure(node: dict) -> list[str]:
    """Document-order section identifiers from an eCFR structure tree."""
    out: list[str] = []
    if node.get("type") == "section" and not node.get("reserved"):
        ident = node.get("identifier")
        if ident:
            out.append(str(ident))
    for child in node.get("children") or []:
        out.extend(_sections_from_structure(child))
    return out


def _section_order(title: str, date: str) -> list[str]:
    """Ordered section identifiers for a title (cached per process)."""
    with _lock:
        if title in _order_cache:
            return _order_cache[title]
    order = _sections_from_structure(_structure(title, date))
    with _lock:
        _order_cache[title] = order
    return order


# ---------------------------------------------------------------------------
# The units above a section, and their tables of contents
#
# eCFR's ancestry service names the units a section sits in — "Title 29 ›
# Subtitle B › Chapter XIV › Part 1614 › Subpart A" — and its structure
# service gives a unit's contents: the whole title, or only the path down to
# one chapter or part (?chapter=XIV, ?part=1614).  A unit is named here by
# its path from the title, "29/chapter:XIV/part:1614/subpart:A", which says
# which slice of the structure to ask for and where in it the unit is.
# ---------------------------------------------------------------------------

_structure_cache: dict[tuple, dict] = {}
# The units a path steps through.  A part's subject groups are headings over
# its sections, not units of their own (their ids are eCFR's hashes).
_UNIT_TYPES = ("subtitle", "chapter", "subchapter", "part", "subpart")


def _structure(title: str, date: str, **only: str) -> dict:
    """eCFR's structure of a title, or of the path to one chapter or part
    of it (*only*: chapter="XIV", part="1614"), cached."""
    key = (title, date, tuple(sorted(only.items())))
    with _lock:
        if key in _structure_cache:
            return _structure_cache[key]

    import requests

    resp = requests.get(f"{_API}/structure/{date}/title-{title}.json",
                        params=only or None, headers={
                            **_HEADERS, "Accept": "application/json"},
                        timeout=60)
    resp.raise_for_status()
    tree = resp.json()
    with _lock:
        _structure_cache[key] = tree
    return tree


def _level_label(node: dict) -> str:
    """A unit's designation as the trail shows it: "Chapter XIV", "Part
    1614", "Subpart A"."""
    text = str(node.get("label_level") or "").strip()
    if text:
        return text
    kind = str(node.get("type") or "").replace("_", " ").title()
    return f"{kind} {node.get('identifier') or ''}".strip()


def section_crumbs(title: str, section: str,
                   date: str = "") -> list[tuple[str, str]]:
    """The units a section sits in, outermost first, as (unit id, label)."""
    import requests

    date = date or _issue_date(title)
    resp = requests.get(f"{_API}/ancestry/{date}/title-{title}.json",
                        params={"section": section}, headers={
                            **_HEADERS, "Accept": "application/json"},
                        timeout=30)
    resp.raise_for_status()
    crumbs: list[tuple[str, str]] = []
    path = str(int(title))
    for node in resp.json().get("ancestors") or []:
        kind = node.get("type")
        if kind == "title":
            crumbs.append((path, f"Title {int(title)}"))
        elif kind in _UNIT_TYPES:
            path += f"/{kind}:{node.get('identifier')}"
            crumbs.append((path, _level_label(node)))
    return crumbs


@dataclass
class CfrUnit:
    """A title, chapter, part, subpart … of the C.F.R., with its contents —
    read by the viewer as it reads a U.S. Code unit (us_code.UscUnit)."""

    title: str              # "29"
    granule: str            # "29/chapter:XIV/part:1614"
    url: str
    label: str              # "Part 1614"
    heading: str            # "Part 1614—Federal Sector Equal Employment …"
    crumbs: list[tuple[str, str]] = field(default_factory=list)
    entries: list = field(default_factory=list)   # us_code.UnitEntry
    partial: bool = False
    host: str = "ecfr.gov"

    @property
    def kind(self) -> str:
        return "cfr"


def _unit_url(title: str, steps: list[tuple[str, str]]) -> str:
    url = f"https://www.ecfr.gov/current/title-{int(title)}"
    for kind, ident in steps:
        if kind != "subject_group":
            url += f"/{kind.replace('_', '-')}-{ident}"
    return url


def _way_to(node: dict, kind: str, ident: str) -> "list[dict]":
    """The units from under *node* down to its *kind* *ident*, [] where there
    is none."""
    for child in node.get("children") or []:
        if child.get("type") == kind and str(child.get("identifier")) == ident:
            return [child]
    for child in node.get("children") or []:
        way = _way_to(child, kind, ident)
        if way:
            return [child, *way]
    return []


def load_unit(granule: str) -> CfrUnit:
    """The table of contents of a C.F.R. title or one of its units: its
    units, each a link to its own contents, and its sections — a part's or
    subpart's grouped under its subparts and subject headings.  The units
    between may be left out, as a citation does: "29/part:1614"."""
    from us_code import UnitEntry

    title, *rest = str(granule).strip().split("/")
    if not title.isdigit():
        raise RuntimeError(f"no such C.F.R. title {title!r}")
    steps = [tuple(step.split(":", 1)) for step in rest if ":" in step]
    date = _issue_date(title)
    only = {}
    for kind, ident in steps:
        if kind in ("chapter", "part"):
            only = {kind: ident}        # the narrowest slice the path names
    node = _structure(title, date, **only)
    # Walking down the path: the units passed are the ones above this one.
    crumbs: list[tuple[str, str]] = []
    path, label = str(int(title)), f"Title {int(title)}"
    for kind, ident in steps:
        way = _way_to(node, kind, ident)
        if not way:
            raise RuntimeError(f"eCFR lists no {kind} {ident} in title "
                               f"{title}")
        for child in way:
            crumbs.append((path, label))
            path = f"{path}/{child.get('type')}:{child.get('identifier')}"
            label = _level_label(child)
        node = way[-1]

    entries: list = []
    by_part = node.get("type") in ("part", "subpart")

    def add(children: list, depth: int, under: str) -> None:
        for child in children:
            if child.get("reserved"):
                continue
            kind = child.get("type")
            if kind == "section":
                entries.append(UnitEntry(
                    kind="section", depth=depth,
                    label=f"§ {child.get('identifier')}",
                    heading=str(child.get("label_description") or ""),
                    section=str(child.get("identifier") or "")))
            elif kind == "subject_group":
                entries.append(UnitEntry(
                    kind="group", depth=depth,
                    label=str(child.get("label_description")
                              or child.get("label") or "")))
                add(child.get("children") or [], depth + 1, under)
            elif kind in _UNIT_TYPES:
                ident = str(child.get("identifier") or "")
                entries.append(UnitEntry(
                    kind="unit", depth=depth, label=_level_label(child),
                    heading=str(child.get("label_description") or ""),
                    granule=f"{under}/{kind}:{ident}"))
                if by_part:
                    # A part's subparts are short: their sections are
                    # listed under them, as the C.F.R. prints a part's
                    # table of contents.
                    add(child.get("children") or [], depth + 1,
                        f"{under}/{kind}:{ident}")

    add(node.get("children") or [], 0, path)
    return CfrUnit(
        title=str(int(title)), granule=path, url=_unit_url(title, steps),
        label=label, heading=str(node.get("label") or label).strip(),
        crumbs=crumbs, entries=entries)


def open_unit_entry(entry, parent: CfrUnit) -> CfrUnit:
    """A unit chosen from a table of contents."""
    return load_unit(entry.granule)


# ---------------------------------------------------------------------------
# XML parsing
#
# eCFR XML carries no indentation markup, so nesting is inferred from the
# enumerators per the CFR drafting hierarchy (a) -> (1) -> (i) -> (A),
# using the engine shared with the U.S. Code module.
# ---------------------------------------------------------------------------

from us_code import CFR_HIERARCHY, infer_enum_level, table_rows  # noqa: E402

_DIV8_RE = re.compile(
    r"<DIV8\b[^>]*TYPE=\"SECTION\"[^>]*>(.*?)</DIV8>",
    re.IGNORECASE | re.DOTALL,
)
_ELEM_RE = re.compile(
    r"<(HEAD|P|FP|HED|PSPACE|CITA|SOURCE|AUTH|NOTE)\b[^>]*>(.*?)</\1>",
    re.IGNORECASE | re.DOTALL,
)
_ENUM_LEAD_RE = re.compile(
    r"^((?:\((?:\d{1,3}|[a-zA-Z]{1,5})\)\s*)+)"
)
_INLINE_ENUM_RE = re.compile(
    r"[\u2013\u2014]\s*((?:\((?:\d{1,3}|[a-zA-Z]{1,5})\)\s*)+)"
)


def _normalized_styled_text(
    segments: list[tuple[str, frozenset[str]]],
) -> tuple[str, list[tuple[int, int, str]]]:
    """Collapse HTML whitespace while retaining contiguous emphasis ranges."""
    chars: list[str] = []
    styles_at: list[frozenset[str]] = []
    for raw, styles in segments:
        for char in raw:
            if char.isspace():
                if chars and chars[-1] != " ":
                    chars.append(" ")
                    styles_at.append(styles)
            else:
                chars.append(char)
                styles_at.append(styles)
    while chars and chars[-1] == " ":
        chars.pop()
        styles_at.pop()

    ranges: list[tuple[int, int, str]] = []
    start = 0
    while start < len(chars):
        active = styles_at[start]
        end = start + 1
        while end < len(chars) and styles_at[end] == active:
            end += 1
        if active:
            style = (
                "bolditalic"
                if {"bold", "italic"}.issubset(active)
                else "bold" if "bold" in active else "italic"
            )
            ranges.append((start, end, style))
        start = end
    return "".join(chars), ranges


_TABLE_RE = re.compile(r"<table\b.*?</table>", re.IGNORECASE | re.DOTALL)


class _SectionHTMLParser(_HTMLParser):
    """Read one rendered eCFR ``div.section`` without the surrounding chrome.
    ``tables`` holds the section's tables, each marked in the page by a
    ``<p data-table="N">`` where it stood (see parse_section_html)."""

    def __init__(self, section: str = "", tables: list[str] = ()) -> None:
        super().__init__(convert_charrefs=True)
        self.section = str(section or "")
        self.tables = tables
        self.paras: list[tuple[str, int, str]] = []
        self.para_styles: list[list[tuple[int, int, str]]] = []
        self._section_depth = 0
        self._capture = ""
        self._capture_indent = 0
        self._segments: list[tuple[str, frozenset[str]]] = []
        self._styles: list[str] = []

    @staticmethod
    def _attrs(attrs) -> dict[str, str]:
        return {str(key): str(value or "") for key, value in attrs}

    def handle_starttag(self, tag: str, attrs) -> None:
        tag = tag.lower()
        attributes = self._attrs(attrs)
        if tag == "div":
            if self._section_depth:
                self._section_depth += 1
            else:
                classes = set(attributes.get("class", "").split())
                ident = attributes.get("id", "")
                if "section" in classes and (
                    not self.section or ident == self.section
                ):
                    self._section_depth = 1
            return
        if not self._section_depth:
            return
        if not self._capture and "data-table" in attributes:
            # Set where the text before it is: at its subdivision's margin.
            indent = self.paras[-1][1] if self.paras else 0
            table = self.tables[int(attributes["data-table"])]
            for heading, row in table_rows(table):
                self.paras.append(
                    ("table-head" if heading else "table", indent, row))
                self.para_styles.append([])
            return
        if not self._capture and tag in ("h4", "p"):
            self._capture = tag
            self._segments = []
            self._styles = []
            if tag == "p":
                match = re.search(
                    r"(?:^|\s)indent-(\d+)(?:\s|$)",
                    attributes.get("class", ""),
                )
                self._capture_indent = max(
                    0, int(match.group(1)) - 1,
                ) if match else 0
            return
        if not self._capture:
            return
        if tag in ("strong", "b"):
            self._styles.append("bold")
        elif tag in ("em", "i"):
            self._styles.append("italic")
        elif tag == "br":
            self._segments.append((" ", frozenset(self._styles)))

    def handle_endtag(self, tag: str) -> None:
        tag = tag.lower()
        if self._capture and tag == self._capture:
            text, ranges = _normalized_styled_text(self._segments)
            if text:
                kind = "sechead" if tag == "h4" else "body"
                indent = 0 if tag == "h4" else min(self._capture_indent, 6)
                self.paras.append((kind, indent, text))
                self.para_styles.append(ranges)
            self._capture = ""
            self._segments = []
            self._styles = []
        elif self._capture and tag in ("strong", "b", "em", "i"):
            style = "bold" if tag in ("strong", "b") else "italic"
            for index in range(len(self._styles) - 1, -1, -1):
                if self._styles[index] == style:
                    del self._styles[index]
                    break
        if tag == "div" and self._section_depth:
            self._section_depth -= 1

    def handle_data(self, data: str) -> None:
        if self._capture and data:
            self._segments.append((data, frozenset(self._styles)))


def parse_section_html(
    html: str, section: str = "",
) -> tuple[
    list[tuple[str, int, str]],
    list[list[tuple[int, int, str]]],
]:
    """Parse the eCFR website's authoritative indentation/emphasis markup."""
    tables: list[str] = []

    def set_aside(m: re.Match) -> str:
        tables.append(m.group(0))
        return f'<p data-table="{len(tables) - 1}"></p>'

    parser = _SectionHTMLParser(section, tables)
    try:
        parser.feed(_TABLE_RE.sub(set_aside, html or ""))
        parser.close()
    except Exception as exc:
        print(f"[ecfr] reading a table: {exc}")
        return [], []
    return parser.paras, parser.para_styles


def _clean(fragment: str) -> str:
    text = re.sub(r"<[^>]+>", "", fragment)
    text = _html.unescape(text)
    return re.sub(r"\s+", " ", text).strip()


def _structural_enums(text: str) -> list[str]:
    """Opening subdivision markers represented by one eCFR paragraph.

    Treasury regulations commonly put several logical levels in one ``<P>``:
    ``(b) Applicable taxpayer—(1) In general`` or even
    ``(v) Affordable coverage—(A) In general—(1) ...``.  Looking only at the
    marker at character zero loses the deeper open levels and makes every
    following sibling appear flush left.  A marker immediately after the CFR's
    heading dash is part of that opening hierarchy; cross-reference markers in
    the prose are not.
    """
    lead = _ENUM_LEAD_RE.match(text or "")
    if not lead:
        return []
    enums = re.findall(r"\(([^)]+)\)", lead.group(1))
    for nested in _INLINE_ENUM_RE.finditer(text, lead.end()):
        enums.extend(re.findall(r"\(([^)]+)\)", nested.group(1)))
    return enums


def _append_body(
    paras: list[tuple[str, int, str]],
    text: str,
    stack: list[tuple[str, str]],
) -> None:
    """Append one ordinary CFR paragraph and update its open hierarchy."""
    # No enumerator means a continuation of the open item, which stays at that
    # item's depth rather than returning flush left.
    level = max(len(stack) - 1, 0)
    enums = _structural_enums(text)
    if enums:
        lvl = infer_enum_level(enums, stack, CFR_HIERARCHY)
        if lvl is not None:
            level = lvl
    paras.append(("body", min(level, 6), text))


def _section_element(xml: str) -> "_ET.Element | None":
    """The first ``DIV8 TYPE=SECTION`` in an eCFR response, if XML-valid."""
    try:
        root = _ET.fromstring(xml)
    except _ET.ParseError:
        return None

    def local_tag(elem: _ET.Element) -> str:
        return str(elem.tag).rsplit("}", 1)[-1].upper()

    for elem in root.iter():
        if (local_tag(elem) == "DIV8"
                and str(elem.attrib.get("TYPE") or "").upper() == "SECTION"):
            return elem
    return None


def _element_text(elem: _ET.Element) -> str:
    return re.sub(r"\s+", " ", _html.unescape(
        "".join(elem.itertext())
    )).strip()


def parse_section_xml(xml: str) -> list[tuple[str, int, str]]:
    """Parse eCFR section XML into the (kind, indent, text) stream used by
    the statute viewer (same contract as us_code.parse_section)."""
    section = _section_element(xml)
    if section is not None:
        paras: list[tuple[str, int, str]] = []
        stack: list[tuple[str, str]] = []
        for elem in section:
            tag = str(elem.tag).rsplit("}", 1)[-1].upper()
            text = _element_text(elem)
            if tag == "HEAD" and text:
                paras.append(("sechead", 0, text))
            elif tag in ("CITA", "SOURCE") and text:
                paras.append(("credit", 0, text.strip("[]")))
            elif tag in ("AUTH", "NOTE") and text:
                paras.append(("note-body", 0, text))
            elif tag in ("P", "FP") and text:
                _append_body(paras, text, stack)
            elif tag == "EXAMPLE":
                # EXAMPLE is a self-contained branch below the currently open
                # CFR paragraph.  Its (i)/(ii) markers must not close or mutate
                # the regulation's main subdivision stack.
                base = min(len(stack), 6)
                for child in elem:
                    ctag = str(child.tag).rsplit("}", 1)[-1].upper()
                    ctext = _element_text(child)
                    if not ctext:
                        continue
                    if ctag == "HED":
                        paras.append(("head", base, ctext))
                    elif ctag in ("P", "FP", "PSPACE"):
                        paras.append(("body", min(base + 1, 6), ctext))
        return paras

    # Defensive fallback for a malformed response: retain the former tolerant
    # regex parser rather than making the entire section unavailable.
    m = _DIV8_RE.search(xml)
    if not m:
        return []
    body = m.group(1)
    paras: list[tuple[str, int, str]] = []
    stack: list[tuple[str, str]] = []
    for em in _ELEM_RE.finditer(body):
        tag = em.group(1).upper()
        text = _clean(em.group(2))
        if not text:
            continue
        if tag == "HEAD":
            paras.append(("sechead", 0, text))
        elif tag in ("CITA", "SOURCE"):
            paras.append(("credit", 0, text.strip("[]")))
        elif tag in ("AUTH", "NOTE"):
            paras.append(("note-body", 0, text))
        elif tag == "HED":
            paras.append(("head", min(len(stack), 6), text))
        elif tag == "PSPACE":
            paras.append(("body", min(len(stack) + 1, 6), text))
        else:  # P / FP
            _append_body(paras, text, stack)
    return paras


if __name__ == "__main__":
    failed = 0

    def check(cond: bool, what: str) -> None:
        global failed
        failed += not cond
        print(("ok   " if cond else "FAIL ") + what)

    # --- citation regex ---
    for text, want in [
        ("29 C.F.R. § 1614.105(a)(1)", "29:1614.105:a,1"),
        ("40 CFR 261.4(b)", "40:261.4:b"),
        ("12 C. F. R. §226.18(d)", "12:226.18:d"),
        ("17 C.F.R. § 240.10b-5", "17:240.10b-5:"),
        ("see 17 C.F.R. § 240.10b-5. Next sentence", "17:240.10b-5:"),
        ("8 C.F.R. §§ 1003.1-1003.8", "8:1003.1-1003.8:"),
        ("29 C.F.R. §§ 1614.105(a)(2)", "29:1614.105:a,2"),
    ]:
        m = CFR_CITE_RE.search(text)
        got = cite_spec(m) if m else None
        check(got == want, f"{text!r} -> {got!r}")
    for text in ("29 C.F.R. Part 1910", "42 U.S.C. § 1983",
                 "501 U.S. 32", "Fed. R. Civ. P. 56"):
        check(CFR_CITE_RE.search(text) is None, f"no match in {text!r}")
    check(spec_label("29:1614.105:a,1") == "29 C.F.R. § 1614.105(a)(1)",
          "label")

    # --- indent inference ---
    seq = ["a", "1", "2", "i", "ii", "b", "1", "i", "A", "B", "2", "c",
           "h", "i", "j"]
    stack: list[tuple[str, str]] = []
    levels = [infer_enum_level([e], stack, CFR_HIERARCHY) for e in seq]
    want_lv = [0, 1, 1, 2, 2, 0, 1, 2, 3, 3, 1, 0, 0, 0, 0]
    check(levels == want_lv, f"levels {list(zip(seq, levels))!r}")
    stack = []
    check(infer_enum_level(["a", "1"], stack, CFR_HIERARCHY) == 0 and
          infer_enum_level(["i"], stack, CFR_HIERARCHY) == 2,
          "multi-enum (a)(1) then (i)")
    check(infer_enum_level(["See"], stack, CFR_HIERARCHY) is None,
          "non-enumerator token rejected")

    # --- XML parsing, authentic eCFR shape ---
    sample = """<?xml version="1.0"?>
<DIV5 N="1614" TYPE="PART"><HEAD>PART 1614—FEDERAL SECTOR EEO</HEAD>
<DIV8 N="1614.105" TYPE="SECTION" NODE="29:4.1.4.1.10.1.13.5">
<HEAD>§ 1614.105   Pre-complaint processing.</HEAD>
<P>(a) Aggrieved persons must consult a <I>Counselor</I> prior to filing
 a complaint. &#x201C;Quoted.&#x201D;</P>
<P>(1) An aggrieved person must initiate contact within 45 days.</P>
<P>(2) The agency shall extend the 45-day time limit&mdash;</P>
<P>(i) when the individual shows reasonable cause;</P>
<P>(ii) for other reasons considered sufficient.</P>
<P>An unenumerated continuation of clause (ii).</P>
<P>(b) At the initial counseling session, Counselors must advise
 individuals in writing.</P>
<CITA TYPE="N">[57 FR 12146, Apr. 9, 1992, as amended at 64 FR 37659,
 July 12, 1999]</CITA>
</DIV8></DIV5>"""
    paras = parse_section_xml(sample)
    check(paras[0] == ("sechead", 0, "§ 1614.105 Pre-complaint processing."),
          f"head: {paras[0]!r}")
    got = [(k, i) for k, i, _t in paras]
    check(got == [("sechead", 0), ("body", 0), ("body", 1), ("body", 1),
                  ("body", 2), ("body", 2), ("body", 2), ("body", 0),
                  ("credit", 0)],
          f"kinds/indents: {got!r}")
    check("Counselor" in paras[1][2] and "<I>" not in paras[1][2],
          "inline tags stripped")
    check(paras[-1][0] == "credit" and paras[-1][2].startswith("57 FR"),
          f"credit: {paras[-1]!r}")
    check(not any("PART 1614" in t for _k, _i, t in paras),
          "part heading outside DIV8 dropped")

    # Section ordering from a structure tree (for prev/next navigation)
    tree = {"type": "title", "identifier": "29", "children": [
        {"type": "chapter", "children": [
            {"type": "part", "identifier": "1614", "children": [
                {"type": "subpart", "children": [
                    {"type": "section", "identifier": "1614.101"},
                    {"type": "section", "identifier": "1614.102"},
                    {"type": "section", "identifier": "1614.103",
                     "reserved": True},
                    {"type": "section", "identifier": "1614.105"},
                ]},
            ]},
        ]},
    ]}
    order = _sections_from_structure(tree)
    check(order == ["1614.101", "1614.102", "1614.105"],
          f"structure order (reserved skipped): {order!r}")

    raise SystemExit(1 if failed else 0)
