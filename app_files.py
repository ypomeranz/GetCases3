"""Where this GetCases keeps its files, run from its source or packaged as one
program (PyInstaller; see GetCases.spec).

A packaged one runs from a folder it unpacks afresh at every start and deletes
at exit, so what must last — saved opinions, downloaded volumes, the browser
extension a browser reads at each start — goes in a folder of the reader's
own.  An early one kept its opinions beside the program: where such a folder
is, it is still used.
"""

from __future__ import annotations

import json
import os
import shutil
import sys
from pathlib import Path

EXTENSION = "browser_extension"


def packaged() -> bool:
    return bool(getattr(sys, "frozen", False))


def program() -> Path:
    """The program's own file, where it is packaged."""
    return Path(sys.executable).resolve()


def bundled(name: str) -> Path:
    """What the program came with, by its name."""
    base = getattr(sys, "_MEIPASS", "") if packaged() else ""
    return Path(base or Path(__file__).resolve().parent) / name


def user_dir() -> Path:
    """The folder of this user's where a packaged GetCases keeps its
    files."""
    home = Path.home()
    if sys.platform == "win32":
        return Path(os.environ.get("LOCALAPPDATA")
                    or home / "AppData" / "Local") / "GetCases"
    if sys.platform == "darwin":
        return home / "Library" / "Application Support" / "GetCases"
    return Path(os.environ.get("XDG_DATA_HOME")
                or home / ".local" / "share") / "GetCases"


def kept_dir(name: str) -> Path:
    """Where the folder *name* ("data", "US Reports") is: beside the source,
    or, packaged, beside the program if one is there already and otherwise
    in the user's own folder.  It is not made."""
    if not packaged():
        return Path(__file__).resolve().parent / name
    beside = program().parent / name
    return beside if beside.is_dir() else user_dir() / name


def build_info() -> dict:
    """The "version", "commit" and "built" (when) of a packaged GetCases;
    {} for one run from its source."""
    if not packaged():
        return {}
    try:
        info = json.loads(bundled("build_info.json").read_text("utf-8"))
        return info if isinstance(info, dict) else {}
    except (OSError, ValueError):
        return {}


# -- the browser extension's folder --------------------------------------------

def extension_folder() -> Path:
    """The folder a browser loads the extension from, there or not."""
    if not packaged():
        return bundled(EXTENSION)
    return user_dir() / EXTENSION


def put_extension_in_place(only_refresh: bool = False) -> Path:
    """Have the extension's folder hold this build's extension, and return
    it.  *only_refresh* leaves it unmade where the reader has none.

    The browser reads the folder at each start, so nothing is taken out of
    it, and a file is written only where it differs."""
    folder = extension_folder()
    if not packaged() or only_refresh and not folder.is_dir():
        return folder
    mark = folder.with_name(EXTENSION + ".version")
    built = str(build_info().get("built") or "")
    try:
        if (folder / "manifest.json").is_file() and built and (
                mark.read_text("utf-8") == built):
            return folder
    except OSError:
        pass                        # never put there, or by an older build
    source = bundled(EXTENSION)
    for path in sorted(source.rglob("*")):
        target = folder / path.relative_to(source)
        if path.is_dir():
            target.mkdir(parents=True, exist_ok=True)
            continue
        target.parent.mkdir(parents=True, exist_ok=True)
        if not (target.is_file()
                and target.read_bytes() == path.read_bytes()):
            shutil.copyfile(path, target)
    mark.write_text(built, encoding="utf-8")
    return folder
