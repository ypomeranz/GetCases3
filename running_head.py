"""Lettering the running head back on to a scan whose own was blacked out:
which erased box was the head, what of the citation fits it, and drawing it.
What it should say is :mod:`print_citation`'s to find.
"""

from __future__ import annotations

import re
from typing import Optional


def print_header_font(px: int):
    """A serif font at `px` pixels for the re-lettered running head, from
    the usual system font homes; Pillow's scalable built-in is the floor."""
    from PIL import ImageFont
    for cand in ("/System/Library/Fonts/Supplemental/Times New Roman.ttf",
                 "/Library/Fonts/Times New Roman.ttf",
                 "times.ttf",
                 "/usr/share/fonts/truetype/dejavu/DejaVuSerif.ttf",
                 "DejaVuSerif.ttf", "DejaVuSans.ttf"):
        try:
            return ImageFont.truetype(cand, px)
        except Exception:
            continue
    try:
        return ImageFont.load_default(px)
    except TypeError:            # Pillow < 10.1: fixed-size bitmap font
        return ImageFont.load_default()


def box_at_edge(box: tuple, size: tuple, share: float = 0.01) -> bool:
    """Whether *box* (``(l, t, r, b)`` on a page of *size*) runs to within
    *share* of the page's edge — a blot of the scan's border, not a bar
    over print, which stops short of the margin."""
    W, H = size
    l, t, r, b = box
    return (l <= share * W or t <= share * H
            or r >= (1 - share) * W or b >= (1 - share) * H)


def header_redaction_box(boxes: list, size: tuple) -> "Optional[tuple]":
    """The page's whitened running-head line: the topmost erased box that is
    header-shaped (in the top 12% of the page and at least 15% of its
    width) and clear of the page's edge — on Palsgraf v. Long Island R.R.
    Co., 248 N.Y. 339, a blot of the border along the top was taken for
    one; None when the page has no such box."""
    W, H = size
    heads = [b for b in boxes
             if b[1] < 0.12 * H and (b[2] - b[0]) >= 0.15 * W
             and not box_at_edge(b, size)]
    return min(heads, key=lambda bx: bx[1]) if heads else None


def header_citation_fit(citation: str, box: tuple) -> tuple:
    """The ``(text, font size)`` this page's running-head line would get on
    its own: the fullest form that fits the box — the whole citation, else
    the bare reporter cite — at the largest size that fits, floored at 9 px.
    The caller compares fits across pages and letters every page alike."""
    l, t, r, b = box
    box_w, box_h = r - l, b - t
    forms = [citation]
    m = re.search(r"\b\d{1,4}\s+[A-Z]\S*", citation)
    if m and m.start() > 0:
        forms.append(citation[m.start():])      # "855 N.E.2d 286 (… 2006)"
    for fi, form in enumerate(forms):
        size = max(9, int(box_h * 0.72))
        while size > 9 and print_header_font(size).getlength(
                form) > box_w * 1.04:
            size -= 1
        if (print_header_font(size).getlength(form) <= box_w * 1.04
                or fi == len(forms) - 1):
            return form, size
    return citation, 9


def draw_header_citation(img, box: tuple, text: str, font) -> None:
    """Draw `text` centered on the whitened running-head line, nudged
    inward when a size chosen from a wider page's line would run off this
    page's edge."""
    from PIL import ImageDraw
    l, t, r, b = box
    draw = ImageDraw.Draw(img)
    half = draw.textlength(text, font=font) / 2
    cx = max(int(half) + 8, min(img.width - int(half) - 8, (l + r) // 2))
    draw.text((cx, (t + b) // 2), text, font=font, fill=(0, 0, 0),
              anchor="mm")
