"""Antigravity transcript parsing, pinned by the real fixtures in ``tests/fixtures/antigravity/``."""

from datetime import datetime, timezone
from pathlib import Path

import orjson
import pytest

from twicc.providers.antigravity import transcript as tr

FIXTURES = Path(__file__).parent / "fixtures" / "antigravity"


def load(name: str, full: bool = False) -> list[dict]:
    path = FIXTURES / name / ("transcript_full.jsonl" if full else "transcript.jsonl")
    return [orjson.loads(line) for line in path.read_text(encoding="utf8").splitlines() if line.strip()]


@pytest.fixture(scope="module")
def multi():
    return load("multi_tool_truncated")


@pytest.fixture(scope="module")
def multi_full():
    return load("multi_tool_truncated", full=True)


@pytest.fixture(scope="module")
def background():
    return load("background_task")


class TestFormatAssumptions:
    """The structure the compute relies on, asserted on the real transcripts."""

    @pytest.mark.parametrize("name", ["multi_tool_truncated", "background_task"])
    def test_every_planner_with_n_calls_is_followed_by_n_generic_lines(self, name):
        records = load(name)
        checked = 0
        for position, record in enumerate(records):
            calls = tr.tool_calls(record)
            if not calls:
                continue
            following = records[position + 1 : position + 1 + len(calls)]
            assert [line["type"] for line in following] == [tr.TYPE_GENERIC] * len(calls)
            checked += 1
        assert checked

    @pytest.mark.parametrize("name", ["multi_tool_truncated", "background_task"])
    def test_step_indexes_are_consecutive_and_lines_are_not_rewritten(self, name):
        records = load(name)
        assert [record["step_index"] for record in records] == list(range(len(records)))

    def test_compact_and_full_transcripts_have_the_same_lines(self, multi, multi_full):
        assert [(r["step_index"], r["type"]) for r in multi] == [(r["step_index"], r["type"]) for r in multi_full]


class TestParseLine:
    def test_object(self):
        assert tr.parse_line('{"a": 1}') == {"a": 1}
        assert tr.parse_line(b'{"a": 1}') == {"a": 1}

    @pytest.mark.parametrize("raw", ["", "   \n", "not json", "[1, 2]", "42", b"", b"{"])
    def test_anything_else_is_none(self, raw):
        assert tr.parse_line(raw) is None


class TestTimestamps:
    def test_utc_z_form(self):
        assert tr.parse_timestamp("2026-12-18T06:09:03Z") == datetime(2026, 12, 18, 6, 9, 3, tzinfo=timezone.utc)

    def test_offset_form_is_converted_to_utc_at_the_same_instant(self):
        parsed = tr.parse_timestamp("2026-12-18T08:09:03+02:00")
        assert parsed == datetime(2026, 12, 18, 6, 9, 3, tzinfo=timezone.utc)
        assert parsed.utcoffset().total_seconds() == 0

    def test_naive_is_taken_as_utc(self):
        assert tr.parse_timestamp("2026-12-18T06:09:03").tzinfo is timezone.utc

    @pytest.mark.parametrize("value", [None, "", "yesterday", 5])
    def test_invalid_is_none(self, value):
        assert tr.parse_timestamp(value) is None

    def test_line_timestamp(self, multi):
        assert tr.line_timestamp(multi[0]) == datetime(2026, 12, 18, 6, 9, 3, tzinfo=timezone.utc)


class TestUserInput:
    def test_wrapper_tags_are_split(self, multi):
        parsed = tr.split_user_input(multi[0]["content"])
        assert parsed.request.startswith("In this directory do these")
        assert parsed.request.endswith("Then answer in one sentence.")
        assert "<" not in parsed.request
        assert parsed.metadata == "The current local time is: 2026-12-18T06:09:03Z."
        assert parsed.settings_change.startswith("The user changed setting `Model Selection`")

    def test_a_request_containing_wrapper_tags_is_left_intact(self):
        content = (
            "<USER_REQUEST>\nCheck <USER_REQUEST>x</USER_REQUEST> and <ADDITIONAL_METADATA>y</ADDITIONAL_METADATA>\n</USER_REQUEST>\n"
            "<ADDITIONAL_METADATA>\nreal metadata\n</ADDITIONAL_METADATA>\n"
            "<USER_SETTINGS_CHANGE>\nreal change\n</USER_SETTINGS_CHANGE>"
        )
        parsed = tr.split_user_input(content)
        assert parsed.request == "Check <USER_REQUEST>x</USER_REQUEST> and <ADDITIONAL_METADATA>y</ADDITIONAL_METADATA>"
        assert (parsed.metadata, parsed.settings_change) == ("real metadata", "real change")

    def test_request_alone_and_request_with_only_metadata(self):
        assert tr.split_user_input("<USER_REQUEST>\nhi\n</USER_REQUEST>") == tr.UserInput("hi", None, None)
        only_meta = "<USER_REQUEST>\nhi\n</USER_REQUEST>\n<ADDITIONAL_METADATA>\nm\n</ADDITIONAL_METADATA>"
        assert tr.split_user_input(only_meta) == tr.UserInput("hi", "m", None)

    def test_untagged_content_is_the_request(self):
        assert tr.split_user_input("  hello  ") == tr.UserInput("hello", None, None)

    def test_empty(self):
        assert tr.split_user_input("") == tr.UserInput("", None, None)


class TestToolCalls:
    def test_ids_are_positional_and_filename_safe(self, multi):
        planner = multi[1]
        calls = tr.tool_calls(planner)
        assert [(c.call_id, c.index, c.name) for c in calls] == [("s1c0", 0, "write_file"), ("s1c1", 1, "write_file")]
        assert all(c.call_id.isascii() and ":" not in c.call_id and "/" not in c.call_id for c in calls)

    def test_arguments_are_decoded(self, multi):
        first = tr.tool_calls(multi[1])[0]
        assert first.args == {"Content": "one\n", "Overwrite": True, "Path": "/work/proj1/a.txt"}

    def test_mixed_calls_of_one_step(self, multi):
        calls = tr.tool_calls(multi[4])
        assert [c.name for c in calls] == ["read_file", "read_file", "run_command", "run_command"]
        assert [c.call_id for c in calls] == ["s4c0", "s4c1", "s4c2", "s4c3"]
        assert calls[2].args["CommandLine"] == "seq 1 4000"
        assert calls[3].args["CommandLine"] == "ls /nonexistent-dir"

    def test_lines_without_calls(self, multi):
        assert tr.tool_calls(multi[0]) == []
        assert tr.tool_calls(multi[9]) == []

    def test_malformed_calls_are_skipped(self):
        record = {"step_index": 3, "tool_calls": [{"name": "a", "args": {"x": "1"}}, "junk", {"args": {}}, {"name": 5}]}
        assert tr.tool_calls(record) == [tr.ToolCall("s3c0", 0, "a", {"x": 1})]

    def test_no_step_index_means_no_calls(self):
        assert tr.tool_calls({"tool_calls": [{"name": "a"}]}) == []

    def test_undecodable_argument_is_kept_as_text(self):
        record = {"step_index": 1, "tool_calls": [{"name": "a", "args": {"p": "not json"}}]}
        assert tr.tool_calls(record)[0].args == {"p": "not json"}


class TestToolResults:
    def test_header_is_split_from_the_body(self, multi):
        result = tr.split_result(multi[2]["content"])
        assert result.body == "Created file."
        assert result.created_at == datetime(2026, 12, 18, 6, 9, 7, tzinfo=timezone.utc)
        assert result.completed_at == datetime(2026, 12, 18, 6, 9, 7, tzinfo=timezone.utc)

    def test_a_tool_refused_before_running_is_an_error_without_exit_code(self):
        # Shape seen on a real session: a permission denial, status ERROR, an `error` field, no exit_code.
        record = {
            "step_index": 33, "type": "GENERIC", "source": "MODEL", "status": "ERROR",
            "created_at": "2026-12-17T23:27:04-05:00",
            "content": "Created At: 2026-12-17T23:27:04-05:00\nCompleted At: 2026-12-17T23:27:14-05:00\nEncountered error in step execution: permission check failed.",
            "error": "permission check failed for read_file: Permission denied",
        }
        assert tr.is_error_result(record)
        assert tr.error_text(record) == "permission check failed for read_file: Permission denied"
        assert tr.split_result(record["content"]).completed_at == datetime(2026, 12, 18, 4, 27, 14, tzinfo=timezone.utc)

    def test_error_status_without_text_still_counts(self):
        assert tr.error_text({"status": "ERROR"}) == "Tool error"

    def test_an_interrupted_step_is_not_a_success(self):
        assert tr.error_text({"status": "CANCELED"}) == "Step was canceled"

    def test_error_text_of_a_failed_command_and_of_successes(self, multi):
        assert tr.error_text(multi[8]) == "Command exited with code 2"
        assert tr.error_text(multi[7]) is None
        assert tr.error_text({"exit_code": 0, "status": "DONE"}) is None

    def test_body_without_header(self):
        assert tr.split_result("plain") == tr.ResultText(None, None, "plain")

    def test_error_is_a_non_zero_exit_code(self, multi):
        assert [tr.is_error_result(multi[i]) for i in (2, 5, 7, 8)] == [False, False, False, True]
        assert "Command exited with code 2." in multi[8]["content"]

    def test_truncation_points_to_the_complete_output(self, multi, multi_full):
        compact, full = multi[7], multi_full[7]
        assert tr.is_truncated(compact) and not tr.is_truncated(full)
        uri = tr.truncated_output_uri(compact["content"])
        assert uri.endswith("/steps/7/output.txt")
        # The full transcript keeps a longer preview, and names the same file: neither holds the whole output.
        assert tr.truncated_output_uri(full["content"]) == uri
        assert len(full["content"]) > len(compact["content"])
        assert full["content"].count("\r\n") < 4000  # `seq 1 4000` printed 4000 lines: previews only
        assert compact["content"].rstrip().endswith("4000")

    def test_untruncated_lines(self, multi):
        assert not tr.is_truncated(multi[2])


class TestBackgroundTasks:
    def test_placeholder_names_its_task(self, background):
        placeholder = background[2]
        assert tr.is_running_placeholder(placeholder)
        assert not tr.is_running_placeholder(background[3])
        task_id = tr.background_task_id(placeholder["content"])
        assert task_id.endswith("/task-2")

    def test_system_message_carries_the_completion(self, background):
        message = background[5]
        assert message["type"] == tr.TYPE_SYSTEM_MESSAGE
        done = tr.background_task_result(message["content"])
        assert done.task_id == tr.background_task_id(background[2]["content"])
        assert "SLOWDONE" in done.body and "Command exited with code 0." in done.body
        assert done.log_uri.endswith("/tasks/task-2.log")

    def test_a_task_output_ending_like_a_log_line_is_not_the_log(self):
        content = '<SYSTEM_MESSAGE>\nTask id "t1" finished with result:\nout\nLog: stdout\n</SYSTEM_MESSAGE>'
        done = tr.background_task_result(content)
        assert done.body == "out\nLog: stdout" and done.log_uri is None

    def test_a_task_output_containing_a_closing_tag_is_kept_whole(self):
        content = (
            '<SYSTEM_MESSAGE>\nTask id "t1" finished with result:\nout</SYSTEM_MESSAGE>more\n'
            "Log: file:///tmp/t1.log\n</SYSTEM_MESSAGE>"
        )
        done = tr.background_task_result(content)
        assert done.body == "out</SYSTEM_MESSAGE>more" and done.log_uri == "file:///tmp/t1.log"

    def test_other_system_messages_are_not_task_results(self):
        assert tr.background_task_result("<SYSTEM_MESSAGE>\nsomething else\n</SYSTEM_MESSAGE>") is None
        assert tr.background_task_result("no block") is None


class TestModel:
    @pytest.mark.parametrize(
        ("raw", "expected"),
        [
            ("gemini-4-hydrogen-high", ("gemini-4-hydrogen", "high")),
            ("gemini-4-hydrogen-xhigh", ("gemini-4-hydrogen", "xhigh")),
            ("gemini-4-neon-low", ("gemini-4-neon", "low")),
            ("gemini-4-hydrogen", ("gemini-4-hydrogen", None)),
            ("orchestrator", ("orchestrator", None)),
            ("-high", ("-high", None)),
            ("", (None, None)),
            (None, (None, None)),
        ],
    )
    def test_split(self, raw, expected):
        assert tr.split_model(raw) == expected

    def test_real_lines(self, multi):
        assert tr.split_model(multi[4]["model"]) == ("gemini-4-hydrogen", "high")
