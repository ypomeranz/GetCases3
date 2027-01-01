"""A case's Bluebook citation, worded from the facts the reader has found.

Those facts are its *bb*: the ``name``, ``cite`` (and ``display_cite``, where
it is cited otherwise), ``court`` and ``year``, and what goes with a few kinds
of case — ``pin_kind``, ``docket_cite``, ``fedcas_no`` and the rest that
case_facts.read_facts gathers.  An *edited* citation is
the reader's own wording, which stands as it is.
"""

from __future__ import annotations

import re
from typing import Optional

import docket_numbered
import fed_cas
from bluebook_names import (
    abbreviate_case_name,
    ejectment_case_names,
    group_case_name,
    settled_case_name,
)
from bluebook_parentheticals import join_parentheticals
from citation_overrides import edited_citation_parts, format_edited_citation
from cite_forms import CITE_PARSE_RE, FED_CAS_CITE_RE
from rtf_output import rtf_escape
from scholar_caption import scholar_body_text


def curly(text: str) -> str:
    """Bluebook abbreviations ("Ass'n", "Int'l", "Dep't", "F. App'x"),
    possessives, and names like O'Connor take a typographic apostrophe."""
    return text.replace("'", "’")


def citation_name(bb: dict, edited: str = "") -> str:
    """The parties' names, which the citation sets in italics (Bluebook rules
    2 and 10) — read from an *edited* citation, whose name can differ from
    the caption's."""
    if edited:
        return curly(format_edited_citation(edited, None, ())[1])
    return curly(bb["name"] or "")


def case_citation(
    bb: dict, pin: Optional[str] = None, *, edited: str = "",
    en_banc: bool = False, writer: str = "",
    omissions: tuple[str, ...] = (), explanatory: tuple[str, str] = ("", ""),
    report: str = "", slip: bool = False, text_name: Optional[str] = None,
    inline: bool = False,
) -> tuple[str, str]:
    """The citation, as plain text and as RTF.

    Its parentheticals come in rule 1.5(b)'s order: the date, "en banc", the
    *writer*, then *omissions* such as "footnote omitted" (rule 5.2(d)), then
    the *explanatory* one, given as its contents in (plain, RTF) — and after
    them all any subsequent history an edited citation has.  *report* cites
    another report than the case's own, and *slip* the slip opinion, whose
    page *pin* is.  *text_name* is the name for a
    textual sentence, which goes on around the citation, so that no period
    closes it.  *inline* runs the RTF on from a quotation instead of giving
    it a paragraph of its own."""
    if slip and pin:
        pin = f"slip op. at {pin}"
    if edited:
        name, rest, history = edited_citation_parts(
            edited, pin, (writer, *omissions))
    else:
        name = bb["name"] if text_name is None else text_name
        history = ""
        rest = _after_name(bb, pin, report, slip) + join_parentheticals(
            ("en banc" if en_banc else "", writer, *omissions))
    # Not the explanatory parenthetical's apostrophes: a quotation keeps its
    # own characters.
    name, rest, history = curly(name), curly(rest), curly(history)
    if not name:
        rest = rest.lstrip(", ")
    plain_note, rtf_note = explanatory
    if plain_note:
        plain_note = f" ({plain_note})" if name or rest else f"({plain_note})"
    end = "." if text_name is None else ""
    return (f"{name}{rest}{plain_note}{history}{end}",
            _citation_rtf(name, rest, rtf_note, history + end, inline))


def _after_name(bb: dict, pin: Optional[str], report: str,
                slip: bool) -> str:
    """The citation from the comma after the name to the date."""
    cite = report or bb.get("display_cite") or bb["cite"]
    court, year = bb["court"], bb["year"]
    if (slip or not cite) and bb.get("docket_cite"):
        # Not reported yet: docket number and exact date (rule 10.8.1(b)), "No.
        # 25-459, slip op. at 5 (U.S. Dec. 9, 2026)".
        cite, court, year = bb["docket_cite"], bb["docket_paren"], ""
    out = ""
    if cite and pin and bb.get("pin_kind") == "paragraph":
        first, *parallels = cite.split(", ", 1)
        out = ", " + ", ".join(
            (docket_numbered.with_paragraph(first, pin), *parallels))
    elif cite and pin and bb["cite"] and re.search(
            rf"[,;] {re.escape(bb['cite'])}(?=,|$)", cite):
        # After the report whose page it is: "1999 UT 16, 979 P.2d 829, 831".
        before, after = cite.rsplit(bb["cite"], 1)
        out = f", {before}{bb['cite']}, {pin}{after}"
    elif cite:
        # A pin on the case's first page repeats it (rule 3.2(a)): "104 U.S.
        # 203, 203 (1957)".
        out = f", {cite}" + (f", {pin}" if pin else "")
    date = " ".join(part for part in (court, year) if part)
    if date and not bb.get("omit_parenthetical"):
        out += f" ({date})"
    if bb.get("fedcas_no") and FED_CAS_CITE_RE.search(cite or ""):
        # The Federal Cases number (table T1), after the date.
        out += f" (No. {fed_cas.bluebook_number(bb['fedcas_no'])})"
    return out


def _citation_rtf(name: str, rest: str, note: str, end: str,
                  inline: bool) -> str:
    """The same in RTF: a paragraph of its own, or *inline*, following a
    closing quotation mark after one space, the way a brief sets it."""
    body = "{\\i " + rtf_escape(name) + "}" if name else ""
    body += rtf_escape(rest)
    if note:
        body += (" (" if body else "(") + note + ")"
    body += rtf_escape(end)
    return " " + body if inline else "\\par\\pard\\sa120 " + body + "\\par\n"


def name_in_text(bb: dict, cites: tuple[str, ...], blocks: list) -> str:
    """The case's name as a textual sentence gives it (rule 10.2.1(c)): the
    citation's, but with only widely known acronyms and eight words
    abbreviated — "Guaranty Trust Co. v. York", not "Guar. Tr. Co. v. York".
    *cites* are all it is known by, and *blocks* the opinion's paragraphs.

    Read from the caption's own words, not undone from the citation's
    abbreviations, which cannot all be read back ("Tr." is Trust or Trustee);
    the citation settled the rest — which case of a group, which form of an
    ejectment party, a word's capitals."""
    cited = bb.get("name", "")
    caption = bb.get("_caption_name") or ""
    if not caption:
        return cited
    if bb.get("_name_in_text"):     # put right by hand (name_corrections)
        return bb["_name_in_text"]
    group = group_case_name(*cites)
    if group:
        return group
    known = {"court_state": bb.get("_court_state", ""),
             "body_text": scholar_body_text(blocks)}
    name = abbreviate_case_name(caption, textual=True, **known)
    # The ejectment party in the form the citation has settled on.
    forms = ejectment_case_names(caption, **known)
    if forms is not None:
        form = next((f for f, n in forms.names.items() if n == cited), None)
        if form is not None:
            name = ejectment_case_names(
                caption, textual=True, **known).names.get(form, name)
    name = settled_case_name(name, *cites) or name
    # A word's capitals as the citation has them ("NBCUniversal").
    cased = {w.lower(): w for w in re.findall(r"[\w'’.&-]+", cited)}
    return re.sub(r"[\w'’.&-]+",
                  lambda m: cased.get(m.group(0).lower(), m.group(0)), name)


# -- what a window or a file is named from -------------------------------------


def with_citation_facts(item: dict, bb: dict) -> dict:
    """*item*, a CourtListener record, with the court and year the citation
    gives where they say more than it does: a court it names none of, a year
    other than its own (a search result can carry a rehearing's date, or an
    amendment's, as the decision's).  A window or file named from it then
    agrees with the citation copied from it.  The court goes by the id it was
    abbreviated from, where there is one, so a title cited to another
    reporter takes only what that reporter does not already say (rule
    10.4)."""
    out = dict(item)
    year = str(bb.get("year") or "")
    date = str(out.get("dateFiled") or out.get("date_filed") or "")
    if year and date[:4] != year:
        out["dateFiled"] = f"{year}-01-01"
        out.pop("date_filed", None)
    court = str(bb.get("court") or "")
    if court and not (out.get("court_id") or out.get("court")):
        out["court_id"] = str(bb.get("court_id") or "") or court
        out["court"] = court
    return out


def record_to_file(item: dict, bb: dict) -> dict:
    """:func:`named_record`, to name a file of the case's text from: by the
    report the text is cited to, which is the one its star pages follow, and
    not by others the case is in."""
    named = named_record(item, bb)
    cite = bb.get("display_cite") or bb.get("cite") or ""
    return {**named, "_scan_cite": cite} if CITE_PARSE_RE.match(cite) else named


def named_record(item: dict, bb: dict) -> dict:
    """The record of a case to name its window and files from: *item*, or one
    made from the citation when there is none.

    The name is the opinion's own caption, put through the Bluebook
    abbreviator: a search result carries the docket caption the court filed
    under ("Manuel v. City of Joliet, Illinois") where the reports print the
    case ("Manuel v. City of Joliet").  The rest is the result's to give, and
    so is the name when the opinion gave none (a window opened on a scan has
    no caption to read)."""
    if item:
        item = dict(item)
        name = bb.get("name") or ""
        if name:
            item["caseName"] = name
            item.pop("case_name", None)
        return with_citation_facts(item, bb)
    return {
        "caseName": bb["name"],
        "citation": [bb["cite"]] if bb["cite"] else [],
        "dateFiled": f"{bb['year']}-01-01" if bb["year"] else "",
        "court_id": (bb.get("court_id")
                     or ("scotus" if not bb["court"] else "")),
        "court": bb["court"],
    }
