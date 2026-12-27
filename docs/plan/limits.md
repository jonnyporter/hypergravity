# Step 5 contract: limits, handing over, guards, races, and split work

Belongs to [the design notes](../contracts.md) (Step 5, ideas 5, 6, 7, and 10 in section 4), the feature list, [engine.md](engine.md), [agents.md](agents.md), and [voice.md](../voice.md).

## 1. What it is for

This part keeps work moving across Claude Code, Codex, Antigravity, and models on this Mac without burning a plan overnight or losing context when an agent stops. It compares each agent’s remaining limit with the time until reset, stops runaway loops from outside the model, hands unfinished work cleanly to another agent in the same copy with a hop cap, races two agents on the same task under the same checks, and splits a large plan into parts that merge as one. It keeps the four session states (`Needs you`, `Ready`, `Working`, `Done`) and adds no fifth place on the first screen.

What a person can do here that they cannot do today:
- See remaining limit against reset pace, routine-task suggestions, estimated API-equivalent cost, and per-project track record in This Mac (today `WorkerChoice` and `SettingsView` only print raw `AgentInfo.Usage.words()` strings, with no pacing, persistence across restarts, or outcome record).
- Hand off step 4 of 6 to Codex or a model on this Mac in the same copy within a minute, carrying what was agreed and what failed, or switch cleanly without dead ends (today `agents/run.py` `catching_up()` sends raw transcript excerpts up to 40,000 characters, and `WorkSteps` only offers manual `Use Codex` after a limit error).
- Help a model out of a circle before anything is stopped, never stop for silence or long work, keep every emptied file recoverable, and stop only when the disk is nearly full.
- Run two agents side by side on the same task with the same checks, keep the winner with one click, and turn a plan into linked parts whose disjoint steps run together and merge into `main` as one verified merge.

## 2. What one sees

Look stays unchanged: `HG.background` near-black, `Newsreader` (`.brand`) only for `Hypergravity`, `HG.accent` only for the one filled button per screen, thin `Rule()` separators instead of boxes, no decorative icons, no badges, no emoji. `MacOverview` has zero filled buttons (`Settings` and `Look again` are quiet/outlined).

### Mac (1,100 pt window: `Sidebar` 270 pt + `MacOverview` 830 pt)

```
+----------------------------+-----------------------------------------------------------------------------+
| Hypergravity           (+) | This Mac                                                                    |
|                            |                                                                             |
| (O) This Mac               |                  (   memory ring   )                                        |
|     Qwen3 14B              |            Model 10.4 GB   Apps 14.2 GB   Free 11.4 GB                       |
|     11.4 of 36 GB free     |                                                                             |
|                            | Agents and limits                                          Look again       |
| Needs you                  | --------------------------------------------------------------------------- |
| * Importer retry           | Claude Code   Max, 8% of 5 hours left, resets at 4:00 PM                    |
|   Stopped at 2:14 AM,      |               Running ahead of pace, small fixes suggest Qwen3 14B          |
|   same error 4 times       |               In harbor-api, 12 of 14 reached main, 14 min median, 2 rounds |
|                            | --------------------------------------------------------------------------- |
| Ready                      | Codex         Pro 100, 71% of week left, resets Monday                      |
| o Billing cleanup          |               Room for long work, in harbor-api 9 of 10 reached main        |
|   2 agents finished,       | --------------------------------------------------------------------------- |
|   Codex passed 34 checks   | Antigravity   Ready, 62% of 5 hours left, resets at 5:30 PM                 |
|                            |               Does not report cost, in harbor-api 4 of 6 reached main      |
| Working                    | --------------------------------------------------------------------------- |
| ~ Search rewrite (4 parts) | Auto hand-over when limit is reached                            [  off ]    |
|   3 working, 1 waiting     | Suggest a model on this Mac when a limit is low                 [  on  ]    |
|   for Parse input          |                                                                             |
|                            | Usage, last 7 days                                        All projects      |
| Done                       | --------------------------------------------------------------------------- |
| v Rate limits              | Claude Code   1.2M read, 84% cached, about $14.20 if billed by API          |
|   All 55 lines in main     | Codex         680K read, 76% cached, about $6.80 if billed by API           |
|                            | This Mac      420K read, $0                                                 |
|                            |                                                                             |
|                            | Stop guards                                                  Settings       |
|                            | --------------------------------------------------------------------------- |
|                            | Circle told after 4 times, under 2 GB free                                  |
+----------------------------+-----------------------------------------------------------------------------+
```

Inline inside `ConversationView` and `SidePanel` (shown only when a session uses them):
- **Agreed bar** above transcript (`ConversationView`): folded line `Agreed: Fix retry backoff, pytest must pass` + `Edit`; expands to `Goal`, `Decisions`, `Checks`, `Boundaries`, and `Tried and failed (3)`.
- **Guard or limit row** in `NextStep` (`WorkRow`): `(*) Stopped at 2:14 AM, same error 4 times, files are saved   Undo changes   [Continue]`, or `(*) Claude Code limit resets at 4:00 PM, Codex has 71% left   Resume at 4:00 PM   Clean hand-over   [Use Codex]`. External agents in `Auto` mode stop post-step on emptied files and show `Undo changes` only when a snapshot exists.
- **Hand-over line** in transcript (quiet line matching `Copy.swift`): `Handed over to Codex at step 4 of 6, kept goal and 3 failed attempts`.
- **Race comparison** in `SidePanel` (conditional tab `Race`, like `.clash` and `.main`, shown only when `work.race` is set): two columns under `Rule()`, no cards: `Codex` (`34 passed`, `+48 -12`, `4 min 10 s`, `$0.42 est.`, recommended) vs `Claude Code` (`32 passed, 2 failed`, `+91 -20`, `6 min 02 s`, `$0.88 est.`), one filled button `[Keep Codex]`.
- **Split plan preview / group view** in `SidePanel` (tab `Plan`, via `Split plan` on a multi-step plan): draft parts with `touches`, `after` dependency, agent picker per row, and one filled button `[Start 4 parts]`; once running, shows each part’s `StatusMark`, clash hint, and once all parts are in the group branch, `[Merge into main]`.

### iPhone (393 pt wide: `MacScreen` below `ModelList`, and `ChatScreen`)

```
+-------------------------------------+    +-------------------------------------+
| < Back          Your Mac      Relay |    | < Importer retry                    |
|                                     |    | +48 -12  32 passed  no clash  main  |
|  (  memory ring  )  Qwen3 14B       |    |-------------------------------------|
|                     11.4 GB free    |    | Agreed: Fix retry backoff     Edit  |
|                                     |    | 3 failed attempts recorded          |
| Agents and limits                   |    |-------------------------------------|
| ----------------------------------- |    | Handed over to Codex at step 4 of 6 |
| Claude Code                         |    |   Kept goal and 3 failed attempts   |
| 8% of 5 hours left, resets 4:00 PM  |    |                                     |
| Running ahead of pace               |    | * Stopped at 2:14 AM, same error    |
| 12 of 14 in main, 14 min median     |    |   4 times, files are saved          |
| ----------------------------------- |    |                                     |
| Codex                               |    | [            Continue             ] |
| 71% of week left, resets Monday     |    |            Undo changes             |
| 9 of 10 in main, 11 min median      |    |-------------------------------------|
| ----------------------------------- |    | What should the agent do?      Send |
| Usage, last 7 days                  |    +-------------------------------------+
| Claude Code  84% cached, about $14  |
| Codex        76% cached, about $7   |    Race (sheet from Home or fact line):
| This Mac     420K read, $0          |    | Codex        34 passed  +48 -12     |
| ----------------------------------- |    | Claude Code  2 failed   +91 -20     |
| Auto hand-over             [ off ]  |    | [          Keep Codex             ] |
| Change defaults on your Mac.        |    +-------------------------------------+
+-------------------------------------+
```

### Parts from top to bottom

| Place | Shows | Source (route and field) | `shared/Design` / existing view |
| --- | --- | --- | --- |
| `Sidebar` / `HomeScreen` group row | One roof for a split plan, worst state of parts, summary (`3 working, 1 waiting`), expands to child rows | `GET /api/sessions` `work.group`, `GET /api/groups`, `/ws/events` | `StatusMark`, `RowText`, `Chevron`, `Rule`, `SessionRow` |
| `Sidebar` / `HomeScreen` limit or guard row | `limit` or `guard` line and quick action where short | `GET /api/sessions` `work.state`, `work.why`, `work.line`, `work.next`, `work.also` | `SessionRow`, `SessionReason`, `StatusMark`, `Rule` |
| `MacOverview` / `MacScreen` Agents and limits | Name, plan, `% left`, reset time, pacing, routine suggestion, project record; tap expands contributing sessions | `GET /api/workers?path=&days=7` `agents[]`; fallback `GET /api/agents` | `MacLabel` / `SectionLabel`, `RowText` / `MacRowText`, `Rule`, `QuietButtonStyle`, `Chevron` |
| `MacOverview` / `MacScreen` routing switches | `Auto hand-over`, `Suggest model on this Mac when low` (Mac toggles; iPhone read-only note) | `GET /api/workers` `settings`, `PATCH /api/workers/settings` | `SwitchRow` (MacParts), `RowText` (iPhone), `Rule` |
| `MacOverview` / `MacScreen` Usage, last 7 days | Summary per agent: read count, cache share, est. API-equivalent cost (`$0` on this Mac); tap opens daily list | `GET /api/workers?path=&days=7` `cost[]` | `MacLabel` / `SectionLabel`, `RowText`, `TypeStyle.monoSmall`, `Rule` |
| `MacOverview` Stop guards summary | Active thresholds on one line; `Settings` opens guard bounds and `fallback_order` sheet | `GET /api/workers` `settings.guards`, `settings.fallback_order` | `MacRowText`, `QuietButtonStyle`, `Rule` |
| `ModelChooser` / `ModelChooserSheet` | What is left of each plan as a ring and a number, when it starts over, routine suggestion when low, comparing on Git projects | `GET /api/workers?path=`, `GET /api/agents` | `LeftRing`, `ChooserParts` |
| `ConversationView` / `ChatScreen` Agreed bar | Comes from `s3-7b` / `s3-8` (`GET`/`PATCH /api/sessions/{id}/agreed`, with `boundaries`, `revision`, and `failed_tries`); `l5-9` adds `⌘⌥6` toggle only | `GET`/`PATCH /api/sessions/{id}/agreed` (from `s3-2a`) | `SectionLabel`, `Rule`, `RowText`, `QuietButtonStyle`, `Text.marked` |
| `ConversationView` / `ChatScreen` `NextStep` | Guard stop, limit reset, hand-over progress, or race/group ready action; single filled button | `work.next`, `work.also`, `work.limit`, `work.guard`, `work.handover` | `WorkRow`, `PillButtonStyle`, `QuietButtonStyle`, `StatusMark` |
| `ConversationView` / `ChatScreen` transcript | Quiet hand-over line with expandable brief (existing single-row `helper` tool calls stay as-is) | `ChatMessage.asked` (`do: "hand_over"`) | `Copy.swift` note style, `StepList`, `Rule` |
| `SidePanel` / sheet `Race` | Side-by-side comparison of 2 copies: checks, `+added -removed`, duration, est. cost, reason, `Keep <agent>` | `GET /api/races/{race_id}`, `/ws/events` | `SectionLabel`, `Rule`, `TypeStyle.monoSmall`, `PillButtonStyle` |
| `SidePanel` / sheet `Plan` (`Split plan`) | Draft parts with `touches`, `after`, agent picker, `Start N parts`; live part list and `Merge into main` | `POST /api/groups/propose`, `GET /api/groups/{id}`, `/ws/events` | `StatusMark`, `RowText`, `ChoiceButton`, `Rule`, `PillButtonStyle` |

## Guards: help before stopping

No limit on steps. These apply to models on this Mac. Agents with their own loop (Claude Code, Codex, Antigravity, ACP) handle circles themselves.

- **Circles:** the same call with the same arguments and result, alone or as a cycle of two or three calls, `same_error_limit` times in a row: the model gets a note with the step's result. After three notes the fourth round ends the work (`no_progress`). Different files, pages or searches are never a circle. A successful step that took 20 seconds or more was waiting and does not count.
- **Equal errors:** every `same_error_limit` equal errors since the last changed file give a note; the fourth round ends the work (`same_error`).
- **Silence** is no error. Commands have no time limit unless the model sets one. A process that died or a broken connection ends at once with its reason.
- **Emptied files** never stop the work. The step says so; the text from before is copied to `kept_before/<session>` beside the database, also where no snapshot holds the file, and the step has an Undo that puts it back (never over text written since). Keys and passwords are never copied, so emptying a large key file is refused as a single step (not in Bypass). External agents that write without asking are covered by the snapshot only.
- **Disk:** work ends only under `min_free_disk_gb`. What one run uses does not matter.
- A Stop keeps the messages that wait in line. They stay in the conversation, paused, in their order, with their pictures and attachments. Each is sent, changed or removed by hand; nothing is sent by itself, and the next new message goes first. They survive a restart of the helper, recordings only as long as it runs.

## Trying again: as long as it helps

No fixed number of rounds. Failed checks, a watched pull request and a clashing merge go back to the agent for as long as each try comes closer or something is new. After two tries in a row without a change the work stops and everything stays as it is.

- **Watched pull request:** new words from a person, another failing check or fewer of them always count. The same words again, also from a bot after a push, are no news. When it has stopped, the request page says so and `Continue` goes on.
- **Clash in a merge:** fewer clashing places, or others because the target moved on, go on. When it stops, the merge queue names the files that are left.

## Trying again: as long as it helps

No fixed number of rounds. Failed checks, a watched pull request and a clashing merge go back to the agent for as long as each try comes closer or something is new. After two tries in a row without a change the work stops and everything stays as it is.

- **Watched pull request:** new words from a person, another failing check or fewer of them always count. The same words again, also from a bot after a push, are no news. When it has stopped, the request page says so and `Continue` goes on.
- **Clash in a merge:** fewer clashing places, or others because the target moved on, go on. When it stops, the merge queue names the files that are left.

## 3. Every state

| State | Shown | Button |
| --- | --- | --- |
| Nothing there yet | Agent rows say `No finished sessions yet` under usage; Usage says `No usage recorded in the last 7 days` | `Look again` (quiet) |
| Still looking | Agent rows show `Checking status` with saved limits dimmed; Usage and record show `Loading usage` | None |
| Helper not reachable | Mac shows `HelperNotice` in `StartView`/`MacOverview`; iPhone shows `OutOfReach` with last known time and no live controls | `Try again` (filled) |
| One | Single agent, single race (2 copies), or 1-part group renders inline with no extra headers or plural words | Matching action (`Use Codex`, `Keep Codex`, `Merge into main`) |
| Many (200) | `SessionGroups` keeps `Done` folded after 5 (`Show all 200`); `GET /api/sessions` reads cached `WorkRecord` without probing agents; record drill-down paginates 50 per page | `Show all 200` / `Show fewer` |
| An error | Inline `ProblemLine` (Mac) or `NoticeLine` (iPhone) in `HG.bad`: what failed, what stayed safe, next step (`Couldn’t hand over to Codex. Files are unchanged. Try again or pick another agent.`) or missing-snapshot notice on large non-Git folders | `Try again` (outlined) |
| Very long name | Agent, session, branch, and file names truncate middle in tabs (`truncationMode(.middle)`), tail in rows (`lineLimit(1)` or `2`), full name in VoiceOver and `.help()` | Same |
| Large text | `ButtonPair` stacks vertically under `typeSize.isAccessibilitySize`; Race columns stack top-to-bottom; agent usage and record wrap to 3 lines | Same, full width |
| Phone off local network | Connects via Tailscale or relay automatically; `workers`, `races`, `groups`, `agreement`, and hand-over work over relay; Mac-only toggles show `Change defaults on your Mac.` | Same except Mac-only toggles disabled |

## 4. What each tap, click, and key does

Checked against `README.md` tap budget: seeing what needs you is 0 taps, knowing whether it works is 0 taps, stopping is 1 tap (`⌘.`), handing to another agent is at most 2 taps (`Use Codex` is 1 tap on limit; `WorkerChoice` switch is 2 taps). Nothing starts, deletes, or merges without a click or explicit prior opt-in switch.

| Tap, click, or key | Does | While under way | When it fails |
| --- | --- | --- | --- |
| `Use Codex` (on `limit`) | `POST /api/sessions/{id}/do` `{"do": "switch", "why": "limit", "agent": "codex"}` (omits `agent` on older helpers); keeps copy, sends brief | Disabled, `Working`, `Handing over to Codex` | 409 returns fresh `work`; files unchanged; original agent stays |
| `Clean hand-over` (at the foot of the chooser; hidden if `GET /api/workers` is 404) | Sends `switch` with `"agent"` and `"clean": true` (keeps `<agreed>` and `<progress>`, drops `<failed_tries>` and earlier thread) | Same | Same |
| `Resume at 4:00 PM` | `POST /api/sessions/{id}/do` `{"do": "wait", "why": "limit"}` (existing behavior) | `Working`, `Resuming at 4:00 PM`, `Stop` | 409 if limit already reset; refreshes row |
| `Continue` (on `guard`) | `POST /api/sessions/{id}/do` `{"do": "go_on", "why": "guard"}`; resets that guard’s counter once | Disabled, moves to `Working` | 409 if state changed; shows updated `work` |
| `Undo changes` (on `guard`, hidden when no snapshot) | Opens `Restore` confirmation, then `POST /api/sessions/{id}/restore` (existing 2-tap path) | `Restoring files` | Shows helper refusal; copy untouched |
| `Auto hand-over` switch (Mac) | `PATCH /api/workers/settings` `{"hand_over_auto": bool}` (off by default; max 2 auto switches per user turn via `attempted_agents`, matching `waits_again`) | Optimistic toggle, rolls back on error | `ProblemLine`; reverts switch |
| `Suggest model on this Mac` switch (Mac) | `PATCH /api/workers/settings` `{"suggest_local_when_low": bool}` (on by default; suggests only) | Same | Same |
| `Settings` on `Stop guards` (Mac) | Opens sheet for `guards` thresholds and `fallback_order` reorder; `Save` calls `PATCH /api/workers/settings` | `Save` disabled until valid and changed | 422 field error; keeps draft |
| `All projects` filter (Mac, Usage) | Toggles current project path vs all projects on `GET /api/workers?path=&days=7` | Keeps previous rows dimmed | `ProblemLine`; keeps previous filter |
| `Edit` on Agreed bar | Inline fields for `goal`, `decisions`, `boundaries`, and `checks`; `Save` sends `PATCH /api/sessions/{id}/agreed` (from `s3-2a`) | `Save` disabled until changed | Inline error; keeps draft |
| Click a number in record or cost | Opens list (`GET /api/workers/runs?agent=&path=`); deleted sessions show `Deleted session` with no link | `Loading sessions` | `ProblemLine` |
| `Start race` (chooser / `hyg race`) | Opens a sheet for 2 or 3 models; `Start race` sends `POST /api/races` | `Starting 2 copies` | 409 on non-Git or unready agent; cleans half-created copy |
| `Keep Codex` (`Race` panel) | `POST /api/races/{race_id}/keep` `{"session_id": "..."}`; marks winner ready to merge, enables `Remove other copy` | Disabled until reply | 409 if already decided; refreshes race |
| `Remove other copy` (after `Keep`) | Confirmation prompt, then `POST /api/races/{race_id}/remove-loser` `{"confirm": true}`; removes/Trashes copy before archiving session, keeps race metrics (`Copy removed`) | `Removing copy` | Keeps session, snapshots, and copy untouched; shows reason |
| `Split plan` (`Plan` tab / `hyg split`) | `POST /api/groups/propose` drafts parts with `touches`, `after`, suggested agents; starts nothing | `Drafting parts` | 409 if < 2 steps or non-Git |
| `Start 4 parts` (after draft review) | `POST /api/groups/{id}/start`; creates `hyg/group-<short>`, starts ready parts in own copies | Group enters `Working` | 409 on cycle in `after` or unready agent |
| `Merge into main` (on finished group) | `POST /api/groups/{id}/land`; runs `WorkLander.land_branch` as one merge into target branch | Group shows `landing` steps | Stops on clash or check failure; `main` unchanged |
| Group chevron / `⌘⌥6` / `⌘J` / `⌘.` | Expands group rows; `⌘⌥6` toggles `Agreed` bar; `⌘J` visits `guard`/`limit`; `⌘.` stops current run | Instant / existing | Existing |

## 5. Data

### Existing routes and fields reused

| Route | Reused fields / note |
| --- | --- |
| `GET /api/agents` | `agents[]`: `id`, `name`, `state`, `plan`, `models`, `default_model`, `usage[]` (`name`, `used`, `resets_at`) |
| `GET /api/sessions`, `GET /api/sessions/{id}` | `SessionSummary` (`id`, `title`, `workspace_path`, `copy_of`, `agent_id`, `model_id`, `agent_mode`, `sandbox_policy`, `plan_steps`, `last_run`, `work`) |
| `POST /api/sessions/{id}/do` | `do`, `why`, `asks`, `message` (409 returns `{"detail", "work"}`; `StepRequest` ignores unknown fields on older helpers) |
| `GET`/`POST /api/sessions/{id}/restore` | Snapshot preview and undo (no snapshots for non-Git folders > 20,000 files or > 500 MB per `git_work.py:43`) |
| `GET /api/sessions/{id}/checks`, `GET`/`PATCH /api/project` | Chosen checks, `checks_by_itself`, `always_allowed`, `lands_by` |
| `GET /api/models`, `GET /api/status` | Local model `fit`, `uses_tools`, `loaded`, `memory_available_gb` (caps parallel split parts when < 6 GB free) |
| `/ws/sessions/{session_id}` | Per-session socket only (`main.py:856-887`); no global events there |

`GET /api/agents` gaps today: `claude_code.py` only updates `usage` on `rate_limit_event` during a run (empty after restart); `antigravity_limits()` runs only after initial probe. Feed existing `server/hypergravity_server/pacing/` (`Pacer(get_config_path().parent / "pacing" / "plans.json")`), which persists readings with its plan-level `at` timestamp (`seen_at` on `Outlook`), keeps its exact `plans.json` keys (`at`, `limits`, `no`, `saves`; `used`, `ends`, `span` tested by `server/tests/test_pacing.py`), and clears an agent's plan via `forget(plan)` when `info.state == "signed_out"` or account/plan fingerprint changes (matching `catalog.py:165-166`). Refresh `antigravity` on run start/end (throttled to 60 s). Do not create `pacing.py` or an `agent_usage` table.

### New and extended helper routes

Capability probe: `GET /api/workers` returning `200` advertises Step 5 support (`agent`, `clean`, `guard`, `races`, `groups`). On `404`, apps omit `agent`/`clean` from `POST /api/sessions/{id}/do` and hide `Clean hand-over`, `Start race`, and `Split plan`.

| Route | Method | Auth | Purpose | Older helper fallback |
| --- | --- | --- | --- | --- |
| `/api/workers?path=&days=7` | `GET` | `require_auth` | Agents with `usage`, `outlook`, `record`, and `cost`, plus task-level `advice` and `settings` | 404: `GET /api/agents` usage only |
| `/api/workers/runs?agent=&path=&limit=50&offset=0` | `GET` | `require_auth` | Sessions behind a record/cost number (marks deleted rows `deleted: true`) | 404: hide drill-down link |
| `/api/workers/settings` | `PATCH` | `require_this_mac` | Validate and save `hand_over_auto`, `suggest_local_when_low`, `guards`, `fallback_order` | 404/403: `Change defaults on your Mac.` |
| `/api/sessions/{id}/agreed` | `GET`, `PATCH` | `require_auth` | Comes from `s3-2a` (`work_agreed.py`, `goal`, `decisions`, `boundaries`, `checks`, `revision` 409 lock, `failed_tries[]`) | 404: hide Agreed bar |
| `/api/sessions/{id}/do` | `POST` | `require_auth` | Extend `switch` with optional `agent` (validated against `WorkKeeper._helpers()`), `clean: bool = false`; `go_on` with `why: "guard"` resets tripped counter | Probe first; omit `agent`/`clean` on 404 |
| `/api/races` | `POST` | `require_auth` | Create 2-agent (max 3) race pinned to one `base_commit` | 404: hide `Start race` |
| `/api/races/{race_id}` | `GET` | `require_auth` | Side-by-side comparison, recommendation, `loser_removed` flag | 404: show sessions separately |
| `/api/races/{race_id}/keep` | `POST` | `require_auth` | Record winning `session_id` (no auto-delete, no auto-merge) | 404: merge manually |
| `/api/races/{race_id}/remove-loser` | `POST` | `require_auth` | Require `kept_session_id` and `{"confirm": true}`; remove/Trash copy first, then archive session | 404: hide button |
| `/api/groups/propose` | `POST` | `require_auth` | Draft split plan from `session_id` or `plan_steps` without starting | 404: hide `Split plan` |
| `/api/groups` | `POST`, `GET` | `require_auth` | Save draft or list `{"groups": [GroupSummary]}` | 404: flat session list |
| `/api/groups/{group_id}` | `GET`, `PATCH` | `require_auth` | Inspect or edit draft parts before start | 404: hide group view |
| `/api/groups/{group_id}/start` | `POST` | `require_auth` | Create `hyg/group-<short>` via `make_copy(branch_name=...)`, start ready parts | 404: hide button |
| `/api/groups/{group_id}/land` | `POST` | `require_auth` | Merge integration branch into target via `WorkLander.land_branch` | 404: merge parts by hand |
| `/ws/events` | `WS` | `socket_is_allowed` | Global stream emitting `group_updated` and `race_updated` | 404: poll `GET /api/groups` and open race |

### Frozen enums, bounds, and rules

- **`work.why` strings**: add `guard` (`Work.Reason.guard`, ordered right after `limit` in `work.py:_ORDER`). Existing `limit` carries optional `handover`. Races and groups attach optional `work.race` / `work.group` alongside normal states (`ready`, `working`, `done`, `failed`).
- **`Work.Action` additions** (mapped in `hyg/follow.py:_COMMANDS`): `clean_switch` (`hyg go --clean`, triggers `switch` with `clean: true` inside `work.also` slot 2 or menu), `keep_race` (`hyg race keep`), `remove_loser` (`hyg race remove-loser`), `split_plan` (`hyg split`), `start_group` (`hyg split --start`), `land_group` (`hyg land --group`). Existing `switch`, `wait`, and `go_on` stay reused.
- **`server/hypergravity_server/pacing/` (already implemented and tested in `server/tests/test_pacing.py`)**: do not create `pacing.py`. Call `Pacer.saw(plan, limits, at)` when agents report usage, `Pacer.said_no(plan, until, at)` on limit errors, `Pacer.outlook(plan, now)` (`left`, `resets_at`, `to_come`, `used_up_until`, `runs_out_at`, `seen_at`), and `Pacer.advise(Piece(is_hard, choice, tried), plans, local, now)` (`because`: `"chosen" | "plenty" | "hard" | "saving" | "failed" | "used up" | "nothing" | "unknown"` with `_SLACK = 0.1` and `_EARLY = 1 / 7`). Extend `pacing/__init__.py` in `l5-1` in two small ways while keeping its `plans.json` schema unchanged (one plan-level `at` timestamp, no per-limit `read_at`): (1) pace `"5 hours"` windows too (inferring a 5-hour span when `name == "5 hours"` or `ends - at <= 6 * _HOUR`) so non-hard work gets an early `"saving"` warning and `runs_out_at` even before `"Week"` runs behind (without altering `"Week"`/`"Month"` cases in `test_pacing.py`), and (2) add optional `plan: str | None = None` to `Pacer.forget(plan)`, popping that entry and calling `self._save()` instead of `unlink()` when other plans remain.
- **`guards` and `fallback_order` bounds** (422 if outside): `same_error_limit` 2..20 (4), `emptied_min_lines` 20..5000 (200), `emptied_min_bytes` 512..1048576 (8192), `min_free_disk_gb` 0.5..50.0 (2.0).
- **Hand-over helper & clean rules**: `WorkKeeper._helpers()` includes ready external agents plus ready local models (meeting `fit` and `uses_tools`), excludes `from_agent` until its `resets_at`, respects `fallback_order` then `Pacer.advise`, and enforces `attempted_agents` + max 2 auto switches per user turn (cleared on user message or after reset). When `clean: true`: `Asked.clean = True` and `Work.handover.clean = True`, `run_agent()` clears/bypasses `ref` (including on `SessionGone` retry), and `conversation.write_out()` cuts local history before the latest clean hand-over message.
- **Storage, locking, and secret scrubbing**: `Pacer` persists usage in `<config_dir>/pacing/plans.json` (no `agent_usage` table). Agreed state (`goal`, `decisions`, `boundaries`, `checks`, `revision`, `failed_tries[]`) comes from `s3-2a` (`work_agreed.py`, no `agreement.py` or `session_agreements` table). `outcomes.py`, `races.py`, and `groups.py` create tables lazily and execute every write through `Database._run_write()` under `self._write_lock`. Scrub `races`, `plan_groups`, `plan_parts`, and `session_outcomes` against freshly loaded project `Values` via `files_with_keys` (never relying solely on in-memory `Nets._of`). Await `nets.begin()` before storing run text, and scrub `role="user"` messages whose `asked.do == "hand_over"` in `Database._said()` and `Nets.events()`. `session_outcomes` uses no cascading FK on `sessions` so deleted sessions keep aggregate stats.
- **Git & landing rules**: `git_work.make_copy()` accepts optional `base_commit` and `branch_name`. `POST /api/races/{race_id}/remove-loser` never touches `DELETE /api/sessions/{id}` directly: it runs `remove_copy()` / Trash first, then archives the session (keeping `session_outcomes` and race metrics); if removal fails, session, snapshots, and copy all stay intact. Groups land `hyg/group-<short>` via `WorkLander.land_branch(project, branch, target)` over `git_merge.put_into()`, and part-copy `clean_up()` plus `"In main"` status stay blocked until `group.state == "landed"`.
- **Guard boundary**: `tools.py` intercepts local model writes only. For external agents, pre-write checks run only on intercepted approval requests (`claude_code.py:_decide`, `codex.py:_answer`, `acp.py:_answer`); `Auto` mode and shell redirections rely on post-step detection plus `restore` (with no snapshot fallback on non-Git folders over 20,000 files or 500 MB). Bypass skips the emptied-file guard. Repeated errors, lack of progress, stalls and disk limits still stop a run.

### JSON examples

```json
// AgentUsage stays unchanged; plan freshness comes from Outlook.seen_at
// Example assumes now = 1798066800 (5 days before the Week reset at 1798498800):
// Week used=0.60 => left=0.40, to_come=5/7 (0.714), saving until = resets_at - left * 7 days = 1798256880 (now + 2.2 days)

// GET /api/workers?path=/work/harbor-api&days=7
{"agents": [{"id": "claude", "name": "Claude Code", "state": "ready", "usage": [{"name": "5 hours", "used": 0.92, "resets_at": 1798081200}, {"name": "Week", "used": 0.60, "resets_at": 1798498800}],
  "outlook": {"left": 0.40, "resets_at": 1798498800, "to_come": 0.714, "used_up_until": null, "runs_out_at": 1798354800, "seen_at": 1798066740},
  "record": {"sessions": 14, "landed": 12, "median_minutes": 14, "median_rounds": 2, "undone": 1},
  "cost": {"tokens_in": 1200000, "tokens_cached": 1008000, "tokens_out": 84000, "estimated_usd": 14.2, "is_estimate": true, "by_day": [{"day": "2026-12-25", "tokens_in": 180000, "estimated_usd": 2.1}]}}],
 "advice": {"worker": "local", "others": ["codex", "claude"], "because": "saving", "plan": "claude", "until": 1798256880, "line": "Small fixes suggest Qwen3 14B while Claude Code catches up"},
 "settings": {"hand_over_auto": false, "suggest_local_when_low": true, "fallback_order": ["codex", "antigravity", "local"],
  "guards": {"same_error_limit": 4, "emptied_min_lines": 200, "emptied_min_bytes": 8192, "min_free_disk_gb": 2.0}}

// Optional fields on Work (older apps decode kindly via c.kindly)
{"guard": {"kind": "same_error", "count": 4, "at": "2026-12-25T02:14:00Z", "file": null, "saved": true, "line": "Stopped at 2:14 AM, same error 4 times, files are saved"},
 "handover": {"from_agent": "claude", "to_agent": "codex", "step": "step 4 of 6", "kept_attempts": 3, "clean": false, "auto": false, "at": "2026-12-25T23:12:00Z"},
 "race": {"id": "race-9f1c", "recommended": true, "kept": false},
 "group": {"id": "grp-4a2b", "title": "Search rewrite", "part": 2, "of": 4, "waits_for": "Parse input"}}

// Agreed state and failed_tries come from s3-2a: GET /api/sessions/{id}/agreed

// POST /api/races request & GET /api/races/{race_id} response
{"project": "/work/harbor-api", "prompt": "Add retry backoff", "agents": [{"agent_id": "codex", "model_id": "default"}, {"agent_id": "claude", "model_id": "default"}], "agent_mode": "agent"}
{"id": "race-9f1c", "project": "/work/harbor-api", "base_commit": "a1b2c3d4", "kept_session_id": null, "recommended_session_id": "s-codex", "why_recommended": "Passed all 34 checks with fewer changed lines",
 "entries": [{"session_id": "s-codex", "agent_id": "codex", "model_id": "default", "checks_passed": 34, "checks_failed": 0, "added": 48, "removed": 12, "files": 3, "seconds": 250, "estimated_usd": 0.42, "limit_share": 0.03, "copy_removed": false}]}

// GET /api/groups & /ws/events payloads
{"groups": [{"id": "grp-4a2b", "project": "/work/harbor-api", "title": "Search rewrite", "target": "main", "integration_branch": "hyg/group-4a2b", "state": "working", "line": "3 working, 1 waiting for Parse input", "parts": [{"id": "p1", "session_id": "s1", "title": "Parse input", "prompt": "...", "agent_id": "codex", "model_id": "default", "touches": ["parser.py"], "after": [], "stage": "working"}]}]}
{"type": "group_updated", "group": {"id": "grp-4a2b", "state": "working", "line": "3 working, 1 waiting for Parse input"}}
{"type": "race_updated", "race": {"id": "race-9f1c", "kept_session_id": "s-codex", "recommended_session_id": "s-codex"}}
```

**`hyg` commands:** Add `hyg workers` (`--project`, `--days`, `--json`, `--hand-over on|off`), `hyg race -a codex -a claude "prompt"`, `hyg race keep` / `remove-loser`, `hyg split [SESSION]` (`--start` after confirm), `hyg land --group`, `hyg go --clean`, nest groups in `hyg ls`, and map new `Work.Action` values in `follow.py:_COMMANDS`.

## 6. Words (drafts)

Voice follows [voice.md](../voice.md): US English, curly apostrophes, sentence case, no periods on lines, headings, facts, or buttons, periods on notes and errors, no em dashes, no exclamation marks, no banned jargon (`worktree`, `quota`, `rate limit`, `token`, `context`, `worker`, `LLM`, `swap`, `land`, `rebase`, `conflict`).

| Place | Draft text | Limit / rule |
| --- | --- | --- |
| `MacOverview` / `MacScreen` heading | `Agents and limits` | Heading, 24 chars |
| `MacOverview` / `MacScreen` pacing | `Running ahead of pace` / `Room for long work` / `Usage pace is tight` | Line, 60 chars |
| `MacOverview` / `MacScreen` routine note | `Small fixes suggest Qwen3 14B until 4:00 PM` | Line, 60 chars |
| `MacOverview` / `MacScreen` record | `In harbor-api, 12 of 14 reached main, 14 min median, 2 rounds` | Fact, 62 chars (wrap ok) |
| `MacOverview` / `MacScreen` empty / deleted | `No finished sessions yet` / `Deleted session` | Line, 40 chars |
| `MacOverview` / `MacScreen` cost heading | `Usage, last 7 days` | Heading, 24 chars |
| `MacOverview` / `MacScreen` cost row | `1.2M read, 84% cached, about $14.20 if billed by API` | Line, 60 chars |
| `MacOverview` / `MacScreen` local / missing | `420K read, $0` / `Does not report cost` | Line, 30 chars |
| `MacOverview` switches | `Auto hand-over when limit is reached` / `Suggest a model on this Mac when a limit is low` | Switch label |
| `MacScreen` read-only switch note | `Change defaults on your Mac.` | Note |
| `MacOverview` guards summary | `A model going in circles is told after 4 times. Work ends under 2 GB free` | Line |
| `NextStep` guard (`same_error`) | `Stopped at 2:14 AM, same error 4 times, files are saved` | Line, 60 chars |
| `NextStep` guard (`no_progress`) | `Stopped at 2:14 AM, same step 16 times` | Line, 60 chars |
| `NextStep` guard (`stall`, only in older records) | `Stopped at 2:14 AM, no output for 3 min` | Line, 60 chars |
| Step line when a large file is emptied | `router.ts is now empty. Undo changes brings it back.` | Sentence |
| `NextStep` guard (`disk_low`) | `Stopped at 2:14 AM, only 1.8 GB disk space left` | Line, 60 chars |
| `NextStep` no-snapshot error | `No undo snapshot for this folder. Check changed files before continuing.` | Error |
| `NextStep` hand-over button / clean | `Use Codex` / `Clean hand-over` | Button, 2 words |
| `NextStep` handing over | `Handing over to Codex at step 4 of 6` | Line, 60 chars |
| Transcript hand-over line | `Handed over to Codex at step 4 of 6, kept goal and 3 failed attempts` | Line, 70 chars |
| Transcript clean hand-over | `Started clean with Codex, kept agreed goal` | Line, 60 chars |
| Agreed bar / actions | `Agreed: Fix retry backoff, pytest must pass` / `Edit`, `Save`, `Cancel` | Line / Button |
| Race actions / status | `Start race`, `Keep Codex`, `Remove other copy` / `Copy removed` | Button / Fact |
| Race non-Git error | `Races require a Git project so each agent works in its own copy.` | Error |
| Race recommended note | `Passed all 34 checks with fewer changed lines.` | Note |
| Split plan actions / line | `Split plan`, `Start 4 parts`, `Merge into main` / `3 working, 1 waiting for Parse input` | Button / Line |
| Split non-Git error | `Split plans require a Git project.` | Error |
| Hand-over failure error | `Couldn’t hand over to Codex. Files are unchanged. Try again or pick another agent.` | Error |
| `hyg` help block | `hyg workers`, `hyg race`, `hyg split` | <= 80 cols per line |

## 7. Pieces to build

Each piece fits in one sitting (600 lines at most with tests). Short plan name: `l5`.

| # | Title | After | Files | Done when | Tests |
| --- | --- | --- | --- | --- | --- |
| 1 | Wire `pacing` package and workers API | t5-3b | `server/hypergravity_server/pacing/__init__.py`, `server/hypergravity_server/agents/checks.py`, `server/hypergravity_server/agents/claude_code.py`, `server/hypergravity_server/agents/codex.py`, `server/hypergravity_server/agents/catalog.py`, `server/hypergravity_server/workers_api.py` (new), `server/hypergravity_server/config.py`, `server/hypergravity_server/main.py`, `server/tests/test_pacing.py`, `server/tests/test_workers_api.py` (new) | Uses existing `server/hypergravity_server/pacing/` (`Pacer` JSON persistence with unchanged schema and plan-level `seen_at`, no `pacing.py` or `agent_usage` table); paces `"5 hours"` windows too; `Pacer.forget(plan)` pops one plan and calls `self._save()` instead of `unlink()` when other plans remain; exposes `GET /api/workers` (per-agent `outlook`, task-level `advice`) and `PATCH /api/workers/settings` (`require_this_mac`, validated bounds) | `server/tests/test_pacing.py`, `server/tests/test_workers_api.py` |
| 2 | Guard engine, state, and local pre-write block | t5-3a | `server/hypergravity_server/guards.py` (new), `server/hypergravity_server/work.py`, `server/hypergravity_server/work_details.py`, `server/hypergravity_server/tools.py`, `server/hypergravity_server/words.py`, `server/hypergravity_server/models.py`, `server/tests/test_guards.py` (new) | `guards.py` tracks `same_error`, `no_progress`, `stall`, `file_emptied`, and `disk_low`; `WorkGuard`, `Work.guard`, and `"guard"` in `work.py:_ORDER` exist; `tools.py` blocks local emptying writes before truncation | `server/tests/test_guards.py` |
| 3 | Outcome record and cost ledger | l5-1, l5-2, s4-7 | `server/hypergravity_server/outcomes.py` (new), `server/hypergravity_server/agents/turn.py`, `server/hypergravity_server/agents/claude_code.py`, `server/hypergravity_server/agents/codex.py`, `server/hypergravity_server/agents/acp.py`, `server/hypergravity_server/git_api.py`, `server/hypergravity_server/agent.py`, `server/hypergravity_server/work_keeper.py`, `server/tests/test_outcomes.py` (new) | `Ending` carries usage counts; `claude_code.py`, `codex.py`, and `acp.py` pass them to `outcomes.py`; `git_api.py:go_back` records reverts; `session_outcomes` writes via `Database._run_write()`, scrubs via project `Values`, and has no cascading FK on `sessions` | `server/tests/test_outcomes.py` |
| 4 | Wire guards into execution loops | l5-3 | `server/hypergravity_server/agent.py`, `server/hypergravity_server/agents/run.py`, `server/hypergravity_server/agents/turn.py`, `server/hypergravity_server/work_keeper.py`, `server/hypergravity_server/agents/claude_code.py`, `server/hypergravity_server/agents/codex.py`, `server/hypergravity_server/agents/acp.py`, `server/tests/test_guards_wiring.py` (new) | Feeds turns, errors, stalls, and disk checks into `guards.py`; checks pre-write size on intercepted approvals in `claude_code.py`, `codex.py`, and `acp.py`; saves `WorkRecord.guard` and stops the run; `Auto` and shell redirections detect post-step and offer `restore` when a snapshot exists | `server/tests/test_guards_wiring.py` |
| 5a | Hand-over prompt, clean reset, and scrubbing | l5-4 | `server/hypergravity_server/agents/run.py`, `server/hypergravity_server/agents/turn.py`, `server/hypergravity_server/conversation.py`, `server/hypergravity_server/db.py`, `server/hypergravity_server/files/net.py`, `server/hypergravity_server/models.py`, `server/tests/test_handover.py` (new) | `clean: true` clears or bypasses `ref` (including `SessionGone`) and cuts `conversation.write_out()`; `nets.begin()` finishes before storing; `Database._said()` and `Nets.events()` scrub `asked.do == "hand_over"` user messages; `agents/turn.py` appends failed tool calls to `failed_tries` via `work_agreed.py` (from `s3-2a`) | `server/tests/test_handover.py` |
| 5b | Auto hand-over orchestration and routes | l5-5a | `server/hypergravity_server/work_steps.py`, `server/hypergravity_server/work_keeper.py`, `server/hypergravity_server/work_api.py`, `server/hypergravity_server/workers_api.py`, `server/tests/test_handover_routes.py` (new) | `WorkKeeper._helpers()` includes ready local models (checking `fit` and `uses_tools`), respects `fallback_order` and `Pacer.advise`, and tracks `attempted_agents` (max 2 auto switches); `go_on` with `why: "guard"` resets the tripped counter; wires `outcomes.py` into `GET /api/workers` and `/api/workers/runs` | `server/tests/test_handover_routes.py` |
| 6 | Races and global event socket | l5-5b | `server/hypergravity_server/races.py` (new), `server/hypergravity_server/git_work.py`, `server/hypergravity_server/work_api.py`, `server/hypergravity_server/main.py`, `server/hypergravity_server/models.py`, `server/tests/test_races.py` (new) | `git_work.make_copy()` accepts optional `base_commit` and `branch_name`; `races.py` writes via `Database._run_write()` with project `files_with_keys` scrubbing; `POST /api/races/{id}/remove-loser` removes or Trashes copy before archiving session and preserves metrics; `/ws/events` emits `race_updated` and `group_updated` | `server/tests/test_races.py` |
| 7 | Large work split into a group | l5-6 | `server/hypergravity_server/groups.py` (new), `server/hypergravity_server/work_landing.py`, `server/hypergravity_server/work_api.py`, `server/hypergravity_server/models.py`, `server/tests/test_groups.py` (new) | `groups.py` writes via `Database._run_write()` with project `files_with_keys` scrubbing and calls `make_copy(branch_name=...)`; `WorkLander.land_branch(project, branch, target)` merges `hyg/group-<short>` via `git_merge.put_into()`; part-copy `clean_up()` and `"In main"` status stay blocked until `group.state == "landed"` | `server/tests/test_groups.py` |
| 8 | Shared Swift models, pacing display, and client | w5-3 | `shared/Models/Agents.swift`, `shared/Models/Work.swift`, `shared/Models/Asked.swift`, `shared/Models/Workers.swift` (new), `shared/Models/SessionGroups.swift`, `shared/Models/WorkRow.swift`, `shared/Models/WorkSteps.swift`, `shared/Networking/APIClient.swift`, `shared/Networking/SessionSocket.swift`, `shared/Design/Copy.swift`, `tests/Tests/SharedTests/LimitsTests.swift` (new) | `Work` kindly decodes `guard`, `handover`, `race`, `group`, `Reason.guard`, and new `Work.Action` values; `Asked.swift` adds `hand_over` and `clean`; `Workers.swift` holds `WorkerOutlook`, `WorkerAdvice` (matching `Pacer.Outlook` and `Advice`), `RaceComparison`, and `GroupSummary`; `APIClient` probes `GET /api/workers` 200 before sending `agent` or `clean`; `/ws/events` falls back to polling | `tests/Tests/SharedTests/LimitsTests.swift` |
| 9 | Mac UI | l5-8, t5-4a | `mac/Hypergravity/Views/MacView.swift`, `mac/Hypergravity/Views/Sidebar.swift`, `mac/Hypergravity/Views/WorkerChoice.swift`, `mac/Hypergravity/Views/ConversationView.swift`, `mac/Hypergravity/Views/SidePanel.swift`, `mac/Hypergravity/Views/WorkersViews.swift` (new), `mac/Hypergravity/Model/AppModel.swift`, `mac/Hypergravity/Model/WindowModel.swift`, `mac/Hypergravity/Model/AppCommand.swift`, `mac/Tests/ModelTests.swift` | `MacOverview` shows pacing, record, cost, switches (`Auto hand-over` off by default), guard summary plus `Settings` sheet, and zero filled buttons; `WorkerChoice` adds `Clean hand-over` and `Start race`; `ConversationView` adds hand-over line (Agreed bar comes from `s3-7b`); `SidePanel` adds conditional `.race` and `Split plan`; `Sidebar` folds groups; `AppCommand` adds `⌘⌥6` | `mac/Tests/ModelTests.swift` |
| 10 | iPhone UI | l5-8, t5-4b | `ios/Hypergravity/Views/MacScreen.swift`, `ios/Hypergravity/Views/HomeScreen.swift`, `ios/Hypergravity/Views/ChatScreen.swift`, `ios/Hypergravity/Views/WorkScreen.swift`, `ios/Hypergravity/Views/WorkersScreens.swift` (new), `ios/Hypergravity/App/Navigator.swift`, `ios/Hypergravity/App/HypergravityApp.swift` | `MacScreen` shows agents, pacing, record, cost, and read-only switch (`off` by default); `HomeScreen` folds group rows; `ChatScreen` shows guard or limit row and hand-over line (Agreed bar comes from `s3-8`); `WorkScreen` and sheets host Race and Split plan views over relay | `tests/Tests/SharedTests/LimitsTests.swift` |
| 11 | Terminal (`hyg`) | l5-7, w5-8b | `server/hypergravity_server/hyg/__main__.py`, `server/hypergravity_server/hyg/workers.py` (new), `server/hypergravity_server/hyg/commands.py`, `server/hypergravity_server/hyg/follow.py`, `server/hypergravity_server/hyg/words.py`, `server/tests/test_hyg_workers.py` (new) | `hyg workers`, `hyg race` (`keep`, `remove-loser`), `hyg split` (`--start`), `hyg land --group`, and `hyg go --clean` work; `hyg ls` nests groups; `follow.py:_COMMANDS` maps all new `Work.Action` values | `server/tests/test_hyg_workers.py` |

## 8. Left out on purpose, and open questions

**Left out on purpose:**
- **Charts and sparklines** for usage or pacing: `README.md` specifies insight as a sentence, not a chart.
- **Nested sub-agent helper timelines**: existing single-row `helper` tool calls stay (`claude_code.py:358`, `codex.py:361`), while nested child streams are deferred because `claude_code.py:200-202` and `codex.py:232-233` drop child messages and `ToolCallItem` (`models.py:125-133`) has no parent link.
- **Per-file partial undo after `file_emptied`**: `restore` reverts the whole last message (and has no snapshot for non-Git folders over 20,000 files or 500 MB per `git_work.py:43`).
- **Extra agent drivers, multi-account sign-in, custom endpoints, external MCP server, skills library, `hyg doctor`, database vacuum**: owned by sibling Step 5 contracts.
- **Automatic routine switching without opt-in**: suggests by default so nothing starts without the person.
- **3-way or 4-way races in UI, auto-deletion of losing copies, auto-clash resolution on split parts, exact dollar billing**: UI shows 2 copies side by side, losing copies need explicit `remove-loser`, unexpected clashes ask via `Resolve clash`, costs are API-equivalent estimates.

**Open questions:**
- **Auto hand-over default vs Step 5 goal**: `README.md` Step 5 says work “goes on by itself within a minute after its worker is used up”, while the brief says “nothing is started, removed or sent without the person.” This contract defaults `hand_over_auto` to off; confirm whether onboarding should ask once.
- **Agreement ownership with Step 3 (resolved)**: `s3-2a` owns `work_agreed.py`, `/api/sessions/{id}/agreed`, `boundaries`, `revision`, and `failed_tries[]`; `l5` reuses them and adds no `agreement.py` or `session_agreements` table.
- **Pacing ownership (resolved)**: `l5-1` uses existing `server/hypergravity_server/pacing/` (`Pacer`, `Piece`, `Outlook`, `Advice`) and adds no `pacing.py` or `agent_usage` table.
- **Limits without a turn**: Claude Code (`get_usage` with `skip_behaviors`), Codex (`account/rateLimits/read`) and Antigravity (`agy usage --json`) are asked for their limits when somebody looks (`GET /api/agents?in_view=true`), after each turn and after each check, at most once a minute. `reads_usage` says that newer numbers are on their way, and `usage_at` from when the shown ones are. A limit that counts for one model only never stops the others. What is left is rounded down, as the agents do it.
- **Local model energy cost**: local runs report `$0`, not electricity cost.
- **API-equivalent rate table**: pricing estimates use a static table in `outcomes.py`; unknown model IDs report `estimated_usd: null`.
