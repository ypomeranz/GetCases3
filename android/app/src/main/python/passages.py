"""What the phone apps put on the clipboard: a passage with its citation, or
the citation alone, as the desktop app copies them (opinion_copy.py) — the
name in italics, the page, and whose opinion the words are from.

The reader's script says what is selected and where in the opinion it is
(reader.js, ``selection``).  Whose words each part of the opinion is, and what
else its citation says, is worked out once, when its text is made
(:func:`cited`), and goes with the text."""

from __future__ import annotations

import re
from html import escape
from typing import Optional

import pluralities
import rtf_output
from bluebook_parentheticals import join_parentheticals
from case_citation import case_citation, citation_name
from case_facts import first_star_page, pages_past
from opinion_writers import OpinionWriters
from pin_numbers import (
    first_page_cited,
    page_range,
    paragraph_range,
    with_notes,
)
from rtf_output import QUOTE_CLOSE, QUOTE_OPEN, QuoteFlipper, rtf_escape

#: What of the facts case_facts reads a citation is worded from.
_WORDED = ("name", "cite", "display_cite", "court", "year", "fedcas_no",
           "docket_cite", "docket_paren", "omit_parenthetical", "pin_kind")


# ---------------------------------------------------------------------------
# What a case's citation says
# ---------------------------------------------------------------------------

def _pluralitys(parts: list) -> list:
    """The paragraphs of the lead opinion that only a plurality joined, by
    their numbers in the whole (as page_html.opinion_blocks counts them)."""
    lead = pluralities.lead_of(parts)
    if lead is None:
        return []
    number = 0
    for part in parts:
        if part.kind == "majority":
            break
        number += len(part.blocks) + len(part.footnotes)
    else:
        return []
    starts, text = [], ""
    for block in part.blocks:
        starts.append(len(text))
        text += block.text() + "\n"
    whose = pluralities.Pluralities(text, [(0, "majority", "")], lead=lead)
    return [number + i for i, start in enumerate(starts)
            if whose.part(start) is not None]


def cited(parts: list, facts: dict) -> dict:
    """What the citation of an opinion in *parts* says, wherever a passage is
    from: its *facts* (case_facts), whether it was en banc, who wrote each
    part, and which paragraphs are a plurality's."""
    writers = OpinionWriters(lambda: parts, bool(facts.get("_is_scotus")),
                             lambda: str(facts.get("court_id") or ""))
    star = first_star_page([b for part in parts for b in part.blocks])
    return {"facts": {key: facts.get(key) or "" for key in _WORDED},
            "en_banc": bool(parts) and writers.en_banc(),
            "in_chambers": writers.in_chambers() if parts else "",
            "writers": [writers.parenthetical(part) for part in parts],
            "pluralitys": _pluralitys(parts),
            # The pages in the text are those of the report it is cited to.
            "paged": star is not None and pages_past(
                facts.get("cite") or "", star) is not None}


# ---------------------------------------------------------------------------
# A passage's citation
# ---------------------------------------------------------------------------

def _number(text) -> Optional[int]:
    found = re.search(r"\d+", str(text or ""))
    return int(found.group(0)) if found else None


def _pin(of: dict, passage: dict) -> Optional[str]:
    """The pages the *passage* is on, or its paragraphs, and its notes."""
    facts = of.get("facts") or {}
    by_paragraph = facts.get("pin_kind") == "paragraph"
    # The words of a scan come without their place in the opinion.
    if not passage.get("part") or not (by_paragraph or of.get("paged")):
        return None
    if by_paragraph:
        # Never a reporter's page in their place, where the jurisdiction wants
        # paragraphs.
        said = [_number(n) for n in passage.get("paras") or []]
        text = (paragraph_range(said[0], said[-1])
                if said and None not in said else None)
        notes = [(f"¶ {note['para']}" if note.get("para") else None,
                  note["number"]) for note in passage.get("quoted") or []]
    else:
        # Before the first number set in the text is the case's first page.
        first = first_page_cited(facts) if facts else of.get("first_page")
        pages = [_number(passage.get(end)) or first for end in ("from", "to")]
        text = page_range(*pages) if None not in pages else None
        notes = [(_number(note.get("page")) or first, note["number"])
                 for note in passage.get("quoted") or []]
    if not passage.get("body", True):
        text = None
    return with_notes(text, notes)


def _writer(of: dict, passage: dict) -> str:
    """Whose words they are, where they are not the Court's."""
    number = _number(passage.get("part"))
    writers = of.get("writers") or []
    said = (writers[number] if number is not None and number < len(writers)
            else "")
    if not said and passage.get("block") in (of.get("pluralitys") or ()):
        said = "plurality opinion"
    return said or of.get("in_chambers") or ""


def _omitted(passage: dict) -> tuple:
    count = passage.get("notes") or 0
    return () if not count else (
        "footnote omitted" if count == 1 else "footnotes omitted",)


def citation(of: dict, passage: "dict | None" = None) -> tuple:
    """``(name, the rest)`` of the citation of what *of* describes, for a
    *passage* of it or by itself.  No period ends it.

    Besides what :func:`cited` answers, *of* may be the citation in the halves
    a page goes between (``before`` and ``after``), or as a whole (``line``),
    each with the ``name`` it begins with, if that is a case's."""
    omitted = _omitted(passage or {})
    if of.get("facts"):
        facts = of["facts"]
        plain, _rtf = case_citation(
            facts, _pin(of, passage) if passage else None,
            en_banc=bool(of.get("en_banc")),
            writer=(_writer(of, passage) if passage
                    else of.get("in_chambers") or ""), omissions=omitted)
        name = citation_name(facts)
        return name, plain[len(name):].removesuffix(".")
    line = of.get("line") or of.get("before") or ""
    pin = _pin(of, passage) if passage else None
    line += (f", {pin}" if pin else "") + (
        f" {of['after']}" if of.get("after") else "")
    line += join_parentheticals(omitted)
    name = of.get("name") or ""
    return (name, line[len(name):]) if line.startswith(name) else ("", line)


# ---------------------------------------------------------------------------
# On the clipboard
# ---------------------------------------------------------------------------

#: A run's styles, as reader.js writes them, in HTML and in RTF.
_STYLES = (("i", "i", "\\i "), ("b", "b", "\\b "), ("u", "u", "\\ul "),
           ("s", "sup", "\\super "), ("c", "small", "\\fs18 "))


def _paragraphs(passage: dict) -> list:
    """The passage as paragraphs of ``(text, styles)`` runs."""
    given = passage.get("runs")
    if given:
        return [[(text, styles) for text, styles in para] for para in given]
    return [[(para, "")] for para in re.split(
        r"\n{2,}", (passage.get("text") or "").strip())]


def _flipped(runs: list) -> list:
    """*runs* with their own quotation marks a level down."""
    flipper = QuoteFlipper()
    return [("".join(map(flipper.flip, text)), styles)
            for text, styles in runs]


def _html_run(text: str, styles: str) -> str:
    out = escape(text, quote=False)
    for mark, tag, _code in _STYLES:
        if mark in styles:
            out = f"<{tag}>{out}</{tag}>"
    return out


def _rtf_run(text: str, styles: str) -> str:
    codes = "".join(code for mark, _tag, code in _STYLES if mark in styles)
    return f"{{{codes}{rtf_escape(text)}}}" if codes else rtf_escape(text)


def rendered(paragraphs: list) -> dict:
    """*paragraphs* of runs as ``plain`` text, as ``html`` and as ``rtf``."""
    html = ["".join(_html_run(*run) for run in para) for para in paragraphs]
    # One paragraph is words to go into another, and brings no break with it.
    return {"plain": "\n\n".join("".join(text for text, _styles in para)
                                 for para in paragraphs),
            "html": (html[0] if len(html) == 1
                     else "".join(f"<p>{para}</p>" for para in html)),
            "rtf": rtf_output.rtf_document("\\par\n".join(
                "\\pard\\sa120 " + "".join(_rtf_run(*run) for run in para)
                for para in paragraphs))}


def copied(of: dict, passage: "dict | None" = None) -> dict:
    """What is copied of what *of* describes (see :func:`citation`): the
    *passage* with its citation after it, or the citation alone.

    Words of one paragraph go in quotation marks, and are ready for a
    sentence; more are a block quotation, which has none of its own, with the
    citation on the line after it (rule 5.1(a))."""
    name, rest = citation(of, passage)
    cite = [run for run in ((name, "i"), (rest, "")) if run[0]]
    if not passage:
        return rendered([cite])
    cite.append((".", ""))
    paragraphs = _paragraphs(passage)
    if len(paragraphs) > 1:
        return rendered([*paragraphs, cite])
    return rendered([[(QUOTE_OPEN, ""), *_flipped(paragraphs[0]),
                      (QUOTE_CLOSE + " ", ""), *cite]])


__all__ = ["citation", "cited", "copied", "rendered"]
