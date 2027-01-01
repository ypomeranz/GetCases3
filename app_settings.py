"""What the user has chosen, kept in the application's config file.

The CourtListener token, how Ctrl-C copies, the Spotlight hotkey, the margins
a PDF is saved with.  A setting never saved, or a file that cannot be read,
gives the default; a failure to save is not worth stopping anyone for.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import sys
from pathlib import Path


CONFIG_PATH = Path.home() / ".config" / "courtlistener" / "config.json"
# Where the GetCases answering the hotkey says how to reach it (see
# single_instance).
INSTANCE_PATH = CONFIG_PATH.with_name("instance.json")


def load_config() -> dict:
    """Return the saved app config, or an empty dict if it is missing/broken.

    A broken one is copied beside itself first: it holds the bookmarks and
    the token, and the next setting saved replaces it."""
    try:
        data = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except FileNotFoundError:
        return {}                   # nothing saved yet
    except ValueError as exc:
        kept = CONFIG_PATH.with_name("config.unreadable.json")
        print(f"[settings] {CONFIG_PATH} is broken ({exc}); it is kept as "
              f"{kept.name}")
        try:
            shutil.copy2(CONFIG_PATH, kept)
        except OSError as err:
            print(f"[settings] it could not be kept: {err}")
    except OSError as exc:
        print(f"[settings] {CONFIG_PATH} could not be read: {exc}")
    return {}


def save_config(data: dict) -> None:
    """Persist the app config.  Failures are non-fatal.

    It is written beside the file and put in its place whole.  A file caught
    half written — by a crash, or by another GetCases reading it — reads as
    no settings at all, and the next save would then lose the bookmarks and
    the token for good."""
    try:
        text = json.dumps(data, indent=2)
        path = CONFIG_PATH.resolve()        # one kept elsewhere by a link
        path.parent.mkdir(parents=True, exist_ok=True)
        draft = path.with_name(f"{path.name}.{os.getpid()}.tmp")
        try:
            draft.write_text(text, encoding="utf-8")
            if path.exists():
                shutil.copymode(path, draft)
            os.replace(draft, path)
        except OSError:
            # Held open by another program, or the folder takes no new file.
            path.write_text(text, encoding="utf-8")
            draft.unlink(missing_ok=True)
    except (OSError, TypeError, ValueError) as exc:
        print(f"[settings] could not be saved: {exc}")


def load_saved_token() -> str:
    """Return the token saved in the config file, or '' if none."""
    return load_config().get("api_token", "")


def save_token(token: str) -> None:
    """Persist *token* to the config file."""
    data = load_config()
    data["api_token"] = token
    save_config(data)


def setup_wanted(has_token: bool) -> bool:
    """Whether to show Set Up GetCases as the app starts: until it has been
    gone through or turned away.  Not to someone who was using GetCases
    before it had one: *has_token*, or told the prompt for a token that came
    before it to stay away."""
    config = load_config()
    return not (config.get("setup_done") or has_token
                or config.get("suppress_token_prompt"))


def save_setup_done() -> None:
    data = load_config()
    data["setup_done"] = True
    save_config(data)


# How Ctrl-C copies from an opinion reader.  The reader offers all three from
# its "Copy" menu and remembers the last one across sessions.
#
#   plain  the selection alone
#   cite   the selection with the Bluebook citation under it (the long-standing
#          default, and what the old "Copy with citation" checkbox did)
#   quote  the selection wrapped in double quotes with the citation one space
#          after the closing quote — a quotation ready to drop into a brief
COPY_MODES = ("plain", "cite", "quote", "parenthetical")
COPY_MODE_LABELS = (
    ("plain", "Copy without citation"),
    ("cite", "Copy with citation"),
    ("quote", "Copy as quote"),
    ("parenthetical", "Copy as parenthetical"),
)
DEFAULT_COPY_MODE = "cite"


def load_copy_mode() -> str:
    """The copy style last chosen, defaulting to the historical behaviour."""
    mode = load_config().get("copy_mode")
    return mode if mode in COPY_MODES else DEFAULT_COPY_MODE


def save_copy_mode(mode: str) -> None:
    if mode not in COPY_MODES:
        return
    data = load_config()
    data["copy_mode"] = mode
    save_config(data)


def load_copy_preview() -> bool:
    """Whether a copy briefly shows what it put on the clipboard.  On by
    default: the preview is how a reader checks the Bluebooking before
    pasting, which is no use to them if they have to find it first."""
    return bool(load_config().get("copy_preview", True))


def save_copy_preview(show: bool) -> None:
    data = load_config()
    data["copy_preview"] = bool(show)
    save_config(data)


def cites_by_state_numbers() -> bool:
    """Whether a state's case is cited the way its own courts want, by the
    number they gave it: "2016 UT 20, 372 P.3d 629".  Off by default: federal
    courts mostly cite the regional reporter, "372 P.3d 629 (Utah 2016)"."""
    return bool(load_config().get("state_numbers", False))


def cite_by_state_numbers(on: bool) -> None:
    data = load_config()
    data["state_numbers"] = bool(on)
    save_config(data)


def next_copy_mode(mode: str) -> str:
    """The mode reached by one press of the reader's ``x`` shortcut."""
    try:
        index = COPY_MODES.index(mode)
    except ValueError:
        index = COPY_MODES.index(DEFAULT_COPY_MODE)
    return COPY_MODES[(index + 1) % len(COPY_MODES)]


def default_spotlight_hotkey() -> str:
    return "<ctrl>+<space>" if sys.platform == "darwin" else "<ctrl>+<space>"


def load_saved_spotlight_hotkey() -> str:
    key = load_config().get("spotlight_hotkey")
    return key if isinstance(key, str) and key.strip() else default_spotlight_hotkey()


def save_spotlight_hotkey(hotkey: str) -> None:
    data = load_config()
    data["spotlight_hotkey"] = hotkey
    save_config(data)


def display_hotkey(hotkey: str) -> str:
    names = {
        "ctrl": "Ctrl", "cmd": "Cmd", "alt": "Alt", "shift": "Shift",
        "space": "Space", "enter": "Enter", "esc": "Esc", "tab": "Tab",
        "backspace": "Backspace", "delete": "Delete", "up": "Up",
        "down": "Down", "left": "Left", "right": "Right",
        "home": "Home", "end": "End", "page_up": "Page Up",
        "page_down": "Page Down",
    }
    parts: list[str] = []
    for raw in re.findall(r"<[^>]+>|[^+]+", hotkey or ""):
        token = raw.strip().strip("<>").lower()
        if not token:
            continue
        if re.fullmatch(r"f\d{1,2}", token):
            parts.append(token.upper())
        elif len(token) == 1:
            parts.append(token.upper())
        else:
            parts.append(names.get(token, token.replace("_", " ").title()))
    return "+".join(parts) or display_hotkey(default_spotlight_hotkey())


def load_routes(source: str, routes) -> tuple[list, set]:
    """The order in which the browsers a *source* is fetched through
    ("scholar", "engrep") are tried, of the *routes* there are, and those
    turned off.  One the saved order does not name goes last."""
    config = load_config()
    saved = config.get(f"{source}_route_order")
    order = [r for r in (saved if isinstance(saved, list) else ())
             if r in routes]
    order += [r for r in routes if r not in order]
    off = config.get(f"{source}_routes_off")
    if isinstance(off, list):
        return order, {r for r in off if r in routes}
    # The one setting these replaced: the built-in browser on or off.
    replaced = (source == "scholar"
                and config.get("scholar_background_browser") is False)
    return order, {"builtin"} if replaced else set()


def save_routes(source: str, order, off) -> None:
    config = load_config()
    config[f"{source}_route_order"] = list(order)
    config[f"{source}_routes_off"] = list(off)
    if source == "scholar":
        config.pop("scholar_background_browser", None)
    save_config(config)


#: The margins a page is saved and printed with, as multiples of the one the
#: viewer draws around it on screen: ``(sides, top and foot)``.  Saved as
#: the viewer showed it, the type came out close to the paper's edges; the
#: sides are twice as wide unless the reader chooses otherwise (Settings ▸
#: Print & Download Margins…).
OUTPUT_MARGINS_DEFAULT = (2.0, 1.0)
#: The multiples offered for each.
OUTPUT_MARGIN_CHOICES = (0.5, 1.0, 1.5, 2.0, 2.5, 3.0, 4.0)


def output_margins() -> tuple:
    """The margins the reader chose for saving and printing — ``(sides, top
    and foot)``, multiples of the viewer's own (see
    :data:`OUTPUT_MARGINS_DEFAULT`)."""
    chosen = load_config().get("output_margins")
    try:
        sides, ends = float(chosen["sides"]), float(chosen["ends"])
    except (KeyError, TypeError, ValueError):
        return OUTPUT_MARGINS_DEFAULT
    return (min(max(sides, 0.0), 6.0), min(max(ends, 0.0), 6.0))


def save_output_margins(sides: float, ends: float) -> None:
    config = load_config()
    config["output_margins"] = {"sides": sides, "ends": ends}
    save_config(config)
