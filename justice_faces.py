"""The Justices of one side of a vote, as the side panel shows them: each one's
picture from Oyez in a ring of the side's color, over the name and the kind of
opinion written.

They stand in the panel's text like words, so they wrap to its width and
scroll with it.  A picture not yet downloaded is the name's first letter until
it comes."""

from __future__ import annotations

import queue
import threading
import tkinter as tk
from concurrent.futures import ThreadPoolExecutor

import oyez
from page_images import dispose_photo, make_safe_photo
from part_rail import PDF_PART_COLORS, wash_hex
from reader_keys import forward_wheel

#: How wide a picture is, before the screen's density is allowed for.
SIZE = 46
#: How often the pictures downloaded are looked for, in ms.
_POLL_MS = 80
#: Drawn this much larger and brought down, for a smooth edge.
_FINER = 4


def face_image(path: str, letter: str, color: str, size: int,
               background: str):
    """The picture at *path* cut to a disc *size* pixels across and ringed in
    *color*; *letter* in its place where *path* is ""."""
    from PIL import Image, ImageDraw, ImageFont, ImageOps

    big = size * _FINER
    disc = Image.new("RGBA", (big, big), wash_hex(color, .85))
    if path:
        with Image.open(path) as picture:
            picture = ImageOps.fit(picture.convert("RGBA"), (big, big))
        disc.alpha_composite(picture)
    else:
        ImageDraw.Draw(disc).text(
            (big / 2, big / 2), letter, fill=color, anchor="mm",
            font=ImageFont.load_default(big * .45))
    mask = Image.new("L", (big, big), 0)
    ImageDraw.Draw(mask).ellipse((0, 0, big - 1, big - 1), fill=255)
    ImageDraw.Draw(disc).ellipse((0, 0, big - 1, big - 1), outline=color,
                                 width=2 * _FINER)
    out = Image.new("RGB", (big, big), background)
    out.paste(disc, (0, 0), mask)
    return out.resize((size, size), Image.LANCZOS)


class JusticeFaces:
    """Writes Justices into *text*, a ``tk.Text``."""

    def __init__(self, text: tk.Text, name_font, role_font,
                 scale: float = 1.0) -> None:
        self._text = text
        self._fonts = name_font, role_font
        self._size = round(SIZE * scale)
        self._shown: list = []      # (label, justice, color)
        self._photos: dict = {}     # label -> its picture
        self._come: queue.Queue = queue.Queue()
        self._turn = 0              # which filling of the panel this is

    def clear(self) -> None:
        """The panel is being emptied, and its labels with it."""
        self._turn += 1
        self._shown.clear()
        for photo in self._photos.values():
            dispose_photo(photo)
        self._photos.clear()

    def add(self, justices: list, side: str) -> bool:
        """Write *justices* at the end of the text, ringed in the color of
        *side* (see ``PDF_PART_COLORS``); False where there is no Pillow to
        draw them with."""
        try:
            import PIL.ImageTk  # noqa: F401
        except ImportError:
            return False
        if not self._shown:
            # Once the whole panel is written.
            self._text.after_idle(self._fetch, self._turn)
        for justice in justices:
            self._text.window_create(
                "end", window=self._face(justice, PDF_PART_COLORS[side]),
                padx=1, pady=3, align="top")
        self._text.insert("end", "\n")
        return True

    def _face(self, justice, color: str) -> tk.Frame:
        paper = self._text.cget("background")
        name_font, role_font = self._fonts
        face = tk.Frame(self._text, background=paper)
        picture = tk.Label(face, background=paper, borderwidth=0)
        # No narrower than a longish name, so that the faces stand in columns.
        name = tk.Label(face, text=justice.last, font=name_font, width=8,
                        background=paper, borderwidth=0, pady=0)
        # "majority" under a Justice in the majority would say nothing.
        role = tk.Label(
            face, text="opinion" if justice.wrote == "majority"
            else justice.wrote, font=role_font, background=paper,
            borderwidth=0, pady=0, foreground=PDF_PART_COLORS.get(
                justice.wrote, PDF_PART_COLORS["majority"]))
        for widget in (face, picture, name, role):
            if widget is not face:
                widget.pack()
            forward_wheel(widget, self._text)
        self._shown.append((picture, justice, color))
        self._draw(picture, justice, color, "")
        return face

    def _draw(self, label, justice, color: str, path: str) -> None:
        try:
            image = face_image(path, justice.last[:1], color, self._size,
                               self._text.cget("background"))
        except Exception as exc:        # not a picture after all
            print(f"[faces] {justice.name}: {exc}")
            return
        photo = make_safe_photo(image)
        label.configure(image=photo)
        old = self._photos.pop(label, None)
        if old is not None:
            dispose_photo(old)
        self._photos[label] = photo

    # -- the pictures --------------------------------------------------------

    def _fetch(self, turn: int) -> None:
        if turn != self._turn or not self._text.winfo_exists():
            return
        urls = {justice.portrait for _l, justice, _c in self._shown
                if justice.portrait}
        if not urls:
            return
        come = self._come = queue.Queue()

        def run() -> None:
            with ThreadPoolExecutor(4) as pool:
                for url in urls:
                    pool.submit(lambda url=url: come.put(
                        (url, oyez.portrait_file(url))))

        threading.Thread(target=run, daemon=True).start()
        self._text.after(_POLL_MS, self._take, turn, len(urls))

    def _take(self, turn: int, waiting: int) -> None:
        """Put up the pictures that have come, on the Tk thread."""
        if turn != self._turn or not self._text.winfo_exists():
            return
        while True:
            try:
                url, path = self._come.get_nowait()
            except queue.Empty:
                break
            waiting -= 1
            if path:
                for label, justice, color in self._shown:
                    if justice.portrait == url:
                        self._draw(label, justice, color, path)
        if waiting > 0:
            self._text.after(_POLL_MS, self._take, turn, waiting)
