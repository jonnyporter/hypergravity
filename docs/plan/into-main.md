# Step 4: Into main

Contract for step 4 of [the plan](README.md): "I say yes once, and ten finished things arrive one after another." Covers batch merging, automatic clash return, Trash cleanup after a day, pull requests and issues across GitHub, GitLab, and Forgejo, stacks, Git hook checks, commit text drafting, and line origin.

## 1. What it is for

Step 4 lets a person approve a batch of finished sessions once and watch them merge into `main` one after another while `main` keeps moving. When a clash happens during the queue, the session’s agent receives both sides and both goals, fixes the lines, re-runs checks, and re-enters the queue; verified copies move to the Trash automatically after a day. From the same session panel, a person reviews pull requests, replies to comments, starts work from issues, and checks why any line exists back to its message, agent, and check result.

What a person can do that they can’t today:
- Click `Merge all 3` once to queue ready sessions in order (including stacks) after reviewing the exact list and target branch.
- Let a clash go back to the session’s agent with the goals of both sides, capped at two rounds, while non-clashing sessions keep merging.
- Leave verified session copies alone and find them in the Trash 24 hours after arrival, never before every added line is confirmed in `main`.
- Draft commit messages, branch names, and pull request texts in the project’s style (always editable), strip agent names on commit, and approve Git hooks by file hash before they run.
- Follow pull requests on GitHub (`gh`), GitLab (`glab`), and Forgejo or Gitea (`tea`), wake the agent for failed checks or requested changes (local edits only until the person approves pushing or posting), manage stacks and host auto-merge, and start sessions from issues.
- Ask “Why is this line here?” on any line in a file or change to see the message, agent, check snapshot, and commit that added it.

## 2. What one sees

No new top-level place is added. Batch merging lives on the Project page from step 2, pull requests add one tab (`PR 214`) in `SidePanel` / `WorkScreen` when a session has one (or via `CommitScreen`), and line origin opens a popover on Mac or `BottomSheet` on iPhone. Look stays near black (`HG.background`), `Newsreader` only for the app name, `Geist` and `Geist Mono` for everything else, one accent fill (`HG.accent`) for the single filled button per screen, thin `Rule` dividers, no cards, no decorative icons, no badges, no emoji.

### Mac (1,100 pt wide: 270 pt sidebar, 830 pt content split into Project/Work and optional 390 pt panel)

```text
+---------------------------+---------------------------------------------------+-------------------------------+
| Hypergravity          (+) | < harbor-api                                      | PR 214  Changes  Checks  main |
| [hole] This Mac           | 3 ready to merge into main. 1 clash resolving     |-------------------------------|
|   No model loaded         | 12 reached main this week                         | Add rate limit headers        |
|   18.4 of 36 GB free      |                                    [Merge all 3]  | Open on GitHub, waits checks  |
|                           |---------------------------------------------------| Into main, auto-merge off     |
| Needs you                 | Merge queue                              Cancel   |                               |
| * Rate limits       2m    | o Rate limits              verifying in main      | Checks                        |
|   Clash in router.ts      | o Cache headers            waiting for Rate limits| [x] Checks failed, 1 of 34    |
|                           |   Stacked on Rate limits                          | [ ] Lint passed               |
| Ready                     | o Retry logic              resolving clash 1 of 2 |                               |
| o Cache headers     5m    |   Both goals sent to Codex                        | Comments (1 unresolved)       |
|   34 checks passed        |---------------------------------------------------| sam, 12m ago: router.ts:42    |
| o Retry logic       9m    | Ready outside queue                               | Handle missing client IP      |
|   12 checks passed        | o CSV export      34 checks passed, no clash      | [Reply draft................] |
|                           |   PR 218 ready, GitHub                            | Post reply                    |
| Working                   |---------------------------------------------------|                               |
| ~ Export docs       1m    | In main, copies move to Trash after 1 day         | Wake agent on failures   [on] |
|   Running pytest          | v Date parser     in main, Trash in 18 h Remove   | Local edits only until push   |
|                           |---------------------------------------------------|                               |
| Done                      | Pull requests     Mine  Needs review  All open    | Merge pull request  Mark ready|
| v Date parser       6h    |   PR 214 Add rate limit headers, checks failed    | Enable auto-merge   Close     |
|   All 55 lines in main    |   PR 218 CSV export, ready to merge               |                               |
|                           |---------------------------------------------------|-------------------------------|
|                           | Issues            Search issues...                | Why is this line here?        |
|                           |   #88 Handle dates before 1970    Start session   | router.ts:42                  |
|                           |---------------------------------------------------| Asked Dec 3, Codex wrote it,  |
| Search        Pair phone  | Settings  Auto-trash: 1 day   Agent names: strip  | 34 checks passed. Open msg    |
+---------------------------+---------------------------------------------------+-------------------------------+
```

### iPhone (393 pt wide)

```text
+---------------------------------------+
| < harbor-api                          |
| 3 ready to merge into main            |
| 12 reached main this week             |
|                                       |
| (        Merge all 3        )         |
|---------------------------------------|
| Merge queue                   Cancel  |
| o Rate limits                         |
|   Verifying lines in main             |
| o Cache headers                         |
|   Stacked on Rate limits                |
|   Waiting for Rate limits             |
| o Retry logic                         |
|   Resolving clash, round 1 of 2       |
|---------------------------------------|
| Pull requests   Mine  Review  All     |
| PR 214 Add rate limit headers     >   |
|   1 check failed, 1 unresolved note   |
| PR 218 CSV export                 >   |
|   Ready to merge                      |
|---------------------------------------|
| Issues                                |
| #88 Handle dates before 1970      >   |
|   Start session                       |
|---------------------------------------|
| To clean up                           |
| Date parser, Trash in 18 h  Remove    |
|---------------------------------------+
```

### Parts from top to bottom

| Part | Shows | Source (route and field) | `shared/Design` / `Transcript` part |
| --- | --- | --- | --- |
| Project header | Branch headline, weekly count, single filled button `Merge all N` | `GET /api/project`: `headline`, `detail`, `merge_queue.eligible[]` (`session_id`, `title`, `why`, `tip`, `tree`, `parent_branch`, `behind`) | `WorkHead`, `mainButton(isFilled: true)` (`.macPill` / `.pill`) |
| Merge queue section | Ordered rows with `StatusMark`, live step, stack parent note, clash round, quiet `Cancel` | `GET /api/project`: `merge_queue.items[]` (`session_id`, `place`, `step`, `line`, `parent_branch`, `resolve_round`) | `SectionLabel` / `MacLabel`, `WorkLine`, `Rule`, `plainButton` |
| Ready / Done rows | Eligible sessions and landed copies with `Trash in Xh` countdown and quiet `Remove copy` | `GET /api/project`: `pieces[]` (`auto_trash_at`, `session`, `stage`, `lies_around`) | `WorkLine`, `StatusMark`, `plainButton` |
| Pull requests section | Filter links (`Mine`, `Needs review`, `All open`), rows with number, title, check and review summary | `GET /api/project/requests`: `requests[]` (`number`, `title`, `state`, `failed`, `waits_for`, `unresolved_comments`, `base`) | `SectionLabel`, `SegmentRow`, `LinkRowLabel`, `Rule` |
| Issues section | Search field and open issues with quiet `Start session` | `GET /api/project/issues`: `issues[]` (`number`, `title`, `labels`, `state`) | `SectionLabel`, `RowText`, `plainButton` |
| Project merge rules | Auto-trash interval, strip agent names, fetch before merge, host account (Mac only to edit) | `GET /api/project`: `auto_trash_hours`, `strip_agent_names`, `fetch_before_merge`, `host` | `SwitchRow` / `SwitchStyle`, `MacChoiceRow` / `ChoiceRow` |
| PR tab (`SidePanel` / `WorkScreen`) | PR title, host state, base branch, host checks, review threads, reply draft box, `Wake agent` switch, actions | `GET /api/sessions/{id}/request`: `request`, `checks[]`, `threads[]`, `reviewers[]`, `auto_merge`, `watch_auto_fix` | `WorkPage`, `WorkHead`, `WorkLine`, `Rule`, `SwitchStyle`, `WorkButtons` |
| Hook approval row | Exact hook name, one-line summary of what it runs, `Allow`, `Deny`, `Trust hook` | `Work.asks` (`kind: "approval"`), `ApprovalRequest` (`hook_name`, `hook_summary`, `hook_sha256`) | `WorkRowView`, `ApprovalBox` |
| Line origin popover / sheet | File, line, sentence linking message, agent, checks, commit hash, `Open message` | `GET /api/project/why-line?path=&file=&line=&session_id=&rev=` (`file`, `line`, `note`, `message_id`, `session_id`, `commit`, `checks`) | Mac popover with `MacRowText` and `Rule`; iPhone `BottomSheet` with `RowText` |

## 3. Every state

- **Nothing there yet**: Project shows `Everything is in main` with no `Merge all` button; PR and Issues rows say `No open pull requests` and `No open issues`; line origin says `Not committed yet` with no button.
- **Still looking**: `Scanning project` / `Checking pull requests` with `TurningArc` (`is_looking: true`); `Merge all` disabled until ready; line origin shows `Checking history` with `Cancel`.
- **Helper not reachable**: Mac shows `Reconnecting to Hypergravity. Your conversation is safe.` and disables mutations; iPhone shows `OfflineHome` with `Try again` and `Connection`; cached rows stay dimmed as last known.
- **One**: Single ready session offers `Merge into main` (not `Merge all 1`) so wording stays natural; PR tab shows one PR with `Open on GitHub` and applicable host actions.
- **Many (200)**: Project caps landed pieces at 100 (`more_landed`), queue renders all active items inside `LazyVStack`, `Merge all` confirmation shows first 8 titles plus `and 192 more`, PR and issue lists paginate at 30 with `Show more`.
- **An error**: `WorkProblem` / `ProblemText` inline in `HG.bad` naming what failed, confirming `main` stayed untouched, and offering `Try again` (or `Open on GitHub` when a host CLI error occurs); 409 state mismatch replaces `work` and shows `Copy.Row.changedMeanwhile`.
- **A very long name**: Session titles truncate at 60 chars at a word boundary in `work.line`, branch names use `.truncationMode(.middle)`, file paths use `.truncationMode(.head)` with full path in `.help` and VoiceOver label.
- **Large text**: `ButtonPair` and `WorkButtons` stack vertically under `typeSize.isAccessibilitySize`, `WorkRowView` removes line limits, `FactLine` wraps via `Flow`, iPhone `ScreenPage` moves bottom actions into the scroll view.
- **Phone on another network**: Works identically over Tailscale or relay (`MacChannel`) with no local-only assumption; Mac-only controls (host account, auto-trash interval, strip agent names, publish repo) display current value read-only with `Change on your Mac`.

## 4. What each tap, click and key does

Every mutation binds exact session IDs, target branch, `tip`/`tree` (or PR `head_sha`, comment `id`, hook `sha256`), and `why`. Stale state returns HTTP 409 with updated `work` and changes nothing.

| Action | Trigger | While under way | On failure |
| --- | --- | --- | --- |
| Start `Merge all N` | Click `Merge all N` -> confirm sheet listing sessions, target branch, and auto-resolve toggle -> `Merge 3` (2 taps total) | Sheet closes, queue rows show `Waiting for …` / live step; button disables | 409 rejects whole request with refreshed `eligible[]` on any stale `(tip, tree, target)` or ineligible item; `lost` halts remaining batch and focuses lost session |
| Cancel queue item / batch | Click `Cancel` on queue row or batch header (`DELETE /api/project/merge-all` or `DELETE /api/sessions/{id}/land`) | Cancels waiting items and stops active `compare`/`take_in`/`check`; `merge` and `prove` finish safely | Shows `WorkProblem`; already-merged item stays `in_main` |
| Auto-resolve clash | Triggered inside batch when `auto_resolve` is on (max 2 rounds); manual click `Resolve clash` works anytime | `_land()` detaches `_Entry`, releases `_turns[project]`, persists `merge_batches` + `resolving_clash` outside `live.landing`, calls `WorkClashes.fix(session, goals=...)`; re-enqueues at tail only after `conclude()` and checks pass | Binary/delete clash or round 3 stops at `needs_you` (`clash`) without losing files |
| Approve Git hook | `Allow` / `Deny` / `Trust hook` in `WorkRowView`, `ApprovalBox`, or iPhone lock screen | Keeps `asks.kind = "approval"` with `hook_sha256` on `StepRequest` and `approve_hook` decision; `Trust hook` saves SHA-256 in `Project.approved_hooks` (separate from `always_allowed`) | Resolves `core.hooksPath` (fallback `--git-path hooks`) for commit, merge, and `pre-push`; passes `-c core.hooksPath=/dev/null` before approval or after denial |
| Auto-Trash copy | Background sweeper started by `work_keeper.py` after `auto_trash_hours` (default 24 h); manual `Remove copy` | Runs `WorkLander.clean_up(session, always_trash=True)` under session lock (`to_trash`, `losses.from_copy`, `forget_snapshots`, `has_no_copy(in_trash=True)`) | Skips silently if open files, missing lines, running process, or nested repo exist |
| Push / open PR | Edit drafted title and body -> click `Commit`, `Push`, or `Open pull request` (explicit per action) | Button shows `Opening`, runs secret scans on commits and PR text, calls host CLI (`gh`/`glab`/`tea`), saves `WorkRequest` | Secret match or auth error stops before push and keeps draft text |
| PR actions | `Merge pull request`, `Squash and merge`, `Enable auto-merge`, `Mark ready`, `Close`, `Reopen`, `Post reply` | Sends single explicit call bound to `head_sha` (or `comment_id`); disables button until reply | 409 on moved `head_sha` refreshes PR; draft text is never cleared on failure |
| Wake agent on PR | Toggle `Wake agent on failures` (default off per PR) | On new failed check, requested change, or clash, sets `tainted_by_outside: true` and wakes agent (max 3 rounds); never pushes or posts replies | Stops at round 3 or error; surfaces `needs_you` with `Push update` or `Open on GitHub` |
| Start from issue | Click `Start session` on issue row (or attach `#88` via `@` in message box) | Creates session in its own copy, sets `tainted_by_outside: true`, links `record.issue`, drafts prompt | Leaves user to edit/send prompt; never starts agent without sending |
| Why is this line here? | Mac: Option-click or context menu `Why is this line here?` (`⌥⌘Y` when line focused); iPhone: tap line number / long-press | Passes `session_id` (and optional `rev`) so blame inspects the copy when open; popover/sheet shows `Checking history` | Falls back to commit info outside Hypergravity, or `Not committed yet` |

Check against the plan’s tap table: see what needs me (0), know whether it works (0), allow/deny hook (1, lock screen supported), bring one or all ready sessions into main (2), open why-line popover (1), jump to original message (2).

Safety rules:
- Nothing is pushed, opened, commented on, merged at a host, closed, or published without an explicit action for that exact item and payload. Approval for one push or PR grants no permission for another.
- `tainted_by_outside` lives on both `WorkRecord` and `Work`, stays sticky across `_note_folder` resets (`work_keeper.py:358-361`), and is set on issue starts, `POST /api/requests/open`, and whenever `work_requests.py` feeds host check logs or comments to an agent. It forces approval in `agent.py:requires_approval` for `run_command` and sending actions even in `auto` mode or `always_allowed`; external CLIs enforcing their own tool prompts are restricted via their mode/settings and labeled in their row (`docs/plan/README.md:166`).
- Run clash goals, PR drafts, commit messages, and `why-line` excerpts through `files.hiding.without_secrets` plus `Nets.out_of` (calling `nets.begin()` first if the folder exists, since `Nets._of` is in-memory and `db.py:911` skips `role == "user"`). Call `refuse_keys_in` inside `git_work.push` as well as `open_pull_request`, and scan PR title and body text for secret-shaped values before invoking any host CLI. Do not rely on `db.without_values` or `refuse_secrets` alone.

## 5. Data

### Existing routes and types reused
- `GET /api/sessions`, `GET /api/sessions/{id}`, `POST /api/sessions/{id}/do`, `POST /api/sessions/{id}/seen`, `POST/DELETE /api/sessions/{id}/land`, `POST /api/sessions/{id}/clean-up`, `GET /api/sessions/{id}/clash`, `POST /api/sessions/{id}/fix`, `GET /api/sessions/{id}/git`, `POST /api/sessions/{id}/git/commit`, `/push`, `/pull-request`.
- `GET /api/projects`, `GET /api/project`, `PATCH /api/project`, `GET /api/project/piece`, `GET /api/running`, `POST /api/running/stop`.
- Swift types: `Work`, `Work.Landing`, `Work.Request`, `Work.Main`, `Work.Action`, `MainWork`, `MainWords`, `WorkSteps`, `WorkRow`, `WorkFact`, `ClashWork`, `GitWork`, `APIClient`, `APIError.refused`.
- Engine commands (`engine/Sources/EngineKit/Engine.swift`): `facts`, `clashes`, `clash`, `project`, `piece`, `running`, `stop`, `watch`.

### New engine command (`engine/Sources/EngineKit/`)
- `do: "why_line"` with `path` (copy folder when inspecting a session’s copy, else project root), `file` (relative to repo root), `line` (1-indexed `Int`), optional `rev` (commit or branch), and optional `target`.
- Answer: `{"commit": "a1b2c3... (40 hex)", "title": "Add rate limit headers", "author": "Sam", "at": "2026-12-03T18:10:00Z", "line_text": "limit = 10", "merge_commit": "d4e5f6... (40 hex)", "merge_title": "Merge branch 'hyg/rate-limits'", "branch": "hyg/rate-limits", "prev_commit": "998877... (40 hex)"}`. Uses `git blame --porcelain -L <line>,<line> -C -M` (with rename tracking directly; `LandedPath` is not used here). Returns `why: "not_comparable"` when uncommitted or binary.

### New helper tables and `WorkRecord` / `Project` / `Work` fields
- SQLite `landed_commits`: `commit_sha TEXT PRIMARY KEY` (full 40-char SHA), `session_id TEXT`, `message_id TEXT`, `agent_id TEXT`, `model_id TEXT`, `check_summary_json TEXT`, `landed_at TEXT`. Written at commit time by `WorkSteps._commit`, `WorkLander._land`, and `git_api.py` via `WorkKeeper` using `record.last_user_message_id` (`git_work.commit`/`_commit_only` also return full SHA via a helper). `git_merge.put_into()` returns the merge commit SHA, and merge records every commit in `target_tip..checked.tip` with its session and check snapshot.
- SQLite `merge_batches`: `batch_id TEXT PRIMARY KEY`, `project TEXT`, `target TEXT`, `auto_resolve INTEGER`, `state TEXT`, `queue_json TEXT`, `updated_at TEXT` (survives restarts during auto-clash resolution).
- SQLite `approvals` migration: add nullable `hook_name`, `hook_summary`, `hook_sha256` columns.
- `WorkRecord` additions: `last_user_message_id: str | None`, `batch_id: str | None`, `resolve_round: int = 0`, `resolving_clash: bool = False`, `trashed_at: str | None`, `tainted_by_outside: bool = False`, `issue: dict | None`.
- `Work` / `ApprovalRequest` / `StepRequest` (`models.py`, `work_steps.py`): add `Work.tainted_by_outside: bool = False`, extend `Work.Landing.Step` with `wait`, keep `WorkAsks.kind = "approval"`, add optional `hook_name`/`hook_summary`/`hook_sha256` to `ApprovalRequest`, add `hook_sha256: str | None = None` to `StepRequest`, and add `"approve_hook"` to `ApprovalDecision`.
- `Project` additions (`projects.py`): `auto_trash_hours: int | None = 24` (validated: `None` disables, or integer `>= 1`; reject `<= 0`), `strip_agent_names: bool = False`, `fetch_before_merge: bool = True`, `approved_hooks: dict[str, str] = {}` (hook name -> approved SHA-256), `host_kind: Literal["github", "gitlab", "forgejo"] | None = None`, `host_account: str | None = None`, `branch_style: str | None = None`.

### New and extended helper routes

| Route | Caller | Request / Response |
| --- | --- | --- |
| `POST /api/project/merge-all` | Every paired phone, this Mac | Body `{"path", "target", "sessions": [{"id", "tip", "tree"}], "auto_resolve": true}`. Eligible: `next.do == "land"` with `why == "checked"`, or `why == "no_checks"` only when `checks.state == "none"` (`unchecked` excluded). Returns `{"batch_id", "queued": [...]}`. Rejects entire request with 409 (returning refreshed `eligible[]` and `reasons`) if any submitted `(id, tip, tree)` or `target` moved or is ineligible. |
| `DELETE /api/project/merge-all?path=&batch_id=` | Every paired phone, this Mac | Cancels waiting entries (and active non-`merge`/`prove` step). Returns `{"cancelled": [...], "finishing": [...]}`. |
| `GET /api/project` (extended) | Every paired phone, this Mac | Adds `merge_queue` (`eligible[]`, `batch_id`, `auto_resolve`, `items[]`), `auto_trash_hours`, `strip_agent_names`, `fetch_before_merge`, `host` (`{"kind", "cli", "signed_in", "account", "accounts": [...]}`). `pieces[]` adds `auto_trash_at`. |
| `PATCH /api/project` (extended) | Mixed: `checks`, `checks_by_itself`, `lands_by`, `no_longer_allowed`, `fetch_before_merge` for phones + Mac; `auto_trash_hours` (`None` or `>= 1`), `strip_agent_names`, `host_kind`, `host_account`, `revoke_hooks: list[str] \| Literal["all"] \| None` **this Mac only** (`require_this_mac`, 403 for phone) | Same `ProjectPicture` response. |
| `POST /api/sessions/{id}/git/draft` | Every paired phone, this Mac | Body `{"kind": "commit" \| "pull_request" \| "branch"}`. Returns `{"title", "body", "source": "local" \| "agent" \| "git"}`. Read-only; never commits or sends. |
| `GET /api/sessions/{id}/request` | Every paired phone, this Mac | Returns full PR state, `checks[]`, `threads[]` (`id`, `path`, `line`, `author`, `body`, `resolved`, `at`), `reviewers[]`, `base`, `auto_merge`, `watch_auto_fix`, `auto_rounds`. |
| `POST /api/sessions/{id}/request/{action}` | Every paired phone, this Mac | `action` in `merge`, `squash`, `ready`, `close`, `reopen`, `auto_merge`, `reply`, `reviewers`, `watch`, `update_base`. Body includes exact `head_sha` (or `thread_id` + `body` for `reply`, `enabled` for `auto_merge`/`watch`, `base` for `update_base`). 409 if `head_sha` moved. |
| `GET /api/project/requests?path=&view=mine\|review\|open&page=1` | Every paired phone, this Mac | Lists open PRs from host CLI (`gh`/`glab`/`tea`), max 30 per page with `has_more`. |
| `POST /api/requests/open` | Every paired phone, this Mac | Body `{"path", "number", "own_copy": true}`. Opens review session for PR `number`, sets `tainted_by_outside: true`. |
| `GET /api/project/issues?path=&q=&state=open&page=1` | Every paired phone, this Mac | Read-only issue list (`number`, `title`, `state`, `labels[]`, `url`, `body_excerpt`). |
| `POST /api/project/issues` | Every paired phone, this Mac | Explicit creation: `{"path", "title", "body", "labels": []}`. |
| `PATCH /api/project/issues/{number}` | Every paired phone, this Mac | Explicit update: `{"path", "state": "open" \| "closed", "labels": [...]}`. |
| `POST /api/project/publish` | **This Mac only** (`require_this_mac`) | Body `{"path", "name", "visibility": "private" \| "public", "host_account": ...}`. Creates remote via host CLI after confirmation. |
| `GET /api/project/why-line?path=&file=&line=&session_id=&rev=` | Every paired phone, this Mac | Returns line provenance JSON (`session_id` blames that session’s copy; `rev` blames a commit or branch). |

Example JSON for `GET /api/project/why-line`:
```json
{
  "file": "src/router.ts",
  "line": 42,
  "line_text": "if (limit.exceeded) return reply(429)",
  "commit": "a1b2c3d4e5f60718293a4b5c6d7e8f9012345678",
  "title": "Limit requests per IP",
  "author": "Sam",
  "at": "2026-12-03T18:10:00Z",
  "session_id": "9f8e7d6c",
  "session_title": "Rate limits",
  "message_id": "m14",
  "message_excerpt": "Cap each IP to 10 requests per minute",
  "agent_id": "codex",
  "agent_name": "Codex",
  "model_id": "default",
  "checks": {"state": "passed", "name": "pytest", "passed": 34, "failed": 0, "seconds": 12.1, "at": "2026-12-03T18:09:40Z"},
  "note": "Asked Dec 3, Codex wrote it, 34 checks passed"
}
```

Example JSON for `GET /api/project` new `merge_queue` field:
```json
{
  "batch_id": "b7f1",
  "auto_resolve": true,
  "eligible": [
    {"session_id": "s3", "title": "CSV export", "why": "checked", "tip": "11223344556677889900aabbccddeeff00112233", "tree": "aabbccddeeff00112233445566778899aabbccdd", "parent_branch": null, "behind": 0}
  ],
  "items": [
    {"session_id": "s1", "title": "Rate limits", "place": 1, "step": "prove", "line": "Verifying lines in main", "parent_branch": null, "resolve_round": 0},
    {"session_id": "s2", "title": "Cache headers", "place": 2, "step": "wait", "line": "Waiting for Rate limits", "parent_branch": "hyg/rate-limits", "resolve_round": 0}
  ]
}
```

### Older helper behavior
Every new field uses `c.kindly(...)` decoding in Swift (`tainted_by_outside` defaults `false`, `Work.Landing.Step` decodes unknown steps such as `wait` kindly). On 404 or absent fields: `Merge all N` hides and single-session `Merge into main` continues via `POST /api/sessions/{id}/land`; PR tab hides extra actions and keeps `Open on GitHub`; Issues and `Why is this line here?` stay hidden; `auto_trash_hours` / `strip_agent_names` / `host` controls are omitted.

## 6. Words (drafts)

All UI texts follow [docs/voice.md](../voice.md): US English, sentence case, curly quotes, no em dashes, no exclamation marks, no `·` / `/` / `|`. Limits checked by `server/tests/test_work.py::test_every_text_fits`: buttons max 3 words (except `go_on_at`), `Line`/`Note` max 60 chars with no trailing period, and texts ending with `.` typed `Sentence` (max 160 chars). Live helper texts go in `server/hypergravity_server/words.py`; app-only texts go in `shared/Design/Copy.swift`.

| Place | Draft text |
| --- | --- |
| Project primary button | `Merge all 3` |
| Confirm sheet title | `Merge 3 sessions into main?` |
| Confirm sheet note | `Merges in order, runs checks, and verifies lines in main.` |
| Confirm sheet toggle | `Ask agents to resolve clashes` |
| Confirm sheet toggle note | `Sends both versions and both goals, up to 2 rounds.` |
| Confirm sheet button | `Merge 3` |
| Queue heading | `Merge queue` |
| Queue row, waiting | `Waiting for Rate limits` |
| Queue row, resolving | `Resolving clash, round 1 of 2` |
| Queue row, stack note | `Stacked on Rate limits` |
| Queue cancel button | `Cancel` |
| Batch halted note | `Merge queue stopped because 3 lines are missing from main.` |
| Auto-trash countdown | `Trash in 18 h` |
| Auto-trash done | `Moved copy to Trash after 1 day in main` |
| Project rule, auto-trash | `Move verified copies to Trash` |
| Project rule, strip names | `Leave agent names out of commits` |
| Project rule, fetch | `Fetch main before starting or merging` |
| Project rule, host account | `Account for this project` |
| Hook approval line | `` Hook pre-commit runs `npm run lint` `` |
| Hook approval button | `Trust hook` |
| Hook changed note | `This hook changed since you allowed it.` |
| PR tab title | `PR 214` |
| PR state, checks failed | `1 check failed on pull request 214` |
| PR state, comments | `2 unresolved comments on pull request 214` |
| PR wake toggle | `Wake agent on failures` |
| PR wake note | `Edits and checks locally. Never pushes or replies alone.` |
| PR button, merge | `Merge pull request` |
| PR button, squash | `Squash and merge` |
| PR button, auto-merge | `Enable auto-merge` |
| PR button, disable auto | `Disable auto-merge` |
| PR button, ready | `Mark ready` |
| PR button, close | `Close` |
| PR button, reopen | `Reopen` |
| PR button, post reply | `Post reply` |
| PR button, push update | `Push update` |
| PR button, update base | `Retarget to main` |
| PR filter chips | `Mine`, `Needs review`, `All open` |
| Empty PR list | `No open pull requests` |
| Host not signed in | `` Not signed in to GitLab. Run `glab auth login` in Terminal. `` |
| Issues heading | `Issues` |
| Issues empty | `No open issues` |
| Issue start button | `Start session` |
| Issue tainted note | `Read outside content, asks before commands or sending.` |
| Draft text label | `Suggested text, edit before sending` |
| Why-line menu item | `Why is this line here?` |
| Why-line heading | `Why is this line here?` |
| Why-line found | `Asked Dec 3, Codex wrote it, 34 checks passed` |
| Why-line outside | `Committed by Sam on Dec 3, outside Hypergravity` |
| Why-line missing | `Not committed yet` |
| Why-line button | `Open message` |
| Phone read-only note | `Change on your Mac.` |
| Stale action error | `Session state changed, so nothing was done. Review the updated state.` (reuses `words.NOT_OFFERED` / `Copy.Row.changedMeanwhile`) |

Agent clash message (`words.fix_clash_message` update): append each other session’s goal (`Goal of “Rate limits”: Cap each IP to 10 requests per minute.`) above the commit titles so the agent sees why both sides exist.

## 7. Pieces to build

Each piece stays at 600 lines or fewer including tests. Pieces with no shared dependency can run in parallel.

| # | Title | Depends on | Files it may change | Done when / Tests |
| --- | --- | --- | --- | --- |
| 1 | Schema and engine `why_line` | none | `engine/Sources/EngineKit/Question.swift`, `Engine.swift`, `WhyLine.swift` (new); `server/hypergravity_server/db.py`, `models.py`, `work_why.py` (new) | Adds `landed_commits`, `merge_batches`, `approvals` hook columns, `Work.tainted_by_outside`, `ApprovalRequest` hook fields, `ApprovalDecision` `"approve_hook"`, and `why_line` (`git blame -C -M`, optional `rev`, 40-char SHA). Tests: `EngineKitTests`, `server/tests/test_work_why.py`. |
| 2 | Git core: hooks, Trash, fetch, strip, scans | none | `server/hypergravity_server/git_work.py`, `git_merge.py`, `projects.py`, `work_cleaner.py` (new) | Adds `always_trash`, `auto_trash_hours` (`None` or `>= 1`), `strip_agent_names`, `fetch_before_merge`, `core.hooksPath` + `HookApprovalNeeded` + `-c core.hooksPath=/dev/null` for commit/merge/`pre-push`, `refuse_keys_in` in `push`, PR text secret scan, full 40-char SHAs from `commit`/`put_into`, multi-host `takes_pull_requests`/`open_pull_request`. Tests: `server/tests/test_work_cleaner.py`. |
| 3 | Commit, branch, and PR text drafting | none | `server/hypergravity_server/work_texts.py` (new) | Learns style from repo, drafts via local model/agent/git log, runs `without_secrets` + `Nets.out_of` (calling `nets.begin()` if folder exists), never commits or pushes. Tests: `server/tests/test_work_texts.py`. |
| 4 | Multi-host PRs, stacks, and issues backend | 2 | `server/hypergravity_server/hosts/` (new: `__init__.py`, `base.py`, `github.py`, `gitlab.py`, `forgejo.py`), `work_requests.py` | Reads PR checks and threads, handles merge/squash/ready/close/auto-merge/reply/retarget, sets `tainted_by_outside` when feeding check logs/comments to an agent (max 3 rounds, no push), lists/creates/updates issues. Tests: `server/tests/test_work_requests.py`, `test_hosts.py`. |
| 5 | Batch merge queue and `ProjectPicture` | 1, 2 | `server/hypergravity_server/work_landing.py`, `work_clashes.py`, `work.py`, `work_projects.py` | Persists `merge_batches`, exposes `eligible[]` + `revoke_hooks: list[str] \| Literal["all"] \| None`, detaches `_Entry`/releases `_turns[project]` before `WorkClashes.fix(session, goals=...)`, halts on `lost`, calls `clean_up(always_trash=True)`. Tests: `server/tests/test_work_landing.py`, `test_torture_landing.py`. |
| 6 | Taint, hooks, sweeper, and words | 1, 2, 4, 5 | `server/hypergravity_server/agent.py`, `work_keeper.py`, `work_steps.py`, `words.py` | Enforces `tainted_by_outside` (incl. `always_allowed`, sticky across `_note_folder`), sets `last_user_message_id`, handles `hook_sha256`/`approve_hook`/`may_always`, starts sweeper, writes `landed_commits` in `_commit`, adds new texts (reusing `NOT_OFFERED`). Tests: `server/tests/test_work.py::test_every_text_fits`. |
| 7 | Helper routes and `hyg` commands | 3, 4, 5, 6 | `server/hypergravity_server/work_api.py`, `git_api.py`, `hyg/work.py`, `hyg/__main__.py` | Exposes all part 5 routes with `require_this_mac` guards, records `landed_commits` in `git_api.py` via `WorkKeeper`, adds `hyg land --all`, `hyg pr`, `hyg issue`, `hyg why <file:line>` (`--json`, exit codes). Tests: `server/tests/test_work_api.py`, `test_hyg.py`. |
| 8 | Shared Swift models and API calls | none (contract fixed here) | `shared/Models/MergeQueue.swift` (new), `PullRequestWork.swift` (new), `LineOrigin.swift` (new), `Work.swift`, `WorkSteps.swift`, `ProtocolModels.swift`, `shared/Networking/WorkCalls.swift`, `shared/Design/Copy.swift` | Adds `tainted_by_outside`, `Landing.Step.wait`, `ApprovalRequest` hook fields, `open_request` PR tab routing, kindly decoding, and draft strings (reusing `Copy.Row.changedMeanwhile`). Tests: `swift test` in `tests/` (`MergeQueueTests.swift`, `PullRequestWorkTests.swift`, `LineOriginTests.swift`). |
| 9 | Mac Project, PR tab, and why-line popover | 8 | `mac/Hypergravity/Views/SidePanel.swift`, `GitBox.swift`, `ProjectMergeView.swift` (new), `RequestView.swift` (new), `WhyLinePopover.swift` (new), `mac/Hypergravity/Model/WindowModel.swift` | Renders `Merge all N`, queue rows, PR tab with reply draft and `Wake agent`, Issues section, Mac-only project rules, Option-click/menu why-line popover. Tests: `swift test` in `tests/` for model helpers, `xcodebuild test` (`HypergravityTests`) for view wiring. |
| 10 | iPhone Project, PR sheet, and why-line sheet | 8 | `ios/Hypergravity/Views/WorkScreen.swift`, `CommitScreen.swift`, `RequestScreen.swift` (new), `WhyLineSheet.swift` (new), `ios/Hypergravity/App/Navigator.swift` | Renders `Merge all N`, queue, PR screen, Issues list, read-only Mac-only rule rows, long-press why-line sheet, lock-screen hook approval reuse. Tests: `swift test` in `tests/` for view-independent helpers. |

Parallel batches (no shared files inside a batch): 1, 2, 3, and 8 first; then 4, 5, 9, and 10; then 6; then 7.

## 8. What is left out on purpose, and what is not certain

Left out on purpose to keep screens light:
- **Saved PR query builder**: `Mine`, `Needs review`, and `All open` cover daily use without adding query editors or settings screens.
- **New project creation and clone wizard in `Where?`**: belongs with folder picking refinements once the merge queue and PR flow are proven. Only `POST /api/project/publish` (Mac-only) is included here because publishing finishes a local repo before opening a PR.
- **Automatic pushing or replying on PRs**: even with `Wake agent on failures` on, Hypergravity stops at local edits and drafted replies. Sending to a host always requires the person’s tap for that item.
- **Auto-fixing failed local checks inside step 4**: belongs to step 3 (“Done when”, 3 rounds). Step 4 stops a failed session at `needs_you` (`checks_failed`) while letting the rest of the batch proceed.
- **Bitbucket, Azure DevOps, Linear, Jira**: planned for step 8.
- **Rewriting existing commit history**: `strip_agent_names` applies only to commits Hypergravity creates going forward.

Not certain yet:
- **Forgejo and Gitea CLI variance**: `tea` flags differ across self-hosted versions and Gitea vs Forgejo forks; implementation should verify installed `tea` JSON support and fall back to calling the host’s `/api/v1` endpoint only via explicit user-configured token in Keychain (or show `Open on host`).
- **Auto-Trash when a copy shares `node_modules` or build caches**: moving a 2 GB `node_modules` into Trash wastes disk space; `work_cleaner.py` should remove `TOOL_FOLDERS` before calling `to_trash` (matching `git_work.remove_copy`), and verify that restored copies tell the user packages must be reinstalled.
- **Stack retargeting across squash merges**: when parent `A` is squash-merged on GitHub instead of merged through `WorkLander`, Git loses commit ancestry; `LandedPath` checks content, so piece 5 must test squash-merged parent detection before prompting `Retarget to main`.
- **Two-round clash limit in ten-branch torture runs**: the step 4 exit criterion (“ten branches that change the same three files all arrive without a lost line, while main moves”) needs real agent mocks in `test_torture_landing.py` to measure whether moving a clashing session to the back of the queue beats pausing in place.
- **Git hook summary parsing**: shell hooks can call nested scripts; summarizing the first 4 KB can miss indirect commands, so the approval must always offer `Show hook` to inspect the full file text.
