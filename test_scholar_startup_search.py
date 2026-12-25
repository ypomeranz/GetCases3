"""Google Scholar is searched once as the app starts, to find a browser
that gets its pages, so the reader's first search goes straight to it.

The search goes through the browsers in the reader's order, putting no
CAPTCHA to the reader, until one returns the page; that one is tried first
from then on, and those that failed go last.  Chrome or Edge is sent the
search as a quiet errand: the extension (1.5.4 on) closes the page rather
than bring a CAPTCHA to the front, and says it declined; an older extension
is not sent it.  The order found is dropped once its first browser fails a
lookup or the reader changes the order in Settings.  Settings ▸ Warm Up
Google Scholar at Startup turns the search off (it is on by default).
"""

import ast
import pathlib
import threading
import time
import unittest
from unittest import mock

import browser_bridge
import courtlistener_gui
import eng_rep_pdf
import google_scholar as gs
import scholar_access
import scholar_browser as sb
import scholar_extension
from test_browser_extension import _Bridge
from test_scholar_captcha import BOOKS, CHALLENGE, RESULTS, URL, _FetcherFixture

SCHOLAR = "https://scholar.google.com/scholar?q=Marbury+v.+Madison&as_sdt=2006"
CHROME = eng_rep_pdf.ExtensionBrowser("Chrome", r"C:\chrome.exe", "Default",
                                      1.0)


class StartupSearchTests(_FetcherFixture):
    def setUp(self):
        super().setUp()
        patcher = mock.patch.object(gs.scholar_window, "available",
                                    return_value=True)
        patcher.start()
        self.addCleanup(patcher.stop)
        f = self.fetcher
        f.routes = gs.SCHOLAR_ROUTES        # built-in, extension, Firefox
        self.window = f._window_browser = mock.Mock()
        self.window.fetch.return_value = RESULTS, URL
        f._mark_browser_working = mock.Mock()   # leave the saved state be

    def _wall_builtin(self):
        self.window.fetch.side_effect = gs.scholar_window.NoPage(
            "Google Scholar wants a signed-in Google account")

    def test_a_browser_that_answers_is_kept_first_and_started(self):
        self.assertEqual(self.fetcher.find_route(), "builtin")
        url = self.window.fetch.call_args.args[0]
        self.assertTrue(url.startswith(gs.SCHOLAR_BASE + "/scholar?q="))
        self.assertIn("as_sdt=2006", url)      # a search of case law
        self.window.fetch.assert_called_once_with(
            url, solve=False, on_step=sb.on_step)
        self.fetcher._browser_get.assert_not_called()
        self.assertEqual(self.fetcher._route_order(), gs.SCHOLAR_ROUTES)
        self.fetcher._mark_browser_working.assert_called_once_with()
        # The reader's search: the same browser, CAPTCHA and all.
        self.assertEqual(self.fetcher._get(URL).text, RESULTS)
        self.window.fetch.assert_called_with(URL, solve=True,
                                             on_step=sb.on_step)

    def test_a_walled_browser_goes_last_and_the_next_one_answers_first(self):
        self._wall_builtin()
        self.assertEqual(self.fetcher.find_route(), "firefox")
        self.fetcher._browser_get.assert_called_once_with(mock.ANY,
                                                          solve=False)
        self.assertEqual(self.fetcher._route_order(),
                         ("firefox", "extension", "builtin"))
        # The reader's first search goes straight to Firefox.
        self.assertEqual(self.fetcher._get(URL).text, RESULTS)
        self.fetcher._browser_get.assert_called_with(URL, solve=True)
        self.assertEqual(self.window.fetch.call_count, 1)

    def test_a_challenged_browser_is_passed_over_without_its_captcha(self):
        self.window.fetch.return_value = CHALLENGE, URL
        self.assertEqual(self.fetcher.find_route(), "firefox")
        self.assertEqual(self.window.fetch.call_args.kwargs["solve"], False)
        self.assertEqual(self.fetcher._route_order()[-1], "builtin")

    def test_a_browser_shown_no_case_law_does_not_count(self):
        self.window.fetch.return_value = BOOKS, URL
        self.assertEqual(self.fetcher.find_route(), "firefox")

    def _extension(self, *, listening=(True,), takes_quiet=True, page=True,
                   warm=True):
        """Chrome or Edge with the extension: whether it is listening (one
        answer per look, the last repeated), whether it takes quiet errands,
        and whether the quiet search gets the page."""
        self.fetcher._extension_usable.return_value = True
        looks = list(listening)

        def is_listening(quiet=False):
            now = looks.pop(0) if len(looks) > 1 else looks[0]
            return now and (takes_quiet or not quiet)

        got = (RESULTS, URL) if page else None
        for name, patcher in (
                ("listening", mock.patch.object(
                    scholar_extension, "listening", side_effect=is_listening)),
                ("warm", mock.patch.object(scholar_extension, "warm",
                                           return_value=warm)),
                ("quietly", mock.patch.object(
                    scholar_extension, "fetch_quietly", return_value=got))):
            setattr(self, name, patcher.start())
            self.addCleanup(patcher.stop)

    def test_chrome_or_edge_getting_the_page_unseen_goes_first(self):
        self._wall_builtin()
        self._extension()
        self.assertEqual(self.fetcher.find_route(), "extension")
        url = self.quietly.call_args.args[0]
        self.assertIn("as_sdt=2006", url)
        self.fetcher._extension_get.assert_not_called()   # (it may show one)
        self.fetcher._browser_get.assert_not_called()
        self.fetcher._mark_browser_working.assert_called_once_with()
        self.assertEqual(self.fetcher._route_order(),
                         ("extension", "firefox", "builtin"))
        # The reader's search: straight to Chrome or Edge, CAPTCHA and all.
        self.fetcher._extension_get.return_value = gs._BrowserResponse(
            RESULTS, URL)
        self.assertEqual(self.fetcher._get(URL).text, RESULTS)
        self.fetcher._extension_get.assert_called_once_with(URL)
        self.assertEqual(self.window.fetch.call_count, 1)

    def test_chrome_or_edge_wanting_a_captcha_goes_last(self):
        self._wall_builtin()
        self._extension(page=False)
        self.assertEqual(self.fetcher.find_route(), "firefox")
        self.quietly.assert_called_once()
        self.assertEqual(self.fetcher._route_order(),
                         ("firefox", "builtin", "extension"))

    def test_chrome_or_edge_is_started_and_its_extension_waited_for(self):
        self._wall_builtin()
        self._extension(listening=(False, False, True))
        self.assertEqual(self.fetcher.find_route(), "extension")
        self.warm.assert_called_once_with()
        self.quietly.assert_called_once()

    def test_an_extension_too_old_for_quiet_errands_is_trusted_as_before(self):
        self._wall_builtin()
        self._extension(takes_quiet=False)
        self.assertEqual(self.fetcher.find_route(), "extension")
        self.quietly.assert_not_called()
        self.fetcher._extension_get.assert_not_called()
        self.assertEqual(self.fetcher._route_order(),
                         ("extension", "firefox", "builtin"))

    def test_an_extension_that_never_looks_in_goes_last(self):
        self._wall_builtin()
        self._extension(listening=(False,))
        with mock.patch.object(gs, "_EXTENSION_WAKE", 0.3):
            self.assertEqual(self.fetcher.find_route(), "firefox")
        self.quietly.assert_not_called()
        self.assertEqual(self.fetcher._route_order(),
                         ("firefox", "builtin", "extension"))

    def test_chrome_or_edge_that_cannot_start_goes_last_too(self):
        self._wall_builtin()
        self._extension(listening=(False,), warm=False)
        self.assertEqual(self.fetcher.find_route(), "firefox")
        self.assertEqual(self.fetcher._route_order(),
                         ("firefox", "builtin", "extension"))

    def test_waiting_for_the_extension_gives_way_to_a_lookup(self):
        self._wall_builtin()
        self._extension(listening=(False,))

        def asked(*a, **kw):
            self.fetcher._asked += 1         # the reader asks meanwhile
            return False

        self.listening.side_effect = asked
        self.assertIsNone(self.fetcher.find_route())
        self.quietly.assert_not_called()
        self.fetcher._browser_get.assert_not_called()

    def test_when_every_browser_fails_nothing_is_held_against_the_reader(self):
        self._wall_builtin()
        self.fetcher._browser_get.return_value = None
        self.assertIsNone(self.fetcher.find_route())
        self.fetcher._browser_get.assert_called_once_with(mock.ANY,
                                                          solve=False)
        self.assertEqual(self.fetcher._blocked_until, 0.0)
        self.assertFalse(self.fetcher.browsers_gave_up())
        self.assertEqual(self.fetcher._route_order(), gs.SCHOLAR_ROUTES)
        self.session.get.assert_not_called()     # never the direct route
        # The reader's search tries every browser, CAPTCHAs and all.
        self.window.fetch.side_effect = None
        self.assertEqual(self.fetcher._get(URL).text, RESULTS)
        self.window.fetch.assert_called_with(URL, solve=True,
                                             on_step=sb.on_step)

    def test_google_refusing_the_network_counts_towards_leaving_it_alone(self):
        self.window.fetch.side_effect = gs.scholar_pages.Refused
        self.fetcher._browser_get.side_effect = gs.scholar_pages.Refused
        self.fetcher.on_blocked = mock.Mock()
        self.assertIsNone(self.fetcher.find_route())
        self.assertIsNotNone(self.fetcher.block())
        self.fetcher.on_blocked.assert_not_called()     # nobody asked yet

    def test_the_browser_found_failing_brings_back_the_readers_order(self):
        self._wall_builtin()
        self.assertEqual(self.fetcher.find_route(), "firefox")
        self.fetcher._browser_get.return_value = None
        self.window.fetch.side_effect = None
        # Firefox fails the reader's search; the next browser answers.
        self.assertEqual(self.fetcher._get(URL).text, RESULTS)
        self.assertEqual(self.fetcher._route_order(), gs.SCHOLAR_ROUTES)

    def test_an_order_changed_in_settings_wins(self):
        self._wall_builtin()
        self.fetcher.find_route()
        self.fetcher.routes = ("builtin", "firefox")
        self.assertEqual(self.fetcher._route_order(), ("builtin", "firefox"))

    def test_it_gives_way_to_a_lookup(self):
        def walled(url, **kw):
            self.fetcher._asked += 1         # the reader asks meanwhile
            raise gs.scholar_window.NoPage("Google Scholar refused the lookup")

        self.window.fetch.side_effect = walled
        self.assertIsNone(self.fetcher.find_route())
        self.fetcher._browser_get.assert_not_called()
        # The lookup waiting for the browsers skips the one just walled off.
        self.assertEqual(self.fetcher._route_order(),
                         ("extension", "firefox", "builtin"))

    def test_a_lookup_counts_as_asked(self):
        asked = self.fetcher._asked
        self.fetcher._get(URL)
        self.assertEqual(self.fetcher._asked, asked + 1)

    def test_no_search_while_requests_cool_down(self):
        self.fetcher._blocked_until = time.monotonic() + 100
        self.assertIsNone(self.fetcher.find_route())
        self.window.fetch.assert_not_called()
        self.fetcher._browser_get.assert_not_called()

    def test_it_keeps_googles_pacing_once(self):
        self._wall_builtin()
        self.fetcher._throttle = mock.Mock()
        self.fetcher.find_route()
        self.fetcher._throttle.assert_called_once_with()

    def test_its_results_answer_the_same_search_later(self):
        self.fetcher.find_route("Brown v. Board of Education")
        results = self.fetcher.search_cases("Brown v. Board of Education")
        self.assertEqual([r.title for r in results],
                         ["Brown v. Board of Education"])
        self.assertEqual(self.window.fetch.call_count, 1)

    def test_without_browsers_it_does_nothing(self):
        self.fetcher.routes = ()
        self.assertIsNone(self.fetcher.find_route())
        self.session.get.assert_not_called()


class QuietErrandBridgeTests(unittest.TestCase):
    """A quiet errand goes only to an extension that says it takes them
    (GET /errand?...&quiet=1); one from before them is never sent one."""

    def setUp(self):
        p = mock.patch.object(browser_bridge, "ERRAND_POLL", 0.3)
        p.start()
        self.addCleanup(p.stop)
        self.b = _Bridge()
        self.addCleanup(self.b.close)
        self.bridge = self.b.bridge

    def ask(self, browser="Chrome", quiet=True):
        status, body, _ = self.b.request(
            f"/errand?browser={browser}" + ("&quiet=1" if quiet else ""))
        self.assertEqual(status, 200)
        return body["errand"]

    def test_an_extension_that_takes_them_is_sent_one_marked_quiet(self):
        errand = self.bridge.errand(SCHOLAR, "Chrome", quiet=True)
        self.assertEqual(self.ask(), {"id": errand.id, "url": SCHOLAR,
                                      "quiet": True})

    def test_an_older_extension_is_never_sent_one(self):
        errand = self.bridge.errand(SCHOLAR, "Chrome", quiet=True)
        self.assertIsNone(self.ask(quiet=False))
        self.assertEqual(errand.state, "queued")
        # Its ordinary errands it still takes, unmarked.
        plain = self.bridge.errand(SCHOLAR, "Chrome")
        self.assertEqual(self.ask(quiet=False), {"id": plain.id,
                                                 "url": SCHOLAR})

    def test_listening_says_which_extensions_take_them(self):
        self.ask("Chrome", quiet=True)
        self.ask("Edge", quiet=False)
        self.assertEqual(self.bridge.listening(), ["Chrome", "Edge"])
        self.assertEqual(self.bridge.listening(quiet=True), ["Chrome"])

    def test_declined_is_how_one_ends_that_needed_the_reader(self):
        events = []
        errand = self.bridge.errand(SCHOLAR, "Chrome", events.append,
                                    quiet=True)
        self.ask()
        with mock.patch.object(browser_bridge, "allow_foreground") as allow:
            for event in ("opened", "declined"):
                self.assertEqual(self.b.request(
                    "/errand", {"id": errand.id, "event": event})[1],
                    {"ok": True})
        allow.assert_not_called()
        self.assertEqual(events, ["taken", "opened", "declined"])
        self.assertIn(errand.state, errand.FINAL)


class QuietErrandSenderTests(unittest.TestCase):
    """The app never opens a quiet page in sight."""

    def test_one_no_extension_takes_is_withdrawn_not_shown(self):
        b = _Bridge()
        self.addCleanup(b.close)
        events = []
        with mock.patch.object(eng_rep_pdf, "_QUIET_ERRAND_TAKEN", 0.2), \
                mock.patch.object(eng_rep_pdf,
                                  "_launch_extension_browser") as launch:
            self.assertTrue(eng_rep_pdf.open_in_extension_browser(
                SCHOLAR, CHROME, b.bridge, events.append, quiet=True))
            for _ in range(100):
                if events:
                    break
                time.sleep(0.05)
        self.assertEqual(events, ["cancelled"])
        launch.assert_not_called()

    def test_without_the_bridge_nothing_is_opened(self):
        with mock.patch.object(eng_rep_pdf,
                               "_launch_extension_browser") as launch:
            self.assertFalse(eng_rep_pdf.open_in_extension_browser(
                SCHOLAR, CHROME, None, quiet=True))
        launch.assert_not_called()


class FetchQuietlyTests(unittest.TestCase):
    """scholar_extension.fetch_quietly: the page if Chrome or Edge gets it
    by itself; nothing shown, and nothing held against the browser, if not."""

    def setUp(self):
        self.bridge = mock.Mock(bound=True)
        self.bridge.listening.return_value = ["Chrome"]
        self.answered = mock.Mock()
        for name, value in (("_identity", None), ("_waiting", {}),
                            ("_open_after", 0.0),
                            ("on_answered", self.answered),
                            ("bridge", self.bridge)):
            p = mock.patch.object(scholar_extension, name, value)
            p.start()
            self.addCleanup(p.stop)
        p = mock.patch.object(eng_rep_pdf, "extension_browsers",
                              return_value=[CHROME])
        p.start()
        self.addCleanup(p.stop)

    def _extension_does(self, then):
        """The extension's part: once the errand is sent, *then* runs."""
        def open_page(url, browser, bridge, on_event, quiet=False):
            self.assertTrue(quiet)
            self.assertIs(browser, CHROME)
            threading.Timer(0.05, then, args=(url, on_event)).start()
            return True
        p = mock.patch.object(eng_rep_pdf, "open_in_extension_browser",
                              side_effect=open_page)
        self.opened = p.start()
        self.addCleanup(p.stop)

    def test_a_page_got_unseen_is_returned(self):
        def hand_over(url, on_event):
            reply = scholar_extension.deliver_page(
                {"url": url, "html": RESULTS})
            self.assertEqual(reply, {"ok": True, "close": True})

        self._extension_does(hand_over)
        self.assertEqual(scholar_extension.fetch_quietly(SCHOLAR, 5),
                         (RESULTS, SCHOLAR))
        self.bridge.listening.assert_called_with(quiet=True)
        # The reader was never in the browser: the app stays where it is.
        self.answered.assert_not_called()

    def test_a_captcha_is_declined_and_the_browser_kept_for_the_reader(self):
        def captcha(url, on_event):
            reply = scholar_extension.deliver_page(
                {"url": url, "html": CHALLENGE})
            self.assertEqual(reply, {"ok": False, "check": True})
            on_event("declined")            # the extension closed it

        self._extension_does(captcha)
        self.assertIsNone(scholar_extension.fetch_quietly(SCHOLAR, 5))
        self.assertEqual(scholar_extension._open_after, 0.0)
        self.assertEqual(scholar_extension._waiting, {})

    def test_only_through_an_extension_that_takes_quiet_errands(self):
        self._extension_does(lambda url, on_event: None)
        self.bridge.listening.return_value = []
        self.assertIsNone(scholar_extension.fetch_quietly(SCHOLAR, 5))
        self.opened.assert_not_called()


class ExtensionWorkerSourceTests(unittest.TestCase):
    """What background.js must say and do for quiet errands (Node, which
    would run it, is not on every machine)."""

    WORKER = (pathlib.Path(__file__).with_name("browser_extension")
              / "src" / "background.js").read_text(encoding="utf-8")

    def _function(self, name):
        start = self.WORKER.index(f"function {name}(")
        return self.WORKER[start:self.WORKER.index("\n}", start)]

    def test_it_says_it_takes_quiet_errands(self):
        self.assertIn("/errand?browser=${browser}&quiet=1",
                      self._function("listenForErrands"))

    def test_a_quiet_errand_is_closed_where_it_would_be_shown(self):
        show = self._function("showErrand")
        self.assertLess(show.index("if (errand.quiet)"),
                        show.index("errand.shown = true"))
        self.assertIn('await finishErrand(errand, "declined")', show)

    def test_a_quiet_errand_gives_up_sooner(self):
        run = self._function("runErrand")
        self.assertIn("async function runErrand({ id, url, quiet })",
                      self.WORKER)
        self.assertIn("quiet ? QUIET_ERRAND_WAIT : ERRAND_LOAD", run)

    def test_the_version_that_does_so(self):
        import json
        manifest = json.loads((pathlib.Path(__file__).with_name(
            "browser_extension") / "manifest.json").read_text(
                encoding="utf-8"))
        version = tuple(int(n) for n in manifest["version"].split("."))
        self.assertGreaterEqual(version, (1, 5, 4))


SRC = pathlib.Path(courtlistener_gui.__file__).read_text(encoding="utf-8")
TREE = ast.parse(SRC)


def _source(name, cls=None):
    nodes = (n for c in TREE.body if isinstance(c, ast.ClassDef)
             and c.name == cls for n in c.body) if cls else iter(TREE.body)
    return ast.get_source_segment(SRC, next(
        n for n in nodes if isinstance(n, ast.FunctionDef) and n.name == name))


class StartupSettingTests(unittest.TestCase):
    def _scholar(self):
        """The app's Google Scholar, its fetcher made already."""
        searched = threading.Event()
        scholar = scholar_access.ScholarAccess(mock.Mock())
        scholar._fetcher = mock.Mock()
        scholar._fetcher.find_route.side_effect = searched.set
        return scholar, searched

    def _with(self, config):
        return mock.patch.object(scholar_access, "load_config",
                                 return_value=config)

    def test_on_by_default_the_app_searches_scholar_as_it_starts(self):
        scholar, searched = self._scholar()
        with self._with({}):
            scholar.at_startup()
        self.assertTrue(searched.wait(5))
        # No second warm-up of the browser while the search starts it.
        with mock.patch.object(scholar_access.threading, "Thread") as thread:
            scholar.warm()
        thread.assert_not_called()

    def test_turned_off_only_the_first_browser_is_prepared(self):
        scholar, searched = self._scholar()
        with self._with({"scholar_startup_search": False}), \
                mock.patch.object(scholar, "warm") as warm:
            scholar.at_startup()
        warm.assert_called_once_with()
        self.assertFalse(searched.wait(0.2))

    def test_the_menu_item_saves_the_setting(self):
        saved = {}
        with self._with({"api_token": "t"}), \
                mock.patch.object(scholar_access, "save_config",
                                  side_effect=saved.update):
            scholar_access.search_at_startup(False)
        self.assertEqual(saved, {"api_token": "t",
                                 "scholar_startup_search": False})

    def test_it_is_on_unless_turned_off(self):
        for config, on in (({}, True), ({"scholar_startup_search": True}, True),
                           ({"scholar_startup_search": False}, False)):
            with self.subTest(config=config), self._with(config):
                self.assertIs(scholar_access.searches_at_startup(), on)

    def test_main_starts_it(self):
        self.assertIn("root.after(1000, app.scholar.at_startup)",
                      _source("main"))


if __name__ == "__main__":
    unittest.main()
