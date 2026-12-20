"""Unit tests for mirroring Antigravity conversation artifacts into TwiCC's artifacts dir."""

from __future__ import annotations

import os
from pathlib import Path

from twicc.providers.antigravity.artifacts import sync_conversation_artifacts


def _write(path: Path, content: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")
    return path


def test_sync_copies_user_facing_artifacts_and_skips_internals(tmp_path: Path):
    brain_dir = tmp_path / "brain"
    conv_id = "conv-123"
    conv_dir = brain_dir / conv_id
    target_dir = tmp_path / "artifacts" / conv_id

    # User-facing artifacts (top-level and nested).
    _write(conv_dir / "report.md", "# Report\n")
    _write(conv_dir / "diagrams" / "arch.svg", "<svg/>")

    # Internal / metadata / temp files that must be skipped.
    _write(conv_dir / ".system_generated" / "logs" / "transcript.jsonl", "{}\n")
    _write(conv_dir / ".user_uploaded" / "input.png", "png")
    _write(conv_dir / ".hidden.md", "secret")
    _write(conv_dir / "scratch" / "temp.py", "print(1)")
    _write(conv_dir / "report.md.metadata.json", '{"summary":"x"}')

    # Symlinks pointing outside the brain folder must be ignored.
    outside = _write(tmp_path / "outside.txt", "nope")
    (conv_dir / "linked.txt").symlink_to(outside)

    copied = sync_conversation_artifacts(conv_id, brain_dir=brain_dir, artifacts_dir=target_dir)
    assert copied == ["report.md", "diagrams/arch.svg"]
    assert (target_dir / "report.md").read_text(encoding="utf-8") == "# Report\n"
    assert (target_dir / "diagrams" / "arch.svg").read_text(encoding="utf-8") == "<svg/>"
    assert not (target_dir / ".system_generated").exists()
    assert not (target_dir / ".user_uploaded").exists()
    assert not (target_dir / ".hidden.md").exists()
    assert not (target_dir / "scratch").exists()
    assert not (target_dir / "report.md.metadata.json").exists()
    assert not (target_dir / "linked.txt").exists()


def test_sync_is_idempotent_and_preserves_twicc_files(tmp_path: Path):
    brain_dir = tmp_path / "brain"
    conv_id = "conv-456"
    src = _write(brain_dir / conv_id / "notes.md", "v1")
    target_dir = tmp_path / "artifacts" / conv_id
    attachment = _write(target_dir / "attachments" / "spec.pdf", "pdf")

    assert sync_conversation_artifacts(conv_id, brain_dir=brain_dir, artifacts_dir=target_dir) == ["notes.md"]
    # Second sync with no changes does not re-copy.
    assert sync_conversation_artifacts(conv_id, brain_dir=brain_dir, artifacts_dir=target_dir) == []
    # TwiCC's own attachments stay intact.
    assert attachment.read_text(encoding="utf-8") == "pdf"

    # Updating the source triggers a re-copy.
    src.write_text("v2 - updated", encoding="utf-8")
    stat = src.stat()
    os.utime(src, ns=(stat.st_atime_ns, stat.st_mtime_ns + 1_000_000))
    assert sync_conversation_artifacts(conv_id, brain_dir=brain_dir, artifacts_dir=target_dir) == ["notes.md"]
    assert (target_dir / "notes.md").read_text(encoding="utf-8") == "v2 - updated"


def test_sync_handles_missing_and_invalid_conversation_ids(tmp_path: Path):
    brain_dir = tmp_path / "brain"
    target_dir = tmp_path / "artifacts" / "missing"

    assert sync_conversation_artifacts("missing", brain_dir=brain_dir, artifacts_dir=target_dir) == []
    assert sync_conversation_artifacts("../escape", brain_dir=brain_dir, artifacts_dir=target_dir) == []
    assert sync_conversation_artifacts("", brain_dir=brain_dir, artifacts_dir=target_dir) == []
    assert not target_dir.exists()
