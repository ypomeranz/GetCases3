"""CourtListener's answers, kept from one session to the next."""

import json
import random
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import kept_answers
from courtlistener import CourtListenerClient
from kept_answers import KeptAnswers

API = "https://www.courtlistener.com/api/rest/v4/"
OLD = json.dumps({"date_filed": "1928-05-29", "citations": []})


class KeptAnswersTests(unittest.TestCase):

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "deep" / "answers.db"
        self.kept = self._opened()
        self.now = 1_800_000_000.0
        clock = mock.patch.object(kept_answers.time, "time",
                                  lambda: self.now)
        clock.start()
        self.addCleanup(clock.stop)

    def _opened(self):
        kept = KeptAnswers(self.path)
        self.addCleanup(kept.close)
        return kept

    def _kept_after(self, days, path, text):
        self.kept.put("GET", API + path, "{}", text)
        self.now += days * 86400
        return self._opened().get("GET", API + path, "{}") == text

    def test_an_old_case_s_for_a_month(self):
        self.assertTrue(self._kept_after(29, "clusters/7/", OLD))
        self.now += 2 * 86400
        self.assertIsNone(self.kept.get("GET", API + "clusters/7/", "{}"))

    def test_a_recent_or_undated_one_s_for_a_day(self):
        recent = OLD.replace("1928", str(kept_answers._dt.date.today().year))
        self.assertTrue(self._kept_after(0.9, "clusters/7/", recent))
        self.assertFalse(self._kept_after(1.1, "clusters/8/", recent))
        self.assertFalse(self._kept_after(1.1, "dockets/8/", '{"court_id": 1}'))

    def test_an_opinion_s_words_but_not_that_it_has_none(self):
        self.assertTrue(self._kept_after(20, "opinions/7/", "word " * 900))
        self.assertFalse(self._kept_after(20, "opinions/8/", '{"html": ""}'))

    def test_never_a_search(self):
        self.assertFalse(self._kept_after(0, "search/", OLD))
        self.assertFalse(self._kept_after(0, "clusters/", OLD))

    def test_a_citation_found_but_not_one_missed(self):
        found = json.dumps([{"status": 200, "clusters": [
            {"date_filed": "1928-05-29"}]}])
        missed = json.dumps([{"status": 404, "clusters": []}])
        self.assertTrue(self._kept_after(20, "citation-lookup/", found))
        self.assertFalse(self._kept_after(0, "citation-lookup/", missed))
        self.assertFalse(self._kept_after(0, "citation-lookup/", "<html>"))

    def test_what_was_asked_tells_answers_apart(self):
        self.kept.put("GET", API + "clusters/7/", "a", OLD)
        self.assertIsNone(self.kept.get("GET", API + "clusters/7/", "b"))

    def test_the_longest_unused_go_when_there_are_too_many(self):
        texts = {n: OLD + random.Random(n).randbytes(500).hex()
                 for n in range(1, 7)}
        with mock.patch.object(kept_answers, "_MOST_BYTES", 3000):
            for n, text in texts.items():
                self.now += 1
                self.kept.put("GET", f"{API}clusters/{n}/", "", text)
                self.kept.get("GET", f"{API}clusters/1/", "")
        held = [n for n in texts
                if self.kept.get("GET", f"{API}clusters/{n}/", "")]
        self.assertIn(1, held)
        self.assertIn(6, held)
        self.assertLess(len(held), 6)

    def test_a_file_that_cannot_be_read_keeps_nothing(self):
        self.path.parent.mkdir(parents=True)
        self.path.write_bytes(b"not a database" * 100)
        with mock.patch("builtins.print") as said:
            self.assertFalse(self._kept_after(0, "clusters/7/", OLD))
        self.assertTrue(said.called)

    def _client(self, get, token="secret-token"):
        client = CourtListenerClient(token, kept=self._opened())
        client._session = SimpleNamespace(get=get, post=get)
        return client

    def test_the_next_session_does_not_ask_again(self):
        get = mock.Mock(return_value=SimpleNamespace(
            status_code=200, ok=True, headers={}, text=OLD))
        for _session in range(2):
            self.assertEqual(self._client(get).get_cluster(7)["date_filed"],
                             "1928-05-29")
        get.assert_called_once()

    def test_the_token_is_not_kept(self):
        get = mock.Mock(return_value=SimpleNamespace(
            status_code=200, ok=True, headers={}, text=OLD))
        client = self._client(get)
        client.get_cluster(7)
        client._kept.close()
        for file in self.path.parent.iterdir():
            self.assertNotIn(b"secret-token", file.read_bytes())

    def test_a_case_found_by_its_citation_is_not_asked_for_by_number(self):
        """The lookup gives the whole of its record."""
        found = SimpleNamespace(
            status_code=200, ok=True, headers={}, text=json.dumps([{
                "status": 200, "clusters": [{
                    "id": 7, "date_filed": "1928-05-29", "case_name": "A v. B",
                    "sub_opinions": ["/opinions/9/"]}]}]))
        post, get = mock.Mock(return_value=found), mock.Mock()
        client = self._client(get)
        client._session.post = post
        client.lookup_citation("1 U.S. 1")
        for client in (client, self._client(get)):     # and the next session
            self.assertEqual(client.get_cluster(7, "sub_opinions"),
                             {"sub_opinions": ["/opinions/9/"]})
            self.assertEqual(client.get_cluster(7, "case_name,date_filed"),
                             {"case_name": "A v. B",
                              "date_filed": "1928-05-29"})
        get.assert_not_called()

    def test_what_the_lookup_left_out_is_asked_for(self):
        get = mock.Mock(return_value=SimpleNamespace(
            status_code=200, ok=True, headers={},
            text='{"headmatter": "<p>Argued</p>"}'))
        client = self._client(get)
        client._hold_clusters('[{"clusters": [{"id": 7, "case_name": "A"}]}]')
        self.assertEqual(client.get_cluster(7, "case_name,headmatter"),
                         {"headmatter": "<p>Argued</p>"})
        get.assert_called_once()

    def test_a_client_keeps_nothing_unless_told_to(self):
        self.assertIsNone(CourtListenerClient("t")._kept)


if __name__ == "__main__":
    unittest.main()
