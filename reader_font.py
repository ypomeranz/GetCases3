"""The size opinions and statutes are read at.

A reader's A+ or A− holds for every window opened after, in this run and the
next, on this computer.
"""

from __future__ import annotations

from app_settings import load_config, save_config

SMALLEST = 7
LARGEST = 24
USUAL = 11


def _allowed(size) -> int:
    try:
        size = int(size)
    except (TypeError, ValueError):
        size = USUAL
    return max(SMALLEST, min(LARGEST, size))


_size = _allowed(load_config().get("opinion_font_pt", USUAL))


def size() -> int:
    """The size, in points, that a window opens at."""
    return _size


def step(now: int, delta: int) -> int:
    """The size *delta* points from the one a window is at *now*, or the
    usual one for 0, which is what windows open at from here on."""
    global _size
    new = USUAL if delta == 0 else _allowed(now + delta)
    if new != now:
        _size = new
        config = load_config()
        if config.get("opinion_font_pt") != new:
            config["opinion_font_pt"] = new
            save_config(config)
    return new
