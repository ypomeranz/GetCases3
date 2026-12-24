"""Bookmark folders: named folders the bookmarks are kept in, a document in
as many of them as the reader likes, and the Bookmarks menu that shows them.

A bookmark is one stored copy of a document with a list of the places it is
in — "" for the top level of the menu, or a folder's id — so a case filed
under two folders is still one bookmark.  No window is opened, and the config
file is one in a scratch directory, so no real bookmarks are touched.
"""

import itertools
import json
import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

os.environ["GETCASES_SKIP_DEPENDENCY_PROMPT"] = "1"

import slip_opinion_window
import courtlistener_gui
import pdf_window
import floating_pdf
import window_menus
from bookmark_organizer import BookmarkOrganizer
from bookmarks import Bookmarks
from bookmarks_menu import BookmarksMenu
from saved_documents import SavedDocuments


def _document(key, label, kind="scholar"):
    return {"key": key, "label": label, "noun": "case",
            "payload": {"type": kind, "url": "u", "html": "<p>x</p>",
                        "item": {}}}


class _Menu:
    """The menu surface populate_bookmarks_menu uses."""

    def __init__(self):
        self.items = []

    def delete(self, *_args):
        self.items.clear()

    def add_separator(self):
        self.items.append(("--", None))

    def add_command(self, label="", command=None, state=None):
        self.items.append((label, command if state != "disabled" else None))

    def add_cascade(self, label="", menu=None, **_kw):
        self.items.append((label, menu))

    def add_checkbutton(self, label="", variable=None, command=None, **_kw):
        self.items.append((label, (variable, command)))

    def labels(self):
        return [label for label, _x in self.items]

    def get(self, label):
        return next(x for lab, x in self.items if lab == label)


class _Var:
    def __init__(self, master=None, value=None):
        self.value = value

    def get(self):
        return self.value

    def set(self, value):
        self.value = value


class _Owner:
    """A window showing a document: what its bookmark toggle does."""

    def __init__(self, app, key="scholar:9", label="Haaland v. Brackeen",
                 kind="scholar"):
        self.app, self.key, self.label, self.kind = app, key, label, kind
        self.toggled = 0

    def bookmark_descriptor(self):
        return {"key": self.key, "label": self.label, "noun": "case",
                "payload": {"type": self.kind, "url": "https://x/y.pdf"}}

    def toggle_bookmark(self):
        self.toggled += 1
        self.app.bookmarks.toggle(self.bookmark_descriptor())


class _App:
    """What the bookmarks ask of the app."""

    def __init__(self):
        self.root = object()
        self._status_var = Mock()
        self._safe_root_status = self._status_var.set
        self.saved_documents = SavedDocuments(self)
        self.bookmarks = Bookmarks()
        self.bookmarks_menu = BookmarksMenu(self)
        self.windows = SimpleNamespace(of=lambda view: None)


class _Base(unittest.TestCase):
    def setUp(self):
        scratch = Path(tempfile.mkdtemp())
        self.config = scratch / "config.json"
        patcher = patch("app_settings.CONFIG_PATH", self.config)
        patcher.start()
        self.addCleanup(patcher.stop)
        # A submenu is a real Tk menu in the app; here, one more stub.
        child = patch("window_menus.menu_child",
                      side_effect=lambda _menu: _Menu())
        child.start()
        self.addCleanup(child.stop)
        var = patch("bookmarks_menu.tk.BooleanVar", _Var)
        var.start()
        self.addCleanup(var.stop)
        icon = patch("bookmarks_menu.folder_icon", return_value=None)
        icon.start()
        self.addCleanup(icon.stop)
        self.app = _App()
        self.marks = self.app.bookmarks

    def reload(self):
        """The bookmarks as the next run finds them, from the config."""
        return Bookmarks()


class FolderTests(_Base):
    def test_a_folder_is_made_named_and_saved(self):
        folder = self.marks.add_folder("  Takings  clause ")
        self.assertEqual(self.reload().folders(),
                         [{"id": folder, "name": "Takings clause"}])

    def test_no_name_no_folder(self):
        self.assertIsNone(self.marks.add_folder("   "))
        self.assertEqual(self.marks.folders(), [])

    def test_a_name_already_taken_is_that_folder(self):
        # Two folders of one name could not be told apart on the menu.
        first = self.marks.add_folder("Standing")
        self.assertEqual(self.marks.add_folder("standing"), first)
        self.assertEqual(len(self.marks.folders()), 1)

    def test_folders_are_listed_by_name(self):
        for name in ("takings", "Standing", "Abstention"):
            self.marks.add_folder(name)
        self.assertEqual([f["name"] for f in self.marks.folders()],
                         ["Abstention", "Standing", "takings"])

    def test_a_folder_is_renamed_but_not_onto_another(self):
        a = self.marks.add_folder("Takings")
        self.marks.add_folder("Standing")
        self.assertTrue(self.marks.rename_folder(a, "Regulatory Takings"))
        self.assertFalse(self.marks.rename_folder(a, "standing"))
        self.assertFalse(self.marks.rename_folder(a, " "))
        self.assertEqual(self.reload().folder(a)["name"],
                         "Regulatory Takings")

    def test_deleting_a_folder_keeps_its_bookmarks(self):
        a = self.marks.add_folder("Takings")
        b = self.marks.add_folder("Standing")
        self.marks.add(_document("k1", "One"), a)
        self.marks.add(_document("k2", "Two"), a)
        self.marks.add_to("k2", b)
        self.marks.delete_folder(a)
        # One in no other folder goes to the top level; the other stays put.
        self.assertEqual(self.marks.places("k1"), [""])
        self.assertEqual(self.marks.places("k2"), [b])
        self.assertIsNone(self.marks.folder(a))


class PlacementTests(_Base):
    def setUp(self):
        super().setUp()
        self.takings = self.marks.add_folder("Takings")
        self.standing = self.marks.add_folder("Standing")
        self.desc = {"key": "scholar:1", "label": "Knick v. Township of Scott",
                     "noun": "case", "payload": {"type": "scholar"}}

    def test_a_bookmark_goes_to_the_top_level_unless_a_folder_is_named(self):
        self.marks.add(self.desc)
        self.assertEqual(self.marks.places("scholar:1"), [""])

    def test_one_document_in_several_folders_is_one_bookmark(self):
        self.marks.add(self.desc, self.takings)
        self.marks.add(self.desc, self.standing)
        self.marks.add(self.desc, self.standing)   # already there
        self.assertEqual(self.marks.places("scholar:1"),
                         [self.takings, self.standing])
        self.assertEqual(len(self.marks.inside(self.standing)), 1)
        self.assertEqual(self.marks.inside(""), [])

    def test_a_folder_that_is_gone_is_no_place_to_put_one(self):
        self.marks.add(self.desc, "nowhere")
        self.assertEqual(self.marks.places("scholar:1"), [""])

    def test_moving_one_takes_it_out_of_where_it_was(self):
        self.marks.add(self.desc, self.takings)
        self.marks.move("scholar:1", self.takings, self.standing)
        self.assertEqual(self.marks.places("scholar:1"),
                         [self.standing])

    def test_moving_onto_a_place_it_is_already_in_merges_the_two(self):
        self.marks.add(self.desc, self.takings)
        self.marks.add_to("scholar:1", "")
        self.marks.move("scholar:1", self.takings, "")
        self.assertEqual(self.marks.places("scholar:1"), [""])

    def test_out_of_one_folder_it_stays_in_the_others(self):
        self.marks.add(self.desc, self.takings)
        self.marks.add_to("scholar:1", self.standing)
        self.assertIsNone(
            self.marks.take_from("scholar:1", self.takings))
        self.assertEqual(self.marks.places("scholar:1"),
                         [self.standing])

    def test_out_of_the_last_it_is_no_longer_bookmarked(self):
        self.marks.add(self.desc, self.takings)
        removed = self.marks.take_from("scholar:1",
                                                       self.takings)
        self.assertEqual(removed["key"], "scholar:1")
        self.assertFalse(self.marks.has("scholar:1"))

    def test_the_stored_scan_goes_with_the_last_place(self):
        pdf = dict(self.desc, key="pdf:x",
                   payload={"type": "pdf", "url": "https://x/y.pdf"})
        self.marks.add(pdf, self.takings)
        self.marks.add_to("pdf:x", self.standing)
        with patch("bookmarks.bookmark_pdf_delete") as delete:
            self.marks.discard_from("pdf:x", self.takings)
            delete.assert_not_called()
            self.marks.discard_from("pdf:x", self.standing)
            delete.assert_called_once_with("https://x/y.pdf")

    def test_places_are_saved_and_read_back(self):
        self.marks.add(self.desc, self.takings)
        self.marks.add_to("scholar:1", "")
        self.assertEqual(self.reload().places("scholar:1"),
                         [self.takings, ""])

    def test_a_bookmark_saved_before_there_were_folders_is_at_the_top(self):
        self.config.write_text(json.dumps({"bookmarks": [
            {"key": "old:1", "label": "Old", "payload": {"type": "scholar"}},
        ]}))
        self.assertEqual(self.reload().places("old:1"), [""])

    def test_a_saved_folder_that_no_longer_exists_is_dropped(self):
        self.config.write_text(json.dumps({
            "bookmark_folders": [{"id": "f1", "name": "Kept"}],
            "bookmarks": [{"key": "a", "label": "A", "folders": ["f1", "f2"],
                           "payload": {"type": "scholar"}},
                          {"key": "b", "label": "B", "folders": ["f2"],
                           "payload": {"type": "scholar"}}]}))
        marks = self.reload()
        self.assertEqual(marks.places("a"), ["f1"])
        self.assertEqual(marks.places("b"), [""])

    def test_the_organizer_hears_of_every_change(self):
        heard = []
        self.marks.listeners.append(lambda: heard.append(1))
        self.marks.add(self.desc, self.takings)
        self.marks.rename_folder(self.takings, "Regulatory Takings")
        self.assertEqual(len(heard), 2)


class FolderCheckboxTests(_Base):
    """"Bookmark This Case In ▸" — the document on screen, filed and
    unfiled one place at a time."""

    def setUp(self):
        super().setUp()
        self.takings = self.marks.add_folder("Takings")
        self.standing = self.marks.add_folder("Standing")
        self.owner = _Owner(self.app)

    def test_the_first_place_goes_through_the_window_s_own_toggle(self):
        # Which is what stores the copy the bookmark reopens from.
        self.marks.file(self.owner, self.takings, True)
        self.assertEqual(self.owner.toggled, 1)
        self.assertEqual(self.marks.places("scholar:9"),
                         [self.takings])

    def test_later_places_are_added_to_it(self):
        self.marks.file(self.owner, self.takings, True)
        self.marks.file(self.owner, "", True)
        self.assertEqual(self.owner.toggled, 1)
        self.assertEqual(self.marks.places("scholar:9"),
                         [self.takings, ""])

    def test_taken_out_of_one_it_stays_in_the_rest(self):
        self.marks.file(self.owner, self.takings, True)
        self.marks.file(self.owner, self.standing, True)
        self.marks.file(self.owner, self.takings, False)
        self.assertEqual(self.marks.places("scholar:9"),
                         [self.standing])

    def test_the_last_place_goes_through_the_toggle_too(self):
        # Which drops the stored copy with the bookmark.
        self.marks.file(self.owner, self.takings, True)
        self.marks.file(self.owner, self.takings, False)
        self.assertEqual(self.owner.toggled, 2)
        self.assertFalse(self.marks.has("scholar:9"))

    def test_a_new_folder_from_the_menu_takes_the_document_straight_in(self):
        with patch("window_menus.ask_name", return_value="Indian law"):
            folder = self.app.bookmarks_menu.new_folder(None, self.owner)
        self.assertEqual(self.marks.folder(folder)["name"],
                         "Indian law")
        self.assertEqual(self.marks.places("scholar:9"), [folder])

    def test_putting_the_question_away_makes_nothing(self):
        with patch("window_menus.ask_name", return_value=None):
            self.assertIsNone(self.app.bookmarks_menu.new_folder(None, self.owner))
        self.assertFalse(self.marks.has("scholar:9"))


class BookmarksMenuTests(_Base):
    def setUp(self):
        super().setUp()
        self.takings = self.marks.add_folder("Takings")
        self.standing = self.marks.add_folder("Standing")
        self.empty = self.marks.add_folder("Empty one")
        for key, label, places in (
                ("k3", "Roe v. Wade", [""]),
                ("k2", "Lujan v. Defs. of Wildlife", [self.standing]),
                ("k1", "Knick v. Township of Scott", [self.takings]),
                ("k4", "Cedar Point Nursery v. Hassid", [self.takings, ""])):
            with patch("bookmarks.time.time", side_effect=self.clock):
                for place in places:
                    self.marks.add(_document(key, label), place)

    #: Each bookmark is made later than the last.
    clock = itertools.count(1000.0).__next__

    def test_folders_first_then_the_bookmarks_in_none(self):
        menu = _Menu()
        self.app.bookmarks_menu.fill(menu, self.app.root)
        self.assertEqual(menu.labels(), [
            "Empty one", "Standing", "Takings", "--",
            "Cedar Point Nursery v. Hassid", "Roe v. Wade",
            "--", "New Folder…", "Organize Bookmarks…"])

    def test_a_folder_lists_its_own_most_recently_used_first(self):
        menu = _Menu()
        self.app.bookmarks_menu.fill(menu, self.app.root)
        self.assertEqual(menu.get("Takings").labels(), [
            "Cedar Point Nursery v. Hassid", "Knick v. Township of Scott"])
        self.assertEqual(menu.get("Empty one").labels(), ["Empty"])

    def test_the_document_on_screen_leads_with_its_places(self):
        owner = _Owner(self.app, key="k4",
                       label="Cedar Point Nursery v. Hassid")
        menu = _Menu()
        self.app.bookmarks_menu.fill(menu, None, owner)
        self.assertEqual(menu.labels()[:3], [
            "Remove Bookmark for This Case", "Bookmark This Case In", "--"])
        places = menu.get("Bookmark This Case In")
        self.assertEqual(places.labels(), [
            "No Folder", "Empty one", "Standing", "Takings", "--",
            "New Folder…"])
        checked = [label for label, x in places.items
                   if isinstance(x, tuple) and x[0].get()]
        self.assertEqual(checked, ["No Folder", "Takings"])
        # And marked where it is listed.
        self.assertIn("• Cedar Point Nursery v. Hassid",
                      menu.get("Takings").labels())

    def test_a_checkbox_files_the_document(self):
        owner = _Owner(self.app, key="k4")
        menu = _Menu()
        self.app.bookmarks_menu.fill(menu, None, owner)
        places = menu.get("Bookmark This Case In")
        variable, command = places.get("Standing")
        variable.set(True)       # what Tk does before it calls the command
        command()
        self.assertEqual(self.marks.places("k4"),
                         [self.takings, "", self.standing])

    def test_a_document_not_yet_bookmarked_offers_to_be(self):
        owner = _Owner(self.app, key="new:1", label="New v. Case")
        menu = _Menu()
        self.app.bookmarks_menu.fill(menu, None, owner)
        self.assertEqual(menu.labels()[0], "Bookmark This Case")

    def test_the_submenus_of_the_last_opening_are_destroyed(self):
        # The menu is refilled each time it opens; the submenus it made last
        # time go, rather than piling up one set per opening.
        destroyed = []

        class Child(_Menu):
            def destroy(self):
                destroyed.append(self)

        parent = _Menu()
        parent._filled_children = [Child(), Child()]
        kids = list(parent._filled_children)
        window_menus.drop_menu_children(parent)
        self.assertEqual((destroyed, parent._filled_children), (kids, []))
        menu = _Menu()
        with patch("window_menus.drop_menu_children") as drop:
            self.app.bookmarks_menu.fill(menu, self.app.root)
        drop.assert_called_once_with(menu)


class KeptScanTests(_Base):
    """A scan is kept beside its bookmark, and an opinion's text in it."""

    def toggle(self, kind):
        document = _document(f"{kind}:1", "Roe v. Wade", kind)
        document["payload"]["url"] = "https://s/1.pdf"
        self.marks.toggle(document, b"%PDF-1")

    def test_only_what_is_opened_by_its_scan_has_it_kept(self):
        with patch("bookmarks.bookmark_pdf_save") as save, \
                patch("bookmarks.bookmark_pdf_delete") as delete:
            for kind in ("scholar", "cl", "statute", "engrep", "leghist"):
                self.toggle(kind)
                self.assertTrue(self.marks.has(f"{kind}:1"))
                self.toggle(kind)
                self.assertFalse(self.marks.has(f"{kind}:1"))
            save.assert_not_called()
            delete.assert_not_called()

    def test_it_comes_and_goes_with_the_bookmark(self):
        for kind in ("pdf", "slip", "cited"):
            with patch("bookmarks.bookmark_pdf_save") as save, \
                    patch("bookmarks.bookmark_pdf_delete") as delete:
                self.toggle(kind)
                save.assert_called_once_with("https://s/1.pdf", b"%PDF-1")
                self.toggle(kind)
                delete.assert_called_once_with("https://s/1.pdf")


class OrganizerTests(_Base):
    """The pieces of the Organize Bookmarks window easier read than driven
    without a display."""

    def test_ctrl_or_option_copies_instead_of_moving(self):
        copy = BookmarkOrganizer._copy_modifier
        self.assertTrue(copy(0x0004))
        self.assertFalse(copy(0))
        # Tk's Windows port raises Mod1 for Num Lock: never a copy.
        self.assertFalse(copy(0x0008))

    def test_it_is_one_window_brought_forward_when_asked_again(self):
        with patch("bookmarks_menu.BookmarkOrganizer") as window:
            window.return_value.alive.return_value = True
            self.app.bookmarks_menu.organize()
            self.app.bookmarks_menu.organize()
        window.assert_called_once()
        window.return_value.surface.assert_called_once_with()


class _Recorder:
    """Stands in for a window class: records how it was opened."""

    def __init__(self):
        self.calls = []

    def __call__(self, *args, **kwargs):
        self.calls.append((args, kwargs))


class EverySourceTests(_Base):
    """Whatever is open can be bookmarked, as pages or as text."""

    def test_a_statutes_at_large_page_is_a_source_to_bookmark(self):
        win = object.__new__(pdf_window.PdfWindow)
        win._app, win._is_case = self.app, False
        win._url = "https://www.govinfo.gov/link/statute/124/119"
        win._title = "124 Stat. 119"
        desc = win.bookmark_descriptor()
        self.assertEqual(desc["key"], f"pdf:{win._url}")
        self.assertEqual(desc["noun"], "source")
        self.assertIs(desc["payload"]["is_case"], False)

    def test_and_reopens_as_one(self):
        opened = _Recorder()
        self.marks.add({
            "key": "pdf:https://g/statute/124/119", "label": "124 Stat. 119",
            "noun": "source",
            "payload": {"type": "pdf", "url": "https://g/statute/124/119",
                        "title": "124 Stat. 119", "is_case": False}})
        entry = self.marks.entry("pdf:https://g/statute/124/119")
        with patch("pdf_window.PdfWindow", opened):
            self.app.bookmarks_menu.opener(entry)()
        (_args, kwargs), = opened.calls
        self.assertIs(kwargs["is_case"], False)
        self.assertTrue(kwargs["local_pdf"])

    def test_a_case_scan_saved_before_still_reopens_as_a_case(self):
        opened = _Recorder()
        entry = {"key": "pdf:u", "label": "Roe",
                 "payload": {"type": "pdf", "url": "u", "title": "Roe"}}
        with patch("pdf_window.PdfWindow", opened):
            self.app.bookmarks_menu.opener(entry)()
        self.assertIs(opened.calls[0][1]["is_case"], True)

    def test_a_cited_case_s_scan_reopens_through_its_own_window(self):
        reopened = []
        entry = {"key": "pdf:https://c/2.pdf", "label": "Roe v. Wade",
                 "payload": {"type": "cited", "url": "https://c/2.pdf",
                             "cite": "410 U.S. 113"}}
        with patch("case_lookup.reopen_scan",
                   side_effect=lambda app, payload, label, status:
                   reopened.append((payload["url"], label))):
            self.app.bookmarks_menu.opener(entry)()
        self.assertEqual(reopened, [("https://c/2.pdf", "Roe v. Wade")])

    def _viewer(self, mode="pdf", reader=None, bookmarks=None, host=None):
        viewer = object.__new__(floating_pdf.FloatingPdfWindow)
        viewer._app, viewer._mode = self.app, mode
        viewer._reader, viewer._bookmarks = reader, bookmarks
        viewer._text_host = host
        return viewer

    def test_the_text_on_screen_bookmarks_the_opinion(self):
        reader, scan = _Owner(self.app), _Owner(self.app, key="pdf:u")
        viewer = self._viewer("text", reader=reader, bookmarks=scan)
        self.assertIs(viewer._bookmark_owner(), reader)

    def test_the_pages_on_screen_bookmark_the_scan(self):
        reader, scan = _Owner(self.app), _Owner(self.app, key="pdf:u")
        viewer = self._viewer("pdf", reader=reader, bookmarks=scan)
        self.assertIs(viewer._bookmark_owner(), scan)

    def test_pages_found_for_a_text_window_bookmark_its_case(self):
        reader = _Owner(self.app)
        self.assertIs(self._viewer("pdf", reader=reader)._bookmark_owner(),
                      reader)

    def test_a_document_built_into_the_text_side_bookmarks_itself(self):
        # A slip opinion in a reporter window: no opinion reader, only the
        # document registered for the frame it was built in.
        slip = _Owner(self.app, key="slip:u")
        host = SimpleNamespace(document_viewer=slip)
        viewer = self._viewer("pdf", host=host)
        self.assertIs(viewer._bookmark_owner(), slip)

    def test_with_nothing_to_bookmark_there_is_nothing(self):
        self.assertIsNone(self._viewer("pdf")._bookmark_owner())

    def test_a_slip_opinion_s_text_is_bookmarked_as_the_slip_opinion(self):
        slip = _Owner(self.app, key="slip:u", label="Trump v. Anderson")
        text = object.__new__(slip_opinion_window.SlipTextWindow)
        text._bookmarks = slip
        self.assertEqual(text.bookmark_descriptor()["key"], "slip:u")
        text.toggle_bookmark()
        self.assertEqual(slip.toggled, 1)
        self.assertTrue(self.marks.has("slip:u"))
        text._bookmarks = None
        self.assertIsNone(text.bookmark_descriptor())


if __name__ == "__main__":
    unittest.main()
