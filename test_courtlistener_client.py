"""The CourtListener client's requests: each asked once, and none past the
account's allowance."""

import json
import threading
import unittest
from types import SimpleNamespace
from unittest import mock

import courtlistener
from courtlistener import CourtListenerClient, RateLimitedError


def _answer(body=None, status=200, **headers):
    return SimpleNamespace(
        status_code=status, ok=status < 400, headers=headers,
        text=json.dumps(body if body is not None else {}),
        json=lambda: body if body is not None else {})


class ClientTests(unittest.TestCase):

    def setUp(self):
        self.client = CourtListenerClient("token")
        self.get = mock.Mock(return_value=_answer({"id": 1, "citations": []}))
        self.client._session = SimpleNamespace(get=self.get, post=self.get)
        self.now = 1000.0
        self.slept = []
        clock = mock.patch.multiple(
            courtlistener.time, monotonic=lambda: self.now,
            sleep=self._sleep)
        clock.start()
        self.addCleanup(clock.stop)

    def _sleep(self, seconds):
        self.slept.append(seconds)
        self.now += seconds

    def test_the_same_question_is_asked_once(self):
        first = self.client.get_cluster(7, fields="citations")
        first["citations"].append("changed by its caller")
        self.assertEqual(self.client.get_cluster(7, fields="citations"),
                         {"id": 1, "citations": []})
        self.assertEqual(self.get.call_count, 1)

    def test_other_fields_are_another_question(self):
        self.client.get_cluster(7, fields="citations")
        self.client.get_cluster(7, fields="docket")
        self.assertEqual(self.get.call_count, 2)

    def test_the_parts_of_a_case_are_one_question(self):
        self.get.return_value = _answer({
            "id": 7, "citations": [], "docket": "d", "sub_opinions": []})
        for fields in ("citations", "docket,citations", "sub_opinions"):
            self.assertEqual(
                self.client.get_cluster(7, fields=fields)["docket"], "d")
        self.get.assert_called_once()

    def test_so_are_a_docket_s(self):
        self.get.return_value = _answer({
            "court_id": "ca9", "docket_number": "71-1"})
        self.client.get_docket(9, fields="docket_number,court_id")
        self.client._get_url(courtlistener.BASE_URL + "dockets/9/",
                             {"fields": "court_id"})
        self.get.assert_called_once()
        self.client.get_docket(9, fields="date_terminated")
        self.assertEqual(self.get.call_count, 2)

    def test_where_the_files_are_comes_with_the_text(self):
        self.get.return_value = _answer({"next": None, "results": [
            {"type": "020lead", "local_path": "a.pdf"}]})
        files = "ordering_key,type,download_url,local_path"
        self.client.cluster_opinions(7, files)      # by itself, only them
        self.assertEqual(self.get.call_args.kwargs["params"]["fields"], files)
        self.client.cluster_opinions(8, courtlistener.OPINION_TEXT_FIELDS)
        found = self.client.cluster_opinions(8, files)
        self.assertEqual(found[0]["local_path"], "a.pdf")
        self.assertEqual(self.get.call_count, 2)

    def test_two_who_ask_at_once_are_answered_together(self):
        asked, answer = threading.Event(), threading.Event()

        def get(*_args, **_kwargs):
            asked.set()
            answer.wait(5)
            return _answer({"id": 7})

        self.client._session.get = mock.Mock(side_effect=get)
        found = []
        threads = [threading.Thread(
            target=lambda: found.append(self.client.get_cluster(7)))
            for _ in range(3)]
        for thread in threads:
            thread.start()
        asked.wait(5)
        answer.set()
        for thread in threads:
            thread.join(5)
        self.assertEqual(found, [{"id": 7}] * 3)
        self.client._session.get.assert_called_once()
        self.assertEqual(self.client._asking._locks, {})

    def test_an_answer_is_not_kept_for_good(self):
        self.client.get_cluster(7)
        self.now += courtlistener._CACHE_FOR_S + 1
        self.client.get_cluster(7)
        self.assertEqual(self.get.call_count, 2)

    def test_a_short_limit_is_waited_out(self):
        self.get.side_effect = [_answer(status=429, **{"Retry-After": "2"}),
                                _answer({"id": 7})]
        self.assertEqual(self.client.get_cluster(7), {"id": 7})
        self.assertEqual(self.slept, [2.0])

    def test_a_long_one_is_said_and_nothing_more_is_sent(self):
        self.get.return_value = _answer(status=429,
                                        **{"Retry-After": "1800"})
        with self.assertRaisesRegex(RateLimitedError, "in 30 minutes"):
            self.client.get_cluster(7)
        with self.assertRaises(RateLimitedError):
            self.client.search("Roe v. Wade")
        self.assertEqual(self.get.call_count, 1)
        self.assertEqual(self.slept, [])
        self.assertEqual(self.client.notice(),
                         "CourtListener limit reached; try in 30 minutes")
        self.now += 1801
        self.assertEqual(self.client.notice(), "")
        self.get.return_value = _answer({"id": 7})
        self.assertEqual(self.client.get_cluster(7), {"id": 7})

    def test_a_request_that_fails_is_told_of_until_one_succeeds(self):
        for failure, notice in (
                (courtlistener.requests.ConnectionError("reset"),
                 "CourtListener did not answer"),
                ([_answer({"detail": "x"}, status=502)],
                 "CourtListener did not answer"),
                ([_answer({"detail": "x"}, status=401)],
                 "CourtListener refused the API token")):
            with self.subTest(notice=notice):
                self.get.side_effect = failure
                with self.assertRaises(Exception):
                    self.client.get_cluster(7)
                self.assertEqual(self.client.notice(), notice)
                self.get.side_effect = [_answer({"detail": "no"}, status=404),
                                        _answer({"id": 7})]
                with self.assertRaises(
                        courtlistener.CourtListenerError):
                    self.client.get_cluster(8)      # no such case: no trouble
                self.assertEqual(self.client.notice(), "")

    def test_a_server_in_trouble_is_asked_once_more(self):
        self.get.side_effect = [_answer({}, status=502), _answer({"id": 7})]
        self.assertEqual(self.client.get_cluster(7), {"id": 7})
        self.assertEqual(self.slept, [1.0])
        self.assertEqual(self.client.notice(), "")

    def test_its_page_for_browsers_is_not_the_error_s_message(self):
        page = _answer({}, status=502)
        page.json = mock.Mock(side_effect=ValueError("no JSON"))
        page.text = "<!DOCTYPE html>" + "<svg/>" * 5000
        self.get.return_value = page
        with self.assertRaisesRegex(
                courtlistener.CourtListenerError,
                "^HTTP 502: CourtListener's server is not answering"):
            self.client.get_cluster(7)
        self.assertEqual(self.get.call_count, 2)

    def test_a_case_s_opinions_come_together_and_in_order(self):
        def opinion(ident, key, kind):
            return {"id": ident, "ordering_key": key, "type": kind}
        self.get.side_effect = [
            _answer({"next": "https://cl/page2", "results": [
                opinion(5, None, "040dissent"), opinion(4, 2, "040dissent"),
                opinion(3, None, "020lead")]}),
            _answer({"next": None, "results": [
                opinion(2, 1, "020lead"), opinion(1, None, "010combined"),
                opinion(0, None, "010combined")]})]
        found = self.client.cluster_opinions(7, "id,ordering_key,type")
        self.assertEqual([each["id"] for each in found], [2, 4, 1, 0, 3, 5])
        self.assertEqual(self.get.call_args_list[0].kwargs["params"],
                         {"cluster": 7, "fields": "id,ordering_key,type",
                          "page_size": 20})

    def test_the_longest_kept_together_have_a_limit(self):
        cache = courtlistener._AnswerCache()
        with mock.patch.object(courtlistener, "_CACHE_TOTAL_CHARS", 10):
            for key in "abc":
                cache.put((key,), "12345")
        self.assertEqual([cache.get((key,)) for key in "abc"],
                         [None, "12345", "12345"])

    def test_the_allowance_is_asked_while_it_is_used_up(self):
        self.get.return_value = _answer(status=429,
                                        **{"Retry-After": "1800"})
        with self.assertRaises(RateLimitedError):
            self.client.get_cluster(7)
        self.get.return_value = _answer({"current_usage": []})
        for _ in range(2):
            self.assertEqual(self.client.api_usage(), {"current_usage": []})
        self.assertEqual(self.get.call_count, 3)

    def test_a_search_by_meaning_says_so(self):
        for semantic, sent in ((True, "true"), (False, None)):
            self.client.search("a dog bites", semantic=semantic)
            self.assertEqual(
                self.get.call_args.kwargs["params"].get("semantic"), sent)

    def test_an_error_is_not_kept(self):
        self.get.return_value = _answer({"detail": "no"}, status=404)
        for _ in range(2):
            with self.assertRaises(
                        courtlistener.CourtListenerError):
                self.client.get_cluster(7)
        self.assertEqual(self.get.call_count, 2)


if __name__ == "__main__":
    unittest.main()
