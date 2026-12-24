"""The dialogs of the Settings menu.

Which browsers Google Scholar and the English Reports are fetched through, the
keys that bring Spotlight up, the margins of what is printed and saved, and
the CourtListener API token, which is also asked for the first time the app
runs.
"""

from __future__ import annotations

import threading
import tkinter as tk
import webbrowser
from tkinter import messagebox, ttk
from typing import Callable

import eng_rep_pdf
import spotlight_hotkey
import widgets
from app_settings import (
    OUTPUT_MARGIN_CHOICES,
    OUTPUT_MARGINS_DEFAULT,
    default_spotlight_hotkey,
    display_hotkey,
    load_routes,
    output_margins,
    save_output_margins,
    save_routes,
    save_token,
    save_token_prompt_suppressed,
    token_prompt_suppressed,
)
from courtlistener import CourtListenerClient, CourtListenerError
from eng_rep_window import eng_rep_routes
from widgets import (
    ensure_modern_ttk_styles,
    ui_button,
    ui_button_enable,
    ui_checkbox,
    ui_entry,
    ui_frame,
    ui_label,
    ui_toplevel,
    work_area,
)
from window_front import force_foreground

_TOKEN_SIGNUP_URL = "https://www.courtlistener.com/sign-in/"


def dialog_window(app, title: str, heading: str, blurb: str) -> tuple:
    """A dialog over the main window: ``(the window, the frame that is its
    body)``, with the heading and what is said under it."""
    dialog = ui_toplevel(app.root)
    dialog.title(title)
    dialog.resizable(False, False)
    dialog.transient(app.root)
    ensure_modern_ttk_styles(dialog)
    return dialog, _body(dialog, heading, blurb)


def _body(dialog, heading: str, blurb: str):
    body = ui_frame(dialog)
    body.pack(fill="both", expand=True, padx=16, pady=14)
    ui_label(body, heading, size=14, weight="bold", anchor="w").pack(fill="x")
    ui_label(body, blurb, size=11, muted=True, anchor="w").pack(
        fill="x", pady=(2, 10))
    return body


def button_row(dialog):
    row = ui_frame(dialog)
    row.pack(fill="x", padx=16, pady=(0, 14))
    return row


def _save_or_reset(dialog, save: Callable[[], None],
                   reset: Callable[[], None]) -> None:
    """Save, Cancel and Reset to Default, and the keys for the first two."""
    row = button_row(dialog)
    ui_button(row, "Save", command=save, primary=True, width=88).pack(
        side="right")
    ui_button(row, "Cancel", command=dialog.destroy, width=88).pack(
        side="right", padx=(0, 8))
    ui_button(row, "Reset to Default", command=reset, width=132).pack(
        side="left")
    dialog.bind("<Return>", lambda _e: save())
    dialog.bind("<Escape>", lambda _e: dialog.destroy())
    dialog.after(50, dialog.focus_force)


# -- the browsers a source is fetched through -------------------------------------


def choose_scholar_browsers(app) -> None:
    """Google Scholar Browsers…: the browsers its pages are fetched through,
    the order they are tried in, and which are used at all (see
    GoogleScholarFetcher._get_serialized)."""
    from google_scholar import SCHOLAR_ROUTE_NAMES, SCHOLAR_ROUTES

    def saved() -> None:
        routes = app.scholar.routes_changed()
        app._status_var.set("Google Scholar: " + ", then ".join(
            SCHOLAR_ROUTE_NAMES[route] for route in routes))

    _order_browsers(
        app, "scholar", SCHOLAR_ROUTES, SCHOLAR_ROUTE_NAMES,
        title="Google Scholar Browsers",
        heading="Browsers for Google Scholar",
        blurb="Tried from the top.  Each shows you Google's CAPTCHA when it "
              "asks for one;\nif a browser can't get the page, or the CAPTCHA "
              "is closed unanswered,\nthe next one is tried.",
        builtin=app.scholar.builtin_available, saved=saved)


def choose_eng_rep_browsers(app) -> None:
    """English Reports Browsers…: the browsers a scan is fetched through from
    CommonLII, the order they are tried in, and which are used at all (see
    eng_rep_pdf.fetch_pdf)."""
    names = eng_rep_pdf.ROUTE_NAMES
    _order_browsers(
        app, "engrep", eng_rep_pdf.ROUTES, names,
        title="English Reports Browsers",
        heading="Browsers for English Reports scans",
        blurb="Tried from the top for a scan not already saved.  The GetCases "
              "browser\nfetches it itself, and comes forward when CommonLII's "
              "check wants you;\nChrome, Edge and Firefox lend the check you "
              "passed in them.\nIf one can't get the scan, or its check is "
              "closed unanswered, the next is tried.",
        builtin=eng_rep_pdf.builtin_available(),
        saved=lambda: app._status_var.set("English Reports: " + ", then ".join(
            names[route] for route in eng_rep_routes())))


def _order_browsers(app, source: str, routes, names: dict, *, title: str,
                    heading: str, blurb: str, builtin: bool,
                    saved: Callable[[], None]) -> None:
    """Put the *routes* to *source* in order and turn each on or off.
    *builtin* is whether the app's own browser is installed; *saved* is
    called once the choice has been."""
    order, off = load_routes(source, routes)
    dialog, body = dialog_window(app, title, heading, blurb)
    on = {route: tk.BooleanVar(master=dialog, value=route not in off)
          for route in routes}
    rows = ui_frame(body)
    rows.pack(fill="x")

    def draw() -> None:
        for child in rows.winfo_children():
            child.destroy()
        for i, route in enumerate(order):
            row = ui_frame(rows)
            row.pack(fill="x", pady=(0, 6))
            absent = route == "builtin" and not builtin
            box = ui_checkbox(
                row, f"{i + 1}.  {names[route]}"
                + ("  (not installed)" if absent else ""), on[route])
            box.pack(side="left")
            if absent:
                box.configure(state="disabled")
            down = ui_button(row, "▼", width=34,
                             command=lambda i=i: move(i, 1))
            down.pack(side="right")
            up = ui_button(row, "▲", width=34,
                           command=lambda i=i: move(i, -1))
            up.pack(side="right", padx=(0, 4))
            ui_button_enable(up, i > 0)
            ui_button_enable(down, i < len(order) - 1)

    def move(i: int, step: int) -> None:
        j = i + step
        if 0 <= j < len(order):
            order[i], order[j] = order[j], order[i]
            draw()

    def save() -> None:
        if not any(var.get() for var in on.values()):
            messagebox.showwarning(
                title, "Leave at least one browser turned on.", parent=dialog)
            return
        save_routes(source, order, [r for r in routes if not on[r].get()])
        saved()
        dialog.destroy()

    def reset() -> None:
        order[:] = routes
        for var in on.values():
            var.set(True)
        draw()

    draw()
    _save_or_reset(dialog, save, reset)


# -- the margins of what is printed and saved ---------------------------------------


def margin_label(scale: float) -> str:
    """How a multiple of the margin reads: "2×", the one on screen marked."""
    return f"{scale:g}×" + (" (as on screen)" if scale == 1.0 else "")


def choose_margins(app) -> None:
    """Print & Download Margins…: how wide the margins of a cropped PDF are
    when it is saved or printed — the sides, and the top and foot — as
    multiples of the margin the viewer shows (see app_settings)."""
    dialog, body = dialog_window(
        app, "Print & Download Margins", "Margins of saved and printed pages",
        "For PDFs cropped to their text: opinions, the U.S. Reports, "
        "the Statutes at Large.\nEach is a multiple of the margin the "
        "viewer shows on screen.")
    by_label = {margin_label(scale): scale for scale in OUTPUT_MARGIN_CHOICES}
    now = output_margins()
    chosen = []
    for title, value in zip(("Side margins", "Top and bottom margins"), now):
        row = ui_frame(body)
        row.pack(fill="x", pady=(0, 8))
        ui_label(row, title, anchor="w").pack(side="left")
        var = tk.StringVar(master=dialog, value=margin_label(value))
        ttk.Combobox(
            row, textvariable=var, values=list(by_label), state="readonly",
            width=18, style=("Modern.TCombobox" if widgets.CTK_AVAILABLE
                             else "TCombobox")).pack(side="right")
        chosen.append(var)

    def save() -> None:
        sides, ends = (by_label.get(var.get(), value)
                       for var, value in zip(chosen, now))
        save_output_margins(sides, ends)
        app._status_var.set("Print and download margins: sides "
                            f"{sides:g}×, top and bottom {ends:g}×")
        dialog.destroy()

    def reset() -> None:
        for var, value in zip(chosen, OUTPUT_MARGINS_DEFAULT):
            var.set(margin_label(value))

    _save_or_reset(dialog, save, reset)


# -- the keys that bring Spotlight up ---------------------------------------------------


def choose_shortcut(app) -> None:
    """Spotlight Shortcut…: press the new keys."""
    hotkey = app.hotkey
    if not spotlight_hotkey.AVAILABLE:
        messagebox.showinfo("Spotlight Shortcut",
                            "Global shortcuts need the pynput package.",
                            parent=app.root)
        return
    hotkey.pause()      # so that the keys it has now can be pressed here
    dialog = ui_toplevel(app.root)
    dialog.title("Spotlight Shortcut")
    dialog.geometry("500x190" if widgets.CTK_AVAILABLE else "480x170")
    dialog.resizable(False, False)
    dialog.grab_set()
    dialog.transient(app.root)
    body = _body(dialog, "Press the new shortcut",
                 "Use a modifier combo such as Ctrl+Alt+K, or a function key.")
    ui_label(body, f"Current: {hotkey.label}", size=12, anchor="w").pack(
        fill="x", pady=(0, 6))
    later = hotkey.changes_after_relaunch
    said = tk.StringVar(master=dialog, value="Waiting for keys..." + (
        " On macOS, changes apply after relaunch." if later else ""))
    ui_label(body, size=11, muted=True, anchor="w", textvariable=said).pack(
        fill="x")

    def close() -> None:
        try:
            dialog.grab_release()
            dialog.destroy()
        except tk.TclError:
            pass
        if not hotkey.live:
            hotkey.listen()

    def on_key(event) -> str:
        modified = event.state & (0x0001 | 0x0004 | 0x0008 | 0x0010 | 0x0040)
        if event.keysym == "Escape" and not modified:
            close()
            return "break"
        keys = spotlight_hotkey.keys_pressed(event)
        if keys == "":
            said.set("Use Ctrl, Alt, Shift, Cmd, or a function key.")
        elif keys and hotkey.change(keys):
            app._status_var.set(f"Spotlight shortcut: {display_hotkey(keys)}"
                                + (" (after relaunch)" if later else ""))
            app.tray.shortcut_changed()
            close()
        elif keys:
            said.set("That shortcut could not be registered.")
        return "break"

    def reset() -> None:
        hotkey.change(default_spotlight_hotkey())
        app.tray.shortcut_changed()
        close()

    row = button_row(dialog)
    ui_button(row, "Reset to Default", width=132, command=reset).pack(
        side="left")
    ui_button(row, "Cancel", command=close, width=88).pack(side="right")
    dialog.bind("<KeyPress>", on_key, add="+")
    dialog.protocol("WM_DELETE_WINDOW", close)
    dialog.after(50, dialog.focus_force)


# -- the CourtListener API token ----------------------------------------------------------


def token_problem(token: str) -> str:
    """Try *token* on CourtListener and say what is wrong with it, if
    anything.  Called on a worker thread.  Asking what the account has used
    needs a token and counts against none of its limits."""
    try:
        CourtListenerClient(api_token=token, timeout=15).api_usage()
        return ""
    except CourtListenerError as exc:
        if exc.status_code in (401, 403):
            return "CourtListener rejected that token — check for a typo."
        return f"CourtListener returned HTTP {exc.status_code}."
    except Exception:
        return "Couldn't reach CourtListener to check the token."


def offer_token(app) -> None:
    """As the app starts with no token: ask for one.

    Without one every CourtListener search and text is out of reach, and as
    the app starts hidden there would be nothing on screen to say so before
    the first search.  Not once "Don't ask again" has been ticked."""
    if app._token_var.get().strip() or token_prompt_suppressed():
        return
    try:
        edit_token(app, first_run=True)
    except tk.TclError:
        pass


def edit_token(app, first_run: bool = False, wait: bool = False) -> None:
    """API Token….  *first_run* makes it a welcome: where to get a token, a
    "Don't ask again", and Skip in place of Cancel.  *wait* returns only once
    it closes, for a caller that goes on to use the token.

    What is typed is the dialog's own: the app's token changes only once
    another has been saved."""
    dialog = ui_toplevel(app.root)
    dialog.title("CourtListener API Token" if first_run else "Settings")
    if first_run:
        width, height = (540, 400) if widgets.CTK_AVAILABLE else (520, 350)
    else:
        width, height = (480, 240) if widgets.CTK_AVAILABLE else (460, 205)
    # Centred by hand: the first time the app runs the main window is usually
    # hidden, and there is nothing to centre it over.
    left, top, room, depth = work_area(dialog)
    dialog.geometry(f"{width}x{height}+{left + max(0, (room - width) // 2)}"
                    f"+{top + max(0, (depth - height) // 3)}")
    dialog.resizable(False, False)
    # A window whose master is hidden is hidden with it.
    if not app.root_hidden:
        dialog.transient(app.root)
    dialog.grab_set()

    typed = tk.StringVar(master=dialog, value=app._token_var.get())
    said = tk.StringVar(master=dialog, value="")
    never_again = tk.BooleanVar(master=dialog, value=False)
    shown = tk.BooleanVar(master=dialog, value=False)
    checking = False

    body = _body(
        dialog, "CourtListener API Token",
        "GetCases reads case law through CourtListener, which needs a\n"
        "free API token.  Create an account, copy the token from your\n"
        "profile's API page, and paste it below.\n\n"
        "Skipping is fine — Google Scholar, the U.S. Code, the CFR, the\n"
        "Constitution, and state statutes all work without a token."
        if first_run else
        "Used for CourtListener search and text retrieval.")
    entry = ui_entry(body, textvariable=typed, show="*")
    entry.pack(fill="x")
    row = ui_frame(body)
    row.pack(fill="x", pady=(8, 0))
    ui_checkbox(row, "Show token", shown, lambda: entry.configure(
        show="" if shown.get() else "*")).pack(side="left")
    ui_button(row, "Get a token…", width=120,
              command=lambda: webbrowser.open(_TOKEN_SIGNUP_URL)).pack(
        side="right")
    ui_label(body, textvariable=said, size=11, muted=True, anchor="w").pack(
        fill="x", pady=(8, 0))
    if first_run:
        ui_checkbox(body, "Don't ask again", never_again).pack(
            anchor="w", pady=(6, 0))

    def close() -> None:
        if first_run and never_again.get():
            save_token_prompt_suppressed(True)
        try:
            dialog.grab_release()
            dialog.destroy()
        except tk.TclError:
            pass

    def commit(token: str) -> None:
        app._token_var.set(token)
        save_token(token)
        close()

    def save() -> None:
        nonlocal checking
        if checking:
            return
        token = typed.get().strip()
        if not token:
            # Nothing typed is a skip, unless there was a token: then it is
            # to be forgotten.
            if app._token_var.get().strip():
                commit("")
            else:
                close()
            return
        checking = True
        said.set("Checking the token with CourtListener…")
        ui_button_enable(save_button, False)
        entry.configure(state="disabled")   # what is checked is what is saved

        def run() -> None:
            app.post_root(checked, token, token_problem(token))

        threading.Thread(target=run, daemon=True).start()

    def checked(token: str, problem: str) -> None:
        nonlocal checking
        checking = False
        try:
            ui_button_enable(save_button, True)
            entry.configure(state="normal")
        except tk.TclError:
            return                  # closed meanwhile
        if problem:
            said.set(problem)
            # It is not necessarily wrong: the network may be down.
            if not messagebox.askyesno("Token Not Verified",
                                       f"{problem}\n\nSave it anyway?",
                                       parent=dialog):
                return
        commit(token)

    row = button_row(dialog)
    save_button = ui_button(row, "Save & Close", primary=True, width=120,
                            command=save)
    save_button.pack(side="right")
    ui_button(row, "Skip for now" if first_run else "Cancel", command=close,
              width=110 if first_run else 88).pack(side="right", padx=8)
    dialog.bind("<Return>", lambda _e: save())
    dialog.bind("<Escape>", lambda _e: close())
    dialog.protocol("WM_DELETE_WINDOW", close)

    def bring_forward() -> None:
        try:
            dialog.lift()
            force_foreground(dialog)
            dialog.focus_force()
            entry.focus_set()
        except tk.TclError:
            pass

    dialog.after(50, bring_forward)
    if wait:
        app.root.wait_window(dialog)
