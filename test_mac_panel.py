"""Spotlight on a Mac without the app's other windows (mac_panel): how Tk's
window classes are changed, on a stand-in for the Mac's own runtime.
mac/test_mac_panel.py tries it on the real one."""

import ctypes
import tkinter as tk
import unittest
from ctypes import CFUNCTYPE, c_bool, c_void_p
from unittest import mock

import mac_panel

PANEL, WINDOW, APP_CLASS, NSAPP_CLASS, OTHER = 11, 12, 13, 14, 15
APP, A_PANEL, A_WINDOW = 101, 102, 103


class _Mac:
    """Objective-C's classes, as Tk leaves them on a Mac."""

    names = {"TKPanel": PANEL, "TKWindow": WINDOW,
             "TKApplication": APP_CLASS, "NSApplication": NSAPP_CLASS}

    def __init__(self):
        self.activated = []
        self.state = {"isActive": False, "isHidden": False,
                      "keyWindow": None, "isVisible": True}
        self.kept = []
        self.first = {
            (PANEL, "canBecomeKeyWindow"): self.code(
                mac_panel._QUESTION, lambda *_: False),
            (WINDOW, "canBecomeKeyWindow"): self.code(
                mac_panel._QUESTION, lambda *_: True),
            (PANEL, "isMemberOfClass:"): self.code(
                mac_panel._ABOUT_CLASS, lambda _w, _s, cls: cls == PANEL),
            (WINDOW, "tkLayoutChanged"): self.code(
                CFUNCTYPE(None, c_void_p, c_void_p), lambda *_: None),
            (APP_CLASS, "activateIgnoringOtherApps:"): self.code(
                mac_panel._ORDER,
                lambda _a, _s, flag: self.activated.append(flag)),
        }
        self.methods = dict(self.first)

    def code(self, kind, function):
        made = kind(function)
        self.kept.append(made)
        return ctypes.cast(made, c_void_p).value

    def class_named(self, name):
        if name not in self.names:
            raise LookupError(name)
        return self.names[name]

    def class_of(self, thing):
        return {A_PANEL: PANEL, A_WINDOW: WINDOW}[thing]

    def ask(self, target, name, result=c_void_p):
        if name == "sharedApplication":
            return APP
        if name == "unhideWithoutActivation":
            self.state["isHidden"] = False
            return None
        return self.state[name]

    def method(self, class_, name):
        return self.methods[class_, name], b"types"

    def set_method(self, class_, name, code, types):
        self.methods[class_, name] = code

    # -- as Tk calls them
    def can_have_keyboard(self, class_):
        return mac_panel._QUESTION(
            self.methods[class_, "canBecomeKeyWindow"])(1, 2)

    def is_member(self, class_):
        return mac_panel._ABOUT_CLASS(
            self.methods[PANEL, "isMemberOfClass:"])(1, 2, class_)

    def activate(self):
        mac_panel._ORDER(self.methods[
            APP_CLASS, "activateIgnoringOtherApps:"])(APP, 2, True)


class _OnAMac(unittest.TestCase):

    def setUp(self):
        self.mac = _Mac()
        for target, name, new in (
                (mac_panel, "_ObjC", lambda: self.mac),
                (mac_panel, "_objc", None), (mac_panel, "_failed", False),
                (mac_panel, "_changed", []), (mac_panel, "_app", None),
                (mac_panel, "_panel", None), (mac_panel, "_window", None),
                (mac_panel.sys, "platform", "darwin"),
                (mac_panel.atexit, "register", mock.Mock())):
            patcher = mock.patch.object(target, name, new)
            patcher.start()
            self.addCleanup(patcher.stop)


class ClassesTests(_OnAMac):

    def test_a_panel_takes_the_keyboard_and_the_mouse(self):
        self.assertTrue(mac_panel._ready())
        self.assertTrue(self.mac.can_have_keyboard(PANEL))
        self.assertTrue(self.mac.is_member(WINDOW))
        self.assertTrue(self.mac.is_member(PANEL))
        self.assertFalse(self.mac.is_member(OTHER))
        self.assertIn((PANEL, "tkLayoutChanged"), self.mac.methods)

    def test_the_app_comes_forward_as_ever_but_for_spotlight(self):
        mac_panel._ready()
        self.mac.activate()
        self.assertEqual(self.mac.activated, [True])
        for quietly in (mac_panel.showing, mac_panel.closing):
            with quietly():
                self.mac.activate()
                self.assertFalse(self.mac.can_have_keyboard(WINDOW))
                self.assertTrue(self.mac.can_have_keyboard(PANEL))
        self.assertEqual(self.mac.activated, [True])
        self.assertTrue(self.mac.can_have_keyboard(WINDOW))
        self.mac.activate()
        self.assertEqual(self.mac.activated, [True, True])

    def test_an_error_inside_leaves_nothing_held_back(self):
        with self.assertRaises(ValueError), mac_panel.showing():
            raise ValueError
        self.mac.activate()
        self.assertEqual(self.mac.activated, [True])
        self.assertTrue(self.mac.can_have_keyboard(WINDOW))

    def test_closed_over_the_apps_own_window_that_has_the_keyboard_next(self):
        self.mac.state["isActive"] = True
        with mac_panel.closing():
            self.assertTrue(self.mac.can_have_keyboard(WINDOW))

    def test_a_hidden_app_is_unhidden_to_show_anything(self):
        self.mac.state["isHidden"] = True
        with mac_panel.closing():
            self.assertTrue(self.mac.state["isHidden"])
        with mac_panel.showing():
            self.assertFalse(self.mac.state["isHidden"])

    def test_who_has_the_keyboard(self):
        self.assertFalse(mac_panel.has_keyboard())
        self.mac.state["keyWindow"] = A_WINDOW
        self.assertFalse(mac_panel.has_keyboard())
        self.mac.state["keyWindow"] = A_PANEL
        self.assertTrue(mac_panel.has_keyboard())
        self.mac.state["isVisible"] = False
        self.assertFalse(mac_panel.has_keyboard())

    def test_changed_once_and_put_back_at_the_end(self):
        mac_panel._ready()
        changed = dict(self.mac.methods)
        mac_panel._ready()
        self.assertEqual(self.mac.methods, changed)
        (put_back,), _ = mac_panel.atexit.register.call_args
        put_back()
        self.assertEqual({key: self.mac.methods[key]
                          for key in self.mac.first}, self.mac.first)

    def test_a_tk_not_as_expected_is_left_as_it_was(self):
        del self.mac.methods[APP_CLASS, "activateIgnoringOtherApps:"]
        del self.mac.first[APP_CLASS, "activateIgnoringOtherApps:"]
        window = mock.Mock()
        with mock.patch("builtins.print") as said:
            self.assertFalse(mac_panel.make_panel(window))
            self.assertFalse(mac_panel.make_panel(window))
        said.assert_called_once()
        window.tk.call.assert_not_called()
        self.assertFalse(mac_panel.app_in_back())
        self.assertFalse(mac_panel.has_keyboard())
        self.assertEqual({key: self.mac.methods[key]
                          for key in self.mac.first}, self.mac.first)
        with mac_panel.showing(), mac_panel.closing():
            pass

    def test_the_window_is_made_a_bare_panel(self):
        window = mock.Mock(_w=".spot")
        self.assertTrue(mac_panel.make_panel(window))
        window.tk.call.assert_called_once_with(
            "::tk::unsupported::MacWindowStyle", "style", ".spot", "plain",
            "nonActivating")
        window.tk.call.side_effect = tk.TclError("no such style")
        self.assertFalse(mac_panel.make_panel(window))


class ElsewhereTests(unittest.TestCase):

    def test_nothing_is_done(self):
        window = mock.Mock()
        with mock.patch.object(mac_panel.sys, "platform", "win32"), \
                mock.patch.object(mac_panel, "_ObjC") as made:
            self.assertFalse(mac_panel.make_panel(window))
            self.assertFalse(mac_panel.app_in_back())
            with mac_panel.showing(), mac_panel.closing():
                pass
        made.assert_not_called()
        window.tk.call.assert_not_called()


if __name__ == "__main__":
    unittest.main()
