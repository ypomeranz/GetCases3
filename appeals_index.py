"""The federal courts of appeals' published opinions, by name, at hand
offline.

``appeals_index.tsv.gz`` (built by ``tools/build_appeals_index.py``) lists
some 443,000: the name as the Bluebook cites it, the Federal Reporter
citation, the court and the year, the most cited first.  It is there to
suggest cases while a name or citation is being typed, after the Supreme
Court's (:mod:`scotus_index`).
"""

from __future__ import annotations

import re
from typing import NamedTuple, Optional

from name_index import LOOKS, IndexFile, NameIndex

#: The Federal Reporter's series, as the index writes them and as cited.
REPORTERS = {"f": "F.", "f2d": "F.2d", "f3d": "F.3d", "f4th": "F.4th"}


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


class Index(NameIndex):

    def _case(self, i: int) -> Case:
        name, vol, reporter, page, court, year = self._line(i).split("\t")
        return Case(name, int(vol), REPORTERS[reporter], int(page), court,
                    year)

    def _cited(self, text: str, limit: int) -> "tuple[Optional[list], str]":
        m = _CITE_RE.search(text)
        if m is None:
            return None, text
        name = text[:m.start()].rstrip(" ,")
        return (None if name else self.at(m, limit)), name

    def at(self, m: "re.Match", limit: int) -> "list[Case]":
        """The cases a citation, perhaps still being typed, may come to."""
        vol, series, page = m.group(1), m.group(2) or "", m.group(3) or ""
        found: list = []
        for reporter in ([f"f{series.lower()}"] if series or page
                         else REPORTERS):
            found += self._holding(f"\t{vol}\t{reporter}\t{page}",
                                   self._text, self._line_starts, LOOKS)
            if len(found) >= limit:
                break
        exact = f"\t{page}\t"
        found.sort(key=lambda i: (bool(page) and exact not in self._line(i),
                                  i))
        return [self._case(i) for i in found[:limit]]


# ---------------------------------------------------------------------------
# What the app asks
# ---------------------------------------------------------------------------

FILE = IndexFile("appeals_index.tsv.gz", Index)
index, suggest, named = FILE.index, FILE.suggest, FILE.named


def by_cite(cite: str) -> "list[Case]":
    """The cases that begin at a Federal Reporter citation."""
    m = _CITE_RE.fullmatch((cite or "").strip())
    if not m or not m.group(3):
        return []
    return [case for case in index().at(m, 6)
            if case.page == int(m.group(3))]
