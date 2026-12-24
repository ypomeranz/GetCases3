"""Offering to install LaTeX (see latex_install): in Set Up GetCases, and
where a reader without it asks for a typeset PDF."""

from __future__ import annotations

import threading
import tkinter as tk
import webbrowser
from functools import partial
from tkinter import messagebox
from typing import Callable, Optional

import latex_install
from latex_output import find_latex_engine
from widgets import (
    BAD,
    GOOD,
    say_in,
    style_ui_button,
    ui_button,
    ui_button_enable,
    ui_frame,
    ui_label,
    ui_toplevel,
)

WHAT_FOR = ("GetCases can typeset the text of an opinion as a PDF that looks "
            "like a page of a printed reporter: two even columns, footnotes "
            "at the foot of the column, the reporter's page numbers at the "
            "top. That makes a good copy to print, file or attach.")
WHAT_IT_IS = ("The typesetting is done by LaTeX, a free program that many "
              "books and journals are set with. You never have to open it or "
              "learn it: GetCases does everything.")
WITHOUT = ("Everything else works without it. You can still read, print and "
           "save the scanned pages, and save the text for Word.")
_LOOK_EVERY_MS = 300


def _terms() -> str:
    return (f"It is a download of {latex_install.megabytes()} MB, takes a few "
            "minutes, and fills about 560 MB of the disk. It needs no "
            "administrator password.")


class InstallPanel:
    """The button that installs LaTeX, and a line on how that is going.

    *found* is called, on the Tk thread, with the LaTeX there is, once there
    is one.  Set *look* to look for one first, which on a Mac takes a
    moment."""

    def __init__(self, parent, wide: int, look: bool,
                 found: Callable[[tuple[str, str]], None] = lambda _e: None
                 ) -> None:
        self._found = found
        self._shown: Optional[tuple[str, str]] = None
        self._looked: list = []         # what the look for one answered
        self.frame = ui_frame(parent)
        row = ui_frame(self.frame)
        row.pack(fill="x")
        self.button = ui_button(row, "Install LaTeX", self._press,
                                primary=True, width=150)
        self.button.pack(side="left")
        self._by_hand = ui_button(row, "Get it by hand", partial(
            webbrowser.open, latex_install.BY_HAND_URL), width=130)
        self.says = ui_label(self.frame, "", size=12, weight="bold",
                             anchor="w")
        self.says.configure(wraplength=wide)
        self.says.pack(fill="x", pady=(10, 0))
        if look:
            threading.Thread(target=self._look, daemon=True).start()
        else:
            self._looked.append(None)
        self._keep_up()

    def _look(self) -> None:
        try:
            self._looked.append(find_latex_engine())
        except Exception as exc:
            print(f"[latex] looking for it: {exc}")
            self._looked.append(None)

    def _press(self) -> None:
        if latex_install.job.state == "running":
            latex_install.job.stop()
        else:
            latex_install.job.start()
        self._show()

    def _keep_up(self) -> None:
        """Show how it stands, for as long as there is a window to."""
        try:
            if not self.frame.winfo_exists():
                return
            over = self._show()
            if not over:
                self.frame.after(_LOOK_EVERY_MS, self._keep_up)
        except tk.TclError:
            pass

    def _show(self) -> bool:
        """Show how it stands.  Whether that is the last there is to show."""
        job = latex_install.job
        state = job.state
        if state != "running" and not self._looked:
            state = "looking"
        engine = job.engine if state == "done" else (
            self._looked[0] if state == "" else None)
        now = ("there" if engine else state, job.said)
        if now == self._shown:
            return bool(engine)
        self._shown = now
        running, failed = state == "running", state == "failed"
        self.button.configure(text="Cancel" if running else
                              "Try again" if failed else "Install LaTeX")
        style_ui_button(self.button, primary=not running)
        ui_button_enable(self.button, not engine and state != "looking")
        if failed:
            self._by_hand.pack(side="left", padx=8)
        else:
            self._by_hand.pack_forget()
        if engine:
            say_in(self.says, "✓ LaTeX is installed. GetCases is ready to "
                   "typeset opinions." if state == "done" else
                   "✓ This computer already has LaTeX, so there is nothing "
                   "to do.", GOOD)
            self._found(engine)
        elif failed:
            say_in(self.says, job.said, BAD)
        elif running:
            say_in(self.says, job.said)
        else:
            say_in(self.says, "Looking for LaTeX on this computer…"
                   if state == "looking" else "")
        return bool(engine)


def tell_when_over(app) -> None:
    """Set Up GetCases was closed while LaTeX was being installed: say how
    that ends."""
    job = latex_install.job
    if job.state == "running":
        app.root.after(1000, tell_when_over, app)
    elif job.state == "done":
        app.spotlight.notify("LaTeX is installed. Opinions now print as "
                             "typeset PDFs.", duration_ms=8000)
    elif job.state == "failed":
        app.spotlight.notify("LaTeX wasn't installed. To try again: "
                             "Settings → Set Up GetCases.", duration_ms=8000)


def offer(win: tk.Misc, ready: Callable[[tuple[str, str]], None],
          save_source: Callable[[], None]) -> None:
    """A typeset PDF was asked for in *win*, and there is no LaTeX here: offer
    to install it, and then go on to ``ready(engine)``; or to save the LaTeX
    source, which can be typeset elsewhere."""
    if not latex_install.possible():
        if messagebox.askyesno(
                "LaTeX Not Found",
                "Exporting to PDF needs a LaTeX installation (pdflatex, "
                "xelatex, lualatex or tectonic), and none was found on "
                "this system.\n\nSave the LaTeX source (.tex) instead?  It "
                "will typeset anywhere LaTeX is installed.", parent=win):
            save_source()
        return
    if latex_install.job.state == "done":
        latex_install.job.state = ""    # and deleted since
    dialog = ui_toplevel(win)
    dialog.title("Install LaTeX to Make PDFs")
    dialog.resizable(False, False)
    try:
        if win.winfo_viewable():
            dialog.transient(win)
    except tk.TclError:
        pass
    body = ui_frame(dialog)
    body.pack(fill="both", expand=True, padx=20, pady=16)
    for text in (WHAT_FOR, f"{WHAT_IT_IS} {_terms()}"):
        label = ui_label(body, text, anchor="w")
        label.configure(wraplength=460)
        label.pack(fill="x", pady=(0, 10))

    def go_on(engine: tuple[str, str]) -> None:
        dialog.destroy()
        win.after_idle(ready, engine)

    def source() -> None:
        dialog.destroy()
        save_source()

    InstallPanel(body, 460, look=False, found=go_on).frame.pack(
        fill="x", pady=(4, 12))
    foot = ui_frame(body)
    foot.pack(fill="x")
    ui_button(foot, "Close", dialog.destroy, width=86).pack(side="right")
    ui_button(foot, "Save LaTeX Source Instead…", source, width=210).pack(
        side="left")
    dialog.bind("<Escape>", lambda _e: dialog.destroy())
    dialog.focus_set()


def fill_step(page, wide: int) -> InstallPanel:
    """The step of Set Up GetCases that offers it, under its heading."""
    for text, below in ((WHAT_FOR, 10), (WHAT_IT_IS, 10), (WITHOUT, 10)):
        label = ui_label(page, text, anchor="w")
        label.configure(wraplength=wide)
        label.pack(fill="x", pady=(0, below))
    terms = ui_label(page, f"{_terms()} You can go on to the next step while "
                     "it installs.", size=12, muted=True, anchor="w")
    terms.configure(wraplength=wide)
    terms.pack(fill="x", pady=(4, 12))
    panel = InstallPanel(page, wide, look=True)
    panel.frame.pack(fill="x")
    return panel
