"""Spotlight falls back to a subject search when its name filters find nothing.

Spotlight ranks Google Scholar and CourtListener hits on how close each case
*name* is to what was typed, and drops the rest.  That is right for a caption
("Roe v. Wade") and wrong for a subject ("qualified immunity clearly
established"), where every hit is dropped on the way in and the dropdown comes
back empty even though Scholar answered the query perfectly well.

So when the name pass leaves at most one row, Scholar's own first results page
— which is already a plain full-text search — is shown as it stands, in
Scholar's relevance order, and the status line says that is what happened.

A query is also read before it is searched (``_spotlight_query_kind``): one
plainly a phrase goes to Scholar alone and its page is up the moment it is in;
one that might be either is searched as a name, and read as a phrase as soon
as Scholar's page shows no case called that — not after CourtListener's
slower name searches.

Lifted out of ``courtlistener_gui`` with ``ast`` (importing it needs tkinter,
absent on a headless run) and driven against stubs.
"""

import ast
import pathlib
import re
import sys
import types
import typing
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).parent))
from citations import HAND_TYPED_CITE_RE  # noqa: E402


SRC = pathlib.Path(__file__).with_name("courtlistener_gui.py").read_text()
TREE = ast.parse(SRC)


class _Tk:
    TclError = Exception
    Misc = Menu = Frame = Toplevel = Entry = object


def _load_functions(names, extra=None) -> dict:
    found = {n.name: ast.get_source_segment(SRC, n) for n in TREE.body
             if isinstance(n, ast.FunctionDef) and n.name in names}
    missing = [n for n in names if n not in found]
    if missing:
        raise AssertionError(f"module-level functions not found: {missing}")
    ns = {"tk": _Tk, "re": re, "Optional": typing.Optional}
    ns.update(extra or {})
    for name in names:
        exec(found[name], ns)
    return ns


def _module_value(name: str):
    for node in TREE.body:
        targets = (
            node.targets if isinstance(node, ast.Assign)
            else [node.target] if isinstance(node, ast.AnnAssign) else []
        )
        if any(isinstance(t, ast.Name) and t.id == name for t in targets):
            return eval(ast.get_source_segment(SRC, node.value),  # noqa: S307
                        {"frozenset": frozenset})
    raise AssertionError(f"module-level constant not found: {name}")


def _source_of(cls: str, name: str) -> str:
    body = next(n.body for n in TREE.body
                if isinstance(n, ast.ClassDef) and n.name == cls)
    for node in body:
        if isinstance(node, ast.FunctionDef) and node.name == name:
            return ast.get_source_segment(SRC, node)
    raise AssertionError(f"{cls} has no {name}")


def _nested_source(cls: str, method: str, inner: str) -> str:
    """The source of a closure defined inside *method* — the spotlight
    dropdown is one long function of them."""
    outer = next(n for n in TREE.body
                 if isinstance(n, ast.ClassDef) and n.name == cls)
    outer = next(n for n in outer.body
                 if isinstance(n, ast.FunctionDef) and n.name == method)
    for node in ast.walk(outer):
        if isinstance(node, ast.FunctionDef) and node.name == inner:
            return ast.get_source_segment(SRC, node)
    raise AssertionError(f"{cls}.{method} has no {inner}")


NS = _load_functions(["_spotlight_phrase_page"],
                     {"_SPOTLIGHT_PHRASE_MAX_ROWS":
                      _module_value("_SPOTLIGHT_PHRASE_MAX_ROWS")})
phrase_page = NS["_spotlight_phrase_page"]

BUCKET_CAPS = _module_value("_BUCKET_CAPS")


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
        self.assertEqual(_module_value("_SPOTLIGHT_PHRASE_MAX_ROWS"), 1)


# ---------------------------------------------------------------------------
# How the rows are put up
# ---------------------------------------------------------------------------


class PhraseRowTests(unittest.TestCase):
    """The dropdown wiring, read off the source it is buried in."""

    def setUp(self):
        self.src = _source_of("CourtListenerGUI", "_show_spotlight_dropdown")

    def test_the_unfiltered_page_is_kept_as_scholar_ranked_it(self):
        self.assertIn("scholar_page[:] = results", self.src)
        self.assertLess(self.src.index("scholar_page[:] = results"),
                        self.src.index("_rank_scholar_spotlight_results"))

    def test_for_a_name_the_fallback_waits_for_everything(self):
        # Firing while CourtListener is still working would fill the dropdown
        # with phrase hits that a name match was about to displace — for a
        # name.  Words that might not be one are read as a phrase as soon as
        # Scholar's rows are up (see EarlyFallbackTests).
        status = _nested_source("CourtListenerGUI", "_show_spotlight_dropdown",
                                "_update_status")
        self.assertIn("_phrase_fallback()", status)
        self.assertLess(status.index("if search_done[0] >= total_searches:"),
                        status.index("_phrase_fallback()"))
        self.assertIn('if query_kind == "either" and scholar_up[0]:', status)

    def test_and_only_once(self):
        self.assertIn("if phrase_done[0]:", self.src)
        self.assertIn("phrase_done[0] = True", self.src)

    def test_the_rows_say_they_are_phrase_matches(self):
        self.assertIn('"Scholar (phrase match)"', self.src)

    def test_they_open_the_way_any_scholar_hit_does(self):
        # Same opener as the name-matched rows, so a phrase hit behaves like
        # every other Scholar result once clicked.
        self.assertIn("self._scholar_result_opener(result, cite)", self.src)
        self.assertIn("self._scholar_result_opener(r, cite)", self.src)

    def test_the_status_line_says_what_happened(self):
        flat = re.sub(r'"\s*\n\s*"', "", self.src)
        self.assertIn("No case of that name", flat)
        self.assertIn("for this phrase", flat)

    def test_it_says_so_only_when_rows_were_actually_added(self):
        # The page may hold nothing the dropdown was not already showing.
        self.assertIn("if phrase_added[0]:", self.src)
        self.assertIn("phrase_added[0] = len(result_rows) - before", self.src)

    def test_the_phrase_page_may_fill_the_dropdown(self):
        # It is shown *because* nothing else was found, so it is not rationed
        # the way a source competing for room is.
        self.assertGreaterEqual(BUCKET_CAPS["phrase"], 10)
        self.assertGreater(BUCKET_CAPS["phrase"], BUCKET_CAPS["scholar"])


# ---------------------------------------------------------------------------
# Reading the query before it is searched
# ---------------------------------------------------------------------------


def _load_query_kind():
    """``_spotlight_query_kind`` with its tables, the real citation regex,
    and a stand-in for the court-hint parser (whose own tests are
    elsewhere): it reads a trailing "(7th Cir. 2009)"."""
    wanted = {"_QUOTED_PHRASE_RE", "_CASE_NAME_MARK_RE", "_PHRASE_WORDS",
              "_SUBJECT_WORDS", "_SUBJECT_TAIL_WORDS", "_LATIN_PHRASE_RE",
              "_QUERY_WORD_RE"}
    ns = {
        "re": re,
        "_LINE_CITE_RE": HAND_TYPED_CITE_RE,
        "_detect_jurisdiction": lambda q: (
            ("ca7", q, "7th Cir.")
            if re.search(r"\(\d+(?:st|nd|rd|th) Cir\.[^)]*\)\s*$", q)
            else None),
    }
    for node in TREE.body:
        if (isinstance(node, ast.Assign)
                and any(isinstance(t, ast.Name) and t.id in wanted
                        for t in node.targets)):
            exec(ast.get_source_segment(SRC, node), ns)
            wanted -= {t.id for t in node.targets}
    if wanted:
        raise AssertionError(f"module-level tables not found: {wanted}")
    return _load_functions(["_spotlight_query_kind"], ns)[
        "_spotlight_query_kind"]


query_kind = _load_query_kind()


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


class _Label:
    def __init__(self):
        self.text = ""

    def configure(self, text=""):
        self.text = text


class EarlyFallbackTests(unittest.TestCase):
    """The dropdown's status closure, run against stubs: whether Scholar's
    page goes up as a phrase, and when."""

    def make(self, kind, *, rows_already=0, total=4):
        self.rows = [object() for _ in range(rows_already)]
        self.label = _Label()
        released = []
        ns = {
            "tk": _Tk,
            "my_gen": 1,
            "self": types.SimpleNamespace(
                _spotlight_generation=1,
                _scholar_result_opener=lambda r, c: (lambda: None)),
            "popup": types.SimpleNamespace(winfo_exists=lambda: True),
            "search_done": [0],
            "total_searches": total,
            "_release_held_scotus": lambda: released.append(1),
            "result_rows": self.rows,
            "query_kind": kind,
            "searching": "Searching…",
            "scholar_suggested": [""],
            "status_lbl": self.label,
            "cl_phrase_rows": [False],
            "phrase_added": [0],
            "phrase_done": [False],
            "names_after_phrase": [0],
            "scholar_up": [False],
            "scholar_top_listed": [False],
            "scholar_page": _hits(8),
            "is_reporter_cite": False,
            "_spotlight_phrase_page": phrase_page,
            "_add_result": lambda *a: self.rows.append(a),
            "_scholar_result_cite": lambda r: "",
            "_scholar_source_to_court_id": lambda s: "scotus",
            "_scholar_source_year": lambda s: "1973",
            "_scholar_result_identity": lambda u: u,
        }
        for inner in ("_update_status", "_phrase_fallback",
                      "_scholar_rows_up"):
            exec(_nested_source("CourtListenerGUI",
                                "_show_spotlight_dropdown", inner), ns)
        self.ns = ns
        return ns

    def phrase_rows(self):
        return [r for r in self.rows
                if isinstance(r, tuple) and r[0] == "phrase"]

    def test_words_that_might_not_be_a_name_need_not_wait(self):
        # Scholar's rows are up, no case of that name among them, and
        # CourtListener's name searches still out: the page goes up now.
        ns = self.make("either")
        ns["search_done"][0] = 1
        ns["_scholar_rows_up"]()
        self.assertEqual(len(self.phrase_rows()), 8)
        self.assertIn("for this phrase", self.label.text)
        self.assertIn("still looking for a case of that name",
                      self.label.text)

    def test_a_name_still_waits_for_everything(self):
        ns = self.make("name")
        ns["search_done"][0] = 1
        ns["_scholar_rows_up"]()
        self.assertEqual(self.phrase_rows(), [])
        ns["search_done"][0] = 4
        ns["_update_status"]()
        self.assertEqual(len(self.phrase_rows()), 8)
        self.assertIn("No case of that name", self.label.text)

    def test_a_name_scholar_put_first_is_not_a_phrase(self):
        # "Palsgraf": Scholar's first result is the case's citation, listed
        # from static.case.law, and CourtListener did not answer.  One row,
        # but the case of that name, not a stray.
        ns = self.make("name", rows_already=1)
        ns["scholar_top_listed"][0] = True
        ns["search_done"][0] = 4
        ns["_update_status"]()
        self.assertEqual(self.phrase_rows(), [])
        self.assertNotIn("No case of that name", self.label.text)

    def test_words_that_may_be_either_still_read_as_a_phrase(self):
        # "Terry stop": Terry v. Ohio may well head Scholar's page.
        ns = self.make("either", rows_already=1)
        ns["scholar_top_listed"][0] = True
        ns["search_done"][0] = 1
        ns["_scholar_rows_up"]()
        self.assertEqual(len(self.phrase_rows()), 8)

    def test_not_before_scholars_own_rows_are_up(self):
        # Another source's status, run while Scholar's rows are still
        # queued, must not count the rows without them.
        ns = self.make("either")
        ns["search_done"][0] = 2
        ns["_update_status"]()
        self.assertEqual(self.phrase_rows(), [])

    def test_not_when_scholar_found_cases_of_that_name(self):
        ns = self.make("either", rows_already=2)
        ns["search_done"][0] = 1
        ns["_scholar_rows_up"]()
        self.assertEqual(self.phrase_rows(), [])
        self.assertEqual(self.label.text, "2 results so far…")

    def test_case_names_found_afterwards_are_counted_apart(self):
        ns = self.make("either")
        ns["search_done"][0] = 1
        ns["_scholar_rows_up"]()
        ns["names_after_phrase"][0] = 2
        self.rows.extend([object(), object()])
        ns["search_done"][0] = 4
        ns["_update_status"]()
        self.assertEqual(self.label.text,
                         "10 results — 8 for this phrase, then 2 by case name")

    def test_a_phrase_shows_scholars_page_whatever_is_up_already(self):
        ns = self.make("phrase", rows_already=2, total=2)
        ns["_phrase_fallback"](True)
        self.assertEqual(len(self.phrase_rows()), 8)
        ns["search_done"][0] = 2
        ns["_update_status"]()
        self.assertEqual(self.label.text, "10 results for this phrase")

    def test_a_phrase_says_so_while_it_is_searched(self):
        ns = self.make("phrase", total=2)
        ns["_update_status"]()
        self.assertEqual(self.label.text, "Searching…")

    def test_a_phrase_scholar_had_nothing_for(self):
        ns = self.make("phrase", total=2)
        ns["scholar_page"][:] = []
        ns["cl_phrase_rows"][0] = True
        self.rows.extend([("phrase",), ("phrase",)])
        ns["search_done"][0] = 2
        ns["_update_status"]()
        self.assertEqual(
            self.label.text,
            "2 results for this phrase (CourtListener — none on Google "
            "Scholar)")


class PhraseWiringTests(unittest.TestCase):
    """How a phrase is searched, read off the dropdown's source."""

    def nested(self, inner):
        return _nested_source("CourtListenerGUI", "_show_spotlight_dropdown",
                              inner)

    def test_scholars_page_goes_up_unranked_as_soon_as_it_is_in(self):
        search = self.nested("search_scholar")
        branch = search.index('if query_kind == "phrase":')
        self.assertLess(search.index("scholar_page[:] = results"), branch)
        self.assertLess(branch,
                        search.index("_rank_scholar_spotlight_results("))
        self.assertIn("self.root.after(0, _phrase_fallback, True)", search)

    def test_scholars_rows_are_up_before_its_page_is_read(self):
        search = self.nested("scholar_search")
        self.assertLess(search.index("scholar_done.set()"),
                        search.index("self.root.after(0, _scholar_rows_up)"))

    def test_courtlistener_answers_a_phrase_only_when_scholar_does_not(self):
        cl = self.nested("cl_search")
        self.assertIn("scholar_done.wait(_SPOTLIGHT_PHRASE_CL_WAIT_S)", cl)
        self.assertIn("if not scholar_page", cl)
        self.assertIn('("phrase", it)', cl)
        self.assertIn('"CourtListener (phrase match)"', cl)
        self.assertLessEqual(_module_value("_SPOTLIGHT_PHRASE_CL_WAIT_S"), 10)

    def test_a_phrase_is_not_searched_as_a_name(self):
        src = _source_of("CourtListenerGUI", "_show_spotlight_dropdown")
        gate = src.index('if query_kind != "phrase":')
        self.assertLess(gate, src.index("target=opinion_db_search"))
        self.assertLess(gate, src.index("target=engrep_search"))

    def test_case_names_after_phrase_rows_still_have_room(self):
        add = self.nested("_add_result")
        self.assertIn('bucket_counts.get("phrase", 0)', add)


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

    def test_it_is_defined_once_and_used_by_both_passes(self):
        dropdown = _source_of("CourtListenerGUI", "_show_spotlight_dropdown")
        self.assertNotIn("def make_opener(sr=", dropdown)
        self.assertEqual(dropdown.count("self._scholar_result_opener("), 2)


if __name__ == "__main__":
    unittest.main()
