"""The copy styles an opinion reader offers.

The quotation style is the one with real logic in it: a passage going inside
fresh double quotes has to have its own quotes demoted a level, without touching
apostrophes, in both the plain text and the RTF the clipboard carries.
"""

import ast
import pathlib
import tempfile
import unittest
from unittest import mock

import app_settings
import rtf_output


flip = rtf_output.flip_quotes
flip_rtf = rtf_output.flip_rtf_quotes
esc = rtf_output.rtf_escape

LD, RD = "\u201c", "\u201d"      # “ ”
LS, RS = "\u2018", "\u2019"      # ‘ ’


class QuoteFlipTests(unittest.TestCase):
    """Doubles become singles, singles become doubles, apostrophes stay put."""

    def test_double_quotes_are_demoted_to_single(self):
        self.assertEqual(flip(f"the {LD}plain{RD} meaning"),
                         f"the {LS}plain{RS} meaning")

    def test_single_quotes_are_promoted_to_double(self):
        self.assertEqual(flip(f"the {LS}plain{RS} meaning"),
                         f"the {LD}plain{RD} meaning")

    def test_nested_quotes_swap_together(self):
        # What the reader sees, and what it must become one level in.
        self.assertEqual(
            flip(f"The Court said {LD}the statute is {LS}plain{RS} enough.{RD}"),
            f"The Court said {LS}the statute is {LD}plain{RD} enough.{RS}")

    def test_apostrophes_survive(self):
        for text in [f"the Government{RS}s argument",
                     f"Ass{RS}n of Data Processing",
                     f"O{RS}Connor, J., concurring",
                     f"don{RS}t and won{RS}t",
                     f"the States{RS} rights"]:
            with self.subTest(text=text):
                self.assertEqual(flip(text), text)

    def test_an_apostrophe_inside_a_quotation_still_survives(self):
        self.assertEqual(
            flip(f"{LD}the Government{RS}s theory{RD}"),
            f"{LS}the Government{RS}s theory{RS}")

    def test_a_closing_single_quote_flips_only_when_one_is_open(self):
        # First ’ closes the ‘ that opened; the second is a possessive.
        self.assertEqual(
            flip(f"{LS}plain{RS} and the Government{RS}s view"),
            f"{LD}plain{RD} and the Government{RS}s view")

    def test_straight_double_quotes_are_demoted(self):
        self.assertEqual(flip('the "plain" meaning'), "the 'plain' meaning")

    def test_text_without_quotes_is_unchanged(self):
        self.assertEqual(flip("no quotation marks here at all"),
                         "no quotation marks here at all")


class RtfQuoteFlipTests(unittest.TestCase):
    """The rich copy is the one that lands in a brief, so it flips too."""

    def test_escaped_quotes_are_flipped_in_place(self):
        body = "\\pard\\sa120 the " + esc(LD) + "plain" + esc(RD) + " meaning\\par\n"
        self.assertEqual(
            flip_rtf(body),
            "\\pard\\sa120 the " + esc(LS) + "plain" + esc(RS) + " meaning\\par\n")

    def test_markup_is_left_alone(self):
        body = "\\pard\\sa120 {\\i Roe}\\line plain\\par\n"
        self.assertEqual(flip_rtf(body), body)

    def test_non_quote_escapes_pass_through(self):
        body = "\\pard\\sa120 " + esc("§ 1782 — the em dash") + "\\par\n"
        self.assertEqual(flip_rtf(body), body)

    def test_apostrophes_survive_in_rtf(self):
        body = "\\pard\\sa120 the Government" + esc(RS) + "s view\\par\n"
        self.assertEqual(flip_rtf(body), body)

    def test_plain_and_rtf_flips_agree(self):
        text = (f"The Court held that {LD}the {LS}plain{RS} meaning of the "
                f"Government{RS}s statute{RD} controls.")
        rtf_flipped = flip_rtf(esc(text))
        self.assertEqual(rtf_flipped, esc(flip(text)))


class ParentheticalCopyTests(unittest.TestCase):
    """What a parenthetical copy's quotation parenthetical holds; the
    citation sets it in place (``_bluebook_citation``'s ``explanatory``)."""

    def test_plain_quotation_is_flipped(self):
        passage = f"The Court called it {LD}plain{RD} and O{RS}Connor agreed."
        self.assertEqual(
            rtf_output.parenthetical_plain(passage),
            f"{LD}The Court called it {LS}plain{RS} and "
            f"O{RS}Connor agreed.{RD}",
        )

    def test_notes_about_the_quotation_nest_after_it_in_order(self):
        self.assertEqual(
            rtf_output.parenthetical_plain(
                "words", ("footnote omitted", "emphasis added")),
            f"{LD}words{RD} (emphasis added) (footnote omitted)",
        )

    def test_rtf_drops_the_paragraph_break_and_nests_the_note(self):
        passage = "\\pard The " + esc(LD) + "plain" + esc(RD) + "\\par\n"
        got = rtf_output.parenthetical_rtf(passage, ("footnote omitted",))
        self.assertEqual(
            got,
            (
                esc(LD) + "\\pard The " + esc(LS) + "plain"
                + esc(RS) + esc(RD) + " (footnote omitted)"
            ),
        )


class CopyModePersistenceTests(unittest.TestCase):
    def setUp(self):
        patcher = mock.patch.object(
            app_settings, "CONFIG_PATH",
            pathlib.Path(tempfile.mkdtemp()) / "config.json")
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_default_is_the_long_standing_behaviour(self):
        self.assertEqual(app_settings.load_copy_mode(), "cite")

    def test_each_mode_round_trips(self):
        for mode in app_settings.COPY_MODES:
            with self.subTest(mode=mode):
                app_settings.save_copy_mode(mode)
                self.assertEqual(app_settings.load_copy_mode(), mode)

    def test_an_unknown_mode_is_ignored(self):
        app_settings.save_copy_mode("quote")
        app_settings.save_copy_mode("nonsense")
        self.assertEqual(app_settings.load_copy_mode(), "quote")

    def test_a_corrupt_config_falls_back_to_the_default(self):
        app_settings.CONFIG_PATH.parent.mkdir(parents=True, exist_ok=True)
        app_settings.CONFIG_PATH.write_text("{not json")
        self.assertEqual(app_settings.load_copy_mode(), "cite")

    def test_saving_the_mode_keeps_other_settings(self):
        app_settings.save_config({"api_token": "abc123"})
        app_settings.save_copy_mode("quote")
        self.assertEqual(app_settings.load_config()["api_token"], "abc123")

    def test_the_labels_cover_every_mode(self):
        self.assertEqual(tuple(v for v, _l in app_settings.COPY_MODE_LABELS),
                         app_settings.COPY_MODES)
        self.assertIn(
            ("parenthetical", "Copy as parenthetical"),
            app_settings.COPY_MODE_LABELS,
        )

    def test_x_cycle_visits_every_mode_and_wraps(self):
        mode = app_settings.COPY_MODES[0]
        visited = []
        for _ in app_settings.COPY_MODES:
            visited.append(mode)
            mode = app_settings.next_copy_mode(mode)
        self.assertEqual(tuple(visited), app_settings.COPY_MODES)
        self.assertEqual(mode, app_settings.COPY_MODES[0])


class CopyPreviewPersistenceTests(unittest.TestCase):
    def setUp(self):
        patcher = mock.patch.object(
            app_settings, "CONFIG_PATH",
            pathlib.Path(tempfile.mkdtemp()) / "config.json")
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_the_preview_is_on_until_turned_off(self):
        self.assertTrue(app_settings.load_copy_preview())

    def test_the_choice_round_trips(self):
        for want in (False, True):
            with self.subTest(want=want):
                app_settings.save_copy_preview(want)
                self.assertIs(app_settings.load_copy_preview(), want)

    def test_saving_it_keeps_other_settings(self):
        app_settings.save_config({"api_token": "abc123", "copy_mode": "quote"})
        app_settings.save_copy_preview(False)
        self.assertEqual(app_settings.load_config()["api_token"], "abc123")
        self.assertEqual(app_settings.load_copy_mode(), "quote")


class RtfPreviewReadbackTests(unittest.TestCase):
    """The preview is read back out of the RTF the clipboard is given.

    Building it from the finished document is what keeps the preview honest:
    a copy style that changes the RTF changes the preview with it.
    """

    def runs(self, body):
        return rtf_output.rtf_preview_runs(rtf_output.rtf_document(body))

    def text_of(self, body):
        return "".join(t for t, _s in self.runs(body))

    def styled(self, body, style):
        return [t for t, s in self.runs(body) if style in s]

    def test_the_header_tables_are_not_shown_as_text(self):
        # The font and colour tables are groups of machinery; a reader must
        # never see "Times New Roman;" at the top of the preview.
        text = self.text_of("\\pard\\sa120 Just the passage.\\par\n")
        self.assertEqual(text, "Just the passage.")

    def test_italics_survive(self):
        body = ("\\pard\\sa120 See {\\i Palsgraf v. Long Island R.R. Co.}"
                + esc(", 248 N.Y. 339 (1928).") + "\\par\n")
        self.assertEqual(self.styled(body, "italic"),
                         ["Palsgraf v. Long Island R.R. Co."])

    def test_a_footnote_marker_keeps_its_number_but_not_its_plumbing(self):
        # The marker is wrapped in a bookmark and a hyperlink field: the
        # bookmark name and the HYPERLINK instruction are machinery, and only
        # the field's result — the superscript digit — is visible text.
        body = ("\\pard\\sa120 risk imports"
                "{\\*\\bkmkstart FNR_3}{\\*\\bkmkend FNR_3}"
                "{\\field{\\*\\fldinst{HYPERLINK \\\\l \"FNB_3\"}}"
                "{\\fldrslt {\\super\\fs16 3}}}"
                " relation.\\par\n")
        self.assertEqual(self.text_of(body), "risk imports3 relation.")
        self.assertEqual(self.styled(body, "super"), ["3"])
        self.assertNotIn("FNR_3", self.text_of(body))
        self.assertNotIn("HYPERLINK", self.text_of(body))

    def test_escapes_and_unicode_come_back_as_characters(self):
        body = "\\pard\\sa120 " + esc(f"{LD}a{RD} \\ {{ }} \u00a7 5") + "\\par\n"
        self.assertEqual(self.text_of(body), f"{LD}a{RD} \\ {{ }} \u00a7 5")

    def test_paragraph_shape_and_the_rest_of_the_styles(self):
        body = ("\\pard\\qc\\sa120 {\\b Syllabus}\\par\n"
                "\\pard\\li720\\ri720\\sa120 Indented.\\par\n"
                "\\pard\\sa120 Body {\\cf1\\b *344} and {\\ul under}.\\par\n")
        self.assertEqual(self.styled(body, "center"), ["Syllabus", "\n"])
        self.assertEqual(self.styled(body, "indent"), ["Indented.\n"])
        self.assertEqual(self.styled(body, "underline"), ["under"])
        self.assertEqual(self.styled(body, "pagenum"), ["*344"])

    def test_an_unknown_control_word_is_dropped_rather_than_printed(self):
        body = "\\pard\\sa120 \\somethingnew Plain enough.\\par\n"
        self.assertEqual(self.text_of(body), "Plain enough.")

    def test_junk_never_raises(self):
        for junk in ("", "{", "}}}", "not rtf", "{\\rtf1\\ansi", "\\u"):
            with self.subTest(junk=junk):
                rtf_output.rtf_preview_runs(junk)   # must not raise


class PreviewElisionTests(unittest.TestCase):
    def test_a_short_copy_is_shown_whole(self):
        runs = [("A short passage.", frozenset())]
        head, tail, elided = rtf_output.elide_preview_runs(runs)
        self.assertFalse(elided)
        self.assertEqual(head, runs)
        self.assertEqual(tail, [])

    def test_a_long_copy_keeps_the_citation_at_the_end(self):
        # The citation is the thing the preview exists to check, and the copy
        # styles append it last — so eliding only the tail would hide it.
        runs = [("Quoted prose. " * 200, frozenset()),
                ("\n\n", frozenset()),
                ("Palsgraf v. Long Island R.R. Co.", frozenset({"italic"})),
                (", 248 N.Y. 339, 344 (1928).", frozenset())]
        head, tail, elided = rtf_output.elide_preview_runs(runs)
        self.assertTrue(elided)
        self.assertTrue("".join(t for t, _ in head).startswith("Quoted prose."))
        joined = "".join(t for t, _ in tail)
        self.assertTrue(joined.endswith(", 248 N.Y. 339, 344 (1928)."))
        self.assertIn("Palsgraf v. Long Island R.R. Co.",
                      [t for t, s in tail if "italic" in s])

    def test_neither_end_runs_past_its_budget(self):
        runs = [("x" * 5000, frozenset())]
        head, tail, _ = rtf_output.elide_preview_runs(runs, head=40, tail=25)
        self.assertEqual(sum(len(t) for t, _ in head), 40)
        self.assertEqual(sum(len(t) for t, _ in tail), 25)


class CopyMenuLayoutTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.source = pathlib.Path(__file__).with_name(
            "courtlistener_gui.py"
        ).read_text(encoding="utf-8")

    def test_copy_menu_is_appended_after_bookmarks(self):
        tree = ast.parse(self.source)
        node = next(
            item for item in tree.body
            if isinstance(item, ast.FunctionDef)
            and item.name == "_install_history_menubar"
        )
        body = ast.get_source_segment(self.source, node)
        self.assertLess(
            body.rfind("_add_bookmarks_cascade"),
            body.rfind("_add_copy_cascade"),
        )

    def test_citation_only_command_is_first_and_x_is_bound(self):
        menu = self.source.index('label="Copy citation to clipboard"')
        radios = self.source.index("for value, label in COPY_MODE_LABELS")
        self.assertLess(menu, radios)
        self.assertIn('bind("<KeyPress-x>", self._cycle_copy_mode)', self.source)


if __name__ == "__main__":
    unittest.main()
