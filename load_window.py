"""A document on its way: what it is doing — and, when it is slow, a window of
its own saying so, standing where the document will open."""

from __future__ import annotations

import re
import time
import tkinter as tk
from tkinter import ttk
from typing import Optional

from floating_pdf import FloatingPdfWindow
from widgets import (
    beside_geometry,
    ensure_modern_ttk_styles,
    toplevel_path,
    ui_button,
    ui_frame,
    ui_label,
    ui_toplevel,
    WM_GEOMETRY_RE,
)


def size_label(n: int) -> str:
    """"840 KB", "3.4 MB": a byte count as a reader reads one."""
    if n < 1_000_000:
        return f"{max(1, round(n / 1000))} KB"
    return f"{n / 1_000_000:.1f} MB"


class LoadWatch:
    """One document the reader asked for, on its way.

    Most arrive in a moment, and nothing of this is ever seen.  One still on
    its way after SLOW_MS gets a window of its own, standing where the
    document will open: what is being tried now and what has been tried
    already, how much of the file has come in and how long it has all taken.
    When the document arrives it opens in that window's place — at the size
    and spot the window has then, moved or not (see hand_off).  When nothing
    can be found the window says so, and why, so the reader knows to stop
    waiting; and "Stop waiting" gives the document up, letting go of
    anything that arrives for it afterwards.

    A load runs on a thread of its own, so a slow one holds nothing else up:
    the window it was asked for from goes on answering, and a link followed
    from there meanwhile gets a watch — and, if it is slow too, a window — of
    its own.  The window takes no focus from the one the reader is working
    in.

    Two phases.  First the pages ("scan"); a case with no scan anywhere then
    falls back to its text (see to_text), which a text window opening from
    the same window picks up (CourtListenerGUI.new_case_view_host) and a text
    lookup coming to nothing reports (CourtListenerGUI.end_text_load).

    ``step`` and ``received`` may be called from any thread (load_step,
    load_bytes); everything else belongs to the Tk thread.
    """

    # How long a load may take before its window shows: past what most cases
    # take to open (a second or two), so it does not flash up in front of
    # them, but soon enough that a slow one does not seem to have done nothing.
    SLOW_MS = 4000
    TEXT_PATIENCE_S = 90    # how long the text is waited for before saying so
    _SHOWN_STEPS = 6        # how many of the steps already taken are listed
    _BYTES_EVERY = 0.2      # seconds between updates of the byte count
    _CASCADE = 26           # px between the windows of loads under way at once
    _WRAP = 400             # px the window's lines wrap at

    def __init__(self, app, parent, label: str, *, cite: str = "") -> None:
        self._app = app
        self._root = app.root
        self.label = re.sub(r"\s+", " ", label or "").strip() or "the document"
        self.cite = cite
        # The window it was asked for from: where this one stands beside, and
        # how a text window opening from there is known to be this load's.
        self._parent = parent
        self.anchor_path = toplevel_path(parent)
        self.phase = "scan"
        self.done = False
        self.cancelled = False
        self.failed = False
        # Taken up by the text lookup it fell back to, which will say how
        # that ends (CourtListenerGUI.claim_text_load).
        self.claimed = False
        self._now = ""
        self._steps: list[str] = []
        self._bytes: "Optional[tuple[int, int]]" = None
        self._bytes_at = 0.0
        self._started = time.monotonic()
        self._text_since = 0.0
        self._win = None
        self._vars: dict = {}
        self._bar = None
        self._button = None
        self._tick_after = None
        self._timer = None
        try:
            self._timer = self._root.after(self.SLOW_MS, self._show)
        except (tk.TclError, RuntimeError):
            pass

    # --- reports from the load's own thread ---------------------------------

    def step(self, text: str) -> None:
        """What the load is trying now.  Any thread."""
        self._post(self._set_step, str(text))

    def received(self, done: int, total: int) -> None:
        """How much of the file has come in.  Any thread; at most a few
        updates a second go to the window, and always the last one."""
        now = time.monotonic()
        if not (total and done >= total) and now - self._bytes_at < self._BYTES_EVERY:
            return
        self._bytes_at = now
        self._post(self._set_bytes, int(done), int(total or 0))

    def _post(self, fn, *args) -> None:
        try:
            self._root.after(0, fn, *args)
        except (tk.TclError, RuntimeError):
            pass

    # --- the load's end, told on the Tk thread --------------------------------

    def to_text(self, reason: str) -> None:
        """No scan of the case could be found: the text is looked for instead,
        and this waits for that — for the text window it will open in this
        one's place, or the word that there is none."""
        if self.done:
            return
        self.phase = "text"
        self._text_since = time.monotonic()
        self._set_step(reason)

    def hand_off(self) -> "Optional[str]":
        """The document is opening: where it should open — this window's own
        geometry, when it is showing (None when it never was) — and this
        window goes."""
        geometry = None
        win = self._win
        if win is not None and not self.cancelled:
            try:
                if win.winfo_exists():
                    geometry = str(win.wm_geometry())
            except tk.TclError:
                geometry = None
        self._end()
        return geometry

    def finish(self) -> None:
        """The load is over, and has nothing to say."""
        self._end()

    def fail(self, message: str) -> None:
        """Nothing could be opened.  A window showing says so, and why, until
        the reader closes it.  One that never showed stays unshown, and the
        reader is told all the same (CourtListenerGUI._notify_lookup_miss):
        the status line of the window the load was asked for from was all
        that ever said it, and a citation clicked to nothing — tried on Google
        Scholar, static.case.law and CourtListener in turn — looked like a
        click that did nothing."""
        if self.done:
            return
        if self._win is None:
            self._end()
            notify = getattr(self._app, "_notify_lookup_miss", None)
            if notify is not None:
                text = f"Couldn't open {self.label}."
                if message:
                    text += f" {message}"
                try:
                    notify(text, self._parent)
                except tk.TclError:
                    pass
            return
        self.done = self.failed = True
        self._cancel_timers()
        self._unregister()
        if self._now and (not self._steps or self._steps[-1] != self._now):
            self._steps.append(self._now)
        self._now = message or f"{self.label} could not be found."
        self._bytes = None
        self._refresh()
        try:
            self._vars["elapsed"].set(f"Stopped after {self._spent()}.")
        except (KeyError, tk.TclError):
            pass

    # --- the window -----------------------------------------------------------

    def _geometry(self) -> str:
        """Where the document will open (see FloatingPdfWindow._beside),
        stepped down and across from any other load's window already there.
        Asked before the window is made (see beside_geometry)."""
        # Beside the window it was asked for from — the main window included,
        # as a viewer with no other anchor stands beside the application's
        # root — or, that window gone, beside the root.
        anchor = self._root
        try:
            parent = self._parent
            if parent is not None and parent.winfo_exists():
                anchor = parent.winfo_toplevel()
        except (AttributeError, tk.TclError):
            anchor = self._root
        spec = beside_geometry(
            self._root, anchor, FloatingPdfWindow._W, FloatingPdfWindow._H,
            FloatingPdfWindow._MIN_W, FloatingPdfWindow._MIN_H)
        showing = sum(1 for w in getattr(self._app, "_load_watches", ())
                      if w is not self and w._win is not None and not w.done)
        match = WM_GEOMETRY_RE.match(spec)
        if showing and match is not None:
            step = self._CASCADE * min(showing, 6)
            x = int(match.group(3).lstrip("+")) + step
            y = int(match.group(4).lstrip("+")) + step
            spec = f"{match.group(1)}x{match.group(2)}+{x}+{y}"
        return spec

    def _show(self) -> None:
        """The load has taken a while: give it a window, where the document
        will open — without taking the reader's focus from the window they
        are working in."""
        self._timer = None
        if self.done or self._win is not None:
            return
        try:
            had_focus = self._root.focus_get()
        except (KeyError, tk.TclError):
            had_focus = None
        try:
            # Placed before it is made: made first, it flashed up empty at
            # the system's default spot while its place was being found.
            spec = self._geometry()
            win = ui_toplevel(self._root)
            ensure_modern_ttk_styles(win)
            win.title(f"Opening {self.label}")
            win.geometry(spec)
            win.minsize(FloatingPdfWindow._MIN_W, FloatingPdfWindow._MIN_H)
            self._win = win
            self._build(win)
        except Exception as exc:      # no display, a theme that will not load
            print(f"[load] the status window could not open: {exc}")
            self._destroy_window()
            return
        try:
            win.protocol("WM_DELETE_WINDOW", self._stop_clicked)
            win.bind("<Escape>", lambda _e: self._stop_clicked())
        except tk.TclError:
            pass
        self._refresh()
        self._tick()
        if had_focus is not None:
            try:
                self._root.after(60, lambda: self._give_back_focus(had_focus))
            except tk.TclError:
                pass

    @staticmethod
    def _give_back_focus(widget) -> None:
        try:
            if widget.winfo_exists():
                widget.focus_force()
        except (AttributeError, tk.TclError):
            pass

    def _build(self, win) -> None:
        """What the window holds: the document's name, a progress bar, the
        step under way and those already taken, and one button."""
        for key in ("heading", "now", "bytes", "tried_head", "tried",
                    "footer", "elapsed"):
            self._vars[key] = tk.StringVar(master=win, value="")
        card = ui_frame(win)
        card.pack(fill="both", expand=True, padx=28, pady=(28, 16))

        def label(key, *, size=12, weight="normal", muted=True, pady=(0, 0)):
            lbl = ui_label(card, size=size, weight=weight, muted=muted,
                           anchor="w", textvariable=self._vars[key])
            try:
                lbl.configure(wraplength=self._WRAP, justify="left")
            except (tk.TclError, ValueError):
                pass
            lbl.pack(fill="x", pady=pady)
            return lbl

        label("heading")
        title = ui_label(card, text=self.label, size=15, weight="bold",
                         anchor="w")
        try:
            title.configure(wraplength=self._WRAP, justify="left")
        except (tk.TclError, ValueError):
            pass
        title.pack(fill="x", pady=(2, 16))
        self._bar = ttk.Progressbar(card, mode="indeterminate")
        self._bar.pack(fill="x", pady=(0, 10))
        self._bar.start(12)
        label("now", size=13, muted=False)
        label("bytes", pady=(2, 0))
        label("tried_head", pady=(16, 2))
        label("tried")
        label("footer", pady=(16, 0))
        label("elapsed", pady=(4, 0))
        row = ui_frame(win)
        row.pack(fill="x", side="bottom", padx=28, pady=(0, 20))
        self._button = ui_button(row, "Stop waiting",
                                 command=self._stop_clicked, width=130)
        self._button.pack(side="right")

    def _refresh(self) -> None:
        """Bring the window up to what is known."""
        if self._win is None:
            return
        v = self._vars
        try:
            if self.failed:
                v["heading"].set("Couldn't open")
                v["footer"].set("")
            elif self.phase == "text":
                v["heading"].set("Opening the text of")
                v["footer"].set("It will open here when it arrives.")
            else:
                v["heading"].set("Opening")
                v["footer"].set("It will open in this window as soon as it "
                                "arrives. Other links can be followed "
                                "meanwhile.")
            v["now"].set(self._now or "Getting started…")
            v["bytes"].set(self._bytes_text())
            tried = self._steps[-self._SHOWN_STEPS:]
            v["tried_head"].set("Tried so far" if tried else "")
            v["tried"].set("\n".join(f"•  {s}" for s in tried))
            self._sync_bar()
            if self._button is not None:
                self._button.configure(
                    text="Stop waiting" if self.phase == "scan"
                    and not self.done else "Close")
        except tk.TclError:
            pass

    def _bytes_text(self) -> str:
        if not self._bytes:
            return ""
        done, total = self._bytes
        if total > 0:
            pct = min(100, int(done * 100 / total))
            return f"{size_label(done)} of {size_label(total)} ({pct}%)"
        return f"{size_label(done)} so far"

    def _sync_bar(self) -> None:
        """Measured while a file of known size comes in; a busy bar while
        things are being looked for; none once there is nothing to wait
        for."""
        bar = self._bar
        if bar is None:
            return
        if self.failed:
            bar.stop()
            bar.pack_forget()
            return
        done, total = self._bytes or (0, 0)
        if total > 0:
            if str(bar.cget("mode")) != "determinate":
                bar.stop()
                bar.configure(mode="determinate", maximum=100)
            bar.configure(value=min(100, done * 100 / total))
        elif str(bar.cget("mode")) != "indeterminate":
            bar.configure(mode="indeterminate", value=0)
            bar.start(12)

    def _tick(self) -> None:
        """Once a second: how long it has been — and, a while into waiting
        for text, that it may not come."""
        self._tick_after = None
        if self._win is None or self.done:
            return
        try:
            self._vars["elapsed"].set(f"Working on it for {self._spent()}.")
        except tk.TclError:
            return
        if (self.phase == "text" and self._text_since
                and time.monotonic() - self._text_since > self.TEXT_PATIENCE_S
                and not self._now.startswith("Still waiting")):
            self._set_step("Still waiting — the text may not be available "
                           "anywhere.")
        try:
            # On the root, like every timer here: Tkinter keeps an after()
            # callback's name on the widget that set it, and one cancelled
            # through another widget is left there, to fail that widget's
            # destroy() — and the app's, quitting with the window up.
            self._tick_after = self._root.after(1000, self._tick)
        except tk.TclError:
            pass

    def _spent(self) -> str:
        """How long the load has taken: "12 s", "1 min 5 s"."""
        mins, secs = divmod(int(time.monotonic() - self._started), 60)
        return f"{mins} min {secs} s" if mins else f"{secs} s"

    def _set_step(self, text: str) -> None:
        if self.done or not text or text == self._now:
            return
        if self._now and (not self._steps or self._steps[-1] != self._now):
            self._steps.append(self._now)
        self._now = text
        self._bytes = None
        self._refresh()

    def _set_bytes(self, done: int, total: int) -> None:
        if self.done:
            return
        self._bytes = (done, total)
        if self._win is not None:
            try:
                self._vars["bytes"].set(self._bytes_text())
                self._sync_bar()
            except tk.TclError:
                pass

    def _stop_clicked(self) -> None:
        """"Stop waiting" — the document is given up, and anything arriving
        for it let go — or, once there is nothing left to wait for (a
        failure, or a text that opens in a window of its own either way),
        "Close"."""
        if self.phase == "scan" and not self.done:
            self.cancelled = True
        self._end()

    # --- bookkeeping ----------------------------------------------------------

    def _end(self) -> None:
        self.done = True
        self._cancel_timers()
        self._destroy_window()
        self._unregister()

    def _cancel_timers(self) -> None:
        for name in ("_timer", "_tick_after"):
            after_id = getattr(self, name)
            setattr(self, name, None)
            if after_id is None:
                continue
            try:
                self._root.after_cancel(after_id)
            except (tk.TclError, ValueError):
                pass

    def _destroy_window(self) -> None:
        win, self._win = self._win, None
        self._bar = self._button = None
        if win is not None:
            try:
                win.destroy()
            except tk.TclError:
                pass

    def _unregister(self) -> None:
        ended = getattr(self._app, "_load_watch_ended", None)
        if ended is not None:
            ended(self)
