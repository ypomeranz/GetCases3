"""The Supreme Court's latest opinions, at the foot of every History menu.

Under a line come the opinions of the Court and then those relating to
orders, which are the two lists of the Recent SCOTUS side panel
(:mod:`scotus_recent`).  They are read off the Tk thread and a menu never
waits for them: it lists what was last read, and asks for it to be read again
when that has stood a while.
"""

from __future__ import annotations

import threading
import time
import tkinter as tk
from typing import Optional

from window_menus import MENU_WIDTH, menu_window

#: How long the lists stand before they are read again.  That is from
#: scotus_recent's own cache, which goes back to supremecourt.gov only every
#: few hours, so a menu opened days into a session lists the latest.
READ_AGAIN_S = 30 * 60
#: How long after finding nothing, as when offline, it is tried again.
RETRY_S = 5 * 60


def menu_rows(decisions, merits, orders, *, most_opinions: int = 10,
              most_orders: int = 5) -> tuple[list, list]:
    """What the menu lists of *decisions*, *merits* and *orders* (see
    scotus_recent.latest_opinions): ``(opinions, orders)``, newest first, each
    row the case's name, the date as printed ("June 30, 2026") and what
    CourtListenerGUI.open_supreme_court_pdf opens it by.  Only what the Court
    has put a PDF up for can be opened, so only that is listed."""
    import scotus_recent

    def row(name, date, url, *, docket="", decided="", citation="",
            writing="merits") -> dict:
        return {"name": name, "date": date, "url": url, "docket": docket,
                "decided": decided, "citation": citation, "writing": writing}

    # The homepage's decisions, then the Term's opinions of the Court that
    # fill the list out (all of it, when the homepage lists none).
    opinions = [row(d.name, d.date, d.opinion_url, docket=d.docket,
                    decided=scotus_recent.iso_date(d.date))
                for d in decisions if d.opinion_url]
    opinions += [row(m.name, scotus_recent.display_date(m.date),
                     m.opinion_url, docket=m.docket, decided=m.date,
                     citation=m.citation)
                 for m in merits if m.opinion_url]
    on_orders = [row(o.name, scotus_recent.display_date(o.date),
                     o.opinion_url, docket=o.docket, decided=o.date,
                     citation=o.citation, writing="order")
                 for o in orders if o.opinion_url]
    return opinions[:most_opinions], on_orders[:most_orders]


def row_label(name: str, date: str, width: int = MENU_WIDTH) -> str:
    """"Trump v. Slaughter — June 29, 2026": a row as the menu gives it, the
    name shortened, never the date, to keep it within *width*."""
    tail = f" — {date}" if date else ""
    room = max(12, width - len(tail))
    if len(name) > room:
        name = name[:room - 1].rstrip() + "…"
    return name + tail


class LatestOpinionsMenu:

    def __init__(self, app) -> None:
        self._app = app
        #: ``(opinions, orders)`` as last read; None before the first time.
        self.rows: Optional[tuple[list, list]] = None
        self._read_at: Optional[float] = None
        self._reading = False

    def refresh(self) -> None:
        """Read the lists again, unless that is under way or was lately."""
        if self._reading:
            return
        found_some = self.rows is not None and any(self.rows)
        if self._read_at is not None and (time.monotonic() - self._read_at
                                          < (READ_AGAIN_S if found_some
                                             else RETRY_S)):
            return
        self._reading = True

        def run() -> None:
            import scotus_recent
            try:
                found = menu_rows(*scotus_recent.latest_opinions())
            except Exception as exc:
                print(f"[history] recent Supreme Court opinions: {exc}")
                found = ([], [])
            self._app._post_root(self._came, found)

        threading.Thread(target=run, daemon=True).start()

    def _came(self, found: tuple[list, list]) -> None:
        """Keep what was found — unless that is nothing where the last read
        found something: a failed fetch is better answered by the list from an
        hour ago than by none."""
        self._reading = False
        self._read_at = time.monotonic()
        if any(found) or not any(self.rows or ()):
            self.rows = found

    def add_to(self, menu: tk.Menu) -> None:
        """Add the lists to a History menu.  An opinion opens beside the
        window the menu belongs to."""
        # Once the event loop is running: the read posts its answer back
        # through it, and the main window's menu is first filled before the
        # loop has started.
        try:
            self._app.root.after_idle(self.refresh)
        except tk.TclError:
            pass
        try:
            menu.add_separator()
            if self.rows is None:
                menu.add_command(label="Loading recent Supreme Court opinions…",
                                 state="disabled")
                return
            opinions, orders = self.rows
            if not (opinions or orders):
                menu.add_command(
                    label="No recent Supreme Court opinions could be loaded",
                    state="disabled")
                return
            for heading, rows in (("Recent Supreme Court opinions", opinions),
                                  ("Opinions relating to orders", orders)):
                if rows:
                    menu.add_command(label=heading, state="disabled")
                for row in rows:
                    menu.add_command(
                        label=row_label(row["name"], row["date"]),
                        command=lambda r=row: self._open(r, menu))
        except tk.TclError:
            pass

    def _open(self, row: dict, menu: tk.Misc) -> None:
        parent = menu_window(menu)
        try:
            if parent is None or not parent.winfo_exists():
                parent = self._app.root
        except tk.TclError:
            parent = self._app.root
        self._app.open_supreme_court_pdf(
            parent, row["url"], row["name"], citation=row["citation"],
            docket=row["docket"], decided=row["decided"],
            writing=row["writing"])
