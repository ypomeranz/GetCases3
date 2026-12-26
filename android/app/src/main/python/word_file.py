"""An opinion or a statute, as page_html.py lays it out, as a Word document.

Its footnotes are the document's own, under the numbers the opinion gives
them, and the report's page numbers stay in the text in brackets, as a
quotation is cited to them.  The links, which only this app can follow, are
left out; so are the notes under a statute.
"""

from __future__ import annotations

import re
import zipfile
from html import escape
from html.parser import HTMLParser

_W = 'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"'
_HEAD = '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'
_PARAS = {"p", "h2", "h3", "blockquote", "div"}
#: The runs' own styles, by the tag that sets them, in the order Word wants.
_STYLES = (("b", "<w:b/>"), ("i", "<w:i/>"), ("small", '<w:sz w:val="19"/>'),
           ("u", '<w:u w:val="single"/>'),
           ("sup", '<w:vertAlign w:val="superscript"/>'))
_INDENT = 360      # twentieths of a point, for each level of a statute

_PARTS = {
    "[Content_Types].xml": '<Types xmlns="http://schemas.openxmlformats.org/'
    'package/2006/content-types"><Default Extension="rels" ContentType='
    '"application/vnd.openxmlformats-package.relationships+xml"/><Default '
    'Extension="xml" ContentType="application/xml"/>' + "".join(
        f'<Override PartName="/{name}.xml" ContentType="application/vnd.'
        f'openxmlformats-{kind}+xml"/>' for name, kind in (
            ("word/document",
             "officedocument.wordprocessingml.document.main"),
            ("word/styles", "officedocument.wordprocessingml.styles"),
            ("word/footnotes", "officedocument.wordprocessingml.footnotes"),
            ("word/footer1", "officedocument.wordprocessingml.footer"),
            ("docProps/core", "package.core-properties"))) + "</Types>",
    "_rels/.rels": '<Relationships xmlns="http://schemas.openxmlformats.org/'
    'package/2006/relationships"><Relationship Id="rId1" Type="http://'
    'schemas.openxmlformats.org/officeDocument/2006/relationships/'
    'officeDocument" Target="word/document.xml"/><Relationship Id="rId2" '
    'Type="http://schemas.openxmlformats.org/package/2006/relationships/'
    'metadata/core-properties" Target="docProps/core.xml"/></Relationships>',
    "word/_rels/document.xml.rels": '<Relationships xmlns="http://schemas.'
    'openxmlformats.org/package/2006/relationships">' + "".join(
        f'<Relationship Id="rId{i}" Type="http://schemas.openxmlformats.org/'
        f'officeDocument/2006/relationships/{kind}" Target="{target}.xml"/>'
        for i, (kind, target) in enumerate((
            ("styles", "styles"), ("footnotes", "footnotes"),
            ("footer", "footer1")), 1)) + "</Relationships>",
    "word/footer1.xml": f'<w:ftr {_W}><w:p><w:pPr><w:jc w:val="center"/>'
    '</w:pPr><w:r><w:fldChar w:fldCharType="begin"/></w:r><w:r><w:instrText>'
    'PAGE</w:instrText></w:r><w:r><w:fldChar w:fldCharType="separate"/></w:r>'
    '<w:r><w:t>1</w:t></w:r><w:r><w:fldChar w:fldCharType="end"/></w:r></w:p>'
    "</w:ftr>",
}


def _style(name: str, shown: str, para: str = "", run: str = "",
           based: str = "Normal") -> str:
    return (f'<w:style w:type="paragraph" w:styleId="{name}"><w:name '
            f'w:val="{shown}"/>'
            + (f'<w:basedOn w:val="{based}"/>' if name != "Normal" else "")
            + f"<w:pPr>{para}</w:pPr><w:rPr>{run}</w:rPr></w:style>")


_STYLE_SHEET = (
    f"<w:styles {_W}><w:docDefaults><w:rPrDefault><w:rPr><w:rFonts "
    'w:ascii="Times New Roman" w:hAnsi="Times New Roman" '
    'w:eastAsia="Times New Roman" w:cs="Times New Roman"/><w:sz w:val="24"/>'
    '<w:lang w:val="en-US"/></w:rPr></w:rPrDefault></w:docDefaults>'
    + _style("Normal", "Normal", '<w:spacing w:after="160" w:line="269" '
             'w:lineRule="auto"/>').replace(
                 '<w:style w:type="paragraph"',
                 '<w:style w:type="paragraph" w:default="1"')
    + _style("Title", "Title", '<w:spacing w:after="360"/><w:jc '
             'w:val="center"/>', '<w:b/><w:sz w:val="28"/>')
    + _style("Heading1", "heading 1", '<w:keepNext/><w:spacing w:before="360"'
             ' w:after="200"/><w:outlineLvl w:val="0"/>', "<w:b/>")
    + _style("Heading2", "heading 2", '<w:keepNext/><w:spacing w:before="240"'
             ' w:after="160"/><w:jc w:val="center"/><w:outlineLvl '
             'w:val="1"/>', "<w:b/>")
    + _style("Quote", "Quote", '<w:ind w:left="720" w:right="720"/>')
    + _style("Centered", "Centered", '<w:jc w:val="center"/>')
    + _style("FootnoteText", "footnote text", '<w:spacing w:after="60" '
             'w:line="240" w:lineRule="auto"/>', '<w:sz w:val="20"/>')
    + "</w:styles>")


class _Reader(HTMLParser):
    """The paragraphs of page_html.py's HTML.

    ``paras`` are ``(properties, runs, note)``: *note* is the id of the
    footnote a paragraph belongs to, or "" for one of the body.  A run is the
    XML of one, or ``("note", id, styles, mark)`` where a footnote is called
    for."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.paras: list = []
        self._runs: "list | None" = None
        self._props = ""
        self._on: list = []         # the tags open that style a run
        self._links: list = []      # what each <a> open is
        self._spans: list = []
        self._notes = 0             # how deep in the notes, 0 for outside
        self._divs: list = []
        self._note = ""
        self._skipped = 0           # inside a statute's notes
        self._table: "list | None" = None

    def handle_starttag(self, tag, attrs) -> None:
        at = dict(attrs)
        kind = (at.get("class") or "").split()
        if tag == "details" or self._skipped:
            self._skipped += tag == "details"
            return
        if tag == "div" and "label" not in kind:
            self._divs.append(kind)
            if "notes" in kind:
                self._note = ""
        elif tag in _PARAS:
            self._divs += [kind] if tag == "div" else []
            self._start(tag, kind)
        elif tag == "section":
            self._note = ""
        elif tag == "table":
            self._table = []
        elif tag == "tr":
            self._table.append([])
        elif tag in ("td", "th"):
            self._runs, self._props = [], ""
        elif tag == "a":
            self._links.append(kind)
            if "fnr" in kind and self._runs is not None:
                self._runs.append(("note", at.get("href", "").removeprefix(
                    "#n-"), "", ""))
            elif "fnd" in kind:
                self._note = at.get("id", "").removeprefix("n-")
        elif tag == "span":
            self._spans.append(kind)
        else:
            self._on.append(tag)

    def _start(self, tag: str, kind: list) -> None:
        style = {"h2": "Heading1", "h3": "Heading2", "div": "Heading1",
                 "blockquote": "Quote"}.get(tag, "")
        if "center" in kind:
            style = "Centered"
        depth = next((int(k[2:]) for k in kind
                      if re.fullmatch(r"in\d", k)), 0)
        self._props = ((f'<w:pStyle w:val="{style}"/>' if style else "")
                       + (f'<w:ind w:left="{depth * _INDENT}"/>' if depth
                          else ""))
        self._runs = []
        if "head" in kind:
            self._on.append("b")

    def handle_endtag(self, tag) -> None:
        if self._skipped:
            self._skipped -= tag == "details"
            return
        if tag == "div":
            if "label" not in (self._divs.pop() if self._divs else ()):
                return
        if tag in _PARAS:
            if self._runs:
                self.paras.append((self._props, self._runs, self._note))
            self._runs, self._on = None, []
        elif tag in ("td", "th"):
            self._table[-1].append(self._runs or [])
            self._runs = None
        elif tag == "table":
            self.paras.append(("table", self._table, ""))
            self._table = None
        elif tag == "a" and self._links:
            self._links.pop()
        elif tag == "span" and self._spans:
            self._spans.pop()
        elif tag in self._on:
            self._on.reverse()
            self._on.remove(tag)
            self._on.reverse()

    def handle_data(self, data) -> None:
        if self._runs is None or self._skipped:
            return
        if self._links and "fnd" in self._links[-1]:
            data = data.strip() + " " if data.strip() else ""
        if not data:
            return
        styles = "".join(xml for tag, xml in _STYLES if tag in self._on)
        if self._links and "fnr" in self._links[-1]:
            _note, ident, _styles, mark = self._runs[-1]
            self._runs[-1] = ("note", ident, styles, mark + data)
            return
        if self._spans and "pg" in self._spans[-1]:
            data = f"[{data.strip()}] "
        self._runs.append(_run(data, styles))


def _run(text: str, styles: str = "") -> str:
    # Nothing XML 1.0 has no way to write.
    text = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f\ufffe\uffff]", "", text)
    return (f"<w:r>{f'<w:rPr>{styles}</w:rPr>' if styles else ''}"
            f'<w:t xml:space="preserve">{escape(text, quote=False)}</w:t>'
            "</w:r>")


def _paragraph(props: str, runs: str) -> str:
    return f"<w:p>{f'<w:pPr>{props}</w:pPr>' if props else ''}{runs}</w:p>"


def _table(rows: list) -> str:
    edges = "".join(f'<w:{side} w:val="single" w:sz="4" w:color="999999"/>'
                    for side in ("top", "left", "bottom", "right", "insideH",
                                 "insideV"))
    wide = max((len(row) for row in rows), default=1) or 1
    out = [f'<w:tbl><w:tblPr><w:tblW w:w="5000" w:type="pct"/><w:tblBorders>'
           f"{edges}</w:tblBorders></w:tblPr><w:tblGrid>"
           + f'<w:gridCol w:w="{9360 // wide}"/>' * wide + "</w:tblGrid>"]
    for row in rows:
        out.append("<w:tr>" + "".join(
            f'<w:tc><w:tcPr><w:tcW w:w="{9360 // wide}" w:type="dxa"/>'
            f"</w:tcPr>{_paragraph('', ''.join(cell))}</w:tc>"
            for cell in row + [[]] * (wide - len(row))) + "</w:tr>")
    return "".join(out) + "</w:tbl>" + _paragraph("", "")


def write_docx(html: str, title: str, path: str) -> None:
    """Writes *html*, headed *title*, to *path*."""
    reader = _Reader()
    reader.feed(html)
    reader.close()
    notes: dict = {}
    for props, runs, note in reader.paras:
        if note and props != "table":
            notes.setdefault(note, []).append(runs)
    called: dict = {}       # the notes the text calls for, as numbered here

    def words(runs: list, calls: bool = True) -> str:
        out = []
        for run in runs:
            if isinstance(run, str):
                out.append(run)
                continue
            _note, ident, styles, mark = run
            if not mark:
                continue
            raised = (styles if "superscript" in styles else
                      styles + '<w:vertAlign w:val="superscript"/>')
            if not calls or ident not in notes or ident in called:
                out.append(_run(mark, raised))
                continue
            called[ident] = len(called) + 1
            out.append(
                f"<w:r><w:rPr>{raised}</w:rPr><w:footnoteReference "
                f'w:customMarkFollows="1" w:id="{called[ident]}"/><w:t>'
                f"{escape(mark.strip(), quote=False)}</w:t></w:r>")
        return "".join(out)

    body = [_paragraph('<w:pStyle w:val="Title"/>', _run(title))]
    for props, runs, note in reader.paras:
        if props == "table":
            body.append(_table([[[words(cell)] for cell in row]
                                for row in runs]))
        elif not note:
            body.append(_paragraph(props, words(runs)))
    # A note nothing in the text calls for is still the opinion's.
    body += [_paragraph("", words(runs, False)) for ident, paras
             in notes.items() if ident not in called for runs in paras]
    foot = "".join(
        f'<w:footnote w:id="{number}">' + "".join(
            _paragraph('<w:pStyle w:val="FootnoteText"/>', words(runs, False))
            for runs in notes[ident]) + "</w:footnote>"
        for ident, number in called.items())
    rule = ('<w:footnote w:type="{0}" w:id="{1}"><w:p><w:pPr><w:spacing '
            'w:after="0"/></w:pPr><w:r><w:{0}/></w:r></w:p></w:footnote>')
    parts = {
        **_PARTS, "word/styles.xml": _STYLE_SHEET,
        "word/document.xml":
            f'<w:document {_W} xmlns:r="http://schemas.openxmlformats.org/'
            'officeDocument/2006/relationships"><w:body>' + "".join(body)
            + '<w:sectPr><w:footerReference w:type="default" r:id="rId3"/>'
            '<w:pgSz w:w="12240" w:h="15840"/><w:pgMar w:top="1440" '
            'w:right="1440" w:bottom="1440" w:left="1440" w:header="720" '
            'w:footer="720" w:gutter="0"/></w:sectPr></w:body></w:document>',
        "word/footnotes.xml": f"<w:footnotes {_W}>"
            + rule.format("separator", -1)
            + rule.format("continuationSeparator", 0) + foot
            + "</w:footnotes>",
        "docProps/core.xml": '<cp:coreProperties xmlns:cp="http://schemas.'
            'openxmlformats.org/package/2006/metadata/core-properties" '
            'xmlns:dc="http://purl.org/dc/elements/1.1/"><dc:title>'
            f"{escape(title, quote=False)}</dc:title></cp:coreProperties>"}
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as out:
        for name, xml in parts.items():
            out.writestr(name, _HEAD + xml)
