"""A packaged GetCases made at home on a Windows computer: kept in a folder
that is not emptied, with shortcuts to it, and started with Windows if that is
wanted.

There is no installer.  The one file downloaded unpacks itself at every start,
which takes a quarter of a minute; installing copies what it has unpacked to
where programs of one user's go, with a program beside it that starts from
there at once (GetCases-installed.exe in GetCases.spec).  A later download put
in the old one's place the same way is how a packaged GetCases is updated, by
itself (see :mod:`windows_update`) or, opened by hand, if the reader agrees.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

import app_files
import windows_shell

#: What the program is given when Windows starts it: come up out of sight.
OUT_OF_SIGHT = "--background"
_LINK = "GetCases.lnk"
#: The program to install, as the one file carries it, and the folder of its
#: files, which PyInstaller names.
_PROGRAM = "GetCases-installed.exe"
_FILES = "_internal"
_ABOUT = "Look up cases, statutes and regulations"


def possible() -> bool:
    return sys.platform == "win32" and app_files.packaged()


def installed_program() -> Path:
    """Where the program goes, there or not."""
    local = os.environ.get("LOCALAPPDATA")
    base = Path(local) if local else Path.home() / "AppData" / "Local"
    return base / "Programs" / "GetCases" / "GetCases.exe"


def is_installed_one() -> bool:
    """Whether the GetCases running is the one kept there."""
    try:
        return app_files.program() == installed_program().resolve()
    except OSError:
        return False


def _built(files: Path) -> str:
    """When the GetCases whose *files* these are was built, or ""."""
    try:
        return str(json.loads((files / "build_info.json").read_text("utf-8"))
                   ["built"])
    except (OSError, ValueError, KeyError, TypeError):
        return ""


def replaces_installed() -> bool:
    """Whether there is an installed GetCases and this is a later one."""
    if not possible() or is_installed_one():
        return False
    program = installed_program()
    return program.is_file() and (
        _built(program.with_name(_FILES)) < _built(app_files.bundled("")))


def install(wait_s: float = 20.0) -> Path:
    """Put this GetCases where programs go, in place of any there, and return
    its program.  Opinions kept beside this one go to the folder the installed
    one keeps them in, unless there are some there already.  An older
    GetCases just told to quit takes a moment to let its files go: *wait_s*,
    at most."""
    target = installed_program()
    if is_installed_one():
        return target
    files, new, old = (target.with_name(_FILES + end)
                       for end in ("", ".new", ".old"))
    for leftover in (new, old):
        if leftover.exists():
            shutil.rmtree(leftover)
    target.parent.mkdir(parents=True, exist_ok=True)
    shutil.copytree(app_files.bundled(""), new, ignore=lambda _dir, names: [
        name for name in names if name == _PROGRAM])
    scratch = target.with_name("GetCases.new.exe")
    shutil.copyfile(app_files.bundled(_PROGRAM), scratch)
    until = time.monotonic() + wait_s
    while files.exists():
        try:
            os.rename(files, old)
            break
        except PermissionError:
            if time.monotonic() > until:
                shutil.rmtree(new, ignore_errors=True)
                scratch.unlink(missing_ok=True)
                raise
            time.sleep(.5)
    try:
        os.rename(new, files)
        os.replace(scratch, target)
    except OSError:
        # Back to how it was, whole.
        if old.exists():
            shutil.rmtree(files, ignore_errors=True)
            os.rename(old, files)
        raise
    shutil.rmtree(old, ignore_errors=True)
    for name in ("data", "US Reports"):
        beside = app_files.program().parent / name
        kept = app_files.user_dir() / name
        if beside.is_dir() and not kept.exists():
            shutil.copytree(beside, kept)
    return target


def start_installed() -> None:
    """Start the installed GetCases, as nothing to do with this one."""
    program = installed_program()
    subprocess.Popen([str(program)], cwd=program.parent, env={
        **os.environ, "PYINSTALLER_RESET_ENVIRONMENT": "1"})


# -- shortcuts ----------------------------------------------------------------

def _link(where: str) -> Path:
    return windows_shell.folder(where) / _LINK


def add_shortcuts(program: Path) -> None:
    """In the Start menu, and on the desktop."""
    for where in (windows_shell.START_MENU, windows_shell.DESKTOP):
        link = _link(where)
        link.parent.mkdir(parents=True, exist_ok=True)
        windows_shell.make_shortcut(link, program, "", _ABOUT)


def starts_with_windows() -> bool:
    try:
        return _link(windows_shell.AT_SIGN_IN).exists()
    except OSError:
        return False


def start_with_windows(on: bool, program: "Path | None" = None) -> None:
    """Have GetCases start, out of sight, when this user signs in, or not."""
    link = _link(windows_shell.AT_SIGN_IN)
    if on:
        link.parent.mkdir(parents=True, exist_ok=True)
        windows_shell.make_shortcut(link, program or app_files.program(),
                                    OUT_OF_SIGHT, _ABOUT)
    else:
        link.unlink(missing_ok=True)
