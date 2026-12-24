"""Background task syncing Antigravity plugin skills into the ``Command`` table.

Reads enabled plugins from ``agy plugin list --json`` (so both TwiCC's 34
``twicc-*`` skills and any user-installed Antigravity plugins show up in the
composer's ``/`` autocomplete), extracts optional ``description`` and
``argument-hint`` frontmatter from each skill's ``SKILL.md``, and reconciles
the rows through :func:`twicc.providers.commands_sync.apply_desired_commands`.
"""

from __future__ import annotations

import asyncio
import logging
from pathlib import Path
from typing import Any

import orjson

from twicc.core.enums import Provider
from twicc.providers.commands_sync import apply_desired_commands

logger = logging.getLogger(__name__)

ACTIVATION_CHAR = "/"
SYNC_INTERVAL = 5 * 60
_FRONTMATTER_MAX_BYTES = 2048


def _parse_frontmatter(skill_md: Path) -> tuple[str, str]:
    """Return ``(description, argument_hint)`` from a ``SKILL.md`` YAML header."""
    try:
        with skill_md.open("rb") as fh:
            head = fh.read(_FRONTMATTER_MAX_BYTES).decode("utf-8", errors="replace")
    except OSError:
        return "", ""
    lines = head.splitlines()
    if not lines or lines[0].strip() != "---":
        return "", ""
    description = ""
    argument_hint = ""
    for line in lines[1:]:
        if line.strip() == "---":
            break
        key, sep, value = line.partition(":")
        if not sep:
            continue
        key = key.strip()
        value = value.strip().strip('"').strip("'")
        if key == "description" and value:
            description = value
        elif key == "argument-hint" and value:
            argument_hint = value
    return description, argument_hint


def _build_desired_commands(plugins_json: bytes) -> dict[tuple[str | None, str], dict[str, Any]]:
    """Map ``agy plugin list --json`` output onto ``apply_desired_commands`` rows."""
    if not plugins_json.strip():
        return {}
    entries = orjson.loads(plugins_json)
    if not isinstance(entries, list):
        return {}
    desired: dict[tuple[str | None, str], dict[str, Any]] = {}
    for entry in entries:
        if not isinstance(entry, dict) or not entry.get("enabled", True):
            continue
        plugin_name = entry.get("name")
        plugin_path = entry.get("path")
        skills = entry.get("skills")
        if not isinstance(skills, list):
            continue
        skills_dir = Path(plugin_path) / "skills" if isinstance(plugin_path, str) and plugin_path else None
        for skill in skills:
            if not isinstance(skill, str) or not skill:
                continue
            key = (None, skill)
            if key in desired:
                continue
            description, argument_hint = (
                _parse_frontmatter(skills_dir / skill / "SKILL.md") if skills_dir is not None else ("", "")
            )
            desired[key] = {
                "plugin_name": plugin_name if isinstance(plugin_name, str) else None,
                "description": description,
                "argument_hint": argument_hint,
                "is_builtin": False,
                "is_workflow": False,
            }
    return desired


async def _apply_commands_sync(desired: dict[tuple[str | None, str], dict[str, Any]]) -> dict[str, int]:
    from asgiref.sync import sync_to_async

    from twicc.providers.db_writer import run_under_db_write_lock

    return await run_under_db_write_lock(
        lambda: sync_to_async(apply_desired_commands)(
            provider=Provider.ANTIGRAVITY.value,
            activation_char=ACTIVATION_CHAR,
            desired=desired,
        )
    )


async def sync_commands_once() -> dict[str, int] | None:
    """Query ``agy plugin list --json`` once and reconcile ``Command`` rows."""
    from twicc.providers.antigravity.bin import agy_environment, resolve_agy_binary
    from twicc.providers.antigravity.plugin_install import _run_agy_plugin

    try:
        binary = await asyncio.to_thread(resolve_agy_binary)
        env = await asyncio.to_thread(agy_environment)
        rc, stdout, stderr = await _run_agy_plugin(["list", "--json"], env=env, binary=binary)
        if rc != 0:
            logger.warning(
                "Antigravity commands sync failed (agy plugin list rc=%s): %s",
                rc, stderr.decode(errors="replace").strip(),
            )
            return None
        desired = await asyncio.to_thread(_build_desired_commands, stdout)
        stats = await _apply_commands_sync(desired)
        if stats["created"] or stats["updated"] or stats["deleted"]:
            logger.info("Antigravity commands synced: %s", stats)
        return stats
    except Exception:
        logger.warning("Antigravity commands sync failed", exc_info=True)
        return None


async def run_commands_sync(stop_event: asyncio.Event, *, after: asyncio.Task | None = None) -> None:
    """Run commands sync immediately (optionally after plugin install), then every ``SYNC_INTERVAL``."""
    if after is not None:
        try:
            await after
        except (asyncio.CancelledError, Exception):
            pass
    while not stop_event.is_set():
        await sync_commands_once()
        try:
            await asyncio.wait_for(stop_event.wait(), timeout=SYNC_INTERVAL)
        except TimeoutError:
            continue
