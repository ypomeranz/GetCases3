"""Compile every authority a brief cites into a single ZIP of downloaded cases,
statutes and rules — each file named with its proper Bluebook citation.

Used by GetCases' brief reader ("Download Cited Cases…"): it scans the open
brief for citations (:mod:`citations`), resolves each to a file, and writes them
all into one ``.zip`` the user chooses.

The ordering of where to look, the de-duplication of citations, and the Bluebook
file naming live here so they can be unit-tested without Tk or the network (run
``python3 brief_compiler.py`` for the offline self-test).  The actual fetching —
static.case.law's JSON, the Google Scholar cache, the CourtListener API, RECAP —
is injected as a ``resolver`` built by the GUI from helpers it already owns.

Per the product spec, files are text/RTF rather than PDFs (opinion PDFs turn out
too big), and names come from authoritative data, never the brief's own prose:

  * **Federal Appendix** cases -> static.case.law's per-case ``.json`` parsed to
    a ``.txt`` (the scans have no good text layer otherwise).
  * **Unpublished** opinions (cited by docket / WL number) -> the RECAP/PACER
    document, via the app's existing RECAP downloader.
  * **All other cases** -> saved Google Scholar copy, else CourtListener, else
    (only if it must) a fresh Google Scholar search — exported as ``.rtf`` with
    the app's RTF export, the Bluebook citation taken from the opinion and
    supplemented by the CourtListener API.
  * **Statutes / rules / regulations / Constitution** -> their text, named with
    the Bluebook citation of the provision (not whatever the brief called it).
"""

from __future__ import annotations

import json
import re
import zipfile
from dataclasses import dataclass, field
from typing import Callable, Optional

import bluebook_names
import citations
import legislative_history
import old_books
import sec_decisions

__all__ = [
    "Authority",
    "AuthorityResult",
    "CompileSummary",
    "collect_authorities",
    "compile_to_zip",
    "case_file_stem",
    "safe_filename",
]


# ---------------------------------------------------------------------------
# What a brief cites
# ---------------------------------------------------------------------------

@dataclass
class Authority:
    """One thing a brief cites, de-duplicated across every place it appears.

    ``kind`` is the citation action kind from :func:`citations.detect_links`:
    "cite" for a reporter case, "recap" for an unpublished opinion cited by
    docket / WL number, "usc"/"cfr"/"rule"/"const"/"statestat" for a statute
    source, "statpdf" for a Statutes at Large scan, "frpdf" for a Federal
    Register scan, "leghist" for legislative history (the Congressional
    Record, a report, the Globe …), "sec" for a decision in the SEC's
    Decisions and Reports, and "book" for a page of an old treatise or trial
    (see old_books). ``value`` is that action's payload. ``name``/``year`` are
    scraped from the brief only as a last-resort fallback for the file name."""

    kind: str
    value: str
    name: str = ""
    year: str = ""

    @property
    def is_case(self) -> bool:
        return self.kind in ("cite", "recap")

    def label(self) -> str:
        """A short human label for progress / manifest lines."""
        if self.kind == "cite":
            return ", ".join(p for p in (self.name, self.value) if p) \
                or self.value
        if self.kind == "recap":
            return "unpublished opinion"
        if self.kind == "scotus":
            try:
                spec = json.loads(self.value)
            except ValueError:
                return self.value
            docket = f"No. {spec.get('docket', '')}"
            return f"{spec['name']}, {docket}" if spec.get("name") else docket
        if self.kind == "leghist":
            return legislative_history.spec_label(self.value) or self.value
        if self.kind == "sec":
            return sec_decisions.spec_label(self.value, with_pin=False) or self.value
        if self.kind == "book":
            return old_books.spec_label(self.value) or self.value
        return self.value


# Statute-like sources whose text we can render into the zip.
_TEXT_STATUTE_KINDS = frozenset({"usc", "cfr", "rule", "const", "statestat"})
# Kinds we recognise but cannot bundle (link-only / no text form).
_NOTE_ONLY = {
    "browse": "state statute — official source is link-only",
    "engrep": "English Reports — CommonLII scan not bundled",
    "scotus": "Supreme Court decision cited by docket number — not bundled",
    "url": "external link",
}


def collect_authorities(text: str) -> list[Authority]:
    """Every distinct authority a brief cites, in first-appearance order.

    Reporter-case citations are keyed by their base citation (pin cite dropped)
    so a case cited a dozen times — including short forms and ``Id.``s, which
    :func:`citations.detect_links` resolves to the same base — is compiled once.
    Unpublished (RECAP) citations key on their spec, statute-like sources on
    ``(kind, title, section)`` so different pin cites collapse to one file.

    Each case keeps the name and year its citation prints, read from the
    citation's own link (see :func:`_name_in_link`) — the name the resolver
    looks the case up by, and the fallback file name's."""
    out: list[Authority] = []
    by_key: dict[tuple, Authority] = {}
    # Read as the detector reads it — footnote marks ("183⁵") and page
    # furniture (e-filing stamps, page numbers) as spaces, the offsets
    # unchanged.
    text = citations.scan_text(text)
    # The case just cited and the parallel citations that follow it, which
    # name no case of their own: "Roe v. Wade, 410 U.S. 113, 93 S. Ct. 705,
    # 35 L. Ed. 2d 147 (1973)" is one case, dated by the year at the end.
    run: list[Authority] = []
    run_end = 0
    for start, end, action in citations.detect_links(text):
        kind, value = action
        if kind == "cite":
            base = str(value).split("@", 1)[0].strip()
            if not base:
                continue
            key = ("cite", base)
            link = text[start:end]
            name = _name_in_link(link, base)
            year = _year_in_link(link) or _year_after(text, end)
            auth = by_key.get(key)
            if auth is None:
                auth = by_key[key] = Authority("cite", base)
                out.append(auth)
            _adopt_name(auth, name)
            if (run and not name and _cites_in_full(link, base)
                    and re.fullmatch(r"[\s,]*", text[run_end:start])):
                _adopt_name(auth, run[0].name)
                run.append(auth)
            else:
                run = [auth]
            run_end = end
            if year:
                for cited in run:
                    if not cited.year:
                        cited.year = year
            continue
        run = []
        if kind == "recap":
            key = ("recap", str(value))
            auth = by_key.get(key)
            if auth is None:
                auth = by_key[key] = Authority("recap", str(value))
                out.append(auth)
            _adopt_name(auth, _recap_name(str(value), text[start:end]))
            continue
        # Statute-like sources: one file per section, so the same section cited
        # with different pin-cited subsections isn't downloaded twice.  The spec
        # is "title:section:subsections"; key on the first two.
        if kind in _TEXT_STATUTE_KINDS and str(value).count(":") >= 2:
            title, section = str(value).split(":", 2)[:2]
            key = (kind, title, section)
        elif kind == "leghist":
            # A report is one file however many of its pages are cited; a
            # page of the Record is its own.
            spec = legislative_history.parse_spec(str(value))
            if spec.get("src") in ("rpt", "doc"):
                spec.pop("pin", None)
                value = legislative_history.make_spec(**spec)
            key = (kind, str(value))
        elif kind == "sec":
            # One entry a decision, however many of its pages are cited.
            value = sec_decisions.base_spec(str(value))
            key = (kind, value)
        elif kind == "book":
            # A trial once; a treatise's pages each by itself.
            key = (kind, old_books.base_spec(str(value)))
        else:
            key = (kind, str(value))
        if key in by_key:
            continue
        auth = Authority(kind, str(value))
        by_key[key] = auth
        out.append(auth)
    return out


def _name_in_link(link: str, cite: str) -> str:
    """The case name a case citation's link opens with — "Hollingsworth v.
    Perry" out of "Hollingsworth v. Perry, 558 U.S. 183, 190 (2010)", "Nken"
    out of "Nken, 556 U.S. at 432" or "Nken, at 433-34" — or "" when the link
    opens with the citation itself ("410 U.S. at 164", "Id. at 26").

    :func:`citations.detect_links` grows each case link back over the name
    that introduces it, and only over that, so the name is read from the link
    and never from the text before it: there, in a table of authorities, is
    the entry above, and in running text whatever the brief cited last.  The
    name runs to the comma before *cite*'s volume, before the "at" of a short
    form that gives no volume, or before a docket number ("Foxtons, Inc. v.
    Cirri Germain Realty, No. A-61210-05T3, 2008 WL 465653").  This is the
    name the resolver looks the case up by, so it is the one a lookup must be
    able to trust.
    """
    volume = re.escape(cite.split(" ", 1)[0])
    m = re.search(r",\s+(?=" + volume + r"\s|(?:supra\s*,\s*)?at\s|"
                  r"(?:Civ(?:il)?\.?\s*(?:A(?:ction)?\.?\s*)?|Case\s+)?"
                  r"Nos?\.\s)", link)
    if not m:
        return ""
    name = re.sub(r"\s+", " ", link[:m.start()]).strip(" ,;")
    if name.lower().rstrip(".") in ("id", "ibid"):
        return ""
    return name if re.search(r"[A-Za-z]{2}", name) else ""


_CAPTION_RE = re.compile(r"\svs?\.\s|^(?:in re|ex parte|matter of)\b",
                         re.IGNORECASE)


def _is_caption(name: str) -> bool:
    """Whether *name* is a case's whole caption ("Nken v. Holder", "In re
    Gault") rather than the one party a short form keeps ("Nken")."""
    return bool(_CAPTION_RE.search(name or ""))


def _adopt_name(auth: Authority, name: str) -> None:
    """Give *auth* the case name *name* when it has none yet, or has only the
    one party a short form keeps and *name* is the whole caption — "Nken v.
    Holder", wherever the brief cites it so, over "Nken"."""
    if name and (not auth.name
                 or (_is_caption(name) and not _is_caption(auth.name))):
        auth.name = name


def _cites_in_full(link: str, cite: str) -> bool:
    """Whether a link's text holds the citation *cite* itself ("93 S. Ct.
    705"), rather than a short form or a further pin cite of it."""
    def squeeze(s: str) -> str:
        return re.sub(r"\s+", "", s or "")
    return bool(cite) and squeeze(cite) in squeeze(link)


# The court/year parenthetical closing a citation's link: "(2010)", "(2d Cir.
# 2019)", "(U.S., Sept. 4, 2026)".
_LINK_YEAR_RE = re.compile(
    r"\((?:[^()]*?[\s.,])?((?:1[6-9]|20)\d{2})[a-z]?\)\s*$")


def _year_in_link(link: str) -> str:
    """The decision year in the court/year parenthetical a citation's link
    ends with ("Roe v. Wade, 410 U.S. 113, 152 (1973)" → "1973"), or "".  The
    link takes the parenthetical in, so the year is read there, not after."""
    m = _LINK_YEAR_RE.search(link or "")
    return m.group(1) if m else ""


def _recap_name(spec: str, link: str) -> str:
    """The name of the case an unpublished-opinion (RECAP) link cites: the
    caption its spec carries — the one the detector read where the brief
    cites the case in full — or else the name the link itself opens with
    ("Hoffman" out of "Hoffman, 2025 WL 1504376, at *4")."""
    try:
        fields = json.loads(spec)
    except ValueError:
        fields = {}
    if not isinstance(fields, dict):
        fields = {}
    return str(fields.get("name") or "") or _name_in_link(
        link, str(fields.get("cite") or ""))


def _year_after(text: str, end: int) -> str:
    """The decision year in the parenthetical after a citation ("… 113 (1973)"
    → "1973"), or ""."""
    m = re.search(r"^[^.()]{0,40}?\((?:[^)]*?\s)?(\d{4})[a-z]?\)",
                  text[end:end + 80])
    return m.group(1) if m else ""


# ---------------------------------------------------------------------------
# File naming
# ---------------------------------------------------------------------------

_UNSAFE_FILENAME_RE = re.compile(r'[\\/:*?"<>|\x00-\x1f]+')


def safe_filename(label: str, *, max_len: int = 180) -> str:
    """A filesystem-safe version of *label* that still reads like a citation:
    the Bluebook periods, commas, ``§`` and parentheses are kept; only the
    characters no file system allows are stripped."""
    name = _UNSAFE_FILENAME_RE.sub(" ", label or "")
    name = re.sub(r"\s+", " ", name).strip(" .")
    if len(name) > max_len:
        name = name[:max_len].rstrip(" .")
    return name or "authority"


def case_file_stem(name: str, cite: str, year: str = "") -> str:
    """A Bluebook file stem for a case from brief-scraped parts —
    ``Abbrev. Name, vol Rep page (year)`` — used only as a fallback when the
    resolver couldn't supply an authoritative citation."""
    parts: list[str] = []
    if name:
        try:
            abbr = bluebook_names.abbreviate_case_name(name)
        except Exception:
            abbr = name
        abbr = (abbr or name).strip()
        if abbr:
            parts.append(abbr)
    if cite:
        parts.append(cite)
    stem = ", ".join(parts) if parts else (cite or "case")
    if year:
        stem += f" ({year})"
    return safe_filename(stem)


# ---------------------------------------------------------------------------
# Resolution — the injected resolver does the fetching, we own the order
# ---------------------------------------------------------------------------

@dataclass
class _Resolved:
    """What resolving one authority produced."""
    data: Optional[bytes] = None
    ext: str = ""             # ".rtf" / ".txt" / ".pdf"
    source: str = ""          # where it came from (manifest)
    stem: str = ""            # authoritative Bluebook file stem (no extension)
    note: str = ""            # why nothing was saved


@dataclass
class AuthorityResult:
    authority: Authority
    ok: bool
    source: str = ""
    filename: str = ""
    detail: str = ""


@dataclass
class CompileSummary:
    results: list[AuthorityResult] = field(default_factory=list)
    zip_path: str = ""
    cancelled: bool = False

    @property
    def saved(self) -> int:
        return sum(1 for r in self.results if r.ok)

    @property
    def missing(self) -> int:
        return sum(1 for r in self.results if not r.ok)


def _resolve_case(resolver, auth: Authority) -> _Resolved:
    """A reporter-cited case.  Federal Appendix cites are pulled from
    static.case.law's JSON as text; everything else is exported as RTF from the
    Scholar cache, CourtListener, or (last) a Scholar search."""
    cite = auth.value
    # Federal Appendix: parse static.case.law's per-case JSON to text.
    if resolver.is_fed_appx(cite):
        got = resolver.fed_appx_text(cite)
        if got:
            text, stem = got
            return _Resolved(text.encode("utf-8"), ".txt",
                             "static.case.law (JSON)", stem=stem)
        # No JSON there — fall through to the ordinary RTF path.
    got = resolver.case_rtf(cite, auth.name)
    if got:
        rtf, stem, source = got
        return _Resolved(rtf.encode("ascii", "replace"), ".rtf", source,
                         stem=stem)
    return _Resolved(note="not found in the Google Scholar cache, on "
                          "CourtListener, or by a Google Scholar search")


def _resolve_recap(resolver, auth: Authority) -> _Resolved:
    """An unpublished opinion cited by docket / WL number — fetched from the
    RECAP/PACER archive."""
    got = resolver.recap_pdf(auth.value)
    if got:
        data, stem = got
        return _Resolved(data, ".pdf", "RECAP/PACER", stem=stem)
    try:
        dated = bool(json.loads(auth.value).get("date"))
    except (ValueError, AttributeError):
        dated = True
    if not dated:
        # Cited by docket, dated by its year alone: no day to tell the
        # opinion from the docket's other filings by.
        return _Resolved(note="unpublished opinion dated by its year alone "
                              "— RECAP can find its docket, not the opinion")
    return _Resolved(note="unpublished opinion not available on RECAP")


def _resolve_statute(resolver, auth: Authority) -> _Resolved:
    """A statute / rule / regulation / Constitution section (as text) or a
    Statutes at Large scan (PDF), named with the Bluebook citation of the
    provision itself."""
    label = ""
    try:
        label = resolver.authority_label(auth.kind, auth.value) or ""
    except Exception as exc:
        print(f"[brief] the label of {auth.value!r}: {exc}")
        label = ""
    if auth.kind in ("statpdf", "frpdf"):
        data = resolver.statute_pdf_bytes(auth.value)
        if data:
            source = (
                "Federal Register (GovInfo)"
                if auth.kind == "frpdf"
                else "Statutes at Large (GovInfo)"
            )
            return _Resolved(data, ".pdf", source,
                             stem=label or auth.value)
        label = (
            "Federal Register" if auth.kind == "frpdf"
            else "Statutes at Large"
        )
        return _Resolved(note=f"{label} PDF could not be downloaded")
    if auth.kind == "leghist":
        get = getattr(resolver, "leghist_pdf", None)
        data = get(auth.value) if get is not None else None
        if data:
            return _Resolved(data, ".pdf", "legislative history",
                             stem=label or auth.label())
        return _Resolved(note="no free copy of this legislative history "
                              "could be downloaded")
    if auth.kind in _TEXT_STATUTE_KINDS:
        loaded = resolver.statute_text(auth.kind, auth.value)
        if loaded:
            title, body = loaded
            if body and body.strip():
                heading = title or label
                header = f"{heading}\n{'=' * len(heading)}\n\n" if heading else ""
                return _Resolved((header + body).encode("utf-8"), ".txt",
                                 "official source", stem=label or title)
        return _Resolved(note="could not load the section text")
    if auth.kind == "sec":
        # HathiTrust admits browsers, not scripts: where to read it instead.
        return _Resolved(note="SEC decision — HathiTrust's scan opens only in "
                              "a web browser: " + sec_decisions.page_url(auth.value))
    if auth.kind == "book":
        return _Resolved(note=f"read it at {old_books.held_by(auth.value)}: "
                              + old_books.page_url(auth.value))
    return _Resolved(note=_NOTE_ONLY.get(auth.kind, "not a downloadable source"))


def _resolve(resolver, auth: Authority) -> _Resolved:
    if auth.kind == "cite":
        return _resolve_case(resolver, auth)
    if auth.kind == "recap":
        return _resolve_recap(resolver, auth)
    return _resolve_statute(resolver, auth)


def compile_to_zip(
    authorities: list[Authority],
    resolver,
    zip_path: str,
    *,
    progress: Optional[Callable[[int, int, str], None]] = None,
    should_cancel: Optional[Callable[[], bool]] = None,
) -> CompileSummary:
    """Resolve every *authority* and write the downloads into *zip_path*.

    ``progress(done, total, message)`` is called before each item.
    ``should_cancel()`` is polled between items.  A ``_MANIFEST.txt`` describing
    every authority is always added.  File names come from the resolver's
    authoritative Bluebook citation, falling back to the brief-scraped caption
    only when the resolver supplied none."""
    summary = CompileSummary(zip_path=zip_path)
    total = len(authorities)
    used_names: set[str] = set()

    with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as zf:
        for i, auth in enumerate(authorities):
            if should_cancel is not None and should_cancel():
                summary.cancelled = True
                break
            if progress is not None:
                progress(i, total, auth.label())
            try:
                res = _resolve(resolver, auth)
            except Exception as exc:   # a resolver failure must not sink the run
                res = _Resolved(note=f"error: {exc}")

            if res.data:
                stem = res.stem.strip() if res.stem else ""
                if not stem:
                    stem = (case_file_stem(auth.name, auth.value, auth.year)
                            if auth.kind == "cite" else auth.value)
                fname = _unique_name(used_names, safe_filename(stem), res.ext)
                try:
                    zf.writestr(fname, res.data)
                    summary.results.append(
                        AuthorityResult(auth, True, source=res.source,
                                        filename=fname))
                except Exception as exc:
                    summary.results.append(
                        AuthorityResult(auth, False,
                                        detail=f"could not write file: {exc}"))
            else:
                summary.results.append(
                    AuthorityResult(auth, False, detail=res.note))

        if progress is not None:
            progress(min(len(summary.results), total), total, "Writing manifest…")
        zf.writestr("_MANIFEST.txt", _manifest_text(summary))
    return summary


def _unique_name(used: set[str], stem: str, ext: str) -> str:
    """A zip member name that hasn't been used yet (append " (2)", " (3)", …)."""
    base = f"{stem}{ext}"
    if base.lower() not in used:
        used.add(base.lower())
        return base
    n = 2
    while True:
        cand = f"{stem} ({n}){ext}"
        if cand.lower() not in used:
            used.add(cand.lower())
            return cand
        n += 1


def _manifest_text(summary: CompileSummary) -> str:
    lines = [
        "Cited authorities compiled by GetCases",
        "=" * 40,
        f"Saved: {summary.saved}    Not found: {summary.missing}"
        + ("    (cancelled early)" if summary.cancelled else ""),
        "",
    ]
    saved = [r for r in summary.results if r.ok]
    missing = [r for r in summary.results if not r.ok]
    if saved:
        lines.append("Downloaded")
        lines.append("-" * 40)
        for r in saved:
            lines.append(f"  {r.filename}")
            lines.append(f"      {r.authority.label()}  —  {r.source}")
        lines.append("")
    if missing:
        lines.append("Not downloaded")
        lines.append("-" * 40)
        for r in missing:
            lines.append(f"  {r.authority.label()}")
            if r.detail:
                lines.append(f"      {r.detail}")
        lines.append("")
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# Offline self-test  (no Tk, no network — a fake resolver drives the ordering)
# ---------------------------------------------------------------------------

if __name__ == "__main__":  # pragma: no cover - offline smoke test
    import os
    import sys
    import tempfile

    failures = 0

    # --- collection & de-duplication ---
    brief = (
        "The Court relied on Roe v. Wade, 410 U.S. 113, 152 (1973), and again "
        "on 410 U.S. at 164.  See also In re Gault, 387 U.S. 1 (1967); "
        "42 U.S.C. § 1983; 42 U.S.C. § 1983(b); Fed. R. Civ. P. 56."
    )
    auths = collect_authorities(brief)
    cases = [a for a in auths if a.kind == "cite"]
    if not any(a.value == "410 U.S. 113" for a in cases):
        print("collect: Roe base cite missing", cases); failures += 1
    roe = next((a for a in cases if a.value == "410 U.S. 113"), None)
    if roe and (roe.name, roe.year) != ("Roe v. Wade", "1973"):
        print("collect: Roe caption/year ->", roe.name, roe.year); failures += 1
    if sum(1 for a in cases if a.value == "410 U.S. 113") != 1:
        print("collect: short form duplicated the case"); failures += 1
    if sum(1 for a in auths if a.kind == "usc") != 1:
        print("collect: statute pin-cite not de-duped"); failures += 1

    # --- Bluebook file stems ---
    if case_file_stem("Roe v. Wade", "410 U.S. 113", "1973") \
            != "Roe v. Wade, 410 U.S. 113 (1973)":
        print("stem: Roe wrong"); failures += 1
    if "/" in case_file_stem("A/B v. C", "1 F.2d 2", ""):
        print("stem: slash leaked into file name"); failures += 1

    # --- resolution routing & ordering, via a fake resolver ---
    class FakeResolver:
        def __init__(self, **kw):
            self.kw = kw
            self.calls: list[str] = []

        def is_fed_appx(self, cite):
            return "App'x" in cite or "App' x" in cite

        def fed_appx_text(self, cite):
            self.calls.append("fed_appx_text")
            if self.kw.get("appx"):
                return ("PER CURIAM. Affirmed.", "Ebrahimi v. Duffy, 1 F. App'x 2 (D.C. Cir. 2001)")
            return None

        def case_rtf(self, cite, name):
            self.calls.append("case_rtf")
            src = self.kw.get("rtf_source")
            if src:
                return ("{\\rtf1 body}", "Roe v. Wade, 410 U.S. 113 (1973)", src)
            return None

        def recap_pdf(self, spec):
            self.calls.append("recap_pdf")
            if self.kw.get("recap"):
                return (b"%PDF-1.4 recap", "Doe v. Roe, No. 21-1 (2d Cir. 2021)")
            return None

        def statute_text(self, kind, spec):
            return ("42 U.S.C. § 1983", "Every person who ...")

        def statute_pdf_bytes(self, url):
            return b"%PDF stat"

        def authority_label(self, kind, value):
            return {"usc": "42 U.S.C. § 1983"}.get(kind, value)

    # Fed. App'x -> JSON text, never the RTF path.
    r = FakeResolver(appx=True, rtf_source="should-not-be-used")
    res = _resolve_case(r, Authority("cite", "1 F. App'x 2"))
    if not (res.data and res.ext == ".txt" and "JSON" in res.source):
        print("route: Fed App'x not JSON->txt", res); failures += 1
    if "case_rtf" in r.calls:
        print("route: Fed App'x fell through to RTF", r.calls); failures += 1
    if not res.stem.startswith("Ebrahimi v. Duffy, 1 F. App'x 2"):
        print("route: Fed App'x stem wrong ->", res.stem); failures += 1

    # Regular case -> RTF from the resolver's chosen source.
    r = FakeResolver(rtf_source="CourtListener")
    res = _resolve_case(r, Authority("cite", "410 U.S. 113", name="Roe v. Wade"))
    if not (res.data and res.ext == ".rtf" and res.source == "CourtListener"):
        print("route: regular case not RTF", res); failures += 1
    if res.stem != "Roe v. Wade, 410 U.S. 113 (1973)":
        print("route: regular stem wrong ->", res.stem); failures += 1

    # Unpublished -> RECAP pdf.
    res = _resolve_recap(FakeResolver(recap=True), Authority("recap", "{}"))
    if not (res.data and res.ext == ".pdf" and res.source == "RECAP/PACER"):
        print("route: recap not pdf", res); failures += 1

    # Nothing found -> a note, no data.
    res = _resolve_case(FakeResolver(), Authority("cite", "1 X 1"))
    if res.data is not None or not res.note:
        print("route: missing case should note", res); failures += 1

    # --- end-to-end zip: names come from the resolver, not the brief ---
    tmp = tempfile.mkdtemp()
    zpath = os.path.join(tmp, "out.zip")
    test_auths = [
        # brief calls it "Wrong Name" but the resolver's citation must win:
        Authority("cite", "410 U.S. 113", name="Wrong Name", year="1999"),
        Authority("usc", "usc:42:1983:"),
        Authority("recap", "{}"),
        Authority("engrep", "x"),  # note-only
    ]
    zres = FakeResolver(rtf_source="Google Scholar (cache)", recap=True)
    seen: list = []
    summ = compile_to_zip(test_auths, zres, zpath,
                          progress=lambda d, t, m: seen.append((d, t, m)))
    with zipfile.ZipFile(zpath) as zf:
        names = zf.namelist()
    if not any(n == "Roe v. Wade, 410 U.S. 113 (1973).rtf" for n in names):
        print("zip: case not named from resolver citation ->", names); failures += 1
    if any("Wrong Name" in n for n in names):
        print("zip: brief's wrong name leaked into a file name", names); failures += 1
    if not any(n.startswith("42 U.S.C. § 1983") and n.endswith(".txt") for n in names):
        print("zip: statute misnamed ->", names); failures += 1
    if "_MANIFEST.txt" not in names:
        print("zip: no manifest", names); failures += 1
    if summ.saved != 3 or summ.missing != 1:
        print("zip: wrong counts", summ.saved, summ.missing); failures += 1

    if failures:
        print(f"\n{failures} check(s) failed")
        sys.exit(1)
    print("OK: brief_compiler self-test passed")
