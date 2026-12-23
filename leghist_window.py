"""Legislative history — the Congressional Record and its predecessors,
committee reports and documents (see legislative_history, leghist_fetch)."""

from __future__ import annotations

import threading
import tkinter as tk
import webbrowser
from tkinter import messagebox

import leghist_fetch
import legislative_history
import pdf_pane
import pdf_window
from load_watch import reporting_to


class LegHistPdfWindow(pdf_window.PdfWindow):
    """The pages a legislative-history citation names, in the viewer the
    Statutes at Large use: found and fetched by :mod:`leghist_fetch` —
    usually a few pages cut out of a large scan — and opened at the cited
    page.  Where no free copy can be fetched, says so and offers what the
    browser can reach (a HathiTrust volume, a search)."""

    def __init__(self, parent: tk.Misc, spec: str,
                 status=lambda _s: None, *, app=None) -> None:
        self._spec = spec
        self._open_index = 0
        self._note = ""
        title = legislative_history.spec_label(spec) or "Legislative history"
        super().__init__(parent, leghist_fetch.browser_url(spec) or "",
                         title, status, app=app)

    def _history_entry(self):  # overrides pdf_window.PdfWindow
        app, spec = self._app, self._spec
        if app is None:
            return None
        label = legislative_history.spec_label(spec)
        return (f"leghist:{spec}", label,
                lambda parent=None: LegHistPdfWindow(
                    app.root if parent is None else parent, spec, app=app),
                {"type": "leghist", "spec": spec, "title": label})

    def _bookmark_descriptor(self):  # overrides pdf_window.PdfWindow
        if self._app is None:
            return None
        label = self._title or legislative_history.spec_label(self._spec)
        return {"key": f"leghist:{self._spec}", "label": label,
                "noun": "source",
                "payload": {"type": "leghist", "spec": self._spec,
                            "title": label}}

    def _toggle_bookmark(self):  # overrides pdf_window.PdfWindow
        # Pages once fetched stay in leghist_fetch's own disk cache, so there
        # is no separate copy to save alongside the bookmark.
        app = self._app
        if app is None or not hasattr(app, "is_bookmarked"):
            return
        desc = self._bookmark_descriptor()
        if not desc:
            return
        if app.is_bookmarked(desc["key"]):
            app.remove_bookmark(desc["key"])
        else:
            app.add_bookmark(desc)

    def _fetch(self) -> None:  # overrides pdf_window.PdfWindow._fetch
        try:
            import pypdfium2  # noqa: F401
            from PIL import ImageTk  # noqa: F401
        except ImportError:
            url = self._url
            self._reveal()
            if url and messagebox.askyesno(
                "PDF viewer not installed",
                "Viewing PDFs inside the app needs two Python packages:\n\n"
                "    pip install pypdfium2 Pillow\n\n"
                "Open it in your web browser instead?",
                parent=self._dialog_parent(),
            ):
                webbrowser.open(url)
            self._win.destroy()
            return
        self._status_var.set(f"Finding {self._title}…")
        spec = self._spec

        def run() -> None:
            try:
                with reporting_to(self._watch):
                    pages = leghist_fetch.fetch(spec)
                    # Measured here, off the Tk thread.
                    meta = pdf_pane.measure_pdf_pages(pages.data)
            except leghist_fetch.Unavailable as exc:
                self._post(self._unavailable, str(exc), exc.browser_url)
                return
            except Exception as exc:  # the network, a malformed file
                self._post(self._error, str(exc))
                return
            self._post(self._arrived, pages, meta)

        threading.Thread(target=run, daemon=True).start()

    def _arrived(self, pages, meta=None) -> None:
        self._url = pages.source_url or self._url
        self._title = pages.title or self._title
        self._open_index = pages.index
        self._note = pages.note
        try:
            self._win.title(self._title)
        except tk.TclError:
            pass
        self._show(pages.data, meta)

    def _show(self, data: bytes, meta=None) -> None:  # overrides pdf_window.PdfWindow._show
        super()._show(data, meta)
        target = self._float if self._float is not None else self._pane
        if target is not None and self._open_index:
            index = self._open_index
            try:
                # After the pages are laid out: a pane scrolled before its
                # first layout has nowhere to go.
                self._win.after(150, lambda: target.scroll_to_page(index))
            except tk.TclError:
                pass
        if self._note:
            note = self._note
            try:
                self._win.after(400, lambda: self._say(note))
            except tk.TclError:
                pass

    def _unavailable(self, message: str, browser_url: str) -> None:
        self._reveal()
        self._status_var.set(message)
        parent = self._dialog_parent()
        if browser_url:
            if messagebox.askyesno(
                    self._title, f"{message}\n\nLook for it in your web browser?",
                    parent=parent):
                webbrowser.open(browser_url)
        else:
            messagebox.showinfo(self._title, message, parent=parent)
        try:
            self._ext_status(message)
        except tk.TclError:
            pass
        self._win.destroy()


def open_leghist(parent: tk.Misc, spec: str,
                 status=lambda _s: None, *, app=None) -> None:
    """Open a legislative-history citation (a ``("leghist", spec)`` action)
    at the page it names."""
    label = legislative_history.spec_label(spec) or "legislative history"
    try:
        status(f"Opening {label}…")
    except tk.TclError:
        pass
    LegHistPdfWindow(parent, spec, status, app=app)
