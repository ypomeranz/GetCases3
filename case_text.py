"""A CourtListener case's text, put together from its opinions.

CourtListener keeps a case as separate opinions, sometimes with a combined
one beside them, and each in whichever of several forms its source had.
"""

from __future__ import annotations

import re
from concurrent.futures import ThreadPoolExecutor
from html import escape
from typing import Optional

import court_print
from case_law_parse import rejoin_narrated_writings, split_embedded_writings
from cl_parse import parse_cl_html
from courtlistener import OPINION_TEXT_FIELDS


OPINION_TYPE_LABELS: dict[str, str] = {
    "010combined": "Opinion",
    "015unamimous": "Unanimous Opinion",
    "020lead": "Lead Opinion",
    "025plurality": "Plurality Opinion",
    "030concurrence": "Concurrence",
    "035concurrenceinpart": "Concurrence in Part",
    "040dissent": "Dissent",
    "050addendum": "Addendum",
    "060remittitur": "Remittitur",
    "070rehearing": "Rehearing",
    "080onthemerits": "On the Merits",
    "090onmotiontoamend": "On Motion to Amend",
}


def strip_html(html: str) -> str:
    """Strip HTML tags, converting block-level tags to newlines first."""
    text = re.sub(
        r"<(br|/p|/div|/h[1-6]|/li|/tr|/blockquote)\b[^>]*>",
        "\n", html, flags=re.IGNORECASE,
    )
    text = re.sub(r"<[^>]+>", "", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


# CL opinion-type codes → OpinionPart kind
CL_TYPE_KIND: dict[str, str] = {
    "010combined": "majority",
    "015unamimous": "majority",
    "020lead": "majority",
    "025plurality": "majority",
    "030concurrence": "concurrence",
    "035concurrenceinpart": "concurrence",
    "040dissent": "dissent",
    "050addendum": "majority",
    "060remittitur": "majority",
    "070rehearing": "majority",
    "080onthemerits": "majority",
    "090onmotiontoamend": "majority",
}


#: CAP headmatter elements that duplicate metadata the header already shows.
HEADMATTER_DROP = {"parties", "docketnumber", "court", "decisiondate",
                    "otherdate", "citation"}
#: Section headings for the elements that are shown, in CAP's own order.
HEADMATTER_HEADINGS = {
    "headnotes": "Headnotes", "syllabus": "Syllabus", "summary": "Summary",
    "attorneys": "Counsel", "seealso": "See Also", "history": "History",
    "disposition": "Disposition", "correction": "Correction",
}
HEADMATTER_EL_RE = re.compile(
    r"<(parties|docketnumber|court|decisiondate|otherdate|citation|"
    r"headnotes|syllabus|summary|attorneys|seealso|history|disposition|"
    r"correction)\b[^>]*>(.*?)</\1>",
    re.IGNORECASE | re.DOTALL,
)


def headmatter_blocks(headmatter: str) -> "tuple[list, list]":
    """(blocks, footnotes) rendering a cluster's CAP ``headmatter`` — the
    material printed before the opinion (headnotes, the arguments of counsel,
    procedural summaries).  Elements duplicating the header metadata (parties,
    docket number, dates) are dropped; the rest keep their printed order, each
    section introduced by a small heading.  Reporter page markers inside the
    headmatter are removed: the argument pages would otherwise collide with
    the opinion's own star pagination in the page map."""
    try:
        from google_scholar import Block, Span
    except ImportError:
        return [], []
    blocks: list = []
    footnotes: list = []
    prev_tag = ""
    for m in HEADMATTER_EL_RE.finditer(headmatter or ""):
        tag = m.group(1).lower()
        if tag in HEADMATTER_DROP:
            continue
        try:
            parsed, fns = parse_cl_html(m.group(2), fn_prefix="hm_")
        except Exception as exc:
            print(f"[case text] reading the head matter: {exc}")
            parsed, fns = [], []
        # Drop star-pagination marker spans (see docstring).
        cleaned = []
        for b in parsed:
            spans = [s for s in b.spans if not s.pagenum]
            if any(s.text.strip() for s in spans):
                cleaned.append(Block(kind=b.kind, spans=spans))
        if not cleaned:
            continue
        if tag != prev_tag:
            heading = HEADMATTER_HEADINGS.get(tag, tag.title())
            blocks.append(Block(kind="heading",
                                spans=[Span(text=heading, bold=True)]))
            prev_tag = tag
        blocks.extend(cleaned)
        footnotes.extend(fns)
    return blocks, footnotes


def pick_combined_opinion(opinions: list[dict]) -> Optional[dict]:
    """The CourtListener "combined" opinion — the whole case as one
    document — when the cluster has one.  Prefer a combined record carrying
    reporter page markers; a lone unpaginated combined record is still useful
    because its plain text may be the cluster's only body.  The caller checks
    completeness against typed sub-opinions before allowing it to replace
    them."""
    def starred(op: dict) -> bool:
        return "star-pagination" in (
            op.get("html_with_citations") or op.get("html") or ""
        )
    combined = [op for op in opinions if "combined" in (op.get("type") or "")]
    for op in combined:
        if starred(op):
            return op
    # A number of lawbox/slip-opinion clusters expose only a combined
    # record, without star-pagination markup, or the same one twice over.  It
    # is still the only body and its plain_text can be segmented; the
    # completeness gate below prevents it from displacing any typed separate
    # writings.
    if combined:
        return max(combined, key=lambda op: _length([op]))
    hits = [op for op in opinions if starred(op)]
    return hits[0] if len(hits) == 1 else None


STRUCTURAL_CL_TYPES = {
    "015unamimous", "020lead", "025plurality", "030concurrence",
    "035concurrenceinpart", "040dissent",
}


def _plain_blocks(plain: str) -> "tuple[list, list]":
    """The paragraphs and footnotes of an opinion there is only the plain text
    of, read as CourtListener's own page of it is once its citations are
    linked: the text of the PDF, in one ``<pre>``."""
    if "\n" in plain and max(map(len, plain.splitlines())) < 400:
        blocks, footnotes = parse_cl_html(
            f'<pre class="inline">{escape(plain, quote=False)}</pre>')
        if blocks:
            return blocks, footnotes
    from google_scholar import (
        Block, Span, bind_signs_to_numbers, educate_quotes)
    plain = bind_signs_to_numbers(educate_quotes(plain))
    return [Block(kind="para", spans=[Span(text=para.strip())])
            for para in re.split(r"\n{2,}", plain) if para.strip()], []


def _has_all_of(parts: list, opinion: dict) -> bool:
    """Whether the text of *opinion* is in *parts*, judged by a run of words
    from its middle."""
    words = re.findall(r"\w+", strip_html(_html_of(opinion))
                       or opinion.get("plain_text") or "")
    if len(words) < 8:
        return True
    at = max(0, len(words) // 2 - 4)
    text = " ".join(b.text() for p in parts
                    for b in (*p.blocks, *(p.footnotes or [])))
    return " ".join(words[at:at + 8]) in " ".join(re.findall(r"\w+", text))


def combined_parts_cover_typed(opinions: list[dict], parts: list) -> bool:
    """Whether a parsed combined document preserves CourtListener's typed
    writings.

    A combined, star-paginated document is useful for reporter pages, but it
    is not necessarily complete.  Some clusters contain a truncated combined
    record alongside correctly typed lead/concurrence/dissent sub-opinions.
    Never let that convenience record erase a writing the API explicitly
    identifies.
    """
    expected: dict[str, int] = {"majority": 0, "concurrence": 0, "dissent": 0}
    for op in opinions:
        type_code = op.get("type") or ""
        if type_code not in STRUCTURAL_CL_TYPES:
            # An addendum, or an opinion on rehearing: the earliest reports'
            # cases can be a lead opinion and nothing but these.
            if "combined" not in type_code and not _has_all_of(parts, op):
                return False
            continue
        if not any((op.get(k) or "").strip() for k in (
            "html_with_citations", "html", "plain_text",
        )):
            continue
        expected[CL_TYPE_KIND.get(type_code, "majority")] += 1

    if not any(expected.values()):
        return True
    actual = {"majority": 0, "concurrence": 0, "dissent": 0}
    for part in parts:
        if getattr(part, "kind", "") in actual:
            actual[part.kind] += 1
    return all(actual[kind] >= count for kind, count in expected.items())


def _case_record(client, item: dict) -> tuple[dict, list[dict]]:
    """CourtListener's record of the case *item* names, and its opinions."""
    cluster_id = int(item.get("cluster_id") or item.get("id"))
    cluster, found = _record_as_is(client, cluster_id)
    if _bare_court_print(found):
        return _fuller_record(client, cluster_id, cluster, found)
    return cluster, found


def _record_as_is(client, cluster_id: int) -> "tuple[dict, list[dict]]":
    """One record and its opinions, both asked for at once.  Every reading of
    the text asks the same, so that the second has the first one's answer
    (see CourtListenerClient)."""
    with ThreadPoolExecutor(max_workers=1) as aside:
        opinions = aside.submit(
            client.cluster_opinions, cluster_id, OPINION_TEXT_FIELDS)
        cluster = client.get_cluster(
            cluster_id,
            fields="case_name,citations,attorneys,syllabus,headnotes,"
                   "headmatter,date_filed,docket")
        return cluster, opinions.result()


def _bare_court_print(opinions: "list[dict]") -> bool:
    """Whether all CourtListener has of a case in these *opinions* is the text
    of one of the Supreme Court's own PDFs: the slip opinion's, or that of the
    preliminary print of the U.S. Reports."""
    return (len(opinions) == 1
            and "star-pagination" not in _html_of(opinions[0])
            and court_print.is_court_print(opinions[0].get("plain_text") or ""))


def _html_of(opinion: dict) -> str:
    return opinion.get("html_with_citations") or opinion.get("html") or ""


def _length(opinions: "list[dict]") -> int:
    return sum(len(strip_html(_html_of(op)) or op.get("plain_text") or "")
               for op in opinions)


def _fuller_record(client, cluster_id: int, cluster: dict,
                   opinions: "list[dict]") -> "tuple[dict, list[dict]]":
    """The best text CourtListener has of a case it has several records of.

    A new Supreme Court case is there up to three times over: as its slip
    opinion, as the Supreme Court Reporter prints it, each writing by itself
    with the reporter's pages, and again, with the case's U.S. citation, as
    the preliminary print, whose text has letters missing.  The record asked
    for keeps its name and citations, and gets the others' citations and the
    best of the texts."""
    own = opinions[0].get("plain_text") or ""
    ranked: list = []
    try:
        docket = client._get_url(cluster["docket"], {
            "fields": "court_id,docket_number"})
        number = str(docket.get("docket_number") or "").strip()
        day = str(cluster.get("date_filed") or "")
        if docket.get("court_id") != "scotus" or not number or not day:
            return cluster, opinions
        for hit in client.search(
                f'docketNumber:"{number}"', type="o", court="scotus",
                date_filed_min=day, date_filed_max=day).get("results") or []:
            other = int(hit.get("cluster_id") or 0)
            if not other or other == cluster_id:
                continue
            reported = any("S. Ct." in str(c)
                           for c in hit.get("citation") or [])
            printed = any(re.search(r"/\d+us\d", str(op.get("download_url")))
                          for op in hit.get("opinions") or [])
            if reported or not printed and court_print.is_preliminary(own):
                # The latest of a slip opinion's revisions.
                ranked.append((reported, other))
    except Exception as exc:
        print(f"[cl-parts] looking for a fuller record: {exc}")
        return cluster, opinions
    for _reported, other in sorted(ranked, reverse=True)[:2]:
        try:
            theirs, texts = _record_as_is(client, other)
        except Exception as exc:
            print(f"[cl-parts] record {other}: {exc}")
            continue
        if _length(texts) < len(own) / 2:
            continue            # a part of it, or nothing
        merged = {**theirs, **{k: v for k, v in cluster.items() if v}}
        merged["citations"] = [
            *(cluster.get("citations") or []),
            *(c for c in theirs.get("citations") or []
              if c not in (cluster.get("citations") or []))]
        return merged, texts
    return cluster, opinions


def assemble_case_parts(client, item: dict) -> tuple:
    """Fetch a case from CourtListener and build structured OpinionParts.

    Returns (parts, all_blocks, plain_text, cluster_metadata).
    """
    try:
        from google_scholar import (
            Block, OpinionPart, Span, blocks_to_text, finish_block_text,
            link_footnotes_by_marker, parse_opinion_blocks, segment_blocks,
        )
    except ImportError:
        return [], [], "", {}

    cluster, opinions = _case_record(client, item)

    # The Bluebook date parenthetical needs the court, but citation-lookup
    # items don't carry it (the court lives on the docket).  Fill it in when
    # missing so e.g. "85 F. 271" cites as "(6th Cir. 1898)".
    if not str(item.get("court_id") or item.get("court") or "").strip():
        docket_url = cluster.get("docket")
        if docket_url:
            try:
                dk = client._get_url(docket_url, {"fields": "court_id"})
                if dk.get("court_id"):
                    item["court_id"] = dk["court_id"]
            except Exception as exc:
                print(f"[cl-parts] docket court lookup failed: {exc}")

    # --- Build header part from metadata ---
    header_blocks: list[Block] = []
    case_name = re.sub(
        r"<[^>]+>", "",
        cluster.get("case_name") or item.get("caseName")
        or item.get("case_name") or "",
    ).strip()
    if case_name:
        header_blocks.append(Block(kind="center", spans=[
            Span(text=case_name, bold=True),
        ]))

    citations = cluster.get("citations") or []
    cite_parts: list[str] = []
    for c in citations:
        if isinstance(c, dict):
            vol = c.get("volume", "")
            reporter = c.get("reporter", "")
            page = c.get("page", "")
            if vol and reporter and page:
                cite_parts.append(f"{vol} {reporter} {page}")
        elif isinstance(c, str) and c.strip():
            cite_parts.append(c.strip())
    if cite_parts:
        header_blocks.append(Block(kind="center", spans=[
            Span(text=", ".join(cite_parts)),
        ]))

    # Not the judges CourtListener lists, who are often some of them only, or
    # not this case's: the opinion's own text says who they were.
    attorneys = strip_html((cluster.get("attorneys") or "").strip())
    if attorneys:
        header_blocks.append(Block(kind="para", spans=[
            Span(text="Attorneys: ", bold=True),
            Span(text=attorneys),
        ]))

    # The CAP ``headmatter`` — everything printed before the opinion
    # (headnotes, the arguments of counsel, procedural summaries) — becomes
    # its own part.  It embeds the syllabus/headnotes, so those separate
    # fields are only rendered when there is no headmatter to show.
    hm_blocks, hm_footnotes = headmatter_blocks(
        (cluster.get("headmatter") or "").strip()
    )
    if not hm_blocks:
        for field_name, label in [("syllabus", "Syllabus"),
                                  ("headnotes", "Headnotes")]:
            val = (cluster.get(field_name) or "").strip()
            if val:
                parsed, _fn = parse_cl_html(val)  # these carry no footnotes
                if parsed:
                    header_blocks.append(Block(kind="heading", spans=[
                        Span(text=label, bold=True),
                    ]))
                    header_blocks.extend(parsed)

    parts: list[OpinionPart] = []
    if header_blocks:
        parts.append(OpinionPart(label="Header", kind="header", blocks=header_blocks))
    hm_part: "Optional[OpinionPart]" = None
    if hm_blocks:
        hm_part = OpinionPart(label="Headmatter (headnotes & arguments)",
                              kind="header", blocks=hm_blocks,
                              footnotes=hm_footnotes)
        parts.append(hm_part)
        header_blocks = header_blocks + hm_blocks

    # --- Sub-opinions ---
    # When CourtListener carries a star-paginated "combined" opinion — the whole
    # case as one nicely-formatted document, the way Google Scholar serves it —
    # show only that, parsed through the Scholar pipeline so reporter page
    # numbers and pin cites work and the opinion splits into its parts.  This
    # avoids rendering the same text twice (the separate sub-opinions and then
    # the combined version) and reads like a Scholar opinion.
    combined = (opinions[0] if _bare_court_print(opinions)
                else pick_combined_opinion(opinions))
    if combined is not None:
        html_text = (
            combined.get("html_with_citations") or combined.get("html") or ""
        )
        cblocks = []
        cfootnotes = []
        printed = ([] if "star-pagination" in html_text else
                   court_print.read(combined.get("plain_text") or ""))
        if printed and combined_parts_cover_typed(opinions, printed):
            # The Court's own file, read page by page.
            printed = parts + printed
            body = [b for p in printed for b in p.blocks]
            for part in printed:
                for block in (*part.blocks, *part.footnotes):
                    finish_block_text(block)
            return printed, body, blocks_to_text(body), cluster
        try:
            if html_text:
                cblocks = parse_opinion_blocks(html_text)
            else:
                # New here: CourtListener has not made its page of it yet.
                cblocks, cfootnotes = _plain_blocks(
                    combined.get("plain_text") or "")
            # ``<pre class="inline">`` CourtListener records are one or two
            # enormous DOM blocks to the Scholar parser.  The CL parser knows
            # that blank lines inside those pre chunks are real paragraphs,
            # which restores the bylines needed by Prado, Duncan, and similar
            # modern slip opinions.
            # A text in many pre chunks, a citation link set between each two
            # (164 F.4th 529, the Sixth Circuit's order denying rehearing en
            # banc), splits at every link — ", 735–36 (1977). I respect …" —
            # into hundreds of fragments with no paragraph a byline could open:
            # its paragraphs are the CL parser's too.
            # However short it is: an unpublished order of a page or two is
            # cut up no less.
            pre_chunks = html_text.count('<pre class="inline">') > 1
            if pre_chunks or len(cblocks) <= 2 and len(html_text) > 4000:
                alt_blocks, cfootnotes = parse_cl_html(
                    html_text, fn_prefix="combined_"
                )
                if len(alt_blocks) > len(cblocks) or (pre_chunks
                                                      and alt_blocks):
                    cblocks = alt_blocks
                if ((not pre_chunks or len(cblocks) <= 2)
                        and len(html_text) > 4000
                        and (combined.get("plain_text") or "").strip()):
                    # Some lawbox records expose their real paragraph breaks
                    # only in ``plain_text``; both HTML parsers see a pair of
                    # giant centered/pre blocks.  Recover those paragraphs so
                    # authorship headings remain classifiable.
                    plain = (combined.get("plain_text") or "").strip()
                    paras = [p for p in re.split(r"\n\s*\n", plain) if p.strip()]
                    if len(paras) <= 2:
                        # Lawbox plain text commonly uses one physical line
                        # per paragraph and no blank separators.
                        paras = plain.splitlines()
                    plain_blocks = [
                        Block(kind="para", spans=[Span(text=para.strip())])
                        for para in paras
                        if para.strip()
                    ]
                    for block in plain_blocks:
                        finish_block_text(block)
                    if len(plain_blocks) > len(cblocks):
                        cblocks = plain_blocks
            cparts = segment_blocks(cblocks)
            if cfootnotes and cparts:
                cparts[-1].footnotes.extend(cfootnotes)
            link_footnotes_by_marker(cparts)  # make [N] footnotes clickable
        except Exception as exc:
            print(f"[cl-parts] combined-opinion parse failed: {exc}")
            cparts = []
        if cparts and combined_parts_cover_typed(opinions, cparts):
            # The combined text is the whole printed case *from the opinion
            # on*; the CAP headmatter (headnotes, arguments of counsel) still
            # belongs before the opinion — after the caption header when the
            # combined text carries one.
            if hm_part is not None:
                at = 1 if cparts and cparts[0].kind == "header" else 0
                cparts = cparts[:at] + [hm_part] + cparts[at:]
            body = [b for p in cparts for b in p.blocks]
            try:
                plain = blocks_to_text(body)
            except Exception as exc:
                print(f"[case text] reading the text: {exc}")
                plain = ""
            return cparts, body, plain, cluster
        if cblocks:
            # Even when the combined body is incomplete, its printed header
            # can contain an official reporter omitted from CourtListener's
            # cluster metadata.  Fuse only short centered/heading fields into
            # the metadata header; keep the typed sub-opinions as the body.
            seen_header = {
                re.sub(r"\s+", " ", b.text()).strip().lower()
                for b in header_blocks
            }
            for b in cblocks[:12]:
                text = re.sub(r"\s+", " ", b.text()).strip()
                key = text.lower()
                if (b.kind in ("center", "heading") and 0 < len(text) <= 300
                        and key not in seen_header):
                    header_blocks.append(b)
                    if parts and parts[0].kind == "header":
                        parts[0].blocks.append(b)
                    seen_header.add(key)

    all_blocks: list[Block] = list(header_blocks)

    for idx, op in enumerate(opinions):
        type_code = op.get("type") or ""
        if "combined" in type_code:
            # A combined record was already considered above.  If it failed
            # the completeness check, the typed sub-opinions are the fallback;
            # appending the same combined body here would duplicate the case.
            continue
        label = OPINION_TYPE_LABELS.get(type_code, type_code or "Opinion")
        kind = CL_TYPE_KIND.get(type_code, "majority")

        # Add author info to label
        author = (op.get("author_str") or "").strip()
        # "Jackson, Whom, Sotomayor": the writer, then those who joined.
        author = re.split(r",? whom\b", author, flags=re.IGNORECASE)[0]
        if op.get("per_curiam") and not author:
            author = "Per Curiam"
        if author:
            label = f"{label} ({author})"

        html_text = (
            op.get("html_with_citations")
            or op.get("html")
            or ""
        )
        op_footnotes: list[Block] = []
        if html_text:
            # Namespace footnote ids per opinion so a case's several opinions
            # (each numbering from 1) don't collide in the viewer.
            op_blocks, op_footnotes = parse_cl_html(html_text, fn_prefix=f"op{idx}_")
        else:
            op_blocks, op_footnotes = _plain_blocks(
                (op.get("plain_text") or "").strip("\n"))

        # CourtListener types a writing that concurs in part "Concurrence in
        # Part" whether or not it dissents in part too; its byline says
        # which ("concurring in part and dissenting in part"), and one that
        # dissents is a dissent on the parts rail, as Scholar's text has it.
        if type_code == "035concurrenceinpart" and op_blocks and re.search(
                r"\bdissent", " ".join(b.text() for b in op_blocks[:2])[:400],
                re.IGNORECASE):
            kind = "dissent"
            label = label.replace("Concurrence in Part",
                                  "Concurrence in Part & Dissent in Part", 1)

        if op_blocks:
            parts.append(OpinionPart(label=label, kind=kind, blocks=op_blocks,
                                     footnotes=op_footnotes))
            all_blocks.extend(op_blocks)

    # A separate writing a source left inside another opinion gets a part of
    # its own (see case_law_parse.split_embedded_writings) — its blocks, as
    # the split leaves them, the case's too.
    split = split_embedded_writings(rejoin_narrated_writings(parts))
    if len(split) != len(parts):
        parts = split
        all_blocks = list(header_blocks) + [
            b for p in parts if p.kind != "header" for b in p.blocks]

    try:
        plain_text = blocks_to_text(all_blocks)
    except Exception as exc:
        print(f"[case text] reading the text: {exc}")
        plain_text = ""

    return parts, all_blocks, plain_text, cluster


def assemble_case_text(client, item: dict) -> str:
    """
    Build a plain-text representation of a case from CourtListener.

    Layout:
      Case name
      Citations
      (blank line)
      Attorneys: …     ← only if the cluster has data
      Syllabus: …      ← only if the cluster has data
      Headnotes: …     ← only if the cluster has data
      (blank line)
      --- Opinion type ---
      <opinion text>
      … repeated for each sub-opinion, sorted by ordering_key …
    """
    lines: list[str] = []

    cluster_id = item.get("cluster_id") or item.get("id")
    print(f"[text] fetching cluster {cluster_id}")
    cluster, opinions = _case_record(client, item)

    # --- Header ---
    case_name = re.sub(
        r"<[^>]+>", "",
        cluster.get("case_name") or item.get("caseName") or item.get("case_name") or "",
    ).strip()
    lines.append(case_name)

    citations = cluster.get("citations") or []
    cite_parts: list[str] = []
    for c in citations:
        if isinstance(c, dict):
            vol = c.get("volume", "")
            reporter = c.get("reporter", "")
            page = c.get("page", "")
            if vol and reporter and page:
                cite_parts.append(f"{vol} {reporter} {page}")
        elif isinstance(c, str) and c.strip():
            cite_parts.append(c.strip())
    if cite_parts:
        lines.append(", ".join(cite_parts))
    lines.append("")

    # --- Metadata sections ---
    for field, label in [
        ("attorneys", "Attorneys"),
        ("syllabus", "Syllabus"),
        ("headnotes", "Headnotes"),
    ]:
        val = (cluster.get(field) or "").strip()
        if val:
            val = strip_html(val)
        if val:
            lines.append(f"{label}: {val}")
            lines.append("")

    # --- Sub-opinions ---
    for op in opinions:
        type_code = op.get("type") or ""
        label = OPINION_TYPE_LABELS.get(type_code, type_code or "Opinion")
        lines.append(f"--- {label} ---")
        lines.append("")
        text = _html_of(op) or op.get("plain_text") or ""
        printed = court_print.read(op.get("plain_text") or "")
        if printed and "star-pagination" not in text:
            from google_scholar import blocks_to_text
            lines.extend(blocks_to_text(p.blocks) for p in printed)
        elif text:
            lines.append(strip_html(text))
        lines.append("")

    return "\n".join(lines)
