"""
CourtListener API Interface
===========================
Python client for the Free Law Project's CourtListener REST API v4.
Provides access to US court case reports, opinions, dockets, and more.

API Documentation: https://www.courtlistener.com/help/api/rest/
Obtain a token at: https://www.courtlistener.com/sign-in/

Usage:
    from courtlistener import CourtListenerClient

    client = CourtListenerClient(api_token="your-token-here")

    # Search for cases
    results = client.search("Roe v Wade", type="o")

    # Get a specific opinion cluster by ID
    cluster = client.get_cluster(94508)
"""

from __future__ import annotations

import json
import queue
import re
import threading
import time
from collections import OrderedDict
from contextlib import contextmanager
from typing import Any, Optional
from urllib.parse import urlencode, urljoin, urlsplit

import case_law_reprints
from kept_answers import KeptAnswers

try:
    import requests
    from requests import Response, Session
    from requests.adapters import HTTPAdapter
except ImportError as exc:
    raise ImportError(
        "The 'requests' package is required. Install it with: pip install requests"
    ) from exc


BASE_URL = "https://www.courtlistener.com/api/rest/v4/"

#: What the text of a case is made of, and where its opinions' files are: one
#: request for whoever wants the one or the other.
OPINION_TEXT_FIELDS = (
    "ordering_key,type,author_str,per_curiam,html_with_citations,html,"
    "plain_text,download_url,local_path")
#: What the app ever wants of a docket's own record.
_DOCKET_FIELDS = ("court_id", "docket_number", "docket_number_core")

#: Seconds after a CourtListener API request was sent at which, still
#: unanswered, a copy of it goes out.  Its server answers most requests in
#: under a second and some only after 9–70 s — with a token or without, and
#: from other networks too (measured December 2026) — and a copy is nearly
#: always answered at once.  The first is not given up: a request slow every
#: time still gets its answer, and whichever is answered first is taken.
_RESEND_AFTER_S = (4.0, 12.0)


def _may_send_twice(request) -> bool:
    """A request that changes nothing, and that a copy may get answered: a
    GET, or a citation lookup (a POST only for the length of its text) — but
    not a search.  A search is slow because it is being worked out, not by
    chance: a copy is no sooner answered and only adds to the work (December
    2026: searches CourtListener had not answered before went unanswered for
    two minutes, every copy, while its other answers came in half a
    second)."""
    path = urlsplit(request.url or "").path
    if path.endswith("/search/"):
        return False
    if request.method == "GET":
        return True
    return request.method == "POST" and path.endswith("/citation-lookup/")


class _ResendWhenSlowAdapter(HTTPAdapter):
    """Sends a CourtListener API request that changes nothing again when it
    has had no answer (see _RESEND_AFTER_S), and takes the first answer."""

    resend_after: "tuple[float, ...]" = _RESEND_AFTER_S

    def send(self, request, **kwargs):
        if not self.resend_after or not _may_send_twice(request):
            return super().send(request, **kwargs)
        answers: "queue.SimpleQueue" = queue.SimpleQueue()
        lock = threading.Lock()
        taken = [False]
        start = time.monotonic()

        def attempt(n: int) -> None:
            try:
                resp = HTTPAdapter.send(self, request.copy(), **kwargs)
            except BaseException as exc:
                answers.put((n, None, exc))
                return
            with lock:
                late, taken[0] = taken[0], True
            if late:
                resp.close()            # another copy was answered first
            else:
                answers.put((n, resp, None))

        sent = failed = 0
        first_exc: "BaseException | None" = None

        def send_copy() -> None:
            nonlocal sent
            sent += 1
            threading.Thread(target=attempt, args=(sent,), daemon=True,
                             name="courtlistener-request").start()

        send_copy()
        resend_at = [start + s for s in self.resend_after]
        path = urlsplit(request.url or "").path
        while True:
            wait = (max(0.0, resend_at[0] - time.monotonic())
                    if resend_at else None)
            try:
                n, resp, exc = answers.get(timeout=wait)
            except queue.Empty:
                resend_at.pop(0)
                print(f"[courtlistener] no answer in "
                      f"{time.monotonic() - start:.0f} s; asked again: {path}")
                send_copy()
                continue
            if resp is not None:
                if n > 1:
                    print(f"[courtlistener] copy {n} answered at "
                          f"{time.monotonic() - start:.1f} s: {path}")
                return resp
            failed += 1
            first_exc = first_exc or exc
            if failed == sent:
                # Nothing still in flight: fail as the one request would
                # have — at once, when the connection itself failed.
                raise first_exc


def _mount_resend(session) -> None:
    """Have *session* send a slow CourtListener API request again."""
    adapter = _ResendWhenSlowAdapter()
    for prefix in ("https://www.courtlistener.com/api/",
                   "https://courtlistener.com/api/"):
        session.mount(prefix, adapter)


def api_session() -> Session:
    """A session for CourtListener's API, sending a slow request again."""
    s = Session()
    _mount_resend(s)
    return s

#: A search's citation field: ``citation:(18 Wend. 79)``.
_CITATION_FIELD_RE = re.compile(r"(\bcitation:\()([^)]*)\)", re.IGNORECASE)

# Mapping of human-readable search type names to CourtListener type codes
SEARCH_TYPES = {
    "opinions": "o",
    "oral_arguments": "oa",
    "people": "p",
    "recap": "r",
    "recap_document": "rd",
}

# Common court IDs for convenience
COURTS = {
    "scotus": "scotus",               # Supreme Court of the United States
    "ca1": "ca1",                     # 1st Circuit Court of Appeals
    "ca2": "ca2",                     # 2nd Circuit Court of Appeals
    "ca3": "ca3",                     # 3rd Circuit Court of Appeals
    "ca4": "ca4",                     # 4th Circuit Court of Appeals
    "ca5": "ca5",                     # 5th Circuit Court of Appeals
    "ca6": "ca6",                     # 6th Circuit Court of Appeals
    "ca7": "ca7",                     # 7th Circuit Court of Appeals
    "ca8": "ca8",                     # 8th Circuit Court of Appeals
    "ca9": "ca9",                     # 9th Circuit Court of Appeals
    "ca10": "ca10",                   # 10th Circuit Court of Appeals
    "ca11": "ca11",                   # 11th Circuit Court of Appeals
    "cadc": "cadc",                   # D.C. Circuit Court of Appeals
    "cafc": "cafc",                   # Federal Circuit Court of Appeals
}


class CourtListenerError(Exception):
    """Raised when the CourtListener API returns an error."""

    def __init__(self, status_code: int, message: str) -> None:
        self.status_code = status_code
        super().__init__(f"HTTP {status_code}: {message}")


class RateLimitedError(CourtListenerError):
    """CourtListener will answer no more for now.  By default an account may
    ask 5 times a minute, 50 an hour and 125 a day; Free Law Project members,
    and accounts in use before May 2026, more often."""

    def __init__(self, wait_s: float) -> None:
        self.wait_s = max(1, round(wait_s))
        minutes = round(self.wait_s / 60)
        wait = (f"{self.wait_s} seconds" if self.wait_s < 90
                else f"{minutes} minutes" if minutes < 90
                else f"{round(minutes / 60)} hours")
        #: The same, short enough for a status line.
        self.notice = f"CourtListener limit reached; try in {wait}"
        super().__init__(429, "CourtListener's limit on how often your "
                              f"account may ask is reached; try in {wait}.")


#: How long an answer is kept, and how many.  CourtListener itself serves a
#: search's answer again for ten minutes.
_CACHE_FOR_S = 600.0
_CACHE_ANSWERS = 128
#: The longest answer kept, and the most of them all together: a case's whole
#: text is asked for once, and a long one's is two million characters.
_CACHE_MAX_CHARS = 5_000_000
_CACHE_TOTAL_CHARS = 30_000_000
#: The longest a request over the limit waits to be sent again.
_SHORT_PAUSE_S = 5.0
#: What its server answers when it is overloaded or being restarted, and how
#: long to wait before asking once more.
_OVERLOADED = (502, 503, 504)
_OVERLOADED_PAUSE_S = 1.0


def _retry_after(response: Response) -> float:
    """The seconds a 429 says to wait, a minute when it does not say."""
    try:
        return max(1.0, float(response.headers.get("Retry-After") or 60))
    except (TypeError, ValueError):
        return 60.0


class _AnswerCache:
    """The last answers, by request, for _CACHE_FOR_S.  Text rather than what
    it is read into, which callers are free to change."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._held: "OrderedDict[tuple, tuple[float, str]]" = OrderedDict()

    def get(self, key: tuple) -> "str | None":
        with self._lock:
            at, text = self._held.get(key, (0.0, None))
            if text is None:
                return None
            if time.monotonic() - at > _CACHE_FOR_S:
                del self._held[key]
                return None
            self._held.move_to_end(key)
            return text

    def put(self, key: tuple, text: str) -> None:
        if len(text) > _CACHE_MAX_CHARS:
            return
        with self._lock:
            self._held[key] = (time.monotonic(), text)
            self._held.move_to_end(key)
            while (len(self._held) > _CACHE_ANSWERS
                   or sum(len(kept) for _at, kept in self._held.values())
                   > _CACHE_TOTAL_CHARS):
                self._held.popitem(last=False)


class _OneAtATime:
    """Holds up a thread asking what another is asking already."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._locks: "dict[tuple, list]" = {}   # each with how many want it

    @contextmanager
    def of(self, key: tuple):
        with self._lock:
            held = self._locks.setdefault(key, [threading.Lock(), 0])
            held[1] += 1
        try:
            with held[0]:
                yield
        finally:
            with self._lock:
                held[1] -= 1
                if not held[1]:
                    del self._locks[key]


class CourtListenerClient:
    """
    Client for the CourtListener REST API v4.

    Parameters
    ----------
    api_token:
        Your CourtListener API token. Obtain one at
        https://www.courtlistener.com/sign-in/
    timeout:
        Request timeout in seconds (default: 30).
    """

    def __init__(self, api_token: str, timeout: int = 30,
                 kept: "Optional[KeptAnswers]" = None) -> None:
        self._session = api_session()
        self._session.headers.update({"Authorization": f"Token {api_token}"})
        self._timeout = timeout
        self._cache = _AnswerCache()
        self._asking = _OneAtATime()
        self._kept = kept
        self._limited_until = 0.0       # time.monotonic(), after a 429
        self._trouble = ""              # with the last request

    def notice(self) -> str:
        """What to tell the reader where CourtListener's answers are missing —
        the account may not ask for a while, or the last request failed — or
        ""."""
        wait = self.wait_s()
        return (RateLimitedError(wait).notice if wait > _SHORT_PAUSE_S
                else self._trouble)

    def wait_s(self) -> float:
        """The seconds till the account may ask again; 0 when it may now."""
        return max(0.0, self._limited_until - time.monotonic())

    # ------------------------------------------------------------------
    # Internal helpers
    # ------------------------------------------------------------------

    def _held(self, key: tuple) -> "str | None":
        """The answer to a request, if it is in hand."""
        held = self._cache.get(key)
        if held is None and self._kept is not None:
            held = self._kept.get(*key)
            if held is not None:
                self._cache.put(key, held)
        return held

    def _get(self, endpoint: str, params: dict[str, Any] | None = None) -> dict:
        """Perform a GET request and return parsed JSON — its citations of a
        volume CourtListener files by a reprint's pages put by the
        original's (see :func:`case_law_reprints.read`)."""
        return self._get_url(urljoin(BASE_URL, endpoint.lstrip("/")), params)

    def _get_url(self, url: str, params: dict[str, Any] | None = None) -> dict:
        """Perform a GET request against an absolute URL (for pagination).
        What is asked of a docket is asked for together (_DOCKET_FIELDS)."""
        if (re.search(r"/dockets/\d+/$", url) and list(params or ()) == ["fields"]
                and set(params["fields"].split(",")) <= set(_DOCKET_FIELDS)):
            params = {"fields": ",".join(_DOCKET_FIELDS)}
        return case_law_reprints.read(json.loads(
            self._request("GET", url, params=params)))

    def _request(self, method: str, url: str, **kwargs: Any) -> str:
        """The body of the answer to a request that changes nothing, asked of
        CourtListener once in _CACHE_FOR_S however often the app wants it,
        and one record's not again for days (see kept_answers):
        opening a case reads its cluster from several places, and every
        request counts against the reader's allowance.

        Over that allowance, a request waits out a pause of a few seconds and
        is sent again; a longer one is an error that says how long, and until
        it is over nothing more is sent."""
        key = (method, url, json.dumps(kwargs, sort_keys=True, default=str))
        with self._asking.of(key):      # another thread's answer will do
            return self._answer(key, method, url, **kwargs)

    def _answer(self, key: tuple, method: str, url: str, **kwargs: Any) -> str:
        held = self._held(key)
        if held is not None:
            return held
        for attempt in range(2):
            wait = self._limited_until - time.monotonic()
            if wait > _SHORT_PAUSE_S:
                raise RateLimitedError(wait)
            if wait > 0:
                time.sleep(wait)
            send = (self._session.post if method == "POST"
                    else self._session.get)
            try:
                response: Response = send(url, timeout=self._timeout,
                                          **kwargs)
            except requests.RequestException:
                self._trouble = "CourtListener did not answer"
                raise
            self._trouble = (
                "CourtListener refused the API token"
                if response.status_code in (401, 403)
                else "CourtListener did not answer"
                if response.status_code >= 500 else "")
            if response.status_code == 429:
                self._limited_until = (time.monotonic()
                                       + _retry_after(response))
            elif response.status_code in _OVERLOADED and not attempt:
                time.sleep(_OVERLOADED_PAUSE_S)
            else:
                break
        self._raise_for_status(response)
        self._cache.put(key, response.text)
        if self._kept is not None:
            self._kept.put(*key, response.text)
        if url.endswith("/citation-lookup/"):
            self._hold_clusters(response.text)
        return response.text

    @staticmethod
    def _raise_for_status(response: Response) -> None:
        if response.ok:
            return
        if response.status_code == 429:
            raise RateLimitedError(_retry_after(response))
        try:
            detail = response.json().get("detail", response.text)
        except Exception:
            # A page for a browser, when the server itself is in trouble.
            detail = ("CourtListener's server is not answering just now"
                      if response.status_code >= 500 else response.text[:300])
        raise CourtListenerError(response.status_code, detail)

    @staticmethod
    def _clean_params(params: dict) -> dict:
        """Remove None values from a params dict."""
        return {k: v for k, v in params.items() if v is not None}

    # ------------------------------------------------------------------
    # Search API  (/api/rest/v4/search/)
    # ------------------------------------------------------------------

    def search(
        self,
        query: str,
        *,
        type: str = "o",
        court: str | None = None,
        date_filed_min: str | None = None,
        date_filed_max: str | None = None,
        highlight: bool = False,
        cursor: str | None = None,
        page_size: int = 20,
        semantic: bool = False,
        extra: dict[str, Any] | None = None,
    ) -> dict:
        """
        Full-text search across CourtListener's database.

        Parameters
        ----------
        query:
            Search query string.
        type:
            Result type. One of ``"o"`` (opinions, default), ``"oa"``
            (oral arguments), ``"p"`` (people/judges), ``"r"`` (RECAP
            dockets), ``"rd"`` (RECAP documents). You may also pass
            human-readable names: ``"opinions"``, ``"oral_arguments"``,
            ``"people"``, ``"recap"``, ``"recap_document"``.
        court:
            Limit results to a specific court ID (e.g. ``"scotus"``).
        date_filed_min:
            Earliest filing date in ISO-8601 format (``"YYYY-MM-DD"``).
        date_filed_max:
            Latest filing date in ISO-8601 format (``"YYYY-MM-DD"``).
        highlight:
            If ``True``, include highlighted snippets in results.
        cursor:
            Cursor string for pagination (from a previous response).
        page_size:
            Number of results per page (default: 20, max: 20 for search).
        semantic:
            Find opinions by what the query means, not by its words: for a
            question or a set of facts.  Case law only, and no use for a
            case's name.  Opinions with the words in quotation marks, as
            they stand, come first.
        extra:
            Any additional query parameters to pass through verbatim.

        Returns
        -------
        dict
            API response with ``results``, ``count``, ``next``, and
            ``previous`` keys.
        """
        resolved_type = SEARCH_TYPES.get(type, type)
        # A citation field asked for a reprinted volume's original page is
        # asked as CourtListener files it (see case_law_reprints.asked); the
        # opinions' own words, which cite the original's pages, are not.
        query = _CITATION_FIELD_RE.sub(
            lambda m: m.group(1) + case_law_reprints.asked(m.group(2)) + ")",
            query)
        params: dict[str, Any] = {
            "q": query,
            "type": resolved_type,
            "highlight": "on" if highlight else None,
            "cursor": cursor,
            "page_size": page_size,
            "court": court,
            "filed_after": date_filed_min,
            "filed_before": date_filed_max,
            "semantic": "true" if semantic else None,
        }
        if extra:
            params.update(extra)
        return self._get("search/", self._clean_params(params))

    # ------------------------------------------------------------------
    # The account's allowance  (/api/rest/v4/api-usage/)
    # ------------------------------------------------------------------

    def api_usage(self) -> dict:
        """What the account may ask and has asked: ``current_usage``, a row
        for each limit; ``historical_usage``, the requests of each of the
        last days; and ``membership``.  Asking counts against a limit of its
        own, and works while the others are used up — so this passes by the
        wait after a 429, and is never answered from the cache."""
        response = self._session.get(
            urljoin(BASE_URL, "api-usage/"), timeout=self._timeout)
        self._raise_for_status(response)
        return response.json()

    def lookup_citation(self, text: str) -> list[dict]:
        """Resolve the citation(s) in ``text`` to the exact matching clusters
        via CourtListener's citation-lookup endpoint.

        Far more precise than full-text :meth:`search` for a bare reporter
        citation like ``"514 F. App'x 210"`` (which full-text search often
        mismatches).  Returns the raw list of citation objects, each with a
        ``status`` (200 when resolved) and a ``clusters`` array of matching
        OpinionCluster records.

        CourtListener took its citations of 18 Wend. from static.case.law's
        list, which cites the cases by the pages of the reprint it scanned,
        and of 17 La., whose list cites the 18 La. bound in with it as 17
        La.'s: they are asked for, and read, by the volume and page they
        were printed at — and a case of another volume is no answer (see
        case_law_reprints).
        """
        url = urljoin(BASE_URL, "citation-lookup/")
        answer = self._request(
            "POST", url, data={"text": case_law_reprints.asked(text)})
        return case_law_reprints.answers(json.loads(answer), text)

    # ------------------------------------------------------------------
    # Opinion Clusters  (/api/rest/v4/clusters/)
    # ------------------------------------------------------------------

    def get_cluster(self, cluster_id: int, fields: str | None = None) -> dict:
        """
        Retrieve a single opinion cluster by its ID.

        Parameters
        ----------
        cluster_id:
            The numeric cluster ID (appears in CourtListener case URLs).
        fields:
            Comma-separated list of fields to return (e.g.
            ``"id,case_name,date_filed,citations"``).

        Returns
        -------
        dict
            Cluster object with nested ``sub_opinions`` and ``citations``:
            the *fields*, and whatever else is in hand of it.
        """
        params = self._clean_params({"fields": fields})
        if fields:
            # The whole record is one request, and each part of it would be
            # another: a case being opened is asked after from many places.
            whole = self._get(f"clusters/{cluster_id}/")
            if all(field in whole for field in fields.split(",")):
                return whole
        return self._get(f"clusters/{cluster_id}/", params or None)

    @staticmethod
    def _cluster_key(cluster_id: int) -> tuple:
        """What asking for the whole of a cluster is held under."""
        return ("GET", urljoin(BASE_URL, f"clusters/{cluster_id}/"),
                json.dumps({"params": None}))

    def _hold_clusters(self, answer: str) -> None:
        """Hold the clusters a citation lookup answers with, which are
        whole, as if each had been asked for."""
        try:
            clusters = [cluster for entry in json.loads(answer)
                        for cluster in entry.get("clusters") or []
                        if cluster.get("id")]
        except (ValueError, AttributeError, TypeError):
            return
        for cluster in clusters:
            key, text = self._cluster_key(cluster["id"]), json.dumps(cluster)
            self._cache.put(key, text)
            if self._kept is not None:
                self._kept.put(*key, text)

    def list_clusters(
        self,
        *,
        court: str | None = None,
        date_filed__gte: str | None = None,
        date_filed__lte: str | None = None,
        precedential_status: str | None = None,
        citation: str | None = None,
        ordering: str | None = None,
        fields: str | None = None,
        page_size: int = 20,
        extra: dict[str, Any] | None = None,
    ) -> dict:
        """
        List opinion clusters with optional filters.

        Parameters
        ----------
        court:
            Filter by court ID (e.g. ``"scotus"``).
        date_filed__gte:
            Filed on or after this ISO-8601 date.
        date_filed__lte:
            Filed on or before this ISO-8601 date.
        precedential_status:
            One of ``"Published"``, ``"Unpublished"``, ``"Errata"``,
            ``"Separate"``, ``"In-chambers"``, ``"Relating-to"``,
            ``"Unknown"``.
        citation:
            Filter by a parallel citation string.
        ordering:
            Field(s) to sort by. Prefix with ``-`` for descending.
            The clusters endpoint rejects the parameter ("Unknown filter
            parameters are not allowed"), so none is sent by default.
        fields:
            Comma-separated list of fields to return.
        page_size:
            Number of results per page (default: 20).
        extra:
            Additional raw query parameters.

        Returns
        -------
        dict
            Paginated response with ``results``, ``count``, ``next``,
            ``previous``.
        """
        params: dict[str, Any] = {
            "docket__court": court,
            "date_filed__gte": date_filed__gte,
            "date_filed__lte": date_filed__lte,
            "precedential_status": precedential_status,
            "citation": citation,
            "ordering": ordering,
            "fields": fields,
            "page_size": page_size,
        }
        if extra:
            params.update(extra)
        return self._get("clusters/", self._clean_params(params))

    # ------------------------------------------------------------------
    # Opinions  (/api/rest/v4/opinions/)
    # ------------------------------------------------------------------

    def get_opinion(self, opinion_id: int, fields: str | None = None) -> dict:
        """
        Retrieve a single opinion by its ID.

        Parameters
        ----------
        opinion_id:
            Numeric opinion ID.
        fields:
            Comma-separated list of fields to return.

        Returns
        -------
        dict
            Opinion object. The ``html_with_citations`` field contains
            the full opinion text and is the most reliable text field.
        """
        params = self._clean_params({"fields": fields})
        return self._get(f"opinions/{opinion_id}/", params or None)

    def cluster_opinions(self, cluster_id: int, fields: str) -> list[dict]:
        """The *fields* of every opinion of a case, in one request where
        asking for each takes as many as there are: eleven for Furman v.
        Georgia, and over three seconds.  In the order of ``ordering_key``,
        those without one last, by what they are — a lead opinion ahead of a
        dissent — and of one opinion's versions the latest first.  Ask for
        ``ordering_key`` and ``type`` to have them so."""
        def asked(fields: str) -> dict:
            return {"cluster": cluster_id, "fields": fields, "page_size": 20}

        if set(fields.split(",")) < set(OPINION_TEXT_FIELDS.split(",")):
            # Its text, if that has been read, came with them.
            url, params = urljoin(BASE_URL, "opinions/"), asked(
                OPINION_TEXT_FIELDS)
            if self._held(("GET", url, json.dumps(
                    {"params": params}, sort_keys=True))) is not None:
                fields = OPINION_TEXT_FIELDS
        page = self._get("opinions/", asked(fields))
        opinions = list(page.get("results") or [])
        while page.get("next"):
            page = self._get_url(page["next"])
            opinions += page.get("results") or []
        # They come latest first, and stay so where the rest is equal.
        opinions.sort(key=lambda opinion: (
            opinion.get("ordering_key") is None,
            opinion.get("ordering_key") or 0,
            opinion.get("type") or ""))
        return opinions

    def get_opinion_text(self, opinion_id: int) -> str:
        """
        Fetch the full HTML text of an opinion (with inline citations).

        Returns the ``html_with_citations`` field, falling back to
        ``html``, then ``plain_text`` if richer formats are unavailable.

        Parameters
        ----------
        opinion_id:
            Numeric opinion ID.

        Returns
        -------
        str
            Opinion text (HTML or plain text).
        """
        opinion = self.get_opinion(opinion_id, fields="html_with_citations,html,plain_text")
        return (
            opinion.get("html_with_citations")
            or opinion.get("html")
            or opinion.get("plain_text")
            or ""
        )

    # ------------------------------------------------------------------
    # Dockets  (/api/rest/v4/dockets/)
    # ------------------------------------------------------------------

    def get_docket(self, docket_id: int, fields: str | None = None) -> dict:
        """
        Retrieve a single docket by its ID.

        Parameters
        ----------
        docket_id:
            Numeric docket ID.
        fields:
            Comma-separated list of fields to return.

        Returns
        -------
        dict
            Docket object.
        """
        params = self._clean_params({"fields": fields})
        return self._get(f"dockets/{docket_id}/", params or None)

    def list_dockets(
        self,
        *,
        court: str | None = None,
        docket_number: str | None = None,
        date_filed__gte: str | None = None,
        date_filed__lte: str | None = None,
        ordering: str | None = None,
        fields: str | None = None,
        page_size: int = 20,
        extra: dict[str, Any] | None = None,
    ) -> dict:
        """
        List dockets with optional filters.

        Parameters
        ----------
        court:
            Filter by court ID.
        docket_number:
            Exact docket number string.
        date_filed__gte:
            Filed on or after this ISO-8601 date.
        date_filed__lte:
            Filed on or before this ISO-8601 date.
        ordering:
            Sort field(s).  The dockets endpoint rejects the parameter
            outright ("Unknown filter parameters are not allowed"), so
            none is sent unless the caller asks for one.
        fields:
            Comma-separated list of fields to return.
        page_size:
            Results per page.
        extra:
            Additional raw query parameters.

        Returns
        -------
        dict
            Paginated response.
        """
        params: dict[str, Any] = {
            "court": court,
            "docket_number": docket_number,
            "date_filed__gte": date_filed__gte,
            "date_filed__lte": date_filed__lte,
            "ordering": ordering,
            "fields": fields,
            "page_size": page_size,
        }
        if extra:
            params.update(extra)
        return self._get("dockets/", self._clean_params(params))

    # ------------------------------------------------------------------
    # Courts  (/api/rest/v4/courts/)
    # ------------------------------------------------------------------

    def list_courts(
        self,
        *,
        jurisdiction: str | None = None,
        in_use: bool | None = None,
        fields: str | None = None,
        page_size: int = 100,
    ) -> dict:
        """
        List courts in the CourtListener database.

        Parameters
        ----------
        jurisdiction:
            Filter by jurisdiction code. Common values:
            ``"F"`` (federal appellate), ``"FD"`` (federal district),
            ``"FB"`` (federal bankruptcy), ``"FS"`` (federal special),
            ``"S"`` (state appellate), ``"SA"`` (state trial),
            ``"C"`` (committee/agency).
        in_use:
            If ``True``, return only courts currently used in the system.
        fields:
            Comma-separated list of fields to return.
        page_size:
            Results per page.

        Returns
        -------
        dict
            Paginated response containing court objects.
        """
        params: dict[str, Any] = {
            "jurisdiction": jurisdiction,
            "in_use": "true" if in_use is True else ("false" if in_use is False else None),
            "fields": fields,
            "page_size": page_size,
        }
        return self._get("courts/", self._clean_params(params))

    # ------------------------------------------------------------------
    # Generic pagination helper
    # ------------------------------------------------------------------

    # ------------------------------------------------------------------
    # Metadata / introspection
    # ------------------------------------------------------------------

# ---------------------------------------------------------------------------
# Federal Cases lookup by case number ("Case No. 10,126")
# ---------------------------------------------------------------------------
# Pre-1880 lower federal opinions are cited by their Federal Cases number,
# and no public index maps those numbers to reporter citations.  But the
# citation almost always prints the case *name* just before the number, the
# CourtListener cluster's ``headnotes`` field opens with the case's own
# number ("Case No. 2,717. Lien on Foreign Vessel …"), and the reporter's
# alphabetical arrangement fixes which F. Cas. *volume* a number must fall
# in (fed_cas.VOLUME_RANGES).  So: search by name (exact, then relaxed,
# then fuzzy — the source texts are OCR), keep candidates bearing an
# "F. Cas." citation, and confirm the winner by the number at the head of
# its headnotes, falling back to the volume check when no headnotes carry
# the number.

_FEDCAS_STOPWORDS = frozenset({
    "the", "of", "and", "in", "re", "ex", "parte", "a", "an", "et", "al",
    "v", "vs",
})

# How many cluster fetches one lookup may spend verifying candidates.
_FEDCAS_VERIFY_BUDGET = 6


def _answer(session, endpoint: str, params: dict, timeout: int) -> dict:
    """What CourtListener answers at *endpoint*, or ``{}`` when it cannot be
    asked: for the finders below, which work without an account and have
    another way to try when one fails."""
    try:
        response = session.get(urljoin(BASE_URL, endpoint), params=params,
                               timeout=timeout)
        return response.json() if response.status_code == 200 else {}
    except Exception as exc:
        print(f"[courtlistener] {endpoint}: {exc}")
        return {}


def _fcas_volume(citations) -> "int | None":
    """The F. Cas. volume among a result's citations, or None."""
    import citations as _citation_helpers
    for c in citations or []:
        if isinstance(c, dict):
            if (
                _citation_helpers.reporter_key(c.get("reporter") or "")
                == "fcas"
            ):
                try:
                    return int(c.get("volume"))
                except (TypeError, ValueError):
                    continue
        else:
            m = _citation_helpers.find_case_citation(
                re.sub(r"<[^>]+>", "", str(c)),
            )
            if (
                m is not None
                and _citation_helpers.reporter_key(m.group(2)) == "fcas"
            ):
                return int(m.group(1))
    return None


def _fedcas_name_tokens(name: str) -> list[str]:
    toks = []
    for w in re.findall(r"[A-Za-z][A-Za-z'’]*", name or ""):
        wl = w.lower().replace("’", "'").strip("'")
        if len(wl) >= 3 and wl not in _FEDCAS_STOPWORDS and wl not in toks:
            toks.append(wl)
    return toks


def _fedcas_loose_score(query_name: str, candidate_name: str) -> float:
    """Fraction of the query name's identifying tokens present in the
    candidate's — a token counts when equal, a prefix, or a near-identical
    OCR variant ("chnsan" ≈ "chusan")."""
    import difflib
    q = _fedcas_name_tokens(query_name)
    c = _fedcas_name_tokens(candidate_name)
    if not q or not c:
        return 0.0

    def close(a: str, b: str) -> bool:
        if a == b or (len(a) >= 4 and (a.startswith(b) or b.startswith(a))):
            return True
        return (len(a) >= 4 and len(b) >= 4
                and difflib.SequenceMatcher(None, a, b).ratio() >= 0.8)

    hit = sum(1 for t in q if any(close(t, ct) for ct in c))
    return hit / len(q)


def _fedcas_name_queries(name: "str | None") -> list[str]:
    """caseName search queries for a printed name, tightest first: the name
    as printed and de-hyphenated (OCR splits words: "Har-ney"), then its
    identifying tokens ANDed, then the tokens fuzzed one edit each — the
    OCR-forgiveness pass ("Chnsan~1" finds Chusan)."""

    name = re.sub(r"\s+", " ", (name or "")).strip(' ,;."')
    if not name:
        return []
    queries: list[str] = []
    variants = [name]
    dehyph = re.sub(r"(?<=[a-z])-(?=[a-z])", "", name)
    if dehyph != name:
        variants.append(dehyph)
    # Surname particles printed with a space often index joined ("Macy v.
    # De Wolf" is CourtListener's "Macy v. DeWolf") — neither the phrase,
    # the token AND, nor a one-edit fuzz bridges that, so search the joined
    # spelling as its own variant.
    joined = re.sub(r"\b(De|Di|Du|La|Le|Van|Von|Mc|Mac|O)[' ](?=[A-Z])",
                     r"\1", name)
    if joined != name:
        variants.append(joined)
    for v in variants:
        queries.append(f'caseName:"{v}"')
    tokens: list[str] = []
    for v in variants:
        for t in _fedcas_name_tokens(v):
            if t not in tokens:
                tokens.append(t)
    tokens = tokens[:5]
    if tokens:
        joined = " AND ".join(tokens)
        q = f"caseName:({joined})"
        if q not in queries:
            queries.append(q)
        queries.append(
            "caseName:(" + " AND ".join(f"{t}~1" for t in tokens) + ")")
    return queries


def _fedcas_headnote_number(headnotes: str) -> "str | None":
    """The case number opening a cluster's headnotes ("Case No. 2,717. …"),
    normalized ("2717"), or None.  Only the very start counts: numbers later
    in the headnotes are cross-references to other cases."""
    txt = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", headnotes or "")).strip()
    m = re.match(r"[\[\s]*Case No\W{0,3}(\d[\d.,\- ]{0,8}\d|\d)([a-z])?",
                  txt[:120])
    if not m:
        return None
    digits = re.sub(r"\D", "", m.group(1))
    return (str(int(digits)) + (m.group(2) or "")) if digits else None


def find_fedcas_case(
    case_no: str,
    name: "str | None" = None,
    session: "Session | None" = None,
    timeout: int = 30,
) -> "dict | None":
    """Locate the CourtListener cluster behind a Federal Cases citation
    given by case number ("Cole v. The Atlantic, Case No. 2,976").

    Returns a search-result-shaped item — ``cluster_id``, ``caseName``,
    ``citation`` (strings), ``dateFiled``, ``court_id``, plus
    ``matched_by``: ``"headnote"`` when the number at the head of the
    cluster's headnotes confirmed it, ``"volume"`` when only the
    name match plus the F. Cas. volume check vouch for it — or ``None``.

    Anonymous sessions work (rate-limited); pass an authenticated one when
    available.
    """
    import fed_cas

    num_key = fed_cas.number_key(case_no)
    if num_key is None:
        return None
    s = session or api_session()

    queries = _fedcas_name_queries(name)
    # Last resort (and the only key for a nameless citation): the number
    # itself as printed in the reporter's headnote, which full-text search
    # finds — along with later cases *citing* it, which the headnote check
    # weeds out.
    queries.append(f'"Case No. {fed_cas.pretty_number(case_no)}"')

    def item_from(result: dict) -> dict:
        cites = [re.sub(r"<[^>]+>", "", str(c))
                 for c in result.get("citation") or []]
        return {
            "cluster_id": result.get("cluster_id"),
            "caseName": re.sub(r"<[^>]+>", "",
                                result.get("caseName") or ""),
            "case_name": re.sub(r"<[^>]+>", "",
                                 result.get("caseName") or ""),
            "citation": cites,
            "dateFiled": str(result.get("dateFiled") or "")[:10],
            "court_id": result.get("court_id") or "",
        }

    verified_budget = _FEDCAS_VERIFY_BUDGET
    checked: set = set()
    fallback: "tuple[float, dict] | None" = None
    for q in queries:
        results = _answer(s, "search/", {
            "type": "o", "q": q, "filed_before": "1882-12-31",
            "page_size": 20}, timeout).get("results") or []
        candidates = []
        for it in results:
            vol = _fcas_volume(it.get("citation"))
            if vol is None:
                continue
            plaus = fed_cas.plausible_volume(case_no, vol)
            score = (_fedcas_loose_score(name, it.get("caseName") or "")
                     if name else 0.0)
            candidates.append((plaus, score, it))
        # Most plausible volume first, then the closest name.
        candidates.sort(key=lambda t: (t[0], t[1]), reverse=True)
        for plaus, score, it in candidates[:4]:
            cid = it.get("cluster_id")
            if not cid or cid in checked:
                continue
            checked.add(cid)
            if verified_budget > 0:
                verified_budget -= 1
                headnotes = _answer(
                    s, f"clusters/{cid}/", {"fields": "id,headnotes"},
                    timeout).get("headnotes") or ""
                if _fedcas_headnote_number(headnotes) == str(case_no):
                    item = item_from(it)
                    item["matched_by"] = "headnote"
                    return item
            # No headnote confirmation: remember the best name+volume match
            # in case nothing ever confirms.  Never without a name: the
            # number-phrase query surfaces cases *citing* the number, and
            # with no name to hold against them a same-volume citer would
            # slip through (Packard v. The Louisa, 18 F. Cas. 958, cites
            # "Case No. 10,126" and shares the Nestor's volume 18).
            if plaus and name is not None and score >= 0.5:
                if fallback is None or score > fallback[0]:
                    fallback = (score, item_from(it))
        # A confidently-named exact-phrase hit that failed only the headnote
        # check still shouldn't stop the looser passes — keep going.
    if fallback is not None:
        item = fallback[1]
        item["matched_by"] = "volume"
        return item
    return None

# Ranking for same-day docket entries: the cited document is the opinion
# itself, but courts often docket a separate order the same day.
_RECAP_DESC_RANK = (
    ("opinion", 4),
    ("memorandum", 3),
    ("report and recommendation", 2),
    ("findings", 2),
    ("order", 1),
)


def _recap_doc_score(doc: dict) -> tuple:
    text = " ".join(
        str(doc.get(k) or "") for k in ("short_description", "description")
    ).lower()
    rank = 0
    for phrase, score in _RECAP_DESC_RANK:
        if phrase in text:
            rank = max(rank, score)
    available = bool(doc.get("is_available") and doc.get("filepath_local"))
    return (available, rank)


def _case_name_queries(case_name: str | None) -> list[str]:
    """Case-name query variants for the RECAP search, tightest first: the
    name as printed, then only its unabbreviated words.  Bluebook clips
    parties to a period ("Am. Int'l Indus.") or an apostrophe contraction
    ("Nat'l", "Ass'n") that the full case names on PACER dockets won't
    match, while the words left whole ("Peninsula Pathology") match fine."""

    name = (case_name or "").strip(" ,;")
    if not name:
        return []
    queries = [name]
    words: list[str] = []
    for w in re.findall(r"[A-Za-z][A-Za-z'’-]*\.?", name):
        wl = w.lower().replace("’", "'")
        if (w.endswith(".") or len(w) < 3 or w in words
                or wl in ("the", "and", "for", "llc", "inc", "corp", "co",
                          "ltd", "llp", "plc")
                or re.search(r"'[a-z]{1,2}$", wl)):
            continue
        words.append(w)
    tokens = " ".join(words[:4])
    if tokens and tokens.lower() != name.lower():
        queries.append(tokens)
    return queries


_PACER_CASE_TYPES = {"cr": "cr", "crim": "cr", "cv": "cv", "civ": "cv",
                     "mj": "mj", "mc": "mc", "bk": "bk"}


def _docket_variants(docket_number: str) -> list[str]:
    """The forms of a printed docket number worth searching RECAP by: as
    printed; without a judge's initials after it ("12-6371-JFM" →
    "12-6371"); and in PACER's own order, which is how the archive files a
    district court's dockets — "CR-90-135-JFM" is "1:90-cr-00135" there,
    and the search matches "90-cr-135"."""

    docket = (docket_number or "").strip()
    if not docket:
        return []
    variants = [docket]
    core = re.sub(r"(?<=\d)-[A-Za-z]{1,4}(?:-[A-Za-z]{1,4})*$", "", docket)
    if core != docket:
        variants.append(core)
    m = re.match(r"(?:\d:)?(cr|crim|cv|civ|mj|mc|bk)\.?[\s-]*(\d{2})-(\d{1,6})"
                  r"\b", core, re.IGNORECASE)
    # The Southern District of New York's own order, the year first: "No. 08
    # Civ. 1034(SAS)" (Floyd v. City of New York) is "1:08-cv-01034".
    year_first = re.match(r"(?:Nos?\.\s*)?(\d{2})\s*(cr|crim|cv|civ|mj|mc)\."
                           r"?\s*(\d{1,6})\b", core, re.IGNORECASE)
    for year, kind, number in ([(m.group(2), m.group(1), m.group(3))]
                               if m else []) + (
            [(year_first.group(1), year_first.group(2), year_first.group(3))]
            if year_first else []):
        pacer = f"{year}-{_PACER_CASE_TYPES[kind.lower()]}-{int(number)}"
        if pacer not in variants:
            variants.append(pacer)
    return variants


def _recap_search_document(doc: dict) -> dict:
    """One RECAP document as a docket search lists it: its entry number,
    what it is, its page on CourtListener and — where the archive holds it —
    its PDF."""
    path = doc.get("filepath_local") or ""
    web = doc.get("absolute_url") or ""
    return {
        "entry_number": doc.get("entry_number"),
        "description": (doc.get("short_description")
                        or doc.get("description") or "").strip(),
        "date_filed": str(doc.get("entry_date_filed") or "")[:10],
        "web_url": ("https://www.courtlistener.com" + web) if web else "",
        "pdf_url": ("https://storage.courtlistener.com/" + path.lstrip("/")
                    if doc.get("is_available") and path else ""),
    }


def find_recap_docket(
    docket_number: str,
    court: str | None,
    case_name: str | None = None,
    session: "Session | None" = None,
    timeout: int = 30,
) -> dict | None:
    """The docket a citation's number names, when the document it cites is
    not in RECAP — an order from before the courts filed electronically, or
    one nobody has bought — so the reader can at least see the case.

    Returns ``{"web_url", "case_name", "docket_number", "count"}``: the
    docket's page when the number names one docket, or the one of several
    whose parties include the cited case's; otherwise CourtListener's list
    of every docket under the number (a multi-defendant case keeps one per
    defendant, all captioned for the first: United States v. Braxton, No.
    CR-90-135-JFM (D. Md.), is filed under United States v. Williams).
    ``None`` when no docket has the number."""

    s = session or api_session()
    wanted = {w.lower() for w in re.findall(r"[A-Za-z]{4,}", case_name or "")
              } - {"united", "states", "america", "people", "state",
                   "commonwealth"}
    for variant in _docket_variants(docket_number):
        params = {"type": "r", "q": "", "docket_number": variant}
        if court:
            params["court"] = court
        data = _answer(s, "search/", params, timeout)
        results = data.get("results") or []
        count = data.get("count") or len(results)
        if not results or count > 40:
            continue

        def named(doc: dict) -> bool:
            names = " ".join([str(doc.get("caseName") or "")]
                             + [str(p) for p in doc.get("party") or []])
            return bool(wanted) and bool(
                wanted & {w.lower() for w in re.findall(r"[A-Za-z]{4,}",
                                                         names)})

        pick = next((doc for doc in results if named(doc)), None)
        if pick is None and count == 1:
            pick = results[0]
        if pick is not None:
            web = pick.get("docket_absolute_url") or pick.get(
                "absolute_url") or ""
            return {
                "web_url": ("https://www.courtlistener.com" + web) if web
                else "",
                "case_name": pick.get("caseName") or "",
                "docket_number": pick.get("docketNumber") or variant,
                "count": 1,
                # What the docket says of the case, for a reader's panel.
                "docket_id": pick.get("docket_id"),
                "court_id": pick.get("court_id") or court or "",
                "date_filed": str(pick.get("dateFiled") or "")[:10],
                "date_terminated": str(pick.get("dateTerminated")
                                       or "")[:10],
                "assigned_to": pick.get("assignedTo") or "",
                "nature_of_suit": pick.get("suitNature") or "",
                "cause": pick.get("cause") or "",
                "documents": [_recap_search_document(d) for d in
                              pick.get("recap_documents") or []
                              if isinstance(d, dict)],
            }
        listing = {"type": "r", "docket_number": variant}
        if court:
            listing["court"] = court
        return {
            "web_url": "https://www.courtlistener.com/?" + urlencode(listing),
            "case_name": results[0].get("caseName") or "",
            "docket_number": results[0].get("docketNumber") or variant,
            "count": count,
        }
    return None


def recap_docket_documents(
    docket_id: int | str,
    session: "Session | None" = None,
    limit: int = 8,
    timeout: int = 30,
) -> tuple[int, list[dict]]:
    """The newest *limit* documents RECAP holds on a docket, and how many it
    holds in all (see :func:`_recap_search_document` for each one's shape).
    ``(0, [])`` when it holds none or cannot be asked."""
    s = session or api_session()
    data = _answer(s, "search/", {
        "type": "rd", "q": f"docket_id:{int(docket_id)}",
        "order_by": "entry_date_filed desc",
    }, timeout)
    results = [d for d in data.get("results") or [] if isinstance(d, dict)]
    count = data.get("count")
    if not isinstance(count, int):
        count = len(results)
    return count, [_recap_search_document(d) for d in results[:limit]]


def find_recap_document(
    docket_number: str,
    court: str | None,
    date_filed: str,
    session: "Session | None" = None,
    timeout: int = 30,
    case_name: str | None = None,
) -> dict | None:
    """Locate the RECAP (PACER) document behind an unpublished-opinion
    citation by searching the archive for documents filed in that case on
    that day — keyed by docket number when the citation prints one ("No.
    12-6371, 2024 WL 1327972 (D.N.J. Mar. 28, 2024)"), by case name when
    it doesn't ("Pecos River Talc LLC v. Emory, 2025 WL 1249947 (E.D. Va.
    Apr. 30, 2025)" — the party names, court and date pin the entry down
    just as well).

    Parameters
    ----------
    docket_number:
        As printed in the citation ("12-6371", "2:13-cv-7779"), or ""
        when it prints none; judge-initial suffixes are retried stripped
        when the full form finds nothing.
    court:
        CourtListener court id ("njd"), or ``None`` to search all courts.
    date_filed:
        The opinion's date, ISO format ("2024-03-28").
    session:
        Optional authenticated ``requests`` session; anonymous works too
        (the search API allows it, rate-limited).
    case_name:
        The case name as printed in the citation, if known.  Tried after
        the docket-number searches (see :func:`_case_name_queries`), so it
        also rescues a docket number PACER styles differently.

    Returns
    -------
    dict | None
        ``{"pdf_url", "web_url", "description", "docket_id"}`` for the
        best match — ``pdf_url`` is ``None`` when the document exists but
        its PDF isn't in the archive — or ``None`` when nothing matched.
    """

    s = session or api_session()
    attempts: list[dict] = []
    if docket_number:
        attempts += [{"docket_number": v}
                     for v in _docket_variants(docket_number)]
    attempts += [{"case_name": q} for q in _case_name_queries(case_name)]

    for extra in attempts:
        params = {
            "type": "rd",
            "q": "",
            "entry_date_filed_after": date_filed,
            "entry_date_filed_before": date_filed,
            **extra,
        }
        if court:
            params["court"] = court
        data = _answer(s, "search/", params, timeout)
        results = data.get("results") or []
        # A loose docket number can match hundreds of entries across
        # courts; that's noise, not the cited opinion.
        if not results or (data.get("count") or 0) > 40:
            continue
        best = max(results, key=_recap_doc_score)
        path = best.get("filepath_local") or ""
        pdf_url = ("https://storage.courtlistener.com/" + path.lstrip("/")
                   if best.get("is_available") and path else None)
        web = best.get("absolute_url") or ""
        return {
            "pdf_url": pdf_url,
            "web_url": ("https://www.courtlistener.com" + web) if web else "",
            "description": (best.get("short_description")
                            or best.get("description") or ""),
            "docket_id": best.get("docket_id"),
        }
    return None
