"""The same Scholar document stays open until Google accepts or refuses it."""

import unittest
from unittest.mock import Mock

import scholar_pages
import scholar_window


@unittest.skipUnless(scholar_window.available(), "requires Qt WebEngine")
class VerificationWindowTests(unittest.TestCase):
    search = "https://scholar.google.com/scholar?q=Brown&as_sdt=4"
    sorry = "https://www.google.com/sorry/index"
    widget = '<form id="captcha-form"><div class="g-recaptcha"></div></form>'
    results = '<div class="gs_r"><h3 class="gs_rt">Brown v. Board</h3></div>'

    def setUp(self):
        from scholar_window_view import LookupView
        self.inspect = LookupView._inspect
        self.view = view = Mock(spec=LookupView)
        view.key = scholar_pages.page_key(self.search)
        view.requested = self.search
        view.solve = view.load_ok = True
        view.shown_navigation = None
        view.deadline, view.poll = Mock(), Mock()
        view.finished, view.notify = Mock(), Mock()
        self.finished = view.finished
        view._finish.side_effect = lambda *args: LookupView._finish(view, *args)

    def visit(self, url, html, navigation=1):
        self.view.navigation = navigation
        self.view.url.return_value.toString.return_value = url
        self.inspect(self.view, navigation, url, html)

    def test_normal_result_stays_hidden(self):
        self.visit(self.search, self.results)
        self.finished.assert_called_once_with("page", self.results)
        self.view.show.assert_not_called()

    def test_solve_consumes_the_redirected_document_without_navigating_again(self):
        self.visit(self.sorry, self.widget)
        self.visit(self.sorry, self.widget)
        self.view.show.assert_called_once()
        self.view.notify.assert_called_once_with("challenge", None)
        self.visit(self.search + "&sgst=returned", self.results, 2)
        self.finished.assert_called_once_with("page", self.results)
        self.view.load.assert_not_called()

    def test_second_top_level_challenge_stops(self):
        self.visit(self.sorry, self.widget)
        self.visit(self.sorry, self.widget, 2)
        self.assertEqual(self.finished.call_args.args[0], "blocked")
        self.view.show.assert_called_once()
        self.view.load.assert_not_called()

    def test_hard_denial_stays_hidden(self):
        self.visit(self.sorry, "<p>Our systems have detected unusual traffic</p>")
        self.assertEqual(self.finished.call_args.args[0], "blocked")
        self.view.show.assert_not_called()

    def test_stored_copy_check_stays_hidden(self):
        self.view.solve = False
        self.visit(self.sorry, self.widget)
        self.assertEqual(self.finished.call_args.args[0], "blocked")
        self.view.show.assert_not_called()

    def test_unrelated_result_is_never_delivered(self):
        self.visit(self.sorry, self.widget)
        self.visit(self.search.replace("Brown", "Smith"), self.results, 2)
        self.assertEqual(self.finished.call_args.args[0], "blocked")

    def test_empty_results_shell_waits_for_the_document(self):
        self.visit(self.search, '<div id="gs_res_ccl"></div>')
        self.finished.assert_not_called()
        self.view.show.assert_not_called()
        self.visit(self.search, self.results)
        self.finished.assert_called_once_with("page", self.results)

    def test_a_sign_in_wall_stays_hidden_and_says_so(self):
        self.view.load_ok = False
        self.view.page.return_value.refused = "accounts.google.com"
        self.visit(self.search, "<html><body>Sign in</body></html>")
        self.finished.assert_called_once_with(
            "blocked", "Google Scholar wants a signed-in Google account")
        self.view.show.assert_not_called()

    def test_opinion_requires_its_text(self):
        case = "https://scholar.google.com/scholar_case?case=123"
        self.view.key = scholar_pages.page_key(case)
        self.view.requested = case
        self.visit(case, '<div id="gs_opinion"></div>')
        self.finished.assert_not_called()
        opinion = '<div id="gs_opinion">The Court delivered its opinion.</div>'
        self.visit(case, opinion)
        self.finished.assert_called_once_with("page", opinion)


class EnglishTests(unittest.TestCase):
    # In another interface language Scholar drops the case-law filter.
    def test_scholar_is_asked_in_english(self):
        self.assertEqual(
            scholar_window._in_english(
                "https://scholar.google.com/scholar?q=Brown&as_sdt=2006"),
            "https://scholar.google.com/scholar?q=Brown&as_sdt=2006&hl=en")
        self.assertEqual(
            scholar_window._in_english(
                "https://scholar.google.com/scholar_case?case=123"),
            "https://scholar.google.com/scholar_case?case=123&hl=en")

    def test_a_language_already_asked_for_is_kept(self):
        url = "https://scholar.google.com/scholar?cites=1&as_sdt=2006&hl=en"
        self.assertEqual(scholar_window._in_english(url), url)


if __name__ == "__main__":
    unittest.main()
