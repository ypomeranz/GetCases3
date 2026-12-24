"""The search for the citing cases that say a case was overruled
(treatment_search), and the panel's warnings made of it (citing_warnings)."""

import unittest
from unittest.mock import Mock, patch

import case_treatment as ct
import citing_warnings as cw
import treatment_search as ts
from court_catalog import court_id_named
from google_scholar import CitingPage, CitingResult
from panel_fakes import Now

CASE = ct.NamedCase(["Bowers v. Hardwick"], ["478 U.S. 186"])
OVERRULED = ("<mark>Bowers v. Hardwick</mark>, 478 U.S. 186 (1986), overruled "
             "by Lawrence v. Texas, 539 U.S. 558 (2003)")
OBJECTION = "under <mark>Bowers</mark>. The court overruled the objection"


def result(n, snippet="", court="ca9", kind="", cites=(5,)):
    return {"caseName": f"Case {n}", "cluster_id": n, "court_id": court,
            "citation": [f"{n} F.3d 1"], "dateFiled": "2005-01-02",
            "opinions": [{"id": 100 + n, "type": kind, "cites": list(cites),
                          "snippet": snippet}]}


class FakeClient:
    def __init__(self, *answers, texts=None, error=None):
        self.answers = list(answers)
        self.texts = texts or {}
        self.error = error
        self.searches, self.read = [], []

    def search(self, query, **_options):
        self.searches.append(query)
        if self.error:
            raise self.error
        return {"results": self.answers.pop(0) if self.answers else []}

    def get_opinion_text(self, opinion_id):
        self.read.append(opinion_id)
        return self.texts.get(opinion_id, "nothing about it")


class FindTests(unittest.TestCase):
    def find(self, client, ids=(5,)):
        return ts.find(client, list(ids), CASE, court_id="scotus")

    def test_a_clear_answer_costs_one_request(self):
        client = FakeClient([result(n, OVERRULED) for n in range(1, 5)])
        found = self.find(client)
        self.assertEqual(len(found.grave), 4)
        self.assertEqual(found.cause, "Lawrence v. Texas, 539 U.S. 558 (2003)")
        self.assertEqual(found.agreeing, 4)
        self.assertEqual((len(client.searches), client.read), (1, []))
        self.assertIn("cites:5", client.searches[0])

    def test_the_citation_is_not_put_in_the_words_near_it(self):
        # CourtListener reads one there as a citation, and matches anything.
        self.assertNotIn("478", ts.grave_query(CASE, True))

    def test_an_objection_overruled_is_no_warning(self):
        found = self.find(FakeClient([result(1, OBJECTION)]))
        self.assertEqual((found.cases, found.failed), ([], ""))

    def test_the_unquoted_are_read_the_highest_court_s_first(self):
        client = FakeClient(
            [result(1, court="txapp"), result(2, court="scotus"),
             result(3), result(4, court="nysd")],
            texts={102: "Bowers v. Hardwick, 478 U.S. 186, is overruled."})
        found = self.find(client)
        self.assertEqual(client.read[:2], [102, 103])
        self.assertLessEqual(len(client.read), ts.TEXTS)
        self.assertEqual([w.result["cluster_id"] for w in found.cases], [2])

    def test_a_quotation_that_breaks_off_is_read_on(self):
        cut = "<mark>Bowers v. Hardwick</mark>, 478 U.S. 186, overruled on other …"
        client = FakeClient([result(1, cut)], texts={
            101: "Bowers v. Hardwick, 478 U.S. 186 (1986), overruled on other "
                 "grounds by Lawrence v. Texas, 539 U.S. 558 (2003)"})
        found = self.find(client)
        self.assertEqual(client.read, [101])
        self.assertEqual(found.cases[0].sign.scope, ct.OTHER_GROUNDS)
        self.assertEqual(found.cause, "Lawrence v. Texas, 539 U.S. 558 (2003)")

    def test_the_opinion_that_did_it_is_looked_for_among_them(self):
        said = "<mark>Bowers v. Hardwick</mark> has been overruled"
        lawrence = dict(result(9, court="scotus"), caseName="Lawrence v. Texas",
                        citation=["539 U.S. 558"], dateFiled="2003-06-26")
        client = FakeClient(
            [result(n, said) for n in range(1, 5)] + [result(8), lawrence],
            texts={109: "Bowers v. Hardwick should be and now is overruled."})
        found = self.find(client)
        self.assertEqual(client.read[0], 109)
        self.assertEqual(found.cause, "Lawrence v. Texas, 539 U.S. 558 (2003)")

    def test_no_case_costs_more_than_its_most(self):
        client = FakeClient([result(n) for n in range(1, 20)],
                            [result(n) for n in range(20, 40)])
        self.find(client)
        self.assertLessEqual(len(client.searches) + len(client.read),
                             ts.MOST_REQUESTS)

    def test_the_gravest_first_and_a_court_before_a_dissent(self):
        client = FakeClient([
            result(1, "we decline to follow <mark>Bowers</mark> v. Hardwick"),
            result(2, OVERRULED, kind="dissent"), result(3, OVERRULED)])
        found = self.find(client)
        self.assertEqual([w.result["cluster_id"] for w in found.cases],
                         [3, 2, 1])
        self.assertEqual(found.cases[1].writing, "dissent")

    def test_the_case_itself_is_not_among_them(self):
        own = result(1, OVERRULED)
        own["opinions"][0]["id"] = 5
        self.assertEqual(self.find(FakeClient([own])).cases, [])

    def test_what_kept_it_from_being_made(self):
        self.assertIn("offline",
                      self.find(FakeClient(error=OSError("offline"))).failed)
        self.assertTrue(self.find(FakeClient(), ids=()).failed)


CLOUTHIER = ct.NamedCase(["Clouthier v. County of Contra Costa"],
                         ["591 F.3d 1232"], 2010)


def quoted(title, source, words):
    return CitingResult(title=title, url="", source=source,
                        passage=[(words, False)])


class FakeScholar:
    def __init__(self, *pages):
        self.pages = list(pages)
        self.asked = []

    def citing_page(self, cites_id, **options):
        self.asked.append((cites_id, options))
        page = self.pages.pop(0) if self.pages else []
        if isinstance(page, Exception):
            raise page
        return CitingPage(page, total=len(page))


CASTRO = quoted("Castro v. County of Los Angeles",
                "833 F. 3d 1060 - Court of Appeals, 9th Circuit, 2016",
                "We therefore overrule Clouthier to the extent that it …")
SANDOVAL = quoted("Sandoval v. County of San Diego",
                  "985 F. 3d 657 - Court of Appeals, 9th Circuit, 2021",
                  "Clouthier v. County of Contra Costa, 591 F. 3d 1232 (9th "
                  "Cir. 2010), overruled by Castro v. County of Los Angeles, "
                  "833 F. 3d 1060 (9th Cir. 2016) …")


class ScholarTests(unittest.TestCase):
    def find(self, scholar, case=CLOUTHIER, court="ca9"):
        return ts.find_on_scholar(scholar, "77", case, court_id=court)

    def test_the_courts_that_could_are_asked_first(self):
        scholar = FakeScholar([CASTRO, SANDOVAL])
        found = self.find(scholar)
        (cites_id, first), (_id, second) = scholar.asked
        self.assertEqual(cites_id, "77")
        self.assertEqual(first["courts"], ["ca9", "scotus"])
        self.assertEqual(first["year_from"], 2010)
        self.assertIn('"Clouthier" overruled OR', first["words"])
        self.assertFalse(second["courts"])
        self.assertTrue(first["quiet"] and second["quiet"])
        self.assertIn('"2010 overruled"', second["words"])
        self.assertEqual([w.name for w in found.cases],
                         ["Sandoval v. County of San Diego",
                          "Castro v. County of Los Angeles"])
        # Castro says so itself, and Sandoval of Castro.
        self.assertEqual((found.cause, found.agreeing),
                         ("Castro v. County of Los Angeles, 833 F.3d 1060 "
                          "(2016)", 2))

    def test_enough_from_them_is_enough(self):
        rows = [quoted(f"Case {n}", f"{n} F. 4th 1 - Court of Appeals, 9th "
                       "Circuit, 2021", "Clouthier was overruled by Castro.")
                for n in range(1, 5)]
        scholar = FakeScholar(rows)
        self.assertEqual(len(self.find(scholar).grave), 4)
        self.assertEqual(len(scholar.asked), 1)

    def test_a_court_unknown_is_asked_of_all(self):
        scholar = FakeScholar([SANDOVAL])
        self.assertEqual(len(self.find(scholar, court="").grave), 1)
        self.assertEqual(len(scholar.asked), 1)

    def test_what_was_found_before_it_was_blocked_is_kept(self):
        found = self.find(FakeScholar([SANDOVAL], OSError("blocked")))
        self.assertEqual(len(found.cases), 1)
        self.assertIn("Google Scholar did not answer", found.failed)


class CourtsTests(unittest.TestCase):
    def test_the_courts_that_could_overrule_it(self):
        for court, over in (("scotus", ["scotus"]),
                            ("ca9", ["ca9", "scotus"]),
                            ("cand", ["ca9", "scotus"]),
                            ("cal", ["cal", "scotus"]),
                            ("", [])):
            with self.subTest(court=court):
                self.assertEqual(ts.courts_over(court), over)
        self.assertEqual(ts.courts_over("calctapp")[0], "cal")

    def test_a_state_court_s_district_is_the_court(self):
        for district, court in (("calctapp4d1", "calctapp"),
                                ("txctapp14", "texapp"),
                                ("ohctapp7", "ohioctapp")):
            with self.subTest(district=district):
                self.assertEqual(ts.courts_over(district),
                                 ts.courts_over(court))
                self.assertGreater(len(ts.courts_over(district)), 2)

    def test_a_court_by_its_abbreviation(self):
        for said, court in (("Cal.", "cal"), ("Tex. Crim. App.", "texcrimapp"),
                            ("9th Cir.", "ca9"), ("cal-ct-app", "calctapp"),
                            ("ca9", "ca9"), ("txctapp14", "txctapp14"),
                            ("N.Y. App. Div.", "nyappdiv"), ("", "")):
            with self.subTest(said=said):
                self.assertEqual(court_id_named(said), court)

    def test_all_of_a_state_s_courts_are_asked(self):
        self.assertEqual(ts.courts_over("cal"), ["cal", "scotus"])
        self.assertEqual(ts.courts_to_ask("cal"),
                         ["cal", "calctapp", "scotus"])
        self.assertEqual(ts.courts_to_ask("nysupct"),
                         ["ny", "nyappdiv", "scotus"])
        self.assertEqual(ts.courts_to_ask("ca9"), ["ca9", "scotus"])
        self.assertEqual(ts.courts_to_ask(""), [])


class TogetherTests(unittest.TestCase):
    def warned(self, answer, sign, says="overruled"):
        return ts.Warned(answer, sign, [("", False), (says, True)])

    def test_a_case_both_found_is_listed_once(self):
        plain = ct.Sign(ct.OVERRULED, "", "", False, 0, 1)
        partly = ct.Sign(ct.OVERRULED, ct.IN_PART, "", False, 0, 1)
        theirs = {"caseName": "Sandoval v. County of San Diego",
                  "citation": ["985 F.3d 657"], "dateFiled": "2021-01-13",
                  "court_id": "ca9"}
        for sign, source in ((plain, ts.SCHOLAR), (partly, ts.COURTLISTENER)):
            with self.subTest(source=source):
                both = ts.together([ts.Found([self.warned(theirs, sign)]),
                                    ts.Found([self.warned(SANDOVAL, plain)])],
                                   "ca9")
                self.assertEqual([w.source for w in both.cases], [source])

    def test_a_slip_opinion_and_its_printed_self_are_one(self):
        slip = {"caseName": "Sandoval v. County of San Diego", "citation": [],
                "dateFiled": "2021-01-13", "court_id": "ca9"}
        sign = ct.Sign(ct.OVERRULED, "", "", False, 0, 1)
        both = ts.together([ts.Found([self.warned(slip, sign)]),
                            ts.Found([self.warned(SANDOVAL, sign)])])
        self.assertEqual(len(both.cases), 1)

    def test_a_dissent_s_words_under_two_names(self):
        sign = ct.Sign(ct.ABROGATED, "", "", False, 0, 1)
        theirs = {"caseName": "City of Martinsville, Virginia v. Express "
                              "Scripts, Inc.", "citation": ["128 F.4th 265"],
                  "dateFiled": "2025-02-04", "court_id": "ca4"}
        dissent = self.warned(theirs, sign, "abrogated Nken, 556 U.S. 418")
        dissent.writing = "dissent"
        slips = [self.warned(quoted(name, "Court of Appeals, 4th Circuit, "
                                    "2025", ""), sign,
                             "abrogated Nken, 556 US 418")
                 for name in ("City of Martinsville v. Express Scripts, Inc.",
                              "City of Martinsville, Virginia v. Express "
                              "Scripts, Inc.")]
        both = ts.together([ts.Found(slips), ts.Found([dissent])])
        self.assertEqual([w.writing for w in both.cases], ["dissent"])
        self.assertEqual(cw.exceptions(both), "Only a dissent says so.")

    def test_whose_words_they_are_is_kept(self):
        sign = ct.Sign(ct.OVERRULED, "", "", False, 0, 1)
        theirs = {"caseName": "Sandoval v. County of San Diego",
                  "citation": ["985 F.3d 657"], "dateFiled": "2021-01-13",
                  "court_id": "ca9"}
        for says, writing in (("overruled", "dissent"), ("abrogated", "")):
            with self.subTest(says=says):
                dissent = self.warned(theirs, sign, says)
                dissent.writing = "dissent"
                both = ts.together([ts.Found([dissent]),
                                    ts.Found([self.warned(SANDOVAL, sign)])])
                self.assertEqual([(w.source, w.writing) for w in both.cases],
                                 [(ts.SCHOLAR, writing)])

    def test_what_kept_each_from_answering(self):
        self.assertEqual(ts.together([ts.Found(failed="One."),
                                      ts.Found(failed="Two.")]).failed,
                         "One. Two.")


class CauseTests(unittest.TestCase):
    def cause(self, *said, court="scotus"):
        return ts.cause([ts.Warned(
            answer, ct.Sign(ct.OVERRULED, "", by, here, 0, 1),
            [("", False), (says, True)]) for answer, by, here, says in said],
            court)

    def test_a_short_name_is_the_case_another_cites_so(self):
        self.assertEqual(
            self.cause((result(1), "Ring", False, "overruled"),
                       (result(2), "Ring", False, "overruled"),
                       (result(3), "Ring v. Arizona, 536 US 584 (2002)",
                        False, "overruled")),
            ("Ring v. Arizona, 536 U.S. 584 (2002)", 3))

    def test_it_is_named_as_opinions_cite_it(self):
        castro = dict(result(1), caseName="Jonathon Castro v. County of LA",
                      citation=["833 F.3d 1060"], dateFiled="2016-08-15")
        self.assertEqual(
            self.cause((castro, "", True, "overrule Clouthier"),
                       (result(2), "Castro v. County of LA, 833 F. 3d 1060 "
                        "(2016)", False, "overruled"), court="ca9"),
            ("Castro v. County of LA, 833 F.3d 1060 (2016)", 2))

    def test_a_court_that_could_not_did_not(self):
        # Delaware's court, quoting Ring v. Arizona.
        said = (result(1, court="del"), "", True, "Walton is overruled")
        self.assertEqual(self.cause(said), ("", 0))
        self.assertEqual(self.cause((result(1, court="scotus"),) + said[1:]),
                         ("Case 1, 1 F.3d 1 (2005)", 1))


class WarningsTests(unittest.TestCase):
    def found(self, *signs):
        return ts.Found([ts.Warned(result(i), ct.Sign(kind, scope, "", False,
                                                      0, 1), [])
                         for i, (kind, scope) in enumerate(signs, 1)])

    def test_the_summary(self):
        for signs, line in (
                ([(ct.OVERRULED, "")],
                 "One citing case says that it was overruled"),
                ([(ct.OVERRULED, ""), (ct.ABROGATED, ""),
                  (ct.OVERRULED, ct.IN_PART)],
                 "3 citing cases say that it was overruled or abrogated"),
                ([(ct.NO_LONGER_LAW, ""), (ct.OVERRULED, "")],
                 "2 citing cases say that it was overruled or is no longer "
                 "good law"),
                ([(ct.OVERRULED, ct.OTHER_GROUNDS)] * 2,
                 "2 citing cases say that it was overruled on other grounds"),
                ([(ct.QUESTIONED, "")],
                 "One citing case questioned or did not follow "
                 "it"),
                ([], "")):
            with self.subTest(signs=signs):
                self.assertEqual(cw.summary(self.found(*signs)), line)

    def test_those_that_say_only_in_part_are_told_of(self):
        self.assertEqual(
            cw.exceptions(self.found((ct.OVERRULED, ""),
                                     (ct.OVERRULED, ct.IN_PART))),
            "1 of them says it was only in part or on other grounds.")
        self.assertEqual(
            cw.exceptions(self.found((ct.OVERRULED, ct.IN_PART))), "")

    def test_no_court_s_own_opinion_says_it(self):
        found = self.found((ct.OVERRULED, ""), (ct.OVERRULED, ""))
        found.cases[0].writing = "dissent"
        self.assertEqual(cw.exceptions(found), "")
        found.cases[1].writing = "concurrence"
        self.assertEqual(cw.exceptions(found),
                         "Only dissents or concurrences say so.")
        del found.cases[1]
        self.assertEqual(cw.exceptions(found), "Only a dissent says so.")

    def test_what_one_says(self):
        self.assertEqual(
            cw.says(ct.Sign(ct.OVERRULED, ct.IN_PART, "A v. B, 1 U.S. 2",
                            False, 0, 1)),
            "Says it was overruled in part by A v. B, 1 U.S. 2")

    def warnings(self, sources):
        changed = Mock()
        return cw.Warnings(CASE, "scotus", sources,
                           lambda fn, *args: fn(*args), changed), changed

    def written(self, warnings, **options):
        words = []
        body = Mock()
        body.insert.side_effect = lambda _at, text, *_tags: words.append(text)
        panel = Mock()
        panel.link.side_effect = lambda text, *_rest: words.append(text)
        warnings.write(panel, body,
                       lambda case: words.append(f"<{case.name}>"),
                       Mock(), **options)
        return "".join(words)

    def look(self, client):
        warnings, changed = self.warnings({ts.COURTLISTENER: lambda _asked: ts.find(
            client, [5], CASE, court_id="scotus")})
        with patch("citing_warnings.threading.Thread", Now):
            warnings.look()
            warnings.look()
        changed.assert_called_once()
        return warnings

    def test_the_warnings_written(self):
        client = FakeClient([result(n, OVERRULED) for n in range(1, 6)])
        text = self.written(self.look(client))
        self.assertIn("⚠ 5 citing cases say that it was overruled by "
                      "Lawrence v. Texas, 539 U.S. 558 (2003)", text)
        self.assertEqual(text.count("<Case"), cw.SHOWN)
        self.assertIn("Show all 5", text)
        self.assertIn("not a citator", text)

    def test_a_cause_only_some_give(self):
        client = FakeClient([result(1, OVERRULED)] + [
            result(n, "<mark>Bowers v. Hardwick</mark> has been overruled")
            for n in range(2, 5)])
        self.assertIn(
            "⚠ 4 citing cases say that it was overruled\nby Lawrence v. "
            "Texas, 539 U.S. 558 (2003), according to one of them",
            self.written(self.look(client)))

    def test_a_later_page_keeps_only_the_headline(self):
        client = FakeClient([result(n, OVERRULED) for n in range(1, 6)])
        text = self.written(self.look(client), brief=True)
        self.assertIn("was overruled by Lawrence", text)
        self.assertNotIn("<Case", text)

    def test_none_found_is_not_called_good_law(self):
        text = self.written(self.look(FakeClient()))
        self.assertIn("does not show that it is still good law", text)

    def test_a_search_that_failed_is_not_none_found(self):
        text = self.written(self.look(FakeClient(error=OSError("offline"))))
        self.assertIn("could not be made", text)
        self.assertIn("Look for warnings again", text)
        self.assertNotIn("No citing case was found", text)

    def test_a_search_that_failed_can_be_made_again(self):
        client = FakeClient(error=OSError("offline"))
        warnings = self.look(client)
        client.error, client.answers = None, [[result(1, OVERRULED)]]
        with patch("citing_warnings.threading.Thread", Now):
            warnings._again()
        self.assertIn("was overruled", self.written(warnings))

    def test_without_either_source(self):
        warnings, changed = self.warnings({})
        warnings.look()
        changed.assert_not_called()
        self.assertIn("API token", self.written(warnings))

    def two(self, scholar, courtlistener):
        """Warnings of both sources, and the calls that bring each's
        answer."""
        warnings, _changed = self.warnings({
            ts.SCHOLAR: lambda _asked: scholar,
            ts.COURTLISTENER: lambda _asked: courtlistener})
        waiting = []
        with patch("citing_warnings.threading.Thread",
                   lambda target, daemon: Mock(
                       start=lambda: waiting.append(target))):
            warnings.look()
        return warnings, waiting

    def test_each_source_is_shown_as_it_comes(self):
        warnings, (scholar, courtlistener) = self.two(
            self.found((ct.OVERRULED, "")), ts.Found())
        self.assertIn("Asking Google Scholar and CourtListener",
                      self.written(warnings))
        courtlistener()
        # Nothing found yet is not that there is nothing.
        text = self.written(warnings)
        self.assertIn("Asking Google Scholar for cases", text)
        self.assertNotIn("No citing case was found", text)
        scholar()
        text = self.written(warnings)
        self.assertIn("One citing case says that it was overruled", text)
        self.assertNotIn("sking", text)

    def test_one_source_found_and_the_other_failed(self):
        warnings, waiting = self.two(ts.Found(failed="Blocked."),
                                     self.found((ct.OVERRULED, "")))
        for answer in waiting:
            answer()
        text = self.written(warnings)
        self.assertIn("One citing case says that it was overruled", text)
        self.assertIn("was not finished: Blocked.", text)

    def test_only_the_source_that_failed_is_asked_again(self):
        asked = []

        def source(name, failed=""):
            def ask(by_reader):
                asked.append((name, by_reader))
                return ts.Found(failed=failed)
            return ask

        warnings, _changed = self.warnings({
            ts.SCHOLAR: source("scholar", "Blocked."),
            ts.COURTLISTENER: source("courtlistener")})
        with patch("citing_warnings.threading.Thread", Now):
            warnings.look()
            warnings._again()
        # A CAPTCHA may be put to the reader only for the last.
        self.assertEqual(asked, [("scholar", False), ("courtlistener", False),
                                 ("scholar", True)])

    def test_a_source_without_a_list_is_asked_again(self):
        answers = [None, self.found((ct.OVERRULED, ""))]
        warnings, _changed = self.warnings({
            ts.SCHOLAR: lambda _asked: answers.pop(0)})
        with patch("citing_warnings.threading.Thread", Now):
            for _page in range(3):
                warnings.look()
        self.assertEqual(answers, [])
        self.assertIn("was overruled", self.written(warnings))

    def test_no_list_anywhere_is_not_none_found(self):
        warnings, waiting = self.two(None, None)
        for answer in waiting:
            answer()
        text = self.written(warnings)
        self.assertIn("lists the cases citing this one", text)
        self.assertNotIn("No citing case was found", text)


if __name__ == "__main__":
    unittest.main()
