"""Reading a case's scan, and matching the opinion's text to it."""

import unittest
from types import SimpleNamespace as NS
from unittest.mock import patch

import saved_pages
import scan_reading
from opinion_location import (
    OpinionLocationMap,
    PageBoundary,
    build_plain_text_source,
    build_text_source,
)
from saved_pages import SavedPages, scholar_id_of
from scan_reading import ScanReadings, cite_printed_on, read_scan, same_file

URL = "https://static.case.law/f2d/754/case-pdfs/0898-01.pdf"
PAGES = [[("w", (0, 0, 1, 1))]]


class _Threads:
    """threading.Thread, whose work waits until run()."""

    def __init__(self):
        self.waiting = []

    def Thread(self, target, args=(), daemon=False):
        return NS(start=lambda: self.waiting.append((target, args)))

    def run(self):
        while self.waiting:
            target, args = self.waiting.pop(0)
            target(*args)


class ReadScanTests(unittest.TestCase):
    def read(self, *, pages=PAGES, links=None, **known):
        def fails(*_args, **_known):
            raise ValueError("a page is damaged")

        links = {0: ["Miranda"]} if links is None else links
        with patch.object(scan_reading, "extract_pdf_text_and_style",
                          fails if pages is None
                          else lambda data, **_known: (pages, ["i"])), \
                patch.object(scan_reading,
                             "citation_links_from_visible_pdf_text",
                             fails if links == "bad"
                             else lambda *_a, **_known: (links, {0})), \
                patch.object(scan_reading, "federal_constitution_only_pages",
                             lambda found: ("federal", found)), \
                patch.object(scan_reading.slip_opinion, "detect_sections",
                             lambda pages, **_known: ["dissent"]), \
                patch("builtins.print"):
            return read_scan(b"%PDF", "u", **known)

    def test_all_that_a_scan_says(self):
        self.assertEqual(self.read(), {
            "url": "u", "pages": PAGES, "italics": ["i"],
            "links": {0: ["Miranda"]}, "quiet": {0},
            "sections": ["dissent"]})

    def test_a_state_court_s_constitution_is_its_own(self):
        self.assertEqual(self.read(state_court=True)["links"],
                         ("federal", {0: ["Miranda"]}))

    def test_a_document_that_is_no_case_has_only_text(self):
        read = self.read(is_case=False)
        self.assertEqual((read["pages"], read["links"], read["sections"]),
                         (PAGES, {}, []))

    def test_a_scan_without_words_has_nothing_to_look_through(self):
        self.assertEqual(self.read(pages=[[], []])["sections"], [])

    def test_what_cannot_be_read_does_not_lose_the_rest(self):
        self.assertEqual(self.read(pages=None)["pages"], [])
        read = self.read(links="bad")
        self.assertEqual((read["links"], read["sections"]), ({}, ["dissent"]))

    def test_the_citation_printed_on_the_pages(self):
        with patch.object(scan_reading.opinion_location,
                          "us_reports_cite_from_pdf",
                          lambda pages: "606 U.S. 1"):
            self.assertEqual(cite_printed_on(PAGES), "606 U.S. 1")
            self.assertEqual(cite_printed_on([[], []]), "")

    def test_one_file_s_addresses(self):
        self.assertTrue(same_file("https://X.org/a.pdf?s=1#p",
                                  "https://x.org/a.pdf"))
        self.assertFalse(same_file("https://x.org/a.pdf",
                                   "https://x.org/b.pdf"))


class ScanReadingsTests(unittest.TestCase):
    """Each scan is read once, whoever asks, and matched to every copy."""

    def setUp(self):
        self.threads = _Threads()
        self.reads, self.told = [], []
        self.sources = {"courtlistener": NS(native_cite="105 N.J. 95")}
        self.shown_url = URL
        self.matched = []

        def read(data, url, **_known):
            self.reads.append(url)
            return {"url": url, "pages": PAGES}

        def match(source, pages, **known):
            self.matched.append(known)
            return "map of", source

        for name, value in (
                ("threading", self.threads), ("read_scan", read),
                ("yield_to_ui", lambda: None),
                ("cite_printed_on", lambda pages: "606 U.S. 1")):
            patcher = patch.object(scan_reading, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        patcher = patch.object(scan_reading.opinion_location,
                               "align_opinion_locations", match)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.cite = "754 F.2d 898"
        self.readings = ScanReadings(
            lambda fn, *args: fn(*args), sources=lambda: dict(self.sources),
            cite_of=lambda url: self.cite, state_court=lambda: False,
            shown_url=lambda: self.shown_url,
            aligned=lambda maps, shown: self.told.append((dict(maps), shown)))

    def map(self, mode="courtlistener", url=""):
        found = self.readings.map_for(mode, url)
        return found and found[1]

    def test_a_scan_is_read_once_for_all_who_ask(self):
        came = []
        self.readings.show(b"%PDF", URL)
        self.readings.read(b"%PDF", URL, came.append)
        self.threads.run()
        self.readings.read(b"%PDF", URL, came.append)
        self.assertEqual(self.reads, [URL])
        self.assertEqual(len(came), 2)
        self.assertIs(came[0], came[1])

    def test_a_revised_file_at_the_same_address_is_read(self):
        self.readings.read(b"%PDF", URL)
        self.readings.read(b"%PDF longer", URL)
        self.threads.run()
        self.assertEqual(len(self.reads), 2)

    def test_the_text_is_matched_by_its_own_reporter(self):
        self.readings.show(b"%PDF", URL)
        self.threads.run()
        self.assertIs(self.map(), self.sources["courtlistener"])
        self.assertIs(self.map(url=URL + "?again"), self.map())
        self.assertIsNone(self.map(url="https://x.org/other.pdf"))
        self.assertEqual(self.matched[0]["native_cite"], "105 N.J. 95")
        self.assertEqual((self.matched[0]["pdf_cite"],
                          self.matched[0]["us_cite"]), ("754 F.2d 898", ""))
        self.assertEqual([shown for _maps, shown in self.told], [True])

    def test_a_scan_nothing_names_is_what_its_pages_say(self):
        self.cite = ""
        self.readings.show(b"%PDF", URL)
        self.threads.run()
        self.assertEqual(self.readings.printed_cite, "606 U.S. 1")
        self.assertEqual(self.matched[0]["us_cite"], "606 U.S. 1")

    def test_a_copy_that_comes_during_the_reading_is_matched_too(self):
        self.readings.show(b"%PDF", URL)
        self.sources["scholar"] = NS(native_cite="519 A.2d 820")
        self.threads.waiting[0][0]()        # read before scholar's was there
        del self.threads.waiting[0]
        self.threads.run()
        self.assertIs(self.map("scholar"), self.sources["scholar"])

    def test_so_is_one_that_comes_later_and_only_once(self):
        self.readings.show(b"%PDF", URL)
        self.threads.run()
        self.sources["scholar"] = NS(native_cite="519 A.2d 820")
        self.readings.align_new_copies()
        self.readings.align_new_copies()
        self.threads.run()
        self.readings.align_new_copies()
        self.assertEqual(self.threads.waiting, [])
        self.assertEqual(len(self.matched), 2)
        self.assertEqual(self.told[-1][1], True)

    def test_a_match_to_a_scan_not_on_show_says_so(self):
        self.readings.show(b"%PDF", URL)
        self.threads.run()
        self.shown_url = URL
        other = "https://x.org/other.pdf"
        self.readings.read(b"%PDF", other)
        self.threads.run()
        self.sources["scholar"] = NS(native_cite="")
        self.told.clear()
        self.readings.align_new_copies()
        self.threads.run()
        self.assertEqual([shown for _maps, shown in self.told],
                         [True, False])

    def test_another_reader_is_given_the_pages_but_not_the_maps(self):
        # An address in a map names its block by identity, and another
        # reader has parsed blocks of its own.
        self.readings.show(b"%PDF", URL)
        self.threads.run()
        given = self.readings.hand_over(URL)
        self.assertEqual((given["pages"], given["maps"]), (PAGES, {}))
        self.assertIsNotNone(self.map())
        self.assertIsNone(self.readings.hand_over("https://x.org/other.pdf"))

    def test_what_it_is_given_is_not_read_again(self):
        self.readings.take(b"%PDF", URL, {
            "pages": PAGES, "maps": {"courtlistener": ("map of", "theirs")}})
        self.readings.show(b"%PDF", URL)
        self.threads.run()
        self.assertEqual((self.reads, self.map()), ([], "theirs"))

    def test_one_who_fails_does_not_cost_the_others_theirs(self):
        came = []

        def fails(_reading):
            raise ValueError("the window is gone")

        self.readings.read(b"%PDF", URL, fails)
        self.readings.read(b"%PDF", URL, came.append)
        with patch("builtins.print"):
            self.threads.run()
        self.assertEqual((len(came), len(self.told)), (1, 1))


class SavedPagesTests(unittest.TestCase):
    """The U.S. Reports pages kept with an opinion stand in for its scan."""

    def setUp(self):
        self.threads = _Threads()
        patcher = patch.object(saved_pages, "threading", self.threads)
        patcher.start()
        self.addCleanup(patcher.stop)
        quiet = patch("builtins.print")
        quiet.start()
        self.addCleanup(quiet.stop)
        self.measured, self.came, self.kept = False, 0, []
        self.stored = None
        db = NS(stored_pagination=lambda sid: self.stored,
                save_pagination=lambda sid, pages: self.kept.append(
                    (sid, pages)) or True)
        self.app = NS(opinions=NS(get=lambda: db))
        block = NS(spans=[NS(text="Opening passage of the opinion. ",
                             page_marker=False, page=None)], kind="p")
        self.parts = [NS(blocks=[block], footnotes=[])]
        self.pages = SavedPages(
            self.app, lambda fn, *args: fn(*args),
            measured=lambda: self.measured, came=self._came)

    def _came(self):
        self.came += 1

    def look(self, found="a map", native="146 S. Ct. 1131", sid="7"):
        self.stored = {"cite": "608 U. S. 1"}
        with patch.object(saved_pages.opinion_location,
                          "pagination_from_json", lambda saved: saved), \
                patch.object(saved_pages.opinion_location,
                             "location_map_from_pagination",
                             lambda *_a, **_k: found and NS(
                                 copy_cite="608 U. S. 1")):
            self.pages.look(self.parts, sid, native)
            self.threads.run()

    def test_they_come_back_with_the_opinion(self):
        self.look()
        self.assertEqual(self.pages.map.copy_cite, "608 U. S. 1")
        self.assertEqual(self.came, 1)

    def test_they_are_looked_for_once_a_text(self):
        self.look()
        self.look()
        self.assertEqual(self.came, 1)
        self.pages.forget()
        self.assertIsNone(self.pages.map)
        self.look()
        self.assertEqual(self.came, 2)

    def test_not_for_a_text_that_prints_u_s_pages(self):
        self.look(native="608 U.S. 1")
        self.assertEqual(self.came, 0)

    def test_nor_for_one_scholar_does_not_number(self):
        self.look(sid="")
        self.assertEqual(self.came, 0)

    def test_nor_if_the_text_has_changed_since(self):
        self.look(found=None)
        self.assertEqual((self.came, self.pages.map), (0, None))

    def test_the_scan_s_own_match_outranks_them(self):
        self.measured = True
        self.look()
        self.assertEqual((self.came, self.pages.map), (0, None))

    def _match(self, *, ready=True):
        source = (build_text_source(self.parts) if ready
                  else build_plain_text_source("Text."))
        return OpinionLocationMap(
            source=source, anchors=(), boundaries=(PageBoundary(
                0, 1, 0, source.address_at(0), 1.0, False),),
            confidence=1.0, native_cite="", pdf_cite="608 U. S. 1",
            us_cite="608 U. S. 1", copy_ready=ready,
            copy_cite="608 U. S. 1" if ready else "",
            navigation_ready=True, pdf_page_count=1)

    def test_a_good_match_is_kept_and_takes_their_place(self):
        self.look()
        for _twice in range(2):
            self.pages.keep(self.parts, "7", self._match())
            self.threads.run()
        self.assertIsNone(self.pages.map)
        ((sid, pages),) = self.kept
        self.assertEqual((sid, pages["cite"]), ("7", "608 U. S. 1"))

    def test_what_is_too_coarse_to_cite_by_is_not_kept(self):
        self.pages.keep(self.parts, "7", self._match(ready=False))
        self.pages.keep(self.parts, "", self._match())
        self.pages.keep(self.parts, "7", None)
        self.threads.run()
        self.assertEqual(self.kept, [])

    def test_the_opinion_s_number(self):
        url = "https://scholar.google.com/scholar_case?case=42&q=x"
        self.assertEqual(scholar_id_of({"scholar_id": 7}, url), "7")
        self.assertEqual(scholar_id_of({}, url), "42")
        self.assertEqual(scholar_id_of({"scholar_url": url}), "42")
        self.assertEqual(scholar_id_of({"url": "https://x.org/1"}), "")


if __name__ == "__main__":
    unittest.main()
