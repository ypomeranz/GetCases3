"""The app's look: one palette, and buttons, labels, frames and windows in it.

The colors are the Android app's (Theme.kt, reader.css): warm paper, ink a
shade off black, and one blue.  Cases are named in a serif, as books name
them; everything that works the app is in the system's own face.

CustomTkinter gives the windows rounded, themed chrome.  It is optional:
without it they are built with plain Tk widgets, so the app keeps working,
just less polished.
"""

from __future__ import annotations

import importlib.util
import re
import sys
import tkinter as tk
import tkinter.font as tkfont
from tkinter import ttk
from typing import Optional


if importlib.util.find_spec("customtkinter") is not None:
    import customtkinter as ctk  # type: ignore
else:  # pragma: no cover - exercised only where the package is absent
    ctk = None  # type: ignore
CTK_AVAILABLE = ctk is not None

# One cohesive light palette shared by every window, so the spotlight, dialogs,
# and viewers read as one product rather than a grab-bag of Tk defaults.
UI = {
    "window":      "#fffdf8",  # card / window background: the page's paper
    "surface":     "#f4efe4",  # inset surfaces (search bar, toolbars)
    "surface_alt": "#e9e2d3",  # hover on inset surfaces
    "border":      "#ddd6c8",  # hairline separators
    # The edge of a card floating over other windows (Spotlight): dark enough
    # to part it from a white window behind, where the hairline vanishes.
    "float_border": "#a39c8d",
    "text":        "#1d1b18",  # primary text
    "muted":       "#6b665d",  # secondary text / placeholders
    "disabled":    "#a39c8d",  # what cannot be pressed just now
    "accent":      "#1f4e8c",  # primary action / links
    "accent_dim":  "#173d6f",  # accent hover
    "selection":   "#dfe9f6",  # highlighted list row, selected words
    "selection_idle": "#e9eef3",  # …in a window that is not in front
    "here":        "#f3ead2",  # the place jumped to, or come from
    "desk":        "#e6e0d3",  # what a scan's pages lie on
    "badge":       "#1f4e8c",  # court badge (high courts)
    "badge_alt":   "#7a7365",  # court badge (other courts)
    "danger":      "#b3261e",
}

MODERN_THEME_READY = False


def ensure_modern_theme() -> None:
    """Initialise CustomTkinter once, in a light appearance that matches the
    document-style windows.  A no-op when the package is unavailable."""
    global MODERN_THEME_READY
    if not CTK_AVAILABLE or MODERN_THEME_READY:
        return
    try:
        ctk.set_appearance_mode("light")
        ctk.set_default_color_theme("blue")
    except Exception:
        pass
    MODERN_THEME_READY = True


def ui_font(size: int, weight: str = "normal"):
    """A CTkFont at *size* when CustomTkinter is present, else a Tk font tuple.
    Centralised so every modern window shares one type ramp."""
    if CTK_AVAILABLE:
        try:
            return ctk.CTkFont(size=size, weight=weight)
        except Exception:
            pass
    return ("TkDefaultFont", size, "bold" if weight == "bold" else "normal")


#: The faces cases are named in, and statutes and a text with no house face of
#: its own are set in: the first installed.  Charter (macOS) keeps its figures
#: level in a citation; Georgia is on Windows and macOS alike.
SERIF_FAMILIES = ("Charter", "Georgia", "Palatino Linotype", "Palatino",
                  "Noto Serif", "Liberation Serif", "DejaVu Serif",
                  "Times New Roman")
_serif = ""


def installed_family(families, widget: Optional[tk.Misc] = None) -> str:
    """The first of *families* this computer has, or "".  Tk sets a face that
    is missing in the system's sans-serif, without a word."""
    have = {name.lower() for name in tkfont.families(widget)}
    return next((name for name in families if name.lower() in have), "")


def serif(widget: Optional[tk.Misc] = None) -> str:
    """The app's serif face."""
    global _serif
    if not _serif:
        try:
            _serif = installed_family(SERIF_FAMILIES, widget)
        except (tk.TclError, RuntimeError):     # no window yet
            pass
    return _serif or "Georgia"


# The modifier a keyboard shortcut is spelled with in menu labels.  Tk keeps
# Control and Command apart, so anything that shows one has to bind it too.
ACCEL = "Cmd" if sys.platform == "darwin" else "Ctrl"


def bind_recursive(widget, sequence: str, handler) -> None:
    """Bind *handler* for *sequence* on *widget* and all of its descendants.

    CustomTkinter renders each widget from nested internal canvases/labels, so a
    single ``bind`` on a composite row misses clicks that land on those inner
    widgets.  Binding the whole subtree makes a click (or hover) anywhere on the
    row register regardless of which internal piece received the event."""
    try:
        widget.bind(sequence, handler, add="+")
    except tk.TclError:
        pass
    for child in widget.winfo_children():
        bind_recursive(child, sequence, handler)


# ---- Normalised widget factories -------------------------------------------
# Each returns a CustomTkinter widget when the package is available and an
# equivalent Tk/ttk widget otherwise, so a window is written once and still
# works (just less styled) without CustomTkinter.  Geometry (pack/grid) is left
# to the caller.

def ui_toplevel(parent: tk.Misc) -> tk.Toplevel:
    """A Toplevel with the app's background.  Kept as a plain Toplevel
    (native title bar, reliable modality) and filled with themed widgets."""
    win = tk.Toplevel(parent)
    if CTK_AVAILABLE:
        ensure_modern_theme()
        try:
            win.configure(bg=UI["window"])
        except tk.TclError:
            pass
    return win


def work_area(widget: tk.Misc) -> tuple[int, int, int, int]:
    """Return the usable desktop rectangle: left, top, width, height."""
    if sys.platform == "win32":
        try:
            import ctypes
            from ctypes import wintypes

            class RECT(ctypes.Structure):
                _fields_ = [
                    ("left", wintypes.LONG),
                    ("top", wintypes.LONG),
                    ("right", wintypes.LONG),
                    ("bottom", wintypes.LONG),
                ]

            class MONITORINFO(ctypes.Structure):
                _fields_ = [
                    ("cbSize", wintypes.DWORD),
                    ("rcMonitor", RECT),
                    ("rcWork", RECT),
                    ("dwFlags", wintypes.DWORD),
                ]

            user32 = ctypes.windll.user32
            HMONITOR = getattr(wintypes, "HMONITOR", wintypes.HANDLE)
            user32.MonitorFromWindow.argtypes = [wintypes.HWND, wintypes.DWORD]
            user32.MonitorFromWindow.restype = HMONITOR
            user32.GetMonitorInfoW.argtypes = [
                HMONITOR, ctypes.POINTER(MONITORINFO)
            ]
            user32.GetMonitorInfoW.restype = wintypes.BOOL
            hwnd = wintypes.HWND(widget.winfo_id())
            monitor = user32.MonitorFromWindow(hwnd, 2)  # nearest monitor
            info = MONITORINFO()
            info.cbSize = ctypes.sizeof(MONITORINFO)
            if monitor and user32.GetMonitorInfoW(monitor, ctypes.byref(info)):
                r = info.rcWork
                return r.left, r.top, r.right - r.left, r.bottom - r.top
        except Exception:
            pass
    try:
        return (
            widget.winfo_vrootx(),
            widget.winfo_vrooty(),
            widget.winfo_vrootwidth(),
            widget.winfo_vrootheight(),
        )
    except tk.TclError:
        return 0, 0, widget.winfo_screenwidth(), widget.winfo_screenheight()


#: A window manager's geometry string, "860x620+40+30" — a position may be
#: negative ("+-8+0") for a window reaching off the left of the screen.
WM_GEOMETRY_RE = re.compile(r"^(\d+)x(\d+)([+-]-?\d+)([+-]-?\d+)$")


def screen_text_scale(widget: tk.Misc) -> float:
    """Conservative type nudge for dense/high-resolution displays.

    Tk point sizes normally follow OS scaling, but GUI apps launched outside a
    shell on macOS can still land with very small side-panel text on 4K/5K
    screens.  Keep the main reader user-controlled and scale only supporting
    panels that otherwise have fixed 9 pt labels.
    """
    scale = 1.0
    try:
        width = int(widget.winfo_screenwidth())
        height = int(widget.winfo_screenheight())
        long_side, short_side = max(width, height), min(width, height)
        if long_side >= 5000 or short_side >= 2800:
            scale = 1.45
        elif long_side >= 3800 or short_side >= 2100:
            scale = 1.33
        elif long_side >= 3000 or short_side >= 1700:
            scale = 1.22
        elif long_side >= 2500 or short_side >= 1400:
            scale = 1.12
    except Exception:
        pass
    try:
        dpi = float(widget.winfo_fpixels("1i"))
        if dpi >= 180:
            scale = max(scale, 1.22)
        elif dpi >= 135:
            scale = max(scale, 1.12)
    except Exception:
        pass
    return min(scale, 1.45)


def window_zoomed(win) -> bool:
    """Whether *win* is maximized, as far as its platform says: Windows (and
    Tk on macOS) through its state, X11 through the -zoomed attribute."""
    try:
        if str(win.state()) == "zoomed":
            return True
    except (AttributeError, tk.TclError):
        pass
    try:
        if bool(win.attributes("-zoomed")):
            return True
    except (AttributeError, tk.TclError, TypeError, ValueError):
        pass
    return False


def fit_toplevel_geometry(
    win: tk.Misc,
    width: int,
    height: int,
    *,
    min_width: int,
    min_height: int,
    bottom_gap: int = 64,
) -> str:
    """Geometry string that keeps a new top-level inside the usable desktop."""
    left, top, work_w, work_h = work_area(win)
    w = max(min_width, min(width, max(min_width, work_w - 32)))
    h = max(min_height, min(height, max(min_height, work_h - bottom_gap - 32)))
    x = left + max(16, (work_w - w) // 2)
    y = top + 20
    return f"{w}x{h}+{x}+{y}"


def set_ui_button_width(button, width: int) -> None:
    """Apply a pixel-ish width hint across CTk and ttk buttons."""
    try:
        if CTK_AVAILABLE:
            button.configure(width=width)
        else:
            button.configure(width=max(1, round(width / 9)))
    except tk.TclError:
        pass


def ui_frame(parent, card: bool = False, fg: Optional[str] = None):
    """A container.  ``card=True`` gives a bordered, rounded surface."""
    if CTK_AVAILABLE:
        if card:
            return ctk.CTkFrame(parent, corner_radius=12,
                                fg_color=fg or UI["window"],
                                border_width=1, border_color=UI["border"])
        return ctk.CTkFrame(parent, fg_color=fg or "transparent")
    return tk.Frame(parent, bg=fg or UI["window"])


def ui_label(parent, text: str = "", size: int = 13, weight: str = "normal",
             muted: bool = False, anchor: Optional[str] = None,
             textvariable=None):
    color = UI["muted"] if muted else UI["text"]
    if CTK_AVAILABLE:
        lbl = ctk.CTkLabel(parent, text=text, font=ui_font(size, weight),
                           text_color=color, fg_color="transparent",
                           textvariable=textvariable)
        if anchor:
            # Lines of text start where the first does.
            lbl.configure(anchor=anchor,
                          justify="left" if anchor == "w" else "center")
        return lbl
    return tk.Label(parent, text=text, bg=UI["window"], fg=color,
                    font=("TkDefaultFont", size,
                          "bold" if weight == "bold" else "normal"),
                    justify="left" if anchor == "w" else "center",
                    anchor=anchor or "center", textvariable=textvariable)


#: How a line that says how something went is colored.
GOOD, BAD = "#1d7a3e", "#b3261e"


def say_in(label, text: str, color: str = "") -> None:
    """Have a ui_label say *text*, unless its window has closed."""
    try:
        label.configure(text=text)
        shade = color or UI["muted"]
        label.configure(**({"text_color": shade} if CTK_AVAILABLE
                           else {"fg": shade}))
    except tk.TclError:
        pass


def ui_button(parent, text: str, command=None, primary: bool = False,
              width: Optional[int] = None):
    if CTK_AVAILABLE:
        kw = dict(
            text=text, command=command, corner_radius=8, height=34,
            font=ui_font(13, "bold" if primary else "normal"),
            text_color_disabled="#c9d5e6" if primary else UI["disabled"],
        )
        if primary:
            kw.update(fg_color=UI["accent"], hover_color=UI["accent_dim"],
                      text_color="#ffffff")
        else:
            kw.update(fg_color=UI["surface"], hover_color=UI["surface_alt"],
                      text_color=UI["text"], border_width=1,
                      border_color=UI["border"])
        if width:
            kw["width"] = width
        return ctk.CTkButton(parent, **kw)
    btn = ttk.Button(parent, text=text, command=command)
    if width:
        set_ui_button_width(btn, width)
    return btn


def style_ui_button(button, primary: bool = False) -> None:
    """Restyle an existing shared button as primary or secondary.  A plain
    one has no such colors."""
    try:
        if CTK_AVAILABLE and not isinstance(button, ttk.Button):
            if primary:
                button.configure(
                    fg_color=UI["accent"], hover_color=UI["accent_dim"],
                    text_color="#ffffff", border_width=0,
                    font=ui_font(13, "bold"),
                )
            else:
                button.configure(
                    fg_color=UI["surface"], hover_color=UI["surface_alt"],
                    text_color=UI["text"], border_width=1,
                    border_color=UI["border"], font=ui_font(13, "normal"),
                )
    except Exception as exc:
        print(f"[widgets] styling a button: {exc}")


def ui_mini_button(parent, text: str, command=None, width: int = 30,
                   image=None):
    """A small, quiet toolbar button, for a strip where the ordinary
    full-height action button would dominate the window (the floating PDF
    viewer's zoom controls, and its save and print icons)."""
    if CTK_AVAILABLE:
        kwargs = dict(
            text=text, command=command, width=width, height=22,
            corner_radius=6, font=ui_font(12), fg_color=UI["window"],
            hover_color=UI["surface_alt"], text_color=UI["text"],
            text_color_disabled=UI["disabled"],
            border_width=1, border_color=UI["border"],
        )
        if image is not None:
            kwargs["image"] = image
        return ctk.CTkButton(parent, **kwargs)
    if image is not None:
        # An icon button sizes itself to its artwork; a character width would
        # only squeeze it.
        return ttk.Button(parent, text=text, image=image, command=command)
    return ttk.Button(parent, text=text, command=command,
                      width=max(2, round(width / 9)))


def ui_button_enable(button, enabled: bool) -> None:
    """Enable or grey out a shared button (CTk and ttk agree on ``state``)."""
    button.configure(state="normal" if enabled else "disabled")


def ui_listbox(parent, pady=(8, 8)) -> tk.Listbox:
    """A list to choose from, with its scroll bar, filling the middle of
    *parent*."""
    card = ui_frame(parent, card=True)
    card.pack(fill="both", expand=True, padx=12, pady=pady)
    look = dict(activestyle="dotbox", borderwidth=0, highlightthickness=0)
    if CTK_AVAILABLE:
        look.update(bg=UI["window"], fg=UI["text"],
                    selectbackground=UI["selection"],
                    selectforeground=UI["text"], font=("TkDefaultFont", 11))
    listing = tk.Listbox(card, **look)
    bar = ttk.Scrollbar(card, orient="vertical", command=listing.yview,
                        style="Vertical.TScrollbar")
    listing.configure(yscrollcommand=bar.set)
    pad = 8 if CTK_AVAILABLE else 0
    bar.pack(side="right", fill="y", pady=pad, padx=(0, pad))
    listing.pack(side="left", fill="both", expand=True, padx=(pad, 0),
                 pady=pad)
    return listing


def ui_combobox(parent, variable, values, width: int = 80):
    """A field to type in or to choose one of *values* for."""
    if CTK_AVAILABLE:
        return ctk.CTkComboBox(
            parent, variable=variable, values=list(values), width=width,
            height=30, corner_radius=8, border_width=1, font=ui_font(13),
            dropdown_font=ui_font(13), border_color=UI["border"],
            fg_color=UI["window"], text_color=UI["text"],
            button_color=UI["surface"], button_hover_color=UI["surface_alt"],
            dropdown_fg_color=UI["window"],
            dropdown_text_color=UI["text"],
            dropdown_hover_color=UI["selection"])
    return ttk.Combobox(parent, textvariable=variable, values=list(values),
                        width=max(4, round(width / 14)))


def ui_checkbox(parent, text: str, variable, command=None):
    if CTK_AVAILABLE:
        return ctk.CTkCheckBox(parent, text=text, variable=variable,
                               command=command, font=ui_font(12),
                               text_color=UI["text"], fg_color=UI["accent"],
                               hover_color=UI["accent_dim"],
                               checkbox_width=18, checkbox_height=18,
                               border_width=1, corner_radius=5,
                               border_color=UI["float_border"])
    return ttk.Checkbutton(parent, text=text, variable=variable,
                           command=command)


class HoverTip:
    """A lightweight hover tooltip: a moment after the pointer settles on
    ``widget`` it pops up ``text_getter()`` in a small window near the
    cursor, and hides it on leave.  ``text_getter`` is read at show time, so a
    live status message (whose text changes) always shows its current value.
    Nothing pops up when the text is empty.

    ``follow_motion=True`` re-arms the tip whenever the pointer moves inside
    the widget, for a widget whose tip names whatever is *under* the pointer
    rather than the widget as a whole (the labelled opinion-parts strip)."""

    def __init__(self, widget, text_getter, *, delay: int = 450,
                 wraplength: int = 520, follow_motion: bool = False) -> None:
        self._widget = widget
        self._get = text_getter
        self._delay = delay
        self._wrap = wraplength
        self._after: Optional[str] = None
        self._tip: Optional[tk.Toplevel] = None
        widget.bind("<Enter>", self._schedule, add="+")
        widget.bind("<Leave>", self._leave, add="+")
        widget.bind("<Destroy>", self._leave, add="+")
        if follow_motion:
            widget.bind("<Motion>", self._moved, add="+")

    def _moved(self, _e=None) -> None:
        """Take any showing tip down and start the delay again, so the text
        describes wherever the pointer has come to rest."""
        self._hide()
        self._schedule()

    def _schedule(self, _e=None) -> None:
        self._cancel()
        try:
            self._after = self._widget.after(self._delay, self._show)
        except tk.TclError:
            self._after = None

    def _cancel(self) -> None:
        if self._after is not None:
            try:
                self._widget.after_cancel(self._after)
            except tk.TclError:
                pass
            self._after = None

    def _leave(self, _e=None) -> None:
        self._cancel()
        self._hide()

    def _show(self) -> None:
        self._after = None
        try:
            text = (self._get() or "").strip()
        except Exception:
            text = ""
        if not text:
            return
        self._hide()
        try:
            x, y = self._widget.winfo_pointerxy()
            tip = tk.Toplevel(self._widget)
            tip.wm_overrideredirect(True)
            try:
                tip.attributes("-topmost", True)
            except tk.TclError:
                pass
            tk.Label(
                tip, text=text, justify="left", wraplength=self._wrap,
                background=UI["window"], foreground=UI["text"],
                padx=9, pady=6, borderwidth=0,
                highlightthickness=1, highlightbackground=UI["float_border"],
            ).pack()
            tip.wm_geometry(f"+{x + 14}+{y + 18}")
            self._tip = tip
        except tk.TclError:
            self._tip = None

    def _hide(self) -> None:
        if self._tip is not None:
            try:
                self._tip.destroy()
            except tk.TclError:
                pass
            self._tip = None


def hotkey_tip(label: str) -> str:
    """A strip label as its hover tip.  The label names its key three spaces
    after the action ("Case Details   s"), which the right-click menu tabs
    into its accelerator column; a tip has no such column, and a lone letter
    there reads as part of the description — so the tip calls it a hotkey:
    "Case Details (hotkey: s)"."""
    action, sep, key = label.rpartition("   ")
    return f"{action} (hotkey: {key})" if sep and key.strip() else label


def install_status_label(parent, textvariable, *, padx=(10, 0)):
    """The status message that sits among a case window's bottom-bar buttons.

    It is packed so the *buttons* always win the horizontal space: a tiny
    requested width means Tk lays the buttons out first, and ``fill``/``expand``
    only lets the message spread into whatever room is left over.  When the
    window is too narrow to show the whole message it is simply clipped — a
    hover then pops the full text up in a tooltip (per the whole-message
    mouse-over)."""
    lbl = ui_label(parent, muted=True, anchor="w", textvariable=textvariable)
    # width=1 (1 char for the ttk label, 1 px for CTk) keeps the label's own
    # size request negligible so no button is ever pushed off the bar.
    try:
        lbl.configure(width=1)
    except tk.TclError:
        pass
    if CTK_AVAILABLE and isinstance(lbl, ctk.CTkLabel):
        # A CTkLabel is a frame whose size request tracks the text label
        # gridded inside it, so the width=1 above caps nothing and a long
        # message still squeezes buttons off the bar (worst in the case
        # window, where the view/Print buttons are re-packed after this
        # label and so lose the space contest first).  Freezing propagation
        # makes the 1×28 request stick; the message then only spreads into
        # leftover space and clips at the bar's edge.
        lbl.grid_propagate(False)
    lbl.pack(side="left", fill="x", expand=True, padx=padx)
    HoverTip(lbl, textvariable.get)
    return lbl


def ui_entry(parent, textvariable=None, show: Optional[str] = None):
    if CTK_AVAILABLE:
        kw = dict(textvariable=textvariable, corner_radius=8, height=34,
                  border_width=1, border_color=UI["border"], fg_color=UI["window"],
                  text_color=UI["text"], font=ui_font(13))
        if show is not None:
            kw["show"] = show
        return ctk.CTkEntry(parent, **kw)
    return ttk.Entry(parent, textvariable=textvariable,
                     **({"show": show} if show is not None else {}))


def _flat_scrollbars(style: ttk.Style, widget: tk.Misc) -> None:
    """Slim scroll bars, a rounded thumb on a trough the paper's color, on
    every platform; the system's own where they cannot be drawn."""
    from PIL import Image, ImageDraw
    from page_images import make_safe_photo

    def thumb(color: str, down: bool):
        k, thick, length = 4, 11, 24
        size = (thick, length) if down else (length, thick)
        art = Image.new("RGB", (size[0] * k, size[1] * k), UI["window"])
        ImageDraw.Draw(art).rounded_rectangle(
            (2 * k, 2 * k, (size[0] - 2) * k - 1, (size[1] - 2) * k - 1),
            radius=4 * k, fill=color)
        art = make_safe_photo(art.reduce(k), widget)
        kept.append(art)
        return art

    # Tk drops an image nothing refers to.
    kept = widget._root().scroll_bar_art = []

    for way, sticky in (("Vertical", "ns"), ("Horizontal", "ew")):
        down = way == "Vertical"
        rest = thumb("#cfc7b6", down)
        none = thumb(UI["window"], down)    # all of it is on screen
        held = thumb(UI["float_border"], down)
        style.element_create(
            f"Paper.{way}.Scrollbar.thumb", "image", rest,
            ("disabled", none), ("pressed", held), ("active", held),
            border=(0, 8) if down else (8, 0), sticky=sticky)
        style.element_create(f"Paper.{way}.Scrollbar.trough", "from",
                             "default", f"{way}.Scrollbar.trough")
        style.layout(f"{way}.TScrollbar", [(
            f"Paper.{way}.Scrollbar.trough", {"sticky": sticky, "children": [(
                f"Paper.{way}.Scrollbar.thumb", {"expand": "1"})]})])
        style.configure(f"{way}.TScrollbar", troughcolor=UI["window"],
                        background=UI["window"], borderwidth=0,
                        troughrelief="flat", relief="flat")


def ensure_modern_ttk_styles(widget: tk.Misc) -> None:
    """Put the ttk widgets, and the plain Tk ones that hold text, in the
    palette, and define the named styles ("Modern.Treeview") of those that
    look unlike the system's (there is no CustomTkinter tree)."""
    try:
        # Once for each Tk application: styles are its own.
        root = widget._root()
        if getattr(root, "in_palette", False):
            return
        root.in_palette = True
        style = ttk.Style(root)
        for name in ("TFrame", "TLabel", "TCheckbutton", "TRadiobutton",
                     "TLabelframe", "TLabelframe.Label", "TPanedwindow"):
            style.configure(name, background=UI["window"])
        # macOS's own frames and labels are the system's gray whatever they
        # are told; every platform has the plain theme's.
        style.element_create("Paper.fill", "from", "default", "background")
        style.layout("TFrame", [("Paper.fill", {"sticky": "nswe"})])
        style.layout("TLabel", [("Paper.fill", {
            "sticky": "nswe", "children": [("Label.padding", {
                "sticky": "nswe",
                "children": [("Label.label", {"sticky": "nswe"})]})]})])

        def ink(name: str, color: str) -> None:
            """macOS has another color for a window not in front."""
            style.configure(name, background=UI["window"], foreground=color)
            style.map(name, foreground=[("disabled", UI["disabled"]),
                                        ("background", color)])

        for name in ("TLabel", "TCheckbutton", "TRadiobutton",
                     "TLabelframe.Label", "Modern.TLabel"):
            ink(name, UI["text"])
        ink("ModernMuted.TLabel", UI["muted"])
        ink("Link.TLabel", UI["accent"])
        for option, value in (
                ("*Toplevel.background", UI["window"]),
                ("*Text.background", UI["window"]),
                ("*Text.foreground", UI["text"]),
                ("*Text.selectBackground", UI["selection"]),
                ("*Text.selectForeground", UI["text"]),
                ("*Listbox.background", UI["window"]),
                ("*Listbox.foreground", UI["text"])):
            widget.option_add(option, value, "widgetDefault")
        # Fields to read or type in, on any platform's theme.
        for part in ("field", "downarrow"):
            style.element_create(f"Paper.Combobox.{part}", "from", "clam",
                                 f"Combobox.{part}")
        style.layout("Modern.TCombobox", [("Paper.Combobox.field", {
            "sticky": "nswe", "children": [
                ("Paper.Combobox.downarrow", {"side": "right",
                                              "sticky": "ns"}),
                ("Combobox.padding", {"sticky": "nswe", "children": [
                    ("Combobox.textarea", {"sticky": "nswe"})]})]})])
        style.configure(
            "Modern.TCombobox", fieldbackground=UI["window"],
            background=UI["window"], bordercolor=UI["border"],
            lightcolor=UI["window"], darkcolor=UI["window"],
            arrowcolor=UI["muted"], foreground=UI["text"], padding=(6, 3),
            arrowsize=13, relief="flat",
        )
        style.map("Modern.TCombobox",
                  fieldbackground=[("readonly", UI["window"])],
                  selectbackground=[("readonly", UI["window"])],
                  selectforeground=[("readonly", UI["text"])])
        style.configure(
            "Modern.TEntry", fieldbackground=UI["surface"],
            bordercolor=UI["border"], foreground=UI["text"], padding=5,
            relief="flat",
        )
        # Headings drawn flat, by the one theme every platform has: macOS's
        # and Windows's own take no color.
        style.element_create("Paper.Treeheading.cell", "from", "default",
                             "Treeheading.cell")
        style.element_create("Paper.Treeview.field", "from", "default",
                             "Treeview.field")
        style.layout("Modern.Treeview", [
            ("Paper.Treeview.field", {"sticky": "nswe", "children": [
                ("Treeview.treearea", {"sticky": "nswe"})]})])
        style.layout("Modern.Treeview.Heading", [
            ("Paper.Treeheading.cell", {"sticky": "nswe"}),
            ("Treeheading.padding", {"sticky": "nswe", "children": [
                ("Treeheading.image", {"side": "right", "sticky": ""}),
                ("Treeheading.text", {"sticky": "we"})]})])
        style.configure(
            "Modern.Treeview", background=UI["window"],
            fieldbackground=UI["window"], foreground=UI["text"],
            borderwidth=0, relief="flat", rowheight=28,
            font=("TkDefaultFont", 11),
        )
        style.map(
            "Modern.Treeview",
            background=[("selected", UI["selection"])],
            foreground=[("selected", UI["text"])],
        )
        style.configure(
            "Modern.Treeview.Heading", background=UI["window"],
            foreground=UI["muted"], relief="flat", borderwidth=0,
            font=("TkDefaultFont", 11), padding=(6, 5),
        )
        style.map("Modern.Treeview.Heading",
                  background=[("active", UI["surface"])],
                  relief=[("pressed", "flat")])
        # Lists of cases: roomier, and the cases' names in the serif.
        style.configure("Cases.Modern.Treeview", rowheight=32,
                        font=(serif(widget), 14))
        _flat_scrollbars(style, root)
    except (AttributeError, ImportError, tk.TclError) as exc:
        print(f"[widgets] some of the app's look is left out: {exc}")


def beside_geometry(win: tk.Misc, anchor: "Optional[tk.Misc]", width: int,
                    height: int, min_width: int, min_height: int) -> str:
    """Where a document window opens: beside the window it was opened from
    rather than over it.  The left of the desktop is where it goes — to that
    window's left when there is room there, to its right when there is not,
    and against the left edge when neither side can hold it.

    Ask it before the window it places is made.  Measuring *anchor* brings
    Tk's pending work up to date, and a window made but not yet given its
    place is put on screen as it stands by that: an empty square at the
    system's default spot, left there while the window is built, before it
    jumps to where this says.  *win* is any window on the desktop meant —
    the application's root will do."""
    left, top, work_w, work_h = work_area(win)
    w = max(min_width, min(width, max(min_width, work_w - 32)))
    h = max(min_height, min(height, max(min_height, work_h - 72)))
    x = left + 16
    y = top + 24
    try:
        if anchor is not None and anchor.winfo_exists():
            anchor.update_idletasks()
            ax, aw = anchor.winfo_rootx(), anchor.winfo_width()
            if ax - left >= w + 24:
                x = ax - w - 12           # room to the reader's left
            elif left + work_w - (ax + aw) >= w + 24:
                x = ax + aw + 12          # …or to its right
            y = max(top + 16,
                    min(anchor.winfo_rooty(), top + work_h - h - 24))
    except tk.TclError:
        pass
    return f"{w}x{h}+{int(x)}+{int(y)}"


def toplevel_path(widget) -> str:
    """The Tk path of the window *widget* is in ("" for none)."""
    try:
        return str(widget.winfo_toplevel()) if widget is not None else ""
    except (AttributeError, tk.TclError):
        return ""
