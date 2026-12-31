"""Agent settings of the Antigravity provider. Django-free, like its siblings."""

from __future__ import annotations

from twicc.core.enums import Provider
from twicc.providers.helpers import AgentSettingCategory, ModelVersion, assert_unique_weights

# The models ``agy acp`` offers (its ``model`` option). A list kept here, like the other
# providers': the pickers need it before any session exists. ``full_name`` is the value
# sent to ``agy``. The thinking level is a separate option.
MODEL_VERSIONS: list[ModelVersion] = [
    ModelVersion(
        provider=Provider.ANTIGRAVITY, model="gemini-hydrogen", version="4", full_name="gemini-4-hydrogen",
        retirement_date=None, latest=True, weight=20, provider_extra=None,
    ),
    ModelVersion(
        provider=Provider.ANTIGRAVITY, model="gemini-helium", version="", full_name="gemini-helium",
        retirement_date=None, latest=True, weight=10, provider_extra=None,
    ),
]
assert_unique_weights(MODEL_VERSIONS)

# Mirrored by ``frontend/src/providers/antigravity/constants.js``.
EFFORTS = ["low", "medium", "high", "xhigh"]
# The ACP session modes. There is deliberately no "skip permissions" mode.
PERMISSION_MODES = ["default", "accept-edits", "auto", "plan"]

AGENT_SETTINGS_CHOICES: dict[str, list] = {"effort": EFFORTS, "permission_mode": PERMISSION_MODES}

AGENT_SETTINGS_DESCRIPTIONS: dict[str, dict] = {
    "permission_mode": {
        "default": "Asks before edits and commands, following agy's permission settings.",
        "accept-edits": "Approves file edits in the workspace without asking.",
        "auto": "Approves edits and safe commands; asks before irreversible actions.",
        "plan": "Plans before executing.",
    },
}

AGENT_SETTINGS_ALIASES: dict[str, dict[str, str]] = {"effort": {"min": "low", "max": "xhigh"}}

# The defaults are those ``agy`` itself starts a session with.
SYNCED_SETTINGS_DEFAULTS: dict = {
    "antigravityDefaultModel": "gemini-helium",
    "antigravityDefaultEffort": "high",
    "antigravityDefaultPermissionMode": "default",
    "antigravityDefaultUntrustedPermissionMode": "default",
}

AGENT_SETTINGS_FIELDS_MAPPING: dict[str, str] = {
    "selected_model": "antigravityDefaultModel",
    "effort": "antigravityDefaultEffort",
    "permission_mode": "antigravityDefaultPermissionMode",
}

# All three are ``session/set_config_option`` calls, made before the next prompt.
AGENT_SETTINGS_CATEGORIES: dict[AgentSettingCategory, list[str]] = {
    AgentSettingCategory.LIVE: [],
    AgentSettingCategory.IDLE: ["selected_model", "effort", "permission_mode"],
    AgentSettingCategory.STARTUP: [],
}

UNTRUSTED_PERMISSION_MODES: frozenset[str] = frozenset({"default", "plan"})
UNTRUSTED_PERMISSION_MODE_SYNCED_KEY: str = "antigravityDefaultUntrustedPermissionMode"

# The window ``agy`` 1.6.1 reports for both models (ACP ``usage_update.size``).
CONTEXT_WINDOW = 1_048_576
