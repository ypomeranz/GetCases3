"""What a reader window shows over its text for a moment: a footnote under the
pointer, and what a copy has just put on the clipboard."""

from __future__ import annotations

import tkinter as tk
from typing import Callable, Optional

from rtf_output import elide_preview_runs, rtf_preview_runs
from widgets import UI, work_area

_PREVIEW_MAX_LINES = 9
_PREVIEW_WIDTH_CHARS = 46
_PREVIEW_DWELL_MS = 5000

class FootnoteTip:
    """The footnote whose marker in *text* the pointer is on.  ``face()``
    answers the body type's ``(family, size)``."""

    def __init__(self, text: tk.Text, face: Callable) -> None:
        self._text = text
        self._face = face
        self._tip: Optional[tk.Toplevel] = None

    def show(self, event, note: str) -> None:
        """Pop up *note* next to the hovered marker."""
        if not note:
            return
        self.hide()
        family, size = self._face()
        tip = tk.Toplevel(self._text)
        tip.wm_overrideredirect(True)
        try:
            tip.attributes("-topmost", True)
        except tk.TclError:
            pass
        tk.Label(
            tip, text=note, justify="left", wraplength=460,
            background=UI["window"], foreground=UI["text"], borderwidth=0,
            highlightthickness=1, highlightbackground=UI["float_border"],
            font=(family, max(size - 2, 8)),
            padx=8, pady=5,
        ).pack()
        tip.wm_geometry(f"+{event.x_root + 14}+{event.y_root + 18}")
        self._tip = tip

    def hide(self) -> None:
        if self._tip is not None:
            self._tip.destroy()
            self._tip = None


class CopyPreview:
    """What a copy actually put on the clipboard, shown for a few seconds in a
    corner of *text* while *enabled* is on.

    A footnote tip interrupts to answer a question the reader asked by
    pointing at something; this one reports on an action already taken, so it
    keeps out of the text entirely, never takes focus, and leaves on its own.
    ``face()`` answers the body type's ``(family, size)``."""

    def __init__(self, text: tk.Text, enabled: tk.Variable,
                 face: Callable) -> None:
        self._text = text
        self._enabled = enabled
        self._face = face
        self._card: Optional[tk.Toplevel] = None
        self._after: Optional[str] = None
        self._bound = False

    def show(self, rtf: str, caption: str) -> None:
        """Show, for a moment, how the text just copied will arrive.

        *rtf* is the very document handed to the clipboard, so what appears
        here is the copy itself — quotation marks flipped, footnote markers
        dropped, citation appended — rather than the passage as it sits on
        screen.
        """
        if not self._enabled.get():
            return
        self.hide()
        try:
            runs = rtf_preview_runs(rtf)
        except Exception as exc:            # a preview is never worth a crash
            print(f"[copy] preview could not read the RTF: {exc}")
            return
        if not runs:
            return
        head, tail, elided = elide_preview_runs(runs)
        family, base = self._face()

        try:
            tip = tk.Toplevel(self._text)
            tip.wm_overrideredirect(True)
            tip.configure(bg=UI["border"])
        except tk.TclError:
            return
        for attempt in (("-topmost", True), ("-alpha", 0.97)):
            try:
                tip.attributes(*attempt)
            except tk.TclError:
                pass

        frame = tk.Frame(tip, bg=UI["window"])
        frame.pack(padx=1, pady=1)          # the 1px border is the Toplevel bg
        tk.Label(
            frame, text=caption, anchor="w", justify="left",
            bg=UI["window"], fg=UI["muted"],
            font=(family, max(base - 4, 7)),
            padx=12, pady=0,
        ).pack(fill="x", pady=(8, 2))

        size = max(base - 3, 8)
        body = tk.Text(
            frame, width=_PREVIEW_WIDTH_CHARS, height=1, wrap="word",
            bg=UI["window"], fg=UI["text"], relief="flat",
            highlightthickness=0, borderwidth=0, padx=12, pady=0,
            cursor="arrow", spacing1=1, spacing3=2,
            font=(family, size),
        )
        body.pack(fill="both", padx=0, pady=(0, 9))
        self._configure_tags(body, family, size)
        self._insert_runs(body, head)
        if elided:
            body.insert("end", "\n … \n", ("elision",))
            self._insert_runs(body, tail)
        body.config(state="disabled")

        # Height the box to its content, within the cap.
        body.update_idletasks()
        try:
            lines = int(body.count("1.0", "end-1c", "displaylines")[0]) + 1
        except (tk.TclError, TypeError, IndexError):
            lines = _PREVIEW_MAX_LINES
        body.config(height=max(1, min(lines, _PREVIEW_MAX_LINES)))

        self._card = tip
        self._place(tip)
        self._bind_dismissal()
        self._after = self._text.after(_PREVIEW_DWELL_MS, self.hide)

    def _bind_dismissal(self) -> None:
        """Let the reader's next action clear the preview.

        Bound once for the window's life rather than per preview: ``add="+"``
        stacks a fresh handler on every call, and Tk has no dependable way to
        remove just one of them again, so re-binding each copy would leave the
        text widget carrying a handler per copy the reader had ever made.
        """
        if self._bound:
            return
        for seq in ("<Button-1>", "<Key>", "<MouseWheel>", "<Button-4>",
                    "<Button-5>", "<Configure>"):
            try:
                self._text.bind(seq, self._dismiss, add="+")
            except tk.TclError:
                return
        self._bound = True

    def _configure_tags(self, body: tk.Text, fam: str, size: int) -> None:
        """Give the preview widget one tag per style the RTF reader reports."""
        body.tag_configure("italic", font=(fam, size, "italic"))
        body.tag_configure("bold", font=(fam, size, "bold"))
        body.tag_configure("italic bold", font=(fam, size, "bold italic"))
        body.tag_configure("underline", underline=True)
        body.tag_configure("small", font=(fam, max(size - 2, 6)))
        body.tag_configure(
            "super", font=(fam, max(size - 3, 6)), offset=max(size // 3, 2))
        body.tag_configure("center", justify="center")
        body.tag_configure("indent", lmargin1=18, lmargin2=18, rmargin=18)
        body.tag_configure("pagenum", foreground=UI["muted"])
        body.tag_configure(
            "elision", foreground=UI["muted"], justify="center")

    @staticmethod
    def _insert_runs(body: tk.Text, runs) -> None:
        """Write the runs into the preview, mapping styles onto its tags.

        Bold and italic together need their own font, so the pair is applied
        as one tag rather than two that would each overwrite the other.
        """
        for text, styles in runs:
            names = set(styles)
            if {"italic", "bold"} <= names:
                names -= {"italic", "bold"}
                names.add("italic bold")
            body.insert("end", text, tuple(sorted(names)))

    def _place(self, tip: tk.Toplevel) -> None:
        """Sit the card in the bottom-right of the reading area, inside the
        screen.  Away from the top-left where the prose and the reader's own
        selection are, and clear of the status line under the text."""
        tip.update_idletasks()
        w, h = tip.winfo_reqwidth(), tip.winfo_reqheight()
        txt = self._text
        margin = 18
        x = txt.winfo_rootx() + txt.winfo_width() - w - margin
        y = txt.winfo_rooty() + txt.winfo_height() - h - margin
        try:
            left, top, area_w, area_h = work_area(tip)
        except Exception:
            left, top = 0, 0
            area_w, area_h = tip.winfo_screenwidth(), tip.winfo_screenheight()
        x = max(left + 4, min(x, left + area_w - w - 4))
        y = max(top + 4, min(y, top + area_h - h - 4))
        tip.wm_geometry(f"+{int(x)}+{int(y)}")

    def _dismiss(self, _event=None):
        """Bound to the reader's next action; never swallows that action."""
        self.hide()
        return None

    def hide(self) -> None:
        if self._after is not None:
            try:
                self._text.after_cancel(self._after)
            except (tk.TclError, ValueError):
                pass
            self._after = None
        if self._card is not None:
            try:
                self._card.destroy()
            except tk.TclError:
                pass
            self._card = None
