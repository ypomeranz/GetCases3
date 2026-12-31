"""What someone who has just downloaded GetCases meets: Set Up GetCases, the
token noticed as it is copied, the browser extension's folder, and the program
put where it can stay."""

import gc
import json
import os
import sys
import tempfile
import tkinter as tk
import types
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import app_files
import app_settings
import app_updates
import installation
import latex_install
import latex_window
import setup_window
import token_entry
import updater

TOKEN = "0123456789abcdef0123456789abcdef01234567"
OTHER = "f" * 40


class TokenTests(unittest.TestCase):
    def test_a_token_is_known_from_what_surrounds_it(self):
        for text, token in (
                (TOKEN, TOKEN), (f"  {TOKEN}\n", TOKEN),
                (f"Your API token is: {TOKEN}", TOKEN),
                (f"Authorization: Token {TOKEN}", TOKEN),
                (TOKEN[:-1], ""), (TOKEN + "0", ""), ("Roe v. Wade", ""),
                (f"{TOKEN} {OTHER}", ""), (TOKEN + " x" * 400, ""), ("", "")):
            with self.subTest(text=text[:50]):
                self.assertEqual(token_entry.token_in(text), token)

    def test_only_what_is_copied_from_now_on_is_noticed(self):
        window, found = Mock(), []
        window.winfo_exists.return_value = True
        window.clipboard_get.return_value = OTHER       # copied before
        copies = iter(range(100))
        with patch.object(token_entry, "_copies_made",
                          lambda _w: next(copies)):
            watch = token_entry.TokenWatch(window, found.append)
            watch._look()
            self.assertEqual(found, [])
            for copied in ("some words", TOKEN, TOKEN):
                window.clipboard_get.return_value = copied
                watch._look()
            window.clipboard_get.side_effect = tk.TclError
            watch._look()                   # a picture
        self.assertEqual(found, [TOKEN])

    def test_the_clipboard_is_read_only_when_something_was_copied(self):
        window = Mock()
        window.clipboard_get.return_value = ""
        with patch.object(token_entry, "_copies_made", lambda _w: 7):
            watch = token_entry.TokenWatch(window, Mock())
            window.clipboard_get.reset_mock()
            watch._look()
        window.clipboard_get.assert_not_called()


class _Config(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.dir = Path(folder.name)
        self.patch(app_settings, "CONFIG_PATH", self.dir / "config.json")

    def patch(self, target, name, value, **kwargs):
        p = patch.object(target, name, value, **kwargs)
        p.start()
        self.addCleanup(p.stop)

    def package(self):
        """As a packaged GetCases, downloaded to a folder of its own."""
        self.unpacked = self.dir / "_MEI1"
        extension = self.unpacked / app_files.EXTENSION
        (extension / "src").mkdir(parents=True)
        (extension / "manifest.json").write_text('{"version": "2"}', "utf-8")
        (extension / "src" / "a.js").write_text("new", "utf-8")
        self.build("2026-12-24T10:00:00Z")
        self.exe = self.dir / "Downloads" / "GetCases.exe"
        self.exe.parent.mkdir()
        self.exe.write_bytes(b"the new program")
        (self.unpacked / "GetCases-installed.exe").write_bytes(b"to install")
        self.patch(sys, "frozen", True, create=True)
        self.patch(sys, "_MEIPASS", str(self.unpacked), create=True)
        self.patch(sys, "executable", str(self.exe))
        self.patch(app_files, "user_dir", lambda: self.dir / "GetCases")
        env = patch.dict(os.environ, {"LOCALAPPDATA": str(self.dir / "Local")})
        env.start()
        self.addCleanup(env.stop)

    def build(self, when):
        (self.unpacked / "build_info.json").write_text(json.dumps(
            {"version": "2026.12.24", "built": when}), "utf-8")


class SetupWantedTests(_Config):
    def test_until_it_is_done_with(self):
        self.assertTrue(app_settings.setup_wanted(False))
        app_settings.save_setup_done()
        self.assertFalse(app_settings.setup_wanted(False))

    def test_not_for_someone_already_using_it(self):
        self.assertFalse(app_settings.setup_wanted(True))
        app_settings.save_config({"suppress_token_prompt": True})
        self.assertFalse(app_settings.setup_wanted(False))


class ExtensionFolderTests(_Config):
    def setUp(self):
        super().setUp()
        self.package()
        self.folder = self.dir / "GetCases" / app_files.EXTENSION

    def test_it_is_put_where_it_lasts(self):
        self.assertEqual(app_files.put_extension_in_place(), self.folder)
        self.assertEqual((self.folder / "src" / "a.js").read_text(), "new")

    def test_a_new_build_renews_it_and_takes_nothing_out(self):
        app_files.put_extension_in_place()
        (self.folder / "theirs.txt").write_text("kept")
        (self.unpacked / app_files.EXTENSION / "src" / "a.js"
         ).write_text("newer")
        app_files.put_extension_in_place()              # the same build
        self.assertEqual((self.folder / "src" / "a.js").read_text(), "new")
        self.build("2027-01-01T00:00:00Z")
        app_files.put_extension_in_place(only_refresh=True)
        self.assertEqual((self.folder / "src" / "a.js").read_text(), "newer")
        self.assertTrue((self.folder / "theirs.txt").exists())

    def test_it_is_not_made_for_someone_without_it(self):
        app_files.put_extension_in_place(only_refresh=True)
        self.assertFalse(self.folder.exists())


@unittest.skipUnless(sys.platform == "win32", "Windows's own")
class InstallTests(_Config):
    def setUp(self):
        super().setUp()
        self.package()
        self.home = self.dir / "Local" / "Programs" / "GetCases"
        self.links = {}
        self.patch(installation.windows_shell, "folder",
                   lambda which: self.dir / which[:4])

    def installed(self):
        """What is in the program's folder: its program, and its files."""
        return ({p.name for p in self.home.iterdir()},
                (self.home / "GetCases.exe").read_bytes(),
                json.loads((self.home / "_internal" / "build_info.json"
                            ).read_text("utf-8"))["built"])

    def an_older_one(self):
        files = self.home / "_internal"
        files.mkdir(parents=True)
        (self.home / "GetCases.exe").write_bytes(b"old")
        (files / "build_info.json").write_text('{"built": "2025"}')
        (files / "gone.dll").write_bytes(b"old")

    def test_the_program_and_what_it_saved_go_where_they_can_stay(self):
        beside = self.exe.parent / "data"
        beside.mkdir()
        (beside / "opinions.jsonl").write_text("saved")
        self.assertEqual(installation.install(), self.home / "GetCases.exe")
        self.assertEqual(self.installed(), (
            {"GetCases.exe", "_internal"}, b"to install",
            "2026-12-24T10:00:00Z"))
        self.assertFalse(
            (self.home / "_internal" / "GetCases-installed.exe").exists())
        self.assertEqual((self.dir / "GetCases" / "data" / "opinions.jsonl"
                          ).read_text(), "saved")
        self.assertTrue(self.exe.exists())

    def test_opinions_already_there_are_not_written_over(self):
        kept = self.dir / "GetCases" / "data"
        for folder, words in ((kept, "kept"),
                              (self.exe.parent / "data", "beside")):
            folder.mkdir(parents=True)
            (folder / "opinions.jsonl").write_text(words)
        installation.install()
        self.assertEqual((kept / "opinions.jsonl").read_text(), "kept")

    def test_a_later_one_takes_the_place_of_an_older(self):
        self.assertFalse(installation.replaces_installed())     # none there
        self.an_older_one()
        self.assertTrue(installation.replaces_installed())
        installation.install()
        self.assertFalse(installation.replaces_installed())
        self.assertFalse((self.home / "_internal" / "gone.dll").exists())
        self.build("2024-01-01T00:00:00Z")      # an old download, opened
        self.assertFalse(installation.replaces_installed())

    def test_an_old_one_that_will_not_let_go_is_left_whole(self):
        self.an_older_one()
        with patch.object(installation.os, "rename",
                          side_effect=PermissionError("in use")):
            with self.assertRaises(PermissionError):
                installation.install(wait_s=0)
        self.assertEqual(self.installed(), (
            {"GetCases.exe", "_internal"}, b"old", "2025"))

    def test_nor_is_half_of_one_left(self):
        self.an_older_one()
        with patch.object(installation.os, "replace",
                          side_effect=OSError("full")):
            with self.assertRaises(OSError):
                installation.install()
        self.assertEqual(self.installed()[1:], (b"old", "2025"))
        installation.install()                  # what is left is cleared
        self.assertEqual(self.installed()[0], {"GetCases.exe", "_internal"})

    def test_shortcuts(self):
        installation.add_shortcuts(self.exe)
        shell = installation.windows_shell
        for where in (shell.START_MENU, shell.DESKTOP):
            link = self.dir / where[:4] / "GetCases.lnk"
            self.assertIn("GetCases.exe".encode("utf-16-le"),
                          link.read_bytes())
        self.assertFalse(installation.starts_with_windows())
        installation.start_with_windows(True)
        self.assertTrue(installation.starts_with_windows())
        self.assertIn(installation.OUT_OF_SIGHT.encode("utf-16-le"),
                      (self.dir / shell.AT_SIGN_IN[:4] / "GetCases.lnk"
                       ).read_bytes())
        installation.start_with_windows(False)
        installation.start_with_windows(False)
        self.assertFalse(installation.starts_with_windows())


class ReleaseTests(_Config):
    """Check for Updates in a packaged GetCases."""

    def check(self, published, programs=("sha256:x",), version=()):
        self.package()
        with patch.object(updater, "latest_release", return_value={
                "published": published, "url": "u", "version": version,
                "files": [{"digest": digest} for digest in programs]}):
            return app_updates._newer_release().get("url")

    def test_a_later_one_is_offered(self):
        self.assertEqual(self.check("2027-01-01T00:00:00Z"), "u")

    def test_an_earlier_one_is_not(self):
        self.assertIsNone(self.check("2026-12-01T00:00:00Z"))

    def test_nor_this_very_one_published_after_it_was_built(self):
        import hashlib
        own = hashlib.sha256(b"the new program").hexdigest()
        self.assertIsNone(self.check("2027-01-01T00:00:00Z",
                                     [f"sha256:{own}"]))

    def test_the_tag_tells_a_build_of_the_same_day(self):
        later = "2027-01-01T00:00:00Z"
        self.assertIsNone(self.check(later, version=(2026, 12, 24)))

    def test_a_later_tag_is_offered(self):
        self.assertEqual(self.check("2027-01-01T00:00:00Z",
                                    version=(2026, 12, 25)), "u")

    def test_only_a_program_for_this_kind_of_computer_counts(self):
        release = {"tag_name": "v2027.1.2", "published_at": "p",
                   "html_url": "u", "assets": [
                       {"name": "GetCases.exe", "digest": "sha256:w",
                        "size": 7, "browser_download_url": "d"}]}
        with patch.object(updater, "_api_get_json", return_value=release):
            with patch.object(updater.sys, "platform", "win32"):
                self.assertEqual(updater.latest_release(), {
                    "published": "p", "version": (2027, 1, 2), "url": "u",
                    "files": [{"name": "GetCases.exe", "url": "d",
                               "size": 7, "digest": "sha256:w"}]})
            with patch.object(updater.sys, "platform", "darwin"):
                self.assertIsNone(updater.latest_release())

    def test_none_published(self):
        import urllib.error
        with patch.object(updater, "_api_get_json",
                          side_effect=urllib.error.HTTPError(
                              "u", 404, "", None, None)):
            self.assertIsNone(updater.latest_release())
        with patch.object(updater, "_api_get_json",
                          return_value={"assets": []}):
            self.assertIsNone(updater.latest_release())


class GreetTests(unittest.TestCase):
    """One thing at a time: whether to update, then setup or Spotlight."""

    def greet(self, older, answer=False, problem="", setup=False):
        from courtlistener_gui import CourtListenerGUI
        app = Mock()
        app.spotlight.popup = None
        app.post_root = lambda fn, *args: fn(*args)
        app.open_first_window = lambda: CourtListenerGUI.open_first_window(app)

        class Now:
            def __init__(self, target, daemon=None):
                self.start = target

        with patch.multiple(installation, possible=lambda: True,
                            replaces_installed=lambda: older,
                            install=Mock(side_effect=OSError(problem)
                                         if problem else None)), \
                patch.object(app_files, "packaged", lambda: True), \
                patch.object(setup_window, "offer", return_value=setup), \
                patch.object(app_updates.threading, "Thread", Now), \
                patch.multiple(app_updates.messagebox, showinfo=Mock(),
                               showerror=Mock(),
                               askyesno=Mock(return_value=answer)):
            CourtListenerGUI.greet(app)
        return (app.spotlight.toggle.called, app.go_on_installed.called)

    def test_with_nothing_older_there(self):
        self.assertEqual(self.greet(older=False), (True, False))
        self.assertEqual(self.greet(older=False, setup=True), (False, False))

    def test_an_update_goes_on_as_the_installed_one(self):
        self.assertEqual(self.greet(older=True, answer=True), (False, True))

    def test_turned_down_or_failed_this_one_goes_on(self):
        self.assertEqual(self.greet(older=True), (True, False))
        self.assertEqual(self.greet(older=True, answer=True, problem="full"),
                         (True, False))


class SetupWindowTests(_Config):
    def setUp(self):
        super().setUp()
        # Tk objects left in cycles must not be collected on another test's
        # thread, which would wait for this one.
        self.addCleanup(gc.collect)
        try:
            self.root = tk.Tk()
        except tk.TclError as exc:
            self.skipTest(f"no display: {exc}")
        self.root.withdraw()
        self.addCleanup(self.root.destroy)
        self.patch(setup_window.SetupWindow, "_place", lambda _s: None)
        self.patch(setup_window.SetupWindow, "bring_forward", lambda _s: None)
        self.patch(setup_window, "TokenWatch", Mock())
        self.patch(setup_window.eng_rep_pdf, "chromium_installed", lambda: [
            types.SimpleNamespace(name="Chrome"),
            types.SimpleNamespace(name="Edge")])
        self.patch(latex_window, "find_latex_engine", lambda: None)
        self.patch(latex_install, "possible", lambda: True)
        self.patch(latex_install, "megabytes", lambda: 173)
        self.patch(latex_install, "job", latex_install.Install())
        self.bridge = Mock()
        self.bridge.listening.return_value = []
        self.app = types.SimpleNamespace(
            root=self.root, _token_var=tk.StringVar(self.root),
            hotkey=types.SimpleNamespace(live=True, label="Ctrl+Space"),
            browser_clicks=Mock(bridge=self.bridge), typed_lookup=Mock(),
            spotlight=Mock(), go_on_installed=Mock(), post_root=lambda fn, *args: fn(*args))

        class Now:
            """A thread that does its work at once."""

            def __init__(self, target, daemon=None):
                self.start = target

        self.patch(setup_window.threading, "Thread", Now)

    def open(self):
        self.assertTrue(setup_window.offer(self.app))
        return self.app.setup_window

    def said(self, label):
        return label.cget("text")

    def test_it_comes_back_until_it_is_finished_or_turned_away(self):
        self.open().close()
        self.open().close()                     # closed: shown again
        window = self.open()
        window._never.set(True)
        window.close()
        self.assertFalse(setup_window.offer(self.app))

    def test_every_step_can_be_skipped(self):
        window = self.open()
        steps = []
        while window.is_open():
            steps.append(window.step)
            window._forward()
        self.assertEqual(steps, ["welcome", "token", "extension", "latex",
                                 "finish"])
        self.assertFalse(setup_window.offer(self.app))

    def test_a_token_copied_is_tried_and_saved(self):
        window = self.open()
        with patch.object(setup_window, "token_problem", return_value=""):
            window._token_copied(TOKEN)         # not asked for yet
            self.assertEqual(self.app._token_var.get(), "")
            window.go_to("token")
            window._token_copied(TOKEN)
        self.assertEqual(self.app._token_var.get(), TOKEN)
        self.assertEqual(app_settings.load_saved_token(), TOKEN)
        self.assertIn("Connected", self.said(window._token_says))

    def test_one_that_does_not_work_is_not_saved(self):
        window = self.open()
        window.go_to("token")
        with patch.object(setup_window, "token_problem",
                          return_value="CourtListener rejected that token."):
            window._token_copied(OTHER)
            self.assertIn("rejected", self.said(window._token_says))
            with patch.object(setup_window.messagebox, "askyesnocancel",
                              return_value=None):
                window._forward()
            self.assertEqual(window.step, "token")
            with patch.object(setup_window.messagebox, "askyesnocancel",
                              return_value=False):
                window._forward()
        self.assertEqual(window.step, "extension")
        self.assertEqual(app_settings.load_saved_token(), "")

    def test_the_extension_is_said_to_be_there_once_it_is(self):
        window = self.open()
        window._look_for_extension()
        self.assertIn("Waiting", self.said(window._extension_says))
        self.bridge.listening.return_value = ["Edge"]
        window._look_for_extension()
        self.assertIn("Connected to Edge", self.said(window._extension_says))

    def tearDown(self):
        self.app = None

    def test_the_browser_s_page_and_the_folder_are_copied(self):
        window, copied = self.open(), []
        window._copy = copied.append
        with patch.object(setup_window.eng_rep_pdf, "open_chromium",
                          return_value=True) as opened:
            window._pick("Edge")
            window._open_browser()
        opened.assert_called_once_with("Edge")
        window._copy_folder()
        self.assertEqual(copied, ["edge://extensions",
                                  str(app_files.extension_folder())])

    def test_the_end_does_what_was_ticked(self):
        with patch.object(setup_window.installation, "possible",
                          return_value=True), \
                patch.multiple(setup_window.installation,
                               is_installed_one=Mock(return_value=False),
                               starts_with_windows=Mock(return_value=False),
                               install=Mock(return_value="there"),
                               add_shortcuts=Mock(),
                               start_with_windows=Mock()):
            window = self.open()
            window._with_windows.set(True)
            setup_window.installation.install.side_effect = OSError("full")
            window._done()
            self.assertIn("full", self.said(window._finish_says))
            setup_window.installation.install.side_effect = None
            window._done()
            setup_window.installation.add_shortcuts.assert_called_once_with(
                "there")
            setup_window.installation.start_with_windows \
                .assert_called_once_with(True, "there")
        self.assertFalse(window.is_open())
        self.assertFalse(setup_window.offer(self.app))
        self.app.go_on_installed.assert_called_once_with()


if __name__ == "__main__":
    unittest.main()
