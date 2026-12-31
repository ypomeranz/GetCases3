"""Tidy the plain text of a court's own PDF.

CourtListener has most opinions of the last thirty years only as the text its
reader took off the court's file, line by line as the page has them.  What is
the page's and not the opinion's goes here — the numbers down the margin of
pleading paper, the clerk's stamp atop each page, the hyphen a word was
broken with — and a paragraph that only its indentation marks is marked by a
blank line, as the rest are, before the lines are put together (see
cl_parse).  The text may have the tags of its links in it.
"""

from __future__ import annotations

import re
from collections import Counter

_TAG_RE = re.compile(r"<[^>]*>")

#: A number at the front of a line, any tag that opens or closes there aside:
#: "14   resolution of this motion", "</span>3   P.3d 170".
_NUMBERED_RE = re.compile(
    r"^(\x0c?(?:[ \t]|<[^>]*>)*)(\d{1,2})(?=[ \t]|<|$)((?:[ \t]*).*)$")
#: The clerk's stamp: "Case: 16-40365  Document: 00513749136  Page: 1  Date
#: Filed: 11/07/2016", "USCA4 Appeal: 20-7870  Doc: 18 … Pg: 1 of 2".
_STAMP_RE = re.compile(
    r"^((?:[ \t\x0c]|<[^>]*>)*)(?:USCA ?\w*[ \t]+)?(?:Appellate[ \t]+)?"
    r"(?:Appeal|Case):?[ \t]*(?:No\.?[ \t]*)?#?\d[\w:.-]*,?[ \t]"
    r"(?=.*\b(?:Page|Pg|PageID)\b).*\b(?:Doc|Document|Filed)\b.*$", re.MULTILINE)
#: A line the page breaks a word at the end of: "defen-", "2011-".
_BROKEN_RE = re.compile(r"([^\W_]+)-[ \t]*\n[ \t]*([^\W_]+)")
#: How a finished sentence ends, its closing marks and a note's number after.
_ENDED_RE = re.compile(r"[.:;?!*_][”\"’')\]]*\d{0,3}$")
#: A page's running head: its number, and the case's name across from it.
_HEAD_RE = re.compile(r"\s*(?:\d{1,3}\s{3,}\S.{0,90}|\S.{0,90}\s{3,}\d{1,3})\s*")

#: A line this long is the opinion's prose, not a caption's.
_PROSE = 60


def _bare(line: str) -> str:
    return _TAG_RE.sub("", line).replace("\x0c", "")


def _indent(text: str) -> int:
    text = text.expandtabs()
    return len(text) - len(text.lstrip())


def without_line_numbers(text: str) -> str:
    """*text* without the numbers of pleading paper — 1 to 28 down the margin
    of every page, as the courts of California and Nevada and New Mexico file
    — which read as part of the sentence: "cite only the Sandys docket 2
    number"."""
    lines = text.split("\n")
    numbers, last, filled = {}, 0, 0
    for i, line in enumerate(lines):
        if not _bare(line).strip():
            continue
        filled += 1
        m = _NUMBERED_RE.match(line)
        n = int(m.group(2)) if m else 0
        # A few can be missing, lost to the court's reader or a figure; but
        # a line may begin with a number of its own ("20 years").
        apart = bool(m) and bool(re.match(r"[ \t]{2}|[ \t]*$", _bare(m.group(3))))
        if n and (n == last + 1 or apart and (
                last < n <= last + 8 or n <= 3 and last >= 8)):
            numbers[i] = m
            last = n
    if len(numbers) < 20 or len(numbers) < filled * 0.5:
        return text
    for i, m in numbers.items():
        lines[i] = m.group(1).replace(" ", "") + m.group(3)
    return "\n".join(lines)


def without_stamps(text: str) -> str:
    """*text* without the clerk's stamps."""
    return _STAMP_RE.sub(r"\1", text)


def with_whole_words(text: str) -> str:
    """*text* with the words that lines broke whole: "defen-/dant" is
    "defendant", but "Montiel-/Ramirez" and "self-/represented" have a hyphen
    of their own, as has "2011-/Ohio-2878"."""
    bare = _bare(text)
    words = Counter(re.findall(r"[^\W\d_]+", bare.lower()))
    compounds = {m.lower() for m in re.findall(r"[^\W_]+-[^\W_]+", bare)}

    def whole(m: re.Match) -> str:
        first, second = m.group(1), m.group(2)
        if second in ("and", "or", "to"):       # "pre- and post-trial"
            return f"{first}- {second}"
        low = (first + second).lower()
        # The halves of this very break are among the words.
        apart = (words[first.lower()] > 1 and words[second.lower()] > 1
                 and len(first) > 2)
        hyphen = (not (first.isalpha() and second[0].islower())
                  or first.isupper() or low not in words and (
                      f"{first}-{second}".lower() in compounds or apart))
        return f"{first}{'-' if hyphen else ''}{second}"

    return _BROKEN_RE.sub(whole, text)


def _outdented(lines: "list[str]") -> "list[str]":
    """*lines* moved left by the page's margin, so that the prose stands at
    the edge and what is indented is indented."""
    margins = Counter(_indent(_bare(line)) for line in lines
                      if len(_bare(line).strip()) >= _PROSE)
    if not margins:
        return lines
    # The edge is where most of it stands, or left of there where much does.
    most = max(margins.values())
    margin = min(at for at, n in margins.items() if n >= most / 3)
    if not margin:
        return lines
    out = []
    for line in lines:
        cut = min(margin, _indent(_bare(line)))
        if cut and _bare(line).strip():
            # The spaces may stand on either side of a tag.
            kept, line = [], line.expandtabs()
            for piece in re.split(r"(<[^>]*>|\x0c)", line):
                if cut and piece and not piece.startswith(("<", "\x0c")):
                    gone = min(cut, len(piece) - len(piece.lstrip(" ")))
                    piece = piece[gone:]
                    cut -= gone if not piece.strip() or gone else cut
                    if piece.strip():
                        cut = 0
                kept.append(piece)
            line = "".join(kept)
        out.append(line)
    return out


def at_the_margin(text: str) -> str:
    """*text* with each page's prose brought to the left edge."""
    pages = text.split("\x0c")
    return "\x0c".join("\n".join(_outdented(page.split("\n")))
                       for page in pages)


def _next_filled(lines: "list[str]", i: int) -> int:
    while i < len(lines) and not _bare(lines[i]).strip():
        i += 1
    return i


def with_paragraphs(text: str) -> str:
    """A single-spaced *text* with a blank line before each paragraph that
    only its first line's indentation begins, and none where a page ends in
    the middle of a sentence."""
    lines = text.split("\n")
    bare = [_bare(line) for line in lines]
    out: "list[str]" = []
    i = 0
    while i < len(lines):
        if "\x0c" in lines[i] or not bare[i].strip():
            # The gap between two lines, and whether a page ends in it.
            start, i = i, _next_filled(lines, i)
            gap = lines[start:i]
            turned = any("\x0c" in g for g in gap)
            if i < len(lines) and "\x0c" in lines[i]:
                turned = True
            before = next((b for b in map(_bare, reversed(out)) if b.strip()), "")
            if turned and i < len(lines):
                if (_HEAD_RE.fullmatch(bare[i])
                        and not _ENDED_RE.search(before.rstrip())):
                    after = _next_filled(lines, i + 1)
                    if after < len(lines) and bare[after].strip()[0].islower():
                        i = after
                if (len(before.strip()) >= _PROSE / 2
                        and not _ENDED_RE.search(before.rstrip())
                        and bare[i].strip()[0].islower()):
                    # Markup alone ("</pre>") stays.
                    gap = [g for g in gap if g.replace("\x0c", "").strip()]
            out.extend(gap)
            if i < len(lines):
                out.append(lines[i])
                i += 1
            continue
        last = bare[i - 1] if i else ""
        after = bare[i + 1] if i + 1 < len(lines) else ""
        indent = _indent(bare[i])
        if (last.strip() and _indent(last) <= indent - 2
                and (not after.strip() or _indent(after) <= indent - 2)
                and len(bare[i].strip()) >= _PROSE / 2
                and (_ENDED_RE.search(last.rstrip())
                     or len(last.strip()) < _PROSE * 0.75)):
            out.append("")
        out.append(lines[i])
        i += 1
    return "\n".join(out)
