"""The notice that Google is blocking this network from Google Scholar.

Google's own page saying so ("your computer or network may be sending
automated queries") is never put on screen: there is nothing on it to answer.
A card in the corner of the screen says it instead, once, when a case or a
search first goes without Google Scholar for it.  Once Google has refused
several lookups in a row, Scholar is left alone for an hour
(GoogleScholarFetcher.block); the card then says until when, and has the
button that ends the wait, for a reader who has changed networks.

Put away, it comes back from Settings ▸ Google Scholar Blocked… or the menu of
the scales in the taskbar.  It goes by itself once Scholar answers again.
"""

from __future__ import annotations

import math
import time
import tkinter as tk

import mac_panel
from widgets import ui_button, ui_frame, ui_label, ui_toplevel, work_area
from window_front import give_focus_back

_TEXT_WIDTH = 330
#: The space left between the card and the edges of the desktop.
_MARGIN = 16
#: How often the card looks at how things stand.
_LOOK_EVERY_MS = 1000
#: How long it stays up once there is nothing more to wait for.
_LAST_WORD_MS = 5000

HEADING = "Google Scholar is blocking this network"
ASKED_NEXT = "GetCases will ask Google Scholar again with your next search."


def message(block, now: float) -> str:
    """What the card says of *block* (:class:`google_scholar.NetworkBlock`)."""
    if not block.until:
        if block.waited:
            return ASKED_NEXT
        return ("Google is refusing requests from this network, so GetCases "
                "is using its other sources. If this keeps up, it will stop "
                "asking Google Scholar for an hour.")
    minutes = max(1, math.ceil((block.until - now) / 60))
    wait = f"{minutes} minute{'' if minutes == 1 else 's'}"
    return ("Google keeps refusing requests from this network, so GetCases is "
            f"using its other sources. It will ask Google Scholar again in "
            f"{wait}, at {block.clock}.\n\nIf you have changed networks, "
            "you can try again now.")


class ScholarNotice:
    """*app*'s card, up or not.  For the Tk thread."""

    def __init__(self, app) -> None:
        self._app = app
        self._card = None
        self._text = self._again = None
        self._said = None
        self._over = False          # the reader has ended the wait

    def show(self) -> None:
        """Put the card up, unless it is, or nothing is blocked."""
        if self._over:
            self.put_away()         # it was saying its last word
        if self._app.scholar.block() is None or self._card is not None:
            return
        card = self._card = ui_toplevel(self._app.root)
        self._said = None
        card.withdraw()
        # With no title bar, it takes nothing from the window being typed in.
        card.overrideredirect(True)
        try:
            card.attributes("-topmost", True)
        except tk.TclError:
            pass
        body = ui_frame(card, card=True)
        body.pack(fill="both", expand=True)
        ui_label(body, HEADING, size=14, weight="bold", anchor="w").pack(
            fill="x", padx=16, pady=(14, 4))
        self._text = ui_label(body, "", anchor="w")
        self._text.configure(wraplength=_TEXT_WIDTH)
        self._text.pack(fill="x", padx=16)
        buttons = ui_frame(body)
        buttons.pack(fill="x", padx=16, pady=(12, 14))
        ui_button(buttons, "Close", self.put_away, width=80).pack(side="right")
        self._again = ui_button(buttons, "Try Google Scholar Again",
                                self._try_again, primary=True)
        self._look()

    def put_away(self) -> None:
        card, self._card, self._over = self._card, None, False
        if card is None:
            return
        try:
            with mac_panel.closing():
                card.destroy()
        except tk.TclError:
            pass
        if not mac_panel.app_in_back():
            give_focus_back(self._app.root)

    def _look(self) -> None:
        """Say how things stand now, and look again in a while."""
        card, block = self._card, self._app.scholar.block()
        if card is None:
            return
        if block is None:           # Google Scholar has answered
            self.put_away()
            return
        try:
            self._say(message(block, time.time()), can_try=bool(block.until))
            card.after(_LOOK_EVERY_MS, self._look_at, card)
        except tk.TclError:
            self._card = None       # the app is closing

    def _look_at(self, card) -> None:
        if card is self._card and not self._over:
            self._look()

    def _say(self, text: str, can_try: bool) -> None:
        if (text, can_try) == self._said:
            return
        self._said = text, can_try
        card = self._card
        self._text.configure(text=text)
        if can_try:
            self._again.pack(side="left")
        else:
            self._again.pack_forget()
        # Its corner stays where it is, however long the text.
        card.update_idletasks()
        left, top, width, height = work_area(card)
        card.geometry(
            f"+{left + width - card.winfo_reqwidth() - _MARGIN}"
            f"+{top + height - card.winfo_reqheight() - _MARGIN}")
        if card.state() == "withdrawn":
            with mac_panel.showing():
                card.deiconify()

    def _try_again(self) -> None:
        """The reader ends the wait."""
        self._app.scholar.try_again()
        self._over = True
        self._say(ASKED_NEXT, can_try=False)
        card = self._card
        card.after(_LAST_WORD_MS, lambda: (
            self.put_away() if card is self._card else None))
