"""Spotlight's results on screen: the dropdown under its search field.

:class:`ResultsView` draws the rows and the status line beneath them, fits the
popup to them, and turns the keys and the pointer into the row picked.  What
the rows are, and in what order, is :mod:`spotlight_rows`'s to say; what a row
opens, and what else Return does, is the caller's.
"""

from __future__ import annotations

import tkinter as tk
from tkinter import ttk

import widgets
from court_catalog import COURT_BLUEBOOK, court_as_of
from court_hints import SCOTUS_COURT_ID
from spotlight_list import SpotlightList
from widgets import UI, ctk, ui_font

#: How long a row must have been picked, in ms, before it is taken for the one
#: the reader means to open (see ResultsView's *rested*).
DWELL_MS = 350


def badge_color(court_id: str) -> str:
    """Badge colour: the Supreme Court gets the deep navy accent, every
    other court a quieter slate, so SCOTUS results stand out at a glance."""
    return UI["badge"] if court_id == SCOTUS_COURT_ID else UI["badge_alt"]


def badge_text(court_id: str, decided: str = "") -> str:
    """Badge text for a court id, or the placeholder when none is known.  A
    court no id is known for may be given as the Bluebook has it, "N.Y. Ch.".
    *decided*, the case's year or day, is for a court that has changed its
    name since."""
    if court_id == SCOTUS_COURT_ID:
        return "SCOTUS"
    if court_id == "engrep":
        return "Eng. Rep."
    if not court_id:
        return "?"
    return court_as_of(COURT_BLUEBOOK.get(
        court_id, court_id if "." in court_id else court_id.upper()), decided)


def detail_text(cite: str, source: str) -> str:
    """A row's right-hand text: its citation, then the source it is from."""
    separator = "  ·  " if widgets.CTK_AVAILABLE else "  — "
    return separator.join(filter(None, (cite, source)))


class ResultsView:
    """The dropdown one search fills.

    *keys* is what the field does with Return, Up and Down, which the
    dropdown takes over.  ``open_row(row)`` opens the row picked; ``submit()`` is Return pressed
    with none picked, the field read afresh; ``rested(row)`` hears of a row
    the pointer or the arrow keys have stayed on for DWELL_MS."""

    def __init__(self, popup: tk.Toplevel, border, entry, query: str,
                 status: str, *, keys, open_row, submit, rested) -> None:
        self._popup = popup
        self._keys = keys
        # What is put off is put off on the main window: a call left waiting on
        # a window since closed is an error.
        self._root = popup.nametowidget(".")
        self._entry = entry
        self._query = query
        self._open_row = open_row
        self._submit = submit
        self._rested = rested

        self._selected = -1
        self._hovered = -1
        # The text the arrow keys were last used over (see _on_return).
        self._navigated_text = query
        self._resize_pending = None
        self._rest_pending = None

        # The dropdown grows to fit its results, then stops at the bottom of
        # the screen and scrolls.  A common caption spans many jurisdictions
        # and the court hierarchy can return a dozen rows, so a long list must
        # stay reachable by wheel or arrow keys instead of spilling off-screen.
        self._width = 600 if widgets.CTK_AVAILABLE else 580
        self._left = (popup.winfo_screenwidth() - self._width) // 2
        self._top = popup.winfo_screenheight() // 3
        self._max_height = popup.winfo_screenheight() - self._top - 40
        # The popup's height less the list's, measured once the status line is
        # in: the list's height is a sum, so a row streaming in costs
        # arithmetic rather than a layout pass of the whole popup.
        self._chrome_height = 0

        self._build(border, status)
        self._bind()
        try:
            popup.update_idletasks()
            self._chrome_height = (border.winfo_reqheight()
                                   - self._canvas.winfo_reqheight())
        except tk.TclError:
            pass
        self._fit()

    def _build(self, border, status: str) -> None:
        """The rows are drawn on one canvas (see SpotlightList), which scrolls
        when the list outgrows the screen; the status stays pinned at the
        bottom of the frame, so the rows above it stay put as they stream
        in."""
        if widgets.CTK_AVAILABLE:
            background = UI["window"]
            self.frame = ctk.CTkFrame(border, fg_color=background)
            self.frame.pack(fill="both", expand=True, padx=2, pady=(0, 8))
        else:
            background = "#f0f0f0"
            self.frame = tk.Frame(border, bg=background)
            self.frame.pack(fill="both", expand=True, padx=2, pady=(0, 2))

        area = tk.Frame(self.frame, bg=background)
        area.pack(side="top", fill="both", expand=True)
        self._list = SpotlightList(area, width=self._width - 4)
        self._canvas = self._list.canvas
        self._scrollbar = ttk.Scrollbar(
            area, orient="vertical", command=self._canvas.yview,
        )
        self._canvas.configure(yscrollcommand=self._scrollbar.set)
        self._canvas.pack(side="left", fill="both", expand=True)

        if widgets.CTK_AVAILABLE:
            self._status = ctk.CTkLabel(
                self.frame, text=status, fg_color="transparent",
                text_color=UI["muted"], font=ui_font(11), anchor="w",
            )
            self._status.pack(side="bottom", fill="x", padx=14, pady=(6, 8))
        else:
            self._status = tk.Label(
                self.frame, text=status, bg=background, fg="#999999",
                font=("TkDefaultFont", 8), anchor="w",
            )
            self._status.pack(side="bottom", fill="x", padx=8, pady=(4, 4))

    def _bind(self) -> None:
        # Wheel scrolling; covers Windows/macOS (<MouseWheel>) and X11
        # (<Button-4/5>).
        canvas = self._canvas
        canvas.bind("<MouseWheel>", lambda e: self._wheel(
            -1 if getattr(e, "delta", 0) > 0 else 1))
        canvas.bind("<Button-4>", lambda _e: self._wheel(-1))
        canvas.bind("<Button-5>", lambda _e: self._wheel(1))
        canvas.bind("<Motion>", self._on_motion)
        canvas.bind("<Leave>", self._on_leave)
        canvas.bind("<Button-1>", self._on_click)
        # Taken over in the popup's one set of key bindings, not bound again:
        # a CTkEntry adds every binding to those before it.
        self._keys.update({
            "<Return>": self._on_return,
            "<Up>": lambda _e: self._on_arrow(-1),
            "<Down>": lambda _e: self._on_arrow(1),
        })

    # -- what the rows say ------------------------------------------------

    @property
    def rows(self) -> "list[dict]":
        """The rows shown, top to bottom; a caller may keep its own keys on
        them."""
        return self._list.rows

    def exists(self) -> bool:
        """Whether the popup is still up.  Tk thread only."""
        try:
            return bool(self._popup.winfo_exists())
        except tk.TclError:
            return False

    def add(self, court: str, color: str, name: str, detail: str, *,
            snippet: str = "", year: str = "") -> dict:
        """Put a row at the bottom of the list, and return it."""
        row = self._list.add(court, color, name, detail, snippet=snippet,
                             year=year)
        self._fit_soon()
        return row

    def update(self, row: dict, **changes) -> None:
        """Change what *row* says, where it stands (see
        SpotlightList.update)."""
        self._list.update(row, **changes)

    def set_status(self, text: str) -> None:
        try:
            self._status.configure(text=text)
        except tk.TclError:
            pass

    # -- the popup's size -------------------------------------------------

    def _fit(self) -> None:
        """Grow the popup to fit the rows, capped at the screen bottom; past
        the cap the viewport holds its height and the extra rows scroll."""
        canvas, scrollbar = self._canvas, self._scrollbar
        try:
            content = self._list.content_height()
            canvas.configure(scrollregion=(0, 0, self._width, content))
            height = self._chrome_height + max(1, content)
            if height <= self._max_height:
                canvas.configure(height=max(1, content))
                if scrollbar.winfo_ismapped():
                    scrollbar.pack_forget()
                canvas.yview_moveto(0.0)
            else:
                height = self._max_height
                canvas.configure(height=max(self._list.unit,
                                            height - self._chrome_height))
                if not scrollbar.winfo_ismapped():
                    scrollbar.pack(side="right", fill="y")
            self._popup.geometry(
                f"{self._width}x{height}+{self._left}+{self._top}")
        except tk.TclError:
            pass

    def _fit_soon(self) -> None:
        """_fit once for a burst of rows, not once a row: a source answers
        with several at a time, and every resize of the popup repaints the
        whole window."""
        if self._resize_pending is not None:
            return

        def run() -> None:
            self._resize_pending = None
            self._fit()

        try:
            self._resize_pending = self._root.after(15, run)
        except tk.TclError:
            pass

    # -- picking a row ----------------------------------------------------

    def _wheel(self, direction: int) -> None:
        try:
            self._canvas.yview_scroll(direction, "units")
        except tk.TclError:
            pass

    def _select(self, index: int) -> None:
        """Highlight row *index*, and say so if it is still the one picked a
        moment from now."""
        self._selected = index
        self._list.select(index)
        try:
            if self._rest_pending is not None:
                self._root.after_cancel(self._rest_pending)
            self._rest_pending = self._root.after(
                DWELL_MS, self._report_rest, index)
        except (tk.TclError, ValueError):
            self._rest_pending = None

    def _report_rest(self, index: int) -> None:
        self._rest_pending = None
        if self._selected == index and 0 <= index < len(self.rows):
            self._rested(self.rows[index])

    def _scroll_into_view(self, index: int) -> None:
        """Keep the keyboard-selected row visible as Up/Down move past the
        edge of the scrolling viewport."""
        canvas = self._canvas
        try:
            total = max(1, self._list.content_height())
            top, bottom = self._list.row_bounds(index)
            view_top = canvas.canvasy(0)
            view_height = int(canvas.cget("height"))
            if top < view_top:
                canvas.yview_moveto(top / total)
            elif bottom > view_top + view_height:
                canvas.yview_moveto(max(0.0, bottom - view_height) / total)
        except tk.TclError:
            pass

    # Hovering a row selects it, so mouse and keyboard share one highlight
    # and a click always opens the row under the pointer.  Selected when
    # the pointer moves onto a row (from another, a gap or outside the
    # list), so a mouse merely nudged within a row leaves a row picked
    # with the arrow keys alone.
    def _on_motion(self, event) -> None:
        index = self._list.index_at(event.y)
        if index == self._hovered:
            return
        self._hovered = index
        if index >= 0:
            self._select(index)

    def _on_leave(self, _event=None) -> None:
        self._hovered = -1

    def _on_click(self, event) -> None:
        index = self._list.index_at(event.y)
        if 0 <= index < len(self.rows):
            self._open_row(self.rows[index])

    def _on_arrow(self, step: int) -> None:
        if not self.rows:
            return
        self._navigated_text = self._entry.get().strip()
        index = max(0, min(self._selected + step, len(self.rows) - 1))
        self._select(index)
        self._scroll_into_view(index)

    def _on_return(self, _event=None) -> None:
        """Open the highlighted row, or run what has been typed since.

        Return opens the row only while the entry still shows the text these
        results answered — or the text as it stood when the user last pressed
        Up/Down (a deliberate signal they're choosing among the rows on
        screen, even mid-edit).  Once the text is changed without arrow
        navigation, Return runs a fresh search instead; only a mouse click (or
        renewed Up/Down) picks from the now-stale list.  This keeps a row the
        pointer happened to pass over (hover selects) from hijacking a
        re-typed search."""
        typed = self._entry.get().strip()
        if (0 <= self._selected < len(self.rows)
                and typed in (self._query, self._navigated_text)):
            self._open_row(self.rows[self._selected])
        else:
            self._submit()
