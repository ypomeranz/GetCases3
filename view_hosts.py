"""Where a document's view is built: a window of its own, or part of one."""

from __future__ import annotations

import tkinter as tk
from tkinter import ttk

from widgets import ui_toplevel


class EmbeddedCaseHost(ttk.Frame):
    """A frame that can host an opinion reader inside another window.

    Supplies the small Toplevel API opinion viewers expect of their host, for
    a reader built into the floating PDF viewer's body: its geometry requests
    are the viewer's to ignore, its menubar is dropped (the viewer has none),
    and its keyboard shortcuts are bound on the viewer's toplevel where the
    keys actually arrive.

    ``retitles`` says whether the reader's own title should reach the window.
    Beside a scan it should not — the viewer names itself after the case as
    the reporter on screen cites it, which is more particular, and flipping to
    the text is no reason to rename the window.  In a window that holds *only*
    the text there is no such name, so the reader's is the one to use.

    ``standalone`` says whether this is the case's own window rather than a
    second view of a case the window is already showing.  A standalone one
    goes into History and answers "bring the open text forward"; the other
    must not, or it would be found in place of the real reader.
    """

    def __init__(self, master: tk.Misc, window, retitles: bool = False,
                 standalone: bool = False) -> None:
        super().__init__(master)
        self._window = window
        self._case_title = ""
        self._retitles = bool(retitles)
        self._standalone = bool(standalone)
        self._reader = None

    def attach_reader(self, reader) -> None:
        """Tell the window around us which opinion was built in here."""
        self._reader = reader
        adopt = getattr(self._window, "adopt_reader", None)
        if adopt is not None:
            adopt(reader)

    def surface(self) -> None:
        """Bring the window holding this frame forward."""
        raiser = getattr(self._window, "surface", None)
        if raiser is not None:
            raiser()

    def citation_edited(self) -> None:
        """Pass a citation edit on to the window that names itself."""
        notify = getattr(self._window, "citation_edited", None)
        if callable(notify):
            notify()

    def scholar_text_arrived(self) -> None:
        """The reader built in here has been handed Google Scholar's copy of
        a case it shows from another source: the window around it offers it
        (see FloatingPdfWindow._reload_text)."""
        notify = getattr(self._window, "scholar_text_arrived", None)
        if callable(notify):
            notify()

    def citation_changed(self) -> None:
        """The reader built in here has worked out more of its citation — the
        court, or the year — since it was built.  A window that names itself
        after the scan beside it restates its name from it; one that takes
        the reader's own title (``retitles``) has had it already."""
        if not self._retitles:
            self.citation_edited()

    def title(self, value=None):
        if value is None:
            return self._case_title
        self._case_title = str(value)
        if self._retitles:
            setter = getattr(self._window, "set_title", None)
            if setter is not None:
                setter(self._case_title)
        return None

    def geometry(self, spec=None):
        return "" if spec is None else None

    wm_geometry = geometry

    def minsize(self, width=None, height=None):
        return None

    def config(self, cnf=None, **kw):
        options = dict(cnf) if isinstance(cnf, dict) else {}
        options.update(kw)
        options.pop("menu", None)       # the viewer carries no menubar
        if options:
            return super().config(**options)
        return None

    configure = config

    def protocol(self, name=None, func=None):
        return None

    def transient(self, master=None):
        return None

    def bind(self, sequence=None, func=None, add=None):
        # A frame is not in its descendants' bindtags, so window-level
        # accelerators go to the toplevel, where the keys actually arrive.
        if sequence and (
            str(sequence).startswith("<Control-")
            or str(sequence).startswith("<Command-")
            or str(sequence).startswith("<KeyPress")
            or str(sequence) in ("<F3>", "<Shift-F3>", "<Escape>")
        ):
            try:
                return self.winfo_toplevel().bind(sequence, func, add="+")
            except tk.TclError:
                return ""
        return super().bind(sequence, func, add)


def case_view_host(parent: tk.Misc, app):
    """Where a new opinion's text goes: the text side of a floating reporter
    viewer, or a plain Toplevel when there is no app to ask."""
    if app is not None and hasattr(app, "new_case_view_host"):
        return app.new_case_view_host(parent)
    return ui_toplevel(parent)


def secondary_view_host(parent: tk.Misc, app):
    """Host any non-modal document/tool view in a window of its own."""
    if app is not None and hasattr(app, "new_secondary_view_host"):
        return app.new_secondary_view_host(parent)
    return ui_toplevel(parent)
