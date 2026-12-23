"""What the reader window does for the text itself: justifying it, and the
two things it shows over it for a moment — a footnote, and a copy — and
where the strip beside it says each part begins."""

from __future__ import annotations

import time
import tkinter as tk
import tkinter.font as tkfont
import unittest

import text_justify
from reader_margins import ReaderMargins
from reader_popups import CopyPreview, FootnoteTip
from text_justify import HIDE_TAG, PAD_TAG, Justifier, hyphen_points

PROSE = (
    "The constitutional requirement of compensation notwithstanding, the "
    "administrative determination was characteristically unsatisfactory, "
    "and the respondents' representations concerning its consequences were "
    "insufficiently substantiated throughout the proceedings below. ") * 6
RTF = r"{\rtf1\ansi The {\i copied} passage.}"


class _WindowTest(unittest.TestCase):
    """A Text in an invisible window, *width* pixels wide."""

    @classmethod
    def setUpClass(cls):
        try:
            cls.root = tk.Tk()
        except tk.TclError:
            raise unittest.SkipTest("no display")
        cls.root.attributes("-alpha", 0.0)
        cls.root.geometry("420x500")
        cls.addClassCleanup(cls.root.destroy)

    def setUp(self):
        self.font = tkfont.Font(self.root, family="Georgia", size=11)
        self.text = tk.Text(self.root, wrap="word", font=self.font, padx=10)
        self.text.pack(fill="both", expand=True)
        self.addCleanup(self.text.destroy)
        self.root.update()

    def popups(self):
        return [w for w in self.text.winfo_children()
                if isinstance(w, tk.Toplevel) and w.winfo_exists()]


class HyphenPointTests(unittest.TestCase):
    def test_a_short_word_is_not_split(self):
        self.assertEqual(hyphen_points("court"), [])

    def test_a_split_leaves_enough_of_the_word_on_each_side(self):
        for word in ("administrative", "compensation", "representation"):
            points = hyphen_points(word)
            self.assertTrue(points, word)
            self.assertGreaterEqual(min(points), 2)
            self.assertGreaterEqual(len(word) - max(points), 3)


class JustifierTests(_WindowTest):
    def setUp(self):
        super().setUp()
        self.on = tk.BooleanVar(self.root, value=True)
        self.reflows = 0
        self.justifier = Justifier(self.text, self.font, self.on,
                                   self._reflowed)
        self.text.insert("1.0", PROSE + "\nA short line.")
        # Justifying breaks lines, so a line number does not last.
        self.text.mark_set("last", "2.0")
        self.text.config(state="disabled")

    def _reflowed(self):
        self.reflows += 1

    def _right_edges(self):
        """How far across each line of the first paragraph's text goes."""
        self.root.update()
        edges, i = [], "1.0"
        while self.text.compare(i, "<", "last"):
            info = self.text.dlineinfo(i)
            if info is None:
                break
            edges.append(info[0] + info[2])
            i = self.text.index(f"{i} +1 displaylines")
        return edges

    def test_the_lines_are_brought_to_one_margin(self):
        def spread():
            edges = self._right_edges()[:-1]    # its last line falls short
            return max(edges) - min(edges)

        ragged = spread()
        self.justifier.schedule()
        self.assertLess(spread(), ragged / 3)
        self.assertEqual(self.reflows, 1)

    def test_a_paragraph_s_last_line_is_left_as_it_falls(self):
        self.justifier.schedule()
        self.root.update()
        self.assertEqual(self.text.get("last", "last lineend"), "A short line.")

    def test_turning_it_off_gives_the_text_back(self):
        self.justifier.toggled()
        self.root.update()
        self.assertTrue(self.text.tag_ranges(PAD_TAG))
        self.on.set(False)
        self.justifier.toggled()
        self.assertEqual(self.text.get("1.0", "1.end"), PROSE)
        self.assertFalse(self.text.tag_ranges(HIDE_TAG))
        self.assertEqual(str(self.text.cget("state")), "disabled")

    def test_a_wrap_already_justified_is_not_worked_through_again(self):
        self.justifier.schedule()
        self.root.update()
        self.text.config(state="normal")
        self.text.delete("1.0", "1.40")     # nothing it is told of
        before = self.text.get("1.0", "end")
        self.justifier.schedule()
        self.root.update()
        self.assertEqual(self.text.get("1.0", "end"), before)
        self.justifier.text_replaced()
        self.justifier.schedule()
        self.root.update()
        self.assertNotEqual(self.text.get("1.0", "end"), before)

    def test_the_padding_can_be_counted_past(self):
        self.text.mark_set("para", "1.0")
        self.text.mark_gravity("para", "left")
        self.justifier.schedule()
        self.root.update()
        pads = text_justify.padding_in(self.text, "para", len(PROSE))
        padding = sum(length for _at, length, _spaces in pads)
        shown = len(self.text.get("1.0", "last -1 chars"))
        self.assertEqual(shown - padding, len(PROSE))


class FootnoteTipTests(_WindowTest):
    EVENT = type("Event", (), {"x_root": 5, "y_root": 5})()

    def test_one_note_is_up_at_a_time(self):
        tip = FootnoteTip(self.text, lambda: ("Georgia", 11))
        tip.show(self.EVENT, "See 5 U.S. 137.")
        tip.show(self.EVENT, "Ibid.")
        popup, = self.popups()
        self.assertEqual(popup.winfo_children()[0].cget("text"), "Ibid.")
        tip.hide()
        self.assertEqual(self.popups(), [])

    def test_a_marker_with_no_note_shows_nothing(self):
        FootnoteTip(self.text, lambda: ("Georgia", 11)).show(self.EVENT, "")
        self.assertEqual(self.popups(), [])


class CopyPreviewTests(_WindowTest):
    def setUp(self):
        super().setUp()
        self.on = tk.BooleanVar(self.root, value=True)
        self.preview = CopyPreview(self.text, self.on, lambda: ("Georgia", 11))

    def test_it_shows_what_was_copied_until_the_next_action(self):
        self.preview.show(RTF, "Copied with citation")
        popup, = self.popups()
        label, body = popup.winfo_children()[0].winfo_children()
        self.assertEqual(label.cget("text"), "Copied with citation")
        self.assertEqual(body.get("1.0", "end-1c").strip(),
                         "The copied passage.")
        first, last = body.tag_ranges("italic")
        self.assertEqual(body.get(first, last), "copied")
        self.text.event_generate("<Button-1>", x=2, y=2)
        self.root.update()
        self.assertEqual(self.popups(), [])

    def test_not_when_the_reader_has_turned_it_off(self):
        self.on.set(False)
        self.preview.show(RTF, "Copied")
        self.assertEqual(self.popups(), [])


class PartPlacesTests(_WindowTest):
    def test_the_parts_settle_where_they_begin(self):
        # A page of one-line paragraphs, then long ones: Tk's first guess,
        # before it has measured them all, puts the second part too low.
        self.text.insert("1.0", "Caption\n" * 60 + (PROSE + "\n") * 60)
        margins = ReaderMargins(
            self.root, self.text, narrow=True, size=11, background="white",
            pages=lambda: ({}, {}), on_width=lambda: None,
            parts=lambda: [("1.0", "header", "Header"),
                           ("61.0", "majority", "Opinion of the Court"),
                           ("90.0", "dissent", "Dissent")])
        self.addCleanup(margins.pages.canvas.destroy)
        self.addCleanup(margins.parts.canvas.destroy)
        margins.parts.canvas.pack(side="right", fill="y", before=self.text)
        self.root.update()                  # laid out, but not all measured
        self.assertGreater(margins.parts.canvas.winfo_height(), 100)
        margins.redraw_soon()
        done = time.monotonic() + 10
        self.root.update()
        while (self.text.tk.call(self.text._w, "pendingsync")
               and time.monotonic() < done):
            self.root.update()
        self.root.update()
        settled = list(margins.parts.rows)
        self.assertEqual(len(settled), 3)
        margins.parts.draw()
        self.assertEqual(margins.parts.rows, settled)


if __name__ == "__main__":
    unittest.main()
