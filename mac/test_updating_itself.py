"""Signing GetCases.app and having it replace itself, with macOS's own tools
and a key made for the occasion.

    python -m unittest discover -s mac

tries it with an app of one line; with GETCASES_APP set to one mac/build.sh
built, with a copy of that too, which opens on the screen.
"""

import hashlib
import os
import plistlib
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
sys.path.insert(1, str(HERE.parent))

if sys.platform != "darwin":
    raise unittest.SkipTest("only on a Mac")

import app_files
import mac_update


def run(*command, **how):
    done = subprocess.run([str(part) for part in command],
                          capture_output=True, text=True, **how)
    if done.returncode:
        raise AssertionError(f"{command[:2]}: {done.stdout}{done.stderr}")
    return done.stdout


class UpdateTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._held = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls._held.cleanup)
        cls.dir = Path(cls._held.name).resolve()
        # As much with the openssl a Mac comes with as with any other.
        cls.keys = {}
        for name, path in (("own", os.environ["PATH"]),
                           ("apple", "/usr/bin:/bin:/usr/sbin:/sbin")):
            key = cls.dir / f"{name}.txt"
            print_ = run("bash", HERE / "make_key.sh", key,
                         env={**os.environ, "PATH": path}).strip()
            cls.keys[name] = key, print_

    def small_app(self, folder, text):
        app = folder / "GetCases.app"
        program = app / "Contents" / "MacOS" / "GetCases"
        program.parent.mkdir(parents=True)
        # A program and not a script, to be signed as one.
        shutil.copyfile("/bin/sleep", program)
        program.chmod(0o755)
        (app / "Contents" / "Info.plist").write_bytes(plistlib.dumps({
            "CFBundleIdentifier": mac_update.IDENTIFIER,
            "CFBundleExecutable": "GetCases", "CFBundleName": "GetCases",
            "CFBundlePackageType": "APPL", "LSUIElement": True}))
        self.mark(app, text)
        return app

    @staticmethod
    def mark(app, text):
        resources = app / "Contents" / "Resources"
        resources.mkdir(exist_ok=True)
        (resources / "which.txt").write_text(text)

    def sign(self, app, key="own"):
        run("bash", HERE / "sign.sh", self.keys[key][0], app)

    def folder(self, name):
        folder = self.dir / self.id().rsplit(".", 1)[1] / name
        folder.mkdir(parents=True)
        return folder

    def fetch(self, app, key="own", digest=None):
        """*app* packed as a release's is, and had as an update is."""
        archive = self.folder("published") / "it.zip"
        run("ditto", "-c", "-k", "--keepParent", app, archive)
        return mac_update.fetch(
            {"url": archive.as_uri(), "size": archive.stat().st_size,
             "digest": digest or "sha256:" + hashlib.sha256(
                 archive.read_bytes()).hexdigest()},
            certificate=self.keys[key][1], folder=self.folder("update"))

    def test_each_build_is_the_same_program_to_macos(self):
        for key in self.keys:
            wanted = []
            for text in ("one", "two"):
                app = self.small_app(self.folder(key + text), text)
                self.sign(app, key)
                said = subprocess.run(
                    ["codesign", "-d", "-r-", app], text=True,
                    capture_output=True)
                wanted.append((said.stdout + said.stderr).split(
                    "designated =>")[1].splitlines()[0].strip())
            self.assertEqual(wanted[0], wanted[1])
            self.assertIn(self.keys[key][1], wanted[0].lower())
        self.assertNotIn("signing.keychain",
                         run("security", "list-keychains"))

    def test_one_signed_so_is_taken_and_no_other(self):
        app = self.small_app(self.folder("mine"), "new")
        self.sign(app)
        new = self.fetch(app)
        self.assertEqual(
            (new / "Contents" / "Resources" / "which.txt").read_text(), "new")
        # Nothing marks it for macOS to ask about.
        self.assertNotIn("quarantine", run("xattr", "-r", new))

    def refused(self, app, why="key"):
        with self.assertRaisesRegex(mac_update.CannotUpdate, why):
            self.fetch(app)

    def test_not_one_of_another_key(self):
        app = self.small_app(self.folder("theirs"), "new")
        self.sign(app, "apple")
        self.refused(app)

    def test_not_one_of_no_key(self):
        app = self.small_app(self.folder("nobody's"), "new")
        run("codesign", "--force", "--sign", "-", app)
        self.refused(app)

    def test_not_one_changed_since(self):
        app = self.small_app(self.folder("mine"), "new")
        self.sign(app)
        self.mark(app, "changed")
        self.refused(app)

    def replace(self, old, new, start):
        """*new* fetched while *old* runs, and in its place once it quits."""
        kept = self.folder("kept")
        with patch.object(app_files, "user_dir", lambda: kept):
            new = self.fetch(new)
            running = start(old)
            mac_update.swap_when_closed(old, new, running.pid)
            time.sleep(1)
            which = old / "Contents" / "Resources" / "which.txt"
            self.assertEqual(which.read_text(), "old")
            running.terminate()
            running.wait()
            for _ in range(200):
                if which.is_file() and which.read_text() == "new" \
                        and not new.parent.exists():
                    break
                time.sleep(0.1)
            self.assertEqual(mac_update.take_failure(), "")
        self.assertEqual(which.read_text(), "new")
        self.assertFalse(new.parent.exists())
        run("codesign", "--verify", "--deep", "--strict",
            "-R=" + mac_update.requirement(self.keys["own"][1]), old)

    def test_the_new_one_takes_the_old_one_s_place(self):
        old = self.small_app(self.folder("Applications here"), "old")
        new = self.small_app(self.folder("new"), "new")
        self.sign(old)
        self.sign(new)
        self.replace(old, new, lambda app: subprocess.Popen(
            [app / "Contents" / "MacOS" / "GetCases", "60"]))

    @unittest.skipUnless(os.environ.get("GETCASES_APP"), "no GETCASES_APP")
    def test_getcases_itself(self):
        apps = {}
        for text in ("old", "new"):
            apps[text] = self.folder(text) / "GetCases.app"
            run("ditto", os.environ["GETCASES_APP"], apps[text])
            self.mark(apps[text], text)
            self.sign(apps[text])
        program = apps["old"] / "Contents" / "MacOS" / "GetCases"

        def start(app):
            running = subprocess.Popen([program],
                                       stdout=subprocess.DEVNULL,
                                       stderr=subprocess.DEVNULL)
            time.sleep(20)
            self.assertIsNone(running.poll(), "signed so, it quit")
            return running

        def there():
            return subprocess.run(["pgrep", "-f", str(program)],
                                  capture_output=True, text=True
                                  ).stdout.split()
        try:
            self.replace(apps["old"], apps["new"], start)
            time.sleep(20)
            self.assertTrue(there(), "the new one is not running")
        finally:
            for pid in there():
                subprocess.run(["kill", pid])


if __name__ == "__main__":
    unittest.main()
