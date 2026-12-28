"""What stands beside an opinion's text: its page numbers and its parts.

:class:`PageColumn`, on the left, sets the reporter's page numbers against the
lines they begin on.  :class:`PartMap`, on the right, marks where each opinion
in the case begins; :class:`PartRail` is its slim form, for a reader shown
inside another window.  :class:`ReaderMargins` is the pair of them.

The page numbers are on a canvas of their own so that they cannot be selected
or copied with the text, where each page is marked already.
"""

from __future__ import annotations

import tkinter as tk
import tkinter.font as tkfont
from typing import Callable, Optional

from bylines import (
    AUTHORED_PART_KINDS,
    part_author,
    part_flash_name,
    part_tip_text,
)
from part_rail import PDF_PART_COLORS, rail_bands, wash_hex
from pdf_pane import PdfPane
from widgets import HoverTip, serif

#: Pages of the U.S. Reports, matched to the text from a scan of them.
US_PAGE_COLOR = "#087f8c"
#: The text's own reporter pages: a warm gray rather than black, so that the
#: margin reads as a margin beside the text.
PAGE_COLOR = "#6b665d"

COLUMN_W = 70       # room for both sets of page numbers side by side (px)
#: Digits a narrow column is cut to hold.  No reporter in ordinary use runs
#: past four figures, so four is the width worth reserving — and the size worth
#: setting them at, whatever the page number happens to be.
COLUMN_DIGITS = 4
COLUMN_PAD = 8              # breathing room either side of the number (px)
COLUMN_W_MIN = 18           # …however narrow the type gets
#: A narrow column's width where its type cannot be measured.
COLUMN_W_UNMEASURED = 32

MAP_W = 104         # the labelled map of the parts (px)
PART_COLORS = {kind: PDF_PART_COLORS[kind] for kind in
               ("dissent", "concurrence", "separate", "majority")}
_NOBODYS_COLOR = "#6b665d"      # a syllabus's or a caption's

def short_label(label: str, kind: str) -> str:
    """A compact label for the narrow part-map strip.  For separate
    opinions just the author's surname (the colour conveys its known or
    neutral role); for the main opinion 'Opinion
    (Author)'."""
    name = part_author(label)
    if name == "per curiam":
        return "Opinion (per curiam)" if kind == "majority" else "per curiam"
    if kind == "majority":
        if label == "Order":
            return "Order"
        return f"Opinion ({name})" if name else "Opinion"
    # Dissent / concurrence: surname alone (colour distinguishes the two).
    name = name or part_author(label, loose=True)
    fallback = {
        "dissent": "Dissent", "concurrence": "Concurrence",
        "separate": "Separate opinion",
    }
    return name or fallback.get(kind, "Opinion")


def _numbered(pages) -> list[tuple[int, str]]:
    """Page numbers and where each begins, from a dict of them or a list: a
    slip opinion's numbers start again with each opinion."""
    return list(pages.items() if isinstance(pages, dict) else pages or ())


class PageColumn:
    """The reporter's page numbers, beside the lines of *text* they begin on.

    ``pages()`` answers two dicts of ``{page: its place in the text}``: the
    text's own reporter pages, and the U.S. Reports pages matched to it.
    *narrow* sets both in one column, as slim as four figures allow, for a
    reader with no width to spare: two columns of numbers would cost the
    opinion more than showing them side by side is worth.  ``on_width()`` is
    called when the column has changed its width."""

    def __init__(self, parent: tk.Misc, text: tk.Text, *, narrow: bool,
                 size: int, background: str, pages: Callable,
                 on_width: Callable[[], None]) -> None:
        self._text = text
        self._narrow = narrow
        self._pages = pages
        self._on_width = on_width
        self._size = max(size - 2, 7)
        self.font = tkfont.Font(
            family=serif(parent), size=self._size, weight="bold")
        # Its twin, nothing is drawn with, for measuring — see _ruler.
        self._ruler_font = tkfont.Font(
            family=serif(parent), size=self._size, weight="bold")
        self._widths: dict[int, int] = {}       # type size → narrow width
        self._items: list[list] = []            # [canvas id, (x, y, …)]
        self._shown: Optional[tuple] = None     # what is drawn (see _paint)
        self.canvas = tk.Canvas(parent, width=COLUMN_W, bg=background,
                                highlightthickness=0, takefocus=0)

    def set_size(self, size: int) -> None:
        """Set the numbers to go with body type of *size*."""
        self._size = max(size - 2, 7)
        self.font.configure(size=self._size)

    def _ruler(self, size: Optional[int] = None):
        """The gutter font, at *size*, for measuring only.

        A second Font object nothing is drawn with: resizing the one on screen
        makes Tk re-lay-out every widget using it, which brings the gutter
        round to be redrawn — and a redraw that resizes the font to measure it
        would never settle."""
        ruler = self._ruler_font
        wanted = self._size if size is None else size
        try:
            if ruler.cget("size") != wanted:
                ruler.configure(size=wanted)
        except tk.TclError:
            return None
        return ruler

    def width(self) -> int:
        """How wide the column is: when narrow, exactly what a four-digit page
        needs and no more."""
        if not self._narrow:
            return COLUMN_W
        # Measured once a size: this is asked on every scroll.
        size = self._size
        if size in self._widths:
            return self._widths[size]
        ruler = self._ruler()
        if ruler is None:
            return COLUMN_W_UNMEASURED
        try:
            cut = ruler.measure("0" * COLUMN_DIGITS) + COLUMN_PAD
        except tk.TclError:
            return COLUMN_W_UNMEASURED
        self._widths[size] = max(COLUMN_W_MIN, int(cut))
        return self._widths[size]

    def _fit_font(self, page_pos: dict, us_page_pos: dict,
                  width: int) -> None:
        """Size the gutter numbers to the room they have.

        The gutter is cut for a four-digit page, so four digits and fewer are
        set at the ordinary size.  Only a longer number — a reporter running
        past 9999 — shrinks, and only until it fits, rather than being clipped
        or pushing the opinion aside."""
        font = self.font
        widest = max(
            (len(str(page)) for page, _index in
             _numbered(page_pos) + _numbered(us_page_pos)),
            default=0,
        )
        if not widest:
            return
        base = self._size
        size = base
        if widest > COLUMN_DIGITS:
            # Two columns share the gutter when inferred U.S. pages are shown
            # beside the source's own, so each gets about half of it.
            columns = 1 if self._narrow else (
                2 if page_pos and us_page_pos else 1)
            room = (width - COLUMN_PAD) // columns
            while size > 6:
                ruler = self._ruler(size)
                if ruler is None or ruler.measure("0" * widest) <= room:
                    break
                size -= 1
        try:
            if font.cget("size") != size:
                font.configure(size=size)
        except tk.TclError:
            pass

    def _rows(self, series: dict, prefer_later_page: bool = False):
        """{screen y: (page, line height)} for the pages currently on screen."""
        rows: dict[int, tuple[int, int]] = {}
        ordered = sorted(_numbered(series), key=lambda item: item[0],
                         reverse=prefer_later_page)
        try:
            infos = self._text.dlineinfos(index for _page, index in ordered)
        except tk.TclError:
            return rows
        for (page, _index), info in zip(ordered, infos):
            if not info:            # that page is not on screen right now
                continue
            y = info[1] + info[3] // 2
            if y not in rows:
                rows[y] = (page, info[3] or 1)
        return rows

    def _one_column(self, page_pos: dict, us_page_pos: dict) -> dict:
        """Lay both page tracks out in a single column: {y: (page, colour)}.

        Where a U.S. Reports page recovered from the scan lands on the same
        line as the source's own star page, the U.S. page keeps the line — it
        is the pagination a reader is here for — and the other moves to the
        line above, or to the line below when the line above is taken too."""
        placed: dict[int, tuple[int, str]] = {}
        for y, (page, _h) in self._rows(
            us_page_pos, prefer_later_page=True
        ).items():
            placed[y] = (page, US_PAGE_COLOR)
        for y, (page, height) in self._rows(page_pos).items():
            slot = y
            if slot in placed:
                above, below = y - height, y + height
                if above not in placed and above > 0:
                    slot = above
                elif below not in placed:
                    slot = below
                else:
                    continue    # no line free either side; leave it out
            placed[slot] = (page, PAGE_COLOR)
        return placed

    def draw(self) -> None:
        """Draw the reporter page numbers (bold slate) in the left gutter, each
        aligned to the screen line where its star-pagination marker sits.  Only
        the currently visible pages are drawn (it scrolls with the text)."""
        page_pos, us_page_pos = self._pages()
        if not (page_pos or us_page_pos):
            self._paint(1, [])
            return
        width = self.width()
        self._fit_font(page_pos, us_page_pos, width)
        if self._narrow:
            # One narrow column, right-aligned, both tracks in it.
            self._paint(width, [
                (width - 4, y, "e", str(page), color)
                for y, (page, color) in self._one_column(
                    page_pos, us_page_pos).items()
            ])
            return

        # Keep simultaneous boundaries visible: inferred U.S. pages occupy the
        # left half in teal; the source's own star pages stay slate at right.
        numbers = [
            (4, y, "w", str(page), US_PAGE_COLOR)
            for y, (page, _h) in self._rows(
                us_page_pos, prefer_later_page=True).items()
        ] + [
            (width - 5, y, "e", str(page), PAGE_COLOR)
            for y, (page, _h) in self._rows(page_pos).items()
        ]
        self._paint(width, numbers)

    def _paint(self, width: int, numbers: list) -> None:
        """Show *numbers* — (x, y, anchor, text, colour) each — in the page
        gutter, *width* wide.

        This runs on every scroll, and a scroll mostly moves the same few
        numbers up or down: so the gutter keeps its text items and moves
        them, changing a number's text or colour only when it changes, and
        does nothing at all when nothing on it has moved."""
        if self._shown == (width, numbers):
            return
        canvas, pool = self.canvas, self._items
        try:
            if int(float(canvas.cget("width"))) != width:
                canvas.config(width=width)
                self._text.after_idle(self._on_width)
            for i, number in enumerate(numbers):
                x, y, anchor, text, color = number
                if i == len(pool):
                    pool.append([canvas.create_text(
                        x, y, anchor=anchor, text=text, fill=color,
                        font=self.font), number])
                    continue
                item, was = pool[i]
                if was is None:
                    canvas.itemconfigure(item, state="normal")
                if was is None or was[:2] != (x, y):
                    canvas.coords(item, x, y)
                if was is None or was[2:] != (anchor, text, color):
                    canvas.itemconfigure(item, anchor=anchor, text=text,
                                         fill=color)
                pool[i][1] = number
            for spare in pool[len(numbers):]:
                if spare[1] is not None:
                    canvas.itemconfigure(spare[0], state="hidden")
                    spare[1] = None
        except tk.TclError:
            self._shown = None
            return
        self._shown = (width, list(numbers))


class PartMap:
    """A colour-coded strip marking where each opinion in the case begins,
    named; a click on one goes to it, and resting on one names it in full.

    ``parts()`` answers ``(where it begins, its kind, its label)`` for each
    part of the text on screen, and ``pages()`` is PageColumn's.  ``on_jump()``
    is called after a click has moved the text."""

    #: Whether resting the pointer on a part names it.  The map has room for a
    #: surname at most, and its colour alone does not tell a reader which is a
    #: dissent and which a concurrence.
    _TIPS = True

    def __init__(self, parent: tk.Misc, text: tk.Text, *, size: int,
                 background: str, parts: Callable, pages: Callable,
                 on_jump: Callable[[], None]) -> None:
        self._text = text
        self._parts = parts
        self._pages = pages
        self._on_jump = on_jump
        self._font = tkfont.Font(family="TkDefaultFont",
                                 size=max(size - 3, 7))
        # Each part as drawn: (top, bottom, where it begins, label, kind).
        self.rows: list[tuple] = []
        self.canvas = tk.Canvas(parent, width=0, bg=background,
                                highlightthickness=0, takefocus=0,
                                cursor="hand2")
        self.canvas.bind("<Button-1>", self._on_click)
        if self._TIPS:
            HoverTip(self.canvas, self.tip_text, delay=320,
                     follow_motion=True)

    def set_size(self, size: int) -> None:
        """Set the names to go with body type of *size*."""
        self._font.configure(size=max(size - 3, 7))

    def names(self) -> list:
        """What to flash beside the strip while the text is scrolled (see
        part_rail.PartNameFlash): nothing, the names being on it already."""
        return []

    def _offset(self, index: str) -> int:
        """Vertical offset (px) of `index` from the top of the document.
        Tolerates Tk's `count` returning either an int or a 1-tuple."""
        try:
            r = self._text.count("1.0", index, "ypixels")
        except tk.TclError:
            return 0
        if r is None:
            return 0
        return r[0] if isinstance(r, (tuple, list)) else int(r)

    def draw(self) -> None:
        """Draw the majority's opinion and each separate one, in proportion to
        where it begins; no strip at all where there is none."""
        canvas = self.canvas
        self.rows = []
        canvas.delete("all")
        marks = [part for part in self._parts() if part[1] in PART_COLORS]
        if not marks:
            canvas.config(width=0)
            return
        txt = self._text
        total = self._offset("end-1c")
        if not total:
            canvas.config(width=0)
            return
        canvas.config(width=MAP_W)
        try:
            h = canvas.winfo_height() or txt.winfo_height()
        except tk.TclError:
            h = txt.winfo_height()
        w = MAP_W
        # Ideal vertical position of each marker (proportional to where the part
        # begins in the document).  A label hangs *below* its marker, so the
        # last marker has to stop a label's height short of the bottom edge —
        # a short dissent at the very end of the opinion sits there, and its
        # name would otherwise be drawn off the map altogether.
        gap = self._font.metrics("linespace") + 3
        top = 6
        bot = max(top, h - gap - 6)
        ys = [max(top, min(bot, int(self._offset(rs) / total * h)))
              for rs, _kind, _label in marks]
        # Several short separate opinions clustered at the end would overlap, so
        # enforce a minimum gap: push collisions down, and if that runs off the
        # bottom, pack the run upward from the bottom edge.  The markers then no
        # longer line up exactly with the text, but every label stays readable.
        for i in range(1, len(ys)):
            if ys[i] - ys[i - 1] < gap:
                ys[i] = ys[i - 1] + gap
        if ys and ys[-1] > bot:
            ys[-1] = bot
            for i in range(len(ys) - 2, -1, -1):
                if ys[i + 1] - ys[i] < gap:
                    ys[i] = ys[i + 1] - gap
            ys[0] = max(ys[0], top)
        # [y, y_bottom, start index, label, kind, [canvas ids]]
        drawn: list[list] = []
        for (rs, kind, label), y in zip(marks, ys):
            color = PART_COLORS[kind]
            ids = [
                canvas.create_line(2, y, w - 2, y, fill=color, width=2),
                canvas.create_rectangle(2, y, 8, y + 10,
                                        fill=color, outline=color),
            ]
            short = short_label(label, kind)
            tid = canvas.create_text(11, y + 1, anchor="nw", text=short,
                                     fill=color, font=self._font,
                                     width=w - 13)
            ids.append(tid)
            bbox = canvas.bbox(tid)
            y2 = bbox[3] if bbox else y + 14
            drawn.append([y, y2, rs, label, kind, ids])
        # A label's real height is only known once it is drawn — a long name
        # wraps to a second line, taller than the single line reserved above.
        # Walk up from the bottom lifting any marker whose label runs past the
        # edge of the map (or into the marker below it), so the writing that
        # falls off is never the last one — a short dissent at the end of the
        # opinion is exactly the one that would have.
        limit = h - 2
        for row in reversed(drawn):
            y, y2, ids = row[0], row[1], row[5]
            shift = min(y2 - limit, y - top)
            if shift > 0:
                for item in ids:
                    canvas.move(item, 0, -shift)
                row[0], row[1] = y - shift, y2 - shift
            limit = min(limit, row[0] - 3)
        self.rows = [tuple(row[:5]) for row in drawn]

    def _start_page(self, index: str) -> object:
        """The reporter page in force where a part begins, if the opinion
        carries star pagination at all."""
        best = None
        for page, mark in _numbered(self._pages()[0]):
            try:
                if self._text.compare(mark, "<=", index):
                    if best is None or page > best:
                        best = page
            except tk.TclError:
                continue
        return best

    def row_at(self, y: float):
        """The part whose band or marker covers strip height *y*.

        A part *y* falls inside wins outright.  The few pixels of slack around
        each one only settle a click that lands between two of the labelled
        strip's markers — on the rail, where the bands abut, the slack would
        let the band above a short writing take clicks aimed at its top."""
        rows = self.rows
        for row in rows:
            if row[0] <= y < row[1]:
                return row
        for row in rows:
            if row[0] - 4 <= y <= row[1] + 4:
                return row
        return None

    def tip_text(self) -> str:
        """The part under the pointer, named for the hover tip."""
        canvas = self.canvas
        try:
            x = canvas.winfo_pointerx() - canvas.winfo_rootx()
            y = canvas.winfo_pointery() - canvas.winfo_rooty()
        except tk.TclError:
            return ""
        if not (0 <= x <= canvas.winfo_width()
                and 0 <= y <= canvas.winfo_height()):
            return ""   # the pointer left without a <Leave> reaching us
        row = self.row_at(y)
        if row is None or len(row) < 5:
            return ""
        return part_tip_text(row[3], row[4], self._start_page(row[2]))

    def _on_click(self, event) -> None:
        row = self.row_at(event.y)
        if row is None:
            return
        try:
            self._text.see(row[2])
            self._text.yview(row[2])
        except tk.TclError:
            pass
        self._on_jump()


class PartRail(PartMap):
    """The parts as washed bands on a slim rail, each covering the stretch
    of the opinion it occupies — the scrollbar's own companion, the way the
    PDF viewer marks them, and all the width the opinion can spare."""

    _TIPS = False       # their names are flashed beside the scrollbar instead
    _KINDS = (*PART_COLORS, "syllabus")

    def draw(self) -> None:
        """Draw a band for each part, one too short to click on at that scale
        given ``PdfPane._RAIL_MIN_BAND_H``.

        What comes before the first writing — the caption and the syllabus —
        is a band too, as the syllabus is on a scan: the top of the rail goes
        back to the beginning of the case."""
        canvas = self.canvas
        self.rows = []
        canvas.delete("all")
        parts = self._parts()
        marks = [part for part in parts if part[1] in self._KINDS]
        total = self._offset("end-1c")
        if len(marks) < 2 or not total:
            canvas.config(width=0)
            return
        if parts[0][1] not in self._KINDS:
            # Its band runs down to the first writing, so a headmatter part
            # after the caption is taken in with it.
            marks.insert(0, parts[0])
        width = PdfPane._RAIL_W
        canvas.config(width=width)
        try:
            height = canvas.winfo_height() or self._text.winfo_height()
        except tk.TclError:
            height = self._text.winfo_height()
        canvas.create_line(0, 0, 0, height, fill=PdfPane._RAIL_EDGE)
        bands = rail_bands(
            [self._offset(start) / total * height for start, _k, _l in marks],
            height, PdfPane._RAIL_MIN_BAND_H)
        rows: list[tuple] = []
        for (top, bottom), (start, kind, label) in zip(bands, marks):
            color = PART_COLORS.get(kind, _NOBODYS_COLOR)
            canvas.create_rectangle(
                2, top, width, bottom, width=0,
                fill=wash_hex(color, PdfPane._RAIL_BAND_WASH))
            canvas.create_rectangle(
                1, top, width, min(top + PdfPane._RAIL_TICK_H, bottom),
                width=0, fill=color)
            rows.append((top, bottom, start, label, kind))
        self.rows = rows

    def names(self) -> list:
        """Every writing on the rail, named for the flash beside it: the
        surname in caps, in the part's own colour, at the top of its band.  A
        syllabus or caption, being nobody's writing, is left unnamed."""
        rows = []
        for row in self.rows:
            top, _bottom, _start, label, kind = row[:5]
            if kind not in AUTHORED_PART_KINDS:
                continue
            rows.append((
                top,
                part_flash_name(label or "", kind),
                PART_COLORS.get(kind, _NOBODYS_COLOR),
            ))
        return rows


class ReaderMargins:
    """The page numbers left of *text* and the parts right of it.

    Where either stands in the window is the caller's to say: they are
    ``pages.canvas`` and ``parts.canvas``, made in *parent*."""

    def __init__(self, parent: tk.Misc, text: tk.Text, *, narrow: bool,
                 size: int, background: str, pages: Callable, parts: Callable,
                 on_width: Callable[[], None]) -> None:
        self._text = text
        self._redraw_pending = False
        self.pages = PageColumn(
            parent, text, narrow=narrow, size=size, background=background,
            pages=pages, on_width=on_width)
        self.parts = (PartRail if narrow else PartMap)(
            parent, text, size=size, background=background, parts=parts,
            pages=pages, on_jump=self.pages.draw)
        text.bind("<<WidgetViewSync>>", self._text_measured, add="+")

    def _text_measured(self, _event=None) -> None:
        """Set the parts out again now that Tk knows how tall every line is.
        It measures a long opinion a little at a time, and until it is done
        where a part begins is only its guess."""
        try:
            if (self._laid_out()
                    and not self._text.tk.call(self._text._w, "pendingsync")):
                self.parts.draw()
        except tk.TclError:
            pass                    # the window is closing

    def _laid_out(self) -> bool:
        """Whether the text has been given its width.  Until then it is one
        pixel wide, and measuring it wraps an opinion at every letter, which
        can hold the program up for half a minute."""
        return self._text.winfo_width() > 1

    def set_size(self, size: int) -> None:
        """Keep both in step with body type of *size*."""
        self.pages.set_size(size)
        self.parts.set_size(size)

    def text_scrolled(self) -> None:
        """Move the page numbers with the text.  The parts stand still."""
        self.pages.draw()

    def redraw_soon(self) -> None:
        """Redraw both once the text has settled (after a resize, font change,
        or fresh render).  Being given its width is a resize too, so there is
        nothing to do before then."""
        if self._redraw_pending:
            return
        self._redraw_pending = True

        def run() -> None:
            self._redraw_pending = False
            try:
                if self._laid_out():
                    self.pages.draw()
                    self.parts.draw()
            except tk.TclError:
                pass                # the window closed before it settled

        try:
            self._text.after_idle(run)
        except tk.TclError:
            self._redraw_pending = False
