"""The state courts' most cited opinions, by name, at hand offline.

``states_index.tsv.gz`` (built by ``tools/build_states_index.py``) lists some
500,000, most of them of the states' highest courts: the name as the Bluebook
cites it, the citations, the court and the year, the most cited first.  It is
there to suggest cases while a name or citation is being typed, after the
Supreme Court's (:mod:`scotus_index`) and the courts of appeals'
(:mod:`appeals_index`).

The first line of the file is the reporters in it, and in each line after a
case's citations are together: "248 N.Y. 339;162 N.E. 99".
"""

from __future__ import annotations

import re
from typing import NamedTuple, Optional

from citations import reporter_family
from name_index import IndexFile, NameIndex


class Case(NamedTuple):
    name: str                   # "Palsgraf v. Long Island R.R. Co."
    cites: "tuple[str, ...]"    # the one to cite first
    court: str                  # CourtListener's id, "ny"
    year: str

    @property
    def cite(self) -> str:
        return self.cites[0]


_NUMBER_RE = re.compile(r"(?<![\w.])(\d{1,4})\s+(?=[A-Za-z])")
_WITH_PAGE_RE = re.compile(r"(.*[A-Za-z.\d])[\s,]+(\d{1,5})(?!\w).*", re.S)


def _key(reporter: str) -> str:
    """*reporter* by its letters and numbers alone, "cal4th"."""
    return re.sub(r"[^a-z0-9]", "", reporter.lower())


class Index(NameIndex):

    def __init__(self, text: str) -> None:
        reporters, _, cases = text.partition("\n")
        #: How each reporter is spelled there, by its key.
        self._reporters = {_key(r): r for r in reporters.split("\t") if r}
        super().__init__(cases)

    def _case(self, i: int) -> Case:
        name, cites, court, year = self._line(i).split("\t")
        return Case(name, tuple(cites.split(";")), court, year)

    def _spelled(self, reporter: str) -> str:
        """*reporter* as the index spells it, or "" if it is not there."""
        known = self._reporters.get(_key(reporter))
        if known is None:
            family = reporter_family(reporter)
            known = family and self._reporters.get(_key(family.canonical))
        return known or ""

    def _cited(self, text: str, limit: int) -> "tuple[Optional[list], str]":
        for m in _NUMBER_RE.finditer(text):
            name, rest = text[:m.start()].rstrip(" ,"), text[m.end():]
            paged = _WITH_PAGE_RE.fullmatch(rest)
            exact = self._spelled(paged.group(1)) if paged else ""
            if name:
                if exact:
                    return None, name
                continue
            volume = m.group(1)
            # What the citation meant would begin with, and how likely it is.
            starts = {f"{volume} {exact} {paged.group(2)}": 1} if exact else {}
            # Or its reporter is still being typed: "12 Cal. 4", "12 N.Y.2".
            typed, whole = _key(rest), self._spelled(rest)
            for key, spelled in self._reporters.items():
                if key.startswith(typed) or spelled == whole:
                    starts[f"{volume} {spelled} "] = (
                        1 if spelled == whole else 2)
            if starts:
                return self._at(volume, starts, limit), ""
        return None, text

    def _at(self, volume: str, starts: "dict[str, int]", limit: int) -> list:
        """The cases with a citation in *volume* that begins as one of
        *starts* does, the lowest there first — but before them all those
        cited so exactly."""
        places = {i for before in "\t;" for i in self._holding(
            f"{before}{volume} ", self._text, self._line_starts, len(self))}
        found = []
        for i in places:
            ranks = [0 if cite == start else rank
                     for cite in self._line(i).split("\t")[1].split(";")
                     for start, rank in starts.items()
                     if cite.startswith(start)]
            if ranks:
                found.append((min(ranks), i))
        return [self._case(i) for _rank, i in sorted(found)[:limit]]


FILE = IndexFile("states_index.tsv.gz", Index)
index, suggest, named = FILE.index, FILE.suggest, FILE.named
