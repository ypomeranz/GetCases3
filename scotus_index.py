"""Every Supreme Court opinion's name, citations and date, at hand offline.

``scotus_index.tsv.gz`` (built by ``tools/build_scotus_index.py``) lists each
opinion of the Court from 1791 on, and the separate writings on its orders:
its name as the Bluebook cites it, its U.S., S. Ct. and L. Ed. citations, the
date it was decided, its docket number and how much it is cited.  The text of
the opinions is not here.  With it the app can, without asking anyone:

* suggest cases while a name or citation is still being typed
  (:func:`suggest`);
* turn any of a case's citations into the U.S. Reports one its scan is filed
  under (:func:`us_cite`);
* give a case the year it was decided, where the early reports give only its
  term (:func:`decision_year`).

A case newer than the index is in it once the Court's own table of the Term
has been read (:func:`add_recent`).
"""

from __future__ import annotations

import bisect
import functools
import gzip
import os
import re
import sys
import threading
import unicodedata
from typing import Callable, Iterable, NamedTuple, Optional, Sequence

INDEX_FILENAME = "scotus_index.tsv.gz"

#: What an entry is: an opinion of the Court (or announcing its judgment), a
#: separate writing on an order, an opinion in chambers.
OPINION, SEPARATE, CHAMBERS = "o", "s", "c"

#: The early reporters: abbreviation, first U.S. volume, volumes.
_NOMINATIVE = (
    ("Dall.", 1, 4), ("Cranch", 5, 9), ("Wheat.", 14, 12), ("Pet.", 26, 16),
    ("How.", 42, 24), ("Black", 66, 2), ("Wall.", 68, 23),
)

#: Names a case is known by that are not in its caption, by its citation.
POPULAR_NAMES = {
    "3 U.S. 171": "Carriage Tax Case",
    "17 U.S. 518": "Dartmouth College Case",
    "40 U.S. 518": "Amistad",
    "60 U.S. 393": "Dred Scott",
    "157 U.S. 429": "Income Tax Case",
    "158 U.S. 601": "Income Tax Case",
    "198 U.S. 45": "Bakeshop Case",
    "221 U.S. 1": "Standard Oil Case",
    "295 U.S. 495": "Sick Chicken Case",
    "323 U.S. 214": "Japanese Internment Case",
    "343 U.S. 579": "Steel Seizure Case",
    "347 U.S. 483": "School Desegregation Cases",
    "369 U.S. 186": "Reapportionment Case",
    "403 U.S. 713": "Pentagon Papers Case",
    "418 U.S. 683": "Watergate Tapes Case",
    "462 U.S. 919": "Legislative Veto Case",
    "514 U.S. 549": "Gun-Free School Zones Case",
    "567 U.S. 519": "Obamacare Case Affordable Care Act",
}


#: A docket number that says its Term, as the Court's have since 1971.  Before,
#: the numbers began again at 1 each Term, and say nothing by themselves.
_DOCKET_RE = re.compile(r"\d{2}[-A]\d{1,5}")


class Case(NamedTuple):
    vol: int
    page: int
    date: str            # "1973-01-22", or as much of it as is known
    kind: str            # OPINION, SEPARATE or CHAMBERS
    rank: int            # how much it is cited, 0 to 999
    name: str            # "Roe v. Wade"
    cites: tuple         # parallels: ("93 S. Ct. 705", "35 L. Ed. 2d 147")
    docket: str          # "70-18"
    caption: str         # as the report prints it, where that is more

    @property
    def cite(self) -> str:
        return f"{self.vol} U.S. {self.page}"

    @property
    def nominative(self) -> str:
        """An early case by its reporter: "1 Cranch 137", or ""."""
        for abbr, first, volumes in _NOMINATIVE:
            if first <= self.vol < first + volumes:
                return f"{self.vol - first + 1} {abbr} {self.page}"
        return ""

    @property
    def full_cite(self) -> str:
        """As the Bluebook cites it: "5 U.S. (1 Cranch) 137"."""
        early = self.nominative
        if not early:
            return self.cite
        return f"{self.vol} U.S. ({early.rsplit(' ', 1)[0]}) {self.page}"

    @property
    def year(self) -> str:
        return self.date[:4]

    @property
    def dated_to_the_day(self) -> bool:
        return len(self.date) == 10


# ---------------------------------------------------------------------------
# Words
# ---------------------------------------------------------------------------

_INITIALS_RE = re.compile(r"\b(?:[a-z]\.){2,}")
_WORD_RE = re.compile(r"[a-z0-9]+")


def fold(text: str) -> str:
    """*text* in lower-case words, one space apart: "McCulloch v. Md." and
    "N.L.R.B." are "mcculloch v md" and "nlrb"."""
    text = text.replace("’", "'")
    if not text.isascii():
        text = unicodedata.normalize("NFKD", text).encode(
            "ascii", "ignore").decode("ascii")
    text = text.lower().replace("&", " and ").replace("'", "")
    if "." in text:
        text = _INITIALS_RE.sub(
            lambda m: m.group().replace(".", "") + " ", text)
    return " ".join(_WORD_RE.findall(text))


VERSUS_WORDS = {"v", "vs", "versus", "against"}
#: Words that may be left out of a query, or put in, without changing whose
#: case it is.
SMALL_WORDS = {"the", "of", "and", "et", "al", "a"}


def name_words(text: str) -> "list[str]":
    """The words of a case's name as typed, folded: "US v. Nixon" is as good
    as "United States v. Nixon"."""
    words = fold(text).split()
    if words[:1] == ["us"] and words[1:2] and words[1] in VERSUS_WORDS:
        words[:1] = ["united", "states"]
    return words


class NameQuery:
    """The words of a case's name, whole or still being typed, to hold cases
    against.  A word may be only the start of the case's, unless they are
    *whole*."""

    def __init__(self, words: "list[str]", whole: bool = False) -> None:
        end = " " if whole else ""
        self._typed = " " + " ".join(words) + end
        # "Walker v. State" is not the start of Walker v. United States.
        sought = [f" {w}{' ' if w == 'state' and before != 'united' else end}"
                  for before, w in zip(["", *words], words)]
        wanted = [s for w, s in zip(words, sought)
                  if w not in VERSUS_WORDS and w not in SMALL_WORDS]
        if not wanted:
            wanted = [s for w, s in zip(words, sought)
                      if w not in VERSUS_WORDS]
        # The longest is in the fewest cases, so it is looked for first.
        wanted.sort(key=len, reverse=True)
        self._wanted = wanted
        self.first = wanted[0] if wanted else "\0"
        self._left = self._right = None
        split = next((i for i, w in enumerate(words) if w in VERSUS_WORDS), None)
        if split:
            keep = VERSUS_WORDS | SMALL_WORDS
            self._left = [s for w, s in zip(words[:split], sought)
                          if w not in keep]
            self._right = [s for w, s in zip(words[split + 1:],
                                             sought[split + 1:])
                           if w not in keep]
        # One surname, whole, is as good on either side of the "v.": "heller"
        # is District of Columbia v. Heller before it is Heller v. Doe.
        self._surname = (f"{self.first.rstrip()} " if len(words) == 1
                         else None)

    def tier(self, name: str, text: str) -> "int | None":
        """How closely a case matches, the lower the closer, or None: 0 what
        it is popularly called; 1 and 2 its name; 3 and 4 the words of its
        name; 5 those of its caption or popular name.  *name* is the case's
        name, folded, between spaces; *text* that and, each after a "|", its
        caption and popular name."""
        if self.first not in text or any(
                w not in text for w in self._wanted[1:]):
            return None
        popular = text.rfind("|")
        if popular >= 0 and text[popular + 1:].strip() == self._typed.strip():
            return 0
        if self._surname and self._surname in name:
            return 1
        if name.startswith(self._typed):
            return 2 if self._surname else 1
        if self._left is not None:
            if self._sides(text, self._left, self._right):
                return 2
            # The one's words and the other's, all in one party's name, are
            # another case: "Lowe v. Lowe" is not S. Pac. Co. v. Lowe.
            if self._left and self._right and not self._sides(
                    text, self._right, self._left):
                return None
        if all(w in name for w in self._wanted):
            return 3 if self._left is None else 4
        return 5

    @staticmethod
    def _sides(text: str, left: "list[str]", right: "list[str]") -> bool:
        """Whether the words *left* are in the first party and those *right*
        in the second, in the case's name or its caption."""
        for form in text.split("|")[:2]:
            a, v, b = form.partition(" v ")
            if v and all(w in f"{a} " for w in left) and all(
                    w in f" {b} " for w in right):
                return True
        return False


_CITE_RE = re.compile(
    r"(?<![\w.])(\d{1,3})\s*"
    r"(U\.?\s*S\.?|S\.?\s*Ct\.?|L\.?\s*Ed\.?(?:\s*2d)?|Dall\.?|Cranch|"
    r"Wheat\.?|Pet\.?|How\.?|Black|Wall\.?)"
    r"\s*(?:\(\s*\d+\s+[A-Za-z.]+\s*\)\s*)?(\d{1,4})?(?!\w)",
    re.IGNORECASE)


def _cite_key(vol, reporter: str, page) -> tuple:
    return (int(vol), re.sub(r"[^a-z0-9]", "", reporter.lower()), int(page))


def _us_volume(vol: int, reporter: str) -> int:
    """The U.S. Reports volume of a volume of *reporter*, 0 if it is none of
    the Reports'."""
    reporter = re.sub(r"[^a-z]", "", reporter.lower())
    if reporter == "us":
        return vol
    for abbr, first, volumes in _NOMINATIVE:
        if reporter == abbr.lower().rstrip("."):
            return first + vol - 1 if 1 <= vol <= volumes else 0
    return 0


# ---------------------------------------------------------------------------
# The index
# ---------------------------------------------------------------------------

def _path() -> str:
    base = getattr(sys, "_MEIPASS", "") or os.path.dirname(
        os.path.abspath(__file__))
    return os.path.join(base, INDEX_FILENAME)


def _read(path: str) -> "list[Case]":
    cases = []
    try:
        with gzip.open(path, "rt", encoding="utf-8") as f:
            for line in f:
                cols = line.rstrip("\n").split("\t")
                if len(cols) != 9:
                    continue
                vol, page, date, kind, rank, name, cites, docket, cap = cols
                cases.append(Case(
                    int(vol), int(page), date, kind, int(rank), name,
                    tuple(cites.split(";")) if cites else (), docket, cap))
    except (OSError, ValueError) as exc:
        print(f"[scotus-index] could not read {path}: {exc}")
    return cases


class Index:
    """The cases, and the ways into them.  Built once, and not changed: a
    newer case makes a new one (see :func:`add_recent`)."""

    def __init__(self, cases: "Iterable[Case]") -> None:
        self.cases = sorted(cases, key=lambda c: (c.vol, c.page, -c.rank))
        self._places = [(c.vol, c.page) for c in self.cases]
        self._parallels: dict = {}
        self._dockets: dict = {}
        # One string a case, its words between spaces, so that a case with a
        # word beginning "wad" is one with " wad" in it: a scan of them all
        # takes a few milliseconds, with no index of words to keep.
        self._names: list = []
        self._words: list = []
        for i, case in enumerate(self.cases):
            name = f" {fold(case.name)} "
            # A page's leading case has the popular name, not one that ends
            # on it: they are in order of rank.
            popular = (POPULAR_NAMES.get(case.cite, "")
                       if i == 0 or self._places[i - 1] != self._places[i]
                       else "")
            self._names.append(name)
            self._words.append(
                f"{name}| {fold(case.caption)} | {fold(popular)} ")
            if _DOCKET_RE.fullmatch(case.docket):
                self._dockets.setdefault(case.docket, []).append(i)
            for cite in case.cites:
                m = _CITE_RE.fullmatch(cite)
                if m and m.group(3):
                    self._parallels.setdefault(
                        _cite_key(*m.groups()), []).append(i)

    # --- by citation -------------------------------------------------------

    def at(self, vol: int, page: int) -> "list[Case]":
        """The cases that begin on a page of the U.S. Reports."""
        lo = bisect.bisect_left(self._places, (vol, page))
        hi = bisect.bisect_right(self._places, (vol, page))
        return self.cases[lo:hi]

    def running_over(self, vol: int, page: int) -> "Optional[Case]":
        """The opinion a page of the U.S. Reports is likely in: the last to
        begin before it, if another begins after it in the volume."""
        i = bisect.bisect_right(self._places, (vol, page))
        if 0 < i < len(self._places) and (
                self._places[i - 1][0] == vol == self._places[i][0]):
            return self.cases[i - 1]
        return None

    def by_cite(self, cite: str) -> "list[Case]":
        """The cases at a citation in any of the Court's reporters."""
        m = _CITE_RE.search(cite or "")
        if not m or not m.group(3):
            return []
        us = _us_volume(int(m.group(1)), m.group(2))
        if us:
            return self.at(us, int(m.group(3)))
        return [self.cases[i]
                for i in self._parallels.get(_cite_key(*m.groups()), ())]

    def docketed(self, number: str) -> "list[Case]":
        """The cases of a docket number that is one Term's alone."""
        return [self.cases[i] for i in self._dockets.get(number, ())]

    def _by_partial_cite(self, m: "re.Match", limit: int,
                         order: Callable) -> "list[Case]":
        """The cases a citation still being typed may come to: "410 us 11"
        is 410 U.S. 11, 110, 113 …."""
        us, page = _us_volume(int(m.group(1)), m.group(2)), m.group(3) or ""
        if not us:
            return self.by_cite(m.group(0))[:limit]
        lo = bisect.bisect_left(self._places, (us, 0))
        hi = bisect.bisect_left(self._places, (us + 1, 0))
        found = [c for c in self.cases[lo:hi]
                 if str(c.page).startswith(page)]
        found.sort(key=lambda c: (str(c.page) != page, order(c),
                                  c.kind != OPINION, -c.rank))
        return found[:limit]

    # --- by name -----------------------------------------------------------

    def suggest(self, text: str, limit: int = 6,
                opened: "Sequence[Case]" = (), wanted=None) -> "list[Case]":
        """The cases *text* — a name or a citation, whole or still being
        typed — most likely means, best first.  Of cases it fits equally
        well, those *opened* lately come first, the latest before the others;
        one it fits less well follows the best.  Only those of the years
        *wanted*, a court_words.Wanted, if it is given."""
        latest = {case: n for n, case in enumerate(opened)}

        def order(case: Case) -> int:
            return latest.get(case, len(latest))

        if not re.search(r"[A-Za-z]", text or ""):
            return []           # a volume number, so far
        m = _CITE_RE.search(text)
        if m:
            found = self._by_partial_cite(m, limit, order)
            # "Roe v. Wade, 411 U.S. 113": the case of that name too, when
            # it is not the one at the citation.
            words = name_words(text[:m.start()])
            if m.group(3) and VERSUS_WORDS & set(words[1:]):
                named = [self.cases[i]
                         for _tier, _rank, i in sorted(self._matches(words))]
                if not any(case in named for case in found):
                    found = [*found[:limit - 2], *named[:2]]
            return found
        # "roe v wade 1973": the year is the case's, not its name's.
        year = re.search(r"\W\(?(1[789]\d\d|20\d\d)\)?\s*$", text)
        if year:
            text = text[:year.start()]
        words = name_words(text)
        if len("".join(words)) < 2:
            return []
        hits = self._matches(words)
        if not hits:
            # Its words as the Bluebook has them, or a shorthand at length.
            from name_index import ways_written
            hits = next(filter(None, map(self._matches,
                                         ways_written(words))), [])
        if wanted is not None:
            hits = [h for h in hits
                    if wanted.takes_year(self.cases[h[2]].year)]
        if year:
            dated = [h for h in hits
                     if self.cases[h[2]].year == year.group(1)]
            hits = dated or hits
        if not latest:
            hits.sort()
            return [self.cases[i] for _tier, _rank, i in hits[:limit]]
        hits.sort(key=lambda h: (h[0], order(self.cases[h[2]]), *h[1:]))
        # A match in its caption alone (see NameQuery.tier) is too slight to
        # be moved up.
        again = [h for h in hits[1:]
                 if h[0] % 6 < 5 and self.cases[h[2]] in latest]
        rest = [h for h in hits[1:] if h not in again]
        return [self.cases[i] for _tier, _rank, i in
                [*hits[:1], *again, *rest][:limit]]

    def named(self, text: str, limit: int = 3) -> "list[Case]":
        """The opinions of the Court called *text*, a whole name rather than
        one being typed: every word of it in the case's name or, party for
        party, its caption.  [] for the name of some other court's case."""
        words = name_words(text or "")
        hits = [h for h in self._matches(words, whole=True) if h[0] < 4]
        return [self.cases[i] for _tier, _rank, i in sorted(hits)[:limit]]

    def _matches(self, words: "list[str]",
                 whole: bool = False) -> "list[tuple[int, int, int]]":
        """(tier, -rank, place) of each case all of *words* are in, by how
        close a match it is (see :meth:`NameQuery.tier`): 6 and up is a
        writing on an order."""
        query = NameQuery(words, whole)
        hits = []
        first = query.first
        for i, text in enumerate(self._words):
            if first not in text:       # most of them, and cheaply
                continue
            tier = query.tier(self._names[i], text)
            if tier is not None:
                case = self.cases[i]
                hits.append((tier if case.kind == OPINION else tier + 6,
                             -case.rank, i))
        return hits


_lock = threading.Lock()
_index: "Optional[Index]" = None


def index() -> Index:
    """The index, read on first use (under a second)."""
    global _index
    with _lock:
        if _index is None:
            _index = Index(_read(_path()))
        return _index


def ready() -> bool:
    return _index is not None


def listed_cite(text: str) -> "Optional[tuple[int, int]]":
    """The volume and page the Court's own table of a Term gives a case, which
    it can misprint ("585 U.S.803", "608 U.S 278"); None for one whose page is
    not settled ("610/1")."""
    m = re.fullmatch(r"(\d+) ?U\. ?S\.? ?(\d+)", (text or "").strip())
    return (int(m.group(1)), int(m.group(2))) if m else None


def add_recent(rows: "Iterable") -> int:
    """Put in the cases of the Court's own table of a Term
    (scotus_recent.TermOpinion) that the index does not have; how many."""
    global _index
    import bluebook_names

    current = index()
    new = []
    for row in rows:
        cite = listed_cite(row.citation)
        if not cite or current.at(*cite):
            continue
        new.append(Case(*cite, row.date, OPINION, 500,
                        bluebook_names.abbreviate_case_name(row.name),
                        (), row.docket, row.name))
    if new:
        with _lock:
            _index = Index([*current.cases, *new])
            _added.update((case.vol, case.page) for case in new)
    return len(new)


#: Where the cases :func:`add_recent` put in begin.
_added: "set[tuple[int, int]]" = set()


def is_shipped(case: Case) -> bool:
    """Whether *case* is of the index as built, whose names were gone over,
    and not one the Court's table has given since, under its short title."""
    return (case.vol, case.page) not in _added


# ---------------------------------------------------------------------------
# What the app asks
# ---------------------------------------------------------------------------

def suggest(text: str, limit: int = 6, opened: "Sequence[Case]" = (),
            wanted=None) -> "list[Case]":
    return index().suggest(text, limit, opened, wanted)


def named(text: str, limit: int = 3) -> "list[Case]":
    return index().named(text, limit)


def by_cite(cite: str) -> "list[Case]":
    return index().by_cite(cite)


@functools.lru_cache(maxsize=512)
def us_cite(cite: str) -> str:
    """The U.S. Reports citation of the opinion at an S. Ct. or L. Ed. one —
    "93 S. Ct. 705" is 410 U.S. 113 — or "" when it is no such citation, or
    does not say which case it means: two opinions begin on the page, or it
    is one of orders, most of which the index does not have."""
    m = _CITE_RE.fullmatch((cite or "").strip())
    if not m or not m.group(3) or _us_volume(int(m.group(1)), m.group(2)):
        return ""
    found = index().by_cite(cite)
    if len(found) != 1 or found[0].kind != OPINION:
        return ""
    return found[0].cite


#: Words of a name that do not tell one case from another.
_NO_ONES = VERSUS_WORDS | SMALL_WORDS | {"ex", "parte", "in", "re", "rel", "united",
                               "states", "state", "co", "inc", "corp"}


def _called(found: "list[Case]", name: str) -> "list[Case]":
    """Those of *found*, the cases that begin on one page, that *name* is a
    name of: 71 U.S. 2 is both Ex parte Milligan and Brobst v. Brobst."""
    words = set(name_words(name)) - _NO_ONES
    shared = [len(words & set(name_words(f"{case.name} {case.caption}")))
              for case in found]
    best = max(shared, default=0)
    return [case for case, n in zip(found, shared) if n and n == best]


def opinion_at(*cites: str, name: str = "") -> "Optional[Case]":
    """The one opinion of the Court at the first of *cites* the index has.
    When several begin on the page, the one called *name*, or None."""
    for cite in cites:
        found = by_cite(str(cite or ""))
        if len(found) > 1 and name:
            found = _called(found, name) or found
        if found:
            return (found[0] if len(found) == 1 and found[0].kind == OPINION
                    else None)
    return None


def case_at(cite: str, name: str = "") -> "Optional[Case]":
    """The case the index has at *cite*, by itself: called *name*, if one is
    given.  Without one it is an opinion of the Court only, for a page of
    orders has many more than the one with a writing on it."""
    found = by_cite(str(cite or ""))
    if name:
        found = _called(found, name)
    if len(found) != 1 or not (name or found[0].kind == OPINION):
        return None
    return found[0]


def opinion_docketed(*numbers: str) -> "Optional[Case]":
    """The one opinion of the Court of the first of these docket *numbers*
    the index has ("24-568", "26A560"), or None."""
    for number in numbers:
        found = index().docketed(str(number or ""))
        if found:
            return (found[0] if len(found) == 1 and found[0].kind == OPINION
                    else None)
    return None


def decision_year(*cites: str, name: str = "", named: bool = False) -> str:
    """The year the case at any of *cites* was decided, where the day is
    known and every opinion there was decided that year, or "".  Of several
    that begin on a page, *name* says which is meant; with *named*, a case
    called something else is not the one asked about."""
    for cite in cites:
        m = _CITE_RE.fullmatch(str(cite or "").strip())
        if not m:
            continue
        found = index().by_cite(m.group(0))
        if named or (name and len(found) > 1):
            found = _called(found, name) or ([] if named else found)
        years = {c.year for c in found}
        if len(years) == 1 and all(c.dated_to_the_day for c in found):
            return years.pop()
    return ""
