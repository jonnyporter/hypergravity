# Step 7 contract: rules

First part of step 7 in [the design notes](../contracts.md). Covers workflows as readable step files, fixed-time runs (new or same session, quiet when nothing happened), signed web messages through `relay/`, GitHub issue and pull request triggers polled with `gh`, and accepting a repeated-correction suggestion as a rule (`night.md` owns detection, night shift, and the weekly page). Short plan name: `r7`.

## 1. What it is for

Rules run recurring or event-driven work from one plain sentence that Hypergravity turns into editable parts, checks against the last three times it would have run, and saves only after a single yes. Every rule lives as a readable file in the project, works in its own copy, stops on budgets or three failures, survives crashes and full disks without repeating irreversible actions, and can be halted at once with one switch. External text from issues, pull requests, or web messages stays bounded data and can never widen what a rule may do.

What a person can do here that they cannot do today:
- Write or say a sentence like “Every weekday at 8, look at new issues and prepare a fix for the easy ones”, review the parsed parts and last three run times, and turn it on with one tap.
- Trigger work from schedules (with time zone, summer time, and sleep policies), local events (check failed on `main`, branch merged, agent limit reset), GitHub polling via `gh`, or signed web messages routed through `relay/` with batching.
- Inspect every rule as `.hypergravity/rules/<slug>.toml` in Files, hold risky steps (`merge`, `push`, `publish`, `send`, `buy`, `delete`, changing rules) for exact approval, and turn a repeated-correction suggestion into an `AGENTS.md` line or rule file.

## 2. What one sees

Rules is already one of the four top-level places in [the design notes](../contracts.md) (Work, Project, This Mac, Rules), so no fifth place is added. Look stays unchanged: near black (`HG.background`), Newsreader serif (`TypeStyle.brand`) only for `Hypergravity`, Geist and Geist Mono everywhere else, one filled `HG.accent` button per screen, thin `Rule()` lines instead of boxes or cards, no decorative icons, no badges, and no emoji.

### Mac (1,100 pt wide: 270 pt `Sidebar`, 830 pt `RulesView` centered to 720 pt)

```text
+---------------------------+-----------------------------------------------------------------+
| Hypergravity          (+) | Rules                        All rules [ on ]      [ New rule ] |
|                           |-----------------------------------------------------------------|
| (O) This Mac              | Waiting for you                                                 |
|     Qwen3 14B             | * Triage new issues                                 Held 14m    |
|     18.4 of 36 GB free    |   Waiting to post comment on issue 91                           |
|                           |   Review                                                Cancel  |
| Projects                  |-----------------------------------------------------------------|
| > harbor-api              | Suggestions                                                     |
|                           | o Single quotes in tests                           3 sessions   |
| Rules     2 on, 1 waiting |   Add to harbor-api AGENTS.md                                   |
|                           |   Review                                               Dismiss  |
| NEEDS YOU                 |-----------------------------------------------------------------|
| * Triage new issues  14m  | Active                                                          |
|   Waiting to comment...   | o Triage new issues                                    [ on ]   |
|                           |   Weekdays 8:00 AM, harbor-api, Codex, own copy                 |
| READY                     |   Today 8:00 AM, drafted fix for issue 91                       |
| o Rate limits         2h  |-----------------------------------------------------------------|
|   34 checks passed        | o Main check watch                                     [ on ]   |
|                           |   When a check fails on main, harbor-api, Qwen3 14B             |
| WORKING                   |   Yesterday 4:12 PM, nothing to do                              |
| ~ Importer fix       0:48 |-----------------------------------------------------------------|
|                           | Paused                                                          |
| DONE                      | x Nightly docs audit                                  [ off ]   |
| v Retry backoff     11:20 |   Failed 3 times, stopped. Last error: timed out                |
|                           |   Open file                                            History  |
| Search    Phone connected |                                                                 |
+---------------------------+-----------------------------------------------------------------+
```

**New rule** opens inside the same right column (back button `Rules`): one-sentence field, outlined `Preview rule`, rule-divided editable sections (`When`, `Where`, `Who`, `May do`, `Stop when`), a `Would have run` block listing the last three times with time zone and DST note, the fixed hard-limits sentence, and the screen’s single filled button `Turn on rule`. **Rule detail** shows the parsed parts, `Open file` (reusing `window.openFile(".hypergravity/rules/<slug>.toml")`), copy-once web message address and signing secret (Mac only, shown once on creation or rotation), `History` (one line per quiet run, expandable steps), outlined `Run now`, and when a step waits for a decision, `Allow` as the single filled button with payload preview, `Deny`, and `Cancel run`.

### iPhone (393 pt wide: `RulesScreen`, pushed from `HomeScreen`)

```text
+---------------------------------------+
| <  Rules            All rules [ on ]  |
|---------------------------------------|
| Waiting for you                       |
| * Triage new issues          Held 14m |
|   Waiting to comment on issue 91      |
|   Review                      Cancel  |
|---------------------------------------|
| Suggestions                           |
| o Single quotes in tests   3 sessions |
|   Add to harbor-api AGENTS.md         |
|   Review                     Dismiss  |
|---------------------------------------|
| Active                                |
| o Triage new issues          [ on ]   |
|   Weekdays 8:00 AM, harbor-api, Codex |
|   Today 8:00 AM, drafted fix for #91  |
|---------------------------------------|
| o Main check watch           [ on ]   |
|   Check fails on main, Qwen3 14B      |
|   Yesterday 4:12 PM, nothing to do    |
|---------------------------------------|
| Paused                                |
| x Nightly docs audit        [ off ]   |
|   Failed 3 times, stopped             |
|---------------------------------------|
| [             New rule              ] |
+---------------------------------------+
```

### Parts from top to bottom

Shared views in `shared/Rules/` use only `shared/Design/` primitives (`SectionLabel`, `RowText`, `ChoiceRow`, `LinkRowLabel`, `SwitchStyle`, `NoteBox`, `Rule`, `StatusMark`, `PillButtonStyle`, `QuietButtonStyle`, `ButtonPair`, `Chevron`, `OrbitRing`, `TypeStyle`), never Mac-only `MacParts` types.

| Part | Shows | Source (route and field) | `shared/Design` part |
| --- | --- | --- | --- |
| Entry row (`Sidebar` / `HomeScreen`) | `Rules`, summary (`2 on, 1 waiting` or `All stopped`) | `GET /api/rules` (`paused_all`, `counts`) | `MacRowText` (Mac), `LinkRowLabel` (iOS), `Rule` |
| Header and kill switch | `Rules`, `All rules` switch (`on`/`off`), Mac filled `New rule` | `GET /api/rules` (`paused_all`), `POST /api/rules/pause-all` | `TopBar` / `ScreenHead`, `SwitchStyle`, `PillButtonStyle` |
| Stopped banner | `All rules are stopped.` when `paused_all == true` | `GET /api/rules` (`paused_all`) | `NoteBox` |
| Waiting for you | Held approvals, questions, post-crash `uncertain` steps, 3-failure stops | `GET /api/rules` (`waiting[]`) | `SectionLabel`, `StatusMark`, `RowText`, `QuietButtonStyle`, `Rule` |
| Suggestions | Pending `correction` or `agent` proposals with target | `GET /api/rules` (`suggestions[]`) | `SectionLabel`, `StatusMark`, `RowText`, `QuietButtonStyle`, `Rule` |
| Active / Paused list | Name, when/where/who, last run line, per-rule switch | `GET /api/rules` (`rules[]`: `name`, `summary`, `last_run`, `enabled`, `paused_reason`) | `SectionLabel`, `StatusMark`, `RowText`, `SwitchStyle`, `Rule` |
| Search and fold | Filter shown above 8 rules; paused fold after 5 (`Show all N`) | Local filter over `rules[]` | Plain `TextField`, `QuietButtonStyle`, `Rule` |
| Editor (`New rule` / `Edit`) | Sentence box, `Preview rule`, 5 editable groups, last 3 times, limits note, `Turn on rule` | `POST /api/rules/preview`, `POST /api/rules`, `PATCH /api/rules/{id}` | `SectionLabel`, `ChoiceRow`, `RowText`, `NoteBox`, `PillButtonStyle` |
| Detail and History | Parts, `Open file`, `Run now`, step journal, quiet 1-line runs, held payload + `Allow`/`Deny` | `GET /api/rules/{id}`, `GET /api/rules/{id}/runs`, `POST /api/rules/{id}/steps/{s}/decide` | `SectionLabel`, `StatusMark`, `RowText`, `Rule`, `ButtonPair`, `PillButtonStyle` |

## 3. Every state

| State | What is shown | Button |
| --- | --- | --- |
| Nothing there yet | `No rules yet.` with one sentence explaining plain-sentence rules and hard limits | `New rule` (filled) |
| Still looking | `Loading rules` with `OrbitRing` on first load; preview shows `Reading sentence` with `OrbitRing` | None while loading |
| Helper not reachable | Mac: `HelperNotice` above dimmed cached rules. iPhone: `OutOfReach` uncached, or cached read-only list + `NoticeLine` | `Try again` (filled) |
| One | Single rule row under its section, no search box, no fold link | `New rule` (filled) |
| Many (200) | Search field visible above 8 rules; `LazyVStack` rendering; Active shows 20 then `Show all N`, Paused shows 5, History paginates 50 per page | `New rule` (filled), `Show all N` |
| An error | Inline `HG.bad` sentence stating what failed, confirming files stayed safe, and next step (`gh` signed out, parse error, 409 state mismatch) | `Try again` or `Open file` |
| Very long name | Titles wrap up to 2 lines in rows, truncate middle in bar; paths truncate middle; held payloads scroll in mono block without clipping buttons | Unchanged |
| Large text | Switches, timestamps, and action pairs stack vertically at `isAccessibilitySize`; no fixed row heights; 44 pt minimum tap target on iOS | Unchanged, full width |
| Phone off same network | Over relay or Tailscale: view rules, pause all, toggle rules on/off (enabling only Mac-approved hashes), edit schedules, and approve held steps (with Face ID on gated actions). Commands, paths, budgets, `AGENTS.md` accepts, and web message secrets are Mac-only (`Finish on your Mac.`) | `Allow` (Face ID), `Pause all` |
| Extra rule states | `file_changed`: paused until diff reviewed (`Review change`); `disk_low`: paused until free space recovers (`Open project`); `uncertain`: post-crash `external_once` step (`Mark done`, `Cancel run`, never auto-retry); `paused_all`: global banner | Matching action |

## 4. What each tap, click, and key does

Nothing starts, creates, changes, enables, removes, merges, pushes, publishes, sends, buys, or deletes without an explicit person action.

| Action | Trigger | While under way | On failure |
| --- | --- | --- | --- |
| Toggle `All rules` | Click switch (`Mac`/`iOS`), or `hyg rules pause`/`resume` | `POST /api/rules/pause-all` (`paused: bool`); cancels running steps (leaving in-flight `external_once` as `uncertain`), halts timers/polls/hooks | Reverts switch, shows `HG.bad` sentence; rules stay in prior state |
| `Preview rule` | Button in `New rule` after typing sentence | `POST /api/rules/preview`; populates 5 parts + last 3 run times (deterministic parser, or loaded local model if ready; never calls cloud silently) | Keeps typed sentence, shows plain parse note so parts can be set by hand |
| `Turn on rule` | Single filled button in `New rule` / `Edit` | `POST /api/rules` or `PATCH /api/rules/{id}` with `confirm: true` and `expected_hash`; writes `.toml` atomically. Widening an enabled rule pauses it (`file_changed`) instead of refreshing `enabled_hash`; commands, paths, `project_rel`, and budget increases are Mac-only | Keeps draft open, shows 400/403/409 reason; nothing turned on |
| Toggle single rule | Row switch (`on`/`off`) | `POST /api/rules/{id}/enable` (`enabled`, `expected_hash`); enabling resets `consecutive_failures` and `alerted_stop`; rejects 409 on hash mismatch, and 403 if a phone tries to enable an unapproved or `file_changed` rule | Reverts switch; `file_changed` opens review diff |
| `Run now` | Outlined button on rule detail | `POST /api/rules/{id}/run` (`confirm: true`); creates run journal + own copy, starts step 1 | Refuses 409 if paused, `disk_low`, already running, or daily budget reached |
| `Allow` / `Deny` held step | Detail view (iOS requires fresh non-cached `FaceCheck` from `n2` for `external_once`) | `POST /api/rules/{id}/steps/{step_run_id}/decide` bound to `payload_sha256`; executes once only | 409 if payload or state moved; nothing sent twice |
| `Mark done` / `Cancel run` (`uncertain`) | Detail view after restart interrupted an `external_once` step | Records person’s verification without re-running the step | Shows error; step stays `uncertain` |
| `Review` / `Dismiss` suggestion | Row in `Suggestions` | `Review` opens `AGENTS.md` (or `CLAUDE.md` fallback) diff or `New rule` prefilled (never auto-saves); `Accept` calls `POST /api/rules/suggestions/{id}/accept` (`confirm: true`, `expected_hash`, rejects secret text with 422, Mac-only for `AGENTS.md`/`CLAUDE.md` or commands/paths/budgets); `Not now` calls `snooze` (14 days); `Never for this` calls `never` (writes `rule_dismissals`) | Refuses if target file changed or looks secret; draft kept |
| `Open file` | Button on rule detail | Opens `.hypergravity/rules/<slug>.toml` in `Files` (`openFile` / `.chatFile`) | Shows `File not found` if removed externally |
| `Rotate secret` (Mac only) | Button on web message rule detail | `POST /api/rules/{id}/hook/rotate` (`no-store`); displays new secret once | Old secret stays if write fails |
| `Delete rule` | Confirm dialog (`Delete “Triage new issues”?`) | `DELETE /api/rules/{id}` (`remove_file: bool`, default `false` removes local state/secrets only, keeps `.toml` unless ticked) | Keeps rule and file intact |
| Mac keys (`AppCommand.swift`, `MainMenu.swift`) | `⌃⌘R` opens `Rules` (from the `terminal.md` section 4 key table, avoiding `⌘⌥7` Preview and macOS `⌘⌥8` Zoom); `MainMenu.swift` routes `⌘N` to `New rule` while `window.place == .rules` (keeping global `New session` elsewhere); `Esc` closes detail/editor | Instant local navigation | None |

Tap check against [the design notes](../contracts.md): see what needs me = 0 taps (`Sidebar` / `HomeScreen` `Rules` summary shows waiting count); stop all rules = 1 tap (`All rules` switch); allow or deny a held rule step = 1 tap on Mac (2 taps on iOS with Face ID when at stake); open rule file = 1 tap from detail.

## 5. Data

### Rule file format (`.hypergravity/rules/<slug>.toml`)

**Choice and why:** one TOML file per rule under `.hypergravity/rules/<slug>.toml` (`slug` matches `^[a-z0-9][a-z0-9-]{0,62}$`). Python 3.12 includes `tomllib` in stdlib (zero new packages, no fragile indentation parsing), TOML supports comments, `[[steps]]` entries with explicit `id` survive three-way Git merges cleanly, two branches adding different rules never clash, and Files opens it directly. A canonical writer outputs fixed key order and quoted strings.

Only declarative fields live in `.toml`. **Local-only state** (`enabled`, `enabled_hash`, `hook_id`, webhook secret, cursors, failure counts, run history) stays in SQLite or `keeping.py` so `git pull` or a cloned repo can never auto-enable a rule, widen rights, or expose a secret. If `.toml` bytes differ from `enabled_hash`, the rule pauses itself (`paused_reason = "file_changed"`) until reviewed.

```toml
schema = 1
id = "triage-new-issues"
name = "Triage new issues"
sentence = "Every weekday at 8, look at new issues and prepare a fix for the easy ones."

[when]
kind = "schedule"
days = ["mon", "tue", "wed", "thu", "fri"]
time = "08:00"
zone = "America/Denver"
missed_policy = "once"

[where]
project_rel = "."
session = "new"
copy = true

[who]
agent = "codex"
model = "default"
effort = "medium"

[may_do]
mode = "agent"
commands = ["pytest"]
paths = ["src/", "tests/"]

[stop]
max_minutes = 60
max_tokens = 500000
max_runs_per_day = 6
max_consecutive_failures = 3

[[steps]]
id = "read_issues"
kind = "agent"
effect = "read_only"
prompt = "List new open issues labeled bug and pick the easiest reproducible one."
retries = 2
timeout_seconds = 1800

[[steps]]
id = "draft_fix"
kind = "agent"
effect = "local_copy"
prompt = "Fix the chosen issue in this copy and run the project checks."
when = "always"
retries = 1
timeout_seconds = 600

[[steps]]
id = "notify_summary"
kind = "notify"
effect = "read_only"
when = "on_change"
```

### Step kinds, triggers, and batching

- **Declarative step kinds** (max 20 steps per rule, no arbitrary scripting engine): `agent` (runs in own copy, or rule’s pinned copy when `session = "same"`, where `tainted_by` stays sticky across runs), `command` (chosen project checks or approved command in sandboxed copy), `ask` (question with options, holds in `Needs you`), `gate` (mandatory approval hold for a gated action), `notify` (emits summary only when `has_result == true`).
- **Schedule trigger (`schedule`)**: IANA `ZoneInfo` time zone, `days` + `time` (or restricted minute/hour/dom/month/dow fields), `missed_policy` (`"once"` default or `"skip"`). Spring-forward gap (non-existent wall time, e.g. `02:30`) runs once at the first valid time after the gap (`03:00`). Fall-back fold (ambiguous wall time, e.g. `01:30`) runs once at `fold=0`. On wake after sleep: `"once"` coalesces missed slots into one run; `"skip"` advances `next_due_at` and logs one quiet history line. Polled every 30 s on wall clock (same pattern as `WorkSteps._watch_the_clock`) and keyed by `(rule_id, slot_key)`.
- **Local event trigger (`local`)**: `check_failed` (in `rules_triggers.py`, watching target branch tip moves via `tip_of()` to run chosen project checks through the engine, plus session checks targeting `branch` in `work_checks.py`), `branch_merged` (emitted by `work_keeper.py` where `facts.is_in_main` flips true compared to `before.is_in_main`), `limit_reset` (polled via `Pacer.outlook()` in `rules_triggers.py`’s 30 s loop, persisting the last fired reset timestamp in `rules_state.last_cursor`).
- **GitHub trigger (`github`)**: polled via `gh` CLI (interval `60..3600` s, default `300` s, no server of ours). Events: `issue_opened`, `issue_labeled`, `issue_updated`, `pr_opened`, `pr_updated`, `pr_check_failed`. Optional `labels`, `author_filter` (`"any" | "collaborator" | "self"`), `branch`. First enable seeds `last_cursor` to `now`; missing/signed-out `gh` pauses with a clear error. Reuses `s4-4` GitHub CLI helpers where available.
- **Web message trigger (`webhook`) via `relay/`**: `POST /v1/hooks/{roomId}/{hookId}` (`relay/src/hooks.ts`). On connect, host sends optional `X-Wormhole-Host-Pub` (`public(decode_key(config.mac_key))`, matching `push_crypto.py:55`) and control frame `{"type": "wormhole_hooks", "hook_ids": [...], "paused": bool}` (max 100 IDs). Relay enforces: `hookId` registered (404 else), `paused` (503 `rules_paused`), raw body cap **64 KB** (413), allowlisted header cap **4 KB** (413; drops non-allowlisted headers and control chars), non-empty `delivery_id` header (`X-Hypergravity-Delivery` for `hmac_v1`, `X-GitHub-Delivery` for `github`, max 128 ASCII chars, 400 `missing_delivery_id` else), age cap **300 s** for `hmac_v1` (`X-Hypergravity-Timestamp` required, 401 `stale_timestamp`), pace cap **30/min per hook and 60/min per room** (429 with `Retry-After`). Relay seals `{hook_id, delivery_id, received_at, headers, body_b64}` with fresh ephemeral X25519+HKDF+AES-256-GCM to `mac_pub` (`info = "HG3 hook v1:" + mac_pub`, `aad = "HG3H\x01" + epk`), drops plaintext, and forwards `{"type": "wormhole_hook", "delivery_id": "...", "box": "<base64url>"}` over the room WebSocket (or queues up to 20 sealed envelopes for 24 h when offline; 429 `queue_full` beyond 20). Worst-case frame is under 129 KB; `relay.py` raises `MAX_MESSAGE` from `90_000` to `163_840` and handles `type == "wormhole_hook"` in `_heard()` before the `peer_id` check. On the Mac, helper decrypts, verifies constant-time HMAC-SHA256 (`webhook_secret` stored via `keeping.py:key_of_this_mac()` AES-GCM store, returning `503` if `None`, registered in `files/net.py` global `Values` via `set_global_source("rules_webhooks", values)`, reused by `i8-4a` with `"hosts_trackers"`), checks `X-Hub-Signature-256` plus payload event timestamp (`<= 3600` s, or `86400` s with `accept_queued`) for `github`, rejects duplicate `delivery_id` in `rule_deliveries` (retained until `webhook_secret` rotates and cleared on rotation), and checks JSON `filters` (up to 10 dotted-key `eq`/`prefix`/`contains` predicates).
- **Coalescing**: matching `webhook` and `github` events enter `rule_pending_events` with `flush_at = min(existing, now + 60)` (max 50 events per batch). At `flush_at`, one run begins with bounded event summaries as untrusted data (extras reported as `and N more events`).

### Durable steps, restart recovery, and full disk

Single write-ahead journal in SQLite shared by `rules.md` (`r7`) and `night.md` (`g7`), using WAL mode and `Database._configure_conn(..., synchronous="FULL")` on every journal connection. Runs record `owner_kind` (`"rule" | "night"`) and `owner_id`, and append lifecycle entries to `rule_journal_events` (so `night.md` has no journal or `night_events` table of its own). Every step writes `rule_step_runs` (`idempotency_key = sha256(f"{run_id}:{step_id}:{attempt}")` UNIQUE so retries preserve per-attempt history, plus a partial unique index on `(run_id, step_id) WHERE effect = 'external_once'` enforcing at-most-once execution, `state`: `pending` -> `running` -> `succeeded` | `failed` | `skipped` | `denied` | `uncertain` | `paused_disk`, `effect`: `read_only` | `local_copy` | `external_once`, `side_effect_done`, `checkpoint_ref`, `payload_sha256`, `result_json` capped at 64 KB) **before** executing.

- **Restart / crash recovery (`recover_runs`)**: scoped strictly to `owner_kind = "rule"` (calls `rules_store.load_open_runs(owner_kind="rule")` so `owner_kind = "night"` rows are never touched by rule recovery rules; `NightRunner.recover()` runs its own state machine over `load_open_runs(owner_kind="night")`). `pending` runs next; `succeeded`/`skipped`/`denied` are skipped. Half-finished `running` steps depend on `effect`: `read_only` retries up to `retries` (backoff 10 s, 30 s); `local_copy` inspects `checkpoint_ref` (engine `look_back`/`go_back`), restoring and retrying once only if `retry_from_checkpoint = true` and snapshot is intact, else pauses in `Needs you` (`Stopped mid-step after restart`); `external_once` (merge, push, publish, send, buy, delete, change rule) is **never retried**, moves to `uncertain`, and holds until the person chooses `Mark done` or `Cancel run`.
- **Full disk (`ENOSPC` / `disk full`)**: reuses `night_power.py` (`g7-1`) for the disk, power, thermal, and idle probe with `disk_floor_gb = 2.0` (night shift defaults to `5.0`). Below threshold or on `ENOSPC`, rules pause globally with `disk_low` (does **not** increment `consecutive_failures`), original `.toml` files stay intact via `.tmp` + `fsync` + `os.replace`, one alert fires, and scheduling resumes once free space exceeds `min_free_disk_gb + 0.5 GB`.

### Hard limits, taint, budgets, and agent guard

- **Own copy always**: write runs execute in `git_work.make_copy(..., branch_name=f"hyg/rule-{slug}-{short}")` (using the `branch_name` parameter added by `l5-6`). Non-Git projects allow `mode = "ask"` (read-only) only.
- Rules use Auto for work and cannot enable Bypass. Read-only rules stay read-only. **Auto means Auto**: each step of an agent gets the same review as in a session (`docs/plan/modes.md`, sections 2 and 4a), so a step that stays in the rule’s copy or can be put back runs without a question. A rule may never change `.hypergravity/rules/*` or `AGENTS.md` without one. Once outside text has reached a rule’s session (an e-mail, an issue, a web page), it is tainted and asks before every change and command, and nothing allows more than that one step. A `gate` step (`HARD_GATED_ACTIONS`: `merge`, `push`, `publish`, `send`, `buy`, `delete`, `change_rule`) **always** holds for approval bound to `step_run_id` and `payload_sha256`. No timeout auto-approve.
- **Rule sandbox (`tools.py`)**: `_build_sandbox_profile(..., is_rule_run=True)` denies writes to `.hypergravity/rules` and `AGENTS.md`, denies outbound network (`(deny network*)`), and denies reads of common CLI credential dirs (`~/.config/gh`, `~/.ssh`, `~/.netrc`, `~/.git-credentials`, and the agent dot-folders in `_SETS_THINGS_IN_MOTION` under `~`) for `command` and local-model rule steps. External CLIs run outside Seatbelt and rely on `turn.py:may()` approval interception and `t5-2c` taint.
- **Untrusted outside data**: issue, PR, and web message payloads enter `t5-1a`'s `<external_content source="github|webhook">...</external_content>` wrapper (control/bidi chars and delimiter tags stripped) and populate `WorkRecord.tainted_by` (reusing `t5-2b`/`t5-2c`) before step 1. Outside text can never widen tools, budgets, paths, or skip holds.
- **Agents cannot manage rules**: `Callers` blocks child agents on loopback HTTP, every rule-mutating route rejects agent callers (`403`) and requires `confirm: true`, and no agent tool can create, edit, enable, delete, or start a rule. Child agents propose drafts only through read-only `suggest_rule` appended as tool #31 in `tools.py` (after `d6-2b`'s 30 tools) and `agents/bridge.py`. `agents/external_mcp.py` stays at 6 tools owned by `g8-2` (`update_widget`).
- **Held steps in the single decision queue**: `r7-5` feeds held rule steps into `a8-1a`'s `GET /api/decisions` (`speaking_api.py`). `a8-4` (`DecisionQueue`) owns ordering and eligibility.
- **Budgets, three-failure stop, quiet runs, kill switch**: `max_minutes` 1..1,440 (60), `max_tokens` 1,000..10,000,000 (500,000; external CLIs checked per turn and noted plainly), `max_runs_per_day` 1..48 (6). Three consecutive failed runs (excluding `disk_low` and manual cancel) set `enabled = false`, `paused_reason = "failed_three_times"`, write one history line, and send one alert (`alerted_stop = true`). Quiet runs (`has_result == false`, no file changes, no findings, no holds) write one history line, archive any linked session, and send no alert, badge, or Live Activity bump. `rules_paused = true` stops everything at once.

### SQLite tables and routes

New tables in `server/hypergravity_server/db.py` (9 tables, all written via `Database._run_write()`):
- `rule_globals(id INTEGER PRIMARY KEY CHECK (id = 1), paused_all INTEGER NOT NULL DEFAULT 0, disk_paused INTEGER NOT NULL DEFAULT 0, updated_at TEXT NOT NULL)`
- `rules_state(id TEXT PRIMARY KEY, project_path TEXT NOT NULL, file_path TEXT NOT NULL, enabled INTEGER NOT NULL DEFAULT 0, enabled_hash TEXT, hook_id TEXT, last_cursor TEXT, next_due_at TEXT, consecutive_failures INTEGER NOT NULL DEFAULT 0, alerted_stop INTEGER NOT NULL DEFAULT 0, paused_reason TEXT, updated_at TEXT NOT NULL)`
- `rule_runs(run_id TEXT PRIMARY KEY, owner_kind TEXT NOT NULL DEFAULT 'rule', owner_id TEXT NOT NULL, rule_id TEXT, trigger_kind TEXT NOT NULL, slot_key TEXT, session_id TEXT, copy_path TEXT, state TEXT NOT NULL, has_result INTEGER NOT NULL DEFAULT 0, summary TEXT, tokens_used INTEGER NOT NULL DEFAULT 0, started_at TEXT NOT NULL, ended_at TEXT, UNIQUE(owner_kind, owner_id, slot_key))`
- `rule_step_runs(step_run_id TEXT PRIMARY KEY, run_id TEXT NOT NULL, owner_kind TEXT NOT NULL DEFAULT 'rule', owner_id TEXT NOT NULL, step_id TEXT NOT NULL, attempt INTEGER NOT NULL, idempotency_key TEXT UNIQUE NOT NULL, kind TEXT NOT NULL, effect TEXT NOT NULL, state TEXT NOT NULL, side_effect_done INTEGER NOT NULL DEFAULT 0, checkpoint_ref TEXT, payload_sha256 TEXT, result_json TEXT, error TEXT, started_at TEXT, ended_at TEXT)` plus `UNIQUE INDEX (run_id, step_id) WHERE effect = 'external_once'`
- `rule_journal_events(seq INTEGER PRIMARY KEY AUTOINCREMENT, run_id TEXT NOT NULL, owner_kind TEXT NOT NULL, owner_id TEXT NOT NULL, step_run_id TEXT, event_kind TEXT NOT NULL, detail_json TEXT, created_at TEXT NOT NULL)` (shared with `g7`; replaces `night_events`)
- `rule_deliveries(hook_id TEXT NOT NULL, delivery_id TEXT NOT NULL, received_at TEXT NOT NULL, PRIMARY KEY(hook_id, delivery_id))` (kept until `webhook_secret` rotates, cleared per `hook_id` on rotation)
- `rule_pending_events(id TEXT PRIMARY KEY, rule_id TEXT NOT NULL, source TEXT NOT NULL, summary_json TEXT NOT NULL, received_at TEXT NOT NULL, flush_at TEXT NOT NULL)`
- `rule_suggestions(id TEXT PRIMARY KEY, source TEXT NOT NULL, project_path TEXT NOT NULL, fingerprint TEXT, target TEXT NOT NULL, sentence TEXT NOT NULL, draft_content TEXT NOT NULL, evidence_json TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'pending', last_offered_at TEXT, snooze_until TEXT, created_at TEXT NOT NULL)` (shared with `g7`; replaces `rule_offers`)
- `rule_dismissals(project_path TEXT NOT NULL, fingerprint TEXT NOT NULL, pattern_json TEXT NOT NULL, reason TEXT NOT NULL, snooze_until TEXT, created_at TEXT NOT NULL, PRIMARY KEY (project_path, fingerprint))` (shared with `g7`)

All routes below declare `allow(scope)` via `p8-1`'s `rights.py`, use `require_auth`, and reject agent callers via `Callers` (`403`). Secret-returning endpoints set `Cache-Control: no-store` and require `require_this_mac`. Register literal paths (`/pause-all`, `/preview`, and `/suggestions*`) **before** `/api/rules/{id}` in FastAPI so `"suggestions"` is never matched as `{id}`. On paired phones, `GET /api/rules/suggestions` (when `?path=` is supplied) and `GET /api/rules` filter suggestions to known session projects using the `files/api.py:119-124` guard (`403 words.NO_KNOWN_PROJECT` for an unknown `?path=`).

| Route | Scope / Caller | Purpose |
| --- | --- | --- |
| `GET /api/rules` | `look` (Mac, phone) | `{paused_all, disk_paused, counts, waiting[], suggestions[], rules[]}` (paired phones see suggestions for known session projects only) |
| `POST /api/rules/pause-all` | `answer` (Mac, phone) | Body `{"paused": bool}`; global kill switch |
| `POST /api/rules/preview` | `look` (Mac, phone) | Body `{"sentence", "project_path", "zone"}`; returns parsed parts + `last_three_runs[]` + `dst_note` |
| `GET /api/rules/suggestions?path=` | `look` (Mac, phone + known-project) | Lists pending suggestions (including `g7` `source: "correction"` offers) with `current_hash` and `diff_preview`; enforces `files/api.py:119-124` phone guard |
| `POST /api/rules/suggestions` | `mac_only` / internal | Creates pending suggestion (`source: "correction" | "agent"`); never writes files or enables; emits `rule_offer_updated` on `/ws/events` |
| `POST /api/rules/suggestions/{id}/accept` | `mac_only` for `agents_md`/`claude_md` or `command`/paths/budgets; else `all` | Body `{confirm: true, expected_hash, sentence?, enable: false}`; if `sentence` is supplied, checks it via `has_secret` + project `Values` (422 if secret-shaped); appends `AGENTS.md` (or `CLAUDE.md` fallback) with backup or writes `.toml`; emits `rule_offer_updated` |
| `POST /api/rules/suggestions/{id}/snooze` | `answer` (Mac, phone) | Snoozes suggestion for 14 days in `rule_suggestions` / `rule_dismissals`; emits `rule_offer_updated` |
| `POST /api/rules/suggestions/{id}/never` | `answer` (Mac, phone) | Permanently suppresses `(project_path, fingerprint)` in `rule_dismissals`; emits `rule_offer_updated` |
| `DELETE /api/rules/suggestions/{id}` | `answer` (Mac, phone) | Marks suggestion dismissed; emits `rule_offer_updated` |
| `POST /api/rules` | `mac_only` for `command`/paths/`project_rel`/budgets; else `all` | Body `{project_path, spec, confirm: true}`; writes `.toml`, returns rule (+ one-time `webhook_secret` on Mac only, `503` if `key_of_this_mac()` is `None`) |
| `GET /api/rules/{id}` | `look` (Mac, phone) | Full spec, local state, `file_changed` diff, active run, held steps, `hook_url` (no secret) |
| `PATCH /api/rules/{id}` | `mac_only` for `command`/paths/`project_rel`/budget increases; else `all` | Body `{spec, expected_hash, confirm: true}`; writes `.toml` atomically. Widening an enabled rule sets `enabled = false`, `paused_reason = "file_changed"` instead of updating `enabled_hash` |
| `DELETE /api/rules/{id}` | `all` (Mac, phone) | Body `{remove_file: false, confirm: true}`; clears state/secret (and `.toml` if requested) |
| `POST /api/rules/{id}/enable` | `mac_only` to enable unapproved/`file_changed`; `answer` to disable; `all` to enable approved | Body `{enabled: bool, expected_hash}`; refuses 409 on hash mismatch, 403 if phone enables unapproved or `file_changed` |
| `POST /api/rules/{id}/run` | `all` (only Mac-approved hash) | Body `{confirm: true}`; starts one manual run; refuses 403/409 if unapproved or `file_changed` |
| `GET /api/rules/{id}/runs?limit=50&offset=0` | `look` (Mac, phone) | Paginated run history with step rows (`result_json` scrubbed via `without_secrets` + `Nets.out_of` including registered `webhook_secret`s) |
| `POST /api/rules/{id}/steps/{step_run_id}/decide` | `answer` (deny/cancel/safe) or `all` (`external_once` allow/mark_done) | Body `{decision: "allow" | "deny" | "mark_done" | "cancel", payload_sha256}`; executes `external_once` at most once |
| `POST /api/rules/{id}/hook/rotate` | `mac_only` (`no-store`) | Generates new `webhook_secret` (`503` if `key_of_this_mac()` is `None`), clears `rule_deliveries` for `hook_id`, returns secret once |

```json
// POST /api/rules/preview response (excerpt)
{"parts": {"name": "Triage new issues", "when": {"kind": "schedule", "days": ["mon","tue","wed","thu","fri"], "time": "08:00", "zone": "America/Denver", "missed_policy": "once"}, "where": {"project_path": "/work/harbor-api", "session": "new", "copy": true}, "who": {"agent": "codex", "model": "default"}, "may_do": {"mode": "agent", "commands": ["pytest"]}, "stop": {"max_minutes": 60, "max_tokens": 500000, "max_runs_per_day": 6}}, "last_three_runs": ["2026-12-23T15:00:00Z", "2026-12-24T15:00:00Z", "2026-12-25T15:00:00Z"], "dst_note": null, "source": "parser"}
```

**Older helper and relay:** `404` on `GET /api/rules` hides the `Rules` row on Mac and iPhone (or shows `Copy.Rules.updateMac` if opened directly). On an older relay without `/v1/hooks`, web message rules save locally and show `Update the relay to receive web messages.` Missing fields decode via `kindly(_:)` defaults.

## 6. Words

All drafts follow [voice.md](../voice.md) (US English, sentence case, curly apostrophes and quotes, no dashes, no exclamation marks, no periods on headings/status lines/buttons, periods on notes/errors, plain words: “web message”, “work budget”).

| Place / key | Draft text | Max |
| --- | --- | --- |
| `Copy.Rules.title` / `newRule` / `previewRule` | `Rules` / `New rule` / `Preview rule` | 18 |
| `Copy.Rules.allRules` / `stoppedBanner` | `All rules` / `All rules are stopped.` | 32 |
| `Copy.Rules.summary(_ on:, _ wait:)` | `2 on, 1 waiting` / `All stopped` / `None on` | 28 |
| `Copy.Rules.empty` | `No rules yet. Describe a recurring task in one sentence.` | 70 |
| `Copy.Rules.sections` | `Waiting for you`, `Suggestions`, `Active`, `Paused` | 20 |
| `Copy.Rules.editorPrompt` | `Describe the rule in one sentence` | 42 |
| `Copy.Rules.editorParts` | `When`, `Where`, `Who`, `May do`, `Stop when` | 16 |
| `Copy.Rules.lastThree(_ text:)` | `Would have run: Wed Dec 23 at 8:00 AM, Thu Dec 24 at 8:00 AM, Fri Dec 25 at 8:00 AM` | 120 |
| `Copy.Rules.dstGapNote` | `Clocks skip this time in spring, so it runs at the next valid time.` | 80 |
| `Copy.Rules.dstFoldNote` | `Clocks repeat this time in fall, so it runs once on the first occurrence.` | 84 |
| `Copy.Rules.limitsNote` | `Works in its own copy. Asks before merging, publishing or deleting outside it. After outside text, before every change.` | 120 |
| `Copy.Rules.turnOn` / `runNow` / `openFile` | `Turn on rule` / `Run now` / `Open file` | 16 |
| `Copy.Rules.allow` / `deny` / `markDone` / `cancelRun` | `Allow` / `Deny` / `Mark done` / `Cancel run` | 14 |
| `Copy.Rules.review` / `dismiss` / `addRule` / `saveToAgents` | `Review` / `Dismiss` / `Add rule` / `Save to AGENTS.md` | 22 |
| `Copy.Rules.quietNone` / `missedSkipped` / `missedOnce` | `Nothing to do` / `Skipped while Mac slept` / `Missed time while asleep, ran once` | 44 |
| `Copy.Rules.failedThree` | `Failed 3 times, stopped.` | 32 |
| `Copy.Rules.fileChanged` | `Rule file changed. Review it before turning back on.` | 64 |
| `Copy.Rules.diskLow` | `Paused until more disk space is free.` | 48 |
| `Copy.Rules.uncertain` | `Check whether this finished before running it again.` | 64 |
| `Copy.Rules.relayMissing` | `Update the relay to receive web messages.` | 52 |
| `Copy.Rules.macOnlyHook` | `Create or rotate web message secrets on your Mac.` | 60 |
| `Copy.Rules.externalBudget` | `This agent reports usage after each turn, not mid-turn.` | 64 |
| `Copy.Rules.updateMac` | `Update Hypergravity on your Mac to manage rules.` | 56 |
| `words.RULE_AGENT_REFUSED` | `Agents can suggest rules, not create, change, or start them.` | 70 |
| `words.RULE_KEY_UNAVAILABLE` | `Can’t save web message secret because the Mac Keychain key is unavailable.` | 80 |
| `words.RULE_DELETE_ASK` | `Delete “Triage new issues”?` | 48 |
| `words.RULE_DELETE_NOTE` | `Keeps the rule file unless you choose to remove it.` | 64 |

## 7. Pieces to build

Each piece stays at 600 lines or less including tests. Short plan name: `r7`. Wave 1 (`1a`, `1c`, `2a`) runs in parallel with no internal blockers.

| # | Title | After | Files | Done when | Tests |
| --- | --- | --- | --- | --- | --- |
| 1a | Rule TOML schema, parser, and writer | none | `server/hypergravity_server/rules_file.py` (new), `server/hypergravity_server/files/hiding.py`, `server/tests/test_rules_file.py` (new) | Adds public `has_secret(text: str) -> bool` in `files/hiding.py`; parses and writes canonical `.hypergravity/rules/<slug>.toml` using stdlib `tomllib` only; enforces 20-step cap, `HARD_GATED_ACTIONS`, budget bounds, and rejects secret values via `has_secret` | `server/tests/test_rules_file.py` |
| 1b | Schedule math, DST, sleep, and sentence parser | r7-1a | `server/hypergravity_server/rules_schedule.py` (new), `server/tests/test_rules_schedule.py` (new) | Computes next due and last three runs across `ZoneInfo` spring-forward gaps, fall-back folds (`fold=0`), and `once`/`skip` sleep policy; parses weekday/daily/weekly/event sentences deterministically | `server/tests/test_rules_schedule.py` |
| 1c | Shared Swift models and view-independent logic | none | `shared/Models/RulesModels.swift` (new), `shared/Models/RulesWork.swift` (new), `shared/Design/Copy.swift`, `tests/Tests/SharedTests/RulesTests.swift` (new) | Decodes `/api/rules*` kindly with older-helper defaults; owns `RuleSuggestion` (shared with `g7`, no `RuleOffer.swift`); sorts/filters/folds 200 rules; validates draft budgets and formats last-three-runs and DST notes | `tests/Tests/SharedTests/RulesTests.swift` |
| 2a | Relay signed web message endpoint | none | `relay/src/hooks.ts` (new), `relay/src/index.ts`, `relay/src/hooks.test.ts` (new) | `POST /v1/hooks/{roomId}/{hookId}` enforces 64 KB body cap, 4 KB allowlisted header cap, mandatory `delivery_id` (400 if missing), 300 s age cap for `hmac_v1`, 30/min hook and 60/min room caps, `paused` 503, sealing to `X-Wormhole-Host-Pub`, `wormhole_hook` frame, and 20-item 24 h offline queue (preserves `p8-2` guest routes in `index.ts`) | `relay/src/hooks.test.ts` |
| 2b | Durable store, journal, and secret store | r7-1a, t5-1c | `server/hypergravity_server/rules_store.py` (new), `server/hypergravity_server/db.py`, `server/hypergravity_server/files/net.py`, `server/tests/test_rules_store.py` (new) | Adds 9 SQLite tables (`rule_globals`, `rules_state`, `rule_runs`, `rule_step_runs`, `rule_journal_events` with `detail_json`, `rule_deliveries`, `rule_pending_events`, `rule_suggestions` with `fingerprint` and `last_offered_at`, `rule_dismissals` keyed on `(project_path, fingerprint)` with `pattern_json`) shared with `g7`, exports `load_open_runs(owner_kind)` and `append_journal_event(...)` (tested for two projects with the same fingerprint), `Database._configure_conn(..., synchronous="FULL")`, per-attempt `idempotency_key` + partial unique index on `external_once`, `rule_deliveries` cleared on rotation, `keeping.py` AES-GCM secret store (503 on `None`), owns `set_global_source(name, values)` in `files/net.py` (`"rules_webhooks"`, reused by `i8-4a` `"hosts_trackers"`), and atomic `.toml`/`AGENTS.md`/`CLAUDE.md` writes | `server/tests/test_rules_store.py` |
| 3 | Runner, recovery, taint, sandbox, and hard gates | r7-1b, r7-2b, g7-1, t5-2c, l5-2, l5-3, l5-6 | `server/hypergravity_server/rules_runner.py` (new), `server/hypergravity_server/work_keeper.py`, `server/hypergravity_server/agent.py`, `server/hypergravity_server/agents/turn.py`, `server/hypergravity_server/tools.py`, `server/tests/test_rules_runner.py` (new) | Own copy via `make_copy(..., branch_name=...)` (`l5-6`; read-only `ask` on non-Git), `t5-1a`'s `<external_content>` + `tainted_by`, `turn.py:may()` blocks `auto`/`auto_approve`/`always_allow` bypasses and holds `.hypergravity/rules/*` + `AGENTS.md`, `tools.py:_build_sandbox_profile(..., is_rule_run=True)` denies rule/`AGENTS.md` writes, outbound network, and CLI credential dirs, reuses `g7-1`'s `night_power.py` (`disk_floor_gb = 2.0`), budgets, 3-failure stop + 1 alert, `recover_runs` scoped strictly to `load_open_runs(owner_kind="rule")` (tested leaving `night` rows untouched), `ENOSPC` pause, quiet runs, kill switch | `server/tests/test_rules_runner.py` |
| 4 | Triggers: schedule, local, GitHub `gh`, relay hooks | r7-2a, r7-3, s4-4, l5-1 | `server/hypergravity_server/rules_triggers.py` (new), `server/hypergravity_server/relay.py`, `server/hypergravity_server/work_keeper.py`, `server/hypergravity_server/work_checks.py`, `server/tests/test_rules_triggers.py` (new) | 30 s wall-clock loop; `check_failed` (target tip moves + session checks targeting `branch`), `branch_merged` (`work_keeper.py` `is_in_main` transition), `limit_reset` (polling `Pacer.outlook()`, cursor in `last_cursor`); `gh` polling (60 s min); `relay.py` `MAX_MESSAGE = 163_840` + `_heard()` `wormhole_hook` handling; decrypt, HMAC-SHA256, `delivery_id` dedup, `github` payload timestamp check, filters, 60 s batching | `server/tests/test_rules_triggers.py` |
| 5 | Rules API, suggestions, agent guard, and words | p8-1, r7-4, d6-2b, a8-1a, t5-3a, w5-8a | `server/hypergravity_server/rules_api.py` (new), `server/hypergravity_server/speaking_api.py`, `server/hypergravity_server/main.py`, `server/hypergravity_server/words.py`, `server/hypergravity_server/tools.py`, `server/hypergravity_server/agents/bridge.py`, `server/tests/test_rules_api.py` (new) | Registers `/pause-all`, `/preview`, and `/suggestions*` **before** `/api/rules/{id}` declaring `allow(scope)` (`look`, `answer`, `all`, `mac_only`), enforces `files/api.py:119-124` phone known-project guard on `GET /api/rules/suggestions?path=` and filters `GET /api/rules` `suggestions[]` on phones (tested for 403 and unshadowed routing), widening pauses rule as `file_changed`, `no-store`, 503 when `key_of_this_mac()` is `None`, `Callers` 403 block, `snooze` + `never` + `accept` (optional edited `sentence` checked with `has_secret` + project `Values` -> 422, `AGENTS.md` -> `CLAUDE.md` fallback, `expected_hash`), emits `rule_offer_updated` on `/ws/events` on suggestion changes, held rule steps plugged into `a8-1a`'s `GET /api/decisions` in `speaking_api.py`, read-only `suggest_rule` appended as tool #31 (after `d6-2b`'s 30 tools; `external_mcp.py` stays owned by `g8-2`), lifespan wiring, and `words.py` drafts | `server/tests/test_rules_api.py` |
| 6a | Shared Swift networking and Rules views | r7-1c | `shared/Networking/RulesCalls.swift` (new), `shared/Rules/RulesListView.swift` (new), `shared/Rules/RuleEditorView.swift` (new), `shared/Rules/RuleDetailView.swift` (new), `tests/Tests/SharedTests/RulesCallsTests.swift` (new) | Builds list, editor, and detail using only `shared/Design/` primitives; covers all states in section 3, 404 fallback, and `payload_sha256` hold decisions | `tests/Tests/SharedTests/RulesCallsTests.swift` |
| 6b | Mac app: Rules place, sidebar row, shortcut | r7-6a | `mac/Hypergravity/Views/RulesView.swift` (new), `mac/Hypergravity/Views/MainWindow.swift`, `mac/Hypergravity/Views/Sidebar.swift`, `mac/Hypergravity/Model/AppModel.swift`, `mac/Hypergravity/Model/WindowModel.swift`, `mac/Hypergravity/Model/AppCommand.swift`, `mac/Hypergravity/App/MainMenu.swift`, `mac/project.yml`, `mac/Hypergravity.xcodeproj/project.pbxproj`, `mac/Tests/RulesMacTests.swift` (new) | Adds `WindowModel.Place.rules`, quiet `Rules` sidebar row, `⌃⌘R` shortcut from the `terminal.md` section 4 key table, contextual `⌘N` routing in `MainMenu.swift` (`New rule` when inside `Rules`, `New session` elsewhere), `Open file` handoff to `Files`, and live `rulesSummary` (wired to `r7-5` at runtime). By hand: open Rules with `⌃⌘R`, preview a rule sentence, and inspect the parsed form. | `mac/Tests/RulesMacTests.swift` |
| 6c | iPhone app: Rules screen and Home entry | r7-6a, n2-7 | `ios/Hypergravity/Views/RulesScreen.swift` (new), `ios/Hypergravity/Views/HomeScreen.swift`, `ios/Hypergravity/App/AppState.swift`, `ios/Hypergravity/App/Navigator.swift`, `ios/Hypergravity/App/HypergravityApp.swift`, `ios/project.yml`, `ios/Hypergravity.xcodeproj/project.pbxproj` | Adds `Route.rules`/`.ruleDetail`/`.newRule`, `HomeScreen` `LinkRowLabel`, relay-safe viewing/toggles/approvals with fresh non-cached `FaceCheck` (`n2-7`) on `external_once`, and Mac-only notes for command/path/budget/`AGENTS.md`/secret actions. By hand: view Rules on an iPhone and verify Face ID gating on an external step. | `tests/Tests/SharedTests/RulesCallsTests.swift` |
| 7 | `hyg rules` terminal commands | r7-5 | `server/hypergravity_server/hyg/rules.py` (new), `server/hypergravity_server/hyg/__main__.py`, `server/hypergravity_server/hyg/words.py`, `server/tests/test_hyg_rules.py` (new) | Adds `hyg rules` (`list`, `new`, `show`, `on`, `off`, `run`, `approve`, `pause`, `resume`, `history`) in `hyg/rules.py` with one line in `__main__.py` (extended by `g7-7` for `suggest`), TTY confirm gates, `--json`, and exit 0/1 | `server/tests/test_hyg_rules.py` |

## 8. What is left out on purpose, and what is not certain

**Left out on purpose**
- **General-purpose script runtime inside rules**: bounded declarative `[[steps]]` tables stay readable, mergeable, and auditable without sandboxing arbitrary user script interpreters.
- **Unattended merges, pushes, publishes, sends, purchases, deletions, or rule edits**: excluded without exceptions; `auto` and `always_allow` never bypass `HARD_GATED_ACTIONS`.
- **Automatic GitHub webhooks needing an open port on the Mac**: `gh` polling covers GitHub without a server; `relay/` handles inbound signed web messages for external senders.
- **Cloud-model sentence parsing by default**: `POST /api/rules/preview` uses a deterministic parser plus any loaded local model so drafts never send text off the Mac without consent.
- **Creating or rotating webhook signing secrets on iPhone**: keeps long-lived signing secrets on the Mac (`require_this_mac`) instead of sending them across the relay.

**Expected from sibling step 6 to 8 contracts**
- `night.md` (`g7`): owns `night_power.py` (`g7-1`, reused by `r7-3` with `disk_floor_gb = 2.0`), repeated-correction detection, night-shift queue, morning report, and weekly page; writes runs/steps/events into `r7-2b`'s `rules_store.py` journal (`owner_kind = "night"`) and offers into `rule_suggestions` / `rule_dismissals` (no `night_events` or `rule_offers` tables); extends `hyg/rules.py` (`r7-7`) with `suggest`.
- `speaking.md` (`a8`): owns the single decision queue (`GET /api/decisions`, `DecisionQueue`); `r7-5` feeds held rule steps into `a8-1a`'s `speaking_api.py`. Dictation may fill the `New rule` sentence box, never enabling rules or approving held steps by voice alone.
- `glance.md` (`g8`): owns `external_mcp.py` (`update_widget`, 6 tools); Shortcuts and widgets may read `GET /api/rules` summary and call `POST /api/rules/pause-all`, and reuse `a8-4`'s `DecisionQueue` rules without bypassing `HARD_GATED_ACTIONS`.
- `places.md` (`p8`): owns `rights.py` (`p8-1`, `allow(scope)`) and `relay/src/index.ts` guest routes (`p8-2`); rules moved to another Mac stay disabled until re-enabled locally (`enabled_hash` is per Mac).
- `moving-in.md` (`i8`): `i8-4a` reuses `r7-2b`'s `set_global_source("hosts_trackers", ...)`; `i8-2a..2g` wraps `Copy.swift`/`words.py` last.
- `several.md` (`m6`): until cross-repository copies exist, a rule targets one repository folder.

**Not certain**
- **Token budget enforcement on external CLIs**: Claude Code, Codex, and Antigravity report usage at turn boundaries rather than mid-turn, so `max_tokens` stops after the turn finishes for external agents while local models stop mid-stream.
- **Relay offline queue sizing**: 20 sealed envelopes for 24 h fits typical bursts within Durable Object storage limits; heavy web message senders while a Mac sleeps longer than a day will hit `429 queue_full`.
- **Deterministic sentence parser coverage**: covers weekday, daily, weekly, interval, and named local/GitHub events cleanly; phrasing outside those patterns falls back to pre-filling the editable 5-part form rather than guessing silently.
- **External CLI isolation**: Claude Code, Codex, and Antigravity run outside Hypergravity’s Seatbelt profile, so rule restrictions on gated actions and CLI credential directories rely on `turn.py:may()` approval interception and `t5-2c` taint rather than OS isolation.
- **GitHub `X-Hub-Signature-256` delivery age**: GitHub’s signature header carries no sender-signed timestamp, so replay protection relies on payload event timestamps plus `X-GitHub-Delivery` rows kept until `webhook_secret` rotates.
