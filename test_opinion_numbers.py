"""CourtListener's numbers for opinions, at hand offline."""

import gzip
import os
import tempfile
import unittest
from unittest import mock

import opinion_numbers
import us_reports_cites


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


if __name__ == "__main__":
    unittest.main()
