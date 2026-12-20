"""Unit tests for ``twicc artifacts publish`` (and its derived ``artifacts_publish`` MCP tool)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
import typer

from twicc.cli.artifacts_mutation import run_publish
from twicc.mcp.tools import build_mcp_registry, iter_mcp_tools


def test_publish_is_exposed_as_mcp_write_tool():
    assert "artifacts/publish" in build_mcp_registry()
    tool = next(t for t in iter_mcp_tools() if t.name == "artifacts_publish")
    assert tool.annotations.read_only_hint is False
    props = tool.input_schema["properties"]
    assert "session_id" in props
    assert "path" in props
    assert "name" in props


def test_run_publish_copies_file_and_supports_custom_relative_name(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str],
):
    artifacts_root = tmp_path / "artifacts"
    monkeypatch.setattr("twicc.paths.get_session_artifacts_dir", lambda sid: artifacts_root / sid)

    src = tmp_path / "elsewhere" / "primer.md"
    src.parent.mkdir(parents=True)
    src.write_text("# MCP Primer\n", encoding="utf-8")

    # Default filename.
    run_publish(session_id="sess-1", path=str(src))
    payload = json.loads(capsys.readouterr().out)
    assert payload["relative_path"] == "primer.md"
    assert (artifacts_root / "sess-1" / "primer.md").read_text(encoding="utf-8") == "# MCP Primer\n"
    # Original file is left untouched.
    assert src.exists()

    # Custom nested relative name.
    run_publish(session_id="sess-1", path=str(src), name="docs/mcp_primer.md")
    payload = json.loads(capsys.readouterr().out)
    assert payload["relative_path"] == "docs/mcp_primer.md"
    assert (artifacts_root / "sess-1" / "docs" / "mcp_primer.md").read_text(encoding="utf-8") == "# MCP Primer\n"


def test_run_publish_rejects_bad_paths_and_names(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
):
    artifacts_root = tmp_path / "artifacts"
    monkeypatch.setattr("twicc.paths.get_session_artifacts_dir", lambda sid: artifacts_root / sid)

    src = tmp_path / "file.txt"
    src.write_text("ok", encoding="utf-8")

    with pytest.raises(typer.Exit):
        run_publish(session_id="sess-1", path=str(tmp_path / "missing.txt"))
    with pytest.raises(typer.Exit):
        run_publish(session_id="sess-1", path=str(tmp_path))
    with pytest.raises(typer.Exit):
        run_publish(session_id="sess-1", path=str(src), name="../escape.txt")
    with pytest.raises(typer.Exit):
        run_publish(session_id="sess-1", path=str(src), name="/abs.txt")
    with pytest.raises(typer.Exit):
        run_publish(session_id="../bad", path=str(src))
