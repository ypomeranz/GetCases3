"""Footnotes in an opinion's LaTeX and Rich Text exports.

A note lies between two Tk *marks*, not "line.char" indices, and latex_output
reads only the latter: exporting any opinion with a footnote once crashed on
``int('__fnreg_start_0')``.  Here real notes in a real text widget are
exported.
"""

import unittest
from types import SimpleNamespace

from latex_output import section_body_ranges
from opinion_export import OpinionDocument
from test_opinion_notes import Opinion, TkTest


class ExportedNotesTests(TkTest):
    def setUp(self):
        self.o = o = Opinion(self.root)
        o.star(11).say(" The Court holds").call(1, "a").say(" so.\n\n")
        o.note(1, "a", "Of the Court.").done()
        self.divide = o.text.index("end-1c")
        o.star(20).say(" The dissent disagrees").call(1, "b").say(".\n\n")
        o.note(1, "b", "Of the dissent.").note(2, "c", "Never called.").done()
        parts = [SimpleNamespace(kind="majority"),
                 SimpleNamespace(kind="dissent")]
        self.doc = OpinionDocument(
            text=o.text, notes=o.notes,
            citation="Doe v. Roe, 200 U.S. 10 (1906).", name="Doe v. Roe",
            cite="200 U.S. 10", parts=parts,
            regions=[("1.0", self.divide, 0),
                     (self.divide, o.text.index("end-1c"), 1)],
            byline=lambda part: {"majority": "Holmes, J.",
                                 "dissent": "White, J., dissenting"}[
                                     part.kind])

    def test_a_section_has_its_own_notes_by_real_indices(self):
        notes = self.doc.section_notes("1.0", self.divide)
        self.assertEqual([n.fid for n in notes], ["a"])
        ranges = section_body_ranges("1.0", self.divide, notes)
        self.assertEqual("".join(self.o.text.get(*r) for r in ranges),
                         "*11 The Court holds[1] so.\n\n")

    def test_and_in_order(self):
        self.o.notes.notes.reverse()
        notes = self.doc.section_notes(self.divide, "end-1c")
        self.assertEqual([n.number for n in notes], ["1", "2"])

    def test_latex_sets_each_where_it_is_called(self):
        court, dissent = self.doc.latex().split("\\clearpage")
        self.assertRegex(court, r"holds\\opfootnote\{1\}\{Of the Court\.")
        self.assertRegex(dissent, r"disagrees\\opfootnote\{1\}\{Of the dissent\.")
        # One the text never calls stays at the end of its section.
        self.assertRegex(dissent, r"footnotesize\}\n.*Never called\.")
        self.assertIn("\\opfirstreporterpage=10\\relax", court)
        self.assertIn("\\textit{Doe v. Roe}, 200 U.S. 10 (1906)", court)

    def test_rich_text_links_each_and_names_the_writers(self):
        rtf = self.doc.rtf()
        self.assertEqual(rtf.count("\\sect\\sectd"), 1)
        self.assertIn("\\cf2 Doe v. Roe, 200 U.S. 10 (1906)", rtf)
        self.assertIn("White, J., dissenting", rtf)
        self.assertIn("\\bkmkstart", rtf)

    def test_text_without_star_pages_has_none_in_its_heads(self):
        self.o.text.tag_delete("pagenum")
        self.assertNotIn("\\opfirstreporterpage=", self.doc.latex().split(
            "\\begin{document}")[1])


if __name__ == "__main__":
    unittest.main()
