"""A blocked search must not masquerade as a real empty result page."""

import unittest
from pathlib import Path

from scholar_pages import (
    has_search_content,
    is_challenge,
    is_search_url,
    lists_no_cases,
    response_needs_browser,
    searched_case_law,
)


URL = "https://scholar.google.com/scholar?q=test&as_sdt=4"
OPINION_URL = "https://scholar.google.com/scholar_case?case=123"
RESULTS = """<div class="gs_r gs_or gs_scl"><h3 class="gs_rt">
<a href="/scholar_case?case=123">Example v. Respondent</a></h3>
<div class="gs_rs">A case result.</div></div>"""


class SearchContentTests(unittest.TestCase):
    def test_real_citing_page_fixture_has_search_content(self):
        html = (Path(__file__).parent / "test_data" / "scholar_cites_roe.html").read_text(
            encoding="utf-8")
        self.assertTrue(has_search_content(html))
        self.assertFalse(response_needs_browser(URL, URL, html))

    def test_a_result_does_not_need_the_outer_results_container(self):
        self.assertTrue(has_search_content(RESULTS))

    def test_citation_only_titles_are_results(self):
        html = '<div class="gs_r"><h3 class="gs_rt"><span>[CITATION]</span> '
        html += 'Example v. Respondent, 123 US 456</h3></div>'
        self.assertTrue(has_search_content(html))

    def test_empty_shells_and_result_shaped_placeholders_are_not_results(self):
        for html in ('', '<div id="gs_res_ccl"></div>',
                     '<div class="gs_r">Loading...</div>',
                     '<div class="gs_r"><h3 class="gs_rt"> </h3></div>',
                     '<div class="gs_r"><h3 class="gs_rt">[CITATION]</h3></div>',
                     '<html><body>Access denied</body></html>'):
            with self.subTest(html=html):
                self.assertFalse(has_search_content(html))
                self.assertTrue(response_needs_browser(URL, URL, html))

    def test_explicit_empty_search_notices_are_valid_answers(self):
        for notice in ('Your search - example - did not match any articles.',
                       'No results found.', 'No articles were found for this search.',
                       'Your query returned no results.', 'No results',
                       'Your search did not return any results.'):
            with self.subTest(notice=notice):
                html = f'<div id="gs_res_ccl"><div class="gs_r">{notice}</div></div>'
                self.assertTrue(has_search_content(html))
                self.assertFalse(response_needs_browser(URL, URL, html))

    def test_did_you_mean_without_an_answer_is_not_proof_of_results(self):
        html = '<div id="gs_res_ccl"><div class="gs_r">Did you mean: something?</div></div>'
        self.assertFalse(has_search_content(html))

    def test_a_full_page_can_have_a_standalone_no_results_notice(self):
        html = ('<html><head><title>Google Scholar</title></head><body>'
                '<nav>My library</nav><div id="gs_res_ccl">No results</div>'
                '</body></html>')
        self.assertTrue(has_search_content(html))
        self.assertFalse(response_needs_browser(URL, URL, html))


class NoCaseLawTests(unittest.TestCase):
    # What Scholar lists for a case-law search in an interface language it
    # offers no case law in: books and articles, not cases.
    BOOKS = """<div class="gs_r gs_or gs_scl"><h3 class="gs_rt">
<a href="https://books.google.com/books?id=1">A history of Pennsylvania</a>
</h3></div>"""

    def test_a_case_law_search_listing_no_case(self):
        self.assertTrue(lists_no_cases(URL, self.BOOKS))
        self.assertTrue(lists_no_cases(
            "https://scholar.google.com/scholar?q=x&as_sdt=4,60", self.BOOKS))
        # A good page all the same: no CAPTCHA for a browser to put up.
        self.assertFalse(response_needs_browser(URL, URL, self.BOOKS))

    def test_a_page_with_a_case_on_it(self):
        self.assertFalse(lists_no_cases(URL, self.BOOKS + RESULTS))

    def test_scholars_word_that_nothing_matched_is_an_answer(self):
        html = ('<div id="gs_res_ccl">Your search - x - did not match any '
                'articles.</div>')
        self.assertFalse(lists_no_cases(URL, html))

    # Trimmed from Scholar's page for "132 F.3d 950" (2026-12-08): a search of
    # case law, so marked in its menus, whose one row is a copy elsewhere of
    # an opinion quoting the citation — no case Scholar holds.
    SIDEBAR = ('<div id="gs_bdy_sb"><div id="gs_bdy_sb_in">'
               '<ul class="gs_bdy_sb_sec">'
               '<li class="gs_ind gs_bdy_sb_sel"><a href="/scholar?as_sdt=6,33'
               '&amp;q=%22132+F.3d+950%22&amp;hl=en">Case law</a></li>'
               '<li class="gs_ind"><a href="/scholar?as_sdt=3,33&amp;q=x'
               '&amp;hl=en">Federal courts</a></li></ul></div></div>')
    TYPE_MENU = ('<div id="gs_res_ab_tmn-d"><a href="/scholar?as_sdt=6,33'
                 '&amp;q=x&amp;hl=en" class="gs_md_li gs_res_ab_sel" '
                 'aria-checked="true">Case law</a><a href="/scholar?'
                 'as_sdt=3,33&amp;q=x" class="gs_md_li">Federal courts</a>'
                 '</div>')
    DRAWER = ('<div class="gs_hdr_drw_sec"><a href="/scholar?as_sdt=0,33'
              '&amp;q=x&amp;hl=en" class="gs_in_ib gs_md_li">Articles</a>'
              '<a href="/scholar?as_sdt=6,33&amp;q=x&amp;hl=en" '
              'class="gs_in_ib gs_md_li gs_sel">Case law</a></div>')
    MORRISON = ('<div id="gs_res_ccl"><div class="gs_r gs_or gs_scl">'
                '<h3 class="gs_rt"><a href="https://www.law.cornell.edu/'
                'supct/html/99-5.ZO.html">United States v. Morrison</a></h3>'
                '<div class="gs_a">Supreme Court, 2000 - law.cornell.edu'
                '</div></div></div>')

    def test_a_page_scholar_marks_as_case_law_is_its_answer(self):
        for menu in (self.SIDEBAR, self.TYPE_MENU, self.DRAWER):
            with self.subTest(menu=menu[:40]):
                html = menu + self.MORRISON
                self.assertTrue(searched_case_law(html))
                self.assertFalse(lists_no_cases(URL, html))
                self.assertFalse(response_needs_browser(URL, URL, html))

    def test_a_page_marked_as_articles_still_lists_no_case(self):
        articles = ('<div class="gs_hdr_drw_sec"><a href="/scholar?'
                    'as_sdt=0,5&amp;q=x" class="gs_md_li gs_sel">Artikel</a>'
                    '</div><div id="gs_bdy_sb"><ul class="gs_bdy_sb_sec">'
                    '<li class="gs_bdy_sb_sel"><a href="/scholar?as_sdt=0,5'
                    '&amp;q=x">Beliebige Zeit</a></li></ul></div>')
        self.assertFalse(searched_case_law(articles + self.BOOKS))
        self.assertTrue(lists_no_cases(URL, articles + self.BOOKS))

    def test_only_the_kind_of_search_chosen_counts(self):
        # An unchosen case-law link, or a link elsewhere, says nothing.
        html = (self.SIDEBAR.replace(" gs_bdy_sb_sel", "")
                + '<a class="gs_sel" href="/scholar?as_sdt=6,33&amp;q=x">'
                'Case law</a>'
                + '<div class="gs_hdr_drw_sec"><a class="gs_sel" '
                'href="/scholar_settings?as_sdt=6,33">Settings</a></div>')
        self.assertFalse(searched_case_law(html))
        self.assertTrue(lists_no_cases(URL, html + self.MORRISON))

    def test_only_a_case_law_search_is_judged(self):
        for url in ("https://scholar.google.com/scholar?q=x&as_sdt=0,5",
                    "https://scholar.google.com/scholar?q=x",
                    "https://scholar.google.com/scholar?cites=1&as_sdt=2006",
                    OPINION_URL):
            with self.subTest(url=url):
                self.assertFalse(lists_no_cases(url, self.BOOKS))


class ChallengeTests(unittest.TestCase):
    def test_known_challenge_variants(self):
        for html in ("<p>Your network may be sending automated queries.</p>",
                     "<p>Our systems have detected UNUSUAL TRAFFIC.</p>",
                     "<p>Show you're not a robot.</p>",
                     "<p>Verify you are human.</p>",
                     "<div CLASS='G-RECAPTCHA'></div>",
                     "<form ID='ReCaptcha'></form>",
                     "<form id=captcha-form></form>",
                     "<iframe src='https://www.google.com/recaptcha/api2/anchor'></iframe>",
                     "<script src='https://www.google.com/recaptcha/api.js'></script>"):
            with self.subTest(html=html):
                self.assertTrue(is_challenge(URL, html))
                self.assertTrue(response_needs_browser(URL, URL, html))

    def test_redirect_to_sorry_is_a_challenge_even_with_empty_html(self):
        self.assertTrue(is_challenge("https://www.google.com/SORRY/index", ""))
        self.assertTrue(response_needs_browser(URL, "https://www.google.com/sorry/index", ""))

    def test_sorry_link_in_a_query_does_not_make_a_real_result_a_challenge(self):
        url = URL + "&ref=https://www.google.com/sorry/index"
        self.assertFalse(is_challenge(url, RESULTS))

    def test_opinion_quotes_of_challenge_phrases_are_not_challenges(self):
        html = '<div id="gs_opinion"><p>The warning said "unusual traffic" '
        html += 'and "automated queries", and asked if the user was "not a robot".</p></div>'
        self.assertFalse(is_challenge(OPINION_URL, html))
        self.assertFalse(response_needs_browser(OPINION_URL, OPINION_URL, html))

    def test_search_snippets_can_quote_challenge_phrases(self):
        html = RESULTS.replace('A case result.', 'The message said "automated queries".')
        self.assertFalse(is_challenge(URL, html))
        self.assertFalse(response_needs_browser(URL, URL, html))

    def test_an_empty_query_can_contain_challenge_words(self):
        html = '<div id="gs_res_ccl">Your search - "not a robot" - did not match any articles.</div>'
        self.assertFalse(is_challenge(URL, html))
        self.assertFalse(response_needs_browser(URL, URL, html))

    def test_actual_captcha_widget_wins_over_stale_results(self):
        self.assertTrue(is_challenge(URL, RESULTS + '<div class="g-recaptcha"></div>'))


class ResponseTests(unittest.TestCase):
    def test_search_url_is_the_exact_scholar_search_endpoint(self):
        self.assertTrue(is_search_url(URL))
        self.assertTrue(is_search_url('https://scholar.google.com/scholar?cites=123'))
        self.assertTrue(is_search_url('https://scholar.google.com/scholar?cluster=123'))
        for url in (OPINION_URL, 'https://scholar.google.com/',
                    'https://scholar.google.com.evil.example/scholar',
                    'https://www.google.com/sorry/index', 'not a URL'):
            self.assertFalse(is_search_url(url))

    def test_successful_search_redirected_to_a_consent_page_needs_browser(self):
        self.assertTrue(response_needs_browser(URL, 'https://consent.google.com/m',
                                              '<h1>Before you continue to Google</h1>'))

    def test_refusal_statuses_need_browser_even_if_body_looks_like_results(self):
        for status in (403, 429):
            self.assertTrue(response_needs_browser(URL, URL, RESULTS, status))

    def test_server_errors_keep_their_existing_retry_path(self):
        for status in (404, 500, 502, 503):
            self.assertFalse(response_needs_browser(URL, URL, '<h1>Temporary error</h1>', status))

    def test_non_search_pages_do_not_need_a_results_container(self):
        self.assertFalse(response_needs_browser(OPINION_URL, OPINION_URL, '<h1>Opinion</h1>'))
        self.assertFalse(response_needs_browser('https://scholar.google.com/',
                                              'https://scholar.google.com/', '<h1>Google Scholar</h1>'))


if __name__ == '__main__':
    unittest.main()
