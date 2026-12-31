"""GetCases.app putting its next version in its own place.  What Apple's own
tools do in it is tried on a Mac, by mac/test_updating_itself.py."""

import hashlib
import io
import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import app_files
import app_updates
import mac_update
import updater


class _Folder(unittest.TestCase):
    def setUp(self):
        held = tempfile.TemporaryDirectory()
        self.addCleanup(held.cleanup)
        self.dir = Path(held.name)
        self.app = self.dir / "My Applications" / "GetCases.app"
        self.program = self.app / "Contents" / "MacOS" / "GetCases"
        self.program.parent.mkdir(parents=True)
        self.program.write_text("old")

    def packaged(self, program=None):
        for at, name, new in (
                (sys, "platform", "darwin"), (sys, "frozen", True),
                (app_files, "program", lambda: program or self.program),
                (app_files, "user_dir", lambda: self.dir / "kept")):
            held = patch.object(at, name, new, create=True)
            held.start()
            self.addCleanup(held.stop)


class WhichTests(_Folder):
    def test_the_app_running_is_replaced_where_it_can_be(self):
        self.assertIsNone(mac_update.running_app())
        self.packaged()
        self.assertEqual(mac_update.running_app(), self.app)
        with patch.object(mac_update.os, "access", lambda path, _how:
                          path != self.app.parent):
            self.assertIsNone(mac_update.running_app())

    def test_not_where_it_was_downloaded(self):
        # macOS runs it from a copy of its own there.
        self.packaged(self.dir / "AppTranslocation" / "1" / "d" /
                      "GetCases.app" / "Contents" / "MacOS" / "GetCases")
        self.assertIsNone(mac_update.running_app())

    def test_the_file_for_this_kind_of_mac(self):
        files = [{"name": f"GetCases-mac-{kind}.zip", "url": kind}
                 for kind in ("arm64", "x86_64")]
        for kind in ("arm64", "x86_64"):
            with patch.object(mac_update.platform, "machine", lambda: kind):
                self.assertEqual(
                    mac_update.published({"files": files})["url"], kind)
        self.assertIsNone(mac_update.published({"files": []}))


class FetchTests(_Folder):
    BYTES = b"a zip" * 200_000

    def fetch(self, digest="", signed=True):
        self.ran, self.said = [], []

        def run(command, **_how):
            self.ran.append(command)
            tool = Path(command[0]).name
            if tool == "ditto":
                self.assertEqual(Path(command[3]).read_bytes(), self.BYTES)
                (Path(command[4]) / "GetCases.app").mkdir()
            return subprocess.CompletedProcess(
                command, int(tool == "codesign" and not signed), "", "no")
        with patch.object(updater, "opened",
                          lambda _url: io.BytesIO(self.BYTES)), \
                patch.object(mac_update.subprocess, "run", run):
            return mac_update.fetch(
                {"url": "u", "size": len(self.BYTES), "digest": digest},
                self.said.append, folder=self.dir / "update")

    def test_downloaded_unpacked_and_known(self):
        app = self.fetch("sha256:" + hashlib.sha256(self.BYTES).hexdigest())
        self.assertEqual(app, self.dir / "update" / "GetCases.app")
        self.assertEqual(self.said[-1], 100)
        self.assertIn(mac_update.CERTIFICATE, self.ran[-1][-2])
        self.assertFalse((self.dir / "update" / "GetCases.zip").exists())

    def test_not_unpacked_if_it_is_not_what_was_published(self):
        with self.assertRaises(mac_update.CannotUpdate):
            self.fetch("sha256:00")
        self.assertEqual(self.ran, [])

    def test_nor_kept_if_someone_else_made_it(self):
        with self.assertRaisesRegex(mac_update.CannotUpdate, "key"):
            self.fetch(signed=False)
        self.assertFalse((self.dir / "update").exists())


@unittest.skipIf(sys.platform == "win32", "a shell script")
class SwapTests(_Folder):
    def setUp(self):
        super().setUp()
        self.packaged()
        tools = self.dir / "tools"
        tools.mkdir()
        opened = tools / "open"
        opened.write_text(f'#!/bin/sh\necho "$1" > "{self.dir}/opened"\n')
        opened.chmod(0o755)
        held = patch.object(mac_update, "_ENV", {
            "PATH": f"{tools}:/usr/bin:/bin"})
        held.start()
        self.addCleanup(held.stop)
        self.new = self.dir / "update" / "GetCases.app"
        self.new.mkdir(parents=True)
        (self.new / "new").write_text("")

    def swap(self, while_running=lambda: None):
        running = subprocess.Popen(["sleep", "30"])
        mac_update.swap_when_closed(self.app, self.new, running.pid)
        time.sleep(0.5)
        while_running()
        running.kill()
        running.wait()
        for _ in range(100):
            if (self.dir / "opened").exists():
                break
            time.sleep(0.05)
        self.assertEqual((self.dir / "opened").read_text().strip(),
                         str(self.app))

    def test_in_its_place_once_it_has_quit(self):
        self.swap(lambda: self.assertTrue(self.program.exists()))
        self.assertTrue((self.app / "new").exists())
        self.assertFalse(self.program.exists())
        self.assertFalse(self.new.parent.exists())
        self.assertEqual(mac_update.take_failure(), "")

    def test_the_old_one_is_back_if_the_new_cannot_be_put_there(self):
        self.swap(lambda: os.rename(self.new, self.dir / "gone"))
        self.assertEqual(self.program.read_text(), "old")
        self.assertTrue(mac_update.take_failure())
        self.assertEqual(mac_update.take_failure(), "")     # said once


class AskedTests(_Folder):
    """What Check for Updates does with a later release."""

    def check(self, *answers, fetch=None):
        self.packaged()
        root = Mock()
        app = Mock(root=root, post_root=lambda fn, *args: fn(*args))

        class Now:
            def __init__(self, target, daemon=None):
                self.start = target
        found = {"published": "2027-01-05T00", "url": "page", "files": [
            {"name": "GetCases-mac-arm64.zip", "url": "u", "size": 3e8}]}
        with patch.object(mac_update.platform, "machine", lambda: "arm64"), \
                patch.object(mac_update, "fetch", fetch or Mock(
                    return_value="new")), \
                patch.object(mac_update, "swap_when_closed") as swap, \
                patch.object(app_updates.threading, "Thread", Now), \
                patch.object(app_updates.webbrowser, "open") as page, \
                patch.object(app_updates.messagebox, "askyesno",
                             side_effect=answers) as asked:
            app_updates._checked_release(app, found)
        self.asked = [call.args[1] for call in asked.call_args_list]
        return swap.called, root.destroy.called, page.called

    def test_it_installs_itself_and_opens_again(self):
        self.assertEqual(self.check(True), (True, True, False))
        self.assertIn("300 MB", self.asked[0])

    def test_not_unasked(self):
        self.assertEqual(self.check(False), (False, False, False))

    def test_one_that_fails_leaves_this_one_running(self):
        fails = Mock(side_effect=mac_update.CannotUpdate("not signed"))
        self.assertEqual(self.check(True, True, fetch=fails),
                         (False, False, True))
        self.assertIn("not signed", self.asked[1])

    def test_where_it_cannot_be_replaced_the_page_is_offered(self):
        with patch.object(mac_update.os, "access", lambda *_a: False):
            self.assertEqual(self.check(True), (False, False, True))
        self.assertIn("Applications", self.asked[0])

    def test_macos_refusing_is_told_when_it_opens_again(self):
        self.packaged()
        note = self.dir / "kept" / "update-failed.txt"
        note.parent.mkdir()
        note.write_text("mv: rename: Operation not permitted\n")
        with patch.object(app_updates.messagebox, "askyesno",
                          return_value=False) as asked:
            self.assertTrue(app_updates.say_if_mac_update_failed(Mock()))
            self.assertFalse(app_updates.say_if_mac_update_failed(Mock()))
        self.assertIn("App Management", asked.call_args.args[1])


if __name__ == "__main__":
    unittest.main()
