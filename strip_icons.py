"""The small icons drawn for the PDF viewer's button strip and the folders."""

from __future__ import annotations

import tkinter as tk

import widgets
from widgets import ctk


STRIP_ICON_W = 16
STRIP_ICON_H = 14


def pdf_strip_icons(widget: tk.Misc, color: str = "#3f4650",
                    greyed: str = "#b4bac2") -> dict:
    """Save, print, history, bookmark, window, side-panel and reload artwork
    for the floating PDF viewer's strip.

    Drawn with Pillow — which the viewer already needs to put a page on screen
    at all — at four times the size and reduced, so the strokes come out smooth
    at 16px.  Returned as CTkImages where CustomTkinter is in use, so a
    high-DPI display scales them; as ordinary PhotoImages otherwise.
    """
    import math

    from PIL import Image, ImageDraw

    scale = 4
    box = (STRIP_ICON_W * scale, STRIP_ICON_H * scale)

    def start():
        image = Image.new("RGBA", box, (0, 0, 0, 0))
        return image, ImageDraw.Draw(image)

    def sheet(draw, left, top, right, bottom) -> None:
        """A page, outlined."""
        draw.rectangle(
            (left * scale, top * scale, right * scale, bottom * scale),
            outline=color, width=scale,
        )

    # Save: an arrow coming down into a tray.
    save, draw = start()
    draw.rectangle((7 * scale, 0, 8.6 * scale, 6.5 * scale), fill=color)
    draw.polygon([(3.5 * scale, 5.5 * scale), (12 * scale, 5.5 * scale),
                  (7.8 * scale, 10.5 * scale)], fill=color)
    draw.line([(2 * scale, 9 * scale), (2 * scale, 12.5 * scale),
               (13.5 * scale, 12.5 * scale), (13.5 * scale, 9 * scale)],
              fill=color, width=scale)

    # Print: a sheet going into the machine, and one coming out below it.
    printer, draw = start()
    sheet(draw, 4.5, 0.5, 11, 4.5)
    body = (1.5 * scale, 4.5 * scale, 14 * scale, 9 * scale)
    try:
        draw.rounded_rectangle(body, radius=1.2 * scale, fill=color)
    except AttributeError:          # Pillow older than 8.2
        draw.rectangle(body, fill=color)
    sheet(draw, 4.5, 9, 11, 13)

    # Bookmarks: the ribbon a bookmark is drawn as, notched at its foot.
    ribbon, draw = start()
    draw.polygon([(4 * scale, 0.5 * scale), (12 * scale, 0.5 * scale),
                  (12 * scale, 13.5 * scale), (8 * scale, 9.8 * scale),
                  (4 * scale, 13.5 * scale)], fill=color)

    # Window: two windows, one behind the other — the other windows there
    # are to go to.  The one in front is cut out of the one behind, so the
    # back window's edges stop at the front one's frame.
    windows, draw = start()

    def window(left, top, right, bottom) -> None:
        draw.rectangle((left * scale, top * scale, right * scale,
                        bottom * scale), outline=color, width=scale)
        draw.rectangle((left * scale, top * scale, right * scale,
                        (top + 2.6) * scale), fill=color)

    window(5, 0.5, 15.5, 8.5)
    draw.rectangle((0, 4 * scale, 11.5 * scale, 14 * scale),
                   fill=(0, 0, 0, 0))
    window(0.5, 5, 11, 13.5)

    # History: a clock face whose rim turns back — open at the upper left,
    # where an arrowhead points the way it winds — with the hands on it.
    clock, draw = start()
    cx, cy, r = 8.5 * scale, 7 * scale, 5.6 * scale
    draw.arc((cx - r, cy - r, cx + r, cy + r), start=250, end=565,
             fill=color, width=round(1.2 * scale))
    tip_x, tip_y = cx + r * math.cos(math.radians(205)), cy + r * math.sin(
        math.radians(205))
    draw.polygon([(tip_x - 2.2 * scale, tip_y - 1.4 * scale),
                  (tip_x + 2.0 * scale, tip_y - 1.4 * scale),
                  (tip_x - 0.2 * scale, tip_y + 1.9 * scale)], fill=color)
    draw.line([(cx, cy), (cx, cy - 3.3 * scale)], fill=color,
              width=round(1.2 * scale))
    draw.line([(cx, cy), (cx + 2.4 * scale, cy + 1.6 * scale)], fill=color,
              width=round(1.2 * scale))

    # Side panel: a window with a column ruled off down its right-hand side,
    # where the panel stands — the column empty while the panel is away and
    # filled in while it is up, so the icon says which it is.  Drawn on whole
    # pixels of the finished icon, so its straight edges come out crisp.
    def pixels(left, top, right, bottom) -> tuple:
        return (left * scale, top * scale, (right + 1) * scale - 1,
                (bottom + 1) * scale - 1)

    def side_panel(showing: bool):
        image, draw = start()

        def rounded(box, **style) -> None:
            try:
                draw.rounded_rectangle(box, radius=1.5 * scale, **style)
            except AttributeError:      # Pillow older than 8.2
                draw.rectangle(box, **style)

        rounded(pixels(1, 1, 14, 12), outline=color, width=scale)
        if showing:
            rounded(pixels(10, 1, 14, 12), fill=color)
            draw.rectangle(pixels(10, 1, 11, 12), fill=color)
        else:
            draw.rectangle(pixels(10, 1, 10, 12), fill=color)
        return image

    # Reload: a ring turning clockwise, open just after the arrowhead at its
    # top.  Also drawn greyed, for while there is nothing to reload: a
    # disabled button leaves its image as it is.
    def reload(tint: str):
        image, draw = start()
        cx, cy, r = 8 * scale, 7.5 * scale, 5 * scale
        draw.arc((cx - r, cy - r, cx + r, cy + r), start=-30, end=265,
                 fill=tint, width=round(1.3 * scale))
        draw.polygon([(cx + 2.4 * scale, cy - r),
                      (cx - 0.6 * scale, cy - r - 2.3 * scale),
                      (cx - 0.6 * scale, cy - r + 2.3 * scale)], fill=tint)
        return image

    def finish(image):
        small = image.resize((STRIP_ICON_W, STRIP_ICON_H), Image.LANCZOS)
        if widgets.CTK_AVAILABLE:
            try:
                return ctk.CTkImage(
                    light_image=small, size=(STRIP_ICON_W, STRIP_ICON_H))
            except Exception as exc:
                print(f"[icons] an icon of the strip: {exc}")
        from PIL import ImageTk
        return ImageTk.PhotoImage(small, master=widget)

    return {"save": finish(save), "print": finish(printer),
            "bookmarks": finish(ribbon), "windows": finish(windows),
            "history": finish(clock),
            "panel": finish(side_panel(False)),
            "panel_showing": finish(side_panel(True)),
            "reload": finish(reload(color)),
            "reload_off": finish(reload(greyed))}


def folder_icon(master: tk.Misc, color: str = "#3f4650"):
    """A small folder, drawn as the strip's icons are, for a bookmark folder
    on the Bookmarks menu and in the Organize Bookmarks window — both Tk
    widgets that take a plain PhotoImage.  None where it cannot be drawn."""
    try:
        from PIL import Image, ImageDraw, ImageTk
        scale = 4
        # Wider than the artwork by a margin on its right: the space between
        # the folder and its name, which a menu entry does not put there.
        width = STRIP_ICON_W + 4
        image = Image.new("RGBA", (width * scale, STRIP_ICON_H * scale),
                          (0, 0, 0, 0))
        draw = ImageDraw.Draw(image)
        # The tab, then the body below it.
        draw.polygon([(1 * scale, 2 * scale), (6 * scale, 2 * scale),
                      (7.5 * scale, 4 * scale), (1 * scale, 4 * scale)],
                     fill=color)
        draw.rectangle((1 * scale, 4 * scale, 15 * scale, 12.5 * scale),
                       outline=color, width=scale)
        draw.rectangle((1 * scale, 4 * scale, 15 * scale, 6 * scale),
                       fill=color)
        small = image.resize((width, STRIP_ICON_H), Image.LANCZOS)
        return ImageTk.PhotoImage(small, master=master)
    except Exception as exc:
        print(f"[bookmarks] the folder icon could not be drawn: {exc}")
        return None
