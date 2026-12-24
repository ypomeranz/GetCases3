"""The database of opinions saved on this machine, opened out of the way.

Opening it reads every saved opinion into a search index, which takes a
moment: a thread does it as the app starts, and a lookup that can do without
the database goes on without it meanwhile.
"""

from __future__ import annotations

import threading
from typing import Callable


class OpinionStore:
    """The app's :class:`opinion_db.OpinionDB`, opened once.

    *opened* is called with it as soon as it is, on the thread that opened
    it."""

    def __init__(self, opened: Callable = lambda _db: None) -> None:
        self._opened = opened
        self._db = None
        self._lock = threading.Lock()
        self._opening: "threading.Thread | None" = None

    def open_soon(self) -> None:
        """Start opening it, unless that has been tried."""
        with self._lock:
            if self._opening is not None:
                return
            self._opening = threading.Thread(target=self._open, daemon=True)
            self._opening.start()

    def get(self, wait: bool = True):
        """The database, or None where it could not be opened: the app runs
        without it, and opinions then come from Google Scholar each time.

        ``wait=False`` answers None while it is still being opened, for a
        lookup that has other sources to ask.  What the reader does with the
        database itself waits."""
        if self._db is None:
            self.open_soon()
            if wait:
                self._opening.join()
        return self._db

    def _open(self) -> None:
        import opinion_db
        try:
            db = opinion_db.OpinionDB()
            print(f"[db] opinion database ready ({db.count()} opinions) at "
                  f"{db.jsonl_path}")
        except Exception as exc:
            print(f"[db] opinion database unavailable: {exc}")
            return
        self._db = db
        self._opened(db)
