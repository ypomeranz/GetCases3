"""GetCases.app puts its next version in its own place.

A browser marks what it downloads, and macOS asks about each marked app that
Apple does not vouch for: with every version, "Open Anyway" again.  What a
program fetches itself is not marked, so a version put in place by the one
before it opens without a word.

macOS having no say, this makes sure for itself.  GitHub's own SHA-256 tells
the file is the one published; and the app in it has to be signed with
GetCases' key (mac/make_key.sh), which is not on GitHub to be read.

    python3 mac_update.py

prints what an app has to meet, for mac/build.sh to test what it built.
"""

from __future__ import annotations

import hashlib
import os
import platform
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Callable, Optional

import app_files

APP = "GetCases.app"
RELEASES = "https://github.com/ypomeranz/GetCases3/releases/latest"
IDENTIFIER = "org.getcases.GetCases"
#: The SHA-1 of the certificate GetCases is signed with.  With another key,
#: copies already out would no longer update themselves.
CERTIFICATE = "10c9068ec476ba0270311ea597203c7892089b13"
#: What the shell that swaps the two needs, and not what PyInstaller sets for
#: this program and its own.
_ENV = {"PATH": "/usr/bin:/bin:/usr/sbin:/sbin"}

#: Run by itself as GetCases quits: a program whose files are changed under it
#: comes to grief.  The old app is moved aside and not deleted until the new
#: one is there, and comes back if that fails.
_SWAP = r"""
pid=$1 app=$2 folder=$3 failed=$4
tries=0
while kill -0 "$pid" 2> /dev/null; do
    tries=$((tries + 1))
    [ $tries -lt 600 ] || exit 1
    sleep 0.2
done
why=$(mv "$app" "$folder/old.app" 2>&1)
if [ $? = 0 ]; then
    why=$(mv "$folder/GetCases.app" "$app" 2>&1)
    if [ $? = 0 ]; then
        why=
    else
        rm -rf "$app"
        mv "$folder/old.app" "$app"
        why=${why:-it could not be moved}
    fi
else
    why=${why:-it could not be moved}
fi
[ -z "$why" ] || printf '%s\n' "$why" > "$failed"
[ ! -d "$app" ] || rm -rf "$folder"
open "$app"
"""


class CannotUpdate(Exception):
    """Why a new version was not put in place, for the reader."""


def requirement(certificate: str = CERTIFICATE) -> str:
    """What codesign is to find an app to be."""
    return (f'identifier "{IDENTIFIER}" and '
            f'certificate leaf = H"{certificate}"')


def _failed_note() -> Path:
    return app_files.user_dir() / "update-failed.txt"


def _folder() -> Path:
    """Where the next version waits: on the same disk as Applications, so
    that putting it there is a matter of its name."""
    return Path.home() / "Library" / "Caches" / "GetCases" / "update"


def running_app() -> Optional[Path]:
    """The app that is running, where it can be replaced: not one started
    where it was downloaded, which macOS runs from a copy that cannot be
    written to, nor one another user put there."""
    if sys.platform != "darwin" or not app_files.packaged():
        return None
    bundle = next((folder for folder in app_files.program().parents
                   if folder.suffix == ".app"), None)
    if (bundle is None or "AppTranslocation" in bundle.parts
            or not os.access(bundle, os.W_OK)
            or not os.access(bundle.parent, os.W_OK)):
        return None
    return bundle


def published(release: dict) -> Optional[dict]:
    """Of the files of a *release* (updater.latest_release), the one for this
    Mac's kind of processor."""
    name = f"GetCases-mac-{platform.machine()}.zip"
    return next((file for file in release.get("files") or ()
                 if file["name"] == name and file["url"]), None)


def _run(*command: str) -> None:
    done = subprocess.run(command, capture_output=True, text=True, env=_ENV)
    if done.returncode:
        raise CannotUpdate((done.stderr or done.stdout).strip()
                           or f"{command[0]} failed")


def fetch(file: dict, said: Callable = lambda _percent: None, *,
          certificate: str = CERTIFICATE, folder: Optional[Path] = None
          ) -> Path:
    """Download *file* and return the app in it, sure that it is GetCases.
    *said* is told how much has come, in hundredths."""
    import updater

    folder = folder or _folder()
    shutil.rmtree(folder, ignore_errors=True)
    folder.mkdir(parents=True)
    archive = folder / "GetCases.zip"
    digest, had, last = hashlib.sha256(), 0, -1
    with updater.opened(file["url"]) as answer, archive.open("wb") as out:
        while block := answer.read(1 << 18):
            out.write(block)
            digest.update(block)
            had += len(block)
            percent = min(100, had * 100 // (file.get("size") or had))
            if percent != last:
                said(percent)
                last = percent
    if file.get("digest") not in ("", None, "sha256:" + digest.hexdigest()):
        raise CannotUpdate("What was downloaded is not what was published.")
    _run("/usr/bin/ditto", "-x", "-k", str(archive), str(folder))
    archive.unlink()
    bundle = folder / APP
    try:
        _run("/usr/bin/codesign", "--verify", "--deep", "--strict",
             "-R=" + requirement(certificate), str(bundle))
    except CannotUpdate as exc:
        print(f"[update] {exc}")
        shutil.rmtree(folder, ignore_errors=True)
        raise CannotUpdate("The new version is not signed with GetCases' "
                           "key, so it was not installed.") from None
    return bundle


def swap_when_closed(bundle: Path, new: Path, pid: int = 0) -> None:
    """Have *new* take *bundle*'s place and be opened, once this GetCases (or
    the program *pid*) has quit."""
    note = _failed_note()
    note.parent.mkdir(parents=True, exist_ok=True)
    note.unlink(missing_ok=True)
    subprocess.Popen(
        ["/bin/sh", "-c", _SWAP, "getcases-update", str(pid or os.getpid()),
         str(bundle), str(new.parent), str(note)],
        env={**_ENV, **{key: os.environ[key] for key in
                        ("HOME", "USER", "TMPDIR", "LANG")
                        if key in os.environ}},
        cwd="/", start_new_session=True, stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def take_failure() -> str:
    """Why the last swap failed, said once; "" if it did not."""
    note = _failed_note()
    try:
        why = note.read_text("utf-8").strip()
        note.unlink()
        return why
    except OSError:
        return ""


if __name__ == "__main__":
    print(requirement())
