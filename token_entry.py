"""Getting a CourtListener API token with as little to do as possible.

The reader has CourtListener's page show the token and copies it; the app,
while a window asking for one is open, sees that a token has been copied, so
that it need not be pasted, and tries it.
"""

from __future__ import annotations

import re
import sys
import tkinter as tk
from typing import Callable

from courtlistener import CourtListenerClient, CourtListenerError

#: CourtListener's sign-up form, which goes on to the page with the token.
SIGN_UP_URL = ("https://www.courtlistener.com/register/"
               "?next=/profile/api-token/")
#: The page with the token; it asks for a sign-in first where that is needed.
TOKEN_URL = "https://www.courtlistener.com/profile/api-token/"

_TOKEN_RE = re.compile(r"(?<![0-9A-Za-z])[0-9a-f]{40}(?![0-9A-Za-z])")
_LOOK_EVERY_MS = 500


def token_in(text: str) -> str:
    """The token in *text*, copied alone or with a few words about it, or
    ""."""
    if len(text) > 300:
        return ""
    found = set(_TOKEN_RE.findall(text))
    return found.pop() if len(found) == 1 else ""


def token_problem(token: str) -> str:
    """Try *token* on CourtListener and say what is wrong with it, if
    anything.  Called on a worker thread.  Asking what the account has used
    needs a token and counts against none of its limits."""
    try:
        CourtListenerClient(api_token=token, timeout=15).api_usage()
        return ""
    except CourtListenerError as exc:
        if exc.status_code in (401, 403):
            return "CourtListener rejected that token — check for a typo."
        return f"CourtListener returned HTTP {exc.status_code}."
    except Exception:
        return "Couldn't reach CourtListener to check the token."


def _copies_made(window: tk.Misc):
    """What changes when something is copied, cheaply asked: Windows counts
    copies; elsewhere None."""
    if sys.platform != "win32":
        return None
    try:
        import ctypes
        return ctypes.windll.user32.GetClipboardSequenceNumber()
    except Exception:
        return None


def _clipboard(window: tk.Misc) -> str:
    try:
        return window.clipboard_get()
    except (tk.TclError, UnicodeError):
        return ""                   # empty, a picture, or held by a program


class TokenWatch:
    """Looks out for a token being copied while *window* is open, and gives
    each new one to *found*.  What was copied before is left alone, and
    nothing copied that is not a token is kept or used."""

    def __init__(self, window: tk.Misc, found: Callable[[str], None]) -> None:
        self._window = window
        self._found = found
        self._copies = _copies_made(window)
        self._last = token_in(_clipboard(window))
        self._look_again()

    def _look_again(self) -> None:
        try:
            self._window.after(_LOOK_EVERY_MS, self._look)
        except tk.TclError:
            pass

    def _look(self) -> None:
        try:
            if not self._window.winfo_exists():
                return
        except tk.TclError:
            return
        copies = _copies_made(self._window)
        if copies is None or copies != self._copies:
            self._copies = copies
            token = token_in(_clipboard(self._window))
            if token and token != self._last:
                self._last = token
                self._found(token)
        self._look_again()
