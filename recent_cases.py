"""The cases opened lately, for Spotlight to suggest before others.

Every case opened is put here, from whichever source and as its text or its
scan: its name, citations, court and year, the latest opened first.  The list
is kept in a file beside the settings, so it lasts from one day to the next.
It is what :mod:`saved_cases` cannot know, which has only the opinions that
came from Google Scholar and when each was first saved.
"""

from __future__ import annotations

import json
import os
import re
from pathlib import Path
from typing import Callable, Optional

import scotus_index
from saved_cases import cite_key

#: How many cases are kept.
MOST = 200

#: Words that two cases on one page may share without being the same case.
_COMMON = frozenset("v vs versus the of and in re ex parte united states state "
                    "people commonwealth inc co corp company".split())


def _record(item: dict) -> Optional[dict]:
    """What is kept of a case described as a search result describes one, or
    None where it has no name yet or no page in a reporter."""
    name = re.sub(r"<[^>]+>", "", str(item.get("caseName")
                                      or item.get("case_name") or "")).strip()
    # One of each: "120 F.Supp. 128" is "120 F. Supp. 128".
    by_key: dict = {}
    for cite in map(str, item.get("citation") or []):
        if cite_key(cite).count(" ") == 2:
            by_key.setdefault(cite_key(cite), cite)
    cites = list(by_key.values())
    if not cites or not name or name == "opinion":
        return None
    return {"scholar_id": "", "name": name, "cites": cites,
            "court": str(item.get("court_id") or item.get("court") or ""),
            "year": str(item.get("dateFiled") or "")[:4]}


def _words(name: str) -> set:
    words = set(scotus_index.fold(name).split())
    return words - _COMMON or words


def _same_case(a: dict, b: dict) -> bool:
    """Whether two records are of one case: a page they are both cited to is
    not enough, since several short opinions can begin on it."""
    return (not {cite_key(c) for c in a["cites"]}.isdisjoint(
                cite_key(c) for c in b["cites"])
            and not _words(a["name"]).isdisjoint(_words(b["name"])))


class RecentCases:

    def __init__(self, path: "Callable[[], Path]") -> None:
        self._path = path
        self._read: Optional[list] = None

    @property
    def records(self) -> "list[dict]":
        """The cases, the latest opened first."""
        if self._read is None:
            self._read = self._load()
        return list(self._read)

    def _load(self) -> "list[dict]":
        try:
            saved = json.loads(self._path().read_text(encoding="utf-8"))
            return [{"scholar_id": "", "name": str(r["name"]),
                     "cites": [str(c) for c in r["cites"]],
                     "court": str(r["court"]), "year": str(r["year"])}
                    for r in saved][:MOST]
        except FileNotFoundError:
            return []
        except (OSError, ValueError, KeyError, TypeError) as exc:
            print(f"[recent] the cases opened lately were not read: {exc}")
            return []

    def _save(self) -> None:
        path = self._path()
        scratch = path.with_name(f"{path.name}.{os.getpid()}.tmp")
        kept = [{k: r[k] for k in ("name", "cites", "court", "year")}
                for r in self._read or []]
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            scratch.write_text(json.dumps(kept, ensure_ascii=False, indent=1),
                               encoding="utf-8")
            os.replace(scratch, path)
        except OSError as exc:
            print(f"[recent] the cases opened lately were not saved: {exc}")

    def opened(self, item: dict) -> None:
        """Put a case first: it has just been opened."""
        self._put(item, first=True)

    def learned(self, item: dict) -> None:
        """More is known of a case opened a moment ago — its name, its court —
        which leaves it where it is in the order."""
        self._put(item, first=False)

    def _put(self, item: dict, first: bool) -> None:
        new = _record(item)
        if new is None:
            return
        before = self.records
        same = [r for r in before if _same_case(r, new)]
        for old in same:
            if first:       # by the link, perhaps, that it was opened from
                new["name"] = old["name"]
            new["court"] = new["court"] or old["court"]
            new["year"] = new["year"] or old["year"]
            known = {cite_key(c) for c in new["cites"]}
            new["cites"] += [c for c in old["cites"]
                             if cite_key(c) not in known]
        after = [r for r in before if r not in same]
        after.insert(0 if first or not same else before.index(same[0]), new)
        del after[MOST:]
        if after != before:
            self._read = after
            self._save()

    # -- for the suggestions ------------------------------------------------

    def by_court(self) -> "tuple[list[scotus_index.Case], list[dict]]":
        """The Supreme Court's cases among them, as its index has them, and
        the records of the rest; each the latest opened first.  Reads the
        index if it has not been (under a second)."""
        court, others = [], []
        for record in self.records:
            found = _in_index(record)
            if found is None:
                others.append(record)
            elif found not in court:
                court.append(found)
        return court, others


def _in_index(record: dict) -> "Optional[scotus_index.Case]":
    if record["court"] not in ("", "scotus"):
        return None
    for cite in record["cites"]:
        for case in scotus_index.by_cite(cite):
            if not _words(record["name"]).isdisjoint(
                    _words(f"{case.name} {case.caption}")):
                return case
    return None
