"""WebSocket handler for ``antigravity:<action>`` messages: none exist yet (read-only phase)."""

from __future__ import annotations

from collections.abc import AsyncIterator


class AntigravityWSHandler:
    def __init__(self, consumer):
        self.consumer = consumer

    async def get_connect_messages(self) -> AsyncIterator[dict]:
        """Nothing to send to a new client: no auth or usage state yet."""
        return
        yield  # pragma: no cover - makes this an async generator

    async def dispatch(self, action: str, content: dict) -> bool:
        return False
