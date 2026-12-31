# Antigravity Provider Support (MVP) Design

**Status:** draft design, reviewed. Spike checks pass (2026-12-17, re-verified 2026-12-18); one resolution caveat for `cwd` (§4.3) must be handled in Phase 1  
**Date:** 2026-12-17  
**Scope:** MVP — session discovery, viewing, starting, and resuming for Google Antigravity (`agy`)

---

## 1. Goal & Principles

Add Google Antigravity (`antigravity`) as a third first-class provider in TwiCC alongside `claude_code` and `codex`, matching TwiCC's core guarantees:

1. **CLI credentials & plan quota only (no API keys):** Run through the user's installed `agy` CLI (`agy login`), using the signed-in Google Account / Workspace / Antigravity plan quota—never `GEMINI_API_KEY` or Vertex pay-as-you-go billing.
2. **Provider files remain source of truth:** Watch Antigravity's on-disk JSONL transcripts incrementally (`BaseSessionsWatcher`) so conversations started in `agy` or the Antigravity App and sessions driven from TwiCC appear in the same UI without modifying provider files.
3. **Fit existing TwiCC abstractions:** Plug into `BaseProviderHelpers`, `BaseOrchestrator`, `BaseSessionsWatcher`, `BaseSessionCompute`, `BaseAgentManager`, `BaseAgent`, and the frontend provider registries (`frontend/src/providers/index.js`) with no parallel core pipelines.

---

## 2. Scope: MVP vs. Deferred (Phase 2+)

### 2.1 In Scope (MVP)

- **Identity & homes:** `Provider.ANTIGRAVITY = "antigravity"`, `ANTIGRAVITY_COMPUTE_VERSION`, relocatable home support in `src/twicc/provider_homes.py`, and `ANTIGRAVITY_*` env var purging in `purge_env_vars`.
- **Session discovery & viewing:**
  - Initial sync + live incremental file watching of Antigravity transcripts under the Antigravity data directory.
  - Project (`cwd`) resolution for discovered conversations (falling back to projectless only when no workspace/project is associated).
  - Compute pipeline mapping `USER_INPUT`, `PLANNER_RESPONSE` (text, thinking, `tool_calls`), and tool-output/generic records into `SessionItem`, `ItemKind`, `ItemDisplayLevel`, `ToolResultLink`, token usage, and model metadata.
- **Starting & resuming sessions:**
  - Spawn and drive `agy` via `AntigravityAgentManager` + `AntigravityAgent` (`agy acp` preferred; see §4).
  - Start new conversations in a project directory, send follow-up turns, resume existing conversations by ID, and interrupt/stop cleanly.
  - Closed `AgentSettings` support for `selected_model`, `effort`, and `permission_mode` (using non-interactive / auto / sandbox modes cleanly for MVP).
- **Frontend MVP:**
  - `PROVIDER.ANTIGRAVITY` + `frontend/src/providers/antigravity/` (`constants.js`, `helpers.js`, `toolHelpers.js`, `store.js`, `ws.js`, `streamMatching.js`).
  - Minimal `frontend/src/components/session/detail/items/antigravity/` message & tool renderers wired into `SessionItem.vue`, plus `frontend/src/i18n/locales/` strings.

### 2.2 Deferred to Phase 2+

- Interactive tool-approval & `ask_user` prompt UI (`PendingRequest` bridge via ACP `session/request_permission`) — MVP uses explicit `permission_mode` / mode flags so turns do not hang waiting on unimplemented UI dialogs; the `BaseAgent` hook boundary will still be designed cleanly for Phase 2.
- Usage/quota polling (`agy usage --json`) and daily quota warm-up.
- Plans tab watcher (`implementation_plan.md` / `task.md`) and Artifacts tab integration (`brain/<id>/`).
- Slash-command / skill catalog sync (`Command` table), `twicc-*` skill/plugin installation into Antigravity, and automatic HTTP MCP injection (`agy mcp` / ACP MCP config).
- Subagent tree discovery (`invoke_subagent` → `SessionType.SUBAGENT` + `AgentLink`).
- Automatic title generation via `agy` (`generate_title`) and `ConversationService` title/archive write-back.
- Upstream statuspage polling (no public Statuspage endpoint declared in MVP).

---

## 3. Observed Environment & Antigravity Facts

### 3.1 Target Deployment Host (a Linux container)

Verified via SSH on 2026-12-17:
- **OS:** Linux `x86_64 GNU/Linux`, unprivileged container
- **TwiCC:** installed via `uv tool install twicc` (`/home/twicc/.local/bin/twicc`, data dir `/home/twicc/.twicc`), currently running `twicc run`
- **Providers currently present:** `claude` (`/home/twicc/.local/bin/claude`), `.claude/`, `.codex/`, `agy` (`1.6.0` at `/home/twicc/.local/bin/agy`, logged in)
- **Verified `agy models` on container (Pro Trial tier):**
  - `gemini-4-hydrogen-high` (`Gemini 4 Hydrogen (High)`)
  - `gemini-4-hydrogen-xhigh` (`Gemini 4 Hydrogen (XHigh)`)
  - `gemini-4-hydrogen-medium` (`Gemini 4 Hydrogen (Medium)`)
  - `gemini-4-hydrogen-low` (`Gemini 4 Hydrogen (Low)`)
  - *(Note: `agy models` / ACP `session/new` dynamically returns the models eligible for the signed-in account tier, e.g. Neon/Carbon on paid Pro/Ultra/Team plans; `configOptions` separates `model` from `thought_level`!)*

### 3.2 `agy` CLI Surface (Observed from `agy --help` & `agy acp --help`)

- **Subprocess modes:**
  - `agy acp`: Agent Client Protocol JSON-RPC 2.0 server over stdio (`--stdio`, `--add-dir`, `--agent`, `--app-data-dir`, `--gemini-dir`, `--sandbox`, `--dangerously-skip-permissions`, `--process-per-session`, `--login`).
  - `agy -p --input-format stream-json --output-format stream-json`: bidirectional NDJSON over stdin/stdout.
- **Session & settings flags:**
  - `--conversation` / `-r` / `--resume`, `--continue` / `-c`, `--project`, `--add-dir`
  - `--model`, `--effort` (`none|low|medium|high|xhigh|max`), `--mode` (`accept-edits`, `auto`, `plan`), `--sandbox`, `--dangerously-skip-permissions`, `--settings`
- **Auxiliary subcommands:** `agy models`, `agy usage --json`, `agy conversations list|clean|compact`, `agy login`, `agy logout`, `agy mcp`, `agy plugin`, `agy agent`.

### 3.3 On-Disk Data Layout & Transcript Schema

Observed in `~/.gemini/antigravity-cli/`:
- `brain/<conversation-id>/`
  - `.system_generated/logs/transcript.jsonl` (compact JSONL; large fields omitted with `"truncated_fields": ["content"]`)
  - `.system_generated/logs/transcript_full.jsonl` (same lines with a longer preview of truncated fields; not complete outputs, see §4.3)
  - `.system_generated/logs/chunks/`
  - `scratch/` and conversation artifacts
- Top-level directory also contains: `conversations/`, `conversation_summaries.db` (SQLite + WAL), `history.jsonl`, `settings.json`, `annotations/`, `daemon/`, `persistent_terminals/`.

Observed line schema in `transcript.jsonl` / `transcript_full.jsonl`:

```json
{
  "step_index": 1,
  "source": "USER_EXPLICIT | MODEL | SYSTEM",
  "type": "USER_INPUT | PLANNER_RESPONSE | GENERIC | SYSTEM_MESSAGE",
  "status": "DONE | RUNNING | ERROR",
  "created_at": "2026-12-18T04:26:21Z",
  "content": "...",
  "model": "gemini-4-hydrogen-high",
  "input_tokens": 10985,
  "cache_read_tokens": 0,
  "output_tokens": 332,
  "thinking": "...",
  "tool_calls": [{"name": "read_file", "args": {...}}],
  "exit_code": 0,
  "truncated_fields": ["content"]
}
```

---

## 4. Architecture & Design Decisions

### 4.1 Agent Transport: `agy acp` (Primary) vs. `stream-json` (Fallback)

`AntigravityAgent` will target **`agy acp`** (JSON-RPC 2.0 over stdio), mirroring how `CodexAgent` drives `codex app-server` over stdio JSON-RPC. **Verified in §5 spike on `agy 1.6.0`:**

- **`initialize` capabilities confirmed:**
  - `loadSession: true`, `promptCapabilities: {image: true, audio: true, embeddedContext: true}`
  - `sessionCapabilities: {resume, close, load, list, additionalDirectories, fork}`
  - `mcpCapabilities: {http: true}` (Phase 2 TwiCC HTTP MCP ready)
  - `_meta.antigravity: {tier: true, systemPrompt: {append: true}, autoReview: true, turnUsage: true}`
- **Session lifecycle RPCs confirmed:**
  - `session/new` (`{cwd, mcpServers}`) → returns `sessionId`, `models`, `modes` (`default`, `accept-edits`, `auto`, `plan`), `configOptions` (`model`, `thought_level`, `mode`), plus `available_commands_update` and `usage_update`.
  - `session/load` (`{sessionId, cwd, mcpServers}`) → replays historical `session/update` chunks (`user_message_chunk`, `tool_call`, `agent_message_chunk`) and restores live session state.
  - `session/set_config_option` (`{sessionId, configId, value}`) → dynamically updates `model`, `thought_level` (`low|medium|high|xhigh`), or `mode` (`default|accept-edits|auto|plan`) mid-session.
  - `session/prompt` (`{sessionId, prompt: [{type: "text", text: "..."}]}`) → streams `session/update` (`agent_message_chunk`, `session_info_update` with generated `title`, `usage_update` with `used`, `size: 1048576`, and `_meta.antigravity.turnUsage`) and resolves with `{"stopReason": "end_turn", "usage": {...}}`.
  - Always pass `--gemini-dir <parent> --app-data-dir <leaf>` so `agy acp` shares the exact store watched by `AntigravitySessionsWatcher`.

### 4.2 Provider Home & Path Resolution (`src/twicc/provider_homes.py`)

To satisfy TwiCC's relocatable-home invariant (`docs/plans/2026-09-02-provider-home-dirs-design.md`):

- Add call-time accessors in `provider_homes.py`:
  - `ANTIGRAVITY_HOME` (`.env`-only, absolute path, analogous to `CODEX_HOME`), defaulting to `~/.gemini/antigravity-cli` (or resolved via `gemini_dir` + `app_data_dir` split if needed).
  - `antigravity_brain_dir() -> Path` returning `<antigravity_home>/brain`.
- When launching `agy acp`, pass `--gemini-dir <parent>` and `--app-data-dir <leaf>` (e.g., `--gemini-dir ~/.gemini --app-data-dir antigravity-cli` or the relocated equivalent) so `agy acp` always reads and writes the exact same store that `AntigravitySessionsWatcher` watches.
- `AntigravityHelpers.purge_env_vars` strips inherited `ANTIGRAVITY_LS_ADDRESS`, `ANTIGRAVITY_CSRF_TOKEN`, `ANTIGRAVITY_CONVERSATION_ID`, `ANTIGRAVITY_PROJECT_ID`, and `ANTIGRAVITY_PROJECT_*` markers before spawning user terminals or tmux sessions.

### 4.3 Transcript Ingestion & File Watcher (`initial_sync.py` & `sessions_watcher.py`)

1. **Which transcript file to watch (verified in §5 spike):**
   - Both `agy -p --output-format stream-json` and `agy acp` write `brain/<conversation-id>/.system_generated/logs/transcript.jsonl` (and `transcript_full.jsonl`) **append-only with `status == "DONE"` lines** (`step_index: 0, 1, 2, ...`). This matches `BaseSessionsWatcher`'s `last_offset` invariant directly.
   - **Decision:** tail the compact `transcript.jsonl` only; a truncated result is shown as its preview. Never tail `transcript_full.jsonl`: it is larger and only holds a longer preview of the same lines, not complete outputs. Reading it lazily per `step_index` (or the complete `steps/<n>/output.txt` named in the result) is a later, on-demand feature for a "show full output" action. `Session.file_path` stores the relative path under `antigravity_brain_dir()`, e.g. `<conversation-id>/.system_generated/logs/transcript.jsonl`.
   - **Cost rule:** compute and broadcast work per new line only, never per session. The append-only observation rests on a small sample (a few short transcripts); add a guard that, if a line before `last_offset` changes (size shrink or a rewritten prefix), the session is re-read once instead of trusted.
   - **Tool-result pairing (verified on real multi-tool fixtures, 2026-12-18):** a `PLANNER_RESPONSE` with N `tool_calls` is followed by exactly N `GENERIC` lines, in call order, including a mix of `write_file`, `read_file` and `run_command`. Result lines carry **no tool or call id**; the Nth `GENERIC` after the planner line answers its Nth call. `compute.py` synthesizes deterministic `tool_use_id`s per `(step_index, call_idx)` and pairs positionally. Positional pairing held when one of two parallel commands was slow, because the slow call gets an immediate placeholder result (next bullet) and keeps its position.
- **Tool errors (seen on a real 169-line session, 2026-12-18):** a tool refused or broken before running (e.g. a permission denial) is a `GENERIC` line with `status: "ERROR"`, an `error` text and no `exit_code`. A failed command instead keeps `status: "DONE"` with a non-zero `exit_code`. Both are failures; the compute must treat either as a tool error. Timestamps may carry local offsets (`-05:00`), not only `Z`.
- **Background tasks:** a command that outlives its wait window returns a `GENERIC` line with `status: "RUNNING"` ("running as a background task", with a task id and a log file URI). The real result arrives later as a separate `SYSTEM_MESSAGE` record (`source: "SYSTEM"`, wrapped in `<SYSTEM_MESSAGE>`, naming the task id). The `RUNNING` line is **not rewritten** when the task finishes (lines stay append-only). MVP: render the placeholder as the tool result and render the later `SYSTEM_MESSAGE` as a collapsible system item; do not try to merge them.
- **Truncation (corrected 2026-12-18):** a truncated compact line has `truncated_fields: ["content"]`, a short preview (head and tail, about 4 KB), and a pointer to `.../brain/<id>/.system_generated/steps/<step_index>/output.txt`. `transcript_full.jsonl` does **not** hold the whole output either: its line is a longer preview (about 10 KB for a 4,000-line output, with gaps) naming the same file. The complete output exists only in that `output.txt`. MVP shows the compact preview.
2. **Project (`cwd`) resolution (verified in §5 spike):**
   - Antigravity stores conversations under flat `brain/<uuid>/` directories, and maintains `conversation_summaries.db` (SQLite) at `<antigravity_home>/conversation_summaries.db`.
   - The `conversation_summaries` table stores `conversation_id`, `title`, `workspace_uris` (JSON array of `file://` URIs, e.g. `'["file:///tmp/agy-spike-proj"]'`), `step_count`, `status`, `parent_conversation_id`, `nesting_depth`, `app_data_dir`, and `last_modified_time`.
   - During `initial_sync` and `parse_session_file`, read `workspace_uris` from `conversation_summaries.db` (read-only SQLite connection), parse the first `file://` URI to `cwd`, and map via `twicc.projectless.project_id_for_cwd(cwd)` (falling back to `PROJECTLESS_PROJECT_ID` only when `workspace_uris` is empty).
   - **Verified timing (re-run 2026-12-18):** a row is written once the first turn has run, for both `agy -p` and `agy acp` (`workspace_uris` was correct in both cases, e.g. `["file:///tmp/agy-acp-test"]`, `status` `CASCADE_RUN_STATUS_IDLE`). For ACP there is **no row after `session/new`**; it appears after the first `session/prompt`. TwiCC therefore must not rely on a row existing for a session it just created: it already knows the `cwd` it passed to `session/new`, so use that for sessions started from TwiCC and use the table only for sessions discovered on disk.
   - **Deviation, phase 1 (2026-12-18):** a conversation without a summaries row is **not** assigned to projectless; it is left without a session row until its row appears. Reasons: a projectless session needs a TwiCC-owned session folder, which an existing `agy` conversation does not have, and moving a session between projects afterwards needs the rehome machinery that belongs with live execution. The watcher looks again at such a file after 2, 5, 10, 20 and 30 seconds (the race where the last transcript line lands before the row), then on its next change; the initial sync skips it and reports the inventory as complete. A conversation that never gets a row (never ran a turn) therefore never shows up. Revisit with phase 3.
   - **Caveat:** two earlier spike conversations (created before this re-run) have **no row** at all, for a reason not yet identified (cleanup, a conversation that never ran a turn, or another creation path). Rule: if a transcript exists but no row is found, assign the conversation to projectless and retry the lookup on later watcher events for that session, moving it to the right project once a row appears. Never drop it.
   - **Cost rule:** one read-only connection per scan, a `WHERE conversation_id = ?` lookup per session (never a full-table scan per event), and the resolved `cwd` cached on the `Session` row so the table is read once per session, not per line. The database is in WAL mode: open it read-only and tolerate `SQLITE_BUSY`.

### 4.4 Compute Pipeline (`compute.py`)

Subclass `BaseSessionCompute` (`src/twicc/providers/compute_base.py`):

| Antigravity Record | `ItemKind` | `ItemDisplayLevel` | Notes |
| :--- | :--- | :--- | :--- |
| `type == "USER_INPUT"` | `USER_MESSAGE` | `ALWAYS` | Strip wrapper tags (`<USER_REQUEST>`, `<ADDITIONAL_METADATA>`, `<USER_SETTINGS_CHANGE>`) for display/search/timeline text while keeping raw source |
| `type == "PLANNER_RESPONSE"` | `ASSISTANT_MESSAGE` (or `TOOL_USE` / split handling) | `ALWAYS` (if text present) / `COLLAPSIBLE` (if tool-only step) | Extract `content` text, `thinking` (collapsible reasoning), `tool_calls[]`, `model`, and token counts (`input_tokens`, `cache_read_tokens`, `output_tokens`) |
| `type == "SYSTEM_MESSAGE"` | `SYSTEM` | `COLLAPSIBLE` | Not user input despite being wrapped in text; carries background-task completions. Show collapsed, never as a user message |
| `type == "GENERIC"` (tool output) | `None` / `SYSTEM` | `DEBUG_ONLY` | Paired as `ToolResultLink` to its preceding `PLANNER_RESPONSE` tool call (pairing rule: sequential, in order, per §4.3; confirm against a multi-tool fixture in Phase 0) |
| Other / status / error records | `API_ERROR` or `SYSTEM` | `ALWAYS` or `DEBUG_ONLY` | Map non-zero error/failure statuses cleanly |

- **Model serialization & pricing:**
  - `model` strings look like `gemini-4-hydrogen-high` (combining family/version and effort suffix, or canonical IDs from `agy models`). Parse into `{raw, family, version}` in `serialize_model` and `extract_family_and_version`.
  - Set `OPENROUTER_MODEL_PREFIX = "google/"` (with `DEFAULT_FAMILY_PRICES` fallback) for cost estimation in `calculate_line_cost`.

### 4.5 Closed `AgentSettings` Mapping

Reuse existing `Session` columns via `AGENT_SETTINGS_FIELDS_MAPPING` (zero `Session` schema changes for MVP):

- **`selected_model`:** The available models depend on the signed-in account tier (the trial account only sees `gemini-4-hydrogen`; paid plans add Neon/Carbon, plus `orchestrator`). **Do not hardcode the list in `MODEL_VERSIONS`.** Read it at runtime from ACP `session/new` (`models` / `configOptions.model`), cache it per TwiCC process, and keep only a small static fallback for display of historical sessions whose model is no longer offered. `model` and `thought_level` are separate ACP options, while transcript lines carry a combined string (`gemini-4-hydrogen-high`): split it in `serialize_model`. Seeded via `antigravityDefaultModel`.
- **`effort`:** `low`, `medium`, `high`, `xhigh` (verified in ACP `configOptions.thought_level`), seeded via `antigravityDefaultEffort`.
- **`permission_mode`:** Map cleanly to ACP `mode` / CLI flags:
  - `default` → ACP `mode = "default"` (ACP offers only `default`, `accept-edits`, `auto`, `plan`; there is no read-only mode)
  - `accept_edits` → ACP `mode = "accept-edits"`
  - `auto` → ACP `mode = "auto"`
  - `plan` → ACP `mode = "plan"`
  - `yolo` → `--dangerously-skip-permissions` (excluded from `UNTRUSTED_PERMISSION_MODES`; STARTUP if it requires spawning ACP with/without the flag)
- **`AGENT_SETTINGS_CATEGORIES`:** `selected_model`, `effort`, and non-`yolo` `permission_mode` are **`IDLE`** (applicable via ACP `session/set_config_option` between turns!). `yolo` / `--sandbox` flag transitions are **`STARTUP`**.

### 4.6 Cross-Provider Wiring Checklist

**Backend:**
- `src/twicc/core/enums.py` (`Provider.ANTIGRAVITY`)
- `src/twicc/settings.py` (`ANTIGRAVITY_COMPUTE_VERSION`, home path settings)
- `src/twicc/provider_homes.py` (home accessors + `provider_env_overlay`)
- `src/twicc/providers/antigravity/` (`__init__.py`, `constants.py`, `helpers.py`, `compute.py`, `initial_sync.py`, `sessions_watcher.py`, `bin.py`, `auth.py`, `orchestrator.py`, `ws.py`, `agent/__init__.py`, `agent/manager.py`, `agent/agent.py`)
- `src/twicc/providers/helpers.py` (`ProviderHelpersRegistry.PROVIDER_HELPERS`)
- `src/twicc/orchestrator.py` (`OrchestratorRegistry.PROVIDER_ORCHESTRATORS`)
- `src/twicc/agent/registry.py` (`AgentManagerRegistry.PROVIDER_MANAGERS`)
- `src/twicc/asgi.py` (`WSConsumer.PROVIDER_HANDLERS`)
- `src/twicc/cli/__init__.py`, `src/twicc/cli/antigravity.py`, `src/twicc/cli/settings/` (`provider.py`, `_keys.py`)
- `src/twicc/project_agent_defaults.py`: new provider's defaults, kept in sync with its frontend mirror (below). Project defaults resolve only at session creation.

**Frontend:**
- `frontend/src/utils/projectAgentDefaults.js`: mirror of `project_agent_defaults.py`; both must change together.
- `frontend/src/providers/antigravity/helpers.js`: `getAgentSettingsCategories()` classifying each new setting (see §4.5: `IDLE` vs `STARTUP`).
- Provider enable/disable: register the provider so the settings store's `disabledProviders` and the Settings provider list handle it (`getRegisteredProviders()` in `providers/index.js` feeds both).
- `frontend/src/constants.js` (`PROVIDER.ANTIGRAVITY`)
- `frontend/src/providers/antigravity/` (`constants.js`, `helpers.js`, `toolHelpers.js`, `store.js`, `ws.js`, `streamMatching.js`)
- `frontend/src/providers/index.js` (`PROVIDER_HELPERS`, `PROVIDER_TOOL_HELPERS`, `PROVIDER_WS_HANDLERS`, `PROVIDER_STORE_FACTORIES`, `PENDING_REQUEST_SENDERS`)
- `frontend/src/components/session/detail/items/antigravity/` + `SessionItem.vue`
- `frontend/src/i18n/locales/` (all UI labels/descriptions/errors)

---

## 5. Spike Verification Results (Completed 2026-12-17 on the target Linux container)

All three pre-implementation checks passed against `agy 1.6.0` on the target container:

1. **Auth & Quota (`agy login` + `agy usage --json`):** Headless OAuth token stored in `~/.gemini/antigravity-cli/antigravity-oauth-token-unified`. `agy usage --json` reports structured 5-hour & weekly buckets with no API key.
2. **Storage & `cwd` (`conversation_summaries.db` + `transcript.jsonl`):**
   - `conversation_summaries.db` exposes `workspace_uris` (e.g. `'["file:///tmp/agy-spike-proj"]'`), `title`, `step_count`, `parent_conversation_id`, and `app_data_dir`.
   - `transcript.jsonl` appends `DONE` lines incrementally (`step_index: 0, 1, ...`), matching `BaseSessionsWatcher`.
3. **ACP Handshake (`agy acp --gemini-dir ~/.gemini --app-data-dir antigravity-cli`):**
   - `initialize` confirms `loadSession`, `_meta.antigravity.systemPrompt.append`, `mcpCapabilities.http`, and `turnUsage`.
   - `session/new`, `session/load`, `session/set_config_option` (`thought_level: "low"`), and `session/prompt` all succeeded and wrote to the shared `brain/<sessionId>/` store.
   - *(Remaining minor detail for Phase 3: verify the exact `_meta.antigravity.systemPrompt.append` field location in `session/new` / `session/load` and `session/request_permission` shape when in `auto` mode.)*
4. **`cwd` re-verification (2026-12-18, `agy` 1.6.0):** an `agy -p` run and a minimal ACP run (`initialize`, `session/new`, `session/prompt`, ending in `end_turn`) each produced a `conversation_summaries` row with the correct `workspace_uris`. The ACP row appears only after the first prompt, not at `session/new`. Two older spike conversations have no row. Consequences are in §4.3. The first re-check on 2026-12-18 found the table empty, which is why the "row exists" assumption must not be relied on blindly.

---

## 6. Phased Implementation Plan (MVP)

1. **Phase 0 — Fixtures (done 2026-12-18):** sanitized real transcripts are in `tests/fixtures/antigravity/` (see its README): a multi-tool run with a truncated field, a failing command and positional pairing, and a background-task run with a `RUNNING` placeholder and a later `SYSTEM_MESSAGE`. The "no summaries row" case needs no file (empty table; schema is included).
2. **Phase 1 — Foundation & read-only sync:** `Provider.ANTIGRAVITY`, `provider_homes.py`, `constants.py`, `helpers.py` (parsing + model registry), `compute.py`, `initial_sync.py`, `sessions_watcher.py`, `orchestrator.py` (read-only discovery + viewing in DB & API), plus unit tests.
3. **Phase 2 — Frontend viewing:** `frontend/src/providers/antigravity/` (`helpers.js`, `toolHelpers.js`, `store.js`, `ws.js`), `items/antigravity/` renderers, `SessionItem.vue`, i18n, and Vitest specs.
4. **Phase 3 — Live execution (start / send / resume / stop):** `bin.py`, `auth.py`, `agent/manager.py`, `agent/agent.py` (ACP client), `ws.py`, `asgi.py`, `cli/antigravity.py`, and end-to-end tests on a Linux container.

---

## 7. Efficiency & Test Plan

TwiCC handles very large sessions and many live agents, so the provider is built to cost only what changed.

**Efficiency rules (apply to every phase):**
- Watcher and compute work per new line, from `last_offset`; never re-process a whole session for one appended line.
- `transcript_full.jsonl` is never tailed (it only holds longer previews); the complete output of a truncated result is read on demand from its `steps/<n>/output.txt` (§4.3).
- `conversation_summaries.db`: read-only, indexed lookup by `conversation_id`, result cached on the session; no polling of the table.
- DB writes follow the shared write-lock rules: compute and broadcast outside the lock, hold it briefly.
- `agy acp` I/O and any blocking call stay off the event loop; use the existing thread lanes rather than adding one.
- The model list is fetched once per process, not per session.

**Tests (smallest data that proves the behavior):**
- Fixtures under `tests/fixtures/antigravity/`, each a handful of lines: user input; planner response with text and thinking; planner response with N tool calls followed by N generic results; a truncated field; an error/non-zero `exit_code`; a conversation with no summaries row.
- Unit tests: parsing and compute mapping (§4.4), model string splitting, `workspace_uris` to `cwd` to project, the projectless fallback and later re-resolution, and the append-only guard.
- A watcher test that appends lines and checks only the new lines are processed.
- Frontend: Vitest specs for helpers and tool renderers; i18n key coverage for every new string.
- Phase 3 only: an end-to-end test against a real `agy acp` on the container, opt-in like the existing Codex integration tests so it does not slow the normal suite.
