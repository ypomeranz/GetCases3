"""Straight quotation marks and apostrophes made typographic."""

from __future__ import annotations

_D_OPEN, _D_CLOSE = "“", "”"   # " "
_S_OPEN, _S_CLOSE = "‘", "’"   # ' '
# Characters that typically precede an opening quote: start of text,
# whitespace, opening brackets, dashes, or another (already-curled) quote.
_QUOTE_OPENERS = set(" \t\n\r\f([{-–—" + _D_OPEN + _S_OPEN + "'\"")


def educate_quotes(text: str) -> str:
    """
    Convert straight quotes to typographic open/close quotes
    (SmartyPants-style heuristics).

    A quote is treated as opening when it follows the start of the text,
    whitespace, an opening bracket, a dash, or another opening quote
    (covering nested quotes like "'…'"); otherwise it closes.  A single
    quote between/after letters is an apostrophe (don't, Jones'), and one
    before a digit is a decade contraction ('70s).  Typewriter-style
    backtick openers — GPO statute text quotes terms as `term' (``…'' for
    doubles) — become proper opening quotes so they pair with the curled
    close instead of showing as grave accents.
    """
    text = (text.replace("``", _D_OPEN).replace("''", _D_CLOSE)
            .replace("`", _S_OPEN))
    out = list(text)
    double_depth = 0
    for i, ch in enumerate(text):
        if ch == _D_OPEN:
            double_depth += 1
            continue
        if ch == _D_CLOSE:
            double_depth = max(0, double_depth - 1)
            continue
        if ch == '"':
            prev = out[i - 1] if i else ""
            nxt = text[i + 1] if i + 1 < len(text) else ""
            # Whitespace normally introduces an opening quotation, but it can
            # also sit between nested closing marks: ``... Nation.' " Brief``.
            # In that position the following whitespace/end (or closing
            # punctuation) is stronger evidence than the preceding space.  If
            # the immediate look-ahead is itself ambiguous (the opening outer
            # quote may also be followed by a space), the unmatched double-
            # quote depth decides whether this mark opens or closes the pair.
            visible_text_follows = bool(
                nxt and not nxt.isspace() and nxt not in ".,;:!?)]}"
            )
            j = i - 1
            while j >= 0 and out[j].isspace():
                j -= 1
            nested_single_just_closed = bool(
                j >= 0 and out[j] == _S_CLOSE and double_depth > 0
            )
            opens = (
                not prev
                or (prev in _QUOTE_OPENERS and not prev.isspace())
                or (prev.isspace() and (
                    not nested_single_just_closed
                    and (visible_text_follows or double_depth == 0)
                ))
            )
            out[i] = _D_OPEN if opens else _D_CLOSE
            double_depth = double_depth + 1 if opens else max(
                0, double_depth - 1)
        elif ch == "'":
            prev = out[i - 1] if i else ""
            nxt = text[i + 1] if i + 1 < len(text) else ""
            if prev and prev.isalnum():
                out[i] = _S_CLOSE      # apostrophe: don't, Jones', App'x
            elif nxt.isdigit():
                out[i] = _S_CLOSE      # decade contraction: '70s
            elif (not prev or prev in _QUOTE_OPENERS) and nxt and not nxt.isspace():
                out[i] = _S_OPEN
            else:
                out[i] = _S_CLOSE
    return "".join(out)
