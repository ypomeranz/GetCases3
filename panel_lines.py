"""What the side panel says, as the lines it writes.

Each function turns what a source answered into a list of ``(style, text)``
and, for a link, ``(style, text, target)``; the Justices on one side of a vote
are ``("faces", text, justices, side)`` (see ``SidePanel.write``).
"""

from __future__ import annotations

import re
from typing import Callable

from bylines import fix_name_case
from case_records import gather_all_citations
from case_search import cl_item_for_citation
from court_catalog import COURT_BLUEBOOK


def oyez_lines(case) -> list[tuple]:
    """An ``oyez.OyezCase``: name + citation, a plain-English summary, the
    majority-vs-dissent line-up (or, when Oyez has no per-justice vote, the
    opinion authors), and links to the oral-argument recording(s) and the
    full Oyez page."""
    lines: list[tuple] = []
    if case.name:
        lines.append(("title", case.name))
    if case.citation:
        lines.append(("lbl", case.citation))
    if case.court:
        lines.append(("lbl", case.court))

    about = case.description or case.question
    if about:
        lines.append(("h", "What it's about"))
        lines.append(("", about))
    if case.question and case.question != about:
        lines.append(("h", "Question presented"))
        lines.append(("", case.question))
    # Oyez's "Conclusion" answers the question presented (how the Court
    # resolved it, with the reasoning) — show it directly under the QP.
    if case.conclusion:
        lines.append(("h", "Answer"))
        lines.append(("", case.conclusion))

    if case.has_votes:
        decs = case.voted_decisions
        multi = len(decs) > 1
        for dec in decs:
            # A fractured case decided several questions with different
            # majorities; name each holding so the line-up isn't ambiguous.
            if multi and dec.description:
                lines.append(("h", "Holding"))
                lines.append(("", dec.description))
            head = "Decision"
            if dec.vote_line:
                head += f": {dec.vote_line}"
            if dec.decision_type:
                head += f" ({dec.decision_type})"
            lines.append(("h", head))
            if dec.winning_party:
                lines.append(("", f"In favor of {dec.winning_party}"))
            maj, dis, oth = dec.majority, dec.dissent, dec.other
            if maj:
                lines.append(("h", f"Majority ({len(maj)})"))
                lines.append(("faces", ", ".join(j.label for j in maj),
                              maj, "majority"))
            if dis:
                lines.append(("h", f"Dissent ({len(dis)})"))
                lines.append(("faces", ", ".join(j.label for j in dis),
                              dis, "dissent"))
            if oth:
                lines.append(("h", "Did not participate"))
                lines.append(("faces", ", ".join(j.last for j in oth),
                              oth, "separate"))
    elif case.opinions:
        # No per-justice vote recorded — show who *wrote* each opinion.
        for kind, label in (("majority", "Majority opinion"),
                            ("concurrence", "Concurrences"),
                            ("dissent", "Dissents")):
            ops = case.opinions_of(kind)
            if ops:
                lines.append(("h", label))
                lines.append(("", ", ".join(o.last for o in ops)))
        lines.append(("lbl", "Opinion authors only — Oyez records no "
                             "per-justice vote for this case."))

    if case.oral_arguments:
        lines.append(("h", "Oral argument"))
        for oa in case.oral_arguments:
            lines.append(("", oa.title, oa.url))

    # The Oyez page carries the rest — full facts, the audio player with
    # synchronized transcript, advocate info.  (No
    # Justia "read the opinion" link: the app is already showing the
    # opinion text, and Oyez's Justia URL is malformed for cases whose
    # U.S. Reports page isn't assigned yet.)
    if case.web_url:
        lines.append(("", ""))
        lines.append(("", "View full details on Oyez →", case.web_url))
    return lines


def courtlistener_lines(client, cite: str, name: str) -> list[tuple]:
    """CourtListener's record for the cited case, for when Oyez has
    nothing: parties, deciding court, decision date,
    every parallel citation, precedential status and the panel, plus a link
    to the opinion on CourtListener.  Returns [] when the citation resolves
    to no cluster."""
    item = cl_item_for_citation(client, cite, name=name)
    if not item:
        return []
    cluster_id = item.get("cluster_id") or item.get("id")
    cluster: dict = {}
    if cluster_id:
        try:
            cluster = client.get_cluster(
                int(cluster_id),
                fields="case_name,case_name_full,date_filed,citations,"
                       "judges,precedential_status,absolute_url,"
                       "nature_of_suit",
            ) or {}
        except Exception as exc:
            print(f"[details] cluster fetch failed: {exc}")

    case_name = re.sub(r"<[^>]+>", "", str(
        cluster.get("case_name_full") or cluster.get("case_name")
        or item.get("caseName") or name or "")).strip()
    lines: list[tuple] = []
    if case_name:
        lines.append(("title", case_name))

    court_label = COURT_BLUEBOOK.get(
        str(item.get("court_id") or "").strip().lower(), "")
    if court_label:
        lines.append(("lbl", court_label))

    date = str(cluster.get("date_filed") or item.get("dateFiled")
               or "")[:10]
    if date:
        lines.append(("h", "Decided"))
        lines.append(("", date))

    cites = gather_all_citations(client, item)
    if cites:
        lines.append(("h", "Citations"))
        lines.append(("", "; ".join(cites)))

    status = str(cluster.get("precedential_status") or "").strip()
    if status:
        lines.append(("h", "Status"))
        lines.append(("", status))

    judges = re.sub(r"<[^>]+>", "", str(cluster.get("judges") or "")).strip()
    if judges:
        lines.append(("h", "Panel"))
        lines.append(("", judges))

    nature = str(cluster.get("nature_of_suit") or "").strip()
    if nature:
        lines.append(("h", "Nature of suit"))
        lines.append(("", nature))

    rel = str(cluster.get("absolute_url") or "").strip()
    if rel:
        url = rel if rel.startswith("http") \
            else "https://www.courtlistener.com" + rel
        lines.append(("", ""))
        lines.append(("", "View on CourtListener →", url))
    return lines


def authorship_lines(parts: list) -> list[tuple]:
    """Who wrote and joined what, gleaned from the opinion's own text: the
    syllabus "delivered the opinion … joined" paragraph plus each separate
    opinion's header line."""
    def clean(raw: str) -> str:
        t = re.sub(r"\s+", " ", raw).strip()
        return re.sub(r"^(?:\*\d+\s+)+", "", t)  # leading page markers

    lines: list[tuple] = []
    header = next((p for p in parts if p.kind == "header"), None)
    if header is not None:
        for b in header.blocks:
            t = clean(b.text())
            if len(t) < 900 and re.search(
                r"delivered the opinion|announced the judgment"
                r"|filed (?:a|an) (?:concurring|dissenting)"
                r"|join(?:ed|ing)\b",
                t, re.IGNORECASE,
            ):
                if not lines:
                    lines.append(("h", "Line-up"))
                lines.append(("", fix_name_case(t)))
    for part in parts:
        if part.kind == "header":
            continue
        if part.kind == "majority":
            lines.append(("h", part.label or "Opinion"))
            for b in part.blocks[:3]:
                t = clean(b.text())
                if len(t) <= 200 and re.search(
                    r"delivered the opinion|announced the judgment",
                    t, re.IGNORECASE,
                ):
                    lines.append(("", fix_name_case(t)))
                    break
        else:
            lines.append(("h", "Dissent" if part.kind == "dissent"
                          else "Concurrence" if part.kind != "separate"
                          else "Statement" if re.search(
                              r"^Statement\b|\brespecting\b",
                              part.label or "", re.IGNORECASE)
                          else "Separate opinion"))
            lines.append(("", fix_name_case(clean(part.label))))
    return lines


def recent_lines(decisions: list, merits: list, orders: list,
                 open_opinion: Callable) -> list[tuple]:
    """The Court's latest opinions, in two parts.

    First the Court's latest merits opinions: *decisions*, the Recent
    Decisions panel of its homepage (name, date and docket, the holding
    in plain English); or, when that panel is empty — between Terms, and
    on days it has been cleared — *merits*, the latest entries of the
    Term's "Opinions of the Court" (``scotus_recent.TermOpinion``), with
    the opinion's author and the holding the Court puts on its link.
    Then *orders*: the latest orders that drew separate writings
    (``scotus_recent.OrderOpinion``), each once, naming who wrote.  A
    linked entry is opened by ``open_opinion(url, name, citation=…,
    docket=…, decided=…, writing=…)``."""
    import scotus_recent

    def opener(url: str, name: str, *, citation: str = "",
               writing: str = "merits", **found):
        return lambda: open_opinion(url, name, citation=citation,
                                    writing=writing, **found)

    lines: list[tuple] = [
        ("lbl", "The Court's latest opinions, from supremecourt.gov."),
    ]
    if decisions:
        lines.append(("title", "Recent decisions"))
    for d in decisions:
        lines.append(("h", d.name))
        sub = " · ".join(p for p in (
            d.date, f"No. {d.docket}" if d.docket else "") if p)
        if sub:
            lines.append(("lbl", sub))
        if d.description:
            lines.append(("", d.description))
        lines.append((
            "", "Open the slip opinion",
            opener(d.opinion_url, d.name, docket=d.docket,
                   decided=scotus_recent.iso_date(d.date)),
        ))
    # The Term's opinions of the Court: the list itself when the homepage
    # has none, else carrying on past the homepage's few.
    if merits:
        lines.append(("title", "Earlier opinions of the Court"
                      if decisions else "Opinions of the Court"))
    for m in merits:
        lines.append(("h", m.name))
        sub = " · ".join(p for p in (
            scotus_recent.display_date(m.date),
            f"No. {m.docket}" if m.docket else "",
            scotus_recent.author_label(m.author),
        ) if p)
        lines.append(("lbl", sub))
        if m.description:
            lines.append(("", m.description))
        if m.opinion_url:
            lines.append((
                "", "Open the opinion",
                opener(m.opinion_url, m.name,
                       citation=m.citation, docket=m.docket,
                       decided=m.date),
            ))
            continue
        # Listed before the Court has linked its PDF: the docket is
        # where it will appear.
        try:
            import scotus_docket
            docket_url = scotus_docket.official_docket_url(m.docket)
        except Exception:
            docket_url = ""
        if docket_url:
            lines.append(("", "Opinion not yet posted — the docket",
                          docket_url))
        else:
            lines.append(("lbl", "Opinion not yet posted"))
    if not (decisions or merits):
        lines.append(("lbl", "No recent decisions were found on "
                             "supremecourt.gov."))
    if orders:
        lines.append(("title", "Opinions relating to orders"))
    for o in orders:
        lines.append(("h", o.name))
        lines.append(("lbl", " · ".join(p for p in (
            scotus_recent.display_date(o.date),
            f"No. {o.docket}" if o.docket else "",
        ) if p)))
        writers = "; ".join(
            scotus_recent.author_label(a) for a in o.authors)
        if writers:
            lines.append(("", f"Separate opinions: {writers}"))
        if o.opinion_url:
            lines.append((
                "", "Open the opinions",
                opener(o.opinion_url, o.name,
                       citation=o.citation, docket=o.docket,
                       decided=o.date, writing="order"),
            ))
    return lines


def docket_lines(result) -> list[tuple]:
    """Render a ``scotus_docket.CaseDocket`` in brief-stage order."""
    lines: list[tuple] = [
        ("lbl", "Selected filings only. Colors match Supreme Court booklet "
                "covers."),
    ]
    documents = list(result.documents or [])
    for stage, heading in (
        ("cert", "Cert stage"),
        ("merits", "Merits stage"),
    ):
        stage_documents = [
            document for document in documents
            if document.stage == stage
        ]
        if not stage_documents:
            continue
        lines.append(("h", heading))
        for document in stage_documents:
            lines.append((
                f"docket_{document.cover}",
                document.label,
                document.url,
            ))
            sub = " \u00b7 ".join(
                value for value in (
                    document.date,
                    (
                        f"No. {document.docket}"
                        if len(result.dockets) > 1 and document.docket
                        else ""
                    ),
                )
                if value
            )
            if sub:
                lines.append(("lbl", sub))

    if not documents:
        lines.append((
            "lbl",
            "No cert-stage or merits-stage brief files were found "
            "in the online dockets.",
        ))

    source_links: list[tuple[str, str]] = []
    for docket, url in zip(result.dockets, result.official_urls):
        if url:
            source_links.append((
                f"Full Supreme Court docket \u00b7 No. {docket}", url,
            ))
    if result.scotusblog_url:
        source_links.append(("SCOTUSblog case file", result.scotusblog_url))
    if source_links:
        lines.append(("h", "Sources"))
        for label, url in source_links:
            lines.append(("", label, url))

    try:
        import scotus_docket
        lines.append((
            "",
            "Official cover-color chart",
            scotus_docket.BOOKLET_COLOR_CHART_URL,
        ))
    except Exception:
        pass
    return lines


def recap_lines(found: dict) -> list[tuple]:
    """A RECAP docket (courtlistener.find_recap_docket, with its newest
    filings): the case, its court and number, what the docket says of
    it, the newest filings — each a link to its PDF where the archive
    holds one, else to its page — and the whole docket on
    CourtListener."""
    lines: list[tuple] = []
    if found.get("case_name"):
        lines.append(("title", found["case_name"]))
    court = COURT_BLUEBOOK.get(str(found.get("court_id") or ""), "")
    number = str(found.get("docket_number") or "")
    sub = " · ".join(p for p in (court, f"No. {number}" if number
                                  else "") if p)
    if sub:
        lines.append(("lbl", sub))
    web = found.get("web_url") or ""
    if int(found.get("count") or 1) > 1:
        lines.append(("", f"{found['count']} dockets are filed under "
                          f"this number; CourtListener lists them all.",
                      web) if web else
                     ("", f"{found['count']} dockets are filed under "
                          "this number."))
        return lines
    filed = found.get("date_filed") or ""
    ended = found.get("date_terminated") or ""
    for heading, value in (
            ("Filed", filed + (f" · terminated {ended}" if ended
                               else "")),
            ("Judge", found.get("assigned_to") or ""),
            ("Nature of suit", found.get("nature_of_suit") or ""),
            ("Cause", found.get("cause") or "")):
        if value:
            lines.append(("h", heading))
            lines.append(("", value))
    latest = list(found.get("latest") or [])
    if latest:
        total = int(found.get("document_count") or len(latest))
        lines.append(("h", "Newest filings in the archive"
                      + (f" (of {total:,})" if total > len(latest)
                         else "")))
        for doc in latest:
            # A court of appeals' entry is its docket text, tagged with
            # the clerk's document number, the case number and the time
            # it was entered ("OPINION [1695572] filed … [15-1202]
            # [Entered: 09/29/2017 09:59 AM]"); its "entry number" is
            # CM/ECF's document id, which numbers nothing.
            text = re.sub(
                r"\s*\[(?:\d{5,}|\d{2}-\d{1,6}|Entered:[^\]]*"
                r"|Service Date:[^\]]*)\]", "",
                str(doc.get("description") or "")).strip()
            if len(text) > 160:
                text = text[:157].rsplit(" ", 1)[0] + "…"
            entry = doc.get("entry_number")
            label = " · ".join(p for p in (
                f"No. {entry}"
                if entry and len(str(entry)) < 6 else "",
                text or "Document") if p)
            target = doc.get("pdf_url") or doc.get("web_url") or ""
            lines.append(("", label, target) if target else ("", label))
            note = " · ".join(p for p in (
                doc.get("date_filed") or "",
                "" if doc.get("pdf_url") else "not in the archive") if p)
            if note:
                lines.append(("lbl", note))
    if web:
        lines.append(("h", "Sources"))
        lines.append(("", "The whole docket on CourtListener (RECAP)",
                      web))
    return lines


def related_lines(lineage, open_case: Callable) -> list[tuple]:
    """A ``case_lineage.Lineage``: each related decision a link that
    ``open_case`` opens, grouped by its relationship to this case,
    with the docket's appeal history beneath."""
    import case_lineage
    lines: list[tuple] = []
    groups: dict[str, list] = {}
    for rc in lineage.related:
        groups.setdefault(rc.relation, []).append(rc)
    for rel in case_lineage.REL_ORDER:
        rcs = groups.pop(rel, [])
        if not rcs:
            continue
        lines.append(("h", rel))
        for rc in rcs:
            lines.append(("", rc.case_name,
                          lambda rc=rc: open_case(rc)))
            sub = " · ".join(p for p in (
                rc.court_label, rc.date, rc.citation) if p)
            if rc.confidence != "confirmed":
                sub = f"{sub} · probable match" if sub \
                    else "probable match"
            if sub:
                lines.append(("lbl", sub))
    if lineage.events:
        lines.append(("h", "Docket history"))
        for date, text in lineage.events:
            lines.append(("lbl", f"{date}  {text}"))
    for note in lineage.notes:
        lines.append(("lbl", note))
    if not lines:
        lines = [("lbl", "No appeal, decision below, or later "
                         "proceeding found for this case on "
                         "CourtListener.")]
    return lines
