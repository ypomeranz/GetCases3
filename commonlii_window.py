"""GetCases' own browser for CommonLII's English Reports scans.

CommonLII sits behind a CloudFlare check that admits people, not scripts.
This is a real browser (Qt WebEngine, the engine of the built-in Google
Scholar browser, :mod:`scholar_window`) in a window of the app's own, with
its own profile.  It opens the case's page as a link would.  When CloudFlare
puts its check up, the window comes forward for the reader to pass it there;
nothing here answers the check.  Past it, the browser follows the page's
link to the scan, as a click there does, and hands the downloaded PDF to the
app.  The scan is fetched by the browser that passed the check, so its
cookies never leave it; the clearance it keeps in its profile spares the
reader the check on the cases that follow, until CloudFlare asks again.

Qt runs in a child process, as for the Scholar browser, so the window stays
answerable while the Tk application is busy.  The process goes once it has
been idle a while, and starts again for the next scan.
"""

from __future__ import annotations

import atexit
import multiprocessing
import sys
import threading
import time
from importlib.util import find_spec
from pathlib import Path

#: Where the browser keeps its profile: cookies (CloudFlare's clearance among
#: them), cache, and the scans while they download.
PROFILE_DIR = Path.home() / ".cache" / "getcases-commonlii"

#: Seconds for the browser to start.
_START_TIMEOUT = 45
#: Seconds the case's page and the start of the scan's download may take
#: with nothing put to the reader.
PAGE_TIMEOUT = 45
#: Seconds the reader has to pass the check once the window comes forward.
SOLVE_TIMEOUT = 300
#: Seconds a scan's download may take once it has started.
DOWNLOAD_TIMEOUT = 180
#: How long the browser waits past each of those before giving up on the
#: child itself: its own timers say first, and say why.
_GRACE = 15
#: Seconds the process is kept after a scan, for the next one.
IDLE_CLOSE = 600.0


def available() -> bool:
    """Whether the browser can run here: Qt WebEngine (PySide6) is
    installed."""
    try:
        return find_spec("PySide6.QtWebEngineWidgets") is not None
    except (ImportError, ValueError):
        return False


class Unavailable(Exception):
    """The browser could not start."""


class NoScan(Exception):
    """The browser did not bring the scan back: the check was closed or left
    unanswered, the page could not be reached, or nothing came in time."""


class Refused(NoScan):
    """CommonLII answered with an HTTP error that is not CloudFlare's check
    (``status``): the scan is not there, or the site blocks rather than
    checks."""

    def __init__(self, status: int):
        super().__init__(f"CommonLII answered HTTP {status}")
        self.status = status


#: What the reader is told at each stage, through the caller's *on_step*.
STEPS = {
    "start": "Opening the case on CommonLII in the GetCases browser…",
    "challenge": ("CommonLII's CloudFlare check wants you: pass it in the "
                  "GetCases browser window — the scan opens here then."),
    "passed": "CloudFlare check passed — fetching the scan…",
    "downloading": "Downloading the scan from CommonLII…",
}


def _tell(hook, key: str) -> None:
    if hook is not None:
        try:
            hook(STEPS[key])
        except Exception:
            pass


def _allow_foreground(pid: int) -> None:
    """Let the browser's process bring its window to the front.  Windows
    lets only the app the reader is using do that, and the reader is in
    this one, which asked for the scan."""
    if sys.platform != "win32":
        return
    try:
        import ctypes
        ctypes.windll.user32.AllowSetForegroundWindow(int(pid))
    except Exception:
        pass


class CommonLIIBrowser:
    """The parent's end: starts the browser's process when a scan is wanted,
    hands it one request at a time, and lets it go when idle."""

    def __init__(self, profile_dir=None):
        self.profile_dir = Path(profile_dir or PROFILE_DIR)
        self._lock = threading.Lock()        # the process and its pipe
        self._requests = threading.Lock()    # one scan at a time
        self._proc = None
        self._conn = None
        self._idle = None

    def _connect(self):
        with self._lock:
            if self._conn is not None:
                return self._conn
            ctx = multiprocessing.get_context("spawn")
            parent, child = ctx.Pipe()
            proc = ctx.Process(target=_serve, args=(child, self.profile_dir),
                               name="GetCases CommonLII", daemon=True)
            try:
                proc.start()
            except (OSError, RuntimeError) as exc:
                parent.close()
                raise Unavailable(str(exc)) from exc
            finally:
                child.close()
            self._proc, self._conn = proc, parent
            atexit.register(self.close)
        try:
            if not parent.poll(_START_TIMEOUT) or parent.recv() != "ready":
                raise Unavailable("The GetCases browser could not open its "
                                  "profile")
        except (EOFError, OSError, Unavailable) as exc:
            self.close()
            raise Unavailable(str(exc) or "The browser exited as it "
                              "started") from exc
        return parent

    def fetch(self, page_url: str, scan_url: str, *, solve: bool = True,
              show: bool = False, on_step=None, stopped=None) -> bytes:
        """The scan at *scan_url*, reached from the case's page *page_url*.

        *solve*: the window may come forward for CloudFlare's check; without
        it a check ends the fetch.  *show*: the window is in sight from the
        start (the reader asked for it).  *on_step* is told each stage in
        words for the reader; *stopped*, asked as the fetch goes on, says
        whether the reader has given the scan up, which closes the window.

        Raises :class:`Unavailable` (the browser could not start),
        :class:`Refused` (an HTTP error from the site, not a check) or
        :class:`NoScan`."""
        with self._requests:
            self._cancel_idle()
            try:
                return self._fetch(page_url, scan_url, solve, show,
                                   on_step, stopped)
            finally:
                self._arm_idle()

    def _fetch(self, page_url, scan_url, solve, show, on_step, stopped):
        conn = self._connect()
        _allow_foreground(self._proc.pid)
        _tell(on_step, "start")
        try:
            conn.send(("fetch", page_url, scan_url, bool(solve), bool(show)))
        except (OSError, EOFError) as exc:
            self.close()
            raise NoScan("The GetCases browser closed") from exc
        deadline = time.monotonic() + (SOLVE_TIMEOUT if show
                                       else PAGE_TIMEOUT) + _GRACE
        cancelled = False
        while True:
            if not cancelled and stopped is not None and stopped():
                cancelled = True
                try:
                    conn.send(("cancel",))
                except (OSError, EOFError):
                    pass
            if time.monotonic() > deadline:
                self.close()
                raise NoScan("The GetCases browser did not answer in time")
            try:
                if not conn.poll(0.25):
                    continue
                status, value = conn.recv()
            except (OSError, EOFError) as exc:
                self.close()
                raise NoScan("The GetCases browser closed") from exc
            if status == "scan":
                return value
            if status == "refused":
                raise Refused(int(value))
            if status in ("challenge", "passed", "downloading"):
                _tell(on_step, status)
                wait = {"challenge": SOLVE_TIMEOUT, "passed": PAGE_TIMEOUT,
                        "downloading": DOWNLOAD_TIMEOUT}[status]
                deadline = time.monotonic() + wait + _GRACE
                continue
            raise NoScan(str(value))

    def _cancel_idle(self) -> None:
        idle, self._idle = self._idle, None
        if idle is not None:
            idle.cancel()

    def _arm_idle(self) -> None:
        with self._lock:
            if self._conn is None:
                return
        idle = threading.Timer(IDLE_CLOSE, self._close_if_idle)
        idle.daemon = True
        self._idle = idle
        idle.start()

    def _close_if_idle(self) -> None:
        if self._requests.acquire(blocking=False):
            try:
                self.close()
            finally:
                self._requests.release()

    def close(self) -> None:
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


def _serve(conn, profile_dir) -> None:
    """The browser's process: one Qt application, one profile, one page at
    a time, as the parent asks."""
    from PySide6.QtCore import QCoreApplication, QEvent, QLockFile, QTimer
    from PySide6.QtWidgets import QApplication
    from PySide6.QtWebEngineCore import QWebEngineProfile, QWebEngineSettings
    from commonlii_window_view import ScanView

    app = QApplication(["GetCases"])
    app.setQuitOnLastWindowClosed(False)
    profile_dir = Path(profile_dir)
    profile_dir.mkdir(parents=True, exist_ok=True)
    profile_lock = QLockFile(str(profile_dir / "browser.lock"))
    profile_lock.setStaleLockTime(0)
    if not profile_lock.tryLock(0):
        conn.send("profile in use")
        conn.close()
        return
    downloads = profile_dir / "downloads"
    downloads.mkdir(exist_ok=True)
    for left in downloads.iterdir():       # from a run that ended mid-scan
        try:
            left.unlink()
        except OSError:
            pass
    profile = QWebEngineProfile("GetCasesCommonLII", app)
    profile.setPersistentStoragePath(str(profile_dir / "storage"))
    profile.setCachePath(str(profile_dir / "cache"))
    # A scan the page links to downloads, as the app wants it, rather than
    # opening in the browser's own PDF viewer.
    profile.settings().setAttribute(
        QWebEngineSettings.WebAttribute.PdfViewerEnabled, False)
    view = None

    def send(status, value):
        try:
            conn.send((status, value))
        except (EOFError, OSError):
            app.quit()

    def finished(status, value):
        nonlocal view
        done, view = view, None
        if done is not None:
            done.hide()
            done.deleteLater()
        send(status, value)

    def receive():
        nonlocal view
        try:
            if not conn.poll():
                return
            message = conn.recv()
        except (EOFError, OSError):
            app.quit()
            return
        if message[0] == "cancel":
            if view is not None:
                view.cancel()
            return
        if message[0] != "fetch":
            return
        _kind, page_url, scan_url, solve, show = message
        view = ScanView(profile, page_url, scan_url, solve=solve, show=show,
                        downloads=downloads, notify=send, finished=finished)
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
