"""The federal courts of appeals' published opinions, by name, at hand
offline.

``appeals_index.tsv.gz`` (built by ``tools/build_appeals_index.py``) lists
some 370,000: the name as the Bluebook cites it, the Federal Reporter
citation, the court and the year, the most cited first.  It is there to
suggest cases while a name or citation is being typed, after the Supreme
Court's (:mod:`scotus_index`).

With ten times the Court's cases, they are not held one by one: the names are
one long string, a line for each, that a search runs through once, and a case
is made of its line only when it is to be shown.
"""

from __future__ import annotations

import bisect
import functools
import gzip
import os
import re
import sys
import threading
from array import array
from typing import Iterable, NamedTuple, Optional

import bluebook_names
from scotus_index import _SMALL, _VERSUS, NameQuery, fold, name_words

INDEX_FILENAME = "appeals_index.tsv.gz"

#: The Federal Reporter's series, as the index writes them and as cited.
REPORTERS = {"f": "F.", "f2d": "F.2d", "f3d": "F.3d", "f4th": "F.4th"}

#: Words that are in too many names to look for first.
_COMMON = frozenset("""united states inc corp co am nat intl in re v of the and
    ins assn bd commr city county""".split())
#: How many lines a search looks at closely.  They are in order of how much
#: they are cited, so those left out are the least likely to be meant.
_LOOKS = 1500


class Case(NamedTuple):
    name: str            # "United States v. Carroll Towing Co."
    vol: int
    reporter: str        # "F.2d"
    page: int
    court: str           # CourtListener's id, "ca2"
    year: str

    @property
    def cite(self) -> str:
        return f"{self.vol} {self.reporter} {self.page}"


_CITE_RE = re.compile(
    r"(?<![\w.])(\d{1,3})\s*f(?:ed)?\.?(?:\s*(2d|3d|4th)\.?)?\s*"
    r"(\d{1,4})?(?!\w)", re.IGNORECASE)


@functools.lru_cache(maxsize=1)
def _abbreviations() -> "list[tuple[str, str]]":
    """The Bluebook's abbreviations, by the word each is for, both folded."""
    return sorted((word, fold(short)) for word, short
                  in bluebook_names._T6_SINGULAR.items()
                  if " " not in fold(short))


def _abbreviated(words: "list[str]") -> "list[list[str]]":
    """The ways *words* may stand in the index, beyond as they were typed: a
    name there is abbreviated, "Int'l Shoe Co.".  The last word may be only
    the start of the one meant."""
    known = dict(_abbreviations())
    whole = [known.get(w, w) for w in words[:-1]]
    last = words[-1]
    ends = [known[last]] if last in known else []
    if not ends and len(last) >= 4:
        ends = list(dict.fromkeys(
            short for word, short in _abbreviations()
            if word.startswith(last) and not short.startswith(last)))[:3]
    if not ends or whole != words[:-1]:
        ends.append(last)
    ways = [[*whole, end] for end in ends]
    # "American Civil Liberties Union" is ACLU there.
    ways.append(fold(bluebook_names.abbreviate_case_name(
        " ".join(words))).split())
    return [way for i, way in enumerate(ways)
            if way != words and way not in ways[:i]]


class Index:
    """The cases, *text* as the file has them: a line each, and the names
    again, folded, to be searched."""

    def __init__(self, text: str) -> None:
        self._text = text
        # Where each line starts, in the one string and in the other.
        self._line_starts, self._starts = array("Q", [0]), array("Q", [0])
        names, read, long = [], 0, 0
        while read < len(text):
            # Some lines at a time: this runs on a thread of its own, and one
            # long step would hold up the windows.
            end = text.find("\n", read + 40_000) + 1 or len(text)
            lines = text[read:end].splitlines()
            folded = fold(" 0newline0 ".join(
                line.partition("\t")[0] for line in lines)).split(
                    " 0newline0 ")
            for line, name in zip(lines, folded):
                read += len(line) + 1
                long += len(name) + 3
                self._line_starts.append(read)
                self._starts.append(long)
            names.append("".join([f"\n {name} " for name in folded]))
        self._names = "".join(names) + "\n"

    def __len__(self) -> int:
        return len(self._starts) - 1

    def _line(self, i: int) -> str:
        return self._text[self._line_starts[i]:self._line_starts[i + 1] - 1]

    def _case(self, i: int) -> Case:
        name, vol, reporter, page, court, year = self._line(i).split("\t")
        return Case(name, int(vol), REPORTERS[reporter], int(page), court,
                    year)

    @staticmethod
    def _holding(sought: str, text: str, starts: array,
                 most: int) -> "Iterable[int]":
        """The first *most* lines of *text*, by place, that hold *sought*."""
        at = text.find(sought)
        while at >= 0 and most:
            i = bisect.bisect_right(starts, at) - 1
            yield i
            most -= 1
            at = text.find(sought, starts[i + 1])

    def suggest(self, text: str, limit: int = 6) -> "list[Case]":
        """The cases *text* — a name or a citation, whole or still being
        typed — most likely means, best first."""
        if not re.search(r"[A-Za-z]", text or ""):
            return []           # a volume number, so far
        m = _CITE_RE.search(text)
        if m and not text[:m.start()].strip():
            return self._by_cite(m, limit)
        if m:
            text = text[:m.start()].rstrip(" ,")
        year = re.search(r"\W\(?(1[89]\d\d|20\d\d)\)?\s*$", text)
        if year:
            text = text[:year.start()]
        words = name_words(text)
        if len("".join(words)) < 3 or _SMALL.issuperset(words):
            return []
        hits = self._matches(words)
        for ways in _abbreviated(words) if len(hits) < limit else ():
            known = {i for _tier, i in hits}
            hits += [h for h in self._matches(ways) if h[1] not in known]
        if year:
            hits = [h for h in hits if self._line(h[1]).endswith(
                year.group(1))] or hits
        return [self._case(i) for _tier, i in hits[:limit]]

    def named(self, text: str, limit: int = 3) -> "list[Case]":
        """The cases called *text*, a whole name rather than one being
        typed."""
        words = name_words(text or "")
        if len("".join(words)) < 3 or _SMALL.issuperset(words):
            return []
        return [self._case(i) for tier, i in
                self._matches(words, whole=True)[:limit] if tier < 3]

    def _matches(self, words: "list[str]",
                 whole: bool = False) -> "list[tuple[int, int]]":
        """(tier, place) of the cases all of *words* are in, the closest
        first (see scotus_index.NameQuery.tier)."""
        query = NameQuery(words, whole)
        telling = [w for w in words if w not in _VERSUS | _SMALL]
        key = max(telling or words, key=lambda w: (w not in _COMMON, len(w)))
        end = " " if whole else ""
        places = dict.fromkeys((
            # Names that begin with it, however many hold its words.
            *self._holding(f"\n {' '.join(words)}{end}", self._names,
                           self._starts, _LOOKS),
            *self._holding(f" {key}{end}", self._names, self._starts,
                           _LOOKS)))
        hits = []
        for i in places:
            name = self._names[self._starts[i] + 1:self._starts[i + 1]]
            tier = query.tier(name, name)
            if tier is not None:
                hits.append((tier, i))
        hits.sort()
        return hits

    def _by_cite(self, m: "re.Match", limit: int) -> "list[Case]":
        """The cases a citation, perhaps still being typed, may come to."""
        vol, series, page = m.group(1), m.group(2) or "", m.group(3) or ""
        found: list = []
        for reporter in ([f"f{series.lower()}"] if series or page
                         else REPORTERS):
            found += self._holding(f"\t{vol}\t{reporter}\t{page}",
                                   self._text, self._line_starts, _LOOKS)
            if len(found) >= limit:
                break
        exact = f"\t{page}\t"
        found.sort(key=lambda i: (bool(page) and exact not in self._line(i),
                                  i))
        return [self._case(i) for i in found[:limit]]


# ---------------------------------------------------------------------------
# What the app asks
# ---------------------------------------------------------------------------

_lock = threading.Lock()
_index: "Optional[Index]" = None


def _read() -> str:
    base = getattr(sys, "_MEIPASS", "") or os.path.dirname(
        os.path.abspath(__file__))
    try:
        with gzip.open(os.path.join(base, INDEX_FILENAME), "rt",
                       encoding="utf-8") as f:
            return f.read()
    except (OSError, EOFError, ValueError) as exc:
        print(f"[appeals-index] could not be read: {exc}")
        return ""


def index() -> Index:
    """The index, read on first use (a second or two)."""
    global _index
    with _lock:
        if _index is None:
            _index = Index(_read())
        return _index


def ready() -> bool:
    return _index is not None


def by_cite(cite: str) -> "list[Case]":
    """The cases that begin at a Federal Reporter citation."""
    m = _CITE_RE.fullmatch((cite or "").strip())
    if not m or not m.group(3):
        return []
    return [case for case in index()._by_cite(m, 6)
            if case.page == int(m.group(3))]


def suggest(text: str, limit: int = 6) -> "list[Case]":
    """The likeliest cases, or none until the index has been read: typing
    does not wait for it."""
    return _index.suggest(text, limit) if _index is not None else []


def named(text: str, limit: int = 3) -> "list[Case]":
    return _index.named(text, limit) if _index is not None else []
