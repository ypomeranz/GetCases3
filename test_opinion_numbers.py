"""CourtListener's numbers for opinions, at hand offline."""

import gzip
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import opinion_numbers
import us_reports_cites

sys.path.insert(0, str(Path(__file__).resolve().parent / "tools"))
import build_opinion_numbers  # noqa: E402


class OpinionNumbersTests(unittest.TestCase):
    VOLUMES = {("us", 410): {113: [108713], 179: [108714, 9425157, 9425158]},
               ("us", 41): {113: [5]},
               ("f3d", 872): {578: [4207372]}}

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        keys = {opinion_numbers.key_of(cite)[0]: reporter for cite, reporter
                in (("1 U.S. 1", "us"), ("1 F.3d 1", "f3d"))}
        volumes = {(key, vol): pages for (reporter, vol), pages
                   in self.VOLUMES.items() for key, short in keys.items()
                   if short == reporter}
        with gzip.open(os.path.join(folder.name, opinion_numbers.FILENAME),
                       "wt") as out:
            out.write(opinion_numbers.written(volumes))
        patcher = mock.patch("sys._MEIPASS", folder.name, create=True)
        patcher.start()
        self.addCleanup(patcher.stop)
        opinion_numbers._volume.cache_clear()
        self.addCleanup(opinion_numbers._volume.cache_clear)

    def test_the_opinions_at_a_citation(self):
        find = opinion_numbers.opinion_numbers
        self.assertEqual(find(["410 U.S. 113"]), (108713,))
        self.assertEqual(find(["410 U. S. 179"]), (108714, 9425157, 9425158))
        self.assertEqual(find(["41 U.S. 113"]), (5,))
        self.assertEqual(find(["872 F. 3d 578"]), (4207372,))

    def test_whichever_citation_is_known(self):
        self.assertEqual(opinion_numbers.opinion_numbers(
            ["", "No. 70-18", "93 S. Ct. 705", "410 U.S. 113"]), (108713,))

    def test_none_that_is_not_known(self):
        for cites in ([], ["410 U.S. 114"], ["411 U.S. 113"], ["Roe v. Wade"],
                      ["410 F.2d 113"]):
            self.assertEqual(opinion_numbers.opinion_numbers(cites), ())

    def test_no_file_is_no_numbers(self):
        with mock.patch("sys._MEIPASS", "/nowhere"), \
                mock.patch("builtins.print"):
            self.assertEqual(
                opinion_numbers.opinion_numbers(["410 U.S. 113"]), ())

    def test_courtlistener_is_not_asked_for_them(self):
        client = mock.Mock()
        self.assertEqual(us_reports_cites.cited_opinion_ids(
            client, {"citation": ["410 U.S. 113"]}, "Roe v. Wade", ""),
            [108713])
        self.assertEqual(client.mock_calls, [])


class BuildingTests(unittest.TestCase):
    """What is made of CourtListener's files."""

    CASES = [("Ramos v. Louisiana", "2020",
              ["590 U.S. 83", "140 S. Ct. 1390", "206 L. Ed. 2d 583"]),
             ("Doe v. Roe", "1990", ["900 F.2d 1"]),
             ("Hall v. Wall", "1991", ["900 F.2d 5"]),
             ("Ball v. Mall", "1991", ["900 F.2d 5"])]
    ROWS = {
        "citations": [["590", "U.S.", "83", "1"], ["140", "S. Ct.", "1390", "2"],
                      ["206", "L. Ed. 2d", "583", "3"],
                      ["900", "F.2d", "1", "4"], ["900", "F.2d", "1", "5"],
                      ["900", "F.2d", "5", "6"]],
        "opinion-clusters": [
            ["1", "2020-04-20", "Ramos v. Louisiana", ""],
            ["2", "2020-04-20", "Ramos v. Louisiana", "RAMOS v. LOUISIANA"],
            ["3", "2020-04-20", "Smith v. Jones", ""],
            ["4", "1990-01-02", "Doe v. Roe", ""],
            ["5", "1990-01-02", "Doe v. Roe", ""],
            ["6", "1991-01-02", "Hall v. Wall", ""]],
        "opinions": [[str(10 * n), "010combined", str(n)]
                     for n in range(1, 7)]}

    def test_a_case_there_twice_has_the_numbers_of_both(self):
        with tempfile.TemporaryDirectory() as folder, \
                mock.patch.multiple(
                    build_opinion_numbers, listed=lambda: self.CASES,
                    _rows=self.ROWS.get,
                    OUT=Path(folder) / opinion_numbers.FILENAME), \
                mock.patch("sys._MEIPASS", folder, create=True), \
                mock.patch("builtins.print"):
            build_opinion_numbers.build()
            opinion_numbers._volume.cache_clear()
            self.addCleanup(opinion_numbers._volume.cache_clear)

            def at(cite):
                return opinion_numbers.opinion_numbers([cite])

            self.assertEqual(at("590 U.S. 83"), (10, 20))
            self.assertEqual(at("140 S. Ct. 1390"), (10, 20))
            self.assertEqual(at("206 L. Ed. 2d 583"), ())   # another case's
            self.assertEqual(at("900 F.2d 1"), (40, 50))
            self.assertEqual(at("900 F.2d 5"), ())          # one of two


if __name__ == "__main__":
    unittest.main()
