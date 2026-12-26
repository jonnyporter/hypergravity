# Step 6 contract: terminal, actions, and copy setup

The contract between `server/hypergravity_server/`, `shared/`, `mac/`, `ios/`, and `hyg` for the first part of Step 6 in [README.md](README.md). Short plan name: `t6`. Follows [capabilities.md](capabilities.md), [engine.md](engine.md), [files-contract.md](files-contract.md), and [voice.md](../voice.md).

## 1. What it is for

This part puts a real shell terminal inside Hypergravity below the conversation on Mac and in the session menu on iPhone, turns `t3.json` and common project files into runnable actions with preview addresses, sets up new session copies automatically after trust, and frees disk space used by installed packages without losing work. Every terminal runs a pseudo terminal inside Hypergravity on your Mac with colors, resizing, full-screen programs such as `vim` and `less`, and output that stays across window closes, app restarts, and phone views. Nothing runs on its own before the person allows that command once, no agent reads terminal output unless the person hands it over with `Ask about this`, and a paired phone gets terminal access only after the person allows that specific phone on the Mac.

What a person can do here that they cannot do today:
- Open one or more real shells inside a session’s copy (`⌃\`` on Mac, session menu with missing keys on iPhone), keep the output after closing the window or restarting the app, and hand selected lines to an agent with values of keys stripped first.
- Read `t3.json` directly (or accept suggestions from `package.json`, `Makefile`, `pyproject.toml`, and `Package.swift`), run actions from the project page or `/` in the message box, and see long-running actions with their preview address until stopped, even after Hypergravity restarts.
- Provision new copies with trusted setup scripts, `.worktreeinclude` ignored files, submodule modes, sparse patterns, and trusted custom layout commands, keeping the copy usable if setup fails while naming what is missing.
- See how much disk space copies use (for example, `4 copies use 11 GB`) and clear reinstallable package and build folders after an explicit yes.

## 2. What one sees

The look stays unchanged: near black (`HG.background`), Newsreader serif (`TypeStyle.brand`) only for `Hypergravity`, Geist and Geist Mono everywhere else, one `HG.accent` filled button per screen, thin `Rule()` lines instead of boxes or cards, no decorative icons, no badges, and no emoji.

### Renderer decision: `SwiftTerm` (added last via a separate piece)

Use **`SwiftTerm`** (`migueldeicaza/SwiftTerm`, **MIT license**, zero external package dependencies, roughly 2 to 4 MB of pure Swift source with no binary blobs) rather than writing a small terminal view by hand. Because nothing can be downloaded while pieces are built, everything around it builds without `SwiftTerm`: `shared/Terminal/TerminalEmulatorView.swift` defines a small `TerminalRenderer` protocol and a plain-text `PlainTerminalView` stand-in (monospace, scrollable, selectable, ANSI-stripped text as it is, resize callback, input forwarding), so all UI, transport, decisions, and tests work with zero new packages. `SwiftTerm` itself enters in piece `t6-9` (`(needs the library)`), which nothing else waits for, adding `shared/Terminal/SwiftTermView.swift` under `#if canImport(SwiftTerm)` and `mac/licenses/swiftterm.txt` while keeping `tests/Package.swift` dependency-free. The pseudo terminal itself lives in Python stdlib (`pty`, `termios`, `fcntl`) inside the helper, not in `LocalProcessTerminalView`, so Mac and iPhone share one WebSocket transport.

### Mac (1,100 pt wide: 270 pt `Sidebar`, 830 pt middle pane)

Terminal opens below `ConversationView` with `⌃\`` (default height 240 pt, draggable divider, min 140 pt, max 60% of window height). Actions and copy space sit inside `ProjectView` below `Running` and above `Checks`.

```text
+--------------------------+-----------------------------------------------------------------+
| Hypergravity         (+) | Rate limits                                    Changes  Files   |
|                          | harbor-api, Codex, in its own copy                              |
| (O) This Mac             | +55 -3   34 passed   no clash   not in main                     |
|     Qwen3 14B            |-----------------------------------------------------------------|
|     18.4 of 36 GB free   | Setup failed: missing `pnpm`. Copy is ready.   Open   Retry   |
|                          |-----------------------------------------------------------------|
| Needs you                | [conversation ...]                                              |
| * Billing webhook    14m |                                                                 |
|   6 lines missing...     |-----------------------------------------------------------------|
|                          | o 34 checks passed, no clash               [[Merge into main]]  |
| Ready                    | [Message the agent (type / for actions)          Agent  Codex]  |
| o Rate limits         2m |-----------------------------------------------------------------|
|   34 checks passed       | Terminal  1 zsh  2 dev (5173)  +    Ask about this   Close  x  |
|                          |-----------------------------------------------------------------|
| Working                  | ~/.../harbor-api-3f2a1c $ npm run dev                           |
| ~ Import CSV         48s |   VITE v6.1.0  ready in 210 ms                                  |
|                          |   Local:   http://localhost:5173/                               |
| Done                     |   _                                                             |
| v Retry backoff      11h |                                                                 |
|--------------------------|-----------------------------------------------------------------|
| Search    Phone paired   | (ProjectView excerpt: Actions and Space)                        |
+--------------------------+ Actions                                   From t3.json  Add     |
                           | --------------------------------------------------------------- |
                           | Dev             http://localhost:5173, running 18m  Open  Stop  |
                           |   pnpm dev                                                      |
                           | Test            pytest                                     Run  |
                           | Setup           pnpm install, runs on new copy             Run  |
                           | --------------------------------------------------------------- |
                           | Disk space                                                      |
                           | 4 copies use 11.2 GB                              Clear caches  |
                           |   6.4 GB in package and build folders, work stays safe          |
                           +-----------------------------------------------------------------+
```

### iPhone (393 pt wide: `TerminalScreen` from session menu, and `ProjectScreen` sections)

```text
+--------------------------------------+   +--------------------------------------+
| <  Rate limits        Ask      +  x  |   | <  harbor-api                   New  |
|--------------------------------------|   |--------------------------------------|
| 1 zsh     2 dev (5173)               |   | ACTIONS                From t3.json  |
|--------------------------------------|   | ------------------------------------ |
| ~/.../harbor-api-3f2a1c $ npm test   |   | Dev                                  |
|  PASS src/router.test.ts             |   | http://localhost:5173, 18m     Stop  |
|  34 passed (1.2 s)                   |   | Test                                 |
|  _                                   |   | pytest                          Run  |
|                                      |   | ------------------------------------ |
|--------------------------------------|   | DISK SPACE                           |
| Esc  Tab  Ctrl  Alt  ^C  ^D  <-  ->  |   | 4 copies use 11.2 GB                 |
|  |    ~    /     -   ^Z  up  dn  Kb  |   | 6.4 GB in package and build folders  |
|--------------------------------------|   |                        Clear caches  |
| (Unallowed phone view:)              |   +--------------------------------------+
| Terminal access is off for this      |
| iPhone. Allow it on your Mac under   |   (Composer / menu adds actions:)
| Settings, Connection, Phones.        |   | /dev     Dev, http://localhost:5173  |
+--------------------------------------+   | /test    Test, pytest                |
                                           | /term    Open terminal               |
                                           +--------------------------------------+
```

### Parts from top to bottom

| Surface and part | Shows | Route and field | `shared/Design` / view part |
| --- | --- | --- | --- |
| Setup status strip (above transcript) | Current step or failure reason, `Open`, `Retry`, `Dismiss`; hidden once ready or dismissed | `GET /api/sessions/{id}/setup` (`state`, `step`, `line`, `missing`, `terminal_id`) | `Rule()`, `StatusMark`, `TypeStyle.macNote`/`.label`, `.macQuiet()` / `.quiet()` |
| `/` action picker (Mac and iOS) | Built-in commands plus project actions with preview address or `Needs approval`; iOS adds `/term` | `GET /api/project/actions?path=` (`actions[]`: `id`, `name`, `command`, `source`, `trusted`, `preview_url`, `running`) | Existing `Composer.swift` list / Mac slash popover, `Rule()`, `TypeStyle.mono` |
| Mac terminal drawer header | `Terminal`, tabs (title + port if action running), `+`, `Ask about this`, `Close` | `GET /api/terminals?session=` (`terminals[]`: `id`, `title`, `cwd`, `status`, `exit_code`, `port`, `is_history`) | `MacLabel`, `.macQuiet()`, `CloseButton`, `Rule()` |
| Mac terminal canvas | Live or stored output (`PlainTerminalView` stand-in; ANSI/color/alt screen once `t6-9` adds `SwiftTerm`), copy/paste, resize | `WS /ws/terminal/{id}` (base64 JSON text frames: `input`, `output`, `resize`, `ready`, `exit`) | `TerminalEmulatorView` (`TerminalRenderer` + `PlainTerminalView`) |
| iOS terminal menu & screen | Session header menu item `Terminal`; tab bar, canvas, `Ask`, `+`, missing-keys bar | Same `/api/terminals` and `/ws/terminal/{id}` (over `MacChannel`) | `TerminalEmulatorView`, `TerminalKeyBar`, `Rule()` |
| Project `Actions` section | Source note (`From t3.json` or `Suggested`), rows with name, command, `preview_url`, running age, `Open` (Mac), `Run`/`Stop` | `GET /api/project/actions?path=`, `GET /api/project` (`actions` summary) | `SectionLabel`/`MacLabel`, `WorkLine`, `Rule()`, `.plainButton()` |
| Project `Disk space` section | Headline (`4 copies use 11.2 GB`), clearable cache line, `Clear caches` (always asks yes) | `GET /api/project/space?path=`, `GET /api/project` (`space` summary) | `SectionLabel`/`MacLabel`, `RowText`/`MacRowText`, `Rule()`, `.plainButton()` |
| Settings > Connection phone row | Each paired phone listed with `Allow terminal` toggle (Mac only, default off) | `GET /api/devices` (`devices[].allow_terminal`), `PATCH /api/devices/{id}` | `SwitchRow`, `MacRowText`, `Rule()` |

## 3. Every state

| State | What is shown | Button |
| --- | --- | --- |
| Nothing there yet | Terminal: blank shell in copy folder (or `No terminals yet`). Actions: `No actions configured. Add t3.json or use suggestions.` Space: `No extra copies on disk.` | `New terminal` (outlined) / `Add action` (quiet, Mac) |
| Still looking | Terminal: `Opening shell` or `Loading saved output`. Setup: `Setting up copy, running pnpm install`. Space: `Measuring copies` with `OrbitRing`. | `Stop` during setup; none while measuring |
| Helper not reachable | Mac: `HelperNotice` above read-only last output. iPhone: `OutOfReach` when uncached, read-only saved output + `Disconnected` notice when cached; input disabled. | `Try again` (filled on iOS) |
| One | Single terminal tab (no overflow scroll), single action row, or `1 copy uses 2.8 GB`. | `Run`/`Stop`, `Ask about this`, `Clear caches` |
| Many (200) | Terminal tabs cap at 12 active PTYs per session (older closed logs stay listed in `LazyHStack`, folded after 8). `t3.json` caps at 50 actions (search above 12). Space lists top 10 folders plus `and 190 more`. | `Close tab`, `Show all`, `Clear caches` |
| An error | PTY exit/spawn error, untrusted command refusal (403), setup failure (`missing pnpm`, Git < 2.35 for sparse patterns, submodule auth failure), or clear failure: `ProblemLine`/`NoticeLine` in `HG.bad` stating what failed and that copy files stayed safe. | `Retry`, `Open output`, or `Dismiss` |
| Very long name | Tab titles truncate tail at 18 chars; action names wrap 2 lines; `cwd` and commands truncate middle with full path in `.help` / VoiceOver. | Same; buttons keep full label |
| Large text | Drawer header and tab bar scroll horizontally; `TerminalKeyBar` wraps to two scrollable rows at `isAccessibilitySize` keeping 44 pt targets; action and space rows stack buttons below text. | Same |
| Phone not on same network | Relay and Tailscale carry `/ws/terminal/{id}` and action/space calls identically if `allow_terminal` is true; LAN-only pairing away from home shows `OfflineHome` (`needsLocalNetwork`). Mac `Open` for `previewUrl` is omitted on iPhone. | `Stop` stays visible on running actions; `Try again` / `Connection` if offline |
| Phone terminal not allowed | `Terminal access is off for this iPhone. Allow it on your Mac under Settings, Connection, Phones.` No shell starts and no log bytes leave the Mac. | `Close` |
| After helper restart | Live PTYs end with the helper; persisted logs reload read-only (`Previous output, shell ended`), and running detached actions reconcile with `work_projects.running()` by `pid` + `started_at`. | `Start shell` / `Stop` |

## 4. What each tap, click, and key does

Nothing runs, copies via layout command, deletes caches, grants phone access, or sends terminal text to an agent without an explicit person action.

| Trigger | Action | While under way | On failure |
| --- | --- | --- | --- |
| `⌃\`` (Mac) or `View > Terminal` | Toggles terminal drawer below `ConversationView`; opens a shell in session’s copy on first open (no command sent). | `Opening shell` | `ProblemLine` with spawn reason |
| `+` in terminal header | Opens another shell tab in the same copy folder (`POST /api/terminals`). | `Opening shell` | 409 if > 12 active PTYs; shows limit message |
| `Close` tab (`×`) | If child process runs, confirms `End running shell?`; sends `DELETE /api/terminals/{id}` (stops PTY group, deletes tab and log). Closing the drawer (`Close` / `⌃\``) or window keeps the PTY and log alive. | `Closing` | Shows `detail`; tab stays |
| `Ask about this` (Mac/iOS) | Takes selection (or last 40 lines if none), caps at 16,384 chars, scrubs via `POST /api/terminals/{id}/excerpt` (reloads project `.env` and global secrets, runs `Values.out_of` + `without_secrets`, neutralizes `</terminal_output>`), and inserts into message box draft (never sends). | `Preparing excerpt` | `ProblemLine`; draft untouched |
| `Terminal` in iOS session menu | Checks `allow_terminal` on Mac; pushes `TerminalScreen` (opens last tab or prompts `New terminal`). | `Connecting` | Shows permission-off screen or `OutOfReach` |
| `TerminalKeyBar` keys (iOS) | Sends raw escape/control bytes (`\u{1b}`, `\t`, arrows, `^C`, `^D`, `^Z`); sticky `Ctrl`/`Alt` modify the next single keypress then reset; `Kb` toggles system keyboard. | Immediate | Queued/dropped with notice if socket offline |
| `Run` action or `/` pick | If untrusted (or command/folder/layout changed since approval), shows confirmation sheet with exact command, working folder, `previewUrl`, and `Trust and run`. Otherwise calls `POST /api/project/actions/{id}/run`. | `Starting`, row shows live PID/port when up | Copy untouched; `ProblemLine` with exit code or error |
| `Stop` running action | Calls `POST /api/running/stop` using persisted `pid` and `started_at` (second press offers `Force stop`). | `Stopping` | Shows `Stopped.line` or `ProblemLine` |
| `Open` on action `previewUrl` (Mac) | Opens validated `http://` or `https://` `previewUrl` (loopback or detected port) via `Outside.open`. | Immediate | Quiet notice if invalid or refused |
| `Retry` / `Open output` on setup strip | `Retry` re-runs failed setup step (respecting trust); `Open output` opens the setup tab in the terminal drawer. | `Setting up copy` | Copy stays usable; lists exact missing step |
| `Add` action (Mac) | Opens inline form (`Name`, `Command`, optional `Preview URL`, `Run on new copy`, `Async`, `Stop on settle`, `Run on settle`); `Save` calls `POST /api/project/actions` (writes `<root>/t3.json` without trusting the command). | `Saving` | `409` on malformed `t3.json`; keeps draft |
| `Clear caches` on project page | Shows confirmation naming copy count, folders, and exact GB (`Clear 6.4 GB from 4 copies?`), noting packages must be reinstalled when reopened. Calls `POST /api/project/space/clear`. | `Clearing caches` | Refuses any path outside `copies_folder()`, containing symlinks, secrets, tracked/uncommitted files, or active/unknown running programs |
| `Allow terminal` toggle (Mac Settings) | Calls `PATCH /api/devices/{id}` (owned by `p8-1`, extended with `allow_terminal: true/false`, Mac only). Turning off immediately closes every live terminal WebSocket for that phone. | Disabled until reply | Reverts toggle, shows `ProblemLine` |

Check against the tap table in [README.md](README.md): see what needs me = 0 taps; know whether it works = 0 taps; stop it = 1 tap (`Stop` on running action, `^C` in terminal); open terminal = 1 key (`⌃\`` on Mac) or 2 taps (iOS menu); run trusted action = 1 tap on project page (or `/` + Return); clear caches = 2 taps (button + confirm).

### Key table for pages beside the conversation (owned by `t6`)

All Step 6 to 8 pages beside the conversation (and sibling global places) take their keys from this single clash-free table, mirrored into `mac/Hypergravity/Model/AppCommand.swift` and `i8-3a`'s `shared/Resources/default-keybindings.json`. `ModelTests.testNoTwoCommandsShareAKey` checks every entry against `MainMenu.swift`.

| Page or command | Key | Owner | Note |
| --- | --- | --- | --- |
| Changes | `⌘⌥1` | Existing | `SidePanel` tab |
| Plan | `⌘⌥2` | Existing | `SidePanel` tab |
| Files | `⌘⌥3` | Existing | `SidePanel` tab |
| Checks and Proof | `⌘⌥4` | Existing / `v6-8c` | `Proof` lives inside `ChecksView` |
| `.env` | `⌘⌥5` | Existing | `SidePanel` tab |
| Agreed bar | `⌘⌥6` | `l5-9` | Toggle bar above conversation |
| Preview | `⌘⌥7` | `v6-8c` | `SidePanel` tab (also has `Proof` button) |
| Terminal drawer | `⌃\`` | `t6-6a` | Below conversation (`⇧⌘T` stays external Terminal.app) |
| Why is this line here? | `⌘⌥Y` | `s4-9` | Focused line in Changes or Files |
| Rules | `⌃⌘R` | `r7-6b` | Top-level place (avoids `⌘⌥7` Preview and macOS `⌘⌥8` Zoom) |
| Decisions | `⌘⌥J` | `a8-7b` | Decision queue across projects |
| Dictation | `⌘⌥M` | `a8-7b` | Message box mic toggle |
| Read aloud | `⌃⌘L` | `a8-7b` | Speaks last answer or summary |
| Places (was This Mac) | `⌘0` | Existing / `p8-8` | Top-level place |
| List order (`By state` / `By project`) | `⌘⌥G` | `l2-6` | Sidebar toggle |
| Later / Archive | `⇧⌘L` / `⇧⌘E` | `l2-6` | Selected session |
| Previous / next session | `⌥⌘↑` / `⌥⌘↓` | `l2-6` | Current list order |
| Clash, Main, PR, Race | None | Existing / `s4-9` / `l5-9` | Conditional `SidePanel` tabs opened from fact strip or row |
| Window capture | None (armed `⌘⇧`-click) | `d6-4a` | Button or `⌘K` arms capture; `Esc` cancels |

Known Step 2 clash outside these ten plans: `project-page.md` (`p2-5`) and `list.md` (`l2-6`) both claim `⌥⌘P` (`Open project` vs `Pin`). No Step 6 to 8 plan assigns `⌥⌘P`.

## 5. Data

### Existing routes and code reused

- `GET /api/projects`, `GET /api/project`, `PATCH /api/project`, `GET /api/running`, `POST /api/running/stop` (`work_projects.py`). Add `WorkProjects.running_strict([root])` (raises `EngineProblem` when engine is absent or errors, unlike `running()` which returns `[]`), include active `running_actions` folders in `WorkProjects._folders(None)`, and mark the matching `(pid, started_at)` row ended after `stop()` confirms `has_ended`.
- `files/where.py` (`files_with_keys`, `bring_keys`, `clone`), `files/hiding.py` (`Values` plus new `Values.merge`, `Stream` plus `Stream.flush_idle`, `without_secrets`, `looks_secret`), `files/net.py` (`get_global_values`), `project_text.py` (`_is_secret`, `_END_TAG` pattern).
- `git_work.py` (`TOOL_FOLDERS`, `_BUILT_FROM`, `copies_folder`, `make_copy`, `remove_copy`), `local_api.py` (`require_this_mac`), `devices.py` (`Devices.summary`), `projects.py` (`Project`).

### New routes and WebSocket

All routes declare `allow(scope)` using `p8-1`'s `rights.py` (`verify_route_scopes(app)` fails closed on any untagged route). `GET /api/project/actions`, `GET /api/project/space`, and `GET /api/sessions/{id}/setup` use `allow("look")` and reuse `p2-1b`'s `realpath` known-project check (matching `files/api.py:119-123`), returning `403` `words.NO_KNOWN_PROJECT` for unknown folders on paired phones. `/api/terminals*`, `WS /ws/terminal/*`, `POST /api/project/actions/{id}/run`, `POST /api/project/space/clear`, and `POST /api/sessions/{id}/setup/retry` use `allow("all")` and also enforce `require_terminal_access` (`rights == "all"` and `devices.allows_terminal(phone_id) == True`, else `403` `words.TERMINAL_NOT_ALLOWED`). `POST /api/project/actions` uses `allow("mac_only")`. `PATCH /api/devices/{device_id}` is owned by `p8-1` (`allow("mac_only")` in `local_api.py`); `t6-3a` extends its request body with optional `allow_terminal: bool | None = None` and registers a socket-closing callback on `devices`. Approving an untrusted `trust_hash` works on this Mac or from a phone that already holds `rights == "all"` and `allow_terminal`.

| Route | Caller | Purpose |
| --- | --- | --- |
| `GET /api/terminals?session=` | Mac, allowed phone | Lists live tabs and persisted logs for the session copy |
| `POST /api/terminals` | Mac, allowed phone | Body `{"session_id", "title"?, "cols": 80, "rows": 24}` -> spawns login `$SHELL` PTY in session’s copy (`T3CODE_PROJECT_ROOT`, `T3CODE_WORKTREE_PATH` set, Hypergravity secret env vars stripped) |
| `GET /api/terminals/{id}/log?tail_bytes=262144` | Mac, allowed phone | Returns scrubbed persisted scrollback bytes for reopen/restart |
| `POST /api/terminals/{id}/excerpt` | Mac, allowed phone | Body `{"text"?: str, "lines": 40}` -> reloads project `.env` and `get_global_values()`, scrubs via `Values.out_of` + `without_secrets`, caps 16,384 chars, neutralizes `</terminal_output>` (matching `project_text._END_TAG`), returns `{"text": "<terminal_output>...</terminal_output>"}` |
| `DELETE /api/terminals/{id}?keep_log=false` | Mac, allowed phone | Ends PTY process group (`SIGTERM` then `SIGKILL`), optionally deletes log |
| `WS /ws/terminal/{id}` | Mac, allowed phone | JSON text frames only (reuses `channel.py` and `MacChannel.swift` `b"M"`/`b"T"` untouched, no `CHANNEL.md` change): client sends `{"type":"input","data":"<base64>"}` and `{"type":"resize","cols":120,"rows":32}`; helper sends `{"type":"output","data":"<base64>"}`, `{"type":"ready","is_history":false}`, `{"type":"exit","code":0}`. Phone opens via `W` frame on `MacChannel` (matches `/ws/files`). |
| `GET /api/project/actions?path=` | Mac, known-project phone | Parses `t3.json` or suggests actions (`package.json`, `Makefile`, `pyproject.toml`, `Package.swift`), reconciles `running_actions` via `running_strict([root])` (keeps rows active on `EngineProblem` with a warning; accepts only `http://` or `https://` `previewUrl`) |
| `POST /api/project/actions` | **This Mac only** (`require_this_mac`) | Body `{"path", "name", "command", "preview_url"?, "run_on_create"?: bool, "async"?: bool, "stop_on_settle"?: bool, "run_on_settle"?: bool}` -> creates or appends to `<root>/t3.json` (`scripts[]`, max 50, `409` on malformed JSON), without adding `approved_actions` trust |
| `POST /api/project/actions/{id}/run` | Mac, allowed phone | Body `{"path", "session_id"?, "trust_hash"?: str}`. Refuses `403` if untrusted and `trust_hash` missing or mismatched (hash covers command, folder, layout, and previewUrl). Saves `running_actions` row if long-running (`preview_url` or detached). |
| `GET /api/sessions/{id}/setup` | Mac, phone | Latest setup run state, step, missing items, `terminal_id` |
| `POST /api/sessions/{id}/setup/retry` | Mac, allowed phone | Body `{"trust_hashes"?: [str]}` -> re-runs failed setup steps |
| `GET /api/project/space?path=` | Mac, known-project phone | Copy count, `total_bytes`, `clearable_bytes`, clearable folders (only symlink-free folders strictly inside `copies_folder()` matching `TOOL_FOLDERS`/`CACHEDIR.TAG`/`_BUILT_FROM` with zero tracked/uncommitted files and full recursive walk rejecting `project_text._is_secret` and `".local"`) |
| `POST /api/project/space/clear` | Mac, allowed phone (known project) | Body `{"path", "folders": [str], "confirm": true}` -> requires `running_strict([root])` to succeed (`409` if unavailable or busy), re-verifies symlink-free containment strictly inside `copies_folder()`, no tracked/uncommitted files, and full secret walk before deleting; returns freed bytes |
| `PATCH /api/devices/{device_id}` (extended from `p8-1`) | `mac_only` | Optional `allow_terminal: bool` alongside `rights` -> updates device config, closes open terminal sockets if `false` or if `rights` drops below `all` |

### `t3.json`, `.worktreeinclude`, and lifecycle hooks

Read `<root>/t3.json` exactly as T3 Code writes it: `$schema`, `defaultThreadEnvMode` (`"worktree"` -> `copy`, `"local"` -> `folder`, exposed on `GET /api/project` as `default_env_mode` so Mac/iPhone pre-select new sessions; explicit user toggle always wins), `worktreeSubmodules` (`"recursive"` default, `"top-level"`, `"none"`), `worktreeSparsePatternsPath` (repo-relative non-cone sparse-checkout file, requires Git 2.35+), `worktreeLayout` (`{"create": str, "remove": str}`, each trusted once by SHA-256 in `approved_layout`), `ignoreRepositories` (passed through for `m6`), and `scripts[]` (up to 50): `name`, `command`, `icon` (ignored visually), `runOnWorktreeCreate`, `async`, `stopOnSettle`, `runOnSettle`, `previewUrl`, `autoOpenPreview`.
- **Copy creation (`main.py:create_session`, `work_landing.py:made_ready`)**: replace their direct `bring_keys` calls with `copy_setup.run_after_make`, which runs (1) `worktreeSparsePatternsPath` + `worktreeSubmodules` (or trusted `worktreeLayout.create`), (2) `.env*` via `files/where.py:bring_keys`, (3) remaining ignored `.worktreeinclude` files (must be Git-ignored, `O_NOFOLLOW` refusing escapes outside root, `.git/`, and non-env `project_text._is_secret` paths), and (4) trusted `runOnWorktreeCreate` scripts (`T3CODE_PROJECT_ROOT`, `T3CODE_WORKTREE_PATH`). Wait for `async: false` steps; on failure, keep copy usable and report the exact missing item or exit code.
- **Settle and removal**: when `WorkKeeper` transitions a session into `in_main` (once per landed commit tip via `settled_tip`) and before `WorkLander.clean_up`, call `copy_setup.on_settled`: `stopOnSettle` stops only `running_actions` rows matching both `session_id` and `folder == copy_path`; `runOnSettle` runs only when its `trust_hash` matches `Project.approved_actions` (else skips with a note). `remove_copy` runs `worktreeLayout.remove` only when its SHA-256 matches `approved_layout["remove"]`; otherwise skips it and warns.
- **Delete session and shutdown**: `delete_session` (`main.py:790-820`) calls `await terminals.close_session(session_id, remove_logs=True)` before removing the copy (kills live PTY process groups and removes `~/.hypergravity/terminals/<session_id>/`). `lifespan` `finally` (`main.py:456-470`) calls `await terminals.close_all()` (kills live PTY groups, keeps persisted logs, leaves detached `running_actions` servers alive).
- **Suggestions**: when `t3.json` is absent, suggest actions read-only from `package.json` (`scripts`), `Makefile` (targets), `pyproject.toml` (`project.scripts` / pytest), and `Package.swift` (`swift build`, `swift test`, `swift run`).

### SQLite tables and secret scrubbing

- `terminals(id PRIMARY KEY, session_id, cwd, title, cols, rows, status, exit_code, log_path, created_at, updated_at)`
- `running_actions(id PRIMARY KEY, project, session_id, folder, action_id, name, command, preview_url, pid, started_at, created_at)` (reconciled via `running_strict([root])`; rows remain active if the engine fails or is missing).
- `copy_setup_runs(copy_path PRIMARY KEY, session_id, state, step, line, missing_json, settled_tip, terminal_id, updated_at)`
- `Project` adds `approved_actions: dict[str, str]`, `approved_layout: dict[str, str]`, `default_env_mode: Literal["copy", "folder"] | None`.
- `config.devices[id]` adds `allow_terminal: bool = False`.
- **Scrubbing**: each terminal owns a `files/hiding.Values` synced via public `Values.merge()` from project `files_with_keys` (refreshed every 2 s on mtime/size/inode changes and before every log read or `/excerpt`) and `get_global_values()`. Output passes through `files/hiding.Stream` with a 150 ms idle flush (`Stream.flush_idle()`: flushes buffered prefixes shorter than `_BEGINNING` so 1-byte echo like `s` never stalls; masks prefixes `>= _BEGINNING` as `(hidden: NAME)`), then base64-encodes to the WebSocket and writes to the 2 MB capped ring log (`~/.hypergravity/terminals/<session>/<id>.log`, mode `0600`). `/excerpt` always reloads fresh `Values` before scrubbing and neutralizing `</terminal_output>`.

### Example JSON

```json
// GET /api/project/actions?path=/Users/me/harbor-api
{
  "source": "t3.json",
  "actions": [
    {"id": "dev", "name": "Dev", "command": "pnpm dev", "source": "t3.json", "trusted": true,
     "trust_hash": "a9f2...", "run_on_create": false, "async": true, "stop_on_settle": true,
     "preview_url": "http://localhost:5173", "auto_open_preview": false,
     "running": {"pid": 48210, "started_at": "2026-12-26T01:40:12Z", "ports": [5173], "seconds": 1080}}
  ],
  "warnings": []
}
// GET /api/project/space?path=/Users/me/harbor-api (decimal GB, 1e9, matching Finder)
{
  "copy_count": 4, "total_bytes": 11200000000, "clearable_bytes": 6400000000,
  "folders": [{"copy": "harbor-api-3f2a1c", "path": "node_modules", "bytes": 1825361100, "safe": true}]
}
```

### Older helper behavior

If `/api/terminals`, `/api/project/actions`, `/api/project/space`, or `/api/sessions/{id}/setup` returns `404`, apps hide the terminal drawer button, action/space sections, and setup strip without errors, and show `Copy.Terminal.updateMac` if invoked via `⌃\`` or `/term`. Missing `allow_terminal` on `devices` decodes as `false`.

## 6. Words (drafts)

Drafts live in `shared/Design/Copy.swift` (`Copy.Terminal`, `Copy.Actions`, `Copy.Setup`, `Copy.Space`) and `server/hypergravity_server/words.py`, marked `// words: draft` or `# words: draft`. Voice follows [voice.md](../voice.md): US English, sentence case, curly apostrophes and quotes, no em dashes, no exclamation marks, no periods on headings/lines/buttons, periods on notes and errors.

| Place / key | Draft text | Max |
| --- | --- | --- |
| `Copy.Terminal.title` / `newTab` / `close` | `Terminal` / `New terminal` / `Close` | 18 |
| `Copy.Terminal.askAbout` | `Ask about this` | 18 |
| `Copy.Terminal.opening` / `previousOutput` | `Opening shell` / `Previous output, shell ended` | 36 |
| `Copy.Terminal.startShell` / `endShellAsk` | `Start shell` / `End running shell?` | 24 |
| `Copy.Terminal.phoneOff` | `Terminal access is off for this iPhone. Allow it on your Mac under Settings, Connection, Phones.` | 120 |
| `Copy.Terminal.allowPhone` / `allowPhoneNote` | `Allow terminal` / `Gives this phone full shell access on your Mac. Turn off anytime to disconnect.` | 96 |
| `Copy.Terminal.updateMac` | `Update Hypergravity on your Mac to use the terminal.` | 64 |
| `Copy.Actions.title` / `fromT3` / `suggested` | `Actions` / `From t3.json` / `Suggested` | 20 |
| `Copy.Actions.empty` | `No actions configured. Add t3.json or use suggestions.` | 64 |
| `Copy.Actions.run` / `stop` / `open` / `add` | `Run` / `Stop` / `Open` / `Add` | 10 |
| `Copy.Actions.addTitle` / `addSave` / `addNote` | `Add action` / `Save action` / `Saves to t3.json. Asks before first run.` | 56 |
| `Copy.Actions.trustAsk(_ name:)` | `Allow “\(name)” to run on your Mac?` | 56 |
| `Copy.Actions.trustNote` / `trustRun` | `Runs this exact command in the project folder. Changes to t3.json ask again.` / `Trust and run` | 90 |
| `Copy.Setup.running(_ step:)` | `Setting up copy, running \(step)` | 56 |
| `Copy.Setup.failed(_ why:)` | `Setup failed: \(why). Copy is ready.` | 80 |
| `Copy.Setup.openOutput` / `retry` | `Open output` / `Retry` | 16 |
| `Copy.Space.title` / `clearCaches` | `Disk space` / `Clear caches` | 18 |
| `Copy.Space.summary(_ n:, _ size:)` | `\(n) copies use \(size)` (`1 copy uses \(size)` for 1) | 40 |
| `Copy.Space.clearable(_ size:)` | `\(size) in package and build folders, work stays safe` | 64 |
| `Copy.Space.clearAsk(_ size:, _ n:)` | `Clear \(size) from \(n) copies?` | 48 |
| `Copy.Space.clearNote` | `Removes only reinstallable package and build folders. Uncommitted work stays untouched.` | 100 |
| `Copy.Space.empty` / `andMore(_ n:)` | `No extra copies on disk.` / `and \(n) more` | 36 |
| `words.TERMINAL_NOT_ALLOWED` | `Terminal access isn’t enabled for this phone.` | 56 |
| `words.TOO_MANY_TERMINALS` | `At most 12 terminals can run in one session. Close one first.` | 72 |
| `words.SPARSE_NEEDS_NEWER_GIT` | `Sparse patterns need Git 2.35 or newer` | 48 |
| `words.BAD_T3_JSON` | `t3.json couldn’t be read. Fix it before adding an action.` | 64 |
| `words.ENGINE_UNAVAILABLE` | `Can’t check running programs right now. Try again shortly.` | 64 |

## 7. Pieces to build

Each piece fits in one sitting (600 lines at most with tests). Short plan name: `t6`.

| # | Title | After | Files | Done when | Tests |
| --- | --- | --- | --- | --- | --- |
| 1a | PTY manager, `Stream` flush, and scrubbed logs | none | `server/hypergravity_server/files/hiding.py`, `server/hypergravity_server/terminal.py` (new), `server/tests/test_terminal.py` (new) | Adds `Values.merge()` and `Stream.flush_idle()` (150 ms flush for `< _BEGINNING` echo, masks `>= _BEGINNING`); stdlib PTY spawns `$SHELL` with resize, alt-screen passthrough, 12-per-session cap, 2 MB mode-0600 logs, mtime/global secret refresh, `close_session`/`close_all`, and `/excerpt` reloading `Values` + neutralizing `</terminal_output>` | `server/tests/test_terminal.py` |
| 1b | `t3.json`, `.worktreeinclude`, and suggestions | none | `server/hypergravity_server/project_config.py` (new), `server/tests/test_project_config.py` (new) | Reads exact T3 Code `t3.json` fields, writes `scripts[]` safely (`409` on malformed JSON), computes command/layout SHA-256 trust hashes, parses `.worktreeinclude` (ignoring non-ignored paths, symlinks escaping root, and `project_text._is_secret` non-env paths), and suggests actions from `package.json`, `Makefile`, `pyproject.toml`, and `Package.swift` | `server/tests/test_project_config.py` |
| 1c | Copy setup runner and disk-space cleaner | t6-1b, s4-2 | `server/hypergravity_server/copy_setup.py` (new), `server/tests/test_copy_setup.py` (new) | Handles `worktreeSubmodules`, Git >= 2.35 `worktreeSparsePatternsPath`, trusted `worktreeLayout.create`/`remove`, `files/where.py:bring_keys` for `.env*`, non-env `.worktreeinclude` copy, trusted `runOnWorktreeCreate`/`runOnSettle`, failure reporting with copy kept usable, and strict space scan/clear (no symlinks, strictly inside `copies_folder()`, zero tracked/uncommitted files, full walk checking `project_text._is_secret` and `".local"`) | `server/tests/test_copy_setup.py` |
| 2 | DB tables, phone terminal flag, and trust fields | p8-1, l5-5a, s4-2, t5-2b, w5-8a, l2-4, n2-3, f2-1 | `server/hypergravity_server/db.py`, `server/hypergravity_server/devices.py`, `server/hypergravity_server/config.py`, `server/hypergravity_server/projects.py`, `server/hypergravity_server/words.py`, `server/tests/test_terminal_perms.py` (new) | Adds `terminals`, `running_actions`, and `copy_setup_runs` (with `settled_tip`) tables; `Project` trust/default fields; `allow_terminal` (default `False`, effective only when `rights == "all"`) in `config.devices` and `Devices.summary()`; helper draft strings | `server/tests/test_terminal_perms.py` |
| 3a | Terminal HTTP and WebSocket routes with phone gate | p8-1, t6-1a, t6-2, l5-6, w5-7b, l2-4 | `server/hypergravity_server/terminal_api.py` (new), `server/hypergravity_server/local_api.py`, `server/hypergravity_server/main.py`, `server/tests/test_terminal_api.py` (new) | Exposes `/api/terminals*` and base64-JSON `WS /ws/terminal/{id}` (no `channel.py` change) with `allow("all")` and `require_terminal_access`; extends `p8-1`'s `PATCH /api/devices/{id}` (`allow("mac_only")`) in `local_api.py` with `allow_terminal`; revoking closes active phone sockets; hooks `delete_session` (`close_session(..., remove_logs=True)`) and `lifespan` `finally` (`close_all()`) | `server/tests/test_terminal_api.py` |
| 3b | Actions, setup hooks, space API, and restart reconciliation | p8-1, t6-1c, t6-3a, l5-7, p2-1b | `server/hypergravity_server/actions_api.py` (new), `server/hypergravity_server/git_work.py`, `server/hypergravity_server/work_projects.py`, `server/hypergravity_server/work_keeper.py`, `server/hypergravity_server/work_landing.py`, `server/hypergravity_server/main.py`, `server/tests/test_actions_setup.py` (new) | Registers `/api/project/actions*` (`GET` `allow("look")`, `POST` `Add` `allow("mac_only")`, `run` `allow("all")` + `require_terminal_access`), `/api/project/space*` (`GET` `allow("look")`, `clear` `allow("all")` + `require_terminal_access`), `/api/sessions/{id}/setup*` (`GET` `allow("look")`, `retry` `allow("all")` + `require_terminal_access`) with `p2-1b` known-project phone guard; replaces duplicate `bring_keys` calls in `create_session` and `made_ready` with `copy_setup.run_after_make`; adds `running_strict`, session-less `_folders(None)`, and `stop` cleanup; wires trusted `worktreeLayout.remove`, `default_env_mode`, and `on_settled` (`stopOnSettle` scoped by `session_id` + `copy_path`, `runOnSettle` trust-gated) on `in_main` | `server/tests/test_actions_setup.py` |
| 4 | Shared models, action/space state, socket, and key bar model | p2-2, l5-8, t5-3d | `shared/Models/TerminalWork.swift` (new), `shared/Models/ProjectActions.swift` (new), `shared/Networking/TerminalSocket.swift` (new), `shared/Networking/TerminalCalls.swift` (new), `shared/Design/Copy.swift`, `tests/Tests/SharedTests/TerminalWorkTests.swift` (new) | Pure Foundation models decode kindly (404 degradation), encode/decode base64 JSON terminal frames over existing `MacChannel`, track tabs, setup strip, trust hash gating, `default_env_mode`, space formatting (`4 copies use 11.2 GB`), sticky `Ctrl`/`Alt` keys, and `Ask about this` excerpts | `tests/Tests/SharedTests/TerminalWorkTests.swift` |
| 5 | Shared terminal renderer protocol, stand-in, and project sections | t6-4, p2-3 | `shared/Terminal/TerminalEmulatorView.swift` (new), `shared/Terminal/TerminalKeyBar.swift` (new), `shared/Terminal/TerminalDrawer.swift` (new), `shared/Project/ProjectActionsSection.swift` (new), `shared/Project/ProjectSpaceSection.swift` (new), `tests/Tests/SharedTests/TerminalKeyBarTests.swift` (new) | Defines `TerminalRenderer` protocol, `TerminalRendererRegistry.make` factory hook (defaulting to `PlainTerminalView`), and plain-text `PlainTerminalView` stand-in (no `SwiftTerm` dep); `TerminalKeyBar` handles phone keys and 44 pt accessibility sizing; shared sections follow `shared/Design` rules | `tests/Tests/SharedTests/TerminalKeyBarTests.swift` |
| 6a | Mac terminal drawer, Control-backtick, `/`, and setup strip | t6-3b, t6-5, l5-9, p2-5, w5-9, l2-6 | `mac/Hypergravity.xcodeproj/project.pbxproj`, `mac/Hypergravity/Views/TerminalPane.swift` (new), `mac/Hypergravity/Views/ConversationView.swift`, `mac/Hypergravity/Model/WindowModel.swift`, `mac/Hypergravity/Model/AppCommand.swift`, `mac/Hypergravity/App/Commands.swift`, `mac/Hypergravity/App/MainMenu.swift`, `mac/Tests/TerminalMacTests.swift` (new) | Registers Control-backtick from the Section 4 key table (`AppCommand.terminal` in `AppCommand.Group` and exhaustive `Commands.swift` switches so `ModelTests.testEveryCommandIsOnTheKeyboardPageOnce` passes), drawer below `ConversationView` using `PlainTerminalView`, setup strip, `/` project actions, and `Ask about this` draft insertion. By hand: open the terminal drawer with Control-backtick, type commands, and resize the pane. | `mac/Tests/TerminalMacTests.swift` |
| 6b | Mac project actions, disk space, and phone permission UI | t6-3b, t6-5, l5-9, p2-5, w5-9, l2-6, n2-4, f2-5 | `mac/Hypergravity/Model/Pairing.swift`, `mac/Hypergravity/Model/MacAPI.swift`, `mac/Hypergravity/Views/ProjectView.swift`, `mac/Hypergravity/Views/SettingsView.swift`, `mac/Hypergravity/Model/AppModel.swift`, `mac/Tests/ModelTests.swift` | Decodes `PairedPhone.allowTerminal` and adds `setPhoneTerminal` in `MacAPI.swift`; `ProjectView` shows `Actions` (`Add`, `Open`, `Stop`) and `Disk space` (`Clear caches` confirm); `SettingsView` `Phones` lists every paired phone with Mac-only `Allow terminal` toggle. By hand: add an action, toggle Allow terminal for a paired phone, and confirm Clear caches. | `mac/Tests/ModelTests.swift` |
| 7 | iPhone terminal screen, key bar, actions, and space | t6-3b, t6-5, l5-10, p2-6, t5-4b | `ios/Hypergravity.xcodeproj/project.pbxproj`, `ios/Hypergravity/Views/TerminalScreen.swift` (new), `ios/Hypergravity/Views/ChatScreen.swift`, `ios/Hypergravity/Views/Composer.swift`, `ios/Hypergravity/Views/ProjectScreen.swift`, `ios/Hypergravity/App/Navigator.swift`, `ios/Hypergravity/App/AppState.swift`, `tests/Tests/SharedTests/TerminalRouteTests.swift` (new) | Uses `PlainTerminalView` stand-in, session menu `Terminal`, `TerminalKeyBar`, permission-off view, `Ask about this`, setup strip, `/` actions + `/term` in `Composer.swift`, and `ProjectScreen` actions/space. By hand: open Terminal on an iPhone and tap Esc, Tab, Ctrl+C, and arrow keys. | `tests/Tests/SharedTests/TerminalRouteTests.swift` |
| 8 | `hyg` terminal, actions, setup, and space commands | t6-3b, l5-11 | `server/hypergravity_server/hyg/mac.py`, `server/hypergravity_server/hyg/terminal.py` (new), `server/hypergravity_server/hyg/actions.py` (new), `server/hypergravity_server/hyg/setup.py` (new), `server/hypergravity_server/hyg/space.py` (new), `server/hypergravity_server/hyg/__main__.py`, `server/hypergravity_server/hyg/words.py`, `server/tests/test_hyg_terminal.py` (new) | Adds `Mac.terminal(terminal_id)` for `/ws/terminal/{id}` in `hyg/mac.py`; puts `hyg terminal`, `hyg actions` (with `run NAME`), `hyg setup`, and `hyg space [--clear]` in separate files with one line each in `__main__.py`, `--json`, TTY confirmation before trust or cache removal, and exit codes | `server/tests/test_hyg_terminal.py` |
| 9 | Add SwiftTerm terminal renderer (needs the library) | t6-5, t6-6a, t6-7 | `shared/Terminal/SwiftTermView.swift` (new), `mac/Hypergravity/App/Main.swift`, `ios/Hypergravity/App/HypergravityApp.swift`, `mac/licenses/swiftterm.txt` (new), `mac/project.yml`, `ios/project.yml`, `mac/Hypergravity.xcodeproj/project.pbxproj`, `ios/Hypergravity.xcodeproj/project.pbxproj` | Adds MIT `SwiftTerm` SPM package, conforms to `TerminalRenderer` under `#if canImport(SwiftTerm)`, and registers `SwiftTermView` into `TerminalRendererRegistry.make` in `Main.swift` and `HypergravityApp.swift` so `TerminalEmulatorView` uses it automatically (tested via factory registration); keeps `tests/Package.swift` dependency-free; records license in `mac/licenses/swiftterm.txt`; nothing else waits for this piece. By hand: confirm full-screen colors, scrollback, and copy/paste in SwiftTerm on Mac and iPhone. | `tests/Tests/SharedTests/TerminalKeyBarTests.swift` |

## 8. Left out on purpose, not certain, and expectations for sibling plans

**Left out on purpose:**
- **Sending terminal commands from agents automatically**: agents never open a PTY or read terminal output without the person pressing `Ask about this`.
- **Keeping live PTY processes alive across a full helper crash/restart**: detaching into `tmux` or a separate PTY broker daemon adds weight and extra failure modes; persisted logs stay readable and detached action servers keep running and reconcile by `(pid, started_at)`.
- **Project icons (`t3.json` `iconPath`) and action icons (`scripts[].icon`)**: `capabilities.md` keeps projects and actions text-only (no icons, name only).
- **Auto-opening preview panes inside the app**: opening `previewUrl` directly in the browser on Mac works now; embedded browser preview belongs to `v6`.
- **Custom keybindings or font/theme overrides for SwiftTerm**: terminal follows `HG` palette and `Geist Mono`; custom key commands belong to Step 8.
- **Clearing `node_modules` via automatic background cron**: clearing always asks for an explicit yes so reopening a copy never surprises the person with a reinstall.

**Not certain:**
- **Exact `t3.json` schema drift**: field names above match T3 Code’s current `t3.codes/schema/t3.json` (`scripts`, `runOnWorktreeCreate`, `async`, `stopOnSettle`, `runOnSettle`, `previewUrl`, `autoOpenPreview`, `worktreeSubmodules`, `worktreeSparsePatternsPath`, `worktreeLayout`, `ignoreRepositories`, `defaultThreadEnvMode`); re-check against the live schema file before Piece 1b locks validation so unknown future keys warn instead of failing.
- **Secret scrubbing inside ANSI redraw sequences**: inline replacement changes string length inside `vim` or progress-bar cursor math, and flushing a partial secret prefix shorter than `_BEGINNING` after 150 ms trades byte-by-byte leak resistance for responsive interactive echo; persisted logs and `/excerpt` re-scrub full buffers with `Values.out_of`. Test with real `.env` values in `test_terminal.py`.
- **Sparse-checkout compatibility with `EngineKit` landing/proof**: confirm in `t6-1c` tests that `facts` and `prove` report no false missing lines on sparse copies.
- **SwiftTerm version pin**: confirm the latest 2.x (or 1.x) tag supporting Swift 5.9, macOS 14, and iOS 17 when adding the SPM URL in `t6-9`.

**Expected from sibling Step 6 to 8 contracts:**
- **`preview.md` (`v6`)**: consume `actions[].preview_url` and `auto_open_preview` (plus `running_actions.ports`) from `GET /api/project/actions` to open running dev servers inside the embedded Preview tab; share the same `Open` handler without running a second process scanner (opening in the system browser when `v6` is absent).
- **`several.md` (`m6`)**: consume `t3.json` `ignoreRepositories` parsed by `project_config.py` (`t6-1b`), and run `copy_setup.run_after_make` (`t6-1c`) per repository inside a multi-repo copy (grouping space usage in `GET /api/project/space`).
- **`documents.md` (`d6`)**: no dependency expected; document previews stay in `Files`.
- **`rules.md` (`r7`) and `night.md` (`g7`)**: may invoke only already-trusted action IDs (never untrusted `t3.json` commands or `worktreeLayout` commands unattended), and should skip `Clear caches` automatically unless explicitly opted in.
- **`speaking.md` (`a8`) and `glance.md` (`g8`)**: may summarize running actions and setup failures from `GET /api/project/actions` and `GET /api/sessions/{id}/setup`; keep terminal output excluded from dictation/summaries.
- **`places.md` (`p8`)**: owns `rights.py` (`p8-1`) and `PATCH /api/devices/{id}`; route `/ws/terminal/{id}`, `allow_terminal` (only when `rights == "all"`), and `running_actions` per remote Mac.
- **`moving-in.md` (`i8`)**: keep imported sessions without auto-executing `t3.json` setup until the person trusts the repository’s commands; mirror the Section 4 key table in `shared/Resources/default-keybindings.json` (`i8-3a`); wrap `Copy.swift` and `words.py` last (`i8-2a..2g`).
