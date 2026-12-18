"""Where Antigravity keeps a conversation's transcript, relative to the brain directory.

``<brain>/<conversation id>/.system_generated/logs/transcript.jsonl`` — only that file is a
session source: ``transcript_full.jsonl`` (longer previews of the same lines) and ``steps/`` are
never read as sessions. Django-free.
"""

from __future__ import annotations

import os
from collections.abc import Callable
from pathlib import Path

TRANSCRIPT_PARTS = (".system_generated", "logs", "transcript.jsonl")


def conversation_id_of(relative: Path) -> str | None:
    """The conversation id of a transcript path relative to the brain directory, else ``None``."""
    parts = relative.parts
    if len(parts) == 1 + len(TRANSCRIPT_PARTS) and parts[1:] == TRANSCRIPT_PARTS:
        return parts[0]
    return None


def scan_transcripts(brain_dir: Path, on_error: Callable[[OSError], None] | None = None) -> dict[Path, Path]:
    """``{path relative to brain_dir: absolute path}`` of every transcript present.

    One ``scandir`` of the brain directory and one ``stat`` per conversation: it never walks
    into ``steps/``, which can hold thousands of files per conversation.
    """
    found: dict[Path, Path] = {}
    try:
        with os.scandir(brain_dir) as entries:
            for entry in entries:
                try:
                    if not entry.is_dir(follow_symlinks=False):
                        continue
                    path = Path(entry.path).joinpath(*TRANSCRIPT_PARTS)
                    if path.is_file():
                        found[Path(entry.name).joinpath(*TRANSCRIPT_PARTS)] = path
                except OSError as error:
                    if on_error is not None:
                        on_error(error)
    except FileNotFoundError:
        pass
    except OSError as error:
        if on_error is not None:
            on_error(error)
    return found
