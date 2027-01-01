"""Downloading everything a brief cites.

:mod:`brief_compiler` decides what is tried and in what order.  Here are the
lookups it is given (:class:`BriefCompileResolver`) and the dialog that shows
how far it has come (:class:`CompileProgressDialog`).
"""

from __future__ import annotations

import json
import threading
import tkinter as tk
from tkinter import ttk

import case_citation
import case_text
import courtlistener as cl_api
import leghist_fetch
import legislative_history
import pdf_fetch
import old_books
import sec_decisions
from case_facts import read_facts
from case_law_files import case_law_json_case
from case_search import cl_item_for_citation
from cite_forms import FED_APPX_RE
from court_catalog import COURT_BLUEBOOK
from pdf_window import stat_cite_from_url
from rtf_output import opinion_rtf_from_blocks
from scan_names import build_default_filename
from scholar_cases import scholar_item_from_blocks
from statute_sources import STATUTE_SOURCES
from widgets import UI, ui_button, ui_frame, ui_label, ui_toplevel


def _parse_opinion_blocks_safe(html: str):
    """``parse_opinion_blocks`` with the import and failures swallowed, for the
    compiler's worker thread."""
    try:
        from google_scholar import parse_opinion_blocks
        return parse_opinion_blocks(html or "")
    except Exception as exc:
        print(f"[compile] block parse failed: {exc}")
        return []


def _recap_stem(name: str, cite: str, docket: str, court, date: str) -> str:
    """A Bluebook file stem for an unpublished opinion:
    ``Name, No. Docket, WL-cite (Court Date)``."""
    bits = [b for b in (name, f"No. {docket}" if docket else "", cite) if b]
    stem = ", ".join(bits) or (name or "Unpublished opinion")
    court_label = COURT_BLUEBOOK.get(str(court or "").strip().lower(), "")
    year = date[:4] if date and len(date) >= 4 else ""
    paren = " ".join(p for p in (court_label, year) if p)
    if paren:
        stem = f"{stem} ({paren})"
    return stem


def _statute_doc_to_text(doc) -> str:
    """Render a loaded statute/rule/regulation document to plain text: the
    section heading, then each paragraph indented to its hierarchy level, then
    the source credit."""
    lines: list[str] = []
    label = getattr(doc, "label", "") or ""
    if label:
        lines.append(label)
        lines.append("")
    for entry in getattr(doc, "paras", []):
        try:
            _kind, indent, text = entry
        except Exception:
            continue
        if text is None:
            continue
        prefix = "    " * max(0, int(indent or 0))
        lines.append(prefix + str(text))
    credit = getattr(doc, "source_credit", "") or getattr(doc, "source_name", "")
    if credit:
        lines.append("")
        lines.append(f"Source: {credit}")
    return "\n".join(lines).strip()


class BriefCompileResolver:
    """The fetching side of :mod:`brief_compiler`, built from the helpers the
    GUI already owns.  Each method does one lookup; ``brief_compiler`` decides
    the order they're tried in (so that ordering stays unit-testable)."""

    def __init__(self, client, fetcher) -> None:
        self._client = client
        self._fetcher = fetcher

    # -- cases ---------------------------------------------------------------

    def pdf_bytes(self, url: str):
        try:
            got = pdf_fetch.fetch_pdf_bytes(url, client=self._client)
        except Exception as exc:
            print(f"[compile] pdf fetch failed for {url}: {exc}")
            return None
        return got[0] if got else None

    def is_fed_appx(self, cite: str) -> bool:
        return bool(FED_APPX_RE.search(cite or ""))

    def fed_appx_text(self, cite: str):
        """(opinion text, Bluebook citation) parsed from static.case.law's
        per-case JSON, or None.  Federal Appendix scans have no reliable text
        layer, so the JSON — which carries the opinion and authoritative
        metadata — is the source."""
        try:
            return case_law_json_case(cite)
        except Exception as exc:
            print(f"[compile] case.law JSON failed for {cite!r}: {exc}")
            return None

    def case_rtf(self, cite: str, name: str):
        """(rtf, Bluebook citation, source) for a published case, or None.

        The opinion is taken, in order, from the saved Google Scholar copy, then
        CourtListener, then — only if it must — a fresh Google Scholar search.
        The citation for the file name comes from the opinion and is supplemented
        by the CourtListener API."""
        blocks = None
        item = None
        source = ""
        # 1) Saved Google Scholar copy (cache only — no network) — the case
        # the name picks when another case begins on the same page.
        if self._fetcher is not None:
            try:
                cached = self._fetcher.cached_by_citation(cite, name)
            except Exception as exc:
                print(f"[cited cases] Google Scholar's saved copy of {cite}: "
                      f"{exc}")
                cached = None
            if cached:
                blocks = _parse_opinion_blocks_safe(cached[1])
                if blocks:
                    source = "Google Scholar (cache)"
        # 2) CourtListener.
        if not blocks and self._client is not None:
            try:
                item = cl_item_for_citation(self._client, cite, name=name)
                if item is not None:
                    cl_blocks = case_text.assemble_case_parts(
                        self._client, item)[1]
                    if cl_blocks:
                        blocks = cl_blocks
                        source = "CourtListener"
            except Exception as exc:
                print(f"[compile] CL text failed for {cite!r}: {exc}")
        # 3) Fresh Google Scholar search — the last resort.
        if not blocks and self._fetcher is not None:
            try:
                result = self._fetcher.fetch_by_citation(cite, case_name=name)
                if not result and name:
                    result = self._fetcher.fetch_by_name(name)
            except Exception as exc:
                print(f"[compile] scholar search failed for {cite!r}: {exc}")
                result = None
            if result:
                blocks = _parse_opinion_blocks_safe(result[1])
                if blocks:
                    source = "Google Scholar (search)"
        if not blocks:
            return None
        # Supplement the citation via CourtListener when the text came from
        # Scholar, so the file name is authoritative (skipped when CL already
        # resolved the case above).
        if item is None and self._client is not None:
            try:
                item = cl_item_for_citation(self._client, cite, name=name)
            except Exception as exc:
                print(f"[cited cases] CourtListener's record of {cite}: {exc}")
                item = None
        stem = self._case_stem(item, blocks, cite, name)
        return opinion_rtf_from_blocks(blocks, stem), stem, source

    def recap_pdf(self, spec_json: str):
        """(pdf bytes, Bluebook citation) for an unpublished opinion from the
        RECAP/PACER archive, or None — reusing the app's existing RECAP
        document downloader."""
        if self._client is None:
            return None
        try:
            spec = json.loads(spec_json)
        except Exception:
            return None
        docket = spec.get("docket") or ""
        name = spec.get("name") or ""
        court = spec.get("court")
        date = spec.get("date", "")
        cite = spec.get("cite") or ""
        if not date:
            return None  # its year alone can't tell the opinion from the rest
        try:
            info = cl_api.find_recap_document(
                docket, court, date,
                session=self._client._session, case_name=name or None)
        except Exception as exc:
            print(f"[compile] recap lookup failed: {exc}")
            return None
        if not info or not info.get("pdf_url"):
            return None
        data = self.pdf_bytes(info["pdf_url"])
        if not data:
            return None
        return data, _recap_stem(name, cite, docket, court, date)

    def _case_stem(self, item, blocks, cite: str, name: str) -> str:
        """The Bluebook file stem for a case — from the CourtListener record
        when available, else scraped from the opinion's own header — by the
        report its text follows."""
        scraped = scholar_item_from_blocks(blocks, fallback_name=name,
                                           fallback_cite=cite)
        for record in filter(None, (item, scraped)):
            stem = build_default_filename(case_citation.record_to_file(
                record, read_facts(blocks, record)))
            if stem and stem != "opinion":
                break
        return stem

    # -- statutes / rules / regulations / Constitution -----------------------

    def statute_text(self, kind: str, spec: str):
        mod = STATUTE_SOURCES.get(kind)
        if mod is None:
            return None
        try:
            title, section, _subs = (spec.split(":", 2) + ["", "", ""])[:3]
            doc = mod.load_section(title, section)
            label = mod.spec_label(spec)
        except Exception as exc:
            print(f"[compile] statute load failed for {spec!r}: {exc}")
            return None
        body = _statute_doc_to_text(doc)
        if not body.strip():
            return None
        return label, body

    def statute_pdf_bytes(self, url: str):
        return self.pdf_bytes(url)

    def leghist_pdf(self, spec: str):
        """The pages a legislative-history citation names (see
        leghist_fetch), or None."""
        try:
            return leghist_fetch.fetch(spec).data
        except Exception as exc:
            print(f"[compile] legislative history failed: {exc}")
            return None

    def authority_label(self, kind: str, value: str) -> str:
        if kind in ("statpdf", "frpdf"):
            return stat_cite_from_url(value)
        if kind == "leghist":
            return legislative_history.spec_label(value, with_pin=False)
        if kind == "sec":
            return sec_decisions.spec_label(value, with_pin=False)
        if kind == "book":
            return old_books.spec_label(value, with_pin=False)
        mod = STATUTE_SOURCES.get(kind)
        if mod is not None:
            try:
                return mod.spec_label(value)
            except Exception:
                pass
        return value


class CompileProgressDialog:
    """A small modal-ish dialog tracking the "Download Cited Cases" run: a
    progress bar, the item in flight, a scrolling log of what was found where,
    and a Cancel button that becomes Close when the run ends."""

    def __init__(self, parent: tk.Misc, total: int, subtitle: str = "") -> None:
        self._total = total
        self._cancel = threading.Event()
        self._done = False

        self._win = ui_toplevel(parent)
        self._win.title("Downloading cited authorities")
        self._win.geometry("560x420")
        self._win.minsize(420, 300)
        try:
            self._win.transient(parent.winfo_toplevel())
        except Exception:
            pass

        head = ui_frame(self._win)
        head.pack(fill="x", padx=14, pady=(14, 4))
        ui_label(head, "Compiling the brief's cited authorities", size=14,
                 weight="bold", anchor="w").pack(side="left")
        if subtitle:
            sub = ui_frame(self._win)
            sub.pack(fill="x", padx=14, pady=(0, 4))
            ui_label(sub, subtitle, muted=True, anchor="w").pack(side="left")

        self._bar = ttk.Progressbar(self._win, mode="determinate",
                                    maximum=max(1, total))
        self._bar.pack(fill="x", padx=14, pady=(6, 4))
        self._item_var = tk.StringVar(value="Starting…")
        ui_label(self._win, anchor="w", muted=True,
                 textvariable=self._item_var).pack(fill="x", padx=14)

        log_frame = ui_frame(self._win)
        log_frame.pack(fill="both", expand=True, padx=14, pady=(6, 6))
        self._log = tk.Text(log_frame, wrap="word", height=10,
                            state="disabled", padx=8, pady=6,
                            font=("TkDefaultFont", 10))
        lvsb = ttk.Scrollbar(log_frame, orient="vertical",
                             command=self._log.yview)
        self._log.configure(yscrollcommand=lvsb.set)
        lvsb.pack(side="right", fill="y")
        self._log.pack(side="left", fill="both", expand=True)
        self._log.tag_configure("ok", foreground="#15803d")
        self._log.tag_configure("miss", foreground=UI["danger"])

        btnrow = ui_frame(self._win)
        btnrow.pack(fill="x", padx=14, pady=(0, 12))
        self._btn = ui_button(btnrow, "Cancel", command=self._on_button,
                              width=110)
        self._btn.pack(side="right")
        self._win.protocol("WM_DELETE_WINDOW", self._on_button)

    # -- cross-thread posting -----------------------------------------------

    def _post(self, fn, *args) -> None:
        try:
            self._win.after(0, fn, *args)
        except tk.TclError:
            pass

    def post_progress(self, done: int, total: int, message: str) -> None:
        self._post(self._apply_progress, done, total, message)

    def _apply_progress(self, done: int, total: int, message: str) -> None:
        try:
            self._bar.configure(value=done)
            self._item_var.set(f"[{min(done + 1, total)}/{total}]  {message}")
        except tk.TclError:
            pass

    def post_done(self, summary) -> None:
        self._post(self._apply_done, summary)

    def _apply_done(self, summary) -> None:
        self._done = True
        try:
            self._bar.configure(value=self._total)
            self._log.config(state="normal")
            for r in summary.results:
                if r.ok:
                    self._log.insert("end", f"✓  {r.filename}\n", ("ok",))
                    self._log.insert(
                        "end", f"      {r.source}\n")
                else:
                    self._log.insert(
                        "end", f"✗  {r.authority.label()}\n", ("miss",))
                    if r.detail:
                        self._log.insert("end", f"      {r.detail}\n")
            self._log.config(state="disabled")
            self._log.see("end")
            head = (f"Done — saved {summary.saved} of "
                    f"{len(summary.results)}"
                    + (" (cancelled)" if summary.cancelled else "") + ".")
            self._item_var.set(head)
            self._btn.configure(text="Close")
        except tk.TclError:
            pass

    def post_error(self, message: str) -> None:
        self._post(self._apply_error, message)

    def _apply_error(self, message: str) -> None:
        self._done = True
        try:
            self._item_var.set(f"Failed: {message}")
            self._btn.configure(text="Close")
        except tk.TclError:
            pass

    # -- cancel / close ------------------------------------------------------

    def is_cancelled(self) -> bool:
        return self._cancel.is_set()

    def _on_button(self) -> None:
        if self._done:
            try:
                self._win.destroy()
            except tk.TclError:
                pass
            return
        self._cancel.set()
        try:
            self._item_var.set("Cancelling — finishing the current item…")
            self._btn.configure(state="disabled")
        except tk.TclError:
            pass
