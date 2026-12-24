"""Checking what a brief says of the cases it cites.

For each quotation: whether the words are the case's, on the page cited, and
in the writing the brief says.  For each citation: whether there is such a
case, by that name, of that year and court, with such a page.

:func:`check` goes through a brief (brief_quotes) with a *library* that finds
the cases (brief_library), and says what it found as :class:`Finding`s.  It
never says that something is wrong only because it could not be looked up:
those are findings of their own.
"""

from __future__ import annotations

import re
import threading
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from dataclasses import dataclass, field
from typing import Callable, Optional

import pluralities
import quote_match
from brief_quotes import LOOSE, SAME, Brief, Cited, Quoted
from bylines import part_author
from case_matching import (
    is_common_party,
    is_the_named_case,
    name_match_score,
    name_parties,
    name_tokens,
    names_a_consolidated_case,
    party_overlap,
)
from court_catalog import (
    COURT_BLUEBOOK,
    court_id_named,
    state_of_court,
    undivided_court,
)
from opinion_location import parse_reporter_cite

#: How much a finding matters.
WRONG = "wrong"                     # it does not match: look at it
LOOK = "look"                       # it may be meant, or a small thing
UNSURE = "unsure"                   # it could not be checked
FINE = "fine"
ORDER = (WRONG, LOOK, UNSURE, FINE)


@dataclass
class Finding:
    level: str
    text: str
    #: What kind of thing it is, to count and to test by.
    code: str = ""
    #: A quotation's match, to show the two side by side.
    match: Optional[quote_match.Match] = None


@dataclass
class Checked:
    """A place in the brief and what was found of it."""

    cited: Cited
    quoted: Optional[Quoted] = None
    findings: list = field(default_factory=list)
    #: Where the quotation is, and which source's text it was read in.
    page: Optional[int] = None
    source: str = ""
    #: What the case is called where it was found.
    name: str = ""

    @property
    def level(self) -> str:
        return min((f.level for f in self.findings), key=ORDER.index,
                   default=FINE)

    @property
    def start(self) -> int:
        return min(self.cited.start, self.quoted.start) if self.quoted \
            else self.cited.start


@dataclass
class Record:
    """What the case at a citation is, by the lists of cases kept."""

    names: list = field(default_factory=list)
    years: list = field(default_factory=list)
    #: The court, by each list that says.
    courts: list = field(default_factory=list)
    #: The pages it runs in the report cited; None where that isn't known.
    first: Optional[int] = None
    last: Optional[int] = None
    #: "found"; "absent" where lists that should have it do not; "other"
    #: where it is no report of cases ("1880 Mass. Acts 232"); "unlisted"
    #: where they do not have all of the report's; "" where they could not
    #: say.
    state: str = "found"
    #: For an absent one, the case its page falls inside, if any: (its
    #: citation, its name).
    inside: tuple = ()
    #: Where a case of the name the brief gives is: (its citation, its name).
    meant: tuple = ()

    @property
    def name(self) -> str:
        return next((name for name in self.names if " v. " in name),
                    self.names[0] if self.names else "")


class Case:
    """One case the brief cites: what it is, and its text in as many copies
    as are needed, each fetched once."""

    def __init__(self, cited: Cited, record: Callable[[], Record],
                 copies, another: Callable = lambda: None) -> None:
        """*record* and *copies* (an iterator of :class:`quote_match.Copy`,
        the easiest to get first) are asked on a worker thread; *another*
        gives one read off paper separately, to settle whether a letter was
        misread."""
        self.cited = cited
        #: The brief calls it a plurality's, wherever it does.
        self.called_plurality = False
        self._ask_another = another
        self._another: list = []
        self._ask_record = record
        self._record: Optional[Record] = None
        self._copies = iter(copies)
        self._got: list = []
        self._lock = threading.RLock()

    @property
    def record(self) -> Record:
        with self._lock:
            if self._record is None:
                try:
                    self._record = self._ask_record()
                except Exception as exc:
                    print(f"[brief-check] {self.cited.value}: {exc}")
                    self._record = Record(state="")
            return self._record

    def another(self):
        with self._lock:
            if not self._another:
                try:
                    self._another = [self._ask_another()]
                except Exception as exc:
                    print(f"[brief-check] {self.cited.value}: {exc}")
                    self._another = [None]
            return self._another[0]

    def got(self) -> list:
        return list(self._got)

    def copies(self):
        """Each copy, the next fetched only when it is come to."""
        i = 0
        while True:
            with self._lock:
                while i >= len(self._got):
                    try:
                        copy = next(self._copies)
                    except StopIteration:
                        return
                    except Exception as exc:
                        print(f"[brief-check] {self.cited.value}: {exc}")
                        return
                    if copy is not None and len(copy.keys) > 20:
                        self._got.append(copy)
                copy = self._got[i]
            i += 1
            yield copy


# ---------------------------------------------------------------------------
# A quotation
# ---------------------------------------------------------------------------

#: Fewer words than this, not found, may be the brief's own ("scare quotes").
_FEW_WORDS = 4


def check_quote(quoted: Quoted, cases: dict) -> Checked:
    """What is found of one quotation, among the *cases* by their keys."""
    lead = quoted.cites[0]
    checked = Checked(lead, quoted)
    words = len(quote_match.words_of(quoted.text))
    best = None                     # (match, the citation it is in)
    read = False
    for cited in _different(quoted.cites):
        case = cases.get(cited.key)
        if case is None:
            continue
        for copy in case.copies():
            read = True
            match = quote_match.find(
                quoted.text, copy, _pages_in(cited, copy),
                lambda m, c=cited: _writer_agrees(m, c) and (
                    not c.notes or not m.pages()
                    or m.copy.note_at(m.start) is not None))
            if match is not None and (best is None or _better(match,
                                                              best[0])):
                best = match, cited
            if match is not None and match.exact:
                break
        if best is not None and best[0].share >= 0.95:
            break
    if best is None:
        found = _not_found(quoted, lead, cases, words, read)
        if found is not None:
            checked.findings.append(found)
        return checked
    match, cited = best
    case = cases[cited.key]
    checked.cited, checked.source = cited, match.copy.source
    if cited is not lead and cited.is_case and lead.is_case \
            and words >= _FEW_WORDS:
        name = _short(case) or cited.value
        checked.findings.append(Finding(
            LOOK, f"These words are in {name}, not in the case cited first.",
            "other-cite", match))
    _reread(quoted, match, case)
    _compare(checked, match, cited, words)
    _place(checked, quoted, match, case, words)
    if words >= _FEW_WORDS:
        _writer(checked, match, cited)
        _plurality(checked, match, case)
    if words < 2 * _FEW_WORDS + 4 and {"differs", "page"} <= {
            f.code for f in checked.findings}:
        # So few words, neither the same nor in the same place, may be of
        # another case.
        checked.findings = [Finding(
            LOOK, "These words are not in the case as quoted. The nearest "
            f"to them are on page {checked.page}.", "not-found", match)]
    if not checked.findings:
        where = "" if checked.page is None else f" on page {checked.page}"
        checked.findings.append(Finding(
            FINE, f"The quotation matches{where}.", "ok", match))
    return checked


def _reread(quoted: Quoted, match, case: Case) -> None:
    """Leave of the differences from a machine's reading of a scan those that
    another reading of it bears out, where there is one."""
    if not match.copy.rough or not any(
            d.kind != "citation" for d in match.differences):
        return
    other = case.another()
    again = other and quote_match.find(quoted.text, other)
    if not again:
        return
    borne_out = {(d.at, quote_match.squeezed(d.original))
                 for d in again.differences}
    kept = [d for d in match.differences if d.kind == "citation"
            or (d.at, quote_match.squeezed(d.original)) in borne_out]
    for each in kept:
        each.sure = True
    match.differences = kept


def _different(cites: list) -> list:
    seen, out = set(), []
    for cited in cites:
        if cited.key not in seen:
            seen.add(cited.key)
            out.append(cited)
    return out[:5]


def _better(one, other) -> bool:
    if one.exact != other.exact:
        return one.exact
    grave = [sum(d.kind != "citation" for d in m.differences)
             for m in (one, other)]
    return (one.share, -grave[0], not one.copy.rough) > (
        other.share, -grave[1], not other.copy.rough)


def _pages_in(cited: Cited, copy) -> list:
    """The pages the brief cites, where *copy* has that report's."""
    for each in [cited, *cited.parallels]:
        if each.pages and copy.paged_as(each.value):
            return each.pages
    return []


def _short(case: Case) -> str:
    return case.record.name if case.record.state == "found" else \
        case.cited.name


def _not_found(quoted: Quoted, lead: Cited, cases: dict, words: int,
               read: bool) -> Optional[Finding]:
    """What to say of a quotation that is nowhere in the cases cited with it;
    None where it may well be of something else."""
    few = words < _FEW_WORDS
    if words <= 5 and re.search(
            r"\(\s*(?:hereinafter,?\s+)?“" + re.escape(quoted.text)
            + r"”\s*\)", lead.says) and re.match(r"[A-Z]", quoted.text) \
            and not re.search(r"\b[a-z]{4,}", quoted.text):
        return None                 # "(“U.S. Elonis Br.”)", a name for it
    if few and (quoted.tie == LOOSE or quoted.tie == SAME and words < 2):
        return None
    case = cases.get(lead.key)
    if not read:
        if case is not None and case.record.state == "absent":
            return Finding(UNSURE, "The quotation could not be checked: no "
                           "such case was found.", "no-text")
        return Finding(UNSURE, "The quotation could not be checked: no free "
                       "copy of the text was found.", "no-text")
    if lead.kind == "recap" and not few:
        return Finding(LOOK, "These words are not in the opinion found for "
                       "this case in RECAP, which may not be the one meant.",
                       "not-found")
    if lead.kind not in ("cite", "recap"):
        if words < 2 * _FEW_WORDS:
            return Finding(UNSURE, "These words are not in the section as it "
                           "reads now.", "few-words")
        return Finding(
            LOOK, "These words are not in the section as it reads now. It "
            "may have been amended, or the words may be from elsewhere.",
            "not-in-section")
    copies = [c for cited in _different(quoted.cites)
              if (other := cases.get(cited.key)) for c in other.got()]
    if few:
        return Finding(LOOK, "These words are not in the case. They may be "
                       "the brief’s own.", "few-words")
    if max(len(c.keys) for c in copies) < 400:
        return Finding(UNSURE, "The quotation was not found, but only a "
                       "short text of the case was.", "short-text")
    if all(c.long_s for c in copies):
        return Finding(UNSURE, "The quotation was not found, but the only "
                       "text of this case is a poor reading of an old "
                       "printing. Look at the scan.", "short-text")
    sources = " or ".join(dict.fromkeys(c.source for c in copies))
    if re.match(r"(?:id|ibid)\.", lead.written, re.IGNORECASE):
        name = _short(case) if case is not None else ""
        return Finding(LOOK, f"These words are not in {name or lead.value}, "
                       "which the “Id.” seems to mean (read from "
                       f"{sources}).", "not-found")
    if quoted.tie == LOOSE:
        return Finding(LOOK, "These words are not in the case cited after "
                       f"them (read from {sources}).", "not-found")
    return Finding(WRONG, "The quotation was not found in the case (read "
                   f"from {sources}).", "not-found")


_FORGIVEN_RE = re.compile(
    r"omitted|cleaned\s+up|alteration|modified|adopted|original|added",
    re.IGNORECASE)


def _compare(checked: Checked, match, cited: Cited, words: int) -> None:
    """Say how the words differ."""
    kinds = {d.kind for d in match.differences}
    said = cited.says + " " + " ".join(
        c.says for c in checked.quoted.cites if c is not cited)
    if kinds == {"citation"}:
        if not _FORGIVEN_RE.search(said):
            checked.findings.append(Finding(
                LOOK, "A citation or footnote in the original is left out "
                "without saying so (“citation omitted”).", "citation-left-"
                "out", match))
    elif kinds:
        real = [d for d in match.differences if d.kind != "citation"]
        if words < _FEW_WORDS and any(d.kind != "changed" for d in real):
            return
        if cited.kind not in ("cite", "recap"):
            checked.findings.append(Finding(
                LOOK, "The quotation differs from the section as it reads "
                "now.", "differs", match))
        elif all(d.kind == "altered" for d in real):
            checked.findings.append(Finding(
                LOOK, "The words beside a change in brackets are not the "
                "original’s.", "altered", match))
        elif match.copy.long_s or match.copy.rough and all(
                d.kind == "spelling" and not d.sure for d in real):
            checked.findings.append(Finding(
                LOOK, "The words nearly match. The difference may be a "
                "misreading in the scanned text it was compared with.",
                "spelling", match))
        else:
            many = len(real)
            checked.findings.append(Finding(
                WRONG, "The quotation differs from the original"
                + (f" in {many} places." if many > 1 else "."), "differs",
                match))
    elif match.out_of_order:
        checked.findings.append(Finding(
            LOOK, "The parts of the quotation come in another order in the "
            "original.", "order", match))


def _place(checked: Checked, quoted: Quoted, match, case: Case,
           words: int) -> None:
    """Say whether it is on the page cited."""
    cited = checked.cited
    if cited.kind not in ("cite", "recap"):
        return
    found, pages = _paged(quoted, match, case)
    if found is not None and not found.pages():
        if not cited.notes and words >= _FEW_WORDS:
            checked.findings.append(Finding(
                UNSURE, "The words are in the case, in what seems to be a "
                "footnote; its page could not be checked.", "no-pages",
                match))
        return
    if found is None:
        if cited.pages and words >= _FEW_WORDS:
            checked.findings.append(Finding(
                UNSURE, "The words are in the case, but the page could not "
                "be checked: no free copy found shows "
                + ("Westlaw’s or LEXIS’s pages." if cited.starred
                   else "this report’s pages."), "no-pages", match)
                if match.exact else Finding(
                    UNSURE, "The page could not be checked.", "no-pages"))
        return
    where = found.pages()
    if not where:
        return
    checked.page = where[0]
    note = found.copy.note_at(found.start)
    if not cited.pages:
        if words >= _FEW_WORDS and not cited.notes:
            checked.findings.append(Finding(
                LOOK, f"No page is cited. The words are on page "
                f"{_span(where)}.", "no-pin", match))
        return
    if not quote_match.on_pages(where, pages):
        if words >= _FEW_WORDS - 1 and not (
                words < _FEW_WORDS and quoted.tie == LOOSE):
            level = WRONG if words > _FEW_WORDS + 1 else LOOK
            near = min(abs(p - q) for p in where for pair in pages
                       for q in pair)
            text = (f"The words are on page {_span(where)}, not "
                    f"{_named(pages)}.")
            if note is not None and near <= 2:
                level = LOOK        # the note may begin on the page cited
                text = (f"The words are in footnote {note.number or '?'}, "
                        f"which begins on page {_span(where)}, not "
                        f"{_named(pages)}.")
            checked.findings.append(Finding(level, text, "page", match))
        return
    if note is not None and note.number and not cited.notes \
            and words >= _FEW_WORDS:
        checked.findings.append(Finding(
            LOOK, f"The words are in footnote {note.number}, which the "
            "citation doesn’t say.", "footnote", match))
    elif not quoted.block and words >= 8 and not all(
            quote_match.on_pages([page], pages) for page in where):
        checked.findings.append(Finding(
            LOOK, f"The quotation runs over pages {_span(where)}; the brief "
            f"cites {_named(pages)}.", "runs-over", match))


def _paged(quoted: Quoted, match, case: Case) -> tuple:
    """The quotation's match in a copy with the pages of a report the brief
    cites, and the pages cited in it; (None, []) where there is none."""
    cited = case.cited if not quoted.cites else next(
        (c for c in quoted.cites if c.key == case.cited.key), case.cited)
    ways = [each for each in [cited, *cited.parallels]
            if each.kind == "cite"]
    for each in ways:
        if match.copy.paged_as(each.value):
            return match, each.pages or cited.pages
    if not cited.pages or all(cited.starred for cited in ways):
        return None, []
    for copy in case.copies():
        for each in ways:
            if copy.paged_as(each.value):
                there = quote_match.find(quoted.text, copy, each.pages)
                if there is not None and there.pages():
                    return there, each.pages or cited.pages
    return None, []


def _span(pages: list) -> str:
    return str(pages[0]) if len(pages) == 1 else f"{pages[0]}–{pages[-1]}"


def _named(pages: list) -> str:
    return ", ".join(str(a) if a == b else f"{a}–{b}" for a, b in pages)


# -- who wrote it --------------------------------------------------------------

_SEPARATE = ("dissent", "concurrence")
_SAID_RE = re.compile(r"dissent|concurr|separate\s+(?:opinion|writing)|"
                      r"opinion\s+of\s+[A-Z]|\bJJ?\.|\bC\.\s?J\.|statement",
                      re.IGNORECASE)


def _writer_agrees(match, cited: Cited) -> bool:
    kind = match.copy.part_at(match.start)[0]
    return (kind in _SEPARATE) == bool(
        re.search(r"dissent|concurr", cited.says, re.IGNORECASE))


def _writer(checked: Checked, match, cited: Cited) -> None:
    """Say so when the words are not the court's and the brief doesn't."""
    copy = match.copy
    if copy.is_adrift(match.start):
        return                      # a note gathered after another's opinion
    kind, label = copy.part_at(match.start)
    if cited.notes and not copy.notes:
        return                      # and whose note it is isn't known
    says, before = cited.says, cited.context + cited.earlier
    if kind in _SEPARATE:
        author = part_author(label) or ""
        surname = (re.findall(r"[A-Za-z’'-]{3,}", author) or [""])[-1]
        if _SAID_RE.search(says) or re.search(
                r"dissent|concurr", before + checked.quoted.text,
                re.IGNORECASE) or surname and surname.lower() in \
                before.lower():
            return
        whose = f"{author}’s {kind}" if author else f"a {kind}"
        checked.findings.append(Finding(
            WRONG if copy.notes else LOOK,
            f"The words are from {whose}, which the brief doesn’t say.",
            "writer", match))
    elif kind == "majority" and re.search(r"dissenting(?!\s+from)", says) \
            and not re.search(r"quoting|citing", says[:says.find("dissent")]):
        checked.findings.append(Finding(
            LOOK, "The brief says this is from a dissent; the words are in "
            "the opinion of the court.", "not-dissent", match))
    elif kind == "header" and _has_opinion(copy) \
            and not re.search(r"syllabus|headnote", says, re.IGNORECASE):
        checked.findings.append(Finding(
            LOOK, "The words are in the syllabus or headnotes, not in the "
            "opinion.", "syllabus", match))


#: What tells the reader that an opinion is not a majority's: that it is a
#: plurality's, or whose it is.
_PLURALITY_RE = re.compile(
    r"plurality|announc\w+\s+(?:the\s+)?judgment|judgment\s+of\s+the\s+court|"
    r"(?:lead|joint|controlling)\s+opinion|\bmarks\s+v\.", re.IGNORECASE)


def _calls_plurality(cited: Cited) -> bool:
    return bool(_PLURALITY_RE.search(
        f"{cited.says} {cited.context} {cited.earlier}")
        or re.search(r"\bopinion\s+of\s+[A-Z]|\bJJ?\.|\bC\.\s?J\.",
                     cited.says))


def _plurality(checked: Checked, match, case: Case) -> None:
    """Say so when the words are the lead opinion's and do not speak for the
    court, and the brief doesn't."""
    copy = match.copy
    if case.called_plurality or copy.is_adrift(match.start):
        return
    part = pluralities.of(copy).part(match.start)
    if part is None:
        return
    _say_plurality(checked, part, match)


def _say_plurality(checked: Checked, part: str, match=None) -> None:
    text = ("This is a plurality opinion: it announced the judgment of the "
            "court, but no majority joined it."
            if not part else
            ("The words are" if match else "The page cited is")
            + (" in a Part" if part == "?" else f" in Part {part}")
            + " of the opinion that only a plurality joined.")
    checked.findings.append(Finding(
        LOOK, f"{text} The brief doesn’t say so.", "plurality", match))


def _cited_plurality(cited: Cited, case: Case) -> Optional[Checked]:
    """A citation, with no quotation, of a plurality's opinion or of a page
    of its Parts."""
    copy = next(case.copies(), None)
    if copy is None:
        return None
    found = pluralities.of(copy)
    if found.lead is None:
        return None
    part: Optional[str] = ""
    if not found.lead.whole:
        # The page says which Part, if there is one.
        pages = [low for low, _high in cited.pages] \
            if copy.paged_as(cited.value) and not cited.notes else []
        parts = {found.part(place) for page in pages
                 for place in _along(copy, page)}
        if not parts or None in parts:
            return None
        part = parts.pop() if len(parts) == 1 else "?"
    checked = Checked(cited)
    _say_plurality(checked, part)
    return checked


def _along(copy, page: int) -> list:
    """Places down the *page* of *copy*, close enough to tell its Parts."""
    out = []
    for i, (start, number) in enumerate(copy.pages):
        if number == page:
            end = copy.pages[i + 1][0] if i + 1 < len(copy.pages) \
                else len(copy.text)
            out += [*range(start, end, 200), max(start, end - 1)]
    return out or [-1]


def _has_opinion(copy) -> bool:
    """Whether the opinion itself is told apart from what precedes it."""
    edges = [*copy.parts, (len(copy.text), "", "")]
    header = sum(b[0] - a[0] for a, b in zip(edges, edges[1:])
                 if a[1] == "header")
    body = sum(b[0] - a[0] for a, b in zip(edges, edges[1:])
               if a[1] != "header")
    return body > max(4000, header)


# ---------------------------------------------------------------------------
# A citation
# ---------------------------------------------------------------------------

def check_cite(cited: Cited, case: Case) -> Optional[Checked]:
    """What is found of a citation of a case in a report, by itself."""
    if cited.kind != "cite":
        return None
    record = case.record
    checked = Checked(cited)
    say = checked.findings.append
    first = parse_reporter_cite(cited.value) if cited.full else None
    before = [low for low, _high in cited.pages if first
              and not cited.starred and low < first.page]
    if before:
        say(Finding(
            WRONG, f"Page {before[0]} comes before page {first.page}, where "
            f"the case is said to begin.{_meant(record)}", "first-page"))
        return checked
    if record.state == "absent":
        if not cited.full:
            return None             # said where it is cited in full
        meant = _meant(record)
        if record.inside:
            cite, name = record.inside
            if cited.name and may_be_named(cited.name, [name]):
                say(Finding(LOOK, f"{name} begins at {cite}, not at "
                            f"{cited.value}.", "first-page"))
            else:
                say(Finding(WRONG, f"No case begins at {cited.value}. That "
                            f"page is in {name}, {cite}.{meant}", "no-case"))
        else:
            say(Finding(WRONG, f"No case was found at {cited.value}."
                        f"{meant or ' Make sure that it exists.'}",
                        "no-case"))
        return checked
    if record.state != "found":
        if cited.full and record.state != "other" and not re.search(
                r"cert(?:iorari|\.)\s+(?:denied|granted|dismissed)\W*$",
                cited.context):
            if record.meant:
                say(Finding(LOOK, f"{record.meant[1]} is {record.meant[0]}; "
                            f"{cited.value} is among the Court’s orders.",
                            "first-page"))
                return checked
            say(Finding(
                UNSURE, "This case is not in the free collections, which "
                "lack many of this report’s." if record.state == "unlisted"
                else "This case could not be looked up.", "not-looked-up"))
            return checked
        return None
    if cited.name and record.names and (
            cited.full or cited.other_case) and not may_be_named(
                cited.name, record.names) and (
                    together := _captioned(cited.name, case)) is not True:
        text = (f"The case at {cited.value} is {record.name}, not "
                f"{cited.name}.{_meant(record)}")
        if together is None:
            text += (" Several cases were decided together there, and it may "
                     "be one of the others.")
        say(Finding(LOOK if together is None else WRONG, text, "name"))
        return checked              # another case's year would say no more
    if cited.full:
        _check_date(cited, record, say)
    again = re.match(r"(?:id|ibid)\.", cited.written, re.IGNORECASE)
    for low, high in cited.pages:
        if cited.starred or again:
            break
        if record.first is not None and low < record.first or (
                record.last is not None and low > record.last):
            runs = (f"{record.first}–{record.last}" if record.last
                    else f"from {record.first}")
            say(Finding(WRONG, f"There is no page {low} in this case, which "
                        f"runs {runs}.", "beyond"))
            break
    return checked if checked.findings else None


#: A case an opinion's opening cites: "Roe v. Wade, 410 U.S. 113".
_CITED_THERE_RE = re.compile(
    r"[^,;()]{0,80}\bv\.\s[^;()]{1,80}?,\s*\d+\s+[A-Z][\w. ]{0,12}\d")
_DOCKET_RE = re.compile(r"\bNos?\.\s*(\d+[-–]\d+)")


def _captioned(name: str, case: Case) -> Optional[bool]:
    """Whether the case's text opens with both parties of *name*: one of
    several cases decided together, listed by another's.  None if several
    were, and their names are not given."""
    parties = name_parties(name)
    copy = next(case.copies(), None)
    if copy is None or len(parties) != 2:
        return False
    text = copy.text[:4000]
    opening = set(name_tokens(_CITED_THERE_RE.sub(" ", text)))
    if all(party_overlap(party, opening) >= 0.6 for party in parties):
        return True
    return None if len(set(_DOCKET_RE.findall(text))) > 1 else False


def _meant(record: Record) -> str:
    return f" {record.meant[1]} is {record.meant[0]}." if record.meant else ""


def may_be_named(name: str, names: list) -> bool:
    """Whether *name* may be one of *names*, given the ways a brief shortens
    a name."""
    name = re.sub(r"\s*\((?:[^()]*)\)\s*$", "", name)
    sides = name_parties(name)
    # "United States" is a party to very many, and says little.
    telling = not any(is_common_party(side) for side in sides)
    for each in names:
        if (is_the_named_case(name, each) or is_the_named_case(each, name)
                or telling and name_match_score(name, each) >= 0.5
                or names_a_consolidated_case(name, each)):
            return True
        others = name_parties(each)
        if any(party_overlap(a, b) >= 0.5 or party_overlap(b, a) >= 0.5
               for a in sides for b in others
               if a and b and not is_common_party(a)
               and not is_common_party(b)):
            return True
        if _initials_agree(name, each):
            return True
    return not sides


def _initials_agree(name: str, other: str) -> bool:
    """"NRDC v. EPA" and the names those letters begin."""
    def letters(text: str) -> str:
        return "".join(w[0] for w in re.findall(r"[A-Za-z]+", text)
                       if w.lower() not in ("of", "the", "and", "for", "v"))

    short = [w for w in re.findall(r"\b[A-Z][A-Z.&]{1,9}\b", name)]
    whole = letters(other).upper()
    return any(re.sub(r"[^A-Z]", "", w) in whole for w in short
               if len(re.sub(r"[^A-Z]", "", w)) >= 2)


def _check_date(cited: Cited, record: Record, say) -> None:
    years = [y for y in record.years if y]
    if cited.year and years and cited.year not in years:
        said = " or ".join(dict.fromkeys(years))
        say(Finding(
            LOOK, f"The case was decided in {said}, not {cited.year}."
            if record.first is not None else
            f"CourtListener dates this case {said}, not {cited.year}.",
            "year"))
    if cited.court and record.courts and not any(
            may_be_court(cited.court, court) for court in record.courts):
        court = record.courts[0]
        say(Finding(
            LOOK, "The court is "
            f"{COURT_BLUEBOOK.get(court) or 'the Supreme Court'}, not "
            f"{cited.court}.", "court"))


def may_be_court(cited: str, other: str) -> bool:
    """Whether *cited*, a court as a brief abbreviates it, may be the one with
    the id *other*."""
    one = court_id_named(cited)
    if one not in COURT_BLUEBOOK:
        return True
    if undivided_court(one) == undivided_court(other):
        return True
    if other == "scotus":
        return False
    if other not in COURT_BLUEBOOK:
        return True                 # a court not known by name: no telling
    state = state_of_court(one)
    # A state's courts have changed names and districts too often to say.
    return bool(state) and state == state_of_court(other)


# ---------------------------------------------------------------------------
# The whole brief
# ---------------------------------------------------------------------------

@dataclass
class Report:
    brief: Brief
    checked: list = field(default_factory=list)
    cases: int = 0
    stopped: bool = False
    #: What each citation is of, by its key (Cited.key): a :class:`Case`.
    cases_cited: dict = field(default_factory=dict)

    def of(self, *levels: str) -> list:
        return [c for c in self.checked if c.level in levels]


def check(brief: Brief, library, *, progress: Callable = lambda *_a: None,
          stopped: Callable[[], bool] = lambda: False,
          workers: int = 3) -> Report:
    """Check *brief*, saying ``progress(done, total, checked)`` with what was
    found of each case as it is; ``stopped()`` gives it up."""
    cases: dict = {}
    for cited in brief.cites:
        if cited.kind and (cited.key not in cases
                           or cited.full and not cases[cited.key].full):
            cases[cited.key] = cited
    _note_other_names(brief)
    cases = {key: library.case(cited) for key, cited in cases.items()}
    cases = {key: case for key, case in cases.items() if case is not None}
    for cited in brief.cites:
        if cited.key in cases and _calls_plurality(cited):
            cases[cited.key].called_plurality = True
    by_case: dict = {key: [] for key in cases}
    for quoted in brief.quotes:
        if quoted.cites[0].key in by_case:
            by_case[quoted.cites[0].key].append(quoted)
    report = Report(brief, cases=sum(1 for key in cases
                                     if key[0] in ("cite", "recap")),
                    cases_cited=cases)
    library.look_up([case.cited for case in cases.values()])

    def one(key: tuple) -> list:
        out = []
        # What is said once of a case is said in the text, not its table.
        for cited in sorted(brief.cites, key=lambda c: c.listed):
            if cited.key == key and not stopped():
                out.append(check_cite(cited, cases[key]))
        for quoted in by_case[key]:
            if stopped():
                break
            out.append(_check_block(quoted, cases[key]) if quoted.block
                       else check_quote(quoted, cases))
        out += pluralities_cited(key, out)
        out = _once([c for c in out if c is not None])
        for each in out:
            if each.cited.key in cases:
                each.name = cases[each.cited.key].record.name
        return out

    def pluralities_cited(key: tuple, found: list) -> list:
        """The places that cite a plurality of the Supreme Court's and quote
        nothing of it, if no quotation is said to be of one."""
        case = cases[key]
        # Not worth fetching its text for, where that must be asked of
        # CourtListener.
        if (key[0] != "cite" or case.called_plurality or stopped()
                or case.record.first is None and not case.got()
                or "scotus" not in case.record.courts
                or any(f.code in ("plurality", "name", "no-case")
                       for c in found if c for f in c.findings)):
            return []
        quoted = {q.cites[0].start for q in by_case[key]}
        for cited in sorted(brief.cites, key=lambda c: (c.listed, c.start)):
            if cited.key == key and cited.start not in quoted:
                got = _cited_plurality(cited, case)
                if got is not None:
                    return [got]
        return []

    pool = ThreadPoolExecutor(workers, thread_name_prefix="brief-check")
    running = [pool.submit(one, key) for key in cases]
    done, left = 0, set(running)
    while left and not stopped():
        # Woken now and then to see whether it is to stop.
        finished, left = wait(left, 0.3, FIRST_COMPLETED)
        for each in finished:
            done += 1
            try:
                found = each.result()
            except Exception as exc:
                print(f"[brief-check] {type(exc).__name__}: {exc}")
                continue
            report.checked += found
            progress(done, len(running), found)
    report.stopped = bool(left)
    # What is under way when it is stopped ends by itself.
    pool.shutdown(wait=not left, cancel_futures=True)
    report.checked.sort(key=lambda c: (c.start, c.cited.start))
    return report


def _note_other_names(brief: Brief) -> None:
    """Mark each short citation whose name is another case's that the brief
    cites, and not its own's: "Doe, 410 U.S. at 120", of Roe's volume."""
    named: dict = {}
    for cited in brief.cites:
        if cited.full and cited.name:
            named.setdefault(cited.key, set()).add(cited.name)
    for cited in brief.cites:
        if cited.full or not cited.name or cited.key not in named:
            continue
        cited.other_case = not may_be_named(
            cited.name, list(named[cited.key])) and any(
                may_be_named(cited.name, list(names))
                for key, names in named.items() if key != cited.key)


def _once(checked: list) -> list:
    """*checked* with what is true of the case said only the first time."""
    said, out = set(), []
    for each in checked:
        each.findings = [f for f in each.findings if f.code not in (
            "name", "year", "court", "no-case", "first-page",
            "not-looked-up") or (f.code, f.text) not in said]
        said.update((f.code, f.text) for f in each.findings)
        if each.findings:
            out.append(each)
    return out


def _check_block(quoted: Quoted, case: Case) -> Optional[Checked]:
    """A passage set out as a quotation, if it is one."""
    for copy in case.copies():
        got = quote_match.find_block(quoted.text, copy)
        if got is not None:
            start = got[0]
            taken = Quoted(quoted.start + start, quoted.end,
                           quoted.text[start:], quoted.cites, block=True)
            return check_quote(taken, {case.cited.key: case})
        break                       # the first copy tells
    return None


__all__ = ["Case", "Checked", "FINE", "Finding", "LOOK", "Record", "Report",
           "UNSURE", "WRONG", "check", "check_cite", "check_quote"]
