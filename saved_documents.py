"""Opening again a document that History or a bookmark remembers.

Both keep a *payload*: the kind of document it is and what that kind is opened
by.  A bookmark's also has a copy of the document, or a scan beside it, and
then nothing has to be fetched.  Any other is fetched from where it came from.
"""

from __future__ import annotations

import re
import threading
from typing import Callable, Optional

import case_lookup
import open_links
import pdf_window
from case_search import cl_item_for_citation
from cite_forms import pick_citation
from eng_rep import ERCase
from eng_rep_window import EngRepPdfWindow
from leghist_window import LegHistPdfWindow
from reading_cache import (
    SavedStatuteDoc,
    blocks_from_json,
    bookmark_pdf_path,
    parts_from_json,
)


class SavedDocuments:

    def __init__(self, app) -> None:
        self._app = app
        self._kinds = {
            "scholar": self._scholar,
            "cl": self._other_text,
            "pdf": self._scan,
            "cited": self._cited_scan,
            "slip": self._slip_opinion,
            "statute": self._statute,
            "engrep": self._english_report,
            "leghist": self._legislative_history,
            "sec": self._sec_decision,
        }

    def opener(self, payload, label: str) -> Optional[Callable[[], None]]:
        """What opens the document of *payload*, called *label*; None when
        the payload does not say enough to open it by."""
        if not isinstance(payload, dict):
            return None
        kind = self._kinds.get(payload.get("type"))
        return kind(payload, label) if kind else None

    def _say(self, message: str) -> None:
        self._app._status_var.set(message)

    # -- cases ------------------------------------------------------------------

    def _scholar(self, payload: dict, label: str):
        url, html, cite = (str(payload.get(name) or "").strip()
                           for name in ("url", "html", "cite"))
        item = dict(payload.get("item") or {})
        prefetch = bool(payload.get("prefetch_pdf", True))
        if html:
            return lambda: self._app.open_text_reader(
                self._app.root, url, html, item=item, prefetch_pdf=prefetch)
        if not url:
            return None
        return lambda: self._fetch_scholar(url, item, cite, label, prefetch)

    def _fetch_scholar(self, url: str, item: dict, cite: str, label: str,
                       prefetch: bool) -> None:
        app = self._app
        fetcher = app._get_scholar()
        if fetcher is None:
            return
        self._say(f"Opening {label}…")

        def run() -> None:
            page, absent = None, False
            try:
                page = fetcher.fetch_by_url(url)
                absent = not page and fetcher.last_fetch_absent()
            except Exception as exc:
                print(f"[history] Scholar reopen failed for {url!r}: {exc}")
            if page:
                app._post_root(app._open_scholar_window, *page, item or None,
                               None, "opened from history", prefetch)
                return
            name = str(item.get("caseName") or item.get("case_name") or "")
            app._post_root(app._scholar_case_fallback, url, cite, "", prefetch,
                           re.sub(r"<[^>]+>", "", name).strip(), absent)

        threading.Thread(target=run, daemon=True).start()

    def _other_text(self, payload: dict, label: str):
        """A case whose text is CourtListener's, or static.case.law's."""
        item = dict(payload.get("item") or {})
        prefetch = bool(payload.get("prefetch_pdf", True))
        parts = parts_from_json(payload.get("parts"))
        if not parts:
            return lambda: self._fetch_text(item, label, prefetch)
        known = {
            "cl_text": str(payload.get("cl_text") or ""),
            "cl_blocks": blocks_from_json(payload.get("blocks")),
            # One saved before the app read static.case.law's text does not
            # say whose it is, which was always CourtListener's.
            "primary_source_label": str(payload.get("source_label") or ""),
            "primary_source_url": str(payload.get("source_url") or ""),
            "primary_source_kind": str(payload.get("source_kind")
                                       or "courtlistener")}
        return lambda: self._app.open_text_reader(
            self._app.root, item=item, cl_parts=parts, prefetch_pdf=prefetch,
            **known)

    def _fetch_text(self, item: dict, label: str, prefetch: bool) -> None:
        app = self._app
        client = app._get_client() if app._token_var.get().strip() else None
        # With no token static.case.law can still have the case, by one of
        # its citations.
        if client is None and not item.get("citation"):
            self._say("Opening that case again needs a CourtListener API "
                      "token.")
            return
        self._say(f"Opening {label}…")

        def is_known(case: dict) -> bool:
            return bool(case.get("cluster_id") or case.get("id"))

        def run() -> None:
            case = dict(item)
            cite = pick_citation(case.get("citation", []))
            if client is not None and cite and not is_known(case):
                case = cl_item_for_citation(client, cite) or case
            if not is_known(case) and not case.get("citation"):
                app._post_root(self._say,
                               f"Could not open {label} from CourtListener.")
                return
            app._assemble_and_open_cl(case, client, prefetch, lambda: None,
                                      search=False)

        threading.Thread(target=run, daemon=True).start()

    # -- scans --------------------------------------------------------------------

    def _scan(self, payload: dict, label: str):
        url = str(payload.get("url") or "").strip()
        if not url:
            return None
        title = str(payload.get("title") or label or url).strip()
        return lambda: pdf_window.PdfWindow(
            self._app.root, url, title, self._say, app=self._app,
            is_case=payload.get("is_case", True) is not False,
            local_pdf=str(bookmark_pdf_path(url)))

    def _cited_scan(self, payload: dict, label: str):
        """A case whose scan a citation opened (see :mod:`cited_scan`)."""
        url = str(payload.get("url") or "")
        if not url:
            return None

        def open_it() -> None:
            self._app.bookmarks.touch(f"pdf:{url}")
            case_lookup.reopen_scan(self._app, dict(payload), label,
                                    self._app._safe_root_status)

        return open_it

    def _slip_opinion(self, payload: dict, label: str):
        url = str(payload.get("url") or "")
        title = str(payload.get("title") or label or url)
        return lambda: self._app.open_slip_opinion(
            url, title, str(payload.get("description") or ""))

    def _english_report(self, payload: dict, _label: str):
        saved = payload.get("case")
        try:
            case = ERCase(
                vol=int(saved["vol"]), page=int(saved["page"]),
                letter=str(saved.get("letter", "")), year=int(saved["year"]),
                num=int(saved["num"]), name=str(saved.get("name", "")))
        except (AttributeError, KeyError, TypeError, ValueError):
            return None
        return lambda: EngRepPdfWindow(self._app.root, case, app=self._app)

    # -- what is not a case ---------------------------------------------------------

    def _statute(self, payload: dict, _label: str):
        saved = payload.get("doc")
        if not isinstance(saved, dict):
            return None
        return lambda: self._app.open_statute(SavedStatuteDoc(saved))

    def _legislative_history(self, payload: dict, _label: str):
        spec = str(payload.get("spec") or "")
        return (lambda: LegHistPdfWindow(self._app.root, spec, app=self._app)
                ) if spec else None

    def _sec_decision(self, payload: dict, _label: str):
        spec = str(payload.get("spec") or "")
        return (lambda: open_links.open_sec(self._app.root, spec, self._say,
                                            app=self._app)) if spec else None
