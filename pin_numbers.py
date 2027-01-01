"""How the pages, paragraphs and footnotes of a passage are written in its
citation (Bluebook rules 3.2 and 3.3): "120-21", "¶¶ 5-7", "12 & n.4".

What page a passage is on is for whoever shows it to say: pin_cites for the
desktop's text, the phones' readers for theirs.
"""

from __future__ import annotations

import re
from typing import Optional

from cite_forms import CITE_PARSE_RE, numbered_by_court

#: The number a public-domain opinion prints at the head of a paragraph.
PARAGRAPH_MARK_RE = re.compile(r"(?:¶\s*|\[\s*¶\s*)(\d{1,5})\s*\]?")


def first_page(cite: str) -> Optional[int]:
    """The page a report begins on, by its citation."""
    match = CITE_PARSE_RE.match(cite or "")
    return int(match.group(3)) if match else None


def first_page_cited(bb: dict) -> Optional[int]:
    """The first page of the report the citation *bb* names — the page a pin
    falls back on where no star page comes before the passage.

    The citation's own form, which can name another report than the one its
    pages are counted in: a copy without star pages is cited to the official
    reports its header prints, though read against the regional one — and a
    pin to 519 A.2d 820's first page after "105 N.J. 95" cites a page of
    another book.  A citation of several reports at once (Wisconsin's
    public-domain form) leaves that to the one its pages are counted in."""
    for cite in (bb.get("display_cite") or "", bb.get("cite") or ""):
        page = (first_page(cite)
                if "," not in cite and not numbered_by_court(cite) else None)
        if page is not None:
            return page
    return None


def page_range(first: int, last: int) -> str:
    """"120", "120-21", "99-103": repeated digits dropped but for the last
    two."""
    if last <= first:
        return str(first)
    a, b = str(first), str(last)
    if len(a) == len(b) > 2 and a[:-2] == b[:-2]:
        b = b[-2:]
    return f"{a}-{b}"


def paragraph_range(first: int, last: int) -> str:
    """"¶ 5", "¶¶ 5-7"."""
    return f"¶ {first}" if last <= first else f"¶¶ {first}-{last}"


def note_numbers(numbers: list[str]) -> str:
    """"n.4", "nn.4-5" for notes in a row, "nn.4 & 6"."""
    runs: list[list[str]] = []
    for number in numbers:
        if (runs and number.isdigit() and runs[-1][-1].isdigit()
                and int(number) == int(runs[-1][-1]) + 1):
            runs[-1].append(number)
        else:
            runs.append([number])
    return ("nn." if len(numbers) > 1 else "n.") + " & ".join(
        f"{run[0]}-{run[-1]}" if len(run) > 1 else run[0] for run in runs)


def with_notes(text_pin: Optional[str], notes: list) -> Optional[str]:
    """The pin of a passage whose text is on *text_pin*, None if it has none,
    and which takes in the *notes*, ``(where it is called, its number)``:
    "12 n.4" for a note alone, and "12 & n.4" for text and a note on the one
    page (rule 3.2(b))."""
    at: dict = {}
    for page, number in notes:
        at.setdefault(page, []).append(number)
    cited = [(page, note_numbers(numbers)) for page, numbers in at.items()]
    note_pin = ", ".join(f"{page} {note_cite}" if page is not None
                         else note_cite for page, note_cite in cited)
    if text_pin is None or not cited:
        return note_pin or text_pin
    if len(cited) == 1 and text_pin == str(cited[0][0]):
        return f"{text_pin} & {cited[0][1]}"
    return f"{text_pin}, {note_pin}"
