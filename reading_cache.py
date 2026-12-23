"""Copies kept on this computer of what the user reads.

The briefs opened lately (for 30 days from the last opening), and what a
bookmark needs to reopen without the network: a scan's PDF, an opinion's
blocks and a statute's paragraphs as JSON.
"""

from __future__ import annotations

import json
import os
import threading
import time
from pathlib import Path
from typing import Optional

import us_code


BRIEF_CACHE_DIR = Path.home() / ".config" / "courtlistener" / "brief_cache"
BRIEF_CACHE_INDEX = BRIEF_CACHE_DIR / "briefs.json"
BRIEF_CACHE_DAYS = 30
brief_cache_lock = threading.Lock()


def brief_cache_load() -> list[dict]:
    try:
        data = json.loads(BRIEF_CACHE_INDEX.read_text(encoding="utf-8"))
        return data if isinstance(data, list) else []
    except Exception:
        return []


def brief_cache_save(entries: list[dict]) -> None:
    try:
        BRIEF_CACHE_DIR.mkdir(parents=True, exist_ok=True)
        BRIEF_CACHE_INDEX.write_text(
            json.dumps(entries, indent=1), encoding="utf-8")
    except Exception as exc:
        print(f"[brief-cache] save failed: {exc}")


def brief_cache_prune(entries: list[dict]) -> list[dict]:
    """Drop briefs not opened in the last 30 days, deleting their files."""
    cutoff = time.time() - BRIEF_CACHE_DAYS * 86400
    kept: list[dict] = []
    for e in entries:
        if (e.get("last_opened") or 0) >= cutoff and e.get("sha1"):
            kept.append(e)
        else:
            try:
                (BRIEF_CACHE_DIR / f"{e.get('sha1', '')}.pdf").unlink()
            except OSError:
                pass
    return kept


def brief_cache_record(data: bytes, name: str, mode: str) -> None:
    """Save a PDF opened in the brief viewer into the cache (each open
    restarts its 30-day clock and moves it to the top of Recent Briefs).
    ``mode`` remembers which viewer to reopen it in: "linked" (the on-page
    citation-link PDF view) or "text" (the brief text reader)."""
    import hashlib

    try:
        sha1 = hashlib.sha1(data).hexdigest()
        with brief_cache_lock:
            BRIEF_CACHE_DIR.mkdir(parents=True, exist_ok=True)
            path = BRIEF_CACHE_DIR / f"{sha1}.pdf"
            if not path.is_file() or path.stat().st_size != len(data):
                tmp = path.with_suffix(f".{os.getpid()}.tmp")
                tmp.write_bytes(data)
                tmp.replace(path)
            entries = [e for e in brief_cache_load()
                       if e.get("sha1") != sha1]
            entries.insert(0, {
                "sha1": sha1,
                "name": name,
                "mode": mode,
                "last_opened": time.time(),
            })
            brief_cache_save(brief_cache_prune(entries))
    except Exception as exc:
        print(f"[brief-cache] store failed: {exc}")


def brief_cache_entries() -> list[dict]:
    """The cached briefs, newest-opened first, expired ones pruned."""
    with brief_cache_lock:
        entries = brief_cache_load()
        kept = brief_cache_prune(entries)
        if len(kept) != len(entries):
            brief_cache_save(kept)
    kept.sort(key=lambda e: e.get("last_opened") or 0, reverse=True)
    return kept


def brief_cache_read(entry: dict) -> Optional[bytes]:
    try:
        data = (BRIEF_CACHE_DIR / f"{entry.get('sha1', '')}.pdf").read_bytes()
        return data if data.startswith(b"%PDF") else None
    except Exception:
        return None


def json_ready(value):
    """Convert nested values to something json can persist."""
    if isinstance(value, dict):
        return {str(k): json_ready(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [json_ready(v) for v in value]
    if isinstance(value, (str, int, float, bool)) or value is None:
        return value
    return str(value)


def as_float(value) -> float:
    """A best-effort float (0.0 when the value isn't numeric)."""
    try:
        return float(value)
    except (TypeError, ValueError):
        return 0.0


BOOKMARK_CACHE_DIR = Path.home() / ".config" / "courtlistener" / "bookmark_cache"

def bookmark_pdf_path(url: str) -> Path:
    import hashlib

    digest = hashlib.sha1((url or "").encode("utf-8")).hexdigest()
    return BOOKMARK_CACHE_DIR / f"{digest}.pdf"


def bookmark_pdf_save(url: str, data: Optional[bytes]) -> bool:
    """Persist a bookmarked case scan so it reopens without refetching."""
    try:
        if not data or not data.startswith(b"%PDF"):
            return False
        BOOKMARK_CACHE_DIR.mkdir(parents=True, exist_ok=True)
        path = bookmark_pdf_path(url)
        tmp = path.with_suffix(f".{os.getpid()}.tmp")
        tmp.write_bytes(data)
        tmp.replace(path)
        return True
    except Exception as exc:
        print(f"[bookmark] pdf save failed: {exc}")
        return False


def bookmark_pdf_read(url: str) -> Optional[bytes]:
    try:
        data = bookmark_pdf_path(url).read_bytes()
        return data if data.startswith(b"%PDF") else None
    except Exception:
        return None


def bookmark_pdf_delete(url: str) -> None:
    try:
        bookmark_pdf_path(url).unlink()
    except OSError:
        pass


SPAN_FIELDS = (
    "text", "italic", "bold", "underline", "small", "sup", "pagenum",
    "link", "fnref", "fndef",
)


def span_to_json(span) -> dict:
    return {k: getattr(span, k) for k in SPAN_FIELDS}


def block_to_json(block) -> dict:
    return {"kind": block.kind,
            "spans": [span_to_json(s) for s in block.spans]}


def blocks_to_json(blocks) -> list:
    return [block_to_json(b) for b in (blocks or [])]


def part_to_json(part) -> dict:
    return {"label": part.label, "kind": part.kind,
            "blocks": blocks_to_json(part.blocks),
            "footnotes": blocks_to_json(part.footnotes)}


def parts_to_json(parts) -> list:
    return [part_to_json(p) for p in (parts or [])]


def span_from_json(d: dict):
    from google_scholar import Span

    return Span(
        text=str(d.get("text", "")),
        italic=bool(d.get("italic", False)),
        bold=bool(d.get("bold", False)),
        underline=bool(d.get("underline", False)),
        small=bool(d.get("small", False)),
        sup=bool(d.get("sup", False)),
        pagenum=bool(d.get("pagenum", False)),
        link=str(d.get("link", "")),
        fnref=str(d.get("fnref", "")),
        fndef=str(d.get("fndef", "")),
    )


def block_from_json(d: dict):
    from google_scholar import Block, bind_block_signs_to_numbers

    block = Block(kind=str(d.get("kind", "para")),
                  spans=[span_from_json(s) for s in d.get("spans", [])])
    # A copy saved before the § and ¶ signs were bound to their numbers.
    bind_block_signs_to_numbers(block)
    return block


def blocks_from_json(raw) -> list:
    return [block_from_json(b) for b in (raw or [])]


def part_from_json(d: dict):
    from google_scholar import OpinionPart

    return OpinionPart(
        label=str(d.get("label", "")),
        kind=str(d.get("kind", "majority")),
        blocks=blocks_from_json(d.get("blocks")),
        footnotes=blocks_from_json(d.get("footnotes")),
    )


def parts_from_json(raw) -> list:
    return [part_from_json(p) for p in (raw or [])]


class SavedStatuteDoc:
    """A statute / regulation / rule reopened from its bookmarked local copy.

    Exposes the read surface :class:`_StatuteWindow` needs (``paras``,
    ``label``, ``kind`` …) from stored data; section-to-section navigation is
    disabled because there is nothing to fetch offline."""

    def __init__(self, data: dict) -> None:
        self.paras = [tuple(p) for p in (data.get("paras") or []) if len(p) == 3]
        self.para_styles = [
            [tuple(style) for style in styles if len(style) == 3]
            for styles in (data.get("para_styles") or [])
        ]
        self.site_formatting = bool(data.get("site_formatting", False))
        # A U.S. Code section saved in the OLRC viewer's day holds its address
        # there; its bookmark stays filed under that, its link goes to today's.
        self.url = us_code.live_url(str(data.get("url", "")))
        # the address its bookmark is filed under, when not its url (see
        # _StatuteWindow._bookmark_descriptor)
        self.key_url = str(data.get("key_url", "") or data.get("url", "") or "")
        self.title = str(data.get("title", ""))
        self.set_key = data.get("set_key")
        self.crumbs = [tuple(c) for c in (data.get("crumbs") or [])
                       if len(c) == 2]
        self._kind = str(data.get("kind", "usc"))
        self._label = str(data.get("label", ""))
        self._source_name = str(data.get("source_name", ""))
        self._source_note = str(data.get("source_note", ""))
        self._bluebook = str(data.get("bluebook_cite", "") or data.get("label", ""))

    @property
    def kind(self) -> str:
        return self._kind

    @property
    def label(self) -> str:
        return self._label

    @property
    def source_name(self) -> str:
        return self._source_name

    @property
    def source_note(self) -> str:
        return self._source_note

    @property
    def heading(self) -> str:
        for kind, _i, text in self.paras:
            if kind == "sechead":
                return text
        return self._label

    def bluebook_cite(self, subs: tuple = ()) -> str:
        return self._bluebook + "".join(f"({s})" for s in subs)

    def neighbors(self):
        return (None, None)
