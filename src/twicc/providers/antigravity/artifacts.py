"""Mirror Antigravity conversation artifacts into TwiCC's per-session artifacts folder.

Antigravity (``agy``) writes artifacts to ``<brain>/<conversation_id>/`` (alongside
internal directories like ``.system_generated/``, ``.user_uploaded/``, ``scratch/``
and ``*.metadata.json`` sidecars). TwiCC's *Artifacts* tab and ``safe_open_artifact``
only serve regular files located inside ``<data_dir>/artifacts/<session_id>/``, so
symlinks pointing back to ``<brain>`` would be rejected by the symlink-escape guard.

Copying regular artifact files (atomically, and only when new or changed) keeps the
tab live via ``ArtifactsWatcher`` while leaving TwiCC's own files (such as
``attachments/``) untouched.
"""

from __future__ import annotations

import logging
import os
import shutil
import tempfile
from pathlib import Path

from twicc.paths import get_session_artifacts_dir
from twicc.provider_homes import antigravity_brain_dir

logger = logging.getLogger(__name__)

# Top-level directories inside <brain>/<conversation_id>/ that hold internal or temporary files.
IGNORED_TOP_DIRS = frozenset({"scratch"})
METADATA_SUFFIX = ".metadata.json"


def _iter_artifact_files(source_dir: Path) -> list[tuple[Path, Path]]:
    """Return ``[(source_file, relative_path), ...]`` for user-facing regular artifact files."""
    found: list[tuple[Path, Path]] = []
    for root, dirs, files in os.walk(source_dir, followlinks=False):
        root_path = Path(root)
        is_top = root_path == source_dir
        dirs[:] = [
            name for name in sorted(dirs)
            if not name.startswith(".") and not (is_top and name in IGNORED_TOP_DIRS)
        ]
        for name in sorted(files):
            if name.startswith(".") or name.endswith(METADATA_SUFFIX):
                continue
            src = root_path / name
            try:
                if src.is_symlink() or not src.is_file():
                    continue
            except OSError:
                continue
            found.append((src, src.relative_to(source_dir)))
    return found


def _needs_copy(src: Path, dst: Path) -> bool:
    try:
        src_stat = src.stat()
        dst_stat = dst.stat()
    except FileNotFoundError:
        return True
    return src_stat.st_size != dst_stat.st_size or src_stat.st_mtime_ns != dst_stat.st_mtime_ns


def _atomic_copy(src: Path, dst: Path) -> None:
    dst.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=".twicc-sync-", dir=dst.parent)
    os.close(fd)
    try:
        shutil.copy2(src, tmp_name)
        os.replace(tmp_name, dst)
    except BaseException:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise


def sync_conversation_artifacts(
    conversation_id: str,
    *,
    brain_dir: Path | None = None,
    artifacts_dir: Path | None = None,
) -> list[str]:
    """Copy new or updated Antigravity artifacts into TwiCC's session artifacts folder.

    Returns the POSIX relative paths that were copied. Missing brain folders are a
    no-op. Existing files in ``artifacts_dir`` are never deleted (TwiCC keeps user
    ``attachments/`` there, and the Artifacts tab is monotonic).
    """
    if not conversation_id or os.sep in conversation_id or conversation_id in (".", ".."):
        return []
    source_root = (brain_dir if brain_dir is not None else antigravity_brain_dir()) / conversation_id
    if not source_root.is_dir():
        return []

    target_root = artifacts_dir if artifacts_dir is not None else get_session_artifacts_dir(conversation_id)
    copied: list[str] = []
    for src, rel in _iter_artifact_files(source_root):
        dst = target_root / rel
        try:
            if not _needs_copy(src, dst):
                continue
            _atomic_copy(src, dst)
            copied.append(rel.as_posix())
        except OSError as error:
            logger.warning("Could not mirror Antigravity artifact %s -> %s: %s", src, dst, error)
    return copied
