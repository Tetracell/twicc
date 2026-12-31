"""Install or refresh the TwiCC plugin (34 ``twicc-*`` skills) in Antigravity.

``agy plugin install`` converts TwiCC's existing Claude Code plugin directory
directly into Antigravity's plugin store, so no duplicate manifest or skill
files are needed. Startup checks ``agy plugin list --json`` first and only
installs when the plugin is missing or its version differs from ``plugin.json``.

Failures are logged and never raised — TwiCC keeps starting even if ``agy`` is
missing or misconfigured.
"""

from __future__ import annotations

import asyncio
import logging
from pathlib import Path

import orjson

logger = logging.getLogger(__name__)


def _read_bundled_version(plugin_dir: Path) -> str | None:
    manifest = plugin_dir / ".claude-plugin" / "plugin.json"
    try:
        data = orjson.loads(manifest.read_bytes())
    except (OSError, ValueError):
        logger.warning("Could not read TwiCC plugin manifest at %s", manifest)
        return None
    version = data.get("version")
    return version if isinstance(version, str) and version else None


async def _run_agy_plugin(args: list[str], *, env: dict[str, str], binary: Path) -> tuple[int, bytes, bytes]:
    process = await asyncio.create_subprocess_exec(
        str(binary),
        "plugin",
        *args,
        env=env,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    stdout, stderr = await process.communicate()
    return process.returncode or 0, stdout, stderr


def _find_installed(plugins_json: bytes, plugin_name: str) -> dict | None:
    if not plugins_json.strip():
        return None
    entries = orjson.loads(plugins_json)
    if not isinstance(entries, list):
        return None
    for entry in entries:
        if isinstance(entry, dict) and entry.get("name") == plugin_name:
            return entry
    return None


async def ensure_twicc_plugin_installed() -> None:
    """Ensure the bundled TwiCC plugin is installed and enabled in Antigravity."""
    from django.conf import settings

    if not settings.ANTIGRAVITY_PLUGIN_INSTALL_ENABLED:
        logger.info("Antigravity plugin install skipped (TWICC_NO_ANTIGRAVITY_PLUGIN is set)")
        return

    from twicc.agent.plugin import PLUGIN_NAME, get_plugin_dir
    from twicc.providers.antigravity.bin import agy_environment, resolve_agy_binary

    plugin_dir = get_plugin_dir().resolve()
    bundled_version = await asyncio.to_thread(_read_bundled_version, plugin_dir)
    if bundled_version is None:
        return

    try:
        binary = await asyncio.to_thread(resolve_agy_binary)
        env = await asyncio.to_thread(agy_environment)

        rc, stdout, stderr = await _run_agy_plugin(["list", "--json"], env=env, binary=binary)
        if rc != 0:
            logger.warning(
                "agy plugin list failed (rc=%s): %s", rc, stderr.decode(errors="replace").strip(),
            )
            return

        installed = _find_installed(stdout, PLUGIN_NAME)
        if installed is not None and installed.get("version") == bundled_version:
            if installed.get("enabled", True):
                logger.debug("TwiCC Antigravity plugin %s already installed and enabled", bundled_version)
                return
            rc, _, stderr = await _run_agy_plugin(["enable", PLUGIN_NAME], env=env, binary=binary)
            if rc != 0:
                logger.warning(
                    "agy plugin enable %s failed (rc=%s): %s",
                    PLUGIN_NAME, rc, stderr.decode(errors="replace").strip(),
                )
            else:
                logger.info("Enabled TwiCC Antigravity plugin %s", bundled_version)
            return

        rc, _, stderr = await _run_agy_plugin(["install", str(plugin_dir)], env=env, binary=binary)
        if rc != 0:
            logger.warning(
                "agy plugin install failed (rc=%s): %s", rc, stderr.decode(errors="replace").strip(),
            )
            return
        logger.info("Installed TwiCC Antigravity plugin %s from %s", bundled_version, plugin_dir)
    except Exception:
        logger.warning("Antigravity plugin setup failed", exc_info=True)
