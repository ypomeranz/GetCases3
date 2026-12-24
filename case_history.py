"""The cases viewed last, and the History menu that lists them.

:class:`CaseHistory` keeps them in the config file, so that they are there the
next time the app runs: each with what it is opened again by (see
:mod:`saved_documents`).  The menu ends with the Supreme Court's latest
opinions (:mod:`latest_opinions_menu`).
"""

from __future__ import annotations

import re
import tkinter as tk
from typing import Callable, Optional

from app_settings import load_config, save_config
from latest_opinions_menu import LatestOpinionsMenu
from reading_cache import json_ready
from window_menus import menu_label

MOST = 15


def _one_line(text) -> str:
    return re.sub(r"\s+", " ", str(text or "")).strip()


class CaseHistory:

    def __init__(self, app) -> None:
        self._app = app
        self.latest_opinions = LatestOpinionsMenu(app)
        #: The cases, the last one viewed first: ``key``, ``label``, what
        #: opens it (``reopen``) and what is saved of it (``payload``).
        self.entries = self._read(load_config().get("case_history"))

    def _read(self, saved) -> list[dict]:
        entries = []
        for raw in saved[:MOST] if isinstance(saved, list) else ():
            if not isinstance(raw, dict):
                continue
            key = str(raw.get("key") or "").strip()
            label, payload = _one_line(raw.get("label")), raw.get("payload")
            reopen = self._app.saved_documents.opener(payload, label)
            if key and label and reopen is not None:
                entries.append({"key": key, "label": label, "reopen": reopen,
                                "payload": payload})
        return entries

    def record(self, key: str, label: str, payload: dict,
               reopen: Optional[Callable[[], None]] = None) -> None:
        """The case *key* was viewed, which puts it first.  It is opened again
        by *payload* — while the app runs by *reopen*, if the window can show
        it again from what it has in hand."""
        label = _one_line(label) or key
        self.entries = [e for e in self.entries if e["key"] != key]
        self.entries.insert(0, {
            "key": key, "label": label, "payload": json_ready(payload),
            "reopen": reopen or self._app.saved_documents.opener(payload,
                                                                 label)})
        self._keep()
        # The Bookmarks menu too lists what was opened last first.
        self._app.bookmarks.touch(key)

    def _keep(self) -> None:
        """Save the list, a case once in it: its scan and its text are
        different documents, but a menu that names it twice says no more."""
        latest: dict[str, dict] = {}
        for entry in self.entries:
            latest.setdefault(entry["label"], entry)
        self.entries = list(latest.values())[:MOST]
        data = load_config()
        data["case_history"] = [
            {name: entry[name] for name in ("key", "label", "payload")}
            for entry in self.entries]
        save_config(data)

    def retitle(self, key: str, label: str) -> None:
        """The case is called *label* now (its court or its year was found
        out).  It stays where it is in the list."""
        label = _one_line(label)
        if not label:
            return
        self._app.bookmarks.retitle(key, label)
        for entry in self.entries:
            if entry["key"] == key and entry["label"] != label:
                entry["label"] = label
                self._keep()
                break

    # -- the menu ---------------------------------------------------------------

    def fill(self, menu: tk.Menu) -> None:
        try:
            menu.delete(0, "end")
        except tk.TclError:
            return
        if not self.entries:
            menu.add_command(label="No cases viewed yet", state="disabled")
        for entry in self.entries:
            menu.add_command(label=menu_label(entry["label"]),
                             command=entry["reopen"])
        self.latest_opinions.add_to(menu)

    def drop_below(self, widget: tk.Misc) -> None:
        """Show the menu below *widget*, a History button."""
        menu = tk.Menu(widget, tearoff=0)
        self.fill(menu)
        try:
            menu.tk_popup(widget.winfo_rootx(),
                          widget.winfo_rooty() + widget.winfo_height())
        finally:
            try:
                menu.grab_release()
            except tk.TclError:
                pass
