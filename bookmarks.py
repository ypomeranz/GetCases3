"""The documents the reader has bookmarked, and the folders they are in.

:class:`Bookmarks` is the list, kept in the config file.  A bookmark holds a
copy of its document, so that it opens again without the network (see
:mod:`saved_documents`): an opinion's text, a statute's sections.  A scan is
too large for that and is kept beside it, as a file (:mod:`reading_cache`).

A document can be in any number of folders and is one bookmark all the same.
What shows the bookmarks (:mod:`bookmarks_menu`, :mod:`bookmark_organizer`)
is told of changes through :attr:`Bookmarks.listeners`.
"""

from __future__ import annotations

import re
import time
import uuid
from typing import Callable, Optional

from app_settings import load_config, save_config
from reading_cache import (
    as_float,
    bookmark_pdf_delete,
    bookmark_pdf_save,
    json_ready,
)

#: The place of a bookmark in no folder: loose at the top level of the
#: Bookmarks menu, under the folders.  A folder's own id is never empty.
TOP = ""
MOST = 200
#: The kinds of document whose scan is kept beside the bookmark.
_WITH_SCAN = ("pdf", "slip", "cited")


def _one_line(text) -> str:
    return re.sub(r"\s+", " ", str(text or "")).strip()


def _scan_address(payload) -> str:
    """The address the scan beside a bookmark is filed under, if it is of a
    kind that has one."""
    if isinstance(payload, dict) and payload.get("type") in _WITH_SCAN:
        return str(payload.get("url") or "")
    return ""


def toggle_bookmark(viewer, scan: Optional[bytes] = None) -> None:
    """Bookmark the document *viewer* is showing, or no longer.  *scan* is
    its PDF, if it has one."""
    bookmarks = getattr(viewer._app, "bookmarks", None)
    if bookmarks is not None:
        bookmarks.toggle(viewer.bookmark_descriptor(), scan)


class Bookmarks:

    def __init__(self) -> None:
        saved = load_config()
        # The folders first: a folder that is gone is no place to be.
        self._folders = self._read_folders(saved.get("bookmark_folders"))
        self._entries = self._read_entries(saved.get("bookmarks"))
        #: Called with nothing after every change.
        self.listeners: list[Callable[[], None]] = []

    # -- the config file ------------------------------------------------------

    @staticmethod
    def _read_folders(saved) -> list[dict]:
        folders: dict[str, dict] = {}
        for raw in saved if isinstance(saved, list) else ():
            if not isinstance(raw, dict):
                continue
            ident, name = _one_line(raw.get("id")), _one_line(raw.get("name"))
            if ident and name:
                folders.setdefault(ident, {"id": ident, "name": name})
        return list(folders.values())

    def _read_entries(self, saved) -> list[dict]:
        known = {TOP, *(folder["id"] for folder in self._folders)}
        entries: dict[str, dict] = {}
        for raw in saved if isinstance(saved, list) else ():
            if not isinstance(raw, dict):
                continue
            key = str(raw.get("key") or "").strip()
            payload = raw.get("payload")
            if not key or key in entries or not isinstance(payload, dict):
                continue
            marked = as_float(raw.get("bookmarked_at")) or time.time()
            # One saved before there were folders is at the top level.
            places = raw.get("folders")
            places = [place for place in dict.fromkeys(
                map(str, places if isinstance(places, list) else ()))
                if place in known]
            entries[key] = {
                "key": key,
                "label": _one_line(raw.get("label")) or key,
                "noun": str(raw.get("noun") or "case"),
                "payload": payload,
                "bookmarked_at": marked,
                "last_accessed": as_float(raw.get("last_accessed")) or marked,
                "folders": places or [TOP],
            }
        return list(entries.values())[:MOST]

    def _changed(self) -> None:
        """Save the bookmarks, and tell whatever is showing them."""
        data = load_config()
        data["bookmarks"] = self._entries
        data["bookmark_folders"] = self._folders
        save_config(data)
        for listener in list(self.listeners):
            try:
                listener()
            except Exception as exc:
                print(f"[bookmarks] refreshing a view of them failed: {exc}")

    # -- the bookmarks ----------------------------------------------------------

    def entry(self, key: str) -> Optional[dict]:
        return next((e for e in self._entries if e["key"] == key), None)

    def has(self, key: str) -> bool:
        return self.entry(key) is not None

    def places(self, key: str) -> list[str]:
        """The folders the document *key* is in, :data:`TOP` for the top
        level; none when it is not bookmarked."""
        entry = self.entry(key)
        return list(entry["folders"]) if entry else []

    def inside(self, folder: str) -> list[dict]:
        """The bookmarks in *folder*, the most recently used first."""
        return sorted((e for e in self._entries if folder in e["folders"]),
                      key=lambda e: e["last_accessed"], reverse=True)

    def add(self, document: Optional[dict], folder: str = TOP) -> None:
        """Bookmark *document*, as a window describes it (``key``, ``label``,
        ``noun``, ``payload``), in *folder*.  One already bookmarked goes into
        that folder as well, and the copy kept of it is brought up to date."""
        key = str((document or {}).get("key") or "").strip()
        payload = (document or {}).get("payload")
        if not key or not isinstance(payload, dict):
            return
        if not self._is_place(folder):
            folder = TOP
        now = time.time()
        label, payload = _one_line(document.get("label")), json_ready(payload)
        entry = self.entry(key)
        if entry is not None:
            if folder not in entry["folders"]:
                entry["folders"].append(folder)
            entry.update(label=label or entry["label"], payload=payload,
                         last_accessed=now)
        else:
            self._entries.insert(0, {
                "key": key, "label": label or key,
                "noun": str(document.get("noun") or "case"),
                "payload": payload, "bookmarked_at": now,
                "last_accessed": now, "folders": [folder]})
            del self._entries[MOST:]
        self._changed()

    def toggle(self, document: Optional[dict],
               scan: Optional[bytes] = None) -> None:
        """Bookmark *document*, or take it out of the bookmarks.  *scan* is
        its PDF, kept where the bookmark would need it to open again."""
        if not document:
            return
        address = _scan_address(document["payload"])
        if self.has(document["key"]):
            self.remove(document["key"])
            if address:
                bookmark_pdf_delete(address)
            return
        if address:
            bookmark_pdf_save(address, scan)
        self.add(document)

    def remove(self, key: str) -> Optional[dict]:
        """Take *key* out of every folder.  Returns the bookmark there was."""
        entry = self.entry(key)
        if entry is not None:
            self._entries.remove(entry)
            self._changed()
        return entry

    def touch(self, key: str) -> None:
        """The document was opened just now, which brings it to the top."""
        entry = self.entry(key)
        if entry is not None:
            entry["last_accessed"] = time.time()
            self._changed()

    def retitle(self, key: str, label: str) -> None:
        entry, label = self.entry(key), _one_line(label)
        if entry is not None and label and entry["label"] != label:
            entry["label"] = label
            self._changed()

    # -- the folders they are in --------------------------------------------------

    def _is_place(self, folder: str) -> bool:
        return folder == TOP or self.folder(folder) is not None

    def add_to(self, key: str, folder: str) -> None:
        """Put the bookmark *key* in *folder* as well as where it is."""
        entry = self.entry(key)
        if (entry is not None and self._is_place(folder)
                and folder not in entry["folders"]):
            entry["folders"].append(folder)
            self._changed()

    def take_from(self, key: str, folder: str) -> Optional[dict]:
        """Take the bookmark *key* out of *folder*.  Out of the last it was
        in it is no longer a bookmark, and is returned."""
        entry = self.entry(key)
        if entry is None or folder not in entry["folders"]:
            return None
        if entry["folders"] == [folder]:
            return self.remove(key)
        entry["folders"].remove(folder)
        self._changed()
        return None

    def discard_from(self, key: str, folder: str) -> None:
        """:meth:`take_from`, for a window that is not showing the document:
        the scan kept beside it goes with the last place it was in."""
        gone = self.take_from(key, folder)
        address = _scan_address(gone["payload"]) if gone else ""
        if address:
            bookmark_pdf_delete(address)

    def move(self, key: str, source: str, target: str) -> None:
        entry = self.entry(key)
        if entry is None or source == target or not self._is_place(target):
            return
        moved = list(dict.fromkeys(
            target if place == source else place
            for place in entry["folders"] + [target]))
        if moved != entry["folders"]:
            entry["folders"] = moved
            self._changed()

    def file(self, viewer, folder: str, on: bool) -> None:
        """Put the document *viewer* is showing in *folder*, or take it out.
        Its first place and its last go through the viewer's own toggle,
        which keeps the scan it opens from, and lets it go."""
        try:
            document = viewer.bookmark_descriptor()
        except Exception as exc:
            print(f"[bookmarks] describing the document failed: {exc}")
            return
        if not document:
            return
        key = document["key"]
        places = self.places(key)
        if on == (folder in places):
            return
        if on and places:
            self.add(document, folder)
        elif on:
            viewer.toggle_bookmark()
            if self.has(key):
                self.move(key, TOP, folder)
        elif places == [folder]:
            viewer.toggle_bookmark()
        else:
            self.take_from(key, folder)

    # -- the folders ------------------------------------------------------------

    def folders(self) -> list[dict]:
        """The folders, ``{"id", "name"}``, by name."""
        return sorted(self._folders,
                      key=lambda f: (f["name"].casefold(), f["name"]))

    def folder(self, ident: str) -> Optional[dict]:
        return next((f for f in self._folders if f["id"] == ident), None)

    def folder_named(self, name: str) -> Optional[dict]:
        return next((f for f in self._folders
                     if f["name"].casefold() == name.casefold()), None)

    def add_folder(self, name: str) -> Optional[str]:
        """Make a folder and return its id; the id of the one there is, if
        there is one of that name already, since two could not be told apart
        on the menu.  None for no name."""
        name = _one_line(name)
        if not name:
            return None
        folder = self.folder_named(name)
        if folder is None:
            folder = {"id": "f" + uuid.uuid4().hex[:12], "name": name}
            self._folders.append(folder)
            self._changed()
        return folder["id"]

    def rename_folder(self, ident: str, name: str) -> bool:
        """False, and nothing changed, when *name* is blank or is another
        folder's."""
        name, folder = _one_line(name), self.folder(ident)
        if folder is None or not name:
            return False
        if self.folder_named(name) not in (None, folder):
            return False
        if folder["name"] != name:
            folder["name"] = name
            self._changed()
        return True

    def delete_folder(self, ident: str) -> None:
        """Delete a folder and keep its bookmarks: one in no other folder goes
        to the top level."""
        folder = self.folder(ident)
        if folder is None:
            return
        self._folders.remove(folder)
        for entry in self._entries:
            if ident in entry["folders"]:
                entry["folders"].remove(ident)
                entry["folders"] = entry["folders"] or [TOP]
        self._changed()
