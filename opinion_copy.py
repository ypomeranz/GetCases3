"""Copying from an opinion: the passage selected, in the style the Copy menu
is set to, or the case's citation alone."""

from __future__ import annotations

import tkinter as tk
from typing import Callable, Optional

import rtf_output
from app_settings import (
    COPY_MODE_LABELS,
    COPY_MODES,
    DEFAULT_COPY_MODE,
    load_copy_mode,
    load_copy_preview,
    next_copy_mode,
    save_copy_mode,
    save_copy_preview,
)
from opinion_notes import OpinionNotes
from reader_keys import typing_in
from reader_popups import CopyPreview
from rtf_output import (
    QUOTE_CLOSE,
    QUOTE_OPEN,
    flip_quotes,
    flip_rtf_quotes,
    parenthetical_plain,
    parenthetical_rtf,
    rtf_escape,
)

#: What the status line adds to "Copied selection as formatted text".
_SAID = {"plain": ".", "cite": "; citation appended.",
         "quote": "; quoted with citation.",
         "parenthetical": "; copied as a parenthetical quote."}


def quoted(rtf: str, plain: str, cite_rtf: str,
           cite_plain: str) -> tuple[str, str]:
    """A passage as a brief quotes it: its own quotation marks drop a level,
    the whole goes inside double ones, and the citation follows the closing
    one after a space."""
    plain = QUOTE_OPEN + flip_quotes(plain) + QUOTE_CLOSE
    if cite_plain:
        plain += " " + cite_plain
    # Flipped first, so the marks added here are not themselves demoted.  The
    # closing one and the citation belong to the passage's last paragraph:
    # they go before the break the passage ends on.
    rtf, tail = flip_rtf_quotes(rtf), "\\par\n"
    if rtf.endswith(tail):
        rtf = rtf[:-len(tail)]
    else:
        tail = ""
    return (rtf_escape(QUOTE_OPEN) + rtf + rtf_escape(QUOTE_CLOSE) + cite_rtf
            + tail, plain)


class OpinionCopier:
    """Copying for the window *win*, which says on its line *status* what was
    copied.

    ``cite(passage, **wording)`` answers the citation for a passage, given as
    where it starts and ends, or for the text on screen as a whole (None);
    ``cite_case(for_text)`` the case's own, or its form for a textual
    sentence.  Both answer it as (plain, RTF), and take the *wording* of
    case_citation.case_citation.

    The menus that set the style are built before the window has any text to
    copy from: see :meth:`copy_from`."""

    def __init__(self, win: tk.Misc, status: tk.Variable, cite: Callable,
                 cite_case: Callable) -> None:
        self._win = win
        self._status = status
        self._cite = cite
        self._cite_case = cite_case
        #: The copy style, one of ``app_settings.COPY_MODES``, as the last
        #: session left it.
        self.mode = tk.StringVar(master=win, value=load_copy_mode())
        #: Whether each copy shows for a moment what it put on the clipboard.
        self.preview_on = tk.BooleanVar(master=win, value=load_copy_preview())

    def copy_from(self, text: tk.Text, notes: OpinionNotes,
                  face: Callable) -> None:
        """Copy from *text*, whose footnotes are *notes*.  ``face()`` answers
        the family and size of its type."""
        self._text = text
        self._notes = notes
        self._preview = CopyPreview(text, self.preview_on, face)

    # -- the style ------------------------------------------------------------

    def _mode(self) -> str:
        mode = self.mode.get()
        return mode if mode in COPY_MODES else DEFAULT_COPY_MODE

    def mode_chosen(self) -> None:
        """A style was picked in the Copy menu: remember it, and copy that
        way at once if anything is selected — the reader chose it in order to
        use it."""
        save_copy_mode(self._mode())
        if self._selection() is not None:
            self.copy()

    def next_mode(self, _event=None):
        """The bare "x" key: go on to the next style, and name it for a
        moment."""
        if typing_in(self._win):
            return None
        mode = next_copy_mode(self._mode())
        self.mode.set(mode)
        save_copy_mode(mode)
        before = self._status.get()
        said = f"Copy mode: {dict(COPY_MODE_LABELS).get(mode, mode)}"
        self._status.set(said)

        def restore() -> None:
            try:
                if self._status.get() == said:
                    self._status.set(before)
            except tk.TclError:
                pass

        self._win.after(1800, restore)
        return "break"

    def preview_toggled(self) -> None:
        """The Copy menu's preview checkbutton was used."""
        save_copy_preview(self.preview_on.get())
        if not self.preview_on.get():
            self.hide_preview()

    def hide_preview(self) -> None:
        self._preview.hide()

    # -- copying --------------------------------------------------------------

    def _selection(self) -> Optional[tuple[str, str]]:
        try:
            return (self._text.index("sel.first"),
                    self._text.index("sel.last"))
        except tk.TclError:
            return None

    def copy(self) -> None:
        """Copy the selection, or the whole text: by itself, with its citation
        under it, as a quotation ready for a brief, or as a parenthetical
        quoting it."""
        passage = self._selection()
        start, end = passage or ("1.0", "end-1c")
        mode = self._mode()
        left_out: set[str] = set()
        omissions: tuple[str, ...] = ()
        if mode != "plain":
            if passage:
                # Footnote markers go, and the citation says so.
                left_out, notes = self._notes.left_out(start, end)
                if notes:
                    omissions = ("footnote omitted" if notes == 1
                                 else "footnotes omitted",)
            # The citation has the pages: star pages in the passage would say
            # them twice, and interrupt it.
            left_out.add("pagenum")
        body = rtf_output.dump_to_rtf(
            self._text, start, end, fn_links=self._notes.links(),
            omit_tags=left_out)
        plain = rtf_output.plain_without_layout_chars(
            self._text, start, end, omit_tags=left_out).strip()

        if mode == "cite":
            cite, cite_rtf = self._cite(passage, omissions=omissions)
            body += cite_rtf
            if cite:
                plain += f"\n\n{cite}\n"
        elif mode == "quote":
            cite, cite_rtf = self._cite(passage, omissions=omissions,
                                        inline=True)
            body, plain = quoted(body, plain, cite_rtf, cite)
        elif mode == "parenthetical":
            # The quotation is the citation's explanatory parenthetical, and
            # a note on the quotation nests inside it rather than following
            # the case (Bluebook rule 1.5(b)).
            plain, cite_rtf = self._cite(
                passage, inline=True,
                explanatory=(parenthetical_plain(plain, omissions),
                             parenthetical_rtf(body, omissions)))
            body = _by_itself(cite_rtf)
        rtf = rtf_output.rtf_document(body)
        how = self._to_clipboard(rtf, plain,
                                 dict(COPY_MODE_LABELS).get(mode, "Copied"))
        what = "selection" if passage else "full text"
        self._status.set(f"Copied {what} as {how}{_SAID[mode]}")

    def copy_citation(self, for_text: bool = False) -> None:
        """Copy the case's citation alone, whatever is selected — or, *for
        text*, as a textual sentence sets it: hardly abbreviated, and with no
        period, since the sentence goes on (rule 10.2.1(c))."""
        plain, cite_rtf = self._cite_case(for_text)
        if not plain:
            self._status.set("No case citation is available to copy.")
            return
        how = self._to_clipboard(
            rtf_output.rtf_document("\\pard\\sa120 " + _by_itself(cite_rtf)),
            plain, "Case citation for text" if for_text else "Case citation")
        self._status.set("Copied the case citation"
                         f"{' for use in text' if for_text else ''} as {how}.")

    def _to_clipboard(self, rtf: str, plain: str, label: str) -> str:
        """Put it on the clipboard and preview it, headed *label*; answers
        how it went there."""
        how = rtf_output.copy_rich_clipboard(self._win, rtf, plain)
        if not how.startswith("formatted"):
            # The formatting the preview shows would not survive the paste.
            label += " · plain text only"
        self._preview.show(rtf, label)
        return how


def _by_itself(cite_rtf: str) -> str:
    """A citation worded to run on from a quotation, as a paragraph."""
    return (cite_rtf[1:] if cite_rtf.startswith(" ") else cite_rtf) + "\\par\n"
