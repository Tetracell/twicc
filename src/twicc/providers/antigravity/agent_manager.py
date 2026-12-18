"""Start, resume and message Antigravity agents."""

from __future__ import annotations

import logging
from typing import Any, ClassVar

from twicc.agent import BaseAgent, BaseAgentManager
from twicc.agent.exceptions import SendDeliveryError
from twicc.agent.states import AgentState
from twicc.core.enums import Provider
from twicc.core.ui_messages import ui_message, ui_message_text
from twicc.providers.antigravity import launches
from twicc.providers.antigravity.agent import AntigravityAgent
from twicc.providers.antigravity.connection import AcpConnection

logger = logging.getLogger(__name__)


def _delivery_error(message: str, key: str) -> SendDeliveryError:
    return SendDeliveryError(ui_message_text(message, key), ui_message=ui_message(key))


def _refuse_attachments(images, documents, attachment_plan) -> None:
    if images or documents or (attachment_plan is not None and attachment_plan.entries):
        raise _delivery_error("Antigravity sessions take no attachment yet.", "backend.antigravity.noAttachments")


class AntigravityAgentManager(BaseAgentManager):
    provider: ClassVar[Provider] = Provider.ANTIGRAVITY

    async def create_session(
        self, session_id: str, project_id: str, cwd: str, text: str, settings, *,
        images=None, documents=None, admission=None, attachment_plan=None, **kwargs: Any,
    ) -> str:
        """Start a new conversation for the draft ``session_id`` and return the id ``agy`` gave it."""
        _refuse_attachments(images, documents, attachment_plan)
        async with self._lock:
            self._check_creation_claim(session_id, admission)
            return await self._start_agent(
                session_id, project_id, cwd, text, resume=False, settings=settings, admission=admission,
            )

    async def send_to_session(
        self, session_id: str, project_id: str, cwd: str, text: str, settings, *,
        images=None, documents=None, attachment_plan=None, **kwargs: Any,
    ) -> bool:
        """Send a message to a session, resuming it when no agent holds it.

        Returns ``False`` for an update of the settings alone.
        """
        _refuse_attachments(images, documents, attachment_plan)
        async with self._lock:
            self._check_creation_claim(session_id)
            agent = self._agents.get(session_id)
            if agent is not None and agent.state == AgentState.DEAD:
                del self._agents[session_id]
                agent = None
            if agent is not None:
                agent.agent_settings = settings
                if not text:
                    return False
                if not await agent.send(text):
                    raise _delivery_error(
                        "Antigravity is still working on the previous message.",
                        "backend.antigravity.turnInProgress",
                    )
                return True
            if not text:
                return False
            await self._start_agent(session_id, project_id, cwd, text, resume=True, settings=settings)
            return True

    async def _create_agent(
        self, session_id: str, project_id: str, cwd: str, *, resume: bool, settings, **kwargs: Any,
    ) -> BaseAgent:
        connection = AcpConnection()
        try:
            conversation_id = await connection.open(cwd, session_id if resume else None)
            launches.remember(conversation_id, cwd)
            return AntigravityAgent(conversation_id, project_id, cwd, settings, connection=connection)
        except BaseException:
            pid = connection.pid
            if not await connection.close() and pid is not None:
                logger.warning("agy (pid %s) did not leave after a failed start; killing it", pid)
                connection.process.kill()
            raise

    async def _check_agent_timeout(self, agent: BaseAgent, current_time: float) -> tuple[str, float, int] | None:
        return self._state_based_timeout(agent, current_time)
