"""Room in an opinion's window for the side panel."""

from __future__ import annotations

import re
import tkinter as tk
from typing import Callable, Optional

from view_hosts import EmbeddedCaseHost
from widgets import work_area

_MIN_WIDTH = 430


def when_resized(win: tk.Misc, target: Optional[int],
                 done: Callable[[], None], tries: int = 20,
                 step_ms: int = 15) -> None:
    """Call *done* once *win* is *target* pixels wide — or after a moment,
    should the window manager decline to make it so.

    A new window size is recorded before its children are laid out again, and
    the re-layout is only queued; packing a panel in between would have it
    share out the *old* width.  So the pending layout is flushed first, which
    is safe while the caller holds what is beside the panel at its width."""
    def finish() -> None:
        try:
            win.update_idletasks()
        except tk.TclError:
            pass
        done()

    def check(n: int = 0) -> None:
        try:
            landed = target is None or abs(win.winfo_width() - target) <= 2
        except tk.TclError:
            return
        if landed or n >= tries:
            finish()
            return
        try:
            win.after(step_ms, check, n + 1)
        except tk.TclError:
            pass

    try:
        win.after(1, check)
    except tk.TclError:
        finish()


class PanelRoom:
    """Opens and closes the side panel of *win* without re-wrapping the
    opinion: the window grows by the panel's *width* when it opens and
    shrinks back when it closes.

    Tk applies a pack change and a window resize in separate layout passes,
    and a window manager answers a resize request in its own time.  So
    *holder*, the frame the opinion is in, is held at its width across both;
    otherwise it is given the panel's width in between, and the whole text is
    re-wrapped and repainted, twice, on every toggle.

    ``show(on)`` packs or unpacks the panel itself, and ``on_released()`` is
    called when *holder* follows the window's width again."""

    def __init__(self, win: tk.Misc, holder: tk.Misc, width: int,
                 show: Callable[[bool], None],
                 on_released: Callable[[], None]) -> None:
        self._win = win
        self._holder = holder
        self._width = width
        self._show = show
        self._on_released = on_released

    def set(self, on: bool) -> None:
        """Open the panel, or close it."""
        if not self._hold():
            # Nowhere to grow: the panel takes its width from the opinion.
            self._show(on)
            return
        if on:
            when_resized(self._win, self._resize(+1), self._fill)
        else:
            self._show(False)
            when_resized(self._win, self._resize(-1), self._release)

    def _fill(self) -> None:
        """Put the panel in the column the window has grown by."""
        self._show(True)
        self._release()

    def _hold(self) -> bool:
        """Hold the opinion at the width it has now.  False when the window
        cannot grow, and there is nothing to protect it from."""
        if not self._can_grow():
            return False
        holder = self._holder
        try:
            width = holder.winfo_width()
            if width <= 1:
                return False        # not laid out yet; nothing to hold
            holder.configure(width=width)
            holder.pack_propagate(False)
            holder.pack_configure(expand=False)
        except tk.TclError:
            return False
        return True

    def _release(self) -> None:
        """Let the opinion follow the window's width again.  Its share is what
        it was held at — the window grew by exactly the panel — so this
        changes nothing on screen."""
        holder = self._holder
        try:
            holder.pack_propagate(True)
            holder.pack_configure(expand=True)
            holder.configure(width=0)   # back to taking what pack gives it
        except tk.TclError:
            pass
        self._on_released()

    def _can_grow(self) -> bool:
        """Whether the window has room to widen at all: not when it is a frame
        in another window, whose size is not one view's to change, nor when
        it is maximized."""
        return not (isinstance(self._win, EmbeddedCaseHost)
                    or self._is_maximized())

    def _is_maximized(self) -> bool:
        """Maximized, or already as wide as the desktop.  Window managers
        disagree about how they say so, so all three answers are consulted."""
        win = self._win
        try:
            if str(win.state()) == "zoomed":       # Windows
                return True
        except (AttributeError, tk.TclError):
            pass
        try:
            if bool(win.attributes("-zoomed")):    # X11
                return True
        except (AttributeError, tk.TclError, TypeError):
            pass
        try:                                       # macOS says neither
            _left, _top, work_w, _work_h = work_area(win)
            return win.winfo_width() >= work_w - 16
        except (AttributeError, tk.TclError):
            return False

    def _resize(self, delta: int) -> Optional[int]:
        """Widen the window by the panel's width (*delta* 1) or narrow it (-1),
        and say how wide it was asked to be, or None if it was not asked.

        Growing past the right edge of the desktop is allowed: the reader can
        move the window, which beats re-flowing the opinion under them."""
        win = self._win
        try:
            # The window manager's own geometry string round-trips exactly;
            # rebuilding one from winfo_x/y drifts by the title bar on some
            # window managers.
            spec = str(win.wm_geometry())
            width = win.winfo_width()
        except (AttributeError, tk.TclError):
            return None
        match = re.match(r"^(\d+)x(\d+)([+-]\d+[+-]\d+)$", spec)
        if not match or width <= 1:
            return None
        height, position = match.group(2), match.group(3)
        wanted = max(_MIN_WIDTH, width + delta * self._width)
        if wanted == width:
            return None
        try:
            win.geometry(f"{wanted}x{height}{position}")
        except tk.TclError:
            return None
        return wanted
