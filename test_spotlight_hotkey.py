"""The spotlight hotkey: one press, one toggle — however busy the app is,
and however many copies of it are running.

The bug: pressing Ctrl+Space to put the spotlight away closed it for less
than a second, then it reopened by itself, over and over.  Two causes, both
on Windows especially: a second GetCases (one left running in the background)
toggling its own popup on every press, out of step with this one's (see
test_single_instance); and presses made while the app was still busy
carrying out the last one, each taken up later as a toggle of its own — the
second reopening what the first had just closed.
"""

import time
import tkinter as tk
import unittest
from unittest.mock import Mock, patch

import spotlight_hotkey
from app_tray import AppTray
from courtlistener_gui import CourtListenerGUI
from spotlight_hotkey import SpotlightHotkey, keys_pressed
from spotlight_window import SpotlightWindow


def app():
    win = object.__new__(CourtListenerGUI)
    win.root = Mock()
    win.spotlight = SpotlightWindow(win, has_scholar=False)
    win.tray = AppTray(win)
    win.browser_clicks = Mock()
    with patch.object(spotlight_hotkey, "load_saved_spotlight_hotkey",
                      return_value="<ctrl>+<space>"):
        win.hotkey = SpotlightHotkey(
            win.root, on_press=lambda at: win.spotlight.toggle(pressed_at=at),
            on_give_up=win._step_back_for_newer_instance)
    win.hotkey._listener = Mock()
    return win


class ListenerThreadTests(unittest.TestCase):
    def test_a_press_is_only_noted_down_on_the_listener_thread(self):
        # A Tk call from the listener thread waits for the Tk thread, and
        # while it waits Windows holds back every keystroke on the machine.
        win = app()
        win.hotkey._heard()
        win.root.after.assert_not_called()
        self.assertEqual(win.hotkey._presses.qsize(), 1)

    def test_once_a_newer_getcases_has_the_hotkey_presses_are_not_ours(self):
        win = app()
        win.hotkey.give_up()
        win.hotkey._heard()
        self.assertTrue(win.hotkey._presses.empty())


class TakingUpPressesTests(unittest.TestCase):
    def drain(self, win, *presses):
        for t in presses:
            win.hotkey._presses.put(t)
        with patch.object(win.spotlight, "toggle") as toggle:
            win.hotkey._look()
        return toggle

    def test_presses_that_came_in_together_are_one_request(self):
        win = app()
        now = time.monotonic()
        toggle = self.drain(win, now - 0.6, now - 0.1)
        toggle.assert_called_once_with(pressed_at=now - 0.6)

    def test_a_press_made_while_the_last_toggle_was_under_way_is_not_another(
            self):
        # The popup was still closing when the reader pressed again, seeing
        # it still up; taken as a toggle, that press reopened it.
        win = app()
        win.hotkey._carried_out = time.monotonic()
        toggle = self.drain(win, win.hotkey._carried_out - 0.2)
        toggle.assert_not_called()

    def test_a_press_after_the_toggle_is_done_counts(self):
        win = app()
        win.hotkey._carried_out = time.monotonic() - 1
        toggle = self.drain(win, time.monotonic())
        toggle.assert_called_once()
        self.assertGreater(win.hotkey._carried_out,
                           time.monotonic() - 1)

    def test_the_tk_thread_keeps_looking(self):
        win = app()
        self.drain(win)
        win.root.after.assert_called_once_with(40, win.hotkey._look)

    def test_closing_then_a_press_made_while_it_closed_leaves_it_closed(self):
        win = app()
        popup = Mock()
        win.spotlight.popup = popup
        pressed = time.monotonic()
        win.hotkey._presses.put(pressed)
        win.hotkey._look()                 # the press that closes it
        self.assertIsNone(win.spotlight.popup)
        popup.destroy.assert_called_once()
        # The same reader, pressing again before the close had finished.
        win.hotkey._presses.put(win.hotkey._carried_out - 0.01)
        with patch.object(tk, "Toplevel") as toplevel:
            win.hotkey._look()
        toplevel.assert_not_called()
        self.assertIsNone(win.spotlight.popup)


class SteppingBackTests(unittest.TestCase):
    def step_back(self, win, on_screen):
        win.hotkey.give_up()
        with patch.object(CourtListenerGUI, "_anything_on_screen",
                          return_value=on_screen), \
                patch("spotlight_hotkey.sys.platform", "win32"):
            win.hotkey._look()

    def test_a_copy_running_in_the_background_quits(self):
        win = app()
        listener = win.hotkey._listener
        popup = Mock()
        win.spotlight.popup = popup
        self.step_back(win, on_screen=False)

        listener.stop.assert_called_once()
        self.assertFalse(win.hotkey.live)
        popup.destroy.assert_called_once()
        win.root.destroy.assert_called_once()
        win.root.after.assert_not_called()          # and stops looking

    def test_a_copy_with_windows_open_keeps_them_but_not_the_hotkey(self):
        win = app()
        self.step_back(win, on_screen=True)

        win.root.destroy.assert_not_called()
        self.assertFalse(win.hotkey.live)
        # Its listener is gone, so closing its last window quits it rather
        # than hiding it; and a press that reaches it anyway is not taken up.
        win.hotkey._heard()
        self.assertTrue(win.hotkey._presses.empty())

    def test_windows_on_screen_are_found(self):
        root = Mock(spec=tk.Tk)
        root.state.return_value = "withdrawn"
        case = Mock(spec=tk.Toplevel)
        case.state.return_value = "normal"
        case.winfo_children.return_value = []
        root.winfo_children.return_value = [case]
        win = app()
        win.root = root
        self.assertTrue(win._anything_on_screen())
        case.state.return_value = "withdrawn"
        self.assertFalse(win._anything_on_screen())

    def test_only_a_copy_with_a_hotkey_claims_it(self):
        win = app()
        win.hotkey._listener = None
        self.assertIsNone(win._claim_instance())


class KeysTests(unittest.TestCase):
    """The keys pressed in Settings ▸ Spotlight Shortcut…."""

    def pressed(self, keysym, state=0, char=""):
        with patch("spotlight_hotkey.sys.platform", "win32"):
            return keys_pressed(Mock(keysym=keysym, state=state, char=char))

    def test_a_letter_needs_a_modifier_and_a_function_key_does_not(self):
        self.assertEqual(self.pressed("k", 0x0004 | 0x0008), "<ctrl>+<alt>+k")
        self.assertEqual(self.pressed("k"), "")
        self.assertEqual(self.pressed("F9"), "<f9>")
        self.assertEqual(self.pressed("F9", 0x0001), "<shift>+<f9>")

    def test_a_named_key_and_a_mark(self):
        self.assertEqual(self.pressed("Prior", 0x0040), "<cmd>+<page_up>")
        self.assertEqual(self.pressed("slash", 0x0004, "/"), "<ctrl>+/")
        self.assertEqual(self.pressed("dead_acute", 0x0004), "")

    def test_a_modifier_alone_is_not_yet_a_choice(self):
        self.assertIsNone(self.pressed("Control_L", 0x0004))


class ChangingTests(unittest.TestCase):
    def change(self, listeners, platform="win32"):
        win = app()
        self.old = win.hotkey._listener
        with patch.object(spotlight_hotkey, "AVAILABLE", True), \
                patch.object(spotlight_hotkey, "_pynput_keyboard",
                             Mock(GlobalHotKeys=Mock(side_effect=listeners)),
                             create=True), \
                patch("spotlight_hotkey.sys.platform", platform), \
                patch.object(spotlight_hotkey,
                             "save_spotlight_hotkey") as self.save:
            self.changed = win.hotkey.change("<ctrl>+<alt>+k")
        return win.hotkey

    def test_the_new_keys_are_listened_for_and_kept(self):
        new = Mock()
        hotkey = self.change([new])
        self.assertTrue(self.changed)
        self.old.stop.assert_called_once()
        new.start.assert_called_once()
        self.assertEqual(hotkey.label, "Ctrl+Alt+K")
        self.save.assert_called_once_with("<ctrl>+<alt>+k")

    def test_keys_that_cannot_be_had_leave_the_old_ones(self):
        hotkey = self.change([ValueError("taken"), Mock()])
        self.assertFalse(self.changed)
        self.assertEqual(hotkey.label, "Ctrl+Space")
        self.assertTrue(hotkey.live)
        self.save.assert_not_called()

    def test_on_a_mac_the_listener_is_never_stopped(self):
        hotkey = self.change([], platform="darwin")
        self.assertTrue(self.changed)
        self.old.stop.assert_not_called()
        self.assertIs(hotkey._listener, self.old)
        self.save.assert_called_once()

    def test_once_given_up_the_keys_are_not_taken_back(self):
        win = app()
        win.hotkey.let_go()
        with patch.object(spotlight_hotkey, "AVAILABLE", True):
            win.hotkey.listen()
        self.assertFalse(win.hotkey.live)


if __name__ == "__main__":
    unittest.main()
