"""The strip beside a document that shows its parts — majority, concurrence,
dissent — and the name shown over the page when one is jumped to."""

from __future__ import annotations

import tkinter as tk
from typing import Optional


# The color of each part of an opinion.  The text view takes its headings and
# part map from these too, so the strip reads identically beside a PDF and
# beside the CourtListener/Scholar text.  The Android app has the same ones.
PDF_PART_COLORS = {
    "syllabus": "#6b665d",
    "majority": "#1f4e8c",      # blue
    "concurrence": "#2f7d4f",   # green
    "dissent": "#b3452e",       # brick red
    "separate": "#7a7365",      # neutral: role is not reliably known
}


def wash_hex(color: str, toward_white: float) -> str:
    """*color* blended ``toward_white`` (0..1) — a pale version of a part's own
    color, for a band that has to stay behind the marker drawn on top of it."""
    text = (color or "").lstrip("#")
    try:
        rgb = [int(text[i:i + 2], 16) for i in (0, 2, 4)]
    except (ValueError, IndexError):
        return "#eeeeee"
    f = max(0.0, min(1.0, toward_white))
    return "#" + "".join(
        f"{int(round(v + (255 - v) * f)):02x}" for v in rgb
    )


def rail_bands(tops, height: float, min_h: float) -> list:
    """``[(top, bottom), …]`` for the bands of a parts rail *height* px tall:
    each writing's band runs from where it begins (*tops*, in rail px) to
    where the next one does, and the last to the foot of the rail.

    None is left thinner than *min_h*, so a short writing — a paragraph of
    concurrence between two long opinions, or a dissent of a page at the very
    end — still gives the pointer something to land on.  The room comes out
    of its neighbours: the bands are pushed apart down the rail, then packed
    back up from its foot where that has carried the last of them off the
    end.  A rail too short to give every band *min_h* shares it out evenly."""
    count = len(tops)
    if not count:
        return []
    height = float(height)
    first = max(0.0, min(height, float(tops[0])))
    min_h = max(0.0, min(float(min_h), (height - first) / count))
    edges = [first]
    edges += [max(first, min(height, float(top))) for top in tops[1:]]
    edges.append(height)
    for i in range(1, count):
        edges[i] = max(edges[i], edges[i - 1] + min_h)
    for i in range(count - 1, 0, -1):
        edges[i] = min(edges[i], edges[i + 1] - min_h)
    return list(zip(edges, edges[1:]))


def blend_hex(color: str, toward: str, f: float) -> str:
    """*color* mixed *f* (0..1) of the way to *toward* — the step a fading
    name takes back toward the page it is drawn over."""
    def rgb(text: str, fallback: list) -> list:
        text = (text or "").lstrip("#")
        try:
            return [int(text[i:i + 2], 16) for i in (0, 2, 4)]
        except (ValueError, IndexError):
            return fallback
    a = rgb(color, [102, 102, 102])
    b = rgb(toward, [255, 255, 255])
    f = max(0.0, min(1.0, f))
    return "#" + "".join(
        f"{int(round(v + (w - v) * f)):02x}" for v, w in zip(a, b)
    )


class PartNameFlash:
    """The writers' names beside the scrollbar, for as long as it is in use.

    The parts rail says in colour where each writing begins, but not whose it
    is.  Taking the pointer to the scrollbar — or to the rail beside it —
    names them all at once: each surname in caps, in its part's own colour,
    set against the band that writing starts at, so a reader reaching for the
    thumb can aim for THOMAS rather than for "the red one".  They stay for as
    long as the pointer is there or the thumb is held, then fade out a moment
    after it leaves and give the page back to the opinion.

    ``rows()`` is read at flash time and answers ``[(y, name, colour), …]`` —
    each writing's name and where it begins, in the coordinates of the strip
    ``anchor()`` returns (the rail, which comes and goes with the parts).
    """

    _FONT = ("TkDefaultFont", 9, "bold")
    _LINGER_MS = 1400    # how long the names stay once the scrolling stops
    _FADE_STEPS = 6      # …and how the fade that follows is stepped out
    _FADE_MS = 55
    _GAP = 4             # between a name and the strip it is set against
    _PADX = 5            # inside a name's own box
    _MIN_GAP = 3         # least clear space between two stacked names
    _BOX_WASH = 0.88     # how pale a name's box is against its own colour
    _EDGE_WASH = 0.55    # …and the hairline drawn round it

    def __init__(self, host, rows, anchor, *,
                 backdrop: str = "#ffffff") -> None:
        self._host = host
        self._rows = rows
        self._anchor = anchor
        self._backdrop = backdrop
        self._labels: list = []
        self._colors: list = []
        self._shown = None      # what is on screen: (rows, x, top, height)
        self._after: Optional[str] = None
        self._step = 0          # how far into the fade-out we are
        self._held = False      # the scrollbar is under the button right now
        self._over = False      # …or simply under the pointer

    # ------------------------------------------------------------------
    # What counts as using the scrollbar
    # ------------------------------------------------------------------

    def watch(self, widget) -> None:
        """Flash the names whenever *widget* is scrolled with, or merely
        pointed at — the scrollbar itself, and the rail beside it, which
        scrolls the document too."""
        if widget is None:
            return
        widget.bind("<Enter>", self._over_strip, add="+")
        widget.bind("<Motion>", self._over_strip, add="+")
        widget.bind("<Leave>", self._left_strip, add="+")
        widget.bind("<Button-1>", self._pressed, add="+")
        widget.bind("<B1-Motion>", self._dragged, add="+")
        widget.bind("<ButtonRelease-1>", self._released, add="+")
        for seq in ("<MouseWheel>", "<Button-4>", "<Button-5>"):
            widget.bind(seq, self._wheeled, add="+")

    # Tk runs these before the scrollbar's own class bindings; each returns
    # None so the drag, the page jump and the wheel still happen.
    def _over_strip(self, _e=None) -> None:
        """The pointer has come to the scrollbar: the names are up before the
        reader has taken hold of anything, and stay while it is there."""
        self._over = True
        self.show()

    def _left_strip(self, _e=None) -> None:
        """It has gone again — leave them a moment longer, then fade.  Not
        while the thumb is held: a drag carries the pointer off the scrollbar
        and back, and the names must not go with it."""
        self._over = False
        if self._labels and not self._held:
            self._linger()

    def _pressed(self, _e=None) -> None:
        self._held = True
        self.show()

    def _dragged(self, _e=None) -> None:
        self.show()

    def _released(self, _e=None) -> None:
        self._held = False
        self.flash()

    def _wheeled(self, _e=None) -> None:
        self.flash()

    def _entered(self, _e=None) -> None:
        """A name is in the reader's way only for a moment: the pointer
        arriving on one takes them all down rather than swallowing the click
        underneath it.  Not mid-drag — Tk holds the pointer for the scrollbar
        then, so this is somebody who has finished scrolling."""
        if not self._held:
            self.hide()

    # ------------------------------------------------------------------
    # Showing them
    # ------------------------------------------------------------------

    def flash(self) -> None:
        """Show the names, and start the clock that takes them away — unless
        the reader is still on the scrollbar, or still holding it."""
        self.show()
        if not (self._held or self._over):
            self._linger()

    def show(self) -> None:
        """Every name on screen at full strength, and staying there."""
        self._cancel()
        plan = self._plan()
        if plan is None:
            self.hide()
            return
        if plan != self._shown:
            self._build(*plan)
        elif self._step:
            self._paint(0)      # a fade was under way: back to full strength
        self._step = 0

    def hide(self) -> None:
        self._cancel()
        for lbl in self._labels:
            try:
                lbl.destroy()
            except tk.TclError:
                pass
        self._labels, self._colors, self._shown = [], [], None
        self._step = 0

    def showing(self) -> bool:
        return bool(self._labels)

    def _plan(self):
        """``(rows, x, top, height)`` for the names as they stand — the strip
        they are set against, and what the caller wants named.  ``None`` when
        there is nothing to name (no rail, or a document of one writing)."""
        anchor = self._anchor()
        if anchor is None:
            return None
        try:
            rows = [(float(y), str(name), str(color))
                    for y, name, color in (self._rows() or [])]
        except (TypeError, ValueError, tk.TclError):
            return None
        if not rows:
            return None
        try:
            x = int(anchor.winfo_x()) - self._GAP
            top = int(anchor.winfo_y())
            height = int(anchor.winfo_height())
        except (tk.TclError, TypeError, ValueError):
            return None
        if x <= 0 or height <= 1:
            return None     # the strip has no place on screen yet
        return (rows, x, top, height)

    def _build(self, rows, x, top, height) -> None:
        """Lay the names out afresh: one box each, none overlapping another,
        every one of them inside the strip's own run."""
        self.hide()
        labels = []
        for _y, name, color in rows:
            labels.append(tk.Label(
                self._host, text=name, font=self._FONT, fg=color,
                bg=wash_hex(color, self._BOX_WASH),
                padx=self._PADX, pady=0, bd=0, highlightthickness=1,
                highlightbackground=wash_hex(color, self._EDGE_WASH),
                takefocus=0,
            ))
        heights = [max(1, int(lbl.winfo_reqheight())) for lbl in labels]
        ys = self._stack([top + y for y, _n, _c in rows], heights,
                         top, top + height, self._MIN_GAP)
        for lbl, y in zip(labels, ys):
            lbl.bind("<Enter>", self._entered, add="+")
            lbl.place(x=x, y=y, anchor="ne")
            lbl.lift()
        self._labels = labels
        self._colors = [c for _y, _n, c in rows]
        self._shown = (rows, x, top, height)

    @staticmethod
    def _stack(ys, heights, top, bottom, gap):
        """Where the names go once they are kept off one another: pushed down
        the strip in order, then the run packed up from its foot when that has
        carried the last of them off the end — a dissent of two lines at the
        very end of the opinion is exactly the name that would have gone."""
        out: list[float] = []
        for i, (y, h) in enumerate(zip(ys, heights)):
            y = max(top, y)
            if out:
                y = max(y, out[-1] + heights[i - 1] + gap)
            out.append(y)
        limit = bottom
        for i in range(len(out) - 1, -1, -1):
            if out[i] + heights[i] > limit:
                out[i] = limit - heights[i]
            limit = out[i] - gap
        return [max(top, y) for y in out]

    # ------------------------------------------------------------------
    # Taking them away again
    # ------------------------------------------------------------------

    def _linger(self) -> None:
        self._cancel()
        self._after = self._call_after(self._LINGER_MS, self._fade)

    def _fade(self) -> None:
        self._after = None
        self._step += 1
        if self._step > self._FADE_STEPS or not self._labels:
            self.hide()
            return
        self._paint(self._step)
        self._after = self._call_after(self._FADE_MS, self._fade)

    def _paint(self, step: int) -> None:
        """The names *step* of the way back into the page behind them."""
        f = max(0.0, min(1.0, step / self._FADE_STEPS))
        for lbl, color in zip(self._labels, self._colors):
            try:
                lbl.configure(
                    fg=blend_hex(color, self._backdrop, f),
                    bg=blend_hex(wash_hex(color, self._BOX_WASH),
                                 self._backdrop, f),
                    highlightbackground=blend_hex(
                        wash_hex(color, self._EDGE_WASH), self._backdrop, f),
                )
            except tk.TclError:
                pass

    def _call_after(self, ms: int, fn):
        try:
            return self._host.after(ms, fn)
        except tk.TclError:
            return None

    def _cancel(self) -> None:
        if self._after is not None:
            try:
                self._host.after_cancel(self._after)
            except tk.TclError:
                pass
            self._after = None
