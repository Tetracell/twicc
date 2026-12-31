"""Lifecycle of the Antigravity provider (phase 1: read-only).

Initial sync (a producer thread) → background compute → watcher, in that order, as for the other
providers, plus the usage quota sync. No status page, commands or model-retirement tasks.
"""

from __future__ import annotations

import asyncio
import logging
import threading
from contextlib import suppress

from django.conf import settings

from twicc.blocking_waits import EXTERNAL_WAITS
from twicc.core.enums import Provider
from twicc.orchestrator import BaseOrchestrator
from twicc.provider_homes import antigravity_brain_dir
from twicc.providers.antigravity.agent_manager import AntigravityAgentManager
from twicc.providers.antigravity.commands_task import run_commands_sync
from twicc.providers.antigravity.helpers import AntigravityHelpers
from twicc.providers.antigravity.initial_sync import sync_all
from twicc.providers.antigravity.layout import scan_transcripts
from twicc.providers.antigravity.plugin_install import ensure_twicc_plugin_installed
from twicc.providers.antigravity.sessions_watcher import get_watcher
from twicc.providers.antigravity.usage_task import run_usage_sync
from twicc.providers.background_compute_task import (
    ComputeContext,
    start_background_compute_task,
    stop_background_task,
)
from twicc.startup_progress import broadcast_startup_progress

logger = logging.getLogger(__name__)


async def _cancel_task(task: asyncio.Task, name: str) -> None:
    task.cancel()
    try:
        await task
    except asyncio.CancelledError:
        pass
    except Exception:
        logger.exception("%s ended with an exception during shutdown", name)
    logger.info("%s stopped", name)


def _on_watcher_done(task: asyncio.Task) -> None:
    if task.cancelled():
        return
    exc = task.exception()
    if exc is not None:
        logger.error("Antigravity watcher crashed — file changes will no longer be detected!", exc_info=exc)
    else:
        logger.warning("Antigravity watcher ended unexpectedly — file changes will no longer be detected")


class AntigravityOrchestrator(BaseOrchestrator):
    provider = Provider.ANTIGRAVITY

    def __init__(self) -> None:
        super().__init__()
        # This provider runs an initial sync and a background compute: the CLI must wait for both.
        self.initial_sync_done = asyncio.Event()
        self.initial_sync_succeeded = False
        self.compute_done = asyncio.Event()
        self._sync_stop_event = threading.Event()
        self._sync_task: asyncio.Task | None = None
        self._sync_thread_future: asyncio.Future | None = None
        self._orch_task: asyncio.Task | None = None
        self._compute_task: asyncio.Task | None = None
        self._compute_ctx: ComputeContext | None = None
        self._watcher_task: asyncio.Task | None = None
        self._usage_task: asyncio.Task | None = None
        self._usage_stop_event = asyncio.Event()
        self._plugin_task: asyncio.Task | None = None
        self._commands_task: asyncio.Task | None = None
        self._commands_stop_event = asyncio.Event()

    def request_thread_stop(self) -> None:
        self._sync_stop_event.set()

    async def start(self, shutdown_event: asyncio.Event, search_index_ready: asyncio.Event) -> None:
        self.search_index_ready = search_index_ready
        self._sync_stop_event.clear()
        self.initial_sync_done.clear()
        self.initial_sync_succeeded = False
        self.compute_done.clear()
        self._sync_task = self._create_task(self._initial_sync_task())
        self._orch_task = self._create_task(self._dependency_orchestrator())
        self._usage_stop_event.clear()
        interval = AntigravityHelpers.USAGE_SYNC_INTERVAL
        self._usage_task = self._create_task(run_usage_sync(self._usage_stop_event, interval))
        self._plugin_task = self._create_task(ensure_twicc_plugin_installed())
        self._commands_stop_event.clear()
        self._commands_task = self._create_task(run_commands_sync(self._commands_stop_event, after=self._plugin_task))

    async def shutdown(self) -> None:
        self._sync_stop_event.set()
        if self._compute_ctx is not None:
            self._compute_ctx.stop_event.set()
        self.initial_sync_done.set()
        self.compute_done.set()
        self._usage_stop_event.set()
        self._commands_stop_event.set()
        if self._commands_task is not None:
            await _cancel_task(self._commands_task, "Antigravity commands sync task")
        if self._plugin_task is not None:
            await _cancel_task(self._plugin_task, "Antigravity plugin install task")
        if self._usage_task is not None:
            await _cancel_task(self._usage_task, "Antigravity usage sync task")

        # Before any await: the dependency task is released by initial_sync_done and must not
        # start compute or the watcher while the provider is going down.
        if self._orch_task is not None:
            await _cancel_task(self._orch_task, "Antigravity orchestrator task")
        if self._sync_task is not None:
            await _cancel_task(self._sync_task, "Antigravity initial sync task")
        # Cancelling the wrapper does not stop the producer thread: wait for it for real.
        if self._sync_thread_future is not None and not self._sync_thread_future.done():
            with suppress(Exception):
                await asyncio.shield(self._sync_thread_future)
            self._sync_thread_future = None
        if self._sync_task is not None:
            # A cancelled sync never pushed its completion marker: push it so every payload of
            # this run is proven applied before the provider counts as stopped.
            from twicc.providers.db_writer import InitialSyncDoneMarker, put_thread_message

            with suppress(Exception):
                done_future = asyncio.get_running_loop().create_future()
                await put_thread_message(InitialSyncDoneMarker(provider=self.provider, done_future=done_future))
                await done_future

        watcher = get_watcher()
        watcher.stop_watcher()
        if self._watcher_task is not None:
            await _cancel_task(self._watcher_task, "Antigravity watcher")
        else:
            await watcher._drain_changes()

        if self._compute_task is not None:
            from twicc.providers.db_writer import abandon_compute_run

            await abandon_compute_run(self._compute_ctx.run_id, self.provider)
            await _cancel_task(self._compute_task, "Antigravity background compute task")
            await stop_background_task(self._compute_ctx)

        from twicc.agent.registry import get_agent_manager_registry

        manager = get_agent_manager_registry().get(self.provider)
        if isinstance(manager, AntigravityAgentManager):
            await manager.shutdown(timeout=5.0)

    async def _initial_sync_task(self) -> None:
        try:
            await self._run_initial_sync()
        except Exception:
            logger.exception("Initial sync task for %s failed", self.provider.value)
        finally:
            self.initial_sync_done.set()

    async def _run_initial_sync(self) -> None:
        from twicc.providers.db_writer import InitialSyncDoneMarker, get_thread_queue, put_thread_message

        loop = asyncio.get_running_loop()
        provider_value = self.provider.value
        total = await asyncio.to_thread(lambda: len(scan_transcripts(antigravity_brain_dir())))
        await broadcast_startup_progress("initial_sync", 0, total, provider=provider_value)
        progress = {"current": 0}

        def on_session_progress(session_id: str, idx: int, count: int) -> None:
            progress["current"] += 1
            asyncio.run_coroutine_threadsafe(
                broadcast_startup_progress("initial_sync", progress["current"], total, provider=provider_value), loop,
            )

        logger.info("Starting Antigravity data synchronization...")
        self._sync_thread_future = asyncio.ensure_future(
            EXTERNAL_WAITS.run(
                sync_all, get_thread_queue(), on_session_progress=on_session_progress, stop_event=self._sync_stop_event,
            )
        )
        sync_error: Exception | None = None
        sync_stats: dict[str, int] = {}
        try:
            # Shielded: shutdown() must be able to await the thread future after cancelling this task.
            sync_stats = await asyncio.shield(self._sync_thread_future)
        except Exception as exc:
            sync_error = exc

        done_future = loop.create_future()
        if not await put_thread_message(
            InitialSyncDoneMarker(provider=self.provider, done_future=done_future), self._sync_stop_event,
        ):
            if sync_error is not None:
                logger.error("Initial sync for %s crashed during shutdown", provider_value, exc_info=sync_error)
            return
        failed_payloads = await done_future
        if sync_error is not None:
            raise sync_error
        if failed_payloads:
            logger.error(
                "Initial sync for %s completed with %d payload(s) that failed to apply; "
                "the affected sessions are re-synced on the next start", provider_value, failed_payloads,
            )
        self.initial_sync_succeeded = failed_payloads == 0 and sync_stats.get("inventory_complete") == 1
        await broadcast_startup_progress("initial_sync", total, total, provider=provider_value, completed=True)
        logger.info("Antigravity data synchronized (%d conversation(s) on disk)", total)

    async def _dependency_orchestrator(self) -> None:
        """After the initial sync: background compute at once, the watcher once the search index is ready."""
        await self.initial_sync_done.wait()
        watcher = get_watcher()
        watcher.prepare_start()
        self._compute_ctx = ComputeContext(
            provider=self.provider,
            compute_version=settings.ANTIGRAVITY_COMPUTE_VERSION,
            compute_factory="twicc.providers.antigravity.compute:get_compute",
        )
        self._compute_task = self._create_task(
            start_background_compute_task(
                self._compute_ctx, initial_done=self.compute_done, work_state=self.compute_work,
            )
        )
        self._compute_task.add_done_callback(lambda _t: self.compute_done.set())
        logger.info("Antigravity background compute started (after initial sync)")

        assert self.search_index_ready is not None, "search_index_ready must be set by start()"
        await self.search_index_ready.wait()
        self._watcher_task = self._create_task(watcher.start_watcher())
        self._watcher_task.add_done_callback(_on_watcher_done)
        logger.info("Antigravity watcher started (after initial sync + search index ready)")
