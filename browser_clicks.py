"""Citations clicked in Chrome, opened here through the browser extension
(see ``browser_bridge`` and ``browser_extension/``).

A link comes as its action — the app's own (see ``browser_bridge.detect``), or
the same kind of action the extension builds when it reads a page without the
app — and opens as a link in a brief does.  Text alone (the reader's
right-click on a selection) opens as if typed into Spotlight.
"""

from __future__ import annotations

import queue
import threading
import time
import tkinter as tk
import webbrowser

import browser_links
import citation_opener
import eng_rep_pdf
import scholar_extension
from app_settings import load_config, save_config
from statute_sources import SOURCE_HOST, STATUTE_SOURCES
from window_front import bring_to_front

#: How long a click in Chrome may take to open its window and still have it
#: come to the front, in seconds: past the seven after which a slow document's
#: status window appears in its place.
RAISE_FOR_S = 30.0
#: The kinds of link that may be asked for — what
#: citation_opener.follow_citation opens.
KINDS = frozenset((
    "cite", "usc", "cfr", "rule", "const", "statestat", "browse",
    "statpdf", "frpdf", "leghist", "sec", "book", "engrep", "recap",
    "fedcas", "scotus"))
#: Those whose value is a web page's address.
WEB_PAGES = ("browse", "statpdf", "frpdf")


def turned_on() -> bool:
    """Settings ▸ Open Citations Clicked in Chrome Here, on unless turned
    off."""
    return load_config().get("browser_extension") is not False


class BrowserClicks:
    """What *app* does for the browser extension."""

    def __init__(self, app) -> None:
        self._app = app
        #: The port the extension knocks on, while it is open.
        self.bridge = None
        self._requests: "queue.SimpleQueue | None" = None
        #: Until when (time.monotonic()) the next window to open is brought
        #: to the front (see _window_opened).
        self._raise_until = 0.0

    def start(self) -> None:
        """Open the port, unless the reader has turned it off or a newer
        GetCases has it."""
        if (self.bridge is not None or self._app.hotkey.given_up
                or not turned_on()):
            return
        import browser_bridge
        try:
            port = int(load_config().get("browser_bridge_port")
                       or browser_bridge.DEFAULT_PORT)
        except (TypeError, ValueError):
            port = browser_bridge.DEFAULT_PORT
        if self._requests is None:
            self._requests = queue.SimpleQueue()
            self._app.root.bind_class("Toplevel", "<Map>",
                                      self._window_opened, add="+")
            self._look_again()
        # The extension also hands over what passing a check for people in
        # Chrome or Edge earns: CommonLII's CloudFlare clearance, for the
        # English Reports' scans (eng_rep_pdf), and Google's CAPTCHA
        # exemption, with the page it stood in front of, for Scholar
        # (scholar_extension).
        self.bridge = browser_bridge.BrowserBridge(
            self._requests.put, port=port, on_clearance=take_clearance,
            on_page=scholar_extension.deliver_page)
        scholar_extension.bridge = self.bridge
        scholar_extension.on_answered = self.raise_next_window
        self.bridge.start()

    def stop(self) -> None:
        """Give the port up.  Off the Tk thread: the server can take half a
        second to notice."""
        bridge = self._let_go()
        if bridge is not None:
            threading.Thread(target=bridge.close, daemon=True).start()

    def close(self) -> None:
        """The app is closing: give the port up now."""
        bridge = self._let_go()
        if bridge is not None:
            bridge.close()

    def _let_go(self):
        bridge, self.bridge = self.bridge, None
        if scholar_extension.bridge is bridge:
            scholar_extension.bridge = None
        return bridge

    def turn(self, on: bool) -> None:
        """Settings ▸ Open Citations Clicked in Chrome Here."""
        config = load_config()
        config["browser_extension"] = bool(on)
        save_config(config)
        if on:
            self.start()
        else:
            self.stop()

    # -- what was clicked -----------------------------------------------------

    def _look_again(self) -> None:
        try:
            self._app.root.after(100, self._take_requests)
        except tk.TclError:
            pass                    # shutting down

    def _take_requests(self) -> None:
        """The Tk thread's half of a click in Chrome: open what has come in
        since the last look.  (The bridge's threads only queue them — see
        SpotlightHotkey._heard for why nothing but the Tk thread touches
        Tk.)"""
        while True:
            try:
                request = self._requests.get_nowait()
            except queue.Empty:
                break
            try:
                self.open(request)
            except Exception as exc:
                print(f"[browser] opening a citation from Chrome failed: "
                      f"{exc}")
        self._look_again()

    def open(self, request: dict) -> None:
        """Open what was clicked.  Text alone opens a citation at once, and
        anything else, a case name say, as Spotlight's list of cases."""
        kind = request.get("kind") or ""
        value = request.get("value") or ""
        text = " ".join((request.get("text") or "").split())
        if kind and value:
            if kind not in KINDS or (
                    kind in WEB_PAGES
                    and not value.startswith(("https://", "http://"))):
                return
            self.raise_next_window()
            self._open_link((kind, value), text)
        elif text:
            self.raise_next_window()
            if not self._app.typed_lookup.open(text):
                self._app.spotlight.search(text)

    def _open_link(self, action: tuple, text: str) -> None:
        app = self._app
        if action[0] in STATUTE_SOURCES:
            # The main window is usually hidden, so a section that can't be
            # opened says so where the reader is looking; and one whose
            # source the app couldn't reach opens on the web.
            citation_opener.open_statute_action(
                app.root, action, app._status_var.set, app=app,
                on_missing=app.tell_not_found,
                on_unreachable=lambda message: self._open_on_web(
                    action, text, message))
        else:
            citation_opener.follow_citation(
                app, app.root, action, app._status_var.set, snippet=text)

    def _open_on_web(self, action: tuple, text: str, message: str) -> None:
        """Open *action*'s web page (see browser_links) after the app could
        not fetch it for itself, saying so.  *message* — the error itself —
        goes to the terminal: the reader needs only the gist."""
        print(f"[browser] {message}")
        url = browser_links.browser_url(action, text)
        if not url:
            self._app.tell_not_found(message)
            return
        try:
            webbrowser.open(url)
        except webbrowser.Error as exc:
            self._app.tell_not_found(f"{message}\n\n{exc}")
            return
        kind, value = action
        try:
            label = STATUTE_SOURCES[kind].spec_label(value)
        except (IndexError, KeyError, ValueError):
            label = text or value
        host = SOURCE_HOST.get(kind, "its source")
        self._app.tell_not_found(
            f"GetCases couldn't reach {host} for {label}, so it is open in "
            "your browser instead.")

    # -- in front of the browser ----------------------------------------------

    def raise_next_window(self) -> None:
        """The next window to open comes to the front.  (Called off the Tk
        thread too, when the reader has answered a CAPTCHA in their browser:
        it only sets a time.)"""
        self._raise_until = time.monotonic() + RAISE_FOR_S

    def _window_opened(self, event) -> None:
        """The app is in the background when a click in Chrome comes, and a
        window it opens then appears behind the browser (on Windows and macOS
        the system keeps it there) unless the app puts it in front."""
        win = event.widget
        if not self._raise_until or not isinstance(win, tk.Toplevel):
            return
        in_time = time.monotonic() <= self._raise_until
        self._raise_until = 0.0
        if not in_time or win is self._app.spotlight.popup:
            return                  # Spotlight takes the front by itself
        try:
            win.after(0, lambda: bring_to_front(win))
        except tk.TclError:
            pass                    # it has closed already


def take_clearance(data: dict):
    """What the extension hands over from a page that loaded past a check for
    people (the bridge's /clearance): Scholar's to scholar_extension, the rest
    (CommonLII's) to eng_rep_pdf."""
    if scholar_extension.handles(str(data.get("url") or "")):
        return scholar_extension.accept_clearance(data)
    return eng_rep_pdf.accept_browser_clearance(data)
