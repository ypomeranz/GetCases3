"""The cases citing a case, and what they say became of it: the desktop's
Citing Cases panel (citing_view.py) as the phone apps list it.

The list is Google Scholar's or, where that has none, CourtListener's.  The
warnings over it are those of the citing cases that say the case was
overruled, or would not follow it (treatment_search).

What the two sites answer is kept for a week, for the case opened again; the
list says what day it is of, and can be asked for anew."""

from __future__ import annotations

import json
import threading
import time
from dataclasses import asdict
from typing import Callable, Optional

import citing_cases
import google_scholar
import kept_files
import treatment_search
import us_reports_cites
from case_treatment import NamedCase
from citing_cases import CitingLookup, Filters
from citing_rows import (
    Row,
    cause_cite,
    cl_row,
    counted,
    none_found,
    scholar_ids,
    scholar_row,
)
from citing_warnings import SHOWN, Warnings, grave, says
from court_catalog import (
    CIRCUIT_COURTS,
    COURT_BLUEBOOK,
    court_id_named,
    courts_of_same_state,
    state_of_court,
)
from court_hints import (
    SCOTUS_COURT_ID,
    scholar_source_to_court_id,
    scholar_source_year,
)
from scholar_cases import scholar_source_cite

#: What the reader is told to do on the desktop, and here.
_TOKEN = (" (Settings ▸ API Token…)", " (Settings)")
#: Asks for everything anew: one of a page's ``actions``.
LOOK_AGAIN = "again"

_DAY_S = 86400.0
#: How long an answer is kept, and that there is nothing: there may be
#: tomorrow.
_KEPT_S, _NONE_KEPT_S = 7 * _DAY_S, _DAY_S


def _here(text: str) -> str:
    return text.replace(*_TOKEN)


class _Kept:
    """The sites' answers about one case's citing cases, from this phone where
    it has them.  *anew* takes none from before now."""

    def __init__(self, anew: bool) -> None:
        self._from = time.time() if anew else 0.0
        #: When the oldest of what has been answered was asked.
        self.since = time.time()

    def answer(self, asked: list, ask: Callable, some: Callable):
        """What ``ask()`` says to *asked*, as JSON has it; ``some(answer)`` is
        whether there is anything in it.  What it raises is not kept."""
        key = json.dumps(asked, sort_keys=True)
        kept = kept_files.kept("citing", key)
        if kept is not None:
            at, said = kept["kept_at"], kept["said"]
            if (at >= self._from and time.time() - at
                    < (_KEPT_S if some(said) else _NONE_KEPT_S)):
                self.since = min(self.since, at)
                return said
        said = ask()
        kept_files.keep("citing", key, {"said": said})
        return said

    @property
    def old(self) -> bool:
        return time.time() - self.since > _KEPT_S

    def day(self) -> str:
        """The day it is all as of, "December 23"; "" for today."""
        then, now = time.localtime(self.since), time.localtime()
        return ("" if then[:3] == now[:3]
                else f"{time.strftime('%B', then)} {then.tm_mday}")


class _Scholar:
    """The Google Scholar fetcher, as CitingLookup and treatment_search ask
    it, answering from *kept* where that can."""

    def __init__(self, fetcher, kept: _Kept) -> None:
        self._fetcher, self._kept = fetcher, kept

    def citing_page(self, cites_id: str, *, quiet: bool = False,
                    **options) -> google_scholar.CitingPage:
        url = google_scholar.citing_url(cites_id, **options)

        def ask() -> dict:
            # Its own copy, held as long as the app is open, may be older.
            self._fetcher._citing_cache.pop(url, None)
            page = self._fetcher.citing_page(cites_id, quiet=quiet, **options)
            if self._fetcher.numbers is not None:
                self._fetcher.numbers.learn(page.results)
            return asdict(page)

        if url is None:                 # no court it was asked for is there
            return self._fetcher.citing_page(cites_id, quiet=quiet, **options)
        said = self._kept.answer(["scholar", url], ask,
                                 lambda page: page["results"])
        return google_scholar.CitingPage(**{**said, "results": [
            google_scholar.CitingResult(**case) for case in said["results"]]})

    def find_citing_id(self, *of) -> str:
        return self._kept.answer(
            ["scholar id", *of], lambda: self._fetcher.find_citing_id(*of),
            bool)


class _CourtListener:
    """CourtListener's client, its searches answered from *kept* where that
    can (the rest it keeps itself: see kept_answers)."""

    def __init__(self, client, kept: _Kept) -> None:
        self._client, self._kept = client, kept

    def __getattr__(self, name: str):
        return getattr(self._client, name)

    def search(self, query: str, **options) -> dict:
        return self._kept.answer(
            ["courtlistener", query, options],
            lambda: self._client.search(query, **options),
            lambda said: said.get("results"))


class Citing:
    """The cases citing the case *ref* names, whose record is *item*.  *app*
    has the sources to ask; ``cl_ref(result)`` answers the ref of one of
    CourtListener's results, ``cited(cite, words)`` what opening a citation
    shows.  *anew* asks the sites whatever is kept."""

    def __init__(self, ref: dict, item: dict, app,
                 cl_ref: Callable, cited: Callable,
                 anew: bool = False) -> None:
        self._cl_ref, self._cited = cl_ref, cited
        cites = list(item.get("citation") or [])
        cite = cites[0] if cites else ""
        name = item.get("caseName") or ""
        year = str(ref.get("year") or item.get("dateFiled") or "")[:4]
        self._kept = _Kept(anew)
        client = app.client()
        if client is not None:
            client = _CourtListener(client, self._kept)
        self._court = str(ref.get("court") or "")

        def target() -> Optional[citing_cases.CourtListenerTarget]:
            ids = us_reports_cites.cited_opinion_ids(
                client, dict(item), name, cite)
            return citing_cases.CourtListenerTarget(
                client, ids, [*cites, name] if name else cites) if ids else None

        numbers = (scholar_ids(ref.get("scholar") or "", app.get(), name,
                               cites) or app.numbers.ids(name, cites))
        self.lookup = CitingLookup(
            scholar=_Scholar(app.fetcher(), self._kept), scholar_ids=numbers,
            citation=cite, name=name, year=year,
            courtlistener=target if client is not None else None)
        self._warnings = self._new_warnings(
            NamedCase([name], cites, year), client is not None)

    @property
    def old(self) -> bool:
        """Whether it has been held longer than answers are kept."""
        return self._kept.old

    # -- the list -------------------------------------------------------------

    def courts(self) -> list:
        """The courts the list can be narrowed to, as ``(id, name)``: every
        one, the Supreme Court, and those the case itself is of."""
        out = [("", "Every court"), (SCOTUS_COURT_ID, "Supreme Court"),
               ("circuits", "Federal courts of appeals")]
        state = state_of_court(self._court) if self._court else ""
        if state:
            out.append((self._court, f"{state.title().replace(' Of ', ' of ')} courts"))
        elif self._court != SCOTUS_COURT_ID and self._court in COURT_BLUEBOOK:
            out.append((self._court, COURT_BLUEBOOK[self._court]))
        return out

    @staticmethod
    def _narrowed(court: str) -> frozenset:
        if court == "circuits":
            return frozenset(CIRCUIT_COURTS)
        return frozenset(courts_of_same_state(court) or [court]
                         if court else ())

    def page(self, asked: dict) -> dict:
        """The page *asked* for: its ``index``, ``newest`` first or not where
        the reader said, cases of the last ``years`` and of a ``court``; and
        what to do ``first``, one of ``actions``."""
        years = int(asked.get("years") or 0)
        filters = Filters(
            by_date=asked.get("newest"),
            year_from=time.localtime().tm_year - years if years else None,
            courts=self._narrowed(str(asked.get("court") or "")))
        first = asked.get("first")
        if first == "courtlistener":
            self.lookup.use_courtlistener()
        elif first == "scholar":
            self.lookup.retry_scholar()
        page = self.lookup.page(filters, int(asked.get("index") or 0))
        scholars = page.source == citing_cases.SCHOLAR
        actions = []
        if page.failed:
            actions.append(("Try again", ""))
        if page.failed and scholars:
            actions.append(("Show CourtListener’s instead", "courtlistener"))
        if self.lookup.scholar_unanswered:
            actions.append(("Try Google Scholar again", "scholar"))
        day = self._kept.day()
        if day and not page.failed:
            actions.append(("Look again", LOOK_AGAIN))
        note = [_here(page.note), f"As it was on {day}." if day else ""]
        rows = [self._listed(case, page.source, page.opinion_ids)
                for case in page.cases]
        return {"heading": counted(page), "note": " ".join(filter(None, note)),
                "rows": rows, "index": page.index, "more": page.has_next,
                "newest": page.newest_first, "failed": page.failed,
                "none": (none_found(page, filters) if page.source
                         and not page.cases and not page.failed else ""),
                "actions": actions, "courts": self.courts()}

    def _listed(self, case, source: str, opinion_ids=(),
                said: "dict | None" = None, warning: str = "") -> dict:
        """A *case* of *source*'s as it is listed, with what is *said* of it
        put in its row's place."""
        scholars = source == citing_cases.SCHOLAR
        row = scholar_row(case) if scholars else cl_row(case, opinion_ids)
        target = (self._scholar_target(case, row.name) if scholars else
                  self._cl(case))
        return self._row(row._replace(**(said or {})), target, warning)

    def _row(self, row: Row, target: "dict | None", warning: str = "") -> dict:
        if not warning and row.passage:
            sign = self._warnings.read("".join(w for w, _hit in row.passage))
            warning = says(sign) if grave(sign) else ""
        return {"name": row.name, "where": row.where, "depth": row.depth,
                "note": row.note, "warning": warning,
                "passage": [[words, bool(hit)] for words, hit in row.passage],
                "target": target}

    @staticmethod
    def _scholar_target(case, name: str) -> "dict | None":
        """What opens a case on Scholar's list: some it has only the citation
        of, and a few not even that."""
        source = case.source or ""
        cite = scholar_source_cite(source)
        if not (case.url or cite):
            return None
        ref = {"name": name, "cite": cite, "scholar": case.url,
               "year": scholar_source_year(source),
               "court": scholar_source_to_court_id(source)}
        return {"type": "case", "ref": {k: v for k, v in ref.items() if v}}

    def _cl(self, result: dict) -> dict:
        return {"type": "case", "ref": {
            k: v for k, v in self._cl_ref(result).items() if v}}

    # -- the warnings -----------------------------------------------------------

    def _new_warnings(self, named: NamedCase, token: bool) -> Warnings:
        """Asked of Google Scholar and CourtListener both, whichever the list
        is from: each finds some that the other does not."""
        court = (SCOTUS_COURT_ID if self._court == SCOTUS_COURT_ID
                 else court_id_named(self._court))
        lookup = self.lookup

        def scholar(asked: bool) -> Optional[treatment_search.Found]:
            listed = lookup.scholar_list()
            return listed and treatment_search.find_on_scholar(
                *listed, named, court_id=court, quiet=not asked)

        def courtlistener(_asked: bool) -> Optional[treatment_search.Found]:
            target = lookup.target()
            return target and treatment_search.find(
                target.client, target.opinion_ids, named, court_id=court)

        sources = {treatment_search.SCHOLAR: scholar}
        if token:
            sources[treatment_search.COURTLISTENER] = courtlistener
        self._changed = threading.Condition()

        def take(put: Callable, *found) -> None:
            with self._changed:
                put(*found)
                self._changed.notify_all()

        return Warnings(named, court, sources, take, lambda: None)

    def warnings(self, again: bool, tell: Callable[[dict], None]) -> None:
        """Look for them, *again* where a source did not answer, and *tell* of
        what there is to say as each does; returns when all have.  The list's
        first page comes first: it finds where the sources list the case."""
        warnings, told = self._warnings, None
        with self._changed:
            (warnings.again if again else warnings.look)()
            while True:
                said = self.said()
                if said != told:
                    tell(said)
                    told = said
                if not warnings.looking:
                    return
                self._changed.wait(1.0)

    def said(self) -> dict:
        """What there is to say of them now."""
        said, day = self._warnings.said(), self._kept.day()
        caveat = said.caveat
        if caveat and day:
            caveat += f" This is as of {day}."
        cite = (cause_cite(said.cause)
                if treatment_search.cause_is_cited(said.cause) else "")
        return {"nobody": _here(said.nobody), "line": said.line,
                "grave": said.grave, "cause": said.cause,
                "cause_target": self._cited(cite, said.cause) if cite
                else None,
                "according": said.according, "exceptions": said.exceptions,
                "asking": said.asking, "trouble": said.trouble,
                "again": said.again, "caveat": caveat, "shown": SHOWN,
                "rows": [self._warned(warned) for warned in said.cases]}

    def _warned(self, warned) -> dict:
        said = {"passage": warned.passage}
        scholars = warned.source == treatment_search.SCHOLAR
        if not scholars:
            said["note"] = f"In a {warned.writing}" if warned.writing else ""
        return self._listed(
            warned.result, citing_cases.SCHOLAR if scholars else
            citing_cases.COURTLISTENER, (), said, says(warned.sign))


__all__ = ["Citing"]
