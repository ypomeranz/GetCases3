"""Citations read a stretch of text at a time, in the order they come."""

import unittest

import citation_reader
from citation_reader import CitationReader
from google_scholar import Block, Span
from link_fakes import links


def _actions(reader, text):
    return [(text[start:end], action)
            for start, end, action in reader.read(text).links]


class CitationReaderTests(unittest.TestCase):
    def setUp(self):
        self.reader = CitationReader({}, {})

    def test_an_id_means_the_case_cited_last(self):
        text = "Roe v. Wade, 410 U.S. 113, 152. Id., at 153."
        self.assertEqual(
            [action for _words, action in _actions(self.reader, text)],
            [("cite", "410 U.S. 113@152"), ("cite", "410 U.S. 113@153")])

    def test_a_page_of_the_record_is_not_linked(self):
        self.reader.read("410 U.S. 113.")
        self.assertEqual(self.reader.read("Id., at 45.").links, [])

    def test_an_id_parted_from_its_page(self):
        # Google Scholar sets "Id." in italics, a span of its own.
        self.reader.read("410 U.S. 113. ")
        first = self.reader.read("Id.")
        self.assertEqual((first.links, first.bare_id), ([], (0, 3)))
        then = self.reader.read(", at 152 n.4, the Court")
        self.assertTrue(then.joined)
        self.assertEqual(then.links, [(0, 12, ("cite", "410 U.S. 113@152n4"))])

    def test_words_after_an_id_leave_it_alone(self):
        self.reader.read("410 U.S. 113. Id. So held.")
        self.assertFalse(self.reader.read(" at 152").joined)

    def test_a_provision_is_linked_once_and_still_what_id_means(self):
        cited = "U.S. Const. art. I, § 8"
        self.assertEqual(len(self.reader.read(cited).links), 1)
        self.reader.read("410 U.S. 113")
        self.assertEqual(self.reader.read(cited).links, [])
        (_start, _end, action), = self.reader.read("Id., at 152").links
        self.assertEqual(action[0], "const")

    def test_a_scholar_page_keeps_what_its_link_says(self):
        action = citation_reader.url_action("https://s/1", pin="152",
                                            cite="410 U.S. 113")
        self.assertEqual(citation_reader.read_url_action(action[1]),
                         ("https://s/1", {"pin": "152",
                                          "cite": "410 U.S. 113"}))


class PiecesTests(unittest.TestCase):
    def test_both_parts_of_an_id_are_one_link(self):
        # A block the reading of the whole opinion did not reach.
        block = Block("para", [Span("See 410 U.S. 113. "),
                               Span("Id.", italic=True),
                               Span(", at 152.")])
        made = links()
        pieces = [(span.text, made.actions.get(tag))
                  for span, tag in made.pieces(block)]
        self.assertEqual(pieces, [
            ("See ", None), ("410 U.S. 113", ("cite", "410 U.S. 113")),
            (". ", None), ("Id.", ("cite", "410 U.S. 113@152")),
            (", at 152", ("cite", "410 U.S. 113@152")), (".", None)])


if __name__ == "__main__":
    unittest.main()
