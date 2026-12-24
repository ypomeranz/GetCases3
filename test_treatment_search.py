"""The search for the citing cases that say a case was overruled
(treatment_search), and the panel's warnings made of it (citing_warnings)."""

import unittest
from unittest.mock import Mock, patch

import case_treatment as ct
import citing_warnings as cw
import treatment_search as ts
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
                 "One citing case disapproved, questioned or did not follow "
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

    def test_what_one_says(self):
        self.assertEqual(
            cw.says(ct.Sign(ct.OVERRULED, ct.IN_PART, "A v. B, 1 U.S. 2",
                            False, 0, 1)),
            "Says it was overruled in part by A v. B, 1 U.S. 2")

    def warnings(self, target):
        changed = Mock()
        return cw.Warnings(CASE, "scotus", target,
                           lambda fn, *args: fn(*args), changed), changed

    def written(self, warnings, **options):
        words = []
        body = Mock()
        body.insert.side_effect = lambda _at, text, *_tags: words.append(text)
        panel = Mock()
        panel.link.side_effect = lambda text, *_rest: words.append(text)
        warnings.write(panel, body,
                       lambda case: words.append(f"<{case.result['caseName']}>"),
                       Mock(), **options)
        return "".join(words)

    def look(self, client):
        target = Mock(client=client, opinion_ids=[5])
        warnings, changed = self.warnings(lambda: target)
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

    def test_without_a_token(self):
        warnings, changed = self.warnings(None)
        warnings.look()
        changed.assert_not_called()
        self.assertIn("API token", self.written(warnings))


if __name__ == "__main__":
    unittest.main()
