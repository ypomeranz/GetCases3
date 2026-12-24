"""The copies of an opinion a reader holds, and finding the others."""

import unittest
from types import SimpleNamespace
from unittest import mock

import case_search
import case_text
import copy_finder
import scholar_cases
from citation_fakes import copies
from copy_finder import CopyFinder
from google_scholar import Block, Span
from opinion_copies import OpinionCopies, OpinionCopy, scholar_copy

PAGE = ('<div id="gs_opinion"><center>410 U.S. 113 (1973)</center>'
        "<center>ROE v. WADE.</center><p>It is so ordered.</p></div>")


def part(*spans):
    return SimpleNamespace(kind="majority", footnotes=[],
                           blocks=[Block("para", list(spans))])


class CopyTests(unittest.TestCase):
    def test_a_part_begins_on_the_page_the_one_before_it_ended_on(self):
        copy = OpinionCopy("scholar", parts=[
            part(Span("First. "), Span("*115", pagenum=True)),
            part(Span("Second.")), part(Span("*120", pagenum=True))])
        self.assertEqual([copy.page_at(i) for i in range(4)],
                         [None, 115, 115, None])

    def test_the_words_are_the_plain_text_where_there_are_no_blocks(self):
        copy = OpinionCopy("courtlistener", plain="As given.")
        self.assertEqual(copy.words, "As given.")
        copy = OpinionCopy("courtlistener", plain="As given.",
                           blocks=[Block("para", [Span("As parsed.")])])
        self.assertIn("As parsed.", copy.words)

    def test_scholar_s_copy_is_opened_again_from_its_page(self):
        copy = scholar_copy("https://s/1", PAGE)
        self.assertIn("It is so ordered.", copy.words)
        self.assertEqual(copy.opened_on(), ("https://s/1", PAGE, {}))

    def test_each_reader_labels_parts_of_its_own(self):
        first, second = scholar_copy("u", PAGE), scholar_copy("u", PAGE)
        first.parts[0].label = "Opinion (Blackmun, J.)"
        self.assertNotEqual(second.parts[0].label, first.parts[0].label)

    def test_another_source_s_is_opened_again_under_its_own_name(self):
        copy = OpinionCopy("courtlistener", "static.case.law", "u.json",
                           "case_law", scan_url="u.pdf")
        url, html, given = copy.opened_on()
        self.assertEqual((url, html), ("", ""))
        self.assertEqual(given["primary_source_label"], "static.case.law")
        self.assertEqual(given["history_pdf_url"], "u.pdf")


class CopiesTests(unittest.TestCase):
    def test_scholar_s_copy_waits_until_it_is_shown(self):
        held = copies(scholar=False, plain="text")
        self.assertFalse(held.scholar_waits)
        held.add(OpinionCopy("scholar", plain="text"))
        self.assertTrue(held.scholar_waits)
        self.assertIs(held.best, held.scholar)
        held.shown = held.scholar
        self.assertFalse(held.scholar_waits)

    def test_the_only_copy_is_the_best(self):
        only = OpinionCopy("courtlistener")
        self.assertIs(OpinionCopies(only).best, only)


class Now:
    def __init__(self, target, daemon=None):
        self.start = target


class FinderTests(unittest.TestCase):
    def setUp(self):
        self.app = mock.Mock()
        self.fetcher = self.app.scholar_fetcher.return_value
        self.found = mock.Mock()
        for patched in (
                mock.patch.object(copy_finder.threading, "Thread", Now),
                mock.patch.object(copy_finder.time, "sleep"),
                mock.patch.object(scholar_cases, "scholar_gave_up",
                                  return_value=False)):
            patched.start()
            self.addCleanup(patched.stop)

    def finder(self, **item):
        return CopyFinder(self.app, item, lambda fn, *args: fn(*args))

    def test_courtlistener_s_copy_is_found_by_the_citation(self):
        failed = mock.Mock()
        with mock.patch.object(case_search, "cl_item_for_citation",
                               return_value={"cluster_id": 7}) as asked, \
                mock.patch.object(case_text, "assemble_case_parts",
                                  return_value=(["p"], ["b"], "text", {})):
            self.assertTrue(self.finder().courtlistener(
                "410 U.S. 113", "Roe v. Wade", self.found, failed))
        self.assertEqual(asked.call_args.args[1], "410 U.S. 113")
        copy = self.found.call_args.args[0]
        self.assertEqual((copy.mode, copy.parts, copy.plain),
                         ("courtlistener", ["p"], "text"))
        failed.assert_not_called()

    def test_a_case_courtlistener_lacks_says_so(self):
        failed = mock.Mock()
        with mock.patch.object(case_search, "cl_item_for_citation",
                               return_value=None):
            self.finder().courtlistener("1 X 1", "", self.found, failed)
        failed.assert_called_once_with("No CourtListener match for '1 X 1'.")

    def test_nothing_is_asked_without_a_client(self):
        self.app.get_client.return_value = None
        self.assertFalse(self.finder().courtlistener(
            "1 X 1", "", self.found, mock.Mock()))

    def test_a_parallel_citation_s_page_is_kept_as_the_case_s(self):
        self.fetcher.fetch_by_citation.return_value = ("u", "<p>")
        with mock.patch.object(copy_finder, "scholar_parallel_cites",
                               return_value=["93 S. Ct. 705"]):
            self.finder(cluster_id=7).scholar_again(
                "410 U.S. 113", "https://s/1", "", self.found)
        self.found.assert_called_once_with(
            "u", "<p>", "Google Scholar version found at 93 S. Ct. 705")
        self.fetcher.put_cached.assert_called_once_with(
            "verified:cluster:7", "u", "<p>")
        self.fetcher.fetch_by_url.assert_not_called()

    def test_the_link_is_asked_until_scholar_says_it_has_none(self):
        self.fetcher.fetch_by_url.return_value = None
        self.fetcher.last_fetch_absent.side_effect = [False, True]
        with mock.patch.object(copy_finder, "scholar_parallel_cites",
                               return_value=[]):
            self.finder().scholar_again("1 X 1", "https://s/1", "",
                                        self.found, attempts=5)
        self.assertEqual(self.fetcher.fetch_by_url.call_count, 2)
        self.found.assert_not_called()

    def test_the_search_behind_another_source_s_text(self):
        with mock.patch.object(scholar_cases, "find_scholar_for_item",
                               return_value=(("u", "<p>"), None, "")):
            self.finder(cluster_id=7).scholar(self.found)
        self.found.assert_called_once_with(
            "u", "<p>", "matching Google Scholar version found")
        self.found.reset_mock()
        self.finder().scholar(self.found)       # no case to look for
        self.found.assert_not_called()


if __name__ == "__main__":
    unittest.main()
