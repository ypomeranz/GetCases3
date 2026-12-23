"""A PDF's pages on screen: drawn as they are scrolled to, zoomed, searched,
their citations clickable, and written out cropped as they are shown."""

from __future__ import annotations

import re
import threading
import tkinter as tk
from tkinter import ttk
from typing import Optional

from app_settings import output_margins
from bylines import AUTHORED_PART_KINDS, part_flash_name
from load_watch import load_step, yield_to_ui
from page_images import (
    dispose_photo,
    flush_tk_image_graveyard,
    make_safe_photo,
)
from part_rail import PDF_PART_COLORS, PartNameFlash, rail_bands, wash_hex
from pdf_pages import (
    BORDER_SCAN_DPI,
    crop_pdf_to_content,
    ink_on_white,
    lay_out_scan_pages,
    mask_boxes,
    ocr_text_block,
    page_fully_redacted,
    page_has_scan_background,
    page_is_scan,
    paint_out_pdf_redactions,
    pdf_ink_on_white,
    scan_border_mask,
    whiten_pdf_redactions,
)
from pdf_text import union_line_runs
from pdfium_lock import PDFIUM_LOCK
from reader_keys import accel_sequences, bind_find_keys
from running_head import (
    box_at_edge,
    draw_header_citation,
    header_citation_fit,
    header_redaction_box,
    print_header_font,
)


class ProvisionalMeta(list):
    """Page measurements of which only the first ``measured`` pages' crop
    was read; the rest are a guess the pane replaces once it has read them
    (see PdfPane.measure_pdf)."""

    def __init__(self, items, measured: int) -> None:
        super().__init__(items)
        self.measured = measured


def measure_pdf_pages(data: bytes) -> "Optional[list]":
    """The pages' measurements a PDF pane takes as it opens (see
    PdfPane.measure_pdf), taken on the calling worker thread instead, so
    the Tk thread — every window's — is not held while a long scan is
    measured.  Only the first pages' crop is read now (the rest follow once
    the window is up); a window going up meanwhile comes first.  None when
    they could not be taken; the pane then takes them itself."""
    try:
        load_step("Preparing the pages…")
        yield_to_ui()
        return PdfPane.measure_pdf(data, first=PdfPane._MEASURE_FIRST)
    except Exception as exc:
        print(f"[pdf] measuring the pages failed: {exc}")
        return None


class PdfPane(ttk.Frame):
    """A scrollable, lazily-rendered view of a PDF, embedded in the opinion
    window (pypdfium2 + Pillow).

    Pages are rendered to images only as they scroll near the viewport, and
    pages that scroll far away are released again, so even a long opinion stays
    light on memory.  Construction raises ImportError when pypdfium2/Pillow are
    not installed — the caller then offers to open the PDF in a browser.
    """

    _PAD = 12        # vertical gap between pages (px)
    _SCROLL_PX = 60  # wheel-notch scroll distance (px); canvas uses 1px units
    _MARGIN = 18     # small even margin drawn around the cropped page (px)
    # Kept above a line scrolled to mid-page, so the reader can see the tail of
    # what precedes it and knows they are not at the top of the page.
    _LINE_LEAD_IN = 28
    # How far the view may sit off a page's top and still count as being at it
    # (see turn_page) — the rounding a fractional scroll leaves behind.
    _PAGE_TOP_SLOP = 3
    _BBOX_SCALE = 0.6   # low-res render scale used to detect the content box
    _MEASURE_FIRST = 6  # pages whose crop is read before a scan is shown
    _INK_THRESH = 185   # grayscale < this counts as "ink" (ignores scan bg)
    _PROFILE_MIN = 2    # min avg ink (0-255) for a row/col to count as content
    _PAD_FRAC = 0.006   # tiny expansion of the detected box so glyphs aren't clipped
    _ZOOM_STEP = 1.25   # render-width multiplier per zoom notch
    _ZOOM_MIN_W = 240   # narrowest page render width (px)
    _ZOOM_MAX_W = 3200  # widest page render width (px)

    #: Glyph color used for citation links in ``link_style="recolor"`` mode —
    #: a light, readable blue standing in for the black ink.
    _RECOLOR_RGB = (47, 111, 214)

    # The opinion-parts rail beside the scrollbar (see set_section_marks).
    _RAIL_W = 13        # rail width (px)
    _RAIL_TICK_H = 3    # solid marker drawn at a part's first line (px)
    _RAIL_MIN_BAND_H = 14   # thinnest band, so a short part can be clicked (px)
    _RAIL_BG = "#f0f1f3"
    _RAIL_EDGE = "#cdd0d5"
    _RAIL_BAND_WASH = 0.80   # how far a part's band is blended toward white
    _PANE_BG = "#d9d9d9"     # the desk the pages lie on — what a name fades into

    # A resize this small is a hairline shift, not a reader asking for a
    # different page size; autofit ignores it (and its re-render).
    _AUTOFIT_SLOP = 3
    _AUTOFIT_DELAY = 120   # ms of quiet before an autofit re-layout (px drag)

    def __init__(self, parent: tk.Misc, pdf_bytes: bytes, width: int = 800,
                 margin: Optional[int] = None,
                 link_style: str = "tint",
                 uniform_crop: bool = False,
                 autofit: bool = False, on_zoom=None,
                 meta: "Optional[list]" = None) -> None:
        super().__init__(parent)
        self._disposed = False
        # Told the new percentage whenever the zoom changes, however it was
        # changed — a host showing the level (the floating viewer's strip) has
        # to follow Ctrl-wheel over the page too, not just its own buttons.
        self._on_zoom = on_zoom
        import pypdfium2 as pdfium
        from PIL import ImageTk  # noqa: F401  (availability check at construct)
        flush_tk_image_graveyard()

        self._pdf_bytes = pdf_bytes   # kept for the lossless text-preserving export
        # How citation links are shown: "tint" draws translucent highlight
        # boxes (the brief viewer); "recolor" repaints the citation's own
        # glyphs light blue and adds no box at all — the slip-opinion viewer,
        # where highlights would be intrusive.  Clicks in recolor mode are
        # hit-tested at the canvas level, since there is no overlay item.
        self._link_style = link_style
        self._doc = pdfium.PdfDocument(pdf_bytes)
        # White margin drawn around each cropped page; US Reports scans get a
        # roomier margin (their official typography sits in a small block).
        self._margin = self._MARGIN if margin is None else max(0, int(margin))
        self._base_w = max(240, int(width))    # the fit-to-window width (zoom 1.0)
        self._target_w = self._base_w          # current render width (zoom applied)
        self._page_x = self._PAD               # left x of each page; centered later
        self._photos: dict[int, object] = {}   # page → PhotoImage (kept alive)
        self._img_ids: dict[int, int] = {}      # page → canvas image id
        # Optional citation-link overlay (set via set_citation_links): per-page
        # clickable rectangles drawn on top of the rendered pages.
        self._cite_links: dict[int, list] = {}  # page → [(rect_pts, action, snippet)]
        self._overlay_ids: dict[int, list] = {}  # page → [canvas rectangle ids]
        self._cite_on_left = None
        self._cite_on_right = None
        # Pages whose links are *quiet*: clickable but drawn with no tint and
        # no recoloring (OCR-over-scan text, whose glyph boxes are imprecise).
        self._quiet_pages: set[int] = set()
        # Optional text find (enabled via enable_find): per-page char data, the
        # current match list, and the page→highlight-ids map.
        self._search_pages: Optional[list] = None
        self._search_matches: list = []   # [(page_index, [rect_pts, …]), …]
        self._search_cur: int = -1
        self._search_ids: dict[int, list] = {}
        self._find_bar = None
        self._find_showing = False
        self._find_after = None     # the search waiting for typing to pause
        # Mouse text selection (enabled with the text layer, see enable_find):
        # the anchor and range are (page_index, char_index) pairs.
        self._sel_bound = False
        self._sel_anchor: Optional[tuple[int, int]] = None
        self._sel_range: Optional[tuple] = None
        self._sel_ids: dict[int, list] = {}
        # Optional opinion-parts rail beside the scrollbar (set_section_marks):
        # the detected parts and, once drawn, their (y0, y1, part) rail bands.
        self._rail = None
        self._sections: list = []
        self._rail_spans: list = []
        # How fit-to-window tracks the room the pages actually have, re-measured
        # whenever the canvas is resized.  ``autofit`` fills that room, whatever
        # it is — for a window that is nothing but the page.  Otherwise the
        # caller's *width* is a cap: the pages are narrowed when there is less
        # room than that (a window narrower than the caller could guess, or a
        # strip packed beside them) and widened back up to it, never past it.
        self._autofit = bool(autofit)
        self._fit_cap: Optional[int] = None if autofit else self._base_w
        self._refit_after: Optional[str] = None

        # The canvas lives in a body frame so a find bar can sit above it.
        body = ttk.Frame(self)
        body.pack(side="top", fill="both", expand=True)
        self._body = body
        # Both scroll increments are 1px, so a wheel notch or an arrow key moves
        # the same distance on either axis (see _SCROLL_PX).
        canvas = tk.Canvas(body, bg=self._PANE_BG, highlightthickness=0,
                           yscrollincrement=1, xscrollincrement=1)
        vsb = ttk.Scrollbar(body, orient="vertical", command=canvas.yview)
        canvas.configure(yscrollcommand=self._on_yview)
        vsb.pack(side="right", fill="y")
        # A zoomed-in page is wider than the viewport, so it needs a horizontal
        # scrollbar to be reachable at all — but only then: it is packed and
        # unpacked by _update_scrollregion, so a page that fits shows nothing.
        hsb = ttk.Scrollbar(body, orient="horizontal", command=canvas.xview)
        canvas.configure(xscrollcommand=hsb.set)
        canvas.pack(side="left", fill="both", expand=True)
        self._canvas, self._vsb, self._hsb = canvas, vsb, hsb
        self._hsb_on = False
        # Using the scrollbar names every writing the rail maps, beside the
        # band it begins at, for as long as the scrolling lasts.
        self._part_flash = PartNameFlash(
            body, self._flash_rows, lambda: self._rail,
            backdrop=self._PANE_BG)
        self._part_flash.watch(vsb)

        # Detect each page's content box once with a quick low-resolution render
        # (independent of zoom), so the wide blank margins of court PDFs are
        # cropped to a small, even margin.  The layout is (re)built from this
        # cached metadata whenever the window resizes or the zoom changes.
        # Rendering every page takes a while on a long scan — seconds, all of
        # it with the Tk thread held — so a caller that fetched the pages on a
        # worker thread measures them there (``meta``, see measure_pdf) and
        # hands the answer over; only one that did not is measured here.
        with PDFIUM_LOCK:
            count = len(self._doc)
        # How many pages' crop the measurements read for real; the rest are
        # provisional, read in the background once the pane is up.
        measured = count
        if meta is not None and len(meta) == count:
            self._meta: list[tuple] = [tuple(m) for m in meta]
            measured = getattr(meta, "measured", count)
        else:
            self._meta = self._measure(self._doc)
        # As measured, before any shared crop is applied over it.
        self._raw_meta: list[tuple] = list(self._meta)
        if uniform_crop:
            self._apply_uniform_crop()

        self._rect_ids: list[int] = []
        self._slots: list[tuple] = []  # (y, slot_h, frac_box, render_scale)
        self._content_h = self._PAD
        self._layout()
        if measured < count:
            self._finish_measuring(measured, uniform_crop)

        canvas.bind("<Configure>", lambda _e: self._on_configure())
        canvas.bind("<MouseWheel>", self._on_wheel)            # Windows / macOS
        canvas.bind("<Button-4>", lambda _e: self._wheel(-1))  # X11 wheel up
        canvas.bind("<Button-5>", lambda _e: self._wheel(1))   # X11 wheel down
        # Ctrl + wheel zooms the page (matches the reader's Ctrl-wheel binding).
        canvas.bind("<Control-MouseWheel>",
                    lambda e: self.zoom(1 if e.delta > 0 else -1) or "break")
        canvas.bind("<Control-Button-4>", lambda _e: self.zoom(1) or "break")
        canvas.bind("<Control-Button-5>", lambda _e: self.zoom(-1) or "break")
        # Shift + wheel pans a zoomed page sideways, as does a trackpad's own
        # sideways swipe (X11 reports those as buttons 6 and 7 — a button number
        # Tk 8.6 refuses outright, so those two are bound only where they take).
        canvas.bind("<Shift-MouseWheel>", self._on_shift_wheel)
        canvas.bind("<Shift-Button-4>", lambda _e: self._shift_wheel(-1))
        canvas.bind("<Shift-Button-5>", lambda _e: self._shift_wheel(1))
        for seq, step in (("<Button-6>", -1), ("<Button-7>", 1)):
            try:
                canvas.bind(seq, lambda _e, s=step: self._hwheel(s))
            except tk.TclError:
                pass
        canvas.bind("<KeyPress-Up>",
                    lambda _e: self.scroll_key(-1) and "break")
        canvas.bind("<KeyPress-Down>",
                    lambda _e: self.scroll_key(1) and "break")
        # Left and Right turn the pages, as they do in every other PDF reader;
        # panning a zoomed-in page sideways moves to Shift with them (where the
        # wheel's own sideways pan already lives).
        canvas.bind("<KeyPress-Left>",
                    lambda _e: self.turn_page(-1) and "break")
        canvas.bind("<KeyPress-Right>",
                    lambda _e: self.turn_page(1) and "break")
        canvas.bind("<Shift-KeyPress-Left>", lambda _e: self._hwheel(-1))
        canvas.bind("<Shift-KeyPress-Right>", lambda _e: self._hwheel(1))
        # Take keyboard focus only when the reader intentionally clicks in the
        # PDF.  Focusing on hover can make some platforms raise this window just
        # because the pointer crossed it.
        canvas.bind("<Button-1>", lambda _e: canvas.focus_set(), add="+")
        # Release the page images/document even when the toplevel dies at the
        # Tcl level (window-manager close), where Python-side destroy() never
        # cascades down to this frame.
        self.bind("<Destroy>", lambda _e: self._dispose(), add="+")
        self.after(60, self._render_visible)

    # ------------------------------------------------------------------
    # Layout / zoom
    # ------------------------------------------------------------------

    def zoom_percent(self) -> int:
        """Current zoom level as a whole-number percentage of fit-to-window."""
        return int(round(100 * self._target_w / self._base_w))

    def zoom(self, delta: int) -> None:
        """Zoom in (delta > 0), out (delta < 0), or reset to fit (delta == 0).
        Re-lays out from cached page metadata, so only the render width changes
        — the (expensive) content-box detection is not repeated."""
        if delta == 0:
            new_w = self._base_w
        else:
            factor = self._ZOOM_STEP if delta > 0 else 1 / self._ZOOM_STEP
            new_w = int(round(self._target_w * factor))
        new_w = max(self._ZOOM_MIN_W, min(self._ZOOM_MAX_W, new_w))
        if new_w == self._target_w:
            return
        try:
            top_frac = self._canvas.yview()[0]
        except tk.TclError:
            top_frac = 0.0
        x_center = self._x_center()
        self._target_w = new_w
        self._layout()
        try:
            self._canvas.yview_moveto(top_frac)  # keep the same place in the doc
        except tk.TclError:
            pass
        # …and the same column of it: zooming in on a page wider than the view
        # should magnify what is in the middle, not jump to the left margin.
        self._center_x_at(x_center)
        self._render_visible()
        self._notify_zoom()

    def _notify_zoom(self) -> None:
        if self._on_zoom is None:
            return
        try:
            self._on_zoom(self.zoom_percent())
        except Exception as exc:
            print(f"[pdf] zoom callback failed: {exc}")

    def fit_to_view(self) -> None:
        """Re-measure fit-to-window from the room the pages actually have.

        The width the caller passed is only its estimate of the window it was
        building; the canvas can turn out narrower (a small screen, a resize, a
        strip packed beside the pages), and a page sized to the estimate is then
        clipped at the canvas edge.  Re-measuring keeps 100% meaning "as wide as
        fits", and keeps the reader's zoom ratio on top of it.  A no-op when the
        fit is already right, so it is cheap to call speculatively."""
        try:
            view_w = self._canvas.winfo_width()
        except tk.TclError:
            return
        if view_w <= 1:
            return          # not laid out yet — nothing to measure against
        want = max(self._ZOOM_MIN_W, view_w - 2 * self._PAD)
        if self._fit_cap is not None:
            want = min(want, self._fit_cap)
        if abs(want - self._base_w) <= self._AUTOFIT_SLOP:
            return
        self._refit_by(want - self._base_w)

    def _refit_by(self, delta: int) -> None:
        """Move the fit-to-window width by *delta* px, keeping the current zoom
        ratio, and re-lay the pages out at the same place in the document."""
        if not delta or self._base_w <= 0:
            return
        ratio = self._target_w / self._base_w
        self._base_w = max(self._ZOOM_MIN_W, self._base_w + delta)
        self._target_w = max(
            self._ZOOM_MIN_W,
            min(self._ZOOM_MAX_W, int(round(self._base_w * ratio))),
        )
        try:
            top_frac = self._canvas.yview()[0]
        except tk.TclError:
            top_frac = 0.0
        self._layout()
        try:
            self._canvas.yview_moveto(top_frac)
        except tk.TclError:
            pass
        self._render_visible()
        self._notify_zoom()   # the ratio held, but rounding may have moved it

    def _page_left(self) -> int:
        """Left x for each page so it's centred when the canvas is wider than
        the page, and flush at the gutter otherwise."""
        try:
            view_w = self._canvas.winfo_width()
        except tk.TclError:
            view_w = 0
        full_w = self._target_w + 2 * self._PAD
        if view_w > full_w:
            return (view_w - self._target_w) // 2
        return self._PAD

    def _update_scrollregion(self) -> None:
        try:
            view_w = self._canvas.winfo_width()
        except tk.TclError:
            view_w = 0
        # Span the viewport when the page is narrower than it, so the centred
        # page stays put with no spurious horizontal scrolling.
        content_w = self._target_w + 2 * self._PAD
        width = max(view_w, content_w)
        self._canvas.configure(scrollregion=(0, 0, width, self._content_h))
        self._show_hsb(view_w > 1 and content_w > view_w)

    def _show_hsb(self, needed: bool) -> None:
        """Pack the horizontal scrollbar only while the page overflows the
        viewport, so a page that fits is framed by nothing but its own margin.

        Decided from the layout numbers rather than from the scroll callback:
        packing a scrollbar changes the viewport, and a bar that hid or showed
        itself from inside its own ``xscrollcommand`` could oscillate."""
        needed = bool(needed)
        if needed == self._hsb_on:
            return
        self._hsb_on = needed
        try:
            if needed:
                # Before the canvas in the packing order, so the two scrollbars
                # meet in the corner instead of one running under the other.
                self._hsb.pack(side="bottom", fill="x", before=self._canvas)
            else:
                self._hsb.pack_forget()
                self._canvas.xview_moveto(0.0)   # nothing left to pan to
        except tk.TclError:
            pass

    def _x_overflow(self) -> bool:
        """Whether the page is wider than the viewport at the current zoom."""
        return self._hsb_on

    def _center_x_at(self, center: float) -> None:
        """Pan so *center* (a fraction of the page's width) sits in the middle
        of the viewport — how a zoom keeps looking at the same column."""
        try:
            first, last = self._canvas.xview()
            span = last - first
            self._canvas.xview_moveto(
                max(0.0, min(1.0 - span, center - span / 2))
            )
        except (tk.TclError, ValueError):
            pass

    def _x_center(self) -> float:
        """The fraction of the page's width currently in the middle of view."""
        try:
            first, last = self._canvas.xview()
        except (tk.TclError, ValueError):
            return 0.5
        return (first + last) / 2

    def _layout(self) -> None:
        """(Re)build one white slot per page at the current zoom, centred."""
        c = self._canvas
        c.delete("all")
        self._rect_ids = []
        self._slots = []
        for photo in self._photos.values():
            dispose_photo(photo)
        self._photos.clear()
        self._img_ids.clear()
        self._overlay_ids.clear()
        self._search_ids.clear()
        self._sel_ids.clear()
        self._inner_w = max(1, self._target_w - 2 * self._margin)
        self._page_x = self._page_left()
        y = self._PAD
        for (w_pt, h_pt, frac) in self._meta:
            fl, ft, fr, fb = frac
            cw_pt = max(1.0, (fr - fl) * w_pt)
            ch_pt = max(1.0, (fb - ft) * h_pt)
            render_scale = self._inner_w / cw_pt
            slot_h = int(round(ch_pt * render_scale)) + 2 * self._margin
            rid = c.create_rectangle(
                self._page_x, y, self._page_x + self._target_w, y + slot_h,
                fill="white", outline="#b8b8b8")
            self._rect_ids.append(rid)
            self._slots.append((y, slot_h, frac, render_scale))
            y += slot_h + self._PAD
        self._content_h = y
        self._update_scrollregion()
        # Every part moved with the pages (a zoom rebuilds the layout).
        if getattr(self, "_rail", None) is not None:
            self._draw_section_rail()

    def _on_configure(self) -> None:
        """Recentre on resize without a full re-render when the zoom is steady."""
        new_x = self._page_left()
        if new_x != self._page_x:
            dx = new_x - self._page_x
            self._page_x = new_x
            for rid in self._rect_ids:
                self._canvas.move(rid, dx, 0)
            for iid in self._img_ids.values():
                self._canvas.move(iid, dx, 0)
            for ids in self._overlay_ids.values():
                for oid in ids:
                    self._canvas.move(oid, dx, 0)
            for ids in self._search_ids.values():
                for oid in ids:
                    self._canvas.move(oid, dx, 0)
            for ids in self._sel_ids.values():
                for oid in ids:
                    self._canvas.move(oid, dx, 0)
        self._update_scrollregion()
        self._render_visible()
        self._schedule_refit()

    def _schedule_refit(self) -> None:
        """Coalesce the resizes of a window drag into one re-fit."""
        if self._refit_after is not None:
            try:
                self.after_cancel(self._refit_after)
            except tk.TclError:
                pass
            self._refit_after = None
        try:
            self._refit_after = self.after(self._AUTOFIT_DELAY,
                                           self._run_refit)
        except tk.TclError:
            pass

    def _run_refit(self) -> None:
        self._refit_after = None
        self.fit_to_view()

    @classmethod
    def _measure(cls, doc, first: Optional[int] = None, start: int = 0,
                 between_pages=None) -> list:
        """(width pt, height pt, content box) for every page of *doc* from
        *start* on, from a quick low-resolution render.  PDFium's lock is
        taken a page at a time — the renders on other threads go on between
        them — and the ink profile is read outside it.

        ``first``: render only that many pages; the rest are sized, and their
        box left None, for :meth:`measure_pdf` to fill in provisionally.
        ``between_pages`` is called before each page (see yield_to_ui)."""
        full = (0.0, 0.0, 1.0, 1.0)
        meta: list[tuple] = []
        with PDFIUM_LOCK:
            count = len(doc)
        for i in range(start, count):
            if between_pages is not None:
                between_pages()
            if first is not None and i >= first:
                # A page's size is read without decoding its image.
                with PDFIUM_LOCK:
                    page = doc[i]
                    try:
                        w_pt, h_pt = page.get_size()
                    finally:
                        page.close()
                meta.append((w_pt, h_pt, None))
                continue
            lo = None
            with PDFIUM_LOCK:
                page = doc[i]
                try:
                    w_pt, h_pt = page.get_size()
                    try:
                        lo = page.render(scale=cls._BBOX_SCALE).to_pil()
                    except Exception:
                        lo = None
                finally:
                    page.close()
            try:
                frac = cls._content_frac(lo) if lo is not None else full
            except Exception:
                frac = full
            meta.append((w_pt, h_pt, frac))
        return meta

    @classmethod
    def measure_pdf(cls, pdf_bytes: bytes,
                    first: Optional[int] = None) -> list:
        """The measurements a pane takes of *pdf_bytes* as it opens (see
        _measure), taken on whatever thread calls this — a worker's, so the
        pane that shows the pages need not take them on the Tk thread.

        ``first``: read only the first so many pages' crop — every page of a
        long scan has its image decoded to find it, three seconds' worth on
        a ninety-page Library of Congress scan, all before the window opens.
        The rest are given a provisional crop (:meth:`_provisional`) and the
        answer says so (:class:`ProvisionalMeta`); the pane showing them
        reads them for real in the background (see _finish_measuring)."""
        import pypdfium2 as pdfium

        with PDFIUM_LOCK:
            doc = pdfium.PdfDocument(pdf_bytes)
        try:
            meta = cls._measure(doc, first=first)
        finally:
            with PDFIUM_LOCK:
                doc.close()
        if first is None or all(m[2] is not None for m in meta):
            return meta
        return ProvisionalMeta(cls._provisional(meta), measured=first)

    @staticmethod
    def _provisional(meta: list) -> list:
        """*meta* with every page not yet read given the box the pages read
        so far share — the box _apply_uniform_crop would make of them, which
        on the same-template pages of one opinion is what the rest will come
        to — or, where the pages differ in size or none was read with
        confidence, the whole page."""
        full = (0.0, 0.0, 1.0, 1.0)
        widths = [m[0] for m in meta]
        heights = [m[1] for m in meta]
        boxes = [m[2] for m in meta if m[2] is not None and m[2] != full]
        guess = full
        if (boxes and max(widths) > 0 and max(heights) > 0
                and (max(widths) - min(widths)) / max(widths) <= 0.03
                and (max(heights) - min(heights)) / max(heights) <= 0.03):
            guess = (min(b[0] for b in boxes), min(b[1] for b in boxes),
                     max(b[2] for b in boxes), max(b[3] for b in boxes))
        return [(w, h, frac if frac is not None else guess)
                for w, h, frac in meta]

    def _finish_measuring(self, start: int, uniform_crop: bool) -> None:
        """Read, in the background, the crop of the pages measure_pdf left
        provisional — page *start* on — and lay the pages out again if that
        changes anything, the reader kept where they were."""
        data = self._pdf_bytes

        def run() -> None:
            import pypdfium2 as pdfium
            yield_to_ui()
            try:
                with PDFIUM_LOCK:
                    doc = pdfium.PdfDocument(data)
                try:
                    rest = type(self)._measure(doc, start=start,
                                               between_pages=yield_to_ui)
                finally:
                    with PDFIUM_LOCK:
                        doc.close()
            except Exception as exc:
                print(f"[pdf] measuring the rest of the pages failed: {exc}")
                return
            try:
                self.after(0, self._take_measured, start, rest, uniform_crop)
            except (RuntimeError, tk.TclError):
                pass        # the pane has gone

        threading.Thread(target=run, daemon=True).start()

    def _take_measured(self, start: int, rest: list,
                       uniform_crop: bool) -> None:
        """The pages from *start* on, measured: their crop replaces the
        provisional one, and the pages are laid out again only if that moved
        anything."""
        if self._disposed or start + len(rest) != len(self._meta):
            return
        self._raw_meta = list(self._raw_meta[:start]) + list(rest)
        was = list(self._meta)
        self._meta = list(self._raw_meta)
        if uniform_crop:
            self._apply_uniform_crop()
        if self._meta == was:
            return
        anchor = self._view_anchor()
        try:
            self._layout()
            self._restore_anchor(anchor)
        except tk.TclError:
            return
        self._render_visible()

    def _view_anchor(self) -> "Optional[tuple[int, float]]":
        """The page at the top of the view, and how far into it the view
        begins (a fraction of the page) — what keeps the reader's place
        across a new layout."""
        try:
            view_top = self._canvas.canvasy(0)
        except tk.TclError:
            return None
        for i, slot in enumerate(self._slots):
            y, slot_h = slot[0], slot[1]
            if view_top < y + slot_h + self._PAD:
                return i, (view_top - y) / max(1, slot_h)
        return None

    def _restore_anchor(self, anchor) -> None:
        if anchor is None or self._content_h <= 0:
            return
        i, into = anchor
        if not 0 <= i < len(self._slots):
            return
        y, slot_h = self._slots[i][0], self._slots[i][1]
        self._canvas.yview_moveto(
            max(0.0, (y + into * slot_h) / self._content_h))

    @classmethod
    def _content_frac(cls, img) -> tuple:
        """Fractional content box (l, t, r, b in 0..1) of `img` — the area
        holding actual text/figures, found from row/column ink projections so
        scanner speckle in the margins doesn't defeat the crop.  Returns the
        full page when nothing plausible is found."""
        from PIL import Image
        full = (0.0, 0.0, 1.0, 1.0)
        W, H = img.size
        if W < 8 or H < 8:
            return full
        mask = img.convert("L").point(
            lambda p: 255 if p < cls._INK_THRESH else 0)
        cols = mask.resize((W, 1), Image.BOX).tobytes()  # avg ink per column
        rows = mask.resize((1, H), Image.BOX).tobytes()  # avg ink per row

        def span(profile, n):
            idx = [k for k, v in enumerate(profile) if v > cls._PROFILE_MIN]
            return (idx[0], idx[-1] + 1) if idx else (0, n)

        l, r = span(cols, W)
        t, b = span(rows, H)
        fl, ft = l / W - cls._PAD_FRAC, t / H - cls._PAD_FRAC
        fr, fb = r / W + cls._PAD_FRAC, b / H + cls._PAD_FRAC
        fl, ft = max(0.0, fl), max(0.0, ft)
        fr, fb = min(1.0, fr), min(1.0, fb)
        # Ignore implausible crops (blank page, or so tight it's likely noise).
        if (fr - fl) < 0.15 or (fb - ft) < 0.15:
            return full
        # Redacted case.law scans can contain full-height/full-width black bars
        # plus sparse text at the opposite edge.  Projection cropping may then
        # look confident while cutting off edge characters. Treat those one-side
        # crops as uncertain and leave the page whole.
        if (ft <= cls._PAD_FRAC and fb >= 1.0 - cls._PAD_FRAC
                and (fl > 0.03 or fr < 0.97)):
            return full
        if (fl <= cls._PAD_FRAC and fr >= 1.0 - cls._PAD_FRAC
                and (ft > 0.03 or fb < 0.97)):
            return full
        return (fl, ft, fr, fb)

    def _apply_uniform_crop(self) -> None:
        """Use one shared crop box for confident same-template opinion pages."""
        if len(self._meta) < 2:
            return
        widths = [m[0] for m in self._meta]
        heights = [m[1] for m in self._meta]
        max_w, max_h = max(widths), max(heights)
        if max_w <= 0 or max_h <= 0:
            return
        if ((max_w - min(widths)) / max_w > 0.03
                or (max_h - min(heights)) / max_h > 0.03):
            return
        full = (0.0, 0.0, 1.0, 1.0)
        boxes = [m[2] for m in self._meta if m[2] != full]
        if not boxes:
            return
        fl = max(0.0, min(b[0] for b in boxes))
        ft = max(0.0, min(b[1] for b in boxes))
        fr = min(1.0, max(b[2] for b in boxes))
        fb = min(1.0, max(b[3] for b in boxes))
        if (fr - fl) < 0.15 or (fb - ft) < 0.15:
            return
        common = (fl, ft, fr, fb)
        # A full-page box means detection was not confident for that page
        # (blank, noisy, or real content spanning the page). Do not force the
        # shared crop onto those pages; that can cut off text on case.law scans.
        self._meta = [
            (w_pt, h_pt, common if frac != full else full)
            for w_pt, h_pt, frac in self._meta
        ]

    def _on_yview(self, first: str, last: str) -> None:
        self._vsb.set(first, last)
        self._render_visible()

    def _on_wheel(self, e) -> None:
        self._wheel(-1 if e.delta > 0 else 1)

    def _wheel(self, direction: int) -> None:
        self._canvas.yview_scroll(direction * self._SCROLL_PX, "units")

    def _shift_wheel(self, direction: int) -> str:
        """Shift + wheel pans a zoomed page sideways; with nothing to pan it
        scrolls the document, exactly as the unmodified wheel would."""
        if self._hwheel(direction) is None:
            self._wheel(direction)
        return "break"

    def _on_shift_wheel(self, e) -> str:
        return self._shift_wheel(-1 if getattr(e, "delta", 0) > 0 else 1)

    def _hwheel(self, direction: int):
        """Pan sideways, or return None when the page has no width to spare."""
        if not self._x_overflow():
            return None      # nothing to pan; leave the event to the window
        try:
            self._canvas.xview_scroll(direction * self._SCROLL_PX, "units")
        except tk.TclError:
            return None
        self._render_visible()
        return "break"

    def take_focus(self) -> None:
        """Give the page canvas the keyboard.  For a window whose only content
        is the PDF: the arrow keys — Up/Down scrolling, Left/Right turning the
        pages, Shift with them panning a zoomed page — then work without the
        reader having to click the page first."""
        try:
            self._canvas.focus_set()
        except tk.TclError:
            pass

    def scroll_key(self, direction: int) -> bool:
        """Scroll one keyboard step; shared by the canvas and its host window."""
        if self._disposed:
            return False
        self._wheel(-1 if direction < 0 else 1)
        return True

    def _render_visible(self) -> None:
        flush_tk_image_graveyard()
        c = self._canvas
        try:
            top = c.canvasy(0)
            view_h = c.winfo_height()
        except tk.TclError:
            return
        lo, hi = top - view_h, top + 2 * view_h   # ~one screen of buffer
        for i, (y, slot_h, _frac, _scale) in enumerate(self._slots):
            near = (y + slot_h) >= lo and y <= hi
            if near and i not in self._img_ids:
                self._render_page(i)
            elif not near and i in self._img_ids:
                c.delete(self._img_ids.pop(i))
                dispose_photo(self._photos.pop(i, None))
                for oid in self._overlay_ids.pop(i, []):
                    c.delete(oid)
                for oid in self._search_ids.pop(i, []):
                    c.delete(oid)
                for oid in self._sel_ids.pop(i, []):
                    c.delete(oid)

    def _render_page(self, i: int) -> None:
        from PIL import Image
        y, slot_h, frac, scale = self._slots[i]
        with PDFIUM_LOCK:
            page = self._doc[i]
            try:
                full = page.render(scale=scale).to_pil()
            finally:
                page.close()
        fl, ft, fr, fb = frac
        W, H = full.size
        content = full.crop((int(fl * W), int(ft * H),
                             int(round(fr * W)), int(round(fb * H))))
        if self._link_style == "recolor" and self._cite_links.get(i):
            content = self._recolor_citations(content, i, scale,
                                              int(fl * W), int(ft * H))
        # Snap to the exact content box so every page lines up with a uniform
        # margin, then mount it on a white page of the slot's size.
        inner_h = max(1, slot_h - 2 * self._margin)
        if content.size != (self._inner_w, inner_h):
            content = content.resize((self._inner_w, inner_h), Image.LANCZOS)
        canvas_img = Image.new("RGB", (self._target_w, slot_h), "white")
        canvas_img.paste(content, (self._margin, self._margin))
        photo = make_safe_photo(canvas_img)
        self._photos[i] = photo
        self._img_ids[i] = self._canvas.create_image(
            self._page_x, y, anchor="nw", image=photo)
        # Search highlights and the text selection sit just above the page
        # image; citation overlays are drawn last so they stay clickable on
        # top of any overlapping highlight.
        self._draw_search(i)
        self._draw_selection(i)
        self._draw_overlays(i)

    # ------------------------------------------------------------------
    # Citation-link overlay
    # ------------------------------------------------------------------

    def set_citation_links(self, page_links: dict,
                           on_left=None, on_right=None,
                           quiet_pages: "Optional[set[int]]" = None) -> None:
        """Attach clickable citation overlays.  ``page_links`` maps a page index
        to ``[(rect_pts, action, snippet), …]`` (see
        :func:`detect_pdf_citation_links`).  ``on_left(action, snippet)`` fires
        on a left click, ``on_right(action, snippet)`` on a right click.
        Links on a page in ``quiet_pages`` (OCR-over-scan text, whose glyph
        boxes are imprecise) are drawn with no tint or recoloring at all but
        stay clickable, dispatched at the canvas level.  Redraws the overlays
        on every page currently on screen (in recolor mode the pages
        themselves are re-rendered, since the link color is baked into the
        page image)."""
        self._cite_links = page_links or {}
        self._cite_on_left = on_left
        self._cite_on_right = on_right
        self._quiet_pages = set(quiet_pages or ())
        if self._link_style == "recolor":
            self._bind_recolor_events()
            c = self._canvas
            for i in list(self._img_ids):   # drop stale renders; re-render blue
                c.delete(self._img_ids.pop(i))
                dispose_photo(self._photos.pop(i, None))
            self._render_visible()
            return
        if self._quiet_pages:
            self._bind_recolor_events()   # canvas-level clicks for quiet links
        for i in list(self._img_ids):
            self._draw_overlays(i)

    def _recolor_citations(self, content, i: int, scale: float,
                           crop_x: int, crop_y: int):
        """Repaint the ink of page *i*'s citation spans light blue on the
        cropped page image.  Only dark (glyph) pixels inside each citation
        rectangle are recolored, so the shapes stay crisp and the paper stays
        white — the text simply *is* blue, with no highlight box."""
        from PIL import Image
        if i in self._quiet_pages:
            return content   # OCR page: leave the scan untouched (quiet links)
        _w_pt, h_pt, _frac = self._meta[i]
        if content.mode != "RGB":
            content = content.convert("RGB")
        W, H = content.size
        blue = Image.new("RGB", (1, 1), self._RECOLOR_RGB)
        for rect, _action, _snippet in self._cite_links.get(i, ()):
            l, b, r, t = rect
            x0 = int(l * scale) - crop_x - 1
            x1 = int(round(r * scale)) - crop_x + 1
            y0 = int((h_pt - t) * scale) - crop_y - 1
            y1 = int(round((h_pt - b) * scale)) - crop_y + 1
            x0, y0 = max(0, x0), max(0, y0)
            x1, y1 = min(W, x1), min(H, y1)
            if x1 <= x0 or y1 <= y0:
                continue
            box = (x0, y0, x1, y1)
            region = content.crop(box)
            mask = region.convert("L").point(
                lambda p: 255 if p < 160 else 0)
            content.paste(blue.resize(region.size), box, mask)
        return content

    def _bind_recolor_events(self) -> None:
        """Canvas-level hover/click dispatch for recolor mode, where the links
        have no overlay items to bind to."""
        if getattr(self, "_recolor_bound", False):
            return
        self._recolor_bound = True
        c = self._canvas
        c.bind("<Motion>", self._on_recolor_motion, add="+")
        c.bind("<Button-1>", lambda e: self._on_recolor_click(e, left=True),
               add="+")
        c.bind("<Button-3>", lambda e: self._on_recolor_click(e, left=False),
               add="+")

    def _link_at(self, event) -> "Optional[tuple]":
        """The (action, snippet) under a mouse event, or None.  In tint mode
        only the *quiet* pages' links are canvas-dispatched — the tinted
        rectangles have their own item bindings."""
        try:
            x = self._canvas.canvasx(event.x)
            y = self._canvas.canvasy(event.y)
        except tk.TclError:
            return None
        for i in list(self._img_ids):
            if self._link_style != "recolor" and i not in self._quiet_pages:
                continue
            for rect, action, snippet in self._cite_links.get(i, ()):
                x0, y0, x1, y1 = self._rect_to_canvas(i, rect)
                if x0 - 1 <= x <= x1 + 1 and y0 - 1 <= y <= y1 + 1:
                    return action, snippet
        return None

    def _over_overlay_item(self) -> bool:
        """True when the pointer sits on a tinted overlay rectangle (whose
        own item bindings handle the cursor and the click)."""
        try:
            return "cite_ov" in self._canvas.gettags("current")
        except tk.TclError:
            return False

    def _on_recolor_motion(self, event) -> None:
        if self._over_overlay_item():
            return
        try:
            self._canvas.config(
                cursor="hand2" if self._link_at(event) else "")
        except tk.TclError:
            pass

    def _on_recolor_click(self, event, left: bool):
        if self._over_overlay_item():
            return None
        hit = self._link_at(event)
        if not hit:
            return None
        cb = self._cite_on_left if left else self._cite_on_right
        if cb is not None:
            cb(*hit)
        return "break"

    def _page_point_y(self, i: int, y_pt: float) -> float:
        """Canvas y of the PDF-point height *y_pt* on page *i* — the vertical
        half of :meth:`_rect_to_canvas`, for callers with a height but no box."""
        y, _slot_h, frac, scale = self._slots[i]
        _fl, ft, _fr, _fb = frac
        _w_pt, h_pt, _ = self._meta[i]
        return y + self._margin + scale * h_pt * (1.0 - ft) - scale * y_pt

    def scroll_to_page(self, i: int, y_pt: "Optional[float]" = None) -> None:
        """Scroll so page *i* starts at the top of the view, or — given *y_pt*,
        a height on that page in PDF points — so the line at that height does.
        A little of what precedes it is left showing, so the reader can see
        they have landed inside the page rather than at its top."""
        if not (0 <= i < len(self._slots)) or self._content_h <= 0:
            return
        top = self._slots[i][0] - self._PAD
        if y_pt is not None:
            try:
                top = self._page_point_y(i, y_pt) - self._LINE_LEAD_IN
            except (IndexError, TypeError, ValueError):
                pass
        try:
            self._canvas.yview_moveto(max(0.0, top / self._content_h))
        except tk.TclError:
            pass
        self._render_visible()

    def turn_page(self, direction: int) -> bool:
        """Turn to the next page (*direction* > 0) or back to the one before —
        Right and Left, on every view that shows a PDF.

        Forward lands on the first page beginning below the top of the view,
        back on the last one beginning above it.  So a page read part-way down
        goes back to its own top before it goes to the page before it, and
        neither key can skip a page the reader has not seen.  At either end of
        the document the key is still the pane's — it simply has nowhere left
        to go.  False only when there are no pages at all, which leaves the
        key to whatever else in the window wants it.
        """
        if self._disposed or not self._slots:
            return False
        try:
            view_top = self._canvas.canvasy(0)
        except tk.TclError:
            return False
        # Where each page begins, in canvas pixels: what scroll_to_page puts
        # at the top of the view.
        tops = [slot[0] - self._PAD for slot in self._slots]
        if direction > 0:
            target = next((i for i, y in enumerate(tops)
                           if y > view_top + self._PAGE_TOP_SLOP),
                          len(tops) - 1)
        else:
            target = next((i for i in reversed(range(len(tops)))
                           if tops[i] < view_top - self._PAGE_TOP_SLOP), 0)
        self.scroll_to_page(target)
        return True

    # ------------------------------------------------------------------
    # Opinion-parts rail (beside the scrollbar)
    # ------------------------------------------------------------------

    def set_section_marks(self, sections: list) -> None:
        """Map the opinion's parts onto a slim rail beside the scrollbar, so a
        reader dragging the thumb can see how far down a concurrence or dissent
        begins — and click straight to it.

        ``sections`` is what :func:`slip_opinion.detect_sections` returned: each
        part contributes a washed band covering the stretch of the document it
        occupies — widened to ``_RAIL_MIN_BAND_H`` where that is too short to
        click — with its kind's color, and a solid marker on its first line.
        Fewer than two parts is nothing to navigate between, and takes an
        existing rail away again.  Deciding *which* documents deserve a rail is
        the caller's: a PDF with no separate writing does not need one.
        """
        sections = [s for s in (sections or [])
                    if getattr(s, "start_page", None) is not None]
        if len(sections) < 2:
            self._sections = []
            self._rail_spans = []
            if self._rail is not None:
                self._part_flash.hide()
                self._rail.destroy()
                self._rail = None
                self.after_idle(self.fit_to_view)  # pages get the room back
            return
        self._sections = sections
        if self._rail is None:
            rail = tk.Canvas(self._body, width=self._RAIL_W, bg=self._RAIL_BG,
                             highlightthickness=0, cursor="hand2",
                             takefocus=0)
            # Packed after the scrollbar so it sits just inside it, sharing the
            # full height its thumb travels over.
            rail.pack(side="right", fill="y", after=self._vsb)
            rail.bind("<Configure>", lambda _e: self._draw_section_rail())
            rail.bind("<Button-1>", self._on_rail_click)
            self._rail = rail
            # No hover tip naming one band at a time: pointing at the rail (or
            # at the scrollbar) names every writing at once instead.
            self._part_flash.watch(rail)
            # The rail takes its column out of the page area; re-fit the pages
            # to what is left rather than leaving one clipped by the strip that
            # just appeared.  The canvas resize behind it re-fits again, and
            # both compute the same absolute width, so the two agree.
            self.after_idle(self.fit_to_view)
        self._draw_section_rail()

    def has_section_marks(self) -> bool:
        return self._rail is not None

    def _section_doc_y(self, sec) -> float:
        """Where *sec* begins, in canvas y — its opening line when the part
        starts partway down a page, else the top of that page."""
        page = max(0, min(int(getattr(sec, "start_page", 0) or 0),
                          len(self._slots) - 1))
        start_at = getattr(sec, "start_at", None)
        if start_at:
            page = max(0, min(int(start_at[0]), len(self._slots) - 1))
            try:
                return float(self._page_point_y(page, float(start_at[1])))
            except (IndexError, TypeError, ValueError):
                pass
        return float(self._slots[page][0] - self._PAD)

    def _draw_section_rail(self) -> None:
        """(Re)draw the bands and markers for the current layout — the rail is
        rebuilt from scratch after a zoom, which moves every part."""
        rail = self._rail
        if rail is None:
            return
        rail.delete("all")
        self._rail_spans = []
        if not (self._sections and self._slots and self._content_h > 0):
            return
        h = max(1, rail.winfo_height())
        w = self._RAIL_W
        rail.create_line(0, 0, 0, h, fill=self._RAIL_EDGE)
        bands = rail_bands(
            [self._section_doc_y(sec) / self._content_h * h
             for sec in self._sections],
            h, self._RAIL_MIN_BAND_H)
        for (y0, y1), sec in zip(bands, self._sections):
            color = PDF_PART_COLORS.get(getattr(sec, "kind", ""), "#666666")
            rail.create_rectangle(
                2, y0, w, y1, width=0,
                fill=wash_hex(color, self._RAIL_BAND_WASH))
            rail.create_rectangle(
                1, y0, w, min(y0 + self._RAIL_TICK_H, y1), width=0, fill=color)
            self._rail_spans.append((y0, y1, sec))

    def _flash_rows(self) -> list:
        """Every writing the rail maps, named for the flash beside it: the
        surname in caps, in the part's own colour, at the top of its band.

        A syllabus is nobody's writing and is left unnamed — its band is what
        the Court's opinion begins under, and that one is named."""
        rows = []
        for y0, _y1, sec in self._rail_spans:
            kind = getattr(sec, "kind", "")
            if kind not in AUTHORED_PART_KINDS:
                continue
            rows.append((
                y0,
                part_flash_name(getattr(sec, "label", "") or "", kind),
                PDF_PART_COLORS.get(kind, "#666666"),
            ))
        return rows

    def _section_at_rail_y(self, y: float):
        """The part whose band covers rail height *y*, or the nearest one."""
        spans = self._rail_spans
        if not spans:
            return None
        if y < spans[0][0]:
            return spans[0][2]
        for y0, y1, sec in spans:
            if y0 <= y < y1:
                return sec
        return spans[-1][2]

    def _on_rail_click(self, event) -> None:
        sec = self._section_at_rail_y(event.y)
        if sec is None:
            return
        start_at = getattr(sec, "start_at", None)
        if start_at:
            self.scroll_to_page(int(start_at[0]), float(start_at[1]))
        else:
            self.scroll_to_page(int(getattr(sec, "start_page", 0) or 0))

    def viewport_anchor(self) -> "Optional[tuple[int, float]]":
        """Return the PDF page and point-height nearest the reading position.

        ``scroll_to_page`` deliberately leaves a small lead-in above a matched
        line.  Add that lead-in back here so the two operations are inverses,
        even when the PDF pane is zoomed or its pages have been cropped.
        """
        if not self._slots:
            return None
        try:
            target_y = self._canvas.canvasy(0) + self._LINE_LEAD_IN
        except tk.TclError:
            return None
        # Pick the slot containing the reading line. In a gap between pages,
        # use the closest page edge instead of dropping the location.
        page_i = min(
            range(len(self._slots)),
            key=lambda i: (
                0.0
                if self._slots[i][0]
                <= target_y
                <= self._slots[i][0] + self._slots[i][1]
                else min(
                    abs(target_y - self._slots[i][0]),
                    abs(target_y - (self._slots[i][0] + self._slots[i][1])),
                )
            ),
        )
        y, _slot_h, frac, scale = self._slots[page_i]
        _fl, ft, _fr, _fb = frac
        _w_pt, h_pt, _ = self._meta[page_i]
        if not scale:
            return page_i, h_pt
        y_pt = h_pt * (1.0 - ft) - (
            target_y - y - self._margin
        ) / scale
        return page_i, max(0.0, min(float(h_pt), float(y_pt)))

    def _rect_to_canvas(self, i: int, rect: tuple) -> tuple:
        """Map a PDF-point box ``(l, b, r, t)`` on page *i* to canvas coordinates
        ``(x0, y0, x1, y1)`` using the same scale/crop the page image used."""
        y, _slot_h, frac, scale = self._slots[i]
        fl, ft, _fr, _fb = frac
        w_pt, h_pt, _ = self._meta[i]
        x_off = self._page_x + self._margin - scale * fl * w_pt
        y_off = y + self._margin + scale * h_pt * (1.0 - ft)
        l, b, r, t = rect
        return (x_off + scale * l, y_off - scale * t,
                x_off + scale * r, y_off - scale * b)

    def _draw_overlays(self, i: int) -> None:
        """(Re)draw the clickable citation rectangles for page *i* on top of its
        rendered image.  Recolor mode draws nothing — the links are painted
        into the page image and clicks are canvas-level."""
        if self._link_style == "recolor":
            return
        c = self._canvas
        for oid in self._overlay_ids.pop(i, []):
            c.delete(oid)
        links = self._cite_links.get(i)
        if not links or i >= len(self._slots):
            return
        if i in self._quiet_pages:
            return   # quiet page: no tint; clicks are canvas-dispatched
        ids: list = []
        for rect, action, snippet in links:
            x0, y0, x1, y1 = self._rect_to_canvas(i, rect)
            cat = brief_action_category(action[0])
            oid = c.create_rectangle(
                x0, y0, x1, y1, width=0, tags=("cite_ov",),
                fill=BRIEF_TINTS.get(cat, "#cfe2ff"), stipple="gray50",
                activefill=BRIEF_TINTS.get(cat, "#cfe2ff"), activestipple="gray25",
            )
            c.tag_bind(oid, "<Enter>",
                       lambda _e: c.config(cursor="hand2"))
            c.tag_bind(oid, "<Leave>", lambda _e: c.config(cursor=""))
            c.tag_bind(oid, "<Button-1>",
                       lambda _e, a=action, s=snippet: self._fire_cite(
                           self._cite_on_left, a, s))
            c.tag_bind(oid, "<Button-3>",
                       lambda _e, a=action, s=snippet: self._fire_cite(
                           self._cite_on_right, a, s))
            ids.append(oid)
        self._overlay_ids[i] = ids

    @staticmethod
    def _fire_cite(cb, action, snippet):
        if cb is not None:
            cb(action, snippet)
        return "break"

    # ------------------------------------------------------------------
    # Text find (search the PDF's text layer; highlight matches on the page)
    # ------------------------------------------------------------------

    _SEARCH_FILL = "#fff15a"        # all matches: pale yellow
    _SEARCH_FILL_CUR = "#ff9632"    # current match: orange

    def enable_find(self, pages: list, bind_keys: bool = True) -> None:
        """Turn on the text layer using ``pages`` (the extracted per-page
        char data from :func:`extract_pdf_text_pages`): Ctrl-F text search
        and mouse text selection (drag to select, Ctrl-C to copy).  A no-op
        when ``pages`` is empty (a scan with no text layer).

        ``bind_keys=False`` skips binding the find accelerators on the
        containing window — for panes embedded in a window that routes those
        keys itself, because it also has a text view to search (the opinion
        reader; see ``_ScholarTextWindow._find_open``) — while selection, which binds
        only on the pane's own canvas, stays on."""
        if not pages:
            return
        self._search_pages = pages
        self._enable_selection()
        if not bind_keys:
            return
        bind_find_keys(self.winfo_toplevel(), self._toggle_find,
                       lambda: self._find_step(1),
                       lambda: self._find_step(-1))

    def has_find(self) -> bool:
        return bool(self._search_pages)

    def find_is_open(self) -> bool:
        """Whether the find bar is showing — recorded rather than read off the
        widget, since a pane that is built but not packed (the scan behind an
        opinion the reader has not left yet) reports nothing as mapped."""
        return bool(self._find_showing)

    def _toggle_find(self) -> str:
        """What the find key does: open the bar, or put away the one already
        showing."""
        return self._close_find() if self.find_is_open() else self._open_find()

    def _open_find(self) -> str:
        if not self._search_pages:
            return "break"
        if self._find_bar is None:
            bar = ttk.Frame(self, padding=(6, 3))
            ttk.Label(bar, text="Find:").pack(side="left")
            self._find_var = tk.StringVar()
            ent = ttk.Entry(bar, textvariable=self._find_var, width=30)
            ent.pack(side="left", padx=4)
            ent.bind("<Return>", lambda _e: self._find_step(1))
            ent.bind("<Shift-Return>", lambda _e: self._find_step(-1))
            ent.bind("<Escape>", lambda _e: self._close_find())
            ent.bind("<KeyRelease>", self._on_find_key)
            self._find_entry = ent
            ttk.Button(bar, text="▲", width=2,
                       command=lambda: self._find_step(-1)).pack(side="left")
            ttk.Button(bar, text="▼", width=2,
                       command=lambda: self._find_step(1)).pack(side="left",
                                                                padx=(2, 6))
            self._find_count = tk.StringVar(value="")
            ttk.Label(bar, textvariable=self._find_count,
                      foreground="gray").pack(side="left")
            ttk.Button(bar, text="✕", width=2,
                       command=self._close_find).pack(side="right")
            self._find_bar = bar
        self._find_bar.pack(side="top", fill="x", before=self._body)
        self._find_showing = True
        self._find_entry.focus_set()
        self._find_entry.selection_range(0, "end")
        return "break"

    def _close_find(self) -> str:
        self._cancel_pending_find()
        self._search_matches = []
        self._search_cur = -1
        self._redraw_search()
        self._find_showing = False
        if self._find_bar is not None:
            self._find_bar.pack_forget()
        try:
            self._canvas.focus_set()
        except tk.TclError:
            pass
        return "break"

    #: How long typing must pause before the pages are searched.
    _FIND_DELAY_MS = 250

    def _on_find_key(self, event: tk.Event) -> None:
        if event.keysym in ("Return", "Escape", "Up", "Down",
                             "Shift_L", "Shift_R"):
            return
        # Searched once the reader pauses, not at every key: every page of a
        # long scan is searched, and its first letter or two match
        # thousands of times over.
        self._cancel_pending_find()
        try:
            self._find_after = self.after(self._FIND_DELAY_MS, self._run_find)
        except tk.TclError:
            self._find_after = None

    def _cancel_pending_find(self) -> bool:
        """Drop the search waiting for typing to pause; whether there was
        one."""
        pending, self._find_after = getattr(self, "_find_after", None), None
        if pending is None:
            return False
        try:
            self.after_cancel(pending)
        except tk.TclError:
            pass
        return True

    def _run_find(self) -> None:
        self._find_after = None
        query = self._find_var.get() if self._find_bar is not None else ""
        self._search_matches = self._compute_matches(query)
        self._search_cur = 0 if self._search_matches else -1
        self._update_find_count()
        self._redraw_search()
        if self._search_cur >= 0:
            self._scroll_to_match(self._search_cur)

    def _compute_matches(self, query: str) -> list:
        """Whitespace-flexible, case-insensitive search of every page's text;
        returns ``[(page_index, [rect_pts, …]), …]`` in document order.  A match
        that wraps across a line becomes one rectangle per line."""
        qn = re.sub(r"\s+", " ", query or "").strip().lower()
        if not qn or not self._search_pages:
            return []
        matches: list = []
        for pi, (ntext, idxmap) in enumerate(self._search_text()):
            chars = self._search_pages[pi]
            start = 0
            while True:
                k = ntext.find(qn, start)
                if k < 0:
                    break
                boxes = [chars[idxmap[j]][1] for j in range(k, k + len(qn))
                         if chars[idxmap[j]][1] is not None]
                rects = union_line_runs(boxes) if boxes else []
                if rects:
                    matches.append((pi, rects))
                start = k + len(qn)
        return matches

    def _search_text(self) -> list:
        """Each page's text as find reads it — a run of white space as one
        space, in lower case — with, for each of its characters, where it
        stands among the page's own: ``[(text, index_map), …]``.  Worked out
        once for the document, not at every search: a long scan's pages are
        a few hundred thousand characters to go through."""
        pages = self._search_pages or []
        cached = getattr(self, "_search_norm", None)
        if cached is not None and cached[0] is pages:
            return cached[1]
        out: list = []
        for chars in pages:
            norm: list = []        # normalized chars
            idxmap: list = []      # normalized index -> original char index
            prev_ws = False
            for li, (ch, _bx) in enumerate(chars):
                if ch and ch.isspace():
                    if not prev_ws:
                        norm.append(" ")
                        idxmap.append(li)
                    prev_ws = True
                elif ch:
                    norm.append(ch)
                    idxmap.append(li)
                    prev_ws = False
            out.append(("".join(norm).lower(), idxmap))
        self._search_norm = (pages, out)
        return out

    def _draw_search(self, i: int) -> None:
        """(Re)draw the search-match highlights for page *i*; the current match
        is drawn in a stronger colour.  Citation overlays are raised back on top
        so they stay clickable."""
        c = self._canvas
        for oid in self._search_ids.pop(i, []):
            c.delete(oid)
        if not self._search_matches or i >= len(self._slots):
            return
        ids: list = []
        for mi, (pi, rects) in enumerate(self._search_matches):
            if pi != i:
                continue
            fill = self._SEARCH_FILL_CUR if mi == self._search_cur \
                else self._SEARCH_FILL
            for rect in rects:
                x0, y0, x1, y1 = self._rect_to_canvas(i, rect)
                ids.append(c.create_rectangle(
                    x0, y0, x1, y1, width=0, fill=fill, stipple="gray50"))
        self._search_ids[i] = ids
        c.tag_raise("cite_ov")

    def _redraw_search(self) -> None:
        for i in list(self._img_ids):
            self._draw_search(i)

    def _update_find_count(self) -> None:
        if not hasattr(self, "_find_count"):
            return
        n = len(self._search_matches)
        if not n:
            q = self._find_var.get().strip() if self._find_bar is not None else ""
            self._find_count.set("No matches" if q else "")
        else:
            self._find_count.set(f"{self._search_cur + 1} of {n}")

    def _find_step(self, direction: int) -> str:
        if self._cancel_pending_find():
            # Enter pressed before typing paused: search for what was typed,
            # and show its first match.
            self._run_find()
            return "break"
        if not self._search_matches:
            return "break"
        self._search_cur = (self._search_cur + direction) % len(self._search_matches)
        self._update_find_count()
        self._scroll_to_match(self._search_cur)
        self._redraw_search()
        return "break"

    def _scroll_to_match(self, mi: int) -> None:
        """Scroll the current match into view (about a third down the viewport),
        then render and re-highlight the now-visible pages."""
        if not (0 <= mi < len(self._search_matches)):
            return
        pi, rects = self._search_matches[mi]
        if pi >= len(self._slots) or not rects:
            return
        x0, y0, x1, _y1 = self._rect_to_canvas(pi, rects[0])
        try:
            view_h = self._canvas.winfo_height() or 1
        except tk.TclError:
            return
        target = max(0.0, y0 - view_h / 3.0)
        self._canvas.yview_moveto(min(1.0, target / max(1, self._content_h)))
        self._scroll_x_into_view(x0, x1)
        self._render_visible()
        self._redraw_search()

    def _scroll_x_into_view(self, x0: float, x1: float) -> None:
        """Pan the least amount that brings the canvas span x0..x1 on screen —
        for a find match on a zoomed page scrolled off to one side."""
        if not self._x_overflow():
            return
        try:
            view_w = self._canvas.winfo_width() or 1
            left = self._canvas.canvasx(0)
        except tk.TclError:
            return
        right = left + view_w
        if x0 >= left and x1 <= right:
            return
        if x1 - x0 >= view_w:
            new_left = x0 - self._PAD          # wider than the view: show its start
        elif x0 < left:
            new_left = x0 - self._PAD
        else:
            new_left = x1 - view_w + self._PAD
        total = max(1.0, float(self._target_w + 2 * self._PAD))
        try:
            self._canvas.xview_moveto(max(0.0, min(1.0, new_left / total)))
        except tk.TclError:
            pass

    # ------------------------------------------------------------------
    # Text selection (drag over the page to select; Ctrl-C copies) — uses
    # the same extracted char boxes as the find bar, so it's available
    # whenever the PDF has a text layer.
    # ------------------------------------------------------------------

    _SEL_FILL = "#4a90e2"   # translucent (stippled) selection blue

    def _enable_selection(self) -> None:
        if self._sel_bound:
            return
        self._sel_bound = True
        c = self._canvas
        c.bind("<Button-1>", self._on_sel_press, add="+")
        c.bind("<B1-Motion>", self._on_sel_drag, add="+")
        for seq in accel_sequences("c"):
            c.bind(seq, self._copy_selection, add="+")

    def _on_sel_press(self, event) -> None:
        # Take keyboard focus so Ctrl-C reaches the canvas binding.
        try:
            self._canvas.focus_set()
        except tk.TclError:
            pass
        if self._sel_range is not None:
            self._sel_range = None
            self._redraw_selection()
        # A press on a citation link is a click, not a selection start.
        self._sel_anchor = None if self._link_at(event) else self._char_at(event)

    def _on_sel_drag(self, event) -> None:
        if self._sel_anchor is None:
            return
        cur = self._char_at(event)
        if cur is None:
            return
        a, b = self._sel_anchor, cur
        self._sel_range = (a, b) if a <= b else (b, a)
        self._redraw_selection()

    def _char_at(self, event) -> Optional[tuple[int, int]]:
        """The (page index, char index) nearest a mouse event — same line
        preferred, then nearest horizontally — or None without a text layer."""
        pages = self._search_pages
        if not pages or not self._slots:
            return None
        try:
            x = self._canvas.canvasx(event.x)
            y = self._canvas.canvasy(event.y)
        except tk.TclError:
            return None
        pi, best_d = 0, None
        for i, (sy, slot_h, _frac, _scale) in enumerate(self._slots):
            if i >= len(pages):
                break
            if sy <= y <= sy + slot_h:
                pi = i
                break
            d = min(abs(y - sy), abs(y - (sy + slot_h)))
            if best_d is None or d < best_d:
                pi, best_d = i, d
        if pi >= len(pages):
            return None
        # Canvas point -> PDF points on page `pi` (inverse of _rect_to_canvas)
        sy, _slot_h, frac, scale = self._slots[pi]
        fl, ft, _fr, _fb = frac
        w_pt, h_pt, _ = self._meta[pi]
        x_off = self._page_x + self._margin - scale * fl * w_pt
        y_off = sy + self._margin + scale * h_pt * (1.0 - ft)
        x_pt = (x - x_off) / scale
        y_pt = (y_off - y) / scale
        best = None
        best_key = None
        for idx, (ch, box) in enumerate(pages[pi]):
            if box is None or (ch and ch in "\r\n"):
                continue
            l, b, r, t = box
            dy = 0.0 if b <= y_pt <= t else min(abs(y_pt - b), abs(y_pt - t))
            dx = 0.0 if l <= x_pt <= r else min(abs(x_pt - l), abs(x_pt - r))
            key = (dy, dx)
            if best_key is None or key < best_key:
                best_key, best = key, (pi, idx)
        return best

    def _draw_selection(self, i: int) -> None:
        c = self._canvas
        for oid in self._sel_ids.pop(i, []):
            c.delete(oid)
        rng = self._sel_range
        if rng is None or i >= len(self._slots) or not self._search_pages:
            return
        (p0, i0), (p1, i1) = rng
        if not (p0 <= i <= p1) or i >= len(self._search_pages):
            return
        chars = self._search_pages[i]
        lo = i0 if i == p0 else 0
        hi = i1 if i == p1 else len(chars) - 1
        boxes = [b for ch, b in chars[lo:hi + 1]
                 if b is not None and (not ch or ch not in "\r\n")]
        ids: list = []
        for rect in union_line_runs(boxes):
            x0, y0, x1, y1 = self._rect_to_canvas(i, rect)
            ids.append(c.create_rectangle(
                x0, y0, x1, y1, width=0, fill=self._SEL_FILL,
                stipple="gray50"))
        if ids:
            self._sel_ids[i] = ids
        c.tag_raise("cite_ov")

    def _redraw_selection(self) -> None:
        for i in list(self._img_ids):
            self._draw_selection(i)

    def selected_text(self) -> str:
        """The currently selected text, page breaks as newlines; "" without
        a selection."""
        rng = self._sel_range
        if rng is None or not self._search_pages:
            return ""
        (p0, i0), (p1, i1) = rng
        parts: list[str] = []
        for pi in range(p0, min(p1, len(self._search_pages) - 1) + 1):
            chars = self._search_pages[pi]
            lo = i0 if pi == p0 else 0
            hi = i1 if pi == p1 else len(chars) - 1
            parts.append("".join(ch for ch, _b in chars[lo:hi + 1] if ch))
        text = "\n".join(parts).replace("\r\n", "\n").replace("\r", "\n")
        return text

    def _copy_selection(self, _event=None):
        text = self.selected_text()
        if not text.strip():
            return None   # nothing selected: let the window's Ctrl-C run
        try:
            self.clipboard_clear()
            self.clipboard_append(text)
        except tk.TclError:
            return None
        return "break"

    def export_pdf(self, path: str, dpi: int = 150,
                   whiten_redactions: bool = False,
                   header_cite: str = "", *, clean_borders: bool = False,
                   black_and_white: bool = False) -> int:
        """Write a PDF that matches what's shown — each page cropped to its
        content box and re-centered on a clean white page with the viewer's
        uniform margin — rather than the original scan with its wide, uneven
        borders.  Rendered as images at `dpi` (text becomes raster).

        ``whiten_redactions=True`` additionally erases the solid black
        redaction rectangles the case.law scans carry (see
        :func:`whiten_pdf_redactions`) — for printing, where they'd waste
        ink.  ``header_cite`` is then drawn centered on each page's whitened
        running-head line (whose redaction took the reporter citation with
        it), at one size for the whole document: the erased bars vary a
        little page to page, so each page's line is measured and every page
        gets the largest fit any of them would choose.  A page the redaction
        left with nothing but boxes and its page number (see
        :func:`page_fully_redacted`) is omitted from the output altogether.
        ``clean_borders`` paints out a scan's black border and crops to what
        it framed (see :meth:`_scan_plan`); ``black_and_white`` makes its
        paper white and its print black (see :func:`ink_on_white`).
        Returns how many rectangles were erased (0 without the flag)."""
        from PIL import Image, ImageDraw
        scale = dpi / 72.0
        # Keep the same margin-to-content proportion the viewer displays,
        # widened as the reader chose (see output_margins).
        margin_ratio = self._margin_ratio()
        sides, ends = output_margins()
        whitened = 0
        omitted = 0
        pages: list = []
        borders = self._scan_plan() if clean_borders else []
        try:
            # Pass 1 — render and whiten, keeping each page's header line.
            rendered: list = []   # [(full image, frac box, header box), …]
            for i, (w_pt, h_pt, frac) in enumerate(self._meta):
                with PDFIUM_LOCK:
                    page = self._doc[i]
                    try:
                        full = page.render(scale=scale).to_pil().convert("RGB")
                        page_text = ""
                        if whiten_redactions:
                            try:
                                tp = page.get_textpage()
                                try:
                                    page_text = tp.get_text_range()
                                finally:
                                    tp.close()
                            except Exception:
                                page_text = ""
                    finally:
                        page.close()
                if black_and_white:
                    full = ink_on_white(full).convert("RGB")
                border = borders[i] if i < len(borders) else None
                if border and border["boxes"]:
                    W, H = full.size
                    draw = ImageDraw.Draw(full)
                    for fl, ft, fr, fb in border["boxes"]:
                        draw.rectangle((fl * W - 1, ft * H - 1,
                                        fr * W + 1, fb * H + 1),
                                       fill="white")
                    frac = border["frac"] or frac
                hbox = None
                if whiten_redactions:
                    boxes = whiten_pdf_redactions(full)
                    whitened += len(boxes)
                    if page_fully_redacted(page_text, boxes, full.size):
                        omitted += 1
                        continue
                    if header_cite:
                        hbox = header_redaction_box(boxes, full.size)
                rendered.append((full, frac, hbox))
            # One size fits all: the largest (fullest text on ties) any
            # page's own line would choose.
            if header_cite:
                fits = [header_citation_fit(header_cite, hbox)
                        for _full, _frac, hbox in rendered if hbox]
                if fits:
                    text, size = max(fits, key=lambda fs: (fs[1], len(fs[0])))
                    font = print_header_font(size)
                    for full, _frac, hbox in rendered:
                        if hbox:
                            draw_header_citation(full, hbox, text, font)
            # Pass 2 — crop each page to its content box and mount it.
            for idx in range(len(rendered)):
                full, frac, _hbox = rendered[idx]
                rendered[idx] = None   # free the full render as we go
                fl, ft, fr, fb = frac
                W, H = full.size
                content = full.crop((int(fl * W), int(ft * H),
                                     int(round(fr * W)), int(round(fb * H))))
                m = max(1, content.width * margin_ratio)
                side, end = int(round(m * sides)), int(round(m * ends))
                sheet = Image.new(
                    "RGB",
                    (content.width + 2 * side, content.height + 2 * end),
                    "white")
                sheet.paste(content, (side, end))
                pages.append(sheet)
            if not pages:
                raise ValueError("the PDF has no pages")
            pages[0].save(path, "PDF", resolution=float(dpi),
                          save_all=True, append_images=pages[1:])
            if whitened:
                print(f"[pdf] whitened {whitened} redaction boxes for printing")
            if omitted:
                print(f"[pdf] omitted {omitted} fully-redacted page(s)")
            return whitened
        finally:
            for p in pages:
                try:
                    p.close()
                except Exception:
                    pass

    def has_text_layer(self) -> bool:
        """True when the PDF carries a real selectable text layer (born-digital,
        not a bare scan) — the case where a lossless, text-preserving crop is
        worth doing instead of the raster export."""
        any_text = False
        try:
            with PDFIUM_LOCK:
                for i in range(len(self._doc)):
                    page = self._doc[i]
                    try:
                        if page_has_scan_background(page):
                            return False
                        tp = page.get_textpage()
                        try:
                            if tp.count_chars() > 0:
                                any_text = True
                        finally:
                            tp.close()
                    finally:
                        page.close()
        except Exception:
            return False
        return any_text

    #: Resolution the redaction bars are looked for at.  The detector averages
    #: the page down 4× anyway, so this only has to be enough to tell a solid
    #: block from a line of type.
    _REDACT_SCAN_DPI = 110

    def _redaction_plan(self, header_cite: str = "") -> list:
        """Where each page's redaction bars are, as fractions of the page.

        The bars are part of the scan's own bitmap, so the only way to find
        them is to look at a render — but recorded as fractions they can be
        painted out on the page itself, which is what keeps the text layer
        (see :func:`paint_out_pdf_redactions`)."""
        plan: list = []
        scale = self._REDACT_SCAN_DPI / 72.0
        for i in range(len(self._meta)):
            entry: dict = {"boxes": (), "head": None, "drop": False}
            try:
                with PDFIUM_LOCK:
                    page = self._doc[i]
                    try:
                        img = page.render(scale=scale).to_pil().convert("RGB")
                        try:
                            tp = page.get_textpage()
                            try:
                                text = tp.get_text_range()
                            finally:
                                tp.close()
                        except Exception:
                            text = ""
                    finally:
                        page.close()
                boxes = whiten_pdf_redactions(img)
                size = img.size
                img.close()
            except Exception as exc:
                print(f"[pdf] reading page {i + 1} for redactions: {exc}")
                plan.append(entry)
                continue
            W, H = size
            if page_fully_redacted(text, boxes, size):
                entry["drop"] = True
                plan.append(entry)
                continue
            head = header_redaction_box(boxes, size) if header_cite else None
            entry["boxes"] = tuple(
                (l / W, t / H, r / W, b / H) for l, t, r, b in boxes)
            if head:
                entry["head"] = (head[0] / W, head[1] / H,
                                 head[2] / W, head[3] / H)
            plan.append(entry)
        return plan

    #: How far past the OCR layer's block of print the ink may run and still
    #: be the print's — a rule, an italic's overhang — as a share of the
    #: page.  Farther out it is a reader's note, a mark, a leftover shadow.
    _BLOCK_INK_REACH = 0.04

    def _scan_plan(self) -> list:
        """What saving makes of each scanned page: ``{"boxes": its black
        border as fractions of the page (see :func:`scan_border_mask`) —
        () where it has none, "frac": its content box without it, "block":
        its block of print (see :func:`ocr_text_block`), or None}`` — and
        None for a page typeset rather than scanned, which is left as it
        is."""
        from PIL import ImageChops

        plan: list = []
        scale = BORDER_SCAN_DPI / 72.0
        reach = self._BLOCK_INK_REACH
        for i in range(len(self._meta)):
            try:
                with PDFIUM_LOCK:
                    page = self._doc[i]
                    try:
                        scan = page_is_scan(page)
                        gray = (page.render(scale=scale).to_pil().convert("L")
                                if scan else None)
                        block = ocr_text_block(page) if scan else None
                    finally:
                        page.close()
                mask = scan_border_mask(gray) if gray is not None else None
            except Exception as exc:
                print(f"[pdf] reading page {i + 1} as a scan: {exc}")
                gray = None
            if gray is None:
                plan.append(None)
                continue
            # What the border framed — the thin lines of the paper's edge
            # go with it.
            frac = self._content_frac(
                ImageChops.lighter(gray, mask) if mask is not None else gray)
            full = frac == (0.0, 0.0, 1.0, 1.0)
            if block is None and not full:
                block = frac
            elif block is not None and not full:
                # The print's own ink a little past what the OCR read; and
                # nothing past the ink, where the recognizer misplaced a
                # word or two ("87)," beyond the column of K.H. ex rel.
                # Murphy v. Morgan, 914 F.2d 846, 848).
                block = (frac[0] if frac[0] >= block[0] - reach else block[0],
                         frac[1] if frac[1] >= block[1] - reach else block[1],
                         frac[2] if frac[2] <= block[2] + reach else block[2],
                         frac[3] if frac[3] <= block[3] + reach else block[3])
            plan.append({
                "boxes": mask_boxes(mask) if mask is not None else (),
                "frac": frac, "block": block})
        found = sum(1 for p in plan if p and p["boxes"])
        if found:
            print(f"[pdf] a scan border on {found} of {len(plan)} pages")
        return plan

    def export_cropped_pdf(self, path: str, *, whiten_redactions: bool = False,
                           header_cite: str = "", clean_borders: bool = False,
                           black_and_white: bool = False) -> None:
        """Write a PDF cropped to each page's content with the selectable text
        layer preserved (see :func:`crop_pdf_to_content`).  The viewer's
        ink-detected boxes are passed as the per-page fallback so scanned pages
        still crop.

        ``whiten_redactions`` paints out a case.law scan's black bars and
        letters ``header_cite`` back on to the running head they took the
        citation from — drawn on to the page, so the crop stays lossless and
        the text survives.  ``clean_borders`` paints out a scan's black
        border the same way, cuts each scanned page down to its block of
        print and sets the blocks on pages of one size, with even margins
        (see :meth:`_scan_plan`, :func:`lay_out_scan_pages`) — the
        running head's citation lettered at a reading size where its box
        would hold it only small.  ``black_and_white`` makes the scan's
        paper white and its print black, its text layer kept (see
        :func:`pdf_ink_on_white`).  The margins are the reader's choice
        (see :func:`output_margins`)."""
        data = self._pdf_bytes
        frac_boxes = [m[2] for m in self._meta]
        sides, ends = output_margins()
        if black_and_white:
            data = pdf_ink_on_white(data)
        plan = (self._redaction_plan(header_cite) if whiten_redactions
                else [{"boxes": (), "head": None, "drop": False}
                      for _ in frac_boxes])
        scans = self._scan_plan() if clean_borders else []
        for i, scan in enumerate(scans):
            if scan and i < len(plan):
                # The redactions stand in for print, so the block reaches
                # over them, as if cut down before they were painted out.
                # Left to the print alone, a page whose headnotes beside
                # the opinion were blacked out came out one column, set
                # in the middle of its page and its page number cut off
                # (K.H. ex rel. Murphy v. Morgan, 914 F.2d 846, 847).
                fl, ft, fr, fb = (v + d for v, d in zip(
                    scan["frac"], (-0.01, -0.01, 0.01, 0.01)))
                for l, t, r, b in plan[i]["boxes"] if scan["block"] else ():
                    if (fl <= l and ft <= t and r <= fr and b <= fb
                            and not box_at_edge((l, t, r, b), (1, 1))):
                        bl, bt, br, bb = scan["block"]
                        scan["block"] = (min(bl, l), min(bt, t),
                                         max(br, r), max(bb, b))
                plan[i]["boxes"] = tuple(plan[i]["boxes"]) + scan["boxes"]
                frac_boxes[i] = scan["frac"] or frac_boxes[i]
        lay_out = any(scan and scan["block"] for scan in scans)
        if whiten_redactions or any(entry["boxes"] for entry in plan):
            data, frac_boxes = paint_out_pdf_redactions(
                data, plan, frac_boxes,
                header_text="" if lay_out else header_cite)
        if lay_out:
            # The pages the redaction left, as paint_out_pdf_redactions
            # left them.
            kept = [i for i, entry in enumerate(plan)
                    if not entry.get("drop")]
            blocks = [scans[i]["block"] if i < len(scans) and scans[i]
                      else None for i in kept]
            data = lay_out_scan_pages(
                data, blocks, heads=[plan[i].get("head") for i in kept],
                header_text=header_cite, margin_ratio=self._margin_ratio(),
                side_scale=sides, end_scale=ends)
            # A page laid out is boxed already; the rest crop as before.
            frac_boxes = [None if block else frac
                          for block, frac in zip(blocks, frac_boxes)]
        out = crop_pdf_to_content(data, frac_boxes=frac_boxes,
                                   margin_ratio=self._margin_ratio(),
                                   side_scale=sides, end_scale=ends)
        with open(path, "wb") as fh:
            fh.write(out)

    def _margin_ratio(self) -> float:
        """The margin this viewer draws around a page, as a share of the
        page's content width — at its fit-to-window width, so the file saved
        is framed alike at any zoom.  A margin is fixed in pixels while the
        page grows with the zoom, so at the zoomed width the share would
        shrink as the reader zooms in."""
        return self._margin / max(1, self._base_w - 2 * self._margin)

    def export_best(self, path: str) -> None:
        """Save the cropped PDF the user expects: a lossless crop that keeps the
        text selectable when the source has a text layer, otherwise the raster
        crop (which normalizes a scan's page sizes and margins).  Either way the
        wide blank borders are removed."""
        if self.has_text_layer():
            try:
                self.export_cropped_pdf(path)
                return
            except Exception as exc:
                print(f"[pdf] lossless crop failed ({exc}); using raster export")
        self.export_pdf(path)

    def _dispose(self) -> None:
        """Free the page images and the PDFium document.  Idempotent; main
        thread only.  Runs from destroy() and from the <Destroy> binding, so
        the images are released deterministically instead of waiting — full
        of live Tcl handles — for the garbage collector (see the Tk-image
        lifecycle note above)."""
        if getattr(self, "_disposed", True):
            return
        self._disposed = True
        photos = getattr(self, "_photos", None)  # absent if __init__ raised
        if photos:
            for photo in photos.values():
                dispose_photo(photo)
            photos.clear()
        flush_tk_image_graveyard()
        # Under the PDFium lock: closing the document is a PDFium call and may
        # overlap the citation-scan worker (which holds its own document) if the
        # window is closed mid-scan.
        doc = getattr(self, "_doc", None)
        if doc is not None:
            try:
                with PDFIUM_LOCK:
                    doc.close()
            except Exception:
                pass

    def destroy(self) -> None:
        self._dispose()
        super().destroy()


#: Categories used to colour-code highlights by what the citation points at.
def brief_action_category(kind: str) -> str:
    if kind in ("cite", "url", "engrep", "recap", "fedcas", "scotus", "sec"):
        return "case"  # English Reports, RECAP, Federal Cases, SEC decisions
    if kind == "const":
        return "const"
    return "statute"


# Background tints for highlighted citations in the brief reader,
# keyed by category (see brief_action_category).
BRIEF_TINTS = {"case": "#cfe2ff", "statute": "#d6f0d6", "const": "#fff3bf"}
