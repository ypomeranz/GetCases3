"""Reading what an opinion says became of a case it cites (case_treatment).
The passages are from opinions, some shortened."""

import time
import unittest

import case_treatment as ct


def case(name, *cites):
    return ct.NamedCase([name], cites)


MIRANDA = case("Miranda v. Arizona", "384 U.S. 436")
BOWERS = case("Bowers v. Hardwick", "478 U.S. 186")
ROE = case("Roe v. Wade", "410 U.S. 113")
CONLEY = case("Conley v. Gibson", "355 U.S. 41")
COLEMAN = case("Coleman v. Thompson", "501 U.S. 722")
ERIE = case("Erie R.R. v. Tompkins", "304 U.S. 64")
SPINELLI = case("Spinelli v. United States", "393 U.S. 410")
BATSON = case("Batson v. Kentucky", "476 U.S. 79")
SMITH = case("Smith v. Jones", "123 F.3d 456")


class SaidOfTheCaseTests(unittest.TestCase):
    def check(self, rows):
        for cited, text, kind, scope in rows:
            with self.subTest(text=text):
                sign = ct.read(text, cited)
                self.assertIsNotNone(sign)
                self.assertEqual((sign.kind, sign.scope), (kind, scope))

    def test_overruled(self):
        self.check([(cited, text, ct.OVERRULED, "") for cited, text in (
            (BOWERS, "Bowers v. Hardwick, 478 U.S. 186, 106 S.Ct. 2841, 92 "
                     "L.Ed.2d 140 (1986), overruled by Lawrence v. Texas, "
                     "539 U.S. 558 (2003)"),
            (BOWERS, "In Lawrence, the Court overruled Bowers and held that "
                     "a state cannot"),
            (BOWERS, "Lawrence v. Texas, 539 U.S. 558, 578 (2003) "
                     "(overruling Bowers v. Hardwick, 478 U.S. 186 (1986))"),
            (BOWERS, "Bowers v. Hardwick should be and now is overruled."),
            (ROE, "The Court's decision to overrule Roe and Casey is a "
                  "serious jolt"),
            (SPINELLI, "overruling Aguilar v. Texas, 378 U.S. 108, 84 S.Ct. "
                       "1509, 12 L.Ed.2d 723 (1964), and Spinelli v. United "
                       "States, 393 U.S. 410"),
        )])

    def test_the_other_ends_a_case_comes_to(self):
        self.check([
            (CONLEY, "is misplaced. Not only has Conley been abrogated by "
                     "Bell Atlantic v. Twombly, 550 U.S. 554", ct.ABROGATED,
             ""),
            (SMITH, "Smith v. Jones, 123 F.3d 456 (9th Cir. 1990), rev'd on "
                    "other grounds, 520 U.S. 1 (1997)", ct.REVERSED,
             ct.OTHER_GROUNDS),
            (SMITH, "Smith v. Jones, 123 F.3d 456, 460 (9th Cir. 1990), "
                    "superseded by statute, Civil Rights Act of 1991",
             ct.SUPERSEDED, ""),
            (SMITH, "Smith v. Jones, 123 F.3d 456 (9th Cir. 1990), overruled "
                    "in part by Doe v. Roe, 200 F.3d 1 (9th Cir. 2000)",
             ct.OVERRULED, ct.IN_PART),
            (SMITH, "the holding of Smith is no longer good law",
             ct.NO_LONGER_LAW, ""),
            (SMITH, "We decline to follow Smith v. Jones, 123 F.3d 456",
             ct.NOT_FOLLOWED, ""),
        ])

    def test_what_did_it(self):
        sign = ct.read("Bowers v. Hardwick, 478 U.S. 186 (1986), overruled "
                       "by Lawrence v. Texas, 539 U.S. 558 (2003)", BOWERS)
        self.assertEqual(sign.by, "Lawrence v. Texas, 539 U.S. 558 (2003)")
        self.assertTrue(sign.grave)

    def test_a_cause_before_it_with_parallel_citations(self):
        sign = ct.read(
            "handed down its decision in Bruton v. United States, 391 U.S. "
            "123, 88 S.Ct. 1620, 20 L.Ed.2d 476, overruling Delli Paoli v. "
            "United States, 352 U.S. 232, 77 S.Ct. 294",
            case("Delli Paoli v. United States", "352 U.S. 232"))
        self.assertEqual(sign.by, "Bruton v. United States, 391 U.S. 123")

    def test_a_cause_named_for_short(self):
        for end in ("", " …", ", 142 S. Ct. at 2242", ")."):
            sign = ct.read("Roe v. Wade, 410 U.S. 113 (1973), overruled by "
                           "Dobbs" + end, ROE)
            self.assertEqual(sign.by, "Dobbs")

    def test_a_case_is_not_what_ended_itself(self):
        sign = ct.read("Smith v. Jones, 123 F.3d 456 (9th Cir. 1990), rev'd "
                       "on other grounds, 123 F.3d 456 (1997)", SMITH)
        self.assertEqual((sign.kind, sign.by), (ct.REVERSED, ""))

    def test_a_cause_with_a_number_in_its_name(self):
        sign = ct.read("Hunter v. Pittsburgh, 207 U.S. 161, 178-79 (1907), "
                       "overruled on other grounds by Kramer v. Union Free "
                       "Sch. Dist. 2, 395 U.S. 621 (1969)",
                       case("Hunter v. City of Pittsburgh", "207 U.S. 161"))
        self.assertEqual(sign.by, "Kramer v. Union Free Sch. Dist. 2, 395 "
                                  "U.S. 621 (1969)")


class NotSaidOfItTests(unittest.TestCase):
    def check(self, rows):
        for cited, text in rows:
            with self.subTest(text=text):
                self.assertIsNone(ct.read(text, cited))

    def test_an_objection_or_a_motion_is_overruled(self):
        self.check((
            (MIRANDA, "the purview of Miranda,” overruled Matheny's "
                      "objection, and admitted"),
            (MIRANDA, "did not waive his Miranda rights. Overruling the "
                      "objection"),
            (MIRANDA, "the court overruled Miranda's objection"),
            (BATSON, "there was no error, let alone one that was plain, in "
                     "overruling the Batson challenge. United States v. "
                     "Jenkins, 52 F.3d 743"),
            (BOWERS, "Bowers v. Hardwick, 478 U.S. 186 (1986). The district "
                     "court overruled the motion"),
        ))

    def test_what_was_not_done(self):
        self.check((
            (MIRANDA, "We decline to overrule Miranda ourselves"),
            (MIRANDA, "whether Miranda was overruled"),
            (MIRANDA, "asked that Miranda be overruled"),
            (MIRANDA, "We rejected this attempt to overrule Miranda in "
                      "Dickerson v. United States, 530 U.S. 428 (2000)."),
            (MIRANDA, "gives effect to both (c) and (a), by reading (a) as "
                      "overruling Miranda and (c) as qualifying"),
            (ROE, "Neither Hodgson nor Ohio overrules Roe v. Wade."),
            (ROE, "We must either reaffirm or overrule Roe and Casey."),
            (ROE, "For overruling Roe, Casey concluded, the Court would pay "
                  "a terrible price"),
            (COLEMAN, "But Martinez did not overrule Coleman, and thus"),
        ))

    def test_another_case_s_end(self):
        self.check((
            (ERIE, "after Erie overruled Swift v. Tyson, federal courts"),
            (COLEMAN, "after Coleman, which overruled Fay v. Noia"),
            (BOWERS, "Witt, overruled by Bowers v. Hardwick, 478 U.S. 186"),
            (MIRANDA, "Crim. App. 2013) (citing Miranda v. Arizona, 384 U.S. "
                      "436, 24 (1966)), abrogated by Lall v. State, 686 S.W"),
        ))

    def test_the_party_and_not_the_case(self):
        fox = case("FCC v. Fox Television Stations, Inc.", "567 U.S. 239")
        self.check((
            (fox, "Although Gila River disagrees with the FCC, we are not"),
            (MIRANDA, "adopted that provision for the sole purpose of "
                      "abrogating Miranda and apparently never realized"),
            (ROE, "It does not follow from Roe that all our cases conflict"),
        ))

    def test_the_decision_below_of_the_same_name(self):
        self.check(((
            case("Exxon Mobil Corp. v. Saudi Basic Industries Corp.",
                 "544 U.S. 280"),
            "relied on the Third Circuit's decision in Exxon Mobil which was "
            "overruled by the United States Supreme Court"),))

    def test_an_article_s_title(self):
        self.check(((ERIE, "Erie R.R. v. Tompkins, 304 U.S. 64, 78 (1938); "
                           "see generally Suzanna Sherry, Overruling Erie: "
                           "Nationwide Class Actions"),))


class CauseTests(unittest.TestCase):
    def check(self, rows):
        for cited, text, by in rows:
            with self.subTest(text=text):
                sign = ct.read(text, cited)
                self.assertIsNotNone(sign)
                self.assertEqual(sign.by, by)

    def test_the_case_that_did_it_is_its_subject(self):
        monroe = case("Monroe v. Pape", "365 U.S. 167")
        parden = case("Parden v. Terminal Ry.", "377 U.S. 184")
        self.check((
            (monroe, "But in Monell, the Court overruled Monroe, holding "
                     "that", "Monell"),
            (monroe, "And Monell overruled Monroe, undercutting", "Monell"),
            (parden, '("College Savings expressly overruled Parden and its',
             "College Savings"),
            (monroe, "Monell v. Department of Social Services, 436 U.S. 658 "
                     "(1978). There Monell overruled Monroe",
             "Monell v. Department of Social Services, 436 U.S. 658 (1978)"),
        ))

    def test_what_opens_a_sentence_is_no_case(self):
        apodaca = case("Apodaca v. Oregon", "406 U.S. 404")
        self.check((
            (apodaca, "effects? Third, overruling Apodaca would not unduly "
                      "upset", ""),
            (apodaca, "Therefore, the Court overruled Apodaca and", ""),
        ))

    def test_a_name_that_breaks_off_is_no_cause(self):
        # Scholar's "…" stands for what it leaves out.
        self.check(((
            case("Plessy v. Ferguson", "163 U.S. 537"),
            "Brown v. Board of … Education, 347 US 483 (1954) (overruling "
            "Plessy v. Ferguson, 163 …", ""),))


class YearAndRivalTests(unittest.TestCase):
    def test_nothing_earlier_overruled_it(self):
        text = ("Hill v. Smith, 100 F.3d 1, overruled by Doe v. Roe, 90 F.3d "
                "5 (9th Cir. 1995)")
        named = ["Hill v. Smith"], ["100 F.3d 1"]
        self.assertIsNotNone(ct.read(text, ct.NamedCase(*named)))
        self.assertIsNone(ct.read(text, ct.NamedCase(*named, 1996)))

    def test_another_case_s_year_after_what_is_left_out(self):
        fyock = ct.NamedCase(["Fyock v. Sunnyvale"], ["779 F.3d 991"], 2015)
        for year, found in ((2015, True), (2017, False)):
            with self.subTest(year=year):
                self.assertEqual(ct.read(
                    f"Fyock v. Sunnyvale, 779 F.3d 991, 995 (9th … {year}), "
                    "abrogated on other grounds, Bruen", fyock) is not None,
                    found)

    def test_a_short_name_is_the_nearest_case_s_of_that_name(self):
        text = ("Hill v. Medford was decided in 1990. Hill was overruled by "
                "the full court. ")
        self.assertIsNone(ct.read(text, case("Hill v. Smith", "1 F.3d 1")))
        self.assertIsNotNone(ct.read(text, case("Hill v. Medford",
                                                "2 F.3d 2")))


    def test_a_case_named_beside_it_is_no_rival(self):
        self.assertIsNotNone(ct.read(
            "In 1975, the Court finally repudiated the reasoning of Hoyt in "
            "Taylor v. Louisiana, 419 U.S. 522",
            case("Hoyt v. Florida", "368 U.S. 57")))


class SpeedTests(unittest.TestCase):
    def test_a_long_run_of_citations_is_read_in_good_time(self):
        text = ("Bowers v. Hardwick, 478 U.S. 186, " +
                "106 S.Ct. 2841, 92 L.Ed.2d 140, " * 400)
        began = time.perf_counter()
        ct.read(text, BOWERS)
        self.assertLess(time.perf_counter() - began, 5)


if __name__ == "__main__":
    unittest.main()
