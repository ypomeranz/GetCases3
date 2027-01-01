"""A packaged GetCases on Windows puts its next version in its own place.

Windows will not have a program written over while it runs, so the new one does
it: it is downloaded, started with the place it is to take, and the old one
quits.  The new one unpacks itself as at any start and, where the old one was
installed, installs itself over it (:mod:`installation`); where it was a file
opened wherever it was downloaded, it goes there.  Then it starts the GetCases
that is there, and is done.

"Windows protected your PC" is about what a browser downloads, and marks.
What a program fetches itself is not marked, so the new one opens without a
word; GitHub's SHA-256 tells that it is the one published.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Callable, Optional

import app_files
import installation
from new_version import CannotUpdate, download, failed_note

#: What the new version is given, before the program whose place it takes.
IN_PLACE_OF = "--in-place-of"
#: How long the old one may take to quit, in seconds.
_PATIENCE = 120.0


def _folder() -> Path:
    """Where the next version waits."""
    return app_files.user_dir() / "update"


def running_app() -> Optional[Path]:
    """The program that is running, where it can be replaced."""
    if sys.platform != "win32" or not app_files.packaged():
        return None
    program = app_files.program()
    try:
        # os.access knows nothing of Windows's own permissions.
        with tempfile.TemporaryFile(dir=program.parent):
            return program
    except OSError:
        return None


def published(release: dict) -> Optional[dict]:
    """Of the files of a *release* (updater.latest_release), the program, if
    GitHub says what it should be."""
    return next((file for file in release.get("files") or ()
                 if file["name"].lower() == "getcases.exe"
                 and file["url"] and file["digest"]), None)


def fetch(file: dict, said: Callable = lambda _percent: None) -> Path:
    """Download *file* and return it, sure that it is the one published."""
    new = _folder() / "GetCases.exe"
    download(file, new, said)
    return new


def _start(program: Path, *args: str) -> None:
    """Start a GetCases that has nothing to do with this one."""
    subprocess.Popen([str(program), *args], cwd=program.parent, env={
        **os.environ, "PYINSTALLER_RESET_ENVIRONMENT": "1"})


def swap_when_closed(program: Path, new: Path) -> None:
    """Have *new* take *program*'s place and start it, once this GetCases has
    quit."""
    failed_note().unlink(missing_ok=True)
    _start(new, IN_PLACE_OF, str(program))


def place_to_take(argv: "list[str]") -> Optional[Path]:
    """The program this GetCases was started to take the place of, if it
    was."""
    return (Path(argv[2]) if argv[1:2] == [IN_PLACE_OF] and len(argv) == 3
            else None)


def _same(one: Path, other: Path) -> bool:
    return (os.path.normcase(os.path.realpath(one))
            == os.path.normcase(os.path.realpath(other)))


def _write_over(program: Path, wait_s: float) -> None:
    """Put this program's file where *program* is, once that lets it."""
    scratch = program.with_name(program.stem + ".new.exe")
    until = time.monotonic() + wait_s
    try:
        shutil.copyfile(app_files.program(), scratch)
        while True:
            try:
                os.replace(scratch, program)
                return
            except PermissionError:
                if time.monotonic() > until:
                    raise
                time.sleep(.5)
    finally:
        scratch.unlink(missing_ok=True)


def take_place(old: Path, wait_s: float = _PATIENCE) -> None:
    """All that a GetCases started with :data:`IN_PLACE_OF` does.  Whatever
    happens, the one in *old*'s place is started: the old one, whole, if the
    new could not be put there, which says why (new_version.take_failure)."""
    try:
        if _same(old, installation.installed_program()):
            installation.install(wait_s)
        else:
            _write_over(old, wait_s)
    except (OSError, shutil.Error) as exc:
        note = failed_note()
        note.parent.mkdir(parents=True, exist_ok=True)
        note.write_text(
            "GetCases was still running, or its files were in use."
            if isinstance(exc, PermissionError) else str(exc), "utf-8")
    _start(old)


def clear_away(wait_s: float = 60.0) -> None:
    """Delete the download a version came in.  It started this GetCases, and
    may not have quit yet (worker thread)."""
    until = time.monotonic() + wait_s
    while _folder().exists():
        shutil.rmtree(_folder(), ignore_errors=True)
        if time.monotonic() > until:
            break
        time.sleep(1)
