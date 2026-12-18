# Antigravity phase 3: driving `agy` from TwiCC

Start, send, resume, interrupt and approve, over `agy acp` (JSON-RPC 2.0, one JSON object per line on stdio). Builds on the design document (§4) and the read-only work of phases 1 and 2.

## Verified on `agy` 1.6.0 (2026-12-18)

- `initialize` → `session/new` (`{cwd, mcpServers}`) → `session/prompt` work as in the design's §4.1. `session/new` reports the modes `default`, `accept-edits`, `auto`, `plan` and the options `model`, `thought_level`, `mode`.
- **Permissions:** `agy` sends the request `session/request_permission` `{sessionId, toolCall: {toolCallId, name, args, kind, title, ...}, options}` with exactly two options: `{optionId: "allow", kind: "allow_once"}` and `{optionId: "deny", kind: "reject_once"}`. The reply is `{outcome: {outcome: "selected", optionId}}` or `{outcome: {outcome: "cancelled"}}`. A denial ends the tool call as `failed`; the turn goes on and ends with `end_turn`.
- **Interrupt:** the notification `session/cancel` `{sessionId}` ends the running `session/prompt` with `stopReason: "cancelled"`; the process and the session stay usable.
- Tool progress arrives as `session/update` `tool_call` / `tool_call_update` (with `rawOutput`).
- **Resume:** `session/load` in a new process continues the conversation. It replays the history as `session/update` notifications, which TwiCC ignores. Checked through `AcpConnection`, with the transcript and the summaries row written as for any conversation.

## Decisions

- **Approvals are bridged to the UI from the start** (the design deferred this). The request is small and regular, and the alternative is letting `agy` act without asking. Allow and deny only, as `agy` offers.
- **No "skip permissions" mode.** Only the four ACP modes are offered. Untrusted projects allow `default` and `plan`.
- **One `agy acp` process per TwiCC agent**, like the other providers.
- The transcript stays the only source of session items. ACP updates drive the agent state (and later live streaming), never the stored history.

## Open items

- Where `_meta.antigravity.systemPrompt.append` goes in `session/new` and `session/load`.

## Steps (one tested commit each)

1. **Launch home.** `TWICC_ANTIGRAVITY_HOME` becomes a `.env`-only provider home (`PROVIDER_HOME_KEYS`, `provider_env_overlay`). `agy` takes it as `--gemini-dir <parent> --app-data-dir <name>`, so reading and writing use the same store.
2. **ACP client** (`providers/antigravity/acp.py`): an asyncio JSON-RPC peer over a child's stdio: requests, notifications, requests from the agent. Tested against a fake agent process.
3. **Binary and environment** (`bin.py`): locate `agy`, strip the inherited `ANTIGRAVITY_*` session markers from anything TwiCC launches.
4. **Agent and manager** (`agent/`): state machine, start, resume, send, `soft_interrupt` (`session/cancel`), stop, approvals as pending requests, id rekey from the draft. Replaces the read-only manager.
5. **Agent settings:** `selected_model` and `effort` read from `session/new`, `permission_mode`; applied between turns with `session/set_config_option`. Project defaults in both mirrors, CLI settings.
6. **WebSocket, frontend:** sending enabled, setting selectors, approval form, i18n.
7. **End to end on the container** with a throwaway instance, including a denied command and an interrupt.

`TWICC_ENABLE_ANTIGRAVITY` stays the gate for all of it.

## Status

Steps 1 to 4 and 6 are done, tested against a fake `agy acp`; step 5 (agent settings) and step 7 are not. Choices made in step 4:

- A TwiCC-started session takes its project from the launch (`launches.py`), so it does not depend on the summaries row.
- A message sent while a turn runs is refused: whether `agy` can be steered mid-turn is not known.
- Attachments are refused for now.
- Approval requests wait for the user; the approval timeout setting does not apply to them, as in the other providers' asking modes.
- Step 6 came before step 5: sending, interrupting and approving work without any setting, on the defaults of `agy`.
