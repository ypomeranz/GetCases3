"""Stand-ins the Spotlight tests run :mod:`spotlight_rows` and
:mod:`spotlight_search` against, for tests only: a view that keeps its rows as
plain dicts, a main window whose ``after`` calls wait to be run, and enough of
the app for a search to be made for it."""

from __future__ import annotations

import threading
from types import SimpleNamespace

import spotlight_search
from google_scholar import ScholarResult
from spotlight_rows import SpotlightRows


class FakeRoot:
    """``after`` calls, kept until :meth:`run`: those put off by a real wait
    only when that wait is passed."""

    def __init__(self):
        self.calls = []

    def after(self, ms, fn, *args):
        self.calls.append((ms, fn, args))

    def run(self, ms=0):
        while True:
            due = next((c for c in self.calls if c[0] <= ms), None)
            if due is None:
                return
            self.calls.remove(due)
            due[1](*due[2])


class FakeView:
    """What SpotlightRows asks of a ResultsView."""

    def __init__(self):
        self.rows = []
        self.status = ""

    def exists(self):
        return True

    def add(self, court, color, name, detail, *, snippet="", year=""):
        row = {"court": court, "name": name, "detail": detail,
               "snippet": snippet, "year": year}
        self.rows.append(row)
        return row

    def update(self, row, **changes):
        changes.pop("color", None)
        row.update(changes)

    def set_status(self, text):
        self.status = text

    def names(self):
        return [row["name"] for row in self.rows]


def make_rows(kind="name", *, is_citation=False, searches=4, client=None):
    """A SpotlightRows on a FakeView, waiting for *searches* searches; its
    ``view`` and ``root`` are attributes for a test to read."""
    root, view = FakeRoot(), FakeView()
    rows = SpotlightRows(
        root, view, kind=kind, is_citation=is_citation,
        searching="Searching…", current=lambda: True, client=client,
        opener=lambda result, cite: ("scholar", result.url, cite))
    rows.expect(searches)
    rows.view, rows.root = view, root
    return rows


def scholar_page(n):
    """*n* results as a page of Google Scholar's lists them, each a case of
    its own."""
    return [ScholarResult(title=f"Case Number{i} v. Party{i}",
                          url=f"https://scholar.google.com/scholar_case?case={i}",
                          source=f"{400 + i} U.S. {i + 1} - Supreme Court, "
                                 f"{1950 + i}")
            for i in range(1, n + 1)]


class FakeScholar:
    """A Scholar fetcher answering every search with *page*."""

    def __init__(self, page=(), suggestion=""):
        self.page = list(page)
        self.suggestion = suggestion
        self.asked = []

    def search_cases(self, query, limit=10, citations=False):
        self.asked.append((query, citations))
        return list(self.page)

    def last_suggestion(self):
        return self.suggestion


def make_search(query, *, scholar=None, client=None, saved=None):
    """A SpotlightSearch for *query*, its rows on a FakeView and none of its
    sources asked yet: a test calls the ``_ask_…`` it is about, then
    ``root.run()``."""
    root = FakeRoot()
    app = SimpleNamespace(
        root=root,
        _token_var=SimpleNamespace(get=lambda: "token" if client else ""),
        _status_var=SimpleNamespace(set=lambda text: None),
        _get_client=lambda: client,
        _get_scholar=lambda: scholar,
        _get_opinion_db=lambda wait=True: saved,
        _scholar_result_opener=lambda result, cite: ("scholar", result.url),
        _case_law_citation_opener=lambda cite, facts, year="": (
            "caselaw", cite),
        _spotlight_snippet_cache={},
        _spotlight_snippet_lock=threading.Lock())
    search = spotlight_search.SpotlightSearch(
        app, query, lambda: True, has_scholar=scholar is not None)
    search._rows = SpotlightRows(
        root, FakeView(), kind=search._kind,
        is_citation=bool(search._typed_cite), searching="Searching…",
        current=lambda: True, client=search._client,
        opener=app._scholar_result_opener)
    search._rows.expect(4)
    search.view, search.root = search._rows._view, root
    return search
