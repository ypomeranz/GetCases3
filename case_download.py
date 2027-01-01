"""Download PDF, on the main window: the scan of a case saved to a file, or
its text where there is no scan."""

from __future__ import annotations

import threading
from tkinter import filedialog, messagebox
from typing import Callable

import case_citation
import case_text
import open_links
import pdf_fetch
from case_facts import read_facts
from scan_names import build_default_filename, scan_citation_item


def download(app, item: dict,
             busy: Callable = lambda _on: None) -> None:
    """Save the scan of the case that the CourtListener result *item*
    records, where the reader says.  It is found first, for the name offered
    to be by the report it is of.  *busy* hears whether that is under way, on
    the Tk thread."""
    client = app.get_client()
    if client is None:
        return
    app.say_status("Resolving PDF URL…")
    busy(True)

    def say(text: str) -> None:
        app.post_root(app.say_status, text)

    def in_background(work: Callable) -> None:
        def run() -> None:
            try:
                work()
            except Exception as exc:
                app.post_root(_failed, app, str(exc))
                app.post_root(busy, False)

        threading.Thread(target=run, daemon=True).start()

    def find() -> None:
        url = app.find_scan(client, item)
        print(f"[download] {item.get('cluster_id') or item.get('id')}: "
              f"{url or 'no scan'}")
        if url:
            app.post_root(ask, scan_citation_item(item, url),
                          lambda path: save_scan(url, path))
            return
        say("No PDF found — fetching opinion text from CourtListener…")
        text, named = _text_of(client, item)
        if not text:
            raise LookupError(
                "No downloadable PDF or text found for this opinion.")
        app.post_root(ask, named, lambda path: save_text(text, path), ".txt")

    def ask(named: dict, save: Callable, ending: str = ".pdf") -> None:
        kind = "PDF" if ending == ".pdf" else "Text"
        path = filedialog.asksaveasfilename(
            defaultextension=ending,
            filetypes=[(f"{kind} files", f"*{ending}"), ("All files", "*.*")],
            initialfile=f"{build_default_filename(named)}{ending}",
            title=f"Save Opinion {kind}")
        if path:
            in_background(lambda: save(path))
        else:
            app.say_status("")
            busy(False)

    def save_scan(url: str, path: str) -> None:
        say(f"Downloading… {url}")
        _save_scan(client, url, path)
        app.post_root(_offer_to_open, app, path, "Download Complete",
                      f"PDF saved to:\n{path}")
        app.post_root(busy, False)

    def save_text(text: str, path: str) -> None:
        with open(path, "w", encoding="utf-8") as file:
            file.write(text)
        app.post_root(
            _offer_to_open, app, path, "Text Saved",
            f"No PDF was available.\nOpinion text saved to:\n{path}")
        app.post_root(busy, False)

    in_background(find)


def _save_scan(client, url: str, path: str) -> None:
    fetched = pdf_fetch.fetch_pdf_bytes(url, client=client, timeout=60)
    if fetched is None:
        raise ValueError("The source returned something that isn't a PDF.")
    with open(path, "wb") as file:
        file.write(fetched[0])


def _text_of(client, item: dict) -> "tuple[str, dict]":
    """CourtListener's text of the case, and the record to name it from: by
    the report whose pages it gives.  "" when it has none."""
    if not (item.get("cluster_id") or item.get("id")):
        return "", item
    text = case_text.assemble_case_text(client, item)
    if not text.strip():
        return "", item
    blocks = case_text.assemble_case_parts(client, item)[1]
    return text, case_citation.record_to_file(item, read_facts(blocks, item))


def _offer_to_open(app, path: str, title: str, done: str) -> None:
    app.say_status(f"Saved: {path}")
    if messagebox.askyesno(title, f"{done}\n\nOpen it now?"):
        open_links.open_file(path)


def _failed(app, why: str) -> None:
    app.say_status(f"Error: {why}")
    messagebox.showerror("Download Failed", why)
