"""The citation links in an opinion's text.

The whole opinion is read at once, so an "Id." finds the case cited a
paragraph before, and each link is given back by the block it falls in.
"""

from __future__ import annotations

import re
import threading
from typing import Optional

import eng_rep
from case_law_files import static_case_law_url
from case_text import strip_html
from citations import TEXT_CITE_RE, iter_docket_cites, iter_recap_cites
from cite_forms import FED_APPX_RE, cite_start_page
from load_watch import yield_to_ui
from scan_process import build_short_cite_index, detect_links


# An "Id., at N" cite links to the case last cited only when N is plausibly a
# page of that reporter — within this many pages of its start.  A small record
# page ("Id., at 45" pointing into the trial record, not the reporter) falls
# outside the window and is left as plain text.
ID_PIN_WINDOW = 100


def id_pin_in_range(base_cite: str, pin) -> bool:
    """True when an "Id., at *pin*" page falls within ``ID_PIN_WINDOW`` pages of
    *base_cite*'s start page — i.e. a page of that reporter, not a record page."""
    start = cite_start_page(base_cite)
    try:
        n = int(pin)
    except (TypeError, ValueError):
        return False
    return start is not None and start <= n <= start + ID_PIN_WINDOW


# Text that can sit between a Scholar-linked case name and its citation while
# still being part of the same reference: parallel reporter cites, commas, an
# "at" pin, a trailing year — citation scaffolding, never prose.
CITE_CONNECTIVE_RE = re.compile(
    r"^[\s,;.]*"
    r"(?:(?:and\s+)?\(?\d{1,4}\)?\s+[A-Za-z][A-Za-z.'’ ]{0,20}?\s+\d{1,5}[a-z]?"
    r"(?:\s*,\s*\d{1,5}(?:\s*[-–]\s*\d{1,5})?)?[\s,;.]*)*"
    r"(?:at\s+\d{1,5}[\s,;.]*)?"
    r"\s*$"
)
CITE_YEAR_RE = re.compile(r"\s*\(\d{4}[a-z]?\)")


def recap_cite_key(cite: str) -> str:
    """Stable lookup key for a WL/LEXIS citation."""
    return re.sub(r"[^a-z0-9]", "", (cite or "").lower())


def build_recap_spec_index(text: str) -> dict[str, str]:
    """WL/LEXIS cite → merged RECAP spec for a whole opinion.

    The brief detector carries a docket printed in the first full citation to
    later short-form occurrences.  Building this once per opinion preserves
    that behavior even though the opinion reader renders one block at a time.
    """
    out: dict[str, str] = {}
    for start, end, spec in iter_recap_cites(text or ""):
        if spec:
            out[recap_cite_key(text[start:end])] = spec
    return out


#: The short-cite and RECAP indexes of opinion texts read already, by text:
#: each is a scan of the whole opinion, redone on every render, and the
#: reader opened on a page whose citations were read ahead finds them here.
TEXT_INDEXES: "dict[tuple, tuple]" = {}
TEXT_INDEXES_LOCK = threading.Lock()
TEXT_INDEXES_KEPT = 4


def text_indexes(text: str) -> "tuple[dict, dict]":
    """(short-cite index, RECAP spec index) of an opinion's *text* — see
    build_short_cite_index and build_recap_spec_index — built once and kept.
    Shared, so read-only."""
    key = (len(text), hash(text))
    with TEXT_INDEXES_LOCK:
        kept = TEXT_INDEXES.get(key)
    if kept is not None:
        return kept
    built = (build_short_cite_index(text), build_recap_spec_index(text))
    with TEXT_INDEXES_LOCK:
        TEXT_INDEXES[key] = built
        while len(TEXT_INDEXES) > TEXT_INDEXES_KEPT:
            TEXT_INDEXES.pop(next(iter(TEXT_INDEXES)))
    return built


def recap_citation_ranges(
    text: str, spec_index: Optional[dict[str, str]] = None,
) -> list[tuple[int, int, tuple[str, str]]]:
    """RECAP link ranges in one rendered block, using whole-opinion context."""
    out: list[tuple[int, int, tuple[str, str]]] = []
    index = spec_index or {}
    for start, end, spec in iter_recap_cites(text or ""):
        spec = spec or index.get(recap_cite_key(text[start:end]))
        if spec:
            out.append((start, end, ("recap", spec)))
    for start, end, spec in iter_docket_cites(text or ""):
        out.append((start, end, ("recap", spec)))
    return out


def special_citation_ranges(
    spans, recap_spec_index: Optional[dict[str, str]] = None,
) -> "list[tuple[int, int, tuple[str, str]]]":
    """Character ranges in a block's concatenated span text that should render
    as a single one of *our* links instead of Google Scholar's, paired with the
    action to use:

      * English Reports cites in our index → ("engrep", spec) — the CommonLII scan
      * Federal Appendix cites             → ("cite", cite)   — the case.law PDF
      * unpublished federal cases          → ("recap", spec)  — RECAP/docket

    Each such cite is extended forward over a trailing "(year)" and backward over
    any parallel citations to a Scholar-hyperlinked case name, so the whole
    reference (case name, parallel cites, the cite) becomes our link and no
    Scholar link survives inside it.  Sorted, non-overlapping (start, end, action)."""
    text = "".join(s.text for s in spans)
    if not text:
        return []
    # Maximal runs of consecutive spans that share one Scholar hyperlink — these
    # mark the case name (Scholar wraps the name, sometimes split across spans
    # by its own italics, in a single <a> to the cited case).
    linked: list[tuple[int, int]] = []
    pos = 0
    run_start = None
    run_link = ""
    for s in spans:
        lk = s.link or ""
        if not (lk and lk == run_link):
            if run_link:
                linked.append((run_start, pos))
            run_link = lk
            run_start = pos if lk else None
        pos += len(s.text)
    if run_link:
        linked.append((run_start, pos))

    # The cites we link ourselves, as (start, end, action).
    targets: list[tuple[int, int, tuple[str, str]]] = []
    targets.extend(recap_citation_ranges(text, recap_spec_index))
    for s, e, spec in eng_rep.iter_cites(text):
        if eng_rep.resolve(spec):  # only cases we actually have
            targets.append((s, e, ("engrep", spec)))
    if FED_APPX_RE.search(text):  # cheap guard before the full reporter scan
        for m in TEXT_CITE_RE.finditer(text):
            cite = re.sub(r"\s+", " ", m.group(0)).strip()
            if FED_APPX_RE.search(cite) and static_case_law_url(cite):
                targets.append((m.start(), m.end(), ("cite", cite)))

    out: list[tuple[int, int, tuple[str, str]]] = []
    for es, ee, action in targets:
        ym = CITE_YEAR_RE.match(text, ee)
        if ym:
            ee = ym.end()
        start = es
        for ls, le in linked:
            if ls <= es < le:                 # cite sits inside the linked name
                start = min(start, ls)
                ee = max(ee, le)
            elif le <= es and CITE_CONNECTIVE_RE.match(text[le:es]):
                start = min(start, ls)        # linked name precedes, cites between
        out.append((start, ee, action))
    out.sort(key=lambda r: (r[0], r[1]))
    merged: list[tuple[int, int, tuple[str, str]]] = []
    for s, e, action in out:
        if merged and s <= merged[-1][1]:
            ps, pe, pa = merged[-1]
            merged[-1] = (ps, max(pe, e), pa)
        else:
            merged.append((s, e, action))
    return merged


#: The whole-opinion citation scans done lately, by the text scanned (see
#: detected_text_links) — a second of work on a long opinion, worth not
#: doing twice for the same text.
TEXT_LINK_SCANS: dict = {}
TEXT_LINK_SCANS_LOCK = threading.Lock()
TEXT_LINK_SCANS_KEPT = 6


#: A text longer than this not yet scanned is shown before its citations
#: are read (see OpinionLinks.start): reading them
#: takes half a second on a long opinion, and several on a phone, which asks
#: for it of shorter ones (see mobile_app).
LINKS_LATER_CHARS = 30_000


def detected_text_links(text: str, italic: list,
                        cached_only: bool = False) -> "Optional[list]":
    """:func:`detect_links` over a whole opinion's text, remembered for
    the next asking: the T view of a scan, the window it opens into, a part
    shown on its own all scan the same text.  A copy of the list, each time,
    so a caller's filtering leaves the kept one be.  ``cached_only``: None
    rather than a scan not already done."""
    key = (len(text), hash(text), hash(bytes(bytearray(map(bool, italic)))))
    with TEXT_LINK_SCANS_LOCK:
        kept = TEXT_LINK_SCANS.get(key)
    if kept is not None:
        return list(kept)
    if cached_only:
        return None
    detected = detect_links(text, italic=italic)
    with TEXT_LINK_SCANS_LOCK:
        TEXT_LINK_SCANS[key] = list(detected)
        while len(TEXT_LINK_SCANS) > TEXT_LINK_SCANS_KEPT:
            TEXT_LINK_SCANS.pop(next(iter(TEXT_LINK_SCANS)))
    return list(detected)


#: Google Scholar opinion pages parsed already, by their HTML: (blocks,
#: parts).  A page is parsed on a worker when it is fetched, to read its
#: citations ahead (scan_opinion_links_ahead); the reader that later shows
#: it — the T view of its scan — takes that parse rather than parsing the
#: page again on the Tk thread, a good part of the time T took to answer.
PARSED_OPINIONS: "dict[tuple, tuple]" = {}
PARSED_OPINIONS_LOCK = threading.Lock()
PARSED_OPINIONS_KEPT = 4


def parsed_opinion(html: str) -> "tuple[list, list]":
    """(blocks, parts) of a Google Scholar opinion page, parsed once and kept
    for the next asking.  Shared: a caller that changes a part makes its own
    copy of it."""
    key = (len(html), hash(html))
    with PARSED_OPINIONS_LOCK:
        kept = PARSED_OPINIONS.get(key)
    if kept is not None:
        return kept
    from google_scholar import parse_opinion_blocks, segment_blocks

    blocks = parse_opinion_blocks(html)
    parsed = (blocks, segment_blocks(blocks))
    with PARSED_OPINIONS_LOCK:
        PARSED_OPINIONS[key] = parsed
        while len(PARSED_OPINIONS) > PARSED_OPINIONS_KEPT:
            PARSED_OPINIONS.pop(next(iter(PARSED_OPINIONS)))
    return parsed


def scan_opinion_links_ahead(html: str) -> None:
    """Parse a Google Scholar opinion and scan its citations now, on a
    worker, so the window that shows it — the T view of its scan, opened
    later — finds both done (see parsed_opinion, detected_text_links).
    After any window going up: the T view is not wanted yet, and the scan's
    window is (see ui_first)."""
    yield_to_ui()
    try:
        blocks, parts = parsed_opinion(html)
        text_opinion_link_ranges(parts)
        # The text the reader is drawn from, as it works it out.
        from google_scholar import blocks_to_text

        text_indexes(blocks_to_text(blocks) or strip_html(html))
    except Exception as exc:
        print(f"[links] scanning the opinion ahead failed: {exc}")


def text_opinion_link_ranges(parts, state_court: bool = False,
                             defer_long: "bool | int" = False
                             ) -> "Optional[dict[int, list]]":
    """Whole-opinion citation links mapped back to each rendered block.

    PDF opinions already run :func:`citations.detect_links` over the complete
    text layer, which is what lets an ``Id.`` see an antecedent in an earlier
    paragraph and lets a multi-pin cite produce one link per page.  Text
    opinions used to scan each formatting span independently instead.  Build a
    logical full-opinion stream here, retain a character map for every block,
    and return block-relative ranges that the styled renderer can apply.

    A single newline separates paragraphs so an ``Id.`` opening the next
    paragraph can still refer back (as it does in Giancola).  Part and
    body/footnote boundaries use a blank line to stop an antecedent from
    leaking into a different writing or note apparatus.

    A star page is scanned as spaces, one for one: it is the reporter's page
    break, not the opinion's words, and one falling inside a citation —
    "California v. Carney, 471 *583 U. S. 386" — would otherwise be read as
    its volume, linking 583 U.S. 386 and leaving the 471 behind.

    ``defer_long``: None for a text longer than that many characters, or if
    True than LINKS_LATER_CHARS, whose scan has not been done — the caller shows it first and scans it on a worker.
    """
    chunks: list[str] = []
    italic: list[bool] = []
    block_offsets: list[tuple[int, int, int]] = []
    cursor = 0

    def add(text: str, slanted: bool = False) -> None:
        nonlocal cursor
        chunks.append(text)
        italic.extend([slanted] * len(text))
        cursor += len(text)

    for pi, part in enumerate(parts or []):
        if pi:
            add("\n\n")
        groups = (
            list(getattr(part, "blocks", None) or []),
            list(getattr(part, "footnotes", None) or []),
        )
        wrote_group = False
        for group in groups:
            if not group:
                continue
            if wrote_group:
                add("\n\n")
            for bi, block in enumerate(group):
                if bi:
                    add("\n")
                start = cursor
                for span in getattr(block, "spans", None) or []:
                    text = str(getattr(span, "text", "") or "")
                    if getattr(span, "pagenum", False):
                        text = " " * len(text)
                    add(text, bool(getattr(span, "italic", False)))
                block_offsets.append((id(block), start, cursor))
            wrote_group = True

    if not block_offsets:
        return {}
    text = "".join(chunks)
    try:
        if defer_long and len(text) > (
                LINKS_LATER_CHARS if defer_long is True else defer_long):
            detected = detected_text_links(text, italic, cached_only=True)
            if detected is None:
                return None
        else:
            detected = detected_text_links(text, italic)
    except Exception as exc:
        print(f"[links] finding the citations: {exc}")
        return {}  # retain the span-by-span legacy path on detector failure
    if state_court:
        # "Article I, § 7" in a state court's opinion: as likely its own.
        detected = federal_constitution_only(detected, text)

    out: dict[int, list] = {
        block_id: [] for block_id, _start, _end in block_offsets
    }
    oi = 0
    for start, end, action in detected:
        while oi < len(block_offsets) and block_offsets[oi][2] <= start:
            oi += 1
        j = oi
        while j < len(block_offsets) and block_offsets[j][1] < end:
            block_id, block_start, block_end = block_offsets[j]
            lo, hi = max(start, block_start), min(end, block_end)
            if lo < hi:
                out[block_id].append(
                    (lo - block_start, hi - block_start, action)
                )
            j += 1
    return out


def scholar_anchors(spans) -> "list[tuple[int, int, str, str]]":
    """``(start, end, href, text)`` for each Google Scholar case link in a
    block's *spans*, gathered whole.  Scholar sets one link in several styled
    runs — "<i>Wakely</i> v. <i>Hart,</i> 6 Binney 316, 318" — and breaks it
    around a star page that falls inside it, and every piece is still the
    one link, whose words are what say where it goes.  Offsets count each
    span's text, star pages included, as the whole-document scan's do; the
    *text* leaves the star pages out."""
    anchors: list = []
    pos = 0
    cur = None
    for span in spans:
        text = str(getattr(span, "text", "") or "")
        start, pos = pos, pos + len(text)
        if getattr(span, "pagenum", False):
            continue        # a star page does not end the link it falls in
        note = getattr(span, "fnref", None) or getattr(span, "fndef", None)
        href = "" if note else (getattr(span, "link", None) or "")
        if href and cur is not None and cur[2] == href:
            cur[1] = pos
            cur[3] += text
            continue
        if cur is not None:
            anchors.append(tuple(cur))
            cur = None
        if href:
            cur = [start, pos, href, text]
    if cur is not None:
        anchors.append(tuple(cur))
    return anchors


#: A Constitution citation that says it is the United States': "U.S. Const.
#: art. I, § 8".  In a state court's opinion "Article I, Section 8" or
#: "Amendment XIV, § 1" is as likely the state's own constitution.
NAMES_US_CONSTITUTION_RE = re.compile(
    r"\bU\.?\s?S\.?\s+Const|\bUnited\s+States\b|\bFederal\s+Constitution",
    re.IGNORECASE)


def federal_constitution_only(links: list, text: str) -> list:
    """*links* ``(start, end, action)`` read from *text* — a state court's
    opinion — without the Constitution citations that do not name the
    United States: there they are as likely the state's."""
    return [link for link in links
            if link[2][0] != "const"
            or NAMES_US_CONSTITUTION_RE.search(text[link[0]:link[1]])]


def federal_constitution_only_pages(links: dict) -> dict:
    """:func:`federal_constitution_only` for a scan's links, kept by page as
    ``(rect, action, snippet)``."""
    return {page: [link for link in page_links
                   if link[1][0] != "const"
                   or NAMES_US_CONSTITUTION_RE.search(link[2] or "")]
            for page, page_links in (links or {}).items()}
