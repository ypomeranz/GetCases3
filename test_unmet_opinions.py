"""Faults found by reading thousands of opinions the app had not met."""

import unittest
from unittest import mock

import case_text
import court_words
import name_index
import scotus_index
from bluebook_names import abbreviate_case_name
from case_facts import read_facts
from citing_rows import cl_row
from cite_forms import (
    bluebook_display_name, court_for_paren, court_result_label)
from court_hints import classify_court_hint
from spotlight_view import badge_text


class _Client:
    def __init__(self, opinions):
        self.opinions = opinions

    def get_cluster(self, cluster_id, fields=None):
        return {"case_name": "Doe v. Roe", "date_filed": "2020-01-02",
                "citations": [], "docket": "https://x/dockets/9/"}

    def cluster_opinions(self, cluster_id, fields):
        return self.opinions

    def _get_url(self, url, params=None):
        return {"court_id": "txapp", "docket_number": "1"}

    def search(self, query, **_kw):
        return {"results": []}


def _plain(*opinions):
    with mock.patch("builtins.print"):
        return case_text.assemble_case_parts(
            _Client(list(opinions)), {"cluster_id": 1})


class TextTests(unittest.TestCase):
    def test_the_same_record_twice_is_not_a_blank_page(self):
        html = "<p>We affirm the judgment of the court below.</p>"
        _p, _b, plain, _c = _plain(
            {"type": "010combined", "html_with_citations": html},
            {"type": "010combined", "html_with_citations": html + html})
        self.assertIn("We affirm the judgment", plain)

    def test_plain_text_alone_is_read(self):
        _p, blocks, plain, _c = _plain({
            "type": "010combined", "plain_text":
            "The appellant was convicted of theft & fined.\n\n"
            "We affirm the judgment.\n"})
        self.assertIn("theft & fined.", plain)
        self.assertGreater(len(blocks), 1)

    def test_what_was_added_to_an_opinion_is_kept(self):
        _p, _b, plain, _c = _plain(
            {"type": "020lead", "html": "<p>" + "We affirm it. " * 40 + "</p>"},
            {"type": "050addendum", "html":
             "<p>On rehearing the judgment is set aside and a new trial "
             "ordered below.</p>"})
        self.assertIn("On rehearing the judgment is set aside", plain)


class NameTests(unittest.TestCase):
    def test_what_is_no_part_of_a_name_goes(self):
        for name, cited in {
            "State v. . Haywood": "State v. Haywood",
            "Mathews v. Sutton (MAG+)": "Mathews v. Sutton",
            "Gonzales v. Ramirez CA2/5": "Gonzales v. Ramirez",
            "State v. Jones (4-12-2002)": "State v. Jones",
            "State v. Higbee, 07-Ca-13 (11-16-2007)": "State v. Higbee",
            "Bank One v. Demmler, 07 Cae 02 0013 (12-31-2007)":
                "Bank One v. Demmler",
            "State v. Collins, Unpublished Decision (11-8-2004)":
                "State v. Collins",
            "Doe v. Lodge No. 7 (Mar. 3, 1950)": "Doe v. Lodge No. 7",
            "Ruiz Vs. Ortega": "Ruiz v. Ortega",
            "CARR, JR., GLENWOOD E., PEOPLE v": "People v. Carr",
            "In Re the Matter of Smith": "In re Smith",
            "Opinion No. 29-82 (1982)": "Op. No. 29-82",
        }.items():
            with self.subTest(name):
                self.assertEqual(abbreviate_case_name(name), cited)

    def test_a_long_garbled_name_does_not_hang(self):
        abbreviate_case_name("A " + "of the and " * 400 + "v. B")

    def test_a_pages_heading_is_not_the_cases_name(self):
        from google_scholar import Block, Span
        for heading in ("OPINION", "EXHIBITS", "J U D G M E N T ENTRY"):
            blocks = [Block(kind="center", spans=[Span(text=heading)]),
                      Block(kind="para", spans=[Span(text="We affirm.")])]
            with self.subTest(heading):
                self.assertEqual(read_facts(blocks, {
                    "caseName": "Geiger v. Westfield"})["name"],
                    "Geiger v. Westfield")

    def test_a_caption_that_is_no_name_yields_to_the_record(self):
        from google_scholar import Block, Span
        blocks = [Block(kind="center", spans=[
            Span(text="Plaintiff-Respondent, v. J.N.W., Defendant-Appellant.")])]
        self.assertEqual(
            read_facts(blocks, {"caseName": "E.A.M. v. J.N.W."})["name"],
            "E.A.M. v. J.N.W.")


class CourtTests(unittest.TestCase):
    def test_courts_in_parentheses(self):
        for court, paren in {"connappct": "Conn. App. Ct.",
                             # As the Indigo Book's tables T1 and T3 have it.
                             "usarmymilrev": "A.C.M.R.",
                             "tecoa": "Temp. Emer. Ct. App.",
                             "ariztaxct": "Ariz. Tax Ct.",
                             "dakotasup": "Dakota",
                             "wvactapp": "W. Va. Ct. App.",
                             "mdctspecapp": "Md. Ct. Spec. App.",
                             "guam": "Guam"}.items():
            with self.subTest(court):
                self.assertEqual(court_for_paren("", court), paren)

    def test_marylands_courts_by_the_names_they_had(self):
        # Its Court of Special Appeals became its Appellate Court on
        # December 14, 2022, and its Court of Appeals its Supreme Court.
        for court, filed, paren in (
                ("mdctspecapp", "2022-12-13", "(Md. Ct. Spec. App. 2022)"),
                ("mdctspecapp", "2022-12-14", "(Md. App. Ct. 2022)"),
                ("mdctspecapp", "2024-03-01", "(Md. App. Ct. 2024)"),
                ("md", "2022-12-13", "(Md. 2022)"),
                ("md", "2024-03-01", "(Md. 2024)")):
            item = {"caseName": "Doe v. Roe", "citation": ["290 A.3d 100"],
                    "court_id": court, "dateFiled": filed}
            with self.subTest(court=court, filed=filed):
                self.assertIn(paren, bluebook_display_name(item))
                self.assertEqual(
                    f"({read_facts([], item)['court']} {filed[:4]})", paren)
            with self.subTest(court=court, filed=filed, where="rows"):
                self.assertEqual(f"({court_result_label(item)} {filed[:4]})",
                                 paren)
                self.assertIn(paren.strip("(").rsplit(" ", 1)[0], cl_row(item, ()).where)
        self.assertEqual(badge_text("mdctspecapp", "2024"), "Md. App. Ct.")
        self.assertEqual(badge_text("mdctspecapp", "2004"),
                         "Md. Ct. Spec. App.")
        # Its own reports name the court, whatever it is called.
        self.assertEqual(read_facts([], {
            "caseName": "Doe v. Roe", "citation": ["257 Md. App. 1"],
            "court_id": "mdctspecapp", "dateFiled": "2024-03-01"})["court"],
            "")

    def test_courts_by_the_names_they_had_before(self):
        for cite, court, filed, paren in (
                ("200 P.2d 3", "calctapp", "1950-02-01",
                 "(Cal. Dist. Ct. App. 1950)"),
                ("60 P.3d 3", "calctapp", "2002-02-01",
                 "(Cal. Ct. App. 2002)"),
                ("277 N.E.2d 5", "indctapp", "1971-12-30",
                 "(Ind. App. 1971)"),
                ("278 N.E.2d 5", "indctapp", "1972-01-10",
                 "(Ind. Ct. App. 1972)"),
                ("27 F.2d 1", "ccpa", "1928-05-01", "(Ct. Cust. App. 1928)"),
                ("50 Cal. App. 2d 43", "calctapp", "1942-02-01", "(1942)")):
            with self.subTest(cite):
                self.assertIn(f"{cite} {paren}", bluebook_display_name({
                    "caseName": "Doe v. Roe", "citation": [cite],
                    "court_id": court, "dateFiled": filed}))

    def test_marylands_new_names_are_read(self):
        for words, court in {"Md. App. Ct. 2023": "mdctspecapp",
                             "Md. Ct. Spec. App. 2020": "mdctspecapp",
                             "Md. 2023": "md"}.items():
            self.assertEqual(classify_court_hint(words)[0], court)
        for words, court in {"maryland appellate court": "mdctspecapp",
                             "md app ct": "mdctspecapp",
                             "maryland court of special appeals": "mdctspecapp",
                             "supreme court of maryland": "md"}.items():
            with self.subTest(words):
                self.assertEqual(court_words.read(f"smith {words}")
                                 .wanted.courts, {court})
        # The highest court until 2022; the other one, misremembered, since.
        self.assertEqual(court_words.read("smith maryland court of appeals")
                         .wanted.states, {"maryland"})


class IndexTests(unittest.TestCase):
    def test_cases_the_list_lacked(self):
        for cite, name in {
            "424 U.S. 1": "Buckley v. Valeo",
            "403 U.S. 365": "Graham v. Richardson",
            "472 U.S. 320": "Caldwell v. Mississippi",
            "509 U.S. 688": "United States v. Dixon",
        }.items():
            with self.subTest(cite):
                self.assertIn(name, [c.name for c in
                                     scotus_index.by_cite(cite)])

    def test_the_page_a_case_begins_on(self):
        self.assertIn("Charming Betsy", " ".join(
            c.name for c in scotus_index.by_cite("6 U.S. 64")))

    def test_a_partys_words_are_on_its_own_side(self):
        names = [c.name for c in scotus_index.suggest("Roe v. Wade")]
        self.assertEqual(names[0], "Roe v. Wade")

    def test_shorthand_is_spelled_out(self):
        self.assertTrue(list(name_index.ways_written("smith v. comm'n")))


if __name__ == "__main__":
    unittest.main()
