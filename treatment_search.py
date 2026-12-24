"""The citing cases that say a case was overruled, or would not follow it:
the warnings at the head of the side panel's Citing Cases.

A much-cited case has thousands of citing cases, too many to read through, so
CourtListener is asked for those that cite it (its citation graph, as for the
list itself) and have a word like "overruled" within a few words of its name.
Most of what comes back is still about something else — objections are
overruled in every other opinion that cites Miranda — and
:mod:`case_treatment` reads each passage for what it says.

CourtListener quotes the passage for about half of what it finds.  Where too
few of those quoted say anything, the text of a few of the rest is read for
it.  A case with a clear answer costs one request and any case at most
:data:`MOST_REQUESTS`: an account may be allowed no more than five a minute.

This is not a citator.  It finds what CourtListener's opinions say in words
this program can read; a case with no warning may still have been overruled.

Tkinter-free: :func:`find` is called on a worker thread.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Optional

import case_treatment
from case_treatment import NamedCase, Sign
from cite_forms import pick_citation
from citing_cases import clean_text, opinion_kind

#: How many opinions are read whole, and the requests that makes at the most.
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

    #: CourtListener's search result for it.
    result: dict
    sign: Sign
    #: The passage: ``(words, whether they say it)``.
    passage: list
    #: "dissent" or the like, where a separate writing says it.
    writing: str = ""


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


def doubting_query(case: NamedCase) -> str:
    """The words that pick out those that would not follow it."""
    short = (case.firsts or case.seconds)[0]
    return " OR ".join(f'"{words.format(short)}"~3' for words in _DOUBTS)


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
    said: dict = {}         # by cluster, so that a case is listed once
    unquoted: list = []

    def search(words: str) -> None:
        data = client.search(f"{graph} AND ({words})", type="o",
                             highlight=True, extra={"order_by": "score desc"})
        for result in data.get("results") or []:
            if own & {op.get("id") for op in _opinions(result)}:
                continue
            warned = _quoted(result, case)
            if warned is not None:
                _keep(said, warned)
            elif result.get("cluster_id") not in said:
                unquoted.append(result)

    def read_whole(results: list) -> None:
        for result in results:
            warned = _read_whole(client, result, case, own)
            if warned is not None:
                # In place of what was quoted, which may break off before
                # "in part" or "on other grounds".
                said[_key(result)] = warned

    try:
        search(grave_query(case, court_id != "scotus"))
        unread = []
        if not cause(said.values(), court_id)[0]:
            # They say that it was done and not, in so few words, by what:
            # it may be by one of those found, of a court that can.
            grave = [w.result for w in sorted(said.values(), key=_order)
                     if w.sign.grave]
            unread = [result for result in unquoted if grave
                      and result.get("court_id") in ("scotus", court_id)
                      ][:2] + grave[:1]
        if _settled(said) < ENOUGH:
            unread += [result for result in _worth_reading(unquoted)
                       if result not in unread]
        read_whole(unread[:TEXTS])
        if not _settled(said):
            search(doubting_query(case))
    except Exception as exc:
        found.failed = f"CourtListener did not answer ({exc})."
    found.cases = sorted(said.values(), key=_order)
    found.cause, found.agreeing = cause(found.cases, court_id)
    return found


def cause(cases, court_id: str) -> "tuple[str, int]":
    """What overruled the case, and how many of *cases* say so: the one most
    of them name, or an opinion among them that does it itself, of a court
    that can — the Supreme Court, or the case's own.  What those that say it
    of the whole case name comes before what did it in part."""
    grave = [case for case in cases if case.sign.grave]
    named = (case_treatment.commonest_cause(
                 case.sign for case in grave if not case.sign.scope)
             if any(not case.sign.scope for case in grave) else ("", 0))
    if not cause_is_cited(named[0]):
        named = max(named, case_treatment.commonest_cause(
            case.sign for case in grave),
            key=lambda each: (cause_is_cited(each[0]), bool(each[0])))
    if named[0]:
        return named
    for case in grave:
        court = str(case.result.get("court_id") or "")
        if case.sign.here and not case.writing and court in (
                "scotus", court_id):
            cites = [clean_text(c) for c in case.result.get("citation") or []]
            year = str(case.result.get("dateFiled") or "")[:4]
            name = clean_text(case.result.get("caseName"))
            cite = pick_citation(cites)
            if cite:
                return f"{name}, {cite} ({year})", 1
    return "", 0


def cause_is_cited(cause: str) -> bool:
    """Whether *cause* is given with a citation it can be opened by."""
    return bool(case_treatment.cause_key(cause))


def _settled(said: dict) -> int:
    """How many say that the whole case is no longer the law."""
    return sum(w.sign.grave and not w.sign.scope for w in said.values())


def _key(result: dict):
    return result.get("cluster_id") or id(result)


def _keep(said: dict, warned: Warned) -> None:
    key = _key(warned.result)
    if key not in said or _order(warned) < _order(said[key]):
        said[key] = warned


def _order(warned: Warned) -> tuple:
    """The gravest first; of those that say the same, a court's opinion
    before a dissent, and the highest court's first."""
    court = str(warned.result.get("court_id") or "")
    return (*warned.sign.rank[:2], bool(warned.writing),
            _court_rank(court), warned.sign.rank[2])


def _court_rank(court_id: str) -> int:
    if court_id == "scotus":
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
        if warned and (best is None or _order(warned) < _order(best)):
            best = warned
    return best


def _worth_reading(results: list) -> list:
    """*results* that quoted no passage, the highest courts' first."""
    return sorted(results, key=lambda r: _court_rank(
        str(r.get("court_id") or "")))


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


def _warned(result: dict, text: str, case: NamedCase, kind,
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
    passage = [("… " + text[low:start].lstrip(), False),
               (text[start:end], True),
               (text[end:high].rstrip() + " …", False)]
    return Warned(result, sign, passage, opinion_kind(kind))
