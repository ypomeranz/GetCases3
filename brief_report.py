"""What the brief checker found, put in words: the lines its window shows and
the report it saves.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field

import citations
import quote_match
from brief_check import FINE, LOOK, UNSURE, WRONG, Checked, Report
from rtf_output import rtf_document, rtf_escape

HEADINGS = {WRONG: "Does not match", LOOK: "Worth a look",
            UNSURE: "Could not be checked", FINE: "Matches"}

#: How much of what lies between two differences is shown.
_SHOWN = 110
#: How much of the original is shown before and after the words quoted.
_AROUND = 60


@dataclass
class Entry:
    """One thing found, as it is shown."""

    level: str
    cite: str                       # "Campbell, 510 U.S. 569, at 577"
    says: list                      # the findings' sentences
    #: The brief's words and the original's, as [(text, whether they
    #: differ), …]; the original's only where it helps.
    brief: list = field(default_factory=list)
    original: list = field(default_factory=list)
    source: str = ""
    start: int = 0                  # where in the brief
    end: int = 0
    action: tuple = ()              # what opens the case, at the page


def entries(report: Report) -> "list[Entry]":
    return [_entry(checked) for checked in report.checked]


def _entry(checked: Checked) -> Entry:
    cited, quoted = checked.cited, checked.quoted
    entry = Entry(checked.level, _cite(checked),
                  [f.text for f in checked.findings if f.text],
                  source=checked.source,
                  start=checked.start,
                  end=quoted.end if quoted else cited.end,
                  action=_action(checked))
    if quoted:
        match = next((f.match for f in checked.findings if f.match), None)
        changed = match.differences if match else []
        entry.brief = _marked(quoted.text, 0, len(quoted.text),
                              [d.at for d in changed])
        if match and (checked.level != FINE or changed):
            entry.original = _original(match)
    return entry


def _cite(checked: Checked) -> str:
    cited = checked.cited
    # By the name it was found under, unless that is what is in question.
    name = cited.name if any(f.code == "name" for f in checked.findings) \
        else checked.name or cited.name
    if cited.kind == "recap":
        text = json.loads(cited.value).get("cite") or ""
    elif cited.kind == "cite":
        text = cited.value
    else:
        return citations_label(cited)
    if name:
        text = f"{name}, {text}"
    if cited.pages:
        star = "*" if cited.starred else ""
        text += ", at " + star + ", ".join(
            str(a) if a == b else f"{a}–{b}" for a, b in cited.pages)
    if cited.notes:
        text += " n." + ", ".join(cited.notes)
    return text


def citations_label(cited) -> str:
    """A statute, rule or the like as the brief cites it."""
    return re.sub(r"\s+", " ", cited.written).strip() or cited.value


def _action(checked: Checked) -> tuple:
    cited = checked.cited
    if cited.kind != "cite":
        return cited.kind, cited.value
    page = checked.page or (cited.pages[0][0] if cited.pages else None)
    pin = citations.join_note_pin(str(page), cited.notes) if page else ""
    return "cite", f"{cited.value}@{pin}" if pin else cited.value


def _marked(text: str, start: int, end: int, places: list) -> list:
    """*text* from *start* to *end* in runs, those at *places* marked; what
    is long between them cut short."""
    runs, at = [], start
    for low, high in sorted(places):
        low, high = max(low, at), min(high, end)
        if high <= low:
            continue
        runs.append((text[at:low], False))
        runs.append((text[low:high], True))
        at = high
    runs.append((text[at:end], False))
    out = []
    for i, (run, marked) in enumerate(runs):
        run = re.sub(r"\s+", " ", run)
        if not marked and len(run) > 3 * _SHOWN and len(runs) > 1:
            head = run[:_SHOWN].rsplit(" ", 1)[0] if i else ""
            tail = run[-_SHOWN:].split(" ", 1)[-1] \
                if i < len(runs) - 1 else ""
            run = f"{head} … {tail}".strip() + (" " if tail.endswith(" ")
                                                else "")
        if run:
            out.append((run, marked))
    return out


def _original(match: quote_match.Match) -> list:
    """The passage the words are from, with a little of what is around it."""
    text = match.copy.text
    start = max(0, match.start - _AROUND)
    end = min(len(text), match.end + _AROUND)
    while start < match.start and start and not text[start - 1].isspace():
        start += 1
    while end > match.end and end < len(text) and not text[end].isspace():
        end -= 1
    runs = _marked(text, start, end, [
        d.there for d in match.differences if d.there[1] > d.there[0]])
    if start:
        runs.insert(0, ("… ", False))
    if end < len(text):
        runs.append((" …", False))
    return runs


def counts(report: Report) -> dict:
    return {level: len(report.of(level))
            for level in (WRONG, LOOK, UNSURE, FINE)}


def summary(report: Report) -> str:
    """"3 do not match, 5 are worth a look, …"."""
    n = counts(report)
    said = [
        n[WRONG] and f"{n[WRONG]} "
        + ("does not match" if n[WRONG] == 1 else "do not match"),
        n[LOOK] and f"{n[LOOK]} worth a look",
        n[UNSURE] and f"{n[UNSURE]} could not be checked",
        n[FINE] and f"{n[FINE]} "
        + ("quotation matches" if n[FINE] == 1 else "quotations match")]
    text = ", ".join(each for each in said if each)
    return (text[:1].upper() + text[1:] + ".") if text else \
        "No quotation or case citation was found to check."


def left_out(report: Report) -> str:
    """What the checker did not look at."""
    loose = report.brief.loose
    return "" if not loose else (
        f"{loose} other quotation{'' if loose == 1 else 's'} "
        f"{'has' if loose == 1 else 'have'} no case beside "
        f"{'it' if loose == 1 else 'them'} and "
        f"{'was' if loose == 1 else 'were'} not checked.")


CAUTION = ("Texts of older cases were read from scans by machine and may "
           "have errors of their own. Look at the printed page before you "
           "change a quotation. A quotation that matches may still be used "
           "out of context.")


def to_rtf(report: Report, name: str) -> str:
    """The report as a document for a word processor."""
    out = [r"{\b\fs32 " + rtf_escape(f"Quotations and citations in {name}")
           + r"}\par\par ", rtf_escape(summary(report)) + r"\par "]
    if left_out(report):
        out.append(rtf_escape(left_out(report)) + r"\par ")
    out.append(r"{\i " + rtf_escape(CAUTION) + r"}\par ")
    listed = entries(report)
    for level in (WRONG, LOOK, UNSURE, FINE):
        some = [e for e in listed if e.level == level]
        if not some:
            continue
        out.append(r"\par{\b\fs28 "
                   + rtf_escape(f"{HEADINGS[level]} ({len(some)})")
                   + r"}\par ")
        for entry in some:
            out.append(r"\par{\b " + rtf_escape(entry.cite) + r"}\par ")
            out += [rtf_escape(said) + r"\par " for said in entry.says
                    if level != FINE]
            for label, runs in (("Brief: ", entry.brief),
                                ("Original: ", entry.original)):
                if runs and (level != FINE or label == "Brief: "):
                    out.append(r"{\i " + rtf_escape(label) + "}" + "".join(
                        (r"{\b\ul " + rtf_escape(text) + "}") if marked
                        else rtf_escape(text) for text, marked in runs)
                        + r"\par ")
            if entry.source and entry.original:
                out.append(r"{\i " + rtf_escape(f"Read from {entry.source}.")
                           + r"}\par ")
    return rtf_document("".join(out))
