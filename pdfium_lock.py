"""The one process-wide lock serializing every PDFium call.

PDFium is not thread-safe — not even across *different* documents — so any
two threads calling into the C library at the same time can crash the whole
process with an access violation.  The GUI renders pages on the main thread
and scans text layers on worker threads; ``us_reports_pdf`` carves opinions
out of volume PDFs and ``brief_reader`` extracts brief text, both from worker
threads.  Every one of those call sites must hold this lock around each
PDFium call (per page, not per job, so long scans interleave with rendering
instead of freezing it).

The main thread goes first.  It draws every window, and while it waits here
none of them answers; a plain lock is no turnstile, and a worker that lets go
between two pages has it back before the main thread is awake.  So a worker
waits its turn while the main thread is waiting for the lock, and one that
must keep a document of its own open through a long job calls
:meth:`PdfiumLock.give_way` between its pages.

Re-entrant, so a helper that takes the lock can be called by a caller that
already holds it.
"""

from __future__ import annotations

import threading

#: The longest a worker stands aside at a time, in seconds: only against a
#: main thread that never comes back to say it has its turn.
_STAND_ASIDE_S = 1.0


class PdfiumLock:
    """A re-entrant lock that the main thread gets before any other."""

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._holder = 0        # the thread that has it, and how many times
        self._depth = 0
        self._no_one_waits = threading.Event()  # …on the main thread
        self._no_one_waits.set()

    def acquire(self, blocking: bool = True, timeout: float = -1) -> bool:
        me = threading.get_ident()
        if self._holder != me:
            if threading.current_thread() is not threading.main_thread():
                if blocking:
                    self._no_one_waits.wait(_STAND_ASIDE_S)
                got = self._lock.acquire(blocking, timeout)
            elif self._lock.acquire(blocking=False):
                got = True
            elif not blocking:
                got = False
            else:
                self._no_one_waits.clear()
                try:
                    got = self._lock.acquire(True, timeout)
                finally:
                    self._no_one_waits.set()
        else:
            got = self._lock.acquire()
        if got:
            self._holder = me
            self._depth += 1
        return got

    def release(self) -> None:
        if self._holder != threading.get_ident():
            raise RuntimeError("this thread does not hold the PDFium lock")
        self._depth -= 1
        if not self._depth:
            self._holder = 0
        self._lock.release()

    def __enter__(self) -> "PdfiumLock":
        self.acquire()
        return self

    def __exit__(self, *_exc) -> None:
        self.release()

    def give_way(self) -> None:
        """Let the main thread have the lock now, if it is waiting for it, and
        then take it back.  For a worker in the middle of a document that only
        it has, between two pages.  Nothing happens where a caller further out
        holds the lock too, who may not be ready for that."""
        if (self._holder != threading.get_ident() or self._depth != 1
                or self._no_one_waits.is_set()):
            return
        self.release()
        self.acquire()


PDFIUM_LOCK = PdfiumLock()
