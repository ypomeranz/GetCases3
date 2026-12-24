"""Plain-text extraction for uploaded briefs (PDF, ``.docx``, ``.rtf``,
``.doc``).

Used by GetCases' "Open Brief…" feature: the extracted text is scanned for
citations (see :mod:`citations`) and shown with every case/statute/rule cite
highlighted and clickable.  The brief checker (:mod:`brief_quotes`) reads
:func:`text_in_order`, which sets a PDF's footnotes after its pages.

Design notes
------------
* ``.docx`` is an Open-Packaging zip; the body text lives in
  ``word/document.xml``.  We pull the ``<w:t>`` runs (with ``<w:tab>``/``<w:br>``
  / paragraph breaks) using only the standard library, so no third-party
  dependency is required.
* ``.rtf`` is parsed with the well-known striprtf control-word state machine —
  again stdlib only.
* ``.doc`` (the legacy OLE binary) has no clean stdlib reader.  We try common
  command-line converters (``antiword``/``catdoc``/LibreOffice) when present and
  fall back to a crude printable-run extraction, which is lossy on formatting
  but still surfaces the (ASCII) citations the feature cares about.
* ``.txt`` is read directly.

Run ``python3 brief_reader.py`` for an offline self-test (exit 0 = pass).
"""

from __future__ import annotations

import os
import re
import subprocess
import zipfile
from xml.etree import ElementTree as ET

__all__ = ["extract_text", "text_in_order", "superscript_digits",
           "SUPPORTED_EXTS"]

SUPPORTED_EXTS = (".pdf", ".docx", ".rtf", ".doc", ".txt")


def extract_text(path: str) -> str:
    """Return the plain text of a brief, dispatching on file extension.

    Raises ``ValueError`` for an unsupported type and the underlying error
    (e.g. a bad zip) when a known type can't be read.
    """
    ext = os.path.splitext(path)[1].lower()
    if ext == ".pdf":
        return _pdf_text(path)
    if ext == ".docx":
        return _docx_text(path)
    if ext == ".rtf":
        with open(path, "rb") as fh:
            raw = fh.read()
        return rtf_to_text(raw.decode("latin-1", "replace"))
    if ext == ".doc":
        return _doc_text(path)
    if ext in (".txt", ".text"):
        with open(path, "rb") as fh:
            return fh.read().decode("utf-8", "replace")
    raise ValueError(
        f"Unsupported brief format {ext!r}. "
        "Use a .pdf, .docx, .rtf, .doc or .txt file."
    )


# ---------------------------------------------------------------------------
# .pdf  (text layer via pypdfium2; the visual PDF is no longer shown — the
# extracted text is displayed in the same reader as Word/RTF briefs)
# ---------------------------------------------------------------------------

def _pdf_text(path: str) -> str:
    """Extract a PDF's text layer with pypdfium2, page by page, then clean it
    up for display: join hyphenated line-breaks and trim runaway blank lines
    while keeping paragraph structure.  Citations that wrap across a line are
    handled by the detector (its patterns tolerate the embedded newline), so
    line breaks are otherwise preserved to keep the brief's formatting."""
    return _clean_pdf_text("\n\n".join(_pdf_pages(path)))


def text_in_order(path: "str | bytes") -> str:
    """The document's text as it is read, for matching what it quotes: a
    PDF's pages joined without their numbers, and its footnotes after them,
    so that neither falls in the middle of a sentence (see
    :func:`_notes_start`).  Any other file's is :func:`extract_text`'s.
    *path* may be a PDF's own bytes."""
    if isinstance(path, str) and os.path.splitext(path)[1].lower() != ".pdf":
        return extract_text(path)
    body: list[str] = []
    notes: list[str] = []
    for page in _pdf_pages(path, _page_and_notes):
        matter, _mark, below = page.partition(_NOTES_BELOW)
        body.append(_without_furniture(matter))
        if below.strip():
            notes.append(_without_furniture(below))
    text = "\n".join(body)
    if notes:
        text += "\n\n" + NOTES_HEADING + "\n\n" + "\n".join(notes)
    return _clean_pdf_text(text)


#: What :func:`text_in_order` puts ahead of the footnotes.
NOTES_HEADING = "FOOTNOTES"
#: Between a page's matter and its footnotes, as _page_and_notes gives them.
_NOTES_BELOW = "\x0c"


def _without_furniture(page: str) -> str:
    """A page's text without its number and stamps, or blank lines at its
    ends."""
    import citations

    page = page.replace("\r\n", "\n").replace("\r", "\n")
    for start, end in sorted(citations.page_furniture(page), reverse=True):
        page = page[:start] + page[end:]
    return page.strip("\n ")


def _pdf_pages(path: "str | bytes", read=None) -> list[str]:
    """Each page's text, as *read* (:func:`_page_text`) gives it; "" for one
    that cannot be read."""
    try:
        import pypdfium2 as pdfium
    except ImportError as exc:
        raise ValueError(
            "Reading PDF briefs needs the 'pypdfium2' package.\n"
            "Install it with:  pip install pypdfium2"
        ) from exc

    from pdfium_lock import PDFIUM_LOCK

    read = read or _page_text
    # Per-page locking (PDFium is not thread-safe): this may run on a worker
    # thread while the GUI's PDF pane renders pages on the main thread.
    with PDFIUM_LOCK:
        doc = pdfium.PdfDocument(path)
        n_pages = len(doc)
    pages: list[str] = []
    try:
        for i in range(n_pages):
            with PDFIUM_LOCK:
                page = doc[i]
                try:
                    tp = page.get_textpage()
                    try:
                        pages.append(read(tp))
                    finally:
                        tp.close()
                except Exception:
                    pages.append("")
                finally:
                    page.close()
    finally:
        with PDFIUM_LOCK:
            doc.close()
    return pages


def _page_and_notes(tp) -> str:
    """A text page's text with :data:`_NOTES_BELOW` where its footnotes
    begin."""
    text = _page_text(tp)
    lines, at = [], 0
    for line in text.splitlines(keepends=True):
        lines.append((at, line))
        at += len(line)
    start = _notes_start(lines, _line_sizes(tp, lines)
                         if len(text) == tp.count_chars() else [])
    return text if start is None else (
        text[:start] + _NOTES_BELOW + text[start:])


def _line_sizes(tp, lines: list) -> list:
    """The size each of *lines* is set in: its letters' height, by the font's
    own, 0 where there are none to measure."""
    import ctypes

    try:
        import pypdfium2.raw as pdfium_c
        loose_box = pdfium_c.FPDFText_GetLooseCharBox
        rect = pdfium_c.FS_RECTF()
    except (ImportError, AttributeError):
        return []
    sizes = []
    for at, line in lines:
        letters = [i for i, ch in enumerate(line) if ch.islower()]
        found = []
        for i in letters[::max(1, len(letters) // 5)]:
            if loose_box(tp.raw, at + i, ctypes.byref(rect)):
                found.append(abs(rect.top - rect.bottom))
        sizes.append(sorted(found)[len(found) // 2] if found else 0.0)
    return sizes


_NOTE_NUMBER_RE = re.compile(r"\s*([⁰¹²³⁴⁵⁶⁷⁸⁹]+)")
# Not a line that happens to begin with a citation's volume ("18 U.S.C.").
_NOTE_HEAD_RE = re.compile(
    r"\s*(?:[⁰¹²³⁴⁵⁶⁷⁸⁹]+|[*†‡]|\d{1,2}\s+[“\"A-Z]"
    r"(?!\.|[A-Z]\.|ed\.|tat\.|ong\.))")


def _notes_start(lines: list, sizes: list) -> "int | None":
    """Where a page's footnotes begin: at the smaller type the page ends in,
    going by *sizes*, from where that is headed as a note is; else at the
    first line headed by a raised number that no later line is headed by (one
    that is may be the mark in the text)."""
    measured = [size for size in sizes if size]
    if len(measured) >= 4:
        body = max(measured)
        first = len(sizes)
        while first and sizes[first - 1] < 0.93 * body:
            first -= 1
        while first < len(sizes) and not (
                sizes[first] and _NOTE_HEAD_RE.match(lines[first][1])):
            first += 1
        if 0 < first < len(sizes):
            return lines[first][0]
    heads = [(at, m.group(1), line[m.end():].strip()) for at, line in lines
             if (m := _NOTE_NUMBER_RE.match(line))]
    numbers = [number for _at, number, _rest in heads]
    for i, (at, number, rest) in enumerate(heads):
        if rest and number not in numbers[i + 1:]:
            return at
    return None


_SUPERSCRIPT_DIGITS = str.maketrans("0123456789", "⁰¹²³⁴⁵⁶⁷⁸⁹")


def _page_text(tp) -> str:
    """A text page's characters, its footnote marks written as the
    superscript digits they are printed as ("injury.⁴") — so the reader shows
    them as marks, and the citation scan cannot take one for a volume."""
    n = tp.count_chars()
    whole = tp.get_text_range()
    chars = (list(whole) if len(whole) == n
             else [tp.get_text_range(i, 1) for i in range(n)])
    try:
        marks = superscript_digits(tp, chars)
    except Exception:
        marks = set()
    if not marks:
        return whole
    return "".join(ch.translate(_SUPERSCRIPT_DIGITS) if i in marks else ch
                   for i, ch in enumerate(chars))


_ASCII_DIGITS = frozenset("0123456789")


def superscript_digits(textpage, chars) -> set:
    """Indexes of the digits on a PDF text page that are set as superscripts:
    the footnote marks in the running text ("…irreparable injury.⁴") and the
    numbers that head the notes themselves.

    A text layer gives a mark as a plain digit, which the citation scan then
    reads as part of a citation — the mark in front of a record cite
    ("injury.⁴ Appl. 6, 31") as its volume, one set right after a page
    ("183⁴") as more of the page.  What sets a mark apart is how it is set: a
    run of digits smaller than the type beside it and lifted off that type's
    baseline.  Size is read from the loose character box — the font's full
    height at the size it is drawn, whatever the text matrix did to it — and
    the baseline from the character's origin, both through PDFium, so neither
    depends on how the fonts are named or sized in the file.

    *textpage* is a pypdfium2 text page; *chars* holds its characters one per
    character index (a string, or a list when the page's text range does not
    line up with its indexes).  The caller holds the PDFium lock.  A PDFium
    build without either measurement finds no marks, which is how things
    stood before this was read at all.
    """
    import ctypes

    try:
        import pypdfium2.raw as pdfium_c
        loose_box = pdfium_c.FPDFText_GetLooseCharBox
        char_origin = pdfium_c.FPDFText_GetCharOrigin
        rect = pdfium_c.FS_RECTF()
    except (ImportError, AttributeError):
        return set()
    raw = textpage.raw
    ox, oy = ctypes.c_double(), ctypes.c_double()
    n = len(chars)
    seen: dict = {}

    def metrics(i: int):
        """(left, right, size, baseline) of character *i*, or None."""
        if i not in seen:
            got = None
            if (loose_box(raw, i, ctypes.byref(rect))
                    and char_origin(raw, i, ctypes.byref(ox), ctypes.byref(oy))
                    and rect.top > rect.bottom and rect.right > rect.left):
                got = (rect.left, rect.right, rect.top - rect.bottom, oy.value)
            seen[i] = got
        return seen[i]

    def neighbour(i: int, step: int):
        """The nearest glyph from *i* in the direction *step*: past the spaces
        and line breaks the text layer puts around a mark, and no further."""
        for _ in range(4):
            if not 0 <= i < n:
                return None
            if not chars[i].isspace():
                return metrics(i)
            i += step
        return None

    marks: set = set()
    i = 0
    while i < n:
        first = metrics(i) if chars[i] in _ASCII_DIGITS else None
        if first is None:
            i += 1
            continue
        # A run of digits set alike: "183" and the "4" glued on after it are
        # two runs, however the text layer ran them together.
        j = i + 1
        while j < n and chars[j] in _ASCII_DIGITS:
            m = metrics(j)
            if (m is None or abs(m[2] - first[2]) > 0.1 * first[2]
                    or abs(m[3] - first[3]) > 0.1 * first[2]):
                break
            j += 1
        last = metrics(j - 1)
        size, base = first[2], first[3]
        for other, gap in ((neighbour(i - 1, -1), lambda o: first[0] - o[1]),
                           (neighbour(j, +1), lambda o: o[0] - last[1])):
            if other is None:
                continue
            o_size = other[2]
            lift = base - other[3]
            if (size <= 0.85 * o_size
                    and 0.12 * o_size <= lift <= 0.6 * o_size
                    and -0.5 * o_size <= gap(other) <= 1.2 * o_size):
                marks.update(range(i, j))
                break
        i = j
    return marks


def _clean_pdf_text(text: str) -> str:
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    # What PDFium gives for a hyphen at a line's end, with the break.
    text = text.replace("\ufffe", "-\n")
    # De-hyphenate words split across a line break ("evi-\ndence" → "evidence").
    # A hyphen with a digit on either side is no break in a word but part of
    # what is written — a page range ("573 U.S. at 232-\n33"), a section or
    # docket number ("§ 2000e-\n3", "No. 24-\ncv-161") — so it stays: the
    # range is "232-33", not page 23233.
    text = re.sub(
        r"(\w)-\n(\w)",
        lambda m: (m.group(1) + "-" + m.group(2)
                   if m.group(1).isdigit() or m.group(2).isdigit()
                   else m.group(1) + m.group(2)),
        text)
    # Collapse runs of blank lines (page joins, sparse layouts) to one gap.
    text = re.sub(r"\n[ \t]*\n[ \t]*(\n[ \t]*)+", "\n\n", text)
    return text.strip()


# ---------------------------------------------------------------------------
# .docx
# ---------------------------------------------------------------------------

_W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"


def _docx_text(path: str) -> str:
    """The paragraphs of a .docx, and after them those of its footnotes and
    endnotes."""
    with zipfile.ZipFile(path) as zf:
        try:
            xml = zf.read("word/document.xml")
        except KeyError as exc:  # not a Word document
            raise ValueError("this .docx has no word/document.xml") from exc
        paras = _docx_paragraphs(ET.fromstring(xml))
        for notes in ("word/footnotes.xml", "word/endnotes.xml"):
            if notes in zf.namelist():
                found = [text for text in _docx_paragraphs(
                    ET.fromstring(zf.read(notes))) if text.strip()]
                if found:
                    paras += ["", *found]
    return "\n".join(paras)


def _docx_paragraphs(root) -> list[str]:
    paras: list[str] = []
    for p in root.iter(_W + "p"):
        runs: list[str] = []
        for node in p.iter():
            tag = node.tag
            if tag == _W + "t":
                runs.append(node.text or "")
            elif tag == _W + "noBreakHyphen":
                runs.append("-")
            elif tag == _W + "tab":
                runs.append("\t")
            elif tag in (_W + "br", _W + "cr"):
                runs.append("\n")
        paras.append("".join(runs))
    return paras


# ---------------------------------------------------------------------------
# .rtf  (striprtf control-word state machine)
# ---------------------------------------------------------------------------

# Control words whose group content is metadata, not body text — their groups
# are skipped entirely.
_RTF_DESTINATIONS = frozenset((
    "aftncn", "aftnsep", "aftnsepc", "annotation", "atnauthor", "atndate",
    "atnicn", "atnid", "atnparent", "atnref", "atntime", "atrfend",
    "atrfstart", "author", "background", "bkmkcolf", "bkmkcoll", "bkmkend",
    "bkmkstart", "blipuid", "buptim", "category", "colorschememapping",
    "colortbl", "comment", "company", "creatim", "datafield", "datastore",
    "defchp", "defpap", "do", "doccomm", "docvar", "dptxbxtext", "ebcend",
    "ebcstart", "factoidname", "falt", "fchars", "ffdeftext", "ffentrymcr",
    "ffexitmcr", "ffformat", "ffhelptext", "ffl", "ffname", "ffstattext",
    "field", "file", "filetbl", "fldinst", "fldrslt", "fldtype", "fname",
    "fontemb", "fontfile", "fonttbl", "footer", "footerf", "footerl",
    "footerr", "footnote", "formfield", "ftncn", "ftnsep", "ftnsepc",
    "g", "generator", "gridtbl", "header", "headerf", "headerl", "headerr",
    "hl", "hlfr", "hlinkbase", "hlloc", "hlsrc", "hsv", "htmltag", "info",
    "keycode", "keywords", "latentstyles", "lchars", "levelnumbers",
    "leveltext", "lfolevel", "linkval", "list", "listlevel", "listname",
    "listoverride", "listoverridetable", "listpicture", "liststylename",
    "listtable", "listtext", "lsdlockedexcept", "macc", "maccPr", "mailmerge",
    "maln", "malnScr", "manager", "margPr", "mbrk", "mbrkBin", "mbrkBinSub",
    "mcGp", "mcGpRule", "mcs", "mcsr", "mctr", "mdiff", "mdispDef", "mdom",
    "mdPr", "me", "mendChr", "mf", "mfName", "mfPr", "mformPr", "mfr", "mhideBot",
    "mhideLeft", "mhideRight", "mhideTop", "mhtmltag", "mlim", "mlimloc",
    "mlimlow", "mlimlowPr", "mlimupp", "mlimuppPr", "mm", "mmaddfieldname",
    "mmath", "mmathPict", "mmathPr", "mmaxdist", "mmc", "mmcJc", "mmconnectstr",
    "mmconnectstrdata", "mmcPr", "mmcs", "mmdatasource", "mmheadersource",
    "mmmailsubject", "mmodso", "mmodsofilter", "mmodsofldmpdata",
    "mmodsomappedname", "mmodsoname", "mmodsorecipdata", "mmodsosort",
    "mmodsosrc", "mmodsotable", "mmodsoudl", "mmodsoudldata", "mmodsouniquetag",
    "mmPr", "mmquery", "mmr", "mnary", "mnaryPr", "mnoBreak", "mnum", "mobjDist",
    "moMath", "moMathPara", "moMathParaPr", "mopEmu", "mphant", "mphantPr",
    "mplcHide", "mpos", "mr", "mrad", "mradPr", "mrPr", "msepChr", "mshow",
    "mshp", "msPre", "msPrePr", "msSub", "msSubPr", "msSubSup", "msSubSupPr",
    "msSup", "msSupPr", "mstrikeBLTR", "mstrikeH", "mstrikeTLBR", "mstrikeV",
    "msub", "msubHide", "msup", "msupHide", "mtransp", "mtype", "mvertJc",
    "mvfmf", "mvfml", "mvtof", "mvtol", "mzeroAsc", "mzeroDesc", "mzeroWid",
    "nesttableprops", "nextfile", "nonesttables", "objalias", "objclass",
    "objdata", "object", "objname", "objsect", "objtime", "oldcprops",
    "oldpprops", "oldsprops", "oldtprops", "oleclsid", "operator", "panose",
    "password", "passwordhash", "pgp", "pgptbl", "picprop", "pict", "pn",
    "pnseclvl", "pntext", "pntxta", "pntxtb", "printim", "private", "propname",
    "protend", "protstart", "protusertbl", "pxe", "result", "revtbl",
    "revtim", "rsidtbl", "rxe", "shp", "shpgrp", "shpinst", "shppict",
    "shprslt", "shptxt", "sn", "sp", "staticval", "stylesheet", "subject",
    "sv", "svb", "tc", "template", "themedata", "title", "txe", "ud", "upr",
    "userprops", "wgrffmtfilter", "windowcaption", "writereservation",
    "writereservhash", "xe", "xform", "xmlattrname", "xmlattrvalue", "xmlclose",
    "xmlname", "xmlnstbl", "xmlopen",
))

# Control words that map to a literal character / break.
_RTF_SPECIALCHARS = {
    "par": "\n", "sect": "\n\n", "page": "\n\n", "line": "\n", "tab": "\t",
    "emdash": "—", "endash": "–", "emspace": " ",
    "enspace": " ", "qmspace": " ", "bullet": "•",
    "lquote": "‘", "rquote": "’", "ldblquote": "“",
    "rdblquote": "”",
}

_RTF_PATTERN = re.compile(
    r"\\([a-z]{1,32})(-?\d{1,10})?[ ]?|\\'([0-9a-fA-F]{2})|\\([^a-z])|"
    r"([{}])|[\r\n]+|(.)",
    re.IGNORECASE,
)


def rtf_to_text(text: str) -> str:
    """Convert an RTF string to plain text (striprtf algorithm)."""
    stack: list[tuple[int, bool]] = []
    ignorable = False       # whether current group is a skipped destination
    ucskip = 1              # chars to skip after a \\uN unicode escape
    curskip = 0             # chars still to skip
    out: list[str] = []
    for match in _RTF_PATTERN.finditer(text):
        word, arg, hexv, char, brace, tchar = match.groups()
        if brace:
            curskip = 0
            if brace == "{":
                stack.append((ucskip, ignorable))
            elif brace == "}":
                if stack:
                    ucskip, ignorable = stack.pop()
        elif char:  # \\x escaped control symbol
            curskip = 0
            if char == "~":
                if not ignorable:
                    out.append(" ")
            elif char in "{}\\":
                if not ignorable:
                    out.append(char)
            elif char == "*":
                ignorable = True
        elif word:
            curskip = 0
            if word in _RTF_DESTINATIONS:
                ignorable = True
            elif word in _RTF_SPECIALCHARS:
                if not ignorable:
                    out.append(_RTF_SPECIALCHARS[word])
            elif word == "uc":
                ucskip = int(arg) if arg else 1
            elif word == "u":
                c = int(arg) if arg else 0
                if c < 0:
                    c += 0x10000
                if not ignorable:
                    try:
                        out.append(chr(c))
                    except (ValueError, OverflowError):
                        pass
                curskip = ucskip
        elif hexv is not None:
            if curskip > 0:
                curskip -= 1
            elif not ignorable:
                out.append(bytes([int(hexv, 16)]).decode("cp1252", "replace"))
        elif tchar:
            if curskip > 0:
                curskip -= 1
            elif not ignorable:
                out.append(tchar)
    return "".join(out)


# ---------------------------------------------------------------------------
# .doc  (legacy OLE binary — best effort)
# ---------------------------------------------------------------------------

def _doc_text(path: str) -> str:
    """Extract text from a legacy Word .doc, trying external converters first
    and falling back to a crude printable-run scan."""
    for tool in (["antiword", path], ["catdoc", "-w", path]):
        text = _run_converter(tool)
        if text and text.strip():
            return text
    text = _libreoffice_convert(path)
    if text and text.strip():
        return text
    # Last resort: pull readable runs straight out of the binary.  Formatting
    # is lost, but the citations (ASCII) survive, which is what matters here.
    with open(path, "rb") as fh:
        data = fh.read()
    runs = _printable_runs(data)
    if not runs.strip():
        raise ValueError(
            "Could not read this .doc.  Install 'antiword' or LibreOffice, or "
            "re-save the brief as .docx, .rtf or .pdf."
        )
    return runs


def _run_converter(cmd: list[str]) -> str:
    try:
        proc = subprocess.run(
            cmd, capture_output=True, timeout=45, check=False,
        )
    except (FileNotFoundError, OSError, subprocess.SubprocessError):
        return ""
    if proc.returncode != 0:
        return ""
    return proc.stdout.decode("utf-8", "replace")


def _libreoffice_convert(path: str) -> str:
    import shutil
    import tempfile

    soffice = shutil.which("soffice") or shutil.which("libreoffice")
    if not soffice:
        return ""
    with tempfile.TemporaryDirectory() as outdir:
        try:
            proc = subprocess.run(
                [soffice, "--headless", "--convert-to", "txt:Text",
                 "--outdir", outdir, path],
                capture_output=True, timeout=90, check=False,
            )
        except (OSError, subprocess.SubprocessError):
            return ""
        if proc.returncode != 0:
            return ""
        stem = os.path.splitext(os.path.basename(path))[0]
        txt_path = os.path.join(outdir, stem + ".txt")
        if not os.path.exists(txt_path):
            return ""
        with open(txt_path, "rb") as fh:
            return fh.read().decode("utf-8", "replace")


def _printable_runs(data: bytes, min_len: int = 4) -> str:
    """Recover readable text from a binary .doc: take both the cp1252 byte
    stream and the UTF-16LE stream, keep runs of printable characters, and
    return whichever yields more text."""
    candidates = []
    for decoded in (data.decode("cp1252", "ignore"),
                    data.decode("utf-16-le", "ignore")):
        runs = re.findall(r"[ -~ -ɏ‐-‟]{%d,}" % min_len,
                          decoded)
        candidates.append("\n".join(r.strip() for r in runs if r.strip()))
    return max(candidates, key=len) if candidates else ""


# ---------------------------------------------------------------------------
# Offline self-test
# ---------------------------------------------------------------------------

if __name__ == "__main__":  # pragma: no cover - offline smoke test
    import io
    import sys
    import tempfile

    failures = 0

    # --- .pdf text cleanup (no pypdfium2 needed for this part) ---
    cleaned = _clean_pdf_text("The evi-\ndence in 251 F.3d\n612 was clear.\n\n\n\nNext para.")
    if "evidence" not in cleaned:
        print("PDF de-hyphenation FAIL:", repr(cleaned)); failures += 1
    if "251 F.3d\n612" not in cleaned:
        print("PDF line break not preserved:", repr(cleaned)); failures += 1
    if "\n\n\n" in cleaned:
        print("PDF blank-line collapse FAIL:", repr(cleaned)); failures += 1

    # --- .rtf ---
    rtf = (
        r"{\rtf1\ansi\deff0 {\fonttbl{\f0 Times;}}"
        r"The Court cited {\i Roe v. Wade}, 410 U.S. 113 (1973).\par "
        r"See 42 U.S.C. \'a7 1983.\par}"
    )
    rtf_out = rtf_to_text(rtf)
    if "Roe v. Wade" not in rtf_out or "410 U.S. 113" not in rtf_out:
        print("RTF FAIL:", repr(rtf_out)); failures += 1
    if "§ 1983" not in rtf_out and "1983" not in rtf_out:
        print("RTF section-sign FAIL:", repr(rtf_out)); failures += 1
    # The fonttbl destination must not leak into the body.
    if "Times" in rtf_out:
        print("RTF leaked fonttbl:", repr(rtf_out)); failures += 1

    # --- .docx (built in-memory) ---
    doc_xml = (
        '<?xml version="1.0"?>'
        '<w:document xmlns:w="http://schemas.openxmlformats.org/'
        'wordprocessingml/2006/main"><w:body>'
        '<w:p><w:r><w:t>The defendant relied on </w:t></w:r>'
        '<w:r><w:t xml:space="preserve">29 C.F.R. </w:t></w:r>'
        '<w:r><w:t>&#167; 1614.105.</w:t></w:r></w:p>'
        '<w:p><w:r><w:t>See Fed. R. Civ. P. 56.</w:t></w:r></w:p>'
        '</w:body></w:document>'
    )
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("word/document.xml", doc_xml)
    with tempfile.NamedTemporaryFile(suffix=".docx", delete=False) as tf:
        tf.write(buf.getvalue())
        docx_path = tf.name
    try:
        docx_out = extract_text(docx_path)
    finally:
        os.unlink(docx_path)
    if "29 C.F.R. § 1614.105" not in docx_out:
        print("DOCX FAIL:", repr(docx_out)); failures += 1
    if "Fed. R. Civ. P. 56" not in docx_out:
        print("DOCX paragraph break FAIL:", repr(docx_out)); failures += 1

    # --- .doc printable-run fallback ---
    blob = (b"\x00\x01\x02" + "Cited 410 U.S. 113 today.".encode("cp1252")
            + b"\x00\x00\xff")
    runs = _printable_runs(blob)
    if "410 U.S. 113" not in runs:
        print("DOC fallback FAIL:", repr(runs)); failures += 1

    if failures:
        print(f"\n{failures} check(s) failed")
        sys.exit(1)
    print("OK: brief_reader self-test passed")
