"""Every name a class asks itself for is one it has.

Code moved out of the GUI file into a module of its own takes its methods
and attributes with it.  A use left behind fails only when it is reached —
or, read with a ``getattr`` that has a default, never says anything at all."""

import ast
import unittest

import app_source

#: Classes that inherit nothing the source does not show, so that all they
#: have can be read off it.
CLASSES = ("CourtListenerGUI", "ReaderWindow", "CitationReader",
           "CopyFinder", "LinkFollower", "OpinionCitation", "OpinionCopier",
           "OpinionExports", "OpinionLinks", "OpinionWriters", "PinJumps",
           "CaseLookup", "CaseOpenRace", "CaseScan", "CaseSuggestions",
           "CitedScan", "SpotlightWindow", "SpotlightHotkey",
           "Bookmarks", "BookmarksMenu", "BookmarkOrganizer", "CaseHistory",
           "LatestOpinionsMenu", "SavedDocuments",
           "CitedScanBookmark", "SavedPages", "ScanFinder", "ScanPlaces",
           "ScanReadings", "ScanView", "TextAhead", "TextPlaces",
           "StatuteWindow", "SlipOpinionWindow", "SlipTextWindow",
           "BriefTextWindow", "LinkedPdfWindow", "BriefCompileResolver",
           "CompileProgressDialog", "OpenWindows", "LineBox", "FoundOpinions",
           "MainWindow", "CaseOpener", "CitedText", "TypedLookup",
           "BrowserClicks", "AppTray", "BriefFiles", "ScholarAccess",
           "OpinionStore", "WarmUp")


def _self_attributes(tree, context):
    return {node.attr for node in ast.walk(tree)
            if isinstance(node, ast.Attribute)
            and isinstance(node.ctx, context)
            and getattr(node.value, "id", "") == "self"}


def _asked_by_name(tree):
    """The names given to ``getattr(self, "…")``."""
    return {node.args[1].value for node in ast.walk(tree)
            if isinstance(node, ast.Call)
            and getattr(node.func, "id", "") == "getattr"
            and getattr(node.args[0], "id", "") == "self"
            and isinstance(node.args[1], ast.Constant)}


def _set_from_outside():
    """The attributes other objects set, of whatever object."""
    return {node.attr for node in ast.walk(app_source.TREE)
            if isinstance(node, ast.Attribute)
            and isinstance(node.ctx, ast.Store)
            and getattr(node.value, "id", "") != "self"}


class DefinedNamesTests(unittest.TestCase):
    def test_nothing_is_asked_for_that_is_not_there(self):
        classes = {node.name: node for node in app_source.TREE.body
                   if isinstance(node, ast.ClassDef)}
        outside = _set_from_outside()
        for name in CLASSES:
            with self.subTest(name=name):
                tree = classes[name]
                has = _self_attributes(tree, ast.Store) | outside
                for node in tree.body:
                    if isinstance(node, ast.FunctionDef):
                        has.add(node.name)
                    elif isinstance(node, (ast.Assign, ast.AnnAssign)):
                        has |= {target.id for target in ast.walk(node)
                                if isinstance(target, ast.Name)
                                and isinstance(target.ctx, ast.Store)}
                asked = (_self_attributes(tree, ast.Load)
                         | _asked_by_name(tree))
                self.assertEqual(sorted(
                    n for n in asked - has if not n.startswith("__")), [])


def _is_app(node) -> bool:
    """Whether *node* is the app, as the modules name it."""
    return (getattr(node, "id", "") == "app"
            or getattr(node, "attr", "") in ("_app", "app"))


class TheAppTests(unittest.TestCase):
    """What the modules ask the app for, and the parts it is made of."""

    def test_it_has_everything_it_is_asked_for(self):
        classes = {node.name: node for node in app_source.TREE.body
                   if isinstance(node, ast.ClassDef)}

        def members(name):
            return (_self_attributes(classes[name], ast.Store)
                    | {node.name for node in classes[name].body
                       if isinstance(node, ast.FunctionDef)})

        app = classes["CourtListenerGUI"]
        has = members("CourtListenerGUI")
        # self.windows = OpenWindows(self): what the part named so is.
        parts = {node.targets[0].attr: node.value.func.id
                 for node in ast.walk(app)
                 if isinstance(node, ast.Assign)
                 and isinstance(node.targets[0], ast.Attribute)
                 and isinstance(node.value, ast.Call)
                 and getattr(node.value.func, "id", "") in classes}
        self.assertIn("case_opener", parts)
        missing = set()
        for node in ast.walk(app_source.TREE):
            if not isinstance(node, ast.Attribute):
                continue
            of = node.value
            if _is_app(of) and node.attr not in has:
                missing.add(f"app.{node.attr}")
            if (isinstance(of, ast.Attribute) and _is_app(of.value)
                    and of.attr in parts
                    and node.attr not in members(parts[of.attr])):
                missing.add(f"app.{of.attr}.{node.attr}")
        self.assertEqual(sorted(missing), [])


if __name__ == "__main__":
    unittest.main()
