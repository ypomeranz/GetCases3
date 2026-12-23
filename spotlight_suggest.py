"""The cases Spotlight suggests while its query is still being typed.

A list under the search field, refreshed at each keystroke from an index on
this machine (:mod:`scotus_index`): nothing is sent anywhere.  It never
changes what Return does to the words typed — they are searched for, or opened
as a citation, as if there were no list — unless the reader has picked a
suggestion with the arrow keys, which Return then opens.  Tab puts the picked
one's name in the field (the first one's, if none is picked); a click opens
one.
"""

from __future__ import annotations

import tkinter as tk
from typing import Callable, Sequence


class SuggestionPanel:
    """*suggest* gives the cases for a text; *open_case* opens one, and
    *fill* puts one's name in the field.  *make_list* makes the row list (the
    app's _SpotlightList) in a frame, and *row* says what a case's row shows,
    as that list's ``add`` takes it.  *resize* fits the popup to the height
    of the list, 0 when there is none."""

    def __init__(self, parent: tk.Misc, *,
                 suggest: "Callable[[str], Sequence]",
                 open_case: Callable, fill: Callable, row: Callable,
                 make_list: Callable, resize: "Callable[[int], None]",
                 background: str = "", pack: "dict | None" = None) -> None:
        self._parent = parent
        self._suggest = suggest
        self._open_case = open_case
        self._fill = fill
        self._row = row
        self._make_list = make_list
        self._resize = resize
        self._background = background
        self._pack = pack or {"fill": "both", "expand": True}
        self._frame = None
        self._list = None
        self.cases: list = []
        self.picked = -1        # by the arrow keys, not the pointer

    def show_for(self, text: str) -> None:
        """Suggest for *text*, the whole of what is typed."""
        cases = list(self._suggest(text)) if text.strip() else []
        if cases == self.cases:
            self._pick(-1)
            return
        self.cases = cases
        self.picked = -1
        if not cases:
            self.hide()
            return
        try:
            rows = self._fresh_list()
            for case in cases:
                rows.add(**self._row(case))
            height = rows.content_height()
            rows.canvas.configure(height=max(1, height))
            self._resize(height)
        except tk.TclError:
            pass                # the popup was closed under it

    def hide(self) -> None:
        """Take the list down and give the popup its own height back."""
        self.cases = []
        self.picked = -1
        frame, self._frame, self._list = self._frame, None, None
        if frame is None:
            return
        try:
            frame.destroy()
            self._resize(0)
        except tk.TclError:
            pass

    def _fresh_list(self):
        if self._frame is None:
            self._frame = tk.Frame(self._parent, bg=self._background or None)
            self._frame.pack(**self._pack)
            self._list = self._make_list(self._frame)
            canvas = self._list.canvas
            canvas.pack(fill="both", expand=True)
            canvas.bind("<Motion>", lambda e: self._list.select(
                self._list.index_at(e.y)))
            canvas.bind("<Leave>", lambda _e: self._list.select(self.picked))
            canvas.bind("<Button-1>", self._clicked)
        else:
            self._list.clear()
        return self._list

    # -- choosing one ---------------------------------------------------------

    def _pick(self, idx: int) -> None:
        self.picked = idx
        if self._list is not None:
            self._list.select(idx)

    def move(self, step: int) -> bool:
        """Pick the next suggestion down (1) or up (-1; past the first, none:
        back to the words typed).  False when there are none to pick."""
        if not self.cases:
            return False
        self._pick(max(-1, min(self.picked + step, len(self.cases) - 1)))
        return True

    def open_picked(self) -> bool:
        """Open the suggestion picked; False when none is."""
        if not 0 <= self.picked < len(self.cases):
            return False
        self._open_case(self.cases[self.picked])
        return True

    def fill_in(self) -> bool:
        """Put the picked suggestion, or the first, in the field."""
        if not self.cases:
            return False
        self._fill(self.cases[max(0, self.picked)])
        return True

    def _clicked(self, event) -> None:
        idx = self._list.index_at(event.y)
        if 0 <= idx < len(self.cases):
            self._open_case(self.cases[idx])
