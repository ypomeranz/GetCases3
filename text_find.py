"""Finding words in a text on screen."""

from __future__ import annotations

import bisect
import tkinter as tk
from tkinter import ttk
from typing import Optional

from reader_keys import bind_find_keys
from widgets import UI, ui_mini_button


def text_index_key(index: str) -> "tuple[int, int]":
    """A Text widget's "line.char" index as numbers, to sort and compare
    without asking Tk."""
    line, _, col = str(index).partition(".")
    return int(line), int(col or 0)


def find_pattern(needle: str) -> str:
    """*needle* as a Tk (Tcl) regular expression that matches it literally,
    save that each space matches an ordinary or a non-breaking one."""
    out = []
    for ch in needle:
        if ch in " \u00a0":
            out.append("[ \u00a0]")
        elif ch in "\\.^$*+?()[]{}|":
            out.append("\\" + ch)
        else:
            out.append(ch)
    return "".join(out)


class TextFinder:
    """Ctrl-F find bar for a Text widget: highlights every match, steps
    through them with Enter / Shift+Enter (also F3 / Shift+F3), and
    closes with Escape.  Case-insensitive plain-text search.

    ``bind_keys=False`` leaves the find accelerators alone, for a window that
    shows more than one kind of view and has to route them itself (the opinion
    reader, which switches between this text view and a PDF pane)."""

    def __init__(self, win: tk.Misc, txt: tk.Text,
                 before_widget: tk.Misc, bind_keys: bool = True) -> None:
        self._win, self._txt = win, txt
        self._before = before_widget
        self._visible = False
        self._matches: list[tuple[str, str]] = []
        self._cur = -1
        self._pending: Optional[str] = None  # debounce timer id
        self._tagging: Optional[str] = None  # the next batch of highlights

        txt.tag_configure("findmatch", background="#ffe58a")
        txt.tag_configure("findcur", background="#ff9f43")
        bar = self._bar = ttk.Frame(win)
        ttk.Label(bar, text="Find:").pack(side="left", padx=(8, 4))
        self._var = tk.StringVar()
        self._entry = ttk.Entry(bar, textvariable=self._var, width=28)
        self._entry.pack(side="left")
        ui_mini_button(bar, "▼", width=28,
                       command=lambda: self.step(+1)).pack(side="left", padx=2)
        ui_mini_button(bar, "▲", width=28,
                       command=lambda: self.step(-1)).pack(side="left")
        self._count_var = tk.StringVar()
        ttk.Label(bar, textvariable=self._count_var,
                  foreground=UI["muted"]).pack(side="left", padx=8)
        ui_mini_button(bar, "✕", width=28,
                       command=self.close).pack(side="right", padx=(0, 4))

        self._entry.bind("<Return>", lambda _e: self.step(+1))
        self._entry.bind("<Shift-Return>", lambda _e: self.step(-1))
        self._entry.bind("<KeyRelease>", self._on_key)
        self._entry.bind("<Escape>", lambda _e: self.close())
        if bind_keys:
            bind_find_keys(win, self.toggle,
                           lambda: self.step(+1), lambda: self.step(-1))
        win.bind("<Escape>", lambda _e: self.close() if self._visible
                 else None)

    def is_open(self) -> bool:
        return self._visible

    def toggle(self) -> None:
        """What the find key does: open the bar, or put away the one already
        showing.  The same key that asked for it takes it back."""
        if self._visible:
            self.close()
        else:
            self.open()

    def open(self) -> None:
        if not self._visible:
            # The find bar anchors above the text view.  When that view is hidden
            # — e.g. the opinion reader is showing its PDF instead, so the text
            # frame is pack_forget'd — there's nothing to find here, and packing
            # "before" an unpacked widget raises TclError.  Bail out quietly.
            try:
                if not self._before.winfo_ismapped():
                    return
                self._bar.pack(fill="x", padx=8, pady=(4, 0),
                               before=self._before)
            except tk.TclError:
                return
            self._visible = True
        self._entry.focus_set()
        self._entry.select_range(0, "end")
        if self._var.get():
            self.refresh()

    def close(self) -> None:
        if not self._visible:
            return
        self._bar.pack_forget()
        self._visible = False
        self._clear_tags()
        self._count_var.set("")
        self._txt.focus_set()

    def _clear_tags(self) -> None:
        if self._tagging is not None:
            try:
                self._win.after_cancel(self._tagging)
            except tk.TclError:
                pass
            self._tagging = None
        self._txt.tag_remove("findmatch", "1.0", "end")
        self._txt.tag_remove("findcur", "1.0", "end")

    #: Matches highlighted at a time.  A letter or two in a long opinion
    #: matches tens of thousands of times, and highlighting them all at once
    #: held the window up for half a second; a batch at a time, the reader
    #: types on in between.
    _TAG_BATCH = 2000

    def _highlight(self, spans: list) -> None:
        """Highlight *spans* (``[(start, end), …]``): the first batch now,
        the rest a batch at a time as the window has a moment."""
        batch, rest = spans[:self._TAG_BATCH], spans[self._TAG_BATCH:]
        self._tagging = None
        if batch:
            self._txt.tag_add("findmatch",
                              *(i for span in batch for i in span))
        if rest:
            try:
                self._tagging = self._win.after(
                    1, lambda: self._highlight(rest))
            except tk.TclError:
                pass

    def _on_key(self, event) -> None:
        if event.keysym in ("Return", "Escape", "F3"):
            return
        if self._pending:
            self._win.after_cancel(self._pending)
        self._pending = self._win.after(250, self.refresh)

    def refresh(self) -> None:
        """Re-run the search (also called after the text is re-rendered).

        The whole text is searched in one call to Tk, and what it finds is
        highlighted in one more.  A long opinion holds tens of thousands of
        matches for a letter or two, and asked for one at a time, each then
        tagged on its own, they froze the window: 13 seconds for "t" in Dred
        Scott, the first key typed."""
        self._pending = None
        if not self._visible:
            return
        self._clear_tags()
        self._matches, self._cur = [], -1
        needle = self._var.get()
        if not needle:
            self._count_var.set("")
            return
        txt = self._txt
        # A space typed finds a non-breaking one too, as the text binds a
        # section or paragraph sign to its number with one: "§ 1983", "¶ 12".
        spaced = " " in needle or "\u00a0" in needle
        if spaced:
            needle = find_pattern(needle)
        counts = tk.Variable(txt)
        args = ["-all", "-nocase", "-count", str(counts)]
        if spaced:
            args.append("-regexp")
        try:
            found = txt.tk.splitlist(txt.tk.call(
                txt._w, "search", *args, "--", needle, "1.0", "end"))
            lengths = txt.tk.splitlist(txt.tk.globalgetvar(str(counts)))
        except tk.TclError:
            found, lengths = (), ()
        # A match lies within its line (the needle has no newline), so its
        # end is so many index positions along that line.
        for start, length in zip(found, lengths):
            line, col = text_index_key(start)
            n = int(length)
            if n:
                self._matches.append((f"{line}.{col}", f"{line}.{col + n}"))
        if self._matches:
            # start at the first match at or below the current view
            top = text_index_key(txt.index("@0,0"))
            first = bisect.bisect_left(
                [text_index_key(s) for s, _e in self._matches], top)
            if first >= len(self._matches):
                first = 0
            # Those from the view on are highlighted first.
            self._highlight(self._matches[first:] + self._matches[:first])
            self._goto(first)
        else:
            self._count_var.set("no matches")

    def step(self, delta: int) -> None:
        if not self._visible:
            self.open()
            return
        if self._pending:
            # Enter pressed before typing paused: search for what was typed
            # (not step through what was found for the word before it).
            try:
                self._win.after_cancel(self._pending)
            except tk.TclError:
                pass
            self.refresh()
            return
        if not self._matches:
            self.refresh()
            return
        self._goto((self._cur + delta) % len(self._matches))

    def _goto(self, i: int) -> None:
        self._cur = i
        start, end = self._matches[i]
        txt = self._txt
        txt.tag_remove("findcur", "1.0", "end")
        txt.tag_add("findcur", start, end)
        txt.see(start)
        self._count_var.set(f"{i + 1} of {len(self._matches)}")
