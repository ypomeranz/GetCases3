"""Opening things outside the app: a citation in the user's web browser, a
saved file in whatever program handles it."""

from __future__ import annotations

import os
import subprocess
import sys
import threading
import tkinter as tk
import webbrowser

import browser_links
import leghist_fetch
import old_books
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


def open_book(parent: tk.Misc, spec: str,
              status=lambda _s: None, *, app=None) -> None:
    """Open a citation to an old treatise or trial (a ``("book", spec)``
    action) at the cited page of the Internet Archive's scan, or Google's, in
    the web browser: the book is there to be read around in, which a page or
    two fetched into a viewer here would not be.  Kept in History, one entry a
    trial or a page of a treatise."""
    label = old_books.spec_label(spec) or "the book"
    webbrowser.open(old_books.page_url(spec))
    try:
        status(f"Opened {label} at {old_books.held_by(spec)}, in your web "
               "browser.")
    except tk.TclError:
        pass
    if hasattr(app, "history"):
        app.history.record(f"book:{old_books.base_spec(spec)}", label,
                           {"type": "book", "spec": spec})


def open_citation_in_browser(action: tuple[str, str], text: str = "") -> None:
    """Open a brief citation in the user's web browser — a guaranteed-reliable
    fallback (right-click) that never touches the in-app window machinery.
    Which page opens is :func:`browser_links.browser_url`'s choice, shared
    with the browser extension: a Supreme Court case to its official scan,
    other cases to Google Scholar's case-law search, statutes and rules to
    their official pages, link-out actions to their URL."""
    if action[0] == "leghist":
        # GovInfo's link to a report it has in parts, or not at all, is an
        # error page: which of its pages to open has to be asked.
        threading.Thread(target=lambda: _open_in_browser(
            leghist_fetch.web_url(action[1])), daemon=True).start()
        return
    _open_in_browser(browser_links.browser_url(action, text))


def _open_in_browser(url: str) -> None:
    if not url:
        return
    try:
        webbrowser.open(url)
    except Exception as exc:
        print(f"[browser] opening {url}: {exc}")
