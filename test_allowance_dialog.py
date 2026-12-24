"""The CourtListener Allowance dialog (allowance_dialog)."""

import datetime as dt
import tkinter as tk
import unittest
from unittest import mock

import allowance_dialog
import settings_dialogs
from courtlistener import CourtListenerError

HERE = dt.timezone(dt.timedelta(hours=-5))
NOW = dt.datetime(2026, 12, 24, 9, 30, tzinfo=HERE)


def _row(scope="user", used=8, limit=125, window=86400, **more):
    return {"scope": scope, "rate": f"{limit}/x", "used": used,
            "limit": limit, "window_seconds": window, "reset_at": None,
            "blocked": False, **more}


USAGE = {"current_usage": [
    _row("api_usage", 1, 10, 60),
    _row(used=100, reset_at="2026-12-25T14:08:23.679401+00:00"),
    _row(used=5, limit=5000, window=3600,
         reset_at="2026-12-24T15:08:23Z"),
    _row("citations", 0, 60, 60), _row("fetch", 0, 30, 60)],
    "historical_usage": {"2026-12-23": 2018, "2026-12-24": 8, "total": 2026},
    "membership": None}


class WordingTests(unittest.TestCase):
    def test_the_limits_the_app_comes_up_against(self):
        self.assertEqual(
            [limit.text for limit in allowance_dialog.limits(USAGE, NOW)],
            ["Requests: 100 of 125 a day — starts over at Dec 25, 9:08 AM",
             "Requests: 5 of 5,000 an hour — starts over at 10:08 AM",
             "Citation lookups: 0 of 60 a minute"])

    def test_how_full(self):
        for row, full in ((_row(used=25, limit=100), 0.25),
                          (_row(used=130), 1.0), (_row(limit=0), 0.0),
                          (_row(blocked=True), 1.0)):
            limit, = allowance_dialog.limits({"current_usage": [row]}, NOW)
            self.assertEqual(limit.full, full)
        self.assertIn("not allowed", limit.text)

    def test_a_window_of_another_length_is_said_as_it_is_sent(self):
        limit, = allowance_dialog.limits(
            {"current_usage": [_row(window=5, limit=2)]}, NOW)
        self.assertEqual(limit.text, "Requests: 8 used, limit 2/x")

    def test_the_last_days(self):
        self.assertEqual(allowance_dialog.days(USAGE),
                         [("Thu, Dec 24", 8), ("Wed, Dec 23", 2018)])
        self.assertEqual(allowance_dialog.days({}), [])


class DialogTests(unittest.TestCase):
    def setUp(self):
        try:
            self.root = tk.Tk()
        except tk.TclError as exc:  # pragma: no cover - no display
            self.skipTest(f"no display: {exc}")
        self.root.withdraw()
        self.addCleanup(self.root.destroy)
        self.app = mock.Mock(root=self.root)
        self.app.post_root.side_effect = lambda fn, *args: fn(*args)
        for what, new in (
                ("allowance_dialog.threading.Thread", lambda target, daemon:
                 mock.Mock(start=target)),
                ("allowance_dialog.CourtListenerClient", mock.Mock())):
            patcher = mock.patch(what, new)
            patcher.start()
            self.addCleanup(patcher.stop)
        self.usage = allowance_dialog.CourtListenerClient.return_value \
            .api_usage

    def said(self):
        def words(widget):
            for child in widget.winfo_children():
                try:
                    yield str(child.cget("text"))
                except (tk.TclError, ValueError, AttributeError):
                    pass
                yield from words(child)
        dialog, = [each for each in self.root.winfo_children()
                   if isinstance(each, tk.Toplevel)]
        return " | ".join(words(dialog))

    def test_what_is_used_is_shown(self):
        self.usage.return_value = USAGE
        allowance_dialog.show(self.app)
        for words in ("Requests: 100 of 125 a day", "Thu, Dec 24", "2,018"):
            self.assertIn(words, self.said())

    def test_what_goes_wrong_is_said(self):
        self.usage.side_effect = CourtListenerError(401, "no")
        self.assertEqual(allowance_dialog._asked("t"), (
            None, "CourtListener rejected the API token."))
        self.usage.side_effect = OSError("down")
        with mock.patch("builtins.print"):
            self.assertEqual(allowance_dialog._asked("t"),
                             (None, "Couldn't reach CourtListener."))
            allowance_dialog.show(self.app)

    def test_without_a_token_one_is_asked_for(self):
        self.app._token_var.get.return_value = " "
        with mock.patch.object(settings_dialogs, "edit_token") as asked:
            allowance_dialog.show(self.app)
        asked.assert_called_once_with(self.app)


if __name__ == "__main__":
    unittest.main()
