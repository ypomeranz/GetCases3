"""The Brief menu: a brief opened with its citations made links, as text or as
the PDF's own pages, and the ones opened in the last 30 days.

The windows themselves are :mod:`brief_windows`'.
"""

from __future__ import annotations

import os
import tempfile
import time
import tkinter as tk
from tkinter import filedialog, messagebox

import brief_check_window
import brief_reader
import brief_windows
from pdf_fetch import normalize_pdf_bytes
from reading_cache import (
    brief_cache_entries,
    brief_cache_read,
    brief_cache_record,
)


class BriefFiles:
    """The briefs *app* opens."""

    def __init__(self, app) -> None:
        self._app = app

    def check(self) -> None:
        """Pick a brief and check its quotations and citations against the
        cases themselves."""
        path = self._ask("Check a brief")
        if path:
            brief_check_window.BriefCheckWindow(
                self._app.root, self._app, os.path.basename(path),
                lambda: brief_reader.text_in_order(path), again=True)

    def check_open(self, parent: tk.Misc, name: str, text: str,
                   pdf: "bytes | None" = None) -> None:
        """Check a brief that is open: the PDF it was read from, if it was,
        since the pages say which words are footnotes."""
        brief_check_window.BriefCheckWindow(
            parent, self._app, name,
            lambda: brief_reader.text_in_order(pdf) if pdf else text)

    def _ask(self, title: str) -> str:
        """The brief picked in a dialog of that *title*, or ""."""
        return filedialog.askopenfilename(
            title=title, parent=self._app.root,
            filetypes=[
                ("Briefs", "*.pdf *.docx *.doc *.rtf *.txt"),
                ("PDF", "*.pdf"),
                ("Word document", "*.docx *.doc"),
                ("Rich Text", "*.rtf"),
                ("Text", "*.txt"),
                ("All files", "*.*"),
            ])

    def open(self) -> None:
        """Pick a brief and open its text, its citations highlighted.  PDF,
        Word, RTF and text files are all read to text (a PDF's text layer: a
        scan that has none has nothing to detect)."""
        path = self._ask("Open a brief")
        if not path:
            return
        name = os.path.basename(path)
        if self._show_text(
                path, name, title="Open Brief", kind="file",
                empty="No selectable text was found in this file.  If it's a "
                      "scanned document (images only), its citations can't "
                      "be detected.") and path.lower().endswith(".pdf"):
            try:
                with open(path, "rb") as file:
                    brief_cache_record(file.read(), name, "text")
            except OSError as exc:
                print(f"[brief-cache] could not cache {path}: {exc}")

    def open_pages(self) -> None:
        """Pick a PDF and show its pages, the citations on them made links."""
        path = filedialog.askopenfilename(
            title="Import a PDF to link its citations",
            parent=self._app.root,
            filetypes=[("PDF", "*.pdf"), ("All files", "*.*")])
        if not path:
            return
        try:
            with open(path, "rb") as file:
                data = normalize_pdf_bytes(file.read())
        except OSError as exc:
            self._error("Import PDF", f"Could not read this file:\n\n{exc}")
            return
        if data is None:
            self._error("Import PDF", "That doesn't look like a PDF file.")
            return
        name = os.path.basename(path)
        brief_cache_record(data, name, "linked")
        self._show_pages(data, name)

    def open_as_text(self, data: bytes, name: str) -> None:
        """Open a PDF at hand as text: its pages cannot be shown where the
        in-app viewer's libraries are missing."""
        path = ""
        try:
            handle, path = tempfile.mkstemp(suffix=".pdf")
            with os.fdopen(handle, "wb") as file:
                file.write(data)
            self._show_text(
                path, name, title="Import PDF", kind="PDF",
                empty="No selectable text was found in this PDF (it may be a "
                      "scan).")
        except OSError as exc:
            self._error("Import PDF", f"Could not read this PDF:\n\n{exc}")
        finally:
            if path:
                try:
                    os.unlink(path)
                except OSError as exc:
                    print(f"[brief] {path} is left behind: {exc}")

    def fill_recent(self, menu: tk.Menu) -> None:
        """Brief ▸ Recent Briefs: those opened in the last 30 days."""
        menu.delete(0, "end")
        entries = brief_cache_entries()
        if not entries:
            menu.add_command(label="(no briefs opened in the last 30 days)",
                             state="disabled")
        for entry in entries:
            opened = time.strftime(
                "%b %d", time.localtime(entry.get("last_opened") or 0))
            label = f"{entry.get('name') or 'brief.pdf'}   ·   {opened}"
            menu.add_command(label=label[:80],
                             command=lambda e=entry: self._reopen(e))

    def _reopen(self, entry: dict) -> None:
        """Open a brief from the cache, which keeps it 30 days more."""
        data = brief_cache_read(entry)
        name = entry.get("name") or "brief.pdf"
        if data is None:
            messagebox.showwarning(
                "Recent Briefs",
                f"The cached copy of “{name}” is no longer available.",
                parent=self._app.root)
            brief_cache_entries()   # which forgets it
            return
        brief_cache_record(data, name, entry.get("mode") or "linked")
        if entry.get("mode") == "text":
            self.open_as_text(data, name)
        else:
            self._show_pages(data, name)

    def _show_pages(self, data: bytes, name: str) -> None:
        brief_windows.LinkedPdfWindow(self._app.root, self._app, data, name)

    def _show_text(self, path: str, name: str, *, title: str, kind: str,
                   empty: str) -> bool:
        """Open the text of the file at *path*, or say, under *title*, why
        not: that it could not be read, or that it is *empty*."""
        try:
            text = brief_reader.extract_text(path)
        except Exception as exc:
            self._error(title, f"Could not read this {kind}:\n\n{exc}")
            return False
        if not text.strip():
            messagebox.showwarning(title, empty, parent=self._app.root)
            return False
        pdf = None
        if path.lower().endswith(".pdf"):
            with open(path, "rb") as file:
                pdf = file.read()
        brief_windows.BriefTextWindow(self._app.root, self._app, name, text,
                                      pdf)
        return True

    def _error(self, title: str, message: str) -> None:
        messagebox.showerror(title, message, parent=self._app.root)
