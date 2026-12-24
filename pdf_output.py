"""A PDF written to a file as its viewer shows it: cropped to the print, a
scan's black border and redaction bars gone, the running head lettered back.

A long scan takes half a minute, so none of it needs the viewer's window, nor
the thread that draws the windows: :class:`ShownPages` is what the viewer
shows, taken down for a worker to write from (see output_jobs).
"""

from __future__ import annotations

from app_settings import output_margins
from pdf_pages import (
    BORDER_SCAN_DPI,
    content_frac,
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
from pdfium_lock import PDFIUM_LOCK
from running_head import (
    box_at_edge,
    draw_header_citation,
    header_citation_fit,
    header_redaction_box,
    print_header_font,
)


def _close(doc) -> None:
    with PDFIUM_LOCK:
        doc.close()


class ShownPages:
    """The PDF *data* as a viewer shows it.

    *pages* are its ``(width pt, height pt, content box)`` for each page, the
    box in fractions of the page, and *margin_ratio* the margin it draws
    around a page, as a share of the content's width."""

    def __init__(self, data: bytes, pages: list, margin_ratio: float) -> None:
        self._data = data
        self._pages = pages
        self._margin_ratio = margin_ratio

    def _open(self):
        """The document, for :func:`_close` to close.  Its own, not the
        viewer's, which closes with its window."""
        import pypdfium2 as pdfium

        with PDFIUM_LOCK:
            return pdfium.PdfDocument(self._data)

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
        :func:`pdf_pages.whiten_pdf_redactions`) — for printing, where they'd
        waste ink.  ``header_cite`` is then drawn centered on each page's whitened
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
        margin_ratio = self._margin_ratio
        sides, ends = output_margins()
        whitened = 0
        omitted = 0
        pages: list = []
        borders = self._scan_plan() if clean_borders else []
        doc = self._open()
        try:
            # Pass 1 — render and whiten, keeping each page's header line.
            rendered: list = []   # [(full image, frac box, header box), …]
            for i, (w_pt, h_pt, frac) in enumerate(self._pages):
                with PDFIUM_LOCK:
                    page = doc[i]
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
            _close(doc)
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
            doc = self._open()
        except Exception:
            return False
        try:
            for i in range(len(self._pages)):
                with PDFIUM_LOCK:
                    page = doc[i]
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
        finally:
            _close(doc)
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
        doc = self._open()
        try:
            for i in range(len(self._pages)):
                entry: dict = {"boxes": (), "head": None, "drop": False}
                try:
                    with PDFIUM_LOCK:
                        page = doc[i]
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
        finally:
            _close(doc)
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
        doc = self._open()
        try:
            for i in range(len(self._pages)):
                try:
                    with PDFIUM_LOCK:
                        page = doc[i]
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
                frac = content_frac(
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
        finally:
            _close(doc)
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
        data = self._data
        frac_boxes = [m[2] for m in self._pages]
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
                header_text=header_cite, margin_ratio=self._margin_ratio,
                side_scale=sides, end_scale=ends)
            # A page laid out is boxed already; the rest crop as before.
            frac_boxes = [None if block else frac
                          for block, frac in zip(blocks, frac_boxes)]
        out = crop_pdf_to_content(data, frac_boxes=frac_boxes,
                                   margin_ratio=self._margin_ratio,
                                   side_scale=sides, end_scale=ends)
        with open(path, "wb") as fh:
            fh.write(out)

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
