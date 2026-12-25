"""Which of the sources' cases Spotlight shows, where, and who gets to say.

A case comes back from several sources at once.  It is one row, which the
source the app would rather open it from takes over where it stands; each
source has only so much room; and what a search left behind says is ignored.
"""

import threading
import unittest
from unittest import mock

import spotlight_rows
from search_ranking import BUCKET_CAPS
from google_scholar import NetworkBlock
from spotlight_fakes import FakeScholar, make_rows, make_search


def add(rows, bucket, name, cite, *, court="ca9", year="1990", **kw):
    rows.add(bucket, court, name, cite, year, bucket.title(), bucket, **kw)


class SameCaseTests(unittest.TestCase):
    def setUp(self):
        self.rows = make_rows()
        self.view = self.rows.view

    def test_scholar_takes_a_courtlistener_row_over_where_it_stands(self):
        add(self.rows, "ranked", "Smith v. Jones", "900 F.2d 1")
        add(self.rows, "ranked", "Smith v. Brown", "901 F.2d 1")
        add(self.rows, "scholar", "Smith v. Jones", "900 F.2d 1",
            snippet="What Scholar shows")
        self.assertEqual(self.view.names(),
                         ["Smith v. Jones", "Smith v. Brown"])
        row = self.view.rows[0]
        self.assertEqual((row["bucket"], row["open_fn"], row["snippet"]),
                         ("scholar", "scholar", "What Scholar shows"))
        self.assertIn("Scholar", row["detail"])

    def test_but_not_the_other_way_about(self):
        add(self.rows, "scholar", "Smith v. Jones", "900 F.2d 1")
        add(self.rows, "ranked", "Smith v. Jones", "900 F.2d 1")
        row, = self.view.rows
        self.assertEqual(row["open_fn"], "scholar")

    def test_a_row_taken_over_gives_its_room_back(self):
        cap = BUCKET_CAPS["ranked"]
        for i in range(cap + 1):
            add(self.rows, "ranked", f"Alpha{i} v. Beta{i}", f"90{i} F.2d 1")
        self.assertEqual(len(self.view.rows), cap)
        add(self.rows, "scholar", "Alpha0 v. Beta0", "900 F.2d 1")
        add(self.rows, "ranked", "Gamma v. Delta", "950 F.2d 1")
        self.assertEqual(len(self.view.rows), cap + 1)

    def test_a_case_is_known_by_every_citation_seen(self):
        add(self.rows, "index", "Roe v. Wade", "410 U.S. 113", court="scotus",
            year="1973", also_cites="93 S. Ct. 705")
        add(self.rows, "opiniondb", "Jane Roe v. Henry Wade", "93 S. Ct. 705",
            court="scotus", year="1973")
        self.assertEqual(len(self.view.rows), 1)

    def test_no_more_than_ten_rows(self):
        buckets = [b for b in BUCKET_CAPS if b != "phrase"]
        for i in range(4):
            for bucket in buckets:
                add(self.rows, bucket, f"{bucket}{i} v. Other{bucket}{i}",
                    f"{len(bucket) * 40 + buckets.index(bucket)} F.{i + 2}d 1")
        self.assertEqual(len(self.view.rows), spotlight_rows.MAX_ROWS)

    def test_a_search_since_replaced_adds_nothing(self):
        self.rows._current = lambda: False
        add(self.rows, "scholar", "Smith v. Jones", "900 F.2d 1")
        self.assertEqual(self.view.rows, [])


class FilledInLaterTests(unittest.TestCase):
    """What is read once the row is up: its court, its opening paragraph."""

    def setUp(self):
        self.rows = make_rows()
        self.view = self.rows.view
        # Workers run where they are started.
        patcher = mock.patch.object(
            spotlight_rows.threading, "Thread",
            lambda target, daemon: mock.Mock(start=target))
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_a_court_not_known_is_looked_up(self):
        with mock.patch.object(spotlight_rows, "court_for_citation",
                               return_value=("ca2", "")):
            add(self.rows, "scholar", "Smith v. Jones", "900 F.2d 1", court="")
        row, = self.view.rows
        self.assertEqual(row["court"], "…")
        self.rows.root.run()
        self.assertEqual(row["court"], "2d Cir.")

    def test_a_lookup_that_fails_leaves_no_placeholder(self):
        with mock.patch.object(spotlight_rows, "court_for_citation",
                               side_effect=OSError("offline")):
            add(self.rows, "scholar", "Smith v. Jones", "900 F.2d 1", court="")
        self.rows.root.run()
        self.assertEqual(self.view.rows[0]["court"], "?")

    def test_the_opening_paragraph_replaces_the_search_snippet(self):
        add(self.rows, "ranked", "Smith v. Jones", "900 F.2d 1",
            snippet="Smith Jones", details=lambda: "The\n question is  this.")
        self.rows.root.run()
        self.assertEqual(self.view.rows[0]["snippet"], "The question is this.")

    def test_unless_scholar_has_taken_the_row_over_meanwhile(self):
        add(self.rows, "ranked", "Smith v. Jones", "900 F.2d 1",
            details=lambda: "CourtListener's")
        add(self.rows, "scholar", "Smith v. Jones", "900 F.2d 1",
            snippet="Scholar's")
        self.rows.root.run()
        self.assertEqual(self.view.rows[0]["snippet"], "Scholar's")

    def test_a_bare_citations_row_is_named_from_the_record(self):
        add(self.rows, "caselaw", "Palsgraf Case", "248 N.Y. 339", court="ny",
            details=lambda: {"name": "Palsgraf v. Long Island Railroad"})
        self.rows.root.run()
        row, = self.view.rows
        self.assertEqual(row["name"], "Palsgraf v. Long Island Railroad")
        self.assertEqual(row["case"][1], "Palsgraf v. Long Island Railroad")


class StatusTests(unittest.TestCase):
    def test_searches_over_are_counted_from_any_thread(self):
        rows = make_rows(searches=64)
        workers = [threading.Thread(target=rows.finished) for _ in range(64)]
        for worker in workers:
            worker.start()
        for worker in workers:
            worker.join()
        rows.show_status()
        self.assertEqual(rows.view.status, "No results found")

    def test_it_says_when_courtlistener_would_not_be_asked(self):
        client = mock.Mock()
        client.notice.return_value = "CourtListener is resting"
        rows = make_rows(searches=0, client=client)
        rows.show_status()
        self.assertEqual(rows.view.status,
                         "No results found — CourtListener is resting")

    def test_and_what_scholar_searched_instead(self):
        search = make_search("teri v. ohio",
                             scholar=FakeScholar(suggestion="terry v. ohio"))
        search._ask_scholar()
        self.assertEqual(search._rows.scholar_suggested, "")   # found nothing
        rows = make_rows(searches=0)
        rows.scholar_suggested = "terry v. ohio"
        add(rows, "scholar", "Terry v. Ohio", "392 U.S. 1", court="scotus")
        rows.show_status()
        self.assertEqual(
            rows.view.status, "1 results — Google Scholar searched "
                              "“terry v. ohio” instead")


class CourtListenerSearchTests(unittest.TestCase):
    def test_the_search_is_over_even_when_it_fails(self):
        search = make_search("Smith v. Jones", client=mock.Mock())
        with mock.patch.object(search, "_cl_batches",
                               side_effect=RuntimeError("no answer")), \
                self.assertRaises(RuntimeError):
            search._ask_courtlistener()
        self.assertEqual(search._rows._finished, 1)

    def test_an_opening_paragraph_is_fetched_once(self):
        search = make_search("Smith v. Jones", client=mock.Mock())
        item = {"opinions": [{"id": 7}]}
        with mock.patch("spotlight_search.courtlistener_full_opinion_preview",
                        return_value="The question") as fetch:
            self.assertEqual(search._cl_preview(item), "The question")
            self.assertEqual(search._cl_preview(item), "The question")
        self.assertEqual(fetch.call_count, 1)


class ScanAheadTests(unittest.TestCase):
    def test_a_scan_is_fetched_ahead_once_a_case(self):
        search = make_search("Smith v. Jones")
        row = {"case": ("900 F.2d 1", "Smith v. Jones", "1990")}
        with mock.patch("spotlight_search.download_scan_ahead") as fetch, \
                mock.patch("spotlight_search.threading.Thread",
                           lambda target, args, daemon: mock.Mock(
                               start=lambda: target(*args))):
            search._fetch_scan_ahead(row)
            search._fetch_scan_ahead(row)
            search._fetch_scan_ahead({"case": ("", "Smith v. Brown", "")})
        fetch.assert_called_once_with("900 F.2d 1", "Smith v. Jones", "1990")


class ScholarBlockedTests(unittest.TestCase):
    def test_the_status_says_that_google_is_blocking_the_network(self):
        rows = make_rows(searches=0)
        rows._scholar_block = lambda: NetworkBlock(0.0)
        rows.show_status()
        self.assertEqual(
            rows.view.status, "No results found — Google Scholar is blocking "
            "this network")


if __name__ == "__main__":
    unittest.main()
