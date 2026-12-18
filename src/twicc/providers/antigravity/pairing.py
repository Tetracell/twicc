"""Pair ``agy`` tool results with their calls.

A result line carries no id: a planner line with N ``tool_calls`` is followed by N ``GENERIC``
result lines in call order (``docs/plans/2026-12-17-antigravity-mvp-design.md``). The pairing is
therefore positional, and this module is its single definition, shared by the batch compute (which
feeds it every line in order) and the live compute (which rebuilds it from the few stored lines
since the open planner line). Django-free and pure.
"""

from __future__ import annotations

from twicc.providers.antigravity import transcript


def is_boundary(record: dict) -> bool:
    """A line that ends whatever planner step was open before it: a new planner line or a new request."""
    return record.get("type") in (transcript.TYPE_PLANNER_RESPONSE, transcript.TYPE_USER_INPUT)


class CallCursor:
    """The open planner step: its call ids, and how many results already took their slot."""

    __slots__ = ("calls", "next")

    def __init__(self) -> None:
        self.calls: list[str] = []
        self.next = 0

    def feed(self, record: dict) -> str | None:
        """Take the next line in order; for a result line, the id of the call it answers (else ``None``).

        A ``RUNNING`` placeholder takes its call's slot like any result (the real output arrives later
        as a ``SYSTEM_MESSAGE``, which answers no call). Results beyond the open step's calls pair
        with nothing.
        """
        kind = record.get("type")
        if kind == transcript.TYPE_PLANNER_RESPONSE:
            self.calls = [call.call_id for call in transcript.tool_calls(record)]
            self.next = 0
        elif kind == transcript.TYPE_USER_INPUT:
            self.calls = []
            self.next = 0
        elif kind == transcript.TYPE_GENERIC and self.next < len(self.calls):
            call_id = self.calls[self.next]
            self.next += 1
            return call_id
        return None


def result_call_id(preceding: list[dict], record: dict) -> str | None:
    """The call ``record`` answers, given the lines before it back to (and including) the last boundary, oldest first."""
    cursor = CallCursor()
    for earlier in preceding:
        cursor.feed(earlier)
    return cursor.feed(record)
