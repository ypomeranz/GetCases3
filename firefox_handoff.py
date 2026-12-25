"""A temporary, local-only page handoff for GetCases' dedicated Firefox.

Firefox's add-on development protocol installs the helper, then disconnects.
No WebDriver is attached to the CAPTCHA window. The helper reads its one tab,
returns the page and Google cookies over an authenticated loopback connection,
and closes that tab only after the app has accepted the results.
"""

from __future__ import annotations

import json
import os
import secrets
import socket
import subprocess
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from bs4 import BeautifulSoup

import scholar_pages


PREFERENCES = {
    "devtools.chrome.enabled": True,
    "devtools.debugger.remote-enabled": True,
    "devtools.debugger.prompt-connection": False,
    "devtools.debugger.force-local": True,
}
MAX_PAGE_BYTES = 16 * 1024 * 1024


def _packet(stream):
    size = bytearray()
    while True:
        char = stream.read(1)
        if char == b":":
            break
        if not char or not char.isdigit() or len(size) >= 9:
            raise OSError("Invalid Firefox debugging response")
        size.extend(char)
    length = int(size)
    if length > MAX_PAGE_BYTES:
        raise OSError("Firefox debugging response too large")
    payload = stream.read(length)
    if len(payload) != length:
        raise OSError("Firefox disconnected")
    return json.loads(payload)


def _request(sock, stream, actor, kind, **fields):
    payload = json.dumps({"to": actor, "type": kind, **fields}).encode()
    sock.sendall(str(len(payload)).encode() + b":" + payload)
    for _ in range(50):
        reply = _packet(stream)
        if reply.get("from") == actor:
            if reply.get("error"):
                raise OSError("Firefox refused the page handoff helper")
            return reply
    raise OSError("Firefox did not answer the page handoff request")


class _FocusHistory:
    """Remember foreground changes until the helper is ready to close."""

    def __init__(self, original):
        self.original = original
        self.other = set()

    def observe(self, hwnd):
        if hwnd and hwnd != self.original:
            self.other.add(hwnd)

    def should_restore(self, foreground, helper):
        return (bool(self.original and helper) and foreground == helper
                and helper != self.original and self.other <= {helper})


class _WindowsFocus:
    def __init__(self, prefix):
        self.prefix = prefix
        self.started = threading.Event()
        self.stop = threading.Event()
        self.restore = False
        self.thread = threading.Thread(target=self._run, name="firefox-focus", daemon=True)

    def start(self):
        self.thread.start()
        self.started.wait(1)

    def finish(self, restore=False):
        self.restore = restore
        self.stop.set()
        self.thread.join(1)

    def _run(self):
        import ctypes as ct
        from ctypes import wintypes as wt
        # Private function prototypes: the GUI also calls user32 from Tk.
        u = ct.WinDLL("user32")
        callback_type = ct.WINFUNCTYPE(None, wt.HANDLE, wt.DWORD, wt.HWND,
                                       wt.LONG, wt.LONG, wt.DWORD, wt.DWORD)
        u.SetWinEventHook.argtypes = [wt.DWORD, wt.DWORD, wt.HMODULE, callback_type,
                                      wt.DWORD, wt.DWORD, wt.DWORD]
        u.SetWinEventHook.restype = wt.HANDLE
        u.UnhookWinEvent.argtypes = [wt.HANDLE]
        u.GetForegroundWindow.restype = wt.HWND
        u.GetWindowThreadProcessId.argtypes = [wt.HWND, ct.POINTER(wt.DWORD)]
        u.GetWindowTextW.argtypes = [wt.HWND, wt.LPWSTR, ct.c_int]
        u.SetForegroundWindow.argtypes = [wt.HWND]
        u.SetWindowPos.argtypes = [wt.HWND, wt.HWND, ct.c_int, ct.c_int,
                                   ct.c_int, ct.c_int, wt.UINT]
        u.IsIconic.argtypes = u.IsWindowVisible.argtypes = [wt.HWND]
        history = _FocusHistory(u.GetForegroundWindow())
        owner = wt.DWORD()
        thread = u.GetWindowThreadProcessId(history.original, ct.byref(owner))
        callback = callback_type(lambda hook, event, hwnd, *args: history.observe(hwnd))
        # EVENT_SYSTEM_FOREGROUND, out-of-context. Handle events on this thread.
        hook = u.SetWinEventHook(3, 3, None, callback, 0, 0, 0)
        self.started.set()
        if not hook:
            return
        try:
            msg = wt.MSG()
            while True:
                while u.PeekMessageW(ct.byref(msg), None, 0, 0, 1):
                    u.DispatchMessageW(ct.byref(msg))
                if self.stop.is_set():
                    break
                self.stop.wait(0.04)
            if not self.restore:
                return
            fg = u.GetForegroundWindow()
            if not fg or fg == history.original:
                return
            title = ct.create_unicode_buffer(len(self.prefix) + 1)
            u.GetWindowTextW(fg, title, len(title))
            hwnd = history.original
            if not history.should_restore(fg, fg if title.value == self.prefix else None):
                return
            pid = wt.DWORD()
            if (u.GetWindowThreadProcessId(hwnd, ct.byref(pid)) != thread
                    or pid.value != owner.value or u.IsIconic(hwnd)
                    or not u.IsWindowVisible(hwnd) or u.GetForegroundWindow() != fg):
                return
            # Put the original directly behind Firefox first, so closing the
            # popup can reveal it even if Windows denies foreground activation.
            u.SetWindowPos(hwnd, fg, 0, 0, 0, 0, 0x13)  # NOSIZE | NOMOVE | NOACTIVATE
            if u.GetForegroundWindow() == fg:
                u.SetForegroundWindow(hwnd)
        finally:
            u.UnhookWinEvent(hook)


class FirefoxHandoff:
    def __init__(self, profile: Path, url: str, page_key, on_shown=None):
        self.url = url
        self.page_key = page_key
        self.on_shown = on_shown
        self.shown = False
        self.result = None
        #: Google refused the network, with no CAPTCHA for the reader.
        self.refused = False
        self.cookies = []
        self.ready = threading.Event()
        self.started = threading.Event()
        self.window_state = None
        self._lock = threading.Lock()
        self.focus_prefix = "GetCases " + secrets.token_hex(4) + " - " if os.name == "nt" else ""
        self._focus = None
        self._token = secrets.token_urlsafe(32)
        self._server = None
        self.addon = profile / "getcases-handoff"

    def start(self):
        owner = self

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                try:
                    size = int(self.headers.get("Content-Length", "0"))
                    if not 0 < size <= MAX_PAGE_BYTES:
                        self.send_error(413)
                        return
                    self.connection.settimeout(5)
                    payload = self.rfile.read(size)
                    if self.path != "/" + owner._token:
                        self.send_error(403)
                        return
                    data = json.loads(payload)
                    reply = owner.accept(data)
                except (ValueError, TypeError, OSError):
                    self.send_error(400)
                    return
                payload = json.dumps(reply).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(payload)))
                self.end_headers()
                self.wfile.write(payload)

            def log_message(self, *args):
                pass

        self._server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=self._server.serve_forever, daemon=True,
                         name="firefox-page-handoff").start()
        endpoint = f"http://127.0.0.1:{self._server.server_port}/{self._token}"
        self.addon.mkdir(parents=True, exist_ok=True)
        manifest = {
            "manifest_version": 2, "name": "GetCases Scholar Handoff",
            "version": "1.0", "background": {"scripts": ["config.js", "background.js"]},
            "browser_specific_settings": {"gecko": {"id": "scholar-handoff@getcases.local"}},
            "permissions": ["tabs", "cookies", "https://*.google.com/*", "http://127.0.0.1/*"],
        }
        (self.addon / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
        (self.addon / "config.js").write_text(
            "const HANDOFF = " + json.dumps({"endpoint": endpoint, "url": self.url,
                                            "focusPrefix": self.focus_prefix}) + ";",
            encoding="utf-8")
        (self.addon / "background.js").write_text(
            Path(__file__).with_name("firefox_handoff.js").read_text(encoding="utf-8"),
            encoding="utf-8")
        with socket.socket() as port:
            port.bind(("127.0.0.1", 0))
            return port.getsockname()[1]

    def before_launch(self):
        if self.focus_prefix:
            self._focus = _WindowsFocus(self.focus_prefix)
            self._focus.start()

    def install(self, port, process, timeout=20):
        deadline = time.monotonic() + timeout
        while process.poll() is None and time.monotonic() < deadline:
            try:
                sock = socket.create_connection(("127.0.0.1", port), timeout=1)
            except OSError:
                time.sleep(0.2)
                continue
            with sock:
                sock.settimeout(10)
                with sock.makefile("rb") as stream:
                    _packet(stream)  # root greeting
                    root = _request(sock, stream, "root", "getRoot")
                    _request(sock, stream, root["addonsActor"], "installTemporaryAddon",
                             addonPath=str(self.addon.resolve()), openDevTools=False)
            if not self.started.wait(10):
                raise OSError("Firefox installed the helper but it did not start")
            return
        raise OSError("Firefox page handoff did not start")

    def accept(self, data):
        if not isinstance(data, dict):
            raise ValueError("Invalid page")
        if data.get("event") == "started":
            self.window_state = data.get("state")
            self.started.set()
            return {"ok": True}
        url, html = data.get("url"), data.get("html")
        if not isinstance(url, str) or not isinstance(html, str):
            raise ValueError("Invalid page")
        with self._lock:
            if self.result is not None or self.refused:
                return {"close": True}
            same_page = self.page_key(url) == self.page_key(self.url)
            usable = (same_page and not scholar_pages.response_needs_browser(self.url, url, html)
                      and (scholar_pages.has_search_content(html)
                           if scholar_pages.is_search_url(self.url)
                           else any(node.get_text(" ", strip=True) for node in
                                    BeautifulSoup(html, "html.parser").select(
                                        "#gs_opinion, .gs_opinion, #gs_howcited_ccl"))))
            if usable:
                self.cookies = data.get("cookies") if isinstance(data.get("cookies"), list) else []
                self.result = (html, url)
                if self._focus:
                    self._focus.finish(restore=True)
                    self._focus = None
                self.ready.set()
                return {"close": True}
            if scholar_pages.is_refusal(url, html):
                self.refused = True
                if self._focus:
                    self._focus.finish(restore=True)
                    self._focus = None
                self.ready.set()
                return {"close": True}
            if not self.shown:
                self.shown = True
                if self.on_shown:
                    self.on_shown()
            return {"show": True}

    def close(self):
        if self._focus:
            self._focus.finish()
        if self._server is not None:
            self._server.shutdown()
            self._server.server_close()
            self._server = None

    def finish(self, process):
        """Release only our completed browser, after the caller saves cookies.

        Store Firefox can leave its launcher and background processes running
        after its last window closes. An unanswered window never takes this
        path. Do not leave the dedicated profile locked for the next lookup.
        """
        if self.result is None and not self.refused:
            return False
        try:
            process.wait(timeout=5)
            return True
        except subprocess.TimeoutExpired:
            pass
        return self._stop_process(process)

    def stop_startup(self, process):
        """Stop our windowless startup before opening the manual fallback."""
        if self.started.is_set() or self.shown or self.result is not None:
            return False
        return self._stop_process(process)

    @staticmethod
    def _stop_process(process):
        if process.poll() is not None:
            return True
        try:
            if os.name == "nt":
                subprocess.run(["taskkill", "/PID", str(process.pid), "/T", "/F"],
                               capture_output=True, timeout=10,
                               creationflags=subprocess.CREATE_NO_WINDOW)
            else:
                process.terminate()
            process.wait(timeout=5)
            return True
        except (OSError, subprocess.SubprocessError):
            return False
