"""Making a file on a thread of its own, so that no window waits for it.

Cleaning up a long scan takes half a minute, typesetting an opinion several
seconds, and asking Windows for its printers two.  Done on the thread that
draws the windows, each held every one of them until it was over.  Here the
reader is told that it has begun, goes on reading, and is told how it went.
"""

from __future__ import annotations

import threading
import tkinter as tk
from tkinter import filedialog, messagebox
from typing import Callable


def start(parent: tk.Misc, work: Callable, done: Callable,
          failed: Callable) -> None:
    """Call ``work()`` on another thread, and then, back on this one, the Tk
    thread, ``done(what it answered)``, or ``failed(the exception)``.

    The program does not end before the work does: a reader who saves a file
    and closes the last window still gets the file.  *parent* may close
    meanwhile, so *done* and *failed* cannot count on its being there."""
    # The root window, which outlives any other.
    root = parent.nametowidget(".")

    def run() -> None:
        try:
            then, answer = done, work()
        except Exception as exc:
            then, answer = failed, exc
        try:
            root.after(0, then, answer)
        except (RuntimeError, tk.TclError):
            pass        # the program is on its way out

    threading.Thread(target=run, name="getcases-output").start()


def save_pdf(parent: tk.Misc, stem: str, write: Callable[[str], None],
             say: Callable[[str], None],
             title: str = "Download Opinion PDF") -> None:
    """Ask where to save a PDF to be called *stem*, and have ``write(path)``,
    on another thread, make it there."""
    path = filedialog.asksaveasfilename(
        defaultextension=".pdf",
        filetypes=[("PDF files", "*.pdf"), ("All files", "*.*")],
        initialfile=f"{stem}.pdf", title=title, parent=parent)
    if not path:
        return
    tell(say, "Saving the PDF…")

    def failed(exc: Exception) -> None:
        tell(say, "The PDF could not be saved.")
        show_error(parent, "Download PDF", str(exc))

    start(parent, lambda: write(path),
          lambda _none: tell(say, f"Saved PDF to {path}"), failed)


def still_open(parent: tk.Misc) -> tk.Misc:
    """*parent*, or the program's root window if that has closed."""
    try:
        if parent.winfo_exists():
            return parent
    except tk.TclError:
        pass
    return parent.nametowidget(".")


def show_error(parent: tk.Misc, title: str, message: str) -> None:
    messagebox.showerror(title, message, parent=still_open(parent))


def tell(say: Callable[[str], None], message: str) -> None:
    """Say *message*, unless the window it is said in has closed."""
    try:
        say(message)
    except tk.TclError:
        pass
