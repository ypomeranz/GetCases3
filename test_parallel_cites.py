"""A case cited to a reporter static.case.law did not scan, found by the
citation it has it by."""

import gzip
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import brief_library
import case_law_files
import case_records
import parallel_cites
import printed_record
import source_texts
from case_law_files import CaseLawTextRecord

sys.path.insert(0, str(Path(__file__).resolve().parent / "tools"))
import build_parallel_cites  # noqa: E402

NYS, AD = "546 N.Y.S.2d 234", "154 A.D.2d 456"


class _ListCase(unittest.TestCase):
    CASES = {("nys2d", "546", 230): ("A.D.2d", "154", 450),
             ("nys2d", "546", 234): ("A.D.2d", "154", 456),
             ("nys2d", "546", 300): ("Misc. 2d", "145", 9),
             ("nys2d", "546", 310): ("A.D.2d", "155", 2),
             ("nys2d", "547", 1): ("A.D.2d", "154", 900)}

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        self.listed(self.CASES)
        for patcher in (mock.patch("sys._MEIPASS", folder.name, create=True),
                        mock.patch("builtins.print")):
            patcher.start()
            self.addCleanup(patcher.stop)
        self.forget()
        self.addCleanup(self.forget)

    def listed(self, cases):
        (self.folder / parallel_cites.FILENAME).write_bytes(
            gzip.compress(parallel_cites.written(cases).encode("ascii")))

    @staticmethod
    def forget():
        parallel_cites._volume.cache_clear()
        parallel_cites._held.cache_clear()


class ListTests(_ListCase):
    def test_each_case_has_its_own(self):
        for (_key, volume, page), (reporter, its, at) in self.CASES.items():
            self.assertEqual(
                parallel_cites.parallel_cite(f"{volume} N.Y.S.2d {page}"),
                f"{its} {reporter} {at}")
        self.assertEqual(parallel_cites.parallel_cite("546 N. Y. S. 2d 234"),
                         AD)

    def test_there_is_none_of_what_is_not_listed(self):
        for cite in ("", None, "Roe v. Wade", "546 N.Y.S.2d 235",
                     "548 N.Y.S.2d 234", AD):
            self.assertEqual(parallel_cites.parallel_cite(cite), "")

    def test_no_list_is_no_citations(self):
        os.remove(self.folder / parallel_cites.FILENAME)
        self.assertEqual(parallel_cites.parallel_cite(NYS), "")


class LookupTests(_ListCase):
    """static.case.law is asked by the citation it has the case by."""

    DATA = {"name_abbreviation": "Smith v. Jones", "name": "Smith v. Jones",
            "decision_date": "1989-10-02", "first_page": "456",
            "last_page": "460", "citations": [{"cite": AD}],
            "court": {"name_abbreviation": "N.Y. App. Div."}}

    def setUp(self):
        super().setUp()
        for name, answer in (
                ("case_law_metadata", self.DATA),
                ("case_law_page_cases", [mock.Mock(name="Smith v. Jones")])):
            patcher = mock.patch.object(
                case_law_files, name, side_effect=lambda cite, answer=answer:
                answer if cite == AD else type(answer)())
            patcher.start()
            self.addCleanup(patcher.stop)

    def test_the_case_s_record(self):
        record = printed_record.printed_record(NYS, "Smith v. Jones", "1989")
        self.assertEqual(record["citation"], [AD, NYS])
        self.assertTrue(record[printed_record.ALL_CITES])
        self.assertIsNone(printed_record.printed_record(NYS, "Doe v. Roe"))

    def test_courtlistener_need_not_be_asked(self):
        client = mock.Mock()
        item = case_records.cited_case_item(client, NYS, "Smith v. Jones")
        self.assertEqual(item["citation"], [AD, NYS])
        self.assertEqual(client.mock_calls, [])

    def test_with_no_record_both_are_still_to_try(self):
        item = case_records.cited_case_item(None, NYS, "Doe v. Roe")
        self.assertEqual(item["citation"], [NYS, AD])

    def test_its_text(self):
        def text(cite, _name=""):
            return CaseLawTextRecord(
                item={"citation": [AD]}, citation=cite,
                text="The order is affirmed.", json_url="https://static.case.law/ad2d/"
                "154/cases/0456-01.json") if cite == AD else None

        with mock.patch.object(case_law_files, "case_law_text_for_cite",
                               side_effect=text):
            source = source_texts.case_law_text_source([NYS], "Smith v. Jones")
        self.assertEqual(source.item["citation"], [AD, NYS])

    def test_its_scan(self):
        with mock.patch.object(source_texts, "case_law_named_url",
                               side_effect=lambda _cite, url, _name: url), \
                mock.patch.object(case_law_files, "case_law_listed_url",
                                  side_effect=lambda _cite, url: url):
            self.assertEqual(
                source_texts.scan_urls_for_cite(NYS, "Smith v. Jones"),
                ["https://static.case.law/ad2d/154/case-pdfs/0456-01.pdf"])

    def test_a_citation_in_a_brief(self):
        record = brief_library.Library._in_the_report(NYS)
        self.assertIn("Smith v. Jones", record.names)
        self.assertEqual(record.years, ["1989"])
        # Its pages are the other report's, and no test of those cited.
        self.assertFalse(record.first)


class BuildingTests(_ListCase):
    ROWS = {
        "opinion-clusters": [
            ["1", "1989-10-02", "", ""], ["2", "1960-01-05", "", ""],
            ["3", "1985-01-05", "", ""], ["4", "1990-01-05", "", ""],
            ["5", "1990-01-05", "", ""], ["6", "1990-01-05", "", ""]],
        "citations": [
            ["546", "N.Y.S.2d", "234", "1"], ["154", "A.D.2d", "456", "1"],
            ["1989", "N.Y. App. Div. LEXIS", "7", "1"],
            # The North Eastern is there from 1978.
            ["160", "N.E.2d", "10", "2"], ["340", "Mass.", "5", "2"],
            ["480", "N.E.2d", "10", "3"], ["395", "Mass.", "5", "3"],
            # Two cases on a page, and one without a citation it has.
            ["550", "N.Y.S.2d", "1", "4"], ["157", "A.D.2d", "1", "4"],
            ["550", "N.Y.S.2d", "1", "5"], ["157", "A.D.2d", "2", "5"],
            ["551", "N.Y.S.2d", "1", "6"]]}

    def test_what_is_listed(self):
        with mock.patch.object(build_parallel_cites.courtlistener, "_rows",
                               self.ROWS.get), \
                mock.patch.object(build_parallel_cites, "OUT",
                                  self.folder / parallel_cites.FILENAME):
            build_parallel_cites.build()
        self.forget()
        self.assertEqual(
            {cite: parallel_cites.parallel_cite(cite) for cite in (
                NYS, "160 N.E.2d 10", "480 N.E.2d 10", "550 N.Y.S.2d 1",
                "551 N.Y.S.2d 1")},
            {NYS: AD, "160 N.E.2d 10": "340 Mass. 5", "480 N.E.2d 10": "",
             "550 N.Y.S.2d 1": "", "551 N.Y.S.2d 1": ""})


if __name__ == "__main__":
    unittest.main()
