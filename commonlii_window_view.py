"""The CommonLII page of GetCases' own browser (:mod:`commonlii_window`):
out of sight unless CloudFlare's check is up, when it comes forward for the
reader to pass it."""

import json
import time
import uuid
from pathlib import Path

from PySide6.QtCore import Qt, QTimer, QUrl
from PySide6.QtWebEngineCore import (QWebEngineDownloadRequest,
                                     QWebEngineLoadingInfo, QWebEnginePage)
from PySide6.QtWebEngineWidgets import QWebEngineView

from commonlii_window import DOWNLOAD_TIMEOUT, PAGE_TIMEOUT, SOLVE_TIMEOUT

#: Seconds CloudFlare's check may run out of sight before the window comes
#: forward.  A page out of sight does not pass it; one in sight sometimes
#: does by itself, and otherwise shows the reader what to do.
QUIET_WAIT = 2.0
#: How many times the window may come forward for one scan: CloudFlare
#: asking again and again, past a check the reader passed, is a refusal.
MAX_CHECKS = 3
#: Seconds a page may load before it is looked into for CloudFlare's check.
PEEK_AFTER = 1.0

_HOSTS = {"www.commonlii.org", "commonlii.org"}
#: Chromium's net::ERR_ABORTED.
_ERR_ABORTED = -3
#: What marks CloudFlare's check page where its header is missing (see
#: eng_rep_pdf._CHALLENGE_MARKERS).  Not ``/cdn-cgi/challenge-platform/``
#: alone: CloudFlare puts that into its block pages too.
_CHALLENGE_MARKS = ("_cf_chl_opt", "cf-browser-verification", "__cf_chl")
_LoadStatus = QWebEngineLoadingInfo.LoadStatus
_ErrorDomain = QWebEngineLoadingInfo.ErrorDomain


def _commonlii(url: QUrl) -> bool:
    return (url.scheme() == "https" and url.port(443) == 443
            and not url.userInfo() and url.host().lower() in _HOSTS)


def _same_path(a: QUrl, b: QUrl) -> bool:
    return a.host().lower() in _HOSTS and a.path() == b.path()


def _header(info, name: bytes) -> str:
    """A response header of the load *info* reports ("" when absent)."""
    try:
        headers = info.responseHeaders()
    except Exception:
        return ""
    for key, values in headers.items():
        try:
            if bytes(key.data()).lower() != name:
                continue
            first = values[0] if isinstance(values, (list, tuple)) else values
            return bytes(first.data()).decode("latin-1").strip()
        except Exception:
            continue
    return ""


class CommonLIIPage(QWebEnginePage):
    """Goes nowhere but CommonLII.  CloudFlare's check runs in frames of its
    own inside the page, which are let be."""

    refused = ""  # the host of the last page this one would not go to

    def acceptNavigationRequest(self, url, kind, is_main_frame):
        if not is_main_frame or _commonlii(url):
            return True
        self.refused = url.host()
        return False


class ScanView(QWebEngineView):
    """One scan: the case's page, the check if CloudFlare puts it up, then
    the scan link followed and the download handed back."""

    def __init__(self, profile, page_url, scan_url, *, solve, show,
                 downloads, notify, finished):
        super().__init__()
        self.setPage(CommonLIIPage(profile, self))
        self.profile = profile
        self.page_url = QUrl(page_url)
        self.scan_url = QUrl(scan_url)
        self.solve = solve
        self.show_first = show
        self.downloads = Path(downloads)
        self.notify = notify
        self.finished = finished
        self.load_state = None       # None while a page loads
        self.load_started = time.monotonic()
        self.peeking = False
        self.challenge_since = None  # when the check went up, monotonic
        self.checks = 0              # times the window came forward for it
        self.asked = False           # the scan link has been followed
        self.download = None
        self.resize(900, 720)
        self.setWindowTitle("GetCases — CommonLII: pass the check to open "
                            "the scan")
        self.page().loadingChanged.connect(self._loading)
        profile.downloadRequested.connect(self._download)
        self.deadline = QTimer(self, singleShot=True)
        self.deadline.timeout.connect(self._timed_out)
        self.poll = QTimer(self, interval=500)
        self.poll.timeout.connect(self._settle)

    # --- the stages -------------------------------------------------------

    def start(self):
        if self.show_first:
            self._bring_forward()
            self.deadline.start(1000 * SOLVE_TIMEOUT)
        else:
            self.deadline.start(1000 * PAGE_TIMEOUT)
        self.load(self.page_url)
        self.poll.start()

    def _loading(self, info):
        if not self.finished:
            return
        status = info.status()
        if status == _LoadStatus.LoadStartedStatus:
            self.load_state = None
            self.load_started = time.monotonic()
            return
        if info.isDownload():
            return                    # the scan link, become a download
        http = (info.errorCode()
                if info.errorDomain() == _ErrorDomain.HttpStatusCodeDomain
                else 0)
        self.load_state = {
            "ok": status == _LoadStatus.LoadSucceededStatus,
            "http": http,
            # A link that turns into a download ends its page's load so.
            "aborted": not http and info.errorCode() == _ERR_ABORTED,
            "error": info.errorString(),
            # What marks CloudFlare's check: its header, or failing that (a
            # 403 or 503 without it) the check's own script in the page,
            # looked for below.  Not the title, which is in the reader's
            # language.
            "challenge": (True if _header(info, b"cf-mitigated").lower()
                          == "challenge" else
                          None if http in (403, 503) else False),
            "url": info.url(),
        }
        self._settle()

    def _settle(self):
        """What the page in front of the browser means now."""
        state = self.load_state
        if not self.finished or self.download is not None:
            return
        if state is None:
            self._peek()
            return
        if state["challenge"] is None:
            state["challenge"] = "looking"
            self.page().toHtml(lambda html, s=state: self._looked(s, html))
            return
        if state["challenge"] == "looking":
            return
        if state["challenge"]:
            self._challenged()
            return
        if self.challenge_since is not None:
            # Past the check: the reader passed it (or it passed by itself).
            self.challenge_since = None
            if self.isVisible() and not self.show_first:
                self.hide()
            self.notify("passed", None)
            self.deadline.start(1000 * PAGE_TIMEOUT)
        if state["http"] >= 400:
            self._finish("refused", state["http"])
        elif state["aborted"] and self.asked:
            return                  # the scan link, on its way to a download
        elif not state["ok"]:
            self._finish("blocked", (
                f"CommonLII sent the browser to {self.page().refused}"
                if self.page().refused else
                f"CommonLII could not be reached: {state['error']}"))
        elif not self.asked:
            # The case's page, past the check: follow its link to the scan,
            # as a click there does (the site serves the scan only to one).
            self.asked = True
            self.page().runJavaScript("location.href = " + json.dumps(
                self.scan_url.toString(
                    QUrl.ComponentFormattingOption.FullyEncoded)) + ";")
        elif _same_path(state["url"], self.scan_url):
            self._finish("blocked", "CommonLII answered the scan link with "
                         "a page, not the scan")

    def _peek(self):
        """A page still loading may be CloudFlare's check, which can go on
        loading as long as it runs: look for its script in the page."""
        if self.peeking or time.monotonic() - self.load_started < PEEK_AFTER:
            return
        self.peeking = True
        started = self.load_started

        def looked(html):
            self.peeking = False
            if (self.finished and self.load_state is None
                    and self.load_started == started
                    and any(mark in (html or "") for mark in _CHALLENGE_MARKS)):
                self.load_state = {"ok": False, "http": 0, "aborted": False,
                                   "error": "", "challenge": True,
                                   "url": self.url()}
                self._settle()

        self.page().toHtml(looked)

    def _looked(self, state, html):
        """A 403 or 503 without CloudFlare's header: its check, if the
        check's script is in the page; else a refusal."""
        if state is self.load_state:
            state["challenge"] = any(mark in (html or "") for mark in
                                     _CHALLENGE_MARKS)
            self._settle()

    def _challenged(self):
        now = time.monotonic()
        if self.challenge_since is None:
            self.challenge_since = now
            if self.isVisible():
                self.checks += 1
                self._asked_the_reader()
            return
        if self.isVisible() or now - self.challenge_since < QUIET_WAIT:
            return
        if not self.solve:
            self._finish("blocked", "CommonLII's CloudFlare check wants "
                         "the reader")
        elif self.checks >= MAX_CHECKS:
            self._finish("blocked", "CloudFlare kept asking for its check")
        else:
            self.checks += 1
            self._bring_forward()
            self._asked_the_reader()

    def _asked_the_reader(self):
        self.deadline.start(1000 * SOLVE_TIMEOUT)
        self.notify("challenge", None)

    def _bring_forward(self):
        self.show()
        self.setWindowState((self.windowState() & ~Qt.WindowState.WindowMinimized)
                            | Qt.WindowState.WindowActive)
        self.raise_()
        self.activateWindow()

    def _download(self, request):
        if not self.finished or request.page() is not self.page():
            return
        if self.download is not None or not _same_path(request.url(),
                                                       self.scan_url):
            request.cancel()
            return
        self.download = request
        self.hide()
        request.setDownloadDirectory(str(self.downloads))
        request.setDownloadFileName(f"{uuid.uuid4().hex}.pdf")
        request.isFinishedChanged.connect(self._downloaded)
        request.accept()
        self.deadline.start(1000 * DOWNLOAD_TIMEOUT)
        self.notify("downloading", None)

    def _downloaded(self):
        request = self.download
        if not self.finished or request is None or not request.isFinished():
            return
        path = Path(request.downloadDirectory()) / request.downloadFileName()
        try:
            if (request.state()
                    != QWebEngineDownloadRequest.DownloadState.DownloadCompleted):
                self._finish("blocked", "The scan's download stopped: "
                             + request.interruptReasonString())
                return
            data = path.read_bytes()
        except OSError as exc:
            self._finish("blocked", f"The downloaded scan could not be read: {exc}")
            return
        finally:
            try:
                path.unlink()
            except OSError:
                pass
        if data[:4] != b"%PDF":
            self._finish("blocked", "CommonLII sent something other than "
                         "the scan")
        else:
            self._finish("scan", data)

    def _timed_out(self):
        if self.download is not None:
            self.download.cancel()
            self._finish("blocked", "The scan took too long to download")
        elif self.challenge_since is not None:
            self._finish("blocked", "CommonLII's check was not passed in time")
        else:
            self._finish("blocked", "CommonLII did not answer in time")

    # --- ending -----------------------------------------------------------

    def cancel(self):
        """The reader gave the scan up."""
        if self.download is not None:
            self.download.cancel()
        self._finish("blocked", "The reader stopped waiting for the scan")

    def _finish(self, status, value):
        if self.finished:
            self.deadline.stop()
            self.poll.stop()
            try:
                self.profile.downloadRequested.disconnect(self._download)
            except (RuntimeError, TypeError):
                pass
            callback, self.finished = self.finished, None
            callback(status, value)

    def closeEvent(self, event):
        self._finish("blocked", "The CommonLII window was closed before the "
                     "check was passed")
        super().closeEvent(event)
