"""An opinion or a statute as the HTML the Android reader shows.

Only the body: the reader's own page (assets/web/reader.*) has the styles and
the script.  A citation is a link to ``gc://open?k=…&v=…&t=…`` — the action
the desktop app's readers carry (see citations.detect_links) and the words
printed — which the app catches and opens."""

from __future__ import annotations

import bisect
import re
import urllib.parse
from html import escape, unescape

import constitution
import ecfr
import fed_rules
import federal_register
import state_statutes
import statutes_at_large
import us_code
from bylines import PART_KIND_NAMES, part_author
from citations import starred_page
from google_scholar import educate_quotes
from opinion_writers import OpinionWriters
from text_links import scholar_anchors, text_opinion_link_ranges

#: How much of a citation's words go with its link: enough for its name.
SNIPPET = 240


def link(kind: str, value: str, words: str = "") -> str:
    """The address of a link that opens *value*."""
    asked = {"k": kind, "v": value}
    words = re.sub(r"\s+", " ", words or "").strip()
    if words:
        asked["t"] = words[:SNIPPET]
    return "gc://open?" + urllib.parse.urlencode(asked)


# ---------------------------------------------------------------------------
# Opinions
# ---------------------------------------------------------------------------

_TAGS = {"para": "p", "center": "p", "heading": "h3", "blockquote":
         "blockquote"}


def _block_links(block, ours: list) -> list:
    """``(start, end, href)`` for the links of *block*: the citations read
    from its text, then those Google Scholar linked that were not."""
    spans = block.spans
    text = "".join(s.text for s in spans)
    taken = [(start, end, link(*action, text[start:end]))
             for start, end, action in sorted(ours or (), key=lambda r: r[:2])
             if end > start]
    out: list = []
    for start, end, href in taken:
        if not out or start >= out[-1][1]:
            out.append((start, end, href))
    for start, end, href, words in scholar_anchors(spans):
        if "scholar_case" in href and all(
                end <= s or start >= e for s, e, _h in out):
            out.append((start, end, link("scholar", href, words)))
    return sorted(out)


def _styled(span, text: str) -> str:
    out = escape(text, quote=False)
    if span.pagenum:
        number = starred_page(span.text) or ""
        return (f'<span class="pg" data-p="{number}">'
                f"{escape(span.text.strip())}</span>")
    for on, tag in ((span.small, "small"), (span.sup, "sup"),
                    (span.underline, "u"), (span.bold, "b"),
                    (span.italic, "i")):
        if on:
            out = f"<{tag}>{out}</{tag}>"
    if span.fnref:
        note = escape(span.fnref)
        return f'<a class="fnr" id="r-{note}" href="#n-{note}">{out}</a>'
    if span.fndef:
        note = escape(span.fndef)
        return f'<a class="fnd" id="n-{note}" href="#r-{note}">{out}</a>'
    return out


def block_inside(block, ours: list) -> str:
    """The words of one paragraph.  Its links are cut where its styles
    change, so that the two nest."""
    links = _block_links(block, ours)
    out: list = []
    at = 0
    for span in block.spans:
        start, at = at, at + len(span.text)
        if span.pagenum or span.fnref or span.fndef:
            out.append(_styled(span, span.text))
            continue
        cuts = sorted({start, at, *(
            min(max(edge, start), at) for s, e, _h in links
            for edge in (s, e))})
        for lo, hi in zip(cuts, cuts[1:]):
            piece = _styled(span, span.text[lo - start:hi - start])
            href = next((h for s, e, h in links if s <= lo and hi <= e), "")
            out.append(f'<a class="c" href="{escape(href)}">{piece}</a>'
                       if href else piece)
    return "".join(out)


def block_html(block, ours: list) -> str:
    """One paragraph."""
    tag = _TAGS.get(block.kind, "p")
    kind = ' class="center"' if block.kind == "center" else ""
    return f"<{tag}{kind}>{block_inside(block, ours)}</{tag}>"


def writer_of(part, writers: OpinionWriters) -> tuple:
    """``(writer, role)`` of a writing, as the reader lists it: ("Kennedy",
    "Majority opinion"), ("Breyer, Sotomayor & Kagan", "Dissenting").  The
    writer is "" where nobody is named."""
    if part.kind == "majority":
        said = writers.lead_author(part)
        role = part.label.partition(" (")[0]
    else:
        said = writers.parenthetical(part)
        role = ""
    # Up to the last title is who wrote it, and after it what the writer did:
    # "Roberts, C.J., Thomas & Gorsuch, JJ., concurring in part".
    m = re.match(r"(?:(?:statement|opinion) of )?(.*\bJJ?\.)(?:, (.*))?$", said)
    if m:
        writer = re.sub(r",\s+(?:[A-Z][a-z]?\.\s?)?JJ?\.", "", m.group(1))
        role = role or m.group(2) or ""
    else:
        writer = part_author(said or part.label)
        if writer == "per curiam":
            writer = "Per Curiam"
    role = role or PART_KIND_NAMES.get(part.kind, "")
    return writer, role[:1].upper() + role[1:].lower()


def opinion_blocks(parts: list) -> list:
    """The paragraphs of an opinion in the order they are set in, which is how
    the reader's script counts them."""
    return [block for part in parts
            for block in (*part.blocks, *part.footnotes)]


def links_put_in(parts: list, ranges: dict) -> list:
    """``[number, words]`` for each paragraph its links change, for an opinion
    shown before they were found."""
    out: list = []
    for number, block in enumerate(opinion_blocks(parts)):
        ours = ranges.get(id(block))
        if ours:
            out.append([number, block_inside(block, ours)])
    return out


def opinion_html(parts: list, *, state_court: bool = False,
                 scotus: bool = False, court: str = "",
                 ranges: "dict | None" = None) -> tuple:
    """``(html, sections)``: the opinion, and each of its writings as the
    reader lists them, ``{"id", "label", "kind", "writer", "role"}``.
    *ranges* are its links, when they have been found (see
    text_links.text_opinion_link_ranges)."""
    writers = OpinionWriters(lambda: parts, scotus, lambda: court)
    writers.label_lead(parts)
    if ranges is None:
        ranges = text_opinion_link_ranges(
            parts, state_court=state_court) or {}
    out: list = []
    sections: list = []
    for i, part in enumerate(parts):
        ident = f"part-{i}"
        writer, role = (("", "") if part.kind == "header"
                        else writer_of(part, writers))
        sections.append({"id": ident, "label": part.label, "kind": part.kind,
                         "writer": writer, "role": role})
        out.append(f'<section id="{ident}" class="part {part.kind}">')
        if part.kind != "header":
            out.append(f'<div class="label">{escape(part.label)}</div>')
        out += [block_html(b, ranges.get(id(b))) for b in part.blocks]
        if part.footnotes:
            out.append('<div class="notes">')
            out += [block_html(b, ranges.get(id(b))) for b in part.footnotes]
            out.append("</div>")
        out.append("</section>")
    return "\n".join(out), sections


_PARAGRAPH_RE = re.compile(
    r"<(p|h3|blockquote)(?: class=\"center\")?>(.*?)</\1>", re.DOTALL)
_PAGE_RE = re.compile(r'<span class="pg" data-p="(\d+)">')


def _plain(html: str) -> str:
    return unescape(re.sub(r"<[^>]+>", "", html))


def place_in(html: str, place) -> tuple:
    """Where a citing_place.CitingPlace is in an opinion's *html*, as the
    reader's script is told it: the paragraph (see :func:`opinion_blocks`) and
    letter it begins and ends at, "12:30:12:95"; and the report's page that is
    on.  Each is "" where it is not known."""
    paragraphs = [m[2] for m in _PARAGRAPH_RE.finditer(html)]
    texts = [_plain(inner) for inner in paragraphs]
    opinion = re.search(r'<section id="[^"]*" class="part (?!header")', html)
    before = len(_PARAGRAPH_RE.findall(html[:opinion.start()])) \
        if opinion else 0
    starts, length = [], 0
    for text in texts:
        starts.append(length)
        length += len(text) + 1
    found = place.find("\n".join(texts), (starts + [0])[before])
    if found is None:
        return "", ""

    def spot(at: int) -> tuple:
        which = bisect.bisect_right(starts, at) - 1
        return which, at - starts[which]

    def told(which: int, at: int) -> str:
        # The script counts in UTF-16.
        return f"{which}:{len(texts[which][:at].encode('utf-16-le')) // 2}"

    (first, start), (last, end) = spot(found[0]), spot(found[1] - 1)
    page = ""
    for which, inner in enumerate(paragraphs[:first + 1]):
        for mark in _PAGE_RE.finditer(inner):
            if which < first or len(_plain(inner[:mark.start()])) <= start:
                page = mark[1]
    return f"{told(first, start)}:{told(last, end + 1)}", page


def star_pages(parts: list) -> list:
    """The reporter's page numbers set in the text, in order."""
    return [page for part in parts for block in part.blocks
            for span in block.spans if span.pagenum
            and (page := starred_page(span.text)) is not None]


# ---------------------------------------------------------------------------
# Statutes, regulations, rules and the Constitution
# ---------------------------------------------------------------------------

# A source's own way of naming its other provisions, as the desktop app's
# statute window reads it: "section 102 of title 5", "§ 1614.106(a)".
_USC_XREF_RE = re.compile(
    r"\bsections?\s+(\d+[a-zA-Z0-9]*(?:[-–—]\d+[a-zA-Z0-9]*)?)"
    r"((?:\((?:\d{1,3}|[ivxIVX]{2,4}|[a-zA-Z]{1,3})\))*)"
    r"\s+of\s+(?:[Tt]itle\s+(\d{1,2})|this\s+title)", re.IGNORECASE)
_CFR_SECREF_RE = re.compile(
    r"§§?\s*(\d+[a-zA-Z]?\.\d+[a-zA-Z0-9]*)"
    r"((?:\((?:\d{1,3}|[ivxIVX]{2,4}|[a-zA-Z]{1,3})\))*)")
_ENUM_LEAD_RE = re.compile(
    r"((?:\((?:\d{1,3}[A-Za-z]{0,2}|[a-zA-Z]{1,4})\)\s*)+)")


def _subs(text: str) -> str:
    return ",".join(re.findall(r"\(([^)]+)\)", text or ""))


def statute_refs(doc, text: str) -> list:
    """``(start, end, kind, value)`` for each provision *text*, a paragraph of
    *doc*, cites: the first and longest where two overlap."""
    refs: list = []
    for pattern, kind, spec in (
            (us_code.USC_CITE_RE, "usc", us_code.cite_spec),
            (ecfr.CFR_CITE_RE, "cfr", ecfr.cite_spec),
            (fed_rules.RULE_CITE_RE, "rule", fed_rules.cite_spec),
            (statutes_at_large.STAT_CITE_RE, "statpdf",
             statutes_at_large.url_for),
            (federal_register.FR_CITE_RE, "frpdf", federal_register.url_for)):
        refs += [(m.start(), m.end(), kind, value)
                 for m in pattern.finditer(text) if (value := spec(m))]
    refs += [(m.start(), m.end(), "const", constitution.cite_spec(m))
             for m in constitution.CONST_CITE_RE.finditer(text)
             if constitution.is_citation(m.group(0))]
    refs += [(c.start, c.end, *state_statutes.action_for(c))
             for c in state_statutes.iter_cites(text)]
    if doc.kind == "usc":
        for m in _USC_XREF_RE.finditer(text):
            section = re.sub("[–—]", "-", m.group(1))
            refs.append((m.start(), m.end(), "usc",
                         f"{m.group(3) or doc.title}:{section}:"
                         f"{_subs(m.group(2))}"))
    elif doc.kind == "cfr":
        refs += [(m.start(), m.end(), "cfr",
                  f"{doc.title}:{m.group(1)}:{_subs(m.group(2))}")
                 for m in _CFR_SECREF_RE.finditer(text)]
    elif doc.kind == "rule":
        refs += [(m.start(), m.end(), "rule",
                  fed_rules.bare_rule_spec(m, doc.set_key))
                 for m in fed_rules.BARE_RULE_RE.finditer(text)]
    out: list = []
    for ref in sorted(refs, key=lambda r: (r[0], -r[1])):
        if not out or ref[0] >= out[-1][1]:
            out.append(ref)
    return out


def _linked(doc, text: str, styles=()) -> str:
    """*text* with its citations linked, in the *styles* its page set it in
    (``(start, end, "bold" | "italic" | "bolditalic")``)."""
    refs = statute_refs(doc, text)
    marks: list = []
    for start, end, style in styles or ():
        try:
            marks.append((int(start), int(end), str(style)))
        except (TypeError, ValueError):
            continue
    cuts = sorted({0, len(text), *(
        min(max(edge, 0), len(text))
        for start, end, *_rest in (*refs, *marks) for edge in (start, end))})
    out: list = []
    for lo, hi in zip(cuts, cuts[1:]):
        piece = escape(text[lo:hi], quote=False)
        for start, end, style in marks:
            if start <= lo and hi <= end:
                if "bold" in style:
                    piece = f"<b>{piece}</b>"
                if "italic" in style:
                    piece = f"<i>{piece}</i>"
        ref = next((r for r in refs if r[0] <= lo and hi <= r[1]), None)
        if ref:
            href = escape(link(ref[2], ref[3], text[ref[0]:ref[1]]))
            piece = f'<a class="c" href="{href}">{piece}</a>'
        out.append(piece)
    return "".join(out)


def _table(doc, rows: list) -> str:
    out = ['<div class="table"><table>']
    for kind, text in rows:
        cell = "th" if kind.endswith("head") else "td"
        out.append("<tr>" + "".join(
            f"<{cell}>{_linked(doc, educate_quotes(value))}</{cell}>"
            for value in text.split("\t")) + "</tr>")
    return "".join(out) + "</table></div>"


def statute_html(doc, wanted: tuple = ()) -> tuple:
    """``(html, target)``: a section, and the id of the paragraph the citation
    that opened it pins — its subdivisions are *wanted* — or "".

    Each paragraph says which subdivision it is in (``data-path``), for a
    passage copied with its citation.  The notes are a part of their own, put
    away until asked for."""
    paras = doc.paras
    paths = us_code.statute_paths(paras) if doc.kind == "usc" else None
    all_styles = getattr(doc, "para_styles", None) or []
    as_on_site = bool(getattr(doc, "site_formatting", False))
    wanted = [sub for sub in wanted if sub]
    path: list = []
    target = ""
    body: list = []
    notes: list = []
    i = 0
    while i < len(paras):
        kind, indent, text = paras[i][:3]
        out = notes if kind.startswith("note") else body
        if kind in us_code.TABLE_KINDS:
            rows = []
            while i < len(paras) and paras[i][0] in us_code.TABLE_KINDS:
                rows.append((paras[i][0], paras[i][2]))
                i += 1
            out.append(_table(doc, rows))
            continue
        styles = all_styles[i] if as_on_site and i < len(all_styles) else ()
        if not as_on_site:
            text = educate_quotes(text)
        ident = f"s-{i}"
        lead = ""
        if kind in ("body", "head"):
            found = _ENUM_LEAD_RE.match(text)
            lead = found.group(1) if found else ""
            if paths is not None:
                path = list(paths[i])
            elif lead:
                path[indent:] = (ecfr._structural_enums(text)
                                 if doc.kind == "cfr"
                                 else re.findall(r"\(([^)]+)\)", lead))
            if wanted and not target:
                section = (re.match(r"Section\s+(\d+)", text)
                           if doc.kind == "const" and kind == "head" else None)
                if (path[:len(wanted)] == wanted
                        or section and section.group(1) == wanted[0]):
                    target = ident
        place = escape("".join(f"({sub})" for sub in path))
        inside = (_linked(doc, text, styles) if styles or not lead
                  else f"<b>{escape(lead.rstrip())}</b> "
                  + _linked(doc, text[len(lead):].lstrip()))
        if kind == "sechead":
            out.append(f"<h2>{escape(text)}</h2>")
        else:
            out.append(
                f'<p id="{ident}" class="{kind} in{min(indent, 6)}" '
                f'data-path="{place}">{inside}</p>')
        i += 1
    html = f'<section class="statute">{"".join(body)}</section>'
    if notes:
        html += (f'<details class="notes"><summary>Notes</summary>'
                 f'{"".join(notes)}</details>')
    return html, target


def unit_html(unit, here: str = "") -> str:
    """The table of contents of a title, chapter, part or set of rules, the
    section *here* marked in it."""
    kind = getattr(unit, "kind", "usc")
    out = [f'<section class="unit"><h2>{escape(unit.heading)}</h2>']
    for index, entry in enumerate(unit.entries):
        depth = min(entry.depth, 6)
        if entry.kind == "group":
            out.append(f'<p class="group in{depth}">{escape(entry.label)}</p>')
            continue
        words = (f'<b class="n">{escape(entry.label)}</b> '
                 f"{escape(entry.heading or '')}")
        if entry.kind == "section":
            href = link(kind, f"{unit.title}:{entry.section}:")
        else:
            href = link("unit-entry", f"{kind}|{unit.granule}|{index}")
        mark = (" here" if here and entry.kind == "section"
                and entry.section == here else "")
        out.append(f'<p class="entry in{depth}{mark}">'
                   f'<a href="{escape(href)}">{words}</a></p>')
    if unit.partial:
        out.append('<p class="credit">The rest of this list could not be '
                   "read.</p>")
    return "".join(out) + "</section>"
