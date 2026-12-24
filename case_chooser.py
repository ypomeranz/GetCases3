"""Which case is meant, when a citation is several cases'."""

from __future__ import annotations

import tkinter as tk
from typing import Optional

from case_search import answers_to_name
from widgets import (
    ensure_modern_ttk_styles,
    ui_button,
    ui_frame,
    ui_label,
    ui_listbox,
    ui_toplevel,
)


def choose_cited_case(parent: tk.Misc, cite: str,
                      cases: "list[dict]",
                      bring_to_front=None, name: str = "") -> "Optional[dict]":
    """Several cases bear one citation and nothing typed says which — let the
    reader pick, as :func:`choose_eng_rep_case` does for an E.R. page.
    *cases* are ``{"name", "year"}`` (see :func:`cases_bearing_citation`).
    *bring_to_front* puts the dialog in front of whatever the reader went to
    while the lookup ran: it comes up seconds after Spotlight closed, and
    Windows keeps a program that is not in front from putting itself there.
    *name*, the name the citation came with, where none of *cases* answers
    to it: the dialog says there is no exact match, and lists the case or
    cases bearing the citation — one may be it by another name (see
    cases_by_another_name).  Returns the chosen case, or None if cancelled
    or closed."""
    unmatched = bool(name) and not any(
        answers_to_name(name, case["name"]) for case in cases)
    dlg = ui_toplevel(parent)
    ensure_modern_ttk_styles(dlg)
    dlg.title(f"{cite} — no exact match" if unmatched
              else f"{cite} — {len(cases)} cases")
    dlg.geometry("640x380")
    # Spotlight leaves the main window withdrawn: a dialog transient to (or
    # grabbing against) a hidden window stays invisible.
    if parent.winfo_viewable():
        dlg.transient(parent)
    if unmatched:
        some = len(cases) > 1
        for text, size, pady, style in (
                (f"No exact match for “{name}” was found.", 13, (12, 0),
                 {"weight": "bold"}),
                (f"The following case{'s' if some else ''} "
                 f"{'have' if some else 'has'} this citation, {cite}. "
                 "Open one, or cancel:", 12, (2, 0), {"muted": True})):
            label = ui_label(dlg, text, size=size, anchor="w", **style)
            # A caption runs long ("Butchers' Benevolent Ass'n of New
            # Orleans v. Crescent City Live-Stock Landing & …").
            label.configure(wraplength=600, justify="left")
            label.pack(anchor="w", fill="x", padx=14, pady=pady)
    else:
        ui_label(dlg, f"{len(cases)} cases are reported at {cite}. "
                      "Pick one:",
                 size=13, weight="bold", anchor="w").pack(
            anchor="w", fill="x", padx=14, pady=(12, 0))
    lb = ui_listbox(dlg)
    for case in cases:
        lb.insert("end", f"{case['name']}  ·  {case['year']}"
                  if case.get("year") else case["name"])
    lb.selection_set(0)
    chosen: dict[str, "Optional[dict]"] = {"case": None}

    def ok() -> None:
        sel = lb.curselection()
        chosen["case"] = cases[sel[0]] if sel else None
        dlg.destroy()

    def cancel() -> None:
        chosen["case"] = None
        dlg.destroy()

    lb.bind("<Double-Button-1>", lambda _e: ok())
    btns = ui_frame(dlg)
    btns.pack(fill="x", padx=14, pady=(0, 12))
    ui_button(btns, "Open", command=ok, primary=True, width=92).pack(side="right")
    ui_button(btns, "Cancel", command=cancel, width=88).pack(side="right", padx=8)
    dlg.bind("<Return>", lambda _e: ok())
    dlg.bind("<Escape>", lambda _e: cancel())
    dlg.update_idletasks()
    dlg.deiconify()
    dlg.lift()
    if bring_to_front is not None:
        bring_to_front(dlg)
    dlg.focus_force()
    lb.focus_set()
    try:
        dlg.grab_set()
    except tk.TclError:
        pass
    parent.wait_window(dlg)
    return chosen["case"]
