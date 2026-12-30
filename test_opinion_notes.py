"""The footnotes of the opinion on screen, in a real text widget: where each
is, what is noted of it, and what a quotation leaves out."""

import tkinter as tk
import unittest

import pin_cites
import pin_numbers
from opinion_notes import OpinionNotes


class Opinion:
    """An opinion laid out in a text widget the way the reader does it."""

    def __init__(self, root):
        self.text = tk.Text(root)
        self.links = {}
        self.notes = OpinionNotes(self.text, self.links)
        self.page = None

    def say(self, words):
        self.text.insert("end", words)
        return self

    def star(self, page):
        self.page = page
        self.text.insert("end", f"*{page}", ("pagenum",))
        return self

    def _marker(self, side, fid, shown):
        tag = f"lnk{len(self.links) + 1}"
        self.links[tag] = (side, fid)
        self.text.insert("end", shown, (tag,))

    def call(self, number, fid):
        self.notes.called(fid, self.page)
        self._marker("fnref", fid, f"[{number}]")
        return self

    def note(self, number, fid, words):
        self.notes.begin(str(number), fid)
        self.notes.headed(fid)
        self._marker("fndef", fid, f"[{number}]")
        return self.say(f" {words}\n")

    def done(self):
        self.notes.finish()
        return self

    def at(self, words):
        """Where *words* start and end."""
        start = self.text.search(words, "1.0")
        return start, f"{start}+{len(words)}c"

    def through(self, first, last):
        return self.at(first)[0], self.at(last)[1]


class TkTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        try:
            cls.root = tk.Tk()
        except tk.TclError:
            raise unittest.SkipTest("no display")
        cls.root.withdraw()

    @classmethod
    def tearDownClass(cls):
        cls.root.destroy()


def two_writings(root):
    """The Court's opinion and a dissent, each with a note 1 of its own."""
    o = Opinion(root)
    o.say("Lead words. ").star(12).say(" The Court holds").call(1, "a")
    o.say(" so").call(2, "b").say(". ").star(13).say(" It adds more.\n")
    o.note(1, "a", "First of the Court.").note(2, "b", "Second of it.").done()
    o.star(20).say(" The dissent disagrees").call(1, "c").say(".\n")
    return o.note(1, "c", "The dissent's own.").done()


class WhereTheyAreTests(TkTest):
    def test_a_finished_note_does_not_grow_with_what_follows(self):
        o = Opinion(self.root).note(1, "a", "The last note.").done()
        note, = o.notes.notes
        ends = o.text.index(note.end)
        o.say("JUSTICE THOMAS, concurring.\n\nI join the opinion.")
        self.assertEqual(o.text.index(note.end), ends)

    def test_each_is_on_the_page_that_calls_it(self):
        o = two_writings(self.root)
        self.assertEqual([(n.number, n.page, n.fid) for n in o.notes.notes],
                         [("1", 12, "a"), ("2", 12, "b"), ("1", 20, "c")])

    def test_a_note_called_twice_is_on_the_first_page(self):
        o = Opinion(self.root).star(4).call(1, "a").star(5).call(1, "a")
        self.assertEqual(o.notes.pages, {"a": 4})

    def test_they_move_with_the_text(self):
        o = two_writings(self.root)
        o.text.insert("1.0", "Padding put in by justification. ")
        self.assertEqual(o.notes.marker("fnref", "a"), o.at("[1]")[0])
        note = o.notes.notes[1]
        self.assertEqual(o.text.get(note.start, note.end),
                         "[2] Second of it.\n")

    def test_clearing_forgets_them_and_their_marks(self):
        o = two_writings(self.root)
        o.notes.words["a"] = "First of the Court."
        marks = [n.start for n in o.notes.notes]
        o.links.clear()
        o.notes.clear()
        self.assertEqual((o.notes.notes, o.notes.words, o.notes.pages),
                         ([], {}, {}))
        self.assertIsNone(o.notes.marker("fnref", "a"))
        self.assertFalse(set(marks) & set(o.text.mark_names()))


class LeftOutTests(TkTest):
    def test_the_markers_in_a_quotation(self):
        o = two_writings(self.root)
        tags, count = o.notes.left_out(*o.through("The Court", "adds"))
        self.assertEqual(({o.links[t] for t in tags}, count),
                         ({("fnref", "a"), ("fnref", "b")}, 2))

    def test_not_one_whose_note_is_quoted_too(self):
        o = two_writings(self.root)
        tags, count = o.notes.left_out(*o.through("The Court",
                                                  "of the Court."))
        self.assertEqual(({o.links[t] for t in tags}, count),
                         ({("fnref", "b")}, 1))

    def test_nor_one_called_from_inside_a_note(self):
        o = Opinion(self.root)
        o.notes.begin("1", "a")
        o.say("A note citing").call(2, "b").say(" another.\n").done()
        self.assertEqual(o.notes.left_out("1.0", "end"), (set(), 0))


class PinTests(TkTest):
    BB = {"cite": "200 U.S. 10"}

    def pin(self, o, *where, pages=None):
        pages = pages or pin_cites.StarPages(o.text, self.BB)
        return pin_cites.pin_cite(o.text, o.notes, pages, *where)

    def test_text_alone(self):
        o = two_writings(self.root)
        self.assertEqual(self.pin(o, *o.at("Lead words")), "10")
        self.assertEqual(self.pin(o, *o.at("The Court holds")), "12")
        self.assertEqual(self.pin(o, *o.through("The Court", "adds")), "12-13")

    def test_a_note_and_several(self):
        o = two_writings(self.root)
        self.assertEqual(self.pin(o, *o.at("First of")), "12 n.1")
        self.assertEqual(self.pin(o, *o.through("First of", "Second of")),
                         "12 nn.1-2")
        self.assertEqual(self.pin(o, *o.at("dissent's own")), "20 n.1")

    def test_text_and_the_notes_under_it(self):
        o = two_writings(self.root)
        self.assertEqual(self.pin(o, *o.through("The Court", "First of")),
                         "12-13, 12 n.1")
        self.assertEqual(
            self.pin(o, *o.through("The dissent disagrees", "own.")),
            "20 & n.1")

    def test_by_the_pages_of_a_scan(self):
        # Two notes numbered 1: each is on the page its own writing calls it.
        o = two_writings(self.root)
        o.text.mark_set("p84", o.at("It adds")[0])
        pages = pin_cites.ScanPages(o.text, "590 U.S. 83", {84: "p84"},
                                    {"a": 83, "c": 121})
        self.assertEqual(self.pin(o, *o.at("dissent's own"), pages=pages),
                         "121 n.1")
        self.assertEqual(
            self.pin(o, *o.through("The Court", "adds"), pages=pages), "84")
        # A note it has no page for is cited to the first.
        self.assertEqual(self.pin(o, *o.at("Second of"), pages=pages),
                         "83 n.2")

    def test_paragraphs_where_the_court_numbers_them(self):
        o = Opinion(self.root).say("¶ 11 One thing. ¶ 12 Another. ¶ 13 End.")
        pages = pin_cites.StarPages(o.text, {"pin_kind": "paragraph"})
        self.assertEqual(self.pin(o, *o.at("One"), pages=pages), "¶ 11")
        self.assertEqual(self.pin(o, *o.through("One", "End"), pages=pages),
                         "¶¶ 11–13")

    def test_a_part_by_itself_begins_on_its_own_page(self):
        o = Opinion(self.root).say("The dissent begins. ")
        pages = pin_cites.StarPages(o.text, self.BB, begins_on=31)
        self.assertEqual(self.pin(o, *o.at("dissent"), pages=pages), "31")

    def test_repeated_digits_are_dropped(self):
        for first, last, said in ((120, 121, "120-21"), (99, 103, "99-103"),
                                  (12, 13, "12-13"), (5, 5, "5"),
                                  (1199, 1201, "1199-1201")):
            self.assertEqual(pin_numbers.page_range(first, last), said)

    def test_note_numbers(self):
        for numbers, said in ((["4"], "n.4"), (["4", "5"], "nn.4-5"),
                              (["4", "6"], "nn.4 & 6"),
                              (["*", "1", "2"], "nn.* & 1-2")):
            self.assertEqual(pin_numbers.note_numbers(numbers), said)


if __name__ == "__main__":
    unittest.main()
