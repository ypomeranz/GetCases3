"""Opening what a citation names, wherever it was clicked or typed.

A statute, rule or regulation goes to its window, a case to its scan or its
text, an unpublished opinion to CourtListener's RECAP archive, and a decision
of the Supreme Court cited by docket number to the Court's own site.
"""

from __future__ import annotations

import json
import re
import threading
import tkinter as tk
import webbrowser

import browser_links
import case_text
import courtlistener as cl_api
import fed_cas
import open_links
import pdf_window
import slip_opinion_window
import statute_window
import web_session
from case_matching import is_the_named_case, name_match_score
from court_catalog import COURT_BLUEBOOK as _COURT_BLUEBOOK
from court_hints import scholar_header_court
from eng_rep_window import open_eng_rep
from leghist_window import open_leghist
from statute_sources import SOURCE_HOST, STATUTE_SOURCES
from typed_citations import citation_link_name


def _until_closed(status):
    """*status*, saying nothing once the window it is shown in has closed."""
    def say(text: str) -> None:
        try:
            status(text)
        except tk.TclError:
            pass
    return say


def fetch_statute_window(parent: tk.Misc, kind: str, spec: str,
                         status=lambda _s: None, *, app=None,
                         on_missing=None, on_unreachable=None) -> None:
    """Fetch a statute, regulation or federal rule section in a background
    thread and open its window over `parent` when it arrives.

    ``on_missing`` receives a message for the reader when the section can't
    be opened — "No such provision found: 42 U.S.C. § 99999." when the
    source has no such section, or what went wrong when the source itself
    failed — so a citation never ends in silence.  Left out, as by a link
    clicked in a case or a brief, the message is told as one typed into
    Spotlight is.  ``on_unreachable``, when given, takes the second kind of
    message instead: the section may well exist, and its official page may
    open where the app's own request could not."""
    mod = STATUTE_SOURCES[kind]
    host = SOURCE_HOST.get(kind, "the source")
    title, section, subs = spec.split(":", 2)
    label = mod.spec_label(spec)
    if on_missing is None:
        on_missing = getattr(app, "_notify_lookup_miss", None)

    safe_status = _until_closed(status)

    def post(fn, *args) -> None:
        try:
            parent.after(0, fn, *args)
        except tk.TclError:
            pass

    safe_status(f"Fetching {label} from {host}…")

    def run() -> None:
        try:
            doc = mod.load_section(title, section)
        except Exception as exc:
            # A LookupError is the source saying there is no such section;
            # anything else is the source (or the network) failing.
            message = (f"No such provision found: {label}."
                       if isinstance(exc, LookupError)
                       else f"Couldn't open {label}: {exc}")
            post(safe_status, message)
            if on_unreachable is not None and not isinstance(exc, LookupError):
                post(on_unreachable, message)
            elif on_missing is not None:
                post(on_missing, message)
            return

        def show() -> None:
            safe_status(f"{label} loaded.")
            statute_window.StatuteWindow(
                parent, doc, tuple(s for s in subs.split(",") if s),
                app=app,
            )

        post(show)

    threading.Thread(target=run, daemon=True).start()


def open_statute_action(parent: tk.Misc, action: tuple[str, str],
                        status=lambda _s: None, *, app=None,
                        on_missing=None, on_unreachable=None) -> None:
    """Carry out a parsed statute-lookup action: open the in-app viewer, or —
    for a state we only link out to (N.Y., Tex., other states) — open the
    official source in the browser.  ``on_missing``, ``on_unreachable``:
    see :func:`fetch_statute_window`."""
    kind, value = action
    if kind == "browse":
        webbrowser.open(value)
        status("Opened in your browser.")
        return
    if kind in ("statpdf", "frpdf"):
        pdf_window.open_statute_pdf(parent, value, status, app=app)
        return
    if kind == "leghist":
        open_leghist(parent, value, status, app=app)
        return
    extra = ({} if on_unreachable is None
             else {"on_unreachable": on_unreachable})
    fetch_statute_window(parent, kind, value, status, app=app,
                         on_missing=on_missing, **extra)


def open_authority(app, parent: tk.Misc,
                   action: tuple[str, str], status=lambda _s: None) -> bool:
    """Open what a citation's *action* names, over *parent*, unless it is a
    case in the reporters; whether it was opened."""
    kind, value = action
    if kind in STATUTE_SOURCES or kind in ("browse", "statpdf", "frpdf",
                                           "leghist"):
        open_statute_action(parent, action, status, app=app)
    elif kind == "sec":
        open_links.open_sec(parent, value, status, app=app)
    elif kind == "engrep":
        open_eng_rep(parent, value, status, app=app)
    elif kind == "recap":
        open_recap_citation(app, parent, value, status)
    elif kind == "fedcas":
        open_fedcas_citation(app, parent, value, status)
    elif kind == "scotus":
        open_scotus_citation(app, parent, value, status)
    else:
        return False
    return True


def recap_opinion_is_cited(html: str, court: str, date: str) -> bool:
    """Whether a Google Scholar opinion *html*, found by the case name of a
    docket-only citation, is the one cited: decided by *court* (a
    CourtListener id, "mdd") on *date* ("2001-06-25"), as its own header
    says.  Neither stated by the header proves nothing, and is no match."""
    try:
        from google_scholar import parse_opinion_blocks
        blocks = parse_opinion_blocks(html)
    except Exception:
        return False
    from opinion_db import decision_date_from_blocks
    header_court = scholar_header_court(blocks)
    if court and (not header_court or (
            header_court != court
            and _COURT_BLUEBOOK.get(court, "") != header_court)):
        return False
    decided = decision_date_from_blocks(blocks)
    return bool(decided) and (not date or decided == date)


def open_recap_citation(app, parent: tk.Misc,
                        spec_json: str, status=lambda _s: None) -> None:
    """Open an unpublished opinion from CourtListener's RECAP (PACER)
    archive.  The citation may print a WL/LEXIS number with a docket ("No.
    12-6371, 2024 WL 1327972 (D.N.J. Mar. 28, 2024)"), a docket alone
    ("No. 23-1971 (4th Cir. Feb. 12, 2024)"), or a WL/LEXIS number alone —
    then the case name, court and date carry the lookup.  When RECAP hasn't
    the document (or its PDF), falls back to the ordinary citation path
    (Google Scholar — by number, or by name for a docket-only citation —
    then the CourtListener opinion text).  A citation dated by its year
    alone names no day to tell the opinion from the docket's other filings
    by, so only its docket is looked for."""
    try:
        spec = json.loads(spec_json)
    except Exception:
        status("Couldn't read that citation.")
        return
    cite = spec.get("cite") or ""
    docket = spec.get("docket") or ""
    # A name read off a scan can carry its line-break marks ("Brax￾ton")
    # and a comma for a space ("United,States").
    name = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f￾­]", "",
                  spec.get("name") or "")
    name = re.sub(r"\bUnited,\s*States\b", "United States", name).strip()
    label = cite or (f"No. {docket}" if docket else name) or "unpublished opinion"
    title = f"{name} — {label}" if name and name != label else (name or label)

    safe_status = _until_closed(status)
    safe_status(f"Looking up {label} on RECAP…")
    # Resolve these on the calling (main) thread — they touch tk variables.
    client = app._get_client() if app._token_var.get().strip() else None
    fetcher = app.scholar_fetcher()

    def run() -> None:
        info = None
        try:
            if spec.get("date"):
                info = cl_api.find_recap_document(
                    docket, spec.get("court"), spec["date"],
                    session=(client._session if client is not None
                             else None),
                    case_name=name or None,
                )
        except Exception as exc:
            print(f"[recap] lookup failed for {label!r}: {exc}")
        if info and info.get("pdf_url"):
            def open_pdf(url=info["pdf_url"], t=title):
                pdf_window.PdfWindow(parent, url, t, safe_status, app=app,
                                     is_case=True)
            app._post_root(open_pdf)
            app._post_root(lambda: safe_status(
                f"Opened {label} from RECAP "
                f"({info.get('description') or 'document'})."))
            return
        # RECAP doesn't have the PDF — fall back to the regular citation
        # path; failing that, at least point the browser at the docket.
        safe_status(f"RECAP hasn't {label} — trying Google Scholar…"
                    if spec.get("date") else
                    f"Trying Google Scholar for {label}…")
        ok = False
        if cite and (fetcher is not None or client is not None):
            try:
                ok = app._try_open_citation(name, cite, "", fetcher, client,
                                            prefetch_pdf=False,
                                            view_parent=parent,
                                            year=(spec.get("date")
                                                  or spec.get("year")
                                                  or "")[:4])
            except Exception as exc:
                print(f"[recap] scholar fallback failed for {label!r}: {exc}")
        elif name and fetcher is not None:
            # A docket-only citation has no WL/LEXIS number for Scholar to
            # resolve — search it by case name, scoped to the opinion year.
            result = None
            try:
                result = fetcher.fetch_by_name(
                    name, (spec.get("date") or "")[:4] or None)
            except Exception as exc:
                print(f"[recap] scholar name lookup failed for {label!r}: {exc}")
            # A name and a year are no proof: "United States v. Braxton,
            # 2001" brought up an opinion in another case altogether.  The
            # court and day the citation gives must be the opinion's own.
            if result and not recap_opinion_is_cited(
                    result[1], spec.get("court") or "",
                    spec.get("date") or ""):
                print(f"[recap] Scholar's {name!r} is another court's or "
                      f"another day's opinion")
                result = None
            if result:
                def open_scholar(u=result[0], h=result[1]) -> None:
                    try:
                        app.open_text_reader(parent, u, h, item=None,
                                             prefetch_pdf=False)
                    except tk.TclError:
                        pass
                app._post_root(open_scholar)
                ok = True
        if ok:
            app._post_root(lambda: safe_status(f"Opened {label}."))
            return
        if info and info.get("web_url"):
            webbrowser.open(info["web_url"])
            app._post_root(lambda: safe_status(
                f"{label}: PDF not in RECAP — opened the docket in your "
                "browser."))
            return
        # Nothing filed that day is in RECAP — an order from before the
        # courts filed electronically, say — but the docket may be: the
        # case, at least, is something to show for the click.
        found = None
        if docket:
            try:
                found = cl_api.find_recap_docket(
                    docket, spec.get("court"), name or None,
                    session=(client._session if client is not None else None))
            except Exception as exc:
                print(f"[recap] docket lookup failed for {label!r}: {exc}")
        if found and found.get("web_url"):
            webbrowser.open(found["web_url"])
            several = found.get("count", 1) > 1
            filed = found.get("case_name") or ""
            note = (f"{label}: the opinion isn't in RECAP — opened "
                    + (f"CourtListener's {found['count']} dockets under "
                       f"{found['docket_number']}" if several
                       else f"its docket ({found['docket_number']})")
                    + " in your browser"
                    + (f", filed as {filed}." if filed and name
                       and not is_the_named_case(name, filed) else "."))
            app._post_root(lambda: safe_status(note))
            return
        # Said where it can be seen: the status line alone made a click that
        # found nothing look like one that did nothing.
        miss = (f"Couldn't find {name + ', ' if name else ''}{label}: it "
                "isn't in RECAP" + (", nor is its docket" if docket else "")
                + ", and no other copy of it turned up.")
        app._post_root(lambda: safe_status(f"Not found: {label}"))
        app._post_root(app._notify_lookup_miss, miss, parent)

    threading.Thread(target=run, daemon=True).start()


def open_fedcas_citation(app, parent: tk.Misc,
                         spec_json: str, status=lambda _s: None) -> None:
    """Open a Federal Cases citation given by case number ("Cole v. The
    Atlantic, Case No. 2,976").  No public index maps the numbers to
    reporter pages, so the case is found live on CourtListener
    (:func:`courtlistener.find_fedcas_case`): searched by the printed case
    name — forgivingly, the sources being OCR — with the winner confirmed
    by the number at the head of its headnotes or, failing that, by the
    F. Cas. volume the number's alphabetical position dictates.  When
    CourtListener doesn't hold the case at all, falls back to a Google
    Scholar name search before giving up."""
    try:
        spec = json.loads(spec_json)
    except Exception:
        status("Couldn't read that citation.")
        return
    no = str(spec.get("no") or "")
    name = spec.get("name") or ""
    pretty = fed_cas.pretty_number(no)
    label = (f"{name}, Case No. {pretty}" if name else f"Case No. {pretty}")

    safe_status = _until_closed(status)
    safe_status(f"Looking up {label} on CourtListener…")
    # Resolve these on the calling (main) thread — they touch tk variables.
    client = app._get_client() if app._token_var.get().strip() else None
    fetcher = app.scholar_fetcher()

    def run() -> None:
        item = None
        try:
            item = cl_api.find_fedcas_case(
                no, name or None,
                session=(client._session if client is not None else None),
            )
        except Exception as exc:
            print(f"[fedcas] lookup failed for {label!r}: {exc}")
        if item and client is not None:
            try:
                parts, blocks, plain, _cluster = case_text.assemble_case_parts(
                    client, item)
            except Exception as exc:
                print(f"[fedcas] assemble failed for {label!r}: {exc}")
                parts, plain = [], ""
            if parts or plain:
                how = ("confirmed by its headnote number"
                       if item.get("matched_by") == "headnote"
                       else "matched by name and F. Cas. volume")
                cite = "; ".join(item.get("citation") or [])

                def open_cl(it=item) -> None:
                    try:
                        app.open_text_reader(
                            parent, "", "", item=it, cl_text=plain,
                            cl_parts=parts, cl_blocks=blocks,
                        )
                    except tk.TclError:
                        pass

                app._post_root(open_cl)
                app._post_root(lambda: safe_status(
                    f"Opened {label}" + (f" — {cite}" if cite else "")
                    + f" ({how})."))
                return
        # CourtListener doesn't hold the case (or no API token): try a
        # Google Scholar search by the printed name, era-scoped.
        if name and fetcher is not None:
            result = None
            try:
                result = fetcher.fetch_by_name(name, None)
            except Exception as exc:
                print(f"[fedcas] scholar name lookup failed for {label!r}: {exc}")
            if result:
                def open_scholar(u=result[0], h=result[1]) -> None:
                    try:
                        app.open_text_reader(parent, u, h, item=None,
                                             prefetch_pdf=False)
                    except tk.TclError:
                        pass
                app._post_root(open_scholar)
                app._post_root(lambda: safe_status(
                    f"CourtListener hasn't {label} — opened a Google "
                    "Scholar name match (verify it yourself)."))
                return
        app._post_root(lambda: safe_status(f"Not found: {label}"))

    threading.Thread(target=run, daemon=True).start()


def open_scotus_citation(app, parent: tk.Misc,
                         spec_json: str, status=lambda _s: None) -> None:
    """Open a Supreme Court decision cited by docket number — "Trump v.
    California, No. 26A139, slip op. at 4 (U.S. Aug. 24, 2026)".  The Court's
    own slip opinion comes first, found in its opinion archive by the docket
    and the decision date (:func:`scotus_recent.find_slip_opinion`) and shown
    in the viewer every Supreme Court opinion opens in
    (CourtListenerGUI.open_supreme_court_pdf).  An order on an application is
    filed on the docket rather than in that archive, so failing it the case's
    docket page on supremecourt.gov — which lists every order and opinion in
    the case — opens in the browser."""
    try:
        spec = json.loads(spec_json)
    except Exception:
        status("Couldn't read that citation.")
        return
    docket = spec.get("docket") or ""
    name = spec.get("name") or ""
    label = f"{name}, No. {docket}" if name else f"No. {docket}"

    safe_status = _until_closed(status)
    safe_status(f"Looking up {label} at the Supreme Court…")

    def run() -> None:
        match = None
        try:
            import scotus_recent
            match = scotus_recent.find_slip_opinion(
                name=name, docket=docket, date_filed=spec.get("date") or "",
                session=web_session.anon_session, name_scorer=name_match_score,
            )
        except Exception as exc:
            print(f"[scotus] slip-opinion lookup failed for {label!r}: {exc}")
        if match is not None and match.opinion_url:
            def open_slip(found=match, title=match.name or name or label
                          ) -> None:
                try:
                    if hasattr(app, "open_supreme_court_pdf"):
                        app.open_supreme_court_pdf(
                            parent, found.opinion_url, title,
                            citation=found.citation,
                            docket=found.docket or docket,
                            decided=found.date or spec.get("date") or "",
                            status=safe_status)
                    else:
                        slip_opinion_window.SlipOpinionWindow(
                            parent, found.opinion_url, title, safe_status,
                            app=app)
                except tk.TclError:
                    pass

            app._post_root(open_slip)
            return
        url = browser_links.scotus_docket_url(spec_json)
        if url:
            webbrowser.open(url)
            app._post_root(lambda: safe_status(
                f"{label}: no slip opinion in the Court's archive — opened "
                "its docket in your browser."))
        else:
            app._post_root(lambda: safe_status(f"Not found: {label}"))

    threading.Thread(target=run, daemon=True).start()


def follow_citation(app, parent: tk.Misc,
                    action: tuple[str, str],
                    status=lambda _s: None,
                    prefetch_pdf: bool = True,
                    snippet: str = "") -> None:
    """Open whatever a highlighted brief citation points at, reusing the exact
    paths the rest of the app uses — so briefs behave like the opinion reader
    and the Quick Look Up dialog rather than a parallel implementation:

      * statutes / rules / regulations / Constitution → ``open_statute_action``
        (in-app viewer, or a browser link-out for link-only states),
      * cases → ``CourtListenerGUI._try_open_citation`` (Google Scholar by
        citation with a name retry, the static.case.law shortcut for Federal
        Appendix scans, then the CourtListener text), with the pincite jump.
    """
    kind, value = action
    if open_authority(app, parent, action, status):
        return
    if kind != "cite":
        status("Don't know how to open that citation.")
        return

    # A citation is followed to the *report*: the same lookup a citation
    # clicked inside a scan gets, so a case reached from the text side lands
    # where one reached from the pages would.  Falls through to the ordinary
    # path below when no scan exists anywhere.
    opener = getattr(app, "open_cited_case_pdf", None)
    if opener is not None and not getattr(app, "_following_as_text", False):
        def as_text() -> None:
            app._following_as_text = True
            try:
                follow_citation(app, parent, action, status,
                                prefetch_pdf, snippet)
            finally:
                app._following_as_text = False

        try:
            if opener(parent, action, snippet, status, fallback=as_text):
                return
        except Exception as exc:
            print(f"[reporter] following {value!r} to its scan failed: {exc}")

    cite, _, pin = value.partition("@")
    name = citation_link_name(snippet, cite)
    # A case whose scan could not be found: its load waits on the text this
    # finds (see LoadWatch.to_text), and hears how the lookup ends.
    watch = None
    claim = getattr(app, "claim_text_load", None)
    if claim is not None and getattr(app, "_following_as_text", False):
        watch = claim(parent, cite.strip())
    fetcher = app.scholar_fetcher()
    client = app._get_client() if app._token_var.get().strip() else None
    if fetcher is None and client is None:
        status("Neither Google Scholar nor CourtListener is available.")
        if watch is not None:
            app.end_text_load(
                watch, "Neither Google Scholar nor CourtListener is available.")
        return

    safe_status = _until_closed(status)
    safe_status(f"Opening {cite}…")

    def ended(ok: bool) -> None:
        safe_status(f"Opened {cite}." if ok else f"Not found: {cite}")
        if watch is not None:
            app.end_text_load(watch, "" if ok else
                              "Neither its scan nor its text could be "
                              "found.")
        elif not ok:
            # No load to tell (see LoadWatch.fail): tell the reader.
            label = f"{name}, {cite}" if name else cite
            app._notify_lookup_miss(f"No case found for {label}.", parent)

    def run() -> None:
        ok = app._try_open_citation(name, cite, pin, fetcher, client,
                                    prefetch_pdf=prefetch_pdf,
                                    view_parent=parent)
        try:
            parent.after(0, lambda: ended(ok))
        except (tk.TclError, RuntimeError):
            if watch is not None:
                app._post_root(lambda: ended(ok))

    threading.Thread(target=run, daemon=True).start()
