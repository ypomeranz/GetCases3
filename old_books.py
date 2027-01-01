"""Detect citations to the old law books, trials and statutes the courts quote
("4 W. Blackstone, Commentaries *150", "2 How. St. Tr. 1, 15-16", "13 Eliz. 1,
c. 5") and say where each cited page is online.

Crawford v. Washington turns on what was said at Sir Walter Raleigh's trial
and in Hale's and Hawkins's Pleas of the Crown.  The Internet Archive has
scans of these books, each page of which has an address:

    https://archive.org/details/<identifier>/page/n<leaf>

where the leaf counts the scan's pages from the cover, so it is not the
printed page.  ``old_books.tsv.gz`` (built by ``tools/build_old_books.py``
from the Archive's reading of each scan) says which leaf each printed page
is.  Rows, tab-separated:

    work  volume  edition  first page  last page  leaf of the first  identifier

An *edition* is the year it was printed, or "*" for the one whose pages every
later edition marks with a star: a page of Blackstone is a page of that.  The
State Trials are cited by column, two to a leaf, and Coke upon Littleton by
folio, whose two sides are "a" and "b"; both are kept as pages here.
Greenleaf, Wigmore and Story are cited by section, which is kept as the page
too (Story on the Constitution by either: "story" has its pages, "storyc" its
sections), and so is the chapter of an English statute, whose volume is the session that
passed it (see :mod:`old_acts`).

A citation is linked only where the page it names is known: in a book and
volume listed, and, where a citation gives an edition whose pages are its
own, in that edition.  Each becomes a *spec* — ``{"b": "st", "v": 2, "p": 1,
"pin": 15}`` as compact JSON.

The module is pure — no network, no GUI — and links nothing without the index.
"""

from __future__ import annotations

import bisect
import gzip
import json
import os
import re
import threading
from typing import NamedTuple

import old_acts

INDEX_FILENAME = "old_books.tsv.gz"
VIEWER_URL = "https://archive.org/details/{}/page/n{}"
#: A book the Archive hasn't, listed with "google:" before its number there:
#: Google Books opens one at the page printed.
GOOGLE = "google:"
GOOGLE_URL = "https://books.google.com/books?id={}&pg=PA{}"

#: The edition whose pages later ones star.
STAR = "*"


class Work(NamedTuple):
    """A book the courts cite by volume and page."""

    #: How the Bluebook has it, with its volume and page.
    label: str
    #: What stands between the volume and the page.
    name: str
    #: The words by themselves that mean this book once it has been cited
    #: in full: "1 Hale, supra, at 585".
    author: str = ""
    #: How far past its first page an "Id." may turn: the length of a trial,
    #: and nothing for a treatise, whose every page is in reach.
    reach: int = 0
    #: Whether it is cited by section, which every edition numbers alike.
    sections: bool = False
    #: Whether a citation must give the volume: some books have only one, or
    #: number their sections through all of them.
    volumes: bool = True
    #: The year of each edition, from the first, of a book paged anew by each
    #: and cited by the pages of the one used.
    editions: tuple = ()
    #: Which of them a citation that names none is to, "" where that can't
    #: be told.
    usual: str = "*"


_S = r"[\s,]+"
# Story wrote a shelf of them, each "Commentaries on" something.
_STORY = r"(?:(?:J(?:oseph|\.)|Justice|Judge) ?)?Story(?:'s)?,? ?"
_STORY_ON = (_STORY + r"(?:on |in )?(?:(?:his |the )?(?:Com(?:mentaries|m?\.)|Treatise),? ?"
             r"(?:on |upon )?)?(?:the )?(?:Law of )?")
_STORY_CONST = (r"(?:" + _STORY_ON + r"Const(?:itution|\.)?(?:,? (?:of )?(?:the )?"
                r"(?:United States|U\. ?S\.))?,?|" + _STORY + r"Com(?:mentaries|m?\.)"
                # Of his books only this has a third volume.
                r"|(?<=3 )" + _STORY + r"(?=§))")
_STORY_SHORT = r"(?:(?:J(?:oseph|\.)|Justice) ?)?Story"


def _by_story(label: str, name: str) -> Work:
    return Work("J. Story, " + label + " § {p}", _STORY_ON + name, _STORY_SHORT,
                sections=True, volumes=False)


_OF_ENGLAND = r"(?:,? (?:on|upon) the Laws? of England)?"
_PLEAS = (r"(?:P\. ?C\.|PC\b|Pl(?:eas|\.)?,? (?:of )?(?:the )?Cr(?:own|\.)?(?! L))")

#: The patterns run over text whose every run of white space is one space,
#: and whose curly quotes are straight (see `_squeezed`).
WORKS = {
    "st": Work("{v} How. St. Tr. {p}",
               r"(?:T\. ?(?:B\. ?)?)?(?:How(?:ell|\.)?(?:'s)?|Cobbett(?:'s)?),? ?"
               r"(?:A )?(?:Complete Collection of )?St(?:ate|\.)? ?Tr(?:ials?|\.)?",
               reach=400),
    "bl": Work("{v} W. Blackstone, Commentaries {p}",
               r"(?:Sir )?(?:W(?:m|illiam)?\.? ?)?"
               r"(?:Bl(?:ackstone|ack|a|k|ac)?(?:\.|'s)?,? ?"
               r"(?:Commentaries" + _OF_ENGLAND + r"|Com(?:m(?:ent)?)?s?\b\.?)"
               r"|Blackstone(?:'s)?)", r"(?:W\. ?)?Blackstone"),
    "kent": Work("{v} J. Kent, Commentaries on American Law {p}",
                 r"(?:J(?:ames|\.) ?)?Kent(?:'s|\.)?(?:,? ?(?:Commentaries"
                 r"(?:,? on American Laws?)?|Com(?:m(?:ent)?)?s?\b\.?))?",
                 r"(?:J\. ?)?Kent"),
    "litt": Work("E. Coke, Commentary upon Littleton {p}",
                 r"Co(?:ke|\.)?,? ?(?:(?:up)?on )?Litt?(?:leton|\.)?"),
    "inst": Work("{v} E. Coke, Institutes of the Laws of England {p}",
                 r"(?:(?:Sir )?(?:E(?:dward|dw\.|\.) ?)?(?:Lord )?Co(?:ke|\.)(?:'s)?,? ?)?"
                 r"Inst(?:itutes?" + _OF_ENGLAND + r"|\.)?",
                 r"(?:E\. ?)?Coke"),
    "hale": Work("{v} M. Hale, Pleas of the Crown {p}",
                 r"(?:M(?:atthew|\.) ?)?Hale?(?:'s|\.)?,? ?(?:The )?"
                 r"(?:Hist(?:ory|\.)? (?:of )?(?:the )?)?" + _PLEAS,
                 r"(?:M\. ?)?Hale"),
    "hawk": Work("{v} W. Hawkins, Pleas of the Crown {p}",
                 r"(?:W(?:m|illiam)?\.? ?)?Hawk(?:ins|\.)?(?:'s)?,? ?"
                 r"(?:(?:A )?Treatise (?:of|on) (?:the )?)?" + _PLEAS,
                 r"(?:W\. ?)?Hawkins"),
    "east": Work("{v} E. East, Pleas of the Crown {p}",
                 r"(?:E(?:dward|\.)? ?(?:H(?:yde|\.)? ?)?)?East(?:'s)?,? ?"
                 r"(?:(?:A )?Treatise (?:of|on) (?:the )?)?" + _PLEAS),
    "stephen": Work("{v} J. Stephen, History of the Criminal Law of England {p}",
                    r"(?:(?:Sir )?J(?:ames|\.)? ?(?:F(?:itzjames|\.)? ?)?)?"
                    r"Steph(?:en|\.)(?:'s)?,? ?(?:A |The )?"
                    r"Hist(?:ory|\.) (?:of )?(?:the )?Crim(?:inal|\.) ?L(?:aw|\.)"
                    r"(?: (?:of|in) England| of Eng\.)?",
                    r"(?:J\. ?)?Stephen"),
    "elliot": Work("{v} J. Elliot, Debates on the Federal Constitution {p}",
                   r"(?:(?:J(?:onathan|\.) ?)?Ell(?:iott?|\.)(?:'s)?,? ?(?:The )?"
                   r"(?:Deb(?:ates|\.)(?:,? (?:on|in) the (?:Adoption of the )?"
                   r"(?:Federal |Several State )?(?:Constitution|Conventions?)"
                   r"(?:,? on the Adoption of the Federal Constitution)?)?)"
                   r"|Debates on the (?:Adoption of the )?(?:Federal )?Constitution)",
                   r"(?:J\. ?)?Elliott?"),
    "farrand": Work("{v} Records of the Federal Convention of 1787, at {p}",
                    r"(?:(?:M(?:ax|\.) ?)?Farrand(?:'s)?(?:,? ?(?:The )?"
                    r"(?:Records?(?: of the (?:Federal|Constitutional) Convention"
                    r"(?: of 1787)?)?))?"
                    r"|(?:The )?Records of the Federal Convention(?: of 1787)?)",
                    r"(?:M\. ?)?Farrand"),
    "greenl": Work("{v} S. Greenleaf, Evidence § {p}",
                   r"(?:S(?:imon|\.) ?)?Greenl(?:eaf|\.)?(?:'s)?,? ?"
                   r"(?:(?:on |(?:A )?(?:Treatise )?(?:on )?(?:the )?(?:Law of )?)?"
                   r"Ev(?:idence|id\.|\.)?,?)?",
                   sections=True),
    "wig": Work("J. Wigmore, Evidence § {p} (1st ed. 1904)",
                r"(?<!New )(?:J(?:ohn|\.) ?(?:H(?:enry|\.)? ?)?)?Wigm(?:ore|\.)?(?:'s)?,? ?"
                r"(?:(?:on |(?:A )?(?:Treatise )?(?:on )?(?:the )?(?:Anglo-American )?"
                r"(?:System of |Law of )?)?Ev(?:idence|\.)"
                r"(?: in Trials at Common Law)?,?)?",
                sections=True, volumes=False),
    "cooley": Work("T. Cooley, Constitutional Limitations {p}",
                   r"(?:T(?:homas|hos\.|\.) ?(?:M\. ?)?)?Cooley(?:'s)?,? ?(?:on |in )?"
                   r"(?:(?:A )?Treatise on )?(?:the |his )?"
                   r"(?:Constitutional|Const?\.|Con\.) ?Lim(?:itations?|it?s?\.|\.)?"
                   r"(?: Which Rest (?:Up)?on the Legislative Powers? of the States"
                   r"(?: of the American Union)?)?",
                   r"(?:T\. ?)?Cooley", volumes=False,
                   editions=(1868, 1871, 1874, 1878, 1883, 1890, 1903, 1927)),
    "jard": Work("{v} D. Jardine, Criminal Trials {p}",
                 r"(?:D(?:avid|\.) ?)?Jardine(?:'s)?,? ?Crim(?:inal|\.) ?Tr(?:ials|\.)?",
                 r"(?:D\. ?)?Jardine"),
    "gilb": Work("G. Gilbert, Evidence {p}",
                 r"(?:G(?:eoffrey|\.) ?)?Gilb(?:ert|\.)?(?:'s)?,? ?(?:on )?"
                 r"(?:(?:The |the )?L(?:aw|\.) ?(?:of )?)?Ev(?:idence|\.)",
                 r"(?:G\. ?)?Gilbert", volumes=False,
                 editions=(1754, 1760, 1769, 1777, 1791, 1797)),
    "hhist": Work("M. Hale, History of the Common Law of England {p}",
                  r"(?:M(?:atthew|\.) ?)?Hale(?:'s)?[.,]? ?(?:The )?"
                  r"Hist(?:ory|\.)?,? (?:of )?(?:the )?Com(?:mon|\.) ?L(?:aw|\.)"
                  r"(?: of England)?",
                  volumes=False, editions=(1713, 1716, 1739, 1779, 1794, 1820),
                  usual=""),
    "story": Work("{v} J. Story, Commentaries on the Constitution {p}",
                  _STORY_CONST, _STORY_SHORT,
                  editions=(1833, 1851, 1858, 1873, 1891), usual=""),
    "storyc": Work("J. Story, Commentaries on the Constitution § {p}",
                   _STORY_CONST, _STORY_SHORT, sections=True, volumes=False,
                   editions=(1833, 1851, 1858, 1873, 1891), usual=""),
    "storyeq": _by_story("Equity Jurisprudence", r"Eq(?:uity|\.)?,?(?: ?Jur(?:isprudence|is?\.|\.)?,?)?"),
    "storypl": _by_story("Equity Pleadings", r"Eq(?:uity|\.)?,? ?Pl(?:eadings?|ead?\.|\.)?,?"),
    "storycl": _by_story("Conflict of Laws", r"Conf(?:lict|lic\.|l?\.)?,? ?(?:of )?(?:the )?L(?:aws?|\.),?"),
    "storyb": _by_story("Bailments", r"Bail(?:ments?|m?\.)?,?"),
    "storya": _by_story("Agency", r"Ag(?:ency|\.),?"),
    "storyx": _by_story("Bills of Exchange", r"Bills?(?: of Ex(?:change|ch?\.))?,?"),
    "storyn": _by_story("Promissory Notes", r"(?:Prom(?:issory|\.) ?)?Notes?,?"),
    "storyp": _by_story("Partnership", r"Part(?:nership|n?\.),?"),
    "realm": Work("{v} Statutes of the Realm {p}",
                  r"(?:The )?Stat(?:utes?|s?\.)? of (?:the )?Realm"),
    # Ruffhead's Statutes at Large, whose "volume" is a session and whose
    # "section" is the chapter (see old_acts)
    "act": Work("{v}, c. {p}", r"(?!)", sections=True),
}

_ROMAN = {"i": 1, "ii": 2, "iii": 3, "iv": 4, "v": 5}

# An edition or an editor's parenthetical that comes between the name and the
# page: "1 Farrand (rev. ed. 1937), 45".
_PAREN = (r"(?: ?[(\[](?P<before>(?:(?<=\()|(?=[^()\[\]]*[Ee]d\b))[^()\[\]]{0,60})[)\]],?"
          r"|,? ?(?P<which>\d{1,2}(?:st|nd|rd|th|d)\.? [Ee]d\.?(?: \d{4})?))?")
_PAGE = (r"(?:(?:\bat |\bpp?(?:\.|ages?) ?|page )?)"
         r"(?P<star>\[?\*{1,2} ?|\[)?(?P<page>\d{1,4})\]?"
         r"(?! ?(?:U\. ?S|S\. ?Ct|F\. ?\d?d?\b|Stat\b))"
         r"(?P<side> ?\(?[ab]\)?\.?(?![\w'])| [ab]\b)?(?!\d)(?! ?(?:st|nd|rd|th|d)\b)")
# ", ch. 46, § 3, pp. 603-604": a place by chapter, where a page follows it.
_CHAPTER = (r"(?:(?:[\s,]{1,2}|(?<=\.))(?:b(?:oo)?k?|ch?(?:ap)?|eh|sec|s|§§?)\.? ?"
            r"(?:\d{1,3}|[ivxlIVXL]{1,8})\b){1,4}[\s,]{1,3}(?=pp?\.|pages? |at )")
_DASH = r"[-‐‑‒–—−]"
_RANGE = r"(?: ?" + _DASH + r" ?\*?\d{1,4}(?!\d))?"
_VOLUME = r"(?:(?P<vol>\d{1,2}|[IVX]{1,5})(?:d|st|nd|rd|th|A)?\.?,? )"
# "§ 1397", "sec. 49", "§§ 436-7": not "§ 4.10.1", of a later book.
_SECTION = (r"(?P<some>§§ ?|sects?\. ?|secs?\.,? ?|[Ss]ections? |§ ?|\b[sg] (?=\d))"
            r"(?P<page>\d{1,4})(?P<side>[a-z]\b)?(?!\d)(?!\.\d)(?P<star>(?!))?")
_CITE_RES = {
    key: re.compile(
        (r"(?<![\w$])(?:(?P<vol>1) )?" if key == "litt"
         else r"(?<![\w.$])" + _VOLUME + ("" if work.volumes else "?"))
        + r"(?P<name>" + work.name + r")" + _PAREN
        + (r"(?P<supra>,? supra(?:,? (?:note|n\.) ?\d+(?!\d))?)?")
        + (r"[\s,]{0,3}" + _SECTION if work.sections
           else r"(?:" + _CHAPTER + r"|[\s,]{0,3})" + _PAGE) + _RANGE)
    for key, work in WORKS.items() if key != "act"}
_SUPRA_RES = {
    key: re.compile(
        # "3 Story § 1890", "Story, supra note 6, at §§ 1890-91"
        r"(?<![\w.$])(?:(?P<vol>\d{1,2}) )?(?P<name>" + work.author + r")(?:'s)?"
        r"(?P<before>)(?P<which>)(?:,? supra(?:,? (?:note|n\.) ?\d+(?!\d))?)?,? ?(?:at )?"
        + _SECTION + _RANGE) if work.sections else re.compile(
        r"(?<![\w.$])(?:(?P<vol>\d{1,2}) )" + ("" if work.volumes else "?")
        + r"(?P<name>" + work.author + r")(?:'s)?"
        r"(?P<before>)(?P<which>),? (?:supra(?:,? (?:note|n\.) ?\d+(?!\d))?,? (?:at )?|at )"
        + _PAGE + _RANGE)
    for key, work in WORKS.items() if work.author}
_ANY_RE = re.compile(
    r"St(?:ate|\.)? ?Tr|Blac?k?|Bl\.|Kent|Lit|Inst|Hal|Hawk|East|Steph|Ell|"
    r"Debates|Farrand|Records|Greenl|Wigm|Cooley|Jardine|Gilb|Realm|Story")
# Another page after the first: ", 15-16, 24", ", at 585".  Not the volume of
# the citation that follows (", 3 Hale"), nor its note's number.
_PIN_RE = re.compile(
    r",? ?(?:and |& ?)?(?:at |pp?\. ?)?(?P<star>\[?\*{1,2} ?)?(?P<pin>\d{1,4})\]?"
    r"(?P<side> ?\(?[ab]\)?\.?(?![\w']))?(?!\d)" + _RANGE
    + r"(?! ?(?:st|nd|rd|th|d)\b)(?! [A-Z\[§])(?! ?[&§])(?! (?:et|id|ed)\b)")
# The sections after the first: ", § 1365", and after "§§", ", 404".
_MORE_RE = re.compile(
    r",? ?(?:and |& ?)?(?P<mark>§§? ?)?(?P<pin>\d{1,4})(?P<side>[a-z]\b)?(?!\d)(?!\.\d)"
    + _RANGE + r"(?P<star>(?!))?(?! ?(?:st|nd|rd|th|d)\b)(?! [A-Z\[§])(?! (?:et|id|ed)\b)")
# "(1603)", "(T. Leach 6th ed. 1787)", "(1st ed. 1765)", "(Cooley 4th ed.
# 1899)": the year printed on the book the page is of.
_YEAR_RE = re.compile(r"(?:(?!\. (?:[A-Z][a-z]+(?:'s)?,? ){1,2})[^();]){0,60}\((?P<in>[^()]{0,80}?)\)")
_ORDINAL_RE = re.compile(r"\b(\d{1,2})(?:st|nd|rd|th|d)\.? [Ee]d\b")
_A_YEAR_RE = re.compile(r"\b(1[5-9]\d\d|20\d\d)\b")


# ---------------------------------------------------------------------------
# The index
# ---------------------------------------------------------------------------

#: (work, volume) -> edition -> [(first page, last page, leaf, identifier)]
_Shelf = "dict[tuple[str, int], dict[str, list[tuple[int, int, int, str]]]]"
_INDEX = None
_INDEX_LOCK = threading.Lock()


def _index() -> _Shelf:
    global _INDEX
    with _INDEX_LOCK:
        if _INDEX is None:
            shelf: dict = {}
            path = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                INDEX_FILENAME)
            try:
                with gzip.open(path, "rt", encoding="utf-8") as f:
                    for line in f:
                        work, vol, edition, first, last, leaf, scan = (
                            line.rstrip("\n").split("\t"))
                        shelf.setdefault((work, int(vol)), {}).setdefault(
                            edition, []).append(
                                (int(first), int(last), int(leaf), scan))
            except OSError:
                pass
            for editions in shelf.values():
                for rows in editions.values():
                    rows.sort()
            _INDEX = shelf
        return _INDEX


def warm() -> threading.Thread:
    """Load the index on a background thread, off the first click's path."""
    thread = threading.Thread(target=_index, daemon=True)
    thread.start()
    return thread


def leaves_a_page(work: str) -> int:
    """How many numbered pages one leaf of the scan holds: the State Trials'
    two columns."""
    return 2 if work == "st" else 1


#: The sections in each volume of Story on the Constitution: three in the
#: first edition, and two in the later ones, which number some of them anew.
_STORY_VOLUMES = {"1833": ((1, 516), (517, 1095), (1096, 1911)),
                  "1851-1891": ((1, 1053), (1054, 1975))}
#: The last that has one number in them all.
_STORY_ALIKE = 482


def _story_edition(work: str, page: int, stated: int) -> str:
    """The one edition of Story whose volume *stated* (0: none was) can have
    the section *page*, "" where more than one can."""
    if work == "story":
        return "1833" if stated == 3 else ""
    able = [edition for edition, volumes in _STORY_VOLUMES.items()
            if any(first <= page <= last for n, (first, last) in
                   enumerate(volumes, 1) if stated in (0, n))]
    return able[0] if len(able) == 1 or able and page <= _STORY_ALIKE else ""


def _held(edition: "str | None", editions: dict) -> str:
    """Which of *editions* has the year *edition* begins with."""
    year = (edition or "")[:4]
    return next((e for e in editions if year and
                 e[:4] <= year <= (e.partition("-")[2] or e)), "")


def _edition(work: str, vol: int, star: bool, year: int,
             last: "str | None", page: int = 0, stated: int = 0) -> str:
    """The edition whose pages a citation counts by, "" where that is not
    one of those listed.  One that names no year is to the edition the text
    last cited (*last*), and failing that to the starred pages.  Story on the
    Constitution can be told by the *page*, or the section, of the volume
    *stated*."""
    editions = _index().get((work, vol), {})
    if work == "storyeq" and (
            year >= 1918 or year == 14 or not year and last == "1918"):
        return _held("1918", editions)      # the fourteenth, numbered anew
    if work in ("story", "storyc") and not year:
        if last == "" and not stated:
            return ""               # of an edition cited before, not held
        told = _story_edition(work, page, stated)
        return told or _held(last, editions)
    if star and WORKS[work].editions or (
            WORKS[work].sections and not WORKS[work].editions):
        return STAR if STAR in editions else ""
    for edition in editions:
        first, _, end = edition.partition("-")
        if first.isdigit() and int(first) <= year <= int(end or first):
            return edition
    if not year and not star and last is not None:
        return last if last in editions else ""
    if WORKS[work].editions:
        named = WORKS[work].usual if not year else (
            STAR if year == WORKS[work].editions[0] else "")
        return named if named in editions else ""
    if work == "kent" and 1826 <= year <= 1830:
        return ""                   # the first edition, of no such volume
    return STAR if STAR in editions else ""


def locate(work: str, vol: int, page: int, edition: str = STAR) -> str:
    """The address of *page* of volume *vol*, "" where it is not known."""
    rows = _index().get((work, vol), {}).get(edition) or []
    i = bisect.bisect_right(rows, (page, float("inf"))) - 1
    if i < 0 or page > rows[i][1]:
        return ""
    first, _last, leaf, scan = rows[i]
    if not WORKS[work].sections:            # whose rows are of one leaf each
        leaf += (page - first) // leaves_a_page(work)
    if scan.startswith(GOOGLE):
        return GOOGLE_URL.format(scan[len(GOOGLE):], leaf)
    return VIEWER_URL.format(scan, leaf)


# ---------------------------------------------------------------------------
# Specs
# ---------------------------------------------------------------------------

def make_spec(work: str, vol: int, page: int, pin: int = 0,
              edition: str = STAR) -> str:
    """The action value for a citation: compact JSON, keys sorted."""
    fields: dict = {"b": work, "v": vol, "p": page}
    if pin and pin != page:
        fields["pin"] = pin
    if edition != STAR:
        fields["ed"] = edition
    return json.dumps(fields, sort_keys=True, separators=(",", ":"))


def parse_spec(spec: "str | dict") -> dict:
    try:
        value = spec if isinstance(spec, dict) else json.loads(spec or "{}")
        return ({"b": value["b"], "v": int(value["v"]), "p": int(value["p"]),
                 "pin": int(value.get("pin") or 0),
                 "ed": str(value.get("ed") or STAR)}
                if value["b"] in WORKS else {})
    except (KeyError, TypeError, ValueError):
        return {}


def with_page(spec: "str | dict", page: "str | int", vol: int = 0) -> str:
    """*spec* opened at another page of the book — "Id., at 24" after it, or
    "4 id., at 95", of its volume *vol* — or "" where it has no such page, or
    none so far on in the trial."""
    s = parse_spec(spec)
    m = re.match(r"\d+", str(page or "").strip())
    if not s or not m or WORKS[s["b"]].sections:
        return ""
    n, reach = int(m[0]), WORKS[s["b"]].reach
    if vol and reach:
        return ""
    s["v"] = vol or s["v"]
    if s["b"] == "litt":
        n *= 2
    if (reach and not s["p"] <= n <= s["p"] + reach) or not locate(
            s["b"], s["v"], n, s["ed"]):
        return ""
    return make_spec(s["b"], s["v"], s["p"] if reach else n, n, s["ed"])


def base_spec(spec: "str | dict") -> str:
    """*spec* without its pin: the trial, or the page of the book."""
    s = parse_spec(spec)
    return make_spec(s["b"], s["v"], s["p"], 0, s["ed"]) if s else ""


def _page_said(work: str, page: int, edition: str) -> str:
    """*page* as the book's own citation has it: a folio's side, a star."""
    if work == "litt":
        return f"{page // 2}{'ab'[page % 2]}"
    starred = work in ("bl", "kent", "cooley") and edition == STAR
    return ("*" if starred else "") + str(page)


def spec_label(spec: "str | dict", *, with_pin: bool = True) -> str:
    """The citation a spec stands for, the title a link opens under: "2 How.
    St. Tr. 1, 15"."""
    s = parse_spec(spec)
    if not s:
        return ""
    label = WORKS[s["b"]].label.format(
        v=old_acts.label(s["v"]) if s["b"] == "act" else s["v"],
        p=_page_said(s["b"], s["p"], s["ed"]))
    if with_pin and s["pin"]:
        label += f", {_page_said(s['b'], s['pin'], s['ed'])}"
    if (WORKS[s["b"]].editions or s["b"] == "storyeq") and s["ed"] != STAR:
        label += f" ({s['ed']})"
    return label


def is_trial(spec: "str | dict") -> bool:
    """Whether *spec* is a case in the State Trials, which has a name."""
    return parse_spec(spec).get("b") == "st"


def by_section(spec: "str | dict") -> bool:
    """Whether *spec* is a section, or an act, whose pages aren't known."""
    s = parse_spec(spec)
    return bool(s) and WORKS[s["b"]].sections


def page_url(spec: "str | dict") -> str:
    """Where to read *spec*: the cited page, in the viewer of whoever has it."""
    s = parse_spec(spec)
    return locate(s["b"], s["v"], s["pin"] or s["p"], s["ed"]) if s else ""


def held_by(spec: "str | dict") -> str:
    """Whose scan *spec* opens."""
    return ("Google Books" if "//books.google." in page_url(spec)
            else "the Internet Archive")


# ---------------------------------------------------------------------------
# Detection
# ---------------------------------------------------------------------------

_SAME = str.maketrans("’‘ʼ\u00a0\n\t\r\f\u2009\u202f\u2002\u2003", "'''         ")


def _volume(work: str, text: "str | None") -> int:
    if work == "litt":
        return 1
    return _ROMAN.get((text or "").lower(), 0) or (
        int(text) if (text or "").isdigit() else 0)


def _page(work: str, m: re.Match, group: str = "page") -> int:
    """The page *m* names: of Coke upon Littleton, twice the folio, and one
    more for its back."""
    page, side = int(m[group]), m["side"] or ""
    return 2 * page + ("b" in side) if work == "litt" else page


def _year(work: str, printed: str) -> int:
    """When the edition a citation names, "2d ed. 1871", was printed, or the
    edition's number where that is all that is said, 0 where it names none.  The number of one is surer than its year, which may be a
    later printing's."""
    editions = WORKS[work].editions
    nth = _ORDINAL_RE.search(printed)
    if editions and re.search(r"\b[Aa]br", printed):
        return 1                    # an abridgment, paged and numbered anew
    if nth and editions:
        n = int(nth[1])
        return editions[n - 1] if 0 < n <= len(editions) else 1
    years = _A_YEAR_RE.findall(printed)
    return int(years[-1]) if years else int(nth[1]) if nth else 0


# A word parted at the end of a printed line, "Com- mentaries", and the space
# after another.
_SLACK_RE = re.compile(r"(?<= ) +|(?<=[a-z])[-\u00ad] +(?=[a-z])|\u00ad *")


def _squeezed(text: str) -> "tuple[str, list[int] | None]":
    """*text* with its runs of white space single and its parted words
    joined, and where each character of that stood (None: where it stands)."""
    plain = text.translate(_SAME)
    pieces, at, pos = [], [], 0
    for m in _SLACK_RE.finditer(plain):
        pieces.append(plain[pos:m.start()])
        at.extend(range(pos, m.start()))
        pos = m.end()
    if not pos:
        return plain, None
    pieces.append(plain[pos:])
    at.extend(range(pos, len(plain) + 1))
    return "".join(pieces), at


def _last_named(by_name: list, at: int, key: str) -> bool:
    """Whether the book of Story's named last before *at* is *key*."""
    i = bisect.bisect_left(by_name, (at, "")) - 1
    return i >= 0 and by_name[i][1][:6].rstrip("c") == key[:6].rstrip("c")


def iter_cites(text: str) -> "list[tuple[int, int, str]]":
    """Every citation to one of the books in *text* whose page is known, as
    ``(start, end, spec)`` in document order.

    A link runs through the first page cited ("2 How. St. Tr. 1, 15-16" opens
    at 15, where the trial begins at 1); each further page of a list is a
    link of its own.  "1 Hale, supra, at 585" is read where the book has been
    cited in full before.  The old English statutes are among them (see
    :mod:`old_acts`)."""
    plain, at = _squeezed(text or "")
    if not _ANY_RE.search(plain) and not old_acts.ANY_RE.search(plain):
        return []
    found = [(m.start(), -m.end(), key, m)
             for key, rx in _CITE_RES.items() for m in rx.finditer(plain)]
    cited: dict = {}            # where each book is first cited
    for start, _end, key, _m in found:
        cited.setdefault(key, start)
    # "Story § 1555" is of whichever of his books was last cited by its name.
    by_name = [(start, key) for start, _end, key, _m in sorted(
        found, key=lambda f: f[:2]) if key.startswith("story")]
    for key, rx in _SUPRA_RES.items():
        if key == "storyc" and "story" in cited:    # by page, and then so
            cited[key] = min(cited["story"], cited.get(key, len(plain)))
        if key in cited:
            found += [(m.start(), -m.end(), key, m) for m in rx.finditer(plain)
                      if m.start() > cited[key] and (
                          not key.startswith("story")
                          or _last_named(by_name, m.start(), key))]
    found.sort(key=lambda f: f[:2])
    out: list = []
    done = 0
    editions: dict = {}         # the edition each book was last cited in
    trials: dict = {}           # the trial last cited in each volume of them
    for start, neg_end, key, m in found:
        if start < done:
            continue
        vol = _volume(key, m["vol"])
        if key == "inst" and vol == 1:      # "1 Inst. 36 b": upon Littleton
            key = "litt"
        stated = vol
        if WORKS[key].sections and not WORKS[key].volumes:
            vol = 0                         # its sections say where they are
        page = _page(key, m)
        end = -neg_end
        pins = []
        while True:
            p = (_MORE_RE if WORKS[key].sections else _PIN_RE).match(
                plain, pins[-1][1] if pins else end)
            if not p or WORKS[key].sections and not (
                    p["mark"] or len(m["some"].strip()) > 1 and "§§" in m["some"]):
                break
            pins.append((p.start("star") if p["star"] else p.start("pin"),
                         p.end(), _page(key, p, "pin")))
        last = pins[-1][1] if pins else end
        said = _YEAR_RE.match(plain, last)
        printed = " ".join(filter(None, (
            m["before"], m["which"], said["in"] if said else "")))
        if said and plain[said.end():].startswith((" (abr", " (Abr")):
            printed += " abr."
        year = _year(key, printed)
        shared = "story" if key == "storyc" else key
        edition = _edition(key, vol, bool(m["star"]), year, editions.get(shared),
                           page, stated)
        if year or m["star"]:
            editions[shared] = edition
        if not edition or not locate(key, vol, page, edition):
            continue
        reach = WORKS[key].reach
        pin = 0
        if reach and " at " in plain[m.start("name"):m.start("page")]:
            # "2 How. St. Tr., at 24": of the trial cited before.
            if vol in trials and trials[vol] <= page <= trials[vol] + reach:
                page, pin = trials[vol], page
        elif reach:
            trials[vol] = page
        pins = [p for p in pins if locate(key, vol, p[2], edition)
                and (not reach or page <= p[2] <= page + reach)]
        first = page
        if reach and pins and not pin:
            _s, end, pin = pins.pop(0)          # the page of the trial meant
        out.append((start, end, make_spec(key, vol, first, pin, edition)))
        for p_start, p_end, n in pins:
            out.append((p_start, p_end, make_spec(
                key, vol, first if reach else n, n, edition)))
        done = out[-1][1]
    out += [(start, end, make_spec("act", number, chapter))
            for start, end, number, chapter in old_acts.iter_acts(
                plain, lambda number, chapter: bool(locate("act", number, chapter)))
            if not any(start < e and s < end for s, e, _spec in out)]
    out.sort()
    if at is not None:
        out = [(at[s], at[e - 1] + 1, spec) for s, e, spec in out]
    return out


def parse_query(query: str) -> "tuple[str, str] | None":
    """A Spotlight query that is one citation to one of the books — its name,
    pins and edition allowed — as the ``("book", spec)`` action that opens
    it."""
    text = (query or "").strip().rstrip(".").strip()
    found = iter_cites(text)
    if not found:
        return None
    start, end, spec = found[0]
    before = text[:start].strip()
    if before and not before.endswith(","):
        return None
    rest = re.sub(r"\([^()]*\)", " ", text[end:])
    return None if re.sub(r"[-–—\d\s,.;*§]", "", rest) else ("book", spec)
