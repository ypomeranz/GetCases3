"""Fetching a PDF, once.

A site may answer with the PDF, with a page that links to it, or with an
error page sent as a success; what comes back here is the PDF's bytes or
nothing.  Two askers for one address share one download, and the scans of
the open archives are kept on disk for the next time.
"""

from __future__ import annotations

import html as _html
import os
import re
import threading
import time
import urllib.parse
import uuid
from pathlib import Path
from typing import Optional

import web_session
from load_watch import load_bytes, load_step, load_watched
from pdf_pages import clean_reporter_pdf


PDF_HEADER_RE = re.compile(br"%PDF-\d")


PDF_LINK_ATTR_RE = re.compile(
    r"""(?is)\b(?:href|src|data|data-url)=["']([^"']+)["']"""
)
ABS_URL_RE = re.compile(r"""https?://[^\s"'<>]+""", re.IGNORECASE)


def normalize_pdf_bytes(data: bytes) -> Optional[bytes]:
    """Return PDF bytes, trimming a small non-PDF prefix when present.

    Some court storage endpoints prepend whitespace, a byte-order mark, or a
    short transport artifact before the real ``%PDF-`` header.  Treat those as
    PDFs so they still open in the in-app viewer; otherwise return ``None``.
    """
    if not data:
        return None
    m = PDF_HEADER_RE.search(data[:1024 * 1024])
    if not m:
        return None
    return data[m.start():] if m.start() else data


def is_courtlistener_url(url: str) -> bool:
    host = (urllib.parse.urlparse(url or "").netloc or "").lower()
    return host == "courtlistener.com" or host.endswith(".courtlistener.com")


def looks_like_pdf_url(url: str) -> bool:
    p = urllib.parse.urlparse(url or "")
    host = (p.netloc or "").lower()
    path_q = (p.path + "?" + p.query).lower()
    return (
        path_q.endswith(".pdf")
        or ".pdf?" in path_q
        or host == "storage.courtlistener.com"
        or (host.endswith(".courtlistener.com") and "/pdf" in path_q)
    )


def pdf_link_candidates_from_html(data: bytes, base_url: str) -> list[str]:
    """PDF-looking links found in a non-PDF response body."""
    try:
        text = data[:300_000].decode("utf-8", errors="replace")
    except Exception:
        return []
    found: list[str] = []

    def add(raw: str) -> None:
        raw = _html.unescape((raw or "").strip())
        if not raw or raw.startswith(("javascript:", "mailto:", "#")):
            return
        url = urllib.parse.urljoin(base_url, raw)
        if looks_like_pdf_url(url) and url not in found:
            found.append(url)

    for raw in PDF_LINK_ATTR_RE.findall(text):
        add(raw)
    for raw in ABS_URL_RE.findall(text):
        add(raw.rstrip(").,;"))
    return found


def pdf_get(url: str, client=None, timeout: int = 30, stream: bool = False):
    """GET *url* using the CourtListener session only for CourtListener hosts.
    ``stream`` leaves the body to be read as it comes (see read_pdf_body)."""
    session = (
        client._session
        if client is not None and is_courtlistener_url(url)
        else web_session.anon_session
    )
    headers = dict(web_session.anon_session.headers)
    headers["Accept"] = "application/pdf,text/html,*/*;q=0.8"
    # storage.courtlistener.com can return PDFs with Content-Encoding: br when
    # br is advertised.  If the local requests stack lacks Brotli support, the
    # body remains compressed and no longer starts with %PDF.  Ask for the file
    # bytes as-is so sniffing and pdfium both see a real PDF.
    headers["Accept-Encoding"] = "identity"
    if session is not web_session.anon_session:
        auth = getattr(session, "headers", {}).get("Authorization")
        if auth:
            headers["Authorization"] = auth
    if stream:
        return session.get(url, timeout=timeout, allow_redirects=True,
                           headers=headers, stream=True)
    return session.get(url, timeout=timeout, allow_redirects=True, headers=headers)


def resolve_step_text(label: str, url: str) -> str:
    """What checking one copy of a case's scan is called in a slow load's
    window (see _LoadWatch): the resolver's own label for the copy, in the
    reader's words."""
    if label.startswith("GovInfo"):
        return "Checking GovInfo's scan of the U.S. Reports…"
    if label.startswith("LOC"):
        return "Checking the Library of Congress's scan of the U.S. Reports…"
    if label.startswith("static.case.law"):
        return "Checking static.case.law's scan…"
    if label.startswith("local_path"):
        return "Checking CourtListener's stored copy…"
    if label.startswith("Harvard"):
        return "Checking CourtListener's copy of the Harvard scan…"
    if label.startswith("download_url"):
        return f"Checking the court's own copy ({source_name(url)})…"
    return f"Checking {source_name(url)}…"


def read_pdf_body(resp) -> bytes:
    """The whole body of *resp*, telling a watched load (see _LoadWatch) how
    much of it has come in as it comes."""
    iter_content = getattr(resp, "iter_content", None)
    if iter_content is None or not load_watched():
        return resp.content
    try:
        total = int((getattr(resp, "headers", None) or {}).get(
            "Content-Length") or 0)
    except (TypeError, ValueError):
        total = 0
    chunks: list[bytes] = []
    done = 0
    load_bytes(0, total)
    for chunk in iter_content(chunk_size=1 << 16):
        if chunk:
            chunks.append(chunk)
            done += len(chunk)
            load_bytes(done, total)
    return b"".join(chunks)


def source_name(url: str) -> str:
    """Where a file comes from, as a reader knows the place: "the Library of
    Congress", "static.case.law" — the host name, for one not known here."""
    host = (urllib.parse.urlparse(url or "").hostname or "").lower()
    for suffix, name in (
            ("loc.gov", "the Library of Congress"),
            ("govinfo.gov", "GovInfo"),
            ("supremecourt.gov", "supremecourt.gov"),
            ("case.law", "static.case.law"),
            ("courtlistener.com", "CourtListener"),
            ("archive.org", "the Internet Archive"),
            ("congress.gov", "Congress.gov"),
            ("commonlii.org", "CommonLII")):
        if host == suffix or host.endswith("." + suffix):
            return name
    return host.removeprefix("www.") or "the source"


def maybe_decode_pdf_response(data: bytes, encoding: str) -> bytes:
    """Best-effort decode when a server ignores our identity encoding request."""
    enc = (encoding or "").lower()
    if "br" not in enc or normalize_pdf_bytes(data) is not None:
        return data
    for mod_name in ("brotli", "brotlicffi"):
        try:
            mod = __import__(mod_name)
            return mod.decompress(data)
        except Exception:
            continue
    return data


def fetch_pdf_bytes(
    url: str,
    *,
    client=None,
    timeout: int = 30,
    max_hops: int = 3,
    keep_cover: bool = False,
) -> "Optional[tuple[bytes, str]]":
    """Fetch *url* as a PDF, following a small HTML wrapper if necessary.
    file:// URLs (opinions extracted from local US Reports volumes) are read
    straight from disk.

    A preliminary print's "Page Proof Pending Publication" stamp and its cover
    page are taken out here, so every path downstream — the viewer, the
    printer, Download PDF — gets the clean document.  ``keep_cover`` leaves
    the cover in, for a caller going to a page by its number in the PDF as
    published (a ``#page=`` link)."""
    queue = [url]
    seen: set[str] = set()
    while queue and len(seen) < max_hops:
        cur = queue.pop(0)
        if not cur or cur in seen:
            continue
        seen.add(cur)
        if cur.startswith("file:"):
            from urllib.request import url2pathname
            try:
                local = Path(url2pathname(urllib.parse.urlparse(cur).path))
                data = normalize_pdf_bytes(local.read_bytes())
            except Exception as exc:
                print(f"[pdf] local file read failed ({exc}): {cur}")
                continue
            if data is not None:
                return clean_reporter_pdf(data, keep_cover), cur
            continue
        watched = load_watched()
        if watched:
            load_step(f"Downloading from {source_name(cur)}…")
            resp = pdf_get(cur, client=client, timeout=timeout, stream=True)
        else:
            resp = pdf_get(cur, client=client, timeout=timeout)
        try:
            resp.raise_for_status()
            final_url = getattr(resp, "url", None) or cur
            body = read_pdf_body(resp) if watched else resp.content
        finally:
            if watched:
                try:
                    resp.close()
                except Exception:
                    pass
        content = maybe_decode_pdf_response(
            body, resp.headers.get("Content-Encoding", ""))
        data = normalize_pdf_bytes(content)
        if data is not None:
            return clean_reporter_pdf(data, keep_cover), final_url
        for nxt in pdf_link_candidates_from_html(content, final_url):
            if nxt not in seen and nxt not in queue:
                queue.append(nxt)
    return None


class SharedFetches:
    """Network answers more than one lookup asks for at once — a case's scan,
    wanted by the check that it is there and by the download that shows it —
    fetched once, and handed to everyone who asks while it is coming.

    A kept answer lasts ``TTL`` seconds (``MAX`` of them at most, the oldest
    going first): long enough for the lookups of one case's opening to share
    it, too short to serve anyone a stale copy.  A failure, or an empty
    answer, is never kept — only waited on by whoever asked meanwhile — so
    asking again asks again."""

    TTL = 90.0
    MAX = 6

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._entries: dict = {}     # key -> (when, Future)

    def get(self, key, fetch, *, keep: bool = True):
        """``fetch()``'s answer for *key*: one already had, one on its way,
        or else a new one, fetched on this thread.  ``keep=False`` shares an
        answer only while it is coming."""
        from concurrent.futures import Future
        with self._lock:
            self._expire()
            entry = self._entries.get(key)
            if entry is None:
                future: Future = Future()
                self._entries[key] = (time.monotonic(), future)
            else:
                future = entry[1]
        if entry is not None:
            return future.result()
        try:
            value = fetch()
        except BaseException as exc:
            self._drop(key, future)
            future.set_exception(exc)
            raise
        if value is None or not keep:
            self._drop(key, future)
        future.set_result(value)
        return value

    def pending(self, key):
        """The answer for *key* had or on its way, as a future; None when
        nobody has asked."""
        with self._lock:
            self._expire()
            entry = self._entries.get(key)
        return entry[1] if entry is not None else None

    def clear(self) -> None:
        with self._lock:
            self._entries.clear()

    def _drop(self, key, future) -> None:
        with self._lock:
            entry = self._entries.get(key)
            if entry is not None and entry[1] is future:
                del self._entries[key]

    def _expire(self) -> None:
        now = time.monotonic()
        done = sorted((when, key) for key, (when, future)
                      in self._entries.items() if future.done())
        stale = [key for when, key in done if now - when > self.TTL]
        stale += [key for _when, key in done[:max(0, len(done) - self.MAX)]]
        for key in stale:
            self._entries.pop(key, None)


SHARED_NET = SharedFetches()

#: Where the scans of the official reports and static.case.law's are kept
#: between runs: files that never change, so a case opened again has its
#: pages at once.  None keeps nothing.  The oldest go first past
#: SCAN_CACHE_MAX_BYTES.
SCAN_CACHE_DIR: "Optional[Path]" = Path.home() / ".cache" / "getcases_scans"
SCAN_CACHE_MAX_BYTES = 500 * 1024 * 1024
SCAN_CACHE_HOSTS = frozenset((
    "tile.loc.gov", "cdn.loc.gov", "www.govinfo.gov", "govinfo.gov",
    "static.case.law"))


def scan_cache_path(url: str) -> "Optional[Path]":
    """Where the scan at *url* is kept, or None for one not kept: anything
    but the Library of Congress's, GovInfo's and static.case.law's."""
    if SCAN_CACHE_DIR is None or not url:
        return None
    host = (urllib.parse.urlparse(url).hostname or "").lower()
    if host not in SCAN_CACHE_HOSTS:
        return None
    import hashlib
    name = hashlib.sha1(url.encode("utf-8")).hexdigest()
    return Path(SCAN_CACHE_DIR) / f"{name}.pdf"


def scan_cache_read(url: str) -> "Optional[tuple[bytes, str]]":
    """The kept scan of *url* — ``(bytes, the address it came from)`` — or
    None."""
    path = scan_cache_path(url)
    if path is None:
        return None
    try:
        data = path.read_bytes()
    except OSError:
        return None
    if not PDF_HEADER_RE.search(data[:1024]):
        return None
    try:
        final_url = path.with_suffix(".url").read_text(
            encoding="utf-8").strip() or url
    except OSError:
        final_url = url
    try:
        os.utime(path)          # the most recently used goes last
    except OSError:
        pass
    return data, final_url


def scan_cache_write(url: str, fetched) -> None:
    """Keep the scan just fetched from *url*, and let the oldest go past the
    limit.  Best-effort: a scan not kept is fetched again next time."""
    path = scan_cache_path(url)
    if path is None or not fetched:
        return
    data, final_url = fetched
    if not data or not PDF_HEADER_RE.search(data[:1024]):
        return
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.with_suffix(".url").write_text(final_url or url,
                                            encoding="utf-8")
        tmp = path.with_name(f"{path.stem}.{uuid.uuid4().hex}.part")
        tmp.write_bytes(data)
        os.replace(tmp, path)
    except OSError as exc:
        print(f"[scan-cache] keeping {url} failed: {exc}")
        return
    scan_cache_trim()


def scan_cache_trim() -> None:
    try:
        kept = sorted(Path(SCAN_CACHE_DIR).glob("*.pdf"),
                      key=lambda p: p.stat().st_mtime)
        total = sum(p.stat().st_size for p in kept)
    except (OSError, TypeError):
        return
    for path in kept:
        if total <= SCAN_CACHE_MAX_BYTES:
            break
        try:
            total -= path.stat().st_size
            path.unlink()
            path.with_suffix(".url").unlink(missing_ok=True)
        except OSError:
            continue


def shared_pdf_bytes(url: str, *, client=None, timeout: int = 30,
                     probe: bool = False) -> "Optional[tuple[bytes, str]]":
    """:func:`fetch_pdf_bytes`, shared (see SharedFetches): the scan one of
    a case's lookups is downloading is the one another is about to ask for.
    A scan of the official reports or static.case.law's is kept on disk
    (see scan_cache_read), and read from there the next time.

    ``probe`` asks for the file itself or nothing — no following a web page
    to the PDF it links — which is how a download sent ahead of the lookup
    finds out whether a scan is there at all: GovInfo answers a file it lacks
    with a 200 web page.  Only a public file is shared; CourtListener's own
    copies, and a volume read off disk, are fetched as they always were."""
    if (not url or url.startswith("file:")
            or is_courtlistener_url(url)):
        return fetch_pdf_bytes(url, client=client, timeout=timeout)
    kept = scan_cache_read(url)
    if kept is not None:
        return kept

    def fetch():
        fetched = fetch_pdf_bytes(url, client=client, timeout=timeout,
                                   max_hops=1 if probe else 3)
        scan_cache_write(url, fetched)
        return fetched

    return SHARED_NET.get(("pdf", url), fetch)


def shared_pdf_answer(url: str) -> bool:
    """Whether a shared download of *url* (see shared_pdf_bytes), done or
    under way — waited for — brought a PDF, or the scan is kept on disk.
    False also when nobody is downloading it, or the download came to
    nothing: a HEAD must ask."""
    path = scan_cache_path(url)
    if path is not None and path.is_file():
        return True
    future = SHARED_NET.pending(("pdf", url))
    if future is None:
        return False
    try:
        return bool(future.result(timeout=45))
    except Exception as exc:
        print(f"[pdf] fetching a scan ahead: {exc}")
        return False
