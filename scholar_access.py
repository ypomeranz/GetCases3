"""Google Scholar, as the whole app shares it: one fetcher, made when it is
first wanted, and the browser it goes through started ahead of time.

Scholar's pages are read with ``beautifulsoup4``.  The app runs without it,
and then there is no fetcher (:data:`AVAILABLE`).
"""

from __future__ import annotations

import threading
import time
from tkinter import messagebox

import app_settings
import scholar_window
from app_settings import load_config, save_config
from case_matching import NAME_MATCH_MIN, name_match_score
from scholar_cases import new_scholar_request

try:
    from google_scholar import SCHOLAR_ROUTES, GoogleScholarFetcher
    from scholar_numbers import ScholarNumbers
    AVAILABLE = True
except ImportError:
    AVAILABLE = False

#: The least time between two starts of its browser, in seconds: one left
#: idle for longer has closed its connections.
WARM_EVERY_S = 60.0
#: How many citations its numbers are kept for: some 5 MB.
NUMBERS_KEPT = 50_000


class ScholarAccess:
    """The app's way to Google Scholar.  *opinions* is its database of saved
    opinions (:class:`opinion_store.OpinionStore`), which answers a search
    that Scholar blocks."""

    def __init__(self, opinions) -> None:
        self._opinions = opinions
        self._fetcher: "GoogleScholarFetcher | None" = None
        #: Its numbers for the cases it has shown (see scholar_numbers).
        self._numbers = (ScholarNumbers(most=NUMBERS_KEPT) if AVAILABLE
                         else None)
        self._making = threading.Lock()
        self._warmed_at = float("-inf")
        #: Called, on any thread, when Google is first found to be blocking
        #: this network (GoogleScholarFetcher.on_blocked).
        self.on_blocked = None
        #: Whether the browser that comes with the app can run here.
        self.builtin_available = scholar_window.available()

    def fetcher(self, explain: bool = False):
        """What fetches its pages, or None without its library — said in a
        box to *explain* why what the reader asked for does not happen."""
        if not AVAILABLE:
            if explain:
                messagebox.showerror(
                    "Missing Dependency",
                    "Google Scholar fetching requires beautifulsoup4.\n\n"
                    "Install it with:\n    pip install beautifulsoup4")
            return None
        db = self._opinions.get(wait=False)
        with self._making:
            if self._fetcher is None:
                # A blocked search ranks the saved opinions by the same
                # matcher of names as search results are ranked by.
                self._fetcher = GoogleScholarFetcher(
                    db=db, name_scorer=name_match_score,
                    name_min=NAME_MATCH_MIN, routes=self.routes())
                self._fetcher.on_blocked = self.on_blocked
                self._fetcher.numbers = self._numbers
            elif db is not None:
                self._fetcher.set_opinion_db(db)
        return self._fetcher

    def opinions_opened(self, db) -> None:
        """The saved opinions have been read: a fetcher already made is given
        them.  The cases they link to are learned, the first time, on the
        thread this runs on."""
        if self._fetcher is not None:
            try:
                self._fetcher.set_opinion_db(db)
            except Exception as exc:
                print("[db] attaching opinion database to Scholar failed: "
                      f"{exc}")
        if self._numbers is not None:
            self._numbers.learn_saved(db.jsonl_path)

    def new_request(self) -> None:
        """The reader has asked for something: see
        :func:`scholar_cases.new_scholar_request`."""
        new_scholar_request(self._fetcher)

    def block(self):
        """How Google is blocking this network
        (:class:`google_scholar.NetworkBlock`), or None when it is not."""
        return self._fetcher.block() if self._fetcher is not None else None

    def try_again(self) -> None:
        """End the wait before Google Scholar is asked again."""
        if self._fetcher is not None:
            self._fetcher.try_again()

    def close(self) -> None:
        if self._fetcher is not None:
            self._fetcher.close()

    # -- the browsers it is fetched through -----------------------------------

    def routes(self) -> tuple:
        """Those turned on, in the reader's order; the built-in one only
        where it can run."""
        order, off = app_settings.load_routes("scholar", SCHOLAR_ROUTES)
        return tuple(r for r in order if r not in off and (
            r != "builtin" or self.builtin_available))

    def routes_changed(self) -> tuple:
        """The browsers were chosen anew.  Returns those there are to be."""
        routes = self.routes()
        with self._making:
            if self._fetcher is not None:
                self._fetcher.routes = routes
        return routes

    # -- ahead of time --------------------------------------------------------

    def warm(self) -> None:
        """Start its browser in the background, once a minute at most."""
        now = time.monotonic()
        if not AVAILABLE or now - self._warmed_at < WARM_EVERY_S:
            return
        self._warmed_at = now
        self._ahead(lambda fetcher: fetcher.warm_browser(),
                    "browser warm-up unavailable")

    def at_startup(self) -> None:
        """As the app starts: search Google Scholar once, in the background,
        to find a browser that gets its pages, so the reader's first search
        goes straight to that browser, already started
        (GoogleScholarFetcher.find_route).  With Settings ▸ Warm Up Google
        Scholar at Startup turned off, only the first browser is prepared."""
        if not AVAILABLE:
            return
        if not searches_at_startup():
            self.warm()
            return
        # The search starts the browser itself: no other warm-up meanwhile.
        self._warmed_at = time.monotonic()
        self._ahead(lambda fetcher: fetcher.find_route(),
                    "startup search failed")

    def _ahead(self, do, failed: str) -> None:
        def run() -> None:
            try:
                do(self.fetcher())
            except Exception as exc:
                print(f"[scholar] {failed}: {exc}")

        threading.Thread(target=run, name="scholar-warmup",
                         daemon=True).start()


def searches_at_startup() -> bool:
    """Settings ▸ Warm Up Google Scholar at Startup, on unless turned off."""
    return load_config().get("scholar_startup_search") is not False


def search_at_startup(on: bool) -> None:
    config = load_config()
    config["scholar_startup_search"] = bool(on)
    save_config(config)
