"""The menus document windows share: History, Copy, Bookmarks and Window."""

from __future__ import annotations

import re
import tkinter as tk
from tkinter import ttk
from typing import Optional

from app_settings import COPY_MODE_LABELS
from widgets import ACCEL, ui_button, ui_frame, ui_toplevel


#: The most letters of a title a menu lists.
MENU_WIDTH = 72


def menu_label(title: str) -> str:
    """*title* cut short to fit a menu."""
    return (title if len(title) <= MENU_WIDTH
            else title[:MENU_WIDTH - 3] + "…")


def history_button(app, parent_frame):
    """The "History ▾" button case windows share: drops the app-wide list of
    the last 15 viewed cases (see ``case_history.CaseHistory``).
    ``app`` may be None (a window opened without an app handle) — no button."""
    if not hasattr(app, "history"):
        return None
    btn = ui_button(parent_frame, "History ▾", width=100)
    btn.configure(command=lambda: app.history.drop_below(btn))
    return btn


def menu_window(menu) -> "Optional[tk.Misc]":
    """The window a menu belongs to: the first of its masters that is not a
    menu itself — a menu bar's cascade hangs from the bar, and the bar from
    the window (a menu is a toplevel of its own to Tk, so its
    ``winfo_toplevel`` is no help)."""
    widget = menu
    while widget is not None and isinstance(widget, tk.Menu):
        widget = getattr(widget, "master", None)
    return widget


def add_bookmarks_cascade(menubar: tk.Menu, app, win: tk.Misc) -> None:
    """Append a "Bookmarks" cascade to *menubar*: the current document's
    bookmark/unbookmark toggle first, then the saved bookmarks ordered by
    most-recent access.  ``win`` is the reader's host (page or window); the app
    resolves it to the reader to build the toggle."""
    if not hasattr(app, "bookmarks_menu"):
        return
    bookmarks_menu = tk.Menu(menubar, tearoff=0)
    try:
        bookmarks_menu.configure(
            postcommand=lambda m=bookmarks_menu, w=win:
                app.bookmarks_menu.fill(m, w)
        )
    except tk.TclError:
        pass
    app.bookmarks_menu.fill(bookmarks_menu, win)
    menubar.add_cascade(label="Bookmarks", menu=bookmarks_menu)


def menu_child(menu: tk.Menu) -> tk.Menu:
    """A submenu of *menu* for this filling of it — gone at the next, when
    :func:`drop_menu_children` clears it out (a menu refilled each time it
    opens would otherwise pile up one set of submenus per opening)."""
    child = tk.Menu(menu, tearoff=0)
    menu.__dict__.setdefault("_filled_children", []).append(child)
    return child


def drop_menu_children(menu) -> None:
    """Destroy the submenus :func:`menu_child` made for *menu* last time."""
    children = getattr(menu, "_filled_children", None) or []
    for child in children:
        try:
            child.destroy()
        except tk.TclError:
            pass
    if children:
        children.clear()


def ask_name(parent, title: str, prompt: str, initial: str = "",
             check=None) -> Optional[str]:
    """Ask for a name in a small dialog of its own; the name, or None when
    it is put away.  *check* may refuse a name by returning why, which the
    dialog says and waits for another."""
    dlg = ui_toplevel(parent)
    dlg.title(title)
    try:
        if parent is not None and parent.winfo_viewable():
            dlg.transient(parent)
    except tk.TclError:
        pass
    dlg.resizable(False, False)
    frame = ui_frame(dlg)
    frame.pack(fill="both", expand=True, padx=16, pady=14)
    ttk.Label(frame, text=prompt, justify="left").pack(fill="x", pady=(0, 8))
    value = tk.StringVar(master=dlg, value=initial)
    entry = ttk.Entry(frame, textvariable=value, width=40)
    entry.pack(fill="x")
    entry.select_range(0, "end")
    entry.focus_set()
    problem = tk.StringVar(master=dlg, value="")
    ttk.Label(frame, textvariable=problem, foreground="#a31515").pack(
        fill="x", pady=(6, 0))
    buttons = ui_frame(frame)
    buttons.pack(fill="x", pady=(10, 0))
    answer: list = [None]

    def ok() -> None:
        name = re.sub(r"\s+", " ", value.get()).strip()
        if not name:
            problem.set("Enter a name.")
            return
        refused = check(name) if check is not None else None
        if refused:
            problem.set(refused)
            return
        answer[0] = name
        dlg.destroy()

    ui_button(buttons, "OK", command=ok, primary=True, width=86).pack(
        side="right")
    ui_button(buttons, "Cancel", command=dlg.destroy, width=86).pack(
        side="right", padx=(0, 8))
    dlg.bind("<Return>", lambda _e: ok())
    dlg.bind("<Escape>", lambda _e: dlg.destroy())
    try:
        dlg.grab_set()
    except tk.TclError:
        pass
    dlg.wait_window()
    return answer[0]


def build_copy_menu(master: tk.Misc, reader) -> "Optional[tk.Menu]":
    """The copy menu for an opinion reader: the citation on its own, the
    selectable Ctrl-C styles, and copying the selection now.

    Shared by the case window's menu bar and the floating PDF viewer's Copy
    button, which is that window's whole menu bar."""
    if reader is None or not hasattr(reader, "copier"):
        return None
    copier = reader.copier
    copy_menu = tk.Menu(master, tearoff=0)
    # First, because everything below it copies *this* citation: correcting it
    # is the thing to do before, not after.  In the PDF viewer, where the
    # reader has no button bar of its own, this menu is the only way to it.
    copy_menu.add_command(
        label="Edit citation…", command=reader._edit_base_citation,
    )
    copy_menu.add_separator()
    copy_menu.add_command(
        label="Copy citation to clipboard",
        command=copier.copy_citation,
    )
    # …and as a textual sentence names it (rule 10.2.1(c)).
    copy_menu.add_command(
        label="Copy citation for use in text",
        command=lambda: copier.copy_citation(for_text=True),
    )
    copy_menu.add_separator()
    for value, label in COPY_MODE_LABELS:
        copy_menu.add_radiobutton(
            label=label, value=value, variable=copier.mode,
            command=copier.mode_chosen,
        )
    copy_menu.add_separator()
    copy_menu.add_checkbutton(
        label="Preview what was copied",
        variable=copier.preview_on,
        command=copier.preview_toggled,
    )
    copy_menu.add_separator()
    copy_menu.add_command(
        label=f"Copy now \t{ACCEL}+C", command=copier.copy)
    return copy_menu


def list_in_window_menu(app, win: tk.Misc) -> None:
    """Have every Window menu list the window *win* is in, until it closes
    (see ``CourtListenerGUI.register_document_window``)."""
    if app is None or not hasattr(app, "register_document_window"):
        return
    try:
        app.register_document_window(win)
    except Exception as exc:
        print(f"[window] could not list the window: {exc}")


def window_is_open(win) -> bool:
    """Whether *win* is a window the reader has open — still there, and not
    withdrawn out of sight (a minimized one is open all the same)."""
    try:
        return bool(win.winfo_exists()) and win.wm_state() != "withdrawn"
    except (AttributeError, tk.TclError):
        return False


def window_menu_label(win) -> str:
    """What the Window menu calls *win*: its title, kept to a menu's width."""
    try:
        title = re.sub(r"\s+", " ", str(win.title() or "")).strip()
    except (AttributeError, tk.TclError):
        title = ""
    return menu_label(title or "Untitled Window")


def add_window_cascade(menubar: tk.Menu, app, win: tk.Misc) -> None:
    """Append the Window menu — the actions about the window itself, and the
    other windows open, to go to."""
    if app is None or not hasattr(app, "populate_window_menu"):
        return
    window_menu = tk.Menu(menubar, tearoff=0)
    try:
        window_menu.configure(
            postcommand=lambda m=window_menu, w=win:
                app.populate_window_menu(m, w)
        )
    except tk.TclError:
        pass
    app.populate_window_menu(window_menu, win)
    menubar.add_cascade(label="Window", menu=window_menu)


def add_copy_cascade(menubar: tk.Menu, reader) -> None:
    """Append the citation-only command and selectable Ctrl-C styles."""
    copy_menu = build_copy_menu(menubar, reader)
    if copy_menu is not None:
        menubar.add_cascade(label="Copy", menu=copy_menu)


def install_history_menubar(app, win: tk.Misc, reader=None):
    """Attach the shared History, Window and Bookmarks menus to case views —
    plus the Copy styles for a view that has them (an opinion reader)."""
    if not hasattr(app, "history"):
        return None
    menubar = tk.Menu(win)
    history_menu = tk.Menu(menubar, tearoff=0)
    try:
        history_menu.configure(
            postcommand=lambda m=history_menu: app.history.fill(m)
        )
    except tk.TclError:
        pass
    app.history.fill(history_menu)
    menubar.add_cascade(label="History", menu=history_menu)
    add_bookmarks_cascade(menubar, app, win)
    add_copy_cascade(menubar, reader)
    # Window last, at the far right: it is the one menu that is about the
    # window rather than about the document, and it sits in the same place on
    # every window so it can be found without looking.
    add_window_cascade(menubar, app, win)
    try:
        win.config(menu=menubar)
    except tk.TclError:
        return None
    list_in_window_menu(app, win)
    return menubar


def install_window_menubar(app, win: tk.Misc):
    """Attach the shared Window and Bookmarks menus to a non-case document
    view (a statute/rule reader), so it too can be bookmarked."""
    if app is None or not hasattr(app, "populate_window_menu"):
        return None
    menubar = tk.Menu(win)
    add_window_cascade(menubar, app, win)
    add_bookmarks_cascade(menubar, app, win)
    try:
        win.config(menu=menubar)
    except tk.TclError:
        return None
    list_in_window_menu(app, win)
    return menubar
