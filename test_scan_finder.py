"""Finding a case's scan: the order the places are tried in, and what is
learned on the way.  Every site is a table of what it holds."""

import contextlib
import unittest
from types import SimpleNamespace as NS
from unittest import mock

import case_law_files
import case_records
import scan_finder
import us_reports_cites
import us_reports_pdf
import us_reports_scans
import web_session
from case_law_files import CaseLawPdfChoice
from scan_finder import find_scan

LOC, GOV_LINK, GOV_FILE = "https://loc/", "https://gov/link/", "https://gov/"
STORED = "https://storage.courtlistener.com/"


class _Site:
    """Answers for every address in ``holds``; one in ``down`` fails."""

    headers: dict = {}

    def __init__(self):
        self.holds, self.down, self.asked = set(), set(), []

    def head(self, url, **_how):
        self.asked.append(url)
        if url in self.down:
            self.down.discard(url)      # it is back the next time
            raise OSError("timed out")
        return NS(status_code=200 if url in self.holds else 404,
                  headers={"Content-Type": "application/pdf"})


class _Case(unittest.TestCase):
    def setUp(self):
        self.site = _Site()
        self.client = mock.Mock(_session=self.site)
        self.client.get_opinion.return_value = {}
        self.client.get_cluster.return_value = {}
        self.also = []          # citations its CourtListener record has
        self.choices = []
        self.slip = None
        self.record = None
        self.later = ""
        with contextlib.ExitStack() as patches:
            for module, name, value in (
                    (web_session, "anon_session", self.site),
                    (us_reports_scans, "us_reports_loc_url",
                     lambda cite: LOC + cite if " U.S. " in cite else None),
                    (us_reports_scans, "us_reports_govinfo_url",
                     lambda cite: ((GOV_LINK + cite, GOV_FILE + cite)
                                   if " U.S. " in cite else None)),
                    (us_reports_scans, "us_reports_page_opinions",
                     lambda *_a: []),
                    (us_reports_pdf, "extract_citation", lambda _cite: None),
                    (us_reports_pdf, "has_volume", lambda _volume: False),
                    (case_records, "gather_all_citations",
                     lambda _client, item: [*(item.get("citation") or []),
                                            *self.also]),
                    (scan_finder, "us_reports_cite_via_courtlistener",
                     lambda *_a: ""),
                    (case_law_files, "case_law_page_cases", lambda _cite: []),
                    (case_law_files, "case_law_pdf_choices_for_cites",
                     lambda _cites, expected_name: self.choices),
                    (case_records, "scotus_slip_pdf_url",
                     lambda *_a: self.slip),
                    (case_records, "courtlistener_pdf_fallback_item",
                     lambda *_a: self.record),
                    (us_reports_cites, "late_scotus_us_reports_cite",
                     lambda *_a: self.later),
                    (scan_finder, "shared_pdf_bytes", self.download),
                    (scan_finder, "shared_pdf_answer", lambda _url: False)):
                patches.enter_context(mock.patch.object(module, name, value))
            patches.enter_context(mock.patch("builtins.print"))
            self.addCleanup(patches.pop_all().close)

    def download(self, url, **_how):
        self.site.asked.append(url)
        return (b"%PDF", url) if url in self.site.holds else None

    def find(self, *cites, court="scotus", holds=(), **known):
        self.item = {"citation": list(cites), "court_id": court, **known}
        self.site.holds = set(holds)
        return find_scan(self.client, self.item)


class OfficialTests(_Case):
    def test_the_library_leads_through_501_and_govinfo_after(self):
        for cite, first in (("410 U.S. 113", LOC), ("536 U.S. 101", GOV_LINK)):
            self.assertEqual(
                self.find(cite, holds=[LOC + cite, GOV_LINK + cite]),
                first + cite)
            self.assertEqual(self.item["_us_reports_cite"], cite)

    def test_each_stands_behind_the_other(self):
        for cite, only in (("410 U.S. 113", GOV_FILE), ("536 U.S. 101", LOC)):
            self.assertEqual(self.find(cite, holds=[only + cite]), only + cite)

    def test_a_scan_no_site_has_is_asked_about_once(self):
        # The U.S. citation comes first by itself, then among the others.
        self.also = ["410 U.S. 113", "410 U. S. 113", "93 S. Ct. 705"]
        self.assertIsNone(self.find("410 U.S. 113",
                                    _us_reports_cite="410 U.S. 113"))
        self.assertEqual(self.site.asked.count(GOV_FILE + "410 U.S. 113"), 1)

    def test_unless_a_site_did_not_answer(self):
        self.site.down = {GOV_LINK + "536 U.S. 101"}
        self.assertEqual(
            self.find("536 U.S. 101", _us_reports_cite="536 U.S. 101",
                      holds=[GOV_LINK + "536 U.S. 101"]),
            GOV_LINK + "536 U.S. 101")

    def test_what_is_learned_is_saved_with_the_opinion(self):
        saved = mock.Mock(**{"stored_citations.return_value":
                             ["410 U.S. 113"]})
        self.site.holds = {LOC + "410 U.S. 113"}
        item = {"citation": "93 S. Ct. 705", "scholar_id": "77"}
        self.assertEqual(find_scan(None, item, opinions=lambda: saved),
                         LOC + "410 U.S. 113")
        self.assertEqual(item["citation"], ["93 S. Ct. 705", "410 U.S. 113"])
        saved.save_parallel_citation.assert_called_once_with(
            "77", "410 U.S. 113")


class OtherCourtTests(_Case):
    CITE = "754 F.2d 898"

    def test_static_case_law_s_scans_are_all_kept(self):
        self.choices = [CaseLawPdfChoice(self.CITE, "https://cl/1.pdf"),
                        CaseLawPdfChoice("1 X 1", "https://cl/2.pdf")]
        self.assertEqual(self.find(self.CITE, court="ca9"),
                         "https://cl/1.pdf")
        self.assertEqual(self.item["_case_law_pdf_choices"], self.choices)

    def test_courtlistener_s_copy_comes_before_the_court_s_address(self):
        known = {"id": 5, "download_url": "https://ct.gov/1.pdf"}
        both = [STORED + "pdf/5.pdf", "https://ct.gov/1.pdf"]
        self.client.get_opinion.return_value = {"local_path": "pdf/5.pdf"}
        self.assertEqual(
            self.find(self.CITE, court="ca9", holds=both, **known), both[0])
        self.assertEqual(
            self.find(self.CITE, court="ca9", holds=both[1:], **known),
            both[1])

    def test_then_the_case_s_other_opinions(self):
        self.client.get_cluster.return_value = {
            "sub_opinions": ["one", "two"], "filepath_pdf_harvard": "h.pdf"}
        self.client._get_url.side_effect = lambda address, _fields: {
            "local_path": f"pdf/{address}.pdf"}
        holds = [STORED + "pdf/two.pdf", STORED + "h.pdf"]
        for left in (holds, holds[1:]):
            self.assertEqual(
                self.find(self.CITE, court="ca9", cluster_id=9, holds=left),
                left[0])

    def test_the_supreme_court_s_archive_is_not_for_them(self):
        self.slip = "https://supremecourt.gov/1.pdf"
        self.assertIsNone(self.find(self.CITE, court="ca9"))


class LastResortTests(_Case):
    CITE = "140 S. Ct. 1390"

    def test_a_fuller_record_is_searched_the_same_way(self):
        self.record = {"citation": ["590 U.S. 83"], "court_id": "scotus"}
        self.assertEqual(
            self.find(self.CITE, holds=[GOV_LINK + "590 U.S. 83"]),
            GOV_LINK + "590 U.S. 83")
        self.assertEqual(self.item["_us_reports_cite"], "590 U.S. 83")

    def test_but_not_for_a_fuller_one_still(self):
        self.record = {"citation": [self.CITE], "court_id": "scotus"}
        with mock.patch.object(
                case_records, "courtlistener_pdf_fallback_item",
                return_value=self.record) as asked:
            self.assertIsNone(self.find(self.CITE))
        asked.assert_called_once()

    def test_a_citation_later_opinions_use(self):
        self.later = "590 U.S. 83"
        self.assertEqual(
            self.find(self.CITE, holds=[GOV_LINK + "590 U.S. 83"]),
            GOV_LINK + "590 U.S. 83")

    def test_no_token_and_no_scholar_are_done_without(self):
        self.assertIsNone(find_scan(
            None, {"citation": [self.CITE], "id": 5, "cluster_id": 9},
            scholar=lambda: 1 / 0))


if __name__ == "__main__":
    unittest.main()
