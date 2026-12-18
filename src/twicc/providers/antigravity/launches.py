"""The working directory of the conversations TwiCC started in this process.

The transcript does not name its project and ``conversation_summaries.db`` gets its row late.
For a session TwiCC launched, the directory is known from the start. Django-free.
"""

from __future__ import annotations

_cwds: dict[str, str] = {}


def remember(conversation_id: str, cwd: str) -> None:
    _cwds[conversation_id] = cwd


def launch_cwd(conversation_id: str) -> str | None:
    return _cwds.get(conversation_id)
