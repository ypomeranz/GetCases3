"""The warnings at the head of the side panel's Citing Cases: the citing cases
that say the case was overruled, or would not follow it (treatment_search
finds them)."""

from __future__ import annotations

import threading
from collections import Counter
from typing import Callable, Optional

import case_treatment
import treatment_search
from case_treatment import (
    ABROGATED,
    DISAPPROVED,
    GRAVE,
    NO_LONGER_LAW,
    NOT_FOLLOWED,
    OVERRULED,
    QUESTIONED,
    REVERSED,
    SUPERSEDED,
    VACATED,
    NamedCase,
    Sign,
)

#: How many of the cases that say so are listed before the reader asks for
#: the rest.
SHOWN = 3

_SAYS = {
    OVERRULED: "was overruled", ABROGATED: "was abrogated",
    SUPERSEDED: "was superseded", NO_LONGER_LAW: "is no longer good law",
    REVERSED: "was reversed", VACATED: "was vacated",
    DISAPPROVED: "was disapproved",
    NOT_FOLLOWED: "was not followed", QUESTIONED: "was questioned",
}
_CAVEAT = ("Read from the words of CourtListener's opinions; this is not a "
           "citator. Check before you rely on the case.")
_NONE = ("No citing case was found saying that this case was overruled, "
         "abrogated, superseded or not followed. That does not show that it "
         "is still good law.")


def says(sign: Sign) -> str:
    """A citing case's line in the list: what it says of the case."""
    scope = f" {sign.scope}" if sign.scope else ""
    if sign.here and sign.kind in (NOT_FOLLOWED, QUESTIONED):
        return ("Does not follow it" if sign.kind == NOT_FOLLOWED
                else "Questions it")
    by = ""
    if sign.by == "statute":
        by = " by statute"
    elif sign.by:
        by = f" by {sign.by}"
    return f"Says it {_SAYS[sign.kind]}{scope}{by}"


def summary(found: "treatment_search.Found") -> str:
    """What the citing cases say between them, in a line."""
    grave = found.grave
    if not grave:
        if not found.cases:
            return ""
        many = len(found.cases)
        return ("One citing case disapproved, questioned or did not follow it"
                if many == 1 else
                f"{many} citing cases disapproved, questioned or did not "
                "follow it")
    kinds = [kind for kind, _n in Counter(
        case.sign.kind for case in grave).most_common(2)]
    kinds.sort(key=case_treatment.KINDS.index)
    what = " or ".join(_SAYS[kind] for kind in kinds).replace(
        " or was ", " or ")
    scopes = {case.sign.scope for case in grave}
    if len(scopes) == 1:
        what += f" {scopes.pop()}".rstrip()
    elif "" not in scopes:
        what += " in part or on other grounds"
    many = len(grave)
    return (f"One citing case says that it {what}" if many == 1
            else f"{many} citing cases say that it {what}")


def exceptions(found: "treatment_search.Found") -> str:
    """How many say that it was done only in part, where others do not."""
    grave = found.grave
    partly = sum(bool(case.sign.scope) for case in grave)
    if partly in (0, len(grave)):
        return ""
    return (f"{partly} of them {'says' if partly == 1 else 'say'} it was only "
            "in part or on other grounds.")


class Warnings:
    """The warnings of one case's citing cases, looked for once, when the
    first page of the list is in.

    ``target()`` answers, on a worker, the citing_cases.CourtListenerTarget
    of the case, or None; *changed* is told on the Tk thread when there is
    something new to write; *post* takes a call to that thread."""

    def __init__(self, case: NamedCase, court_id: str,
                 target: Optional[Callable], post: Callable,
                 changed: Callable[[], None]) -> None:
        self.case = case
        self._court_id = court_id
        self._target = target
        self._post = post
        self._changed = changed
        self._looking = False
        self._all = False
        self.found: Optional[treatment_search.Found] = None

    def read(self, words: str) -> Optional[Sign]:
        """What the passage *words* of a case on the list says."""
        return case_treatment.read(words, self.case)

    def look(self) -> None:
        """Look for them, unless that is done or under way."""
        if self._looking or self.found is not None or self._target is None:
            return
        self._looking = True

        def run() -> None:
            try:
                target = self._target()
                found = (treatment_search.Found(
                    failed="CourtListener does not have this case.")
                    if target is None else treatment_search.find(
                        target.client, target.opinion_ids, self.case,
                        court_id=self._court_id))
            except Exception as exc:
                print(f"[citing] looking for warnings failed: {exc}")
                found = treatment_search.Found(failed=f"{exc}")
            self._post(self._take, found)

        threading.Thread(target=run, daemon=True).start()

    def _take(self, found: "treatment_search.Found") -> None:
        self._looking = False
        self.found = found
        self._changed()

    def _again(self) -> None:
        self.found = None
        self.look()
        self._changed()

    def _show_all(self) -> None:
        self._all = True
        self._changed()

    def write(self, panel, body, write_case: Callable, open_cite: Callable,
              *, brief: bool = False) -> None:
        """Write them into the panel: what is said, by how many, and the
        cases that say it, each by ``write_case(warned)``.  ``open_cite``
        opens the case that did it.  *brief* leaves out the cases, on the
        list's later pages."""
        if self._target is None:
            body.insert("end", "Warnings need a CourtListener API token "
                        "(Settings ▸ API Token…).\n", ("lbl",))
            return
        found = self.found
        if found is None:
            if self._looking and not brief:
                body.insert("end", "Looking for cases that overruled or "
                            "questioned it…\n", ("lbl",))
            return
        line = summary(found)
        if line:
            grave = bool(found.grave)
            body.insert("end", ("⚠ " if grave else "") + line,
                        ("cwarn",) if grave else ("cname",))
            if found.cause:
                everyone = found.agreeing >= len(found.grave)
                # Said of what those that name it say, not of the rest.
                body.insert("end", " by " if everyone else "\nby ",
                            ("cwarn",))
                if treatment_search.cause_is_cited(found.cause):
                    panel.link(found.cause, lambda: open_cite(found.cause),
                               "cwarn")
                else:
                    body.insert("end", found.cause, ("cwarn",))
                if not everyone:
                    body.insert("end", ", according to " + (
                        "one of them" if found.agreeing == 1
                        else f"{found.agreeing} of them"), ("cwarn",))
            body.insert("end", "\n")
            fewer = exceptions(found)
            if fewer:
                body.insert("end", fewer + "\n", ("cname",))
        if brief:
            return
        if found.failed:
            body.insert("end", ("The search for warnings was not finished: "
                                if found.cases else
                                "The search for warnings could not be made: ")
                        + found.failed + "\n", ("lbl",))
            panel.link("Look for warnings again", self._again)
            body.insert("end", "\n")
        elif not found.cases:
            body.insert("end", _NONE + "\n", ("lbl",))
        if not found.cases:
            return
        body.insert("end", _CAVEAT + "\n", ("lbl",))
        shown = found.cases if self._all else found.cases[:SHOWN]
        for case in shown:
            write_case(case)
        if len(shown) < len(found.cases):
            body.insert("end", "\n", ("lbl",))
            panel.link(f"Show all {len(found.cases)}", self._show_all)
            body.insert("end", "\n")


def grave(sign: Optional[Sign]) -> bool:
    return sign is not None and sign.kind in GRAVE
