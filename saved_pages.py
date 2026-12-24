"""The U.S. Reports pages of an opinion, saved with it.

Matching the Court's own scan is how a recent Supreme Court opinion acquires
U.S. Reports pages at all: Google Scholar carries it with the Supreme Court
Reporter's star pages, or with none.  That needs the scan downloaded and
matched, far too slow for a reader who has just followed a pin cite into the
case.  So the pages found are kept in the opinion database and come back with
the opinion.  The scan is still read behind it, and rewrites them if it
disagrees.
"""

from __future__ import annotations

import threading
from typing import Callable, Optional

import opinion_location
from opinion_db import scholar_id_from_url


def scholar_id_of(item: dict, url: str = "") -> str:
    """The id Google Scholar gives the opinion, by its *url* or by what the
    case's record says; "" if neither does."""
    known = str(item.get("scholar_id") or "").strip()
    return known or next(filter(None, (
        scholar_id_from_url(str(address or ""))
        for address in (url, item.get("scholar_url"), item.get("url")))), "")


class SavedPages:
    """The saved pages of the opinion a reader shows."""

    def __init__(self, app, post: Callable, *,
                 measured: Callable[[], bool], came: Callable) -> None:
        """*post* runs a function on the window's own thread.
        ``measured()`` says whether this session has matched the opinion to
        its scan, which outranks what was saved; ``came()`` hears that the
        saved pages are here."""
        self._app = app
        self._post = post
        self._measured = measured
        self._came = came
        #: The pages as a location map of the opinion's text, once here.
        self.map = None
        self._saved: Optional[dict] = None      # as the database has them
        self._asked = False

    def forget(self) -> None:
        """The opinion's text has been replaced: a map addresses the blocks
        of the text it was made for."""
        self.map = self._saved = None
        self._asked = False

    def look(self, parts: list, scholar_id: str, native_cite: str) -> None:
        """Fetch the pages of the opinion of these *parts*, whose own star
        pages are *native_cite*'s."""
        if self._asked or not (self._app and scholar_id and parts):
            return
        native = opinion_location.parse_reporter_cite(native_cite)
        if native is not None and native.reporter_key == "us":
            return      # it prints the U.S. Reports pages itself
        self._asked = True

        def run() -> None:
            try:
                db = self._app._get_opinion_db()
                saved = db and db.stored_pagination(scholar_id)
                found = saved and opinion_location.location_map_from_pagination(
                    parts, opinion_location.pagination_from_json(saved),
                    native_cite=native_cite)
            except Exception as exc:
                print(f"[pagination] loading saved pages failed: {exc}")
                return
            if found:
                self._post(self._take, found, saved)

        threading.Thread(target=run, daemon=True).start()

    def _take(self, found, saved: dict) -> None:
        if self._saved is not None or self._measured():
            return
        self.map, self._saved = found, saved
        print(f"[pagination] restored saved {found.copy_cite} pages for "
              "this opinion")
        self._came()

    def keep(self, parts: list, scholar_id: str, measured) -> None:
        """Save the pages the *measured* map gives the opinion of these
        *parts*.  Only a map good enough to pin-cite from is kept, and pages
        that have not changed are not written again: the file they are in is
        shared through git."""
        if measured is None or not (self._app and scholar_id and parts):
            return
        try:
            pages = opinion_location.pagination_to_json(
                opinion_location.pagination_from_map(parts, measured))
        except Exception as exc:
            print(f"[pagination] preparing pages to save failed: {exc}")
            return
        if pages is None or pages == self._saved:
            return
        self._saved = pages
        self.map = None     # superseded

        def run() -> None:
            try:
                db = self._app._get_opinion_db()
                if db is not None and db.save_pagination(scholar_id, pages):
                    print(f"[pagination] saved {pages.get('cite')} pages "
                          f"({len(pages.get('pages') or ())} boundaries) "
                          f"for Scholar opinion {scholar_id}")
            except Exception as exc:
                print(f"[pagination] saving pages failed: {exc}")

        threading.Thread(target=run, daemon=True).start()
