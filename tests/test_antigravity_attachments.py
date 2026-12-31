"""Antigravity composer attachments: files only, named in the prompt, taken back out by the compute."""

from __future__ import annotations

import asyncio
import base64
import os
import sys
from pathlib import Path

import pytest

from twicc.agent import AgentState, SendDeliveryError
from twicc.core.enums import ItemKind
from twicc.core.services.attachments import committer
from twicc.core.services.attachments.manifest import build_manifest
from twicc.core.services.attachments.types import (
    AttachmentContent,
    AttachmentManifest,
    AttachmentPlan,
    AttachmentRef,
    ManifestEntry,
    NativePart,
    PlannedEntry,
    PlanTarget,
    PreparedAttachments,
    StagedEntry,
)
from twicc.providers.antigravity import connection as connection_module
from twicc.providers.antigravity.agent_manager import AntigravityAgentManager
from twicc.providers.antigravity.attachments import prompt_blocks, prompt_text
from twicc.providers.antigravity.bin import AcpCommand
from twicc.providers.antigravity.compute import AntigravitySessionCompute
from twicc.providers.helpers import AgentSettings

FAKE = str(Path(__file__).with_name("fake_agy_acp.py"))
TARGET = PlanTarget(provider="antigravity", model="gemini-helium", context_1m=True, platform="first_party")


def _content(owner: str, user_text: str = "look") -> AttachmentContent:
    entries = (ManifestEntry(1, "spec.pdf", "PDF", 1, 1, "file", "spec.pdf"),)
    manifest = AttachmentManifest(owner, Path(f"/data/artifacts/{owner}/attachments"), entries)
    return AttachmentContent((), manifest, user_text)


def _plan() -> AttachmentPlan:
    ref = AttachmentRef("bucket", "id")
    source = StagedEntry(ref, "spec.pdf", 5, Path("/staged/spec.pdf"), None)
    return AttachmentPlan(TARGET, (PlannedEntry(ref, 1, "spec.pdf", "PDF", 1, 1, "file", source, None),))


def _agy_line(prompt: str) -> dict:
    """A ``USER_INPUT`` line as ``agy`` writes it around the prompt text."""
    content = (
        f"<USER_REQUEST>\n{prompt}\n</USER_REQUEST>\n"
        "<ADDITIONAL_METADATA>\nThe current local time is: 2026-12-20T02:08:09Z.\n</ADDITIONAL_METADATA>"
    )
    return {"step_index": 0, "type": "USER_INPUT", "status": "DONE", "content": content}


# ── prompt ─────────────────────────────────────────────────────────────────


def test_the_list_comes_first_then_a_blank_line_then_the_text():
    content = _content("conv")
    manifest = build_manifest(content.manifest)
    assert prompt_text(content) == f"{manifest}\n\nlook"
    assert prompt_text(content._replace(user_text="")) == manifest


def test_a_native_part_is_refused_by_prompt_text():
    content = _content("conv")._replace(native_parts=(NativePart("image", "image/png", b"x"),))
    with pytest.raises(SendDeliveryError):
        prompt_text(content)


def test_prompt_blocks_places_native_images_before_manifest_text():
    entries = (ManifestEntry(1, "shot.png", "image", 1, 1, "inline", None),)
    manifest = AttachmentManifest("conv", None, entries)
    content = AttachmentContent((NativePart("image", "image/png", b"png-bytes"),), manifest, "check this")
    blocks = prompt_blocks(content)
    assert blocks == [
        {
            "type": "image",
            "data": base64.b64encode(b"png-bytes").decode("ascii"),
            "mimeType": "image/png",
        },
        {"type": "text", "text": f"{build_manifest(manifest)}\n\ncheck this"},
    ]


def test_prompt_blocks_refuses_non_image_native_parts():
    content = _content("conv")._replace(native_parts=(NativePart("PDF", "application/pdf", b"%PDF"),))
    with pytest.raises(SendDeliveryError):
        prompt_blocks(content)


# ── compute ────────────────────────────────────────────────────────────────


@pytest.mark.parametrize("user_text", ["look", "two\nlines", ""])
def test_the_compute_moves_the_list_out_of_the_request(user_text):
    compute = AntigravitySessionCompute()
    parsed = _agy_line(prompt_text(_content("conv", user_text)))
    assert compute.transform_inline(parsed, session_id="conv", line_num=1) is not None
    assert parsed["twicc_attachments"]["owner"] == "conv"
    assert [entry["name"] for entry in parsed["twicc_attachments"]["entries"]] == ["spec.pdf"]
    assert "<twicc:attachments>" not in parsed["content"]
    assert compute.extract_user_message_text(parsed) == (user_text or None)
    # A message made only of attachments is still the user's message.
    assert compute.compute_item_kind(parsed) == ItemKind.USER_MESSAGE
    assert compute.analyze_content(parsed, session_id="conv", tool_use_map={}).has_visible_content


@pytest.mark.parametrize(("prompt", "session_id"), [
    # Files of another session: not a list TwiCC wrote for this one.
    (prompt_text(_content("other")), "conv"),
    # A list the user typed after their own text.
    ("see below\n" + prompt_text(_content("conv")), "conv"),
])
def test_a_list_that_is_not_ours_stays_text(prompt, session_id):
    compute = AntigravitySessionCompute()
    parsed = _agy_line(prompt)
    original = parsed["content"]
    compute.transform_inline(parsed, session_id=session_id, line_num=1)
    assert "twicc_attachments" not in parsed
    assert parsed["content"] == original


# ── manager ────────────────────────────────────────────────────────────────


@pytest.fixture
def commit_spy(monkeypatch):
    calls = []
    prepared = PreparedAttachments(_plan(), ())

    def prepare(plan, *, session_id):
        calls.append(("prepare", session_id))
        return prepared

    def finish(prepared_arg, *, session_id, text):
        calls.append(("finish", session_id, text))
        return _content(session_id, text)

    monkeypatch.setattr(committer, "prepare_attachments", prepare)
    monkeypatch.setattr(committer, "finish_attachments", finish)
    monkeypatch.setattr(committer, "discard_prepared", lambda prepared_arg: calls.append(("discard",)))
    return calls


class LiveAgent:
    def __init__(self, state=AgentState.USER_TURN) -> None:
        self.state = state
        self.agent_settings = AgentSettings()
        self.sent: list[str] = []

    async def send(self, text, **kwargs) -> bool:
        self.sent.append(text)
        return True


def _send(manager, **kwargs):
    return asyncio.run(manager.send_to_session(
        "conv", "project", "/project", "look", AgentSettings(), attachment_plan=_plan(), **kwargs,
    ))


def test_a_follow_up_commits_then_sends_the_list_with_the_text(commit_spy):
    manager = AntigravityAgentManager()
    agent = manager._agents["conv"] = LiveAgent()
    assert _send(manager) is True
    assert commit_spy[:2] == [("prepare", "conv"), ("finish", "conv", "look")]
    assert agent.sent == [prompt_blocks(_content("conv"))]


def test_a_busy_session_commits_and_queues_during_assistant_turn(commit_spy):
    manager = AntigravityAgentManager()
    agent = manager._agents["conv"] = LiveAgent(AgentState.ASSISTANT_TURN)
    assert _send(manager) is True
    assert commit_spy[:2] == [("prepare", "conv"), ("finish", "conv", "look")]
    assert agent.sent == [prompt_blocks(_content("conv"))]


def test_legacy_native_fields_are_still_refused(commit_spy):
    manager = AntigravityAgentManager()
    with pytest.raises(SendDeliveryError):
        _send(manager, images=[{"type": "image"}])
    assert commit_spy == []


@pytest.mark.asyncio
async def test_a_new_session_finishes_its_files_under_the_id_agy_gave(commit_spy, monkeypatch, tmp_path):
    monkeypatch.setattr(
        connection_module, "build_acp_command", lambda: AcpCommand([sys.executable, FAKE], dict(os.environ)),
    )
    prepared = PreparedAttachments(_plan(), ())
    agent = await AntigravityAgentManager()._create_agent(
        "draft", "project", str(tmp_path), resume=False, settings=AgentSettings(),
        prepared_attachments=prepared, initial_text="look",
    )
    try:
        assert commit_spy == [("finish", "conversation-1", "look")]
        assert agent._first_prompt == prompt_blocks(_content("conversation-1"))
    finally:
        await agent._close()
