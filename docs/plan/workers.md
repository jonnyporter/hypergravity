# Step 5 contract: more workers

Status: draft contract for building the first part of step 5. Names follow the code as it exists today; user-facing text drafts follow [voice.md](../voice.md).

## 1. What it is for

This part lets Hypergravity run more coding agents (OpenCode, Kiro, Copilot, Grok Build, and other Agent Client Protocol programs), separate accounts for the same maker, and custom OpenAI or Anthropic HTTP endpoints whose API keys stay in the macOS Keychain. Every adapter passes a startup self-test that reports version drift in plain words, and every sub-agent stays visible under its parent step with no extra rights. External agents started outside Hypergravity can also call five scoped tools over MCP to check clashes, run chosen checks, make checkpoints, ask the person, and request a merge.

What a person can do afterward that they cannot do today: pick OpenCode, Kiro, Copilot, Grok Build, another ACP agent, a second account, or a keyed endpoint like OpenRouter in the same session picker; see all sub-agents under the step that started them; and let an outside agent ask Hypergravity for clashes, checks, checkpoints, answers, or a merge approval without weakening safety.

## 2. What one sees

No new place is added to the first screen. Agents appear in three existing surfaces: a compact **Agents** section in **This Mac** (`MacView` / `MacScreen`), the full management page in **Settings, Agents** (`SettingsPage.agents` on Mac, read-only `AgentDetailSheet` on iPhone), and the chooser (`ModelChooser` on the Mac, `ModelChooserSheet` on the iPhone, one list of choices behind both). Sub-agents appear inline inside `ConversationView` / `ChatScreen` under the step that started them.

### Mac (window 1,100 pt wide)

Left sidebar (260 pt) and right main column (840 pt, content centered at `maxWidth: 560` inside `MacOverview`).

```text
+-----------------------+--------------------------------------------------------------+
|  Hypergravity    (+)  |  This Mac                                                    |
|                       |                                                              |
|  (ring) This Mac      |                       ( black hole )                         |
|         Qwen3 14B     |          Model 8.4 GB    Apps 12.1 GB    Free 15.5 GB        |
|         15.5 GB free  |                                                              |
|                       |  Models on your Mac                        Get a model       |
|  Needs you            |  ----------------------------------------------------------  |
|  ● Fix router clash   |  ● Qwen3 14B                         Loaded           8.4 GB |
|    Main changed...    |                                                              |
|                       |  Agents                                   Manage agents      |
|  Ready                |  ----------------------------------------------------------  |
|  ○ Update docs        |  Claude Code                                  Ready, Max     |
|    2 files changed    |  24% of 5 hours used, resets at 4:00 PM                      |
|                       |  ----------------------------------------------------------  |
|  Working              |  Claude Code, Work                          Ready, Team      |
|  ◐ Port tests         |  ----------------------------------------------------------  |
|                       |  Codex                        Ready, Plus, from ChatGPT app  |
|  Done                 |  84% of the week used, resets Monday                         |
|  ✓ Fix typo           |  ----------------------------------------------------------  |
|                       |  OpenCode                                       Checking     |
|                       |  ----------------------------------------------------------  |
|                       |  OpenRouter                            Custom, key saved     |
|                       |  ----------------------------------------------------------  |
|                       |  Grok Build                               Not installed      |
|                       |  Grok Build isn’t installed on your Mac.      [Open website] |
|  Search   Pair phone  |                                                              |
+-----------------------+--------------------------------------------------------------+
```

**Settings, Agents** (`SettingsView`, `AgentsPage`, 780 x 560 pt) stacks four rule-separated sections: **Installed agents** (each row with `AgentSetup`, account list, and update command when out of date), **Custom ACP agents** (**Add ACP agent**), **Custom endpoints** (**Add endpoint**, Keychain-backed key field, model list), and **External agents** (toggle and copyable `hyg mcp` setup). Who does the work is chosen elsewhere, see **The chooser**.

### iPhone (393 pt wide)

Inside `MacScreen`, below `ModelList`, scrolling vertically within `Space.side` (20 pt) margins (no filled button on this screen; tapping an agent row opens `AgentDetailSheet`):

```text
+-----------------------------------+
| <  Your Mac           Same Wi-Fi  |
|                                   |
|           ( black hole )          |
|    Model 8.4 GB   Apps 12.1 GB    |
|                                   |
| Models on your Mac                |
| --------------------------------- |
| ● Qwen3 14B                8.4 GB |
|                                   |
| Agents                            |
| --------------------------------- |
| Claude Code            Ready, Max |
| 24% of 5 hours used, resets 4 PM  |
| --------------------------------- |
| Codex                 Ready, Plus |
| 84% of the week used, resets Mon  |
| --------------------------------- |
| OpenCode          Not signed in   |
| OpenCode isn’t signed in.      >  |
| --------------------------------- |
| OpenRouter      Custom, key saved |
| --------------------------------- |
| Manage accounts, endpoints, and   |
| external agents on your Mac.      |
+-----------------------------------+
```

Sub-agent steps inside a conversation render folded beneath their parent tool row with thin vertical rule indentation (`2 other agents, 7 steps` expands to each agent’s title, status mark, and ordered tool calls).

### The chooser

One place for every choice of an agent or a model: message boxes, comparisons, parts of a plan, rules, the menu bar. Everything in it stands on one level.

- **Who** (left on the Mac, a row on top on the iPhone): Recent, every agent that can work with a ring for what is left of its plan, This Mac with a ring for memory, then those that need something first, with the one word that helps.
- **Which model** (the list): the chosen one is in view when it opens. Older versions stand behind one line. Models of this Mac say how they stand in memory and how large they are.
- **How hard it thinks, Fast, how much it keeps in mind** (at the bottom): only what the chosen model has.
- **Search** goes through all of them at once. Arrow keys, Return, Tab and Escape do the rest on the Mac.

A click chooses and the chooser stays, so that the level can follow. Decisions are in `ModelChoices` and `ModelChooserState` (`shared/Design/ModelChoices.swift`), tested in `ModelChoicesTests` and `ChooserFieldTests`. `ChooserButton` and `ChooserField` put it into a form, `ChooserSource` is what a screen has to hand over.

### Parts, top to bottom

| Part | Shows | Source (route and field) | `shared/Design` part |
| --- | --- | --- | --- |
| Header and black hole | Mac name, memory ring, legend | `GET /api/status` (existing) | `HoleOfThisMac` / `MemoryHole`, `TypeStyle.brand` stays on app name only |
| Models section | Local models and folders | `GET /api/models` (existing) | `MacLabel` / `SectionLabel`, `Rule()`, `ModelListRow` / `ModelList` |
| Agents heading | `Agents`, quiet `Manage agents` on Mac | Static (`Copy.Agents`) | `MacLabel` / `SectionLabel`, `MacQuietStyle` |
| Agent row | Name, optional account label, standing (`plan`, `found_in`), usage, update note, `notes` | `GET /api/agents` (`agents[]`: `name`, `label`, `state`, `plan`, `found_in`, `usage`, `notes`, `update_command`) | `Rule()`, `MacRowText` / `RowText`, `ChoiceMark` (in picker) |
| Agent setup block | Problem sentence, sign-in link/code, terminal command, one action | `agents[].detail`, `command`, `install`, `sign_in`, `sign_in_on` | `AgentSetup`, `PillButtonStyle` / `MacPillStyle` (outlined when multiple rows share a page) |
| Endpoint row | Name, protocol (`OpenAI` or `Anthropic`), `key saved` or `key missing`, base URL host | `GET /api/agents` (`kind == "api"`, `has_key`, `base_url`) | `Rule()`, `MacRowText` / `RowText` |
| External agents section (Settings only) | `Off` or `On, 5 tools`, toggle, copy setup, reset access key | `GET /api/agents/mcp` (`enabled`, `connected_clients`) | `SwitchRow` / `MacSwitchStyle`, `Rule()` |
| Sub-agent timeline | Folded count under parent step; expanded ordered rows | `GET /api/sessions/{id}` and WS (`tool_call.parent_call_id`, `helper_name`, `status`) | `Rule()`, `StatusMark`, `RowText` / `MacRowText` (`Steps.swift`, `Timeline.swift`) |

Visual rules: near black (`HG.background`), serif (`TypeStyle.brand`) for `"Hypergravity"` only, one filled `HG.accent` button per screen, `Rule()` dividers instead of boxes, no cards, no decorative icons, no badges, no emoji.

## 3. Every state

| State | Shown | Button |
| --- | --- | --- |
| Nothing there yet | Built-in rows with `Not installed` or `Add an account or endpoint to start.` | `Open website` (if missing) or `Add endpoint` (Mac Settings) |
| Still looking | Existing rows keep their last state; new probes show `Checking status` | None |
| Helper not reachable | Mac: `HelperNotice` replaces content. iPhone: `OutOfReach` screen | Mac: none (auto-retry). iPhone: `Try again` (or pair button) |
| One | Single agent or endpoint row with its standing, usage, and models | `Sign in` / `Copy command` / `Open website` only if not ready |
| Many (200) | `LazyVStack` on Mac and iPhone; picker switches from `SegmentRow` to grouped list with search field; `GET /api/agents` returns cached state; probes cap at 4 concurrent via semaphore | None on list; search clear |
| Error | `ProblemLine` (Mac) or `ProblemText` (iPhone) with exact helper `detail` and what stayed safe | `Dismiss` (or `Try again` for failed sign-in) |
| Very long name | Single-line tail truncation on row title in picker; wraps up to 2 lines in Settings; `help()` tooltip on Mac shows full name | Same as row |
| Large text | Rows expand vertically; `ButtonPair` stacks buttons; `SwitchRow` wraps label; picker sheet/popover keeps scroll | Same as row |
| Phone not on same network | Works unchanged over Tailscale or Relay for `GET /api/agents`, device-code sign-in, picking, and answering MCP requests; Mac-only routes stay disabled with a quiet note | `Sign in` only when `sign_in_on` contains `phone` |

## 4. Actions, keys, and tap budget

Nothing starts, installs, updates, removes, writes to Keychain, or merges without an explicit person action.

| Control / Key | Effect | While under way | On failure |
| --- | --- | --- | --- |
| `Manage agents` (Mac) | Opens `SettingsView` at `SettingsPage.agents` | Immediate | N/A |
| `Sign in` | `POST /api/agents/{id}/sign-in` (`on: "mac"` or `"phone"`) | Row disabled, shows `Requesting ...` then page or code with `Cancel` | 409 `detail` shown inline; `sign_in.state == "failed"` keeps `Sign in` |
| `Copy command` | Copies sign-in (with account env prefix) or update command; never contains keys | Label reads `Copied` for 2 s | N/A |
| `Open website` | Opens `install.page` (verified `https://` only) | Hands off to browser | Button hidden if URL invalid |
| `Cancel` / `Dismiss` | `DELETE /api/agents/{id}/sign-in` | Row disabled until response | Error shown inline |
| `Add account` (Mac) | Sheet: maker, label -> `POST /api/agents/accounts` | Sheet disabled, `Adding account` | 400/409 `detail`, sheet stays open |
| `Remove account` (Mac) | Confirmation dialog -> `DELETE /api/agents/accounts/{id}` | Cancels active sign-in; refuses 409 if session runs | 409 `detail`; account stays |
| `Add ACP agent` (Mac) | Sheet: name, command path, args -> `POST /api/agents/acp` | Runs same probe in temp dir (`--version` optional) before saving | 400/409 with probe reason; nothing saved |
| `Add endpoint` (Mac) | Sheet: name, protocol, URL, model, key -> `POST /api/agents/endpoints` | Writes key to Keychain only; optional `Test connection` button | 400/409 scrubbed error (key never echoed) |
| `Remove endpoint` (Mac) | Confirmation dialog -> `DELETE /api/agents/endpoints/{id}` | Cancels active probe, deletes DB row and Keychain entry | 409 while active session uses it |
| `Test connection` (Mac) | `POST /api/agents/endpoints/{id}/test` | Shows `Checking connection` | Scrubbed HTTP status/reason without key |
| `External agents` toggle (Mac) | `PATCH /api/agents/mcp` (`enabled`) | Switch disabled briefly | Reverts switch and shows error |
| `Reset access key` (Mac) | `POST /api/agents/mcp/rotate` | Button disabled briefly | Error shown inline; old key stays |
| Sub-agent row tap / Space | Expands or collapses that sub-agent’s timeline | Immediate | N/A |
| `Escape` / `Enter` in picker | `Escape` closes sheet, popover, or search; `Enter` selects highlighted entry | Immediate | Disabled while `isWorking` on different agent |

Tap budget check against `README.md`: seeing what needs you (0 taps), knowing whether it works (0 taps), saying yes/no (1 tap), switching agent (2 taps: open picker, choose agent/model), expanding a sub-agent (1 tap). No existing job gets an extra tap.

## 5. Data

### Existing routes reused

- `GET /api/agents?again=&in_view=` (paired phone or Mac): returns cached `AgentInfo` list; `in_view=true` polls every 2 s only while Agents or the picker is visible.
- `POST /api/agents/{id}/sign-in` and `DELETE /api/agents/{id}/sign-in` (paired phone or Mac).
- `GET /api/sessions`, `GET /api/sessions/{id}`, `POST /api/sessions`, `PATCH /api/sessions/{id}`: relax `AgentID` / `AgentId` from fixed `Literal[...]` to validated string ID `^[a-z0-9][a-z0-9_:-]{0,63}$` verified against `AgentCatalog`. `db.set_agent_ref` must stop interpolating unquoted `agent_id` into `'$.' || ?` (SQLite rejects `:` and `-`); read `agent_refs_json`, assign `refs[agent_id] = {"ref": ref, "seen": seen}`, and write `json.dumps(refs)` inside `BEGIN IMMEDIATE`.
- `GET /api/pending`: adds `external_requests` listing open `external_mcp_requests` rows for Mac and iPhone Needs you queues.

### Extended `AgentInfo` fields (additive)

Existing fields stay unchanged (`id`, `name`, `state`, `detail`, `command`, `install`, `sign_in_on`, `sign_in`, `version`, `found_in`, `plan`, `models`, `default_model`, `usage`, `notes`). New optional fields: `kind` (`"builtin" | "account" | "acp" | "api"`, default `"builtin"`), `parent_id` (`str | None`), `label` (`str | None`), `protocol` (`"openai" | "anthropic" | None`), `base_url` (`str | None`, sanitized scheme/host/port/path without credentials/query/fragment), `has_key` (`bool`, default `false`), `update_command` (`str | None`), `supports_helpers` (`bool`, default `false`).

```json
{
  "id": "api:openrouter",
  "name": "OpenRouter",
  "kind": "api",
  "state": "ready",
  "protocol": "openai",
  "base_url": "https://openrouter.ai/api/v1",
  "has_key": true,
  "default_model": "anthropic/claude-sonnet-4",
  "models": [{"id": "anthropic/claude-sonnet-4", "name": "Claude Sonnet 4", "efforts": []}],
  "notes": []
}
```

### New routes

Register literal routes (`/accounts`, `/acp`, `/endpoints`, `/mcp`) before `/api/agents/{id}/sign-in`. Pass `require_this_mac` into `register_agent_routes(app, require_auth, require_this_mac)` from `main.py`.

| Route | Auth | Request / Response |
| --- | --- | --- |
| `POST /api/agents/accounts` | `require_this_mac` | `{"kind": "claude", "label": "Work"}` -> `AgentInfo` (201). Creates colon-free dir mode `0700` under `get_config_path().parent / "accounts" / <slug-or-uuid>`. |
| `DELETE /api/agents/accounts/{id}` | `require_this_mac` | `{"deleted": true, "env_dir": "..."}`. Cancels active sign-in; 409 if session runs. Leaves sign-in folder on disk. |
| `POST /api/agents/acp` | `require_this_mac` | `{"name": "My ACP", "command": "/opt/homebrew/bin/my-acp", "args": ["acp"]}` -> `AgentInfo` (201). Runs the same ACP probe in a temp dir (`--version` optional) before saving. |
| `DELETE /api/agents/acp/{id}` | `require_this_mac` | `{"deleted": true}`. Cancels active sign-in; 409 if running. |
| `POST /api/agents/endpoints` | `require_this_mac`, `no-store` | `{"name", "protocol", "base_url", "default_model", "extra_models": [], "api_key": "..."}` (`api_key` uses `Field(repr=False)`). Returns `AgentInfo` (201, `has_key: true`). Reuses global `RequestValidationError` handler from `files/api.py`. |
| `PATCH /api/agents/endpoints/{id}` | `require_this_mac`, `no-store` | Partial update with `clear_key: bool = False`. Omitting `api_key` keeps the saved key; `api_key: ""` returns 400 (`Enter an API key, or leave the field unchanged to keep the saved key.`). |
| `DELETE /api/agents/endpoints/{id}` | `require_this_mac` | `{"deleted": true}`. Deletes DB row and Keychain entry. 409 if running. |
| `POST /api/agents/endpoints/{id}/test` | `require_this_mac` | `{"ok": true, "models": [...], "detail": null}` or `{"ok": false, "detail": "..."}` (scrubbed, `follow_redirects=False`). |
| `GET /api/agents/mcp` | `require_auth` | `{"enabled": false, "port": null, "connected_clients": 0, "tools": ["check_clash", "run_checks", "make_checkpoint", "ask_person", "bring_in"]}`. |
| `PATCH /api/agents/mcp` | `require_this_mac`, `no-store` | `{"enabled": true}` -> persists in `mcp_settings`, starts/stops listener, returns `GET` shape plus `config_snippet` invoking `hyg mcp` (never embeds admin `config.json` token). |
| `POST /api/agents/mcp/rotate` | `require_this_mac`, `no-store` | Rotates `<config_dir>/mcp-token` (mode `0600`). |
| `POST /api/agents/mcp/requests/{id}` | `require_auth` | `{"decision": "approve" | "reject"}` for `bring_in`, or `{"answer": "..."}` for `ask_person`. Wakes the waiting MCP call; `bring_in` invokes `WorkLander.start` only on `"approve"`. |

### SQLite tables (`server/hypergravity_server/db.py`)

- `agent_accounts(id TEXT PRIMARY KEY, kind TEXT NOT NULL, label TEXT NOT NULL, env_dir TEXT NOT NULL, created_at TEXT NOT NULL)`
- `agent_acp(id TEXT PRIMARY KEY, name TEXT NOT NULL, command TEXT NOT NULL, args_json TEXT NOT NULL, created_at TEXT NOT NULL)`
- `agent_endpoints(id TEXT PRIMARY KEY, name TEXT NOT NULL, protocol TEXT NOT NULL, base_url TEXT NOT NULL, default_model TEXT NOT NULL, extra_models_json TEXT NOT NULL, keychain_ref TEXT NOT NULL, created_at TEXT NOT NULL)` (no secret column).
- `mcp_settings(id INTEGER PRIMARY KEY CHECK (id = 1), enabled INTEGER NOT NULL DEFAULT 0)`
- `external_mcp_requests(id TEXT PRIMARY KEY, project_path TEXT NOT NULL, session_id TEXT, kind TEXT NOT NULL, prompt TEXT NOT NULL, options_json TEXT NOT NULL, message TEXT, status TEXT NOT NULL, answer TEXT, created_at TEXT NOT NULL, resolved_at TEXT)` (no FK on `sessions`, so `ask_person` works without creating synthetic sessions).

### Adapters, self-test, accounts, Keychain, endpoints, sub-agents, and MCP

- **Adapters** (`agents/adapters.py`): thin specs on `AcpAgent`: `opencode` (`opencode acp`, update `opencode upgrade`, sign-in `opencode auth login`, XDG env), `kiro` (`kiro-cli acp`, update `kiro-cli update`, sign-in `kiro-cli login`, XDG env), `copilot` (`copilot --acp --stdio`, update `npm update -g @github/copilot`, sign-in `copilot login`, XDG env), `grok` (`grok acp`, update/sign-in TBD in section 8). Auto-discovery checks only allowlisted binaries on `search_path()` plus `agent_acp` rows; unknown `PATH` executables are never run.
- **Self-test and concurrency** (`agents/checks.py`, `catalog.py`): extend `_OLDEST`, `_TRIED`, and `_CHECKS`. Built-in ACP adapters share `_check_acp(info, place, env, argv)` in a temp directory (`--version`, ACP v1, `session/new`); custom ACP treats `--version` as optional and uses the same probe for both `POST /api/agents/acp` and `GET /api/agents`. Version >= `_TRIED` missing a part reports `problem` with `words.no_longer_has`; unparseable output reports `words.answers_differently`. `AgentCatalog` bounds concurrent probes with `asyncio.Semaphore(4)`, cancels active sign-ins in `DELETE`, and uses `.get(id)` in `recheck`, `_checked`, `sign_in`, and `stop_signing_in` (raising plain `AgentProblem` if deleted).
- **Accounts**: `claude` uses `CLAUDE_CONFIG_DIR`, `codex` uses `CODEX_HOME`, XDG CLIs use `XDG_CONFIG_HOME`, `XDG_DATA_HOME`, `XDG_STATE_HOME`. `env_dir` is always colon-free (UUID or sanitized slug). `_signed_out`, `setup.py`, and `catalog.sign_in` resolve `SIGN_IN`, `INSTALL`, and `WAYS` by `parent_id`, pass the account's isolated env into `_check` and `SignIns.start`, and prepend shell-quoted env assignment to `info.command` (so copying it never overwrites the default login). For account subprocesses, `programs.surroundings` unconditionally strips `CLAUDE_CONFIG_DIR`, `CODEX_HOME`, `XDG_CONFIG_HOME`, `XDG_DATA_HOME`, `XDG_STATE_HOME`, and maker key vars (`ANTHROPIC_`, `OPENAI_`, `CLAUDE`, `CODEX_`, `MCP_`).
- **Keychain and URL validation** (`agents/keychain.py`, `agents/endpoint_url.py`): `KeychainStore` binds macOS `Security.framework` via `ctypes` (service `net.oovra.hypergravity.endpoints`, `HYPERGRAVITY_KEYCHAIN=memory` for tests). `validate_endpoint_url` allows path prefixes (such as `/api/v1`), requires `https://` unless loopback, rejects credentials/query/fragment without echoing `raw` in errors, and strips trailing `/v1` before appending `/v1/chat/completions` or `/v1/messages`.
- **HTTP endpoint driver** (`agents/remote_api.py`): stateless APIs cannot rely on `catching_up(before, seen)` inside `run_agent`. Extract a shared tool/approval loop helper from `agent.py` (or route `kind == "api"` sessions through it), reading full history from `runner.db.list_messages` on each prompt with `files/rules.py` instructions. Always send keys with `follow_redirects=False` and scrub loaded Keychain key values directly in `remote_api.py` and `/test` (do not rely on `Nets`, which only scans `.env` files on disk).
- **Visible sub-agents**: add optional `parent_call_id: str | None = None` and `helper_name: str | None = None` to `ToolCallItem` (`models.py`, `ProtocolModels.swift`). In `claude_code.py` and `codex.py`, forward only child tool-use/tool-result calls (and Codex `outputDelta`) tagged with `parent_call_id`; keep suppressing child prose, thoughts, plans, and `turn/completed`. Key Claude `_drafts` by `(parent_tool_use_id, index)`. Maintain a `child_thread_id -> parent_call_id` map in Codex so child turns never trigger `_complete`. Child steps enforce parent `agent_mode`, `sandbox_policy`, `disallowedTools`, and `turn.may(...)`; stopping the parent kills its process group (`AgentProcess.stop`) and marks open child steps rejected (`turn.settle`).
- **External MCP server** (`agents/external_mcp.py`, reusing `bridge.py`): loopback listener started when `mcp_settings.enabled == 1`. Stores `mcp-token` and discovery file `mcp.json` (`{"port": <int>}`, both mode `0600`) in `get_config_path().parent` (honoring `HYPERGRAVITY_CONFIG`). `claude_code.py` adds both `mcp-token` and `mcp.json` to `permissions.deny` and `sandbox.filesystem.denyRead`, and the MCP listener checks `Callers` so Hypergravity's own child agents cannot call it. `hyg mcp` (owned by `w5`; `t5` uses `hyg tools servers` for outbound MCP servers) reads `mcp.json` and `mcp-token` to bridge stdio MCP clients; `hyg mcp --skill` prints instructions. Five tools: `check_clash(path, other=None)`, `run_checks(path, check=None)` (chosen checks only, else `CHOOSE_IN_A_TERMINAL`), `make_checkpoint(path, label)` (engine `save`), `ask_person(path, question, options=[])` (writes `external_mcp_requests`), `bring_in(path, message=None)` (requires an existing session/copy for `path`; writes `external_mcp_requests` and calls `WorkLander.start` only after approval). Non-project paths return 403.

### Older helper behavior

- Missing new fields on `AgentInfo` default to `kind = "builtin"`, `has_key = false`, `supports_helpers = false`, `parent_id/label/protocol/base_url/update_command = nil`.
- `404` on `/api/agents/accounts`, `/api/agents/acp`, `/api/agents/endpoints`, or `/api/agents/mcp` hides Mac management controls and shows the older-helper note.
- `ToolCallItem` without `parent_call_id` / `helper_name` renders as a flat step as today.

## 6. Words (drafts)

All strings follow [voice.md](../voice.md) (no `token`, `server`, `helpers`, em dashes, or exclamation marks).

| Place | Draft text |
| --- | --- |
| Agents heading | `Agents` |
| Mac manage link | `Manage agents` |
| Mac-only note on iPhone | `Manage accounts, endpoints, and external agents on your Mac.` |
| Account row label | `Work` (shown after agent name with comma: `Claude Code, Work`) |
| Add account button / heading | `Add account` / `Add another account` |
| Add account note | `Each account keeps its own sign-in folder. Hypergravity never reads your password or login.` |
| Account unsupported note | `This agent doesn’t support separate sign-in folders yet.` |
| Remove account question / button | `Remove Claude Code, Work? Sessions stay, and its sign-in folder stays on disk.` / `Remove` |
| Custom ACP heading / button | `Custom ACP agents` / `Add ACP agent` |
| ACP probe note | `Hypergravity runs the program once to verify ACP version 1 before saving it.` |
| ACP probe failed | `Couldn’t verify ACP version 1. Check the command path and try again.` |
| Custom endpoints heading / button | `Custom endpoints` / `Add endpoint` |
| Endpoint key saved / missing | `Custom, key saved` / `Custom, key missing` |
| Endpoint key note | `API keys stay in your Mac’s Keychain. Hypergravity never shows, logs, or passes them to other agents.` |
| Endpoint URL error | `Endpoint address must use https:// unless it’s on this Mac.` |
| Test connection / testing / failed | `Test connection` / `Checking connection` / `Couldn’t reach endpoint: {reason}. Key stays saved.` |
| Remove endpoint question | `Remove OpenRouter? Its API key is removed from Keychain. Sessions stay.` |
| External agents heading | `External agents` |
| External agents off note | `Let other agents ask Hypergravity about clashes, checks, checkpoints, questions, and merges over MCP.` |
| External agents on note | `Accepting MCP requests on this Mac using a separate access key. Merges always wait for your approval.` |
| Copy setup / reset key buttons | `Copy setup` / `Reset access key` |
| Out-of-date note | `{name} {version} is older than recommended. Run \`{command}\` in Terminal to update.` |
| Sub-agent folded count | `2 other agents, 7 steps` (singular: `1 other agent, 1 step`) |
| Sub-agent stopped note | `Stopped with parent step` |
| Picker search prompt / headings | `Search agents or models` / `This Mac`, `Agents`, `Custom endpoints` |
| Older helper note | `Update Hypergravity on your Mac to manage accounts, endpoints, and external agents.` |
| `hyg` help line (72 chars) | `hyg mcp              connect external agents over MCP, --skill for guide` |
| MCP refusal outside project | `This folder isn’t one of your projects.` |
| MCP merge approval line | `Waiting to merge {branch} for an external agent` |
| Running session delete block | `Stop the running session before removing this agent.` |
| Empty endpoint key error | `Enter an API key, or leave the field unchanged to keep the saved key.` |

## 7. Pieces to build

Each piece fits in one sitting (<= 600 lines with tests). Short plan name: `w5`.

| # | Title | After | Files | Done when | Tests |
| --- | --- | --- | --- | --- | --- |
| 1 | Adapter registry and built-in ACP agents | none | `server/hypergravity_server/agents/adapters.py` (new), `server/hypergravity_server/agents/checks.py`, `server/hypergravity_server/agents/catalog.py`, `server/hypergravity_server/agents/programs.py`, `server/hypergravity_server/agents/setup.py`, `server/hypergravity_server/agents_api.py`, `server/hypergravity_server/models.py`, `server/tests/support/fake_agents.py`, `server/tests/test_agent_adapters.py` (new) | `opencode`, `kiro`, `copilot`, and `grok` auto-discover from `HYPERGRAVITY_AGENTS_IN`, probe via ACP v1, emit `no_longer_has` or `answers_differently` on drift, and `AgentID` accepts validated catalog IDs | `server/tests/test_agent_adapters.py` |
| 2 | Keychain helper and endpoint URL validator | none | `server/hypergravity_server/agents/keychain.py` (new), `server/hypergravity_server/agents/endpoint_url.py` (new), `server/tests/test_endpoint_security.py` (new) | `KeychainStore` binds `Security.framework` via `ctypes` (`HYPERGRAVITY_KEYCHAIN=memory` in tests); `validate_endpoint_url` allows path prefixes, rejects creds, query, and fragment without echoing `raw`, and normalizes `/v1` | `server/tests/test_endpoint_security.py` |
| 3 | Shared Swift models and picker logic | s4-8 | `shared/Models/Agents.swift`, `shared/Models/ProtocolModels.swift`, `shared/Design/Copy.swift`, `tests/Tests/SharedTests/WorkersTests.swift` (new) | `AgentInfo` decodes additive fields with older-helper defaults; `WorkerPickerModel` handles grouping, search, and 200 items (`<= 4` segments, `> 4` list, `> 6` search); `ToolCallItem` decodes `parent_call_id` and `helper_name` (`l5` uses `LimitsTests.swift`) | `tests/Tests/SharedTests/WorkersTests.swift` |
| 4 | Visible sub-agents (Python) | w5-1 | `server/hypergravity_server/models.py`, `server/hypergravity_server/agents/turn.py`, `server/hypergravity_server/agents/claude_code.py`, `server/hypergravity_server/agents/codex.py`, `server/tests/test_agent_helpers.py` (new) | Only child tool calls (and Codex `outputDelta`) emit with `parent_call_id`; child prose, thoughts, plans, and `turn/completed` stay suppressed; Claude `_drafts` keys on `(parent_tool_use_id, index)`; Codex maps `child_thread_id -> parent_call_id`; parent mode, approvals, and stop apply to children | `server/tests/test_agent_helpers.py` |
| 5 | Custom HTTP endpoint driver | w5-2, s4-6 | `server/hypergravity_server/agents/remote_api.py` (new), `server/hypergravity_server/agent.py`, `server/hypergravity_server/agents/run.py`, `server/tests/test_remote_endpoints.py` (new) | `kind == "api"` reads full `runner.db.list_messages` history via shared tool and approval loop extracted from `agent.py`, uses `follow_redirects=False`, and scrubs Keychain key values directly in responses and errors | `server/tests/test_remote_endpoints.py` |
| 6 | Transcript sub-agent timeline | w5-3 | `shared/Transcript/Steps.swift`, `shared/Transcript/Timeline.swift`, `tests/Tests/SharedTests/HelperStepsTests.swift` (new) | Folding runs before `isLook` coalescing and across `TranscriptActivity` boundaries so child read-only calls stay under their spawning `helper` row with accurate counts (`2 other agents, 7 steps`) | `tests/Tests/SharedTests/HelperStepsTests.swift` |
| 7a | Account isolation, catalog probes, and DB | w5-5 | `server/hypergravity_server/db.py`, `server/hypergravity_server/agents/catalog.py`, `server/hypergravity_server/agents/checks.py`, `server/hypergravity_server/agents/setup.py`, `server/hypergravity_server/agents/programs.py`, `server/tests/test_agent_accounts.py` (new) | `db.set_agent_ref` handles `:` and `-` safely inside `BEGIN IMMEDIATE`; `agent_accounts`, `agent_acp`, and `agent_endpoints` persist; account dirs are colon-free mode `0700`; `SIGN_IN`, `INSTALL`, and `WAYS` resolve by `parent_id` with shell-quoted env prefix in `command`; `surroundings` unconditionally strips account and maker env vars; `catalog` uses `.get(id)` and `asyncio.Semaphore(4)` | `server/tests/test_agent_accounts.py` |
| 7b | Management routes for accounts, ACP, and endpoints | w5-7a | `server/hypergravity_server/main.py`, `server/hypergravity_server/agents_api.py`, `server/hypergravity_server/words.py`, `server/tests/test_agent_management.py` (new) | `main.py` passes `require_this_mac` to `register_agent_routes`; literal routes precede `{id}`; `clear_key` replaces `api_key: ""` (400); `DELETE` cancels active sign-ins; `POST /api/agents/acp` matches `_check_acp` (`--version` optional, temp cwd) | `server/tests/test_agent_management.py` |
| 8a | External MCP server and routes | w5-7b | `server/hypergravity_server/agents/external_mcp.py` (new), `server/hypergravity_server/agents/bridge.py`, `server/hypergravity_server/agents/claude_code.py`, `server/hypergravity_server/db.py`, `server/hypergravity_server/work_keeper.py`, `server/hypergravity_server/work_steps.py`, `server/hypergravity_server/local_api.py`, `server/hypergravity_server/agents_api.py`, `server/tests/test_external_mcp.py` (new) | `mcp_settings` and `external_mcp_requests` persist; `mcp-token` and `mcp.json` live in `get_config_path().parent` (mode `0600`) and are denied in `claude_code.py`; MCP listener enforces `Callers`; `GET /api/pending` exposes `external_requests`; `POST /api/agents/mcp/requests/{id}` resolves `ask_person` and `bring_in` | `server/tests/test_external_mcp.py` |
| 8b | `hyg mcp` and catalog IDs in `hyg` | w5-8a | `server/hypergravity_server/hyg/mcp.py` (new), `server/hypergravity_server/hyg/commands.py`, `server/hypergravity_server/hyg/__main__.py`, `server/tests/test_hyg_mcp.py` (new) | `hyg mcp` bridges stdio MCP clients using `mcp.json` and `mcp-token` (`--skill` prints instructions); `hyg -a` and `hyg agents sign-in` accept catalog IDs | `server/tests/test_hyg_mcp.py` |
| 9 | Mac views | w5-3, w5-7b | `mac/Hypergravity/Model/AppModel.swift`, `mac/Hypergravity/Views/MacView.swift`, `mac/Hypergravity/Views/SettingsView.swift`, `mac/Hypergravity/Views/WorkerChoice.swift`, `shared/Design/Copy.swift` | `MacOverview` shows compact Agents section (no MCP row), `AgentsPage` handles accounts, ACP, endpoints (with `clear_key`), and External agents MCP toggle, and `WorkerChoice` switches cleanly past 4 entries | `tests/Tests/SharedTests/WorkersTests.swift` |
| 10 | iPhone views | w5-3, w5-7b, s4-10 | `ios/Hypergravity/App/AppState.swift`, `ios/Hypergravity/App/Navigator.swift`, `ios/Hypergravity/Views/MacScreen.swift`, `ios/Hypergravity/Views/WorkerPicker.swift`, `ios/Hypergravity/Views/AgentDetailSheet.swift` (new), `shared/Design/Copy.swift` | `MacScreen` lists agents with Mac-only note (no filled button), tapping opens `AgentDetailSheet` with `AgentSetup` for phone sign-in, `WorkerPicker` switches cleanly past 4 entries, and off-LAN Relay behaves identically | `tests/Tests/SharedTests/WorkersTests.swift` |

## 8. Left out on purpose, and what is not certain

**Left out on purpose** (later slices of step 5 or later steps):
- Usage pacing, automatic limit handoff, loop/disk stops, per-project agent track records, races, and splitting large plans across parallel sessions (`hyg workers`).
- Unified MCP and skill manager for all agents (and web search for local models).
- Key-in-pasted-text detection, 1Password integration, `hyg doctor`, and automatic DB compaction.
- Background network polling for maker release versions (updates remain manual via `update_command`).
- Automatic account switching on quota exhaustion, and a separate sidebar tab for Agents (violates plan rule 6).

**Not certain (verify against real CLIs before implementing pieces 1 and 7):**
- Exact binary name, ACP subcommand, update command, and profile-isolation env vars for **Grok Build**, **Kiro**, **OpenCode**, and **GitHub Copilot** (especially whether each respects `XDG_CONFIG_HOME` / `XDG_DATA_HOME` for auth, and whether `grok` ships native ACP).
- Whether **Antigravity** (`agy`) supports an isolated account directory without copying login files; if not, keep `Add account` disabled for `antigravity`.
- Whether **Pi**, **Muse Code**, and **fx** (mentioned in `capabilities.md`) expose ACP v1 flags; add them as rows in `adapters.py` only once confirmed, otherwise users can add them via Custom ACP.
- Whether `DELETE /api/agents/accounts/{id}` should leave the isolated maker directory on disk (safer default above) or move it to Trash on request.
