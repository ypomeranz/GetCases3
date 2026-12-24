"""Whether the cases a brief cites were overruled, by what later opinions say
of them (treatment_search), read from CourtListener.

Each case takes several requests of the few that an account may make, so this
is done only when the reader asks, after being told how long it may take
(:func:`estimate`).  The requests are spaced out, leaving some of the
allowance for the rest of the app; a limit that is used up for longer than a
minute or so ends the search, and what was found is kept, to go on from
later."""

from __future__ import annotations

import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from typing import Callable, Optional

import case_treatment
import citing_warnings
import treatment_search
from brief_check import Report, may_be_named
from brief_quotes import Cited
from case_matching import is_the_named_case, name_tokens
from case_search import item_from_cluster
from cite_forms import SCOTUS_REPORTERS
from citations import reporter_key
from court_catalog import COURT_BLUEBOOK, court_id_named
from courtlistener import RateLimitedError
from opinion_location import parse_reporter_cite
from us_reports_cites import opinion_api_id

#: The most requests to make a minute, and of what the account may make then.
MOST_A_MINUTE = 45
_SHARE = 0.75
#: What a case takes, on the average, and how long one of _AT_ONCE requests
#: made side by side does.
_REQUESTS = 3.6
_SECONDS = 2.5
_AT_ONCE = 3
#: The longest wait for the allowance that is waited out.
_LONGEST_WAIT_S = 90
#: How many citations are looked up in a request.
_LOOKED_UP = 50


#: Why a case could not be asked about; and that of one cited by two reports.
NOT_THERE = "Not on CourtListener by this citation"
TOO_COMMON = "Too common a name to look for"
_SAME = "Asked about by its other citation"


@dataclass
class Later:
    """A case the brief cites, and what became of it."""

    cited: Cited                    # where it is cited in full, or first
    names: list
    cites: list
    year: str = ""
    court: str = ""
    times: int = 1                  # how often it is cited
    opinions: list = field(default_factory=list)
    found: Optional[treatment_search.Found] = None
    #: Why it could not be asked about.
    missing: str = ""

    @property
    def name(self) -> str:
        return self.names[0] if self.names else ""

    @property
    def answered(self) -> bool:
        return bool(self.missing) or (
            self.found is not None and not self.found.failed)

    @property
    def warned(self) -> bool:
        return self.found is not None and bool(self.found.cases)

    @property
    def grave(self) -> bool:
        """Whether the whole of it is said not to be the law any more."""
        return self.found is not None and any(
            not case.sign.scope for case in self.found.grave)

    @property
    def named(self) -> case_treatment.NamedCase:
        return case_treatment.NamedCase(self.names, self.cites, self.year)

    def said_in(self, brief: str) -> bool:
        """Whether the *brief* itself says that it was overruled or the
        like."""
        sign = case_treatment.read(brief, self.named)
        return sign is not None and sign.grave


def cases_of(report: Report) -> "list[Later]":
    """The cases *report*'s brief cites by a volume and page, in the order
    they are first cited."""
    out: dict = {}
    for cited in sorted(report.brief.cites, key=lambda c: (c.listed, c.start)):
        if cited.kind != "cite":
            continue
        case = out.get(cited.value)
        if case is not None:
            case.times += 1
            if cited.full and not case.cited.full and not cited.listed:
                case.cited = cited
            continue
        source = report.cases_cited.get(cited.key)
        record = source.record if source is not None else None
        if record is not None and record.state in ("absent", "other"):
            continue                # no such case, as the check has said
        names = list(record.names) if record is not None else []
        if cited.name and (not names or may_be_named(cited.name, names)):
            names.append(cited.name)
        court = next(iter(record.courts), "") if record is not None else ""
        if not court:
            parsed = parse_reporter_cite(cited.value)
            court = "scotus" if parsed and parsed.reporter_key in _SCOTUS \
                else court_id_named(cited.court)
            court = court if court in COURT_BLUEBOOK or court == "scotus" \
                else ""
        out[cited.value] = Later(
            cited, names,
            [cited.value, *(c.value for c in cited.parallels)],
            next((y for y in (record.years if record else []) if y),
                 cited.year), court)
    return sorted(out.values(), key=lambda case: (
        case.cited.listed, case.cited.start))


_SCOTUS = {reporter_key(name) for name in SCOTUS_REPORTERS}


# ---------------------------------------------------------------------------
# How long it will take
# ---------------------------------------------------------------------------

@dataclass
class Estimate:
    cases: int
    requests: int
    minutes: int
    #: How many requests a minute to make.
    a_minute: float = MOST_A_MINUTE
    #: How many of the cases the account's allowance is enough for now, and
    #: what limits it ("an hour"), where that is not all of them.
    enough_for: Optional[int] = None
    limit: str = ""

    @property
    def warning(self) -> str:
        """What to tell the reader before it begins."""
        many = self.cases != 1
        about = ("about a minute" if self.minutes <= 1
                 else f"about {self.minutes} minutes" if self.minutes < 90
                 else f"about {round(self.minutes / 60)} hours")
        text = (f"This can take a long time: {about} for the {self.cases} "
                f"case{'s' if many else ''} here. It reads what later "
                f"opinions on CourtListener say of "
                f"{'each one' if many else 'it'}, and makes about "
                f"{self.requests:,} of the requests your account is allowed. "
                "You can keep working meanwhile, and stop it at any time.")
        if self.enough_for is not None:
            text += (
                "\n\nYour account has reached its limit of requests for now, "
                f"which starts over within {self.limit}."
                if not self.enough_for else
                f"\n\nYour account can make enough requests {self.limit} for "
                f"only about {self.enough_for} of them. The rest can be "
                "looked for later.")
        return text + (
            "\n\nIt does not find everything. A case with no warning may "
            "still have been overruled.")


_WINDOWS = {3600: "an hour", 86400: "a day"}


def estimate(cases: int, usage: Optional[dict] = None) -> Estimate:
    """How long asking about *cases* cases may take, given the account's
    *usage* (the client's ``api_usage``) if it is known."""
    requests = max(1, round(cases * _REQUESTS))
    a_minute, room = float(MOST_A_MINUTE), []
    for row in (usage or {}).get("current_usage") or []:
        if row.get("scope") != "user" or not row.get("limit"):
            continue
        limit, window = int(row["limit"]), row.get("window_seconds")
        if window == 60:
            a_minute = max(1.0, min(a_minute, limit * _SHARE))
        elif window in _WINDOWS:
            room.append((max(0, limit - int(row.get("used") or 0)),
                         _WINDOWS[window]))
    out = Estimate(cases, requests, 0, a_minute)
    left, window = min(room, default=(requests, ""))
    if left < requests:
        out.enough_for, out.limit = int(left / _REQUESTS), window
        requests = left
    out.minutes = round(max(requests / a_minute,
                            requests * _SECONDS / _AT_ONCE / 60))
    return out


# ---------------------------------------------------------------------------
# Asking
# ---------------------------------------------------------------------------

class _Ended(Exception):
    """It was stopped, or there is nothing left of the allowance."""


class _Paced:
    """CourtListener's client, its requests spaced out and a short limit
    waited out."""

    def __init__(self, client, a_minute: float, stopped: Callable[[], bool],
                 say: Callable[[str], None]) -> None:
        self._client = client
        self._apart = 60 / a_minute
        self._stopped, self._say = stopped, say
        self._lock = threading.Lock()
        self._next = 0.0
        #: Why it ended early, where the reader did not end it.
        self.ended = ""

    def search(self, *args, **kwargs):
        return self._ask(self._client.search, *args, **kwargs)

    def get_opinion_text(self, *args, **kwargs):
        return self._ask(self._client.get_opinion_text, *args, **kwargs)

    def lookup_citation(self, *args, **kwargs):
        return self._ask(self._client.lookup_citation, *args, **kwargs)

    def _ask(self, ask: Callable, *args, **kwargs):
        for _again in range(4):
            with self._lock:
                turn = max(self._next, time.monotonic())
                self._next = turn + self._apart
            self._wait(turn)
            try:
                return ask(*args, **kwargs)
            except RateLimitedError as exc:
                if exc.wait_s > _LONGEST_WAIT_S:
                    self.ended = exc.notice
                    raise _Ended(exc.notice) from exc
                self._say("CourtListener limits how often an account may "
                          f"ask; waiting {exc.wait_s} seconds…")
                with self._lock:
                    self._next = max(self._next,
                                     time.monotonic() + exc.wait_s + 0.5)
        self.ended = "CourtListener limit reached"
        raise _Ended(self.ended)

    def _wait(self, until: float) -> None:
        while True:
            if self.over:
                raise _Ended()
            left = until - time.monotonic()
            if left <= 0:
                return
            time.sleep(min(left, 0.25))

    @property
    def over(self) -> bool:
        return bool(self.ended) or self._stopped()


def look(client, cases: "list[Later]", *, a_minute: float = MOST_A_MINUTE,
         stopped: Callable[[], bool] = lambda: False,
         say: Callable[[str], None] = lambda _said: None,
         progress: Callable = lambda *_a: None) -> str:
    """Ask what became of those of *cases* that are not answered, the ones
    cited most first, telling ``progress(done, total, case)`` of each as it
    is.  Answers why it ended early, "" if it did not or was stopped."""
    paced = _Paced(client, a_minute, stopped, say)
    asked = [case for case in cases if not case.answered]
    asked.sort(key=lambda case: -case.times)
    try:
        for i in range(0, len(asked), _LOOKED_UP):
            _look_up(paced, asked[i:i + _LOOKED_UP])
    except _Ended:
        return paced.ended
    except Exception as exc:
        print(f"[brief-treatment] the cases' records: {exc}")
        return "CourtListener did not answer"
    done = 0
    lock = threading.Lock()
    seen: dict = {}

    def one(case: Later) -> None:
        nonlocal done
        if paced.over:
            return
        # Cited by two reports, it is one case.
        with lock:
            twin = seen.setdefault(tuple(case.opinions), case) \
                if case.opinions else case
        if twin is case and not case.missing:
            found = treatment_search.find(paced, case.opinions, case.named,
                                          court_id=case.court)
            if found.failed and paced.over:
                return
            case.found = found
        with lock:
            done += 1
            progress(done, len(asked), case)

    with ThreadPoolExecutor(_AT_ONCE,
                            thread_name_prefix="brief-treatment") as pool:
        list(pool.map(one, asked))
    for case in asked:
        twin = seen.get(tuple(case.opinions), case)
        if twin is not case:
            case.missing = _SAME if twin.answered else ""
    return paced.ended


def _look_up(client, cases: "list[Later]") -> None:
    """Find each case's record on CourtListener, by its citation."""
    wanted = [case for case in cases if not case.opinions]
    if not wanted:
        return
    answers = client.lookup_citation(
        "; ".join(case.cited.value for case in wanted) + ".")
    for case in wanted:
        clusters = next((
            entry.get("clusters") or [] for entry in answers
            if _is_of(entry, case.cited.value)
            and entry.get("status") in (200, 300)), [])
        if len(clusters) > 1 and case.names:
            clusters = [c for c in clusters if may_be_named(
                case.name, [str(c.get(key) or "") for key in (
                    "case_name", "case_name_full") if c.get(key)])]
        for cluster in clusters:
            item = item_from_cluster(cluster)
            case.names += [n for n in (item["case_name"],
                                       item["case_name_full"])
                           if n and n not in case.names]
            case.cites += [c for c in item["citation"]
                           if c not in case.cites]
            case.year = case.year or item["dateFiled"][:4]
            case.opinions += [i for i in map(
                opinion_api_id, cluster.get("sub_opinions") or [])
                if i is not None and i not in case.opinions]
        if not case.opinions:
            _find_by_name(client, case)
        if not case.opinions:
            case.missing = NOT_THERE
        elif not case.named.shorts:
            case.missing = TOO_COMMON


def _find_by_name(client, case: Later) -> None:
    """Find *case* by its name and year: CourtListener has some without the
    citation ("573 U.S. 464")."""
    sides = [[w for w in name_tokens(side) if len(w) > 2]
             for side in re.split(r"\s+vs?\.?\s+", case.name)]
    if not case.year or len(sides) < 2 or not all(sides):
        return
    words = " ".join(side[0] for side in sides)
    answer = client.search(
        f"caseName:({words})", type="o", court=case.court or None,
        date_filed_min=f"{case.year}-01-01",
        date_filed_max=f"{case.year}-12-31")
    found = [result for result in answer.get("results") or []
             if is_the_named_case(case.name,
                                  str(result.get("caseName") or ""))]
    # Orders in the case are listed as it is, and hardly cited.
    best = max(found, key=lambda r: r.get("citeCount") or 0, default=None)
    if best is not None and best.get("citeCount"):
        case.opinions = [i for i in map(
            opinion_api_id, best.get("opinions") or []) if i is not None]


def _is_of(entry: dict, cite: str) -> bool:
    wanted = parse_reporter_cite(cite)
    for each in (entry.get("citation"),
                 *(entry.get("normalized_citations") or [])):
        each = str(each or "")
        if re.sub(r"[\s.]", "", each) == re.sub(r"[\s.]", "", cite):
            return True
        got = parse_reporter_cite(each)
        if got and wanted and (got.volume, got.reporter_key, got.page) == (
                wanted.volume, wanted.reporter_key, wanted.page):
            return True
    return False


# ---------------------------------------------------------------------------
# In words
# ---------------------------------------------------------------------------

CAUTION = ("Read from what opinions on CourtListener say; this is not a "
           "citator. A case with no warning may still have been overruled, "
           "and a warning may be about a point the brief does not cite it "
           "for. Read the later opinion before you rely on this.")


def said(case: Later, brief: str) -> "list[str]":
    """What was found of *case*, in sentences."""
    line = citing_warnings.summary(case.found)
    cause = case.found.cause
    if cause and case.found.agreeing >= len(case.found.grave):
        line += f" by {cause}"
    elif cause:
        by = ("one of them" if case.found.agreeing == 1
              else f"{case.found.agreeing} of them")
        line += f" (by {cause}, according to {by})"
    out = [line.rstrip(".") + "."]
    out += filter(None, [citing_warnings.exceptions(case.found)])
    if case.found.grave and case.said_in(brief):
        out.append("The brief says so itself.")
    return out


def summary(cases: "list[Later]") -> str:
    """"2 of 38 cases may have been overruled …"."""
    warned = [case for case in cases if case.warned]
    grave = sum(bool(case.found.grave) for case in warned)
    asked = sum(case.answered and not case.missing for case in cases)
    if not asked:
        return "No case has been asked about yet."
    text = f"{grave or 'None'} of {asked} case{'' if asked == 1 else 's'} " \
        f"asked about {'is' if grave < 2 else 'are'} said to have been " \
        "overruled, reversed or the like"
    if len(warned) > grave:
        text += f"; {len(warned) - grave} questioned"
    return text + "."


def listed(cases: "list[Later]") -> "list[tuple[str, list[str]]]":
    """The cases there is no warning of, under what is to be said of them."""
    out = []
    for heading in _HEADINGS:
        names = [_label(case) for case in cases if not case.warned
                 and _heading(case) == heading]
        if names:
            out.append((f"{heading} ({len(names)})", names))
    return out


_NOTHING = "Nothing found, which does not show that they are still good law"
_NOT_YET = "Not asked about yet"
_HEADINGS = (_NOT_YET, NOT_THERE, TOO_COMMON, _NOTHING)


def _heading(case: Later) -> str:
    return case.missing or (_NOTHING if case.answered else _NOT_YET)


def _label(case: Later) -> str:
    return f"{case.name}, {case.cited.value}".lstrip(", ")


__all__ = ["CAUTION", "Estimate", "Later", "cases_of", "estimate", "listed",
           "look", "said", "summary"]
