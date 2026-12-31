"""The court and the year that a query names beside a case: "palsgraf ny",
"carroll towing 2d cir. 1947", "in re smith (Cal. Ct. App. 1980)".

They are read from words typed as they come — "ny", "N.Y.", "new york", "new
york court of appeals" — for the suggestions made while a query is typed
(:mod:`case_suggestions`).  A state is as often a party, and :func:`read`
takes it for one after a "v." or an "of"; what it does take for a court it
says whether it is sure of.  :func:`guess` reads more into a query that is no
case's name as it stands: a word not yet finished or misspelled, or a court
put before the name.
"""

from __future__ import annotations

import difflib
import functools
import re
from typing import NamedTuple, Optional

from court_catalog import (
    DISTRICT_COURTS, STATE_BLUEBOOK, STATE_COURTS, state_of_court)
from court_hints import (
    CIRCUIT_ORDINAL_IDS, SCOTUS_COURT_ID, classify_state_court)
from name_index import COMMON_WORDS
from scotus_index import SMALL_WORDS, VERSUS_WORDS, fold


class Wanted(NamedTuple):
    """The courts and the years asked for; a field left empty, any."""
    courts: frozenset = frozenset()     # by CourtListener's id, "ca2"
    states: frozenset = frozenset()     # any court of theirs, "new york"
    first: int = 0
    last: int = 9999

    @property
    def dated(self) -> bool:
        return (self.first, self.last) != (0, 9999)

    @property
    def placed(self) -> bool:
        return bool(self.courts or self.states)

    def takes_court(self, court: str) -> bool:
        return (not self.placed or court in self.courts
                or bool(self.states) and _state_of(court) in self.states)

    def takes_year(self, year: "str | int") -> bool:
        return not self.dated or (
            str(year).isdigit() and self.first <= int(year) <= self.last)


class Reading(NamedTuple):
    name: str           # what is left of the query, the case's name
    wanted: Wanted
    sure: bool          # or the words may be of the name as well

    def looser(self) -> "list[Wanted]":
        """What to look for where nothing is just as asked, the closest
        first: the state's other courts, a year or two off, then any year."""
        wanted, wider = self.wanted, []
        states = wanted.states or frozenset(
            filter(None, map(_state_of, wanted.courts)))
        if states != wanted.states:
            wider.append(wanted._replace(courts=frozenset(), states=states))
        if wanted.dated:
            near = wanted._replace(first=wanted.first - 2,
                                   last=wanted.last + 2)
            wider += [near._replace(courts=w.courts, states=w.states)
                      for w in (wanted, *wider)]
            if wanted.placed:
                wider.append(wanted._replace(first=0, last=9999))
        return wider


@functools.lru_cache(maxsize=4096)
def _state_of(court: str) -> str:
    """The state *court* is a court of, given by its id or, where it has
    none, as the Bluebook abbreviates it; "" for a federal court."""
    return state_of_court("" if "." in court else court, court)


# ---------------------------------------------------------------------------
# The words for them
# ---------------------------------------------------------------------------

_POSTAL = """al ak az ar ca co ct de fl ga hi id il in ia ks ky la me md ma mi
    mn ms mo mt ne nv nh nj nm ny nc nd oh ok or pa ri sc sd tn tx ut vt va wa
    wv wi wy dc""".split()
_POSTAL_STATES = """alabama alaska arizona arkansas california colorado
    connecticut delaware florida georgia hawaii idaho illinois indiana iowa
    kansas kentucky louisiana maine maryland massachusetts michigan minnesota
    mississippi missouri montana nebraska nevada new_hampshire new_jersey
    new_mexico new_york north_carolina north_dakota ohio oklahoma oregon
    pennsylvania rhode_island south_carolina south_dakota tennessee texas utah
    vermont virginia washington west_virginia wisconsin wyoming
    district_of_columbia""".replace("\n", " ").split()
_ALSO = {
    "alas": "alaska", "calif": "california", "cali": "california",
    "col": "colorado", "ida": "idaho", "kans": "kansas",
    "mississipi": "mississippi", "nebr": "nebraska", "n dak": "north dakota",
    "s dak": "south dakota", "n car": "north carolina",
    "s car": "south carolina", "n mex": "new mexico", "nyc": "new york",
    "new york city": "new york", "ore": "oregon", "penn": "pennsylvania",
    "penna": "pennsylvania", "oreg": "oregon", "wisc": "wisconsin",
    "wva": "west virginia", "w virginia": "west virginia",
    "washington dc": "district of columbia",
    "washington state": "washington", "pr": "puerto rico",
}
#: Words that are a state's postal abbreviation, but a name's, or another
#: word's beginning, before that.
_SLIGHT = frozenset("al co ct de hi id in la ma me ms mt or col".split())

#: Each state, and what is short for it, to its name.
_STATES: "dict[str, str]" = {
    **{fold(name): name for name in STATE_BLUEBOOK if "'" not in name},
    **{fold(abbr): name for name, abbr in STATE_BLUEBOOK.items()
       if "'" not in name},
    **{abbr: name.replace("_", " ")
       for abbr, name in zip(_POSTAL, _POSTAL_STATES)},
    **_ALSO,
}
_COURTS_OF = {state.lower(): courts for state, courts in STATE_COURTS}

#: The words for a state's courts, by what they are short for.
_LEVELS = {
    "court": "court", "courts": "court", "ct": "court", "cts": "court",
    "of": "", "the": "", "state": "", "in": "",
    "appeal": "appeals", "appeals": "appeals", "app": "appeals",
    "apps": "appeals", "appellate": "appeals", "supreme": "supreme",
    "sup": "supreme", "supr": "supreme", "highest": "supreme",
    "high": "supreme", "superior": "superior", "super": "superior",
    "division": "div", "div": "div", "term": "term",
    "criminal": "criminal", "crim": "criminal", "civil": "civil",
    "civ": "civil", "special": "special", "spec": "special",
    "chancery": "chancery", "ch": "chancery", "district": "",
    "dist": "", "commonwealth": "commonwealth", "commw": "commonwealth",
    "coa": "appeals", "cta": "appeals", "dca": "appeals", "sct": "supreme",
    "surrogate": "surrogate", "surrogates": "surrogate", "sur": "surrogate",
    "family": "family", "fam": "family",
}

_SCOTUS = frozenset((
    "scotus", "ussc", "supreme court", "sup ct", "us supreme court",
    "us supreme", "us sup ct", "us s ct", "us sct",
    "united states supreme court",
    "supreme court of the united states", "supreme court of the us"))

_CIRCUITS = {
    **CIRCUIT_ORDINAL_IDS, **{str(n): f"ca{n}" for n in range(1, 12)},
    "dc": "cadc", "d c": "cadc", "district of columbia": "cadc",
    "fed": "cafc", "federal": "cafc"}
_CIRCUIT_RE = re.compile(
    r"(?:(?:us |united states )?(?:ct|court) (?:of )?app(?:eals)? "
    r"(?:for )?(?:the )?)?"
    rf"({'|'.join(sorted(map(re.escape, _CIRCUITS), key=len, reverse=True))})"
    r" (?:cir|circ|circuit|cca)(?: (?:ct|court)(?: (?:of )?app(?:eals)?)?)?")
_CIRCUIT_ID_RE = re.compile(r"ca ?(\d{1,2}|dc|fc)|cir(?:cuit)? (\d{1,2})")

_DISTRICTS = {fold(abbr): cid for cid, abbr in DISTRICT_COURTS.items()}
_DISTRICTS.update({key.replace(" ", ""): cid
                   for key, cid in list(_DISTRICTS.items())
                   if len(key.replace(" ", "")) > 3})


class _Place(NamedTuple):
    courts: frozenset = frozenset()
    states: frozenset = frozenset()
    sure: bool = True       # a court's name and nothing else's


def _joined(phrase: str) -> str:
    """*phrase* with its initials together: "n y" is "ny"."""
    return re.sub(r"(?<!v )\b(?!v )[a-z](?: [a-z]\b)+",
                  lambda m: m.group().replace(" ", ""), phrase)


@functools.lru_cache(maxsize=2048)
def _place(phrase: str) -> "Optional[_Place]":
    """The court or the state that *phrase*, folded, is the name of."""
    phrase = _joined(re.sub(r"^(?:in the|from the|in|from) ", "", phrase))
    if phrase in _SCOTUS:
        return _Place(courts=frozenset((SCOTUS_COURT_ID,)),
                      sure="us" in phrase or "united" in phrase)
    m = _CIRCUIT_RE.fullmatch(phrase)
    if m:
        return _Place(courts=frozenset((_CIRCUITS[m.group(1)],)))
    m = _CIRCUIT_ID_RE.fullmatch(phrase)
    if m:
        court = {"dc": "cadc", "fc": "cafc"}.get(
            m.group(1), _CIRCUITS.get(m.group(1) or m.group(2)))
        return _Place(courts=frozenset((court,))) if court else None
    state = _STATES.get(phrase)
    if state:
        return _Place(states=frozenset((state,)), sure=False)
    if phrase in _DISTRICTS:
        return _Place(courts=frozenset((_DISTRICTS[phrase],)))
    if phrase in ("app div", "appellate division"):
        return _Place(courts=frozenset(("nyappdiv", "njsuperctappdiv")))
    return _state_court(phrase.split())


def _state_court(words: "list[str]") -> "Optional[_Place]":
    """The court of a state that *words* name, the state's own before or
    after the court's: "cal ct app", "supreme court of ohio"."""
    for n in range(min(len(words) - 1, 4), 0, -1):
        for state, level in ((words[:n], words[n:]), (words[-n:], words[:-n])):
            name = _STATES.get(" ".join(state))
            if name and all(w in _LEVELS for w in level):
                kinds = {_LEVELS[w] for w in level} - {""}
                if not kinds:
                    return None         # "state of ohio" is a party
                if name == "maryland" and kinds == {"appeals", "court"} and (
                        "appellate" in level or level == ["app", "ct"]):
                    # Its Court of Special Appeals, since 2022.
                    kinds = {"appeals", "special"}
                return _of_level(name, kinds)
    return None


def _of_level(state: str, kinds: "set[str]") -> _Place:
    """The courts of *state* that are of the *kinds* named.  None is sure:
    a court is a party too, "Asahi v. Superior Court of California"."""
    anywhere = _Place(states=frozenset((state,)), sure=False)
    courts = _COURTS_OF.get(state)
    if courts is None:
        return anywhere
    high = courts[0][0]
    if kinds == {"court"} or high == "ny" and "supreme" in kinds:
        # New York's Supreme Court is its trial court, but may be typed for
        # its highest.
        return anywhere
    if high == "md" and "appeals" in kinds and "special" not in kinds:
        # Its highest court was its Court of Appeals until 2022.
        return anywhere
    if "appeals" in kinds and kinds <= {"appeals", "court"}:
        described = "court of appeals"
    elif "appeals" in kinds and "div" in kinds:
        described = "appellate div"
    elif {"appeals", "term"} <= kinds:
        described = "appellate term"
    elif {"appeals", "special"} <= kinds:
        described = "special appeals"
    else:
        described = " ".join(sorted(kinds))
    court = classify_state_court(described, courts)
    return anywhere._replace(
        courts=frozenset((court,)), states=frozenset()) if court else anywhere


@functools.lru_cache(maxsize=1)
def _all_words() -> "list[tuple[str, _Place]]":
    """The words for a court or a state, whole, with what each is."""
    phrases = [*_STATES, *_SCOTUS, *(f"{n} cir" for n in _CIRCUITS)]
    return [(phrase, _place(phrase)) for phrase in phrases]


@functools.lru_cache(maxsize=512)
def _unfinished(phrase: str) -> "Optional[_Place]":
    """What *phrase* may be the beginning of — "new y", "9t" — or else a
    misspelling of, "pensylvania"."""
    begun = [place for whole, place in _all_words()
             if whole.startswith(phrase)]
    if not begun and len(phrase) >= 5:
        near = difflib.get_close_matches(
            phrase, list(_COURTS_OF), n=1, cutoff=0.8)
        begun = [_place(name) for name in near]
    if not begun:
        return None
    return _Place(frozenset().union(*(p.courts for p in begun)),
                  frozenset().union(*(p.states for p in begun)), False)


# ---------------------------------------------------------------------------
# Finding them in a query
# ---------------------------------------------------------------------------

_YEAR = r"(1[789]\d\d|20\d\d)"
_YEARS_RE = re.compile(
    rf"(?:(?P<about>circa|around|about|c\.)\s*(?P<near>{_YEAR})"
    rf"|(?P<after>since|after|post)[\s-]*(?P<low>{_YEAR})"
    rf"|(?P<before>before|until|pre)[\s-]*(?P<high>{_YEAR})"
    rf"|(?P<a>{_YEAR})\s*(?:-|–|—|to)\s*(?P<b>{_YEAR})"
    rf"|(?P<decade>{_YEAR})'?s|(?:in\s+)?(?P<year>{_YEAR}))", re.IGNORECASE)
_BEGUN_YEAR_RE = re.compile(r"(?:1[789]|20)\d?")
#: A volume and its reporter, which is a citation, and no court's name.
_VOLUME_RE = re.compile(
    rf"(?<![\w.])(?!{_YEAR}\b)\d{{1,4}}\s+(?!cir|v\b|vs\b)[A-Za-z]",
    re.IGNORECASE)
_WORD_RE = re.compile(r"[^\s,;()\[\]]+")
#: Words after which a state is a party, or part of one's name.
_NAMES_ON = VERSUS_WORDS | {"of", "re", "parte", "rel", "and", "for", "matter"}
_LONGEST = 9        # "united states court of appeals for the ninth circuit"


def _years(m: "re.Match") -> "tuple[int, int]":
    """The first and the last year that a match of _YEARS_RE means."""
    if m["about"]:
        return int(m["near"]) - 2, int(m["near"]) + 2
    if m["after"]:
        return int(m["low"]), 9998
    if m["before"]:
        return 1, int(m["high"])
    if m["a"]:
        return tuple(sorted((int(m["a"]), int(m["b"]))))
    if m["decade"]:
        first = int(m["decade"])
        return first, first + (99 if first % 100 == 0 else 9)
    return int(m["year"]), int(m["year"])


def _trimmed(text: str) -> str:
    return text.strip(" \t,;:()[]-–—")


def _is_name(text: str) -> bool:
    """Whether *text* has enough of a case's name to look for."""
    words = [w for w in fold(text).split()
             if w not in COMMON_WORDS and w not in SMALL_WORDS]
    return len("".join(words)) >= 3


class _Query:
    """A query, from the end of which its court and years are taken."""

    def __init__(self, text: str, guessing: bool = False) -> None:
        self.left = text.strip()
        self.years: "Optional[tuple[int, int]]" = None
        self.place: "Optional[_Place]" = None
        self.sure = False
        self._guessing = guessing
        # Capitals tell "CO" from "co" where not all of it is in capitals.
        self._mixed = any(c.islower() for c in text)

    def take(self) -> None:
        """Take a year and a court, in either order, from the end."""
        for take in (self._take_years, self._take_place, self._take_years):
            take()

    def _keep(self, left: str) -> bool:
        """Leave *left* as the rest, if there is a name in it still."""
        if not _is_name(left):
            return False
        self.left = _trimmed(left)
        return True

    def _take_years(self) -> None:
        if self.years is not None:
            return
        text = self.left.rstrip(" ,;)]")
        words = list(_WORD_RE.finditer(text))
        for word in words[-4:]:
            m = _YEARS_RE.fullmatch(text, word.start())
            if m and self._keep(text[:word.start()]):
                self.years = _years(m)
                return
        if self._guessing and words and _BEGUN_YEAR_RE.fullmatch(
                words[-1].group()) and self._keep(text[:words[-1].start()]):
            begun = words[-1].group()
            self.years = (int(begun.ljust(4, "0")), int(begun.ljust(4, "9")))

    def _take_place(self) -> None:
        text = self.left.rstrip(" ,;)]")
        words = list(_WORD_RE.finditer(text))
        for word in words[max(1, len(words) - _LONGEST):]:
            before, phrase = text[:word.start()], text[word.start():]
            if re.search(r"[,(\[]", phrase):
                continue        # "Commonwealth (Ky." is a party and a court
            set_off = before.rstrip()[-1:] in tuple(",;([")
            told = set_off or self.years is not None
            if (before.rstrip()[-1:] == "," and self.years is None
                    and fold(phrase) in ("in", "co")):
                continue        # "Acme, Inc.", as far as it is typed
            place = self._read(phrase, told)
            if place is None:
                continue
            last = (fold(before).split() or [""])[-1]
            if last in _NAMES_ON and not set_off:
                if fold(phrase).startswith("commonwealth "):
                    continue    # "v. Commonwealth Ky."
                return          # "v. New York", "Bank of New York"
            if self._keep(before):
                self.place, self.sure = place, place.sure or told
            return
        if self._guessing:
            self._take_unfinished(text, words)

    def _read(self, phrase: str, told: bool) -> "Optional[_Place]":
        folded = fold(phrase)
        place = _place(folded)
        if place and folded in _SLIGHT and not (
                told or self._guessing
                or self._mixed and phrase.strip(".").isupper()):
            return None
        if place and place.states and self._guessing and not told:
            # Nebraska's "ne" was no help: it begins "new york" too.
            return _unfinished(_joined(folded)) or place
        return place

    def _take_unfinished(self, text: str, words: list) -> None:
        for word in words[max(1, len(words) - 4):]:
            phrase = _joined(fold(text[word.start():]))
            place = phrase and _unfinished(phrase)
            if place and self._keep(text[:word.start()]):
                self.place = place
                return

    def take_first(self) -> None:
        """Take a court, or a year, put before the name."""
        words = list(_WORD_RE.finditer(self.left))
        for n in range(min(len(words) - 1, _LONGEST), 0, -1):
            phrase, rest = (self.left[:words[n - 1].end()],
                            self.left[words[n - 1].end():])
            if (fold(rest).split() or [""])[0] in VERSUS_WORDS:
                continue
            place = _place(fold(phrase))
            if place and self.place is None and self._keep(rest):
                self.place = place
                return
            m = _YEARS_RE.fullmatch(phrase)
            if m and self.years is None and self._keep(rest):
                self.years = _years(m)
                return

    def reading(self) -> "Optional[Reading]":
        if self.years is None and self.place is None:
            return None
        place = self.place or _Place()
        return Reading(self.left, Wanted(
            place.courts, place.states, *(self.years or (0, 9999))),
            self.sure or self.place is None)


def is_party(name: str, wanted: Wanted) -> bool:
    """Whether a state *wanted* is itself a party to the case of that *name*:
    "Marshall v. Ohio"."""
    return any(_STATES.get(fold(party)) in wanted.states
               for party in name.split(" v. "))


def read(text: str) -> "Optional[Reading]":
    """The court or the years that *text* ends with, and the name before
    them, or None where it names neither or is a citation."""
    if not text or _VOLUME_RE.search(text):
        return None
    query = _Query(text)
    query.take()
    return query.reading()


def guess(text: str) -> "Optional[Reading]":
    """The same for a *text* that is the name of no case, more freely read:
    see the module's own description."""
    if not text or _VOLUME_RE.search(text):
        return None
    query = _Query(text, guessing=True)
    query.take()
    if query.place is None:
        query.take_first()
    if query.years is None:
        query.take_first()
    reading = query.reading()
    return reading and reading._replace(sure=False)
