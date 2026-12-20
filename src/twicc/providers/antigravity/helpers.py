"""Antigravity provider helpers (read-only in phase 1).

Reading a session and the agent settings of ``agy`` are here. Questions and renaming
are empty or refused for now.
Design: ``docs/plans/2026-12-17-antigravity-mvp-design.md``.
"""

from __future__ import annotations

from collections.abc import Iterable
from pathlib import Path
from typing import TYPE_CHECKING, ClassVar

import orjson
from django.conf import settings

from twicc.core.content_storage.readers import effective_current, load_current
from twicc.core.enums import Provider
from twicc.provider_homes import antigravity_home, antigravity_summaries_db_path
from twicc.providers.antigravity import constants, transcript
from twicc.providers.antigravity.summaries import forget_conversation
from twicc.providers.helpers import AgentSettingCategory, AttachmentPolicy, BaseProviderHelpers, ModelVersion

if TYPE_CHECKING:
    from twicc.core.models import SessionItem

# Nothing is delivered natively: every attachment is handed over as a file, named in the
# prompt's attachments list (``providers/antigravity/attachments.py``). ``agy`` advertises image
# and embedded-context prompt input over ACP; native delivery would need its transcript shape.
ATTACHMENT_POLICY = AttachmentPolicy(
    native_kinds=frozenset(),
    pdf_native_max_bytes=None,
    text_native_max_bytes=None,
    max_native_items=0,
    max_native_items_1m=0,
    volume_budget=0,
    volume_budget_third_party=0,
    image_long_edge=2000,
    per_image_base64_limit=None,
    per_image_base64_limit_third_party=None,
)


class AntigravityHelpers(BaseProviderHelpers):
    provider: ClassVar[Provider] = Provider.ANTIGRAVITY
    LABEL: ClassVar[str] = "Antigravity"
    USAGE_SYNC_INTERVAL: ClassVar[int | None] = 5 * 60
    # No price table: quotas are shown without cost figures.
    USAGE_HAS_COSTS: ClassVar[bool] = False

    def session_data_paths(self, session_id: str, file_path: str) -> list[Path]:
        home = antigravity_home().path
        database = home / "conversations" / f"{session_id}.db"
        return [
            home / "brain" / session_id,
            database, database.with_name(database.name + "-wal"), database.with_name(database.name + "-shm"),
            home / "annotations" / f"{session_id}.pbtxt",
            home / "presence" / f"{session_id}.lock",
        ]

    def forget_session_data(self, session_id: str) -> None:
        forget_conversation(antigravity_summaries_db_path(), session_id)
    MODEL_VERSIONS: ClassVar[list[ModelVersion]] = constants.MODEL_VERSIONS
    SYNCED_SETTINGS_DEFAULTS: ClassVar[dict] = constants.SYNCED_SETTINGS_DEFAULTS
    AGENT_SETTINGS_CATEGORIES: ClassVar[dict[AgentSettingCategory, list[str]]] = constants.AGENT_SETTINGS_CATEGORIES
    AGENT_SETTINGS_FIELDS_MAPPING: ClassVar[dict[str, str]] = constants.AGENT_SETTINGS_FIELDS_MAPPING
    AGENT_SETTINGS_DESCRIPTIONS: ClassVar[dict[str, dict]] = constants.AGENT_SETTINGS_DESCRIPTIONS
    AGENT_SETTINGS_ALIASES: ClassVar[dict[str, dict[str, str]]] = constants.AGENT_SETTINGS_ALIASES
    UNTRUSTED_PERMISSION_MODES: ClassVar[frozenset[str]] = constants.UNTRUSTED_PERMISSION_MODES
    UNTRUSTED_PERMISSION_MODE_SYNCED_KEY: ClassVar[str | None] = constants.UNTRUSTED_PERMISSION_MODE_SYNCED_KEY

    # What ``agy`` sets in the processes of its own sessions. Narrow on purpose: any other
    # ``ANTIGRAVITY_*`` variable is the user's configuration.
    _SESSION_ENV_NAMES: ClassVar[frozenset[str]] = frozenset({
        "ANTIGRAVITY_LS_ADDRESS",
        "ANTIGRAVITY_CSRF_TOKEN",
        "ANTIGRAVITY_CONVERSATION_ID",
    })
    _SESSION_ENV_PREFIX: ClassVar[str] = "ANTIGRAVITY_PROJECT_"

    def purge_env_vars(self, env: dict) -> None:
        """Strip the markers of an enclosing ``agy`` session from ``env`` in place."""
        for key in list(env):
            if key in self._SESSION_ENV_NAMES or key.startswith(self._SESSION_ENV_PREFIX):
                del env[key]

    @property
    def current_compute_version(self) -> int | None:
        """Return :data:`settings.ANTIGRAVITY_COMPUTE_VERSION`; bump it when the pipeline learns a new mapping."""
        return settings.ANTIGRAVITY_COMPUTE_VERSION

    # ── classification ────────────────────────────────────────────────────

    def is_command_message(self, content: str) -> bool:
        """``agy`` has no local slash-command echo in its transcript."""
        return False

    def is_final_assistant_message(self, parsed: dict) -> bool | None:
        """A planner line with text and no tool call closes the turn; one with tool calls does not."""
        if parsed.get("type") != transcript.TYPE_PLANNER_RESPONSE:
            return None
        if transcript.tool_calls(parsed):
            return False
        return True if parsed.get("content") else None

    # ── text ──────────────────────────────────────────────────────────────

    def extract_indexable_text_from_parsed(self, parsed: dict) -> str:
        """The user's own request, or the assistant's reply; nothing for tool, thinking or system lines."""
        kind = parsed.get("type")
        content = parsed.get("content")
        if not isinstance(content, str):
            return ""
        if kind == transcript.TYPE_USER_INPUT:
            return transcript.split_user_input(content).request
        if kind == transcript.TYPE_PLANNER_RESPONSE:
            return content
        return ""

    def extract_timeline_text_from_parsed(self, parsed: dict) -> str:
        return self.extract_indexable_text_from_parsed(parsed)

    # ── tool results ──────────────────────────────────────────────────────

    def get_tool_results(self, items: Iterable[SessionItem], tool_use_id: str) -> list[dict]:
        """One payload per linked result line.

        ``items`` are already the lines linked to ``tool_use_id``: ``agy`` results carry no id of
        their own (they pair by position), so the link is the only mapping there is.
        """
        results: list[dict] = []
        for item in items:
            try:
                load_current([item])
                parsed = orjson.loads(effective_current(item))
            except orjson.JSONDecodeError:
                continue
            if parsed.get("type") != transcript.TYPE_GENERIC:
                continue
            body = transcript.split_result(parsed.get("content") or "").body
            error = transcript.error_text(parsed)
            payload = {"type": "tool_result", "tool_use_id": tool_use_id, "content": body, "is_error": error is not None}
            if error is not None:
                payload["error"] = error
            if transcript.is_truncated(parsed):
                payload["truncated_output_uri"] = transcript.truncated_output_uri(parsed.get("content") or "")
            results.append(payload)
        return results

    # ── models ────────────────────────────────────────────────────────────

    def serialize_model(self, model: str | None) -> dict | None:
        """``{raw, family, version}``; the family is the model without its effort suffix, the version is unknown."""
        if not model:
            return None
        base, _ = transcript.split_model(model)
        return {"raw": model, "family": base, "version": None}

    def selected_model_value(self, mv: ModelVersion) -> str:
        """The value ``agy`` takes."""
        return mv.full_name

    def get_agent_settings_choices(self) -> dict[str, list]:
        return constants.AGENT_SETTINGS_CHOICES

    # ── driving agy (later phases) ────────────────────────────────────────

    def get_attachment_policy(self) -> AttachmentPolicy:
        return ATTACHMENT_POLICY

    def normalize_pending_request(self, pending, *, raw: bool = False) -> dict:
        from twicc.providers.pending_question import out_of_scope_entry

        return out_of_scope_entry(pending, raw=raw)

    def build_question_response(self, pending, *, action: str, answers: dict):
        raise NotImplementedError("Antigravity sessions cannot be answered from TwiCC yet")

    async def rename_session(self, session_id: str, title: str) -> None:
        """``agy`` keeps its own titles; a TwiCC title stays local."""
        return None
