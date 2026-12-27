# Step 6 contract: several repositories in one project

Contract for the fourth part of Step 6 in [the design notes](../contracts.md) (`m6`). Covers a single project holding several Git repositories (and opted-in submodules), side-by-side session copies, per-repository Changes and commit messages, targeted checks, all-or-none merges into `main`, linked GitHub pull requests, combined undo, and non-Git, remoteless, or external repositories. A project with a single repository looks and behaves identically to today.

## 1. What it is for

This part lets one project hold several repositories (such as `api`, `app`, and `web`) so one session can edit across all of them in a single folder that keeps relative paths working. Changes, commit messages, checks, and proof stay separated per repository, while merging and undo treat the whole group as one unit so `main` never ends up half updated without telling you. Submodules declared in a superproject work through the same model when opted in.

What a person can do afterward that they cannot do today:
- Name several repositories inside one project folder (discovered with the existing `files/where.py: projects_of` rule) and give a session copies of only the ones it needs, laid out side by side under one folder.
- Review changes grouped under each repository name, with one commit text per repository and clear status for repositories without a remote, without Git, or owned by someone else.
- Run each repository’s chosen checks inside its own copy, skipping unchanged repositories.
- Merge all changed repositories into their target branches together (all or none), see exact recovery state after a clash, refused push, or crash, and read one combined proof line governed by the weakest repository.
- Open GitHub pull requests that link to each other by number and URL, and undo a session message or a full local merge across all repositories together.

## 2. What one sees

No new top-level place and no new side-panel tab are added. When a project has 0 or 1 repository (`repos` absent or length 1), every view stays byte-for-byte identical to today’s single-repository layout. Multi-repository controls appear only when `work.repos` (or `project.repos`) has 2 or more entries. Look stays unchanged: near-black `HG.background`, `TypeStyle.brand` serif only for `Hypergravity`, `HG.accent` only for the one filled button per screen, thin `Rule()` lines instead of boxes, no cards, no decorative icons, no badges, and no emoji.

### Mac (1,100 pt wide: 269 pt `Sidebar`, 400 pt `ConversationView`, 430 pt `SidePanel`)

```text
+---------------------------+----------------------------------------+-------------------------------------------+
| Hypergravity          (+) | Update billing response                | Changes   Checks   Files   .env         x |
|                           | harbor, Codex, 3 repositories in copy  |-------------------------------------------|
| (O) This Mac              | +64 -11  28 passed  no clash  not in   | 2 repositories changed, 1 unchanged       |
|     Qwen3 30B             | main (3)                               | 2 of 3 ready to merge into main           |
|     18.4 of 36 GB free    |----------------------------------------| Commit all   Ask about changes   Restore  |
|                           | [Ask] Rename retry_after to wait_s     |-------------------------------------------|
| Needs you                 | in api, app, and web.                  | v api      main, +42 -5   18 passed       |
| * Billing response    2m  |                                        |   M billing.py                  +42 -5    |
|   Clash in app, api       | Changed billing.py, RetryClient.swift, |   Commit message for api                  |
|   wasn’t merged           | and BillingView.tsx.                   |   [Rename retry_after in api           ]  |
|                           |                                        |-------------------------------------------|
| Ready                     |                                        | v app      main, +22 -6   clash           |
| o Auth headers        8m  |                                        |   M RetryClient.swift           +22 -6    |
|   14 passed across 2      |                                        |   Main changed the same lines             |
|   repositories            |                                        |   Commit message for app                  |
|                           |                                        |   [Use wait_s in RetryClient           ]  |
| Working                   |                                        |-------------------------------------------|
| ~ Sync docs           1m  |                                        | > web      main, no changes               |
|   Running checks in api   |                                        | > vendor   read only, excluded            |
|                           |                                        | > notes    1 file changed                 |
| Done                      |----------------------------------------|-------------------------------------------|
| v Add CSV flag        6h  | * Clash in app, api wasn’t merged      | Uncommitted in 2 repositories.            |
|   All 41 lines in main    |   Show details   [Resolve clash]       | Commit messages stay separate for each.   |
| Search        Pair phone  | [Message the agent...]   Agent  Send   |                          [Merge into main]|
+---------------------------+----------------------------------------+-------------------------------------------+
```

### iPhone (393 pt wide)

```text
+---------------------------------------+    +---------------------------------------+
| <  Update billing response            |    | <  Update billing response            |
|    harbor, Codex, 3 repositories      |    |                                       |
|---------------------------------------|    | 2 repositories changed, 1 unchanged   |
| +64 -11  28 passed  clash  not in     |    |                                       |
| main (3)                              |    | v api   main, +42 -5   18 passed      |
|---------------------------------------|    |   billing.py                +42 -5    |
|                                       |    |   Commit message for api              |
| (conversation)                        |    |   [Rename retry_after in api       ]  |
|                                       |    | ------------------------------------- |
|                                       |    | v app   main, +22 -6   clash          |
|---------------------------------------|    |   RetryClient.swift         +22 -6    |
| * Clash in app, api wasn’t merged     |    |   Main changed the same lines         |
|   Show details                        |    |   Commit message for app              |
|   [          Resolve clash          ] |    |   [Use wait_s in RetryClient       ]  |
|---------------------------------------|    | ------------------------------------- |
| [What should be done?]         [Send] |    | > web   main, no changes              |
+---------------------------------------+    | > notes 1 file changed                |
                                             | [            Commit all             ] |
                                             +---------------------------------------+
```

### Parts from top to bottom

| Part | Shows | Source (route and field) | `shared/Design` / existing view |
| --- | --- | --- | --- |
| Session header | Title, `<project>, <agent>, N repositories in copy` (unchanged for 1 repository) | `SessionSummary`, `work.repos.count` | `TopBar` / `ChatScreen`, `TypeStyle.macBar` / `.bar` |
| Fact strip (`FactLine`) | Combined `+A -R`, weakest check state, weakest clash, weakest main state (`not in main (3)`) | `work.changes`, `work.checks`, `work.clash`, `work.main`, `work.repos` | `WorkFact`, `Sized.fact`, `HG.bad` / `HG.muted` |
| Action row (`WorkRowView`) | Single weakest `work.line`, up to 2 plain choices, 1 filled button | `work.state`, `work.why`, `work.line`, `work.next`, `work.also` | `WorkRowView`, `StatusMark`, `PillButtonStyle` / `MacPillStyle` |
| `ChangesPage` / `ChangesScreen` head | Repository counts, `Commit all`, `Ask about changes`, `Restore` | `GET /api/sessions/{id}/changes` (`repos[]`) | `TypeStyle.macTitle` / `.headline`, `.macQuiet()` / `.plainButton()` |
| Repository group header | Repo name, target branch, `+A -R`, check/clash/main note, `No remote`, `Read only` (none for plain folders) | `changes.repos[i]` (`id`, `name`, `branch`, `target`, `kind`, `remote`, `read_only`, `checks`, `clash`, `main`) | `Rule()`, `Chevron`, `RowText` / `MacRowText`, `ChangeCounts` |
| Repository file rows | Unchanged single-repo file rows nested under each group | `changes.repos[i].files[]` | `ChangedFile` (Mac), `FileRow` / `OpenFile` (iOS) |
| Repository commit box | One commit message input per dirty writable Git repository (none for clean, `plain`, or `read_only`) | Local draft keyed by `repo_id`, prefilled from title or `s4-3` draft | `GitBox` field style, `MacLabel` / `SectionLabel` |
| `ChecksView` groups | Chosen checks and live output grouped by repository name; unchanged repos collapsed to `No changes` | `GET /api/sessions/{id}/checks` (`repos[]`) | `ChecksView`, `Rule()`, `StatusMark`, `CodeLines` |
| `MainView` proof & steps | Weakest aggregate headline, step progress, then one row per repository with its proof state, missing lines, push state, and PR link | `GET /api/sessions/{id}` (`work.repos[]`, `work.landing`), `GET /api/project/piece` | `MainView`, `WorkHead`, `WorkLine`, `LostLines`, `Rule()` |
| Project page repositories | Editable repository list (add, opt in submodule, mark read-only) above Checks | `GET /api/project` (`repos[]`, `discovered_repos[]`) | `SectionLabel`, `RowText`, `SwitchRow` / `.switchLook()`, `Rule()` |

## 3. Every state

- **Nothing there yet**: Wrapper folder with 2+ discovered repositories shows `2 repositories found, confirm to include` with `Save repositories` (Mac); session with zero edits across repositories hides commit boxes and shows `No changes`.
- **Still looking**: Aggregate facts stay `looking` inside `checks`, `clash`, or `main` (never a fifth session state); `MainView` lists already-known repositories while showing `Verifying lines` with `TurningArc` on the rest; copy removal stays hidden until all finish.
- **Helper not reachable**: Mac shows `HelperNotice` and disables commit, merge, push, and undo; iPhone shows `OfflineHome` with `Try again` and `Connection`; cached per-repository rows stay dimmed and read-only.
- **One**: A project with 1 repository renders identically to today with no repository headings, no `(1)` suffix, and no wrapper copy folder; a multi-repo project where only 1 repository changed shows that repository expanded and clean siblings collapsed to one line each.
- **Many (200)**: A project holding 200 repositories caps initial discovery display at 20 with `Show all 200`, uses `LazyVStack` in `ChangesPage` / `ChangesScreen` / `MainView`, keeps clean repositories collapsed behind `196 unchanged, show all`, runs engine `facts` under the existing `_SIDE_BY_SIDE = 3` semaphore, and limits parallel checks to the Mac’s check room (2, or 1 under low memory).
- **An error**: Inline `WorkProblem` / `ProblemText` in `HG.bad` names the exact failing repository, states what stayed unchanged in every other repository, and offers `Show details` or `Try again` (never blaming the whole project without naming the repository).
- **A very long name**: Repository names truncate `.middle` at 1 line in headers and tabs (`billing-service-eu-west`); duplicate basenames disambiguate with parent (`apps/web`, `marketing/web`); `work.line` keeps the repo name within the 60-character cap (`Clash in billing-serv…, api wasn’t…`).
- **Large text**: At `DynamicTypeSize.isAccessibilitySize`, repository headers stack branch and `+A -R` below the name, `ButtonPair` and `WorkButtons` stack vertically, and per-repository commit boxes grow without fixed heights (44 pt minimum tap target on iOS).
- **Phone not on the same network**: All routes except adding local repository paths or editing `read_only` work identically over Tailscale or encrypted relay (`MacChannel`); Mac-only repository configuration rows show read-only with `Change on your Mac.`
- **Special repository states**: No remote shows `No remote, local only` (no `Push` or `Pull request` button); non-Git folder shows `N files changed in <name>` with `Undo changes` only and zero Git terms; read-only or foreign repository (no write access to `.git`, or marked read-only) shows `Read only, excluded from merges` with no commit box and no worktree copy.

## 4. What each tap, click and key does

Nothing starts, commits, merges, pushes, opens a PR, or reverts without an explicit press for that exact state. Every mutation sends the expected `why` (and per-repo `tip`/`tree` map for merge/push/undo) so stale states return HTTP 409 with refreshed `work`.

### Layout and repository rules

- **Workspace copy layout**: A multi-repo session gets one parent folder at `copies_folder() / "<project>-<short>"` (mode `0700`). Each selected writable Git repository gets a worktree at `<copy_root>/<rel_path>`, matching `<project_root>/<rel_path>` so relative paths like `../api/schema.json` work. `copy_setup.run_after_make` (from `t6-1c`, which wraps `bring_keys`) runs per repository copy so `.env` stays inside its own `.git/info/exclude`, and `nets.begin` receives every selected child copy and original path (raising the 40-folder cap for explicit `Project.repos` and calling `_learn` whenever a tool or file save touches a secret-named file under any child repo).
- **Submodules**: When a submodule (mode `160000` in `.gitmodules`) is opted into `Project.repos`, branch tracking is required (defaulting to the branch in `.gitmodules`, or a branch chosen by the person; detached opt-in without a branch is refused). Its superproject worktree is created first, then the submodule worktree attaches at `<copy_root>/<super_rel>/<sub_rel>` from `<super_original>/.git/modules/<sub_name>`. Commits happen submodule-first, then the superproject records the new gitlink SHA. If `<super_original>/<sub_rel>` sits detached and clean at the pre-merge gitlink SHA, `apply_local` advances it with `M_sub` (and reverts it on rollback); if dirty, landing stops with `not_landed`. Plain nested repositories not in `Project.repos` or `.gitmodules` stay blocked by `check_repositories` and `holds_repositories`.
- **Non-Git, remoteless, and foreign repositories**:
  - `plain` (non-Git): no worktree, no branch, no checks, no merge, no PR. Tracked via `git_work._store_of` (20,000 files / 500 MB cap) for `Undo changes`. Never blocks Git repositories from merging.
  - `remote == null`: full local copy, edits, checks, commit, local merge, proof, and undo. Never offers `Push` or `Pull request`.
  - Foreign / read-only (unwritable `.git`, or marked `read_only` by the person): never gets a writable worktree or symlink to the original, never commits/merges/pushes, and Changes lists it as read-only. In `tools.py`, `command_profile` and `_build_sandbox_profile` always deny writes to every `read_only` realpath (plus every child `.git`, linked worktree gitdir, and `.git/modules` path when `is_alone`), `preview_edit_file` and `preview_write_file` reject writes inside `read_only` paths, and `git_status` / `git_diff` iterate `WorkRecord.repos` under `<copy_root>`. External agents (Claude Code, Codex, Antigravity) enforce their own sandboxes instead of Seatbelt, so Hypergravity blocks writes to read-only paths on approvals and omits those repos from `<copy_root>`. If writable locally with a remote owned by someone else, local merge works and `Push` / cross-fork PR remain explicit.

### Taps, clicks, and keys

| Action | Trigger | While under way | On failure |
| --- | --- | --- | --- |
| Pick repositories at start / Project | Toggle repos in `Where?` or Project page (`PATCH /api/project` Mac-only) | Saves selection; next session gets chosen layout | 400/403 inline; existing sessions keep their copies |
| Commit one / `Commit all` | Fill per-repo message, click `Commit` on repo or `Commit all` (`POST /api/sessions/{id}/git/commit`) | Commits dirty repos sequentially (submodules first) | If repo 2 fails (secret, merge marks, denied hook), repo 1 stays committed; banner names both and keeps repo 2’s draft |
| `Run checks` | Click `Run checks` (`POST /api/sessions/{id}/checks`) | Runs each changed repo’s chosen checks in its copy; unchanged repos skipped | Fails only the affected repo; aggregate shows `checks_failed` naming it |
| `Merge into main` | Click `Merge into main` -> confirm sheet listing all repos, targets, and messages -> `Merge N` (2 taps) | Runs all-or-none protocol below; `Cancel` stops before `apply_local` | Stops cleanly with per-repo state; see failure cases below |
| `Push all` / per-repo `Push` | Explicit click after merge or commit (`POST /api/sessions/{id}/push-all`) | Pushes repos with remotes sequentially; skips remoteless and read-only | See push-refusal rule below; never force-pushes |
| `Open pull requests` | Explicit click -> confirm sheet with titles, bodies, and sibling list -> `Open N` | Runs `refuse_keys_in` per repo, scans and scrubs titles, bodies, and `Related pull requests` links (`without_secrets`, `Nets.out_of`), pushes, creates PRs, then runs `gh pr edit` | Secret match refuses before push; keeps opened PRs on sibling failure; submodule `super` gitlink stays at `S1` until `sub` merges |
| `Undo merge` | Explicit click in `MainView` -> confirm sheet listing all repos -> `POST /api/sessions/{id}/undo-merge` | Uses `revert_moved` to verify persisted post-merge blobs/modes, restore pre-merge blobs, unlink added paths, and move `HEAD` and index back via CAS | Refuses 409 touching zero repos if any repo moved forward, has dirty colliding files, or was pushed (`only_safe: true` reverts only clean matches after `partial`) |
| `Restore` (before message) | Existing `Restore` sheet showing grouped files across all repos (`POST /api/sessions/{id}/restore`) | Saves `undo` ref in every repo first, then restores all | Names any repo that failed; keeps `undo` refs for manual retry |
| `Remove copy` | Quiet button when aggregate proof is `in_main` (`POST /api/sessions/{id}/clean-up`) | Removes submodule worktrees first, then superproject/standalone, then wrapper (Trash if unique ignored files) | Refuses 409 if any repo is not `in_main`, has open files, nested repos, or running programs |
| Mac keys | `⌘⌥1` Changes, `⌘⌥4` Checks, `⌘.` Stop (cancels active non-`apply_local` step), `Esc` closes confirm sheet | Existing shortcuts | Existing handling |

Tap budget check against [the design notes](../contracts.md): see what needs me (0), know whether it works (0), say yes or no (1), see what changed (1), stop it (1), fix failed checks (1), start in last project (sentence + 1), find older work (1 + word), merge into main across all repos (2: button + confirm sheet), go back to before a message across all repos (2), give to another agent (2).

### All-or-none merge protocol (`WorkMultiLander`)

One shared `repo_locks: dict[str, asyncio.Lock]` map (keyed by `os.path.realpath(repo.path)`) replaces `WorkLander._turns` across `WorkLander`, `WorkMultiLander`, and `s4` `merge_batches`. Acquire `repo_locks` in sorted realpath order before `WorkKeeper._projects` and `WorkKeeper._looks` (deadlock-free), and make `WorkLander.is_busy(root)` return true while either a single-repo or multi-repo landing holds `os.path.realpath(root)` (protecting `p2-1b` checkpoint restore). Every state transition writes to SQLite `multi_landings` before mutating Git.

1. `commit`: commit dirty writable Git repos with their own messages (submodules first). No target branch moves.
2. `compare`: inspect every participating repo against its target branch (`facts` + `git_merge.join` in memory + `refuse_keys_in` + `SameName` + busy/dirty target check).
3. `take_in`: pull new target commits into any behind session copy only (never touching target branches).
4. `check`: run chosen checks on changed repos for their exact post-`take_in` `tree`.
5. `prepare_merges`: build merge commits in topological submodule-first order: create `M_sub` first, rewrite the `160000` gitlink for `<sub_rel>` inside `super`’s merged tree to `M_sub` (via `git ls-tree` + `git mktree` + `commit-tree -p before_target_tips[super] -p P1`), then build `M_super`. Persist `before_target_tips`, `before_source_tips`, `prepared_merges`, per-repo changed path manifests (pre-merge and post-merge blob SHAs and modes), and `phase = "prepared"`. If any target moved, retry from step 2 up to 3 times (`_TRIES = 3`).
6. `apply_local`: set `phase = "applying"`, then move target refs forward (submodules before superproject; advancing clean detached submodule checkouts recorded at `before_gitlink` alongside `M_super`) using compare-and-swap against `before_target_tips[r]` and `git_merge._move_to`, recording each moved repo in `applied_repos` immediately after it completes.
7. `prove`: run engine `facts` on every participating repo individually and combine using the weakest-wins order: `lost` < `open` / `not_landed` < `looking` < `unclear` < `in_main`.

**Exact failure behavior:**
- **Second repository clashes after the first is ready (before anything moved)**: Phases 1 to 5 touch zero target branches. Stop immediately, mark `phase = "aborted"`, keep `api` ready with its copy, commit, and passed checks (preserving `before_source_tips["api"]` if `take_in` ran in `api`’s copy), mark `app` as `needs_you` (`clash`), and show `Clash in app, api wasn’t merged`. Put back: nothing on any target branch needs reverting. Never happens by itself: `api` is never merged alone, commits are never dropped, and clashes are never auto-resolved.
- **Repository K fails mid-`apply_local` (disk full, permission error, `InTheWay`, target tip moved)**: Keep `git_merge._undo` strictly for `now == before` failures inside `_move_to`. Roll back moved repos `0..K-1` (superproject before submodule) with a dedicated post-merge `revert_moved` helper: verify `target_tip == prepared_merges[r]`, `_is_busy(place)` is false, and every persisted changed path on disk still matches its post-merge blob SHA and mode (absent for deletions); then restore modified and deleted paths from `before_target_tips[r]` blobs, remove added paths from disk and index (updating only those index entries so unrelated staged changes stay intact), and move the target ref back via CAS `update-ref` (CAS `update-ref` alone when no worktree is checked out). If all revert cleanly: `phase = "rolled_back"`, `Not merged into main, app failed, api reverted`. If any earlier repo fails pre-check or errors during revert: stop without touching it, `phase = "partial"`, `needs_you` (`not_landed`), exact per-repo states, and explicit `Revert merged` (`undo_merge` with `only_safe: true`) / `Retry remaining` (`land` with `why: "not_landed"`). Never runs `git reset --hard` or overwrites edits.
- **Push of one repository is refused after another went through**: Pushes run sequentially as a separate explicit step after local merge (or for PRs). If `api` pushed and `app` is refused (non-fast-forward, protected branch, auth, network), `api` stays pushed on the remote. Aggregate becomes `needs_you` (`not_landed`): `Pushed api, app push refused`, note `Remote api wasn’t changed.` Offers `Retry app` (`push-all` scoped to `[app]`) and `Open pull request` (for `app` when hosted). Never happens by itself: no force-push, no automatic remote revert commit, and no automatic pull/merge.
- **Crash in the middle**: On restart, `WorkKeeper.start()` scans non-terminal `multi_landings` rows (`preparing`, `prepared`, `applying`, `proving`, `pushing`) and compares each live `target_tip` with `before_target_tips[r]` and `prepared_merges[r]`. When `target_tip == before_target_tips[r]`, it also checks `git status` and blob/mode state against the persisted changed path manifest so half-written files left by a mid-`git merge --ff-only` crash are caught. If all are at `before` with zero dirty manifest paths: mark `aborted`, clear `landing_pending`, report `Merge interrupted before any branch changed. Ready to retry.` If all are at `prepared`: jump to `proving` and settle normally. If mixed, any tip moved elsewhere, or any manifest path is dirty: mark `partial`, `seen = False`, `needs_you` (`not_landed`), show exact per-repo table (`merged`, `not merged`, `dirty`, `moved elsewhere`), and wait for explicit `Revert merged` or `Retry remaining`. Never auto-rolls back, auto-resumes `apply_local`, or auto-pushes after a crash.

## 5. Data

### Existing code and routes reused
- Discovery: `server/hypergravity_server/files/where.py: projects_of` and `bring_keys`.
- Git and engine: `git_work.py` (`make_copy`, `remove_copy`, `commit`, `push`, `take_snapshot`, `look_back`, `go_back`, `forget_snapshots`, `holds_repositories`, `check_repositories`, `_store_of`, `_plain_remote`, `refuse_keys_in`), `git_merge.py` (`join`, `_move_to`, `_undo`, `_is_busy`, `_folder_on`), `engine.py` and `engine/Sources/EngineKit/Engine.swift` (`facts`, `clashes`, `clash`, `checks`, `run_check`, `project`, `piece`, `running`, `stop`, `watch` called per repository root).
- Existing routes: `POST /api/sessions`, `GET /api/sessions`, `GET /api/sessions/{id}`, `POST /api/sessions/{id}/do`, `POST /api/sessions/{id}/seen`, `GET/POST/DELETE /api/sessions/{id}/checks`, `GET /api/sessions/{id}/clash`, `POST/DELETE /api/sessions/{id}/land`, `POST /api/sessions/{id}/clean-up`, `GET/POST /api/sessions/{id}/git/*`, `GET/POST /api/sessions/{id}/restore`, `GET/PATCH /api/project`, `GET /api/project/piece`.
- Swift types: `Work`, `Work.Changes`, `Work.Checks`, `Work.Clash`, `Work.Main`, `Work.Request`, `Work.Landing`, `WorkRow`, `WorkFact`, `MainWork`, `MainWords`, `ChecksWork`, `GitWork`, `RestoreWork`, `WorkSteps`.

### New schema and model fields
- SQLite `multi_landings` (separate from `s4`’s `merge_batches`, which queues multiple sessions in one repo): `landing_id TEXT PRIMARY KEY`, `session_id TEXT`, `project TEXT`, `phase TEXT`, `state_json TEXT`, `updated_at TEXT` (`state_json` holds `before_target_tips`, `before_source_tips`, `prepared_merges`, `manifests` with changed paths and pre/post blob SHAs and modes, `applied_repos`, `push_results`, `errors`, `repos`).
- `CommitRequest` (`models.py`): `message: str | None = Field(default=None, max_length=20_000)` and optional `repo_commits: list[RepoCommit] | None = None`, with a model validator requiring either non-empty `message` or non-empty `repo_commits`.
- `Project` (`projects.py`): `repos: list[ProjectRepo] = []` (`id`, `name`, `rel_path`, `path`, `kind`, `target`, `remote`, `read_only`, `parent_repo_id`). Per-repo checks stay in `Projects.of(repo.path).checks` (no duplicated check settings).
- `CreateSessionRequest` (`models.py`): optional `repos: list[str] | None = None` (IDs from `Project.repos`; omitted means all writable Git repos).
- `WorkRecord` (`work.py`): `repos: list[RepoRecord] = []` (`id`, `name`, `rel_path`, `path`, `kind`, `folder`, `target`, `start`, `touched`, `facts`, `proven`, `sorted_out`, `request`, `remote`, `read_only`, `push_state`, `push_error`, `parent_repo_id`), `landing_id: str | None = None`, `repo_by_hand: dict[str, dict[str, str | None]] = {}`.
- `Work` (`models.py` / `Work.swift`): optional `repos: list[WorkRepo] | None = None` (always `None` for single-repository projects so existing JSON and UI do not change). `Work.Main` keeps existing fields for the weakest aggregate, and `WorkRepo` carries each repository’s `id`, `name`, `rel_path`, `kind`, `read_only`, `remote`, `changes`, `checks`, `clash`, `main`, `request`, `push_state`, `push_error`, `parent_repo_id`.
- `WorkLanding.Step` adds `"prepare_merges"` and `"apply_local"`; `Work.Action` adds `"undo_merge"` and `"push_all"`. `WorkSteps.place(of:in:)` routes `.undoMerge` and `.pushAll` to their confirm sheets (which call `/undo-merge` and `/push-all` directly, keeping `StepRequest` unchanged).
- `engine/Sources/EngineKit/Question.swift`: optional `parentRepo: String?` on `facts` only if submodule superproject metadata is requested; otherwise engine commands stay unchanged and are called once per repository path (`watch` watches every child repo copy and every child original folder).

### New and extended routes

All routes declare `allow(scope)` using `p8-1`'s `rights.py` (`verify_route_scopes(app)` fails closed).

| Route | Scope | Request / Response |
| --- | --- | --- |
| `GET /api/project` (extended) | `look` | Adds `repos: [ProjectRepo]` and `discovered_repos: [ProjectRepo]` (empty/omitted for single-repo projects). |
| `PATCH /api/project` (extended) | `mac_only` for `repos` | Adds `repos: [ProjectRepoChoice]` (`id`, `rel_path`, `included`, `read_only`, `target`). Validates realpaths stay inside project root (`403` otherwise) and detects submodules via `.gitmodules`. |
| `GET /api/running` (extended) | `look` | Adds optional `repo_id: str \| None = None` on `Program` for multi-repo projects (consumed by `v6` Preview). |
| `GET /api/sessions/{id}/changes` (extended) | `look` | For multi-repo sessions, adds `repos: [RepoChanges]` (`id`, `name`, `rel_path`, `kind`, `branch`, `target`, `remote`, `read_only`, `is_git_repo`, `files[]`, `checks`, `clash`, `main`, `default_message`). Top-level `files[]` stays flattened for old clients. |
| `GET /api/sessions/{id}/checks` (extended) | `look` | Adds optional `repos: [{id, name, rel_path, checks[], by_itself, has_changes}]` for multi-repo sessions. |
| `POST /api/sessions/{id}/git/commit` (extended) | `all` | Adds optional `repo_commits: [{repo_id, message}]`. Returns HTTP 200 `{commits: {repo_id: sha}, failed: {repo_id: detail}}` so partial results parse cleanly (409 only on stale preconditions). Single-repo `{message, push}` unchanged. |
| `POST /api/sessions/{id}/push-all` | `all` | Body `{repos: [{repo_id, expected_tip}]}`. Pushes sequentially, never force-pushes; returns HTTP 200 `{pushed: {repo_id: target}, refused: {repo_id: detail}}` (409 on stale `expected_tip`). |
| `POST /api/sessions/{id}/pull-requests` | `all` | Body `{items: [{repo_id, title, body, draft, expected_tip}]}`. Pushes, opens PRs, edits each body with `Related pull requests` links; returns HTTP 200 `{opened: {repo_id: PullRequest}, failed: {repo_id: detail}}` (409 on stale `expected_tip`). |
| `POST /api/sessions/{id}/undo-merge` | `all` | Body `{landing_id, expected_tips: {repo_id: sha}, only_safe: false}`. Pre-checks every moved repo; 409 touching zero repos if any moved forward, has dirty colliding files, or was pushed (with `only_safe: true` from a `partial` merge, reverts only repos still at `prepared_merges[r]` with clean target files). |
| `POST /api/sessions/{id}/land` (extended) | `all` | Accepts optional `repo_messages: {repo_id: message}` and `expected_tips: {repo_id: {tip, tree, target_tip}}`. Runs `WorkMultiLander` when `len(repos) >= 2`. `Retry remaining` calls `/land` with `why: "not_landed"`; `Retry app` calls `/push-all` scoped to `[app]`; `Undo merge` calls `/undo-merge` directly. |
| `GET /api/sessions/{id}/clash?repo=&with=` | `look` | Adds optional `repo` query param to pick which repository’s clash places are returned. |

Example JSON for `work` (multi-repo session after second repo clashes):
```json
{
  "state": "needs_you",
  "why": "clash",
  "line": "Clash in app, api wasn’t merged",
  "next": {"do": "fix_clash", "title": "Resolve clash", "note": "Both repositories wait until app is resolved", "quiet": false},
  "also": [{"do": "show_clash", "title": "Show both"}],
  "main": {"state": "open", "branch": "main", "ahead": 2, "behind": 1, "lines": 64, "missing": 0},
  "repos": [
    {"id": "api", "name": "api", "rel_path": "api", "kind": "git", "read_only": false, "remote": "github.com/org/api", "changes": {"files": 1, "added": 42, "removed": 5, "open_files": 0, "commits": 1}, "checks": {"state": "passed", "passed": 18, "failed": 0}, "clash": {"state": "none", "with": []}, "main": {"state": "open", "branch": "main", "lines": 42, "missing": 0}},
    {"id": "app", "name": "app", "rel_path": "app", "kind": "git", "read_only": false, "remote": "github.com/org/app", "changes": {"files": 1, "added": 22, "removed": 6, "open_files": 0, "commits": 1}, "checks": {"state": "passed", "passed": 10, "failed": 0}, "clash": {"state": "lines", "with": [{"title": "main", "files": ["RetryClient.swift"], "kind": "lines", "is_main": true}]}, "main": {"state": "open", "branch": "main", "lines": 22, "missing": 0}}
  ]
}
```

Example JSON for `POST /api/sessions/{id}/pull-requests`:
```json
{
  "opened": {
    "api": {"number": 42, "url": "https://github.com/org/api/pull/42", "state": "open", "title": "Rename retry_after"},
    "app": {"number": 19, "url": "https://github.com/org/app/pull/19", "state": "open", "title": "Use wait_s in RetryClient"}
  },
  "failed": {}
}
```

### Older helper behavior
Every new field decodes with `c.kindly(...)` (`repos` defaults to `nil`). Against an older helper returning `404` on `/push-all`, `/pull-requests`, `/undo-merge`, or omitting `repos`, apps keep the exact single-repository views with zero errors and hide multi-repository controls.

## 6. Words (drafts)

Voice follows [docs/voice.md](../voice.md): US English, sentence case, curly apostrophes and quotes, no em dashes, no exclamation marks, no `·` / `/` / `|`, no banned jargon (`worktree`, `HEAD`, `reflog`, `cherry-pick`, `staging area`, `hunk`, `rebase`, `conflict`, `land`, `repo`). Helper lines live in `server/hypergravity_server/words.py`; app strings live in `shared/Design/Copy.swift` under `Copy.Multi`.

| Place | Draft text |
| --- | --- |
| Session subtitle | `harbor, Codex, 3 repositories in copy` |
| Changes head summary | `2 repositories changed, 1 unchanged` |
| Changes commit label | `Commit message for api` |
| Changes clean repo row | `web, main, no changes` |
| Changes no remote note | `No remote, local only` |
| Changes no Git row | `notes, 1 file changed` |
| Changes read-only row | `vendor, read only, excluded from merges` |
| Changes buttons | `Commit all`, `Push all`, `Open pull requests` |
| Commit partial error | `Committed api. App stopped: billing.env may contain secrets.` |
| Clash aggregate line | `Clash in app, api wasn’t merged` |
| Check failed aggregate | `Checks failed in api, nothing merged` |
| Rollback success line | `Not merged into main, app failed, api reverted` |
| Partial merge line | `api merged, app didn’t` |
| Partial merge note | `Review per-repository state before retrying.` |
| Partial merge unsafe note | `Couldn’t revert api because main moved. Nothing was overwritten.` |
| Push refused line | `Pushed api, app push refused` |
| Push refused note | `Remote api wasn’t changed.` |
| Interrupted clean abort | `Merge interrupted before any branch changed. Ready to retry.` |
| Interrupted partial | `Merge interrupted, api merged, app didn’t` |
| Proof, all arrived | `All 64 lines in main across 3 repositories` |
| Proof, unclear weakest | `Merged, couldn’t verify all lines in app` |
| Proof, lost weakest | `3 lines missing from main in app` |
| Confirm merge title | `Merge 3 repositories into main?` |
| Confirm merge note | `Merges all or none, verifying every added line.` |
| Confirm merge button | `Merge 3` |
| Undo merge button / block | `Undo merge` / `Can’t undo after pushing api to origin.` |
| Undo merge refused note | `Couldn’t undo merge because main moved in api. Nothing changed.` |
| PR cross-link heading | `Related pull requests` |
| PR partial error | `Opened api#42. App failed: not signed in to GitHub.` |
| Project repo heading / save | `Repositories` / `Save repositories` |
| Project discovery note | `2 repositories found in this folder. Choose which ones sessions copy.` |
| Project read-only switch | `Read only, never copy or merge` |
| Mac-only note on iPhone | `Change on your Mac.` |
| Overflow row (200 repos) | `196 unchanged, show all` |
| `hyg` help line | `hyg project --repos  list or choose repositories in this project` |

## 7. Pieces to build

Short plan name: `m6`. Each piece fits in 600 lines or fewer including tests and maximizes parallel work via new files and small hooks in existing files.

| # | Title | After | Files | Done when | Tests |
| --- | --- | --- | --- | --- | --- |
| 1 | Multi-repo schema, discovery, and config | s4-1, t5-2b | `server/hypergravity_server/projects.py`, `server/hypergravity_server/db.py`, `server/hypergravity_server/models.py`, `server/hypergravity_server/multi_repos.py` (new), `server/tests/test_multi_repos.py` (new) | Adds `multi_landings` table, `ProjectRepo`, `Project.repos`, `CreateSessionRequest.repos`, optional `CommitRequest.message` + `repo_commits` validator, `WorkRepo`, `Work.repos`, `WorkLanding.Step` extensions, discovery reusing `files/where.py: projects_of` plus `.gitmodules` submodules, read-only / foreign / plain / remoteless classification, and path-escape guards (0 or 1 repo leaves `Work.repos` `None`) | `server/tests/test_multi_repos.py` |
| 2 | Multi-repo copies, sandbox, `Nets`, and cleanup | m6-1, s4-6, t6-1c | `server/hypergravity_server/git_multi.py` (new), `server/hypergravity_server/git_work.py`, `server/hypergravity_server/agent.py`, `server/hypergravity_server/tools.py`, `server/hypergravity_server/files/net.py`, `server/tests/test_git_multi.py` (new) | Creates `<copy_root>/<rel_path>` worktrees (branch-tracked submodules from `.git/modules`), runs `copy_setup.run_after_make` (`t6-1c`, wrapping `bring_keys`) and `nets.begin` per child repo (removing the 40-folder cap and learning secret files mid-run), adds `revert_moved` (blob/mode verified, leaving `git_merge._undo` for `now == before`), denies writes to `read_only` paths and child `.git`/worktree/module dirs in `tools.py` Seatbelt and edit/write previews, routes `git_status`/`git_diff` over `WorkRecord.repos`, snapshots/restores all repos per `message_id`, commits submodules first, and removes copies safely | `server/tests/test_git_multi.py` |
| 3 | Aggregate proof, `WorkRecord`, and words | m6-1, s4-6 | `server/hypergravity_server/multi_state.py` (new), `server/hypergravity_server/work.py`, `server/hypergravity_server/words.py`, `server/tests/test_multi_state.py` (new) | Adds `RepoRecord` and `WorkRecord.repos`, computes weakest-wins aggregate proof (`lost` < `open`/`not_landed` < `looking` < `unclear` < `in_main`), weakest check/clash/PR summary, and exact `test_every_text_fits`-valid lines for clash, rollback, partial, push-refused, and crash states (no Git terms on `plain` rows); single-repo sessions emit byte-identical `Work` | `server/tests/test_multi_state.py` |
| 4 | All-or-none merge, undo, and crash recovery | m6-2, m6-3 | `server/hypergravity_server/work_multi_lander.py` (new), `server/hypergravity_server/work_landing.py`, `server/hypergravity_server/work_keeper.py`, `server/hypergravity_server/work_checks.py`, `server/hypergravity_server/work_clashes.py`, `server/tests/test_work_multi_lander.py` (new), `server/tests/test_torture_landing.py` | Replaces `WorkLander._turns` with shared `repo_locks` (sorted before `_projects`/`_looks`) and updates `is_busy`; builds `M_sub` before rewriting `super`’s `160000` gitlink into `M_super`; persists `multi_landings` manifests (paths, pre/post blobs and modes); aborts cleanly on repo 2 clash/check fail; rolls back via `revert_moved` or enters `partial`; checks changed repos only; handles `Undo merge` (`only_safe`); crash recovery inspects manifest status when `target_tip == before` | `server/tests/test_work_multi_lander.py`, `server/tests/test_torture_landing.py` |
| 5 | Linked GitHub PRs and sequential `push-all` | m6-4, s4-4 | `server/hypergravity_server/work_multi_requests.py` (new), `server/hypergravity_server/work_requests.py`, `server/hypergravity_server/git_work.py`, `server/tests/test_multi_requests.py` (new) | Calls `refuse_keys_in` per repo before push; scans and scrubs PR titles, bodies, and `Related pull requests` links (`without_secrets`, `Nets.out_of` after `nets.begin`) before both `gh pr create` and `gh pr edit`; pushes sequentially with no force-push; keeps opened PRs on sibling failure; appends to `tainted_by` (`t5-2b`/`t5-2c`) only when feeding external PR text back to an agent | `server/tests/test_multi_requests.py` |
| 6a | Helper routes and `main.py` hooks | p8-1, m6-4, m6-5, s4-7 | `server/hypergravity_server/work_multi_api.py` (new), `server/hypergravity_server/work_api.py`, `server/hypergravity_server/work_projects.py`, `server/hypergravity_server/work_steps.py`, `server/hypergravity_server/git_api.py`, `server/hypergravity_server/main.py`, `server/tests/test_multi_api.py` (new) | Wires `main.py` session create/delete to `git_multi`; attaches optional `repo_id` on `Program` in `GET /api/running`; declares `allow(scope)` on every extended/new route (`look` for GET `/project`, `/running`, `/changes`, `/checks`, `/clash`; `mac_only` for `PATCH /project` `repos`; `all` for `/git/commit`, `/land`, `/push-all`, `/pull-requests`, `/undo-merge`) and enforces `rights.py:caller_rights` (`all`/`mac_only`) on `undo_merge` and `push_all` with 200 structured partial results and 409 on stale state | `server/tests/test_multi_api.py` |
| 6b | Multi-repo flags in existing `hyg` commands | m6-6a | `server/hypergravity_server/hyg/work.py`, `server/hypergravity_server/hyg/__main__.py`, `server/tests/test_hyg.py` | Extends existing `hyg project --repos` and grouped output in `hyg diff`, `hyg check`, `hyg land`, and `hyg pr` (no new top-level `hyg` command) | `server/tests/test_hyg.py` |
| 7 | Shared Swift models, calls, and decisions | s4-8 | `shared/Models/MultiRepo.swift` (new), `shared/Models/Work.swift`, `shared/Models/WorkFacts.swift`, `shared/Models/WorkSteps.swift`, `shared/Models/MainWork.swift`, `shared/Networking/WorkCalls.swift`, `shared/Networking/MultiRepoCalls.swift` (new), `shared/Design/Copy.swift`, `tests/Tests/SharedTests/MultiRepoTests.swift` (new) | Kindly decodes `Work.repos`, `RepoChanges`, `ProjectRepo`, and older-helper omission; routes `.undoMerge` and `.pushAll` in `WorkSteps.place(of:in:)` to confirm sheets calling dedicated endpoints; implements weakest-wins sorting, 200-repo folding, duplicate-basename disambiguation, commit-message map, and `Undo merge` eligibility without UI | `tests/Tests/SharedTests/MultiRepoTests.swift` |
| 8 | Mac multi-repo Changes, Checks, Main, and Project UI | m6-7, p2-5, s4-9 | `mac/Hypergravity/Views/MultiRepoViews.swift` (new), `mac/Hypergravity/Views/SidePanel.swift`, `mac/Hypergravity/Views/GitBox.swift`, `mac/Hypergravity/Views/ProjectView.swift`, `mac/Hypergravity/Views/ConversationView.swift`, `mac/Tests/ModelTests.swift` | Single-repo screens stay unchanged; multi-repo projects show grouped Changes with one commit box per dirty repo, confirm sheets for `Merge into main`, `Open pull requests`, and `Undo merge`, per-repo Checks and Main proof, and editable Project Repositories list. By hand: commit, merge, and undo across two repositories in the Mac window. | `mac/Tests/ModelTests.swift` |
| 9 | iPhone multi-repo Changes, Checks, Main, and Project UI | m6-7, p2-6, s4-10 | `ios/Hypergravity/Views/MultiRepoScreens.swift` (new), `ios/Hypergravity/Views/ChangesScreens.swift`, `ios/Hypergravity/Views/CommitScreen.swift`, `ios/Hypergravity/Views/WorkScreen.swift`, `ios/Hypergravity/Views/ProjectScreen.swift`, `ios/Hypergravity/Views/ChatScreen.swift` | Single-repo screens stay unchanged; multi-repo sessions show grouped Changes and commit fields, `Merge into main` and `Undo merge` confirm sheets, per-repo proof and PR links, read-only Mac-only repo settings, and relay parity. By hand: review grouped changes and merge confirm sheets on an iPhone. | `tests/Tests/SharedTests/MultiRepoTests.swift` |

## 8. What is left out on purpose, and what is not certain

**Left out on purpose:**
- **Automatic cross-repository clash resolution or auto-push**: clashes across repositories keep the person in control, and pushes/PRs always stay explicit per step.
- **Reverting remote pushes automatically**: Git forbids safe remote rollback without force-pushing; partial push failures always report exact state and leave already-pushed remotes untouched.
- **Cross-repository `s4` batch merge (`Merge all` mixing multi-repo sessions)**: `s4` `merge_batches` handles multiple single-repo sessions; multi-repo sessions merge individually via `WorkMultiLander` until batch ordering across overlapping repo sets is proven.
- **GitLab, Forgejo, and Gitea cross-linked PRs**: GitHub (`gh`) ships first in `m6-5`; extend to `glab` and `tea` after `s4-4` stabilizes their CLI JSON formats.
- **Editing read-only / foreign repositories inside Hypergravity**: never creates writable symlinks or worktrees to someone else’s repository.
- **`t3.json` setup scripts, preview actions, `clonefile` copy acceleration, and package-cache disk cleanup**: separate Step 6 items in `capabilities.md` section 6, outside `m6`.

**Expected from sibling Step 6 to 8 contracts (written alongside this file):**
- `terminal.md` (`t6`): `m6-2` calls `copy_setup.run_after_make` (`t6-1c`) per child repository copy; start Terminal at `<copy_root>` and let the person jump between child repository folders (`api`, `app`, `web`).
- `preview.md` (`v6`): `m6-6a` attaches optional `repo_id` alongside `project` and `session` on `Program` in `GET /api/running`.
- `documents.md` (`d6`): view and edit documents inside a `plain` non-Git child folder without showing Git errors or blocking merges.
- `rules.md` (`r7`): read `AGENTS.md` from both `<copy_root>` and each child repository, writing learned rules to the repository they came from.
- `night.md` (`g7`): run unattended tasks over a multi-repo copy using the same all-or-none preparation, never merging or pushing overnight.
- `speaking.md` (`a8`) and `glance.md` (`g8`): read the single weakest `work.state` and `work.line` so Lock Screen and widgets stay uncluttered.
- `places.md` (`p8`): owns `rights.py` (`p8-1`), and transfers or remaps every `ProjectRepo` entry when moving a session to another machine, blocking partial moves.
- `moving-in.md` (`i8`): match imported multi-folder conversations to a wrapper project when the same repositories exist on disk, and wrap `Copy.swift`/`words.py` last (`i8-2a..2g`).

**Not certain:**
- **Cross-repository checks**: `engine.md` runs each check inside a throwaway clone of one Git repository; if `api` tests read `../web/dist` directly during a check, running against only `api`’s clone misses sibling edits. Verify whether a full `<copy_root>` check clone is needed after real-world testing.
- **Rollback via `revert_moved` when target worktree has ignored build outputs**: `_move_to` checks `--no-overwrite-ignore`, and `revert_moved` restores only persisted tracked paths after verifying post-merge blobs and modes; confirm on `test_torture_landing.py` with full-disk, mid-write crash, and concurrent edit failures across 3 repositories.
- **Submodule target branch default**: `m6-2` requires branch tracking on opt-in (defaulting to the branch in `.gitmodules`); verify real projects where `.gitmodules` omits `branch` and the superproject pins detached SHAs.
- **Large wrapper folders (200 repositories)**: `watch` across 200 originals plus 200 copies (400 folders) needs a real macOS FSEvents descriptor check to verify latency and file-descriptor limits.
- **Linked PR body edits under concurrent human edits**: updating PR bodies with `gh pr edit --body-file -` could race if someone edited the description seconds earlier; fetch the live body immediately before appending `Related pull requests` and skip if the block already exists.
