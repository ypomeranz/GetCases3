"""Finding a case's scan by what the opinion being read says of itself."""

import unittest
from types import SimpleNamespace as NS
from unittest.mock import patch

import case_scan
from case_law_files import CaseLawPdfChoice, static_case_law_url
from case_scan import CaseScan
from citation_fakes import citation, copies
from google_scholar import Block, Span

SCHOLAR = "https://scholar.google.com/scholar_case?case=77"
US_SCAN = ("https://tile.loc.gov/storage-services/service/ll/usrep/usrep590/"
           "usrep590083/usrep590083.pdf")
URL = "https://court.test/opinion.pdf"
PAGES = b"%PDF-1", URL


class _App:
    """Finds *url* whenever it is asked, and *learns* so much of the case."""

    def __init__(self, url="", learns=None, saved=()):
        self.url, self.learns, self.saved = url, learns or {}, saved
        self.asked = []
        self._token_var = NS(get=lambda: "")

    def find_scan(self, client, item):
        self.asked.append(dict(item))
        item.update(self.learns)
        return self.url

    @property
    def opinions(self):
        return NS(get=lambda wait=True: NS(
            stored_citations=lambda sid: list(self.saved)))


class _Case(unittest.TestCase):
    def setUp(self):
        self.threads = []
        self.downloads = []
        self.looked, self.changes = [], 0
        for name, value in (
                ("threading", NS(Thread=lambda target, daemon: NS(
                    start=lambda: self.threads.append(target)))),
                ("shared_pdf_bytes", self.download),
                ("pages_can_be_shown", lambda: True),
                ("pdf_pane", NS(measure_pdf_pages=lambda data: "measured"))):
            patcher = patch.object(case_scan, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def download(self, url, **_known):
        self.downloads.append(url)
        return b"%PDF-1", url

    def changed(self):
        self.changes += 1

    def scan(self, app=None, item=None, facts=None, *, held=None, printed="",
             header=(), is_scotus=False):
        self.app = app or _App()
        return CaseScan(
            self.app, item or {},
            citation(facts or {"cite": "", "name": "Roe v. Wade"},
                     header_cites=header, is_scotus=is_scotus),
            held or copies(), lambda fn, *args: fn(*args),
            printed_cite=lambda: printed, changed=self.changed,
            looked=self.looked.append)

    def run_threads(self):
        while self.threads:
            self.threads.pop(0)()


class LookingTests(_Case):
    def test_it_is_found_and_downloaded_ahead(self):
        choice = CaseLawPdfChoice("1 F.2d 1", URL)
        scan = self.scan(_App(URL, {"_us_reports_cite": "410 U.S. 113",
                                    "_case_law_pdf_choices": [choice]}))
        scan.look()
        self.assertIsNone(scan.found)
        self.run_threads()
        self.assertEqual((scan.found, scan.url, scan.ready),
                         (True, URL, PAGES))
        self.assertEqual((scan.choices, scan.page_meta), ([choice], None))
        self.assertEqual(scan.us_cite(US_SCAN), "410 U.S. 113")
        self.assertEqual((self.looked, self.changes), ([True], 1))

    def test_it_is_looked_for_once(self):
        for url in (URL, ""):
            scan = self.scan(_App(url))
            scan.look()
            scan.look()
            self.run_threads()
            scan.look()
            self.run_threads()
            self.assertEqual(len(self.app.asked), 1, url)

    def test_a_case_without_one(self):
        scan = self.scan()
        scan.look()
        self.run_threads()
        self.assertEqual((scan.found, scan.ready, self.downloads),
                         (False, None, []))
        self.assertEqual(self.looked, [False])

    def test_a_finder_that_fails_found_nothing(self):
        scan = self.scan()
        self.app.find_scan = lambda *_a: 1 / 0
        scan.look()
        with patch("builtins.print"):
            self.run_threads()
        self.assertIs(scan.found, False)

    def test_the_download_can_wait_to_be_asked_for(self):
        scan = self.scan(_App(URL))
        scan.look(download=False)
        self.run_threads()
        self.assertEqual((scan.found, scan.ready, self.downloads),
                         (True, None, []))

    def test_a_scan_that_will_not_download_is_still_found(self):
        def refuses(_url, **_known):
            raise OSError("refused")

        scan = self.scan(_App(URL))
        scan.look()
        with patch.object(case_scan, "shared_pdf_bytes", refuses), \
                patch("builtins.print"):
            self.run_threads()
        self.assertEqual((scan.found, scan.url, scan.ready),
                         (True, URL, None))

    def test_pages_for_a_waiting_window_are_measured(self):
        scan = self.scan(_App(URL))
        scan.look(measure=True)
        self.run_threads()
        self.assertEqual(scan.page_meta, "measured")

    def test_one_opened_from_the_scan_has_it(self):
        scan = self.scan()
        scan.start_from(*PAGES)
        scan.look()
        self.assertEqual(self.threads, [])
        self.assertEqual((scan.shown, scan.ready, scan.found),
                         (PAGES, PAGES, True))

    def test_one_whose_address_is_known_is_not_looked_for(self):
        scan = self.scan()
        scan.expect(URL)
        scan.look()
        self.assertEqual((self.threads, scan.found, scan.url),
                         ([], True, URL))

    def test_the_opening_of_the_case_hands_over_what_it_finds(self):
        scan = self.scan()
        scan.expect()
        scan.look()
        self.assertEqual(self.threads, [])
        scan.receive(*PAGES, "its sizes", {"_us_reports_cite": "1 U.S. 1"})
        self.assertEqual((scan.ready, scan.page_meta, self.looked),
                         (PAGES, "its sizes", [True]))
        self.assertEqual(self.threads, [])

    def test_the_other_reports_are_found_afterwards(self):
        choices = [CaseLawPdfChoice(f"{n} F.2d 1", f"{URL}?{n}")
                   for n in (1, 2)]
        scan = self.scan(_App(URL, {"_case_law_pdf_choices": choices}))
        scan.expect()
        scan.receive(*PAGES, None, {"_other_reporters_unasked": True,
                                    "_case_law_pdf_choices": choices[:1]})
        self.assertEqual(scan.choices, choices[:1])
        self.run_threads()
        self.assertEqual((scan.choices, scan.ready), (choices, PAGES))
        self.assertEqual(self.changes, 2)

    def test_or_says_that_it_found_none(self):
        scan = self.scan(_App(URL))
        scan.expect()
        scan.look_after_all()
        self.run_threads()
        self.assertEqual((scan.found, len(self.app.asked)), (True, 1))

    def test_one_chosen_is_downloaded(self):
        came = []
        scan = self.scan()
        scan.fetch(URL, lambda *pair: came.append(pair), came.append)
        self.run_threads()
        self.assertEqual(came, [PAGES])
        with patch.object(case_scan, "shared_pdf_bytes",
                          lambda *_a, **_k: None):
            scan.fetch(URL, lambda *pair: came.append(pair), came.append)
            self.run_threads()
        self.assertEqual(
            came[1:], ["The source returned something that isn't a PDF."])


class RecordTests(_Case):
    """What the finders are told of the case."""

    def test_the_u_s_citation_leads_wherever_it_is_from(self):
        saved = _App(saved=["141 S.Ct. 2063", "594 U. S. 139"])
        for scan in (self.scan(saved, held=copies(url=SCHOLAR)),
                     self.scan(header=["141 S.Ct. 2063", "594 U. S. 139"]),
                     self.scan(item={"citation": ["141 S.Ct. 2063",
                                                  "594 U. S. 139"]})):
            record = scan.record()
            self.assertEqual(record["citation"],
                             ["594 U.S. 139", "141 S.Ct. 2063"])
            self.assertEqual(record["_us_reports_cite"], "594 U.S. 139")

    def test_one_known_already_stands(self):
        scan = self.scan(_App(saved=["1 U.S. 1"]),
                         {"_us_reports_cite": "594 U. S. 139"},
                         held=copies(url=SCHOLAR))
        self.assertEqual(scan.record()["_us_reports_cite"], "594 U.S. 139")

    def test_a_case_with_no_u_s_citation_names_none(self):
        record = self.scan(facts={"cite": "141 S. Ct. 2063"}).record()
        self.assertNotIn("_us_reports_cite", record)
        self.assertEqual(record["citation"], ["141 S. Ct. 2063"])

    def test_scholar_s_number_goes_along_to_save_what_is_learned(self):
        held = copies(url=SCHOLAR)
        self.assertEqual(self.scan(held=held).record()["scholar_id"], "77")
        self.assertNotIn("scholar_id", self.scan().record())

    def test_a_database_that_cannot_be_read_is_done_without(self):
        scan = self.scan(held=copies(url=SCHOLAR), facts={"cite": "1 X 1"})
        with patch.object(_App, "opinions", NS(get=lambda **_: 1 / 0)), \
                patch("builtins.print"):
            self.assertEqual(scan.record()["citation"], ["1 X 1"])

    def test_the_result_the_reader_was_opened_from_is_not_changed(self):
        item = {"citation": ["1 X 1"]}
        self.scan(item=item, header=["594 U. S. 139"]).record()
        self.assertEqual(item, {"citation": ["1 X 1"]})

    def test_the_caption_names_a_case_with_no_result_behind_it(self):
        self.assertEqual(self.scan().record()["caseName"], "Roe v. Wade")

    def test_a_supreme_court_opinion_dates_and_dockets_itself(self):
        blocks = [Block(kind="center", spans=[
            Span(text="No. 20–107. Decided June 23, 2021.")])]
        record = self.scan(item={"dateFiled": "2021-06-21"},
                           held=copies(blocks), is_scotus=True).record()
        self.assertEqual(
            (record["court_id"], record["dateFiled"], record["docketNumber"]),
            ("scotus", "2021-06-23", "20-107"))


class ReportTests(_Case):
    """Which report a scan's pages are numbered by."""

    def test_an_address_on_static_case_law_names_it(self):
        self.assertEqual(self.scan().reporter_cite(
            static_case_law_url("754 F.2d 898")), "754 F.2d 898")

    def test_a_u_s_reports_scan_is_of_the_case_s_u_s_citation(self):
        scan = self.scan(item={"citation": ["140 S. Ct. 1390",
                                            "590 U.S. 83"]})
        self.assertEqual(scan.reporter_cite(US_SCAN), "590 U.S. 83")

    def test_a_chosen_scan_is_of_the_report_it_was_offered_as(self):
        scan = self.scan()
        scan.choices = [CaseLawPdfChoice("1 F.2d 1", URL),
                        CaseLawPdfChoice("2 X 2", "https://x.test/2.pdf")]
        self.assertEqual(scan.reporter_cite(URL + "?page=3"), "1 F.2d 1")

    def test_what_the_pages_print_is_taken_over_the_address(self):
        self.assertEqual(self.scan(printed="606 U. S. 1").us_cite(URL),
                         "606 U.S. 1")

    def test_a_slip_opinion_is_not_the_bound_report(self):
        scan = self.scan(item={"_us_reports_cite": "590 U.S. 83"})
        self.assertEqual((scan.us_cite(US_SCAN), scan.us_cite(URL)),
                         ("590 U.S. 83", ""))


if __name__ == "__main__":
    unittest.main()
