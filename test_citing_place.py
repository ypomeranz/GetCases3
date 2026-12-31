"""A case opened from the list of those citing another opens where it cites
that one."""

import time
import unittest
from types import SimpleNamespace
from unittest import mock

import citing_place
from case_treatment import NamedCase
from cited_scan import CitedScan
from citing_place import CitingPlace, seek, sought

ROE = NamedCase(["Roe v. Wade"], ["410 U.S. 113", "93 S. Ct. 705"], "1973")
SYLLABUS = "Held: the statute is valid.  Roe v. Wade, 410 U.S. 113, followed."
OPINION = (
    "The first section recites Griswold v. Connecticut, 381 U.S. 479 (1965)."
    "\n\nWe have applied Roe v. Wade, 410 U.S. 113 (1973), many times since."
    "\n\nThe State says that the holding of Roe does not reach a rule *125 "
    "of this kind, and it is mistaken, for the reasons already given.")


def found(passage, text=OPINION, body=0, named=ROE):
    at = CitingPlace(passage, named).find(text, body)
    return at and text[at[0]:at[1]]


class FindingTests(unittest.TestCase):
    def test_the_passage_quoted(self):
        # The text has a page's number among the words that the row has not.
        self.assertEqual(
            found([("… that the holding of ", False), ("Roe", True),
                   (" does not reach a rule of this kind, and it is …",
                    False)]),
            "that the holding of Roe does not reach a rule *125 of this "
            "kind, and it is")

    def test_of_several_stretches_the_one_that_names_the_case(self):
        self.assertTrue(found([
            ("The first section recites Griswold v. Connecticut … We have "
             "applied ", False), ("Roe v. Wade", True),
            (", 410 US 113 (1973), many times", False)]).startswith("We have"))

    def test_with_none_quoted_it_is_where_the_case_is_first_cited(self):
        for passage in ([], [("Words of another opinion altogether, on the "
                              "taxing of railroads and their stock", False)]):
            self.assertEqual(found(passage), "Roe v. Wade")

    def test_the_opinion_comes_before_its_syllabus(self):
        text = f"{SYLLABUS}\n\n{OPINION}"
        at = CitingPlace([], ROE).find(text, len(SYLLABUS))
        self.assertGreater(at[0], len(SYLLABUS))
        only = CitingPlace([], ROE).find(SYLLABUS + " So ordered.",
                                         len(SYLLABUS))
        self.assertEqual(SYLLABUS[slice(*only)], "Roe v. Wade")

    def test_over_the_lines_of_a_scan(self):
        self.assertEqual(found([], "as we said in Roe v.\r\nWade, 410\r\n"
                               "U.S. 113"), "Roe v.\r\nWade")

    def test_a_text_that_does_not_name_it(self):
        self.assertIsNone(found([], "Nothing is cited here."))
        self.assertIsNone(found([], ""))


class FromTheClickTests(unittest.TestCase):
    PLACE = CitingPlace([], ROE)
    SCHOLAR = "https://scholar.google.com/scholar_case?case=12&hl=en"

    def setUp(self):
        citing_place._seeking.clear()
        self.addCleanup(citing_place._seeking.clear)

    def test_the_case_is_known_however_it_opens(self):
        for known in (dict(url="https://scholar.google.com/scholar_case?"
                               "q=x&case=12"),
                      dict(cites=["575 U. S. 320"]),
                      dict(item={"citation": ["575 U.S. 320"]}),
                      dict(item={"cluster_id": 7})):
            seek(self.PLACE, url=self.SCHOLAR, cites=["575 US 320"],
                 item={"cluster_id": "7"})
            self.assertIsNone(sought(cites=["575 U.S. 321"]))
            self.assertIs(sought(**known), self.PLACE)
            # Told once: opened again, the case opens at its beginning.
            self.assertIsNone(sought(**known))

    def test_nothing_is_known_of_it(self):
        seek(self.PLACE, cites=[""])
        self.assertIsNone(sought(cites=[""]))

    def test_a_click_that_came_to_nothing_is_forgotten(self):
        seek(self.PLACE, url=self.SCHOLAR)
        with mock.patch.object(citing_place.time, "monotonic",
                               return_value=time.monotonic() + 1000):
            self.assertIsNone(sought(url=self.SCHOLAR))


class ScanTests(unittest.TestCase):
    def setUp(self):
        citing_place._seeking.clear()
        self.addCleanup(citing_place._seeking.clear)
        self.pages = [[(ch, (0, 0, 1, 1)) for ch in text] for text in (
            "The first page.", "As in Roe v. Wade, this.")]
        seek(CitingPlace([], ROE), cites=["1 F.3d 5"])
        self.scan = CitedScan(SimpleNamespace(post_root=lambda fn: fn()),
                              b"", "", "1 F.3d 5", "A v. B")
        self.scan.window = self.window = mock.Mock()
        self.window.alive.return_value = True
        self.window.viewport_page.return_value = 0

    def read(self):
        reading = {"pages": self.pages, "links": {}, "sections": []}
        with mock.patch("cited_scan.read_scan", return_value=reading):
            self.scan._read_pages()

    def test_it_opens_on_the_passage(self):
        self.read()
        self.window.show_passage.assert_called_once_with((1, 6), (1, 16))

    def test_but_not_if_it_is_being_read(self):
        self.window.viewport_page.return_value = 1
        self.read()
        self.window.show_passage.assert_not_called()

    def text_opened(self):
        reader = mock.Mock()
        self.scan._reader_on = lambda _host, _known: reader
        self.scan.build_text(None)
        return reader.jump_to_citing_place

    def test_its_text_opens_there_too(self):
        self.pages = [[]]           # a scan with no words to look through
        self.read()
        self.text_opened().assert_called_once()
        self.text_opened().assert_not_called()

    def test_its_text_keeps_the_page_gone_to_since(self):
        self.read()
        self.window.viewport_page.return_value = 0
        self.text_opened().assert_not_called()


if __name__ == "__main__":
    unittest.main()
