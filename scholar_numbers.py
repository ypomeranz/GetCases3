"""Google Scholar's own numbers for the cases it has shown the reader.

Every opinion there links to those it cites by them — "Lochner v. New York,
198 U.S. 45", case=10760991087928264675 — and so does every list.  Kept, with
the citations each goes by, they open a case looked up later at its own page,
without the search that would find it.
"""

from __future__ import annotations

import html as _html
import json
import re
import sqlite3
import threading
import time
from pathlib import Path

import google_scholar
import kept_files
from case_matching import NAME_MATCH_MIN, name_match_score
from case_records import caption_in_link
from opinion_db import record_html, scholar_id_from_url

#: The most citations kept: those longest unseen make room.
MOST = 10_000
#: "281 Md. at 297": a page of the case, and not where it begins.
_PINNED_RE = re.compile(r"\bat \*?\d")
_LINK_RE = re.compile(
    r"""<a\b[^>]*\bhref=["']([^"']*scholar_case\?case=\d+[^"']*)["'][^>]*>"""
    r"(.*?)</a>", re.DOTALL)


class ScholarNumbers:
    """The numbers kept in the file at *path*.  One that cannot be read or
    written keeps none."""

    def __init__(self, path: "Path | None" = None, most: int = MOST) -> None:
        self._path = Path(path or kept_files.FOLDER / "scholar_numbers.db")
        self._most = most
        self._lock = threading.Lock()
        self._db: "sqlite3.Connection | None" = None

    # -- learning them --------------------------------------------------------

    def learn(self, results) -> None:
        """The cases of a list of Scholar's: a search's, or of those citing a
        case."""
        self._keep((result.url, result.title, result.source,
                    google_scholar._byline_year(result.source))
                   for result in results)

    def learn_page(self, html: str) -> None:
        """The cases an opinion of Scholar's links to, where it names them
        and gives their citations in full."""
        links = ((href, re.sub(r"\s+", " ", _html.unescape(
            re.sub(r"<[^>]+>", "", words))))
            for href, words in _LINK_RE.findall(html))
        self._keep((href, caption_in_link(words), words,
                    google_scholar._byline_year(words.rpartition("(")[2]))
                   for href, words in links if not _PINNED_RE.search(words))

    def learn_saved(self, path) -> None:
        """The cases linked to in the opinions saved before any numbers were
        kept, in the file at *path* (opinion_db), once."""
        if self._do(lambda db: db.execute("PRAGMA user_version")
                    .fetchone()) != (0,):
            return
        try:
            with open(path, "rb") as saved:
                for line in saved:
                    try:
                        page = record_html(json.loads(line))
                    except (ValueError, AttributeError):
                        continue
                    self.learn_page(page)
                    time.sleep(0.005)       # there may be thousands
        except OSError as exc:
            print(f"[scholar-numbers] {exc}")
            return
        self._do(lambda db: db.execute("PRAGMA user_version = 1"))

    def _keep(self, cases) -> None:
        rows = []
        for url, name, cited, year in cases:
            number = scholar_id_from_url(url or "") or ""
            if number.isdigit() and name and "about=" not in url:
                rows += [(" ".join(cite), number, name, year)
                         for cite in google_scholar._cite_keys(cited)]
        if rows:
            self._do(lambda db: self._put(db, rows))

    def _put(self, db, rows: list) -> None:
        db.executemany("DELETE FROM cases WHERE cite = ? AND number = ?",
                       [row[:2] for row in rows])
        db.executemany("INSERT INTO cases VALUES (?, ?, ?, ?)",
                       rows)
        # They are numbered as they come, so that the first are the oldest.
        db.execute("DELETE FROM cases WHERE rowid <= (SELECT rowid FROM cases "
                   "ORDER BY rowid DESC LIMIT 1 OFFSET ?)", (self._most,))

    # -- asking for them ------------------------------------------------------

    def bearing(self, citation: str) -> list:
        """The cases known to be at *citation*, as a search would list
        them."""
        found: dict = {}
        for cite in google_scholar._cite_keys(citation):
            for number, name, year in self._do(lambda db: db.execute(
                    "SELECT number, name, year FROM cases WHERE cite = ? "
                    "ORDER BY rowid DESC", (" ".join(cite),)).fetchall()) or ():
                found.setdefault(number, google_scholar.ScholarResult(
                    title=name, source=f"{citation} - {year}",
                    url=f"{google_scholar.SCHOLAR_BASE}/scholar_case?case="
                        f"{number}"))
        return list(found.values())

    def ids(self, name: str, cites: list) -> list:
        """The numbers of the case called *name* at *cites*."""
        return list(dict.fromkeys(
            scholar_id_from_url(case.url) for cite in cites[:3]
            for case in self.bearing(cite)
            if name and name_match_score(name, case.title) >= NAME_MATCH_MIN))

    def forget(self, url: str) -> None:
        """Scholar has no such case any more."""
        number = scholar_id_from_url(url)
        self._do(lambda db: db.execute(
            "DELETE FROM cases WHERE number = ?", (number,)))

    # -- the file -------------------------------------------------------------

    def close(self) -> None:
        with self._lock:
            if self._db is not None:
                self._db.close()
                self._db = None

    def _opened(self) -> sqlite3.Connection:
        self._path.parent.mkdir(parents=True, exist_ok=True)
        db = sqlite3.connect(self._path, timeout=5, check_same_thread=False)
        with db:
            db.execute("CREATE TABLE IF NOT EXISTS cases (cite TEXT, "
                       "number TEXT, name TEXT, year TEXT)")
            db.execute("CREATE INDEX IF NOT EXISTS by_cite ON cases (cite)")
        return db

    def _do(self, what):
        with self._lock:
            try:
                if self._db is None:
                    self._db = self._opened()
                with self._db:
                    return what(self._db)
            except (OSError, sqlite3.Error) as exc:
                print(f"[scholar-numbers] {exc}")
                return None
