"""The agent settings Antigravity declares."""

from tests.antigravity_support import registered  # noqa: F401 - a fixture
from twicc.core.services.trust import clamp_permission_mode_for_untrusted
from twicc.providers.antigravity.helpers import AntigravityHelpers
from twicc.providers.helpers import AgentSettings


def test_unset_settings_resolve_to_the_defaults_of_agy():
    helpers = AntigravityHelpers()
    resolved = helpers.resolve_agent_settings(AgentSettings())
    assert resolved == AgentSettings(selected_model="gemini-helium", effort="high", permission_mode="default")


def test_the_pickers_offer_the_values_agy_takes():
    helpers = AntigravityHelpers()
    assert [entry["selected_model"] for entry in helpers.serialize_model_registry()] == [
        "gemini-4-hydrogen", "gemini-helium",
    ]
    choices = helpers.get_agent_settings_choices()
    assert set(helpers.AGENT_SETTINGS_FIELDS_MAPPING) == {"selected_model", *choices}


def test_an_untrusted_project_allows_only_asking_and_planning(registered):
    assert clamp_permission_mode_for_untrusted("antigravity", "auto") == "default"
    assert clamp_permission_mode_for_untrusted("antigravity", "plan") == "plan"
