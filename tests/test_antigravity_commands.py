"""Unit tests for Antigravity plugin-skill command syncing."""

from __future__ import annotations

import orjson
import pytest

from twicc.core.enums import Provider
from twicc.core.models import Command
from twicc.providers.antigravity import commands_task


def test_parse_frontmatter_reads_description_and_argument_hint(tmp_path):
    skill_md = tmp_path / "SKILL.md"
    skill_md.write_text(
        "---\n"
        "name: twicc-search\n"
        'description: "Search across sessions"\n'
        "argument-hint: <query>\n"
        "---\n"
        "# twicc-search\n",
        encoding="utf-8",
    )
    assert commands_task._parse_frontmatter(skill_md) == ("Search across sessions", "<query>")
    assert commands_task._parse_frontmatter(tmp_path / "missing.md") == ("", "")


def test_build_desired_commands_skips_disabled_and_extracts_frontmatter(tmp_path):
    skill_dir = tmp_path / "plugins" / "twicc" / "skills" / "twicc-whoami"
    skill_dir.mkdir(parents=True)
    (skill_dir / "SKILL.md").write_text(
        "---\nname: twicc-whoami\ndescription: Print the calling session\n---\n",
        encoding="utf-8",
    )
    payload = orjson.dumps([
        {
            "name": "twicc",
            "enabled": True,
            "path": str(tmp_path / "plugins" / "twicc"),
            "skills": ["twicc-whoami", "twicc-status"],
        },
        {
            "name": "disabled-plugin",
            "enabled": False,
            "path": str(tmp_path / "plugins" / "disabled"),
            "skills": ["should-skip"],
        },
    ])
    desired = commands_task._build_desired_commands(payload)
    assert set(desired.keys()) == {(None, "twicc-whoami"), (None, "twicc-status")}
    assert desired[(None, "twicc-whoami")] == {
        "plugin_name": "twicc",
        "description": "Print the calling session",
        "argument_hint": "",
        "is_builtin": False,
        "is_workflow": False,
    }
    assert desired[(None, "twicc-status")]["description"] == ""


@pytest.mark.django_db(transaction=True)
def test_sync_commands_once_reconciles_command_rows(monkeypatch, tmp_path):
    from tests.db_write_helpers import run_with_direct_writes

    async def run():
        payload = orjson.dumps([
            {"name": "twicc", "enabled": True, "path": str(tmp_path), "skills": ["twicc-whoami"]},
        ])

        async def fake_run(args, *, env, binary):
            assert args == ["list", "--json"]
            return 0, payload, b""

        monkeypatch.setattr("twicc.providers.antigravity.bin.resolve_agy_binary", lambda: tmp_path / "agy")
        monkeypatch.setattr("twicc.providers.antigravity.bin.agy_environment", lambda: {})
        monkeypatch.setattr("twicc.providers.antigravity.plugin_install._run_agy_plugin", fake_run)

        stats = await commands_task.sync_commands_once()
        assert stats == {"created": 1, "updated": 0, "deleted": 0, "unchanged": 0}
        row = await Command.objects.aget(provider=Provider.ANTIGRAVITY.value, activation_char="/", name="twicc-whoami")
        assert row.plugin_name == "twicc"
        assert row.project_id is None

    run_with_direct_writes(run)
