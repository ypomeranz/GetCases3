"""The English Reports: finding a case by name, and opening its scan from
CommonLII, whose pages stand behind a CloudFlare check."""

from __future__ import annotations

import re
import threading
import time
import tkinter as tk
from tkinter import messagebox, ttk
from typing import Optional

import eng_rep
import eng_rep_pdf
import pdf_pane
import pdf_window
import widgets
from app_settings import load_config
from case_matching import (
    match_tier,
    name_match_score,
    NAME_PARTY_SPLIT_RE,
    name_tokens,
)
from load_watch import reporting_to
from widgets import (
    ensure_modern_ttk_styles,
    UI,
    ui_button,
    ui_frame,
    ui_label,
    ui_toplevel,
)


def eng_rep_route_settings() -> tuple[list, set]:
    """The reader's order of the browsers English Reports scans are fetched
    through (Settings ▸ English Reports Browsers…), and those turned off."""
    cfg = load_config()
    saved = cfg.get("engrep_route_order")
    order = [r for r in (saved if isinstance(saved, list) else ())
             if r in eng_rep_pdf.ROUTES]
    order += [r for r in eng_rep_pdf.ROUTES if r not in order]
    off = cfg.get("engrep_routes_off")
    off = ({r for r in off if r in eng_rep_pdf.ROUTES}
           if isinstance(off, list) else set())
    return order, off


def eng_rep_routes() -> tuple:
    """The browsers an English Reports scan is fetched through, in the
    reader's order: those turned on (see eng_rep_pdf.fetch_pdf)."""
    order, off = eng_rep_route_settings()
    return tuple(r for r in order if r not in off)


class CloudflarePdfWindow(pdf_window.PdfWindow):
    """A viewer for pages kept behind a CloudFlare check that admits people,
    not scripts — the English Reports on CommonLII.  The pages are fetched
    by the app's built-in browser, which puts the check to the reader in a
    window of its own, or with the clearance the reader obtained by passing
    the check in a browser: Firefox, whose cookies the app reads itself, or
    Chrome or Edge with the GetCases extension, which hands the browser's to
    the app (see eng_rep_pdf).  When none of them gets the pages, the window
    asks: open the page in one of them and pass the check there — the pages
    then load here by themselves — or open it in the browser instead.  A
    subclass names its site, says where its page is, says which browsers it
    fetches through, and words the panels."""

    #: The site, as the reader knows it: "CommonLII".
    _SITE_NAME = ""
    #: The built-in browser, as the panel's button names it.
    _BUILTIN_NAME = "GetCases Browser"

    def _routes(self) -> tuple:
        """The browsers the pages are fetched through, in the order they
        are offered (see eng_rep_pdf.ROUTES).  The built-in browser only
        where the subclass fetches through it (_fetch_in_builtin)."""
        return ("extension", "firefox")

    def _fetch_in_builtin(self) -> None:
        """Fetch the pages in the built-in browser, its window in sight
        from the start: the reader asked for it."""
        self._fetch()

    def _site_url(self) -> str:
        """The page to open outside the app — in a browser the app can get
        a clearance from, to pass the check, or in the browser instead."""
        return self._url

    def _clearance_mark(self) -> tuple:
        """What changes when the reader passes the site's check in Firefox,
        or in Chrome or Edge with the extension (see
        eng_rep_pdf.clearance_mark)."""
        return eng_rep_pdf.clearance_mark()

    def _handoff_text(self, browsers=("Firefox",)) -> str:
        """The CloudFlare panel's explanation; *browsers* are the ones it
        offers to open the page in, by name."""
        return ""

    def _handoff_waiting_text(self, browser: str = "Firefox") -> str:
        """The status once *browser* is open on the check."""
        return f"Pass the check in {browser} — the scan loads here then."

    def _link_out_text(self, has_ff: bool) -> str:
        """The explanation when the pages can't be fetched here at all."""
        return ""

    def _clear_body(self) -> None:
        for child in self._body.winfo_children():
            child.destroy()

    def _extension_listening(self) -> bool:
        """Whether the GetCases extension can hand a clearance to this app
        now: the app has the port it knocks on (browser_bridge)."""
        bridge = getattr(getattr(self, "_app", None), "_browser_bridge", None)
        return bool(getattr(bridge, "bound", False))

    def _extension_browsers(self) -> "list[eng_rep_pdf.ExtensionBrowser]":
        """The browsers with the GetCases extension that can hand this app a
        clearance — one profile of each, the one used last — or none while
        the app isn't listening for the extension."""
        if not self._extension_listening():
            return []
        out, seen = [], set()
        for browser in eng_rep_pdf.extension_browsers():
            if browser.name not in seen:
                seen.add(browser.name)
                out.append(browser)
        return out

    def _need_clearance(self, web_url: str, refused_ua: str = "",
                        refused_by: str = "") -> None:
        """Show the CloudFlare hand-off panel — open the page in the
        reader's browsers, in their order: the built-in one (where the
        subclass fetches through it), Chrome or Edge (where the GetCases
        extension is), Firefox; then Retry — and try again by itself the
        moment the app holds a new clearance.
        *refused_ua*, *refused_by*: see eng_rep_pdf.CloudflareChallenge."""
        self._reveal()
        self._clear_body()
        self._status_var.set(f"{self._SITE_NAME} needs a CloudFlare check.")
        frame = ttk.Frame(self._body)
        frame.pack(fill="both", expand=True, padx=24, pady=24)
        # The browsers the reader has turned on, in their order.
        routes = self._routes()
        builtin = "builtin" in routes and eng_rep_pdf.builtin_available()
        extension = (self._extension_browsers() if "extension" in routes
                     else [])
        has_ff = "firefox" in routes and eng_rep_pdf.firefox_available()
        names = []
        for route in routes:
            if route == "builtin" and builtin:
                names.append(self._BUILTIN_NAME)
            elif route == "extension":
                names += [b.name for b in extension]
            elif route == "firefox" and has_ff:
                names.append("Firefox")
        text = self._handoff_text(names)
        if refused_ua:
            # CloudFlare stops honouring a clearance long before its cookie
            # says it expires.
            by = refused_by or "Firefox"
            if by == "Firefox":
                text += ("\n\nFirefox holds a clearance from an earlier check, "
                         "but CloudFlare no longer accepts it from the app: "
                         "pass the check again in Firefox.")
            else:
                text += (f"\n\nCloudFlare no longer accepts the clearance "
                         f"{by} handed over from an earlier check: pass the "
                         f"check again in {by}"
                         + (", or in Firefox." if has_ff else "."))
        if ("extension" in routes and not extension
                and eng_rep_pdf.extension_browsers()):
            # The extension is there, but the app isn't listening for it.
            text += ("\n\nThe GetCases extension in your browser can pass the "
                     "check to the app too: turn on Settings ▸ Open Citations "
                     "Clicked in Chrome Here.")
        ttk.Label(
            frame, wraplength=560, justify="left", text=text,
        ).pack(anchor="w", pady=(0, 16))
        row = ttk.Frame(frame)
        row.pack(anchor="w")

        def opener(name: str, launch, waiting: str = ""):
            def go() -> None:
                if launch(web_url):
                    self._status_var.set(
                        waiting or self._handoff_waiting_text(name))
                else:
                    eng_rep_pdf.open_in_browser(web_url)
            return go

        def retry() -> None:
            self._clearance_watch = None
            self._clear_body()
            self._fetch()

        self._watch_for_clearance(retry)

        # In Chrome or Edge the page opens out of sight, and comes to the
        # front only if the check wants the reader (eng_rep_pdf's errands).
        bridge = getattr(getattr(self, "_app", None), "_browser_bridge", None)

        def errand_said(name: str):
            def said(state: str) -> None:           # off the Tk thread
                text = {
                    "shown": self._handoff_waiting_text(name),
                    "fallback": self._handoff_waiting_text(name),
                    "closed": f"The page in {name} was closed before the "
                              "check was passed.",
                }.get(state)
                if text:
                    self._post(self._status_var.set, text)
            return said

        def in_builtin() -> None:
            self._clearance_watch = None
            self._clear_body()
            self._status_var.set(
                f"Opening the page in the {self._BUILTIN_NAME} — pass the "
                "check there, and the scan loads here then.")
            self._fetch_in_builtin()

        for route in routes:
            if route == "builtin" and builtin:
                ttk.Button(row, text=f"Open in {self._BUILTIN_NAME}",
                           command=in_builtin,
                           ).pack(side="left", padx=(0, 8))
            elif route == "extension":
                for browser in extension:
                    ttk.Button(
                        row, text=f"Open in {browser.name}",
                        command=opener(
                            browser.name,
                            lambda url, b=browser:
                            eng_rep_pdf.open_in_extension_browser(
                                url, b, bridge, errand_said(b.name)),
                            f"Passing the check in {browser.name}, out of "
                            f"sight — the scan loads here then (if the check "
                            f"wants you, {browser.name} comes to the front)."),
                    ).pack(side="left", padx=(0, 8))
            elif route == "firefox" and has_ff:
                ttk.Button(row, text="Open in Firefox",
                           command=opener("Firefox", lambda url:
                                          eng_rep_pdf.open_in_firefox(url)),
                           ).pack(side="left", padx=(0, 8))
        ttk.Button(row, text="Retry", command=retry).pack(side="left",
                                                          padx=(0, 8))
        ttk.Button(row, text="Open in browser instead",
                   command=lambda: (eng_rep_pdf.open_in_browser(self._site_url()),
                                    self._win.destroy())).pack(side="left")

    #: How long the hand-off panel waits for a new clearance before leaving it
    #: to the Retry button, and how often it looks.
    _CLEARANCE_WAIT = 600.0
    _CLEARANCE_POLL = 3.0

    def _watch_for_clearance(self, retry) -> None:
        """Call *retry* once the app holds a clearance for the site it did
        not hold when the panel went up — the reader has passed the check,
        in Firefox or in a browser with the extension — for as long as the
        panel is showing (up to ten minutes).  Only the clearance the reader
        obtains is used; nothing here answers the check."""
        token = object()
        self._clearance_watch = token

        def watching() -> bool:
            return getattr(self, "_clearance_watch", None) is token

        def stop(event) -> None:
            if event.widget is self._win:
                self._clearance_watch = None

        try:
            self._win.bind("<Destroy>", stop, add="+")
        except tk.TclError:
            return

        def load() -> None:
            if watching():
                self._say("CloudFlare check passed — loading the scan…")
                retry()

        def run() -> None:
            try:
                mark = self._clearance_mark()
            except Exception as exc:
                print(f"[cloudflare] can't watch for a clearance: {exc}")
                return
            deadline = time.monotonic() + self._CLEARANCE_WAIT
            while watching() and time.monotonic() < deadline:
                time.sleep(self._CLEARANCE_POLL)
                try:
                    changed = self._clearance_mark() != mark
                except Exception:
                    return
                if changed:
                    self._post(load)
                    return

        threading.Thread(target=run, daemon=True).start()

    def _link_out(self) -> None:
        """In-app fetch isn't possible here (no browser to get a clearance
        from, or a dependency missing).  Offer the page on the site instead
        — in Firefox, when it's installed, or the browser."""
        self._reveal()
        self._clear_body()
        web_url = self._site_url()
        has_ff = eng_rep_pdf.firefox_available()
        frame = ttk.Frame(self._body)
        frame.pack(fill="both", expand=True, padx=24, pady=24)
        ttk.Label(frame, wraplength=560, justify="left",
                  text=self._link_out_text(has_ff)).pack(
            anchor="w", pady=(0, 16))
        row = ttk.Frame(frame)
        row.pack(anchor="w")
        if has_ff:
            ttk.Button(
                row, text="Open in Firefox",
                command=lambda: (eng_rep_pdf.open_in_firefox(web_url),
                                 self._status_var.set("Opened in Firefox.")),
            ).pack(side="left")
        ttk.Button(
            row, text="Open in browser",
            command=lambda: (eng_rep_pdf.open_in_browser(web_url),
                             self._status_var.set("Opened in your browser.")),
        ).pack(side="left", padx=8)
        self._status_var.set(
            f"In-app viewing unavailable — open on {self._SITE_NAME}.")


class EngRepPdfWindow(CloudflarePdfWindow):
    """The in-app viewer for an English Reports scan from CommonLII.  Reuses the
    Statutes-at-Large PDF pane (centered, zoomable, Download/Print) but fetches
    through :mod:`eng_rep_pdf` — disk cache first, then the browsers of
    Settings ▸ English Reports Browsers…, in the reader's order: the app's
    built-in browser, which fetches the scan itself and comes forward when
    CloudFlare's check wants the reader, and a ``curl_cffi`` fetch using a
    browser's CloudFlare clearance (what the GetCases extension hands over
    from Chrome or Edge, or Firefox's).  When none gets the scan it shows a
    hand-off panel that opens the case in one of those browsers and offers
    Retry."""

    _SITE_NAME = "CommonLII"

    def __init__(self, parent: tk.Misc, case: "eng_rep.ERCase",
                 status=lambda _s: None, *, app=None, pin: str = "",
                 nominate: bool = False) -> None:
        self._case = case
        # The page a pin cite named — of the reprint, or (*nominate*) of the
        # original report the reprint marks in its margins.
        self._pin = pin
        self._pin_nominate = nominate
        name = case.name if len(case.name) <= 60 else case.name[:57] + "…"
        super().__init__(parent, case.pdf_url, f"{name} — {case.er_cite}",
                         status, app=app, is_case=True)

    def _history_entry(self):  # overrides pdf_window.PdfWindow
        app, case = self._app, self._case
        if app is None:
            return None
        return (f"engrep:{case.year}:{case.num}",
                f"{case.name} — {case.er_cite}",
                lambda parent=None: EngRepPdfWindow(
                    app.root if parent is None else parent, case, app=app,
                ))

    def _bookmark_descriptor(self):  # overrides pdf_window.PdfWindow
        if self._app is None:
            return None
        c = self._case
        return {
            "key": f"engrep:{c.year}:{c.num}",
            "label": f"{c.name} — {c.er_cite}",
            "noun": "case",
            "payload": {
                "type": "engrep",
                "case": {
                    "vol": c.vol, "page": c.page, "letter": c.letter,
                    "year": c.year, "num": c.num, "name": c.name,
                },
            },
        }

    def _toggle_bookmark(self):  # overrides pdf_window.PdfWindow
        # The English Reports scan is kept by eng_rep_pdf's own on-disk cache,
        # so (unlike a generic case scan) there is no separate PDF copy to
        # save or delete here.
        app = self._app
        if app is None or not hasattr(app, "is_bookmarked"):
            return
        desc = self._bookmark_descriptor()
        if not desc:
            return
        if app.is_bookmarked(desc["key"]):
            app.remove_bookmark(desc["key"])
        else:
            app.add_bookmark(desc)

    def _routes(self) -> tuple:  # overrides CloudflarePdfWindow
        return eng_rep_routes()

    def _fetch_in_builtin(self) -> None:  # overrides CloudflarePdfWindow
        self._fetch(routes=("builtin",), show=True)

    def _fetch(self, routes=None, show: bool = False) -> None:  # overrides pdf_window.PdfWindow._fetch
        """Fetch the scan through *routes* (the reader's browsers, in their
        order, unless given); *show*: the built-in browser's window in sight
        from the start."""
        try:
            import pypdfium2  # noqa: F401
            from PIL import ImageTk  # noqa: F401
        except ImportError:
            self._reveal()
            if messagebox.askyesno(
                "PDF viewer not installed",
                "Viewing PDFs inside the app needs two Python packages:\n\n"
                "    pip install pypdfium2 Pillow\n\n"
                "Open this English Reports case on CommonLII instead?",
                parent=self._dialog_parent(),
            ):
                eng_rep_pdf.open_in_browser(self._case.web_url)
            self._win.destroy()
            return
        self._status_var.set("Loading the English Reports scan…")
        case = self._case
        if routes is None:
            routes = self._routes()

        def say(text: str) -> None:             # off the Tk thread
            self._post(self._status_var.set, text)

        def run() -> None:
            try:
                with reporting_to(self._watch):
                    data = eng_rep_pdf.fetch_pdf(case.year, case.num,
                                                 case.web_url, routes=routes,
                                                 show=show, say=say)
                    meta = pdf_pane.measure_pdf_pages(data)
                self._post(self._show, data, meta)
            except eng_rep_pdf.CloudflareChallenge as exc:
                self._post(self._need_clearance, exc.web_url, exc.refused_ua,
                           exc.refused_by)
            except eng_rep_pdf.FetchUnavailable:
                self._post(self._link_out)
            except eng_rep_pdf.OriginError as exc:
                self._post(self._error,
                           f"CommonLII returned an error (HTTP {exc.status}).")
            except Exception as exc:  # pragma: no cover - defensive
                self._post(self._error, str(exc))

        threading.Thread(target=run, daemon=True).start()

    def _show(self, data: bytes, meta=None) -> None:  # overrides pdf_window.PdfWindow._show
        super()._show(data, meta)
        # Not for pages the reader stopped waiting for: none went on screen.
        if self._pin and (self._float is not None or self._pane is not None):
            self._open_at_pin(data)

    def _open_at_pin(self, data: bytes) -> None:
        """Turn to the page the pin cite names: straight away for a page of
        the reprint, after reading the scan's margin marks for a page of the
        original report (see :func:`eng_rep_pdf.pin_page`)."""
        case, pin, nominate = self._case, self._pin, self._pin_nominate

        def run() -> None:
            page = eng_rep_pdf.pin_page(data, case.page, pin, nominate)
            self._post(self._turn_to_pin, page)

        threading.Thread(target=run, daemon=True).start()

    def _turn_to_pin(self, page: "Optional[int]") -> None:
        pin = self._pin
        if page is None:
            self._say(f"Page {pin} isn't marked in this scan — it opens at "
                      "the start of the case.")
            return
        target = self._float if self._float is not None else self._pane
        if target is None:
            return
        try:
            # After the pages are laid out: a pane scrolled before its first
            # layout has nowhere to go.
            self._win.after(150, lambda: target.scroll_to_page(page))
        except tk.TclError:
            return
        self._say(f"Opened at page {pin}.")

    def _site_url(self) -> str:  # overrides CloudflarePdfWindow
        # The *case page*, not the hotlink-blocked .pdf: the scan loads when
        # it is clicked from there.
        return self._case.web_url

    def _handoff_text(self, browsers=("Firefox",)) -> str:  # overrides CloudflarePdfWindow
        if browsers:
            first, *others = browsers
            how = f"click “Open in {first}”"
            if others:
                how += (" (or " + " or ".join(f"“Open in {b}”" for b in others)
                        + ")")
            how += " and pass the “Just a moment…” check there"
        else:
            how = ("pass the “Just a moment…” check in Firefox, or in Chrome "
                   "or Edge with the GetCases extension")
        return ("CommonLII is behind a CloudFlare check.\n\n"
                f"To view this scan in the app, {how} — the scan loads here "
                "as soon as you have (or click “Retry”).  Once cleared, this "
                "and other English Reports cases load straight in the app "
                "(and are cached so you won't be asked again).")

    def _link_out_text(self, has_ff: bool) -> str:  # overrides CloudflarePdfWindow
        msg = ("This English Reports scan can't be fetched inside the app "
               "here.\n\nOpen the case on CommonLII and click through to the "
               "scan there: the site only serves the PDF when you arrive from "
               "a link on its own pages, so opening the case page first gets "
               "you past that block.")
        if not eng_rep_pdf.deps_present():
            msg += ("\n\nFor in-app viewing (cached, no repeat checks), "
                    "run:\n\n    pip install curl_cffi")
        elif not has_ff:
            msg += ("\n\nFor in-app viewing (cached, no repeat checks), "
                    "install Firefox, or the GetCases extension in Chrome or "
                    "Edge.")
        if "builtin" not in self._routes():
            msg += ("\n\nOr turn the GetCases built-in browser on in "
                    "Settings ▸ English Reports Browsers….")
        elif not eng_rep_pdf.builtin_available():
            msg += ("\n\nOr install Qt WebEngine for the GetCases built-in "
                    "browser:\n\n    pip install PySide6")
        return msg

    def _error(self, msg: str) -> None:  # overrides pdf_window.PdfWindow._error
        """Origin error fallback — open the CommonLII *case page* (not the
        hotlink-blocked .pdf), so the scan loads when clicked from there."""
        self._end_watch()
        self._status_var.set(f"English Reports: {msg}")
        if messagebox.askyesno(
            "English Reports",
            f"{msg}\n\nOpen this case on CommonLII instead?",
            parent=self._win,
        ):
            eng_rep_pdf.open_in_browser(self._case.web_url)
        self._win.destroy()


def choose_eng_rep_case(parent: tk.Misc,
                        cases: "list[eng_rep.ERCase]") -> "eng_rep.ERCase | None":
    """Several cases share one E.R. page — let the user pick.  Returns the chosen
    case, or None if cancelled."""
    dlg = ui_toplevel(parent)
    ensure_modern_ttk_styles(dlg)
    dlg.title(f"{cases[0].er_cite} — {len(cases)} cases")
    dlg.geometry("640x380")
    # Only tie the dialog to the parent when the parent is actually on screen.
    # Invoked from the spotlight the main window is withdrawn, and making a modal
    # dialog transient to (or grabbing against) a hidden window leaves it
    # invisible / raises "grab failed: window not viewable".
    if parent.winfo_viewable():
        dlg.transient(parent)
    ui_label(dlg, f"{len(cases)} cases are reported at {cases[0].er_cite}. "
                   "Pick one:", size=13, weight="bold", anchor="w").pack(
        anchor="w", fill="x", padx=14, pady=(12, 0))
    box = ui_frame(dlg, card=True)
    box.pack(fill="both", expand=True, padx=12, pady=(8, 8))
    sb_style = "Modern.Vertical.TScrollbar" if widgets.CTK_AVAILABLE else "Vertical.TScrollbar"
    lb_kw = dict(activestyle="dotbox", borderwidth=0, highlightthickness=0)
    if widgets.CTK_AVAILABLE:
        lb_kw.update(bg=UI["window"], fg=UI["text"],
                     selectbackground=UI["selection"],
                     selectforeground=UI["text"], font=("TkDefaultFont", 11))
    lb = tk.Listbox(box, **lb_kw)
    sb = ttk.Scrollbar(box, orient="vertical", command=lb.yview, style=sb_style)
    lb.configure(yscrollcommand=sb.set)
    pad = 8 if widgets.CTK_AVAILABLE else 0
    sb.pack(side="right", fill="y", pady=pad, padx=(0, pad))
    lb.pack(side="left", fill="both", expand=True, padx=(pad, 0), pady=pad)
    for c in cases:
        tag = f"({c.letter}) " if c.letter else ""
        lb.insert("end", f"{tag}{c.name}  ·  {c.neutral}")
    lb.selection_set(0)
    chosen: dict[str, "eng_rep.ERCase | None"] = {"case": None}

    def ok() -> None:
        sel = lb.curselection()
        chosen["case"] = cases[sel[0]] if sel else None
        dlg.destroy()

    def cancel() -> None:
        chosen["case"] = None
        dlg.destroy()

    lb.bind("<Double-Button-1>", lambda _e: ok())
    btns = ui_frame(dlg)
    btns.pack(fill="x", padx=14, pady=(0, 12))
    ui_button(btns, "Open", command=ok, primary=True, width=92).pack(side="right")
    ui_button(btns, "Cancel", command=cancel, width=88).pack(side="right", padx=8)
    dlg.bind("<Return>", lambda _e: ok())
    dlg.bind("<Escape>", lambda _e: cancel())
    # Make sure the dialog is mapped and focused before grabbing — with the main
    # window hidden it must stand on its own — and never let a failed grab abort
    # the caller (it just means the dialog isn't modal).
    dlg.update_idletasks()
    dlg.deiconify()
    dlg.lift()
    dlg.focus_force()
    lb.focus_set()
    try:
        dlg.grab_set()
    except tk.TclError:
        pass
    parent.wait_window(dlg)
    return chosen["case"]


ER_CAPTION_VS_RE = re.compile(r"\s+(?:against|versus)\s+", re.IGNORECASE)


def er_caption_to_modern(name: str) -> str:
    """Fold an English Reports caption to the modern "A v B" shape the
    spotlight's name matcher splits on: "against"/"versus" become "v"
    ("John Entick, Clerk, versus Nathan Carrington…"), and failing those the
    semicolon dividing an Appellant; Respondent caption does ("George
    Booth,-Appellant; George, Earl of Warrington,-Respondent")."""
    s = ER_CAPTION_VS_RE.sub(" v ", name)
    if ";" in s and not NAME_PARTY_SPLIT_RE.search(s):
        s = s.replace(";", " v ", 1)
    return s


def eng_rep_name_search(query: str, cap: int = 250) -> "list[eng_rep.ERCase]":
    """English Reports cases matching a typed case name, best first — the
    many-results counterpart of ``eng_rep.search_by_name``'s single strict
    spotlight hit.

    Candidates (any indexed case sharing an identifying word with the query)
    are ranked the way the spotlight ranks CourtListener name results: each is
    tiered by :func:`match_tier` and only the best tier present survives (the
    case as captioned beats a swapped caption beats a one-party match — see
    :func:`filter_to_best_tier`), ordered within the tier by
    :func:`name_match_score`, then exact-word hits before prefix/fuzzy ones,
    then the shorter (more precise) name."""
    query = er_caption_to_modern(query)
    qtokens = name_tokens(query)
    if not qtokens:
        return []

    def shares_a_word(nset: frozenset) -> bool:
        # Cheap necessary condition before the real scoring: some query word
        # appears in the name — equal, or a ≥4-letter prefix either way as in
        # token_close (whose fuzzy tail is left to match_tier).
        return any(
            qt in nset or (len(qt) >= 4 and any(
                nt.startswith(qt) or (len(nt) >= 4 and qt.startswith(nt))
                for nt in nset))
            for qt in qtokens
        )

    scored: list[tuple[int, float, float, "eng_rep.ERCase"]] = []
    for _nn, nset, case in eng_rep.named_cases():
        if not shares_a_word(nset):
            continue
        name = er_caption_to_modern(case.name)
        tier = match_tier(query, name)
        if tier < 0:
            continue
        exact = sum(1 for qt in qtokens if qt in nset) / len(qtokens)
        scored.append((tier, name_match_score(query, name), exact, case))
    if not scored:
        return []
    best = max(t for t, _s, _e, _c in scored)
    kept = [(s, e, c) for t, s, e, c in scored if t == best]
    kept.sort(key=lambda t: (-t[0], -t[1], len(t[2].name), t[2].year, t[2].num))
    return [c for _s, _e, c in kept[:cap]]


def open_eng_rep(parent: tk.Misc, spec: str,
                 status=lambda _s: None, app=None) -> None:
    """Open an English Reports citation ("<vol>:<page>" spec, or a nominate
    one, either with the "@<pin>" a pin cite adds): resolve it to the
    CommonLII case(s), let the user pick when a page holds several, and show
    the scan in-app (cached, with the CloudFlare hand-off), open at the pin
    page — or, when in-app fetching isn't available and it isn't cached, open
    it in the browser.  ``app`` (when the caller has one) enables the History
    dropdown on the viewer."""
    base, pin = eng_rep.split_pin(spec)
    cases = eng_rep.resolve(base)
    if not cases:
        vp = eng_rep.parse_spec(base)
        if vp:
            status(f"{vp[0]} Eng. Rep. {vp[1]} isn't in the index — "
                   "searching CommonLII…")
            eng_rep_pdf.open_in_browser(eng_rep.search_url(*vp))
        else:
            status("Couldn't parse that English Reports citation.")
        return
    case = cases[0] if len(cases) == 1 else choose_eng_rep_case(parent, cases)
    if case is None:
        return
    open_eng_rep_case(parent, case, status, app=app, pin=pin,
                      nominate=base.startswith("n:"))


def open_eng_rep_case(parent: tk.Misc, case: "eng_rep.ERCase",
                      status=lambda _s: None, app=None, pin: str = "",
                      nominate: bool = False) -> None:
    """Show one already-resolved English Reports case in the in-app scan viewer.
    Used when the exact case is known (a name-search hit from the spotlight, or
    a citation link), so it skips the same-page chooser :func:`open_eng_rep`
    runs.  The viewer handles every outcome itself — disk cache, the in-app
    fetch, the CloudFlare/Firefox hand-off, and the browser fall-back — so the
    spotlight and a clicked link reach English Reports exactly the same way.
    ``pin`` is the page to open at, of the reprint or (``nominate``) of the
    original report."""
    status(f"Opening {case.name[:40]} ({case.er_cite})…")
    EngRepPdfWindow(parent, case, status, app=app, pin=pin, nominate=nominate)
