"""The keys that scroll, page and search in every window that shows a document."""

from __future__ import annotations

import sys
import tkinter as tk


def widget_accepts_typing(widget) -> bool:
    """True when *widget* is a focused input that consumes typed characters.

    Single-key window shortcuts (e.g. "s" to toggle the side panel) must yield
    to the keyboard while the user is typing in an entry, the Find bar, or an
    editable text box.  Disabled and read-only fields don't take typing, so a
    shortcut is free to fire while they hold focus.
    """
    if widget is None:
        return False
    try:
        cls = widget.winfo_class()
    except tk.TclError:
        return False
    if cls in ("Entry", "TEntry", "Text", "Spinbox", "TSpinbox", "TCombobox"):
        try:
            state = str(widget.cget("state"))
        except tk.TclError:
            state = "normal"
        return state not in ("disabled", "readonly")
    # CustomTkinter wraps its inputs (CTkEntry / CTkTextbox); the inner tk
    # widget usually holds focus, but match the wrapper name defensively.
    return cls.endswith("Entry") or cls.endswith("Textbox")


def typing_in(win: tk.Misc) -> bool:
    """Whether the user is typing in a field of the window *win*."""
    try:
        return widget_accepts_typing(win.focus_get())
    except (KeyError, tk.TclError):     # KeyError: a menu tkinter can't name
        return False


def reader_scroll_key_owns(widget) -> bool:
    """Whether a reader may consume an arrow key from the focused *widget*.

    Arrow keys belong to text fields, selectors, lists, trees, scales, and
    scrollbars when one of those has focus.  Buttons, labels, the document
    surface, and the window itself have no useful arrow-key action, so the
    visible reader may use them to scroll — and, Left and Right, to turn the
    pages of a PDF.
    """
    try:
        cls = str(widget.winfo_class() or "").lower()
    except Exception:
        return True
    return not any(name in cls for name in (
        "entry", "spinbox", "combobox", "listbox", "treeview",
        "scale", "scrollbar",
    ))


def bind_reader_scroll_keys(win: tk.Misc, scroll_cb) -> None:
    """Route Up/Down to a reader's visible text or PDF surface.

    ``scroll_cb`` receives ``-1`` for Up and ``+1`` for Down.  Returning
    ``False`` means there is not yet a surface to scroll (for example while a
    PDF is loading), in which case the key is left alone.
    """
    def handler(event, direction: int):
        if not reader_scroll_key_owns(getattr(event, "widget", None)):
            return None
        # A secondary Text widget in the same reader (such as the case-details
        # panel) should scroll itself rather than the main opinion behind it.
        target = getattr(event, "widget", None)
        try:
            if str(target.winfo_class()).lower() == "text":
                target.yview_scroll(direction, "units")
                return "break"
        except (AttributeError, tk.TclError):
            pass
        try:
            handled = scroll_cb(direction)
        except tk.TclError:
            return None
        return None if handled is False else "break"

    win.bind(
        "<KeyPress-Up>",
        lambda event: handler(event, -1),
        add="+",
    )
    win.bind(
        "<KeyPress-Down>",
        lambda event: handler(event, 1),
        add="+",
    )


def bind_reader_page_keys(win: tk.Misc, turn_cb) -> None:
    """Route Left/Right to the pages of the PDF a window is showing.

    ``turn_cb`` receives ``-1`` for Left and ``+1`` for Right, and returns
    ``False`` when there is no PDF on screen to turn — a window on its text
    side, or one whose scan has not arrived yet — in which case the key is
    left alone.  It is left alone for a text widget with the keyboard as well:
    there the arrows are the caret's, and a reader moving through a quotation
    would not thank us for turning the page under them.
    """
    def handler(event, direction: int):
        widget = getattr(event, "widget", None)
        if not reader_scroll_key_owns(widget):
            return None
        try:
            if str(widget.winfo_class()).lower() == "text":
                return None
        except (AttributeError, tk.TclError):
            pass
        try:
            handled = turn_cb(direction)
        except tk.TclError:
            return None
        return None if handled is False else "break"

    win.bind("<KeyPress-Left>", lambda event: handler(event, -1), add="+")
    win.bind("<KeyPress-Right>", lambda event: handler(event, 1), add="+")


def forward_wheel(widget: tk.Misc, target: tk.Misc) -> None:
    """Have the mouse wheel over *widget* — a margin beside *target* —
    scroll *target*, by exactly what its own bindings scroll it: the event is
    generated on it.  <MouseWheel> on Windows and macOS, buttons 4 and 5 on
    X11."""
    def wheel(event):
        try:
            target.event_generate("<MouseWheel>", delta=event.delta)
        except tk.TclError:
            pass
        return "break"

    def button(number: int):
        def press(_event):
            try:
                target.event_generate(f"<Button-{number}>")
            except tk.TclError:
                pass
            return "break"
        return press

    widget.bind("<MouseWheel>", wheel, add="+")
    widget.bind("<Button-4>", button(4), add="+")
    widget.bind("<Button-5>", button(5), add="+")


def bind_text_scroll_keys(win: tk.Misc, txt: tk.Text, scroll_cb=None,
                          window_keys: bool = True) -> None:
    """Give a reader Text widget and its surrounding window Up/Down scrolling.

    ``window_keys=False`` binds the Text alone, for an opinion embedded in a
    window that routes the arrow keys itself because it has a second surface to
    send them to (the floating PDF viewer's text mode; see
    ``_FloatingPdfWindow``).
    """
    def scroll_text(direction: int) -> bool:
        txt.yview_scroll(direction, "units")
        return True

    # The widget-level binding runs before Tk's Text class binding, preventing
    # an editable insertion cursor from moving as a side effect.  The window
    # binding below covers clicks that left focus on a toolbar button.
    txt.bind(
        "<KeyPress-Up>",
        lambda _event: scroll_text(-1) and "break",
        add="+",
    )
    txt.bind(
        "<KeyPress-Down>",
        lambda _event: scroll_text(1) and "break",
        add="+",
    )
    if window_keys:
        bind_reader_scroll_keys(win, scroll_cb or scroll_text)


def accel_sequences(*keys: str) -> tuple:
    """The event patterns for Ctrl+*key* — and, on macOS only, Cmd+*key*.

    ``<Command-…>`` must never be bound off macOS.  Tk aliases ``Command`` to
    ``Mod1``, and Tk's Windows port sets Mod1 from the **Num Lock** toggle
    (``TkWinGetModifierState`` in tkWinX.c), so on a Windows keyboard with Num
    Lock on — the usual state — *every* plain keypress arrives carrying Mod1.
    A ``<Command-s>`` binding then matches a bare "s" and, being the more
    specific pattern, out-scores the window's own ``<KeyPress-s>``: the case
    saved itself instead of opening the panel beside it, and a bare "w" closed
    the window.  Binding the Mac patterns only where Cmd exists is the fix, and
    costs a Mac keyboard nothing.
    """
    seqs = [f"<Control-{key}>" for key in keys]
    if sys.platform == "darwin":
        seqs.extend(f"<Command-{key}>" for key in keys)
    return tuple(seqs)


def bind_find_keys(win: tk.Misc, open_cb, next_cb, prev_cb) -> None:
    """Bind the find accelerators a reader would actually press.

    Ctrl-F / F3 / Shift-F3 everywhere.  On macOS the find key is Cmd-F, not
    Ctrl-F, and Tk does not fold the two — a Ctrl-F-only binding leaves a Mac
    keyboard with no way into the find bar at all — so Cmd-F and the Mac
    find-again pair Cmd-G / Cmd-Shift-G are bound alongside it.
    """
    def wrap(cb):
        def handler(_e=None):
            cb()
            return "break"
        return handler

    win.bind("<Control-f>", wrap(open_cb))
    win.bind("<F3>", wrap(next_cb))
    win.bind("<Shift-F3>", wrap(prev_cb))
    if sys.platform == "darwin":
        win.bind("<Command-f>", wrap(open_cb))
        win.bind("<Command-g>", wrap(next_cb))
        # Shift turns the keysym into "G"; bind both spellings so the pattern
        # matches whichever the Tk build reports.
        win.bind("<Command-Shift-G>", wrap(prev_cb))
        win.bind("<Command-Shift-g>", wrap(prev_cb))
