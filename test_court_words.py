"""A court or a year typed beside a case's name (court_words), and what
Spotlight suggests for it (case_suggestions)."""

import unittest
from types import SimpleNamespace
from unittest import mock

import appeals_index
import case_suggestions
import court_words
import name_index
import scotus_index
import states_index


def _read(text, read=court_words.read):
    """(name, courts and states, years) read from *text*, or None."""
    reading = read(text)
    if reading is None:
        return None
    w = reading.wanted
    return (reading.name, " ".join(sorted(w.courts | w.states)),
            (w.first, w.last) if w.dated else None)


class ReadingTests(unittest.TestCase):

    def test_a_state_however_it_is_written(self):
        for text in ("palsgraf ny", "palsgraf N.Y.", "palsgraf n. y.",
                     "palsgraf new york", "palsgraf, New York",
                     "palsgraf (N.Y.)", "palsgraf in new york"):
            with self.subTest(text=text):
                self.assertEqual(_read(text), ("palsgraf", "new york", None))
        for state in ("wis", "wisc", "Wis.", "wi", "wisconsin"):
            with self.subTest(state=state):
                self.assertEqual(_read(f"vosburg {state}"),
                                 ("vosburg", "wisconsin", None))

    def test_a_court(self):
        for text, court in {
                "9th cir": "ca9", "9th Cir.": "ca9", "ninth circuit": "ca9",
                "9 cir": "ca9", "ca9": "ca9", "D.C. Cir.": "cadc",
                "fed cir": "cafc", "scotus": "scotus", "S.D.N.Y.": "nysd",
                "cal ct app": "calctapp", "cal app": "calctapp",
                "california court of appeal": "calctapp",
                "ny app div": "nyappdiv", "court of appeals of new york": "ny",
                "ohio supreme court": "ohio", "del ch": "delch",
                "tex crim app": "texcrimapp",
                "us court of appeals for the second circuit": "ca2",
        }.items():
            with self.subTest(text=text):
                self.assertEqual(_read(f"jones {text}"), ("jones", court, None))

    def test_years(self):
        for text, years in {
                "roe 1973": (1973, 1973), "roe (1973)": (1973, 1973),
                "roe in 1973": (1973, 1973), "roe 1970s": (1970, 1979),
                "roe 1970-1975": (1970, 1975), "roe since 1990": (1990, 9998),
                "roe before 1900": (1, 1900)}.items():
            with self.subTest(text=text):
                self.assertEqual(_read(text), ("roe", "", years))
        for text in ("roe tex 1973", "roe 1973 tex", "Roe (Tex. 1973)"):
            with self.subTest(text=text):
                name, court, years = _read(text)
                self.assertEqual((name.lower(), court, years),
                                 ("roe", "texas", (1973, 1973)))

    def test_a_state_that_is_a_party_or_in_ones_name_is_not_the_court(self):
        for text in ("smith v new york", "smith v. N.Y.", "bank of new york",
                     "new york times v sullivan", "in re california",
                     "smith v west virginia", "state v ohio", "ny"):
            with self.subTest(text=text):
                self.assertIsNone(court_words.read(text))

    def test_nor_is_a_citation_or_a_word_still_being_typed(self):
        for text in ("248 n.y. 339", "palsgraf 248 ny 339", "12 cal 4th",
                     "palsgraf 248 ny", "smith v jones in", "smith v jones co",
                     "Smith v. Acme, In", "Smith v. Acme, Co", "Smith v. A"):
            with self.subTest(text=text):
                self.assertIsNone(court_words.read(text))

    def test_the_state_of_a_commonwealth_s_case(self):
        for text in ("Privitt v. Commonwealth (Ky. 1938)",
                     "Privitt v. Commonwealth Ky. 1938"):
            with self.subTest(text=text):
                self.assertEqual(_read(text), (
                    "Privitt v. Commonwealth", "kentucky", (1938, 1938)))

    def test_what_is_unfinished_misspelled_or_first_is_guessed_at(self):
        for text, answer in {
                "palsgraf new y": ("palsgraf", "new york", None),
                "jones ninth": ("jones", "ca9", None),
                "smith pensylvania": ("smith", "pennsylvania", None),
                "roe 197": ("roe", "", (1970, 1979)),
                "9th cir jones": ("jones", "ca9", None),
                "1973 roe": ("roe", "", (1973, 1973))}.items():
            with self.subTest(text=text):
                self.assertIsNone(court_words.read(text))
                self.assertEqual(_read(text, court_words.guess), answer)


STATES = states_index.Index(
    "N.Y.\tCal.\tCal. App. 2d\tWis.\tN.Y. Ch.\n" + "".join(
        "\t".join(line) + "\n" for line in (
            ("Palsgraf v. Long Island R.R. Co.", "248 N.Y. 339", "ny", "1928"),
            ("People v. Anderson", "6 Cal. 628", "cal", "1972"),
            ("Anderson v. Moore", "3 Wis. 1", "wis", "1854"),
            ("Anderson v. California", "5 Wis. 9", "wis", "1856"),
            ("Anderson v. Bell", "9 Cal. App. 2d 7", "calctapp", "1935"),
            ("Moore v. Anderson", "2 N.Y. Ch. 5", "N.Y. Ch.", "1835"))))
APPEALS = appeals_index.Index("".join("\t".join(line) + "\n" for line in (
    ("Anderson v. Calderon", "232", "f3d", "1053", "ca9", "2000"),
    ("Anderson v. Reno", "190", "f3d", "930", "ca2", "1999"))))


class SuggestionTests(unittest.TestCase):

    def setUp(self):
        for patch in (
                mock.patch.object(states_index.FILE, "loaded", STATES),
                mock.patch.object(appeals_index.FILE, "loaded", APPEALS),
                mock.patch.object(scotus_index, "ready", lambda: False)):
            patch.start()
            self.addCleanup(patch.stop)
        self.cases = case_suggestions.CaseSuggestions(SimpleNamespace())

    def names(self, text):
        return [case.name for case in self.cases.for_text(text)]

    def test_a_court_picks_among_the_cases_of_a_name(self):
        self.assertEqual(self.names("anderson 9th cir"),
                         ["Anderson v. Calderon"])
        self.assertEqual(self.names("palsgraf ny"),
                         ["Palsgraf v. Long Island R.R. Co."])
        self.assertEqual(self.names("anderson (Cal. Ct. App.)"),
                         ["Anderson v. Bell"])
        # A court with no id of its own is its state's all the same.
        self.assertEqual(self.names("anderson new york"),
                         ["Moore v. Anderson"])

    def test_a_year_does(self):
        self.assertEqual(self.names("anderson 1972"), ["People v. Anderson"])
        self.assertEqual(self.names("anderson wis 1854"),
                         ["Anderson v. Moore"])

    def test_a_state_may_be_the_party_or_the_court(self):
        names = self.names("anderson california")
        self.assertEqual(names[0], "Anderson v. California")
        self.assertLessEqual({"Anderson v. Bell", "People v. Anderson"},
                             set(names))
        self.assertNotIn("Anderson v. Moore", names)

    def test_the_nearest_is_given_where_nothing_is_as_asked(self):
        self.assertEqual(self.names("anderson wis 1855"),
                         ["Anderson v. Moore", "Anderson v. California"])
        self.assertEqual(self.names("palsgraf ny 1950"),
                         ["Palsgraf v. Long Island R.R. Co."])
        self.assertEqual(self.names("palsgraf ny ct app 192"),
                         ["Palsgraf v. Long Island R.R. Co."])

    def test_the_list_stays_while_the_court_is_being_typed(self):
        whole = "palsgraf new york 1928"
        for n in range(4, len(whole) + 1):
            with self.subTest(text=whole[:n]):
                self.assertEqual(self.names(whole[:n]),
                                 ["Palsgraf v. Long Island R.R. Co."])


class LookingTests(unittest.TestCase):

    def test_those_asked_for_are_found_past_many_others(self):
        many = "".join(f"Smith v. Jones\t{n} Cal. 1\tcal\t1900\n"
                       for n in range(name_index.LOOKS + 50))
        index = states_index.Index(
            f"Cal.\tWis.\n{many}Smith v. Jones\t9 Wis. 9\twis\t1901\n")
        wanted = court_words.read("smith wis").wanted
        self.assertEqual([case.court for _tier, case in index.ranked(
            "smith", 6, wanted)], ["wis"])

    def test_what_was_found_for_one_letter_serves_the_next(self):
        first = STATES.suggest("anderson")
        with mock.patch.object(name_index.NameIndex, "_holding",
                               side_effect=AssertionError("looked again")):
            self.assertEqual(STATES.suggest("anderson"), first)


if __name__ == "__main__":
    unittest.main()
