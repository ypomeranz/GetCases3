"""Making a file as a test needs it: there and then, on the test's own
thread.  Used by the tests only."""

from __future__ import annotations


def at_once(parent, work, done, failed) -> None:
    """In place of :func:`output_jobs.start`."""
    try:
        answer = work()
    except Exception as exc:
        failed(exc)
    else:
        done(answer)
