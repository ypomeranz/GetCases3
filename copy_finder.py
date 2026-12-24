"""Finding the other copies of an opinion a reader is open on.

A reader may open on CourtListener's text, or static.case.law's, because
Google Scholar was slow, or its first answer was another case.  Its copy is
then looked for behind the text on screen, and handed over if it comes.
Someone reading Scholar's copy can ask for CourtListener's too.
"""

from __future__ import annotations

import threading
import time
from typing import Callable, Optional

import case_search
import case_text
import scholar_cases
from cite_forms import scholar_parallel_cites
from opinion_copies import OTHER, OpinionCopy
from typed_citations import case_name_and_year

#: How long to leave Google Scholar before asking it the same thing again.
_ASK_AGAIN_S = 4.0


class CopyFinder:
    """Looks for one case's text in the background."""

    def __init__(self, app, item: dict, post: Callable) -> None:
        """*post* runs a function on the window's own thread."""
        self._app = app
        self._item = item
        self._post = post

    # -- CourtListener's --------------------------------------------------------

    def courtlistener(self, cite: str, name: str, found: Callable,
                      failed: Callable) -> bool:
        """Fetch CourtListener's copy, and call ``found(copy)`` or
        ``failed(message)``.  False if it cannot be asked."""
        client = self._app.get_client()
        if client is None:
            return False
        item = dict(self._item)

        def run() -> None:
            try:
                copy = self._read_courtlistener(client, item, cite, name)
            except Exception as exc:
                self._post(failed, str(exc))
            else:
                self._post(found, copy)

        threading.Thread(target=run, daemon=True).start()
        return True

    @staticmethod
    def _read_courtlistener(client, item: dict, cite: str,
                            name: str) -> OpinionCopy:
        if not (item.get("cluster_id") or item.get("id")):
            if not cite:
                raise RuntimeError("No citation available to locate this "
                                   "case on CourtListener.")
            item = case_search.cl_item_for_citation(client, cite, name=name)
            if not item:
                raise RuntimeError(f"No CourtListener match for {cite!r}.")
        parts, blocks, plain, _cluster = case_text.assemble_case_parts(
            client, item)
        return OpinionCopy(
            OTHER, "CourtListener", kind="courtlistener", parts=parts or [],
            blocks=blocks or [],
            plain=plain or case_text.assemble_case_text(client, item))

    # -- Google Scholar's -------------------------------------------------------

    def scholar(self, found: Callable) -> None:
        """Look for Google Scholar's copy of a case CourtListener has, and
        call ``found(url, html, note)`` if it turns up."""
        item = dict(self._item)
        if not (item.get("cluster_id") or item.get("id")):
            return
        fetcher = self._app.scholar_fetcher()
        if fetcher is None:
            return
        client = self._app.get_client()

        def run() -> None:
            try:
                result, _cl, note = scholar_cases.find_scholar_for_item(
                    client, fetcher, item, lambda _message: None)
            except Exception as exc:
                print(f"[scholar] background match search failed: {exc}")
                return
            if result:
                self._post(found, *result,
                           note or "matching Google Scholar version found")

        threading.Thread(target=run, daemon=True).start()

    def scholar_again(self, cite: str, url: str, name: str, found: Callable,
                      attempts: int = 3) -> None:
        """Go on looking for the Google Scholar page a link asked for and did
        not get: the one at *url*, or for *cite*.

        First by the case's *parallel* citations — Google Scholar often holds
        an opinion under the regional or S. Ct. reporter when the cite
        clicked (an official state reporter, an old nominative form) finds
        nothing.  ``fetch_by_citation`` only accepts a result bearing the
        cite asked for, and a parallel cite of this very cluster names
        exactly this case, so a hit is kept as the cluster's own.  Then as
        the link asked, *attempts* times more, until Scholar answers that it
        has no copy, which asking again won't change.

        *name* — the link's own caption, else this window's case — goes with
        every question: a parallel cite can open a page on which another case
        begins as well, and the name is what tells them apart."""
        fetcher = self._app.scholar_fetcher()
        if fetcher is None or not (url or cite):
            return
        client = self._app.get_client()
        item = dict(self._item)
        case_name, year = case_name_and_year(item, name)

        def by_cite(asked: str):
            return fetcher.fetch_by_citation(asked, case_name=case_name,
                                             year=year)

        def look() -> "Optional[tuple]":
            for parallel in scholar_parallel_cites(client, item, cite):
                if scholar_cases.scholar_gave_up(fetcher):
                    return None
                page = _tried(by_cite, parallel)
                if page:
                    self._keep(fetcher, item, page)
                    return (*page,
                            f"Google Scholar version found at {parallel}")
            for _ in range(attempts):
                if scholar_cases.scholar_gave_up(fetcher):
                    # Every browser failed this link: not asked again.
                    return None
                time.sleep(_ASK_AGAIN_S)
                page = _tried(fetcher.fetch_by_url, url) if url else (
                    _tried(by_cite, cite))
                if page:
                    return (*page, "matching Google Scholar version found")
                if fetcher.last_fetch_absent():
                    return None
            return None

        def run() -> None:
            # Follow-ups of the link's request: given up on, not taken
            # through every browser again, once they have all failed it.
            with scholar_cases.scholar_follow_up(fetcher):
                answer = look()
            if answer:
                self._post(found, *answer)

        threading.Thread(target=run, daemon=True).start()

    @staticmethod
    def _keep(fetcher, item: dict, page: tuple) -> None:
        """Remember *page* as this case's, for the next time it is opened."""
        cluster = item.get("cluster_id") or item.get("id")
        if cluster:
            try:
                fetcher.put_cached(f"verified:cluster:{cluster}", *page)
            except Exception as exc:
                print(f"[scholar] keeping the page failed: {exc}")


def _tried(ask: Callable, value: str):
    """What *ask* answers, or None if it fails."""
    try:
        return ask(value)
    except Exception as exc:
        print(f"[copies] asking for {value!r}: {exc}")
        return None
