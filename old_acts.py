"""Read citations to the English statutes by reign and chapter: "13 Eliz. 1,
c. 5", "31 Car. II, ch. 2 (1679)", "1 W. & M., Sess. 2, c. 2".

An act is one chapter of the statute made in a session of Parliament, and the
session is named for the year of the reign it sat in — or the two, "13 & 14
Car. 2", when it ran from one into the next.  The acts to 1800 are in the
volumes of Ruffhead's Statutes at Large (see :mod:`old_books`, which says
where each begins); the later ones, and those of any king after George III,
are not looked for.

A session goes by one number, which an act's spec keeps as its volume: the
reign's place in `REIGNS`, the year in two digits, whether it ran into the
next, and which statute or session of that year it was.
"""

from __future__ import annotations

import re
from typing import Callable, Iterator, NamedTuple


class Reign(NamedTuple):
    #: How the Bluebook has it.
    label: str
    #: The name as it is written, without its number.
    name: str
    #: That number, 0 for a name only one has had.
    number: int
    #: The year its first year began, and how many there were.
    began: int
    years: int


_HENRY = r"(?:Hen(?:ry|\.)?|H\.)"
_EDWARD = r"(?:Edw?(?:ard|\.)?|E\.)"
_RICHARD = r"(?:Rich?(?:ard|\.)?|R\.)"
_JAMES = r"(?:Jac(?:obi|\.)?|Ja(?:me)?s?\.?)"
_CHARLES = r"(?:Car(?:oli|\.)?|Cha?(?:rle|a)?s?\.?)"
_WILLIAM = r"(?:W(?:il|ill)?(?:iam)?m?\.?|Gul\.)"
_GEORGE = r"(?:Geo(?:rge|\.)?|G\.)"
_MARY = r"M(?:ar(?:y|iae|\.)?)?\.?"

#: In order, for a session's number is by its place here.
REIGNS = (
    Reign("Hen. 3", _HENRY, 3, 1216, 57), Reign("Edw. 1", _EDWARD, 1, 1272, 35),
    Reign("Edw. 2", _EDWARD, 2, 1307, 20), Reign("Edw. 3", _EDWARD, 3, 1327, 51),
    Reign("Rich. 2", _RICHARD, 2, 1377, 23), Reign("Hen. 4", _HENRY, 4, 1399, 14),
    Reign("Hen. 5", _HENRY, 5, 1413, 10), Reign("Hen. 6", _HENRY, 6, 1422, 39),
    Reign("Edw. 4", _EDWARD, 4, 1461, 23), Reign("Rich. 3", _RICHARD, 3, 1483, 3),
    Reign("Hen. 7", _HENRY, 7, 1485, 24), Reign("Hen. 8", _HENRY, 8, 1509, 38),
    Reign("Edw. 6", _EDWARD, 6, 1547, 7), Reign("Mary", _MARY, 0, 1553, 2),
    Reign("Phil. & M.", r"P(?:h(?:il(?:ip|\.)?)?)?\.? ?(?:&|and) ?" + _MARY, 0, 1554, 6),
    Reign("Eliz.", r"El(?:iz(?:abeth|\.)?)?\.?", 1, 1558, 45),
    Reign("Jac. 1", _JAMES, 1, 1603, 23), Reign("Car. 1", _CHARLES, 1, 1625, 17),
    Reign("Car. 2", _CHARLES, 2, 1649, 37), Reign("Jac. 2", _JAMES, 2, 1685, 4),
    Reign("W. & M.", _WILLIAM + r" ?(?:&|and) ?" + _MARY, 0, 1689, 6),
    Reign("Will. 3", _WILLIAM, 3, 1689, 14),
    Reign("Ann.", r"Anne?\.?", 0, 1702, 13), Reign("Geo. 1", _GEORGE, 1, 1714, 13),
    Reign("Geo. 2", _GEORGE, 2, 1727, 34), Reign("Geo. 3", _GEORGE, 3, 1760, 41),
)

_ROMAN = {"I": 1, "II": 2, "III": 3, "IV": 4, "V": 5, "VI": 6, "VII": 7, "VIII": 8}
_NUMBER = r"(?:VIII|VII|VI|IV|V|III|II|I|[1-8])"
_NTH = r"(?:st|nd|rd|th|d)?"
_PART = (r"(?:(?:St(?:at)?|st(?:at)?|[Ss]ess)\.? ?(?P<part>[1-6]|I{1,3}|IV|V)"
         r"|(?P<nth>[1-6])(?:st|nd|rd|th|d)\.? [Ss]ess(?:ion|\.)?)")
_ACT_RE = re.compile(
    r"(?<![\w.$§-])(?P<y1>\d{1,2})" + _NTH + r"(?: ?(?:&|and|-|–) ?(?P<y2>\d{1,2})" + _NTH + r")? "
    r"(?P<king>" + "|".join(dict.fromkeys(
        "(?:" + r.name + ")" for r in sorted(REIGNS, key=lambda r: "&" not in r.name)))
    + r"|(?P<same>[Ii]d\.)"
    + r")(?:,? ?(?:the )?(?P<number>" + _NUMBER + r")\b\.?)?"
    r"(?:[\s,]{1,2}\(?" + _PART + r"\)?)?[\s,]{0,2}"
    r"(?:ch?(?:ap)?(?:ter|s)?|C(?:h(?:ap)?)?)\b\.? ?(?P<ch>\d{1,3}|[ivxl]{1,7}\b|[IVXL]{1,7}\b)(?![\d])")
#: An act of a colony's, or a state's revisal of one of these.
_COLONY_RE = re.compile(
    r"[^()]{0,40}\([^()]{0,25}\b(?:Va|Virginia|Mass|Pa|N\. ?[CHJY]|Md|Conn|Del|R\. ?I|S\. ?C|Ga)\b")
_AFTER_RE = re.compile(r"[^()]{0,50}?\((?P<year>1[1-8]\d\d)\b")
ANY_RE = re.compile(r"\d (?:Hen|H\.|Ed|E[l.]|R|Ja|C|W|Gul|Geo|G\.|Ann|M|P)")


def _roman(text: str) -> int:
    values = [{"i": 1, "v": 5, "x": 10, "l": 50}[c] for c in text.lower()]
    return sum(-v if v < max(values[i:]) else v for i, v in enumerate(values))


def session(reign: int, year: int, both: bool = False, part: int = 0) -> int:
    """The number a session goes by."""
    return ((reign + 1) * 100 + year) * 100 + 10 * both + part


def label(number: int) -> str:
    """"13 & 14 Car. 2", "1 W. & M., stat. 2"."""
    head, rest = divmod(number, 100)
    reign, year = divmod(head, 100)
    both, part = divmod(rest, 10)
    if not 0 < reign <= len(REIGNS):
        return ""
    return (f"{year}" + (f" & {year + 1}" if both else "") + " "
            + REIGNS[reign - 1].label + (f", stat. {part}" if part else ""))


def _reigns(name: str, number: str) -> "list[int]":
    """The reigns "Car." "II" may be: one, but for "Will. & Mary" and the
    like, and none where a later sovereign is meant."""
    n = _ROMAN.get(number) or int(number or 0)
    return [i for i, r in enumerate(REIGNS)
            if re.fullmatch(r.name, name) and (
                n == r.number or not n and r.label == "Eliz.")]


def iter_acts(text: str, held: "Callable[[int, int], bool]",
              ) -> "Iterator[tuple[int, int, int, int]]":
    """Each act cited in *text* (its white space single) whose place is known
    by *held*, as ``(start, end, session, chapter)``.

    A session is often cited by one of its two years, "14 Car. 2" for "13 &
    14", and a year's second statute without saying so; where more than one
    act answers, none is taken.  "2 & 3 id., c. 10" is of the reign cited
    just before."""
    last, ended = -1, 0
    for m in _ACT_RE.finditer(text):
        chapter = int(m["ch"]) if m["ch"].isdigit() else _roman(m["ch"])
        first, second = int(m["y1"]), int(m["y2"] or 0)
        if second and second != first + 1:
            continue
        said = m["part"] or m["nth"] or ""
        part = _ROMAN.get(said) or int(said or 0)
        if _COLONY_RE.match(text, m.end()):
            continue
        after = _AFTER_RE.match(text, m.end())
        year = int(after["year"]) if after else 0
        reigns = ([last] if last >= 0 and m.start() - ended < 120 else []
                  ) if m["same"] else _reigns(m["king"], m["number"] or "")
        last, ended = reigns[0] if reigns else -1, m.end()
        for reign in reigns:
            r = REIGNS[reign]
            if not 0 < first <= r.years:
                continue
            if year and not -1 <= year - (r.began + first - 1) <= 2:
                continue            # of a colony's assembly, or misprinted
            pairs = [(first - 1, True), (first, True)]
            if r.label == "Will. 3":
                pairs = [(first, True)]     # by the first: "12 Will. 3, c. 2"
            act = 0
            for sittings in ([[(first, True)]] if second else [[(first, False)], pairs]):
                found = [n for n in (session(reign, y, both, p)
                                     for y, both in sittings for p in (
                    (part, 0) if part == 1 else (part,) if part else range(7)))
                    if held(n, chapter)]
                if r.label == "W. & M." and first == 1 and chapter == 2 and not part:
                    found = found[-1:]          # the Bill of Rights
                if found:
                    act = found[0] if len(found) == 1 else 0
                    break
            if act:
                yield m.start(), m.end(), act, chapter
                break
