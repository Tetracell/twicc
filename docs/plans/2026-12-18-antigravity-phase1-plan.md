# Antigravity Phase 1 Implementation Plan (read-only backend)

**Status:** plan, not started. Implements Phase 1 of `2026-12-17-antigravity-mvp-design.md`.
**Date:** 2026-12-18
**Goal:** TwiCC discovers, parses and live-tails Antigravity (`agy`) conversations and serves them through the existing API and WebSocket, with no way to start or drive one yet (that is Phase 3). No frontend work (Phase 2).

## 1. Template choice

Antigravity stores one directory per conversation with an append-only JSONL transcript. That is closest to Claude Code (one file per session, tailed from `last_offset`), not to Codex (rollout migration, async questions, source binding). Use `providers/claude_code/` as the structural template for `initial_sync`, `sessions_watcher` and `orchestrator`, and keep to the abstract surface only:

| Base class | Abstract surface to implement (counted by parsing the base classes for `NotImplementedError`, not by grep) |
| :--- | :--- |
| `BaseProviderHelpers` (11) | `is_command_message`, `normalize_pending_request`, `build_question_response`, `get_agent_settings_choices`, `get_attachment_policy`, `extract_indexable_text_from_parsed`, `extract_timeline_text_from_parsed`, `is_final_assistant_message`, `get_tool_results`, `serialize_model`, `rename_session` |
| `BaseSessionCompute` (18) | `_transform_inline_provider`, `analyze_content`, `compute_item_kind`, `extract_item_timestamp`, `extract_runtime_fields`, `compute_item_cost_and_usage`, `is_tool_result_item`, `extract_tool_use_entries`, `extract_tool_result_info`, `extract_agent_info_from_tool_result`, `extract_task_tool_uses`, `extract_task_tool_use_prompts`, `extract_paths_from_tool_uses`, `compute_link_extra`, `detect_prefix_suffix`, `extract_user_message_text`, `is_session_start_marker`, `extract_custom_title` |
| `BaseSessionsWatcher` (2) | `parse_session_file`, `get_compute`, plus `projects_dir` set in `__init__` from `provider_homes` |
| `BaseOrchestrator` (2) | `start`, `shutdown`, optionally `request_thread_stop` |

Methods tied to features deferred by the design (agents/subagents, task tools, questions, renaming) return empty/neutral values in Phase 1; each such stub says which phase fills it.

## 2. Risks found while reading the code (new relative to the design)

1. **A new provider switches itself on for existing installs.** `providers/state.py`: a registered provider is enabled when absent from `disabledProviders`. Without a guard, upgrading starts Antigravity's orchestrator for everyone, including users without `agy`. Decision: Antigravity is opt-in. Add it to the default-off handling (or seed `disabledProviders` on first run) and make `start()` a clean no-op when the home directory does not exist.
2. **`for provider in Provider` loops.** Adding the enum member changes behavior in: `content_maintenance_task.compression_policy_versions`, `core/services/timeline_feed._PROVIDERS`, `core/services/settings_mutation` (first-enabled-provider fallback uses enum order, so append the member last), `cli/_drop_request/help_context`, `cli/sessions`, `cli/update_project/command`, `core/services/project_mutation`. Each must be checked and covered by a test.
3. **Registries are total.** `ProviderHelpersRegistry`, `OrchestratorRegistry`, `AgentManagerRegistry` and `WSConsumer.PROVIDER_HANDLERS` build one instance per entry and some callers index them by every `Provider`. Phase 1 needs a read-only agent manager and WS handler that raise a clear "not supported yet" error, or the registries must tolerate a missing manager. Prefer the former (smaller change, explicit failure).
4. **`*.jsonl` and `logs/` are gitignored.** Fixtures are already stored flat and force-added.
5. **Tests only run on Linux** (`fcntl`, PTY, `/dev/shm`). Develop locally, push, run `uv run pytest` on the container clone. Baseline on the container: the suite runs in about 2.5 minutes; one pre-existing timeout failure was seen (`test_root_compute_completion`, a `superseded-codex` case), so compare against a baseline run, never against "all green".

## 3. Work breakdown and commit order

**Reordering found while starting step 4 (2026-12-18):** the existing compute tests create a `Session(provider=...)` and run the real batch and live pipelines (see `tests/test_claude_code_mode_compute.py`, `tests/live_sync_helpers.py`), and the base compute looks the provider's helpers up through `get_provider_helpers(provider)`. So a provider cannot be tested end to end before `Provider.ANTIGRAVITY` exists and its helpers are registered. Steps 5 (helpers) and the enum, the `Provider` loop review and the opt-in default (the first part of step 7) therefore move **before** step 4. The orchestrator, agent manager and WebSocket handler registrations stay last. Steps 1 to 3 are done (`provider_homes`, `transcript.py`, `summaries.py`).

Each step is one commit, tests passing on the container before the next. Wiring (step 7) comes last so the app is never registered with a half-built provider.

1. **Constants and paths:** `providers/antigravity/constants.py` (Django-free), `provider_homes.py` accessors (`antigravity_home`, `antigravity_brain_dir`, overlay entry, description), `ANTIGRAVITY_COMPUTE_VERSION` in `settings.py`. Tests: home resolution and `.env` override.
2. **Transcript parsing:** pure functions that turn a transcript line into a typed record (user input with wrapper-tag stripping, planner response, generic result, system message), including the `truncated_fields` handling. Tests against `tests/fixtures/antigravity/`.
3. **Project resolution:** `conversation_summaries.db` reader (read-only, indexed by `conversation_id`, tolerant of a missing row and of `SQLITE_BUSY`) and the `cwd` to project mapping with the projectless fallback and later re-resolution. Tests with the fixture schema.
4. **Compute:** `compute.py` subclass mapping records to items, tokens, model split, cost. Tests: both fixtures end to end.
   - **Positional pairing mechanism (as built).** Result lines carry no id. Call ids are `"s<planner step_index>c<call index>"`, emitted by `extract_tool_use_entries`, which must stay **pure**: the live path also calls it on stored planner lines, as a lookup, in any order and repeatedly, so it cannot carry a cursor (the first design did, and was wrong). The rule lives once, in `providers/antigravity/pairing.py` (`CallCursor`: the open planner step and how many results took their slot). Batch feeds a per-session cursor every line in order from `analyze_content`. Live has no map and no state across slices, so `remap_tool_result_id_live` rebuilds the cursor from the stored lines since the last planner or request line (a short backward read, 16 rows per step, once per new result line) and feeds it the same way. Restart-safe by construction, and tests assert batch and live (whole and split between results) write identical links. A `RUNNING` placeholder takes its call's slot; the later `SYSTEM_MESSAGE` pairs with nothing. A result that pairs with nothing is given the id `agy-unpaired`, which matches no call.
5. **Helpers:** `helpers.py` (the surface in section 1, models read from data not hardcoded). Tests.
6. **Watcher and initial sync:** `sessions_watcher.py` (`parse_session_file`, enumeration of `brain/*/.system_generated/logs/transcript.jsonl`, append-only guard) and `initial_sync.py`. Test: append lines to a temporary conversation and assert only new lines are processed.
7. **Wiring:** `Provider.ANTIGRAVITY` (last in enum order), the four registries, opt-in default (risk 1), the `Provider` loops (risk 2), a read-only manager and WS handler. Tests: the existing suite plus loop-coverage tests.
8. **Container check:** `git pull` on the container clone and confirm the container's own `agy` conversations appear through the API (no UI yet).

## 4. Efficiency constraints (apply to every step)

Per-line incremental work only; `transcript_full.jsonl` is never tailed (previews only) and a complete output is read on demand; one read-only SQLite connection per scan with indexed lookups and the result cached on the session; blocking filesystem and SQLite calls run in threads or the existing thread lanes, never on the event loop; DB writes stay outside long lock holds. Tests use the existing small fixtures.

## 5. Out of scope here

Frontend; starting, resuming or stopping sessions; approvals and questions; usage and pricing polling; plans and artifacts tabs; skills and MCP injection; subagents; CHANGELOG entry (only on explicit request).

## Status (2026-12-18): phase 1 done

All steps are implemented, each as a tested commit, in this order: home and paths, transcript parsing, summaries reader, the enum and its gate (with the audit of every "all providers" loop), helpers, compute and pairing, then watcher, initial sync, orchestrator and the gated registrations. The full suite matches the pre-change baseline exactly (the same 9 failures that exist without these changes, none new).

**Container check (step 8), on the real Antigravity store:** a throwaway instance (its own data directory, Claude and Codex disabled, port 3600) found 8 conversations, created 6 sessions in 5 projects with the right working directories, and skipped the 2 that have no summaries row. The multi-tool conversation had its six results linked to the right calls with the right tool names and the one failing command flagged as an error; item kinds and display levels were as designed; every session had compute version 1. A new `agy -p` run in a new folder appeared by itself, in its own project, within seconds. The instance was stopped afterwards; the running service was never touched.

**Not done, by design:** no UI (the frontend does not know the provider; phase 2), no way to drive `agy` (phase 3), no cost (no price table), no projectless fallback (see the design document's 2026-12-18 deviation note). Do **not** set `TWICC_ENABLE_ANTIGRAVITY` on a real instance yet: its API would return sessions of a provider the interface cannot display.

## Follow-up (2026-12-18): read-only frontend

Built after phase 1 (commit `a77dbe5a5`): the frontend registers the provider and renders its messages, thinking and one card per tool call, read-only. It is listed in pickers and settings only when `/api/bootstrap/` reports it (`frontend/src/providers/optIn.js`). Frontend tests on the container match their baseline (the same 3 failures), the production build and the i18n lint pass.

**Not checked:** nobody has looked at it in a browser. **Not built:** per-tool result renderers, the "show full output" action for truncated results, a timeline filter entry, a specific icon.

With the frontend present, the phase 1 warning about setting `TWICC_ENABLE_ANTIGRAVITY` on a real instance is lifted for reading sessions, subject to that visual check.

**Note on the numbering:** the design document calls "MVP" both session viewing and driving `agy`. The remaining part (start, resume, interrupt and settings) is referred to as phase 3.

