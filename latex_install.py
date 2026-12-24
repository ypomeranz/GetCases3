"""Getting LaTeX for a reader who has none, on Windows and on a Mac.

What is installed is TinyTeX, a small TeX Live: one download that needs no
administrator, asks nothing, and goes in one folder that can be deleted again.
Nothing else on the computer is changed, the PATH included; latex_output looks
for LaTeX in that folder.  It is put where TinyTeX's own installer puts it, so
that other programs that use TinyTeX find it too.

The bundle is the one that has every package an opinion's layout asks for
(latex_output.LATEX_PREAMBLE), so nothing more is ever fetched.  It is one
release, known by its digest: what a reader gets is what was tried here.  An
old one goes on working, so it need be changed only for a reason.
"""

from __future__ import annotations

import hashlib
import http.client
import os
import shutil
import ssl
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import NamedTuple, Optional

import updater
from latex_output import (
    LATEX_PREAMBLE,
    compile_latex,
    find_latex_engine,
    latex_engine_in,
    tinytex_folder,
)

#: Where the reader can get a LaTeX by hand.
BY_HAND_URL = "https://yihui.org/tinytex/"
_RELEASE = "v2026.12.04"
_FROM = "https://github.com/rstudio/tinytex-releases/releases/download/"


class Bundle(NamedTuple):
    name: str
    size: int
    sha256: str


_BUNDLES = {
    "win32": Bundle(
        f"TinyTeX-windows-{_RELEASE}.exe", 172877816,
        "4637f6112755e605ff26c2144e64b3e2642148d9d294838e493ab812c047811b"),
    "darwin": Bundle(
        f"TinyTeX-darwin-{_RELEASE}.tar.xz", 210202068,
        "c6b2be2473875aca88d46377b02747ec894e74622179c47c5211841be5be6e73"),
}
#: The room it takes while it is put in: the download, and what it unpacks to.
_ROOM = 1_500_000_000
#: The folder it is made in, beside where it goes, until it is whole.
_MAKING = "GetCases-TinyTeX-"
_TRIES = 5
#: What a download is broken off by; unlike a full disk, worth another try.
_BROKEN_OFF = (urllib.error.URLError, http.client.HTTPException,
               ConnectionError, TimeoutError, ssl.SSLError)
_SAMPLE = (LATEX_PREAMBLE + r"\begin{document}\textit{Roe v. Wade}, "
           r"410 U.S. 113 (1973).\footnote{A note.} \opuline{Held}."
           r"\end{document}" + "\n")


class InstallError(Exception):
    """Why it was not installed, as the reader is told."""


class _Stopped(Exception):
    """The reader pressed Cancel."""


def possible() -> bool:
    return sys.platform in _BUNDLES


def megabytes() -> int:
    """How large the download is."""
    return round(_BUNDLES[sys.platform].size / 1e6)


class Install:
    """The installing of LaTeX, of which there is one at a time (``job``).  It
    runs on a thread of its own, and a window that shows how it is going looks
    at these every so often:

    *state* is "" (not begun, or stopped), "running", "failed" or "done";
    *said* is that in words; *engine* is the LaTeX installed, once done."""

    def __init__(self) -> None:
        self.state = ""
        self.said = ""
        self.engine: Optional[tuple[str, str]] = None
        self._stop = threading.Event()

    def start(self) -> None:
        """Begin, unless it has begun.  Called on the Tk thread."""
        if self.state in ("running", "done"):
            return
        self._stop.clear()
        self.state, self.said = "running", "Starting…"
        threading.Thread(target=self._run, name="getcases-latex",
                         daemon=True).start()

    def stop(self) -> None:
        if self.state == "running":
            self.said = "Stopping…"
            self._stop.set()

    def _run(self) -> None:
        try:
            # One may have been installed by hand since it was looked for.
            self.engine = find_latex_engine() or self._install()
        except _Stopped:
            self.said, self.state = "", ""
        except Exception as exc:
            print(f"[latex] not installed: {exc!r}")
            self.said, self.state = _why(exc), "failed"
        else:
            self.said, self.state = "LaTeX is installed.", "done"

    def _say(self, text: str) -> None:
        if self._stop.is_set():
            raise _Stopped
        self.said = text

    # -- its steps ------------------------------------------------------------

    def _install(self) -> tuple[str, str]:
        folder = tinytex_folder()
        if folder.exists():
            # Someone else's, whatever is wrong with it.
            raise InstallError(
                f"There is already a folder {folder}, but the LaTeX in it "
                "isn't complete. Rename or delete it, then try again.")
        folder.parent.mkdir(parents=True, exist_ok=True)
        _clear_leftovers(folder.parent)
        if shutil.disk_usage(folder.parent).free < _ROOM:
            raise InstallError(
                f"There isn't enough room on the disk: it takes "
                f"{_ROOM / 1e9:.1f} GB while it is installed.")
        making = Path(tempfile.mkdtemp(prefix=_MAKING, dir=folder.parent))
        try:
            archive = making / _BUNDLES[sys.platform].name
            self._download(_BUNDLES[sys.platform], archive)
            self._say("Unpacking LaTeX. This takes a minute or two…")
            self._unpack(archive)
            made = making / "TinyTeX"
            self._try_out(made, making)
            self._say("Putting LaTeX in place…")
            _rename(made, folder)
        finally:
            shutil.rmtree(making, ignore_errors=True)
        engine = latex_engine_in(folder)
        if engine is None:
            raise InstallError(f"LaTeX didn't stay in {folder}.")
        return engine

    def _download(self, bundle: Bundle, target: Path) -> None:
        """Fetch *bundle*, going on from where it broke off if it does."""
        done, failures, digest = 0, 0, hashlib.sha256()
        with open(target, "wb") as out:
            while done < bundle.size:
                self._say("Connecting…" if not done else "Reconnecting…")
                before = done
                headers = {"User-Agent": "GetCases"}
                if done:
                    headers["Range"] = f"bytes={done}-"
                problem: Exception = ConnectionError(
                    "the connection was closed")
                try:
                    with urllib.request.urlopen(
                            urllib.request.Request(
                                f"{_FROM}{_RELEASE}/{bundle.name}",
                                headers=headers),
                            timeout=60,
                            context=updater._ssl_context()) as answer:
                        if done and answer.status != 206:   # all of it again
                            out.seek(0)
                            out.truncate()
                            done, before, digest = 0, 0, hashlib.sha256()
                        while chunk := answer.read(1 << 18):
                            out.write(chunk)
                            digest.update(chunk)
                            done += len(chunk)
                            self._say(
                                f"Downloading LaTeX: {done / 1e6:.0f} of "
                                f"{bundle.size / 1e6:.0f} MB…")
                except urllib.error.HTTPError as exc:
                    if exc.code < 500:
                        raise InstallError(
                            "The download isn't where it was (error "
                            f"{exc.code}).") from exc
                    problem = exc
                except _BROKEN_OFF as exc:
                    problem = exc
                if done < bundle.size:
                    failures = 1 if done > before else failures + 1
                    if failures >= _TRIES:
                        raise problem
                    self._stop.wait(3)
        if digest.hexdigest() != bundle.sha256:
            raise InstallError(
                "What was downloaded isn't what was expected, so it was "
                "thrown away. Try again; if it happens again, something on "
                "your network may be changing downloads.")

    def _unpack(self, archive: Path) -> None:
        # The Windows one unpacks itself, into the folder it is run in.
        command = ([str(archive), "-y"] if sys.platform == "win32"
                   else ["/usr/bin/tar", "-xf", str(archive)])
        run = subprocess.Popen(
            command, cwd=archive.parent, stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        while run.poll() is None:
            if self._stop.wait(.2):
                run.kill()
                run.wait()
                raise _Stopped
        if run.returncode:
            raise InstallError("The download couldn't be unpacked (error "
                               f"{run.returncode}).")
        archive.unlink()

    def _try_out(self, made: Path, scratch: Path) -> None:
        """Typeset a page as an opinion is, before it is counted on."""
        self._say("Checking that it works…")
        engine = latex_engine_in(made)
        if engine is None:
            raise InstallError("The download has no LaTeX in it.")
        worked, log = compile_latex(_SAMPLE, engine,
                                    str(scratch / "sample.pdf"))
        if not worked:
            print(f"[latex] the sample page: {log}")
            raise InstallError("LaTeX was downloaded, but it doesn't work on "
                               "this computer.")


def _why(exc: Exception) -> str:
    if isinstance(exc, InstallError):
        return str(exc)
    if isinstance(exc, _BROKEN_OFF):
        return ("The download didn't finish. Check your internet connection "
                "and try again.")
    return f"LaTeX couldn't be installed: {exc}"


def _clear_leftovers(parent: Path) -> None:
    """What is left of one that GetCases was quit in the middle of.  Not
    today's, which another GetCases may be in the middle of now."""
    for left in parent.glob(_MAKING + "*"):
        try:
            if time.time() - left.stat().st_mtime > 86400:
                shutil.rmtree(left, ignore_errors=True)
        except OSError:
            pass


def _rename(made: Path, folder: Path, wait_s: float = 30.0) -> None:
    """Windows won't while an antivirus program is reading what is new."""
    until = time.monotonic() + wait_s
    while True:
        try:
            os.rename(made, folder)
            return
        except PermissionError:
            if time.monotonic() > until:
                raise
            time.sleep(.5)


job = Install()
