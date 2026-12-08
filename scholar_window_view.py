"""The Scholar page shown only when the reader has a CAPTCHA to answer."""

from bs4 import BeautifulSoup
from PySide6.QtCore import QTimer, QUrl
from PySide6.QtWebEngineCore import QWebEnginePage
from PySide6.QtWebEngineWidgets import QWebEngineView

import scholar_pages
from scholar_browser import _PAGE_LOAD_TIMEOUT, _SOLVE_TIMEOUT


def _google_page(url):
    return (url.scheme() == "https" and url.port(443) == 443
            and not url.userInfo() and url.host() in
            {"scholar.google.com", "www.google.com", "google.com"})


class ScholarPage(QWebEnginePage):
    refused = ""  # the host of the last page this one would not go to

    def acceptNavigationRequest(self, url, kind, is_main_frame):
        if not is_main_frame or _google_page(url):
            return True
        self.refused = url.host()
        return False


class LookupView(QWebEngineView):
    def __init__(self, profile, requested, solve, notify, finished):
        super().__init__()
        self.setPage(ScholarPage(profile, self))
        self.requested = requested
        self.key = scholar_pages.page_key(requested)
        self.solve = solve
        self.notify = notify
        self.finished = finished
        self.reading = False
        self.navigation = 0
        self.shown_navigation = None
        self.load_ok = True
        self.resize(860, 680)
        self.setWindowTitle("GetCases — Google Scholar verification")
        self.loadStarted.connect(self._navigating)
        self.loadFinished.connect(self._loaded)
        self.deadline = QTimer(self, singleShot=True)
        self.deadline.timeout.connect(
            lambda: self._finish("blocked", "Google Scholar did not return the requested page in time"))
        self.poll = QTimer(self, interval=750)
        self.poll.timeout.connect(self._read)

    def start(self):
        self.deadline.start(1000 * _PAGE_LOAD_TIMEOUT)
        self.load(QUrl(self.requested))

    def _navigating(self):
        self.navigation += 1

    def _loaded(self, ok):
        self.load_ok = ok
        self._read()

    def _read(self):
        if not self.finished or self.reading or self.page().isLoading():
            return
        self.reading = True
        nav, url = self.navigation, self.url().toString()
        self.page().toHtml(lambda html: self._inspect(nav, url, html))

    def _inspect(self, nav, url, html):
        self.reading = False
        if not self.finished or nav != self.navigation or url != self.url().toString():
            return
        if scholar_pages.is_challenge(url, html):
            widget = BeautifulSoup(html, "html.parser").select_one(
                '.g-recaptcha, #recaptcha, iframe[src*="recaptcha"], '
                'form#captcha-form, form#recaptcha-form, input[name="captcha"]')
            if not self.solve or not widget:
                self._finish("blocked", "Google Scholar refused the lookup")
            elif self.shown_navigation is None:
                self.shown_navigation = nav
                self.show()
                self.raise_()
                self.activateWindow()
                self.deadline.start(1000 * _SOLVE_TIMEOUT)
                self.notify("challenge", None)
            elif nav != self.shown_navigation:
                self._finish("blocked", "Google Scholar presented another CAPTCHA")
        elif not self.load_ok:
            # Scholar sends a profile not signed in to Google to sign in
            # before it shows case law, a search or an opinion.
            self._finish("blocked", (
                "Google Scholar wants a signed-in Google account"
                if self.page().refused == "accounts.google.com"
                else "Google Scholar could not load the page"))
        elif scholar_pages.page_key(url) == self.key:
            if scholar_pages.is_search_url(self.requested):
                ready = scholar_pages.has_search_content(html)
            else:
                ready = any(node.get_text(" ", strip=True) for node in
                            BeautifulSoup(html, "html.parser").select(
                                "#gs_opinion, .gs_opinion, #gs_howcited_ccl"))
            if ready:
                self._finish("page", html)
        else:
            self._finish("blocked", "Scholar redirected away from the requested page")
        if self.finished and not self.poll.isActive():
            self.poll.start()

    def _finish(self, status, value):
        if self.finished:
            self.deadline.stop()
            self.poll.stop()
            callback, self.finished = self.finished, None
            callback(status, value)

    def closeEvent(self, event):
        self._finish("blocked", "The Scholar verification window was closed")
        super().closeEvent(event)
