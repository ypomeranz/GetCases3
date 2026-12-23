"""The CourtListener client's requests: each asked once, and none past the
account's allowance."""

import json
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
        self.assertEqual(self.client.limit_notice(),
                         "CourtListener limit reached; try in 30 minutes")
        self.now += 1801
        self.assertEqual(self.client.limit_notice(), "")
        self.get.return_value = _answer({"id": 7})
        self.assertEqual(self.client.get_cluster(7), {"id": 7})

    def test_an_error_is_not_kept(self):
        self.get.return_value = _answer({"detail": "no"}, status=404)
        for _ in range(2):
            with self.assertRaises(courtlistener.CourtListenerError):
                self.client.get_cluster(7)
        self.assertEqual(self.get.call_count, 2)


if __name__ == "__main__":
    unittest.main()
