"""Unit tests for automatic TwiCC plugin installation in Antigravity."""

from __future__ import annotations

from pathlib import Path

import orjson
import pytest

from twicc.providers.antigravity import plugin_install


def _bundled_version() -> str:
    from twicc.agent.plugin import get_plugin_dir

    data = orjson.loads((get_plugin_dir() / ".claude-plugin" / "plugin.json").read_bytes())
    return data["version"]


@pytest.fixture
def fake_agy(monkeypatch):
    calls: list[list[str]] = []
    responses: dict[str, tuple[int, bytes, bytes]] = {}

    async def fake_run(args, *, env, binary):
        calls.append(args)
        key = args[0]
        return responses.get(key, (0, b"", b""))

    monkeypatch.setattr("twicc.providers.antigravity.bin.resolve_agy_binary", lambda: Path("/fake/agy"))
    monkeypatch.setattr("twicc.providers.antigravity.bin.agy_environment", lambda: {"HOME": "/tmp/fake"})
    monkeypatch.setattr(plugin_install, "_run_agy_plugin", fake_run)
    return calls, responses


@pytest.mark.asyncio
async def test_skips_when_disabled(settings, fake_agy):
    calls, _ = fake_agy
    settings.ANTIGRAVITY_PLUGIN_INSTALL_ENABLED = False
    await plugin_install.ensure_twicc_plugin_installed()
    assert calls == []


@pytest.mark.asyncio
async def test_installs_when_missing(settings, fake_agy):
    calls, responses = fake_agy
    settings.ANTIGRAVITY_PLUGIN_INSTALL_ENABLED = True
    responses["list"] = (0, b"[]", b"")
    await plugin_install.ensure_twicc_plugin_installed()
    assert [c[0] for c in calls] == ["list", "install"]
    assert calls[1][1].endswith("/twicc")


@pytest.mark.asyncio
async def test_skips_install_when_up_to_date_and_enabled(settings, fake_agy):
    calls, responses = fake_agy
    settings.ANTIGRAVITY_PLUGIN_INSTALL_ENABLED = True
    payload = orjson.dumps([{"name": "twicc", "version": _bundled_version(), "enabled": True}])
    responses["list"] = (0, payload, b"")
    await plugin_install.ensure_twicc_plugin_installed()
    assert [c[0] for c in calls] == ["list"]


@pytest.mark.asyncio
async def test_enables_when_up_to_date_but_disabled(settings, fake_agy):
    calls, responses = fake_agy
    settings.ANTIGRAVITY_PLUGIN_INSTALL_ENABLED = True
    payload = orjson.dumps([{"name": "twicc", "version": _bundled_version(), "enabled": False}])
    responses["list"] = (0, payload, b"")
    await plugin_install.ensure_twicc_plugin_installed()
    assert calls == [["list", "--json"], ["enable", "twicc"]]


@pytest.mark.asyncio
async def test_reinstalls_when_outdated(settings, fake_agy):
    calls, responses = fake_agy
    settings.ANTIGRAVITY_PLUGIN_INSTALL_ENABLED = True
    payload = orjson.dumps([{"name": "twicc", "version": "0.0.1", "enabled": True}])
    responses["list"] = (0, payload, b"")
    await plugin_install.ensure_twicc_plugin_installed()
    assert [c[0] for c in calls] == ["list", "install"]


@pytest.mark.asyncio
async def test_swallows_missing_binary_error(settings, monkeypatch):
    settings.ANTIGRAVITY_PLUGIN_INSTALL_ENABLED = True

    def raise_missing():
        raise FileNotFoundError("agy missing")

    monkeypatch.setattr("twicc.providers.antigravity.bin.resolve_agy_binary", raise_missing)
    await plugin_install.ensure_twicc_plugin_installed()
