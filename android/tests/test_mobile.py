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
import unittest
import zipfile
from pathlib import Path
from types import SimpleNamespace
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

import mobile_app  # noqa: E402
import mobile_oyez  # noqa: E402
import mobile_scholar  # noqa: E402
import page_html  # noqa: E402
from google_scholar import Block, OpinionPart, Span  # noqa: E402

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


class OpinionHtmlTests(unittest.TestCase):
    def test_a_citation_is_a_link_that_says_what_it_opens(self):
        html, _ = page_html.opinion_html(
            opinion(Span("See Roe v. Wade, 410 U. S. 113, 153 (1973).")))
        self.assertIn('class="c" href="gc://open?k=cite&amp;v=410', html)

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


class ResolveTests(unittest.TestCase):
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

    def test_a_text_read_before_needs_no_connection(self):
        def fails(*_args):
            raise requests.ConnectionError("down")
        self.answer(self.text("S"), fails)
        self.assertEqual(self.answer(fails, fails)["source"], "S")
        self.assertEqual(self.answer(fails, fails, again=True)["source"], "S")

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
