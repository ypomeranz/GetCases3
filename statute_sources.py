"""Where statutes, regulations, rules and the Constitution are read from.

Keyed by the kind a citation's action carries.  Each module offers the same
(a CITE_RE, cite_spec/spec_label, load_section(title, section), and a Doc with
paras/label/source_name/source_note/url/kind/bluebook_cite/neighbors), so one
window shows them all.
"""

from __future__ import annotations

import constitution
import ecfr
import fed_rules
import state_statutes
import us_code


# Registry of statute/rule sources, keyed by the action `kind` carried on a
# citation link.  Each module exposes the same contract (a CITE_RE,
# cite_spec/spec_label, load_section(title, section), and a Doc with
# paras/label/source_name/source_note/url/kind/bluebook_cite/neighbors), so
# one viewer serves them all.  ``SOURCE_HOST`` is only the name shown in the
# "Fetching … from <host>" status line.
STATUTE_SOURCES: dict[str, object] = {
    "usc": us_code,
    "cfr": ecfr,
    "rule": fed_rules,
    "statestat": state_statutes,  # in-app state statutes (CA; more to follow)
    "const": constitution,        # U.S. Constitution (bundled text)
}
SOURCE_HOST: dict[str, str] = {
    "usc": "uscode.house.gov",
    "cfr": "ecfr.gov",
    "rule": "law.cornell.edu",
    "statestat": "the official source",
    "const": "the U.S. Constitution",
}
