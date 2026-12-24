"""The Organize Bookmarks window: every folder and bookmark in one tree.

A folder is a row with its bookmarks under it, and the bookmarks in no
folder follow the folders, at the top level — the Bookmarks menu, laid
out to be rearranged.  Drag a bookmark onto a folder (or onto a bookmark
in it) to move it there, or onto the top level to take it out of its
folder; hold Ctrl (Option on a Mac) as you drop it to put it there as
well, rather than move it — a case can be in any number of folders.  The
buttons and the right-click menu do the same, and make, rename and delete
the folders.  Double-click a bookmark, or press Return, to open it.

The tree is rebuilt from the bookmarks whenever they change, here
or anywhere else, so it never shows a folder as it was.
"""

from __future__ import annotations

import sys
import tkinter as tk
from tkinter import messagebox, ttk
from typing import Optional

import widgets
import window_menus
from bookmarks import TOP
from reader_keys import accel_sequences
from widgets import (
    UI,
    ensure_modern_ttk_styles,
    ui_button,
    ui_button_enable,
    ui_frame,
    ui_label,
    ui_toplevel,
)
from window_menus import list_in_window_menu


class BookmarkOrganizer:

    _W, _H = 660, 480
    #: How far the pointer travels before a press on a row becomes a drag.
    _DRAG_SLOP = 6

    def __init__(self, app, menu, parent: tk.Misc) -> None:
        """*menu* is the app's :class:`bookmarks_menu.BookmarksMenu`, which
        knows how a bookmark is opened and how a folder is made."""
        self._bookmarks = app.bookmarks
        self._menu = menu
        # Placed before it is made: measuring *parent* brings Tk's pending
        # work up to date, which put a window already made on screen, empty,
        # at the system's default spot until it was moved here.
        spec = f"{self._W}x{self._H}"
        try:
            parent.update_idletasks()
            x = parent.winfo_rootx() + 40
            y = parent.winfo_rooty() + 40
            spec = f"{self._W}x{self._H}+{x}+{y}"
        except (AttributeError, tk.TclError):
            pass
        self._win = ui_toplevel(app.window_master(parent))
        ensure_modern_ttk_styles(self._win)
        self._win.title("Organize Bookmarks")
        self._win.minsize(460, 300)
        try:
            self._win.geometry(spec)
        except tk.TclError:
            self._win.geometry(f"{self._W}x{self._H}")
        # tree row -> ("folder", folder id, None), ("bookmark", folder id,
        # key) or ("empty", folder id, None); rebuilt with the tree.
        self._rows: dict = {}
        self._closed: set = set()     # folders the reader has collapsed
        self._drag: Optional[dict] = None
        self._drop_row = ""
        self._icon = menu.folder_icon()
        self._build()
        self._bookmarks.listeners.append(self._refresh)
        self._win.bind("<Destroy>", self._on_destroy, add="+")
        list_in_window_menu(app, self._win)
        self._refresh()

    # -- building ----------------------------------------------------------

    def _build(self) -> None:
        outer = ui_frame(self._win)
        outer.pack(fill="both", expand=True, padx=14, pady=12)
        copy_key = "Option" if sys.platform == "darwin" else "Ctrl"
        hint = ui_label(
            outer, size=12, muted=True, anchor="w",
            text=("Drag a bookmark onto a folder to move it there — hold "
                  f"{copy_key} as you drop it to add it there as well. A "
                  "case can be in any number of folders."))
        try:
            hint.configure(wraplength=self._W - 40, justify="left")
        except (tk.TclError, ValueError):
            pass
        hint.pack(fill="x", pady=(0, 8))
        body = ui_frame(outer)
        body.pack(fill="both", expand=True)
        side = ui_frame(body)
        side.pack(side="right", fill="y", padx=(12, 0))
        tree_box = ui_frame(body)
        tree_box.pack(side="left", fill="both", expand=True)
        style = "Modern.Treeview" if widgets.CTK_AVAILABLE else "Treeview"
        tree = ttk.Treeview(tree_box, show="tree", selectmode="browse",
                            style=style)
        bar = ttk.Scrollbar(tree_box, orient="vertical", command=tree.yview)
        tree.configure(yscrollcommand=bar.set)
        bar.pack(side="right", fill="y")
        tree.pack(side="left", fill="both", expand=True)
        tree.tag_configure("empty", foreground=UI["muted"])
        tree.tag_configure("drop", background=UI["selection"])
        self._tree = tree

        def button(text, command):
            btn = ui_button(side, text, command=command, width=128)
            btn.pack(fill="x", pady=(0, 6))
            return btn

        self._open_btn = button("Open", self._open)
        self._new_btn = button("New Folder…", self._new_folder)
        self._rename_btn = button("Rename…", self._rename)
        self._move_btn = button("Move To ▾", lambda: self._post_places(
            self._move_btn, move=True))
        self._add_btn = button("Also Add To ▾", lambda: self._post_places(
            self._add_btn, move=False))
        self._remove_btn = button("Remove", self._remove)
        ui_button(side, "Close", command=self._win.destroy, width=128).pack(
            side="bottom", fill="x")

        tree.bind("<<TreeviewSelect>>", lambda _e: self._sync_buttons())
        tree.bind("<Double-1>", self._double_click)
        tree.bind("<Return>", lambda _e: self._open() or "break")
        for key in ("<Delete>", "<BackSpace>"):
            tree.bind(key, lambda _e: self._remove() or "break")
        tree.bind("<F2>", lambda _e: self._rename() or "break")
        tree.bind("<ButtonPress-1>", self._press, add="+")
        tree.bind("<B1-Motion>", self._motion, add="+")
        tree.bind("<ButtonRelease-1>", self._release, add="+")
        for seq in ("<Button-3>", "<Button-2>"):   # Button-2: a Mac's right
            tree.bind(seq, self._context_menu)
        tree.bind("<<TreeviewOpen>>", lambda _e: self._folded(False))
        tree.bind("<<TreeviewClose>>", lambda _e: self._folded(True))
        for seq in ("<Escape>",) + accel_sequences("w"):
            try:
                self._win.bind(seq, lambda _e: self._win.destroy())
            except tk.TclError:
                pass    # modifier not supported on this platform

    def _refresh(self) -> None:
        """Rebuild the tree from the bookmarks as they now are, keeping the
        selection, what is folded and where the list is scrolled."""
        if not self.alive():
            return
        tree, bookmarks = self._tree, self._bookmarks
        chosen = self._rows.get(self._selected())
        top = tree.yview()[0] if tree.get_children() else 0.0
        tree.delete(*tree.get_children())
        self._rows = {}
        again = ""
        for folder in bookmarks.folders():
            kw = {"image": self._icon} if self._icon else {}
            row = tree.insert("", "end", text=folder["name"],
                              open=folder["id"] not in self._closed, **kw)
            self._rows[row] = ("folder", folder["id"], None)
            if chosen == self._rows[row]:
                again = row
            inside = bookmarks.inside(folder["id"])
            for entry in inside:
                again = self._insert_bookmark(row, folder["id"], entry,
                                              chosen) or again
            if not inside:
                empty = tree.insert(row, "end", text="Empty",
                                    tags=("empty",))
                self._rows[empty] = ("empty", folder["id"], None)
        for entry in bookmarks.inside(TOP):
            again = self._insert_bookmark("", TOP, entry, chosen) or again
        if not tree.get_children():
            empty = tree.insert("", "end", text="No bookmarks yet",
                                tags=("empty",))
            self._rows[empty] = ("empty", None, None)
        if again:
            tree.selection_set(again)
            tree.see(again)
        else:
            tree.yview_moveto(top)
        self._sync_buttons()

    def _insert_bookmark(self, parent: str, folder: str, entry: dict,
                         chosen) -> str:
        """One bookmark's row; its id when it is the one to select again."""
        row = self._tree.insert(parent, "end", text=entry["label"])
        self._rows[row] = ("bookmark", folder, entry["key"])
        return row if self._rows[row] == chosen else ""

    # -- what is selected, and what can be done with it --------------------

    def _selected(self) -> str:
        chosen = self._tree.selection()
        return chosen[0] if chosen else ""

    def _selected_row(self):
        return self._rows.get(self._selected(), (None, None, None))

    def _sync_buttons(self) -> None:
        kind, _folder, _key = self._selected_row()
        is_mark, is_folder = kind == "bookmark", kind == "folder"
        for btn, on in ((self._open_btn, is_mark),
                        (self._rename_btn, is_folder),
                        (self._move_btn, is_mark),
                        (self._add_btn, is_mark),
                        (self._remove_btn, is_mark or is_folder)):
            ui_button_enable(btn, on)
        try:
            self._remove_btn.configure(
                text="Delete Folder" if is_folder else "Remove")
        except tk.TclError:
            pass

    def _folded(self, closed: bool) -> None:
        kind, folder, _key = self._rows.get(self._tree.focus(),
                                            (None, None, None))
        if kind == "folder":
            (self._closed.add if closed else self._closed.discard)(folder)

    # -- the actions ---------------------------------------------------------

    def _open(self) -> None:
        kind, _folder, key = self._selected_row()
        if kind != "bookmark":
            return
        entry = self._bookmarks.entry(key)
        opener = self._menu.opener(entry) if entry is not None else None
        if opener is None:
            return
        try:
            opener()
        except Exception as exc:
            messagebox.showerror("Open Bookmark", str(exc), parent=self._win)

    def _double_click(self, event) -> Optional[str]:
        row = self._tree.identify_row(event.y)
        if self._rows.get(row, (None,))[0] == "bookmark":
            self._tree.selection_set(row)
            self._open()
            return "break"   # not the folder-toggle a double-click also is
        return None

    def _new_folder(self) -> None:
        folder = self._menu.new_folder(self._win)
        if folder is not None:
            self._select(("folder", folder, None))

    def _rename(self) -> None:
        kind, folder, _key = self._selected_row()
        found = self._bookmarks.folder(folder) if kind == "folder" else None
        if found is None:
            return

        def taken(name: str) -> Optional[str]:
            other = self._bookmarks.folder_named(name)
            if other is not None and other["id"] != folder:
                return f"There is already a folder called “{other['name']}”."
            return None

        name = window_menus.ask_name(
            self._win, "Rename Folder", "Rename the folder:",
            found["name"], check=taken)
        if name:
            self._bookmarks.rename_folder(folder, name)

    def _remove(self) -> None:
        kind, folder, key = self._selected_row()
        bookmarks = self._bookmarks
        if kind == "folder":
            found = bookmarks.folder(folder)
            if found is None:
                return
            if not messagebox.askyesno(
                    "Delete Folder",
                    f"Delete the folder “{found['name']}”?\n\nIts bookmarks "
                    "are kept: any that are in no other folder move to the "
                    "top level.", parent=self._win):
                return
            bookmarks.delete_folder(folder)
            return
        if kind != "bookmark":
            return
        entry = bookmarks.entry(key)
        if entry is None:
            return
        if bookmarks.places(key) == [folder] and not messagebox.askyesno(
                "Remove Bookmark",
                f"Remove “{entry['label']}” from your bookmarks?"
                "\n\nIt is in no other folder.", parent=self._win):
            return
        bookmarks.discard_from(key, folder)

    def _put(self, key: str, source: str, target: str, move: bool) -> None:
        """Move the bookmark *key* from *source* to *target*, or add it
        there as well — and keep it selected where it went."""
        if move:
            self._bookmarks.move(key, source, target)
        else:
            self._bookmarks.add_to(key, target)
        self._select(("bookmark", target, key))

    def _select(self, wanted) -> None:
        row = next((r for r, v in self._rows.items() if v == wanted), "")
        if row:
            self._tree.selection_set(row)
            self._tree.see(row)
            self._tree.focus(row)

    def _places_menu(self, key: str, source: str, move: bool) -> tk.Menu:
        """The places a bookmark could go: the top level ("No Folder") and
        every folder, those it is already in greyed out — then a new folder,
        made and filled in one step."""
        menu = tk.Menu(self._win, tearoff=0)
        here = self._bookmarks.places(key)
        for folder, name in self._menu.all_places():
            menu.add_command(
                label=name, state="disabled" if folder in here else "normal",
                command=lambda f=folder: self._put(key, source, f, move))
        menu.add_separator()

        def into_new() -> None:
            folder = self._menu.new_folder(self._win)
            if folder is not None:
                self._put(key, source, folder, move)

        menu.add_command(label="New Folder…", command=into_new)
        return menu

    def _post_places(self, button, move: bool) -> None:
        kind, folder, key = self._selected_row()
        if kind != "bookmark":
            return
        menu = self._places_menu(key, folder, move)
        try:
            menu.tk_popup(button.winfo_rootx(),
                          button.winfo_rooty() + button.winfo_height())
        finally:
            menu.grab_release()

    def _context_menu(self, event) -> None:
        row = self._tree.identify_row(event.y)
        if row:
            self._tree.selection_set(row)
        kind, folder, key = self._rows.get(row, (None, None, None))
        menu = tk.Menu(self._win, tearoff=0)
        if kind == "bookmark":
            menu.add_command(label="Open", command=self._open)
            menu.add_cascade(label="Move To",
                             menu=self._places_menu(key, folder, True))
            menu.add_cascade(label="Also Add To",
                             menu=self._places_menu(key, folder, False))
            menu.add_separator()
            menu.add_command(label="Remove", command=self._remove)
        elif kind == "folder":
            menu.add_command(label="Rename…", command=self._rename)
            menu.add_command(label="Delete Folder", command=self._remove)
        menu.add_separator()
        menu.add_command(label="New Folder…", command=self._new_folder)
        try:
            menu.tk_popup(event.x_root, event.y_root)
        finally:
            menu.grab_release()

    # -- dragging a bookmark to another place --------------------------------

    def _press(self, event) -> None:
        row = self._tree.identify_row(event.y)
        kind, folder, key = self._rows.get(row, (None, None, None))
        self._drag = ({"key": key, "source": folder, "x": event.x,
                       "y": event.y, "active": False}
                      if kind == "bookmark" else None)

    def _motion(self, event) -> Optional[str]:
        drag = self._drag
        if drag is None:
            return None
        if not drag["active"]:
            if (abs(event.x - drag["x"]) < self._DRAG_SLOP
                    and abs(event.y - drag["y"]) < self._DRAG_SLOP):
                return None
            drag["active"] = True
            try:
                self._tree.configure(cursor="hand2")
            except tk.TclError:
                pass
        target = self._drop_target(event.y)
        self._mark_drop(self._folder_row(target))
        return "break"   # a drag is no rubber-band selection

    def _release(self, event) -> None:
        drag, self._drag = self._drag, None
        self._mark_drop("")
        try:
            self._tree.configure(cursor="")
        except tk.TclError:
            pass
        if drag is None or not drag["active"]:
            return
        target = self._drop_target(event.y)
        if target is None or target == drag["source"]:
            return
        self._put(drag["key"], drag["source"], target,
                  move=not self._copy_modifier(event.state))

    def _drop_target(self, y: int) -> Optional[str]:
        """The place a bookmark dropped at *y* goes: the folder under the
        pointer, or the folder of the bookmark there — or the top level, for
        a loose bookmark or the empty space below them all."""
        row = self._tree.identify_row(y)
        if not row:
            return TOP
        kind, folder, _key = self._rows.get(row, (None, None, None))
        if folder is None:
            return TOP
        return folder

    def _folder_row(self, folder: Optional[str]) -> str:
        return next((r for r, v in self._rows.items()
                     if v[0] == "folder" and v[1] == folder), "")

    def _mark_drop(self, row: str) -> None:
        """Tint the folder a dragged bookmark would land in."""
        if row == self._drop_row:
            return
        for old, tags in ((self._drop_row, ()), (row, ("drop",))):
            if old:
                try:
                    self._tree.item(old, tags=tags)
                except tk.TclError:
                    pass
        self._drop_row = row

    @staticmethod
    def _copy_modifier(state: int) -> bool:
        """Whether the drop was made holding the key that copies instead of
        moving: Ctrl, or Option on a Mac.  (Tk's Windows port raises Mod1 for
        Num Lock, so no other bit is trusted.)"""
        copy = 0x0004                       # Control
        if sys.platform == "darwin":
            copy |= 0x0010                  # Option
        return bool(int(state or 0) & copy)

    # -- the window ------------------------------------------------------------

    def alive(self) -> bool:
        try:
            return bool(self._win.winfo_exists())
        except tk.TclError:
            return False

    def surface(self) -> None:
        try:
            self._win.deiconify()
            self._win.lift()
            self._win.focus_force()
        except tk.TclError:
            pass

    def _on_destroy(self, event) -> None:
        if event.widget is not self._win:
            return
        if self._refresh in self._bookmarks.listeners:
            self._bookmarks.listeners.remove(self._refresh)
