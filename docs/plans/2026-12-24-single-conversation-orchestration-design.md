# Single-conversation orchestration — design

Status: draft, for discussion. Nothing here is implemented.

## Goal

The user talks to **one** conversation. That conversation dispatches work to agents in one or more projects, and the agents report back to it. The user never has to juggle several open sessions. The Claude Desktop app offers a similar "projects" workflow, and the user finds it pleasant.

TwiCC already has the whole engine for this:

- `create_session` spawns children in any project, on any provider.
- `send_message parent` lets a child report, under a sender header (`src/twicc/cli/_drop_request/sender_header.py`).
- `sessions wait-reply` lets the leader wait on its children.
- The `twicc-orchestration*` skills describe how a tree of sessions works together.
- The Orchestration tab shows the tree.

What's missing is the experience: today the user has to know the feature exists, frame the session as a leader by hand, and leave the chat to watch the children. This design closes those gaps. It adds no new orchestration machinery.

## Non-goals

- A new messaging channel, scheduler or agent runtime. Everything goes through the existing CLI/MCP commands.
- Changing the orchestration model (leader / manager / worker) or the skills' semantics.
- Hiding the children from the user. They stay real sessions, which the user can open at any time.

## Gaps and proposals

### 1. One-click "orchestrator" session

**Problem.** A leader is a normal session that the user told "you're the leader, load `twicc-orchestration-leader`". Nothing in the UI suggests this mode.

**Proposal.** Add a **"Start as orchestrator"** toggle to the new-session composer, and an entry in the command palette.

When the toggle is on, creating the session:

1. Prepends a short, fixed **kickoff block** to the first user message. The block tells the agent:
   - it is the leader, and should load `twicc-orchestration` + `twicc-orchestration-leader`;
   - its children's defaults (visibility, mute, permission mode; see §3);
   - its dispatch scope (see §2).
2. Sets the annotation `mode=leader` on the session, so the Orchestration tab and the filters already recognize it.

**Why a message prefix, not a system prompt or a new column.**

- Agent-settings presets (`src/twicc/agent_settings_presets.py`) only hold the seven-field agent-settings bundle. They cannot carry a role, and we should not stretch them to.
- A visible prefix is honest: the user sees exactly what the agent was told, and it works the same on every provider.
- A system-prompt switch (`src/twicc/agent/system_prompt.py`) would be invisible, and would need a persisted per-session flag.

The kickoff text is application-owned, so it is localized through i18n. Its *instruction* part stays in English, like the skills.

**Open question.** Should the kickoff block render collapsed (as a `::` colon block) so it does not clutter the first message?

### 2. A workspace as the dispatch scope

**Problem.** In the Desktop workflow there is a fixed set of projects to dispatch to. Here the leader has to be told paths by hand, every time.

**Proposal.** The orchestrator toggle gets an optional **scope** picker: the current project (the default) or a **workspace**.

With a workspace, the kickoff block lists that workspace's projects: name, absolute directory, default provider. The list is resolved once, at creation. The leader then picks the target project for each task. To refresh later, it can call `workspace <id>`.

This reuses workspaces exactly as they are, with no new grouping concept.

**Open question.** Should the scope also be able to be "all projects"? That list can be long, which costs prompt tokens. Ad-hoc dispatch already works by path, so a workspace may be enough.

### 3. Quiet children by default

**Problem.** The skills tell leaders to spawn children muted, but that is a convention. If the agent forgets, the user gets a "finished" toast for every worker. That breaks the "one conversation" feel.

**Proposal.** Make it a server-side rule, not a convention:

- Add a new `Session` boolean, `mute_children` (default `False`). It is **not** part of the agent-settings bundle: it is a session behaviour, like `mute_on_user_turn`. The orchestrator toggle sets it to `True`.
- In `create_session`, when the spawner has `mute_children=True` and the caller did not pass `--mute-on-user-turn` explicitly, the child is created muted, and it inherits `mute_children=True`. The rule therefore covers the whole subtree: managers and their workers.
- Questions, approvals and failures still notify, as for every muted session today.
- The leader itself stays unmuted: its answer is the one the user waits for.

Cost: one column, plus one read of the spawner row, which `create_session` already loads to record `spawned_by`. Nothing runs per message.

**Alternative considered.** Read an annotation (`children_muted=true`) instead of adding a column. This was rejected: annotations are free-form metadata that agents can rewrite, and a behaviour switch should not live there.

**Open question.** Should hidden-by-default follow the same rule (`hide_children`)? It probably should not: being able to open a child is part of the appeal. It could be a second toggle.

### 4. Follow the children from inside the conversation

**Problem.** Child status lives in the Orchestration tab. To see "worker B is still running, worker A has finished", the user has to leave the chat.

**Proposal.** Two small additions to the leader's conversation view:

1. **Children strip.** A compact bar above the composer, shown only when the session has live or recent direct children. It shows one chip per direct child: title, provider icon, process state, `status` annotation and cost. A chip opens the child, and a link opens the full Orchestration tab. It uses the same data source and WebSocket updates that already feed the Orchestration tab, so there is no polling and no new endpoint. The cost follows each child's state changes, not the size of the tree. Only direct children are shown, matching the rule "wait only on your direct children"; deeper levels stay in the Orchestration tab.
2. **Child report cards.** An inter-session message whose sender header says `your spawned session` already renders with a styled header line (`frontend/src/utils/markdownColonBlocks.js`). Make that header a link to the child, and allow folding long reports.

To verify before planning: whether the Orchestration tab's data store can be subscribed to for a single session's direct children without loading the whole tree, or whether that needs a narrower selector.

## Phasing

1. **§3 quiet children.** Smallest change, biggest effect on the "one conversation" feel. Backend plus one composer toggle.
2. **§1 orchestrator toggle**, with the kickoff block and `mode=leader`.
3. **§4 children strip and report cards.** Frontend only.
4. **§2 workspace scope.** Builds on §1.

Each phase is useful on its own.

## Touch points (expected)

- Backend:
  - `src/twicc/core/models.py` (`mute_children` and its migration);
  - `src/twicc/cli/create_session/command.py` (inheritance rule, and an optional `--mute-children` flag; the MCP tool follows automatically);
  - the session payload, so the frontend can read the flag.
- Frontend:
  - new-session composer (toggle and scope picker);
  - command palette entry;
  - session view (children strip);
  - colon-block rendering (header link and folding);
  - i18n catalogs for every new string.
- Plugin: `twicc-orchestration-leader` could mention `mute_children`, so leaders stop passing the mute flag by hand. That requires a `plugin.json` version bump.

## Open questions (summary)

1. Should the kickoff block render collapsed?
2. Should the scope also offer "all projects", or only the current project and workspaces?
3. Should hiding children be a second toggle?
4. Can the children strip subscribe to a single session's direct children cheaply?
5. Should `mute_children` be editable after creation (via `update-session`), or only set at spawn?
