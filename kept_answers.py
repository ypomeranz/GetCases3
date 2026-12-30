"""CourtListener's answers kept on this computer from one session to the next.

A decided case's name, citations and text do not change from one day to the
next, and each time they are asked for counts against what the reader's
account may ask.  So what CourtListener says of one record — not a search,
whose answer grows — is kept: a month for an old case and for an opinion's
words, a day for a case so recent that its citations are still being added.
The API token is no part of what is kept.
"""

from __future__ import annotations

import datetime as _dt
import hashlib
import json
import re
import sqlite3
import threading
import time
import zlib
from pathlib import Path

PATH = Path.home() / ".cache" / "courtlistener_answers.db"

_DAY_S = 86400.0
#: How long a case's answers are kept, and a recent or undated one's.
_OLD_S = 30 * _DAY_S
_RECENT_S = _DAY_S
#: How many years after its decision a case may still gain a citation.
_RECENT_YEARS = 4
#: The most kept, compressed; when that is passed, the answers longest
#: without use go until this share of it is left.
_MOST_BYTES = 150_000_000
_LEFT = 0.8

#: The addresses whose answers are kept: one record's, a case's opinions,
#: and what a citation is.
_KEPT_RE = re.compile(
    r"/api/rest/v4/(?:(?:clusters|opinions|dockets)/\d+/|opinions/"
    r"|citation-lookup/)$")
_FILED_RE = re.compile(r'"date_filed": ?"(\d{4})-')


class KeptAnswers:
    """The answers kept in the file at *path*, by request, *most* bytes of
    them.  One that cannot be read or written keeps nothing, and says so
    once."""

    def __init__(self, path: "Path | None" = None,
                 most: "int | None" = None) -> None:
        self._path = Path(path or PATH)
        self._most = most
        self._passed_till = 0.0         # time.monotonic()
        self._lock = threading.Lock()
        self._db: "sqlite3.Connection | None" = None
        self._broken = False

    def get(self, method: str, url: str, asked: str) -> "str | None":
        if (not _KEPT_RE.search(url)
                or time.monotonic() < self._passed_till):
            return None
        key, now = _key(method, url, asked), time.time()

        def read(db):
            row = db.execute("SELECT text, until FROM answers WHERE key = ?",
                             (key,)).fetchone()
            if row is None or row[1] < now:
                return None
            db.execute("UPDATE answers SET used = ? WHERE key = ?",
                       (now, key))
            return zlib.decompress(row[0]).decode("utf-8")

        return self._do(read)

    def put(self, method: str, url: str, asked: str, text: str) -> None:
        keep = _KEPT_RE.search(url) and _keep_for(url, text)
        if not keep:
            return
        now, packed = time.time(), zlib.compress(text.encode("utf-8"))

        def write(db):
            db.execute("INSERT OR REPLACE INTO answers VALUES (?, ?, ?, ?, ?)",
                       (_key(method, url, asked), packed, len(packed), now,
                        now + keep))
            self._make_room(db, now)

        self._do(write)

    def pass_over(self, seconds: float) -> None:
        """Answer nothing for so long: the reader wants it asked again."""
        self._passed_till = time.monotonic() + seconds

    def clear(self) -> None:
        """Forget them all."""
        def forget(db):
            db.execute("DELETE FROM answers")

        self._do(forget)
        self._do(lambda _db: self._db.execute("VACUUM"))

    def _make_room(self, db, now: float) -> None:
        most = self._most or _MOST_BYTES
        held = db.execute("SELECT SUM(size) FROM answers").fetchone()[0] or 0
        if held <= most:
            return
        db.execute("DELETE FROM answers WHERE until < ?", (now,))
        rows = db.execute("SELECT key, size FROM answers "
                          "ORDER BY used DESC").fetchall()
        kept = 0
        for key, size in rows:
            kept += size
            if kept > most * _LEFT:
                db.execute("DELETE FROM answers WHERE key = ?", (key,))

    def close(self) -> None:
        with self._lock:
            if self._db is not None:
                self._db.close()
                self._db = None

    def _do(self, what):
        with self._lock:
            if self._broken:
                return None
            try:
                if self._db is None:
                    self._db = self._opened()
                with self._db:
                    return what(self._db)
            except (OSError, sqlite3.Error, zlib.error, ValueError) as exc:
                print(f"[kept-answers] {self._path}: {exc}")
                # Another GetCases writing just now is no reason to stop.
                self._broken = not isinstance(exc, sqlite3.OperationalError
                                              ) or self._db is None
                return None

    def _opened(self) -> sqlite3.Connection:
        self._path.parent.mkdir(parents=True, exist_ok=True)
        db = sqlite3.connect(str(self._path), timeout=3,
                             check_same_thread=False)
        try:
            db.execute("PRAGMA journal_mode=WAL")
            db.execute("PRAGMA synchronous=NORMAL")
            db.execute("CREATE TABLE IF NOT EXISTS answers (key TEXT PRIMARY "
                       "KEY, text BLOB, size INTEGER, used REAL, until REAL)")
        except BaseException:
            db.close()
            raise
        return db


def _key(method: str, url: str, asked: str) -> str:
    return hashlib.sha256("\n".join((method, url, asked)).encode(
        "utf-8")).hexdigest()


def _keep_for(url: str, text: str) -> float:
    """The seconds to keep *text*, the answer from *url*; 0 for not at all."""
    if url.endswith("/citation-lookup/"):
        # A citation not found today may be found once it is added.
        try:
            entries = json.loads(text)
        except ValueError:
            return 0
        if not (isinstance(entries, list) and entries and all(
                isinstance(entry, dict) and entry.get("clusters")
                for entry in entries)):
            return 0
    elif re.search(r"/opinions/(?:\d+/)?$", url):
        # The words of an opinion, once it is there, stay as they are; that
        # there are none is no answer to keep.
        return _OLD_S if len(text) > 2000 else _RECENT_S
    years = [int(year) for year in _FILED_RE.findall(text)]
    old = years and max(years) < _dt.date.today().year - _RECENT_YEARS
    return _OLD_S if old else _RECENT_S
