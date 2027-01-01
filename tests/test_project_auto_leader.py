import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import orjson
import pytest
from typer.testing import CliRunner

from twicc.cli.settings._keys import GENERIC_KEY_DESCRIPTIONS
from twicc.core.enums import Provider
from twicc.core.models import Project, Session, SessionType
from twicc.core.serializers import SESSION_LISTING_FIELDS, serialize_session
from twicc.core.services.session_creation import create_session_from_payload
from twicc.pending_agent_settings import pop_pending_agent_settings
from twicc.pending_session_attributes import (
    get_pending_session_attributes,
    pop_pending_session_attributes,
    set_pending_session_attributes,
)
from twicc.providers import db_writer
from twicc.providers.sessions_watcher import BaseSessionsWatcher, ParsedSessionFile
from twicc.synced_settings import SYNCED_SETTINGS_DEFAULTS


class _Compute:
    provider = Provider.CODEX
    compute_version = 1


class _Watcher(BaseSessionsWatcher):
    def get_compute(self):
        return _Compute()


def _create_session(payload: dict, *, synced_settings: dict | None = None, orchestration_providers: set[Provider] | None = None):
    manager = SimpleNamespace(create_session=AsyncMock(return_value=payload["session_id"]))
    registry = SimpleNamespace(get=lambda provider: manager)
    settings = {"projectAutoLeader": True, **(synced_settings or {})}
    providers = {Provider.CLAUDE_CODE, Provider.CODEX} if orchestration_providers is None else orchestration_providers

    async def _run():
        db_writer.start_db_writer()
        try:
            return await create_session_from_payload(payload)
        finally:
            await db_writer.stop_db_writer()

    with (
        patch("twicc.core.services.session_creation.ensure_provider_running"),
        patch("twicc.agent.registry.get_agent_manager_registry", return_value=registry),
        patch("twicc.core.services.session_creation.read_synced_settings", return_value=settings),
        patch("twicc.core.services.session_creation.get_orchestration_providers", return_value=providers),
    ):
        result = asyncio.run(_run())
    return result, manager


def test_project_auto_leader_default_and_cli_key():
    assert SYNCED_SETTINGS_DEFAULTS["projectAutoLeader"] is True
    assert "projectAutoLeader" in GENERIC_KEY_DESCRIPTIONS


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize("in_workspace", [False, True], ids=["no-workspace", "solo-workspace"])
def test_auto_leader_kickoff_annotations_and_mute_children(tmp_path, fresh_data_dir, in_workspace):
    project = Project.objects.create(id="-auto-leader", directory=str(tmp_path))
    if in_workspace:
        (fresh_data_dir / "workspaces.json").write_bytes(orjson.dumps({
            "workspaces": [{"id": "solo", "name": "Solo", "projectIds": [project.id]}],
        }))
    payload = {
        "session_id": "leader-1",
        "project_id": project.id,
        "provider": Provider.CLAUDE_CODE.value,
        "text": "Investigate the failing build",
        "layout": {},
    }
    try:
        result, manager = _create_session(payload)
        assert result.success is True
        pending = get_pending_session_attributes("leader-1")
        assert pending.annotations["mode"] == "leader"
        assert pending.mute_children is True
        assert pending.mute_on_user_turn is False
        assert '"mode":"leader"' in (pending.system_prompt_addendum or "")

        sent_text = manager.create_session.call_args.args[3]
        assert sent_text.startswith("::: twicc-leader\n")
        assert "twicc-orchestration" in sent_text
        assert "twicc-orchestration-leader" in sent_text
        assert Provider.CODEX.value in sent_text
        assert Provider.CLAUDE_CODE.value not in sent_text
        assert "muted automatically" in sent_text
        assert "Dispatch scope" not in sent_text
        assert sent_text.endswith("\n:::\n\nInvestigate the failing build")
    finally:
        pop_pending_agent_settings("leader-1")
        pop_pending_session_attributes("leader-1")


@pytest.mark.django_db(transaction=True)
def test_auto_leader_kickoff_lists_workspace_dispatch_scope(tmp_path, fresh_data_dir):
    project = Project.objects.create(id="-leader-app", name="Application", directory=str(tmp_path))
    api = Project.objects.create(
        id="-leader-api",
        name="API",
        directory=str(tmp_path / "api"),
        default_provider=Provider.CODEX.value,
    )
    docs = Project.objects.create(id="-leader-docs", name="Docs", directory=str(tmp_path / "docs"))
    (fresh_data_dir / "workspaces.json").write_bytes(orjson.dumps({
        "workspaces": [
            {"id": "product", "name": "Product", "projectIds": [project.id, api.id]},
            {"id": "handbook", "name": "Handbook", "projectIds": [project.id, docs.id]},
            {"id": "unrelated", "name": "Unrelated", "projectIds": [docs.id, api.id]},
        ],
    }))
    payload = {
        "session_id": "leader-workspace",
        "project_id": project.id,
        "provider": Provider.CLAUDE_CODE.value,
        "text": "Investigate the build",
        "layout": {},
    }
    try:
        result, manager = _create_session(payload)
        assert result.success is True
        sent_text = manager.create_session.call_args.args[3]
        kickoff, prompt = sent_text.split("\n:::\n\n")
        assert "**Dispatch scope**" in kickoff
        assert "Product (`product`)" in kickoff
        assert "Handbook (`handbook`)" in kickoff
        assert "Unrelated" not in kickoff
        assert f"Application — {project.directory}" in kickoff
        assert f"API — {api.directory} (default provider: codex)" in kickoff
        assert f"  - Docs — {docs.directory}" in kickoff.splitlines()
        assert "`workspace <id>`" in kickoff
        assert prompt == payload["text"]
    finally:
        pop_pending_agent_settings(payload["session_id"])
        pop_pending_session_attributes(payload["session_id"])


@pytest.mark.django_db(transaction=True)
def test_auto_leader_preserves_existing_mode_annotation_and_explicit_mute_children_false(tmp_path):
    project = Project.objects.create(id="-auto-leader-mode", directory=str(tmp_path))
    payload = {
        "session_id": "leader-2",
        "project_id": project.id,
        "provider": Provider.CLAUDE_CODE.value,
        "text": "Work",
        "annotations": {"mode": "custom"},
        "mute_children": False,
        "layout": {},
    }
    try:
        result, _ = _create_session(payload)
        assert result.success is True
        pending = get_pending_session_attributes("leader-2")
        assert pending.annotations["mode"] == "custom"
        assert pending.mute_children is False
    finally:
        pop_pending_agent_settings("leader-2")
        pop_pending_session_attributes("leader-2")


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize(
    ("override", "global_default", "expected"),
    [(False, True, False), (True, False, True), ("false", True, True)],
)
def test_auto_leader_session_override(tmp_path, override, global_default, expected):
    project = Project.objects.create(id="-auto-leader-override", directory=str(tmp_path))
    payload = {
        "session_id": "leader-override",
        "project_id": project.id,
        "provider": Provider.CODEX.value,
        "text": "Work",
        "layout": {},
        "auto_leader": override,
    }
    try:
        result, manager = _create_session(payload, synced_settings={"projectAutoLeader": global_default})
        assert result.success is True
        pending = get_pending_session_attributes(payload["session_id"])
        assert pending.annotations.get("mode") == ("leader" if expected else None)
        assert pending.mute_children is expected
        sent_text = manager.create_session.call_args.args[3]
        if expected:
            assert sent_text.startswith("::: twicc-leader\n")
        else:
            assert sent_text == "Work"
    finally:
        pop_pending_agent_settings(payload["session_id"])
        pop_pending_session_attributes(payload["session_id"])


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize(
    "case",
    ["setting_disabled", "projectless", "hidden", "spawned"],
)
def test_auto_leader_skipped_when_ineligible(tmp_path, case):
    project = Project.objects.create(id="-auto-leader-skip", directory=str(tmp_path))
    spawner = None
    if case == "spawned":
        spawner = Session.objects.create(
            id="spawner-1",
            project=project,
            provider=Provider.CLAUDE_CODE.value,
            type=SessionType.SESSION,
            mute_children=False,
        )

    payload = {
        "session_id": f"skip-{case}",
        "project_id": "projectless" if case == "projectless" else project.id,
        "provider": Provider.CODEX.value,
        "text": "Plain prompt",
        "layout": {},
    }
    if case == "hidden":
        payload["hidden"] = True
        payload["permission_mode"] = "yolo"
        payload["question_widget"] = False
    if spawner is not None:
        payload["spawned_by_session_id"] = spawner.id
    if case != "setting_disabled":
        payload["auto_leader"] = True

    synced = {"projectAutoLeader": False} if case == "setting_disabled" else None
    try:
        result, manager = _create_session(payload, synced_settings=synced)
        assert result.success is True
        pending = get_pending_session_attributes(payload["session_id"])
        assert "mode" not in pending.annotations
        assert pending.mute_children is False
        assert manager.create_session.call_args.args[3] == "Plain prompt"
    finally:
        pop_pending_agent_settings(payload["session_id"])
        pop_pending_session_attributes(payload["session_id"])


@pytest.mark.django_db(transaction=True)
@pytest.mark.parametrize(
    ("spawner_mute_children", "raw_mute", "raw_mute_children", "expected_mute", "expected_mute_children"),
    [
        (True, None, None, True, True),
        (True, False, None, False, True),
        (True, None, False, True, False),
        (False, None, None, False, False),
        (False, True, True, True, True),
    ],
)
def test_spawned_child_inherits_and_overrides_mute_children(
    tmp_path,
    spawner_mute_children,
    raw_mute,
    raw_mute_children,
    expected_mute,
    expected_mute_children,
):
    project = Project.objects.create(id="-mute-prop", directory=str(tmp_path))
    spawner = Session.objects.create(
        id="spawner-prop",
        project=project,
        provider=Provider.CLAUDE_CODE.value,
        type=SessionType.SESSION,
        mute_children=spawner_mute_children,
    )
    payload = {
        "session_id": "child-prop",
        "project_id": project.id,
        "provider": Provider.CODEX.value,
        "text": "Child task",
        "spawned_by_session_id": spawner.id,
        "layout": {},
    }
    if raw_mute is not None:
        payload["mute_on_user_turn"] = raw_mute
    if raw_mute_children is not None:
        payload["mute_children"] = raw_mute_children

    try:
        result, _ = _create_session(payload)
        assert result.success is True
        pending = get_pending_session_attributes("child-prop")
        assert pending.mute_on_user_turn is expected_mute
        assert pending.mute_children is expected_mute_children
    finally:
        pop_pending_agent_settings("child-prop")
        pop_pending_session_attributes("child-prop")


@pytest.mark.django_db
def test_watcher_and_serializer_handle_mute_children(tmp_path):
    project = Project.objects.create(id="-watch-mute-children", directory=str(tmp_path))
    watcher = _Watcher()
    set_pending_session_attributes("created-mc", mute_children=True)
    created = watcher.create_session_sync(
        ParsedSessionFile(project.id, "created-mc", SessionType.SESSION, "created.jsonl"),
        project,
    )
    discovered = watcher.create_session_sync(
        ParsedSessionFile(project.id, "discovered-mc", SessionType.SESSION, "discovered.jsonl"),
        project,
    )

    assert created.mute_children is True
    assert discovered.mute_children is False
    assert "mute_children" in SESSION_LISTING_FIELDS
    assert serialize_session(created)["mute_children"] is True
    assert serialize_session(discovered)["mute_children"] is False


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("cli_flags", "expected_payload_mute"),
    [
        ([], None),
        (["--mute-on-user-turn"], True),
        (["--no-mute-on-user-turn"], False),
    ],
)
def test_cli_create_session_passes_none_or_explicit_mute_on_user_turn(
    tmp_path, monkeypatch, cli_flags, expected_payload_mute
):
    from twicc.cli import app
    from twicc.cli._drop_request import bootstrap_local, transport
    from twicc.cli._drop_request.polling import PollOutcome

    submitted: list[dict] = []
    monkeypatch.setattr(transport, "ensure_server_available", lambda: None)
    monkeypatch.setattr(bootstrap_local, "read_synced_settings", lambda: {
        "disabledProviders": [],
        "defaultProvider": "claude_code",
    })

    def _submit(payload, *, kind):
        submitted.append(payload)
        return SimpleNamespace(request_uuid="req-1", cleanup=lambda: None)

    monkeypatch.setattr(transport, "submit", _submit)
    monkeypatch.setattr(transport, "wait", lambda sub, timeout_seconds: PollOutcome("created", {
        "session_id": "created-1",
        "provider": "claude_code",
        "project_id": "project",
        "last_line": 0,
    }, True))

    result = CliRunner().invoke(
        app,
        ["create-session", "hello", "--project", str(tmp_path), *cli_flags],
    )
    assert result.exit_code == 0, result.output
    assert len(submitted) == 1
    assert submitted[0]["mute_on_user_turn"] is expected_payload_mute


@pytest.mark.django_db(transaction=True)
def test_orchestration_disabled_providers_kickoff_and_update_notice(monkeypatch):
    from twicc.core.services.session_creation import _build_leader_kickoff_block
    from twicc.core.services.session_update import (
        apply_session_orchestration_disabled_providers_change,
        build_orchestration_providers_update_notice,
        consume_orchestration_providers_notice_pending,
    )

    monkeypatch.setattr(
        "twicc.core.services.session_creation.get_orchestration_providers",
        lambda: {Provider.CLAUDE_CODE, Provider.CODEX, Provider.ANTIGRAVITY},
    )
    monkeypatch.setattr(
        "twicc.providers.state.get_orchestration_providers",
        lambda: {Provider.CLAUDE_CODE, Provider.CODEX, Provider.ANTIGRAVITY},
    )
    monkeypatch.setattr(
        "twicc.core.services.session_creation.read_workspaces",
        lambda: {"workspaces": []},
    )

    kickoff = _build_leader_kickoff_block(
        Provider.ANTIGRAVITY, "proj-1", session_disabled_providers=["claude_code"],
    )
    assert "Other enabled orchestration providers: codex." in kickoff
    assert "claude_code" not in kickoff

    project = Project.objects.create(id="proj-orch-1", name="Orch", directory="/tmp/orch-1")
    session = Session.objects.create(
        id="sess-orch-1",
        project=project,
        provider=Provider.ANTIGRAVITY,
        type=SessionType.SESSION,
        file_path="/tmp/sess-orch-1.jsonl",
    )

    async def _apply():
        db_writer.start_db_writer()
        try:
            await apply_session_orchestration_disabled_providers_change(
                session, ["claude_code", "claude_code"],
            )
        finally:
            await db_writer.stop_db_writer()

    asyncio.run(_apply())
    session.refresh_from_db()
    assert session.orchestration_disabled_providers == ["claude_code"]
    assert consume_orchestration_providers_notice_pending(session.id) is True
    assert consume_orchestration_providers_notice_pending(session.id) is False

    notice = build_orchestration_providers_update_notice(
        Provider.ANTIGRAVITY, session.orchestration_disabled_providers,
    )
    assert "Other enabled orchestration providers: codex." in notice
    assert "claude_code" not in notice


@pytest.mark.django_db(transaction=True)
def test_spawn_blocks_session_disabled_provider_and_propagates_to_tree(tmp_path):
    project_dir = tmp_path / "proj"
    project_dir.mkdir()
    project = Project.objects.create(id="proj-orch-2", name="Orch 2", directory=str(project_dir))
    root = Session.objects.create(
        id="sess-root",
        project=project,
        provider=Provider.ANTIGRAVITY,
        type=SessionType.SESSION,
        file_path=str(tmp_path / "sess-root.jsonl"),
        orchestration_disabled_providers=["claude_code"],
    )
    manager = Session.objects.create(
        id="sess-mgr",
        project=project,
        provider=Provider.CODEX,
        type=SessionType.SESSION,
        file_path=str(tmp_path / "sess-mgr.jsonl"),
        spawned_by=root,
        spawn_root=root,
    )

    blocked, _ = _create_session({
        "session_id": "child-claude",
        "project_id": project.id,
        "provider": Provider.CLAUDE_CODE.value,
        "text": "Run task",
        "spawned_by_session_id": manager.id,
        "layout": {},
    })
    assert blocked.success is False
    assert blocked.errors[0].code == "provider_disabled_for_session"

    try:
        allowed, mock_mgr = _create_session({
            "session_id": "child-codex",
            "project_id": project.id,
            "provider": Provider.CODEX.value,
            "text": "Run task",
            "spawned_by_session_id": manager.id,
            "layout": {},
        })
        assert allowed.success is True
        assert mock_mgr.create_session.call_count == 1
        pending = get_pending_session_attributes("child-codex")
        assert pending is not None
        assert pending.orchestration_disabled_providers == ("claude_code",)
    finally:
        pop_pending_agent_settings("child-codex")
        pop_pending_session_attributes("child-codex")
