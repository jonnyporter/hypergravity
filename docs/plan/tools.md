# Web, tools, and skills

This contract specifies the second part of Step 5 in [the design notes](../contracts.md): web reading and search for models on this Mac, shared MCP servers, and shared skills inside This Mac. It aligns with the feature list, [engine.md](engine.md), [files-contract.md](files-contract.md), [models.md](models.md), [agents.md](agents.md), and [voice.md](../voice.md).

## 1. What it is for

Hypergravity gives models on this Mac, Claude Code, Codex, and Antigravity one place for web access, MCP tool servers, and `SKILL.md` skills so a person configures each once instead of inside four tools. External text is treated as untrusted data: after a session reads a web page or external tool output, Hypergravity asks again before running new commands or sending data, even in Auto mode. Only tool and skill names with one short line enter the start of a local model’s conversation, keeping the prompt prefix stable so turns stay fast.

Today a person cannot let a model on this Mac read or search the web, cannot register an MCP server once for all agents, cannot browse or restrict skills across Claude Code, Codex, and Antigravity folders, and cannot see what outside text caused a session to pause for re-approval.

## 2. What one sees

No fifth top-level place is added (Rule 1). `Tools` lives inside `This Mac` (`WindowModel.MacPage.tools`, `.toolServer(String)`, `.skill(String)`) on Mac and `Your Mac` (`Route.tools`, `.toolServer(String)`, `.skill(String)`) on iPhone, opened by one row under models showing `Web off, 2 servers, 4 skills`.

### Mac (window 1,100 pt wide)

Sidebar is 270 pt (`WindowSpace.sidebar(in: 1100)`); main area is 829 pt with a 640 pt centered column. Newsreader serif appears only on `Hypergravity` in the sidebar.

```
┌───────────────────────────┬────────────────────────────────────────────────────────┐
│                           │ < This Mac   Tools                      [ Add server ] │
│ Hypergravity        ( + ) ├────────────────────────────────────────────────────────┤
│                           │                                                        │
│ (O) This Mac              │ Search servers and skills                              │
│     Qwen3 30B             │ ────────────────────────────────────────────────────── │
│     14.2 of 36 GB free    │ Web                                                    │
│                           │ Web search and reading                         ( o   ) │
│ Needs you                 │ Off until turned on. Models on this Mac send only your │
│ * Fix checkout bug   2:14 │ search words or exact URL. Ask mode stays read-only.   │
│   After reading docs.rs…  │ ────────────────────────────────────────────────────── │
│                           │ Provider                       DuckDuckGo, change      │
│ Ready                     │ Allowed domains                None yet, edit          │
│ o Add retry tests    1:08 │                                                        │
│                           │ MCP servers                                  3 active  │
│ Working                   │ ────────────────────────────────────────────────────── │
│ ~ Update importer    0:42 │ o Linear               Ready, 6 tools, global        > │
│                           │ x GitHub               Sign-in needed, 12 tools      > │
│ Done                      │   Postgres             Off, local command, harbor    > │
│   Fix typo           Dec  │ ────────────────────────────────────────────────────── │
│                           │                                                        │
│                           │ Skills                                 4 on, 1 hidden  │
│                           │ ────────────────────────────────────────────────────── │
│                           │   swift-checks         2 scripts, project            > │
│                           │   api-review           0 scripts, Claude Code        > │
│                           │   release-notes        1 script, hidden              > │
│                           │ ────────────────────────────────────────────────────── │
│ Search       Pair a phone │ Skill folders        ~/.claude/skills and 3 more, Add  │
└───────────────────────────┴────────────────────────────────────────────────────────┘
```

### iPhone (393 pt wide)

```
┌─────────────────────────────────────┐
│ <  Tools                            │
├─────────────────────────────────────┤
│ Search servers and skills           │
│ ─────────────────────────────────── │
│ Web                                 │
│ Web search and reading      ( o   ) │
│ Off until turned on. Only search    │
│ words or exact URL leave your Mac.  │
│ ─────────────────────────────────── │
│ Provider        DuckDuckGo, change  │
│                                     │
│ MCP servers               3 active  │
│ ─────────────────────────────────── │
│ o Linear                          > │
│   Ready, 6 tools, global            │
│ x GitHub                          > │
│   Sign-in needed, 12 tools          │
│   Postgres                        > │
│   Off, local command, harbor        │
│ ─────────────────────────────────── │
│                                     │
│ Skills              4 on, 1 hidden  │
│ ─────────────────────────────────── │
│   swift-checks                    > │
│   2 scripts, project                │
│   api-review                      > │
│   0 scripts, Claude Code            │
│                                     │
│ ─────────────────────────────────── │
│ [           Add server            ] │
└─────────────────────────────────────┘
```

### Parts from top to bottom

Server and skill rows open detail views reusing `TopBar` / `ScreenHead`, `Rule`, `SectionLabel`, `SwitchRow`, `MacChoiceRow` / `ChoiceRow`, `NoteBox`, and one filled button (`Sign in`, `Retry`, or `Save`). No cards, badges, decorative icons, or emoji.

| Part | Shows | Route and field | `shared/Design` part |
| --- | --- | --- | --- |
| Back and title | `This Mac` / `Tools` (`TopBar` Mac, `ScreenHead` iPhone) | Static (`Copy.Tools.title`) | `TopBar` / `ScreenHead`, `TypeStyle.macBar` / `.headline` |
| Primary action | One filled button: `Add server` (Mac top right, iPhone bottom) | Opens sheet (remote HTTPS only on phone) | `MacPillStyle(isFilled: true)` / `PillButtonStyle(.filled)` |
| Search field | Live filter across server names, URLs, skill names, descriptions | Local filter (shown when total > 6, or always on Mac) | Plain `TextField`, `Rule`, `HG.dim` |
| Web section | Label `Web`, toggle, plain explanation, provider, domain rules | `GET /api/tools` `web.enabled`, `web.provider`, `web.allowed_domains` | `SectionLabel`, `SwitchStyle` / `MacSwitchStyle`, `LinkRowLabel`, `Rule` |
| MCP servers label | `MCP servers` with trailing count (`3 active`, `1 needs sign-in`) | `servers` counts | `SectionLabel` |
| MCP server row | `StatusMark` (ready/working/failed/done), name, 1-line status + tool count + scope, `Chevron` | `servers[i]` `state`, `name`, `tool_count`, `scope`, `line` | `StatusMark`, `RowText`, `Chevron`, `Rule` |
| Server overflow | `Show all N` / `Show fewer` when > 8 servers (unless searching) | Client slice over `servers` | `QuietButtonStyle` / `MacQuietStyle` |
| Server detail | Status, auth (`Sign in` or header secret, never value), scope picker, timeout, `pid`/RSS and `Stop` for `stdio`, `Retry`, `Remove`, tool list with per-tool `Ask` / `Allow` / `Blocked` and `schema_changed` note, agent coverage | `GET /api/tools/servers/{id}` | `SegmentRow`, `ChoiceRow`, `RowText`, `NoteBox`, `PillButtonStyle(.removing)` |
| Skills label | `Skills` with trailing count (`4 on, 1 hidden`) | `skills` counts | `SectionLabel` |
| Skill row | Name, capability cue (`2 scripts`, `mentions network`), source (`project`, `Claude Code`, `Codex`, `Antigravity`, `Hypergravity`), `Chevron`; shadowed/hidden muted | `skills[i]` `name`, `script_count`, `cues`, `source`, `shadowed_by`, `is_hidden` | `RowText`, `Chevron`, `Rule` |
| Skill overflow | `Show all N` / `Show fewer` when > 8 skills (unless searching) | Client slice over `skills` | `QuietButtonStyle` / `MacQuietStyle` |
| Skill footer | Summarized roots + `Add folder` (Mac only) | `skill_folders` | `TypeStyle.macNote`, `MacQuietStyle(HG.accentText)` |
| Skill detail | Description, `Enable` switch, `Hide` switch, scope, source path, `Reveal in Finder` (Mac), declared `allowed_tools`, scripts list, static cues, unseen-character warning, read-only `SKILL.md` preview | `GET /api/tools/skills/{id}` | `SwitchStyle` / `MacSwitchStyle`, `RowText`, `NoteBox`, `CommandBox` |
| Session taint note | In session header row and approval box when `work.outside_read` is non-empty: `After reading example.com:` + `Reset care` action | `work.outside_read` | `SessionReason`, `NoteBox`, `QuietButtonStyle` |

## 3. Every state

| State | Shown | Button |
| --- | --- | --- |
| Nothing there yet | Web section off, `No MCP servers added yet.` under MCP servers, `No skills found. Add a folder or place a SKILL.md in a project.` under Skills | `Add server` (filled), `Add folder` (quiet, Mac) |
| Still looking | Web section as last known, `Checking servers and skills` with `TurningArc` inline (never blocks UI) | `Add server` (outlined while initial load finishes) |
| Helper not reachable | `OutOfReach` on iPhone; `PlainPage` with `HelperNotice` on Mac; cached rows dimmed and read-only if previously loaded | `Try again` (filled) |
| One | Single server row and/or single skill row between thin `Rule` lines, no overflow link | `Add server` (filled) |
| Many (200) | Search field focused on demand; each list caps at 8 rows with `Show all 200`; server list sorts needs-attention first, then ready, then off; `LazyVStack` renders smoothly | `Add server` (filled), `Show all 200` (quiet) |
| An error | Inline `HG.bad` sentence under the affected row or top `ProblemLine` naming what failed and what stayed safe (e.g., `GitHub couldn’t start. Other servers still work.`) | `Retry` (quiet on row, filled on detail) |
| Very long name | Title truncates at tail on 1 line (`.lineLimit(1)`) in overview; wraps up to 3 lines in detail header; host/path uses `.truncationMode(.middle)`; approval line cut via `line_of` to 60 chars keeping source host first | Same |
| Large text | Rows expand vertically with no fixed row height; `SegmentRow` stacks vertically (`typeSize.isAccessibilitySize`); `ButtonPair` stacks; `Add server` wraps up to 3 lines | Same |
| Phone off same network | Connects through encrypted relay (`ActiveRoute.wormhole`); read, toggle web, allow/deny, edit remote HTTPS servers, and save header keys all work (`Cache-Control: no-store`); Mac-only actions (`stdio` command/env, skill folder picker, OAuth callback, Finder) show `Finish on your Mac.` | `Add server` (remote HTTPS only) |

## 4. Actions, keys, and tap checks

Nothing starts, removes, authenticates, or sends data without explicit person action.

| Action | Trigger | While under way | On failure |
| --- | --- | --- | --- |
| Toggle Web | Click / tap switch | Optimistic toggle disabled until reply (max 5 s) | Reverts switch, shows `ProblemLine` |
| Change web provider or domains | Click `change` / `edit` | Opens sheet/popover; `Save` disabled while saving; changing `custom_url` origin warns it clears saved API key | Keeps sheet open, shows field error in `HG.bad` |
| Add server | Click `Add server` or `⌘N` inside Tools | Form (`Name`, remote HTTPS URL or Mac-only `Command`/`Args`/`Env`, scope, auth); warning before saving `stdio` command; `Add` saves and connects once | Shows 400/403/409 `detail` inline; nothing started |
| Stop `stdio` server | Click `Stop` on server detail | Calls `POST /api/tools/servers/{id}/stop`; stops process group and sets `enabled=false` (no auto-restart) | Keeps row `failed`, shows `detail` |
| Sign in (OAuth) | Click `Sign in` on server detail (Mac only) | Calls `POST /api/tools/servers/{id}/sign-in`; opens browser; shows `Waiting for sign-in` + `Cancel` | Shows `Sign-in failed` + reason; `Retry` available |
| Save header or env secret | Paste value, click `Save` | Writes via `POST /api/tools/servers/{id}/secret` (`env` Mac-only, rejects `is_risky`); clears field immediately | Shows error; never echoes value |
| Remove server | Click `Remove`, confirm (`Remove Linear server?`) | Calls `DELETE /api/tools/servers/{id}`; stops process group, cancels OAuth, deletes saved secrets | Keeps row, shows `Couldn’t remove` + reason |
| Change tool trust | Click `Ask` / `Allow` / `Blocked` in server detail | Sends `PATCH /api/tools/servers/{id}`; updates `schema_hash` binding | Reverts segment, shows error |
| Toggle or hide skill | Click `Enable` / `Hide` switch | Sends `PATCH /api/tools/skills/{id}`; updates next session catalog | Reverts switch, shows error |
| Add / remove skill folder | Click `Add folder` / `Forget` (Mac only) | Opens folder panel or confirms forgetting (files untouched) | Shows `detail` inline |
| Use skill in box | Type `/` in `Composer` (iOS) or step 2 Mac box | Filters built-in `ChatCommand` items and enabled skills; choosing inserts `/skill-name ` | Unknown skill sends plain text |
| Allow / Deny / Always here | Tap in list, lock screen, or conversation | Calls `POST /api/sessions/{id}/do` with `why` and `asks` id; 409 refreshes row | Shows `Copy.Row.changedMeanwhile`; nothing executed |
| Reset care (clear taint) | Click `Reset care` on session notice, confirm | Calls `POST /api/sessions/{id}/reset-care` | Keeps taint active, shows error |
| Keyboard (Mac) | `⌘F` search; `↑`/`↓` select; `Return` open detail; `Space` toggle switch; `Esc` close detail/sheet (never approves) | Same as click | Same as click |

**Tap-count check against [the design notes](../contracts.md):** `See what needs me` stays 0 taps, `Know whether it works` stays 0 taps, `Say yes or no` stays 1 tap (including web and MCP approvals, tainted re-asks, and clean `Always here`), `Stop it` stays 1 tap. Web, server, and skill management live under `This Mac` (2 taps from sidebar).

## 5. Data

### Existing code and routes reused

- `GET /api/sessions`, `GET /api/sessions/{id}`, `POST /api/sessions/{id}/do` (`why`, `asks`), `POST /api/sessions/{id}/seen`.
- `Work`, `WorkAsks`, `ApprovalRequest`, `ApprovalDecision` (`models.py`, `Work.swift`): `approve_always` expands from `run_command` to `run_command` or `call_tool` (`server_id`, `tool_name`, `schema_hash` in `Project.always_allowed_tools` beside `Project.always_allowed`), rejected and hidden whenever `tainted_by` is non-empty.
- `work_details.py` (`stake_of`, `_step`) and `words.py` already cover `web_search` and `web_fetch`; `Steps.swift` (`StepWords`) renders `web_search`, `web_fetch`, and `other_tool`.
- `PermissionBridge` (`agents/bridge.py`), `without_secrets` (`tools.py`), `files/env.py:is_risky`, `Nets` (`files/net.py`), `Values`/`Stream` (`files/hiding.py`), `files/keeping.py:key_of_this_mac`, `CommandRegistry` (`lifecycle.py`), `_write_private_file` (`config.py`), `require_this_mac` (`local_api.py`), `StrictRedirectDelegate` pattern (`APIClient.swift`).
- `WorkKeeper._ONLY_LOOKS` (`work_keeper.py`) adds `describe_tool` and `use_skill`. `web_search` and `web_fetch` stay in `_ONLY_LOOKS` for file-change tracking only, while `ask` and `plan` modes explicitly block them as outbound calls.

### New routes

Auth uses `require_auth` (`Bearer <token>` on loopback with `Callers` check, or paired-phone encrypted channel). Routes or fields marked **Mac** enforce `require_this_mac` (403 from phones). Secret-accepting endpoints set `Cache-Control: no-store` and never return secret values.

| Method and route | Caller | Body / Query | Response |
| --- | --- | --- | --- |
| `GET /api/tools` | Mac, phone | Optional `?project=<abs_path>` | Snapshot JSON below (`is_looking` while scanning) |
| `PATCH /api/tools/web` | Mac, phone | `enabled`, `provider` (`duckduckgo`/`custom`), `custom_url`, `allowed_domains`, `blocked_domains` | Updated `web`; SSRF-checked (`http://` loopback Mac-only); origin change wipes web secret |
| `POST /api/tools/web/secret` | Mac, phone | `{"key": "..."}` or `{"clear": true}` (`no-store`) | `{"has_secret": bool}` |
| `GET /api/tools/servers/{id}` | Mac, phone | none | Full server detail with `tools[]`, `process` (`pid`, `rss`, `started_at`), `last_error`, `agent_support` |
| `POST /api/tools/servers` | Mac (any), phone (`http` only) | `name`, `transport`, `command`, `args`, `env_keys`, `url`, `header_name`, `auth_kind`, `scope`, `projects`, `timeout_seconds` | Created server (201); 403 if phone sends `stdio`, `env_keys`, or loopback `http://`; rejects `is_risky` env names |
| `PATCH /api/tools/servers/{id}` | Mac (any), phone (no `command`/`args`/`env_keys`) | Subset + `enabled`, `tool_policies: {tool: {mode}}` | Updated server; `command`/`args`/`env_keys`/`url` origin change wipes secrets/OAuth tokens and resets trust to `ask` |
| `DELETE /api/tools/servers/{id}` | Mac, phone | none | `{"deleted": true}`; stops process group, cancels OAuth, deletes saved secrets |
| `POST /api/tools/servers/{id}/stop` | Mac, phone | none | Stops `stdio` process group, sets `enabled=false` and `state="stopped"` (no auto-restart) |
| `POST /api/tools/servers/{id}/retry` | Mac, phone | none | Reconnects and refreshes `tools/list`; returns server |
| `POST /api/tools/servers/{id}/secret` | Mac (any), phone (`header` on `http` only) | `{"header": "...", "value": "..."}` or **Mac-only** `{"env": {"KEY": "VAL"}}` (`no-store`) | `{"has_secret": true, "secret_names": [...]}`; rejects `is_risky` env names |
| `POST /api/tools/servers/{id}/sign-in` | **Mac** | none | Starts PKCE OAuth (`state: "waiting"`, `link`, `line`) |
| `DELETE /api/tools/servers/{id}/sign-in` | **Mac** | none | Cancels pending OAuth; returns server |
| `GET /api/tools/skills/{id}` | Mac, phone | none | Detail with `body` (64 KB cap), `scripts[]`, `cues[]`, `has_unseen` |
| `PATCH /api/tools/skills/{id}` | Mac, phone | `enabled`, `is_hidden`, `scope`, `projects` | Updated skill |
| `POST /api/tools/skill-folders` | **Mac** | `{"path": "/abs/dir"}` | `{"looking": true}` |
| `DELETE /api/tools/skill-folders` | **Mac** | `{"path": "/abs/dir"}` | `{"looking": true}`; files untouched |
| `POST /api/tools/skills/{id}/reveal` | **Mac** | none | Opens skill folder in Finder (`open -R`) |
| `POST /api/sessions/{id}/reset-care` | Mac, phone | none | Clears `outside_read` taint; returns updated `Work` |

### Example `GET /api/tools`

```json
{
  "is_looking": false,
  "web": {"enabled": false, "provider": "duckduckgo", "custom_url": null, "has_secret": false, "allowed_domains": [], "blocked_domains": []},
  "servers": [
    {
      "id": "srv_linear", "name": "Linear", "transport": "http", "enabled": true, "state": "ready",
      "line": "Ready, 6 tools, global", "last_error": null, "url": "https://mcp.linear.app/mcp", "command": null,
      "auth_kind": "oauth", "has_secret": true, "sign_in_on": ["mac"], "sign_in": null,
      "scope": "global", "projects": [], "timeout_seconds": 30, "tool_count": 6,
      "too_many_tools": false, "schema_changed_count": 0, "process": null,
      "agent_support": {"local": true, "claude": true, "codex": true, "antigravity": true}
    }
  ],
  "skills": [
    {
      "id": "sk_8f2a1b", "name": "swift-checks",
      "description": "Runs Swift package tests and formats failure output",
      "source": "project", "path": "/work/harbor/.claude/skills/swift-checks",
      "enabled": true, "is_hidden": false, "shadowed_by": null, "scope": "project",
      "projects": ["/work/harbor"], "script_count": 2, "cues": ["commands"], "has_unseen": false
    }
  ],
  "skill_folders": [{"path": "/Users/me/.claude/skills", "name": "Claude Code", "kind": "agent", "skill_count": 2}]
}
```

### Runtime rules, security, and prompt stability

- **Outbound SSRF and redirect guard:** Shared validator for `web_fetch`, `web.custom_url`, MCP `http` URLs, and OAuth metadata URLs: `http`/`https` only; resolve DNS once before connect and reject loopback, RFC1918, link-local, multicast, and `.local` (loopback `http://` allowed only for `require_this_mac` callers on `custom_url`, MCP `http`, and local OAuth dev servers). Follow at most 5 redirects, re-running DNS/IP checks on each hop, and strip auth headers on any scheme, host, or port change (matching `StrictRedirectDelegate`).
- **Web search and fetch:** Default provider `duckduckgo` (`POST https://lite.duckduckgo.com/lite/`, zero key, no cookies); optional `custom` JSON endpoint. Only query words or exact URL leave the Mac (`User-Agent: Hypergravity/2.0`, no `Referer`, no repo text). 15 s timeout, 1 MB download cap, stdlib `html.parser` stripping scripts, styles, comments, hidden nodes, and bidi/zero-width Unicode, wrapped in `<external_content source="host">…</external_content>`, capped at `MAX_OUTPUT_CHARS` (16,384). In `ask` and `plan` modes, `web_search` and `web_fetch` are blocked for local models, `PermissionBridge`, and `ClaudeCode` (`disallowed` adds `WebSearch`, `WebFetch`), so `Ask mode stays read-only.` holds.
- **Outside text taint and `approve_always`:** `WorkRecord` (`session_work`) stores `tainted_by: list[str]` (max 10 unique sources), exposed as `Work.outside_read` (single taint store across `t5` and `s4`; `s4` records issue and PR sources here instead of adding `tainted_by_outside`). Every `web_fetch`, `web_search`, and external MCP `call_tool` result adds its source before the next turn. When `tainted_by` transitions from empty to non-empty, pending approvals on that session are invalidated; `agent.py` and `AgentTurn.may` also re-check `tainted_by` right after `await fut`. While non-empty, `AgentRunner`, `AgentTurn.may` (before its `auto` + `unrestricted` early return), `PermissionBridge`, `ClaudeCode._decide`, `Codex._answer`, and `AcpAgent._answer` require fresh approval for `run_command`, `web_search`, `web_fetch`, `git push`, and every `call_tool`, leading with `After reading <source>:`. `codex.py` auto-accepts `mcpServer/elicitation/request` strictly for `KEY_TOOL_NAME`, `describe_tool`, and `use_skill`. When taint occurs in `Auto`, restart `ClaudeCode` without `autoAllowBashIfSandboxed` and `Codex` with `approvalPolicy: "untrusted"` on the next prompt (stating plainly in `AgentInfo.notes` and the taint banner that already-dispatched sandboxed commands on a running process cannot be revoked mid-turn). `WorkKeeper` sets `may_always = False` while tainted and enables it for clean `run_command` or `call_tool` (`schema_hash`-bound); `db.py` adds `approvals_for_mcp_tool(server_id, tool_name)` beside `approvals_for_command`.
- **MCP secrets and `Nets` redaction:** Non-secret config in `~/.hypergravity/tools.json` (0600, `_write_private_file`). `mcp_secrets.py` reuses `files/keeping.py:key_of_this_mac()` (`/usr/bin/security -i` via stdin, zero secrets on argv) and AES-GCM encrypted files under `~/.hypergravity/tools-secrets/` (without 30-day `prune()`), keeping the exact `HYPERGRAVITY_DB`/`HYPERGRAVITY_CONFIG`/`HYPERGRAVITY_KEEP_KEY` isolation guard so tests never touch the real login Keychain. Origin change (scheme/host/port) on `url` or `custom_url` deletes saved secrets and OAuth tokens. A helper-wide `Values` scrubber fed by `mcp_secrets.py` at startup and on every secret/OAuth write teaches session `Nets` before calls and scrubs `tools/call` outputs, `PermissionBridge` replies, `last_error`, `GET /api/tools*`, DB rows, WebSocket events, and MCP logs.
- **MCP OAuth contract:** Discovers endpoints via RFC 9728 protected-resource metadata then RFC 8414 authorization-server metadata (SSRF-checked, `https://` except Mac-added loopback dev server). Uses Dynamic Client Registration if advertised, else user-supplied `client_id`. PKCE `S256` verifier stays in memory only. Single-use callback listener binds `127.0.0.1:0`, validates `Host`, rejects `Origin`, and verifies `state` via `secrets.compare_digest`. Validates the authorization URL scheme/host before opening the browser (matching `agents/setup.py:_page`). Hard timeout `600 s` (`setup.py:LONGEST_SECONDS`). One `asyncio.Lock` serializes start, callback, `DELETE /sign-in`, and `DELETE /servers/{id}`. Refresh-token rotation persists via `mcp_secrets.py`.
- **MCP transport, trust, and gateway:** `stdio` uses `without_secrets` + explicit non-risky env vars, `start_new_session=True`, `CommandRegistry`, `_terminate_process_group`, 4 MB line cap, 10 min idle stop, max 3 restarts in 5 min (then `failed`; manual `Stop` disables auto-restart). HTTP uses Streamable HTTP (`2025-06-18`). Limits: 15 s init/list timeout, 30 s default call timeout (5 to 120 s), 1 MB body cap, 16,384 char output, 64 tools max (`too_many_tools`), 120-char sanitized descriptions stripped of control/bidi chars and XML delimiters. Every new tool defaults to `ask` (no `read_only_trusted` flag in v1; `annotations` are hints only). `always_allow` binds to SHA-256 of `(name, description, inputSchema)`; any schema or endpoint change resets to `ask` (`schema_changed: true`). `ask` and `plan` block all external MCP calls. `PermissionBridge` (`agents/bridge.py`) proxies `web_search`, `web_fetch`, `describe_tool`, `call_tool`, and `use_skill` over `127.0.0.1:0` with a per-session token.
- **Skills:** Read-only scan of `<project>/<dir>/skills` and `~/<dir>/skills` for each agent dot-folder in `_SETS_THINGS_IN_MOTION` (`tools.py`: `.agents`, `.claude`, `.codex`, and the Antigravity dot-folder), plus `~/.hypergravity/skills` and added folders. Dedup by `realpath`; project overrides global (shadowed entry stays visible with `shadowed_by`). Minimal stdlib YAML frontmatter parser (`name`, `description`, `allowed-tools`). Scans `scripts/` names, static text cues (`commands`, `network`, `outside_files`), file count/size, and invisible Unicode (`has_unseen`). `use_skill(name, path, query)` uses `O_NOFOLLOW` descriptor traversal inside the skill folder. Scripts never run by themselves.
- **Local model prefix stability:** `TOOL_DEFINITIONS` stays fixed at 18 tools: existing 13 plus `web_search(query)`, `web_fetch(url)`, `describe_tool(server, tool, query)`, `call_tool(server, tool, arguments)`, `use_skill(name, path, query)`. `conversation.BEGINNING` stays byte-identical across sessions. `CATALOG_BEGIN = "<catalog>"` / `CATALOG_END = "</catalog>"` holds enabled entries sorted project-before-global then name, max 40 tools and 40 skills within a `5,600`-char body cap (~`1,400` tokens by `len // 4`, ~`1,600` with tags), appending `(+N more tools, +M more skills; search with describe_tool or use_skill query)` when truncated so every entry stays discoverable. Stored on `ChatMessage.catalog` (`messages.catalog_json`), placed right after `<project_instructions>` and before `<session>`. `conversation._apart` still isolates `<project_instructions>` alone for `beginnings()`; `_with_notes` preserves `<catalog>` after it and re-emits `last_catalog(history)` beside `last_told(history)` after trims. Only hash changes append a delta on the next user message. `parse_atem_fallback_tool_calls` covers all 18 names (`_JSON_PARAM_NAMES` adds `"arguments"`).
- **Events, `hyg`, and older helper:** Session socket emits `work_updated` (with `outside_read`); Tools screen polls `GET /api/tools` every 2 s while any server is `connecting` or `signing_in`. `hyg` (`server/hypergravity_server/hyg/`) adds `hyg tools`, `hyg tools servers [list|add|stop|remove|retry]`, and `hyg tools skills` (`--json`, exit 0/1; `add` requires `desk.keyboard is not None`). `hyg mcp` belongs to `w5` for external agents connecting to Hypergravity. On 404 from `GET /api/tools`, Mac and iPhone hide the `Tools` row; missing `work.outside_read` decodes as `[]`; missing `reset-care` shows the update error.

## 6. Words (drafts)

Follows [voice.md](../voice.md): US English, sentence case, curly apostrophes and quotes, no em dashes, no exclamation marks, no banned terms, periods on notes and errors only.

| Place | Draft text |
| --- | --- |
| Row on `This Mac` / `Your Mac` | `Tools` (`Web off, 2 servers, 4 skills`) |
| Tools heading / Search / Button | `Tools` / `Search servers and skills` / `Add server` |
| Web heading / switch title | `Web` / `Web search and reading` |
| Web switch note | `Off until turned on. Models on this Mac send only your search words or exact URL. Ask mode stays read-only.` |
| Web provider / domains / origin warn | `Provider` (`DuckDuckGo, change`) / `Allowed domains` (`None yet, edit`) / `Changing this address deletes the saved key.` |
| MCP heading / empty / trailing | `MCP servers` / `No MCP servers added yet.` / `3 active`, `1 needs sign-in` |
| MCP states | `Ready`, `Connecting`, `Waiting for sign-in`, `Sign-in needed`, `Off`, `Stopped`, `Failed`, `Too many tools` |
| MCP server row note | `Ready, 6 tools, global` / `Off, local command, harbor` |
| MCP `stdio` warning | `This command runs on your Mac with your account. It does not receive your Hypergravity pairing key.` |
| MCP annotation / schema changed | `Server claims read-only` / `This tool changed since you allowed it. Review before allowing again.` |
| MCP too many tools / coverage | `This server lists 82 tools. Choose up to 64 to keep conversation length small.` / `Used by 3 of 4 agents` |
| MCP buttons / trust segments | `Sign in`, `Cancel`, `Save`, `Stop`, `Retry`, `Remove` / `Ask`, `Allow`, `Blocked` |
| MCP remove question | `Remove Linear server?` / `Stops its connection and deletes saved keys. Existing sessions keep their history.` / `Remove` |
| Skills heading / trailing / empty | `Skills` / `4 on, 1 hidden` / `No skills found. Add a folder or place a SKILL.md in a project.` |
| Skills footer / toggles / overflow | `Looked in Claude Code, Codex, and 2 more.` / `Add folder` / `Enable`, `Hide` / `Show all 200`, `Show fewer` |
| Skill cues / unseen / shadowed | `Mentions commands`, `Mentions network`, `Mentions outside files` / `This skill contains invisible characters. Review before enabling.` / `Hidden by project skill of the same name.` |
| Looking / Phone Mac-only | `Checking servers and skills` / `Finish on your Mac.` |
| Approvals (web, MCP, tainted) | `Waiting to search the web for “swift actors”` / `Waiting to read docs.rs/tokio` / Waiting to run `list_issues` on Linear / After reading docs.rs: waiting to run `npm test` |
| Session taint notice | `Read outside text from docs.rs. New commands and sends ask first, even in Auto.` (External note: `Commands already started by this agent may finish.`) |
| Reset care button / confirm | `Reset care` / `Reset care for this session?` / `Commands and sends follow your session mode again.` / `Reset care` |
| Disabled / older helper / crash | `Web access is turned off. Turn it on under This Mac, Tools.` / `Update Hypergravity on your Mac to manage web, tool servers, and skills.` / `GitHub couldn’t start. Other servers still work.` |
| Step lines (`StepWords`) | `Searching the web for…`, `Reading…`, `Checking tool…`, `Using list_issues on Linear`, `Loading skill swift-checks` |

## 7. Pieces to build

Each piece stays at 600 lines or less including tests. Short plan name: `t5`.

| # | Title | After | Files | Done when | Tests |
| --- | --- | --- | --- | --- | --- |
| 1a | Web fetch, search, SSRF guard | none | `server/hypergravity_server/tools_web.py` (new), `server/tests/test_tools_web.py` (new) | Shared SSRF, DNS, and redirect auth-strip helper; `web_search` and `web_fetch` with DuckDuckGo or custom JSON, HTML and Unicode stripping, and `<external_content>` wrapper | `server/tests/test_tools_web.py` |
| 1b | Skills discovery and search | none | `server/hypergravity_server/skills.py` (new), `server/tests/test_skills.py` (new) | Scans all roots, dedups `realpath`, shadows, parses frontmatter, lists scripts, cues, and unseen chars, and supports `query` search and `O_NOFOLLOW` reads | `server/tests/test_skills.py` |
| 1c | Encrypted MCP secrets store | none | `server/hypergravity_server/mcp_secrets.py` (new), `server/hypergravity_server/files/net.py`, `server/tests/test_mcp_secrets.py` (new) | Reuses `keeping.py:key_of_this_mac()` (with `HYPERGRAVITY_DB`, `HYPERGRAVITY_CONFIG`, and `HYPERGRAVITY_KEEP_KEY` isolation), AES-GCM store without 30-day prune, and global `Values` scrubber feeding `Nets` | `server/tests/test_mcp_secrets.py` |
| 1d | MCP client and OAuth flow | none | `server/hypergravity_server/mcp_client.py` (new), `server/hypergravity_server/mcp_oauth.py` (new), `server/tests/test_mcp_client.py` (new) | `stdio` and Streamable HTTP (`2025-06-18`) client with SSRF and redirect auth-strip, timeouts, 4 MB, 64-tool, and 3-restart caps, `schema_hash`, and full PKCE OAuth (`state`, `127.0.0.1:0`, `600 s`, lock, refresh) | `server/tests/test_mcp_client.py` |
| 1e | Prompt catalog and DB migrations | s3-2b | `server/hypergravity_server/conversation.py`, `server/hypergravity_server/models.py`, `server/hypergravity_server/db.py`, `server/tests/test_conversation_catalog.py` (new) | Keeps `BEGINNING` byte-identical; adds `CATALOG_BEGIN` and `CATALOG_END`, 5,600-char cap plus overflow line, `_apart`, `_with_notes`, `last_catalog`, `CatalogSnapshot`, `outside_read`, `messages.catalog_json`, and `approvals_for_mcp_tool` | `server/tests/test_conversation_catalog.py` |
| 1f | Shared Swift models and decisions | none | `shared/Models/ToolsWork.swift` (new), `shared/Models/Work.swift`, `tests/Tests/SharedTests/ToolsWorkTests.swift` (new) | Decodes `GET /api/tools`, details, and `work.outside_read` kindly (shared with `s4`); filters, sorts, caps at 8, and covers all 9 states | `tests/Tests/SharedTests/ToolsWorkTests.swift` |
| 2a | Tools registry and HTTP routes | t5-1a, t5-1b, t5-1c, t5-1d, t5-2b | `server/hypergravity_server/tools_store.py` (new), `server/hypergravity_server/tools_api.py` (new), `server/hypergravity_server/main.py`, `server/tests/test_tools_api.py` (new) | `~/.hypergravity/tools.json`, all `/api/tools*` and `reset-care` routes, `require_this_mac` on `stdio`, `env`, `env_keys`, and loopback, `is_risky` check, origin-change secret wipe, `no-store`, and `last_error` redaction | `server/tests/test_tools_api.py` |
| 2b | Taint state, `always_allow_tools`, words | t5-1e, s4-2 | `server/hypergravity_server/projects.py`, `server/hypergravity_server/work.py`, `server/hypergravity_server/work_keeper.py`, `server/hypergravity_server/work_steps.py`, `server/hypergravity_server/work_details.py`, `server/hypergravity_server/words.py`, `server/tests/test_work_taint.py` (new) | Tracks `tainted_by` in `WorkRecord` and `outside_read` in `Work` (single taint store shared with `s4`), `Project.always_allowed_tools`, `may_always=False` while tainted, invalidates pending approvals on taint, blocks `web_*` in `ask` and `plan`, and updates `stake_of`, `_step`, and `words.py` | `server/tests/test_work_taint.py` |
| 2c | Outside-text taint enforcement | t5-2b, w5-4 | `server/hypergravity_server/agent.py`, `server/hypergravity_server/agents/turn.py`, `server/hypergravity_server/agents/claude_code.py`, `server/hypergravity_server/agents/codex.py`, `server/hypergravity_server/agents/acp.py`, `server/tests/test_taint_enforcement.py` (new) | Requires fresh approval for `run_command`, `web_search`, `web_fetch`, `git push`, and `call_tool` whenever `tainted_by` is non-empty (even in `auto` or `always_allowed`), re-checks `tainted_by` after `await fut` in `agent.py` and `AgentTurn.may`, and restarts Claude without `autoAllowBashIfSandboxed` and Codex with `approvalPolicy: "untrusted"` on taint; runs before `s4-4` and `s4-7` pass untrusted PR or issue text | `server/tests/test_taint_enforcement.py` |
| 3a | Local runner 18 tools and MCP checks | t5-2a, w5-5 | `server/hypergravity_server/tools.py`, `server/hypergravity_server/agent.py`, `server/tests/test_tools_taint.py` (new) | Adds 5 meta-tools (`use_skill` with `query`), `_JSON_PARAM_NAMES` `"arguments"`, `ask` and `plan` web and MCP blocks, and `approve_always` schema binding (`tainted_by` enforcement lives in `t5-2c`) | `server/tests/test_tools_taint.py` |
| 3b | MCP gateway for external agents | t5-2a, w5-8a | `server/hypergravity_server/agents/bridge.py`, `server/hypergravity_server/agents/claude_code.py`, `server/hypergravity_server/agents/codex.py`, `server/hypergravity_server/agents/acp.py`, `server/hypergravity_server/agents/turn.py`, `server/hypergravity_server/agents/checks.py`, `server/tests/test_mcp_bridge.py` (new) | Proxies tools via `PermissionBridge` with taint and secret scrub; narrows Codex elicitation auto-accept; disallows `WebSearch` and `WebFetch` in `ask` and `plan`; notes boundary in `AgentInfo.notes` (`tainted_by` enforcement lives in `t5-2c`) | `server/tests/test_mcp_bridge.py` |
| 3c | `hyg tools` commands | t5-2a | `server/hypergravity_server/hyg/tools.py` (new), `server/hypergravity_server/hyg/__main__.py`, `server/tests/test_hyg_tools.py` (new) | Adds `hyg tools`, `hyg tools servers` (`list`, `add`, `stop`, `remove`, `retry`), and `hyg tools skills` (`--json`, exit 0 or 1, TTY gate for `add`, 404 message); `hyg mcp` belongs to `w5-8b` | `server/tests/test_hyg_tools.py` |
| 3d | Shared Swift networking, `Copy`, `StepWords` | t5-1f, w5-6 | `shared/Networking/ToolsCalls.swift` (new), `shared/Design/Copy.swift`, `shared/Transcript/Steps.swift`, `tests/Tests/SharedTests/ToolsStepWordsTests.swift` (new) | Adds `ToolsCalls.swift`, `Copy.Tools`, and `StepWords` cases for `describe_tool`, `call_tool`, and `use_skill` | `tests/Tests/SharedTests/ToolsStepWordsTests.swift` |
| 4a | Mac Tools UI and taint banner | t5-3d, s4-9, w5-9 | `mac/Hypergravity/Model/WindowModel.swift`, `mac/Hypergravity/Views/MacView.swift`, `mac/Hypergravity/Views/ToolsView.swift` (new), `mac/Hypergravity/Views/ToolsDetailView.swift` (new), `mac/Hypergravity/Views/ConversationView.swift`, `mac/Tests/ModelTests.swift` | Adds `.tools`, `.toolServer`, and `.skill` to `WindowModel.MacPage`, links from `MacView`, and builds `ToolsView`, `ToolsDetailView`, and `Reset care` banner | `mac/Tests/ModelTests.swift` |
| 4b | iPhone Tools UI, taint banner, and `/` skill picker | t5-3d, w5-10 | `ios/Hypergravity/App/Navigator.swift`, `ios/Hypergravity/Views/MacScreen.swift`, `ios/Hypergravity/Views/ChatScreen.swift`, `ios/Hypergravity/Views/ToolsScreen.swift` (new), `ios/Hypergravity/Views/Composer.swift` | Adds `.tools`, `.toolServer`, and `.skill` to `Route`, links from `MacScreen`, builds `ToolsScreen` and `Reset care` banner in `ChatScreen`, and extends `ChatCommand` in `Composer.swift` | `tests/Tests/SharedTests/ToolsWorkTests.swift` |

## 8. Left out and not certain

**Left out on purpose:**
- Legacy MCP HTTP+SSE transport (Streamable HTTP `2025-06-18` covers current servers).
- MCP Resources, Prompts, Sampling, and `read_only_trusted` per-tool bypass (all external MCP tools default to `ask`, are blocked in `ask`/`plan`, and taint on output).
- Showing `stdio` MCP servers inside `GET /api/running` (`Program.project` expects a real folder path; `stdio` status and `Stop` live in `/api/tools/servers/{id}` instead).
- Editing `SKILL.md` inside Tools, phone-side OAuth loopback sign-in, phone-side `stdio`/env edits, Hypergravity as an MCP server (separate Step 5 contract), a fifth top-level tab, automatic script execution, browser-rendered web fetching, and embedding-based tool retrieval.

**Not certain:**
- DuckDuckGo Lite HTML markup and rate limits can change without notice; on block or challenge, `web_search` stops with a clear error so the person can switch to a `custom` search endpoint.
- Headless runs (such as SSH without an unlocked login Keychain) cause `keeping.py:key_of_this_mac()` to return `None`; `mcp_secrets.py` then surfaces a plain error refusing secret writes rather than storing plaintext.
- Whether every Codex and Antigravity (`agy`) version forwards injected HTTP MCP calls cleanly; `agent_support` reports per-agent capability rather than assuming parity.
- External agents can execute built-in actions inside their own process (or already-dispatched sandboxed commands mid-turn) without asking Hypergravity; taint guards every call Hypergravity mediates, and `AgentInfo.notes` states that boundary plainly.
