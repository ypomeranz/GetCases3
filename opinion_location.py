"""Pure text/PDF location matching for opinion-reader source switches.

The GUI supplies the structured text opinion and the glyph data it already
extracts from the PDF.  This module deliberately knows nothing about tkinter:
its immutable records can be built on a worker thread and translated to Tk
marks on the main thread.

The public entry points are:

``build_text_source(parts, native_cite="")``
    Flatten styled ``OpinionPart`` objects while omitting visible star-page
    glyphs.  Addresses still count those omitted glyphs, so
    ``block-start mark + TextAddress.block_offset`` identifies the source
    character exactly in a rendered block.

``build_plain_text_source(text, native_cite="")``
    The equivalent for an unstructured CourtListener text fallback.

``align_opinion_locations(source, pdf_pages, ...)``
    Match the source against pypdfium's ``[[(char, box), ...], ...]`` pages.
    It considers the PDF stream order, geometry-reconstructed lines, and a
    left-column-then-right-column variant.  Reporter-page markers are hard
    anchors when the source and PDF use the same reporter; otherwise page
    boundaries are inferred from matched opinion language.
"""

from __future__ import annotations

import bisect
import difflib
import hashlib
import re
import unicodedata
from collections import Counter, defaultdict
from dataclasses import dataclass, replace
from typing import Iterable, Optional

import citations
from slip_opinion import group_lines


@dataclass(frozen=True)
class ReporterCitation:
    volume: int
    reporter: str
    reporter_key: str
    page: int

    @property
    def cite(self) -> str:
        return f"{self.volume} {self.reporter} {self.page}"


@dataclass(frozen=True, order=True)
class TextAddress:
    """A character in a structured source block.

    ``block_offset`` is measured in the original concatenation of every span
    in the block, *including* pagenum spans omitted from :class:`TextSource`.
    """

    part_index: int
    footnote: bool
    block_id: int
    block_offset: int


@dataclass(frozen=True)
class TextRun:
    """A contiguous slice of ``TextSource.text`` backed by one source span."""

    start: int
    end: int
    address: Optional[TextAddress]
    source_end: int
    native_page: Optional[int]


@dataclass(frozen=True)
class NativePageAnchor:
    page: int
    source_offset: int
    address: TextAddress
    explicit: bool = True


@dataclass(frozen=True)
class TextSource:
    text: str
    runs: tuple[TextRun, ...]
    native_pages: tuple[NativePageAnchor, ...]
    native_cite: str = ""

    def address_at(self, source_offset: int) -> Optional[TextAddress]:
        """Return the structured address nearest *source_offset*."""
        if not self.runs:
            return None
        source_offset = max(0, min(int(source_offset), len(self.text)))
        candidates = [
            run for run in self.runs
            if run.address is not None and run.start <= source_offset < run.end
        ]
        if candidates:
            run = candidates[0]
        else:
            real = [run for run in self.runs if run.address is not None]
            if not real:
                return None
            run = min(
                real,
                key=lambda r: min(
                    abs(source_offset - r.start), abs(source_offset - r.end)
                ),
            )
        delta = max(0, min(source_offset - run.start, run.end - run.start))
        return TextAddress(
            run.address.part_index,
            run.address.footnote,
            run.address.block_id,
            min(run.address.block_offset + delta, run.source_end),
        )

    def offset_for(self, address: TextAddress) -> Optional[int]:
        """Translate a block-relative address back into flattened text."""
        matches = [
            run for run in self.runs
            if run.address is not None
            and run.address.part_index == address.part_index
            and run.address.footnote == address.footnote
            and run.address.block_id == address.block_id
            and run.address.block_offset <= address.block_offset <= run.source_end
        ]
        if matches:
            run = matches[0]
            return run.start + min(
                address.block_offset - run.address.block_offset,
                run.end - run.start,
            )
        same_block = [
            run for run in self.runs
            if run.address is not None
            and run.address.part_index == address.part_index
            and run.address.footnote == address.footnote
            and run.address.block_id == address.block_id
        ]
        if not same_block:
            return None
        run = min(
            same_block,
            key=lambda r: min(
                abs(address.block_offset - r.address.block_offset),
                abs(address.block_offset - r.source_end),
            ),
        )
        return run.start if address.block_offset <= run.address.block_offset else run.end


@dataclass(frozen=True)
class LocationAnchor:
    source_offset: int
    address: Optional[TextAddress]
    pdf_page: int
    y_pt: Optional[float]
    pdf_char: int
    reporter_page: Optional[int]
    confidence: float


@dataclass(frozen=True)
class PageBoundary:
    pdf_page: int
    reporter_page: Optional[int]
    source_offset: int
    address: Optional[TextAddress]
    confidence: float
    exact: bool = False


@dataclass(frozen=True)
class OpinionLocationMap:
    source: TextSource
    anchors: tuple[LocationAnchor, ...]
    boundaries: tuple[PageBoundary, ...]
    confidence: float
    native_cite: str
    pdf_cite: str
    us_cite: str
    copy_ready: bool
    copy_cite: str
    navigation_ready: bool = False
    pdf_page_count: int = 0
    matched_pdf_pages: tuple[int, ...] = ()
    source_edges_covered: bool = False
    physical_edges_covered: bool = False
    direct_page_coverage: float = 0.0
    max_unmatched_pages: int = 0
    #: Whether the pages are placed well enough to cite one by, whatever
    #: numbers them; ``copy_ready`` where that is the U.S. Reports.
    pages_ready: bool = False
    #: The pages of a slip opinion, by their place in the PDF (see
    #: slip_opinion.slip_pages).
    slip_pages: tuple = ()

    def _source_offset(self, value: "int | TextAddress") -> Optional[int]:
        if isinstance(value, TextAddress):
            return self.source.offset_for(value)
        try:
            return max(0, min(int(value), len(self.source.text)))
        except (TypeError, ValueError):
            return None

    def pdf_location(
        self, source: "int | TextAddress",
    ) -> Optional[LocationAnchor]:
        """Nearest matched PDF location for a text offset/address."""
        offset = self._source_offset(source)
        if offset is None:
            return None
        if self.anchors:
            return min(
                self.anchors,
                key=lambda a: (
                    abs(a.source_offset - offset),
                    a.source_offset > offset,
                    -a.confidence,
                ),
            )
        if not self.boundaries:
            return None
        boundary = min(
            self.boundaries,
            key=lambda b: (
                abs(b.source_offset - offset),
                b.source_offset > offset,
                -b.confidence,
            ),
        )
        return LocationAnchor(
            boundary.source_offset,
            boundary.address,
            boundary.pdf_page,
            None,
            -1,
            boundary.reporter_page,
            boundary.confidence,
        )

    def text_location(
        self, pdf_page: int, y_pt: Optional[float] = None,
    ) -> Optional[LocationAnchor]:
        """Nearest text location for a physical PDF page/height."""
        candidates = [a for a in self.anchors if a.pdf_page == pdf_page]
        if candidates:
            if y_pt is None:
                return min(candidates, key=lambda a: a.source_offset)
            with_y = [a for a in candidates if a.y_pt is not None]
            if with_y:
                return min(with_y, key=lambda a: abs(float(a.y_pt) - y_pt))
            return min(candidates, key=lambda a: a.source_offset)
        boundary = next(
            (b for b in self.boundaries if b.pdf_page == pdf_page), None
        )
        if boundary is None:
            return None
        return LocationAnchor(
            boundary.source_offset,
            boundary.address,
            boundary.pdf_page,
            None,
            -1,
            boundary.reporter_page,
            boundary.confidence,
        )

    def reporter_page(self, source: "int | TextAddress") -> Optional[int]:
        """Reporter page in effect at a text location."""
        offset = self._source_offset(source)
        if offset is None or not self.boundaries:
            return None
        before = [b for b in self.boundaries if b.source_offset <= offset]
        boundary = max(
            before,
            key=lambda b: (b.source_offset, b.pdf_page),
        ) if before else min(
            self.boundaries,
            key=lambda b: (
                abs(b.source_offset - offset),
                b.pdf_page,
            ),
        )
        return boundary.reporter_page

    def reporter_pages_for_range(
        self, start: "int | TextAddress", end: "int | TextAddress",
    ) -> tuple[int, ...]:
        """Reporter pages touched by a text range, in displayed source order."""
        lo, hi = self._source_offset(start), self._source_offset(end)
        if lo is None or hi is None:
            return ()
        if hi < lo:
            lo, hi = hi, lo
        rows = sorted(self.boundaries, key=lambda b: b.source_offset)
        pages: list[int] = []
        first = self.reporter_page(lo)
        if first is not None:
            pages.append(first)
        for row in rows:
            if lo < row.source_offset < hi and row.reporter_page is not None:
                if not pages or pages[-1] != row.reporter_page:
                    pages.append(row.reporter_page)
        last = self.reporter_page(max(lo, hi - 1))
        if last is not None and (not pages or pages[-1] != last):
            pages.append(last)
        return tuple(pages)


def parse_reporter_cite(value: str) -> Optional[ReporterCitation]:
    match = citations.find_case_citation(value or "", permissive=True)
    if match is None:
        return None
    try:
        volume, page = int(match.group(1)), int(match.group(3))
    except (TypeError, ValueError):
        return None
    reporter = citations.canonical_reporter(match.group(2))
    key = citations.reporter_key(reporter)
    if not key:
        return None
    return ReporterCitation(volume, reporter, key, page)


# ---------------------------------------------------------------------------
# Pagination that outlives the scan it was measured from
# ---------------------------------------------------------------------------
# Aligning an opinion against the Court's own PDF is how a recent SCOTUS case
# gets U.S. Reports pages at all: Google Scholar publishes it long before the
# bound volume, so its star pagination is the Supreme Court Reporter's, or
# missing outright.  That alignment costs a PDF download and a full text match,
# which is far too slow to keep a reader waiting when they have just followed a
# pin cite.  The result is therefore written back to the opinion database and
# reloaded with the opinion, so the pages are there the instant it opens; the
# scan is still fetched in the background and the stored pages replaced if the
# alignment has moved on (a preliminary print superseded by the bound volume).
#
# Boundaries are stored by *position* in the structured opinion — which part,
# body or footnotes, which block, and how far into it — because that survives a
# restart, where the ``id()``-keyed live addresses do not.

_PAGINATION_VERSION = 1
_FINGERPRINT_WS_RE = re.compile(r"\s+")


@dataclass(frozen=True)
class StoredPageBoundary:
    """Where a reporter page starts, addressed by position in the text."""

    reporter_page: int
    part_index: int
    footnote: bool
    block_index: int
    block_offset: int


@dataclass(frozen=True)
class StoredPagination:
    """A reporter's pagination of one opinion, ready to persist."""

    cite: str
    fingerprint: str
    boundaries: tuple[StoredPageBoundary, ...]
    pdf_page_count: int = 0
    confidence: float = 0.0

    def pages(self) -> tuple[int, ...]:
        return tuple(row.reporter_page for row in self.boundaries)


def source_fingerprint(parts) -> str:
    """A digest of the structured opinion a pagination was measured against.

    Stored boundaries address blocks by position, so they mean nothing against
    a different text — and Google Scholar does re-issue opinions (a corrected
    typo, newly added star pagination).  A stale map would not merely be
    missing: it would put reporter pages at the wrong places and mis-cite the
    passages a reader copies.  Comparing this digest keeps that from happening.
    """
    digest = hashlib.sha256()
    for part_index, part in enumerate(parts or ()):
        digest.update(f"P{part_index}\x1f{getattr(part, 'kind', '')}".encode())
        for footnote, blocks in (
            (False, getattr(part, "blocks", None) or ()),
            (True, getattr(part, "footnotes", None) or ()),
        ):
            for block_index, block in enumerate(blocks):
                text = "".join(
                    str(getattr(span, "text", "") or "")
                    for span in getattr(block, "spans", None) or ()
                )
                digest.update(f"\x1e{int(footnote)}:{block_index}\x1f".encode())
                digest.update(
                    _FINGERPRINT_WS_RE.sub(" ", text).strip()
                    .encode("utf-8", "replace")
                )
    return digest.hexdigest()


def block_positions(parts) -> dict[int, tuple[int, bool, int]]:
    """``id(block)`` → (part index, is-footnote, block index) for *parts*."""
    out: dict[int, tuple[int, bool, int]] = {}
    for part_index, part in enumerate(parts or ()):
        for footnote, blocks in (
            (False, getattr(part, "blocks", None) or ()),
            (True, getattr(part, "footnotes", None) or ()),
        ):
            for block_index, block in enumerate(blocks):
                out[id(block)] = (part_index, footnote, block_index)
    return out


def blocks_by_position(parts) -> dict[tuple[int, bool, int], object]:
    """The inverse of :func:`block_positions`."""
    out: dict[tuple[int, bool, int], object] = {}
    for part_index, part in enumerate(parts or ()):
        for footnote, blocks in (
            (False, getattr(part, "blocks", None) or ()),
            (True, getattr(part, "footnotes", None) or ()),
        ):
            for block_index, block in enumerate(blocks):
                out[(part_index, footnote, block_index)] = block
    return out


def pagination_from_map(parts, location_map) -> Optional[StoredPagination]:
    """The storable pagination an alignment established, or ``None``.

    Only a map good enough to pin-cite from is worth keeping: an approximate
    one is fine for scrolling between views but would attach the wrong reporter
    page to a quotation, so ``copy_ready`` is the bar here as it is for copy.
    """
    if location_map is None or not getattr(location_map, "copy_ready", False):
        return None
    parsed = parse_reporter_cite(str(getattr(location_map, "copy_cite", "")))
    if parsed is None:
        return None
    positions = block_positions(parts)
    rows: list[StoredPageBoundary] = []
    seen: set[int] = set()
    for boundary in getattr(location_map, "boundaries", ()) or ():
        page = getattr(boundary, "reporter_page", None)
        address = getattr(boundary, "address", None)
        if page is None or address is None:
            continue
        found = positions.get(address.block_id)
        if found is None:
            continue
        part_index, footnote, block_index = found
        if part_index != address.part_index or footnote != address.footnote:
            continue  # the map was built from a different parts list
        if int(page) in seen:
            continue
        seen.add(int(page))
        rows.append(
            StoredPageBoundary(
                int(page), part_index, footnote, block_index,
                max(0, int(getattr(address, "block_offset", 0) or 0)),
            )
        )
    if not rows:
        return None
    rows.sort(key=lambda row: (row.reporter_page,))
    return StoredPagination(
        cite=parsed.cite,
        fingerprint=source_fingerprint(parts),
        boundaries=tuple(rows),
        pdf_page_count=int(getattr(location_map, "pdf_page_count", 0) or 0),
        confidence=float(getattr(location_map, "confidence", 0.0) or 0.0),
    )


def pagination_to_json(pagination: Optional[StoredPagination]) -> Optional[dict]:
    """A :class:`StoredPagination` as the plain dict the database stores."""
    if pagination is None:
        return None
    return {
        "v": _PAGINATION_VERSION,
        "cite": pagination.cite,
        "fingerprint": pagination.fingerprint,
        "pdf_pages": pagination.pdf_page_count,
        "confidence": round(float(pagination.confidence), 4),
        # Compact rows keep the Git-synced JSONL readable and small:
        # [reporter page, part, 0|1 footnote, block, offset].
        "pages": [
            [row.reporter_page, row.part_index, int(row.footnote),
             row.block_index, row.block_offset]
            for row in pagination.boundaries
        ],
    }


def pagination_from_json(data) -> Optional[StoredPagination]:
    """Read back :func:`pagination_to_json`; ``None`` if it is unusable."""
    if not isinstance(data, dict):
        return None
    if int(data.get("v") or 0) != _PAGINATION_VERSION:
        return None
    rows: list[StoredPageBoundary] = []
    for row in data.get("pages") or ():
        try:
            page, part_index, footnote, block_index, block_offset = row[:5]
            rows.append(
                StoredPageBoundary(
                    int(page), int(part_index), bool(int(footnote)),
                    int(block_index), int(block_offset),
                )
            )
        except (TypeError, ValueError, IndexError):
            return None
    if not rows:
        return None
    return StoredPagination(
        cite=str(data.get("cite") or ""),
        fingerprint=str(data.get("fingerprint") or ""),
        boundaries=tuple(rows),
        pdf_page_count=int(data.get("pdf_pages") or 0),
        confidence=float(data.get("confidence") or 0.0),
    )


def location_map_from_pagination(
    parts, pagination: Optional[StoredPagination], native_cite: str = "",
) -> Optional[OpinionLocationMap]:
    """Rebuild a reporter-page map from stored pagination, or ``None``.

    The result carries page boundaries and nothing else: it can say which
    reporter page any passage is on — enough to jump to a pin cite, draw the
    page numbers, and cite a copied quotation — but ``navigation_ready`` stays
    false, because switching to the scan needs the scan.
    """
    if pagination is None or not pagination.boundaries:
        return None
    if not parts:
        return None
    if (pagination.fingerprint
            and pagination.fingerprint != source_fingerprint(parts)):
        return None  # the opinion's text has changed under the stored pages
    parsed = parse_reporter_cite(pagination.cite)
    if parsed is None:
        return None
    source = build_text_source(parts, native_cite=native_cite)
    blocks = blocks_by_position(parts)
    rows: list[PageBoundary] = []
    for row in pagination.boundaries:
        block = blocks.get((row.part_index, row.footnote, row.block_index))
        if block is None:
            continue
        address = TextAddress(
            row.part_index, row.footnote, id(block), row.block_offset
        )
        offset = source.offset_for(address)
        if offset is None:
            continue
        rows.append(
            PageBoundary(
                max(0, row.reporter_page - parsed.page),
                row.reporter_page,
                offset,
                address,
                pagination.confidence or 1.0,
                False,
            )
        )
    if not rows:
        return None
    rows.sort(key=lambda boundary: (boundary.source_offset, boundary.pdf_page))
    return OpinionLocationMap(
        source=source,
        anchors=(),
        boundaries=tuple(rows),
        confidence=pagination.confidence,
        native_cite=native_cite,
        pdf_cite=pagination.cite,
        us_cite=pagination.cite,
        copy_ready=True,
        copy_cite=pagination.cite,
        navigation_ready=False,
        pdf_page_count=pagination.pdf_page_count,
    )


def _same_reporter(
    left: Optional[ReporterCitation], right: Optional[ReporterCitation],
) -> bool:
    return bool(
        left and right
        and left.volume == right.volume
        and left.reporter_key == right.reporter_key
    )


def _append_separator(
    pieces: list[str], runs: list[TextRun], native_page: Optional[int],
    start: int, value: str = "\n\n",
) -> int:
    pieces.append(value)
    runs.append(TextRun(start, start + len(value), None, 0, native_page))
    return start + len(value)


def build_text_source(parts, native_cite: str = "") -> TextSource:
    """Build a location-aware text stream from styled opinion parts."""
    parsed_native = parse_reporter_cite(native_cite)
    current_page = parsed_native.page if parsed_native else None
    pieces: list[str] = []
    runs: list[TextRun] = []
    pages: list[NativePageAnchor] = []
    source_length = 0

    def total() -> int:
        return source_length

    def add_separator(value: str = "\n\n") -> None:
        nonlocal source_length
        source_length = _append_separator(
            pieces, runs, current_page, source_length, value
        )

    def add_block(block, part_index: int, footnote: bool) -> None:
        nonlocal current_page, source_length
        local_offset = 0
        block_id = id(block)
        for span in getattr(block, "spans", None) or ():
            value = str(getattr(span, "text", "") or "")
            address = TextAddress(
                part_index, footnote, block_id, local_offset
            )
            if getattr(span, "pagenum", False):
                match = re.search(r"\d+", value)
                if match:
                    current_page = int(match.group(0))
                    pages.append(
                        NativePageAnchor(current_page, total(), address, True)
                    )
                # Preserve a word boundary without preserving the marker.
                if pieces and pieces[-1] and not pieces[-1][-1].isspace():
                    add_separator(" ")
                local_offset += len(value)
                continue
            if value:
                start = total()
                pieces.append(value)
                source_length += len(value)
                runs.append(
                    TextRun(
                        start,
                        start + len(value),
                        address,
                        local_offset + len(value),
                        current_page,
                    )
                )
            local_offset += len(value)
        add_separator()

    for part_index, part in enumerate(parts or ()):
        for block in getattr(part, "blocks", None) or ():
            add_block(block, part_index, False)
        footnotes = getattr(part, "footnotes", None) or ()
        if footnotes:
            add_separator()
            for block in footnotes:
                add_block(block, part_index, True)
        add_separator()

    text = "".join(pieces)
    real_runs = [run for run in runs if run.address is not None]
    if parsed_native and real_runs and not any(
        anchor.page == parsed_native.page
        and not anchor.address.footnote
        for anchor in pages
    ):
        pages.insert(
            0,
            NativePageAnchor(
                parsed_native.page,
                real_runs[0].start,
                real_runs[0].address,
                False,
            ),
        )
    return TextSource(text, tuple(runs), tuple(pages), native_cite)


_PLAIN_PAGE_RE = re.compile(r"(?<!\*)\*(\d{1,5})\b")


def _plain_page_markers(text: str):
    """Yield star-page markers, excluding ordinary WL/LEXIS star pin cites."""
    for match in _PLAIN_PAGE_RE.finditer(text or ""):
        prefix = text[max(0, match.start() - 80):match.start()]
        if re.search(r"\bat\s*$", prefix, re.IGNORECASE):
            continue
        if re.search(
            r"\b(?:WL|LEXIS)\b[^\n]{0,50},\s*$", prefix, re.IGNORECASE
        ):
            continue
        yield match


def build_plain_text_source(text: str, native_cite: str = "") -> TextSource:
    """Build a source for raw CourtListener text.

    Bare ``*N`` markers are treated like styled pagenums and their lengths
    remain part of ``TextAddress.block_offset``.
    """
    text = text or ""
    parsed_native = parse_reporter_cite(native_cite)
    current_page = parsed_native.page if parsed_native else None
    pieces: list[str] = []
    runs: list[TextRun] = []
    pages: list[NativePageAnchor] = []
    pos = 0
    source_length = 0

    def total() -> int:
        return source_length

    def add_separator(value: str = "\n\n") -> None:
        nonlocal source_length
        source_length = _append_separator(
            pieces, runs, current_page, source_length, value
        )

    for match in _plain_page_markers(text):
        if match.start() > pos:
            value = text[pos:match.start()]
            start = total()
            pieces.append(value)
            source_length += len(value)
            runs.append(
                TextRun(
                    start, start + len(value),
                    TextAddress(0, False, 0, pos),
                    match.start(), current_page,
                )
            )
        current_page = int(match.group(1))
        pages.append(
            NativePageAnchor(
                current_page,
                total(),
                TextAddress(0, False, 0, match.start()),
                True,
            )
        )
        if pieces and pieces[-1] and not pieces[-1][-1].isspace():
            add_separator(" ")
        pos = match.end()
    if pos < len(text):
        value = text[pos:]
        start = total()
        pieces.append(value)
        source_length += len(value)
        runs.append(
            TextRun(
                start, start + len(value),
                TextAddress(0, False, 0, pos),
                len(text), current_page,
            )
        )
    if parsed_native and runs and not any(
        anchor.page == parsed_native.page for anchor in pages
    ):
        address = next(
            (run.address for run in runs if run.address is not None),
            TextAddress(0, False, 0, 0),
        )
        pages.insert(
            0,
            NativePageAnchor(parsed_native.page, 0, address, False),
        )
    return TextSource("".join(pieces), tuple(runs), tuple(pages), native_cite)


@dataclass(frozen=True)
class _Word:
    value: str
    start: int
    end: int
    y: Optional[float] = None
    char_index: int = -1


_LIGATURES = {
    "ﬀ": "ff", "ﬁ": "fi", "ﬂ": "fl", "ﬃ": "ffi", "ﬄ": "ffl", "ſ": "s",
}

#: Each character as :func:`_words` reads it — its letters and digits folded
#: to lowercase ASCII, a space for anything else, nothing for a mark OCR
#: loses — filled in as characters are met.  Normalizing every character
#: afresh was most of what reading a long opinion's words cost.
_FOLDED: dict[str, str] = {}


def _folded(ch: str) -> str:
    """*ch* as :func:`_words` reads it (see _FOLDED)."""
    out: list[str] = []
    replacement = _LIGATURES.get(ch, ch)
    for c in unicodedata.normalize("NFKD", replacement).casefold():
        if unicodedata.combining(c):
            continue
        if c.isascii() and c.isalnum():
            out.append(c)
        elif c in "'’.":
            # OCR commonly loses these; joining is more stable than making
            # an extra one-letter token ("Court's" -> "courts").
            continue
        else:
            out.append(" ")
    folded = _FOLDED[ch] = "".join(out)
    return folded

# What a United States Reports PDF prints about itself.  The running head of
# every interior recto names the volume and the page the opinion *starts* on
# ("Cite as: 607 U. S. 7 (2025)   9"), and a preliminary print's cover repeats
# it ("Volume 607 U. S. Part 1 / Pages 7-10").  Both are read tolerantly: the
# glyph grouping these arrive through can lose a period ("607 U S 7") or split
# a word ("PRELIMINAR Y").
_PDF_CITE_AS_RE = re.compile(
    r"Cite\s+as:\s*(\d{1,4})\s*U\.?\s*S\.?\s*(\d{1,5})\b", re.IGNORECASE)
_PDF_COVER_VOLUME_RE = re.compile(
    r"Volume\s+(\d{1,4})\s*U\.?\s*S\.?\b", re.IGNORECASE)
_PDF_COVER_PAGES_RE = re.compile(r"Pages?\s+(\d{1,5})\s*[-–—]\s*\d{1,5}")
#: Pages of a reporter PDF to read before giving up on finding its citation.
#: A "Cite as:" head appears on the first interior recto; a cover, on page one.
_PDF_CITE_SCAN_PAGES = 12


def us_reports_cite_from_pdf(pdf_pages: Iterable) -> str:
    """The U.S. Reports citation a reporter PDF prints on itself, as
    "607 U.S. 7" — or "" when it prints none.

    An opinion published only as a preliminary print has no citation anywhere
    else yet: the Reporter revises the pagination precisely so it can be cited
    to the United States Reports before the bound volume exists, and prints
    that citation in the running heads.  Reading it there is what lets the
    page matching anchor such an opinion, and what supplies its pin cites.
    """
    for chars in list(pdf_pages or ())[:_PDF_CITE_SCAN_PAGES]:
        try:
            lines = group_lines(list(chars or ()))
        except Exception:
            continue
        head = " ".join(line.text for line in lines[:3])
        m = _PDF_CITE_AS_RE.search(head)
        if m:
            return f"{int(m.group(1))} U.S. {int(m.group(2))}"
        # A cover page names the volume and the range it prints; the opinion
        # starts on the first of those pages.
        whole = " ".join(line.text for line in lines)
        vol = _PDF_COVER_VOLUME_RE.search(whole)
        pages = _PDF_COVER_PAGES_RE.search(whole)
        if vol and pages:
            return f"{int(vol.group(1))} U.S. {int(pages.group(1))}"
    return ""


#: Pages of the Reporter's own apparatus that may trail an opinion without
#: matching any of it: the "Reporter's Note" a draft reporter appends, and
#: the blank leaf that can follow it.
_TRAILING_APPARATUS_PAGES = 2

#: Words a matched run needs before it may anchor a page.  A run of one or
#: two ordinary words — "and", "of the" — matches all over an opinion and
#: says nothing about where the page sits.  The reporter prints counsel and
#: amici listings at the foot of the page the opinion opens on, while the
#: text version carries them in the header, so those listings match nothing
#: nearby and scatter exactly such runs across the source; left in, they
#: drag the frontier past the whole of the following page.
_MIN_ANCHOR_BLOCK = 4


def _words(
    text: str,
    coords: Optional[list[tuple[Optional[float], int]]] = None,
) -> tuple[_Word, ...]:
    """OCR-tolerant word normalization with original-coordinate retention."""
    folded: list[str] = []
    origins: list[int] = []
    i = 0
    while i < len(text):
        ch = text[i]
        # A printed line-wrap hyphen is not part of the word.
        if ch in "-‐‑" and i + 1 < len(text):
            j = i + 1
            saw_break = False
            while j < len(text) and text[j].isspace():
                saw_break = saw_break or text[j] in "\r\n"
                j += 1
            if saw_break and j < len(text) and text[j].isalpha():
                i = j
                continue
        reads = _FOLDED.get(ch)
        if reads is None:
            reads = _folded(ch)
        if len(reads) == 1:
            folded.append(reads)
            origins.append(i)
        else:
            for out in reads:
                folded.append(out)
                origins.append(i)
        i += 1
    normalized = "".join(folded)
    out: list[_Word] = []
    for match in re.finditer(r"[a-z0-9]+", normalized):
        first = origins[match.start()]
        last = origins[match.end() - 1]
        y = None
        char_index = first
        if coords:
            values = [
                coords[k][0]
                for k in range(first, min(last + 1, len(coords)))
                if coords[k][0] is not None
            ]
            y = max(values) if values else None
            char_index = coords[first][1] if first < len(coords) else -1
        out.append(_Word(match.group(0), first, last + 1, y, char_index))
    return tuple(out)


def _line_variant(lines) -> tuple[_Word, ...]:
    text_parts: list[str] = []
    coords: list[tuple[Optional[float], int]] = []
    for line in lines:
        if text_parts:
            text_parts.append("\n")
            coords.append((None, -1))
        text_parts.append(line.text)
        coords.extend([(line.y, -1)] * len(line.text))
    return _words("".join(text_parts), coords)


def _page_variants(chars: list) -> tuple[tuple[_Word, ...], ...]:
    variants: list[tuple[_Word, ...]] = []
    raw_text: list[str] = []
    raw_coords: list[tuple[Optional[float], int]] = []
    for index, (chunk, box) in enumerate(chars or ()):
        chunk = str(chunk or "")
        raw_text.append(chunk)
        y = float(box[3]) if box is not None else None
        raw_coords.extend([(y, index)] * len(chunk))
    if raw_text:
        variants.append(_words("".join(raw_text), raw_coords))

    lines = group_lines(chars or [])
    if lines:
        variants.append(_line_variant(lines))

    boxes = [box for _ch, box in (chars or ()) if box is not None]
    if boxes:
        x0 = min(box[0] for box in boxes)
        x1 = max(box[2] for box in boxes)
        midpoint = (x0 + x1) / 2.0
        left = [
            (ch, box) for ch, box in chars
            if box is not None and (box[0] + box[2]) / 2.0 < midpoint
        ]
        right = [
            (ch, box) for ch, box in chars
            if box is not None and (box[0] + box[2]) / 2.0 >= midpoint
        ]
        if left and right:
            variants.append(
                _line_variant(group_lines(left) + group_lines(right))
            )

    unique: list[tuple[_Word, ...]] = []
    seen: set[tuple[str, ...]] = set()
    for variant in variants:
        key = tuple(word.value for word in variant)
        if key and key not in seen:
            seen.add(key)
            unique.append(variant)
    return tuple(unique)


class _SourceIndex:
    """The opinion's words and the lookups that match a page against them,
    built once for all of a PDF's pages.  Rebuilt for every page, and for
    each of its variants, they were most of the time a long opinion took to
    align — seconds of pure Python on a worker thread, every one of them
    taken from a window being scrolled."""

    def __init__(self, words: tuple[_Word, ...]) -> None:
        self.words = words
        self.values = tuple(word.value for word in words)
        self._starts = [word.start for word in words]
        self._grams: dict[int, dict[tuple[str, ...], list[int]]] = {}
        self._occurrences: Optional[dict[str, list[int]]] = None

    def grams(self, width: int) -> dict[tuple[str, ...], list[int]]:
        """Where each run of *width* words begins, in the opinion's order."""
        found = self._grams.get(width)
        if found is None:
            runs: dict[tuple[str, ...], list[int]] = defaultdict(list)
            values = self.values
            for i in range(max(0, len(values) - width + 1)):
                runs[values[i:i + width]].append(i)
            found = self._grams[width] = dict(runs)
        return found

    def occurrences(self) -> dict[str, list[int]]:
        """Where each word of four letters or more stands, in order."""
        if self._occurrences is None:
            found: dict[str, list[int]] = defaultdict(list)
            for i, value in enumerate(self.values):
                if len(value) >= 4:
                    found[value].append(i)
            self._occurrences = dict(found)
        return self._occurrences

    def token_index(self, source_offset: int) -> int:
        """The word that *source_offset* falls in (or after)."""
        return max(0, bisect.bisect_right(self._starts, source_offset) - 1)


def _alignment_candidates(
    source: _SourceIndex,
    page_words: tuple[_Word, ...],
    hints: Iterable[int] = (),
) -> list[int]:
    source_values = source.values
    page_values = tuple(word.value for word in page_words)
    votes: Counter[int] = Counter()

    width = 4 if min(len(source_values), len(page_values)) >= 8 else 2
    grams = source.grams(width)
    for i in range(max(0, len(page_values) - width + 1)):
        positions = grams.get(page_values[i:i + width], ())
        if len(positions) <= 8:
            for pos in positions:
                votes[pos - i] += 6

    occurrences = source.occurrences()
    for i, value in enumerate(page_values):
        positions = occurrences.get(value, ())
        if positions and len(positions) <= 8:
            for pos in positions:
                # Small bins tolerate one OCR insertion/deletion.
                delta = pos - i
                votes[int(round(delta / 4.0)) * 4] += 1

    for source_offset in hints:
        votes[source.token_index(source_offset)] += 10
    if not votes:
        # With heavily damaged OCR there may be no exact word or n-gram vote.
        # Probe the whole opinion evenly; insertion-ordered ``most_common(12)``
        # otherwise examines only its beginning and can never reach late pages.
        last = max(0, len(source_values) - min(
            len(source_values), len(page_values)
        ))
        starts = {
            int(round(last * slot / 11.0))
            for slot in range(12)
        } if last else {0}
        for start in sorted(starts):
            votes[start] = 1
    return [delta for delta, _score in votes.most_common(12)]


def _align_variant(
    source: _SourceIndex,
    page_words: tuple[_Word, ...],
    hints: Iterable[int] = (),
    between_tries=None,
) -> tuple[float, tuple[tuple[int, int, int], ...]]:
    """How well *page_words* match the source, and where: the best of the
    likeliest placements, each tried with a sequence match.
    *between_tries*, when given, is called before each try (see
    align_opinion_locations)."""
    if len(source.words) < 2 or len(page_words) < 2:
        return 0.0, ()
    source_values = source.values
    page_values = tuple(word.value for word in page_words)
    best_score = 0.0
    best_blocks: tuple[tuple[int, int, int], ...] = ()
    margin = max(12, min(40, len(page_values) // 4))
    for delta in _alignment_candidates(source, page_words, hints):
        if between_tries is not None:
            between_tries()
        lo = max(0, delta - margin)
        hi = min(len(source_values), delta + len(page_values) + margin)
        if hi - lo < 2:
            continue
        matcher = difflib.SequenceMatcher(
            None, page_values, source_values[lo:hi], autojunk=False
        )
        blocks = tuple(
            (block.a, lo + block.b, block.size)
            for block in matcher.get_matching_blocks()
            if block.size
        )
        matched = sum(size for _p, _s, size in blocks)
        longest = max((size for _p, _s, size in blocks), default=0)
        score = (
            0.85 * matched / max(1, len(page_values))
            + 0.15 * min(1.0, longest / 8.0)
        )
        if score > best_score:
            best_score, best_blocks = score, blocks
    return best_score, best_blocks


def _dominant_anchor_cluster(
    candidates: list[LocationAnchor],
    source_floor: Optional[int] = None,
) -> list[LocationAnchor]:
    """Return the main-text cluster on a physical PDF page.

    Reporter PDFs leave footnotes at the bottoms of their original pages,
    while text opinions commonly collect those notes after each writing.  A
    raw match can therefore jump into a detached footnote or a repeated running
    head.  Prefer non-footnote matches and the densest nearby source cluster.
    The same filtering is applied to the dense y-level navigation anchors, so
    clicking back from the top of a later PDF page cannot follow its running
    head to the beginning of the opinion.
    """
    if not candidates:
        return []
    body = [
        anchor for anchor in candidates
        if anchor.address is None or not anchor.address.footnote
    ]
    pool = body or candidates
    if source_floor is not None:
        forward = [
            anchor for anchor in pool
            if anchor.source_offset > source_floor + 2
        ]
        if forward:
            pool = forward
    ordered = sorted(pool, key=lambda anchor: anchor.source_offset)
    clusters: list[list[LocationAnchor]] = []
    for anchor in ordered:
        if (
            not clusters
            or anchor.source_offset - clusters[-1][-1].source_offset > 2500
        ):
            clusters.append([anchor])
        else:
            clusters[-1].append(anchor)
    return max(
        clusters,
        key=lambda group: (
            len(group),
            sum(anchor.confidence for anchor in group),
            -group[0].source_offset,
        ),
    )


def _dominant_boundary_anchor(
    candidates: list[LocationAnchor],
) -> Optional[LocationAnchor]:
    # Collected notes occur out of physical-page order in the text source.
    # Keep their dense anchors for precise navigation, but never let one claim
    # to be the beginning of the reporter page on which it was printed.
    body = [
        anchor for anchor in candidates
        if anchor.address is None or not anchor.address.footnote
    ]
    cluster = _dominant_anchor_cluster(body)
    return min(cluster, key=lambda anchor: anchor.source_offset) if cluster else None


# How a page's first words are looked for (see _PageTops): this many of them,
# past a running head of up to the difference; an opening found by a run of
# _SEED words; and _ENOUGH of the _OPENING words from there in agreement.
_TOP_WORDS = 64
_OPENING = 14
_SEED = 3
_ENOUGH = 7
# What a word that only one of the two has takes from their agreement.
_GAP = 1.1
# How many words further off a place may be for one more word in agreement.
_FAR = 100


def _reads_as(printed: str, word: str) -> bool:
    """Whether *printed*, in a scan's OCR, may be *word*, or the end of it,
    broken from its beginning on the page before."""
    if printed == word:
        return True
    if len(printed) < 4 or len(word) < 4:
        return False
    return (word.endswith(printed) or abs(len(printed) - len(word)) < 3
            and difflib.SequenceMatcher(
                None, printed, word, autojunk=False).ratio() >= 0.75)


def _run_on(page: tuple[str, ...], source: tuple[str, ...],
            backwards: bool = False) -> tuple[int, int, int]:
    """How far *page* and *source*, which go on from one place, agree: how
    many words of each, and how many agreed.  One may have a word that the
    other has not, or have as two what the other has as one ("U. S.", "ap
    plication").  *backwards*, they go back from it, last word first."""
    best = (0, 0, 0)
    best_score = 0.0
    # rows[i][j] is the best agreement of the page's first i words with the
    # source's first j, as (score, words agreed).
    rows: list[list[tuple[float, int]]] = [
        [(-_GAP * j, 0) for j in range(len(source) + 1)]]

    def pair(words: tuple[str, ...], end: int) -> str:
        first, second = words[end - 2:end]
        return second + first if backwards else first + second

    for i, printed in enumerate(page, start=1):
        above = rows[-1]
        row = [(-_GAP * i, 0)]
        for j, word in enumerate(source, start=1):
            score, agreed = above[j - 1]
            step = ((score + 1.0, agreed + 1) if _reads_as(printed, word)
                    else (score - 1.0, agreed))
            ways = [(above[j][0] - _GAP, above[j][1]),
                    (row[j - 1][0] - _GAP, row[j - 1][1])]
            if i > 1 and pair(page, i) == word:
                score, agreed = rows[-2][j - 1]
                ways.append((score + 1.0, agreed + 1))
            if j > 1 and pair(source, j) == printed:
                score, agreed = above[j - 2]
                ways.append((score + 1.0, agreed + 1))
            step = max(step, *ways)
            row.append(step)
            if step[0] > best_score:
                best_score, best = step[0], (i, j, step[1])
        rows.append(row)
    return best


def _head_length(top: tuple[str, ...], others: Iterable[tuple[str, ...]],
                 ) -> int:
    """How many of the words of *top* are the page's running head: those that
    the pages about it, *others*, begin with too, whatever the numbers."""
    def begins(words: tuple[str, ...]) -> int:
        # The page's number, which only every other page may begin with.
        return int(bool(words) and words[0].isdigit())

    start = begins(top)
    longest = 0
    for other in others:
        same = 0
        for word, theirs in zip(top[start:], other[begins(other):]):
            if word != theirs and not (word.isdigit() and theirs.isdigit()):
                break
            same += 1
        longest = max(longest, same)
    # Two pages may begin with "of the" and have no head in common.
    return start + longest if longest > 2 else start


class _PageTops:
    """Where in the opinion the first words of each page are.

    A page is matched as a whole, by its long runs of agreeing words, which
    says what it holds and not where it begins: the first lines of it may
    agree only in part, and its running head, a note or a quotation may agree
    with some other place.  *tops* are the first words of each page, in each
    reading of it (see _page_variants)."""

    def __init__(self, source: TextSource, index: _SourceIndex,
                 tops: dict[int, tuple], lengths: dict[int, int]) -> None:
        self._index = index
        self._tops = tops
        self._lengths = lengths
        # Of each word of the opinion, how many of its body come before: the
        # notes, which stand together after a writing, are on no page's way
        # to the next.
        notes = iter(sorted((run.start, run.end) for run in source.runs
                            if run.address is not None
                            and run.address.footnote))
        note = next(notes, None)
        self._before: list[int] = []
        self._in_note: list[bool] = []
        body = 0
        for word in index.words:
            while note is not None and note[1] <= word.start:
                note = next(notes, None)
            in_note = note is not None and note[0] <= word.start
            self._before.append(body)
            self._in_note.append(in_note)
            body += not in_note

    def find(self, page: int, near: int, after: Optional[int],
             ) -> Optional[int]:
        """The word of the opinion that *page* begins with, if it can be
        told: about *near*, or within a page of *after*, the word that the
        page before it begins with."""
        reach = self._lengths.get(page - 1, 0) + 40
        before = self._before

        def in_reach(word: int) -> bool:
            return (abs(before[word] - before[near]) <= reach
                    or after is not None
                    and 0 < before[word] - before[after] <= reach)

        found: list[int] = []
        for reading, top in enumerate(self._tops.get(page, ())):
            head = _head_length(top, [
                tops[reading] for near_by in (-2, -1, 1, 2)
                for tops in [self._tops.get(page + near_by, ())]
                if len(tops) > reading])
            best = self._opening(top[head:], near, in_reach)
            if best is not None:
                found.append(best)
        # One that takes two columns for one, or one for two, can miss the
        # first lines and find itself in a later one.
        return min(found, default=None)

    def _opening(self, top: tuple[str, ...], near: int, in_reach,
                 ) -> Optional[int]:
        """The word of the opinion where *top* first agrees with it.  Of
        places that read alike, the one nearer *near*."""
        values = self._index.values
        grams = self._index.grams(_SEED)
        for at in range(len(top) - _SEED + 1):
            best = None
            for word in grams.get(top[at:at + _SEED], ()):
                if not in_reach(word) or self._in_note[word]:
                    continue
                _i, _j, agreed = _run_on(
                    top[at:at + _OPENING], values[word:word + _OPENING + 3])
                if agreed < min(_ENOUGH, len(top) - at):
                    continue
                back, first, more = _run_on(
                    top[:at][::-1], values[max(0, word - at - 6):word][::-1],
                    backwards=True)
                begins = word - first
                printed = top[at - back]
                if printed != values[begins] and values[begins].endswith(
                        printed):
                    # The end of a word that the page before begins.
                    begins += 1
                away = abs(self._before[word] - self._before[near])
                candidate = (away / _FAR - agreed - more, begins)
                if best is None or candidate < best:
                    best = candidate
            if best is not None:
                return best[1]
        return None


def _exact_tops(rows: list[PageBoundary], tops: _PageTops,
                source: TextSource, index: _SourceIndex,
                between_pages=None) -> tuple[list[PageBoundary], set[int]]:
    """*rows* with each page beginning at its own first word, where that can
    be found and comes after the page before; and the pages it was found
    for."""
    placed: list[PageBoundary] = []
    found: set[int] = set()
    after: Optional[int] = None
    for row in rows:
        if between_pages is not None:
            between_pages()
        word = None
        if not row.exact and row.pdf_page > 0:
            near = index.token_index(row.source_offset)
            word = tops.find(row.pdf_page, near, after)
        if word is not None and (after is None or word > after):
            row = _moved(row, index.words[word].start, source)
            found.add(row.pdf_page)
        placed.append(row)
        after = index.token_index(row.source_offset)
    return placed, found


def _moved(row: PageBoundary, offset: int,
           source: TextSource) -> PageBoundary:
    return replace(row, source_offset=offset,
                   address=source.address_at(offset))


def _in_order(rows: list[PageBoundary],
              source: TextSource) -> list[PageBoundary]:
    """*rows*, any that begins before the page ahead of it put halfway from
    there to the next that does not."""
    placed: list[PageBoundary] = []
    for at, row in enumerate(rows):
        if placed and row.source_offset < placed[-1].source_offset:
            start = placed[-1].source_offset
            later = next((other.source_offset for other in rows[at + 1:]
                          if other.source_offset >= start), start)
            row = _moved(row, (start + later) // 2, source)
        placed.append(row)
    return placed


def _monotonic_boundaries(
    rows: list[PageBoundary], source: TextSource, sure: set[int],
) -> tuple[list[PageBoundary], set[int]]:
    """Repair fuzzy page-boundary outliers with a weighted monotonic chain,
    in which the *sure* pages count for more."""
    if len(rows) < 2:
        return rows, set()
    ordered = sorted(rows, key=lambda row: row.pdf_page)
    # Maximum-weight increasing subsequence.  A long run of mutually
    # consistent pages outweighs an attractive isolated match to repeated
    # language elsewhere in the opinion.
    scores: list[float] = []
    previous: list[int] = []
    for i, row in enumerate(ordered):
        # Exact reporter stars are hard constraints.  When they are mutually
        # monotonic, this weight makes every one part of the selected chain
        # while still allowing fuzzy rows between them to be rejected.
        weight = 1_000_000.0 if row.exact else max(
            0.1, float(row.confidence)
        ) * (2 if row.pdf_page in sure else 1)
        best_score = weight
        best_previous = -1
        for j in range(i):
            if ordered[j].source_offset > row.source_offset:
                continue
            candidate = scores[j] + weight
            if candidate > best_score:
                best_score = candidate
                best_previous = j
        scores.append(best_score)
        previous.append(best_previous)
    cursor = max(range(len(ordered)), key=lambda i: scores[i])
    kept: set[int] = set()
    while cursor >= 0:
        kept.add(cursor)
        cursor = previous[cursor]
    if len(kept) == len(ordered):
        return ordered, set()

    repaired_pages: set[int] = set()
    repaired: list[PageBoundary] = []
    kept_order = sorted(kept)
    for i, row in enumerate(ordered):
        if i in kept:
            repaired.append(row)
            continue
        before = [j for j in kept_order if j < i]
        after = [j for j in kept_order if j > i]
        if before and after:
            left, right = ordered[before[-1]], ordered[after[0]]
            span = right.pdf_page - left.pdf_page
            fraction = (
                (row.pdf_page - left.pdf_page) / span if span > 0 else 0.0
            )
            source_offset = int(round(
                left.source_offset
                + fraction * (right.source_offset - left.source_offset)
            ))
            confidence = min(left.confidence, right.confidence) * 0.7
        else:
            # A rejected edge outlier cannot be interpolated.  Clamping it to
            # the nearest kept row creates two reporter pages at one source
            # offset and can shift even the trustworthy row's pin cite.
            repaired_pages.add(row.pdf_page)
            continue
        repaired.append(PageBoundary(
            pdf_page=row.pdf_page,
            reporter_page=row.reporter_page,
            source_offset=source_offset,
            address=source.address_at(source_offset),
            confidence=confidence,
            exact=False,
        ))
        repaired_pages.add(row.pdf_page)
    return repaired, repaired_pages


def _complete_page_boundaries(
    rows: list[PageBoundary],
    source: TextSource,
    page_count: int,
    pdf: Optional[ReporterCitation],
) -> tuple[list[PageBoundary], set[int]]:
    """Interpolate pages whose OCR produced no trustworthy text match."""
    if not rows or page_count <= 0:
        return rows, set()
    by_page = {row.pdf_page: row for row in rows}
    known = sorted(by_page)
    inserted: set[int] = set()
    for page_index in range(page_count):
        if page_index in by_page:
            continue
        before = [page for page in known if page < page_index]
        after = [page for page in known if page > page_index]
        # Only a bounded gap has enough information to interpolate.  Clamping
        # unmatched leading/trailing pages to one known source offset creates
        # duplicate boundaries and can assign the wrong reporter page even to
        # the text that actually matched.
        if not before or not after:
            continue
        left, right = by_page[before[-1]], by_page[after[0]]
        span = right.pdf_page - left.pdf_page
        fraction = (
            (page_index - left.pdf_page) / span if span > 0 else 0.0
        )
        source_offset = int(round(
            left.source_offset
            + fraction * (right.source_offset - left.source_offset)
        ))
        confidence = min(left.confidence, right.confidence) * 0.55
        by_page[page_index] = PageBoundary(
            pdf_page=page_index,
            reporter_page=(pdf.page + page_index) if pdf else None,
            source_offset=source_offset,
            address=source.address_at(source_offset),
            confidence=confidence,
            exact=False,
        )
        inserted.add(page_index)
    return [by_page[page] for page in sorted(by_page)], inserted


def align_opinion_locations(
    source: TextSource,
    pdf_pages: list,
    *,
    pdf_cite: str = "",
    native_cite: str = "",
    us_cite: str = "",
    between_pages=None,
) -> OpinionLocationMap:
    """Align an opinion source with extracted PDF glyph pages.

    *between_pages*, when given, is called before each page is matched,
    and every few milliseconds while it is — before each reading of the
    page, and each placement of a reading tried: a worker's chance to stand
    aside while the window is busy (the GUI passes its ``_yield_to_ui``)."""
    native_cite = native_cite or source.native_cite
    native = parse_reporter_cite(native_cite)
    us = parse_reporter_cite(us_cite)
    pdf = parse_reporter_cite(pdf_cite) or us
    effective_pdf_cite = pdf.cite if pdf else pdf_cite
    # No coordinates: a source word has no height on a page, and is indexed
    # by its own first character — what _words gives without them.
    source_words = _words(source.text)
    source_index = _SourceIndex(source_words)

    exact_by_pdf: dict[int, NativePageAnchor] = {}
    if _same_reporter(native, pdf):
        for anchor in source.native_pages:
            if anchor.address.footnote:
                # Text renderers collect notes after a writing, whereas the
                # reporter prints them on their original pages.  A star inside
                # that collected note is not a main-text page boundary.
                continue
            page_index = anchor.page - pdf.page
            if 0 <= page_index < len(pdf_pages):
                existing = exact_by_pdf.get(page_index)
                if (
                    existing is None
                    or (not existing.explicit and anchor.explicit)
                ):
                    exact_by_pdf[page_index] = anchor

    dense: list[LocationAnchor] = []
    page_scores: dict[int, float] = {}
    matched_source_tokens: set[int] = set()
    matched_tokens_by_page: dict[int, set[int]] = {}
    source_frontier: Optional[int] = None
    tops: dict[int, tuple] = {}
    lengths: dict[int, int] = {}
    for page_index, chars in enumerate(pdf_pages or ()):
        if between_pages is not None:
            between_pages()
        hints = []
        exact = exact_by_pdf.get(page_index)
        if exact is not None:
            hints.append(exact.source_offset)
        best_score = 0.0
        best_words: tuple[_Word, ...] = ()
        best_blocks: tuple[tuple[int, int, int], ...] = ()
        variants = _page_variants(chars)
        tops[page_index] = tuple(
            tuple(word.value for word in variant[:_TOP_WORDS])
            for variant in variants)
        lengths[page_index] = max(map(len, variants), default=0)
        for variant in variants:
            if between_pages is not None:
                between_pages()
            score, blocks = _align_variant(
                source_index, variant, hints, between_pages)
            if score > best_score:
                best_score, best_words, best_blocks = score, variant, blocks
        matched = sum(size for _p, _s, size in best_blocks)
        minimum = 3 if len(best_words) < 20 else 5
        if matched < minimum or best_score < 0.16:
            continue
        reporter_page = pdf.page + page_index if pdf else None
        page_dense: list[LocationAnchor] = []
        page_source_tokens: set[int] = set()
        substantial = [b for b in best_blocks if b[2] >= _MIN_ANCHOR_BLOCK]
        for pdf_start, source_start, size in (substantial or best_blocks):
            page_source_tokens.update(range(source_start, source_start + size))
            samples = {0, size - 1}
            samples.update(range(0, size, 10))
            for delta in sorted(samples):
                if delta < 0 or delta >= size:
                    continue
                sw = source_words[source_start + delta]
                pw = best_words[pdf_start + delta]
                page_dense.append(
                    LocationAnchor(
                        sw.start,
                        source.address_at(sw.start),
                        page_index,
                        pw.y,
                        pw.char_index,
                        reporter_page,
                        best_score,
                    )
                )
        footnote_dense = [
            anchor for anchor in page_dense
            if anchor.address is not None and anchor.address.footnote
        ]
        main_dense = _dominant_anchor_cluster(
            [
                anchor for anchor in page_dense
                if anchor.address is None or not anchor.address.footnote
            ],
            source_frontier,
        )
        if main_dense:
            page_scores[page_index] = best_score
            lo = min(anchor.source_offset for anchor in main_dense)
            hi = max(anchor.source_offset for anchor in main_dense)
            page_tokens = {
                token for token in page_source_tokens
                if lo <= source_words[token].start <= hi
            }
            matched_tokens_by_page[page_index] = page_tokens
            matched_source_tokens.update(page_tokens)
            dense.extend(main_dense)
            source_frontier = max(
                source_frontier if source_frontier is not None else -1,
                max(anchor.source_offset for anchor in main_dense),
            )
        # A footnote is printed on its original page but commonly collected
        # after the writing in text.  Retain those out-of-order y-level anchors
        # so switching while reading a note still lands on that note.
        dense.extend(
            anchor for anchor in footnote_dense
            if anchor not in main_dense
        )

    # One hard boundary per exact marker; otherwise the first confidently
    # matched source word on the physical PDF page.
    boundaries: list[PageBoundary] = []
    for page_index in range(len(pdf_pages or ())):
        reporter_page = pdf.page + page_index if pdf else None
        exact = exact_by_pdf.get(page_index)
        if exact is not None:
            boundaries.append(
                PageBoundary(
                    page_index,
                    reporter_page,
                    exact.source_offset,
                    exact.address,
                    1.0,
                    True,
                )
            )
            continue
        candidates = [a for a in dense if a.pdf_page == page_index]
        first = _dominant_boundary_anchor(candidates)
        if first is not None:
            boundaries.append(
                PageBoundary(
                    page_index,
                    reporter_page,
                    first.source_offset,
                    first.address,
                    page_scores.get(page_index, first.confidence),
                    False,
                )
            )

    page_tops = _PageTops(source, source_index, tops, lengths)
    boundaries, sure = _exact_tops(boundaries, page_tops, source,
                                   source_index, between_pages)
    boundaries, repaired_pages = _monotonic_boundaries(
        boundaries, source, sure)
    boundaries, inserted_pages = _complete_page_boundaries(
        boundaries, source, len(pdf_pages or ()), pdf
    )
    # Once more for those now put about where they should be.
    boundaries, _sure = _exact_tops(boundaries, page_tops, source,
                                    source_index, between_pages)
    boundaries = _in_order(boundaries, source)
    repaired_pages.update(inserted_pages)
    if repaired_pages:
        # The page's match was demonstrably out of document order.  Its dense
        # y-level anchors would send PDF→text back to that same false passage;
        # retain the interpolated coarse boundary instead.
        dense = [
            anchor for anchor in dense
            if (
                anchor.pdf_page not in repaired_pages
                or (
                    anchor.address is not None
                    and anchor.address.footnote
                )
            )
        ]
        for page_index in repaired_pages:
            page_scores.pop(page_index, None)
        matched_source_tokens = set().union(*(
            tokens
            for page_index, tokens in matched_tokens_by_page.items()
            if page_index not in repaired_pages
        )) if matched_tokens_by_page else set()

    exact_boundaries = {
        boundary.pdf_page: boundary
        for boundary in boundaries
        if boundary.exact
    }
    if exact_boundaries:
        # An exact star marker is the source start of that physical page.
        # Drop body matches before it (normally a repeated running head), but
        # retain collected-footnote anchors because their source order is
        # intentionally unrelated to their printed page.
        dense = [
            anchor for anchor in dense
            if (
                anchor.pdf_page not in exact_boundaries
                or anchor.address is not None
                and anchor.address.footnote
                or anchor.source_offset
                >= exact_boundaries[anchor.pdf_page].source_offset
            )
        ]

    # Hard boundaries also act as coarse navigation anchors when exact text
    # matching on a page is poor.
    dense_keys = {
        (anchor.source_offset, anchor.pdf_page, anchor.y_pt) for anchor in dense
    }
    for boundary in boundaries:
        key = (boundary.source_offset, boundary.pdf_page, None)
        if key not in dense_keys:
            dense.append(
                LocationAnchor(
                    boundary.source_offset,
                    boundary.address,
                    boundary.pdf_page,
                    None,
                    -1,
                    boundary.reporter_page,
                    boundary.confidence,
                )
            )

    dense.sort(key=lambda a: (a.source_offset, a.pdf_page, -(a.y_pt or 0.0)))
    boundaries.sort(key=lambda b: (b.source_offset, b.pdf_page))
    exact_ratio = len(exact_by_pdf) / max(1, len(source.native_pages))
    text_coverage = len(matched_source_tokens) / max(1, len(source_words))
    mean_score = (
        sum(page_scores.values()) / len(page_scores) if page_scores else 0.0
    )
    confidence = min(
        1.0,
        max(exact_ratio, 0.55 * mean_score + 0.45 * text_coverage),
    )

    page_count = len(pdf_pages or ())
    matched_pdf_pages = tuple(sorted(page_scores))
    physical_coverage = len(matched_pdf_pages) / max(1, page_count)
    body_runs = [
        run for run in source.runs
        if (
            run.address is not None
            and not run.address.footnote
            and run.end > run.start
        )
    ]
    source_edges_covered = False
    if matched_source_tokens and body_runs:
        body_start = min(run.start for run in body_runs)
        body_end = max(run.end for run in body_runs)
        matched_start = min(
            source_words[token].start for token in matched_source_tokens
        )
        matched_end = max(
            source_words[token].end for token in matched_source_tokens
        )
        margin = max(20, int((body_end - body_start) * 0.20))
        source_edges_covered = (
            matched_start <= body_start + margin
            and matched_end >= body_end - margin
        )

    exact_pages = sorted(exact_by_pdf)
    if page_count <= 1:
        exact_ready = bool(exact_pages)
        fuzzy_ready = bool(
            matched_pdf_pages
            and text_coverage >= 0.18
            and mean_score >= 0.22
        )
    else:
        last_page = page_count - 1

        def reaches_last_page(seen) -> bool:
            """Whether *seen* carries the alignment to the end of the opinion.

            A draft reporter appends a "Reporter's Note" — it constitutes no
            part of the opinion, as it says itself, and so matches nothing in
            the text.  Insisting the last physical sheet match would veto the
            alignment of every opinion published that way, taking the page
            switching and the pin cites with it.  A short unmatched tail is
            allowed instead, but only when the source's own end was covered:
            an alignment that really did lose the last pages of the opinion
            fails that test.
            """
            if not seen:
                return False
            if seen[-1] == last_page:
                return True
            return (last_page - seen[-1] <= _TRAILING_APPARATUS_PAGES
                    and source_edges_covered)

        exact_ready = bool(
            len(exact_pages) >= 2
            and exact_pages[0] == 0
            and reaches_last_page(exact_pages)
        )
        fuzzy_ready = bool(
            len(matched_pdf_pages) >= 2
            and matched_pdf_pages[0] == 0
            and reaches_last_page(matched_pdf_pages)
            and physical_coverage >= 0.20
            and source_edges_covered
            and text_coverage >= 0.18
            and mean_score >= 0.22
        )
    physical_edges_covered = bool(
        page_count <= 1
        or (
            (0 in exact_pages or 0 in matched_pdf_pages)
            and (
                page_count - 1 in exact_pages
                or page_count - 1 in matched_pdf_pages
            )
        )
    )
    navigation_ready = bool(boundaries) and (exact_ready or fuzzy_ready)

    direct_pages = set(exact_pages) | set(matched_pdf_pages)
    direct_page_coverage = len(direct_pages) / max(1, page_count)
    max_unmatched_pages = 0
    current_gap = 0
    for page_index in range(page_count):
        if page_index in direct_pages:
            current_gap = 0
        else:
            current_gap += 1
            max_unmatched_pages = max(max_unmatched_pages, current_gap)
    # Approximate view switching can tolerate a broad interpolated interval.
    # A legal pin cite cannot: page-density differences make long linear gaps
    # capable of assigning the wrong reporter page.  Require most pages to
    # have direct text/exact anchors, with only short bounded gaps, before
    # enabling the inferred reporter for copy.  Very high overall coverage
    # permits one additional missing page in a local OCR-damaged run.
    copy_alignment_ready = bool(
        navigation_ready
        and (
            page_count <= 1
            or (
                (
                    direct_page_coverage >= 0.70
                    and max_unmatched_pages <= 2
                )
                or (
                    direct_page_coverage >= 0.80
                    and max_unmatched_pages <= 3
                )
            )
        )
    )
    pdf_is_us = _same_reporter(pdf, us)
    enough_inferred = copy_alignment_ready
    copy_ready = bool(
        us and pdf_is_us and enough_inferred
    )
    return OpinionLocationMap(
        source=source,
        anchors=tuple(dense),
        boundaries=tuple(boundaries),
        confidence=confidence,
        native_cite=native.cite if native else native_cite,
        pdf_cite=effective_pdf_cite,
        us_cite=us.cite if us else us_cite,
        copy_ready=copy_ready,
        copy_cite=us.cite if copy_ready and us else "",
        navigation_ready=navigation_ready,
        pdf_page_count=page_count,
        matched_pdf_pages=matched_pdf_pages,
        source_edges_covered=source_edges_covered,
        physical_edges_covered=physical_edges_covered,
        direct_page_coverage=direct_page_coverage,
        max_unmatched_pages=max_unmatched_pages,
        pages_ready=copy_alignment_ready,
    )


__all__ = [
    "ReporterCitation",
    "TextAddress",
    "TextRun",
    "NativePageAnchor",
    "TextSource",
    "LocationAnchor",
    "PageBoundary",
    "OpinionLocationMap",
    "StoredPageBoundary",
    "StoredPagination",
    "parse_reporter_cite",
    "build_text_source",
    "build_plain_text_source",
    "align_opinion_locations",
    "source_fingerprint",
    "block_positions",
    "blocks_by_position",
    "pagination_from_map",
    "pagination_to_json",
    "pagination_from_json",
    "location_map_from_pagination",
]
