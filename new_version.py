"""What the packaged programs share in putting their next version in their own
place (see :mod:`mac_update` and :mod:`windows_update`)."""

from __future__ import annotations

import hashlib
import shutil
from pathlib import Path
from typing import Callable

import app_files

RELEASES = "https://github.com/ypomeranz/GetCases3/releases/latest"


class CannotUpdate(Exception):
    """Why a new version was not put in place, for the reader."""


def download(file: dict, to: Path,
             said: Callable = lambda _percent: None) -> None:
    """Have *file* of a release (updater.latest_release) at *to*, whose folder
    is emptied for it, sure that it is the one published: GitHub gives its
    SHA-256.  *said* is told how much has come, in hundredths."""
    import updater

    shutil.rmtree(to.parent, ignore_errors=True)
    to.parent.mkdir(parents=True, exist_ok=True)
    digest, had, last = hashlib.sha256(), 0, -1
    with updater.opened(file["url"]) as answer, to.open("wb") as out:
        while block := answer.read(1 << 18):
            out.write(block)
            digest.update(block)
            had += len(block)
            percent = min(100, had * 100 // (file.get("size") or had))
            if percent != last:
                said(percent)
                last = percent
    if file.get("digest") not in ("", None, "sha256:" + digest.hexdigest()):
        to.unlink()
        raise CannotUpdate("What was downloaded is not what was published.")


# -- what went wrong after the old one had quit ---------------------------------

def failed_note() -> Path:
    return app_files.user_dir() / "update-failed.txt"


def take_failure() -> str:
    """Why the last version was not put in place, said once; "" if it was."""
    note = failed_note()
    try:
        why = note.read_text("utf-8").strip()
        note.unlink()
        return why
    except OSError:
        return ""
