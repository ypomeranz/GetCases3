"""The window for rewording a case's citation by hand."""

from __future__ import annotations

import tkinter as tk
from tkinter import messagebox, ttk
from typing import Callable

from citation_overrides import clean_base_citation
from widgets import ui_button, ui_frame, ui_toplevel


def edit_citation(host: tk.Misc, citation: str, *, can_keep: bool,
                  save: Callable[[str], None]) -> None:
    """Have the reader edit *citation*, which copies and exports are cited
    by, and hand *save* the new one — "" to go back to the automatic one.
    Without *can_keep* there is nothing to file an edit under."""
    if not can_keep:
        messagebox.showwarning(
            "Edit Citation",
            "This opinion has no stable reporter or database identifier, so a "
            "citation override cannot yet be saved for future use.",
            parent=host,
        )
        return

    dlg = ui_toplevel(host)
    dlg.title("Edit Base Citation")
    dlg.transient(host)
    dlg.resizable(True, False)
    frame = ui_frame(dlg)
    frame.pack(fill="both", expand=True, padx=16, pady=14)
    ttk.Label(
        frame,
        text=("Edit the citation without a pinpoint page. Pinpoints and "
              "opinion writer parentheticals will still be added "
              "automatically when you copy, in Bluebook order among any "
              "parentheticals you give and before any subsequent history."),
        wraplength=650,
        justify="left",
    ).pack(fill="x", pady=(0, 10))
    value = tk.StringVar(master=dlg, value=citation)
    entry = ttk.Entry(frame, textvariable=value, width=90)
    entry.pack(fill="x")
    entry.select_range(0, "end")
    entry.focus_set()

    def finish(edited: str) -> None:
        save(edited)
        dlg.destroy()

    def save_edit() -> None:
        edited = clean_base_citation(value.get())
        if edited:
            finish(edited)
            return
        messagebox.showwarning(
            "Edit Citation",
            "Enter a base citation, or choose Use Automatic.", parent=dlg)

    buttons = ui_frame(frame)
    buttons.pack(fill="x", pady=(14, 0))
    ui_button(buttons, "Save", command=save_edit, primary=True,
              width=86).pack(side="right")
    ui_button(buttons, "Cancel", command=dlg.destroy, width=86).pack(
        side="right", padx=(0, 8))
    ui_button(buttons, "Use Automatic", command=lambda: finish(""),
              width=116).pack(side="left")
    dlg.bind("<Return>", lambda _e: save_edit())
    dlg.bind("<Escape>", lambda _e: dlg.destroy())
    dlg.grab_set()
