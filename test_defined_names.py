"""Every name a class asks itself for is one it has.

Code moved out of the GUI file into a module of its own takes its methods
and attributes with it.  A use left behind fails only when it is reached —
or, read with a ``getattr`` that has a default, never says anything at all."""

import ast
import unittest

import app_source

#: Classes that inherit nothing the source does not show, so that all they
#: have can be read off it.
CLASSES = ("CourtListenerGUI", "_ScholarTextWindow", "CitationReader",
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
           "CompileProgressDialog", "OpenWindows", "LineBox", "FoundOpinions")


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


if __name__ == "__main__":
    unittest.main()
