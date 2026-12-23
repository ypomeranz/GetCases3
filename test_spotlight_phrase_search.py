"""Spotlight falls back to a subject search when its name filters find nothing.

Spotlight ranks Google Scholar and CourtListener hits on how close each case
*name* is to what was typed, and drops the rest.  That is right for a caption
("Roe v. Wade") and wrong for a subject ("qualified immunity clearly
established"), where every hit is dropped on the way in and the dropdown comes
back empty even though Scholar answered the query perfectly well.

So when the name pass leaves at most one row, Scholar's own first results page
— which is already a plain full-text search — is shown as it stands, in
Scholar's relevance order, and the status line says that is what happened.

A query is also read before it is searched (``spotlight_query_kind``): one
plainly a phrase goes to Scholar alone and its page is up the moment it is in;
one that might be either is searched as a name, and read as a phrase as soon
as Scholar's page shows no case called that — not after CourtListener's
slower name searches.

The rows and the searches run here against stand-ins for the window and the
sources (see ``spotlight_fakes``).
"""

import ast
import types
import unittest
from types import SimpleNamespace
from unittest import mock

import app_source
import search_ranking
import spotlight_search
from google_scholar import ScholarResult
from search_ranking import (
    BUCKET_CAPS,
    spotlight_phrase_page as phrase_page,
    spotlight_query_kind as query_kind,
)
from spotlight_fakes import FakeScholar, make_rows, make_search, scholar_page


TREE = app_source.TREE


def _source_of(cls: str, name: str) -> str:
    body = next(n.body for n in TREE.body
                if isinstance(n, ast.ClassDef) and n.name == cls)
    for node in body:
        if isinstance(node, ast.FunctionDef) and node.name == name:
            return app_source.segment(node)
    raise AssertionError(f"{cls} has no {name}")


def _hits(n: int) -> list:
    return [types.SimpleNamespace(title=f"Case {i}", url=f"u{i}",
                                  source="Supreme Court, 1973",
                                  snippet="", cited_by=0)
            for i in range(n)]


# ---------------------------------------------------------------------------
# When the fallback fires
# ---------------------------------------------------------------------------


class WhenItFiresTests(unittest.TestCase):
    def test_an_empty_dropdown_gets_scholars_page(self):
        page = _hits(8)
        self.assertEqual(phrase_page(page, 0, False), page)

    def test_so_does_a_dropdown_with_a_single_stray_row(self):
        # One survivor is as much a miss as none: a subject query that happens
        # to share a word with one case name should not be answered by it.
        page = _hits(8)
        self.assertEqual(phrase_page(page, 1, False), page)

    def test_two_rows_are_treated_as_a_real_answer(self):
        self.assertEqual(phrase_page(_hits(8), 2, False), [])

    def test_a_full_dropdown_is_left_alone(self):
        self.assertEqual(phrase_page(_hits(8), 9, False), [])

    def test_a_reporter_citation_is_never_read_as_a_phrase(self):
        # "410 U.S. 113" pins one case; finding none of it is a genuine miss,
        # not something the filters did.
        self.assertEqual(phrase_page(_hits(8), 0, True), [])

    def test_nothing_from_scholar_means_nothing_to_fall_back_to(self):
        self.assertEqual(phrase_page([], 0, False), [])
        self.assertEqual(phrase_page(None, 0, False), [])

    def test_the_page_is_copied_not_handed_over(self):
        page = _hits(3)
        out = phrase_page(page, 0, False)
        out.append("x")
        self.assertEqual(len(page), 3)

    def test_scholars_own_order_is_kept(self):
        # Relevance order is exactly what a subject search wants; the caption
        # ranking that reorders a name search has no business here.
        page = _hits(5)
        self.assertEqual([r.title for r in phrase_page(page, 0, False)],
                         [r.title for r in page])

    def test_the_threshold_is_stated_once(self):
        self.assertEqual(search_ranking.SPOTLIGHT_PHRASE_MAX_ROWS, 1)


# ---------------------------------------------------------------------------
# How the rows are put up
# ---------------------------------------------------------------------------


class PhraseRowTests(unittest.TestCase):
    """Scholar's page, put up as the phrase's answer."""

    def rows(self, page, kind="name"):
        rows = make_rows(kind, searches=1)
        rows.scholar_page = page
        return rows

    def test_the_unfiltered_page_is_kept_as_scholar_ranked_it(self):
        # None of these is a case called "Loper Bright", so none of them is a
        # row by name; all of them are the phrase's page.
        page = scholar_page(6)
        search = make_search("Loper Bright", scholar=FakeScholar(page))
        search._ask_scholar()
        self.assertEqual(search._rows.scholar_page, page)
        search.root.run()
        self.assertEqual(search.view.names(), [r.title for r in page])

    def test_a_citation_row_is_not_part_of_the_phrases_page(self):
        cited = ScholarResult("Palsgraf Case", "", "12 Nowhere 5", "", 900)
        search = make_search("Loper Bright",
                             scholar=FakeScholar([cited, *scholar_page(2)]))
        search._ask_scholar()
        self.assertNotIn(cited, search._rows.scholar_page)
        self.assertEqual(len(search._rows.scholar_page), 2)

    def test_and_only_once(self):
        rows = self.rows(scholar_page(3))
        rows.show_phrase_page(True)
        rows.scholar_page = scholar_page(6)
        rows.show_phrase_page(True)
        self.assertEqual(len(rows.view.rows), 3)

    def test_the_rows_say_they_are_phrase_matches(self):
        rows = self.rows(scholar_page(1))
        rows.show_phrase_page(True)
        self.assertIn("Scholar (phrase match)", rows.view.rows[0]["detail"])

    def test_they_open_the_way_any_scholar_hit_does(self):
        # Same opener as the name-matched rows, so a phrase hit behaves like
        # every other Scholar result once clicked.
        page = scholar_page(1)
        rows = self.rows(page)
        rows.show_phrase_page(True)
        self.assertEqual(rows.view.rows[0]["open_fn"][:2],
                         ("scholar", page[0].url))

    def test_it_says_so_only_when_rows_were_actually_added(self):
        # The page may hold nothing the dropdown was not already showing.
        page = scholar_page(1)
        rows = self.rows(page)
        rows.add("scholar", "scotus", page[0].title, "401 U.S. 2", "1951",
                 "Scholar", None)
        rows.finished()
        rows.show_status()
        self.assertEqual(rows.view.status, "1 results")

    def test_the_phrase_page_may_fill_the_dropdown(self):
        # It is shown *because* nothing else was found, so it is not rationed
        # the way a source competing for room is.
        self.assertGreaterEqual(BUCKET_CAPS["phrase"], 10)
        self.assertGreater(BUCKET_CAPS["phrase"], BUCKET_CAPS["scholar"])


# ---------------------------------------------------------------------------
# Reading the query before it is searched
# ---------------------------------------------------------------------------


class QueryKindTests(unittest.TestCase):
    def assertKind(self, kind, *queries):
        for q in queries:
            with self.subTest(q=q):
                self.assertEqual(query_kind(q), kind)

    def test_a_caption_is_a_name(self):
        self.assertKind("name", "Roe v. Wade", "roe v wade", "Roe vs Wade",
                        "In re Gault", "Ex parte Milligan",
                        "Matter of Baby M", "Estate of Thornton",
                        "United States ex rel. Touhy Ragen",
                        "Smith et al", "Chevron U.S.A. Inc.",
                        "Nat'l Fed'n of Indep. Bus.",
                        "Dep't of Commerce New York",
                        "Doe Roe (7th Cir. 2009)")

    def test_a_citation_is_never_a_phrase(self):
        self.assertKind("name", "410 U.S. 113", "Roe 410 U.S. 113",
                        "is it 410 U.S. 113")

    def test_one_word_is_a_name(self):
        self.assertKind("name", "Miranda", "Chevron", "Dobbs", "", "   ")

    def test_quotation_marks_ask_for_a_phrase(self):
        self.assertKind("phrase", '"separate but equal"',
                        "“with all deliberate speed”",
                        '"Brown Board" segregation')

    def test_but_a_quoted_caption_is_still_a_name(self):
        self.assertKind("name", '"Roe v. Wade"')

    def test_a_subject_or_a_sentence_is_a_phrase(self):
        self.assertKind(
            "phrase",
            "qualified immunity clearly established",
            "qualified immunity", "strict scrutiny",
            "dormant commerce clause", "major questions doctrine",
            "deliberate indifference to serious medical needs",
            "a page of history is worth a volume of logic",
            "the right to be let alone", "I know it when I see it",
            "arbitrary and capricious", "shocks the conscience",
            "don't ask don't tell", "felony murder rule",
            "good faith exception", "business judgment rule",
            "res ipsa loquitur", "habeas corpus", "de novo review",
            "mens rea", "forum non conveniens", "prima facie case")

    def test_words_that_could_be_a_name_are_either(self):
        self.assertKind(
            "either",
            "Citizens United", "Loper Bright", "International Shoe",
            "Standard Oil", "Friends of the Earth", "Right to Life",
            "Students for Fair Admissions", "Liberty Mutual",
            "Planned Parenthood of Southeastern Pennsylvania",
            "Citizens for a Better Environment",
            "fruit of the poisonous tree", "clear and present danger")

    def test_a_tail_word_needs_three_words(self):
        # Of two it is as often a surname: "Strong Rule", "Deane Test".
        self.assertKind("either", "Strong Rule", "Deane Test", "Lemon test")
        self.assertKind("phrase", "Lemon test factors", "Lemon three part test")

    def test_contractions_of_names_and_of_sentences_are_told_apart(self):
        self.assertKind("name", "Env't Def. Fund", "Gov't Emps. Ins.",
                        "Att'y Gen. Texas", "Ass'n of Data Processing")
        self.assertKind("phrase", "isn't harmless", "can't be waived")

    def test_pieces_of_other_words_are_not_words(self):
        # "d/b/a", a hyphenated tribe's name, a middle initial.
        self.assertKind("either", "Gillon d/b/a Igmc",
                        "Match-e-be-nash-she-wish Band",
                        "John A Smith")

    def test_surnames_and_abbreviations_left_out_of_the_lists(self):
        # May, Will, Do, He, How, More — and "No." / "So." / "Am." once
        # their periods are gone.
        self.assertKind("either", "May Department Stores", "Will Smith",
                        "Do Nguyen", "He Jiang", "Thomas More",
                        "School District No 1", "So Pac", "Am Elec Power")


# ---------------------------------------------------------------------------
# When the phrase page goes up
# ---------------------------------------------------------------------------


class EarlyFallbackTests(unittest.TestCase):
    """Whether Scholar's page goes up as a phrase, and when."""

    def make(self, kind, *, rows_already=0, total=4):
        rows = make_rows(kind, searches=total)
        rows.scholar_page = scholar_page(8)
        for i in range(rows_already):
            self.add_name(rows, i)
        self.rows, self.view = rows, rows.view
        return rows

    def add_name(self, rows, i):
        rows.add("ranked", "ca9", f"Named{i} v. Other{i}", f"{900 + i} F.2d 5",
                 "1990", "CourtListener", None)

    def finish(self, n):
        for _ in range(n):
            self.rows.finished()

    def phrase_rows(self):
        return [r for r in self.view.rows if r["bucket"] == "phrase"]

    def test_words_that_might_not_be_a_name_need_not_wait(self):
        # Scholar's rows are up, no case of that name among them, and
        # CourtListener's name searches still out: the page goes up now.
        rows = self.make("either")
        self.finish(1)
        rows.scholar_rows_up()
        self.assertEqual(len(self.phrase_rows()), 8)
        self.assertIn("for this phrase", self.view.status)
        self.assertIn("still looking for a case of that name",
                      self.view.status)

    def test_a_name_still_waits_for_everything(self):
        # Firing while CourtListener is still working would fill the dropdown
        # with phrase hits that a name match was about to displace.
        rows = self.make("name")
        self.finish(1)
        rows.scholar_rows_up()
        self.assertEqual(self.phrase_rows(), [])
        self.finish(3)
        rows.show_status()
        self.assertEqual(len(self.phrase_rows()), 8)
        self.assertEqual(self.view.status,
                         "No case of that name — 8 results for this phrase")

    def test_a_name_scholar_put_first_is_not_a_phrase(self):
        # "Palsgraf": Scholar's first result is the case's citation, listed
        # from static.case.law, and CourtListener did not answer.  One row,
        # but the case of that name, not a stray.
        rows = self.make("name", rows_already=1)
        rows.scholar_top_listed = True
        self.finish(4)
        rows.show_status()
        self.assertEqual(self.phrase_rows(), [])
        self.assertEqual(self.view.status, "1 results")

    def test_words_that_may_be_either_still_read_as_a_phrase(self):
        # "Terry stop": Terry v. Ohio may well head Scholar's page.
        rows = self.make("either", rows_already=1)
        rows.scholar_top_listed = True
        self.finish(1)
        rows.scholar_rows_up()
        self.assertEqual(len(self.phrase_rows()), 8)

    def test_not_before_scholars_own_rows_are_up(self):
        # Another source's status, run while Scholar's rows are still
        # queued, must not count the rows without them.
        rows = self.make("either")
        self.finish(2)
        rows.show_status()
        self.assertEqual(self.phrase_rows(), [])

    def test_not_when_scholar_found_cases_of_that_name(self):
        rows = self.make("either", rows_already=2)
        self.finish(1)
        rows.scholar_rows_up()
        self.assertEqual(self.phrase_rows(), [])
        self.assertEqual(self.view.status, "2 results so far…")

    def test_case_names_found_afterwards_are_counted_apart(self):
        # …and still have room under the phrase's rows.
        rows = self.make("either")
        self.finish(1)
        rows.scholar_rows_up()
        self.add_name(rows, 0)
        self.add_name(rows, 1)
        self.finish(3)
        rows.show_status()
        self.assertEqual(self.view.status,
                         "10 results — 8 for this phrase, then 2 by case name")

    def test_a_full_phrase_page_leaves_room_for_names(self):
        rows = self.make("either")
        rows.scholar_page = scholar_page(10)
        rows.show_phrase_page()
        self.add_name(rows, 0)
        self.assertEqual(len(self.view.rows), 11)

    def test_a_phrase_shows_scholars_page_whatever_is_up_already(self):
        rows = self.make("phrase", rows_already=2, total=2)
        rows.show_phrase_page(True)
        self.assertEqual(len(self.phrase_rows()), 8)
        self.finish(2)
        rows.show_status()
        self.assertEqual(self.view.status, "10 results for this phrase")

    def test_a_phrase_says_so_while_it_is_searched(self):
        self.make("phrase", total=2).show_status()
        self.assertEqual(self.view.status, "Searching…")

    def test_a_phrase_scholar_had_nothing_for(self):
        rows = self.make("phrase", rows_already=2, total=2)
        rows.scholar_page = []
        rows.cl_phrase_rows = True
        self.finish(2)
        rows.show_status()
        self.assertEqual(
            self.view.status,
            "2 results for this phrase (CourtListener — none on Google "
            "Scholar)")


class _Client:
    """CourtListener, answering a full-text search with one opinion."""

    def __init__(self):
        self.asked = []

    def limit_notice(self):
        return ""

    def search(self, query, **options):
        self.asked.append((query, options))
        return {"results": [{
            "caseName": "Estelle v. <mark>Gamble</mark>", "court_id": "ca5",
            "citation": ["516 F.2d 937"], "dateFiled": "1975-01-01",
            "opinions": [{"id": 7, "snippet": "deliberate indifference"}]}]}


class PhraseSearchTests(unittest.TestCase):
    """How a phrase is searched for."""

    QUERY = "deliberate indifference to serious medical needs"

    def test_scholars_page_goes_up_unranked_as_soon_as_it_is_in(self):
        page = scholar_page(4)
        search = make_search(self.QUERY, scholar=FakeScholar(page))
        search._ask_scholar()
        search.root.run()
        self.assertEqual(search.view.names(), [r.title for r in page])

    def test_scholars_rows_are_up_before_its_page_is_read_as_a_phrase(self):
        # Two cases of the name: counted before the page is, so it stays a
        # name search.
        page = [ScholarResult("Loper Bright Enters. v. Raimondo",
                              "https://scholar.google.com/scholar_case?case=1",
                              "603 U.S. 369 - Supreme Court, 2024"),
                ScholarResult("Loper Bright Enters. v. Raimondo",
                              "https://scholar.google.com/scholar_case?case=2",
                              "45 F. 4th 359 - Court of Appeals, Dist. of "
                              "Columbia Circuit, 2022")] + scholar_page(5)
        search = make_search("Loper Bright", scholar=FakeScholar(page))
        search._ask_scholar()
        search.root.run()
        self.assertEqual([r["bucket"] for r in search.view.rows],
                         ["scholar", "scholar"])

    def test_courtlistener_answers_a_phrase_only_when_scholar_does_not(self):
        client = _Client()
        search = make_search(self.QUERY, client=client,
                             scholar=FakeScholar(scholar_page(4)))
        search._ask_scholar()
        search._ask_courtlistener()
        self.assertEqual(client.asked, [])

        search = make_search(self.QUERY, client=client, scholar=FakeScholar())
        search._ask_scholar()
        search._ask_courtlistener()
        search.root.run()
        self.assertEqual(client.asked[0][0], self.QUERY)
        self.assertTrue(client.asked[0][1]["highlight"])
        row, = search.view.rows
        self.assertEqual(row["name"], "Estelle v. Gamble")
        self.assertIn("CourtListener (phrase match)", row["detail"])
        self.assertEqual(row["snippet"], "deliberate indifference")

    def test_it_waits_for_scholar_only_so_long(self):
        search = make_search(self.QUERY, client=_Client(),
                             scholar=FakeScholar())
        with mock.patch.object(spotlight_search,
                               "SPOTLIGHT_PHRASE_CL_WAIT_S", 0.01):
            search._ask_courtlistener()     # Scholar never answers
        search.root.run()
        self.assertEqual(len(search.view.rows), 1)
        self.assertLessEqual(search_ranking.SPOTLIGHT_PHRASE_CL_WAIT_S, 10)

    def asked(self, query):
        """The sources a search for *query* asks."""
        search = make_search(query, saved=object())
        asked = []
        for name in ("scholar", "courtlistener", "saved_opinions",
                     "english_reports"):
            setattr(search, f"_ask_{name}",
                    lambda *_args, name=name: asked.append(name))
        with mock.patch.object(spotlight_search.threading, "Thread",
                               lambda target, daemon: SimpleNamespace(
                                   start=target)), \
                mock.patch.object(spotlight_search.scotus_index, "ready",
                                  return_value=False):
            search._start()
        self.assertEqual(search._rows._searches, len(asked))
        return asked

    def test_a_phrase_is_not_searched_as_a_name(self):
        self.assertEqual(self.asked(self.QUERY),
                         ["scholar", "courtlistener"])
        self.assertEqual(self.asked("Loper Bright"),
                         ["scholar", "courtlistener", "saved_opinions",
                          "english_reports"])


class ScholarOpenerTests(unittest.TestCase):
    """The opener both paths share."""

    def setUp(self):
        self.src = _source_of("CourtListenerGUI", "_scholar_result_opener")

    def test_it_fetches_the_opinion_page_off_the_ui_thread(self):
        self.assertIn("threading.Thread(target=run, daemon=True).start()",
                      self.src)
        self.assertIn("fetcher.fetch_by_url(result.url)", self.src)

    def test_a_page_that_will_not_load_falls_back_to_courtlistener(self):
        self.assertIn("self._scholar_case_fallback", self.src)

    def test_a_loaded_page_opens_the_reader(self):
        self.assertIn("_ScholarTextWindow(self.root, self, u, h, item=None)",
                      self.src)


if __name__ == "__main__":
    unittest.main()
