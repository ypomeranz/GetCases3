"""Installing LaTeX for a reader who has none: the download, which may break
off; the folder it goes in; and what the windows that offer it show."""

import gc
import hashlib
import io
import os
import subprocess
import sys
import tempfile
import tkinter as tk
import types
import unittest
import urllib.error
from pathlib import Path
from unittest import mock

import latex_install
import latex_output
import latex_window
import setup_window

ENGINE = ("pdflatex", "there")
WHOLE = bytes(range(256)) * 4096            # a megabyte


class _Answer(io.BytesIO):
    def __init__(self, data, status=200, breaks=False):
        super().__init__(data)
        self.status, self._breaks = status, breaks

    def read(self, size=-1):
        data = super().read(size)
        if not data and self._breaks:
            raise ConnectionResetError("gone")
        return data


class _Install(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.dir = Path(folder.name)
        self.goes = self.dir / "TinyTeX"
        self.job = latex_install.Install()
        self.asked = []
        self.answers = [_Answer(WHOLE)]
        self.patch(latex_install, "tinytex_folder", lambda: self.goes)
        self.patch(latex_install, "find_latex_engine", lambda: None)
        self.patch(latex_install, "latex_engine_in",
                   lambda folder: ENGINE if (folder / "bin").is_dir()
                   else None)
        self.compiled = mock.Mock(return_value=(True, ""))
        self.patch(latex_install, "compile_latex", self.compiled)
        self.patch(latex_install.updater, "_ssl_context", lambda: None)
        self.patch(latex_install.urllib.request, "urlopen", self.answer)
        self.patch(latex_install, "_BUNDLES", {sys.platform:
                   latex_install.Bundle("tex.exe", len(WHOLE),
                                        hashlib.sha256(WHOLE).hexdigest())})
        self.patch(self.job._stop, "wait", lambda _s: self.job._stop.is_set())
        self.patch(self.job, "_unpack", self.unpack)

    def patch(self, target, name, value):
        p = mock.patch.object(target, name, value)
        p.start()
        self.addCleanup(p.stop)

    def answer(self, request, timeout=None, context=None):
        self.asked.append(request.get_header("Range"))
        answer = self.answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer

    def unpack(self, archive):
        self.assertEqual(archive.read_bytes(), WHOLE)
        (archive.parent / "TinyTeX" / "bin").mkdir(parents=True)

    def run_job(self):
        self.job.state = "running"
        self.job._run()
        # Nothing is left of the making of it, however it went.
        self.assertEqual([p.name for p in self.dir.iterdir()
                          if p != self.goes], [])
        return self.job.state


class DownloadTests(_Install):
    def test_it_is_put_in_place_once_it_works(self):
        self.assertEqual(self.run_job(), "done")
        self.assertEqual(self.job.engine, ENGINE)
        self.assertTrue((self.goes / "bin").is_dir())
        self.assertIn("documentclass", self.compiled.call_args[0][0])

    def test_one_broken_off_goes_on_from_there(self):
        half = len(WHOLE) // 2
        self.answers = [_Answer(WHOLE[:half], breaks=True),
                        urllib.error.URLError("no network"),
                        _Answer(WHOLE[half:], status=206)]
        self.assertEqual(self.run_job(), "done")
        self.assertEqual(self.asked,
                         [None, f"bytes={half}-", f"bytes={half}-"])

    def test_or_from_the_start_where_the_server_will_not(self):
        self.answers = [_Answer(WHOLE[:1000], breaks=True), _Answer(WHOLE)]
        self.assertEqual(self.run_job(), "done")

    def test_with_no_connection_it_gives_up(self):
        self.answers = [urllib.error.URLError("no network")] * 9
        self.assertEqual(self.run_job(), "failed")
        self.assertIn("internet connection", self.job.said)
        self.assertEqual(len(self.asked), latex_install._TRIES)
        self.assertFalse(self.goes.exists())

    def test_nor_is_one_that_is_gone_asked_for_again(self):
        self.answers = [urllib.error.HTTPError("u", 404, "", None, None)]
        self.assertEqual(self.run_job(), "failed")
        self.assertIn("404", self.job.said)

    def test_what_is_not_the_bundle_is_never_run(self):
        self.answers = [_Answer(WHOLE[:-1] + b"!")]
        self.patch(self.job, "_unpack", mock.Mock())
        self.assertEqual(self.run_job(), "failed")
        self.job._unpack.assert_not_called()
        self.assertIn("thrown away", self.job.said)

    def test_cancelled_nothing_is_left(self):
        def answer(*_args, **_kwargs):
            self.job.stop()
            return _Answer(WHOLE)

        self.patch(latex_install.urllib.request, "urlopen", answer)
        self.assertEqual(self.run_job(), "")
        self.assertFalse(self.goes.exists())

    def test_or_in_the_middle_of_unpacking(self):
        self.patch(self.job, "_unpack",
                   lambda archive: latex_install.Install._unpack(
                       self.job, archive))
        started, popen = [], subprocess.Popen

        def unpacking(_command, **kwargs):
            started.append(popen([sys.executable, "-c",
                                  "import time; time.sleep(60)"], **kwargs))
            self.job.stop()
            return started[0]

        self.patch(latex_install.subprocess, "Popen", unpacking)
        self.assertEqual(self.run_job(), "")
        self.assertIsNotNone(started[0].poll())
        self.assertFalse(self.goes.exists())

    def test_one_that_does_not_work_is_not_kept(self):
        self.compiled.return_value = (False, "! Emergency stop.")
        self.assertEqual(self.run_job(), "failed")
        self.assertFalse(self.goes.exists())

    def test_a_folder_already_there_is_left_alone(self):
        self.goes.mkdir()
        (self.goes / "theirs").write_text("kept")
        self.assertEqual(self.run_job(), "failed")
        self.assertIn(str(self.goes), self.job.said)
        self.assertEqual((self.goes / "theirs").read_text(), "kept")
        self.assertEqual(self.asked, [])

    def test_a_full_disk_is_said_to_be_one(self):
        with mock.patch.object(latex_install.shutil, "disk_usage",
                               return_value=types.SimpleNamespace(free=9)):
            self.assertEqual(self.run_job(), "failed")
        self.assertIn("room", self.job.said)
        self.assertEqual(self.asked, [])

    def test_one_installed_by_hand_meanwhile_will_do(self):
        self.patch(latex_install, "find_latex_engine", lambda: ENGINE)
        self.assertEqual(self.run_job(), "done")
        self.assertEqual(self.asked, [])

    def test_what_an_earlier_one_left_is_cleared_when_it_is_old(self):
        old, new = (self.dir / (latex_install._MAKING + end)
                    for end in ("old", "new"))
        for left in (old, new):
            left.mkdir()
        os.utime(old, (1, 1))
        latex_install._clear_leftovers(self.dir)
        self.assertEqual((old.exists(), new.exists()), (False, True))


class PlaceTests(unittest.TestCase):
    def test_a_name_latex_cannot_live_with_is_kept_out_of(self):
        for roaming, base in (
                (r"C:\Users\ann\AppData\Roaming",
                 r"C:\Users\ann\AppData\Roaming"),
                (r"C:\Users\Ann Lee\AppData\Roaming", r"D:\Data"),
                ("C:\\Users\\Jos\u00e9\\AppData\\Roaming", r"D:\Data")):
            with self.subTest(roaming=roaming), \
                    mock.patch.object(latex_output.sys, "platform", "win32"), \
                    mock.patch.dict(os.environ, {"APPDATA": roaming,
                                                 "PROGRAMDATA": r"D:\Data"}):
                self.assertEqual(latex_output.tinytex_folder(),
                                 Path(base) / "TinyTeX")

    def test_it_is_found_there_without_being_on_the_path(self):
        with tempfile.TemporaryDirectory() as folder:
            tex = Path(folder) / "TinyTeX"
            programs = tex / "bin" / "here"
            programs.mkdir(parents=True)
            name = ("pdflatex.exe" if sys.platform == "win32"
                    else "pdflatex")
            (programs / name).write_bytes(b"")
            (programs / name).chmod(0o755)
            with mock.patch.object(latex_output, "tinytex_folder",
                                   lambda: tex), \
                    mock.patch.object(latex_output, "windows_latex_search_paths",
                                      lambda: []), \
                    mock.patch.object(latex_output, "mac_latex_search_paths",
                                      lambda: []), \
                    mock.patch.object(latex_output, "which_from_login_shell",
                                      lambda _n: None), \
                    mock.patch.dict(os.environ, {"PATH": ""}):
                found = latex_output.find_latex_engine()
            self.assertEqual(found[0], "pdflatex")
            self.assertEqual(Path(found[1]).parent, programs)


class WindowTests(unittest.TestCase):
    def setUp(self):
        self.addCleanup(gc.collect)
        try:
            self.root = tk.Tk()
        except tk.TclError as exc:
            self.skipTest(f"no display: {exc}")
        self.root.withdraw()
        self.addCleanup(self.root.destroy)
        self.job = latex_install.Install()
        self.job.start = mock.Mock(side_effect=lambda: setattr(
            self.job, "state", "running"))
        for target, name, value in (
                (latex_install, "job", self.job),
                (latex_install, "possible", lambda: True),
                (latex_install, "megabytes", lambda: 173)):
            p = mock.patch.object(target, name, value)
            p.start()
            self.addCleanup(p.stop)

    def panel(self, **kwargs):
        return latex_window.InstallPanel(self.root, 400, look=False, **kwargs)

    def test_how_it_goes_is_shown(self):
        found = mock.Mock()
        panel = self.panel(found=found)
        self.assertEqual(panel.button.cget("text"), "Install LaTeX")
        panel._press()
        self.job.said = "Downloading LaTeX: 9 of 173 MB…"
        panel._show()
        self.assertEqual(panel.button.cget("text"), "Cancel")
        self.assertIn("9 of 173", panel.says.cget("text"))
        self.job.state, self.job.said = "failed", "No network."
        panel._show()
        self.assertEqual(panel.button.cget("text"), "Try again")
        self.assertEqual(panel.says.cget("text"), "No network.")
        self.job.state, self.job.engine = "done", ENGINE
        panel._show()
        panel._show()
        self.assertIn("✓", panel.says.cget("text"))
        found.assert_called_once_with(ENGINE)

    def test_cancel(self):
        panel = self.panel()
        panel._press()
        panel._press()
        self.assertTrue(self.job._stop.is_set())

    def dialog(self):
        ready, source = mock.Mock(), mock.Mock()
        latex_window.offer(self.root, ready, source)
        windows = [w for w in self.root.winfo_children()
                   if isinstance(w, tk.Toplevel)]
        return ready, source, windows

    def test_asked_for_a_pdf_it_goes_on_to_make_it(self):
        ready, source, (window,) = self.dialog()
        self.job.state, self.job.engine = "done", ENGINE
        for _ in range(100):
            self.root.update()
            if ready.called:
                break
            self.root.after(20)
        ready.assert_called_once_with(ENGINE)
        source.assert_not_called()
        self.assertFalse(window.winfo_exists())

    def test_where_it_cannot_be_installed_the_source_is_offered(self):
        with mock.patch.object(latex_install, "possible", lambda: False), \
                mock.patch.object(latex_window.messagebox, "askyesno",
                                  return_value=True):
            _ready, source, windows = self.dialog()
        source.assert_called_once_with()
        self.assertEqual(windows, [])

    def test_the_end_is_told_when_setup_is_closed_meanwhile(self):
        app = mock.Mock()
        self.job.state = "running"
        latex_window.tell_when_over(app)
        app.spotlight.notify.assert_not_called()
        app.root.after.assert_called_once_with(
            1000, latex_window.tell_when_over, app)
        self.job.state = "done"
        latex_window.tell_when_over(app)
        self.assertIn("installed", app.spotlight.notify.call_args[0][0])

    def test_getcases_does_not_restart_in_the_middle_of_it(self):
        window = types.SimpleNamespace(_app=mock.Mock())
        go_on = setup_window.SetupWindow._go_on_installed
        window._go_on_installed = lambda *a: go_on(window, *a)
        self.job.state = "running"
        window._go_on_installed()
        window._app.go_on_installed.assert_not_called()
        self.job.state = ""
        window._go_on_installed()
        window._app.go_on_installed.assert_called_once_with()


if __name__ == "__main__":
    unittest.main()
