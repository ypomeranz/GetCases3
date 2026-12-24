"""The window courts are chosen in, to search or to narrow a list to."""

from __future__ import annotations

import tkinter as tk
from tkinter import ttk

import widgets
from court_catalog import CATALOG
from widgets import (
    ensure_modern_ttk_styles,
    ui_button,
    ui_frame,
    ui_label,
    ui_toplevel,
)


class CourtPickerDialog:
    """
    Checkbox-tree dialog for choosing which courts to search.

    The tree mirrors ``court_catalog.CATALOG``: Federal (the Supreme Court,
    then a group to each circuit — its court of appeals, its district courts
    by state, and the specialized courts it alone hears appeals from — and
    the rest of the specialized courts) and State (each state with its
    appellate courts).  Clicking a group toggles everything under it, so a
    circuit's every court is one click; groups show ☑ / ☐ / ◪ for all /
    none / some selected.  An empty selection means "all courts" (no
    filter).
    """

    _GLYPH_ALL, _GLYPH_NONE, _GLYPH_SOME = "☑", "☐", "◪"

    def __init__(
        self,
        parent: tk.Misc,
        selected: set[str],
        on_apply,
    ) -> None:
        self._on_apply = on_apply
        self._checked: set[str] = set(selected)
        self._labels: dict[str, str] = {}        # tree iid → bare label
        self._group_leaves: dict[str, set[str]] = {}  # group iid → descendant ids

        win = ui_toplevel(parent)
        self._win = win
        win.title("Select Courts")
        win.geometry("440x560")
        win.minsize(360, 400)
        win.transient(parent)
        win.grab_set()
        ensure_modern_ttk_styles(win)

        header = ui_label(
            win, "Select Courts to Search", size=15, weight="bold",
            anchor="w")
        header.pack(fill="x", padx=16, pady=(14, 0))
        ui_label(win, "Clicking a group toggles everything under it.",
                 size=11, muted=True, anchor="w").pack(fill="x", padx=16,
                                                        pady=(2, 8))

        tree_frame = ui_frame(win, card=True)
        tree_frame.pack(fill="both", expand=True, padx=12, pady=(0, 8))
        tree_style = "Modern.Treeview" if widgets.CTK_AVAILABLE else "Treeview"
        pad = 8 if widgets.CTK_AVAILABLE else 0
        self._tree = ttk.Treeview(tree_frame, show="tree", selectmode="none",
                                  style=tree_style)
        sb_style = "Modern.Vertical.TScrollbar" if widgets.CTK_AVAILABLE else "Vertical.TScrollbar"
        vsb = ttk.Scrollbar(tree_frame, orient="vertical", command=self._tree.yview,
                            style=sb_style)
        self._tree.configure(yscrollcommand=vsb.set)
        vsb.pack(side="right", fill="y", pady=pad, padx=(0, pad))
        self._tree.pack(side="left", fill="both", expand=True, padx=(pad, 0),
                        pady=pad)

        self._build_nodes("", CATALOG)
        # Open the two top-level branches so the structure is visible
        for iid in self._tree.get_children(""):
            self._tree.item(iid, open=True)
        self._refresh_glyphs()
        self._tree.bind("<Button-1>", self._on_click)

        bot = ui_frame(win)
        bot.pack(fill="x", padx=16, pady=(0, 14))
        self._count_var = tk.StringVar()
        ui_label(bot, muted=True, textvariable=self._count_var).pack(side="left")
        ui_button(bot, "Apply", command=self._apply, primary=True,
                  width=92).pack(side="right")
        ui_button(bot, "Cancel", command=win.destroy, width=88).pack(
            side="right", padx=8)
        ui_button(bot, "Clear", command=self._clear, width=80).pack(side="right")
        self._update_count()

    # -- tree construction ---------------------------------------------------

    def _build_nodes(self, parent_iid: str, nodes) -> set[str]:
        leaves: set[str] = set()
        for label_or_id, payload in nodes:
            if isinstance(payload, list):
                iid = self._tree.insert(parent_iid, "end", text=label_or_id)
                self._labels[iid] = label_or_id
                sub = self._build_nodes(iid, payload)
                self._group_leaves[iid] = sub
                leaves |= sub
            else:
                cid, label = label_or_id, payload
                self._tree.insert(parent_iid, "end", iid=cid, text=label)
                self._labels[cid] = label
                leaves.add(cid)
        return leaves

    # -- interaction -----------------------------------------------------------

    def _on_click(self, event: tk.Event) -> None:
        # Let clicks on the expander triangle expand/collapse as usual
        if "indicator" in self._tree.identify_element(event.x, event.y):
            return
        iid = self._tree.identify_row(event.y)
        if not iid:
            return
        if iid in self._group_leaves:
            leaves = self._group_leaves[iid]
            if leaves <= self._checked:
                self._checked -= leaves
            else:
                self._checked |= leaves
        else:
            self._checked.symmetric_difference_update({iid})
        self._refresh_glyphs()
        self._update_count()

    def _refresh_glyphs(self) -> None:
        for iid, label in self._labels.items():
            if iid in self._group_leaves:
                leaves = self._group_leaves[iid]
                if leaves and leaves <= self._checked:
                    glyph = self._GLYPH_ALL
                elif leaves & self._checked:
                    glyph = self._GLYPH_SOME
                else:
                    glyph = self._GLYPH_NONE
            else:
                glyph = self._GLYPH_ALL if iid in self._checked else self._GLYPH_NONE
            self._tree.item(iid, text=f"{glyph} {label}")

    def _update_count(self) -> None:
        n = len(self._checked)
        self._count_var.set(
            "All courts (no filter)" if n == 0 else f"{n} court(s) selected"
        )

    def _clear(self) -> None:
        self._checked.clear()
        self._refresh_glyphs()
        self._update_count()

    def _apply(self) -> None:
        self._on_apply(set(self._checked))
        self._win.destroy()
