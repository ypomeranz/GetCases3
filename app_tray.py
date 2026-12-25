"""The scales in the Windows taskbar's notification area, and what clicking
them does (the icon itself is :mod:`tray_icon`'s).

A GetCases started without a terminal — a packaged .exe — can so run out of
sight and still be reached: a click opens Spotlight, a right-click offers the
main window and Quit.
"""

from __future__ import annotations

import queue
import sys
import time
import tkinter as tk

import setup_window
from window_front import bring_to_front


class AppTray:
    """*app*'s icon, once :meth:`start` has put it there."""

    def __init__(self, app) -> None:
        self._app = app
        self._icon = None
        #: What the icon's clicks and menu ask for, (request, when), for the
        #: Tk thread to take up.
        self._requests: queue.SimpleQueue = queue.SimpleQueue()

    @property
    def showing(self) -> bool:
        return self._icon is not None

    def start(self) -> None:
        """Put the icon there: on Windows, unless it is."""
        if sys.platform != "win32" or self.showing:
            return
        import tray_icon
        icon = tray_icon.TrayIcon(
            self._tip(), on_click=lambda: self._ask("toggle"),
            menu=self._menu)
        if not icon.start():
            icon.close()            # in case it comes up after all
            return
        self._icon = icon
        self._look_again()

    def close(self) -> None:
        """Take it away: left behind, it would stay in the taskbar until the
        pointer passed over it."""
        icon, self._icon = self._icon, None
        if icon is not None:
            icon.close()

    def shortcut_changed(self) -> None:
        """Spotlight answers other keys: the icon's tip names them."""
        if self._icon is not None:
            self._icon.set_tooltip(self._tip())

    def _shortcut(self) -> str:
        hotkey = self._app.hotkey
        return hotkey.label if hotkey.live else ""

    def _tip(self) -> str:
        keys = self._shortcut()
        how = f"click or press {keys}" if keys else "click"
        return f"GetCases \N{EM DASH} {how} to search"

    def _menu(self) -> list:
        """The icon's right-click menu.  Built on the icon's thread at each
        right-click, so it names the shortcut as it is now."""
        import tray_icon
        keys = self._shortcut()
        blocked = [tray_icon.MenuItem(
            "Google Scholar Blocked…", lambda: self._ask("scholar"))
        ] if self._app.scholar.block() is not None else []
        return [
            tray_icon.MenuItem(
                "Open Spotlight" + (f"\t{keys}" if keys else ""),
                lambda: self._ask("spotlight"), default=True),
            tray_icon.MenuItem("Open Main Window",
                               lambda: self._ask("window")),
            tray_icon.MenuItem("Set Up GetCases…",
                               lambda: self._ask("setup")),
            *blocked,
            tray_icon.SEPARATOR,
            tray_icon.MenuItem("Quit GetCases", lambda: self._ask("quit")),
        ]

    def ask_spotlight(self) -> bool:
        """Open Spotlight, asked on any thread.  Whether it can be."""
        if self.showing:
            self._ask("spotlight")
        return self.showing

    def _ask(self, request: str) -> None:
        """The icon's thread only queues what is asked for: see
        SpotlightHotkey._heard for why nothing but the Tk thread touches
        Tk."""
        self._requests.put((request, time.monotonic()))

    def _look_again(self) -> None:
        try:
            self._app.root.after(50, self._take_requests)
        except tk.TclError:
            pass                    # shutting down

    def _take_requests(self) -> None:
        """The Tk thread's half of a click on the icon or a choice from its
        menu."""
        while True:
            try:
                request, at = self._requests.get_nowait()
            except queue.Empty:
                break
            if request == "quit":
                self._app.root.destroy()
                return
            try:
                self._answer(request, at)
            except Exception as exc:
                print(f"[tray] {request} failed: {exc}")
        self._look_again()

    def _answer(self, request: str, at: float) -> None:
        """A click toggles Spotlight the way the hotkey does; the menu's Open
        Spotlight opens it, or brings forward the one already open."""
        spotlight = self._app.spotlight
        if request == "window":
            self._app.show_main_window()
        elif request == "setup":
            setup_window.show(self._app)
        elif request == "scholar":
            self._app.scholar_notice.show()
        elif request == "spotlight" and spotlight.popup is not None:
            bring_to_front(spotlight.popup)
        else:
            spotlight.toggle(pressed_at=at)
