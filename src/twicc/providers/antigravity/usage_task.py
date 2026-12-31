"""Periodic sync of the Antigravity usage quotas, as for the other providers."""

from __future__ import annotations

import asyncio
import logging
from contextlib import suppress

from twicc.core.enums import Provider
from twicc.usage_task import (
    broadcast_usage_updated,
    get_usage_wake_event,
    should_run_usage_cycle,
    wait_for_usage_resume,
)

from .usage import fetch_and_save_usage

logger = logging.getLogger(__name__)


async def run_usage_sync(stop_event: asyncio.Event, interval: float) -> None:
    """Fetch once at startup, then every ``interval`` while someone may need the data."""
    wake_event = get_usage_wake_event()
    first_cycle = True
    while not stop_event.is_set():
        if not first_cycle and not should_run_usage_cycle():
            await wait_for_usage_resume(stop_event, interval)
            continue
        first_cycle = False
        wake_event.clear()
        try:
            snapshot = await fetch_and_save_usage()
            await broadcast_usage_updated(Provider.ANTIGRAVITY, snapshot is not None)
        except Exception:
            logger.exception("Antigravity usage sync failed")
        with suppress(TimeoutError):
            await asyncio.wait_for(stop_event.wait(), timeout=interval)
