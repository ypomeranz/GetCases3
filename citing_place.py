"""Where in an opinion another case is cited.

A case opened from the list of those citing another is wanted for what it says
of that one, so it opens there.  The row clicked quotes the passage; where it
quotes none, or the text has it otherwise, the place is where the case is
first cited, or else first named.

A click can open the case by many ways, and as its scan or its text.
:func:`seek` notes the place when a row is clicked, and the window the case
opens in asks for it by what it knows of the case (:func:`sought`).
"""

from __future__ import annotations

import bisect
import re
import threading
import time
import urllib.parse
from typing import Iterable, Optional

import quote_match
from case_treatment import NamedCase

#: The fewest words of a passage that tell it from others.
_TELLING = 5
_CUT_RE = re.compile(r"(?:\.\s?){3,4}|…")


class CitingPlace:
    """Where an opinion cites the case *named*, as far as a row's *passage*
    shows: ``[(words, whether they name it)]``."""

    def __init__(self, passage: Iterable, named: NamedCase) -> None:
        self.passage = [(str(words), bool(hit)) for words, hit in passage]
        self.named = named

    def _pieces(self) -> "list[str]":
        """What the passage quotes, a stretch at a time, those naming the case
        first."""
        pieces: list = [["", 0]]
        for words, hit in self.passage:
            for i, stretch in enumerate(_CUT_RE.split(words)):
                if i:
                    pieces.append(["", 0])
                pieces[-1][0] += stretch
                pieces[-1][1] += len(stretch.strip()) if hit else 0
        telling = [(words.strip(), hits) for words, hits in pieces
                   if len(quote_match.words_of(words)) >= _TELLING]
        return [words for words, _hits in sorted(
            telling, key=lambda piece: -min(piece[1], 1))]

    def find(self, text: str, body: int = 0) -> "Optional[tuple[int, int]]":
        """Where in *text* it is, as ``(start, end)``, or None.  *body* is
        where the opinion itself begins, after its caption and syllabus."""
        copy = quote_match.Copy("", text, parts=[(0, "header", ""),
                                                 (body, "", "")])
        for piece in self._pieces():
            found = quote_match.find(piece, copy)
            if found is not None:
                return found.start, found.end
        return self._first_mention(text, body)

    def _first_mention(self, text: str, body: int
                       ) -> "Optional[tuple[int, int]]":
        # A scan's lines end with more than one character.
        words = list(re.finditer(r"\S+", text))
        starts, length = [], 0
        for word in words:
            starts.append(length)
            length += len(word[0]) + 1

        def spot(at: int) -> int:
            word = bisect.bisect_right(starts, at) - 1
            return words[word].start() + at - starts[word]

        found = [(m.lastgroup != "full", spot(m.start()) < body, m)
                 for m in self.named.mentions(" ".join(w[0] for w in words))]
        if not found:
            return None
        mention = min(found, key=lambda one: one[:2])[2]
        return spot(mention.start()), spot(mention.end() - 1) + 1


# ---------------------------------------------------------------------------
# From the click to the window
# ---------------------------------------------------------------------------

#: How long a case may take to open, in seconds.
_LASTS_S = 300
_seeking: list = []         # [(when, keys, place)]
_lock = threading.Lock()


def _keys(url: str, item: "Optional[dict]", cites: Iterable) -> set:
    """What a case may be known by."""
    item = item or {}
    keys = {re.sub(r"[^a-z0-9]", "", str(cite or "").lower())
            for cite in (*cites, *(item.get("citation") or []))}
    if "scholar" in (url or ""):
        asked = urllib.parse.parse_qs(urllib.parse.urlsplit(url).query)
        keys.update(f"scholar:{one}" for one in asked.get("case", ()))
    if item.get("cluster_id"):
        keys.add(f"cluster:{item['cluster_id']}")
    return keys - {""}


def seek(place: CitingPlace, *, url: str = "", item: "Optional[dict]" = None,
         cites: Iterable = ()) -> None:
    """The case at *url*, CourtListener's *item* or one of *cites* is being
    opened, to be shown at *place*."""
    with _lock:
        _seeking[:] = [one for one in _seeking[-7:]
                       if time.monotonic() - one[0] < _LASTS_S]
        _seeking.append((time.monotonic(), _keys(url, item, cites), place))


def sought(*, url: str = "", item: "Optional[dict]" = None,
           cites: Iterable = ()) -> Optional[CitingPlace]:
    """The place the case is to be shown at, if it was opened for one: told
    once, to the window it opens in."""
    keys = _keys(url, item, cites)
    with _lock:
        for one in reversed(_seeking):
            if one[1] & keys and time.monotonic() - one[0] < _LASTS_S:
                _seeking.remove(one)
                return one[2]
    return None
