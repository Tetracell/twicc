"""Initial sync of the Antigravity conversations found on disk.

A producer thread: it reads, it never writes. Payloads go onto the shared queue the DB writer
drains (``twicc.providers.db_writer``), as for the other providers.

A conversation's project comes from ``conversation_summaries.db`` (its workspace folder). One
that has no row there yet (it appears after the first turn) is skipped this run, never given a
wrong project: the watcher creates it when the row shows up.
"""

from __future__ import annotations

import logging
import queue
import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import NamedTuple

from twicc.core.enums import Provider
from twicc.core.models import Project, Session, SessionType
from twicc.projectless import is_projectless, project_id_for_cwd, session_folder_of
from twicc.projects import compute_project_stale
from twicc.provider_homes import antigravity_brain_dir, antigravity_summaries_db_path
from twicc.providers.antigravity.layout import conversation_id_of, scan_transcripts
from twicc.providers.antigravity.summaries import Summary, SummariesReader
from twicc.providers.db_writer import (
    CreateSessionPayload,
    MarkSessionsStalePayload,
    UpdateProjectMetadataPayload,
    UpdateSessionPayload,
)
from twicc.sync_helpers import BackpressureSyncQueue, read_session_items_from_file

logger = logging.getLogger(__name__)


class _NewEntry(NamedTuple):
    relative: Path
    path: Path
    summary: Summary


def sync_all(
    sync_queue: queue.Queue,
    on_session_progress: Callable[[str, int, int], None] | None = None,
    stop_event: threading.Event | None = None,
) -> dict[str, int]:
    """Push the payloads that bring the database in line with the brain directory.

    ``inventory_complete`` is 1 only when every conversation on disk was either represented or
    deliberately left for the watcher (no workspace row yet). A skipped read or scan error sets
    it to 0, so a caller never infers a deletion from absent rows then.
    """
    started = time.monotonic()
    sync_queue = BackpressureSyncQueue(sync_queue, stop_event)
    stats = {"projects_created": 0, "sessions_created": 0, "sessions_stale": 0, "items_added": 0, "inventory_complete": 1}
    brain_dir = antigravity_brain_dir()

    try:
        brain_dir.stat()
    except FileNotFoundError:
        stats["inventory_complete"] = int(stop_event is None or not stop_event.is_set())
        logger.info("Antigravity brain dir not found: %s", brain_dir)
        return stats
    except OSError as error:
        stats["inventory_complete"] = 0
        logger.warning("Antigravity inventory cannot read %s: %s", brain_dir, error)
        return stats

    def inventory_error(error: OSError) -> None:
        stats["inventory_complete"] = 0

    on_disk = scan_transcripts(brain_dir, on_error=inventory_error)
    in_db = {
        session.file_path: session
        for session in Session.objects.filter(provider=Provider.ANTIGRAVITY, type=SessionType.SESSION)
    }

    new_ids = [conversation_id_of(relative) for relative in on_disk if str(relative) not in in_db]
    with SummariesReader(antigravity_summaries_db_path()) as reader:
        summaries = reader.get_many(new_ids)

    existing: list[tuple[Path, Session]] = []
    new_by_project: dict[str, list[_NewEntry]] = {}
    for relative, path in on_disk.items():
        session = in_db.get(str(relative))
        if session is not None:
            existing.append((path, session))
            continue
        summary = summaries.get(conversation_id_of(relative))
        if summary is None or summary.cwd is None:
            continue  # no workspace yet: the watcher creates it once the summaries row exists
        new_by_project.setdefault(project_id_for_cwd(summary.cwd), []).append(_NewEntry(relative, path, summary))

    total = len(existing) + sum(len(entries) for entries in new_by_project.values())
    done = 0
    logger.info("Antigravity sync started — %d existing, %d new conversation(s)", len(existing), total - len(existing))

    touched_projects: set[str] = set()
    for path, session in existing:
        if stop_event is not None and stop_event.is_set():
            break
        read_errors: list[OSError] = []
        to_insert = read_session_items_from_file(session, path, on_error=read_errors.append)
        if read_errors:
            stats["inventory_complete"] = 0
        elif to_insert is not None:
            stats["items_added"] += to_insert.actually_new_count
            touched_projects.add(session.project_id)
            sync_queue.put(UpdateSessionPayload(
                provider=Provider.ANTIGRAVITY, session=session, items=to_insert.items,
                last_offset=to_insert.last_offset, last_line=to_insert.last_line, mtime=to_insert.mtime,
                reset_compute_version=(to_insert.actually_new_count > 0 and session.compute_version is not None),
                clear_stale=session.stale,
            ))
        done += 1
        if on_session_progress:
            on_session_progress(session.id, done, total)

    for project_id, entries in new_by_project.items():
        if stop_event is not None and stop_event.is_set():
            break
        project_known = Project.objects.filter(id=project_id).exists()
        created_any = False
        for entry in entries:
            if stop_event is not None and stop_event.is_set():
                break
            created_any |= _push_new(entry, project_id, sync_queue, stats)
            done += 1
            if on_session_progress:
                on_session_progress(entry.summary.conversation_id, done, total)
        if created_any and not project_known:
            stats["projects_created"] += 1
        if created_any:
            touched_projects.add(project_id)

    interrupted = stop_event is not None and stop_event.is_set()
    for project_id in sorted(touched_projects):
        sync_queue.put(UpdateProjectMetadataPayload(
            provider=Provider.ANTIGRAVITY, project_id=project_id,
            recalc_sessions_count=True, recalc_mtime=True, new_stale=None,
            recalc_total_cost=False, resolve_git_root=False, git_root_directory=None,
        ))

    if not interrupted:
        gone = [session.id for path, session in in_db.items() if Path(path) not in on_disk and not session.stale]
        if gone:
            sync_queue.put(MarkSessionsStalePayload(provider=Provider.ANTIGRAVITY, session_ids=gone))
            stats["sessions_stale"] = len(gone)
    else:
        stats["inventory_complete"] = 0

    logger.info(
        "Antigravity sync %s in %.1fs — %d session(s) created, %d item(s) added",
        "interrupted" if interrupted else "complete", time.monotonic() - started,
        stats["sessions_created"], stats["items_added"],
    )
    return stats


def _push_new(entry: _NewEntry, project_id: str, sync_queue, stats: dict[str, int]) -> bool:
    """Push the creation of one conversation; ``False`` when its transcript is empty or unreadable."""
    cwd = entry.summary.cwd
    projectless = is_projectless(project_id)
    session = Session(
        id=entry.summary.conversation_id,
        project_id=project_id,
        provider=Provider.ANTIGRAVITY,
        file_path=str(entry.relative),
        type=SessionType.SESSION,
        projectless_folder=session_folder_of(cwd) if projectless else None,
    )
    if entry.summary.title:
        session.title = entry.summary.title
        session.title_origin = "auto"
    to_insert = read_session_items_from_file(session, entry.path)
    if to_insert is None:
        stats["inventory_complete"] = 0
        return False
    stats["items_added"] += to_insert.actually_new_count
    stats["sessions_created"] += 1
    sync_queue.put(CreateSessionPayload(
        provider=Provider.ANTIGRAVITY,
        project_id=project_id,
        new_project_directory=None if projectless else cwd,
        new_project_stale=False if projectless else compute_project_stale(cwd),
        session=session,
        items=to_insert.items,
        last_offset=to_insert.last_offset,
        last_line=to_insert.last_line,
        mtime=to_insert.mtime,
    ))
    return True
