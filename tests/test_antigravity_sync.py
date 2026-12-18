"""Antigravity discovery: layout, initial sync, watcher project resolution, registries."""

from __future__ import annotations

import asyncio
import queue
import shutil
from pathlib import Path

import pytest
from django.test import override_settings

from twicc import provider_homes
from twicc.core.enums import Provider
from twicc.core.models import Project, Session, SessionType
from twicc.paths import path_to_project_id
from twicc.providers.antigravity import layout
from twicc.providers.antigravity.compute import AntigravitySessionCompute
from twicc.providers.antigravity.initial_sync import sync_all
from twicc.providers.antigravity.sessions_watcher import AntigravitySessionsWatcher
from twicc.providers.compute_base import CwdState
from twicc.providers.db_writer import (
    CreateSessionPayload,
    MarkSessionsStalePayload,
    UpdateProjectMetadataPayload,
    UpdateSessionPayload,
)
from tests.antigravity_support import registered  # noqa: F401 - a fixture
from tests.test_antigravity_summaries import make_db

FIXTURES = Path(__file__).parent / "fixtures" / "antigravity"
CONV_A = "00000000-0000-4000-8000-00000000000a"
CONV_B = "00000000-0000-4000-8000-00000000000b"


def add_conversation(home: Path, conversation_id: str, fixture: str) -> Path:
    logs = home / "brain" / conversation_id / ".system_generated" / "logs"
    logs.mkdir(parents=True)
    shutil.copy(FIXTURES / fixture / "transcript.jsonl", logs / "transcript.jsonl")
    shutil.copy(FIXTURES / fixture / "transcript_full.jsonl", logs / "transcript_full.jsonl")
    (home / "brain" / conversation_id / ".system_generated" / "steps" / "7").mkdir(parents=True)
    return logs / "transcript.jsonl"


@pytest.fixture
def home(tmp_path, monkeypatch):
    """A throwaway Antigravity home, active for the provider-home accessors."""
    root = tmp_path / "antigravity"
    (root / "brain").mkdir(parents=True)
    monkeypatch.setenv(provider_homes.ANTIGRAVITY_HOME_ENV, str(root))
    provider_homes.reset_cache()
    yield root
    monkeypatch.undo()
    provider_homes.reset_cache()


def run_sync(**kwargs) -> tuple[dict, list]:
    sync_queue = queue.Queue()
    stats = sync_all(sync_queue, **kwargs)
    return stats, list(sync_queue.queue)


class TestLayout:
    def test_only_the_compact_transcript_is_a_session_source(self):
        ok = Path(CONV_A) / ".system_generated" / "logs" / "transcript.jsonl"
        assert layout.conversation_id_of(ok) == CONV_A
        assert layout.conversation_id_of(ok.with_name("transcript_full.jsonl")) is None
        assert layout.conversation_id_of(Path(CONV_A) / "transcript.jsonl") is None
        assert layout.conversation_id_of(Path("x") / ok) is None

    def test_scan_finds_transcripts_without_walking_into_steps(self, home):
        add_conversation(home, CONV_A, "multi_tool_truncated")
        (home / "brain" / "not-a-conversation.txt").write_text("x")
        (home / "brain" / "empty-conv").mkdir()
        found = layout.scan_transcripts(home / "brain")
        assert list(found) == [Path(CONV_A) / ".system_generated" / "logs" / "transcript.jsonl"]

    def test_scan_of_a_missing_directory_is_empty(self, tmp_path):
        assert layout.scan_transcripts(tmp_path / "nope") == {}


@pytest.mark.django_db
@pytest.mark.usefixtures("registered")
class TestInitialSync:
    def test_a_new_conversation_with_a_workspace_is_created_in_its_project(self, home):
        add_conversation(home, CONV_A, "multi_tool_truncated")
        make_db(home / "conversation_summaries.db", {CONV_A: {"title": "Make files", "workspace_uris": '["file:///work/proj1"]'}})
        stats, payloads = run_sync()
        create = next(p for p in payloads if isinstance(p, CreateSessionPayload))
        assert create.provider == Provider.ANTIGRAVITY and create.project_id == path_to_project_id("/work/proj1")
        assert create.new_project_directory == "/work/proj1"
        assert create.session.id == CONV_A and create.session.title == "Make files" and create.session.title_origin == "auto"
        assert create.session.file_path == str(Path(CONV_A) / ".system_generated" / "logs" / "transcript.jsonl")
        assert len(create.items) == 10 and create.last_line == 10
        assert any(isinstance(p, UpdateProjectMetadataPayload) and p.project_id == create.project_id for p in payloads)
        assert stats["sessions_created"] == 1 and stats["inventory_complete"] == 1

    def test_a_conversation_without_a_summaries_row_waits_for_the_watcher(self, home):
        add_conversation(home, CONV_A, "multi_tool_truncated")
        add_conversation(home, CONV_B, "background_task")
        make_db(home / "conversation_summaries.db", {CONV_A: {"workspace_uris": '["file:///work/proj1"]'}})
        stats, payloads = run_sync()
        assert [p.session.id for p in payloads if isinstance(p, CreateSessionPayload)] == [CONV_A]
        assert stats["inventory_complete"] == 1

    def test_no_summaries_database_creates_nothing_and_loses_nothing(self, home):
        add_conversation(home, CONV_A, "multi_tool_truncated")
        stats, payloads = run_sync()
        assert payloads == [] and stats["sessions_created"] == 0

    def test_an_existing_session_gets_its_new_lines(self, home, db):
        path = add_conversation(home, CONV_A, "multi_tool_truncated")
        project = Project.objects.create(id="p1", directory="/work/proj1")
        session = Session.objects.create(
            id=CONV_A, project=project, provider=Provider.ANTIGRAVITY, type=SessionType.SESSION,
            file_path=str(Path(CONV_A) / ".system_generated" / "logs" / "transcript.jsonl"),
        )
        _, payloads = run_sync()
        update = next(p for p in payloads if isinstance(p, UpdateSessionPayload))
        assert update.session.id == session.id and len(update.items) == 10 and update.last_offset == path.stat().st_size
        assert not any(isinstance(p, CreateSessionPayload) for p in payloads)

    def test_a_session_whose_transcript_is_gone_is_marked_stale(self, home, db):
        project = Project.objects.create(id="p1", directory="/work/proj1")
        Session.objects.create(
            id=CONV_A, project=project, provider=Provider.ANTIGRAVITY, type=SessionType.SESSION,
            file_path=str(Path(CONV_A) / ".system_generated" / "logs" / "transcript.jsonl"),
        )
        _, payloads = run_sync()
        assert [p.session_ids for p in payloads if isinstance(p, MarkSessionsStalePayload)] == [[CONV_A]]

    def test_a_missing_brain_directory_is_a_complete_empty_inventory(self, tmp_path, monkeypatch):
        monkeypatch.setenv(provider_homes.ANTIGRAVITY_HOME_ENV, str(tmp_path / "never-created"))
        provider_homes.reset_cache()
        try:
            stats, payloads = run_sync()
        finally:
            monkeypatch.undo()
            provider_homes.reset_cache()
        assert payloads == [] and stats["inventory_complete"] == 1


class TestWatcherParse:
    @pytest.mark.asyncio
    async def test_a_resolved_conversation_gets_its_project_and_title(self, home):
        path = add_conversation(home, CONV_A, "multi_tool_truncated")
        make_db(home / "conversation_summaries.db", {CONV_A: {"title": "Make files", "workspace_uris": '["file:///work/proj1"]'}})
        parsed = await AntigravitySessionsWatcher().parse_session_file(path)
        assert parsed.session_id == CONV_A and parsed.project_id == path_to_project_id("/work/proj1")
        assert parsed.title == "Make files" and parsed.type == SessionType.SESSION and parsed.row_ready

    @pytest.mark.asyncio
    async def test_an_unresolved_conversation_makes_no_row_and_is_looked_at_again(self, home):
        path = add_conversation(home, CONV_A, "multi_tool_truncated")
        watcher = AntigravitySessionsWatcher()
        parsed = await watcher.parse_session_file(path)
        assert parsed.row_ready is False
        assert path in watcher._retry_handles
        watcher.stop_watcher()
        assert not watcher._retry_handles

    @pytest.mark.asyncio
    async def test_the_retry_is_bounded_and_not_stacked(self, home):
        path = add_conversation(home, CONV_A, "multi_tool_truncated")
        watcher = AntigravitySessionsWatcher()
        for _ in range(3):
            await watcher.parse_session_file(path)  # a pending timer is never doubled
        assert len(watcher._retry_handles) == 1
        watcher._retries[path] = 99
        watcher._retry_handles.pop(path).cancel()
        await watcher.parse_session_file(path)
        assert not watcher._retry_handles
        watcher.stop_watcher()

    @pytest.mark.asyncio
    async def test_other_files_are_not_sessions(self, home):
        path = add_conversation(home, CONV_A, "multi_tool_truncated")
        watcher = AntigravitySessionsWatcher()
        assert await watcher.parse_session_file(path.with_name("transcript_full.jsonl")) is None
        assert await watcher.parse_session_file(home / "elsewhere.jsonl") is None


class TestComputeCwd:
    def test_the_workspace_is_read_once_and_a_miss_is_not_retried_at_once(self, home):
        compute = AntigravitySessionCompute()
        state = CwdState(None, None, None)
        assert compute.fold_cwd(state, {}, {}, CONV_A) == state  # no database: a miss
        make_db(home / "conversation_summaries.db", {CONV_A: {"workspace_uris": '["file:///work/proj1"]'}})
        assert compute.fold_cwd(state, {}, {}, CONV_A) == state  # still inside the miss window
        compute._cwd_misses.clear()
        assert compute.fold_cwd(state, {}, {}, CONV_A) == CwdState("/work/proj1", "/work/proj1", None)

    def test_a_known_directory_costs_no_lookup(self, monkeypatch):
        monkeypatch.setattr("twicc.providers.antigravity.compute.read_summary", lambda _id: pytest.fail("looked up"))
        known = CwdState("/a", "/b", None)
        assert AntigravitySessionCompute().fold_cwd(known, {}, {}, CONV_A) is known


class TestRegistries:
    def test_absent_by_default_and_present_when_opted_in(self):
        from twicc.agent.registry import AgentManagerRegistry
        from twicc.orchestrator import OrchestratorRegistry

        with override_settings(ANTIGRAVITY_ENABLED=False):
            assert Provider.ANTIGRAVITY not in AgentManagerRegistry()._managers
            assert Provider.ANTIGRAVITY not in OrchestratorRegistry()._orchestrators
        with override_settings(ANTIGRAVITY_ENABLED=True):
            assert Provider.ANTIGRAVITY in AgentManagerRegistry()._managers
            assert Provider.ANTIGRAVITY in OrchestratorRegistry()._orchestrators

    @pytest.mark.asyncio
    async def test_the_read_only_manager_refuses_to_start_an_agent(self):
        from twicc.providers.antigravity.agent_manager import AntigravityAgentManager

        with pytest.raises(NotImplementedError):
            await AntigravityAgentManager()._create_agent("s", "p", "/w", resume=False, settings=None)
