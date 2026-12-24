"""Opening things outside the app: a citation in the user's web browser, a
saved file in whatever program handles it."""

from __future__ import annotations

import os
import subprocess
import sys
import tkinter as tk
import webbrowser

import browser_links
import sec_decisions


def open_file(path: str) -> None:
    """Open the file at *path* in the program that handles its kind."""
    if sys.platform == "win32":
        os.startfile(path)  # type: ignore[attr-defined]
    elif sys.platform == "darwin":
        subprocess.Popen(["open", path])
    else:
        subprocess.Popen(["xdg-open", path])


def open_to_edit(path: str) -> None:
    """Open the text file at *path* to be edited: in the program for its kind,
    or, where there is none, in the computer's own editor."""
    if sys.platform == "win32":
        try:
            os.startfile(path)  # type: ignore[attr-defined]
        except OSError:
            subprocess.Popen(["notepad.exe", path])
    elif sys.platform == "darwin":
        if subprocess.run(["open", path], capture_output=True).returncode:
            subprocess.Popen(["open", "-t", path])
    else:
        open_file(path)


def open_sec(parent: tk.Misc, spec: str,
             status=lambda _s: None, *, app=None) -> None:
    """Open a citation to the SEC's Decisions and Reports (a ``("sec",
    spec)`` action) at the cited page of HathiTrust's scan, in the web
    browser.  HathiTrust's terms allow reading its scans in a web browser
    and forbid automated downloading, and its page service turns programs
    away, so the pages can't be fetched into a viewer of the app's own;
    HathiTrust's viewer, in the browser, turns them.

    Kept in History like a document opened here, one entry a decision:
    reopening it goes back to the page last opened."""
    label = sec_decisions.spec_label(spec) or "the SEC decision"
    webbrowser.open(sec_decisions.page_url(spec))
    try:
        status(f"Opened {label} at HathiTrust, in your web browser.")
    except tk.TclError:
        pass
    if hasattr(app, "history"):
        app.history.record(f"sec:{sec_decisions.base_spec(spec)}", label,
                           {"type": "sec", "spec": spec})


def open_citation_in_browser(action: tuple[str, str], text: str = "") -> None:
    """Open a brief citation in the user's web browser — a guaranteed-reliable
    fallback (right-click) that never touches the in-app window machinery.
    Which page opens is :func:`browser_links.browser_url`'s choice, shared
    with the browser extension: a Supreme Court case to its official scan,
    other cases to Google Scholar's case-law search, statutes and rules to
    their official pages, link-out actions to their URL."""
    url = browser_links.browser_url(action, text)
    if not url:
        return
    try:
        webbrowser.open(url)
    except Exception as exc:
        print(f"[browser] opening {url}: {exc}")
