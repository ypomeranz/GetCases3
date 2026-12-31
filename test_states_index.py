"""The states' cases at hand offline (states_index), and how they are listed
(tools/build_states_index)."""

import sys
import unittest
from collections import Counter
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent / "tools"))

import build_states_index as builder
import court_catalog
import states_index
import typed_lookup
from spotlight_view import badge_text
from states_index import Case, Index

LINES = """\
N.Y.\tN.Y.2d\tN.E.\tCal.\tCal. 4th\tCal. App.\tWash. 2d\tN.J.
Palsgraf v. Long Island R.R. Co.\t248 N.Y. 339;162 N.E. 99\tny\t1928
Doe v. Roe\t248 Cal. App. 3\tcalctapp\t1967
Ames v. Bell\t248 N.Y. 33\tny\t1928
Cole v. Dunn\t12 Cal. 4th 5\tcal\t1995
Eads v. Fox\t12 Cal. 45\tcal\t1859
Gay v. Hill\t104 Wash. 2d 677\twash\t1985
State v. Shackelford\t150 N.J. 355\tnj\t2010
State v. S. Ry. Co.\t145 N.J. 495\tnj\t1907
State v. Shack\t58 N.J. 297\tnj\t1971
"""


class IndexTests(unittest.TestCase):
    def setUp(self):
        self.index = Index(LINES)

    def cites(self, text, **options):
        return [case.cite for case in self.index.suggest(text, **options)]

    def test_a_case_is_made_of_its_line(self):
        self.assertEqual(self.index.suggest("palsg"), [Case(
            "Palsgraf v. Long Island R.R. Co.", ("248 N.Y. 339",
                                                 "162 N.E. 99"),
            "ny", "1928")])

    def test_by_any_of_its_citations_whole_or_not(self):
        for text, cites in (
                ("248 N.Y. 339", ["248 N.Y. 339"]),
                ("162 ne 99", ["248 N.Y. 339"]),
                ("248 ny 33", ["248 N.Y. 33", "248 N.Y. 339"]),
                ("248 N.Y.", ["248 N.Y. 339", "248 N.Y. 33"]),
                ("248 c", ["248 Cal. App. 3"]),
                ("12 Cal. 4", ["12 Cal. 45", "12 Cal. 4th 5"]),
                ("12 cal 4th", ["12 Cal. 4th 5"]),
                ("104 Wn.2d 677", ["104 Wash. 2d 677"]),
                ("248 N.Y. 34", []), ("410 U.S. 113", []), ("248", [])):
            with self.subTest(text=text):
                self.assertEqual(sorted(self.cites(text)), sorted(cites))
        self.assertEqual(self.cites("248 ny 33"),
                         ["248 N.Y. 33", "248 N.Y. 339"])

    def test_a_name_with_its_citation_or_year(self):
        self.assertEqual(
            self.cites("Palsgraf v. Long Island R.R. Co., 248 N.Y. 339"),
            ["248 N.Y. 339"])
        self.assertEqual(self.cites("ames 1928"), ["248 N.Y. 33"])

    def test_the_name_typed_before_one_that_only_starts_so(self):
        self.assertEqual(self.cites("state v. shack"),
                         ["58 N.J. 297", "150 N.J. 355"])
        # One letter is always a start.
        self.assertEqual(self.cites("state v. s")[0], "150 N.J. 355")

    def test_an_index_that_is_not_there(self):
        for text in ("smith", "12 Cal. 4"):
            self.assertEqual(Index("").suggest(text), [])


class ShippedIndexTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.index = states_index.index()

    def test_well_known_cases_as_they_are_typed(self):
        for text, cite, court, year in (
                ("palsgraf v. l", "248 N.Y. 339", "ny", "1928"),
                ("tarasoff", "17 Cal. 3d 425", "cal", "1976"),
                ("katko v. br", "183 N.W.2d 657", "iowa", "1971"),
                ("pierson v. post", "3 Cai. R. 175", "nysupct", "1805"),
                ("commonwealth v. hunt", "45 Mass. 111", "mass", "1842"),
                ("in re quinlan", "70 N.J. 10", "nj", "1976"),
                ("people v. zackow", "254 N.Y. 192", "ny", "1930"),
                ("smith v. van gorkom", "488 A.2d 858", "del", "1985")):
            with self.subTest(text=text):
                self.assertEqual(
                    [(c.cite, c.court, c.year)
                     for c in self.index.suggest(text)[:1]],
                    [(cite, court, year)])

    def test_every_line_can_be_shown(self):
        for i in range(0, len(self.index), 997):
            case = self.index._case(i)
            self.assertTrue(case.name)
            self.assertRegex(case.year, r"^(1[678]|19|20)\d\d$")
            for cite in case.cites:
                self.assertRegex(cite, r"^\d+ [A-Z].* \d+$")
            # A court is one the app knows, or is given as it is cited.
            self.assertTrue(case.court in court_catalog.COURT_BLUEBOOK
                            or "." in case.court, case.court)


class OpeningTests(unittest.TestCase):
    def test_a_known_case_is_not_read_again_from_its_citation(self):
        # "1 Doug. 390" as typed is an English report.
        app = mock.Mock()
        lookup = typed_lookup.TypedLookup(app)
        with mock.patch.object(lookup, "open_case") as opened:
            self.assertTrue(lookup.open_known("Clark v. Holmes",
                                              "1 Doug. 390", "1844"))
        self.assertEqual(opened.call_args.args[:5], (
            "Clark v. Holmes, 1 Doug. 390", "Clark v. Holmes", "1 Doug. 390",
            "", "1844"))

    def test_with_no_one_to_ask(self):
        app = mock.Mock()
        app.scholar_fetcher.return_value = None
        app._token_var.get.return_value = ""
        self.assertFalse(typed_lookup.TypedLookup(app).open_known(
            "Clark v. Holmes", "1 Doug. 390", "1844"))


def _case(abbr, caption, *cites, court="ny", state="N.Y.", year="1928"):
    return {"abbr": abbr, "caption": caption, "cites": list(cites),
            "court": court, "state": state, "year": year}


class BuilderTests(unittest.TestCase):
    def test_a_line(self):
        for case, name, cites in (
                (_case("People v. Zackowitz",
                       "The People of the State of New York, Respondent, v. "
                       "Joseph Zackowitz, Appellant", "254 N.Y. 192"),
                 "People v. Zackowitz", ["254 N.Y. 192"]),
                (_case("Wood v. Goodridge", "Wood v. Goodridge",
                       "6 Cush. 117", "60 Mass. 117", court="mass",
                       state="Mass."),
                 "Wood v. Goodridge", ["60 Mass. 117", "6 Cush. 117"]),
                (_case("Doe v. Roe", "Doe v. Roe", "2003 MT 12",
                       "294 Pac. 26", "1 Mont. 2", "1999 WL 1",
                       court="mont", state="Mont."),
                 "Doe v. Roe", ["1 Mont. 2", "294 P. 26", "2003 MT 12"]),
                (_case("Doe v. Roe", "Doe v. Roe", "876 N.Y.S.2d 409",
                       "61 A.D.3d 33"),
                 "Doe v. Roe", ["61 A.D.3d 33", "876 N.Y.S.2d 409"]),
                (_case("Doe v. Roe", "Doe v. Roe", "571 So.2d 422",
                       court="fla", state="Fla."),
                 "Doe v. Roe", ["571 So. 2d 422"]),
                (_case("In re Quinlan", "IN THE MATTER OF KAREN QUINLAN. "
                       "PETITION OF JOSEPH QUINLAN", "70 N.J. 10",
                       court="nj", state="N.J."),
                 "In re Quinlan", ["70 N.J. 10"])):
            with self.subTest(case=case["cites"]):
                self.assertEqual(builder.line(case)[:2], (name, cites))
        self.assertIsNone(builder.line(_case("A v. B", "A v. B", "1999 WL 1")))

    def test_a_case_in_two_reports_is_there_once(self):
        rows = [("Doe v. Roe", ["1 Cal. 2"], "cal", "1850"),
                ("Doe v. Roe", ["3 P. 4", "1 Cal. 2"], "cal", "1850"),
                ("Ames v. Bell", ["1 Cal. 2"], "cal", "1850")]
        self.assertEqual([row[:2] for row in builder._once(rows)], [
            ("Doe v. Roe", ["1 Cal. 2", "3 P. 4"]),
            ("Ames v. Bell", ["1 Cal. 2"])])

    def test_the_longer_and_the_leaders_of_their_decade_are_chosen(self):
        def case(name, rank, words, decade="185", highest=True):
            return {"name": name, "rank": rank, "words": words,
                    "kind": (highest, decade)}

        cases = [case("cited", .9, 1000), case("long", .8, 10000),
                 case("short", .85, 200), case("other", .9, 1000, "185",
                                               False)]
        seen = Counter({(True, "185"): 3, (False, "185"): 1})
        with mock.patch.multiple(builder, HIGHEST=2, OTHERS=1):
            self.assertEqual(
                {c["name"] for c in builder.chosen(cases, seen)},
                {"cited", "long", "other"})

    def test_courts(self):
        for abbr, name, year, court in (
                ("N.J.", "Supreme Court of New Jersey", "1976", "nj"),
                ("Ky. Ct. App.", "Kentucky Court of Appeals", "1921", "ky"),
                ("Ky. Ct. App.", "Kentucky Court of Appeals", "1990",
                 "kyctapp"),
                ("Cal. Dist. Ct. App.", "District Court of Appeal of the "
                 "State of California", "1941", "calctapp"),
                ("N.Y. Ch.", "New York Court of Chancery", "1840",
                 "nychanct"),
                ("Tex. Prov.", "Provisional Court", "1840", "Tex. Prov.")):
            with self.subTest(abbr=abbr, year=year):
                self.assertEqual(builder._court(abbr, name, year), court)
        self.assertEqual(badge_text("N.Y. Ch."), "N.Y. Ch.")

    def test_an_abbreviation_two_courts_share_is_the_one_sitting(self):
        for _state, courts in court_catalog.STATE_COURTS:
            for court_id, abbr, _name in courts:
                self.assertEqual(court_catalog.court_id_named(abbr), court_id)


if __name__ == "__main__":
    unittest.main()
