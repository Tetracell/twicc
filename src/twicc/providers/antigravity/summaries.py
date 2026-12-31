"""Read-only access to Antigravity's ``conversation_summaries.db``.

``agy`` keeps one SQLite (WAL) database next to the ``brain/`` folder with a row
per conversation. TwiCC needs it for one thing a transcript lacks: the
conversation's workspace, i.e. the project directory (``workspace_uris``).

Facts verified on ``agy`` 1.6.0:

- ``conversation_id`` is the primary key, so a lookup by id is indexed;
- a row appears once the first turn has run (not at ACP ``session/new``), and
  some older conversations have no row at all: a missing row means "unknown
  now", never "no project". Callers fall back and look again later;
- ``workspace_uris`` is a JSON array of ``file://`` URIs.

Blocking by nature (sqlite3): call it from a thread, never from the event loop.
One :class:`SummariesReader` serves a whole scan, so the connection is opened once.
Django-free.
"""

from __future__ import annotations

import logging
import sqlite3
from contextlib import closing
from collections.abc import Iterable
from pathlib import Path
from typing import NamedTuple
from urllib.parse import unquote, urlparse

import orjson

logger = logging.getLogger(__name__)

# Stays well under SQLite's bound-variable limit (999 on old builds).
_CHUNK = 500

_COLUMNS = (
    "conversation_id, title, workspace_uris, step_count, status, "
    "parent_conversation_id, nesting_depth, last_modified_time"
)


class Summary(NamedTuple):
    conversation_id: str
    title: str
    workspace_uris: tuple[str, ...]
    cwd: str | None  # the first workspace as a filesystem path
    step_count: int
    status: str
    parent_conversation_id: str | None
    nesting_depth: int
    last_modified_time: str | None


def uri_to_path(uri: str) -> str | None:
    """A ``file://`` URI as a filesystem path; ``None`` for any other scheme or a remote host.

    ``file:///home/u/p`` -> ``/home/u/p``; ``file:///C:/Users/u/p`` -> ``C:/Users/u/p``
    (the leading slash of a drive path is dropped); percent escapes are decoded.
    """
    parsed = urlparse(uri)
    if parsed.scheme != "file" or parsed.netloc.lower() not in ("", "localhost"):
        return None
    path = unquote(parsed.path)
    if len(path) >= 3 and path[0] == "/" and path[2] == ":" and path[1].isalpha():
        path = path[1:]
        if not path[2:].strip("/"):
            return path[:2] + "/"  # a bare drive keeps its root: "C:/", never the drive-relative "C:"
    if len(path) > 1:
        path = path.rstrip("/") or "/"
    return path or None


def _workspace_uris(raw: object) -> tuple[str, ...]:
    if not isinstance(raw, str) or not raw:
        return ()
    try:
        value = orjson.loads(raw)
    except orjson.JSONDecodeError:
        return ()
    if not isinstance(value, list):
        return ()
    return tuple(uri for uri in value if isinstance(uri, str))


def _summary(row: tuple) -> Summary:
    conversation_id, title, workspace_uris, step_count, status, parent, depth, modified = row
    uris = _workspace_uris(workspace_uris)
    cwd = next((path for path in map(uri_to_path, uris) if path), None)
    return Summary(
        conversation_id=conversation_id,
        title=title or "",
        workspace_uris=uris,
        cwd=cwd,
        step_count=step_count or 0,
        status=status or "",
        parent_conversation_id=parent or None,
        nesting_depth=depth or 0,
        last_modified_time=str(modified) if modified else None,
    )


def read_summary(conversation_id: str) -> Summary | None:
    """One indexed lookup in a short-lived read-only connection (blocking: call from a thread)."""
    from twicc.provider_homes import antigravity_summaries_db_path

    with SummariesReader(antigravity_summaries_db_path()) as reader:
        return reader.get(conversation_id)


def forget_conversation(db_path: Path, conversation_id: str) -> None:
    """Remove a deleted conversation from ``agy``'s list of conversations.

    ``agy`` owns this database: a missing file or table (another ``agy`` version) is not an error,
    and a row left behind only shows as an empty entry in ``agy``'s own list.
    """
    if not db_path.is_file():
        return
    try:
        with closing(sqlite3.connect(db_path, timeout=5)) as connection:
            tables = {name for (name,) in connection.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            with connection:
                for table in ("conversation_summaries", "conversation_parents", "conversations_fts"):
                    if table in tables:
                        connection.execute(f"DELETE FROM {table} WHERE conversation_id = ?", (conversation_id,))
    except sqlite3.Error:
        logger.warning("Cannot remove conversation %s from %s", conversation_id, db_path, exc_info=True)


class SummariesReader:
    """A read-only connection to the summaries database, usable as a context manager.

    ``available`` is False when the database is missing or unreadable; lookups then
    return nothing, and the caller treats every conversation as "unknown for now".
    """

    def __init__(self, db_path: Path) -> None:
        self._connection: sqlite3.Connection | None = None
        try:
            # ``mode=ro`` never creates a file; the WAL is honoured, so rows written by a
            # live ``agy`` are visible. ``immutable=1`` would hide them, never use it.
            self._connection = sqlite3.connect(f"{db_path.absolute().as_uri()}?mode=ro", uri=True, timeout=1.0)
            self._connection.execute("PRAGMA query_only = ON")
        except sqlite3.Error as exc:
            logger.debug("Antigravity summaries database unavailable (%s): %s", db_path, exc)
            self.close()

    @property
    def available(self) -> bool:
        return self._connection is not None

    def close(self) -> None:
        if self._connection is not None:
            self._connection.close()
            self._connection = None

    def __enter__(self) -> SummariesReader:
        return self

    def __exit__(self, *exc_info) -> None:
        self.close()

    def get(self, conversation_id: str) -> Summary | None:
        """The summary of one conversation; ``None`` when there is no row or no database."""
        return self.get_many((conversation_id,)).get(conversation_id)

    def get_many(self, conversation_ids: Iterable[str]) -> dict[str, Summary]:
        """Summaries by id for the ids that have a row (indexed lookups, chunked)."""
        if self._connection is None:
            return {}
        ids = list(dict.fromkeys(conversation_ids))
        found: dict[str, Summary] = {}
        try:
            for start in range(0, len(ids), _CHUNK):
                chunk = ids[start : start + _CHUNK]
                marks = ",".join("?" * len(chunk))
                for row in self._connection.execute(
                    f"SELECT {_COLUMNS} FROM conversation_summaries WHERE conversation_id IN ({marks})", chunk
                ):
                    found[row[0]] = _summary(row)
        except sqlite3.Error as exc:
            # Busy or a schema we do not know: unknown for now, the caller looks again later.
            logger.debug("Antigravity summaries lookup failed: %s", exc)
        return found
