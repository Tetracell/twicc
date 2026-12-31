"""Pure parsing of Antigravity (``agy``) transcript lines.

Django-free on purpose: no model, no registry, no I/O. Every function takes a
line already decoded to a ``dict`` (or the raw text of one field) and returns
plain values, so the compute, helpers and watcher share one definition of the
format and tests need no database.

Format (``<antigravity home>/brain/<id>/.system_generated/logs/transcript.jsonl``),
verified on ``agy`` 1.6.0 and pinned by ``tests/fixtures/antigravity/``:

- one JSON object per line, written once and not rewritten in place;
- ``status`` is also ``CANCELED`` on the result of an interrupted step;
- ``type`` is ``USER_INPUT``, ``PLANNER_RESPONSE``, ``GENERIC`` (a tool result)
  or ``SYSTEM_MESSAGE``; ``status`` is ``DONE``, ``RUNNING`` or ``ERROR`` (a tool
  that failed before or without running a command, e.g. a permission denial:
  an ``error`` field, no ``exit_code``);
- a ``PLANNER_RESPONSE`` with N ``tool_calls`` is followed by N ``GENERIC``
  lines, in call order, with no tool or call id: pairing is positional;
- a command that outlives its wait window yields a ``RUNNING`` placeholder
  result; its real result arrives later as a ``SYSTEM_MESSAGE``;
- a long result is cut in the compact file (``truncated_fields``) to a short
  preview; ``transcript_full.jsonl`` keeps a longer preview (still with gaps);
  the complete output exists only in the file named by the result's own text
  (``.../steps/<step_index>/output.txt``).

Design: docs/plans/2026-12-17-antigravity-mvp-design.md.
"""

from __future__ import annotations

import re
from datetime import datetime, timezone
from typing import Any, NamedTuple

import orjson

TYPE_USER_INPUT = "USER_INPUT"
TYPE_PLANNER_RESPONSE = "PLANNER_RESPONSE"
TYPE_GENERIC = "GENERIC"
TYPE_SYSTEM_MESSAGE = "SYSTEM_MESSAGE"

STATUS_DONE = "DONE"
STATUS_RUNNING = "RUNNING"
STATUS_ERROR = "ERROR"
STATUS_CANCELED = "CANCELED"

# ``agy`` suffixes the model id with the thinking level (``gemini-4-hydrogen-high``).
EFFORT_SUFFIXES = ("none", "low", "medium", "high", "xhigh", "max")

_REQUEST_TAG = "USER_REQUEST"
_METADATA_TAG = "ADDITIONAL_METADATA"
_SETTINGS_TAG = "USER_SETTINGS_CHANGE"
_RESULT_HEADER = re.compile(r"\A(?:Created At: (?P<created>\S+)\n)?(?:Completed At: (?P<completed>\S+)\n)?")
_OUTPUT_FILE = re.compile(r"full output in a file at (?P<uri>file://\S+?)\.(?:\s|$)")
_BACKGROUND_TASK = re.compile(r"running as a background task with task id: (?P<id>\S+)", re.IGNORECASE)
_SYSTEM_SENDER = re.compile(r"\bsender=(?P<sender>\S+)")
# The log trailer is a ``file://`` URI: a task whose own output ends with a line "Log: x" is not mistaken for it.
_SYSTEM_TASK_RESULT = re.compile(
    r'Task id "(?P<id>[^"]+)" finished with result:\n(?P<body>.*?)(?:\nLog: (?P<log>file://\S+))?\s*\Z',
    re.DOTALL,
)
# Greedy on purpose: the one block spans first opening to last closing tag, so a task output
# that contains a closing tag itself is kept whole.
_SYSTEM_BLOCK = re.compile(r"<SYSTEM_MESSAGE>\n?(.*)\n?</SYSTEM_MESSAGE>", re.DOTALL)


class ToolCall(NamedTuple):
    """One entry of a planner line's ``tool_calls``, with its synthesized id."""

    call_id: str
    index: int
    name: str
    args: dict[str, Any]


class UserInput(NamedTuple):
    """A ``USER_INPUT`` content split into its wrapper tags."""

    request: str
    metadata: str | None
    settings_change: str | None


class ResultText(NamedTuple):
    """A ``GENERIC`` content split into its timing header and its body."""

    created_at: datetime | None
    completed_at: datetime | None
    body: str


class BackgroundTaskResult(NamedTuple):
    """The completion of a background task, carried by a ``SYSTEM_MESSAGE``."""

    task_id: str
    body: str
    log_uri: str | None


def parse_line(raw: str | bytes) -> dict | None:
    """One transcript line as a ``dict``; ``None`` for a blank, invalid or non-object line."""
    if not raw or not raw.strip():
        return None
    try:
        value = orjson.loads(raw)
    except orjson.JSONDecodeError:
        return None
    return value if isinstance(value, dict) else None


def parse_timestamp(value: object) -> datetime | None:
    """A UTC-aware ``datetime`` from the ``2026-12-18T06:09:03Z`` form, or an ISO form with an offset
    (converted to UTC, same instant); a naive value is taken as UTC; anything else is ``None``."""
    if not isinstance(value, str) or not value:
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed.astimezone(timezone.utc) if parsed.tzinfo is not None else parsed.replace(tzinfo=timezone.utc)


def line_timestamp(record: dict) -> datetime | None:
    return parse_timestamp(record.get("created_at"))


def is_truncated(record: dict) -> bool:
    """Whether the compact line lost part of a field (``transcript_full.jsonl`` has a longer preview)."""
    return bool(record.get("truncated_fields"))


def truncated_output_uri(content: str) -> str | None:
    """The ``file://`` URI of the complete output, named by a truncated result's text.

    Both the compact and the full transcript line name it: neither holds the whole output.
    """
    match = _OUTPUT_FILE.search(content or "")
    return match.group("uri") if match else None


# ── user input ─────────────────────────────────────────────────────────────


def _take_trailing_block(text: str, tag: str) -> tuple[str, str | None]:
    """Remove a ``<tag>...</tag>`` block that ends ``text``; return the rest and the block's inner text."""
    closing = f"</{tag}>"
    if not text.endswith(closing):
        return text, None
    start = text.rfind(f"<{tag}>")
    if start == -1:
        return text, None
    inner = text[start + len(tag) + 2 : -len(closing)]
    return text[:start].rstrip(), inner.strip("\n")


def request_start(content: str) -> int:
    """Where the user's own text starts in a ``USER_INPUT`` content (after ``<USER_REQUEST>`` and its newlines)."""
    opening = f"<{_REQUEST_TAG}>"
    if not content.startswith(opening):
        return 0
    index = len(opening)
    while index < len(content) and content[index] == "\n":
        index += 1
    return index


def split_user_input(content: str) -> UserInput:
    """Split a ``USER_INPUT`` into the request and the metadata ``agy`` wraps around it.

    ``agy`` writes ``<USER_REQUEST>`` first and appends ``<ADDITIONAL_METADATA>`` and
    ``<USER_SETTINGS_CHANGE>`` after it, so the blocks are taken from the END: a request
    that itself contains one of these tags is left intact. A content without the
    ``<USER_REQUEST>`` wrapper (a hand-written or future form) is returned whole as the request.
    """
    rest = (content or "").rstrip()
    rest, settings_change = _take_trailing_block(rest, _SETTINGS_TAG)
    rest, metadata = _take_trailing_block(rest, _METADATA_TAG)
    rest, request = _take_trailing_block(rest, _REQUEST_TAG) if not rest.startswith(f"<{_REQUEST_TAG}>") else (rest, None)
    if rest.startswith(f"<{_REQUEST_TAG}>") and rest.endswith(f"</{_REQUEST_TAG}>"):
        request = rest[len(_REQUEST_TAG) + 2 : -(len(_REQUEST_TAG) + 3)].strip("\n")
    elif request is None:
        request = rest.strip()
    return UserInput(request=request, metadata=metadata, settings_change=settings_change)


# ── planner responses and tool calls ───────────────────────────────────────


def call_id(step_index: int, index: int) -> str:
    """Deterministic id of the ``index``-th call of the planner line at ``step_index``.

    ASCII and free of path separators or colons: tool-use ids end up in file names.
    """
    return f"s{step_index}c{index}"


def _decode_arg(value: object) -> object:
    """``agy`` stores each argument as a JSON-encoded string (``'"seq 1 4000"'``, ``'true'``)."""
    if isinstance(value, str):
        try:
            return orjson.loads(value)
        except orjson.JSONDecodeError:
            return value
    return value


def tool_calls(record: dict) -> list[ToolCall]:
    """The calls of a planner line, in order, with decoded arguments and synthesized ids."""
    raw_calls = record.get("tool_calls")
    if not isinstance(raw_calls, list):
        return []
    step_index = record.get("step_index")
    if not isinstance(step_index, int):
        return []
    calls = []
    for index, raw in enumerate(raw_calls):
        if not isinstance(raw, dict) or not isinstance(raw.get("name"), str):
            continue
        args = raw.get("args")
        decoded = {key: _decode_arg(value) for key, value in args.items()} if isinstance(args, dict) else {}
        calls.append(ToolCall(call_id(step_index, index), index, raw["name"], decoded))
    return calls


# ── tool results ───────────────────────────────────────────────────────────


def split_result(content: str) -> ResultText:
    """Split a ``GENERIC`` content into its ``Created At`` / ``Completed At`` header and the body."""
    content = content or ""
    header = _RESULT_HEADER.match(content)
    return ResultText(
        created_at=parse_timestamp(header.group("created")) if header else None,
        completed_at=parse_timestamp(header.group("completed")) if header else None,
        body=content[header.end():] if header else content,
    )


def is_running_placeholder(record: dict) -> bool:
    """Whether a result line only says the command moved to a background task."""
    return record.get("status") == STATUS_RUNNING


def background_task_id(content: str) -> str | None:
    """The task id named by a ``RUNNING`` placeholder result."""
    match = _BACKGROUND_TASK.search(content or "")
    return match.group("id") if match else None


def error_text(record: dict) -> str | None:
    """Why a result failed: the line's ``error``, or a non-zero exit code; ``None`` for a success.

    Two failure shapes exist: a command that ran and exited non-zero (``exit_code``),
    and a tool refused or broken before running (``status`` ``ERROR`` with an ``error``
    text, no ``exit_code``). A step the user interrupted (``CANCELED``) did not succeed either.
    """
    error = record.get("error")
    if isinstance(error, str) and error:
        return error
    if record.get("status") == STATUS_ERROR:
        return "Tool error"
    if record.get("status") == STATUS_CANCELED:
        return "Step was canceled"
    exit_code = record.get("exit_code")
    if isinstance(exit_code, int) and exit_code != 0:
        return f"Command exited with code {exit_code}"
    return None


def is_error_result(record: dict) -> bool:
    """Whether a result line is a failure (see :func:`error_text`)."""
    return error_text(record) is not None


# ── system messages ────────────────────────────────────────────────────────


def background_task_result(content: str) -> BackgroundTaskResult | None:
    """The completion carried by a ``SYSTEM_MESSAGE``, or ``None`` for any other system message."""
    block = _SYSTEM_BLOCK.search(content or "")
    if block is None:
        return None
    result = _SYSTEM_TASK_RESULT.search(block.group(1))
    if result is None:
        return None
    return BackgroundTaskResult(result.group("id"), result.group("body").strip(), result.group("log"))


# ── models ─────────────────────────────────────────────────────────────────


def split_model(model: str | None) -> tuple[str | None, str | None]:
    """``gemini-4-hydrogen-high`` -> ``("gemini-4-hydrogen", "high")``.

    A string without a known effort suffix is returned whole with no effort.
    """
    if not model:
        return None, None
    base, _, suffix = model.rpartition("-")
    if base and suffix in EFFORT_SUFFIXES:
        return base, suffix
    return model, None
