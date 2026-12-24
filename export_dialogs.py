"""Saving an opinion as a file: asking where, typesetting it with LaTeX where
that is installed, and offering to open what was made."""

from __future__ import annotations

import os
import tkinter as tk
from tkinter import filedialog, messagebox, ttk
from typing import Callable, Optional

import output_jobs
from latex_output import compile_latex, find_latex_engine
from open_links import open_file
from widgets import ACCEL, ui_button, ui_frame, ui_toplevel


def ask_where(win: tk.Misc, stem: str, ending: str, kind: str,
              title: str) -> str:
    """Where to save a file of *kind* named *stem*, or ""."""
    return filedialog.asksaveasfilename(
        defaultextension=ending,
        filetypes=[(kind, f"*{ending}"), ("All files", "*.*")],
        initialfile=f"{stem}{ending}", title=title, parent=win) or ""


def offer_to_open(win: tk.Misc, path: str, kind: str) -> None:
    if messagebox.askyesno(
            "Export Complete", f"{kind} saved to:\n{path}\n\nOpen it now?",
            parent=output_jobs.still_open(win)):
        open_file(path)


def save_rtf(win: tk.Misc, status: tk.Variable, rtf: str, stem: str,
             title: str) -> None:
    """Save *rtf* where the reader says, and offer to open it."""
    path = ask_where(win, stem, ".rtf", "Rich Text Format", title)
    if not path:
        return
    try:
        with open(path, "w", encoding="ascii", errors="replace") as f:
            f.write(rtf)
    except OSError as exc:
        status.set("RTF export failed.")
        messagebox.showerror("Export Failed", str(exc), parent=win)
        return
    status.set(f"Exported RTF: {path}")
    offer_to_open(win, path, "RTF")


def ask_print_text(parent) -> Optional[str]:
    """Print, on an opinion's text, where LaTeX is installed to typeset it:
    make the PDF now ("pdf"), or save the LaTeX source to edit first and make
    the PDF from that ("tex").  None when the dialog is put away."""
    dlg = ui_toplevel(parent)
    dlg.title("Print Opinion")
    try:
        if parent is not None and parent.winfo_viewable():
            dlg.transient(parent)
    except tk.TclError:
        pass
    dlg.resizable(False, False)
    frame = ui_frame(dlg)
    frame.pack(fill="both", expand=True, padx=16, pady=14)
    ttk.Label(
        frame, justify="left", wraplength=400,
        text=("The opinion is typeset with LaTeX. Make the PDF now, or save "
              "the LaTeX source first, to edit it before it is made into the "
              "PDF?"),
    ).pack(fill="x", pady=(0, 12))
    buttons = ui_frame(frame)
    buttons.pack(fill="x")
    answer: list = [None]

    def pick(choice: str) -> None:
        answer[0] = choice
        dlg.destroy()

    ui_button(buttons, "Save as PDF…", command=lambda: pick("pdf"),
              primary=True, width=120).pack(side="right")
    ui_button(buttons, "Edit LaTeX First…", command=lambda: pick("tex"),
              width=150).pack(side="right", padx=(0, 8))
    ui_button(buttons, "Cancel", command=dlg.destroy, width=86).pack(
        side="left")
    dlg.bind("<Return>", lambda _e: pick("pdf"))
    dlg.bind("<Escape>", lambda _e: dlg.destroy())
    try:
        dlg.focus_set()
        dlg.grab_set()
    except tk.TclError:
        pass
    dlg.wait_window()
    return answer[0]

def latex_edit_window(parent, tex_path: str, make_pdf) -> None:
    """A small window left up while the reader edits the LaTeX source saved
    at *tex_path*: Make PDF typesets the file as it then stands (*make_pdf*),
    and may be pressed again after further edits; Open Source opens it again
    should the editor have been closed.  Not modal — the reader works in the
    editor meanwhile — and gone with the window it was opened from."""
    dlg = ui_toplevel(parent)
    dlg.title("Edit the LaTeX, Then Make the PDF")
    try:
        if parent is not None and parent.winfo_viewable():
            dlg.transient(parent)
    except tk.TclError:
        pass
    dlg.resizable(False, False)
    frame = ui_frame(dlg)
    frame.pack(fill="both", expand=True, padx=16, pady=14)
    pdf_name = os.path.splitext(os.path.basename(tex_path))[0] + ".pdf"
    ttk.Label(
        frame, justify="left", wraplength=420,
        text=(f"The opinion's LaTeX source is saved to:\n{tex_path}\n\n"
              "Edit it and save your changes, then press Make PDF. The PDF is "
              f"written beside it, as {pdf_name}; press Make PDF again after "
              "further edits to make it afresh."),
    ).pack(fill="x", pady=(0, 12))
    buttons = ui_frame(frame)
    buttons.pack(fill="x")

    def open_source() -> None:
        try:
            open_file(tex_path)
        except OSError as exc:
            messagebox.showerror("Could Not Open the Source", str(exc),
                                 parent=dlg)

    ui_button(buttons, "Make PDF", command=make_pdf, primary=True,
              width=110).pack(side="right")
    ui_button(buttons, "Open Source", command=open_source, width=110).pack(
        side="right", padx=(0, 8))
    ui_button(buttons, "Close", command=dlg.destroy, width=86).pack(
        side="left")
    dlg.bind("<Escape>", lambda _e: dlg.destroy())

class OpinionExports:
    """Exports of the opinion in *win*, which says on its line *status* how
    they went.  ``rtf()`` and ``latex()`` answer the documents, and ``stem()``
    the name to file them under."""

    def __init__(self, win: tk.Misc, status: tk.Variable,
                 rtf: Callable[[], str], latex: Callable[[], str],
                 stem: Callable[[], str]) -> None:
        self._win = win
        self._status = status
        self._rtf = rtf
        self._latex = latex
        self._stem = stem

    def post_menu(self, button: tk.Misc) -> None:
        """Drop the menu of formats under the Export button."""
        menu = tk.Menu(self._win, tearoff=0)
        menu.add_command(
            label=f"Rich Text (.rtf) — two columns…\t{ACCEL}+S",
            command=self.save_rtf)
        menu.add_command(label="PDF (.pdf) — typeset with LaTeX…",
                         command=self.save_pdf)
        menu.add_command(label="LaTeX source (.tex) — edit, then typeset…",
                         command=self.save_latex)
        try:
            menu.tk_popup(button.winfo_rootx(),
                          button.winfo_rooty() + button.winfo_height())
        finally:
            menu.grab_release()

    def save_rtf(self) -> None:
        save_rtf(self._win, self._status, self._rtf(), self._stem(),
                 "Export Opinion as RTF (two columns)")

    def print_text(self) -> None:
        """Print, on the opinion's text (the scan window's print button, and
        its Ctrl/Cmd+P): typeset it with LaTeX, asking first whether to make
        the PDF now or to edit the source before."""
        def ask(engine: tuple[str, str]) -> None:
            choice = ask_print_text(self._win)
            if choice == "pdf":
                self._save_pdf(engine)
            elif choice == "tex":
                self._edit_then_typeset(engine)

        self._with_latex(ask, self._no_latex)

    def save_pdf(self) -> None:
        """Typeset the opinion into a PDF.  Should that fail, its LaTeX source
        is left beside where the PDF was to be."""
        self._with_latex(self._save_pdf, self._no_latex)

    def _with_latex(self, then: Callable[[tuple[str, str]], None],
                    without: Callable[[], None]) -> None:
        """Go on with the LaTeX there is here, or *without* any.  The look for
        it can start a login shell for each engine it tries, so it is made on
        another thread."""
        def found(engine: Optional[tuple[str, str]]) -> None:
            if engine is None:
                without()
            else:
                then(engine)

        output_jobs.start(self._win, find_latex_engine, found,
                          lambda _exc: found(None))

    def _save_pdf(self, engine: tuple[str, str]) -> None:
        tex = self._latex()
        path = ask_where(self._win, self._stem(), ".pdf", "PDF",
                         "Export Opinion as PDF (typeset with LaTeX)")
        if not path:
            return

        def failed(error: str) -> None:
            tex_path = os.path.splitext(path)[0] + ".tex"
            try:
                with open(tex_path, "w", encoding="utf-8") as f:
                    f.write(tex)
                saved = f"\n\nThe LaTeX source was saved to:\n{tex_path}"
            except OSError:
                saved = ""
            self._pdf_failed(f"{engine[0]} could not build the PDF.{saved}",
                             error)

        self._typeset(tex, engine, path, failed)

    def save_latex(self) -> None:
        """Save the LaTeX the PDF is typeset from — to edit and then make the
        PDF from, where LaTeX is installed."""
        self._with_latex(self._edit_then_typeset, self._save_source)

    def _no_latex(self) -> None:
        """No LaTeX here to typeset with: say so, and offer the source."""
        if messagebox.askyesno(
                "LaTeX Not Found",
                "Exporting to PDF needs a LaTeX installation (pdflatex, "
                "xelatex, lualatex or tectonic), and none was found on "
                "this system.\n\nSave the LaTeX source (.tex) instead?  It "
                "will typeset anywhere LaTeX is installed.",
                parent=self._win):
            self._save_source()

    def _save_source(self) -> None:
        """The source alone, which needs no LaTeX here to be worth having."""
        path = self._write_source("Export Opinion as LaTeX Source")
        if path:
            offer_to_open(self._win, path, "LaTeX source")

    def _write_source(self, title: str) -> str:
        """Ask where, and save the LaTeX there: the path, or "" when nothing
        was saved."""
        tex = self._latex()
        path = ask_where(self._win, self._stem(), ".tex", "LaTeX source",
                         title)
        if not path:
            return ""
        try:
            with open(path, "w", encoding="utf-8") as f:
                f.write(tex)
        except OSError as exc:
            self._status.set("LaTeX export failed.")
            messagebox.showerror("Export Failed", str(exc), parent=self._win)
            return ""
        self._status.set(f"Exported LaTeX source: {path}")
        return path

    def _edit_then_typeset(self, engine: tuple[str, str]) -> None:
        """Save the source, open it for editing, and leave up a small window
        that typesets it — as edited, read back from the file — into a PDF of
        the same name beside it, as often as the reader asks."""
        path = self._write_source(
            "Save LaTeX Source to Edit, Then Make the PDF")
        if not path:
            return
        try:
            open_file(path)
        except OSError as exc:
            # No editor for .tex files: the window names the file to open.
            print(f"[export] opening the LaTeX source failed: {exc}")
        latex_edit_window(self._win, path,
                          lambda: self._typeset_file(path, engine))

    def _typeset_file(self, tex_path: str, engine: tuple[str, str]) -> None:
        """Typeset the source at *tex_path* as it now stands."""
        try:
            with open(tex_path, encoding="utf-8") as f:
                tex = f.read()
        except (OSError, UnicodeDecodeError) as exc:
            messagebox.showerror(
                "PDF Export Failed",
                f"The LaTeX source could not be read (it must be saved as "
                f"UTF-8):\n{tex_path}\n\n{exc}", parent=self._win)
            return
        self._typeset(
            tex, engine, os.path.splitext(tex_path)[0] + ".pdf",
            lambda error: self._pdf_failed(
                f"{engine[0]} could not build the PDF from:\n{tex_path}",
                error))

    def _typeset(self, tex: str, engine: tuple[str, str], path: str,
                 failed: Callable[[str], None]) -> None:
        """Typeset *tex* into *path*, on another thread, and offer to open it;
        or call ``failed(what LaTeX said)``."""
        self._status.set(f"Typesetting PDF with {engine[0]}…")

        def over(result: tuple[bool, str]) -> None:
            made, error = result
            if not made:
                failed(error)
                return
            self._status.set(f"Exported PDF: {path}")
            offer_to_open(self._win, path, "PDF")

        output_jobs.start(self._win, lambda: compile_latex(tex, engine, path),
                          over, lambda exc: failed(str(exc)))

    def _pdf_failed(self, message: str, error: str) -> None:
        self._status.set("PDF export failed.")
        error = error.strip()
        output_jobs.show_error(self._win, "PDF Export Failed",
                               message + (f"\n\n{error}" if error else ""))
