# Step 7 contract: the night shift, the week page, and repeated corrections

Belongs to [README.md](README.md) (Step 7, ideas 9 and 11 in section 4), [capabilities.md](capabilities.md), [engine.md](engine.md), and [voice.md](../voice.md). Short plan name: `g7`.

## 1. What it is for

This part lets a person queue small tasks in the evening, approve the exact plan before anything starts, and wake up to verified drafts, sidelined questions, true stop reasons, and exact spend without merging, pushing, or sending anything overnight. It also adds one weekly page showing what reached `main`, how long people and agents waited for each other, which checks caught problems, which agent needed rework, and what was spent, with no praise, points, or streaks. When a person makes the same correction three times in one project, Hypergravity offers one editable sentence for `AGENTS.md` or `CLAUDE.md` with its exact destination and the three places it came from.

What a person can do here that they cannot do today:
- Queue tasks from the message box, from issues (`s4`), or from open points of finished sessions, inspect the order, agent picks, limit fit until morning, deferred items, and do-not-touch list, and start the shift once.
- Run queued tasks overnight in isolated copies, checked before counting as ready (`s3`), gated on memory, disk space, heat, battery, and Mac use, surviving restarts without losing a line.
- Read one honest morning report on the iPhone (computed from database and engine facts, never written by a model) and step through decisions with one tap.
- Review the past 7 days in plain counts and accept, snooze, or permanently mute repeated-correction rule offers detected locally without sending anything off the Mac.

## 2. What one sees

No fifth top-level place is added (`README.md` rule 1). All three views sit inside the `Rules` place owned by `rules.md` (`r7`), with a quiet morning-report strip on `HomeScreen` when an unread report exists and a quiet `Week` link inside `This Mac`. Look stays unchanged: near black (`HG.background`), `Newsreader` (`.brand`) only for `Hypergravity`, `Geist` and `Geist Mono`, one filled `HG.accent` button per screen, thin `Rule()` lines instead of boxes, no cards, no decorative icons, no badges, and no emoji.

### Mac (window 1,100 pt wide: 270 pt `Sidebar`, 830 pt content column)

```text
+---------------------------+-------------------------------------------------------------------------+
| Hypergravity          (+) | Rules   Active   Night shift   Week                         [Start night] |
|                           | ----------------------------------------------------------------------- |
| (o) This Mac              | Tonight, 6 tasks queued, morning target 7:00 AM      Add from issues    |
|     Qwen3 14B             | Disk space 42.1 GB free (floor 5.0 GB), plugged in, cool, idle 12 min   |
|     16.4 of 36 GB free    | ----------------------------------------------------------------------- |
|                           | Plan before starting                                  Edit morning time |
| Rules                     | 1  Fix CSV header wrap       harbor-api   Qwen3 14B   fits, free        |
|   Night shift, 6 queued   | 2  Add retry timeout test    harbor-api   Codex       fits, 71% left    |
|                           | 3  Handle empty invoice      billing      Qwen3 14B   fits, free        |
| Needs you                 | 4  Rename fee column         billing      Codex       waits, limit tight  |
| * Importer retry          | Will not touch: main merges, pushes, PR comments, .env, non-Git folders |
| Mode: Agent, workspace copy, edits allowed, unapproved commands pause   |
|   Needs your answer       | ----------------------------------------------------------------------- |
|                           | Last night, 2 ready, 1 needs you, 1 not done, about $0.42   Review 1    |
| Ready                     | ----------------------------------------------------------------------- |
| o Fix date test           | Suggested rule for harbor-api                                           |
|   14 checks passed        | Add to AGENTS.md: “Use our own Button component for actions.”           |
|                           | From: Add export dialog (Dec 21), Checkout fix (Dec 23), Settings (Dec 25)|
| Search      Phone paired  | Add rule     Not now     Never for this                                 |
+---------------------------+-------------------------------------------------------------------------+
```

`Week` inside `Rules` (830 pt column, max content width 680 pt, zero filled buttons) stacks five rule-separated sections: **In main** (`12 sessions reached main, 410 lines verified`), **Waiting** (``Sessions waited 3 h 10 min for you, mostly for `npm test`. Always allow it in harbor-api?``; `You waited 2 h 04 min for agents, 11 min median`), **Caught by checks** (`pytest caught 5 failures in 4 sessions, 1 removed test stopped`), **Rework by agent** (`Codex: 7 in main, 2 needed follow-up fixes, 1 undone`), and **Spent** (`Claude Code: 1.1M read, 82% cached, about $12.40`; `This Mac: 540K read, $0`). Clicking any count opens the contributing sessions.

### iPhone (393 pt wide: morning report in one screen)

```text
+---------------------------------------+
| <  Last night                         |
| 2 ready, 1 needs you, 1 not done      |
| Plugged in, stopped at 5:12 AM        |
|                                       |
| [         Review 1 decision         ] |
| ------------------------------------- |
| Ready                                 |
| Fix CSV header wrap                   |
|   +18 -4, 14 checks passed, no clash  |
| Add retry timeout test                |
|   +26 -2, 8 checks passed, no clash   |
| ------------------------------------- |
| Needs you                             |
| Handle empty invoice                  |
|   Which value for empty tax?          |
| ------------------------------------- |
| Not done                              |
| Rename fee column                     |
|   Disk space fell to 4.8 GB, floor 5  |
| ------------------------------------- |
| What it cost                          |
| This Mac, 2 tasks, $0                 |
| Codex, 1 task, about $0.42 est.       |
| Total time 1 h 48 min                 |
+---------------------------------------+
```

On iPhone, `HomeScreen` adds one quiet row above `Needs you` when an unread morning report exists (`Last night: 2 ready, 1 needs you, Open report`). Tapping `Review 1 decision` pushes `a8`'s `DecisionsScreen` filtered to the waiting task IDs (no second queue in `night.md`). `WeekScreen` mirrors the five Mac sections, scrolling vertically inside `Space.side` (20 pt) margins.

### Parts from top to bottom

| Part | Shows | Route and field | `shared/Design` / existing view |
| --- | --- | --- | --- |
| `Rules` sub-tabs (`Night shift`, `Week`) | Switches views inside `r7` shell | Local route in `WindowModel` / `Navigator` | `SegmentRow`, `TopBar` / `ScreenHead` |
| Queue status line | Task count, morning target, live gates (disk, power, heat, memory, idle) | `GET /api/night` (`shift`, `power`) | `MacRowText` / `RowText`, `TypeStyle.macMonoSmall` |
| Pre-flight plan rows | Order, title, project, agent, `fits` or `waits` + reason, do-not-touch line | `GET /api/night/plan` (`items[]`, `not_touched[]`) | `Rule`, `MacRowText` / `RowText`, `MacQuietStyle` |
| Primary action | `Start night`, `Pause`, `Resume`, or `Review N decisions` (one filled button) | `shift.state`, `report.needs_you.count` | `MacPillStyle(isFilled: true)` / `PillButtonStyle(.filled)` |
| Morning report sections | `Ready` (proof), `Needs you` (question), `Not done` (true reason), `What it cost` | `GET /api/night/report` (`ready[]`, `needs_you[]`, `not_done[]`, `cost`) | `SectionLabel` / `MacLabel`, `StatusMark`, `Rule`, `RowText` |
| Sequential decision view | Opens `a8`'s `DecisionsView` / `DecisionsScreen` filtered to `report.needs_you` session IDs | `GET /api/decisions` (owned by `a8-1a`) + `DecisionQueue` (`a8-4`) | `DecisionsView` / `DecisionsScreen` (`a8`) |
| Week page (5 sections) | In main, Waiting, Caught by checks, Rework by agent, Spent | `GET /api/week?days=7&path=` | `SectionLabel` / `MacLabel`, `RowText`, `Rule`, `MacQuietStyle` |
| Rule offer strip | One proposed sentence, destination file + diff preview, 3 source places | `GET /api/rules/suggestions?path=` (from `r7-5`) | `Rule`, `RowText`, `TypeStyle.macMonoSmall`, `MacQuietStyle` |
| `HomeScreen` unread strip | Quiet one-line link when `report.is_unread` | `GET /api/night` (`last_report`) | `LinkRowLabel`, `Rule` |

## 3. Every state

| State | Shown | Button |
| --- | --- | --- |
| Nothing there yet | Night: `No tasks queued for tonight.` Week: `No finished work in the last 7 days.` Offer: hidden | `Add from issues` / `New session` |
| Still looking | Night: `Building tonight’s plan` with `TurningArc`; Week: `Counting this week` | None (`Start night` disabled until plan arrives) |
| Helper not reachable | Mac: `HelperNotice` replaces content; iPhone: `OutOfReach` (or dimmed cached morning report with `As of <time>`) | Mac: none (auto-retry); iPhone: `Try again` |
| One | Single queued item or 1 ready/waiting report item, singular wording (`1 task`, `Review 1 decision`) | `Start night` or `Review 1 decision` |
| Many (200) | Queue and report sections use `LazyVStack`, showing 20 rows first with `Show all 200`; `GET /api/night` returns cached state without probing Git | `Show all 200` / `Show fewer` |
| An error | Inline `ProblemLine` / `NoticeLine` in `HG.bad` stating cause, confirming files stayed safe, next step (e.g., disk full, non-Git folder) | `Try again` or `Dismiss` |
| Very long name | Task titles wrap to 2 lines in rows, truncate middle in headers; paths use `.truncationMode(.head)`; full name in `.help` and VoiceOver | Same, buttons `fixedSize()` |
| Large text | `SegmentRow`, `ButtonPair`, and plan metadata stack vertically under `typeSize.isAccessibilitySize`; no fixed row heights; 44 pt iOS tap targets | Same, full width on iOS |
| Phone off same network | Read queue, morning report, review decisions, read Week, snooze/dismiss offers all work over Tailscale or Relay; Mac-only edits show `Change on your Mac.` | Same except floor/file-write buttons disabled |

## 4. What each tap, click, and key does

Nothing starts, removes, merges, pushes, sends, or writes `AGENTS.md`/`CLAUDE.md` without an explicit action by the person. `Queue for tonight` sits inside the Send menu and `/` command `/tonight` (never adding a fourth choice to the message box, keeping `README.md` rule 6).

| Control / Key | Effect | While under way | On failure |
| --- | --- | --- | --- |
| `Queue for tonight` / `/tonight` | `POST /api/night/tasks` (`source`: `"composer"`, `"issue"` with `source_ref: "<project>#<n>"`, or `"open_point"` from pending `plan_steps` with `"<session_id>:<index>"`; default `agent_mode: "agent"`, `sandbox_policy: "workspace"`, `auto_approve: true` after plan confirm) | Inline confirmation `Added to tonight` | 403 for unknown phone path; 409 non-Git folder; keeps draft |
| Remove / reorder queued row | `DELETE /api/night/tasks/{id}` or `POST /api/night/plan/reorder` (drag or move arrows) | Row disabled briefly | Restores row, shows `ProblemLine` |
| `Edit morning time` / disk floor (Mac) | Popover sets `morning_hour` (04:00 to 11:00, default 07:00) and `disk_floor_gb` (1 to 100, default 5.0) via `PATCH /api/night/settings` | `Save` disabled until valid | 422 inline field note |
| `Start night` | Opens pre-flight confirm summary (`N tasks, never merges or pushes`) -> `POST /api/night/start` with `plan_hash` | Button shows `Starting`; shifts to `Working`, `Pause` / `Stop` | 409 if plan changed or unplugged/low disk; refreshes plan |
| `Pause` / `Stop` (`⌘.`) | `POST /api/night/pause` or `/stop`; cancels queued starts, lets active step save snapshot and exit cleanly | `Pausing` / `Stopping` | `ProblemLine`; task stays recoverable |
| `Review N decisions` | Opens `a8`'s `DecisionsView` / `DecisionsScreen` filtered to `report.needs_you` session IDs (`DecisionQueue` in `a8-4` handles eligibility, `/do`, `/questions/{id}`, and Face ID) | Disables current button while sending | 409 refreshes item with `Copy.Row.changedMeanwhile` |
| Click count on `Week` | Expands or opens session list (`GET /api/week/items?metric=&path=`) | `Loading sessions` | `ProblemLine` |
| `Always here` on Waiting insight | Calls `PATCH /api/project` (`add_always_allowed: [command]`) for that exact command | Button disabled briefly | Shows error; insight stays |
| `Add rule` | Opens 1-line diff preview (`diff_preview`) targeting `AGENTS.md` (or `CLAUDE.md` if `AGENTS.md` absent), explicit confirm -> `POST /api/rules/suggestions/{id}/accept` (`expected_hash`: SHA-256 or `null` if creating; owned by `r7-5`) | Button shows `Adding rule` | 409 if file changed or appeared; 422 if `sentence` holds a secret |
| `Not now` | `POST /api/rules/suggestions/{id}/snooze` (hides this cluster for 14 days; owned by `r7-5`) | Immediate hide | Restores strip with error |
| `Never for this` | `POST /api/rules/suggestions/{id}/never` (records fingerprint in `rule_dismissals` for project; owned by `r7-5`) | Immediate hide | Restores strip with error |
| `Esc` / `⌘.` | `Esc` closes sheets and previews; `⌘.` stops active night shift | Immediate | N/A |

Check against `README.md` tap budget: see what needs me = 0 taps (unread morning strip sits above `Needs you`), know whether it works = 0 taps, say yes or no = 1 tap, stop = 1 tap, see what changed = 1 tap, start in last project = sentence + 1 tap (message box unchanged).

## 5. Data

### Existing routes and modules reused

- `GET /api/status` (adds `night_keep_awake: bool = False`), `GET /api/sessions`, `POST /api/sessions/{id}/do`, `PATCH /api/project` (adds `add_always_allowed: list[str] | None` in `ProjectChange` and merges unique exact commands into `Project.always_allowed` in `WorkProjects.change`), `GET /api/project/issues` (`s4-4`).
- `server/hypergravity_server/pacing/__init__.py` (`Pacer`, `Piece`, `Outlook`, `Advice`, extended in `l5-1` for `"5 hours"` and `forget(plan)`).
- `server/hypergravity_server/outcomes.py` (`l5-3`, `session_outcomes`), `workers_api.py` (`l5-1`/`l5-5b`), `tests_guard/` (`s3-3`), `instructions.py` (`_NAMES = ("AGENTS.md", "CLAUDE.md", "GEMINI.md")`), `files/spots.py:find`, `files/disk.py` (`read`, `replace`, `make`, `room_for`), `files/hiding.py` (`looks_secret`, `without_secrets`, new `has_secret`), `files/net.py` (`Nets`), `files/where.py:files_with_keys`, `files/api.py:119-124` (paired-phone known-project guard), `git_work.py` (`make_copy`, `take_snapshot`, `project_of`, `current_branch`), `config.py:get_memory_telemetry`, `notifications.py`, `work_keeper.py`.
- `mac/Hypergravity/Model/KeepAwake.swift` (existing `IOPMAssertionCreateWithName`). Extended to read AC power via `IOPSCopyPowerSourcesInfo` and hold the assertion only while plugged in AND (`hasActiveWork` or `night_keep_awake`).
- Global WebSocket `/ws/events` (`l5-6`): `g7-6` emits `night_updated` (`r7-5` emits `rule_offer_updated` on suggestion changes).

### Night shift execution, power gates, and restart recovery

- **Power and resource probe (`night_power.py`, shared with `r7-3`)**: checks (1) `disk_free_gb` via `os.statvfs` on both `get_db_path().parent` and each queued project root (`< disk_floor_gb`, default `5.0` for overnight runs and `2.0` when called by `r7-3`, pauses all new starts and records the exact GB free and floor); (2) AC power via `pmset -g batt` (`on_battery` pauses new starts and drops `night_keep_awake`); (3) thermal state via `NSProcessInfo` / `pmset -g therm` (`serious` caps at 1 task, `critical` pauses new starts); (4) memory via `get_memory_telemetry()` (`memory_available_gb < 6.0` or `is_memory_short` caps at 1 task, `< 3.0` pauses new local-model tasks); (5) user activity via HID idle seconds (`ioreg -c IOHIDSystem`) and `Notifications` presence (`idle >= 300 s` allows up to 2 parallel tasks; active person caps at 1, or waits when `only_when_idle` is on).
- **Queue execution, permissions, and taint (`night_runner.py`, `night_plan.py`)**: each task runs in its own copy (`git_work.make_copy(project, session_id)`), never touching `main` or the user’s working folder. Default execution policy is `agent_mode="agent"`, `sandbox_policy="workspace"`, and `auto_approve=True` only after explicit plan approval (never `"unrestricted"`): per `agent.py:2464-2469`, regular workspace edits proceed unattended, `is_touchy` edits pause, and `run_command` runs unattended only when in `Project.always_allowed` (a task can opt into `agent_mode="auto"` explicitly in the pre-flight plan). For `source="issue"` or any task whose prompt embeds issue or PR text, append that source (`"issue:<project>#<n>"` or PR ref) to `WorkRecord.tainted_by` before the first turn so `tools.md:214` / `t5-2c` enforcement asks again even in `auto`. Before a task counts as `ready`, all chosen project checks and `tests_guard` run (`s3`). A task entering `approval`, `question`, `secret`, `clash`, `tests_bent`, `rounds_exhausted`, or `guard` snapshots its exact question/stake into `night_tasks` (`pending_kind`, `pending_text`) and `rule_journal_events` (via `r7-2b`), marks `needs_you` with its copy intact, and the shift continues. Never calls `land`, `push`, PR reply, or external send.
- **Morning budget pacing (`night_plan.py`)**: `Pacer.advise` is stateless per call, so `plan_shift` wraps it with a sequential budget tracker. Starting from each plan’s remaining share (minimum across active `"5 hours"` and `"Week"` windows that do not reset before `morning_target`) and available wall-clock minutes until `morning_target` (computed in the Mac’s local timezone with explicit offset), it deducts per-task estimated limit share (agent median from `outcomes.py`, fallback `0.05` of 5-hour or `0.01` of weekly window) and duration (median, fallback `10 min`), routing routine tasks to local models when saving and marking later tasks `waits` once limit share or time runs out.
- **Exact restart recovery state machine (via `r7-2b`'s journal)**: the durable write-ahead journal (`rule_runs`, `rule_step_runs`, `rule_journal_events` with `detail_json`, `synchronous="FULL"`, and `load_open_runs(owner_kind)`) belongs to `rules.md` (`r7-2b`, `rules_store.py`). `night_shifts` and `night_tasks` hold shift settings and queue metadata only (no `night_events` table, no separate journal), and every night-task run, step transition, and audit event writes through `rules_store.append_journal_event(...)` with `owner_kind = "night"`. Startup runs `agent.reconcile_startup()` (`db.py:502-517, 1513-1543`), which marks open runs `interrupted` and cancels pending approvals/questions, so `NightRunner.recover()` runs after it and reads open `owner_kind = "night"` runs via `rules_store.load_open_runs(owner_kind="night")` (while `rules_runner.recover_runs()` handles `owner_kind = "rule"` only):
  - `queued` / `waiting`: stays queued for the next gate check.
  - `session_created`: copy exists, prompt not yet started; moves to `dispatching` (recording `dispatch_msg_count` inside `BEGIN IMMEDIATE`) before calling `handle_user_message`.
  - `dispatching`: checks `messages` and `sessions.run_outcome`; if a user message exists past `dispatch_msg_count`, treats it as `running` (never double-sends); only if none exists is it safe to send once.
  - `running`: first checks `night_tasks.pending_kind` and any `approvals`/`questions` rows cancelled since `run_started_at`; if one exists, marks `needs_you` with its saved question/approval text and keeps the copy intact. Next checks `last_run.outcome` and `facts`: advances to `ready` only when `last_run.outcome == "completed"`, every chosen project check passed for `facts.tree`, and `guard_tree == facts.tree` has zero `clear == True` findings (`checked.md:147`); `error`, `cut_off`, `turn_limit`, `stopped`, or `record.limit` settles `not_done` (or `needs_you` if uncommitted files remain); clear guard findings, clashes, or failed checks settle `needs_you`; `completed` with unverified changes enters `checking`. If `interrupted` with uncommitted changes and `resumed_count == 0` (and no pending approval/question/limit/guard), verifies/takes a snapshot, increments `resumed_count`, sets `keeper.live(session_id).checks_follow = True` (since `Live.checks_follow` is in memory), and resumes once with `GO_ON_MESSAGE`; else marks `needs_you` so zero lines are lost and no task loops forever.
  - `checking`: if `facts.results` holds passing results for every chosen check on `facts.tree` with zero clear `tests_guard` findings, settles `ready`; else re-runs unfinished chosen checks in a fresh check copy (or settles `needs_you` on failure/bend).
  - `ready` / `needs_you` / `not_done` / `skipped`: terminal for this shift, never re-run.
- **Secret scrubbing and morning report (`night_report.py`)**: load fresh project `Values` via `files_with_keys(project)` (and call `await agent.nets.begin(session_id, project, copy_path)` when a session exists) plus `without_secrets` before writing `night_tasks` (`prompt`, `title`, `outcome_reason`, `pending_text`), `night_shifts` (`stop_reason`, `report_json`), `rule_journal_events` (`detail_json`, via `r7-2b`), `check_events`, `run_spans`, and `rule_suggestions` (never relying on `Database._said` or `Nets.events`, which skip `role == "user"`). `night_report.py` is pure deterministic SQL + engine-facts aggregation, zero model calls, and fires one scrubbed `Notifications` alert (`kind: "night_report"`) on shift end or disk/battery pause.

### Repeated-correction rule learning (`rule_learn.py`)

- **Local-only detection (nothing leaves the Mac, no model call)**: v1 collects imperative user messages after an assistant turn (`role == "user"`, `asked is None`, `<= 240` chars) and `line_comments.body` (`s3-2b`), filtered by correction cues (`use`, `don't`, `never`, `always`, `instead`, `prefer`, `keep`, `remove`, `switch to`). Scrubs every candidate via freshly loaded project `Values` (`files_with_keys`), `Nets.out_of`, and `without_secrets` before storing or comparing (including `role == "user"` text). Cross-turn `by_hand` diff patterns are deferred in section 8 because no edit-text history exists today.
- **Normalization and clustering**: lowercases, strips punctuation/code ticks/paths/digits/stop words, stems `-s`/`-ed`/`-ing`, and clusters within the same project when exact normalized fingerprint matches, token Jaccard `>= 0.6` (min 2 shared non-stop tokens), or char-3-gram cosine `>= 0.72`. Fires only across **3 distinct sessions** (never 3 turns in 1 session).
- **Anti-nuisance rules**: max **1 offer per local calendar day** (`datetime.now().astimezone().date()`) across the entire app (`last_offered_at` column on `rule_suggestions`); `Never for this` persists `(project_path, fingerprint, pattern_json)` in `r7-2b`'s `rule_dismissals` (composite primary key `(project_path, fingerprint)`); `Not now` snoozes for 14 days; skips any pattern whose Jaccard similarity to an existing line in `AGENTS.md`/`CLAUDE.md` is `>= 0.6`.
- **Safe write (via `r7-2b` / `r7-5`)**: chooses `<project>/AGENTS.md` if present, else `<project>/CLAUDE.md` if present, else offers to create `<project>/AGENTS.md`. Writes detected offers into `r7-2b`'s `rule_suggestions` table (`source = "correction"`, `fingerprint`, `last_offered_at`) and checks `r7-2b`'s `rule_dismissals` table (no `rule_offers` table). Resolves the destination with `files/spots.py:find` or `disk.room_for` (blocking symlinks and `.git`). `GET /api/rules/suggestions?path=` (`r7-5`, guarded for paired phones) computes `current_hash` (SHA-256 hex or `null` if absent) and `diff_preview`. `POST /api/rules/suggestions/{id}/accept` (`r7-5`) accepts optional edited `sentence`, rejects secret-shaped lines with HTTP 422 via `files/hiding.py:has_secret(sentence)` (owned by `r7-1a`) plus project `Values` check (never writing `"..."`), verifies `expected_hash` matches disk (409 on mismatch or if absent file appeared), and writes atomically via `disk.make(spot, data)` or `disk.read` + `disk.replace(spot, new_data, found)`.

### SQLite tables (`night_shifts`/`night_tasks` queue + `check_events`/`run_spans` lazy; journal and suggestions live in `r7-2b`)

- `night_shifts(id TEXT PRIMARY KEY, state TEXT NOT NULL, morning_hour INTEGER NOT NULL, disk_floor_gb REAL NOT NULL, only_when_idle INTEGER NOT NULL, started_at TEXT, ended_at TEXT, stop_reason TEXT, report_json TEXT, report_seen INTEGER NOT NULL DEFAULT 0, updated_at TEXT NOT NULL)`
- `night_tasks(id TEXT PRIMARY KEY, shift_id TEXT, project TEXT NOT NULL, title TEXT NOT NULL, prompt TEXT NOT NULL, source TEXT NOT NULL, source_ref TEXT, preferred_agent TEXT, assigned_agent TEXT, agent_mode TEXT NOT NULL DEFAULT 'agent', sandbox_policy TEXT NOT NULL DEFAULT 'workspace', auto_approve INTEGER NOT NULL DEFAULT 1, fit_state TEXT NOT NULL, defer_reason TEXT, position INTEGER NOT NULL, state TEXT NOT NULL, session_id TEXT, copy_path TEXT, base_commit TEXT, dispatch_msg_count INTEGER, run_started_at TEXT, pending_kind TEXT, pending_text TEXT, resumed_count INTEGER NOT NULL DEFAULT 0, outcome_reason TEXT, cost_usd REAL, created_at TEXT NOT NULL, updated_at TEXT NOT NULL)` (no cascading FK on `sessions`; execution journal lives in `r7-2b`'s `rule_runs`, `rule_step_runs`, and `rule_journal_events`)
- `check_events(id INTEGER PRIMARY KEY AUTOINCREMENT, session_id TEXT NOT NULL, project TEXT NOT NULL, check_name TEXT NOT NULL, state TEXT NOT NULL, failed_count INTEGER NOT NULL DEFAULT 0, guard_kind TEXT, clear INTEGER NOT NULL DEFAULT 0, at TEXT NOT NULL)` (append-only, written by `WorkChecker._round` and `tests_guard` so `Week` retains caught failures after fixes)
- `run_spans(id INTEGER PRIMARY KEY AUTOINCREMENT, session_id TEXT NOT NULL, project TEXT NOT NULL, agent_id TEXT NOT NULL, started_at TEXT NOT NULL, ended_at TEXT NOT NULL, wait_seconds REAL NOT NULL DEFAULT 0, outcome TEXT NOT NULL)` (append-only per-run active span excluding approval/question waits, so `Week` sums multi-turn agent wait time)

Rule suggestions and dismissals (`rule_suggestions`, `rule_dismissals`) live in `r7-2b` (`rules.md`).

### New routes

All routes declare `allow(scope)` using `p8-1`'s `rights.py` (`verify_route_scopes(app)` fails closed). Paired-phone guard (`files/api.py:119-124`): whenever a caller is a paired phone (`"phone" in request.scope` or non-local host), `POST /api/night/tasks`, `GET /api/week`, and `GET /api/week/items` (when filtered by `path`/`project`) require `os.path.realpath(path) in {state.work.project_of(s) for s in await state.db.list_sessions()}`, else return `403 words.NO_KNOWN_PROJECT`. Unfiltered `GET /api/week` returns only known session projects. Rule offer routes (`/api/rules/suggestions*`, including `accept`, `snooze`, and `never`) live in `r7-5` (`rules.md`).

| Route | Scope | Purpose / key fields | Older helper |
| --- | --- | --- | --- |
| `GET /api/night` | `look` | Active/draft shift, `power`, `settings`, `last_report` summary | 404: hide Night shift |
| `GET /api/night/plan` | `look` | Ordered `items[]` (with `agent_mode`, `sandbox_policy`, `auto_approve`), `plan_hash`, `not_touched[]`, `fits_count`, `waits_count` | 404: hide Night shift |
| `POST /api/night/tasks` | `all` + known-project | Add task (`project`, `prompt`, `source`, `source_ref`, `preferred_agent`, optional `agent_mode`) | 404: hide `Queue for tonight` |
| `DELETE /api/night/tasks/{id}` | `all` | Remove queued task | 404: hide control |
| `POST /api/night/plan/reorder` | `all` | Reorder queued IDs (`ids[]`) | 404: hide control |
| `PATCH /api/night/settings` | `mac_only` | `morning_hour` (4..11), `disk_floor_gb` (1..100), `only_when_idle` | 403/404: `Change on your Mac.` |
| `POST /api/night/start` | `all` | Start shift bound to `plan_hash` (409 on stale plan or gate block) | 404: hide button |
| `POST /api/night/pause`, `/stop` | `answer` | Pause or stop active shift cleanly | 404: hide button |
| `GET /api/night/report?shift_id=` | `look` | Full morning report (`ready`, `needs_you`, `not_done`, `cost`) | 404: hide report |
| `POST /api/night/report/seen` | `look` | Marks morning report read across devices | 404: ignore |
| `GET /api/week?days=7&path=` | `look` + known-project | Five sections of weekly page with session IDs and top wait insight | 404: hide Week |
| `GET /api/week/items?metric=&path=` | `look` + known-project | Drill-down sessions behind a weekly count | 404: hide link |

```json
// GET /api/night/plan
{"plan_hash": "c3f8a1", "morning_target": "2026-12-27T07:00:00-07:00", "fits_count": 3, "waits_count": 1,
 "not_touched": ["Merges into main", "Pushes and PR replies", "Secret files (.env)", "Folders without Git"],
 "items": [{"id": "nt-1", "position": 1, "project": "/work/harbor-api", "title": "Fix CSV header wrap",
   "assigned_agent": "local", "agent_name": "Qwen3 14B", "agent_mode": "agent", "sandbox_policy": "workspace",
   "auto_approve": true, "fit": "fits", "reason": "Free on this Mac"},
  {"id": "nt-4", "position": 4, "project": "/work/billing", "title": "Rename fee column",
   "assigned_agent": "codex", "agent_name": "Codex", "agent_mode": "agent", "sandbox_policy": "workspace",
   "auto_approve": true, "fit": "waits", "reason": "Codex limit resets Monday"}]}
```

```json
// GET /api/night/report
{"shift_id": "ns-1", "is_unread": true, "ended_at": "2026-12-27T05:12:00Z", "stop_reason": "Disk space fell to 4.8 GB, floor is 5.0 GB",
 "ready": [{"task_id": "nt-1", "session_id": "s-1", "title": "Fix CSV header wrap", "proof": "+18 -4, 14 checks passed, no clash"}],
 "needs_you": [{"task_id": "nt-3", "session_id": "s-3", "title": "Handle empty invoice", "question": "Which value for empty tax?", "why": "question"}],
 "not_done": [{"task_id": "nt-4", "session_id": null, "title": "Rename fee column", "reason": "Disk space fell to 4.8 GB, floor is 5.0 GB"}],
 "cost": {"duration_seconds": 6480, "local_tasks": 2, "estimated_usd": 0.42, "by_agent": [{"agent_id": "codex", "tasks": 1, "estimated_usd": 0.42}]}}
```

## 6. Words (drafts)

Voice follows [voice.md](../voice.md): US English, curly apostrophes and quotes, sentence case, no em dashes, no exclamation marks, no banned terms, periods on notes and errors only.

| Place | Draft text |
| --- | --- |
| Night shift tab / Week tab | `Night shift` / `Week` |
| Composer Send menu / `/` | `Queue for tonight` / `/tonight` |
| Empty queue / empty Week | `No tasks queued for tonight.` / `No finished work in the last 7 days.` |
| Morning plan heading / note | `Plan before starting` / `Will not touch: main merges, pushes, PR comments, .env, non-Git folders.` |
| Fit / deferred labels | `Fits, free` / `Fits, 71% left` / `Waits, limit tight` |
| Power gates summary | `Disk space 42.1 GB free (floor 5.0 GB), plugged in, cool, idle 12 min` |
| Pause reasons | `Disk space fell to 4.8 GB, floor is 5.0 GB.` / `Mac unplugged, battery at 72%.` / `Mac too warm, waiting to cool down.` / `Low memory, waiting before starting next task.` |
| Non-Git refusal | `Night shift requires a Git project so each task runs in its own copy.` |
| Buttons | `Start night`, `Pause`, `Resume`, `Stop`, `Review 1 decision`, `Review 3 decisions`, `Skip`, `Always here`, `Add rule`, `Not now`, `Never for this` |
| Unread Home strip | `Last night: 2 ready, 1 needs you, Open report` |
| Report headings | `Ready`, `Needs you`, `Not done`, `What it cost` |
| Report cost line | `This Mac, 2 tasks, $0` / `Codex, 1 task, about $0.42 est.` / `Total time 1 h 48 min` |
| Restart recovery note | `Resumed after restart, kept saved changes in copy.` |
| Week headings | `In main`, `Waiting`, `Caught by checks`, `Rework by agent`, `Spent` |
| Week wait insight | ``Sessions waited 3 h 10 min for you, mostly for `npm test`. Always allow it in harbor-api?`` |
| Week rework line | `Codex: 7 in main, 2 needed follow-up fixes, 1 undone` |
| Rule offer heading / label | `Suggested rule for harbor-api` / `Add to AGENTS.md:` |
| Rule offer sources | `From: Add export dialog (Dec 21), Checkout fix (Dec 23), Settings (Dec 25)` |
| Mac-only / older helper | `Change on your Mac.` / `Update Hypergravity on your Mac to use Night shift and Week.` |
| `hyg` help lines | `hyg night            queue, plan, start, or read tonight’s report` / `hyg week             last 7 days in main, wait times, checks, spend` |

## 7. Pieces to build

| # | Title | After | Files | Done when | Tests |
| --- | --- | --- | --- | --- | --- |
| 1 | Night power, disk, thermal, and idle probe | none | `server/hypergravity_server/night_power.py` (new), `server/tests/test_night_power.py` (new) | Owned by `g7` and reused by `r7-3`: reads memory (`get_memory_telemetry`), disk (`os.statvfs` on project + data dir vs configurable `disk_floor_gb`, default `5.0` night / `2.0` rules), AC power, thermal state, and HID idle seconds with injectable readers; outputs `can_start`, `max_parallel`, and plain `reason` | `server/tests/test_night_power.py` |
| 2 | Night shift queue, plan preview, and journal adapter | r7-2b, l5-1, l5-3, s3-3, w5-7b | `server/hypergravity_server/night_store.py` (new), `server/hypergravity_server/night_plan.py` (new), `server/tests/test_night_store.py` (new) | Initializes `night_shifts` and `night_tasks` (queue metadata only, no `night_events` table or separate journal) lazily via `Database._run_write()` (no cascading FK on `sessions`); writes all run, step, `rule_journal_events` (`detail_json`), and `ENOSPC` state through `r7-2b`'s `rules_store.py` (`owner_kind = "night"`); reads open night runs via `rules_store.load_open_runs(owner_kind="night")`; scrubs via project `Values`/`without_secrets`; `night_plan.py` wraps `Pacer.advise` with sequential budget/time deduction until local-timezone `morning_target`; refuses non-Git folders | `server/tests/test_night_store.py` |
| 3 | Night shift runner, morning report, and restart test | g7-1, g7-2, n2-3, t5-2c | `server/hypergravity_server/night_runner.py` (new), `server/hypergravity_server/night_report.py` (new), `server/hypergravity_server/work_keeper.py`, `server/hypergravity_server/notifications.py`, `server/hypergravity_server/words.py`, `server/tests/test_night_runner.py` (new) | Runs tasks in own copies (`make_copy`) with approved `agent_mode`/`sandbox_policy`/`auto_approve`, appends issue/PR sources to `WorkRecord.tainted_by` before turn 1, writes `dispatching` through `r7-2b`'s journal before `handle_user_message`, uses `rules_store.load_open_runs(owner_kind="night")` for `NightRunner.recover()` checking `messages`/`run_outcome`/all chosen checks/`guard_tree` and cancelled approvals, sets `checks_follow = True` before `GO_ON_MESSAGE`, scrubs `night_*` rows and report; passes 20-task night with 1 restart and 1 full disk with 0 lost lines | `server/tests/test_night_runner.py` |
| 4 | Week page summary builder and event tables | l5-3, s3-3, s4-6 | `server/hypergravity_server/week_report.py` (new), `server/hypergravity_server/work_checks.py`, `server/tests/test_week_report.py` (new) | Initializes append-only `check_events` and `run_spans` lazily via `Database._run_write()`; records check results and `tests_guard` findings from `WorkChecker._round`; builds 5 weekly sections (in main, wait times + top blocker insight, check/`tests_guard` catches, rework by agent, spend) with contributing session IDs and zero praise, points, or streaks | `server/tests/test_week_report.py` |
| 5 | Local correction detector and offer builder | r7-1a, r7-2b, s3-2b | `server/hypergravity_server/rule_learn.py` (new), `server/hypergravity_server/instructions.py`, `server/tests/test_rule_learn.py` (new) | Reuses `has_secret(text)` from `r7-1a` and stores offers in `r7-2b`'s `rule_suggestions` (`source = "correction"`, `fingerprint`, `last_offered_at`) and `rule_dismissals` (`(project_path, fingerprint)`, `pattern_json`; no `rule_offers` table); scrubs `role == "user"` messages and `line_comments` via project `Values`/`Nets`/`without_secrets`; clusters across 3 distinct sessions; enforces 1/local-day cap, 14-day snooze, permanent `Never for this`, existing-line dedup; computes `current_hash` + `diff_preview` (`AGENTS.md` -> `CLAUDE.md` fallback) | `server/tests/test_rule_learn.py` |
| 6 | Helper routes, events, `add_always_allowed`, and `night_keep_awake` | p8-1, g7-3, g7-4, g7-5, l5-6 | `server/hypergravity_server/night_api.py` (new), `server/hypergravity_server/main.py`, `server/hypergravity_server/work_projects.py`, `server/hypergravity_server/work_keeper.py`, `server/tests/test_night_api.py` (new) | Registers `/api/night*` and `/api/week*` declaring `allow(scope)` (`look`, `answer`, `all`, `mac_only`) and `files/api.py:119-124` paired-phone known-project guard (`403 words.NO_KNOWN_PROJECT`); suggestion routes and `rule_offer_updated` live in `r7-5`; adds `add_always_allowed` to `ProjectChange`/`WorkProjects.change`; records `run_spans` in `work_keeper.py` (excluding approval/question waits); emits `night_updated` on `/ws/events`; adds `night_keep_awake` to `GET /api/status` | `server/tests/test_night_api.py` |
| 7 | Terminal commands (`hyg night`, `hyg week`, `hyg rules suggest`) | g7-6, r7-7, l5-11 | `server/hypergravity_server/hyg/night.py` (new), `server/hypergravity_server/hyg/week.py` (new), `server/hypergravity_server/hyg/rules.py`, `server/hypergravity_server/hyg/__main__.py`, `server/hypergravity_server/hyg/words.py`, `server/tests/test_hyg_night.py` (new) | Puts `hyg night` in `hyg/night.py` and `hyg week` in `hyg/week.py` (one line each in `__main__.py`), and extends `r7-7`'s `hyg/rules.py` with `suggest` (`--accept`, `--never`, `--later`), with `--json`, exit 0/1, and TTY confirm before `start` or `--accept` | `server/tests/test_hyg_night.py` |
| 8 | Shared Swift models, API calls, and view logic | l5-8, r7-1c, a8-4 | `shared/Models/NightShift.swift` (new), `shared/Models/WeekReport.swift` (new), `shared/Networking/NightCalls.swift` (new), `shared/Design/Copy.swift`, `tests/Tests/SharedTests/NightShiftTests.swift` (new) | Kindly decodes new routes and `night_keep_awake` with older-helper defaults; reuses `r7-1c`'s `RuleSuggestion` and `a8-4`'s `DecisionQueue` (no `RuleOffer.swift`, no `NightReviewQueue`); implements `NightQueueState`, `NightPowerPolicy.shouldHoldAwake`, `WeekSummaryState` (200-row folding), and `Copy.Night`/`Copy.Week` drafts | `tests/Tests/SharedTests/NightShiftTests.swift` |
| 9 | Mac UI and AC-gated `KeepAwake` | g7-6, g7-8, r7-6b, a8-7b, l5-9 | `mac/Hypergravity/Model/KeepAwake.swift`, `mac/Hypergravity/Model/AppModel.swift`, `mac/Hypergravity/Model/WindowModel.swift`, `mac/Hypergravity/Views/NightShiftView.swift` (new), `mac/Hypergravity/Views/WeekView.swift` (new), `mac/Hypergravity/Views/RuleOfferBanner.swift` (new), `mac/Hypergravity/Views/MacView.swift`, `mac/Tests/NightModelTests.swift` (new) | `KeepAwake` releases immediately on battery or night-shift pause; embeds `NightShiftView`, `WeekView`, and `RuleOfferBanner` inside `r7-6b`'s `RulesView` with one filled button, diff preview, and 3 sources; `Review N decisions` opens `a8-7b`'s `DecisionsView` filtered to waiting task IDs; `MacView` wires `a8` `Read aloud` for the morning report. By hand: unplug the Mac to verify KeepAwake releases and review Night shift and Week tabs. | `mac/Tests/NightModelTests.swift` |
| 10 | iPhone morning report, Week, and offers | g7-6, g7-8, r7-6c, a8-8b, l5-10 | `ios/Hypergravity/App/Navigator.swift`, `ios/Hypergravity/Views/HomeScreen.swift`, `ios/Hypergravity/Views/MacScreen.swift`, `ios/Hypergravity/Views/NightReportScreen.swift` (new), `ios/Hypergravity/Views/WeekScreen.swift` (new), `ios/Hypergravity/Views/RuleOfferView.swift` (new) | `HomeScreen` shows unread morning strip; `NightReportScreen` fits in 1 screen with `Review N decisions` opening `a8-8b`'s `DecisionsScreen` filtered to waiting task IDs (no `NightReviewScreen`); `WeekScreen` and `RuleOfferView` embed in `r7-6c`'s `RulesScreen` over Tailscale and Relay with Mac-only notes; `MacScreen` wires `a8` `Read aloud`. By hand: open the morning report on an iPhone and step through decisions. | `tests/Tests/SharedTests/NightShiftTests.swift` |

## 8. What is left out on purpose, and what is not certain

**Left out on purpose:**
- **Automatic morning merges, pushes, or PR replies**: the night shift produces verified drafts only; merging into `main` always waits for the person.
- **Model-written morning reports**: counts and reasons come strictly from SQLite and engine facts so nothing is hallucinated or softened.
- **Charts, streaks, scores, or praise on the Week page**: `README.md` specifies insight as a sentence, not a chart, and the brief excludes praise, points, and streaks.
- **Running a model to cluster or draft repeated rules**: deterministic local matching avoids hallucinations, network calls, and wasted limits.
- **Night shift on non-Git folders**: without Git copies, parallel or overnight edits cannot isolate safely from the user’s working folder.
- **Auto-writing `AGENTS.md` or `CLAUDE.md`**: every rule addition requires explicit review of the exact diff preview and `Add rule`.
- **Fourth picker choice inside the message box**: `Queue for tonight` stays in the Send menu and `/tonight` to preserve `README.md` rule 6.
- **Second decision queue in `night.md`**: `speaking.md` (`a8`) owns `GET /api/decisions`, `DecisionQueue`, ordering, and eligibility rules; the morning report opens `DecisionsView` / `DecisionsScreen` filtered to its waiting task IDs.
- **Cross-turn `by_hand` edit-pattern clustering in v1**: `messages.by_hand_json` stores paths only and `files/typed.py:121-145` overwrites `file.base`/`file.lines`, so v1 rule learning uses `role == "user"` messages and `line_comments` until a bounded scrubbed edit-snippet log exists.

**Expectations for sibling contracts (`t6`, `v6`, `d6`, `m6`, `r7`, `a8`, `g8`, `p8`, `i8`):**
- `r7` (`rules.md`) owns the `Rules` shell (`WindowModel.Place.rules`, `Route.rules`, sidebar entry), the single unattended journal (`rules_store.py`, `r7-2b`), `has_secret` (`r7-1a`), and `rule_suggestions` / `rule_dismissals` routes (`r7-5`); `g7` owns `night_power.py` (`g7-1`, reused by `r7-3`) and embeds `NightShiftView`, `WeekView`, and `RuleOfferBanner` inside `Rules`.
- `a8` (`speaking.md`) owns the single decision queue (`GET /api/decisions`, `DecisionQueue`); `g7`'s morning report opens `DecisionsView` / `DecisionsScreen` filtered to its waiting tasks, and reuses `a8`'s `Read aloud` control.
- `g8` (`glance.md`) reuses `NightReportScreen` data for morning Widgets/Shortcuts and `a8`'s `DecisionQueue` for decision review.
- `v6` (`preview.md`) can attach before/after screenshots to `report.needs_you[]` rows when available without changing report shape.
- `m6` (`several.md`) can let multi-repo night tasks reuse its group copy setup; `p8` (`places.md`) owns `rights.py` (`p8-1`) and keeps night tasks pinned to the local Mac; `i8` (`moving-in.md`) wraps `Copy.swift`/`words.py` last (`i8-2a..2g`).

**What is not certain:**
- **`KeepAwake` when the Mac app is quit**: `KeepAwake.swift` lives in the Mac app; if the user quits the app completely while leaving the helper running, verify whether the helper should optionally spawn `caffeinate -i` while `night_keep_awake` is true and AC power is connected.
- **macOS thermal/battery probing permissions**: `pmset -g batt` and `pmset -g therm` work unprivileged on macOS 14+, though `pmset -g therm` output varies across Apple Silicon generations; Piece 1 tests must cover missing or unparseable output conservatively (cap at 1 task, never claim `critical` erroneously).
- **Correction clustering thresholds**: Jaccard `>= 0.6` and char-3-gram cosine `>= 0.72` should be tuned against real multi-session histories to keep false merges low while still catching paraphrased corrections.
- **Electricity cost for overnight local runs**: local tasks report `$0` to match `l5` (`limits.md`).
