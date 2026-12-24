"""Which of a lead opinion is the court's, and which speaks for only some of
the judges who agreed on the judgment.

An opinion says so where it begins: "JUSTICE KENNEDY announced the judgment of
the Court and delivered an opinion, in which …" is a plurality's throughout;
"… delivered the opinion of the Court with respect to Parts I and II-A, and an
opinion with respect to Part II-B, …" is one in Part II-B alone.  The Part a
passage is in is told by the headings before it.  Those are lost from many
scanned texts ("hH" for "II"), so a passage is said to be a plurality's only
where every Part it may be in is.
"""

from __future__ import annotations

import bisect
import re
from dataclasses import dataclass, field
from functools import cached_property
from typing import Callable, Optional

#: How far into the opinion its opening may run, and into a text whose
#: beginning is not marked.
_OPENING = 1800
_UNMARKED = 40_000

_ROMANS = {}
for _n in range(1, 31):
    _left, _text = _n, ""
    for _value, _letters in ((10, "X"), (9, "IX"), (5, "V"), (4, "IV"),
                             (1, "I")):
        while _left >= _value:
            _text, _left = _text + _letters, _left - _value
    _ROMANS[_text] = _n

#: "II", "V-A", "IV–B–1", "VI-D-iii".
_PART = (r"(?-i:[IVX]+(?:\s?[-–—]\s?[A-Z](?![a-hj-uwyz])(?:\s?[-–—]\s?\d+)?"
         r"(?:\s?[-–—]?\s?[ivx]+)?)?)(?![\w'’])")
_PARTS = (rf"((?:Parts?\s+)?{_PART}(?:(?:\s*[,;&]\s*|\s+)(?:and\s+|through\s+)?"
          rf"(?:in\s+)?(?:Parts?\s+)?{_PART})*)")
_AS_TO = r"(?:with\s+respect\s+to|as\s+to|in|for)"
_JUDGMENT = (r"announced\s+the\s+(?:[\w’']+\s+(?:and\s+)?)?judgment\s+of\s+the"
             r"\s+court|announced\s+the\s+court[’']s\s+judgment")
_ANNOUNCED_RE = re.compile(
    rf"\b(?:{_JUDGMENT})|\bjudgment\s+of\s+the\s+court,?\s+and\s+(?:an\s+)?"
    r"opinion\s+of\s[^;]{3,160}?\bannounced\s+by\b", re.I)
_COURTS = (r"\bopinion\s+(?:of\s+the|for\s+(?:the|a\s+unanimous))\s+"
           r"(?:unanimous\s+)?court\s*,?\s*")
_COURTS_RE = re.compile(_COURTS, re.I)
_COURTS_PARTS_RE = re.compile(rf"{_COURTS}{_AS_TO}\s+{_PARTS}", re.I)
_BUT_RE = re.compile(
    rf"{_COURTS}(?:(?:except|other\s+than|but\s+not)\s+(?:{_AS_TO}\s+)?|"
    rf"{_AS_TO}\s+all\s+(?:but|except)\s+(?:{_AS_TO}\s+)?){_PARTS}", re.I)
_OTHERS_RE = re.compile(rf"\ban\s+opinion\s*,?\s*{_AS_TO}\s+{_PARTS}", re.I)
#: "delivered an opinion, Parts I and II of which were for the Court".
_COURTS_OWN_RE = re.compile(
    rf"{_PARTS}\s+of\s+which\s+(?:was|were|is|are)\s+(?:for\s+the\s+court|"
    r"the\s+opinion\s+of\s+the\s+court)", re.I)
_OF_COURT_RE = re.compile(rf"{_COURTS}|\bfor\s+the\s+court\b", re.I)
#: What a line that says who wrote it opens with: a list of the writings, or
#: the opinion itself.
_BYLINE_RE = re.compile(
    rf"(?im)^[^\n]{{0,160}}?(?:\bJJ?\.\s*,?|\bjustice\s[^\n]{{2,60}}?)\s*,?\s+"
    rf"(?:{_JUDGMENT})")

_HEADING_RE = re.compile(
    r"(?m)^[ \t*_\[]*(?:\*\d+[ \t]+)?(?:Part\s+)?([IVX]{1,6}|[A-Z]|\d)"
    r"(?:[ \t]*[.\])]?[ \t]*$|\.[ \t]+(?=[A-Z“\"]))")


def _path(written: str) -> tuple:
    """"IV–B–1" as (4, 2, 1); () for what is no Part."""
    # "VI-Div" is VI-D-iv, its second dash lost.
    written = re.sub(r"(?<=[-–—][A-Z])(?=[ivx])", "-", written.strip())
    roman, *rest = re.split(r"\s?[-–—]\s?", written)
    if roman not in _ROMANS:
        return ()
    path = [_ROMANS[roman]]
    for each in rest:
        path.append(int(each) if each.isdigit() else
                    _ROMANS.get(each.upper(), 0) if each.islower() else
                    ord(each) - ord("A") + 1)
    return tuple(path)


def _written(path: tuple) -> str:
    roman = next(text for text, n in _ROMANS.items() if n == path[0])
    return "–".join([roman, *(chr(64 + n) if i == 0 else str(n)
                              for i, n in enumerate(path[1:]))])


def _ranges(written: str) -> list:
    """The Parts a list names, each as (the first, the last)."""
    out, through = [], False
    for m in re.finditer(rf"(through)|({_PART})", written, re.I):
        if m[1]:
            through = True
            continue
        path = _path(m[2])
        if path:
            if through and out:
                out[-1] = out[-1][0], path
            else:
                out.append((path, path))
        through = False
    return out


@dataclass
class Lead:
    """How far a lead opinion speaks for the court."""

    #: The Parts that do, and those that do not, as (first, last).
    courts: list = field(default_factory=list)
    others: list = field(default_factory=list)
    #: None of it does.
    whole: bool = False
    #: Whether the Parts in neither list do; None where that isn't said.
    rest: Optional[bool] = None

    def is_courts(self, path: tuple) -> Optional[bool]:
        """Whether the Part *path* is the court's; None if that isn't said."""
        best, answer = -1, None
        for ranges, theirs in ((self.courts, True), (self.others, False)):
            for first, last in ranges:
                if first <= path and (path <= last
                                      or path[:len(last)] == last):
                    if len(first) > best:
                        best, answer = len(first), theirs
        if answer is None and not any(
                first[:len(path)] == path
                for first, _last in self.courts + self.others):
            return self.rest
        return answer


def read_opening(text: str) -> Optional[Lead]:
    """What the opening *text* of a lead opinion says of it; None where it is
    the court's, as most are, or does not say."""
    # Star pages may come in the middle of it: "the judgment of *681 the …".
    text = re.sub(r"\s+", " ", re.sub(r"\*\d+\b", " ", text))
    lead = Lead(others=[each for m in _OTHERS_RE.finditer(text)
                        for each in _ranges(m[1])])
    lead.courts = [each for m in _COURTS_PARTS_RE.finditer(text)
                   for each in _ranges(m[1])]
    if lead.courts:
        return lead if lead.others else None
    but = _BUT_RE.search(text)
    if but:
        return Lead(others=_ranges(but[1]), rest=True)
    announced = _ANNOUNCED_RE.search(text)
    own = _COURTS_OWN_RE.search(text)
    if announced and own:
        return Lead(courts=_ranges(own[1]), rest=False)
    if announced and not _OF_COURT_RE.search(
            text[announced.end():announced.end() + 600]):
        return Lead(whole=True)
    return None


class Pluralities:
    """Of the *text* of a case, what is a plurality's.  *parts* are where its
    writings begin, as ``(place, kind, label)``; *mark_of* answers, for a
    place in a footnote, ``(where it is called or None,)``, and None for any
    other."""

    def __init__(self, text: str, parts: list,
                 mark_of: Callable = lambda _place: None,
                 lead: Optional[Lead] = None) -> None:
        """*lead* is what the opening says, where *text* may lack it."""
        self._text, self._parts, self._mark_of = text, parts, mark_of
        self._start = next((start for start, kind, _label in parts
                            if kind == "majority"), None)
        if lead is not None:
            self.lead = lead

    @cached_property
    def lead(self) -> Optional[Lead]:
        text, start = self._text, self._start
        if start is not None:
            opening = text[start:start + _OPENING]
            if _COURTS_RE.search(opening[:400]) or _ANNOUNCED_RE.search(
                    re.sub(r"\s+", " ", opening[:600])):
                return read_opening(opening)
        # The list of who wrote what, after the syllabus.
        head = text[:start if start is not None else _UNMARKED]
        said = _BYLINE_RE.search(head)
        return read_opening(head[said.start():said.start() + _OPENING]) \
            if said else None

    def part(self, place: int) -> Optional[str]:
        """The Part that *place* is in, or "" for the opinion as a whole, if
        that is a plurality's ("?" for one or another of those that are);
        None if it is the court's, another writer's, or it cannot be told."""
        lead = self.lead
        if lead is None or self._kind_at(place) not in ("majority", ""):
            return None
        if lead.whole:
            return ""
        called = self._mark_of(place)
        if called is not None:
            if called[0] is None:
                return None
            place = called[0]
        i = bisect.bisect_right(self._headings, (place, (99,))) - 1
        if i < 0:
            return None
        named = lead.courts + lead.others
        paths = [path for _place, path in self._headings[i:]]
        here = paths[0]
        # The last Part there is, and the next whose heading was found.
        end = (max(last[0] for _first, last in named) + 1,)
        after = paths[1] if len(paths) > 1 else end
        roman = next((path for path in paths if path[0] > here[0]), end)
        # Those whose headings were lost before the next may be where it is;
        # and an "A" after a lost "III" was taken for II's.
        maybe = {here} | {(n,) for n in range(here[0] + 1, roman[0])}
        maybe |= {first for first, _last in named if here < first < after
                  or here[0] < first[0] < roman[0]}
        if any(lead.is_courts(path) is not False for path in maybe):
            return None
        return _written(here) if len(maybe) == 1 else "?"

    def _kind_at(self, place: int) -> str:
        i = bisect.bisect_right([p[0] for p in self._parts], place) - 1
        return self._parts[i][1] if i >= 0 else ""

    @cached_property
    def _headings(self) -> list:
        """The headings of the lead opinion's Parts, as (place, path): of the
        lines that may be one, those that follow on."""
        text, start = self._text, self._start or 0
        end = next((at for at, kind, _label in self._parts
                    if at > start and kind != "majority"), len(text))
        out: list = []
        path: tuple = ()
        for m in _HEADING_RE.finditer(text, start, end):
            if self._mark_of(m.start()) is not None:
                continue
            new = _next_heading(path, m[1])
            if new:
                path = new
                out.append((m.start(), path))
        return out


def of(copy) -> Pluralities:
    """The :class:`Pluralities` of *copy* (a quote_match.Copy), read once."""
    def mark_of(place: int) -> Optional[tuple]:
        note = copy.note_at(place)
        return (note.mark,) if note is not None else None

    if copy.pluralities is None:
        copy.pluralities = Pluralities(copy.text, copy.parts, mark_of)
    return copy.pluralities


def lead_of(parts) -> Optional[Lead]:
    """What the opening of an opinion in *parts* (google_scholar.OpinionPart)
    says of its lead opinion (see :func:`read_opening`)."""
    pieces, starts, length = [], [], 0
    for part in parts:
        starts.append((length, part.kind, part.label))
        text = "".join(block.text() + "\n" for block in part.blocks)
        pieces.append(text)
        length += len(text)
        if part.kind == "majority":
            break
    return Pluralities("".join(pieces), starts).lead


def _next_heading(path: tuple, written: str) -> tuple:
    """What the heading *written* is after *path*: (2, 1) and "B" make
    (2, 2); () where it does not follow."""
    found = []
    if written in _ROMANS:
        n = _ROMANS[written]
        # Some may have been lost on the way.
        if n > (path[0] if path else 0) and n - (path[0] if path else 0) <= 6:
            found.append((n - (path[0] if path else 0), (n,)))
    if path and len(written) == 1 and written.isalpha():
        n = ord(written) - 64
        before = path[1] if len(path) > 1 else 0
        if 0 < n - before <= 2:
            found.append((n - before - 0.5, (path[0], n)))
    if len(path) > 1 and written.isdigit():
        before = path[2] if len(path) > 2 else 0
        if 0 < int(written) - before <= 2:
            found.append((int(written) - before, (*path[:2], int(written))))
    return min(found)[1] if found else ()


__all__ = ["Lead", "Pluralities", "lead_of", "of", "read_opening"]
