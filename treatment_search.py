"""The citing cases that say a case was overruled, or would not follow it:
the warnings at the head of the side panel's Citing Cases.

A much-cited case has thousands of citing cases, too many to read through, so
those that cite it are searched for a word like "overruled" beside its name —
Google Scholar's list of them (:func:`find_on_scholar`) and CourtListener's
(:func:`find`).  Both are asked first for what the courts that could overrule
it said since: its own court, those above it and the Supreme Court.

Most of what comes back is still about something else — objections are
overruled in every other opinion that cites Miranda — and
:mod:`case_treatment` reads each passage for what it says.  Scholar quotes
the passages of every case it finds, CourtListener of about half; the text of
a few of the rest is read.  :func:`together` puts what both found into one
list.

This is not a citator.  It finds what opinions say in words this program can
read; a case with no warning may still have been overruled.

Tkinter-free: the searches are made on worker threads.
"""

from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass, field, replace
from typing import Optional

import case_treatment
from case_treatment import NamedCase, Sign
from case_matching import name_tokens
from cite_forms import pick_citation
from citing_cases import clean_text, opinion_kind
from court_catalog import (
    CIRCUIT_OF_DISTRICT,
    SPECIAL_UP,
    courts_of_same_state,
    undivided_court,
)
from court_hints import scholar_source_to_court_id, scholar_source_year
from scholar_cases import normalize_scholar_cite, scholar_source_cites

SCHOLAR = "Google Scholar"
COURTLISTENER = "CourtListener"

#: How many of CourtListener's opinions are read whole, and the requests that
#: makes at the most: an account may be allowed no more than five a minute.
TEXTS = 3
MOST_REQUESTS = 2 + TEXTS
#: Enough opinions saying a case is no longer the law to look no further.
ENOUGH = 3

_GRAVE_WORDS = ("overruled", "overruling", "overrule", "abrogated",
                "abrogating", "superseded", "repudiated", "disapproved")
_HISTORY_WORDS = ("reversed", "rev'd", "vacated")
_DOUBTS = ("declined to follow {}", "decline to follow {}",
           "refused to follow {}", "disagree with {}", "criticized {}",
           "questioned {}", "doubt on {}", "{} called into question",
           "{} called into doubt")


@dataclass
class Warned:
    """A citing case that says something of the case."""

    #: What the search that found it answered for it: CourtListener's
    #: result (a dict) or Google Scholar's (google_scholar.CitingResult).
    result: object
    sign: Sign
    #: The passage: ``(words, whether they say it)``.
    passage: list
    #: "dissent" or the like, where a separate writing says it.
    writing: str = ""

    @property
    def source(self) -> str:
        return COURTLISTENER if isinstance(self.result, dict) else SCHOLAR

    @property
    def court(self) -> str:
        """The CourtListener id of its court, whichever district of it sat,
        or "" where that is not known."""
        if isinstance(self.result, dict):
            return undivided_court(str(self.result.get("court_id") or ""))
        return scholar_source_to_court_id(self.result.source or "")

    @property
    def name(self) -> str:
        if isinstance(self.result, dict):
            return clean_text(self.result.get("caseName"))
        return self.result.title

    @property
    def cites(self) -> "list[str]":
        if isinstance(self.result, dict):
            return [clean_text(c) for c in self.result.get("citation") or []]
        return scholar_source_cites(self.result.source or "")

    @property
    def year(self) -> str:
        if isinstance(self.result, dict):
            return str(self.result.get("dateFiled") or "")[:4]
        return scholar_source_year(self.result.source or "")

    @property
    def does_it(self) -> bool:
        """Whether it overrules the case itself ("we overrule X", "X is
        overruled"), rather than telling of it."""
        words = "".join(words for words, says in self.passage if says)
        return self.sign.here and not self.writing and bool(re.match(
            r"(?:overrule|abrogate|disapprove|recede)\b|"
            r".*\b(?:is|are)\s(?:\w+\s){0,2}(?:overruled|abrogated|"
            r"disapproved)$", words, re.I | re.S))


@dataclass
class Found:
    """What the citing cases say of the case."""

    cases: list = field(default_factory=list)
    #: What did it, as most of the grave ones cite it, and how many do.
    cause: str = ""
    agreeing: int = 0
    #: Why the search could not be made or finished; "" when it was.
    failed: str = ""

    @property
    def grave(self) -> "list[Warned]":
        return [case for case in self.cases if case.sign.grave]


def courts_over(court_id: str) -> "list[str]":
    """The courts that could overrule a case of *court_id*: that court (but
    not a trial court), those above it, and the Supreme Court; [] where the
    court is not known."""
    court_id = undivided_court(court_id)
    if not court_id:
        return []
    if court_id == "scotus":
        return ["scotus"]
    circuit = CIRCUIT_OF_DISTRICT.get(court_id) or SPECIAL_UP.get(court_id)
    if circuit:
        return [circuit, "scotus"]
    ids = courts_of_same_state(court_id) or [court_id]
    if court_id in ids:
        ids = ids[:ids.index(court_id) + 1]
    return ids + ["scotus"]


def courts_to_ask(court_id: str) -> "list[str]":
    """The courts most likely to say what became of a case of *court_id*:
    those that could overrule it, and all of a state's appellate courts,
    since the lower ones tell of it as often."""
    state = courts_of_same_state(court_id)
    return state + ["scotus"] if state else courts_over(court_id)


# ---------------------------------------------------------------------------
# Google Scholar
# ---------------------------------------------------------------------------

def scholar_queries(case: NamedCase) -> "tuple[str, str]":
    """The words Scholar's list of the citing cases is searched for: among
    the courts that could overrule *case*, and among all."""
    short = case.shorts[0]
    over = (f'"{short}" overruled OR overrule OR abrogated OR superseded OR '
            'disapproved OR receded OR "good law"')
    phrases = [f'"overruled {short}"', f'"overruling {short}"',
               f'"{short} was overruled"', f'"{short} has been overruled"',
               f'"abrogated {short}"']
    if case.year:
        # "… 591 F.3d 1232 (9th Cir. 2010), overruled by": Scholar passes
        # over the marks between.
        phrases = [f'"{case.year} {word}"' for word in (
            "overruled", "abrogated", "superseded")] + phrases
    return over, " OR ".join(phrases)


def find_on_scholar(fetcher, cites_id: str, case: NamedCase, *,
                    court_id: str = "", quiet: bool = True) -> Found:
    """What the cases on Scholar's list *cites_id* of those citing *case* say
    has become of it (see :func:`find`): two searches at the most.  *quiet*
    puts no CAPTCHA to the reader for them."""
    found = Found()
    if not case.shorts:
        found.failed = "The case's name is not known."
        return found
    said: dict = {}

    def search(words: str, courts, year: Optional[int]) -> None:
        page = fetcher.citing_page(cites_id, words=words, courts=courts,
                                   year_from=year, quiet=quiet)
        for result in page.results:
            text = "".join(words for words, _hit in result.passage)
            warned = _warned(result, text, case, "", excerpt=True)
            if warned is not None:
                _keep(said, warned, court_id)

    over, anywhere = scholar_queries(case)
    try:
        courts = courts_to_ask(court_id)
        if courts:
            search(over, courts, case.year or None)
        if _settled(said) < ENOUGH:
            search(anywhere, (), None)
    except Exception as exc:
        found.failed = f"Google Scholar did not answer ({exc})."
    return _sorted(found, said.values(), court_id)


# ---------------------------------------------------------------------------
# CourtListener
# ---------------------------------------------------------------------------

def grave_query(case: NamedCase, reversible: bool) -> str:
    """The words that pick out the citing cases saying that *case* is no
    longer the law.  *reversible* leaves room for its having been reversed:
    the Supreme Court's judgments are not."""
    words = _GRAVE_WORDS + (_HISTORY_WORDS if reversible else ())
    phrases = []
    first, second = case.firsts[:1], case.seconds[:1]
    # "Bowers v. Hardwick, 478 U.S. 186, 106 S. Ct. 2841, 92 L. Ed. 2d 140
    # (1986), overruled by …": some twenty words along.  (A citation inside
    # such a phrase undoes it: CourtListener reads it as a citation.)
    whole = " ".join(first + second)
    phrases += [f'"{whole} {word}"~25' for word in words]
    phrases += [f'"{short} {word}"~4' for short in first or second
                for word in _GRAVE_WORDS]
    phrases += [f'"{short} no longer good law"~5' for short in first or second]
    return " OR ".join(phrases)


def over_query(case: NamedCase) -> str:
    """The words that pick out what the courts that could overrule *case*
    say of it: overruling it at some length, or doubting it."""
    short = case.shorts[0]
    return " OR ".join(
        [f'"{short} {word}"~20' for word in ("overrule", "overruled",
                                             "overruling", "abrogated",
                                             "disapproved", "receded")]
        + [f'"{words.format(short)}"~3' for words in _DOUBTS])


def find(client, opinion_ids, case: NamedCase, *, court_id: str = ""
         ) -> Found:
    """What the cases citing *case* — the one whose opinions CourtListener
    numbers *opinion_ids*, decided by *court_id* — say has become of it, the
    gravest first."""
    found = Found()
    if not case.shorts:
        found.failed = "The case's name is not known."
        return found
    if not opinion_ids:
        found.failed = "CourtListener does not have this case."
        return found
    graph = "(" + " OR ".join(f"cites:{int(i)}" for i in opinion_ids) + ")"
    own = {int(i) for i in opinion_ids}
    over = courts_over(court_id)
    said: dict = {}
    unquoted: list = []

    def search(words: str, courts=()) -> None:
        data = client.search(f"{graph} AND ({words})", type="o",
                             court=" ".join(courts) or None,
                             highlight=True, extra={"order_by": "score desc"})
        for result in data.get("results") or []:
            if own & {op.get("id") for op in _opinions(result)}:
                continue
            warned = _quoted(result, case)
            if warned is not None:
                _keep(said, warned, court_id)
            else:
                unquoted.append(result)

    def read_whole(results: list) -> None:
        for result in results:
            warned = _read_whole(client, result, case, own)
            if warned is not None:
                # In place of what was quoted, which may break off before
                # "in part" or "on other grounds".
                said[_same(said, warned)] = warned

    try:
        search(grave_query(case, court_id != "scotus"))
        if _settled(said) < ENOUGH or not cause_is_cited(
                cause(said.values(), court_id)[0]):
            search(over_query(case), courts_to_ask(court_id))
        unread = []
        if not cause_is_cited(cause(said.values(), court_id)[0]):
            # They say that it was done and not, in so few words, by what:
            # it may be by one of those found, of a court that can.
            grave = [w.result for w in _in_order(said.values(), court_id)
                     if w.sign.grave]
            unread = [result for result in unquoted if grave
                      and undivided_court(result.get("court_id"))
                      in over][:2] + grave[:1]
        if _settled(said) < ENOUGH:
            quoted = {id(w.result) for w in said.values()}
            unread += [result for result in _worth_reading(unquoted, over)
                       if result not in unread and id(result) not in quoted]
        read_whole(unread[:TEXTS])
    except Exception as exc:
        found.failed = f"CourtListener did not answer ({exc})."
    return _sorted(found, said.values(), court_id)


# ---------------------------------------------------------------------------
# What they come to
# ---------------------------------------------------------------------------

def together(founds, court_id: str = "") -> Found:
    """What several searches found, as one: each case once.  What kept one of
    them from being made matters only where none was."""
    founds = list(founds)
    said: dict = {}
    for found in founds:
        for warned in found.cases:
            _keep(said, warned, court_id)
    failed = [found.failed for found in founds if found.failed]
    return _sorted(Found(failed=" ".join(failed)), said.values(), court_id)


def _sorted(found: Found, cases, court_id: str) -> Found:
    found.cases = _in_order(cases, court_id)
    found.cause, found.agreeing = cause(found.cases, court_id)
    return found


def cause(cases, court_id: str) -> "tuple[str, int]":
    """What overruled the case, and how many of *cases* say so: an opinion
    among them that does it itself, of a court that could, or the one most of
    them name.  What those that say it of the whole case name comes before
    what did it in part."""
    over = courts_over(court_id)
    grave = [case for case in cases if case.sign.grave]
    votes: Counter = Counter()
    named: Counter = Counter()
    forms: dict = {}

    captions: set = set()

    def vote(by: str, weight: int, caption: bool = False) -> None:
        by = _bluebook(by)
        key = case_treatment.cause_key(by) or by
        votes[key] += weight
        named[key] += 1
        # As opinions cite it, before "Jonathon Castro v. County of …".
        if key not in forms or by.endswith(")") and not caption and (
                key in captions or not forms[key].endswith(")")):
            forms[key] = by
            (captions.add if caption else captions.discard)(key)

    for case in grave:
        if case.does_it and case.court in over:
            cite = pick_citation(case.cites)
            if cite:
                vote(f"{case.name}, {cite} ({case.year})", 6, True)
        elif case.sign.by and case.sign.by != "statute":
            cited = cause_is_cited(case.sign.by)
            vote(case.sign.by, (3 if not case.sign.scope else 2)
                 if cited else 0)
    # "Ring" is Ring v. Arizona, 536 U.S. 584, where another cites it so.
    for short in [key for key in named if not cause_is_cited(forms[key])]:
        whole = [key for key in named if cause_is_cited(forms[key])
                 and re.search(rf"\b{re.escape(forms[short])}\b", forms[key])]
        if whole:
            key = max(whole, key=votes.__getitem__)
            votes[key] += 2 * named[short]
            named[key] += named.pop(short)
    if not named:
        return "", 0
    key = max(named, key=lambda key: (cause_is_cited(forms[key]), votes[key],
                                      named[key]))
    return forms[key], named[key]


def _bluebook(cited: str) -> str:
    """*cited* with the periods Google Scholar leaves out of a reporter."""
    m = re.fullmatch(r"(.*?,?\s)(\d+ [A-Z][\w.'’ ]*? \d+)((?: \(\d{4}\))?)",
                     cited)
    return m[1] + normalize_scholar_cite(m[2]) + m[3] if m else cited


def cause_is_cited(cause: str) -> bool:
    """Whether *cause* is given with a citation it can be opened by."""
    return bool(case_treatment.cause_key(cause))


def _settled(said: dict) -> int:
    """How many say that the whole case is no longer the law."""
    return sum(w.sign.grave and not w.sign.scope for w in said.values())


def _same(said: dict, warned: Warned):
    """The key in *said* of the case *warned* is, whichever source has it:
    by its citations, or else by its name and year."""
    keys = {key for key in map(case_treatment.cause_key, warned.cites) if key}
    words = name_tokens(warned.name)
    for key, other in said.items():
        theirs = {k for k in map(case_treatment.cause_key, other.cites) if k}
        if keys & theirs:
            return key
        # Two printings of one reporter are two cases; a slip opinion and
        # its printed self are not.
        if not (keys and theirs) and words and warned.year == other.year and (
                words == name_tokens(other.name)
                or warned.court == other.court
                and _words_that_say(warned) == _words_that_say(other)
                and (set(words) <= set(name_tokens(other.name))
                     or set(name_tokens(other.name)) <= set(words))):
            return key
    return len(said)


def _keep(said: dict, warned: Warned, court_id: str) -> None:
    key = _same(said, warned)
    other = said.get(key)
    if other is None:
        said[key] = warned
        return
    more, less = ((warned, other)
                  if _tells_more(warned) > _tells_more(other)
                  else (other, warned))
    if less.writing and not more.writing and (
            _words_that_say(more) == _words_that_say(less)):
        # The same words: Scholar does not tell whose they are.
        more = replace(more, writing=less.writing)
    said[key] = more


def _words_that_say(warned: Warned) -> str:
    """The words that say it, alike in "478 US 186" and "478 U.S. 186"."""
    return re.sub(r"\W+", "", "".join(
        words for words, says in warned.passage if says).lower())


def _tells_more(warned: Warned) -> tuple:
    """Sorts what two sources quote of one case: that it was overruled before
    that it was questioned; then the one that does it, that says how far, and
    by what; else Scholar's, whose passages are the fuller."""
    return (-case_treatment.KINDS.index(warned.sign.kind), warned.does_it,
            bool(warned.sign.scope), bool(warned.sign.by),
            warned.source == SCHOLAR)


def _in_order(cases, court_id: str) -> "list[Warned]":
    """The gravest first; of those that say the same, a court's opinion
    before a dissent, the one that does it before those that tell of it, and
    those of the courts that could."""
    over = courts_over(court_id)
    return sorted(cases, key=lambda warned: (
        *warned.sign.rank[:2], bool(warned.writing),
        not (warned.does_it and warned.court in over),
        _court_rank(warned.court, over), warned.sign.rank[2]))


def _court_rank(court_id: str, over=()) -> int:
    if court_id in over or court_id == "scotus":
        return 0
    return 1 if re.fullmatch(r"ca(?:\d+|dc|fc)", court_id) else 2


def _opinions(result: dict) -> list:
    opinions = result.get("opinions") or []
    if isinstance(opinions, dict):
        opinions = [opinions]
    return [op for op in opinions if isinstance(op, dict)]


def _quoted(result: dict, case: NamedCase) -> Optional[Warned]:
    """What the passages CourtListener quotes from *result* say."""
    best = None
    for opinion in _opinions(result):
        snippet = str(opinion.get("snippet") or "")
        if "<mark>" not in snippet:
            continue
        warned = _warned(result, clean_text(snippet), case,
                         opinion.get("type"), excerpt=True)
        if warned and (best is None
                       or _tells_more(warned) > _tells_more(best)):
            best = warned
    return best


def _worth_reading(results: list, over) -> list:
    """*results* that quoted no passage, first those of the courts that could
    overrule the case."""
    return sorted(results, key=lambda r: _court_rank(
        undivided_court(str(r.get("court_id") or "")), over))


def _read_whole(client, result: dict, case: NamedCase, own: set
                ) -> Optional[Warned]:
    """What the text of the opinion of *result* that cites the case says."""
    citing = [op for op in _opinions(result) if op.get("id")
              and own & {c for c in op.get("cites") or []}]
    if not citing:
        return None
    opinion = citing[0]
    text = client.get_opinion_text(int(opinion["id"]))
    return _warned(result, clean_text(text), case, opinion.get("type"))


#: How much of an opinion is shown around the words that say it.
_AROUND = 130


def _warned(result, text: str, case: NamedCase, kind,
            excerpt: bool = False) -> Optional[Warned]:
    text = case_treatment.tidy(text)
    sign = case_treatment.read(text, case, tidied=True)
    if sign is None:
        return None
    start, end = sign.start, sign.end
    low, high = 0, len(text)
    if not excerpt:
        low = max(0, start - _AROUND)
        high = min(len(text), end + _AROUND)
        low = low and text.find(" ", low, start) + 1 or low
        high = text.rfind(" ", end, high) if high < len(text) else high
        high = high if high > end else end
    before = text[low:start].lstrip("… ")
    passage = [("… " + before if start else "", False),
               (text[start:end], True),
               (text[end:high].rstrip("… ") + " …", False)]
    return Warned(result, sign, passage, opinion_kind(kind))
