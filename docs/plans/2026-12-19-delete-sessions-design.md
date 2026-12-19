# Delete sessions

## Goal

Let the user permanently remove sessions from TwiCC, for every provider. Archive only hides them.

## Behaviour

- "Delete session" in the session menu and in the multi-selection actions, with one confirmation dialog.
- `POST /api/sessions/delete/` with up to 500 ids. No CLI command and no MCP tool: deletion is human-only.
- A session with a live agent (idle included) is refused, as is one whose files cannot be removed.
- Its subagents go with it. Sessions it spawned are separate sessions and stay.
- Its cost and activity leave the statistics.

## Order

Provider files first, then rows. A surviving transcript would be imported again by the next sync; a row
without files only shows as missing and can be deleted again.

## What is removed

| Provider | Removed |
|---|---|
| Claude Code | `<id>.jsonl` and `<id>/` in every project folder; `file-history/`, `session-env/`, `tasks/` of the id |
| Codex | the rollout (plain and `.zst`), archived copies; the subagents' rollouts |
| Antigravity | `brain/<id>`, `conversations/<id>.db*`, its annotation and presence files, its rows in `conversation_summaries.db` |

TwiCC rows: the session and everything that cascades from it, `ProcessRun`, `SessionCron`, timeline and
search documents.

## Kept on purpose

- The session's artifacts and scratch folders in the data dir: they can hold work the user wants.
- Its project, even when left empty.
- Codex's own SQLite index, and each provider's prompt history file. Not verified: how Codex lists a
  thread whose rollout was removed.
