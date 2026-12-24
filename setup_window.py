"""Set Up GetCases: a few steps shown the first time it runs, none of them
needed, and again from Settings whenever they are wanted.

What GetCases is and how to reach it; a CourtListener token; the extension for
Chrome or Edge; LaTeX, for typeset PDFs; and, for the packaged program on
Windows, where it is kept and its shortcuts.
"""

from __future__ import annotations

import sys
import threading
import tkinter as tk
import webbrowser
from functools import partial
from tkinter import messagebox

import app_files
import app_settings
import browser_clicks
import eng_rep_pdf
import installation
import latex_install
import latex_window
import widgets
from token_entry import (
    SIGN_UP_URL,
    TOKEN_URL,
    TokenWatch,
    token_in,
    token_problem,
)
from widgets import (
    ACCEL,
    BAD,
    GOOD,
    UI,
    ui_button,
    ui_button_enable,
    ui_checkbox,
    ui_entry,
    ui_frame,
    ui_label,
    ui_toplevel,
    work_area,
)
from widgets import say_in as _say
from window_front import force_foreground

GUIDE_URL = "https://github.com/ypomeranz/GetCases3#readme"
#: How wide the text is, and how often the extension is looked for.
_WIDE = 560
_LOOK_EVERY_MS = 1500
#: The page each browser keeps its extensions on.
_EXTENSIONS_PAGE = {"Chrome": "chrome://extensions",
                    "Edge": "edge://extensions"}


def offer(app) -> bool:
    """As the app starts: show it, unless it has been gone through or turned
    away.  Whether it was shown."""
    if not app_settings.setup_wanted(bool(app._token_var.get().strip())):
        return False
    try:
        show(app, first_run=True)
    except tk.TclError:
        return False
    return True


def show(app, step: str = "", first_run: bool = False) -> "SetupWindow":
    """Show it, or bring it forward, at the *step* named."""
    window = getattr(app, "setup_window", None)
    if window is None or not window.is_open():
        window = app.setup_window = SetupWindow(app, first_run)
    if step:
        window.go_to(step)
    window.bring_forward()
    return window


def _text(parent, text: str = "", **kwargs):
    label = ui_label(parent, text, anchor="w", **kwargs)
    label.configure(wraplength=_WIDE)
    return label


class SetupWindow:

    def __init__(self, app, first_run: bool = False) -> None:
        self._app = app
        self._first_run = first_run
        self.window = window = ui_toplevel(app.root)
        window.withdraw()
        window.title("Set Up GetCases")
        window.resizable(False, False)
        body = ui_frame(window)
        body.pack(fill="both", expand=True, padx=26, pady=(22, 8))
        body.grid_rowconfigure(0, weight=1)
        body.grid_columnconfigure(0, weight=1)
        self._steps: list = []      # (name, frame)
        self._add("welcome", self._welcome, body)
        self._add("token", self._token, body)
        self._add("extension", self._extension, body)
        if latex_install.possible():
            self._add("latex", self._latex, body)
        self._add("finish", self._finish, body)

        foot = ui_frame(window)
        foot.pack(fill="x", padx=26, pady=(4, 20))
        # Ticked, this window is not shown again whatever is left undone.
        self._never = tk.BooleanVar(master=window, value=not first_run)
        self._never_box = ui_checkbox(
            foot, "Don't show this when GetCases starts", self._never)
        self._never_box.pack(side="left")
        self._next = ui_button(foot, "Next", self._forward, primary=True,
                               width=110)
        self._next.pack(side="right")
        self._back = ui_button(foot, "Back", self._backward, width=80)
        self._back.pack(side="right", padx=8)
        self._where = ui_label(foot, "", size=11, muted=True)
        self._where.pack(side="right", padx=8)

        self._at = 0
        self._show_step()
        window.protocol("WM_DELETE_WINDOW", self.close)
        window.bind("<Escape>", lambda _e: self.close())
        TokenWatch(window, self._token_copied)
        self._look_for_extension()
        self._place()

    # -- the window ---------------------------------------------------------

    def _place(self) -> None:
        """In the middle of the screen, as large as its largest step."""
        window = self.window
        window.update_idletasks()
        left, top, room, depth = work_area(window)
        wide, high = window.winfo_reqwidth(), window.winfo_reqheight()
        window.geometry(f"+{left + max(0, (room - wide) // 2)}"
                        f"+{top + max(0, (depth - high) // 3)}")
        window.deiconify()

    def is_open(self) -> bool:
        try:
            return bool(self.window.winfo_exists())
        except tk.TclError:
            return False

    def bring_forward(self) -> None:
        def forward() -> None:
            try:
                self.window.lift()
                force_foreground(self.window)
                self.window.focus_force()
            except tk.TclError:
                pass

        self.window.after(50, forward)

    def close(self) -> None:
        """Closed before the end: it comes back at the next start, unless it
        was asked not to."""
        if self._never.get():
            app_settings.save_setup_done()
        self._app.setup_window = None
        if latex_install.job.state == "running":
            latex_window.tell_when_over(self._app)
        try:
            self.window.destroy()
        except tk.TclError:
            pass

    def _add(self, name: str, fill, body) -> None:
        frame = ui_frame(body, fg=UI["window"])
        frame.grid(row=0, column=0, sticky="nsew")
        fill(frame)
        self._steps.append((name, frame))

    def go_to(self, name: str) -> None:
        self._at = [step for step, _frame in self._steps].index(name)
        self._show_step()

    @property
    def step(self) -> str:
        return self._steps[self._at][0]

    def _show_step(self) -> None:
        name, frame = self._steps[self._at]
        frame.tkraise()
        last = self._at == len(self._steps) - 1
        self._next.configure(text="Finish" if last else "Next")
        ui_button_enable(self._back, self._at > 0)
        self._where.configure(text=f"{self._at + 1} of {len(self._steps)}")
        if name == "token":
            self._entry.focus_set()

    def _backward(self) -> None:
        self._at = max(0, self._at - 1)
        self._show_step()

    def _forward(self) -> None:
        if self.step == "token" and self._typed.get().strip() \
                and not self._token_saved():
            self._check(self._typed.get().strip(), then=self._forward)
            return
        if self._at < len(self._steps) - 1:
            self._at += 1
            self._show_step()
        else:
            self._done()

    # -- 1. what it is -------------------------------------------------------

    def _welcome(self, page) -> None:
        keys = self._app.hotkey.label if self._app.hotkey.live else ""
        _text(page, "Welcome to GetCases", size=20, weight="bold").pack(
            fill="x")
        _text(page, "Look up a case, statute, regulation or rule by its name "
              "or citation, and read it as it was printed. Every citation in "
              "it opens with a click.", size=13).pack(fill="x", pady=(6, 14))
        tips = [(f"Press {keys} in any program" if keys
                 else "Search from the main window",
                 "Type a case name (Roe v. Wade) or a citation (410 U.S. 113, "
                 "42 USC 1983) in the search box and press Enter.")]
        if sys.platform == "win32":
            tips.append((
                "Look for the scales icon by the clock",
                "Click it to search; right-click it for the main window, this "
                "setup, or to quit. If you don't see it, click the ^ arrow "
                "there first."))
        tips.append(("Closing a window doesn't quit GetCases",
                     "It waits in the background, ready for the next search."))
        for head, more in tips:
            card = ui_frame(page, card=True)
            card.pack(fill="x", pady=4)
            _text(card, head, size=13, weight="bold").pack(
                fill="x", padx=14, pady=(8, 0))
            _text(card, more, size=12, muted=True).pack(
                fill="x", padx=14, pady=(0, 8))
        _text(page, "The next steps take about five minutes. You can skip any "
              "of them, and come back later from Settings → Set Up "
              "GetCases.",
              size=12, muted=True).pack(fill="x", pady=(12, 0))

    # -- 2. CourtListener -----------------------------------------------------

    def _token(self, page) -> None:
        _text(page, "Connect to CourtListener (free)", size=20,
              weight="bold").pack(fill="x")
        _text(page, "CourtListener is a nonprofit's library of court "
              "opinions. GetCases finds much more with it. It asks each "
              "person for a free account, and gives each a “token”: a long "
              "code that works like a library card.", size=13).pack(
            fill="x", pady=(6, 10))
        for number, words, button in (
                ("1", "Create a free account. CourtListener will send you an "
                 "email; click the link in it. (Already have one? Go to "
                 "step 2.)", ("Create an account", SIGN_UP_URL)),
                ("2", "Open the page with your token, signing in if asked.",
                 ("Open my token page", TOKEN_URL)),
                ("3", f"Select the token there and copy it ({ACCEL}+C). "
                 "GetCases notices and does the rest.", None)):
            self._numbered(page, number, words, button)
        row = ui_frame(page)
        row.pack(fill="x", pady=(12, 0))
        self._typed = tk.StringVar(master=page,
                                   value=self._app._token_var.get())
        self._entry = ui_entry(row, textvariable=self._typed, show="*")
        self._entry.pack(side="left", fill="x", expand=True)
        self._entry.bind("<Return>", lambda _e: self._check(
            self._typed.get().strip()))
        self._check_button = ui_button(row, "Check", width=80, command=lambda:
                                       self._check(self._typed.get().strip()))
        self._check_button.pack(side="right", padx=(8, 0))
        self._token_says = _text(page, "", size=12, weight="bold")
        self._token_says.pack(fill="x", pady=(8, 0))
        self._checking = False
        if self._token_saved():
            _say(self._token_says, "✓ You have a token saved.", GOOD)
        else:
            _say(self._token_says, "Waiting for you to copy the token…")

    def _numbered(self, page, number: str, words: str, button=None) -> None:
        """A numbered instruction, with a button (its text, and a web page
        or what it does) where there is something to press."""
        row = ui_frame(page)
        row.pack(fill="x", pady=5)
        ui_label(row, number + ".", size=14, weight="bold").pack(
            side="left", anchor="n", padx=(2, 10))
        if button:
            text, does = button
            ui_button(row, text, width=170, command=does if callable(does)
                      else partial(webbrowser.open, does)).pack(
                side="right", anchor="n", padx=(12, 0))
        label = _text(row, words, size=13)
        label.configure(wraplength=_WIDE - (220 if button else 30))
        label.pack(side="left", fill="x", expand=True, anchor="n")

    def _token_saved(self) -> bool:
        typed = self._typed.get().strip()
        return bool(typed) and typed == self._app._token_var.get().strip()

    def _token_copied(self, token: str) -> None:
        """A token was copied somewhere: tried at once."""
        if self.step != "token" or self._checking or (
                token == self._app._token_var.get().strip()):
            return
        self._typed.set(token)
        self._check(token)

    def _check(self, token: str, then=None) -> None:
        """Try *token*, save it if it works, and go on to *then*."""
        if self._checking:
            return
        if not token:
            _say(self._token_says, "Copy or paste your token first, or click "
                 "Next to skip this.")
            return
        token = token_in(token) or token
        self._checking = True
        ui_button_enable(self._check_button, False)
        _say(self._token_says, "Checking the token with CourtListener…")

        def run() -> None:
            self._app.post_root(self._checked, token, token_problem(token),
                                then)

        threading.Thread(target=run, daemon=True).start()

    def _checked(self, token: str, problem: str, then) -> None:
        self._checking = False
        if not self.is_open():
            return
        ui_button_enable(self._check_button, True)
        if problem:
            _say(self._token_says, problem, BAD)
            # On the way past, it is not made to be right: the network may
            # be down, and the reader may want to move on.
            if then is not None:
                keep = messagebox.askyesnocancel(
                    "Token Not Verified", f"{problem}\n\nSave it anyway?\n\n"
                    "(No goes on without it.)", parent=self.window)
                if keep is None:
                    return
                if keep:
                    self._save_token(token)
                else:
                    self._typed.set(self._app._token_var.get())
                then()
            return
        self._save_token(token)
        _say(self._token_says, "✓ Connected to CourtListener. Click Next.",
             GOOD)
        self.bring_forward()
        if then is not None:
            then()

    def _save_token(self, token: str) -> None:
        self._typed.set(token)
        self._app._token_var.set(token)
        app_settings.save_token(token)

    # -- 3. the browser extension ---------------------------------------------

    def _extension(self, page) -> None:
        _text(page, "Add GetCases to your browser (optional)", size=20,
              weight="bold").pack(fill="x")
        _text(page, "The extension turns citations on web pages and in PDFs "
              "into links that open in GetCases. It also lets GetCases use "
              "your browser when Google Scholar turns it away. Chrome and "
              "Edge want you to add it by hand, once:", size=13).pack(
            fill="x", pady=(6, 8))
        browsers = [b.name for b in eng_rep_pdf.chromium_installed()]
        self._browser = tk.StringVar(
            master=page, value=(browsers or ["Chrome"])[0])
        if len(browsers) > 1:
            row = ui_frame(page)
            row.pack(fill="x", pady=(0, 4))
            ui_label(row, "Which browser do you use?", size=13).pack(
                side="left", padx=(2, 12))
            self._picks = {}
            for name in browsers:
                pick = ui_button(row, name, width=90,
                                 command=partial(self._pick, name))
                pick.pack(side="left", padx=(0, 6))
                self._picks[name] = pick
        else:
            self._picks = {}
        steps = ui_frame(page)
        steps.pack(fill="x")
        self._numbered(steps, "1", "Open your browser. The address of its "
                       "extensions page is copied for you: click the address "
                       f"bar at the top, press {ACCEL}+V, then Enter.",
                       ("Open browser", self._open_browser))
        self._numbered(steps, "2", "On that page, turn on “Developer mode” "
                       "(top right in Chrome, on the left in Edge). Leave it "
                       "on: the extension stops without it.")
        self._numbered(steps, "3", "Copy the folder's address, then click "
                       "“Load unpacked” on the page. Click the “Folder” box "
                       f"at the bottom, press {ACCEL}+V, and click “Select "
                       "Folder”.", ("Copy folder address", self._copy_folder))
        self._extension_says = _text(page, "", size=12, weight="bold")
        self._extension_says.pack(fill="x", pady=(10, 0))
        self._waiting = "Waiting for the extension…"
        self._pick(self._browser.get())
        if not browsers:
            self._waiting = ("Chrome and Edge weren't found on this computer. "
                             "You can skip this step.")
        _say(self._extension_says, self._waiting)

    def _pick(self, name: str) -> None:
        self._browser.set(name)
        for other, button in self._picks.items():
            widgets.style_ui_button(button, primary=other == name)

    def _copy(self, text: str) -> None:
        self.window.clipboard_clear()
        self.window.clipboard_append(text)

    def _open_browser(self) -> None:
        name = self._browser.get()
        page = _EXTENSIONS_PAGE[name]
        self._copy(page)
        # A browser opens that page for its own user only, not for another
        # program: hence the address to paste.
        if eng_rep_pdf.open_chromium(name):
            self._waiting = (f"In {name}: click the address bar, press "
                             f"{ACCEL}+V and Enter to go to {page}.")
        else:
            self._waiting = (f"{name} didn't open. Open it yourself and go "
                             f"to {page}.")
        _say(self._extension_says, self._waiting)

    def _copy_folder(self) -> None:
        if not browser_clicks.turned_on():
            self._app.browser_clicks.turn(True)
        try:
            folder = app_files.put_extension_in_place()
        except OSError as exc:
            _say(self._extension_says,
                 f"The extension's folder couldn't be made: {exc}", BAD)
            return
        self._copy(str(folder))
        self._waiting = "Copied. Waiting for the extension…"
        _say(self._extension_says, self._waiting)

    def _look_for_extension(self) -> None:
        """Say so as soon as the extension says it is there."""
        if not self.is_open():
            return
        bridge = self._app.browser_clicks.bridge
        names = bridge.listening() if bridge is not None else []
        if names:
            _say(self._extension_says, "✓ Connected to "
                 + " and ".join(names) + ". Citations on web pages now open "
                 "in GetCases.", GOOD)
        else:
            _say(self._extension_says, self._waiting)
        self.window.after(_LOOK_EVERY_MS, self._look_for_extension)

    # -- 4. LaTeX --------------------------------------------------------------

    def _latex(self, page) -> None:
        _text(page, "Make PDFs like a printed reporter (optional)", size=20,
              weight="bold").pack(fill="x", pady=(0, 6))
        latex_window.fill_step(page, _WIDE)

    # -- 5. the end -----------------------------------------------------------

    def _finish(self, page) -> None:
        _text(page, "You're ready", size=20, weight="bold").pack(fill="x")
        self._keep = tk.BooleanVar(master=page, value=True)
        self._desktop = tk.BooleanVar(master=page, value=True)
        self._with_windows = tk.BooleanVar(
            master=page, value=installation.possible()
            and installation.starts_with_windows())
        self._installs = (installation.possible()
                          and not installation.is_installed_one())
        if installation.possible():
            _text(page, "Choose how to open GetCases from now on:",
                  size=13).pack(fill="x", pady=(6, 8))
            if self._installs:
                ui_checkbox(page, "Install GetCases, so it opens faster and I "
                            "can delete the file I downloaded", self._keep).pack(
                    anchor="w", pady=5)
            ui_checkbox(page, "Put GetCases on my desktop and in the Start "
                        "menu", self._desktop).pack(anchor="w", pady=5)
            ui_checkbox(page, "Start GetCases when I sign in to Windows",
                        self._with_windows).pack(anchor="w", pady=5)
        _text(page, "Try it now", size=14, weight="bold").pack(
            fill="x", pady=(18, 4))
        row = ui_frame(page)
        row.pack(fill="x")
        for text in ("410 U.S. 113", "42 USC 1983", "Miranda v. Arizona"):
            ui_button(row, text, width=150,
                      command=partial(self._try, text)).pack(
                side="left", padx=(0, 8))
        _text(page, "The guide explains the rest: printing, saving, copying "
              "with a citation, and opening your own briefs.", size=13).pack(
            fill="x", pady=(18, 6))
        ui_button(page, "Open the guide", width=150, command=partial(
            webbrowser.open, GUIDE_URL)).pack(anchor="w")
        self._finish_says = _text(page, "", size=12, weight="bold")
        self._finish_says.pack(fill="x", pady=(10, 0))

    def _try(self, text: str) -> None:
        if not self._app.typed_lookup.open(text):
            self._app.spotlight.search(text)

    def _done(self) -> None:
        """Finish: do what was ticked, off the Tk thread (the program is some
        hundreds of megabytes), then close for good."""
        if not installation.possible():
            self._never.set(True)
            self.close()
            return
        ui_button_enable(self._next, False)
        ui_button_enable(self._back, False)
        keep = self._installs and self._keep.get()
        links, with_windows = self._desktop.get(), self._with_windows.get()
        _say(self._finish_says, "Installing GetCases…" if keep
             else "Setting up…")

        def run() -> None:
            problem = ""
            try:
                program = (installation.install() if keep
                           else app_files.program())
                if links:
                    installation.add_shortcuts(program)
                installation.start_with_windows(with_windows, program)
            except OSError as exc:
                problem = str(exc)
            self._app.post_root(self._set_up, problem, keep)

        threading.Thread(target=run, daemon=True).start()

    def _set_up(self, problem: str, installed: bool) -> None:
        if not self.is_open():
            return
        if problem:
            ui_button_enable(self._next, True)
            ui_button_enable(self._back, True)
            _say(self._finish_says, f"That didn't work: {problem}. Untick it "
                 "to finish without it.", BAD)
            return
        self._never.set(True)
        self.close()
        if installed:
            self._go_on_installed()

    def _go_on_installed(self, waited: bool = False) -> None:
        """Not before LaTeX is in: this GetCases is the one installing it.
        Nor while the notice that it is in (tell_when_over) is up."""
        if latex_install.job.state == "running":
            self._app.root.after(1000, self._go_on_installed, True)
        elif waited:
            self._app.root.after(11000, self._app.go_on_installed)
        else:
            self._app.go_on_installed()
