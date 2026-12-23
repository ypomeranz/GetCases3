"""What the threads fetching a document tell the window, and when they wait.

A load says which step it is on, and how much has come, to whatever is
watching the thread it runs on (``reporting_to``); with nothing watching, nothing
is said.  And background reading of a PDF holds back while a window is going
up or being scrolled, which it would otherwise slow (``yield_to_ui``).
"""

from __future__ import annotations

import threading
import time


# A window going up comes before the background reading of a PDF.  Reading a
# scan's text is work enough — the PDFium lock a page at a time, and the GIL
# all the while — that a window built meanwhile took seconds to appear: every
# Tk call waits its turn for the GIL behind it.  So a window being built (and
# drawing its first pages just after) closes the gate below for a moment, and
# the readers wait at their next page.  A deadline rather than a count: it
# can never be left shut.
UI_FIRST = {"until": 0.0}
UI_FIRST_MAX_S = 3.0      # longest a reader is ever held back at once


def ui_first(seconds: float) -> None:
    """Hold background PDF reading back for *seconds* from now (Tk thread):
    called as a window starts to be built, and again — shorter, which opens
    the gate sooner — once it is up, to cover its first pages' drawing."""
    UI_FIRST["until"] = time.monotonic() + seconds


#: How long after the reader last moves an opinion the background readers
#: stay held back (see ui_busy).
SCROLL_HOLD_S = 0.35


def ui_busy(seconds: float = SCROLL_HOLD_S) -> None:
    """Hold background PDF reading back for *seconds* more while the reader
    scrolls (Tk thread).  A scroll makes dozens of Tk calls, and each waits
    to win the GIL back from a worker reading or aligning a scan, so an
    opinion opened moments before scrolled in jerks until its scan had been
    read.  Unlike ui_first this only ever extends the hold: a scroll must
    not open a gate a window going up has closed."""
    UI_FIRST["until"] = max(UI_FIRST["until"], time.monotonic() + seconds)


def yield_to_ui() -> None:
    """Wait while a window is going up (see ui_first) — never on the Tk
    thread itself, and never for more than UI_FIRST_MAX_S."""
    if threading.current_thread() is threading.main_thread():
        return
    give_up = time.monotonic() + UI_FIRST_MAX_S
    while True:
        now = time.monotonic()
        if now >= UI_FIRST["until"] or now >= give_up:
            return
        time.sleep(min(0.05, UI_FIRST["until"] - now))


def in_parallel(*calls) -> list:
    """Start each of *calls* (callables taking nothing) on a thread of its
    own, and hand back their futures in the same order.  Each reports to the
    load this thread reports to (see reporting_to), so its steps show where the
    load's do."""
    from concurrent.futures import Future
    watch = getattr(LOAD_WATCH, "watch", None)
    futures = []
    for call in calls:
        future: Future = Future()

        def run(call=call, future=future) -> None:
            with reporting_to(watch):
                try:
                    future.set_result(call())
                except BaseException as exc:
                    future.set_exception(exc)

        threading.Thread(target=run, daemon=True).start()
        futures.append(future)
    return futures


#: The load the running thread reports to, set with ``reporting_to`` and read by
#: ``load_step`` and ``load_bytes`` — so the lookups and downloads a load
#: runs through can say what they are doing without being handed anything.
LOAD_WATCH = threading.local()


def load_step(text: str) -> None:
    """Say what the load running on this thread is trying now ("Checking the
    Library of Congress's scan…").  Nothing, on a thread no load is being
    watched on."""
    watch = getattr(LOAD_WATCH, "watch", None)
    if watch is not None:
        watch.step(text)


def load_bytes(done: int, total: int) -> None:
    """Say how much of a file the load running on this thread has received:
    *done* bytes of *total* (0 where the server did not say)."""
    watch = getattr(LOAD_WATCH, "watch", None)
    if watch is not None:
        watch.received(done, total)


def load_watched() -> bool:
    """Whether a load is being watched on this thread."""
    return getattr(LOAD_WATCH, "watch", None) is not None


def load_given_up() -> bool:
    """Whether the reader has given up on the load running on this thread —
    what stops a long download running on for nothing."""
    watch = getattr(LOAD_WATCH, "watch", None)
    return bool(watch is not None and getattr(watch, "cancelled", False))


class reporting_to:
    """``with reporting_to(watch):`` — what runs inside reports to *watch*."""

    def __init__(self, watch) -> None:
        self._watch = watch
        self._before = None

    def __enter__(self):
        self._before = getattr(LOAD_WATCH, "watch", None)
        LOAD_WATCH.watch = self._watch
        return self._watch

    def __exit__(self, *_exc) -> bool:
        LOAD_WATCH.watch = self._before
        return False
