"""In place of the desktop's module of this name, which draws Spotlight's
dropdown: what :mod:`case_suggestions` takes from it is how a court is named
beside a case, and that is all there is here."""

from __future__ import annotations

from court_catalog import COURT_BLUEBOOK, court_as_of
from court_hints import SCOTUS_COURT_ID


def badge_text(court_id: str, decided: str = "") -> str:
    if court_id == SCOTUS_COURT_ID:
        return "SCOTUS"
    if court_id == "engrep":
        return "Eng. Rep."
    if not court_id:
        return ""
    return court_as_of(COURT_BLUEBOOK.get(
        court_id, court_id if "." in court_id else court_id.upper()), decided)


def badge_color(court_id: str) -> str:
    return "scotus" if court_id == SCOTUS_COURT_ID else "other"
