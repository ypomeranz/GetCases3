"""The Android app's Python side, tried on a computer.

    python android/tests/test_mobile.py

It runs as it does on the phone: the desktop's modules gathered to a folder of
their own (tools/gather_python.py), with none of the packages a phone lacks,
and a home folder that is empty.  Nothing here touches the network.
"""

import json
import os
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import zipfile
import zlib
from pathlib import Path
from types import SimpleNamespace
from unittest import mock
from unittest.mock import patch
from xml.etree import ElementTree

ANDROID = Path(__file__).resolve().parents[1]
OWN = ANDROID / "app" / "src" / "main" / "python"
_ROOM = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
GATHERED = Path(_ROOM.name) / "gathered"
subprocess.run([sys.executable, "-X", "utf8",
                str(ANDROID / "tools" / "gather_python.py"),
                str(ANDROID.parent), str(OWN), str(GATHERED)], check=True)
os.environ["HOME"] = os.environ["USERPROFILE"] = _ROOM.name


class _NotOnAPhone:
    MISSING = {"tkinter", "customtkinter", "PySide6", "pypdfium2", "PIL",
               "pystray", "curl_cffi", "selenium", "lxml"}

    def find_spec(self, name, path=None, target=None):
        if name.partition(".")[0] in self.MISSING:
            raise ModuleNotFoundError(f"No module named {name!r}", name=name)
        return None


sys.meta_path.insert(0, _NotOnAPhone())
sys.path[:0] = [str(OWN), str(GATHERED)]

import requests  # noqa: E402


def _no_network(*_args, **_kwargs):
    raise requests.ConnectionError("no network in the tests")


requests.sessions.Session.request = _no_network

import kept_files  # noqa: E402
import mobile_app  # noqa: E402
import scholar_numbers  # noqa: E402
import mobile_oyez  # noqa: E402
import mobile_scholar  # noqa: E402
import page_html  # noqa: E402
from google_scholar import (  # noqa: E402
    Block,
    CitingPage,
    CitingResult,
    GoogleScholarFetcher,
    OpinionPart,
    ScholarResult,
    Span,
)

CASE = "https://scholar.google.com/scholar_case?case=123"


def opinion(*spans, notes=()):
    return [OpinionPart("Opinion", "majority", [Block(spans=list(spans))],
                        [Block(spans=list(note)) for note in notes])]


class GatheredTests(unittest.TestCase):
    def test_the_indexes_come_with_the_modules_that_read_them(self):
        for name in ("scotus_index.tsv.gz", "states_index.tsv.gz"):
            self.assertTrue((GATHERED / name).is_file(), name)

    def test_the_app_has_its_own_of_what_draws_windows(self):
        self.assertFalse((GATHERED / "spotlight_view.py").exists())
        self.assertFalse((GATHERED / "courtlistener_gui.py").exists())

    def test_the_mark_is_of_all_that_settles_a_link(self):
        sys.path.insert(0, str(ANDROID / "tools"))
        self.addCleanup(sys.path.remove, str(ANDROID / "tools"))
        import gather_python as gather
        files = gather.citation_files(gather.Modules(ANDROID.parent, OWN))
        for name in ("citations.py", "old_books.py", "old_books.tsv.gz",
                     "state_statutes.py", "text_links.py", "page_html.py"):
            self.assertIn(name, files)
        mark = gather.citations_mark(files)
        self.assertTrue(mobile_app.TEXTS_READ_AS.endswith("." + mark))
        other = Path(_ROOM.name) / "other.py"
        # As Windows has it checked out, and then changed.
        text = files["old_books.py"].read_bytes().replace(b"\r\n", b"\n")
        other.write_bytes(text.replace(b"\n", b"\r\n"))
        self.assertEqual(
            gather.citations_mark({**files, "old_books.py": other}), mark)
        other.write_bytes(text + b"#\n")
        self.assertNotEqual(
            gather.citations_mark({**files, "old_books.py": other}), mark)


class OpinionHtmlTests(unittest.TestCase):
    def test_a_citation_is_a_link_that_says_what_it_opens(self):
        html, _ = page_html.opinion_html(
            opinion(Span("See Roe v. Wade, 410 U. S. 113, 153 (1973).")))
        self.assertIn('class="c" href="gc://open?k=cite&amp;v=410', html)

    def test_a_second_report_s_page_is_shown_and_is_not_the_page(self):
        part = SimpleNamespace(blocks=[Block("para", [
            Span("**75", pagenum=True),
            Span("*284", pagenum=True)])])
        self.assertEqual(page_html.star_pages([part]), [284])
        self.assertIn('data-p="">**75<',
                      page_html._styled(part.blocks[0].spans[0], "**75"))

    def test_a_page_number_inside_a_word_leaves_no_gap(self):
        parts = opinion(Span("recogni"), Span("*502", pagenum=True),
                        Span("tion will"))
        html, _ = page_html.opinion_html(parts)
        self.assertIn('data-p="502">*502</span>tion will', html)
        self.assertEqual(page_html.star_pages(parts), [502])

    def test_the_text_is_escaped(self):
        html, _ = page_html.opinion_html(
            opinion(Span("<script>alert(1)</script> & co.")))
        self.assertNotIn("<script", html)
        self.assertIn("&amp; co.", html)

    def test_a_note_and_its_mark_lead_to_each_other(self):
        html, _ = page_html.opinion_html(opinion(
            Span("Text."), Span("1", fnref="7", sup=True),
            notes=[[Span("1", fndef="7"), Span(" A note.")]]))
        self.assertIn('id="r-7" href="#n-7"', html)
        self.assertIn('id="n-7" href="#r-7"', html)


class WriterTests(unittest.TestCase):
    """Who the reader's menu says wrote each part of an opinion."""

    @staticmethod
    def listed(*parts):
        made = [OpinionPart(label, kind, [Block(spans=[Span(line)])
                                          for line in lines])
                for label, kind, *lines in parts]
        _html, sections = page_html.opinion_html(made, scotus=True)
        return [(s["writer"], s["role"]) for s in sections]

    def test_the_court_and_the_separate_writings(self):
        self.assertEqual(self.listed(
            ("Header", "header", "ROE v. WADE"),
            ("Majority Opinion", "majority",
             "MR. JUSTICE BLACKMUN delivered the opinion of the Court."),
            ("MR. JUSTICE STEWART, concurring.", "concurrence",
             "MR. JUSTICE STEWART, concurring."),
            ("MR. JUSTICE REHNQUIST, dissenting.", "dissent",
             "MR. JUSTICE REHNQUIST, dissenting.")), [
                ("", ""), ("Blackmun", "Majority opinion"),
                ("Stewart", "Concurring"), ("Rehnquist", "Dissenting")])

    def test_justices_writing_together_are_all_named(self):
        byline = ("JUSTICE BREYER, JUSTICE SOTOMAYOR, and JUSTICE KAGAN, "
                  "dissenting.")
        self.assertEqual(self.listed((byline, "dissent", byline)),
                         [("Breyer, Sotomayor & Kagan", "Dissenting")])

    def test_an_unsigned_opinion(self):
        self.assertEqual(self.listed(
            ("Majority Opinion", "majority", "PER CURIAM.", "The motion…"),
            ("Dissent (Justice Stevens)", "dissent", "I dissent.")), [
                ("Per Curiam", "Majority opinion"),
                ("Stevens", "Dissenting")])

    def test_the_byline_of_static_case_law(self):
        # Set on two lines, under a label that names another Justice; and
        # with the page mark run into the name.
        for lines in (("Mr. Justice Black",
                       "delivered the opinion of the Court."),
                      ("*582Mr. Justice Black delivered the opinion of the "
                       "Court.",)):
            with self.subTest(lines):
                self.assertEqual(self.listed(
                    ("Opinion (Mr. Justice Frankfurter)", "majority", *lines)),
                    [("Black", "Opinion")])


class DocketTests(unittest.TestCase):
    """The pages on a Supreme Court case's docket, where there are any."""

    def setUp(self):
        mobile_app.clear_kept()
        self.addCleanup(mobile_app.clear_kept)

    def asked(self, pages=None, again=False, **ref):
        with patch.object(mobile_app.scotus_docket, "find_docket_pages",
                          return_value=pages) as self.looked:
            return [(link["label"], link["url"]) for link in json.loads(
                mobile_app.case_docket(json.dumps({
                    "name": "A v. B", "cite": "558 U.S. 310",
                    "court": "scotus", **ref}), again))["links"]]

    def test_each_that_is_there(self):
        pages = mobile_app.scotus_docket.DocketPages
        one = pages((("08-205", "https://c/1"),), "https://blog/1")
        links = [("Supreme Court docket", "https://c/1"),
                 ("SCOTUSblog case page", "https://blog/1")]
        self.assertEqual(self.asked(one), links)
        self.assertEqual(self.looked.call_args.args, (("08-205",),))
        self.assertEqual(self.asked(), links)       # kept
        self.looked.assert_not_called()
        two = pages((("14-556", "https://c/1"), ("14-562", "https://c/2")))
        self.assertEqual([label for label, _ in self.asked(two, again=True)], [
            "Supreme Court docket · No. 14-556",
            "Supreme Court docket · No. 14-562"])

    def test_none(self):
        pages = mobile_app.scotus_docket.DocketPages
        self.assertEqual(self.asked(pages(certain=False)), [])
        self.assertEqual(self.asked(pages()), [])
        self.looked.assert_called_once()    # not kept, with no answer
        for other in ({"cite": "410 U.S. 113"},
                      {"cite": "1 F.3d 1", "court": "ca2",
                       "docket": "08-205"}):
            self.assertEqual(self.asked(**other), [])
            self.looked.assert_not_called()


class OyezTests(unittest.TestCase):
    REF = json.dumps({"name": "A v. B", "cite": "576 U.S. 644",
                      "court": "scotus", "dockets": ["14-556"]})

    def setUp(self):
        mobile_app.clear_kept()
        self.addCleanup(mobile_app.clear_kept)

    @staticmethod
    def case(**known):
        oyez = mobile_oyez.oyez
        kennedy = oyez.Justice("Anthony M. Kennedy", "majority", "majority")
        alito = oyez.Justice("Samuel A. Alito, Jr.", "minority",
                             "coauthored dissent")
        return oyez.OyezCase(**{
            "name": "A v. B", "citation": "576 U.S. 644 (2015)",
            "term": "2014", "docket": "14-556", "web_url": "https://o/1",
            "description": "Held.", "conclusion": "Yes.",
            "decisions": [oyez.Decision("Held.", justices=[alito, kennedy])],
            **known})

    def asked(self, ref=REF, found=None):
        with patch.object(mobile_oyez.oyez, "lookup",
                          return_value=found) as lookup:
            return json.loads(mobile_app.case_oyez(ref)), lookup

    def test_the_vote_and_who_wrote(self):
        answer, lookup = self.asked(found=self.case())
        self.assertEqual(lookup.call_args.kwargs["dockets"], ["14-556"])
        vote, = answer["votes"]
        self.assertEqual(vote["split"], "1–1")
        self.assertEqual([(j["last"], j["wrote"]) for j in
                          vote["majority"] + vote["dissent"]],
                         [("Kennedy", "majority"), ("Alito", "dissent")])
        self.assertEqual(answer["conclusion"], "Yes.")

    def test_a_record_read_before_needs_no_connection(self):
        self.asked(found=self.case())
        answer, lookup = self.asked()
        self.assertEqual(answer["name"], "A v. B")
        lookup.assert_not_called()

    def test_one_with_no_votes_yet_is_asked_for_again(self):
        self.asked(found=self.case(decisions=[]))
        answer, _ = self.asked(found=self.case())
        self.assertEqual(len(answer["votes"]), 1)

    def test_only_the_supreme_courts_cases_are_asked_for(self):
        ref = json.dumps({"name": "A v. B", "cite": "1 F.3d 1",
                          "court": "ca2"})
        answer, lookup = self.asked(ref, self.case())
        self.assertEqual(answer, {})
        lookup.assert_not_called()

    def test_a_picture_is_only_fetched_from_oyez(self):
        with patch.object(mobile_app.oyez, "_get_session") as session:
            self.assertEqual(mobile_app.portrait("https://example.com/a.png"),
                             "")
        session.assert_not_called()


class CopyTests(unittest.TestCase):
    """What "Copy with citation" puts on the clipboard."""

    ITEM = {"caseName": "Grutter v. Bollinger", "citation": ["539 U.S. 306"],
            "dateFiled": "2003-06-23", "court_id": "scotus"}
    NAME = "<i>Grutter v. Bollinger</i>, 539 U.S. 306"

    @staticmethod
    def parts(*parts):
        return [OpinionPart(label, kind, [Block(spans=[Span(line)])
                                          for line in lines])
                for label, kind, *lines in parts]

    def cited(self, parts, item=None, paged=True):
        if paged:
            parts[-1].blocks.append(Block(spans=[Span("*310", pagenum=True)]))
        answer = mobile_app._text_answer({}, item or self.ITEM, parts, "", "")
        return answer["cited"]

    def copied(self, cited, passage=None):
        if passage is not None:
            passage = json.dumps({"part": "part-0", "text": "Held.",
                                  **passage})
        return json.loads(mobile_app.copied(json.dumps(cited), passage or ""))

    def opinion(self):
        return self.cited(self.parts(
            ("Majority Opinion", "majority",
             "JUSTICE O'CONNOR delivered the opinion of the Court."),
            ("x", "dissent", "JUSTICE SCALIA, with whom THE CHIEF JUSTICE "
             "joins, dissenting.")))

    def test_the_name_is_in_italics_and_the_page_is_given(self):
        got = self.copied(self.opinion(), {
            "runs": [[["We ", ""], ["granted", "i"], [" “cert.”", ""]]],
            "from": "", "to": "312"})
        self.assertEqual(got["html"], "“We <i>granted</i> ‘cert.’” "
                         f"{self.NAME}, 306-12 (2003).")
        self.assertEqual(got["plain"], "“We granted ‘cert.’” Grutter v. "
                         "Bollinger, 539 U.S. 306, 306-12 (2003).")
        self.assertIn("{\\i Grutter v. Bollinger}, 539", got["rtf"])

    def test_the_citation_alone(self):
        self.assertEqual(self.copied(self.opinion())["html"],
                         f"{self.NAME} (2003)")

    def test_a_dissent_says_whose_it_is_and_that_a_note_was_left_out(self):
        got = self.copied(self.opinion(), {
            "part": "part-1", "from": "346", "to": "347", "notes": 1})
        self.assertTrue(got["html"].endswith(
            f"{self.NAME}, 346-47 (2003) (Scalia, J., dissenting) "
            "(footnote omitted)."))

    def test_an_opinion_of_nobodys(self):
        cited = self.cited(self.parts(
            ("Opinion", "majority", "PER CURIAM.", "The motion is denied.")))
        self.assertTrue(self.copied(cited, {"from": "307", "to": "307"})
                        ["html"].endswith(", 307 (2003) (per curiam)."))

    def test_a_part_that_only_a_plurality_joined(self):
        cited = self.cited(self.parts(
            ("Majority Opinion", "majority",
             "JUSTICE ALITO announced the judgment of the Court and delivered "
             "the opinion of the Court with respect to Parts I and II, and an "
             "opinion with respect to Part III.", "I", "One.", "II", "Two.",
             "III", "Three.")))
        self.assertEqual(self.copied(cited, {"block": 4, "from": "307",
                                             "to": "307"})["plain"][-11:],
                         "307 (2003).")
        self.assertIn("307 (2003) (plurality opinion).", self.copied(
            cited, {"block": 6, "from": "307", "to": "307"})["plain"])

    def test_a_decision_en_banc(self):
        cited = self.cited(self.parts(
            ("Header", "header", "123 F.3d 300 (1997)", "ROE v. DOE",
             "United States Court of Appeals, Seventh Circuit.",
             "Argued En Banc May 1, 1997."),
            ("Opinion", "majority", "Before POSNER, Chief Judge, and FLAUM, "
             "EASTERBROOK, RIPPLE, MANION, KANNE, ROVNER, WOOD, and EVANS, "
             "Circuit Judges.", "FLAUM, Circuit Judge.")),
            {"caseName": "Roe v. Doe", "citation": ["123 F.3d 300"],
             "court_id": "ca7", "dateFiled": "1997-08-01"})
        self.assertEqual(self.copied(cited)["html"],
                         "<i>Roe v. Doe</i>, 123 F.3d 300 (7th Cir. 1997) "
                         "(en banc)")

    def test_a_footnote_is_cited_on_the_page_that_calls_it(self):
        note = {"number": "4", "page": "312"}
        got = self.copied(self.opinion(), {"body": False, "quoted": [note]})
        self.assertIn("539 U.S. 306, 312 n.4 (2003).", got["plain"])
        got = self.copied(self.opinion(), {"from": "312", "to": "312",
                                           "quoted": [note]})
        self.assertIn("539 U.S. 306, 312 & n.4 (2003).", got["plain"])

    def test_a_long_passage_is_a_block_quotation(self):
        got = self.copied(self.opinion(), {
            "runs": [[["One “a.”", ""]], [["Two.", ""]]], "from": "310",
            "to": "311"})
        self.assertEqual(got["html"], "<p>One “a.”</p><p>Two.</p><p>"
                         f"{self.NAME}, 310-11 (2003).</p>")

    def test_words_of_a_scan_have_no_page(self):
        got = self.copied(self.opinion(), {"part": "", "text": "A & B"})
        self.assertEqual(got["html"], f"“A &amp; B” {self.NAME} (2003).")

    def test_a_statute_has_no_name(self):
        got = self.copied({"line": "42 U.S.C. § 1983"}, {"text": "Every."})
        self.assertEqual(got["html"], "“Every.” 42 U.S.C. § 1983.")

    def test_a_scan_alone_is_cited_by_its_record(self):
        cited = mobile_app._citation_pieces(self.ITEM)["cited"]
        self.assertEqual(self.copied(cited)["html"], f"{self.NAME} (2003)")

    def test_what_the_text_leaves_out_is_looked_up_behind_it(self):
        mobile_app.clear_kept()
        self.addCleanup(mobile_app.clear_kept)
        self.addCleanup(mobile_app._learned.clear)
        item = {"caseName": "Roe v. Doe", "citation": ["123 F.3d 300"],
                "dateFiled": "1997-08-01"}
        answer = mobile_app._text_answer(
            {}, item, self.parts(("Opinion", "majority", "Held.")), "", "")
        found = mobile_app.source_texts
        asked = threading.Event()

        def court(*_args, **_kwargs):
            asked.set()
            return "ca7", ""

        def now(target, **_kwargs):
            return SimpleNamespace(start=target)

        with (patch.object(mobile_app, "_find_text", return_value=answer),
              patch.object(found, "cl_court_and_year", court),
              patch.object(mobile_app._App, "client", return_value=object()),
              patch.object(mobile_app.threading, "Thread", now)):
            shown = json.loads(mobile_app.case_text('{"cite":"123 F.3d 300"}'))
            again = json.loads(mobile_app.case_text('{"cite":"123 F.3d 300"}'))
        self.assertTrue(asked.is_set())
        self.assertEqual(shown["after"], "(1997)")
        self.assertIn("(7th Cir. 1997)", self.copied(shown["cited"])["plain"])
        self.assertEqual(again["after"], "(7th Cir. 1997)")

    def test_a_text_kept_with_older_links_is_read_anew(self):
        mobile_app.clear_kept()
        self.addCleanup(mobile_app.clear_kept)
        ref = {"cite": "541 U.S. 36"}
        key = mobile_app.case_key(ref)
        new = {"html": "new", "ref": ref, "cited": {}}
        with patch.object(mobile_app, "_find_text",
                          side_effect=lambda _ref: dict(new)) as find:
            for read_as, shown in ((5, "new"), ("5.other", "new"),
                                   (mobile_app.TEXTS_READ_AS, "old")):
                kept_files.keep("text", key, {"html": "old", "ref": ref,
                                              "read_as": read_as})
                got = json.loads(mobile_app.case_text(json.dumps(ref)))
                self.assertEqual(got["html"], shown, read_as)
            self.assertEqual(find.call_count, 2)
            # And so is one worded before states' cases were to be cited
            # otherwise (Settings).
            self.addCleanup(mobile_app.cite_by_state_numbers, False)
            mobile_app.cite_by_state_numbers(True)
            self.assertTrue(mobile_app.cites_by_state_numbers())
            self.assertEqual(json.loads(mobile_app.case_text(
                json.dumps(ref)))["html"], "new")
            mobile_app.cite_by_state_numbers(False)
            # With nobody to ask, as it was.
            find.side_effect = lambda _ref: None
            kept_files.keep("text", key, {"html": "old", "ref": ref,
                                          "sections": [], "read_as": 5})
            got = json.loads(mobile_app.case_text(json.dumps(ref)))
            self.assertEqual(got["html"], "old")

    def test_a_text_kept_by_an_older_app(self):
        kept = mobile_app._as_kept_before({
            "before": "Roe v. Wade, 410 U.S. 113", "after": "(1973)",
            "cited_pages": True, "first_page": 113})
        got = self.copied(kept["cited"], {"from": "", "to": "115"})
        self.assertEqual(got["html"], "“Held.” <i>Roe v. Wade</i>, "
                         "410 U.S. 113, 113-15 (1973).")


class _CitingCase(unittest.TestCase):

    REF = {"name": "Bowers v. Hardwick", "cite": "478 U.S. 186",
           "court": "scotus", "year": "1986",
           "scholar": "https://scholar.google.com/scholar_case?case=77"}
    OVERRULED = [("Bowers v. Hardwick", True),
                 (", 478 U.S. 186 (1986), overruled by Lawrence v. Texas, "
                  "539 U.S. 558 (2003)", False)]

    def setUp(self):
        mobile_app.clear_kept()
        self.addCleanup(mobile_app.clear_kept)
        self.asked = []
        # What Scholar's list has on it, and what a search of it finds.
        self.listed, self.warning = [self.on_scholar(1)], []
        self.refusal = None
        for at, name, new in (
                (mobile_app._App, "client", lambda _app: self.client),
                (GoogleScholarFetcher, "citing_page", self.citing_page),
                (GoogleScholarFetcher, "find_citing_id", lambda *_a: "")):
            patcher = patch.object(at, name, new)
            patcher.start()
            self.addCleanup(patcher.stop)
        self.client = None

    @staticmethod
    def on_scholar(n, passage=(), url=True):
        return CitingResult(
            title=f"SMITH {n} v. JONES", source=f"{n} F.3d 5 - Court of "
            "Appeals, 9th Circuit, 2001", passage=list(passage),
            url=f"https://scholar.google.com/scholar_case?case={n}"
            if url else "", depth=3, depth_label="Discusses cited case at "
            "length", cited_by=12)

    def citing_page(self, cites_id, *, words="", **options):
        self.asked.append((cites_id, words, options))
        if self.refusal:
            raise self.refusal
        found = self.warning if words else self.listed
        return CitingPage(found, total=len(found),
                          has_next=not words and len(found) == 10)

    def page(self, **asked):
        return json.loads(mobile_app.citing_cases(json.dumps(self.REF),
                                                  json.dumps(asked)))

    def warnings(self, again=False):
        told = []
        sink = SimpleNamespace(rows=lambda said: told.append(json.loads(said)))
        said = json.loads(mobile_app.citing_warnings(
            json.dumps(self.REF), again, sink))
        self.assertEqual(told[-1], said)
        return said, told


class CitingTests(_CitingCase):
    """The cases citing a case, and what they say became of it."""

    def test_a_case_on_scholar_s_list(self):
        page = self.page()
        self.assertEqual(self.asked[0][0], "77")
        self.assertEqual(page["heading"],
                         "Google Scholar · about 1 citing case")
        row, = page["rows"]
        self.assertEqual(
            (row["name"], row["where"], row["depth"], row["note"]),
            ("Smith 1 v. Jones", "1 F.3d 5 · 9th Cir. · 2001", 3,
             "Discusses it at length · Cited by 12"))
        # To be opened where it cites the case.
        self.assertEqual(row["target"]["ref"].pop("citing"), {
            "passage": [], "names": ["Bowers v. Hardwick"],
            "cites": ["478 U.S. 186"], "year": "1986"})
        self.assertEqual(row["target"], {"type": "case", "ref": {
            "name": "Smith 1 v. Jones", "cite": "1 F.3d 5", "year": "2001",
            "court": "ca9", "scholar":
            "https://scholar.google.com/scholar_case?case=1"}})

    def test_one_that_says_it_was_overruled_is_marked(self):
        self.listed = [self.on_scholar(1, self.OVERRULED)]
        row, = self.page()["rows"]
        self.assertEqual(row["warning"], "Says it was overruled by Lawrence "
                         "v. Texas, 539 U.S. 558 (2003)")
        self.assertEqual(row["passage"][0], ["Bowers v. Hardwick", True])

    def test_it_is_narrowed_and_ordered_as_the_reader_asks(self):
        self.page(years=10, court="circuits", newest=True, index=1)
        options = self.asked[-1][2]
        self.assertEqual(options["year_from"], time.localtime().tm_year - 10)
        self.assertIn("ca9", options["courts"])
        self.assertTrue(options["by_date"])
        self.assertEqual(options["start"], 10)

    def test_the_courts_offered_are_those_near_the_case(self):
        ref = {"name": "A v. B", "cite": "1 P.3d 2", "court": "calctapp"}
        citing = mobile_app._citing_of(json.dumps(ref))
        self.assertEqual(citing.courts()[-1], ("calctapp",
                                               "California courts"))
        self.assertEqual(citing._narrowed("calctapp"),
                         {"cal", "calctapp"})

    def test_none_found(self):
        self.page()
        self.listed = []
        self.assertEqual(self.page(years=5)["none"],
                         "No citing cases in the years or courts chosen.")

    def test_without_a_list_or_a_token_it_says_what_is_wanted(self):
        self.listed = []
        page = self.page()
        self.assertEqual(page["rows"], [])
        self.assertIn("API token (Settings).", page["note"])

    def test_scholar_not_answering_can_be_tried_again(self):
        self.refusal = OSError("offline")
        self.assertIn(["Try Google Scholar again", "scholar"],
                      self.page()["actions"])
        self.refusal = None
        self.assertEqual(len(self.page(first="scholar")["rows"]), 1)

    def test_a_list_that_breaks_off_offers_courtlistener_s(self):
        self.page()
        self.refusal = OSError("offline")
        page = self.page(index=1)
        self.assertTrue(page["failed"])
        self.assertEqual([first for _label, first in page["actions"]],
                         ["", "courtlistener"])

    def test_the_warnings(self):
        self.warning = [self.on_scholar(n, self.OVERRULED)
                        for n in range(1, 6)]
        self.page()
        said, told = self.warnings()
        self.assertIn("Asking Google Scholar", told[0]["asking"])
        self.assertTrue(said["grave"])
        self.assertEqual(said["line"],
                         "5 citing cases say that it was overruled")
        self.assertEqual(said["cause"],
                         "Lawrence v. Texas, 539 U.S. 558 (2003)")
        self.assertEqual(said["cause_target"]["ref"]["cite"], "539 U.S. 558")
        self.assertEqual(len(said["rows"]), 5)
        self.assertIn("not a citator", said["caveat"])

    def test_no_warning_is_not_called_good_law(self):
        self.page()
        said, _told = self.warnings()
        self.assertEqual((said["line"], said["rows"]), ("", []))
        self.assertIn("does not show that it is still good law",
                      said["caveat"])

    def test_warnings_that_could_not_be_looked_for_can_be_again(self):
        self.page()
        self.refusal = OSError("offline")
        said, _told = self.warnings()
        self.assertTrue(said["again"])
        self.assertIn("could not be made", said["trouble"])
        self.assertEqual(said["caveat"], "")
        self.refusal = None
        self.assertFalse(self.warnings(again=True)[0]["again"])

    def test_the_warnings_of_courtlistener(self):
        class Client:
            def search(self, *_args, **_options):
                return {"results": [{
                    "caseName": "Doe v. Roe", "cluster_id": 9,
                    "court_id": "ca6", "citation": ["9 F.3d 1"],
                    "dateFiled": "2005-01-02", "opinions": [{
                        "id": 90, "type": "dissent", "cites": [5],
                        "snippet": "<mark>Bowers v. Hardwick</mark>, 478 "
                        "U.S. 186 (1986), overruled by Lawrence v. Texas, "
                        "539 U.S. 558 (2003)"}]}]}

            def get_opinion_text(self, _id):
                return ""

        self.client = Client()
        with patch("mobile_citing.us_reports_cites.cited_opinion_ids",
                   return_value=[5]):
            self.page()
            said, _told = self.warnings()
        row, = said["rows"]
        self.assertEqual((row["name"], row["note"]),
                         ("Doe v. Roe", "In a dissent"))
        self.assertEqual(row["target"]["ref"]["cluster"], 9)
        self.assertEqual(said["exceptions"], "Only a dissent says so.")


class KeptCitingTests(_CitingCase):
    """What the sites said of a case's citing cases, the app opened again."""

    def days_on(self, days):
        """The app is closed, and opened so many days later."""
        mobile_app._citing.clear()
        mobile_app._app.fetcher()._citing_cache.clear()
        for path in (kept_files.FOLDER / "citing").glob("*.z"):
            said = json.loads(zlib.decompress(path.read_bytes()))
            said["kept_at"] -= days * 86400
            path.write_bytes(zlib.compress(json.dumps(said).encode()))
        self.asked.clear()

    def test_neither_the_list_nor_its_warnings_are_asked_for_again(self):
        self.warning = [self.on_scholar(1, self.OVERRULED)]
        first, warned = self.page(), self.warnings()[0]
        self.assertTrue(self.asked)
        self.days_on(0)
        self.assertEqual((self.page(), self.warnings()[0]), (first, warned))
        self.assertEqual(self.asked, [])

    def test_it_says_what_day_it_is_of_and_can_be_asked_for_anew(self):
        self.page()
        self.warnings()
        self.days_on(2)
        then = time.localtime(time.time() - 2 * 86400)
        day = f"{time.strftime('%B', then)} {then.tm_mday}"
        page = self.page()
        self.assertEqual(self.asked, [])
        self.assertEqual(page["note"], f"As it was on {day}.")
        self.assertIn(["Look again", "again"], page["actions"])

        self.listed.append(self.on_scholar(2))
        page = self.page(first="again")
        self.assertEqual((len(page["rows"]), page["note"]), (2, ""))
        self.assertNotIn(["Look again", "again"], page["actions"])
        # And once is enough.
        self.asked.clear()
        self.page()
        self.assertEqual(self.asked, [])

    def test_the_warnings_say_what_day_they_are_of(self):
        self.warning = [self.on_scholar(1, self.OVERRULED)]
        self.page()
        self.warnings()
        self.days_on(2)
        self.page()
        self.assertIn("This is as of ", self.warnings()[0]["caveat"])

    def test_after_a_week_it_is_asked_for(self):
        self.page()
        self.days_on(8)
        self.assertEqual(self.page()["note"], "")
        self.assertTrue(self.asked)

    def test_that_there_are_none_is_kept_a_day(self):
        self.page()
        self.warnings()             # none
        self.days_on(2)
        self.page()
        self.assertEqual(self.asked, [])
        self.warnings()
        self.assertTrue(self.asked)

    def test_no_answer_is_not_kept(self):
        self.refusal = OSError("offline")
        self.page()
        self.days_on(0)
        self.refusal = None
        self.assertEqual(len(self.page()["rows"]), 1)

    def test_courtlistener_s_searches_are_kept_too(self):
        client = mock.Mock()
        client.search.return_value = {"count": 1, "results": [
            {"caseName": "Doe v. Roe", "cluster_id": 9, "opinions": []}]}
        self.client, self.listed = client, []
        with patch("mobile_citing.us_reports_cites.cited_opinion_ids",
                   return_value=[5]):
            page = self.page()
            self.assertEqual(page["rows"][0]["name"], "Doe v. Roe")
            self.days_on(0)
            self.assertEqual(self.page(), page)
        client.search.assert_called_once()


class ScholarNumbersTests(unittest.TestCase):
    """A case Google Scholar has shown is opened by its number."""

    ROE = "https://scholar.google.com/scholar_case?case=12334123945835207673"

    def setUp(self):
        mobile_app.clear_kept()
        self.addCleanup(mobile_app.clear_kept)
        self.numbers = mobile_app._app.numbers
        self.asked, self.pages = [], {}

        def get(url, *_args, **_kwargs):
            self.asked.append(url)
            for part, page in self.pages.items():
                if part in url:
                    return mock.Mock(text=page, url=url)
            raise OSError("offline")

        self.fetcher = mobile_app.make_fetcher(None)
        self.fetcher.numbers = self.numbers
        patcher = patch.object(self.fetcher, "_get", get)
        patcher.start()
        self.addCleanup(patcher.stop)

    def learn(self, words, url=ROE):
        self.numbers.learn_page(
            f'<p>See <a href="{url.partition(".com")[2]}&amp;q=x">'
            f"<i>{words[:3]}</i>{words[3:]}</a></p>")

    def page(self, name):
        return (f'<html><div id="gs_opinion"><center><b>410 U.S. 113 (1973)'
                f'</b></center><center><h3 id="gsl_case_name">{name}</h3>'
                f"</center><p>{'The judgment is affirmed. ' * 40}</p></div>"
                "</html>")

    def test_one_an_opinion_linked_to(self):
        self.learn("Roe v. Wade, 410 U.S. 113, 153, 93 S.Ct. 705 (1973)")
        self.pages["case=12334"] = self.page("Roe v. Wade")
        for cite in ("410 U.S. 113", "93 S. Ct. 705"):
            url, html = self.fetcher.fetch_by_citation(
                cite, "Roe v. Wade", "1973")
            self.assertEqual(url, self.ROE)
            self.assertIn("affirmed", html)
        self.assertFalse([url for url in self.asked if "/scholar?" in url])

    def test_one_a_search_listed(self):
        self.numbers.learn([ScholarResult(
            "Roe v. Wade", self.ROE, "410 US 113 - Supreme Court, 1973")])
        self.assertEqual(self.numbers.ids("Roe v. Wade", ["410 U.S. 113"]),
                         ["12334123945835207673"])

    def test_not_by_a_page_inside_it_or_no_name(self):
        self.learn("Roe v. Wade, 410 U.S. at 153, 93 S.Ct. 705")
        self.learn("410 U.S. 113")
        self.assertEqual(self.numbers.bearing("410 U.S. 113"), [])
        self.assertEqual(self.numbers.bearing("93 S. Ct. 705"), [])

    def test_another_case_on_the_page_is_searched_for(self):
        self.learn("Roe v. Wade, 410 U.S. 113 (1973)")
        self.assertIsNone(self.fetcher.fetch_by_citation(
            "410 U.S. 113", "Smith v. Jones", "1973"))
        self.assertTrue(all("/scholar?" in url for url in self.asked))

    def test_the_longest_unseen_make_room(self):
        numbers = scholar_numbers.ScholarNumbers(
            kept_files.FOLDER / "few.db", most=2)
        self.addCleanup(numbers.close)
        for n in (1, 2, 1, 3):
            numbers.learn([ScholarResult(
                f"Doe v. Roe {n}", self.ROE + str(n), f"{n} U.S. 5")])
        self.assertEqual([len(numbers.bearing(f"{n} U.S. 5"))
                          for n in (1, 2, 3)], [1, 0, 1])

    def test_forgetting_what_is_kept_forgets_them(self):
        self.learn("Roe v. Wade, 410 U.S. 113 (1973)")
        mobile_app.clear_kept()
        self.assertEqual(self.numbers.bearing("410 U.S. 113"), [])


class KeptFilesTests(unittest.TestCase):
    def setUp(self):
        mobile_app.clear_kept()
        self.addCleanup(mobile_app.clear_kept)

    def test_a_text_is_kept_smaller(self):
        kept_files.keep("text", "a", {"html": "the same words " * 1000})
        path, = (kept_files.FOLDER / "text").iterdir()
        self.assertLess(path.stat().st_size, 1000)
        self.assertEqual(kept_files.kept("text", "a")["html"][:14],
                         "the same words")

    def test_those_kept_before_are_read_and_then_packed(self):
        folder = kept_files.FOLDER / "text"
        folder.mkdir(parents=True)
        for key in "ab":
            kept_files._path("text", key, ".json").write_text(
                json.dumps({"html": key, "kept_at": 5}))
        self.assertEqual(kept_files.kept("text", "a")["html"], "a")
        os.utime(kept_files._path("text", "b", ".json"), (7, 7))
        kept_files.pack()
        self.assertEqual({path.suffix for path in folder.iterdir()}, {".z"})
        self.assertEqual(kept_files._path("text", "b").stat().st_mtime, 7)
        self.assertEqual(kept_files.kept("text", "b"),
                         {"html": "b", "kept_at": 5})

    def test_the_longest_unused_make_room(self):
        with patch.dict(kept_files._MOST_OF, text=2):
            for n, key in enumerate("abc"):
                kept_files.keep("text", key, {"html": key})
                if key == "b":
                    os.utime(kept_files._path("text", "a"), (9, 9))
        self.assertIsNone(kept_files.kept("text", "a"))
        self.assertIsNotNone(kept_files.kept("text", "b"))

    def test_a_file_that_was_spoiled_is_as_none(self):
        kept_files.keep("text", "a", {"html": "a"})
        kept_files._path("text", "a").write_bytes(b"x")
        self.assertIsNone(kept_files.kept("text", "a"))


class KeptAnswersTests(unittest.TestCase):
    """CourtListener's answers, the app opened again."""

    def setUp(self):
        mobile_app.clear_kept()
        self.addCleanup(mobile_app.clear_kept)
        self.sent = []

        def request(_session, _method, url, **_kwargs):
            self.sent.append(url)
            answer = requests.Response()
            answer.status_code = 200
            answer._content = b'{"id": 5, "date_filed": "1973-01-22"}'
            return answer

        patcher = patch.object(requests.sessions.Session, "request", request)
        patcher.start()
        self.addCleanup(patcher.stop)

    def client(self):
        app = mobile_app._App()
        with patch.object(mobile_app.app_settings, "load_saved_token",
                          return_value="token"):
            client = app.client()
        self.addCleanup(app.answers.close)
        return app, client

    def test_a_case_s_record_is_asked_for_once(self):
        self.client()[1].get_cluster(5)
        self.assertEqual(self.client()[1].get_cluster(5)["id"], 5)
        self.assertEqual(len(self.sent), 1)

    def test_a_case_got_again_is_asked_for_again(self):
        self.client()[1].get_cluster(5)
        app, client = self.client()
        app.answers.pass_over(60)
        client.get_cluster(5)
        self.assertEqual(len(self.sent), 2)

    def test_forgetting_what_is_kept_forgets_them(self):
        self.client()[1].get_cluster(5)
        mobile_app.clear_kept()
        self.client()[1].get_cluster(5)
        self.assertEqual(len(self.sent), 2)


class StatuteHtmlTests(unittest.TestCase):
    DOC = SimpleNamespace(kind="rule", set_key="frcp", title="frcp", paras=[
        ("sechead", 0, "Rule 12. Defenses"),
        ("body", 0, "(b) How to Present Defenses. By motion:"),
        ("body", 1, "(1) lack of jurisdiction;"),
        ("body", 1, "(6) failure to state a claim; see Rule 8(a)."),
        ("note-body", 0, "As amended <1946>.")])

    def test_the_paragraph_cited_is_found(self):
        html, target = page_html.statute_html(self.DOC, ("b", "6"))
        self.assertEqual(target, "s-3")
        self.assertIn('id="s-3" class="body in1" data-path="(b)(6)"', html)

    def test_another_provision_is_a_link_and_notes_are_apart(self):
        html, _ = page_html.statute_html(self.DOC)
        self.assertIn("k=rule&amp;v=frcp%3A8%3Aa", html)
        self.assertIn("<details class=\"notes\">", html)
        self.assertIn("&lt;1946&gt;", html)


class SearchNoteTests(unittest.TestCase):
    def test_an_accounts_limit_is_told_from_no_connection(self):
        class Client:
            said = ""

            def notice(self):
                return self.said

            def __getattr__(self, _name):
                def ask(*_a, **_k):
                    raise OSError("no answer")
                return ask

        client, notes = Client(), []
        sink = SimpleNamespace(rows=lambda _rows: None, note=notes.append)
        with patch.object(mobile_app._app, "client", lambda: client), \
                patch.object(mobile_app._app, "fetcher", lambda: None), \
                patch.object(mobile_app, "_scholar_blocked", lambda: ""), \
                patch("builtins.print"):
            for said, query in (("CourtListener's limit was reached.",
                                 "smith v jones"), ("", "410 U.S. 113")):
                client.said = said
                mobile_app.search(query, sink)
        self.assertEqual(notes[0], "CourtListener's limit was reached.")
        self.assertIn("could not be reached", notes[-1])

    def test_marylands_appellate_court_by_the_name_it_had(self):
        for year, court in (("2020", "Md. Ct. Spec. App."),
                            ("2024", "Md. App. Ct.")):
            self.assertEqual(mobile_app._row(
                {"name": "Doe v. Roe", "cite": "1 A.3d 1", "year": year,
                 "court": "mdctspecapp"}, "")["court"], court)


class ResolveTests(unittest.TestCase):
    def test_a_courts_own_number_for_a_case(self):
        target = self.opens("State v. Sax, 2015-Ohio-77")
        self.assertEqual(target["type"], "case")
        self.assertEqual(target["ref"]["cite"], "2015 Ohio 77")

    def opens(self, text):
        found = mobile_app.resolve(text)
        return json.loads(found) if found else None

    def test_citations_open_what_they_cite(self):
        for text, kind, spec in (
                ("42 U.S.C. § 1983", "usc", "42:1983:"),
                ("29 CFR 1614.105(a)(1)", "cfr", "29:1614.105:a,1"),
                ("Fed. R. Civ. P. 12(b)(6)", "rule", "frcp:12:b,6"),
                ("U.S. Const. amend. XIV, § 1", "const", "amend:14:1")):
            with self.subTest(text):
                target = self.opens(text)
                self.assertEqual((target["type"], target["kind"],
                                  target["spec"]), ("statute", kind, spec))

    def test_a_case_is_opened_at_the_page_cited(self):
        target = self.opens("Roe v. Wade, 410 U.S. 113, 153 (1973)")
        self.assertEqual(target, {"type": "case", "ref": {
            "cite": "410 U.S. 113", "name": "Roe v. Wade", "pin": "153",
            "year": "1973"}})

    def test_a_part_of_the_cfr_opens_its_contents(self):
        target = self.opens("29 CFR part 1614, subpart A")
        self.assertEqual(target, {
            "type": "unit", "address": "cfr|29/part:1614/subpart:A",
            "label": "29 C.F.R. pt. 1614, subpt. A"})

    def test_an_old_book_is_opened_at_the_page_cited(self):
        page = {"type": "browse", "url": "https://archive.org/details/"
                                         "acompletecollec23howegoog/page/n20"}
        self.assertEqual(self.opens("Raleigh's Case, 2 How. St. Tr. 1, 15"), page)
        # And from a link in an opinion.
        text = "See Raleigh's Case, 2 How. St. Tr. 1, 15-16 (1603)."
        from citations import detect_links
        (_s, _e, action), = detect_links(text)
        self.assertEqual(json.loads(mobile_app.follow(*action, text)), page)

    def test_an_english_case_is_opened_at_the_page_cited(self):
        case = self.opens("Hadley v. Baxendale, 156 Eng. Rep. 145, 151")
        self.assertEqual(case["type"], "engrep")
        case = case["case"]
        self.assertEqual((case["name"], case["before"], case["after"],
                          case["page"], case["mark"]),
                         ("Hadley v. Baxendale",
                          "Hadley v. Baxendale, 156 Eng. Rep. 145", "(1854)",
                          6, ""))
        # By the original report, whose pages the reprint marks.
        case = self.opens("9 Exch. 341, 354")["case"]
        self.assertEqual((case["num"], case["page"], case["mark"]),
                         (296, 0, "354"))

    def test_which_of_several_english_cases_is_asked(self):
        target = self.opens("21 Eng. Rep. 86")
        self.assertEqual(target["type"], "choose")
        self.assertEqual(len(target["choices"]), 3)
        self.assertEqual(target["choices"][0]["target"]["type"], "engrep")

    def test_a_committee_report_is_looked_for(self):
        # GovInfo's link to a report in parts, or one it lacks, is an error.
        target = self.opens("H.R. Rep. No. 104-469, at 123 (1995)")
        self.assertEqual((target["type"], target["label"]),
                         ("lookup", "H.R. Rep. No. 104-469, at 123 (1995)"))
        find = "leghist_fetch.find"
        with patch(find, return_value=SimpleNamespace(
                url="https://a/b.pdf#page=123", title="H.R. Rep.", note="")):
            got = json.loads(mobile_app.look_up("leghist", target["value"]))
        self.assertEqual(got, {"type": "pdf", "title": "H.R. Rep.",
                               "url": "https://a/b.pdf#page=123"})
        with patch(find, side_effect=mobile_app.leghist_fetch.Unavailable(
                "No free copy.", "https://hathi/")):
            got = json.loads(mobile_app.look_up("leghist", target["value"]))
        self.assertEqual((got["type"], got["title"]), ("choose", "No free copy."))
        self.assertEqual([c["target"]["type"] for c in got["choices"]],
                         ["browse", "browse"])
        # A conference report is some pages of a day of the Record.
        url = "https://a/day.pdf#page=184&pages=184-209"
        with patch("leghist_fetch.linked_pages", return_value=b"%PDF-some") as cut:
            for _ in range(2):
                shown = json.loads(mobile_app.pdf(url))
        cut.assert_called_once_with(url)
        self.assertEqual((Path(shown["path"]).read_bytes(), shown["page"]),
                         (b"%PDF-some", 0))
        with patch(find, side_effect=mobile_app.leghist_fetch.Unasked("Offline.")):
            got = json.loads(mobile_app.look_up("leghist", target["value"]))
        self.assertEqual(got, {"type": "none", "message": "Offline."})

    def test_a_page_of_the_debates_opens_by_itself(self):
        for typed, pdf, page in (
                ("Cong. Globe, 39th Cong., 1st Sess. 2765 (1866)",
                 "congress-39-session-1", 2),
                ("116 Cong. Rec. 37,264 (1970)", "GPO-CRECB-1970-pt28-1", 1)):
            target = self.opens(typed)
            self.assertEqual((target["type"], target["label"]),
                             ("lookup", typed))
            got = json.loads(mobile_app.look_up("leghist", target["value"]))
            self.assertEqual((got["type"], got["title"]), ("pdf", typed))
            self.assertIn(pdf, got["url"])
            self.assertNotIn("note", got)
            with patch("leghist_fetch.linked_pages", return_value=b"%PDF-x"):
                self.assertEqual(json.loads(mobile_app.pdf(got["url"]))["page"],
                                 page)

    def test_one_that_is_not_there(self):
        target = self.opens("Cong. Globe, 39th Cong., 1st Sess. 9765 (1866)")
        got = json.loads(mobile_app.look_up("leghist", target["value"]))
        self.assertEqual((got["type"], [c["label"] for c in got["choices"]]),
                         ("choose", ["Look on Congress.gov"]))

    def test_a_volume_of_the_globe_is_not_fetched_whole(self):
        with patch("leghist_fetch.linked_pages", return_value=None), \
                patch.object(mobile_app, "_pdf_file") as whole:
            got = json.loads(mobile_app.pdf(
                "https://www.congress.gov/x.pdf#page=3&pages=1-9"))
        whole.assert_not_called()
        self.assertIn("Congress.gov", got["error"])

    def test_a_name_is_not_a_citation(self):
        self.assertIsNone(self.opens("Roe v. Wade"))

    def test_only_web_pages_are_browsed_to(self):
        target = json.loads(mobile_app.follow("scholar", CASE, "Roe v. Wade"))
        self.assertEqual(target["ref"]["scholar"], CASE)


class SuggestTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        mobile_app.warm()

    def test_a_name_half_typed(self):
        rows = json.loads(mobile_app.suggest("palsgraf"))
        self.assertEqual(rows[0]["detail"], "248 N.Y. 339")
        self.assertEqual(rows[0]["key"], "case:248 ny 339")


class SearchTests(unittest.TestCase):
    def test_what_is_known_is_found_with_no_connection(self):
        said = SimpleNamespace(last=[], notes=[])
        sink = SimpleNamespace(
            rows=lambda text: setattr(said, "last", json.loads(text)),
            note=said.notes.append)
        mobile_app.search("Marbury v. Madison", sink)
        self.assertEqual(said.last[0]["name"], "Marbury v. Madison")
        self.assertEqual(len({row["key"] for row in said.last}),
                         len(said.last))

    def test_one_case_from_two_sources_is_one_row(self):
        shown = []
        results = mobile_app._Results("Roe v. Wade", SimpleNamespace(
            rows=lambda text: shown.append(json.loads(text))))
        results.add({"name": "Roe v. Wade", "cite": "410 U.S. 113",
                     "year": "1973", "court": "scotus"}, "")
        results.add({"name": "Roe v. Wade", "cite": "410 U.S. 113",
                     "year": "1973", "court": "scotus", "scholar": CASE},
                    "Google Scholar", snippet="held")
        self.assertEqual(len(shown[-1]), 1)
        self.assertEqual(shown[-1][0]["ref"]["scholar"], CASE)
        self.assertEqual(shown[-1][0]["snippet"], "held")


class CaseTextTests(unittest.TestCase):
    REF = json.dumps({"name": "A v. B", "cite": "381 U.S. 479"})

    def setUp(self):
        mobile_app.clear_kept()
        self.addCleanup(mobile_app.clear_kept)

    def answer(self, scholar, other, **kwargs):
        with patch.object(mobile_app, "_scholar_text", scholar), \
                patch.object(mobile_app, "_other_text", other), \
                patch.object(mobile_app.case_records, "cited_case_item",
                             lambda *_a, **_k: {}):
            return json.loads(mobile_app.case_text(self.REF, **kwargs))

    @staticmethod
    def text(source):
        item = {"caseName": "Griswold v. Connecticut",
                "citation": ["381 U.S. 479"], "dateFiled": "1965-06-07",
                "court_id": "scotus"}
        return lambda ref, _item: mobile_app._text_answer(
            ref, item, opinion(Span("a "), Span("*480", pagenum=True),
                               Span(" b")), source, "")

    def test_scholar_is_preferred_and_the_other_read_without_it(self):
        self.assertEqual(self.answer(self.text("S"), self.text("O"))[
            "source"], "S")
        mobile_app.clear_kept()
        got = self.answer(lambda *_a: None, self.text("O"))
        self.assertEqual(got["source"], "O")
        self.assertEqual(got["title"], "Griswold v. Connecticut, 381 U.S. "
                         "479 (1965)")
        self.assertTrue(got["cited_pages"])

    def test_scholar_is_asked_by_another_citation_if_it_lacks_the_first(self):
        item = {"caseName": "A v. B", "citation": ["154 A.D.2d 456",
                                                   "546 N.Y.S.2d 234"]}
        for absent, asked in (
                (True, ["546 N.Y.S.2d 234", "154 A.D.2d 456"]),
                (False, ["546 N.Y.S.2d 234"])):     # it did not answer
            fetcher = mock.Mock()
            fetcher.fetch_by_citation.return_value = None
            fetcher.last_fetch_absent.return_value = absent
            with patch.object(mobile_app._app, "fetcher", lambda: fetcher), \
                    patch.object(mobile_app, "scholar_named_hit",
                                 return_value=None):
                mobile_app._scholar_text({"cite": "546 N.Y.S.2d 234"}, item)
            self.assertEqual([call.args[0] for call in
                              fetcher.fetch_by_citation.call_args_list], asked)

    def test_one_off_scholar_s_list_is_opened_there_before_others_are_asked(
            self):
        sent, asked = [], []
        fetcher = mock.MagicMock()
        fetcher.fetch_by_url.side_effect = sent.append

        def slowly(ref, item):
            time.sleep(0.3)
            return self.text("S")(ref, item)

        def other(ref, item):
            asked.append(ref)
            return self.text("O")(ref, item)
        ref = json.dumps({**json.loads(self.REF), "scholar": CASE})
        with patch.object(mobile_app._app, "fetcher", lambda: fetcher), \
                patch.object(mobile_app, "SCHOLAR_HEAD_START_S", 0.0), \
                patch.object(self, "REF", ref, create=True):
            self.assertEqual(self.answer(slowly, other)["source"], "S")
            self.assertEqual((sent, asked), ([CASE], []))
            # Whoever else has it is asked once Scholar has failed.
            mobile_app.clear_kept()
            self.assertEqual(self.answer(lambda *_a: None, other)["source"],
                             "O")

    def test_an_order_in_a_recent_case_is_not_taken_for_its_opinion(self):
        case = mobile_app.scotus_index.Case(
            609, 719, "2026-06-30", "o", 500, "Trump v. Barbara", (),
            "25-365", "")
        ref = {**mobile_app._suggested_ref(case), "scholar": CASE}
        self.assertEqual((ref["date"], ref["docket"]),
                         ("2026-06-30", "25-365"))
        fetcher = mock.Mock()
        fetcher.fetch_by_url.return_value = CASE, "January 12"
        fetcher.fetch_by_citation.return_value = "url", "June 30"
        read = []
        with patch.object(mobile_app._app, "fetcher", lambda: fetcher), \
                patch.object(mobile_app.recent_scotus, "case_cited",
                             lambda *_a: case), \
                patch.object(mobile_app.search_ranking, "page_decided_on",
                             lambda page, _day: page[1] == "June 30"), \
                patch.object(mobile_app, "_read_scholar",
                             lambda _ref, _item, url, html: read.append(html)):
            mobile_app._scholar_text(ref, mobile_app._known_item(ref))
            fetcher.fetch_by_citation.return_value = None
            mobile_app._scholar_text(ref, mobile_app._known_item(ref))
        self.assertEqual(read, ["June 30", "January 12"])

    def test_a_text_read_before_needs_no_connection(self):
        def fails(*_args):
            raise requests.ConnectionError("down")
        self.answer(self.text("S"), fails)
        self.assertEqual(self.answer(fails, fails)["source"], "S")
        self.assertEqual(self.answer(fails, fails, again=True)["source"], "S")

    def test_one_that_cites_another_opens_where_it_does(self):
        text = lambda ref, _item: mobile_app._text_answer(
            ref, {"caseName": "A v. B", "citation": ["381 U.S. 479"],
                  "dateFiled": "1965-06-07", "court_id": "scotus"},
            opinion(Span("It begins "), Span("*480", pagenum=True),
                    Span(" here. As in "), Span("Roe v. Wade", italic=True),
                    Span(", <so> held.")), "S", "")
        ref = {**json.loads(self.REF), "citing": {
            "passage": [], "names": ["Roe v. Wade"],
            "cites": ["410 U.S. 113"], "year": "1973"}}
        with patch.object(self.__class__, "REF", json.dumps(ref)):
            got = self.answer(text, text)
        start = len("It begins *480 here. As in ")
        self.assertEqual(got["at"], f"0:{start}:0:{start + 11}")
        self.assertNotIn("citing", got["ref"])
        # What is kept of it is not at that place; its scan opens there.
        self.assertNotIn("at", self.answer(text, text))
        with patch.object(mobile_app, "_scan_answer",
                          return_value={"error": "x"}) as scan, \
                patch.object(mobile_app.scan_finder, "find_scan",
                             return_value="u"), \
                patch.object(mobile_app.case_records, "cited_case_item",
                             lambda *_a, **_k: {}):
            mobile_app.case_scan(json.dumps(ref))
        self.assertEqual(scan.call_args[0][0]["pin"], "480")

    def test_none_is_said_plainly(self):
        self.assertIn("error", self.answer(lambda *_a: None,
                                           lambda *_a: None))


class LongTextTests(unittest.TestCase):
    """A long opinion is shown before its citations are read."""

    def setUp(self):
        mobile_app.clear_kept()

    def test_its_links_come_after_it(self):
        parts = opinion(Span("x " * 20000 + "See 410 U.S. 113, 153."),
                        notes=[[Span("1", fndef="1"), Span(" No links.")]])
        parts[0].blocks.insert(0, Block(spans=[Span("Nothing cited.")]))
        ref = {"cite": "381 U.S. 479"}
        found = mobile_app._text_answer(ref, {
            "caseName": "Griswold v. Connecticut",
            "citation": ["381 U.S. 479"], "court_id": "scotus"}, parts,
            "S", "")
        self.assertNotIn("gc://", found["html"])
        with patch.object(mobile_app, "_find_text", return_value=found):
            shown = json.loads(mobile_app.case_text(json.dumps(ref)))
        got = json.loads(mobile_app.case_links(shown["links"]))
        self.assertEqual([number for number, _words in got["changed"]], [1])
        self.assertIn("gc://open?k=cite", got["changed"][0][1])
        self.assertEqual(got["html"], page_html.opinion_html(parts)[0])
        # And they are in what is kept.
        with patch.object(mobile_app, "_find_text", return_value=None):
            again = json.loads(mobile_app.case_text(json.dumps(ref)))
        self.assertEqual(again["html"], got["html"])
        self.assertNotIn("links", again)

    def test_a_short_one_has_its_links_at_once(self):
        found = mobile_app._text_answer({}, {}, opinion(
            Span("See 410 U.S. 113.")), "S", "")
        self.assertIn("gc://", found["html"])
        self.assertNotIn("links", found)


class WordFileTests(unittest.TestCase):
    W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"

    def written(self, html):
        path = Path(_ROOM.name) / "text.docx"
        mobile_app.word_document(html, "Roe & Co. v. Wade", str(path))
        with zipfile.ZipFile(path) as file:
            return {name: ElementTree.fromstring(file.read(name))
                    for name in file.namelist()}

    def words(self, xml):
        return ["".join(t.text or "" for t in p.iter(self.W + "t"))
                for p in xml.iter(self.W + "p")]

    def test_notes_are_the_documents_own_and_pages_are_marked(self):
        parts = opinion(
            Span("The "), Span("*154", pagenum=True), Span("text", italic=True),
            Span("7", fnref="7"), Span(", 410 U.S. 113."),
            notes=[[Span("7", fndef="7"), Span("The note.")]])
        found = self.written(page_html.opinion_html(parts)[0])
        body = self.words(found["word/document.xml"])
        self.assertEqual(body, ["Roe & Co. v. Wade", "Opinion",
                                "The [*154] text7, 410 U.S. 113."])
        self.assertEqual(self.words(found["word/footnotes.xml"])[2:],
                         ["7 The note."])
        self.assertEqual(len(list(found["word/document.xml"].iter(
            self.W + "footnoteReference"))), 1)

    def test_a_statute_without_its_notes(self):
        found = self.written(
            '<section class="statute"><h2>§ 1. Title</h2><p class="body in2">'
            '<b>(a)</b> Text</p><div class="table"><table><tr><th>A</th>'
            "<td>B</td></tr></table></div></section><details><summary>Notes"
            "</summary><p>Left out</p></details>")
        self.assertEqual(
            [w for w in self.words(found["word/document.xml"]) if w],
            ["Roe & Co. v. Wade", "§ 1. Title", "(a) Text", "A", "B"])


class KeptScanTests(unittest.TestCase):
    def test_only_a_pdf_is_kept(self):
        url, got = "https://www.commonlii.org/a.pdf", Path(_ROOM.name) / "part"
        got.write_bytes(b"<html>Just a moment")
        self.assertEqual(mobile_app.keep_scan(url, str(got)), "")
        self.assertEqual(mobile_app.kept_scan(url), "")
        got.write_bytes(b"%PDF-1.4 scan")
        kept = mobile_app.keep_scan(url, str(got))
        self.assertEqual(mobile_app.kept_scan(url), kept)
        self.assertEqual(Path(kept).read_bytes(), b"%PDF-1.4 scan")


class RecentTests(unittest.TestCase):
    def test_names_the_homepage_adds_to(self):
        self.assertEqual(
            mobile_app._listed_name("FCC v. Brown (26A476) (Per Curiam)"),
            ("FCC v. Brown", "26A476", "Per curiam"))
        self.assertEqual(mobile_app._listed_name("Doe v. Roe"),
                         ("Doe v. Roe", "", ""))

    def test_a_case_in_both_of_the_courts_lists_is_listed_once(self):
        home = SimpleNamespace(
            name="FCC v. Brown (26A476) (Per Curiam)", docket="",
            date="October 14, 2026", opinion_url="https://x/a.pdf",
            description="Stayed.")
        table = SimpleNamespace(
            name="FCC v. Brown", docket="26A476", date="2026-10-14",
            opinion_url="https://x/b.pdf", description="Stayed.",
            citation="610 U.S. 1", author="PC")
        with patch.object(mobile_app.scotus_recent, "latest_opinions",
                          lambda: ([home], [table], [])):
            rows = json.loads(mobile_app.recent_opinions())["opinions"]
        self.assertEqual([row["ref"]["cite"] for row in rows], ["610 U.S. 1"])

    def test_a_slip_opinion_is_cited_by_its_docket_and_day(self):
        pieces = mobile_app._citation_pieces({
            "caseName": "Salazar v. Paramount Global", "court_id": "scotus",
            "docketNumber": "25-459", "dateFiled": "2026-12-09"})
        self.assertEqual(pieces["title"], "Salazar v. Paramount Glob., "
                         "No. 25-459 (U.S. Dec. 9, 2026)")


class ScholarPageTests(unittest.TestCase):
    def state(self, url, html, at=None):
        return mobile_scholar.page_state(url, at or url, html)

    def test_what_a_page_is(self):
        opinion_page = '<div id="gs_opinion"><p>Held.</p></div>'
        self.assertEqual(self.state(CASE, opinion_page), "page")
        self.assertEqual(self.state(CASE, "<body></body>"), "wait")
        self.assertEqual(self.state(
            CASE, opinion_page, "https://accounts.google.com/x"), "blocked")
        self.assertEqual(self.state(
            CASE, '<form id="captcha-form"><div class="g-recaptcha"></div>'
            "</form>", "https://www.google.com/sorry/index?continue=x"),
            "challenge")

    def test_only_scholar_is_asked(self):
        browser = mobile_scholar.WebViewBrowser(None)
        with self.assertRaises(Exception):
            browser.fetch("https://example.com/", solve=False)


if __name__ == "__main__":
    unittest.main()
