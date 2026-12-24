"""The Antigravity agent over a fake ``agy acp`` process: turns, approvals, interrupt and stop."""

import asyncio
import json
import os
import sys
from pathlib import Path

import pytest

from tests.antigravity_support import registered  # noqa: F401 - a fixture
from tests.db_write_helpers import run_with_direct_writes
from twicc.agent.states import AgentState
from twicc.core.enums import Provider
from twicc.providers.antigravity import connection as connection_module
from twicc.providers.antigravity.agent import AntigravityAgent
from twicc.providers.antigravity.agent_manager import AntigravityAgentManager
from twicc.providers.antigravity.bin import AcpCommand
from twicc.providers.antigravity.connection import AcpConnection
from twicc.providers.helpers import AgentSettings, get_provider_helpers

FAKE = str(Path(__file__).with_name("fake_agy_acp.py"))


@pytest.fixture(autouse=True)
def fake_agy(monkeypatch):
    monkeypatch.setattr(
        connection_module, "build_acp_command", lambda: AcpCommand([sys.executable, FAKE], dict(os.environ)),
    )


async def until(condition):
    async with asyncio.timeout(10):
        while not condition():
            await asyncio.sleep(0.01)


async def start(text, tmp_path, settings=AgentSettings()):
    connection = AcpConnection()
    session_id = await connection.open(str(tmp_path))
    agent = AntigravityAgent(session_id, "project", str(tmp_path), settings, connection=connection)
    states = []

    async def on_state_change(changed):
        states.append(changed.state)

    await agent.start(text, on_state_change, resume=False)
    return agent, states


@pytest.mark.asyncio
async def test_a_turn_gives_the_hand_back_and_the_process_stays(tmp_path):
    agent, states = await start("hello", tmp_path)
    await until(lambda: agent.state == AgentState.USER_TURN)
    assert agent.session_id == "conversation-1"
    assert states == [AgentState.ASSISTANT_TURN, AgentState.USER_TURN]
    assert agent.get_pid() is not None

    await agent.interrupt_or_kill("manual")
    assert agent.state == AgentState.DEAD
    assert agent.error is None
    assert agent.get_pid() is None


@pytest.mark.asyncio
@pytest.mark.parametrize(("answer", "expected"), [
    ("deny", '{"optionId": "deny", "outcome": "selected"}'),
    ("not offered", '{"outcome": "cancelled"}'),
])
async def test_a_permission_request_waits_for_the_user(tmp_path, answer, expected):
    agent, _ = await start("permission", tmp_path)
    await until(lambda: agent._pending_requests)
    (request,) = agent._pending_requests.values()
    assert (request.tool_name, request.tool_input) == ("run_command", {"CommandLine": "ls"})
    assert agent.resolve_pending_request(request.request_id, answer)
    # The fake reports the outcome it received as the turn's error.
    await until(lambda: agent.state == AgentState.DEAD)
    assert expected in agent.error
    assert agent.error_ui_message["key"] == "backend.antigravity.turnFailed"


@pytest.mark.asyncio
async def test_soft_interrupt_ends_the_turn_and_keeps_the_session(tmp_path):
    agent, _ = await start("wait", tmp_path)
    assert await agent.soft_interrupt()
    await until(lambda: agent.state == AgentState.USER_TURN)
    assert await agent.send("again")
    await until(lambda: agent.state == AgentState.USER_TURN)
    await agent.interrupt_or_kill("manual")


@pytest.mark.asyncio
async def test_a_message_sent_mid_turn_is_queued_and_runs_next(tmp_path):
    agent, states = await start("wait", tmp_path)
    assert agent.state == AgentState.ASSISTANT_TURN
    # Queue a follow-up that will fail with config changes, proving it runs right after the first turn ends.
    assert await agent.send("config") is True
    assert len(agent._queued_prompts) == 1

    # End the first turn cleanly; the queued prompt should start immediately without visiting USER_TURN.
    await agent._connection.peer.notify("session/cancel", {"sessionId": agent.session_id})
    await until(lambda: agent.state == AgentState.DEAD)
    assert AgentState.USER_TURN not in states
    assert agent.error_ui_message["params"]["detail"] == "[]"


@pytest.mark.asyncio
async def test_soft_interrupt_clears_queued_messages(tmp_path):
    agent, _ = await start("wait", tmp_path)
    assert await agent.send("queued-1") is True
    assert len(agent._queued_prompts) == 1
    assert await agent.soft_interrupt() is True
    assert len(agent._queued_prompts) == 0
    await until(lambda: agent.state == AgentState.USER_TURN)
    await agent.interrupt_or_kill("manual")


@pytest.mark.asyncio
async def test_settings_are_set_before_the_prompt_and_only_when_they_change(tmp_path):
    chosen = AgentSettings(selected_model="gemini-4-hydrogen", effort="high", permission_mode="plan")
    agent, _ = await start("hello", tmp_path, chosen)
    await until(lambda: agent.state == AgentState.USER_TURN)
    agent.agent_settings = chosen._replace(effort="low")
    # The fake reports the values it was given as the turn's error.
    assert await agent.send("config")
    await until(lambda: agent.state == AgentState.DEAD)
    # "high" is what the session already had: it is not sent.
    changes = [["model", "gemini-4-hydrogen"], ["mode", "plan"], ["thought_level", "low"]]
    assert agent.error_ui_message["params"]["detail"] == json.dumps(changes)


@pytest.mark.asyncio
async def test_a_rejected_setting_keeps_the_message_back(tmp_path):
    agent, states = await start("hello", tmp_path, AgentSettings(selected_model="unknown"))
    assert agent.state == AgentState.DEAD
    assert not agent.handoff_attempted
    assert "Unknown model ID" in agent.error
    assert AgentState.ASSISTANT_TURN not in states


@pytest.mark.asyncio
async def test_a_process_that_dies_fails_the_session(tmp_path):
    agent, _ = await start("die", tmp_path)
    await until(lambda: agent.state == AgentState.DEAD)
    assert agent.kill_reason == "error"
    assert agent.error_ui_message["key"] == "backend.antigravity.processExited"


@pytest.mark.django_db(transaction=True)
def test_the_manager_binds_the_draft_and_resumes_a_stopped_session(tmp_path, registered):
    run_with_direct_writes(lambda: _drive_the_manager(tmp_path))


async def _drive_the_manager(tmp_path):
    from twicc.core.models import ProcessRun
    from twicc.pending_titles import get_pending_title, set_pending_title
    from twicc.providers.antigravity import launches

    manager = AntigravityAgentManager()
    settings = get_provider_helpers(Provider.ANTIGRAVITY).resolve_agent_settings(AgentSettings())
    set_pending_title("draft", "My title")
    try:
        session_id = await manager.create_session("draft", "project", str(tmp_path), "hello", settings)
        assert session_id == "conversation-1"
        assert launches.launch_cwd(session_id) == str(tmp_path)
        await until(lambda: manager.get_live_agent(session_id).state == AgentState.USER_TURN)
        assert await ProcessRun.objects.filter(session_id=session_id).acount() == 1

        await manager.kill_agent(session_id)
        assert manager.get_live_agent(session_id) is None
        assert await manager.send_to_session(session_id, "project", str(tmp_path), "again", settings)
        await until(lambda: manager.get_live_agent(session_id).state == AgentState.USER_TURN)
        assert await manager.send_to_session(session_id, "project", str(tmp_path), "", settings) is False
    finally:
        await manager.shutdown()
        # The title moved from the draft id to the one ``agy`` gave; no session row took it here.
        assert get_pending_title("draft") is None


@pytest.mark.asyncio
async def test_the_answer_to_an_approval_reaches_the_manager(monkeypatch):
    from twicc.agent import registry
    from twicc.providers.antigravity.ws import AntigravityWSHandler

    answers = []

    class Manager:
        async def resolve_pending_request(self, *args):
            answers.append(args)
            return True

    monkeypatch.setattr(registry, "get_agent_manager_registry", lambda: {Provider.ANTIGRAVITY: Manager()})
    handler = AntigravityWSHandler(None)
    message = {"session_id": "s", "request_id": "r", "decision": "allow"}
    assert await handler.dispatch("pending_request_response", message)
    assert await handler.dispatch("pending_request_response", {**message, "decision": "always"})
    assert answers == [("s", "r", "allow")]


@pytest.mark.asyncio
@pytest.mark.parametrize(("resume", "session_id", "mcp_session_id", "expected_resolved"), [
    (False, None, "draft-id", "draft-id"),
    (True, "conversation-1", None, "conversation-1"),
])
async def test_open_wires_twicc_mcp_server_with_http_bearer_header(
    tmp_path, monkeypatch, resume, session_id, mcp_session_id, expected_resolved,
):
    from twicc.mcp import mcp_base_url
    from twicc.mcp.identity import _reset_for_tests, resolve_session_token

    _reset_for_tests()
    monkeypatch.delenv("TWICC_NO_MCP", raising=False)
    connection = AcpConnection()
    opened = await connection.open(str(tmp_path), session_id if resume else None, mcp_session_id=mcp_session_id)
    agent = AntigravityAgent(opened, "project", str(tmp_path), AgentSettings(), connection=connection)
    await agent.start("mcp_servers", lambda _agent: asyncio.sleep(0), resume=resume)
    await until(lambda: agent.state == AgentState.DEAD)

    servers = json.loads(agent.error_ui_message["params"]["detail"])
    assert len(servers) == 1
    server = servers[0]
    assert server["type"] == "http"
    assert server["name"] == "twicc"
    assert server["url"] == mcp_base_url()
    (header,) = server["headers"]
    assert header["name"] == "Authorization"
    assert header["value"].startswith("Bearer ")
    assert resolve_session_token(header["value"].removeprefix("Bearer ")) == expected_resolved


@pytest.mark.asyncio
async def test_open_omits_twicc_mcp_server_when_disabled(tmp_path, monkeypatch):
    monkeypatch.setenv("TWICC_NO_MCP", "1")
    connection = AcpConnection()
    opened = await connection.open(str(tmp_path), mcp_session_id="draft-id")
    agent = AntigravityAgent(opened, "project", str(tmp_path), AgentSettings(), connection=connection)
    await agent.start("mcp_servers", lambda _agent: asyncio.sleep(0), resume=False)
    await until(lambda: agent.state == AgentState.DEAD)
    assert json.loads(agent.error_ui_message["params"]["detail"]) == []


@pytest.mark.django_db(transaction=True)
def test_the_manager_aliases_the_draft_token_to_the_conversation_id(tmp_path, registered, monkeypatch):
    run_with_direct_writes(lambda: _verify_draft_alias(tmp_path, monkeypatch))


async def _verify_draft_alias(tmp_path, monkeypatch):
    from twicc.mcp.identity import _reset_for_tests, mint_session_token, resolve_session_token

    _reset_for_tests()
    monkeypatch.delenv("TWICC_NO_MCP", raising=False)
    manager = AntigravityAgentManager()
    settings = get_provider_helpers(Provider.ANTIGRAVITY).resolve_agent_settings(AgentSettings())
    try:
        conversation_id = await manager.create_session("draft-mcp", "project", str(tmp_path), "hello", settings)
        assert conversation_id == "conversation-1"
        assert resolve_session_token(mint_session_token("draft-mcp")) == "conversation-1"
    finally:
        await manager.shutdown()
        _reset_for_tests()
