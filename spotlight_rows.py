"""Which cases a Spotlight search shows, and in what order.

Several sources answer one search, each in its own time.
:class:`SpotlightRows` takes what each finds and decides whether it is a new
case or one already up, whether there is room for it, whether it must wait for
Google Scholar's, and what the status line says meanwhile. A row never moves
once it is shown: a result the reader is reaching for must not slide to a
different rank because a slower source finally answered.

Everything here runs on the Tk thread but where it says otherwise.
"""

from __future__ import annotations

import threading
import tkinter as tk

from case_matching import case_signature, same_case, scholar_result_identity
from case_records import court_for_citation
from court_hints import (
    SCOTUS_COURT_ID,
    scholar_source_to_court_id,
    scholar_source_year,
)
from scholar_cases import scholar_result_cite
from search_ranking import BUCKET_CAPS, prefer_source, spotlight_phrase_page
from spotlight_list import one_line
from spotlight_view import badge_color, badge_text, detail_text

#: The most rows shown, a phrase's page of them aside.
MAX_ROWS = 10
_NAME_CHARS = 80
_SNIPPET_CHARS = 150


def _short_name(name: str) -> str:
    return name[:_NAME_CHARS] + ("…" if len(name) > _NAME_CHARS else "")


def _short_snippet(text: str) -> str:
    text = one_line(text)
    if len(text) > _SNIPPET_CHARS:
        text = text[:_SNIPPET_CHARS].rstrip() + "…"
    return text


class SpotlightRows:
    """The rows one search puts up on *view* (a
    :class:`spotlight_view.ResultsView`).

    ``kind`` is how the query reads (see search_ranking.spotlight_query_kind)
    and ``is_citation`` whether it holds a reporter citation.  ``current()``
    says, on any thread, whether this is still the search on screen;
    ``client`` is a CourtListener client or None, and ``opener(result,
    cite)`` gives what clicking a Google Scholar result does.
    ``scholar_block()`` is how Google is blocking this network, or None
    (ScholarAccess.block)."""

    def __init__(self, root: tk.Misc, view, *, kind: str, is_citation: bool,
                 searching: str, current, client, opener,
                 scholar_block=lambda: None) -> None:
        self._root = root
        self._view = view
        self._kind = kind
        self._is_citation = is_citation
        self._searching = searching
        self._current = current
        self._client = client
        self._opener = opener
        self._scholar_block = scholar_block

        # One entry per case shown: its signature, the bucket it came from and
        # its row, so a preferred source can take the row over; and how many
        # each source or court tier has shown.
        self._shown: list[dict] = []
        self._counts: dict[str, int] = {}

        self._searches = 0          # how many are running
        self._finished = 0
        self._finish_lock = threading.Lock()

        # Google Scholar's first results page as Scholar itself ranked it,
        # before the name filters run over it: what the query is read as a
        # phrase against.  Set by Scholar's thread, with the three after it.
        self.scholar_page: list = []
        # Its page is in, its rows on their way.
        self.scholar_returned = False
        # The words Scholar searched instead of the query, when the query
        # found nothing there and it said "Did you mean …".
        self.scholar_suggested = ""
        # Scholar's first result is among the rows its name pass put up.
        self.scholar_top_listed = False
        # A phrase Scholar had nothing for, answered by CourtListener.
        self.cl_phrase_rows = False

        self._scholar_rows_up = False
        self._phrase_done = False
        self._phrase_added = 0
        # Rows of a case's name put up after the phrase rows: CourtListener's
        # name searches, answering after Scholar's page was read as a phrase.
        self._names_after_phrase = 0

        # Supreme Court rows from the saved opinions and CourtListener wait
        # for Google Scholar.  A Supreme Court case comes back as a family of
        # writings — the merits opinion and the orders around it — and it is
        # Scholar's page, ranked merits-first, that puts them in order.  The
        # database answers at once and CourtListener often before Scholar, and
        # a row never moves once shown, so a saved order or a CourtListener
        # hit would otherwise take the top of the list from the merits
        # opinion.  Their Supreme Court rows are held until Scholar has
        # answered, or for at most SPOTLIGHT_SCOTUS_HOLD_MS, and then follow
        # its rows.  A saved opinion long enough to be a merits opinion is
        # shown at once.
        self._scholar_answered = False
        self._held: list[tuple[tuple, dict]] = []

    # -- from the searches' own threads -----------------------------------

    def post(self, fn, *args, **kw) -> None:
        """Run ``fn(*args, **kw)`` on the Tk thread, after what was posted
        before it.  Any thread."""
        try:
            self._root.after(0, lambda: fn(*args, **kw))
        except (tk.TclError, RuntimeError):     # the app is closing
            pass

    def expect(self, searches: int) -> None:
        """How many searches the status line waits for."""
        self._searches = searches

    def finished(self) -> None:
        """One of the searches is over, whatever it found.  Any thread."""
        with self._finish_lock:
            self._finished += 1

    # -- rows -------------------------------------------------------------

    def add(self, bucket: str, court_id: str, name: str, cite: str, year: str,
            source: str, open_fn, *, opinion_id: str = "", snippet: str = "",
            details=None, also_cites: str = "") -> None:
        """Show a case *source* found, unless it is up already or there is no
        room for it.

        *bucket* is the source or court tier it counts against (see
        BUCKET_CAPS).  *also_cites*: the case's other citations, which it is
        known by but not shown under.  ``details()``, called on a thread of
        its own once the row is up, answers a better snippet, or ``{"snippet":
        …, "name": …}``."""
        if not (self._current() and self._view.exists()):
            return
        # A reverse-caption match carries no name key, so it de-duplicates
        # only by citation and sits beside the as-captioned case rather than
        # being eaten by it.
        sig = case_signature(name, ", ".join(filter(None, (cite, also_cites))),
                             year, court_id,
                             include_name=(bucket != "reversed"),
                             opinion_id=opinion_id)
        for entry in self._shown:
            if same_case(sig, entry["sig"]):
                self._same_again(entry, sig, bucket, cite, year, source,
                                 open_fn, snippet)
                return
        if not self._room_for(bucket):
            return

        # A result that arrives with no court — a Federal Appendix citation
        # answered from case.law, a Scholar hit whose page names none — shows
        # a placeholder now, and its badge is filled in when the court is
        # found.
        resolving = not court_id and bool(cite)
        row = self._view.add(
            "…" if resolving else badge_text(court_id, year), badge_color(court_id),
            _short_name(name), detail_text(cite, source),
            snippet=_short_snippet(snippet), year=year)
        row.update(open_fn=open_fn, bucket=bucket, case=(cite, name, year),
                   # A saved opinion's row, which rename_saved finds by this.
                   saved_id=opinion_id if bucket == "opiniondb" else "")
        if self._phrase_done and bucket != "phrase":
            self._names_after_phrase += 1
        self._shown.append({"sig": sig, "bucket": bucket, "row": row})
        self._count(bucket, 1)
        if resolving:
            self._resolve_court(row, cite, name)
        if details is not None:
            self._load_details(row, bucket, details)

    def _count(self, bucket: str, change: int) -> None:
        if bucket:
            self._counts[bucket] = max(0, self._counts.get(bucket, 0) + change)

    def _room_for(self, bucket: str) -> bool:
        """The overall row limit and the source's own.  Phrase rows are a
        search's page of their own: a case of that name found after them
        (Scholar found none, CourtListener's name searches answering later)
        still has rows of its own beneath them."""
        if bucket and self._counts.get(bucket, 0) >= BUCKET_CAPS.get(bucket,
                                                                     99):
            return False
        phrase_rows = self._counts.get("phrase", 0)
        return (len(self._view.rows)
                - (0 if bucket == "phrase" else phrase_rows)) < MAX_ROWS

    def _same_again(self, entry: dict, sig: dict, bucket: str, cite: str,
                    year: str, source: str, open_fn, snippet: str) -> None:
        """A case already up has been found again.  It takes the row over when
        its source is preferred — a Google Scholar hit is the app's
        first-choice opener, so it replaces a CourtListener row — or is
        dropped; either way the two identities merge, so a later hit
        de-duplicates against every form seen."""
        if prefer_source(bucket, entry["bucket"]):
            self._take_over(entry["row"], cite, year, source, open_fn, snippet)
            if entry["bucket"] != bucket:
                self._count(entry["bucket"], -1)
                self._count(bucket, 1)
            entry["bucket"] = entry["row"]["bucket"] = bucket
        known = entry["sig"]
        known["cites"] |= sig["cites"]
        known["series"] |= sig["series"]
        known["court"] = known["court"] or sig["court"]
        known["opinion_id"] = known.get("opinion_id") or sig.get("opinion_id")

    def _take_over(self, row: dict, cite: str, year: str, source: str,
                   open_fn, snippet: str) -> None:
        """Swap *row*'s opener and re-label its detail line.  Badge and name
        stay — it is the same case, so they already match — and so does its
        place: a row that shifts under the pointer is a misclick waiting to
        happen."""
        row["open_fn"] = open_fn
        # The citation the row now opens by, which resting on it fetches the
        # scan of ahead: a case Scholar has only the citation of opens by the
        # reporter static.case.law has.
        if cite:
            _old_cite, name, old_year = row["case"]
            row["case"] = (cite, name, year or old_year)
        changes = {"detail": detail_text(cite, source), "year": year}
        if snippet:
            changes["snippet"] = snippet
        self._view.update(row, **changes)

    def _resolve_court(self, row: dict, cite: str, name: str) -> None:
        """Fill in a row's court badge once someone can tell us it.  Only the
        badge changes; the row keeps its place."""
        def show(court_id: str, label: str) -> None:
            if self._current():
                self._view.update(row, court=label or badge_text(
                                      court_id, row["case"][2]),
                                  color=badge_color(court_id))

        def run() -> None:
            court_id = label = ""
            try:
                court_id, label = court_for_citation(self._client, cite, name)
            except Exception as exc:
                print(f"[spot-court] lookup failed for {cite!r}: {exc}")
            # Always report back, even on a miss or a failure: the badge is
            # showing a "looking" placeholder, and it must not sit there.
            self.post(show, court_id, label)

        threading.Thread(target=run, daemon=True).start()

    def _load_details(self, row: dict, bucket: str, details) -> None:
        """A CourtListener search hit's snippet is commonly just the party
        names because those are the matched terms.  Once the row is on
        screen, its full opinion is fetched on a worker and that placeholder
        replaced with the first actual prose paragraph.  A bare Scholar
        citation's row is named the same way (see case_law_row_details)."""
        def show(snippet: str, name: str) -> None:
            # Scholar may have taken this duplicate row over while the CL
            # opinion was loading; preserve Scholar's text.
            if not self._current() or row["bucket"] != bucket:
                return
            changes = {}
            if snippet:
                changes["snippet"] = snippet
            if name:
                cite, _old, year = row["case"]
                row["case"] = (cite, name, year)
                changes["name"] = _short_name(name)
            self._view.update(row, **changes)

        def run() -> None:
            try:
                found = details()
            except Exception as exc:
                print(f"[spot-snippet] opinion preview failed: {exc}")
                return
            if not isinstance(found, dict):
                found = {"snippet": found}
            snippet = _short_snippet(found.get("snippet") or "")
            name = one_line(str(found.get("name") or ""))
            if snippet or name:
                self.post(show, snippet, name)

        threading.Thread(target=run, daemon=True).start()

    def rename_saved(self, opinion_id: str, name: str) -> None:
        """Give a saved opinion's row the name its text settles.

        The row went up under the name its caption alone gives, so that it
        need not wait for the opinion to be read (see
        spotlight_search.SpotlightSearch); the text changes one name in
        seventeen — "David Fox Dubin v. United States" to "Dubin v. United
        States", "Trump v. Casa, Inc." to "Trump v. CASA, Inc.".  Only the
        name changes, where the row is: still held for Scholar, or up."""
        if not self._current():
            return
        for i, (args, kw) in enumerate(self._held):
            if args[0] == "opiniondb" and kw.get("opinion_id") == opinion_id:
                self._held[i] = (args[:2] + (name,) + args[3:], kw)
                return
        for row in self._view.rows:
            if row.get("saved_id") == opinion_id:
                cite, _old, year = row["case"]
                row["case"] = (cite, name, year)
                self._view.update(row, name=_short_name(name))
                return

    # -- rows held for Google Scholar -------------------------------------

    def add_after_scholar(self, *args, **kw) -> None:
        """:meth:`add`, holding a Supreme Court row until Scholar's rows are
        up."""
        court_id = args[1]
        if not self._scholar_answered and court_id == SCOTUS_COURT_ID:
            self._held.append((args, kw))
        else:
            self.add(*args, **kw)

    def release_held(self) -> None:
        """Scholar has answered, one way or another: the rows held back for it
        follow its own now."""
        if self._scholar_answered:
            return
        self._scholar_answered = True
        held, self._held = self._held, []
        for args, kw in held:
            self.add(*args, **kw)

    def release_held_late(self) -> None:
        """The hold's time limit.  Once Scholar's page is in, its thread
        releases the held rows after its own; the limit does not cut in ahead
        of them."""
        if not self.scholar_returned:
            self.release_held()

    # -- the query read as a phrase ---------------------------------------

    def show_phrase_page(self, as_phrase: bool = False) -> None:
        """Show Scholar's page as a subject search when the name pass left the
        dropdown empty — see :func:`search_ranking.spotlight_phrase_page` —
        or, *as_phrase*, because the query was read as a phrase from the
        start."""
        if self._phrase_done:
            return
        page = (list(self.scholar_page) if as_phrase
                else spotlight_phrase_page(
                    self.scholar_page, len(self._view.rows),
                    self._is_citation,
                    self.scholar_top_listed and self._kind == "name"))
        if not page:
            return
        self._phrase_done = True
        before = len(self._view.rows)
        for result in page:
            cite = scholar_result_cite(result)
            self.add("phrase", scholar_source_to_court_id(result.source),
                     result.title, cite, scholar_source_year(result.source),
                     "Scholar (phrase match)", self._opener(result, cite),
                     opinion_id=scholar_result_identity(result.url),
                     snippet=result.snippet)
        self._phrase_added = len(self._view.rows) - before

    # -- the status line --------------------------------------------------

    def scholar_rows_up(self) -> None:
        """Scholar's rows are up (posted behind them): only now may its page be
        read as a phrase, the rows counted.  Another source's status may run
        first, with Scholar's search over and its rows still waiting."""
        self._scholar_rows_up = True
        self.show_status()

    def show_status(self) -> None:
        """Say how the search stands; once every source has answered, first
        put up what was waiting for that."""
        if not (self._current() and self._view.exists()):
            return
        if self._finished >= self._searches:
            self.release_held()
            self.show_phrase_page()
            text = self._finished_text(len(self._view.rows))
            # Few results, or none, may only mean that Google Scholar or
            # CourtListener would not be asked, or did not answer.
            block = self._scholar_block()
            if block is not None:
                text = f"{text} — {block.notice}"
            notice = self._client.notice() if self._client else ""
            if notice:
                text = f"{text} — {notice}"
        else:
            # Words that may not be a name: Scholar's page is in, and if its
            # name pass found no case called that, the page is shown now as
            # the phrase's answer, not after CourtListener's slower name
            # searches.
            if self._kind == "either" and self._scholar_rows_up:
                self.show_phrase_page()
            text = self._searching_text(len(self._view.rows))
        self._view.set_status(text)

    def _searching_text(self, n: int) -> str:
        if self._kind == "phrase":
            return (f"{n} results for this phrase so far…" if n
                    else self._searching)
        if self._phrase_added:
            return (f"{n} results for this phrase — still looking for a case "
                    "of that name…")
        return f"{n} results so far…"

    def _finished_text(self, n: int) -> str:
        instead = (f"{n} results — Google Scholar searched "
                   f"“{self.scholar_suggested}” instead")
        if self._kind == "phrase" and n:
            if self.scholar_suggested:
                return instead
            note = ""
            if self.cl_phrase_rows and not self._phrase_added:
                # Google Scholar has none only if it was asked.
                note = (" (CourtListener)" if self._scholar_block()
                        else " (CourtListener — none on Google Scholar)")
            return f"{n} results for this phrase{note}"
        if self._phrase_added and self._names_after_phrase:
            return (f"{n} results — {self._phrase_added} for this phrase, "
                    f"then {self._names_after_phrase} by case name")
        if self._phrase_added:
            return f"No case of that name — {n} results for this phrase"
        if self.scholar_suggested:
            return instead
        return f"{n} results" if n else "No results found"
