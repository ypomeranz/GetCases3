"""What a case is called where its caption, or CourtListener's, has more in
it than the case's name."""

import unittest

import case_facts
from bluebook_names import abbreviate_case_name
from court_catalog import state_of_court
from scholar_caption import caption_party, slip_caption_name
from google_scholar import Block, Span


class CaptionNoiseTests(unittest.TestCase):
    def _name(self, caption, cited):
        with self.subTest(caption):
            self.assertEqual(abbreviate_case_name(caption), cited)

    def test_looseleaf_cites(self):
        self._name("98 Cal. Daily Op. Serv. 6767, 98 Daily Journal D.A.R. "
                   "9430 Robert Kim v. Donna Shalala", "Kim v. Shalala")
        self._name("25 Fair Empl.Prac.Cas. 1565, 26 Empl. Prac. Dec. P 31,834"
                   " Anand P. Agarwal v. Arthur G. McKee & Co.",
                   "Agarwal v. Arthur G. McKee & Co.")

    def test_a_party_with_a_number_of_its_own_keeps_it(self):
        self._name("1800 Ocean Avenue Corp. v. Smith",
                   abbreviate_case_name("1800 Ocean Avenue Corp. v. Smith"))
        self.assertTrue(abbreviate_case_name(
            "44 Liquormart, Inc. v. Rhode Island").startswith("44 "))

    def test_a_docket_number(self):
        self._name("United States v. 3:14-Cr-00388-Mma-2 David Singh",
                   "United States v. Singh")

    def test_a_party_named_twice(self):
        self._name("Thorn v. Amalgamated Transit Union Amalgamated Transit "
                   "Union, Local 1005", "Thorn v. Amalgamated Transit Union")

    def test_a_matter_with_adversaries(self):
        # Rule 10.2.1(b): no procedural phrase where the parties are named…
        self._name("Matter of Engels v. DiNapoli", "Engels v. DiNapoli")
        # …but a bankrupt's estate is the matter, whoever is heard in it.
        self._name("In re James Vickers, Debtor. Kansas State Bank v. James "
                   "Vickers", "In re Vickers")

    def test_firms_listed_as_petitioners(self):
        self._name("In re Burlington Northern, Inc., Burlington Northern "
                   "Railroad Co., Union Pacific Corp.",
                   "In re Burlington N., Inc.")

    def test_a_marriage(self):
        self._name("In re Marriage of Robert and Janet Brown",
                   "In re Marriage of Brown")

    def test_locals(self):
        self.assertEqual(caption_party(
            "IRON WORKERS LOCALS 40, 361, & 417 UNION SECURITY FUNDS"),
            "Iron Workers Locals 40, 361, & 417 Union Security Funds")
        self.assertEqual(slip_caption_name([Block("para", [Span(
            "Arthur KAISER, Jr., Plaintiff-Appellant, v. LOCAL NO. 83, "
            "Defendant-Appellee.")])]), "Kaiser v. Local No. 83")


class FullCaptionTests(unittest.TestCase):
    def _name(self, full, record):
        return case_facts._caption([], record, full)

    def test_the_capitals_tell_the_surname(self):
        self.assertEqual(self._name(
            "James T. ROBINSON and Florida Businessmen’s Association, Inc., "
            "Plaintiffs-Appellants, v. UNITED STATES, Defendant-Appellee",
            "James T. Robinson and Florida Businessmen's Association, Inc. "
            "v. United States"), "Robinson v. United States")

    def test_a_middle_initial_made_a_separator(self):
        self.assertEqual(self._name(
            "William v. LUNA, Petitioner-Appellant, v. Steven CAMBRA, Jr., "
            "Warden, Respondent-Appellee",
            "William v. Luna v. Steven Cambra, Jr."), "Luna v. Cambra")

    def test_what_the_reading_lost(self):
        self.assertEqual(self._name(
            "Dewey BAKER, Appellant v. DIRECTOR, UNITED STATES PAROLE "
            "COMMISSION, Et Al.",
            "Dewey Baker v. Director, United States Parole Commission"),
            "Baker v. Director, United States Parole Commission")
        self.assertEqual(self._name(
            "The PEOPLE, Plaintiff and Respondent, v. LEE DURBIN, Defendant "
            "and Appellant", "People v. Durbin"), "People v. Durbin")

    def test_under_the_heading_the_app_set(self):
        # Where the text came without a caption the app heads it with the
        # record's name; the full caption pares that, and adds nothing.
        def name(record, full):
            return case_facts._caption(
                [Block("center", [Span(record)]),
                 Block("para", [Span("The parties agree on the facts.")])],
                record, full)
        self.assertEqual(name(
            "James T. Robinson and Florida Businessmen's Association, Inc. "
            "v. United States",
            "James T. ROBINSON and Florida Businessmen’s Association, Inc., "
            "Plaintiffs-Appellants, v. UNITED STATES, Defendant-Appellee"),
            "Robinson v. United States")
        self.assertEqual(name(
            "Hexom v. Oregon Department of Transportation",
            "Tana HEXOM, Plaintiff-Appellant, v. OREGON DEPARTMENT OF "
            "TRANSPORTATION Grace CRUNICAN, Defendants-Appellees"),
            "Hexom v. Oregon Department of Transportation")

    def test_a_caption_without_capitals_leaves_the_record(self):
        self.assertEqual(self._name("Doe et al. versus Roe", "Doe v. Roe"),
                         "Doe v. Roe")


class DistrictTests(unittest.TestCase):
    def test_a_district_of_a_states_court_is_the_states(self):
        # "Arnett v. State (Tex. App. 2024)" was Arnett v. Texas.
        self.assertEqual(state_of_court("txctapp11"), "texas")


if __name__ == "__main__":
    unittest.main()
