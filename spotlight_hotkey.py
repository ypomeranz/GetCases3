"""The keys that bring Spotlight up from whatever application is in front.

:class:`SpotlightHotkey` listens for them.  pynput hears them on a thread of
its own, which must never wait for the window's: it notes the press down, and
the Tk thread looks for presses many times a second.

Only one GetCases answers the keys.  A newer one takes them over
(:mod:`single_instance`), and this one gives them up.
"""

from __future__ import annotations

import queue
import re
import sys
import time
import tkinter as tk
from typing import Callable, Optional

from app_settings import (
    display_hotkey,
    load_saved_spotlight_hotkey,
    save_spotlight_hotkey,
)

try:
    from pynput import keyboard as _pynput_keyboard
    AVAILABLE = True
except ImportError:
    AVAILABLE = False

_LOOK_EVERY_MS = 40
_MODIFIERS = {
    "Shift_L", "Shift_R", "Control_L", "Control_R", "Alt_L", "Alt_R",
    "Meta_L", "Meta_R", "Command", "Command_L", "Command_R", "Win_L",
    "Win_R",
}
#: What pynput calls the keys Tk names otherwise.
_KEYS = {
    "space": "space", "Return": "enter", "Escape": "esc",
    "BackSpace": "backspace", "Tab": "tab", "Delete": "delete",
    "Up": "up", "Down": "down", "Left": "left", "Right": "right",
    "Home": "home", "End": "end", "Prior": "page_up",
    "Next": "page_down", "Insert": "insert",
}


def keys_pressed(event) -> Optional[str]:
    """The combination a key *event* makes, as pynput writes it
    ("<ctrl>+<alt>+k").  "" for one that will not do, a letter with no
    modifier say, and None while only modifiers are down."""
    keysym = getattr(event, "keysym", "") or ""
    if keysym in _MODIFIERS:
        return None
    state = int(getattr(event, "state", 0) or 0)
    # Tk reports Command/Windows as Mod2/Mod4 depending on platform/theme.
    command = 0x0010 if sys.platform == "darwin" else 0x0040
    held = [name for bit, name in ((0x0004, "<ctrl>"), (0x0008, "<alt>"),
                                   (command, "<cmd>"), (0x0001, "<shift>"))
            if state & bit]
    is_function_key = re.fullmatch(r"F\d{1,2}", keysym)
    if is_function_key:
        key = f"<{keysym.lower()}>"
    elif keysym in _KEYS:
        key = f"<{_KEYS[keysym]}>"
    elif len(keysym) == 1 and keysym.isalnum():
        key = keysym.lower()
    else:
        char = getattr(event, "char", "") or ""
        key = char.lower() if len(char) == 1 and char.isprintable() else ""
    if not key or not (held or is_function_key):
        return ""
    return "+".join(held + [key])


class SpotlightHotkey:

    def __init__(self, root: tk.Misc, *, on_press: Callable[[float], None],
                 on_give_up: Callable[[], bool]) -> None:
        """*on_press* is given the time of a press.  *on_give_up* is called
        when a newer GetCases has the keys, and says whether this one quits.
        Both are called on the Tk thread."""
        self._root = root
        self._on_press = on_press
        self._on_give_up = on_give_up
        self.keys = load_saved_spotlight_hotkey()
        #: A newer GetCases answers the keys now.
        self.given_up = False
        self._giving_up = False
        self._listener = None
        self._presses: "queue.SimpleQueue[float]" = queue.SimpleQueue()
        self._looking = False
        # When the last press had been carried out (see _look).
        self._carried_out = 0.0

    @property
    def live(self) -> bool:
        """Whether the keys are being listened for."""
        return self._listener is not None

    @property
    def label(self) -> str:
        """The keys as menus write them ("Ctrl+Space")."""
        return display_hotkey(self.keys)

    @property
    def changes_after_relaunch(self) -> bool:
        return sys.platform == "darwin"

    # -- listening --------------------------------------------------------------

    def listen(self) -> None:
        """Listen for the keys, as they are now set."""
        if (not AVAILABLE or self.given_up
                or (self.live and sys.platform == "darwin")):
            return
        self.pause()
        try:
            listener = _pynput_keyboard.GlobalHotKeys(
                {self.keys: self._heard})
            listener.daemon = True
            listener.start()
        except Exception as exc:
            print(f"[hotkey] {self.keys} could not be registered: {exc}")
            return
        self._listener = listener
        if not self._looking:
            self._looking = self._look_later()

    def pause(self) -> None:
        """Stop listening — except on a Mac, where stopping pynput's event tap
        is not safe: there it runs on."""
        if self._listener is None or sys.platform == "darwin":
            return
        listener, self._listener = self._listener, None
        try:
            listener.stop()
        except Exception as exc:
            print(f"[hotkey] the listener would not stop: {exc}")

    def change(self, keys: str) -> bool:
        """Listen for *keys* instead, from now on.  False, and the old ones
        kept, where they cannot be registered.  On a Mac the change waits for
        the app to be started again."""
        old, self.keys = self.keys, keys
        self.listen()
        if AVAILABLE and not self.live:
            self.keys = old
            self.listen()
            return False
        save_spotlight_hotkey(keys)
        return True

    # -- giving the keys up -------------------------------------------------------

    def give_up(self) -> None:
        """A newer GetCases has started.  Presses stop being this one's at
        once; the rest is done at the Tk thread's next look.  Called on any
        thread."""
        self.given_up = True
        self._giving_up = True

    def let_go(self) -> None:
        """Listen no more (the Tk thread's part of giving the keys up)."""
        self.given_up = True
        self.pause()
        self._listener = None       # on a Mac too: what it hears is ignored

    # -- presses ------------------------------------------------------------------

    def _heard(self) -> None:
        """The keys were pressed (the listener's thread).

        Nothing here calls into Tk.  A Tk call from this thread waits until
        the Tk thread is free — for as long as it is busy building results or
        a window — and while it waits, Windows holds back every keystroke the
        keyboard hook has not yet seen, from every application, and after a
        second or so may drop the hook for good."""
        if not self.given_up:
            self._presses.put(time.monotonic())

    def _look_later(self) -> bool:
        try:
            self._root.after(_LOOK_EVERY_MS, self._look)
        except tk.TclError:
            return False            # shutting down
        return True

    def _look(self) -> None:
        """Carry out the presses since the last look: once for them all.

        A press counts only if it came after the last was carried out.  One
        made while the app was still busy closing or opening Spotlight was
        the reader asking again for what had not visibly happened yet — taken
        as a press of its own, it undid the first: Spotlight closed, and then
        reopened by itself."""
        pressed: list[float] = []
        while True:
            try:
                pressed.append(self._presses.get_nowait())
            except queue.Empty:
                break
        if self._giving_up:
            self._giving_up = False
            if self._on_give_up():
                return
        fresh = [at for at in pressed if at > self._carried_out]
        if fresh and not self.given_up:
            try:
                self._on_press(fresh[0])
            except Exception as exc:
                print(f"[spotlight] hotkey toggle failed: {exc}")
            self._carried_out = time.monotonic()
        self._look_later()
