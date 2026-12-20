"""Antigravity session compute: item kinds, tool pairing, runtime fields.

Reads ``transcript.jsonl`` lines (see :mod:`twicc.providers.antigravity.transcript`). Tool results
pair with their calls by position (:mod:`twicc.providers.antigravity.pairing`): the batch compute
feeds a per-session cursor every line in order, and the live compute rebuilds it from the stored
lines since the open planner line (one short backward read per result line), so no state survives
between live slices.

Any change to a classification here MUST bump ``ANTIGRAVITY_COMPUTE_VERSION``.
"""

from __future__ import annotations

import time
from datetime import datetime
from typing import TYPE_CHECKING, ClassVar

import orjson

from twicc.context_injection import ATTACHMENTS_BLOCK_MARKER, ATTACHMENTS_KEY, extract_attachments_block
from twicc.core.content_storage.readers import effective_current, load_current
from twicc.core.services.attachments.types import UserTextSlot
from twicc.core.enums import ItemKind, Provider
from twicc.providers.antigravity.constants import CONTEXT_WINDOW
from twicc.providers.antigravity import transcript
from twicc.providers.antigravity.attachments import split_request_attachments
from twicc.providers.antigravity.pairing import CallCursor, is_boundary, result_call_id
from twicc.providers.antigravity.summaries import read_summary
from twicc.providers.compute_base import (
    _EMPTY_ANALYSIS,
    BaseSessionCompute,
    ContentAnalysis,
    CwdState,
    ToolResultInfo,
    ToolUseEntry,
)

if TYPE_CHECKING:
    from twicc.core.models import SessionItem
    from twicc.providers.history_facts import HistoryFact, HistoryFactContext

# Result id returned when a result pairs with no call: matches nothing, so no link is written.
UNPAIRED = "agy-unpaired"
# Stored lines read per step when rebuilding the open planner step in live mode.
_WALK_CHUNK = 16
# Arguments of ``agy`` tools that hold an absolute path (git root resolution).
# A conversation with no summaries row yet is not asked again for this long (seconds).
_CWD_MISS_SECONDS = 30.0
_PATH_ARGS = ("Path", "AbsolutePath", "TargetFile", "DirectoryPath", "SearchPath", "Cwd", "File")


class AntigravitySessionCompute(BaseSessionCompute):
    provider: ClassVar[Provider] = Provider.ANTIGRAVITY

    def __init__(self) -> None:
        super().__init__()
        # {session_id: CallCursor}, batch only: lives between begin/end_session_compute.
        self._cursors: dict[str, CallCursor] = {}
        # {session_id: monotonic time of the last lookup that found no workspace}.
        self._cwd_misses: dict[str, float] = {}

    # ── per-session lifecycle ─────────────────────────────────────────────

    def begin_session_compute(self, session_id: str) -> None:
        self._cursors[session_id] = CallCursor()

    def end_session_compute(self, session_id: str) -> None:
        self._cursors.pop(session_id, None)
        self._cwd_misses.pop(session_id, None)

    def fold_cwd(self, state: CwdState, parsed_json: dict, runtime: dict, session_id: str) -> CwdState:
        """The transcript never states a working directory: read the conversation's workspace once.

        Only until it is known (``state.first``), and a miss is not retried for 30 seconds, so the
        summaries database is read once per session, never per line.
        """
        if state.first:
            return state
        missed_at = self._cwd_misses.get(session_id)
        if missed_at is not None and time.monotonic() - missed_at < _CWD_MISS_SECONDS:
            return state
        summary = read_summary(session_id)
        if summary is None or summary.cwd is None:
            self._cwd_misses[session_id] = time.monotonic()
            return state
        self._cwd_misses.pop(session_id, None)
        return CwdState(summary.cwd, summary.cwd, state.stated)

    # ── classification ────────────────────────────────────────────────────

    def compute_item_kind(self, parsed_json: dict) -> ItemKind | None:
        kind = parsed_json.get("type")
        if kind == transcript.TYPE_USER_INPUT:
            content = parsed_json.get("content")
            has_request = isinstance(content, str) and bool(transcript.split_user_input(content).request)
            return ItemKind.USER_MESSAGE if has_request or _has_attachments(parsed_json) else ItemKind.SYSTEM
        if kind == transcript.TYPE_PLANNER_RESPONSE:
            if parsed_json.get("content"):
                return ItemKind.ASSISTANT_MESSAGE
            if transcript.tool_calls(parsed_json):
                return ItemKind.TOOL_USE
            return ItemKind.REASONING if parsed_json.get("thinking") else ItemKind.SYSTEM
        if kind == transcript.TYPE_GENERIC:
            return ItemKind.CONTENT_ITEMS
        return ItemKind.SYSTEM

    def is_tool_result_item(self, parsed_json: dict) -> bool:
        return parsed_json.get("type") == transcript.TYPE_GENERIC

    def extract_item_timestamp(self, parsed_json: dict) -> datetime | None:
        return transcript.line_timestamp(parsed_json)

    def extract_runtime_fields(self, parsed_json: dict) -> dict:
        """The model and context window of a planner line. The working directory comes from the summaries database."""
        model = parsed_json.get("model")
        if parsed_json.get("type") == transcript.TYPE_PLANNER_RESPONSE and isinstance(model, str) and model:
            return {"model": model, "context_max": CONTEXT_WINDOW}
        return {}

    def compute_item_cost_and_usage(
        self, item: SessionItem, parsed_json: dict, seen_message_ids: set[str], current_model: str | None,
    ) -> None:
        """Context usage is what ``agy`` reports as used: prompt and output of a planner line. No price, so no cost."""
        if parsed_json.get("type") != transcript.TYPE_PLANNER_RESPONSE:
            return
        total = sum(_tokens(parsed_json.get(key)) for key in ("input_tokens", "cache_read_tokens", "output_tokens"))
        if total > 0:
            item.context_usage = total

    # ── tool calls and results ────────────────────────────────────────────

    def extract_tool_use_entries(self, parsed_json: dict, *, session_id: str) -> dict[str, str]:
        """Pure: also called on stored planner lines as a lookup, in any order."""
        if parsed_json.get("type") != transcript.TYPE_PLANNER_RESPONSE:
            return {}
        return {call.call_id: call.name for call in transcript.tool_calls(parsed_json)}

    def extract_history_facts(
        self, parsed: dict, *, line_num: int, history: HistoryFactContext,
    ) -> list[HistoryFact]:
        """One ``TOOL_CALL`` fact per call of a planner line, keyed by the pairing's call id.

        A current session's live linking finds a result's call through these facts only: without
        them no result is ever linked, and every result card waits forever.
        """
        from twicc.providers.history_facts import HistoryFact, HistoryFactKind

        if parsed.get("type") != transcript.TYPE_PLANNER_RESPONSE:
            return []
        return [
            HistoryFact(line_num, HistoryFactKind.TOOL_CALL, call.call_id, {"source_line": line_num, "tool_name": call.name})
            for call in transcript.tool_calls(parsed)
        ]

    def extract_tool_result_info(
        self, parsed_json: dict, *, session_id: str, tool_use_map: dict[str, ToolUseEntry] | None = None,
    ) -> ToolResultInfo | None:
        """Live: a result line, whose call id :meth:`remap_tool_result_id_live` resolves (the line alone cannot say)."""
        if parsed_json.get("type") != transcript.TYPE_GENERIC:
            return None
        return ToolResultInfo(UNPAIRED, *self._result_error(parsed_json))

    def remap_tool_result_id_live(
        self, parsed_json: dict, naive_tool_use_id: str, *, session_id: str, item: SessionItem,
    ) -> str:
        return result_call_id(self._lines_since_boundary(session_id, item.line_num), parsed_json) or UNPAIRED

    def _lines_since_boundary(self, session_id: str, line_num: int) -> list[dict]:
        """The stored lines before ``line_num``, from the last planner/request line on, oldest first."""
        from twicc.core.models import SessionItem

        lines: list[dict] = []
        before = line_num
        while True:
            chunk = list(
                SessionItem.objects.filter(session_id=session_id, line_num__lt=before).order_by("-line_num")[:_WALK_CHUNK]
            )
            if not chunk:
                break
            load_current(chunk)
            for stored in chunk:
                try:
                    parsed = orjson.loads(effective_current(stored))
                except orjson.JSONDecodeError:
                    continue
                if not isinstance(parsed, dict):
                    continue
                lines.append(parsed)
                if is_boundary(parsed):
                    lines.reverse()
                    return lines
            if len(chunk) < _WALK_CHUNK:
                break
            before = chunk[-1].line_num
        lines.reverse()
        return lines

    @staticmethod
    def _result_error(parsed_json: dict) -> tuple[bool, str | None]:
        message = transcript.error_text(parsed_json)
        return message is not None, message

    def compute_link_extra(
        self, parsed_json: dict, tool_name: str, *, session_id: str | None = None, tool_use_id: str | None = None,
    ) -> str | None:
        return None

    # ── content analysis (batch) ──────────────────────────────────────────

    def analyze_content(
        self, parsed_json: dict, *, session_id: str, tool_use_map: dict[str, ToolUseEntry],
    ) -> ContentAnalysis:
        cursor = self._cursors.get(session_id)
        if cursor is None:  # a batch outside begin/end_session_compute: still correct, from this line on
            cursor = self._cursors[session_id] = CallCursor()
        answered = cursor.feed(parsed_json)
        kind = parsed_json.get("type")
        if kind == transcript.TYPE_GENERIC:
            _, error = self._result_error(parsed_json)
            return _EMPTY_ANALYSIS._replace(has_tool_result=True, tool_result_id=answered, tool_result_error=error)
        if kind == transcript.TYPE_USER_INPUT:
            text = self.extract_user_message_text(parsed_json)
            return _EMPTY_ANALYSIS._replace(
                has_visible_content=bool(text) or _has_attachments(parsed_json), text_content=text,
            )
        if kind == transcript.TYPE_PLANNER_RESPONSE:
            content = parsed_json.get("content")
            text = content if isinstance(content, str) and content else None
            return _EMPTY_ANALYSIS._replace(
                has_visible_content=text is not None,
                text_content=text,
                tool_use_entries=self.extract_tool_use_entries(parsed_json, session_id=session_id),
                file_paths=self.extract_paths_from_tool_uses(parsed_json),
            )
        return _EMPTY_ANALYSIS

    def extract_paths_from_tool_uses(self, parsed_json: dict) -> list[str]:
        paths: list[str] = []
        for call in transcript.tool_calls(parsed_json):
            for key in _PATH_ARGS:
                value = call.args.get(key)
                if isinstance(value, str) and value.startswith(("/", "~")) or _is_drive_path(value):
                    paths.append(value)
        return paths

    def _extract_attachments(self, parsed_json: dict, *, session_id: str, in_memory_items=None) -> bool:
        """Move the ``<twicc:attachments>`` block that opens a user request into ``twicc_attachments``.

        ``agy`` stores the prompt as one string, so the block is located at the head of the request
        and checked by the shared validation as a one-entry text array. Files only: a block naming
        an inline entry fails that check and stays text.
        """
        if ATTACHMENTS_KEY in parsed_json or parsed_json.get("type") != transcript.TYPE_USER_INPUT:
            return False
        content = parsed_json.get("content")
        if not isinstance(content, str) or ATTACHMENTS_BLOCK_MARKER not in content:
            return False
        found = split_request_attachments(content, transcript.request_start(content))
        if found is None:
            return False
        holder = {"content": [{"type": "text", "text": found.block}]}
        self._prepare_attachment_owners(session_id=session_id, in_memory_items=in_memory_items)
        result = extract_attachments_block(
            (UserTextSlot(holder, "content", "claude"),),
            self.attachment_owners(parsed_json, session_id=session_id),
            session_id=session_id,
        )
        if result is None:
            return False
        parsed_json["content"] = content[:found.start] + content[found.end:]
        parsed_json[ATTACHMENTS_KEY] = result
        return True

    # ── what agy does not have ────────────────────────────────────────────

    def _transform_inline_provider(self, parsed_json, *, session_id, line_num, in_memory_items=None) -> str | None:
        return None

    def extract_agent_info_from_tool_result(self, parsed_json: dict) -> tuple[str, str, bool] | None:
        return None

    def extract_task_tool_uses(self, parsed_json: dict) -> list[tuple[str, bool]]:
        return []

    def extract_task_tool_use_prompts(self, parsed_json: dict) -> list[tuple[str, str, bool]]:
        return []

    def detect_prefix_suffix(self, parsed_json: dict, kind: ItemKind | None) -> tuple[bool, bool]:
        return False, False

    def is_session_start_marker(self, parsed_json: dict) -> bool:
        return False

    def extract_custom_title(self, parsed_json: dict) -> tuple[str, str] | None:
        return None

    def extract_user_message_text(self, parsed_json: dict) -> str | None:
        content = parsed_json.get("content")
        if parsed_json.get("type") != transcript.TYPE_USER_INPUT or not isinstance(content, str):
            return None
        return transcript.split_user_input(content).request or None


def _has_attachments(parsed_json: dict) -> bool:
    attachments = parsed_json.get(ATTACHMENTS_KEY)
    return isinstance(attachments, dict) and bool(attachments.get("entries"))


def _tokens(value: object) -> int:
    """A token count: the transcript writes them as strings."""
    try:
        return max(int(value), 0)
    except (TypeError, ValueError):
        return 0


def _is_drive_path(value: object) -> bool:
    return isinstance(value, str) and len(value) >= 3 and value[0].isalpha() and value[1] == ":" and value[2] in "/\\"


_compute_instance: AntigravitySessionCompute | None = None


def get_compute() -> AntigravitySessionCompute:
    """Return the process-local :class:`AntigravitySessionCompute` singleton."""
    global _compute_instance
    if _compute_instance is None:
        _compute_instance = AntigravitySessionCompute()
    return _compute_instance
