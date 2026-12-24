"""When Python's cyclic garbage is collected: out of the reader's way.

Every collection stops the whole app until it is done, and a full one walks
every container object alive: the English Reports index alone is some 300,000
of them, so a full collection took 140 ms and more — a hitch, every five
seconds, in any opinion being scrolled.  So the timer here collects only the
young generations each second (what was made since the last: milliseconds'
work), the whole heap once a minute and only while the reader is still, and
nothing while they scroll or a window goes up.  The indexes loaded at start
live as long as the app; once they are in, everything then alive is frozen out
of later collections' walk (gc.freeze).
"""

from __future__ import annotations

import gc
import threading
import time
import tkinter as tk

import load_watch
from page_images import flush_tk_image_graveyard


# Every collection the cyclic garbage collector makes stops the whole app
# until it is done, and a full one walks every container object alive: the
# English Reports index alone is some 300,000 of them, so a full collection
# took 140 ms and more — a hitch, every five seconds, in any opinion being
# scrolled.  So the timer below collects only the young generations each
# second (what was made since the last: milliseconds' work), the whole
# heap once a minute and only while the reader is still, and nothing while
# they scroll or a window goes up.  The indexes loaded at start live
# as long as the app; once they are in, everything then alive is frozen out
# of later collections' walk (gc.freeze).
TICK_MS = 1000
RECHECK_MS = 100       # how soon a collection put off for the reader looks again
PUT_OFF_MAX_S = 5.0    # longest a young collection waits on the reader
FULL_EVERY_S = 60.0
FULL_QUIET_S = 1.0     # stillness a full collection waits for
FULL_PUT_OFF_MAX_S = 300.0


def start_gc_timer(root: tk.Misc,
                   warmers: "tuple[threading.Thread, ...]" = ()) -> None:
    """Collect cyclic garbage on *root*'s (the Tk) thread, out of the
    reader's way (see above).  *warmers* are the threads loading the
    long-lived indexes: once they are done — and while no window is open,
    whose objects die with it — the heap is frozen."""
    now = time.monotonic()
    state = {"due": now, "full": now + FULL_EVERY_S, "freeze": True}

    def tick() -> None:
        now = time.monotonic()
        # How long the reader has been still: below zero while a scroll's
        # hold or a window going up keeps the gate shut (see load_watch.ui_busy).
        quiet = now - load_watch.UI_FIRST["until"]
        freeze = (state["freeze"]
                  and not any(t.is_alive() for t in warmers)
                  and not any(isinstance(w, tk.Toplevel)
                              for w in root.winfo_children()))
        if (freeze or now >= state["full"]) and (
                quiet >= FULL_QUIET_S
                or now - state["full"] >= FULL_PUT_OFF_MAX_S):
            gc.collect()
            if freeze:
                gc.freeze()
                state["freeze"] = False
            state["full"] = time.monotonic() + FULL_EVERY_S
        elif quiet >= 0 or now - state["due"] >= PUT_OFF_MAX_S:
            gc.collect(1)
        else:
            root.after(RECHECK_MS, tick)
            return
        flush_tk_image_graveyard()
        state["due"] = time.monotonic() + TICK_MS / 1000
        root.after(TICK_MS, tick)

    root.after(TICK_MS, tick)
