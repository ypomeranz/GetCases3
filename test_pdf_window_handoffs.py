"""What a PDF's window asks of the app: to open the case's text, and to follow
a citation clicked on its pages."""

import unittest
from unittest import mock

try:
    import citation_opener
    import courtlistener_gui as gui
    import reader_window
    import pdf_window
except ImportError:     # no tkinter
    gui = None


@unittest.skipIf(gui is None, "courtlistener_gui needs tkinter")
class CitationTests(unittest.TestCase):
    def window(self, app):
        win = object.__new__(pdf_window.PdfWindow)
        win._app = app
        win._dialog_parent = mock.Mock(return_value="parent")
        win._say = mock.Mock()
        return win

    def test_a_click_is_followed_by_the_app(self):
        app = object.__new__(gui.CourtListenerGUI)
        win = self.window(app)
        with mock.patch.object(citation_opener, "follow_citation") as follow:
            win._open_cite(("cite", "410 U.S. 113"), "Roe v. Wade")
        follow.assert_called_once_with(
            app, "parent", ("cite", "410 U.S. 113"), win._say,
            snippet="Roe v. Wade")

    def test_without_an_app_it_opens_in_the_browser(self):
        win = self.window(None)
        with mock.patch.object(pdf_window, "open_citation_in_browser") as opened:
            win._open_cite(("cite", "410 U.S. 113"), "Roe v. Wade")
        opened.assert_called_once_with(("cite", "410 U.S. 113"), "Roe v. Wade")


@unittest.skipIf(gui is None, "courtlistener_gui needs tkinter")
class TextTests(unittest.TestCase):
    def test_the_app_opens_the_reader_on_the_text_found(self):
        app = object.__new__(gui.CourtListenerGUI)
        with mock.patch.object(reader_window, "ReaderWindow") as reader:
            self.assertIs(app.open_text_reader("host", cl_text="text"),
                          reader.return_value)
        reader.assert_called_once_with("host", app, "", "", cl_text="text")


if __name__ == "__main__":
    unittest.main()
