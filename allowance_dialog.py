"""Settings ▸ CourtListener Allowance…: how much of what CourtListener lets
the account ask has been used.

An account may ask so many times a minute, an hour and a day; once a limit is
reached nothing more is answered until it has room again.  Looking here counts
against none of them.
"""

from __future__ import annotations

import datetime as _dt
import threading
import tkinter as tk
from tkinter import ttk
from typing import NamedTuple, Optional

import settings_dialogs
from courtlistener import CourtListenerClient, CourtListenerError
from widgets import ui_button, ui_button_enable, ui_frame, ui_label

#: The limits the app comes up against, as the dialog names them.
_KINDS = {"user": "Requests", "citations": "Citation lookups"}
_WINDOWS = {60: "a minute", 3600: "an hour", 86400: "a day"}
#: How many of the last days are listed.
_DAYS = 7


class Limit(NamedTuple):
    """One limit of the account's, as a line and how full it is, of 1."""

    text: str
    full: float


def _clock(reset_at, now: _dt.datetime) -> str:
    """When a limit starts afresh, on the reader's own clock: "3:08 PM", or
    "" when CourtListener does not say."""
    try:
        at = _dt.datetime.fromisoformat(
            str(reset_at).replace("Z", "+00:00")).astimezone(now.tzinfo)
    except ValueError:
        return ""
    clock = f"{at.hour % 12 or 12}:{at:%M %p}"
    return clock if at.date() == now.date() else f"{at:%b} {at.day}, {clock}"


def limits(usage: dict, now: _dt.datetime) -> list[Limit]:
    """The account's limits, from the client's ``api_usage``, the fullest
    first, as CourtListener lists them."""
    found = []
    for row in usage.get("current_usage") or []:
        kind = _KINDS.get(row.get("scope"))
        if kind is None:
            continue
        used, most = int(row.get("used") or 0), int(row.get("limit") or 0)
        window = _WINDOWS.get(row.get("window_seconds"))
        text = (f"{kind}: {used:,} of {most:,} {window}" if window
                else f"{kind}: {used:,} used, limit {row.get('rate')}")
        full = min(1.0, used / most) if most else 0.0
        if row.get("blocked"):
            text, full = f"{kind}: not allowed for this account", 1.0
        elif used and _clock(row.get("reset_at"), now):
            text += f" — starts over at {_clock(row['reset_at'], now)}"
        found.append(Limit(text, full))
    return found


def days(usage: dict) -> list[tuple[str, int]]:
    """The requests of each of the last days, the latest first."""
    counted = []
    for day, count in (usage.get("historical_usage") or {}).items():
        try:
            counted.append((_dt.date.fromisoformat(day), int(count)))
        except (TypeError, ValueError):
            continue                # "total"
    return [(f"{day:%a}, {day:%b} {day.day}", count)
            for day, count in sorted(counted, reverse=True)[:_DAYS]]


def _asked(token: str) -> "tuple[Optional[dict], str]":
    """Worker thread: the account's usage, or None and what went wrong."""
    try:
        return CourtListenerClient(token, timeout=15).api_usage(), ""
    except CourtListenerError as exc:
        if exc.status_code in (401, 403):
            return None, "CourtListener rejected the API token."
        return None, str(exc)
    except Exception as exc:
        print(f"[courtlistener] the account's usage: {exc}")
        return None, "Couldn't reach CourtListener."


def show(app) -> None:
    token = app._token_var.get().strip()
    if not token:
        settings_dialogs.edit_token(app)
        return
    dialog, body = settings_dialogs.dialog_window(
        app, "CourtListener Allowance", "CourtListener Allowance",
        "How much of what your account may ask has been used, by GetCases\n"
        "and anything else with the same API token.")
    said = tk.StringVar(master=dialog)
    ui_label(body, textvariable=said, size=11, muted=True, anchor="w").pack(
        fill="x")
    lines = ui_frame(body)
    lines.pack(fill="x")

    def ask() -> None:
        said.set("Asking CourtListener…")
        ui_button_enable(again, False)
        threading.Thread(target=lambda: app.post_root(came, *_asked(token)),
                         daemon=True).start()

    def came(usage: Optional[dict], problem: str) -> None:
        try:
            said.set(problem)
            ui_button_enable(again, True)
            if usage is not None:
                for old in lines.winfo_children():
                    old.destroy()
                _fill(lines, usage)
                now = _dt.datetime.now()
                said.set(f"As of {now.hour % 12 or 12}:{now:%M %p}")
        except tk.TclError:
            pass                    # closed meanwhile

    row = settings_dialogs.button_row(dialog)
    ui_button(row, "Close", command=dialog.destroy, primary=True,
              width=88).pack(side="right")
    again = ui_button(row, "Refresh", command=ask, width=88)
    again.pack(side="right", padx=(0, 8))
    for key in ("<Return>", "<Escape>"):
        dialog.bind(key, lambda _e: dialog.destroy())
    dialog.after(50, dialog.focus_force)
    ask()


def _fill(parent, usage: dict) -> None:
    for limit in limits(usage, _dt.datetime.now().astimezone()):
        ui_label(parent, limit.text, size=12, anchor="w").pack(
            fill="x", pady=(8, 2))
        ttk.Progressbar(parent, maximum=1.0, value=limit.full,
                        length=420).pack(fill="x")
    counted = days(usage)
    if counted:
        ui_label(parent, "Requests each day", size=12, weight="bold",
                 anchor="w").pack(fill="x", pady=(14, 2))
    for day, count in counted:
        row = ui_frame(parent)
        row.pack(fill="x")
        ui_label(row, day, size=11, anchor="w").pack(side="left")
        ui_label(row, f"{count:,}", size=11, anchor="e").pack(side="right")
