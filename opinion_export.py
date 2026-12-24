"""An opinion as a document: in Rich Text, or in LaTeX to be typeset."""

from __future__ import annotations

import re
import tkinter as tk
from dataclasses import dataclass
from typing import Callable, NamedTuple, Optional

import rtf_output
from cite_forms import CITE_PARSE_RE
from front_matter import front_matter_section_label
from latex_output import (
    LATEX_PREAMBLE,
    dump_export_paragraphs,
    latex_escape,
    latex_footnote_body,
    latex_paragraphs,
    section_body_ranges,
    strip_note_marker,
    tk_ix,
)
from opinion_notes import Note, OpinionNotes
from rtf_output import RTF_HEADER, rtf_escape

#: The running head's color by the kind of opinion under it: a dissent's red,
#: a concurrence's green, and slate for one that says neither.  The opinions
#: themselves are black.
_HEAD_COLORS = {"dissent": "\\cf2 ", "concurrence": "\\cf3 ",
                "separate": "\\cf4 "}


class Section(NamedTuple):
    """A run of the opinion that begins on a page of its own."""

    #: Whose opinion it is, or what front matter: "" when it does not say.
    label: str
    start: str
    end: str
    kind: str


@dataclass
class OpinionDocument:
    """The opinion in *text*, to be laid out as a document."""

    text: tk.Text
    notes: OpinionNotes
    #: The case's citation, and the name that begins it.
    citation: str
    name: str
    #: The report its star pages are counted in.
    cite: str
    #: Its writings, and where each on screen is: ``(start, end, which)``.
    parts: list
    regions: list
    #: ``byline(part)`` is how a citation names a writing's author.
    byline: Callable

    def __post_init__(self) -> None:
        self.citation = self.citation.rstrip(".")

    def sections(self) -> list[Section]:
        """The document's sections: front matter the report names — a
        syllabus, headnotes, the arguments of counsel — on pages of its own,
        the way the reports print it; the caption and the opinion of the
        court; and each concurrence and dissent.  Text without parts is all
        one."""
        parts, regions = self.parts, self.regions
        if not parts or not regions:
            return [Section("", "1.0", self.text.index("end-1c"), "majority")]
        kinds = [parts[which].kind for _start, _end, which in regions]

        def first_not(kinds_before: tuple) -> int:
            return next((i for i, kind in enumerate(kinds)
                         if kind not in kinds_before), len(kinds))

        front = first_not(("header",))
        court = first_not(("header", "majority"))
        out: list[Section] = []
        # With no opinion of the court after it the front matter is the whole
        # document, and there is nothing for it to be in front of.
        label = front_matter_section_label(
            [parts[which] for _start, _end, which in regions[:front]]
        ) if 0 < front < court else ""
        if label:
            out.append(Section(label, regions[0][0], regions[front - 1][1],
                               "frontmatter"))
        main = regions[front if label else 0:court]
        if main:
            lead = next((parts[which] for _start, _end, which in main
                         if parts[which].kind == "majority"), None)
            out.append(Section(self.byline(lead) if lead is not None else "",
                               main[0][0], main[-1][1], "majority"))
        out += [Section(self.byline(parts[which]), start, end,
                        parts[which].kind)
                for start, end, which in regions[court:]]
        return out

    # -- Rich Text ------------------------------------------------------------

    def rtf(self) -> str:
        """In two columns, each section on a new page with the citation and
        its author in the running head, and the pages numbered through."""
        out = [RTF_HEADER]
        for section in self.sections():
            out.append("\\sect\\sectd\\sbkpage\\cols2\\colsx432\n"
                       if len(out) > 1
                       else "\\sectd\\sbknone\\cols2\\colsx432\n")
            head = self.citation + (f" — {section.label}" if section.label
                                    else "")
            out.append("{\\header\\pard\\qc\\fs18\\i "
                       + _HEAD_COLORS.get(section.kind, "")
                       + rtf_escape(head) + "\\par}\n")
            out.append("{\\footer\\pard\\qc\\fs18\\chpgn\\par}\n")
            out.append(self._body_rtf(section.start, section.end))
        return "".join(out) + "}"

    def rtf_undivided(self) -> str:
        """The text on screen in two columns, in one section and with no
        running head."""
        return rtf_output.rtf_document(self._body_rtf("1.0", "end-1c"),
                                       two_columns=True, page_footer=True)

    def _body_rtf(self, start: str, end: str) -> str:
        return rtf_output.dump_to_rtf(self.text, start, end,
                                      fn_links=self.notes.links())

    # -- LaTeX ----------------------------------------------------------------

    def latex(self) -> str:
        """In two columns, justified, in Century Schoolbook or the closest
        face installed; footnotes at the foot of the column that calls them;
        star pages kept in the text, and the pages each page holds in its
        running head; and each section on a new page under a head of its
        own."""
        report, first_page = self._star_pages()
        out = [LATEX_PREAMBLE]
        if report:
            out.append("\\renewcommand{\\reporterhead}{%s \\reporterrange}\n"
                       % latex_escape(report))
        out.append("\\begin{document}\n\\thispagestyle{plain}%\n")
        if first_page is not None:
            out.append("\\opfirstreporterpage=%d\\relax%%\n" % first_page)
            out.append("\\markboth{%d}{%d}%%\n" % (first_page, first_page))
        head = latex_escape(self.citation)
        if self.name and self.citation.startswith(self.name):
            head = "\\textit{%s}%s" % (
                latex_escape(self.name),
                latex_escape(self.citation[len(self.name):]))
        for i, section in enumerate(self.sections()):
            if i:
                out.append("\\clearpage\n")
            label = (" --- " + latex_escape(section.label) if section.label
                     else "")
            out.append("\\renewcommand{\\opinionhead}{%s}%%\n"
                       % (head + label))
            out.append(self._section_latex(section, title=i == 0))
        out.append("\\end{document}\n")
        return "".join(out)

    def _star_pages(self) -> tuple[str, Optional[int]]:
        """The report whose pages the text is starred with, and the page it
        begins on: ("", None) for a text without star pages."""
        text = self.text
        marker = text.tag_nextrange("pagenum", "1.0")
        if not marker:
            return "", None
        cite = CITE_PARSE_RE.match(self.cite or "")
        if cite:
            return f"{cite.group(1)} {cite.group(2)}", int(cite.group(3))
        number = re.search(r"\d+", text.get(*marker))
        if number is None:
            return "", None
        page = int(number.group(0))
        if text.get("1.0", marker[0]).strip():
            page = max(1, page - 1)     # it began on the page before
        return "", page

    def section_notes(self, start: str, end: str) -> list[Note]:
        """The notes between *start* and *end*, in order — each with real
        indices for its marks, as latex_output wants them."""
        index = self.text.index
        low, high = tk_ix(index(start)), tk_ix(index(end))
        notes = [note._replace(start=str(index(note.start)),
                               end=str(index(note.end)))
                 for note in self.notes.notes]
        return sorted((note for note in notes
                       if low <= tk_ix(note.start) < high),
                      key=lambda note: tk_ix(note.start))

    def _section_latex(self, section: Section, title: bool) -> str:
        """A section, with each footnote made a \\footnote where the text
        calls it."""
        links = self.notes.links()
        notes = self.section_notes(section.start, section.end)
        by_id: dict[str, tuple[str, str]] = {}
        in_order: list[tuple[str, str, str]] = []
        for note in notes:
            paras = dump_export_paragraphs(
                self.text, [(note.start, note.end)], links)
            fid, printed = strip_note_marker(paras)
            label = ((note.number or printed).strip().strip("[]").rstrip(".")
                     or "*")
            body = latex_footnote_body(paras)
            if fid:
                by_id.setdefault(fid, (label, body))
            in_order.append((fid, label, body))
        called: set[str] = set()
        out = [latex_paragraphs(
            dump_export_paragraphs(
                self.text,
                section_body_ranges(section.start, section.end, notes),
                links),
            by_id, called, title_block=title)]
        uncalled = [(label, body) for fid, label, body in in_order
                    if body and fid not in called]
        if uncalled:
            # Notes the section's text does not call, or whose marker was not
            # found in it, stay at its end.
            out.append("\\bigskip\\noindent\\rule{2in}{0.4pt}\\par"
                       "\\smallskip\n\\begin{footnotesize}\n")
            out += ["\\noindent\\textsuperscript{%s} %s\\par\\smallskip\n"
                    % (latex_escape(label), body) for label, body in uncalled]
            out.append("\\end{footnotesize}\n")
        return "".join(out)
