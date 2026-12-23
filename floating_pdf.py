"""The window a scan or other PDF is read in: its pages, the strip of buttons
beside them, the case's text in their place, and the panel of its details."""

from __future__ import annotations

import re
import sys
import tkinter as tk
from tkinter import ttk
from typing import Optional

import load_watch
import widgets
from load_watch import ui_first
from pdf_pane import PdfPane
from reader_keys import (
    accel_sequences,
    bind_find_keys,
    bind_reader_page_keys,
    bind_reader_scroll_keys,
    widget_accepts_typing,
)
from strip_icons import pdf_strip_icons
from view_hosts import EmbeddedCaseHost
from widgets import (
    ACCEL,
    beside_geometry,
    bind_recursive,
    ctk,
    ensure_modern_ttk_styles,
    hotkey_tip,
    HoverTip,
    UI,
    ui_label,
    ui_mini_button,
    ui_toplevel,
    window_zoomed,
    WM_GEOMETRY_RE,
    work_area,
)
from window_menus import build_copy_menu, list_in_window_menu


# The width the panel of a case's details opens at, here and beside its text.
DETAILS_PANEL_W = 300


class FloatingPdfWindow:
    """A small, Preview-style window showing nothing but the PDF.

    This is what an opinion's "PDF" button opens once Window ▸ *View PDF in
    Separate Window* is ticked: rather than the scan taking the reader's place
    behind a full window of chrome, the page gets a window of its own — one
    quiet strip along the top carrying the zoom controls and the document's
    name, and the page under it on a small margin.  Nothing else: no button
    bar, no status line — and the case's details only when asked for, in a
    column the window grows to hold (the "s" key).  Save and Print stay
    reachable from the strip's context menu and the usual accelerators, and
    Ctrl/Cmd-F searches the page whenever the PDF has a text layer.

    Always a real top-level window, never a page in the shared tabbed case
    window — floating clear of the reader is the whole point of the mode.
    """

    _W = 720     # preferred size, clamped to the usable desktop in _beside
    _H = 880
    # Wide enough for the whole strip: its controls on the left, the History,
    # Bookmarks and Window icons and the side panel's switch on the right.
    _MIN_W = 440
    _MIN_H = 280
    _BAR_H = 30  # the top strip: one 22px button row plus its padding

    def __init__(self, parent: tk.Misc, data: bytes, url: str, title: str,
                 *, margin: Optional[int] = None, app=None,
                 on_save=None, on_print=None, on_close=None,
                 on_cite=None, on_cite_browser=None,
                 on_build_text=None, bookmarks=None,
                 anchor: "Optional[tk.Misc]" = None,
                 on_citation_edited=None, geometry: str = "",
                 page_meta: "Optional[list]" = None) -> None:
        # Background reading of PDFs waits while this goes up (ui_first).
        ui_first(load_watch.UI_FIRST_MAX_S)
        self._app = app
        # Whoever names this window, told when the reader edits the case's
        # citation beside the pages (see citation_edited).
        self._on_citation_edited = on_citation_edited
        # Whoever can say what this document is for the bookmarks list, and
        # put it on or take it off: a window with no menu bar of its own keeps
        # that on the strip's menu instead.
        self._bookmarks = bookmarks
        self._on_save = on_save
        self._on_print = on_print
        self._on_close = on_close
        self._on_cite = on_cite
        self._on_cite_browser = on_cite_browser
        # Builds the opinion *inside* this window, in place of the scan: the T
        # button.  Given the frame to fill, it returns a chromeless reader, or
        # None while the text is still being fetched in the background.
        self._on_build_text = on_build_text
        self._url = url
        self._bytes = data
        self._pane: Optional[PdfPane] = None
        self._analysed_url = ""   # the URL whose links/text layer are attached
        self._closing = False
        # "pdf" or "text".  Switching hides one surface and shows the other;
        # both are kept, so switching back costs nothing.
        self._mode = "pdf"
        self._text_host: "Optional[EmbeddedCaseHost]" = None
        self._reader = None
        self._flash_after = None
        # A window that opened with no scan has one looked for behind it, by
        # every route the PDF button uses (see _offer_scan_to_host): None
        # while that is running, False once it has come back empty, True as
        # soon as pages are in hand.  P is on the strip throughout, greyed
        # until there is something for it to show.
        self._scan_search: "Optional[bool]" = True if data is not None else None
        # The case-details panel (the "s" key), in a column along this
        # window's right-hand side.  Kept once built and unpacked rather than
        # destroyed, so opening it again costs neither a rebuild nor a second
        # lookup.  What the window grew by to hold it — the width, and how far
        # it stepped left to keep the panel in view — is given back when it
        # goes; the width asked for is what _when_resized waits to land.
        self._details_side: "Optional[tk.Misc]" = None
        self._details_open = False
        self._details_grew: "Optional[tuple]" = None
        self._details_resize_target: "Optional[int]" = None

        # ``parent`` owns this window's lifetime — Tk destroys a toplevel with
        # its master, so a viewer meant to outlive the reader that opened it is
        # given the application's own root instead.  ``anchor`` is only where to
        # put it on screen.
        #
        # Where a slow document's status window stood, the document opens in
        # its place (see LoadWatch); anywhere else, beside the reader.  That
        # is settled before the window is made: made first, it went up empty
        # at the system's default spot while the reader was measured, and
        # stayed there, small, while it was built (see beside_geometry).
        if not WM_GEOMETRY_RE.match(geometry or ""):
            geometry = self._beside(
                parent, anchor if anchor is not None else parent)
        self._win = ui_toplevel(parent)
        ensure_modern_ttk_styles(self._win)
        self._win.title(title or "PDF")
        try:
            self._win.geometry(geometry)
        except tk.TclError:
            pass
        self._win.minsize(self._MIN_W, self._MIN_H)

        self._zoom_var = tk.StringVar(master=self._win, value="100%")
        # The menus the strip's Window and Bookmarks icons drop, made on
        # first use and refilled on every one after.
        self._strip_menus: dict = {}
        self._build_bar()
        # Packed from the left, so the case's details can stand to its right
        # in a column of their own, and its width can be held while the
        # window grows to make room for them (see _open_details).
        self._body = ttk.Frame(self._win)
        self._body.pack(side="left", fill="both", expand=True)
        # A window of its own, so the other windows' Window menus list it.
        list_in_window_menu(app, self._win)

        # Cmd and Control are separate modifiers in Tk, so a Mac keyboard needs
        # its own bindings for the same accelerators — and only a Mac keyboard
        # may have them: off macOS a Cmd pattern would swallow the bare "s"
        # bound further down (see accel_sequences).
        # The same keys serve both surfaces: on the scan they zoom the page, on
        # the opinion they size the type, exactly as the −/+ buttons do.
        for seq in accel_sequences("plus", "equal", "KP_Add"):
            self._win.bind(seq, lambda _e: self._bigger())
        for seq in accel_sequences("minus", "KP_Subtract"):
            self._win.bind(seq, lambda _e: self._smaller())
        for seq in accel_sequences("0"):
            self._win.bind(seq, lambda _e: self._reset_scale())
        for seq in accel_sequences("w"):
            self._win.bind(seq, lambda _e: self.close())
        for seq in accel_sequences("s"):
            self._win.bind(seq, lambda _e: self._save())
        for seq in accel_sequences("p"):
            self._win.bind(seq, lambda _e: self._print())
        bind_reader_scroll_keys(self._win, self._scroll_key)
        bind_reader_page_keys(self._win, self._page_key)
        # Find belongs to the window, not to either surface: whichever is
        # showing is what Ctrl/Cmd-F searches.
        bind_find_keys(self._win, self._find_open,
                       lambda: self._find_step(+1),
                       lambda: self._find_step(-1))
        # Bare "s" opens the case's details beside the pages — over the pages
        # as much as over the text, since it is the same case either way.
        self._win.bind("<KeyPress-s>", self._details_shortcut)
        # Bare "t" and "p" press the strip's T and P: the opinion's text, the
        # scanned pages.  Caps Lock or Shift gives the capital, so both are
        # bound.
        for key in ("t", "T"):
            self._win.bind(f"<KeyPress-{key}>",
                           lambda e: self._mode_shortcut(True, e))
        for key in ("p", "P"):
            self._win.bind(f"<KeyPress-{key}>",
                           lambda e: self._mode_shortcut(False, e))
        self._win.bind("<Destroy>", self._on_destroy, add="+")
        if data is None:
            # A window with no scan to show — a case the reporter interface
            # could find no PDF of, or a source that has none.  It opens on
            # the text side and stays there; there is nothing to flip to.
            self._sync_bar()
            return
        try:
            self.set_pdf(data, url, title, margin=margin, page_meta=page_meta)
        except Exception:
            self.close()
            raise
        # Up: a moment more for its first pages to be drawn.
        ui_first(0.5)

    # ------------------------------------------------------------------
    # Geometry and the top strip
    # ------------------------------------------------------------------

    def _beside(self, master: tk.Misc, anchor: "Optional[tk.Misc]") -> str:
        """Where to open: next to the reader rather than over it — keeping the
        page from covering the text is the point of the mode.  The left of the
        desktop is where it goes: to the reader's left when there is room
        there, to its right when there is not, and against the left edge when
        neither side of the reader can hold it (see beside_geometry, which a
        slow document's status window uses too, so that the document opens
        where it stood).  Asked before the window is made, so *master* — the
        window it will belong to — says which desktop is meant."""
        return beside_geometry(
            master, anchor, self._W, self._H, self._MIN_W, self._MIN_H)

    def _build_bar(self) -> None:
        """The one piece of chrome: save and print, then the zoom controls,
        the History, Bookmarks and Window menus and the side panel's switch at
        the right, a hairline under it and nothing else."""
        if widgets.CTK_AVAILABLE:
            bar = ctk.CTkFrame(self._win, fg_color=UI["surface"],
                               corner_radius=0, height=self._BAR_H)
            bar.pack(side="top", fill="x")
            bar.pack_propagate(False)   # a strip of fixed, minimal height
        else:
            # Plain ttk buttons are taller; let the strip size to them.
            bar = tk.Frame(self._win, bg=UI["surface"])
            bar.pack(side="top", fill="x")
        self._bar = bar
        # Tk drops an image nothing refers to, so the strip's artwork is kept
        # on the window.
        self._strip_icons = pdf_strip_icons(bar)
        # The case's details stand against the window's right-hand edge, so
        # the icon that brings them takes the strip's last place, over where
        # they appear — set a little apart from the menus, being a switch
        # rather than one of them.  The same switch as the "s" key, and on the
        # strip only where there is a case to have details of (see
        # _place_details_btn, which _sync_bar asks again as that changes).
        self._details_btn = ui_mini_button(
            bar, "", self.toggle_details, width=30,
            image=self._strip_icons["panel"])
        HoverTip(self._details_btn,
                 lambda: hotkey_tip(self._details_label()), delay=450)
        self._place_details_btn()
        # The menus a document window carries on its menu bar and this one
        # has no bar for, as icons at the strip's far end — words would crowd
        # a strip this narrow — in the order a menu bar has them: History,
        # Bookmarks, and Window last, where every other window keeps it.
        # (Packed from the right, so the last is packed first.)  Window's 8px
        # on its right is the strip's margin where the panel's switch is not
        # there, and with the switch's own 4px the gap setting it apart where
        # it is.  Like the switch, these are packed before anything on the
        # left, so they get their room first: a window too narrow for the
        # whole strip squeezes the scale readout, not these.
        self._window_btn = self._strip_menu_button(
            bar, "windows", "Windows", self._post_window_menu,
            "populate_window_menu", padx=(4, 8))
        self._bookmarks_btn = self._strip_menu_button(
            bar, "bookmarks", "Bookmarks", self._post_bookmarks_menu,
            "populate_bookmarks_menu", padx=(4, 0))
        self._history_btn = self._strip_menu_button(
            bar, "history", "History", self._post_history_menu,
            "populate_history_menu", padx=(4, 0))
        # Save and print lead the strip, as icons: the two things a reader does
        # with a scan besides look at it.
        save_btn = ui_mini_button(bar, "", self._save, width=30,
                                  image=self._strip_icons["save"])
        save_btn.pack(side="left", padx=(8, 0), pady=4)
        HoverTip(save_btn, lambda: hotkey_tip(self._save_label()),
                 delay=450)
        print_btn = ui_mini_button(bar, "", self._print, width=30,
                                   image=self._strip_icons["print"])
        print_btn.pack(side="left", padx=(4, 0), pady=4)
        HoverTip(print_btn, lambda: hotkey_tip(self._print_label()),
                 delay=450)
        ui_mini_button(bar, "−", self._smaller).pack(
            side="left", padx=(12, 0), pady=4)
        ui_mini_button(bar, "+", self._bigger).pack(
            side="left", padx=(4, 0), pady=4)
        # T shows the opinion's text in place of the scan; P puts the scan
        # back.  One button, because it is one switch.
        self._mode_btn = ui_mini_button(bar, "T", self._toggle_mode, width=30)
        self._mode_btn.pack(side="left", padx=(6, 0), pady=4)
        HoverTip(self._mode_btn, self._mode_button_tip, delay=450)
        # Beside P, on the text side only: Google Scholar's copy in place of
        # another source's, once it has come (see _reload_text).  Greyed
        # until then (_sync_reload_btn).
        self._reload_btn = ui_mini_button(
            bar, "", self._reload_text, width=30,
            image=self._strip_icons["reload_off"])
        HoverTip(self._reload_btn, self._reload_button_tip, delay=450)
        # Fit belongs to the page; the Copy styles belong to the text.  Whichever
        # is on screen takes this slot.
        self._fit_btn = ui_mini_button(bar, "Fit", lambda: self.zoom(0),
                                       width=38)
        self._copy_btn = ui_mini_button(bar, "Copy ▾", self._post_copy_menu,
                                        width=60)
        self._fit_btn.pack(side="left", padx=(6, 0), pady=4)
        zoom_lbl = ui_label(bar, size=11, muted=True, anchor="w",
                            textvariable=self._zoom_var)
        zoom_lbl.pack(side="left", padx=(8, 0))
        self._zoom_label = zoom_lbl
        if not widgets.CTK_AVAILABLE:
            zoom_lbl.configure(bg=UI["surface"])  # match the strip, not a card
        # The case is named in the window's own title bar, in the reporter
        # these pages print — there is nothing for the strip to repeat.
        if widgets.CTK_AVAILABLE:
            rule = ctk.CTkFrame(self._win, fg_color=UI["border"],
                                corner_radius=0, height=1)
        else:
            rule = tk.Frame(self._win, bg=UI["border"], height=1)
        rule.pack(side="top", fill="x")
        # The strip's own actions, also on a right-click.  This window carries
        # no menu bar, so what a document window keeps up there — History and
        # Bookmarks — is here instead.
        menu = tk.Menu(self._win, tearoff=0)
        menu.add_command(label=f"Save As…\t{ACCEL}+S", command=self._save)
        menu.add_command(label=f"Print…\t{ACCEL}+P", command=self._print)
        self._bar_menu = menu
        # Everything past here is rebuilt each time the menu is posted; the
        # submenu is made once and re-attached, since deleting a cascade
        # entry leaves the menu it points at alone.
        self._bar_menu_fixed = menu.index("end")
        self._recent_menu = self._bar_submenu("populate_history_menu")
        for seq in ("<Button-3>", "<Button-2>"):  # Button-2 is the Mac right-click
            bind_recursive(bar, seq, self._post_bar_menu)

    def _strip_menu_button(self, bar, icon: str, tip: str, command,
                           filler: str, padx):
        """An icon at the strip's right-hand end that drops one of the app's
        menus — or nothing, where there is no app to fill it."""
        app = self._app
        if app is None or not hasattr(app, filler):
            return None
        btn = ui_mini_button(bar, "", command, width=30,
                             image=self._strip_icons[icon])
        btn.pack(side="right", padx=padx, pady=4)
        HoverTip(btn, lambda: tip, delay=450)
        return btn

    def _post_window_menu(self) -> None:
        """Every window open, to go to — the Window menu a document window
        carries on its menu bar."""
        self._post_strip_menu(
            self._window_btn, "window",
            lambda menu: self._app.populate_window_menu(menu, self._win))

    def _post_history_menu(self) -> None:
        """The cases viewed last, most recent first — the History menu every
        other window carries (and the "Recent" the strip's right-click menu
        keeps)."""
        self._post_strip_menu(
            self._history_btn, "history",
            lambda menu: self._app.populate_history_menu(menu))

    def _post_bookmarks_menu(self) -> None:
        """The Bookmarks menu, its first entries for whatever is showing: the
        opinion when the text is up, the document behind the pages when it
        is not (the same owner the strip's right-click menu asks)."""
        self._post_strip_menu(
            self._bookmarks_btn, "bookmarks",
            lambda menu: self._app.populate_bookmarks_menu(
                menu, self._win, owner=self._bookmark_owner()))

    def _post_strip_menu(self, button, name: str, fill) -> None:
        """Fill the menu *name* afresh and drop it under *button*, its right
        edge on the button's — these sit at the window's right-hand edge,
        and a menu hanging off to the right of one would leave the window.
        One menu per button, refilled on every click, as a menu bar's
        cascade is."""
        if button is None:
            return
        menu = self._strip_menus.get(name)
        if menu is None:
            menu = self._strip_menus[name] = tk.Menu(self._win, tearoff=0)
        try:
            fill(menu)
        except Exception as exc:
            print(f"[pdf-window] filling the {name} menu failed: {exc}")
            return
        try:
            menu.update_idletasks()
            x = (button.winfo_rootx() + button.winfo_width()
                 - menu.winfo_reqwidth())
            menu.tk_popup(max(0, x), button.winfo_rooty()
                          + button.winfo_height())
        except tk.TclError:
            pass
        finally:
            try:
                menu.grab_release()
            except tk.TclError:
                pass

    def _bar_submenu(self, filler: str, *args):
        """A submenu of the strip's menu that the app fills when it opens, or
        None when this app cannot fill it."""
        app = self._app
        if app is None or not hasattr(app, filler):
            return None
        sub = tk.Menu(self._bar_menu, tearoff=0)
        fill = getattr(app, filler)
        try:
            sub.configure(postcommand=lambda m=sub: fill(m, *args))
        except tk.TclError:
            pass
        try:
            fill(sub, *args)
        except Exception as exc:
            print(f"[pdf-window] filling the {filler} menu failed: {exc}")
            return None
        return sub

    def _bookmark_owner(self):
        """Whatever can bookmark what this window is showing: the opinion when
        the text is up, the document behind the pages when it is not.  With
        no one named for the pages, it is what the window was built around:
        the opinion a text-only window later found a scan for, or a document
        built into its text side that is not an opinion (a slip opinion)."""
        reader = (self._reader
                  if hasattr(self._reader, "_bookmark_descriptor") else None)
        if self.showing_text() and reader is not None:
            return reader
        if self._bookmarks is not None:
            return self._bookmarks
        if reader is not None:
            return reader
        app, host = self._app, self._text_host
        if host is not None and hasattr(app, "_viewer_for_host"):
            try:
                owner = app._viewer_for_host(host)
            except Exception:
                owner = None
            if hasattr(owner, "_bookmark_descriptor"):
                return owner
        return None

    def _sync_bar_menu(self) -> None:
        """Rebuild the strip menu below Save and Print.

        This window has no menu bar, so bookmarking and History live here.
        Both are rebuilt on every posting: which document is showing and
        whether it is already bookmarked are answers that change."""
        menu = self._bar_menu
        try:
            last = menu.index("end")
            if last is not None and last > self._bar_menu_fixed:
                menu.delete(self._bar_menu_fixed + 1, last)
            menu.add_separator()
        except tk.TclError:
            return
        self._add_bar_menu_bookmark()
        if self.has_text_side():
            try:
                menu.add_command(
                    label=self._details_label().replace("   ", "\t"),
                    command=self.toggle_details,
                )
            except tk.TclError:
                pass
        if self._recent_menu is not None:
            try:
                menu.add_cascade(label="Recent", menu=self._recent_menu)
            except tk.TclError:
                pass
        try:
            menu.add_separator()
            menu.add_command(label=f"Close\t{ACCEL}+W", command=self.close)
        except tk.TclError:
            pass

    def _add_bar_menu_bookmark(self) -> None:
        """The Bookmark entry, named for what the document is and reading
        *Remove* once it is already on the list."""
        owner, app = self._bookmark_owner(), self._app
        if owner is None or app is None or not hasattr(app, "is_bookmarked"):
            return
        try:
            desc = owner._bookmark_descriptor()
        except Exception as exc:
            print(f"[pdf-window] describing the bookmark failed: {exc}")
            return
        if not desc:
            return
        noun = str(desc.get("noun") or "case").title()
        label = (f"Remove Bookmark for This {noun}"
                 if app.is_bookmarked(desc.get("key"))
                 else f"Bookmark This {noun}")
        try:
            self._bar_menu.add_command(label=label,
                                       command=owner._toggle_bookmark)
        except tk.TclError:
            pass

    def _post_bar_menu(self, event) -> None:
        menu = self._bar_menu
        try:
            # Same two actions, named for the surface they would act on.
            menu.entryconfigure(0, label=self._save_label().replace("   ", "\t"))
            menu.entryconfigure(1, label=self._print_label().replace("   ", "\t"))
        except tk.TclError:
            pass
        self._sync_bar_menu()
        try:
            menu.tk_popup(event.x_root, event.y_root)
        finally:
            menu.grab_release()

    # ------------------------------------------------------------------
    # Contents
    # ------------------------------------------------------------------

    def citation_edited(self) -> None:
        """The case's citation was edited in the text side, or the opinion
        there has worked more of it out (the court, the year): the window is
        named anew — by the edit, or, with none, by the citation as it now
        stands."""
        if self._on_citation_edited is not None:
            try:
                self._on_citation_edited()
            except Exception as exc:
                print(f"[pdf-window] renaming after a citation edit "
                      f"failed: {exc}")

    def set_title(self, title: str) -> None:
        """Rename the window — what the opinion text, once it has loaded in the
        background, is able to say properly: the case in Bluebook form, cited
        to the reporter these pages print."""
        title = re.sub(r"\s+", " ", title or "").strip()
        if not title:
            return
        try:
            self._win.title(title)
        except tk.TclError:
            pass

    def current_title(self) -> str:
        """What the window is called now."""
        try:
            return str(self._win.title())
        except tk.TclError:
            return ""

    def set_pdf(self, data: bytes, url: str, title: str = "",
                *, margin: Optional[int] = None,
                page_meta: "Optional[list]" = None) -> None:
        """Show *data* here, replacing whatever was on screen — a second click
        on the PDF button (or another reporter's scan) reuses this window
        instead of stacking another one on top of it.  ``page_meta`` is the
        pages' measurements taken off the Tk thread (see pdf_pane.measure_pdf_pages),
        when the caller has them."""
        old, self._pane = self._pane, None
        if old is not None:
            old.destroy()
        # A different document is a different case: the opinion rendered for the
        # last one goes with it, and the window comes back to the scan.
        self._drop_reader()
        self._bytes = data
        self._url = url
        self._analysed_url = ""   # the new pane has no links or text layer yet
        if title:
            self._win.title(title)
        try:
            self._win.update_idletasks()
        except tk.TclError:
            pass
        try:
            avail = self._win.winfo_width()
        except tk.TclError:
            avail = 0
        # A first estimate of the fit-to-window width, so the pages are close to
        # right on the very first render; ``autofit`` then keeps them fitted to
        # the room they really have — the window this one actually got, and
        # every resize of it afterwards.  Being one page, sized to its window,
        # is what this viewer is for.
        width = max((avail or self._W) - 30, self._MIN_W - 40)
        pane = PdfPane(self._body, data, width=width, margin=margin,
                       link_style="recolor", uniform_crop=True, autofit=True,
                       on_zoom=self._show_zoom, meta=page_meta)
        pane.pack(fill="both", expand=True)
        pane.take_focus()   # the page is all there is here: the keys are its own
        self._pane = pane
        self._sync_bar()

    def _drop_reader(self) -> None:
        """Let go of the embedded opinion — the case it renders is no longer
        the one this window is showing."""
        host, self._text_host, self._reader = self._text_host, None, None
        self._mode = "pdf"
        if host is not None:
            try:
                host.destroy()
            except tk.TclError:
                pass

    def showing(self, url: str) -> bool:
        """True when *url* is already the document on screen here."""
        return bool(self._pane is not None and url and self._url == url)

    #: Part kinds that make a document worth mapping on the scrollbar rail —
    #: a writing other than the Court's own.  A PDF holding only a syllabus and
    #: one majority has nothing a reader needs to hunt for.
    _SEPARATE_KINDS = frozenset({"concurrence", "dissent", "separate"})

    def apply_analysis(self, result: dict) -> None:
        """Wire the owner's cached analysis of this PDF into the pane: blue
        clickable citations, Ctrl/Cmd-F search plus drag-select over the text
        layer, and — for an opinion that carries separate writings — the rail
        beside the scrollbar marking where each part begins.  Ignored once the
        window has moved on to another scan."""
        pane = self._pane
        if pane is None or not self.alive():
            return
        analysed = result.get("url") or ""
        if analysed and analysed != self._url:
            return
        if self._analysed_url == self._url:
            return  # already attached; re-linking would re-render every page
        self._analysed_url = self._url
        pages = result.get("pages", [])
        if not any(pages or []):
            return  # a scan with no text layer: nothing to attach
        links = result.get("links", {})
        if links:
            pane.set_citation_links(
                links, self._on_cite, self._on_cite_browser,
                quiet_pages=result.get("quiet", set()),
            )
        # The window routes the find keys itself (it has the opinion text to
        # search as well), so the pane takes selection only.
        pane.enable_find(pages, bind_keys=False)
        sections = result.get("sections", []) or []
        if any(getattr(sec, "kind", "") in self._SEPARATE_KINDS
               for sec in sections):
            pane.set_section_marks(sections)

    def viewport_page(self) -> "Optional[int]":
        """Which page of the scan is at the top of the view, or None when
        there are no pages to be on."""
        pane = self._pane
        if pane is None:
            return None
        try:
            anchor = pane.viewport_anchor()
        except tk.TclError:
            return None
        return anchor[0] if anchor else None

    def scroll_to_page(self, page: int, y_pt: Optional[float] = None) -> None:
        """Open on the page the reader was on in the text, once laid out."""
        def go(pane=self._pane) -> None:
            if self._pane is pane and pane is not None:
                pane.scroll_to_page(page, y_pt)

        try:
            self._win.after_idle(go)
        except tk.TclError:
            pass

    # ------------------------------------------------------------------
    # The two surfaces: the scan, and the opinion text
    # ------------------------------------------------------------------

    def showing_text(self) -> bool:
        """True while the opinion, not the scan, is the surface on screen."""
        return self._mode == "text" and self._reader is not None

    def has_scan(self) -> bool:
        """Whether this window holds pages at all.  One that does not is text
        and only text: no T, no P, nothing to fit."""
        return self._pane is not None or bool(self._bytes)

    def text_host(self, standalone: bool = True):
        """The frame to build an opinion into, for a window with no scan.

        The reporter interface opens a case it could find no PDF of right
        here, in the same window at the same size, on the text side — so the
        reader hands this back as the parent and builds itself into it."""
        if self._text_host is None:
            self._text_host = EmbeddedCaseHost(
                self._body, self, retitles=True, standalone=standalone)
            self._text_host.pack(fill="both", expand=True)
        return self._text_host

    def adopt_reader(self, reader) -> None:
        """Take charge of an opinion built into :meth:`text_host`.

        Where there are no pages the opinion *is* the surface, so the window
        goes to the text side as it arrives.  Where there are, the opinion was
        built behind them — for the T button, or for the details panel — and
        building it must not change what is on screen; T says when to show
        it."""
        self._reader = reader
        if not self.has_scan():
            self._mode = "text"
        self._sync_bar()

    def has_text_side(self) -> bool:
        """Whether an opinion can be shown here at all.

        Statutes at Large, the English Reports, a docket entry — sources that
        exist only as pages — have no text to flip to, so the switch comes off
        the strip rather than sitting there refusing to work."""
        return self._reader is not None or self._on_build_text is not None

    def set_text_side(self, available: bool) -> None:
        """Say whether this window's text side exists after all — the answer
        to a lookup that was still running when the pages arrived."""
        if available or not self.has_scan():
            return
        self._on_build_text = None
        if self._reader is None:
            self._sync_bar()

    def _mode_button_tip(self) -> str:
        if not self.has_scan():
            return ("No scan of this case could be found"
                    if self._scan_search is False
                    else "Looking for the scanned pages…")
        return hotkey_tip("Show the scanned pages   p" if self.showing_text()
                           else "Show the opinion text   t")

    def attach_scan(self, data: bytes, url: str, title: str = "",
                    *, margin: Optional[int] = None,
                    on_save=None, on_print=None,
                    on_cite=None, on_cite_browser=None,
                    page_meta: "Optional[list]" = None) -> bool:
        """Take pages that arrived after this window opened.

        A case the reporter interface could find no scan of from its citation
        alone opens on the text and keeps looking; this is what a scan turning
        up does.  The opinion on screen is left exactly as it is — all this
        does is give the window a P to press.  Returns whether the pages were
        taken (a window already showing some keeps those).

        The handlers come with them.  A window built around no scan was built
        with none of them — there was nothing for them to act on — so without
        this a citation on the page would click into nothing, and save and
        print would have no document to work from."""
        if self._pane is not None or self._bytes or not data:
            return False
        self._on_save = on_save if on_save is not None else self._on_save
        self._on_print = on_print if on_print is not None else self._on_print
        self._on_cite = on_cite if on_cite is not None else self._on_cite
        if on_cite_browser is not None:
            self._on_cite_browser = on_cite_browser
        self._bytes = data
        self._url = url
        self._analysed_url = ""
        self._scan_search = True
        if title:
            self.set_title(title)
        try:
            avail = self._win.winfo_width()
        except tk.TclError:
            avail = 0
        width = max((avail or self._W) - 30, self._MIN_W - 40)
        try:
            # Built, but not packed: the opinion is what is on screen, and
            # stays there until the reader presses P.
            self._pane = PdfPane(self._body, data, width=width, margin=margin,
                                 link_style="recolor", uniform_crop=True,
                                 autofit=True, on_zoom=self._show_zoom,
                                 meta=page_meta)
        except Exception as exc:
            print(f"[pdf-window] the scan that arrived could not be shown: {exc}")
            self._bytes = None
            self._scan_search = False
            self._sync_bar()
            return False
        self._sync_bar()
        return True

    def no_scan_to_find(self) -> None:
        """The background search came back empty: P stays, and stays grey."""
        if self._scan_search is None:
            self._scan_search = False
            self._sync_bar()

    def _toggle_mode(self) -> None:
        """T / P: swap the scan for the opinion text and back."""
        if not self.has_scan():
            return          # text is all there is here
        if not self.has_text_side():
            return          # pages are all there is here
        if self.showing_text():
            self._show_scan()
        else:
            self._show_text()

    def _mode_shortcut(self, text: bool, event=None):
        """The bare "t" and "p" keys: press the strip's T (*text*) or its P.
        Each does what its button does, and only where its button is — "t"
        over the opinion text, or "p" over the pages, leaves the window as it
        is.  Left to the keyboard while a field that takes typing has it."""
        try:
            focused = self._win.focus_get()
        except (KeyError, tk.TclError):
            focused = None
        if widget_accepts_typing(focused):
            return None
        if self.showing_text() != text:
            self._toggle_mode()
        return "break"

    def _build_reader(self):
        """The opinion, rendered into a frame of this window's own — built the
        first time the reader asks for it and kept afterwards."""
        if self._reader is not None:
            return self._reader
        if self._on_build_text is None:
            return None
        host = EmbeddedCaseHost(self._body, self)
        try:
            reader = self._on_build_text(host)
        except Exception as exc:
            print(f"[pdf-window] building the case text failed: {exc}")
            reader = None
        if reader is None:
            host.destroy()
            return None
        self._text_host, self._reader = host, reader
        # The opinion reads its own citation off the page as it is built — a
        # court, a year the record behind the title lacked: the title follows
        # it, as it follows what the opinion looks up later.
        self.citation_edited()
        return reader

    def _show_text(self) -> None:
        pane = self._pane
        # Where the pages are open, read before anything moves — the opinion is
        # then scrolled to the same passage, so the switch keeps the reader's
        # place rather than dropping them at the top of the case.
        viewport = None
        if pane is not None:
            try:
                viewport = pane.viewport_anchor()
            except tk.TclError:
                viewport = None
        if self._build_reader() is None:
            # The background fetch has not finished (or found nothing): stay on
            # the scan and say why, on the strip itself.
            self._flash("Text not ready")
            return
        if pane is not None:
            try:
                pane.pack_forget()
            except tk.TclError:
                pass
        self._text_host.pack(fill="both", expand=True)
        self._mode = "text"
        self._sync_bar()
        try:
            self._reader._show_text_at_pdf_viewport(self._url, viewport)
        except (AttributeError, tk.TclError) as exc:
            print(f"[pdf-window] matching the text to the page failed: {exc}")
        try:
            self._reader._text.focus_set()
        except (AttributeError, tk.TclError):
            pass

    def _show_scan(self) -> None:
        # The mirror of the above: the passage being read decides which page
        # the scan opens on.
        target = None
        if self._reader is not None:
            try:
                self._reader._forget_pdf_viewport_request()
                target = self._reader._consume_pdf_switch_target(self._url)
            except (AttributeError, tk.TclError):
                target = None
        if self._text_host is not None:
            try:
                self._text_host.pack_forget()
            except tk.TclError:
                pass
        self._mode = "pdf"
        pane = self._pane
        if pane is not None:
            try:
                pane.pack(fill="both", expand=True)
                pane.take_focus()
            except tk.TclError:
                pass
        self._sync_bar()
        if target is not None:
            page, y_pt = target
            self.scroll_to_page(page, y_pt)

    # ------------------------------------------------------------------
    # The case's details, in a column along the window's right-hand side
    # ------------------------------------------------------------------

    _DETAILS_RULE_W = 1   # the hairline between the pages and the panel
    # How far left of the desktop's left-hand edge a window's inside may start
    # and still count as on that desktop — the frame of a window pushed
    # against the edge, as the case window allows for it.
    _DETAILS_SLACK = 16

    def _details_shortcut(self, event=None):
        """The bare "s" key, over the pages as much as over the text: show
        this case's details beside them, or put them away again.  Left to the
        keyboard while a field that takes typing has it."""
        try:
            focused = self._win.focus_get()
        except (KeyError, tk.TclError):
            focused = None
        if widget_accepts_typing(focused):
            return None
        self.toggle_details()
        return "break"

    def details_showing(self) -> bool:
        """Whether the details panel is open in this window."""
        return self._details_open and self._details_side is not None

    def toggle_details(self) -> None:
        """The panel's switch — the "s" key, the strip's panel icon, and Case
        Details on the strip's right-click menu."""
        if self.details_showing():
            self._hide_details()
        else:
            self._open_details()

    def _details_label(self) -> str:
        """What the switch does now — the icon's tip and, with a tab for the
        spaces, the right-click menu's entry."""
        return ("Hide Case Details   s" if self.details_showing()
                else "Case Details   s")

    def _mark_details_btn(self, showing: bool) -> None:
        """Fill in the panel icon's column while the panel is up, and empty it
        again as the panel goes, whichever way it went — so the icon says
        which a click will do."""
        try:
            self._details_btn.configure(image=self._strip_icons[
                "panel_showing" if showing else "panel"])
        except tk.TclError:
            pass

    def _place_details_btn(self) -> None:
        """Put the panel icon on the strip only where there is a case to have
        details of — like T, it comes off rather than sit there refusing to
        work — and back in the strip's last place when there is one again."""
        btn = self._details_btn
        try:
            if not self.has_text_side():
                btn.pack_forget()
            elif not btn.winfo_manager():
                # Ahead of everything else on the strip: the first packed from
                # the right is the one at the very end.
                packed = self._bar.pack_slaves()
                ahead = {"before": packed[0]} if packed else {}
                btn.pack(side="right", padx=(4, 8), pady=4, **ahead)
        except tk.TclError:
            pass

    def _open_details(self) -> None:
        """Show the panel, building it the first time it is asked for.

        The details are the opinion's to give, so the reader is built for them
        — the same one the T button shows, and by then usually already
        fetched.  A case whose text has not arrived says so on the strip and
        leaves the key to be pressed again; a document with no text side at
        all (the Statutes at Large, an English report) has no case details to
        show and stays as it is.

        The panel opens inside this window, in a column along its right-hand
        side, and the window grows by that column's width to hold it: the
        pages — or the text — keep exactly the room they had, so nothing on
        them is re-fitted, re-wrapped or re-rendered.  Their width is held
        while the window grows and the column is packed into the room it
        made, since Tk lays the two changes out in separate passes and the
        window manager answers a resize in its own time.  Only a window with
        no room to grow — maximized, or as wide as the desktop already —
        gives the panel its width out of the pages instead."""
        if self.details_showing():
            return
        side = self._details_side
        if side is None:
            if not self.has_text_side():
                return
            reader = self._build_reader()
            if reader is None:
                self._flash("Case details not ready")
                return
            try:
                side = self._details_column(reader)
            except Exception as exc:
                print(f"[pdf-window] the details panel could not open: {exc}")
                return
            self._details_side = side
        self._details_open = True
        self._mark_details_btn(True)
        try:
            self._win.update_idletasks()
        except tk.TclError:
            pass
        width = self._details_width() + self._DETAILS_RULE_W
        grow = self._details_growth(width)
        if grow is not None and self._pin_body_width():
            spec, shift = grow
            try:
                self._win.geometry(spec)
            except tk.TclError:
                self._unpin_body_width()
                grow = None
        else:
            grow = None
        if grow is None:
            # Nowhere to grow (or pages not laid out yet, with no width to
            # keep): the panel takes its width from the pages.
            self._pack_details(True)
            return
        self._details_grew = (width, shift, spec)
        self._details_resize_target = int(spec.split("x", 1)[0])

        def made_room() -> None:
            if self._details_open:     # not put away again meanwhile
                self._pack_details(True)
            self._unpin_body_width()

        self._when_resized(made_room)

    def _hide_details(self) -> None:
        """Put the panel away — unpacked, not destroyed, so bringing it back
        costs neither a rebuild nor a second lookup — and give back what the
        window grew by to hold it: the column's width, and the step left it
        took to keep the panel in view, unless it has been moved since.  The
        pages' width is held across it, as it was on the way in."""
        was_open = self._details_open
        self._details_open = False
        self._mark_details_btn(False)
        if not was_open:
            return None
        grew, self._details_grew = self._details_grew, None
        try:
            self._win.update_idletasks()
        except tk.TclError:
            pass
        spec = self._details_shrink(grew) if grew is not None else None
        held = spec is not None and self._pin_body_width()
        # Unpacked before the window shrinks: the other way round the pages
        # would be squeezed into what is left beside the panel.
        self._pack_details(False)
        if spec is not None:
            try:
                self._win.geometry(spec)
            except tk.TclError:
                spec = None
        if spec is None:
            if held:
                self._unpin_body_width()
            return None
        self._details_resize_target = int(spec.split("x", 1)[0])
        self._when_resized(self._unpin_body_width)
        return None

    def _details_column(self, reader):
        """The column holding this case's details panel, along the window's
        right-hand side behind a hairline, built by the opinion that owns
        them: it opens on the case's own details and, for a Supreme Court
        case, offers the docket behind them (see
        ``_ScholarTextWindow._details_panel``).  Built once, and not packed
        here — _open_details says when it stands in the window."""
        side = ttk.Frame(self._win)
        rule = tk.Frame(side, width=self._DETAILS_RULE_W, bg=UI["border"])
        rule.pack(side="left", fill="y")
        host = ttk.Frame(side)
        host.pack(side="left", fill="both", expand=True)
        # A chromeless reader builds no panel of its own — it has neither the
        # checkbox nor the key for one — so this is the panel, and it is built
        # here, in this window.
        reader._details_host = host
        reader._details_views = reader._SCAN_DETAILS_VIEWS
        reader._details_panel().pack(fill="both", expand=True)
        reader._details_on = True
        try:
            reader._details_var.set(True)
        except (AttributeError, tk.TclError):
            pass
        reader._refresh_details_view()
        # Esc with the panel in hand puts it away, as it did the window the
        # panel used to stand in; "s" and the close keys are the window's.
        bind_recursive(side, "<Escape>",
                       lambda _e: self._hide_details() or "break")
        return side

    def _pack_details(self, on: bool) -> None:
        """Stand the details column against the window's right-hand edge,
        beside the pages, or take it out again.  While it is in, the window
        will not be made narrower than the pages' least width beside it."""
        side = self._details_side
        if side is None:
            return
        try:
            if on:
                side.pack(side="right", fill="y", before=self._body)
                self._win.minsize(self._MIN_W + self._details_width()
                                  + self._DETAILS_RULE_W, self._MIN_H)
            else:
                side.pack_forget()
                self._win.minsize(self._MIN_W, self._MIN_H)
        except tk.TclError:
            pass

    def _details_width(self) -> int:
        """The panel's own width — the column it is given in a case window."""
        width = getattr(self._reader, "_details_panel_w", 0)
        return int(width) if width else DETAILS_PANEL_W

    def _pin_body_width(self) -> bool:
        """Hold the pages at the width they have now, so the two-step layout
        of opening or closing the panel cannot re-fit them in between.  False
        where they are not laid out yet, with nothing to hold."""
        body = self._body
        try:
            width = body.winfo_width()
            if width <= 1:
                return False
            body.configure(width=width)
            body.pack_propagate(False)
            body.pack_configure(expand=False)
        except tk.TclError:
            return False
        return True

    def _unpin_body_width(self) -> None:
        """Let the pages follow the window's width again.  Their share is what
        they were held at — the window changed by exactly the panel's column
        — so this changes nothing on screen."""
        body = self._body
        try:
            body.pack_propagate(True)
            body.pack_configure(expand=True)
            body.configure(width=0)    # back to taking what pack gives it
        except tk.TclError:
            pass

    def _details_growth(self, width: int) -> "Optional[tuple[str, int]]":
        """The geometry giving this window *width* more on its right, and how
        far it stepped left for it — or None where there is no room to grow:
        a maximized window, or one the desktop could not hold with the panel
        beside it.

        The window grows to the right.  Where that would run past the
        desktop's right-hand edge — the panel opening out of sight — the
        window steps left, just far enough to keep it in view; the pages move
        with it, whole and unchanged.  A window on a screen work_area does
        not describe (a second monitor it cannot see) simply grows.  The
        window manager's own geometry string is kept to, as the case window
        keeps to it: one rebuilt from winfo_x/y drifts by the title bar."""
        win = self._win
        if window_zoomed(win):
            return None
        try:
            spec = str(win.wm_geometry())
            current = win.winfo_width()
            rootx = win.winfo_rootx()
        except (AttributeError, tk.TclError):
            return None
        match = WM_GEOMETRY_RE.match(spec)
        if not match or current <= 1:
            return None
        new_width = current + width
        x, y = match.group(3), match.group(4)
        shift = 0
        left, _top, work_w, _work_h = work_area(win)
        if left - self._DETAILS_SLACK <= rootx < left + work_w:
            if new_width > work_w:
                return None
            shift = max(0, rootx + new_width - (left + work_w))
            if shift and x.startswith("+"):
                x = f"+{int(x[1:]) - shift}"
            else:
                shift = 0
        return f"{new_width}x{match.group(2)}{x}{y}", shift

    def _details_shrink(self, grew: tuple) -> "Optional[str]":
        """The geometry giving back what _details_growth gave: the column's
        width and, where the window stepped left for it and is still where it
        was put, the step.  None for a window maximized since, which has
        nothing to give back until it is restored."""
        width, shift, put = grew
        win = self._win
        if window_zoomed(win):
            return None
        try:
            spec = str(win.wm_geometry())
            current = win.winfo_width()
        except (AttributeError, tk.TclError):
            return None
        match = WM_GEOMETRY_RE.match(spec)
        if not match or current <= 1:
            return None
        x, y = match.group(3), match.group(4)
        placed = WM_GEOMETRY_RE.match(put)
        if (shift and placed is not None and x.startswith("+")
                and (x, y) == (placed.group(3), placed.group(4))):
            x = f"+{int(x[1:]) + shift}"
        return f"{max(self._MIN_W, current - width)}x{match.group(2)}{x}{y}"

    def _when_resized(self, done, tries: int = 20, step_ms: int = 15) -> None:
        """Run *done* once the window has taken the width last asked for — or
        after a moment, should the window manager decline to give it.

        A new window size is recorded before its children are laid out again,
        and the re-layout is only queued; packing the panel in between would
        have it share out the *old* width.  So the pending layout is flushed
        first — safe here, because the pages' width is held across it."""
        target = self._details_resize_target

        def finish() -> None:
            try:
                self._win.update_idletasks()
            except tk.TclError:
                pass
            done()

        def check(n: int = 0) -> None:
            try:
                landed = (target is None
                          or abs(self._win.winfo_width() - target) <= 2)
            except tk.TclError:
                return
            if landed or n >= tries:
                finish()
                return
            try:
                self._win.after(step_ms, check, n + 1)
            except tk.TclError:
                pass

        try:
            self._win.after(1, check)
        except tk.TclError:
            finish()

    def _sync_bar(self) -> None:
        """Point the strip at whichever surface is showing: T becomes P, Fit
        gives its place to the Copy styles, and the scale reads out in the
        units the surface uses — a zoom percentage, or a type size.

        A scan with no text behind it loses the switch itself: there is
        nothing for it to switch to — nor a case to have details of, so the
        side panel's switch goes too.  A case whose scan is still being looked
        for keeps its switch, greyed, so the reader can see that the pages are
        coming (or that there are none) rather than wondering where the button
        went."""
        text = self.showing_text() or not self.has_scan()
        going, coming = ((self._fit_btn, self._copy_btn) if text
                         else (self._copy_btn, self._fit_btn))
        try:
            going.pack_forget()
            coming.pack(side="left", padx=(6, 0), pady=4,
                        before=self._zoom_label)
            if self.has_text_side():
                self._mode_btn.configure(
                    text="P" if text else "T",
                    state="normal" if self.has_scan() else "disabled")
                self._mode_btn.pack(side="left", padx=(6, 0), pady=4,
                                    before=coming)
            else:
                self._mode_btn.pack_forget()
            if text and self.has_text_side():
                self._reload_btn.pack(side="left", padx=(4, 0), pady=4,
                                      before=coming)
            else:
                self._reload_btn.pack_forget()
        except tk.TclError:
            pass
        self._sync_reload_btn()
        self._place_details_btn()
        self._refresh_scale()

    def _scholar_text_waiting(self) -> bool:
        """Whether the opinion on screen is another source's while Google
        Scholar's copy of it has come since — what the reload button is for."""
        reader = self._reader
        return bool(self.showing_text() and reader is not None
                    and getattr(reader, "_mode", "") == "courtlistener"
                    and getattr(reader, "_scholar_url", "")
                    and getattr(reader, "_scholar_text", ""))

    def _sync_reload_btn(self) -> None:
        ready = self._scholar_text_waiting()
        try:
            self._reload_btn.configure(
                state="normal" if ready else "disabled",
                image=self._strip_icons["reload" if ready else "reload_off"])
        except tk.TclError:
            pass

    def _reload_button_tip(self) -> str:
        if self._scholar_text_waiting():
            return "Reload with Google Scholar's text, at the same place"
        if getattr(self._reader, "_mode", "") == "scholar":
            return "Showing Google Scholar's text"
        return "Google Scholar's text has not arrived"

    def scholar_text_arrived(self) -> None:
        """Google Scholar's copy of the opinion has been handed to the reader
        here, which shows another source's: the reload button lights up."""
        if self.alive():
            self._sync_reload_btn()

    def _reload_text(self) -> None:
        """The reload button: Google Scholar's text in place of the other
        source's, scrolled to the passage that was being read."""
        if not self._scholar_text_waiting():
            return
        try:
            shown = self._reader.show_scholar_in_place()
        except (AttributeError, tk.TclError) as exc:
            print(f"[pdf-window] reloading with Scholar's text failed: {exc}")
            shown = False
        self._sync_reload_btn()
        if shown:
            self._flash("Google Scholar's text")

    def _refresh_scale(self) -> None:
        """Restate the strip's scale readout for the surface now showing."""
        if self._flash_after is not None:
            return          # a message is on the label; it restores this itself
        if self.showing_text():
            size = getattr(self._reader, "_base_size", 0)
            self._zoom_var.set(f"{int(size)} pt" if size else "")
            return
        pane = self._pane
        if pane is not None:
            try:
                self._zoom_var.set(f"{pane.zoom_percent()}%")
            except tk.TclError:
                pass

    def _flash(self, message: str, ms: int = 2500) -> None:
        """Say something on the strip where the scale is, then put it back.
        The window has no status line, and does not want one for this."""
        self._zoom_var.set(message)
        if self._flash_after is not None:
            try:
                self._win.after_cancel(self._flash_after)
            except (tk.TclError, ValueError):
                pass
            self._flash_after = None

        def restore() -> None:
            self._flash_after = None
            if self.alive():
                self._refresh_scale()

        try:
            self._flash_after = self._win.after(ms, restore)
        except tk.TclError:
            self._flash_after = None

    def _post_copy_menu(self) -> None:
        """The Copy styles, under the button that replaces Fit in text mode —
        the same menu the case window carries on its menu bar."""
        reader = self._reader
        menu = build_copy_menu(self._win, reader)
        if menu is None:
            return
        btn = self._copy_btn
        try:
            menu.tk_popup(btn.winfo_rootx(),
                          btn.winfo_rooty() + btn.winfo_height())
        finally:
            menu.grab_release()

    # ------------------------------------------------------------------
    # Scale, find, scrolling — routed to whichever surface is showing
    # ------------------------------------------------------------------

    def _bigger(self) -> None:
        self._rescale(+1)

    def _smaller(self) -> None:
        self._rescale(-1)

    def _reset_scale(self) -> None:
        self._rescale(0)

    def _rescale(self, delta: int) -> None:
        """−/+ (and Ctrl-−/+/0): the page's zoom on the scan, the opinion's
        type size on the text.  0 fits the page / restores the default size."""
        if self.showing_text():
            try:
                self._reader._zoom(delta)
            except (AttributeError, tk.TclError):
                return
            self._refresh_scale()
            return
        self.zoom(delta)

    def _scroll_key(self, direction: int):
        surface = self._reader if self.showing_text() else self._pane
        if surface is None:
            return False
        try:
            if self.showing_text():
                return surface._scroll_reader(direction)
            return surface.scroll_key(direction)
        except (AttributeError, tk.TclError):
            return False

    def _page_key(self, direction: int):
        """Left and Right turn the pages of the scan.  On the opinion text
        they are nobody's but the reader's."""
        if self.showing_text():
            return False
        pane = self._pane
        if pane is None:
            return False
        try:
            return pane.turn_page(direction)
        except (AttributeError, tk.TclError):
            return False

    def _find_open(self):
        """The find key, on whichever surface is showing — and pressed again
        on an open find bar, it puts it away."""
        if self.showing_text():
            try:
                return self._reader._find_open()
            except (AttributeError, tk.TclError):
                return None
        pane = self._pane
        if pane is None or not pane.has_find():
            return None
        return pane._toggle_find()

    def _find_step(self, direction: int):
        surface = self._reader if self.showing_text() else self._pane
        if surface is None:
            return None
        try:
            return surface._find_step(direction)
        except (AttributeError, tk.TclError):
            return None

    # ------------------------------------------------------------------
    # Zoom, focus, lifecycle
    # ------------------------------------------------------------------

    def _show_zoom(self, percent: int) -> None:
        """Keep the strip's percentage current — the pane reports every change,
        so Ctrl-wheel over the page shows up here as well as the buttons do."""
        if self.showing_text() or self._flash_after is not None:
            return      # the strip is saying something else just now
        self._zoom_var.set(f"{int(percent)}%")

    def zoom(self, delta: int) -> None:
        """Zoom in (+1), out (-1), or back to fit-to-window (0)."""
        pane = self._pane
        if pane is None:
            return
        try:
            pane.zoom(delta)
        except tk.TclError:
            pass

    def alive(self) -> bool:
        try:
            return bool(self._win.winfo_exists())
        except (AttributeError, tk.TclError):
            return False

    def surface(self) -> None:
        """Bring the viewer forward — a re-click on PDF should show the page
        even when the window is behind the reader or minimized."""
        if not self.alive():
            return
        try:
            self._win.deiconify()
            self._win.lift()
            self._win.focus_force()
        except tk.TclError:
            return
        if sys.platform == "win32" and self._app is not None:
            forcer = getattr(self._app, "_win_force_foreground", None)
            if forcer is not None:
                forcer(self._win)

    def close(self) -> None:
        if self._closing:
            return
        self._closing = True
        try:
            self._win.destroy()
        except tk.TclError:
            pass

    def _on_destroy(self, event) -> None:
        # Toplevel bindings fire for descendants too; only the window closing
        # means the viewer is gone.
        if getattr(event, "widget", None) is not self._win:
            return
        self._closing = True
        self._pane = None
        self._text_host = self._reader = None
        self._details_side = None   # a child of this window; already gone
        self._details_open = False
        self._flash_after = None
        if self._on_close is not None:
            try:
                self._on_close(self)
            except Exception as exc:
                print(f"[pdf-window] close handler failed: {exc}")

    # ------------------------------------------------------------------
    # Save / Print — delegated to the reader that opened this window, which
    # knows the Bluebook filename and the redaction handling for the scan.
    # On the opinion text the same two buttons do what the case window's own
    # Export menu does with it: save as RTF, print by typesetting with LaTeX.
    # ------------------------------------------------------------------

    def _save_label(self) -> str:
        return (f"Save as Rich Text…   {ACCEL}+S" if self.showing_text()
                else f"Save PDF As…   {ACCEL}+S")

    def _print_label(self) -> str:
        return (f"Print — typeset with LaTeX…   {ACCEL}+P"
                if self.showing_text() else f"Print…   {ACCEL}+P")

    def _save(self) -> None:
        if self.showing_text():
            try:
                self._reader._export_rtf()
            except (AttributeError, tk.TclError) as exc:
                print(f"[pdf-window] exporting the text failed: {exc}")
            return
        if self._on_save is not None:
            # Its own pane, as with printing: what is saved is the rendering
            # this window is showing, not the scan as it arrived.
            self._on_save(self._pane)

    def _print(self) -> None:
        if self.showing_text():
            try:
                self._reader._print_text()
            except (AttributeError, tk.TclError) as exc:
                print(f"[pdf-window] typesetting the text failed: {exc}")
            return
        if self._on_print is not None:
            self._on_print(self._pane)
