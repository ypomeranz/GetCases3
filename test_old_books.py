"""Blackstone, Hale, the State Trials and the other old books: read as
opinions cite them, found in the shipped index of the Internet Archive's
scans, and opened there at the cited page.

The citations are from Crawford v. Washington, 541 U.S. 36 (2004), and other
opinions.  The leaves are those the pages were seen on: Raleigh asks that "my
accuser come face to face" at columns 15 and 16 of the second volume of the
State Trials, and Blackstone says that the open examination of witnesses "is
much more conducive to the clearing up of truth" at page 373 of his third.
"""

import json
import unittest
import webbrowser
from types import SimpleNamespace
from unittest.mock import Mock, patch

import brief_compiler
import browser_bridge
import browser_clicks
import browser_links
import citation_opener
import citations
import old_books as ob
import open_links
from citation_reader import CitationReader
from saved_documents import SavedDocuments

CRAWFORD = (
    "See 3 W. Blackstone, Commentaries on the Laws of England 373–374 (1768). "
    "“Let Cobham be here, let him speak it.” Raleigh’s Case, 2 How. St. Tr. 1, "
    "15-16, 24 (1603). One of Raleigh’s trial judges later lamented it. 1 D. "
    "Jardine, Criminal Trials 520 (1832). See Lord Morley’s Case, 6 How. St. "
    "Tr. 769, 770-771 (H. L. 1666). See 2 M. Hale, Pleas of the Crown 284 "
    "(1736). By 1791, see 1 Hale, supra, at 585; 2 W. Hawkins, Pleas of the "
    "Crown, ch. 46, § 3, pp. 603-604 (T. Leach 6th ed. 1787).")


def read(text):
    return [(text[s:e], ob.spec_label(spec)) for s, e, spec in ob.iter_cites(text)]


def leaf(text):
    """Where the one citation in *text* opens: its scan and leaf."""
    (_s, _e, spec), = ob.iter_cites(text)
    scan, _, n = ob.page_url(spec).partition("/details/")[2].partition("/page/n")
    return scan, int(n)


class DetectionTests(unittest.TestCase):
    def test_crawford(self):
        self.assertEqual(read(CRAWFORD), [
            ("3 W. Blackstone, Commentaries on the Laws of England 373–374",
             "3 W. Blackstone, Commentaries 373"),
            ("2 How. St. Tr. 1, 15-16", "2 How. St. Tr. 1, 15"),
            ("24", "2 How. St. Tr. 1, 24"),
            ("6 How. St. Tr. 769, 770-771", "6 How. St. Tr. 769, 770"),
            ("2 M. Hale, Pleas of the Crown 284",
             "2 M. Hale, Pleas of the Crown 284"),
            ("1 Hale, supra, at 585", "1 M. Hale, Pleas of the Crown 585"),
            ("2 W. Hawkins, Pleas of the Crown, ch. 46, § 3, pp. 603-604",
             "2 W. Hawkins, Pleas of the Crown 603"),
        ])

    def test_each_book_as_the_courts_have_cited_it(self):
        for cite, label in {
            "4 Bl. Comm. 150": "4 W. Blackstone, Commentaries *150",
            "4 W. Blackstone, Commentaries *150-51":
                "4 W. Blackstone, Commentaries *150",
            "2 Kent, Comm. 597": "2 J. Kent, Commentaries on American Law *597",
            "Co. Litt. 155b": "E. Coke, Commentary upon Littleton 155b",
            "1 Inst. 36 b": "E. Coke, Commentary upon Littleton 36b",
            "3 Inst. 214": "3 E. Coke, Institutes of the Laws of England 214",
            "1 Hale P. C. 585": "1 M. Hale, Pleas of the Crown 585",
            "2 Hawk. P. C. 434 (1787)": "2 W. Hawkins, Pleas of the Crown 434",
            "1 East, P. C. 469": "1 E. East, Pleas of the Crown 469",
            "1 J. Stephen, A History of the Criminal Law of England 193":
                "1 J. Stephen, History of the Criminal Law of England 193",
            "3 Elliot's Debates 533":
                "3 J. Elliot, Debates on the Federal Constitution 533",
            "2 Farrand 348": "2 Records of the Federal Convention of 1787, at 348",
            "19 Howell's State Trials 1029": "19 How. St. Tr. 1029",
        }.items():
            self.assertEqual([label], [said for _t, said in read(f"See {cite}.")],
                             cite)

    def test_a_white_space_in_a_citation_is_part_of_it(self):
        text = "see 2  How. St.\n Tr. 1,  15 (1603)"
        self.assertEqual(read(text), [("2  How. St.\n Tr. 1,  15",
                                       "2 How. St. Tr. 1, 15")])

    def test_a_word_parted_at_the_end_of_a_line(self):
        text = "see 1 J. Kent, Com- mentaries on Amer\u00ad ican Law 439 (1826)"
        self.assertEqual(read(text), [(text[4:-7],
                                       "1 J. Kent, Commentaries on American Law 439")])

    def test_a_short_form_is_of_the_trial_cited_before(self):
        text = "2 How. St. Tr. 1, 15 (1603). And see 2 How. St. Tr., at 24."
        self.assertEqual(read(text)[1],
                         ("2 How. St. Tr., at 24", "2 How. St. Tr. 1, 24"))

    def test_what_is_not_one_of_them_is_left_alone(self):
        for text in ("1 Hale, supra, at 585",           # not cited before
                     "4 Blackstone, supra note 25. 1 U.S. 5",
                     "1 M. Hale, History of the Pleas of the Crown (1736); 2",
                     "1 Hawk. P. C. c. 39, § 8",        # no page
                     "2 East 485", "1 H. Bl. 123", "3 Blackf. 275",
                     "Inv. Co. Inst. v. Camp, 401 U.S. 617",
                     "4 Farrand 123", "40 How. St. Tr. 5",
                     "4 St. Tr. 5",                     # an older edition's
                     "9 Bl. Com. 5", "Co. Litt. 900"):
            self.assertEqual(read(text), [], text)

    def test_the_edition_is_the_one_cited(self):
        """Hawkins is paged anew by his editors, and the first edition of
        Blackstone is not paged as those that star it."""
        self.assertIn("1787_2", leaf("2 W. Hawkins, Pleas of the Crown 434 (6th ed. 1787)")[0])
        self.assertEqual(leaf("2 W. Hawkins, Pleas of the Crown 434 (8th ed. 1824)")[0],
                         "10563571bsb")
        self.assertEqual(read("2 W. Hawkins, Pleas of the Crown 434"), [])
        self.assertEqual(leaf("1 W. Blackstone, Commentaries 130 (1765)")[0],
                         "10518705bsb")
        self.assertEqual(leaf("1 W. Blackstone, Commentaries *130")[0],
                         "10725310bsb")
        # No scan is listed of the first edition of Kent's second volume.
        self.assertEqual(read("2 J. Kent, Commentaries on American Law 191 (1827)"), [])

    def test_a_citation_with_no_year_is_to_the_edition_cited_before(self):
        text = ("1 W. Blackstone, Commentaries 130 (1765). And 1 Blackstone 134; "
                "but 1 Blackstone *134.")
        self.assertEqual([json.loads(s).get("ed", "*") for _a, _b, s in
                          ob.iter_cites(text)], ["1765-1769", "1765-1769", "*"])


class IndexTests(unittest.TestCase):
    def test_pages_are_where_they_were_seen(self):
        self.assertEqual(leaf("2 How. St. Tr. 15"), ("acompletecollec23howegoog", 20))
        self.assertEqual(leaf("2 How. St. Tr. 16"), ("acompletecollec23howegoog", 20))
        self.assertEqual(leaf("3 Bl. Com. 373 (1768)"), ("10518707bsb", 386))
        self.assertEqual(leaf("1 J. Stephen, History of the Criminal Law of "
                              "England 326"), ("cu31924069583767", 349))

    def test_every_volume_is_there(self):
        held = {}
        for work, vol in ob._index():
            held.setdefault(work, set()).add(vol)
        self.assertEqual({w: sorted(v) for w, v in held.items()}, {
            "st": list(range(1, 34)), "bl": [1, 2, 3, 4], "kent": [1, 2, 3, 4],
            "litt": [1], "inst": [2, 3, 4], "hale": [1, 2], "hawk": [1, 2],
            "east": [1, 2], "stephen": [1, 2, 3], "elliot": [1, 2, 3, 4, 5],
            "farrand": [1, 2, 3]})

    def test_a_page_is_on_one_leaf_and_the_leaves_go_forward(self):
        for (work, vol), editions in ob._index().items():
            for edition, rows in editions.items():
                for (_a, last, _l, _s), (first, *_r) in zip(rows, rows[1:]):
                    self.assertLess(last, first, (work, vol, edition))
                scans = {}
                for first, _last, at, scan in rows:
                    self.assertGreaterEqual(at, scans.get(scan, 0),
                                            (work, vol, edition, first))
                    scans[scan] = at

    def test_without_the_index_nothing_is_linked(self):
        with patch.object(ob, "_INDEX", {}):
            self.assertEqual(ob.iter_cites(CRAWFORD), [])


class SpecTests(unittest.TestCase):
    RALEIGH = ob.make_spec("st", 2, 1, 15)

    def test_another_page(self):
        self.assertEqual(ob.spec_label(ob.with_page(self.RALEIGH, "24")),
                         "2 How. St. Tr. 1, 24")
        self.assertEqual(ob.with_page(self.RALEIGH, 900), "")   # another trial's
        self.assertEqual(ob.spec_label(ob.with_page(
            ob.make_spec("bl", 4, 150), 20)), "4 W. Blackstone, Commentaries *20")
        self.assertEqual(ob.with_page(ob.make_spec("bl", 4, 150), 2000), "")

    def test_base_and_bad_specs(self):
        self.assertEqual(ob.base_spec(self.RALEIGH), ob.make_spec("st", 2, 1))
        for bad in ("", "x", "{}", '{"b":"zz","v":1,"p":1}', "[]"):
            self.assertEqual(ob.spec_label(bad), "")
            self.assertEqual(ob.page_url(bad), "")

    def test_what_is_typed(self):
        for query in ("2 How. St. Tr. 1, 15", "Raleigh's Case, 2 How. St. Tr. 1 (1603)",
                      "4 Bl. Comm. *150", "1 Hale P.C. 585"):
            self.assertEqual(ob.parse_query(query)[0], "book", query)
        for query in ("2 How. St. Tr. 1 and the law of evidence", "Hale v. Kentucky",
                      "the rule in 4 Bl. Comm. 150", ""):
            self.assertIsNone(ob.parse_query(query), query)


class BriefAndOpinionTests(unittest.TestCase):
    def found(self, text):
        return [(text[s:e], a[0], ob.spec_label(a[1]))
                for s, e, a in citations.detect_links(text) if a[0] == "book"]

    def test_a_trial_is_linked_with_its_name(self):
        links = self.found(CRAWFORD)
        self.assertIn(("Raleigh’s Case, 2 How. St. Tr. 1, 15-16", "book",
                       "2 How. St. Tr. 1, 15"), links)
        self.assertEqual(len(links), 7)

    def test_an_id_is_another_page_of_it(self):
        text = ("Raleigh's Case, 2 How. St. Tr. 1, 15 (1603). The jury convicted. "
                "Id., at 24.")
        self.assertEqual(self.found(text)[1], ("Id., at 24", "book",
                                               "2 How. St. Tr. 1, 24"))

    def test_a_volume_before_an_id_is_another_of_the_book(self):
        text = ("Buckley v. Valeo, 424 U. S. 1 (1976); 2 Elliot's Debates 80; "
                "4 id., at 95-98. 9 id., at 3.")
        self.assertEqual(self.found(text)[1:], [
            ("4 id., at 95", "book",
             "4 J. Elliot, Debates on the Federal Constitution 95")])

    def test_an_id_after_another_work_is_not_the_book(self):
        text = ("2 Elliot's Debates 440 (2d ed. 1836). Id., at 441. The "
                "Federalist, No. 57 (Cooke ed. 1961), 389. Id., at 368.")
        self.assertEqual([said for said, *_r in self.found(text)],
                         ["2 Elliot's Debates 440", "Id., at 441"])

    def test_an_id_past_a_trial_looks_further_back(self):
        text = ("Kentucky v. Stincer, 482 U.S. 730, 737 (1987); see Raleigh's Case, "
                "2 How. St. Tr. 1, 15 (1603). Id., at 740.")
        self.assertEqual(citations.detect_links(text)[-1][2], ("cite", "482 U.S. 730@740"))

    def test_a_book_quoted_by_the_case_is_not_counted_against_an_id(self):
        """Faulkner, after a case, its parallel, and the three that were
        quoted one inside the other, is still what "Id." means."""
        text = ("Faulkner v. Board of Education, 311 N.C. 42, 58, 316 S.E.2d 281, "
                "290 (1984) (quoting State v. Humphries, 210 N.C. 406, 410, 186 "
                "S.E. 473, 476 (1936) (quoting 1 Kent Comm. 461)). The statutes "
                "are read together. Id. at 58.")
        self.assertEqual(citations.detect_links(text)[-1][2], ("cite", "311 N.C. 42@58"))

    def test_the_reader_of_a_passage(self):
        links = [(CRAWFORD[s:e], a[0]) for s, e, a in
                 CitationReader({}, {}).read(CRAWFORD).links if a[0] == "book"]
        self.assertEqual(len(links), 7)
        text = "2 How. St. Tr. 1, 15 (1603). Id., at 24. Id., at 900."
        self.assertEqual([text[s:e] for s, e, _a in
                          CitationReader({}, {}).read(text).links],
                         ["2 How. St. Tr. 1, 15", "Id., at 24"])

    def test_compiled_authorities_say_where_to_read_them(self):
        found = [a for a in brief_compiler.collect_authorities(
            CRAWFORD + " 2 How. St. Tr. 1, 19.") if a.kind == "book"]
        self.assertEqual([a.label() for a in found][1], "2 How. St. Tr. 1, 15")
        self.assertEqual(len(found), 6)     # Raleigh's trial once
        note = brief_compiler._resolve_statute(Mock(), found[1]).note
        self.assertIn("https://archive.org/details/acompletecollec23howegoog/page/n20", note)


class OpeningTests(unittest.TestCase):
    SPEC = ob.make_spec("st", 2, 1, 15)
    URL = "https://archive.org/details/acompletecollec23howegoog/page/n20"

    def test_a_citation_opens_the_page_in_the_browser(self):
        said, app = [], SimpleNamespace(history=Mock())
        with patch.object(webbrowser, "open") as opened:
            self.assertTrue(citation_opener.open_authority(
                app, None, ("book", self.SPEC), said.append))
        opened.assert_called_once_with(self.URL)
        self.assertEqual(said, ["Opened 2 How. St. Tr. 1, 15 at the Internet "
                                "Archive, in your web browser."])
        key, label, payload = app.history.record.call_args.args
        self.assertEqual((key, label), ("book:" + ob.make_spec("st", 2, 1),
                                        "2 How. St. Tr. 1, 15"))
        with patch.object(open_links, "open_book") as again:
            SavedDocuments(Mock()).opener(payload, label)()
        self.assertEqual(again.call_args.args[1], self.SPEC)

    def test_elsewhere(self):
        self.assertEqual(browser_links.browser_url(("book", self.SPEC)), self.URL)
        self.assertEqual(browser_bridge.action_label(("book", self.SPEC)),
                         "2 How. St. Tr. 1, 15")
        self.assertIn("book", browser_clicks.KINDS)


if __name__ == "__main__":
    unittest.main()
