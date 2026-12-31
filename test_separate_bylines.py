"""The states' bylines over a separate opinion, and who a citation says wrote
it."""

import unittest

import separate_bylines as sb
from bylines import byline_writers
from google_scholar import Block, OpinionPart, Span, segment_blocks
from opinion_writers import OpinionWriters

WORDS = ("The rule the majority announces was never the law of this state, "
         "and I would affirm the judgment of the trial court. ") * 3


def _blocks(*texts):
    return [Block("para", [Span(t)]) for t in texts]


def _writer(*texts, kind="dissent"):
    part = OpinionPart(kind.title(), kind, _blocks(*texts, WORDS), [])
    return OpinionWriters(lambda: [part]).parenthetical(part)


class BylineTests(unittest.TestCase):
    def test_names_titles_and_a_role(self):
        for text, kind in (
                ("BREWER, P. J., concurring.", "concurrence"),
                ("GATES and SMITH, JJ. (concurring specially.)",
                 "concurrence"),
                ("Dissenting Opinion by Mr. Justice Linn:", "dissent"),
                ("CORNISH, Judge, specially concurs:", "concurrence"),
                ("Caton, Justice, delivered the following dissenting "
                 "opinion:", "dissent")):
            with self.subTest(text):
                self.assertEqual(sb.role_byline(text).kind, kind)

    def test_the_first_sentence_is_no_part_of_the_byline(self):
        by = sb.role_byline("Marshall, C. J., dissenting. The Industrial "
                            "Commission, by virtue of its power, refused.")
        self.assertEqual(by.text, "Marshall, C. J., dissenting.")

    def test_a_sentence_about_a_judge_is_none(self):
        for text in ("In his opinion Judge Smith, dissenting, said as much.",
                     "See Doe v. Roe (Black, J., dissenting).",
                     "Nancy Steffen Rahmeyer, P.J. – Dissenting Opinion "
                     "Author",
                     "The dissenting judge would hold otherwise."):
            with self.subTest(text):
                self.assertIsNone(sb.role_byline(text))

    def test_who_joins_is_no_writing(self):
        self.assertTrue(sb.only_joins(
            "Justice WHICHARD joins in this dissenting opinion."))
        self.assertFalse(sb.only_joins(
            "SMITH, J., with whom JONES, J., joins, dissenting."))


class SegmentationTests(unittest.TestCase):
    def _kinds(self, *texts):
        parts = segment_blocks(_blocks(*texts))
        parts = parts[0] if isinstance(parts, tuple) else parts
        return [p.kind for p in parts if p.kind != "header"]

    def test_a_spaced_presiding_judge(self):
        self.assertEqual(
            self._kinds("SMITH, J.", WORDS, WORDS,
                        "BREWER, P. J., dissenting.", WORDS),
            ["majority", "dissent"])

    def test_a_titled_dissent(self):
        self.assertEqual(
            self._kinds("OPINION BY MR. JUSTICE DREW:", WORDS, WORDS,
                        "Dissenting Opinion by Mr. Justice Linn:", WORDS),
            ["majority", "dissent"])

    def test_the_signatures_of_washington(self):
        # "WE CONCUR:" heads the judges' names, and no writing of theirs.
        self.assertEqual(
            self._kinds("ALEXANDER, C.J.", WORDS, WORDS,
                        "WE CONCUR: SMITH, JONES, and MADSEN, JJ."),
            ["majority"])


class WriterTests(unittest.TestCase):
    def test_the_role_said_another_way(self):
        for texts, writer in (
                (["Dissenting Opinion by Mr. Justice Linn:"],
                 "Linn, J., dissenting"),
                (["Dissenting Opinion by", "Mr. Justice Maxey:"],
                 "Maxey, J., dissenting"),
                (["Chief Judge FULD (dissenting)."],
                 "Fuld, C.J., dissenting"),
                (["SMITH, C.J. (dissenting)."], "Smith, C.J., dissenting"),
                (["BREWER, P. J., dissenting."], "Brewer, P.J., dissenting"),
                (["MARY EILEEN KILBANE, P.J., DISSENTS MARY EILEEN KILBANE, "
                  "P.J., DISSENTING:"], "Kilbane, P.J., dissenting"),
                (["DOWLING, J., concurs in part and dissents in part with "
                  "the following memorandum:"],
                 "Dowling, J., concurring in part and dissenting in part"),
                (["JOSEPH W. HOWARD, Presiding Judge", "DISSENTING:"],
                 "Howard, P.J., dissenting"),
                (["Gary, P. J.", "I dissent on the ground stated below."],
                 "Gary, P.J., dissenting"),
                (["Marshall, C. J., dissenting. The Industrial Commission, "
                  "by virtue of its power, refused."],
                 "Marshall, C.J., dissenting")):
            with self.subTest(texts[0]):
                self.assertEqual(_writer(*texts), writer)

    def test_a_comma_the_printer_dropped(self):
        # The title is Wilson's, whose comma is there, and not Lockwood's.
        self.assertEqual(byline_writers(
            "Wilson, Chief Justice Lockwood and Browne, Justices"),
            [("Wilson", True), ("Lockwood", False), ("Browne", False)])
        self.assertEqual(byline_writers(
            "JUSTICE KAGAN, CHIEF JUSTICE ROBERTS"),
            [("KAGAN", False), ("ROBERTS", True)])

    def test_reasons_are_no_part_of_the_role(self):
        self.assertEqual(
            _writer("KNOLL, J., dissenting in part for reasons assigned."),
            "Knoll, J., dissenting in part")


if __name__ == "__main__":
    unittest.main()
