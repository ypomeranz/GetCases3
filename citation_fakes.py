"""A case's citation as the reader's tests need one: the facts given, with no
opinion read for them.  Used by the tests only."""

from __future__ import annotations

from opinion_citation import OpinionCitation
from opinion_copies import OTHER, SCHOLAR, OpinionCopies, OpinionCopy
from opinion_writers import OpinionWriters


def copies(blocks=None, *, scholar: bool = True, url: str = "",
           **known) -> OpinionCopies:
    """A reader's copies of an opinion: the one of these *blocks*, from
    Google Scholar's *url* or, not *scholar*, from another source."""
    if scholar:
        return OpinionCopies(OpinionCopy(SCHOLAR, url=url,
                                         blocks=blocks or [], **known))
    return OpinionCopies(OpinionCopy(
        OTHER, "CourtListener", url=url,
        **{"kind": "courtlistener", "blocks": blocks or [], **known}))


def citation(facts: dict, *, header_cites=(), edited: str = "",
             item: "dict | None" = None, url: str = "",
             is_scotus: bool = False) -> OpinionCitation:
    """The citation these *facts* make, of a case with these *header_cites*
    printed above it."""
    made = object.__new__(OpinionCitation)
    made._item = dict(item or {})
    made._url = url
    made.facts = {"_is_scotus": is_scotus, **facts}
    made.header_cites = list(header_cites)
    made._read_from = None
    made._readings = []
    made.keys = []
    made.edited = edited
    return made


def writers(*parts, is_scotus: bool = False) -> OpinionWriters:
    """The writers of an opinion of these *parts*."""
    return OpinionWriters(lambda: list(parts), is_scotus)


def cited_reader(facts: dict, *parts, **known):
    """A reader with nothing but the citation these *facts* make (see
    :func:`citation`) and the *parts* on show."""
    from courtlistener_gui import _ScholarTextWindow
    reader = object.__new__(_ScholarTextWindow)
    reader._item = dict(known.get("item") or {})
    reader.citation = citation(facts, **known)
    reader.copies = copies(url=known.get("url", ""))
    reader._writers = OpinionWriters(
        lambda: list(parts), reader.citation.is_scotus,
        lambda: reader.citation.facts.get("court_id", ""))
    return reader
