"""The keys that bring Spotlight up, on a Mac: asked of macOS itself.

pynput watches every key typed in every program and picks out the ones wanted.
macOS allows that only to a program let through under both Accessibility and
Input Monitoring, and remembers which one that was by its signature.  A
GetCases built at home has no certificate, so its signature is a hash of that
very build: the next build is a stranger, though its switch in System Settings
still shows as on.  pynput then says nothing — it starts, and hears no key.

``RegisterEventHotKey`` is the other way round: macOS is told the one
combination wanted, and says when it is pressed.  It needs no permission, works
whichever program is in front, and keeps the press from that program.
"""

from __future__ import annotations

import ctypes
import re
import sys
from ctypes import POINTER, byref, c_uint8, c_uint16, c_uint32, c_ulong, c_void_p
from types import SimpleNamespace
from typing import Callable

import spotlight_hotkey

_carbon = ctypes.CDLL("/System/Library/Frameworks/Carbon.framework/Carbon")
_cf = ctypes.CDLL("/System/Library/Frameworks/CoreFoundation.framework/"
                  "CoreFoundation")


class _HotKeyID(ctypes.Structure):
    _fields_ = [("signature", c_uint32), ("id", c_uint32)]


class _EventType(ctypes.Structure):
    _fields_ = [("event_class", c_uint32), ("kind", c_uint32)]


_Handler = ctypes.CFUNCTYPE(ctypes.c_int32, c_void_p, c_void_p, c_void_p)


def _declare(library, name: str, result, *arguments):
    function = getattr(library, name)
    function.restype, function.argtypes = result, arguments
    return function


_event_target = _declare(_carbon, "GetApplicationEventTarget", c_void_p)
_install_handler = _declare(
    _carbon, "InstallEventHandler", ctypes.c_int32, c_void_p, _Handler,
    c_ulong, POINTER(_EventType), c_void_p, POINTER(c_void_p))
_register = _declare(
    _carbon, "RegisterEventHotKey", ctypes.c_int32, c_uint32, c_uint32,
    _HotKeyID, c_void_p, c_uint32, POINTER(c_void_p))
_unregister = _declare(_carbon, "UnregisterEventHotKey", ctypes.c_int32,
                       c_void_p)
_ascii_layout = _declare(
    _carbon, "TISCopyCurrentASCIICapableKeyboardLayoutInputSource", c_void_p)
_source_property = _declare(_carbon, "TISGetInputSourceProperty", c_void_p,
                            c_void_p, c_void_p)
_keyboard_type = _declare(_carbon, "LMGetKbdType", c_uint8)
_translate = _declare(
    _carbon, "UCKeyTranslate", ctypes.c_int32, c_void_p, c_uint16, c_uint16,
    c_uint32, c_uint32, c_uint32, POINTER(c_uint32), c_ulong,
    POINTER(c_ulong), POINTER(c_uint16))
_data_bytes = _declare(_cf, "CFDataGetBytePtr", c_void_p, c_void_p)
_release = _declare(_cf, "CFRelease", None, c_void_p)

_KEYBOARD_EVENTS = int.from_bytes(b"keyb", "big")
_HOT_KEY_PRESSED = 5
_OURS = int.from_bytes(b"GCas", "big")

_MODIFIERS = {"<cmd>": 0x0100, "<shift>": 0x0200, "<alt>": 0x0800,
              "<ctrl>": 0x1000}
#: Where the keys that type nothing are; the same on every layout.
_NAMED = {
    "<space>": 0x31, "<enter>": 0x24, "<esc>": 0x35, "<backspace>": 0x33,
    "<tab>": 0x30, "<delete>": 0x75, "<up>": 0x7E, "<down>": 0x7D,
    "<left>": 0x7B, "<right>": 0x7C, "<home>": 0x73, "<end>": 0x77,
    "<page_up>": 0x74, "<page_down>": 0x79, "<insert>": 0x72,
    **{f"<f{number}>": code for number, code in enumerate((
        0x7A, 0x78, 0x63, 0x76, 0x60, 0x61, 0x62, 0x64, 0x65, 0x6D, 0x67,
        0x6F, 0x69, 0x6B, 0x71, 0x6A, 0x40, 0x4F, 0x50, 0x5A), start=1)},
}


def _typed_by_key() -> "dict[int, str]":
    """What each key types with nothing held down, on the Latin layout last
    used: a shortcut is the same key while Hebrew, say, is being typed.
    Only the main thread may ask."""
    source = _ascii_layout()
    if not source:
        return {}
    try:
        layout = _source_property(source, c_void_p.in_dll(
            _carbon, "kTISPropertyUnicodeKeyLayoutData"))
        if not layout:
            return {}
        typed = {}
        for code in range(0x33):                # the keys that type a mark
            dead, length = c_uint32(), c_ulong()
            text = (c_uint16 * 4)()
            # 3: as a key's label is drawn; 1: no dead keys.
            if _translate(_data_bytes(layout), code, 3, 0, _keyboard_type(),
                          1, byref(dead), 4, byref(length), text) == 0:
                typed[code] = "".join(map(chr, text[:length.value])).lower()
        return typed
    finally:
        _release(source)


def key_and_modifiers(keys: str) -> "tuple[int, int]":
    """*keys*, as the settings write them ("<ctrl>+<space>"), as macOS takes
    them.  ValueError for a combination there is no key for."""
    parts = re.fullmatch(r"((?:<\w+>\+)*)(<\w+>|.)", keys.strip().lower())
    if parts is None:
        raise ValueError(f"not a combination of keys: {keys!r}")
    held, key = set(re.findall(r"<\w+>", parts[1])), parts[2]
    if not held <= _MODIFIERS.keys():
        raise ValueError(f"not keys to hold down: {parts[1]}")
    modifiers = sum(_MODIFIERS[name] for name in held)
    if key in _NAMED:
        return _NAMED[key], modifiers
    for code, typed in _typed_by_key().items():
        if typed == key:
            return code, modifiers
    raise ValueError(f"no such key: {key}")


# -- being told of a press ------------------------------------------------------

#: What to do at a press.  macOS tells this program only of its own keys, and
#: it asks for one combination at a time.
_on_press: "Callable[[], None]" = lambda: None


@_Handler
def _pressed(_call, _event, _data) -> int:
    _on_press()
    return 0


_listening = False


def _hear_presses() -> None:
    global _listening
    if _listening:
        return
    problem = _install_handler(
        _event_target(), _pressed, 1,
        byref(_EventType(_KEYBOARD_EVENTS, _HOT_KEY_PRESSED)), None, None)
    if problem:
        raise OSError(f"macOS would not report hotkeys ({problem})")
    _listening = True


class SystemHotKey:
    """One combination, from now until :meth:`stop`.  Main thread only."""

    def __init__(self, keys: str, on_press: Callable[[], None]) -> None:
        global _on_press
        key, modifiers = key_and_modifiers(keys)
        _hear_presses()
        self._registered = c_void_p()
        problem = _register(key, modifiers, _HotKeyID(_OURS, 1),
                            _event_target(), 0, byref(self._registered))
        if problem:
            raise OSError(f"macOS refused it ({problem})")
        _on_press = on_press

    def stop(self) -> None:
        if self._registered:
            _unregister(self._registered)
            self._registered = c_void_p()


class MacSpotlightHotkey(spotlight_hotkey.SpotlightHotkey):
    """The app's hotkey, with macOS listening in place of pynput.  Unlike
    pynput's listener it can be stopped, so new keys work at once."""

    changes_after_relaunch = False

    def listen(self) -> None:
        if self.given_up:
            return
        self.pause()
        try:
            self._listener = SystemHotKey(self.keys, self._heard)
        except (OSError, ValueError) as exc:
            print(f"[hotkey] {self.keys} could not be registered: {exc}")
            return
        if not self._looking:
            self._looking = self._look_later()

    def pause(self) -> None:
        listener, self._listener = self._listener, None
        if listener is not None:
            listener.stop()


# -- choosing other keys --------------------------------------------------------

_keys_pressed = spotlight_hotkey.keys_pressed


def _key_down_now() -> "int | None":
    """The key whose press is being dealt with, by its place."""
    from AppKit import NSApp, NSEventTypeKeyDown
    event = NSApp.currentEvent() if NSApp else None
    return (event.keyCode() if event is not None
            and event.type() == NSEventTypeKeyDown else None)


def keys_pressed(event) -> "str | None":
    """:func:`spotlight_hotkey.keys_pressed` for a Mac's Tk, where Command is
    Mod1 and Option Mod2 — it has them the other way about — and where Option
    or another alphabet changes the letter: Option+K is "˚"."""
    state = int(event.state or 0)
    swapped = (state & ~0x18) | (state & 0x08) << 1 | (state & 0x10) >> 1
    keysym = event.keysym
    typed = _typed_by_key().get(_key_down_now(), "")
    if len(typed) == 1 and typed.isalnum():
        keysym = typed
    return _keys_pressed(SimpleNamespace(
        keysym=keysym, state=swapped, char=typed.strip() or event.char))


def take_over() -> None:
    """Have the app use these in place of its own.  Before courtlistener_gui
    is imported."""
    if sys.platform != "darwin":
        raise RuntimeError("only for a Mac")
    spotlight_hotkey.AVAILABLE = True           # pynput or no
    spotlight_hotkey.SpotlightHotkey = MacSpotlightHotkey
    spotlight_hotkey.keys_pressed = keys_pressed
