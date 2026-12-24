"""The Bookmarks menu every window carries.

:class:`BookmarksMenu` fills it, each time it opens, from the app's
:class:`bookmarks.Bookmarks`: what can be done with the document on screen,
the folders, and the bookmarks in none.
"""

from __future__ import annotations

import tkinter as tk
from typing import Callable, Optional

import window_menus
from bookmark_organizer import BookmarkOrganizer
from bookmarks import TOP
from strip_icons import folder_icon
from window_menus import menu_label


class BookmarksMenu:

    def __init__(self, app) -> None:
        self._app = app
        self._bookmarks = app.bookmarks
        self._organizer: Optional[BookmarkOrganizer] = None
        #: The folder drawn beside a folder's name; None before it is first
        #: wanted, False where it cannot be drawn.
        self._icon = None

    def fill(self, menu: tk.Menu, view=None, viewer=None) -> None:
        """Fill *menu*, which belongs to the window *view*.  *viewer* is what
        shows the document there, for a window that knows better than the app
        can tell (the floating viewer, showing a scan or its text)."""
        try:
            menu.delete(0, "end")
        except tk.TclError:
            return
        window_menus.drop_menu_children(menu)
        if viewer is None:
            viewer = getattr(view, "document_viewer", None)
        shown = self._add_document(menu, viewer, view)
        folders = self._bookmarks.folders()
        icon = {"image": self.folder_icon(), "compound": "left"}
        for folder in folders:
            inside = window_menus.menu_child(menu)
            if not self._add_entries(
                    inside, self._bookmarks.inside(folder["id"]), shown):
                inside.add_command(label="Empty", state="disabled")
            menu.add_cascade(label=folder["name"], menu=inside,
                             **(icon if icon["image"] else {}))
        loose = self._bookmarks.inside(TOP)
        if folders and loose:
            menu.add_separator()
        if not self._add_entries(menu, loose, shown) and not folders:
            menu.add_command(label="No bookmarks yet", state="disabled")
        menu.add_separator()
        menu.add_command(label="New Folder…",
                         command=lambda: self.new_folder(view))
        menu.add_command(label="Organize Bookmarks…",
                         command=lambda: self.organize(view))

    def _add_document(self, menu, viewer, view) -> str:
        """What can be done with the document on screen: bookmark it or not,
        and choose the folders it is in.  Returns its key."""
        document = None
        if hasattr(viewer, "bookmark_descriptor"):
            try:
                document = viewer.bookmark_descriptor()
            except Exception as exc:
                print(f"[bookmarks] describing the document failed: {exc}")
        if not document:
            return ""
        menu.add_command(label=self.toggle_label(document),
                         command=viewer.toggle_bookmark)
        places = window_menus.menu_child(menu)
        self._fill_places(places, viewer, document["key"], view)
        menu.add_cascade(label=f"Bookmark This {_noun(document)} In",
                         menu=places)
        menu.add_separator()
        return document["key"]

    def toggle_label(self, document: dict) -> str:
        """What the entry that bookmarks *document*, or no longer, says."""
        if self._bookmarks.has(document["key"]):
            return f"Remove Bookmark for This {_noun(document)}"
        return f"Bookmark This {_noun(document)}"

    def _add_entries(self, menu, entries: list[dict], shown: str) -> int:
        """An entry for each bookmark, the document *shown* marked.  Returns
        how many there are."""
        added = 0
        for entry in entries:
            open_it = self.opener(entry)
            if open_it is not None:
                label = menu_label(entry["label"])
                menu.add_command(
                    label="• " + label if entry["key"] == shown else label,
                    command=open_it)
                added += 1
        return added

    def opener(self, entry: dict) -> Optional[Callable[[], None]]:
        """What opens a bookmark; None for one that cannot be read."""
        return self._app.saved_documents.opener(entry["payload"],
                                                entry["label"])

    def _fill_places(self, menu, viewer, key: str, view) -> None:
        """The top level and every folder, each checked if the document is
        there; and a new folder, to make and put it in."""
        here = self._bookmarks.places(key)
        marks = []
        for folder, name in self.all_places():
            mark = tk.BooleanVar(master=menu, value=folder in here)
            marks.append(mark)
            menu.add_checkbutton(
                label=name, variable=mark, onvalue=True, offvalue=False,
                command=lambda f=folder, m=mark: self._bookmarks.file(
                    viewer, f, bool(m.get())))
        # A check mark shows only while its variable lives: the menu keeps
        # them for as long as it is up.
        menu._place_marks = marks
        menu.add_separator()
        menu.add_command(label="New Folder…",
                         command=lambda: self.new_folder(view, viewer))

    def all_places(self) -> list[tuple[str, str]]:
        """Everywhere a bookmark can be, with what the menus call it."""
        return [(TOP, "No Folder"),
                *((f["id"], f["name"]) for f in self._bookmarks.folders())]

    def folder_icon(self):
        if self._icon is None:
            self._icon = folder_icon(self._app.root) or False
        return self._icon or None

    def new_folder(self, view=None, viewer=None) -> Optional[str]:
        """Ask for a name, make a folder of it, and put what *viewer* is
        showing in it.  Returns its id, or None if none was made."""
        parent = self._app.windows.of(view) or self._app.root
        name = window_menus.ask_name(parent, "New Folder",
                                     "Name the new bookmark folder:")
        folder = self._bookmarks.add_folder(name or "")
        if folder is not None and viewer is not None:
            self._bookmarks.file(viewer, folder, True)
        return folder

    def organize(self, view=None) -> None:
        """Open the Organize Bookmarks window, or bring it forward."""
        if self._organizer is not None and self._organizer.alive():
            self._organizer.surface()
            return
        self._organizer = BookmarkOrganizer(
            self._app, self, self._app.windows.of(view) or self._app.root)


def _noun(document: dict) -> str:
    return str(document.get("noun") or "case").title()
