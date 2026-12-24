"""What a case is, by the index of the Supreme Court's and static.case.law,
with CourtListener not asked."""

import unittest
from types import SimpleNamespace
from unittest import mock

import case_law_files
import case_records
import printed_record
import scan_finder
import spotlight_search
from case_search import item_from_cluster
from cite_forms import ALL_CITES, scholar_parallel_cites
from google_scholar import Block, OpinionPart, Span


def _case(name="Pearson v. Dodd", full="Drew PEARSON, Appellant, v. Thomas J. "
          "DODD, Appellee", cites=("410 F.2d 701",), date="1969-02-24",
          court="D.C. Cir."):
    return {"name_abbreviation": name, "name": full, "decision_date": date,
            "citations": [{"cite": cite} for cite in cites],
            "court": {"name_abbreviation": court}}


class StaticCaseLawTests(unittest.TestCase):

    def setUp(self):
        self.data = _case()
        self.begun = [SimpleNamespace(name="Pearson v. Dodd")]
        for name, stand_in in (
                ("case_law_page_cases", lambda cite: self.begun),
                ("case_law_metadata", lambda cite: self.data)):
            patch = mock.patch.object(case_law_files, name, stand_in)
            patch.start()
            self.addCleanup(patch.stop)

    def found(self, cite="410 F.2d 701", name="Pearson v. Dodd", year="1969",
              **known):
        return printed_record.printed_record(cite, name, year, **known)

    def test_the_record(self):
        record = self.found()
        self.assertEqual(
            (record["caseName"], record["citation"], record["dateFiled"],
             record["court_id"]),
            ("Pearson v. Dodd", ["410 F.2d 701"], "1969-02-24", "cadc"))
        self.assertTrue(record[ALL_CITES])

    def test_a_citation_alone_will_do_where_one_case_begins(self):
        self.assertEqual(self.found(name="", year="")["caseName"],
                         "Pearson v. Dodd")

    def test_not_a_case_of_another_name(self):
        self.assertIsNone(self.found(name="Smith v. Jones"))
        # One party in common is another case.
        self.assertIsNone(self.found(name="Pearson v. Smith"))

    def test_nor_of_another_year(self):
        self.assertIsNone(self.found(year="1985"))
        self.assertIsNotNone(self.found(year="1970"))

    def test_nor_where_several_begin_on_the_page_or_none(self):
        self.begun = self.begun * 2
        self.assertIsNone(self.found())
        self.begun = []
        self.assertIsNone(self.found())

    def test_nor_where_the_file_is_not_cited_so(self):
        # Another printing's page.
        self.data = _case(cites=("410 F.2d 699",))
        self.assertIsNone(self.found())

    def test_a_term_s_month_is_no_date(self):
        self.data = _case(date="1876-10")
        self.assertIsNone(self.found(year=""))

    def test_a_reporter_s_name_that_two_books_share(self):
        self.assertIsNone(self.found("2 Met. 329", "Pearson v. Dodd"))

    def test_a_state_s_case_may_have_a_second_citation(self):
        self.data = _case("Palsgraf v. Long Island Railroad", "",
                          ("248 N.Y. 339",), "1928-05-29", "N.Y.")
        asked = ("248 N.Y. 339", "Palsgraf v. Long Island R.R.", "1928")
        self.assertIsNone(self.found(*asked))
        partly = self.found(*asked, partly=True)
        self.assertEqual(partly["court_id"], "ny")
        self.assertNotIn(ALL_CITES, partly)
        self.data["citations"].append({"cite": "162 N.E. 99"})
        self.assertEqual(self.found(*asked)["citation"],
                         ["248 N.Y. 339", "162 N.E. 99"])

    def test_but_not_one_in_a_regional_volume(self):
        for cite in ("836 S.W.2d 530", "878 A.2d 434", "12 So. 3d 1"):
            self.data = _case("Davis v. Davis", "", (cite,), "1992-06-01",
                              "Tenn.")
            self.assertTrue(self.found(cite, "Davis v. Davis", "1992")[
                ALL_CITES])

    def test_a_network_that_fails_is_no_answer(self):
        with mock.patch.object(case_law_files, "case_law_page_cases",
                               side_effect=OSError("down")):
            self.assertIsNone(self.found())


class SupremeCourtTests(unittest.TestCase):
    """The index on this machine, and nothing of the network."""

    def setUp(self):
        patch = mock.patch.object(case_law_files, "case_law_page_cases",
                                  return_value=[])
        self.asked = patch.start()
        self.addCleanup(patch.stop)

    def test_by_any_of_its_reporters(self):
        for cite in ("410 U.S. 113", "93 S. Ct. 705"):
            record = printed_record.printed_record(cite, "Roe v. Wade", "1973")
            self.assertIn("410 U.S. 113", record["citation"])
            self.assertIn("93 S. Ct. 705", record["citation"])
            self.assertEqual((record["court_id"], record["docketNumber"]),
                             ("scotus", "70-18"))
        self.asked.assert_not_called()

    def test_an_early_reporter_s_needs_the_name(self):
        # 1 Cranch is also the District of Columbia's.
        self.assertIsNone(printed_record.printed_record("1 Cranch 137"))
        self.assertIn("5 U.S. 137", printed_record.printed_record(
            "1 Cranch 137", "Marbury v. Madison")["citation"])

    def test_not_another_case(self):
        self.assertIsNone(printed_record.printed_record(
            "410 U.S. 113", "Doe v. Bolton"))


class AskedOnceTests(unittest.TestCase):
    """A record that has every citation is not asked about again."""

    def setUp(self):
        self.client = mock.Mock()
        self.client.get_cluster.return_value = {"citations": [
            {"volume": 162, "reporter": "N.E.", "page": "99"}]}

    def test_the_lookup_s_own_answer_is_enough(self):
        item = item_from_cluster({"id": 3, "case_name": "Palsgraf", "citations": [
            {"volume": 248, "reporter": "N.Y.", "page": "339"},
            {"volume": 162, "reporter": "N.E.", "page": "99"}]})
        self.assertEqual(case_records.gather_all_citations(self.client, item),
                         ["248 N.Y. 339", "162 N.E. 99"])
        self.assertEqual(scholar_parallel_cites(
            self.client, item, "248 N.Y. 339"), ["162 N.E. 99"])
        self.client.get_cluster.assert_not_called()

    def test_a_search_s_answer_is_not(self):
        self.assertEqual(case_records.gather_all_citations(
            self.client, {"cluster_id": 3, "citation": ["248 N.Y. 339"]}),
            ["248 N.Y. 339", "162 N.E. 99"])


class CitedCaseTests(unittest.TestCase):

    def setUp(self):
        self.record = {"caseName": "Pearson v. Dodd", "court_id": "cadc",
                       "citation": ["410 F.2d 701"], "dateFiled": "1969-02-24",
                       ALL_CITES: True,
                       printed_record.FOUND_BY: "410 F.2d 701"}
        self.theirs = {"cluster_id": 284726, "caseName": "Drew Pearson v. Dodd",
                       "citation": ["410 F.2d 701", "133 U.S. App. D.C. 279"],
                       "dateFiled": "1969-04-01"}
        for name, value in (("printed_record", self.record),
                            ("cl_item_for_citation", self.theirs)):
            patch = mock.patch.object(case_records, name, return_value=value)
            setattr(self, "asked_" + name, patch.start())
            self.addCleanup(patch.stop)

    def test_courtlistener_is_not_asked(self):
        item = case_records.cited_case_item("client", "410 F.2d 701",
                                            "Pearson v. Dodd")
        self.assertEqual(item["court_id"], "cadc")
        self.asked_cl_item_for_citation.assert_not_called()

    def test_it_is_where_the_reports_do_not_say(self):
        self.asked_printed_record.return_value = None
        item = case_records.cited_case_item("client", "410 F.2d 701",
                                            "Pearson v. Dodd")
        self.assertEqual(item["cluster_id"], 284726)

    def test_its_record_is_added_when_its_scan_is_wanted(self):
        item = case_records.with_courtlisteners("client", dict(self.record))
        self.assertEqual((item["cluster_id"], item["caseName"],
                          item["dateFiled"]),
                         (284726, "Pearson v. Dodd", "1969-02-24"))
        self.assertIn("133 U.S. App. D.C. 279", item["citation"])
        # Once is enough, and a record that is its own needs none.
        self.assertIs(case_records.with_courtlisteners("client", item), item)
        self.asked_cl_item_for_citation.assert_called_once()

    def test_the_search_for_a_scan_comes_to_it_last(self):
        client = mock.Mock()
        client.get_cluster.return_value = {}
        client.cluster_opinions.return_value = [
            {"local_path": "pdf/1969/pearson.pdf"}]
        finder = scan_finder.ScanFinder(client, dict(self.record),
                                        lambda: None, lambda: None)
        with mock.patch.object(finder, "_answers", return_value=True):
            self.assertIn("pearson.pdf", finder._courtlistener())
        self.assertEqual(client.cluster_opinions.call_args.args[0], 284726)


class PreviewTests(unittest.TestCase):

    ITEM = {"id": 5, "caseName": "Pearson v. Dodd",
            "citation": ["1969 U.S. App. LEXIS 1", "410 F.2d 701"],
            "dateFiled": "1969-02-24"}

    def _text(self, *parts):
        return mock.patch.object(case_law_files, "case_law_text_for_cite",
                                 return_value=SimpleNamespace(parts=parts))

    def setUp(self):
        patch = mock.patch.object(printed_record, "printed_record",
                                  return_value={"caseName": "Pearson v. Dodd"})
        self.known = patch.start()
        self.addCleanup(patch.stop)

    def test_the_opinion_s_first_paragraph(self):
        words = ("This case arises out of the exposure of the alleged "
                 "misdeeds of Senator Thomas Dodd of Connecticut.")
        with self._text(
                OpinionPart("Header", "header", [Block(spans=[Span("A caption.")])]),
                OpinionPart("Opinion", "majority", [
                    Block(spans=[Span("I")], kind="center"),
                    Block(spans=[Span("*702", pagenum=True), Span(words)])])):
            self.assertEqual(printed_record.printed_preview(self.ITEM), words)
        self.assertEqual([call.args[0] for call in self.known.call_args_list],
                         ["410 F.2d 701"])

    def test_none_where_it_is_not_certain(self):
        self.known.return_value = None
        self.assertEqual(printed_record.printed_preview(self.ITEM), "")

    def test_spotlight_asks_courtlistener_only_then(self):
        search = spotlight_search.SpotlightSearch.__new__(
            spotlight_search.SpotlightSearch)
        search._client = "client"
        with mock.patch.object(spotlight_search, "_PREVIEWS", {}), \
                mock.patch.object(spotlight_search, "printed_preview",
                                  side_effect=["printed", ""]), \
                mock.patch.object(spotlight_search,
                                  "courtlistener_full_opinion_preview",
                                  return_value="theirs") as asked:
            self.assertEqual(search._cl_preview({"cluster_id": 1}), "printed")
            asked.assert_not_called()
            self.assertEqual(search._cl_preview({"cluster_id": 2}), "theirs")


if __name__ == "__main__":
    unittest.main()
