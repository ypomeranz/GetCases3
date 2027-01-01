"""Finding a quotation in the text it is said to come from, and how the two
differ.

A :class:`Copy` is one source's text of an opinion: its words, the pages they
are on, who wrote them.  :func:`find` looks for a quotation in it, reading the
quotation as the Bluebook has it written: "[t]he" stands for "The", "[he]" for
whatever words it replaced, and an ellipsis for words left out.  Punctuation,
capitals, line breaks and hyphens are not compared: sources differ in them.
"""

from __future__ import annotations

import bisect
import difflib
import re
import unicodedata
from collections import defaultdict
from dataclasses import dataclass, field
from functools import cached_property, lru_cache
from typing import Optional

from citations import starred_page
from opinion_location import parse_reporter_cite

_WORD_RE = re.compile(r"[^\W_]+(?:['’`][^\W_]+)*")


@lru_cache(20_000)
def _key(word: str) -> str:
    """*word* as it is compared."""
    plain = unicodedata.normalize("NFKD", word).lower()
    return "".join(ch for ch in plain if ch.isalnum())


def squeezed(text: str) -> str:
    """*text*'s letters and digits, as they are compared."""
    return "".join(key for key, _start, _end in words_of(text))


def words_of(text: str) -> "list[tuple[str, int, int]]":
    """The words of *text*, as compared, each with its place."""
    return [(key, m.start(), m.end()) for m in _WORD_RE.finditer(text)
            if (key := _key(m.group()))]


# ---------------------------------------------------------------------------
# One source's text
# ---------------------------------------------------------------------------

@dataclass
class Note:
    start: int
    end: int
    number: str
    page: Optional[int]
    #: Where the text has its mark, if that is known.
    mark: Optional[int] = None


@dataclass
class Copy:
    """One source's text of an opinion."""

    source: str
    text: str
    #: The report whose pages these are ("410 U.S. 113"), and where each
    #: begins: ``[(place, page), …]``.
    page_cite: str = ""
    pages: list = field(default_factory=list)
    #: Where each writing begins: ``[(place, kind, label), …]``.
    parts: list = field(default_factory=list)
    notes: list = field(default_factory=list)
    #: Read off a scan by machine, so that a letter may be wrong.
    rough: bool = False
    url: str = ""
    #: Where the text is footnotes put after the opinion, with nothing to say
    #: what pages they are on: ``[(start, end), …]``.
    adrift: list = field(default_factory=list)
    #: Printed with the long s, which is read as an f ("caufe").
    long_s: bool = False
    #: What of it is a plurality's, once that is asked (pluralities.of).
    pluralities: object = None

    @cached_property
    def words(self) -> list:
        found = words_of(self.text)
        return [(key.replace("f", "s"), start, end)
                for key, start, end in found] if self.long_s else found

    @cached_property
    def keys(self) -> list:
        return [key for key, _start, _end in self.words]

    @cached_property
    def run(self) -> str:
        """Every word with nothing between them."""
        return "".join(self.keys)

    @cached_property
    def run_starts(self) -> list:
        """Where each word begins in :attr:`run`."""
        out, at = [], 0
        for key in self.keys:
            out.append(at)
            at += len(key)
        return out

    @cached_property
    def triples(self) -> dict:
        return self._grams(3)

    @cached_property
    def pairs(self) -> dict:
        return self._grams(2)

    def _grams(self, n: int) -> dict:
        out = defaultdict(list)
        for i in range(len(self.keys) - n + 1):
            out[tuple(self.keys[i:i + n])].append(i)
        return out

    def paged_as(self, cite: str) -> bool:
        """Whether its pages are those of the volume *cite* names."""
        mine, wanted = map(parse_reporter_cite, (self.page_cite, cite))
        return bool(self.pages and mine and wanted
                    and mine.volume == wanted.volume
                    and mine.reporter_key == wanted.reporter_key)

    def note_at(self, place: int) -> Optional[Note]:
        return next((note for note in self.notes
                     if note.start <= place < note.end), None)

    def page_of_text(self, place: int) -> Optional[int]:
        """The page of what is not in a footnote."""
        i = bisect.bisect_right(self.pages, (place, 10 ** 9)) - 1
        return self.pages[i][1] if i >= 0 else None

    def page_at(self, place: int) -> Optional[int]:
        if self.is_adrift(place):
            return None
        note = self.note_at(place)
        i = bisect.bisect_right(self.pages, (place, 10 ** 9)) - 1
        page = self.pages[i][1] if i >= 0 else None
        if note is not None:
            # The notes are gathered after the text; one that runs over
            # pages has their numbers in it.
            return page if i >= 0 and self.pages[i][0] >= note.start \
                else note.page
        return page

    def part_at(self, place: int) -> "tuple[str, str]":
        """The kind of writing at *place* ("majority", "dissent",
        "concurrence", "header", or "") and its label."""
        i = bisect.bisect_right([p[0] for p in self.parts], place) - 1
        return self.parts[i][1:] if i >= 0 else ("", "")

    def is_adrift(self, place: int) -> bool:
        return any(start <= place < end for start, end in self.adrift)


#: The most pages that may go by without a star.
_MOST_UNMARKED = 12


def _paged(stars: list, page_cite: str, ends: "list[int]") -> tuple:
    """The pages *stars* mark of the report *page_cite* names, as Copy.pages,
    and where the page can't be told: before the first star, where that is
    well on.  Another report's stars may be among them, so they are those that
    make the longest run of pages, each soon after the last."""
    first = parse_reporter_cite(page_cite)
    text = [(place, number) for place, number, note in stars
            if not note and first and first.page <= number]
    longest: list = []              # (length of the run to here, the one before)
    for i, (_place, number) in enumerate(text):
        best = (1, -1)
        for j in range(max(0, i - 40), i):
            if 0 <= number - text[j][1] <= _MOST_UNMARKED \
                    and longest[j][0] + 1 > best[0]:
                best = longest[j][0] + 1, j
        longest.append(best)
    if not text:
        return [], []
    at = max(range(len(text)), key=lambda i: longest[i][0])
    run = []
    while at >= 0:
        run.append(text[at])
        at = longest[at][1]
    run.reverse()
    pages = list(run)
    if run[0][1] > first.page or run[0][0] > 0:
        pages.insert(0, (0, first.page))
    # A note's own stars, and back to the text's page after the notes.
    pages += [(place, number) for place, number, note in stars
              if note and first.page <= number <= run[-1][1] + 5]
    for end in ends:
        before = [number for place, number in run if place < end]
        if before:
            pages.append((end, before[-1]))
    unknown = [(0, run[0][0])] if run[0][1] > first.page + 1 else []
    return sorted(pages, key=lambda each: each[0]), unknown


def copy_of_parts(parts, source: str, page_cite: str = "", *,
                  rough: bool = False, url: str = "") -> Copy:
    """A :class:`Copy` of an opinion parsed into its writings
    (google_scholar.OpinionPart), its star pages and footnote marks taken out
    of the words and their places kept."""
    pieces: list[str] = []
    length = 0
    stars: list = []                # (place, number, whether in a note)
    marked: dict = {}               # a footnote's id, the place of its mark
    writings, notes = [], []

    def add(text: str) -> None:
        nonlocal length
        pieces.append(text)
        length += len(text)

    def add_block(block, note: bool) -> str:
        """Adds *block*; the number it opens with, if it is a note."""
        number = ""
        for span in block.spans:
            if span.pagenum:
                page = starred_page(span.text)
                if page is not None:
                    stars.append((length, page, note))
                continue
            if span.fnref:
                marked[span.fnref] = length
                add(" ")
                continue
            if span.fndef:
                number = number or span.fndef
                add(" ")
                continue
            if span.sup and re.fullmatch(r"\s*[\[(]?\d{1,3}[\])]?\s*",
                                         span.text):
                add(" ")
                continue
            add(span.text)
        add("\n")
        return number

    numbers: dict = {}
    ends: list = []                 # of each writing's notes
    for part in parts:
        for block in [*part.blocks, *part.footnotes]:
            for span in block.spans:
                if span.fndef:
                    digits = re.search(r"\d+|[*†‡]+", span.text)
                    numbers[span.fndef] = digits.group() if digits else ""
    for part in parts:
        writings.append((length, part.kind, part.label))
        for block in part.blocks:
            add_block(block, False)
        current: Optional[Note] = None
        for block in part.footnotes:
            start = length
            opened = add_block(block, True)
            if opened or current is None:
                current = Note(start, length, numbers.get(opened, ""),
                               marked.get(opened))
                notes.append(current)
            current.end = length
        if part.footnotes:
            ends.append(length)
    pages, unknown = _paged(stars, page_cite, ends)
    if not pages:
        page_cite = ""
    copy = Copy(source, "".join(pieces), page_cite, pages, writings, notes,
                rough=rough, url=url)
    for note in copy.notes:
        note.mark = note.page
        note.page = copy.page_of_text(note.page) \
            if pages and note.page is not None else None
    if pages:
        copy.adrift = unknown + ([] if notes else _unpaged(copy))
    return copy


def _unpaged(copy: Copy) -> "list[tuple[int, int]]":
    """What follows each writing in *copy* that can only be its footnotes: the
    words after "It is so ordered", or more than a page's worth after the last
    page marked."""
    gaps = sorted(b[0] - a[0] for a, b in zip(copy.pages, copy.pages[1:]))
    usual = gaps[len(gaps) // 2]
    out = []
    edges = [p[0] for p in copy.parts] + [len(copy.text)]
    for (start, kind, _label), end in zip(copy.parts, edges[1:]):
        last = max([place for place, _p in copy.pages if place < end],
                   default=0)
        ordered = list(re.finditer(r"so ordered\W", copy.text[start:end])) \
            if kind == "majority" else []
        if ordered and end - start - ordered[-1].end() > 300:
            out.append((start + ordered[-1].end(), end))
        elif end - max(last, start) > 1.5 * usual:
            out.append((max(last, start), end))
    return out


#: What a word may end in instead, and be another form of it.
_ENDINGS = {"", "s", "es", "ed", "d", "ing", "er", "ly", "ies", "y", "ied",
            "e", "n", "en", "al"}


#: Letters taken for each other when a page is read by machine.
_LOOKALIKE = [set(pair) for pair in (
    "bh", "ce", "il", "nu", "fs", "ft", "oc", "hn", "vy", "l1", "i1", "o0")]


def _misread(one: str, other: str) -> bool:
    """Whether two words differ by a letter easily misread ("be", "he")."""
    apart = [{a, b} for a, b in zip(one, other) if a != b]
    return len(one) == len(other) and len(apart) == 1 \
        and apart[0] in _LOOKALIKE


def _another_form(one: str, other: str) -> bool:
    """Whether two words are forms of one ("signified", "signifies"), which
    no misreading of a scan makes of each other."""
    same = 0
    while same < min(len(one), len(other)) and one[same] == other[same]:
        same += 1
    return same >= 3 and any(
        one[i:] in _ENDINGS and other[i:] in _ENDINGS
        for i in range(max(3, same - 2), same + 1))


def copy_of_pages(texts: "list[str]", source: str, page_cite: str, *,
                  rough: bool = False, url: str = "") -> Copy:
    """A :class:`Copy` of a scan or official file, a page of the report on
    each of its pages, the first of them the one *page_cite* names."""
    first = parse_reporter_cite(page_cite)
    pages, length = [], 0
    for i, text in enumerate(texts):
        if first:
            pages.append((length, first.page + i))
        length += len(text) + 1
    return Copy(source, "\n".join(texts), page_cite, pages, rough=rough,
                url=url)


# ---------------------------------------------------------------------------
# A quotation, read for what it stands for
# ---------------------------------------------------------------------------

_ELLIPSIS = r"(?:\.\s?){3,4}|…\s?\.?|\*\s*\*\s*\*(?:\s*\*)*|(?:_\s?){3,}"
_TOKEN_RE = re.compile(
    r"(?P<skip>\[\s*(?:" + _ELLIPSIS + r")\s*\]|" + _ELLIPSIS + r")"
    r"|(?P<altered>[\w'’]*(?:\[[^\]]{0,300}\][\w'’]*)+)"
    r"|(?P<word>" + _WORD_RE.pattern + r")")


@dataclass
class _Token:
    key: str                        # as compared; "" for words replaced
    start: int
    end: int
    before: str = ""                # of an altered word, what is left of it
    after: str = ""

    @property
    def altered(self) -> bool:
        return bool(self.before or self.after)

    def answers(self, key: str) -> bool:
        if not self.altered:
            # Or part of it, where one splits a word that the other doesn't.
            return self.key.startswith(key) or key.startswith(self.key) \
                or self.key.endswith(key) or key.endswith(self.key)
        return (key.startswith(self.before) and key.endswith(self.after)
                and len(key) >= len(self.before) + len(self.after)
                and len(key) <= len(self.key) + 6)

    @property
    def pattern(self) -> str:
        if self.altered:
            return (re.escape(self.before) + r"[^\W_]{0,14}?"
                    + re.escape(self.after))
        return re.escape(self.key) if self.key else r"[^\W_]{0,250}?"


def pieces_of(quoted: str) -> "list[list[_Token]]":
    """The words of a quotation, in the pieces its ellipses leave."""
    out: list[list[_Token]] = [[]]
    for m in _TOKEN_RE.finditer(quoted):
        if m.group("skip"):
            out.append([])
        elif m.group("altered"):
            whole = m.group()
            if re.fullmatch(r"\[\s*sic\s*\.?\s*\]", whole, re.IGNORECASE):
                continue
            if re.search(_ELLIPSIS, whole):
                out.append([])
                continue
            if "[]" not in whole and not _key("".join(
                    re.findall(r"\[([^\]]*)\]", whole))):
                # "circumstances[.]": only its punctuation is changed.
                if key := _key(whole):
                    out[-1].append(_Token(key, m.start(), m.end()))
                continue
            before = _key(whole[:whole.index("[")])
            after = _key(whole[whole.rindex("]") + 1:])
            out[-1].append(_Token(
                _key(whole) if before or after else "",
                m.start(), m.end(), before, after))
        elif key := _key(m.group()):
            out[-1].append(_Token(key, m.start(), m.end()))
    pieces = []
    for piece in out:
        while piece and not piece[0].key:
            piece = piece[1:]
        while piece and not piece[-1].key:
            piece = piece[:-1]
        if piece:
            pieces.append(piece)
    return pieces


# ---------------------------------------------------------------------------
# Finding it
# ---------------------------------------------------------------------------

@dataclass
class Difference:
    """Words of a quotation that are not the source's: *quoted* is what it
    has, *original* what the source has there, either of which may be
    nothing."""

    quoted: str
    original: str
    #: Places: in the quotation, and in the copy.
    at: tuple
    there: tuple
    #: "changed", "added" (to the quotation) or "left out" (of it);
    #: "spelling" where the words are nearly the same; "citation" where all
    #: that was left out is a citation or a footnote's mark; "altered" beside
    #: words the quotation puts in brackets.
    kind: str = "changed"
    #: Borne out by a second reading of the scan.
    sure: bool = False


@dataclass
class Match:
    """Where a quotation was found in a copy."""

    copy: Copy
    start: int
    end: int
    #: The share of its words that are the source's.
    share: float = 1.0
    differences: list = field(default_factory=list)
    #: Its pieces come in another order in the source.
    out_of_order: bool = False

    @property
    def exact(self) -> bool:
        return not self.differences and not self.out_of_order

    def pages(self) -> "list[int]":
        first, last = (self.copy.page_at(self.start),
                       self.copy.page_at(max(self.start, self.end - 1)))
        if first is None or last is None:
            return [p for p in (first, last) if p is not None]
        return list(range(first, last + 1)) if first <= last <= first + 30 \
            else [first]


#: How much of the source an ellipsis may stand for, in letters.
_SKIPPED = 9000
#: The least share of a quotation's words that makes it that passage.
_ENOUGH = 0.7


def _exact(piece: "list[_Token]", copy: Copy) -> "list[tuple[int, int]]":
    """Every place *piece* is found word for word, as word numbers."""
    pattern = re.compile("".join(token.pattern for token in piece))
    starts = copy.run_starts
    out, at = [], 0
    while len(out) < 400:
        m = pattern.search(copy.run, at)
        if m is None:
            break
        at = m.start() + 1
        i = bisect.bisect_left(starts, m.start())
        if i < len(starts) and starts[i] == m.start() \
                and piece[0].answers(copy.keys[i]):
            j = bisect.bisect_left(starts, m.end())
            if piece[-1].altered and not piece[-1].after:
                out.append((i, j))      # "guide[]", of "guided"
                continue
            if (starts[j] if j < len(starts) else len(copy.run)) == m.end() \
                    and piece[-1].answers(copy.keys[j - 1]):
                out.append((i, j))
    return out


def find(quoted: str, copy: Copy, pages=(), fits=None) -> Optional[Match]:
    """The best match of *quoted* in *copy*, or None: the exact one on
    *pages* (pairs of first and last) of several, or, failing that, one that
    *fits* (a test of a :class:`Match`)."""
    pieces = pieces_of(quoted)
    if not pieces or not copy.keys:
        return None
    if copy.long_s:
        for token in [token for piece in pieces for token in piece]:
            token.key, token.before, token.after = (
                part.replace("f", "s")
                for part in (token.key, token.before, token.after))
    found = [_exact(piece, copy) for piece in pieces]
    if all(found):
        whole = _chained(found, copy)
        if whole:
            matches = [_match(copy, i, j) for i, j in whole]
            return max(matches, key=lambda m: (
                on_pages(m.pages(), pages), bool(fits and fits(m)),
                m.copy.part_at(m.start)[0] != "header"))
    body = next((place for place, kind, _label in copy.parts
                 if kind != "header"), 0)
    after = bisect.bisect_left([w[1] for w in copy.words], body)
    # In the opinion itself, before its syllabus.
    best = _nearly(quoted, pieces, found, copy, after)
    if after and (best is None or best.share < 0.9):
        best = _nearly(quoted, pieces, found, copy) or best
    return best


def on_pages(found: "list[int]", pages) -> bool:
    return any(low <= page <= high for page in found for low, high in pages)


def _match(copy: Copy, i: int, j: int, **more) -> Match:
    return Match(copy, copy.words[i][1], copy.words[j - 1][2], **more)


def _chained(found: list, copy: Copy) -> "list[tuple[int, int]]":
    """The places the pieces found follow one another."""
    out = []
    for start, end in found[0]:
        at = end
        for places in found[1:]:
            following = next(((i, j) for i, j in places if i >= at and
                              copy.run_starts[i] - copy.run_starts[at - 1]
                              <= _SKIPPED), None)
            if following is None:
                break
            at = following[1]
        else:
            out.append((start, at))
    return out


def _nearly(quoted: str, pieces: list, found: list, copy: Copy,
            after: int = 0) -> Optional[Match]:
    """The passage of *copy* most like the quotation, from the word *after*
    on."""
    found = [[place for place in places if place[0] >= after]
             for places in found]
    total = sum(1 for piece in pieces for token in piece if token.key)
    order = sorted(range(len(pieces)), key=lambda k: -len(pieces[k]))
    placed: dict = {}
    for k in order:
        near = None
        if placed:
            around = min(placed, key=lambda other: abs(other - k))
            near = placed[around][0], placed[around][1]
        if found[k] and (len(pieces[k]) > 2 or near):
            i, j = min(found[k], key=lambda place: abs(place[0] - near[0])) \
                if near else found[k][0]
            if near is None or abs(i - near[0]) < _SKIPPED / 4:
                placed[k] = (i, j, len(pieces[k]), [])
                continue
        got = _closest(quoted, pieces[k], copy, near, after)
        if got is not None:
            placed[k] = got
    if not placed:
        return None
    share = sum(p[2] for p in placed.values()) / max(1, total)
    if share < _ENOUGH and not any(
            p[2] >= 12 and p[2] >= 0.6 * len(pieces[k])
            for k, p in placed.items()):
        return None
    differences = [d for k in sorted(placed) for d in placed[k][3]]
    for k, piece in enumerate(pieces):
        if k not in placed:
            at = piece[0].start, piece[-1].end
            differences.append(Difference(quoted[at[0]:at[1]], "", at,
                                          (0, 0), "added"))
    starts = [placed[k][0] for k in sorted(placed)]
    return _match(copy, min(starts), max(p[1] for p in placed.values()),
                  share=share, differences=differences,
                  out_of_order=starts != sorted(starts))


def _without_strays(codes: list) -> list:
    """*codes* less a word or two at either end matched well away from the
    rest: "The possible harm" is not from "The Constitution requires the
    reverse.  '[T]he possible harm'"."""
    for _end in range(2):
        if (len(codes) > 2 and codes[0][0] == "equal"
                and codes[0][2] - codes[0][1] <= 2 and codes[1][0] == "insert"
                and codes[1][4] - codes[1][3] >= 3):
            _tag, q1, q2, _o1, _o2 = codes[0]
            o2 = codes[1][4]
            codes = [("replace", q1, q2, o2 - (q2 - q1), o2), *codes[2:]]
        # The other end the same way, read backward.
        codes = [(tag, -q2, -q1, -o2, -o1)
                 for tag, q1, q2, o1, o2 in reversed(codes)]
    return codes


def _closest(quoted: str, piece: "list[_Token]", copy: Copy,
             near, after: int = 0) -> Optional[tuple]:
    """Where *piece* nearly is: its first and last words there, how many of
    its own words are the source's, and the differences."""
    keys = [token.key for token in piece]
    if len(keys) < 3:
        return None
    grams, n = (copy.pairs, 2) if len(keys) < 9 else (copy.triples, 3)
    hits = []
    for q in range(len(keys) - n + 1):
        places = grams.get(tuple(keys[q:q + n]), ())
        if len(places) <= 60 or near:
            hits += [(place, q) for place in places
                     if place >= after and near is None or near
                     and place >= after and abs(place - near[0]) < _SKIPPED / 4]
    if not hits:
        return None
    hits.sort()
    span = int(1.6 * len(keys)) + 12
    best, low, seen = (0, 0, 0), 0, defaultdict(int)
    for high, (place, q) in enumerate(hits):
        seen[q] += 1
        while place - hits[low][0] > span:
            seen[hits[low][1]] -= 1
            if not seen[hits[low][1]]:
                del seen[hits[low][1]]
            low += 1
        if len(seen) > best[0]:
            best = len(seen), low, high
    first, last = hits[best[1]], hits[best[2]]
    lo = max(0, first[0] - first[1] - 6)
    hi = min(len(copy.keys), last[0] + (len(keys) - last[1]) + 8)
    there = copy.keys[lo:hi]
    # An altered word is whichever word there answers to it, about where it
    # should be.
    for t, token in enumerate(piece):
        if token.altered:
            options = [i for i, key in enumerate(there)
                       if token.answers(key)]
            if options:
                keys[t] = there[min(options, key=lambda i: abs(
                    i + lo - first[0] + first[1] - t))]
    codes = _without_strays(difflib.SequenceMatcher(
        None, keys, there, autojunk=False).get_opcodes())
    while codes and codes[0][0] in ("insert",):
        codes = codes[1:]
    while codes and codes[-1][0] in ("insert",):
        codes = codes[:-1]
    same = sum(q2 - q1 for tag, q1, q2, _o1, _o2 in codes if tag == "equal")
    if same < max(2, 0.4 * len(keys)):
        return None
    start = next(o1 for tag, _q1, _q2, o1, _o2 in codes if tag == "equal")
    end = next(o2 for tag, _q1, _q2, _o1, o2 in reversed(codes)
               if tag == "equal")
    differences = []
    for tag, q1, q2, o1, o2 in codes:
        if tag == "equal":
            continue
        if q1 == 0 or q2 == len(keys):
            # At its ends a changed word is matched with no more than as
            # many of the source's.
            if q1 == 0:
                o1 = max(o1, o2 - (q2 - q1))
            else:
                o2 = min(o2, o1 + (q2 - q1))
        ours, theirs = piece[q1:q2], there[o1:o2]
        if any(not token.key for token in ours):
            ours = [token for token in ours if token.key]
            if not ours or "".join(t.key for t in ours) in "".join(theirs):
                same += len(ours)
                continue
        if ours and "".join(t.key for t in ours) == "".join(theirs):
            same += len(ours)       # "well known", "well-known"
            continue
        places = [copy.words[lo + i] for i in range(o1, o2)]
        at = ((piece[q1].start, piece[q2 - 1].end) if q2 > q1 else
              (piece[max(0, q1 - 1)].end,) * 2)
        spot = ((places[0][1], places[-1][2]) if places else
                (copy.words[min(lo + o1, len(copy.words) - 1)][1],) * 2)
        differences.append(_difference(quoted, at, copy, spot))
    return lo + start, lo + end, same, differences


_CITED_RE = re.compile(
    r"\d+\s+[A-Z][\w.’' ]{0,24}?\s*(?:,\s*at\s*)?\d+|\b[Ii](?:d|bid)\.|"
    r"§|\bsupra\b|\binfra\b|\bn(?:ote)?\.\s*\d|\(\d{4}\)")


def _difference(quoted: str, at: tuple, copy: Copy,
                there: tuple) -> Difference:
    ours = quoted[at[0]:at[1]]
    theirs = re.sub(r"\s+", " ", copy.text[there[0]:there[1]])
    if not theirs:
        kind = "added"
    elif not ours:
        kind = "left out"
        if (_CITED_RE.search(copy.text[max(0, there[0] - 2):there[1] + 12])
                or re.fullmatch(r"[\W\d]*", theirs)):
            kind = "citation"
    elif "[" in quoted[at[0]:at[1] + 1] or "]" in quoted[
            max(0, at[0] - 1):at[1]]:
        kind = "altered"            # "[the Court] has", for "we have"
    else:
        a, b = _key(ours), _key(theirs)
        alike = difflib.SequenceMatcher(None, a, b).ratio()
        kind = ("spelling" if alike >= 0.75 and min(len(a), len(b)) > 3
                and not _another_form(a, b) or _misread(a, b) else "changed")
    return Difference(ours, theirs, at, there, kind)


def find_block(passage: str, copy: Copy) -> "Optional[tuple[int, Match]]":
    """How much of the end of *passage* was taken from *copy*: where in it
    that begins, and the match.  None unless some 30 words were, nearly word
    for word: words in common are not a quotation."""
    pieces = pieces_of(passage)
    tokens = [token for piece in pieces for token in piece]
    if len(tokens) < 30:
        return None
    tail = passage[tokens[-20].start:]
    end = find(tail, copy)
    if end is None or end.share < 0.8:
        return None
    # Back from there, for as long as the words keep agreeing.
    last = bisect.bisect_left([w[1] for w in copy.words], end.end)
    theirs = copy.keys[max(0, last - 2 * len(tokens)):last]
    blocks = [b for b in difflib.SequenceMatcher(
        None, [t.key for t in tokens], theirs, autojunk=False
    ).get_matching_blocks() if b.size > 1]
    if not blocks:
        return None
    begin = blocks[-1].a
    for one, following in zip(reversed(blocks[:-1]), reversed(blocks)):
        if (following.a - one.a - one.size > 8
                or following.b - one.b - one.size > 60):
            break
        if one.size >= 3:
            begin = one.a
    if len(tokens) - begin < 30:
        return None
    match = find(passage[tokens[begin].start:], copy)
    if match is None or match.share < 0.88:
        return None
    return tokens[begin].start, match
