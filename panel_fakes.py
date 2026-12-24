"""Stand-ins for what the side panel's views are given (tests only)."""

from types import SimpleNamespace
from unittest.mock import Mock

from panel_views import CaseWindow, OpenCase


class Now:
    """A thread that runs its target at start()."""

    def __init__(self, target=None, daemon=None, **_kw):
        self.target = target

    def start(self):
        self.target()


class FakePanel:
    """A side panel that keeps what it is given.  *view* is the view it is
    set to."""

    def __init__(self):
        self.view = None
        self.title = ""
        self.lines = []
        self.shown = []         # each (title, lines), in order

    def show(self, title, lines):
        self.title, self.lines = title, lines
        self.shown.append((title, lines))


def window_around(case=None, *, app=None, filing=None, post=None):
    """The window a panel is in, showing *case*."""
    case = case or OpenCase()
    return CaseWindow(
        app=app, window="the window", case=lambda: case,
        filing=lambda: case.item if filing is None else filing,
        post=post or (lambda fn, *args: fn(*args)), status=Mock())


def app_with_token(token="secret"):
    return Mock(_token_var=SimpleNamespace(get=lambda: token))
