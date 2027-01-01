"""Settings ▸ Check for Updates…: the latest version fetched from GitHub and
put in place of this one, with the saved opinions kept.

A version comes with a database of opinions of its own.  The reader's is
copied aside first, and merged into the new one when the app next starts
(:func:`merge_saved_opinions`).
"""

from __future__ import annotations

import hashlib
import shutil
import sys
import tempfile
import threading
import time
import webbrowser
from pathlib import Path
from tkinter import messagebox

import app_files
import app_settings
import installation
import mac_update
import new_version
import windows_update
from app_settings import load_config, save_config

TITLE = "Check for Updates"


def check(app) -> None:
    """Ask GitHub whether the main branch is newer than the installed version
    and, if so, offer to download it and restart."""
    if getattr(sys, "frozen", False):
        # The updater replaces the .py files beside the program; a packaged
        # build has none to replace.
        app._status_var.set("Checking for updates…")
        threading.Thread(target=lambda: app.post_root(
            _checked_release, app, _newer_release()), daemon=True).start()
        return
    app._status_var.set("Checking for updates…")

    def run() -> None:
        try:
            import updater
            found = updater.check(load_config().get("installed_commit"))
        except Exception as exc:
            found = {"ok": False, "error": f"Update check failed: {exc}"}
        app.post_root(_checked, app, found)

    threading.Thread(target=run, daemon=True).start()


def _newer_release() -> dict:
    """What GitHub has that is newer than this packaged GetCases (worker
    thread): its "url", or none, or an "error"."""
    try:
        import updater
        release = updater.latest_release()
    except Exception as exc:
        return {"error": f"Update check failed: {exc}"}
    build = app_files.build_info()
    built = str(build.get("built") or "")
    if not release or not built or release["published"] <= built:
        return {}
    if release["version"] and release["version"] <= updater.version_numbers(
            str(build.get("version") or "")):
        return {}
    # Every build is older than its own publication.
    with open(app_files.program(), "rb") as file:
        own = "sha256:" + hashlib.file_digest(file, "sha256").hexdigest() \
            if hasattr(hashlib, "file_digest") else ""
    return {} if own and own in [
        file["digest"] for file in release["files"]] else release


def _checked_release(app, found: dict) -> None:
    if found.get("error"):
        app._status_var.set("Update check failed.")
        messagebox.showerror(TITLE, found["error"])
    elif not found:
        app._status_var.set("GetCases is up to date.")
        messagebox.showinfo(TITLE, "You're running the latest version.")
    elif _own() and _own().running_app() and _own().published(found):
        _offer_to_install(app, found)
    elif messagebox.askyesno(
            "Update Available",
            f"A newer GetCases was published on {found['published'][:10]}."
            "\n\nOpen the page to download it? "
            + ("Quit GetCases, then drag the new one to Applications in "
               "place of this one. " if sys.platform == "darwin" else
               "Once it has downloaded, open it: it takes this one's place. ")
            + "Your settings and saved opinions are kept."):
        webbrowser.open(found["url"])


def _own():
    """What puts a packaged GetCases's next version in its place here."""
    return {"darwin": mac_update, "win32": windows_update}.get(sys.platform)


def _offer_to_install(app, found: dict) -> None:
    """A packaged GetCases, where it can be replaced, replaces itself."""
    program, file = _own().running_app(), _own().published(found)
    if not messagebox.askyesno(
            "Update Available",
            f"A newer GetCases was published on {found['published'][:10]}."
            f"\n\nInstall it now? GetCases will download it "
            f"({max(1, round(file['size'] / 1e6))} MB), close its windows "
            "and open again"
            + ("" if sys.platform == "darwin" else
               ", which takes up to a minute")
            + ". Your settings and saved opinions are kept."):
        app._status_var.set("")
        return

    def came(percent: int) -> None:
        app.post_root(app._status_var.set,
                      f"Downloading the new GetCases… {percent}%"
                      if percent < 100 else "Checking the new GetCases…")

    def run() -> None:
        try:
            new = _own().fetch(file, came)
        except Exception as exc:
            app.post_root(_update_failed, app, str(exc), found["url"])
        else:
            app.post_root(_swap, app, program, new)

    threading.Thread(target=run, daemon=True).start()


def _swap(app, program: Path, new: Path) -> None:
    app._status_var.set("Update downloaded — restarting…")
    try:
        _own().swap_when_closed(program, new)
    except OSError as exc:
        _update_failed(app, str(exc))
    else:
        app.root.destroy()


def _update_failed(app, why: str, url: str = "") -> None:
    app._status_var.set("Update failed.")
    if messagebox.askyesno(
            "Update Failed",
            f"The new GetCases was not installed:\n\n{why}\n\nThis one is as "
            "it was. Open the page to download the new one yourself?"):
        webbrowser.open(url or new_version.RELEASES)


def say_if_update_failed(app) -> bool:
    """GetCases was opened again after its new version could not be put in
    its place: say so.  False where that did not happen."""
    why = new_version.take_failure() if _own() else ""
    if not why:
        return False
    if sys.platform == "darwin" and "not permitted" in why:
        why = ("macOS did not let GetCases replace itself. Turn on GetCases "
               "under System Settings → Privacy & Security → App Management, "
               "then check for updates again.")
    _update_failed(app, why)
    return True


def offer_to_replace(app) -> None:
    """A download of GetCases was opened where an older one is installed: put
    it in that one's place, if the reader agrees, and go on as it."""
    version = app_files.build_info().get("version") or ""
    if not messagebox.askyesno(
            "Update GetCases?",
            "An older version of GetCases is installed on this computer. "
            f"Replace it with this one ({version})?\n\nYour settings, "
            "bookmarks and saved opinions are kept."):
        app.open_first_window()
        return

    def run() -> None:
        try:
            installation.install()
            app.post_root(_replaced, app, "")
        except OSError as exc:
            app.post_root(_replaced, app, str(exc))

    threading.Thread(target=run, daemon=True).start()


def _replaced(app, problem: str) -> None:
    if problem:
        messagebox.showerror(
            "Update GetCases?", f"It couldn't be replaced: {problem}\n\n"
            "Quit GetCases (right-click the scales by the clock), then open "
            "the new one again.")
        app.open_first_window()
    else:
        messagebox.showinfo(
            "GetCases Updated", "Done. Your shortcuts now open the new "
            "version, and you can delete the file you downloaded.")
        app.go_on_installed()


def _checked(app, found: dict) -> None:
    reason = found.get("reason")
    if not found.get("ok"):
        app._status_var.set("Update check failed.")
        messagebox.showerror(
            TITLE, found.get("error") or "Could not check for updates.")
        return
    if not found.get("update"):
        app._status_var.set("GetCases is up to date.")
        messagebox.showinfo(
            TITLE, reason or "You're running the latest version.")
        return
    date = (found.get("latest_date") or "")[:10]
    if messagebox.askyesno(
            "Update Available",
            (reason or "A newer version is available.")
            + (f"\nLatest change: {date}" if date else "")
            + "\n\nUpdate now? GetCases will download the latest files from "
              "GitHub and restart.\n\nYour saved opinions will be preserved."):
        app._status_var.set("Downloading update…")
        threading.Thread(target=_update, daemon=True, args=(
            app, found.get("latest_sha") or "")).start()


def _update(app, version: str) -> None:
    """Put the latest *version* in place of this one and start it (worker
    thread).  Every file is verified before anything on disk is
    overwritten."""
    import opinion_db
    import updater
    staging = None
    try:
        _keep_saved_opinions(opinion_db.data_dir() / "opinions.jsonl")
        staging = Path(tempfile.mkdtemp(prefix="getcases_update_"))
        updater.apply_over(updater.download_and_stage(staging),
                           updater.app_dir())
        # The search index is read afresh from the new opinions.jsonl.
        for name in ("opinions.index.db", "opinions.index.db-wal",
                     "opinions.index.db-shm"):
            try:
                (opinion_db.data_dir() / name).unlink()
            except OSError:
                pass                # there is none
        _remember(installed_commit=version)
        app.post_root(_restart, app)
    except Exception as exc:
        app.post_root(_failed, app, str(exc))
    finally:
        if staging is not None:
            shutil.rmtree(staging, ignore_errors=True)


def _keep_saved_opinions(saved: Path) -> None:
    """Copy the *saved* opinions out of the app's folder, where nothing the
    update does can touch them, and leave word that they are to be merged
    back.  Before any file is overwritten: an update that fails halfway
    restores them all the same, and merging into a file never replaced does no
    harm."""
    if not saved.is_file():
        return
    folder = app_settings.CONFIG_PATH.parent
    folder.mkdir(parents=True, exist_ok=True)
    backup = folder / f"opinions.pre-update-{int(time.time())}.jsonl"
    shutil.copy2(saved, backup)
    _remember(pending_opinions_merge=str(backup))


def _remember(**settings) -> None:
    config = load_config()
    config.update(settings)
    save_config(config)


def _restart(app) -> None:
    app._status_var.set("Update installed — restarting…")
    import updater
    try:
        updater.relaunch()
    finally:
        app.root.destroy()


def _failed(app, why: str) -> None:
    app._status_var.set("Update failed.")
    messagebox.showerror(
        "Update Failed",
        f"The update could not be completed:\n\n{why}\n\n"
        "Your saved opinions were not changed.")


def merge_saved_opinions(app) -> None:
    """After an update and its restart, merge the opinions kept aside into
    the new version's, and delete the copy.  One that fails is tried again the
    next time the app starts."""
    backup = load_config().get("pending_opinions_merge")
    if not backup:
        return
    kept = Path(backup)
    try:
        if kept.is_file():
            db = app.opinions.get()
            if db is None:
                return
            merged = db.merge_from(kept)
            print(f"[update] restored saved opinions: {merged}")
            app._status_var.set(
                f"Update complete — {merged.get('added', 0)} saved "
                "opinion(s) preserved.")
            try:
                kept.unlink()
            except OSError as exc:
                print(f"[update] {kept} is left behind: {exc}")
        config = load_config()
        config.pop("pending_opinions_merge", None)
        save_config(config)
    except Exception as exc:
        print("[update] post-update merge failed (will retry next launch): "
              f"{exc}")
