"""The warnings at the head of the side panel's Citing Cases: the citing cases
that say the case was overruled, or would not follow it (treatment_search
finds them)."""

from __future__ import annotations

import threading
from functools import partial
from collections import Counter
from typing import Callable, NamedTuple, Optional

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
_CAVEAT = ("Read from what opinions on {} say; this is not a citator. Check "
           "before you rely on the case.")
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
        return ("One citing case questioned or did not follow it"
                if many == 1 else
                f"{many} citing cases questioned or did not follow it")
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
    """What the summary's count leaves out: how many say that it was done
    only in part, where others do not, and that no court's own opinion says
    it, where none does."""
    grave = found.grave
    notes = []
    partly = sum(bool(case.sign.scope) for case in grave)
    if partly not in (0, len(grave)):
        notes.append(f"{partly} of them {'says' if partly == 1 else 'say'} it "
                     "was only in part or on other grounds.")
    if grave and all(case.writing for case in grave):
        notes.append("Only dissents or concurrences say so."
                     if len(grave) > 1 else
                     f"Only a {grave[0].writing} says so.")
    return " ".join(notes)


class Said(NamedTuple):
    """All there is to say of a case's warnings, in the order it is said."""

    #: Nobody can be asked for any, and why: there is no more to say.
    nobody: str = ""
    #: What the citing cases say between them, "" where none does; whether
    #: that is grave, and what they say did it.
    line: str = ""
    grave: bool = False
    cause: str = ""
    #: "according to one of them", where not all of them name the cause.
    according: str = ""
    exceptions: str = ""
    #: Who is still being asked.
    asking: str = ""
    #: What went wrong, and whether asking again may do.
    trouble: str = ""
    again: bool = False
    #: What to make of the warnings, or of there being none.
    caveat: str = ""
    cases: tuple = ()


class Warnings:
    """The warnings of one case's citing cases, looked for once, when the
    first page of the list is in.

    *sources* are those to ask, all at once, by name: each a call, made on a
    worker and told whether the reader asked for this, that answers a
    treatment_search.Found, or None where the source has no list of the
    case's citing cases.  What each finds is shown as it comes.  *changed* is told on the Tk thread when there is something new to
    write; *post* takes a call to that thread."""

    def __init__(self, case: NamedCase, court_id: str,
                 sources: "dict[str, Callable]", post: Callable,
                 changed: Callable[[], None]) -> None:
        self.case = case
        self._court_id = court_id
        self._sources = sources
        self._post = post
        self._changed = changed
        self._asking: set = set()
        self._answers: dict = {}
        self._all = False
        #: What has been found so far, or None before anything has.
        self.found: Optional[treatment_search.Found] = None

    @property
    def looking(self) -> bool:
        return bool(self._asking)

    def read(self, words: str) -> Optional[Sign]:
        """What the passage *words* of a case on the list says."""
        return case_treatment.read(words, self.case)

    def look(self, asked: bool = False) -> None:
        """Look for them, wherever that is not done or under way; *asked* by
        the reader, or else of the panel's own accord.  A source that had no
        list may have one by now, Scholar having been tried again."""
        for name, ask in self._sources.items():
            if (self._answers.get(name) is None
                    and name not in self._asking):
                self._asking.add(name)
                threading.Thread(target=partial(self._ask, name, ask, asked),
                                 daemon=True).start()

    def _ask(self, name: str, ask: Callable, asked: bool) -> None:
        try:
            found = ask(asked)
        except Exception as exc:
            print(f"[citing] looking for warnings on {name} failed: {exc}")
            found = treatment_search.Found(failed=f"{name}: {exc}")
        self._post(self._take, name, found)

    def _take(self, name: str, found) -> None:
        self._asking.discard(name)
        self._answers[name] = found
        self.found = treatment_search.together(
            [answer for answer in self._answers.values() if answer],
            self._court_id)
        self._changed()

    def again(self) -> None:
        """Ask those that did not answer once more."""
        self._answers = {name: found for name, found in self._answers.items()
                         if found is not None and not found.failed}
        self.look(asked=True)
        self._changed()

    def _show_all(self) -> None:
        self._all = True
        self._changed()

    def said(self) -> Said:
        """What there is to say now."""
        if not self._sources:
            return Said(nobody="Warnings need Google Scholar or a "
                        "CourtListener API token (Settings ▸ API Token…).")
        asking = " and ".join(name for name in self._sources
                              if name in self._asking)
        found = self.found
        if found is None or not found.cases and self._asking:
            return Said(asking=f"Asking {asking} for cases that overruled or "
                        "questioned it…" if asking else "")
        according = trouble = caveat = ""
        if found.cause and found.agreeing < len(found.grave):
            according = "according to " + (
                "one of them" if found.agreeing == 1
                else f"{found.agreeing} of them")
        answered = [name for name in self._sources
                    if self._answers.get(name) is not None
                    and not self._answers[name].failed]
        if found.failed:
            trouble = ("The search for warnings was not finished: "
                       if found.cases or answered else "The search for "
                       "warnings could not be made: ") + found.failed
        elif not answered and not asking:
            trouble = ("There are no warnings: neither Google Scholar nor "
                       "CourtListener lists the cases citing this one."
                       if len(self._sources) > 1 else
                       f"There are no warnings: {next(iter(self._sources))} "
                       "does not list the cases citing this one.")
        if found.cases:
            caveat = _CAVEAT.format(" and ".join(dict.fromkeys(
                case.source for case in found.cases)))
        elif answered:
            caveat = _NONE
        return Said(
            line=summary(found), grave=bool(found.grave), cause=found.cause,
            according=according, exceptions=exceptions(found),
            asking=f"Still asking {asking}…" if asking else "",
            trouble=trouble, again=bool(found.failed), caveat=caveat,
            cases=tuple(found.cases))

    def write(self, panel, body, write_case: Callable, open_cite: Callable,
              *, brief: bool = False) -> None:
        """Write them into the panel: what is said, by how many, and the
        cases that say it, each by ``write_case(warned)``.  ``open_cite``
        opens the case that did it.  *brief* leaves out the cases, on the
        list's later pages."""
        def note(text: str) -> None:
            if text:
                body.insert("end", text + "\n", ("lbl",))

        said = self.said()
        note(said.nobody)
        if said.line:
            body.insert("end", ("⚠ " if said.grave else "") + said.line,
                        ("cwarn",) if said.grave else ("cname",))
            if said.cause:
                # Said of what those that name it say, not of the rest.
                body.insert("end", "\nby " if said.according else " by ",
                            ("cwarn",))
                if treatment_search.cause_is_cited(said.cause):
                    panel.link(said.cause, lambda: open_cite(said.cause),
                               "cwarn")
                else:
                    body.insert("end", said.cause, ("cwarn",))
                if said.according:
                    body.insert("end", f", {said.according}", ("cwarn",))
            body.insert("end", "\n")
            if said.exceptions:
                body.insert("end", said.exceptions + "\n", ("cname",))
        if brief:
            return
        note(said.asking)
        note(said.trouble)
        if said.again:
            panel.link("Look for warnings again", self.again)
            body.insert("end", "\n")
        note(said.caveat)
        shown = said.cases if self._all else said.cases[:SHOWN]
        for case in shown:
            write_case(case)
        if len(shown) < len(said.cases):
            body.insert("end", "\n", ("lbl",))
            panel.link(f"Show all {len(said.cases)}", self._show_all)
            body.insert("end", "\n")


def grave(sign: Optional[Sign]) -> bool:
    return sign is not None and sign.kind in GRAVE
