"""Usage quotas of Antigravity, read with ``agy usage --json``.

The command reports the weekly and 5-hour quotas without running a turn. They map onto the
``seven_day`` and ``five_hour`` columns of :class:`UsageSnapshot`.

``agy usage`` takes no flag selecting a store: with a relocated Antigravity home it would
read the account of the default one, so no quota is fetched then.
"""

from __future__ import annotations

import asyncio
import logging
from datetime import UTC, datetime
from pathlib import Path

import orjson

from twicc.core.enums import Provider
from twicc.core.models import UsageSnapshot
from twicc.provider_homes import antigravity_launch_args
from twicc.providers.antigravity.bin import agy_environment, resolve_agy_binary

logger = logging.getLogger(__name__)

USAGE_TIMEOUT = 60
# ``window`` of an ``agy`` bucket -> column prefix.
_WINDOWS = {"5h": "five_hour", "weekly": "seven_day"}


async def fetch_usage() -> dict | None:
    """The raw JSON answer of ``agy usage --json``, or ``None``."""
    if antigravity_launch_args():
        return None
    try:
        process = await asyncio.create_subprocess_exec(
            str(resolve_agy_binary()), "usage", "--json",
            stdin=asyncio.subprocess.DEVNULL, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL,
            env=agy_environment(), cwd=Path.home(),
        )
    except OSError as e:
        logger.warning("Antigravity usage: cannot run agy: %s", e)
        return None
    try:
        output, _ = await asyncio.wait_for(process.communicate(), USAGE_TIMEOUT)
    except TimeoutError:
        logger.warning("Antigravity usage: agy did not answer in %d seconds", USAGE_TIMEOUT)
        return None
    finally:
        if process.returncode is None:
            process.kill()
            await process.wait()
    if process.returncode != 0:
        logger.warning("Antigravity usage: agy exited with code %s", process.returncode)
        return None
    try:
        return orjson.loads(output)
    except orjson.JSONDecodeError:
        logger.warning("Antigravity usage: agy did not answer with JSON")
        return None


def usage_snapshot_fields(raw: dict) -> dict | None:
    """``UsageSnapshot`` columns of an ``agy usage`` answer, ``None`` when it carries no quota.

    When several model groups have the same window, the most used one wins.
    """
    fields: dict = {
        "provider": Provider.ANTIGRAVITY.value,
        "fetched_at": datetime.now(UTC),
        "raw_response": raw,
    }
    try:
        buckets = [bucket for group in raw["command"]["data"]["groups"] for bucket in group["buckets"]]
    except (KeyError, TypeError):
        return None
    found = False
    for bucket in buckets:
        prefix = _WINDOWS.get(bucket.get("window"))
        remaining = bucket.get("remaining_fraction")
        if prefix is None or not isinstance(remaining, (int, float)):
            continue
        utilization = round(min(max(1 - remaining, 0), 1) * 100, 2)
        if utilization < fields.get(f"{prefix}_utilization", -1):
            continue
        try:
            resets_at = datetime.fromisoformat(bucket["reset_time"])
        except (KeyError, TypeError, ValueError):
            resets_at = None
        fields[f"{prefix}_utilization"] = utilization
        fields[f"{prefix}_resets_at"] = resets_at
        found = True
    return fields if found else None


async def fetch_and_save_usage() -> UsageSnapshot | None:
    """Fetch the quotas and persist them through the DB writer."""
    from twicc.providers.db_writer import _CreateUsageSnapshotJob, submit_async_job

    raw = await fetch_usage()
    fields = usage_snapshot_fields(raw) if raw is not None else None
    if fields is None:
        return None
    future = asyncio.get_running_loop().create_future()
    try:
        return await submit_async_job(_CreateUsageSnapshotJob(
            provider=Provider.ANTIGRAVITY, fields=fields, future=future,
        ))
    except Exception as e:  # noqa: BLE001 - log and surface as a soft miss
        logger.error("Failed to save Antigravity usage snapshot: %s", e, exc_info=True)
        return None
