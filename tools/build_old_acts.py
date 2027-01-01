"""Find where each act is in the scans of Ruffhead's Statutes at Large, for
``build_old_books.py`` to write beside the pages of the other books.

The head of each leaf gives the year of the reign in Latin, the chapters on
it, and the year of our Lord: "112   C. 25.  Anno vicesimo primo Jacobi I.
A. D. 1623".  The Archive reads the long s as an f and worse, so each leaf is
given the session its words are nearest to, in the order the sessions sat;
and within a session its chapters only rise.  There are two scans of each of
the first nine volumes, and a chapter is where either puts it: where they
disagree, it is where more of the leaves say.
"""

import functools
import re
import statistics
import sys
from difflib import SequenceMatcher
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import old_acts                                                     # noqa: E402

_GREAT = "bim_eighteenth-century_public-general-acts-co_great-britain_{}"

#: Each volume: its scans, the better read first, and the reign and the year
#: of it that the volume begins and ends with.
SCANS = {
    1: (("statutesatlargef01grea", _GREAT.format("1763_1")), ("Hen. 3", 9), ("Hen. 6", 39)),
    2: (("statutesatlargef02grea", _GREAT.format("1763_2")), ("Edw. 4", 1), ("Eliz.", 43)),
    3: (("statutesatlargef03grea", _GREAT.format("1763_3")), ("Jac. 1", 1), ("Will. 3", 9)),
    4: (("statutesatlargef04grea", _GREAT.format("1763_4")), ("Will. 3", 10), ("Ann.", 13)),
    5: (("statutesatlargef05grea", _GREAT.format("1763_5")), ("Geo. 1", 1), ("Geo. 2", 2)),
    6: (("statutesatlargef06grea", _GREAT.format("1764_6")), ("Geo. 2", 3), ("Geo. 2", 19)),
    7: (("statutesatlargef07grea", _GREAT.format("1764_7")), ("Geo. 2", 20), ("Geo. 2", 29)),
    8: (("statutesatlargef08grea", _GREAT.format("1764_8")), ("Geo. 2", 30), ("Geo. 3", 2)),
    9: (("statutesatlargef09grea", _GREAT.format("1765_9")), ("Geo. 3", 3), ("Geo. 3", 5)),
    10: ((_GREAT.format("1771_10"),), ("Geo. 3", 5), ("Geo. 3", 10)),
    11: ((_GREAT.format("1774_11"),), ("Geo. 3", 11), ("Geo. 3", 13)),
    12: ((_GREAT.format("1776_12"),), ("Geo. 3", 14), ("Geo. 3", 16)),
    13: ((_GREAT.format("1780_13"),), ("Geo. 3", 17), ("Geo. 3", 20)),
    14: ((_GREAT.format("1786_14"),), ("Geo. 3", 21), ("Geo. 3", 25)),
    15: ((_GREAT.format("1789_15"),), ("Geo. 3", 26), ("Geo. 3", 29)),
    16: ((_GREAT.format("1794_16"),), ("Geo. 3", 30), ("Geo. 3", 34)),
    17: ((_GREAT.format("1798_17"),), ("Geo. 3", 35), ("Geo. 3", 38)),
    18: ((_GREAT.format("1800_18"),), ("Geo. 3", 39), ("Geo. 3", 41)),
}

#: The sessions that ran from one year of a reign into the next, by the first;
#: and, of the reigns that had them, the years that had another besides.
RAN_ON = {"Hen. 8": (14, 34), "Edw. 6": (2, 3, 5), "Phil. & M.": (1, 2, 4),
          "Car. 2": (13, 16, 18, 19, 22), "W. & M.": (4, 5, 6),
          "Will. 3": (7, 8, 9, 10, 11, 12, 13), "Ann.": (2, 3)}
WITHIN = {"Hen. 8": {*range(1, 14), *range(21, 34), 35, 37}, "Edw. 6": {1, 7},
          "Phil. & M.": set(), "W. & M.": {1, 2, 3}, "Will. 3": set(),
          "Ann.": {1, *range(4, 14)},
          "Car. 2": {12, 13, 15, 16, 17, 18, 19, 20, 22, 25, 29, 30, 31, 32}}

# -- Reading the head of a leaf ------------------------------------------------

_UNITS = "primo secundo tertio quarto quinto sexto septimo octavo nono".split()
_WORDS = {**{w: i + 1 for i, w in enumerate(_UNITS)}, "decimo": 10, "undecimo": 11,
          "duodecimo": 12, "vicesimo": 20, "vigesimo": 20, "tricesimo": 30,
          "trigesimo": 30, "quadragesimo": 40, "quinquagesimo": 50}
_KINGS = {"Hen": "henrici", "Edw": "edwardi", "Rich": "ricardi", "Mary": "mariae",
          "Phil": "philippi", "Eliz": "elizabethae", "Jac": "jacobi", "Car": "caroli",
          "W": "gulielmi", "Will": "gulielmi", "Ann": "annae", "Geo": "georgii"}
_VOCABULARY = [*_WORDS, *sorted(set(_KINGS.values())), "anno", "reginae", "regis",
               "statute"]


@functools.lru_cache(None)
def _word(said: str) -> str:
    """The word of a head that *said*, as it was read, is nearest to."""
    said = said.lower().replace("ſ", "s").replace("æ", "ae").replace("vv", "w")
    if len(said) < 4:
        return ""
    likeness, word = max((SequenceMatcher(None, said, w).ratio(), w) for w in _VOCABULARY)
    return word if likeness >= .72 else ""


def _head(text: str) -> str:
    lines = [line for line in text.split("\n") if line.strip()]
    return re.sub(r"\s+", " ", " ".join(lines[:5]))[:200]


def _reading(head: str) -> tuple:
    """What a head says: the years of the reign, the king, his number, the
    year of our Lord."""
    lord = re.search(r"\b1[2-8]\s?\d\s?\d\b", head)
    years: list = []
    king, number, year = "", 0, 0
    words = re.findall(r"&|[^\W\d_]+(?:-[^\W\d_]+)?", head)
    for i, said in enumerate(words):
        word = _word(said)
        if word in _KINGS.values():
            if king == "gulielmi" and word == "mariae":
                king = "gulielmi & mariae"
            elif not king:
                king = word
                if i + 1 < len(words) and re.fullmatch("[IVXivx]{1,4}", words[i + 1]):
                    number = old_acts._roman(words[i + 1])
        elif king:
            continue
        elif word in _WORDS:
            n = _WORDS[word]
            if not year and years and n < 10 < years[-1] and n == years[-1] % 10 + 1:
                n += years[-1] // 10 * 10       # "decimo tertio & quarto"
            year = year + n if year and not year % 10 and n < 10 else n
        elif not year and re.fullmatch("[ivxl]{2,7}|[IVXL]{2,7}", said):
            year = old_acts._roman(said)
        elif year and len(said) < 4:            # an "&", however it was read
            years.append(year)
            year = 0
    if year:
        years.append(year)
    return tuple(years[-2:]), king, number, int(re.sub(r"\D", "", lord[0])) if lord else 0


def _sittings(first: tuple, last: tuple) -> list:
    """The sessions a volume may have, in order: (reign, year, ran on)."""
    found = []
    for k, reign in enumerate(old_acts.REIGNS):
        for year in range(1, reign.years + 1):
            if year in WITHIN.get(reign.label, {year}):
                found.append((k, year, False))
            if year in RAN_ON.get(reign.label, ()):
                found.append((k, year, True))
    places = {(old_acts.REIGNS[k].label, y): i for i, (k, y, _on) in enumerate(found)}
    begins = min(i for (label, y), i in places.items() if label == first[0] and y >= first[1])
    return found[begins:places[last] + 1]


def _fit(said: tuple, sitting: tuple) -> float:
    """How well a head's reading suits a session."""
    years, king, number, lord = said
    k, year, on = sitting
    reign = old_acts.REIGNS[k]
    fit = 0.0
    if king:
        name = ("gulielmi & mariae" if reign.label == "W. & M."
                else _KINGS[re.match(r"\w+", reign.label)[0]])
        fit += 1 if king == name else .5 if king in name or name in king else -1
        if number and king == name:
            fit += .5 if number == reign.number else -.5
    if years:
        own = (year, year + 1) if on else (year,)
        fit += 3 if years == own else 1 if set(years) & set(own) else -1
    if lord:
        off = lord - (reign.began + year - 1)
        fit += 1.5 if off in (0, 1) else -.5 if abs(off) < 4 else -1.5
    return fit


def _sessions(leaves: "list[str]", first: tuple, last: tuple) -> list:
    """The session of each leaf, by the likeliest run of them in order."""
    sittings = _sittings(first, last)
    best = [0.0] * len(sittings)
    back = []
    for text in leaves:
        said = _reading(_head(text))
        came, now = [], []
        top, at = float("-inf"), 0
        for j, sitting in enumerate(sittings):
            moved = top - 1.5 > best[j]
            came.append(at if moved else j)
            now.append((top - 1.5 if moved else best[j])
                       + (_fit(said, sitting) if said[0] or said[1] else 0))
            if best[j] > top:
                top, at = best[j], j
        back.append(came)
        best = now
    j = max(range(len(best)), key=best.__getitem__)
    path = []
    for came in reversed(back):
        path.append(sittings[j])
        j = came[j]
    return path[::-1]


# -- The chapters of a session -------------------------------------------------

_HEAD_RE = re.compile(
    r"(?<![A-Za-z])[CGc€Ç]\s?[.,*«]{0,2}\s{0,3}(\d[\d\siIlo]{0,3})[.,*]{0,2}"
    r"((?:\s?[-—–,&]\s?\*?\d{1,3})*)(?!\d)")


def _chapters(text: str) -> "tuple[list[int], int]":
    """The chapters a leaf names, in its head and where one begins ("CAP.
    XXVI."), and the statute of the year."""
    head = _head(text)
    found: list = []
    for m in _HEAD_RE.finditer(head):
        number = re.sub(r"\s", "", m[1]).translate(str.maketrans("iIlo", "1110"))
        if not number.isdigit() or int(number) > 200:
            continue
        said = [int(number), *map(int, re.findall(r"\d+", m[2]))]
        if re.search("[-—–]", m[2]) and 0 < said[-1] - said[0] < 40:
            said = list(range(said[0], said[-1] + 1))
        found += said
    for m in re.finditer(r"\bC\s?A\s?P\.?\s+(C?)([IVXL]{1,8})\b", text):
        found.append(100 * bool(m[1]) + old_acts._roman(m[2]))
    part = re.search(r"(?:[Ss]tat|[Ss]ess|[Ss]eff)[.,]?\s{0,3}([1-6iIl])\b", head)
    return found, int(part[1].translate(str.maketrans("iIl", "111"))) if part else 0


def _rising(seen: "list[tuple[int, int]]") -> "dict[int, int]":
    """The leaf each chapter is first on, by the likeliest run of those named
    that never falls and seldom leaps."""
    best: list = []
    for j, (_leaf, n) in enumerate(seen):
        top = (1 - min(.25 * (n - 1), 4), -1)
        for i in range(max(0, j - 400), j):
            gap = n - seen[i][1]
            if gap >= 0:
                top = max(top, (best[i][0] + (1 if gap else .6)
                                - min(.2 * max(gap - 1, 0), 4), i))
        best.append(top)
    begins: dict = {}
    j = max(range(len(best)), key=lambda j: best[j][0], default=-1)
    while j >= 0:
        leaf, n = seen[j]
        begins[n] = leaf
        j = best[j][1]
    return begins


_BEGINS_RE = re.compile(r"\bC\s?A\s?P?\.?\s+([A-Za-z0-9]{1,9})|\bAn A")


def _numeral(n: int) -> str:
    said = ""
    for value, sign in ((100, "C"), (90, "XC"), (50, "L"), (40, "XL"), (10, "X"),
                        (9, "IX"), (5, "V"), (4, "IV"), (1, "I")):
        said += sign * (n // value)
        n %= value
    return said


def _between(leaves: "list[str]", begins: "dict[int, int]") -> "dict[int, int]":
    """Chapters whose numbers weren't read, between two that were and that are
    close together: by a heading near enough to theirs, or the middle."""
    found: dict = {}
    numbers = sorted(begins)
    for n, after in zip(numbers, numbers[1:]):
        low, high = begins[n], begins[after]
        if not 1 < after - n < 8 or high - low > 12:
            continue
        heads = [(leaf, m[1]) for leaf in range(low, high + 1)
                 for m in _BEGINS_RE.finditer(leaves[leaf]) if m[1]]
        for lost in range(n + 1, after):
            leaf = next((leaf for leaf, said in heads if leaf >= low and SequenceMatcher(
                None, said.upper().replace("1", "I"), _numeral(lost)).ratio() > .8), None)
            if leaf is not None:
                found[lost] = low = leaf
        known = {**begins, **found}
        for lost in range(n + 1, after):
            if lost not in known:
                a = max(k for k in known if k < lost)
                z = min(k for k in known if k > lost)
                if known[z] - known[a] <= 2:
                    found[lost] = (known[a] + known[z]) // 2
    return found


def chapters(args: tuple) -> dict:
    """Where a scan has each act, and how many leaves say so: {(session,
    chapter): (leaf, leaves)}."""
    leaves, first, last = args
    said = [_chapters(text) for text in leaves]
    sat: dict = {}
    for leaf, sitting in enumerate(_sessions(leaves, first, last)):
        sat.setdefault(sitting, []).append(leaf)
    found = {}
    for (reign, year, on), on_leaves in sat.items():
        parts = [said[leaf][1] for leaf in on_leaves]
        sure = [p for p in set(parts) if p and parts.count(p) >= 2]
        part, shares = 0, {}
        for leaf, p in zip(on_leaves, parts):
            if p in sure and (not part or 0 <= p - part <= 1):
                part = p
            shares.setdefault(part, []).append(leaf)
        if 0 in shares and 1 in shares:
            shares[1] = shares.pop(0) + shares[1]
        for part, its in shares.items():
            if its[0] and 1 in said[its[0] - 1][0]:
                its = [its[0] - 1, *its]        # where it starts, under the last one's head
            begins = _rising([(leaf, n) for leaf in its for n in said[leaf][0]])
            number = old_acts.session(reign, year, on, part)
            for n, leaf in begins.items():
                named = sum(n in said[k][0] for k in its if k >= leaf)
                if leaf and not _BEGINS_RE.search(leaves[leaf]) and not said[
                        leaf - 1][0] and _BEGINS_RE.search(leaves[leaf - 1]):
                    leaf -= 1           # whose own head wasn't read
                found[number, n] = leaf, named
            for n, leaf in _between(leaves, begins).items():
                found[number, n] = leaf, 0
    return found


def rows(scans: "tuple[str, ...]", places: "list[dict]") -> list:
    """The index's rows for a volume whose *scans* have these *places*: ("act", session, "*", first chapter,
    last, leaf, scan)."""
    first = places[0]
    second = places[1] if len(places) > 1 else {}
    held = {act: (leaf, scans[0]) for act, (leaf, _named) in first.items()}
    held.update({act: (leaf, scans[1]) for act, (leaf, _named) in second.items()
                 if act not in first})
    both = sorted(first.keys() & second.keys(), key=first.get)
    off = [second[act][0] - first[act][0] for act in both]
    for i, act in enumerate(both):
        usual = statistics.median(off[max(0, i - 4):i + 5])
        if abs(off[i] - usual) > 2:             # one of them has misread it
            if first[act][1] < second[act][1]:
                held[act] = second[act][0], scans[1]
    out: list = []
    for (number, n), (leaf, scan) in sorted(held.items()):
        if out and out[-1][1] == number and out[-1][4] == n - 1 and out[-1][5:] == [leaf, scan]:
            out[-1][4] = n
        else:
            out.append(["act", number, "*", n, n, leaf, scan])
    return [tuple(row) for row in out]
