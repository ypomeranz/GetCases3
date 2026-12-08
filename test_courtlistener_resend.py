"""A CourtListener API request left unanswered is sent again (courtlistener.py).

CourtListener's server answers most requests in under a second and some only
after 9–70 s; a copy sent a few seconds in is nearly always answered at once.
The first request is not given up, and whichever is answered first is taken.
A search is not sent again: it is slow because it is being worked out.
"""

import threading
import time
import unittest
from unittest.mock import patch

import requests
from requests.adapters import HTTPAdapter

import courtlistener
from courtlistener import (BASE_URL, CourtListenerClient, _ResendWhenSlowAdapter,
                           api_session)


class _Answer(requests.Response):
    def __init__(self, text: str) -> None:
        super().__init__()
        self.status_code = 200
        self._content = text.encode()
        self.closed_ = threading.Event()

    def close(self) -> None:
        self.closed_.set()


class _Server:
    """Stands in for HTTPAdapter.send: each copy sent of a request waits its
    own time, then is answered (a string) or fails (an exception)."""

    def __init__(self, *plan) -> None:
        self.plan = list(plan)
        self.sent = 0
        self.answers: list = []
        self._lock = threading.Lock()

    def __call__(self, adapter, request, **kwargs):
        with self._lock:
            delay, outcome = self.plan[self.sent]
            self.sent += 1
        time.sleep(delay)
        if isinstance(outcome, BaseException):
            raise outcome
        answer = _Answer(outcome)
        with self._lock:
            self.answers.append(answer)
        return answer


def _request(method="GET", path="clusters/2235/?fields=id"):
    return requests.Request(method, BASE_URL + path,
                            data={"text": "1 U.S. 1"} if method == "POST"
                            else None).prepare()


class ResendWhenSlowTests(unittest.TestCase):
    def setUp(self) -> None:
        self.adapter = _ResendWhenSlowAdapter()
        self.adapter.resend_after = (0.1, 0.3)
        quiet = patch("builtins.print")
        quiet.start()
        self.addCleanup(quiet.stop)

    def send(self, server, request=None):
        # A function, so that it is bound like the method it stands for.
        def send(adapter, request, **kwargs):
            return server(adapter, request, **kwargs)

        with patch.object(HTTPAdapter, "send", send):
            t = time.monotonic()
            resp = self.adapter.send(request or _request(), timeout=30)
            return resp, time.monotonic() - t

    def test_a_slow_request_is_asked_again(self):
        server = _Server((1.0, "slow"), (0.0, "copy"))
        resp, took = self.send(server)
        self.assertEqual(resp.text, "copy")
        self.assertLess(took, 0.6)
        # The first, answered late, is closed, not left holding a connection.
        server_first = None
        deadline = time.monotonic() + 3
        while server_first is None and time.monotonic() < deadline:
            server_first = next((a for a in server.answers if a.text == "slow"),
                                None)
            time.sleep(0.02)
        self.assertIsNotNone(server_first)
        self.assertTrue(server_first.closed_.wait(2))

    def test_a_prompt_answer_is_asked_once(self):
        server = _Server((0.0, "answer"))
        resp, took = self.send(server)
        self.assertEqual(resp.text, "answer")
        time.sleep(0.4)
        self.assertEqual(server.sent, 1)

    def test_the_first_request_is_not_given_up(self):
        # Answered after its copy was sent, but before the copy's answer.
        server = _Server((0.2, "first"), (1.0, "copy"))
        resp, _ = self.send(server)
        self.assertEqual(resp.text, "first")
        self.assertEqual(server.sent, 2)

    def test_a_connection_failure_fails_at_once(self):
        server = _Server((0.0, requests.ConnectionError("offline")))
        with self.assertRaises(requests.ConnectionError):
            _, took = self.send(server)
        self.assertEqual(server.sent, 1)

    def test_a_time_out_waits_for_the_copy_in_flight(self):
        server = _Server((0.25, requests.ReadTimeout("first")), (0.3, "copy"))
        resp, _ = self.send(server)
        self.assertEqual(resp.text, "copy")

    def test_every_copy_failing_raises_the_first_failure(self):
        server = _Server((0.25, requests.ReadTimeout("one")),
                         (0.3, requests.ReadTimeout("two")),
                         (0.2, requests.ConnectionError("three")))
        with self.assertRaises(requests.ReadTimeout) as ctx:
            self.send(server)
        self.assertIn("one", str(ctx.exception))
        self.assertEqual(server.sent, 3)

    def test_only_a_request_that_changes_nothing_is_sent_again(self):
        # Nor a search: slow because it is being worked out, a copy is no
        # sooner answered.
        for method, path in (("POST", "alerts/"), ("HEAD", ""),
                             ("DELETE", "alerts/1/"),
                             ("GET", "search/?q=Palsgraf&type=o")):
            with self.subTest(method=method):
                server = _Server((0.4, "answer"), (0.0, "copy"))
                resp, _ = self.send(server, _request(method, path))
                self.assertEqual(resp.text, "answer")
                self.assertEqual(server.sent, 1)
        # A citation lookup is a POST only for the length of its text.
        server = _Server((1.0, "slow"), (0.0, "copy"))
        resp, _ = self.send(server, _request("POST", "citation-lookup/"))
        self.assertEqual(resp.text, "copy")


class SessionsTests(unittest.TestCase):
    def test_api_requests_are_sent_again_and_downloads_not(self):
        for session in (CourtListenerClient("token")._session, api_session()):
            with self.subTest(session=session):
                for url in (BASE_URL + "search/",
                            "https://courtlistener.com/api/rest/v4/clusters/1/"):
                    self.assertIsInstance(session.get_adapter(url),
                                          _ResendWhenSlowAdapter)
                for url in ("https://storage.courtlistener.com/pdf/x.pdf",
                            "https://www.courtlistener.com/opinion/1/x/",
                            "https://static.case.law/a/1/cases/0001-01.json"):
                    self.assertNotIsInstance(session.get_adapter(url),
                                             _ResendWhenSlowAdapter)

    def test_the_lookups_without_a_session_make_one_that_resends(self):
        made = []
        real = courtlistener.api_session

        def spy():
            s = real()
            made.append(s)
            return s

        with patch.object(courtlistener, "api_session", spy), \
                patch.object(requests.Session, "get",
                             side_effect=requests.ConnectionError("offline")):
            for find in (lambda: courtlistener.find_recap_docket(
                             "1:08-cv-01034", "nysd"),
                         lambda: courtlistener.find_fedcas_case(
                             "1,234", "Coryell")):
                try:
                    find()
                except Exception:
                    pass
        self.assertTrue(made)
        self.assertTrue(all(
            isinstance(s.get_adapter(BASE_URL), _ResendWhenSlowAdapter)
            for s in made))


if __name__ == "__main__":
    unittest.main()
