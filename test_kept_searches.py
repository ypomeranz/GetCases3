"""What the two sites said of the cases around one, kept for a week, as the
desktop's panels show it."""

import json
import tempfile
import time
import unittest
import zlib
from pathlib import Path
from unittest import mock

import kept_files
from citing_view import CitingView
from google_scholar import CitingPage, CitingResult
from panel_fakes import FakePanel, Now, app_with_token, window_around
from panel_views import OpenCase, RelatedCasesView
from scholar_numbers import ScholarNumbers


class _KeptCase(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        for patcher in (
                mock.patch.object(kept_files, "FOLDER", self.folder),
                mock.patch("panel_views.threading.Thread", Now),
                mock.patch("citing_view.threading.Thread", Now),
                mock.patch("citing_warnings.threading.Thread", Now),
                mock.patch("builtins.print")):
            patcher.start()
            self.addCleanup(patcher.stop)

    def days_on(self, days):
        for path in (self.folder / "citing").iterdir():
            said = json.loads(zlib.decompress(path.read_bytes()))
            said["kept_at"] -= days * 86400
            path.write_bytes(zlib.compress(json.dumps(said).encode()))


class CitingListTests(_KeptCase):
    CASE = OpenCase(
        name="Roe v. Wade", cite="410 U.S. 113", year="1973",
        header_cites=["410 U.S. 113"], is_scotus=True,
        scholar_url="https://scholar.google.com/scholar_case?case=42")

    def setUp(self):
        super().setUp()
        self.scholar = mock.Mock(numbers=None)
        self.scholar.citing_page.side_effect = lambda *_a, **_k: CitingPage(
            [CitingResult("Doe v. Bolton", source="410 US 179 - 1973",
                          passage=[("Roe", True)])], total=1)

    def opened(self):
        """The case is opened, and its panel set to the citing cases."""
        app = app_with_token("")
        app.opinions.get.return_value = None
        view = CitingView(mock.MagicMock(), window_around(self.CASE, app=app),
                          scholar=lambda: self.scholar)
        with mock.patch.object(view, "_render"):
            view._load(0)
        return view

    def test_it_is_not_asked_for_again_within_the_week(self):
        first = self.opened()._page
        asked = self.scholar.citing_page.call_count
        self.assertGreater(asked, 1)            # the list and the warnings
        self.days_on(2)
        view = self.opened()
        self.assertEqual([c.title for c in view._page.cases],
                         [c.title for c in first.cases])
        self.assertEqual(self.scholar.citing_page.call_count, asked)
        then = time.localtime(time.time() - 2 * 86400)
        self.assertEqual(view._kept.day(),
                         f"{time.strftime('%B', then)} {then.tm_mday}")
        self.days_on(6)
        self.opened()
        self.assertEqual(self.scholar.citing_page.call_count, 2 * asked)

    def test_it_can_be_asked_for_anew(self):
        self.opened()
        asked = self.scholar.citing_page.call_count
        self.days_on(2)
        view = self.opened()
        with mock.patch.object(view, "_render"):
            view._look_again()
        self.assertEqual(self.scholar.citing_page.call_count, 2 * asked)
        self.assertEqual(view._kept.day(), "")

    def test_the_panel_says_what_day_it_is_of(self):
        self.opened()
        self.days_on(2)
        view = self.opened()
        view._panel.reset_mock()
        view._render()
        written = "".join(str(call.args[1]) for call in
                          view._panel.begin().insert.call_args_list)
        self.assertIn("As it was on ", written)
        self.assertIn(mock.call("Look again", view._look_again),
                      view._panel.link.call_args_list)


class RelatedCasesTests(_KeptCase):
    def setUp(self):
        super().setUp()
        self.client = mock.Mock()
        self.client.search.return_value = {"results": [{
            "caseName": "Smith v. Jones", "court_id": "scotus",
            "dateFiled": "1973-01-01", "cluster_id": 5,
            "citation": ["410 U.S. 1"]}]}
        self.client.list_dockets.return_value = {"results": []}

    def shown(self):
        app = app_with_token()
        app.get_client.return_value = self.client
        case = OpenCase(name="Smith v. Jones", cite="450 F.2d 100",
                        year="1971", header_cites=["450 F.2d 100"],
                        item={"court_id": "ca9", "dateFiled": "1971-03-02"})
        panel = FakePanel()
        view = panel.view = RelatedCasesView(
            panel, window_around(case, app=app), mock.Mock())
        view.show()
        return view, panel

    def test_they_are_not_looked_for_again_within_the_week(self):
        _view, panel = self.shown()
        first, asked = panel.lines, self.client.search.call_count
        self.assertIn("Smith v. Jones", [line[1] for line in first])
        self.assertGreater(asked, 0)
        self.shown()
        self.assertEqual(self.client.search.call_count, asked)
        self.days_on(2)             # but that there were none, a day
        self.shown()
        view, panel = self.shown()
        self.assertEqual(self.client.search.call_count, asked)
        self.assertEqual(panel.lines[-1][1], "Look again")
        panel.lines[-1][2]()
        self.assertEqual(self.client.search.call_count, 2 * asked)
        self.assertNotIn("Look again", [line[1] for line in panel.lines])


class SavedOpinionsTests(_KeptCase):
    def test_the_cases_they_link_to_are_learned_once(self):
        numbers = ScholarNumbers()
        self.addCleanup(numbers.close)
        saved = self.folder / "opinions.jsonl"
        page = ('<a href="/scholar_case?case=7&amp;q=x"><i>Roe</i> v. Wade, '
                '410 U. S. 113 (1973)</a>')
        saved.write_text(json.dumps({"html": page}) + "\nspoiled\n[]\n")
        numbers.learn_saved(saved)
        self.assertEqual(numbers.ids("Roe v. Wade", ["410 U.S. 113"]), ["7"])
        numbers.forget("https://scholar.google.com/scholar_case?case=7")
        numbers.learn_saved(saved)
        self.assertEqual(numbers.bearing("410 U.S. 113"), [])


if __name__ == "__main__":
    unittest.main()
