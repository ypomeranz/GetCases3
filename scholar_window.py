"""A GetCases-owned Scholar browser. Qt runs in a child process so its native
event loop can keep a CAPTCHA interactive while the Tk application is busy.
The only page data returned to the parent is the requested Scholar result.
"""

from __future__ import annotations

import atexit
import multiprocessing
import threading
from importlib.util import find_spec
from pathlib import Path

import scholar_pages
from scholar_browser import _SOLVE_TIMEOUT, _tell


def available() -> bool:
    try:
        return find_spec("PySide6.QtWebEngineWidgets") is not None
    except (ImportError, ValueError):
        return False


def _in_english(url):
    """*url* asking for Scholar's English interface. In another language (the
    one this profile's Scholar settings or location pick: German, here) Scholar
    ignores the case-law filter and lists books and articles instead."""
    key = scholar_pages.page_key(url)
    if not key or any(name == "hl" for name, _ in key[1]):
        return url
    return url + ("&" if "?" in url else "?") + "hl=en"


class Unavailable(Exception):
    """The browser could not start. Other configured routes may be used."""


class NoPage(Exception):
    """A lookup already started. Leave further requests to the caller's cooldown."""


class BackgroundBrowser:
    def __init__(self, profile_dir=None):
        self.profile_dir = Path(profile_dir or Path.home() / ".cache" / "getcases-scholar")
        self._lock = threading.Lock()
        self._proc = None
        self._conn = None

    def _connect(self):
        with self._lock:
            if self._conn is not None:
                return self._conn
            ctx = multiprocessing.get_context("spawn")
            parent, child = ctx.Pipe()
            proc = ctx.Process(target=_serve, args=(child, self.profile_dir),
                               name="GetCases Scholar", daemon=True)
            try:
                proc.start()
            except (OSError, RuntimeError) as exc:
                parent.close()
                raise Unavailable(str(exc)) from exc
            finally:
                child.close()
            self._proc, self._conn = proc, parent
            atexit.register(self.close)
        # Shutdown can cancel a slow startup. The fetcher's request lock
        # admits only one lookup to this connection at a time.
        try:
            if not parent.poll(45) or parent.recv() != "ready":
                raise Unavailable("The background browser could not open its profile")
        except (EOFError, OSError, Unavailable) as exc:
            self.close()
            raise Unavailable(str(exc) or "The browser exited during startup") from exc
        return parent

    def fetch(self, url, *, solve, on_step=None):
        """The page at *url* and its address.  Raises :class:`Unavailable`,
        :class:`NoPage`, or ``scholar_pages.Refused`` when Google blocks the
        network."""
        key = scholar_pages.page_key(url)
        if not key or key[0] not in ("/scholar", "/scholar_case"):
            raise NoPage("Unsupported Scholar URL")
        conn = self._connect()
        timeout = 55
        try:
            conn.send((_in_english(url), solve))
            while conn.poll(timeout):
                status, value = conn.recv()
                if status == "page":
                    return value, url
                if status == "refused":
                    raise scholar_pages.Refused(value)
                if status != "challenge":
                    raise NoPage(value)
                timeout = _SOLVE_TIMEOUT + 10
                _tell(on_step, "Complete the Google Scholar CAPTCHA in the GetCases window.")
        except (OSError, EOFError) as exc:
            self.close()
            raise NoPage("The background browser closed") from exc
        self.close()
        raise NoPage("The background browser timed out")

    def close(self):
        with self._lock:
            proc, conn = self._proc, self._conn
            self._proc = self._conn = None
            if proc is None:
                return
            atexit.unregister(self.close)
            conn.close()  # EOF also tells the child to exit if the app crashes
            proc.join(3)
            if proc.is_alive():
                proc.terminate()
                proc.join(3)


def _serve(conn, profile_dir):
    from PySide6.QtCore import QCoreApplication, QEvent, QLockFile, QTimer
    from PySide6.QtWidgets import QApplication
    from PySide6.QtWebEngineCore import QWebEngineProfile
    from scholar_window_view import LookupView

    app = QApplication(["GetCases"])
    app.setQuitOnLastWindowClosed(False)
    profile_dir.mkdir(parents=True, exist_ok=True)
    profile_lock = QLockFile(str(profile_dir / "browser.lock"))
    profile_lock.setStaleLockTime(0)
    if not profile_lock.tryLock(0):
        conn.send("profile in use")
        conn.close()
        return
    profile = QWebEngineProfile("GetCasesScholar", app)
    profile.setPersistentStoragePath(str(profile_dir / "storage"))
    profile.setCachePath(str(profile_dir / "cache"))
    view = None

    def send(status, value):
        try:
            conn.send((status, value))
        except (EOFError, OSError):
            app.quit()

    def finished(status, value):
        nonlocal view
        view.hide()
        view.deleteLater()
        view = None
        send(status, value)

    def receive():
        nonlocal view
        try:
            if not conn.poll():
                return
            url, solve = conn.recv()
        except (EOFError, OSError):
            app.quit()
            return
        # The fetcher serializes lookups. A new page shares the profile and
        # cookies, while callbacks from an old page cannot answer a new lookup.
        view = LookupView(profile, url, solve, send, finished)
        view.start()

    timer = QTimer()
    timer.timeout.connect(receive)
    timer.start(100)
    conn.send("ready")
    app.exec()
    if view is not None:
        view.finished = None
        view.deleteLater()
    # Destroy all pages before their disk-backed profile flushes on shutdown.
    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    profile.deleteLater()
    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    conn.close()
