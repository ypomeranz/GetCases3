"""A packaged GetCases on Windows putting its next version in its own place.
What Windows itself does in it is tried there, with the program built, by
windows/test_updating_itself.py."""

import hashlib
import io
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import app_files
import app_updates
import installation
import new_version
import updater
import windows_update


class _Packaged(unittest.TestCase):
    def setUp(self):
        held = tempfile.TemporaryDirectory()
        self.addCleanup(held.cleanup)
        self.dir = Path(held.name).resolve()
        self.old = self.dir / "Downloads" / "GetCases (1).exe"
        self.old.parent.mkdir()
        self.old.write_bytes(b"old")
        self.running = self.old
        self.started = []
        for at, name, new in (
                (sys, "platform", "win32"), (sys, "frozen", True),
                (app_files, "program", lambda: self.running),
                (app_files, "user_dir", lambda: self.dir / "GetCases"),
                (installation, "installed_program",
                 lambda: self.dir / "Programs" / "GetCases.exe"),
                (windows_update, "_start", lambda *what: self.started.append(
                    what))):
            held = patch.object(at, name, new, create=True)
            held.start()
            self.addCleanup(held.stop)


class WhichTests(_Packaged):
    def test_it_is_replaced_where_its_folder_can_be_written_to(self):
        self.assertEqual(windows_update.running_app(), self.old)
        self.assertEqual(os.listdir(self.old.parent), [self.old.name])
        self.running = self.dir / "gone" / "GetCases.exe"
        self.assertIsNone(windows_update.running_app())

    def test_only_a_file_github_vouches_for(self):
        file = {"name": "GetCases.exe", "url": "u", "digest": "sha256:0"}
        self.assertEqual(windows_update.published({"files": [
            {**file, "name": "other.exe"}, file]}), file)
        self.assertIsNone(windows_update.published(
            {"files": [{**file, "digest": ""}]}))

    def test_what_it_is_started_for(self):
        asked = windows_update.place_to_take
        self.assertEqual(asked(["x", windows_update.IN_PLACE_OF, "C:/a b"]),
                         Path("C:/a b"))
        for argv in (["x"], ["x", installation.OUT_OF_SIGHT],
                     ["x", windows_update.IN_PLACE_OF]):
            self.assertIsNone(asked(argv))


class TakingItsPlaceTests(_Packaged):
    def setUp(self):
        super().setUp()
        self.running = self.dir / "GetCases" / "update" / "GetCases.exe"
        self.running.parent.mkdir(parents=True)
        self.running.write_bytes(b"new")

    def test_where_it_was_opened_from(self):
        windows_update.take_place(self.old)
        self.assertEqual(self.old.read_bytes(), b"new")
        self.assertEqual(os.listdir(self.old.parent), [self.old.name])
        self.assertEqual(self.started, [(self.old,)])
        self.assertEqual(new_version.take_failure(), "")

    def test_it_waits_for_the_old_one_to_quit(self):
        real, tries = os.replace, []

        def replace(*paths):
            tries.append(paths)
            if len(tries) < 3:
                raise PermissionError("in use")
            real(*paths)
        with patch.object(windows_update.os, "replace", replace), \
                patch.object(windows_update.time, "sleep"):
            windows_update.take_place(self.old)
        self.assertEqual(self.old.read_bytes(), b"new")

    def test_an_installed_one_is_installed_over(self):
        program = installation.installed_program()
        with patch.object(installation, "install") as install:
            windows_update.take_place(program, 5)
        install.assert_called_once_with(5)
        self.assertEqual(self.started, [(program,)])

    def test_the_old_one_goes_on_and_says_why_it_could_not(self):
        with patch.object(windows_update.os, "replace",
                          side_effect=PermissionError("in use")):
            windows_update.take_place(self.old, 0)
        self.assertEqual(self.old.read_bytes(), b"old")
        self.assertEqual(os.listdir(self.old.parent), [self.old.name])
        self.assertEqual(self.started, [(self.old,)])
        with patch.object(app_updates.messagebox, "askyesno",
                          return_value=False) as asked:
            self.assertTrue(app_updates.say_if_update_failed(Mock()))
            self.assertFalse(app_updates.say_if_update_failed(Mock()))
        self.assertIn("in use", asked.call_args.args[1])

    def test_what_it_came_in_is_cleared_away(self):
        windows_update.clear_away(0)
        self.assertFalse(self.running.parent.exists())


class AskedTests(_Packaged):
    """What Check for Updates does with a later release."""

    BYTES = b"new" * 200_000

    def check(self, *answers, digest=None, start=None):
        app = Mock(post_root=lambda fn, *args: fn(*args))

        class Now:
            def __init__(self, target, daemon=None):
                self.start = target
        found = {"published": "2027-01-05T00", "url": "page", "files": [{
            "name": "GetCases.exe", "url": "u", "size": len(self.BYTES),
            "digest": digest or "sha256:" + hashlib.sha256(
                self.BYTES).hexdigest()}]}
        with patch.object(updater, "opened",
                          lambda _url: io.BytesIO(self.BYTES)), \
                patch.object(app_updates.threading, "Thread", Now), \
                patch.object(app_updates.webbrowser, "open") as page, \
                patch.object(app_updates.messagebox, "askyesno",
                             side_effect=answers) as asked:
            if start:
                with patch.object(windows_update, "_start", start):
                    app_updates._checked_release(app, found)
            else:
                app_updates._checked_release(app, found)
        self.asked = [call.args[1] for call in asked.call_args_list]
        return app.root.destroy.called, page.called

    def test_it_quits_and_the_new_one_is_told_whose_place_to_take(self):
        self.assertEqual(self.check(True), (True, False))
        new = self.dir / "GetCases" / "update" / "GetCases.exe"
        self.assertEqual(new.read_bytes(), self.BYTES)
        self.assertEqual(self.started, [
            (new, windows_update.IN_PLACE_OF, str(self.old))])

    def test_not_unasked(self):
        self.assertEqual(self.check(False), (False, False))
        self.assertEqual(self.started, [])

    def test_nor_if_it_is_not_what_was_published(self):
        self.assertEqual(self.check(True, True, digest="sha256:0"),
                         (False, True))
        self.assertEqual(self.started, [])
        self.assertFalse((self.dir / "GetCases" / "update" / "GetCases.exe"
                          ).exists())

    def test_it_stays_if_the_new_one_will_not_start(self):
        fails = Mock(side_effect=OSError("blocked"))
        self.assertEqual(self.check(True, False, start=fails),
                         (False, False))
        self.assertIn("blocked", self.asked[1])


if __name__ == "__main__":
    unittest.main()
