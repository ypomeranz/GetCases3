"""The brief checker's "Look for Overruled Cases": the button, the warning of
how long it may take, and the search behind it (brief_treatment), which goes
on while the reader does other things."""

from __future__ import annotations

import threading
import tkinter as tk
from tkinter import messagebox
from typing import Callable, Optional

import brief_treatment
from brief_check import Report
from widgets import ui_button_enable

TITLE = "Look for Overruled Cases"
_LOOK, _STOP, _REST = f"{TITLE}…", "Stop Looking", "Look for the Rest…"


class LaterSearch:
    """Asks what became of the cases a brief cites.

    *button* starts and stops it; *client* answers CourtListener's client, or
    None without an account; *post* takes a call to the Tk thread, and drops
    it once the window is closed.  *say* shows a line of status; *progress*
    how much is done, ``(None, 0)`` when it is over; *changed* is told when
    there is something new to show."""

    def __init__(self, win: tk.Misc, button, client: Callable, post: Callable,
                 say: Callable[[str], None], progress: Callable,
                 changed: Callable[[], None]) -> None:
        self._win, self._button = win, button
        self._client, self._post = client, post
        self._say, self._progress, self._changed = say, progress, changed
        self._report: Optional[Report] = None
        self._stop = threading.Event()
        self.running = False
        #: The brief's cases, once they have been looked for.
        self.cases: "list[brief_treatment.Later]" = []
        self._answers: dict = {}        # what is known of each, kept for when
        button.configure(command=self._clicked)     # the brief is read again
        ui_button_enable(button, False)

    @property
    def text_of_brief(self) -> str:
        return self._report.brief.text if self._report is not None else ""

    def close(self) -> None:
        self._stop.set()
        self._report = None         # nothing that comes now is shown

    def forget(self) -> None:
        """The brief is being checked again."""
        self._end()
        self._stop.set()
        self._report, self.cases = None, []
        ui_button_enable(self._button, False)

    def take(self, report: Report) -> None:
        """The brief has been checked."""
        self._report = report
        ui_button_enable(self._button, any(
            cited.kind == "cite" for cited in report.brief.cites))

    # -- beginning -----------------------------------------------------------

    def _clicked(self) -> None:
        if self.running:
            self._stop.set()
            ui_button_enable(self._button, False)
            self._say("Stopping…")
            return
        client = self._client()
        if client is None:
            messagebox.showinfo(
                TITLE, "This needs a free CourtListener account. Put its "
                "API token in Settings ▸ API Token…", parent=self._win)
            return
        ui_button_enable(self._button, False)
        self._say("Finding out how long it will take…")
        self._run(self._prepare, client, self._report, dict(self._answers))

    def _run(self, work: Callable, *args) -> None:
        self._stop = stop = threading.Event()
        threading.Thread(target=work, args=(stop, *args), daemon=True,
                         name="brief-later").start()

    def _tell(self, stop: threading.Event, fn: Callable, *args) -> None:
        self._post(self._if_still, stop, fn, *args)

    def _if_still(self, stop: threading.Event, fn: Callable, *args) -> None:
        if stop is self._stop and self._report is not None:
            fn(*args)

    def _prepare(self, stop, client, report: Report, answers: dict) -> None:
        cases, usage = [], None
        try:
            cases = brief_treatment.cases_of(report)
            for case in cases:
                known = answers.get(case.cited.value)
                if known is not None:
                    case.opinions = known.opinions
                    case.found, case.missing = known.found, known.missing
                    case.cites, case.names = known.cites, known.names
            usage = client.api_usage()
        except Exception as exc:
            print(f"[brief-later] before asking: {type(exc).__name__}: {exc}")
        self._tell(stop, self._confirm, client, cases, usage)

    def _confirm(self, client, cases: list, usage) -> None:
        ui_button_enable(self._button, True)
        self._say("")
        left = sum(not case.answered for case in cases)
        if left:
            estimate = brief_treatment.estimate(left, usage)
            if not messagebox.askokcancel(TITLE, estimate.warning,
                                          parent=self._win):
                return
        self.cases = cases
        if not left:
            self._finished("")
            return
        self.running = True
        self._button.configure(text=_STOP)
        self._progress(0, left)
        self._say(f"Finding the {left} cases on CourtListener…"
                  if left > 1 else "Finding the case on CourtListener…")
        self._changed()
        self._run(self._look, client, cases, estimate.a_minute)

    # -- asking --------------------------------------------------------------

    def _look(self, stop, client, cases: list, a_minute: float) -> None:
        def progress(done: int, total: int, case) -> None:
            self._tell(stop, self._answered, done, total, case)

        ended = brief_treatment.look(
            client, cases, a_minute=a_minute, stopped=stop.is_set,
            say=lambda said: self._tell(stop, self._say, said),
            progress=progress)
        self._tell(stop, self._finished, ended)

    def _answered(self, done: int, total: int, case) -> None:
        self._progress(done, total)
        self._say(f"Asked about {done} of {total} cases…")
        if case.warned:
            self._changed()

    def _finished(self, ended: str) -> None:
        self._end()
        self._answers.update((case.cited.value, case) for case in self.cases
                             if case.answered)
        rest = any(not case.answered for case in self.cases)
        self._button.configure(text=_REST if rest else _LOOK)
        ui_button_enable(self._button, rest)
        said = [ended and f"{ended}. What was found is kept.",
                brief_treatment.summary(self.cases)]
        self._say(" ".join(filter(None, said)))
        self._changed()

    def _end(self) -> None:
        if self.running:
            self.running = False
            self._progress(None, 0)
        self._button.configure(text=_LOOK)


__all__ = ["LaterSearch", "TITLE"]
