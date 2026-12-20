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

All seven steps are done. Choices made in step 4:

- A TwiCC-started session takes its project from the launch (`launches.py`), so it does not depend on the summaries row.
- A message sent while a turn runs is refused: whether `agy` can be steered mid-turn is not known.
- Attachments are refused for now. *Superseded (2026-12-20): attachments are delivered as files, see below.*
- Approval requests wait for the user; the approval timeout setting does not apply to them, as in the other providers' asking modes.
- Step 6 came before step 5: sending, interrupting and approving work without any setting, on the defaults of `agy`.

Step 5, agent settings (`agy` 1.6.1):

- The models are a fixed list in `providers/antigravity/constants.py`, as for the other providers, not read from `session/new`: the pickers need it before any session exists. A new `agy` model needs an edit there.
- Defaults are those `agy` starts with: Gemini Helium, high, `default` mode. Untrusted projects allow `default` and `plan`.
- Settings are set before each prompt, only those that differ. `session/load` does not restore them (checked on the real `agy`).
- A rejected setting fails the session without sending the message.
- Checked on the real `agy` through `twicc create-session`: the new session keeps model, level and mode, and the reply ran on them.

## Usage quotas and context window (`agy` 1.6.1)

- `agy usage --json` reports the weekly and five-hour quota without running a turn. TwiCC reads it every five minutes while someone may need it, and on "Refresh now". No cost figures.
- `agy usage` takes no `--gemini-dir`: with a relocated home, no quota is fetched.
- Both models have a 1,048,576-token window (ACP `usage_update.size`), a constant in `constants.py`. Context usage is input, cache read and output tokens of the last planner line, which matches `usage_update.used`.

## End to end (step 7, `agy` 1.6.0, throwaway instance)

Driven over the interface's WebSocket messages, not through a browser: new session and draft rekey, a denied command (not run), an allowed one (run), an interrupt during an approved `sleep 30`, stop, then resume with the conversation intact. The interrupted tool result has `status: CANCELED`, now read as a failure.

Seen once and not reproduced in five tries: on the first session of a fresh data directory, a second message sent the instant the first turn ended was refused with "A session already owns this creation id" (the session record was probably not there yet).

Not checked: any screen in a browser, and `agy`'s sign-in from the systemd service environment.

## Attachments (2026-12-20, `agy` 1.6.1)

- Every composer attachment is handed over as a file: TwiCC's planner promotes it into the session's attachments folder and the prompt starts with the `<twicc:attachments>` list naming it. Nothing is native, although `agy` advertises image and embedded-context prompt input: native delivery would need its transcript shape first.
- `agy` concatenates the text blocks of a `session/prompt` with **no separator** (checked on the real `agy`), so the list and the user's text go out as one block separated by a blank line (`providers/antigravity/attachments.py`).
- A new session prepares the files before the lock and finishes them under the id `agy` gives, in `_create_agent`, as Codex does. A follow-up commits them first; a session still in a turn is refused before anything is committed.
- The compute takes the list back out of the head of the stored `<USER_REQUEST>` into `twicc_attachments`, with the shared validation (owner and file-only checks), so the chat shows the file chips. A list typed by the user, or one naming another session's files, stays text. Compute version 3.
- The legacy native `images` / `documents` fields are still refused.
