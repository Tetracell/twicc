"""Permanently delete sessions: the provider's files first, then TwiCC's rows.

Files go first because a session whose transcript survives is imported again by the next sync,
while a row whose files are gone only shows as missing and can be deleted again. A session with a
live agent is refused: its provider would keep writing.

Human-only, like trust: it is exposed to the interface, never as a CLI command or agent tool.
"""

from __future__ import annotations

import asyncio
import logging
import shutil
from pathlib import Path
from typing import NamedTuple

from asgiref.sync import sync_to_async
from channels.layers import get_channel_layer

from twicc.agent.registry import get_agent_manager_registry
from twicc.core.enums import Provider
from twicc.core.models import ProcessRun, Session, SessionCron, SessionType
from twicc.providers.db_writer import (
    DeleteSessionsPayload,
    _apply_delete_sessions_payload,
    publish_deleted_sessions,
    run_under_db_write_lock,
)
from twicc.providers.helpers import get_provider_helpers
from twicc.terminal import kill_all_tmux_terminals

logger = logging.getLogger(__name__)


class Refusal(NamedTuple):
    session_id: str
    reason: str  # "not_found" | "running" | "files"


class _Target(NamedTuple):
    session_id: str
    provider: Provider
    project_id: str
    files: list[tuple[str, str]]  # (session id, file_path) of the session and its subagents


def _read_targets(session_ids: list[str]) -> list[_Target]:
    roots = Session.objects.filter(id__in=session_ids, type=SessionType.SESSION, hidden=False).values_list(
        "id", "provider", "project_id", "file_path",
    )
    targets = []
    for session_id, provider, project_id, file_path in roots:
        children = Session.objects.filter(parent_session_id=session_id).values_list("id", "file_path")
        targets.append(_Target(session_id, Provider(provider), project_id, [(session_id, file_path), *children]))
    return targets


def _remove_path(path: Path) -> None:
    if path.is_dir() and not path.is_symlink():
        shutil.rmtree(path)
    else:
        path.unlink(missing_ok=True)


def _remove_files(target: _Target) -> None:
    helpers = get_provider_helpers(target.provider)
    for session_id, file_path in target.files:
        # An id names files and folders: never one that could leave its provider's directory.
        if Path(session_id.replace(":", "_")).name != session_id.replace(":", "_") or session_id in ("", ".", ".."):
            raise OSError(f"Unsafe session id: {session_id!r}")
        for path in helpers.session_data_paths(session_id, file_path):
            _remove_path(path)
    for session_id, _file_path in target.files:
        helpers.forget_session_data(session_id)


def _delete_rows(provider: Provider, session_ids: list[str]) -> tuple[list[str], list[str], list[str]]:
    sidebar_updates: list[str] = []
    visible_deletions: list[str] = []
    deleted = _apply_delete_sessions_payload(
        DeleteSessionsPayload(provider=provider, session_ids=session_ids),
        sidebar_updates=sidebar_updates, visible_deletions=visible_deletions,
    )
    # Keyed by a plain session id, so no cascade: a kept cron would restart the session at boot.
    ProcessRun.objects.filter(session_id__in=deleted).delete()
    SessionCron.objects.filter(session_id__in=deleted).delete()
    return deleted, visible_deletions, sidebar_updates


async def delete_sessions(session_ids: list[str]) -> tuple[list[str], list[Refusal]]:
    """Delete root sessions; return the deleted ids and the ones refused, with the reason."""
    targets = await sync_to_async(_read_targets)(session_ids)
    found = {target.session_id for target in targets}
    refused = [Refusal(session_id, "not_found") for session_id in session_ids if session_id not in found]
    registry = get_agent_manager_registry()
    removed: dict[Provider, list[_Target]] = {}
    for target in targets:
        if registry.get_agent_info(target.session_id) is not None:
            refused.append(Refusal(target.session_id, "running"))
            continue
        try:
            await asyncio.to_thread(_remove_files, target)
        except OSError:
            logger.warning("Cannot delete the files of session %s", target.session_id, exc_info=True)
            refused.append(Refusal(target.session_id, "files"))
            continue
        try:
            await asyncio.to_thread(kill_all_tmux_terminals, f"s:{target.session_id}")
        except Exception:
            logger.warning("Cannot close the terminals of session %s", target.session_id, exc_info=True)
        removed.setdefault(target.provider, []).append(target)

    deleted: list[str] = []
    for provider, provider_targets in removed.items():
        ids = [target.session_id for target in provider_targets]
        deleted_ids, visible_deletions, sidebar_updates = await run_under_db_write_lock(
            lambda provider=provider, ids=ids: sync_to_async(_delete_rows)(provider, ids), content_activity=True,
        )
        deleted += ids
        await publish_deleted_sessions(deleted_ids, visible_deletions, sidebar_updates)
        await _publish_projects({target.project_id for target in provider_targets})
    return deleted, refused


async def _publish_projects(project_ids: set[str]) -> None:
    from twicc.core.models import Project
    from twicc.core.serializers import serialize_project

    layer = get_channel_layer()
    if layer is None:
        return
    projects = await sync_to_async(
        lambda: [serialize_project(project) for project in Project.objects.filter(id__in=project_ids)]
    )()
    for project in projects:
        await layer.group_send("updates", {"type": "broadcast", "data": {"type": "project_updated", "project": project}})
