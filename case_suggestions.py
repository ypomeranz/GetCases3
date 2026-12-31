"""What Spotlight suggests while a case is being typed, and opening it.

The Supreme Court's cases come from the index that ships with the app
(:mod:`scotus_index`), those opened lately first (:mod:`recent_cases`); after
them come the cases of other courts read before (:mod:`saved_cases`), those of
the courts of appeals (:mod:`appeals_index`) and the states' (:mod:`states_index`).
Everything is in memory: nothing is asked of any site.

A court or a year typed beside the name (:mod:`court_words`) picks among them:
"palsgraf ny", "hadley 1988".
"""

from __future__ import annotations

import threading
from itertools import zip_longest
from typing import Optional, Sequence

import appeals_index
import court_words
import saved_cases
import scotus_index
import states_index
from bluebook_names import normal_case_caption
from cite_forms import respace_reporter_in_cite
from court_hints import SCOTUS_COURT_ID
from scotus_index import fold
from spotlight_view import badge_color, badge_text

#: How many are suggested at once.
MOST = 6


class CaseSuggestions:

    def __init__(self, app) -> None:
        self._app = app
        self._saved: Optional[saved_cases.SavedCases] = None
        #: The Supreme Court's cases opened lately, the latest first.
        self._opened: Sequence[scotus_index.Case] = ()

    def read(self) -> None:
        """Read the names of the cases opened lately and of those in the
        opinion database, off the Tk thread: the database can be busy saving
        one."""
        threading.Thread(target=self._read, daemon=True).start()

    def _read(self) -> None:
        recent: list = []
        saved: list = []
        try:
            self._opened, recent = self._app.recent_cases.by_court()
        except Exception as exc:
            print(f"[spotlight-db] recent cases not read: {exc}")
        try:
            db = self._app.opinions.get()
            if db is not None:
                saved = db.saved_cases()
        except Exception as exc:
            print(f"[spotlight-db] saved cases not read: {exc}")
        self._saved = saved_cases.SavedCases(saved, recent)

    def for_text(self, text: str) -> list:
        """The cases *text* most likely means, best first."""
        reading = court_words.read(text)
        asked = self._as_asked(reading) if reading else []
        if asked and reading.sure:
            return asked
        named = self._named(text)
        if not named and not asked:
            guess = court_words.guess(text)
            return self._as_asked(guess) if guess else []
        if not asked or not named:
            return asked or named
        # "anderson california" is a case of California's, or one it is a
        # party to.  Of each in turn, and first a name with just those words.
        typed = f" {fold(text)}"
        named.sort(key=lambda case: not court_words.is_party(
            case.name, reading.wanted))
        pair = ((named, asked) if court_words.is_party(
                    named[0].name, reading.wanted)
                or any(typed in f" {fold(case.name)}" for case in named)
                else (asked, named))
        both = [case for two in zip_longest(*pair) for case in two if case]
        return list(dict.fromkeys(both))[:MOST]

    def _as_asked(self, reading: court_words.Reading) -> list:
        """The cases of the name in *reading* and of its court and years, or
        those that come nearest to them."""
        for wanted in (reading.wanted, *reading.looser()):
            found = self._named(reading.name, wanted)
            if found:
                return found
        return []

    def _named(self, text: str,
               wanted: Optional[court_words.Wanted] = None) -> list:
        """The cases that *text* is the name or the citation of, only those
        *wanted* if it is given."""
        # Until the index has been read there is nothing to suggest, and
        # typing does not wait for it.
        court = (scotus_index.suggest(text, MOST, self._opened, wanted)
                 if scotus_index.ready() and (
                     wanted is None or wanted.takes_court(SCOTUS_COURT_ID))
                 else [])
        read = self._saved.suggest(text, wanted=wanted) if self._saved else []
        known = {saved_cases.cite_key(cite) for case in read
                 for cite in case.cites}
        appeals = [
            (tier, i, 0, case) for i, (tier, case) in enumerate(
                appeals_index.FILE.ranked(text, MOST, wanted))
            if saved_cases.cite_key(case.cite) not in known]
        states = [
            (tier, i, 1, case) for i, (tier, case) in enumerate(
                states_index.FILE.ranked(text, MOST, wanted))
            if known.isdisjoint(map(saved_cases.cite_key, case.cites))]
        # The closest names first, and of those as close one of each in turn.
        others = [found[-1] for found in sorted(appeals + states)]
        # The Supreme Court's come first, but leave the others a line each.
        room = MOST - len(read) - bool(appeals) - bool(states)
        # Unless what was typed is, to the word, the name of some of the
        # others and of none of the Court's: "smith v smith" is not its
        # Smithers v. Smith.
        typed = " ".join(scotus_index.name_words(text))
        just = [case for case in others if fold(case.name) == typed]
        if just and not any(fold(case.name) == typed for case in court):
            just = just[:MOST // 2]
            return [*read, *just, *court[:room],
                    *(c for c in others if c not in just)][:MOST]
        return [*court[:room], *read, *others][:MOST]

    def row(self, case) -> dict:
        """What the list shows for a case, as SpotlightList.add takes it."""
        if isinstance(case, saved_cases.SavedCase):
            return {
                "court": badge_text(case.court, case.year),
                "color": badge_color(case.court),
                "name": case.name,
                "detail": respace_reporter_in_cite(case.cite),
                "snippet": "Opened before", "year": case.year,
            }
        if isinstance(case, (appeals_index.Case, states_index.Case)):
            return {
                "court": badge_text(case.court, case.year),
                "color": badge_color(case.court),
                "name": case.name, "detail": case.cite, "snippet": "",
                "year": case.year,
            }
        caption = case.caption if case.caption != case.name else ""
        return {
            "court": badge_text(SCOTUS_COURT_ID),
            "color": badge_color(SCOTUS_COURT_ID),
            "name": case.name, "detail": case.full_cite,
            "snippet": ("Opened before" if case in self._opened
                        else normal_case_caption(caption[:110])),
            "year": case.year,
        }

    def open(self, case) -> bool:
        """Open a case suggested: one whose text is saved from the database,
        and any other as its citation typed in full would be.  False where
        its citation is not one the app can open."""
        if isinstance(case, saved_cases.SavedCase) and case.scholar_id:
            self._app.case_opener.saved_opinion(
                self._app.opinions.get(), case.scholar_id, case.cite,
                {"caseName": case.name, "citation": list(case.cites),
                 "dateFiled": f"{case.year}-01-01" if case.year else "",
                 "court_id": case.court})
            return True
        if isinstance(case, states_index.Case):
            return self._app.typed_lookup.open_known(
                case.name, case.cite, case.year)
        return self._app.typed_lookup.open(f"{case.name}, {case.cite}")
