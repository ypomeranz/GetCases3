"""English Reports scans are fetched through the browsers the reader picks,
in the reader's order (Settings ▸ English Reports Browsers…): by default
the app's own built-in browser first, which fetches the scan itself and
brings its window forward when CloudFlare's check wants the reader; then
the clearance the GetCases extension handed over from Chrome or Edge; then
Firefox's.  Nothing here goes to the network or starts a browser.
"""

import os
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import commonlii_window
import eng_rep_pdf

os.environ.setdefault("GETCASES_SKIP_DEPENDENCY_PROMPT", "1")
try:  # the app itself needs tkinter, which a headless run may not have
    import tkinter as tk
    from tkinter import ttk
    import courtlistener_gui as gui
    import app_settings
    import eng_rep_window
    import load_watch
    import settings_dialogs
except Exception:  # pragma: no cover - depends on the machine
    gui = None

WEB = "https://www.commonlii.org/uk/cases/EngR/1854/296.html"
PDF = "https://www.commonlii.org/uk/cases/EngR/1854/296.pdf"
SCAN = b"%PDF-1.3 the scan"


def _display_available() -> bool:
    if gui is None:
        return False
    try:
        root = tk.Tk()
    except tk.TclError:
        return False
    root.destroy()
    return True


class _Routes(unittest.TestCase):
    """A cache of the test's own; every route usable, none reachable."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="engrep_routes_"))
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.cleared = mock.Mock(side_effect=self._cleared)
        self.answers = {}           # route -> bytes or an exception
        for name, kwargs in (
                ("CACHE_DIR", {"new": self.tmp / "cache"}),
                ("builtin_available", {"return_value": True}),
                ("deps_present", {"return_value": True}),
                ("firefox_available", {"return_value": True}),
                ("extension_browsers", {"return_value": []}),
                ("fetch_builtin", {"return_value": SCAN}),
                ("fetch_cleared", {"new": self.cleared})):
            p = mock.patch.object(eng_rep_pdf, name, **kwargs)
            p.start()
            self.addCleanup(p.stop)

    def _cleared(self, url, site, *, referer, web_url, browsers):
        (route,) = browsers
        self.assertEqual((url, referer, web_url), (PDF, WEB, WEB))
        answer = self.answers.get(route, eng_rep_pdf.CloudflareChallenge(WEB))
        if isinstance(answer, Exception):
            raise answer
        return answer

    def tried(self):
        return [c.kwargs["browsers"][0] for c in self.cleared.call_args_list]


class OrderTests(_Routes):

    def test_the_built_in_browser_is_tried_first_by_default(self):
        self.assertEqual(eng_rep_pdf.ROUTES, ("builtin", "extension", "firefox"))
        self.assertEqual(eng_rep_pdf.fetch_pdf(1854, 296, WEB), SCAN)
        eng_rep_pdf.fetch_builtin.assert_called_once_with(
            WEB, PDF, show=False, say=None)
        self.assertEqual(self.tried(), [])
        self.assertTrue(eng_rep_pdf.is_cached(1854, 296))

    def test_one_that_cannot_get_the_scan_passes_it_on(self):
        eng_rep_pdf.fetch_builtin.return_value = None    # check closed
        self.answers["firefox"] = SCAN
        self.assertEqual(eng_rep_pdf.fetch_pdf(1854, 296, WEB), SCAN)
        self.assertEqual(self.tried(), ["extension", "firefox"])

    def test_the_reader_s_order_is_followed(self):
        self.answers["firefox"] = SCAN
        eng_rep_pdf.fetch_pdf(1854, 296, WEB,
                              routes=("firefox", "builtin", "extension"))
        self.assertEqual(self.tried(), ["firefox"])
        eng_rep_pdf.fetch_builtin.assert_not_called()

    def test_a_browser_turned_off_is_not_asked(self):
        with self.assertRaises(eng_rep_pdf.CloudflareChallenge):
            eng_rep_pdf.fetch_pdf(1854, 296, WEB,
                                  routes=("extension", "firefox"))
        eng_rep_pdf.fetch_builtin.assert_not_called()

    def test_nor_one_not_installed(self):
        eng_rep_pdf.builtin_available.return_value = False
        self.answers["extension"] = SCAN
        eng_rep_pdf.fetch_pdf(1854, 296, WEB)
        eng_rep_pdf.fetch_builtin.assert_not_called()

    def test_the_window_in_sight_when_asked_for(self):
        say = mock.Mock()
        eng_rep_pdf.fetch_pdf(1854, 296, WEB, routes=("builtin",), show=True,
                              say=say)
        eng_rep_pdf.fetch_builtin.assert_called_once_with(
            WEB, PDF, show=True, say=say)

    def test_a_saved_scan_needs_no_browser(self):
        eng_rep_pdf.fetch_pdf(1854, 296, WEB)
        eng_rep_pdf.fetch_builtin.reset_mock()
        self.assertEqual(eng_rep_pdf.fetch_pdf(1854, 296, WEB), SCAN)
        eng_rep_pdf.fetch_builtin.assert_not_called()

    def test_an_origin_error_ends_the_search(self):
        # Another browser would be answered the same.
        eng_rep_pdf.fetch_builtin.side_effect = eng_rep_pdf.OriginError(404)
        with self.assertRaises(eng_rep_pdf.OriginError):
            eng_rep_pdf.fetch_pdf(1854, 296, WEB)
        self.assertEqual(self.tried(), [])

    def test_the_check_reported_names_the_clearance_refused(self):
        eng_rep_pdf.fetch_builtin.return_value = None
        self.answers["extension"] = eng_rep_pdf.CloudflareChallenge(
            WEB, "Mozilla/5.0 … Chrome/155.0.0.0", "Chrome")
        with self.assertRaises(eng_rep_pdf.CloudflareChallenge) as cm:
            eng_rep_pdf.fetch_pdf(1854, 296, WEB)
        self.assertEqual(cm.exception.refused_by, "Chrome")
        self.assertEqual(self.tried(), ["extension", "firefox"])

    def test_the_reader_giving_up_stops_the_search(self):
        eng_rep_pdf.fetch_builtin.return_value = None
        with mock.patch.object(eng_rep_pdf, "stopped", lambda: True):
            with self.assertRaises(eng_rep_pdf.CloudflareChallenge):
                eng_rep_pdf.fetch_pdf(1854, 296, WEB)
        eng_rep_pdf.fetch_builtin.assert_not_called()
        self.assertEqual(self.tried(), [])

    def test_with_no_browser_to_fetch_through_the_caller_links_out(self):
        eng_rep_pdf.builtin_available.return_value = False
        with self.assertRaises(eng_rep_pdf.FetchUnavailable):
            eng_rep_pdf.fetch_pdf(1854, 296, WEB, routes=("builtin",))


class CanFetchTests(unittest.TestCase):

    def _can(self, routes, *, builtin=False, deps=True, firefox=False):
        with mock.patch.object(eng_rep_pdf, "builtin_available",
                               return_value=builtin), \
                mock.patch.object(eng_rep_pdf, "deps_present",
                                  return_value=deps), \
                mock.patch.object(eng_rep_pdf, "firefox_available",
                                  return_value=firefox), \
                mock.patch.object(eng_rep_pdf, "extension_browsers",
                                  return_value=[]), \
                mock.patch.object(eng_rep_pdf, "_browser_clearances",
                                  return_value=[]):
            return eng_rep_pdf.can_fetch(routes)

    def test_the_built_in_browser_needs_no_curl_cffi(self):
        self.assertTrue(self._can(("builtin",), builtin=True, deps=False))
        self.assertFalse(self._can(("firefox",), builtin=True, deps=False,
                                   firefox=True))

    def test_only_the_routes_turned_on_count(self):
        self.assertFalse(self._can(("extension", "firefox"), builtin=True))
        self.assertTrue(self._can(("extension", "firefox"), firefox=True))
        self.assertFalse(self._can(("builtin", "extension"), firefox=True))


class BuiltinFetchTests(unittest.TestCase):
    """What eng_rep_pdf makes of the built-in browser's answers."""

    def setUp(self):
        self.browser = mock.Mock()
        p = mock.patch.object(eng_rep_pdf, "_builtin_browser",
                              return_value=self.browser)
        p.start()
        self.addCleanup(p.stop)

    def test_the_scan(self):
        self.browser.fetch.return_value = SCAN
        self.assertEqual(eng_rep_pdf.fetch_builtin(WEB, PDF), SCAN)
        args, kwargs = self.browser.fetch.call_args
        self.assertEqual(args, (WEB, PDF))
        self.assertFalse(kwargs["show"])

    def test_a_refusal_is_an_origin_error(self):
        self.browser.fetch.side_effect = commonlii_window.Refused(404)
        with self.assertRaises(eng_rep_pdf.OriginError) as cm:
            eng_rep_pdf.fetch_builtin(WEB, PDF)
        self.assertEqual(cm.exception.status, 404)

    def test_no_scan_passes_it_on(self):
        for exc in (commonlii_window.NoScan("The CommonLII window was closed"),
                    commonlii_window.Unavailable("no Qt")):
            self.browser.fetch.side_effect = exc
            self.assertIsNone(eng_rep_pdf.fetch_builtin(WEB, PDF))

    def test_its_steps_go_to_the_load_and_to_the_window(self):
        said, stepped = [], []

        def fetch(page, scan, *, show, on_step, stopped):
            on_step("Pass the check")
            self.assertFalse(stopped())
            return SCAN

        self.browser.fetch.side_effect = fetch
        with mock.patch.object(eng_rep_pdf, "on_step", stepped.append):
            eng_rep_pdf.fetch_builtin(WEB, PDF, say=said.append)
        self.assertEqual(said, ["Pass the check"])
        self.assertEqual(stepped, ["Pass the check"])


class _Pipe:
    """The parent's end of the pipe to the browser's process."""

    def __init__(self, replies):
        self.replies = list(replies)
        self.sent = []

    def send(self, message):
        self.sent.append(message)

    def poll(self, _timeout=0):
        return bool(self.replies)

    def recv(self):
        return self.replies.pop(0)


class BrowserProcessTests(unittest.TestCase):
    """commonlii_window's parent end, with the process stood in for."""

    def _browser(self, replies):
        browser = commonlii_window.CommonLIIBrowser(Path(tempfile.gettempdir())
                                                    / "unused-profile")
        pipe = _Pipe(replies)
        browser._connect = lambda: pipe
        browser._proc = mock.Mock(pid=4242)
        self.addCleanup(browser._cancel_idle)
        return browser, pipe

    def test_the_scan_comes_back_and_each_stage_is_told(self):
        browser, pipe = self._browser([("challenge", None), ("passed", None),
                                       ("downloading", None), ("scan", SCAN)])
        steps = []
        with mock.patch.object(commonlii_window, "_allow_foreground") as allow:
            self.assertEqual(browser.fetch(WEB, PDF, on_step=steps.append),
                             SCAN)
        # It may bring its window to the front: the reader is in the app.
        allow.assert_called_once_with(4242)
        self.assertEqual(pipe.sent, [("fetch", WEB, PDF, True, False)])
        self.assertEqual(steps, [commonlii_window.STEPS[k] for k in (
            "start", "challenge", "passed", "downloading")])
        self.assertIn("pass it in the GetCases browser window", steps[1])

    def test_an_http_error_is_a_refusal(self):
        browser, _pipe = self._browser([("refused", 404)])
        with mock.patch.object(commonlii_window, "_allow_foreground"):
            with self.assertRaises(commonlii_window.Refused) as cm:
                browser.fetch(WEB, PDF)
        self.assertEqual(cm.exception.status, 404)

    def test_a_check_left_unanswered_is_no_scan(self):
        browser, _pipe = self._browser([("challenge", None), (
            "blocked", "The CommonLII window was closed before the check "
                       "was passed")])
        with mock.patch.object(commonlii_window, "_allow_foreground"):
            with self.assertRaises(commonlii_window.NoScan) as cm:
                browser.fetch(WEB, PDF)
        self.assertNotIsInstance(cm.exception, commonlii_window.Refused)
        self.assertIn("closed", str(cm.exception))

    def test_the_reader_giving_up_closes_the_window(self):
        browser, pipe = self._browser([])
        real_send = pipe.send

        def send(message):
            real_send(message)
            if message == ("cancel",):
                pipe.replies.append(("blocked", "The reader stopped waiting"))

        pipe.send = send
        with mock.patch.object(commonlii_window, "_allow_foreground"):
            with self.assertRaises(commonlii_window.NoScan):
                browser.fetch(WEB, PDF, stopped=lambda: True, show=True)
        self.assertEqual(pipe.sent, [("fetch", WEB, PDF, True, True),
                                     ("cancel",)])

    def test_kept_for_the_next_scan_then_let_go(self):
        browser, _pipe = self._browser([("scan", SCAN)])
        browser._conn = _pipe            # what _connect would have kept
        with mock.patch.object(commonlii_window, "_allow_foreground"):
            browser.fetch(WEB, PDF)
        self.assertIsNotNone(browser._idle)
        self.assertEqual(browser._idle.interval, commonlii_window.IDLE_CLOSE)
        with mock.patch.object(browser, "close") as close:
            browser._close_if_idle()
        close.assert_called_once_with()


@unittest.skipIf(gui is None, "courtlistener_gui needs tkinter")
class SettingsTests(unittest.TestCase):

    def _settings(self, cfg):
        with mock.patch.object(app_settings, "load_config",
                               return_value=cfg):
            return (app_settings.load_routes("engrep", eng_rep_pdf.ROUTES),
                    eng_rep_window.eng_rep_routes())

    def test_by_default_every_browser_in_the_default_order(self):
        (order, off), routes = self._settings({})
        self.assertEqual(order, ["builtin", "extension", "firefox"])
        self.assertEqual(off, set())
        self.assertEqual(routes, ("builtin", "extension", "firefox"))

    def test_the_reader_s_order_and_those_turned_off(self):
        (order, off), routes = self._settings({
            "engrep_route_order": ["firefox", "nonsense", "extension"],
            "engrep_routes_off": ["extension", "nonsense"]})
        # A browser the saved order leaves out goes at the end.
        self.assertEqual(order, ["firefox", "extension", "builtin"])
        self.assertEqual(off, {"extension"})
        self.assertEqual(routes, ("firefox", "builtin"))

    def test_scholar_s_settings_are_its_own(self):
        (order, _off), _routes = self._settings({
            "scholar_route_order": ["firefox", "extension", "builtin"],
            "scholar_routes_off": ["builtin"]})
        self.assertEqual(order, ["builtin", "extension", "firefox"])

    def test_the_dialog_saves_them(self):
        app = mock.Mock()
        config = {"theme": "kept"}
        with mock.patch.object(app_settings, "load_config",
                               side_effect=lambda: config), \
                mock.patch.object(app_settings, "save_config",
                                  side_effect=config.update), \
                mock.patch.object(eng_rep_pdf, "builtin_available",
                                  return_value=True), \
                mock.patch.object(settings_dialogs,
                                  "_order_browsers") as dialog:
            settings_dialogs.choose_eng_rep_browsers(app)
            (_app, source, routes, _names), given = dialog.call_args
            self.assertEqual((source, routes), ("engrep", eng_rep_pdf.ROUTES))
            self.assertTrue(given["builtin"])
            app_settings.save_routes(
                source, ["extension", "builtin", "firefox"], ["firefox"])
            given["saved"]()
        self.assertEqual(config, {
            "theme": "kept",
            "engrep_route_order": ["extension", "builtin", "firefox"],
            "engrep_routes_off": ["firefox"]})
        app._status_var.set.assert_called_with(
            "English Reports: Chrome or Edge (GetCases extension), then "
            "GetCases built-in browser")

    def test_scholar_s_old_setting_still_turns_its_browser_off(self):
        old = {"scholar_background_browser": False}
        with mock.patch.object(app_settings, "load_config",
                               side_effect=lambda: dict(old)), \
                mock.patch.object(app_settings, "save_config") as save:
            routes = ("builtin", "extension", "firefox")
            self.assertEqual(app_settings.load_routes("scholar", routes),
                             (list(routes), {"builtin"}))
            app_settings.save_routes("scholar", routes, [])
        save.assert_called_once_with({"scholar_route_order": list(routes),
                                      "scholar_routes_off": []})

    def test_the_load_watch_hears_the_built_in_browser(self):
        self.assertIs(eng_rep_pdf.on_step, load_watch.load_step)
        self.assertIs(eng_rep_pdf.stopped, load_watch.load_given_up)


@unittest.skipIf(gui is None, "courtlistener_gui needs tkinter")
class WindowFetchTests(unittest.TestCase):
    """The scan window fetches through the reader's browsers."""

    def _window(self):
        win = object.__new__(eng_rep_window.EngRepPdfWindow)
        win._app = None
        win._case = mock.Mock(year=1854, num=296, web_url=WEB)
        win._status_var, win._watch = mock.Mock(), None
        win._post = lambda fn, *args: fn(*args)
        win._need_clearance = mock.Mock()
        return win

    def _fetch(self, win, **kwargs):
        class Inline:
            def __init__(self, target=None, daemon=None):
                self.target = target

            def start(self):
                self.target()

        with mock.patch.object(gui.threading, "Thread", Inline), \
                mock.patch.object(eng_rep_pdf, "fetch_pdf", side_effect=
                                  eng_rep_pdf.CloudflareChallenge(WEB)) as fetch:
            win._fetch(**kwargs)
        return fetch

    def test_in_the_reader_s_order(self):
        win = self._window()
        with mock.patch.object(eng_rep_window, "eng_rep_routes",
                               return_value=("firefox", "builtin")):
            fetch = self._fetch(win)
        args, kwargs = fetch.call_args
        self.assertEqual(args, (1854, 296, WEB))
        self.assertEqual(kwargs["routes"], ("firefox", "builtin"))
        self.assertFalse(kwargs["show"])
        # What the built-in browser is doing shows in the window's status.
        kwargs["say"]("Pass the check")
        win._status_var.set.assert_called_with("Pass the check")
        win._need_clearance.assert_called_once_with(WEB, "", "")

    def test_asked_for_in_the_built_in_browser(self):
        win = self._window()
        win._fetch = mock.Mock()
        win._fetch_in_builtin()
        win._fetch.assert_called_once_with(routes=("builtin",), show=True)


def _buttons(widget) -> list:
    found = []
    for child in widget.winfo_children():
        if isinstance(child, ttk.Button):
            found.append(str(child.cget("text")))
        found += _buttons(child)
    return found


def _labels(widget) -> list:
    out = []
    for child in widget.winfo_children():
        if isinstance(child, ttk.Label):
            out.append(str(child.cget("text")))
        out.extend(_labels(child))
    return out


@unittest.skipUnless(_display_available(), "needs a display for Tk")
class PanelTests(unittest.TestCase):
    """The CloudFlare panel offers the reader's browsers, in their order."""

    def setUp(self):
        self.root = tk.Tk()
        self.root.withdraw()
        self.addCleanup(self.root.destroy)
        win = object.__new__(eng_rep_window.EngRepPdfWindow)
        win._app = None
        win._case = mock.Mock(web_url=WEB)
        win._body = ttk.Frame(self.root)
        win._win, win._status_var = mock.Mock(), mock.Mock()
        win._reveal = mock.Mock()
        win._watch_for_clearance = mock.Mock()
        win._fetch = mock.Mock()
        self.win = win
        for name, value in (("firefox_available", True),
                            ("extension_browsers", []),
                            ("builtin_available", True)):
            p = mock.patch.object(eng_rep_pdf, name, return_value=value)
            p.start()
            self.addCleanup(p.stop)

    def _panel(self, routes):
        with mock.patch.object(eng_rep_window, "eng_rep_routes", return_value=routes):
            self.win._need_clearance(WEB)
        return _buttons(self.win._body), _labels(self.win._body)[0]

    def test_the_built_in_browser_first_by_default(self):
        buttons, text = self._panel(eng_rep_pdf.ROUTES)
        self.assertEqual(buttons, ["Open in GetCases Browser",
                                   "Open in Firefox", "Retry",
                                   "Open in browser instead"])
        self.assertIn("click “Open in GetCases Browser” (or “Open in "
                      "Firefox”)", text)

    def test_its_button_opens_the_page_there_in_sight(self):
        with mock.patch.object(eng_rep_window, "eng_rep_routes",
                               return_value=eng_rep_pdf.ROUTES):
            self.win._need_clearance(WEB)
            button = next(b for b in _all_buttons(self.win._body)
                          if b.cget("text") == "Open in GetCases Browser")
            button.invoke()
        self.win._fetch.assert_called_once_with(routes=("builtin",),
                                                show=True)
        self.assertIsNone(self.win._clearance_watch)
        self.win._status_var.set.assert_called_with(
            "Opening the page in the GetCases Browser — pass the check "
            "there, and the scan loads here then.")

    def test_in_the_reader_s_order(self):
        buttons, text = self._panel(("firefox", "builtin"))
        self.assertEqual(buttons[:2], ["Open in Firefox",
                                       "Open in GetCases Browser"])
        self.assertIn("click “Open in Firefox” (or “Open in GetCases "
                      "Browser”)", text)

    def test_only_the_browsers_turned_on(self):
        buttons, _text = self._panel(("builtin",))
        self.assertNotIn("Open in Firefox", buttons)
        buttons, _text = self._panel(("extension", "firefox"))
        self.assertNotIn("Open in GetCases Browser", buttons)

    def test_not_when_it_is_not_installed(self):
        eng_rep_pdf.builtin_available.return_value = False
        buttons, _text = self._panel(eng_rep_pdf.ROUTES)
        self.assertEqual(buttons, ["Open in Firefox", "Retry",
                                   "Open in browser instead"])


def _all_buttons(widget) -> list:
    found = []
    for child in widget.winfo_children():
        if isinstance(child, ttk.Button):
            found.append(child)
        found += _all_buttons(child)
    return found


if __name__ == "__main__":
    unittest.main()
