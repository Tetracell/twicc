"""The Antigravity provider is opt-in and never changes what the other providers do."""

from __future__ import annotations

import pytest
from django.test import override_settings

from twicc.core.enums import Provider
from twicc.providers.antigravity.gate import is_compiled_in


def test_new_provider_is_the_last_member_so_fallbacks_keep_their_order():
    assert list(Provider)[:2] == [Provider.CLAUDE_CODE, Provider.CODEX]
    assert list(Provider)[-1] is Provider.ANTIGRAVITY


def test_the_provider_is_off_unless_the_user_opts_in():
    assert is_compiled_in() is False


@pytest.mark.parametrize("value", [True, False])
def test_the_gate_follows_the_setting_at_call_time(value):
    with override_settings(ANTIGRAVITY_ENABLED=value):
        assert is_compiled_in() is value


def test_history_tool_calls_are_not_read_with_another_providers_shape():
    from twicc.providers.history_facts import HistoryFactContext

    facts = HistoryFactContext.__new__(HistoryFactContext)
    facts.provider = Provider.ANTIGRAVITY
    assert list(facts._tool_calls({"type": "assistant", "message": {"content": [{"type": "tool_use", "id": "x"}]}})) == []


def test_compiled_in_providers_hides_the_opt_in_provider_until_enabled():
    from twicc.core.enums import compiled_in_providers

    with override_settings(ANTIGRAVITY_ENABLED=False):
        assert compiled_in_providers() == (Provider.CLAUDE_CODE, Provider.CODEX)
    with override_settings(ANTIGRAVITY_ENABLED=True):
        assert compiled_in_providers() == (Provider.CLAUDE_CODE, Provider.CODEX, Provider.ANTIGRAVITY)
