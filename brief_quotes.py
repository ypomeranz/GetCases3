"""What a brief quotes, and which citation each quotation rests on.

:func:`read_brief` reads the text of a brief into its citations of cases (each
a :class:`Cited`, with the pages it names and what its parentheticals say) and
its quotations (each a :class:`Quoted`, tied to the citation that supports
it).  Nothing here looks at what was quoted: see :mod:`brief_check`.

A quotation is tied to a citation only where the text leaves no doubt: the
citation follows it, with no other sentence between; or it is in the
citation's own parenthetical; or the citation comes before it in the same
sentence.  Whatever else stands in between — a record cite, a book, a law
review — is what is being quoted instead.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Optional

import brief_compiler
import citations
import smart_quotes


@dataclass
class Cited:
    """One place a brief cites a case, statute or other source."""

    start: int
    end: int
    kind: str                       # as detect_links gives it; "" for others
    value: str = ""                 # what it opens, without the page
    pages: list = field(default_factory=list)   # [(first, last), …]
    notes: list = field(default_factory=list)   # footnotes named, as strings
    starred: bool = False           # the pages are Westlaw's or LEXIS's
    name: str = ""
    full: bool = False              # cites the volume and first page
    year: str = ""
    court: str = ""
    says: str = ""                  # its parentheticals after the date
    context: str = ""               # the sentence it follows
    parallels: list = field(default_factory=list)
    #: In a table of authorities.
    listed: bool = False
    #: What was said where it was last cited, close before.
    earlier: str = ""
    #: As it is written; and whether a short one bears another case's name.
    written: str = ""
    other_case: bool = False

    @property
    def is_case(self) -> bool:
        return self.kind in ("cite", "recap")

    @property
    def key(self) -> tuple:
        return self.kind, self.value


@dataclass
class Quoted:
    """One quotation, or a passage set out as one, with the citation that
    supports it: the first of *cites*, and any others in the same string."""

    start: int
    end: int
    text: str
    cites: list
    block: bool = False
    #: How sure it is that the citation is of these words: BESIDE it, or in
    #: its parenthetical; in the SAME sentence; or LOOSE, being cited for the
    #: sentence before, or by a signal such as "cf.".
    tie: str = "beside"


BESIDE, SAME, LOOSE = "beside", "same", "loose"
#: Not tied at all: "“comply or else.” Cf. Roe" quotes no case.
_COMPARED = "compared"


@dataclass
class Brief:
    text: str
    cites: list
    quotes: list
    #: Quotations with no citation that is surely theirs.
    loose: int = 0


# ---------------------------------------------------------------------------
# Citations
# ---------------------------------------------------------------------------

_YEAR = r"(?:1[6-9]|20)\d\d"
#: The court and year closing a citation.
_COURT_YEAR_RE = re.compile(
    r"\s*\(((?:[^()]|\([^()]*\))*?)\b(" + _YEAR + r")[a-z]?\)")
#: One page or a range of them, with its footnotes.
_PIN_RE = re.compile(
    r"\s*(?:,|&|and)?\s*(?:at\s+)?(\*?)(\d{1,6})(?:\s*[-–—]\s*\*?(\d{1,6}))?"
    r"(?!\d|\s*(?!and\b|n\.|nn\.|note)[A-Z][A-Za-z.]*\s)")
_NOTE_PINS_RE = re.compile(
    r"\s*(?:,|&|and)?\s*(?:nn?\.|(?:foot)?notes?\s)\s*"
    r"(\d{1,3}(?:\s*(?:,|&|and\b|[-–])\s*(?:n\.\s*)?\d{1,6}(?!\s+[A-Z]))*)")
#: A citation of something the app does not open, which a quotation or an
#: "Id." after it means: the record, a brief, a book, an article.
_OTHER_RE = re.compile(
    r"\b(?:J\.\s?A\.|Pet\.\s?(?:App|Br)\.|(?:C\.\s?A\.\s?)?App\.|"
    r"C\.\s?A\.\s?(?:ROA|Rec|J\.A)\.?|ROA\.?|R\.|Tr\.|Dkt\.|ECF(?:\sNo\.)?|"
    r"Doc\.|Compl\.|(?:Pet\.|Resp\.|U\.S\.|Gov['’]t|Opp\.|Opening|Reply)"
    r"\s?(?:Br|Opp|Cert)?\.?|BIO|Br\.|Slip\s[Oo]p\.)\s*"
    r"(?:at\s+|¶+\s*|No\.\s*)?\d+a?\b"
    r"|(?<=[”.,;?])\s+[A-Z][\w’'-]+(?:\s+&\s+[A-Z][\w’'-]+)?\s+"
    r"\d{2,4}(?:[-–]\d+)?(?=[.;,)—])"
    r"|\b[A-Z][\w’'-]+,\s+supra(?:\s+n(?:ote|\.)\s?\d+)?,?\s+at\s+\d+"
    r"|\bJA\s?\d+|\b[A-Z]{2,5}\.?\d{2,5}(?:[-–]\d+)?\b|https?://\S+(?:\s+\(last\s[^()]*\))?"
    r"|\b\d+\s+(?:Eng\.\s?Rep|E\.\s?R)\.\s*\d+(?:,\s*\d+)?"
    r"(?:\s*\(\d{4}\))?"
    r"|\b\d{0,2}\s*[A-Z][\w.’']+\s+(?:on\s+)?[A-Z][\w.’' ]{2,40}"
    r"§+\s?\d[\w.:\[\]()–-]*"
    r"|\b\d{1,4}\s+\([^()]{0,60}\b" + _YEAR + r"\)"
    r"|\b\d{1,3}\s+(?:[A-Z][\w.’']*\s+(?:&\s+|of\s+)?){1,6}(?:Rev|J|L\.J|"
    r"Q|Rep|F|Rec|Reg|Stat|Forum|Online)\.\s*(?:\d+|_+)")
_ID_RE = re.compile(r"\b(?:Id|id|Ibid|ibid)\.(?!\s*,?\s*(?:at\s|§))")


def _pins(text: str, at: int) -> "tuple[list, list, bool, int]":
    """The pages, the footnotes, whether they are starred, and the end of the
    pin cite written at *at*."""
    pages: list = []
    notes: list = []
    starred = False
    while True:
        found = _PIN_RE.match(text, at)
        if not found:
            break
        star, first, last = found.groups()
        starred = starred or bool(star)
        low = int(first)
        high = low
        if last:
            # "152-53" is 152 to 153.
            high = int(first[:max(0, len(first) - len(last))] + last)
            if not low <= high <= low + 400:
                high = low
        pages.append((low, high))
        at = found.end()
        noted = _NOTE_PINS_RE.match(text, at)
        if not noted:
            continue
        at, last = noted.end(), 0
        for number in re.finditer(r"\d+", noted.group(1)):
            if last and int(number.group()) >= max(pages[-1][0], last + 20):
                # "843-44 & nn.9, 11, 865-66": pages again.
                at = noted.start(1) + number.start()
                break
            last = int(number.group())
            notes.append(number.group())
    return pages, notes, starred, at


def _parentheticals(text: str, at: int) -> "tuple[str, int]":
    """The run of parentheticals beginning at *at*, and its end."""
    start = at
    while True:
        opened = re.compile(r"\s*\(").match(text, at)
        if not opened:
            return text[start:at], at
        depth, i = 0, opened.end() - 1
        while i < min(len(text), at + 3000):
            depth += (text[i] == "(") - (text[i] == ")")
            i += 1
            if not depth:
                break
        if depth:
            return text[start:at], at
        at = i


def _closing(text: str, at: int) -> int:
    """How far past *at* the first parenthetical there ends."""
    depth = 0
    for i, ch in enumerate(text[at:at + 3000]):
        depth += (ch == "(") - (ch == ")")
        if ch == ")" and not depth:
            return i + 1
    return 0


def _read_cites(text: str) -> "list[Cited]":
    found: list[Cited] = []
    for start, end, (kind, value) in citations.detect_links(text):
        value = str(value)
        link = text[start:end]
        if kind not in ("cite", "recap"):
            found.append(Cited(start, end, kind, value))
            continue
        base = value.split("@", 1)[0].strip() if kind == "cite" else value
        cited = Cited(start, end, kind, base)
        last = found[-1] if found else None
        if (link.startswith(",") and last is not None
                and last.key == cited.key):
            # ", 155 (1973)": a further page of the citation just read.
            pages, notes, _star, stop = _pins(text, start)
            if last.end <= start and pages:
                last.pages += [each for each in pages
                               if each not in last.pages]
                last.notes += notes
                _finish(last, text, max(stop, last.end))
            continue
        shown = re.search(r"\s+".join(map(re.escape, base.split())), link) \
            if kind == "cite" else re.search(
                r"\d{4}\s+(?:WL|(?:[\w.]+\s+){1,4}LEXIS)\s+\d+", link)
        cited.full = bool(shown)
        if kind == "cite":
            cited.name = brief_compiler._name_in_link(link, base)
            pinned = value.partition("@")[2]
        else:
            cited.name = brief_compiler._recap_name(value, link)
            pinned = ""
        short = re.search(r"\bat\s+(?=\*?\d)", link)
        if shown:
            at = start + shown.end()
        elif short:
            at = start + short.start()
        else:
            # Its first page and pin are written some other way ("Id. n.4",
            # a reporter by another name): what the detector made of it.
            page, notes = citations.split_note_pin(pinned)
            if page.isdigit():
                cited.pages = [(int(page), int(page))]
            cited.notes = notes
            _finish(cited, text, end)
            found.append(cited)
            continue
        cited.pages, cited.notes, cited.starred, stop = _pins(text, at)
        if not cited.pages and pinned:
            page, notes = citations.split_note_pin(pinned)
            if page.isdigit():
                cited.pages = [(int(page), int(page))]
            cited.notes = notes
        _finish(cited, text, max(at, stop))
        cited.end = max(cited.end, end)
        found.append(cited)
    return found


_PARALLEL_PAGES_RE = re.compile(
    r"(?:,\s*\d{1,4}\s+[A-Z][\w.’']*(?:\s[\w.’']+){0,3},?\s+at\s+\d+"
    r"(?:\s*[-–]\s*\d+)?)*")


def _finish(cited: Cited, text: str, at: int) -> None:
    """Read the court, the year and the parentheticals written at *at*, or
    after the pages of a parallel report there ("410 U.S., at 160, 93 S. Ct.
    at 733 (Rehnquist, J., dissenting)")."""
    at = _PARALLEL_PAGES_RE.match(text, at).end()
    dated = _COURT_YEAR_RE.match(text, at)
    if dated:
        court = re.sub(r"\s+", " ", dated.group(1)).strip(" ,")
        # "(2d Cir. Jan. 3, 2020)"
        court = re.sub(r",?\s*(?:Jan|Feb|Mar|Apr|May|June?|July?|Aug|Sept?|"
                       r"Oct|Nov|Dec)[a-z]*\.?\s*(?:\d{1,2})?$", "", court)
        cited.court, cited.year = court.strip(" ,"), dated.group(2)
        at = dated.end()
    cited.says, at = _parentheticals(text, at)
    cited.end = max(cited.end, at - len(cited.says))


def _with_others(text: str, cites: "list[Cited]") -> "list[Cited]":
    """*cites* with the other authorities among them, as cites of no kind,
    and each bare "Id." as another of what comes before it."""
    taken = [(c.start, c.end) for c in cites]

    def free(start: int, end: int) -> bool:
        return not any(s < end and start < e for s, e in taken)

    others = [Cited(m.start(), m.end(), "",
                    says=_parentheticals(text, m.end())[0])
              for m in _OTHER_RE.finditer(text) if free(m.start(), m.end())]
    marks = [m for m in _ID_RE.finditer(text) if free(m.start(), m.end())]
    listed = sorted(cites + others, key=lambda c: (c.start, -c.end))
    for m in marks:
        before = [c for c in listed if c.end <= m.start()]
        ahead = _in_parenthetical(text, before, m.start())
        last = ahead[-1] if ahead else None
        same = Cited(m.start(), m.end(), "")
        if last is not None and last.is_case and (
                m.start() - last.end < 2500):
            same = Cited(m.start(), m.end(), last.kind, last.value,
                         list(last.pages), list(last.notes), last.starred,
                         last.name)
            _finish(same, text, m.end())
            same.end = max(same.end, m.end())
        listed.append(same)
        listed.sort(key=lambda c: (c.start, -c.end))
    # "Milligan Br. 41; see also id. at 52": of the brief.
    for i, cited in enumerate(listed):
        if re.match(r"(?:id|ibid)\.", text[cited.start:cited.end],
                    re.IGNORECASE) and cited.kind:
            ahead = _in_parenthetical(text, listed[:i], cited.start)
            if ahead and not ahead[-1].kind:
                cited.kind = cited.value = ""
    return listed


def _in_parenthetical(text: str, cites: "list[Cited]", at: int) -> list:
    """*cites* less those inside a parenthetical closed before *at*, as the
    source of a quotation in "(quoting Roe, …)" is: an "Id." after it means
    the case it was quoted in."""
    kept = []
    for cited in cites:
        opened = text.rfind("(", max(0, cited.start - 40), cited.start)
        lead = text[opened:cited.start] if opened >= 0 else ""
        if re.match(r"\(\s*(?:quoting|citing|quotation|cleaned)", lead):
            closed = _parentheticals(text, opened)[1]
            if closed <= at and closed > opened:
                continue
        kept.append(cited)
    return kept


# ---------------------------------------------------------------------------
# Quotations
# ---------------------------------------------------------------------------

#: What may stand between a sentence and the citation supporting it.
_SIGNAL_RE = re.compile(
    r"(?:\b(?:see|accord|cf|but|also|e\.g|compare|contra|generally|and|"
    r"with|citing|quoting|in|as)\b[.,;:\s]*|[\s(\[—–-])*$", re.IGNORECASE)
_SENTENCE_END_RE = re.compile(
    r"(?P<word>[^\s.?!]*)[.?!][\"”’')\]]*[⁰-⁹]*\s+(?=[\"“‘'(\[]*[A-Z])")
_ABBREVIATED_RE = re.compile(
    r"(?:[A-Z]|Mr|Mrs|Ms|Dr|Jr|Sr|St|No|Nos|Inc|Co|Corp|Ltd|v|vs|Art|Sec|"
    r"Amend|Const|Cir|Ct|App|Rev|Stat|Fed|Reg|Cal|Tex|Fla|Va|Pa|Mass|Dist|"
    r"Div|Bd|Dep['’]t|Ass['’]n|Comm['’]n|Gov['’]t|Int['’]l|Nat['’]l|Univ|"
    r"Hon|Gen|Sen|Rep|cf|Cf|e\.g|i\.e|See|Id|id|Ibid|cl|pt|ed|al)")
#: Longest quotation taken for one: past it, a mark has gone missing.
_LONGEST = 4000


def _sentence_ends(text: str) -> list:
    """Where sentences end in *text*, as offsets just past each."""
    return [m.end() for m in _SENTENCE_END_RE.finditer(text)
            if not _ABBREVIATED_RE.fullmatch(m.group("word").lstrip("“\"(["))]


def _marked(text: str) -> "list[tuple[int, int]]":
    """The spans of *text* between a pair of double quotation marks."""
    spans, start = [], None
    for m in re.finditer("[“”]", text):
        if m.group() == "“":
            start = m.end()
        elif start is not None:
            if 0 < m.start() - start <= _LONGEST:
                spans.append((start, m.start()))
            start = None
    return spans


def _follows(text: str, quote_end: int, cite: Cited, ended: bool) -> bool:
    """Whether *cite* supports a quotation closing at *quote_end*: nothing but
    the rest of its sentence is between them.  *ended*: the quotation itself
    ends its sentence."""
    gap = text[quote_end:cite.start]
    if len(gap) > 700:
        return False
    core = _SIGNAL_RE.sub("", gap.lstrip("”’'\""))
    if ended:
        return not core.strip(" .,;:\n\t”’)⁰¹²³⁴⁵⁶⁷⁸⁹")
    # One sentence may end: right before the citation.
    ends = _sentence_ends(core + " X")
    return not ends or (len(ends) == 1 and ends[0] >= len(core.rstrip()))


_COMPARING_RE = re.compile(r"\b(?:cf|but|compare|contra|generally)\b",
                           re.IGNORECASE)
_SURE_SIGNAL_RE = re.compile(r"[\s(—–-]*(?:(?:see|accord|in|as)\b[,\s]*)?$",
                             re.IGNORECASE)


def _tie(text: str, quoted: "tuple[int, int]", cite: Cited) -> str:
    """How closely a quotation is tied to *cite* (see Quoted.tie)."""
    start, end = quoted
    if cite.start < end:
        return BESIDE if cite.says and start - cite.end < len(cite.says) \
            else LOOSE
    gap = text[end:cite.start].lstrip("”’'\"")
    signal = _SIGNAL_RE.search(gap)
    if _COMPARING_RE.search(signal.group()):
        return _COMPARED
    core = gap[:signal.start()].strip(" .,;:\n\t”’)⁰¹²³⁴⁵⁶⁷⁸⁹")
    if not core:
        # Words quoted from a case are cited to it without a signal.
        return LOOSE if re.search(r"[a-z]", signal.group()) else BESIDE
    if not _SURE_SIGNAL_RE.fullmatch(signal.group()):
        return LOOSE
    return LOOSE if re.search(r"[.?!][”’)\]]*[⁰-⁹]*\s*$",
                              gap[:signal.start()]) else SAME


def _enclosing(text: str, cites: "list[Cited]", at: int) -> Optional[Cited]:
    """The citation in whose parenthetical *at* is: "Roe, 410 U.S. at 152
    ("…")"."""
    for cited in reversed(cites):
        if cited.start > at:
            continue
        if at - cited.start > 3000:
            return None
        if cited.says:
            says = text.find(cited.says, cited.start)
            if says <= at < says + len(cited.says):
                return cited
    return None


def _string(text: str, cites: "list[Cited]", first: int) -> "list[Cited]":
    """The citation at index *first* and those cited in one string with it."""
    out = [cites[first]]
    at = cites[first].end + len(cites[first].says)
    for cited in cites[first + 1:]:
        inside = cited.start < at
        between = text[at:cited.start]
        if not inside and not re.fullmatch(
                r"[\s,;]*(?:(?:see|accord|cf|but|also|e\.g|and|citing|"
                r"quoting|with|compare)\b[.,\s]*)*", between, re.IGNORECASE):
            break
        out.append(cited)
        at = max(at, cited.end + len(cited.says))
    return out


def _source(text: str, cites: "list[Cited]", start: int, end: int) -> list:
    """The citations that support what is quoted from *start* to *end*; none
    where that is not plain."""
    around = _enclosing(text, cites, start)
    if around is not None:
        said = text.find(around.says, around.start)
        quoting = re.match(r"\s*\(\s*(?:quoting|citing)\b",
                           text[said:said + 30])
        if quoting and _parentheticals(text, said)[0] and \
                start < said + _closing(text, said):
            # "(quoting 4 Nimmer § 13.05, which says "…")"
            inside = [c for c in cites if said < c.start < start]
            return [inside[-1]] if inside else [Cited(start, start, "")]
        inner = [c for c in cites if around.start < c.start < start
                 and c.start >= around.end]
        # "(quoting Doe, 1 U.S. at 3 ("…"))": the inner one's.
        last = inner[-1] if inner and _follows(
            text, start - 1, inner[-1], False) else None
        return [last or around]
    ended = bool(re.search(r"[.?!]['’)\]]*\s*$", text[start:end]))
    for i, cited in enumerate(cites):
        if cited.start >= end:
            if _follows(text, end, cited, ended):
                return _string(text, cites, i)
            break
    before = [c for c in cites if c.end <= start]
    if before:
        cited = before[-1]
        between = text[cited.end + len(cited.says):start]
        if len(between) < 400 and not _sentence_ends(between + "X") \
                and ";" not in between and not (
                    text[cited.end - 1:cited.end] == "."
                    and re.match(r"\s*[\"“]?[A-Z]", between)):
            return [cited]
    return []


def _block_before(text: str, floor: int, cited: Cited) -> "tuple[int, int]":
    """The words before a citation that may be a passage set out as a
    quotation, which has no marks: back to *floor*, 400 words at most."""
    end = cited.start
    head = text[floor:end]
    signal = _SIGNAL_RE.search(head)
    end = floor + (signal.start() if signal else len(head))
    words = list(re.finditer(r"\S+", text[floor:end]))
    if len(words) < 30:
        return end, end
    return floor + words[max(0, len(words) - 400)].start(), end


#: The rest of an entry in a table of authorities.
_LEADERS_RE = re.compile(r"[^“”]{0,160}?(?:\.\s?){5}")


def read_brief(text: str) -> Brief:
    """The citations and quotations of *text*."""
    scanned = citations.scan_text(text)
    if scanned.count("“") < scanned.count('"') / 4:
        curled = smart_quotes.educate_quotes(scanned)
        scanned = curled if len(curled) == len(scanned) else scanned
    cites = _with_others(scanned, _read_cites(scanned))
    for cited in cites:
        cited.context = scanned[max(0, cited.start - 500):cited.start]
        cited.written = scanned[cited.start:cited.end]
        before = next((c for c in reversed(cites) if c.key == cited.key
                       and c.end <= cited.start), None)
        if before is not None and cited.start - before.end < 3000:
            cited.earlier = before.says or before.earlier
        cited.listed = bool(_LEADERS_RE.match(scanned, cited.end))
    _note_parallels(scanned, cites)
    quotes, loose = [], 0
    spans = _marked(scanned)
    for start, end in spans:
        if not re.search(r"\w", scanned[start:end]):
            continue
        sources = _source(scanned, cites, start, end)
        if sources and sources[0].kind:
            tie = _tie(scanned, (start, end), sources[0])
            if tie == _COMPARED:
                loose += 1
                continue
            quotes.append(Quoted(start, end, scanned[start:end], sources,
                                 tie=tie))
        else:
            loose += not sources
    # A passage set out by itself: the words before a citation that begins a
    # sentence, where no quotation is close by.
    for i, cited in enumerate(cites):
        if cited.kind != "cite" or not cited.pages or cited.listed:
            continue
        floor = max([c.end + len(c.says) for c in cites[:i]]
                    + [end for _s, end in spans if end < cited.start] + [0])
        start, end = _block_before(scanned, floor, cited)
        if end - start > 150 and re.search(r"[.?!]\s*$", scanned[start:end]):
            quotes.append(Quoted(start, end, scanned[start:end], [cited],
                                 block=True))
    quotes.sort(key=lambda q: q.start)
    return Brief(scanned, cites, quotes, loose)


def _note_parallels(text: str, cites: "list[Cited]") -> None:
    """Tell the citations of one case in several reporters of each other:
    "410 U.S. 113, 93 S. Ct. 705 (1973)"."""
    for one, other in zip(cites, cites[1:]):
        if (one.kind == other.kind == "cite" and one.value != other.value
                and not one.year and not other.name and other.full
                and re.fullmatch(r"[\s,]*", text[one.end:other.start])):
            other.name = one.name
            one.year, one.court = other.year, other.court
            one.says = one.says or other.says
            group = one.parallels + [one, other]
            for each in group:
                each.parallels = [c for c in group if c is not each]
