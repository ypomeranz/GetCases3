"""The card saying that Google is blocking this network from Google Scholar:
it comes up once, counts down, ends the wait when asked, and goes when Scholar
answers.  And the ways back to it, once put away."""

import time
import tkinter as tk
import unittest
from unittest import mock

import app_tray
import main_menu
import scholar_notice
from google_scholar import NetworkBlock


def setUpModule():
    global ROOT
    try:
        ROOT = tk.Tk()
    except tk.TclError as exc:
        raise unittest.SkipTest(str(exc))
    ROOT.withdraw()


def tearDownModule():
    ROOT.destroy()


class MessageTests(unittest.TestCase):
    def test_before_and_during_the_wait(self):
        self.assertIn("for an hour",
                      scholar_notice.message(NetworkBlock(0.0), 0))
        now = time.time()
        said = scholar_notice.message(NetworkBlock(now + 90), now)
        self.assertIn(f"in 2 minutes, at {NetworkBlock(now + 90).clock}", said)
        self.assertIn("in 1 minute,",
                      scholar_notice.message(NetworkBlock(now + 5), now))

    def test_the_wait_over(self):
        self.assertEqual(scholar_notice.message(NetworkBlock(0.0, True), 0),
                         scholar_notice.ASKED_NEXT)


class CardTests(unittest.TestCase):
    def setUp(self):
        self.app = mock.Mock(root=ROOT)
        self.app.scholar.block.return_value = NetworkBlock(time.time() + 3000)
        self.notice = scholar_notice.ScholarNotice(self.app)
        self.addCleanup(self.notice.put_away)

    def text(self):
        return self.notice._text.cget("text")

    def test_it_comes_up_once_in_the_corner_with_no_title_bar(self):
        self.notice.show()
        card = self.notice._card
        self.notice.show()
        self.assertIs(self.notice._card, card)
        self.assertTrue(card.overrideredirect())
        self.assertIn("in 50 minutes", self.text())
        self.assertTrue(self.notice._again.winfo_manager())

    def test_no_button_while_scholar_is_still_asked(self):
        self.app.scholar.block.return_value = NetworkBlock(0.0)
        self.notice.show()
        self.assertFalse(self.notice._again.winfo_manager())
        self.app.scholar.block.return_value = NetworkBlock(time.time() + 3000)
        self.notice._look()
        self.assertTrue(self.notice._again.winfo_manager())

    def test_nothing_to_say_when_nothing_is_blocked(self):
        self.app.scholar.block.return_value = None
        self.notice.show()
        self.assertIsNone(self.notice._card)

    def test_it_goes_when_scholar_answers(self):
        self.notice.show()
        self.app.scholar.block.return_value = None
        self.notice._look()
        self.assertIsNone(self.notice._card)

    def test_the_reader_ends_the_wait(self):
        self.notice.show()
        self.app.scholar.try_again.side_effect = lambda: setattr(
            self.app.scholar.block, "return_value", None)
        self.notice._again.invoke()
        self.app.scholar.try_again.assert_called_once_with()
        self.assertEqual(self.text(), scholar_notice.ASKED_NEXT)
        self.notice._look_at(self.notice._card)     # stays to say so
        card = self.notice._card
        self.assertTrue(card.winfo_exists())
        # Blocked again at once, it has something new to say.
        self.app.scholar.block.return_value = NetworkBlock(0.0)
        self.notice.show()
        self.assertIsNot(self.notice._card, card)
        self.assertIn("for an hour", self.text())


class WaysBackTests(unittest.TestCase):
    def test_settings_offers_it_while_blocked(self):
        app = mock.Mock(root=ROOT)
        menu = tk.Menu(app.root, tearoff=0)
        self.addCleanup(menu.destroy)
        main_menu._fill_settings(app, menu)
        for block, state in ((NetworkBlock(0.0), "normal"), (None, "disabled")):
            app.scholar.block.return_value = block
            app.root.tk.call(menu.cget("postcommand"))
            self.assertEqual(menu.entrycget(main_menu._BLOCKED, "state"),
                             state)
        app.scholar.block.return_value = NetworkBlock(0.0)
        app.root.tk.call(menu.cget("postcommand"))
        menu.invoke(menu.index(main_menu._BLOCKED))
        app.scholar_notice.show.assert_called_once_with()

    def test_so_does_the_taskbar_icon(self):
        app = mock.Mock()
        tray = app_tray.AppTray(app)

        def labels():
            return [getattr(i, "label", "") for i in tray._menu()]

        app.scholar.block.return_value = None
        self.assertNotIn("Google Scholar Blocked…", labels())
        app.scholar.block.return_value = NetworkBlock(0.0)
        self.assertIn("Google Scholar Blocked…", labels())
        tray._answer("scholar", 0.0)
        app.scholar_notice.show.assert_called_once_with()


if __name__ == "__main__":
    unittest.main()
