"""Antigravity compute: classification, positional tool pairing, batch and live agreeing.

Fixtures: ``tests/fixtures/antigravity/*/transcript.jsonl`` (sanitized real transcripts).
"""

from __future__ import annotations

import queue
from pathlib import Path

import orjson
import pytest

from twicc.core.enums import ItemDisplayLevel, ItemKind, Provider
from twicc.core.models import Project, Session, SessionItem, ToolResultLink
from twicc.providers.antigravity import transcript
from twicc.providers.antigravity.compute import UNPAIRED, AntigravitySessionCompute, get_compute
from twicc.providers.antigravity.pairing import CallCursor, result_call_id

from tests.antigravity_support import registered  # noqa: F401 - a fixture
from tests.live_sync_helpers import drain_live_sync

FIXTURES = Path(__file__).parent / "fixtures" / "antigravity"


def records(name: str) -> list[dict]:
    return [orjson.loads(line) for line in (FIXTURES / name / "transcript.jsonl").read_text().splitlines() if line.strip()]


@pytest.fixture
def compute() -> AntigravitySessionCompute:
    return AntigravitySessionCompute()


def pairs(name: str) -> dict[int, str | None]:
    """{step_index: call id answered}, from the pure rule fed every line in order."""
    cursor = CallCursor()
    return {line["step_index"]: cursor.feed(line) for line in records(name)}


# ── pairing rule ───────────────────────────────────────────────────────────


class TestPairingRule:
    def test_results_take_their_calls_slots_in_order(self):
        answered = {step: call for step, call in pairs("multi_tool_truncated").items() if call}
        # Planner step 1 made two calls, planner step 4 made four.
        assert answered == {2: "s1c0", 3: "s1c1", 5: "s4c0", 6: "s4c1", 7: "s4c2", 8: "s4c3"}

    def test_a_running_placeholder_takes_its_slot_and_the_system_message_answers_nothing(self):
        answered = pairs("background_task")
        assert answered[2] == "s1c0" and answered[3] == "s1c1"  # step 2 is the RUNNING placeholder
        assert answered[5] is None  # the SYSTEM_MESSAGE carrying the task's real output

    def test_a_result_beyond_the_open_calls_pairs_with_nothing(self):
        planner = {"type": "PLANNER_RESPONSE", "step_index": 1, "tool_calls": [{"name": "a", "args": {}}]}
        generic = {"type": "GENERIC", "step_index": 2}
        cursor = CallCursor()
        cursor.feed(planner)
        assert [cursor.feed(generic), cursor.feed(generic)] == ["s1c0", None]

    def test_a_new_request_closes_the_open_step(self):
        planner = {"type": "PLANNER_RESPONSE", "step_index": 1, "tool_calls": [{"name": "a", "args": {}}]}
        cursor = CallCursor()
        cursor.feed(planner)
        cursor.feed({"type": "USER_INPUT"})
        assert cursor.feed({"type": "GENERIC"}) is None

    def test_rebuilding_from_the_preceding_lines_gives_the_same_ids(self):
        lines = records("multi_tool_truncated")
        expected = pairs("multi_tool_truncated")
        for index, line in enumerate(lines):
            if line["type"] != "GENERIC":
                continue
            boundary = max(i for i in range(index) if lines[i]["type"] in ("PLANNER_RESPONSE", "USER_INPUT"))
            assert result_call_id(lines[boundary:index], line) == expected[line["step_index"]]


# ── classification ─────────────────────────────────────────────────────────


class TestHooks:
    def test_kinds_and_display_levels(self, compute):
        by_step = {line["step_index"]: line for line in records("multi_tool_truncated")}

        def level(parsed):
            return compute.compute_item_display_level(parsed, compute.compute_item_kind(parsed))

        assert compute.compute_item_kind(by_step[0]) == ItemKind.USER_MESSAGE and level(by_step[0]) == ItemDisplayLevel.ALWAYS
        assert compute.compute_item_kind(by_step[1]) == ItemKind.TOOL_USE and level(by_step[1]) == ItemDisplayLevel.COLLAPSIBLE
        assert compute.compute_item_kind(by_step[9]) == ItemKind.ASSISTANT_MESSAGE and level(by_step[9]) == ItemDisplayLevel.ALWAYS
        assert compute.compute_item_kind(by_step[2]) == ItemKind.CONTENT_ITEMS and level(by_step[2]) == ItemDisplayLevel.DEBUG_ONLY

    def test_system_and_degenerate_lines(self, compute):
        system = records("background_task")[5]
        assert compute.compute_item_kind(system) == ItemKind.SYSTEM
        assert compute.compute_item_kind({"type": "SOMETHING_NEW"}) == ItemKind.SYSTEM
        assert compute.compute_item_kind({"type": "PLANNER_RESPONSE", "thinking": "x"}) == ItemKind.REASONING
        assert compute.compute_item_kind({"type": "PLANNER_RESPONSE"}) == ItemKind.SYSTEM
        assert compute.compute_item_kind({"type": "USER_INPUT", "content": "<USER_REQUEST>\n\n</USER_REQUEST>"}) == ItemKind.SYSTEM

    def test_timestamp_and_model_and_usage(self, compute):
        planner = records("multi_tool_truncated")[1]
        assert compute.extract_item_timestamp(planner).isoformat() == "2026-12-18T06:09:03+00:00"
        assert compute.extract_runtime_fields(planner) == {"model": "gemini-4-hydrogen-high", "context_max": 1_048_576}
        assert compute.extract_runtime_fields(records("multi_tool_truncated")[2]) == {}

        class Item:
            context_usage = None
            cost = None

        item = Item()
        compute.compute_item_cost_and_usage(item, planner, set(), None)
        assert item.context_usage == 9964 + 555 and item.cost is None
        item = Item()
        compute.compute_item_cost_and_usage(item, records("multi_tool_truncated")[4], set(), None)
        assert item.context_usage == 2866 + 7696 + 201
        item = Item()
        compute.compute_item_cost_and_usage(item, {"type": "PLANNER_RESPONSE", "input_tokens": "x"}, set(), None)
        assert item.context_usage is None

    def test_tool_entries_are_pure_and_ordered(self, compute):
        planner = records("multi_tool_truncated")[4]
        first = compute.extract_tool_use_entries(planner, session_id="s")
        assert list(first) == ["s4c0", "s4c1", "s4c2", "s4c3"]
        assert compute.extract_tool_use_entries(planner, session_id="s") == first
        assert compute.extract_tool_use_entries(records("multi_tool_truncated")[2], session_id="s") == {}

    def test_paths_come_from_known_path_arguments_only(self, compute):
        planner = {"type": "PLANNER_RESPONSE", "step_index": 1, "tool_calls": [
            {"name": "write_file", "args": {"Path": '"/work/p/a.txt"', "Content": '"/not/a/path/arg"'}},
            {"name": "read_file", "args": {"Path": '"relative.txt"'}},
            {"name": "x", "args": {"Cwd": '"C:\\\\work"'}},
        ]}
        assert compute.extract_paths_from_tool_uses(planner) == ["/work/p/a.txt", "C:\\work"]

    def test_user_text_is_the_request(self, compute):
        text = compute.extract_user_message_text(records("multi_tool_truncated")[0])
        assert text and "<USER_REQUEST>" not in text
        assert compute.extract_user_message_text(records("multi_tool_truncated")[1]) is None


class TestBatchAnalysis:
    def _run(self, compute, name):
        compute.begin_session_compute("s")
        try:
            return [compute.analyze_content(line, session_id="s", tool_use_map={}) for line in records(name)]
        finally:
            compute.end_session_compute("s")

    def test_results_carry_their_call_id_and_errors(self, compute):
        analysis = self._run(compute, "multi_tool_truncated")
        assert [(a.tool_result_id, a.tool_result_error) for a in analysis[2:4]] == [("s1c0", None), ("s1c1", None)]
        assert analysis[8].tool_result_id == "s4c3" and analysis[8].tool_result_error == "Command exited with code 2"
        assert analysis[1].tool_use_entries == {"s1c0": "write_file", "s1c1": "write_file"}
        assert analysis[0].has_visible_content and not analysis[0].has_tool_result

    def test_the_running_placeholder_is_a_result_without_error(self, compute):
        analysis = self._run(compute, "background_task")
        assert analysis[2].has_tool_result and analysis[2].tool_result_id == "s1c0" and analysis[2].tool_result_error is None
        assert not analysis[5].has_tool_result

    def test_cursor_is_released_with_the_session(self, compute):
        self._run(compute, "background_task")
        assert compute._cursors == {}


# ── the real pipelines ─────────────────────────────────────────────────────

pytestmark_db = pytest.mark.usefixtures("registered", "metadata_rows")


def _session(session_id: str) -> Session:
    project = Project.objects.get_or_create(id="agy-project")[0]
    return Session.objects.create(
        id=session_id, project=project, provider=Provider.ANTIGRAVITY, file_path=f"{session_id}/transcript.jsonl",
    )


def _links(session: Session) -> list[tuple[int, int, str, str | None]]:
    return list(
        ToolResultLink.objects.filter(session=session)
        .order_by("tool_result_line_num")
        .values_list("tool_use_line_num", "tool_result_line_num", "tool_use_id", "error")
    )


def run_batch(name: str) -> Session:
    session = _session(f"batch-{name}")
    SessionItem.objects.bulk_create(
        SessionItem(session=session, line_num=index + 1, content=orjson.dumps(record).decode())
        for index, record in enumerate(records(name))
    )
    compute = AntigravitySessionCompute()
    result_q = queue.Queue()
    compute.compute_session_metadata(session.id, result_q, run_id=0)
    while True:
        try:
            msg = orjson.loads(result_q.get_nowait())
        except queue.Empty:
            break
        if msg.get("type") == "session_complete":
            compute.apply_session_complete(msg)
    return session


def run_live(name: str, tmp_path: Path) -> Session:
    session = _session(f"live-{name}")
    path = tmp_path / f"{name}.jsonl"
    path.write_bytes(b"".join(orjson.dumps(record) + b"\n" for record in records(name)))
    drain_live_sync(get_compute(), session, path)
    return session


@pytest.mark.usefixtures("registered", "metadata_rows")
@pytest.mark.parametrize("name", ["multi_tool_truncated", "background_task"])
def test_batch_and_live_write_the_same_links(name, db, tmp_path):
    batch = _links(run_batch(name))
    live = _links(run_live(name, tmp_path))
    assert batch and batch == live


@pytest.mark.usefixtures("registered", "metadata_rows")
def test_a_current_session_links_its_results_live(db, tmp_path):
    """A session at the current compute version finds calls through its facts only (not raw lines)."""
    from django.conf import settings

    batch = _links(run_batch("multi_tool_truncated"))
    session = _session("live-current")
    Session.objects.filter(id=session.id).update(compute_version=settings.ANTIGRAVITY_COMPUTE_VERSION)
    session.refresh_from_db()
    path = tmp_path / "current.jsonl"
    path.write_bytes(b"".join(orjson.dumps(record) + b"\n" for record in records("multi_tool_truncated")))
    drain_live_sync(get_compute(), session, path)
    assert _links(session) == batch


@pytest.mark.usefixtures("registered", "metadata_rows")
def test_links_point_from_each_result_to_its_call(db):
    links = _links(run_batch("multi_tool_truncated"))
    # line numbers are step_index + 1
    assert [(use, result, call) for use, result, call, _ in links] == [
        (2, 3, "s1c0"), (2, 4, "s1c1"), (5, 6, "s4c0"), (5, 7, "s4c1"), (5, 8, "s4c2"), (5, 9, "s4c3"),
    ]
    assert [error for *_, error in links][-1] == "Command exited with code 2"


@pytest.mark.usefixtures("registered", "metadata_rows")
def test_the_background_task_output_pairs_with_no_call(db):
    links = _links(run_batch("background_task"))
    assert [(use, result, call) for use, result, call, _ in links] == [(2, 3, "s1c0"), (2, 4, "s1c1")]


@pytest.mark.usefixtures("registered", "metadata_rows")
def test_session_fields_after_a_batch(db):
    session = run_batch("multi_tool_truncated")
    session.refresh_from_db()
    assert session.model == "gemini-4-hydrogen-high"
    assert session.context_usage == 8488 + 10560 + 456  # the last planner line: what agy counts as used
    assert session.context_max == 1_048_576


def test_an_unresolvable_result_is_unpaired_in_live(compute, db):
    session = _session("orphan")
    SessionItem.objects.create(session=session, line_num=1, content=orjson.dumps({"type": "GENERIC", "step_index": 1}).decode())
    item = SessionItem.objects.get(session=session, line_num=1)
    assert compute.remap_tool_result_id_live({"type": "GENERIC"}, UNPAIRED, session_id=session.id, item=item) == UNPAIRED


@pytest.mark.usefixtures("registered", "metadata_rows")
@pytest.mark.parametrize("name, split", [
    ("multi_tool_truncated", 3),  # between the two results of the first planner step
    ("multi_tool_truncated", 7),  # in the middle of the four results of the second
    ("background_task", 3),       # right after the RUNNING placeholder
    ("background_task", 5),       # before the SYSTEM_MESSAGE
])
def test_live_in_pieces_equals_batch(name, split, db, tmp_path):
    """A process restart can land between two results: the open step is rebuilt from the stored lines."""
    lines = records(name)
    session = _session(f"pieces-{name}-{split}")
    path = tmp_path / "pieces.jsonl"
    for chunk in (lines[:split], lines[split:]):
        with path.open("ab") as out:
            out.write(b"".join(orjson.dumps(record) + b"\n" for record in chunk))
        drain_live_sync(AntigravitySessionCompute(), session, path)
    assert _links(session) == _links(run_batch(name))
