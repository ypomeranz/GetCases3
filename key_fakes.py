"""Pressing keys in a test's window."""

import re


def press(widget, key: str) -> None:
    """Run what is bound to *key* on *widget*, "Return" say.  Tk drops a key
    sent to a window that does not have the keyboard, and a test can neither
    count on having it nor take it from whoever is at the machine."""
    for command in re.findall(r"\[(\d\S+) ", widget.bind(f"<{key}>")):
        widget.tk.call(command, *["0"] * len(widget._subst_format))
