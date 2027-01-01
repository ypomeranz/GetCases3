import json
import os
import sqlite3
import tempfile
import tkinter as tk
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import ANY, Mock, call, patch

os.environ["GETCASES_SKIP_DEPENDENCY_PROMPT"] = "1"

from link_fakes import follower, one_link
from link_follower import Cited
from bluebook_names import (
    apply_caption_case_reference,
    abbreviate_case_name,
    caption_case_reference_tokens,
    collapse_personal_all_caps_run,
    courtlistener_case_name,
    described_person_surname,
    group_case_name,
    is_personal_all_caps_run,
    name_persons_by_surname,
    normal_case_caption,
    refine_caption_case,
)
from bluebook_parentheticals import (
    bench_size,
    decided_en_banc,
    join_parentheticals,
    order_parentheticals,
    split_trailing_parentheticals,
)
from app_settings import (
    cite_by_state_numbers as save_state_numbers,
    cites_by_state_numbers as load_state_numbers,
)
from case_citation import case_citation
from case_facts import read_facts
from citation_fakes import citation, cited_reader, copies, writers
from citation_lookup import Learned
from opinion_citation import OpinionCitation
from citation_overrides import (
    add_pin_to_base,
    citation_identity_keys,
    find_override,
    format_edited_citation,
    update_overrides,
)
from court_catalog import bluebook_federal_trial_court, state_of_court
from cite_forms import (
    bluebook_display_name,
    citation_search_variants,
    decision_date_paren,
    docket_cite,
    nominative_display_cite,
    public_domain_cite,
)
from case_search import cl_item_for_citation
from case_law_files import (
    CaseLawPageOpinion,
    CaseLawTextRecord,
    case_law_case_html,
    case_law_html_url,
    case_law_pdf_for_json_url,
    cites_led_by,
    case_law_text_for_cite,
    case_law_text_for_pdf_url,
    case_law_text_record,
    case_law_pdf_choices_for_cites,
    case_law_listed_url,
    CASE_LAW_VOLUMES,
    case_law_page_opinions,
    match_page_opinion,
    static_case_law_url,
)
from case_text import combined_parts_cover_typed, pick_combined_opinion
from text_links import (
    recap_citation_ranges,
    build_recap_spec_index,
    special_citation_ranges,
)
from bluebook_names import cut_companion_cases
from state_fl import FlStatuteDoc
from rtf_output import dump_to_rtf, plain_without_layout_chars
import scan_reading
from scholar_caption import scholar_caption_name
from scan_names import case_law_reporter_cite, scan_printed_cite
from scholar_cases import scholar_item_from_blocks
from source_texts import (
    CasePdfTextSource,
    case_law_text_for_scan,
    case_law_may_hold,
    case_law_text_source,
    case_pdf_text_source,
)
from typed_citations import citation_link_name
from pdf_window import PdfWindow
from saved_opinion_search import opinion_db_spotlight_results
import bookmarks
from bookmarks import Bookmarks
from bookmarks_menu import BookmarksMenu
from saved_documents import SavedDocuments
from citation_opener import (
    follow_citation, open_authority, open_statute_action,
)
from scan_process import detect_links as detect_brief_links
from typed_citations import only_case_cited
from courtlistener_gui import (
    CourtListenerGUI,
)
from reader_window import ReaderWindow
from google_scholar import (
    Block, OpinionPart, ScholarResult, Span, bears_citation, educate_quotes,
)
from opinion_db import (
    OpinionDB, _gz_pack, _gz_unpack_prefix, _header_cites, extract_record,
)

try:
    import pypdfium2  # noqa: F401
    HAVE_PDFIUM = True
except ImportError:
    HAVE_PDFIUM = False


class SmartQuoteTests(unittest.TestCase):
    def test_outer_double_quote_closes_after_spaced_inner_single_quote(self):
        text = (
            'The Government safeguards the flag\'s identity " \'as the unique '
            'and unalloyed symbol of the Nation.\' " Brief for United States.'
        )
        expected = (
            "The Government safeguards the flag" + chr(0x2019)
            + "s identity " + chr(0x201c) + " " + chr(0x2018)
            + "as the unique and unalloyed symbol of the Nation."
            + chr(0x2019) + " " + chr(0x201d)
            + " Brief for United States."
        )
        self.assertEqual(educate_quotes(text), expected)

    def test_separate_double_quoted_phrases_still_pair(self):
        expected = (
            "One " + chr(0x201c) + "quotation" + chr(0x201d)
            + " and another " + chr(0x201c) + "quotation" + chr(0x201d) + "."
        )
        self.assertEqual(
            educate_quotes('One "quotation" and another "quotation".'), expected,
        )


class MassachusettsNominativeTests(unittest.TestCase):
    """Tyng, Pickering, Metcalf, Cushing, Gray and Allen are volumes of the
    Massachusetts Reports under their reporters' names: same pages, the
    volume offset by the series before them."""

    def test_each_reporter_maps_onto_its_mass_volumes(self):
        from citations import mass_reports_cite
        for cite, mass in (
            ("1 Tyng 1", "2 Mass. 1"), ("16 Tyng 1", "17 Mass. 1"),
            ("1 Pick. 1", "18 Mass. 1"), ("19 Pick. 234", "36 Mass. 234"),
            ("24 Pick. 1", "41 Mass. 1"),
            ("4 Met. 111", "45 Mass. 111"), ("13 Met. 1", "54 Mass. 1"),
            ("5 Cush. 198", "59 Mass. 198"), ("12 Cush. 1", "66 Mass. 1"),
            ("1 Gray 1", "67 Mass. 1"), ("16 Gray 1", "82 Mass. 1"),
            ("1 Allen 1", "83 Mass. 1"), ("14 Allen 1", "96 Mass. 1"),
            ("1 Pickering 5", "18 Mass. 5"), ("19 Pick 234", "36 Mass. 234"),
        ):
            with self.subTest(cite=cite):
                self.assertEqual(mass_reports_cite(cite), mass)

    def test_a_volume_past_the_series_is_no_citation(self):
        from citations import mass_reports_cite
        self.assertEqual(mass_reports_cite("25 Pick. 1"), "")
        self.assertEqual(mass_reports_cite("17 Gray 1"), "")
        self.assertEqual(mass_reports_cite("8 Wall. 168"), "")

    def test_the_names_link_in_running_text(self):
        for text, action in (
            ("Commonwealth v. Hunt, 45 Mass. (4 Met.) 111 (1842).",
             ("cite", "45 Mass. 111")),
            ("Brown v. Kendall, 6 Cush. 292, 295 (1850).",
             ("cite", "6 Cush. 292@295")),
            ("Doe v. Roe, 1 Gray 1 (1854).", ("cite", "1 Gray 1")),
            ("Doe v. Roe, 4 Allen 5 (1862).", ("cite", "4 Allen 5")),
        ):
            with self.subTest(text=text):
                links = detect_brief_links(text)
                self.assertEqual(links[0][2], action)
        self.assertEqual(detect_brief_links("He had 30 Gray 5 hairs."), [])

    def test_a_lookup_tries_the_mass_cite_after_the_one_typed(self):
        from cite_forms import citation_search_variants
        self.assertEqual(citation_search_variants("19 Pick. 234"),
                         ("19 Pick. 234", "36 Mass. 234"))
        self.assertEqual(
            citation_search_variants("Smith v. Jones, 5 Cush. 198, 200"),
            ("Smith v. Jones, 5 Cush. 198, 200",
             "Smith v. Jones, 59 Mass. 198, 200"))

    def test_courtlistener_is_asked_for_the_mass_cite_too(self):
        client = Mock()
        client.lookup_citation.side_effect = [
            [],
            [{"status": 200, "clusters": [{
                "id": 36, "case_name": "Smith v. Jones",
                "citations": ["36 Mass. 234"], "court_id": "mass"}]}],
        ]
        item = cl_item_for_citation(client, "19 Pick. 234")
        self.assertEqual(item["cluster_id"], 36)
        self.assertEqual(client.lookup_citation.call_args_list,
                         [call("19 Pick. 234"), call("36 Mass. 234")])


class RenamedAndRenumberedReporterTests(unittest.TestCase):
    """Reporters known by more than one name: state nominative reports
    renumbered into the official series, series renamed partway through,
    and one series written several ways."""

    def test_each_state_s_nominative_reports_map_onto_its_official_series(self):
        from citations import state_nominative_cites
        for cite, official in (
            # Illinois
            ("1 Breese 5", "1 Ill. 5"), ("4 Scam. 5", "5 Ill. 5"),
            ("1 Gilm. 5", "6 Ill. 5"), ("5 Gilm. 5", "10 Ill. 5"),
            # Kentucky
            ("1 Bibb 5", "4 Ky. 5"), ("3 A.K. Marsh. 5", "10 Ky. 5"),
            ("3 A. K. Marsh. 5", "10 Ky. 5"),
            ("1 Litt. Sel. Cas. 5", "16 Ky. 5"), ("7 T.B. Mon. 5", "23 Ky. 5"),
            ("1 J.J. Marsh. 5", "24 Ky. 5"), ("9 Dana 5", "39 Ky. 5"),
            ("18 B. Mon. 5", "57 Ky. 5"), ("2 Duv. 5", "63 Ky. 5"),
            ("14 Bush 5", "77 Ky. 5"),
            # Tennessee
            ("2 Overt. 5", "2 Tenn. 5"), ("10 Yer. 5", "18 Tenn. 5"),
            ("1 Hum. 5", "20 Tenn. 5"), ("3 Head 5", "40 Tenn. 5"),
            ("12 Heisk. 5", "59 Tenn. 5"), ("16 Lea 5", "84 Tenn. 5"),
            # Virginia
            ("1 Va. Cas. 5", "3 Va. 5"), ("6 Call 5", "10 Va. 5"),
            ("1 Hen. & M. 5", "11 Va. 5"), ("12 Leigh 5", "39 Va. 5"),
            ("33 Gratt. 5", "74 Va. 5"),
            # Delaware
            ("5 Harr. 5", "5 Del. 5"), ("1 W.W. Harr. 5", "31 Del. 5"),
            ("20 Terry 5", "59 Del. 5"),
            # Mississippi, Pennsylvania, New York
            ("1 S. & M. 5", "9 Miss. 5"), ("10 George 5", "39 Miss. 5"),
            ("10 Barr 5", "10 Pa. 5"), ("14 Wright 5", "50 Pa. 5"),
            ("1 Seld. 5", "5 N.Y. 5"), ("4 Kern. 5", "14 N.Y. 5"),
        ):
            with self.subTest(cite=cite):
                self.assertEqual(state_nominative_cites(cite), [official])

    def test_an_abbreviation_two_states_used_tries_both(self):
        from citations import state_nominative_cites
        self.assertEqual(state_nominative_cites("4 Met. 111"),
                         ["45 Mass. 111", "61 Ky. 111"])
        self.assertEqual(state_nominative_cites("1 Sneed 5"),
                         ["2 Ky. 5", "33 Tenn. 5"])
        # Only Massachusetts' Metcalf ran past four volumes.
        self.assertEqual(state_nominative_cites("9 Met. 5"), ["50 Mass. 5"])

    def test_a_bare_name_links_only_where_a_citation_stands(self):
        text = "He sold 3 Head 5 times; see Doe v. Roe, 3 Head 5 (1859)."
        spans = [text[s:e] for s, e, _a in detect_brief_links(text)]
        self.assertEqual(spans, ["Doe v. Roe, 3 Head 5 (1859)"])

    def test_the_bluebook_parallel_form_links_as_the_official_cite(self):
        links = detect_brief_links("Doe v. Roe, 61 Ky. (4 Met.) 1 (1862).")
        self.assertEqual(links[0][2], ("cite", "61 Ky. 1"))

    def test_a_lookup_tries_every_official_series_it_could_be(self):
        from cite_forms import citation_search_variants
        self.assertEqual(citation_search_variants("4 Met. 111"),
                         ("4 Met. 111", "45 Mass. 111", "61 Ky. 111"))

    def test_a_renamed_series_is_tried_under_its_other_name(self):
        from citations import reporter_citation_variants
        self.assertEqual(reporter_citation_variants("80 App. D.C. 12"),
                         ("80 App. D.C. 12", "80 U.S. App. D.C. 12"))
        self.assertEqual(reporter_citation_variants("20 Fed. Cl. 5"),
                         ("20 Fed. Cl. 5", "20 Cl. Ct. 5"))
        self.assertEqual(reporter_citation_variants("30 Fed. Cl. 5"),
                         ("30 Fed. Cl. 5",))

    def test_another_spelling_of_a_series_is_tried_and_cited_as_bluebook(self):
        from citations import reporter_citation_variants
        for typed, bluebook in (
            ("250 Ore. 12", "250 Or. 12"), ("12 Maine 45", "12 Me. 45"),
            ("120 Okl. Cr. 5", "120 Okla. Crim. 5"),
            ("140 Tex. Cr. R. 3", "140 Tex. Crim. 3"),
            ("95 Sup. Ct. 1", "95 S. Ct. 1"),
            ("250 A.D. 5", "250 App. Div. 5"),
            ("5 Johnson 10", "5 Johns. 10"),
        ):
            with self.subTest(typed=typed):
                self.assertIn(bluebook, reporter_citation_variants(typed))
        item = {"caseName": "Doe v. Roe", "citation": ["250 Ore. 12"],
                "dateFiled": "1968-01-01", "court_id": "or"}
        self.assertEqual(bluebook_display_name(item),
                         "Doe v. Roe, 250 Or. 12 (1968)")


class FullStateNameReporterTests(unittest.TestCase):
    """A state's reports cited by the state's name in full."""

    def test_the_full_name_is_tried_as_the_bluebook_abbreviation(self):
        from citations import reporter_citation_variants
        for typed, bluebook in (
            ("1 Massachusetts 15", "1 Mass. 15"),
            ("12 North Carolina 30", "12 N.C. 30"),
            ("5 West Virginia 7", "5 W. Va. 7"),
            ("200 Washington 5", "200 Wash. 5"),
            ("3 Maine 4", "3 Me. 4"),
        ):
            with self.subTest(typed=typed):
                self.assertIn(bluebook, reporter_citation_variants(typed))

    def test_and_finds_the_same_folder_on_static_case_law(self):
        from case_law_files import static_case_law_url
        self.assertEqual(static_case_law_url("12 North Carolina 30"),
                         static_case_law_url("12 N.C. 30"))
        self.assertIn("/nc/12/", static_case_law_url("12 N.C. 30"))

    def test_every_state_keeps_static_case_law_s_own_folder_name(self):
        import re
        from citations import _STATE_REPORTER_NAMES, case_law_reporter_slug
        for full, abbr in _STATE_REPORTER_NAMES.items():
            mechanical = re.sub(r"-+", "-", re.sub(
                r"[^a-z0-9-]", "", abbr.lower().replace(" ", "-"))).strip("-")
            with self.subTest(state=full):
                self.assertEqual(case_law_reporter_slug(full), mechanical)

    def test_it_links_in_a_citation_but_not_in_prose(self):
        text = "Commonwealth v. Smith, 1 Massachusetts 15 (1804)."
        self.assertEqual(detect_brief_links(text)[0][2],
                         ("cite", "1 Massachusetts 15"))
        self.assertEqual(detect_brief_links("in about 3 Texas 12 counties"),
                         [])

    def test_it_is_cited_by_the_abbreviation(self):
        item = {"caseName": "Commonwealth v. Smith",
                "citation": ["1 Massachusetts 15"],
                "dateFiled": "1804-01-01", "court_id": "mass"}
        self.assertEqual(bluebook_display_name(item),
                         "Commonwealth v. Smith, 1 Mass. 15 (1804)")


class WashingtonCertificationTests(unittest.TestCase):
    """Bradley v. Am. Smelting & Refin. Co., 104 Wash. 2d 677 (1985), and
    the passage citing Garratt v. Dailey that turned up the problems."""

    BRADLEY = (
        '<div id="gs_opinion"><center><b>104 Wn.2d 677 (1985)</b></center>'
        "<center><b>709 P.2d 782</b></center>"
        '<center><h3 id="gsl_case_name">CERTIFICATION FROM THE UNITED STATES '
        "DISTRICT COURT FOR THE WESTERN DISTRICT OF WASHINGTON IN<br/> "
        "MICHAEL O. BRADLEY, ET AL, Plaintiffs,<br/> v.<br/> AMERICAN "
        "SMELTING AND REFINING COMPANY, Defendant.</h3></center>"
        "<center>No. 51094-6.</center><center><p><b>The Supreme Court of "
        "Washington, En Banc.</b></p></center><center>November 14, 1985."
        "</center><p>Michael Bradley owns land. American Smelting and "
        "Refining Company operates a smelter.</p></div>"
    )

    def test_a_sentence_ending_in_state_is_not_part_of_the_next_name(self):
        text = ("This has been the reasoning of the decisions of this State. "
                "Garratt v. Dailey, 46 Wn.2d 197, 279 P.2d 1091 (1955) "
                "involved a 5-year-old boy.")
        spans = [text[s:e] for s, e, _a in detect_brief_links(text)]
        self.assertEqual(spans[0], "Garratt v. Dailey, 46 Wn.2d 197")

    def test_nor_is_a_spelled_out_table_word(self):
        text = "So held this Court. Roe v. Wade, 410 U.S. 113 (1973)."
        spans = [text[s:e] for s, e, _a in detect_brief_links(text)]
        self.assertEqual(spans[0], "Roe v. Wade, 410 U.S. 113 (1973)")

    def test_but_a_name_s_own_abbreviations_still_belong_to_it(self):
        text = "See Palsgraf v. Long Island R.R. Co., 248 N.Y. 339 (1928)."
        spans = [text[s:e] for s, e, _a in detect_brief_links(text)]
        self.assertEqual(
            spans[0], "Palsgraf v. Long Island R.R. Co., 248 N.Y. 339 (1928)")

    def test_the_certifying_court_is_not_part_of_the_name(self):
        from google_scholar import parse_opinion_blocks
        from opinion_db import extract_record
        blocks = parse_opinion_blocks(self.BRADLEY)
        self.assertEqual(
            bluebook_display_name(scholar_item_from_blocks(blocks)),
            "Bradley v. Am. Smelting & Refin. Co., 104 Wash. 2d 677 (1985)")
        self.assertEqual(
            extract_record("https://scholar.google.com/scholar_case?case=1",
                           self.BRADLEY)["name"],
            "Bradley v. Am. Smelting & Refin. Co.")

    def test_a_certification_lead_needs_a_case_after_it(self):
        self.assertEqual(abbreviate_case_name("Certification Bd. v. Smith"),
                         "Certification Bd. v. Smith")

    def test_wn_2d_is_cited_as_the_official_wash_2d(self):
        item = {"caseName": "Garratt v. Dailey", "citation": ["46 Wn.2d 197"],
                "dateFiled": "1955-01-27", "court_id": "wash"}
        self.assertEqual(bluebook_display_name(item),
                         "Garratt v. Dailey, 46 Wash. 2d 197 (1955)")


class CaptionCapitalizationTests(unittest.TestCase):
    def test_a_generational_suffix_is_not_the_surname(self):
        # State v. McKelvey, 544 P.3d 632 (Alaska 2024): Scholar's caption
        # "John William McKELVEY III" cited as "State v. I.I.I." — the
        # all-caps "III" read as the surname, "McKELVEY" missed for its "c".
        self.assertEqual(
            collapse_personal_all_caps_run("John William McKELVEY III"),
            "McKELVEY")
        self.assertEqual(collapse_personal_all_caps_run("John SMITH, Jr."),
                         "SMITH")
        self.assertEqual(collapse_personal_all_caps_run("Angus MacDONALD"),
                         "MacDONALD")
        # An entity numbering itself keeps its numeral.
        self.assertEqual(collapse_personal_all_caps_run("ACME FUND II"),
                         "ACME FUND II")
        self.assertEqual(
            collapse_personal_all_caps_run("Blackstone Fund III"),
            "Blackstone Fund III")

    def test_a_surname_standing_before_its_suffix_cites_alone(self):
        self.assertEqual(
            abbreviate_case_name("State v. McKelvey III",
                                 court_state="alaska"),
            "State v. McKelvey")
        self.assertEqual(abbreviate_case_name("Acme Fund III v. Jones"),
                         "Acme Fund III v. Jones")

    def test_mckelvey_is_cited_by_his_surname(self):
        from google_scholar import parse_opinion_blocks
        blocks = parse_opinion_blocks(
            '<div id="gs_opinion"><center><b>544 P.3d 632 (2024)</b>'
            '</center><center><h3 id="gsl_case_name">STATE of Alaska, '
            "Petitioner,<br/> v.<br/> John William McKELVEY III, "
            "Respondent.</h3></center><center>Supreme Court No. S-17910."
            "</center><center><p><b>Supreme Court of Alaska.</b></p>"
            "</center><center>March 8, 2024.</center><p>John William "
            "McKelvey III lived on a property. McKelvey grew marijuana.</p>"
            "</div>")
        item = scholar_item_from_blocks(blocks)
        self.assertEqual(bluebook_display_name(item),
                         "State v. McKelvey, 544 P.3d 632 (Alaska 2024)")

    WILSON = (
        '<div id="gs_opinion"><center><b>543 P.3d 440 (2024)</b></center>'
        '<center><h3 id="gsl_case_name">STATE of Hawai`i, Plaintiff-'
        "Appellant,<br/> v.<br/> Christopher L. WILSON, Defendant-Appellee."
        "</h3></center><center>SCAP-22-0000561.</center><center><p><b>"
        "Supreme Court of Hawai`i.</b></p></center><center>February 7, "
        "2024.</center><p>We hold that in Hawai`i there is no state "
        "constitutional right to carry a firearm in public. The State "
        "appeals an order dismissing charges against Christopher Wilson."
        "</p></div>")

    def test_hawaii_spelled_with_its_okina_is_hawaii(self):
        # State v. Wilson, 543 P.3d 440 (Haw. 2024): Scholar sets the ʻokina
        # as a backtick, "Supreme Court of Hawai`i", which no table knew —
        # cited "Hawai'i v. Wilson, 543 P.3d 440 (2024)", the court lost and
        # the State's own court not known for its own.
        from google_scholar import parse_opinion_blocks
        from opinion_db import extract_record
        blocks = parse_opinion_blocks(self.WILSON)
        self.assertEqual(bluebook_display_name(scholar_item_from_blocks(
            blocks)), "State v. Wilson, 543 P.3d 440 (Haw. 2024)")
        self.assertEqual(
            extract_record("https://scholar.google.com/scholar_case?case=1",
                           self.WILSON)["name"], "State v. Wilson")

    def test_every_okina_spelling_names_the_same_courts(self):
        from court_catalog import bluebook_court_from_name
        for okina in ("`", "'", "‘", "’", "ʻ", ""):
            hawaii = f"Hawai{okina}i"
            self.assertEqual(
                bluebook_court_from_name(f"Supreme Court of {hawaii}"),
                "Haw.", hawaii)
            self.assertEqual(bluebook_court_from_name(
                f"Intermediate Court of Appeals of {hawaii}"),
                "Haw. Ct. App.", hawaii)
            self.assertEqual(
                state_of_court("", f"Supreme Court of {hawaii}"), "hawaii")
        self.assertEqual(state_of_court(
            "", "United States District Court, D. Hawai`i"), "")

    def test_a_state_named_only_by_its_courts_header_keeps_the_designation(
            self):
        # Saved from Scholar alone, a state case had no court to tell the
        # name rule it was the State's own: "Pennsylvania v. Pierce".
        from opinion_db import extract_record
        page = (
            '<div id="gs_opinion"><center><b>786 A.2d 203 (2001)</b>'
            '</center><center><h3 id="gsl_case_name">COMMONWEALTH of '
            "Pennsylvania, Appellee,<br/> v.<br/> Charles PIERCE, Appellant."
            "</h3></center><center><p><b>Supreme Court of Pennsylvania.</b>"
            "</p></center><center>Decided December 19, 2001.</center>"
            "<p>Charles Pierce appeals.</p></div>")
        self.assertEqual(extract_record(
            "https://scholar.google.com/scholar_case?case=2", page)["name"],
            "Commonwealth v. Pierce")
        # A federal court's case keeps the State's name.
        federal = page.replace("Supreme Court of Pennsylvania",
                               "United States Court of Appeals, Third Circuit")
        self.assertEqual(extract_record(
            "https://scholar.google.com/scholar_case?case=3", federal)["name"],
            "Pennsylvania v. Pierce")

    def test_apostrophe_and_mc_names_from_all_caps(self):
        self.assertEqual(
            normal_case_caption("O'BRIEN v. MCFADDEN"),
            "O'Brien v. McFadden",
        )
        self.assertEqual(normal_case_caption("McFADDEN"), "McFadden")

    def test_authoritative_mixed_case_brand_is_preserved(self):
        self.assertEqual(
            normal_case_caption("NBCUniversal Media, LLC"),
            "NBCUniversal Media, LLC",
        )

    def test_quoted_all_caps_word_capitalizes_inside_the_quotes(self):
        # THE "SCOTLAND.", 105 U.S. 24: the capital must reach the first
        # letter through the reporter's quotation mark, in either style.
        self.assertEqual(
            normal_case_caption("THE “SCOTLAND.”"), "The “Scotland.”")
        self.assertEqual(
            normal_case_caption('THE "SCOTLAND."'), 'The "Scotland."')
        # A digit-led token is an ordinal, not a name: its tail stays lower.
        self.assertEqual(
            normal_case_caption("42ND STREET CO. v. SMITH"),
            "42nd Street Co. v. Smith")

    def test_naacp_survives_all_caps_caption_normalization(self):
        name = normal_case_caption("NAACP v. ALABAMA")
        self.assertEqual(name, "NAACP v. Alabama")
        self.assertEqual(abbreviate_case_name(name), "NAACP v. Alabama")

    def test_courtlistener_name_preserves_api_capitalization(self):
        self.assertEqual(
            courtlistener_case_name({
                "case_name": "NBCUniversal Media, LLC v. Example",
                "case_name_full": "A Different Full Caption",
            }),
            "NBCUniversal Media, LLC v. Example",
        )
        self.assertEqual(
            courtlistener_case_name({
                "caseNameFull": "O'Brien v. McFadden",
            }),
            "O'Brien v. McFadden",
        )

    def test_usa_entity_is_not_mistaken_for_caps_surname(self):
        self.assertFalse(is_personal_all_caps_run(["USA", "LLC"], ["McDonald's"]))
        self.assertFalse(is_personal_all_caps_run(["MEDIA", "LLC"], ["NBCUniversal"]))
        self.assertTrue(is_personal_all_caps_run(["BREWBAKER"], ["Brent"]))
        self.assertTrue(is_personal_all_caps_run(["THOMAS"], ["Corrine", "Morgan"]))
        self.assertTrue(is_personal_all_caps_run(["EMORY"], ["Dr.", "Theresa", "Swain"]))

    def test_table_abbreviation_is_not_mistaken_for_caps_surname(self):
        # "R.R." is all caps because its letters are capitals, not because a
        # reporter set a surname that way.  Read as a surname it took the
        # place name with it, citing Palsgraf as "Palsgraf v. R.R. Co.".
        self.assertFalse(is_personal_all_caps_run(["R.R."], ["Long", "Island"]))
        self.assertFalse(is_personal_all_caps_run(["RY."], ["Long", "Island"]))
        self.assertFalse(is_personal_all_caps_run(["CENT."], ["New", "York"]))
        self.assertEqual(
            collapse_personal_all_caps_run("Long Island R.R. Co."),
            "Long Island R.R. Co.",
        )
        self.assertEqual(
            abbreviate_case_name("Palsgraf v. Long Island R.R. Co."),
            "Palsgraf v. Long Island R.R. Co.",
        )
        self.assertEqual(
            abbreviate_case_name("Palsgraf v. Long Island Railroad Co."),
            "Palsgraf v. Long Island R.R. Co.",
        )

    def test_mixed_case_caps_run_drops_any_name_shaped_first_names(self):
        self.assertEqual(
            collapse_personal_all_caps_run("Corrine Morgan THOMAS"),
            "THOMAS",
        )
        self.assertEqual(
            collapse_personal_all_caps_run("Dr. Theresa Swain EMORY"),
            "EMORY",
        )
        self.assertEqual(
            collapse_personal_all_caps_run("McDonald's USA, LLC"),
            "McDonald's USA, LLC",
        )
        self.assertEqual(
            collapse_personal_all_caps_run("NBCUniversal MEDIA, LLC"),
            "NBCUniversal MEDIA, LLC",
        )
        self.assertEqual(
            collapse_personal_all_caps_run("The BOEING COMPANY"),
            "The BOEING COMPANY",
        )
        self.assertEqual(
            collapse_personal_all_caps_run("A&M Records, Inc."),
            "A&M Records, Inc.",
        )
        self.assertEqual(
            collapse_personal_all_caps_run("CITIZENS FOR A BETTER ENVIRONMENT"),
            "CITIZENS FOR A BETTER ENVIRONMENT",
        )
        self.assertEqual(
            collapse_personal_all_caps_run("The PRESIDENT"),
            "The PRESIDENT",
        )

    def test_a_lone_capitalized_last_word_is_a_surname(self):
        # Scholar sets only a person's surname in capitals, an entity's
        # whole name: two or three words with the last alone in capitals
        # name a person, whatever the given name ("Markwayne") and even
        # where the surname is also a business noun ("Church", "Law").
        for caption, surname in (
                ("Markwayne MULLIN", "MULLIN"),
                ("Markwayne A. MULLIN", "MULLIN"),
                ("Markwayne CHURCH", "CHURCH"),
                ("Markwayne A. CHURCH", "CHURCH"),
                ("M. Wayne STEEL", "STEEL"),
                ("Dequarius LAW", "LAW"),
                ("DeShawn BANK", "BANK"),
                ("Shaun A. FIELDS", "FIELDS")):
            with self.subTest(caption=caption):
                self.assertEqual(collapse_personal_all_caps_run(caption),
                                 surname)

    def test_but_not_a_word_no_one_bears_or_a_firm_s_opening(self):
        for caption in (
                # No one's surname.
                "Markwayne CORPORATION", "Markwayne SAVINGS",
                # A business word or a brand's spelling ahead of it.
                "Tribune MEDIA", "NBCUniversal MEDIA", "American STEEL",
                "First BANK",
                # Initials alone may be a firm's (rule 10.2.1(g)).
                "J. W. CHURCH",
                # More than three words.
                "Dequarius Lamont Tyrese CHURCH"):
            with self.subTest(caption=caption):
                self.assertEqual(collapse_personal_all_caps_run(caption),
                                 caption)

    def test_a_lone_capitalized_surname_in_a_scholar_caption(self):
        from google_scholar import parse_opinion_blocks
        for caption, cited in (
                ("UNITED STATES, Appellee,<br/>v.<br/>Markwayne A. CHURCH, "
                 "Appellant.", "United States v. Church"),
                ("Jane DOE, Plaintiff,<br/>v.<br/>Markwayne MULLIN, "
                 "Secretary of Homeland Security, et al., Defendants.",
                 "Doe v. Mullin")):
            with self.subTest(caption=caption):
                blocks = parse_opinion_blocks(
                    _scholar_page("1 F.4th 1 (2021)", caption))
                self.assertEqual(
                    abbreviate_case_name(scholar_caption_name(blocks)),
                    cited)

    def test_an_office_after_an_all_caps_name_makes_it_a_person(self):
        # Mullin v. Doe (2026): the caption is all in capitals, so only the
        # office after the comma shows "Markwayne Mullin" to be a person.
        # It had been cited "Markwayne Mullin v. Doe".
        from google_scholar import parse_opinion_blocks
        for caption, cited in (
                ("MARKWAYNE MULLIN, SECRETARY, DEPARTMENT OF HOMELAND "
                 "SECURITY, ET AL., Petitioners,<br/>v.<br/>DAHLIA DOE, ET "
                 "AL.", "Mullin v. Doe"),
                ("DONALD J. TRUMP, PRESIDENT OF THE UNITED STATES, ET AL., "
                 "Petitioners,<br/>v.<br/>JANE DOE", "Trump v. Doe"),
                ("JANE DOE, Plaintiff,<br/>v.<br/>MARKWAYNE MULLIN, IN HIS "
                 "OFFICIAL CAPACITY AS SECRETARY, Defendant.",
                 "Doe v. Mullin"),
                ("JANE DOE, Plaintiff,<br/>v.<br/>MARKWAYNE MULLIN, "
                 "INDIVIDUALLY, Defendant.", "Doe v. Mullin"),
                # …and so does a generational suffix.
                ("UNITED STATES, Appellant,<br/>v.<br/>MARKWAYNE MULLIN, "
                 "JR., Appellee.", "United States v. Mullin"),
                ("UNITED STATES, Appellant,<br/>v.<br/>MARKWAYNE A. "
                 "MULLIN, III, Appellee.", "United States v. Mullin"),
                ("ACME FUND, II, Appellant,<br/>v.<br/>JOHN DOE.",
                 "Acme Fund v. Doe"),
                # A firm may be a trustee, or act through its officers.
                ("WELLS FARGO, AS TRUSTEE, Plaintiff,<br/>v.<br/>JOHN DOE, "
                 "Defendant.", "Wells Fargo v. Doe"),
                ("PLANNED PARENTHOOD, BY AND THROUGH ITS DIRECTOR, "
                 "Plaintiff,<br/>v.<br/>JOHN DOE, Defendant.",
                 "Planned Parenthood v. Doe"),
                ("ACME CORP., PRESIDENT, Appellant,<br/>v.<br/>JOHN DOE.",
                 "Acme Corp. v. Doe")):
            with self.subTest(caption=caption):
                blocks = parse_opinion_blocks(
                    _scholar_page("1 U.S. 1 (2026)", caption))
                self.assertEqual(
                    abbreviate_case_name(scholar_caption_name(blocks)),
                    cited)

    def test_described_person_surname(self):
        for name, description in (
                ("Markwayne Mullin", "Secretary, Department of Homeland "
                                     "Security"),
                ("Markwayne Mullin", "Acting Secretary of Homeland Security"),
                ("Markwayne Mullin", "in his official capacity"),
                ("Markwayne Mullin", "Jr."),
                ("Markwayne Mullin", "III, Secretary of Homeland Security")):
            with self.subTest(name=name, description=description):
                self.assertEqual(described_person_surname(name, description),
                                 "Mullin")
        for name, description in (
                ("Markwayne Mullin", "Petitioner"),
                ("Acme Fund", "II"),
                ("Blackstone Capital Partners", "III"),
                ("Wells Fargo", "as Trustee"),
                ("Planned Parenthood", "by and through its Director"),
                ("Board of Education", "Superintendent"),
                ("Acme Corp.", "President")):
            with self.subTest(name=name, description=description):
                self.assertIsNone(described_person_surname(name, description))

    def test_possessive_s_is_not_a_surname_prefix(self):
        # The O'BRIEN → O'Brien rule must not capitalize a possessive:
        # Wasserman's Inc. v. Township of Middletown, 137 N.J. 238 (1994).
        self.assertEqual(
            normal_case_caption("WASSERMAN'S INC. v. MIDDLETOWN"),
            "Wasserman's Inc. v. Middletown",
        )
        self.assertEqual(
            normal_case_caption("JACKSON WOMEN'S HEALTH ORGANIZATION"),
            "Jackson Women's Health Organization",
        )
        self.assertEqual(normal_case_caption("McDONALD'S"), "McDonald's")
        # An already-stored artifact is repaired at abbreviation time (the
        # party-leading "The" drops under rule 10.2.1(d) as before).
        self.assertEqual(
            abbreviate_case_name("Inglis v. The Sailor'S Snug Harbour"),
            "Inglis v. Sailor's Snug Harbour",
        )

    def test_single_letter_initials_keep_their_capitals(self):
        # R.A.V. v. City of St. Paul, 505 U.S. 377 (1992): the spaced
        # initials "R. A. V." collide with the small words "a" and "v".  (The
        # caption's trailing ", Minnesota" goes under rule 10.2.1(f).)
        self.assertEqual(
            abbreviate_case_name(normal_case_caption(
                "R. A. V., PETITIONER v. CITY OF ST. PAUL, MINNESOTA")),
            "R.A.V. v. City of St. Paul",
        )
        self.assertEqual(
            normal_case_caption("SAMUEL A. WORCESTER v. GEORGIA"),
            "Samuel A. Worcester v. Georgia",
        )
        # A lone "V." stays the separator when no initial precedes it.
        self.assertEqual(
            normal_case_caption("SMITH V. JONES"), "Smith v. Jones")

    def test_mixed_case_small_words_are_lowercased(self):
        # Partially mixed-case captions bypass all-caps normalization, so
        # "Of"/"OF" survive into the name ("District Of Columbia").
        self.assertEqual(
            abbreviate_case_name("District Of Columbia v. Heller"),
            "District of Columbia v. Heller",
        )
        self.assertEqual(
            abbreviate_case_name(
                "Sec'y OF State of Md. v. Joseph H. Munson Co."),
            "Sec'y of State of Md. v. Joseph H. Munson Co.",
        )
        # An abbreviation that spells a small word is not one: "Or." is
        # Oregon.
        self.assertEqual(
            abbreviate_case_name(
                "Employment Division, Department of Human Resources of "
                "Oregon v. Smith"),
            "Emp. Div., Dep't of Hum. Res. of Or. v. Smith",
        )
        # Small words inside an all-caps run carry no casing signal and
        # keep their caps (T6 word abbreviation applies as before).
        self.assertEqual(
            abbreviate_case_name(
                "CITIZENS FOR A BETTER ENVIRONMENT v. Anne Gorsuch"),
            "CITIZENS FOR A BETTER Env't v. Gorsuch",
        )

    def test_deslandes_caption_keeps_mcdonalds(self):
        self.assertEqual(
            abbreviate_case_name("Leinani Deslandes v. McDonald's USA LLC"),
            "Deslandes v. McDonald's USA LLC",
        )

    def test_titled_person_reduces_to_surname(self):
        # Pecos River Talc LLC v. Emory (E.D. Va. 2026): the honorific drops
        # and the surname survives an unrecognized middle name.
        self.assertEqual(
            abbreviate_case_name(
                "Pecos River Talc LLC v. Dr. Theresa Swain Emory"),
            "Pecos River Talc LLC v. Emory",
        )
        self.assertEqual(
            abbreviate_case_name("Smith v. Sgt. William Brown, Jr."),
            "Smith v. Brown",
        )

    def test_middle_initial_marks_a_natural_person(self):
        # Rule 10.2.1(g): organizations never reduce a middle word to a
        # single letter, so the initial licenses the surname reduction
        # even for a given name no list covers.
        self.assertEqual(
            abbreviate_case_name("Okello T. Chatrie v. United States"),
            "Chatrie v. United States",
        )
        self.assertEqual(
            abbreviate_case_name("Dred Scott v. John F.A. Sandford"),
            "Scott v. Sandford",
        )
        self.assertEqual(
            abbreviate_case_name("Moore v. Mahendra J. Shah"),
            "Moore v. Shah",
        )
        # …but a firm named for a person keeps its full name.
        self.assertEqual(
            abbreviate_case_name("Susan B. Anthony List v. Driehaus"),
            "Susan B. Anthony List v. Driehaus",
        )
        # (Its initials close up, as adjacent single capitals do: rule
        # 6.1(a).)
        self.assertEqual(
            abbreviate_case_name("A. H. Robins Co. v. Piccinin"),
            "A.H. Robins Co. v. Piccinin",
        )

    def test_generational_suffix_marks_a_natural_person(self):
        self.assertEqual(
            abbreviate_case_name("Valentino Shine, Sr. v. United States"),
            "Shine v. United States",
        )

    def test_title_never_truncates_a_brand_name(self):
        for name in ("Dr Pepper Bottling Co. v. Smith",
                     "Mrs. Fields Cookies v. Smith",
                     "Miss Universe L.P. v. Smith"):
            self.assertEqual(abbreviate_case_name(name), name)

    def test_mid_name_municipal_unit_is_omitted(self):
        # Doremus v. Bd. of Educ., 342 U.S. 429 (1952): rule 10.2.1(f) omits
        # the phrase of location "of the Borough of Hawthorne" whole, as it
        # does "of the Township of Ewing" in Everson v. Bd. of Educ.
        self.assertEqual(
            abbreviate_case_name(normal_case_caption(
                "DOREMUS ET AL. v. BOARD OF EDUCATION OF THE BOROUGH OF "
                "HAWTHORNE ET AL.")),
            "Doremus v. Bd. of Educ.",
        )
        # Where that would leave a single word the place stays, and only the
        # "city of" expression drops — the Bluebook's own example.
        self.assertEqual(
            abbreviate_case_name("Mayor of the City of New York v. Clark"),
            "Mayor of N.Y. v. Clark",
        )
        # A party that begins with the expression keeps it.
        self.assertEqual(
            abbreviate_case_name("City of New York v. Doe"),
            "City of New York v. Doe",
        )

    def test_ex_parte_caption_with_related_case_note(self):
        # Ex parte Murphy, 596 So. 2d 45 (Ala. 1992): the "(Re Murphy v.
        # State)" cross-reference to the underlying case drops, and the
        # petitioner reduces to the surname.
        self.assertEqual(
            abbreviate_case_name(normal_case_caption(
                "Ex parte Anthony P. MURPHY. "
                "(Re Anthony Paul Murphy v. State).")),
            "Ex parte Murphy",
        )

    def test_caption_role_designations_are_stripped(self):
        self.assertEqual(
            abbreviate_case_name(
                "Pecos River Talc LLC, Plaintiff, v. "
                "Dr. Theresa Swain Emory, et al., Defendants."),
            "Pecos River Talc LLC v. Emory",
        )
        self.assertEqual(
            abbreviate_case_name(
                "Standard Oil Co., Defendant-Appellant v. United States"),
            "Standard Oil Co. v. United States",
        )


class IndigoBookNameTests(unittest.TestCase):
    """What the Indigo Book's R11 and its tables T11 and T12 ask of a name."""

    def cited(self, names):
        for raw, cited in names.items():
            with self.subTest(raw):
                self.assertEqual(abbreviate_case_name(raw), cited)
                self.assertEqual(abbreviate_case_name(cited), cited)

    def test_words_of_table_t11(self):
        self.cited({
            "Judicial Watch, Inc. v. FBI": "Jud. Watch, Inc. v. FBI",
            "Circuit City Stores, Inc. v. Adams":
                "Cir. City Stores, Inc. v. Adams",
            "Second Amendment Foundation v. Roe":
                "Second Amend. Found. v. Roe",
            "Roe v. Supreme Court of Virginia": "Roe v. Sup. Ct. of Va.",
            "Rumsfeld v. Forum for Academic & Institutional Rights, Inc.":
                "Rumsfeld v. F. for Acad. & Institutional Rts., Inc.",
            "Roe v. Southern Poverty Law Center":
                "Roe v. S. Poverty L. Ctr.",
            "Newman v. Howard University School of Law":
                "Newman v. Howard Univ. Sch. of L.",
        })

    def test_the_same_words_as_names(self):
        self.cited({
            "Law v. Siegel": "Law v. Siegel",
            "Roe v. Law Offices of John Smith, P.C.":
                "Roe v. Law Offs. of John Smith, P.C.",
            "Estate of Law v. Roe": "Est. of Law v. Roe",
            "Deamonte Law v. United States": "Deamonte Law v. United States",
            "Nancy Record v. Roe": "Record v. Roe",
            "Old Person v. Brown": "Old Person v. Brown",
            "Cannady v. Person County Board of Education":
                "Cannady v. Person Cnty. Bd. of Educ.",
            "Brown v. Forum Insurance Co.": "Brown v. Forum Ins. Co.",
            "Middle East Forum v. Roe": "Middle E. Forum v. Roe",
        })

    def test_possessives(self):
        self.cited({
            "Roe v. Teachers' Retirement System":
                "Roe v. Tchrs.' Ret. Sys.",
            "Roe v. Employer\u2019s Mutual Insurance Co.":
                "Roe v. Emp.'s Mut. Ins. Co.",
            "Roe v. West's Cafe": "Roe v. West's Cafe",
            "Roe v. Children's Hospital": "Roe v. Child.'s Hosp.",
        })

    def test_places_of_table_t12(self):
        self.cited({
            "Roe v. New York City Department of Education":
                "Roe v. N.Y.C. Dep't of Educ.",
            "Roe v. New York City": "Roe v. New York City",
            "Smith v. University of the Virgin Islands":
                "Smith v. Univ. of V.I.",
            "Virgin Islands v. Smith": "Virgin Islands v. Smith",
            "Commonwealth of the Northern Mariana Islands v. Roe":
                "Northern Mariana Islands v. Roe",
            "Roe v. Royal Bank of Canada": "Roe v. Royal Bank of Can.",
            "Roe v. Consulate General of Mexico":
                "Roe v. Consulate Gen. of Mex.",
            "Republic of Argentina v. Weltover, Inc.":
                "Republic of Argentina v. Weltover, Inc.",
            "Succession of Israel": "Succession of Israel",
            "Lustig v. Beth Israel Hospital": "Lustig v. Beth Israel Hosp.",
            "Air France v. Saks": "Air France v. Saks",
        })

    def test_names_kept_whole(self):
        self.cited({
            "Davey v. The Mary Frost": "Davey v. The Mary Frost",
            "Roe v. The John Smith Co.": "Roe v. John Smith Co.",
            "Barking Hound Village, LLC v. Monyak":
                "Barking Hound Vill., LLC v. Monyak",
            "Industrial Union Department, AFL-CIO v. American Petroleum "
            "Institute (The Benzene Case)":
                "Indus. Union Dep't, AFL-CIO v. Am. Petroleum Inst. "
                "(The Benzene Case)",
        })


class GeographicTermTests(unittest.TestCase):
    """Rule 10.2.1(f): "Omit all prepositional phrases of location not
    following 'City,' or like expressions, unless the omission would leave
    only one word in the name of a party or the location is part of a
    business name."""

    def assertNames(self, cases):
        for raw, want in cases:
            with self.subTest(raw=raw):
                got = abbreviate_case_name(raw)
                self.assertEqual(got, want)
                # Safe to call twice.
                self.assertEqual(abbreviate_case_name(got), got)

    def test_a_phrase_of_location_is_omitted(self):
        self.assertNames([
            ("Brown v. Board of Education of Topeka", "Brown v. Bd. of Educ."),
            # The rule's own example.
            ("Surrick v. Board of Wardens of the Port of Philadelphia",
             "Surrick v. Bd. of Wardens"),
            ("Planned Parenthood of Southeastern Pennsylvania v. Casey",
             "Planned Parenthood v. Casey"),
            ("Florence v. Board of Chosen Freeholders of Burlington",
             "Florence v. Bd. of Chosen Freeholders"),
        ])

    def test_a_city_or_township_phrase_goes_whole(self):
        # The place follows "City", but the phrase itself follows the
        # party's own name — so it is omitted, "City of" and all.
        self.assertNames([
            ("Everson v. Board of Education of the Township of Ewing",
             "Everson v. Bd. of Educ."),
            ("Monell v. Department of Social Services of the City of "
             "New York", "Monell v. Dep't of Soc. Servs."),
            ("Walz v. Tax Commission of the City of New York",
             "Walz v. Tax Comm'n"),
        ])

    def test_the_full_supreme_court_caption_reads_the_same(self):
        self.assertEqual(
            abbreviate_case_name(normal_case_caption(
                "OLIVER BROWN, ET AL. v. BOARD OF EDUCATION OF TOPEKA, "
                "SHAWNEE COUNTY, KANSAS, ET AL.")),
            "Brown v. Bd. of Educ.",
        )

    def test_only_the_place_goes_where_the_name_goes_on(self):
        # The school district is the board's own name, not a place.
        self.assertNames([
            ("Board of Education of Independent School District No. 92 of "
             "Pottawatomie County v. Earls",
             "Bd. of Educ. of Indep. Sch. Dist. No. 92 v. Earls"),
            ("Board of Education of Westside Community Schools v. Mergens",
             "Bd. of Educ. of Westside Cmty. Schs. v. Mergens"),
            ("Board of Regents of State Colleges v. Roth",
             "Bd. of Regents of State Colls. v. Roth"),
        ])

    def test_a_trailing_designation_after_a_comma_goes(self):
        self.assertNames([
            ("Bostock v. Clayton County, Georgia",
             "Bostock v. Clayton County"),
            ("Kelo v. City of New London, Connecticut",
             "Kelo v. City of New London"),
            ("Town of Castle Rock, Colorado v. Gonzales",
             "Town of Castle Rock v. Gonzales"),
            ("Haycraft v. Board of Education of Jefferson County, Kentucky",
             "Haycraft v. Bd. of Educ."),
            # A court's own place stays; the county after it does not.
            ("Bristol-Myers Squibb Co. v. Superior Court of California, "
             "San Francisco County",
             "Bristol-Myers Squibb Co. v. Superior Ct. of Cal."),
        ])

    def test_a_name_left_one_word_long_keeps_its_place(self):
        self.assertNames([
            ("Shapiro v. Bank of Harrisburg", "Shapiro v. Bank of Harrisburg"),
            # Widely recognized initials count as one word, and are then what
            # the party is called.
            ("McCreary County, Kentucky v. American Civil Liberties Union "
             "of Kentucky", "McCreary County v. ACLU of Ky."),
        ])

    def test_a_business_keeps_its_place(self):
        self.assertNames([
            ("Standard Oil Co. of New Jersey v. United States",
             "Standard Oil Co. of N.J. v. United States"),
            ("Riley v. National Federation of the Blind of North Carolina, "
             "Inc.", "Riley v. Nat'l Fed'n of the Blind of N.C., Inc."),
            ("Hackner v. Federal Reserve Bank of New York",
             "Hackner v. Fed. Rsrv. Bank of N.Y."),
        ])

    def test_a_place_that_names_an_office_or_institution_stays(self):
        self.assertNames([
            ("Attorney General of New York v. Soto-Lopez",
             "Att'y Gen. of N.Y. v. Soto-Lopez"),
            ("Personnel Administrator of Massachusetts v. Feeney",
             "Pers. Adm'r of Mass. v. Feeney"),
            ("Secretary of State of Maryland v. Joseph H. Munson Co.",
             "Sec'y of State of Md. v. Joseph H. Munson Co."),
            ("Regents of the University of California v. Bakke",
             "Regents of the Univ. of Cal. v. Bakke"),
            ("School District of Abington Township v. Schempp",
             "Sch. Dist. of Abington Twp. v. Schempp"),
            ("Roman Catholic Archdiocese of San Juan v. Acevedo Feliciano",
             "Roman Cath. Archdiocese of San Juan v. Acevedo Feliciano"),
        ])

    def test_a_national_designation_stays(self):
        self.assertNames([
            ("Boy Scouts of America v. Dale", "Boy Scouts of Am. v. Dale"),
            ("Communist Party of the United States v. Subversive Activities "
             "Control Board",
             "Communist Party of the U.S. v. Subversive Activities Control "
             "Bd."),
        ])

    def test_an_already_abbreviated_name_reads_the_same(self):
        self.assertNames([
            ("Planned Parenthood of Se. Pa. v. Casey",
             "Planned Parenthood v. Casey"),
            ("Atl. Refin. Co. v. Pub. Serv. Comm'n of N.Y.",
             "Atl. Refin. Co. v. Pub. Serv. Comm'n"),
            # The county that is the whole party is named in full again.
            ("Soldal v. Cook Cnty., Ill.", "Soldal v. Cook County"),
        ])

    def test_a_tribe_keeps_the_place_it_is_named_for(self):
        self.assertNames([
            ("Seminole Tribe of Florida v. Florida",
             "Seminole Tribe of Fla. v. Florida"),
            ("Kiowa Tribe of Oklahoma v. Manufacturing Technologies, Inc.",
             "Kiowa Tribe of Okla. v. Mfg. Techs., Inc."),
        ])


class CityNameTests(unittest.TestCase):
    """Table T10's cities abbreviate inside a longer party name, and stay
    whole when the city is the entire party (rule 10.2.2)."""

    def assertNames(self, cases):
        for raw, want in cases:
            with self.subTest(raw=raw):
                got = abbreviate_case_name(raw)
                self.assertEqual(got, want)
                self.assertEqual(abbreviate_case_name(got), got)

    def test_a_city_inside_a_longer_name_is_abbreviated(self):
        self.assertNames([
            ("Cannon v. University of Chicago", "Cannon v. Univ. of Chi."),
            ("Chicago Teachers Union v. Hudson",
             "Chi. Tchrs. Union v. Hudson"),
            ("San Francisco Arts & Athletics, Inc. v. United States Olympic "
             "Committee",
             "S.F. Arts & Athletics, Inc. v. U.S. Olympic Comm."),
            ("Baltimore & Ohio Railroad Co. v. United States",
             "Balt. & Ohio R.R. Co. v. United States"),
            ("Miami Herald Publishing Co. v. Tornillo",
             "Mia. Herald Publ'g Co. v. Tornillo"),
            ("United States v. Philadelphia National Bank",
             "United States v. Phila. Nat'l Bank"),
            ("Board of Trade of the City of Chicago v. United States",
             "Bd. of Trade of Chi. v. United States"),
            ("City of Los Angeles, Department of Water & Power v. Manhart",
             "City of L.A., Dep't of Water & Power v. Manhart"),
        ])

    def test_a_city_that_is_the_whole_party_stays_whole(self):
        self.assertNames([
            ("Dallas v. Stanglin", "Dallas v. Stanglin"),
            ("Terminiello v. Chicago", "Terminiello v. Chicago"),
            ("Los Angeles v. Lyons", "Los Angeles v. Lyons"),
            ("McDonald v. City of Chicago", "McDonald v. City of Chicago"),
            ("Lockyer v. City and County of San Francisco",
             "Lockyer v. City & County of San Francisco"),
        ])

    def test_a_person_or_a_people_named_like_a_city_is_left_alone(self):
        self.assertNames([
            # A surname, as the whole party or after a given name.
            ("Houston v. Lack", "Houston v. Lack"),
            ("Sam Houston State University v. Doe",
             "Sam Houston State Univ. v. Doe"),
            ("Miami Tribe of Oklahoma v. United States",
             "Miami Tribe of Okla. v. United States"),
        ])


class OfficeTitleTests(unittest.TestCase):
    """An office or capacity after a party's name describes the party and is
    omitted (rules 10.2.1(e), (g)), even where the caption gives the person's
    surname alone."""

    def assertNames(self, cases):
        for raw, want in cases:
            with self.subTest(raw=raw):
                self.assertEqual(abbreviate_case_name(raw), want)

    def test_an_office_after_a_lone_surname_goes(self):
        self.assertNames([
            ("Bowers, Attorney General of Georgia v. Hardwick",
             "Bowers v. Hardwick"),
            ("Roe v. Wade, District Attorney of Dallas County", "Roe v. Wade"),
            ("Printz, Sheriff/Coroner, Ravalli County, Montana v. United "
             "States", "Printz v. United States"),
            ("Alexander, Director, Alabama Department of Public Safety v. "
             "Sandoval, Individually and on Behalf of All Others Similarly "
             "Situated", "Alexander v. Sandoval"),
            ("Gideon v. Wainwright, Corrections Director",
             "Gideon v. Wainwright"),
            ("Indiana ex rel. Anderson v. Brand, Trustee",
             "Indiana ex rel. Anderson v. Brand"),
        ])

    def test_the_office_vouches_for_an_unfamiliar_middle_name(self):
        self.assertEqual(
            abbreviate_case_name(
                "Whole Woman's Health v. Austin Reeve Jackson, Judge, "
                "District Court of Texas"),
            "Whole Woman's Health v. Jackson",
        )

    def test_a_capacity_goes_the_same_way(self):
        self.assertNames([
            ("Blunt v. Spears, by Next Friend", "Blunt v. Spears"),
            ("United States v. Edith Schlain Windsor, in her capacity as "
             "Executor of the Estate of Thea Clara Spyer",
             "United States v. Windsor"),
            ("Shadi Dabit, on behalf of himself and all others similarly "
             "situated v. Merrill Lynch, Pierce, Fenner & Smith, Inc.",
             "Dabit v. Merrill Lynch, Pierce, Fenner & Smith, Inc."),
        ])

    def test_a_relator_named_with_an_office(self):
        self.assertEqual(
            abbreviate_case_name(
                "Northern Pacific Railway Co. v. North Dakota on Rel. of "
                "McCue, Attorney General"),
            "N. Pac. Ry. Co. v. North Dakota ex rel. McCue",
        )

    def test_a_firm_s_designator_is_not_an_office(self):
        self.assertNames([
            ("Sara Lee, Inc. v. Kraft Foods", "Sara Lee, Inc. v. Kraft Foods"),
            ("Reno, Attorney General v. American Civil Liberties Union",
             "Reno v. ACLU"),
        ])


class StoredCaptionTests(unittest.TestCase):
    """A name that reaches the abbreviator without passing a caption reader —
    a saved record, a CourtListener caseName — cites the same as one that
    did: its companion cases go, and a geographic party is named in full."""

    def assertNames(self, cases):
        for raw, want in cases:
            with self.subTest(raw=raw):
                got = abbreviate_case_name(raw)
                self.assertEqual(got, want)
                self.assertEqual(abbreviate_case_name(got), got)

    def test_bostock(self):
        self.assertNames([
            ("Bostock v. Clayton County, Georgia. Altitude Express, Inc., et "
             "al., Petitioners v. Zarda", "Bostock v. Clayton County"),
            # As saved, already abbreviated: "Cnty." is no surname.
            ("Bostock v. Clayton Cnty., Georgia. Altitude Express, Inc., et "
             "al., Petitioners v. Melissa Zarda", "Bostock v. Clayton County"),
            ("Shelby Cnty. v. Holder", "Shelby County v. Holder"),
        ])

    def test_companion_cases_go(self):
        self.assertNames([
            ("Perez v. Mortg. Bankers Ass'n et al. Jerome Nickols, et al., "
             "Petitioners v. Mortg. Bankers Association",
             "Perez v. Mortg. Bankers Ass'n"),
            ("Olmstead v. U.S.. Green Et Al. v. Same. McInnis v. Same",
             "Olmstead v. United States"),
            ("Mugler v. Kansas. Same v. Same. Kan. v. Ziebold",
             "Mugler v. Kansas"),
            ("Riley v. California. United States, Petitioner, v. Brima Wurie",
             "Riley v. California"),
            ("In re Nexium Antitrust Litigation. AstraZeneca AB v. United "
             "Food & Commercial Workers Unions",
             "In re Nexium Antitrust Litig."),
            # A dispute inside a bankruptcy is no companion of it: the
            # parties' names come first, the bankruptcy's after them (rule
            # 10.2.1(a)).
            ("In re Rhodium Encore LLC, Debtors. 345 Partners SPV2 LLC, "
             "Plaintiffs, v. Nichols",
             "345 Partners SPV2 LLC v. Nichols (In re Rhodium Encore LLC)"),
            ("In re MCP No. 165, Emergency Temporary Standard, 86 Fed. Reg. "
             "61402. Massachusetts Building Trades Council v. OSHA",
             "In re MCP No. 165, Emergency Temp. Standard, 86 Fed. Reg. "
             "61402"),
        ])

    def test_no_cut_after_an_initial_or_inside_a_parenthesis(self):
        for caption in (
                "Van Kingsley Sullivan & Ronald C. Unterberger v. Kappa",
                "In re Adoption of T.R.M., An Indian Child. & J.Q., (Nat. "
                "Mother) v. D.R.L."):
            with self.subTest(caption=caption):
                self.assertEqual(cut_companion_cases(caption), caption)

    def test_a_municipal_party_named_first_is_the_party(self):
        self.assertNames([
            ("Lyons v. City of Los Angeles, Doe Crupi, Doe Hills",
             "Lyons v. City of Los Angeles"),
            ("Patel v. City of Los Angeles, a Municipal Corporation",
             "Patel v. City of Los Angeles"),
            ("Knick v. Twp. of Scott, Pennsylvania",
             "Knick v. Township of Scott"),
            ("Sadowsky v. City of N.Y.", "Sadowsky v. City of New York"),
            # Two parties joined, not one county.
            ("Purdue Pharma L.P. v. Kentucky & Pike County",
             "Purdue Pharma L.P. v. Kentucky"),
        ])


class PartyListTests(unittest.TestCase):
    """Only the first party on each side is cited (rule 10.2.1(a)), however
    the caption lists the rest."""

    def assertNames(self, cases):
        for raw, want in cases:
            with self.subTest(raw=raw):
                got = abbreviate_case_name(raw)
                self.assertEqual(got, want)
                self.assertEqual(abbreviate_case_name(got), got)

    def test_semicolons_separate_parties(self):
        self.assertNames([
            ("Jason Wolford; Alison Wolford; Atom Kasprzycki; Haw. Firearms "
             "Coal. v. Lopez", "Wolford v. Lopez"),
            ("Tex.; State of La., Plaintiffs-Appellees, v. U.S.; Alejandro "
             "Mayorkas, Sec'y, U.S. Dep't of Homeland Sec.",
             "Texas v. United States"),
            ("Fasano v. Fed. Rsrv. Bank of N.Y.; Ron Henry; Cynthia Ramos",
             "Fasano v. Fed. Rsrv. Bank of N.Y."),
        ])

    def test_an_in_re_matter_title_is_no_party_list(self):
        name = ("In re MCP No. 165, Occupational Safety & Health Admin., "
                "Interim Final Rule: Covid-19 Vaccination & Testing; "
                "Emergency Temp. Standard")
        self.assertIn("; Emergency Temp. Standard", abbreviate_case_name(name))

    def test_a_role_designation_closes_the_first_party(self):
        self.assertNames([
            ("Ethel Louise Hill, Plaintiff-Appellant, v. Lockheed Martin "
             "Logistics Mgmt., Inc., Defendant-Appellee, Equal Emp. "
             "Opportunity Comm'n, Amicus Supporting Appellant.",
             "Hill v. Lockheed Martin Logistics Mgmt., Inc."),
            ("Raymond Interior Sys., Inc., Petitioner, v. Nat'l Lab. Rels. "
             "Bd., Respondent. S. Cal. Painters & Allied Trades Dist. "
             "Council No. 36, Intervenor.",
             "Raymond Interior Sys., Inc. v. NLRB"),
            ("Frigaliment Importing Co. Plaintiff v. B.N.S. Int'l Sales "
             "Corp.", "Frigaliment Importing Co. v. B.N.S. Int'l Sales Corp."),
            ("Pa., Complainant v. Wheeling & Belmont Bridge Co.",
             "Pennsylvania v. Wheeling & Belmont Bridge Co."),
        ])

    def test_a_firms_designator_closes_its_name(self):
        self.assertNames([
            ("Suburban Restoration Co. Plaintiff-Appellant v. Acmat Corp., "
             "Laborers' Int'l Union of N. Am., Loc. 665",
             "Suburban Restoration Co. v. Acmat Corp."),
            ("Leinani Deslandes & Stephanie Turner v. McDonald's USA, LLC, & "
             "McDonald's Corp.", "Deslandes v. McDonald's USA, LLC"),
            ("Fisher v. Swift Transp. Co. & J & D Truck Repair",
             "Fisher v. Swift Transp. Co."),
            # …but not before another designator.
            ("Bear Stearns & Co., Inc. v. Smith",
             "Bear Stearns & Co. v. Smith"),
        ])

    def test_so_does_the_designator_as_a_caption_spells_it_out(self):
        # United States v. Republic Steel Corp., 155 F. Supp. 442 (N.D. Ill.
        # 1957): three defendants, named before anything is abbreviated.
        self.assertNames([
            ("United States of America v. Republic Steel Corporation, "
             "International Harvester Company, and Interlake Iron Co",
             "United States v. Republic Steel Corp."),
            ("Doe v. Foo Corporation, Bar Company",
             "Doe v. Foo Corp."),
            # A firm named with commas is one party, and a designator after
            # another is still the same firm's.
            ("Doe v. Merrill Lynch, Pierce, Fenner & Smith, Incorporated",
             "Doe v. Merrill Lynch, Pierce, Fenner & Smith, Inc."),
            ("Doe v. Kidder, Peabody & Company", "Doe v. Kidder, Peabody & Co."),
            ("Doe v. A.B. Dick Company, Inc.", "Doe v. A.B. Dick Co."),
        ])
        # And a name is the same read once or twice.
        name = abbreviate_case_name(
            "United States of America v. Republic Steel Corporation, "
            "International Harvester Company")
        self.assertEqual(abbreviate_case_name(name), name)

    def test_a_person_after_a_comma_is_another_party(self):
        self.assertNames([
            ("Lynch v. N.J. Educ. Ass'n, Betty Kraemer, Karen Joseph",
             "Lynch v. N.J. Educ. Ass'n"),
            ("North Carolina v. Robert Lee Neal, & Eugene Davis",
             "North Carolina v. Neal"),
        ])

    def test_descriptions_and_representatives_go(self):
        # Rule 10.2.1(e).
        self.assertNames([
            ("Apple Computer, Inc., a California Corporation v. Microsoft "
             "Corporation, a Delaware Corporation",
             "Apple Comput., Inc. v. Microsoft Corp."),
            ("Action Apartment Ass'n a Cal. Corp. v. Santa Monica Rent "
             "Control Bd.", "Action Apartment Ass'n v. Santa Monica Rent "
             "Control Bd."),
            ("Louisiana, by & through its Att'y Gen., Jeff Landry v. Biden",
             "Louisiana v. Biden"),
            # …but one acting as the party's next friend is its relator
            # (rule 10.2.1(b)).
            ("A.N., a Minor, by & Through Her Next Friend, J.N. v. Jackson "
             "R-II Sch. Dist.", "A.N. ex rel. J.N. v. Jackson R-II Sch. Dist."),
            ("John P. Van Ness & Marcia His Wife v. Pacard",
             "Van Ness v. Pacard"),
            ("John Auvil et ux; et al. v. CBS 60 Minutes; et al.",
             "Auvil v. CBS 60 Minutes"),
            ("Slack Techs., LLC, fka Slack Techs., Inc. v. Pirani",
             "Slack Techs., LLC v. Pirani"),
        ])

    def test_a_cut_never_leaves_a_parenthesis_open(self):
        self.assertNames([
            ("Lanter Courier v. Indus. Comm'n, et al. (Kay Whitis, "
             "Appellee)", "Lanter Courier v. Indus. Comm'n"),
        ])

    def test_a_lowered_middle_initial_is_no_separator(self):
        # Lorenzo v. SEC, 587 U.S. 71 (2019): Francis V. Lorenzo.
        self.assertNames([
            ("Francis v. Lorenzo, Petitioner v. Securities and Exchange "
             "Commission", "Lorenzo v. SEC"),
        ])
        # A caption that lost its "ex dem." is left whole rather than cut
        # to another case's name.
        self.assertIn("Lamphire", abbreviate_case_name(
            "Jackson v. Hart, Plaintiff in Error v. Elias Lamphire, "
            "Defendant in Error"))


class AcronymCaseTests(unittest.TestCase):
    """Acronyms keep their capitals through a caption set in capitals, and
    get them back from a title-casing pass that took them away."""

    def test_a_caption_in_capitals_keeps_its_acronyms(self):
        for raw, want in (
                ("RENO v. ACLU", "Reno v. ACLU"),
                ("NATIONAL BROADCASTING CO. v. SBC WARBURG, INC.",
                 "National Broadcasting Co. v. SBC Warburg, Inc."),
                ("UNITED FEDERATION OF TEACHERS, AFT NYSUT, AFL-CIO",
                 "United Federation of Teachers, AFT NYSUT, AFL-CIO"),
                ("FASANO v. FED. RSRV. BANK OF N.Y.; RON HENRY",
                 "Fasano v. Fed. Rsrv. Bank of N.Y.; Ron Henry"),
                ("JACKSON R-II SCH. DIST.", "Jackson R-II Sch. Dist."),
                # An abbreviation, not an agency: its period says so.
                ("ALLSTATE INS. CO. v. HAGUE", "Allstate Ins. Co. v. Hague"),
                ("ST PAUL FIRE & MARINE", "St Paul Fire & Marine")):
            with self.subTest(raw=raw):
                self.assertEqual(normal_case_caption(raw), want)

    def test_a_title_cased_acronym_is_restored(self):
        for raw, want in (
                ("Reno v. Aclu", "Reno v. ACLU"),
                ("Nifla v. Becerra", "NIFLA v. Becerra"),
                ("Deslandes v. McDonald's Usa, LLC",
                 "Deslandes v. McDonald's USA, LLC"),
                ("Oil, Chem. & Atomic Workers Int'l Union, Afl-cio v. Delta "
                 "Refin. Co.",
                 "Oil, Chem. & Atomic Workers Int'l Union, AFL-CIO v. Delta "
                 "Refin. Co."),
                ("Fairfax v. Cbs Corp.", "Fairfax v. CBS Corp."),
                ("Ins v. Chadha", "INS v. Chadha"),
                ("A&m Records, Inc. v. Napster, Inc.",
                 "A&M Recs., Inc. v. Napster, Inc."),
                ("Whittle v. U.s.", "Whittle v. United States"),
                ("Ware v. La. Dep't of Corr.", "Ware v. La. Dep't of Corr."),
                ("T.m. v. Univ. of Md. Med. Sys. Corp.",
                 "T.M. v. Univ. of Md. Med. Sys. Corp."),
                ("Home Depot U. S. A., Inc. v. Jackson",
                 "Home Depot U.S.A., Inc. v. Jackson"),
                # A firm's legal form after the initials is no abbreviation
                # they belong to (467 U.S. 837)…
                ("Chevron U. S. A. Inc. v. Natural Resources Defense "
                 "Council, Inc.",
                 "Chevron U.S.A. Inc. v. Nat. Res. Def. Council, Inc."),
                # …as the steamship North America's "Am." may be.
                ("City of Erie v. S. S. N. Am.", "City of Erie v. S. S. N. Am."),
                ("Lohan v. Take-two Interactive Software, Inc.",
                 "Lohan v. Take-Two Interactive Software, Inc."),
                # A word stays a word.
                ("Toys R Us, Inc. v. Smith", "Toys R Us, Inc. v. Smith"),
                ("Ng v. Sessions", "Ng v. Sessions")):
            with self.subTest(raw=raw):
                got = abbreviate_case_name(raw)
                self.assertEqual(got, want)
                self.assertEqual(abbreviate_case_name(got), got)

    def test_prose_never_capitalizes_a_table_abbreviation(self):
        # The prose's "LA" (a postal code) is no reading of "La.".
        self.assertEqual(
            refine_caption_case(
                "Ware v. La. Dep't of Corr.",
                "Ware sued in Baton Rouge, LA. The LA office responded. "
                "LA law applies."),
            "Ware v. La. Dep't of Corr.",
        )

    def test_a_surname_set_in_capitals_is_typography(self):
        self.assertEqual(
            refine_caption_case(
                "David King v. Burwell",
                "David KING; Douglas HURST, Plaintiffs-Appellants. The "
                "petitioners are David KING and others. KING argues."),
            "David King v. Burwell",
        )
        # A word the prose writes in lowercase is a word.
        self.assertEqual(
            refine_caption_case(
                "Mellberg LLC v. Jovan Will",
                "Jovan WILL, et al., Defendants. WILL moved to dismiss, "
                "and the court will grant it. It will also rule."),
            "Mellberg LLC v. Jovan Will",
        )

    def test_small_words_follow_the_prose(self):
        # A sentence's opening "The", or a heading's "OF THE", is no reading
        # of the caption's "of the"…
        self.assertEqual(
            refine_caption_case(
                "Church of the Lukumi Babalu Aye, Inc. v. City of Hialeah",
                "CHURCH OF THE LUKUMI BABALU AYE, INC. v. CITY OF HIALEAH. "
                "The Lukumi Babalu Aye church leased land. Petitioner is the "
                "Church of the Lukumi Babalu Aye, and the Lukumi faithful "
                "gathered."),
            "Church of the Lukumi Babalu Aye, Inc. v. City of Hialeah")
        # …but the prose's "Di Re" still fixes a title-casing slip.
        self.assertEqual(
            refine_caption_case(
                "United States v. Di re",
                "Di Re was a passenger. The officers searched Di Re."),
            "United States v. Di Re")

    def test_an_acronym_the_opinion_defines(self):
        body = ("Petitioners are the National Institute of Family and Life "
                "Advocates (NIFLA) and two clinics. NIFLA argues the Act "
                "compels speech. NIFLA is right.")
        self.assertEqual(
            refine_caption_case("Nifla v. Becerra", body), "NIFLA v. Becerra")

    def test_a_short_one_the_prose_names_in_a_parenthesis(self):
        # Trump v. CASA, Inc., 145 S. Ct. 2540 (2025): CASA appears twice,
        # each time labelling the party's papers — too few for capitals set
        # bare in the prose, and "Casa" is a surname in the Census files.
        body = ("See Opposition to Application in No. 24A884 (CASA), pp. "
                "30-31; see also Brief for Professor Mila Sohoni as Amica "
                "Curiae 6-8.\nSee Opposition to Application in No. 24A884 "
                "(CASA), at 22-25; Opposition to Application in No. 24A885 "
                "(Washington), pp. 28-32.")
        self.assertEqual(refine_caption_case("Trump v. Casa, Inc.", body),
                         "Trump v. CASA, Inc.")
        # The prose writing it in ordinary case as well settles it the
        # other way.
        self.assertEqual(
            refine_caption_case("Trump v. Casa, Inc.",
                                body + "\nThen Casa sued."),
            "Trump v. Casa, Inc.")

    def test_a_long_acronym_the_prose_writes_in_capitals(self):
        # CBOCS West, Inc. v. Humphries, 553 U.S. 442 (2008): the opinion
        # never defines "(CBOCS)", but writes it in capitals in its
        # sentences throughout — which a five-letter word set in capitals
        # by a heading or a running head never is.
        body = ("442 OCTOBER TERM, 2007\nSyllabus\nCBOCS WEST, INC. v. "
                "HUMPHRIES\nClaiming that petitioner CBOCS West, Inc., "
                "dismissed him because he is black, respondent Humphries "
                "filed suit charging that CBOCS’ actions violated Title "
                "VII.\n444 CBOCS WEST, INC. v. HUMPHRIES\nThe Court of "
                "Appeals rejected CBOCS’ argument that § 1981 did not "
                "encompass a claim of retaliation.")
        name = refine_caption_case(
            normal_case_caption("CBOCS WEST, INC. v. HUMPHRIES"), body)
        self.assertEqual(name, "CBOCS West, Inc. v. Humphries")
        self.assertEqual(abbreviate_case_name(name),
                         "CBOCS W., Inc. v. Humphries")
        self.assertEqual(caption_case_reference_tokens(name, body), ())

    def test_but_not_capitals_only_in_its_headings_nor_a_name(self):
        # Capitals in the caption and running heads alone say nothing.
        self.assertEqual(
            refine_caption_case(
                "Cbocs West, Inc. v. Humphries",
                "CBOCS WEST, INC. v. HUMPHRIES\nSyllabus\n444 CBOCS WEST, "
                "INC. v. HUMPHRIES\nThe company dismissed him."),
            "Cbocs West, Inc. v. Humphries")
        # A surname some opinions set in capitals as they go stays a name.
        self.assertEqual(
            refine_caption_case(
                "Roberts West v. Smith",
                "The court denied ROBERTS West's motion, and then rejected "
                "ROBERTS' appeal."),
            "Roberts West v. Smith")

    def test_a_reference_name_lends_a_long_acronym_beside_mixed_case(self):
        self.assertEqual(
            apply_caption_case_reference(
                "Cbocs W., Inc. v. Humphries",
                "CBOCS West, Inc. v. Humphries", ("cbocs",)),
            "CBOCS W., Inc. v. Humphries")
        # A caption set in capitals throughout is typography.
        self.assertEqual(
            apply_caption_case_reference(
                "In re National Prescription Opiate Litigation",
                "In re NATIONAL PRESCRIPTION OPIATE LITIGATION",
                ("prescription",)),
            "In re National Prescription Opiate Litigation")

    def test_each_piece_of_a_hyphenated_word(self):
        body = ("Americo Norberto Pena-Irala was the Inspector General. "
                "Pena-Irala had tortured Joelito. Later Pena-Irala left.")
        self.assertEqual(
            refine_caption_case("Filartiga v. Pena-irala", body),
            "Filartiga v. Pena-Irala",
        )


class UncommonNameTests(unittest.TestCase):
    """A person is cited by surname (rule 10.2.1(g)) even when no list knows
    the given name: the opinion's own prose, or the Census name files, say
    where the surname begins."""

    BRACKEEN = ("Chad and Jennifer Brackeen, a non-Indian couple, fostered "
                "A.L.M. The Brackeens then sought to adopt him. The "
                "Brackeens' petition was opposed.")

    def assertNames(self, cases, body=""):
        for raw, want in cases:
            with self.subTest(raw=raw):
                got = abbreviate_case_name(raw, body_text=body)
                self.assertEqual(got, want)
                self.assertEqual(abbreviate_case_name(got, body_text=body),
                                 got)

    def test_the_prose_names_the_surname(self):
        self.assertNames([("Haaland v. Chad Everet Brackeen",
                           "Haaland v. Brackeen")], self.BRACKEEN)
        self.assertNames([("Noem v. Pedro Vasquez Perdomo",
                           "Noem v. Vasquez Perdomo")],
                         "Respondent Vasquez Perdomo was detained. Vasquez "
                         "Perdomo's claim was certified.")
        self.assertNames([("United States v. Gary Evans Jackson",
                           "United States v. Jackson")],
                         "Gary Evans Jackson pleaded guilty. Jackson later "
                         "appealed, and Jackson's sentence was vacated.")
        # A mention that skips the middle name marks it as one.
        self.assertNames([("Kentucky v. Hollis Deshaun King",
                           "Kentucky v. King")],
                         "They found respondent Hollis King in the front "
                         "room.")

    def test_without_the_prose_an_unknown_name_stays_whole(self):
        self.assertEqual(
            abbreviate_case_name("Kentucky v. Hollis Deshaun King"),
            "Kentucky v. Hollis Deshaun King")
        self.assertEqual(
            abbreviate_case_name("Haaland v. Chad Everet Brackeen"),
            "Haaland v. Chad Everet Brackeen")

    def test_the_census_files_know_more_given_names(self):
        self.assertNames([
            ("Dulles v. Susanne Richter", "Dulles v. Richter"),
            ("Lilia Twombly v. AIG Life Ins. Co.",
             "Twombly v. AIG Life Ins. Co."),
            ("District of Columbia v. Dick Anthony Heller",
             "District of Columbia v. Heller"),
        ])

    def test_a_name_written_surname_first_stays_whole(self):
        self.assertNames([
            ("United States v. Wong Kim Ark",
             "United States v. Wong Kim Ark"),
            ("Weedin v. Chin Bow", "Weedin v. Chin Bow"),
        ], "Chin Bow applied for admission. The rights of Chin Bow are "
           "determined by statute.")

    def test_an_entity_is_no_person(self):
        self.assertNames([
            ("Citizens United v. FEC", "Citizens United v. FEC")],
            "Citizens United is a nonprofit. The United argument fails; "
            "citizens may speak.")
        self.assertNames([
            ("Sidibe v. Sutter Health", "Sidibe v. Sutter Health")],
            "Sutter Health operates hospitals. Health care costs rose.")
        self.assertNames([
            ("Murray v. Schooner Charming Betsy",
             "Murray v. Schooner Charming Betsy")],
            "The Charming Betsy was seized. Charming Betsy's cargo was sold.")
        self.assertNames([
            ("Florida Star v. B.J.F.", "Fla. Star v. B.J.F."),
            ("Morgan Stanley v. Smith", "Morgan Stanley v. Smith"),
            ("Barnes v. Glen Theatre", "Barnes v. Glen Theatre"),
            ("Montoya De Hernandez v. Smith", "Montoya De Hernandez v. Smith"),
            ("Van Ness v. Pacard", "Van Ness v. Pacard"),
        ])

    def test_titles_placeholders_and_capitals(self):
        self.assertNames([
            ("Whole Woman's Health v. Judge Austin Reeve Jackson",
             "Whole Woman's Health v. Jackson"),
            ("Fnu Tanzin v. Tanvir", "Tanzin v. Tanvir"),
            ("David KING v. Burwell", "King v. Burwell"),
            ("Philip Morris USA v. Williams",
             "Philip Morris USA v. Williams"),
            ("Murphy v. Terry Royal Warden, Okla. State Penitentiary",
             "Murphy v. Royal"),
        ])

    def test_a_caption_kept_whole_takes_the_surname_now(self):
        self.assertEqual(
            name_persons_by_surname(
                "Debra A. Haaland v. Chad Everet Brackeen", self.BRACKEEN),
            "Debra A. Haaland v. Brackeen")
        # A place is no person, however the prose names it.
        self.assertEqual(
            name_persons_by_surname("New Jersey v. T.L.O.",
                                    "Jersey was quiet. New Jersey appealed."),
            "New Jersey v. T.L.O.")

    def test_the_scholar_caption_reads_the_opinion(self):
        blocks = [
            Block("center", [Span("599 U.S. 255 (2023)")]),
            Block("center", [Span(
                "DEBRA A. HAALAND, SECRETARY OF THE INTERIOR, et al., "
                "Petitioners v. CHAD EVERET BRACKEEN, et al.")]),
            Block("center", [Span("Supreme Court of United States.")]),
            Block("para", [Span(self.BRACKEEN)]),
        ]
        self.assertEqual(
            abbreviate_case_name(scholar_caption_name(blocks)),
            "Haaland v. Brackeen")

    def test_the_opinion_database_reads_the_opinion(self):
        html = ('<div id="gs_opinion">'
                "<center>599 U.S. 255</center>"
                "<center>DEBRA A. HAALAND, SECRETARY OF THE INTERIOR, "
                "PETITIONERS v. CHAD EVERET BRACKEEN</center>"
                "<center>Supreme Court of the United States.</center>"
                f"<p>{self.BRACKEEN}</p>"
                "</div>")
        record = extract_record(
            "https://scholar.google.com/scholar_case?case=5555", html)
        self.assertEqual(record["name"], "Haaland v. Brackeen")


class ConsolidatedAndSinglePartyCaptionTests(unittest.TestCase):
    def test_historical_bank_wrapper_uses_opinions_own_entity_name(self):
        # Osborn v. Bank of the United States, 22 U.S. (9 Wheat.) 738
        # (1824): the reporter caption gives the bank's formal charter style,
        # while Marshall and Johnson repeatedly call the party the Bank of
        # the United States in their opinions.
        blocks = [
            Block("center", [Span(
                "OSBORN and others, Appellants, v. The PRESIDENT, "
                "DIRECTORS, AND COMPANY OF THE BANK OF THE UNITED STATES, "
                "Respondents."
            )]),
            Block("para", [Span(
                "The Bank of the United States is an instrument of the "
                "national government."
            )]),
            Block("para", [Span(
                "The charter permits the Bank of the United States to sue."
            )]),
        ]

        name = scholar_caption_name(blocks)
        self.assertEqual(
            name, "Osborn and others v. Bank of the United States")
        self.assertEqual(
            abbreviate_case_name(name), "Osborn v. Bank of the U.S.")

    def test_geographic_party_starts_joined_respondent_list(self):
        # General Telephone Co. of the Southwest v. United States,
        # 449 F.2d 846 (5th Cir. 1971): United States and the FCC are two
        # respondents, not one institutional name.  Only the first is kept,
        # and a geographic party is never shortened to "U.S.".
        blocks = [Block("center", [Span(
            "GENERAL TELEPHONE COMPANY OF the SOUTHWEST et al., Petitioners, "
            "v. UNITED STATES of America and Federal Communications "
            "Commission, Respondents, National Cable Television Association, "
            "Inc., et al., Intervenors."
        )])]

        self.assertEqual(
            abbreviate_case_name(scholar_caption_name(blocks)),
            "Gen. Tel. Co. of the Sw. v. United States",
        )
        self.assertNotIn(
            "southwest",
            caption_case_reference_tokens(
                "General Telephone Company of the Southwest v. United States",
                "",
            ),
        )
        self.assertEqual(
            abbreviate_case_name(
                "National Labor Relations Board v. "
                "Jones and Laughlin Steel Corporation"
            ),
            "NLRB v. Jones & Laughlin Steel Corp.",
        )

    def test_in_re_caption_uses_alias_role_and_page_markers_as_boundaries(self):
        blocks = [
            Block("center", [
                Span(
                    "IN RE: IMERYS TALC AMERICA, INC., a/k/a Luzenac "
                    "America, Inc. a/k/a Imerys Talc Ohio Inc. a/k/a "
                    "Imerys Talc Delaware, Inc., et al., Debtors "
                ),
                Span("*362", pagenum=True),
                Span(" Cyprus Historical Excess Insurers, Appellants."),
            ]),
            Block("para", [Span(
                "Appellees Imerys Talc America, Inc. and its affiliates "
                "filed for bankruptcy."
            )]),
        ]

        name = scholar_caption_name(blocks)

        self.assertEqual(
            abbreviate_case_name(name),
            "In re Imerys Talc Am., Inc.",
        )

    def test_a_bankrupt_is_cited_without_what_follows_it(self):
        # In re Lenrick Sales, Inc., 369 F.2d 439 (3d Cir. 1967), was cited
        # with its description, its role and its creditors: "In re Lenrick
        # Sales, Inc., a Pa. Corp., Bankrupt, James Talcott Shapiro Bros.
        # Factors Corp. & Crompton-Richmond Co. Factors".  Rule 10.2.1(a),
        # (b): the one party, and "Inc." kept (10.2.1(h)) — nothing else in
        # "Lenrick Sales" says it is a business.
        for caption in (
            "In the Matter of Lenrick Sales, Inc., a Pennsylvania "
            "Corporation, Bankrupt, James Talcott, Inc., Shapiro Bros. "
            "Factors Corp. and Crompton-Richmond Co., Inc., Factors",
            # CourtListener's form of it.
            "In the Matter of Lenrick Sales, Inc., a Pennsylvania "
            "Corporation, Bankrupt. James Talcott, Inc., Shapiro Bros. "
            "Factors Corp. And Crompton-Richmond Co., Inc., Factors",
        ):
            with self.subTest(caption=caption[-30:]):
                self.assertEqual(abbreviate_case_name(caption),
                                 "In re Lenrick Sales, Inc.")
        for caption, cited in (
                ("In re Kelly, Alleged Bankrupt", "In re Kelly"),
                ("In re Acme Co., Debtor-in-Possession", "In re Acme Co."),
                ("In re T.W., a Minor", "In re T.W."),
                ("In re Jones, a/k/a Smith", "In re Jones"),
                ("In re Marriage of Smith", "In re Marriage of Smith")):
            with self.subTest(caption=caption):
                self.assertEqual(abbreviate_case_name(caption), cited)

    def test_the_stored_name_keeps_the_party_s_inc(self):
        from opinion_db import extract_record
        page = ('<div id="gs_opinion"><center><b>369 F.2d 439 (1967)</b>'
                '</center><center><h3 id="gsl_case_name">In the Matter of '
                "LENRICK SALES, INC., a Pennsylvania Corporation, Bankrupt,"
                "<br/> James Talcott, Inc., Factors, Appellants.</h3>"
                "</center><center><p><b>United States Court of Appeals Third "
                "Circuit.</b></p></center><center>Decided February 15, 1967."
                "</center><p>Lenrick Sales, Inc. was adjudicated a bankrupt."
                "</p></div>")
        self.assertEqual(
            extract_record("https://scholar.google.com/scholar_case?case=9",
                           page)["name"],
            "In re Lenrick Sales, Inc.")

    def test_quoted_in_rem_vessel_caption_drops_the_quotes(self):
        # The Scotland, 105 U.S. 24 (1882): the reporter prints the vessel's
        # name in quotation marks ("THE “SCOTLAND.”").  The quotes are the
        # reporter's typography — the citation name is "The Scotland", with
        # the ship's capital and its rule-10.2.1(d) "The" intact.
        blocks = [
            Block("center", [Span("105 U.S. 24 (____)")]),
            Block("center", [Span("THE “SCOTLAND.”")]),
            Block("center", [Span("Supreme Court of United States.")]),
            Block("para", [Span(
                "The case was argued by Mr. William Allen Butler, with "
                "whom was Mr. Thomas E. Stillman and Mr. John Chetwood, "
                "for the “Scotland,” and by Mr. James C. Carter and Mr. "
                "Robert D. Benedict, with whom was Mr. Joseph H. Choate, "
                "for the libellants."
            )]),
        ]

        name = scholar_caption_name(blocks)

        self.assertEqual(name, "The “Scotland.”")
        self.assertEqual(abbreviate_case_name(name), "The Scotland")

    def test_a_second_vessel_in_the_caption_is_a_companion_case(self):
        # The Paquete Habana, 175 U.S. 677 (1900): two fishing smacks, seized
        # off Cuba and condemned as prize, were appealed and decided together,
        # so the reports head the case with both ships and the docket line
        # carries both numbers.  The citation is to the first alone (rule
        # 10.2.1(b)) — and neither of the older companion cuts could see the
        # boundary, there being no party, and so no "v.", anywhere in it.
        # Scholar sets the two names as one centered heading broken by a rule.
        blocks = [
            Block("center", [Span("175 U.S. 677 (1900)")]),
            Block("center", [Span("THE PAQUETE HABANA."), Span("\n"),
                             Span("THE LOLA.")]),
            Block("center", [Span("Nos. 395, 396.")]),
            Block("center", [Span("Supreme Court of United States.")]),
            # The line naming the court below rides the header as ordinary
            # text, and its capitals are what refine_caption_case reads the
            # vessel's own "THE" from.
            Block("para", [Span(
                "APPEALS FROM THE DISTRICT COURT OF THE UNITED STATES FOR "
                "THE SOUTHERN DISTRICT OF FLORIDA."
            )]),
            Block("para", [Span(
                "These are two appeals from decrees of the District Court of "
                "the United States for the Southern District of Florida "
                "condemning two fishing vessels and their cargoes as prize "
                "of war."
            )]),
        ]

        self.assertEqual(
            abbreviate_case_name(scholar_caption_name(blocks)),
            "The Paquete Habana",
        )

    def test_a_vessel_heading_the_parties_caption_names_the_case(self):
        # The Sadie, 57 F.2d 908 (S.D.N.Y. 1932), had been cited "Sadie. N.Y.
        # & Cuba Mail S.S. Co. v. Fulton Lighterage Co.": the reports head
        # an admiralty case with the res, on a line to itself, above the
        # parties' own caption — and cite it by the res.
        from opinion_db import _caption_name
        from scholar_caption import res_heading

        def blocks(*lines):
            spans = []
            for text in lines:
                spans += [Span(text), Span("\n")]
            return [Block("center", [Span("57 F.2d 908 (1932)")]),
                    Block("center", spans[:-1]),
                    Block("center", [Span("District Court, S. D. New York.")])]

        for lines, want in (
                (("THE SADIE.", "NEW YORK & CUBA MAIL S. S. CO.", "v.",
                  "FULTON LIGHTERAGE CO., Inc."), "The Sadie"),
                # The Scotland, 118 U.S. 507 (1886).
                (("THE SCOTLAND.", "DYER & Others", "v.",
                  "NATIONAL STEAM NAVIGATION COMPANY."), "The Scotland")):
            with self.subTest(want=want):
                self.assertEqual(
                    abbreviate_case_name(scholar_caption_name(blocks(*lines))),
                    want)
                self.assertEqual(abbreviate_case_name(normal_case_caption(
                    _caption_name(blocks(*lines)))), want)
        # A party set on a line to itself is no res: the separator comes
        # next, or the line is a sovereign's, a firm's, or a party's
        # with others.
        for caption in ("THE PEOPLE.\nv.\nSMITH",
                        "THE UNITED STATES.\nSMITH\nv.\nJONES",
                        "THE ACME COMPANY.\nSMITH\nv.\nJONES",
                        "THE SMITHS ET AL.\nSMITH\nv.\nJONES",
                        "THE PRIZE CASES.\nTHE AMY WARWICK\nv.\nUNITED STATES",
                        "THE PAQUETE HABANA.\nTHE LOLA."):
            with self.subTest(caption=caption):
                self.assertEqual(res_heading(caption), "")

    def test_the_in_rem_companion_cut_leaves_one_ship_alone(self):
        cut = cut_companion_cases
        # Both ships, however the source cases them.
        self.assertEqual(cut("THE PAQUETE HABANA. THE LOLA."),
                         "THE PAQUETE HABANA.")
        self.assertEqual(cut("The Paquete Habana. The Lola."),
                         "The Paquete Habana.")
        # One ship, whatever its name holds: nothing to cut.
        for caption in ("THE PAQUETE HABANA.", "THE SCOTLAND.",
                        "THE ST. LAWRENCE.", "THE JAMES G. SWAN.",
                        "THE NEW YORK & CUBA MAIL S.S. CO."):
            self.assertEqual(cut(caption), caption)
        # An abbreviated given name ends a party, never a case — "The William
        # the Fourth" is a single ship, not the Wm. and the Fourth.
        self.assertEqual(cut("The Wm. The Fourth."), "The Wm. The Fourth.")
        # A caption with parties in it belongs to the older strategies, which
        # read the separator rather than the ship's "The" — however the source
        # happens to case that separator.
        for caption in ("THE STEAMSHIP CO. v. The Lola.",
                        "THE ACME V. THE LOLA.", "THE ACME VS. THE LOLA."):
            self.assertEqual(cut(caption), caption)

    def test_a_claimant_is_no_more_of_the_name_than_a_second_ship(self):
        # The Josefa Segunda, 23 U.S. (10 Wheat.) 312 (1825), had been cited
        # "The Josefa Segunda. Roberts"; the Barge Sadie (62 F.2d 1076)
        # carried "Fulton Lighterage Co." with it.
        cut = cut_companion_cases
        self.assertEqual(
            cut("THE JOSEFA SEGUNDA. ROBERTS and others, Claimants."),
            "THE JOSEFA SEGUNDA.")
        self.assertEqual(
            cut("THE Barge SADIE. Fulton Lighterage Company, Inc., "
                "Appellant."), "THE Barge SADIE.")
        # A name stored without its claimant's role, too.
        self.assertEqual(abbreviate_case_name("The Josefa Segunda. Roberts"),
                         "The Josefa Segunda")
        # A relator is the party's own, and an abbreviation ends nothing.
        for caption in ("THE STATE OF KANSAS EX REL. COLEMAN, ATTORNEY "
                        "GENERAL.", "THE ST. JAGO DE CUBA."):
            with self.subTest(caption=caption):
                self.assertEqual(cut(caption), caption)

    def test_a_doubled_initial_survives_the_repeated_abbreviation_collapse(self):
        # A.A.R.P. v. Trump, 605 U.S. 246 (2025): the applicants are
        # anonymized to initials, and the reporter spaces them out.  The
        # collapse that folds a consolidated caption's repeated abbreviation
        # ("United States U.S. U.S.") used to read "A. A." as one of those
        # and hand back "A.R.P." — the wrong party, and a Bluebook cite to a
        # case that does not exist.
        blocks = [
            Block("center", [Span("145 S.Ct. 1364 (2025)")]),
            Block("center", [Span(
                "A. A. R. P., et al. v. Donald J. TRUMP, President of the "
                "United States, et al."
            )]),
            Block("center", [Span("Supreme Court of United States.")]),
        ]

        name = scholar_caption_name(blocks)

        self.assertEqual(name, "A. A. R. P. v. Trump")
        self.assertEqual(abbreviate_case_name(name), "A.A.R.P. v. Trump")

    def test_a_doubled_initial_survives_for_the_companion_case(self):
        # W.M.M. v. Trump, 606 U.S. ___ (2025), argued the same term.
        blocks = [Block("center", [Span(
            "W. M. M., et al. v. Donald J. TRUMP, President of the United "
            "States, et al."
        )])]

        self.assertEqual(
            abbreviate_case_name(scholar_caption_name(blocks)),
            "W.M.M. v. Trump",
        )

    def test_a_consolidated_captions_repeated_abbreviation_still_collapses(self):
        blocks = [Block("center", [Span(
            "ACME OIL CO. v. UNITED STATES of America U.S. U.S."
        )])]

        self.assertEqual(
            scholar_caption_name(blocks),
            "Acme Oil Co. v. United States of America U.S.",
        )

    def test_lowercase_words_do_not_end_a_procedural_case_name(self):
        blocks = [Block("center", [Span(
            "IN RE TITLE, BALLOT TITLE & SUBMISSION CLAUSE FOR 2015-2016 #156"
        )])]

        self.assertEqual(
            scholar_caption_name(blocks),
            "In re Title, Ballot Title & Submission Clause for 2015-2016 #156",
        )

    def test_a_habeas_matter_is_cited_by_the_petitioners_surname(self):
        # In re Ferguson, 55 Cal. 2d 663 (1961), captioned "In re JESSE L.
        # FERGUSON et al. on Habeas Corpus": what the caption says of the
        # proceeding, the others joined, and the given names all go.
        for caption, want in (
            ("In re Jesse L. Ferguson et al. on Habeas Corpus.",
             "In re Ferguson"),
            ("In re Robert Jones, Petitioner, on Habeas Corpus",
             "In re Jones"),
            ("In re Robert Jones on Petition for Writ of Habeas Corpus",
             "In re Jones"),
            ("In the Matter of the Application of John Doe for a Writ of "
             "Habeas Corpus", "In re Doe"),
            ("Ex parte Jesse L. Ferguson on Habeas Corpus",
             "Ex parte Ferguson"),
            # "Application of" and "Petition of" a person are "In re"
            # (rule 10.2.1(b)) …
            ("In re Application of Jesse Ferguson", "In re Ferguson"),
            ("In re Petition of John Smith", "In re Smith"),
        ):
            with self.subTest(caption=caption):
                self.assertEqual(abbreviate_case_name(caption), want)
        # … but the government's application for an order stays one.
        self.assertTrue(abbreviate_case_name(
            "In re Application of the United States for an Order Pursuant "
            "to 18 U.S.C. 2703(d)").startswith("In re Application of the U.S."))
        for kept in ("In re Gault", "In re Grand Jury Subpoena"):
            self.assertEqual(abbreviate_case_name(kept), kept)

    def test_multiple_party_words_are_omitted(self):
        # Rule 10.2.1(a): "et Wife", "et vir", "and Others" drop.
        self.assertEqual(
            abbreviate_case_name("Calder et Wife v. Bull et Wife"),
            "Calder v. Bull",
        )
        self.assertEqual(
            abbreviate_case_name("Troxel et vir v. Granville"),
            "Troxel v. Granville",
        )
        self.assertEqual(
            abbreviate_case_name("Wayman & another v. Southard & another"),
            "Wayman v. Southard",
        )

    def test_descriptive_parenthetical_drops(self):
        self.assertEqual(
            abbreviate_case_name(
                "Escola v. Coca Cola Bottling Co. of Fresno "
                "(a Corporation)"),
            "Escola v. Coca Cola Bottling Co. of Fresno",
        )

    def test_alias_clauses_drop_but_full_name_stays(self):
        # NIFLA v. Becerra, 138 S. Ct. 2361 (2018): the d/b/a alias is not
        # the Bluebook name — the first party keeps its full (abbreviated)
        # name and the alias clause drops.
        self.assertEqual(
            abbreviate_case_name(
                "National Institute of Family and Life Advocates, dba "
                "NIFLA, et al., Petitioners, v. Xavier Becerra, Attorney "
                "General of California, et al."),
            "Nat'l Inst. of Fam. & Life Advocs. v. Becerra",
        )
        self.assertEqual(
            abbreviate_case_name(
                "United States v. Mitchell Robertson a/k/a Mitchell "
                "Robinson a/k/a Bryheer McMichael"),
            "United States v. Robertson",
        )
        # Bare "aka" is a real surname, never an alias marker.
        self.assertEqual(
            abbreviate_case_name("Ethel Aka v. Washington Hospital Center"),
            "Aka v. Wash. Hosp. Ctr.",
        )

    def test_in_re_alias_chain_and_role_tail_drop_as_one_unit(self):
        self.assertEqual(
            abbreviate_case_name(normal_case_caption(
                "IN RE: IMERYS TALC AMERICA, INC., a/k/a Luzenac America, "
                "Inc. a/k/a Imerys Talc Ohio Inc. a/k/a Imerys Talc "
                "Delaware, Inc., et al., Debtors *362 Cyprus Historical "
                "Excess Insurers, Appellants."
            )),
            "In re Imerys Talc Am., Inc.",
        )

    def test_turned_comma_apostrophe_surname(self):
        # Johnson v. M'Intosh, 21 U.S. (8 Wheat.) 543 (1823): OCR renders
        # the turned-comma apostrophe as U+2018 ("M‘INTOSH"); the caption
        # party is the single nominal ejectment plaintiff and stays whole
        # (CAP's own name_abbreviation is "Johnson & Graham's Lessee v.
        # McIntosh").
        self.assertEqual(
            normal_case_caption("WILLIAM M‘INTOSH."),
            "William M'Intosh.",
        )
        self.assertEqual(
            abbreviate_case_name(
                "Johnson & Graham's Lessee v. William M‘intosh"),
            "Johnson & Graham's Lessee v. M'intosh",
        )

    def test_matters_heard_together_cite_the_first(self):
        # Ex parte Bollman, 8 U.S. (4 Cranch) 75 (1807): Scholar heads it
        # "EX PARTE BOLLMAN AND EX PARTE SWARTWOUT" (rule 10.2.1(a)).
        for caption in ("EX PARTE BOLLMAN AND EX PARTE SWARTWOUT",
                        "Ex parte Bollman & ex Parte Swartwout"):
            with self.subTest(caption=caption):
                self.assertEqual(
                    abbreviate_case_name(normal_case_caption(caption)),
                    "Ex parte Bollman")
        self.assertEqual(abbreviate_case_name("In re Smith; In re Jones"),
                         "In re Smith")
        # One matter's own "and" is no second matter.
        self.assertEqual(
            abbreviate_case_name("In re Marriage of Smith and Jones"),
            "In re Marriage of Smith & Jones")

    def test_zf_automotive_consolidated_caption(self):
        # ZF Automotive US, Inc. v. Luxshare, Ltd., 596 U.S. 619 (2022):
        # the consolidated AlixPartners case follows the first respondent's
        # "LTD." and is omitted (rule 10.2.1(b)).
        right = cut_companion_cases(
            "LUXSHARE, LTD. AlixPartners, LLP, et al., Petitioners v. The "
            "Fund for Protection of Investors' Rights in Foreign States.")
        self.assertEqual(right, "LUXSHARE, LTD.")
        self.assertEqual(
            abbreviate_case_name(
                "ZF Automotive US, Inc., et al., Petitioners, v. "
                "Luxshare, Ltd."),
            "ZF Auto. US, Inc. v. Luxshare, Ltd.",
        )

    def test_geographic_first_party_is_not_cut_from_a_firm_name(self):
        # "New York & Cuba Mail Steamship Co." is one business that merely
        # opens with a place — nothing is omitted; a true government
        # co-party list still reduces to its first party.
        self.assertEqual(
            abbreviate_case_name(
                "New York & Cuba Mail Steamship Company v. The Barge Sadie"),
            "N.Y. & Cuba Mail S.S. Co. v. Barge Sadie",
        )
        self.assertEqual(
            abbreviate_case_name(
                "Texas & Pacific Railway Company v. Behymer"),
            "Tex. & Pac. Ry. Co. v. Behymer",
        )
        self.assertEqual(
            abbreviate_case_name(
                "United States and Federal Communications Commission "
                "v. Acme Corp."),
            "United States v. Acme Corp.",
        )

    def test_companion_cases_cut_at_the_earliest_boundary(self):
        # Bostock: the companion party's own periods ("Inc.") defeat the
        # simple lookahead; the fallback cuts before "Altitude".
        self.assertEqual(
            cut_companion_cases(
                "CLAYTON COUNTY, GEORGIA. Altitude Express, Inc., et al., "
                "Petitioners v. Melissa Zarda"),
            "CLAYTON COUNTY, GEORGIA.",
        )
        # Olmstead: "GREEN ET AL. v. SAME." defeats the lookahead at the
        # first boundary but not the second — the earliest cut wins.
        self.assertEqual(
            cut_companion_cases(
                "UNITED STATES. GREEN ET AL. v. SAME. McINNIS v. SAME."),
            "UNITED STATES.",
        )
        # An entity abbreviation's period is a boundary only when the name
        # does not continue past it.
        self.assertEqual(
            cut_companion_cases(
                "ST. PAUL FIRE & MARINE INS. CO. SAME v. OTHER."),
            "ST. PAUL FIRE & MARINE INS. CO.",
        )
        self.assertEqual(
            cut_companion_cases("Acme Co. of America"),
            "Acme Co. of America",
        )
        # ZF Automotive US, Inc. v. Luxshare, Ltd., 596 U.S. 619 (2022):
        # the first respondent's own "Ltd." closes the case, and the
        # consolidated AlixPartners case follows.
        self.assertEqual(
            cut_companion_cases(
                "LUXSHARE, LTD. AlixPartners, LLP, et al., Petitioners v. "
                "The Fund for Protection of Investors' Rights in Foreign "
                "States."),
            "LUXSHARE, LTD.",
        )
        # …but a continuing name keeps its entity abbreviation mid-name.
        self.assertEqual(
            cut_companion_cases(
                "TRAVELERS INS. CO. OF HARTFORD. Acme Widgets, Inc., "
                "Petitioners v. Doe"),
            "TRAVELERS INS. CO. OF HARTFORD.",
        )


class RefineCaptionCaseTests(unittest.TestCase):
    """The opinion's own prose settles casing an all-caps caption destroys."""

    def test_body_restores_initialism_capitalization(self):
        # US Dominion, Inc. v. Byrne, 600 F. Supp. 3d 24 (D.D.C. 2022):
        # "US DOMINION" title-cases to "Us Dominion"; the body knows better.
        name = normal_case_caption("US DOMINION, INC. v. BYRNE.")
        self.assertEqual(name, "Us Dominion, Inc. v. Byrne.")
        body = ("Plaintiffs US Dominion, Inc., Dominion Voting Systems, "
                "Inc., and their affiliates sued Patrick Byrne. US "
                "Dominion, Inc. alleges defamation.")
        self.assertEqual(
            refine_caption_case(name, body),
            "US Dominion, Inc. v. Byrne.",
        )

    def test_one_initialism_in_running_prose_is_enough(self):
        # KQED, Inc. v. Houchins, 546 F.2d 284 (9th Cir. 1976): the caption
        # is all capitals, and the prose names the station once, in a
        # separate opinion — between ordinary words.
        body = ("The district court granted a preliminary injunction.\n"
                "It is argued that the injunction grants to KQED and other "
                "media greater access to the Santa Rita Jail than the "
                "public has.")
        self.assertEqual(refine_caption_case("Kqed, Inc. v. Houchins", body),
                         "KQED, Inc. v. Houchins")
        self.assertEqual(
            refine_caption_case("Nbc v. Smith",
                                "The network, as noted by NBC, was there."),
            "NBC v. Smith")

    def test_but_not_a_name_nor_capitals_outside_the_prose(self):
        # Some opinions set a party's surname in capitals as they go.
        self.assertEqual(
            refine_caption_case("Roe v. Wade",
                                "The motion was made by ROE and her counsel."),
            "Roe v. Wade")
        for body in (
                "KQED, INC., et al., Plaintiffs\nThe station sued.",
                "Before the court:\nKQED sued the sheriff over access.",
                "It grants to KQED and other media access; Kqed is not."):
            with self.subTest(body=body):
                self.assertEqual(
                    refine_caption_case("Kqed, Inc. v. Houchins", body),
                    "Kqed, Inc. v. Houchins")

    def test_body_confirms_title_case_where_us_is_a_word(self):
        name = normal_case_caption("TOYS R US, INC. v. SMITH")
        body = "Toys R Us, Inc. operates stores. Smith sued Toys R Us, Inc."
        self.assertEqual(
            refine_caption_case(name, body), "Toys R Us, Inc. v. Smith")

    def test_prose_articles_never_decapitalize_the_name(self):
        self.assertEqual(
            refine_caption_case(
                "The Boeing Co. v. Smith",
                "Smith sued the Boeing Company. Later the Boeing Company "
                "answered."),
            "The Boeing Co. v. Smith",
        )

    def test_all_caps_headings_carry_no_signal(self):
        self.assertEqual(
            refine_caption_case(
                "Toys R Us, Inc. v. Smith",
                "TOYS R US IS LIABLE. The court holds Toys R Us, Inc. "
                "liable."),
            "Toys R Us, Inc. v. Smith",
        )

    def test_no_body_is_a_no_op(self):
        self.assertEqual(
            refine_caption_case("Us Dominion, Inc. v. Byrne", ""),
            "Us Dominion, Inc. v. Byrne",
        )

    def test_single_token_party_uses_unanchored_evidence(self):
        # "IBM v. JOHNSON" leaves IBM with no adjacent anchor token; the
        # bare-word fallback still corrects it given repeated evidence.
        self.assertEqual(
            refine_caption_case(
                "Ibm v. Johnson",
                "IBM manufactures computers. Johnson worked for IBM "
                "until IBM terminated him."),
            "IBM v. Johnson",
        )

    def test_spelled_out_prose_still_anchors_caption_abbreviation(self):
        # The caption's "Corp." anchors against the body's "Corporation".
        self.assertEqual(
            refine_caption_case(
                "It Corp. v. County of Imperial",
                "IT Corporation contracted with the County. "
                "IT Corporation then sued."),
            "IT Corp. v. County of Imperial",
        )

    def test_am_general_initialism_restored(self):
        self.assertEqual(
            refine_caption_case(
                normal_case_caption(
                    "AM GENERAL LLC v. ACTIVISION BLIZZARD, INC."),
                "AM General LLC manufactures the Humvee. "
                "AM General LLC sued Activision."),
            "AM General LLC v. Activision Blizzard, Inc.",
        )

    def test_single_anchored_gmac_occurrence_restores_initialism(self):
        # Murray v. GMAC Mortgage Corp., 434 F.3d 948 (7th Cir. 2006):
        # the opinion spells the full name only once, then uses "GMACM".
        name = normal_case_caption(
            "MURRAY v. GMAC MORTGAGE CORPORATION")
        body = (
            "After her debts had been discharged, Nancy Murray received a "
            "credit solicitation from GMAC Mortgage, which had learned her "
            "address from credit bureaus. GMACM offered Murray a loan."
        )

        refined = refine_caption_case(name, body)

        self.assertEqual(refined, "Murray v. GMAC Mortgage Corporation")
        self.assertEqual(caption_case_reference_tokens(refined, body), ())
        self.assertEqual(
            abbreviate_case_name(refined),
            "Murray v. GMAC Mortg. Corp.",
        )

    def test_caps_styled_surnames_are_typography_not_spelling(self):
        # Opinions that set party surnames in caps mid-prose must not
        # rewrite the caption's ordinary spelling.
        self.assertEqual(
            refine_caption_case(
                "United States v. Smith",
                "SMITH was convicted. SMITH argues the evidence was "
                "insufficient. SMITH appeals."),
            "United States v. Smith",
        )

    def test_ampersand_and_dotted_initialisms_keep_caps(self):
        self.assertEqual(
            normal_case_caption("AT&T CORP. v. IOWA UTILITIES BOARD"),
            "AT&T Corp. v. Iowa Utilities Board",
        )
        self.assertEqual(
            normal_case_caption("A&M RECORDS, INC. v. NAPSTER, INC."),
            "A&M Records, Inc. v. Napster, Inc.",
        )
        self.assertEqual(
            normal_case_caption("MERCEXCHANGE, L.L.C."),
            "Mercexchange, L.L.C.",
        )

    def test_opinion_evidence_prevents_entity_reference_lookup(self):
        name = normal_case_caption("NBCUNIVERSAL MEDIA, LLC v. DOE")
        body = ("NBCUniversal Media, LLC distributes programming. "
                "Doe later contacted NBCUniversal Media.")
        refined = refine_caption_case(name, body)

        self.assertEqual(refined, "NBCUniversal Media, LLC v. Doe")
        self.assertEqual(caption_case_reference_tokens(refined, body), ())

    def test_reference_can_only_donate_case_to_existing_words(self):
        name = normal_case_caption("NBCUNIVERSAL MEDIA, LLC v. DOE")
        unresolved = caption_case_reference_tokens(name, "")

        self.assertEqual(unresolved, ("nbcuniversal",))
        self.assertEqual(
            apply_caption_case_reference(
                name,
                "NBCUniversal Holdings, LLC v. Completely Different Party",
                unresolved,
            ),
            "NBCUniversal Media, LLC v. Doe",
        )

    def test_reference_with_different_parties_cannot_substitute_caption(self):
        name = "Nbcuniversal Media, LLC v. Doe"
        self.assertEqual(
            apply_caption_case_reference(
                name, "Another Plaintiff v. Another Defendant",
                ("nbcuniversal",),
            ),
            name,
        )


class CitationOverrideTests(unittest.TestCase):
    def test_override_is_shared_by_parallel_reporters(self):
        item = {
            "cluster_id": 123,
            "citation": ["81 F.4th 699", "2023-2 Trade Cas. 81465"],
        }
        keys = citation_identity_keys(item, "81 F.4th 699")
        saved = update_overrides({}, keys, "Deslandes v. McDonald's USA, LLC, 81 F.4th 699 (7th Cir. 2023)")
        self.assertEqual(find_override(saved, ["cl:123"]), saved["cl:123"])
        self.assertIn("cite:81:f.4th:699", saved)

    def test_override_and_pin_work_across_federal_cases_aliases(self):
        fed_keys = citation_identity_keys({}, "18 Fed. Cas. 9")
        saved = update_overrides(
            {}, fed_keys, "The Nestor, 18 Fed. Cas. 9 (C.C.D. Me. 1831)",
        )
        short_keys = citation_identity_keys({}, "18 F. Cas. 9")

        self.assertEqual(
            find_override(saved, short_keys),
            "The Nestor, 18 Fed. Cas. 9 (C.C.D. Me. 1831)",
        )
        self.assertEqual(
            add_pin_to_base(
                "The Nestor, 18 Fed. Cas. 9 (C.C.D. Me. 1831)", "12",
            ),
            "The Nestor, 18 Fed. Cas. 9, 12 (C.C.D. Me. 1831)",
        )

    def test_pin_is_inserted_before_parenthetical(self):
        base = "Deslandes v. McDonald's USA, LLC, 81 F.4th 699 (7th Cir. 2023)"
        self.assertEqual(
            add_pin_to_base(base, "703"),
            "Deslandes v. McDonald's USA, LLC, 81 F.4th 699, 703 (7th Cir. 2023)",
        )
        # A pin on the first page repeats it (rule 3.2(a)).
        self.assertEqual(
            add_pin_to_base(base, "699"),
            "Deslandes v. McDonald's USA, LLC, 81 F.4th 699, 699 (7th Cir. 2023)",
        )

    def test_writer_parenthetical_follows_edited_base(self):
        plain, name = format_edited_citation(
            "Example v. Example, 1 F.4th 10 (2d Cir. 2021)",
            "12",
            ("Smith, J., dissenting",),
        )
        self.assertEqual(name, "Example v. Example")
        self.assertEqual(
            plain,
            "Example v. Example, 1 F.4th 10, 12 (2d Cir. 2021) "
            "(Smith, J., dissenting).",
        )

    def test_added_parentheticals_go_before_subsequent_history(self):
        # Rule 1.5(b): (en banc), then the writer, then the omission, and the
        # history after every parenthetical — not tacked on after it.
        plain, name = format_edited_citation(
            "Smith v. Jones, 1 F.3d 1 (9th Cir. 1990) (en banc), "
            "aff'd, 2 U.S. 3 (1991)",
            "5",
            ("Brown, J., dissenting", "footnote omitted"),
        )
        self.assertEqual(name, "Smith v. Jones")
        self.assertEqual(
            plain,
            "Smith v. Jones, 1 F.3d 1, 5 (9th Cir. 1990) (en banc) "
            "(Brown, J., dissenting) (footnote omitted), "
            "aff'd, 2 U.S. 3 (1991).",
        )

    def test_added_parentheticals_go_before_an_explanatory_one(self):
        plain, _name = format_edited_citation(
            "Smith v. Jones, 1 F.3d 1 (9th Cir. 1990) "
            "(holding that the rule (as amended) applies) "
            "[hereinafter Smith II]",
            None,
            ("footnote omitted", "per curiam"),
        )
        self.assertEqual(
            plain,
            "Smith v. Jones, 1 F.3d 1 (9th Cir. 1990) [hereinafter Smith II] "
            "(per curiam) (footnote omitted) "
            "(holding that the rule (as amended) applies).",
        )

    def test_a_parenthetical_the_base_already_has_is_not_repeated(self):
        plain, _name = format_edited_citation(
            "Clark v. Sweeney, No. 25-52 (U.S. Nov. 24, 2025) (per curiam)",
            None,
            ("per curiam",),
        )
        self.assertEqual(
            plain, "Clark v. Sweeney, No. 25-52 (U.S. Nov. 24, 2025) (per curiam).",
        )


class ParentheticalOrderTests(unittest.TestCase):
    """Bluebook rule 1.5(b)'s order for the parentheticals after the date."""

    def test_the_rules_order(self):
        given = [
            "holding that the rule applies",
            "citing Roe v. Wade, 410 U.S. 113 (1973)",
            "quoting Roe v. Wade, 410 U.S. 113, 153 (1973)",
            "citations omitted",
            "footnote omitted",
            "emphasis added",
            "alteration in original",
            "per curiam",
            "plurality opinion",
            "Scalia, J., dissenting",
            "en banc",
            "[hereinafter Smith II]",
        ]
        self.assertEqual(order_parentheticals(given), list(reversed(given)))

    def test_writer_forms_rank_as_the_writer(self):
        for writer in (
            "Roberts, C.J., concurring in the judgment",
            "O’Connor, J., concurring in part and dissenting in part",
            "Wood, Chief Judge, concurring",
            "R. Nelson, J., dissenting",
            "statement of Sotomayor, J., respecting the denial of certiorari",
            "opinion of Rehnquist, J.",
            "separate opinion",
            "per curiam, concurring",
        ):
            with self.subTest(writer=writer):
                self.assertEqual(
                    order_parentheticals(["footnote omitted", writer]),
                    [writer, "footnote omitted"],
                )

    def test_an_explanatory_parenthetical_naming_a_judge_stays_last(self):
        self.assertEqual(
            order_parentheticals(
                ["holding that Smith, Judge, erred", "footnote omitted"]),
            ["footnote omitted", "holding that Smith, Judge, erred"],
        )

    def test_omission_notes_follow_emphasis(self):
        self.assertEqual(
            order_parentheticals([
                "internal quotation marks and citations omitted",
                "footnote omitted", "emphasis added", "citation modified",
            ]),
            ["emphasis added", "footnote omitted",
             "internal quotation marks and citations omitted",
             "citation modified"],
        )

    def test_join_sets_brackets_without_parentheses(self):
        self.assertEqual(
            join_parentheticals(["footnote omitted", "", "[hereinafter X]"]),
            " [hereinafter X] (footnote omitted)",
        )

    def test_split_finds_history_after_the_parentheticals(self):
        self.assertEqual(
            split_trailing_parentheticals(
                "Smith v. Jones, 1 F.3d 1 (9th Cir. 1990) (en banc), "
                "aff'd, 2 U.S. 3 (1991) (per curiam)"),
            ("Smith v. Jones, 1 F.3d 1 (9th Cir. 1990)", ["en banc"],
             ", aff'd, 2 U.S. 3 (1991) (per curiam)"),
        )

    def test_split_without_a_date_parenthetical_leaves_it_whole(self):
        base = "State v. Prado, 2021 WI 64, 397 Wis. 2d 719, 960 N.W.2d 869"
        self.assertEqual(split_trailing_parentheticals(base), (base, [], ""))


class EnBancTests(unittest.TestCase):
    """A decision of the full court is cited "(en banc)" (rule 10.6.1(a));
    the opinions that only mention rehearing en banc — a panel's whose
    rehearing was denied, the order denying it — are not."""

    SEVENTH = "United States Court of Appeals, Seventh Circuit."

    def test_the_front_matter_says_the_full_court_heard_it(self):
        for line in ("Reargued En Banc May 22, 2007.",
                     "Argued and Submitted En Banc June 24, 2013.",
                     "Argued En Banc on February 15, 2023.",
                     "ON REHEARING EN BANC",
                     "UPON A REHEARING EN BANC",
                     "Before BAZELON, Chief Judge, and WRIGHT, McGOWAN, "
                     "LEVENTHAL, ROBINSON, MacKINNON and WILKEY, Circuit "
                     "Judges, sitting en banc.",
                     "Before STEELE, Chief Justice, HOLLAND, BERGER, JACOBS, "
                     "and RIDGELY, Justices, constituting the court en banc.",
                     "Before the court en banc."):
            with self.subTest(line=line):
                self.assertTrue(decided_en_banc([self.SEVENTH, line]))

    def test_or_its_bench_is_the_whole_court_of_appeals(self):
        # Scholar prints Skoien's "Argued En Banc" as "Argued".
        bench = ("Before EASTERBROOK, Chief Judge, and BAUER, POSNER, FLAUM, "
                 "KANNE, ROVNER, WOOD, WILLIAMS, SYKES, TINDER, and HAMILTON, "
                 "Circuit Judges.")
        front = [self.SEVENTH, "Argued May 20, 2010.", bench]
        self.assertTrue(decided_en_banc(front, panel_court=True))
        # A court that sits whole in any case says nothing by it.
        self.assertFalse(decided_en_banc(front, panel_court=False))

    def test_or_the_judges_its_order_says_voted(self):
        # Wise v. Circosta, 978 F.3d 93 (4th Cir. 2020) (en banc), says "en
        # banc" nowhere in its front matter, and lists no bench: the court's
        # fifteen judges are named in the vote.
        votes = ("Chief Judge Gregory, Judge Motz, Judge King, Judge Keenan, "
                 "Judge Wynn, Judge Diaz, Judge Floyd, Judge Thacker, Judge "
                 "Harris, Judge Richardson, Judge Quattlebaum, and Judge "
                 "Rushing voted to deny the motions for injunction. Judge "
                 "Wilkinson, Judge Niemeyer, and Judge Agee voted to grant "
                 "the motions for injunction.")
        front = ["UNITED STATES COURT OF APPEALS FOR THE FOURTH CIRCUIT",
                 "ORDER", votes]
        self.assertTrue(decided_en_banc(front, panel_court=True))
        self.assertFalse(decided_en_banc(front, panel_court=False))
        # Broken over lines, as CourtListener's text of it is.
        words = votes.split()
        lines = [" ".join(words[k:k + 12]) for k in range(0, len(words), 12)]
        self.assertTrue(decided_en_banc(front[:2], benches=lines,
                                        panel_court=True))
        # A vote on whether to rehear the case is no hearing by the court.
        self.assertFalse(decided_en_banc(
            ["Judge Smith, Judge Jones, Judge Brown, and Judge Green voted "
             "to grant rehearing en banc. Judge White voted against the "
             "poll."], panel_court=True))
        # Nor are three judges a court.
        self.assertFalse(decided_en_banc(
            ["Judge Smith and Judge Jones voted to affirm. Judge Brown "
             "voted to reverse."], panel_court=True))

    def test_a_bench_of_three_is_a_panel(self):
        for bench, judges in (
                ("Before CANBY, JR., NOONAN, and THOMAS, Circuit Judges.", 3),
                ("Before: Park, Robinson, and Pérez, Circuit Judges.", 3),
                ("Before MIKVA and D.H. GINSBURG, Circuit Judges, and MAX "
                 "ROSENN,[*] U.S. Senior Circuit Judge for the Third "
                 "Circuit.", 3),
                ("Before TAMM and ROBINSON, Circuit Judges and GERHARD A. "
                 "GESELL[*], United States District Judge for the United "
                 "States District Court for the District of Columbia.", 3),
                ("Before the court is the Department of Homeland Security’s "
                 "request to stay the district court’s vacatur.", 0)):
            with self.subTest(bench=bench):
                self.assertEqual(bench_size(bench), judges)
                self.assertFalse(decided_en_banc([bench], panel_court=True))

    def test_a_bench_behind_the_reporter_s_page_or_the_counsel(self):
        self.assertEqual(bench_size(
            "*292 Before CLARK, Chief Judge, and HINCKS and LUMBARD, Circuit "
            "Judges."), 3)
        bench = ("*767 Before: SENTELLE, Chief Judge, and GINSBURG, "
                 "HENDERSON, ROGERS, TATEL, GARLAND, BROWN, GRIFFITH, and "
                 "KAVANAUGH, Circuit Judges.")
        self.assertEqual(bench_size(bench), 9)
        self.assertTrue(decided_en_banc([bench], panel_court=True))
        # Counsel can push the bench well past the front matter's first
        # lines; it is still read for its size…
        front = ["United States Court of Appeals, Fifth Circuit.",
                 "Argued May 1, 2023."]
        self.assertTrue(decided_en_banc(front, benches=[
            "Counsel for appellant.", "Counsel for appellee.", bench],
            panel_court=True))
        # …but nothing else so far in counts against the decision.
        self.assertTrue(decided_en_banc(front, benches=[
            "The Ninth Circuit denied rehearing en banc.", bench],
            panel_court=True))

    def test_a_state_supreme_court_sits_whole(self):
        for court, bench in (
                ("Supreme Court of Pennsylvania.",
                 "*30 BEFORE: CASTILLE, C.J., SAYLOR, EAKIN, BAER, TODD, "
                 "McCAFFERY, ORIE MELVIN, JJ."),
                ("Supreme Judicial Court of Massachusetts, Suffolk.",
                 "Present: Marshall, C.J., Greaney, Ireland, Spina, Cowin, "
                 "Sosman, & Cordy, JJ."),
                ("Supreme Court of Alaska.",
                 "Before: Winfree, Chief Justice, and Maassen, Carney, "
                 "Borghesan, and Henderson, Justices."),
                # The Appellate Division sits five to a panel.
                ("Appellate Division of the Supreme Court of New York, "
                 "Fourth Department.",
                 "Present — Smith, J.P., Centra, Fahey, Peradotto and Pine, "
                 "JJ.")):
            with self.subTest(court=court):
                self.assertGreater(bench_size(bench), 3)
                self.assertFalse(decided_en_banc([court, bench],
                                                 benches=[bench]))

    def test_on_petition_for_rehearing_en_banc_is_the_full_court(self):
        # The D.C. Circuit heads its en banc decisions so: PHH Corp. v.
        # CFPB, 881 F.3d 75 (2018), had been left unmarked.
        front = ["United States Court of Appeals, District of Columbia "
                 "Circuit.", "Argued May 24, 2017.",
                 "On Petition for Rehearing En Banc.",
                 "*77 Before: Garland[*], Chief Judge, Henderson, Rogers, "
                 "Tatel, Brown[**], Griffith, Kavanaugh, Srinivasan, Millett, "
                 "Pillard, Wilkins, and Katsas[*], Circuit Judges and "
                 "Randolph, Senior Circuit Judge."]
        self.assertTrue(decided_en_banc(front, panel_court=True))
        # An order denying the petition says so in words of its own.
        self.assertFalse(decided_en_banc(
            front[:1] + ["On Petition for Rehearing En Banc."] + front[3:]
            + ["Upon consideration of the petition for rehearing en banc, "
               "it is ORDERED that the petition be denied."],
            panel_court=True))

    def test_not_a_rehearing_en_banc_denied_nor_granted(self):
        whole = ("Before WOOD, Chief Judge, and EASTERBROOK, ROVNER, SYKES, "
                 "HAMILTON, BRENNAN, SCUDDER, ST. EVE, KIRSCH, and "
                 "JACKSON-AKIWUMI, Circuit Judges.")
        for front, openings in (
                (["Argued May 1, 1987.", "Decided August 27, 1987.",
                  "Rehearing and Rehearing En Banc Denied November 16, "
                  "1987."], ()),
                (["As Amended on Denial of Rehearing and Rehearing En Banc "
                  "June 13, 2012."], ()),
                (["Rehearing and Suggestion for Rehearing En Banc Denied "
                  "April 25, 1996."], ()),
                # The order denying it, with the whole court on its bench.
                (["On Petition for Rehearing and Rehearing En Banc.", whole],
                 ()),
                ([whole, "ORDER"],
                 ("WOOD, Circuit Judge, with whom ROVNER, HAMILTON, ST. EVE "
                  "and JACKSON-AKIWUMI, Circuit Judges, join, dissenting "
                  "from the denial of rehearing en banc.",)),
                # A panel opinion later vacated for rehearing en banc says
                # nothing of its own hearing.
                (["Argued May 5, 2023.", "Rehearing En Banc Granted, "
                  "Opinion Vacated July 1, 2023.",
                  "Before SMITH, JONES, and DUNCAN, Circuit Judges."], ())):
            with self.subTest(front=front[0][:40]):
                self.assertFalse(
                    decided_en_banc(front, openings, panel_court=True))

    def test_nor_a_court_named_en_banc(self):
        # Washington's and Colorado's supreme courts sit en banc in every
        # case, and say so in their name.
        for front in (["The Supreme Court of Washington, En Banc."],
                      ["Supreme Court of Colorado.", "En banc."]):
            with self.subTest(front=front):
                self.assertFalse(decided_en_banc(front))

    def test_nor_an_opinion_that_only_discusses_one(self):
        prose = ("Rahimi filed a petition for rehearing en banc; while that "
                 "petition was pending, the Supreme Court decided Bruen. The "
                 "prior panel withdrew its opinion. " * 4)
        self.assertFalse(decided_en_banc(
            ["Before JONES, HO, and WILSON, Circuit Judges.", prose],
            panel_court=True))


class ReporterAndDecisionDateTests(unittest.TestCase):
    def test_early_scotus_uses_modern_and_nominative_reporters(self):
        examples = [
            ("3 U.S. 199", "3 Dall. 199", "3 U.S. (3 Dall.) 199"),
            ("10 U.S. 87", "6 Cranch 87", "10 U.S. (6 Cranch) 87"),
            ("23 U.S. 66", "10 Wheat. 66", "23 U.S. (10 Wheat.) 66"),
            ("36 U.S. 420", "11 Pet. 420", "36 U.S. (11 Pet.) 420"),
        ]
        for modern, nominative, expected in examples:
            with self.subTest(modern=modern):
                self.assertEqual(
                    nominative_display_cite(modern, [modern, nominative]),
                    expected,
                )

    def test_early_scotus_window_title_does_not_repeat_combined_reporters(self):
        win = citation({
            "name": "Stuart v. Laird",
            "cite": "5 U.S. 299",
            "display_cite": "5 U.S. (1 Cranch) 299",
            "court": "",
            "year": "1803",
            "omit_parenthetical": "",
        }, header_cites=["5 U.S. 299", "1 Cranch 299"],
            item={"citation": ["5 U.S. 299", "1 Cranch 299"]})

        self.assertEqual(
            win.title(),
            "Stuart v. Laird, 5 U.S. (1 Cranch) 299 (1803)",
        )

    def test_early_scotus_window_title_keeps_parallels_without_combined_cite(self):
        win = citation({
            "name": "Stuart v. Laird",
            "cite": "5 U.S. 299",
            "display_cite": "5 U.S. 299",
            "court": "",
            "year": "1803",
            "omit_parenthetical": "",
        }, header_cites=["1 Cranch 299"])

        self.assertEqual(
            win.title(),
            "Stuart v. Laird, 5 U.S. 299, 1 Cranch 299 (1803)",
        )

    def test_scotus_header_year_beats_rehearing_date(self):
        item = {
            "case_name": "Korematsu v. United States",
            "citation": ["323 U.S. 214"],
            "court_id": "scotus",
            "date_filed": "1945-02-26",
        }
        blocks = [
            Block("center", [Span("Korematsu v. United States")]),
            Block("center", [Span("323 U.S. 214 (1944)")]),
            Block("para", [Span("MR. JUSTICE BLACK delivered the opinion.")]),
        ]

        bb = read_facts(blocks, item)

        self.assertEqual(bb["year"], "1944")

    def test_star_page_and_sct_page_numbers_are_not_years(self):
        # Cedar Point Nursery v. Hassid, 141 S. Ct. 2063 (2021): the header
        # ends with the star marker "*2066 Syllabus", and S. Ct. page
        # numbers (1600-2099) are indistinguishable from years — the
        # parenthesized year next to the citation controls.
        item = {}
        blocks = [
            Block("center", [Span("141 S.Ct. 2063 (2021)")]),
            Block("center", [Span("594 U.S. 139")]),
            Block("center", [Span("CEDAR POINT NURSERY v. Victoria HASSID")]),
            Block("center", [Span("Decided June 23, 2021.")]),
            Block("heading", [Span("*2066 ", pagenum=True), Span("Syllabus")]),
            Block("para", [Span("CHIEF JUSTICE ROBERTS delivered the "
                                "opinion of the Court.")]),
        ]

        bb = read_facts(blocks, item)

        self.assertEqual(bb["year"], "2021")

    def test_body_heading_dates_do_not_supply_the_year(self):
        # United States v. Thomas, 818 F.3d 1230 (11th Cir. 2016): section
        # headings ("A. December 20, 2013 Suppression Hearing") fall inside
        # the first blocks and must not beat the citation's own year.
        item = {}
        blocks = [
            Block("center", [Span("818 F.3d 1230 (2016)")]),
            Block("center", [Span("UNITED STATES v. Eric THOMAS")]),
            Block("center", [Span("United States Court of Appeals, "
                                  "Eleventh Circuit.")]),
            Block("heading", [Span("A. December 20, 2013 Suppression "
                                   "Hearing")]),
            Block("para", [Span("WILSON, Circuit Judge:")]),
        ]

        bb = read_facts(blocks, item)

        self.assertEqual(bb["year"], "2016")

    def test_without_stars_the_regional_reporter_is_cited(self):
        item = {
            "case_name": "People v. Aaron",
            "citation": ["299 N.W.2d 304"],
            "court_id": "mich",
            "date_filed": "1980-11-24",
        }
        blocks = [
            Block("center", [Span("People v. Aaron")]),
            Block("center", [Span("299 N.W.2d 304, 409 Mich. 672")]),
            Block("para", [Span("The Court holds as follows.")]),
        ]

        bb = read_facts(blocks, item)

        self.assertEqual(bb["display_cite"], "299 N.W.2d 304")
        self.assertEqual(bb["court"], "Mich.")

    def test_the_court_is_the_cited_reporters(self):
        def bb_for(cites, court_id, header):
            item = {"case_name": "Osborne v. Atlantic Ice & Coal Co.",
                         "citation": cites, "court_id": court_id,
                         "date_filed": "1935-01-30"}
            blocks = [
                Block("center", [Span("Osborne v. Atlantic Ice & Coal Co.")]),
                Block("center", [Span(header)]),
                Block("para", [Span("The Court holds as follows.")])]
            return read_facts(blocks, item)
        bb = bb_for(["177 S.E. 796"], "nc", "177 S.E. 796, 207 N.C. 545")
        self.assertEqual((bb["display_cite"], bb["court"]),
                         ("177 S.E. 796", "N.C."))
        bb = bb_for(["207 N.C. 545"], "nc", "207 N.C. 545")
        self.assertEqual((bb["display_cite"], bb["court"]),
                         ("207 N.C. 545", ""))
        bb = bb_for(["564 S.E.2d 324"], "scctapp",
                    "564 S.E.2d 324, 350 S.C. 7")
        self.assertEqual((bb["display_cite"], bb["court"]),
                         ("564 S.E.2d 324", "S.C. Ct. App."))


class ReporterConveysCourtTests(unittest.TestCase):
    """Rule 10.4(b): the date parenthetical leaves out the jurisdiction and
    the court wherever the reporter's title conveys them — though its
    abbreviation may not spell them out."""

    def paren(self, cite, court_id):
        from cite_forms import court_for_paren
        return court_for_paren(cite, court_id, "")

    def check(self, court_id, *pairs):
        for cite, want in pairs:
            with self.subTest(cite=cite, court=court_id):
                self.assertEqual(self.paren(cite, court_id), want)

    def test_the_appellate_divisions_own_reports_name_it(self):
        self.check("nyappdiv",
                   ("154 A.D. 413", ""), ("154 App. Div. 413", ""),
                   ("100 A.D.2d 5", ""), ("100 A.D.3d 5", ""),
                   # The New York Supplement names only the state.
                   ("139 N.Y.S. 277", "App. Div."))

    def test_the_miscellaneous_reports_name_new_york(self):
        self.check("nysupct", ("50 Misc. 2d 5", "Sup. Ct."),
                   ("10 Johns. 263", "N.Y. Sup. Ct."))
        self.check("nycivct", ("50 Misc. 3d 5", "Civ. Ct."))
        self.check("nyappterm", ("50 Misc. 2d 5", "App. Term"))
        self.check("nysurct", ("50 Misc. 5", "Sur. Ct."))

    def test_the_superior_court_reports_leave_the_division(self):
        self.check("njsuperctappdiv", ("100 N.J. Super. 5", "App. Div."),
                   ("100 A.2d 5", "N.J. Super. Ct. App. Div."))
        self.check("njsuperctlawdiv", ("100 N.J. Super. 5", "Law Div."))
        self.check("njsuperctchdiv", ("100 N.J. Super. 5", "Ch. Div."))

    def test_the_criminal_appeals_reports_name_their_courts(self):
        self.check("texcrimapp", ("140 Tex. Crim. 3", ""),
                   ("140 Tex. Cr. R. 3", ""),
                   ("100 S.W.2d 5", "Tex. Crim. App."))
        self.check("oklacrimapp", ("120 Okla. Crim. 5", ""),
                   ("120 Okl. Cr. 5", ""))

    def test_other_reporters_named_for_their_courts(self):
        self.check("calappdeptsuper", ("123 Cal. App. 4th Supp. 1", ""))
        self.check("cadc", ("54 App. D.C. 46", ""),
                   ("100 U.S. App. D.C. 5", ""), ("293 F. 1013", "D.C. Cir."))

    def test_a_reporter_in_the_courts_own_spelling(self):
        self.check("wash", ("104 Wn.2d 677", ""), ("100 P.2d 5", "Wash."))
        self.check("washctapp", ("50 Wn. App. 5", ""))
        self.check("pacommwct", ("100 Pa. Cmwlth. 5", ""))

    def test_the_highest_court_needs_no_name_beside_its_states_reporter(self):
        self.check("ny", ("400 N.Y.S.2d 5", ""), ("100 N.E. 5", "N.Y."),
                   ("50 N.Y.2d 5", ""))
        self.check("cal", ("75 Cal. Rptr. 2d 1", ""), ("100 P.3d 5", "Cal."))

    def test_the_bluebook_line_for_an_appellate_division_case(self):
        item = {"caseName": "People ex rel. Darling v. Warden of City Prison",
                "citation": ["154 A.D. 413", "139 N.Y.S. 277"],
                "dateFiled": "1913-01-11", "court_id": "nyappdiv"}
        self.assertEqual(
            bluebook_display_name(item),
            "People ex rel. Darling v. Warden of City Prison, "
            "154 App. Div. 413 (1913)")

    def test_the_text_window_cites_the_reporter_the_bluebook_way(self):
        item = {
            "case_name": "People ex rel. Darling v. Warden of City Prison",
            "citation": ["154 A.D. 413", "139 N.Y.S. 277"],
            "court_id": "nyappdiv",
            "date_filed": "1913-01-11",
        }
        blocks = [
            Block("center", [Span("154 A.D. 413 (1913)")]),
            Block("center", [Span("THE PEOPLE ex rel. DARLING v. WARDEN")]),
            Block("para", [Span("The writ "), Span("*414", pagenum=True),
                           Span(" is dismissed.")]),
        ]

        bb = read_facts(blocks, item)

        self.assertEqual((bb["display_cite"], bb["court"], bb["year"]),
                         ("154 App. Div. 413", "", "1913"))
        # The courts' spelling is the same citation, not a parallel one.
        self.assertEqual(
            citation(bb, header_cites=["154 A.D. 413", "139 N.Y.S. 277"],
                     item=item).title(),
            f"{bb['name']}, 154 App. Div. 413, 139 N.Y.S. 277 (1913)")


class StateCourtPartyTests(unittest.TestCase):
    """Rule 10.2.1(f): "State of," "Commonwealth of," and "People of" drop out
    of a party name, leaving the state's name — except when the citation is to
    a decision of that state's own courts, where the designation is what
    survives instead."""

    # The caption as static.case.law prints it (254 N.Y. 192).
    ZACKOWITZ = ("The People of the State of New York, Respondent, "
                 "v. Joseph Zackowitz, Appellant.")

    def test_state_high_court_keeps_the_people(self):
        self.assertEqual(
            abbreviate_case_name(self.ZACKOWITZ, court_state="new york"),
            "People v. Zackowitz",
        )

    def test_another_courts_citation_names_the_state(self):
        # People of the State of New York v. Tanella, 374 F.3d 141 (2d Cir.
        # 2004) — a federal court, so the state is named.
        self.assertEqual(
            abbreviate_case_name(
                "People of the State of New York v. Tanella"),
            "New York v. Tanella",
        )

    def test_state_and_commonwealth_designations(self):
        self.assertEqual(
            abbreviate_case_name("State of Washington v. Glucksberg",
                                 court_state="washington"),
            "State v. Glucksberg",
        )
        self.assertEqual(
            abbreviate_case_name("Commonwealth of Massachusetts v. John Smith",
                                 court_state="massachusetts"),
            "Commonwealth v. Smith",
        )

    def test_designation_survives_a_relator_clause(self):
        self.assertEqual(
            abbreviate_case_name(
                "People of the State of New York ex rel. Spitzer v. Grasso",
                court_state="new york"),
            "People ex rel. Spitzer v. Grasso",
        )

    def test_abbreviation_is_idempotent_and_state_spelling_agnostic(self):
        once = abbreviate_case_name(self.ZACKOWITZ, court_state="N.Y.")
        self.assertEqual(once, "People v. Zackowitz")
        self.assertEqual(
            abbreviate_case_name(once, court_state="new york"), once)

    def test_court_resolves_from_an_id_or_a_name(self):
        for court_id, court_name in (
            ("ny", ""),                              # CourtListener id
            ("ny-app-div", ""),                      # CAP's hyphenated slug
            ("", "N.Y."),                            # CAP name_abbreviation
            ("", "Court of Appeals of New York"),    # CourtListener name
        ):
            with self.subTest(court_id=court_id, court_name=court_name):
                self.assertEqual(
                    state_of_court(court_id, court_name), "new york")

    def test_a_federal_court_sitting_in_the_state_is_not_its_court(self):
        for court_id, court_name in (
            ("nysd", "United States District Court, S.D. New York"),
            ("ca2", "United States Court of Appeals for the Second Circuit"),
            ("scotus", "Supreme Court of the United States"),
            ("", ""),
        ):
            with self.subTest(court_id=court_id, court_name=court_name):
                self.assertEqual(state_of_court(court_id, court_name), "")

    def test_case_law_caption_cites_as_people_in_the_reader(self):
        # The whole path the reader runs for a static.case.law opinion: the
        # caption comes off the head matter, the court off CAP's metadata.
        item = {
            "caseName": "",
            "citation": ["254 N.Y. 192"],
            "court": "N.Y.",
            "court_id": "ny",
            "dateFiled": "1930-07-08",
        }
        blocks = [
            Block("center", [Span(self.ZACKOWITZ)]),
            Block("center", [Span("(Argued June 9, 1930; "
                                  "decided July 8, 1930.)")]),
            Block("para", [Span("Cardozo, Ch. J.")]),
            Block("para", [Span("On November 10, 1929, shortly after "
                                "midnight, the defendant in Kings county "
                                "shot Frank Coppola and killed him.")]),
        ]

        bb = read_facts(blocks, item)

        self.assertEqual(bb["name"], "People v. Zackowitz")
        self.assertEqual(bb["cite"], "254 N.Y. 192")
        self.assertEqual(bb["year"], "1930")


class NominativeCitationSearchTests(unittest.TestCase):
    def test_search_variants_preserve_caption_and_pincite(self):
        self.assertEqual(
            citation_search_variants(
                "Stuart v. Laird, 1 Cranch 299, 301"
            ),
            (
                "Stuart v. Laird, 1 Cranch 299, 301",
                "Stuart v. Laird, 5 U.S. 299, 301",
            ),
        )
        self.assertEqual(
            citation_search_variants("8 Wall 168"),
            ("8 Wall 168", "75 U.S. 168"),
        )

    def test_ordinary_citation_does_not_gain_an_alias(self):
        self.assertEqual(
            citation_search_variants("410 U.S. 113"),
            ("410 U.S. 113",),
        )

    def test_washington_reporter_aliases_expand_in_both_directions(self):
        self.assertEqual(
            citation_search_variants("81 Wn. 2d 788"),
            ("81 Wn. 2d 788", "81 Wash. 2d 788"),
        )
        self.assertEqual(
            citation_search_variants("81 Wash. 2d 788"),
            ("81 Wash. 2d 788", "81 Wn. 2d 788"),
        )
        self.assertEqual(
            citation_search_variants(
                "Example v. State, 81 Wash 2d 788, 791"
            ),
            (
                "Example v. State, 81 Wash 2d 788, 791",
                "Example v. State, 81 Wash. 2d 788, 791",
                "Example v. State, 81 Wn. 2d 788, 791",
            ),
        )

    def test_federal_reporter_aliases_expand_in_both_directions(self):
        self.assertEqual(
            citation_search_variants("18 F. Cas. 9"),
            ("18 F. Cas. 9", "18 Fed. Cas. 9"),
        )
        self.assertEqual(
            citation_search_variants("18 Fed. Cas. 9"),
            ("18 Fed. Cas. 9", "18 F. Cas. 9"),
        )
        self.assertEqual(
            citation_search_variants("35 Fed. Rep. 665"),
            ("35 Fed. Rep. 665", "35 F. 665"),
        )
        self.assertEqual(
            citation_search_variants("514 Fed. Appx. 210"),
            ("514 Fed. Appx. 210", "514 F. App'x 210"),
        )

    def test_courtlistener_retries_us_reports_alias_only_after_miss(self):
        client = Mock()
        client.lookup_citation.side_effect = [
            [],
            [{
                "status": 200,
                "clusters": [{
                    "id": 75,
                    "case_name": "The Case",
                    "citations": ["75 U.S. 168"],
                    "court_id": "scotus",
                }],
            }],
        ]

        item = cl_item_for_citation(client, "8 Wall 168")

        self.assertEqual(item["cluster_id"], 75)
        self.assertEqual(
            client.lookup_citation.call_args_list,
            [call("8 Wall 168"), call("75 U.S. 168")],
        )

    def test_courtlistener_retries_federal_cases_alias_only_after_miss(self):
        client = Mock()
        client.lookup_citation.side_effect = [
            [],
            [{
                "status": 200,
                "clusters": [{
                    "id": 18,
                    "case_name": "The Nestor",
                    "citations": ["18 F. Cas. 9"],
                    "court_id": "circtdme",
                }],
            }],
        ]

        item = cl_item_for_citation(client, "18 Fed. Cas. 9")

        self.assertEqual(item["cluster_id"], 18)
        self.assertEqual(
            client.lookup_citation.call_args_list,
            [call("18 Fed. Cas. 9"), call("18 F. Cas. 9")],
        )

    def test_courtlistener_keeps_successful_typed_citation_authoritative(self):
        client = Mock()
        client.lookup_citation.return_value = [{
            "status": 200,
            "clusters": [{
                "id": 8,
                "case_name": "Different Cranch Case",
                "citations": ["1 Cranch 299"],
                "court_id": "cadc",
            }],
        }]

        item = cl_item_for_citation(client, "1 Cranch 299")

        self.assertEqual(item["cluster_id"], 8)
        client.lookup_citation.assert_called_once_with("1 Cranch 299")

    def test_same_reporter_page_is_disambiguated_by_case_name(self):
        client = Mock()
        client.lookup_citation.return_value = [{
            "status": 300,
            "clusters": [
                {
                    "id": 1917,
                    "case_name": "In re Cooper",
                    "citations": ["243 F. 797"],
                    "court_id": "mad",
                },
                {
                    "id": 1916,
                    "case_name": "The Buena Ventura",
                    "citations": ["243 F. 797"],
                    "court_id": "nysd",
                },
            ],
        }]

        item = cl_item_for_citation(
            client, "243 F. 797", name="The Buena Ventura",
        )

        self.assertEqual(item["cluster_id"], 1916)
        self.assertEqual(item["caseName"], "The Buena Ventura")

    def test_exact_name_breaks_tie_between_two_acceptable_name_matches(self):
        client = Mock()
        client.lookup_citation.return_value = [{
            "status": 300,
            "clusters": [
                {
                    "id": 2,
                    "case_name": "The Buena Ventura Shipping Co.",
                    "citations": ["243 F. 797"],
                },
                {
                    "id": 1,
                    "case_name": "The Buena Ventura",
                    "citations": ["243 F. 797"],
                },
            ],
        }]

        item = cl_item_for_citation(
            client, "243 F. 797", name="The Buena Ventura",
        )

        self.assertEqual(item["cluster_id"], 1)

    @staticmethod
    def _orders_client():
        # 498 U.S. 807 grants certiorari in eleven cases, and CourtListener
        # answers 300 with all of them, most twice (four records shown).
        client = Mock()
        client.lookup_citation.return_value = [{"status": 300, "clusters": [
            {"id": 9099744, "case_name": "Carnival Cruise Lines, Inc. v. Shute",
             "citations": ["498 U.S. 807"]},
            {"id": 9099743, "case_name": "Carnival Cruise Lines, Inc. v. Shute",
             "citations": ["498 U.S. 807", "111 S. Ct. 39"]},
            {"id": 9099738, "case_name": "California v. Acevedo",
             "citations": ["498 U.S. 807"]},
            {"id": 9099737, "case_name": "California v. Acevedo",
             "citations": ["498 U.S. 807", "111 S. Ct. 39"]},
        ]}]
        return client

    def test_a_page_of_orders_with_no_name_is_not_guessed(self):
        # Acevedo's "We granted certiorari, 498 U. S. 807" opened Carnival
        # Cruise Lines, CourtListener's first record for the page.
        client = self._orders_client()
        self.assertIsNone(cl_item_for_citation(client, "498 U.S. 807"))
        client.search.assert_not_called()   # nor guessed by full-text search

    def test_a_name_picks_its_order_off_the_page(self):
        item = cl_item_for_citation(
            self._orders_client(), "498 U.S. 807",
            name="California v. Acevedo")
        self.assertEqual(item["cluster_id"], 9099737)   # the fuller record

    def test_two_records_of_one_case_are_no_choice(self):
        client = Mock()
        client.lookup_citation.return_value = [{"status": 300, "clusters": [
            {"id": 1, "case_name": "Carnival Cruise Lines, Inc. v. Shute",
             "citations": ["498 U.S. 807"]},
            {"id": 2, "case_name": "Carnival Cruise Lines v. Shute",
             "citations": ["498 U.S. 807", "111 S. Ct. 39"]},
        ]}]
        self.assertEqual(
            cl_item_for_citation(client, "498 U.S. 807")["cluster_id"], 2)

    def test_highlighted_text_supplies_name_to_ambiguous_cite_dispatch(self):
        self.assertEqual(
            citation_link_name(
                "The Buena Ventura, 243 F. 797, 799 (S.D.N.Y. 1916)",
                "243 F. 797",
            ),
            "The Buena Ventura",
        )
        app = Mock()
        parent = Mock()
        client = object()
        app.scholar_fetcher.return_value = None
        app.get_client.return_value = client
        app._token_var.get.return_value = "token"
        app.open_cited_text.return_value = True

        class ImmediateThread:
            def __init__(self, *, target, daemon):
                self.target = target

            def start(self):
                self.target()

        with patch("courtlistener_gui.threading.Thread", ImmediateThread):
            follow_citation(
                app,
                parent,
                ("cite", "243 F. 797@799"),
                snippet=(
                    "The Buena Ventura, 243 F. 797, 799 "
                    "(S.D.N.Y. 1916)"
                ),
                as_text=True,
            )

        app.open_cited_text.assert_called_once_with(
            "The Buena Ventura",
            "243 F. 797",
            "799",
            None,
            client,
            prefetch_pdf=True,
            view_parent=parent,
        )

    def test_opinion_text_click_preserves_highlighted_case_name(self):
        following = follower()      # no scan, and no Google Scholar
        following.seek_elsewhere = Mock()
        words = "The Buena Ventura, 243 F. 797, 799 (S.D.N.Y. 1916)"

        following.follow(
            one_link(("cite", "243 F. 797@799"), words), "lnk1")

        following.seek_elsewhere.assert_called_once_with(
            Cited("243 F. 797", "799", "The Buena Ventura", words=words))

    def test_direct_lookup_retries_us_reports_alias_after_scholar_miss(self):
        win = object.__new__(CourtListenerGUI)
        win.root = object()
        win.post_root = Mock()
        fetcher = Mock()
        fetcher.fetch_by_citation.side_effect = [None, ("url", "html")]

        self.assertTrue(
            win.open_cited_text("", "8 Wall 168", "", fetcher, None)
        )
        self.assertEqual(
            fetcher.fetch_by_citation.call_args_list,
            [call("8 Wall 168", case_name="", year=""),
             call("75 U.S. 168", case_name="", year="")],
        )

    def test_federal_cases_go_to_static_case_law_first(self):
        # Google Scholar finds hardly any Federal Cases by citation; asking it
        # first cost sixteen seconds before static.case.law answered.
        win = object.__new__(CourtListenerGUI)
        win.root = object()
        win.post_root = Mock()
        fetcher = Mock()
        with patch("source_texts.case_law_text_source",
                   return_value=Mock(
                       item={}, parts=[], blocks=[])) as by_cite:
            self.assertTrue(win.open_cited_text(
                "Ex parte Merryman", "17 F. Cas. 144", "", fetcher, None))
        by_cite.assert_called_once_with(["17 F. Cas. 144"], "Ex parte Merryman",
                                        "")
        fetcher.fetch_by_citation.assert_not_called()
        win.post_root.assert_called_once()

    def test_so_do_federal_decisions_older_than_scholar_s(self):
        # Loeb v. Eastman Kodak Co., 183 F. 704 (3d Cir. 1910): Scholar's
        # copies of the lower federal courts' decisions begin in 1923.
        win = object.__new__(CourtListenerGUI)
        win.root = object()
        win.post_root = Mock()
        fetcher = Mock()
        with patch("source_texts.case_law_text_source",
                   return_value=Mock(
                       item={}, parts=[], blocks=[])) as by_cite:
            self.assertTrue(win.open_cited_text(
                "Loeb v. Eastman Kodak Co.", "183 F. 704", "", fetcher, None,
                year="1910"))
        by_cite.assert_called_once_with(["183 F. 704"],
                                        "Loeb v. Eastman Kodak Co.", "1910")
        fetcher.fetch_by_citation.assert_not_called()

    def test_direct_lookup_retries_federal_cases_alias_after_scholar_miss(self):
        # static.case.law without the case: Scholar under both spellings.
        win = object.__new__(CourtListenerGUI)
        win.root = object()
        win.post_root = Mock()
        fetcher = Mock()
        fetcher.fetch_by_citation.side_effect = [None, ("url", "html")]

        with patch("source_texts.case_law_text_source",
                   return_value=None):
            self.assertTrue(
                win.open_cited_text("", "18 Fed. Cas. 9", "", fetcher, None)
            )
        self.assertEqual(
            fetcher.fetch_by_citation.call_args_list,
            [call("18 Fed. Cas. 9", case_name="", year=""),
             call("18 F. Cas. 9", case_name="", year="")],
        )


class CopyWithCitationTests(unittest.TestCase):
    class DumpText:
        def __init__(self, before="words ", after=" remain"):
            self.before = before
            self.after = after

        @staticmethod
        def tag_names(_start):
            return ()

        def dump(self, _start, _end, **_kwargs):
            return [
                ("text", self.before, "1.0"),
                ("tagon", "pagenum", "1.6"),
                ("text", "*123", "1.6"),
                ("tagoff", "pagenum", "1.10"),
                ("text", self.after, "1.10"),
            ]

    def test_omitted_pagination_collapses_two_surrounding_spaces(self):
        txt = self.DumpText()

        plain = plain_without_layout_chars(
            txt, "1.0", "end", omit_tags={"pagenum"},
        )
        rtf = dump_to_rtf(txt, "1.0", "end", omit_tags={"pagenum"})

        self.assertEqual(plain, "words remain")
        self.assertIn("words remain", rtf)
        self.assertNotIn("words  remain", rtf)

    def test_omitted_pagination_does_not_invent_or_remove_one_sided_space(self):
        cases = (
            ("words ", "remain", "words remain"),
            ("words", " remain", "words remain"),
            ("words", "remain", "wordsremain"),
        )
        for before, after, expected in cases:
            with self.subTest(before=before, after=after):
                txt = self.DumpText(before, after)
                self.assertEqual(
                    plain_without_layout_chars(
                        txt, "1.0", "end", omit_tags={"pagenum"},
                    ),
                    expected,
                )

    def test_plain_copy_retains_pagination_and_its_original_spacing(self):
        txt = self.DumpText()

        self.assertEqual(
            plain_without_layout_chars(txt, "1.0", "end"),
            "words *123 remain",
        )


class OpinionDatabaseSpotlightTests(unittest.TestCase):
    class DB:
        def __init__(self, rows):
            self.rows = rows

        def search_names(self, _query, _limit):
            return list(self.rows)

        def find(self, _query):
            return list(self.rows)

        def get_by_scholar_id(self, sid):
            return {"text": f"The parties in saved opinion {sid}."}

    def test_saved_results_use_name_tier_then_court_and_cap_at_three(self):
        rows = [
            {"scholar_id": "1", "name": "ACME CORPORATION v. SMITH",
             "cite": "1 U.S. 1", "cites": ["1 U.S. 1"],
             "court": "ca9", "year": "2020", "url": "u1"},
            {"scholar_id": "2", "name": "Acme Corp. v. Smith",
             "cite": "2 U.S. 2", "cites": ["2 U.S. 2"],
             "court": "scotus", "year": "2019", "url": "u2"},
            {"scholar_id": "3", "name": "Acme Corp. v. Smith",
             "cite": "3 F.4th 3", "cites": ["3 F.4th 3"],
             "court": "ca2", "year": "2021", "url": "u3"},
            {"scholar_id": "4", "name": "Acme Corp. v. Smith",
             "cite": "4 F. Supp. 4", "cites": ["4 F. Supp. 4"],
             "court": "nysd", "year": "2024", "url": "u4"},
            {"scholar_id": "5", "name": "Acme Corp. v. Jones",
             "cite": "5 F.4th 5", "cites": ["5 F.4th 5"],
             "court": "ca1", "year": "2025", "url": "u5"},
        ]

        hits = opinion_db_spotlight_results(
            self.DB(rows), "Acme Corporation v. Smith", limit=3)

        self.assertEqual([h["scholar_id"] for h in hits], ["2", "3", "1"])
        self.assertTrue(all(h["name"] == "Acme Corp. v. Smith" for h in hits))

    def test_saved_results_honor_spotlight_court_hint(self):
        rows = [
            {"scholar_id": "9", "name": "Acme Corp. v. Smith",
             "cite": "9 F.4th 9", "cites": ["9 F.4th 9"],
             "court": "ca9", "year": "2024", "url": "u9"},
            {"scholar_id": "1", "name": "Acme Corp. v. Smith",
             "cite": "1 U.S. 1", "cites": ["1 U.S. 1"],
             "court": "scotus", "year": "2024", "url": "u1"},
        ]

        hits = opinion_db_spotlight_results(
            self.DB(rows), "Acme Corp. v. Smith (9th Cir. 2024)", limit=3)

        self.assertEqual([h["scholar_id"] for h in hits], ["9"])

    def test_a_common_party_only_match_is_dropped(self):
        # Only "United States" matches "Foo Industries v. United States" — the
        # distinctive party did not.  In the wide search this is a last-resort
        # filler; in Spotlight, where three rows sit beside live results, it is
        # noise and is dropped.
        rows = [
            {"scholar_id": "1", "name": "United States v. Wong Kim Ark",
             "cite": "1 U.S. 1", "cites": ["1 U.S. 1"],
             "court": "scotus", "year": "1898", "url": "u1"},
            {"scholar_id": "2", "name": "Massachusetts v. EPA",
             "cite": "2 U.S. 2", "cites": ["2 U.S. 2"],
             "court": "scotus", "year": "2007", "url": "u2"},
        ]
        hits = opinion_db_spotlight_results(
            self.DB(rows), "Foo Industries v. United States", limit=3)
        self.assertEqual(hits, [])

    def test_a_state_only_match_is_dropped(self):
        rows = [
            {"scholar_id": "1", "name": "Arizona v. Gant",
             "cite": "1 U.S. 1", "cites": ["1 U.S. 1"],
             "court": "scotus", "year": "2009", "url": "u1"},
        ]
        hits = opinion_db_spotlight_results(
            self.DB(rows), "Miranda v. Arizona", limit=3)
        self.assertEqual(hits, [])

    def test_a_distinctive_one_party_match_still_shows(self):
        # "Carpenter" is distinctive, so a one-sided match on it is kept even
        # though the second party did not match.
        rows = [
            {"scholar_id": "1", "name": "Carpenter v. Koch",
             "cite": "1 U.S. 1", "cites": ["1 U.S. 1"],
             "court": "scotus", "year": "2018", "url": "u1"},
        ]
        hits = opinion_db_spotlight_results(
            self.DB(rows), "Carpenter v. United States", limit=3)
        self.assertEqual([h["scholar_id"] for h in hits], ["1"])

    def test_a_full_two_party_match_with_a_common_party_still_shows(self):
        # "United States" as one side of a genuine two-party match still counts
        # (tier 3) — this filter only drops matches on a common party *alone*.
        rows = [
            {"scholar_id": "1", "name": "United States v. Nixon",
             "cite": "1 U.S. 1", "cites": ["1 U.S. 1"],
             "court": "scotus", "year": "1974", "url": "u1"},
        ]
        hits = opinion_db_spotlight_results(
            self.DB(rows), "United States v. Nixon", limit=3)
        self.assertEqual([h["scholar_id"] for h in hits], ["1"])


class SpotlightCitationDetectionTests(unittest.TestCase):
    def test_early_federal_reporter_uses_shared_normalization(self):
        hit = only_case_cited("The Nestor, 1 Sumner, 73")

        self.assertIsNotNone(hit)
        self.assertEqual(hit[2], ("cite", "1 Sumn. 73"))

    def test_federal_cases_number_routes_to_special_opener(self):
        hit = only_case_cited(
            "Cole v. The Atlantic, Case No. 2,976"
        )

        self.assertIsNotNone(hit)
        kind, value = hit[2]
        self.assertEqual(kind, "fedcas")
        self.assertEqual(json.loads(value)["no"], "2976")

    def test_federal_cases_reporter_is_a_direct_case_action(self):
        hit = only_case_cited("The Nestor, 18 F. Cas. 9")

        self.assertIsNotNone(hit)
        self.assertEqual(hit[2], ("cite", "18 F. Cas. 9"))

    def test_multiple_case_citations_are_not_opened_arbitrarily(self):
        self.assertIsNone(
            only_case_cited("1 Sumner, 73; 35 Fed. Rep. 665")
        )


class ReporterEquivalenceTests(unittest.TestCase):
    def test_scholar_verification_accepts_equivalent_reporter_names(self):
        nestor = ScholarResult(
            "The Nestor, 18 F. Cas. 9", "https://example.test/nestor",
        )
        washington = ScholarResult(
            "Example v. State", "https://example.test/washington",
            source="81 Wn. 2d 788 (1973)",
        )

        self.assertTrue(bears_citation(nestor, "18 Fed. Cas. 9"))
        self.assertTrue(bears_citation(washington, "81 Wash. 2d 788"))

    def test_local_opinion_database_indexes_broad_reporters_and_aliases(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            db = OpinionDB(root / "opinions.jsonl", root / "opinions.db")
            try:
                for sid, name, cite in (
                    ("1", "The Nestor", "18 Fed. Cas. 9"),
                    ("2", "Example v. State", "81 Wn. 2d 788"),
                    ("3", "The Amos D. Carver", "35 Fed. Rep. 665"),
                    ("4", "Regional Example", "529 N.W.2d 155"),
                ):
                    self.assertTrue(db.add({
                        "scholar_id": sid,
                        "name": name,
                        "cites": [cite],
                        "parties": [],
                    }))

                self.assertEqual(
                    [hit["scholar_id"] for hit in db.find("18 F. Cas. 9")],
                    ["1"],
                )
                self.assertEqual(
                    [hit["scholar_id"]
                     for hit in db.find("81 Wash. 2d 788")],
                    ["2"],
                )
                self.assertEqual(
                    [hit["scholar_id"] for hit in db.find("35 F. 665")],
                    ["3"],
                )
                self.assertEqual(
                    [hit["scholar_id"] for hit in db.find("529 NW 2d 155")],
                    ["4"],
                )
            finally:
                db.close()

    def test_local_database_caption_extraction_uses_broad_detector(self):
        cites = _header_cites([
            Block("center", [Span("18 F. Cas. 9")]),
            Block("center", [Span("35 F. 665")]),
            Block("center", [Span("81 Wash. 2d 788")]),
        ])

        self.assertEqual(
            cites, ["18 F. Cas. 9", "35 F. 665", "81 Wash. 2d 788"],
        )

    def test_old_local_index_rebuild_recovers_cites_from_stored_html(self):
        html = (
            '<div id="gs_opinion"><center>THE NESTOR</center>'
            '<center>18 F. Cas. 9</center><p>The decree is affirmed.</p></div>'
        )
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            jsonl = root / "opinions.jsonl"
            index = root / "opinions.db"
            db = OpinionDB(jsonl, index)
            self.assertTrue(db.add({
                "scholar_id": "18",
                "name": "The Nestor",
                "cites": [],  # what the pre-v3 narrow extractor persisted
                "parties": ["nestor"],
                "html_gz": _gz_pack(html),
            }))
            # Simulate the stale v2 materialized index.  Reopening must notice
            # the version and rebuild from JSONL/the stored opinion HTML.
            db._db.execute("DELETE FROM citations")
            db._set_meta("schema_version", "2")
            db._db.commit()
            db.close()

            rebuilt = OpinionDB(jsonl, index)
            try:
                self.assertEqual(
                    [hit["scholar_id"]
                     for hit in rebuilt.find("18 Fed. Cas. 9")],
                    ["18"],
                )
            finally:
                rebuilt.close()


    def test_a_record_saved_without_a_name_is_named_from_its_caption(self):
        # In re Nielsen, 131 U.S. 176 (1889), was stored nameless: the
        # caption names a lone petitioner and no adversary.
        html = (
            '<div id="gs_opinion"><center><b>131 U.S. 176 (1889)</b></center>'
            '<center><h3 id="gsl_case_name">HANS NIELSEN, Petitioner.</h3>'
            '</center><center>Supreme Court of United States.</center>'
            '<p>The petitioner was convicted.</p></div>')
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            db = OpinionDB(root / "opinions.jsonl", root / "opinions.db")
            try:
                self.assertTrue(db.add({
                    "scholar_id": "131", "name": "", "parties": [],
                    "cites": ["131 U.S. 176"], "court": "scotus",
                    "html_gz": _gz_pack(html),
                }))
                self.assertEqual(
                    [hit["name"] for hit in db.search_names("Nielsen")],
                    ["In re Nielsen"])
            finally:
                db.close()

    def test_captions_the_light_reading_cannot_take(self):
        # In rem vessels, captions joined by "versus", a case's own name:
        # the database reads them as the opinion window does.  They had
        # been stored without a name.
        from opinion_db import extract_record
        for cite_line, caption, named in (
                ("189 U.S. 185 (1903)", "THE ROANOKE.", "The Roanoke"),
                ("175 U.S. 677 (1900)", "THE PAQUETE HABANA. THE LOLA.",
                 "The Paquete Habana"),
                ("3 U.S. 386 (1798)", "Calder et Wife versus Bull et Wife.",
                 "Calder v. Bull"),
                ("259 U.S. 20 (1922)", "CHILD LABOR TAX CASE.",
                 "Child Labor Tax Case"),
                ("24 U.S. 280 (1826)",
                 "CHIRAC and Others {VV] against REINICKER.",
                 "Chirac v. Reinicker")):
            with self.subTest(caption=caption):
                record = extract_record(
                    "https://scholar.google.com/scholar_case?case=1",
                    _scholar_page(cite_line, caption,
                                  "Supreme Court of United States."))
                self.assertEqual(record["name"], named)
        html = _scholar_page("189 U.S. 185 (1903)", "THE ROANOKE.",
                             "Supreme Court of United States.")
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            db = OpinionDB(root / "opinions.jsonl", root / "opinions.db")
            try:
                self.assertTrue(db.add({
                    "scholar_id": "189", "name": "", "parties": [],
                    "cites": ["189 U.S. 185"], "court": "scotus",
                    "html_gz": _gz_pack(html),
                }))
                self.assertEqual(
                    [hit["name"] for hit in db.search_names("Roanoke")],
                    ["The Roanoke"])
            finally:
                db.close()

    def test_the_caption_reader_needs_no_tkinter(self):
        # The database reads captions on worker threads and in builds
        # without Tk.
        import subprocess
        import sys
        out = subprocess.run(
            [sys.executable, "-c",
             "import sys, scholar_caption, opinion_db; "
             "print('tkinter' in sys.modules)"],
            capture_output=True, text=True,
            cwd=str(Path(__file__).resolve().parent))
        self.assertEqual(out.stdout.strip(), "False", out.stderr)

    def test_index_points_at_the_jsonl_instead_of_copying_opinions(self):
        # The index keeps only what search reads plus a byte offset into the
        # JSONL; the opinion itself is read back through that pointer.
        html = (
            '<div id="gs_opinion"><center>THE NESTOR</center>'
            '<center>18 F. Cas. 9</center><p>The decree is affirmed.</p></div>'
        )
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            jsonl = root / "opinions.jsonl"
            db = OpinionDB(jsonl, root / "opinions.db")
            try:
                for sid, name in (("1", "First Case"), ("18", "The Nestor")):
                    self.assertTrue(db.add({
                        "scholar_id": sid,
                        "name": name,
                        "cites": [],
                        "parties": [name.lower()],
                        "html_gz": _gz_pack(html),
                    }))

                columns = {
                    r[1] for r in
                    db._db.execute("PRAGMA table_info(opinions)").fetchall()
                }
                self.assertIn("line_offset", columns)
                self.assertNotIn("html", columns)   # no second copy of the corpus
                self.assertNotIn("text", columns)

                # The stored offset addresses that record's line in the JSONL.
                row = db._db.execute(
                    "SELECT line_offset, line_length FROM opinions "
                    "WHERE scholar_id='18'"
                ).fetchone()
                raw = jsonl.read_bytes()[
                    row["line_offset"]:row["line_offset"] + row["line_length"]
                ]
                self.assertEqual(
                    json.loads(raw.decode("utf-8"))["scholar_id"], "18",
                )

                # Reading an opinion still yields its HTML and plain text.
                rec = db.get_by_scholar_id("18")
                self.assertIn("The decree is affirmed.", rec["html"])
                self.assertIn("The decree is affirmed.", rec["text"])
                self.assertEqual(rec["name"], "The Nestor")
                self.assertIsNone(db.get_by_scholar_id("no-such-id"))
            finally:
                db.close()

    def test_index_from_an_older_schema_is_rebuilt_not_reused(self):
        # CREATE TABLE IF NOT EXISTS leaves an existing table's columns alone,
        # so an index written by an earlier release has to be dropped: reusing
        # it rejected every insert and left the database reporting 0 opinions.
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            jsonl = root / "opinions.jsonl"
            index = root / "opinions.db"
            jsonl.write_text(json.dumps({
                "scholar_id": "18",
                "name": "The Nestor",
                "cites": ["18 F. Cas. 9"],
                "parties": ["nestor"],
                "html_gz": _gz_pack("<p>The decree is affirmed.</p>"),
            }) + "\n", encoding="utf-8")

            # An index in the previous layout: the old html/text columns, no
            # line pointer, stamped with the schema before this one.
            legacy = sqlite3.connect(index)
            legacy.executescript(
                "CREATE TABLE opinions (scholar_id TEXT PRIMARY KEY, url TEXT,"
                " name TEXT, court TEXT, year TEXT, date_filed TEXT,"
                " html TEXT, text TEXT, cites_json TEXT, parties_json TEXT,"
                " added_at REAL, source TEXT);"
                "CREATE TABLE citations (scholar_id TEXT, vol INTEGER,"
                " reporter TEXT, page INTEGER, raw TEXT);"
                "CREATE TABLE parties (scholar_id TEXT, token TEXT);"
                "CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT);"
                "INSERT INTO meta VALUES ('schema_version', '3');"
            )
            legacy.commit()
            legacy.close()

            db = OpinionDB(jsonl, index)
            try:
                self.assertEqual(db.count(), 1)          # not 0
                columns = {
                    r[1] for r in
                    db._db.execute("PRAGMA table_info(opinions)").fetchall()
                }
                self.assertIn("line_offset", columns)
                self.assertNotIn("html", columns)
                self.assertIn("The decree is affirmed.",
                              db.get_by_scholar_id("18")["html"])
                # Storing a newly fetched opinion works after the upgrade.
                self.assertTrue(db.add({
                    "scholar_id": "19", "name": "Later Case",
                    "cites": ["1 U.S. 1"], "parties": ["later"],
                    "html_gz": _gz_pack("<p>Body.</p>"),
                }))
                self.assertEqual(
                    [h["scholar_id"] for h in db.find("1 U.S. 1")], ["19"],
                )
            finally:
                db.close()

    def test_stale_jsonl_pointer_is_recovered_by_scanning(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            db = OpinionDB(root / "opinions.jsonl", root / "opinions.db")
            try:
                db.add({
                    "scholar_id": "7",
                    "name": "Example",
                    "cites": [],
                    "parties": ["example"],
                    "html_gz": _gz_pack("<p>Body text.</p>"),
                })
                # A pointer left behind by an out-of-band rewrite must not
                # return the wrong opinion — it is re-found and healed.
                db._db.execute("UPDATE opinions SET line_offset=99999")
                db._db.commit()

                rec = db.get_by_scholar_id("7")
                self.assertIsNotNone(rec)
                self.assertIn("Body text.", rec["html"])
                healed = db._db.execute(
                    "SELECT line_offset FROM opinions WHERE scholar_id='7'"
                ).fetchone()
                self.assertEqual(healed["line_offset"], 0)
            finally:
                db.close()

    def test_caption_prefix_yields_the_header_citations(self):
        # Indexing expands only the caption, so a citation printed above the
        # opinion is still found without parsing the body.
        body = "<p>%s</p>" % ("padding text " * 4000)
        html = (
            '<div id="gs_opinion"><center>THE NESTOR</center>'
            '<center>18 F. Cas. 9</center>' + body + '</div>'
        )
        packed = _gz_pack(html)
        head = _gz_unpack_prefix(packed)

        self.assertLess(len(head), len(html))  # body never inflated
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            db = OpinionDB(root / "opinions.jsonl", root / "opinions.db")
            try:
                db.add({
                    "scholar_id": "18", "name": "The Nestor",
                    "cites": [], "parties": ["nestor"], "html_gz": packed,
                })
                self.assertEqual(
                    [h["scholar_id"] for h in db.find("18 Fed. Cas. 9")], ["18"],
                )
            finally:
                db.close()


class CaseLawSharedPageTests(unittest.TestCase):
    def test_federal_reporter_aliases_share_cap_slugs(self):
        self.assertEqual(
            static_case_law_url("18 F. Cas. 9"),
            "https://static.case.law/f-cas/18/case-pdfs/0009-01.pdf",
        )
        self.assertEqual(
            static_case_law_url("18 Fed. Cas. 9"),
            "https://static.case.law/f-cas/18/case-pdfs/0009-01.pdf",
        )
        self.assertEqual(
            static_case_law_url("35 Fed. Rep. 665"),
            "https://static.case.law/f/35/case-pdfs/0665-01.pdf",
        )
        self.assertEqual(
            static_case_law_url("514 Fed. Appx. 210"),
            "https://static.case.law/f-appx/514/case-pdfs/0210-01.pdf",
        )

    def test_initials_printed_apart_name_cap_s_folder(self):
        # The U.S. Reports print "142 N. E. 583"; CAP's folder is "ne", and
        # "n-e" was a 404 whenever CourtListener had no parallel cite to try.
        for cite, folder in (("142 N. E. 583", "ne/142"),
                             ("678 P. 2d 720", "p2d/678"),
                             ("559 S. W. 2d 704", "sw2d/559"),
                             ("500 U. S. 565", "us/500"),
                             ("216 Cal. App. 3d 586", "cal-app-3d/216"),
                             ("114 L. Ed. 2d 619", "l-ed-2d/114")):
            with self.subTest(cite=cite):
                self.assertIn(f"static.case.law/{folder}/case-pdfs/",
                              static_case_law_url(cite))

    def test_washington_text_cite_uses_cap_washington_reporter_slug(self):
        expected = (
            "https://static.case.law/wash-2d/81/"
            "case-pdfs/0788-01.pdf"
        )
        self.assertEqual(static_case_law_url("81 Wn. 2d 788"), expected)
        self.assertEqual(static_case_law_url("81 Wn 2d 788"), expected)
        self.assertEqual(static_case_law_url("81 Wash. 2d 788"), expected)
        self.assertEqual(
            static_case_law_url("12 Wn. App. 45"),
            "https://static.case.law/wash-app/12/case-pdfs/0045-01.pdf",
        )
        self.assertEqual(
            static_case_law_url("10 Wn. 25"),
            "https://static.case.law/wash/10/case-pdfs/0025-01.pdf",
        )

        session = Mock()
        session.head.side_effect = lambda url, **_kwargs: SimpleNamespace(
            status_code=200 if url == expected else 404,
        )
        with patch("web_session.anon_session", session):
            choices = case_law_pdf_choices_for_cites([
                "81 Wn. 2d 788", "81 Wash. 2d 788",
            ])

        self.assertEqual(len(choices), 1)
        self.assertEqual(choices[0].url, expected)

    def test_discovers_sequential_pdfs_and_reads_every_json_name(self):
        base = "https://static.case.law/f2d/100/case-pdfs/0123-01.pdf"
        session = Mock()

        def head(url, **_kwargs):
            return SimpleNamespace(
                status_code=200 if url.endswith(("-02.pdf", "-03.pdf")) else 404
            )

        def get(url, **_kwargs):
            suffix = url.rsplit("-", 1)[-1].split(".", 1)[0]
            names = {
                "01": "Alpha Corp. v. One",
                "02": "Beta Corp. v. Two",
                "03": "Gamma Corp. v. Three",
            }
            return SimpleNamespace(
                status_code=200,
                json=lambda: {"name_abbreviation": names[suffix]},
            )

        session.head.side_effect = head
        session.get.side_effect = get
        with patch("web_session.anon_session", session):
            opinions = case_law_page_opinions(base)

        self.assertEqual([o.name for o in opinions], [
            "Alpha Corp. v. One", "Beta Corp. v. Two", "Gamma Corp. v. Three",
        ])
        self.assertEqual(session.head.call_args_list[-1].args[0],
                         base.replace("-01.pdf", "-04.pdf"))
        self.assertEqual(session.get.call_count, 3)

    def test_source_case_name_selects_matching_sibling(self):
        opinions = [
            CaseLawPageOpinion("first.pdf", "first.json", "Alpha v. One"),
            CaseLawPageOpinion("second.pdf", "second.json", "Beta v. Two"),
        ]
        chosen = match_page_opinion(opinions, "Beta v. Two")
        self.assertIsNotNone(chosen)
        self.assertEqual(chosen.url, "second.pdf")


# static.case.law/johns/10/CasesMetadata.json, around the case cited in
# California v. Acevedo, 500 U.S. 565, 583 (Scalia, J.).  CAP's page labels
# run four ahead of the citations in this reprinted volume.
_JOHNS_10 = [
    {"name_abbreviation": "Sackrider v. M'Donald", "file_name": "0257-01",
     "citations": [{"cite": "10 Johns. 253"}]},
    {"name_abbreviation": "Spencer v. Southwick", "file_name": "0263-01",
     "citations": [{"cite": "10 Johns. 259"}]},
    {"name_abbreviation": "Bell v. Clapp", "file_name": "0267-01",
     "citations": [{"cite": "10 Johns. 263"}]},
    {"name_abbreviation": "Jones v. Gardner", "file_name": "0270-01",
     "citations": [{"cite": "10 Johns. 266"}]},
]


class CaseLawPageLabelTests(unittest.TestCase):
    """A CAP file is found by the citation it carries.  Page arithmetic
    alone opened Spencer v. Southwick for "Bell v. Clapp, 10 Johns. 263"."""

    PDF = "https://static.case.law/johns/10/case-pdfs/0263-01.pdf"
    BELL = "https://static.case.law/johns/10/case-pdfs/0267-01.pdf"

    def setUp(self):
        CASE_LAW_VOLUMES.clear()
        self.addCleanup(CASE_LAW_VOLUMES.clear)

    @staticmethod
    def _session(status=200, listing=_JOHNS_10):
        session = Mock()
        session.get.side_effect = lambda url, **_kwargs: SimpleNamespace(
            status_code=(status if url.endswith("/CasesMetadata.json")
                         else 404),
            json=lambda: listing,
        )
        return session

    def test_the_citation_is_found_in_its_own_file(self):
        with patch("web_session.anon_session", self._session()):
            self.assertEqual(
                case_law_listed_url("10 Johns. 263", self.PDF), self.BELL)
            self.assertEqual(
                case_law_listed_url(
                    "10 Johns. 263",
                    "https://static.case.law/johns/10/cases/0263-01.json"),
                "https://static.case.law/johns/10/cases/0267-01.json")

    def test_a_citation_listed_on_its_own_page_is_left_alone(self):
        pdf = "https://static.case.law/cal-app-3d/216/case-pdfs/0586-01.pdf"
        listing = [{"file_name": "0586-01",
                    "citations": [{"cite": "216 Cal. App. 3d 586"}]}]
        with patch("web_session.anon_session",
                   self._session(listing=listing)):
            self.assertEqual(
                case_law_listed_url("216 Cal. App. 3d 586", pdf), pdf)

    def test_an_unlisted_cite_or_unreadable_volume_goes_by_the_page(self):
        other = "https://static.case.law/johns/10/case-pdfs/0999-01.pdf"
        with patch("web_session.anon_session", self._session()):
            self.assertEqual(case_law_listed_url("10 Johns. 999", other),
                             other)
        CASE_LAW_VOLUMES.clear()
        with patch("web_session.anon_session",
                   self._session(status=503)):
            self.assertEqual(
                case_law_listed_url("10 Johns. 263", self.PDF), self.PDF)
        # A server error is no answer about the volume: ask again next time.
        self.assertEqual(CASE_LAW_VOLUMES, {})

    def test_the_scan_lookup_opens_the_case_cited(self):
        session = self._session()
        session.head.side_effect = lambda url, **_kwargs: SimpleNamespace(
            status_code=200 if url in (self.PDF, self.BELL) else 404)
        with patch("web_session.anon_session", session):
            choices = case_law_pdf_choices_for_cites(["10 Johns. 263"])
        self.assertEqual([c.url for c in choices], [self.BELL])

    def test_a_page_of_orders_is_told_from_one_two_opinions_begin_on(self):
        from case_law_files import case_law_page_cases, orders_only

        def listing(last_pages):
            return [{"name_abbreviation": f"Case {i}",
                     "file_name": f"0807-{i:02d}", "first_page": "807",
                     "last_page": last, "citations": [{"cite": "498 U.S. 807"}]}
                    for i, last in enumerate(last_pages, 1)]

        with patch("web_session.anon_session",
                   self._session(listing=listing(["807", "807", "808"]))):
            orders = case_law_page_cases("498 U.S. 807")
        self.assertEqual([c.pages for c in orders], [1, 1, 2])
        self.assertEqual(orders[2].url,
                         "https://static.case.law/us/498/case-pdfs/0807-03.pdf")
        self.assertTrue(orders_only(orders))
        CASE_LAW_VOLUMES.clear()
        with patch("web_session.anon_session",
                   self._session(listing=listing(["807", "846"]))):
            self.assertFalse(orders_only(case_law_page_cases("498 U.S. 807")))
        self.assertFalse(orders_only(orders[:1]))   # one case is no page of them

    def test_page_mates_no_name_picks_are_offered_by_name(self):
        # The PDF menu's labels once carried a mis-encoded dash (UTF-8 read
        # as cp1252) where the em dash belongs.
        first = "https://static.case.law/f/243/case-pdfs/0797-01.pdf"
        second = "https://static.case.law/f/243/case-pdfs/0797-02.pdf"
        siblings = [CaseLawPageOpinion(first, "a.json", "In re Cooper"),
                    CaseLawPageOpinion(second, "b.json", "")]
        session = Mock()
        session.head.return_value = SimpleNamespace(status_code=200)
        with (
            patch("web_session.anon_session", session),
            patch("case_law_files.case_law_page_opinions",
                  return_value=siblings),
            patch("case_law_files.case_law_listed_url",
                  side_effect=lambda cite, url: url),
        ):
            choices = case_law_pdf_choices_for_cites(
                ["243 F. 797"], expected_name="Gamma v. Three")
        self.assertEqual([c.label for c in choices],
                         ["243 F. 797 — In re Cooper", "243 F. 797 — Opinion 2"])

    def test_a_us_page_of_orders_is_not_answered_by_its_first_order(self):
        # A bare "498 U.S. 807" typed into Quick Look Up opened Hoffman v.
        # Native Village of Noatak, the first of the page's eleven grants.
        first = "https://static.case.law/us/498/case-pdfs/0807-01.pdf"
        acevedo = "https://static.case.law/us/498/case-pdfs/0807-08.pdf"
        siblings = [
            CaseLawPageOpinion(
                first, "a.json", "Hoffman v. Native Village of Noatak"),
            CaseLawPageOpinion(acevedo, "b.json", "California v. Acevedo"),
        ]
        session = Mock()
        session.head.return_value = SimpleNamespace(status_code=200)
        with (
            patch("web_session.anon_session", session),
            patch("case_law_files.case_law_page_opinions",
                  return_value=siblings),
            patch("case_law_files.case_law_listed_url",
                  side_effect=lambda cite, url: url),
        ):
            self.assertEqual(
                case_law_pdf_choices_for_cites(["498 U.S. 807"]), [])
            named = case_law_pdf_choices_for_cites(
                ["498 U.S. 807"], expected_name="California v. Acevedo")
        self.assertEqual([c.url for c in named], [acevedo])

    def test_the_scan_is_named_for_its_citation_not_its_file(self):
        # Printed and saved, the file kept as "0267-01" is 10 Johns. 263.
        from print_citation import case_law_print_citation
        meta = {"name_abbreviation": "Bell v. Clapp",
                "decision_date": "1813-08",
                "court": {"name_abbreviation": "N.Y. Sup. Ct.",
                          "slug": "ny-sup-ct"},
                "citations": [{"cite": "10 Johns. 263"}]}
        with patch("print_citation.case_law_case_json",
                   return_value=meta):
            self.assertEqual(
                case_law_print_citation(b"", self.BELL),
                "Bell v. Clapp, 10 Johns. 263 (N.Y. Sup. Ct. 1813)")


class CaseLawPdfTextTests(unittest.TestCase):
    @staticmethod
    def _data():
        return {
            "name_abbreviation": "Smith v. Jones",
            "citations": [
                {"type": "vendor", "cite": "123 F. App'x 456"},
                {"type": "official", "cite": "77 Example 12"},
            ],
            "court": {
                "name_abbreviation": "2d Cir.",
                "slug": "ca2",
            },
            "decision_date": "2004-05-06",
            "casebody": {
                "data": {
                    "head_matter": "Smith v. Jones\nNo. 03-1000",
                    "opinions": [
                        {
                            "author": "Per Curiam.",
                            "text": "See Roe v. Wade, 410 U.S. 113.",
                        },
                        {"text": "The judgment is affirmed."},
                    ],
                },
            },
        }

    @staticmethod
    def _record():
        return CaseLawTextRecord(
            "CAP text", "Pearson v. Dodd, 410 F.2d 701 (D.C. Cir. 1969)",
            {"caseName": "Pearson v. Dodd", "citation": ["410 F.2d 701"]},
            "https://static.case.law/f2d/410/cases/0701-01.json",
            ["part"], ["block"],
        )

    def test_cap_json_record_keeps_exact_text_and_display_metadata(self):
        record = case_law_text_record(
            self._data(), "123 F. App'x 456",
            "https://static.case.law/f-appx/123/cases/0456-02.json",
        )

        self.assertIsNotNone(record)
        self.assertIn("Per Curiam.", record.text)
        self.assertIn("410 U.S. 113", record.text)
        self.assertEqual(
            record.citation,
            "Smith v. Jones, 77 Example 12 (2d Cir. 2004)",
        )
        self.assertEqual(record.item["court_id"], "ca2")
        self.assertEqual(record.item["citation"],
                         ["123 F. App'x 456", "77 Example 12"])

    def test_exact_numbered_pdf_uses_its_matching_json(self):
        response = SimpleNamespace(
            status_code=200, json=lambda: self._data(), text="",
        )
        session = Mock()
        session.get.return_value = response
        pdf = "https://static.case.law/f-appx/123/case-pdfs/0456-02.pdf"

        with patch("web_session.anon_session", session):
            case_law_case_html.cache_clear()
            record = case_law_text_for_pdf_url(pdf)

        self.assertIsNotNone(record)
        # The JSON for this exact numbered case, and the formatted HTML CAP
        # publishes beside it under the same file name.
        self.assertEqual(
            [c.args[0] for c in session.get.call_args_list],
            ["https://static.case.law/f-appx/123/cases/0456-02.json",
             "https://static.case.law/f-appx/123/html/0456-02.html"],
        )

    def test_the_html_beside_a_case_is_found_by_its_json_url(self):
        self.assertEqual(
            case_law_html_url(
                "https://static.case.law/f2d/410/cases/0701-01.json"),
            "https://static.case.law/f2d/410/html/0701-01.html",
        )
        # Anything that is not a CAP per-case JSON has no HTML twin.
        self.assertEqual(case_law_html_url("https://example.test/a.json"), "")
        self.assertEqual(case_law_html_url(""), "")

    def test_cap_html_supplies_the_parts_the_json_cannot(self):
        html = (
            '<section class="casebody">'
            '<section class="head-matter">'
            '<h4 class="parties">SMITH v. JONES</h4></section>'
            '<article class="opinion" data-type="majority">'
            '<p class="author">Per Curiam.</p>'
            '<p><a class="page-label" data-label="457">*457</a>Affirmed.</p>'
            '</article></section>'
        )
        record = case_law_text_record(
            self._data(), "123 F. App\'x 456",
            "https://static.case.law/f-appx/123/cases/0456-01.json", html,
        )

        self.assertEqual([p.kind for p in record.parts],
                         ["header", "majority"])
        self.assertEqual(
            [s.text for p in record.parts for b in p.blocks
             for s in b.spans if s.pagenum],
            ["*457"],
        )
        # The flat CAP text is still the record's text: the brief compiler and
        # the short-cite index both read the case as one string.
        self.assertIn("410 U.S. 113", record.text)

    def test_without_the_html_the_json_paragraphs_still_render(self):
        record = case_law_text_record(self._data(), "123 F. App\'x 456")
        self.assertEqual([p.kind for p in record.parts],
                         ["header", "majority", "majority"])
        self.assertEqual(record.parts[0].blocks[0].kind, "center")

    def test_a_decision_after_caps_scans_is_not_looked_up_at_all(self):
        self.assertTrue(case_law_may_hold("1973-01-22"))
        self.assertTrue(case_law_may_hold(""))          # unknown — go and see
        self.assertTrue(case_law_may_hold("nonsense"))
        self.assertFalse(case_law_may_hold("2024-03-01"))
        with patch("case_law_files.case_law_text_for_cite") as lookup:
            self.assertIsNone(case_law_text_source(
                ["601 U.S. 416"], "Smith v. Jones", "2024-03-01"))
        lookup.assert_not_called()

    def test_a_scan_is_answered_from_its_own_file(self):
        # The pages on screen and the text behind them are one document.
        with (
            patch("case_law_files.case_law_text_for_pdf_url",
                  return_value=self._record()) as exact,
            patch("source_texts.case_law_text_source") as by_cite,
        ):
            source = case_law_text_for_scan(
                "https://static.case.law/f2d/410/case-pdfs/0701-01.pdf",
                ["93 S. Ct. 705", "410 F.2d 701"], "Pearson v. Dodd")

        self.assertEqual(source.kind, "case_law")
        exact.assert_called_once_with(
            "https://static.case.law/f2d/410/case-pdfs/0701-01.pdf")
        by_cite.assert_not_called()

    def test_another_scan_is_answered_only_by_the_reporter_it_prints(self):
        # A U.S. Reports scan: CAP's copy of that volume, and no other
        # printing of the same case, whatever else the result lists.
        with (
            patch("case_law_files.case_law_text_for_pdf_url",
                  return_value=None),
            patch("source_texts.case_law_text_source") as by_cite,
        ):
            case_law_text_for_scan(
                "https://tile.loc.gov/.../usrep410113.pdf",
                ["93 S. Ct. 705", "410 U.S. 113"], "Roe v. Wade", "1973-01-22")

        by_cite.assert_called_once_with(
            ["410 U.S. 113"], "Roe v. Wade", "1973-01-22",
            prefer="410 U.S. 113")

    def test_a_scan_naming_no_reporter_is_left_to_courtlistener(self):
        # A slip opinion or CourtListener's own stored copy: CAP's text would
        # be paginated to a reporter these pages are not.
        with patch("case_law_files.case_law_text_for_pdf_url",
                   return_value=None):
            self.assertIsNone(case_law_text_for_scan(
                "https://storage.courtlistener.com/pdf/2020/x.pdf",
                ["410 U.S. 113"], "Roe v. Wade"))

    def test_with_no_scan_the_ordinary_preference_applies(self):
        with (
            patch("case_law_files.case_law_text_for_pdf_url",
                  return_value=None),
            patch("source_texts.case_law_text_source") as by_cite,
        ):
            case_law_text_for_scan("", ["410 U.S. 113"], "Roe v. Wade", "d")
        by_cite.assert_called_once_with(["410 U.S. 113"], "Roe v. Wade", "d")

    def test_the_reporter_on_screen_leads_whatever_series_it_is(self):
        tried = []

        def lookup(cite, name=""):
            tried.append(cite)
            return None

        with patch("case_law_files.case_law_text_for_cite", lookup):
            case_law_text_source(
                ["410 U.S. 113", "93 S. Ct. 705"], "Roe v. Wade",
                prefer="93 S. Ct. 705")

        # The vendor series would ordinarily come last; the scan on screen
        # settles it instead.
        self.assertEqual(tried, ["93 S. Ct. 705", "410 U.S. 113"])

    def test_the_scans_reporter_is_read_off_its_url(self):
        self.assertEqual(
            scan_printed_cite(
                "https://static.case.law/p2d/506/case-pdfs/0020-01.pdf",
                ["81 Wash. 2d 886"]),
            "506 P.2d 20")
        self.assertEqual(
            scan_printed_cite("https://tile.loc.gov/x/usrep410113.pdf",
                              ["93 S. Ct. 705", "410 U.S. 113"]),
            "410 U.S. 113")
        self.assertEqual(
            scan_printed_cite("https://storage.courtlistener.com/a.pdf",
                              ["410 U.S. 113"]),
            "")

    def test_the_file_a_text_came_from_names_the_scan_of_those_pages(self):
        self.assertEqual(
            case_law_pdf_for_json_url(
                "https://static.case.law/f2d/410/cases/0701-01.json"),
            "https://static.case.law/f2d/410/case-pdfs/0701-01.pdf")
        self.assertEqual(case_law_pdf_for_json_url("https://x.test/a.json"),
                         "")

    def test_that_reporter_then_leads_the_windows_citations(self):
        self.assertEqual(
            cites_led_by(["93 S. Ct. 705", "410 U.S. 113"], "410 U.S. 113"),
            ["410 U.S. 113", "93 S. Ct. 705"])
        # A reporter the result never listed is added at the front.
        self.assertEqual(cites_led_by(["81 Wash. 2d 886"], "506 P.2d 20"),
                         ["506 P.2d 20", "81 Wash. 2d 886"])
        # Nothing to lead with leaves the order alone.
        self.assertEqual(cites_led_by(["410 U.S. 113"], ""), ["410 U.S. 113"])

    def test_the_source_leads_its_own_citations_by_the_file_it_read(self):
        record = CaseLawTextRecord(
            "CAP text", "Pearson v. Dodd, 410 F.2d 701 (D.C. Cir. 1969)",
            {"caseName": "Pearson v. Dodd",
             "citation": ["93 S. Ct. 705", "410 F.2d 701"]},
            "https://static.case.law/f2d/410/cases/0701-01.json",
            ["part"], ["block"],
        )
        with patch("case_law_files.case_law_text_for_cite",
                   return_value=record):
            source = case_law_text_source(["410 F.2d 701"], "Pearson v. Dodd")
        self.assertEqual(source.item["citation"],
                         ["410 F.2d 701", "93 S. Ct. 705"])

    def test_official_reporters_are_tried_before_the_vendor_series(self):
        tried = []

        def lookup(cite, name=""):
            tried.append(cite)
            return None

        with patch("case_law_files.case_law_text_for_cite", lookup):
            case_law_text_source(
                ["93 S. Ct. 705", "410 U.S. 113", "35 L. Ed. 2d 147",
                 "1973 WL 4187", "<i>410 U. S. 113</i>"],
                "Roe v. Wade",
            )

        # The official cite first; the vendor series after it; the Westlaw
        # cite and the duplicate spelling of the official one not at all.
        self.assertEqual(tried,
                         ["410 U.S. 113", "93 S. Ct. 705", "35 L. Ed. 2d 147"])

    def test_the_source_carries_the_caps_own_parts_and_url(self):
        record = CaseLawTextRecord(
            "CAP text", "Roe v. Wade, 410 U.S. 113 (U.S. 1973)",
            {"caseName": "Roe v. Wade", "citation": ["410 U.S. 113"]},
            "https://static.case.law/us/410/cases/0113-01.json",
            ["part"], ["block"],
        )
        with patch("case_law_files.case_law_text_for_cite",
                   return_value=record):
            source = case_law_text_source(["410 U.S. 113"], "Roe v. Wade")

        self.assertEqual(source.kind, "case_law")
        self.assertEqual(source.source_label, "static.case.law")
        self.assertEqual(source.button_label, "Text")
        self.assertEqual(source.parts, ["part"])
        self.assertEqual(source.blocks, ["block"])
        self.assertEqual(
            source.source_url,
            "https://static.case.law/us/410/cases/0113-01.json")

    def test_a_shared_reporter_page_is_settled_by_the_case_name(self):
        siblings = [
            CaseLawPageOpinion(
                "https://static.case.law/f2d/410/case-pdfs/0701-01.pdf",
                "https://static.case.law/f2d/410/cases/0701-01.json",
                "Alpha v. One"),
            CaseLawPageOpinion(
                "https://static.case.law/f2d/410/case-pdfs/0701-02.pdf",
                "https://static.case.law/f2d/410/cases/0701-02.json",
                "Beta v. Two"),
        ]
        with (
            patch("case_law_files.case_law_metadata",
                  return_value=self._data()),
            patch("case_law_files.case_law_page_opinions",
                  return_value=siblings),
            patch("case_law_files.case_law_text_for_json_url",
                  return_value="the second opinion") as read,
        ):
            got = case_law_text_for_cite("410 F.2d 701", "Beta v. Two")

        self.assertEqual(got, "the second opinion")
        read.assert_called_once_with(
            "https://static.case.law/f2d/410/cases/0701-02.json",
            "410 F.2d 701")

    def test_a_shared_page_no_name_settles_is_left_alone(self):
        siblings = [
            CaseLawPageOpinion("a.pdf", "a.json", "Alpha v. One"),
            CaseLawPageOpinion("b.pdf", "b.json", "Beta v. Two"),
        ]
        with (
            patch("case_law_files.case_law_metadata",
                  return_value=self._data()),
            patch("case_law_files.case_law_page_opinions",
                  return_value=siblings),
        ):
            self.assertIsNone(
                case_law_text_for_cite("410 F.2d 701", "Gamma v. Three"))

    def test_pdf_text_source_prefers_the_scans_own_cap_file(self):
        # The scan on screen was made from this file, so its text is the text
        # on those very pages — CourtListener is not even asked.
        record = CaseLawTextRecord(
            "CAP text with 410 U.S. 113",
            "Smith v. Jones, 123 F. App'x 456 (2d Cir. 2004)",
            {
                "caseName": "Smith v. Jones",
                "citation": ["123 F. App'x 456"],
                "court": "2d Cir.",
                "court_id": "ca2",
                "dateFiled": "2004-05-06",
            },
            "https://static.case.law/f-appx/123/cases/0456-01.json",
            ["part"], ["block"],
        )
        with (
            patch("case_law_files.case_law_text_for_pdf_url",
                  return_value=record),
            patch("source_texts.cl_item_for_citation") as find,
        ):
            source = case_pdf_text_source(
                "https://static.case.law/f-appx/123/case-pdfs/0456-01.pdf",
                "123 F. App'x 456", client=object(),
            )

        self.assertEqual(source.kind, "case_law")
        # The button says just "Text"; source_label still names the origin.
        self.assertEqual(source.button_label, "Text")
        self.assertEqual(source.source_label, "static.case.law")
        self.assertEqual(source.parts, ["part"])
        self.assertIn("410 U.S. 113", source.text)
        find.assert_not_called()

    def test_pdf_text_source_falls_back_to_courtlistener(self):
        # A CAP file that yielded no renderable parts: CourtListener answers,
        # with CAP's better reporter metadata behind it for the title.
        record = CaseLawTextRecord(
            "CAP text", "Smith v. Jones, 123 F. App'x 456 (2d Cir. 2004)",
            {
                "caseName": "Smith v. Jones",
                "citation": ["123 F. App'x 456"],
                "court": "2d Cir.",
                "court_id": "ca2",
                "dateFiled": "2004-05-06",
            },
            "https://static.case.law/f-appx/123/cases/0456-01.json",
        )
        target = {
            "cluster_id": 99,
            "absolute_url": "/opinion/99/smith-v-jones/",
        }
        with (
            patch("case_law_files.case_law_text_for_pdf_url",
                  return_value=record),
            patch("source_texts.cl_item_for_citation",
                  return_value=target) as find,
            patch("case_text.assemble_case_parts",
                  return_value=(["part"], ["block"], "CL opinion", {})),
        ):
            source = case_pdf_text_source(
                "https://static.case.law/f-appx/123/case-pdfs/0456-01.pdf",
                "123 F. App'x 456", client=object(),
            )

        self.assertEqual(source.kind, "courtlistener")
        self.assertEqual(source.text, "CL opinion")
        self.assertEqual(
            source.source_url,
            "https://www.courtlistener.com/opinion/99/smith-v-jones/",
        )
        find.assert_called_once_with(
            ANY, "123 F. App'x 456", name="Smith v. Jones",
        )

    def test_pdf_text_source_keeps_the_cap_text_when_nothing_else_answers(self):
        record = CaseLawTextRecord(
            "CAP fallback with 410 U.S. 113", "Smith v. Jones",
            {"caseName": "Smith v. Jones",
             "citation": ["123 F. App'x 456"]},
            "https://static.case.law/f-appx/123/cases/0456-01.json",
        )
        with (
            patch("case_law_files.case_law_text_for_pdf_url",
                  return_value=record),
            patch("source_texts.cl_item_for_citation",
                  return_value=None),
        ):
            source = case_pdf_text_source(
                "https://static.case.law/f-appx/123/case-pdfs/0456-01.pdf",
                "123 F. App'x 456", client=object(),
            )

        self.assertEqual(source.kind, "case_law")
        self.assertEqual(source.source_label, "static.case.law")
        self.assertIn("410 U.S. 113", source.text)


class CaseWindowTests(unittest.TestCase):
    @patch("bookmarks.load_config", return_value={})
    def test_main_window_bookmarks_menu_lists_saved_documents(self, _config):
        # The root window is not a document view, so its Bookmarks cascade
        # lists the saved documents with no "Bookmark This …" toggle first.
        class Menu:
            def __init__(self):
                self.items = []

            def delete(self, *_args):
                self.items.clear()

            def add_separator(self):
                self.items.append("--")

            def add_command(self, label="", command=None, state=None):
                self.items.append(label)

        app = SimpleNamespace(root=object(), bookmarks=Bookmarks())
        app.saved_documents = SavedDocuments(app)
        shown = BookmarksMenu(app)
        with patch.object(bookmarks, "save_config"):
            app.bookmarks.add({
                "key": "scholar:1", "label": "Roe v. Wade",
                "payload": {"type": "scholar", "url": "u",
                            "html": "<p>x</p>", "item": {}}})
            app.bookmarks.add({
                "key": "statute:2", "label": "18 U.S.C. § 922",
                "payload": {"type": "statute",
                            "doc": {"url": "u2", "label": "18 USC 922",
                                    "paras": [], "kind": "usc"}}})

        menu = Menu()
        shown.fill(menu, app.root)
        # Most recently accessed first, and nothing to bookmark from here —
        # then what makes and arranges the folders they can be kept in.
        self.assertEqual(menu.items, [
            "18 U.S.C. § 922", "Roe v. Wade",
            "--", "New Folder…", "Organize Bookmarks…"])

        with patch.object(bookmarks, "save_config"):
            app.bookmarks.remove("scholar:1")
            app.bookmarks.remove("statute:2")
        shown.fill(menu, app.root)
        self.assertEqual(menu.items, [
            "No bookmarks yet", "--", "New Folder…", "Organize Bookmarks…"])

    def test_citation_result_uses_launching_view_parent(self):
        app = object.__new__(CourtListenerGUI)
        app.root = object()
        app._status_var = Mock()
        app.post_root = lambda fn, *args: fn(*args)
        fetcher = Mock()
        fetcher.fetch_by_citation.return_value = ("url", "html")
        parent = object()

        with patch("reader_window.ReaderWindow") as text_window:
            opened = app.open_cited_text(
                "", "410 U.S. 113", "", fetcher, None,
                view_parent=parent,
            )

        self.assertTrue(opened)
        self.assertIs(text_window.call_args.args[0], parent)

    def test_statute_and_statute_pdf_forward_the_shared_app(self):
        app = object()
        parent = object()
        status = Mock()
        with patch("citation_opener.fetch_statute_window") as fetch:
            open_statute_action(
                parent, ("usc", "42:1983:"), status, app=app,
            )
        fetch.assert_called_once_with(
            parent, "usc", "42:1983:", status, app=app, on_missing=None,
        )

        with patch("pdf_window.open_statute_pdf") as open_pdf:
            open_statute_action(
                parent,
                ("statpdf", "https://www.govinfo.gov/example.pdf"),
                status, app=app,
            )
        open_pdf.assert_called_once_with(
            parent, "https://www.govinfo.gov/example.pdf", status, app=app,
        )


class CitationEnrichmentTriggerTests(unittest.TestCase):
    @staticmethod
    def _win(*, court: str, year: str, is_scotus: bool = False):
        win = cited_reader({
            "name": "Example v. Example",
            "cite": "10 F.4th 20",
            "court": court,
            "year": year,
        }, item={"citation": ["10 F.4th 20"]}, is_scotus=is_scotus)
        win._app = None
        win._post = Mock()
        return win

    def test_known_opinion_court_and_year_start_no_external_work(self):
        item = {}
        blocks = [
            Block("center", [Span("10 F.4th 20 (2024)")]),
            Block("center", [Span("Example v. Example")]),
            Block("center", [Span(
                "United States Court of Appeals, Eleventh Circuit."
            )]),
            Block("para", [Span("JORDAN, Circuit Judge:")]),
        ]
        win = cited_reader(read_facts(blocks, item), item=item)
        win._app = None
        win._post = Mock()

        self.assertEqual(win.citation.facts["court"], "11th Cir.")
        self.assertEqual(win.citation.facts["year"], "2024")

        with (
            patch("courtlistener_gui.threading.Thread") as thread,
            patch("case_law_files.case_law_name_for_cites") as cap_name,
            patch("case_law_files.case_law_metadata") as cap_metadata,
            patch("source_texts.cl_item_for_citation") as cl_lookup,
        ):
            win._look_up_citation()

        thread.assert_not_called()
        cap_name.assert_not_called()
        cap_metadata.assert_not_called()
        cl_lookup.assert_not_called()

    def test_opened_opinion_caption_controls_and_local_body_fixes_case(self):
        item = {
            "case_name": "Different Metadata Name v. Other Party",
            "citation": ["10 F.4th 20"],
        }
        blocks = [
            Block("center", [Span("NBCUNIVERSAL MEDIA, LLC v. DOE")]),
            Block("center", [Span("10 F.4th 20 (2024)")]),
            Block("center", [Span(
                "United States Court of Appeals, Eleventh Circuit."
            )]),
            Block("para", [Span(
                "NBCUniversal Media, LLC sued Doe. "
                "NBCUniversal Media later appealed."
            )]),
        ]

        win = cited_reader(read_facts(blocks, item), item=item)
        win._app = None
        win._post = Mock()

        self.assertEqual(win.citation.facts["name"], "NBCUniversal Media, LLC v. Doe")
        self.assertEqual(win.citation.facts["_caption_case_unresolved"], ())
        with (
            patch("courtlistener_gui.threading.Thread") as thread,
            patch("case_law_files.case_law_name_for_cites") as cap_name,
        ):
            win._look_up_citation()
        thread.assert_not_called()
        cap_name.assert_not_called()

    def test_known_scotus_status_and_year_start_no_external_work(self):
        # A Supreme Court citation correctly has no court abbreviation in its
        # parenthetical; known SCOTUS status satisfies the court requirement.
        win = self._win(court="", year="2024", is_scotus=True)

        with patch("courtlistener_gui.threading.Thread") as thread:
            win._look_up_citation()

        thread.assert_not_called()

    def test_missing_year_starts_the_enrichment_path(self):
        win = self._win(court="11th Cir.", year="")

        class ImmediateThread:
            def __init__(self, *, target, daemon):
                self.target = target

            def start(self):
                self.target()

        with (
            patch("courtlistener_gui.threading.Thread", ImmediateThread),
            patch("case_law_files.case_law_name_for_cites") as cap_name,
            patch(
                "case_law_files.case_law_metadata",
                return_value={"decision_date": "2023-06-01"},
            ) as cap_metadata,
        ):
            win._look_up_citation()

        cap_name.assert_not_called()
        cap_metadata.assert_called_once_with("10 F.4th 20")
        win._post.assert_called_once()

    def test_unresolved_entity_case_uses_only_capitalization_donor(self):
        win = self._win(court="11th Cir.", year="2024")
        win.citation.facts["name"] = "Nbcuniversal Media, LLC v. Doe"
        win.citation.facts["_caption_case_unresolved"] = ("nbcuniversal",)

        class ImmediateThread:
            def __init__(self, *, target, daemon):
                self.target = target

            def start(self):
                self.target()

        with (
            patch("courtlistener_gui.threading.Thread", ImmediateThread),
            patch(
                "case_law_files.case_law_name_for_cites",
                return_value=(
                    "NBCUniversal Holdings, LLC v. Completely Different Party"
                ),
            ) as cap_name,
            patch("case_law_files.case_law_metadata") as cap_metadata,
            patch("source_texts.cl_item_for_citation") as cl_lookup,
        ):
            win._look_up_citation()

        cap_name.assert_called_once()
        cap_metadata.assert_not_called()
        cl_lookup.assert_not_called()
        win._post.assert_called_once_with(
            win._citation_learned,
            Learned("11th Cir.", "2024", "NBCUniversal Media, LLC v. Doe"),
        )


class OpinionUnpublishedCaseLinkTests(unittest.TestCase):
    def test_wl_link_inherits_docket_from_full_opinion_text(self):
        full_text = (
            "Care One Mgmt., LLC v. United Healthcare Workers E., "
            "No. 12-6371, 2024 WL 1327972, at *7 "
            "(D.N.J. Mar. 28, 2024). Later the court cited "
            "2024 WL 1327972, at *9 (D.N.J. Mar. 28, 2024)."
        )
        index = build_recap_spec_index(full_text)

        ranges = recap_citation_ranges(
            "2024 WL 1327972, at *9 (D.N.J. Mar. 28, 2024).",
            index,
        )

        self.assertEqual(len(ranges), 1)
        self.assertEqual(ranges[0][2][0], "recap")
        spec = json.loads(ranges[0][2][1])
        self.assertEqual(spec["docket"], "12-6371")
        self.assertEqual(spec["court"], "njd")
        self.assertEqual(spec["date"], "2024-03-28")

    def test_docket_only_opinion_citation_gets_recap_action(self):
        text = (
            "Peninsula Pathology Assocs. v. Am. Int'l Indus., "
            "No. 23-1971 (4th Cir. Feb. 12, 2024)"
        )

        ranges = special_citation_ranges([Span(text)], {})

        self.assertEqual(len(ranges), 1)
        self.assertEqual(ranges[0][2][0], "recap")
        spec = json.loads(ranges[0][2][1])
        self.assertEqual(spec["docket"], "23-1971")
        self.assertEqual(spec["court"], "ca4")

    def test_an_unpublished_opinion_is_opened_from_recap(self):
        app, parent, status = Mock(), Mock(), Mock()
        spec = json.dumps({"docket": "23-1971", "court": "ca4"})

        with patch("citation_opener.open_recap_citation") as opener:
            self.assertTrue(open_authority(
                app, parent, ("recap", spec), status))

        opener.assert_called_once_with(app, parent, spec, status)


class HistoricalFederalCourtTests(unittest.TestCase):
    def test_old_circuit_court_id_reaches_bluebook_form(self):
        # United States v. Cohn, 128 F. 615 (C.C.S.D.N.Y. 1904):
        # CourtListener's id for the old circuit court (abolished 1912) is
        # "circtsdny" — previously printed raw in the parenthetical.
        item = {
            "case_name": "United States v. Cohn",
            "citation": ["128 F. 615"],
            "court_id": "circtsdny",
            "date_filed": "1904-02-15",
        }
        blocks = [
            Block("center", [Span("128 F. 615 (1904)")]),
            Block("center", [Span("UNITED STATES v. COHN.")]),
            Block("center", [Span("Circuit Court, S. D. New York.")]),
            Block("para", [Span("HOLT, District Judge.")]),
        ]

        bb = read_facts(blocks, item)

        self.assertEqual(bb["court"], "C.C.S.D.N.Y.")
        self.assertEqual(bb["year"], "1904")

    def test_historical_and_bankruptcy_ids_are_mapped(self):
        from court_catalog import COURT_BLUEBOOK
        self.assertEqual(COURT_BLUEBOOK["circtsdny"], "C.C.S.D.N.Y.")
        self.assertEqual(COURT_BLUEBOOK["circtdal"], "C.C.D. Ala.")
        self.assertEqual(COURT_BLUEBOOK["ald"], "D. Ala.")
        self.assertEqual(COURT_BLUEBOOK["nysb"], "Bankr. S.D.N.Y.")
        # CL's "arb" is Arizona (not Arkansas — those are areb/arwb): the
        # table is generated from court *names*, immune to the id scheme.
        self.assertEqual(COURT_BLUEBOOK["arb"], "Bankr. D. Ariz.")

    def test_unknown_court_id_is_never_printed_raw(self):
        from cite_forms import court_for_paren
        self.assertEqual(
            court_for_paren("100 F. 1", "someunknownid", "someunknownid"),
            "",
        )

    def test_old_circuit_header_line_parses(self):
        self.assertEqual(
            bluebook_federal_trial_court("Circuit Court, S. D. New York."),
            "C.C.S.D.N.Y.",
        )
        self.assertEqual(
            bluebook_federal_trial_court("Circuit Court, D. Massachusetts."),
            "C.C.D. Mass.",
        )
        # County circuit courts are state trial courts, never C.C.
        for name in ("Circuit Court for Baltimore County, Maryland",
                     "Circuit Court of Cook County, Illinois"):
            self.assertEqual(bluebook_federal_trial_court(name), "")


class FederalTrialCourtTests(unittest.TestCase):
    def test_district_captions_reach_bluebook_form(self):
        cases = [
            ("United States District Court, M.D. North Carolina.",
             "M.D.N.C."),
            ("United States District Court, District of Columbia.",
             "D.D.C."),
            ("United States District Court, N.D. Illinois, "
             "Eastern Division.", "N.D. Ill."),
            ("District Court, E. D. Pennsylvania.", "E.D. Pa."),
            # A single-district state's division tail is not a district:
            # "C. D." after the state means Central Division.
            ("United States District Court, South Dakota, C. D.",
             "D.S.D."),
            ("United States Bankruptcy Court, S.D. Texas, "
             "Houston Division.", "Bankr. S.D. Tex."),
            ("United States District Court for the Eastern District "
             "of Pennsylvania", "E.D. Pa."),
        ]
        for name, want in cases:
            with self.subTest(name=name):
                self.assertEqual(bluebook_federal_trial_court(name), want)

    def test_state_and_appellate_courts_are_not_federal_districts(self):
        for name in ("District Court of Appeal of Florida, Third District.",
                     "District Court, City and County of Denver, Colorado.",
                     "Supreme Court of Wisconsin.",
                     "United States Court of Appeals, Fourth Circuit."):
            with self.subTest(name=name):
                self.assertEqual(bluebook_federal_trial_court(name), "")

    def test_f_supp_citation_gets_the_district_parenthetical(self):
        item = {}
        blocks = [
            Block("center", [Span("627 F.Supp.3d 520 (2022)")]),
            Block("center", [Span("Lucille BELL v. AMERICAN "
                                  "INTERNATIONAL INDUSTRIES")]),
            Block("center", [Span("United States District Court, "
                                  "M.D. North Carolina.")]),
            Block("para", [Span("OSTEEN, JR., District Judge.")]),
        ]

        bb = read_facts(blocks, item)

        self.assertEqual(bb["court"], "M.D.N.C.")
        self.assertEqual(bb["year"], "2022")


class StateNumbersNotAskedForTests(unittest.TestCase):
    """As federal courts cite them, unless the reader wants the states' own."""

    def setUp(self):
        asked = patch("app_settings.cites_by_state_numbers",
                      return_value=False)
        asked.start()
        self.addCleanup(asked.stop)

    def cited(self, court, cites, decided, docket="", lines=(), pin=None):
        return case_citation(read_facts(
            [Block("p", [Span(line)]) for line in lines],
            {"caseName": "Doe v. Roe", "court_id": court, "citation": cites,
             "docketNumber": docket, "dateFiled": decided}), pin)[0]

    def test_by_the_regional_reporter(self):
        marked = ("¶ 1. Facts.", "¶ 2. Law.")
        for court, cites, decided, docket, cited in (
                ("utah", ["2016 UT 20", "372 P.3d 629"], "2016-05-16", "",
                 "372 P.3d 629 (Utah 2016)"),
                ("wis", ["2021 WI 64", "397 Wis. 2d 719", "960 N.W.2d 869"],
                 "2021-06-24", "", "960 N.W.2d 869 (Wis. 2021)"),
                ("ohioctapp", ["2018 Ohio 379", "104 N.E.3d 1001"],
                 "2018-02-01", "", "104 N.E.3d 1001 (Ohio Ct. App. 2018)"),
                ("illappct", ["2018 IL App (1st) 180175", "426 Ill. Dec. 158",
                              "115 N.E.3d 1080"], "2018-09-28", "",
                 "115 N.E.3d 1080 (Ill. App. Ct. 2018)"),
                ("lactapp", ["754 So. 2d 987"], "1999-09-24", "98 CA 1399",
                 "754 So. 2d 987 (La. Ct. App. 1999)"),
                ("miss", ["281 So. 3d 1001"], "2019-05-07",
                 "2017-CA-01472-SCT", "281 So. 3d 1001 (Miss. 2019)")):
            for lines in ((), marked):
                with self.subTest(cited, lines=lines):
                    self.assertEqual(
                        self.cited(court, cites, decided, docket, lines),
                        f"Doe v. Roe, {cited}.")

    def test_a_page_is_of_the_report_it_goes_with(self):
        def paged(*stars):
            return [Block("p", [Span("Words "), Span(f"*{n}", pagenum=True),
                                Span(" and more.")]) for n in stars]
        for court, cites, stars, pin, cited in (
                # No pages: the regional reporter, or West's for a state's
                # appellate court in none, and no page.
                ("nj", ["105 N.J. 95", "519 A.2d 820"], (), None,
                 "519 A.2d 820 (N.J. 1987)"),
                ("nyappdiv", ["130 A.D.2d 10", "515 N.Y.S.2d 1"], (), None,
                 "515 N.Y.S.2d 1 (App. Div. 1987)"),
                ("calctapp", ["190 Cal. App. 3d 10", "235 Cal. Rptr. 1"], (),
                 None, "235 Cal. Rptr. 1 (Ct. App. 1987)"),
                ("nj", ["105 N.J. 95"], (), None, "105 N.J. 95 (1987)"),
                ("nj", ["105 N.J. 95", "519 A.2d 820"], (822, 823), "822",
                 "519 A.2d 820, 822 (N.J. 1987)"),
                ("nj", ["105 N.J. 95", "519 A.2d 820"], (97, 98), "97",
                 "105 N.J. 95, 97 (1987)"),
                # Either's: a copy follows the state's own.
                ("ny", ["22 N.Y.3d 1", "999 N.E.2d 1"], (3, 4), "3",
                 "22 N.Y.3d 1, 3 (1987)")):
            with self.subTest(cited, stars=stars):
                self.assertEqual(case_citation(read_facts(paged(*stars), {
                    "caseName": "Doe v. Roe", "court_id": court,
                    "citation": cites, "dateFiled": "1987-02-01"}), pin)[0],
                    f"Doe v. Roe, {cited}.")

    def test_by_its_number_while_in_no_reporter(self):
        self.assertEqual(
            self.cited("illappct", ["2016 IL App (1st) 141171"],
                       "2016-08-01", "", ("¶ 1. A.", "¶ 2. B."), "¶ 2"),
            "Doe v. Roe, 2016 IL App (1st) 141171, ¶ 2.")
        # Rule 10.8.1(b).
        self.assertEqual(
            self.cited("miss", [], "2019-11-07", "2017–CA–01472–SCT"),
            "Doe v. Roe, No. 2017-CA-01472-SCT (Miss. Nov. 7, 2019).")
        self.assertEqual(
            self.cited("lactapp", [], "2019-12-13", "2019-CA-0843"),
            "Doe v. Roe, No. 2019-CA-0843 (La. Ct. App. Dec. 13, 2019).")

    def test_the_setting(self):
        with patch("app_settings.load_config", return_value={}):
            self.assertFalse(load_state_numbers())
        kept = {}
        with (patch("app_settings.load_config", return_value=kept),
              patch("app_settings.save_config")):
            save_state_numbers(True)
            self.assertTrue(load_state_numbers())


class PublicDomainCitationTests(unittest.TestCase):
    def setUp(self):
        asked = patch("app_settings.cites_by_state_numbers",
                      return_value=True)
        asked.start()
        self.addCleanup(asked.stop)

    def test_wisconsin_initial_citation_orders_all_three_sources(self):
        self.assertEqual(
            public_domain_cite([
                "960 N.W.2d 869", "2021 WI 64", "397 Wis. 2d 719",
            ], "wis"),
            "2021 WI 64, 397 Wis. 2d 719, 960 N.W.2d 869",
        )

    def test_the_indigo_books_own(self):
        # Indigo Book R11.1.1 and table T3.
        for court, cites, cited in (
                ("utah", ["372 P.3d 629", "2016 UT 20"],
                 "2016 UT 20, 372 P.3d 629"),
                ("utahctapp", ["2009 UT App 179", "213 P.3d 899"],
                 "2009 UT App 179, 213 P.3d 899"),
                ("ohio", ["134 N.E.3d 142", "157 Ohio St. 3d 191",
                          "2019 Ohio 2880"],
                 "2019-Ohio-2880, 157 Ohio St. 3d 191, 134 N.E.3d 142"),
                ("ohctapp11d", ["2021 Ohio 726"],
                 "2021-Ohio-726 (Ct. App. 2021)"),
                ("nc", ["856 S.E.2d 478", "2021-NCSC-32"],
                 "2021-NCSC-32, 856 S.E.2d 478"),
                ("nmctapp", ["2020 NMCA 6", "456 P.3d 1090"],
                 "2020-NMCA-006, 456 P.3d 1090"),
                ("arkctapp", ["533 S.W.3d 603", "2017 Ark. App. 605"],
                 "2017 Ark. App. 605, 533 S.W.3d 603"),
                ("illappct", ["2021 IL App (4th) 210157", "192 N.E.3d 47"],
                 "2021 IL App (4th) 210157, 192 N.E.3d 47"),
                ("me", ["2011 ME 24", "16 A.3d 137"],
                 "2011 ME 24, 16 A.3d 137"),
                ("vt", ["199 Vt. 388", "2015 Vt. 75", "124 A.3d 489"],
                 "2015 VT 75, 199 Vt. 388, 124 A.3d 489"),
                ("sd", ["2013 SD 54", "835 N.W.2d 117"],
                 "2013 S.D. 54, 835 N.W.2d 117"),
                ("prsupreme", ["2015 TSPR 148"], "2015 TSPR 148"),
                ("nmariana", ["2001 MP 1"], "2001 MP 1"),
                # Numbered since, but cited by its reporter in its day.
                ("okla", ["1990 OK 5", "787 P.2d 843"],
                 "787 P.2d 843 (Okla. 1990)"),
        ):
            item = {"caseName": "Doe v. Roe", "citation": cites,
                    "court_id": court, "dateFiled": f"{cited[:4]}-03-01"
                    if cited[4] in " -" else "1990-03-01"}
            with self.subTest(cited):
                self.assertEqual(case_citation(read_facts([], item))[0],
                                 f"Doe v. Roe, {cited}.")

    def test_mississippis_and_louisianas_are_docket_numbers(self):
        # Indigo Book table T3.
        marked = ("¶1. Facts.", "¶2. Law.")
        for court, docket, decided, cites, lines, pin, cited in (
                ("miss", "No. 2017–CA–01472–SCT", "2019-11-07",
                 ["281 So. 3d 1001"], marked, "¶ 30",
                 "2017-CA-01472-SCT (¶ 30), 281 So. 3d 1001 (Miss. 2019)"),
                ("missctapp", "97-CP-01004 COA", "1999-02-01", [], marked,
                 "¶ 2", "97-CP-01004-COA (¶ 2) (Miss. Ct. App. 1999)"),
                # Of before they were so cited.
                ("miss", "93-CA-00133-SCT", "1996-03-07",
                 ["671 So. 2d 1305"], (), "1306",
                 "671 So. 2d 1305, 1306 (Miss. 1996)"),
                ("la", "No. 93-C-2345", "1994-07-15", ["650 So. 2d 500"], (),
                 "504", "93-2345 (La. 7/15/94); 650 So. 2d 500, 504"),
                ("lactapp", "98 CA 1399", "1999-09-24",
                 ["754 So. 2d 987"], (), None,
                 "98-1399 (La. App. 1 Cir. 9/24/99); 754 So. 2d 987"),
                ("lactapp", "No. 27,427-CA", "1995-09-27",
                 ["661 So. 2d 654"], (), None,
                 "27,427 (La. App. 2 Cir. 9/27/95); 661 So. 2d 654"),
                ("lactapp", "CA 04-257", "2004-11-03", ["886 So. 2d 1"], (),
                 None, "04-257 (La. App. 3 Cir. 11/3/04); 886 So. 2d 1"),
                ("lactapp", "2008-CA-0174, 2008-CA-0175", "2008-11-26",
                 ["1 So. 3d 557"], (), None,
                 "2008-0174 (La. App. 4 Cir. 11/26/08); 1 So. 3d 557"),
                ("lactapp", "07-CA-552", "2008-03-25", ["984 So. 2d 139"],
                 (), None,
                 "07-552 (La. App. 5 Cir. 3/25/08); 984 So. 2d 139"),
                # Either of two circuits', but for what the opinion says.
                ("lactapp", "97-CA-2622", "1998-03-25", ["709 So. 2d 9"],
                 (), None, "709 So. 2d 9 (La. Ct. App. 1998)"),
                ("lactapp", "97-CA-2622", "1998-03-25", ["709 So. 2d 9"],
                 ("COURT OF APPEAL, FOURTH CIRCUIT",), None,
                 "97-2622 (La. App. 4 Cir. 3/25/98); 709 So. 2d 9")):
            facts = read_facts(
                [Block("p", [Span(line)]) for line in lines],
                {"caseName": "Doe v. Roe", "court_id": court,
                 "citation": cites, "docketNumber": docket,
                 "dateFiled": decided})
            with self.subTest(cited):
                self.assertEqual(case_citation(facts, pin)[0],
                                 f"Doe v. Roe, {cited}.")
                if pin and "¶" in pin:
                    self.assertEqual(facts["pin_kind"], "paragraph")

    def test_edited_ones_keep_the_number_out_of_the_name(self):
        for base, pin, cited in (
                ("98-1399 (La. App. 1 Cir. 9/24/99); 754 So. 2d 987", "990",
                 "98-1399 (La. App. 1 Cir. 9/24/99); 754 So. 2d 987, 990"),
                ("2017-CA-01472-SCT, 281 So. 3d 1001 (Miss. 2019)", "¶ 3",
                 "2017-CA-01472-SCT (¶ 3), 281 So. 3d 1001 (Miss. 2019)"),
                ("2016 UT 20, 372 P.3d 629", "¶¶ 3-5",
                 "2016 UT 20, ¶¶ 3-5, 372 P.3d 629")):
            with self.subTest(base):
                self.assertEqual(
                    format_edited_citation(f"Doe v. Roe, {base}", pin),
                    (f"Doe v. Roe, {cited}.", "Doe v. Roe"))

    def test_the_court_looked_up_brings_the_number_with_it(self):
        # A case found by its citation comes without its court.
        for cites, year, docket, court, before, after in (
                (["754 So. 2d 987"], "1999", "98 CA 1399", "lactapp",
                 "754 So. 2d 987 (1999)",
                 "98-1399 (La. App. 1 Cir. 9/24/99); 754 So. 2d 987"),
                (["2016 UT 20", "372 P.3d 629"], "2016", "20140130", "utah",
                 "372 P.3d 629 (2016)", "2016 UT 20, 372 P.3d 629"),
                (["725 F.3d 1170"], "2013", "11-56573", "ca9",
                 "725 F.3d 1170 (2013)", "725 F.3d 1170 (9th Cir. 2013)")):
            client = Mock()
            client.get_cluster.return_value = {
                "date_filed": f"{year}-09-24", "docket": "https://a/docket/1/"}
            client._get_url.return_value = {
                "court_id": court, "docket_number": docket}
            cited = OpinionCitation([], {
                "caseName": "Doe v. Roe", "citation": cites, "cluster_id": 5,
                "dateFiled": f"{year}-09-24"})
            with self.subTest(after):
                self.assertEqual(cited.automatic(), f"Doe v. Roe, {before}")
                cited.learn(cited.lookup().run(client, None))
                self.assertEqual(cited.automatic(), f"Doe v. Roe, {after}")
                self.assertFalse(cited.lookup().court)

    def test_a_window_named_by_the_number(self):
        for court, docket, cites, title in (
                ("utah", "", ["2016 UT 20", "372 P.3d 629"],
                 "2016 UT 20, 372 P.3d 629"),
                ("la", "2015-C-0316", ["190 So. 3d 1298"],
                 "2015-0316 (La. 5/4/16); 190 So. 3d 1298")):
            with self.subTest(title):
                self.assertEqual(OpinionCitation([], {
                    "caseName": "Doe v. Roe", "court_id": court,
                    "citation": cites, "docketNumber": docket,
                    "dateFiled": "2016-05-04"}).title(),
                    f"Doe v. Roe, {title}")

    def test_pins_are_paragraphs_where_the_court_numbers_them(self):
        def kind(court, number, *texts):
            return read_facts(
                [Block("p", [Span(text)]) for text in texts],
                {"caseName": "Doe v. Roe", "court_id": court,
                 "citation": [number], "dateFiled": "2014-03-01"})["pin_kind"]
        self.assertEqual(kind("utah", "2014 UT 5", "¶ 1 First.",
                              "¶ 2 Second."), "paragraph")
        # Arkansas numbers its opinions, and not their paragraphs.
        self.assertEqual(kind("ark", "2014 Ark. 484", "First.", "Second."),
                         "page")

    def test_a_numbered_opinion_named_in_a_line(self):
        for court, cite in (("me", "2016 ME 156"), ("nd", "2019 ND 220"),
                            ("utahctapp", "2009 UT App 167")):
            with self.subTest(cite):
                self.assertEqual(bluebook_display_name({
                    "caseName": "Doe v. Roe", "citation": [cite],
                    "court_id": court, "dateFiled": f"{cite[:4]}-03-01"}),
                    f"Doe v. Roe, {cite}")

    def test_a_page_pin_where_the_copy_has_no_paragraph_numbers(self):
        for cite, cited in (
                ("979 P.2d 829", "1999 UT 16, 979 P.2d 829, 831"),
                ("1 Mont. 5", "1999 MT 16, 1 Mont. 5, 831, 979 P.2d 829")):
            facts = {"name": "Doe v. Roe", "cite": cite, "court": "",
                     "display_cite": cited.replace(", 831", ""),
                     "year": "1999", "omit_parenthetical": "1",
                     "pin_kind": "page"}
            with self.subTest(cite):
                self.assertEqual(case_citation(facts, "831")[0],
                                 f"Doe v. Roe, {cited}.")

    def test_paragraph_pin_follows_public_domain_cite(self):
        win = cited_reader({
            "name": "State v. Prado",
            "cite": "397 Wis. 2d 719",
            "display_cite": "2021 WI 64, 397 Wis. 2d 719, 960 N.W.2d 869",
            "court": "Wis.", "year": "2021",
            "omit_parenthetical": "1", "pin_kind": "paragraph",
        })

        plain, _rtf = win._case_citation("¶ 12")

        self.assertEqual(
            plain,
            "State v. Prado, 2021 WI 64, ¶ 12, 397 Wis. 2d 719, "
            "960 N.W.2d 869.",
        )


class StateCodeCitationTests(unittest.TestCase):
    def test_floridas_names_its_edition(self):
        # Indigo Book R17.3: "Fla. Stat. § 90.506 (2020)".
        self.assertEqual(
            FlStatuteDoc("90.506", 2020, "").bluebook_cite(),
            "Fla. Stat. § 90.506 (2020)")
        self.assertEqual(
            FlStatuteDoc("90.803", 2024, "").bluebook_cite(("2", "a")),
            "Fla. Stat. § 90.803(2)(a) (2024)")


class NotYetReportedCitationTests(unittest.TestCase):
    """Bluebook 10.8.1(b): an opinion the reporters have not reached is cited
    by docket number and exact date.  Clark v. Sweeney was decided in
    November 2025 and has no U.S. Reports page — the Court prints
    "606 U. S. ____" — so the app used to print no citation at all."""

    @staticmethod
    def _blocks():
        return [
            Block("center", [Span(
                "TERENCE CLARK, DIRECTOR, PRINCE GEORGE'S COUNTY DEPARTMENT "
                "OF CORRECTIONS, ET AL., v. JEREMIAH ANTOINE SWEENEY."
            )]),
            Block("center", [Span("No. 25-52.")]),
            Block("center", [Span("Supreme Court of the United States.")]),
            Block("center", [Span("Decided November 24, 2025.")]),
        ]

    def test_docket_and_decision_date_are_read_from_the_opinion(self):
        blocks = self._blocks()
        self.assertEqual(docket_cite({}, blocks), "No. 25-52")
        self.assertEqual(decision_date_paren({}, blocks), "Nov. 24, 2025")

    def test_the_search_result_supplies_them_when_the_header_does_not(self):
        self.assertEqual(docket_cite({"docketNumber": "25-52"}, []),
                         "No. 25-52")
        self.assertEqual(decision_date_paren({"dateFiled": "2025-11-24"}, []),
                         "Nov. 24, 2025")

    def test_a_consolidated_docket_line_cites_only_the_first(self):
        blocks = [Block("center", [Span("Nos. 24-1287, 25-250.")])]
        self.assertEqual(docket_cite({}, blocks), "No. 24-1287")

    def test_an_application_docket_is_recognized(self):
        blocks = [Block("center", [Span("No. 24A1007 24-1177.")])]
        self.assertEqual(docket_cite({}, blocks), "No. 24A1007")

    def test_a_bare_year_is_not_enough_for_a_docket_citation(self):
        # Without the day there is no rule-10.8.1(b) parenthetical to print,
        # and a bare year belongs to a reported cite.
        self.assertEqual(decision_date_paren({"dateFiled": "2025"}, []), "")

    def test_the_citation_reads_as_the_rule_prints_it(self):
        win = cited_reader({
            "name": "Clark v. Sweeney", "cite": "", "display_cite": "",
            "court": "", "year": "2025",
            "docket_cite": "No. 25-52",
            "docket_paren": "U.S. Nov. 24, 2025",
            "omit_parenthetical": "", "pin_kind": "page",
        })

        self.assertEqual(
            win._case_citation(None)[0],
            "Clark v. Sweeney, No. 25-52 (U.S. Nov. 24, 2025).",
        )
        self.assertEqual(
            win._case_citation(None, writer="per curiam")[0],
            "Clark v. Sweeney, No. 25-52 (U.S. Nov. 24, 2025) (per curiam).",
        )
        self.assertEqual(
            win.citation.automatic(),
            "Clark v. Sweeney, No. 25-52 (U.S. Nov. 24, 2025)",
        )

    def test_a_reported_opinion_is_untouched(self):
        win = cited_reader({
            "name": "Carpenter v. United States", "cite": "585 U.S. 296",
            "display_cite": "585 U.S. 296", "court": "", "year": "2018",
            "docket_cite": "", "docket_paren": "",
            "omit_parenthetical": "", "pin_kind": "page",
        })

        self.assertEqual(
            win._case_citation(None)[0],
            "Carpenter v. United States, 585 U.S. 296 (2018).",
        )


class CitationParentheticalOrderTests(unittest.TestCase):
    """The copied citation's parentheticals in rule 1.5(b)'s order: date,
    writer, omission, then the quotation of a parenthetical copy — and an
    edited citation's subsequent history after all of them."""

    @staticmethod
    def _window(edited: str = "", *parts):
        win = cited_reader({
            "name": "Wolf v. Colorado", "cite": "338 U.S. 25",
            "display_cite": "338 U.S. 25", "court": "", "year": "1949",
            "docket_cite": "", "docket_paren": "",
            "omit_parenthetical": "", "pin_kind": "page",
        }, *parts, edited=edited)
        return win

    def test_a_pin_on_the_first_page_repeats_it(self):
        # Rule 3.2(a): a passage on the case's first page is cited "338 U.S.
        # 25, 25", not left without a pin — as an edited citation is too.
        self.assertEqual(self._window()._case_citation("25")[0],
                         "Wolf v. Colorado, 338 U.S. 25, 25 (1949).")
        self.assertEqual(self._window()._case_citation("25-26")[0],
                         "Wolf v. Colorado, 338 U.S. 25, 25-26 (1949).")
        edited = self._window("Wolf v. Colorado, 338 U.S. 25 (1949)")
        self.assertEqual(edited._case_citation("25")[0],
                         "Wolf v. Colorado, 338 U.S. 25, 25 (1949).")
        # No selection, no pin: the case cited as a whole.
        self.assertEqual(self._window()._case_citation(None)[0],
                         "Wolf v. Colorado, 338 U.S. 25 (1949).")

    def test_en_banc_comes_first(self):
        line = SimpleNamespace(text=lambda: "Argued En Banc May 20, 2010.")
        win = self._window("", SimpleNamespace(kind="header", blocks=[line]))
        win.citation.facts.update({
            "name": "United States v. Skoien", "cite": "614 F.3d 638",
            "display_cite": "614 F.3d 638", "court": "7th Cir.",
            "year": "2010", "court_id": "ca7"})
        plain, _rtf = win._case_citation(
            "640", "Sykes, J., dissenting", omissions=("footnote omitted",))
        self.assertEqual(
            plain,
            "United States v. Skoien, 614 F.3d 638, 640 (7th Cir. 2010) "
            "(en banc) (Sykes, J., dissenting) (footnote omitted).")
        # An edited citation is the user's own: nothing is added to it.
        win.citation.edited = (
            "United States v. Skoien, 614 F.3d 638 (7th Cir. 2010)")
        self.assertEqual(win._case_citation(None)[0],
                         "United States v. Skoien, 614 F.3d 638 "
                         "(7th Cir. 2010).")

    def test_in_chambers_wherever_the_citation_is_taken(self):
        # Maryland v. King, 567 U.S. 1301 (2012): from its caption as from
        # its opinion, the writer's place in rule 1.5(b)'s order.
        head = OpinionPart("Header", "header", [
            Block("para", [Span("Opinion in Chambers")])])
        lead = OpinionPart("Majority Opinion", "majority", [
            Block("para", [Span("CHIEF JUSTICE ROBERTS, Circuit Justice.")])])
        win = self._window("", head, lead)
        win.citation.facts.update({
            "name": "Maryland v. King", "cite": "567 U.S. 1301",
            "display_cite": "567 U.S. 1301", "year": "2012"})
        plain, _rtf = win._case_citation(
            "1303", "", omissions=("footnote omitted",),
            explanatory=("granting a stay", "granting a stay"))
        self.assertEqual(
            plain,
            "Maryland v. King, 567 U.S. 1301, 1303 (2012) (Roberts, C.J., in "
            "chambers) (footnote omitted) (granting a stay).")
        # An edited citation that says so already is not told twice.
        win.citation.edited = (
            "Maryland v. King, 567 U.S. 1301 (2012) (Roberts, C.J., in "
            "chambers)")
        self.assertEqual(
            win._case_citation("1303")[0],
            "Maryland v. King, 567 U.S. 1301, 1303 (2012) (Roberts, C.J., in "
            "chambers).")

    def test_writer_then_omission(self):
        plain, rtf = self._window()._case_citation(
            "47", "Rutledge, J., dissenting", omissions=("footnote omitted",))
        self.assertEqual(
            plain,
            "Wolf v. Colorado, 338 U.S. 25, 47 (1949) "
            "(Rutledge, J., dissenting) (footnote omitted).",
        )
        self.assertIn("(Rutledge, J., dissenting) (footnote omitted).", rtf)

    def test_the_quotation_follows_the_writer(self):
        plain, rtf = self._window()._case_citation(
            "47", "Rutledge, J., dissenting", inline=True,
            explanatory=("“It’s so.” (footnote omitted)",
                         "\\u8220?It\\u8217?s so.\\u8221? (footnote omitted)"),
        )
        self.assertEqual(
            plain,
            "Wolf v. Colorado, 338 U.S. 25, 47 (1949) "
            "(Rutledge, J., dissenting) (“It’s so.” (footnote omitted)).",
        )
        self.assertTrue(rtf.startswith(" {\\i Wolf v. Colorado}"))
        self.assertTrue(rtf.endswith(
            "(Rutledge, J., dissenting) (\\u8220?It\\u8217?s so.\\u8221? "
            "(footnote omitted))."))

    def test_the_quotation_precedes_an_edited_citations_history(self):
        win = self._window(
            "Wolf v. Colorado, 338 U.S. 25 (1949), "
            "overruled by Mapp v. Ohio, 367 U.S. 643 (1961)")
        plain, rtf = win._case_citation(
            "47", "Rutledge, J., dissenting",
            explanatory=("“So.”", "\\u8220?So.\\u8221?"),
        )
        self.assertEqual(
            plain,
            "Wolf v. Colorado, 338 U.S. 25, 47 (1949) "
            "(Rutledge, J., dissenting) (“So.”), "
            "overruled by Mapp v. Ohio, 367 U.S. 643 (1961).",
        )
        self.assertIn(
            "(Rutledge, J., dissenting) (\\u8220?So.\\u8221?), overruled by",
            rtf)

    def test_history_takes_the_typographic_apostrophe(self):
        win = self._window(
            "Wolf v. Colorado, 338 U.S. 25 (1949), aff'g 187 P.2d 926 "
            "(Colo. 1947)")
        plain, _rtf = win._case_citation(None, "Rutledge, J., dissenting")
        self.assertEqual(
            plain,
            "Wolf v. Colorado, 338 U.S. 25 (1949) (Rutledge, J., dissenting), "
            "aff’g 187 P.2d 926 (Colo. 1947).",
        )


class MappedUsReportsCitationTests(unittest.TestCase):
    @staticmethod
    def _window():
        win = cited_reader({
            "name": "Ramos v. Louisiana",
            "cite": "140 S. Ct. 1390",
            "display_cite": "140 S. Ct. 1390",
            "court": "",
            "year": "2020",
            "omit_parenthetical": "",
            "pin_kind": "page",
        })
        return win

    def test_copy_only_override_uses_us_reporter_and_pin(self):
        plain, _rtf = self._window()._case_citation(
            "91", report="590 U.S. 83",
        )
        self.assertEqual(
            plain, "Ramos v. Louisiana, 590 U.S. 83, 91 (2020)."
        )

    def test_manual_citation_remains_authoritative(self):
        win = self._window()
        win.citation.edited = (
            "Ramos v. Louisiana, 140 S. Ct. 1390 (2020)"
        )
        plain, _rtf = win._case_citation(
            "1395", report="590 U.S. 83",
        )
        self.assertEqual(
            plain, "Ramos v. Louisiana, 140 S. Ct. 1390, 1395 (2020)."
        )


class PdfFirstLocationPipelineTests(unittest.TestCase):
    @staticmethod
    def _glyphs(text, y):
        return [
            (
                char,
                (
                    72.0 + index * 5.0,
                    y,
                    77.0 + index * 5.0,
                    y + 10.0,
                ),
            )
            for index, char in enumerate(text)
        ]

    def test_discovered_text_and_extracted_pages_build_switch_map(self):
        first = (
            "The first reporter page explains the distinctive federal "
            "jurisdictional question."
        )
        second = (
            "The next reporter page applies the governing rule and affirms "
            "the judgment."
        )
        source = CasePdfTextSource(
            "case_law", "Text", "static.case.law", "case.json",
            f"{first} *899 {second}", {}, [], [],
        )
        win = object.__new__(PdfWindow)
        win._url = static_case_law_url("754 F.2d 898")
        win._text_source = source
        win._pdf_text_pages = [
            self._glyphs(first, 700.0),
            self._glyphs(second, 700.0),
        ]
        win._location_map = None
        win._location_map_running = False
        win._post = lambda fn, *args: fn(*args)

        class ImmediateThread:
            def __init__(self, target, **_kwargs):
                self.target = target

            def start(self):
                self.target()

        with patch("courtlistener_gui.threading.Thread", ImmediateThread):
            win._maybe_start_location_map()

        self.assertIsNotNone(win._location_map)
        self.assertTrue(win._location_map.navigation_ready)
        self.assertEqual(
            [row.reporter_page for row in win._location_map.boundaries],
            [898, 899],
        )

    def test_sct_stars_under_us_pdf_enable_us_mapping_without_false_exacts(self):
        first = (
            "The opening Supreme Court page explains the distinctive "
            "constitutional question and relevant history."
        )
        second = (
            "The following Supreme Court page applies that history and "
            "announces the controlling judgment."
        )
        source = CasePdfTextSource(
            "courtlistener", "Text", "CourtListener", "opinion",
            f"*1390 {first} *1391 {second}",
            {"citation": ["140 S. Ct. 1390", "590 U.S. 83"]},
            [], [],
        )
        win = object.__new__(PdfWindow)
        win._url = static_case_law_url("590 U.S. 83")
        win._text_source = source
        win._pdf_text_pages = [
            self._glyphs(first, 700.0),
            self._glyphs(second, 700.0),
        ]
        win._location_map = None
        win._location_map_running = False
        win._post = lambda fn, *args: fn(*args)

        class ImmediateThread:
            def __init__(self, target, **_kwargs):
                self.target = target

            def start(self):
                self.target()

        with patch("courtlistener_gui.threading.Thread", ImmediateThread):
            win._maybe_start_location_map()

        self.assertEqual(
            win._location_map.native_cite, "140 S. Ct. 1390"
        )
        self.assertTrue(win._location_map.navigation_ready)
        self.assertTrue(win._location_map.copy_ready)
        self.assertEqual(win._location_map.copy_cite, "590 U.S. 83")
        self.assertTrue(all(
            not row.exact for row in win._location_map.boundaries
        ))


@unittest.skipUnless(HAVE_PDFIUM, "pypdfium2 not installed")
class PdfLocationAnalysisPipelineTests(unittest.TestCase):
    @staticmethod
    def _pdf(*page_lines):
        """Small multi-page PDF used by the real pdfium extractor."""
        objects = [
            b"<</Type/Catalog/Pages 2 0 R>>",
            (
                b"<</Type/Pages/Kids[3 0 R 4 0 R]/Count 2>>"
            ),
            (
                b"<</Type/Page/Parent 2 0 R/MediaBox[0 0 612 792]"
                b"/Resources<</Font<</F1 7 0 R>>>>/Contents 5 0 R>>"
            ),
            (
                b"<</Type/Page/Parent 2 0 R/MediaBox[0 0 612 792]"
                b"/Resources<</Font<</F1 7 0 R>>>>/Contents 6 0 R>>"
            ),
        ]
        for line in page_lines:
            escaped = str(line).replace("\\", "\\\\").replace("(", "\\(") \
                .replace(")", "\\)")
            stream = (
                f"BT /F1 12 Tf 72 700 Td ({escaped}) Tj ET"
            ).encode("latin-1")
            objects.append(
                b"<</Length %d>>stream\n" % len(stream)
                + stream + b"\nendstream"
            )
        objects.append(b"<</Type/Font/Subtype/Type1/BaseFont/Helvetica>>")
        out = bytearray(b"%PDF-1.4\n")
        offsets = []
        for number, body in enumerate(objects, start=1):
            offsets.append(len(out))
            out += b"%d 0 obj" % number + body + b"endobj\n"
        xref = len(out)
        out += b"xref\n0 %d\n" % (len(objects) + 1)
        out += b"0000000000 65535 f \n"
        for offset in offsets:
            out += b"%010d 00000 n \n" % offset
        out += (
            b"trailer<</Size %d/Root 1 0 R>>\nstartxref\n%d\n%%%%EOF\n"
            % (len(objects) + 1, xref)
        )
        return bytes(out)

    @staticmethod
    def _window(text):
        win = object.__new__(ReaderWindow)
        win.citation = citation({"cite": "754 F.2d 898"})
        win._item = {}
        win.copies = copies(scholar=False, plain=text)
        win._post = lambda fn, *args: fn(*args)
        win.scan_places = Mock()
        win._saved_pages = Mock()
        win._readings = scan_reading.ScanReadings(
            win._post, sources=win._texts_to_align,
            cite_of=case_law_reporter_cite, state_court=lambda: False,
            shown_url=lambda: "", aligned=win._scan_aligned)
        return win

    def test_real_extraction_reaches_cache_callback_and_location_map(self):
        first = (
            "The first reporter page explains the distinctive federal "
            "jurisdictional question."
        )
        second = (
            "The next reporter page applies the governing rule and affirms "
            "the judgment."
        )
        win = self._window(f"{first} *899 {second}")
        callback = Mock()

        class ImmediateThread:
            def __init__(self, target, **_kwargs):
                self.target = target

            def start(self):
                self.target()

        url = static_case_law_url("754 F.2d 898")
        with patch("scan_reading.threading.Thread", ImmediateThread):
            win._readings.show(self._pdf(first, second), url, callback)

        found = win._readings.map_for("courtlistener")
        self.assertEqual([row.reporter_page for row in found.boundaries],
                         [898, 899])
        self.assertIs(win._readings.map_for("courtlistener", url), found)
        (result,), _known = callback.call_args
        self.assertEqual(len(result["pages"]), 2)
        win.scan_places.install.assert_called_once_with()


def _scholar_page(cite_line: str, caption: str, *court_lines: str) -> str:
    centers = "".join(f"<center>{line}</center>" for line in court_lines)
    return (f'<div id="gs_opinion"><center><b>{cite_line}</b></center>'
            f'<center><h3 id="gsl_case_name">{caption}</h3></center>'
            f"{centers}<p>Opinion.</p></div>")


class TrialCourtParentheticalTests(unittest.TestCase):
    """A B.R. or F. Supp. citation says nothing of the court, so the
    parenthetical must (rule 10.4(a)) — In re Gill, 93 B.R. 684, was named
    "(1988)" for its file and in the opinion database."""

    GILL = _scholar_page(
        "93 B.R. 684 (1988)",
        "In re Scott Jay GILL &amp; Jane Phyllis Gill, Debtors.<br/>BECK "
        "MOTORS, INC., Plaintiff,<br/>v.<br/>Scott Jay GILL &amp; Jane "
        "Phyllis Gill, Defendants.",
        "Bankruptcy No. 88-01939-C, Adv. No. 88-0584-C.",
        "United States Bankruptcy Court, W.D. Missouri, C.D.",
        "December 8, 1988.")

    def test_the_file_name_gives_the_court(self):
        from google_scholar import parse_opinion_blocks
        item = scholar_item_from_blocks(parse_opinion_blocks(self.GILL))
        self.assertEqual(bluebook_display_name(item),
                         "Beck Motors, Inc. v. Gill (In re Gill), 93 B.R. "
                         "684 (Bankr. W.D. Mo. 1988)")

    def test_so_does_the_saved_record(self):
        from opinion_db import extract_record
        record = extract_record(
            "https://scholar.google.com/scholar_case?case=11", self.GILL)
        self.assertEqual(record["court"], "mowb")

    def test_a_court_named_in_a_caption_is_not_the_court(self):
        from google_scholar import parse_opinion_blocks
        from opinion_db import _court_from_header
        # Nixon v. Sirica, 487 F.2d 700 (D.C. Cir. 1973), names the district
        # judge in its caption; In re Combustion Engineering, 391 F.3d 190
        # (3d Cir. 2004), the bankruptcy court.  The court of appeals each
        # header names is the court.
        for page, court in (
                (_scholar_page(
                    "487 F.2d 700 (1973)",
                    "Richard M. NIXON, Petitioner, v. The Honorable John J. "
                    "SIRICA, United States District Judge for the District "
                    "of Columbia, Respondent.",
                    "United States Court of Appeals, District of Columbia "
                    "Circuit."), "cadc"),
                (_scholar_page(
                    "391 F.3d 190 (2004)",
                    "In re: COMBUSTION ENGINEERING, INC. Certain Claimants, "
                    "filed in the Bankruptcy Court for the District of "
                    "Delaware, Appellants.",
                    "United States Court of Appeals, Third Circuit."), "ca3")):
            with self.subTest(page=page[60:110]):
                self.assertEqual(
                    _court_from_header(parse_opinion_blocks(page)), court)

    def test_a_saved_circuit_opinion_names_its_court(self):
        # In re 2016 Primary Election, 836 F.3d 584, was saved with no court,
        # and cited "(2016)" wherever the saved record was cited from.
        from opinion_db import extract_record
        record = extract_record(
            "https://scholar.google.com/scholar_case?case=12", _scholar_page(
                "836 F.3d 584 (2016)", PRIMARY_ELECTION_CAPTION,
                "United States Court of Appeals, Sixth Circuit."))
        self.assertEqual(record["court"], "ca6")
        self.assertEqual(record["name"], "In re 2016 Primary Election")
        self.assertEqual(bluebook_display_name({
            "caseName": record["name"], "citation": record["cites"],
            "court_id": record["court"], "dateFiled": "2016-09-06"}),
            "In re 2016 Primary Election, 836 F.3d 584 (6th Cir. 2016)")
        from court_catalog import circuit_court_id
        for line, court in (
                ("United States Court of Appeals, Sixth Circuit.", "ca6"),
                ("United States Court of Appeals for the Ninth Circuit",
                 "ca9"),
                ("United States Circuit Court of Appeals, Second Circuit.",
                 "ca2"),
                ("United States Court of Appeals, Federal Circuit.", "cafc"),
                ("United States Court of Appeals, District of Columbia "
                 "Circuit.", "cadc"),
                # Not courts of appeals of the United States.
                ("Court of Appeals of New York.", ""),
                ("Court of Appeals of the District of Columbia.", "")):
            with self.subTest(line=line):
                self.assertEqual(circuit_court_id(line), court)


# The Sixth Circuit's caption of a matter with no adversary: the matter in
# capitals, then the parties appealing, each with its docket number.
PRIMARY_ELECTION_CAPTION = (
    "IN RE: 2016 PRIMARY ELECTION.<br/>Hamilton County Board of Elections "
    "(16-3350); Ohio Secretary Of State (16-3352); Butler County Board of "
    "Elections (16-3357), Appellants.")


class LinkedCompanionCaptionTests(unittest.TestCase):
    """People v. Kevorkian, 447 Mich. 436 (1994), had been cited "People v.
    Kevorkian Hobbins v. Att'y Gen.": Scholar sets the case decided with it
    under its caption, line by line with no period between them, as a link
    to that case's own page."""

    LINK = "https://scholar.google.com/scholar_case?case=1757080233558204307"

    def _caption(self, link_first=False):
        def span(text, linked):
            return Span(text, bold=True, link=self.LINK if linked else "")
        lines = [("PEOPLE", link_first), ("v.", link_first),
                 ("KEVORKIAN", link_first), ("HOBBINS", True), ("v.", True),
                 ("ATTORNEY GENERAL", True)]
        spans = []
        for text, linked in lines:
            spans += [span(text, linked), Span("\n")]
        return [Block("center", [Span("447 Mich. 436 (1994)")]),
                Block("center", spans[:-1])]

    def test_the_linked_case_is_another(self):
        from opinion_db import _caption_name
        blocks = self._caption()
        self.assertEqual(abbreviate_case_name(scholar_caption_name(blocks)),
                         "People v. Kevorkian")
        self.assertEqual(abbreviate_case_name(
            normal_case_caption(_caption_name(blocks))), "People v. Kevorkian")

    def test_a_caption_linked_throughout_is_its_own(self):
        from scholar_caption import caption_text
        spans = []
        for text in ("PEOPLE OF THE STATE OF MICHIGAN,", "v.",
                     "JACK KEVORKIAN,", "Defendant-Appellee."):
            spans += [Span(text, link=self.LINK), Span("\n")]
        self.assertIn("Defendant-Appellee",
                      caption_text(Block("center", spans[:-1])))
        self.assertNotIn("HOBBINS", caption_text(self._caption()[1]))

    def test_unlinked_the_line_break_parts_them(self):
        blocks = self._caption(link_first=True)
        self.assertEqual(abbreviate_case_name(scholar_caption_name(blocks)),
                         "People v. Kevorkian")


class LineBreakCompanionCaptionTests(unittest.TestCase):
    """Hobbins v. Attorney General, 205 Mich. App. 194 (1994), had been cited
    "Hobbins v. Att'y Gen. People v. Kevorkian No 2": its caption sets the
    case decided with it on the lines below, unlinked, with no period
    between the two — only a line break."""

    @staticmethod
    def _blocks(*lines):
        spans = []
        for text in lines:
            spans += [Span(text, bold=True), Span("\n")]
        return [Block("center", [Span("205 Mich. App. 194 (1994)")]),
                Block("center", spans[:-1])]

    def _name(self, *lines):
        return abbreviate_case_name(scholar_caption_name(self._blocks(*lines)))

    def test_the_second_case_is_dropped(self):
        from opinion_db import _caption_name
        blocks = self._blocks("HOBBINS", "v.", "ATTORNEY GENERAL", "PEOPLE",
                              "v.", "KEVORKIAN NO 2")
        self.assertEqual(abbreviate_case_name(scholar_caption_name(blocks)),
                         "Hobbins v. Att'y Gen.")
        self.assertEqual(abbreviate_case_name(
            normal_case_caption(_caption_name(blocks))),
            "Hobbins v. Att'y Gen.")

    def test_a_third_party_chain_ends_at_its_second_v(self):
        # Fitzmaurice v. Calmar S.S. Corp., 198 F. Supp. 304: "John
        # FITZMAURICE / v. / CALMAR STEAMSHIP CORPORATION / v. / NACIREMA
        # OPERATING COMPANY." — the impleaded third party is no part of it.
        self.assertEqual(
            self._name("John FITZMAURICE", "v.", "CALMAR STEAMSHIP CORPORATION",
                       "v.", "NACIREMA OPERATING COMPANY."),
            "Fitzmaurice v. Calmar S.S. Corp.")

    def test_lines_that_carry_on_a_party(self):
        from bluebook_names import first_case_lines
        caption = "\n".join([
            "JOHN DOE,", "v.", "BOARD OF EDUCATION", "OF THE CITY OF NEW YORK",
            "and Richard Roe,", "Defendants-Appellees", "MARY MAJOR", "v.",
            "BOARD OF EDUCATION"])
        self.assertEqual(first_case_lines(caption).split("\n")[-1],
                         "Defendants-Appellees")

    def test_one_case_is_left_whole(self):
        from bluebook_names import first_case_lines
        for caption in (
                "Jason WOLFORD; Alison Wolford,\nPlaintiffs-Appellees,\nv.\n"
                "Anne E. LOPEZ,\nDefendant-Appellant.\nAARP,\nAmicus Curiae.",
                "CITIZENS against RENT CONTROL\nv.\nCITY OF BERKELEY",
                "SMITH\nv.\nJONES.\nBROWN\nv.\nGREEN."):
            self.assertEqual(first_case_lines(caption), caption)

    def test_a_capital_v_that_is_an_initial(self):
        from bluebook_names import first_case_lines
        # Scholar's own separators are lowercase: there a capital "V." is a
        # middle initial, never a second case ("Mark V. Chapin", 505 F.
        # Supp. 3d 879).
        caption = ("JOHN DOE,\nv.\nHENNEPIN COUNTY and Mark V. Chapin,\n"
                   "Auditor-Treasurer, Defendants")
        self.assertEqual(first_case_lines(caption), caption)
        # A source that capitalizes its separators is parted at the second.
        self.assertEqual(
            first_case_lines("JOHN DOE, PLAINTIFF, V. RICHARD ROE\n"
                             "MARY MAJOR, PLAINTIFF, V. RICHARD ROE"),
            "JOHN DOE, PLAINTIFF, V. RICHARD ROE")
        self.assertEqual(
            first_case_lines("LAW OFFICES OF CURTIS V. TRINKO\n"
                             "JOHN DOE V. RICHARD ROE"),
            "LAW OFFICES OF CURTIS V. TRINKO\nJOHN DOE V. RICHARD ROE")

    def test_a_name_with_a_v_without_its_period(self):
        self.assertEqual(abbreviate_case_name("People v Kevorkian"),
                         "People v. Kevorkian")
        self.assertEqual(abbreviate_case_name("Smith vs Jones"),
                         "Smith v. Jones")

    def test_the_old_reports_against(self):
        # Alone on its line, as the earliest reports set it ("CHIRAC and
        # Others against REINICKER", 24 U.S. 280) — within one, a lowercase
        # "against" may be a party's own.
        self.assertEqual(self._name("HOBBINS", "against", "ATTORNEY GENERAL",
                                    "PEOPLE", "against", "KEVORKIAN"),
                         "Hobbins v. Att'y Gen.")


class InReMatterNameTests(unittest.TestCase):
    """In re 2016 Primary Election, 836 F.3d 584 (6th Cir. 2016), had been
    cited "In re 2016 Primary Election. Hamilton Cnty. Bd. of Elections
    (16-3350); Ohio Sec'y of State (16-3352); …": a matter's name can open
    with a number, and the parties appealing it are no part of it."""

    def test_the_caption(self):
        from google_scholar import parse_opinion_blocks
        blocks = parse_opinion_blocks(
            _scholar_page("836 F.3d 584 (2016)", PRIMARY_ELECTION_CAPTION))
        self.assertEqual(abbreviate_case_name(scholar_caption_name(blocks)),
                         "In re 2016 Primary Election")

    def test_a_name_stored_with_the_parties(self):
        self.assertEqual(abbreviate_case_name(
            "In re 2016 Primary Election. Hamilton Cnty. Bd. of Elections "
            "(16-3350); Ohio Sec'y of State (16-3352); Butler Cnty. Bd. of "
            "Elections (16-3357)"), "In re 2016 Primary Election")


class PeriodicalWordsInPartyNamesTests(unittest.TestCase):
    """Since the 21st edition, table T6 takes in the periodical-title
    words of the old T13.2, and abbreviates a party's name with them too."""

    def test_journal_and_review(self):
        for name, cited in (
                # The Bluebook's own example of the merged table at work.
                ("Clark County School District v. Las Vegas Review-Journal",
                 "Clark Cnty. Sch. Dist. v. Las Vegas Rev.-J."),
                ("Milkovich v. Lorain Journal Co.",
                 "Milkovich v. Lorain J. Co."),
                ("Doe v. Wall Street Journal", "Doe v. Wall St. J."),
                ("Smith v. Board of Review", "Smith v. Bd. of Rev.")):
            with self.subTest(name=name):
                self.assertEqual(abbreviate_case_name(name), cited)

    def test_the_other_periodical_words(self):
        for name, cited in (
                ("Chicago Tribune Co. v. Bridgestone/Firestone, Inc.",
                 "Chi. Trib. Co. v. Bridgestone/Firestone, Inc."),
                ("Reader's Digest Association, Inc. v. Conservative "
                 "Digest, Inc.",
                 "Reader's Dig. Ass'n v. Conservative Dig., Inc."),
                ("Modern Woodmen of America v. Mixer",
                 "Mod. Woodmen of Am. v. Mixer"),
                ("Smith v. American Library Association",
                 "Smith v. Am. Libr. Ass'n"),
                ("Jones v. Publishers Weekly, Inc.",
                 "Jones v. Publishers Wkly., Inc."),
                ("Smith v. Business Week", "Smith v. Bus. Wk."),
                ("Doe v. Friends of the Libraries",
                 "Doe v. Friends of the Librs.")):
            with self.subTest(name=name):
                self.assertEqual(abbreviate_case_name(name), cited)

    def test_the_rest_of_the_old_periodical_table(self):
        for name, cited in (
                ("Hustler Magazine, Inc. v. Falwell",
                 "Hustler Mag., Inc. v. Falwell"),
                ("Guaranty Trust Co. v. York", "Guar. Tr. Co. v. York"),
                ("Thomas v. Review Board of the Indiana Employment Security "
                 "Division", "Thomas v. Rev. Bd. of the Ind. Emp. Sec. Div."),
                ("Reporters Committee for Freedom of the Press v. Doe",
                 "Reps. Comm. for Freedom of the Press v. Doe"),
                ("First English Evangelical Lutheran Church of Glendale v. "
                 "County of Los Angeles",
                 "First Eng. Evangelical Lutheran Church of Glendale v. "
                 "County of Los Angeles"),
                ("In re Grand Jury Proceedings", "In re Grand Jury Proc."),
                ("Doe v. Historical Society", "Doe v. Hist. Soc'y"),
                ("Doe v. Special School District", "Doe v. Spec. Sch. Dist."),
                ("Doe v. Children's Hospital", "Doe v. Child.'s Hosp."),
                ("Smith v. National Legislative Assembly",
                 "Smith v. Nat'l Legis. Assemb.")):
            with self.subTest(name=name):
                self.assertEqual(abbreviate_case_name(name), cited)

    def test_plurals_the_table_spells_out(self):
        # "J." has no plural, and "Couns." is already one, as "Sess." is.
        self.assertEqual(abbreviate_case_name("Doe v. Medical Journals, Inc."),
                         "Doe v. Med. J., Inc.")
        self.assertEqual(
            abbreviate_case_name("Brown v. Counselors of Real Estate"),
            "Brown v. Couns. of Real Est.")
        self.assertEqual(
            abbreviate_case_name("Doe v. Board of Sessions"),
            "Doe v. Bd. of Sess.")
        self.assertEqual(
            abbreviate_case_name("Students Challenging Regulatory Agency "
                                 "Procedures v. Doe"),
            "Students Challenging Regul. Agency Procs. v. Doe")

    def test_university_keeps_its_case_name_form(self):
        self.assertEqual(abbreviate_case_name("Doe v. Harvard University"),
                         "Doe v. Harvard Univ.")

    def test_a_hyphenated_name_keeps_its_last_abbreviation_s_period(self):
        self.assertEqual(abbreviate_case_name("Smith-Jones v. Doe."),
                         "Smith-Jones v. Doe")


class LimitedTests(unittest.TestCase):
    """Canadian Aviator, Ltd. v. United States, 324 U.S. 215 (1945): the
    report's "CANADIAN AVIATOR, LIMITED" lost its "Limited" as though it
    were a co-party, and the case was cited "Can. Aviator v. United States".
    Rule 10.2.1(h) and table T6: "Limited" is "Ltd.", omitted only beside
    a word that already marks a business firm ("Co.", "Corp.", "Ass'n",
    "Bros.", "R.R.")."""

    def test_the_caption(self):
        from google_scholar import parse_opinion_blocks
        blocks = parse_opinion_blocks(_scholar_page(
            "324 U.S. 215 (1945)",
            "CANADIAN AVIATOR, LIMITED<br/>v.<br/>UNITED STATES."))
        self.assertEqual(abbreviate_case_name(scholar_caption_name(blocks)),
                         "Can. Aviator, Ltd. v. United States")

    def test_kept_as_ltd_with_no_other_mark_of_a_firm(self):
        for name, cited in (
                ("Canadian Aviator, Limited v. United States",
                 "Can. Aviator, Ltd. v. United States"),
                ("Jones v. Barclays Bank Limited",
                 "Jones v. Barclays Bank Ltd.")):
            with self.subTest(name=name):
                self.assertEqual(abbreviate_case_name(name), cited)

    def test_omitted_beside_one(self):
        for name, cited in (
                ("Smith Shipping Co., Limited v. Jones",
                 "Smith Shipping Co. v. Jones"),
                ("Acme Association, Limited v. Jones", "Acme Ass'n v. Jones"),
                ("Great Western Railway, Limited v. Jones",
                 "Great W. Ry. v. Jones"),
                ("Jones v. Chesapeake & Ohio Railway, Inc.",
                 "Jones v. Chesapeake & Ohio Ry.")):
            with self.subTest(name=name):
                self.assertEqual(abbreviate_case_name(name), cited)

    def test_a_spaced_company_form_is_kept(self):
        # The U.S. Reports space a dotted form's letters: "S. A." was read as
        # no company form at all, and dropped as a co-party — Helicopteros
        # Nacionales de Colombia, S.A. v. Hall, 466 U.S. 408 (1984), was
        # cited without its "S.A.".  No firm word ("Co.", "Corp.") precedes
        # it, so rule 10.2.1(h) keeps it.
        from google_scholar import parse_opinion_blocks
        for report, caption, cited in (
                ("466 U.S. 408 (1984)",
                 "HELICOPTEROS NACIONALES DE COLOMBIA, S. A.<br/>v.<br/>"
                 "HALL ET AL.",
                 "Helicopteros Nacionales de Colom., S.A. v. Hall"),
                ("564 U.S. 915 (2011)",
                 "GOODYEAR DUNLOP TIRES OPERATIONS, S. A., ET AL.<br/>v.<br/>"
                 "BROWN ET UX.",
                 "Goodyear Dunlop Tires Operations, S.A. v. Brown"),
                ("527 U.S. 308 (1999)",
                 "GRUPO MEXICANO DE DESARROLLO, S. A., ET AL.<br/>v.<br/>"
                 "ALLIANCE BOND FUND, INC., ET AL.",
                 "Grupo Mexicano de Desarrollo, S.A. v. All. Bond Fund, "
                 "Inc.")):
            with self.subTest(report=report):
                blocks = parse_opinion_blocks(_scholar_page(report, caption))
                self.assertEqual(
                    abbreviate_case_name(scholar_caption_name(blocks)), cited)

    def test_so_is_every_spaced_form(self):
        from scholar_caption import caption_party
        for side, party in (
                ("ACME, L. L. C.", "Acme, L. L. C."),
                ("CHASE BANK, N. A.", "Chase Bank, N. A."),
                ("ACME, A. G.", "Acme, A. G."),
                ("ACME, S. P. A.", "Acme, S. P. A."),
                # A "V." closing one is a letter of it, not another case's
                # "v.".
                ("ACME HOLDING, B. V.", "Acme Holding, B. V."),
                ("ACME, N. V., ET AL.", "Acme, N. V."),
                ("PETROLEOS MEXICANOS, S. A. DE C. V.",
                 "Petroleos Mexicanos, S. A. de C. V.")):
            with self.subTest(side=side):
                self.assertEqual(caption_party(side), party)
        self.assertEqual(
            abbreviate_case_name("Petroleos Mexicanos, S. A. de C. V. v. "
                                 "Smith"),
            "Petroleos Mexicanos, S.A. de C.V. v. Smith")

    def test_a_national_bank_s_spelled_out_form_is_n_a(self):
        # "NATIONAL ASSOCIATION" closing a bank's name is its legal form,
        # cited as rule 10.2.1(h) names it: Wachovia Bank, N.A. v. Schmidt,
        # 546 U.S. 303 (2006), had lost it altogether, and U.S. Bank N.A. v.
        # Village at Lakeridge, LLC, 583 U.S. 387 (2018), had it word by
        # word, "Nat'l Ass'n".
        from google_scholar import parse_opinion_blocks
        for report, caption, cited in (
                ("546 U.S. 303 (2006)",
                 "WACHOVIA BANK, NATIONAL ASSOCIATION<br/>v.<br/>"
                 "SCHMIDT ET AL.",
                 "Wachovia Bank, N.A. v. Schmidt"),
                ("583 U.S. 387 (2018)",
                 "U. S. BANK NATIONAL ASSOCIATION, TRUSTEE, BY AND THROUGH "
                 "CWCAPITAL ASSET MANAGEMENT LLC<br/>v.<br/>VILLAGE AT "
                 "LAKERIDGE, LLC",
                 "U.S. Bank N.A. v. Vill. at Lakeridge, LLC")):
            with self.subTest(report=report):
                blocks = parse_opinion_blocks(_scholar_page(report, caption))
                self.assertEqual(
                    abbreviate_case_name(scholar_caption_name(blocks)), cited)

    def test_as_it_is_from_any_source(self):
        for name, cited in (
                ("Wachovia Bank, National Association v. Schmidt",
                 "Wachovia Bank, N.A. v. Schmidt"),
                ("Capital One, National Association v. Smith",
                 "Cap. One, N.A. v. Smith"),
                ("Citibank National Association v. Smith",
                 "Citibank N.A. v. Smith"),
                # …and dropped beside a firm word, as "N.A." itself is.
                ("Citicorp Trust Co., National Association v. Smith",
                 "Citicorp Tr. Co. v. Smith")):
            with self.subTest(name=name):
                self.assertEqual(abbreviate_case_name(name), cited)

    def test_leading_a_name_it_is_no_legal_form(self):
        for name, cited in (
                ("Smith v. National Association of Realtors",
                 "Smith v. Nat'l Ass'n of Realtors"),
                ("National Association for the Advancement of Colored "
                 "People v. Button", "NAACP v. Button"),
                ("Smith v. Federal National Mortgage Association",
                 "Smith v. Fed. Nat'l Mortg. Ass'n"),
                ("Smith v. National Association", "Smith v. Nat'l Ass'n"),
                ("Smith v. Ice Skating National Association",
                 "Smith v. Ice Skating Nat'l Ass'n")):
            with self.subTest(name=name):
                self.assertEqual(abbreviate_case_name(name), cited)
        from scholar_caption import caption_party
        self.assertEqual(caption_party("NATIONAL ASSOCIATION OF REALTORS"),
                         "National Association of Realtors")

    def test_while_a_person_s_initials_still_go(self):
        from scholar_caption import caption_party
        self.assertEqual(caption_party("SMITH, A. B."), "Smith")
        self.assertEqual(caption_party("SMITH, JONES v. BROWN"), "Smith")

    def test_a_limited_partner_is_no_firm(self):
        from scholar_caption import caption_party
        self.assertEqual(caption_party("JOHN SMITH, LIMITED PARTNER"),
                         "John Smith")


class InitialedPersonTests(unittest.TestCase):
    """Manro v. Almeida, 23 U.S. (10 Wheat.) 473 (1825), was cited "J. Manro
    v. Almeida": initials before a surname were an individual's only with
    outside evidence (an office), though rule 10.2.1(g) omits "given names
    or initials of individuals" — a firm named for its founder's initials
    keeps them."""

    def test_the_caption(self):
        from google_scholar import parse_opinion_blocks
        blocks = parse_opinion_blocks(_scholar_page(
            "23 U.S. 473 (____)",
            "J. MANRO and others<br/>v.<br/>JOSEPH ALMEIDA, and the goods, "
            "chattels, and credits of the said ALMEIDA."))
        self.assertEqual(abbreviate_case_name(scholar_caption_name(blocks)),
                         "Manro v. Almeida")

    def test_an_individual_s_initials_go(self):
        for name, cited in (("J. R. Manro v. Almeida", "Manro v. Almeida"),
                            ("Manro v. J. Almeida", "Manro v. Almeida"),
                            ("J. Van Buren v. Jones", "Van Buren v. Jones")):
            with self.subTest(name=name):
                self.assertEqual(abbreviate_case_name(name), cited)

    def test_a_firm_s_stay(self):
        for name in ("J.C. Penney v. Smith", "J. Crew v. Smith",
                     "Smith v. J.P. Morgan", "J.C. Penney Co. v. Smith"):
            with self.subTest(name=name):
                self.assertEqual(abbreviate_case_name(name), name)

    def test_an_anonymized_party_s_too(self):
        self.assertEqual(abbreviate_case_name("A. B. v. C. D."), "A.B. v. C.D.")


class InRemResAdversaryTests(unittest.TestCase):
    """Salazar v. The Atlantic Sun, 881 F.2d 73 (3d Cir. 1989), was cited
    "Captain Manuel Salazar & the Crew of the Vessel Atl. Sun & Salem Port
    Auth. v. Atl. Sun": the vessel's quoted name in the first side read as
    another party in capitals, so the co-parties were never cut (rule
    10.2.1(a)); and the res lost its "The" (rule 10.2.1(d)), which a caption
    marks with quotation marks or her appurtenances."""

    CAPTION = (
        "Captain Manuel SALAZAR and the Crew of the Vessel “ATLANTIC SUN” and "
        "Salem Port Authority, Intervenor, and<br/>Coast to Coast Trucking, "
        "Inc., Intervenor, and<br/>v.<br/>The “ATLANTIC SUN,” Her Engines, "
        "Boilers, etc.")

    def test_the_caption(self):
        from google_scholar import parse_opinion_blocks
        blocks = parse_opinion_blocks(_scholar_page("881 F.2d 73 (1989)",
                                                    self.CAPTION))
        self.assertEqual(abbreviate_case_name(scholar_caption_name(blocks)),
                         "Salazar v. The Atlantic Sun")

    def test_a_res_the_opinion_calls_a_vessel(self):
        # United States v. The Little Charles, 26 F. Cas. 979 (C.C.D. Va.
        # 1818), was cited "United States v. Little Charles"; the opinion
        # calls her "the schooner Little Charles".
        body = ("The schooner Little Charles, with her tackle, apparel, and "
                "furniture, was seized by the collector.")
        self.assertEqual(
            abbreviate_case_name("United States v. The Little Charles",
                                 body_text=body),
            "United States v. The Little Charles")
        # Without the opinion to say so, the article is a party's.
        self.assertEqual(
            abbreviate_case_name("United States v. The Little Charles"),
            "United States v. Little Charles")
        self.assertEqual(
            abbreviate_case_name("United States v. The Boeing Company",
                                 body_text="The Boeing Company built a ship."),
            "United States v. Boeing Co.")

    def test_a_res_the_caption_marks(self):
        for name, cited in (
                ("Salazar v. The “Atlantic Sun”", "Salazar v. The Atlantic Sun"),
                ("Jones v. The Western Maid, her tackle",
                 "Jones v. The Western Maid"),
                # Unmarked, an article is an ordinary party's.
                ("United States v. The Boeing Company",
                 "United States v. Boeing Co.")):
            with self.subTest(name=name):
                self.assertEqual(abbreviate_case_name(name), cited)


class OldEtAlTests(unittest.TestCase):
    """The early reports write "and others" as "& al." or "and al." —
    "Glass and al. v. The Sloop Betsey and al.", 3 Dall. 6 (1794) — which is
    "et al." and is dropped as it is (rule 10.2.1(a))."""

    def test_dropped_like_et_al(self):
        for name, cited in (
                ("Glass and al. v. The Sloop Betsey and al.",
                 "Glass v. Sloop Betsey"),
                ("Penhallow & al. v. Doane's Administrators",
                 "Penhallow v. Doane's Adm'rs"),
                ("Smith & als. v. Jones", "Smith v. Jones"),
                ("Smith, & al., Appellants v. Jones & al.",
                 "Smith v. Jones")):
            with self.subTest(name=name):
                self.assertEqual(abbreviate_case_name(name), cited)

    def test_a_name_s_al_is_left_be(self):
        self.assertEqual(abbreviate_case_name("Harlow and Al. Kane v. Jones"),
                         "Harlow & Al. Kane v. Jones")

    def test_the_caption_in_capitals(self):
        from google_scholar import parse_opinion_blocks
        blocks = parse_opinion_blocks(_scholar_page(
            "3 U.S. 6 (1794)",
            "GLASS AND AL.<br/>v.<br/>THE SLOOP BETSEY AND AL."))
        self.assertEqual(abbreviate_case_name(scholar_caption_name(blocks)),
                         "Glass v. Sloop Betsey")


class OneProceduralPhraseTests(unittest.TestCase):
    """Rule 10.2.1(b): every procedural phrase but the first is omitted —
    "Ex parte In re Smith" is Ex parte Smith."""

    def test_only_the_first(self):
        for name, cited in (
                ("Ex parte In re Smith", "Ex parte Smith"),
                ("Ex parte, In re Smith", "Ex parte Smith"),
                ("Ex parte In the Matter of Smith", "Ex parte Smith"),
                ("In re Ex parte Smith", "In re Smith"),
                ("In re Matter of Smith", "In re Smith"),
                ("Ex parte Smith", "Ex parte Smith")):
            with self.subTest(name=name):
                self.assertEqual(abbreviate_case_name(name), cited)

    def test_the_caption_in_capitals(self):
        from google_scholar import parse_opinion_blocks
        blocks = parse_opinion_blocks(_scholar_page(
            "1 U.S. 1 (1800)", "EX PARTE IN RE SMITH."))
        self.assertEqual(abbreviate_case_name(scholar_caption_name(blocks)),
                         "Ex parte Smith")


class HyphenatedNumberCaseTests(unittest.TestCase):
    """Continental Grain Co. v. Barge FBL-585, 364 U.S. 19 (1960): the
    capitals' "BARGE FBL-585" title-cased to "Barge Fbl-585", and the
    opinion's own "FBL-585" never set it right — a hyphenated word was
    weighed piece by piece only when every piece was letters."""

    BODY = ("The barge FBL-585 sank at her moorings. Continental Grain Co. "
            "sued the barge FBL-585 in rem, and FBL-585's owner as well.")

    def test_the_letters_of_it_from_the_prose(self):
        self.assertEqual(
            refine_caption_case("Continental Grain Co. v. Barge Fbl-585",
                                self.BODY),
            "Continental Grain Co. v. Barge FBL-585")

    def test_the_caption(self):
        from google_scholar import parse_opinion_blocks
        blocks = parse_opinion_blocks(_scholar_page(
            "364 U.S. 19 (1960)",
            "CONTINENTAL GRAIN CO.<br/>v.<br/>BARGE FBL-585 ET AL.",
        ).replace("<p>Opinion.</p>", f"<p>{self.BODY}</p>"))
        self.assertEqual(abbreviate_case_name(scholar_caption_name(blocks)),
                         "Cont'l Grain Co. v. Barge FBL-585")


class LetterAndDigitCodeCaseTests(unittest.TestCase):
    """SD3, LLC v. Black & Decker (U.S.) Inc., 801 F.3d 412 (4th Cir. 2015),
    was cited "Sd3, LLC v. …": a word of letters and digits was neither an
    acronym to keep in capitals (those are letters alone) nor a word the
    opinion's own "SD3" could correct (only letters were weighed)."""

    BODY = ("Even by the majority’s diluted pleading standard, however, "
            "SD3’s group boycott claim fails. SD3 refused to accept what "
            "appear to be generous terms. Black & Decker offered SD3 a "
            "licensing agreement.")

    def test_capitals_keep_a_code(self):
        for raw, want in (
                ("SD3, LLC v. BLACK & DECKER", "SD3, LLC v. Black & Decker"),
                ("3M COMPANY v. JONES", "3M Company v. Jones"),
                ("WD-40 CO. v. SMITH", "WD-40 Co. v. Smith"),
                # An ordinal is a number.
                ("42ND STREET ASSOCS. v. CITY", "42nd Street Assocs. v. City"),
                ("UNITED STATES v. 1ST NAT. BANK",
                 "United States v. 1st Nat. Bank")):
            with self.subTest(raw=raw):
                self.assertEqual(normal_case_caption(raw), want)

    def test_the_prose_corrects_a_title_cased_code(self):
        self.assertEqual(
            refine_caption_case("Sd3, LLC v. Black & Decker (U.S.) Inc.",
                                self.BODY),
            "SD3, LLC v. Black & Decker (U.S.) Inc.")

    def test_the_caption(self):
        from google_scholar import parse_opinion_blocks
        blocks = parse_opinion_blocks(_scholar_page(
            "801 F.3d 412 (2015)",
            "SD3, LLC; SAWSTOP LLC, Plaintiffs-Appellants,<br/>v.<br/>BLACK "
            "&amp; DECKER (U.S.) INC.; Black &amp; Decker Corporation, "
            "Defendants-Appellees.",
        ).replace("<p>Opinion.</p>", f"<p>{self.BODY}</p>"))
        self.assertEqual(abbreviate_case_name(scholar_caption_name(blocks)),
                         "SD3, LLC v. Black & Decker (U.S.) Inc.")


class CaptionLeftoverTests(unittest.TestCase):
    """What the captions of the cases a petition for certiorari cited (United
    Biologics, LLC v. Amerigroup Tenn., Inc., 2026) left in their names."""

    def test_a_semicolon_ends_the_party(self):
        from scholar_caption import caption_party
        self.assertEqual(caption_party("UPMC; Highmark, Inc."), "Upmc")
        self.assertEqual(
            caption_party("BLACK & DECKER (U.S.) INC.; Black & Decker "
                          "Corporation"),
            "Black & Decker (U.S.) Inc.")
        # …and three capitals run together are a firm's initials, not a
        # person's: West Penn Allegheny Health Sys., Inc. v. UPMC, 627 F.3d
        # 85, had become "v. U.P.M.C.".
        self.assertEqual(
            abbreviate_case_name(
                "West Penn Allegheny Health System, Inc. v. UPMC"),
            "W. Penn Allegheny Health Sys., Inc. v. UPMC")
        self.assertEqual(abbreviate_case_name("DL v. Smith"), "D.L. v. Smith")

    def test_asides_that_name_no_one(self):
        from scholar_caption import caption_party
        self.assertEqual(
            caption_party("Mary Ann REID (No. 84-1189), John Serra (No. "
                          "84-1199), Plaintiffs-Appellants"), "Reid")
        self.assertEqual(caption_party("James McCoy (Yazoo) SMITH"), "Smith")

    def test_a_company_form_or_country_ends_the_name(self):
        from scholar_caption import caption_party
        self.assertEqual(caption_party("AEREL, S.R.L., Plaintiff-Appellant"),
                         "Aerel, S.R.L.")
        self.assertEqual(
            abbreviate_case_name(
                caption_party("EXXON CO., U. S. A., et al.") + " v. "
                + caption_party("SOFEC, INC., et al.")),
            "Exxon Co., U.S.A. v. Sofec, Inc.")
        # The United States is no company.
        self.assertEqual(caption_party("UNITED STATES, U.S.A."),
                         "United States")

    def test_a_party_named_twice(self):
        from scholar_caption import caption_party
        self.assertEqual(
            caption_party("CATERPILLAR TRACTOR CO. Caterpillar Tractor Co., "
                          "Appellant."), "Caterpillar Tractor Co.")

    def test_an_in_re_title_ends_with_the_litigation(self):
        from google_scholar import parse_opinion_blocks
        for caption, want in (
                ("In re BEEF INDUSTRY ANTITRUST LITIGATION, MDL DOCKET NO. "
                 "248. PONY CREEK CATTLE CO., INC., et al., Plaintiffs-"
                 "Appellants, v. The GREAT ATLANTIC &amp; PACIFIC TEA CO.",
                 "In re Beef Indus. Antitrust Litig."),
                ("In re DUAL-DECK VIDEO CASSETTE RECORDER ANTITRUST "
                 "LITIGATION, GO-VIDEO, INC., a Delaware Corporation, "
                 "Plaintiff-Appellant, v. MATSUSHITA ELECTRICAL INDUSTRIAL "
                 "CO., LTD.",
                 "In re Dual-Deck Video Cassette Recorder Antitrust Litig.")):
            with self.subTest(want=want):
                blocks = parse_opinion_blocks(
                    _scholar_page("600 F.2d 1148 (1979)", caption))
                self.assertEqual(
                    abbreviate_case_name(scholar_caption_name(blocks)), want)

    def test_a_slip_opinion_s_own_caption(self):
        # CourtListener's text of a slip opinion has no caption Scholar's
        # way, and its short name for the case drops words: "Royal Truck &
        # Trailer Sales v. Mike Kraft", "Timothy Boykin v. Family Dollar
        # Stores of Mich.".
        from google_scholar import Block, Span
        for paras, want in (
                (["UNITED STATES COURT OF APPEALS FOR THE SIXTH CIRCUIT",
                  "ROYAL TRUCK & TRAILER SALES AND SERVICE, INC., ┐ "
                  "Plaintiff-Appellant, │ │ > No. 19-1235 v. │ │ │ MIKE "
                  "KRAFT; KELLY MATTHEWS, │ Defendants-Appellees. │ ┘",
                  "Appeal from the United States District Court."],
                 "Royal Truck & Trailer Sales & Serv., Inc. v. Kraft"),
                (["┐ TIMOTHY BOYKIN, │ Plaintiff-Appellant, │ > No. 20-1153 "
                  "│ v. │ │ FAMILY DOLLAR STORES OF MICHIGAN, LLC, │ "
                  "Defendant-Appellee. │ ┘"],
                 "Boykin v. Fam. Dollar Stores of Mich., LLC"),
                # The Ninth Circuit's, its docket column run into it.
                (["FOR PUBLICATION",
                  "THE PLS.COM, LLC, a California No. 21-55164 limited "
                  "liability company, Plaintiff-Appellant, D.C. No. "
                  "2:20-cv-04790- v. JWH-RAO",
                  "THE NATIONAL ASSOCIATION OF REALTORS; BRIGHT MLS, INC.; "
                  "OPINION MIDWEST REAL ESTATE DATA, LLC, "
                  "Defendants-Appellees."],
                 "Pls.com, LLC v. Nat'l Ass'n of Realtors"),
                # Missouri's, its court's heading run into it, a column of
                # ")" beside it and the date it issued (707 S.W.3d 581).
                (["SUPREME COURT OF MISSOURI en banc D.J., BY AND THROUGH "
                  "HIS ) Opinion issued February 28, 2025 NEXT FRIEND, R.J., "
                  ") ) Respondent, ) ) v. ) No. SC100702 ) FIRST STUDENT, "
                  "INC., ) ) Appellant. )",
                  "APPEAL FROM THE CIRCUIT COURT OF ST. LOUIS"],
                 "D.J. ex rel. R.J. v. First Student, Inc.")):
            with self.subTest(want=want):
                blocks = [Block("para", [Span(p)]) for p in paras]
                self.assertEqual(
                    abbreviate_case_name(scholar_caption_name(blocks)), want)

    def test_a_court_named_as_a_party_is_no_heading(self):
        from scholar_caption import slip_caption_name
        from google_scholar import Block, Span
        self.assertEqual(slip_caption_name([Block("para", [Span(
            "SUPREME COURT OF VIRGINIA ET AL., Appellants, v. CONSUMERS "
            "UNION OF UNITED STATES, INC., ET AL., Appellees.")])]),
            "Supreme Court of Virginia v. Consumers Union of United States, "
            "Inc.")

    def test_one_who_acts_for_the_party(self):
        # Rule 10.2.1(b)'s "similar expressions" are "ex rel." too.
        from scholar_caption import caption_party
        self.assertEqual(
            caption_party("John GIESEKE, on behalf of DIVERSIFIED WATER "
                          "DIVERSION, INC., Respondent,"),
            "Gieseke ex rel. Diversified Water Diversion, Inc.")
        self.assertEqual(
            abbreviate_case_name("D.J., by and through his Next Friend, R.J. "
                                 "v. First Student, Inc."),
            "D.J. ex rel. R.J. v. First Student, Inc.")
        # A class's representative acts for no one party, nor an
        # association for its members.
        self.assertEqual(
            abbreviate_case_name("John Smith, on behalf of himself and all "
                                 "others similarly situated v. Acme Corp."),
            "Smith v. Acme Corp.")
        self.assertEqual(caption_party(
            "AMERICAN DENTAL ASSOCIATION, on behalf of its members"),
            "American Dental Association")
        # The whole of the role, however long (914 F.2d 846; 32 U.S. 243).
        self.assertEqual(caption_party(
            "K.H., through her next friend and guardian ad litem, Patrick T. "
            "MURPHY, Plaintiff-Appellee,"), "K.H. ex rel. Murphy")
        self.assertEqual(caption_party(
            "JOHN BARRON, SURVIVOR OF JOHN CRAIG, FOR THE USE OF LUKE "
            "TIERNAN, EXECUTOR OF JOHN CRAIG"), "John Barron ex rel. Luke "
            "Tiernan")
        # No relator named (489 U.S. 189), or the clause a co-party's (477
        # So. 2d 544).
        # (The prose gives "DeShaney" its capital later.)
        self.assertEqual(caption_party(
            "DESHANEY, A MINOR, BY HIS GUARDIAN AD LITEM, ET AL."),
            "Deshaney")
        self.assertEqual(caption_party(
            "Clifton WINFIELD, Nigel Winfield, Nikki Winfield, a Minor, by "
            "and through Her Father and Next Friend Malcolm Winfield and "
            "Frank Marano, Petitioners,"), "Winfield")

    def test_a_guardian_left_unnamed_gives_no_ex_rel(self):
        # Wisconsin's reports name no child's guardian: "Vosburg, by
        # guardian ad litem, Respondent, vs. Putney, by guardian ad litem,
        # Appellant" (80 Wis. 523) is Vosburg v. Putney — not "Vosburg ex
        # rel. v. Putney ex rel.", nor "ex rel. Respondent".
        from scholar_caption import caption_party, scholar_caption_name
        from google_scholar import Block, Span
        self.assertEqual(caption_party(
            "Vosburg, by guardian ad litem, Respondent"), "Vosburg")
        self.assertEqual(abbreviate_case_name(scholar_caption_name([Block(
            "center", [Span("Vosburg, by guardian ad litem, Respondent, vs. "
                            "Putney, by guardian ad litem, Appellant.")])])),
            "Vosburg v. Putney")
        for name, want in (
                ("Vosburg, by guardian ad litem, Respondent, vs. Putney, by "
                 "guardian ad litem, Appellant", "Vosburg v. Putney"),
                # A name the old rule left behind, stored that way.
                ("Vosburg ex rel. Respondent v. Putney ex rel. Appellant",
                 "Vosburg v. Putney"),
                ("Vosburg ex rel. v. Putney ex rel.", "Vosburg v. Putney"),
                ("Hackett, by guardian ad litem, Appellant, vs. The Western "
                 "Union Telegraph Company, Respondent",
                 "Hackett v. W. Union Tel. Co."),
                # The relator's connector alone (300 Pa. 577).
                ("Commonwealth ex rel., Appellant, v. Philadelphia Electric "
                 "Co.", "Commonwealth v. Phila. Elec. Co."),
                # A relator named after the clause's own comma is no second
                # party (80 N.H. 45; 200 Mo. 310).
                ("John B. McCaffrey by his next friend, Archie M. McCaffrey, "
                 "v. Concord Electric Co.",
                 "McCaffrey ex rel. McCaffrey v. Concord Elec. Co."),
                ("George Deschner, by Next Friend, Nancy O. Deschner, "
                 "Appellant, v. St. Louis & Meramec River Railroad Company",
                 "Deschner ex rel. Deschner v. St. Louis & Meramec River R.R. "
                 "Co."),
                ("Smith, by his next friend, John Jones, Appellant, v. Brown",
                 "Smith ex rel. Jones v. Brown"),
                ("United States ex rel. Stokes v. Kendall",
                 "United States ex rel. Stokes v. Kendall")):
            with self.subTest(name=name):
                self.assertEqual(abbreviate_case_name(name), want)

    def test_an_officer_named_by_the_office(self):
        from scholar_caption import caption_party
        self.assertEqual(
            abbreviate_case_name(
                "Wilgar Land Co. v. " + caption_party(
                    "DIRECTOR, OFFICE OF WORKERS’ COMPENSATION PROGRAMS, "
                    "U.S. DEPARTMENT OF LABOR; Linda Rose Adams")),
            "Wilgar Land Co. v. Dir., Off. of Workers’ Comp. Programs")
        # An officer the caption names keeps only the name.
        self.assertEqual(caption_party(
            "MARKWAYNE MULLIN, SECRETARY, DEPARTMENT OF HOMELAND SECURITY"),
            "Mullin")

    def test_a_company_s_form_survives_what_follows_it(self):
        from scholar_caption import caption_party
        # A trade name (71 S.W.3d 691), a docket number (173 F.3d 995), a
        # co-party run on after it (719 S.W.3d 525).
        self.assertEqual(caption_party(
            "TRAU-MED OF AMERICA, INC. d/b/a/ Bellevue Clinic"),
            "Trau-Med of America, Inc.")
        self.assertEqual(caption_party(
            "REALTY ONE, INC. (96-3362/3469); Smythe Cramer Company "
            "(96-3362/3470), Defendants-Appellees/Cross-Appellants."),
            "Realty One, Inc.")
        self.assertEqual(caption_party(
            "Werner Enterprises, Inc. and Shiraz A. Ali, Petitioners,"),
            "Werner Enterprises, Inc.")
        # …and a brand's slash: Re/Max.
        self.assertEqual(caption_party("RE/MAX INTERNATIONAL, INC.; "
                                       "A.E.B.T.S., Inc."),
                         "Re/Max International, Inc.")

    def test_capitals_the_prose_settles(self):
        from bluebook_names import refine_caption_case
        # A tie between the capitals of a heading and the prose's spelling
        # goes to the one the opinion writes everywhere (676 S.W.3d 619).
        body = ("Plaintiff HCTec Partners, LLC (“HCTec”) sued. HCTEC "
                "Partners moved. " + "HCTec argues. " * 5)
        self.assertEqual(refine_caption_case(
            "Hctec Partners, LLC v. Crawford", body),
            "HCTec Partners, LLC v. Crawford")
        # A word between capitals, in the run of a sentence (44 F.4th 548).
        self.assertEqual(refine_caption_case(
            "General Motors, LLC v. FCA Us, LLC",
            "For almost a decade, executives at FCA US, LLC and its parent "
            "company bribed union officials."),
            "General Motors, LLC v. FCA US, LLC")
        # A web address's name (32 F.4th 824).
        self.assertEqual(refine_caption_case(
            "Pls.com, LLC v. National Association of Realtors",
            "The plaintiff, PLS.com, LLC, sued. PLS.com argues that the "
            "policy harms PLS.com and others."),
            "PLS.com, LLC v. National Association of Realtors")


class PersonWithAStatesLettersTests(unittest.TestCase):
    """Zivotofsky ex rel. Zivotofsky v. Kerry, 576 U.S. 1 (2015), was cited
    "Zivotofsky ex rel. Arizona v. Kerry": the petitioner sued "by his
    parents and guardians, Ari Z. and Naomi Siegman Zivotofsky", and "Ari
    Z.", its space closed up, spells Arizona's "Ariz."."""

    CAPTION = ("Menachem Binyamin ZIVOTOFSKY, By His Parents and Guardians, "
               "Ari Z. and Naomi Siegman Zivotofsky, Petitioner<br/>v.<br/>"
               "John KERRY, Secretary of State.")

    def test_the_caption(self):
        from google_scholar import parse_opinion_blocks
        blocks = parse_opinion_blocks(_scholar_page(
            "576 U.S. 1 (2015)", self.CAPTION))
        self.assertEqual(abbreviate_case_name(scholar_caption_name(blocks)),
                         "Zivotofsky ex rel. Zivotofsky v. Kerry")
        # …and the 2012 decision's, the parents' surname in capitals too.
        blocks = parse_opinion_blocks(_scholar_page(
            "566 U.S. 189 (2012)",
            "Menachem Binyamin ZIVOTOFSKY, by his parents and guardians, Ari "
            "Z. and Naomi Siegman ZIVOTOFSKY, Petitioner<br/>v.<br/>Hillary "
            "Rodham CLINTON, Secretary of State."))
        self.assertEqual(abbreviate_case_name(scholar_caption_name(blocks)),
                         "Zivotofsky ex rel. Zivotofsky v. Clinton")

    def test_a_space_between_words_is_no_abbreviation_s(self):
        # An abbreviation's own space follows one of its periods ("W. Va.",
        # "N. Y."); a given name and an initial are two words.
        for raw, want in (
                ("Ari Z. v. Kerry", "Ari Z. v. Kerry"),
                ("Smith v. Ari Z.", "Smith v. Ari Z."),
                ("Ari Z. ex rel. Naomi Z. v. Kerry",
                 "Ari Z. ex rel. Naomi Z. v. Kerry"),
                ("W. Va. v. EPA", "West Virginia v. EPA"),
                ("Olmstead v. U. S.", "Olmstead v. United States"),
                ("N. Y. ex rel. John Smith v. Jones",
                 "New York ex rel. Smith v. Jones"),
                ("Ind. ex rel. John Anderson v. Brand",
                 "Indiana ex rel. Anderson v. Brand"),
                ("Board of Education of Topeka, Shawnee County, Kan. v. "
                 "Brown", "Bd. of Educ. v. Brown")):
            with self.subTest(raw=raw):
                self.assertEqual(abbreviate_case_name(raw), want)

    def test_a_word_without_its_period_is_no_abbreviation(self):
        # "Cal", "Tex" and "Del" are people; "Us" is a word.
        for raw, want in (
                ("Cal and Mary Smith v. Jones", "Cal & Mary Smith v. Jones"),
                ("Tex and Mary Smith v. Jones", "Tex & Mary Smith v. Jones"),
                ("Del and Ann Webb v. Jones", "Del & Ann Webb v. Jones"),
                ("Us and Them LLC v. Jones", "Us & Them LLC v. Jones"),
                # Los Angeles's letters are not Louisiana's.
                ("L.A. ex rel. John Smith v. Jones",
                 "L.A. ex rel. Smith v. Jones"),
                # A source's slips are allowed for: the periods left out of
                # an initialism's capitals, and its last one dropped.
                ("US ex rel. John Smith v. Jones",
                 "United States ex rel. Smith v. Jones"),
                ("U.S ex rel. John Smith v. Jones",
                 "United States ex rel. Smith v. Jones"),
                ("U.S. and FCC v. Jones", "United States v. Jones")):
            with self.subTest(raw=raw):
                self.assertEqual(abbreviate_case_name(raw), want)

    def test_the_deciding_court_s_state_however_spelled(self):
        from bluebook_names import _same_state
        for place, state in (("New York", "N.Y."), ("N.Y.", "new york"),
                             ("N. Y.", "New York"), ("Ind.", "indiana"),
                             ("W. Va.", "west virginia")):
            with self.subTest(place=place, state=state):
                self.assertTrue(_same_state(place, state))
        self.assertFalse(_same_state("Ari Z.", "arizona"))

    def test_a_minor_s_initials_before_a_next_friend(self):
        # No state sues by a next friend, nor on the relation of someone
        # named by initials: the two initials a state shares are a person's
        # there, and stay as written, as they do when they are the whole
        # party.
        from scholar_caption import caption_party
        for raw, want in (
                ("S.C., by and through her next friend, J.C. v. Jones",
                 "S.C. ex rel. J.C. v. Jones"),
                ("S.C. ex rel. J.C. v. Jones", "S.C. ex rel. J.C. v. Jones"),
                (caption_party("S.C., by and through her next friend, J.C., "
                               "Plaintiff-Appellant,") + " v. Jones",
                 "S.C. ex rel. J.C. v. Jones"),
                ("N. D., by and through his next friend, R.J. v. Jones",
                 "N.D. ex rel. R.J. v. Jones"),
                ("S.C. v. Jones", "S.C. v. Jones"),
                # A relator named in full leaves them the state a source
                # abbreviated (445 F. Supp. 532; 236 U.S. 585).
                ("N.C. ex rel. Sarah T. Morrow v. Califano",
                 "North Carolina ex rel. Morrow v. Califano"),
                ("Northern Pacific Railway Co. v. N.D. ex rel. McCue",
                 "N. Pac. Ry. Co. v. North Dakota ex rel. McCue"),
                # "U.S." is no one's initials.
                ("U.S., by and through its next friend, J.C. v. Jones",
                 "United States ex rel. J.C. v. Jones"),
                ("U. S. ex rel. John Turner v. Williams",
                 "United States ex rel. Turner v. Williams")):
            with self.subTest(raw=raw):
                self.assertEqual(abbreviate_case_name(raw), want)

    def test_people_who_share_a_surname_written_once(self):
        # Rules 10.2.1(a), (g): the first of them, by the surname.
        for raw, want in (
                ("Smith ex rel. John Z. and Mary Smith v. Kerry",
                 "Smith ex rel. Smith v. Kerry"),
                ("John A. and Mary B. Smith v. Jones", "Smith v. Jones"),
                ("Robert L. and Mary Ann Jones v. Acme Corp.",
                 "Jones v. Acme Corp."),
                ("John and Mary B. Van Buren v. Jones",
                 "Van Buren v. Jones")):
            with self.subTest(raw=raw):
                self.assertEqual(abbreviate_case_name(raw), want)

    def test_names_that_share_no_surname(self):
        for raw, want in (
                # No initial among them: left one party, as a firm named
                # for two people is.
                ("John and Mary Smith v. Jones", "John & Mary Smith v. Jones"),
                # Each anonymized, and none a surname.
                ("Michael H. and Victoria D. v. Gerald D.",
                 "Michael H. & Victoria D. v. Gerald D."),
                # Firms and institutions named for two people.
                ("Jack and Jill Daycare v. Jones",
                 "Jack & Jill Daycare v. Jones"),
                ("William and Mary Law Review v. Jones",
                 "William & Mary L. Rev. v. Jones"),
                ("Lewis and Clark Expedition v. Jones",
                 "Lewis & Clark Expedition v. Jones"),
                ("Johnson and Johnson v. Jones", "Johnson & Johnson v. Jones"),
                # A party the list names by surname, and another in full.
                ("Taylor and John Smith v. Jones",
                 "Taylor & John Smith v. Jones"),
                # An anonymized party and an organization.
                ("Susan B. and Planned Parenthood v. Jones",
                 "Susan B. & Planned Parenthood v. Jones"),
                # Each with a surname of their own.
                ("Charles Ward and Mary Ward v. Johanan Zelikovsky",
                 "Ward v. Zelikovsky")):
            with self.subTest(raw=raw):
                self.assertEqual(abbreviate_case_name(raw), want)


class FirmPairAndSlashInitialsTests(unittest.TestCase):
    """Novo Nordisk A/S v. Caraco Pharm. Lab'ys, Ltd., 688 F.3d 766 (Fed.
    Cir. 2012), was cited "Novo Nordisk A/s & Novo Nordisk, Inc. v. …": both
    plaintiffs, and the Danish firm's "A/S" title-cased like a word."""

    def test_the_caption(self):
        from google_scholar import parse_opinion_blocks
        blocks = parse_opinion_blocks(_scholar_page(
            "688 F.3d 766 (2012)",
            "NOVO NORDISK A/S and Novo Nordisk, Inc., Plaintiffs-Appellants,"
            "<br/>v.<br/>CARACO PHARMACEUTICAL LABORATORIES, LTD., and Sun "
            "Pharmaceutical Industries, Ltd., Defendants-Appellees."))
        self.assertEqual(abbreviate_case_name(scholar_caption_name(blocks)),
                         "Novo Nordisk A/S v. Caraco Pharm. Lab'ys, Ltd.")

    def test_letters_and_slashes_are_initials(self):
        for caps, cased in (("NOVO NORDISK A/S", "Novo Nordisk A/S"),
                            ("BARBER LINES A/S v. M/V DONAU MARU",
                             "Barber Lines A/S v. M/V Donau Maru"),
                            # …but for the connectors written in lowercase.
                            ("JOHN DOE D/B/A ACME", "John Doe d/b/a Acme"),
                            ("C/O SMITH", "c/o Smith")):
            with self.subTest(caps=caps):
                self.assertEqual(normal_case_caption(caps), cased)

    def test_each_firm_complete_is_a_party(self):
        for name, cited in (
                ("Novo Nordisk A/S and Novo Nordisk, Inc. v. Doe",
                 "Novo Nordisk A/S v. Doe"),
                ("Doe v. A.H. Robins Co. & Wyeth Inc.",
                 "Doe v. A.H. Robins Co."),
                # One firm, two names joined in its own.
                ("Jones & Laughlin Steel Corp. v. Doe",
                 "Jones & Laughlin Steel Corp. v. Doe"),
                ("Doe v. S.H. Kress & Co.", "Doe v. S.H. Kress & Co."),
                ("Doe v. Brown Bros. & Co.", "Doe v. Brown Bros. & Co."),
                ("Chase Bank & Trust Co. v. Doe", "Chase Bank & Tr. Co. v. Doe"),
                ("Merrill Lynch, Pierce, Fenner & Smith Inc. v. Doe",
                 "Merrill Lynch, Pierce, Fenner & Smith Inc. v. Doe")):
            with self.subTest(name=name):
                self.assertEqual(abbreviate_case_name(name), cited)


class InReCapitalsCaptionTests(unittest.TestCase):
    """Scholar sets an "In re" matter's name in capitals and the rest of the
    caption in ordinary case; the capitals are the name.  "In re: AIMSTER
    COPYRIGHT LITIGATION. Appeal of: John Deep" had been cited "In re
    Aimster Copyright Litigation. Appeal of: John Deep"."""

    def _cited(self, caption: str, cite_line: str = "1 F.3d 1 (2000)") -> str:
        from google_scholar import parse_opinion_blocks
        blocks = parse_opinion_blocks(_scholar_page(cite_line, caption))
        return abbreviate_case_name(scholar_caption_name(blocks))

    def test_the_capitals_are_the_name(self):
        for caption, cited in (
                ("In re: AIMSTER COPYRIGHT LITIGATION. Appeal of: John Deep, "
                 "Defendant.", "In re Aimster Copyright Litig."),
                ("In re BEXTRA AND CELEBREX MARKETING SALES PRACTICES AND "
                 "PRODUCT LIABILITY LITIGATION. This Order Relates to: all "
                 "Cases.",
                 "In re Bextra & Celebrex Mktg. Sales Pracs. & Prod. Liab. "
                 "Litig."),
                ("In re: COMBUSTION ENGINEERING, INC. First State Insurance "
                 "Company; Hartford Accident and Indemnity Company, "
                 "Appellants", "In re Combustion Eng'g, Inc."),
                ("IN RE: MCP NO. 165, Occupational Safety and Health "
                 "Administration, Interim Final Rule", "In re MCP No. 165"),
                ("In re LETTER OF REQUEST FROM the CROWN PROSECUTION SERVICE "
                 "OF the UNITED KINGDOM, Thomas J. Ward, Appellant.",
                 "In re Letter of Request from the Crown Prosecution Serv. "
                 "of the U.K."),
                ("In the Matter of NONHUMAN RIGHTS PROJECT, INC., on Behalf "
                 "of TOMMY, Appellant, v. PATRICK C. LAVERY et al., "
                 "Respondents.", "In re Nonhuman Rts. Project, Inc."),
                ("In re TERRORIST ATTACKS ON SEPTEMBER 11, 2001 (Asat Trust "
                 "Reg., et al.) John Patrick O'Neill, Jr., et al., "
                 "Plaintiffs-Appellants, v. Asat Trust Reg.",
                 "In re Terrorist Attacks on September 11, 2001"),
                # A sentence's period ends the name; an abbreviation's
                # doesn't.
                ("In re GRAND JURY PROCEEDINGS. UNITED STATES of America, "
                 "Plaintiff-Appellee, v. Allan Wolfe PRESSMAN",
                 "In re Grand Jury Proc."),
                # Given names go; the kind of matter stays.
                ("In re Scott Jay GILL &amp; Jane Phyllis Gill, Debtors.",
                 "In re Gill"),
                ("IN RE: Felix M. PALACIOS, Petitioner.", "In re Palacios"),
                ("In the matter of Adoption of T.R.M., an Indian Child.",
                 "In re Adoption of T.R.M.")):
            with self.subTest(caption=caption):
                self.assertEqual(self._cited(caption), cited)

    def test_a_caption_s_footnote_mark_is_no_docket_line(self):
        # "…Petitioner.[1]" ends in a bracket as CAP's "Dec. 18, 1959.]"
        # does, and In re Neagle, 135 U.S. 1, had gone without a name.
        self.assertEqual(
            self._cited('IN RE NEAGLE, Petitioner.<sup><a href="#[1]" '
                        'name="r[1]">[1]</a></sup>', "135 U.S. 1 (1890)"),
            "In re Neagle")
        self.assertEqual(
            self._cited("In re MARRIAGE CASES. [Six consolidated appeals.]"
                        '<sup><a href="#[1]" name="r[1]">[1]</a></sup>'),
            "In re Marriage Cases")

    def test_where_the_rule_stands_aside(self):
        from bluebook_names import in_re_caps_name
        # All capitals: nothing tells the name from the rest.
        self.assertIsNone(in_re_caps_name("IN RE SMITH, PETITIONER."))
        # Words ahead of the capitals it can't account for.
        self.assertIsNone(in_re_caps_name(
            "In re Grand Jury Subpoena Issued to John DOE"))
        # A firm keeps its initials: the old reading has it.
        self.assertIsNone(in_re_caps_name("In re J. C. PENNEY CO., Debtor."))
        self.assertEqual(self._cited("In re J. C. PENNEY CO., Debtor."),
                         "In re J.C. Penney Co.")


class InitialedPartyTests(unittest.TestCase):
    """A person a caption names by initials alone is a party like any
    other: J.K.J. v. Polk County, 960 F.3d 367 (7th Cir. 2020) (en banc),
    whose plaintiffs are "J.K.J. and M.J.J.", had been cited "J.K.J. &
    M.J.J. v. Polk County" (rule 10.2.1(a) keeps the first alone)."""

    def test_the_first_listed_is_cited(self):
        from google_scholar import parse_opinion_blocks
        blocks = parse_opinion_blocks(_scholar_page(
            "960 F.3d 367 (2020)",
            "J.K.J. and M.J.J., Plaintiffs-Appellees, v. POLK COUNTY and "
            "Darryl L. Christensen, Defendants-Appellants."))
        self.assertEqual(abbreviate_case_name(scholar_caption_name(blocks)),
                         "J.K.J. v. Polk County")
        for name, cited in (
                ("J.K.J. & M.J.J. v. Polk County", "J.K.J. v. Polk County"),
                ("A.B. & C.D. v. Smith", "A.B. v. Smith"),
                ("J. K. J. & Jane Doe v. Smith", "J.K.J. v. Smith")):
            with self.subTest(name=name):
                self.assertEqual(abbreviate_case_name(name), cited)

    def test_but_not_a_place_s_or_a_firm_s_initials(self):
        for name in ("N.Y. & N.E. R.R. Co. v. Smith",
                     "C. & O. Ry. v. Smith",
                     "S.H. Kress & Co. v. Smith"):
            with self.subTest(name=name):
                self.assertEqual(abbreviate_case_name(name), name)


class LonePetitionerTests(unittest.TestCase):
    """A caption naming one party, as petitioner or applicant, and no
    adversary is that party's petition: In re Nielsen, 131 U.S. 176 (1889),
    whose caption is "HANS NIELSEN, Petitioner.", had been cited
    "Nielsen"."""

    def test_the_petition_is_an_in_re_matter(self):
        from google_scholar import parse_opinion_blocks
        from opinion_db import _caption_name
        for caption, cited in (
                ("HANS NIELSEN, Petitioner.", "In re Nielsen"),
                ("SNOW, Petitioner.", "In re Snow"),
                ("JOHN SMITH AND MARY JONES, Petitioners.", "In re Smith"),
                ("JOHN DOE, Applicant.", "In re Doe"),
                ("UNITED STATES, Petitioner.", "In re United States")):
            with self.subTest(caption=caption):
                blocks = parse_opinion_blocks(
                    _scholar_page("131 U.S. 176 (1889)", caption))
                self.assertEqual(
                    abbreviate_case_name(scholar_caption_name(blocks)), cited)
                self.assertEqual(abbreviate_case_name(
                    normal_case_caption(_caption_name(blocks))), cited)
        for name, cited in (("Nielsen, Petitioner", "In re Nielsen"),
                            ("Hans Nielsen, Petitioner.", "In re Nielsen"),
                            ("Smith et al., Petitioners", "In re Smith")):
            with self.subTest(name=name):
                self.assertEqual(abbreviate_case_name(name), cited)

    def test_where_it_does_not_apply(self):
        from bluebook_names import in_re_for_petition
        for name in (
                # An adversary makes it a case between parties.
                "Smith, Petitioner, v. Jones, Respondent",
                "Smith, Petitioner, versus Jones",
                "SMITH, Petitioner. JONES, Respondent.",
                # It already has its procedural phrase.
                "Ex parte Milligan, Petitioner",
                "In re Debs, Petitioner",
                # A party other than a petitioner or applicant.
                "The People, Plaintiff and Respondent",
                "John Doe, Appellant"):
            with self.subTest(name=name):
                self.assertIsNone(in_re_for_petition(name))
        self.assertEqual(abbreviate_case_name(
            "Smith, Petitioner, v. Jones, Respondent"), "Smith v. Jones")
        self.assertEqual(abbreviate_case_name("In re Debs, Petitioner"),
                         "In re Debs")


class CollectiveCaseNameTests(unittest.TestCase):
    """A group of cases the reporter heads with a popular name is cited by
    that name alone.  The Slaughter-House Cases had been cited "Slaughter-
    House Cases. the Butchers' Benevolent Ass'n v. Crescent City Live-Stock
    Landing & Slaughter-House Co.", and the Civil Rights Cases "C.R.
    Cases"."""

    SLAUGHTER_HOUSE = (
        "SLAUGHTER-HOUSE CASES.<br/>THE BUTCHERS' BENEVOLENT ASSOCIATION OF "
        "NEW ORLEANS<br/>v.<br/>THE CRESCENT CITY LIVE-STOCK LANDING AND "
        "SLAUGHTER-HOUSE COMPANY.<br/>PAUL ESTEBEN, L. RUCH, ET AL.<br/>v."
        "<br/>THE STATE OF LOUISIANA, ex rel. S. BELDEN, Attorney-General.")

    def test_the_heading_is_the_name(self):
        from google_scholar import parse_opinion_blocks
        for cite_line, caption, cited in (
                ("83 U.S. 36 (1873)", self.SLAUGHTER_HOUSE,
                 "Slaughter-House Cases"),
                ("109 U.S. 3 (1883)", "CIVIL RIGHTS CASES.",
                 "Civil Rights Cases"),
                ("109 U.S. 3 (1883)", "CIVIL RIGHTS CASES.<br/>UNITED STATES"
                 "<br/>v.<br/>STANLEY.<br/>SAME<br/>v.<br/>RYAN.",
                 "Civil Rights Cases"),
                ("79 U.S. 457 (1871)", "LEGAL TENDER CASES.<br/>KNOX<br/>v."
                 "<br/>LEE.<br/>PARKER<br/>v.<br/>DAVIS.",
                 "Legal Tender Cases"),
                ("112 U.S. 580 (1884)", "HEAD MONEY CASES.<br/>EDYE &amp; "
                 "Another<br/>v.<br/>ROBERTSON, Collector.",
                 "Head Money Cases"),
                ("207 U.S. 463 (1908)", "EMPLOYERS' LIABILITY CASES.<br/>"
                 "HOWARD<br/>v.<br/>ILLINOIS CENTRAL RAILROAD COMPANY.",
                 "Employers’ Liability Cases")):
            with self.subTest(cited=cited, caption=caption[:40]):
                blocks = parse_opinion_blocks(_scholar_page(cite_line,
                                                            caption))
                self.assertEqual(
                    abbreviate_case_name(scholar_caption_name(blocks)),
                    cited)
                # The opinion database reads the caption the same way.
                from opinion_db import _caption_name
                self.assertEqual(abbreviate_case_name(
                    normal_case_caption(_caption_name(blocks))), cited)

    def test_a_stored_or_listed_name_too(self):
        for name, cited in (
                # An opinion database record saved before this reading.
                ("Slaughter-house Cases. the Butchers’ Benevolent Ass'n of "
                 "New Orleans v. Crescent City Live-stock Landing & "
                 "Slaughter-house Company. Paul Esteben, L. Ruch",
                 "Slaughter-House Cases"),
                # CourtListener's and case.law's names: no T6 abbreviation.
                ("Civil Rights Cases", "Civil Rights Cases"),
                ("The Civil Rights Cases", "Civil Rights Cases"),
                ("Legal Tender Cases. Knox v. Lee", "Legal Tender Cases"),
                ("Sinking-Fund Cases.", "Sinking-Fund Cases"),
                ("Penn Central Merger and N & W Inclusion Cases",
                 "Penn Central Merger and N & W Inclusion Cases"),
                ("The Prize Cases", "Prize Cases")):
            with self.subTest(name=name[:40]):
                self.assertEqual(abbreviate_case_name(name), cited)

    def test_a_group_its_caption_never_names(self):
        # Google Scholar heads 109 U.S. 3 with the five cases' own captions,
        # and the Civil Rights Cases were cited "United States v. Stanley".
        stanley = ("United States v. Stanley. U.S. v. Ryan. U.S. v. Nichols. "
                   "U.S. v. Singleton. Robinson & Wife v. Memphis & "
                   "Charleston R.R. Company.")
        for cites, cited in (
                (["109 U.S. 3"], "109 U.S. 3"),
                (["3 S.Ct. 18"], "3 S. Ct. 18"),
                (["3 S. Ct. 18", "27 L. Ed. 835", "109 U.S. 3"],
                 "109 U.S. 3")):
            with self.subTest(cites=cites):
                self.assertEqual(bluebook_display_name({
                    "caseName": stanley, "citation": cites,
                    "court_id": "scotus", "dateFiled": "1883-10-15"}),
                    f"Civil Rights Cases, {cited} (1883)")
        for cites in (("109 U. S. 3",), ("27 L.Ed. 835",), ("", "3 S. Ct. 18")):
            with self.subTest(cites=cites):
                self.assertEqual(group_case_name(*cites),
                                 "Civil Rights Cases")
        for cites in ((), ("",), ("109 U.S. 4",), ("1109 U.S. 3",),
                      ("109 U.S. 30",), ("3 F. 18",)):
            with self.subTest(cites=cites):
                self.assertIsNone(group_case_name(*cites))

    def test_where_the_rule_stands_aside(self):
        for name, cited in (
                ("In re Marriage Cases", "In re Marriage Cases"),
                ("In re Western Liquid Asphalt Cases",
                 "In re W. Liquid Asphalt Cases"),
                # A firm's name that ends in the word.
                ("Brief Cases, Inc. v. Jones", "Brief Cases, Inc. v. Jones"),
                # A heading that only counts the cases or joins them.
                ("Consolidated Cases. Smith v. Jones",
                 "Consol. Cases. Smith v. Jones"),
                ("Two Cases", "Two Cases"),
                # One case's popular name is left as before.
                ("The Pocket Veto Case", "Pocket Veto Case")):
            with self.subTest(name=name):
                self.assertEqual(abbreviate_case_name(name), cited)


class SpelledOutSeparatorTests(unittest.TestCase):
    """The New York reports set "agt." where others set "v." — Lowber agt.
    Wells, 13 How. Pr. 454, was cited "Lowber agt. Wells" — and the Bluebook
    writes "v."  An organization's own "Against" is no separator: "MOTHERS
    AGAINST DRUNK DRIVING, Appellant." had been cited "Mothers v. Drunk
    Driving"."""

    def _cited(self, caption: str, cite_line: str = "13 How. Pr. 454 (1856)"):
        from google_scholar import parse_opinion_blocks
        blocks = parse_opinion_blocks(_scholar_page(cite_line, caption))
        return abbreviate_case_name(scholar_caption_name(blocks))

    def test_agt_is_v(self):
        for caption in ("LOWBER agt. WELLS.",
                        "WILLIAM LOWBER agt. HENRY WELLS and others.",
                        "LOWBER agst. WELLS."):
            with self.subTest(caption=caption):
                self.assertEqual(self._cited(caption), "Lowber v. Wells")
        # A name from CourtListener or the opinion database, too.
        self.assertEqual(abbreviate_case_name("Lowber agt. Wells"),
                         "Lowber v. Wells")

    def test_but_an_agent_is_no_separator(self):
        self.assertEqual(abbreviate_case_name("Smith, Gen. Agt. v. Jones"),
                         "Smith, Gen. Agt. v. Jones")

    def test_the_earliest_reports_against_still_is(self):
        self.assertEqual(
            self._cited("CHIRAC and Others against REINICKER.",
                        "24 U.S. 280 (1826)"), "Chirac v. Reinicker")

    def test_an_organization_s_against_is_its_name(self):
        for caption, cited in (
                ("MOTHERS AGAINST DRUNK DRIVING, Appellant.",
                 "Mothers Against Drunk Driving"),
                ("CITIZENS AGAINST RENT CONTROL, Petitioner.",
                 "Citizens Against Rent Control"),
                ("WARD ET AL.<br/>v.<br/>ROCK AGAINST RACISM.",
                 "Ward v. Rock Against Racism")):
            with self.subTest(caption=caption):
                self.assertEqual(self._cited(caption, "123 F.3d 1 (1997)"),
                                 cited)


class PartnersCapacityTests(unittest.TestCase):
    """Partners suing or sued as partners are cited by name alone: "RUSSELL
    ET AL., CO-PARTNERS, v. TODD ET AL., CO-PARTNERS." (309 U.S. 280) had
    been cited "Russell, Co-Partners v. Todd, Co-Partners"."""

    def test_the_capacity_goes(self):
        from google_scholar import parse_opinion_blocks
        for caption in (
                "RUSSELL ET AL., CO-PARTNERS,<br/>v.<br/>TODD ET AL., "
                "CO-PARTNERS.",
                "RUSSELL ET AL., COPARTNERS,<br/>v.<br/>TODD ET AL., "
                "PARTNERS."):
            with self.subTest(caption=caption):
                blocks = parse_opinion_blocks(
                    _scholar_page("309 U.S. 280 (1940)", caption))
                self.assertEqual(
                    abbreviate_case_name(scholar_caption_name(blocks)),
                    "Russell v. Todd")
        # A name stored or listed that way, too.
        self.assertEqual(abbreviate_case_name(
            "Russell et al., Co-Partners v. Todd et al., Co-Partners"),
            "Russell v. Todd")

    def test_a_firm_s_partners_stay(self):
        for name in ("Goldman, Sachs & Partners v. Jones",
                     "Jones v. Acme Partners, L.P.",
                     "Silver Lake Partners, L.P. v. Jones"):
            with self.subTest(name=name):
                self.assertEqual(abbreviate_case_name(name), name)


class CapitalizedFirstPartyTests(unittest.TestCase):
    """The reporter sets the party a case is named by in capitals and the
    parties listed after it in ordinary case (rule 10.2.1(a)).  "The
    TRUSTEES OF INDIANA UNIVERSITY and Teresa Dobrzykowski" (432 F. Supp. 3d
    786) had been cited "Isabell v. Trs. of Ind. Univ. & Teresa
    Dobrzykowski": no comma parted them, and an institution and a person
    are no pair any other rule splits."""

    ISABELL = _scholar_page(
        "432 F.Supp.3d 786 (2020)",
        "Cynthia ISABELL, Plaintiff,<br/>v.<br/>The TRUSTEES OF INDIANA "
        "UNIVERSITY and Teresa Dobrzykowski, Defendants.",
        "CAUSE NO. 3:18cv364 DRL-MGG.",
        "United States District Court, N.D. Indiana, South Bend Division.",
        "January 13, 2020.")

    @staticmethod
    def _names(page: str) -> tuple[str, str]:
        """The case's name as the opinion window and as the opinion
        database read it."""
        from google_scholar import parse_opinion_blocks
        from opinion_db import extract_record
        return (
            abbreviate_case_name(
                scholar_caption_name(parse_opinion_blocks(page))),
            extract_record("https://scholar.google.com/scholar_case?case=1",
                           page)["name"])

    def test_isabell(self):
        from google_scholar import parse_opinion_blocks
        self.assertEqual(
            bluebook_display_name(scholar_item_from_blocks(
                parse_opinion_blocks(self.ISABELL))),
            "Isabell v. Trs. of Ind. Univ., 432 F. Supp. 3d 786 (N.D. Ind. "
            "2020)")
        self.assertEqual(self._names(self.ISABELL),
                         ("Isabell v. Trs. of Ind. Univ.",) * 2)

    def test_the_parties_in_ordinary_case_go(self):
        for cite_line, caption, cited in (
                # A second institution, which no rule of persons drops.
                ("714 F.3d 516 (2013)",
                 "Katherine LEES, Plaintiff-Appellant,<br/>v.<br/>CARTHAGE "
                 "COLLEGE and Lexington Insurance Company, "
                 "Defendants-Appellees.",
                 "Lees v. Carthage Coll."),
                ("586 F.2d 695 (1978)",
                 "Ahssem RIFAI, Petitioner-Appellant,<br/>v.<br/>UNITED "
                 "STATES PAROLE COMMISSION and Warden, United States "
                 "Penitentiary, McNeil Island, Washington, "
                 "Respondents-Appellees.",
                 "Rifai v. U.S. Parole Comm'n"),
                # A person, the capitals the surname: "Bank" is no bank.
                ("334 A.3d 1258 (2025)",
                 "Noah BANK and Edward Shin, Plaintiffs-Respondents,<br/>v."
                 "<br/>Marie LEE, Defendant-Appellant.",
                 "Bank v. Lee"),
                ("735 F.3d 588 (2013)",
                 "Christian SERINO, Plaintiff-Appellant,<br/>v.<br/>Alec "
                 "HENSLEY and City of Oakland City, Indiana, "
                 "Defendants-Appellees.",
                 "Serino v. Hensley")):
            with self.subTest(cited=cited):
                window, database = self._names(_scholar_page(cite_line,
                                                             caption))
                self.assertEqual(window, cited)
                # The database reads no capitals for a surname, so it can
                # keep a given name no list knows ("Ahssem Rifai") — but
                # not the parties after the first.
                self.assertTrue(database.endswith(cited), database)

    def test_one_party_stays_whole(self):
        from bluebook_names import first_party_in_capitals
        for side in (
                # A firm's own "& Co." after its capitals.
                "MORGAN STANLEY & Co., Defendant.",
                # A conjunction in capitals is inside the name.
                "SECURITIES AND EXCHANGE COMMISSION, Appellee,",
                "SID & MARTY KROFFT TELEVISION PRODUCTIONS, INC.",
                # Capitals again after it: persons, for the rules of
                # persons to read, or a caption the capitals don't settle.
                "Robert SMITH and Mary SMITH, Plaintiffs,",
                "In re Scott Jay GILL & Jane Phyllis Gill, Debtors. BECK "
                "MOTORS, INC., Plaintiff,",
                # One case throughout says nothing.
                "Trustees of Indiana University and Teresa Dobrzykowski",
                "TRUSTEES OF INDIANA UNIVERSITY AND TERESA DOBRZYKOWSKI"):
            with self.subTest(side=side):
                self.assertEqual(first_party_in_capitals(side), side)
        # Initials and a firm's legal form are capitals ordinary case keeps.
        self.assertEqual(first_party_in_capitals(
            "Diane PLYLER, M.D., and Mt. Hope Family Practice, Inc."),
            "Diane PLYLER, M.D.")


class InstitutionThenPersonTests(unittest.TestCase):
    """A name with no capitals to read — typed, or from CourtListener —
    names its first party all the same: a person after an institution's
    "&" or "and" is the next party (rule 10.2.1(a)), comma or no.
    "Isabell v. Trustees of Indiana University & Teresa Dobrzykowski" had
    been cited with Dobrzykowski."""

    def test_the_person_goes(self):
        for name, cited in (
                ("Isabell v. Trustees of Indiana University & Teresa "
                 "Dobrzykowski", "Isabell v. Trs. of Ind. Univ."),
                ("Isabell v. Trustees of Indiana University and Teresa M. "
                 "Dobrzykowski", "Isabell v. Trs. of Ind. Univ."),
                # …as a source abbreviated it.
                ("Isabell v. Trs. of Ind. Univ. & Teresa Dobrzykowski",
                 "Isabell v. Trs. of Ind. Univ."),
                # The institution's own "and" stays.
                ("Smith v. Department of Health and Human Services and "
                 "Kathleen Sebelius", "Smith v. Dep't of Health & Hum. "
                                      "Servs."),
                ("Smith v. Department of Justice & Eric Holder, Jr.",
                 "Smith v. Dep't of Just."),
                ("Smith v. Warner Bros. & Steven Spielberg",
                 "Smith v. Warner Bros."),
                ("United Steelworkers of America & John Smith v. Jones",
                 "United Steelworkers of Am. v. Jones")):
            with self.subTest(name=name):
                self.assertEqual(abbreviate_case_name(name), cited)

    def test_one_party_stays_whole(self):
        for name in (
                # Firms named for people open with a name, not an
                # institution.
                "Smith v. Booz Allen & Hamilton",
                "Smith v. Arnold & Porter Kaye Scholer",
                "Smith v. Kirkland & Ellis LLP",
                "Smith v. Bill & Melinda Gates Found.",
                "Smith v. Merrill Lynch, Pierce, Fenner & Smith Inc.",
                # …and an institution named for one may go on naming them.
                "Smith v. Law Offs. of John Doe & Jane Roe",
                # Two institutions are left as they were.
                "Smith v. Trs. of Ind. Univ. & Ind. Univ. Nw.",
                "John & Mary Smith v. Jones",
                "Mr. & Mrs. John Doe v. Jones"):
            with self.subTest(name=name):
                self.assertEqual(abbreviate_case_name(name), name)


class FirmInitialsCaptionTests(unittest.TestCase):
    """A firm keeps the initials in its name (rule 10.2.1(g)).  In Scholar's
    all-caps "S. H. KRESS & CO." the initials had read as a person's given
    names, set in ordinary case before a capitalized surname, and Adickes v.
    S.H. Kress & Co., 398 U.S. 144, was cited "Adickes v. Kress & Co."."""

    def _cited(self, cite_line: str, caption: str) -> str:
        from google_scholar import parse_opinion_blocks
        blocks = parse_opinion_blocks(_scholar_page(cite_line, caption))
        return abbreviate_case_name(scholar_caption_name(blocks))

    def test_a_firm_s_initials_stay(self):
        self.assertEqual(
            self._cited("398 U.S. 144 (1970)",
                        "ADICKES<br/>v.<br/>S. H. KRESS &amp; CO."),
            "Adickes v. S.H. Kress & Co.")
        self.assertEqual(
            self._cited("514 U.S. 779 (1995)",
                        "U. S. TERM LIMITS, INC., ET AL. v. THORNTON ET AL."),
            "U.S. Term Limits, Inc. v. Thornton")
        for caption in ("S. H. KRESS & CO.", "J. C. PENNEY CO.",
                        "F. W. WOOLWORTH CO., INC."):
            with self.subTest(caption=caption):
                self.assertEqual(collapse_personal_all_caps_run(caption),
                                 caption)

    def test_a_person_s_still_go(self):
        self.assertEqual(
            self._cited("1 F.4th 1 (2021)",
                        "J. W. SMITH, Petitioner<br/>v.<br/>Brent BREWBAKER"),
            "Smith v. Brewbaker")


class SurnameAndOneWordPartyTests(unittest.TestCase):
    """A T6 word that is somebody's surname is not abbreviated, and neither
    is a party named by one word: "West v. Atkins" had been "W. v. Atkins",
    and "Weeks v. United States" "Wks. v. United States"."""

    def test_a_one_word_party_is_left_whole(self):
        for name, cited in (
                ("West v. Atkins", "West v. Atkins"),
                ("Weeks v. United States", "Weeks v. United States"),
                ("Street v. New York", "Street v. New York"),
                ("English v. General Electric Co.",
                 "English v. Gen. Elec. Co."),
                ("Doe v. Board", "Doe v. Board"),
                # …"The" dropped first.
                ("Smith v. The Tribune", "Smith v. Tribune")):
            with self.subTest(name=name):
                self.assertEqual(abbreviate_case_name(name), cited)

    def test_but_the_commissioner_is_comm_r(self):
        self.assertEqual(abbreviate_case_name("Commissioner v. Glenshaw "
                                              "Glass Co."),
                         "Comm'r v. Glenshaw Glass Co.")
        self.assertEqual(abbreviate_case_name("Smith v. Commissioner"),
                         "Smith v. Comm'r")

    def test_a_surname_after_a_given_name(self):
        for name, cited in (
                ("Oliver North v. Doe", "North v. Doe"),
                ("Adam West v. Doe", "West v. Doe"),
                ("Della Street v. Doe", "Street v. Doe"),
                ("Jim Justice v. Doe", "Justice v. Doe"),
                ("John English v. Doe", "English v. Doe"),
                ("Mae West, Warden v. Doe", "West v. Doe"),
                ("Michael Eng v. Doe", "Eng v. Doe")):
            with self.subTest(name=name):
                self.assertEqual(abbreviate_case_name(name), cited)

    def test_but_not_without_one(self):
        self.assertEqual(abbreviate_case_name("Wall Street v. Doe"),
                         "Wall St. v. Doe")
        self.assertEqual(abbreviate_case_name("Equal Justice v. Doe"),
                         "Equal Just. v. Doe")

    def test_a_firm_named_for_mr_weeks(self):
        self.assertEqual(abbreviate_case_name("Weeks Marine, Inc. v. Doe"),
                         "Weeks Marine, Inc. v. Doe")

    def test_a_scholar_caption_s_capitals_mark_the_surname(self):
        from bluebook_names import is_personal_all_caps_run
        self.assertTrue(is_personal_all_caps_run(["NORTH"], ["Oliver"]))
        self.assertFalse(is_personal_all_caps_run(["STREET", "CO."],
                                                  ["Wall"]))


class LegislatorAndInterestCaptionTests(unittest.TestCase):

    def test_a_senator_s_office_is_no_part_of_the_name(self):
        self.assertEqual(
            abbreviate_case_name("McConnell, U.S. Senator v. FEC"),
            "McConnell v. FEC")

    def test_in_the_interest_of_is_in_re(self):
        # Rule 10.2.1(b): In re J.W., 645 S.W.3d 726 (Tex. 2022).
        for name in ("In the Interest of J.W.", "In re Interest of J.W.",
                     "In re the Interest of J.W."):
            with self.subTest(name=name):
                self.assertEqual(abbreviate_case_name(name), "In re J.W.")

    def test_a_coordinated_proceeding_is_cited_by_its_matter(self):
        # Like "the Application of", a description of the proceeding is
        # what "In re" already says (rule 10.2.1(b)).
        from google_scholar import parse_opinion_blocks
        blocks = parse_opinion_blocks(_scholar_page(
            "487 F.2d 191 (1973)",
            "In re Coordinated Pretrial Proceedings In WESTERN LIQUID "
            "ASPHALT CASES.<br/>STATE OF ALASKA et al., Plaintiffs-"
            "Appellants,<br/>v.<br/>STANDARD OIL COMPANY OF CALIFORNIA et "
            "al., Defendants-Appellees."))
        self.assertEqual(abbreviate_case_name(scholar_caption_name(blocks)),
                         "In re W. Liquid Asphalt Cases")
        for name, cited in (
                ("In re Coordinated Pretrial Proceedings in Petroleum "
                 "Products Antitrust Litigation",
                 "In re Petroleum Prods. Antitrust Litig."),
                ("In re Coordinated Pretrial Proceedings in Antibiotic "
                 "Antitrust Actions", "In re Antibiotic Antitrust Actions"),
                ("In re Pretrial Proceedings in the Airline Cases",
                 "In re Airline Cases"),
                # The matter's own name, or nothing after the description.
                ("In re Grand Jury Proceedings", "In re Grand Jury Proc."),
                ("In re Proceedings of the Board of Education",
                 "In re Proc. of the Bd. of Educ."),
                ("In re Coordinated Pretrial Proceedings",
                 "In re Coordinated Pretrial Proc.")):
            with self.subTest(name=name):
                self.assertEqual(abbreviate_case_name(name), cited)

    def test_and_its_link_takes_in_the_name(self):
        import citations
        text = "So held. In the Interest of J.W., 645 S.W.3d 726 (Tex. 2022)."
        spans = [text[s:e] for s, e, *_ in citations.detect_links(text)]
        self.assertIn("In the Interest of J.W., 645 S.W.3d 726 (Tex. 2022)",
                      spans)


class RelatorCaptionTests(unittest.TestCase):
    """A party with its relator (rule 10.2.1(b)): Kendall v. United States
    ex rel. Stokes, 37 U.S. (12 Pet.) 524 (1838), was cited "Kendall v.
    United States" — the caption reader cut ", ON THE RELATION OF …" away as
    a description."""

    KENDALL = _scholar_page(
        "37 U.S. 524 (1838)",
        "AMOS KENDALL, POSTMASTER GENERAL OF THE UNITED STATES, PLAINTIFF IN "
        "ERROR<br/>v.<br/>THE UNITED STATES, ON THE RELATION OF WILLIAM B. "
        "STOKES ET AL.")

    def test_the_relator_is_cited(self):
        from google_scholar import parse_opinion_blocks
        blocks = parse_opinion_blocks(self.KENDALL)
        self.assertEqual(
            abbreviate_case_name(scholar_caption_name(blocks)),
            "Kendall v. United States ex rel. Stokes")

    def test_and_kept_in_the_saved_record(self):
        from opinion_db import extract_record
        self.assertEqual(extract_record(
            "https://scholar.google.com/scholar_case?case=12",
            self.KENDALL)["name"], "Kendall v. United States ex rel. Stokes")

    def test_every_form_of_the_relation(self):
        from google_scholar import parse_opinion_blocks
        for caption, cited in (
                ("UNITED STATES ex rel. John TURNER, Appellant, v. WILLIAMS",
                 "United States ex rel. Turner v. Williams"),
                ("STATE OF INDIANA, upon the relation of Jane ANDERSON, v. "
                 "BRAND", "Indiana ex rel. Anderson v. Brand"),
                ("PEOPLE, at the relation of John DOE, v. ROE",
                 "People ex rel. Doe v. Roe")):
            with self.subTest(caption=caption):
                blocks = parse_opinion_blocks(_scholar_page("1 U.S. 1",
                                                            caption))
                self.assertEqual(
                    abbreviate_case_name(scholar_caption_name(blocks)),
                    cited)

    # Washington v. Chimei Innolux Corp., 659 F.3d 842 (9th Cir. 2011), was
    # cited "Wash. State ex rel. Harris v. …": California's relator, past the
    # semicolon, was hung on Washington, and "WASHINGTON State" read as a
    # name rather than the state.
    CHIMEI = _scholar_page(
        "659 F.3d 842 (2011)",
        "WASHINGTON State; The People of the State of California, ex rel. "
        "Kamala D. Harris, Attorney General of the State of California, as "
        "parens patriae on behalf of natural persons residing in the state; "
        "The State of California; Alameda County, Plaintiffs-Appellees,<br/>"
        "v.<br/>CHIMEI INNOLUX CORP.; Chi Mei Optoelectronics USA, Inc., "
        "Defendants-Appellants.",
        "No. 11-16862.",
        "United States Court of Appeals, Ninth Circuit.",
        "Filed October 3, 2011.")

    def test_a_co_partys_relator_is_not_the_first_partys(self):
        from google_scholar import parse_opinion_blocks
        item = scholar_item_from_blocks(parse_opinion_blocks(self.CHIMEI))
        self.assertEqual(
            bluebook_display_name(item),
            "Washington v. Chimei Innolux Corp., 659 F.3d 842 "
            "(9th Cir. 2011)")

    def test_nor_in_the_saved_record(self):
        from opinion_db import extract_record
        self.assertEqual(extract_record(
            "https://scholar.google.com/scholar_case?case=13",
            self.CHIMEI)["name"], "Washington v. Chimei Innolux Corp.")

    def test_a_state_named_before_its_designation(self):
        for raw, court_state, cited in (
                ("Wash. State v. Chimei Innolux Corp.", "",
                 "Washington v. Chimei Innolux Corp."),
                ("New York State ex rel. Smith v. Jones", "",
                 "New York ex rel. Smith v. Jones"),
                ("Washington State v. Smith", "washington", "State v. Smith"),
                ("Washington State Grange v. Washington State Republican "
                 "Party", "",
                 "Wash. State Grange v. Wash. State Republican Party")):
            with self.subTest(raw=raw):
                self.assertEqual(
                    abbreviate_case_name(raw, court_state=court_state), cited)


class JudgeNameCaseTests(unittest.TestCase):
    """A judge's name from an all-caps byline, in the case it is written."""

    def test_names_with_capitals_inside(self):
        from bylines import fix_name_case
        for caps, name in (
                ("O’CONNOR", "O’Connor"), ("O'CONNOR", "O'Connor"),
                ("O'SCANNLAIN", "O'Scannlain"), ("D'AMATO", "D'Amato"),
                ("McREYNOLDS", "McReynolds"), ("MCKENNA", "McKenna"),
                ("SMITH-JONES", "Smith-Jones"),
                # The source's own capitals say how the name is written.
                ("DeMOSS", "DeMoss"), ("VanDYKE", "VanDyke"),
                ("MacKINNON", "MacKinnon"),
                # All capitals hide them; these judges are listed.
                ("DEMOSS", "DeMoss"), ("VANDYKE", "VanDyke"),
                ("MACKINNON", "MacKinnon"),
                # A "Mac" that is no prefix, unlisted, stays plain.
                ("MACK", "Mack"), ("MACON", "Macon"),
                ("VAN DEVANTER", "Van Devanter"), ("ST. EVE", "St. Eve"),
                ("BROWNING III", "Browning III"), ("R. NELSON", "R. Nelson"),
                ("MR. JUSTICE HOLMES", "Mr. Justice Holmes"),
                ("Wood", "Wood"), ("O'Connor", "O'Connor")):
            with self.subTest(caps=caps):
                self.assertEqual(fix_name_case(caps), name)

    def test_a_line_up_keeps_its_prose(self):
        from bylines import fix_name_case
        self.assertEqual(
            fix_name_case("O’CONNOR, J., delivered the opinion of the "
                           "Court, in which BURGER, C. J., and WHITE, JJ., "
                           "joined."),
            "O’Connor, J., delivered the opinion of the Court, in which "
            "Burger, C. J., and White, JJ., joined.")


class LeadOpinionLabelTests(unittest.TestCase):
    """The lead opinion's label names its author as the writer parentheticals
    name the others, whatever the text's source and its byline's form."""

    @staticmethod
    def _label(first_line, label="Majority Opinion", dissent=False):
        lead = OpinionPart(label, "majority", [
            Block("para", [Span(first_line)]),
            Block("para", [Span("The judgment is affirmed.")])])
        parts = [lead] + ([OpinionPart("Dissent", "dissent", [
            Block("para", [Span("SMITH, J., dissenting.")])])]
            if dissent else [])
        writers(*parts).label_lead(parts)
        return lead.label

    def test_the_surname_alone(self):
        # Mosaic Health, Inc. v. Sanofi-Aventis U.S., LLC, 156 F.4th 68 (2d
        # Cir. 2025): "Opinion (Myrna PÉRez, J.)".
        self.assertEqual(self._label("MYRNA PÉREZ, Circuit Judge:"),
                         "Opinion (Pérez, J.)")

    def test_the_bench_s_surname_over_a_list_of_writings_full_name(self):
        # Andrx Pharms., Inc. v. Biovail Corp. Int'l, 256 F.3d 799 (D.C. Cir.
        # 2001): "Opinion (Karen Lecraft Henderson, J.)".
        header = OpinionPart("Header", "header", [
            Block("para", [Span("Before: HENDERSON, RANDOLPH and GARLAND, "
                                "Circuit Judges.")]),
            Block("para", [Span("Opinion for the court filed by Circuit "
                                "Judge KAREN LeCRAFT HENDERSON.")])])
        lead = OpinionPart("Majority Opinion", "majority", [
            Block("para", [Span("KAREN LECRAFT HENDERSON, Circuit Judge:")]),
            Block("para", [Span("The district court dismissed.")])])
        win = writers(header, lead)
        win.label_lead(win._parts())
        self.assertEqual(lead.label, "Opinion (Henderson, J.)")

    def test_a_state_court_s_byline(self):
        # Tennessee's, after its "OPINION" heading (Givens v. Mullikin, 75
        # S.W.3d 383): the label named no one.
        self.assertEqual(
            self._label("OPINION WILLIAM M. BARKER, J., delivered the opinion "
                        "of the court, in which FRANK F. DROWOTA, III, C.J., "
                        "joined.", dissent=True),
            "Majority Opinion (Barker, J.)")

    def test_who_delivered_it_after_the_court_s_caption(self):
        # CourtListener's text of Werner Enters., Inc. v. Blake, 719 S.W.3d
        # 525 (Tex. 2025): the line comes after the caption and the counsel.
        lead = OpinionPart("Lead Opinion (Blacklock)", "majority", [
            Block("para", [Span(t)]) for t in (
                "Supreme Court of Texas ══════════ No. 23-0493 ══════════",
                "Werner Enterprises, Inc. and Shiraz A. Ali, Petitioners,",
                "v.", "Jennifer Blake, Respondent",
                "On Petition for Review from the Court of Appeals",
                "Argued January 30, 2025",
                "CHIEF JUSTICE BLACKLOCK delivered the opinion of the Court, "
                "in which Justice Devine and Justice Busby joined.",
                "A negligent actor incurs liability only for damages "
                "proximately caused by his negligence.")])
        win = writers(lead)
        win.label_lead(win._parts())
        self.assertEqual(lead.label, "Opinion (Blacklock, C.J.)")

    def test_the_writer_who_signs_it(self):
        # Missouri names the writer only under the opinion: "Zel M. Fischer,
        # Judge" (D.J. ex rel. R.J. v. First Student, Inc., 707 S.W.3d 581).
        lead = OpinionPart("Opinion", "majority", [
            Block("para", [Span(t)]) for t in (
                "SUPREME COURT OF MISSOURI en banc D.J. ) v. ) First Student",
                "First Student, Inc., appeals the circuit court’s judgment.",
                "The judgment is vacated, and the case is remanded.",
                "__________________________ Zel M. Fischer, Judge",
                "Russell, C.J., Ransom, Broniec, and Gooch, JJ., concur; "
                "Wilson, J., dissents in separate opinion filed.")])
        dissent = OpinionPart("Dissenting Opinion (Paul C. Wilson, Judge)",
                              "dissent", [Block("para", [Span(
                                  "I respectfully dissent.")])])
        win = writers(lead, dissent)
        win.label_lead(win._parts())
        self.assertEqual(lead.label, "Majority Opinion (Fischer, J.)")

    def test_a_byline_run_on_into_the_opinion(self):
        # CourtListener's text of a Sixth Circuit opinion.
        self.assertEqual(
            self._label("MURPHY, Circuit Judge. The plaintiff in this case "
                        "provides personnel."),
            "Opinion (Murphy, J.)")

    def test_the_author_a_source_s_own_label_names(self):
        # static.case.law's opinions and CourtListener's sub-opinions carry
        # their author in the label, as the source prints it.
        for label, want in (
                ("Opinion (KAREN NELSON MOORE, Circuit Judge)",
                 "Opinion (Moore, J.)"),
                ("Opinion (Justice Thomas)", "Opinion (Thomas, J.)"),
                ("Opinion (PER CURIAM.)", "Opinion (Per Curiam)"),
                ("Opinion (LAWRENCE P. ZATKOFF, Chief District Judge)",
                 "Opinion (Zatkoff, C.J.)")):
            with self.subTest(label=label):
                self.assertEqual(self._label("The facts are these.", label),
                                 want)


class WriterParentheticalTests(unittest.TestCase):
    @staticmethod
    def _part(kind: str, first_line: str, label: str = "") -> OpinionPart:
        return OpinionPart(
            label or first_line[:90], kind,
            [Block("para", [Span(first_line)])],
        )

    def test_the_surname_the_bench_gives_a_judge(self):
        # PHH Corp. v. CFPB, 881 F.3d 75 (D.C. Cir. 2018) (en banc): the
        # byline prints "KAREN LeCRAFT HENDERSON", the bench and the list
        # of writings "Henderson" — she had been "LeCraft Henderson, J.".
        header = OpinionPart("Header", "header", [
            Block("para", [Span(
                "Before: Garland, Chief Judge, Henderson, Rogers, Tatel, "
                "Brown, Griffith, Kavanaugh, Srinivasan, Millett, Pillard, "
                "Wilkins, and Katsas, Circuit Judges and Randolph, Senior "
                "Circuit Judge.")]),
            Block("para", [Span(
                "Dissenting opinion filed by Circuit Judge Henderson.")])])
        dissent = self._part(
            "dissent", "KAREN LeCRAFT HENDERSON, Circuit Judge, dissenting:")
        win = writers(header, dissent)
        self.assertEqual(win.parenthetical(dissent),
                         "Henderson, J., dissenting")
        # The Ninth Circuit's list of writings names her as she is cited:
        # "Yvonne Gonzalez Rogers" is Gonzalez Rogers, though the Federal
        # Judicial Center files her as Rogers.
        header = OpinionPart("Header", "header", [Block("para", [Span(
            "Opinion by Judge Wardlaw; Concurrence by Judge Gonzalez "
            "Rogers")])])
        rogers = self._part(
            "concurrence",
            "YVONNE GONZALEZ ROGERS, District Judge, concurring:")
        win = writers(header, rogers)
        self.assertEqual(win.parenthetical(rogers),
                         "Gonzalez Rogers, J., concurring")

    def test_the_surname_the_court_s_list_of_writings_gives(self):
        # Wise v. Circosta, 978 F.3d 93 (4th Cir. 2020) (en banc): the
        # byline prints "DIANA GRIBBON MOTZ", the Fourth Circuit's list of
        # writings "Judge Motz" — she had been "Gribbon Motz, J.".
        header = OpinionPart("Header", "header", [Block("para", [Span(
            "Judge Wynn wrote an opinion on the denial of emergency "
            "injunctive relief. Judge Motz wrote a concurring opinion. Judge "
            "Wilkinson and Judge Agee wrote a dissenting opinion in which "
            "Judge Niemeyer joined.")])])
        motz = self._part(
            "concurrence", "DIANA GRIBBON MOTZ, Circuit Judge, concurring in "
            "the denial of emergency injunctive relief:")
        win = writers(header, motz)
        self.assertEqual(win.parenthetical(motz),
                         "Motz, J., concurring in the denial of emergency "
                         "injunctive relief")

    def test_or_failing_that_the_federal_judicial_center_s(self):
        # A middle name that is a maiden name is no part of the surname, and
        # a surname of two words keeps both (see federal_judges).
        for line, cited in (
                ("DIANA GRIBBON MOTZ, Circuit Judge, concurring.",
                 "Motz, J., concurring"),
                ("KIM McLANE WARDLAW, Circuit Judge, dissenting:",
                 "Wardlaw, J., dissenting"),
                ("J. HARVIE WILKINSON III, Circuit Judge, concurring:",
                 "Wilkinson, J., concurring"),
                ("PEDRO A. DELGADO HERNÁNDEZ, District Judge, concurring:",
                 "Delgado Hernández, J., concurring"),
                ("FRANKLIN S. VAN ANTWERPEN, Circuit Judge, dissenting.",
                 "Van Antwerpen, J., dissenting"),
                ("ANA DE ALBA, Circuit Judge, concurring:",
                 "de Alba, J., concurring"),
                ("AMY J. ST. EVE, Circuit Judge, concurring.",
                 "St. Eve, J., concurring"),
                # An initial alone tells two judges of the name apart.
                ("R. NELSON, Circuit Judge, dissenting:",
                 "R. Nelson, J., dissenting"),
                # Not a federal judge: the given names go, as before.
                ("ROSEMARY T. QUILLFEATHER, J., dissenting.",
                 "Quillfeather, J., dissenting")):
            with self.subTest(line=line[:30]):
                part = self._part("dissent" if "dissent" in line
                                  else "concurrence", line)
                win = writers(part)
                self.assertEqual(win.parenthetical(part), cited)

    def test_an_opinion_in_chambers(self):
        # Rule 10.6.1: Maryland v. King, 567 U.S. 1301 (2012) (Roberts,
        # C.J., in chambers); Morison v. United States, 486 U.S. 1306 (1988)
        # (Rehnquist, C.J., in chambers).  Each had been cited as though the
        # Court's own opinion.
        for header, byline, cited in (
                ("Opinion in Chambers", "CHIEF JUSTICE ROBERTS, Circuit "
                 "Justice.", "Roberts, C.J., in chambers"),
                ("ON APPLICATION FOR CONTINUED RELEASE FROM DETENTION",
                 "Chief Justice Rehnquist, Circuit Justice.",
                 "Rehnquist, C.J., in chambers"),
                ("ON APPLICATION FOR STAY", "MR. JUSTICE DOUGLAS, Circuit "
                 "Justice.", "Douglas, J., in chambers"),
                # A bare byline under the reports' heading.
                ("IN CHAMBERS", "MR. JUSTICE DOUGLAS.",
                 "Douglas, J., in chambers")):
            with self.subTest(byline=byline):
                head = OpinionPart("Header", "header", [
                    Block("para", [Span(header)])])
                lead = OpinionPart("Majority Opinion", "majority", [
                    Block("para", [Span(byline)]),
                    Block("para", [Span("The application is denied.")])])
                win = writers(head, lead)
                self.assertEqual(win.parenthetical(lead), cited)
                win.label_lead(win._parts())
                self.assertEqual(
                    lead.label,
                    f"Opinion in Chambers ({cited[:-len(', in chambers')]})")
        # A Justice's byline alone is the Court's opinion's.
        lead = OpinionPart("Majority Opinion", "majority", [
            Block("para", [Span("MR. JUSTICE DOUGLAS.")])])
        win = writers(lead)
        self.assertEqual(win.parenthetical(lead), "")

    def test_judges_writing_together(self):
        # Rule 10.6.1, as the Bluebook names several: an ampersand before
        # the last, and a Chief first, apart.
        for line, cited in (
                # Wise v. Circosta, 978 F.3d 93 (4th Cir. 2020) (en banc):
                # it had been (Wilkinson and Agee, J., dissenting).
                ("WILKINSON and AGEE, Circuit Judges, with whom NIEMEYER, "
                 "Circuit Judge, joins, dissenting:",
                 "Wilkinson & Agee, JJ., dissenting"),
                # Dobbs v. Jackson Women’s Health Org., 597 U.S. 215 (2022):
                # it had been (Breyer, J., dissenting).
                ("JUSTICE BREYER, JUSTICE SOTOMAYOR, and JUSTICE KAGAN, "
                 "dissenting.", "Breyer, Sotomayor & Kagan, JJ., dissenting"),
                ("Justice BREYER, Justice SOTOMAYOR, and Justice KAGAN, "
                 "dissenting.", "Breyer, Sotomayor & Kagan, JJ., dissenting"),
                ("SMITH, JONES and BROWN, JJ., concurring.",
                 "Smith, Jones & Brown, JJ., concurring"),
                ("KING, Circuit Judge, and HAMILTON, Senior Circuit Judge, "
                 "concurring:", "King & Hamilton, JJ., concurring"),
                ("CHIEF JUSTICE REHNQUIST and JUSTICE WHITE, dissenting.",
                 "Rehnquist, C.J., & White, J., dissenting"),
                # Two dissents under one heading (United States v. Reese, 92
                # U.S. 214), each Justice styled so.
                ("MR. JUSTICE CLIFFORD and MR. JUSTICE HUNT dissenting.",
                 "Clifford & Hunt, JJ., dissenting"),
                # One writer, whoever joins, and whatever ends the name or
                # follows its title (Wilson v. Wilson, 984 S.W.2d 898; Acad.
                # of Allergy & Asthma in Primary Care v. Amerigroup Tenn.,
                # Inc., 164 F.4th 529).
                ("JUSTICE THOMAS, with whom THE CHIEF JUSTICE and JUSTICE "
                 "ALITO join, dissenting.", "Thomas, J., dissenting"),
                ("MILAN D. SMITH, JR., Circuit Judge, dissenting:",
                 "Smith, J., dissenting"),
                ("BIRCH, J., Separate Dissenting Opinion.",
                 "Birch, J., Dissenting Opinion"),
                ("KETHLEDGE, Circuit Judge. concurring.",
                 "Kethledge, J., concurring")):
            with self.subTest(line=line[:30]):
                part = self._part("dissent" if "dissent" in line
                                  else "concurrence", line)
                self.assertEqual(writers().parenthetical(part),
                                 cited)

    def test_the_judges_joining_are_left_out(self):
        # Rule 10.6.1 names the writer alone, wherever the byline names
        # those joining: Jansen v. Packaging Corp. of Am., 123 F.3d 490.
        for line, cited in (
                ("FLAUM, Circuit Judge, concurring, joined by CUMMINGS, "
                 "BAUER (in No. 96-1361), CUDAHY (in 95-3128), KANNE (in "
                 "part), and EVANS, Circuit Judges.",
                 "Flaum, J., concurring"),
                ("SHWARTZ, Circuit Judge, dissenting, with whom RESTREPO, "
                 "Circuit Judge, joins.", "Shwartz, J., dissenting"),
                ("SPINA, J. (dissenting, with whom Sosman and Cordy, JJ., "
                 "join).", "Spina, J., dissenting"),
                # …nor, with none joining, the parenthesis the role is in.
                ("SHIRLEY S. ABRAHAMSON, J. (dissenting).",
                 "Abrahamson, J., dissenting"),
                # Judges writing together (rule 10.6.1).
                ("SHRIVER and CROWNOVER, JJ., concurring.",
                 "Shriver & Crownover, JJ., concurring"),
                ("WILLIAM A. BABLITCH, J. (concurring in part, dissenting "
                 "in part).",
                 "Bablitch, J., concurring in part, dissenting in part"),
                # A vote heading the voter's opinion (Mitchell v. Harmony,
                # 54 U.S. 115; State v. Ramos, 231 So. 3d 44; City of New
                # York v. Chapman Docks Co., 1 A.D.2d 895).
                ("Mr. Justice DANIEL dissented.", "Daniel, J., dissenting"),
                ("LOBRANO, J., CONCURS IN THE RESULTS.",
                 "Lobrano, J., concurring in the result"),
                ("Nolan, P. J., dissents and votes to affirm, with the "
                 "following memorandum:", "Nolan, P.J., dissenting")):
            with self.subTest(line=line[:30]):
                part = self._part("concurrence" if "concurring" in line
                                  or "CONCURS" in line else "dissent", line)
                self.assertEqual(writers().parenthetical(part),
                                 cited)

    def test_a_judge_the_bench_names_in_full_to_tell_apart(self):
        # The Seventh Circuit names every judge by surname but Diane P. Wood
        # (Harlington Wood sat on it too); she had been "P. Wood, J.".
        header = OpinionPart("Header", "header", [Block("para", [Span(
            "Before POSNER, Chief Judge, and CUMMINGS, BAUER, CUDAHY, "
            "COFFEY, FLAUM, EASTERBROOK, MANION, KANNE, ROVNER, DIANE P. "
            "WOOD, and EVANS, Circuit Judges.")])])
        wood = self._part(
            "dissent", "DIANE P. WOOD, Circuit Judge, joined by EASTERBROOK "
            "and ROVNER, Circuit Judges, concurring and dissenting.")
        # The opinions speak of her as "Judge Wood", which says nothing of
        # the name she is cited by.
        lead = OpinionPart("Majority Opinion", "majority", [Block("para", [
            Span("Judge Wood’s opinion for the panel had held that "
                 "Ellerth could proceed.")])])
        win = writers(header, lead, wood)
        self.assertEqual(win.parenthetical(wood),
                         "Diane P. Wood, J., concurring and dissenting")
        # A bench that prints every name in full sets none apart, and the
        # given names go with the initials after them.
        for line, cited in (
                ("ROSEMARY S. POOLER, Circuit Judge, concurring.",
                 "Pooler, J., concurring"),
                ("DEBRA ANN LIVINGSTON, Circuit Judge, concurring.",
                 "Livingston, J., concurring")):
            with self.subTest(line=line):
                header = OpinionPart("Header", "header", [Block("para", [
                    Span("Before: ROSEMARY S. POOLER, DEBRA ANN "
                         "LIVINGSTON, and DENNY CHIN, Circuit Judges.")])])
                part = self._part("concurrence", line)
                win = writers(header, part)
                self.assertEqual(win.parenthetical(part), cited)

    def test_a_statement_respecting_an_order(self):
        # Acad. of Allergy & Asthma in Primary Care v. Amerigroup Tenn.,
        # Inc., 164 F.4th 529 (6th Cir. 2026): the bylines sit under the
        # headings the Sixth Circuit sets between rules.
        def part(kind, heading, byline):
            return OpinionPart(byline[:90], kind, [
                Block("para", [Span("__________________")]),
                Block("para", [Span(f"{heading} __________________")]),
                Block("para", [Span(byline)]),
                Block("para", [Span("I concur in nothing said here.")])])
        header = OpinionPart("Header", "header", [Block("para", [Span(
            "Before: SUTTON, Chief Judge; KETHLEDGE and MURPHY, Circuit "
            "Judges.")])])
        bush = part("separate", "STATEMENT",
                    "JOHN K. BUSH, Circuit Judge, respecting the denial of "
                    "rehearing en banc.")
        murphy = part("concurrence", "CONCURRENCE",
                      "MURPHY, Circuit Judge, with whom SUTTON, Chief Judge, "
                      "and KETHLEDGE, Circuit Judge, join, concurring in the "
                      "denial of rehearing en banc.")
        win = writers(header, bush, murphy)
        self.assertEqual(
            win.parenthetical(bush),
            "statement of Bush, J., respecting the denial of rehearing en "
            "banc")
        self.assertEqual(
            win.parenthetical(murphy),
            "Murphy, J., concurring in the denial of rehearing en banc")
        # The Supreme Court's own form.
        for line, cited in (
                ("Statement of JUSTICE SOTOMAYOR respecting the denial of "
                 "certiorari.",
                 "statement of Sotomayor, J., respecting the denial of "
                 "certiorari"),
                ("Statement of JUSTICE KAVANAUGH, with whom JUSTICE GORSUCH "
                 "joins, respecting the denial of certiorari.",
                 "statement of Kavanaugh, J., respecting the denial of "
                 "certiorari")):
            with self.subTest(line=line[:30]):
                self.assertEqual(writers().parenthetical(
                    self._part("separate", line)), cited)

    def test_a_label_naming_a_writing_that_dissents_in_part(self):
        # A static.case.law or CourtListener part whose text names no role:
        # the label says it.
        part = OpinionPart(
            "Concurrence in Part & Dissent in Part (STAPLETON, Circuit Judge)",
            "dissent", [Block("para", [Span("I agree with the majority's "
                                            "treatment of the first claim.")])])
        self.assertEqual(writers().parenthetical(part),
                         "Stapleton, J., concurring in part and dissenting in "
                         "part")

    def test_a_writing_s_own_title_and_its_signer(self):
        # Missouri's, as segmentation labels them (D.J. ex rel. R.J. v. First
        # Student, Inc., 707 S.W.3d 581): the caption the court repeats and
        # the title lead the writing.
        def cited(label, kind):
            return writers().parenthetical(OpinionPart(
                label, kind, [Block("para", [Span(t)]) for t in (
                    "10 SUPREME COURT OF MISSOURI en banc D.J. ) v. ) No. "
                    "SC100702", label.split(" (")[0].upper(),
                    "The principal opinion vacates the judgment.")]))
        self.assertEqual(cited("Dissenting Opinion (Paul C. Wilson, Judge)",
                               "dissent"), "Wilson, J., dissenting")
        self.assertEqual(
            cited("Opinion Concurring in Part and Dissenting in Part (Mary "
                  "R. Russell, Chief Justice)", "dissent"),
            "Russell, C.J., concurring in part and dissenting in part")
        self.assertEqual(
            cited("Opinion Concurring in Result (W. Brent Powell, Judge)",
                  "concurrence"), "Powell, J., concurring in the result")
        self.assertEqual(cited("Dissenting Opinion", "dissent"), "")

    def test_a_byline_s_footnote_mark_takes_no_colon_with_it(self):
        part = self._part(
            "concurrence",
            "GRIFFITH, Circuit Judge, concurring in the judgment:[1]")
        self.assertEqual(writers().parenthetical(part),
                         "Griffith, J., concurring in the judgment")

    def test_a_two_letter_surname_is_cased(self):
        # United States v. Rahimi, 61 F.4th 443 (5th Cir. 2023).
        header = OpinionPart("Header", "header", [Block("para", [Span(
            "Before JONES, HO, and WILSON, Circuit Judges.")])])
        ho = self._part("concurrence",
                        "JAMES C. HO, Circuit Judge, concurring:")
        win = writers(header, ho)
        self.assertEqual(win.parenthetical(ho),
                         "Ho, J., concurring")

    def test_joinder_byline_without_role_uses_part_kind(self):
        # Cohen v. California, 403 U.S. 15 (1971): Blackmun's byline names
        # only the joiners; the role was read from his opening lines when
        # the part was segmented.
        part = self._part(
            "dissent",
            "MR. JUSTICE BLACKMUN, with whom THE CHIEF JUSTICE and "
            "MR. JUSTICE BLACK join.",
        )
        self.assertEqual(
            writers().parenthetical(part),
            "Blackmun, J., dissenting",
        )

    def test_a_curly_apostrophe_keeps_the_capital_after_it(self):
        # Kelo v. City of New London, 545 U.S. 469 (2005): Scholar prints
        # "O’CONNOR" with a curly apostrophe, which the casing split at no
        # apostrophe but the straight one — "(O’connor, J., dissenting)".
        part = self._part(
            "dissent",
            "JUSTICE O’CONNOR, with whom THE CHIEF JUSTICE, JUSTICE SCALIA, "
            "and JUSTICE THOMAS join, dissenting.")
        self.assertEqual(writers().parenthetical(part),
                         "O’Connor, J., dissenting")

    def test_a_page_marker_with_a_letter_is_no_part_of_the_name(self):
        # Perry Educ. Ass'n v. Perry Local Educators' Ass'n, 460 U.S. 37
        # (1983): Scholar opens Brennan's dissent with the marker "*55B",
        # which was read into the name — "(*55B Justice Brennan, J.,
        # dissenting)".
        byline = ("JUSTICE BRENNAN, with whom JUSTICE MARSHALL, JUSTICE "
                  "POWELL, and JUSTICE STEVENS join, dissenting.")
        marked = OpinionPart(byline[:90], "dissent", [Block("para", [
            Span("*55B", pagenum=True), Span(" " + byline)])])
        self.assertEqual(writers().parenthetical(marked),
                         "Brennan, J., dissenting")
        # And as text, the way a CourtListener opinion carries it.
        self.assertEqual(
            writers().parenthetical(
                self._part("dissent", "*55B " + byline)),
            "Brennan, J., dissenting")

    def test_separate_opinion_of_heading_uses_resolved_role(self):
        part = self._part(
            "dissent", "Separate opinion of MR. JUSTICE McREYNOLDS."
        )
        self.assertEqual(
            writers().parenthetical(part),
            "McReynolds, J., dissenting",
        )

    def test_unresolved_separate_opinion_uses_neutral_parenthetical(self):
        part = self._part(
            "separate", "Separate opinion of MR. JUSTICE STORY."
        )
        writer = writers().parenthetical(part)
        self.assertEqual(
            writer,
            "Story, J., separate opinion",
        )
        win = cited_reader({
            "name": "Example v. Example", "cite": "1 U.S. 10",
            "display_cite": "1 U.S. 10", "court": "", "year": "1800",
            "omit_parenthetical": "", "pin_kind": "page",
        })
        plain, _rtf = win._case_citation(None, writer)
        self.assertEqual(
            plain,
            "Example v. Example, 1 U.S. 10 (1800) "
            "(Story, J., separate opinion).",
        )
        self.assertEqual(win._PART_BOX_TAGS["separate"], "box-separate")
        self.assertEqual(win._PART_LABEL_COLORS["separate"], "#7a7365")
        self.assertEqual(win._SEPARATE_BG, "#f7f3e9")

    def test_a_lead_opinion_that_only_announces_the_judgment(self):
        part = self._part(
            "majority",
            "JUSTICE O'CONNOR announced the judgment of the Court and "
            "delivered an opinion, in which THE CHIEF JUSTICE, JUSTICE "
            "STEVENS, and JUSTICE SOUTER join.")
        self.assertEqual(writers().parenthetical(part),
                         "plurality opinion")

    def test_the_opinion_of_the_court_but_for_some_parts(self):
        # Mullin v. Doe, Nos. 25-1083, 25-1084 (U.S. June 25, 2026): only
        # Part III-A is a plurality's, so the opinion is cited as the
        # Court's; a quotation from III-A is the quoter's to mark.
        for byline in (
                "JUSTICE ALITO, announced the judgment of the Court and "
                "delivered the opinion of the Court with respect to all but "
                "Part III-A, and an opinion with respect to Part III-A, in "
                "which THE CHIEF JUSTICE, JUSTICE THOMAS, and JUSTICE "
                "KAVANAUGH join.",
                "Justice THOMAS announced the judgment of the Court and "
                "delivered the opinion of the Court with respect to Parts I, "
                "III-B, III-C, and IV, and an opinion with respect to Parts "
                "II and III-A."):
            with self.subTest(byline=byline[:40]):
                part = self._part("majority", byline)
                self.assertEqual(writers().parenthetical(part), "")

    def test_spelled_out_bare_judge_byline(self):
        part = self._part("concurrence", "CLINTON, Judge.")
        self.assertEqual(
            writers().parenthetical(part),
            "Clinton, J., concurring",
        )

    def test_comma_after_justice_in_byline(self):
        # Alleyne v. United States: Scholar prints "Justice, ALITO,
        # dissenting."
        part = self._part("dissent", "Justice, ALITO, dissenting.")
        self.assertEqual(
            writers().parenthetical(part),
            "Alito, J., dissenting",
        )

    def test_full_name_circuit_byline_reduces_to_surname(self):
        part = self._part(
            "concurrence",
            "TOBY HEYTENS, Circuit Judge, with whom Judges HARRIS and "
            "BENJAMIN join, concurring:",
        )
        self.assertEqual(
            writers().parenthetical(part),
            "Heytens, J., concurring",
        )
        # Disambiguating initials survive (two Nelsons on the CA9 bench).
        part = self._part(
            "dissent", "R. NELSON, Circuit Judge, dissenting:")
        self.assertEqual(
            writers().parenthetical(part),
            "R. Nelson, J., dissenting",
        )


class CombinedOpinionCompletenessTests(unittest.TestCase):
    def test_lone_unpaginated_combined_record_is_still_a_body_candidate(self):
        combined = {
            "type": "010combined",
            "plain_text": "Lead opinion.\n\nJustice Jones, dissenting.\n\nI dissent.",
        }
        self.assertIs(pick_combined_opinion([combined]), combined)

    def test_truncated_combined_cannot_hide_typed_separate_writings(self):
        opinions = [
            {"type": "010combined", "html": "<p>combined</p>"},
            {"type": "020lead", "html": "<p>lead</p>"},
            {"type": "035concurrenceinpart", "html": "<p>Ryan</p>"},
            {"type": "030concurrence", "html": "<p>Williams</p>"},
        ]
        combined_parts = [OpinionPart("Opinion", "majority", [])]

        self.assertFalse(combined_parts_cover_typed(opinions, combined_parts))

    def test_more_complete_combined_document_remains_eligible(self):
        opinions = [
            {"type": "010combined", "html": "<p>combined</p>"},
            {"type": "020lead", "html": "<p>lead</p>"},
            {"type": "040dissent", "html": "<p>dissent</p>"},
        ]
        combined_parts = [
            SimpleNamespace(kind="majority"),
            SimpleNamespace(kind="concurrence"),
            SimpleNamespace(kind="dissent"),
        ]

        self.assertTrue(combined_parts_cover_typed(opinions, combined_parts))


class FederalCasesLookupTests(unittest.TestCase):
    """Offline pieces of the Federal Cases case-number resolution: the name
    query builder's OCR forgiveness, the headnote-number verifier, and the
    F. Cas. volume extraction (courtlistener.find_fedcas_case's helpers)."""

    def test_name_queries_tightest_first_with_ocr_variants(self):
        from courtlistener import _fedcas_name_queries

        qs = _fedcas_name_queries("Har-ney v. The Sydney L. Wright")
        # The name as printed, then de-hyphenated, then ANDed tokens, then
        # the one-edit fuzzy tokens.
        self.assertEqual(qs[0], 'caseName:"Har-ney v. The Sydney L. Wright"')
        self.assertIn('caseName:"Harney v. The Sydney L. Wright"', qs)
        self.assertTrue(any("~1" in q for q in qs))

    def test_name_queries_join_surname_particles(self):
        from courtlistener import _fedcas_name_queries

        # CourtListener titles the case "Macy v. DeWolf" — the joined
        # spelling must be searched as its own variant.
        qs = _fedcas_name_queries("Macy v. De Wolf")
        self.assertIn('caseName:"Macy v. DeWolf"', qs)

    def test_headnote_number_reads_only_the_head(self):
        from courtlistener import _fedcas_headnote_number

        self.assertEqual(
            _fedcas_headnote_number(
                "<p>Case No. 2,717. Lien on Foreign Vessel.</p>"),
            "2717")
        self.assertEqual(
            _fedcas_headnote_number("[Case No. 6,082a.]"), "6082a")
        # A number later in the headnotes is a cross-reference, not the
        # case's own number.
        self.assertIsNone(
            _fedcas_headnote_number(
                "Approving The Nestor, Case No. 10,126."))
        self.assertIsNone(_fedcas_headnote_number(""))

    def test_fcas_volume_from_citation_strings_and_dicts(self):
        from courtlistener import _fcas_volume

        self.assertEqual(_fcas_volume(["18 F. Cas. 9", "1 Sumn. 73"]), 18)
        self.assertEqual(_fcas_volume(["18 Fed. Cas. 9"]), 18)
        self.assertEqual(
            _fcas_volume([{"volume": 5, "reporter": "F. Cas.", "page": 680}]),
            5)
        self.assertEqual(
            _fcas_volume([
                {"volume": 5, "reporter": "Fed. Cas.", "page": 680},
            ]),
            5,
        )
        self.assertIsNone(_fcas_volume(["410 U.S. 113"]))

    def test_detect_links_routes_fedcas_and_nominative_parallels(self):
        from citations import detect_links

        links = detect_links(
            "See The General Smith, 4 Wheat. [17 U. S.] 438; Cole v. The "
            "Atlantic, Case No. 2,976; The Chusan, Id. 2,717.")
        actions = [a for _s, _e, a in links]
        self.assertIn(("cite", "4 Wheat. 438"), actions)
        fedcas = [json.loads(v) for k, v in actions if k == "fedcas"]
        self.assertEqual(
            [(f["no"], f.get("name")) for f in fedcas],
            [("2976", "Cole v. The Atlantic"), ("2717", "The Chusan")])


if __name__ == "__main__":
    unittest.main()
