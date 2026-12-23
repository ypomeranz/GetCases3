"""Opinion and statute text as RTF, for a copy or a saved document.

The text is taken from a reader window's Tk Text widget with its tags, or
from an opinion's parsed blocks.  The quotation marks of a passage copied as
a quote are changed here, and the preview of a copy is read back from the RTF
that was copied.
"""

from __future__ import annotations

import os
import re
import subprocess
import sys
from typing import TYPE_CHECKING, Optional

from bluebook_parentheticals import join_parentheticals

if TYPE_CHECKING:
    import tkinter as tk


# Quotation marks, for the "copy as quote" style.  Text going inside a fresh
# pair of double quotes has to have its own quotes demoted a level: the doubles
# it contains become singles and the singles become doubles, so the nesting
# reads correctly in the brief it is pasted into.
QUOTE_OPEN = "\u201c"      # “
QUOTE_CLOSE = "\u201d"     # ”
SQUOTE_OPEN = "\u2018"     # ‘
SQUOTE_CLOSE = "\u2019"    # ’


class QuoteFlipper:
    """Swaps single and double quotation marks, one character at a time.

    Stateful because of ``’``, which is both a closing single quote and an
    apostrophe.  It is only flipped while a ``‘`` has a quotation open, so
    "the Government’s brief" and "Ass’n" come through untouched while a genuine
    nested ‘quotation’ is promoted.  Fed characters in reading order — the same
    instance walks the plain text and the RTF, which is why it is a class and
    not a function.
    """

    def __init__(self) -> None:
        self._single_open = False

    def flip(self, ch: str) -> str:
        if ch == SQUOTE_OPEN:
            self._single_open = True
            return QUOTE_OPEN
        if ch == SQUOTE_CLOSE:
            if not self._single_open:
                return ch  # an apostrophe, not the end of a quotation
            self._single_open = False
            return QUOTE_CLOSE
        if ch == QUOTE_OPEN:
            return SQUOTE_OPEN
        if ch == QUOTE_CLOSE:
            return SQUOTE_CLOSE
        if ch == '"':
            return "'"
        return ch


def flip_quotes(text: str) -> str:
    """Demote the quotation marks in *text* by one level (see QuoteFlipper)."""
    flipper = QuoteFlipper()
    return "".join(flipper.flip(ch) for ch in text)


# A quotation mark in an RTF body: either a literal ASCII one or the ``\uNNNN?``
# escape rtf_escape writes for anything above ASCII.
RTF_QUOTE_TOKEN_RE = re.compile(r"\\u(-?\d+)\?|\"")


def flip_rtf_quotes(rtf: str) -> str:
    """:func:`flip_quotes` over an RTF fragment, leaving its markup alone.

    The rich copy is the one that matters for a brief, so the flip has to reach
    the escaped characters too.  Non-quote escapes pass through the flipper
    unchanged, and control words never match the token pattern.
    """
    flipper = QuoteFlipper()

    def replace(m: "re.Match") -> str:
        if m.group(1) is None:
            return rtf_escape(flipper.flip(m.group(0)))
        cp = int(m.group(1))
        return rtf_escape(flipper.flip(chr(cp + 65536 if cp < 0 else cp)))

    return RTF_QUOTE_TOKEN_RE.sub(replace, rtf)


def parenthetical_plain(passage: str, notes: tuple[str, ...] = ()) -> str:
    """What a parenthetical quoting *passage* holds: ``“passage”``, its own
    quotation marks flipped.  *notes* about the quotation ("footnote
    omitted") nest inside, after the closing quote, in Bluebook rule 1.5(b)
    order — ``“passage” (footnote omitted)`` — since they describe it, not
    the case."""
    quoted = QUOTE_OPEN + flip_quotes(passage or "") + QUOTE_CLOSE
    return quoted + join_parentheticals(notes)


def parenthetical_rtf(passage: str, notes: tuple[str, ...] = ()) -> str:
    """RTF counterpart of :func:`parenthetical_plain`, for the paragraph
    fragment ``dump_to_rtf`` returns; the result runs on inside the
    citation (``_bluebook_citation``'s ``explanatory``)."""
    body = flip_rtf_quotes(passage or "")
    tail = "\\par\n"
    if body.endswith(tail):
        body = body[:-len(tail)]
    return (rtf_escape(QUOTE_OPEN) + body + rtf_escape(QUOTE_CLOSE)
            + rtf_escape(join_parentheticals(notes)))


def rtf_escape(s: str) -> str:
    out: list[str] = []
    for ch in s:
        if ch in "\\{}":
            out.append("\\" + ch)
        elif ch == "\n":
            out.append("\\line ")
        elif ch == "\t":
            out.append("\\tab ")
        elif ch == "\u00a0":
            out.append("\\~")   # a non-breaking space, as in "§ 1983"
        elif ord(ch) < 128:
            out.append(ch)
        else:
            cp = ord(ch)
            if cp > 32767:  # RTF \u takes a signed 16-bit value
                cp -= 65536
            out.append(f"\\u{cp}?")
    return "".join(out)


# Color table: 1 = star-pagination marker (purple), 2 = dissent (dark red),
# 3 = concurrence (dark green), 4 = unclassified separate opinion (slate).
# Citation links stay black in copied and
# exported text; the blue is only an on-screen affordance.  The dissent/
# concurrence colors are used only on the running heading of a section in the
# RTF export — opinion body text is always black.
RTF_HEADER = (
    "{\\rtf1\\ansi\\deff0"
    "{\\fonttbl{\\f0\\froman Times New Roman;}}"
    "{\\colortbl ;\\red142\\green68\\blue173;"
    "\\red163\\green21\\blue21;\\red26\\green122\\blue60;"
    "\\red89\\green99\\blue111;}"
    "\\f0\\fs22\n"
)


def rtf_document(
    body: str, two_columns: bool = False, page_footer: bool = False
) -> str:
    sect = "\\sectd\\sbknone\\cols2\\colsx432\n" if two_columns else ""
    footer = "{\\footer\\pard\\qc\\fs18\\chpgn\\par}\n" if page_footer else ""
    return RTF_HEADER + sect + footer + body + "}"


def styled_run_rtf(seg: str, active: set[str], part_colors: bool = False) -> str:
    codes: list[str] = []
    for t in active:
        if t.startswith("fnt_") and len(t) == 8:
            italic, bold, small, sup = (c == "1" for c in t[4:])
            if italic:
                codes.append("\\i")
            if bold:
                codes.append("\\b")
            if small:
                codes.append("\\fs18")
            if sup:
                codes.append("\\super\\fs16")
    if "underline" in active:
        codes.append("\\ul")
    if "pagenum" in active:
        codes.append("\\cf1\\b")
    elif part_colors and "part-dissent" in active:
        codes.append("\\cf2")
    elif part_colors and "part-concurrence" in active:
        codes.append("\\cf3")
    elif part_colors and "part-separate" in active:
        codes.append("\\cf4")
    esc = rtf_escape(seg)
    return "{" + "".join(codes) + " " + esc + "}" if codes else esc


def fn_bookmark(side: str, fid: str) -> str:
    """RTF bookmark name for a footnote anchor: the in-text reference
    ("fnref") or the footnote body ("fndef")."""
    safe = re.sub(r"\W+", "_", str(fid))
    return ("FNR_" if side == "fnref" else "FNB_") + safe


def collapse_pagenum_omission_seam(
    value: str, previous_char: str, omitted_pagenum: bool,
) -> str:
    """Remove the right-hand space only when omitting an inline page marker
    would otherwise leave spaces on both sides of the omission.

    This deliberately does not insert spacing where either side lacked it and
    does not collapse across a newline.  CourtListener source text is not as
    consistent as Scholar about surrounding ``*123`` with two spaces.
    """
    if omitted_pagenum and previous_char == " " and value.startswith(" "):
        return value.lstrip(" ")
    return value


def dump_to_rtf(
    txt: tk.Text, start: str, end: str, part_colors: bool = False,
    fn_links: Optional[dict[str, tuple[str, str]]] = None,
    omit_tags: Optional[set[str]] = None,
) -> str:
    """Convert a Tk Text range (with the Scholar window's tags) to an RTF
    body.  `fn_links` maps link-tag names to ("fnref"|"fndef", id);
    matching runs become RTF bookmark/hyperlink pairs so footnote markers
    stay clickable in the exported document.  Text under any tag in
    `omit_tags` is dropped (quote-ready copies omit footnote markers)."""
    fn_links = fn_links or {}
    omit_tags = omit_tags or set()
    out: list[str] = []
    # Seed with tags already open at *start*; dump only reports transitions.
    active: set[str] = set(txt.tag_names(start))
    active.discard("sel")
    par_open = False
    pending_marks: list[str] = []   # bookmarks to emit at the next run
    marks_done: set[str] = set()    # bookmark names must be unique
    omitted_pagenum = False
    previous_char = ""

    def par_prefix() -> str:
        if "center" in active:
            return "\\pard\\qc\\sa120 "
        if "blockquote" in active:
            return "\\pard\\li720\\ri720\\sa120 "
        return "\\pard\\sa120 "

    def queue_mark(tag: str) -> None:
        side, fid = fn_links[tag]
        name = fn_bookmark(side, fid)
        if name not in marks_done:
            marks_done.add(name)
            pending_marks.append(
                "{\\*\\bkmkstart " + name + "}{\\*\\bkmkend " + name + "}"
            )

    def fn_target() -> Optional[str]:
        for t in active:
            if t in fn_links:
                side, fid = fn_links[t]
                # a reference links to the body and vice versa
                return fn_bookmark("fndef" if side == "fnref" else "fnref",
                                    fid)
        return None

    for t in active:
        if t in fn_links:
            queue_mark(t)
    for key, value, _index in txt.dump(start, end, text=True, tag=True):
        if key == "tagon":
            active.add(value)
            if value in fn_links:
                queue_mark(value)
        elif key == "tagoff":
            active.discard(value)
        elif key == "text":
            if "justify-pad" in active:
                continue
            if active & omit_tags:
                if "pagenum" in active and "pagenum" in omit_tags:
                    omitted_pagenum = True
                continue
            value = collapse_pagenum_omission_seam(
                value, previous_char, omitted_pagenum,
            )
            omitted_pagenum = False
            for i, seg in enumerate(value.split("\n")):
                if i and par_open:
                    out.append("\\par\n")
                    par_open = False
                if seg:
                    if not par_open:
                        out.append(par_prefix())
                        par_open = True
                    if pending_marks:
                        out.extend(pending_marks)
                        pending_marks.clear()
                    run = styled_run_rtf(seg, active, part_colors)
                    target = fn_target()
                    if target:
                        run = ("{\\field{\\*\\fldinst{HYPERLINK \\\\l \""
                               + target + "\"}}{\\fldrslt " + run + "}}")
                    out.append(run)
            if value:
                previous_char = value[-1]
    if par_open:
        out.append("\\par\n")
    return "".join(out)


def blocks_rtf_body(blocks) -> str:
    """An RTF body built straight from parsed opinion blocks — no Tk widget —
    so the "Download Cited Cases" compiler can export an opinion to RTF off the
    main thread.  Mirrors :func:`dump_to_rtf`'s run handling (the same
    ``styled_run_rtf`` codes for italic/bold/small/super/underline and the purple
    star-pagination markers), producing the same document the reader's
    "Export → RTF" does.  The block list already holds the whole opinion,
    footnotes included, so nothing else need be appended."""
    out: list[str] = []
    for b in blocks:
        spans = getattr(b, "spans", None) or []
        if not spans:
            continue
        kind = getattr(b, "kind", "para")
        if kind == "center":
            prefix = "\\pard\\qc\\sa120 "
        elif kind == "blockquote":
            prefix = "\\pard\\li720\\ri720\\sa120 "
        else:
            prefix = "\\pard\\sa120 "
        runs: list[str] = []
        for s in spans:
            text = getattr(s, "text", "") or ""
            if not text:
                continue
            active = {
                "fnt_"
                + ("1" if getattr(s, "italic", False) else "0")
                + ("1" if getattr(s, "bold", False) else "0")
                + ("1" if getattr(s, "small", False) else "0")
                + ("1" if getattr(s, "sup", False) else "0")
            }
            if getattr(s, "underline", False):
                active.add("underline")
            if getattr(s, "pagenum", False):
                active.add("pagenum")
            runs.append(styled_run_rtf(text, active))
        joined = "".join(runs)
        if not joined.strip():
            continue
        out.append(prefix + joined + "\\par\n")
    return "".join(out)


def opinion_rtf_from_blocks(blocks, citation_line: str = "") -> str:
    """A complete two-column RTF document for an opinion, from parsed blocks.

    When *citation_line* (the Bluebook citation) is given it becomes a centered
    running head on every page — matching the reader's RTF export — over a
    page-number footer.  Used by the brief-authority compiler, which has no live
    reader window to dump from."""
    body = blocks_rtf_body(blocks)
    if citation_line:
        header = ("{\\header\\pard\\qc\\fs18\\i "
                  + rtf_escape(citation_line.rstrip(".")) + "\\par}\n")
        return (RTF_HEADER + "\\sectd\\sbknone\\cols2\\colsx432\n"
                + header + "{\\footer\\pard\\qc\\fs18\\chpgn\\par}\n"
                + body + "}")
    return rtf_document(body, two_columns=True, page_footer=True)


def plain_without_layout_chars(
    txt: tk.Text, start: str, end: str,
    omit_tags: Optional[set[str]] = None,
) -> str:
    """Text content without temporary on-screen justification fragments.
    Text under any tag in `omit_tags` is dropped too (omitted footnote
    markers in quote-ready copies)."""
    out: list[str] = []
    omit_tags = omit_tags or set()
    active: set[str] = set(txt.tag_names(start))
    omitted_pagenum = False
    previous_char = ""
    for key, value, _index in txt.dump(start, end, text=True, tag=True):
        if key == "tagon":
            active.add(value)
        elif key == "tagoff":
            active.discard(value)
        elif key == "text" and "justify-pad" not in active:
            if active & omit_tags:
                if "pagenum" in active and "pagenum" in omit_tags:
                    omitted_pagenum = True
                continue
            value = collapse_pagenum_omission_seam(
                value, previous_char, omitted_pagenum,
            )
            omitted_pagenum = False
            out.append(value)
            if value:
                previous_char = value[-1]
    return "".join(out)


# ---------------------------------------------------------------------------
# Copy preview — reading the clipboard's own RTF back into styled runs
# ---------------------------------------------------------------------------
# The preview has to show what was *copied*, not what was on screen: the two
# differ wherever a copy style acts (a quotation's flipped quote marks, an
# appended citation, omitted footnote markers and page numbers).  Reading the
# finished RTF back is what keeps them from drifting — the preview is built
# from the same bytes the clipboard receives, so a change to the copy path
# shows up in the preview without anything here being taught about it.

# Groups holding machinery rather than visible text.  ``\*`` marks an
# ignorable destination in general; these are the named ones this app writes.
RTF_SKIPPED_DESTINATIONS = frozenset({
    "fonttbl", "colortbl", "stylesheet", "info", "header", "footer",
    "fldinst", "bkmkstart", "bkmkend",
})

# A control word (with its optional numeric argument and the single space that
# delimits it) or a control symbol.
RTF_CONTROL_RE = re.compile(r"\\(?:([a-zA-Z]+)(-?\d+)? ?|(.))", re.DOTALL)

# Visible characters kept before and after the elision in a long preview.  The
# tail matters as much as the head: the citation this feature exists to check
# is appended at the very end of the copy.
PREVIEW_HEAD_CHARS = 320
PREVIEW_TAIL_CHARS = 260


def rtf_preview_runs(rtf: str) -> "list[tuple[str, frozenset]]":
    """An RTF document this app produced, read back as ``(text, styles)`` runs.

    A reader for the subset :func:`rtf_document`, :func:`dump_to_rtf` and
    :func:`styled_run_rtf` write — character formatting, paragraph shape, the
    escapes, and the bookmark/hyperlink groups wrapped around footnote markers
    — not a general RTF parser.  Control words it does not know are dropped
    rather than shown, so an unrecognised one cannot leak into the preview as
    literal text.

    Styles are the names the preview renders: ``italic``, ``bold``,
    ``underline``, ``small``, ``super``, ``center``, ``indent``, ``pagenum``.
    """
    runs: list[tuple[str, frozenset]] = []
    buf: list[str] = []
    state = {"italic": False, "bold": False, "underline": False,
             "small": False, "super": False, "color": 0,
             "center": False, "indent": False}
    stack: list[dict] = []
    skip_depth: "Optional[int]" = None
    depth = 0

    def styles() -> frozenset:
        out = {k for k in ("italic", "bold", "underline", "super",
                           "center", "indent") if state[k]}
        if state["small"] and not state["super"]:
            out.add("small")   # \super already carries its own smaller size
        if state["color"] == 1:
            out.add("pagenum")
        return frozenset(out)

    def flush() -> None:
        if buf:
            runs.append(("".join(buf), styles()))
            buf.clear()

    def emit(text: str) -> None:
        if skip_depth is None and text:
            buf.append(text)

    def setst(key: str, value) -> None:
        if state[key] != value:
            flush()          # the run so far still belongs to the old style
            state[key] = value

    i, n = 0, len(rtf)
    while i < n:
        ch = rtf[i]
        if ch == "{":
            flush()
            stack.append(dict(state))
            depth += 1
            i += 1
            continue
        if ch == "}":
            flush()
            if skip_depth is not None and depth <= skip_depth:
                skip_depth = None
            if stack:
                state = stack.pop()
            depth -= 1
            i += 1
            continue
        if ch != "\\":
            j = i
            while j < n and rtf[j] not in "\\{}":
                j += 1
            # A raw newline in the source is RTF's ignorable whitespace, not
            # content; the breaks the reader should see arrive as \par.
            emit(rtf[i:j].replace("\r", "").replace("\n", ""))
            i = j
            continue

        m = RTF_CONTROL_RE.match(rtf, i)
        if not m:
            i += 1
            continue
        word, arg, symbol = m.group(1), m.group(2), m.group(3)
        i = m.end()

        if symbol is not None:
            if symbol in "\\{}":
                emit(symbol)
            elif symbol == "~":
                emit("\u00a0")
            elif symbol == "-":
                pass             # optional hyphen: invisible unless it breaks
            elif symbol == "'":
                pair, i = rtf[i:i + 2], i + 2
                try:
                    emit(bytes.fromhex(pair).decode("cp1252"))
                except (ValueError, UnicodeDecodeError):
                    pass
            elif symbol == "*" and skip_depth is None:
                skip_depth = depth
            continue

        if word in RTF_SKIPPED_DESTINATIONS:
            if skip_depth is None:
                skip_depth = depth
            continue
        if skip_depth is not None:
            continue

        value = int(arg) if arg is not None else None
        if word in ("par", "line"):
            flush()
            runs.append(("\n", styles()))
        elif word == "tab":
            emit("\t")
        elif word == "u" and value is not None:
            emit(chr(value if value >= 0 else value + 65536))
            # \uN is followed by the fallback character it replaces.
            if i < n and rtf[i] not in "\\{}":
                i += 1
        elif word == "pard":
            setst("center", False)
            setst("indent", False)
        elif word == "qc":
            setst("center", True)
        elif word == "li":
            setst("indent", bool(value))
        elif word == "i":
            setst("italic", value != 0)
        elif word == "b":
            setst("bold", value != 0)
        elif word == "ul":
            setst("underline", value != 0)
        elif word == "ulnone":
            setst("underline", False)
        elif word == "super":
            setst("super", True)
        elif word in ("nosupersub", "sub"):
            setst("super", False)
        elif word == "fs":
            setst("small", value is not None and value < 22)
        elif word == "cf":
            setst("color", value or 0)
    flush()

    # Merge neighbours sharing a style, then drop the blank lines the document
    # opens and closes on — the preview is a fragment, not a page.
    merged: list[tuple[str, frozenset]] = []
    for text, style in runs:
        if merged and merged[-1][1] == style:
            merged[-1] = (merged[-1][0] + text, style)
        else:
            merged.append((text, style))
    while merged and not merged[0][0].strip():
        merged.pop(0)
    while merged and not merged[-1][0].strip():
        merged.pop()
    if merged:
        merged[0] = (merged[0][0].lstrip("\n"), merged[0][1])
        merged[-1] = (merged[-1][0].rstrip("\n"), merged[-1][1])
    return [(t, s) for t, s in merged if t]


def elide_preview_runs(
    runs: "list[tuple[str, frozenset]]",
    head: int = PREVIEW_HEAD_CHARS,
    tail: int = PREVIEW_TAIL_CHARS,
) -> "tuple[list, list, bool]":
    """Split *runs* into a head and a tail with the middle left out.

    Returns ``(head_runs, tail_runs, elided)``.  Both ends are kept because
    both ends are what a reader checks: the opening of the passage, and the
    citation the copy appends after it.  A short copy comes back whole, with
    an empty tail.
    """
    total = sum(len(t) for t, _ in runs)
    if total <= head + tail:
        return runs, [], False

    def take(source, budget):
        out, used = [], 0
        for text, style in source:
            if used + len(text) <= budget:
                out.append((text, style))
                used += len(text)
                continue
            room = budget - used
            if room > 0:
                out.append((text[:room], style))
            break
        return out

    head_runs = take(runs, head)
    tail_runs = [(t[::-1], s) for t, s in
                 take([(t[::-1], s) for t, s in reversed(runs)], tail)][::-1]
    return head_runs, tail_runs, True


def dump_statute_rtf(txt: tk.Text, start: str, end: str) -> str:
    """Convert a statute / rule / constitution window's Text range to an RTF
    body, mapping the ``_StatuteWindow`` tag set — section headings, bold
    enumerators, indent levels, source credits and notes — to RTF.  Mirrors
    :func:`dump_to_rtf` but for that window's tags (the Scholar tags it knows
    don't appear here, so the two need separate dumpers)."""
    out: list[str] = []
    active: set[str] = set(txt.tag_names(start))
    active.discard("sel")
    par_open = False

    def indent_level() -> int:
        for i in range(6, -1, -1):
            if f"ind{i}" in active:
                return i
        return 0

    def par_prefix() -> str:
        parts = ["\\pard"]
        li = indent_level() * 360  # ~0.25" per nesting level
        if li:
            parts.append(f"\\li{li}")
        if "sechead" in active:
            parts.append("\\sb120\\sa120")
        elif "credit" in active or "notehead" in active:
            parts.append("\\sb120\\sa60")
        else:
            parts.append("\\sa120")
        for tag in active:
            # A table's columns, at the stops they have on screen: a pixel
            # is 15 twips at Tk's 96 per inch.
            if tag.startswith("table-"):
                parts.extend(
                    f"\\tx{int(str(stop)) * 15}" for stop
                    in txt.tk.splitlist(txt.tag_cget(tag, "tabs")))
        return "".join(parts) + " "

    def run_to_rtf(seg: str) -> str:
        codes: list[str] = []
        if "sechead" in active:
            codes.append("\\b\\fs28")
        elif active & {"headline", "notehead", "enum", "tablehead",
                       "notetablehead"}:
            codes.append("\\b")
        if "credit" in active or "notebody" in active:
            codes.append("\\fs18")
        # "§ 1983" held together, as an opinion's text holds it.
        from google_scholar import bind_signs_to_numbers
        esc = rtf_escape(bind_signs_to_numbers(seg))
        return "{" + "".join(codes) + " " + esc + "}" if codes else esc

    for key, value, _index in txt.dump(start, end, text=True, tag=True):
        if key == "tagon":
            active.add(value)
        elif key == "tagoff":
            active.discard(value)
        elif key == "text":
            for i, seg in enumerate(value.split("\n")):
                if i and par_open:
                    out.append("\\par\n")
                    par_open = False
                if seg:
                    if not par_open:
                        out.append(par_prefix())
                        par_open = True
                    out.append(run_to_rtf(seg))
    if par_open:
        out.append("\\par\n")
    return "".join(out)


def copy_rich_clipboard(widget: tk.Misc, rtf: str, plain: str) -> str:
    """
    Put *rtf* on the system clipboard (with *plain* as fallback where the
    platform allows both).  Returns a short description of what was copied.
    """
    rtf_bytes = rtf.encode("ascii", "replace")
    if sys.platform == "win32":
        try:
            import ctypes
            from ctypes import wintypes

            user32 = ctypes.windll.user32
            kernel32 = ctypes.windll.kernel32
            kernel32.GlobalAlloc.restype = ctypes.c_void_p
            kernel32.GlobalAlloc.argtypes = [wintypes.UINT, ctypes.c_size_t]
            kernel32.GlobalLock.restype = ctypes.c_void_p
            kernel32.GlobalLock.argtypes = [ctypes.c_void_p]
            kernel32.GlobalUnlock.argtypes = [ctypes.c_void_p]
            user32.OpenClipboard.argtypes = [ctypes.c_void_p]
            user32.SetClipboardData.restype = ctypes.c_void_p
            user32.SetClipboardData.argtypes = [wintypes.UINT, ctypes.c_void_p]

            CF_UNICODETEXT = 13
            GMEM_MOVEABLE = 0x0002
            cf_rtf = user32.RegisterClipboardFormatW("Rich Text Format")

            def set_data(fmt: int, data: bytes) -> None:
                handle = kernel32.GlobalAlloc(GMEM_MOVEABLE, len(data))
                ptr = kernel32.GlobalLock(handle)
                ctypes.memmove(ptr, data, len(data))
                kernel32.GlobalUnlock(handle)
                user32.SetClipboardData(fmt, handle)

            if not user32.OpenClipboard(None):
                raise OSError("OpenClipboard failed")
            try:
                user32.EmptyClipboard()
                set_data(cf_rtf, rtf_bytes + b"\x00")
                set_data(CF_UNICODETEXT, plain.encode("utf-16-le") + b"\x00\x00")
            finally:
                user32.CloseClipboard()
            return "formatted text (RTF)"
        except Exception as exc:
            print(f"[copy] Windows RTF clipboard failed: {exc}")
    elif sys.platform == "darwin":
        try:
            subprocess.run(
                ["pbcopy", "-Prefer", "rtf"], input=rtf_bytes, check=True, timeout=10
            )
            return "formatted text (RTF)"
        except Exception as exc:
            print(f"[copy] pbcopy RTF failed: {exc}")
    else:
        candidates = []
        if os.environ.get("WAYLAND_DISPLAY"):
            candidates.append(["wl-copy", "--type", "text/rtf"])
        candidates.append(["xclip", "-selection", "clipboard", "-t", "text/rtf"])
        for cmd in candidates:
            try:
                subprocess.run(cmd, input=rtf_bytes, check=True, timeout=10)
                return "formatted text (RTF)"
            except Exception as exc:
                print(f"[copy] {cmd[0]} RTF failed: {exc}")
    widget.clipboard_clear()
    widget.clipboard_append(plain)
    return "plain text (no RTF clipboard tool available)"
