"""Looking for what became of the cases a brief cites: how long it says it
will take, how it keeps within the account's allowance, and what is said."""

import gc
import unittest
from unittest import mock

import brief_check
import brief_report
import brief_treatment as bt
import case_treatment as ct
import treatment_search as ts
from brief_check import Case, Record
from brief_quotes import read_brief
from courtlistener import RateLimitedError

BRIEF = (
    "ARGUMENT\nGates are lit. Plum v. Fig, 410 U.S. 100 (1973). So are "
    "doors. Oak v. Pear, 200 F.2d 300 (2d Cir. 1950). Plum v. Fig, 410 U.S. "
    "at 105. There is no such case as Ash v. Elm, 999 U.S. 1 (1990).\n")
_NAMES = {"410 U.S. 100": ("Plum v. Fig", "1973", "scotus"),
          "200 F.2d 300": ("Oak v. Pear", "1950", "ca2")}


def setUpModule():
    gc.collect()                    # it works on threads


def _report(text=BRIEF):
    class Shelf:
        def look_up(self, _cites):
            pass

        def case(self, cited):
            name, year, court = _NAMES.get(cited.value, ("", "", ""))
            record = Record(names=[name], years=[year], courts=[court]) \
                if name else Record(state="absent")
            return Case(cited, lambda: record, [])

    return brief_check.check(read_brief(text), Shelf())


def _found(kind=ct.OVERRULED, scope="", **more):
    warned = ts.Warned(
        {"caseName": "Quince v. Lime", "citation": ["500 U.S. 1"],
         "dateFiled": "1991-01-01", "court_id": "scotus"},
        ct.Sign(kind, scope, "", False, 0, 1),
        [("… ", False), ("Plum is overruled", True), (" today", False)])
    return ts.Found([warned], **more)


class _Client:
    """CourtListener, with each case at its citation."""

    def __init__(self, clusters=None, limited=()):
        self.looked_up, self.names = [], []
        self.limited = list(limited)
        self.clusters = clusters or {
            cite: [{"id": n, "case_name": name, "case_name_full": "",
                    "date_filed": f"{year}-05-01", "citations": [],
                    "sub_opinions": [f"https://x/opinions/{n}/"]}]
            for n, (cite, (name, year, _court)) in enumerate(
                _NAMES.items(), 1)}

    def lookup_citation(self, text):
        if self.limited:
            raise RateLimitedError(self.limited.pop(0))
        self.looked_up.append(text)
        return [{"citation": cite, "status": 200 if found else 404,
                 "clusters": found} for cite, found in self.clusters.items()
                if cite in text]

    def search(self, query, **_options):
        self.names.append(query)
        return {"results": [{
            "caseName": "Plum v. Fig", "citeCount": n, "opinions": [{"id": n}]}
            for n in (0, 70, 7)]}


def _look(client, cases, find=lambda *_a, **_k: ts.Found(), **more):
    with mock.patch("treatment_search.find", side_effect=find) as asked:
        return bt.look(client, cases, a_minute=1e6, **more), asked


class CasesTests(unittest.TestCase):

    def test_each_case_once_and_none_that_does_not_exist(self):
        cases = bt.cases_of(_report())
        self.assertEqual([(c.cited.value, c.times, c.court) for c in cases],
                         [("410 U.S. 100", 2, "scotus"),
                          ("200 F.2d 300", 1, "ca2")])


class EstimateTests(unittest.TestCase):

    def _usage(self, *rows):
        return {"current_usage": [
            {"scope": "user", "window_seconds": window, "limit": limit,
             "used": used} for window, limit, used in rows]}

    def test_it_says_that_it_may_take_long(self):
        said = bt.estimate(40).warning
        self.assertIn("can take a long time: about 3 minutes for the 40 "
                      "cases", said)
        self.assertIn("may still have been overruled", said)

    def test_a_new_account_is_slower_and_told_how_far_it_reaches(self):
        estimate = bt.estimate(40, self._usage(
            (60, 5, 0), (3600, 50, 10), (86400, 125, 10)))
        self.assertLess(estimate.a_minute, 5)
        self.assertEqual((estimate.enough_for, estimate.limit),
                         (11, "an hour"))
        self.assertIn("only about 11 of them", estimate.warning)

    def test_an_account_with_nothing_left(self):
        said = bt.estimate(5, self._usage((86400, 125, 125))).warning
        self.assertIn("reached its limit of requests for now, which starts "
                      "over within a day", said)

    def test_room_enough_is_not_mentioned(self):
        self.assertIsNone(bt.estimate(40, self._usage(
            (60, 60, 3), (3600, 5000, 20))).enough_for)


class LookTests(unittest.TestCase):

    def test_the_case_cited_most_is_asked_about_first(self):
        cases = bt.cases_of(_report())
        cases[1].times = 9
        client, told = _Client(), []
        # One at a time: two at once can be recorded in either order.
        with mock.patch.object(bt, "_AT_ONCE", 1):
            ended, asked = _look(client, cases,
                                 progress=lambda *a: told.append(a))
        self.assertEqual(ended, "")
        self.assertEqual(len(client.looked_up), 1)
        self.assertEqual(asked.call_args_list[0].args[1], [2])
        self.assertTrue(all(case.answered for case in cases))
        self.assertEqual(sorted(a[:2] for a in told), [(1, 2), (2, 2)])

    def test_a_case_without_its_citation_is_found_by_name(self):
        cases = bt.cases_of(_report())[:1]
        client = _Client({"410 U.S. 100": []})
        _look(client, cases)
        self.assertEqual(client.names, ["caseName:(plum fig)"])
        self.assertEqual(cases[0].opinions, [70])

    def test_a_case_not_there_is_said_not_to_be(self):
        cases = bt.cases_of(_report())
        client = _Client({"410 U.S. 100": [], "200 F.2d 300": []})
        client.search = lambda *_a, **_k: {"results": []}
        _ended, asked = _look(client, cases)
        self.assertFalse(asked.called)
        self.assertEqual(bt.listed(cases), [
            (f"{bt.NOT_THERE} (2)", ["Plum v. Fig, 410 U.S. 100",
                                     "Oak v. Pear, 200 F.2d 300"])])

    def test_a_short_limit_is_waited_out(self):
        cases, said = bt.cases_of(_report()), []
        with mock.patch("brief_treatment.time") as clock:
            clock.monotonic.side_effect = iter(range(0, 10 ** 6, 10)).__next__
            ended, _asked = _look(_Client(limited=[20]), cases,
                                  say=said.append)
        self.assertEqual(ended, "")
        self.assertIn("waiting 20 seconds", said[0])
        self.assertTrue(all(case.answered for case in cases))

    def test_a_long_limit_ends_it_and_says_when_to_go_on(self):
        cases = bt.cases_of(_report())
        ended, asked = _look(_Client(limited=[2400]), cases)
        self.assertIn("try in 40 minutes", ended)
        self.assertFalse(asked.called)
        self.assertFalse(any(case.answered for case in cases))

    def test_what_is_known_is_not_asked_again(self):
        cases = bt.cases_of(_report())
        cases[0].found = _found()
        _ended, asked = _look(_Client(), cases)
        self.assertEqual(asked.call_count, 1)

    def test_one_that_failed_is_asked_again(self):
        cases = bt.cases_of(_report())
        _look(_Client(), cases, lambda *_a, **_k: ts.Found(failed="No answer"))
        self.assertFalse(any(case.answered for case in cases))

    def test_stopped_it_asks_no_more(self):
        cases = bt.cases_of(_report())
        ended, asked = _look(_Client(), cases, stopped=lambda: True)
        self.assertEqual(ended, "")
        self.assertFalse(asked.called)


class WordsTests(unittest.TestCase):

    def _cases(self, found):
        cases = bt.cases_of(_report())
        cases[0].found, cases[1].found = found, ts.Found()
        return cases

    def test_a_case_overruled(self):
        cases = self._cases(_found(cause="Quince v. Lime, 500 U.S. 1 (1991)",
                                   agreeing=1))
        entry, = brief_report.later_entries(cases, BRIEF)
        self.assertEqual(entry.title, "May no longer be good law")
        self.assertEqual(entry.says, [
            "One citing case says that it was overruled by Quince v. Lime, "
            "500 U.S. 1 (1991)."])
        self.assertEqual(entry.citing[0].name,
                         "Quince v. Lime, 500 U.S. 1 (1991)")
        self.assertIn("1 of 2 cases asked about is said", bt.summary(cases))
        self.assertIn("does not show that they are still good law",
                      bt.listed(cases)[0][0])

    def test_one_overruled_in_part_is_not_as_grave(self):
        entry, = brief_report.later_entries(
            self._cases(_found(scope="in part")), BRIEF)
        self.assertEqual((entry.level, entry.title),
                         ("look", "Overruled in part or on other grounds"))

    def test_a_brief_that_says_so_itself(self):
        brief = BRIEF.replace("(1973)", "(1973), overruled by Quince v. "
                              "Lime, 500 U.S. 1 (1991)")
        cases = self._cases(_found())
        self.assertIn("The brief says so itself.", bt.said(cases[0], brief))
        self.assertNotIn("The brief says so itself.",
                         bt.said(cases[0], BRIEF))

    def test_the_saved_report_has_them(self):
        saved = brief_report.to_rtf(_report(), "a brief",
                                    self._cases(_found()))
        self.assertIn("Were the cases overruled?", saved)
        self.assertIn("Quince v. Lime", saved)
        self.assertIn("this is not a citator", saved)
        self.assertNotIn("Were the cases",
                         brief_report.to_rtf(_report(), "a brief"))


if __name__ == "__main__":
    unittest.main()
