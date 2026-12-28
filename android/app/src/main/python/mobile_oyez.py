"""What the Android app shows of Oyez's record of a Supreme Court case: how each
Justice voted, and its summary.  Finding the record is the desktop app's own
code (oyez.py)."""

from __future__ import annotations

import oyez
from case_records import scotus_docket_tokens


def _justice(justice) -> dict:
    return {"name": justice.name, "last": justice.last,
            "wrote": justice.wrote,
            "portrait": justice.portrait}


def _vote(decision) -> dict:
    majority, dissent = decision.majority, decision.dissent
    counted = None not in (decision.majority_count, decision.minority_count)
    return {"holding": decision.description,
            "split": (decision.vote_line if counted
                      else f"{len(majority)}\u2013{len(dissent)}"),
            "type": decision.decision_type, "winner": decision.winning_party,
            "majority": [_justice(j) for j in majority],
            "dissent": [_justice(j) for j in dissent],
            "other": [_justice(j) for j in decision.other]}


def record(ref: dict) -> "dict | None":
    """Oyez's record of the case *ref* names, or None.

    ``votes`` has one entry for each question the Court decided, with its own
    ``majority`` and ``dissent``: a fractured case has several, and they are
    never merged.  Where Oyez has no votes, ``authors`` says who wrote."""
    dockets = sorted(scotus_docket_tokens(ref.get("docket"))) or list(
        ref.get("dockets") or [])
    cites = [c for c in (str(ref.get("cite") or "").split("@")[0],
                         *(ref.get("cites") or [])) if c]
    case = oyez.lookup(cites=cites, name=ref.get("name") or "",
                       year=str(ref.get("year") or ""), dockets=dockets)
    if case is None or not case.is_substantive:
        return None
    return {"name": case.name, "citation": case.citation, "court": case.court,
            "url": case.web_url, "about": case.description,
            "question": case.question, "facts": case.facts,
            "conclusion": case.conclusion,
            "votes": [_vote(d) for d in case.voted_decisions],
            "authors": [{"kind": o.kind, "last": o.last}
                        for o in case.opinions],
            "arguments": [a.title for a in case.oral_arguments]}
