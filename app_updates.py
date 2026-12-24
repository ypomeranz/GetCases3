"""Settings ▸ Check for Updates…: the latest version fetched from GitHub and
put in place of this one, with the saved opinions kept.

A version comes with a database of opinions of its own.  The reader's is
copied aside first, and merged into the new one when the app next starts
(:func:`merge_saved_opinions`).
"""

from __future__ import annotations

import shutil
import sys
import tempfile
import threading
import time
from pathlib import Path
from tkinter import messagebox

import app_settings
from app_settings import load_config, save_config

TITLE = "Check for Updates"


def check(app) -> None:
    """Ask GitHub whether the main branch is newer than the installed version
    and, if so, offer to download it and restart."""
    if getattr(sys, "frozen", False):
        # The updater replaces the .py files beside the program; a packaged
        # build has none to replace.
        messagebox.showinfo(
            TITLE,
            "This GetCases is a packaged program. To update it, build "
            "it again from the latest version of the source.")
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
