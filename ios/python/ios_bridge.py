"""How the iPhone app calls mobile_app.py, the Android app's own.

The app has one way in, :func:`call`, which takes a function's name and its
arguments as JSON and answers with JSON.  What mobile_app calls back (a
listener, a search's sink, the web view for Google Scholar) goes out through
``_getcases``, a module PythonBridge.m makes."""

from __future__ import annotations

import json
import os
import traceback

import _getcases

mobile_app = None


class _Web:
    """As the Android app's ScholarWeb."""

    def fetch(self, url: str, solve: bool) -> str:
        return _getcases.fetch(url, solve)


class _Teller:
    """A listener or a sink: what is called on it is told to the app under the
    *token* of the call it was given to."""

    def __init__(self, token: int) -> None:
        self._token = token

    def __getattr__(self, what: str):
        if what.startswith("_"):
            raise AttributeError(what)
        return lambda *said: _getcases.tell(self._token, what,
                                            json.dumps(said))


def start(home: str) -> None:
    """Keep everything in *home*: the folder iOS calls the app's home cannot
    be written to.  Only Python is told so, not the process, whose own HOME
    WebKit finds its files by."""
    os.environ._data[os.environ.encodekey("HOME")] = os.fsencode(home)


def call(name: str, arguments: str, token: int) -> str:
    """{"value": what mobile_app's *name* answers}, or {"error"}.  A call with
    a *token* is given a listener last."""
    global mobile_app
    try:
        if mobile_app is None:
            import mobile_app as module
            mobile_app = module
        if name == "start":
            return json.dumps({"value": mobile_app.start(_Web())})
        given = json.loads(arguments)
        if token:
            given.append(_Teller(token))
        return json.dumps({"value": getattr(mobile_app, name)(*given)})
    except Exception as exc:
        traceback.print_exc()
        return json.dumps({"error": str(exc) or type(exc).__name__})
