"""Work on a reporter PDF's pages, with no window involved.

What a fetched scan or slip opinion carries that is not the opinion is taken
out (the preliminary print's watermark and cover, West's blacked-out
headnotes, a scan's dark border), its paper is made white, and its pages are
cropped to their print for saving and printing.  Wherever it can be, the page
is changed in place rather than drawn again, so its text stays text.

PDFium is not thread-safe: everything here that calls it holds
:data:`pdfium_lock.PDFIUM_LOCK` while it does, or says its caller must.
"""

from __future__ import annotations

import re
from typing import Optional

from pdfium_lock import PDFIUM_LOCK


# The Reporter of Decisions stamps every page of a preliminary print with a
# grey diagonal "Page Proof Pending Publication".  It is a real page object,
# not part of the opinion, and it muddies the text on screen and drinks ink in
# print — so it is taken out of the document as soon as it is fetched.
PAGE_PROOF_RE = re.compile(r"page\s*proof\s*pending\s*publication",
                            re.IGNORECASE)


def text_obj_string(obj, textpage) -> str:
    """The text a pdfium text object draws, or "" if it cannot be read."""
    import ctypes

    import pypdfium2.raw as C

    try:
        buf = ctypes.create_string_buffer(512)
        n = C.FPDFTextObj_GetText(
            obj, textpage, ctypes.cast(buf, ctypes.POINTER(ctypes.c_ushort)),
            512,
        )
        if not n:
            return ""
        return bytes(buf[:n * 2]).decode("utf-16-le", "replace").rstrip("\x00")
    except Exception:
        return ""


def is_page_proof_object(obj, textpage, depth: int = 0) -> bool:
    """True for the watermark: a text object drawing the phrase, or a form
    whose contents are *entirely* such objects.  Requiring the whole form to
    be watermark keeps a form that also carries opinion text from being
    dropped along with it."""
    import pypdfium2.raw as C

    try:
        kind = C.FPDFPageObj_GetType(obj)
    except Exception:
        return False
    if kind == C.FPDF_PAGEOBJ_TEXT:
        return bool(PAGE_PROOF_RE.search(text_obj_string(obj, textpage)))
    if kind == C.FPDF_PAGEOBJ_FORM and depth < 3:
        try:
            n = C.FPDFFormObj_CountObjects(obj)
        except Exception:
            return False
        return bool(n) and all(
            is_page_proof_object(C.FPDFFormObj_GetObject(obj, i),
                                  textpage, depth + 1)
            for i in range(n)
        )
    return False


def strip_page_proof_watermark(data: bytes) -> bytes:
    """Return *data* with the "Page Proof Pending Publication" watermark
    removed from every page, or *data* unchanged when there is none.

    Cheap on the overwhelming majority of PDFs: a preliminary print carries the
    stamp on every page, so the first page decides whether to look at the rest.
    Any failure returns the original bytes — a watermark is a blemish, losing
    the opinion is not.
    """
    import io

    import pypdfium2 as pdfium
    import pypdfium2.raw as C

    try:
        with PDFIUM_LOCK:
            doc = pdfium.PdfDocument(data, autoclose=False)
    except Exception as exc:
        print(f"[pdf] a PDF that cannot be opened: {exc}")
        return data
    try:
        with PDFIUM_LOCK:
            if not len(doc):
                return data
            first = doc[0]
            try:
                tp = first.get_textpage()
                try:
                    stamped = bool(PAGE_PROOF_RE.search(tp.get_text_range()))
                finally:
                    tp.close()
            finally:
                first.close()
            if not stamped:
                return data

            removed = 0
            for i in range(len(doc)):
                PDFIUM_LOCK.give_way()
                page = doc[i]
                try:
                    tp = page.get_textpage()
                    try:
                        victims = [
                            obj for obj in (
                                C.FPDFPage_GetObject(page, k)
                                for k in range(C.FPDFPage_CountObjects(page))
                            )
                            if is_page_proof_object(obj, tp)
                        ]
                    finally:
                        tp.close()
                    for obj in victims:
                        if C.FPDFPage_RemoveObject(page, obj):
                            C.FPDFPageObj_Destroy(obj)
                            removed += 1
                    if victims:
                        C.FPDFPage_GenerateContent(page)
                finally:
                    page.close()
            if not removed:
                return data
            buf = io.BytesIO()
            doc.save(buf)
            out = buf.getvalue()
        print(f"[pdf] removed {removed} page-proof watermarks")
        return out if out.startswith(b"%PDF") else data
    except Exception as exc:
        print(f"[pdf] watermark removal failed ({exc}); keeping the original")
        return data
    finally:
        try:
            with PDFIUM_LOCK:
                doc.close()
        except Exception:
            pass


# The cover the Reporter of Decisions puts in front of a preliminary print:
# "PRELIMINARY PRINT / Volume 607 U. S. Part 1 / Pages 7-10 / OFFICIAL
# REPORTS OF THE SUPREME COURT".  It names the volume but carries no part of
# the opinion, and it is the page the reader lands on.
PRELIM_COVER_RE = re.compile(
    r"PRELIMINAR\s*Y\s+PRINT", re.IGNORECASE)
PRELIM_COVER_CONFIRM_RE = re.compile(
    r"OFFICIAL\s+REPORTS|REPORTER\s+OF\s+DECISIONS", re.IGNORECASE)


def is_preliminary_print_cover(text: str) -> bool:
    """True for a preliminary print's title page, and only for it: the banner
    alone is not enough, since the same words can head a reporter's note."""
    return bool(
        PRELIM_COVER_RE.search(text)
        and PRELIM_COVER_CONFIRM_RE.search(text)
        # The cover has no opinion on it; the syllabus page that follows runs
        # to thousands of characters.
        and len(text.strip()) < 1200
    )


def strip_preliminary_print_cover(data: bytes) -> bytes:
    """Return *data* without the preliminary print's title page.

    The Court publishes a revised per-opinion PDF once the preliminary print
    is set, so the opinion can be cited to the United States Reports before
    the bound volume exists — and puts a cover in front of it.  The opinion
    proper starts on the next page, which is where the reader wants to be and
    where every page-matching path expects page one to be.  Any failure
    returns the original bytes: a spare page is a blemish, losing the opinion
    is not.
    """
    import io

    import pypdfium2 as pdfium

    try:
        with PDFIUM_LOCK:
            doc = pdfium.PdfDocument(data, autoclose=False)
    except Exception as exc:
        print(f"[pdf] a PDF that cannot be opened: {exc}")
        return data
    try:
        with PDFIUM_LOCK:
            if len(doc) < 2:
                return data      # never leave a document with no pages
            page = doc[0]
            try:
                tp = page.get_textpage()
                try:
                    cover = is_preliminary_print_cover(tp.get_text_range())
                finally:
                    tp.close()
            finally:
                page.close()
            if not cover:
                return data
            doc.del_page(0)
            buf = io.BytesIO()
            doc.save(buf)
            out = buf.getvalue()
        print("[pdf] dropped the preliminary print's cover page")
        return out if out.startswith(b"%PDF") else data
    except Exception as exc:
        print(f"[pdf] cover removal failed ({exc}); keeping the original")
        return data
    finally:
        try:
            with PDFIUM_LOCK:
                doc.close()
        except Exception:
            pass


def pdf_link_page_index(url: str) -> int:
    """The page a PDF link's ``#page=N`` names, as a 0-based index into the
    PDF as published — 0 when it names none."""
    match = re.search(r"#page=(\d+)", url or "", re.IGNORECASE)
    return max(0, int(match.group(1)) - 1) if match else 0


def pdf_page_total(data: bytes) -> int:
    """How many pages the PDF *data* has; 0 if it will not open."""
    import pypdfium2 as pdfium

    try:
        with PDFIUM_LOCK:
            doc = pdfium.PdfDocument(data)
            try:
                return len(doc)
            finally:
                doc.close()
    except Exception:
        return 0


def clean_reporter_pdf(data: bytes, keep_cover: bool = False) -> bytes:
    """Everything a reporter PDF carries that is not the opinion: the
    preliminary print's watermark, and — unless *keep_cover* — its cover
    page."""
    data = strip_page_proof_watermark(data)
    return data if keep_cover else strip_preliminary_print_cover(data)


def pdf_object_bounds(obj) -> Optional[tuple]:
    """A page object's ``(left, bottom, right, top)`` in page points.

    pypdfium2 has called this ``get_bounds`` and, in older releases,
    ``get_pos``; asking for the wrong one raises AttributeError, which is easy
    to swallow and leaves whatever depends on it quietly never firing."""
    for name in ("get_bounds", "get_pos"):
        getter = getattr(obj, name, None)
        if getter is None:
            continue
        try:
            left, bottom, right, top = getter()
        except Exception:
            return None
        return (left, bottom, right, top)
    return None


def page_has_scan_background(page) -> bool:
    """True when a page appears to be an OCR layer over a full-page scan."""
    import pypdfium2.raw as C

    try:
        text_objs = 0
        invisible_text_objs = 0
        image_objs = 0
        mb = tuple(page.get_mediabox())
        page_w, page_h = mb[2] - mb[0], mb[3] - mb[1]
        page_area = max(1.0, page_w * page_h)
        invisible_mode = getattr(C, "FPDF_TEXTRENDERMODE_INVISIBLE", 3)
        for obj in page.get_objects():
            try:
                obj_type = C.FPDFPageObj_GetType(obj.raw)
            except Exception:
                obj_type = None
            if obj_type == C.FPDF_PAGEOBJ_TEXT:
                text_objs += 1
                try:
                    if C.FPDFTextObj_GetTextRenderMode(obj.raw) == invisible_mode:
                        invisible_text_objs += 1
                except Exception:
                    pass
                continue
            if obj_type == C.FPDF_PAGEOBJ_IMAGE:
                image_objs += 1
            elif obj_type is not None:
                continue
            bounds = pdf_object_bounds(obj)
            if bounds is None:
                continue
            ol, ob, orr, ot = bounds
            ow, oh = orr - ol, ot - ob
            if ow <= 0 or oh <= 0:
                continue
            if (ow * oh >= 0.80 * page_area
                    and ow >= 0.70 * page_w
                    and oh >= 0.70 * page_h):
                return True
        if text_objs >= 10 and invisible_text_objs / text_objs >= 0.75:
            return True
        if image_objs and text_objs >= 10 and invisible_text_objs / text_objs >= 0.5:
            return True
    except Exception:
        return False
    return False


def page_content_box_pts(page, visible: Optional[tuple] = None
                         ) -> Optional[tuple]:
    """The bounding box of a page's actual content in PDF points
    ``(left, bottom, right, top)``, or ``None`` when it can't be determined
    (e.g. a bare scanned image with no text or vector objects).

    Built from the page's own objects so it is exact for born-digital PDFs:
    the union of every glyph box (the selectable text) plus any image/vector
    object that does not span almost the whole page — a near-full-page image is
    treated as a scan background and left to the caller's raster fallback.

    Text set *invisible* is no content: GovInfo's U.S. Reports carry the
    printer's slug ("553US2 Unit: $U42 … PAGES PGT: OPIN") in invisible type
    above the running head, and counting it left a band of blank page atop
    every page saved, which the viewer, cropping to what it can see, does
    not show.

    Nor is a drawing that puts no ink on the page.  The Court's own PDFs —
    its slip opinions in the U.S. Reports' form, its preliminary prints and
    bound volumes — lay a white box the width of the page across its foot
    and a band of nothing across its head, and with them in the box no page
    was cropped at all.  Given *visible*, the box ``(left, bottom, right,
    top)`` the viewer found ink in, a drawing counts only as far as it lies
    within it."""
    import ctypes
    import math
    import pypdfium2.raw as C

    l = b = math.inf
    r = t = -math.inf

    def invisible(text_obj) -> bool:
        try:
            return bool(text_obj) and (
                C.FPDFTextObj_GetTextRenderMode(text_obj)
                == C.FPDF_TEXTRENDERMODE_INVISIBLE)
        except Exception:
            return False

    tp = None
    try:
        tp = page.get_textpage()
    except Exception:
        tp = None
    if tp is not None:
        try:
            for k in range(tp.count_chars()):
                if invisible(C.FPDFText_GetTextObject(tp.raw, k)):
                    continue
                cl, cr, cb, ct = (ctypes.c_double() for _ in range(4))
                if not C.FPDFText_GetCharBox(
                    tp.raw, k, ctypes.byref(cl), ctypes.byref(cr),
                    ctypes.byref(cb), ctypes.byref(ct),
                ):
                    continue
                if cr.value <= cl.value or ct.value <= cb.value:
                    continue  # empty / whitespace glyph box
                l, r = min(l, cl.value), max(r, cr.value)
                b, t = min(b, cb.value), max(t, ct.value)
        except Exception:
            pass
        finally:
            try:
                tp.close()
            except Exception:
                pass

    # Include drawn objects (images, vector graphics) so a figure isn't clipped,
    # but skip any single object covering ~the whole page — that is the scan
    # image itself, whose own margins are exactly what we want to crop away.
    # Text is in the glyph boxes above, invisible text left out.  (Asked for
    # its bounds as get_pos, which pypdfium2 5 calls get_bounds, every drawn
    # object used to be passed over, a figure's included: see
    # pdf_object_bounds.)
    try:
        mb = tuple(page.get_mediabox())
        page_area = max(1.0, (mb[2] - mb[0]) * (mb[3] - mb[1]))
        for obj in page.get_objects():
            if obj.type == C.FPDF_PAGEOBJ_TEXT:
                continue
            bounds = pdf_object_bounds(obj)
            if bounds is None:
                continue
            ol, ob, orr, ot = bounds
            if (orr - ol) * (ot - ob) >= 0.9 * page_area:
                continue
            if visible is not None:
                ol, ob = max(ol, visible[0]), max(ob, visible[1])
                orr, ot = min(orr, visible[2]), min(ot, visible[3])
                if orr <= ol or ot <= ob:
                    continue
            l, r = min(l, ol), max(r, orr)
            b, t = min(b, ob), max(t, ot)
    except Exception:
        pass

    if l == math.inf or r <= l or t <= b:
        return None
    return (l, b, r, t)


INK_THRESH = 185     # grayscale < this counts as "ink" (ignores scan bg)
_PROFILE_MIN = 2     # min avg ink (0-255) for a row/col to count as content
_PAD_FRAC = 0.006    # tiny expansion of the box so glyphs aren't clipped


def content_frac(img) -> tuple:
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
        lambda p: 255 if p < INK_THRESH else 0)
    cols = mask.resize((W, 1), Image.BOX).tobytes()  # avg ink per column
    rows = mask.resize((1, H), Image.BOX).tobytes()  # avg ink per row

    def span(profile, n):
        idx = [k for k, v in enumerate(profile) if v > _PROFILE_MIN]
        return (idx[0], idx[-1] + 1) if idx else (0, n)

    l, r = span(cols, W)
    t, b = span(rows, H)
    fl, ft = l / W - _PAD_FRAC, t / H - _PAD_FRAC
    fr, fb = r / W + _PAD_FRAC, b / H + _PAD_FRAC
    fl, ft = max(0.0, fl), max(0.0, ft)
    fr, fb = min(1.0, fr), min(1.0, fb)
    # Ignore implausible crops (blank page, or so tight it's likely noise).
    if (fr - fl) < 0.15 or (fb - ft) < 0.15:
        return full
    # Redacted case.law scans can contain full-height/full-width black bars
    # plus sparse text at the opposite edge.  Projection cropping may then
    # look confident while cutting off edge characters. Treat those one-side
    # crops as uncertain and leave the page whole.
    if (ft <= _PAD_FRAC and fb >= 1.0 - _PAD_FRAC
            and (fl > 0.03 or fr < 0.97)):
        return full
    if (fl <= _PAD_FRAC and fr >= 1.0 - _PAD_FRAC
            and (ft > 0.03 or fb < 0.97)):
        return full
    return (fl, ft, fr, fb)


def frac_box_to_points(frac: tuple, mb: tuple) -> Optional[tuple]:
    """Convert a viewer content fraction ``(l, t, r, b)`` (0..1, top-left
    origin — what :func:`content_frac` detects from a low-res render) into
    a PDF-point box ``(left, bottom, right, top)`` within media box *mb*.
    Returns ``None`` for the whole-page fraction (nothing to crop)."""
    fl, ft, fr, fb = frac
    if (fl, ft, fr, fb) == (0.0, 0.0, 1.0, 1.0):
        return None
    w, h = mb[2] - mb[0], mb[3] - mb[1]
    return (mb[0] + fl * w, mb[3] - fb * h, mb[0] + fr * w, mb[3] - ft * h)


def pdf_new_text(doc, text: str, size: float = 10.0):
    """A text object holding *text*, and its ``(width, height)`` at *size*."""
    import ctypes

    import pypdfium2.raw as pdfium_c

    font = pdfium_c.FPDFText_LoadStandardFont(doc.raw, b"Times-Roman")
    obj = pdfium_c.FPDFPageObj_CreateTextObj(doc.raw, font, size)
    buf = ctypes.create_string_buffer(text.encode("utf-16-le") + b"\x00\x00")
    if not pdfium_c.FPDFText_SetText(
        obj, ctypes.cast(buf, ctypes.POINTER(ctypes.c_ushort))
    ):
        pdfium_c.FPDFPageObj_Destroy(obj)
        return None, (0.0, 0.0)
    pdfium_c.FPDFPageObj_SetFillColor(obj, 0, 0, 0, 255)
    left, bottom, right, top = (ctypes.c_float() for _ in range(4))
    pdfium_c.FPDFPageObj_GetBounds(obj, left, bottom, right, top)
    return obj, (right.value - left.value, top.value - bottom.value)


def paint_out_pdf_redactions(pdf_bytes: bytes, plan: list,
                             frac_boxes: Optional[list] = None,
                             header_text: str = "") -> tuple:
    """Erase a redacted scan's black bars by *drawing on the page* rather than
    by repainting a picture of it, and letter the running head back on.

    The bars are baked into the page bitmap, so where they are can only be
    found by looking at a render — that is what *plan* carries, as fractions
    of each page.  Painting them out here, though, leaves everything else
    alone: the scan keeps its own resolution and, above all, its text, so the
    file that is printed or saved is still searchable and no PDF reader is
    tempted to run its own OCR over it.

    Returns the new bytes and the surviving pages' content boxes (a page the
    redaction left with nothing but boxes and its number is dropped)."""
    import io

    import pypdfium2 as pdfium
    import pypdfium2.raw as pdfium_c

    with PDFIUM_LOCK:
        doc = pdfium.PdfDocument(pdf_bytes)
        try:
            # One size for the whole document: the text is the same on every
            # page, so measure it once and shrink to the narrowest line.
            probe, (text_w, text_h) = (
                pdf_new_text(doc, header_text) if header_text
                else (None, (0.0, 0.0))
            )
            if probe is not None:
                pdfium_c.FPDFPageObj_Destroy(probe)
            scale = 0.0
            if text_w > 0:
                for i, entry in enumerate(plan):
                    head = entry.get("head")
                    if not head or entry.get("drop") or i >= len(doc):
                        continue
                    page = doc[i]
                    try:
                        _l, b, r, t = page.get_mediabox()
                    finally:
                        page.close()
                    w_pt, h_pt = r - _l, t - b
                    fit_w = 0.92 * (head[2] - head[0]) * w_pt / text_w
                    fit_h = 0.80 * (head[3] - head[1]) * h_pt / max(text_h, 0.1)
                    room = min(fit_w, fit_h)
                    scale = room if scale == 0.0 else min(scale, room)
            kept: list = []
            for i in range(len(doc)):
                PDFIUM_LOCK.give_way()
                entry = plan[i] if i < len(plan) else {}
                if entry.get("drop"):
                    continue
                kept.append(frac_boxes[i]
                            if frac_boxes and i < len(frac_boxes) else None)
                page = doc[i]
                try:
                    ml, mb, mr, mt = page.get_mediabox()
                    w_pt, h_pt = mr - ml, mt - mb
                    # The detector measures a bar on a render coarser than
                    # the scan, so its box can stop a shade inside the ink.
                    # Paint a hair wider than asked: a sliver of surviving
                    # bar is noticeable — but so are the tops of the line
                    # printed just under a running head's bar, which a
                    # wider pad cut off.
                    pad = 0.75
                    # Fractions are measured from the top of the page; PDF
                    # coordinates count up from the bottom.  A scan's border
                    # comes as a box to each run of each row, so all of them
                    # go on as one shape (see pdf_fill_rects).
                    pdf_fill_rects(page, [
                        (ml + fl * w_pt - pad, mt - fb * h_pt - pad,
                         ml + fr * w_pt + pad, mt - ft * h_pt + pad)
                        for fl, ft, fr, fb in entry.get("boxes", ())])
                    head = entry.get("head")
                    if head and header_text and scale > 0:
                        obj, _size = pdf_new_text(doc, header_text)
                        if obj is not None:
                            cx = ml + (head[0] + head[2]) / 2 * w_pt
                            cy = mt - (head[1] + head[3]) / 2 * h_pt
                            pdfium_c.FPDFPageObj_Transform(
                                obj, scale, 0, 0, scale,
                                cx - text_w * scale / 2,
                                cy - text_h * scale / 2)
                            pdfium_c.FPDFPage_InsertObject(page.raw, obj)
                    pdfium_c.FPDFPage_GenerateContent(page.raw)
                finally:
                    page.close()
            for i in range(len(doc) - 1, -1, -1):
                if i < len(plan) and plan[i].get("drop"):
                    doc.del_page(i)
            buf = io.BytesIO()
            doc.save(buf)
            return buf.getvalue(), kept
        finally:
            doc.close()


def pdf_fill_rects(page, rects: list, rgb: tuple = (255, 255, 255)) -> None:
    """Paint *rects* (each ``(x0, y0, x1, y1)`` in the page's own points) on
    to *page* as one filled shape — a scan's border is a box to each run of
    each of its rows, hundreds of them, and an object apiece would bloat the
    page and slow every reader that draws it."""
    import pypdfium2.raw as pdfium_c

    if not rects:
        return
    x0, y0, x1, y1 = rects[0]
    obj = pdfium_c.FPDFPageObj_CreateNewPath(x0, y0)
    for x0, y0, x1, y1 in rects:
        pdfium_c.FPDFPath_MoveTo(obj, x0, y0)
        pdfium_c.FPDFPath_LineTo(obj, x1, y0)
        pdfium_c.FPDFPath_LineTo(obj, x1, y1)
        pdfium_c.FPDFPath_LineTo(obj, x0, y1)
        pdfium_c.FPDFPath_Close(obj)
    pdfium_c.FPDFPageObj_SetFillColor(obj, rgb[0], rgb[1], rgb[2], 255)
    pdfium_c.FPDFPath_SetDrawMode(obj, pdfium_c.FPDF_FILLMODE_WINDING, False)
    pdfium_c.FPDFPage_InsertObject(page.raw, obj)


# ---------------------------------------------------------------------------
# A scan's black border, and its paper made white
# ---------------------------------------------------------------------------
# A page scanned from a bound volume comes with the dark of what lay around
# it: the scanner's lid, the binding, the shadow of the page's own edge —
# uneven, as on every page of the static.case.law scan of Palsgraf v. Long
# Island R.R. Co., 248 N.Y. 339.  Saved or printed, it is an ink-drinking
# frame around the opinion.  What belongs to it is the dark joined to the
# image's edge, and the gray that fades off that dark; the print never
# touches the edge.

#: A border pixel's darkness: the dark that starts one, the gray that may
#: carry it on (0 black, 255 white).
BORDER_DARK = 110
BORDER_GRAY = 200
#: The resolution a border is looked for at.
BORDER_SCAN_DPI = 100


def scan_border_mask(gray):
    """The border of a scanned page's render *gray* (mode "L") as a mask —
    255 where it is, 0 elsewhere — or None where it has none worth the
    name.

    Flooded from every dark pixel on the image's edge, through the dark and
    gray joined to it.  Where that runs into the page's middle, the border
    has reached the print (a shadow over the lines nearest the binding),
    and it is kept to a band along the edges instead."""
    from PIL import ImageDraw, ImageFilter

    W, H = gray.size
    if W < 16 or H < 16:
        return None
    marked = 60     # what a flooded pixel becomes: neither dark nor gray
    work = gray.point(lambda v: 0 if v < BORDER_DARK
                      else 30 if v < BORDER_GRAY else 255)
    px = work.load()
    edge = ([(x, 0) for x in range(W)] + [(x, H - 1) for x in range(W)]
            + [(0, y) for y in range(H)] + [(W - 1, y) for y in range(H)])
    for xy in edge:
        if px[xy] == 0:
            # Seeded on black, it takes in the gray (30) joined to it.
            ImageDraw.floodfill(work, xy, marked, thresh=30)
    mask = work.point(lambda v: 255 if v == marked else 0)
    if mask.histogram()[255] < 0.001 * W * H:
        return None
    # The soft edge left around it.
    mask = mask.filter(ImageFilter.MaxFilter(3))
    middle = (int(W * 0.2), int(H * 0.12), int(W * 0.8), int(H * 0.88))
    if mask.crop(middle).getbbox() is not None:
        band = mask.copy()
        band.paste(0, (int(W * 0.12), int(H * 0.08),
                       int(W * 0.88), int(H * 0.92)))
        mask = band
    return mask if mask.getbbox() is not None else None


def mask_boxes(mask) -> tuple:
    """*mask* as boxes of fractions of the image, ``(l, t, r, b)``: a box to
    each run of each row, the runs of rows alike taken together."""
    W, H = mask.size
    data = mask.tobytes()
    boxes: list = []
    open_runs: dict = {}        # (x0, x1) -> top row
    for y in range(H + 1):
        row = data[y * W:(y + 1) * W] if y < H else b""
        runs = set()
        x = 0
        while x < len(row):
            if row[x]:
                start = x
                while x < len(row) and row[x]:
                    x += 1
                runs.add((start, x))
            else:
                x += 1
        for run in list(open_runs):
            if run not in runs:
                top = open_runs.pop(run)
                boxes.append((run[0] / W, top / H, run[1] / W, y / H))
        for run in runs:
            open_runs.setdefault(run, y)
    return tuple(boxes)


def reads_as_print(text: str) -> bool:
    """Whether *text*, the recognizer's reading of a few marks, reads as
    print rather than a scrawl: a number — a page number — or letters and
    figures, two at least, making up half of it.  A reader's note comes out
    a letter or two of stray punctuation ("w", "^^")."""
    text = "".join(text.split())
    alnum = sum(ch.isalnum() for ch in text)
    return text.isdigit() or (alnum >= 2 and 2 * alnum >= len(text))


def ocr_text_block(page) -> "Optional[tuple]":
    """The block of print on a scanned *page*, as fractions of it measured
    from the top, ``(l, t, r, b)`` — read off its OCR layer, which knows
    the print from a reader's notes in the margin, a stray mark or what is
    left of the border, as the ink alone does not (on Palsgraf v. Long
    Island R.R. Co., 248 N.Y. 339, the ink fills nearly every page).  Lines
    of fewer than four characters do not count: a printer's signature mark
    at the foot, a scribble the recognizer read as letters.  None for a
    page with no OCR layer, or one that reads fewer than five lines of the
    page — too little to tell where its print is, when the print outside
    them would be cut away."""
    try:
        ml, mb, mr, mt = page.get_mediabox()
        w, h = mr - ml, mt - mb
        tp = page.get_textpage()
    except Exception:
        return None
    try:
        lines: list = []        # each line's characters, (box, character)
        line: list = []
        for k in range(tp.count_chars()):
            ch = tp.get_text_range(k, 1)
            if ch in "\r\n":
                if line:
                    lines.append(line)
                line = []
                continue
            box = tp.get_charbox(k)
            if not ch.isspace() and box[2] - box[0] > 0.2:
                line.append((box, ch))
        if line:
            lines.append(line)
    finally:
        tp.close()
    lines = [ln for ln in lines if len(ln) >= 4]
    boxes = [(min(b[0] for b, _ch in ln), min(b[1] for b, _ch in ln),
              max(b[2] for b, _ch in ln), max(b[3] for b, _ch in ln))
             for ln in lines]
    if len(boxes) < 5 or w <= 0 or h <= 0:
        return None
    # A reader's note the recognizer ran on to a printed line ("… if a
    # wrong in No") makes that line long; the print's edges are where most
    # lines start and end — a justified column's within a hair of each
    # other — not where the longest do.
    slack = 0.015 * w
    lefts = sorted(x[0] for x in boxes)
    rights = sorted(x[2] for x in boxes)
    inner = [x for x in boxes
             if x[0] >= lefts[len(lefts) // 5] - slack
             and x[2] <= rights[(4 * len(rights)) // 5] + slack] or boxes
    l, r = min(x[0] for x in inner), max(x[2] for x in inner)
    # What lies past those edges is the page's all the same where it reads
    # as print: a second column, most of it redacted, that the recognizer
    # ran on to lines of the first (Frigaliment Importing Co. v. B.N.S.
    # Int'l Sales Corp., 190 F. Supp. 116); a statute's side notes; the
    # page number at the running head's far end.
    low, high = l - slack, r + slack
    for ln in lines:
        middles = [((b[0] + b[2]) / 2, b, ch) for b, ch in ln]
        for past in ([m for m in middles if m[0] < low],
                     [m for m in middles if m[0] > high]):
            if past and reads_as_print("".join(m[2] for m in past)):
                l = min(l, min(m[1][0] for m in past))
                r = max(r, max(m[1][2] for m in past))
    # Its top and bottom: the lines that lie mostly within it, a short last
    # one too.
    rows = [x for x in boxes
            if min(x[2], r) - max(x[0], l) >= 0.6 * (x[2] - x[0])] or boxes
    b, t = min(x[1] for x in rows), max(x[3] for x in rows)
    return ((l - ml) / w, (mt - t) / h, (r - ml) / w, (mt - b) / h)


def page_is_scan(page) -> bool:
    """Whether a picture fills most of *page* — a scan, with or without an
    OCR layer — rather than the page being typeset."""
    import pypdfium2.raw as pdfium_c

    try:
        ml, mb, mr, mt = page.get_mediabox()
        area = max(1.0, (mr - ml) * (mt - mb))
        for obj in page.get_objects():
            if obj.type != pdfium_c.FPDF_PAGEOBJ_IMAGE:
                continue
            l, b, r, t = obj.get_bounds()
            if (r - l) * (t - b) >= 0.5 * area:
                return True
    except Exception:
        pass
    return False


def ink_on_white(img):
    """A scanned page's paper made white and its print black — the yellow
    of an old volume of the Statutes at Large and the gray of its type
    gone — keeping the soft edge of each letter, as grayscale.

    The paper is the page's commonest light (its 60th percentile), the ink
    its darkest; what is near the paper goes white, what is within the
    darker part of the way to the ink goes black, and between them the
    tones are spread out."""
    gray = img.convert("L")
    hist = gray.histogram()
    total = max(1, sum(hist))

    def level(share: float) -> int:
        seen = 0
        for value, count in enumerate(hist):
            seen += count
            if seen >= share * total:
                return value
        return 255

    paper, ink = level(0.60), level(0.01)
    span = max(paper - ink, 1)
    lo, hi = ink + 0.40 * span, paper - 0.12 * span
    if hi <= lo:
        return gray
    return gray.point([0 if v <= lo else 255 if v >= hi
                       else round(255 * (v - lo) / (hi - lo))
                       for v in range(256)])


def pdf_ink_on_white(pdf_bytes: bytes) -> bytes:
    """*pdf_bytes* with each page's scan made black on white (see
    :func:`ink_on_white`), its OCR text left as it was — the file still
    searchable and selectable.

    The pictures are replaced in the file itself (see
    :func:`pdf_replace_images`), not through PDFium, which would rewrite
    the pages' content to show them: rewritten, an OCR layer loses the
    spacing that set each word where it was printed, and comes out "PUBLI C
    LAW 89-110-AUGUS T 6, 196 5" — the file no longer found by what it
    says.  A picture already black and white, one bit deep, is left be."""
    import pypdfium2 as pdfium
    import pypdfium2.raw as pdfium_c

    pictures: dict = {}     # a picture's bytes in the file -> made over
    with PDFIUM_LOCK:
        doc = pdfium.PdfDocument(pdf_bytes)
        count = len(doc)
    try:
        for i in range(count):
            found: dict = {}
            with PDFIUM_LOCK:
                page = doc[i]
                try:
                    for image in page.get_objects(
                            filter=[pdfium_c.FPDF_PAGEOBJ_IMAGE]):
                        if image.get_metadata().bits_per_pixel == 1:
                            continue
                        stored = bytes(image.get_data())
                        if not stored or stored in pictures:
                            continue
                        source = image.get_bitmap(render=False)
                        try:
                            # A copy: the picture is PDFium's own memory.
                            found[stored] = source.to_pil().copy()
                        finally:
                            source.close()
                finally:
                    page.close()
            for stored, picture in found.items():
                pictures[stored] = ink_on_white(picture)
    finally:
        with PDFIUM_LOCK:
            doc.close()
    return pdf_replace_images(pdf_bytes, pictures)


def pdf_replace_images(pdf_bytes: bytes, pictures: dict) -> bytes:
    """*pdf_bytes* with each image whose stream holds the bytes of a key of
    *pictures* replaced by that grayscale picture — written as an update
    appended to the file, as an editor saving in place does, so all the
    rest, the pages' content and their text included, stays byte for byte
    as it was.  An image that cannot be found plainly in the file (an
    encrypted one, say) is left as it was."""
    import re
    import struct
    import zlib

    from PIL import Image

    if not pictures or b"/Encrypt" in pdf_bytes:
        return pdf_bytes
    at = pdf_bytes.rfind(b"startxref")
    found = at >= 0 and re.match(rb"startxref\s+(\d+)", pdf_bytes[at:])
    if not found:
        return pdf_bytes
    prev = int(found.group(1))
    # The last cross-reference section — a table and its trailer, or a
    # stream — whose entries the update's trailer carries on.
    table = pdf_bytes[prev:prev + 4] == b"xref"
    if table:
        start = pdf_bytes.find(b"trailer", prev)
        trailer = pdf_bytes[start:pdf_bytes.find(b"startxref", start)]
    else:
        start = pdf_bytes.find(b"stream", prev)
        trailer = pdf_bytes[prev:start]
        if b"/XRef" not in trailer:
            return pdf_bytes
    root = re.search(rb"/Root\s*(\d+\s+\d+\s+R)", trailer)
    size = re.search(rb"/Size\s+(\d+)", trailer)
    if start < 0 or not root or not size:
        return pdf_bytes
    carried = b"/Root " + root.group(1)
    for key, value in ((b"/Info", rb"\d+\s+\d+\s+R"),
                       (b"/ID", rb"\[[^\]]*\]")):
        entry = re.search(re.escape(key) + rb"\s*(" + value + rb")", trailer)
        if entry:
            carried += key + b" " + entry.group(1)

    heads = [(m.start(), int(m.group(1)), int(m.group(2))) for m in
             re.finditer(rb"(?<![0-9])(\d+)\s+(\d+)\s+obj\b", pdf_bytes)]
    out = bytearray(pdf_bytes)
    if not out.endswith(b"\n"):
        out += b"\n"
    written: dict = {}      # object number -> (offset, generation)
    for stored, picture in pictures.items():
        where = pdf_bytes.find(stored)
        before = [h for h in heads if h[0] < where] if where > 0 else []
        if not before:
            continue
        head, number, generation = before[-1]
        # The bytes are the image's own stream, begun just after its
        # dictionary — not text that happens to match within another.
        object_ = re.fullmatch(rb"\d+\s+\d+\s+obj\s*<<(.*)>>\s*stream\r?\n",
                               pdf_bytes[head:where], re.DOTALL)
        held = object_.group(1) if object_ else b""
        if (not re.search(rb"/Subtype\s*/Image", held)
                or re.search(rb"/(?:S?Mask|ImageMask)\b", held)):
            continue
        # Sixteen grays, which a page of print made black on white needs
        # no more than, at four bits a pixel: no bigger than the scan was.
        gray = picture.convert("L").point(
            [(v * 15 + 127) // 255 for v in range(256)])
        data = zlib.compress(Image.frombytes(
            "P", gray.size, gray.tobytes()).tobytes("raw", "P;4"), 9)
        written[number] = (len(out), generation)
        out += (b"%d %d obj\n<</Type/XObject/Subtype/Image/Width %d/Height %d"
                b"/ColorSpace/DeviceGray/BitsPerComponent 4/Filter/FlateDecode"
                b"/Length %d>>\nstream\n" % (number, generation, gray.width,
                                             gray.height, len(data)))
        out += data + b"\nendstream\nendobj\n"
    if not written:
        return pdf_bytes
    count = max(int(size.group(1)), max(written) + 1)
    xref_at = len(out)
    if table:
        out += b"xref\n"
        for number in sorted(written):
            out += b"%d 1\n%010d %05d n\r\n" % ((number,) + written[number])
        out += (b"trailer\n<</Size %d%s/Prev %d>>\n" % (count, carried, prev))
    else:
        # A cross-reference stream answers one.
        number_x, count = count, count + 1
        written[number_x] = (xref_at, 0)
        numbers = sorted(written)
        rows = b"".join(struct.pack(">BIH", 1, *written[n]) for n in numbers)
        out += (b"%d 0 obj\n<</Type/XRef/Size %d%s/Prev %d/W[1 4 2]"
                b"/Index[%s]/Length %d>>\nstream\n"
                % (number_x, count, carried, prev,
                   b" ".join(b"%d 1" % n for n in numbers), len(rows)))
        out += rows + b"\nendstream\nendobj\n"
    out += b"startxref\n%d\n%%%%EOF\n" % xref_at
    return bytes(out)


#: The size a running head's citation is lettered at where its box allows
#: (points) — the reporters' own running heads are set about so — and the
#: least it is shrunk to, to fit the block of print.
HEAD_CITE_PT = 9.0
HEAD_CITE_MIN_PT = 6.5


def head_line_room(page, head: tuple, block: tuple) -> tuple:
    """How far the running-head line leaves room either side of the block
    of print's middle — ``(left, right)`` in the page's points, the nearest
    print (a page number, the case's name) on each side of the whitened
    box *head*; the block's own edges where there is none.  *head* and
    *block* are ``(l, b, r, t)`` points."""
    hl, hb, hr, ht = head
    bl, _bb, br, _bt = block
    middle = (bl + br) / 2
    left, right = bl, br
    tp = page.get_textpage()
    try:
        for k in range(tp.count_chars()):
            if tp.get_text_range(k, 1).isspace():
                continue
            cl, cb, cr, ct = tp.get_charbox(k)
            overlap = min(ct, ht) - max(cb, hb)
            if overlap < 0.4 * max(ct - cb, 0.1) or hl <= (cl + cr) / 2 <= hr:
                continue
            if (cl + cr) / 2 < middle:
                left = max(left, cr)
            else:
                right = min(right, cl)
    finally:
        tp.close()
    return left, right


def lay_out_scan_pages(pdf_bytes: bytes, blocks: list, heads: list = (),
                       header_text: str = "", margin_pt: float = 7.0,
                       margin_ratio: Optional[float] = None,
                       side_scale: float = 1.0,
                       end_scale: float = 1.0) -> bytes:
    """Each scanned page cut down to its block of print and set, with every
    other, on a page of one size: the block centered across it and at one
    top margin, so the margins are even however the volume lay on the
    scanner.  *blocks* are each page's block (fractions of it from the
    top, ``(l, t, r, b)``), None to leave a page be; everything about a
    block — a reader's notes, what is left of the border — is painted out.
    The margin is *margin_pt*, or the viewer's own share of the block's
    width (*margin_ratio*) when wider — *side_scale* times that at the
    sides and *end_scale* times it at the top and foot (see
    :func:`output_margins`).

    *heads* are the whitened boxes of the running heads a redaction took
    the reporter's citation from (see
    :func:`running_head.header_redaction_box`), and
    *header_text* the citation lettered back.  Where its box holds it at a
    reading size (:data:`HEAD_CITE_PT`) it goes there, as it always has;
    where the box would hold it only small, it goes on the running-head
    line itself, centered on the block and clear of the page number, made
    as small as it must be for that — down to :data:`HEAD_CITE_MIN_PT`;
    and failing that on a line of its own above the running head, on every
    page alike."""
    import io

    import pypdfium2 as pdfium
    import pypdfium2.raw as pdfium_c

    with PDFIUM_LOCK:
        doc = pdfium.PdfDocument(pdf_bytes)
        try:
            pts: list = []      # each page's block, then its head, in points
            for i in range(len(doc)):
                PDFIUM_LOCK.give_way()
                frac = blocks[i] if i < len(blocks) else None
                head = heads[i] if i < len(heads) else None
                if not frac:
                    pts.append(None)
                    continue
                page = doc[i]
                try:
                    ml, mb, mr, mt = page.get_mediabox()
                finally:
                    page.close()
                w, h = mr - ml, mt - mb

                def points(f: tuple) -> tuple:
                    return (ml + f[0] * w, mt - f[3] * h,
                            ml + f[2] * w, mt - f[1] * h)

                pts.append((points(frac), points(head) if head else None))
            laid = [p for p in pts if p]
            if not laid:
                return pdf_bytes
            block_w = max(b[2] - b[0] for b, _h in laid)
            block_h = max(b[3] - b[1] for b, _h in laid)
            margin = max(margin_pt, block_w * margin_ratio
                         if margin_ratio else 0.0)
            side, end = margin * side_scale, margin * end_scale

            # Where the citation goes, the same on every page.
            where, size = "", 0.0
            headed = [(i, p) for i, p in enumerate(pts) if p and p[1]]
            if header_text and headed:
                probe, (unit_w, unit_h) = pdf_new_text(doc, header_text,
                                                        size=1.0)
                if probe is not None:
                    pdfium_c.FPDFPageObj_Destroy(probe)
                if unit_w > 0:
                    in_box = min(min(0.92 * (hd[2] - hd[0]) / unit_w,
                                     0.80 * (hd[3] - hd[1]) / max(unit_h,
                                                                   0.01))
                                 for _i, (_b, hd) in headed)
                    if in_box >= 0.85 * HEAD_CITE_PT:
                        where, size = "box", min(in_box, HEAD_CITE_PT)
                    else:
                        # On the line, the size every page's line has room
                        # for, a little clear of the page number each side:
                        # Milburn ex rel. Milburn v. Anne Arundel Cnty.
                        # Dep't of Soc. Servs., 871 F.2d 474, went above at
                        # 9 points, where it fit beside 475 at 8.3.
                        wide = min(HEAD_CITE_PT, 0.96 * block_w / unit_w)
                        size = wide
                        for i, (block, head) in headed:
                            PDFIUM_LOCK.give_way()
                            page = doc[i]
                            try:
                                left, right = head_line_room(page, head,
                                                              block)
                            finally:
                                page.close()
                            middle = (block[0] + block[2]) / 2
                            size = min(size, min(middle - left, right - middle)
                                       / (unit_w / 2 + 0.6))
                        where = "line"
                        if size < HEAD_CITE_MIN_PT:
                            where = "above"
                            size = max(HEAD_CITE_MIN_PT, wide)
            above = 1.8 * size if where == "above" else 0.0
            page_w = block_w + 2 * side
            page_h = block_h + 2 * end + above
            pad = 1.5
            for i, entry in enumerate(pts):
                PDFIUM_LOCK.give_way()
                if not entry:
                    continue
                (bl, bb, br, bt), head = entry
                left = bl - side - (block_w - (br - bl)) / 2
                top = bt + end + above
                right, bottom = left + page_w, top - page_h
                page = doc[i]
                try:
                    # All but the print, white — the page's own edge too,
                    # where the new one reaches past it.
                    pdf_fill_rects(page, [
                        r for r in ((left, bottom, right, bb - pad),
                                    (left, bt + pad, right, top),
                                    (left, bb - pad, bl - pad, bt + pad),
                                    (br + pad, bb - pad, right, bt + pad))
                        if r[2] > r[0] and r[3] > r[1]])
                    if where and head:
                        obj, (text_w, text_h) = pdf_new_text(
                            doc, header_text, size=size)
                        if obj is not None:
                            if where == "box":
                                x = (head[0] + head[2]) / 2 - text_w / 2
                            else:
                                x = (bl + br) / 2 - text_w / 2
                            if where == "above":
                                y = bt + 0.6 * size
                            else:
                                y = (head[1] + head[3]) / 2 - text_h / 2
                            pdfium_c.FPDFPageObj_Transform(obj, 1, 0, 0, 1,
                                                           x, y)
                            pdfium_c.FPDFPage_InsertObject(page.raw, obj)
                    pdfium_c.FPDFPage_GenerateContent(page.raw)
                    page.set_mediabox(left, bottom, right, top)
                    page.set_cropbox(left, bottom, right, top)
                finally:
                    page.close()
            buf = io.BytesIO()
            doc.save(buf)
            return buf.getvalue()
        finally:
            doc.close()


# ---------------------------------------------------------------------------
# Cropping, with the text layer kept
# ---------------------------------------------------------------------------
# The viewer can also export a *raster* crop (``_PdfPane.export_pdf``), which
# normalizes every page to one size with even margins but loses the text.
# This one only tightens each page's MediaBox and CropBox to its content:
# nothing is rendered again, so a born-digital PDF keeps its real text.

def crop_pdf_to_content(
    pdf_bytes: bytes,
    frac_boxes: Optional[list] = None,
    margin_pt: float = 7.0,
    margin_ratio: Optional[float] = None,
    side_scale: float = 1.0,
    end_scale: float = 1.0,
) -> bytes:
    """Return *pdf_bytes* cropped to each page's content by tightening the page
    boxes — a lossless crop that removes the wide blank borders while leaving
    the original (selectable) text untouched.  The margin is *side_scale*
    times as wide at the sides and *end_scale* times as deep at the top and
    foot (see :func:`output_margins`).

    Content is detected from the page objects (:func:`page_content_box_pts`),
    which is exact for a born-digital file.  A *scan* is different: the page's
    objects are a full-page picture — which that function ignores, as it tells
    nothing about where the ink is — over an OCR layer whose invisible glyphs
    sit wherever the recognizer put them, which is not the printed page's
    margins.  So a scanned page is cropped to the viewer's own ink-detected
    box from *frac_boxes* instead, which is what the reader sees on screen.

    A small *margin_pt* is left around the content and the result is clamped to
    the original media box so a page is never enlarged.  Given *margin_ratio*
    — the viewer's margin as a share of the content's width (see
    :meth:`_PdfPane._margin_ratio`) — the margin is the one the viewer
    draws instead, when wider: the U.S. Reports' small type block, shown on
    a roomy margin, came out of Save cropped close.

    Pages the viewer frames alike — one box shared by every page of an
    opinion (see :meth:`_PdfPane._apply_uniform_crop`) — are saved alike,
    each in the box that holds all their content.  Cropped page by page, an
    opinion's short last page came out a short sheet, which a printer, fitting
    each page to the paper, set in larger type than the rest."""
    import io

    import pypdfium2 as pdfium

    with PDFIUM_LOCK:
        doc = pdfium.PdfDocument(pdf_bytes)
        try:
            def union(a: tuple, b: tuple) -> tuple:
                return (min(a[0], b[0]), min(a[1], b[1]),
                        max(a[2], b[2]), max(a[3], b[3]))

            # Pass 1 — each page's content, and the frame the viewer put it in.
            pages: list = []   # [media box, content box, frame, digital]
            for i in range(len(doc)):
                PDFIUM_LOCK.give_way()
                page = doc[i]
                try:
                    mb = tuple(page.get_mediabox())
                    frac = (frac_boxes[i] if frac_boxes and i < len(frac_boxes)
                            else None)
                    ink = frac_box_to_points(frac, mb) if frac else None
                    digital = not page_has_scan_background(page)
                    box = (page_content_box_pts(page, visible=ink)
                           if digital else None)
                    if box is None:
                        box = ink
                    frame = ((tuple(frac), tuple(round(v, 1) for v in mb))
                             if ink is not None else None)
                    pages.append([mb, box, frame, digital])
                finally:
                    page.close()
            # Pass 2 — one box for the pages that share a frame.
            shared: dict = {}
            counts: dict = {}
            for _mb, box, frame, _digital in pages:
                if frame is None or box is None:
                    continue
                shared[frame] = (union(shared[frame], box)
                                 if frame in shared else box)
                counts[frame] = counts.get(frame, 0) + 1
            # A born-digital page the viewer could not measure — a short last
            # page, too little on it to be sure of — and so shows whole is
            # framed as the rest of the opinion is, when that frame holds it:
            # its own box alone made a scrap of a page.
            sizes: dict = {}
            for mb, _box, _frame, _digital in pages:
                key = tuple(round(v, 1) for v in mb)
                sizes[key] = sizes.get(key, 0) + 1
            usual: dict = {}   # media box → the frame most of its pages are in
            for frame, n in counts.items():
                if n >= 2 and 2 * n >= sizes.get(frame[1], 0) and (
                        frame[1] not in usual or n > counts[usual[frame[1]]]):
                    usual[frame[1]] = frame
            for i, entry in enumerate(pages):
                mb, _box, frame, digital = entry
                common = usual.get(tuple(round(v, 1) for v in mb))
                if frame is not None or not digital or common is None:
                    continue
                page = doc[i]
                try:
                    box = page_content_box_pts(
                        page, visible=frac_box_to_points(common[0], mb))
                finally:
                    page.close()
                entry[1] = (union(shared[common], box) if box is not None
                            else shared[common])
            # Pass 3 — crop.
            for i, (mb, box, frame, _digital) in enumerate(pages):
                PDFIUM_LOCK.give_way()
                box = shared.get(frame, box)
                if box is None:
                    continue  # leave this page at full size
                l, b, r, t = box
                m = margin_pt
                if margin_ratio:
                    m = max(m, (r - l) * margin_ratio)
                side, end = m * side_scale, m * end_scale
                l, b = max(mb[0], l - side), max(mb[1], b - end)
                r, t = min(mb[2], r + side), min(mb[3], t + end)
                if r - l < 1 or t - b < 1:
                    continue  # implausibly tight — skip rather than clip
                page = doc[i]
                try:
                    page.set_mediabox(l, b, r, t)
                    page.set_cropbox(l, b, r, t)
                finally:
                    page.close()
            buf = io.BytesIO()
            doc.save(buf)
            return buf.getvalue()
        finally:
            doc.close()


def is_small_bar(img, box: tuple) -> bool:
    """Whether *box* on the page *img* holds a solid rectangle standing by
    itself: the full-resolution confirmation that a small candidate is a
    redaction mark, and not a bold word (whose white shows between its
    letters) nor the thick of a larger shape — a letter of a headline, a
    picture (the advertisements printed in Am. Home Prods. Corp. v. Johnson
    & Johnson, 436 F. Supp. 785, 788-89).

    *box* may stand a few pixels off the mark, found as it is on a reduced
    page, so the mark's own edges are looked for first: a line or two of
    paper is a tenth of a one-line mark by itself, and left the key number
    at the end of 566 F.3d 111 unerased."""
    from PIL import Image
    reach = 4       # pixels past the mark its clear edge is looked for in
    l, t, r, b = box
    l, t = max(0, l - reach), max(0, t - reach)
    r, b = min(img.width, r + reach), min(img.height, b + reach)
    if r - l <= 0 or b - t <= 0:
        return False
    dark = img.crop((l, t, r, b)).convert("L").point(
        lambda v: 255 if v < 100 else 0)
    w, h = dark.size

    def shares(region: tuple, size: tuple) -> list:
        """How black each line of *region* is, 0 to 255."""
        return list(dark.crop(region).resize(size, Image.BOX).tobytes())

    def extent(lines: list, core: tuple) -> tuple:
        """The first line and the last, and one, that are half black, from
        *core*'s — which the mark is known to hold — outward."""
        lo, hi = core
        while lo > 0 and lines[lo - 1] >= 128:
            lo -= 1
        while hi < len(lines) and lines[hi] >= 128:
            hi += 1
        return lo, hi

    # The middle of the box, which the mark covers wherever it stands in it.
    mid_x = (w // 2, w // 2 + 1)
    mid_y = (h // 2, h // 2 + 1)
    left, right = extent(shares((0, mid_y[0] - 1, w, mid_y[1] + 1), (w, 1)),
                         mid_x)
    top, bottom = extent(shares((left, 0, right, h), (1, h)), mid_y)
    if right - left < 4 or bottom - top < 4:
        return False
    bar = dark.crop((left, top, right, bottom))
    if bar.histogram()[255] < 0.90 * (right - left) * (bottom - top):
        return False

    def clear(region: tuple, size: tuple) -> bool:
        """Whether one of the lines of *region*, just past an edge, is paper
        throughout, or the page ends there."""
        return 0 in size or min(shares(region, size)) <= 26

    above, below = max(0, top - reach), min(h, bottom + reach)
    before, after = max(0, left - reach), min(w, right + reach)
    # One side may touch print: a line set close under the mark.
    return sum((
        clear((left, above, right, top), (1, top - above)),
        clear((left, bottom, right, below), (1, below - bottom)),
        clear((before, top, left, bottom), (left - before, 1)),
        clear((right, top, after, bottom), (after - right, 1)))) >= 3


def whiten_pdf_redactions(img, _ds: int = 4) -> list:
    """Erase the solid black redaction rectangles from a rendered page image
    (in place), returning the erased boxes as ``[(l, t, r, b), …]`` in image
    pixels.

    The static.case.law scans black out still-copyrighted West material
    (headnotes, syllabus, key numbers) with filled rectangles baked into the
    page bitmap; printed, they drink ink.  The image is box-averaged down 4×
    so solid black stays near 0 while text and halftones rise, and
    near-black blocks are grown into connected components.  Two shapes
    qualify: the big blocks (wide — ≥8% of the page — at least a text line
    tall, and ≥88% solid, which body text and headings never are), and the
    small one-line boxes West's key-number cites leave at paragraph heads —
    those are additionally verified at full resolution (see
    :func:`is_small_bar`)."""
    from PIL import Image
    W, H = img.size
    w, h = max(1, W // _ds), max(1, H // _ds)
    small = img.convert("L").resize((w, h), Image.BOX)

    def full(box: tuple) -> tuple:
        """Reduced pixels *box* ``(l, t, r, b)`` on the full page, by its
        true scale — a shade over *_ds* where the page's size is no multiple
        of it, which, rounded down, put a box 2 or 3 pixels short of its bar
        at the far side of the page."""
        l, t, r, b = box
        return (max(0, int(l * W / w)), max(0, int(t * H / h)),
                min(W, -int(-r * W // w)), min(H, -int(-b * H // h)))

    black = [v <= 48 for v in small.tobytes()]
    seen = bytearray(w * h)
    min_w = max(6, int(0.08 * w))
    min_h = max(3, int(0.005 * h))
    max_key_h = max(4, int(0.035 * h))   # a key-cite box is ~one text line
    boxes: list[tuple[int, int, int, int]] = []
    for start in range(w * h):
        if not black[start] or seen[start]:
            continue
        seen[start] = 1
        stack = [start]
        n = 0
        lo_x = hi_x = start % w
        lo_y = hi_y = start // w
        while stack:
            p = stack.pop()
            n += 1
            x, y = p % w, p // w
            if x < lo_x:
                lo_x = x
            elif x > hi_x:
                hi_x = x
            if y < lo_y:
                lo_y = y
            elif y > hi_y:
                hi_y = y
            for q in (p - 1 if x else -1,
                      p + 1 if x < w - 1 else -1,
                      p - w, p + w if y < h - 1 else -1):
                if q >= 0 and black[q] and not seen[q]:
                    seen[q] = 1
                    stack.append(q)
        bw, bh = hi_x - lo_x + 1, hi_y - lo_y + 1
        keep = bw >= min_w and bh >= min_h and n >= 0.88 * bw * bh
        if (not keep and 2 <= bh <= max_key_h and 2 <= bw <= int(0.3 * w)
                and n >= 0.72 * bw * bh):
            keep = is_small_bar(
                img, full((lo_x, lo_y, hi_x + 1, hi_y + 1)))
        if keep:
            boxes.append((lo_x, lo_y, hi_x, hi_y))
    fill = 255 if img.mode == "L" else (255,) * len(img.getbands())
    gray = img.convert("L") if boxes else None
    out: list = []
    for lo_x, lo_y, hi_x, hi_y in boxes:
        # Found on the reduced page, a box is known only to a reduced
        # pixel; at full size it is trimmed to the bar itself, and a
        # pixel more for its soft edge.  Padded a reduced pixel instead, it
        # took the tops off the line printed just under a running head's
        # bar (Milburn ex rel. Milburn v. Anne Arundel Cnty. Dep't of Soc.
        # Servs., 871 F.2d 474, 475).
        box = solid_extent(gray, full((lo_x - 1, lo_y - 1,
                                        hi_x + 2, hi_y + 2)), 2 * _ds)
        img.paste(fill, box)
        out.append(box)
    return out


def solid_extent(gray, box: tuple, band: int) -> tuple:
    """*box*, on the grayscale page *gray*, its edges drawn in — by at most
    *band* pixels — to where the bar it was found around ends, and a pixel
    wider for the bar's soft edge.  Each side is followed out from the line
    just within the band, where the bar is dark, to the first line white
    where that one is dark: so a bar's notch is kept, and its edge where
    the scan set it askew (the faint lines left down the redacted caption
    of Frigaliment Importing Co. v. B.N.S. Int'l Sales Corp., 190 F. Supp.
    116), and the print beside it, past a gap, is not."""
    from PIL import ImageChops

    l, t, r, b = box
    w, h = r - l, b - t
    if w <= 2 * band or h <= 2 * band:
        return box
    dark = gray.crop(box).point(lambda v: 255 if v < 128 else 0)

    def drawn_in(line) -> int:
        """How many of the band's lines, *line(k)* the k-th from outside,
        lie outside the bar."""
        core = line(band)
        need = core.histogram()[255]
        if not need:
            return 0
        for k in range(band - 1, -1, -1):
            hit = ImageChops.multiply(line(k), core).histogram()[255]
            if hit <= 0.02 * need:
                return k + 1
        return 0

    top = drawn_in(lambda k: dark.crop((0, k, w, k + 1)))
    bottom = drawn_in(lambda k: dark.crop((0, h - 1 - k, w, h - k)))
    left = drawn_in(lambda k: dark.crop((k, 0, k + 1, h)))
    right = drawn_in(lambda k: dark.crop((w - 1 - k, 0, w - k, h)))
    return (l + max(0, left - 1), t + max(0, top - 1),
            r - max(0, right - 1), b - max(0, bottom - 1))


def page_fully_redacted(text: str, boxes: list, size: tuple) -> bool:
    """True when redaction left the page with nothing worth printing:
    erased boxes covering a good share of it and a text layer holding no
    real words — just the page number, since case.law strips the text under
    its redactions.  That's a headnotes page of a fully-redacted West
    opinion (all boxes, "286" at the top); the print omits it entirely.
    Every content page keeps dozens of words, so the margin is wide."""
    if not boxes:
        return False
    W, H = size
    area = sum((r - l) * (b - t) for l, t, r, b in boxes)
    if area < 0.15 * W * H:
        return False
    return len(re.findall(r"[A-Za-z]{2,}", text or "")) < 3
