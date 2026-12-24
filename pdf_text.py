"""A PDF's text layer: its characters in reading order, and the citations in it.

The text comes with each character's box and whether it is italic, which is
what the citation scan needs to tell a case's name from the prose around it.
Text recognised from a scan is put right first where its layer is unusable.
Nothing here touches a window.
"""

from __future__ import annotations

import re
from typing import Optional

import brief_reader
from citations import page_furniture, scan_text
from pdf_pages import page_has_scan_background
from pdfium_lock import PDFIUM_LOCK
from scan_process import detect_links


# Bit 7 of a PDF font descriptor's flags (PDF 1.7 §9.8.2, Table 123): the face
# is italic.  Case names are set in italic and the prose around them is not.
FONT_FLAG_ITALIC = 1 << 6


def pdf_ocr_scan_pages(pdf_bytes: bytes, between_pages=None) -> set[int]:
    """Page indexes whose OCR geometry is not safe to color.

    Some GovInfo U.S. Reports PDFs (including volume 567) are full-page
    images, but their hidden ABBYY-style text is accurately positioned. Its
    oddity is that every glyph has an almost zero-height box and words arrive
    letter-spaced (``"C i t e  a s: 5 6 7 U. S."``). The extractor repairs
    that distinctive geometry; those pages can therefore use the ordinary
    blue citation treatment. Other OCR-over-scan pages remain quiet.

    The PDFium lock is taken a page at a time, as in
    :func:`extract_pdf_text_and_style`, and ``between_pages`` is called
    before each page (see _yield_to_ui).
    """
    import pypdfium2 as pdfium

    pages: set[int] = set()
    with PDFIUM_LOCK:
        doc = pdfium.PdfDocument(pdf_bytes)
    try:
        with PDFIUM_LOCK:
            n_pages = len(doc)
        for i in range(n_pages):
            if between_pages is not None:
                between_pages()
            with PDFIUM_LOCK:
                page = doc[i]
                try:
                    if (
                        page_has_scan_background(page)
                        and not page_has_repairable_ocr_text(page)
                    ):
                        pages.add(i)
                finally:
                    page.close()
    finally:
        with PDFIUM_LOCK:
            doc.close()
    return pages


def union_line_runs(boxes: list) -> list:
    """Group glyph boxes (in reading order, PDF points ``(l, b, r, t)``) into
    one union rectangle per line: a new run starts whenever a box no longer
    shares a vertical band with the current one (i.e. the citation wrapped to
    the next line).  So a cite split across lines yields one rectangle per line
    that the overlay can highlight separately."""
    runs: list = []
    cur: list = []
    for bx in boxes:
        if cur and (bx[3] <= cur[-1][1] or bx[1] >= cur[-1][3]):
            runs.append(cur)
            cur = [bx]
        else:
            cur.append(bx)
    if cur:
        runs.append(cur)
    out: list = []
    for run in runs:
        out.append((
            min(b[0] for b in run), min(b[1] for b in run),
            max(b[2] for b in run), max(b[3] for b in run),
        ))
    return out


def column_reading_order(chars: list) -> "Optional[list]":
    """The order to read a page set in two columns — its characters' local
    indexes, with ``-1`` wherever a line break has to be supplied — or
    ``None`` for a page in one column, read in the order its text came.

    A reporter's scan prints two columns, and its text layer can run each line
    straight across the gutter: "provide. Cf. Mathews v. Eldridge, 424 act or
    failure to act. / U.S. 319, 334-35, …" — a citation broken at a line's end
    in one column continued only after the other column's line.  Read column
    by column it is one citation again.  The gutter is where no line's glyphs
    reach across the middle of the page while both sides of it are thick with
    text (a table of authorities, its page numbers set flush right, is not);
    a line that does reach across it — a caption, a heading set full width —
    closes the columns above it, which are read first.

    Each column's footnotes, set in smaller type at its foot, are read after
    both columns' text: a sentence the left column breaks off — "(quoting
    Zimmerman v. Tribble, 226 F.3d" — goes on at the top of the right one
    ("568, 571 (7th Cir.2000)"), not in the note below it ("1. Section
    1915A …", which read as 226 F.3d 1)."""
    import statistics

    lines: list = []
    cur: list = []
    for i, (ch, _bx) in enumerate(chars):
        cur.append(i)
        if ch == "\n":
            lines.append(cur)
            cur = []
    if cur:
        lines.append(cur)
    glyphs = [(i, bx) for i, (ch, bx) in enumerate(chars)
              if bx is not None and not ch.isspace()]
    if len(lines) < 8 or len(glyphs) < 200:
        return None
    left = min(bx[0] for _i, bx in glyphs)
    width = max(bx[2] for _i, bx in glyphs) - left
    if width < 100:
        return None
    # How many lines have ink at each point across the page.
    cover = [0] * (int(width) + 2)
    counted = 0
    for line in lines:
        marks: set = set()
        for i in line:
            ch, bx = chars[i]
            if bx is not None and not ch.isspace():
                marks.update(range(int(bx[0] - left), int(bx[2] - left) + 1))
        if marks:
            counted += 1
            for x in marks:
                if 0 <= x < len(cover):
                    cover[x] += 1
    lo, hi = int(0.3 * width), int(0.7 * width)
    gut = min(range(lo, hi + 1), key=lambda x: cover[x])
    if counted < 8 or cover[gut] > 0.08 * counted:
        return None
    a = b = gut
    while a > lo and cover[a - 1] <= cover[gut]:
        a -= 1
    while b < hi and cover[b + 1] <= cover[gut]:
        b += 1

    def thick(x0: float, x1: float) -> bool:
        band = cover[max(0, int(x0)):max(0, int(x1))]
        return bool(band) and sum(band) / len(band) >= 0.4 * counted

    if not (thick(0.1 * width, a - 0.05 * width)
            and thick(b + 0.05 * width, 0.9 * width)):
        return None
    gutter = left + (a + b) / 2

    # Small type: a line whose lowercase letters stand well short of the
    # page's own — a footnote's.  None when a line has too few to say.
    lower = [bx[3] - bx[1] for i, bx in glyphs if chars[i][0].islower()]
    small_h = 0.9 * statistics.median(lower) if len(lower) >= 50 else 0.0

    def small(part: list) -> "Optional[bool]":
        heights = [chars[i][1][3] - chars[i][1][1] for i in part
                   if i >= 0 and chars[i][1] is not None
                   and chars[i][0].islower()]
        if len(heights) < 4:
            return None
        return statistics.median(heights) < small_h

    def fresh() -> dict:
        return {"text": [], "notes": [], "maybe": [], "in_notes": False}

    cols = {"L": fresh(), "R": fresh()}

    def add(col: dict, part: list) -> None:
        """One line's worth of a column.  Two small lines running start its
        notes, and everything below them in the column is notes too."""
        kind = small(part)
        if col["in_notes"]:
            col["notes"] += part
        elif kind or (kind is None and col["maybe"]):
            col["maybe"].append(part)
            if kind and sum(small(p) is True for p in col["maybe"]) >= 2:
                col["in_notes"] = True
                col["notes"] += [i for p in col["maybe"] for i in p]
                col["maybe"] = []
        else:
            col["text"] += [i for p in col["maybe"] for i in p] + part
            col["maybe"] = []

    def flush() -> list:
        out = cols["L"]["text"] + cols["R"]["text"]
        for col in (cols["L"], cols["R"]):
            out += col["notes"] + [i for p in col["maybe"] for i in p]
        cols["L"], cols["R"] = fresh(), fresh()
        return out

    order: list = []
    for line in lines:
        sides: list = []
        side = None
        across = False
        for i in line:
            ch, bx = chars[i]
            if bx is not None and not ch.isspace():
                across = across or bx[0] < gutter < bx[2]
                side = "L" if (bx[0] + bx[2]) / 2 < gutter else "R"
            sides.append(side)
        if across:
            order += flush() + line
            continue
        # Whatever comes before the line's first glyph goes with it; spaces
        # and the line's end go with the glyph before them.
        first = next((s for s in sides if s), "L")
        sides = [s or first for s in sides]
        for want in ("L", "R"):
            part = [i for i, s in zip(line, sides) if s == want]
            if part:
                if chars[part[-1]][0] != "\n":
                    part.append(-1)
                add(cols[want], part)
    return order + flush()


def extract_pdf_text_pages(pdf_bytes: bytes) -> list:
    """The character/box data alone — see :func:`extract_pdf_text_and_style`."""
    return extract_pdf_text_and_style(pdf_bytes)[0]


def degenerate_ocr_metrics(chars: list) -> "Optional[tuple[float, float]]":
    """Return ``(median glyph width, inferred line gap)`` for the repairable
    GovInfo/ABBYY hidden-text shape, or ``None`` for ordinary PDF text.

    In the affected U.S. Reports files the OCR font is one point high but its
    text matrix has effectively no vertical scale: glyph boxes are several PDF
    points wide and only hundredths of a point tall. That ratio is far outside
    real typesetting, and gives us a narrow signature that does not rewrite
    conventional born-digital text or ordinary OCR layers.
    """
    import statistics

    boxes = [
        box
        for ch, box in (chars or ())
        if (
            box is not None
            and ch
            and not ch.isspace()
            and box[2] > box[0]
            and box[3] > box[1]
        )
    ]
    if len(boxes) < 40:
        return None
    widths = [box[2] - box[0] for box in boxes]
    heights = [box[3] - box[1] for box in boxes]
    median_width = statistics.median(widths)
    median_height = statistics.median(heights)
    if median_width <= 0 or median_height >= 0.08 * median_width:
        return None

    # Merge tiny baseline jitter before measuring the distance between lines.
    levels: list[float] = []
    for y in sorted((box[3] for box in boxes), reverse=True):
        if not levels or levels[-1] - y > 1.0:
            levels.append(y)
    gaps = [
        upper - lower
        for upper, lower in zip(levels, levels[1:])
        if 4.0 <= upper - lower <= 30.0
    ]
    line_gap = (
        statistics.median(gaps)
        if gaps
        else max(8.0, median_width * 3.0)
    )
    return median_width, line_gap


def page_has_repairable_ocr_text(page) -> bool:
    """Whether *page* carries the zero-height OCR geometry repaired below.

    Only a prefix is needed to recognize the signature. Keeping this check
    inside :func:`pdf_ocr_scan_pages` lets that pass decide whether links may
    be colored without changing the extraction function's long-standing
    two-value return type.
    """
    tp = None
    try:
        tp = page.get_textpage()
        count = min(tp.count_chars(), 768)
        if count < 40:
            return False
        whole = tp.get_text_range(0, count)
        aligned = len(whole) == count
        chars = []
        for i in range(count):
            ch = whole[i] if aligned else tp.get_text_range(i, 1)
            try:
                box = tp.get_charbox(i)
            except Exception:
                box = None
            chars.append((ch or " ", box))
        return degenerate_ocr_metrics(chars) is not None
    except Exception:
        return False
    finally:
        if tp is not None:
            try:
                tp.close()
            except Exception:
                pass


def repair_degenerate_ocr_page(
    chars: list, slants: list,
) -> "tuple[list, list]":
    """Repair GovInfo's zero-height, letter-spaced hidden OCR text.

    The returned character stream keeps a parallel italic flag for every
    character. Artificial inter-letter spaces are removed using the glyph
    positions, real word/line gaps are retained, and the baseline-only boxes
    are expanded to the inferred printed line height. Citation detection,
    text selection, section recognition, and reporter-page alignment can then
    consume the page exactly like a normal text-bearing PDF.
    """
    import statistics

    metrics = degenerate_ocr_metrics(chars)
    if metrics is None:
        return chars, slants
    _median_width, line_gap = metrics
    glyph_height = min(14.0, max(6.0, line_gap * 0.72))

    # Build nearest-visible-glyph indexes once. A typical opinion has hundreds
    # of synthetic spaces per page; rescanning for each one would be quadratic.
    count = len(chars)
    previous: list["Optional[int]"] = [None] * count
    following: list["Optional[int]"] = [None] * count
    visible = None
    for i, (ch, box) in enumerate(chars):
        previous[i] = visible
        if ch and not ch.isspace() and box is not None:
            visible = i
    visible = None
    for i in range(count - 1, -1, -1):
        following[i] = visible
        ch, box = chars[i]
        if ch and not ch.isspace() and box is not None:
            visible = i

    expanded: list = []
    for ch, box in chars:
        if box is not None and ch and not ch.isspace():
            baseline = (box[1] + box[3]) / 2.0
            box = (
                box[0],
                baseline - glyph_height * 0.20,
                box[2],
                baseline + glyph_height * 0.80,
            )
        expanded.append((ch, box))

    out_chars: list = []
    out_slants: list = []
    i = 0
    while i < count:
        ch, _box = chars[i]
        if not ch.isspace():
            out_chars.append(expanded[i])
            out_slants.append(bool(slants[i]) if i < len(slants) else False)
            i += 1
            continue

        end = i + 1
        while end < count and chars[end][0].isspace():
            end += 1
        whitespace = "".join(value for value, _box in chars[i:end])
        left = previous[i]
        right = following[end - 1]
        keep = False
        value = " "
        if "\r" in whitespace or "\n" in whitespace:
            keep, value = True, "\n"
        elif left is None or right is None:
            keep = True
        else:
            left_ch, left_box = chars[left]
            right_ch, right_box = chars[right]
            if abs(left_box[3] - right_box[3]) > max(1.0, line_gap * 0.20):
                keep, value = True, "\n"
            else:
                gap = right_box[0] - left_box[2]
                width = statistics.median((
                    left_box[2] - left_box[0],
                    right_box[2] - right_box[0],
                ))
                # Display-cap runs in the Reporter are deliberately tracked
                # more widely than prose. Wide m/w glyphs also need a little
                # extra room because this OCR font gives every box one width.
                threshold = (
                    1.85
                    if left_ch.isupper() and right_ch.isupper()
                    else 1.45
                )
                if left_ch in "mMwW" or right_ch in "mMwW":
                    threshold += 0.20
                keep = width > 0 and gap >= threshold * width
        if keep:
            out_chars.append((value, None))
            out_slants.append(False)
        i = end
    return out_chars, out_slants


class PageSlants(list):
    """One page's italic flags — a bool per character, as ever — carrying the
    page's superscript digits beside them: ``superscripts``, the indexes of
    its footnote marks (see :func:`brief_reader.superscript_digits`), which the
    citation scan must not read as a volume or a page.  They ride on the flags
    so the extractor keeps the two-value return every PDF viewer unpacks and
    hands on unchanged; a plain list of flags simply has none."""

    def __init__(self, flags=(), superscripts=()) -> None:
        super().__init__(flags)
        self.superscripts = frozenset(superscripts)


def extract_pdf_text_and_style(
    pdf_bytes: bytes, between_pages=None,
) -> "tuple[list, list]":
    """Extract a PDF's text layer, as ``(pages, italics)``.

    ``pages`` is ``[[(char, box_or_None), …], …]`` — one list per page, each a
    parallel run of characters and their glyph boxes ``(left, bottom, right,
    top)`` in PDF points (``None`` for a char with no usable box, e.g. a line
    break), measured from the corner of the page as it is shown.  PDFium gives
    them in the page's own coordinate space, which need not begin at 0 — a
    Library of Congress U.S. Reports scan's page box begins 1.92 or 3.84 pt up
    — while everything that places a box on the rendered page (the viewer's
    links, search hits and selection) counts from the corner; left as they
    came, the boxes landed that far above their words, the bottom of every
    citation outside its own link.

    ``italics`` is the same shape with a bool per character, true where
    the glyph is set in an italic face: case names are italicised and the prose
    around them is not, which is what tells a citation from a sentence that
    merely ends in a capitalised word.  Each page's flags are a
    :class:`PageSlants`, which also names the page's footnote marks.

    Runs on a background thread: it loads its *own* pdfium document (never the
    pane's), touches no tk objects, and returns plain data.  Every PDFium call is
    taken under :data:`PDFIUM_LOCK`, per page, so it interleaves safely with the
    main thread's page rendering instead of racing it.  Shared by the citation
    linker and the find bar so the text is extracted only once.
    ``between_pages`` is called before each page — :func:`_yield_to_ui`, by a
    reader that should give way to a window going up."""
    import pypdfium2 as pdfium

    with PDFIUM_LOCK:
        doc = pdfium.PdfDocument(pdf_bytes)
    try:
        pages: list = []
        italics: list = []
        try:
            with PDFIUM_LOCK:
                n_pages = len(doc)
        except Exception:
            return [], []
        import ctypes

        import pypdfium2.raw as C

        # The font descriptor's italic bit.  Only the flags are wanted, so the
        # name buffer is as small as the call will accept.
        name_buf = ctypes.create_string_buffer(4)
        font_flags = ctypes.c_int(0)
        for pi in range(n_pages):
            if between_pages is not None:
                between_pages()
            chars: list = []
            slants: list = []
            marks: set = set()
            with PDFIUM_LOCK:
                page = doc[pi]
                try:
                    try:
                        ox, oy = page.get_cropbox()[:2]
                    except Exception:
                        ox = oy = 0.0
                    tp = page.get_textpage()
                    try:
                        n = tp.count_chars()
                        whole = tp.get_text_range()
                        aligned = len(whole) == n
                        for i in range(n):
                            ch = whole[i] if aligned else tp.get_text_range(i, 1)
                            if not ch:
                                ch = " "
                            try:
                                bx = tp.get_charbox(i)
                                if not (bx and bx[2] > bx[0] and bx[3] > bx[1]):
                                    bx = None
                                elif ox or oy:
                                    bx = (bx[0] - ox, bx[1] - oy,
                                          bx[2] - ox, bx[3] - oy)
                            except Exception:
                                bx = None
                            chars.append((ch, bx))
                            try:
                                font_flags.value = 0
                                C.FPDFText_GetFontInfo(
                                    tp.raw, i, name_buf, 4,
                                    ctypes.byref(font_flags),
                                )
                                slants.append(
                                    bool(font_flags.value & FONT_FLAG_ITALIC))
                            except Exception:
                                slants.append(False)
                        try:
                            marks = brief_reader.superscript_digits(
                                tp, [ch for ch, _bx in chars])
                        except Exception:
                            marks = set()
                    finally:
                        tp.close()
                except Exception:
                    chars = []
                    slants = []
                finally:
                    page.close()
            repaired, slants = repair_degenerate_ocr_page(chars, slants)
            if repaired is not chars:
                marks = set()   # the repair renumbers the characters
            pages.append(repaired)
            italics.append(PageSlants(slants, marks))
        return pages, italics
    finally:
        with PDFIUM_LOCK:
            doc.close()


def citation_links_from_pages(pages: list, italics: "Optional[list]" = None,
                              between_pages=None) -> dict:
    """Build the per-page clickable-citation rectangles from extracted page char
    data (see :func:`extract_pdf_text_pages`).  Pure — no PDFium, no tk — so it
    is cheap to run on the worker right after extraction:

        {page_index: [(rect_pts, action, snippet), …]}

    Detection runs over the whole document at once (so "Id." and short forms
    resolve against citations anywhere in it); a per-character offset map ties
    each detected span back to its glyph boxes, and a citation that wraps across
    lines (or pages) becomes one rectangle per line.  ``between_pages`` is
    called before each page is read (see _yield_to_ui)."""
    parts: list = []               # global text pieces
    gmap: list = []                # global index -> (page, local) or (None, None)
    slants: list = []              # global index -> is the glyph italic
    for pi, chars in enumerate(pages):
        if between_pages is not None:
            between_pages()
        page_italics = italics[pi] if italics and pi < len(italics) else ()
        # A footnote mark is scanned as a space: in front of a record cite it
        # would be a volume ("injury.⁴ Appl. 6" as 4 Appl. 6), after a page
        # more of the page ("183⁴" as 1834).  So is the page's furniture — its
        # e-filing stamp, and its number on the first or last line — which a
        # citation broken across the page would otherwise run through ("253
        # [stamp] 20 F.3d 1020" as 20 F.3d 1020).  The page keeps both.
        blank = set(getattr(page_italics, "superscripts", ()))
        page_text = "".join(ch for ch, _bx in chars)
        if len(page_text) == len(chars):
            for s, e in page_furniture(page_text):
                blank.update(range(s, e))
        # A two-column page is read column by column (-1: a line break the
        # text layer ran across the gutter instead of giving).
        order = column_reading_order(chars)
        for li in range(len(chars)) if order is None else order:
            if li < 0:
                parts.append("\n")
                gmap.append((None, None))
                slants.append(False)
                continue
            ch = chars[li][0]
            if ch in "\ufffe\u00ad":
                # The hyphen of a word broken at a line's end, which PDFium
                # joins back up around U+FFFE: read without it, "Cali\ufffe
                # fornia, supra" names California and "Com\ufffepare" is the
                # signal it is.
                continue
            parts.append(" " if li in blank and not ch.isspace() else ch)
            gmap.append((pi, li))
            slants.append(li < len(page_italics) and bool(page_italics[li]))
        parts.append("\n")          # page separator (keeps words from fusing)
        gmap.append((None, None))
        slants.append(False)
    text = scan_text("".join(parts))
    try:
        links = detect_links(
            text, italic=slants if italics is not None else None)
    except Exception as exc:
        print(f"[pdf] finding a page's citations: {exc}")
        return {}

    result: dict = {}
    for start, end, action in links:
        per_page: dict = {}
        for g in range(start, end):
            pi, li = gmap[g]
            if pi is None or text[g].isspace():
                continue    # a mark or furniture read as a space draws no link
            bx = pages[pi][li][1]
            if bx is not None:
                per_page.setdefault(pi, []).append(bx)
        snippet = re.sub(r"\s+", " ", text[start:end]).strip()
        for pi, boxes in per_page.items():
            for rect in union_line_runs(boxes):
                result.setdefault(pi, []).append((rect, action, snippet))
    return result


def detect_pdf_citation_links(pdf_bytes: bytes) -> dict:
    """Convenience wrapper: extract a PDF's text and return its citation
    rectangles (see :func:`citation_links_from_pages`)."""
    return citation_links_from_pages(*extract_pdf_text_and_style(pdf_bytes))


def citation_links_from_visible_pdf_text(
    pdf_bytes: bytes, pages: list, italics: "Optional[list]" = None,
    between_pages=None,
) -> "tuple[dict, set[int]]":
    """Citation rectangles for the whole document, plus the page indexes
    whose OCR glyph geometry remains unsuitable for coloring. The repairable
    zero-height GovInfo layer has already been normalized by extraction; other
    OCR boxes can land imprecisely, so the pane renders those pages' links
    *quietly* — no tint, no recoloring — while keeping them clickable (see
    :meth:`_PdfPane.set_citation_links`).  ``between_pages`` is called
    before each page is read, in both passes (see _yield_to_ui)."""
    try:
        ocr_pages = pdf_ocr_scan_pages(pdf_bytes, between_pages)
    except Exception as exc:
        print(f"[pdf-links] OCR scan check failed: {exc}")
        ocr_pages = set()
    return (citation_links_from_pages(pages, italics, between_pages),
            ocr_pages)
