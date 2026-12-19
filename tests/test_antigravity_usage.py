"""``agy usage --json`` mapped onto the quota columns."""

from datetime import UTC, datetime

from tests.antigravity_support import registered  # noqa: F401 - a fixture
from twicc.core.models import UsageSnapshot
from twicc.providers.antigravity.usage import usage_snapshot_fields
from twicc.usage import compute_period_costs


def _answer(*buckets):
    return {"command": {"name": "usage", "data": {"groups": [{"name": "Gemini Models", "buckets": list(buckets)}]}}}


def test_quota_windows_become_used_percentages():
    fields = usage_snapshot_fields(_answer(
        {"id": "gemini-weekly", "window": "weekly", "remaining_fraction": 0.9378, "reset_time": "2026-12-25T04:26:22Z"},
        {"id": "gemini-5h", "window": "5h", "remaining_fraction": 1},
    ))
    assert fields["seven_day_utilization"] == 6.22
    assert fields["seven_day_resets_at"] == datetime(2026, 12, 25, 4, 26, 22, tzinfo=UTC)
    assert (fields["five_hour_utilization"], fields["five_hour_resets_at"]) == (0.0, None)


def test_the_most_used_group_wins():
    fields = usage_snapshot_fields(_answer(
        {"window": "5h", "remaining_fraction": 0.2}, {"window": "5h", "remaining_fraction": 0.9},
    ))
    assert fields["five_hour_utilization"] == 80.0


def test_an_answer_without_quota_stores_nothing():
    assert usage_snapshot_fields({"status": "ERROR"}) is None
    assert usage_snapshot_fields(_answer()) is None


def test_no_cost_figures(registered):  # noqa: F811
    assert compute_period_costs(UsageSnapshot(provider="antigravity")) == {}
