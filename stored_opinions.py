"""The Database menu: the opinions kept on this computer.

Finding one and opening it, fetching it again or deleting it; taking in
another copy of the database file; and rebuilding its index.
"""

from __future__ import annotations

import threading
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, ttk
from typing import Callable, Optional

import widgets
from lookup_dialogs import LineBox
from widgets import (
    ensure_modern_ttk_styles,
    ui_button,
    ui_frame,
    ui_label,
    ui_toplevel,
)


def _database(app):
    """The database, or None, having said so, when it cannot be opened."""
    db = app._get_opinion_db()
    if db is None:
        messagebox.showwarning("Database Unavailable",
                               "The opinion database could not be opened.")
    return db


def find(app) -> None:
    """Find Opinion in Database…: by party, citation or Google Scholar
    number, without going to the network."""
    db = _database(app)
    if db is None:
        return

    def go(box: LineBox, typed: str) -> None:
        try:
            found = db.find(typed)
        except Exception as exc:
            box.say(f"Search error: {exc}")
            return
        if not found:
            box.say(f"No opinion in the database for {typed!r}.")
            return
        # One alone is listed too: the list is where it is opened, fetched
        # again or deleted.
        box.window.destroy()
        FoundOpinions(app, found)

    LineBox(app, "Find Opinion in Database", "Find", go, prompt="Search:",
            hint=f"{db.count()} opinions stored   ·   "
                 "e.g.  Roe v. Wade   ·   410 U.S. 113   ·   "
                 "<Scholar number>")


def open_stored(app, scholar_id: str) -> None:
    """Open a stored opinion — or, for one Google Scholar is still expected
    to revise, Scholar's current version of it, which then replaces the
    stored copy (see GoogleScholarFetcher.current)."""
    db = app._get_opinion_db()
    if db is None:
        return
    record = db.get_by_scholar_id(scholar_id)
    if not record or not record.get("html"):
        messagebox.showwarning("Not in Database",
                               "That opinion is no longer in the database.")
        return
    stored = (record.get("url", ""), record["html"])
    fetcher = app.scholar_fetcher()
    if fetcher is None:
        app._open_scholar_window(*stored, None, None, "from database", True)
        return
    app._status_var.set("Opening the stored opinion…")

    def run() -> None:
        try:
            opened = fetcher.current(stored)
        except Exception as exc:
            print(f"[db] checking Scholar for a newer version failed: {exc}")
            opened = stored
        note = ("from database" if opened is stored
                else "from Google Scholar (newer than the database's)")
        app._post_root(app._open_scholar_window, *opened, None, None, note,
                       True)

    threading.Thread(target=run, daemon=True).start()


# -- the file itself -----------------------------------------------------------


def _work(app, saying: str, failed: str, work: Callable[[], object],
          done: Callable[[object], None]) -> None:
    """Do *work* on a thread, *saying* so in the main window; then *done*
    with what it gave, or a box headed *failed*."""
    app._status_var.set(saying)

    def run() -> None:
        try:
            result = work()
        except Exception as exc:
            app._post_root(app._status_var.set, f"{failed}.")
            app._post_root(messagebox.showerror, failed, str(exc))
            return
        app._post_root(done, result)

    threading.Thread(target=run, daemon=True).start()


def merge(app) -> None:
    """Merge In Database File…: take in another ``opinions.jsonl``, one from
    GitHub or a colleague say.  An opinion already here, by its Scholar
    number, is left as it is."""
    db = _database(app)
    if db is None:
        return
    path = filedialog.askopenfilename(
        title="Choose an opinions.jsonl to merge in",
        filetypes=[("Opinion database", "*.jsonl"), ("All files", "*.*")])
    if not path:
        return
    if Path(path).resolve() == Path(db.jsonl_path).resolve():
        messagebox.showinfo("Merge",
                            "That is already the current database file.")
        return

    def done(stats: dict) -> None:
        app._status_var.set(f"Merged: +{stats['added']} new, "
                            f"{stats['skipped']} already present.")
        said = (f"Added {stats['added']} new opinion(s).\n"
                f"Skipped {stats['skipped']} already in the database.")
        if stats["errors"]:
            said += f"\n{stats['errors']} line(s) could not be read."
        if stats["added"]:
            said += (f"\n\nRemember to commit {Path(db.jsonl_path).name} "
                     "to Git to sync the change.")
        messagebox.showinfo("Merge Complete", said)

    _work(app, "Merging database file…", "Merge Failed",
          lambda: db.merge_from(path), done)


def rebuild(app) -> None:
    """Rebuild Search Index: after ``opinions.jsonl`` was edited by hand, or
    a Git merge of it resolved."""
    db = _database(app)
    if db is None:
        return

    def work() -> int:
        db.rebuild_index()
        return db.count()

    def done(count: int) -> None:
        app._status_var.set(f"Search index rebuilt — {count} opinions.")
        messagebox.showinfo(
            "Index Rebuilt",
            f"Search index rebuilt from {Path(db.jsonl_path).name}.\n"
            f"{count} opinion(s) indexed.")

    _work(app, "Rebuilding search index…", "Rebuild Failed", work, done)


# -- the opinions a search found --------------------------------------------------


class FoundOpinions:
    """The stored opinions a search found, to open one, fetch it from Google
    Scholar again (which adds reporter pages printed since), or delete it."""

    _COLUMNS = (("name", "Case", 320), ("cite", "Citation", 150),
                ("court", "Court", 90), ("year", "Year", 60))

    def __init__(self, app, found: list) -> None:
        self._app = app
        self._found = {str(i): opinion for i, opinion in enumerate(found)}
        self._busy = False
        win = self._win = ui_toplevel(app.root)
        win.title("Opinions in Database")
        win.geometry("680x440")
        win.minsize(440, 280)
        ensure_modern_ttk_styles(win)
        frame = ui_frame(win)
        frame.pack(fill="both", expand=True, padx=14, pady=12)
        ui_label(
            frame, "1 opinion found" if len(found) == 1
            else f"{len(found)} opinions match — choose one",
            size=14, weight="bold", anchor="w").pack(anchor="w", fill="x")
        card = ui_frame(frame, card=True)
        card.pack(fill="both", expand=True, pady=(8, 6))
        modern = widgets.CTK_AVAILABLE
        tree = self._tree = ttk.Treeview(
            card, columns=[key for key, _title, _width in self._COLUMNS],
            show="headings", selectmode="browse", height=8,
            style="Modern.Treeview" if modern else "Treeview")
        for key, title, width in self._COLUMNS:
            tree.heading(key, text=title)
            tree.column(key, width=width, anchor="w")
        for row, opinion in self._found.items():
            tree.insert("", "end", iid=row, values=self._cells(opinion))
        pad = 8 if modern else 0
        tree.pack(fill="both", expand=True, padx=pad, pady=pad)
        self._said = tk.StringVar(value="")
        ui_label(frame, muted=True, anchor="w", textvariable=self._said).pack(
            fill="x", pady=(0, 6))
        buttons = ui_frame(frame)
        buttons.pack(fill="x")
        ui_button(buttons, "Open", command=self._open, primary=True,
                  width=92).pack(side="right")
        ui_button(buttons, "Cancel", command=win.destroy, width=88).pack(
            side="right", padx=(0, 8))
        ui_button(buttons, "Delete", command=self._delete, width=88).pack(
            side="left")
        ui_button(buttons, "Refresh Opinion", command=self._refresh,
                  width=136).pack(side="left", padx=(8, 0))
        tree.bind("<Double-1>", lambda _e: self._open())
        tree.selection_set("0")
        tree.focus_set()

    @staticmethod
    def _cells(opinion: dict) -> tuple:
        return (opinion.get("name") or "(unknown)", opinion.get("cite", ""),
                opinion.get("court", ""), opinion.get("year", ""))

    def _chosen(self) -> Optional[tuple[str, dict]]:
        """The row chosen and its opinion; None while one is being worked
        on."""
        rows = self._tree.selection()
        if not rows or self._busy:
            return None
        return rows[0], self._found[rows[0]]

    @staticmethod
    def _name(opinion: dict) -> str:
        return opinion.get("name") or opinion.get("cite") or "this opinion"

    def _work(self, saying: str, work: Callable[[], object],
              done: Callable[[object], None]) -> None:
        """Do *work* on a thread, *saying* so, then *done* with what it
        gave."""
        self._busy = True
        self._said.set(saying)

        def finish(result) -> None:
            self._busy = False
            if self._win.winfo_exists():
                done(result)

        def run() -> None:
            result = work()
            self._app._post_root(finish, result)

        threading.Thread(target=run, daemon=True).start()

    def _open(self) -> None:
        chosen = self._chosen()
        if chosen is not None:
            self._win.destroy()
            open_stored(self._app, chosen[1]["scholar_id"])

    # -- deleting ----------------------------------------------------------------

    def _delete(self) -> None:
        chosen = self._chosen()
        if chosen is None:
            return
        row, opinion = chosen
        name = self._name(opinion)
        if not messagebox.askyesno(
            "Delete Opinion",
            f"Remove “{name}” from the local database?\n\n"
            "It will not be served from any cache again — opening the case "
            "later will fetch it fresh from Google Scholar.",
            parent=self._win,
        ):
            return

        def done(problem: str) -> None:
            if problem:
                self._said.set(problem)
                return
            self._tree.delete(row)
            self._said.set(f"Deleted {name}.")
            if not self._tree.get_children():
                self._win.destroy()

        self._work("Deleting…",
                   lambda: self._deleted(opinion["scholar_id"]), done)

    def _deleted(self, scholar_id: str) -> str:
        """Delete the opinion; what went wrong, if anything did."""
        try:
            db = self._app._get_opinion_db()
            record = db.get_by_scholar_id(scholar_id) if db else None
            if not db or not db.delete(scholar_id):
                return "Delete failed."
            # The pages fetched lately are kept as well: left there, the
            # copy deleted would come back at the next opening.
            fetcher = self._app.scholar_fetcher()
            if fetcher is not None and record and record.get("url"):
                fetcher.purge_cached_opinion(record["url"])
        except Exception as exc:
            return f"Delete failed: {exc}"
        return ""

    # -- fetching again -------------------------------------------------------------

    def _refresh(self) -> None:
        """Replace the stored copy with Google Scholar's of today."""
        chosen = self._chosen()
        if chosen is None:
            return
        row, opinion = chosen
        fetcher = self._app.scholar_fetcher()
        if fetcher is None:
            self._said.set(
                "Refreshing needs beautifulsoup4 (pip install beautifulsoup4).")
            return
        db = self._app._get_opinion_db()
        if db is None:
            return
        record = db.get_by_scholar_id(opinion["scholar_id"])
        if not record or not record.get("url"):
            self._said.set("No Scholar URL stored for this opinion.")
            return
        name = self._name(opinion)

        def done(result: tuple) -> None:
            said, new = result
            self._said.set(said)
            if new is not None:
                self._found[row] = new
                self._tree.item(row, values=self._cells(new))

        self._work(f"Fetching the latest Google Scholar version of {name}…",
                   lambda: self._refetched(fetcher, db, record, name), done)

    @staticmethod
    def _refetched(fetcher, db, record: dict,
                   name: str) -> tuple[str, Optional[dict]]:
        """What to say of the opinion fetched again, and its new entry here,
        if it was."""
        try:
            page = fetcher.refetch_by_url(record["url"])
            if not page:
                return ("Google Scholar didn't return the opinion (blocked "
                        "or unavailable) — kept the stored copy."), None
            url, html = page
            # Keeps what was found out since and the page itself cannot say.
            new = db.update_opinion(url, html)
        except Exception as exc:
            return f"Refresh failed: {exc}", None
        if new is None:
            return ("The fetched page carries no Scholar id — kept the "
                    "stored copy."), None
        longer = len(html) - len(record.get("html") or "")
        return (f"Updated {name} to the latest Google Scholar version "
                f"({longer:+,} characters)."), {
            "scholar_id": new["scholar_id"], "name": new.get("name", ""),
            "cite": (new.get("cites") or [""])[0],
            "court": new.get("court", ""), "year": new.get("year", "")}
