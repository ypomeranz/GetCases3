"""On a Mac, Spotlight up by itself: the app's other windows stay behind.

Tk brings the whole app to the front for each window it puts on screen and
each time it is made to move the keyboard (``[NSApp activateIgnoringOtherApps:
YES]``, in its XMapWindow and TkpChangeFocus), and the app's other windows come
with it, over the program the reader is working in.

macOS has a window that takes the keyboard while its app stays in the back, a
"non-activating panel": its own Spotlight is one.  Tk can make one, but leaves
it half finished, so Tk's window classes are put right here while the app runs:

* its panel says that it can have the keyboard.  A borderless one does not;
* its panel passes for an ordinary window, since Tk's reading of the mouse
  leaves out windows of any other class, and no result could be clicked;
* the app is not brought to the front inside :func:`showing` and
  :func:`closing`;
* nor, there, is another of its windows given the keyboard, which would raise
  it: Tk does that as a window with the keyboard goes away.

Anywhere but a Mac, and on one whose Tk is not as expected, :func:`make_panel`
says False and the rest does nothing: Spotlight then comes up as it always
has, the app with it.
"""

from __future__ import annotations

import atexit
import ctypes
import sys
import tkinter as tk
from contextlib import contextmanager
from ctypes import CFUNCTYPE, c_bool, c_char_p, c_void_p

_QUESTION = CFUNCTYPE(c_bool, c_void_p, c_void_p)
_ABOUT_CLASS = CFUNCTYPE(c_bool, c_void_p, c_void_p, c_void_p)
_ORDER = CFUNCTYPE(None, c_void_p, c_void_p, c_bool)


class _ObjC:
    """What is needed of the Mac's Objective-C runtime."""

    def __init__(self) -> None:
        library = ctypes.CDLL("/usr/lib/libobjc.A.dylib")

        def declare(name, result, *arguments):
            function = getattr(library, name)
            function.restype, function.argtypes = result, arguments
            return function

        self._class = declare("objc_getClass", c_void_p, c_char_p)
        self._name = declare("sel_registerName", c_void_p, c_char_p)
        self.class_of = declare("object_getClass", c_void_p, c_void_p)
        self._method = declare("class_getInstanceMethod", c_void_p,
                               c_void_p, c_void_p)
        self._types = declare("method_getTypeEncoding", c_char_p, c_void_p)
        self._code = declare("class_getMethodImplementation", c_void_p,
                             c_void_p, c_void_p)
        self._replace = declare("class_replaceMethod", c_void_p, c_void_p,
                                c_void_p, c_void_p, c_char_p)
        self._send = ctypes.cast(library.objc_msgSend, c_void_p).value

    def class_named(self, name: str) -> int:
        found = self._class(name.encode())
        if not found:
            raise LookupError(f"no class {name}")
        return found

    def ask(self, target, name: str, result=c_void_p):
        """Send *target* the message *name*, which takes nothing."""
        return CFUNCTYPE(result, c_void_p, c_void_p)(self._send)(
            target, self._name(name.encode()))

    def method(self, class_: int, name: str) -> "tuple[int, bytes]":
        """The code behind a method, its own or inherited, and its types."""
        selector = self._name(name.encode())
        found = self._method(class_, selector)
        if not found:
            raise LookupError(f"no method {name}")
        return self._code(class_, selector), self._types(found)

    def set_method(self, class_: int, name: str, code: int,
                   types: bytes) -> None:
        """Give *class_* a method; one it inherits is left as it is for the
        classes above."""
        self._replace(class_, self._name(name.encode()), code, types)


_objc = None            # the runtime, once Tk's classes are changed
_failed = False         # they cannot be
_changed: list = []     # (class, method, code before, types, code now)
_app = _panel = _window = None
# How things are inside showing() and closing().
_quiet = _others_refuse = False


def _change(class_: int, name: str, kind, make) -> None:
    """Replace a method by what *make* gives for the one there was."""
    before, types = _objc.method(class_, name)
    now = kind(make(kind(before)))
    # Kept as long as the app runs: macOS has only its address.
    _changed.append((class_, name, before, types, now))
    _objc.set_method(class_, name, ctypes.cast(now, c_void_p).value, types)


def _activate(before):
    def activate(app, selector, whatever_is_in_front) -> None:
        if not _quiet:
            before(app, selector, whatever_is_in_front)
    return activate


def _window_can_have_keyboard(before):
    return lambda window, selector: (
        not _others_refuse and before(window, selector))


def _panel_can_have_keyboard(_before):
    return lambda _panel_, _selector: True


def _passes_for_a_window(before):
    return lambda panel, selector, class_: (
        class_ == _window or before(panel, selector, class_))


def _put_back() -> None:
    """Undo it all as the app ends: what is called is about to go."""
    while _changed:
        class_, name, before, types, _now = _changed.pop()
        _objc.set_method(class_, name, before, types)


def _ready() -> bool:
    """Whether Tk's classes are as wanted, changing them the first time."""
    global _objc, _failed, _app, _panel, _window
    if _objc is not None or _failed or sys.platform != "darwin":
        return _objc is not None
    try:
        _objc = _ObjC()
        _panel, _window = map(_objc.class_named, ("TKPanel", "TKWindow"))
        _app = _objc.ask(_objc.class_named("NSApplication"),
                         "sharedApplication")
        # Tk calls this for an ordinary window in full screen.
        _objc.set_method(_panel, "tkLayoutChanged",
                         *_objc.method(_window, "tkLayoutChanged"))
        _change(_panel, "canBecomeKeyWindow", _QUESTION,
                _panel_can_have_keyboard)
        _change(_panel, "isMemberOfClass:", _ABOUT_CLASS,
                _passes_for_a_window)
        _change(_window, "canBecomeKeyWindow", _QUESTION,
                _window_can_have_keyboard)
        _change(_objc.class_named("TKApplication"),
                "activateIgnoringOtherApps:", _ORDER, _activate)
    except Exception as exc:
        print(f"[spotlight] the app will come up with it: {exc}")
        if _objc is not None:
            _put_back()
        _objc, _failed = None, True
        return False
    atexit.register(_put_back)
    return True


def make_panel(window: tk.Toplevel) -> bool:
    """Make *window*, new and not yet on screen, a bare panel that leaves the
    app in the back.  Whether it is one."""
    if not _ready():
        return False
    try:
        window.tk.call("::tk::unsupported::MacWindowStyle", "style",
                       window._w, "plain", "nonActivating")
        return True
    except tk.TclError:
        return False


def app_in_back() -> bool:
    """Whether another program is in front, as far as can be told: False
    where this module does nothing."""
    return _ready() and not _objc.ask(_app, "isActive", c_bool)


def has_keyboard() -> bool:
    """Whether a panel is on screen with the keyboard."""
    if not _ready():
        return False
    key = _objc.ask(_app, "keyWindow")
    return (bool(key) and _objc.class_of(key) == _panel
            and _objc.ask(key, "isVisible", c_bool))


@contextmanager
def _quietly(others_refuse: bool):
    global _quiet, _others_refuse
    before = _quiet, _others_refuse
    _quiet, _others_refuse = True, others_refuse
    try:
        yield
    finally:
        _quiet, _others_refuse = before


@contextmanager
def showing():
    """While a window of the app's is put on screen: nothing else of the
    app's comes forward, and only a panel takes the keyboard."""
    if not _ready():
        yield
        return
    if _objc.ask(_app, "isHidden", c_bool):
        # As it is after give_focus_back.  No window of a hidden app shows.
        _objc.ask(_app, "unhideWithoutActivation", None)
    with _quietly(others_refuse=True):
        yield


@contextmanager
def closing():
    """While one is taken off it.  With another program in front the keyboard
    goes back to that, and to none of the app's own windows."""
    if not _ready():
        yield
        return
    with _quietly(others_refuse=app_in_back()):
        yield
