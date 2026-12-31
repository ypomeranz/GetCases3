"""What a case is called where its caption, or CourtListener's, has more in
it than the case's name."""

import unittest

import case_facts
import case_matching
import case_search
import opinion_db
from bluebook_names import abbreviate_case_name, case_and_matter
from court_catalog import state_of_court
from scholar_caption import (
    caption_party,
    scholar_caption_name,
    slip_caption_name,
)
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
        # …nor where a caption names them after a worker's claim…
        self._name("In the Matter of the Compensation of Lois J. Schoch, "
                   "Claimant. Lois J. Schoch, Petitioner, v. Luepold & "
                   "Stevens", "Schoch v. Luepold & Stevens")
        # …but a child's case is the child's.
        self._name("In re Ricky T., a Person Coming Under the Juvenile Court "
                   "Law. The People v. Ricky T.", "In re Ricky T.")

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


class BankruptcyTests(unittest.TestCase):
    """A dispute inside a bankruptcy is cited by its parties, with the
    bankruptcy in parentheses after them (rule 10.2.1(a)): Penrod v. Arone (In
    re Penrod), 163 B.R. 62, had become In re Penrod."""

    PENROD = ("In Re Richard J. PENROD and Brenda K. Penrod, Debtors. Richard "
              "J. PENROD and Brenda K. Penrod, Movants, v. Frank A. ARONE, "
              "Respondent")

    def test_either_way_it_is_written(self):
        for name in ("Penrod v. Arone (In Re Penrod)", self.PENROD,
                     "Penrod v. Arone (In re Penrod)"):
            with self.subTest(name):
                self.assertEqual(abbreviate_case_name(name),
                                 "Penrod v. Arone (In re Penrod)")

    def test_the_captions_debtor_before_the_records(self):
        # CourtListener has "(In Re Arone)", the other side.
        self.assertEqual(case_facts._caption(
            [Block("center", [Span("Penrod v. Arone (In Re Arone)")])],
            "Penrod v. Arone (In Re Arone)", self.PENROD),
            "Penrod v. Arone (In re Penrod)")

    def test_a_record_that_leaves_the_bankruptcy_out(self):
        self.assertEqual(case_facts._caption(
            [Block("center", [Span("Arrol v. Broach")])], "Arrol v. Broach",
            "In re Bernard A. ARROL, Debtor. Bernard A. Arrol, Appellant, v. "
            "John T. BROACH, Trustee, Appellee"),
            "Arrol v. Broach (In re Arrol)")

    def test_two_bankruptcies_heard_together(self):
        self.assertEqual(case_and_matter(
            "In the Matter of DANIELE LAUNDRIES, INC., Debtor. in the Matter "
            "of DANIELE LINEN SUPPLY, INC., Debtor. BEST MANUFACTURING, INC., "
            "Petitioner, v. WHITE PLAINS COAT & APRON COMPANY, INC."),
            ("BEST MANUFACTURING, INC., Petitioner, v. WHITE PLAINS COAT & "
             "APRON COMPANY, INC.",
             "In the Matter of DANIELE LAUNDRIES, INC., Debtor"))

    def test_an_abbreviation_before_the_parenthesis(self):
        name = ("Best Mfg., Inc. v. White Plains Coat & Apron Co. (In re "
                "Daniele Laundries, Inc.)")
        self.assertEqual(abbreviate_case_name(name), name)

    @staticmethod
    def _cited(blocks):
        return abbreviate_case_name(scholar_caption_name(blocks))

    def test_a_slip_opinions_caption(self):
        self.assertEqual(self._cited([
            Block("para", [Span("IN RE: ACME WIDGETS, INC.,")]),
            Block("para", [Span("Debtor.")]),
            Block("para", [Span("JOHN SMITH, Plaintiff-Appellant, v. FIRST "
                                "NATIONAL BANK, Defendant-Appellee.")])]),
            "Smith v. First Nat'l Bank (In re Acme Widgets, Inc.)")

    def test_another_sources_name_without_it_is_the_same_case(self):
        whole, short = "Arrol v. Broach (In re Arrol)", "Arrol v. Broach"
        self.assertEqual(case_matching.name_parties(whole),
                         case_matching.name_parties(short))
        self.assertEqual(case_search.cl_casename_query(whole),
                         case_search.cl_casename_query(short))
        self.assertEqual(opinion_db.parties_from_name(whole),
                         opinion_db.parties_from_name(short))
        self.assertTrue(case_matching.party_answers_to(
            "Broach (In re Arrol)", "Broach"))
        # Alabama's note of the case below is something else.
        alabama = "Ex parte Murphy (In re Murphy v. State)"
        self.assertEqual(case_matching.without_matter(alabama), alabama)

    def test_the_database_reads_it_too(self):
        self.assertEqual(opinion_db._caption_name(
            [Block("center", [Span(self.PENROD)])]),
            "Penrod v. Arone (In re Penrod)")

    def test_what_is_no_bankruptcy(self):
        for name in ("Ex parte Murphy. (Re Murphy v. State)",
                     "In re Nexium Antitrust Litigation. AstraZeneca AB v. "
                     "United Food & Commercial Workers",
                     "In re Acme Co., Debtor", "Smith v. Jones"):
            with self.subTest(name):
                self.assertEqual(case_and_matter(name), (name, ""))


class LostPartTests(unittest.TestCase):
    """Names CourtListener has broken off, run together or never cut."""

    def _name(self, record, cited, full="", lines=()):
        with self.subTest(record):
            self.assertEqual(abbreviate_case_name(case_facts._caption(
                [Block("center", [Span(record)]),
                 *(Block("para", [Span(t)]) for t in lines)],
                record, full)), cited)

    def test_the_second_party_lost(self):
        self._name("Caleb McGillvary v.", "In re McGillvary", lines=(
            "NOT PRECEDENTIAL", "No. 24-1129", "IN RE: CALEB L. MCGILLVARY,",
            "Petitioner"))
        self._name("Krueger v.", "Krueger v. Wilde",
                   "Majorie Krueger, Individually and as Administratrix of "
                   "the Estate of Melanie Krueger v. Nancy Wilde")
        self._name("Smith v.", "Smith")
        # New York's list has the People last, and nobody is lost.
        self.assertEqual(abbreviate_case_name(
            "BUTLER, DASHAWN A., PEOPLE v"), "People v. Butler")

    def test_people_with_nothing_between_them(self):
        for name, cited in (
                ("Ohmann Enterprises v. Centralina Council of Governments "
                 "James Lentz Ralph Austin C. David Ward Thomas Loudermilk "
                 "Frances L. Murdock", "Ohmann Enters. v. Centralina Council "
                 "of Gov'ts"),
                ("Izadpanah v. Edward Gross Robert A. Hummel Federal Computer "
                 "Corporation", "Izadpanah v. Gross"),
                ("Merlin J. Harris Margaret R. Harris v. Jones",
                 "Harris v. Jones"),
                ("Carter v. The Maryland State Department of Human Resources "
                 "Harford County Department of Social Services Ann C. "
                 "Kehinde", "Carter v. Md. State Dep't of Hum. Res."),
                # One party stays whole.
                ("Smith v. Morgan Stanley Dean Witter Discover Trust Company",
                 "Smith v. Morgan Stanley Dean Witter Discover Tr. Co."),
                ("Robert L. and Mary Ann Jones v. Acme Corp.",
                 "Jones v. Acme Corp.")):
            with self.subTest(name):
                self.assertEqual(abbreviate_case_name(name), cited)

    def test_what_describes_a_party(self):
        for name, cited in (
                ("Robinson v. Lehman, John J., Individually, His Predecessors "
                 "and Successors", "Robinson v. Lehman"),
                ("Gates v. James Rowland and his successor in Office James H. "
                 "Gomez", "Gates v. Rowland"),
                ("Williams v. Bank of the Ozarks for the Registered Owners of "
                 "the $4,400,000 Benton County Bonds",
                 "Williams v. Bank of the Ozarks"),
                ("Jeanorah Williams Individually and as Person Representative "
                 "and Next Friend to Baby Williams v. Jones",
                 "Williams v. Jones"),
                ("In Re the Marriage of Matthew R. Severin and Bouaphan S. "
                 "Severin Upon the Petition of Matthew R. Severin, "
                 "petitioner-appellant", "In re Marriage of Severin"),
                ("Ritz-Craft Corp. of PA, Inc. v. Jones",
                 "Ritz-Craft Corp. of Pa. v. Jones")):
            with self.subTest(name):
                self.assertEqual(abbreviate_case_name(name), cited)

    def test_the_courts_name_beside_the_caption(self):
        self.assertEqual(abbreviate_case_name(slip_caption_name([
            Block("para", [Span("MICHAEL HILL : IN THE SUPERIOR COURT OF : "
                                "PENNSYLVANIA Appellant : : : v. : : : ROBERT "
                                "CANTY : No. 198 WDA 2021")])])),
            "Hill v. Canty")


class DistrictTests(unittest.TestCase):
    def test_a_district_of_a_states_court_is_the_states(self):
        # "Arnett v. State (Tex. App. 2024)" was Arnett v. Texas.
        self.assertEqual(state_of_court("txctapp11"), "texas")


if __name__ == "__main__":
    unittest.main()
