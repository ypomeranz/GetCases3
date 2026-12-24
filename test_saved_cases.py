"""Suggestions from the cases read before (saved_cases)."""

import unittest

from saved_cases import SavedCases


def _record(sid, name, *cites, court="ca2", year="1947"):
    return {"scholar_id": sid, "name": name, "cites": list(cites),
            "court": court, "year": year}


class SavedCasesTests(unittest.TestCase):

    def setUp(self):
        self.saved = SavedCases([
            _record("1", "UNITED STATES v. CARROLL TOWING CO.",
                    "159 F.2d 169"),
            _record("2", "Heller v. District of Columbia",
                    "670 F. 3d 1244", court="cadc", year="2011"),
            _record("3", "District of Columbia v. Heller", "554 U.S. 570",
                    court="scotus", year="2008"),
            _record("4", "Lynch v. Roe Wood Products", "735 A.2d 1129"),
        ])

    def ids(self, text):
        return [c.scholar_id for c in self.saved.suggest(text)]

    def test_a_name_being_typed(self):
        self.assertEqual(self.ids("carr"), ["1"])
        self.assertEqual(self.ids("united states v. carroll t"), ["1"])

    def test_the_supreme_court_s_are_the_index_s_to_suggest(self):
        self.assertEqual(self.ids("heller"), ["2"])

    def test_the_parties_are_on_the_sides_typed(self):
        self.assertEqual(self.ids("roe v. w"), [])

    def test_a_citation_being_typed_however_spaced(self):
        for typed in ("159 f2d 1", "159 F.2d 169", "159 f. 2d"):
            self.assertEqual(self.ids(typed), ["1"], typed)
        self.assertEqual(self.ids("670 F.3d 1244"), ["2"])
        self.assertEqual(self.ids("159 f3d"), [])

    def test_nothing_for_a_number_or_a_letter(self):
        for typed in ("", "159", "c", None):
            self.assertEqual(self.ids(typed), [], typed)

    def test_named_as_the_bluebook_cites_it(self):
        self.assertEqual(self.saved.cases[0].name,
                         "United States v. Carroll Towing Co.")


if __name__ == "__main__":
    unittest.main()
