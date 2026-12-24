"""Download PDF, on the main window: the scan of a case saved to a file, or
its text where there is no scan."""

from __future__ import annotations

import os
import threading
from tkinter import filedialog, messagebox
from typing import Callable

import case_text
import open_links
import pdf_fetch
from scan_names import build_default_filename


def download(app, item: dict,
             busy: Callable = lambda _on: None) -> None:
    """Save the scan of the case that the CourtListener result *item*
    records, where the reader says.  *busy* hears whether that is under way,
    on the Tk thread."""
    path = filedialog.asksaveasfilename(
        defaultextension=".pdf",
        filetypes=[("PDF files", "*.pdf"), ("All files", "*.*")],
        initialfile=f"{build_default_filename(item)}.pdf",
        title="Save Opinion PDF")
    if not path:
        return
    client = app.get_client()
    if client is None:
        return
    app.say_status("Resolving PDF URL…")
    busy(True)

    def say(text: str) -> None:
        app.post_root(app.say_status, text)

    def run() -> None:
        try:
            url = app.find_scan(client, item)
            print(f"[download] {item.get('cluster_id') or item.get('id')}: "
                  f"{url or 'no scan'}")
            if url:
                say(f"Downloading… {url}")
                _save_scan(client, url, path)
                app.post_root(_offer_to_open, app, path, "Download Complete",
                              f"PDF saved to:\n{path}")
                return
            say("No PDF found — fetching opinion text from CourtListener…")
            saved = _save_text(client, item, path)
            if not saved:
                raise LookupError(
                    "No downloadable PDF or text found for this opinion.")
            app.post_root(
                _offer_to_open, app, saved, "Text Saved",
                f"No PDF was available.\nOpinion text saved to:\n{saved}")
        except Exception as exc:
            app.post_root(_failed, app, str(exc))
        finally:
            app.post_root(busy, False)

    threading.Thread(target=run, daemon=True).start()


def _save_scan(client, url: str, path: str) -> None:
    fetched = pdf_fetch.fetch_pdf_bytes(url, client=client, timeout=60)
    if fetched is None:
        raise ValueError("The source returned something that isn't a PDF.")
    with open(path, "wb") as file:
        file.write(fetched[0])


def _save_text(client, item: dict, path: str) -> str:
    """Save CourtListener's text of the case beside where its scan was to go,
    and return where; "" when it has none."""
    if not (item.get("cluster_id") or item.get("id")):
        return ""
    text = case_text.assemble_case_text(client, item)
    if not text.strip():
        return ""
    path = os.path.splitext(path)[0] + ".txt"
    with open(path, "w", encoding="utf-8") as file:
        file.write(text)
    return path


def _offer_to_open(app, path: str, title: str, done: str) -> None:
    app.say_status(f"Saved: {path}")
    if messagebox.askyesno(title, f"{done}\n\nOpen it now?"):
        open_links.open_file(path)


def _failed(app, why: str) -> None:
    app.say_status(f"Error: {why}")
    messagebox.showerror("Download Failed", why)
