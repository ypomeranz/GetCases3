"""The cases read before, for Spotlight to suggest while a query is typed.

The opinion database (:mod:`opinion_db`) keeps the text of every opinion
opened from Google Scholar.  :class:`SavedCases` holds the names and citations
of those that are not the Supreme Court's in memory, so that one is found
again at a keystroke; the Court's are all in :mod:`scotus_index`.  The cases
opened lately (:mod:`recent_cases`) go before them.
"""

from __future__ import annotations

import functools
import re
from typing import Iterable, NamedTuple

import bluebook_names
from scotus_index import NameQuery, fold, name_words


class SavedCase(NamedTuple):
    scholar_id: str      # "" where only its scan was opened
    stored_name: str     # as its source captions it
    cites: tuple
    court: str           # CourtListener's id, "ca2"
    year: str

    @property
    def cite(self) -> str:
        return self.cites[0] if self.cites else ""

    @property
    def name(self) -> str:
        return _bluebook_name(self.stored_name)


@functools.lru_cache(maxsize=256)
def _bluebook_name(name: str) -> str:
    return bluebook_names.abbreviate_case_name(
        bluebook_names.normal_case_caption(name))


def cite_key(cite: str) -> str:
    """ "707 F. 2d 548" and "707 f2d 548" alike: "707 f2d 548"."""
    m = re.match(r"\s*(\d+)\s+(.*?)(?:\s+(\d*))?\s*$", cite)
    if not m:
        return ""
    reporter = re.sub(r"[^a-z0-9]", "", m.group(2).lower())
    return f"{m.group(1)} {reporter} {m.group(3) or ''}".rstrip()


class SavedCases:
    """The saved cases of the courts below, latest read first."""

    def __init__(self, records: "Iterable[dict]",
                 recent: "Iterable[dict]" = ()) -> None:
        """*recent* are the cases opened lately, the latest first.  One whose
        text is among the saved *records* is that record, moved up."""
        saved = [r for r in records
                 if r["name"] and r["scholar_id"] and r["court"] != "scotus"]
        at: dict = {}
        for i, record in enumerate(saved):
            for cite in record["cites"]:
                at.setdefault(cite_key(cite), i)
        first, moved = [], set()
        for record in recent:
            i = next((at[key] for key in map(cite_key, record["cites"])
                      if key in at), None)
            if i is None:
                first.append(record)
            elif i not in moved:
                moved.add(i)
                first.append(saved[i])
        self.cases = [
            SavedCase(r["scholar_id"], r["name"], tuple(r["cites"]),
                      r["court"], r["year"])
            for r in (*first, *(r for i, r in enumerate(saved)
                                if i not in moved))]
        self._names = [f" {fold(c.stored_name)} " for c in self.cases]
        self._cites = [[cite_key(cite) for cite in c.cites]
                       for c in self.cases]

    def suggest(self, text: str, limit: int = 2,
                wanted=None) -> "list[SavedCase]":
        """The saved cases *text*, a name or a citation still being typed,
        most likely means, best first; only those *wanted*, a
        court_words.Wanted, if it is given."""
        if not re.search(r"[A-Za-z]", text or ""):
            return []           # a volume number, so far
        if re.match(r"\s*\d+\s+[A-Za-z]", text):
            typed = cite_key(text)
            return [case for case, cites in zip(self.cases, self._cites)
                    if any(c.startswith(typed) for c in cites)][:limit]
        words = name_words(text)
        if len("".join(words)) < 2:
            return []
        query = NameQuery(words)
        hits = [(tier, i) for i, name in enumerate(self._names)
                if (tier := query.tier(name, name)) is not None and tier < 4]
        if wanted is not None:
            hits = [h for h in hits
                    if wanted.takes_court(self.cases[h[1]].court)
                    and wanted.takes_year(self.cases[h[1]].year)]
        return [self.cases[i] for _tier, i in sorted(hits)[:limit]]
