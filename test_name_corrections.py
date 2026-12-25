"""Names the citation rules had wrong: the rules added for them, and the
one-off cases put right as though the user had edited their citations."""

import unittest
from unittest.mock import patch

import name_corrections
import scotus_index
from bluebook_names import (
    abbreviate_case_name,
    normal_case_caption,
    refine_caption_case,
)
from case_citation import name_in_text
from case_facts import read_facts
from citation_overrides import update_overrides
from cite_forms import bluebook_display_name
from google_scholar import parse_opinion_blocks
from opinion_citation import OpinionCitation


def _page(caption, cite="", lines=(), body="Opinion."):
    centered = "".join(f"<center>{line}</center>" for line in lines)
    return parse_opinion_blocks(
        f'<div id="gs_opinion"><center><b>{cite}</b></center>'
        f'<center><h3 id="gsl_case_name">{caption}</h3></center>'
        f"{centered}<p>{body}</p></div>")


def _cited(caption, cite="999 U.S. 999", **page):
    blocks = _page(caption, f"{cite} (1999)" if cite else "", **page)
    return read_facts(blocks, {"citation": [cite] if cite else []})["name"]


class RuleTests(unittest.TestCase):
    """Captions the rules read wrongly until these were added."""

    def test_names(self):
        for caption, name in (
            # What describes a party, and who else sues with it.
            ("LOUISVILLE &amp; NASHVILLE RAILROAD COMPANY v. FINN AND OTHERS "
             "AS RAILROAD COMMISSION OF KENTUCKY",
             "Louisville & Nashville R.R. Co. v. Finn"),
            ("TRUAX AND THE ATTORNEY GENERAL OF THE STATE OF ARIZONA v. RAICH",
             "Truax v. Raich"),
            ("STRAUS ET AL., COMPOSING THE FIRM OF R. H. MACY &amp; COMPANY, "
             "v. VICTOR TALKING MACHINE COMPANY",
             "Straus v. Victor Talking Mach. Co."),
            ("SOUTHERN PACIFIC TERMINAL COMPANY v. INTERSTATE COMMERCE "
             "COMMISSION AND YOUNG", "S. Pac. Terminal Co. v. ICC"),
            ("FULTON NATIONAL BANK OF ATLANTA v. HOZIER INTERVENER",
             "Fulton Nat'l Bank of Atlanta v. Hozier"),
            ("COOLIDGE ET. AL. v. PAYSON ET. AL.", "Coolidge v. Payson"),
            # Places.
            ("MURDOCK v. PENNSYLVANIA (CITY OF JEANNETTE)",
             "Murdock v. Pennsylvania"),
            ("WATERS-PIERCE OIL COMPANY v. STATE OF TEXAS (NO. 1)",
             "Waters-Pierce Oil Co. v. Texas (No. 1)"),
            ("VAIL v. TERRITORY OF ARIZONA", "Vail v. Territory of Arizona"),
            ("DOUGHERTY COUNTY, GEORGIA, BOARD OF EDUCATION ET AL. v. WHITE",
             "Dougherty Cnty. Bd. of Educ. v. White"),
            ("MICHAEL J. BOST v. IL BD. OF ELECTIONS",
             "Bost v. Ill. Bd. of Elections"),
            # Firms and unions named with commas.
            ("MILAVETZ, GALLOP &amp; MILAVETZ, P. A., ET AL. v. UNITED STATES",
             "Milavetz, Gallop & Milavetz, P.A. v. United States"),
            ("CAPLIN &amp; DRYSDALE, CHARTERED v. UNITED STATES",
             "Caplin & Drysdale, Chartered v. United States"),
            ("INTERNATIONAL UNION, UNITED AUTOMOBILE, AEROSPACE &amp; "
             "AGRICULTURAL IMPLEMENT WORKERS OF AMERICA, UAW, ET AL. v. "
             "JOHNSON CONTROLS, INC.",
             "Int'l Union, United Auto., Aerospace & Agric. Implement Workers "
             "of Am. v. Johnson Controls, Inc."),
            ("JANUS v. AMERICAN FEDERATION OF STATE, COUNTY, AND MUNICIPAL "
             "EMPLOYEES, COUNCIL 31, ET AL.",
             "Janus v. Am. Fed'n of State, Cnty., & Mun. Emps."),
            # Relators, and matters.
            ("NATIONAL SURETY CORP. v. UNITED STATES FOR THE USE AND BENEFIT "
             "OF OLMOS BUILDING MATERIALS CO.",
             "Nat'l Sur. Corp. v. United States ex rel. Olmos Bldg. "
             "Materials Co."),
            ("PATTERSON v. COLORADO EX REL. THE ATTORNEY GENERAL OF THE STATE "
             "OF COLORADO", "Patterson v. Colorado ex rel. Att'y Gen."),
            ("Ex parte QUIRIN ET AL.[1] AND UNITED STATES EX REL. QUIRIN "
             "ET AL.", "Ex parte Quirin"),
            ("The Dos Hermanos-Green, Claimant", "The Dos Hermanos"),
            ("La Conception. The Spanish Consul, Claimant", "La Conception"),
        ):
            with self.subTest(caption):
                self.assertEqual(_cited(caption).replace("’", "'"), name)

    def test_names_of_the_courts_whole_list(self):
        """Rules added on going through every name in the Supreme Court
        index."""
        for caption, name in (
            # A state named in a railroad's or a firm's name is no surname.
            ("EAST TENNESSEE, VIRGINIA & GEORGIA RAILROAD v. GRAYSON",
             "E. Tenn., Va. & Ga. R.R. v. Grayson"),
            ("ICKES v. VIRGINIA-COLORADO DEVELOPMENT CORP.",
             "Ickes v. Va.-Colo. Dev. Corp."),
            ("GEORGE WASHINGTON UNIVERSITY v. SMITH",
             "George Washington Univ. v. Smith"),
            # Several people under one name, and several names.
            ("J. & T. BARR v. LAPSLEY ET AL.", "J. & T. Barr v. Lapsley"),
            ("CHAFFEE v. L. P. & J. A. SMITH", "Chaffee v. L.P. & J.A. Smith"),
            ("MURRAY, McSWEEN, AND PATTON v. WILSON DISTILLING COMPANY",
             "Murray v. Wilson Distilling Co."),
            # Whose suit it is.
            ("EQUITABLE SURETY COMPANY v. UNITED STATES OF AMERICA, TO THE "
             "USE OF McMILLAN",
             "Equitable Sur. Co. v. United States ex rel. McMillan"),
            ("WISCONSIN PUBLIC INTERVENOR v. MORTIER",
             "Wis. Pub. Intervenor v. Mortier"),
            ("OKLAHOMA v. TEXAS. UNITED STATES, INTERVENER",
             "Oklahoma v. Texas"),
            ("COMMISSIONER OF INTERNAL REVENUE et al. v. P. G. LAKE, INC.",
             "Comm'r v. P.G. Lake, Inc."),
            ("NATIONAL ASSOCIATION FOR THE ADVANCEMENT OF COLORED PEOPLE, "
             "INC., v. BENNETT", "NAACP v. Bennett"),
            # A town, whose name is not abbreviated; a printer's period.
            ("SALT COMPANY v. EAST SAGINAW", "Salt Co. v. East Saginaw"),
            ("WALLACE. v. JOHNSTONE", "Wallace v. Johnstone"),
        ):
            with self.subTest(caption=caption):
                self.assertEqual(
                    abbreviate_case_name(normal_case_caption(caption)), name)

    def test_railroads(self):
        for given, name in (
            ("Allen v. Pa. R. Co.", "Allen v. Pa. R.R. Co."),
            ("Allen v. Pa. R. R. Co.", "Allen v. Pa. R.R. Co."),
            ("Allen v. Pa. Ry. Co.", "Allen v. Pa. Ry. Co."),
            ("Dep't of Transp. v. Association of American Railroads",
             "Dep't of Transp. v. Ass'n of Am. R.Rs."),
            # … and a period that is an abbreviation's stays.
            ("Groen v. Tri-O-Inc.", "Groen v. Tri-O-Inc."),
        ):
            with self.subTest(given=given):
                self.assertEqual(abbreviate_case_name(given), name)

    def test_what_looks_like_them_is_left(self):
        for caption, name in (
            ("DAMES &amp; MOORE v. REGAN", "Dames & Moore v. Regan"),
            ("United States v. S. A. Empresa de Viacao Aerea Rio Grandense "
             "(Varig Airlines)",
             "United States v. S.A. Empresa de Viacao Aerea Rio Grandense "
             "(Varig Airlines)"),
            ("CASCADE NATURAL GAS CORP. v. EL PASO NATURAL GAS CO.",
             "Cascade Nat. Gas Corp. v. El Paso Nat. Gas Co."),
        ):
            with self.subTest(caption):
                self.assertEqual(_cited(caption), name)

    def test_the_court_s_own_short_forms(self):
        for listed, name in (
            ("Landor v. Louisiana Dept of Corrections",
             "Landor v. La. Dep't of Corr."),
            ("Thomas v. Humboldt Cty.", "Thomas v. Humboldt County"),
            ("NRSC v. Federal Election Comm’n", "NRSC v. FEC"),
            ("Whitney v. First Nat. Bank", "Whitney v. First Nat'l Bank"),
            # …where "Nat." is table T6's Natural.
            ("FPC v. Hope Nat. Gas Co.", "FPC v. Hope Nat. Gas Co."),
        ):
            with self.subTest(listed):
                self.assertEqual(abbreviate_case_name(listed), name)

    def test_capitals(self):
        self.assertEqual(normal_case_caption("KERR-McGEE CORP. v. DeCOTEAU"),
                         "Kerr-McGee Corp. v. DeCoteau")
        self.assertEqual(normal_case_caption("BRACKEN v. EXCHANGE COMM’N"),
                         "Bracken v. Exchange Comm’n")
        # A running head's are the page's, not the party's.
        self.assertEqual(refine_caption_case(
            "Pitchford v. Cain",
            "PITCHFORD v. CAIN Opinion of the Court. PITCHFORD v. CAIN "
            "Per Curiam. PITCHFORD v. CAIN"), "Pitchford v. Cain")
        self.assertEqual(refine_caption_case(
            "Reno v. Americanarab Committee",
            "The American-Arab Committee sued."),
            "Reno v. American-Arab Committee")


class OrderTests(unittest.TestCase):

    def test_an_order_is_cited_by_the_date_it_is_headed_by(self):
        facts = read_facts(_page(
            "UNITED STATES v. ALI D. HEMANI", lines=(
                "No. 24-1234.", "Supreme Court of the United States.",
                "October 20, 2025.")), {"court_id": "scotus"})
        self.assertEqual(facts["docket_cite"], "No. 24-1234")
        self.assertIn("Oct. 20, 2025", facts["docket_paren"])

    def test_a_decision_date_comes_before_a_bare_one(self):
        facts = read_facts(_page(
            "SMITH v. JONES", lines=(
                "No. 24-1.", "October 6, 2025.", "Decided January 5, 2026.")),
            {"court_id": "scotus"})
        self.assertIn("Jan. 5, 2026", facts["docket_paren"])


class CorrectionTests(unittest.TestCase):

    def test_every_listed_case_is_at_the_citations_given_for_it(self):
        for name, cites in name_corrections._CORRECTED.items():
            places = {case.cite for cite in cites if " U.S. " in cite or
                      "Ct." in cite or "Ed." in cite
                      for case in scotus_index.by_cite(cite)}
            with self.subTest(name):
                self.assertLessEqual(len(places), 1)

    def test_a_case_put_right_by_hand(self):
        for caption, cite, name in (
            ("JEFERSON ET AL. v. FINK ET AL.", "247 U.S. 288",
             "Jefferson v. Fink"),
            ("SAINT PAUL MERCURY INDEMNITY CO. v. RED CAB COMPANY",
             "303 U.S. 283", "St. Paul Mercury Indem. Co. v. Red Cab Co."),
            ("NATIONAL LABOR RELATIONS BOARD v. NOEL CANNING",
             "573 U.S. 513", "NLRB v. Noel Canning"),
        ):
            with self.subTest(caption):
                self.assertEqual(_cited(caption, cite), name)

    def test_one_not_in_the_reports_yet_is_known_by_its_docket_number(self):
        lines = ("No. 26A476.", "Supreme Court of the United States.",
                 "October 8, 2026.")
        caption = "FEDERAL COMMUNICATIONS COMMISSION v. SHERROD BROWN, ET AL."
        self.assertEqual(
            _cited(caption, "", lines=lines), "FCC v. Brown")
        # The same number, in another court.
        self.assertEqual(name_corrections._docket_keys(
            "24-568", {"court_id": "ca9"}), [])

    def test_two_people_and_a_firm(self):
        self.assertEqual(_cited("GUINN AND BEAL v. UNITED STATES",
                                "238 U.S. 347"), "Guinn v. United States")
        self.assertEqual(_cited("REVES ET AL. v. ERNST &amp; YOUNG",
                                "494 U.S. 56"), "Reves v. Ernst & Young")

    def test_the_list_is_followed_only_where_it_is_the_better(self):
        for ours, listed, caption, body, want in (
            ("Perez Pacard", "Pacard", "Perez Pacard", "", "Pacard"),
            ("Mayor", "Mayor of N.Y.", "The Mayor", "", "Mayor of N.Y."),
            ("State", "Illinois", "The State", "", "Illinois"),
            ("Debenedictis", "DeBenedictis", "Debenedictis", "",
             "DeBenedictis"),
            ("Schaick", "Van Schaick", "Van Schaick", "", "Van Schaick"),
            # Our spelling is the opinion's own, and theirs a later editor's.
            ("M'Intosh", "McIntosh", "William M'Intosh", "", None),
            ("CASA, Inc.", "Casa, Inc.", "CASA, Inc.", "", None),
            # The list leaves out a relator, a city's name, a company's word.
            ("Kansas ex rel. Johnston", "Kansas",
             "Kansas ex rel. Johnston", "", None),
            ("Bristol-Myers Squibb Co.", "Bristol-Myers Squibb",
             "Bristol-Myers Squibb Company", "", None),
            ("Barret", "Barbet", "Barret", "Barret said", None),
            ("Packard", "Packar", "Packard", "Packard sued", None),
        ):
            with self.subTest(ours):
                self.assertEqual(name_corrections._side_as_listed(
                    ours, listed, caption, body), want)

    def test_a_ship_is_not_a_person(self):
        """CourtListener leaves out a ship's "The", and what is left was cited
        as a person's surname: "Flora"."""
        for record, cite, name in (
                ("Marianna Flora", "11 Wheat. 1", "The Marianna Flora"),
                ("Mariana Flora", "24 U.S. 1", "The Marianna Flora"),
                ("THE MARIANNA FLORA. The Vice Consul of Portugal, Claimant",
                 "24 U.S. 1", "The Marianna Flora"),
                ("Thomas Gibbons", "12 U.S. 421", "The Thomas Gibbons"),
                # Another case, cited wrongly, is not renamed.
                ("Thomas Jones", "24 U.S. 1", "Jones"),
                ("Gibbons v. Ogden", "24 U.S. 1", "Gibbons v. Ogden")):
            with self.subTest(record=record):
                self.assertTrue(bluebook_display_name({
                    "caseName": record, "citation": [cite],
                    "court_id": "scotus"}).startswith(f"{name}, "))

    def test_the_reader_s_own_edit_comes_first(self):
        blocks = _page("JEFERSON ET AL. v. FINK ET AL.", "247 U.S. 288 (1918)")
        item = {"citation": ["247 U.S. 288"], "court_id": "scotus"}
        with patch("opinion_citation.load_config", return_value={}):
            made = OpinionCitation(blocks, item)
            self.assertIn("Jefferson v. Fink", made.automatic())
        edits = update_overrides({}, made.keys, "Jeferson v. Fink, my way")
        with patch("opinion_citation.load_config",
                   return_value={"citation_overrides": edits}):
            self.assertEqual(OpinionCitation(blocks, item).edited,
                             "Jeferson v. Fink, my way")

    def test_a_textual_sentence_has_the_corrected_name_too(self):
        for caption, cite, name in (
            ("THE MAYOR v. GEORGE MILN", "36 U.S. 102",
             "Mayor of New York v. Miln"),
            ("SAINT PAUL MERCURY INDEMNITY CO. v. RED CAB COMPANY",
             "303 U.S. 283", "St. Paul Mercury Indemnity Co. v. Red Cab Co."),
            ("NATIONAL LABOR RELATIONS BOARD v. NOEL CANNING",
             "573 U.S. 513", "NLRB v. Noel Canning"),
        ):
            blocks = _page(caption, f"{cite} (1999)")
            facts = read_facts(blocks, {"citation": [cite]})
            with self.subTest(caption):
                self.assertEqual(name_in_text(facts, (cite,), blocks), name)


if __name__ == "__main__":
    unittest.main()
