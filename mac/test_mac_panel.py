"""Spotlight's window on a real Mac: it has the keyboard, and GetCases stays
behind the program in front.  A window flashes up; touch nothing meanwhile.

    python -m unittest discover -s mac
"""

import subprocess
import sys
import time
import tkinter as tk
import unittest
from pathlib import Path

sys.path.insert(1, str(Path(__file__).resolve().parent.parent))

if sys.platform != "darwin":
    raise unittest.SkipTest("only on a Mac")

import mac_panel


class RealPanelTests(unittest.TestCase):

    def setUp(self):
        self.root = tk.Tk()
        self.addCleanup(self.root.destroy)
        self.wait(0.5)
        # Another program in front, with this one's window left open.
        subprocess.run(["open", "-a", "Finder"], check=True)
        self.wait(1.5)
        if not mac_panel.app_in_back():
            self.skipTest("Finder could not be put in front")

    def wait(self, seconds):
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            self.root.update()
            time.sleep(0.01)

    def test_it_has_the_keyboard_with_the_app_in_the_back(self):
        popup = tk.Toplevel(self.root)
        self.assertTrue(mac_panel.make_panel(popup))
        popup.attributes("-topmost", True)
        popup.geometry("400x60+300+300")
        field = tk.Entry(popup)
        field.pack()
        with mac_panel.showing():
            popup.update_idletasks()
        with mac_panel.showing():
            popup.deiconify()
            popup.lift()
            popup.focus_force()
            field.focus_force()
        self.wait(0.5)
        self.assertTrue(mac_panel.has_keyboard())
        self.assertTrue(mac_panel.app_in_back())
        self.assertIs(popup.focus_get(), field)
        with mac_panel.closing():
            popup.withdraw()
            popup.destroy()
        self.wait(0.5)
        self.assertTrue(mac_panel.app_in_back())


if __name__ == "__main__":
    unittest.main()
