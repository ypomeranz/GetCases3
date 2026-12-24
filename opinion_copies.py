"""An opinion's text as each source gives it, for a reader to show.

A case can be read in Google Scholar's copy or in another source's —
CourtListener's, static.case.law's — and a reader open on one may be given
the other later, to switch between them.  Each is an :class:`OpinionCopy`,
told apart by its ``mode``: "scholar", or "courtlistener" for any other
source.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field, replace
from functools import cached_property
from typing import Optional

from case_text import strip_html
from text_links import parsed_opinion

SCHOLAR = "scholar"
OTHER = "courtlistener"


@dataclass
class OpinionCopy:
    """One source's text of the opinion."""

    mode: str
    #: The source, by name, and the page it was read from.
    label: str = "Google Scholar"
    url: str = ""
    #: "scholar", "courtlistener" or "case_law".
    kind: str = SCHOLAR
    #: The opinion's writings in order, and every block of it.
    parts: list = field(default_factory=list)
    blocks: list = field(default_factory=list)
    #: The text as the source gave it, for a copy with no blocks.
    plain: str = ""
    #: The page a Scholar copy was read from, kept to open it again.
    html: str = ""
    #: The scan static.case.law's text belongs to, where that is known.
    scan_url: str = ""
    #: Said of the copy in the status line.
    note: str = ""

    @property
    def is_scholar(self) -> bool:
        return self.mode == SCHOLAR

    @property
    def is_case_law_scan(self) -> bool:
        """Whether this is the text of a known static.case.law scan, which is
        then what the case is remembered by."""
        return self.kind == "case_law" and bool(self.scan_url)

    @cached_property
    def words(self) -> str:
        """The text, without its formatting."""
        if self.blocks:
            from google_scholar import blocks_to_text
            try:
                return blocks_to_text(self.blocks) or self.plain
            except Exception as exc:
                print(f"[text] reading the {self.label} copy failed: {exc}")
        return self.plain

    @cached_property
    def _first_pages(self) -> list:
        """The star page in effect where each part begins."""
        pages, page = [], None
        for part in self.parts:
            pages.append(page)
            for block in part.blocks:
                for span in block.spans:
                    number = span.pagenum and re.search(r"\d+", span.text)
                    if number:
                        page = int(number.group())
        return pages

    def page_at(self, part: int) -> Optional[int]:
        """The star page *part* begins on, or None before the first star: a
        part shown by itself has no star ahead of it on screen."""
        pages = self._first_pages
        return pages[part] if part < len(pages) else None

    def opened_on(self) -> "tuple[str, str, dict]":
        """The url, the page and the keywords a reader is opened on to show
        this copy, with nothing asked for again."""
        if self.is_scholar:
            return self.url, self.html, {}
        given = {"cl_text": self.plain, "cl_parts": self.parts,
                 "cl_blocks": self.blocks,
                 "primary_source_label": self.label,
                 "primary_source_url": self.url,
                 "primary_source_kind": self.kind}
        if self.is_case_law_scan:
            given["history_pdf_url"] = self.scan_url
        return "", "", given


def scholar_copy(url: str, html: str, note: str = "") -> OpinionCopy:
    """The opinion on Google Scholar's page at *url*."""

    blocks, parts = parsed_opinion(html)
    # The parse is shared, and a reader sharpens its lead opinion's label in
    # place (OpinionWriters.label_lead), so the parts are its own.
    made = OpinionCopy(SCHOLAR, url=url, html=html, note=note, blocks=blocks,
                       parts=[replace(part) for part in parts])
    if not made.words:
        made.plain = strip_html(html)
        del made.words      # read again, now that there is something to read
    return made


class OpinionCopies:
    """The copies a reader holds, and which of them is on screen."""

    def __init__(self, first: OpinionCopy) -> None:
        self._held = {first.mode: first}
        self.shown = first

    @property
    def scholar(self) -> Optional[OpinionCopy]:
        return self._held.get(SCHOLAR)

    @property
    def other(self) -> Optional[OpinionCopy]:
        """The copy from any source but Google Scholar."""
        return self._held.get(OTHER)

    @property
    def best(self) -> OpinionCopy:
        """The copy to read the case's own particulars from: Google Scholar's
        where there is one."""
        return self.scholar or self.other

    @property
    def scholar_url(self) -> str:
        return self.scholar.url if self.scholar else ""

    @property
    def scholar_waits(self) -> bool:
        """Whether another source's copy is on screen while Google Scholar's
        is here to put in its place."""
        return not self.shown.is_scholar and bool(
            self.scholar and self.scholar.words)

    def add(self, copy: OpinionCopy) -> None:
        self._held[copy.mode] = copy

    def __iter__(self):
        return iter(list(self._held.values()))
