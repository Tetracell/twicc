"""A live Antigravity session, driven through ``agy acp``.

ACP messages only drive the agent's state and its approvals. The conversation itself is read
from the transcript by the watcher, like any session started outside TwiCC.
"""

from __future__ import annotations

import asyncio
from collections import deque
import logging
import time
import uuid
from typing import Any, ClassVar

from twicc.agent import BaseAgent
from twicc.agent.states import AgentState, PendingRequest
from twicc.core.enums import Provider
from twicc.core.ui_messages import ui_message, ui_message_text
from twicc.providers.antigravity.acp import AcpClosed, AcpError
from twicc.providers.antigravity.artifacts import sync_conversation_artifacts
from twicc.providers.antigravity.connection import AcpConnection

logger = logging.getLogger(__name__)

# How long a stop waits for a cancelled turn to end by itself.
CANCEL_TIMEOUT = 3.0
CANCELLED_OUTCOME = {"outcome": {"outcome": "cancelled"}}

Prompt = str | list[dict[str, Any]]


def _to_prompt_blocks(prompt: Prompt) -> list[dict[str, Any]]:
    return [{"type": "text", "text": prompt}] if isinstance(prompt, str) else prompt


class AntigravityAgent(BaseAgent):
    provider: ClassVar[Provider] = Provider.ANTIGRAVITY

    def __init__(
        self, session_id: str, project_id: str, cwd: str, agent_settings, *,
        connection: AcpConnection, first_prompt: Prompt | None = None,
    ) -> None:
        super().__init__(session_id, project_id, cwd, agent_settings)
        self._connection = connection
        # The first message with its attachments list, built once the conversation id was known.
        self._first_prompt = first_prompt
        self._turn_task: asyncio.Task | None = None
        self._exit_task: asyncio.Task | None = None
        self._queued_prompts: deque[Prompt] = deque()
        self._stopping = False
        connection.on_update = self._on_update
        connection.on_permission = self._on_permission

    def get_pid(self) -> int | None:
        return self._connection.pid

    # ── lifecycle ─────────────────────────────────────────────────────────

    async def start(self, text: str, on_state_change, resume: bool, **kwargs: Any) -> None:
        self._state_change_callback = on_state_change
        self._exit_task = asyncio.create_task(self._watch_exit(), name="antigravity-acp-exit")
        prompt, self._first_prompt = self._first_prompt, None
        await self._begin_turn(text if prompt is None else prompt)

    async def send(self, text: Prompt, **kwargs: Any) -> bool:
        if self.state == AgentState.USER_TURN:
            await self._begin_turn(text)
            return True
        if self.state == AgentState.ASSISTANT_TURN and not self._stopping:
            self._queued_prompts.append(text)
            return True
        return False

    async def soft_interrupt(self) -> bool:
        if self.state != AgentState.ASSISTANT_TURN:
            return False
        # Drop queued follow-ups on cancel so stopping a turn doesn't immediately start another.
        self._queued_prompts.clear()
        try:
            await self._connection.peer.notify("session/cancel", {"sessionId": self.session_id})
        except AcpClosed:
            return False
        # ``agy`` waits for an answer to each permission request before it can end the turn.
        for request_id in list(self._pending_futures):
            self.resolve_pending_request(request_id, None)
        return True

    async def interrupt_or_kill(self, reason: str) -> None:
        if self.state == AgentState.DEAD:
            return
        self._stopping = True
        self._queued_prompts.clear()
        self._note_kill_reason(reason)
        self._cancel_all_pending_futures()
        turn = self._turn_task
        if reason != "shutdown" and not self._force_kill.is_set() and turn is not None and not turn.done():
            try:
                await self._connection.peer.notify("session/cancel", {"sessionId": self.session_id})
            except AcpClosed:
                pass
            else:
                await self._race_force(asyncio.shield(turn), CANCEL_TIMEOUT)
        await self._close()
        await self._transition_to_dead()

    async def _close(self) -> None:
        pid = self.get_pid()
        if not await self._connection.close() and pid is not None:
            await self._kill_system_process(pid)

    # ── turns ─────────────────────────────────────────────────────────────

    async def _begin_turn(self, prompt: Prompt) -> None:
        self.last_activity = time.time()
        try:
            await self._connection.apply_settings(self.session_id, self.agent_settings)
        except AcpClosed:
            await self._fail_process_exited()
            return
        except (AcpError, TimeoutError) as error:
            # Never send the message under other settings than the chosen ones.
            await self._fail_turn(getattr(error, "message", None) or "no answer to a settings change")
            return
        self.handoff_attempted = True
        # Written before the state says "working": an interrupt can then only follow the prompt.
        try:
            reply = await self._connection.peer.start_request(
                "session/prompt", {"sessionId": self.session_id, "prompt": _to_prompt_blocks(prompt)},
            )
        except AcpClosed:
            await self._fail_process_exited()
            return
        if not self._set_state(AgentState.ASSISTANT_TURN):
            return
        await self._notify_state_change()
        self._turn_task = self._spawn(self._finish_turn(reply), name=f"antigravity-turn-{self.session_id}")

    async def _finish_turn(self, reply: asyncio.Future) -> None:
        try:
            # No timeout: a turn lasts as long as the work and the approvals it waits for.
            await reply
        except AcpClosed:
            await self._fail_process_exited()
        except AcpError as error:
            await self._fail_turn(error.message)
        else:
            # Every stop reason (end of turn, cancelled, refusal, limit) gives the turn back.
            await asyncio.to_thread(sync_conversation_artifacts, self.session_id)
            self.last_activity = time.time()
            if self._stopping:
                return
            if self._queued_prompts:
                await self._begin_turn(self._queued_prompts.popleft())
                return
            if self._set_state(AgentState.USER_TURN):
                await self._notify_state_change()

    async def _watch_exit(self) -> None:
        """A process that dies between two turns has no pending request to report it."""
        await self._connection.process.wait()
        if self.state == AgentState.USER_TURN:
            await self._fail_process_exited()

    async def _fail_turn(self, detail: str) -> None:
        params = {"detail": detail}
        await self._fail(ui_message_text(f"Antigravity failed: {detail}", "backend.antigravity.turnFailed", params),
                         ui_message("backend.antigravity.turnFailed", params))

    async def _fail_process_exited(self) -> None:
        await self._fail(ui_message_text("The Antigravity process stopped.", "backend.antigravity.processExited"),
                         ui_message("backend.antigravity.processExited"))

    async def _fail(self, error: str, error_ui_message: dict) -> None:
        if self._stopping or self.state == AgentState.DEAD:
            return
        self._stopping = True
        self._queued_prompts.clear()
        logger.error("Antigravity session %s failed: %s\n%s", self.session_id, error, self._connection.stderr_tail())
        self.error = error
        self.error_ui_message = error_ui_message
        self._note_kill_reason("error")
        self._cancel_all_pending_futures()
        await self._close()
        await self._transition_to_dead()

    # ── from agy ──────────────────────────────────────────────────────────

    def _on_update(self, params: dict) -> None:
        self.last_activity = time.time()

    async def _on_permission(self, params: dict) -> dict:
        """Ask the user. The request resolves to an offered ``optionId``, or ``None`` to cancel."""
        call = params.get("toolCall") or {}
        tool_input = call.get("rawInput") or call.get("args")
        request = PendingRequest(
            request_id=str(uuid.uuid4()),
            request_type="tool_approval",
            tool_name=call.get("name") or call.get("title") or "tool",
            tool_input=tool_input if isinstance(tool_input, dict) else {},
            created_at=time.time(),
        )
        option_id = await self._await_pending_request(request)
        if option_id not in {option.get("optionId") for option in params.get("options") or ()}:
            return CANCELLED_OUTCOME
        return {"outcome": {"outcome": "selected", "optionId": option_id}}
