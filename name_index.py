"""Cases by the hundred thousand, to be found by name as it is typed.

They are not held one by one: the names are one long string, a line for each,
that a search runs through once, and a case is made of its line only when it
is to be shown.  The courts of appeals' cases (:mod:`appeals_index`) and the
states' (:mod:`states_index`) are kept so, each read from the file that ships
with the app.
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
from typing import Callable, Iterable, Optional

import bluebook_names
from scotus_index import _SMALL, _VERSUS, NameQuery, fold, name_words

#: Words that are in too many names to look for first.
_COMMON = frozenset("""united states inc corp co am natl intl in re v of the and
    ins assn bd commr city county state people commonwealth""".split())
#: How many lines a search looks at closely.  They are in order of how much
#: they are cited, so those left out are the least likely to be meant.
LOOKS = 1500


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


class NameIndex:
    """The cases, *text* as the file has them: a line each, and the names
    again, folded, to be searched.  Each line begins with the case's name, a tab
    after it, and ends with the year; the likeliest to be meant come first."""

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

    def _case(self, i: int):
        """The case on line *i*, as the index has it."""
        raise NotImplementedError

    def _cited(self, text: str, limit: int) -> "tuple[Optional[list], str]":
        """The cases that *text* means if it is a citation, or begins one,
        and otherwise None; and the name in it, without its citation."""
        raise NotImplementedError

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

    def suggest(self, text: str, limit: int = 6) -> list:
        """The cases *text* — a name or a citation, whole or still being
        typed — most likely means, best first."""
        return [case for _tier, case in self.ranked(text, limit)]

    def ranked(self, text: str, limit: int = 6) -> list:
        """The same, each with how close it is, the lower the closer (see
        scotus_index.NameQuery.tier)."""
        if not re.search(r"[A-Za-z]", text or ""):
            return []           # a volume number, so far
        cited, text = self._cited(text, limit)
        if cited is not None:
            return [(0, case) for case in cited]
        year = re.search(r"\W\(?(1[789]\d\d|20\d\d)\)?\s*$", text)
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
        return [(tier, self._case(i)) for tier, i in hits[:limit]]

    def named(self, text: str, limit: int = 3) -> list:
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
        first (see scotus_index.NameQuery.tier) — and among those as close,
        the ones with the last word whole."""
        query = NameQuery(words, whole)
        telling = [w for w in words if w not in _VERSUS | _SMALL]
        key = max(telling or words, key=lambda w: (w not in _COMMON, len(w)))
        end = " " if whole else ""
        places = dict.fromkeys((
            # Names that begin with it, however many hold its words.
            *self._holding(f"\n {' '.join(words)}{end}", self._names,
                           self._starts, LOOKS),
            *self._holding(f" {key}{end}", self._names, self._starts,
                           LOOKS)))
        typed = f" {' '.join(words)} "
        # "State v. S" is the start of a name, not State v. S. Ry. Co.
        whole_word = len(words[-1]) > 1
        hits = []
        for i in places:
            name = self._names[self._starts[i] + 1:self._starts[i + 1]]
            tier = query.tier(name, name)
            if tier is not None:
                hits.append((tier, whole_word and typed not in name, i))
        hits.sort()
        return [(tier, i) for tier, _partial, i in hits]


class IndexFile:
    """The index kept in *filename*, beside the app, as *make* reads it.
    ``loaded`` is None until it has been read."""

    def __init__(self, filename: str,
                 make: "Callable[[str], NameIndex]") -> None:
        self.filename = filename
        self._make = make
        self._lock = threading.Lock()
        self.loaded: "Optional[NameIndex]" = None

    def text(self) -> str:
        base = getattr(sys, "_MEIPASS", "") or os.path.dirname(
            os.path.abspath(__file__))
        try:
            with gzip.open(os.path.join(base, self.filename), "rt",
                           encoding="utf-8") as f:
                return f.read()
        except (OSError, EOFError, ValueError) as exc:
            print(f"[name-index] {self.filename} could not be read: {exc}")
            return ""

    def index(self) -> NameIndex:
        """The index, read on first use (a second or two)."""
        with self._lock:
            if self.loaded is None:
                self.loaded = self._make(self.text())
            return self.loaded

    def ranked(self, text: str, limit: int = 6) -> list:
        return self.loaded.ranked(text, limit) if self.loaded is not None else []

    def suggest(self, text: str, limit: int = 6) -> list:
        """The likeliest cases, or none until the index has been read: typing
        does not wait for it."""
        return self.loaded.suggest(text, limit) if self.loaded is not None else []

    def named(self, text: str, limit: int = 3) -> list:
        return self.loaded.named(text, limit) if self.loaded is not None else []
