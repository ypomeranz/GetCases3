"""What the Android app asks of GetCases.

The screens are Kotlin; finding and reading cases and statutes is the desktop
app's own code, called here.  Every function takes and gives plain text, JSON
where there is more than one thing to say, and is called off the main thread.

A case is asked for by a *ref*, a JSON object with whatever is known of it:
``name``, ``cite``, ``cites``, ``year``, ``date``, ``court``, ``pin``,
``scholar`` (its page there), ``cluster`` (CourtListener's id), ``docket`` and
``pdf`` (the Supreme Court's own file of it).
"""

from __future__ import annotations

import hashlib
import json
import math
import os
import re
import shutil
import threading
import time
from pathlib import Path

os.environ.setdefault("GETCASES_DB_DIR", str(Path.home() / "opinions"))

import appeals_index
import app_settings
import browser_links
import case_law_files
import case_records
import citations_mark       # written at each build by tools/gather_python.py
import courtlistener as cl_api
import eng_rep
import federal_register
import kept_files
import leghist_fetch
import legislative_history
import opinion_db
import oyez
import passages
import pdf_fetch
import recent_scotus
import saved_cases
import scan_finder
import scan_names
import scotus_docket
import scotus_index
import scotus_recent
import search_ranking
import old_books
import sec_decisions
import source_texts
import states_index
import us_reports_pdf
import web_session
from bluebook_names import abbreviate_case_name
from bluebook_parentheticals import join_parentheticals
from bylines import PART_KIND_NAMES, part_author
from case_matching import (
    NAME_MATCH_MIN,
    case_signature,
    match_tier,
    name_match_score,
    same_case,
)
from case_search import (
    cl_name_search_batches,
    cl_rows_as_they_come,
    item_from_cluster,
)
from case_suggestions import CaseSuggestions
from citations import docket_numbers_in, typed_cite
from cite_forms import (
    bluebook_display_name,
    citation_search_variants,
    cite_start_page,
    decision_date_paren,
    docket_cite,
    normalized_us_cite,
    pick_citation,
    west_cite,
)
from court_hints import (
    SCOTUS_COURT_ID,
    scholar_source_to_court_id,
    scholar_source_year,
    spotlight_court_priority,
)
from courtlistener import CourtListenerClient
from kept_answers import KeptAnswers
from load_watch import load_step, reporting_to
from mobile_citing import LOOK_AGAIN, Citing, cited_from
from mobile_oyez import record
from mobile_scholar import make_fetcher, page_state
from page_html import (
    links_put_in,
    opinion_html,
    place_in,
    star_pages,
    statute_html,
    unit_html,
)
from pdf_fetch import scan_cache_path, shared_pdf_bytes
from opinion_citation import OpinionCitation
from pdf_pages import pdf_link_page_index
from scholar_cases import (
    new_scholar_request,
    scholar_item_from_blocks,
    scholar_named_hit,
    scholar_result_cite,
)
from scholar_numbers import ScholarNumbers
from spotlight_view import badge_text
from statute_sources import STATUTE_SOURCES
from text_links import parsed_opinion, text_opinion_link_ranges
from typed_citations import (
    citation_line_year,
    citation_link_name,
    only_case_cited,
    parse_cfr_part_query,
    parse_citation_line,
    parse_statute_query,
)
from us_code import crumb_label

#: The folder of the apps before there was one for the desktop's.
kept_files.FOLDER = Path.home() / ".cache" / "getcases_mobile"
#: How much of what CourtListener answered is kept, compressed.
KEPT_ANSWERS_BYTES = 30_000_000
#: How long what is kept of them is looked past, a case being got again.
LOOKED_PAST_S = 60.0
#: How the texts kept were read.  Those read otherwise are read anew, and only
#: shown as they were with no connection.  The number is raised when this app
#: reads texts better; the mark changes by itself when citations open something
#: else, for a text is kept with its links in it (see tools/gather_python.py).
TEXTS_READ_AS = f"10.{citations_mark.MARK}"
#: A text longer than this is shown before its citations are read.
LINKS_LATER_CHARS = 6_000
#: How long Google Scholar's text is waited for once another is in hand.
SCHOLAR_HEAD_START_S = 5.0
#: The same for a case opened off Google Scholar's own list, before anybody
#: else is asked: it has the text.
LINKED_HEAD_START_S = 15.0
#: How long the reader may take over a CAPTCHA, and a slow site to answer.
LONGEST_WAIT_S = 330.0


# ---------------------------------------------------------------------------
# Starting
# ---------------------------------------------------------------------------

class _App:
    """What :class:`CaseSuggestions` and the lookups share."""

    def __init__(self) -> None:
        self.web = None
        self.recent: list = []      # the refs opened lately, the latest first
        self._fetcher = None
        self._client = None
        self._token = ""
        self.answers = KeptAnswers(most=KEPT_ANSWERS_BYTES)
        self.numbers = ScholarNumbers()
        self._db = None
        self._db_tried = False
        self._lock = threading.RLock()
        self.recent_cases = self
        self.opinions = self
        self.suggestions = CaseSuggestions(self)

    # As the desktop's OpinionStore: the opinions read on Google Scholar.
    def get(self, wait: bool = True):
        with self._lock:
            if not self._db_tried:
                self._db_tried = True
                try:
                    self._db = opinion_db.OpinionDB()
                except Exception as exc:
                    print(f"[db] saved opinions unavailable: {exc}")
            return self._db

    # As the desktop's RecentCases.
    def by_court(self) -> tuple:
        court: list = []
        others: list = []
        for ref in self.recent:
            cites = [c for c in [ref.get("cite"), *(ref.get("cites") or [])]
                     if c]
            case = scotus_index.opinion_at(*cites, name=ref.get("name") or "")
            if case is not None:
                court.append(case)
            elif cites and ref.get("name"):
                others.append({"name": ref["name"], "cites": cites,
                               "court": ref.get("court") or "",
                               "year": ref.get("year") or "",
                               "scholar_id": ""})
        return court, others

    def fetcher(self):
        with self._lock:
            if self._fetcher is None:
                self._fetcher = make_fetcher(
                    self.web, self.get(), name_match_score, NAME_MATCH_MIN)
                self._fetcher.numbers = self.numbers
            return self._fetcher

    def client(self):
        """CourtListener's, or None without a token."""
        token = app_settings.load_saved_token().strip()
        with self._lock:
            if token != self._token:
                self._token = token
                self._client = CourtListenerClient(
                    token, kept=self.answers) if token else None
            return self._client


_app = _App()


def start(web=None) -> None:
    """*web* is the app's ScholarWeb (see mobile_scholar)."""
    _app.web = web


def warm(recent: str = "[]") -> None:
    """Read the names of the cases suggested as one is typed; *recent* are the
    refs of those opened lately."""
    _app.recent = json.loads(recent or "[]")
    scotus_index.index()
    _app.suggestions._read()
    appeals_index.FILE.index()
    states_index.FILE.index()
    eng_rep.warm()
    kept_files.pack()
    saved = _app.get()
    if saved is not None:
        _app.numbers.learn_saved(saved.jsonl_path)


def set_token(token: str) -> str:
    """Keep CourtListener's *token*, once it has answered to it; "" when it
    did, else what went wrong."""
    token = (token or "").strip()
    if not token:
        app_settings.save_token("")
        return ""
    try:
        CourtListenerClient(token).search("Roe v. Wade", type="o",
                                          page_size=1)
    except Exception as exc:
        status = getattr(getattr(exc, "response", None), "status_code", 0)
        if status in (401, 403) or "401" in str(exc) or "403" in str(exc):
            return "CourtListener does not know that token."
        return f"CourtListener could not be asked: {exc}"
    app_settings.save_token(token)
    return ""


def has_token() -> bool:
    return bool(app_settings.load_saved_token().strip())


def cites_by_state_numbers() -> bool:
    return app_settings.cites_by_state_numbers()


def cite_by_state_numbers(on: bool) -> None:
    """Cite states' cases by their courts' own numbers from now on, or by the
    regional reporter: the texts kept are read anew, for their citations."""
    app_settings.cite_by_state_numbers(on)


def _read_as() -> str:
    """What a text read now is marked with (see TEXTS_READ_AS)."""
    return (f"state.{TEXTS_READ_AS}" if app_settings.cites_by_state_numbers()
            else TEXTS_READ_AS)


class _Watch:
    """Passes on what a load says it is doing."""

    cancelled = False

    def __init__(self, listener) -> None:
        self._listener = listener

    def step(self, text: str) -> None:
        if self._listener is not None:
            self._listener.step(text)

    def received(self, done: int, total: int) -> None:
        if self._listener is not None:
            self._listener.received(int(done), int(total))


# ---------------------------------------------------------------------------
# What is kept
# ---------------------------------------------------------------------------

def clear_kept() -> None:
    """Forget everything kept to be shown again."""
    _app.numbers.close()
    kept_files.clear()
    _app.answers.clear()
    _citing.clear()
    if pdf_fetch.SCAN_CACHE_DIR is not None:
        shutil.rmtree(pdf_fetch.SCAN_CACHE_DIR, ignore_errors=True)


# ---------------------------------------------------------------------------
# Finding a case
# ---------------------------------------------------------------------------

def _plain(text) -> str:
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", "", str(text or ""))).strip()


def case_key(ref: dict) -> str:
    """What a case is bookmarked and listed in History under."""
    cite = saved_cases.cite_key(str(ref.get("cite") or "").split("@")[0])
    if cite:
        return f"case:{cite}"
    for kind in ("scholar", "cluster", "pdf"):
        if ref.get(kind):
            return f"case:{kind}:{str(ref[kind]).partition('#')[0]}"
    return f"case:name:{_plain(ref.get('name')).lower()}:{ref.get('year')}"


def _row(ref: dict, detail: str, source: str = "", snippet: str = "") -> dict:
    ref = {key: value for key, value in ref.items() if value}
    return {"key": case_key(ref), "name": ref.get("name") or detail,
            "detail": detail, "year": ref.get("year", ""),
            "court": badge_text(ref.get("court", ""),
                                ref.get("date") or ref.get("year", "")),
            "scotus": ref.get("court") == SCOTUS_COURT_ID,
            "source": source, "snippet": snippet, "ref": ref}


def _suggested_ref(case) -> dict:
    return {"name": case.name, "cite": case.cite,
            "cites": list(getattr(case, "cites", ()) or ()),
            "year": case.year,
            "court": getattr(case, "court", "") or SCOTUS_COURT_ID,
            # The day and the number the Supreme Court's index has, by which
            # others have a case they do not have by its citation.
            **({"date": case.date, "docket": case.docket}
               if getattr(case, "dated_to_the_day", False) else {})}


def suggest(text: str) -> str:
    """The cases *text*, still being typed, most likely means: read from the
    indexes that come with the app, so nothing is sent anywhere."""
    rows = []
    for case in _app.suggestions.for_text(text):
        shown = _app.suggestions.row(case)
        rows.append(_row(_suggested_ref(case), shown["detail"],
                         snippet=shown["snippet"]))
    return json.dumps(rows)


def _scholar_blocked() -> str:
    """What the reader is told while Google refuses this network, else ""."""
    block = _app.fetcher().block()
    if block is None:
        return ""
    minutes = math.ceil((block.until - time.time()) / 60) if block.until else 0
    again = (f" It is asked again in {minutes} minute"
             f"{'' if minutes == 1 else 's'}, or once the phone is on another "
             "network." if minutes > 0 else "")
    return ("Google Scholar is refusing requests from this network, so its "
            f"cases are missing here.{again}")


def network_changed() -> None:
    """The phone is on another network: what Google held against the last one
    is no reason not to ask."""
    if _app.web is not None and _app.fetcher().block() is not None:
        _app.fetcher().try_again()


class _Results:
    """The rows of one search as its sources answer, one to a case."""

    def __init__(self, query: str, sink) -> None:
        self._query = query
        self._sink = sink
        self._lock = threading.Lock()
        self._rows: list = []       # (rank, signature, row)
        self._n = 0

    def add(self, ref: dict, source: str, *, snippet: str = "",
            also: str = "", in_order: bool = False) -> None:
        """*in_order*: as its source ranked it, whatever its name."""
        name, cite = _plain(ref.get("name")), str(ref.get("cite") or "")
        cites = ", ".join(filter(None, (cite, also)))
        signature = case_signature(
            name, cites, ref.get("year", ""), ref.get("court", ""),
            opinion_id=str(ref.get("scholar") or ref.get("cluster") or ""))
        with self._lock:
            self._n += 1
            tier = 3 if in_order else match_tier(self._query, name)
            rank = (-tier, -spotlight_court_priority(ref.get("court", ""))
                    if not in_order else 0, self._n)
            for i, (_rank, held, row) in enumerate(self._rows):
                if same_case(held, signature):
                    # One case from two sources: what each knows of it.
                    row["ref"].update({k: v for k, v in ref.items()
                                       if v and not row["ref"].get(k)})
                    row["snippet"] = row["snippet"] or snippet
                    self._rows[i] = (min(rank, _rank), held, row)
                    break
            else:
                self._rows.append((rank, signature, _row(
                    {**ref, "name": name}, cite, source, snippet)))
            self._show()

    def _show(self) -> None:
        self._rows.sort(key=lambda entry: entry[0])
        self._sink.rows(json.dumps([row for *_, row in self._rows][:40]))

    def count(self) -> int:
        with self._lock:
            return len(self._rows)


def _cl_ref(item: dict) -> dict:
    date = str(item.get("dateFiled") or item.get("date_filed") or "")
    cites = [_plain(c) for c in item.get("citation") or []]
    return {"name": abbreviate_case_name(_plain(
                item.get("caseName") or item.get("case_name"))),
            "cite": pick_citation(cites), "cites": cites,
            "date": date, "year": date[:4],
            "court": str(item.get("court_id") or "").lower(),
            "docket": str(item.get("docketNumber") or ""),
            "cluster": item.get("cluster_id") or item.get("id")}


def search(query: str, sink) -> None:
    """Every source's cases for *query*, given to ``sink.rows(json)`` each
    time there are more; returns when all have answered, having told
    ``sink.note(text)`` of anything the reader should know."""
    query = query.strip()
    kind = search_ranking.spotlight_query_kind(query)
    typed = typed_cite(query)
    results = _Results(query, sink)
    client = _app.client()

    def indexed() -> None:
        for index in (scotus_index, appeals_index.FILE, states_index.FILE):
            for case in index.named(query, limit=5):
                results.add(_suggested_ref(case), "",
                            also=", ".join(getattr(case, "cites", ())))
        # And what was being suggested when the line was entered.
        for case in _app.suggestions.for_text(query):
            results.add(_suggested_ref(case), "",
                        also=", ".join(getattr(case, "cites", ())))

    def scholar() -> None:
        fetcher = _app.fetcher()
        new_scholar_request(fetcher)
        with fetcher.unseen():
            found = fetcher.search_cases(query, limit=10)
        if not found and (kind == "phrase" or not results.count()):
            # Nothing else to show: a CAPTCHA is worth putting to the reader.
            found = fetcher.search_cases(query, limit=10)
        if not typed and kind == "name":
            found = search_ranking.rank_scholar_spotlight_results(
                query, found, 8)
        for hit in found:
            results.add(
                {"name": hit.title, "cite": scholar_result_cite(hit),
                 "year": scholar_source_year(hit.source),
                 "court": scholar_source_to_court_id(hit.source),
                 "scholar": hit.url},
                "Google Scholar", snippet=_plain(hit.snippet),
                in_order=kind == "phrase" or bool(typed))

    def courtlistener() -> None:
        if client is None:
            return
        if typed:
            for cite in citation_search_variants(typed.group(0)):
                for entry in client.lookup_citation(cite):
                    for cluster in entry.get("clusters") or []:
                        results.add(_cl_ref(item_from_cluster(cluster)),
                                    "CourtListener", in_order=True)
                if results.count():
                    return
            return
        if kind == "phrase":
            page = client.search(query, type="o", page_size=15,
                                 highlight=True)
            batches = [[("phrase", item)
                        for item in page.get("results") or []]]
        else:
            batches = cl_name_search_batches(client, query)
        for _bucket, item, _at_once in cl_rows_as_they_come(batches):
            if not search_ranking.is_scotus_order_item(item):
                results.add(
                    _cl_ref(item), "CourtListener",
                    snippet=_plain(
                        search_ranking.courtlistener_result_snippet(item)),
                    in_order=kind == "phrase")

    failed: list = []

    def run(ask) -> None:
        try:
            ask()
        except Exception as exc:
            print(f"[search] {ask.__name__}: {exc}")
            failed.append(ask.__name__)

    if kind != "phrase" and not typed:
        run(indexed)
    asked = [threading.Thread(target=run, args=(ask,), daemon=True)
             for ask in (courtlistener, scholar)]
    for thread in asked:
        thread.start()
    for thread in asked:
        thread.join()
    blocked = _scholar_blocked()
    if blocked:
        sink.note(blocked)
    elif client is None:
        sink.note("Add a free CourtListener token in Settings to search its "
                  "cases by name too.")
    elif client.notice() or "courtlistener" in failed:
        # Out of its reach, or of what it allows an account in an hour, which
        # a search by name does not raise.
        sink.note(client.notice() or "CourtListener could not be reached.")


# ---------------------------------------------------------------------------
# What a line typed, or a link, opens
# ---------------------------------------------------------------------------

def _statute_target(kind: str, spec: str) -> dict:
    return {"type": "statute", "kind": kind, "spec": spec,
            "label": STATUTE_SOURCES[kind].spec_label(spec)}


def _browse(url: str) -> dict:
    return ({"type": "browse", "url": url} if url else
            {"type": "none", "message": "There is nowhere to open that."})


def _case_target(cite: str, name: str = "", pin: str = "", year: str = "",
                 **known) -> dict:
    return {"type": "case", "ref": {key: value for key, value in {
        "cite": cite, "name": name, "pin": pin, "year": year,
        **known}.items() if value}}


def _engrep_target(value: str, words: str) -> dict:
    """A case in the English Reports: its scan at CommonLII, or where several
    begin on the page cited, which of them."""
    base, pin = eng_rep.split_pin(value)
    cases = eng_rep.resolve(base)
    if not cases:
        return _browse(browser_links.browser_url(("engrep", value), words))
    found = [{"type": "engrep", "case": _engrep_case(
        case, pin, nominate=base.startswith("n:"))} for case in cases]
    if len(found) == 1:
        return found[0]
    return {"type": "choose", "title": f"{len(found)} cases begin at "
            f"{cases[0].er_cite}" if len({c.er_cite for c in cases}) == 1
            else f"{len(found)} cases are cited so",
            "choices": [{"label": f"{t['case']['name']} "
                         f"({t['case']['year']})", "target": t}
                        for t in found]}


#: "Hadley and Another v Baxendale and Others": who else sued is left out of a
#: case's name in a citation.
_AND_OTHERS_RE = re.compile(
    r",?\s+(?:and|&)\s+(?:an)?others?\b\.?", re.IGNORECASE)


def _engrep_case(case, pin: str = "", nominate: bool = False) -> dict:
    name = re.sub(r"\s+(?:v|against)\.?\s+", " v. ",
                  _AND_OTHERS_RE.sub("", case.name).strip() or case.neutral)
    page, mark = 0, ""
    if pin and nominate:
        mark = pin      # which the reprint marks in brackets
    elif pin:
        # A scan is one page of the reprint to a page, from the case's first.
        page = max(0, int(pin) - case.page)
    return {"year": case.year, "num": case.num, "name": name,
            "detail": f"{case.er_cite} ({case.year})",
            "before": f"{name}, {case.vol} Eng. Rep. {case.page}",
            "after": f"({case.year})", "url": case.web_url,
            "pdf": case.pdf_url, "page": page, "mark": mark}


def _target(kind: str, value: str, words: str = "") -> dict:
    """What opening the action (*kind*, *value*) shows; asks no site."""
    if kind in STATUTE_SOURCES:
        return _statute_target(kind, value)
    if kind == "cite":
        cite, _, pin = value.partition("@")
        return _case_target(cite, citation_link_name(words, cite), pin,
                            citation_line_year(words))
    if kind == "scholar":
        parsed = parse_citation_line(words) or ("", "", "")
        return _case_target(parsed[1], parsed[0], parsed[2],
                            citation_line_year(words), scholar=value)
    if kind in ("statpdf", "frpdf"):
        return {"type": "pdf", "url": value,
                "title": _plain(words) or ("Statutes at Large"
                                           if kind == "statpdf"
                                           else "Federal Register")}
    if kind == "engrep":
        return _engrep_target(value, words)
    if kind in ("recap", "fedcas", "scotus"):
        return {"type": "lookup", "kind": kind, "value": value}
    if kind == "leghist":
        return {"type": "lookup", "kind": kind, "value": value,
                "label": legislative_history.spec_label(value)}
    return _browse(browser_links.browser_url((kind, value), words))


def resolve(text: str) -> str:
    """What a line typed opens when it is a citation, "" when it is not: the
    order in which it is read is the desktop's (typed_lookup)."""
    for reads in (federal_register, legislative_history, sec_decisions,
                  old_books):
        action = reads.parse_query(text)
        if action:
            return json.dumps(_target(*action, text))
    statute = parse_statute_query(text)
    if statute:
        return json.dumps(_target(*statute, text))
    part = parse_cfr_part_query(text)
    if part:
        title, number, subpart = part
        return json.dumps({
            "type": "unit", "address": f"cfr|{title}/part:{number}"
            + (f"/subpart:{subpart}" if subpart else ""),
            "label": f"{title} C.F.R. pt. {number}"
            + (f", subpt. {subpart}" if subpart else "")})
    cited = eng_rep.ER_CITE_RE.search(text)
    if cited:
        return json.dumps(_target("engrep", eng_rep.with_pin(
            eng_rep.cite_spec(cited),
            eng_rep.pin_after(text, cited.end())[0]), text))
    nominate = eng_rep.iter_nominate_cites(text)
    if nominate:
        _start, end, spec, _cases = nominate[0]
        return json.dumps(_target("engrep", eng_rep.with_pin(
            spec, eng_rep.pin_after(text, end)[0]), text))
    found = only_case_cited(text)
    if found and found[2][0] != "cite":
        return json.dumps(_target(*found[2], text))
    typed = parse_citation_line(text)
    if found:
        cite, _, pin = found[2][1].partition("@")
        name = (typed[0] if typed else text[:found[0]]).strip(" ,;–—-")
        typed = name, cite, pin
    if not typed:
        return ""
    return json.dumps(_case_target(typed[1], typed[0], typed[2],
                                   citation_line_year(text)))


def follow(kind: str, value: str, words: str = "") -> str:
    """What a link in a text opens (see page_html.link)."""
    return json.dumps(_target(kind, value, words))


def _report_target(spec: str) -> dict:
    """A page of the Congressional Record or of the debates before it, or a
    House or Senate report or document: its PDF, or where the reader might
    find it.  GovInfo has every report since 1995, and of those before
    about one in three that opinions cite; its own page for one it hasn't,
    or has in several parts, is an error."""
    try:
        copy = leghist_fetch.find(spec)
    except leghist_fetch.Unasked as exc:
        return {"type": "none", "message": str(exc)}
    except leghist_fetch.Unavailable as exc:
        asked = legislative_history.parse_spec(spec)
        if asked.get("src") in ("rpt", "doc"):
            look = {"HathiTrust": exc.browser_url,
                    "Google Books": leghist_fetch.google_books_url(asked)}
        else:
            look = {"Congress.gov" if "congress.gov" in exc.browser_url
                    else "GovInfo": exc.browser_url}
        return {"type": "choose", "title": str(exc), "choices": [
            {"label": f"Look on {name}", "target": _browse(url)}
            for name, url in look.items() if url]}
    return {"type": "pdf", "url": copy.url, "title": copy.title,
            **({"note": copy.note} if copy.note else {})}


def look_up(kind: str, value: str) -> str:
    """What a "lookup" target is, once the sites that know are asked: an
    unpublished opinion on CourtListener's RECAP archive, a Federal Cases
    case by its number, a Supreme Court decision by its docket, or a
    committee report or a page of Congress's debates wherever there is a
    free copy."""
    if kind == "leghist":
        return json.dumps(_report_target(value))
    spec = json.loads(value)
    name = _plain(spec.get("name"))
    client = _app.client()
    session = client._session if client is not None else None
    try:
        if kind == "recap" and spec.get("date"):
            found = cl_api.find_recap_document(
                spec.get("docket") or "", spec.get("court"), spec["date"],
                session=session, case_name=name or None)
            if found and found.get("pdf_url"):
                title = ", ".join(filter(None, (
                    name, spec.get("cite") or f"No. {spec.get('docket')}")))
                return json.dumps({"type": "pdf", "url": found["pdf_url"],
                                   "title": title})
            if found and found.get("web_url"):
                return json.dumps(_browse(found["web_url"]))
        elif kind == "fedcas":
            item = cl_api.find_fedcas_case(
                str(spec.get("no") or ""), name or None, session=session)
            if item:
                return json.dumps({"type": "case", "ref": _cl_ref(item)})
        elif kind == "scotus":
            slip = scotus_recent.find_slip_opinion(
                docket=spec.get("docket") or "", name=name,
                date_filed=spec.get("date") or "")
            if slip:
                return json.dumps({"type": "case", "ref": _slip_ref(
                    slip.name, slip.opinion_url, slip.date, slip.docket,
                    slip.citation)})
            page = browser_links.scotus_docket_page(value)
            if page:
                return json.dumps(_browse(page))
    except Exception as exc:
        print(f"[look-up] {kind}: {exc}")
    return json.dumps(_browse(browser_links.browser_url((kind, value), name)))


# ---------------------------------------------------------------------------
# A case's text
# ---------------------------------------------------------------------------

def _known_item(ref: dict) -> dict:
    """The record of the case *ref* names, as the desktop's lookups take
    one."""
    cites = list(dict.fromkeys(filter(None, (
        str(ref.get("cite") or "").split("@")[0], *(ref.get("cites") or [])))))
    item = {"caseName": ref.get("name") or "", "citation": cites,
            "dateFiled": ref.get("date") or (
                f"{ref['year']}-01-01" if ref.get("year") else ""),
            "court_id": ref.get("court") or "",
            "docketNumber": ref.get("docket") or "",
            "cluster_id": ref.get("cluster"),
            "scholar_id": opinion_db.scholar_id_from_url(
                ref.get("scholar") or "") or ""}
    return {key: value for key, value in item.items() if value}


def _cite_of_pages(cites: list, parts: list) -> str:
    """Of a case's citations, the one to the report whose page numbers its
    text gives, so that a passage is cited to the pages it is really on."""
    pages = star_pages(parts)
    if not pages:
        return ""
    for near in (range(0, 2), range(2, 12)):
        for cite in cites:
            first = cite_start_page(cite)
            if first is not None and pages[0] - first in near:
                return cite
    return ""


def _halves(title: str, more: str = "") -> dict:
    """A citation, whole and in the two halves a page goes between: "Roe v.
    Wade, 410 U.S. 113" and "(1973)".  *more* follows the date."""
    m = re.fullmatch(r"(.*?)\s*(\([^()]*\d{4}\)(?: \(No\. .*\))?)", title)
    before, after = m.groups() if m else (title, "")
    return {"title": title, "before": before, "after": (after + more).strip()}


def _citation_pieces(item: dict) -> dict:
    """The citation of a case by its record alone, and what goes with a
    passage copied from it."""
    title = bluebook_display_name(item)
    if (not pick_citation(item.get("citation") or [])
            and item.get("court_id") == SCOTUS_COURT_ID):
        # Not reported yet: by its docket number and day (rule 10.8.1(b)).
        docket, day = docket_cite(item, []), decision_date_paren(item, [])
        if docket and day:
            name = re.sub(r"\s*\([^()]*\d{4}\)$", "", title)
            title = f"{name}, {docket} (U.S. {day})"
    halves = _halves(title)
    name = re.match(r"(.*?)(?:, (?=\d|No\. ).*)?$", halves["before"]).group(1)
    return {**halves, "cited": {"name": name, "before": halves["before"],
                                "after": halves["after"]}}


def _described(ref: dict, item: dict) -> dict:
    """*ref* with what has been learned of the case."""
    cites = [_plain(c) for c in item.get("citation") or []]
    date = str(item.get("dateFiled") or "")
    learned = {"name": _plain(item.get("caseName")),
               "cite": pick_citation(cites), "cites": cites,
               "year": date[:4],
               "date": "" if date.endswith("-01-01") else date,
               "court": str(item.get("court_id") or "").lower()}
    out = {k: v for k, v in ref.items() if k not in ("pin", "citing")}
    out["cites"] = list(dict.fromkeys(
        [*(out.get("cites") or []), *learned.pop("cites")]))
    for key, value in learned.items():
        if value and not out.get(key):
            out[key] = value
    return out


def _state_court(item: dict) -> bool:
    court = str(item.get("court_id") or "").lower()
    return bool(court) and not case_records.is_federal_court(court)


def _text_answer(ref: dict, item: dict, parts: list, source: str,
                 url: str) -> dict:
    cites = [_plain(c) for c in item.get("citation") or []]
    pages_of = _cite_of_pages(
        [c for c in [pick_citation(cites), *cites] if c], parts)
    known = _described(ref, item)
    scotus = _is_scotus(known)
    of = {"state_court": _state_court(item), "scotus": scotus,
          "court": known.get("court") or ""}
    ranges = text_opinion_link_ranges(
        parts, state_court=of["state_court"], defer_long=LINKS_LATER_CHARS)
    html, sections = opinion_html(parts, ranges=ranges or {}, **of)
    if ranges is None:
        _find_links_of(html, parts, of)
    if scotus:
        # The numbers its front matter gives: Oyez has the newest cases by
        # those alone.
        dockets = docket_numbers_in(" ".join(
            block.text() for part in parts[:2] for block in part.blocks[:16]))
        if dockets:
            known["dockets"] = dockets
    citation = OpinionCitation(
        [block for part in parts for block in part.blocks], item, url)
    return {"html": html, "sections": sections, "source": source, "url": url,
            "cited_pages": bool(pages_of),
            "first_page": cite_start_page(pages_of) if pages_of else 0,
            "read_as": _read_as(),
            **({"links": str(hash(html))} if ranges is None else {}),
            "ref": known, **_worded(citation, parts),
            # What it leaves open of its citation: for case_text to ask.
            "question": citation if citation.lookup().needed() else None}


def _worded(citation: OpinionCitation, parts: list) -> dict:
    """The case's citation as its own text gives it, and what goes with a
    passage copied from it (see passages.cited)."""
    cited = passages.cited(parts, citation.facts)
    more = ("en banc" if cited["en_banc"] else "", cited["in_chambers"])
    return {**_halves(citation.automatic(), join_parentheticals(more)),
            "cited": {**cited, "name": citation.facts.get("name", "")}}


def _settle(answer: dict, citation: OpinionCitation, keys: set) -> None:
    """Looks up, behind the text shown, the court or the year it does not give
    (see citation_lookup).  :func:`copied` words citations by it from then on,
    and the text kept has it the next time."""
    mark = answer["cited"]["asked"]

    def run() -> None:
        fetcher = _app.fetcher()
        try:
            with fetcher.unseen():
                learned = citation.lookup().run(
                    _app.client(), fetcher, answer["url"])
        except Exception as exc:
            print(f"[citation] {type(exc).__name__}: {exc}")
            return
        if learned is None:
            return
        citation.learn(learned)
        facts = {key: citation.facts.get(key) or ""
                 for key in answer["cited"]["facts"]}
        _learned[mark] = facts
        more = answer["cited"]
        shown = _halves(citation.automatic(), join_parentheticals(
            ("en banc" if more["en_banc"] else "", more["in_chambers"])))
        with _keeping:
            for key in keys:
                kept = kept_files.kept("text", key)
                if kept and (kept.get("cited") or {}).get("asked") == mark:
                    kept["cited"].update(
                        facts=facts, name=citation.facts.get("name", ""))
                    kept_files.keep("text", key, {**kept, **shown})

    threading.Thread(target=run, daemon=True).start()


#: The facts found since of citations being shown, by their ``asked``.
_learned: dict = {}
#: Held while a kept text is changed: its links and its citation may come at
#: once.
_keeping = threading.Lock()


def copied(cited: str, passage: str = "") -> str:
    """What is put on the clipboard, as ``plain`` text, ``html`` and ``rtf``:
    the *passage* a reader's script says is selected with its citation, or
    without one the citation alone.  *cited* is what a text's answer says of
    it, or for a statute its citation as a ``line`` (see passages.citation).
    """
    of = json.loads(cited)
    facts = _learned.get(of.get("asked"))
    if facts:
        of["facts"] = facts
    return json.dumps(passages.copied(
        of, json.loads(passage) if passage else None))


def _is_scotus(ref: dict) -> bool:
    court = ref.get("court")
    return (court == SCOTUS_COURT_ID if court else any(
        normalized_us_cite(str(cite)) for cite in
        filter(None, (ref.get("cite"), *(ref.get("cites") or [])))))


#: The links of long opinions shown before they were found, by the text they
#: are of: a dict once there, and an Event till then.
_later: dict = {}


def _find_links_of(html: str, parts: list, of: dict) -> None:
    """Reads the citations of an opinion too long to be kept waiting for them,
    behind it; :func:`case_links` has them.  *of* is what else page_html
    is told of the opinion."""
    found = {"ready": threading.Event(), "answer": None}
    for old in list(_later)[:-3]:
        _later.pop(old, None)
    _later[hash(html)] = found

    def run() -> None:
        try:
            ranges = text_opinion_link_ranges(
                parts, state_court=of["state_court"]) or {}
            found["answer"] = {"changed": links_put_in(parts, ranges),
                               "html": opinion_html(parts, ranges=ranges, **of)[0]}
        except Exception as exc:
            print(f"[links] {type(exc).__name__}: {exc}")
        finally:
            found["ready"].set()

    threading.Thread(target=run, daemon=True).start()


def case_links(links: str) -> str:
    """The links of a case's text, for one whose answer says they come later
    (``links``): ``changed``, the paragraphs they are in as [number, words],
    and the whole ``html`` with them."""
    found = _later.get(int(links))
    if found is None or not found["ready"].wait(LONGEST_WAIT_S) \
            or not found["answer"]:
        return json.dumps({"changed": []})
    with _keeping:
        for key in found.pop("keys", ()):
            kept = kept_files.kept("text", key)
            if kept and kept.pop("links", "") == links:
                kept["html"] = found["answer"]["html"]
                kept_files.keep("text", key, kept)
    return json.dumps(found["answer"])


def _merged(item: dict, found: dict) -> dict:
    """The record *found* with a text, and what was known before it."""
    out = {**found, **{k: v for k, v in item.items() if v and k not in (
        "citation", "caseName", "dateFiled")}}
    out["citation"] = list(dict.fromkeys(
        [*map(_plain, found.get("citation") or []),
         *map(_plain, item.get("citation") or [])]))
    known, date = (str(r.get("dateFiled") or "") for r in (item, found))
    # A day beats a year alone, which is set down as January 1.
    out["dateFiled"] = (known if known and (
        not date or date.endswith("-01-01")) else date)
    out["caseName"] = item.get("caseName") or found.get("caseName") or ""
    return out


def _scholar_text(ref: dict, item: dict) -> "dict | None":
    fetcher = _app.fetcher()
    name, year = item.get("caseName", ""), str(item.get("dateFiled", ""))[:4]
    cites = [c for c in item.get("citation") or []]
    got = linked = None
    if ref.get("scholar"):
        got = fetcher.fetch_by_url(ref["scholar"])
        if got and _another_days(ref, got):
            # An order in the case, listed beside its opinion.
            got, linked = None, got
    # As it was cited, and failing that by another report; not if Scholar did
    # not answer.
    asked = _known_item(ref).get("citation") or []
    for cite in list(dict.fromkeys([*asked[:1], *cites]))[:2]:
        got = got or fetcher.fetch_by_citation(cite, name, year)
        if not got and not fetcher.last_fetch_absent():
            break
    if not got and name and cites:
        got = scholar_named_hit(fetcher, name, cites[0], year,
                                lambda: (cites, year, ""))
    if not got and name and ref.get("pdf") and ref.get("date"):
        # Too new for a citation: the day it was decided says it is the one.
        got = fetcher.fetch_by_name(name, year)
        if got and not search_ranking.page_decided_on(got, ref["date"]):
            got = None
    got = got or linked
    if not got:
        return None
    return _read_scholar(ref, item, *got)


def _another_days(ref: dict, page: tuple) -> bool:
    """Whether Google Scholar's *page* is of another day than the Supreme
    Court case *ref* names, as the index dates it."""
    case = recent_scotus.case_cited(str(ref.get("cite") or "").split("@")[0],
                                    ref.get("name") or "")
    return case is not None and case.date == ref.get("date") and (
        not search_ranking.page_decided_on(page, case.date))


def _read_scholar(ref: dict, item: dict, url: str, html: str) -> dict:
    """The text on Google Scholar's page."""
    name, cites = item.get("caseName", ""), item.get("citation") or []
    blocks, parts = parsed_opinion(html)
    found = scholar_item_from_blocks(blocks, name, cites[0] if cites else "")
    return _text_answer({**ref, "scholar": url}, _merged(item, found), parts,
                        "Google Scholar", url)


def _paragraphs(text: str) -> list:
    from google_scholar import Block, OpinionPart, Span
    blocks = [Block(spans=[Span(re.sub(r"\s*\n\s*", " ", para).strip())])
              for para in re.split(r"\n\s*\n", text or "") if para.strip()]
    return [OpinionPart("Opinion", "majority", blocks)] if blocks else []


def _other_text(ref: dict, item: dict) -> "dict | None":
    """static.case.law's text, which is the printed report's, or failing that
    CourtListener's."""
    client = _app.client()
    cites, name = item.get("citation") or [], item.get("caseName", "")
    source = None
    if cites:
        load_step("Checking static.case.law…")
        source = source_texts.case_law_text_source(
            cites, name, str(item.get("dateFiled") or ""))
    if source is None and client is not None:
        load_step("Asking CourtListener for the text…")
        known = item if item.get("cluster_id") else None
        if known is None and ref.get("pdf"):
            known = case_records.courtlistener_pdf_fallback_item(
                client, dict(item), cites)
        if known or cites:
            source = source_texts.courtlistener_text_source(
                client, cites, name, item=known)
    if source is None:
        return None
    return _text_answer(
        ref, _merged(item, source.item),
        list(source.parts) or _paragraphs(source.text), source.source_label,
        source.source_url)


def _unfinished(kept: dict) -> bool:
    """Whether the app was closed before the links of a text it kept were in
    it."""
    links = kept.get("links")
    return bool(links) and int(links) not in _later


def case_text(ref_json: str, again: bool = False, listener=None) -> str:
    """The text of a case: ``html``, its ``sections``, ``title``, ``source``
    and the ``ref`` with what was learned of it; or ``error``.  One read
    before is shown as it was, unless it is asked for *again*.  For a case
    opened from the list of those citing another, whose ref says so
    (``citing``), it is ``at`` the words that cite it (see
    page_html.place_in)."""
    ref = json.loads(ref_json)
    answer = _text_of(ref, again, listener)
    at = _where_citing(ref, answer)[0]
    return json.dumps({**answer, "at": at} if at else answer)


def _where_citing(ref: dict, answer: dict) -> tuple:
    """Where the text in *answer* cites the case *ref* was opened from, and
    the page that is on: each "" where that is not known."""
    if not (ref.get("citing") and answer.get("html")):
        return "", ""
    try:
        return place_in(answer["html"], cited_from(ref["citing"]))
    except Exception as exc:
        print(f"[text] where it cites: {type(exc).__name__}: {exc}")
        return "", ""


def _text_of(ref: dict, again: bool, listener) -> dict:
    key = case_key(ref)
    if again:
        _app.answers.pass_over(LOOKED_PAST_S)
    kept = None if again else kept_files.kept("text", key)
    if (kept and not _unfinished(kept)
            and kept.get("read_as") == _read_as()):
        return kept
    with reporting_to(_Watch(listener)):
        answer = _saved_text(kept) if kept else None
        answer = answer or _find_text(ref)
    if answer is None:
        kept = kept_files.kept("text", key)
        if kept:
            kept.pop("links", None)
            return _as_kept_before(kept)
        missing = ("" if _app.client() is not None else
                   " With a free CourtListener token (Settings), its copy is "
                   "looked for too.")
        if _scholar_blocked():
            missing = (" Google Scholar, which may have it, is refusing "
                       "requests from this network just now.") + missing
        return {"error": "No text of this case could be found." + missing}
    answer["key"] = case_key(answer["ref"])
    keys = {key, answer["key"]}
    question = answer.pop("question", None)
    if question is not None:
        answer["cited"]["asked"] = f"{answer['key']}@{time.time()}"
    for name in keys:
        kept_files.keep("text", name, answer)
    if answer.get("links"):
        _later[int(answer["links"])]["keys"] = keys
    if question is not None:
        _settle(answer, question, keys)
    return answer


def _saved_text(kept: dict) -> "dict | None":
    """A text of Google Scholar's that was *kept*, read anew from its page,
    which the app has saved, so that nobody is asked for it again."""
    ref, saved = kept.get("ref") or {}, _app.get()
    if kept.get("source") != "Google Scholar" or saved is None:
        return None
    try:
        got = saved.get_by_url(ref.get("scholar") or "")
        return got and got.get("html") and _read_scholar(
            ref, _known_item(ref), got.get("url") or ref["scholar"],
            got["html"])
    except Exception as exc:
        print(f"[text] saved: {type(exc).__name__}: {exc}")
        return None


def _as_kept_before(kept: dict) -> dict:
    """A text *kept* by an older app, with what this one asks of a text."""
    for part in kept.get("sections") or []:
        if "writer" not in part:
            part["writer"] = part_author(part["label"])
            part["role"] = PART_KIND_NAMES.get(part["kind"], "")
    if "cited" not in kept:
        before = kept.get("before") or kept.get("title") or ""
        kept["cited"] = {
            "name": re.match(r"(.*?)(?:, (?=\d|No\. ).*)?$", before).group(1),
            "before": before, "after": kept.get("after") or "",
            "paged": bool(kept.get("cited_pages")),
            "first_page": kept.get("first_page") or None}
    return kept


def _send_for(fetcher, url: str) -> None:
    """Has Google Scholar's page at *url* ready for whoever asks for it."""
    grant = getattr(fetcher, "grant_quick_hop", None)
    if callable(grant):
        grant()
    try:
        with fetcher.unseen():
            fetcher.fetch_by_url(url)
    except Exception as exc:
        print(f"[text] {url}: {type(exc).__name__}: {exc}")


def _find_text(ref: dict) -> "dict | None":
    item = _known_item(ref)
    fetcher = _app.fetcher()
    new_scholar_request(fetcher)
    # A case off Google Scholar's own list: its page is sent for at once.
    linked = str(ref.get("scholar") or "")
    if linked:
        load_step("Opening it on Google Scholar…")
        threading.Thread(target=_send_for, args=(fetcher, linked),
                         daemon=True).start()
    if item.get("citation"):
        try:
            item = case_records.cited_case_item(
                _app.client(), item["citation"][0], item.get("caseName", ""),
                known=item if item.get("cluster_id") else None,
                year=str(ref.get("year") or "")) | {
                    k: v for k, v in item.items()
                    if v and k not in ("citation", "caseName", "dateFiled")}
        except Exception as exc:
            print(f"[text] the case's record: {exc}")
    answers: dict = {}
    settled = threading.Condition()

    def run(lane: str, ask) -> None:
        answer = None
        try:
            answer = ask()
        except Exception as exc:
            print(f"[text] {lane}: {type(exc).__name__}: {exc}")
        with settled:
            answers[lane] = answer
            settled.notify_all()

    absent = []         # Scholar's own word that it has no such case

    def quietly():
        # The fetcher keeps what it found out by thread: asked in this one.
        with fetcher.unseen():
            answer = _scholar_text(ref, dict(item))
        if answer is None and fetcher.last_fetch_absent():
            absent.append(True)
        return answer

    def send(lane: str, ask) -> None:
        threading.Thread(target=run, args=(lane, ask), daemon=True).start()

    load_step("Looking for the opinion's text…")
    send("scholar", quietly)
    began = time.monotonic()
    head_start = LINKED_HEAD_START_S if linked else SCHOLAR_HEAD_START_S
    others_asked = False
    with settled:
        while True:
            waited = time.monotonic() - began
            if answers.get("scholar"):
                return answers["scholar"]
            if answers.get("other") and ("scholar" in answers or
                                         waited >= head_start):
                return answers["other"]
            if len(answers) == 2 or waited > LONGEST_WAIT_S:
                break
            # Nobody else is asked for a case Scholar listed, until it has
            # had its time.
            if not others_asked and (not linked or "scholar" in answers
                                     or waited >= head_start):
                others_asked = True
                send("other", lambda: _other_text(ref, dict(item)))
            settled.wait(0.25 if answers.get("other") or not others_asked
                         else 5.0)
    # Nobody else has it: worth a CAPTCHA, if that is what Google wants.
    if _app.web is not None and not absent:
        load_step("Asking Google Scholar…")
        try:
            return _scholar_text(ref, dict(item))
        except Exception as exc:
            print(f"[text] scholar: {exc}")
    return None


# ---------------------------------------------------------------------------
# What Oyez has of a Supreme Court case
# ---------------------------------------------------------------------------

def case_oyez(ref_json: str, again: bool = False) -> str:
    """The Justices' votes in a case and Oyez's summary of it (see
    mobile_oyez.record); "{}" for one it does not have, or another court's."""
    ref = json.loads(ref_json)
    if not _is_scotus(ref):
        return "{}"
    key = case_key(ref)
    kept = kept_files.kept("oyez", key)
    # A record is filled in over the months after a decision.
    if kept and not again and kept["votes"] and kept["conclusion"]:
        return json.dumps(kept)
    answer = record(ref)
    if answer is None:
        return json.dumps(kept or {})
    kept_files.keep("oyez", key, answer)
    return json.dumps(answer)


#: How long a case's docket pages are gone by before they are asked for anew:
#: the Court moves one that is added to, and a new case gains SCOTUSblog's.
_DOCKET_PAGES_S = 30 * 86400


def case_docket(ref_json: str, again: bool = False) -> str:
    """The pages there are on a Supreme Court case's docket, the Court's own
    and SCOTUSblog's, as ``links`` with a ``label`` and a ``url``; none for
    one from before they begin, or for another court's case."""
    ref = json.loads(ref_json)
    if not _is_scotus(ref):
        return json.dumps({"links": []})
    dockets = scotus_docket.case_dockets(
        str(ref.get("docket") or ""),
        cites=[c for c in (str(ref.get("cite") or "").split("@")[0],
                           *(ref.get("cites") or [])) if c],
        name=ref.get("name") or "", year=str(ref.get("year") or ""),
        front_matter=" ".join(f"No. {n}." for n in ref.get("dockets") or []))
    if not dockets:
        return json.dumps({"links": []})
    key = ",".join(dockets)
    kept = kept_files.kept("docket", key)
    if kept and not again and time.time() - kept["asked"] < _DOCKET_PAGES_S:
        return json.dumps(kept)
    pages = scotus_docket.find_docket_pages(
        dockets, session=web_session.anon_session)
    if not pages.certain and kept:
        return json.dumps(kept)
    links = [{"label": "Supreme Court docket" + (
        f" · No. {number}" if len(pages.court) > 1 else ""), "url": url}
        for number, url in pages.court]
    if pages.scotusblog_url:
        links.append({"label": "SCOTUSblog case page",
                      "url": pages.scotusblog_url})
    answer = {"links": links, "asked": time.time()}
    if pages.certain:
        kept_files.keep("docket", key, answer)
    return json.dumps(answer)


def portrait(url: str) -> str:
    """The path of a Justice's picture, one of case_oyez's; "" without it."""
    return oyez.portrait_file(url, kept_files.FOLDER / "portraits")


# ---------------------------------------------------------------------------
# The cases citing a case
# ---------------------------------------------------------------------------

#: The lists lately looked at, which keep what they have read, by the case
#: and by whether CourtListener could be asked.
_citing: dict = {}


def _citing_of(ref_json: str, again: bool = False) -> Citing:
    """*again* asks for everything anew, whatever is kept."""
    ref = json.loads(ref_json)
    key = json.dumps(ref, sort_keys=True), _app.client()
    with _keeping:
        if again or key not in _citing or _citing[key].old:
            _citing.pop(key, None)
            for other in list(_citing)[:-7]:
                del _citing[other]
            _citing[key] = Citing(
                ref, _known_item(ref), _app, _cl_ref,
                lambda cite, words: _target("cite", cite, words), again)
        return _citing[key]


def citing_cases(ref_json: str, asked: str = "{}") -> str:
    """A page of the cases citing the case (see mobile_citing.Citing.page),
    ten to a page."""
    asked_for = json.loads(asked)
    citing = _citing_of(ref_json, asked_for.get("first") == LOOK_AGAIN)
    new_scholar_request(_app.fetcher())
    return json.dumps(citing.page(asked_for))


def citing_warnings(ref_json: str, again: bool = False, sink=None) -> str:
    """What the citing cases say became of the case, given to
    ``sink.rows(json)`` as each source answers (see mobile_citing.Citing.said)
    and answered when all have; asked for once the list's first page is in."""
    citing = _citing_of(ref_json)
    citing.warnings(bool(again), lambda said: sink is not None
                    and sink.rows(json.dumps(said)))
    return json.dumps(citing.said())


# ---------------------------------------------------------------------------
# A case's scan
# ---------------------------------------------------------------------------

def _pdf_file(url: str) -> str:
    """The path of the PDF at *url*, downloaded unless it was before; "" where
    there is none."""
    plain = url.partition("#")[0]
    kept = scan_cache_path(plain)
    own = _own_pdf_path(plain)
    for path in filter(None, (kept, own)):
        if path.is_file():
            return str(path)
    got = shared_pdf_bytes(plain, client=_app.client())
    if not got:
        return ""
    if kept is not None and kept.is_file():
        return str(kept)
    own.parent.mkdir(parents=True, exist_ok=True)
    part = own.with_suffix(f".{threading.get_ident()}.part")
    part.write_bytes(got[0])
    os.replace(part, own)
    return str(own)


def _some_pages(url: str) -> str:
    """The path of the few pages of a PDF that *url* names by themselves (a
    conference report's, of a day of the Congressional Record's 300), or of
    one of the page images it names, or ""."""
    if "&pages=" not in url and not re.search(r"\.jpe?g($|#)", url):
        return ""
    path = _own_pdf_path(url)
    if not path.is_file():
        data = leghist_fetch.linked_pages(url)
        if not data:
            if "congress.gov/" in url:
                # A volume of hundreds of megabytes, or no PDF at all.
                raise OSError("The page could not be had from Congress.gov. "
                              "Try again in a moment.")
            return ""
        path.parent.mkdir(parents=True, exist_ok=True)
        part = path.with_suffix(f".{threading.get_ident()}.part")
        part.write_bytes(data)
        os.replace(part, path)
    return str(path)


def _scan_answer(ref: dict, item: dict, url: str) -> dict:
    path = _pdf_file(url)
    if not path:
        return {"error": "The scan could not be downloaded."}
    item = scan_names.scan_citation_item(item, url)
    printed = item.get("_us_reports_cite") or item.get("_scan_cite") or ""
    page = pdf_link_page_index(url)
    if ref.get("pin") and printed:
        page = scan_names.scan_page_for_pin(
            printed, str(ref["pin"]), str(ref.get("cite") or ""),
            url=url) or page
    known = _described(ref, item)
    return {"path": path, "url": url, "page": page, "ref": known,
            "key": case_key(known), **_citation_pieces(
                item if printed else
                {**item, "_scan_cite": west_cite(item.get("citation"))})}


def case_scan(ref_json: str, listener=None) -> str:
    """The scan of a case: the ``path`` of its PDF, the ``page`` to open at
    (from 0) and its ``title``; or ``error``."""
    ref = json.loads(ref_json)
    key = case_key(ref)
    if ref.get("citing") and not ref.get("pin"):
        # Its text, if that has been read, says what page the words are on.
        text = kept_files.kept("text", key) or {}
        if text.get("cited_pages"):
            ref["pin"] = _where_citing(ref, text)[1]
    kept = kept_files.kept("scan", key)
    with reporting_to(_Watch(listener)):
        try:
            if ref.get("pdf"):
                item = _known_item(ref)
                item["court_id"] = SCOTUS_COURT_ID
                return json.dumps(_scan_answer(ref, item, ref["pdf"]))
            if kept and kept.get("url"):
                answer = _scan_answer(ref, kept["item"], kept["url"])
                if "error" not in answer:
                    return json.dumps(answer)
            item = _known_item(ref)
            cite = (item.get("citation") or [""])[0]
            if cite:
                known = item if item.get("cluster_id") else None
                item = {**item, **{k: v for k, v in
                                   case_records.cited_case_item(
                                       _app.client(), cite,
                                       item.get("caseName", ""), known=known,
                                       year=str(ref.get("year") or "")).items()
                                   if v}}
            url = scan_finder.find_scan(
                _app.client(), item, opinions=_app.get, scholar=lambda: None)
        except Exception as exc:
            print(f"[scan] {type(exc).__name__}: {exc}")
            return json.dumps({"error": _trouble(exc)})
        if not url:
            mates = item.get("_page_mate_opinions") or []
            if mates:
                names = [case_law_files.case_law_opinion_name(m) or m.name
                         for m in mates[:12]]
                return json.dumps({"error": f"{len(mates)} cases begin on "
                                   "that page: " + "; ".join(
                                       filter(None, names)) + "."})
            return json.dumps({"error": "No scan of this case was found."})
        try:
            answer = _scan_answer(ref, item, url)
        except Exception as exc:
            print(f"[scan] {type(exc).__name__}: {exc}")
            return json.dumps({"error": _trouble(exc)})
        if "error" not in answer:
            for name in {key, answer["key"]}:
                kept_files.keep("scan", name, {"url": url, "item": {
                    k: v for k, v in item.items()
                    if isinstance(v, (str, int)) or k == "citation"}})
    return json.dumps(answer)


def _own_pdf_path(url: str) -> Path:
    name = hashlib.sha1(url.encode()).hexdigest()
    return kept_files.FOLDER / "pdf" / f"{name}.pdf"


def kept_scan(url: str) -> str:
    """The path of the scan at *url* that :func:`keep_scan` was given, or
    ""."""
    path = _own_pdf_path(url)
    return str(path) if path.is_file() else ""


def keep_scan(url: str, path: str) -> str:
    """Takes the file at *path*, which a web view fetched from *url*, and
    answers with where it is kept; "" for one that is no PDF."""
    got = Path(path)
    try:
        with got.open("rb") as file:
            if not file.read(1024).lstrip().startswith(b"%PDF"):
                return ""
        own = _own_pdf_path(url)
        own.parent.mkdir(parents=True, exist_ok=True)
        os.replace(got, own)
        return str(own)
    except OSError as exc:
        print(f"[pdf] {exc}")
        return ""


def word_document(html: str, title: str, path: str) -> None:
    """Writes what a reader shows as a Word document at *path*."""
    from word_file import write_docx
    write_docx(html, title, path)


def pdf(url: str, listener=None) -> str:
    """Any other PDF: ``path`` and ``page``, or ``error``."""
    with reporting_to(_Watch(listener)):
        try:
            path = _some_pages(url)
            if path:
                first = re.search(r"&pages=(\d+)-", url)
                page = (pdf_link_page_index(url) + 1 - int(first.group(1))
                        if first else 0)
                return json.dumps({"path": path, "url": url,
                                   "page": max(0, page)})
            path = _pdf_file(url)
        except Exception as exc:
            print(f"[pdf] {type(exc).__name__}: {exc}")
            return json.dumps({"error": _trouble(exc)})
    if not path:
        return json.dumps({"error": "That file could not be downloaded."})
    return json.dumps({"path": path, "url": url,
                       "page": pdf_link_page_index(url)})


def _trouble(exc: Exception) -> str:
    """What to tell the reader of a request that failed."""
    kind = type(exc).__name__
    status = re.search(r"\b(403|404|429|5\d\d)\b(?= (?:Client|Server) Error)",
                       str(exc))
    if status:
        said = {"403": "The site does not answer this app.",
                "404": "The site has no such page.",
                "429": "The site is asked too often just now. Try again in a "
                       "few minutes."}
        return said.get(status.group(1), "The site is having trouble. Try "
                        "again in a while.")
    if "Timeout" in kind:
        return "The site took too long to answer. Try again in a moment."
    if "Connection" in kind or "SSL" in kind:
        return "Couldn't connect. Check your internet connection."
    return str(exc) or kind


# ---------------------------------------------------------------------------
# Statutes, regulations, rules and the Constitution
# ---------------------------------------------------------------------------

def statute(kind: str, spec: str) -> str:
    """A section: ``html``, ``target`` (the paragraph the citation pins),
    ``label``, ``crumbs`` and where it is from; or ``error``.  The law as it
    now is, or with no connection as it was when last read."""
    source = STATUTE_SOURCES[kind]
    title, section, subs = (spec.split(":", 1)[0],
                            *(spec.split(":", 1)[1].rsplit(":", 1)
                              + [""])[:2])
    key = f"statute:{kind}:{title}:{section}"
    try:
        doc = source.load_section(title, section)
    except LookupError:
        return json.dumps({"error": "No such provision was found: "
                           f"{source.spec_label(spec)}.", "browse":
                           browser_links.browser_url((kind, spec))})
    except Exception as exc:
        kept = kept_files.kept("statute", key)
        if kept:
            when = time.strftime("%B %d, %Y", time.localtime(kept["kept_at"]))
            kept["source_note"] = (f"Saved copy, read {when}: the source "
                                   "could not be reached")
            return json.dumps(kept)
        return json.dumps({"error": _trouble(exc), "browse":
                           browser_links.browser_url((kind, spec))})
    html, target = statute_html(doc, tuple(subs.split(",")))
    crumbs = [[f"{kind}|{granule}", crumb_label(label)]
              for granule, label in getattr(doc, "crumbs", None) or []]
    answer = {"key": key, "kind": kind, "spec": f"{title}:{section}:",
              "html": html, "target": target, "label": doc.label,
              "heading": getattr(doc, "heading", "") or next(
                  (text for kind_, _in, text in
                   (para[:3] for para in doc.paras) if kind_ == "sechead"),
                  ""), "crumbs": crumbs,
              "url": doc.url, "source": doc.source_name,
              "source_note": doc.source_note,
              "cite": doc.bluebook_cite()}
    kept_files.keep("statute", key, {**answer, "target": ""})
    return json.dumps(answer)


def neighbors(kind: str, spec: str) -> str:
    """The specs of the sections before and after one, "" for none."""
    title, _, rest = spec.partition(":")
    section = rest.rsplit(":", 1)[0]
    try:
        pair = STATUTE_SOURCES[kind].load_section(title, section).neighbors()
    except Exception as exc:
        print(f"[statute] neighbors: {exc}")
        pair = (None, None)
    return json.dumps([f"{at[0]}:{at[1]}:" if at else "" for at in pair])


_units: dict = {}


def unit(address: str, here: str = "") -> str:
    """The table of contents of a unit of the Code, the C.F.R. or a set of
    rules: *address* is "kind|granule", or "kind|granule|index" for the
    index-th entry of another's; *here* is the section it was reached from."""
    kind, granule, *index = address.split("|")
    source = STATUTE_SOURCES[kind]
    try:
        found = _units.get((kind, granule)) or source.load_unit(granule)
        if index:
            entry = found.entries[int(index[0])]
            found = source.open_unit_entry(entry, found)
        _units[(kind, found.granule)] = found
    except Exception as exc:
        return json.dumps({"error": _trouble(exc)})
    return json.dumps({
        "html": unit_html(found, here), "label": found.label,
        "heading": found.heading, "url": found.url, "address":
        f"{kind}|{found.granule}",
        "crumbs": [[f"{kind}|{g}", crumb_label(label)]
                   for g, label in found.crumbs]})


# ---------------------------------------------------------------------------
# The Supreme Court's latest
# ---------------------------------------------------------------------------

def _listed_name(name: str) -> tuple:
    """``(name, docket, by)`` of a case as the Court's homepage may list it:
    "FCC v. Brown (26A476) (Per Curiam)"."""
    name, per_curiam = re.subn(r"\s*\(per curiam\)", "", name, flags=re.I)
    m = re.fullmatch(r"(.*\S)\s*\((\d\d(?:A|-)\d+)\)", name.strip())
    return (*(m.groups() if m else (name.strip(), "")),
            "Per curiam" if per_curiam else "")


def _slip_ref(name: str, url: str, date: str, docket: str,
              citation: str = "") -> dict:
    cite = normalized_us_cite(citation or "")
    name, own_docket, _by = _listed_name(name)
    docket = docket or own_docket
    return {key: value for key, value in {
        "name": abbreviate_case_name(name), "pdf": url, "date": date,
        "year": date[:4], "docket": docket, "court": SCOTUS_COURT_ID,
        "cite": cite}.items() if value}


def _slip_row(name: str, url: str, date: str, docket: str, citation: str = "",
              about: str = "", by: str = "") -> dict:
    ref = _slip_ref(name, url, date, docket, citation)
    by = by or _listed_name(name)[2]
    detail = " · ".join(filter(None, (
        scotus_recent.display_date(date),
        ref.get("cite") or (f"No. {ref['docket']}" if ref.get("docket")
                            else ""), by)))
    return _row(ref, detail, snippet=about)


def recent_opinions(kept: bool = False) -> str:
    """``opinions`` and ``orders`` (opinions relating to orders), each the
    Supreme Court's latest first; or ``error``.  *kept*: as they were when
    last asked for, "" if they never were."""
    if kept:
        answer = kept_files.kept("recent", "latest")
        return json.dumps(answer) if answer else ""
    try:
        decisions, merits, orders = scotus_recent.latest_opinions()
    except Exception as exc:
        return json.dumps({"error": _trouble(exc)})
    # The homepage may give a docket number only in the name, where the
    # desktop's list does not look for it: one case then comes from both.
    reported = {m.docket for m in merits if m.docket and m.opinion_url}
    rows = [_slip_row(d.name, d.opinion_url, scotus_recent.iso_date(d.date),
                      d.docket, about=d.description)
            for d in decisions if d.opinion_url
            and _listed_name(d.name)[1] not in reported]
    rows += [_slip_row(m.name, m.opinion_url, m.date, m.docket, m.citation,
                       m.description, scotus_recent.author_label(m.author))
             for m in merits if m.opinion_url]
    on_orders = [
        _slip_row(o.name, o.opinion_url, o.date, o.docket, o.citation,
                  by=", ".join(map(scotus_recent.author_label, o.authors)))
        for o in orders if o.opinion_url]
    rows.sort(key=lambda row: row["ref"].get("date", ""), reverse=True)
    if not rows and not on_orders:
        return json.dumps({"error": "The Supreme Court's site could not be "
                           "reached."})
    answer = {"opinions": rows, "orders": on_orders}
    kept_files.keep("recent", "latest", answer)
    return json.dumps(answer)


def term_opinions(term: int) -> str:
    """Every opinion of the Court of October Term *term*, the latest
    first."""
    try:
        found = scotus_recent.fetch_term_opinions(int(term),
                                                  scotus_recent.MERITS)
    except Exception as exc:
        return json.dumps({"error": _trouble(exc)})
    found = sorted((row for row in found if row.opinion_url),
                   key=lambda row: row.date, reverse=True)
    return json.dumps({"opinions": [
        _slip_row(m.name, m.opinion_url, m.date, m.docket, m.citation,
                  m.description, scotus_recent.author_label(m.author))
        for m in found]})


def current_term() -> int:
    return scotus_recent.current_term()


# The Court's bound volumes run to hundreds of megabytes, and an opinion is
# cut out of one with PDFium, which this app does not carry: its other scans
# of the same pages are used.
us_reports_pdf.extract_citation = lambda _cite: None
us_reports_pdf.has_volume = lambda _vol: False
# Nor, without PDFium, are the Court's preliminary prints stripped of their
# covers and watermarks: a scan is shown as it was published.
pdf_fetch.clean_reporter_pdf = lambda data, keep_cover=False: data
