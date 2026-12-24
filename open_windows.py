"""The windows open, and the Window menu that goes between them.

Every window a document is in is listed: a case, a scan, a statute, a brief.
The panels beside them, dialogs and tips are not.
"""

from __future__ import annotations

import re
import tkinter as tk

from window_front import force_foreground
from window_menus import menu_label


def is_open(win) -> bool:
    """Whether *win* is a window the reader has open — still there, and not
    withdrawn out of sight (a minimized one is open all the same)."""
    try:
        return bool(win.winfo_exists()) and win.wm_state() != "withdrawn"
    except (AttributeError, tk.TclError):
        return False


def window_label(win) -> str:
    """What the Window menu calls *win*: its title, kept to a menu's width."""
    try:
        title = re.sub(r"\s+", " ", str(win.title() or "")).strip()
    except (AttributeError, tk.TclError):
        title = ""
    return menu_label(title or "Untitled Window")


class OpenWindows:

    def __init__(self, app) -> None:
        self._app = app
        self._documents: list = []

    def add(self, win) -> None:
        """List the window *win* is in, until it closes."""
        try:
            top = win.winfo_toplevel()
        except (AttributeError, tk.TclError):
            return
        if top is self._app.root or any(w is top for w in self._documents):
            return
        self._documents.append(top)

        def gone(event) -> None:
            if event.widget is top:
                self._documents = [w for w in self._documents if w is not top]

        try:
            top.bind("<Destroy>", gone, add="+")
        except tk.TclError:
            pass

    def all(self) -> list:
        """The windows to go between: the search window while it is up, then
        every document window, in the order they opened."""
        search = [] if self._app._root_hidden else [self._app.root]
        return [w for w in search + self._documents if is_open(w)]

    def of(self, view):
        """The window a Window menu belongs to — or, for the search window's
        own menu bar (every window's menu bar on macOS), the window in front,
        which is the one with the keyboard."""
        try:
            top = view.winfo_toplevel() if view is not None else None
        except (AttributeError, tk.TclError):
            top = None
        if top is None or top is self._app.root:
            try:
                focus = self._app.root.focus_get()
                if focus is not None:
                    top = focus.winfo_toplevel()
            except (AttributeError, KeyError, tk.TclError):
                pass
        return top

    def bring_forward(self, win) -> None:
        """Raise *win* and give it the keyboard."""
        if win is self._app.root and self._app._root_hidden:
            self._app._show_main_window()
            return
        try:
            win.deiconify()
            win.lift()
            win.focus_force()
        except tk.TclError:
            return
        force_foreground(win)

    def fill(self, menu: tk.Menu, view=None) -> None:
        """Fill the Window menu a document window carries at its right-hand
        end: what can be done to this window, then every window open, to go
        to — the one this menu belongs to marked."""
        try:
            menu.delete(0, "end")
        except tk.TclError:
            return
        # Opinion viewers expose their (default-hidden) source bar here.
        reader = getattr(view, "_source_bar_control", None)
        if reader is not None and hasattr(reader, "_source_bar_var"):
            menu.add_checkbutton(
                label="Show Source Bar", variable=reader._source_bar_var,
                command=reader._toggle_source_bar_from_menu)
        is_document = view is not None and view is not self._app.root
        if is_document:
            menu.add_command(label="Close Window", command=view.destroy)
        windows = self.all()
        if windows and (is_document or reader is not None):
            menu.add_separator()
        current = self.of(view)
        # One choice among the windows, so the one in front carries the
        # menu's own mark.  The variable must outlive this call, or Tk
        # forgets which entry is marked: the menu keeps it.
        choice = menu._window_choice = tk.StringVar(master=menu, value="")
        for index, win in enumerate(windows):
            if win is current:
                choice.set(str(index))
            menu.add_radiobutton(
                label=window_label(win), value=str(index), variable=choice,
                command=lambda w=win: self.bring_forward(w))
