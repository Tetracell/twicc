"""Permanent deletion of sessions: provider files, then TwiCC rows."""

import asyncio
import sqlite3

import pytest
from asgiref.sync import async_to_sync
from django.utils import timezone

from tests.antigravity_support import registered  # noqa: F401 - a fixture
from twicc.core.enums import Provider
from twicc.core.models import ProcessRun, Project, Session, SessionType
from twicc.core.services.session_delete import Refusal, delete_sessions
from twicc.providers import db_writer
from twicc.provider_homes import ResolvedHome
from twicc.providers.antigravity import helpers as antigravity_helpers
from twicc.providers.claude_code import helpers as claude_helpers
from twicc.providers.helpers import get_provider_helpers

pytestmark = pytest.mark.django_db(transaction=True)


@pytest.fixture(autouse=True)
def homes(monkeypatch, tmp_path):
    """Provider homes of this test only: other tests expect the shared ones to stay empty."""
    agy = ResolvedHome(tmp_path / "agy", None, "default")
    monkeypatch.setattr(antigravity_helpers, "antigravity_home", lambda: agy)
    monkeypatch.setattr(antigravity_helpers, "antigravity_summaries_db_path", lambda: agy.path / "conversation_summaries.db")
    monkeypatch.setattr(claude_helpers, "claude_projects_dir", lambda: tmp_path / "claude" / "projects")
    monkeypatch.setattr(claude_helpers, "claude_config_dir", lambda: ResolvedHome(tmp_path / "claude", None, "default"))
    return tmp_path


def _write(path, text="{}\n"):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)
    return path


def _antigravity_session(home, session_id):
    project, _ = Project.objects.get_or_create(id="-work", defaults={"directory": "/work"})
    relative = f"{session_id}/.system_generated/logs/transcript.jsonl"
    Session.objects.create(
        id=session_id, project=project, provider=Provider.ANTIGRAVITY, file_path=relative,
        type=SessionType.SESSION,
    )
    return _write(home / "agy" / "brain" / relative)


def test_files_rows_and_agy_index_are_removed(registered, monkeypatch, homes):  # noqa: F811
    monkeypatch.setattr(db_writer, "_db_write_lock", asyncio.Lock())
    monkeypatch.setattr(db_writer, "_db_writer_stop_event", asyncio.Event())
    transcript = _antigravity_session(homes, "gone")
    kept = _antigravity_session(homes, "kept")
    database = _write(homes / "agy" / "conversations" / "gone.db", "")
    summaries = homes / "agy" / "conversation_summaries.db"
    with sqlite3.connect(summaries) as connection:
        connection.execute("CREATE TABLE conversation_summaries (conversation_id text)")
        connection.executemany("INSERT INTO conversation_summaries VALUES (?)", [("gone",), ("kept",)])
    connection.close()
    now = timezone.now()
    ProcessRun.objects.create(
        session_id="gone", provider=Provider.ANTIGRAVITY, state="dead", started_at=now, last_state_change_at=now,
    )

    deleted, refused = async_to_sync(delete_sessions)(["gone", "unknown"])

    assert (deleted, refused) == (["gone"], [Refusal("unknown", "not_found")])
    assert not transcript.exists() and not database.exists() and kept.exists()
    assert list(Session.objects.values_list("id", flat=True)) == ["kept"]
    assert not ProcessRun.objects.exists()
    connection = sqlite3.connect(summaries)
    assert connection.execute("SELECT conversation_id FROM conversation_summaries").fetchall() == [("kept",)]
    connection.close()


def test_a_session_with_a_live_agent_is_kept(registered, monkeypatch, homes):  # noqa: F811
    transcript = _antigravity_session(homes, "busy")
    from twicc.agent.registry import get_agent_manager_registry

    monkeypatch.setattr(get_agent_manager_registry(), "get_agent_info", lambda session_id: object())

    assert async_to_sync(delete_sessions)(["busy"]) == ([], [Refusal("busy", "running")])
    assert transcript.exists() and Session.objects.filter(id="busy").exists()


def test_every_claude_copy_is_listed(homes):
    projects = homes / "claude" / "projects"
    copies = [_write(projects / folder / "abc.jsonl") for folder in ("-one", "-two")]
    paths = get_provider_helpers(Provider.CLAUDE_CODE).session_data_paths("abc", "-one/abc.jsonl")
    assert set(copies) <= set(paths)
    assert projects / "-one" / "abc" in paths
