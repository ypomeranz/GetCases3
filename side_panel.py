"""The side panel beside an opinion: a heading, a "Show" selector, and the
text of whichever view it is set to.

:class:`SidePanel` knows nothing of what it shows.  Each view is an object
whose ``show()`` writes itself into the panel; one with controls of its own
also has ``controls(parent)``, the frame holding them, which stands above the
text while that view is up (see panel_views, citing_view and outline_view).
"""

from __future__ import annotations

import tkinter as tk
import tkinter.font as tkfont
import webbrowser
from tkinter import ttk
from typing import Callable, Optional

import widgets
from app_settings import load_config, save_config
from justice_faces import JusticeFaces
from part_rail import PDF_PART_COLORS
from widgets import UI, screen_text_scale, serif, ui_mini_button

_LINK_COLOR = UI["accent"]
#: The green Scholar draws its bars in, for how much a case discusses the one
#: it cites.
_DEPTH_COLOR = "#2f7d4f"
#: What says that a case is no longer the law.
_WARN_COLOR = UI["danger"]
#: The point size of each of the panel's fonts, before the screen's density
#: and the reader's own choice are allowed for.
_FONTS = {
    "body": (9, {}),
    "title": (9, {"weight": "bold"}),
    "h": (9, {"weight": "bold"}),
    "lbl": (9, {"slant": "italic"}),
    "ctitle": (13, {"weight": "bold"}),       # a case's name, in the serif
    "role": (8, {}),
}

# How much larger or smaller than usual the reader has set the panel's text
# with its A−/A+ buttons, in points, kept in the config file for every case
# and launch.  This sidesteps auto-DPI detection, which can't see a Retina
# Mac's true resolution (Tk reports logical points and 72 dpi there), leaving
# the panel small until the reader nudges it.
_ZOOM_MIN, _ZOOM_MAX = -4, 16
_zoom: Optional[int] = None


def _clamp_zoom(delta: int) -> int:
    return max(_ZOOM_MIN, min(_ZOOM_MAX, delta))


def saved_zoom() -> int:
    """The reader's choice, read from the config file once."""
    global _zoom
    if _zoom is None:
        raw = load_config().get("details_font_delta", 0)
        _zoom = _clamp_zoom(int(raw) if isinstance(raw, (int, float)) else 0)
    return _zoom


def save_zoom(delta: int) -> None:
    global _zoom
    _zoom = _clamp_zoom(delta)
    data = load_config()
    data["details_font_delta"] = _zoom
    save_config(data)


class SidePanel:
    """The panel, a :attr:`frame` *width* pixels wide made in *parent* for the
    caller to place.  ``status(text)`` says something on the window's status
    line; ``on_refresh()`` is called each time the panel is filled."""

    def __init__(self, parent: tk.Misc, width: int,
                 status: Callable[[str], None],
                 on_refresh: Callable[[], None] = lambda: None) -> None:
        self._status = status
        self._on_refresh = on_refresh
        self._views: dict[str, object] = {}
        self._controls: Optional[tk.Misc] = None    # the view's own, if up

        # Every view is the same width: a long docket filing's name must wrap
        # inside the panel rather than its requested width enlarging it.
        self.frame = f = ttk.Frame(parent, width=width)
        f.pack_propagate(False)
        # Named Font objects, so a zoom just reconfigures them and Tk
        # restyles the heading, body and every tag at once.
        family = tkfont.nametofont("TkDefaultFont").actual("family")
        scale = screen_text_scale(parent)
        self._sizes = {name: max(size, min(size + 5, round(size * scale)))
                       for name, (size, _style) in _FONTS.items()}
        self._fonts = {name: tkfont.Font(family=family, **style)
                       for name, (_size, style) in _FONTS.items()}
        self._fonts["ctitle"].configure(family=serif(f))
        self._apply_zoom()

        self._title = tk.StringVar(master=f)
        header = ttk.Frame(f)
        header.pack(fill="x", padx=(14, 8), pady=(8, 4))
        ttk.Label(header, textvariable=self._title, anchor="w",
                  foreground=UI["muted"], font=self._fonts["title"]).pack(
                      side="left", fill="x", expand=True)
        ui_mini_button(header, "A+", command=lambda: self.zoom(+1),
                       width=32).pack(side="right")
        ui_mini_button(header, "A−", command=lambda: self.zoom(-1),
                       width=32).pack(side="right", padx=(0, 4))

        self._selector_row = row = ttk.Frame(f)
        modern = widgets.CTK_AVAILABLE
        ttk.Label(row, text="Show",
                  style="ModernMuted.TLabel" if modern else "TLabel",
                  ).pack(side="left")
        self._selector = ttk.Combobox(
            row, state="readonly", width=16,
            style="Modern.TCombobox" if modern else "TCombobox")
        self._selector.pack(side="left", padx=(6, 0))
        self._selector.bind("<<ComboboxSelected>>", lambda _e: self.refresh())

        self.text = tk.Text(
            f, width=1, wrap="word", font=self._fonts["body"],
            state="disabled", padx=14, pady=6, relief="flat", spacing2=2,
            borderwidth=0, highlightthickness=0,
            background=UI["window"], foreground=UI["text"], cursor="")
        # The selector and a view's controls are packed ahead of this, so
        # they span the panel above the text.
        self._scrollbar = ttk.Scrollbar(f, orient="vertical",
                                        command=self.text.yview)
        self.text.configure(yscrollcommand=self._scrollbar.set)
        self._scrollbar.pack(side="right", fill="y")
        self.text.pack(side="left", fill="both", expand=True)
        self._configure_tags()
        self._faces = JusticeFaces(self.text, self._fonts["body"],
                                   self._fonts["role"], scale)

    def _configure_tags(self) -> None:
        """A tag for each style a view's lines may name."""
        body, fonts = self.text, self._fonts
        body.tag_configure("title", font=fonts["ctitle"], spacing1=2,
                           spacing3=2)
        body.tag_configure("h", font=fonts["h"], spacing1=10)
        body.tag_configure("lbl", font=fonts["lbl"], foreground=UI["muted"])
        body.tag_configure("olink", foreground=_LINK_COLOR)
        body.tag_bind("olink", "<Enter>",
                      lambda _e: body.config(cursor="hand2"))
        body.tag_bind("olink", "<Leave>", lambda _e: body.config(cursor=""))
        # Outline entries for the opinion's parts, in the colors the strip
        # beside the text marks them in (configured after "olink" so the part
        # color outranks the link blue).
        for tag, color in (("olpart", "#333333"),
                           ("olmaj", PDF_PART_COLORS["majority"]),
                           ("olconc", PDF_PART_COLORS["concurrence"]),
                           ("oldiss", PDF_PART_COLORS["dissent"])):
            body.tag_configure(tag, font=fonts["h"], foreground=color,
                               spacing1=8)
        # Supreme Court booklet-cover colors, matching SCOTUSblog's docket
        # legend.  The background is the linked brief's own name's; the date
        # beneath it stays muted and uncolored.
        try:
            from scotus_docket import COVER_COLORS
        except Exception:
            COVER_COLORS = {}
        for cover, color in {**COVER_COLORS, "plain": ""}.items():
            body.tag_configure(f"docket_{cover}", background=color,
                               foreground="#25232e", spacing1=3, spacing3=1)
        # A citing case: its name a link, the passage where it cites this one
        # with the words naming this case in bold, and Scholar's bars.
        body.tag_configure("cname", font=fonts["h"], spacing1=12)
        body.tag_configure("cwarn", font=fonts["h"], foreground=_WARN_COLOR,
                           spacing1=4)
        body.tag_configure("cdepth", foreground=_DEPTH_COLOR)
        body.tag_configure("cpass", foreground=UI["text"], spacing1=3)
        body.tag_configure("chit", font=fonts["h"], foreground=UI["text"])
        body.tag_configure("cnav", spacing1=14, spacing3=6)

    # -- the text's size -----------------------------------------------------

    def _apply_zoom(self) -> None:
        for name, font in self._fonts.items():
            font.configure(
                size=max(7, min(30, self._sizes[name] + saved_zoom())))

    def zoom(self, delta: int) -> None:
        """Grow or shrink the panel's text, for this case and every other."""
        save_zoom(saved_zoom() + delta)
        self._apply_zoom()
        self._status(
            f"Side panel text: {self._fonts['body'].cget('size')} pt")

    # -- the views -------------------------------------------------------------

    def offer(self, views: dict) -> None:
        """Put *views* on offer under the names the selector is to give them,
        in that order.  The first is shown until another is chosen; one by
        itself needs no selector."""
        self._views = dict(views)
        self._selector.configure(values=tuple(self._views))
        if self._selector.get() not in self._views:
            self._selector.current(0)
        if len(self._views) > 1 and not self._selector_row.winfo_manager():
            self._selector_row.pack(fill="x", padx=(14, 8), pady=(0, 4),
                                    before=self._scrollbar)

    @property
    def view(self):
        """The view the panel is set to."""
        return self._views[self._selector.get()]

    def refresh(self) -> None:
        """Fill the panel with the view it is set to."""
        view = self.view
        controls = getattr(view, "controls", None)
        self._stand_controls(controls(self.frame) if controls else None)
        self._on_refresh()
        view.show()

    def _stand_controls(self, bar: Optional[tk.Misc]) -> None:
        if bar is self._controls:
            return
        if self._controls is not None:
            self._controls.pack_forget()
        self._controls = bar
        if bar is not None:
            bar.pack(fill="x", padx=6, pady=(2, 4), before=self._scrollbar)

    # -- what they write -------------------------------------------------------

    def set_title(self, title: str) -> None:
        self._title.set(title)

    def show(self, title: str, lines: list) -> None:
        """Head the panel *title* and write *lines* in it."""
        self.set_title(title)
        self.write(lines)

    def write(self, lines: list) -> None:
        """Replace the text.  Each line is ``(style, text)`` or, for a link,
        ``(style, text, target)``: a URL to open in the browser, or something
        to call.  ``("faces", text, justices, side)`` shows the Justices'
        pictures, or *text* where pictures cannot be."""
        body = self.begin()
        for style, text, *target in lines:
            if style == "faces":
                if not self._faces.add(*target):
                    body.insert("end", text + "\n")
                continue
            tags = (style,) if style else ()
            if target:
                self.link(text + "\n", target[0], *tags)
            else:
                body.insert("end", text + "\n", tags)
        self.finish()

    def begin(self) -> tk.Text:
        """The text, emptied and open to a view that writes it for itself;
        it must call :meth:`finish`."""
        body = self.text
        self._faces.clear()
        body.config(state="normal")
        body.delete("1.0", "end")
        for tag in body.tag_names():
            if tag.startswith("target"):
                body.tag_delete(tag)
        self._links = 0
        return body

    def link(self, text: str, target, *tags) -> None:
        """Write *text* as a link to *target*."""
        tag = f"target{self._links}"
        self._links += 1
        self.text.tag_bind(tag, "<Button-1>", lambda _e: self._open(target))
        self.text.insert("end", text, ("olink", tag) + tags)

    def finish(self) -> None:
        self.text.config(state="disabled")

    def _open(self, target) -> None:
        if callable(target):
            target()
            return
        webbrowser.open(target)
        self._status("Opened in your browser.")
