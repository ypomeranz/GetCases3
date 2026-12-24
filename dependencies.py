"""The packages the app needs, offered at startup where any is missing.

``requests`` is required; the rest enable features, and declining just
disables them: ``beautifulsoup4`` (Google Scholar / opinion parsing),
``pynput`` (global hotkey), ``pypdfium2`` + ``Pillow`` (the in-app PDF
viewer), ``customtkinter`` (the modern spotlight and pop-up window styling;
without it those windows fall back to plain Tk), and ``curl_cffi`` +
``browser_cookie3`` (fetching the CommonLII English Reports scans in-app
through CloudFlare; without them E.R. cases open in the browser instead).

Imported before anything that needs them, so this module needs none.
"""

import importlib
import importlib.util
import subprocess
import sys
import tkinter as tk
from tkinter import messagebox

#: Module → what pip calls it.
PACKAGES = {
    "requests": "requests",
    "bs4": "beautifulsoup4",
    "pynput": "pynput",
    "pypdfium2": "pypdfium2",
    "PIL": "Pillow",
    "customtkinter": "customtkinter",
    "curl_cffi": "curl_cffi",
    "browser_cookie3": "browser_cookie3",
}
#: The built-in browser runs on either of these; the first is offered.
BROWSER = {"PySide6": "PySide6", "selenium": "selenium"}


def _has(module: str) -> bool:
    return importlib.util.find_spec(module) is not None


def missing() -> list:
    """The packages to install, as pip names them."""
    names = [name for module, name in PACKAGES.items() if not _has(module)]
    if not any(map(_has, BROWSER)):
        names.append(next(iter(BROWSER.values())))
    return names


def ensure() -> None:
    """Offer to install what is missing with pip.  Exits where the app cannot
    run at all: without ``requests``."""
    names = missing()
    if not names:
        return
    root = tk.Tk()
    root.withdraw()
    try:
        if messagebox.askyesno(
                "Missing Packages",
                "This application needs the following Python package(s), "
                "which are not installed:\n\n    " + ", ".join(names)
                + "\n\nInstall them now with pip?"):
            _install(names)
        if not _has("requests"):
            messagebox.showerror(
                "Missing Dependency",
                "The 'requests' package is required to run this "
                "application.\n\nInstall it with:\n    pip install requests")
            sys.exit(1)
    finally:
        root.destroy()


def _install(names: list) -> None:
    done = subprocess.run(
        [sys.executable, "-m", "pip", "install", *names],
        capture_output=True, text=True)
    if done.returncode != 0:
        messagebox.showerror(
            "Install Failed",
            "pip install failed:\n\n" + (done.stderr or done.stdout)[-800:])
        return
    importlib.invalidate_caches()
    messagebox.showinfo("Packages Installed",
                        "Installed: " + ", ".join(names))
