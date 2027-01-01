"""A committee report is found where there is a copy, and the part cited.

GovInfo files H.R. Rep. No. 104-469, which Demore v. Kim cites at 123, in
four parts, one from each committee that reported; its link service answers
"More than one results were found", and the reader was left at that page.
It leads who asks for the second part of H.R. Rep. No. 103-8 to its first.
"""

import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import browser_links
import leghist_fetch as lf
import legislative_history as lh
import open_links

PKG = "https://www.govinfo.gov/content/pkg/"
SEVERAL = "Problem Detected More than one results were found for the search."
NONE = "Problem Detected No Results Found for Search Criteria."


def _serial(name):
    return f"{PKG}SERIALSET-{name}/pdf/SERIALSET-{name}.pdf"


class _Answer:
    def __init__(self, status=200, text="", location="", data=None):
        self.status_code, self.text, self._data = status, text, data
        self.headers = {"Location": location} if location else {}

    def json(self):
        return self._data


class _Web:
    """GovInfo and the Internet Archive, by the ends of their addresses."""

    def __init__(self, **answers):
        self.answers, self.asked = answers, []

    def get(self, url, **_kw):
        self.asked.append(url)
        if "/link/" in url:
            return self._said("link")
        if "/metadata/pkg/" in url:
            return self._said("mods")
        if "advancedsearch" in url:
            return _Answer(data={"response": {"docs": self.answers.get("archive", [])}})
        if "archive.org/metadata" in url:
            return _Answer(data={"files": self.answers["files"]})
        return _Answer(403, "")

    def post(self, url, **kw):
        self.asked.append(kw["json"]["query"])
        return _Answer(data={"resultSet": [
            {"line1": a, "line2": b, "fieldMap": {"url": u}}
            for a, b, u in self.answers.get("listed", [])]})

    def _said(self, what):
        said = self.answers.get(what, _Answer(400, NONE))
        if isinstance(said, Exception):
            raise said
        return said


class FindTests(unittest.TestCase):

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.lengths = {}
        for patch in (
                mock.patch.object(lf, "CACHE_DIR", Path(self.tmp.name)),
                mock.patch.object(lf, "on_step", None),
                mock.patch.object(lf.pdf_range, "open_url", self._opened)):
            patch.start()
            self.addCleanup(patch.stop)

    def _opened(self, url, **_kw):
        return mock.Mock(page_count=lambda: self.lengths[url])

    def find(self, web, **spec):
        with mock.patch.object(lf, "_session", return_value=web):
            return lf.find(lh.make_spec(src="rpt", **spec))

    def _four_parts(self):
        base = f"{PKG}CRPT-104hrpt469"
        mods = "".join(
            f'<url>{base}/pdf/CRPT-104hrpt469-pt{n}.pdf</url>'
            f'<url>{base}/html/CRPT-104hrpt469-pt{n}.htm</url>' for n in (3, 1, 2, 1))
        self.lengths = {f"{base}/pdf/CRPT-104hrpt469-pt{n}.pdf": size
                        for n, size in ((1, 550), (2, 5), (3, 63))}
        return _Web(link=_Answer(400, SEVERAL), mods=_Answer(200, mods))

    def test_a_report_in_parts_is_opened_at_the_part_with_the_page(self):
        copy = self.find(self._four_parts(), ch="h", cong=104, num=469,
                         pin="123", year=1995)
        self.assertEqual(copy.url, f"{PKG}CRPT-104hrpt469/pdf/"
                         "CRPT-104hrpt469-pt1.pdf#page=123")
        self.assertEqual(copy.title, "H.R. Rep. No. 104-469, pt. 1, at 123 (1995)")
        self.assertEqual(copy.note, "GovInfo has this in 3 parts. This is part 1.")

    def test_a_part_cited_is_the_part_opened(self):
        copy = self.find(self._four_parts(), ch="h", cong=104, num=469, part=3)
        self.assertTrue(copy.url.endswith("-pt3.pdf"))
        self.assertEqual(copy.note, "")

    def test_a_sheet_of_errata_is_no_part(self):
        base = f"{PKG}CRPT-104hrpt651/pdf/CRPT-104hrpt651"
        web = _Web(link=_Answer(400, SEVERAL), mods=_Answer(
            200, f"<url>{base}er-ERRATA.pdf</url><url>{base}.pdf</url>"))
        copy = self.find(web, ch="h", cong=104, num=651)
        self.assertEqual((copy.url, copy.note), (base + ".pdf", ""))

    def test_the_link_service_is_taken_at_its_word_for_one_report(self):
        url = f"{PKG}CRPT-104srpt249/pdf/CRPT-104srpt249.pdf"
        web = _Web(link=_Answer(302, location=url))
        self.assertEqual(self.find(web, ch="s", cong=104, num=249, pin="7").url,
                         url + "#page=7")
        self.assertEqual(len(web.asked), 1)

    def test_another_part_is_not_the_part_cited(self):
        first = _serial("14193_00_00-009-0008-0001")
        listed = [("H. Rept. 103-8 - Family and Medical Leave Act of 1993. Part 1",
                   "No. 14193 - House Reports. 1993.", first)]
        web = _Web(link=_Answer(302, location=first), listed=listed)
        self.assertEqual(self.find(web, ch="h", cong=103, num=8, part=1).url, first)
        with self.assertRaises(lf.Unavailable):
            self.find(web, ch="h", cong=103, num=8, part=2)

    def test_two_reports_of_one_number_are_told_apart_by_year(self):
        # The House began its numbers again each session.
        listed = [
            ("H. Doc. 26-74 - Appropriations", "January 25, 1841.",
             _serial("00383_00_00-055-0074-0000")),
            ("H. Rept. 26-74 - Asylum -- military.", "January 7, 1841.",
             _serial("00388_00_00-075-0074-0000")),
            ("H. Rept. 26-74 - John L. Bowman et al.", "March 3, 1840.",
             _serial("00370_00_00-075-0074-0000"))]
        web = _Web(link=_Answer(400, SEVERAL), listed=listed)
        self.assertEqual(self.find(web, ch="h", cong=26, num=74, year=1841).url,
                         listed[1][2])
        copy = self.find(web, ch="h", cong=26, num=74)
        self.assertEqual(copy.url, listed[2][2])
        self.assertIn("has 2 of that number. This is H. Rept. 26-74 - John L.",
                      copy.note)

    def test_the_archives_file_of_the_part(self):
        files = [{"name": f"14010_hrp485-{n}_from_1_to_9.pdf"} for n in (1, 2, 3)]
        web = _Web(archive=[{"identifier": "ada", "title":
                             "House Report 101-485: Americans with Disabilities Act Parts 1-4"}],
                   files=files)
        self.assertEqual(self.find(web, ch="h", cong=101, num=485, part=2).url,
                         "https://archive.org/download/ada/14010_hrp485-2_from_1_to_9.pdf")

    def test_a_site_that_cannot_be_asked_is_not_said_to_lack_it(self):
        for said in (OSError("no route"), _Answer(503)):
            with self.assertRaises(lf.Unasked) as ctx:
                self.find(_Web(link=said), ch="h", cong=104, num=469)
            self.assertEqual(ctx.exception.browser_url,
                             "https://www.govinfo.gov/app/details/CRPT-104hrpt469")
        with self.assertRaises(lf.Unavailable) as ctx:
            self.find(_Web(), ch="s", cong=94, num=1011)
        self.assertNotIsInstance(ctx.exception, lf.Unasked)

    def test_what_is_read_is_the_same_copy(self):
        web = self._four_parts()
        with mock.patch.object(lf, "_session", return_value=web), \
                mock.patch.object(lf, "_get_pdf", side_effect=lambda u: (b"%PDF", u)), \
                mock.patch.object(lf, "_page_count", return_value=550), \
                mock.patch.object(lf, "_find_printed_page", return_value=127):
            pages = lf.fetch(lh.make_spec(src="rpt", ch="h", cong=104, num=469, pin="123"))
        self.assertTrue(pages.source_url.endswith("-pt1.pdf"))
        self.assertEqual((pages.index, pages.title),
                         (127, "H.R. Rep. No. 104-469, pt. 1, at 123"))
        self.assertIn("part 1", pages.note)


class RecordTests(unittest.TestCase):
    """GovInfo has no copy of H.R. Conf. Rep. No. 94-1733; the
    Congressional Record prints it."""

    DAY = lh.Granule(122, 33475, 33658, "X", "1976-09-29",
                     "GPO-CRECB-1976-pt26/pdf/GPO-CRECB-1976-pt26-1-2.pdf")

    def setUp(self):
        for patch in (
                mock.patch.object(lh, "_CONFERENCE", {
                    (94, "h", 1733): ("122", "33658", "33475", "1976-09-29",
                                      self.DAY.path)}),
                mock.patch.object(lf, "on_step", None),
                mock.patch.object(lf, "_ask_link", return_value=("", False)),
                mock.patch.object(lf, "_internet_archive", return_value=()),
                mock.patch.object(lf, "_hathitrust", return_value="")):
            patch.start()
            self.addCleanup(patch.stop)

    def spec(self, **more):
        return lh.make_spec(src="rpt", ch="h", cong=94, num=1733, **more)

    def test_the_record_is_read_where_the_report_is_not_to_be_had(self):
        with mock.patch.object(lf, "_cut", return_value=(b"%PDF", 184)) as cut:
            pages = lf.fetch(self.spec(pin="70", year=1976, conf=True))
        # Page 184 of the day's PDF, and enough after it to reach page 70.
        cut.assert_called_once_with(self.DAY.url, 183, 226)
        self.assertEqual(pages.index, 0)
        self.assertEqual(pages.title, "H.R. Rep. No. 94-1733 (1976) (Conf. Rep.), "
                         "as printed at 122 Cong. Rec. 33658 (1976)")
        self.assertIn("page 70 of the report is further on", pages.note)
        self.assertEqual(pages.source_url, self.DAY.url + "#page=184")

    def test_a_phone_is_sent_to_those_pages_alone(self):
        copy = lf.find(self.spec())
        self.assertEqual(copy.url, self.DAY.url + "#page=184&pages=184-209")
        with mock.patch.object(lf, "_cut", return_value=(b"%PDF", 184)) as cut:
            self.assertEqual(lf.linked_pages(copy.url), b"%PDF")
            cut.assert_called_once_with(self.DAY.url, 183, 208, whole_ok=False)
            self.assertIsNone(lf.linked_pages(self.DAY.url + "#page=184"))
            cut.side_effect = lf.Unavailable("x")
            self.assertIsNone(lf.linked_pages(copy.url))

    def test_a_copy_of_the_report_comes_first(self):
        with mock.patch.object(lf, "_ask_link", return_value=("https://g/a.pdf", False)):
            self.assertEqual(lf.find(self.spec()).url, "https://g/a.pdf")

    def test_the_browser_is_sent_to_the_page_it_begins_on(self):
        self.assertEqual(lf.browser_url(self.spec()), self.DAY.url + "#page=184")

    def test_the_senates_report_of_the_number_is_another(self):
        self.assertIsNone(lh.conference_page(dict(src="rpt", ch="s", cong=94, num=1733)))
        self.assertIsNone(lh.conference_page(dict(src="doc", ch="h", cong=94, num=1733)))


class IndexTests(unittest.TestCase):
    """How tools/build_conference_index.py reads the Record."""

    @classmethod
    def setUpClass(cls):
        sys.path.insert(0, str(Path(__file__).resolve().parent / "tools"))
        cls.addClassCleanup(sys.path.pop, 0)
        import build_conference_index
        cls.build = build_conference_index

    def test_a_history_says_where_a_report_was_submitted(self):
        said = ("Conferees appointed, 31274.-Conf erence re-\n port <H. Rept. 94-1733), "
                "submitted in the House and agreed to, 33658, 34225.-Conference report "
                "submitted in the Senate and agreed to, 33813.-Examined and signed, 35079.")
        self.assertEqual(self.build.entries(122, [said]),
                         [(94, "h", 1733, [33658, 34225, 33813])])
        self.assertEqual(self.build.entries(102, [
            "Conference report (No. 2287) submitted in House and agreed to, 11640.-Exa"]),
            [(0, "h", 2287, [11640])])

    def test_the_page_that_prints_it_has_its_terms(self):
        met = ("CONFERENCE REPORT (H. REPT. No. 94-1733) The committee of conference on "
               "the disagreeing votes of the two Houses having met, have agreed to recommend "
               "and do recommend to their respective Houses ")
        self.assertEqual(self.build.printed(met + "as follows: That the House", "", 1733), 5)
        self.assertEqual(self.build.printed(met + "as follows: That the House", "", 648), 4)
        # Though the page has a message from the Senate of it first.
        message = ("A message that the Senate agrees to the report of the committee of "
                   "conference on the disagreeing votes of the two Houses. " + "x " * 1500)
        self.assertEqual(self.build.printed(message + met, "", 1733), 5)
        self.assertEqual(self.build.printed(message, "", 1733), 2)
        # A page that presents it, and says where it is.
        read = met.partition(") ")[2] + ("this report, signed by all of the conferees. (The conference report "
                      "is printed in the RECORD of March 23, 1976 beginning at page 7677.)")
        self.assertEqual(self.build.printed(read, "", 1733), 0)
        self.assertEqual(self.build.elsewhere(read, 122, "1976-03-25"),
                         [7677, "1976-03-23"])
        self.assertEqual(self.build.elsewhere(
            "(For conference report, see House proceedings of tomorrow).", 102, "1956-07-24"),
            ["1956-07-25"])


class BrowserTests(unittest.TestCase):
    SPEC = lh.make_spec(src="rpt", ch="h", cong=104, num=469, pin="123")

    def test_a_link_goes_to_the_page_that_lists_the_parts(self):
        self.assertEqual(browser_links.browser_url(("leghist", self.SPEC)),
                         "https://www.govinfo.gov/app/details/CRPT-104hrpt469")

    def test_the_browser_is_sent_to_the_copy_found(self):
        opened = []
        with mock.patch.object(lf, "find", return_value=mock.Mock(url="https://a/b.pdf")), \
                mock.patch.object(open_links.webbrowser, "open", opened.append), \
                mock.patch.object(open_links.threading, "Thread",
                                  lambda target, daemon: mock.Mock(start=target)):
            open_links.open_citation_in_browser(("leghist", self.SPEC))
        self.assertEqual(opened, ["https://a/b.pdf"])


class ReadingTests(unittest.TestCase):

    def read(self, text):
        return [{k: v for k, v in lh.parse_spec(spec).items() if k != "src"}
                for _s, _e, spec in lh.iter_cites(text)]

    def test_a_part_in_parentheses(self):
        self.assertEqual(self.read("H.R. Rep. No. 880 (Part I), 94th Cong., 2d Sess. 9 (1976)"),
                         [dict(ch="h", cong=94, num=880, part=1, pin="9", year=1976)])
        # "(II)", as a scan reads it.
        self.assertEqual(self.read("H.R. Rep. No. 102-40(11), at 34")[0]["part"], 2)

    def test_a_page_after_the_note_it_was_cited_in(self):
        cites = self.read("H.R. Rep. No. 91-1444, pt. 1 (1970). See H.R. Rep. No. "
                          "91-1444, supra note 46, pt. 1, at 34; S. Rep. No. 94-354, "
                          "supra note 1, at 5.")
        self.assertEqual([(c.get("part"), c.get("pin")) for c in cites],
                         [(1, None), (1, "34"), (None, "5")])

    def test_the_congress_given_first(self):
        self.assertEqual(self.read("74th Cong., 1st Sess., Senate Report 944, p. 30"),
                         [dict(ch="s", cong=74, num=944, pin="30")])

    def test_one_congress_for_two_reports(self):
        self.assertEqual(self.read("H. R. Rep. No. 45 and S. Rep. No. 868, 77th Cong."),
                         [dict(ch="h", cong=77, num=45), dict(ch="s", cong=77, num=868)])
        # The next citation's Congress is not this one's.
        self.assertEqual(self.read("H. R. Rep. No. 1497, supra, at 11; S. Rep. No. 1219, 88th Cong."),
                         [dict(ch="s", cong=88, num=1219)])

    def test_a_short_form_goes_back_to_the_part_cited(self):
        both = "H.R. Rep. No. 99-682, pt. 1, p. 49 (1986). H.R. Rep. No. 99-682, at 58."
        self.assertEqual(self.read(both)[1], dict(ch="h", cong=99, num=682, part=1, pin="58"))
        two = "H.R. Rep. No. 99-682, pt. 1 (1986); H.R. Rep. No. 99-682, pt. 2 (1986). H.R. Rep. No. 99-682, at 58."
        self.assertNotIn("part", self.read(two)[2])


if __name__ == "__main__":
    unittest.main()
