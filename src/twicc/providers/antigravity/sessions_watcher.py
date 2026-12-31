"""File watcher for Antigravity's ``<brain>/<conversation id>/.system_generated/logs/transcript.jsonl``.

Everything generic (incremental sync, broadcasts, search indexing) is the base watcher's. What is
Antigravity's own: which files are sessions, and which project a conversation belongs to, which
the transcript does not say. That comes from ``conversation_summaries.db``, whose row appears
only after the first turn, or from the launch for a conversation TwiCC started. With neither, the
file is not turned into a session (``row_ready`` False) and is looked at again, a few times over
a minute, then on its next change.
"""

from __future__ import annotations

import asyncio
import logging
from pathlib import Path

from watchfiles import Change

from twicc.core.models import SessionType
from twicc.projectless import is_projectless, project_id_for_cwd, session_folder_of
from twicc.provider_homes import antigravity_brain_dir
from twicc.providers.antigravity import launches
from twicc.providers.antigravity.artifacts import sync_conversation_artifacts
from twicc.providers.antigravity.compute import get_compute as _get_compute
from twicc.providers.antigravity.layout import conversation_id_of, scan_transcripts
from twicc.providers.antigravity.summaries import read_summary
from twicc.providers.compute_base import BaseSessionCompute
from twicc.providers.sessions_watcher import BaseSessionsWatcher, ParsedSessionFile

logger = logging.getLogger(__name__)

# A conversation whose summaries row is not there yet is looked at again after these delays (seconds).
RETRY_DELAYS = (2.0, 5.0, 10.0, 20.0, 30.0)


class AntigravitySessionsWatcher(BaseSessionsWatcher):
    consumer_lane_name = "session-change-consumer:antigravity"

    def __init__(self) -> None:
        super().__init__()
        # Resolved at instantiation, never at import: the home is configurable per instance.
        self.projects_dir = antigravity_brain_dir()
        self._retries: dict[Path, int] = {}
        self._retry_handles: dict[Path, asyncio.TimerHandle] = {}

    def enumerate_session_files(self, projects_dir: Path) -> list[Path]:
        return sorted(scan_transcripts(projects_dir).values())

    async def parse_session_file(self, path: Path) -> ParsedSessionFile | None:
        try:
            relative = path.relative_to(self.projects_dir)
        except ValueError:
            return None
        conversation_id = conversation_id_of(relative)
        if conversation_id is None:
            return None
        summary = await asyncio.to_thread(read_summary, conversation_id)
        cwd = (summary.cwd if summary is not None else None) or launches.launch_cwd(conversation_id)
        if cwd is None:
            self._retry_later(path)
            return ParsedSessionFile(
                project_id="", session_id=conversation_id, type=SessionType.SESSION,
                file_path=str(relative), row_ready=False,
            )
        self._retries.pop(path, None)
        self._cancel_retry(path)
        await asyncio.to_thread(sync_conversation_artifacts, conversation_id, brain_dir=self.projects_dir)
        project_id = project_id_for_cwd(cwd)
        return ParsedSessionFile(
            project_id, conversation_id, SessionType.SESSION, file_path=str(relative),
            title=(summary.title or None) if summary is not None else None,
            projectless_folder=session_folder_of(cwd) if is_projectless(project_id) else None,
        )

    def _retry_later(self, path: Path) -> None:
        attempt = self._retries.get(path, 0)
        if attempt >= len(RETRY_DELAYS) or path in self._retry_handles:
            return
        self._retries[path] = attempt + 1
        loop = asyncio.get_running_loop()

        def fire() -> None:
            self._retry_handles.pop(path, None)
            self._enqueue(path, Change.modified)

        self._retry_handles[path] = loop.call_later(RETRY_DELAYS[attempt], fire)

    def _cancel_retry(self, path: Path) -> None:
        handle = self._retry_handles.pop(path, None)
        if handle is not None:
            handle.cancel()

    def stop_watcher(self) -> None:
        for handle in self._retry_handles.values():
            handle.cancel()
        self._retry_handles.clear()
        self._retries.clear()
        super().stop_watcher()

    def get_compute(self) -> BaseSessionCompute:
        return _get_compute()


_watcher: AntigravitySessionsWatcher | None = None


def get_watcher() -> AntigravitySessionsWatcher:
    """The process-local watcher singleton (shared stop/boost events and fast-poll deadline)."""
    global _watcher
    if _watcher is None:
        _watcher = AntigravitySessionsWatcher()
    return _watcher
