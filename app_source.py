"""The source of the app's window code, for tests that read it.

Some tests check a window's methods without opening one, by lifting them out
of the source.  The code is spread over the main file and the modules split
from it; :data:`SRC` joins them, so a test need not know which holds what.
Used only by tests.
"""

import ast
from pathlib import Path

FILES = (
    "courtlistener_gui.py",
    "widgets.py",
    "window_menus.py",
    "strip_icons.py",
    "reader_keys.py",
    "text_find.py",
    "page_images.py",
    "part_rail.py",
    "output_jobs.py",
    "pdf_output.py",
    "pdf_pane.py",
    "view_hosts.py",
    "print_dialog.py",
    "printed_record.py",
    "floating_pdf.py",
    "load_window.py",
    "pdf_window.py",
    "leghist_window.py",
    "eng_rep_window.py",
    "open_links.py",
    "spotlight_list.py",
    "spotlight_view.py",
    "spotlight_rows.py",
    "spotlight_search.py",
    "spotlight_window.py",
    "mac_panel.py",
    "mac_update.py",
    "case_suggestions.py",
    "open_windows.py",
    "lookup_dialogs.py",
    "stored_opinions.py",
    "statute_window.py",
    "statute_tables.py",
    "statute_sources.py",
    "citation_opener.py",
    "case_chooser.py",
    "slip_opinion_window.py",
    "brief_windows.py",
    "brief_check_window.py",
    "brief_later.py",
    "cited_cases_download.py",
    "gc_timer.py",
    "kept_answers.py",
    "kept_files.py",
    "kept_searches.py",
    "opinion_numbers.py",
    "parallel_cites.py",
    "recent_scotus.py",
    "scholar_numbers.py",
    "reader_font.py",
    "spotlight_hotkey.py",
    "settings_dialogs.py",
    "allowance_dialog.py",
    "bookmarks.py",
    "bookmarks_menu.py",
    "bookmark_organizer.py",
    "case_history.py",
    "latest_opinions_menu.py",
    "saved_documents.py",
    "window_front.py",
    "saved_opinion_search.py",
    "text_justify.py",
    "reader_margins.py",
    "reader_popups.py",
    "side_panel.py",
    "panel_room.py",
    "panel_lines.py",
    "panel_views.py",
    "citing_view.py",
    "citing_place.py",
    "citing_rows.py",
    "outline_view.py",
    "court_picker.py",
    "opinion_notes.py",
    "pin_cites.py",
    "pin_numbers.py",
    "pin_jumps.py",
    "opinion_links.py",
    "copy_finder.py",
    "text_places.py",
    "scan_places.py",
    "scan_reading.py",
    "saved_pages.py",
    "case_scan.py",
    "scan_view.py",
    "scan_finder.py",
    "case_race.py",
    "case_lookup.py",
    "text_ahead.py",
    "cited_scan.py",
    "opinion_copies.py",
    "citation_reader.py",
    "link_follower.py",
    "case_citation.py",
    "case_facts.py",
    "citation_lookup.py",
    "opinion_citation.py",
    "opinion_writers.py",
    "citation_dialog.py",
    "opinion_copy.py",
    "opinion_export.py",
    "export_dialogs.py",
    "reader_window.py",
    "main_window.py",
    "main_menu.py",
    "case_opener.py",
    "cited_text.py",
    "typed_lookup.py",
    "case_download.py",
    "browser_clicks.py",
    "app_tray.py",
    "app_updates.py",
    "brief_files.py",
    "scholar_access.py",
    "scholar_notice.py",
    "opinion_store.py",
    "warm_up.py",
    "mac_awake.py",
    "dependencies.py",
)

SRC = "\n\n".join(
    Path(__file__).with_name(name).read_text(encoding="utf-8")
    for name in FILES)
TREE = ast.parse(SRC)
_LINES = SRC.encode("utf-8").splitlines(keepends=True)


def segment(node) -> str:
    """The source of *node*, a node of :data:`TREE`: what
    ``ast.get_source_segment`` answers, without splitting the whole source
    into lines again each time."""
    lines = _LINES[node.lineno - 1:node.end_lineno]
    lines[-1] = lines[-1][:node.end_col_offset]
    lines[0] = lines[0][node.col_offset:]
    return b"".join(lines).decode("utf-8")
