"""Shared fixtures for the Antigravity tests."""

from __future__ import annotations

import pytest

from twicc.core.enums import Provider
from twicc.providers.antigravity.helpers import AntigravityHelpers
from twicc.providers.helpers import get_provider_helpers_registry


@pytest.fixture
def registered(monkeypatch):
    """Antigravity's helpers in the registry, for this test only (the gate stays off for the suite)."""
    registry = get_provider_helpers_registry()
    monkeypatch.setitem(registry._helpers, Provider.ANTIGRAVITY, AntigravityHelpers())
