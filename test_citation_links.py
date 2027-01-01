"""Citation-link spans and the U.S. Reports file name.

``citations.detect_links`` decides both *what* a citation opens and *how much
text* turns blue, for every PDF the app shows with a link overlay — slip
opinions, U.S. Reports excerpts, and imported briefs.  These tests pin the span
behaviour, which is easy to regress by widening a reporter regex.

The file-name half is exercised by lifting ``build_default_filename`` out of
``courtlistener_gui`` with ``ast``: that module imports tkinter, which is not
needed for — and often not available to — a headless test run.
"""

import re
import unittest
from types import SimpleNamespace

import citations
import cite_forms
from citations import _valid_case_reporter, detect_links
import federal_register
import text_links
from scan_names import build_default_filename


def _spans(text: str):
    """(highlighted text, action) for every link in *text*."""
    return [(text[s:e], a) for s, e, a in detect_links(text)]


class RunningHeadTests(unittest.TestCase):
    """The "Cite as:" head cites the opinion being read — never a link."""

    def test_bound_volume_running_head_is_not_linked(self):
        text = ("Cite as: 583 U. S. 48 (2018) 49\n"
                "See Illinois v. Wardlow, 528 U. S. 119, 124.")
        self.assertEqual(
            _spans(text),
            [("Illinois v. Wardlow, 528 U. S. 119, 124",
              ("cite", "528 U.S. 119@124"))],
        )

    def test_unpaged_slip_running_head_is_not_linked(self):
        self.assertEqual(_spans("Cite as: 609 U. S. ___ (2026) 3"), [])

    def test_running_head_does_not_become_an_id_antecedent(self):
        # The head sits between one page's text and the next, so letting it
        # register would point the following "Id." at the opinion itself.
        text = ("See Illinois v. Wardlow, 528 U. S. 119, 124.\n"
                "Cite as: 583 U. S. 48 (2018) 49\n"
                "Id., at 125.")
        self.assertEqual(
            _spans(text)[-1], ("Id., at 125", ("cite", "528 U.S. 119@125")))

    def test_name_grab_cannot_reach_back_through_a_running_head(self):
        text = ("of privacy,\nCite as: 583 U. S. 48 (2018) 49\n"
                "534 U. S. 266, 277 (2002)")
        self.assertEqual(
            _spans(text), [("534 U. S. 266, 277 (2002)",
                            ("cite", "534 U.S. 266@277"))])


def _across_pages(*pages: str) -> str:
    """The pages as the PDF viewer scans them: each page's furniture read as
    spaces, and the pages run together with a line break between."""
    return "\n".join(
        citations._blank(p, citations.page_furniture(p)) for p in pages)


class ReportsRunningHeadTests(unittest.TestCase):
    """A citation broken across a U.S. Reports page runs through the next
    page's running head, which is furniture, not text."""

    def test_a_short_form_broken_across_a_recto_head(self):
        # California v. Acevedo, 500 U.S. at 574-575.
        text = _across_pages(
            "Chadwick, 433 U. S. 1 (1977). It was said to \"control the "
            "outcome\" of various searches. 433",
            "CALIFORNIA v. ACEVEDO\r\n565 Opinion of the Court\r\n"
            "U. S., at 22. The rule also was so confusing")
        self.assertEqual(
            [a for _s, _e, a in detect_links(text)][-1],
            ("cite", "433 U.S. 1@22"))

    def test_a_full_cite_broken_across_a_verso_head(self):
        text = _across_pages(
            "have added at least two more. California v. Carney, 471",
            "OCTOBER TERM, 1990\r\nSCALIA, J., concurring in judgment "
            "500 U. S.\r\nU. S. 386 (1985) (searches of mobile homes);")
        self.assertIn(("cite", "471 U.S. 386"),
                      [a for _s, _e, a in detect_links(text)])

    def test_the_head_is_never_read_as_a_citation(self):
        # "500 U. S." ends the head; the next page may open on a number.
        text = _across_pages(
            "the automobile.",
            "OCTOBER TERM, 1990\r\nOpinion of the Court 500 U. S.\r\n"
            "567 persons were stopped")
        self.assertEqual(detect_links(text), [])

    def test_govinfo_slug_and_cite_as_head(self):
        page = ("549US2 Unit: $U19 [03-28-10 12:27:20] PAGES PGT: OPIN\r\n"
                "Cite as: 549 U. S. 384 (2007) 387 \r\n"
                "Opinion of the Court \r\n"
                "U. S. 261, 276 (1985). The claim accrued")
        text = _across_pages("under Wilson v. Garcia, 471", page)
        self.assertIn(("cite", "471 U.S. 261@276"),
                      [a for _s, _e, a in detect_links(text)])

    def test_a_brief_header_over_prose_is_not_a_head(self):
        page = "SMITH v. JONES\r\nSee Carroll v. United States,\r\n267 U.S. 132"
        self.assertEqual(citations.page_furniture(page), [])


class CaseCiteSpanTests(unittest.TestCase):
    """Blue covers the citation a reader sees, not the reporter fragment."""

    def test_name_through_pincite_and_year(self):
        text = "asked United States v. Arvizu, 534 U. S. 266, 277 (2002), whether"
        self.assertEqual(
            _spans(text),
            [("United States v. Arvizu, 534 U. S. 266, 277 (2002)",
              ("cite", "534 U.S. 266@277"))],
        )

    def test_court_and_year_parenthetical_is_included(self):
        text = "See Ortberg v. United States, 81 A. 3d 303, 308 (D. C. 2013)."
        self.assertEqual(
            _spans(text)[0][0],
            "Ortberg v. United States, 81 A. 3d 303, 308 (D. C. 2013)")

    def test_a_name_starts_after_the_semicolon_before_it(self):
        # California v. Acevedo, 500 U.S. at 582 (Scalia, J.): "Chimel" is
        # the case cited just before — clicked, it opened Coolidge.
        text = ("See generally Chimel v. California, 395 U. S. 752 (1969). "
                "See Chimel; Coolidge v. New Hampshire, 403 U. S. 443 (1971).")
        self.assertEqual(
            _spans(text)[-1],
            ("Coolidge v. New Hampshire, 403 U. S. 443 (1971)",
             ("cite", "403 U.S. 443")))

    def test_a_signal_hyphenated_at_a_line_end_is_still_a_signal(self):
        # The scan's text layer marks the break inside "Com-pare" with U+FFFE.
        text = ("searches of structures.) Com\ufffepare Harris v. United "
                "States, 331 U. S. 145 (1947), with Johnson")
        self.assertEqual(
            _spans(text)[0][0], "Harris v. United States, 331 U. S. 145 (1947)")

    def test_a_footnote_number_run_into_the_name_is_not_the_name(self):
        text = ('of the search or seizure."\r\n12Illinois v. Rodriguez, '
                "497 U. S. 177 (1990); Florida v. Wells, 495 U. S. 1 (1990)")
        self.assertEqual(
            [s for s, _a in _spans(text)],
            ["Illinois v. Rodriguez, 497 U. S. 177 (1990)",
             "Florida v. Wells, 495 U. S. 1 (1990)"])

    def test_explanatory_parenthetical_is_excluded(self):
        text = "Pringle, 540 U.S. 366, 372 (2003) (holding that totality controls)."
        self.assertEqual(_spans(text)[0][0], "Pringle, 540 U.S. 366, 372 (2003)")

    def test_a_docket_number_before_the_cite_is_part_of_it(self):
        # The number is no name: the name is the caption before it.  (Dated
        # by year alone, the opinion can't be told from the docket's other
        # filings, but its docket is found: the link opens that.)
        import json
        text = ("But Foxtons, Inc. v. Cirri Germain Realty, No. 05-cv-1234, "
                "2008 WL 465653 (D.N.J. 2008) is a federal case.")
        (span, (kind, spec)), = _spans(text)
        self.assertEqual(
            span, "Foxtons, Inc. v. Cirri Germain Realty, No. 05-cv-1234, "
                  "2008 WL 465653 (D.N.J. 2008)")
        self.assertEqual(kind, "recap")
        self.assertEqual(json.loads(spec), {
            "cite": "2008 WL 465653", "docket": "05-cv-1234", "court": "njd",
            "year": "2008", "name": "Foxtons, Inc. v. Cirri Germain Realty"})
        # A state court's unpublished opinion is not linked at all.
        self.assertEqual(
            _spans("But Foxtons, Inc. v. Cirri Germain Realty, No. "
                   "A-61210-05T3, 2008 WL 465653 (N.J. Super. Ct. App. Div. "
                   "Feb. 22, 2008) is a state case."), [])

    def test_a_docket_number_the_lines_broke(self):
        # Zitzow v. Auto-Owners Ins. Co., as a cert petition's lines broke
        # its docket: the RECAP lookup had no docket, and no name.
        import json
        text = ("See also Zitzow v. AutoOwners Ins. Co., No. 1:21-\ncv-3, 2022 "
                "WL 1787110, at *5 (E.D. Tenn. March 7, 2022)\n(discussing)")
        (span, (kind, spec)), = _spans(text)
        self.assertEqual(kind, "recap")
        self.assertTrue(span.startswith("Zitzow v. AutoOwners Ins. Co., No."))
        spec = json.loads(spec)
        self.assertEqual((spec["docket"], spec["name"], spec["court"]),
                         ("1:21-cv-3", "Zitzow v. AutoOwners Ins. Co.",
                          "tned"))
        # A slip opinion cited by docket alone, too.
        (_span, (kind, spec)), = _spans(
            "Peninsula Pathology Assocs. v. Am. Int'l Indus., No. 23-\n1971 "
            "(4th Cir. Feb. 12, 2024).")
        self.assertEqual((kind, json.loads(spec)["docket"]),
                         ("recap", "23-1971"))

    def test_multi_word_party_names(self):
        text = ("The Court in District of Columbia v. Wesby, 583 U. S. 48, 57 "
                "(2018), held otherwise.")
        self.assertEqual(
            _spans(text)[0][0],
            "District of Columbia v. Wesby, 583 U. S. 48, 57 (2018)")

    def test_corporate_name_with_internal_abbreviations(self):
        text = ("See Care One Mgmt., LLC v. United Healthcare Workers E., "
                "43 F. 4th 126, 130 (3d Cir. 2022).")
        self.assertEqual(
            _spans(text)[0][0],
            "Care One Mgmt., LLC v. United Healthcare Workers E., "
            "43 F. 4th 126, 130 (3d Cir. 2022)")

    def test_in_re_name(self):
        text = "As held in In re Winship, 397 U. S. 358, 364 (1970), the bar is high."
        self.assertEqual(_spans(text)[0][0],
                         "In re Winship, 397 U. S. 358, 364 (1970)")

    def test_signal_word_is_not_part_of_the_name(self):
        text = "See also Devenpeck v. Alford, 543 U. S. 146, 155 (2004)."
        self.assertEqual(_spans(text)[0][0],
                         "Devenpeck v. Alford, 543 U. S. 146, 155 (2004)")

    def test_previous_sentence_is_not_swallowed(self):
        text = ("That violates the Fourth Amendment. United States v. Arvizu, "
                "534 U. S. 266 (2002).")
        self.assertEqual(_spans(text)[-1][0],
                         "United States v. Arvizu, 534 U. S. 266 (2002)")

    def test_closing_quote_does_not_hide_the_sentence_end(self):
        text = ('protects the “Fourth Amendment.” White v. Pauly, '
                '580 U. S. 73, 79 (2017).')
        self.assertEqual(_spans(text)[-1][0],
                         "White v. Pauly, 580 U. S. 73, 79 (2017)")

    def test_additional_pin_pages_become_their_own_links(self):
        # Each pin page opens the page the opinion actually pointed at, and the
        # blue runs unbroken across both.
        text = "See Devenpeck v. Alford, 543 U. S. 146, 149, 155–156 (2004)."
        self.assertEqual(
            _spans(text),
            [("Devenpeck v. Alford, 543 U. S. 146, 149",
              ("cite", "543 U.S. 146@149")),
             (", 155–156 (2004)", ("cite", "543 U.S. 146@155"))],
        )

    def test_citation_wrapped_across_a_line_break(self):
        text = "relied on Maryland v.\nPringle, 540 U. S. 366, 371 (2003)."
        self.assertEqual(_spans(text)[0][0],
                         "Maryland v.\nPringle, 540 U. S. 366, 371 (2003)")


class MultiplePinCiteTests(unittest.TestCase):
    """A citation to several pages is several links, one per page."""

    def test_second_pin_opens_the_second_page(self):
        text = ('it concluded that the panel was "foreign or international". '
                "5 F. 4th 216, 225, 228 (2021). We granted certiorari.")
        self.assertEqual(
            _spans(text),
            [("5 F. 4th 216, 225", ("cite", "5 F. 4th 216@225")),
             (", 228 (2021)", ("cite", "5 F. 4th 216@228"))],
        )

    def test_three_pin_pages(self):
        text = "See 5 F. 4th 216, 225, 228, 231 (2021)."
        self.assertEqual(
            [a[1] for _t, a in _spans(text)],
            ["5 F. 4th 216@225", "5 F. 4th 216@228", "5 F. 4th 216@231"],
        )

    def test_the_blue_runs_unbroken_across_the_segments(self):
        # Each later segment starts at its own comma, so there is no black gap.
        text = "See 5 F. 4th 216, 225, 228 (2021)."
        spans = detect_links(text)
        for (_s, prev_end, _a), (next_start, _e, _a2) in zip(spans, spans[1:]):
            self.assertEqual(prev_end, next_start)

    def test_a_parallel_cite_is_not_read_as_a_pin_page(self):
        text = "See Smith v. Jones, 123 Mass. 556, 510 A.2d 562 (1986)."
        self.assertNotIn("510", _spans(text)[0][0])

    def test_short_cite_with_a_second_pin_page(self):
        text = ("Intel Corp. v. Advanced Micro Devices, Inc., 542 U. S. 241, "
                "258 (2004). It rendered reviewable rulings. "
                "Intel, 542 U. S., at 254–255, 258.")
        self.assertEqual(
            _spans(text)[-2:],
            [("Intel, 542 U. S., at 254–255", ("cite", "542 U.S. 241@254")),
             (", 258", ("cite", "542 U.S. 241@258"))],
        )

    def test_id_with_a_second_pin_page(self):
        text = ("United States v. Miller, 753 F.2d 19 (3d Cir. 1985). "
                "Id. at 23, 24.")
        self.assertEqual(
            _spans(text)[-2:],
            [("Id. at 23", ("cite", "753 F.2d 19@23")),
             (", 24", ("cite", "753 F.2d 19@24"))],
        )


class FootnotePinCiteTests(unittest.TestCase):
    """"200 U.S. 12, 13 n.4" cites note 4, not page 13.

    Bluebook rule 3.2(b) names the page a note is *called* on and then the
    note; the whole thing is one citation, so the note number belongs inside
    the link and the link has to open the note."""

    def test_note_rides_into_the_pin_and_the_link_covers_it(self):
        text = "See Smith v. Jones, 200 U.S. 12, 13 n.4 (1906)."
        self.assertEqual(
            _spans(text),
            [("Smith v. Jones, 200 U.S. 12, 13 n.4 (1906)",
              ("cite", "200 U.S. 12@13n4"))],
        )

    def test_space_after_the_marker(self):
        text = "See Smith v. Jones, 200 U.S. 12, 13 n. 4 (1906)."
        self.assertEqual(
            _spans(text),
            [("Smith v. Jones, 200 U.S. 12, 13 n. 4 (1906)",
              ("cite", "200 U.S. 12@13n4"))],
        )

    def test_several_notes(self):
        text = "See Smith v. Jones, 200 U.S. 12, 13 nn.4-5 (1906)."
        self.assertEqual(
            _spans(text)[0], ("Smith v. Jones, 200 U.S. 12, 13 nn.4-5 (1906)",
                              ("cite", "200 U.S. 12@13n4,5")),
        )

    def test_page_and_note_together(self):
        text = "See Smith v. Jones, 200 U.S. 12, 13 & n.4 (1906)."
        self.assertEqual(
            _spans(text)[0][1], ("cite", "200 U.S. 12@13n4"))

    def test_note_on_a_page_range(self):
        text = "See Smith v. Jones, 200 U.S. 12, 13-14 n.4 (1906)."
        self.assertEqual(
            _spans(text),
            [("Smith v. Jones, 200 U.S. 12, 13-14 n.4 (1906)",
              ("cite", "200 U.S. 12@13n4"))],
        )

    def test_spelled_out_note(self):
        text = "See Smith v. Jones, 200 U.S. 12, 13 note 4 (1906)."
        self.assertEqual(_spans(text)[0][1], ("cite", "200 U.S. 12@13n4"))

    def test_note_on_a_later_pin_page(self):
        text = "See 5 F. 4th 216, 225, 228 n.7 (2021)."
        self.assertEqual(
            _spans(text),
            [("5 F. 4th 216, 225", ("cite", "5 F. 4th 216@225")),
             (", 228 n.7 (2021)", ("cite", "5 F. 4th 216@228n7"))],
        )

    def test_short_cite_note(self):
        text = ("Intel Corp. v. Advanced Micro Devices, Inc., 542 U. S. 241, "
                "258 (2004). Later, Intel, 542 U. S., at 254 n.9.")
        self.assertEqual(
            _spans(text)[-1],
            ("Intel, 542 U. S., at 254 n.9", ("cite", "542 U.S. 241@254n9")),
        )

    def test_id_note(self):
        text = ("United States v. Miller, 753 F.2d 19 (3d Cir. 1985). "
                "Id. at 23 n.2.")
        self.assertEqual(
            _spans(text)[-1], ("Id. at 23 n.2", ("cite", "753 F.2d 19@23n2")))

    def test_a_parallel_reporter_is_still_not_read_as_a_note(self):
        # The upper-case "N." of a reporter must never look like a note
        # marker: "529 N.W. 2d 155" is a citation, not note 2 of page 529.
        text = "See Smith v. Jones, 123 Mich. 556, 529 N.W. 2d 155 (1986)."
        self.assertEqual(
            [a for _t, a in _spans(text)],
            [("cite", "123 Mich. 556"), ("cite", "529 N.W. 2d 155")],
        )

    def test_an_ordinary_pin_page_is_unchanged(self):
        text = "See Smith v. Jones, 200 U.S. 12, 13 (1906)."
        self.assertEqual(_spans(text)[0][1], ("cite", "200 U.S. 12@13"))

    def test_a_page_after_a_single_note_is_a_page(self):
        # "n." is singular, so what follows the comma is a second pin page.
        text = "See Smith v. Jones, 200 U.S. 12, 13 n.4, 25 (1906)."
        self.assertEqual(
            [a[1] for _t, a in _spans(text)],
            ["200 U.S. 12@13n4", "200 U.S. 12@25"],
        )

    def test_a_note_list_yields_to_a_following_note_marker(self):
        # "nn.4-5, 30 n.7" names a second page, not a note 30.
        text = "See Smith v. Jones, 200 U.S. 12, 13 nn.4-5, 30 n.7 (1906)."
        self.assertEqual(
            [a[1] for _t, a in _spans(text)],
            ["200 U.S. 12@13n4,5", "200 U.S. 12@30n7"],
        )

    def test_a_note_list_keeps_its_own_comma(self):
        text = "See Smith v. Jones, 200 U.S. 12, 13 nn.4, 6 (1906)."
        self.assertEqual(
            _spans(text),
            [("Smith v. Jones, 200 U.S. 12, 13 nn.4, 6 (1906)",
              ("cite", "200 U.S. 12@13n4,6"))],
        )


class NotePinEncodingTests(unittest.TestCase):
    """The "@pin" a link action carries round-trips, and reads back for
    display as the citation was written."""

    def test_round_trip(self):
        for pin, expected in (
            ("13", ("13", [])),
            ("13n4", ("13", ["4"])),
            ("13n4,5", ("13", ["4", "5"])),
            ("n4", ("", ["4"])),
            ("", ("", [])),
        ):
            with self.subTest(pin=pin):
                self.assertEqual(citations.split_note_pin(pin), expected)
                page, notes = expected
                self.assertEqual(citations.join_note_pin(page, notes), pin)

    def test_display(self):
        self.assertEqual(citations.pin_display("13"), "13")
        self.assertEqual(citations.pin_display("13n4"), "13 n.4")
        self.assertEqual(citations.pin_display("13n4,5"), "13 nn.4, 5")


class StatutesAtLargeTests(unittest.TestCase):
    def test_scholar_spacing_and_page_range(self):
        text = "Pub. L. No. 98-473, § 203, 98 Stat.1981-82 (1984)."
        self.assertEqual(
            _spans(text),
            [("98 Stat.1981-82",
              ("statpdf",
               "https://www.govinfo.gov/link/statute/98/1981"))],
        )


class FederalRegisterTests(unittest.TestCase):
    def test_compact_and_bluebook_forms_use_the_official_pdf_link(self):
        for citation, page in (
            ("57 FR 12146", "12146"),
            ("88 Fed. Reg. 382", "382"),
            ("77 Fed.Reg. 36,150–36,152", "36150"),
        ):
            with self.subTest(citation=citation):
                self.assertEqual(
                    _spans(citation),
                    [(
                        citation,
                        (
                            "frpdf",
                            "https://www.govinfo.gov/link/fr/"
                            f"{citation.split()[0]}/{page}?link-type=pdf",
                        ),
                    )],
                )

    def test_federal_rules_and_frd_cases_do_not_collide(self):
        self.assertFalse(any(
            action[0] == "frpdf"
            for _start, _end, action in detect_links(
                "See Fed. R. Civ. P. 56 and Smith, 123 F.R.D. 456."
            )
        ))

    def test_spotlight_parser_accepts_the_existing_cfr_source_citation(self):
        self.assertEqual(
            federal_register.parse_query("57 FR 12146"),
            (
                "frpdf",
                "https://www.govinfo.gov/link/fr/57/12146?link-type=pdf",
            ),
        )

    def test_id_pin_can_reopen_the_federal_register_document(self):
        text = "See 88 Fed. Reg. 382. Id. at 390."
        self.assertEqual(
            [item for item in _spans(text) if item[1][0] == "frpdf"],
            [
                (
                    "88 Fed. Reg. 382",
                    (
                        "frpdf",
                        "https://www.govinfo.gov/link/fr/88/382?link-type=pdf",
                    ),
                ),
                (
                    "Id. at 390",
                    (
                        "frpdf",
                        "https://www.govinfo.gov/link/fr/88/382?link-type=pdf",
                    ),
                ),
            ],
        )


class TextOpinionLinkRangeTests(unittest.TestCase):
    """The PDF detector's document context survives styled text blocks."""

    @classmethod
    def setUpClass(cls):
        cls.detect_blocks = staticmethod(
            text_links.text_opinion_link_ranges)

    @staticmethod
    def _block(*spans):
        return SimpleNamespace(spans=[
            SimpleNamespace(text=text, italic=italic)
            for text, italic in spans
        ])

    def _local_links(self, block, mapping):
        text = "".join(span.text for span in block.spans)
        return [(text[start:end], action)
                for start, end, action in mapping[id(block)]]

    def test_giancola_id_crosses_blocks_and_keeps_both_pins(self):
        cite = self._block(
            ("United States v. Miller, ", True),
            ("753 F.2d 19 (3d Cir. 1985).", False),
        )
        discussion = self._block((
            "The court explained at length why a trial judge need not "
            "predict reversal before granting bail.",
            False,
        ))
        first_ident = self._block(("Id.", True), (" at 23.", False))
        application = self._block((
            "We agree with that reasoning and apply the same construction "
            "to the provision before us.",
            False,
        ))
        ident = self._block(("Id.", True), (" at 23, 24.", False))
        part = SimpleNamespace(
            blocks=[cite, discussion, first_ident, application, ident],
            footnotes=[],
        )

        links = self.detect_blocks([part])

        self.assertEqual(
            self._local_links(ident, links),
            [("Id. at 23", ("cite", "753 F.2d 19@23")),
             (", 24", ("cite", "753 F.2d 19@24"))],
        )

    def test_giancola_statute_range_maps_back_to_its_text_block(self):
        block = self._block((
            "Pub. L. No. 98-473, § 203, 98 Stat.1981-82 "
            "(to be codified at 18 U.S.C. § 3143).",
            False,
        ))
        part = SimpleNamespace(blocks=[block], footnotes=[])

        links = self.detect_blocks([part])

        self.assertIn(
            ("98 Stat.1981-82",
             ("statpdf",
              "https://www.govinfo.gov/link/statute/98/1981")),
            self._local_links(block, links),
        )

    def test_star_page_inside_a_cite_is_not_read_as_its_volume(self):
        # California v. Acevedo, 500 U.S. 565, 582 (Scalia, J.): Scholar puts
        # the star page between the volume and the reporter.  Read as text,
        # "*583" became the volume and the link opened 583 U.S. 386.
        block = SimpleNamespace(spans=[
            SimpleNamespace(text="California", italic=True),
            SimpleNamespace(text=" v. ", italic=False),
            SimpleNamespace(text="Carney", italic=True),
            SimpleNamespace(text=", 471 ", italic=False),
            SimpleNamespace(text="*583", italic=False, pagenum=True),
            SimpleNamespace(text=" U. S. 386 (1985) (searches of mobile "
                                 "homes).", italic=False),
        ])
        part = SimpleNamespace(blocks=[block], footnotes=[])

        links = self.detect_blocks([part])

        self.assertEqual(
            self._local_links(block, links),
            [("California v. Carney, 471 *583 U. S. 386 (1985)",
              ("cite", "471 U.S. 386"))],
        )

    def test_star_page_inside_a_short_form_keeps_its_pin(self):
        # Acevedo, 500 U.S. at 575: "433 *575 U. S., at 22" is Chadwick at 22.
        full = self._block(
            ("United States v. Chadwick", True),
            (", 433 U. S. 1 (1977).", False),
        )
        short = SimpleNamespace(spans=[
            SimpleNamespace(text="various searches. 433 ", italic=False),
            SimpleNamespace(text="*575", italic=False, pagenum=True),
            SimpleNamespace(text=" U. S., at 22.", italic=False),
        ])
        part = SimpleNamespace(blocks=[full, short], footnotes=[])

        links = self.detect_blocks([part])

        self.assertEqual(
            self._local_links(short, links),
            [("433 *575 U. S., at 22", ("cite", "433 U.S. 1@22"))],
        )

    def test_styled_full_cite_gets_pdf_style_pin_specific_ranges(self):
        block = self._block(
            ("Devenpeck v. Alford", True),
            (", 543 U. S. 146, 149, 155–156 (2004).", False),
        )
        part = SimpleNamespace(blocks=[block], footnotes=[])

        links = self.detect_blocks([part])

        self.assertEqual(
            self._local_links(block, links),
            [("Devenpeck v. Alford, 543 U. S. 146, 149",
              ("cite", "543 U.S. 146@149")),
             (", 155–156 (2004)", ("cite", "543 U.S. 146@155"))],
        )


class PageRangeTests(unittest.TestCase):
    """A range is highlighted whole and opens at its first page."""

    def test_short_cite_range_is_fully_highlighted(self):
        for dash in ("-", "–", "—"):
            with self.subTest(dash=dash):
                text = ("Intel Corp. v. Advanced Micro Devices, Inc., "
                        "542 U. S. 241, 258 (2004). "
                        f"Intel, 542 U. S., at 254{dash}255.")
                self.assertEqual(
                    _spans(text)[-1],
                    (f"Intel, 542 U. S., at 254{dash}255",
                     ("cite", "542 U.S. 241@254")),
                )

    def test_full_cite_range_is_fully_highlighted(self):
        text = "See Devenpeck v. Alford, 543 U. S. 146, 155–156 (2004)."
        self.assertEqual(_spans(text)[0][0],
                         "Devenpeck v. Alford, 543 U. S. 146, 155–156 (2004)")


class ShortenedNameTests(unittest.TestCase):
    """A string cite shortens the name but keeps the full citation."""

    def test_lone_party_before_a_full_cite(self):
        text = ("the Second Circuit had held otherwise. See National "
                "Broadcasting Co., 165 F. 3d 184. But it still had to decide.")
        self.assertEqual(_spans(text)[0][0],
                         "National Broadcasting Co., 165 F. 3d 184")

    def test_lone_party_inside_a_string_cite(self):
        text = ("Compare Servotronics, Inc. v. Boeing Co., 954 F. 3d 209 "
                "(CA4 2020); Abdul Latif, 939 F. 3d 710, with National "
                "Broadcasting Co. v. Bear Stearns & Co., 165 F. 3d 184 "
                "(CA2 1999).")
        self.assertEqual(
            [t for t, _a in _spans(text)],
            ["Servotronics, Inc. v. Boeing Co., 954 F. 3d 209 (CA4 2020)",
             "Abdul Latif, 939 F. 3d 710",
             "National Broadcasting Co. v. Bear Stearns & Co., "
             "165 F. 3d 184 (CA2 1999)"],
        )

    def test_prose_is_still_not_mistaken_for_a_name(self):
        for text in [
            "The court reached that conclusion. 165 F. 3d 184.",
            "That violates the Fourth Amendment. 165 F. 3d 184.",
            "See 165 F. 3d 184.",
            "As we held in 165 F. 3d 184.",
        ]:
            with self.subTest(text=text):
                found = _spans(text)
                self.assertTrue(found[-1][0].startswith("165"), found)


class ParentheticalBeforeANameTests(unittest.TestCase):
    """A parenthetical between two cites belongs to the first one.

    From Casey's syllabus: "…462 U. S. 416 (Akron I), and Thornburgh v.
    American College…".  The backward name scan walked through "and" and
    "I)," and began the Thornburgh name at "(Akron", so the second link
    started where the first one ended and the two ran together on the page.
    """

    CASEY = ("It was expressly reaffirmed in Akron v. Akron Center for "
             "Reproductive Health, Inc., 462 U. S. 416 (Akron I), and "
             "Thornburgh v. American College of Obstetricians and "
             "Gynecologists, 476 U. S. 747; and, in Webster v. Reproductive "
             "Health Services, 492 U. S. 490, a majority either voted to "
             "reaffirm.")

    def test_the_two_cites_do_not_run_together(self):
        self.assertEqual(
            [t for t, _a in _spans(self.CASEY)],
            ["Akron v. Akron Center for Reproductive Health, Inc., "
             "462 U. S. 416",
             "Thornburgh v. American College of Obstetricians and "
             "Gynecologists, 476 U. S. 747",
             "Webster v. Reproductive Health Services, 492 U. S. 490"],
        )

    def test_a_judge_parenthetical_is_not_part_of_the_next_name(self):
        text = ("Carpenter v. United States, 585 U. S. 296 (2018). "
                "See id., at 400 (Gorsuch, J.); Carpenter, 585 U. S., at 311.")
        self.assertEqual(_spans(text)[-1][0], "Carpenter, 585 U. S., at 311")

    def test_a_names_own_acronym_is_still_part_of_it(self):
        # "(ACOG)" opens and closes inside one word, so it is the name's own
        # short form rather than the previous citation's parenthetical.
        text = ("See Thornburgh v. American College of Obstetricians (ACOG), "
                "476 U. S. 747, 750 (1986).")
        self.assertEqual(
            _spans(text)[0][0],
            "Thornburgh v. American College of Obstetricians (ACOG), "
            "476 U. S. 747, 750 (1986)")


class ShortCiteSpanTests(unittest.TestCase):
    def test_short_cite_keeps_name_and_pin(self):
        text = ("Carpenter v. United States, 585 U. S. 296, 311 (2018). "
                "Later, Carpenter, 585 U. S., at 312, said more.")
        self.assertEqual(
            _spans(text)[1],
            ("Carpenter, 585 U. S., at 312", ("cite", "585 U.S. 296@312")))

    def test_lone_party_stops_at_the_preceding_comma(self):
        # "Later," introduces the cite; it is not part of the case name.
        text = ("Carpenter v. United States, 585 U. S. 296, 311 (2018). "
                "Later, Carpenter, 585 U. S., at 312.")
        self.assertNotIn("Later", _spans(text)[1][0])

    def test_lone_party_survives_an_unrelated_v_earlier_in_the_window(self):
        # The page's own running head carries a "v.".  Reaching it would make
        # the scan read "WESBY … Hunter" as one party name and give up, losing
        # the name entirely.
        text = ("Hunter v. Bryant, 502 U. S. 224, 228 (1991).\n"
                "66 DISTRICT OF COLUMBIA v. WESBY\nOpinion of the Court\n"
                "The rule was not clearly established because it was not "
                "“settled law.” Hunter, 502 U. S., at 228.")
        self.assertEqual(_spans(text)[-1],
                         ("Hunter, 502 U. S., at 228",
                          ("cite", "502 U.S. 224@228")))

    def test_lone_party_after_a_quoted_sentence(self):
        text = ("Riley v. California, 573 U. S. 373, 385 (2014). Data is "
                "“stored on remote servers rather than on the device itself.” "
                "Riley, 573 U. S., at 397.")
        self.assertEqual(_spans(text)[-1][0], "Riley, 573 U. S., at 397")


class StatuteSectionTests(unittest.TestCase):
    """Several sections cited at once become several links."""

    def test_listed_sections_link_separately_and_inherit_the_title(self):
        self.assertEqual(
            _spans("See 18 U.S.C. §§ 1505, 1512, 1519."),
            [("18 U.S.C. §§ 1505", ("usc", "18:1505:")),
             ("1512", ("usc", "18:1512:")),
             ("1519", ("usc", "18:1519:"))],
        )

    def test_listed_sections_keep_their_own_subsections(self):
        self.assertEqual(
            _spans("See 18 U.S.C. §§ 1505(a), 1512(b)(1)."),
            [("18 U.S.C. §§ 1505(a)", ("usc", "18:1505:a")),
             ("1512(b)(1)", ("usc", "18:1512:b,1"))],
        )

    def test_sections_joined_by_and(self):
        self.assertEqual(
            [t for t, _a in _spans("See 18 U.S.C. §§ 1505 and 1512.")],
            ["18 U.S.C. §§ 1505", "1512"],
        )

    def test_cfr_sections_link_separately(self):
        self.assertEqual(
            _spans("See 29 C.F.R. §§ 1614.105, 1614.106."),
            [("29 C.F.R. §§ 1614.105", ("cfr", "29:1614.105:")),
             ("1614.106", ("cfr", "29:1614.106:"))],
        )

    def test_range_is_one_span_opening_the_first_provision(self):
        # load_section() falls back to the part before the dash, so the whole
        # range reads as one citation and opens § 1505.
        for dash in ("-", "–", "—"):
            self.assertEqual(
                _spans(f"See 18 U.S.C. §§ 1505{dash}1515."),
                [(f"18 U.S.C. §§ 1505{dash}1515", ("usc", "18:1505-1515:"))],
            )

    def test_single_section_does_not_absorb_a_following_number(self):
        self.assertEqual(
            _spans("Under 42 U.S.C. § 1983, 42 people sued."),
            [("42 U.S.C. § 1983", ("usc", "42:1983:"))],
        )

    def test_singular_section_symbol_does_not_start_a_list(self):
        # "§ 1505, 1512" without the doubled symbol is far more often a pin
        # cite or a date than a second section.
        self.assertEqual(
            [t for t, _a in _spans("See 18 U.S.C. § 1505, 1512.")],
            ["18 U.S.C. § 1505"],
        )


class LawJournalTests(unittest.TestCase):
    """A law review is cited in a reporter's shape but names no case."""

    def test_journal_citations_are_not_linked(self):
        for text in [
            'M. Brady, Giving Personal Property Due Protection, '
            '125 Yale L. J. 946, 985-987 (2016).',
            "C. Reich, The New Property, 73 Yale L. J. 733 (1964).",
            "F. Frankfurter, Some Reflections, 47 Harv. L. Rev. 527 (1934).",
            "J. Doe, Something, 83 U. Chi. L. Rev. 1181, 1301 (2016).",
            "J. Doe, Something, 90 Am. J. Int'l L. 12, 15 (1996).",
            "Note, 100 Sup. Ct. Rev. 1 (2020).",
            "J. Roe, Paper, 55 Duke L.J. 9 (2005).",
            "K. Poe, Essay, 12 Harv. J.L. & Pub. Pol'y 3 (1989).",
        ]:
            with self.subTest(text=text):
                self.assertEqual(
                    [a for _t, a in _spans(text) if a[0] == "cite"], [])

    def test_reporters_ending_in_j_still_link(self):
        # The danger cases: a period or letter before the "J." means reporter.
        for cite, want in [
            ("100 N.J. 45", "100 N.J. 45"),            # New Jersey Reports
            ("50 M.J. 100", "50 M.J. 100"),            # Military Justice
            ("60 N.J.L. 200", "60 N.J.L. 200"),        # N.J. Law Reports
            ("2 N.J. Super. 8", "2 N.J. Super. 8"),
        ]:
            with self.subTest(cite=cite):
                found = _spans(f"See State v. Smith, {cite}, 50 (1985).")
                self.assertEqual(found[0][1], ("cite", f"{want}@50"))

    def test_a_journal_in_a_string_cite_does_not_take_the_case_with_it(self):
        text = ("See Note, 47 Harv. L. Rev. 527; "
                "Roe v. Wade, 410 U.S. 113, 152 (1973).")
        self.assertEqual(
            _spans(text),
            [("Roe v. Wade, 410 U.S. 113, 152 (1973)",
              ("cite", "410 U.S. 113@152"))],
        )

    def test_an_id_after_a_journal_is_left_alone(self):
        # The "Id." means the Note — the thing it follows — so it must not
        # reach past it and cite Roe instead.  Nothing can open the Note, so
        # nothing is linked.
        text = ("Roe v. Wade, 410 U.S. 113 (1973). "
                "See also Note, 47 Harv. L. Rev. 527. Id., at 152.")
        self.assertNotIn("Id., at 152", [t for t, _a in _spans(text)])


class ItalicNameTests(unittest.TestCase):
    """A case name is set in italic; the prose around a citation is not.

    Without that signal "Green, by appointment of the Court, 551 U. S. 1186"
    reads as a case called "Court" — the backward scan cannot tell the last
    word of a sentence from a party.  PDFs carry the styling, so where it is
    available the name is only taken where the type says there is one.
    """

    def _mask(self, text, *italic_phrases):
        """A styling mask with every occurrence of *italic_phrases* italic —
        a case name is set in italic wherever it appears."""
        mask = [False] * len(text)
        for phrase in italic_phrases:
            for m in re.finditer(re.escape(phrase), text):
                for i in range(m.start(), m.end()):
                    mask[i] = True
        return mask

    DOC = ("See Illinois v. Wardlow, 528 U. S. 119, 124 (2000).\n"
           "Green, by appointment of the Court, 551 U. S. 1186, argued the "
           "cause for petitioner.")

    def test_roman_prose_before_a_cite_is_not_a_case_name(self):
        mask = self._mask(self.DOC, "Illinois v. Wardlow")
        spans = [t for t, _a in
                 [(self.DOC[s:e], a) for s, e, a in
                  detect_links(self.DOC, italic=mask)]]
        self.assertIn("551 U. S. 1186", spans)
        self.assertNotIn("Court, 551 U. S. 1186", spans)

    def test_an_italic_name_is_still_taken(self):
        mask = self._mask(self.DOC, "Illinois v. Wardlow")
        spans = [self.DOC[s:e] for s, e, _a in
                 detect_links(self.DOC, italic=mask)]
        self.assertIn("Illinois v. Wardlow, 528 U. S. 119, 124 (2000)", spans)

    def test_a_shortened_italic_name_is_taken(self):
        text = ("Illinois v. Wardlow, 528 U. S. 119 (2000). "
                "Later, Wardlow, 528 U. S., at 124.")
        mask = self._mask(text, "Illinois v. Wardlow", "Wardlow")
        spans = [text[s:e] for s, e, _a in detect_links(text, italic=mask)]
        self.assertIn("Wardlow, 528 U. S., at 124", spans)

    def test_an_in_re_name_takes_the_same_test(self):
        text = ("In re Winship, 397 U. S. 358 (1970). "
                "Filed in re the estate, 400 U. S. 100.")
        mask = self._mask(text, "In re Winship")
        spans = [text[s:e] for s, e, _a in detect_links(text, italic=mask)]
        self.assertIn("In re Winship, 397 U. S. 358 (1970)", spans)
        self.assertNotIn("in re the estate, 400 U. S. 100", spans)

    def test_without_styling_nothing_changes(self):
        # A brief's plain text, or a scan's OCR layer, carries no styling.
        self.assertEqual(detect_links(self.DOC),
                         detect_links(self.DOC, italic=None))

    def test_a_document_with_no_italics_at_all_is_not_gated(self):
        # All-roman means the styling is unknown, not that no name exists —
        # gating on it would drop every case name in the document.
        flat = [False] * len(self.DOC)
        self.assertEqual(detect_links(self.DOC, italic=flat),
                         detect_links(self.DOC))

    def test_a_stray_roman_glyph_does_not_disqualify_a_name(self):
        text = "See Illinois v. Wardlow, 528 U. S. 119, 124 (2000)."
        mask = self._mask(text, "Illinois v. Wardlow")
        mask[text.index("Wardlow") + 3] = False  # an OCR slip mid-name
        spans = [text[s:e] for s, e, _a in detect_links(text, italic=mask)]
        self.assertIn("Illinois v. Wardlow, 528 U. S. 119, 124 (2000)", spans)

    def test_the_cite_itself_is_still_linked_without_a_name(self):
        mask = self._mask(self.DOC, "Illinois v. Wardlow")
        actions = {a[1] for _s, _e, a in detect_links(self.DOC, italic=mask)}
        self.assertIn("551 U.S. 1186", actions)


class ReporterSweepTests(unittest.TestCase):
    """The journal filter must not cost a single real reporter.

    ``_valid_case_reporter`` gates the broad fallback that catches every state
    and specialty reporter the narrow pattern does not name, so a marker chosen
    to exclude law reviews has to be checked against the reporters themselves.
    """

    REPORTERS = (
        # Federal and specialty
        "U.S.", "U. S.", "S. Ct.", "L. Ed. 2d", "F.", "F.2d", "F. 3d", "F. 4th",
        "F. App'x", "F. Supp.", "F. Supp. 2d", "F. Supp. 3d", "F. Cas.", "B.R.",
        "Ct. Cl.", "Fed. Cl.", "Cl. Ct.", "T.C.", "Vet. App.", "M.J.", "C.M.A.",
        "C.M.R.", "App. D.C.", "F.R.D.", "U.S.P.Q.",
        # Regional
        "A.", "A.2d", "A.3d", "P.", "P.2d", "P.3d", "N.E.", "N.E.2d", "N.E.3d",
        "N.W.", "N.W.2d", "S.E.", "S.E.2d", "S.W.", "S.W.2d", "S.W.3d", "So.",
        "So. 2d", "So. 3d", "Cal. Rptr.", "Cal. Rptr. 3d", "N.Y.S.2d",
        # State — the "J." reporters are the ones the filter could break
        "N.J.", "N.J. Super.", "N.J.L.", "N.J. Eq.", "N.Y.", "N.Y.2d",
        "N.Y. App. Div.", "Ohio St. 3d", "Ohio App. 3d", "Ill. 2d",
        "Ill. App. 3d", "Wis. 2d", "Wn. 2d", "Wn. App.", "Cal. App. 4th",
        "Mass.", "Mass. App. Ct.", "Md.", "Md. App.", "Va.", "Va. App.",
        "Tex. Crim. App.", "N.Y. App. Div. 3d", "Ariz.", "Vt.", "Wyo.", "Conn.", "Conn. App.", "Me.",
        "N.H.", "R.I.", "Del.", "Del. Ch.", "Pa.", "Pa. Super.", "Pa. Commw.",
        "Mich.", "Mich. App.", "Minn.", "Mo.", "Mo. App.", "Neb.", "Nev.",
        "N.M.", "N.C.", "N.C. App.", "N.D.", "Okla.", "Okla. Crim.", "Or.",
        "Or. App.", "S.C.", "S.D.", "Tenn.", "Tenn. Crim. App.", "W. Va.",
        "Kan.", "Kan. App. 2d", "Ky.", "La.", "La. App.", "Ga.", "Ga. App.",
        "Fla.", "Ind.", "Ind. App.", "Colo.", "Colo. App.", "Mont.", "Haw.",
        "D.C.", "Cal.", "Cal. 4th",
        # Early federal and state
        "Wall. Jr.", "Sumn.", "Curt.", "Ben.", "Gall.", "Low.", "Johns.",
        "Binn.", "Cranch's Rep.", "Peters' Rep.", "Bibb's Rep.", "M'Cord's Rep.",
        "Treadway's Const. Rep.", "Cond. Rep.", "Am. Rep.", "Yer.", "Gratt.",
        # The U.S. Reports' own spacing, whose "J." is no journal's
        "N. J.", "N. J. Super.", "N. J. Eq.", "M. J.", "N. C. App.",
        # Spellings no longer used
        "Penn. St.", "Calif.", "Oreg.", "N. Dak.", "West Va.", "Atl.", "Pac.",
        # Reporters sharing a word with a periodical's title (table T13),
        # which is why those words are not journal markers
        "Soc. Sec. Rep. Serv.", "Educ. L. Rep.", "Wkly. Notes Cas.",
        "Wkly. L. Bull.", "N.Y. Civ. Proc.", "La. Ann.", "Ann. Cas.",
        "Mag. Cas.", "Am. Dec.", "Am. St. Rep.", "Media L. Rep.",
        "Pub. Util. Rep.", "Fair Empl. Prac. Cas.", "Env't Rep. Cas.",
        "U.S.P.Q.2d", "O.S.H. Cas.",
        # Reporters named for the court they report
        "A.D.2d", "A.D.3d", "App. Div.", "Misc. 2d", "Tex. Crim.",
        "U.S. App. D.C.", "Cal. App. 4th Supp.",
        # Reporters named for their reporters
        "Harris & G.", "Smedes & M.", "Jones Eq.", "Gill & J.",
        "Serg. & Rawle", "Watts & Serg.",
        # …and in capitals, as a table of authorities may set them
        "U.S.", "F.3D", "N.J. SUPER.", "CAL. APP. 4TH", "WALL. JR.",
        "M.J.", "HOW.",
    )

    JOURNALS = (
        "Yale L. J.", "Yale L.J.", "Harv. L. Rev.", "Colum. L. Rev.",
        "Stan. L. Rev.", "U. Chi. L. Rev.", "N.Y.U. L. Rev.", "Mich. L. Rev.",
        "Va. L. Rev.", "Tex. L. Rev.", "Minn. L. Rev.", "Duke L.J.",
        "Hastings L.J.", "Geo. Wash. L. Rev.", "B.U. L. Rev.",
        "Notre Dame L. Rev.", "Wm. & Mary L. Rev.", "Cornell L. Rev.",
        "Fordham L. Rev.", "Am. J. Int'l L.", "J. Legal Stud.",
        "J. L. & Econ.", "Harv. J.L. & Pub. Pol'y", "Sup. Ct. Rev.",
        "Cardozo Arts & Ent. L.J.", "Colum. Hum. Rts. L. Rev.", "Geo. L.J.",
        "U. Pa. L. Rev.", "Nw. U. L. Rev.", "Emory L.J.", "Tul. L. Rev.",
        "Vand. L. Rev.", "Wis. L. Rev.", "Ohio St. L.J.", "Ind. L.J.",
        "Am. Crim. L. Rev.", "J. Crim. L. & Criminology",
        "Crim. L. Bull.", "Law & Contemp. Probs.",
        # The other sciences' periodicals, cited for an opinion's facts
        "Epidemiologic Revs.", "Ann. Internal Med.", "Annals Internal Med.",
        "Health Aff.", "Homicide Stud.", "Just. Q.", "Pol. Sci. Q.",
        "Wm. & Mary Q.", "Q.J. Econ.", "Soc. Sci. & Med.", "Psychol. Sci.",
        "Archives Sexual Behav.", "Law & Contemp. Prob.",
        "Morbidity & Mortality Wkly. Rep.", "Proc. Nat'l Acad. Sci.",
        "Pub. Health Rep.", "Criminology & Pub. Pol'y", "Inj. Prevention",
        "Arch. Gen. Psychiatry", "Crim. Just. Rsch.", "Law & Soc'y Rev.",
        "Contemp. Econ. Pol'y", "Philos. & Pub. Aff.", "Fla. Hist. Q.",
        # Histories and legislative histories cited like them
        "Leg. Hist.", "Documentary Hist.",
        # …and as a law review prints them all, in small capitals, which a
        # PDF's text layer gives as capitals (135 Harv. L. Rev. 515)
        "HARV. L. REV.", "YALE L.J.", "GEO. WASH. L. REV.",
        "U.C. IRVINE L. REV.", "N.Y.U. L. REV. ONLINE",
        "TEX. L. REV. SEE ALSO", "WASH. U. L.Q.", "LAW & CONTEMP. PROBS.",
        "CRIME & DELINQ.", "CRIM. JUST. & BEHAV.", "ANN. REV. CRIMINOLOGY",
        "CLINICAL PSYCH. REV.", "LAW & SOC'Y REV.", "AM. ECON. REV.",
        # Periodicals whose names give nothing else away
        "Fed. Sent'g Rep.", "FED. SENT’G REP.", "Crime & Just.",
        "U. Chi. Legal F.", "PUB. INT.", "CONST. COMMENT.", "Fed. Probation",
        "J. Commc'n",
    )

    NOT_CASES = (
        # Congress's record, and commentary on the cases
        "Cong. Rec.", "CONG. REC.", "Cong.Rec.", "Annals of Cong.",
        "Reg. Deb.", "A.L.R.", "A.L.R.2d", "A.L.R.4th", "A.L.R. Fed.",
        # A date, and an old court parenthetical, read as citations
        "Nov.", "Sept.", "Cir.",
        # Agencies' orders and opinions
        "F.C.C.", "F. C. C. 2d", "FCC Rcd.", "F. P. C.", "I. C. C.",
        "F. T. C.", "N. L. R. B.", "F.L.R.A.", "F. M. S. H. R. C.", "M.C.C.",
        "S.E.C. Docket", "I. & N. Dec.", "Comp. Gen.", "Op. OLC", "Op. A.G.",
        "L. D.", "Treas. Dec.", "P. & F. Radio Reg.",
        # Statutes, session laws, bills, treaties and rules
        "Stat.", "Cal. Stat.", "Ga. Laws", "Va. Acts", "Haw. Sess. Laws",
        "Tex. Gen. Laws", "Hening's Stat.", "Pa. Stat.", "U.S.C.C.A.N.",
        "U.N.T.S.", "U. S. T.", "I.L.M.", "D.C. Reg.", "C.F.R. Part",
        "Ill.2d R.", "Geo.", "Hen.", "Car.", "Will.",
        # Reference works and records
        "Am. Jur.", "Am. Jur. 2d", "C.J.S.", "R.C.L.", "Cal.Jur.", "U.L.A.",
        "Inst.", "Whart. Int. Dig.", "Elliot's Deb.", "Ex. Journ.",
        "Cum. Bull.", "Pub. Papers", "Bus. Law.", "Antitrust Bull.",
        "Notre Dame Law.", "A.B.A.J.",
        # The trial record, and a docket number
        "Tr.", "Hr'g Def. Ex.", "Civ.", "Docket Nos.",
        # Foreign reports, which no source the app searches holds
        "Q.B.", "K.B.", "Ch.", "A.C.", "Q.B.D.", "L.R. Q.B.", "W. L. R.",
        "All E.R.", "D.L.R.", "S.C.R.", "O.R.3d", "How. St. Tr.", "Phil. Rep.",
    )

    def test_no_record_of_congress_or_annotation_is_a_case(self):
        kept = [s for s in self.NOT_CASES if _valid_case_reporter(s)]
        self.assertEqual(kept, [], f"accepted as case reporters: {kept}")

    def test_only_the_cases_among_authorities_cited_alike(self):
        text = (
            "See Pacifica Foundation, 56 F. C. C. 2d 94 (1975); Gale "
            "Products, 142 N. L. R. B. 1246 (1963); Act of Aug. 12, 1910, "
            "1910 Ga. Laws 134; 50 Am. Jur. 802; FCC v. Pacifica "
            "Foundation, 438 U. S. 726, 731 (1978); 91 Tr. 42.")
        self.assertEqual(_spans(text), [
            ("FCC v. Pacifica Foundation, 438 U. S. 726, 731 (1978)",
             ("cite", "438 U.S. 726@731"))])

    def test_an_id_after_such_an_authority_is_not_the_case_before_it(self):
        roe = "Roe v. Wade, 410 U. S. 113 (1973). "
        for other in ("In re Kist Corp., 99 F. C. C. 2d 120 (1984).",
                      "89 Stat., at 125.", "Blakey, 10 J. L. & Pol'y 120."):
            with self.subTest(other=other):
                self.assertEqual([a for _t, a in _spans(
                    f"{roe}{other} Id., at 130.")
                    if a[0] == "cite"], [("cite", "410 U.S. 113")])

    def test_another_volume_of_a_set_is_not_the_case_before_it(self):
        text = ("Buckley v. Valeo, 424 U. S. 1 (1976); 2 Elliot's Debates "
                "80; 4 id., at 95-98.")
        self.assertEqual([a for _t, a in _spans(text) if a[0] == "cite"],
                         [("cite", "424 U.S. 1")])
        # A footnote's number is no volume.
        self.assertIn(("cite", "424 U.S. 1@95"), [a for _t, a in _spans(
            "Buckley v. Valeo, 424 U. S. 1 (1976).\n3 Id., at 95.")])

    def test_cranch_is_told_from_a_criminal_docket(self):
        self.assertEqual(_spans("Fletcher v. Peck, 6 Cr. 128."), [
            ("Fletcher v. Peck, 6 Cr. 128", ("cite", "6 Cr. 128"))])
        self.assertEqual(
            _spans("United States v. Schwimmer, No. 87 Cr. 423."), [])

    def test_storys_reports_are_told_from_his_laws(self):
        self.assertEqual(
            [a for _t, a in _spans("The Chusan, 2 Story, 455.")],
            [("cite", "2 Story 455")])
        self.assertEqual(_spans("The Navy Department was established in "
                                "the year 1798 (1 Story, 498)."), [])

    def test_a_selective_reporter_keeps_its_name(self):
        # "Rep." is dropped only from a reporter's name that is whole
        # without it.
        self.assertEqual(
            [a[1] for _t, a in _spans("State v. Tappan, 9 Am. Rep. 622; "
                                      "Smith v. Jones, 9 Pac. Rep. 100.")],
            ["9 Am. Rep. 622", "9 Pac. 100"])

    def test_what_cites_no_case(self):
        for text in ("Gale Products, 142 N. L. R. B. 1246,",
                     "Rex v. Bourne, [1939] 1 K. B. 687",
                     "In re Pacifica, 2 FCC Rcd. 2698, 1987 WL 345577",
                     "69 F.C.C.2d, at 1254"):
            with self.subTest(text=text):
                self.assertTrue(citations.cites_no_case(text))
        for text in ("Ex parte Bollman, 4 Id. 75", "Plessy v. Ferguson",
                     "Commonwealth v. Pierce, 138 Massachusetts, 165",
                     "G.F.F. v. Trump, No. 25 Civ. 2886, 2025 WL 1166911",
                     "Coe v. Errol, 116 U. S. 517, 1 Int. Com. Rep. 100"):
            with self.subTest(text=text):
                self.assertFalse(citations.cites_no_case(text))

    def test_a_law_review_footnote_links_only_its_cases(self):
        # Footnotes as 135 Harv. L. Rev. 515 prints them: journals in small
        # capitals between the cases.
        text = (
            "See generally Sharon Dolovich, Forms of Deference in Prison "
            "Law, 24 FED. SENT’G REP. 245 (2012); Ruffin v. Commonwealth, "
            "62 Va. (21 Gratt.) 790, 796 (1871); Justin Driver, The "
            "Constitutional Conservatism of the Warren Court, 100 CALIF. L. "
            "REV. 1101, 1114 (2012); Turner v. Safley, 482 U.S. 78, 89 "
            "(1987); 2 CRIME & JUST. 429, 434 (1980).")
        self.assertEqual(
            [a[1] for _t, a in _spans(text) if a[0] == "cite"],
            ["62 Va. 790@796", "482 U.S. 78@89"])

    def test_a_parallel_it_drops_does_not_leave_its_parenthetical_behind(
            self):
        # The A.L.R. parallel and the Congressional Record are no longer
        # linked; the "(2 Cir. 1961)" and the "(17 Nov. 1970)" after them
        # must not be read as citations of their own.
        text = ("Moore-McCormack Lines v. Richardson, 295 F.2d 583, 96 "
                "A.L.R.2d 1085 (2 Cir. 1961). 116 Cong.Rec. 37,652 (17 Nov. "
                "1970).")
        self.assertEqual([a[1] for _t, a in _spans(text) if a[0] == "cite"],
                         ["295 F.2d 583"])

    def test_an_old_treatise_is_not_a_case(self):
        # Corfield v. Coryell, 6 F. Cas. 546 (C.C.E.D. Pa. 1823): Chitty on
        # Pleading cited beside the cases, by volume and page as they are.
        text = ("1 Chit. Pl. 166, 67. So as to trover. 1 Chit. Pl. 150; 8 "
                "Johns. 435; 7 Johns. 9; 11 Johns. 385; 7 Johns. 535.")
        self.assertEqual(
            [a[1] for _t, a in _spans(text) if a[0] == "cite"],
            ["8 Johns. 435", "7 Johns. 9", "11 Johns. 385", "7 Johns. 535"])
        for treatise in ("2 Bl. Comm. 389", "1 Bac. Abr. 123",
                         "2 Kent Com. 123", "1 Stark. Ev. 100",
                         "2 Selw. N. P. 1000", "1 East P. C. 100"):
            with self.subTest(treatise=treatise):
                self.assertEqual([a for _t, a in _spans(treatise + ".")
                                  if a[0] != "book"], [])

    def test_a_social_science_study_is_not_a_case(self):
        # N.Y. State Rifle & Pistol Ass'n v. Bruen, 142 S. Ct. 2111, 2166
        # (2022) (Breyer, J., dissenting): the study's journal, "Epidemiologic
        # Revs.", was linked as a reporter, the article's title as the case.
        text = (
            "Brief for Educational Fund 8 (citing A. Zeoli, R. Malinski, & "
            "B. Turchan, Risks and Targeted Interventions: Firearms in "
            "Intimate Partner Violence, 38 Epidemiologic Revs. 125 (2016); "
            "J. Campbell et al., Risk Factors for Femicide in Abusive "
            "Relationships: Results From a Multisite Case Control Study, 93 "
            "Am. J. Pub. Health 1089, 1092 (2003)). D. Studdert et al., "
            "Handgun Ownership and Suicide in California, 382 New England J. "
            "Med. 2220, 2224 (June 4, 2020).")
        self.assertEqual(_spans(text), [])

    def test_an_article_named_for_a_case_is_not_that_case(self):
        # California v. Acevedo, 500 U.S. at 581 n.* — the article's title
        # names Ross; linked, the citation opened United States v. Ross.
        text = ("Latzer, Searching Cars and Their Contents: United States "
                "v. Ross, 18 Crim. L. Bull. 381 (1982). Id., at 385.")
        self.assertEqual(_spans(text), [])

    def test_no_real_reporter_is_rejected(self):
        lost = [r for r in self.REPORTERS if not _valid_case_reporter(r)]
        self.assertEqual(lost, [], f"real reporters rejected: {lost}")

    def test_every_journal_is_rejected(self):
        kept = [j for j in self.JOURNALS if _valid_case_reporter(j)]
        self.assertEqual(kept, [], f"journals still accepted: {kept}")

    def test_johns_chancery_variants_normalize_to_canonical_reporter(self):
        for printed in (
            "3 John. Chan. 45",
            "3 Johns. Chan. 45",
            "3 John. Ch. 45",
            "3 John Chan 45",
            "3 Johns Ch 45",
        ):
            with self.subTest(printed=printed):
                links = [
                    action for _start, _end, action in detect_links(printed)
                    if action[0] == "cite"
                ]
                self.assertEqual(links, [("cite", "3 Johns. Ch. 45")])
        self.assertEqual(
            citations.reporter_citation_variants("3 John. Chan. 45"),
            (
                "3 John. Chan. 45",
                "3 Johns. Ch. 45",
                "3 Johns. Chan. 45",
            ),
        )


class RecordCiteTests(unittest.TestCase):
    """A bare "App." is the joint appendix, not a reporter."""

    def test_bare_app_cite_is_not_a_case(self):
        self.assertEqual(_spans("See 2 App. 136, 137."), [])

    def test_bare_app_cite_is_not_an_id_antecedent(self):
        # Linking it also handed the following "Id." the wrong case.
        self.assertEqual(_spans("See 2 App. 136. Id., at 137."), [])

    def test_er_record_cite_still_breaks_an_id_chain(self):
        text = ("Smith v. Jones, 500 U.S. 100 (2000). "
                "The exhibit appears at ER 12. Id. at 105.")
        self.assertEqual(
            _spans(text),
            [("Smith v. Jones, 500 U.S. 100 (2000)",
              ("cite", "500 U.S. 100"))],
        )

    def test_reporters_containing_app_still_link(self):
        for cite, want in [
            ("12 Cal. App. 4th 55", "12 Cal. App. 4th 55"),
            ("8 Wn. App. 22", "8 Wn. App. 22"),
            ("44 Ohio App. 3d 12", "44 Ohio App. 3d 12"),
            ("200 N.Y. App. Div. 3d 41", "200 N.Y. App. Div. 3d 41"),
            ("700 F. App'x 100", "700 F. App'x 100"),
            ("5 App. D.C. 12", "5 App. D.C. 12"),
        ]:
            with self.subTest(cite=cite):
                found = _spans(f"Smith v. Jones, {cite}, 60 (1993).")
                self.assertEqual(found[0][1], ("cite", f"{want}@60"))


class ConstitutionCiteTests(unittest.TestCase):
    """A constitutional cite has to be a whole word at both ends.

    In Dobbs the word "constitutional" opened a page, and the page before it
    ended in a word ending "-us".  Joined by the newline the extractor puts
    between pages, "…dangerous\\nconstitutional…" read as "U. S. Constitution"
    and linked the reader to the Preamble.
    """

    def _consts(self, text):
        return [text[s:e] for s, e, a in detect_links(text) if a[0] == "const"]

    def test_constitution_inside_constitutional_is_not_a_cite(self):
        self.assertEqual(self._consts("no state constitutional right"), [])

    def test_a_word_ending_in_us_across_a_page_break_is_not_us_const(self):
        for lead in ("dangerous", "various", "previous", "thus"):
            with self.subTest(lead=lead):
                self.assertEqual(
                    self._consts(f"that is {lead}\nconstitutional analysis"), [])

    def test_lower_case_words_are_not_roman_numerals(self):
        # "[IVXLCDM]+" under IGNORECASE reads "did" as Amendment DID.
        for text in ("the amendment did not signal an expansion",
                     "the amendment im proposing",
                     "the article iv wanted"):
            with self.subTest(text=text):
                self.assertEqual(self._consts(text), [])

    def test_the_ordinary_forms_still_link(self):
        for text, spec in [
            ("U.S. Const. amend. XIV", "amend:14:"),
            ("U. S. Const. amend. XIV, § 1", "amend:14:1"),
            ("U.S. Const. art. I, § 8, cl. 3", "art:1:8"),
            ("U.S. Const. pmbl.", "pmbl:0:"),
            # Prose that pins a section cites it.
            ("Article I, Section 8", "art:1:8"),
            ("Amendment XIV, § 1", "amend:14:1"),
        ]:
            with self.subTest(text=text):
                found = [(text[s:e], a) for s, e, a in detect_links(text)
                         if a[0] == "const"]
                self.assertEqual(len(found), 1, found)
                self.assertEqual(found[0][1], ("const", spec))

    def test_a_provision_named_in_prose_is_not_a_link(self):
        # The writer talking about a provision, not pointing the reader to it.
        for text in ("the Fourteenth Amendment", "the First Amendment's text",
                     "the Fourth Amendment's protections", "Amendment XIV",
                     "Article III standing", "Article I and Article II",
                     "the Fifth and Fourteenth Amendments"):
            with self.subTest(text=text):
                self.assertEqual(self._consts(text), [])

    def test_each_provision_is_linked_the_first_time_only(self):
        text = ("U.S. Const. art. I, § 3, cl. 4. Later, Article I, Section 3, "
                "and U.S. Const. art. I, § 3 again; U.S. Const. art. I, § 8; "
                "U.S. Const. amend. XIV, § 1; U.S. Const. amend. XIV, § 1.")
        self.assertEqual(
            [(text[s:e], a[1]) for s, e, a in detect_links(text)
             if a[0] == "const"],
            [("U.S. Const. art. I, § 3, cl. 4", "art:1:3"),
             ("U.S. Const. art. I, § 8", "art:1:8"),
             ("U.S. Const. amend. XIV, § 1", "amend:14:1")])

    def test_a_citation_not_linked_again_is_what_an_id_means(self):
        # The second "art. I, § 3" is the authority the Id. refers to — not
        # Roe, three sentences back.
        text = ("U.S. Const. art. I, § 3. Roe v. Wade, 410 U.S. 113 (1973). "
                "U.S. Const. art. I, § 3. Id. at 120.")
        self.assertFalse(any(a[0] == "cite" and "@120" in a[1]
                             for _s, _e, a in detect_links(text)))

    def test_the_reporters_own_abbreviation_is_read(self):
        # "U. S. Const., Amdt. 1" is how the Court's reporter writes it; the
        # Bluebook's "amend." was all the pattern knew, so Trump v. Hawaii's
        # Establishment Clause cite fell through to the whole document.
        for text, spec in [("U. S. Const., Amdt. 1", "amend:1:"),
                           ("U. S. Const., Amdt. 14, § 1", "amend:14:1"),
                           ("U. S. Const., Amdts. 5, 14", "amend:5:"),
                           ("U. S. Const., Art. III, § 2", "art:3:2")]:
            with self.subTest(text=text):
                found = [(text[s:e], a) for s, e, a in detect_links(text)
                         if a[0] == "const"]
                self.assertEqual([a for _t, a in found], [("const", spec)])

    def test_the_document_with_no_part_named_is_not_a_cite(self):
        # Prose about the Constitution, not a citation to any part of it —
        # linking it sent the reader to the Preamble, which nobody cited.
        for text in ("U.S. Constitution",
                     "the U. S. Constitution guarantees",
                     "authority under the Constitution to decide legal "
                     "questions",
                     "the oath to adhere to the Constitution is not confined"):
            with self.subTest(text=text):
                self.assertEqual(self._consts(text), [])

    def test_a_plural_amendment_is_still_read(self):
        # Prose, so not a link; but the closing word boundary must not leave
        # out the "s" — typed into the lookup box, it opens the amendment.
        import constitution
        m = constitution.CONST_CITE_RE.search(
            "under the Fifth and Fourteenth Amendments")
        self.assertEqual(m.group(0), "Fourteenth Amendments")
        self.assertEqual(constitution.cite_spec(m), "amend:14:")


class PetitionAppendixTests(unittest.TestCase):
    """United Biologics, LLC v. Amerigroup Tenn., Inc., petition for
    certiorari (June 12, 2026), as a PDF's text layer reads it page by page:
    a blank line between pages and the appendix's own page number ("App-13")
    on the next page's first line."""

    AGC = ("Cf. Associated Gen. Contractors, 459 U.S. 519, 541 n.46 (1983). "
           "In short, the list of harmed parties could go on and on.")

    def test_an_id_runs_on_across_a_page(self):
        text = (self.AGC + "\n\nApp-13\nMay all these parties sue? They may "
                "not. Id. at 535 n.31.")
        self.assertEqual(_spans(text)[-1],
                         ("Id. at 535 n.31", ("cite", "459 U.S. 519@535n31")))

    def test_so_it_does_past_a_page_number_alone(self):
        for label in ("14", "xii", "13a", "Pet. App. 13a", "App. 13"):
            with self.subTest(label=label):
                text = (self.AGC + f"\n\n{label}\nMay they sue? Id. at 537.")
                self.assertEqual(_spans(text)[-1],
                                 ("Id. at 537", ("cite", "459 U.S. 519@537")))

    def test_a_new_paragraph_still_ends_it(self):
        text = self.AGC + "\n\nThe statute says otherwise. Id. at 537."
        self.assertNotIn("Id. at 537", [t for t, _a in _spans(text)])

    def test_the_page_label_is_no_part_of_a_case_name(self):
        text = ("cf.\n\nApp-23\nNYNEX Corp. v. Discon, Inc., 525 U.S. 128, "
                "135-36 (1998).")
        self.assertEqual(
            _spans(text)[0],
            ("NYNEX Corp. v. Discon, Inc., 525 U.S. 128, 135-36 (1998)",
             ("cite", "525 U.S. 128@135")))

    def test_an_id_with_a_page_never_means_a_statute(self):
        # "Id. at 280" is Apple v. Pepper, 587 U.S. 273, past the statute;
        # with no case before the statute, it is no link at all ("(Id. at
        # 42-54.)" is the complaint's pages).
        text = ("Apple Inc. v. Pepper, 587 U.S. 273, 279 (2019). Direct "
                "purchasers may sue under 15 U.S.C. §15(a). Id. at 280.")
        self.assertEqual(_spans(text)[-1],
                         ("Id. at 280", ("cite", "587 U.S. 273@280")))
        text = "UAS sues under 15 U.S.C. § 1. (Id. at 42-54.)"
        self.assertEqual([a[0] for _t, a in _spans(text)], ["usc"])

    def test_the_names_its_links_carry(self):
        for text, want in (
                # The question presented opens on "Whether".
                ("Whether Illinois Brick Co. v. Illinois, 431 U.S. 720 "
                 "(1977), bars recovery.",
                 "Illinois Brick Co. v. Illinois, 431 U.S. 720 (1977)"),
                # A quotation's sentence ends before the name.
                ("would nullify the doctrine of Illinois Brick.” Motorola "
                 "Mobility LLC v. AU Optronics Corp., 775 F.3d 816, 822 (7th "
                 "Cir. 2015).",
                 "Motorola Mobility LLC v. AU Optronics Corp., 775 F.3d 816, "
                 "822 (7th Cir. 2015)"),
                # A court is no party.
                ("The opinion of the Sixth Circuit, 155 F.4th 795, is "
                 "reproduced at App.1-62.", "155 F.4th 795"),
                # A capital "V." is an initial, not the separator.
                ("(quoting Cont’l T.\nV., Inc. v. GTE Sylvania, 433 U.S. 36, "
                 "58-59 (1977))",
                 "Cont’l T.\nV., Inc. v. GTE Sylvania, 433 U.S. 36, 58-59 "
                 "(1977)")):
            with self.subTest(want=want[:30]):
                self.assertEqual(_spans(text)[0][0], want)

    def test_an_id_passes_over_the_source_of_a_quotation(self):
        # 470 is a page of both cases; the one in "(quoting …)" is the
        # quotation's source, not the authority the Id. goes on citing.
        text = ("Static Control Components, Inc. v. Lexmark Int'l, Inc., 697 "
                "F.3d 387, 401 (6th Cir. 2012) (quoting NicSand, Inc. v. 3M "
                "Co., 507 F.3d 442, 450 (6th Cir. 2007)). Id. at 470.")
        self.assertEqual(_spans(text)[-1],
                         ("Id. at 470", ("cite", "697 F.3d 387@470")))


class IdChainTests(unittest.TestCase):
    def test_chained_id_does_not_stack_pin_pages(self):
        text = "See 841 F. Supp. 2d 20, 32 (DC 2012). Id., at 48. Id., at 32."
        for _t, (_kind, value) in _spans(text):
            self.assertLessEqual(value.count("@"), 1, value)

    def test_chained_id_remains_the_nearest_clean_antecedent(self):
        text = ("United States v. Miller, 753 F.2d 19 (3d Cir. 1985). "
                "Id. at 23. The court then applied that construction. "
                "Id. at 23, 24.")
        self.assertEqual(
            _spans(text)[-2:],
            [("Id. at 23", ("cite", "753 F.2d 19@23")),
             (", 24", ("cite", "753 F.2d 19@24"))],
        )

    def test_error_words_do_not_look_like_an_er_record_cite(self):
        text = ("United States v. Miller, 753 F.2d 19 (3d Cir. 1985). "
                "The court discussed the alleged error, why the judge had "
                "not erred, and how those errors should be assessed. "
                "Id. at 23, 24.")
        self.assertEqual(
            _spans(text)[-2:],
            [("Id. at 23", ("cite", "753 F.2d 19@23")),
             (", 24", ("cite", "753 F.2d 19@24"))],
        )

    def test_id_looks_past_a_constitutional_citation(self):
        # The Constitution has no pages, so "at 888" means the case before it.
        text = ("United States v. Carpenter, 819 F. 3d 880, 884 (CA6 2016). "
                "The records are not entitled to Fourth Amendment protection. "
                "Id., at 888.")
        self.assertEqual(_spans(text)[-1],
                         ("Id., at 888", ("cite", "819 F. 3d 880@888")))

    def test_id_looks_past_a_case_whose_reporter_lacks_the_page(self):
        # 888 cannot be a page of 425 U. S. 435, but it is one of 819 F. 3d 880.
        text = ("United States v. Carpenter, 819 F. 3d 880 (CA6 2016); "
                "United States v. Miller, 425 U. S. 435 (1976). Id., at 888.")
        self.assertEqual(_spans(text)[-1],
                         ("Id., at 888", ("cite", "819 F. 3d 880@888")))

    def test_id_still_prefers_the_nearest_workable_citation(self):
        text = ("United States v. Carpenter, 819 F. 3d 880 (CA6 2016); "
                "United States v. Miller, 425 U. S. 435 (1976). Id., at 442.")
        self.assertEqual(_spans(text)[-1],
                         ("Id., at 442", ("cite", "425 U.S. 435@442")))

    def test_id_after_parallel_cites_pins_the_first_reporter(self):
        # Turley v. Rednour, 729 F.3d 645, 652 (7th Cir. 2013): 115 is a page
        # of both 536 U.S. 101 and 153 L. Ed. 2d 106, but it is the U.S.
        # Reports that the pin reads against — and whose scan the link opens.
        text = ("National Railroad Passenger Corp. v. Morgan, 536 U.S. 101, "
                "115-21, 122 S.Ct. 2061, 153 L.Ed.2d 106 (2002). Morgan "
                "concerned the timeliness of a hostile work environment "
                "claim. Id. at 115.")
        self.assertEqual(_spans(text)[-1],
                         ("Id. at 115", ("cite", "536 U.S. 101@115")))

    def test_but_not_a_first_reporter_that_lacks_the_page(self):
        # Manuel v. City of Joliet, 903 F.3d 667, 668 (7th Cir. 2018): "___
        # U.S. ___" is no cite, and 920 is no page of 197 L. Ed. 2d 312.
        text = ("Manuel v. Joliet, ___ U.S. ___, 137 S.Ct. 911, 197 L.Ed.2d "
                "312 (2017). The Justices remanded the question whether "
                "Manuel sued in time. Id. at 920-22.")
        self.assertEqual(_spans(text)[-1],
                         ("Id. at 920-22", ("cite", "137 S.Ct. 911@920")))

    def test_subsequent_history_is_no_parallel_cite(self):
        # The affirmance is an authority of its own, and the nearest: read as
        # a parallel of 20 F.3d 50, the pin would have gone back to that.
        text = ("Doe v. Roe, 20 F.3d 50, 55 (2d Cir. 1991), aff'd, 500 U.S. "
                "10 (1992). The Court agreed. Id. at 55.")
        self.assertEqual(_spans(text)[-1],
                         ("Id. at 55", ("cite", "500 U.S. 10@55")))

    def test_id_survives_a_paragraph_of_discussion_of_that_case(self):
        text = ("United States v. Carpenter, 819 F. 3d 880 (CA6 2016). "
                + "The court held that he lacked a reasonable expectation of "
                  "privacy in the location information because he had shared "
                  "it with his wireless carriers, which made the resulting "
                  "business records ordinary third-party records. "
                + "Id., at 888.")
        self.assertEqual(_spans(text)[-1],
                         ("Id., at 888", ("cite", "819 F. 3d 880@888")))

    def test_an_intervening_record_cite_still_breaks_the_chain(self):
        text = ("United States v. Carpenter, 819 F. 3d 880 (CA6 2016). "
                "See J.A. 41. Id., at 888.")
        self.assertNotIn("Id., at 888", [t for t, _a in _spans(text)])

    def test_a_blank_line_still_breaks_the_chain(self):
        text = ("United States v. Carpenter, 819 F. 3d 880 (CA6 2016).\n\n"
                "Id., at 888.")
        self.assertNotIn("Id., at 888", [t for t, _a in _spans(text)])

    def test_a_distant_id_is_not_followed(self):
        text = ("United States v. Carpenter, 819 F. 3d 880 (CA6 2016). "
                + "The court discussed many other matters at length. " * 25
                + "Id., at 888.")
        self.assertNotIn("Id., at 888", [t for t, _a in _spans(text)])


# ---------------------------------------------------------------------------
# build_default_filename, lifted out of the tkinter-importing GUI module
# ---------------------------------------------------------------------------

class UsReportsFilenameTests(unittest.TestCase):
    """A U.S. Reports scan is filed under the reporter it actually shows."""

    def _name(self, item):
        return build_default_filename(item)

    def test_sct_only_case_falls_back_to_the_sct_cite(self):
        item = {"caseName": "District of Columbia v. Wesby",
                "citation": ["138 S. Ct. 577"], "dateFiled": "2018-01-22"}
        self.assertEqual(
            self._name(item),
            "District of Columbia v. Wesby, 138 S. Ct. 577 (2018)")

    def test_resolved_us_cite_wins_over_the_sct_cite(self):
        item = {"caseName": "District of Columbia v. Wesby",
                "citation": ["138 S. Ct. 577"], "dateFiled": "2018-01-22",
                "_us_reports_cite": "583 U.S. 48"}
        self.assertEqual(
            self._name(item),
            "District of Columbia v. Wesby, 583 U.S. 48 (2018)")

    def test_no_us_scan_leaves_ordinary_naming_untouched(self):
        item = {"caseName": "Quinn v. Smith", "citation": ["8 F. 4th 557"],
                "dateFiled": "2021-08-03"}
        # (The reporter comes out in its Bluebook spelling, "F.4th".)
        self.assertEqual(self._name(item), "Quinn v. Smith, 8 F.4th 557 (2021)")

    def test_caines_reports_cited_as_the_bluebook_cites_them(self):
        # Pierson v. Post: CourtListener files Caines' Reports under
        # Caines' Cases ("3 Cai. Cas. 175"); the Bluebook cites Caines'
        # Reports "Cai. R." (table T1).  Caines' Cases, two volumes of the
        # Court of Errors, keep their name.
        spell = cite_forms.bluebook_reporter_spelling
        for cite, court, cited in (
                ("3 Cai. Cas. 175", "nysupct", "3 Cai. R. 175"),
                ("3 Cai. Cas. 175", "", "3 Cai. R. 175"),
                ("1 Cai. Cas. 525", "nysupct", "1 Cai. R. 525"),
                ("2 Cai. Cas. 380", "nycterr", "2 Cai. Cas. 380"),
                ("3 Cai. 175", "", "3 Cai. R. 175"),
                ("3 Caines 175", "", "3 Cai. R. 175")):
            with self.subTest(cite=cite, court=court):
                self.assertEqual(spell(cite, court), cited)
        item = {"caseName": "Pierson v. Post", "citation": ["3 Cai. Cas. 175"],
                "court_id": "nysupct", "dateFiled": "1805-08-01"}
        self.assertEqual(
            self._name(item),
            "Pierson v. Post, 3 Cai. R. 175 (N.Y. Sup. Ct. 1805)")

    def test_normalizer_strips_pincites_and_parallel_cites(self):
        norm = cite_forms.normalized_us_cite
        self.assertEqual(norm("583 U.S. 48, 57"), "583 U.S. 48")
        self.assertEqual(norm("Wesby, 583 U.S. 48 (2018)"), "583 U.S. 48")
        self.assertEqual(norm("138 S. Ct. 577"), "")


class IllinoisStatuteTests(unittest.TestCase):
    """The Illinois Compiled Statutes are cited by chapter, in a reporter's
    shape: "775 Ill. Comp. Stat. 35 § 15" was linked as volume 775 of a
    reporter "Ill. Comp. Stat.", page 35 — a case that does not exist."""

    def links(self, text):
        return [(text[s:e], kind) for s, e, (kind, _v) in detect_links(text)]

    def test_each_form_is_the_statute(self):
        for text in ("775 Ill. Comp. Stat. 35 § 15",
                     "775 Ill. Comp. Stat. 35/15 (2020)",
                     "775 Ill. Comp. Stat. Ann. 35/15",
                     "735 Ill. Comp. Stat. § 5/2-1116 (2012)",
                     "65 Ill. Comp. Stat. 5, with six elected trustees",
                     "775 ILCS 35/15"):
            with self.subTest(text=text):
                links = self.links(f"See {text}.")
                self.assertEqual(len(links), 1, links)
                self.assertEqual(links[0][1], "browse")
                self.assertNotEqual(links[0][1], "cite")

    def test_never_a_reporter(self):
        for rep in ("Ill. Comp. Stat.", "Ill. Comp. Stat. Ann.", "ILCS"):
            with self.subTest(rep=rep):
                self.assertFalse(_valid_case_reporter(rep))


if __name__ == "__main__":
    unittest.main()
