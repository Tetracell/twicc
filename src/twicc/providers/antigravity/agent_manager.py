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
from twicc.providers.antigravity.attachments import prompt_blocks
from twicc.providers.antigravity.connection import AcpConnection

logger = logging.getLogger(__name__)


def _delivery_error(message: str, key: str) -> SendDeliveryError:
    return SendDeliveryError(ui_message_text(message, key), ui_message=ui_message(key))


def _refuse_legacy_attachments(images, documents) -> None:
    """``agy`` gets composer attachments as files only: the legacy native image and document fields are refused."""
    if images or documents:
        raise _delivery_error("Antigravity sessions take attachments as files only.", "backend.antigravity.filesOnly")


def _has_entries(attachment_plan) -> bool:
    return attachment_plan is not None and bool(attachment_plan.entries)


class AntigravityAgentManager(BaseAgentManager):
    provider: ClassVar[Provider] = Provider.ANTIGRAVITY

    async def create_session(
        self, session_id: str, project_id: str, cwd: str, text: str, settings, *,
        images=None, documents=None, admission=None, attachment_plan=None, **kwargs: Any,
    ) -> str:
        """Start a new conversation for the draft ``session_id`` and return the id ``agy`` gave it.

        Composer attachments are prepared here, before the lock and off the event loop: the
        conversation id only exists once ``agy`` opened the session, so ``_create_agent``
        finishes them for that id. This method owns the pre-copies and always discards them.
        """
        _refuse_legacy_attachments(images, documents)
        if not _has_entries(attachment_plan):
            async with self._lock:
                self._check_creation_claim(session_id, admission)
                return await self._start_agent(
                    session_id, project_id, cwd, text, resume=False, settings=settings, admission=admission,
                )
        from twicc.core.services.attachments import committer

        # Refuse a creation id that is already claimed before preparing anything.
        self._check_creation_claim(session_id, admission)
        prepared = await self._prepare_attachment_plan(attachment_plan, session_id=None)
        try:
            async with self._lock:
                self._check_creation_claim(session_id, admission)
                return await self._start_agent(
                    session_id, project_id, cwd, text, resume=False, settings=settings, admission=admission,
                    prepared_attachments=prepared,
                )
        finally:
            committer.discard_prepared(prepared)

    async def send_to_session(
        self, session_id: str, project_id: str, cwd: str, text: str, settings, *,
        images=None, documents=None, attachment_plan=None, **kwargs: Any,
    ) -> bool:
        """Send a message to a session, resuming it when no agent holds it.

        Returns ``False`` for an update of the settings alone.
        """
        _refuse_legacy_attachments(images, documents)
        if _has_entries(attachment_plan):
            busy = self._agents.get(session_id)
            # Cheap early refusal: committing files for a message that cannot be sent is wasted.
            if busy is not None and busy.state not in (
                AgentState.USER_TURN, AgentState.ASSISTANT_TURN, AgentState.DEAD,
            ):
                raise _delivery_error(
                    "Antigravity is still working on the previous message.",
                    "backend.antigravity.turnInProgress",
                )
            content = await self._commit_attachment_plan(attachment_plan, session_id=session_id, text=text)
            text = prompt_blocks(content)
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
        self, session_id: str, project_id: str, cwd: str, *, resume: bool, settings,
        prepared_attachments=None, initial_text: str | None = None, **kwargs: Any,
    ) -> BaseAgent:
        if resume and prepared_attachments is not None:
            raise ValueError("prepared_attachments are only finished by a new session, never by a resume")
        connection = AcpConnection()
        try:
            conversation_id = await connection.open(cwd, session_id if resume else None, mcp_session_id=session_id)
            if not resume:
                from twicc.mcp.identity import register_draft_alias

                register_draft_alias(session_id, conversation_id)
            launches.remember(conversation_id, cwd)
            first_prompt = None
            if prepared_attachments is not None:
                from twicc.core.services.attachments import committer

                # Promoted into the conversation's own attachments folder, now that its id exists.
                content = committer.finish_attachments(
                    prepared_attachments, session_id=conversation_id, text=initial_text or "",
                )
                first_prompt = prompt_blocks(content)
            return AntigravityAgent(
                conversation_id, project_id, cwd, settings, connection=connection, first_prompt=first_prompt,
            )
        except BaseException:
            pid = connection.pid
            if not await connection.close() and pid is not None:
                logger.warning("agy (pid %s) did not leave after a failed start; killing it", pid)
                connection.process.kill()
            raise

    async def _check_agent_timeout(self, agent: BaseAgent, current_time: float) -> tuple[str, float, int] | None:
        return self._state_based_timeout(agent, current_time)
