"""macOS: keeping background work going when no window is showing.

Opening a case from Spotlight closes it — often the app's only window on
screen — and fetches the opinion on a worker thread.  With the app active but
window-less, App Nap throttles the process, and Tcl can sit waiting for an
event without looking at its timers, so the case's window did not appear until
something else (Spotlight opened again) woke it.
"""

from __future__ import annotations

import tkinter as tk

#: NSActivityUserInitiatedAllowingIdleSystemSleep, where PyObjC is too old to
#: name it: the Mac may still go to sleep.
_USER_INITIATED = 0x00FFFFFF
#: The activity under way.  App Nap comes back when it is let go of.
_activity = None


def stay_awake(root: tk.Misc) -> None:
    """Opt out of App Nap for as long as the app runs, and wake Tcl every
    quarter of a second, so that what a worker hands over is taken up at once
    even with no events arriving."""
    global _activity
    try:
        # PyObjC is there wherever pynput's hotkey works.
        import Foundation
        _activity = (
            Foundation.NSProcessInfo.processInfo()
            .beginActivityWithOptions_reason_(
                getattr(Foundation,
                        "NSActivityUserInitiatedAllowingIdleSystemSleep",
                        _USER_INITIATED),
                "CourtListener spotlight hotkey stays responsive"))
    except Exception as exc:
        print(f"[macos] App Nap opt-out unavailable: {exc}")

    def tick() -> None:
        try:
            root.after(250, tick)
        except tk.TclError:
            pass                    # shutting down

    tick()
