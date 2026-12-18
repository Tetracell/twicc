# Antigravity (`agy`) fixtures

Real transcripts captured from `agy` 1.6.0 on 2026-12-18, then sanitized (conversation ids replaced by
fixed placeholders, home and project paths replaced by `/home/user` and `/work/proj*`). Each folder holds the
two files `agy` writes under `brain/<id>/.system_generated/logs/`. They are stored flat because the repo's
`.gitignore` ignores `logs/`: tests that need the real layout build it in a temporary directory.

| Folder | What it covers |
| :--- | :--- |
| `multi_tool_truncated/` | One `PLANNER_RESPONSE` with 2 `write_file` calls, then 2 `GENERIC` results; then 4 calls (2 `read_file`, 2 `run_command`) followed by 4 `GENERIC` results **in call order**. Step 7 is a large output: the compact `transcript.jsonl` line has `truncated_fields: ["content"]` and a short preview (about 4 KB), `transcript_full.jsonl` keeps a longer preview (about 10 KB, still with gaps), and both name `.../steps/7/output.txt`, the only place holding the complete output (not part of the fixtures). Step 8 is a failing command (`exit_code` 2). Tool-only `PLANNER_RESPONSE` lines have empty `content`. |
| `background_task/` | Two parallel `run_command` calls, one slow. The slow call gets an immediate placeholder `GENERIC` result with `status: "RUNNING"` ("running as a background task"); its real result arrives later as a `SYSTEM_MESSAGE` record (`source: "SYSTEM"`), not as a paired `GENERIC` line. |

Findings these fixtures pin down (see `docs/plans/2026-12-17-antigravity-mvp-design.md`):
- Result lines carry no tool or call id. Pairing is positional: the Nth `GENERIC` line after a `PLANNER_RESPONSE` answers its Nth call.
- Record types seen: `USER_INPUT`, `PLANNER_RESPONSE`, `GENERIC`, `SYSTEM_MESSAGE`. Statuses seen: `DONE`, `RUNNING`.
- Lines were written once and not rewritten in place in these runs.

`conversation_summaries.schema.sql` is the real table definition, for tests that need a small SQLite database.
The "conversation with no summaries row" case needs no fixture file: use an empty table.
