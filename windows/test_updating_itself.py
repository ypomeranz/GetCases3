"""GetCases.exe installing itself and putting its next version in its place, on
Windows and on the screen.

    $env:GETCASES_EXE = "dist\\GetCases.exe"; python windows\\test_updating_itself.py

It keeps its files in a folder made for the occasion, and quits every GetCases
of that folder's, and no other, when it is done.
"""

import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(1, str(Path(__file__).resolve().parent.parent))

if sys.platform != "win32" or not os.environ.get("GETCASES_EXE"):
    raise unittest.SkipTest("only on Windows, with GETCASES_EXE")

import installation
import new_version
import windows_update

EXE = Path(os.environ["GETCASES_EXE"]).resolve()


def sha256(path):
    with open(path, "rb") as file:
        return hashlib.file_digest(file, "sha256").hexdigest()


class UpdateTests(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp(prefix="getcases_try_")).resolve()
        local = self.dir / "Local"
        local.mkdir()
        env = patch.dict(os.environ, {
            "USERPROFILE": str(self.dir), "LOCALAPPDATA": str(local)})
        env.start()
        self.addCleanup(shutil.rmtree, self.dir, ignore_errors=True)
        self.addCleanup(env.stop)
        self.addCleanup(self.quit)

    def running(self, program=None):
        """The processes of GetCases in this folder, or only of *program*."""
        said = subprocess.run(
            ["powershell", "-NoProfile", "-Command",
             "ConvertTo-Json @(Get-CimInstance Win32_Process | "
             "Where-Object ExecutablePath | "
             "Select-Object ProcessId, ExecutablePath)"],
            capture_output=True, text=True, check=True).stdout
        here = os.path.normcase(program or self.dir)
        return [p["ProcessId"] for p in json.loads(said)
                if os.path.normcase(p["ExecutablePath"]).startswith(here)]

    def quit(self, program=None):
        for pid in self.running(program):
            subprocess.run(["taskkill", "/F", "/PID", str(pid)],
                           capture_output=True)

    def wait(self, for_what, seconds=240):
        until = time.monotonic() + seconds
        while not for_what():
            self.assertLess(time.monotonic(), until, "it took too long: " + str(
                sorted(map(str, self.dir.glob("Local/*/*")))))
            time.sleep(1)

    def update(self, program, still_old):
        """*program*, running, told to put EXE in its place."""
        new = windows_update.fetch({
            "url": EXE.as_uri(), "size": EXE.stat().st_size,
            "digest": "sha256:" + sha256(EXE)})
        windows_update.swap_when_closed(program, new)
        time.sleep(40)                  # it is unpacked, and waits
        self.assertTrue(still_old())
        self.assertTrue(self.running(program))
        self.quit(program)
        self.wait(lambda: not still_old() and self.running(program))
        # And is rid of what it came in.
        self.wait(lambda: not new.parent.exists())
        time.sleep(10)
        self.assertTrue(self.running(program), "the new one quit")
        self.assertEqual(new_version.take_failure(), "")

    def test_installed(self):
        program = installation.installed_program()
        # With none there, it is installed.
        subprocess.Popen([EXE, windows_update.IN_PLACE_OF, str(program)])
        self.wait(lambda: program.is_file() and self.running(program))
        mark = program.with_name("_internal") / "old.txt"
        mark.write_text("old")
        time.sleep(15)
        self.update(program, mark.exists)
        self.assertEqual({p.name for p in program.parent.iterdir()},
                         {"GetCases.exe", "_internal"})

    def test_opened_where_it_was_downloaded(self):
        program = self.dir / "My Downloads" / "GetCases (1).exe"
        program.parent.mkdir()
        # The same program, and not the same file.
        shutil.copyfile(EXE, program)
        with open(program, "ab") as file:
            file.write(b"old")
        old = program.stat().st_size
        subprocess.Popen([program])
        time.sleep(45)
        self.assertTrue(self.running(program))
        self.update(program, lambda: program.stat().st_size == old)
        self.assertEqual(sha256(program), sha256(EXE))
        self.assertEqual([p.name for p in program.parent.iterdir()],
                         [program.name])


if __name__ == "__main__":
    unittest.main(verbosity=2)
