"""What a lookup needs, made ready before the reader asks: the indexes on
this machine read, and connections to the sources of cases open."""

from __future__ import annotations

import threading
import time

import appeals_index
import eng_rep
import scotus_index
import states_index
import web_session
from load_watch import in_parallel

#: Sites a lookup reaches: their connections opened while Spotlight is being
#: typed into, so the lookup does not wait on the handshakes.
HOSTS = ("https://tile.loc.gov/", "https://www.govinfo.gov/",
         "https://static.case.law/", "https://www.courtlistener.com/")
API = "https://www.courtlistener.com/api/rest/v4/"
#: One connection for each search a name sends at once (see
#: cl_name_ranked_search): asked together, each opens its own, and none of
#: the three waits on a handshake.
API_CONNECTIONS = 3
#: A connection left idle longer than this many seconds is closed.
EVERY_S = 60.0


class WarmUp:
    """The getting ready of *app*, each part of it once, or once a minute."""

    def __init__(self, app) -> None:
        self._app = app
        self._connected_at = float("-inf")
        self._names_read = False

    def for_lookup(self) -> None:
        """Spotlight is open: whatever is typed there can start at once."""
        self.connect()
        self.read_names()

    def connect(self) -> None:
        """Open connections to the sources, in the background, once a minute
        at most."""
        now = time.monotonic()
        if now - self._connected_at < EVERY_S:
            return
        self._connected_at = now
        self._app.scholar.warm()
        # CourtListener's API is asked through a session of its own (found
        # here: the token lives in a Tk variable).
        try:
            client = (self._app.get_client()
                      if self._app._token_var.get().strip() else None)
        except Exception as exc:
            print(f"[warm-up] CourtListener's client: {exc}")
            client = None
        asked = [(web_session.anon_session, host) for host in HOSTS]
        api = getattr(client, "_session", None)
        if api is not None:
            asked += [(api, API)] * API_CONNECTIONS
        _in_background(lambda: in_parallel(
            *(lambda s=session, u=url: _open_connection(s, u)
              for session, url in asked)))

    def read_names(self) -> None:
        """Have the indexes of cases on this machine read by the time a case
        is typed: the Supreme Court's, with those the Court's own table of
        the Term has added, the courts of appeals', and the English Reports', whose names took over a
        second of the first search."""
        if not self._names_read:
            self._names_read = True
            _in_background(_read_name_indexes)


def read_citation_indexes() -> None:
    """Read, in the background, the English Reports' nominate index, which
    every citation typed into Spotlight is checked against, and the Census
    names every opinion's caption is read against (see
    name_persons_by_surname), which the first case opened would otherwise
    read on the Tk thread."""
    _in_background(_read_citation_indexes)


def _in_background(run) -> None:
    threading.Thread(target=run, daemon=True).start()


def _open_connection(session, url: str) -> None:
    try:
        session.head(url, timeout=5, allow_redirects=False)
    except Exception:
        pass                        # only a connection lost


def _read_name_indexes() -> None:
    import scotus_recent
    try:
        scotus_index.index()
        eng_rep.search_by_name("warm")
        appeals_index.index()
        states_index.index()
        term = scotus_recent.current_term()
        for t in (term - 1, term):
            scotus_index.add_recent(scotus_recent.fetch_term_opinions(t))
    except Exception as exc:
        print(f"[scotus-index] recent cases not added: {exc}")


def _read_citation_indexes() -> None:
    try:
        eng_rep.iter_nominate_cites("1 Ex. 1")
    except Exception as exc:
        print(f"[spotlight] warming the English Reports index failed: {exc}")
    try:
        from bluebook_names import _census_names
        _census_names()
    except Exception as exc:
        print(f"[case text] warming the Census names failed: {exc}")
