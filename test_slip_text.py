"""The plain text of a court's own PDF, tidied (slip_text)."""

import unittest

import slip_text

_LINE = "the court considers whether the motion should have been granted"


class SlipTextTests(unittest.TestCase):
    def test_the_numbers_of_pleading_paper_go(self):
        page = "\n".join(f"{n:>2}   {_LINE} here" for n in range(1, 29))
        out = slip_text.without_line_numbers(page + "\n\x0c" + page)
        self.assertNotRegex(out, r"\d")
        self.assertEqual(out.count(_LINE), 56)

    def test_a_list_keeps_its_numbers(self):
        text = "\n".join(f"{n}  {_LINE}\n{_LINE}\n{_LINE}" for n in range(1, 9))
        self.assertEqual(slip_text.without_line_numbers(text), text)

    def test_the_clerks_stamp_goes(self):
        text = ("Case: 16-40365   Document: 00513749136   Page: 1   "
                "Date Filed: 11/07/2016\nCase law supports the plaintiff.")
        self.assertEqual(slip_text.without_stamps(text).strip(),
                         "Case law supports the plaintiff.")

    def test_broken_words_are_whole(self):
        for broken, whole in {
            "The defendant left. The defen-\ndant ran": "defendant ran",
            "Mr. Montiel-\nRamirez": "Montiel-Ramirez",
            "2011-\nOhio-2878": "2011-Ohio-2878",
            "pre-\nand post-trial": "pre- and post-trial",
        }.items():
            with self.subTest(broken):
                self.assertIn(whole, slip_text.with_whole_words(broken))

    def test_a_paragraph_only_indented_is_marked(self):
        text = (f"     First, {_LINE}\n{_LINE} below.\n"
                f"     Second, {_LINE}\n{_LINE} below.")
        self.assertEqual(
            len(slip_text.with_paragraphs(text).strip().split("\n\n")), 2)


if __name__ == "__main__":
    unittest.main()
