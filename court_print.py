"""A Supreme Court opinion read out of the plain text of the Court's own PDF.

CourtListener has a new opinion first as the text of a file from
supremecourt.gov, laid out as its pages are: a slip opinion, or the
preliminary print of the U.S. Reports, whose page numbers it gives.  Taken as
it stands that is lines cut at the margin, with each page's running head, the
print's "Page Proof Pending Publication" stamp and its footnotes in among the
sentences.  :func:`read` puts the paragraphs back together, divides them into
the syllabus, the Court's opinion and each separate writing, joins the notes to
their marks and sets the reporter's page numbers where the pages turn.

The slip opinion's text is the better of the two: the preliminary print's has
lost the second letter of every "fi" and "fl" ("fled" for "filed", "frst"),
and has nothing between the opinion and its footnotes to tell them apart.
"""

from __future__ import annotations

import re
from collections import Counter
from typing import Optional

from google_scholar import Block, OpinionPart, Span

_CITE_AS_RE = re.compile(
    r"^\s*Cite as:\s*\d+\s*U\.\s*S\.\s*(?:_+|\d+)\s*\(\d{4}\)\s+(\d+)\s*$")
_TERM_RE = re.compile(r"^\s*(?:(\d+)\s+)?(?:\(Slip Opinion\)\s+)?"
                      r"OCTOBER TERM, \d{4}(?:\s+(\d+))?\s*$")
_EVEN_HEAD_RE = re.compile(r"^\s*(\d+)\s{2,}(\S.*)$")
_PRELIMINARY_RE = re.compile(r"^\s*PRELIMINARY PRINT\s*$", re.MULTILINE)
#: The line under a page's title that says which writing the page is of.
_SECTION_RE = re.compile(
    r"^(?:Syllabus|Per Curiam|Opinion of the Court|Counsel|Decree|"
    r"Reporter.s Note|(?:Opinion|Statement|Appendix|Reporter)\b.{0,80}|"
    r"[A-Z][\w’'. ]{1,30}, (?:C\. )?JJ?\., .{3,80})$", re.IGNORECASE)
_NOTE_RULE_RE = re.compile(r"^\s{0,8}—{4,}\s*$")
_NOTE_MARK_RE = re.compile(r"^\s{0,7}(\d{1,3}|[*†‡]{1,3})(?:\s+|$|(?<=[*†‡]))")
_STAMP = "Page Proof Pending Publication"
_STAMP_LINE_RE = re.compile(r"^\s*Page\s+Proof\s+Pending\s+Publication\s*$")

_WHO = (r"(?:The )?(?:Chief )?Justice [A-Z][\w’'-]+")
_BYLINE_RE = re.compile(
    rf"^(?P<who>{_WHO})(?P<joined>, (?:with whom|joined by) .{{3,500}}?)?,? "
    r"(?P<role>(?:concurring|dissenting|respecting)\b(?:Nos?\.|[^.,]|"
    r",(?= (?:and|concurring|dissenting)\b)){0,200})"
    r"[.:]", re.IGNORECASE)
_COURTS_RE = re.compile(
    rf"^(?:{_WHO},? (?:delivered|announced)\b|Per Curiam\.)", re.IGNORECASE)

_BY_RE = re.compile(rf"{_WHO}", re.IGNORECASE)

#: Marks set in the lines as they are read, for what is not their words: a
#: page number and a note's number.
_PAGE, _NOTE, _END = "\x01", "\x02", "\x03"
_MARKED_RE = re.compile(rf"([{_PAGE}{_NOTE}])([^{_END}]*){_END}")


def is_preliminary(text: str) -> bool:
    """Whether it is the preliminary print's, not the slip opinion's."""
    return bool(_PRELIMINARY_RE.search(text[:400]))


def is_court_print(text: str) -> bool:
    """Whether *text* is that of a file of the Court's, page by page."""
    if not text or "\f" not in text:
        return False
    return bool(is_preliminary(text) or any(
        _CITE_AS_RE.match(line) for page in text.split("\f")[:4]
        for line in page.split("\n")[:3]))


# ---------------------------------------------------------------------------
# Pages
# ---------------------------------------------------------------------------

class _Page:
    def __init__(self, number: int, section: str, body: list,
                 notes: list) -> None:
        self.number, self.section = number, section
        self.body, self.notes = body, notes
        #: The notes that begin on it: the line of *notes* each begins at,
        #: its mark, and what it is known by in the whole opinion.
        self.starts: "dict[int, tuple[str, str]]" = {}


def _indent(line: str) -> int:
    return len(line) - len(line.lstrip())


def _unstamped(lines: "list[str]") -> "list[str]":
    """*lines* less the "Page Proof Pending Publication" across them.  Where
    its words fell on a line of the opinion's, they cut that line in pieces,
    which are put back together."""
    out: list = []
    i = 0
    while i < len(lines):
        line = lines[i]
        if _STAMP_LINE_RE.match(line):
            i += 1
            continue
        if re.match(r"^\s*Page(?:\s+Proof)?\s*$", line):
            left = _STAMP.split()[len(line.split()):]
            pieces: list = []
            at = i + 1
            while left and at < len(lines) and at <= i + 4:
                piece = lines[at]
                while left:
                    m = re.search(rf"{left[0]}(?=\s{{2,}}|\s*$)", piece)
                    if not m:
                        break
                    piece = piece[:m.start()] + "  " + piece[m.end():]
                    left.pop(0)
                pieces.append(piece)
                at += 1
            if not left:
                # What followed the stamp's last word on the paper is on a
                # line of its own, set far in.
                if (at < len(lines) and pieces and pieces[-1].strip()
                        and _indent(lines[at]) >= 25
                        and _indent(lines[at]) >= len(pieces[-1].rstrip()) - 4):
                    pieces.append(lines[at])
                    at += 1
                words = " ".join(" ".join(pieces).split())
                if words:
                    out.append(" " * _indent(next(
                        p for p in pieces if p.strip())) + words)
                i = at
                continue
        out.append(line)
        i += 1
    return out


def _headless(lines: "list[str]") -> "Optional[tuple[int, str, list]]":
    """A page's number, its section and its lines under the running head; None
    for one with no head, as a cover."""
    at = next((i for i, line in enumerate(lines) if line.strip()), None)
    if at is None:
        return None
    first = lines[at]
    m = _CITE_AS_RE.match(first) or _TERM_RE.match(first)
    if m:
        number = next((g for g in m.groups() if g), "")
    else:
        m = _EVEN_HEAD_RE.match(first)
        number = m.group(1) if m else ""
    if not number:
        return None
    # The title's lines, then the section's, set apart from what is under
    # them by a blank line.
    section = ""
    i = at + 1
    while i < min(len(lines), at + 9):
        words = lines[i].strip()
        if words and _SECTION_RE.match(words):
            section = words
            i += 1
            # A section named on two lines: "Gorsuch, J., concurring in part"
            # / "and dissenting in part".
            if i < len(lines) and lines[i].strip() and _indent(lines[i]) > 9:
                section += " " + lines[i].strip()
                i += 1
            break
        i += 1
    else:
        i = at + 1
    return int(number), section, lines[i:]


def _split_notes(lines: "list[str]", wide: int, open_note: bool,
                 due: int) -> "tuple[list, list]":
    """A page's lines, divided into the opinion's and its footnotes', where
    *open_note* says one was going on as the page before ended and *due* is
    the next one's number.  A slip opinion rules a line between them; the
    print only sets the notes smaller, so that their lines are longer."""
    for i, line in enumerate(lines):
        if _NOTE_RULE_RE.match(line):
            return lines[:i], lines[i + 1:]
    if not wide:
        return lines, []

    def mark(i: int) -> str:
        m = _NOTE_MARK_RE.match(lines[i])
        if not m or not (i + 1 < len(lines)):
            return ""
        return m.group(1)

    def starts_note(i: int) -> bool:
        found = mark(i)
        return (found in (str(due), "1") and _indent(lines[i]) >= 1) or (
            found[:1] in tuple("*†‡") and bool(found)
            and not re.match(r"^\s*\*\s+\*", lines[i]))

    weight = [0] * len(lines)
    for i, line in enumerate(lines):
        n = len(line.strip())
        if n >= wide:
            weight[i] = 1
        elif 48 <= n and _indent(line) < 6:
            weight[i] = -1
    best, at = 0, len(lines)
    total = 0
    for i in range(len(lines) - 1, -1, -1):
        total += weight[i]
        if not lines[i].strip():
            continue
        if starts_note(i) and total >= 0:
            score = total + 2
        elif open_note and total > 0:
            score = total
        else:
            continue
        if score > best:
            best, at = score, i
    return lines[:at], lines[at:]


def _pages(text: str) -> "list[_Page]":
    raw = []
    for page in text.replace("\r\n", "\n").split("\f"):
        found = _headless(_unstamped(page.split("\n")))
        if found:
            raw.append(found)
    preliminary = is_preliminary(text)
    # The opinion's own measure, and so what is wider than it.
    lengths = Counter(
        len(line.strip()) for _n, section, lines in raw
        if section.lower() != "syllabus" for line in lines
        if 50 <= len(line.strip()) <= 66)
    usual = sorted(lengths.elements())
    wide = (usual[int(len(usual) * .9)] + 3) if preliminary and usual else 0

    pages: list = []
    open_note, due, last, series, stars = False, 1, None, 0, 0
    for number, section, lines in raw:
        if section.lower() == "syllabus":
            pages.append(_Page(number, section, lines, []))
            continue
        body, notes = _split_notes(lines, wide, open_note, due)
        open_note = bool(notes)
        last = _Page(number, section, body, notes)
        for i, line in enumerate(notes):
            m = _NOTE_MARK_RE.match(line)
            if not m:
                continue
            mark = m.group(1)
            if not mark.isdigit():
                stars += 1
                last.starts[i] = mark, f"s{stars}.{mark}"
            elif int(mark) == due or (mark == "1" and _indent(line)):
                if mark == "1":
                    series += 1     # each writing's begin again
                due = int(mark) + 1
                last.starts[i] = mark, f"{series}.{mark}"
        pages.append(last)
    return pages


# ---------------------------------------------------------------------------
# Words
# ---------------------------------------------------------------------------

def _mark_notes(page: _Page, before: "Optional[_Page]") -> None:
    """Set the number of each of the *page*'s notes apart from the words it
    follows in the opinion, on it or on the page *before*."""
    after = 0
    for number, ident in page.starts.values():
        mark = re.escape(number)
        called = re.compile(
            rf"(?<=[.,;:?!’”'\"\)\]a-z—])(?:(?<=[’”])\s)?{mark}"
            r"(?=\s|$|—|[)’”])" if number.isdigit() else
            rf"(?<=\S){mark}(?!\S)")
        # The number may stand a space off, at the end of a line.
        apart = re.compile(rf"(?<=[.,’”])(?<!\bn\.)(?<!No\.) +{mark}\s*$")
        places = [(page.body, i, pattern) for pattern in (called, apart)
                  for i in range(after, len(page.body))]
        if before is not None and not after:
            places += [(before.body, i, called)
                       for i in range(len(before.body))[::-1]]
        for body, i, pattern in places:
            found = pattern.search(body[i])
            if found:
                body[i] = (body[i][:found.start()].rstrip()
                           + f"{_NOTE}{ident}{_END}" + body[i][found.end():])
                after = i if body is page.body else 0
                break


class _Joiner:
    """Puts lines together into paragraphs, and words cut at the margin with
    them."""

    def __init__(self, text: str) -> None:
        self._compounds = {m.lower() for m in re.findall(
            r"\b[A-Za-z]+-[a-z]+\b", text)}
        self._words = set(re.findall(r"[a-z]+", text.lower()))

    def join(self, before: str, line: str) -> str:
        if not before:
            return line
        lead = re.match(rf"(?:{_PAGE}[^{_END}]*{_END})?", line).group()
        rest = line[len(lead):]
        if lead and lead == line:
            return before + lead
        turned = re.search(rf"(?:{_PAGE}[^{_END}]*{_END})$", before)
        plain = before[:turned.start()] if turned else before
        front = re.search(r"([\w’]+)-$", plain)
        back = re.match(r"[\w’]+", rest)
        if front and back:
            first, second = front.group(1), back.group()
            kept = not second[0].islower() or (
                (first + second).lower() not in self._words
                and (rest[back.end():][:1] == "-"
                     or f"{first}-{second}".lower() in self._compounds))
            if not kept:
                plain = plain[:-1]
            return plain + (turned.group() if turned else "") + lead + rest
        if re.search(r"[—–/]$", plain) or (turned and not lead):
            return before + ("" if re.search(r"[—–/]$", plain) else " ") + rest
        return before + " " + lead + rest


# ---------------------------------------------------------------------------
# Paragraphs
# ---------------------------------------------------------------------------

#: How a paragraph's last words end.
_ENDED_RE = re.compile(rf"[.?!:*][’”\)\]]*(?:{_NOTE}[^{_END}]*{_END})?$")


class _Paragraph:
    def __init__(self, kind: str, text: str) -> None:
        self.kind, self.text = kind, text


def _paragraphs(pages: "list[_Page]", joiner: _Joiner) -> "list[_Paragraph]":
    """The paragraphs of the *pages*' bodies, one going on over the page."""
    out: list = []
    for page in pages:
        lines = page.body
        margins = Counter(_indent(line) for line in lines
                          if len(line.strip()) >= 40)
        margin = (margins.most_common(1)[0][0] if margins else
                  min((_indent(x) for x in lines if x.strip()), default=0))
        if page.section.lower() != "syllabus":
            # Whose paragraphs hang; the rest may be a quotation for the most
            # part, set further in than the margin.
            some = min(3, 1 + sum(margins.values()) // 8)
            margin = min((at for at, n in margins.items() if n >= some),
                         default=margin)
        turn = (f"{_PAGE}{page.number}{_END}" if page.number else "")
        gap = seen = False
        for i, line in enumerate(lines):
            words = line.strip()
            if not words:
                gap = True
                continue
            inset = _indent(line) - margin
            last = out[-1] if out else None
            above = lines[i - 1] if i and lines[i - 1].strip() else ""
            step = _indent(line) - _indent(above) if above else 0
            letters = re.sub(r"[^A-Za-z]", "", words)
            ahead = " ".join(" ".join(lines[i:i + 6]).split())
            opens = 1 <= inset < 8 and bool(
                _COURTS_RE.match(ahead) or _BYLINE_RE.match(ahead))
            centred = (inset >= 8 and len(words) < 56
                       or re.fullmatch(r"[*\s]{3,}", words)
                       # A caption: "TRUMP, PRESIDENT OF THE UNITED STATES,".
                       or not seen and len(letters) > 9
                       and not _BY_RE.match(words) and sum(
                           map(str.isupper, letters)) > .7 * len(letters))
            nears = [_indent(x) - margin for x in lines[max(0, i - 1):i + 2]
                     if x.strip() and x is not line]
            if opens:
                kind, new = "para", True
            elif centred and not (last and last.kind == "blockquote"
                                and not gap):
                kind, new = "center", not (last and last.kind == "center"
                                           and not gap)
            elif len(words) < 62 and (
                    inset >= 4 and any(near >= 4 for near in nears)
                    or not seen and inset >= 3 and last
                    and last.kind == "blockquote"):
                kind = "blockquote"
                new = not last or last.kind != kind or (
                    inset >= 6 and not gap and nears and min(nears) >= 4
                    and max(nears) < inset)
            else:
                kind = "para"
                if not last or last.kind != kind:
                    # What is set apart, a quotation or a line of stars, may
                    # be in the middle of a paragraph: none is begun flush.
                    new = True
                elif (not seen and not _ENDED_RE.search(last.text)
                      or re.search(r"[a-z]-$", last.text)):
                    new = False         # it goes on, as from the page before
                elif above:
                    # A byline is a paragraph of one line, or the last of one
                    # is as far in as the next's first.
                    new = (inset >= 2 and (step >= 2 or bool(
                               _ENDED_RE.search(last.text)))
                           or inset < 0 and step < 0)
                else:
                    new = inset >= 2 or inset < 0
            seen = True
            if turn:
                words, turn = turn + words, ""
            if new:
                out.append(_Paragraph(kind, words))
            else:
                last.text = joiner.join(last.text, words)
            gap = False
    return out


def _notes(pages: "list[_Page]", joiner: _Joiner) -> "list[list[str]]":
    """The *pages*' footnotes, ``[what it is known by, its words]``."""
    out: list = []
    for page in pages:
        for i, line in enumerate(page.notes):
            words = line.strip()
            if i in page.starts:
                number, ident = page.starts[i]
                out.append([ident, words[len(number):].strip()])
            elif words and out:
                out[-1][1] = joiner.join(out[-1][1], words)
            elif words:
                out.append(["", words])
    return out


def _spans(text: str) -> list:
    out: list = []
    at = 0
    for m in _MARKED_RE.finditer(text):
        if m.start() > at:
            out.append(Span(text=text[at:m.start()]))
        if m.group(1) == _PAGE:
            out.append(Span(text=f"*{m.group(2)}", pagenum=True))
        else:
            out.append(Span(text=m.group(2).rpartition(".")[2], sup=True,
                            fnref=m.group(2)))
        at = m.end()
    if at < len(text):
        out.append(Span(text=text[at:]))
    return out


# ---------------------------------------------------------------------------
# Writings
# ---------------------------------------------------------------------------

def _writer(who: str) -> str:
    name = who.split()[-1]
    return name.title() if name.isupper() else name


def _writing(byline: re.Match) -> "tuple[str, str]":
    """A separate writing's label and kind, by its byline."""
    role = re.sub(r"\s+", " ", byline.group("role")).lower()
    by = _writer(byline.group("who"))
    concurs, dissents = "concurring" in role, role.find("dissenting") >= 0
    if concurs and dissents:
        return f"Concurrence in Part & Dissent in Part ({by})", "dissent"
    if dissents:
        return f"Dissent ({by})", "dissent"
    if concurs:
        judgment = " in Judgment" if re.search(
            r"in (?:the )?judgment", role) else ""
        return f"Concurrence{judgment} ({by})", "concurrence"
    return f"Statement ({by})", "concurrence"


_CAPTION_ENDS_RE = re.compile(r"^\s*\[[A-Z][a-z]+ \d{1,2}, \d{4}\]\s*$")


def _uncaptioned(page: _Page) -> "tuple[list, list]":
    """A slip opinion sets the case's caption again over every writing in it:
    ``(the caption's lines, the rest)``."""
    top = "\n".join(page.body[:14])
    if "SUPREME COURT OF THE UNITED STATES" in top:
        for i, line in enumerate(page.body):
            if _CAPTION_ENDS_RE.match(line):
                return page.body[:i + 1], page.body[i + 1:]
    return [], page.body


def _without_notices(paragraphs: list) -> list:
    return [p for p in paragraphs if not re.match(
        r"(?:\x01[^\x03]*\x03)?NOT(?:ICE:? This (?:opinion|preliminary)|"
        r"E: Where it is feasible)|_{5,}$", p.text)]


def read(text: str) -> "list[OpinionPart]":
    """The parts of the opinion whose Court print is *text*: a header with the
    syllabus and counsel, the opinion, each separate writing.  ``[]`` for
    anything else, or where no opinion is found."""
    if not is_court_print(text):
        return []
    pages = _pages(text)
    if not pages:
        return []
    paged = is_preliminary(text)
    joiner = _Joiner(text)

    # The pages of each section, in runs: a writing's are together.
    captions: list = []
    for page in pages:
        caption, page.body = _uncaptioned(page)
        captions = captions or caption
        if not paged:
            page.number = 0         # each writing's begin again at 1
    runs: list = []
    for page in pages:
        if runs and (paged or runs[-1][-1].section == page.section):
            runs[-1].append(page)
        else:
            runs.append([page])

    parts: list = []
    front: list = []            # the paragraphs before the opinion
    if captions and pages[0].section.lower() != "syllabus":
        for lines in re.split(r"\n\s*\n", "\n".join(captions)):
            words = " ".join(lines.split())
            if words:
                front.append(_Paragraph("center", words))
        front = _without_notices(front)
    for r, run in enumerate(runs):
        for page, before in zip(run, [None, *run]):
            _mark_notes(page, before)
        paragraphs = _without_notices(_paragraphs(run, joiner))
        opened = False
        for paragraph in paragraphs:
            plain = _MARKED_RE.sub("", paragraph.text)
            # The byline is a paragraph by itself; one that only begins so
            # speaks of another opinion.
            byline = (_BYLINE_RE.fullmatch(plain)
                      if paragraph.kind != "blockquote" else None)
            if byline:
                label, kind = _writing(byline)
                parts.append(OpinionPart(label=label, kind=kind, blocks=[]))
                opened = True
            elif _COURTS_RE.match(plain) and not any(
                    p.kind == "majority" for p in parts):
                by = re.match(rf"{_WHO}", plain, re.IGNORECASE)
                lead = "Plurality" if "announced" in plain[:80] else (
                    "Opinion of the Court")
                parts.append(OpinionPart(
                    label=(f"{lead} ({_writer(by.group())})" if by
                           else "Per Curiam"), kind="majority", blocks=[]))
                opened = True
            if not parts or not (opened or paged or r):
                front.append(paragraph)
                continue
            parts[-1].blocks.append(_block(paragraph))
        for number, words in _notes(run, joiner):
            block = Block(kind="para", spans=[
                *([Span(text=number.rpartition(".")[2], sup=True,
                        fndef=number), Span(text=" ")] if number else []),
                *_spans(words)])
            called = next((p for p in parts if number and any(
                s.fnref == number for b in p.blocks for s in b.spans)), None)
            target = called or (parts[-1] if parts and r else
                                parts[0] if parts else None)
            if target is not None:
                target.footnotes.append(block)
    return _with_front(front, parts) if parts else []


def _block(paragraph: _Paragraph) -> Block:
    return Block(kind=paragraph.kind, spans=_spans(paragraph.text))


def _with_front(front: list, parts: list) -> "list[OpinionPart]":
    if not front:
        return parts
    return [OpinionPart(label="Syllabus", kind="header",
                        blocks=[_block(p) for p in front]), *parts]
