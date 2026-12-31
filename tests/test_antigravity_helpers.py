"""AntigravityHelpers: what the interface asks of a provider about reading a session."""

from __future__ import annotations

from pathlib import Path

import orjson
import pytest
from django.test import override_settings

from twicc.core.enums import Provider
from twicc.providers.antigravity.helpers import ATTACHMENT_POLICY, AntigravityHelpers
from twicc.providers.helpers import ProviderHelpersRegistry

FIXTURES = Path(__file__).parent / "fixtures" / "antigravity"


def records(name: str) -> list[dict]:
    return [orjson.loads(line) for line in (FIXTURES / name / "transcript.jsonl").read_text().splitlines() if line.strip()]


@pytest.fixture
def helpers() -> AntigravityHelpers:
    return AntigravityHelpers()


class TestRegistration:
    def test_not_registered_unless_the_user_opts_in(self):
        with override_settings(ANTIGRAVITY_ENABLED=False):
            assert Provider.ANTIGRAVITY not in dict(ProviderHelpersRegistry().items())

    def test_registered_when_enabled(self):
        with override_settings(ANTIGRAVITY_ENABLED=True):
            registry = ProviderHelpersRegistry()
        assert isinstance(registry.get(Provider.ANTIGRAVITY), AntigravityHelpers)
        assert [p for p, _ in registry.items()] == [Provider.CLAUDE_CODE, Provider.CODEX, Provider.ANTIGRAVITY]

    def test_identity(self, helpers):
        assert helpers.provider == Provider.ANTIGRAVITY and helpers.LABEL == "Antigravity"

    def test_compute_version_is_the_setting(self, helpers):
        # A property, like the other providers': the compute reads it without calling it.
        from django.conf import settings

        assert helpers.current_compute_version == settings.ANTIGRAVITY_COMPUTE_VERSION


class TestText:
    def test_user_request_is_unwrapped(self, helpers):
        first = records("multi_tool_truncated")[0]
        text = helpers.extract_indexable_text_from_parsed(first)
        assert text and "<USER_REQUEST>" not in text and "<ADDITIONAL_METADATA>" not in text
        assert helpers.extract_timeline_text_from_parsed(first) == text

    def test_assistant_reply_is_indexed_and_the_rest_is_not(self, helpers):
        lines = records("multi_tool_truncated")
        by_step = {line["step_index"]: line for line in lines}
        assert helpers.extract_indexable_text_from_parsed(by_step[9]).startswith("I created and read")
        assert helpers.extract_indexable_text_from_parsed(by_step[1]) == ""  # tool-calling planner line
        assert helpers.extract_indexable_text_from_parsed(by_step[2]) == ""  # tool result
        assert helpers.extract_indexable_text_from_parsed({"type": "PLANNER_RESPONSE", "content": 3}) == ""


class TestFinalMessage:
    def test_only_a_text_planner_line_without_calls_closes_the_turn(self, helpers):
        by_step = {line["step_index"]: line for line in records("multi_tool_truncated")}
        assert helpers.is_final_assistant_message(by_step[9]) is True
        assert helpers.is_final_assistant_message(by_step[1]) is False
        assert helpers.is_final_assistant_message(by_step[0]) is None
        assert helpers.is_final_assistant_message(by_step[2]) is None
        assert helpers.is_final_assistant_message({"type": "PLANNER_RESPONSE"}) is None


class TestModel:
    def test_effort_suffix_is_not_part_of_the_family(self, helpers):
        assert helpers.serialize_model("gemini-4-hydrogen-high") == {
            "raw": "gemini-4-hydrogen-high", "family": "gemini-4-hydrogen", "version": None,
        }

    def test_unknown_and_empty(self, helpers):
        assert helpers.serialize_model("something") == {"raw": "something", "family": "something", "version": None}
        assert helpers.serialize_model(None) is None and helpers.serialize_model("") is None


class TestReadOnlyDefaults:
    def test_nothing_is_a_command_and_only_images_are_attached_natively(self, helpers):
        assert helpers.is_command_message("/clear") is False
        assert helpers.get_attachment_policy() is ATTACHMENT_POLICY
        assert ATTACHMENT_POLICY.native_kinds == frozenset({"image"})

    def test_answering_a_question_is_refused(self, helpers):
        with pytest.raises(NotImplementedError):
            helpers.build_question_response(object(), action="submit", answers={})

    @pytest.mark.asyncio
    async def test_rename_is_a_local_only_no_op(self, helpers):
        assert await helpers.rename_session("s", "title") is None


class TestToolResults:
    def _items(self, lines):
        class Item:
            def __init__(self, line):
                self.line = line
        return [Item(line) for line in lines]

    def test_payloads_from_the_linked_lines(self, helpers, monkeypatch):
        by_step = {line["step_index"]: line for line in records("multi_tool_truncated")}
        monkeypatch.setattr("twicc.providers.antigravity.helpers.load_current", lambda items: None)
        monkeypatch.setattr("twicc.providers.antigravity.helpers.effective_current", lambda item: orjson.dumps(item.line))
        ok, failed, truncated = by_step[2], by_step[8], by_step[7]
        results = helpers.get_tool_results(self._items([ok, failed, truncated]), "s1c0")
        assert [r["tool_use_id"] for r in results] == ["s1c0"] * 3
        assert [r["is_error"] for r in results] == [False, True, False]
        assert results[1]["error"] == "Command exited with code 2"
        assert results[2]["truncated_output_uri"].startswith("file://")
        assert "Created At" not in results[0]["content"]

    def test_a_non_result_line_is_skipped(self, helpers, monkeypatch):
        monkeypatch.setattr("twicc.providers.antigravity.helpers.load_current", lambda items: None)
        monkeypatch.setattr("twicc.providers.antigravity.helpers.effective_current", lambda item: orjson.dumps(item.line))
        planner = records("multi_tool_truncated")[1]
        assert helpers.get_tool_results(self._items([planner]), "s1c0") == []
