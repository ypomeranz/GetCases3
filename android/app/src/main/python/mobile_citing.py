"""The cases citing a case, and what they say became of it: the desktop's
Citing Cases panel (citing_view.py) as the phone apps list it.

The list is Google Scholar's or, where that has none, CourtListener's.  The
warnings over it are those of the citing cases that say the case was
overruled, or would not follow it (treatment_search).

What the two sites answer is kept for a week, for the case opened again; the
list says what day it is of, and can be asked for anew."""

from __future__ import annotations

import threading
import time
from typing import Callable, Optional

import citing_cases
import treatment_search
import us_reports_cites
from case_treatment import NamedCase
from citing_place import CitingPlace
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
from kept_searches import KeptCourtListener, KeptScholar, KeptSearches
from scholar_cases import scholar_source_cite

#: What the reader is told to do on the desktop, and here.
_TOKEN = (" (Settings ▸ API Token…)", " (Settings)")
#: Asks for everything anew: one of a page's ``actions``.
LOOK_AGAIN = "again"


def _here(text: str) -> str:
    return text.replace(*_TOKEN)


def cited_from(citing: dict) -> CitingPlace:
    """Where a case opened from the list of those *citing* another cites
    it."""
    return CitingPlace(citing.get("passage") or (), NamedCase(
        citing.get("names") or (), citing.get("cites") or (),
        citing.get("year") or 0))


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
        self._kept = KeptSearches(anew)
        client = app.client()
        if client is not None:
            client = KeptCourtListener(client, self._kept)
        self._court = str(ref.get("court") or "")

        def target() -> Optional[citing_cases.CourtListenerTarget]:
            ids = us_reports_cites.cited_opinion_ids(
                client, dict(item), name, cite)
            return citing_cases.CourtListenerTarget(
                client, ids, [*cites, name] if name else cites) if ids else None

        #: The case itself, for finding where another cites it.
        self._case = {"names": [name], "cites": cites, "year": year}
        numbers = (scholar_ids(ref.get("scholar") or "", app.get(), name,
                               cites) or app.numbers.ids(name, cites))
        self.lookup = CitingLookup(
            scholar=KeptScholar(app.fetcher(), self._kept), scholar_ids=numbers,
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
        passage = [[words, bool(hit)] for words, hit in row.passage]
        return {"name": row.name, "where": row.where, "depth": row.depth,
                "note": row.note, "warning": warning,
                "passage": passage, "target": self._at(target, passage)}

    def _at(self, target: "dict | None", passage: list) -> "dict | None":
        """*target*, to open where the case is cited: at *passage*, if that
        is quoted (see :func:`cited_from`)."""
        if not target or target.get("type") != "case":
            return target
        return {**target, "ref": {**target["ref"], "citing": {
            "passage": passage, **self._case}}}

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
                "cause_target": self._at(self._cited(cite, said.cause), [])
                if cite else None,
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


__all__ = ["Citing", "cited_from"]
