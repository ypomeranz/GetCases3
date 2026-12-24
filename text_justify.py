"""Setting an opinion's text flush to both margins.

Tk's Text widget sets text left, right or centred, but not justified.
:class:`Justifier` does it by padding each wrapped line with spaces, after
splitting the next line's first word where that brings the line closer to the
margin.  What it adds is tagged, so it can be taken out again before the text
is reflowed, copied or searched.
"""

from __future__ import annotations

import re
import tkinter as tk
from typing import Callable, Optional

PAD_TAG = "justify-pad"         # what is added to a line
HIDE_TAG = "justify-hide"       # what is hidden of a word split across two

_HARD_BREAK_EXTRA_SPACES = 4
# Characters to read past a display line when the next word is all that is
# wanted.  The longest word in the U.S. Reports is well under this.
_LOOKAHEAD = 80
_HYPHEN_MIN_WORD = 7
_HYPHEN_MIN_PREFIX = 2
_HYPHEN_MIN_SUFFIX = 3
_HYPHEN_SAFETY_PX = 3
_VOWELS = frozenset("aeiouy")


def hyphen_points(word: str) -> list[int]:
    """Conservative English-ish syllable break candidates for layout only."""
    if (len(word) < _HYPHEN_MIN_WORD
            or not word.isascii()
            or not word.isalpha()
            or not any(c.islower() for c in word)):
        return []

    lower = word.lower()
    vowel_groups: list[tuple[int, int]] = []
    i, n = 0, len(lower)
    while i < n:
        if lower[i] not in _VOWELS:
            i += 1
            continue
        start = i
        while i < n and lower[i] in _VOWELS:
            i += 1
        vowel_groups.append((start, i))

    onsets = {
        "bl", "br", "ch", "cl", "cr", "dr", "fl", "fr", "gh", "gl",
        "gr", "ph", "pl", "pr", "qu", "sc", "sh", "sk", "sl", "sm",
        "sn", "sp", "st", "str", "sw", "th", "tr", "tw", "wh", "wr",
    }
    points: list[int] = []
    for (_v_start, v_end), (next_v_start, _next_v_end) in zip(
            vowel_groups, vowel_groups[1:]):
        cluster = lower[v_end:next_v_start]
        if not cluster:
            continue
        if len(cluster) == 1:
            next_piece = lower[v_end:]
            if next_piece.startswith((
                    "ci", "gi", "si", "ti", "tu", "cial", "sion",
                    "tial", "tian", "tion", "tious", "tive", "tory",
                    "ture")):
                candidates = (v_end,)
            else:
                candidates = (next_v_start,)
        else:
            point = v_end + 1
            for off in range(1, len(cluster)):
                if cluster[off:] in onsets:
                    point = v_end + off
                    break
            candidates = (point,)
        for point in candidates:
            if (_HYPHEN_MIN_PREFIX <= point
                    and n - point >= _HYPHEN_MIN_SUFFIX):
                points.append(point)
    return sorted(set(points))


def padding_in(txt, mark: str, upto: int) -> list:
    """The justification's padding in the block beginning at *mark*, as
    far as the block's own *upto*-th character: ``(where it stands,
    counted in the block's own characters; how long; spaces alone?)``
    for each run of it — what lies between the block's characters and
    where they now are on screen (see Justifier)."""
    pads: list = []
    shift = 0
    cur = mark
    while True:
        hit = txt.tag_nextrange(PAD_TAG, cur)
        if not hit:
            break
        p0, p1 = str(hit[0]), str(hit[1])
        stands = int(txt.tk.call(txt._w, "count", "-chars", mark, p0)) - shift
        if stands > upto:
            break
        length = int(txt.tk.call(txt._w, "count", "-chars", p0, p1))
        pads.append((stands, length, not txt.get(p0, p1).strip(" ")))
        shift += length
        cur = p1
    return pads


class Justifier:
    """Keeps *text*, set in *font*, justified while *enabled* is on.
    ``on_reflow()`` is called whenever its lines may have moved."""

    def __init__(self, text: tk.Text, font, enabled: tk.Variable,
                 on_reflow: Callable[[], None]) -> None:
        self._text = text
        self._font = font
        self._enabled = enabled
        self._on_reflow = on_reflow
        self._pending = False
        self._width: Optional[int] = None       # the text's, last seen
        # The wrap width and type size the lines on screen are padded for.
        self._done_for: Optional[tuple] = None
        text.tag_configure(PAD_TAG)
        text.tag_configure(HIDE_TAG, elide=True)

    def text_replaced(self) -> None:
        """The text is about to be deleted, and the padding with it: the next
        pass must not find the wrap unchanged and skip its work."""
        self._done_for = None

    def text_resized(self) -> None:
        """Justify again if the text's width has moved.

        Tk reports a <Configure> for a re-pack even when nothing about the
        widget's size changed.  Justification depends only on the width, and
        rebuilding it repaints the whole opinion."""
        try:
            width = self._text.winfo_width()
        except tk.TclError:
            width = None
        if width is None or width != self._width:
            self._width = width
            self.schedule()

    def _is_on(self) -> bool:
        try:
            return bool(self._enabled.get())
        except tk.TclError:         # the app is closing
            return False

    def toggled(self) -> None:
        """The reader has turned justification on or off."""
        if self._is_on():
            self.schedule()
        else:
            self.clear()
            self._on_reflow()

    def schedule(self) -> None:
        """Justify opinion text after Tk has recalculated display lines.

        Tk's Text widget supports left, right, and centered paragraphs, but not
        newspaper-style full justification.  The standard workaround is to add
        small runs of extra spaces to each wrapped display line and then
        rebuild those padding spaces whenever the widget is resized.  The
        spaces are tagged so they can be removed before each recalculation.
        """
        if self._pending:
            return
        if not self._is_on():
            self.clear()
            return
        self._pending = True

        def run() -> None:
            self._pending = False
            self._justify()
            self._on_reflow()

        try:
            self._text.after_idle(run)
        except tk.TclError:
            self._pending = False

    def clear(self) -> None:
        """Take the padding out, and put split words back together."""
        txt = self._text
        self._done_for = None   # the padding is going: it must be redone
        try:
            old_state = str(txt.cget("state"))
        except tk.TclError:
            return
        try:
            if old_state != "normal":
                txt.config(state="normal")
            ranges = list(txt.tag_ranges(PAD_TAG))
            for start, end in zip(ranges[-2::-2], ranges[-1::-2]):
                txt.delete(start, end)
            txt.tag_remove(HIDE_TAG, "1.0", "end")
        finally:
            try:
                if old_state != "normal":
                    txt.config(state=old_state)
            except tk.TclError:
                pass

    def _line_has_any_tag(self, start: str, end: str,
                          names: tuple[str, ...]) -> bool:
        txt = self._text
        wanted = set(names)
        # One tag_names call per index, not one per name: this runs for every
        # display line of the opinion (twice, counting the hyphenation check).
        if wanted.intersection(txt.tag_names(start)):
            return True
        try:
            before_end = txt.index(f"{end} -1c")
            if (txt.compare(before_end, ">=", start)
                    and wanted.intersection(txt.tag_names(before_end))):
                return True
        except tk.TclError:
            pass
        return any(txt.tag_nextrange(name, start, end) for name in names)

    def _short_lookahead(self, index: str) -> str:
        """The end of a window just wide enough to hold the next word.

        The two places that read forward from a display line want one word,
        but "lineend" is the end of the whole *logical* line — a reporter
        paragraph, thousands of characters — and both run once per display
        line, so asking for the paragraph each time pulls it out of Tk over
        and over."""
        txt = self._text
        line_end = txt.index(f"{index} lineend")
        window = txt.index(f"{index}+{_LOOKAHEAD}c")
        return line_end if txt.compare(window, ">", line_end) else window

    def _hyphenate_next_word(self, line_end: str, used: float, width: int,
                             space_px: int) -> bool:
        """Borrow a syllable-like prefix from the next wrapped word.

        The original prefix is hidden, not deleted; the visible prefix, hyphen,
        and forced line break are tagged as temporary justification characters
        and are removed on the next reflow.
        """
        txt = self._text
        try:
            scan = txt.index("__justify_next")
            line_limit = self._short_lookahead(scan)
        except tk.TclError:
            return False
        following = txt.get(scan, line_limit)
        m = re.match(r"\s*([A-Za-z]{%d,})\b" % _HYPHEN_MIN_WORD,
                     following)
        if not m:
            return False

        word = m.group(1)
        word_start = txt.index(f"{scan}+{m.start(1)}c")
        word_end = txt.index(f"{word_start}+{len(word)}c")
        if self._line_has_any_tag(
                word_start, word_end,
                ("center", "heading", "blockquote", "pagenum", "fnhead")):
            return False

        available = width - used - _HYPHEN_SAFETY_PX
        if available <= space_px:
            return False
        best: Optional[int] = None
        gap_px = space_px if m.start(1) else 0
        for point in hyphen_points(word):
            fragment = word[:point] + "-"
            if gap_px + self._font.measure(fragment) <= available:
                best = point
            else:
                break
        if best is None:
            return False

        fragment = word[:best]
        tags = tuple(
            t for t in txt.tag_names(word_start)
            if t not in ("sel", HIDE_TAG)
        )
        txt.insert(word_start, fragment + "-\n",
                   tags + (PAD_TAG,))
        hidden_start = txt.index(f"{word_start}+{len(fragment) + 2}c")
        hidden_end = txt.index(f"{hidden_start}+{best}c")
        txt.tag_add(HIDE_TAG, hidden_start, hidden_end)
        txt.mark_set("__justify_next", hidden_end)
        txt.mark_gravity("__justify_next", "right")
        return True

    def _pad_display_line_to_margin(self, start: str, line_text: str,
                                    used: float, width: int,
                                    space_px: int) -> None:
        """Apply the original extra-space justification to one display line."""
        txt = self._text
        space_offsets = [
            m.start() for m in re.finditer(r"(?<=\S) (?=\S)", line_text)
        ]
        if not space_offsets:
            return
        need = max(0, width - used)
        # Leave a small safety margin so approximate font measurements do not
        # push the line onto the next wrap.
        extra = max(0, (need // space_px) - 1)
        if not extra:
            return
        per, rem = divmod(extra, len(space_offsets))
        # Insert from right to left so offsets remain valid.
        for n, off in enumerate(reversed(space_offsets)):
            add = per + (1 if n < rem else 0)
            if add:
                txt.insert(f"{start}+{off + 1}c", " " * add,
                           (PAD_TAG,))

    def _is_filled_hard_break(self, line_end: str, used: float,
                              width: int, space_px: int) -> bool:
        """Whether a display line that reaches its logical end — a <br>/source
        hard break rather than a soft wrap — should still be justified.

        Only a line the source *filled* and that the same paragraph continues
        past is stretched to the margin.  A paragraph's last line, a line
        standing on its own, or any line onto which the next line's first word
        would still have fit is left ragged-right so short and final lines keep
        their natural left (or centered) alignment instead of being spread out.
        """
        txt = self._text
        next_start = txt.index(f"{line_end} +1c")
        if txt.compare(next_start, ">=", "end-1c"):
            return False  # nothing follows: last line of the document
        next_text = txt.get(next_start, self._short_lookahead(next_start))
        if not next_text.strip():
            return False  # a blank line ends the paragraph: this is its last line
        first_word = next_text.split(None, 1)[0]
        remaining = width - used
        threshold = (
            self._font.measure(first_word)
            + _HARD_BREAK_EXTRA_SPACES * space_px
        )
        return remaining < threshold

    def _justify(self) -> None:
        txt = self._text
        if not self._is_on():
            self.clear()
            return
        try:
            old_state = str(txt.cget("state"))
        except tk.TclError:
            return
        try:
            txt.config(state="normal")
            txt.update_idletasks()
            width = txt.winfo_width() - int(txt.cget("padx")) * 2 - 4
            if width <= 100:
                return
            # Nothing that leaves the wrap width and the body font alone can
            # move a line break, so a taller window, the page-number gutter
            # appearing beside the text, or the side panel opening does not
            # need the opinion justified again.
            key = (width, self._font.cget("size"))
            if key == self._done_for:
                return
            self.clear()
            space_px = max(self._font.measure(" "), 1)
            # Pass 1 records what each line needs rather than padding it on
            # the spot.  Every insert invalidates the display metrics of the
            # whole logical line it lands in, and a reporter paragraph runs
            # to dozens of display lines, so padding as we go has Tk re-wrap
            # the paragraph from its start once per line of it — quadratic,
            # and seconds of it on a long opinion.
            pending: list[tuple[str, str, float]] = []
            idx = "1.0"
            while txt.compare(idx, "<", "end-1c"):
                try:
                    line_end = txt.index(f"{idx} display lineend")
                    txt.mark_set("__justify_next", f"{line_end} +1c")
                    txt.mark_gravity("__justify_next", "right")
                except tk.TclError:
                    break
                logical_end = txt.index(f"{idx} lineend")
                line_text = txt.get(idx, line_end)
                used = self._font.measure(line_text)
                is_wrapped_line = txt.compare(line_end, "<", logical_end)
                # Full justification stretches every line of a paragraph except
                # its last one, and never a line standing on its own.  A
                # soft-wrapped display line is always a mid-paragraph line, so it
                # is justified.  A line that reaches its logical end is a
                # paragraph's last line, a lone line, or a <br>/source hard break;
                # only a filled hard break the same paragraph runs on past is
                # justified — last and short lines stay ragged-right (their
                # natural left or centered alignment).
                if is_wrapped_line:
                    should_justify = True
                else:
                    should_justify = self._is_filled_hard_break(
                        line_end, used, width, space_px)
                if (should_justify
                        and not self._line_has_any_tag(
                            idx, line_end,
                            ("center", "heading", "blockquote", "pagenum", "fnhead"))):
                    # Step 1: if the next word can be split cleanly, pull a
                    # syllable-like prefix up so this line starts closer to the
                    # right margin.  Step 2 below still runs the original
                    # extra-space justification on the resulting display line.
                    if is_wrapped_line and self._hyphenate_next_word(
                            line_end, used, width, space_px):
                        try:
                            line_end = txt.index(f"{idx} display lineend")
                            line_text = txt.get(idx, line_end)
                            used = self._font.measure(line_text)
                        except tk.TclError:
                            pass
                    pending.append((idx, line_text, used))
                idx = txt.index("__justify_next")
            # Pass 2, from the bottom up: an insert only ever moves text after
            # it, so working backwards leaves every index recorded above it
            # still pointing where it did.
            for start, line_text, used in reversed(pending):
                self._pad_display_line_to_margin(
                    start, line_text, used, width, space_px)
            self._done_for = key
        finally:
            try:
                txt.config(state=old_state)
            except tk.TclError:
                pass
