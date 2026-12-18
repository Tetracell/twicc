"""WebSocket handler for ``antigravity:<action>`` messages."""

from __future__ import annotations

import logging
from collections.abc import AsyncIterator

from twicc.core.enums import Provider

logger = logging.getLogger(__name__)

# The ``optionId``s ``agy`` offers: this call only.
DECISIONS = ("allow", "deny")


class AntigravityWSHandler:
    def __init__(self, consumer):
        self.consumer = consumer

    async def get_connect_messages(self) -> AsyncIterator[dict]:
        """Nothing to send to a new client: no auth or usage state."""
        return
        yield  # pragma: no cover - makes this an async generator

    async def dispatch(self, action: str, content: dict) -> bool:
        if action != "pending_request_response":
            return False
        session_id = content.get("session_id")
        request_id = content.get("request_id")
        decision = content.get("decision")
        if not isinstance(session_id, str) or not isinstance(request_id, str) or decision not in DECISIONS:
            logger.warning("antigravity:pending_request_response: malformed message for session %s", session_id)
            return True

        from twicc.agent.registry import get_agent_manager_registry

        manager = get_agent_manager_registry().get(Provider.ANTIGRAVITY)
        if not await manager.resolve_pending_request(session_id, request_id, decision):
            logger.warning("No pending Antigravity request %s for session %s", request_id, session_id)
        return True
