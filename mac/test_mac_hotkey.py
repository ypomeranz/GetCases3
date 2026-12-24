"""The Mac's own hotkey: real registrations, and presses as macOS sends them.

    python -m unittest discover -s mac
"""

import ctypes
import sys
import tkinter as tk
import unittest
from ctypes import byref, c_double, c_int16, c_uint32, c_void_p
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(1, str(Path(__file__).resolve().parent.parent))

if sys.platform != "darwin":
    raise unittest.SkipTest("only on a Mac")

import mac_hotkey
import spotlight_hotkey

# Not one anybody has, so that a GetCases in use is left alone.
KEYS, OTHER_KEYS = "<ctrl>+<alt>+<cmd>+<f19>", "<ctrl>+<alt>+<cmd>+<f18>"


def press() -> None:
    """Put the event macOS sends for a press in this program's queue."""
    carbon = mac_hotkey._carbon
    carbon.CreateEvent.argtypes = [c_void_p, c_uint32, c_uint32, c_double,
                                   c_uint32, ctypes.POINTER(c_void_p)]
    carbon.GetMainEventQueue.restype = c_void_p
    carbon.PostEventToQueue.argtypes = [c_void_p, c_void_p, c_int16]
    event = c_void_p()
    assert carbon.CreateEvent(None, mac_hotkey._KEYBOARD_EVENTS,
                              mac_hotkey._HOT_KEY_PRESSED, 0.0, 0,
                              byref(event)) == 0
    assert carbon.PostEventToQueue(carbon.GetMainEventQueue(), event, 1) == 0


class KeysTests(unittest.TestCase):
    def test_the_default_is_control_and_the_space_bar(self):
        self.assertEqual(mac_hotkey.key_and_modifiers("<ctrl>+<space>"),
                         (0x31, 0x1000))

    def test_letters_marks_and_function_keys(self):
        typed = {0x28: "k", 0x2C: "/", 0x18: "+"}
        with patch.object(mac_hotkey, "_typed_by_key", return_value=typed):
            for keys, wanted in (("<ctrl>+<alt>+k", (0x28, 0x1800)),
                                 ("<cmd>+<shift>+/", (0x2C, 0x0300)),
                                 ("<ctrl>++", (0x18, 0x1000)),
                                 ("<f9>", (0x65, 0))):
                with self.subTest(keys=keys):
                    self.assertEqual(mac_hotkey.key_and_modifiers(keys),
                                     wanted)

    def test_what_is_no_key_is_refused(self):
        for keys in ("", "<ctrl>+<nonesuch>", "<hyper>+k", "<ctrl>+˚"):
            with self.subTest(keys=keys), self.assertRaises(ValueError):
                mac_hotkey.key_and_modifiers(keys)

    def test_this_keyboard_has_every_letter(self):
        typed = set(mac_hotkey._typed_by_key().values())
        self.assertLessEqual(set("abcdefghijklmnopqrstuvwxyz"), typed)


class ChosenKeysTests(unittest.TestCase):
    def chosen(self, keysym, state, char="", code=None):
        with patch.object(mac_hotkey, "_key_down_now", return_value=code), \
                patch.object(mac_hotkey, "_typed_by_key",
                             return_value={0x28: "k", 0x31: " "}):
            return mac_hotkey.keys_pressed(
                SimpleNamespace(keysym=keysym, state=state, char=char))

    def test_command_and_option_are_not_mixed_up(self):
        self.assertEqual(self.chosen("k", 0x08, "k", 0x28), "<cmd>+k")
        self.assertEqual(self.chosen("ring", 0x10, "˚", 0x28), "<alt>+k")

    def test_a_letter_while_another_alphabet_is_typed(self):
        self.assertEqual(self.chosen("hebrew_lamed", 0x04, "ל", 0x28),
                         "<ctrl>+k")

    def test_the_space_bar_and_a_modifier_alone(self):
        self.assertEqual(self.chosen("space", 0x04, " ", 0x31),
                         "<ctrl>+<space>")
        self.assertIsNone(self.chosen("Control_L", 0x04))


class ListeningTests(unittest.TestCase):
    def setUp(self):
        self.root = tk.Tk()
        self.root.withdraw()
        self.addCleanup(self.root.destroy)
        self.presses = []
        for name in ("load_saved_spotlight_hotkey", "save_spotlight_hotkey"):
            patched = patch.object(spotlight_hotkey, name, return_value=KEYS)
            patched.start()
            self.addCleanup(patched.stop)
        self.hotkey = mac_hotkey.MacSpotlightHotkey(
            self.root, on_press=self.presses.append, on_give_up=lambda: False)
        self.hotkey.listen()
        self.addCleanup(self.hotkey.pause)

    def after_a_press(self) -> int:
        press()
        self.root.after(300, self.root.quit)
        self.root.mainloop()
        return len(self.presses)

    def test_a_press_reaches_the_app_through_tk(self):
        self.assertTrue(self.hotkey.live)
        self.assertEqual(self.after_a_press(), 1)

    def test_new_keys_take_the_place_of_the_old_at_once(self):
        self.assertTrue(self.hotkey.change(OTHER_KEYS))
        self.assertEqual(self.after_a_press(), 1)
        # The old ones are free again: macOS refuses a program the same twice.
        mac_hotkey.SystemHotKey(KEYS, lambda: None).stop()
        with self.assertRaises(OSError):
            mac_hotkey.SystemHotKey(OTHER_KEYS, lambda: None)

    def test_keys_that_cannot_be_had_leave_the_old_ones(self):
        self.assertFalse(self.hotkey.change("<ctrl>+<nonesuch>"))
        self.assertTrue(self.hotkey.live)
        self.assertEqual(self.hotkey.keys, KEYS)

    def test_a_newer_getcases_takes_them_for_good(self):
        self.hotkey.let_go()
        self.hotkey.listen()
        self.assertFalse(self.hotkey.live)
        mac_hotkey.SystemHotKey(KEYS, lambda: None).stop()


if __name__ == "__main__":
    unittest.main()
