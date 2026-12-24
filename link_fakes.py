"""The links of an opinion, and what follows them, as the tests need them:
with no window, and nothing asked of anyone.  Used by the tests only."""

from __future__ import annotations

from types import SimpleNamespace
from unittest import mock

from link_follower import LinkFollower
from opinion_links import OpinionLinks


class TextStub:
    """Just enough of a Tk Text to put an opinion's words in: what was added,
    and with which tags."""

    def __init__(self) -> None:
        self.runs: list = []

    def insert(self, _index, text, tags=()) -> None:
        self.runs.append((text, tuple(tags)))

    def index(self, _spec) -> str:
        return f"1.{sum(len(text) for text, _tags in self.runs)}"

    def tag_bind(self, *_args, **_kwargs) -> None:
        pass

    def tag_add(self, *_args) -> None:
        pass


def links(text=None, *, follow=None, mark_of=None) -> OpinionLinks:
    """An opinion's links, in the text widget *text* or a stand-in."""
    return OpinionLinks(TextStub() if text is None else text,
                        follow or mock.Mock(), mock.Mock(),
                        mark_of or (lambda _block: ""))


def one_link(action: tuple, words: str = "") -> SimpleNamespace:
    """The links of an opinion that has but one, "lnk1", of these *words*."""
    return SimpleNamespace(actions={"lnk1": action}, words=lambda _tag: words)


def follower(app=None, *, scholar=None, client=None, year: str = "",
             at_once: bool = False) -> LinkFollower:
    """A follower whose *app* finds no scan of a case, and has these: Google
    Scholar's fetcher and CourtListener's client.  What it hands the Tk thread
    is kept by the mock ``_post``, or done *at_once*."""
    if app is None:
        app = mock.Mock()
        app._scholar = app._get_scholar.return_value = scholar
        app._get_client.return_value = client
        app.open_cited_case_pdf.return_value = False
        app.claim_text_load.return_value = None
    win = mock.Mock()
    return LinkFollower(
        app, win, mock.Mock(),
        post=(lambda fn, *args: fn(*args)) if at_once else mock.Mock(),
        parent=lambda: win, say=mock.Mock(), citing=lambda: {"year": year},
        open_authority=mock.Mock(return_value=False),
        open_reader=mock.Mock())
