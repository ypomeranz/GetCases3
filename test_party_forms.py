"""Parties a caption writes in a way the Bluebook does not (bluebook_names)."""

import unittest

from bluebook_names import abbreviate_case_name


class PartyFormTests(unittest.TestCase):

    def check(self, names):
        for caption, cited in names.items():
            with self.subTest(caption=caption):
                self.assertEqual(abbreviate_case_name(caption), cited)
                self.assertEqual(abbreviate_case_name(cited), cited)

    def test_the_commissioner_of_internal_revenue(self):
        """Rule 10.2.1(j)."""
        self.check({
            "Freytag v. Commissioner of Internal Revenue":
                "Freytag v. Comm'r",
            "Commissioner of Internal Revenue v. Banks": "Comm'r v. Banks",
        })

    def test_the_courts_own_short_form_of_association(self):
        self.check({
            "California Bankers Assn. v. Shultz":
                "Cal. Bankers Ass'n v. Shultz",
            "National Collegiate Athletic Assn. v. Alston": "NCAA v. Alston",
            "Volpe v. D.C. Federation of Civic Assns.":
                "Volpe v. D.C. Fed'n of Civic Ass'ns",
        })

    def test_a_government_and_who_acts_for_it(self):
        self.check({
            "Dow Chemical Co. v. United States, by and through Administrator, "
            "Environmental Protection Agency": "Dow Chem. Co. v. United States",
            "Sweezy v. New Hampshire, by Wyman, Attorney General":
                "Sweezy v. New Hampshire",
            "United States, Trustee v. Oregon": "United States v. Oregon",
        })

    def test_a_railroad_s_cities_are_not_one(self):
        self.assertIn("Chi.", abbreviate_case_name(
            "New York, Chicago & St. Louis R.R. Co. v. Smith"))


if __name__ == "__main__":
    unittest.main()
