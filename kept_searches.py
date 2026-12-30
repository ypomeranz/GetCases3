"""What Google Scholar and CourtListener said of the cases around one — those
citing it, those that say it was overruled, its appeal — kept for a week.

Such a list grows, so it is kept a while and no longer, and whoever shows it
says what day it is of, and can ask for it anew.  Each is a search or two that
would count against what the two sites allow, each time the case is opened.
"""

from __future__ import annotations

import json
import time
from dataclasses import asdict
from typing import Callable

import kept_files

_DAY_S = 86400.0
#: How long an answer is kept, and that there is nothing: there may be
#: tomorrow.
_KEPT_S, _NONE_KEPT_S = 7 * _DAY_S, _DAY_S


class KeptSearches:
    """The sites' answers about one case, from here where they are kept.
    *anew* takes none from before now."""

    def __init__(self, anew: bool = False) -> None:
        self._from = time.time() if anew else 0.0
        #: When the oldest of what has been answered was asked.
        self.since = time.time()

    def answer(self, asked: list, ask: Callable, some: Callable):
        """What ``ask()`` says to *asked*, as JSON has it; ``some(answer)`` is
        whether there is anything in it.  What it raises is not kept."""
        key = json.dumps(asked, sort_keys=True)
        kept = kept_files.kept("citing", key)
        if kept is not None:
            at, said = kept["kept_at"], kept["said"]
            if (at >= self._from and time.time() - at
                    < (_KEPT_S if some(said) else _NONE_KEPT_S)):
                self.since = min(self.since, at)
                return said
        said = ask()
        kept_files.keep("citing", key, {"said": said})
        return said

    @property
    def old(self) -> bool:
        return time.time() - self.since > _KEPT_S

    def day(self) -> str:
        """The day it is all as of, "December 23"; "" for today."""
        then, now = time.localtime(self.since), time.localtime()
        return ("" if then[:3] == now[:3]
                else f"{time.strftime('%B', then)} {then.tm_mday}")


class KeptScholar:
    """The Google Scholar fetcher, as CitingLookup and treatment_search ask
    it, answering from *kept* where that can."""

    def __init__(self, fetcher, kept: KeptSearches) -> None:
        self._fetcher, self._kept = fetcher, kept

    def citing_page(self, cites_id: str, *, quiet: bool = False, **options):
        import google_scholar       # which needs a library of its own
        url = google_scholar.citing_url(cites_id, **options)

        def ask() -> dict:
            # Its own copy, held as long as the app is open, may be older.
            self._fetcher.forget_citing_page(url)
            return asdict(self._fetcher.citing_page(
                cites_id, quiet=quiet, **options))

        if url is None:                 # no court it was asked for is there
            return self._fetcher.citing_page(cites_id, quiet=quiet, **options)
        said = self._kept.answer(["scholar", url], ask,
                                 lambda page: page["results"])
        return google_scholar.CitingPage(**{**said, "results": [
            google_scholar.CitingResult(**case) for case in said["results"]]})

    def find_citing_id(self, *of) -> str:
        return self._kept.answer(
            ["scholar id", *of], lambda: self._fetcher.find_citing_id(*of),
            bool)


class KeptCourtListener:
    """CourtListener's client, its searches answered from *kept* where that
    can (the rest it keeps itself: see kept_answers)."""

    def __init__(self, client, kept: KeptSearches) -> None:
        self._client, self._kept = client, kept

    def __getattr__(self, name: str):
        return getattr(self._client, name)

    def _ask(self, what: str, *asked, **options) -> dict:
        return self._kept.answer(
            ["courtlistener", what, asked, options],
            lambda: getattr(self._client, what)(*asked, **options),
            lambda said: said.get("results"))

    def search(self, query: str, **options) -> dict:
        return self._ask("search", query, **options)

    def list_dockets(self, **options) -> dict:
        return self._ask("list_dockets", **options)

    def list_clusters(self, **options) -> dict:
        return self._ask("list_clusters", **options)
