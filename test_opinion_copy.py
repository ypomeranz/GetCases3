"""Copying from an opinion: each style the Copy menu offers, over a real text
widget, with a stand-in for the clipboard."""

import os
import tkinter as tk
import unittest
from unittest.mock import Mock, patch

os.environ.setdefault("GETCASES_SKIP_DEPENDENCY_PROMPT", "1")

import opinion_copy
import window_menus
from case_citation import case_citation
from opinion_copy import OpinionCopier
from test_opinion_notes import Opinion, TkTest

BB = {"name": "Doe v. Roe", "cite": "200 U.S. 10", "court": "",
      "year": "1906"}


class CopierTest(TkTest):
    def setUp(self):
        for name, value in (("load_copy_mode", "cite"),
                            ("load_copy_preview", False)):
            self.patch(opinion_copy, name, return_value=value)
        self.saved = self.patch(opinion_copy, "save_copy_mode")
        self.patch(opinion_copy, "save_copy_preview")
        self.clipboard = self.patch(
            opinion_copy.rtf_output, "copy_rich_clipboard",
            return_value="formatted text")
        self.asked = []
        self.status = tk.StringVar(self.root)
        self.copier = OpinionCopier(self.root, self.status, self.cite,
                                    self.cite_case)
        self.opinion = o = Opinion(self.root)
        o.star(12).say(" It “is so” held").call(1, "a").say(" today.\n")
        o.note(1, "a", "The note.").done()
        self.copier.copy_from(o.text, o.notes, lambda: ("Georgia", 11))
        self.copier._preview = Mock()

    def patch(self, where, name, **kw):
        patcher = patch.object(where, name, **kw)
        self.addCleanup(patcher.stop)
        return patcher.start()

    def cite(self, passage, **wording):
        self.asked.append(passage)
        return case_citation(BB, "12" if passage else None, **wording)

    def cite_case(self, for_text):
        return case_citation(
            BB, inline=True, text_name="Doe v. Roe" if for_text else None)

    def copied(self, mode, *words):
        """(RTF, plain) for a copy in *mode* from the first of *words* to the
        last, or of everything."""
        self.copier.mode.set(mode)
        self.opinion.text.tag_remove("sel", "1.0", "end")
        if words:
            self.opinion.text.tag_add(
                "sel", *self.opinion.through(words[0], words[-1]))
        self.copier.copy()
        return self.clipboard.call_args.args[1:]


class StyleTests(CopierTest):
    PASSAGE = ("*12", "today.")

    def test_plain_keeps_everything(self):
        _rtf, plain = self.copied("plain", *self.PASSAGE)
        self.assertEqual(plain, "*12 It “is so” held[1] today.")
        self.assertEqual(self.asked, [])
        self.assertEqual(self.status.get(),
                         "Copied selection as formatted text.")

    def test_a_citation_replaces_the_star_page_and_the_marker(self):
        rtf, plain = self.copied("cite", *self.PASSAGE)
        self.assertEqual(
            plain, "It “is so” held today.\n\nDoe v. Roe, 200 U.S. 10, 12 "
            "(1906) (footnote omitted).\n")
        self.assertIn("{\\i Doe v. Roe}", rtf)
        self.assertNotIn("*12", rtf)

    def test_the_whole_text_keeps_its_markers(self):
        _rtf, plain = self.copied("cite")
        self.assertIn("held[1] today.", plain)
        self.assertTrue(plain.endswith("Doe v. Roe, 200 U.S. 10 (1906).\n"))
        self.assertEqual(self.asked, [None])
        self.assertIn("Copied full text", self.status.get())

    def test_a_quotation_runs_on_into_its_citation(self):
        rtf, plain = self.copied("quote", *self.PASSAGE)
        self.assertEqual(
            plain, "“It ‘is so’ held today.” Doe v. Roe, 200 U.S. 10, 12 "
            "(1906) (footnote omitted).")
        self.assertIn(" {\\i Doe v. Roe}, 200 U.S. 10, 12 (1906) "
                      "(footnote omitted).\\par\n", rtf)

    def test_a_parenthetical_nests_the_note_on_the_quotation(self):
        # Rule 1.5(b): "(footnote omitted)" describes the quoted passage.
        _rtf, plain = self.copied("parenthetical", *self.PASSAGE)
        self.assertEqual(
            plain, "Doe v. Roe, 200 U.S. 10, 12 (1906) (“It ‘is so’ held "
            "today.” (footnote omitted)).")

    def test_a_note_quoted_with_the_text_is_not_omitted(self):
        _rtf, plain = self.copied("quote", "It", "The note.")
        self.assertIn("held[1] today.", plain)
        self.assertNotIn("omitted", plain)


class ChoosingTests(CopierTest):
    def test_choosing_a_style_copies_what_is_selected(self):
        self.copier.mode.set("quote")
        self.copier.mode_chosen()
        self.clipboard.assert_not_called()      # nothing is
        self.opinion.text.tag_add("sel", *self.opinion.at("held"))
        self.copier.mode_chosen()
        self.clipboard.assert_called_once()
        self.saved.assert_called_with("quote")

    def test_x_goes_on_to_the_next(self):
        self.status.set("as it was")
        with patch.object(opinion_copy, "typing_in", return_value=False), \
                patch.object(self.root, "after", create=True) as after:
            self.assertEqual(self.copier.next_mode(), "break")
        self.assertEqual(self.copier.mode.get(), "quote")
        self.assertIn("Copy mode: ", self.status.get())
        after.call_args.args[1]()
        self.assertEqual(self.status.get(), "as it was")

    def test_but_is_a_letter_in_a_field(self):
        with patch.object(opinion_copy, "typing_in", return_value=True):
            self.assertIsNone(self.copier.next_mode())
        self.assertEqual(self.copier.mode.get(), "cite")

    def test_the_menu_sets_and_copies(self):
        reader = Mock(copier=self.copier)
        menu = window_menus.build_copy_menu(self.root, reader)
        menu.invoke("Copy citation to clipboard")
        self.assertEqual(self.clipboard.call_args.args[2],
                         "Doe v. Roe, 200 U.S. 10 (1906).")
        menu.invoke("Copy citation for use in text")
        self.assertEqual(self.clipboard.call_args.args[2],
                         "Doe v. Roe, 200 U.S. 10 (1906)")
        self.assertEqual(
            self.status.get(),
            "Copied the case citation for use in text as formatted text.")


class PreviewTests(CopierTest):
    def test_it_is_headed_by_the_style(self):
        self.copied("plain", "held")
        rtf, label = self.copier._preview.show.call_args.args
        self.assertEqual(rtf, self.clipboard.call_args.args[1])
        self.assertEqual(
            label, dict(opinion_copy.COPY_MODE_LABELS)["plain"])

    def test_and_says_when_the_formatting_was_lost(self):
        self.clipboard.return_value = "plain text"
        self.copier.copy_citation()
        self.assertEqual(self.copier._preview.show.call_args.args[1],
                         "Case citation · plain text only")

    def test_turned_off_it_goes_at_once(self):
        self.copier.preview_on.set(False)
        self.copier.preview_toggled()
        self.copier._preview.hide.assert_called_once_with()

    def test_no_citation_to_copy(self):
        with patch.object(self.copier, "_cite_case", return_value=("", "")):
            self.copier.copy_citation()
        self.clipboard.assert_not_called()
        self.assertIn("No case citation", self.status.get())


if __name__ == "__main__":
    unittest.main()
