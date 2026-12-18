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
   - **Positional pairing mechanism.** Result lines carry no id, so `extract_tool_result_info` must assign one. Call ids are `"<planner step_index>:<call index>"`, emitted by `extract_tool_use_entries`. A result's id is derived from a small per-session cursor (the open planner step, its call count, how many results were consumed), updated by those same extraction hooks in line order. The batch path uses `remap_tool_result_id` with the in-memory `tool_use_map`; the live path uses `remap_tool_result_id_live`, which has no map, so the cursor is rebuilt from the DB (one indexed lookup of the latest planner line with calls) when the process has none for that session. Deterministic and restart-safe; a `RUNNING` placeholder takes its call's slot, and the later `SYSTEM_MESSAGE` pairs with nothing.
5. **Helpers:** `helpers.py` (the surface in section 1, models read from data not hardcoded). Tests.
6. **Watcher and initial sync:** `sessions_watcher.py` (`parse_session_file`, enumeration of `brain/*/.system_generated/logs/transcript.jsonl`, append-only guard) and `initial_sync.py`. Test: append lines to a temporary conversation and assert only new lines are processed.
7. **Wiring:** `Provider.ANTIGRAVITY` (last in enum order), the four registries, opt-in default (risk 1), the `Provider` loops (risk 2), a read-only manager and WS handler. Tests: the existing suite plus loop-coverage tests.
8. **Container check:** `git pull` on the container clone and confirm the container's own `agy` conversations appear through the API (no UI yet).

## 4. Efficiency constraints (apply to every step)

Per-line incremental work only; `transcript_full.jsonl` is never tailed (previews only) and a complete output is read on demand; one read-only SQLite connection per scan with indexed lookups and the result cached on the session; blocking filesystem and SQLite calls run in threads or the existing thread lanes, never on the event loop; DB writes stay outside long lock holds. Tests use the existing small fixtures.

## 5. Out of scope here

Frontend; starting, resuming or stopping sessions; approvals and questions; usage and pricing polling; plans and artifacts tabs; skills and MCP injection; subagents; CHANGELOG entry (only on explicit request).
