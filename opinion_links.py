"""The links in the opinion on screen: where they lie in its text, and what
each opens."""

from __future__ import annotations

import threading
import time
import tkinter as tk
from dataclasses import replace
from typing import Callable, Iterator, Optional

from citation_reader import Action, CitationReader
from citations import cites_no_case
from google_scholar import is_how_cited_url
from load_watch import yield_to_ui
from scan_process import detect_links
from text_justify import padding_in
from text_links import (
    federal_constitution_only,
    scholar_anchors,
    special_citation_ranges,
    text_indexes,
    text_opinion_link_ranges,
)

#: The longest one slice of linking an opinion in place holds the Tk thread.
#: A long opinion has a few hundred citations, and linking them all at once
#: was a noticeable hitch in a scroll that met it.
_SLICE_S = 0.008

#: How far past a link of Google Scholar's its citation may run: Scholar
#: ends the link in the middle of "Matter of Joseph, 22 I. & N. Dec. 799".
_CITE_TAIL = 16

#: ``(start, end, tag)``: a link on a block's characters, its star pages
#: counted.
Run = tuple[int, int, str]


def _blocks_of(parts) -> dict[int, object]:
    """The blocks of an opinion's *parts*, notes included, by their ids."""
    return {id(block): block for part in parts or []
            for group in (getattr(part, "blocks", None),
                          getattr(part, "footnotes", None))
            for block in group or []}


def _is_mark(span) -> bool:
    """Whether *span* is a star page or a footnote's number, neither of which
    a citation's link takes in."""
    return bool(span.pagenum or span.fnref or span.fndef)


class OpinionLinks:
    """The links in the text widget *text*.

    Each is a tag of its own, beside the "citelink" every link has;
    ``on_click(tag)`` is told of a click on one.  ``post(fn, *args)`` hands a
    call to the Tk thread, and ``mark_of(block)`` answers the mark a block on
    screen begins at.

    An opinion's citations are read all together, so that an "Id." finds the
    case cited a paragraph before it (see text_links).  A long opinion not
    read yet is shown first, with none, and linked where it lies when they
    have been."""

    def __init__(self, text: tk.Text, on_click: Callable[[str], None],
                 post: Callable, mark_of: Callable) -> None:
        self._text = text
        self._on_click = on_click
        self._post = post
        self._mark_of = mark_of
        #: What each link opens, by its tag.
        self.actions: dict[str, Action] = {}
        self._made = 0
        self._drawing = 0       # how many times the text has been drawn
        self._reader = CitationReader({}, {})
        self._recap_specs: dict = {}
        # The citations read, by the id of the block they are in; for which
        # blocks; and which of those are shown without theirs, meanwhile.
        self._ranges: dict[int, list] = {}
        self._read_for: tuple[int, ...] = ()
        self._waiting: set[int] = set()

    def new(self, action: Action) -> str:
        """A tag for a link that opens *action*."""
        self._made += 1
        tag = f"lnk{self._made}"
        self.actions[tag] = action
        self._text.tag_bind(tag, "<Button-1>",
                            lambda _event: self._on_click(tag))
        return tag

    def words(self, tag: str) -> str:
        """The text of the link *tag*."""
        try:
            ranges = self._text.tag_ranges(tag)
            return self._text.get(ranges[0], ranges[-1]) if ranges else ""
        except tk.TclError:
            return ""

    # -- as the opinion is drawn ----------------------------------------------

    def start(self, parts, text: str, state_court: bool = False) -> None:
        """The text is about to be drawn afresh from an opinion of these
        *parts*, whose words are *text*.  In a state court's, a constitution
        that is not said to be the United States' is not linked."""
        self._drawing += 1
        self.actions.clear()
        short_cites, self._recap_specs = text_indexes(text)
        self._reader = CitationReader(short_cites, self._recap_specs)
        blocks = _blocks_of(parts)
        if tuple(blocks) == self._read_for:
            return              # the same opinion, or one part of it
        self._read_for = tuple(blocks)
        self._waiting = set()
        ranges = text_opinion_link_ranges(parts, state_court=state_court,
                                          defer_long=True)
        if ranges is not None:
            self._ranges = ranges
            return
        # A long opinion: Google Scholar's own links wait too, our reading
        # being what decides them.
        self._ranges = {}
        self._waiting = set(blocks)

        def run() -> None:
            yield_to_ui()       # the text first: it is being drawn
            try:
                found = text_opinion_link_ranges(parts,
                                                 state_court=state_court)
            except Exception as exc:
                print(f"[links] reading the opinion's citations failed: {exc}")
                found = {}
            self._post(self._link_waiting, blocks, found)

        threading.Thread(target=run, daemon=True).start()

    def pieces(self, block) -> Iterator[tuple[object, str]]:
        """*block*'s spans, parted where a link begins or ends: each with the
        tag of the link it is in, or ""."""
        runs = [] if id(block) in self._waiting else self._runs(block)
        pos = 0
        for span in block.spans:
            start, pos = pos, pos + len(span.text)
            at = start
            while runs and runs[0][0] < pos:
                lo, hi, tag = runs.pop(0)
                if at < lo:
                    yield replace(span, text=span.text[at - start:lo - start]
                                  ), ""
                yield (span if (lo, hi) == (start, pos) else replace(
                    span, text=span.text[lo - start:hi - start])), tag
                at = hi
            if at == start:
                yield span, ""
            elif at < pos:
                yield replace(span, text=span.text[at - start:]), ""

    def plain_pieces(self, text: str,
                     state_court: bool = False) -> Iterator[tuple[str, str]]:
        """An opinion that is one plain *text*, parted the same way."""
        try:
            links = detect_links(text)
        except Exception:
            links = self._reader.read(text).links
        else:
            if state_court:
                links = federal_constitution_only(links, text)
        pos = 0
        for start, end, action in links:
            if start < pos:
                continue
            if start > pos:
                yield text[pos:start], ""
            yield text[start:end], self.new(action)
            pos = end
        if pos < len(text):
            yield text[pos:], ""

    # -- where they lie -------------------------------------------------------

    def _runs(self, block) -> list[Run]:
        """The links in *block*, in order, none reaching from one span into
        the next.

        A citation we read takes over any link of Google Scholar's it
        overlaps, the whole of it: what else that takes in — its
        parenthetical, "(concurring opinion)", the comma between two
        parallel cites — is the same reference, and opens the same page.  A
        link of Scholar's that no citation touches stays one link, however
        many styled pieces it is set in, and is read whole."""
        ranges = self._ranges.get(id(block))
        read_already = ranges is not None
        if not read_already:
            ranges = special_citation_ranges(block.spans, self._recap_specs)
        anchors = scholar_anchors(block.spans)
        words = "".join(span.text for span in block.spans)
        tags: dict[tuple, str] = {}
        runs: list[Run] = []
        bare_id: Optional[tuple[int, int]] = None

        def citation(i: int) -> str:
            action = ranges[i][2]
            self._reader.cited(action)
            if ("citation", i) not in tags:
                tags["citation", i] = self.new(action)
            return tags["citation", i]

        def scholar_s(at: int) -> Optional[str]:
            k = next(k for k, (start, end, *_rest) in enumerate(anchors)
                     if start <= at < end)
            start, end, href, text = anchors[k]
            inside = [i for i, (lo, hi, _action) in enumerate(ranges)
                      if lo < end and start < hi]
            if inside:
                before = [i for i in inside if ranges[i][0] <= at]
                return citation(
                    max(before, key=lambda i: ranges[i][0]) if before
                    else min(inside, key=lambda i: ranges[i][0]))
            if is_how_cited_url(href) and (
                    cites_no_case(text)
                    or cites_no_case(words[start:end + _CITE_TAIL])):
                return None     # an agency's order, a foreign case: no opinion
            if ("scholar", k) not in tags:
                tags["scholar", k] = self.new(
                    self._reader.scholar_link(text, href))
            return tags["scholar", k]

        def plain(at: int, text: str) -> None:
            nonlocal bare_id
            reading = self._reader.read(text)
            for n, (start, end, action) in enumerate(reading.links):
                tag = self.new(action)
                if n == 0 and reading.joined and bare_id:
                    runs.append((*bare_id, tag))
                runs.append((at + start, at + end, tag))
            bare_id = (tuple(at + n for n in reading.bare_id)
                       if reading.bare_id else None)

        pos = 0
        for span in block.spans:
            begin = at = pos
            pos += len(span.text)
            if _is_mark(span):
                continue
            while at < pos:
                i = next((i for i, (lo, hi, _action) in enumerate(ranges)
                          if lo <= at < hi), None)
                if i is not None:
                    end = min(pos, ranges[i][1])
                    runs.append((at, end, citation(i)))
                else:
                    end = min([pos] + [lo for lo, _hi, _action in ranges
                                       if lo > at])
                    if span.link:
                        tag = scholar_s(at)
                        if tag is not None:
                            runs.append((at, end, tag))
                    elif not read_already:
                        plain(at, span.text[at - begin:end - begin])
                at = end
        runs.sort()
        return runs

    # -- linking the text where it lies ---------------------------------------

    def _link_waiting(self, blocks: dict, ranges: dict) -> None:
        """The citations of an opinion shown without them have been read:
        link them where they lie, and draw nothing again.  Dropped if the
        window has since shown another text, whose own were read for it."""
        if tuple(blocks) != self._read_for:
            return
        try:
            if not self._text.winfo_exists():
                return
        except tk.TclError:
            return
        self._ranges = ranges
        waiting, self._waiting = self._waiting, set()
        self._link_slice([block for key, block in blocks.items()
                          if key in waiting], self._drawing)

    def _link_slice(self, blocks: list, drawing: int) -> None:
        """Link *blocks*, in order, for a moment (_SLICE_S), then hand the Tk
        thread back and go on from there.  Stopped by the text's being drawn
        again since that *drawing* of it, which linked every block itself."""
        if drawing != self._drawing:
            return
        deadline = time.perf_counter() + _SLICE_S
        done = 0
        try:
            for block in blocks:
                self._link_block(block)
                done += 1
                if time.perf_counter() >= deadline:
                    break
            if done < len(blocks):
                self._text.after(1, self._link_slice, blocks[done:], drawing)
        except tk.TclError:
            return

    def _link_block(self, block) -> None:
        """Tag *block*'s links where its text lies on screen, past the
        padding that justifies it: a hyphenated word's visible copy is linked
        with the rest of it, the spaces between words are not."""
        mark = self._mark_of(block)
        runs = self._runs(block) if mark else []
        if not runs:
            return
        text = self._text
        pads = padding_in(text, mark, runs[-1][1])

        def at(offset: int) -> str:
            padding = sum(length for stands, length, _spaces in pads
                          if stands < offset)
            return f"{mark} + {offset + padding} chars"

        for lo, hi, tag in runs:
            ends = at(lo), at(hi)
            text.tag_add("citelink", *ends)
            text.tag_add(tag, *ends)
            before = 0
            for stands, length, spaces in pads:
                if spaces and lo <= stands < hi:
                    ends = (f"{mark} + {stands + before} chars",
                            f"{mark} + {stands + before + length} chars")
                    text.tag_remove("citelink", *ends)
                    text.tag_remove(tag, *ends)
                before += length
