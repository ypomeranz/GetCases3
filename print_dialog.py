"""Printing a PDF: choosing a printer.

Finding the printers and sending a document to one is :mod:`pdf_printing`'s;
this is the dialog that offers them, where the system has none of its own.
"""

from __future__ import annotations

import os
import sys
import threading
import tkinter as tk
from tkinter import messagebox, ttk
from typing import Callable, Optional

import output_jobs
import widgets
from pdf_printing import (
    macos_print_dialog,
    open_pdf_externally,
    open_printer_settings,
    PrintCancelled,
    send_pdf_to_printer,
    system_printers,
    two_sided_supported,
)
from scan_names import named_temp_pdf_path
from widgets import (
    ensure_modern_ttk_styles,
    ui_button,
    ui_checkbox,
    ui_frame,
    ui_label,
    ui_toplevel,
)


def dialog_owner(parent: tk.Misc) -> "Optional[tk.Misc]":
    """The window a dialog opened for *parent* should stand over: the one the
    reader is working in — where the keyboard focus is — or else *parent*'s
    own, whichever is on screen; None when neither is.

    Tk keeps a transient window in step with its master, withdrawn while the
    master is, and the window a viewer's Print reaches back to is often
    hidden: the main window sits in the tray while GetCases runs in the
    background, and a reader that fetched a scan for a floating viewer hides
    itself.  A dialog made transient to either never appears."""
    candidates = []
    try:
        focus = parent.focus_get()
    except (tk.TclError, KeyError):     # focus in a window Tk has no name for
        focus = None
    if focus is not None:
        candidates.append(focus)
    candidates.append(parent)
    for widget in candidates:
        try:
            top = widget.winfo_toplevel()
            if top.winfo_viewable():
                return top
        except (AttributeError, tk.TclError):
            continue
    return None


class PrintDialog:
    """Choose a printer for a document, where the OS will not choose one for us.

    Deliberately small: the printers this machine knows about, a way into the
    selected printer's *own* settings — duplex, paper, quality, all of which
    belong to the printer and not to us — and, where we can honour it
    ourselves, double-sided as a checkbox so the common case needs no detour.
    """

    def __init__(self, parent: tk.Misc, path: str, printers: list[str],
                 default: str, status=lambda _s: None) -> None:
        self._path = path
        self._status = status
        owner = dialog_owner(parent)
        win = ui_toplevel(owner if owner is not None else parent)
        self._win = win
        win.title("Print")
        win.minsize(360, 200)
        ensure_modern_ttk_styles(win)
        if owner is not None:
            try:
                win.transient(owner)
            except tk.TclError:
                pass
        frame = ui_frame(win)
        frame.pack(fill="both", expand=True, padx=16, pady=14)
        ui_label(frame, "Print", size=14, weight="bold",
                 anchor="w").pack(anchor="w", fill="x")
        ui_label(frame, os.path.basename(path), muted=True, anchor="w").pack(
            anchor="w", fill="x", pady=(0, 10))
        ui_label(frame, "Printer", anchor="w").pack(anchor="w", fill="x")
        self._printer_var = tk.StringVar(
            master=win, value=default or (printers[0] if printers else ""))
        combo = ttk.Combobox(
            frame, textvariable=self._printer_var, values=printers,
            state="readonly",
            style="Modern.TCombobox" if widgets.CTK_AVAILABLE else "TCombobox",
        )
        combo.pack(fill="x", pady=(2, 10))
        self._two_sided = tk.BooleanVar(master=win, value=False)
        if two_sided_supported():
            ui_checkbox(frame, "Print on both sides",
                        self._two_sided).pack(anchor="w", pady=(0, 6))
        self._status_var = tk.StringVar(master=win, value="")
        ui_label(frame, muted=True, anchor="w",
                 textvariable=self._status_var).pack(fill="x", pady=(0, 8))
        btns = ui_frame(frame)
        btns.pack(fill="x")
        ui_button(btns, "Print", command=self._print, primary=True,
                  width=92).pack(side="right")
        ui_button(btns, "Cancel", command=win.destroy, width=88).pack(
            side="right", padx=(0, 8))
        ui_button(btns, "Printer Settings…",
                  command=self._settings, width=148).pack(side="left")
        ui_button(btns, "Open in Viewer", command=self._open_viewer,
                  width=124).pack(side="left", padx=(8, 0))
        combo.focus_set()
        win.bind("<Return>", lambda _e: self._print())
        win.bind("<Escape>", lambda _e: win.destroy())
        # In front, where the reader will look for it.
        try:
            win.lift()
            win.focus_force()
        except tk.TclError:
            pass

    def _settings(self) -> None:
        if not open_printer_settings(self._printer_var.get()):
            self._status_var.set("Could not open the printer's settings.")

    def _open_viewer(self) -> None:
        if open_pdf_externally(self._path):
            self._status("Opened the PDF — print it with Ctrl/Cmd-P.")
            self._close()
        else:
            self._status_var.set("Could not open the PDF.")

    def _print(self) -> None:
        printer = self._printer_var.get().strip()
        if not printer:
            self._status_var.set("Choose a printer first.")
            return
        if getattr(self, "_sending", False):
            return
        self._sending = True
        self._status_var.set(f"Sending to {printer}…")
        two_sided = self._two_sided.get()
        result: list = []

        # Off the Tk thread: drawing the pages takes a moment, and a printer
        # that writes a file ("Microsoft Print to PDF") takes its time
        # finishing it — seconds a page — before the document is done.
        def send() -> None:
            try:
                result.append(
                    send_pdf_to_printer(self._path, printer, two_sided))
            except PrintCancelled:
                result.append(None)
            except Exception as exc:
                print(f"[print] sending to {printer!r} failed: {exc}")
                result.append(False)

        threading.Thread(target=send, daemon=True,
                         name="getcases-print").start()
        self._await_print(result, printer)

    def _await_print(self, result: list, printer: str) -> None:
        """Wait, on the Tk thread, for the send :meth:`_print` started."""
        try:
            if not self._win.winfo_exists():
                return
        except tk.TclError:
            return
        if not result:
            self._win.after(150, lambda: self._await_print(result, printer))
            return
        self._sending = False
        if result[0]:
            self._status(f"Sent to {printer}.")
            self._close()
        elif result[0] is None:
            self._status_var.set("Printing was cancelled.")
        else:
            # It could not be sent — say so, and leave the reader somewhere
            # they can act, rather than at a dead end.
            self._status_var.set(
                f"{printer} would not take the document. "
                "Try Open in Viewer and print from there.")

    def _close(self) -> None:
        try:
            self._win.destroy()
        except tk.TclError:
            pass


def print_pdf(parent: tk.Misc, stem: str, write: Callable[[str], None],
              say: Callable[[str], None]) -> None:
    """Have ``write(path)``, on another thread, make the PDF to be printed,
    and print it.  A printer that saves to a file offers the name *stem*."""
    path = named_temp_pdf_path(stem)
    open(path, "wb").close()        # the name is taken, if Print is pressed twice
    output_jobs.tell(say, "Preparing the pages to print…")

    def failed(exc: Exception) -> None:
        output_jobs.tell(say, "The PDF could not be printed.")
        output_jobs.show_error(parent, "Print", str(exc))

    output_jobs.start(
        parent, lambda: write(path),
        lambda _none: print_pdf_file(output_jobs.still_open(parent), path,
                                     say), failed)


def print_pdf_file(parent: tk.Misc, path: str,
                   status=lambda _s: None) -> None:
    """Print *path*, letting the reader choose a printer.

    macOS is asked for its own print dialog.  Everywhere else the printers are
    listed and offered in :class:`PrintDialog`, which also opens the chosen
    printer's settings.  When neither can be done the document opens in the
    system's PDF viewer — the reader can print from there, which is what this
    always used to do.

    The system is asked on another thread: Windows takes two seconds to name
    its printers, and longer when one is on a network that is not there."""
    output_jobs.start(
        parent, lambda: ways_to_print(path),
        lambda ways: _offer_to_print(output_jobs.still_open(parent), path,
                                     ways, status),
        lambda exc: _offer_to_print(output_jobs.still_open(parent), path,
                                    ([], ""), status))


def ways_to_print(path: str) -> "Optional[tuple[list[str], str]]":
    """The printers there are to choose from and the default one, or None when
    the system has asked the reader itself."""
    if sys.platform == "darwin" and macos_print_dialog(path):
        return None
    return system_printers()


def _offer_to_print(parent: tk.Misc, path: str,
                    ways: "Optional[tuple[list[str], str]]", status) -> None:
    if ways is None:
        output_jobs.tell(status, "Choose your printer in the print dialog.")
        return
    printers, default = ways
    if printers:
        try:
            PrintDialog(parent, path, printers, default, status)
            output_jobs.tell(status, "Choose a printer.")
            return
        except tk.TclError as exc:
            print(f"[print] the print dialog could not open: {exc}")
    if open_pdf_externally(path):
        output_jobs.tell(status, "Opened the PDF — print it (Ctrl/Cmd-P) "
                                 "and choose your printer.")
        return
    messagebox.showerror("Print", "Could not open the PDF for printing.",
                         parent=dialog_owner(parent) or parent)
