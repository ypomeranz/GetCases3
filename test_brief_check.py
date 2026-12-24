"""The brief checker, on a made-up brief and made-up opinions: what it says of
each quotation and citation, and what it knows better than to say."""

import contextlib
import gc
import io
import re
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

import brief_check
import brief_library
import brief_quotes
import brief_report
import quote_match
from brief_check import FINE, LOOK, UNSURE, WRONG, Case, Record
from google_scholar import (
    Block,
    GoogleScholarFetcher,
    OpinionPart,
    ScholarError,
    Span,
)
from opinion_db import OpinionDB

#: Filler, so that the opinion is not taken for a scrap of one.
_MORE = " ".join(
    f"The {word} question was argued below and is not before us."
    for word in ("first second third fourth fifth sixth seventh eighth ninth "
                 "tenth eleventh twelfth thirteenth fourteenth fifteenth "
                 "sixteenth seventeenth eighteenth nineteenth twentieth "
                 "next other last remaining further later earlier only "
                 "single final narrow broad same new old main minor real "
                 "whole usual").split())

_SYLLABUS = ("The keeper of a gate owes a duty of care to all who pass "
             "through it at night. Pp. 101-103. ")
_MAJORITY = (
    "JUSTICE PLUM delivered the opinion of the Court. *101 The keeper of a "
    "gate must light it after dark, whatever the hour or the weather. "
    + _MORE + " *102 A lantern is enough, see Hobbs v. Gate Co., 12 U.S. 34, "
    "36 (1810), if it burns until morning. " + _MORE +
    " *103 We therefore hold that the statute reaches every gate in the "
    "county, public or private. ")
_DISSENT = (
    "JUSTICE FIG, dissenting. *104 The Court today turns every farmer into "
    "a lamplighter, and nothing in the statute asks for that. " + _MORE)


def setUpModule():
    # The checker works on threads, where Python must not come to clear away
    # the windows other tests have closed.
    gc.collect()


def _part(kind, text, label=""):
    """A writing of *text*, whose star pages are "*101"."""
    return OpinionPart(label, kind, [Block("para", [
        Span(run, pagenum=bool(re.fullmatch(r"\*\d+", run)))
        for run in re.split(r"(\*\d+)", text) if run])])


def _opinion(cite="410 U.S. 100"):
    return quote_match.copy_of_parts(
        [_part("header", _SYLLABUS), _part("majority", _MAJORITY),
         _part("dissent", _DISSENT, "Justice Fig, dissenting")],
        "a report", cite)


class _Shelf:
    """A library of the cases it is given: a citation, (record, copies)."""

    def __init__(self, cases):
        self._cases = cases

    def look_up(self, cites):
        pass

    def case(self, cited):
        if not cited.is_case:
            return None
        record, copies = self._cases.get(
            cited.value, (Record(state=""), []))
        return Case(cited, lambda: record, copies)


def _known(**more):
    given = {"names": ["Plum v. Gatekeepers"], "years": ["1973"],
             "courts": ["scotus"], "first": 100, "last": 105,
             "state": "found", **more}
    return Record(**given)


def _check(text, record=None, copies=None):
    shelf = _Shelf({"410 U.S. 100": (
        record or _known(), [_opinion()] if copies is None else copies)})
    return brief_check.check(brief_quotes.read_brief(text), shelf)


def _said(text, **known):
    """[(level, code), …] of what is said about *text*."""
    return [(f.level, f.code) for c in _check(text, **known).checked
            for f in c.findings]


CITE = "Plum v. Gatekeepers, 410 U.S. 100"


class QuotationTests(unittest.TestCase):

    def test_a_true_quotation_on_its_page_matches(self):
        self.assertEqual(
            _said("“The keeper of a gate must light it after dark.” "
                  f"{CITE}, 101 (1973)."), [(FINE, "ok")])

    def test_a_change_the_brief_marks_is_no_difference(self):
        self.assertEqual(
            _said("“[A] keeper . . . must light [the gate] after dark.” "
                  f"{CITE}, 101 (1973)."), [(FINE, "ok")])

    def test_a_changed_word_is_shown_with_the_original(self):
        report = _check("“The keeper of a gate may light it after dark, "
                        f"whatever the hour.” {CITE}, 101 (1973).")
        [checked] = report.checked
        self.assertEqual(checked.level, WRONG)
        [difference] = checked.findings[0].match.differences
        self.assertEqual((difference.quoted, difference.original),
                         ("may", "must"))
        [entry] = brief_report.entries(report)
        self.assertIn(("may", True), entry.brief)
        self.assertIn(("must", True), entry.original)

    def test_a_word_left_out_silently_is_told(self):
        self.assertIn((WRONG, "differs"), _said(
            "“We therefore hold that the statute reaches every gate in the "
            f"county, public or private” but no other, {CITE}, 103 (1973); "
            "and “We hold that the statute reaches every gate in the "
            f"county.” {CITE}, 103 (1973)."))

    def test_words_on_another_page(self):
        report = _check("“The keeper of a gate must light it after dark.” "
                        f"{CITE}, 103 (1973).")
        [checked] = report.checked
        self.assertEqual([f.code for f in checked.findings], ["page"])
        self.assertEqual(checked.page, 101)
        self.assertIn("101, not 103", checked.findings[0].text)
        # Where it is opened is where the words are.
        self.assertEqual(brief_report.entries(report)[0].action,
                         ("cite", "410 U.S. 100@101"))

    def test_words_from_a_dissent_not_said_to_be(self):
        quote = ("“The Court today turns every farmer into a lamplighter.” "
                 f"{CITE}, 104 (1973)")
        self.assertIn("writer", [c for _l, c in _said(quote + ".")])
        self.assertEqual(_said(quote + " (Fig, J., dissenting)."),
                         [(FINE, "ok")])

    def test_words_of_the_court_said_to_be_a_dissent(self):
        self.assertIn("not-dissent", [c for _l, c in _said(
            "“The keeper of a gate must light it after dark.” "
            f"{CITE}, 101 (1973) (Fig, J., dissenting).")])

    def test_words_from_the_syllabus(self):
        self.assertIn("syllabus", [c for _l, c in _said(
            "“The keeper of a gate owes a duty of care to all who pass "
            f"through it at night.” {CITE}, 101 (1973).")])

    def test_a_citation_left_out_silently(self):
        quote = ("“A lantern is enough if it burns until morning.” "
                 f"{CITE}, 102 (1973)")
        self.assertEqual(_said(quote + "."), [(LOOK, "citation-left-out")])
        self.assertEqual(_said(quote + " (citation omitted)."),
                         [(FINE, "ok")])

    def test_made_up_words(self):
        self.assertEqual(
            _said("“Every traveller has a natural right to walk in the "
                  f"moonlight unmolested.” {CITE}, 102 (1973)."),
            [(WRONG, "not-found")])

    def test_nothing_is_called_wrong_without_a_text_to_read(self):
        self.assertEqual(
            _said("“The keeper of a gate may light it after dark.” "
                  f"{CITE}, 101 (1973).", copies=[]),
            [(UNSURE, "no-text")])

    def test_a_page_no_copy_shows_is_not_called_wrong(self):
        self.assertEqual(
            _said("“The keeper of a gate must light it after dark.” "
                  f"{CITE}, 103 (1973).", copies=[_opinion("93 S. Ct. 7")]),
            [(UNSURE, "no-pages")])

    def test_a_quotation_after_another_kind_of_source_is_not_the_cases(self):
        """An "Id." after the record means the record."""
        report = _check(
            f"The rule is old. {CITE}, 101 (1973). The keeper slept. "
            "J.A. 45. He said that “I never saw any lantern there at all.” "
            "Id.")
        self.assertEqual([c for c in report.checked if c.quoted], [])

    def test_words_the_case_is_only_compared_with(self):
        report = _check("The county says “comply with it or be fined.” "
                        f"Cf. {CITE}, 101 (1973).")
        self.assertEqual([c for c in report.checked if c.quoted], [])


class CitationTests(unittest.TestCase):

    def test_a_citation_no_case_is_at(self):
        said = _check(f"So it is settled. {CITE}, 101 (1973).",
                      record=Record(state="absent"), copies=[]).checked
        self.assertEqual([(c.level, c.findings[0].code) for c in said],
                         [(WRONG, "no-case")])

    def test_a_citation_that_falls_inside_another_case(self):
        [checked] = _check(
            f"So it is settled. {CITE}, 101 (1973).", copies=[],
            record=Record(state="absent", inside=("410 U.S. 95", "A v. B"),
                          meant=("411 U.S. 9", "Plum v. Gatekeepers"))
        ).checked
        self.assertIn("A v. B, 410 U.S. 95", checked.findings[0].text)
        self.assertIn("Plum v. Gatekeepers is 411 U.S. 9",
                      checked.findings[0].text)

    def test_the_name_year_and_court(self):
        self.assertEqual(
            _said("So it is settled. Roe v. Wade, 410 U.S. 100, 101 "
                  "(1973).", copies=[]), [(WRONG, "name")])
        self.assertEqual(
            [code for _level, code in _said(
                f"So it is settled. {CITE}, 101 (1987).", copies=[])],
            ["year"])
        self.assertEqual(
            [code for _level, code in _said(
                f"So it is settled. {CITE}, 101 (9th Cir. 1973).",
                copies=[])], ["court"])

    def test_one_list_that_agrees_about_the_court_is_enough(self):
        self.assertEqual(_said(
            f"So it is settled. {CITE}, 101 (1st Cir. 1973).", copies=[],
            record=_known(courts=["ca5", "ca1"])), [])

    def test_a_case_of_several_decided_together(self):
        opening = quote_match.copy_of_parts(
            [_part("majority", "HOBBS, Petitioner v. LANTERN CO. PLUM v. "
                   "GATEKEEPERS. " + _MAJORITY)], "a report", "410 U.S. 100")
        self.assertEqual(_said(
            "So it is settled. Hobbs v. Lantern Co., 410 U.S. 100, 101 "
            "(1973).", copies=[opening]), [])

    def test_the_united_states_is_a_party_to_very_many(self):
        self.assertFalse(brief_check.may_be_named(
            "Mistretta v. United States", ["Aqua Products v. United States"]))
        self.assertTrue(brief_check.may_be_named(
            "United States v. Fulmer", ["Fulmer v. United States"]))

    def test_a_case_the_opinion_discusses_is_not_its_name(self):
        opening = quote_match.copy_of_parts(
            [_part("majority", "This is governed by Hobbs v. Lantern Co., 12 "
                   "U.S. 34 (1810). " + _MAJORITY)], "a report",
            "410 U.S. 100")
        self.assertIn((WRONG, "name"), _said(
            "So it is settled. Hobbs v. Lantern Co., 410 U.S. 100, 101 "
            "(1973).", copies=[opening]))

    def test_several_decided_together_whose_names_are_not_given(self):
        opening = quote_match.copy_of_parts(
            [_part("majority", "For the appellant in No. 22-17, A. Lawyer. "
                   "For the appellee in No. 22-23, B. Lawyer. " + _MAJORITY)],
            "a report", "410 U.S. 100")
        self.assertIn((LOOK, "name"), _said(
            "So it is settled. Hobbs v. Lantern Co., 410 U.S. 100, 101 "
            "(1973).", copies=[opening]))

    def test_a_page_before_the_first(self):
        """Known to be wrong whether or not the case can be looked up."""
        self.assertEqual(_said(
            "So it is settled. People v. Croswell, 3 Johns. Cas. 1037, 363 "
            "(N.Y. 1804)."), [(WRONG, "first-page")])

    def test_a_page_of_orders_where_an_opinion_was_meant(self):
        self.assertEqual(_said(
            f"So it is settled. {CITE} (1973).", copies=[],
            record=Record(state="unlisted",
                          meant=("411 U.S. 9", "Plum v. Gatekeepers"))),
            [(LOOK, "first-page")])

    def test_a_page_beyond_the_end(self):
        self.assertIn((WRONG, "beyond"), _said(
            f"So it is settled. {CITE}, 975 (1973)."))

    def test_what_is_true_of_the_case_is_said_once(self):
        said = _said("So it is settled. Roe v. Wade, 410 U.S. 100, 101 "
                     "(1973). And see Roe v. Wade, 410 U.S. 100, 102 "
                     "(1973).", copies=[])
        self.assertEqual(said.count((WRONG, "name")), 1)


class ReportTests(unittest.TestCase):

    def test_the_words_of_the_summary(self):
        report = _check(
            f"“The keeper of a gate must light it after dark.” {CITE}, 101 "
            "(1973). And “the statute reaches every gate in the "
            f"country, public or private.” {CITE}, 103 (1973).")
        self.assertEqual(brief_report.summary(report),
                         "1 does not match, 1 quotation matches.")

    def test_a_report_for_a_word_processor(self):
        rtf = brief_report.to_rtf(_check(
            f"“The keeper of a gate may light it after dark.” {CITE}, 101 "
            "(1973)."), "Draft {1}.docx")
        self.assertTrue(rtf.startswith("{\\rtf1"))
        self.assertIn("Draft \\{1\\}.docx", rtf)
        self.assertIn("{\\b\\ul may}", rtf)
        self.assertIn("{\\b\\ul must}", rtf)
        rtf.encode("ascii")
        plain = rtf.replace("\\{", "").replace("\\}", "")
        self.assertEqual(plain.count("{"), plain.count("}"))

    def test_stopping_does_not_wait_for_what_is_under_way(self):
        class Slow(_Shelf):
            def case(self, cited):
                def record():
                    time.sleep(1.5)
                    return _known()
                return Case(cited, record, [])

        began = time.monotonic()
        report = brief_check.check(
            brief_quotes.read_brief(f"So it is. {CITE}, 101 (1973)."),
            Slow({}), stopped=lambda: time.monotonic() - began > 0.2)
        self.assertTrue(report.stopped)
        self.assertLess(time.monotonic() - began, 1.2)


class LibraryTests(unittest.TestCase):
    """What a citation is, by the app's own lists, with no network."""

    def _record(self, cite, answers=None, **known):
        cited = brief_quotes.Cited(0, 0, "cite", cite, **known)
        library = brief_library.Library(None, None)
        library._in_the_report = lambda _cite: None
        library.look_up([cited])
        library._asked[cite].wait(20)
        if answers is not None:
            library._listed[cite] = answers
        with contextlib.redirect_stdout(io.StringIO()):
            return library.case(cited).record

    def test_a_supreme_court_case_is_known_without_the_network(self):
        record = self._record("573 U.S. 464", name="McCullen v. Coakley",
                              year="2014")
        self.assertEqual((record.state, record.courts, record.years[0]),
                         ("found", ["scotus"], "2014"))

    def test_a_circuit_case_is_known_without_the_network(self):
        record = self._record("108 F.3d 1486", year="1997")
        self.assertEqual(record.state, "found")
        self.assertIn("Fulmer", record.name)

    def test_the_case_that_was_meant(self):
        record = self._record("575 U.S. 732", {"status": 404},
                              name="Elonis v. United States", year="2015")
        self.assertEqual(record.state, "absent")
        self.assertEqual(record.meant[0], "575 U.S. 723")

    def test_an_order_is_not_looked_for(self):
        record = self._record("555 U.S. 1137", {"status": 404}, year="2009")
        self.assertEqual(record.state, "unlisted")


class ScholarTests(unittest.TestCase):
    """What the checker has from Google Scholar."""

    URL = "https://scholar.google.com/scholar_case?case=77"
    PAGE = ('<div id="gs_opinion"><center><b>410 U.S. 100 (1973)</b></center>'
            '<center><h3 id="gsl_case_name">PLUM<br/> v.<br/> GATEKEEPERS.'
            "</h3></center><p>The keeper of a gate must light it.</p></div>")

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.db = OpinionDB(jsonl_path=Path(folder.name) / "opinions.jsonl",
                            index_path=Path(folder.name) / "opinions.db")
        self.addCleanup(self.db.close)
        self.fetcher = GoogleScholarFetcher(
            cache_path=Path(folder.name) / "cache.db", delay=0.0, db=self.db)
        self.fetcher._browser_dead = True   # never start a real browser
        self.addCleanup(self.fetcher.close_cache)

    def test_a_case_opened_before_is_read_without_asking(self):
        self.fetcher._get = mock.Mock(side_effect=AssertionError("asked"))
        self.assertIsNone(self.fetcher.kept_copy("410 U.S. 100"))
        self.assertTrue(self.db.add_opinion(self.URL, self.PAGE))
        url, html = self.fetcher.kept_copy(
            "410 U.S. 100", "Plum v. Gatekeepers", "1973")
        self.assertEqual((url, html), (self.URL, self.PAGE))
        # Not another case kept under the same citation.
        self.assertIsNone(self.fetcher.kept_copy(
            "410 U.S. 100", "Roe v. Wade", "1973"))

    def test_nothing_is_asked_of_the_reader_while_it_checks(self):
        asked = []

        def get(_url, _referer, once, quiet=False):
            asked.append((once, quiet))
            return "page"

        self.fetcher._get_serialized = get
        with self.fetcher.unseen():
            self.fetcher._get("https://scholar.google.com/one")
        self.fetcher._get("https://scholar.google.com/two")
        self.assertEqual(asked, [(True, True), (False, False)])

    def test_a_refusal_ends_the_asking(self):
        fetcher = mock.MagicMock()
        fetcher.kept_copy.return_value = None
        fetcher.last_fetch_absent.return_value = False
        fetcher.fetch_by_citation.side_effect = ScholarError("no")
        library = brief_library.Library(None, fetcher)
        with contextlib.redirect_stdout(io.StringIO()):
            library._from_scholar("410 U.S. 100", "Plum v. Gatekeepers", "")
            library._from_scholar("411 U.S. 100", "Plum v. Gatekeepers", "")
        self.assertEqual(fetcher.unseen.call_count, 1)


class LimitTests(unittest.TestCase):

    def test_it_waits_as_long_as_courtlistener_says(self):
        import courtlistener

        said = []

        class Client:
            asked = 0

            def lookup_citation(self, _text):
                self.asked += 1
                if self.asked == 1:
                    raise courtlistener.RateLimitedError(1)
                return [{"citation": "9 X.Y. 9", "status": 404}]

            def wait_s(self):
                return 0.01

        library = brief_library.Library(Client(), None, say=said.append)
        library._asked["9 X.Y. 9"] = threading.Event()
        library._ask(["9 X.Y. 9"])
        self.assertEqual(library._listed["9 X.Y. 9"]["status"], 404)
        self.assertIn("limits how often", said[0])


if __name__ == "__main__":
    unittest.main()
