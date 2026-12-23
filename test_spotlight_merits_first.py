"""Spotlight leads a Supreme Court case with its merits opinion.

A caption search for a Supreme Court case brings back a family of writings
under that caption — the merits opinion, and the orders issued along the way:
the grant of certiorari, a stay (sometimes with a dissent), argument and
briefing motions, a recall of the judgment.  Google Scholar lists them in its
own relevance order, and neither that order nor Scholar's citation counts put
the merits opinion first reliably: a stay with a dissent can be cited far
more than a merits opinion only months old.  The fixtures below are Scholar's
own rows for these cases (September 2026).

The saved-opinion database and CourtListener answer too, often before Scholar,
and a Spotlight row never moves once it is shown; their Supreme Court rows are
held until Scholar's merits-first page is up.
"""

import pathlib
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import patch

import spotlight_search
from case_search import cl_name_search
from search_ranking import (
    looks_like_scotus_order,
    rank_scholar_spotlight_results,
    saved_merits_first,
    SAVED_SCOTUS_OPINION_BYTES,
    SPOTLIGHT_SCOTUS_HOLD_MS,
)
from google_scholar import ScholarResult
from spotlight_fakes import (
    FakeScholar,
    make_rows,
    make_search,
    scholar_page,
)


def row(title, source, snippet, cited_by=0, case="1"):
    return ScholarResult(
        title=title,
        url=f"https://scholar.google.com/scholar_case?case={case}",
        source=f"{source} - Google Scholar",
        snippet=snippet,
        cited_by=cited_by,
    )


def ids(results):
    return [r.url.rsplit("=", 1)[1] for r in results]


SLAUGHTER_STAY = (
    "On top of granting certiorari before judgment in this case, the Court "
    "today issues a stay enabling the President to immediately discharge, "
    "without any cause, a member of the Federal Trade Commission.")
SLAUGHTER_MERITS = (
    "Soon after President Trump began his second term in January 2025, he "
    "fired the FTC's two Democratic appointees, Rebecca Slaughter and "
    "Alvaro Bedoya. He did not")
WOLFORD_MERITS = (
    "For years, the State of Hawaii made it almost impossible to obtain a "
    "license to carry a firearm. Four years ago, however, this Court held in "
    "New York State Rifle & Pistol Assn., Inc …")
PUNG_MERITS = (
    "The Pung family owed $2,241.93 in real-property taxes, so local tax "
    "authorities in Isabella County, Michigan, initiated foreclosure "
    "proceedings and sold the Pung home")


class OrderSnippetTests(unittest.TestCase):
    """What gives an order away in a Scholar snippet."""

    ORDERS = [
        # The Supreme Court Reporter's heading: a bare date, no "Argued".
        "145 S.Ct. 434 (2024). LOUISIANA, Appellant, v. Phillip CALLAIS, et "
        "al. No. 24-109. Supreme Court of United States. November 4, 2024. "
        "Appeals from the United States District Court for …",
        "LOUISIANA, v. PHILLIP CALLAIS, ET AL. Nos. 24-109, 24-110. Supreme "
        "Court of the United States. May 6, 2026. The motion …",
        "146 S.Ct. 1438 (2026). Jason WOLFORD, et al., Petitioners, v. Anne "
        "E. LOPEZ. No. 24-1046. Supreme Court of United States. January …",
        # The order's own words.
        "IT IS ORDERED that the July 17, 2025 order of the United States "
        "District Court for the District of Columbia is hereby stayed",
        "Motion of Press Robinson, et al. to strike supplemental brief of "
        "Nancy Landry, Secretary of State of Louisiana denied.",
        "The motion of Press Robinson, et al. to strike the supplemental "
        "brief of Nancy Landry is denied.",
        "The parties is directed to file supplemental briefs addressing the "
        "following question",
        "Donald J. TRUMP, Applicant, v. UNITED STATES … Application for stay "
        "presented to The Chief Justice referred by him to the Court.",
        "Petition for writ of certiorari denied.",
        "The judgment is vacated, and the case is remanded for further "
        "consideration in light of Loper Bright Enterprises v. Raimondo.",
        "JUSTICE SOTOMAYOR, dissenting from the denial of certiorari.",
        # A dissent from an order.
        SLAUGHTER_STAY,
        "I respectfully dissent from the Court's decision to set these "
        "consolidated cases for reargument.",
    ]

    MERITS = [
        SLAUGHTER_MERITS,
        WOLFORD_MERITS,
        PUNG_MERITS,
        "1139 The parties originally briefed and argued this suit last Term, "
        "and their arguments at that time highlighted problems in the "
        "existing body of § 2 case law.",
        "Plaintiffs (respondents here)—individuals, organizations, and "
        "States—filed three separate suits to enjoin the implementation",
        # The Reporter's heading of an opinion: "Argued … Decided …".
        "144 S.Ct. 1889 (2024). UNITED STATES, Petitioner v. Zackey RAHIMI. "
        "No. 22-915. Supreme Court of United States. Argued November 7, "
        "2023. Decided June 21, 2024.",
        "No. 23-6573. Supreme Court of United States. Decided January 21, "
        "2025.",
        # A per curiam is an opinion, whatever else its snippet says.
        "PER CURIAM. The application for stay is granted.",
        "",
    ]

    def test_orders(self):
        for snippet in self.ORDERS:
            with self.subTest(snippet=snippet[:50]):
                self.assertTrue(looks_like_scotus_order(snippet))

    def test_opinions(self):
        for snippet in self.MERITS:
            with self.subTest(snippet=snippet[:50]):
                self.assertFalse(looks_like_scotus_order(snippet))


class ScholarMeritsFirstTests(unittest.TestCase):
    def test_a_recent_merits_opinion_beats_a_more_cited_stay_of_an_earlier_year(self):
        # The old ranking compared citation counts within one year only, so
        # the 2025 stay (with its dissent, cited 214 times) led the 2026
        # merits opinion (29).
        results = [
            row("Trump v. Slaughter",
                "146 S. Ct. 18, 222 L. Ed. 2d 1233 - Supreme Court, 2025",
                SLAUGHTER_STAY, 214, "stay"),
            row("Trump v. Slaughter", "Supreme Court, 2025",
                "IT IS ORDERED that the July 17, 2025 order of the United "
                "States District Court is hereby stayed", 0, "order"),
            row("Trump v. Slaughter", "Supreme Court, 2026",
                SLAUGHTER_MERITS, 29, "merits"),
        ]
        ranked = rank_scholar_spotlight_results(
            "Trump v. Slaughter", results, 8)
        self.assertEqual(ids(ranked), ["merits", "stay", "order"])

    def test_the_merits_opinion_leads_the_decisions_below_it(self):
        results = [
            row("Wolford v. Lopez",
                "116 F. 4th 959 - Court of Appeals, 9th Circuit, 2024",
                "Argued and Submitted April 11, 2024 San Francisco", 101,
                "ca9"),
            row("Wolford v. Lopez",
                "146 S. Ct. 2032, 609 US __ - Supreme Court, 2026",
                WOLFORD_MERITS, 28, "merits"),
            row("Wolford v. Lopez",
                "146 S. Ct. 79, 222 L. Ed. 2d 1241 - Supreme Court, 2025",
                "146 S.Ct. 79 (2025). Jason WOLFORD, et al., petitioners, v. "
                "Anne E. LOPEZ. No. 24-1046. Supreme Court of United States. "
                "October 3, 2025 …", 44, "cert"),
            row("Wolford v. Lopez",
                "686 F. Supp. 3d 1034 - Dist. Court, D. Hawaii, 2023",
                "On June 2, 2023, Hawai`i Governor Josh Green signed", 17,
                "dhaw"),
        ]
        ranked = rank_scholar_spotlight_results(
            "Wolford v. Lopez", results, 8)
        self.assertEqual(ids(ranked), ["merits", "ca9", "cert", "dhaw"])

    def test_it_leads_them_through_the_captions_abbreviations(self):
        results = [
            row("Bost v. Illinois State Board of Elections",
                "Court of Appeals, 7th Circuit, 2024",
                "In Illinois, voters can cast their ballots by mail", 0,
                "ca7a"),
            row("Bost v. Illinois State Board of Elections",
                "Court of Appeals, 7th Circuit, 2023",
                "Illinois law allows mail-in ballots postmarked on", 0,
                "ca7b"),
            row("Bost v. Illinois State Bd. of Elections",
                "146 S. Ct. 513, 607 US 71, 223 L. Ed. 2d 357 - Supreme "
                "Court, 2026",
                "Here, Congressman Bost has not alleged that Illinois", 103,
                "merits"),
        ]
        ranked = rank_scholar_spotlight_results(
            "Bost v. Illinois State Board of Elections", results, 8)
        self.assertEqual(ids(ranked), ["merits", "ca7a", "ca7b"])

    def test_a_writing_listed_twice_is_shown_once(self):
        # Scholar lists the slip opinion and the reported one separately.
        results = [
            row("Pung v. ISABELLA COUNTY, MICHIGAN",
                "146 S. Ct. 1964, 609 US __ - Supreme Court, 2026",
                PUNG_MERITS, 12, "reported"),
            row("Pung v. ISABELLA COUNTY", "Supreme Court, 2026",
                PUNG_MERITS, 0, "slip"),
            row("Pung v. ISABELLA COUNTY", "Supreme Court, 2025",
                "MICHAEL PUNG, v. ISABELLA COUNTY, MICHIGAN. No. 25-95. "
                "Supreme Court of the United States. October 3, 2025. The "
                "petition for a writ of certiorari are granted.", 0,
                "cert"),
        ]
        ranked = rank_scholar_spotlight_results(
            "Pung v. Isabella County", results, 8)
        self.assertEqual(ids(ranked), ["reported", "cert"])

    def test_the_reported_listing_is_the_one_kept(self):
        results = [
            row("Pung v. ISABELLA COUNTY", "Supreme Court, 2026",
                PUNG_MERITS, 0, "slip"),
            row("Pung v. ISABELLA COUNTY, MICHIGAN",
                "146 S. Ct. 1964, 609 US __ - Supreme Court, 2026",
                PUNG_MERITS, 12, "reported"),
        ]
        ranked = rank_scholar_spotlight_results(
            "Pung v. Isabella County", results, 8)
        self.assertEqual(ids(ranked), ["reported"])

    def test_several_cases_under_one_caption_keep_scholars_order(self):
        # One caption, several cases: the newest writing is not "the" merits
        # opinion, and the 2024 stay writing must not jump the 2023 case.
        results = [
            row("United States v. Texas",
                "599 US 670, 143 S. Ct. 1964 - Supreme Court, 2023",
                "In 2021, the Secretary of Homeland Security promulgated new "
                "immigration-enforcement guidelines", 1208, "2023"),
            row("United States v. Texas",
                "339 US 707, 70 S. Ct. 918 - Supreme Court, 1950",
                "This is a suit by the United States against Texas", 1394,
                "1950"),
            row("United States v. Texas",
                "144 S. Ct. 797, 601 US __ - Supreme Court, 2024",
                "If the Fifth Circuit had issued a stay pending appeal, this "
                "Court would apply the four-factor test", 129, "2024"),
        ]
        ranked = rank_scholar_spotlight_results(
            "United States v. Texas", results, 8)
        self.assertEqual(ids(ranked), ["2023", "1950", "2024"])

    def test_within_a_year_the_most_cited_writing_still_leads(self):
        # An order's concurrence that no pattern gives away: its year's merits
        # opinion, cited far more, still leads.
        results = [
            row("Bush v. Gore", "531 US 1046 - Supreme Court, 2000",
                "Though it is not customary for the Court to issue an "
                "opinion in connection with its grant of a stay, I believe "
                "a brief response is necessary", 300, "stay"),
            row("Bush v. Gore", "531 US 98, 121 S. Ct. 525 - Supreme Court, "
                "2000", "Florida's Supreme Court ordered a manual recount",
                8408, "merits"),
        ]
        ranked = rank_scholar_spotlight_results("Bush v. Gore", results, 8)
        self.assertEqual(ids(ranked), ["merits", "stay"])

    def test_an_older_same_caption_decision_is_not_taken_for_the_one_below(self):
        results = [
            row("Smith v. Jones", "256 F. 3d 1135 - Court of Appeals, 11th "
                "Circuit, 2001", "The plaintiff appeals", 734, "ca11"),
            row("Smith v. Jones", "600 US 1 - Supreme Court, 2023",
                "We granted certiorari to decide", 50, "scotus"),
        ]
        ranked = rank_scholar_spotlight_results("Smith v. Jones", results, 8)
        self.assertEqual(ids(ranked), ["ca11", "scotus"])

    def test_a_case_with_only_orders_is_left_in_scholars_order(self):
        results = [
            row("Doe v. Roe", "Court of Appeals, 9th Circuit, 2025",
                "We review the district court's order", 5, "ca9"),
            row("Doe v. Roe", "Supreme Court, 2026",
                "Petition for writ of certiorari denied.", 0, "denied"),
        ]
        ranked = rank_scholar_spotlight_results("Doe v. Roe", results, 8)
        self.assertEqual(ids(ranked), ["ca9", "denied"])

    def test_the_limit_applies_after_the_merits_opinion_is_moved_up(self):
        results = [
            row("Trump v. Slaughter", "Supreme Court, 2025",
                "IT IS ORDERED that the order is hereby stayed", 0,
                f"order{i}")
            for i in range(3)
        ] + [row("Trump v. Slaughter", "Supreme Court, 2026",
                 SLAUGHTER_MERITS, 29, "merits")]
        ranked = rank_scholar_spotlight_results(
            "Trump v. Slaughter", results, 2)
        self.assertEqual(ids(ranked), ["merits", "order0"])


class SavedMeritsFirstTests(unittest.TestCase):
    """The saved-opinion database knows each writing's stored size."""

    @staticmethod
    def hit(sid, name, year, size, court="scotus"):
        return {"scholar_id": sid, "name": name, "court": court,
                "year": year, "size": size}

    def test_a_saved_order_gives_way_to_the_merits_opinion(self):
        hits = [
            self.hit("order", "Pung v. Isabella Cnty., Michigan", "2026", 949),
            self.hit("merits", "Pung v. Isabella Cnty., Michigan", "2026",
                     27786),
            self.hit("other", "Pung v. Kopke", "2025", 16356, court="ca6"),
        ]
        self.assertEqual([h["scholar_id"] for h in saved_merits_first(hits)],
                         ["merits", "order", "other"])

    def test_two_opinions_of_like_length_are_left_alone(self):
        hits = [
            self.hit("2023", "United States v. Texas", "2023", 60000),
            self.hit("1950", "United States v. Texas", "1950", 90000),
        ]
        self.assertEqual([h["scholar_id"] for h in saved_merits_first(hits)],
                         ["2023", "1950"])

    def test_unknown_sizes_change_nothing(self):
        hits = [self.hit("a", "Roe v. Wade", "1973", 0),
                self.hit("b", "Roe v. Wade", "1973", 0)]
        self.assertEqual([h["scholar_id"] for h in saved_merits_first(hits)],
                         ["a", "b"])

    def test_the_database_reports_each_records_size(self):
        from opinion_db import OpinionDB

        html = (
            '<div id="gs_opinion"><center>ROE v. WADE</center>'
            "<center>410 U.S. 113</center>"
            "<center>Supreme Court of United States.</center>"
            f"<p>{'The Court holds. ' * 200}</p></div>"
        )
        with tempfile.TemporaryDirectory() as directory:
            root = pathlib.Path(directory)
            db = OpinionDB(root / "opinions.jsonl", root / "opinions.db")
            try:
                db.add_opinion(
                    "https://scholar.google.com/scholar_case?case=1", html)
                hit = db.search_names("Roe v. Wade")[0]
            finally:
                db.close()
        self.assertGreater(hit["size"], 100)


class CourtListenerTiebreakTests(unittest.TestCase):
    def test_a_recent_merits_opinion_outranks_an_order_of_its_case(self):
        # Too recent to have been cited: the opinion citing dozens of cases is
        # the merits opinion; the one citing none is an order.
        def item(cluster, cites):
            return {"caseName": "Louisiana v. Callais", "court_id": "scotus",
                    "citeCount": 0, "cluster_id": cluster,
                    "opinions": [{"cites": list(range(cites))}]}

        client = SimpleNamespace(search=lambda *a, **k: {
            "results": [item("order", 0), item("merits", 43)]})
        found = cl_name_search(client, "Louisiana v. Callais", "scotus",
                                limit=2)
        self.assertEqual([it["cluster_id"] for it in found],
                         ["merits", "order"])


# ---------------------------------------------------------------------------
# Rows that need not wait: names are what the reader is waiting for
# ---------------------------------------------------------------------------

def cl_item(name, date, cites=0, cited=0, court="scotus"):
    return {"caseName": name, "court_id": court, "dateFiled": date,
            "citeCount": cited, "opinions": [{"cites": list(range(cites))}]}


class LoneOpinionTests(unittest.TestCase):
    """A CourtListener Supreme Court hit that is plainly the one opinion
    under its caption is shown without waiting for Scholar."""

    def lone(self, *items):
        from case_search import cl_lone_scotus_opinions
        found = cl_lone_scotus_opinions(items)
        return [it["dateFiled"] for it in items if id(it) in found]

    def test_the_one_opinion_beside_its_orders(self):
        # Zivotofsky v. Kerry as CourtListener answers: the decision, held
        # twice, and the grant of certiorari.
        self.assertEqual(self.lone(
            cl_item("Zivotofsky v. Kerry", "2015-06-08", cites=45),
            cl_item("Zivotofsky v. Kerry", "2014-04-21"),
            cl_item("Zivotofsky v. Kerry", "2015-06-08", cites=43, cited=149)),
            ["2015-06-08", "2015-06-08"])

    def test_an_old_opinion_is_known_by_the_cases_citing_it(self):
        # A search answer lists no cases an old opinion cites; the 1969
        # order in Miranda (396 U.S. 868) is cited by 49 itself.
        self.assertEqual(self.lone(
            cl_item("Miranda v. Arizona", "1969-10-13", cited=49),
            cl_item("Miranda v. Arizona", "1966-06-13", cited=58794)),
            ["1966-06-13"])

    def test_two_opinions_under_a_caption_are_scholars_to_order(self):
        # A stay with a dissent, and the merits opinion after it.
        self.assertEqual(self.lone(
            cl_item("Trump v. Slaughter", "2025-09-22", cites=14, cited=30),
            cl_item("Trump v. Slaughter", "2026-06-29", cites=40)), [])

    def test_other_courts_and_undated_hits_are_not_its_business(self):
        self.assertEqual(self.lone(
            cl_item("United States v. Chatrie", "2024-07-09", cites=60,
                    court="ca4"),
            cl_item("Chatrie v. United States", "", cites=60)), [])

    def test_a_second_writing_arriving_later_waits(self):
        from case_search import cl_rows_as_they_come
        merits = cl_item("Trump v. Slaughter", "2026-06-29", cites=40)
        stay = cl_item("Trump v. Slaughter", "2025-09-22", cites=14, cited=30)
        other = cl_item("Slaughter v. Trump", "2025-07-17", cites=30,
                        court="dcd")
        rows = list(cl_rows_as_they_come([
            [("exact", merits)],
            [("exact", merits), ("ranked", other), ("scotus", stay)],
        ]))
        self.assertEqual(
            [(bucket, item["dateFiled"], at_once)
             for bucket, item, at_once in rows],
            [("exact", "2026-06-29", True), ("ranked", "2025-07-17", False),
             ("scotus", "2025-09-22", False)])


class RowsAsEachSearchAnswersTests(unittest.TestCase):
    """CourtListener's as-captioned matches are handed over as each of its
    searches answers; the filtered whole is what it always was."""

    def test_each_pass_hands_over_its_captioned_matches(self):
        from case_search import cl_name_ranked_search

        def search(q, type="o", court=None, page_size=20, extra=None):
            if court == "scotus":
                return {"results": [
                    cl_item("Tinker v. Des Moines School Dist.", "1969-02-24",
                            cited=9000)]}
            return {"results": [
                cl_item("Tinker v. Des Moines School Dist.", "1969-02-24",
                        cited=9000),
                cl_item("Tinker v. Colwell", "1904-01-01", cited=400,
                        court="ny")]}

        handed = []
        whole = cl_name_ranked_search(
            SimpleNamespace(search=search), "Tinker v. Des Moines",
            on_pass=handed.append)
        # Three passes (exact, ranked, Supreme Court), one match each.
        self.assertEqual(
            sorted(bucket for batch in handed for bucket, _it in batch),
            ["exact", "ranked", "scotus"])
        self.assertTrue(all(
            it["caseName"].startswith("Tinker v. Des Moines")
            for batch in handed for _bucket, it in batch))
        # …and each is in the whole, which leaves out the one-party match.
        kept = {id(it) for _bucket, it in whole}
        self.assertTrue(all(id(it) in kept
                            for batch in handed for _bucket, it in batch))
        self.assertNotIn("Tinker v. Colwell",
                         [it["caseName"] for _bucket, it in whole])

    def test_the_dropdown_shows_them_as_they_come(self):
        search = make_search("Tinker v. Des Moines", client=object())
        up = []

        def batches(_client, query):
            self.assertEqual(query, "Tinker v. Des Moines")
            for i in (1, 2):
                yield [("ranked", {"caseName": f"Tinker v. School {i}",
                                   "citation": [f"{380 + i} F.2d 988"],
                                   "court_id": "ca8", "dateFiled": "1967"})]
                search.root.run()
                up.append(len(search.view.rows))

        with patch.object(spotlight_search, "cl_name_search_batches",
                          batches), \
                patch.object(search, "_cl_preview", return_value=""):
            search._ask_courtlistener()
        # The first pass's row was up before the second pass answered.
        self.assertEqual(up, [1, 2])


class SavedNamesTests(unittest.TestCase):
    """A saved opinion's row goes up named from its caption; the opinion is
    read afterwards, and the row renamed where its text says otherwise."""

    class DB:
        def __init__(self):
            self.read = []

        def search_names(self, _query, _limit):
            return [{"scholar_id": "7", "court": "scotus", "year": "2023",
                     "name": "David Fox Dubin, Petitioner, v. United States.",
                     "cites": ["599 U.S. 110"]}]

        def get_by_scholar_id(self, sid):
            self.read.append(sid)
            return {"text": "Dubin was convicted. Dubin argues that the "
                            "statute does not reach him. Dubin is right."}

    def test_the_name_comes_without_reading_the_opinion(self):
        from saved_opinion_search import (
            bluebook_saved_opinion_name,
            opinion_db_spotlight_results,
        )
        db = self.DB()
        hits = opinion_db_spotlight_results(
            db, "Dubin v. United States", read_text=False)
        self.assertEqual(db.read, [])
        self.assertEqual([h["name"] for h in hits],
                         ["David Fox Dubin v. United States"])
        # The name as saved rides along, for the reading that follows.
        settled = bluebook_saved_opinion_name(
            db, {**hits[0], "name": hits[0]["stored_name"]})
        self.assertEqual(db.read, ["7"])
        self.assertEqual(settled, "Dubin v. United States")

    def test_the_search_reads_the_opinions_only_after_posting_the_rows(self):
        db = self.DB()
        search = make_search("Dubin v. United States", saved=db)
        read_when_posted = []
        post = search._rows.post
        search._rows.post = lambda fn, *a, **kw: (
            read_when_posted.append((fn.__name__, list(db.read))),
            post(fn, *a, **kw))
        search._ask_saved_opinions(db)
        self.assertEqual(read_when_posted, [
            ("add_after_scholar", []), ("show_status", []),
            ("rename_saved", ["7"])])
        search.root.run()
        search._rows.release_held()
        self.assertEqual(search.view.names(), ["Dubin v. United States"])

    def saved_row(self, rows, add):
        add("opiniondb", "scotus", "David Fox Dubin v. United States",
            "599 U.S. 110", "2023", "Opinion database", None,
            opinion_id="scholar:7")

    def test_a_row_that_is_up_is_renamed_where_it_is(self):
        rows = make_rows()
        rows.add("index", "scotus", "Other v. Another", "1 U.S. 1", "1800",
                 "Supreme Court", None)
        self.saved_row(rows, rows.add)
        rows.rename_saved("scholar:7", "Dubin v. United States")
        self.assertEqual(rows.view.names(),
                         ["Other v. Another", "Dubin v. United States"])
        self.assertEqual(rows.view.rows[1]["case"],
                         ("599 U.S. 110", "Dubin v. United States", "2023"))

    def test_a_row_still_held_for_scholar_is_renamed_in_waiting(self):
        rows = make_rows()
        self.saved_row(rows, rows.add_after_scholar)
        rows.rename_saved("scholar:7", "Dubin v. United States")
        self.assertEqual(rows.view.rows, [])
        rows.release_held()
        self.assertEqual(rows.view.rows[0]["case"],
                         ("599 U.S. 110", "Dubin v. United States", "2023"))


# ---------------------------------------------------------------------------
# The dropdown: Supreme Court rows from other sources wait for Scholar
# ---------------------------------------------------------------------------


def _add(add, bucket, court, name, cite):
    add(bucket, court, name, cite, "2026", "CourtListener", None)


class HeldRowsTests(unittest.TestCase):
    def setUp(self):
        self.rows = make_rows()
        self.view = self.rows.view

    def hold_slaughter(self):
        _add(self.rows.add_after_scholar, "cl", "scotus",
             "Trump v. Slaughter", "606 U.S. 1")

    def test_the_time_limit_releases_them_while_scholar_is_still_out(self):
        self.hold_slaughter()
        self.rows.release_held_late()
        self.assertEqual(len(self.view.rows), 1)

    def test_but_not_ahead_of_rows_scholar_has_already_sent(self):
        # Scholar's page is in and its rows are being put up; its own thread
        # releases the held rows after them.
        self.hold_slaughter()
        self.rows.scholar_returned = True
        self.rows.release_held_late()
        self.assertEqual(self.view.rows, [])
        self.rows.release_held()
        self.assertEqual(len(self.view.rows), 1)

    def test_supreme_court_rows_wait_and_others_do_not(self):
        add = self.rows.add_after_scholar
        _add(add, "opiniondb", "scotus", "Chatrie v. United States",
             "606 U.S. 1")
        _add(add, "cl", "ca4", "United States v. Chatrie", "136 F.4th 100")
        _add(add, "scotus", "scotus", "Trump v. Slaughter", "606 U.S. 90")
        self.assertEqual(self.view.names(), ["United States v. Chatrie"])

        self.rows.release_held()
        self.assertEqual([r["bucket"] for r in self.view.rows],
                         ["cl", "opiniondb", "scotus"])

    def test_once_released_rows_go_straight_up(self):
        self.rows.release_held()
        self.hold_slaughter()
        self.assertEqual(len(self.view.rows), 1)

    def test_releasing_twice_adds_nothing_twice(self):
        self.hold_slaughter()
        self.rows.release_held()
        self.rows.release_held()
        self.assertEqual(len(self.view.rows), 1)

    def test_they_are_up_before_the_phrase_fallback_counts_rows(self):
        # Two held cases of the name: the page is no phrase's answer.
        self.rows.expect(1)
        self.rows.scholar_page = scholar_page(6)
        self.hold_slaughter()
        _add(self.rows.add_after_scholar, "cl", "scotus",
             "Slaughter v. Trump", "607 U.S. 5")
        self.rows.finished()
        self.rows.show_status()
        self.assertEqual(self.view.status, "2 results")


class HoldWiringTests(unittest.TestCase):
    """Who waits for whom, in the searches."""

    def held_after(self, scholar):
        """What is up once *scholar* has answered, a Supreme Court row held
        for it."""
        search = make_search("Trump v. Slaughter", scholar=scholar)
        _add(search._rows.add_after_scholar, "cl", "scotus",
             "Trump v. Slaughter", "999 U.S. 1")
        search._ask_scholar()
        search.root.run()
        return search.view

    def test_scholar_releases_them_however_its_search_ends(self):
        self.assertEqual(len(self.held_after(None).rows), 1)
        self.assertEqual(len(self.held_after(FakeScholar()).rows), 1)

        search = make_search("Trump v. Slaughter", scholar=FakeScholar())
        _add(search._rows.add_after_scholar, "cl", "scotus",
             "Trump v. Slaughter", "999 U.S. 1")
        with patch.object(search, "_scholar_page",
                          side_effect=RuntimeError("blocked")), \
                self.assertRaises(RuntimeError):
            search._ask_scholar()
        search.root.run()
        self.assertEqual(len(search.view.rows), 1)

    def test_they_follow_scholars_own(self):
        merits = row("Trump v. Slaughter", "Supreme Court, 2026",
                     SLAUGHTER_MERITS, case="5")
        view = self.held_after(FakeScholar([merits]))
        self.assertEqual([r["bucket"] for r in view.rows][0], "scholar")

    def test_a_slow_scholar_does_not_keep_them_off_screen(self):
        search = make_search("Trump v. Slaughter")
        with patch.object(spotlight_search.threading, "Thread"), \
                patch.object(spotlight_search.scotus_index, "ready",
                             return_value=False):
            search._start()
        _add(search._rows.add_after_scholar, "cl", "scotus",
             "Trump v. Slaughter", "999 U.S. 1")
        search.root.run()
        self.assertEqual(search.view.rows, [])
        search.root.run(ms=SPOTLIGHT_SCOTUS_HOLD_MS)
        self.assertEqual(len(search.view.rows), 1)
        self.assertLessEqual(SPOTLIGHT_SCOTUS_HOLD_MS, 8000)

    def test_courtlistener_rows_are_held(self):
        # …all but a hit that is plainly the one opinion under its caption
        # (see cl_lone_scotus_opinions), which has nothing to wait for.
        for at_once, up in ((False, 0), (True, 1)):
            search = make_search("Trump v. Slaughter")
            with patch.object(search, "_cl_preview", return_value=""):
                search._add_courtlistener("scotus", {
                    "caseName": "Trump v. Slaughter", "court_id": "scotus",
                    "citation": ["606 U.S. 1"], "dateFiled": "2026-05-01",
                }, at_once)
                search.root.run()
            self.assertEqual(len(search.view.rows), up)

    def test_a_saved_merits_opinion_is_shown_at_once(self):
        for size, up in ((SAVED_SCOTUS_OPINION_BYTES, 1),
                         (SAVED_SCOTUS_OPINION_BYTES - 1, 0)):
            search = make_search("Trump v. Slaughter")
            search._add_saved_opinion(None, {
                "name": "Trump v. Slaughter", "court": "scotus",
                "year": "2026", "cites": ["606 U.S. 1"], "scholar_id": "5",
                "size": size})
            search.root.run()
            self.assertEqual(len(search.view.rows), up)
        self.assertGreater(SAVED_SCOTUS_OPINION_BYTES, 8_000)


if __name__ == "__main__":
    unittest.main()
