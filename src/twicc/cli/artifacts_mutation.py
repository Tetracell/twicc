"""``twicc artifacts bookmark`` / ``twicc artifacts unbookmark`` implementations.

Both write a drop-request the live server resolves into a DB write +
``artifact_bookmark_updated`` / ``artifact_bookmark_removed`` broadcast, then
poll the status file — the exact plumbing of ``update-session pin/unpin``.

``bookmark`` upserts on the (session, path) key: it creates the bookmark or,
when one already exists, renames / re-scopes it (``kind="artifact_bookmark:upsert"``,
final status ``updated``). ``unbookmark`` removes it
(``kind="artifact_bookmark:delete"``, final status ``deleted``).
"""

from __future__ import annotations

import os
import shutil
import stat
import tempfile
from pathlib import Path

import typer


def _run_drop(payload: dict, *, kind: str, success_status: str, timeout: int) -> None:
    """Drop a request, poll for its status, emit the final JSON, set exit code."""
    # Lazy imports to keep --help fast (no Django setup until we need it).
    import os
    os.environ.setdefault("DJANGO_SETTINGS_MODULE", "twicc.settings")
    import django
    django.setup()

    from twicc.cli._drop_request import transport
    from twicc.cli._drop_request.discovery import ServerDownError
    from twicc.cli._drop_request.output import emit_final
    from twicc.cli._output import emit_error

    try:
        transport.ensure_server_available()
    except ServerDownError as e:
        emit_error(str(e), code=2)

    sub = transport.submit(payload, kind=kind)
    outcome = transport.wait(sub, timeout_seconds=timeout)
    sub.cleanup()

    emit_final(outcome, request_uuid=sub.request_uuid, timeout=timeout)

    if outcome.status == success_status:
        raise typer.Exit(0)
    if outcome.status == "rejected":
        raise typer.Exit(3)
    if outcome.status == "failed":
        raise typer.Exit(4)
    raise typer.Exit(5)  # timeout


def run_bookmark(*, session_id: str, path: str, name: str, scope: str | None, timeout: int) -> None:
    """Create or update an artifact bookmark.

    ``path`` is interpreted relative to the session's artifacts directory (the
    same value the listing prints as ``relative_path``), or absolute and confined
    to that directory — the server resolves and validates it. ``scope`` is
    ``None`` to keep the existing scope (or default to ``project`` on create).
    """
    _run_drop(
        {"session_id": session_id, "path": path, "name": name, "scope": scope},
        kind="artifact_bookmark:upsert",
        success_status="updated",
        timeout=timeout,
    )


def run_unbookmark(*, session_id: str, path: str, timeout: int) -> None:
    """Remove an artifact bookmark by its (session, path) key.

    Symmetric with ``bookmark``: the artifact file need not still exist on disk
    — only the bookmark row is removed.
    """
    _run_drop(
        {"session_id": session_id, "path": path},
        kind="artifact_bookmark:delete",
        success_status="deleted",
        timeout=timeout,
    )


def _validate_dest_rel(name: str) -> Path:
    if not name or name.startswith(("/", "\\")) or "\x00" in name:
        raise ValueError(f"Destination name must be a relative path (got {name!r}).")
    rel = Path(name)
    if rel.is_absolute() or any(part in ("", ".", "..") for part in rel.parts):
        raise ValueError(f"Destination name must stay inside the session artifacts dir (got {name!r}).")
    return rel


def run_publish(*, session_id: str, path: str, name: str | None = None) -> None:
    """Copy a regular file from anywhere on disk into the session's artifacts directory."""
    from twicc.cli._output import emit_error, emit_json
    from twicc.paths import get_session_artifacts_dir

    if not session_id or os.sep in session_id or session_id in (".", ".."):
        emit_error(f"Error: invalid session_id {session_id!r}.", code=2)

    src = Path(path).expanduser()
    try:
        src_stat = src.stat()
    except OSError as error:
        emit_error(f"Error: cannot read source file '{src}': {error}", code=1)
    if not stat.S_ISREG(src_stat.st_mode):
        emit_error(f"Error: source path '{src}' is not a regular file.", code=1)

    try:
        dest_rel = _validate_dest_rel(name if name is not None else src.name)
    except ValueError as error:
        emit_error(f"Error: {error}", code=2)

    dst = get_session_artifacts_dir(session_id) / dest_rel
    dst.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=".twicc-publish-", dir=dst.parent)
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

    emit_json({
        "session_id": session_id,
        "source_path": str(src),
        "relative_path": dest_rel.as_posix(),
        "artifact_path": str(dst),
    })
