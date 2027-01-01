"""Pure helpers for user-edited base case citations.

The GUI persists the returned mapping in its ordinary local config file.  This
module deliberately has no tkinter dependency so identity matching and pin-cite
insertion can be regression-tested headlessly.
"""

from __future__ import annotations

import re
import urllib.parse
from typing import Iterable

import citations
import docket_numbered
import neutral_cites
from bluebook_parentheticals import (
    join_parentheticals,
    split_trailing_parentheticals,
)


def clean_base_citation(value: str) -> str:
    """Whitespace-normalized base citation with an optional final full stop
    removed.  Internal punctuation (including entity abbreviations) is kept.
    """
    value = re.sub(r"\s+", " ", value or "").strip()
    if value.endswith(")."):
        value = value[:-1]
    elif re.search(r"\d\.$", value):
        value = value[:-1]
    return value


def _reporter_keys(value: str) -> tuple[str, ...]:
    """Canonical and legacy identity keys for the first reporter cite."""
    match = citations.find_case_citation(value or "", permissive=True)
    if not match:
        return ()
    prefix = f"cite:{int(match.group(1))}:"
    suffix = f":{int(match.group(3))}"
    return tuple(
        prefix + reporter + suffix
        for reporter in citations.reporter_normalized_variants(match.group(2))
    )


def citation_identity_keys(
    item: dict | None,
    primary_cite: str = "",
    parallel_cites: Iterable[str] = (),
    scholar_url: str = "",
) -> list[str]:
    """Stable local keys for one opinion, strongest first.

    Every known reporter citation is included, so an override saved while the
    regional reporter is selected is also found when the same case is later
    opened through its official or alternate reporter.
    """
    item = item or {}
    out: list[str] = []

    cluster = item.get("cluster_id") or item.get("id")
    if cluster:
        out.append(f"cl:{cluster}")

    values: list[str] = [primary_cite]
    values.extend(str(v) for v in parallel_cites or ())
    values.extend(str(v) for v in (item.get("citation") or ()))
    for value in values:
        for key in _reporter_keys(value):
            if key not in out:
                out.append(key)

    try:
        case_id = (urllib.parse.parse_qs(
            urllib.parse.urlparse(scholar_url or "").query
        ).get("case") or [""])[0].strip()
    except Exception:
        case_id = ""
    if case_id:
        out.append(f"scholar:{case_id}")
    return out


def find_override(saved: object, keys: Iterable[str]) -> str:
    """First nonempty override associated with any identity key."""
    if not isinstance(saved, dict):
        return ""
    for key in keys:
        value = clean_base_citation(str(saved.get(key) or ""))
        if value:
            return value
    return ""


def update_overrides(
    saved: object, keys: Iterable[str], base_citation: str
) -> dict[str, str]:
    """Return an updated override map.  An empty citation removes the known
    keys and restores automatic Bluebooking for the opinion.
    """
    out = dict(saved) if isinstance(saved, dict) else {}
    value = clean_base_citation(base_citation)
    for key in keys:
        if value:
            out[key] = value
        else:
            out.pop(key, None)
    return out


# What an opinion no report has numbered is cited by instead: its docket
# number, "No. 25-459", or a volume whose page is not known, "610 U.S. ___".
_UNREPORTED_RE = re.compile(
    r"\bNos?\.\s*\d{1,3}(?:[-‐‑–—]|\s?A\s?)\d{1,5}\b|\b\d+\s+U\.\s?S\.\s+_{2,}")


def _find_citation(text: str) -> "re.Match | None":
    """Where *text*, a citation the reader has edited, says where the case
    is to be found."""
    return (citations.find_case_citation(text, permissive=True)
            or _UNREPORTED_RE.search(text))


def _own_number(text: str) -> "re.Match | None":
    """The number its court gave the opinion *text* cites: "2016 UT 20"."""
    return (docket_numbered.WRITTEN_RE.search(text)
            or neutral_cites.CITE_RE.search(text))


def add_pin_to_base(base_citation: str, pin: str | None) -> str:
    """Insert *pin* after the first reporter citation in a user-edited base.

    ``Deslandes v. McDonald's USA, LLC, 81 F.4th 699 (7th Cir. 2023)`` thus
    receives ``, 703`` before its court/year parenthetical.  A pin on the
    reporter's first page repeats it (rule 3.2(a): ``81 F.4th 699, 699``), as
    the automatic citation path does.
    """
    base = clean_base_citation(base_citation)
    pin = (pin or "").strip()
    if not pin:
        return base
    number = _own_number(base)
    if number and pin.startswith("¶"):
        return (base[:number.start()]
                + docket_numbered.with_paragraph(number.group(), pin)
                + base[number.end():])
    match = _find_citation(base)
    if not match:
        return base
    return base[:match.end()] + f", {pin}" + base[match.end():]


def split_name_from_citation(base_citation: str) -> tuple[str, str]:
    """Split a case name from the roman remainder for rich-text italics."""
    base = clean_base_citation(base_citation)
    found = [m for m in (_own_number(base), _find_citation(base)) if m]
    if not found:
        return base, ""
    prefix = base[:min(m.start() for m in found)]
    name = prefix.rstrip(" ,")
    return name, base[len(name):]


def edited_citation_parts(
    base_citation: str,
    pin: str | None = None,
    suffix_parentheticals: Iterable[str] = (),
) -> tuple[str, str, str]:
    """(name, rest, history) of a user-edited base with *pin* added and the
    *suffix_parentheticals* (a writer's, "footnote omitted") placed among
    the base's own parentheticals in Bluebook rule 1.5(b) order — ahead of
    any prior or subsequent history the base ends with, which is returned
    apart (", aff'd, 2 U.S. 3 (1991)") so a parenthetical can still be set
    before it.  No final period."""
    value = add_pin_to_base(base_citation, pin)
    match = _find_citation(value)
    core, own, history = split_trailing_parentheticals(
        value, match.end() if match else 0)
    name, rest = split_name_from_citation(core)
    # One the edited base already gives is not given again: an opinion in
    # chambers edited to read "… (2012) (Roberts, C.J., in chambers)".
    given = {re.sub(r"\s+", " ", p).strip().lower() for p in own}
    rest += join_parentheticals((*own, *(
        p for p in suffix_parentheticals
        if re.sub(r"\s+", " ", p or "").strip().lower() not in given)))
    return name, rest, history


def format_edited_citation(
    base_citation: str,
    pin: str | None = None,
    suffix_parentheticals: Iterable[str] = (),
) -> tuple[str, str]:
    """Plain citation and its name/rest split after pin and writer notes."""
    name, rest, history = edited_citation_parts(
        base_citation, pin, suffix_parentheticals)
    return f"{name}{rest}{history}.", name

