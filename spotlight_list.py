"""Spotlight's result rows, drawn on one canvas."""

from __future__ import annotations

import re
import sys
import tkinter as tk

import widgets
from page_images import dispose_photo, make_safe_photo
from widgets import UI, ctk, serif, ui_font


def one_line(text: str) -> str:
    """*text* with its runs of whitespace, line breaks included, made one
    space."""
    return re.sub(r"\s+", " ", text or "").strip()


class SpotlightList:
    """Spotlight's result rows, drawn on one canvas.

    Each row used to be a stack of CustomTkinter widgets — a rounded frame, a
    badge, five labels and the frames between them, each its own canvas —
    some twenty Tk windows a row.  Building them took tens of milliseconds a
    row, and a highlight re-coloured (so redrew) every widget of every row
    each time the pointer crossed one of them, so the list lagged under the
    mouse and the arrow keys.  Here a row is seven canvas items: its
    highlight, its badge and five pieces of text.  A highlight re-colours two
    rows, one <Motion> binding follows the pointer, and the canvas scrolls
    itself.  The layout, colours and type are the widget rows', sizes given
    in CustomTkinter's unscaled units and scaled the way its widgets are.

    Rows are dicts the caller may keep its own keys on (an opener, the
    source); the list keeps its texts and canvas items under ``"spot"``."""

    # Unscaled geometry, for the modern (CustomTkinter) and the plain look.
    # row: height and the gap above it; margin: canvas edge to row; badge: its
    # inset from the row's left, size, gap to the text and line centres; name
    # and snippet: their line centres; pad: the text's right inset; inset:
    # the text's own, inside where a tk.Label's border and padding put it.
    _MODERN = {
        "row_h": 72, "gap": 4, "margin": 10, "radius": 10,
        "badge_x": 10, "badge_w": 78, "badge_h": 44, "badge_r": 6,
        "badge_gap": 12, "court_y": 12, "year_y": 29,
        "name_y": 20, "snippet_y": 50, "pad": 12, "detail_gap": 12,
        "inset": 0,
    }
    _PLAIN = {
        "row_h": 68, "gap": 2, "margin": 4, "radius": 0,
        "badge_x": 6, "badge_w": 76, "badge_h": 46, "badge_r": 0,
        "badge_gap": 8, "court_y": 14, "year_y": 33,
        "name_y": 25, "snippet_y": 45, "pad": 6, "detail_gap": 10,
        "inset": 2,
    }

    def __init__(self, parent: tk.Misc, width: int) -> None:
        self.modern = widgets.CTK_AVAILABLE
        self.geo = self._MODERN if self.modern else self._PLAIN
        if self.modern:
            self.colors = {
                "bg": UI["window"], "row": UI["window"],
                "selected": UI["selection"], "name": UI["text"],
                "detail": UI["muted"], "snippet": UI["muted"],
            }
        else:
            self.colors = {
                "bg": "#f0f0f0", "row": "#ffffff", "selected": "#d0e0f0",
                "name": "#222222", "detail": "#888888",
                "snippet": "#888888",
            }
        self.canvas = tk.Canvas(
            parent, bg=self.colors["bg"], highlightthickness=0, height=1,
            cursor="" if self.modern else "hand2",
        )
        self.scale = 1.0
        if self.modern:
            try:
                self.scale = float(
                    ctk.ScalingTracker.get_widget_scaling(parent))
            except Exception:
                self.scale = 1.0
        # The fonts CTkLabel would use (CustomTkinter sizes them in pixels,
        # scaled), so the text matches the rest of the popup exactly.
        sizes = ({"name": (16, "normal"), "detail": (11, "normal"),
                  "snippet": (11, "normal"), "court": (11, "bold"),
                  "year": (10, "normal")} if self.modern else
                 {"name": (10, ""), "detail": (8, ""), "snippet": (8, ""),
                  "court": (10, "bold"), "year": (9, "")})
        self.fonts = {key: self._font(size, weight)
                      for key, (size, weight) in sizes.items()}
        # The case's name is in the serif.
        name = self.fonts["name"]
        self.fonts["name"] = (serif(parent), *name[1:])
        self.width = max(1, int(width))
        self.rows: list[dict] = []
        self.selected = -1
        self._images: dict = {}
        # Rounded corners: the canvas draws them smooth on macOS (and sharp
        # on a Retina screen, which a bitmap would not be); elsewhere its
        # edges are jagged, so Pillow draws them.
        self._images_ok = self.modern and sys.platform != "darwin"
        self.canvas.bind("<Configure>", self._on_configure, add="+")
        self.canvas.bind("<Destroy>", self._on_destroy, add="+")

    # -- geometry ---------------------------------------------------------

    def _px(self, value: float) -> int:
        return int(round(value * self.scale))

    def _font(self, size: int, weight: str):
        if self.modern:
            try:
                return ui_font(size, weight).create_scaled_tuple(self.scale)
            except Exception:
                pass
        return ("TkDefaultFont", size, weight) if weight else (
            "TkDefaultFont", size)

    @property
    def unit(self) -> int:
        """A row's height with the gap above it."""
        return self._px(self.geo["row_h"] + self.geo["gap"])

    def content_height(self) -> int:
        return len(self.rows) * self.unit

    def row_bounds(self, idx: int) -> "tuple[int, int]":
        """The canvas y-range a row's card covers (the gap above excluded)."""
        top = idx * self.unit + self._px(self.geo["gap"])
        return top, top + self._px(self.geo["row_h"])

    def index_at(self, y: int) -> int:
        """The row under window y-coordinate *y*, or -1 (a gap, or no row)."""
        try:
            cy = self.canvas.canvasy(y)
        except tk.TclError:
            return -1
        idx = int(cy // self.unit) if cy >= 0 else -1
        if not 0 <= idx < len(self.rows):
            return -1
        top, bottom = self.row_bounds(idx)
        return idx if top <= cy < bottom else -1

    def clear(self) -> None:
        """Take every row off, for others to be added in their place."""
        self.canvas.delete("all")
        self.rows.clear()
        self.selected = -1

    # -- shapes -----------------------------------------------------------

    def _rounded_image(self, w: int, h: int, r: int, color: str):
        """A rounded rectangle drawn smooth-edged by Pillow (one image shared
        by every row that needs it), or None where Pillow cannot draw it."""
        key = (w, h, r, color)
        image = self._images.get(key)
        if image is not None or not self._images_ok:
            return image
        try:
            from PIL import Image, ImageDraw
            k = 4                       # drawn 4x, then averaged down
            big = Image.new("RGBA", (w * k, h * k), (0, 0, 0, 0))
            ImageDraw.Draw(big).rounded_rectangle(
                (0, 0, w * k - 1, h * k - 1), radius=r * k, fill=color)
            image = make_safe_photo(big.reduce(k))
        except Exception as exc:
            print(f"[spotlight] rounded rows fall back to polygons: {exc}")
            self._images_ok = False
            return None
        self._images[key] = image
        return image

    @staticmethod
    def _round_points(x: int, y: int, w: int, h: int, r: int) -> list:
        x1, y1 = x + w, y + h
        return [x + r, y, x + r, y, x1 - r, y, x1 - r, y, x1, y, x1, y + r,
                x1, y + r, x1, y1 - r, x1, y1 - r, x1, y1, x1 - r, y1,
                x1 - r, y1, x + r, y1, x + r, y1, x, y1, x, y1 - r,
                x, y1 - r, x, y + r, x, y + r, x, y]

    def _shape(self, item, x: int, y: int, w: int, h: int, r: int,
               color: str):
        """Draw (*item* None) or redraw a rounded rectangle; return its id."""
        c = self.canvas
        image = self._rounded_image(w, h, r, color) if r else None
        kind = "image" if image is not None else "polygon" if r else "rectangle"
        if item is not None and c.type(item) != kind:
            # Pillow gave out part-way: swap in the polygon at the same place
            # in the stacking order.
            new = self._shape(None, x, y, w, h, r, color)
            c.tag_lower(new, item)
            c.delete(item)
            return new
        if image is not None:
            if item is None:
                return c.create_image(x, y, image=image, anchor="nw")
            c.coords(item, x, y)
            c.itemconfigure(item, image=image)
        elif r:
            points = self._round_points(x, y, w, h, r)
            if item is None:
                return c.create_polygon(points, smooth=True, fill=color,
                                        outline="")
            c.coords(item, *points)
            c.itemconfigure(item, fill=color)
        else:
            if item is None:
                return c.create_rectangle(x, y, x + w, y + h, fill=color,
                                          outline="")
            c.coords(item, x, y, x + w, y + h)
            c.itemconfigure(item, fill=color)
        return item

    # -- text -------------------------------------------------------------

    def _fit(self, font, text: str, width: int) -> str:
        """*text* cut, with an ellipsis, to fit *width* pixels."""
        if width <= 0 or not text:
            return ""
        if self._measure(font, text) <= width:
            return text
        lo, hi = 0, len(text)
        while lo < hi:
            mid = (lo + hi + 1) // 2
            if self._measure(font, text[:mid].rstrip() + "…") <= width:
                lo = mid
            else:
                hi = mid - 1
        return text[:lo].rstrip() + "…" if lo else ""

    def _measure(self, font, text: str) -> int:
        """*text*'s width in *font*, a font description rather than a named
        font: Tk caches it by that description while the row's text items
        use it, and there is no Font object whose finalizer calls Tcl."""
        if not text:
            return 0
        return int(self.canvas.tk.call("font", "measure", font, text))

    # -- rows -------------------------------------------------------------

    def add(self, court: str, color: str, name: str, detail: str,
            snippet: str = "", year: str = "") -> dict:
        """Draw a new row at the bottom of the list and return it."""
        c, colors, fonts = self.canvas, self.colors, self.fonts
        bg_box, badge_box = self._boxes(len(self.rows))
        # Created bottom to top — highlight, badge, text — so each is drawn
        # over the last; _layout puts the text in place.
        items = {
            "bg": self._shape(None, *bg_box, colors["row"]),
            "badge": self._shape(None, *badge_box, color),
            "court": c.create_text(0, 0, anchor="center", fill="#ffffff",
                                   font=fonts["court"]),
            "year": c.create_text(0, 0, anchor="center", fill="#ffffff",
                                  font=fonts["year"]),
            "name": c.create_text(0, 0, anchor="w", fill=colors["name"],
                                  font=fonts["name"]),
            "detail": c.create_text(0, 0, anchor="e", fill=colors["detail"],
                                    font=fonts["detail"]),
            "snippet": c.create_text(0, 0, anchor="w",
                                     fill=colors["snippet"],
                                     font=fonts["snippet"]),
        }
        r = {"spot": {"court": court, "color": color, "name": name,
                      "detail": detail, "snippet": one_line(snippet),
                      "year": year, "items": items}}
        self.rows.append(r)
        self._layout(len(self.rows) - 1)
        return r

    def _boxes(self, idx: int) -> tuple:
        """Row *idx*'s highlight and badge, each as (x, y, w, h, radius)."""
        g, px = self.geo, self._px
        top, _bottom = self.row_bounds(idx)
        left = px(g["margin"])
        bw, bh = px(g["badge_w"]), px(g["badge_h"])
        return ((left, top, max(1, self.width - 2 * left), px(g["row_h"]),
                 px(g["radius"])),
                (left + px(g["badge_x"]), top + (px(g["row_h"]) - bh) // 2,
                 bw, bh, px(g["badge_r"])))

    def _place_bg(self, idx: int) -> None:
        """Size row *idx*'s highlight to the width, coloured for selection."""
        items = self.rows[idx]["spot"]["items"]
        color = self.colors["selected" if idx == self.selected else "row"]
        items["bg"] = self._shape(items["bg"], *self._boxes(idx)[0], color)
        # The modern look's rows are the canvas's own colour until selected:
        # hidden, they cost nothing to draw.
        self.canvas.itemconfigure(
            items["bg"],
            state="hidden" if color == self.colors["bg"] else "normal")

    def _layout(self, idx: int) -> None:
        """Place row *idx*'s items for the current width."""
        g, px, c = self.geo, self._px, self.canvas
        r = self.rows[idx]["spot"]
        items = r["items"]
        self._place_bg(idx)
        top, _bottom = self.row_bounds(idx)
        left = px(g["margin"])
        badge_box = self._boxes(idx)[1]
        bx, by, bw, _bh, _br = badge_box
        items["badge"] = self._shape(items["badge"], *badge_box, r["color"])
        cx = bx + bw // 2
        c.coords(items["court"], cx, by + px(g["court_y"]))
        c.coords(items["year"], cx, by + px(g["year_y"]))
        c.itemconfigure(items["court"], text=self._fit(
            self.fonts["court"], r["court"], bw - px(4)))
        c.itemconfigure(items["year"], text=self._fit(
            self.fonts["year"], r["year"], bw - px(4)))
        # Name on the left, the citation and source right-aligned beside it,
        # the snippet below: each cut with an ellipsis to the room it has.
        text_left = bx + bw + px(g["badge_gap"]) + px(g["inset"])
        text_right = self.width - left - px(g["pad"]) - px(g["inset"])
        text_w = max(0, text_right - text_left)
        detail = self._fit(self.fonts["detail"], r["detail"],
                           int(text_w * 0.6))
        c.coords(items["detail"], text_right, top + px(g["name_y"]))
        c.itemconfigure(items["detail"], text=detail)
        name_w = text_w - (self._measure(self.fonts["detail"], detail)
                           + px(g["detail_gap"]) if detail else 0)
        c.coords(items["name"], text_left, top + px(g["name_y"]))
        c.itemconfigure(items["name"], text=self._fit(
            self.fonts["name"], r["name"], name_w))
        c.coords(items["snippet"], text_left, top + px(g["snippet_y"]))
        c.itemconfigure(items["snippet"], text=self._fit(
            self.fonts["snippet"], r["snippet"], text_w))

    def update(self, r: dict, **changes) -> None:
        """Change row *r*'s court, color, detail, snippet or year, and redraw
        it.  A row no longer on the list (or a list taken down) is left be."""
        if "snippet" in changes:
            changes["snippet"] = one_line(changes["snippet"])
        r["spot"].update(changes)
        try:
            self._layout(self.rows.index(r))
        except (ValueError, tk.TclError):
            pass

    def select(self, idx: int) -> None:
        """Highlight row *idx* (-1: none), re-colouring only the two rows
        whose highlight changes."""
        old, self.selected = self.selected, idx
        if old == idx:
            return
        for i in (old, idx):
            if 0 <= i < len(self.rows):
                try:
                    self._place_bg(i)
                except tk.TclError:
                    pass

    # -- events -----------------------------------------------------------

    def _on_configure(self, event) -> None:
        if event.width == self.width or event.width <= 1:
            return
        self.width = event.width
        for i in range(len(self.rows)):
            try:
                self._layout(i)
            except tk.TclError:
                return

    def _on_destroy(self, event) -> None:
        if event.widget is not self.canvas:
            return
        # Free the shared shape images now, on the Tk thread, rather than
        # whenever (and on whatever thread) the last reference to the list
        # happens to go — see the image lifecycle note at make_safe_photo.
        images, self._images = self._images, {}
        self._images_ok = False
        for image in images.values():
            dispose_photo(image)
