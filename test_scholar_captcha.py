"""Google Scholar uses an available browser from the first request.

Two rules:

  * **An available browser goes first.** The extension and Selenium Firefox
    handle Scholar directly. The app's own HTTP session is for installations
    without either browser route.
  * **A challenge to Firefox is put to the reader.**  The page opens again in
    a separate, ordinary Firefox window. Once results appear, the reader closes
    that window; its cleared cookies are imported before retrying. Selenium
    never attaches to the CAPTCHA window.

Selenium need not be installed: its two exceptions are stubbed for each test,
and the drivers are fakes.
"""

import sys
import json
import sqlite3
import tempfile
import threading
import time
import types
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from types import SimpleNamespace
from unittest import mock
from email.utils import formatdate
from urllib.parse import urlencode

from requests import HTTPError
from requests.structures import CaseInsensitiveDict

import google_scholar as gs
import scholar_browser as sb
from google_scholar import GoogleScholarFetcher, ScholarError


URL = "https://scholar.google.com/scholar?q=%22347+U.S.+483%22&as_sdt=4"
SORRY = "https://www.google.com/sorry/index?continue=" + URL
CHALLENGE = ("<html><body>Our systems have detected unusual traffic from "
             "your computer network.<div class=\"g-recaptcha\"></div>"
             "</body></html>")
REFUSAL = ("<html><body>We're sorry... but your computer or network may be "
           "sending automated queries. To protect our users, we can't "
           "process your request right now.</body></html>")
RESULTS = ("<html><body><div id=\"gs_res_ccl\"><div class=\"gs_r\">"
           '<h3 class="gs_rt"><a href="/scholar_case?case=123">'
           "Brown v. Board of Education</a></h3></div></div></body></html>")
HOME = "<html><body><div id=\"gs_hdr\">Google Scholar</div></body></html>"


def _cleared_url(url=URL, expires=None, domain="google.com"):
    if expires is None:
        expires = time.time() + 3600
    assignment = ("GOOGLE_ABUSE_EXEMPTION=ID=synthetic:TM=123:C=r:S=example; "
                  f"path=/; domain={domain}; expires={formatdate(expires, usegmt=True)}")
    return url + "&" + urlencode({"google_abuse": assignment, "sgst": "handoff"})


def _session_state(url, *, closed=False):
    return {"_closedWindows" if closed else "windows": [
        {"tabs": [{"entries": [{"url": SORRY}, {"url": url}], "index": 2,
                   "lastAccessed": 10}]}], "cookies": []}


def _write_session(path, state):
    import lz4.block

    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"mozLz40\0" + lz4.block.compress(json.dumps(state).encode("utf-8")))


# ---------------------------------------------------------------------------
# The fetcher: which channel a challenged page goes to
# ---------------------------------------------------------------------------


class _FetcherFixture(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        for patcher in (mock.patch.object(gs, "_COOKIE_STORE", Path(self._tmp.name) / "state.json"),
                        mock.patch.object(gs, "_browser_google_cookies", return_value={})):
            patcher.start()
            self.addCleanup(patcher.stop)
        self.fetcher = GoogleScholarFetcher(
            cache_path=Path(self._tmp.name) / "cache.db", delay=0.0)
        f = self.fetcher
        f._browser_first = False
        f._blocked_until = 0.0
        f._save_state = mock.Mock()   # leave the real state be
        f._personas = [gs._Persona(f"fp{i}", "UA", "en") for i in range(4)]
        f._persona_ix = 0
        self.session = mock.Mock()
        f._session = self.session
        f._build_session = mock.Mock(return_value=self.session)
        f._browser_usable = mock.Mock(return_value=True)
        f._browser_get = mock.Mock(
            return_value=gs._BrowserResponse(RESULTS, URL))
        # No Chrome or Edge with the extension, unless a test says so.
        f._extension_usable = mock.Mock(return_value=False)
        f._extension_get = mock.Mock(return_value=None)
        self._answer(429, "https://scholar.google.com/sorry/")

    def tearDown(self):
        self.fetcher.close_cache()
        self._tmp.cleanup()

    @staticmethod
    def _response(status, url=URL, *, headers=None, text=RESULTS):
        response = SimpleNamespace(status_code=status, url=url, text=text,
                                   headers=CaseInsensitiveDict(headers or {}))
        response.raise_for_status = mock.Mock(side_effect=(
            HTTPError(f"HTTP {status}", response=response) if status >= 400 else None))
        return response

    def _answer(self, status, url=URL, **kwargs):
        self.session.get.return_value = self._response(status, url, **kwargs)
        self.session.get.side_effect = None


BOOKS = ("<html><body><div id=\"gs_res_ccl\"><div class=\"gs_r\">"
         '<h3 class="gs_rt"><a href="https://books.google.com/books?id=1">'
         "A history of Pennsylvania</a></h3></div></div></body></html>")


EMPTY_SHELL = '<html><body><div id="gs_res_ccl"></div></body></html>'


class BackgroundBrowserTests(_FetcherFixture):
    def setUp(self):
        super().setUp()
        patcher = mock.patch.object(gs.scholar_window, "available",
                                    return_value=True)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.fetcher.routes = gs.SCHOLAR_ROUTES
        self.window = self.fetcher._window_browser = mock.Mock()
        self.window.fetch.return_value = RESULTS, URL

    def test_embedded_page_is_used_without_the_installed_browsers(self):
        self.fetcher.warm_browser()
        self.assertEqual(self.fetcher._get(URL).text, RESULTS)
        self.window.fetch.assert_called_once_with(URL, solve=True, on_step=sb.on_step)
        self.fetcher._browser_usable.assert_not_called()
        self.fetcher._extension_usable.assert_not_called()
        self.session.get.assert_not_called()

    def test_cached_copy_check_cannot_show_a_window(self):
        self.fetcher._get(URL, once=True)
        self.window.fetch.assert_called_once_with(URL, solve=False, on_step=sb.on_step)

    def test_a_closed_captcha_passes_the_page_to_the_next_browser(self):
        self.window.fetch.side_effect = gs.scholar_window.NoPage("verification window closed")
        self.assertEqual(self.fetcher._get(URL).text, RESULTS)
        self.fetcher._browser_get.assert_called_once_with(URL, solve=True)
        # Not asked again on the very next lookup.
        self.assertEqual(self.fetcher._get(URL).text, RESULTS)
        self.assertEqual(self.window.fetch.call_count, 1)
        self.session.get.assert_not_called()

    def test_a_wall_with_no_captcha_passes_the_page_on_too(self):
        self.window.fetch.side_effect = gs.scholar_window.NoPage(
            "Google Scholar wants a signed-in Google account")
        self.fetcher._extension_usable.return_value = True
        self.fetcher._extension_get.return_value = gs._BrowserResponse(RESULTS, URL)
        self.assertEqual(self.fetcher._get(URL).text, RESULTS)
        self.fetcher._extension_get.assert_called_once_with(URL)
        self.fetcher._browser_get.assert_not_called()

    def test_when_every_browser_fails_requests_cool_down(self):
        self.window.fetch.side_effect = gs.scholar_window.NoPage("verification window closed")
        self.fetcher._browser_get.return_value = None
        with self.assertRaises(ScholarError):
            self.fetcher._get(URL)
        with self.assertRaisesRegex(ScholarError, "cooling down"):
            self.fetcher._get(URL)
        self.assertEqual(self.window.fetch.call_count, 1)
        self.assertEqual(self.fetcher._browser_get.call_count, 1)
        self.session.get.assert_not_called()

    def test_the_readers_order_is_followed(self):
        self.fetcher.routes = ("firefox", "builtin", "extension")
        self.assertEqual(self.fetcher._get(URL).text, RESULTS)
        self.fetcher._browser_get.assert_called_once_with(URL, solve=True)
        self.window.fetch.assert_not_called()

    def test_a_browser_left_out_is_not_used(self):
        self.fetcher.routes = ("firefox",)
        self.fetcher._browser_get.return_value = None
        with self.assertRaises(ScholarError):
            self.fetcher._get(URL)
        self.window.fetch.assert_not_called()
        self.session.get.assert_not_called()

    def test_a_case_law_search_shown_no_case_asks_the_next_browser(self):
        self.window.fetch.return_value = BOOKS, URL
        self.assertEqual(self.fetcher._get(URL).text, RESULTS)
        self.fetcher._browser_get.assert_called_once_with(URL, solve=True)

    def test_no_case_from_every_browser_is_scholars_answer(self):
        self.window.fetch.return_value = BOOKS, URL
        self.fetcher._browser_get.return_value = gs._BrowserResponse(BOOKS, URL)
        self.assertEqual(self.fetcher._get(URL).text, BOOKS)
        self.assertEqual(self.fetcher._blocked_until, 0.0)

    def test_a_case_law_page_with_no_case_on_it_is_scholars_answer(self):
        # "132 F.3d 950": Scholar searched case law (so its menus say) and
        # found only another court's opinion quoting the citation.
        page = ('<html><body><div class="gs_hdr_drw_sec"><a class="gs_sel" '
                'href="/scholar?as_sdt=6,33&amp;q=x">Case law</a></div>'
                + BOOKS[len("<html><body>"):])
        self.window.fetch.return_value = page, URL
        self.assertEqual(self.fetcher._get(URL).text, page)
        self.fetcher._browser_get.assert_not_called()

    def test_no_case_from_every_browser_is_not_asked_again(self):
        self.window.fetch.return_value = BOOKS, URL
        self.fetcher._browser_get.return_value = gs._BrowserResponse(BOOKS, URL)
        self.assertEqual(self.fetcher._get(URL).text, BOOKS)
        # The same search again — a retry, the citation followed once more.
        self.assertEqual(self.fetcher._get(URL).text, BOOKS)
        self.assertEqual(self.window.fetch.call_count, 1)
        self.assertEqual(self.fetcher._browser_get.call_count, 1)

    def test_a_failed_requests_follow_ups_give_up_for_good(self):
        # A page with nothing of Scholar's on it: no browser is set aside
        # for it, as one is for a CAPTCHA the reader closed.
        self.window.fetch.return_value = EMPTY_SHELL, URL
        self.fetcher._browser_get.return_value = None
        with self.assertRaises(ScholarError):
            self.fetcher._get(URL)
        self.assertTrue(self.fetcher.browsers_gave_up())
        # However long after: the cooldown has run out.
        self.fetcher._blocked_until = 0.0
        with self.fetcher.following_up():
            with self.assertRaisesRegex(ScholarError, "given up"):
                self.fetcher._get(URL)
        self.assertEqual(self.window.fetch.call_count, 1)
        self.assertEqual(self.fetcher._browser_get.call_count, 1)

    def test_a_new_request_tries_every_browser_again(self):
        # A page with nothing of Scholar's on it: no browser is set aside
        # for it, as one is for a CAPTCHA the reader closed.
        self.window.fetch.return_value = EMPTY_SHELL, URL
        self.fetcher._browser_get.return_value = None
        with self.assertRaises(ScholarError):
            self.fetcher._get(URL)
        # Within the cooldown, what is no new request waits it out …
        with self.assertRaisesRegex(ScholarError, "cooling down"):
            self.fetcher._get(URL)
        # … but the reader's next request goes through the browsers again.
        self.fetcher.new_request()
        self.window.fetch.return_value = RESULTS, URL
        self.assertEqual(self.fetcher._get(URL).text, RESULTS)
        self.assertEqual(self.window.fetch.call_count, 2)
        self.assertFalse(self.fetcher.browsers_gave_up())

    def test_a_new_request_failing_again_gives_up_its_follow_ups(self):
        # A page with nothing of Scholar's on it: no browser is set aside
        # for it, as one is for a CAPTCHA the reader closed.
        self.window.fetch.return_value = EMPTY_SHELL, URL
        self.fetcher._browser_get.return_value = None
        with self.assertRaises(ScholarError):
            self.fetcher._get(URL)
        self.fetcher.new_request()
        with self.assertRaises(ScholarError):
            self.fetcher._get(URL)           # every browser, once more
        self.assertEqual(self.window.fetch.call_count, 2)
        with self.fetcher.following_up(), \
                self.assertRaisesRegex(ScholarError, "given up"):
            self.fetcher._get(URL)
        with self.assertRaisesRegex(ScholarError, "cooling down"):
            self.fetcher._get(URL)
        self.assertEqual(self.window.fetch.call_count, 2)

    def test_follow_ups_go_on_while_the_browsers_work(self):
        with self.fetcher.following_up():
            self.assertEqual(self.fetcher._get(URL).text, RESULTS)
            self.assertTrue(self.fetcher.following_up_now())
        self.assertFalse(self.fetcher.following_up_now())

    def test_startup_failure_can_use_an_installed_browser(self):
        self.window.fetch.side_effect = gs.scholar_window.Unavailable("missing Qt runtime")
        self.assertEqual(self.fetcher._get(URL).text, RESULTS)
        self.fetcher._browser_get.assert_called_once_with(URL, solve=True)


class NetworkBlockedTests(_FetcherFixture):
    """Google refuses the network, with no CAPTCHA to answer: the reader is
    told once, and after three lookups in a row Scholar is left alone for an
    hour, unless they say to try again."""

    def setUp(self):
        super().setUp()
        self.told = self.fetcher.on_blocked = mock.Mock()
        self.asked = self.fetcher._browser_get
        self.asked.side_effect = gs.scholar_pages.Refused

    def lookup(self, page=0, once=False):
        """A new request of the reader's, refused or not asked."""
        self.fetcher.new_request()
        with self.assertRaises(ScholarError):
            self.fetcher._get(f"{URL}&start={page}", once=once)

    def block(self):
        for page in range(3):
            self.lookup(page)

    def test_three_refusals_in_a_row_end_requests_for_an_hour(self):
        self.lookup(0)
        self.told.assert_called_once_with()
        self.assertEqual(self.fetcher.block(), gs.NetworkBlock(0.0))
        self.lookup(1)
        self.lookup(2)
        self.assertEqual(self.asked.call_count, 3)
        self.assertAlmostEqual(self.fetcher.block().until,
                               time.time() + 3600, delta=30)
        self.assertTrue(self.fetcher.browsers_gave_up())
        # Not for a new request, a stored-copy check or the startup search.
        self.lookup(3)
        self.lookup(4, once=True)
        self.assertIsNone(self.fetcher.find_route())
        self.assertEqual(self.asked.call_count, 3)
        self.session.get.assert_not_called()
        self.told.assert_called_once_with()     # and said only once

    def test_an_answer_starts_the_count_afresh(self):
        self.lookup(0)
        self.lookup(1)
        self.asked.side_effect = None
        self.fetcher.new_request()
        self.assertEqual(self.fetcher._get(URL).text, RESULTS)
        self.assertIsNone(self.fetcher.block())
        self.asked.side_effect = gs.scholar_pages.Refused
        self.lookup(2)
        self.assertEqual(self.fetcher.block().until, 0.0)
        self.assertEqual(self.told.call_count, 2)

    def test_the_reader_may_end_the_wait(self):
        self.block()
        with mock.patch("scholar_extension.try_again") as extension:
            self.fetcher.try_again()
        extension.assert_called_once_with()
        self.assertIsNone(self.fetcher.block())
        self.asked.side_effect = None
        # Even a follow-up of the request that failed.
        with self.fetcher.following_up():
            self.assertEqual(self.fetcher._get(URL).text, RESULTS)

    def test_after_the_hour_one_more_refusal_is_enough(self):
        self.block()
        self.fetcher._paused_until_wall = time.time() - 1
        self.assertEqual(self.fetcher.block(), gs.NetworkBlock(0.0, waited=True))
        self.lookup(3)
        self.assertEqual(self.asked.call_count, 4)
        self.assertGreater(self.fetcher.block().until, time.time())
        self.told.assert_called_once_with()

    def test_an_unanswered_captcha_is_not_a_block(self):
        self.asked.side_effect = None
        self.asked.return_value = None
        self.block()
        self.assertIsNone(self.fetcher.block())
        self.told.assert_not_called()

    def test_quiet_checks_count_but_the_reader_hears_at_their_own_lookup(self):
        for page in range(3):
            self.lookup(page, once=True)
        self.told.assert_not_called()
        self.lookup(3)
        self.assertEqual(self.asked.call_count, 3)
        self.told.assert_called_once_with()

    def test_the_wait_outlasts_a_restart(self):
        del self.fetcher._save_state        # the real one, to a scratch file
        self.session.cookies.get_dict.return_value = {}
        self.block()
        again = GoogleScholarFetcher(
            cache_path=Path(self._tmp.name) / "again.db", delay=0.0)
        again.close_cache()
        self.assertAlmostEqual(again.block().until,
                               self.fetcher.block().until, delta=1)
        again.try_again()
        self.assertIsNone(json.loads(gs._COOKIE_STORE.read_text(
            encoding="utf-8")).get("paused_until_wall") or None)

    def test_direct_requests_count_too(self):
        self.fetcher._browser_usable.return_value = False
        for _ in range(3):
            self.fetcher._blocked_until = 0.0       # its own pause over
            self.lookup()
        self.assertGreater(self.fetcher.block().until, time.time())
        self.assertEqual(self.session.get.call_count, 3)
        self.told.assert_called_once_with()

    def test_the_words_for_it(self):
        self.assertEqual(gs.NetworkBlock(0.0).notice,
                         "Google Scholar is blocking this network")
        at = time.mktime((2026, 12, 24, 15, 8, 0, 0, 0, -1))
        self.assertTrue(gs.NetworkBlock(at).notice.endswith("until 3:08 PM"))


class DirectHTTPTests(_FetcherFixture):
    def setUp(self):
        super().setUp()
        self.fetcher._browser_usable.return_value = False
        self.fetcher._browser_get.return_value = None

    def test_the_first_direct_search_requests_only_the_results_page(self):
        url = "https://scholar.google.com/scholar?q=Brown&as_sdt=2006"
        self._answer(200, url)
        results = self.fetcher.search_cases("Brown", allow_db_fallback=False)
        self.assertEqual(len(results), 1)
        self.assertEqual([c.args[0] for c in self.session.get.call_args_list], [url])
        self.assertFalse(self.session.get.call_args.kwargs["allow_redirects"])

    def test_unrecognized_http_200_search_pages_are_not_returned(self):
        pages = ["<html>We cannot process automated queries right now.</html>",
                 "<html><h1>Access denied</h1></html>",
                 '<html><div id="gs_res_ccl"></div></html>', CHALLENGE, ""]
        for page in pages:
            with self.subTest(page=page):
                self.fetcher._blocked_until = 0.0
                self.session.get.reset_mock()
                self._answer(200, text=page)
                with self.assertRaises(ScholarError):
                    self.fetcher._get(URL)
                self.assertEqual(self.session.get.call_count, 1)
                self.assertGreater(self.fetcher._blocked_until, time.monotonic())

    def test_a_genuine_empty_search_does_not_open_a_browser(self):
        self._answer(200, URL)
        empty = '<div id="gs_res_ccl">Your search did not match any articles.</div>'
        self.session.get.return_value.text = empty
        self.assertEqual(self.fetcher._get(URL).text, empty)
        self.fetcher._browser_get.assert_not_called()

    def test_an_incomplete_cached_copy_check_does_not_prompt_for_a_captcha(self):
        self._answer(200, URL)
        self.session.get.return_value.text = '<div id="gs_res_ccl"></div>'
        with self.assertRaises(ScholarError):
            self.fetcher._get(URL, once=True)
        self.assertEqual(self.session.get.call_count, 1)
        self.assertGreater(self.fetcher._blocked_until, time.monotonic())
        self.fetcher._browser_get.assert_not_called()
        self.fetcher._extension_get.assert_not_called()

    def test_a_later_block_is_detected_after_successful_searches(self):
        self._answer(200, URL)
        for words in ("first search", "second search", "third search"):
            self.assertEqual(len(self.fetcher.search_cases(words, allow_db_fallback=False)), 1)
        self.session.get.return_value.text = '<html><h1>Access denied</h1></html>'
        with self.assertRaises(ScholarError):
            self.fetcher._get(URL)
        self.assertGreater(self.fetcher._blocked_until, time.monotonic())

    def test_a_refusal_stops_direct_requests_with_a_minimum_pause(self):
        for status in (403, 429):
            with self.subTest(status=status):
                self.fetcher._blocked_until = 0.0
                self.session.get.reset_mock()
                self._answer(status, headers={"Retry-After": "3"}, text="")
                with mock.patch.object(gs.time, "monotonic", return_value=1000.0):
                    with self.assertRaises(ScholarError):
                        self.fetcher._get(URL)
                    self.assertEqual(self.fetcher._blocked_until, 1180.0)
                    with self.assertRaises(ScholarError):
                        self.fetcher._get(URL)
                self.assertEqual(self.session.get.call_count, 1)
                self.fetcher._build_session.assert_not_called()

    def test_a_server_error_is_neither_retried_nor_rotated(self):
        self._answer(503, text="Service unavailable")
        with self.assertRaises((ScholarError, HTTPError)):
            self.fetcher._get(URL)
        self.assertEqual(self.session.get.call_count, 1)
        self.fetcher._build_session.assert_not_called()

    def test_retry_after_pauses_for_the_server_delay_on_errors_and_redirects(self):
        for status in (503, 302):
            with self.subTest(status=status):
                self.fetcher._blocked_until = 0.0
                self.session.get.reset_mock()
                self._answer(status, headers={"Retry-After": "12", "Location": URL + "&hl=en"},
                             text="")
                with mock.patch.object(gs.time, "monotonic", return_value=1000.0):
                    with self.assertRaises((ScholarError, HTTPError)):
                        self.fetcher._get(URL)
                    self.assertEqual(self.fetcher._blocked_until, 1012.0)
                self.assertEqual(self.session.get.call_count, 1)

    def test_a_long_retry_after_date_survives_restart(self):
        wall = 1794000000
        self._answer(429, headers={"Retry-After": formatdate(wall + 900, usegmt=True)}, text="")
        self.session.cookies.get_dict.return_value = {}
        self.fetcher._save_state = GoogleScholarFetcher._save_state.__get__(self.fetcher)
        with (mock.patch.object(gs.time, "time", return_value=wall),
              mock.patch.object(gs.time, "monotonic", return_value=1000.0)):
            with self.assertRaises(ScholarError):
                self.fetcher._get(URL)
            self.assertEqual(self.fetcher._blocked_until, 1900.0)

        with (mock.patch.object(gs.time, "time", return_value=wall + 60),
              mock.patch.object(gs.time, "monotonic", return_value=2000.0)):
            resumed = GoogleScholarFetcher(
                cache_path=Path(self._tmp.name) / "restart.db", delay=0.0)
            try:
                self.assertEqual(resumed._blocked_until, 2840.0)
            finally:
                resumed.close_cache()

    def test_a_same_origin_canonical_redirect_is_followed_explicitly(self):
        target = URL + "&hl=en"
        self.session.get.side_effect = [
            self._response(302, headers={"Location": target.removeprefix(gs.SCHOLAR_BASE)}, text=""),
            self._response(200, target),
        ]
        self.assertEqual(self.fetcher._get(URL).text, RESULTS)
        self.assertEqual([c.args[0] for c in self.session.get.call_args_list], [URL, target])
        self.assertTrue(all(c.kwargs["allow_redirects"] is False
                            for c in self.session.get.call_args_list))

    def test_challenge_or_external_redirects_stop_without_following(self):
        for target in (SORRY, "/sorry/index", "https://example.test/search",
                       "http://scholar.google.com/scholar?q=Brown"):
            with self.subTest(target=target):
                self.fetcher._blocked_until = 0.0
                self.session.get.reset_mock()
                self._answer(302, headers={"Location": target}, text="")
                with self.assertRaises(ScholarError):
                    self.fetcher._get(URL)
                self.assertGreater(self.fetcher._blocked_until, time.monotonic())
                self.assertEqual(self.session.get.call_count, 1)

    def test_a_chain_of_canonical_redirects_is_bounded(self):
        chain = [URL + f"&start={i}" for i in range(12)]
        self.session.get.side_effect = [
            self._response(302, source, headers={"Location": target}, text="")
            for source, target in zip([URL] + chain[:-1], chain)
        ]
        with self.assertRaises(ScholarError):
            self.fetcher._get(URL)
        self.assertLess(self.session.get.call_count, len(chain))

    def test_a_request_waiting_behind_a_refusal_is_skipped(self):
        entered = threading.Event()
        release = threading.Event()
        second_started = threading.Event()
        second_sent = threading.Event()
        other = URL + "&hl=en"

        def send(url, **kwargs):
            if url == other:
                second_sent.set()
            entered.set()
            if not release.wait(5):
                raise AssertionError("the first request was not released")
            return self._response(429, url, text="")

        def ask_second():
            second_started.set()
            return self.fetcher._get(other)

        self.session.get.side_effect = send
        with ThreadPoolExecutor(max_workers=2) as pool:
            first = pool.submit(self.fetcher._get, URL)
            try:
                self.assertTrue(entered.wait(5))
                second = pool.submit(ask_second)
                self.assertTrue(second_started.wait(5))
                self.assertFalse(second_sent.wait(0.1))
            finally:
                release.set()
            for request in (first, second):
                with self.assertRaises(ScholarError):
                    request.result(timeout=5)
        self.assertEqual(self.session.get.call_count, 1)


class FirefoxFirstTests(_FetcherFixture):
    def test_warmup_skips_a_block_and_prefers_the_extension(self):
        with mock.patch("scholar_extension.warm", return_value=True) as extension:
            self.fetcher._blocked_until = time.monotonic() + 60
            self.fetcher.warm_browser()
            extension.assert_not_called()
            self.fetcher._blocked_until = 0
            self.fetcher.warm_browser()
            extension.assert_called_once()
            self.fetcher._browser_usable.assert_not_called()
            self.session.get.assert_not_called()

    def test_firefox_warmup_reuses_driver_and_defers_first_navigation(self):
        browser = sb.ScholarBrowser()
        browser._driver = driver = mock.Mock()
        browser._needs_seed = True
        with mock.patch.object(browser, "_seed_cookies") as seed:
            browser.warm()
            seed.assert_not_called()
            driver.get.assert_not_called()
            self.assertIs(browser._ensure_driver(), driver)
            self.assertIs(browser._ensure_driver(), driver)
            seed.assert_called_once_with(driver)
        browser.close()

    def test_browser_switch_is_immediate_but_repeating_in_firefox_waits(self):
        f = self.fetcher
        f._delay = 3.0
        f._extension_usable.return_value = True
        clock = [100.0]

        def advance(seconds):
            clock[0] += seconds

        f._extension_get.side_effect = lambda url: advance(10)
        with (mock.patch.object(gs.time, "monotonic", side_effect=lambda: clock[0]),
              mock.patch.object(gs.time, "sleep", side_effect=advance) as sleep,
              mock.patch.object(gs.random, "uniform", return_value=1.0)):
            self.assertEqual(f._get(URL).text, RESULTS)
            sleep.assert_not_called()
            f._extension_usable.return_value = False
            self.assertEqual(f._get(URL).text, RESULTS)
        sleep.assert_called_once_with(3.0)
        self.assertEqual(f._browser_get.call_count, 2)

    def test_overlapping_searches_share_a_browser_request(self):
        entered = threading.Event()
        joined = threading.Event()
        release = threading.Event()

        def fetch(url, solve):
            entered.set()
            self.assertTrue(release.wait(5))
            return gs._BrowserResponse(RESULTS, URL)

        self.fetcher._browser_get.side_effect = fetch
        with ThreadPoolExecutor(max_workers=2) as pool:
            first = pool.submit(self.fetcher._get, URL)
            try:
                self.assertTrue(entered.wait(5))
                pending = self.fetcher._pending_requests[(URL, False)]
                original_result = pending.result

                def wait_for_page():
                    joined.set()
                    return original_result()

                with mock.patch.object(pending, "result", wait_for_page):
                    second = pool.submit(self.fetcher._get, URL)
                    self.assertTrue(joined.wait(5))
            finally:
                release.set()
            self.assertIs(first.result(timeout=5), second.result(timeout=5))
        self.fetcher._browser_get.assert_called_once()

    def test_the_first_page_comes_from_firefox_without_http(self):
        self.assertEqual(self.fetcher._get(URL).text, RESULTS)
        self.fetcher._browser_get.assert_called_once_with(URL, solve=True)
        self.session.get.assert_not_called()

    def test_later_searches_still_use_firefox(self):
        for words in ("first search", "second search", "third search"):
            self.assertEqual(len(self.fetcher.search_cases(words, allow_db_fallback=False)), 1)
        self.assertEqual(self.fetcher._browser_get.call_count, 3)
        self.session.get.assert_not_called()

    def test_an_unanswered_captcha_cools_down_without_using_http(self):
        self.fetcher._browser_get.return_value = None
        with self.assertRaises(ScholarError):
            self.fetcher._get(URL)
        with self.assertRaises(ScholarError):
            self.fetcher._get(URL)
        self.fetcher._browser_get.assert_called_once_with(URL, solve=True)
        self.assertGreater(self.fetcher._blocked_until, time.monotonic())
        self.session.get.assert_not_called()

    def test_losing_firefox_after_a_success_does_not_enable_http(self):
        self.fetcher._get(URL)
        self.fetcher._browser_usable.return_value = False
        self.fetcher._browser_get.return_value = None
        with self.assertRaises(ScholarError):
            self.fetcher._get(URL)
        self.session.get.assert_not_called()

    def test_a_check_for_a_newer_version_puts_no_captcha_to_the_reader(self):
        self.fetcher._get(URL, once=True)
        self.fetcher._browser_get.assert_called_once_with(URL, solve=False)
        self.session.get.assert_not_called()

    def test_a_block_page_from_firefox_is_not_returned_as_an_empty_search(self):
        self.fetcher._browser_get.return_value = gs._BrowserResponse(
            '<html><div id="gs_res_ccl"></div></html>', URL)
        with self.assertRaises(ScholarError):
            self.fetcher._get(URL)
        self.fetcher._browser_get.assert_called_once_with(URL, solve=True)
        self.session.get.assert_not_called()

    def test_recovery_clears_the_cooldown_for_a_following_cached_copy_check(self):
        self.fetcher._blocked_until = time.monotonic() + 60
        with self.assertRaises(ScholarError):
            self.fetcher._get(URL, once=True)
        self.fetcher._browser_get.assert_not_called()
        self.fetcher._get(URL)
        self.assertEqual(self.fetcher._blocked_until, 0.0)
        self.fetcher._get(URL, once=True)
        self.assertEqual(self.fetcher._browser_get.call_args_list, [
            mock.call(URL, solve=True), mock.call(URL, solve=False)])
        self.session.get.assert_not_called()


# ---------------------------------------------------------------------------
# Chrome or Edge, where the GetCases extension is: where the CAPTCHA goes
# ---------------------------------------------------------------------------


class ExtensionBrowserTests(_FetcherFixture):
    """With the extension in Chrome or Edge, a CAPTCHA is put to the reader
    there rather than in a Firefox window."""

    def setUp(self):
        super().setUp()
        f = self.fetcher
        f._extension_usable.return_value = True
        f._extension_get.return_value = gs._BrowserResponse(RESULTS, URL)
        f._browser_get.return_value = None     # the hidden Firefox challenged

    def test_the_extension_goes_first_without_firefox_or_http(self):
        self.fetcher._browser_get.return_value = gs._BrowserResponse(RESULTS, URL)
        resp = self.fetcher._get(URL)
        self.fetcher._browser_get.assert_not_called()
        self.fetcher._extension_get.assert_called_once_with(URL)
        self.session.get.assert_not_called()
        self.assertEqual(resp.text, RESULTS)

    def test_the_extension_goes_first_when_firefox_is_unavailable(self):
        self.fetcher._browser_usable.return_value = False
        self.assertEqual(self.fetcher._get(URL).text, RESULTS)
        self.fetcher._extension_get.assert_called_once_with(URL)
        self.session.get.assert_not_called()

    def test_an_unanswered_extension_cools_down_without_using_http(self):
        self.fetcher._extension_get.return_value = None
        with self.assertRaises(ScholarError):
            self.fetcher._get(URL)
        self.assertGreater(self.fetcher._blocked_until, time.monotonic())
        self.session.get.assert_not_called()

    def test_a_failed_extension_does_not_enable_http_after_disconnect(self):
        self.fetcher._browser_usable.return_value = False
        self.fetcher._extension_get.return_value = None
        with self.assertRaises(ScholarError):
            self.fetcher._get(URL)
        self.fetcher._extension_usable.return_value = False
        self.fetcher._blocked_until = 0.0
        with self.assertRaises(ScholarError):
            self.fetcher._get(URL)
        self.fetcher._extension_get.assert_called_once_with(URL)
        self.session.get.assert_not_called()

    def test_an_extension_only_cached_copy_check_skips_network(self):
        self.fetcher._browser_usable.return_value = False
        with self.assertRaises(ScholarError):
            self.fetcher._get(URL, once=True)
        self.fetcher._extension_get.assert_not_called()
        self.fetcher._browser_get.assert_not_called()
        self.session.get.assert_not_called()

    def test_a_quiet_request_goes_to_an_extension_that_shows_nothing(self):
        self.fetcher._extension_get_quietly = mock.Mock(
            return_value=gs._BrowserResponse(RESULTS, URL))
        with mock.patch("scholar_extension.listening", return_value=True):
            self.assertEqual(self.fetcher._get(URL, once=True, quiet=True)
                             .text, RESULTS)
        self.fetcher._extension_get_quietly.assert_called_once_with(URL)
        self.fetcher._extension_get.assert_not_called()
        # An extension from before quiet errands would show a CAPTCHA.
        self.fetcher._browser_usable.return_value = False
        with mock.patch("scholar_extension.listening", return_value=False), \
                self.assertRaises(ScholarError):
            self.fetcher._get(URL, once=True, quiet=True)
        self.fetcher._extension_get.assert_not_called()
        self.session.get.assert_not_called()

    def test_a_quiet_request_that_fails_begins_no_cooldown(self):
        self.fetcher._extension_get_quietly = mock.Mock(return_value=None)
        with mock.patch("scholar_extension.listening", return_value=True), \
                self.assertRaises(ScholarError):
            self.fetcher._get(URL, once=True, quiet=True)
        self.assertEqual(self.fetcher._get(URL).text, RESULTS)

    def test_a_cached_copy_check_uses_silent_firefox_with_both_available(self):
        self.fetcher._browser_get.return_value = gs._BrowserResponse(RESULTS, URL)
        self.assertEqual(self.fetcher._get(URL, once=True).text, RESULTS)
        self.fetcher._extension_get.assert_not_called()
        self.fetcher._browser_get.assert_called_once_with(URL, solve=False)
        self.session.get.assert_not_called()

    def test_a_failed_extension_falls_through_to_firefox(self):
        self.fetcher._extension_get.return_value = None
        self.fetcher._browser_get.return_value = gs._BrowserResponse(RESULTS, URL)
        self.assertEqual(self.fetcher._get(URL).text, RESULTS)
        self.fetcher._extension_get.assert_called_once_with(URL)
        self.fetcher._browser_get.assert_called_once_with(URL, solve=True)
        self.session.get.assert_not_called()

    def test_an_extension_error_falls_through_to_firefox(self):
        self.fetcher._extension_get.side_effect = OSError("bridge disconnected")
        self.fetcher._browser_get.return_value = gs._BrowserResponse(RESULTS, URL)
        self.assertEqual(self.fetcher._get(URL).text, RESULTS)
        self.fetcher._browser_get.assert_called_once_with(URL, solve=True)
        self.session.get.assert_not_called()

    def test_a_cooling_down_extension_does_not_skip_firefox(self):
        self.fetcher._blocked_until = time.monotonic() + 60
        self.fetcher._extension_get.return_value = None
        self.fetcher._browser_get.return_value = gs._BrowserResponse(RESULTS, URL)
        self.assertEqual(self.fetcher._get(URL).text, RESULTS)
        self.fetcher._browser_get.assert_called_once_with(URL, solve=True)
        self.assertEqual(self.fetcher._blocked_until, 0.0)

    def test_a_later_extension_block_falls_through_to_firefox(self):
        for words in ("first search", "second search", "third search"):
            self.assertEqual(len(self.fetcher.search_cases(words, allow_db_fallback=False)), 1)
        self.assertEqual(self.fetcher._extension_get.call_count, 3)
        self.fetcher._browser_get.assert_not_called()
        self.fetcher._extension_get.return_value = gs._BrowserResponse(
            '<div id="gs_res_ccl"></div>', URL)
        self.fetcher._browser_get.return_value = gs._BrowserResponse(RESULTS, URL)
        found = self.fetcher.search_cases("later search", allow_db_fallback=False)
        self.assertEqual(len(found), 1)
        self.assertEqual(self.fetcher._extension_get.call_count, 4)
        self.fetcher._browser_get.assert_called_once()
        self.session.get.assert_not_called()


# ---------------------------------------------------------------------------
# The browser: the window the reader answers the CAPTCHA in
# ---------------------------------------------------------------------------


class _WebDriverException(Exception):
    pass


class _TimeoutException(_WebDriverException):
    pass


CLOSED = object()   # the reader closed the window


class _FakeDriver:
    """A Firefox whose page moves on, a step at a time, as the reader works
    at the CAPTCHA — one step each time the app looks in on it."""

    def __init__(self, *states, routes=None, cookies=()):
        self.states = list(states)
        self.routes = dict(routes or {})
        self.cookies = list(cookies)
        self.got = []
        self.scripts = []
        self.added = []
        self.quit_called = False

    def _state(self):
        state = self.states[0]
        if state is CLOSED:
            raise _WebDriverException("Browsing context has been discarded")
        return state

    def get(self, url):
        self.got.append(url)
        if url in self.routes:
            self.states = [self.routes[url]]

    @property
    def current_url(self):
        return self._state()[0]

    @property
    def page_source(self):
        return self._state()[1]

    def execute_script(self, script, *args):
        self._state()
        self.scripts.append(args)
        if len(self.states) > 1:
            self.states.pop(0)

    def get_cookies(self):
        return list(self.cookies)

    def find_elements(self, by, selector):
        return gs.BeautifulSoup(self.page_source, "html.parser").select(selector)

    def add_cookie(self, row):
        self.added.append(row)

    def quit(self):
        self.quit_called = True


class _BrowserFixture(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        profile_patch = mock.patch.object(sb, "_PROFILE_DIR", Path(self._tmp.name))
        profile_patch.start()
        self.addCleanup(profile_patch.stop)
        exc = types.ModuleType("selenium.common.exceptions")
        exc.WebDriverException = _WebDriverException
        exc.TimeoutException = _TimeoutException
        by = types.ModuleType("selenium.webdriver.common.by")
        by.By = SimpleNamespace(CSS_SELECTOR="css selector")
        modules = {"selenium": types.ModuleType("selenium"),
                   "selenium.common": types.ModuleType("selenium.common"),
                   "selenium.common.exceptions": exc,
                   "selenium.webdriver.common.by": by}
        for patcher in (mock.patch.dict(sys.modules, modules),
                        mock.patch.object(sb.time, "sleep"),
                        mock.patch.object(sb, "on_step", None)):
            patcher.start()
            self.addCleanup(patcher.stop)
        self.browser = sb.ScholarBrowser()
        self.addCleanup(self.browser.close)
        self.browser._await_content = lambda driver, wait_for: None
        self.drivers = []
        self.started = []    # True for a hidden Firefox, False for a window

        def ensure(headless=True):
            if self.browser._driver is None:
                self.browser._driver = self.drivers.pop(0)
                self.started.append(headless)
            return self.browser._driver

        self.browser._ensure_driver = ensure

    def _challenged_hidden(self):
        return _FakeDriver((URL, CHALLENGE))


class _NativeBrowserFixture(_BrowserFixture):
    def setUp(self):
        super().setUp()
        self.cookie = {"name": "GOOGLE_ABUSE_EXEMPTION", "value": "cleared",
                       "domain": ".google.com", "path": "/"}
        self.hidden = self._challenged_hidden()
        self.resumed = _FakeDriver((URL, RESULTS), cookies=[self.cookie])
        self.drivers = [self.hidden, self.resumed]
        self.process = mock.Mock()
        self.process.poll.return_value = 0
        self.launch = mock.Mock(return_value=self.process)
        for patcher in (mock.patch.object(sb, "_firefox_binary", return_value="firefox.exe"),
                        mock.patch.object(sb.subprocess, "Popen", self.launch),
                        mock.patch.object(sb, "FirefoxHandoff", side_effect=OSError("helper unavailable")),
                        mock.patch.object(sb, "_google_cookie_rows", return_value=[self.cookie])):
            patcher.start()
            self.addCleanup(patcher.stop)


class CaptchaWindowTests(_NativeBrowserFixture):
    def test_a_flat_refusal_opens_no_window(self):
        self.hidden.states = [(SORRY, REFUSAL)]
        with self.assertRaises(gs.scholar_pages.Refused):
            self.browser.fetch(URL, solve=True)
        self.launch.assert_not_called()

    def test_refused_in_the_ordinary_firefox_it_is_closed(self):
        helper = mock.Mock(result=None, refused=True)
        helper.start.return_value = 12345
        helper.ready.wait.return_value = True
        self.process.poll.return_value = None
        with mock.patch.object(sb, "FirefoxHandoff", return_value=helper), \
                self.assertRaises(gs.scholar_pages.Refused):
            self.browser.fetch(URL, solve=True)
        helper.finish.assert_called_once_with(self.process)
        self.assertIsNone(self.browser._manual_process)
        self.assertEqual(self.browser._solve_after, 0.0)

    def test_native_results_are_returned_and_cookies_saved_without_a_retry(self):
        helper = mock.Mock()
        helper.start.return_value = 12345
        helper.result = (RESULTS, URL)
        helper.cookies = [self.cookie]
        helper.ready.wait.return_value = True
        self.process.poll.return_value = None

        def finish(process):
            self.assertEqual(sb.ScholarBrowser._load_cookies(), [self.cookie])
            self.assertIs(process, self.process)
            return True

        helper.finish.side_effect = finish
        with mock.patch.object(sb, "FirefoxHandoff", return_value=helper):
            self.assertEqual(self.browser.fetch(URL, solve=True), (RESULTS, URL))
        self.assertEqual(self.started, [True])
        self.assertIsNone(self.browser._manual_process)
        helper.finish.assert_called_once_with(self.process)
        helper.close.assert_called_once_with()
        self.assertEqual(self.launch.call_args.args[0][-1], "-silent")
        self.assertNotIn(URL, self.launch.call_args.args[0])
        self.assertEqual(self.launch.call_args.kwargs["env"]["MOZ_APP_SILENT_START"], "1")

    def test_failed_windowless_startup_reopens_the_visible_manual_fallback(self):
        helper = mock.Mock()
        helper.start.return_value = 12345
        helper.install.side_effect = OSError("helper failed to start")
        helper.started.is_set.return_value = False
        helper.stop_startup.return_value = True
        bootstrap = mock.Mock()
        self.launch.side_effect = [bootstrap, self.process]
        with mock.patch.object(sb, "FirefoxHandoff", return_value=helper):
            self.assertEqual(self.browser.fetch(URL, solve=True), (RESULTS, URL))
        self.assertEqual(self.launch.call_args_list[0].args[0][-1], "-silent")
        self.assertEqual(self.launch.call_args_list[1].args[0][-1], URL)
        self.assertNotIn("MOZ_APP_SILENT_START", self.launch.call_args_list[1].kwargs["env"])
        helper.stop_startup.assert_called_once_with(bootstrap)
        helper.close.assert_called_once_with()

    def test_native_helper_leaves_an_unanswered_captcha_open(self):
        helper = mock.Mock(result=None, refused=False)
        helper.start.return_value = 12345
        self.process.poll.return_value = None
        with mock.patch.object(sb, "FirefoxHandoff", return_value=helper), \
                mock.patch.object(sb, "_SOLVE_TIMEOUT", 0):
            with self.assertRaises(sb.BrowserBlocked):
                self.browser.fetch(URL, solve=True)
        helper.finish.assert_not_called()
        self.process.terminate.assert_not_called()
        helper.close.assert_called_once_with()

    def test_firefox_escalates_a_later_unrecognized_block_to_the_manual_window(self):
        self.hidden.states = [(URL, RESULTS)]
        self.assertEqual(self.browser.fetch(URL, solve=True), (RESULTS, URL))
        self.launch.assert_not_called()
        self.hidden.states = [(URL, '<html><div id="gs_res_ccl"></div></html>')]
        self.assertFalse(self.browser._content_ready(self.hidden, "#gs_res_ccl, .gs_r"))
        self.assertEqual(self.browser.fetch(URL, solve=True), (RESULTS, URL))
        self.launch.assert_called_once()

    def test_a_cookie_only_in_the_results_url_is_used_after_the_window_closes(self):
        cleared = _cleared_url()

        def launch(*args, **kwargs):
            _write_session(sb._PROFILE_DIR / "manual" / "sessionstore.jsonlz4",
                           _session_state(cleared))
            return self.process

        self.launch.side_effect = launch
        self.resumed.routes[cleared] = (cleared, RESULTS)
        self.resumed.cookies = []  # Google did not persist its exemption.
        self.assertEqual(self.browser.fetch(URL, solve=True), (RESULTS, cleared))
        self.assertEqual(self.resumed.got, [cleared])
        self.assertEqual(self.browser._earned[0]["value"], "ID=synthetic:TM=123:C=r:S=example")
        self.assertIn("GOOGLE_ABUSE_EXEMPTION", [c["name"] for c in sb.ScholarBrowser._load_cookies()])

    def test_an_already_solved_url_is_recovered_after_an_app_restart(self):
        cleared = _cleared_url()
        _write_session(sb._PROFILE_DIR / "manual" / "sessionstore.jsonlz4",
                       _session_state(cleared, closed=True))
        ready = _FakeDriver((cleared, RESULTS), cookies=[])
        self.drivers = [ready]
        self.assertEqual(self.browser.fetch(URL, solve=True), (RESULTS, cleared))
        self.assertEqual(ready.got, [cleared])
        self.assertEqual(self.started, [True])
        self.launch.assert_not_called()
        self.assertEqual(self.browser._earned[0]["value"], "ID=synthetic:TM=123:C=r:S=example")

    def test_the_captcha_window_is_never_controlled_by_selenium(self):
        self.browser.fetch(URL, solve=True)
        self.assertEqual(self.started, [True, True])
        args = self.launch.call_args.args[0]
        self.assertEqual(args[0], "firefox.exe")
        self.assertIn("-no-remote", args)
        self.assertEqual(args[args.index("-profile") + 1],
                         str(sb._PROFILE_DIR / "manual"))
        self.assertEqual(args[-1], URL)
        self.assertNotIn("-marionette", args)
        self.assertNotIn("-headless", args)
        if sb.os.name == "nt":
            self.assertIn("-wait-for-browser", args)

    def test_the_selenium_profile_is_not_used_for_the_manual_window(self):
        self.browser.fetch(URL, solve=True)
        preferences = (sb._PROFILE_DIR / "manual" / "user.js").read_text()
        self.assertNotIn("webdriver", preferences)
        self.assertNotIn("marionette", preferences)
        self.assertNotIn("remote.", preferences)

    def test_automation_environment_is_not_inherited(self):
        with mock.patch.dict(sb.os.environ, {"MOZ_AUTOMATION": "1", "MOZ_HEADLESS": "1",
                                             "MOZ_MARIONETTE": "1", "MOZ_HEADLESS_WIDTH": "800"}):
            self.browser.fetch(URL, solve=True)
        env = self.launch.call_args.kwargs["env"]
        for key in ("MOZ_AUTOMATION", "MOZ_HEADLESS", "MOZ_MARIONETTE", "MOZ_HEADLESS_WIDTH"):
            self.assertNotIn(key, env)

    def test_no_automated_retry_while_the_user_is_answering(self):
        count = 0

        def poll():
            nonlocal count
            count += 1
            self.assertEqual(self.started, [True])
            self.assertTrue(self.hidden.quit_called)
            return None if count < 3 else 0

        self.process.poll.side_effect = poll
        self.browser.fetch(URL, solve=True)
        self.assertEqual(self.resumed.got, [URL])
        self.assertEqual(self.started, [True, True])

    def test_the_requested_page_is_returned_after_a_manual_solve(self):
        self.browser._before_retry = mock.Mock()
        self.assertEqual(self.browser.fetch(URL, solve=True), (RESULTS, URL))
        # Opening the manual browser and then resuming in the driver both
        # revisit the original query.
        self.assertEqual(self.browser._before_retry.call_count, 2)

    def test_cleared_cookies_replace_the_old_automation_cookie(self):
        self.hidden.cookies = [dict(self.cookie, value="old")]
        original_ensure = self.browser._ensure_driver

        def ensure(headless=True):
            if self.started:
                self.assertEqual(self.browser._earned, [self.cookie])
            return original_ensure(headless)

        self.browser._ensure_driver = ensure
        self.browser.fetch(URL, solve=True)
        self.assertEqual(self.browser._earned, [self.cookie])

    def test_session_state_survives_a_new_browser_instance(self):
        self.browser.fetch(URL, solve=True)
        restarted = sb.ScholarBrowser()
        self.addCleanup(restarted.close)
        self.assertEqual(restarted._earned, [self.cookie])

    def test_subsequent_fetch_reuses_the_cleared_session(self):
        self.browser.fetch(URL, solve=True)
        self.assertEqual(self.browser.fetch(URL, solve=True), (RESULTS, URL))
        self.assertEqual(self.started, [True, True])
        self.launch.assert_called_once()

    def test_the_app_explains_the_manual_handoff(self):
        told = []
        with mock.patch.object(sb, "on_step", told.append):
            self.browser.fetch(URL, solve=True)
        self.assertEqual(len(told), 1)
        self.assertIn("ordinary Firefox window", told[0])
        self.assertIn("close that window", told[0])

    def test_a_navigation_timeout_can_still_return_loaded_results(self):
        def get(url):
            raise _TimeoutException()

        self.resumed.get = get
        self.assertEqual(self.browser.fetch(URL, solve=True), (RESULTS, URL))

    def test_no_results_is_still_a_successful_solve(self):
        empty = "<html><body>Your search did not match any articles.</body></html>"
        self.resumed.states = [(URL, empty)]
        self.assertEqual(self.browser.fetch(URL, solve=True), (empty, URL))

    def test_a_blank_retry_is_not_a_successful_solve(self):
        self.resumed.states = [(URL, "<html></html>")]
        with self.assertRaises(sb.BrowserBlocked):
            self.browser.fetch(URL, solve=True)

    def test_without_solve_no_manual_window_opens(self):
        with self.assertRaises(sb.BrowserBlocked):
            self.browser.fetch(URL)
        self.launch.assert_not_called()
        self.assertEqual(self.started, [True])


class UnansweredTests(_NativeBrowserFixture):
    def setUp(self):
        super().setUp()
        self.resumed.states = [(SORRY, CHALLENGE)]

    def test_an_unanswered_window_gives_up_and_snoozes(self):
        with self.assertRaises(sb.BrowserBlocked):
            self.browser.fetch(URL, solve=True)
        self.assertIsNone(self.browser._driver)
        self.assertGreater(self.browser._solve_after, time.monotonic())
        self.drivers = [self._challenged_hidden()]
        with self.assertRaises(sb.BrowserBlocked):
            self.browser.fetch(URL, solve=True)
        self.launch.assert_called_once()

    def test_a_new_window_can_open_after_the_snooze(self):
        with self.assertRaises(sb.BrowserBlocked):
            self.browser.fetch(URL, solve=True)
        self.browser._solve_after = time.monotonic() - 1
        self.resumed.states = [(URL, RESULTS)]
        self.drivers = [self._challenged_hidden(), self.resumed]
        self.assertEqual(self.browser.fetch(URL, solve=True), (RESULTS, URL))
        self.assertEqual(self.launch.call_count, 2)

    def test_timeout_leaves_the_manual_window_with_the_user(self):
        self.process.poll.return_value = None
        with mock.patch.object(sb, "_SOLVE_TIMEOUT", 0):
            with self.assertRaises(sb.BrowserBlocked):
                self.browser.fetch(URL, solve=True)
        self.process.terminate.assert_not_called()
        self.process.kill.assert_not_called()
        self.assertEqual(self.started, [True])
        self.assertGreater(self.browser._solve_after, time.monotonic())

    def test_an_open_timed_out_window_is_not_reopened_or_automated(self):
        self.process.poll.return_value = None
        with mock.patch.object(sb, "_SOLVE_TIMEOUT", 0):
            with self.assertRaises(sb.BrowserBlocked):
                self.browser.fetch(URL, solve=True)
        self.browser._solve_after = 0
        with self.assertRaises(sb.BrowserBlocked):
            self.browser.fetch(URL, solve=True)
        self.launch.assert_called_once()
        self.assertEqual(self.started, [True])

    def test_a_late_solve_is_imported_when_the_user_closes_the_window(self):
        self.process.poll.return_value = None
        with mock.patch.object(sb, "_SOLVE_TIMEOUT", 0):
            with self.assertRaises(sb.BrowserBlocked):
                self.browser.fetch(URL, solve=True)
        self.process.poll.return_value = 0
        self.resumed.states = [(URL, RESULTS)]
        self.assertEqual(self.browser.fetch(URL, solve=True), (RESULTS, URL))
        self.assertEqual(self.browser._earned, [self.cookie])
        self.launch.assert_called_once()

    def test_no_window_where_firefox_cannot_be_opened(self):
        self.launch.side_effect = OSError("could not launch Firefox")
        with self.assertRaises(sb.BrowserBlocked):
            self.browser.fetch(URL, solve=True)
        self.assertGreater(self.browser._solve_after, time.monotonic())
        self.assertEqual(self.started, [True])


class EarnedCookiesTests(unittest.TestCase):
    """What answering earned leads the cookies the hidden Firefox starts with."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        patcher = mock.patch.object(sb, "_PROFILE_DIR", Path(tmp.name))
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_they_go_in_ahead_of_the_user_s_own(self):
        browser = sb.ScholarBrowser()
        self.addCleanup(browser.close)
        browser._earned = [{"name": "GOOGLE_ABUSE_EXEMPTION", "value": "new",
                            "domain": ".google.com", "path": "/"}]
        own = [{"name": "GOOGLE_ABUSE_EXEMPTION", "value": "old",
                "domain": ".google.com", "path": "/", "secure": True},
               {"name": "NID", "value": "n", "domain": ".google.com",
                "path": "/", "secure": True}]
        driver = _FakeDriver(("https://scholar.google.com/", HOME))
        with mock.patch.object(sb, "_google_cookie_rows", return_value=own):
            browser._seed_cookies(driver)
        self.assertEqual([(c["name"], c["value"]) for c in driver.added],
                         [("GOOGLE_ABUSE_EXEMPTION", "new"), ("NID", "n")])

    def test_the_persistent_profile_also_beats_an_older_borrowed_cookie(self):
        browser = sb.ScholarBrowser()
        self.addCleanup(browser.close)
        fresh = {"name": "GOOGLE_ABUSE_EXEMPTION", "value": "new",
                 "domain": ".google.com", "path": "/"}
        stale = dict(fresh, value="old")
        driver = _FakeDriver((URL, RESULTS), cookies=[fresh])
        with mock.patch.object(sb, "_google_cookie_rows", return_value=[stale]):
            browser._seed_cookies(driver)
        self.assertEqual(driver.added, [fresh])

    def test_cookie_scope_expiry_and_flags_are_preserved(self):
        browser = sb.ScholarBrowser()
        self.addCleanup(browser.close)
        live = {"name": "GOOGLE_ABUSE_EXEMPTION", "value": "new",
                "domain": "scholar.google.com", "path": "/scholar",
                "expiry": int(time.time()) + 3600, "secure": True,
                "httpOnly": True, "sameSite": "Lax"}
        other_path = dict(live, path="/", value="other-path")
        driver = _FakeDriver((URL, RESULTS), cookies=[
            live, dict(live, value="old"), other_path,
            dict(live, name="expired", expiry=1),
            dict(live, domain="notgoogle.com"),
        ])
        browser._remember_cookies(driver)
        self.assertEqual(browser._earned, [live, other_path])
        self.assertEqual(sb.ScholarBrowser._load_cookies(), [live, other_path])

    def test_a_corrupt_cookie_file_does_not_disable_firefox(self):
        (sb._PROFILE_DIR / "scholar_cookies.json").write_text("{bad json")
        browser = sb.ScholarBrowser()
        self.addCleanup(browser.close)
        self.assertEqual(browser._earned, [])

    def test_a_redirected_homepage_still_allows_scholar_scoped_cookies(self):
        browser = sb.ScholarBrowser()
        self.addCleanup(browser.close)
        cookie = {"name": "GOOGLE_ABUSE_EXEMPTION", "value": "new",
                  "domain": "scholar.google.com", "path": "/"}
        browser._earned = [cookie]
        robots = "https://scholar.google.com/robots.txt"
        driver = _FakeDriver((SORRY, CHALLENGE), routes={robots: (robots, "User-agent: *")})
        with mock.patch.object(sb, "_google_cookie_rows", return_value=[]):
            browser._seed_cookies(driver)
        self.assertEqual(driver.got, ["https://scholar.google.com/", robots])
        self.assertEqual(driver.added, [cookie])

    def test_expired_persisted_cookies_are_not_replayed(self):
        (sb._PROFILE_DIR / "scholar_cookies.json").write_text(json.dumps([
            {"name": "GOOGLE_ABUSE_EXEMPTION", "value": "old",
             "domain": ".google.com", "path": "/", "expiry": 1}]))
        self.assertEqual(sb.ScholarBrowser._load_cookies(), [])

    def test_manual_clearance_is_read_from_the_sqlite_wal(self):
        browser = sb.ScholarBrowser()
        self.addCleanup(browser.close)
        profile = browser._prepare_manual_profile()
        db = profile / "cookies.sqlite"
        con = sqlite3.connect(db)
        self.addCleanup(con.close)
        con.execute("PRAGMA journal_mode=WAL")
        con.execute("PRAGMA wal_autocheckpoint=0")
        con.execute("CREATE TABLE moz_cookies (name TEXT, value TEXT, host TEXT, "
                    "path TEXT, isSecure INTEGER, expiry INTEGER, updateTime INTEGER)")
        con.commit()
        con.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        con.executemany("INSERT INTO moz_cookies VALUES (?, ?, ?, ?, ?, ?, ?)", [
            ("GOOGLE_ABUSE_EXEMPTION", "old-partition", ".google.com", "/", 1,
             int(time.time() + 3600) * 1000, 1),
            ("GOOGLE_ABUSE_EXEMPTION", "fresh", ".google.com", "/", 1,
             int(time.time() + 3600) * 1000, 2),
            ("expired", "expired", ".google.com", "/", 1, 1, 3),
            ("unrelated", "not-google", "notgoogle.com", "/", 1,
             int(time.time() + 3600) * 1000, 4),
        ])
        con.commit()  # Keep this connection open, like a running Firefox.
        self.assertTrue(Path(str(db) + "-wal").is_file())
        browser._earned = [{"name": "GOOGLE_ABUSE_EXEMPTION", "value": "stale",
                            "domain": ".google.com", "path": "/"}]
        browser._import_manual_cookies()
        self.assertEqual(len(browser._earned), 1)
        self.assertEqual(browser._earned[0]["value"], "fresh")
        self.assertEqual(browser._earned[0]["domain"], ".google.com")
        self.assertTrue(browser._earned[0]["secure"])
        self.assertLess(browser._earned[0]["expiry"], time.time() + 3700)
        self.assertEqual(sb.ScholarBrowser._load_cookies(), browser._earned)


class SessionClearanceTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def test_mozilla_lz4_session_preserves_the_url_and_cookie_assignment(self):
        cleared = _cleared_url()
        state = _session_state(cleared)
        _write_session(self.root / "sessionstore.jsonlz4", state)
        loaded = sb._read_firefox_session(self.root)
        rows, resume = sb._session_clearance(loaded, URL)
        self.assertEqual(resume, cleared)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["domain"], ".google.com")
        self.assertEqual(rows[0]["path"], "/")
        self.assertEqual(rows[0]["value"], "ID=synthetic:TM=123:C=r:S=example")
        self.assertTrue(rows[0]["secure"])
        self.assertGreater(rows[0]["expiry"], time.time())

    def test_expired_clearance_is_never_replayed(self):
        self.assertEqual(sb._session_clearance(_session_state(_cleared_url(expires=1)), URL),
                         ([], ""))

    def test_other_cookie_assignments_are_not_taken(self):
        url = URL + "&" + urlencode({"google_abuse": "SID=unrelated; domain=google.com"})
        self.assertEqual(sb._session_clearance(_session_state(url), URL), ([], ""))

    def test_clearance_cannot_change_the_requested_search(self):
        cleared = _cleared_url(URL.replace("as_sdt=4", "as_sdt=2006"))
        rows, resume = sb._session_clearance(_session_state(cleared), URL)
        self.assertEqual(len(rows), 1)  # Still a usable Google cookie.
        self.assertEqual(resume, "")

    def test_offsite_domains_and_insecure_urls_are_rejected(self):
        for url in (_cleared_url(domain="evil.example"),
                    _cleared_url().replace("https://", "http://"),
                    _cleared_url().replace("scholar.google.com", "notgoogle.com"),
                    _cleared_url().replace("scholar.google.com", "scholar.google.com:444")):
            with self.subTest(url=url.split("&google_abuse")[0]):
                self.assertEqual(sb._session_clearance(_session_state(url), URL), ([], ""))

    def test_corrupt_latest_session_can_fall_back_to_a_valid_recovery_file(self):
        (self.root / "sessionstore.jsonlz4").write_bytes(b"mozLz40\0\x20\x00\x00\x00broken")
        state = _session_state(_cleared_url())
        backup = self.root / "sessionstore-backups" / "recovery.jsonlz4"
        _write_session(backup, state)
        sb.os.utime(self.root / "sessionstore.jsonlz4", (200, 200))
        sb.os.utime(backup, (100, 100))
        self.assertEqual(sb._read_firefox_session(self.root), state)

    def test_a_current_empty_session_does_not_reuse_an_old_solved_session(self):
        current = self.root / "sessionstore.jsonlz4"
        backup = self.root / "sessionstore-backups" / "previous.jsonlz4"
        _write_session(current, {"windows": []})
        _write_session(backup, _session_state(_cleared_url()))
        sb.os.utime(current, (200, 200))
        sb.os.utime(backup, (100, 100))
        self.assertEqual(sb._read_firefox_session(self.root), {"windows": []})

    def test_oversized_lz4_output_is_rejected_before_decompression(self):
        (self.root / "sessionstore.jsonlz4").write_bytes(
            b"mozLz40\0" + (sb._MAX_SESSION_BYTES + 1).to_bytes(4, "little"))
        self.assertEqual(sb._read_firefox_session(self.root), {})


class FirefoxBinaryTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        patcher = mock.patch.object(sb, "_store_binary", None)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_the_store_launcher_is_resolved_to_the_actual_browser(self):
        import eng_rep_pdf

        alias = self.root / "firefox.exe"
        alias.touch()
        package = self.root / "Mozilla.Firefox_159_x64"
        real = package / "VFS" / "ProgramFiles" / "Firefox Package Root" / "firefox.exe"
        real.parent.mkdir(parents=True)
        real.write_bytes(b"firefox")
        reply = SimpleNamespace(returncode=0, stdout=str(package) + "\n")
        with mock.patch.object(eng_rep_pdf, "_firefox_exe", return_value=str(alias)), \
                mock.patch.object(sb.subprocess, "run", return_value=reply) as run, \
                mock.patch.object(sb.os, "name", "nt"):
            self.assertEqual(sb._firefox_binary(), str(real))
            self.assertEqual(sb._firefox_binary(), str(real))
        self.assertEqual(run.call_count, 1)

    def test_a_normal_firefox_binary_needs_no_package_query(self):
        import eng_rep_pdf

        real = self.root / "firefox.exe"
        real.write_bytes(b"firefox")
        with mock.patch.object(eng_rep_pdf, "_firefox_exe", return_value=str(real)), \
                mock.patch.object(sb.subprocess, "run") as run:
            self.assertEqual(sb._firefox_binary(), str(real))
        run.assert_not_called()

    def test_an_unresolvable_store_launcher_is_unavailable(self):
        with mock.patch.object(sb.subprocess, "run", side_effect=OSError()):
            self.assertIsNone(sb._store_firefox_binary())


class ChallengeDetectionTests(unittest.TestCase):
    def test_results_are_not_a_challenge(self):
        self.assertFalse(sb._challenged(URL, RESULTS))

    def test_the_challenge_reads_as_one(self):
        self.assertTrue(sb._challenged(URL, CHALLENGE))
        self.assertTrue(sb._challenged(SORRY, ""))


if __name__ == "__main__":
    unittest.main()
