# The project page

The contract between `engine/`, `server/hypergravity_server/`, `shared/`, `mac/`, `ios/`, and `hyg` for the project page in step 2. Everything here reuses `shared/Design/`, `shared/Models/`, `shared/Networking/`, `work_projects.py`, and `EngineKit/SavedStates.swift`.

## 1. What it is for

The project page puts one codebase folder in one view: what is heading into its main branch, what is sitting around unfinished or uncleaned, what programs are running there, which checks count, and which manual checkpoints exist. It answers in two seconds whether anything is missing from main, what is ready to merge, and what needs cleanup across every session and external Git tool in that folder. Because it reads from the same engine as Deckel, it shows work from Hypergravity sessions alongside branches, stashes, and running servers started elsewhere.

What a person can do here that they cannot do today:
- See every branch, copy, stash, and dropped commit in one picture, with missing lines pulled out first.
- Merge ready sessions in the project from one screen, and remove landed Hypergravity copies directly.
- See running servers and runaway or orphaned programs in the project, open local ports or root HTML pages in the browser on Mac, and stop or force-stop them.
- Choose project checks, toggle running checks after every change, switch between merge and pull request, and revoke always-allowed commands without opening a session.
- Start Git in a folder that has none, and save or restore manual project checkpoints in full or by single file without touching secret files.

## 2. What one sees

### Mac (1,100 pt wide)

Sidebar is 269 pt (`WindowSpace`), separated by a 1 pt `HG.rule`. The project column takes 830 pt (content centered to 720 pt max, or split with a 420 pt right detail panel when inspecting a piece or checkpoint).

```text
+---------------------------+-----------------------------------------------------------------+
|                       [=] | harbor-api  ~/Developer/harbor-api                   New session |
| Hypergravity          (+) |-----------------------------------------------------------------|
|                           |                                                                 |
|  (O) This Mac             |   3 items not in main yet, 1 with missing lines                 |
|      Qwen3 32B            |   4 items reached main this week                                |
|      22.4 of 48 GB free   |                                                                 |
|                           |   [ Show missing lines ]                                        |
|  Projects                 |                                                                 |
|  > harbor-api             |   main                                                          |
|    fieldnotes             |    |                                                            |
|                           |    +--(@) Billing webhook                                 14:12 |
|  NEEDS YOU                |    |      6 lines missing                                       |
|  * Billing webhook   14m  |    |      ----------------------------------------------------  |
|    6 lines missing...     |    +..(o) Rate limits                                      2:05 |
|                           |    |      2 commits, 1 uncommitted file                         |
|  READY                    |    |      Clashes with Router cleanup: router.py                |
|  o Rate limits       2:05 |    |      ----------------------------------------------------  |
|    34 checks passed       |    +--o   Router cleanup                                   1:40 |
|                           |    |      1 commit, not merged                                  |
|  WORKING                  |    |      ----------------------------------------------------  |
|  ~ Import CSV        0:48 |    *      Retry backoff                                  11:20  |
|    Writing csv.py         |    |      In main                                               |
|                           |    |                                                            |
|  DONE                     |   TO CLEAN UP                                                   |
|  o Retry backoff    11:20 |   Retry backoff                                    Remove copy  |
|    All 42 lines in main   |   In main                                                       |
|                           |   Stash on main                                                 |
|                           |   Only in stash                                                 |
|                           |                                                                 |
|                           |   RUNNING                                                       |
|                           |   vite  port 5173, 18m                             Open   Stop  |
|                           |   npm run dev                                                   |
|                           |                                                                 |
|                           |   CHECKS                                                        |
|                           |   * pytest                        34 passed    12 s           |
|                           |   Run checks after every change                      [ ON ]   |
|                           |   Choose checks, 2 more available                               |
|                           |                                                                 |
|                           |   CHECKPOINTS                                 Save checkpoint   |
|                           |   Before refactor                  main, 4 files   Today 1:15   |
|                           |                                                                 |
|                           |   PREFERENCES                                                   |
|                           |   (*) Merge into main                                           |
|                           |   ( ) Open pull request                                         |
|                           |   Always allowed: `npm test`                           Remove   |
|---------------------------|                                                                 |
| Search    Phone connected |                                                                 |
+---------------------------+-----------------------------------------------------------------+
```

### iPhone (393 pt wide)

Single scrollable column (`ScreenWidth.column` max 640 pt, 20 pt side padding). Detail views for a piece or checkpoint push onto `Navigator`.

```text
+---------------------------------------+
| <  harbor-api                     New |
|---------------------------------------|
| 3 items not in main yet, 1 with       |
| missing lines                         |
| 4 items reached main this week        |
|                                       |
| [         Show missing lines        ] |
|                                       |
| main                                  |
|  |                                    |
|  +--(@) Billing webhook         14:12 |
|  |      6 lines missing               |
|  |      ----------------------------- |
|  +..(o) Rate limits              2:05 |
|  |      2 commits, 1 uncommitted file |
|  |      Clashes with Router cleanup:  |
|  |      router.py                     |
|  |      ----------------------------- |
|  *      Retry backoff           11:20 |
|  |      In main                       |
|                                       |
| TO CLEAN UP                           |
| Retry backoff                         |
| In main                   Remove copy |
|                                       |
| RUNNING                               |
| vite                                  |
| port 5173, 18m                   Stop |
|                                       |
| CHECKS                                |
| * pytest                34 passed 12s |
| Run checks after every change   [ ON ]|
| Choose checks, 2 more available       |
|                                       |
| CHECKPOINTS           Save checkpoint |
| Before refactor                       |
| main, 4 files              Today 1:15 |
|                                       |
| PREFERENCES                           |
| (*) Merge into main                   |
| ( ) Open pull request                 |
| Always allowed: `npm test`     Remove |
+---------------------------------------+
```

### How one gets there

- **From the list**: Mac `Sidebar` shows a quiet `Projects` group below `MacLines` listing up to 4 projects from `GET /api/projects` (plus `Show all N`; clicking opens `WindowModel.Place.project(path)`), `SearchPanel` (`⌘K`) matches projects alongside sessions, and `⌥⌘P` (`AppCommand.project`) opens the active session’s project or newest project. iPhone `HomeScreen` shows one quiet `LinkRowLabel` (`Projects`) below `MacHero`: 1 project opens `.project(path)` directly, 2+ opens `.projects` (`ProjectsScreen`).
- **From a session**: Clicking or tapping the project name in `ConversationView` header (Mac) or `ChatScreen` header (iOS) opens that session’s project page; `SessionMenu` on Mac adds `Open project`.
- **From the command line**: `hyg project [FOLDER]` prints the picture in Terminal as today. `hyg project --open [FOLDER]` opens that project page in the Mac app via `hypergravity://project?path=<encoded>`. `hyg project init`, `hyg project checkpoints`, `hyg project save [LABEL]`, and `hyg project restore <ID> [--file PATH]` mirror the new project actions.

### Exact specification of the main-branch picture (`ProjectGraph` and `ProjectGraphView`)

`ProjectPicture.target` (the real branch name, e.g. `main`) is drawn as a vertical spine on the left so every item has room for full text at 393 pt and 1,100 pt without horizontal scrolling.

- **Measures**: Left track is `44 pt` wide with a `12 pt` gap to text (`393 - 40 - 44 - 12 = 297 pt` text width on iPhone). Spine center sits at `x = 12 pt` (`2 pt` stroke); branch node center at `x = 34 pt` (`10 pt` diameter). Row min height is `48 pt` Mac / `56 pt` iOS (`8 pt` vertical padding). A `1 pt` `Rule` divides text rows only and never crosses the `44 pt` track.
- **Lines and colors (`HG`)**: Target name sits above the spine at `x = 12 pt` in `Sized.mono`, `HG.muted`. Spine is `HG.muted` from the top cap to the newest landed dot and `HG.rule` below it. Unmerged or lost pieces join the spine with a `1.5 pt` curved arm (`6 pt` quadratic bend curving up into the spine).
- **Filled dot (in `main`)**: Every piece with `stage == "landed"` (including freshly landed copies where `lies_around == true`). `10 pt` filled circle on the spine (`x = 12 pt`): `HG.ink` if landed within 24 h or matching `last_merge`, `HG.muted` otherwise. No side arm.
- **Open ring (still out)**: `stage == "committed"` or `"working"` with `lies_around == false`. `10 pt` circle at `x = 34 pt`, `HG.background` fill, `1.75 pt` stroke:
  - Clean: solid arm and ring in `HG.accent` (`committed`) or `HG.ink` (`working`).
  - Clashes with `target` (`main_clash` non-empty): solid `HG.bad` arm and ring, plus `Copy.Project.clashesWith(target, files)` in `HG.bad` below `note`.
  - Clashes with another open piece (`clash != nil`, `main_clash` empty): dashed `[3, 3]` `HG.ink` arm and `HG.ink` ring with a `4 pt` `HG.muted` center dot (distinct by shape on all color presets, since `HG.accent == HG.accentText` on default presets), plus `Copy.Project.clashesWith(clash.title, files)` in `HG.muted` below `note`.
- **Red (lost)**: Every piece with `stage == "lost"` regardless of `lies_around` (including dropped commits, stashes, or saved states with missing lines). `10 pt` filled `HG.bad` dot inside a `14 pt` concentric `1.25 pt` `HG.bad` halo ring at `x = 34 pt`, on a `1.5 pt` `HG.bad` arm.
- **Unclear**: `stage == "unclear"` (`lies_around == false`). `10 pt` broken ring (`1.75 pt` `HG.muted`, matching `StatusMark.unfinished`) on the spine (`x = 12 pt`).
- **Counts (1, 5, 40, 200 pieces)**: The graph shows all `stage == "lost"`, all `stage == "landed"`, and open/unclear pieces with `lies_around == false`. `To clean up` below the graph shows `lies_around == true` and `stage != "lost"` (so freshly landed copies appear both on the `main` spine and in `To clean up`).
  - `1` piece: spine plus 1 row, height hugs content.
  - `5` pieces: all 5 rows drawn in helper order (`lost`, open, `landed` newest first).
  - `40` pieces: all `lost` and open shown; `In main` folds after 5 behind `Show all N` (`Copy.List.all`), drawn in `LazyVStack` with continuous spine segments; `To clean up` folds after 5.
  - `200` pieces: engine caps `landed` at 100 and reports overflow in `more_landed`. UI folds `lost` after 20, open after 10 when > 15, `To clean up` after 5, `In main` after 5 (with `and M older in <branch>` when `more_landed > 0`), and shows `Filter items` above the picture when total graph pieces > 12.
- **VoiceOver and large text**: Canvas paths are `.accessibilityHidden(true)`. Container label is `"Work heading to <target> in <name>"`, value `headline`. Each row is one button: label `"<title>, <stage in words>"`, value `"<note>, <clash if any>, <time if landed>"`, hint `"Shows details"`. At `DynamicTypeSize.isAccessibilitySize`, trailing time wraps under `note`.

### Parts from top to bottom

The look stays near black (`HG.background`), serif (`.brand`) for `"Hypergravity"` in the sidebar only, `HG.accent` for the single filled button and clean committed rings, thin `Rule` dividers instead of cards or boxes, and no badges, decorative icons, or emoji. Shared views in `shared/Project/` use only `shared/Design/` and `shared/Transcript/` primitives (`SectionLabel`, `.switchLook()`, `ChoiceRow`, `WorkLine`, `WorkHead`, `Rule`), never Mac-only `MacParts` types.

| Part | Shows | Data (route and field) | `shared/Design` / shared view |
| --- | --- | --- | --- |
| Bar | Project name, short path (Mac), quiet `New session` | `GET /api/project` (`name`, `path`) | `TopBar` (Mac), `ScreenHead` (iOS), `.plainButton()` |
| Headline | One sentence (`headline`), weekly count (`detail`), `OrbitRing` if `is_looking` | `GET /api/project` (`headline`, `detail`, `is_looking`) | `WorkHead`, `OrbitRing` |
| One main button | At most one filled button, always here: `Start Git` (no Git), `Show missing lines` (if any `lost`), `Merge into <branch>` / `Merge N ready` (sessions with `work.state == .ready` and `work.next?.action == .land`), else omitted | `GET /api/project` (`has_git`, `pieces`, `target`) + session `work` | `.mainButton(isFilled: true)` (`PillButtonStyle` / `MacPillStyle`) |
| Main-branch picture | `target` spine, lost, open, and landed pieces; hidden if `has_git == false` or no commits | `GET /api/project` (`target`, `pieces`, `more_landed`, `last_merge`, `is_complete`) | `ProjectGraphView`, `Rule`, `.plainButton()` |
| To clean up | `lies_around == true` and `stage != "lost"`; quiet `Remove copy` only for landed Hypergravity copies (`session != nil`); hidden if empty or no Git | `GET /api/project` (`pieces`) | `SectionLabel`, `WorkLine`, `.plainButton()` |
| Running | Running programs with ports, PID, age, `note` in `HG.bad` when runaway/orphaned; Mac adds quiet `Open` for ports and root `web_pages` (`index.html`); both show `Stop` / `Force stop` | `GET /api/project` (`programs`, `web_pages`), `GET /api/running` | `SectionLabel`, `WorkLine`, `.plainButton()` |
| Checks | Chosen checks and last result, `Run checks after every change` toggle, quiet `Choose checks` picker + custom command; hidden if `has_git == false` (engine checks require Git) | `GET /api/project` (`checks`, `checks_by_itself`), `PATCH /api/project` | `SectionLabel`, `WorkLine`, `Toggle` + `.switchLook()`, `ChoiceRow` |
| Checkpoints | Manual and pre-restore snapshots with `Save checkpoint`; tap to preview and restore all or single files; hidden if `has_git == false` or helper returns 404 | `GET/POST /api/project/checkpoints`, `.../preview`, `.../restore` | `SectionLabel`, `WorkLine`, `ChoiceRow`, `WorkPage`, `WorkButtons` |
| Preferences | `Merge into <branch>` / `Open pull request` (when `takes_requests == true`) and `Always allowed` commands with quiet `Remove` | `GET /api/project` (`lands_by`, `takes_requests`, `always_allowed`), `PATCH /api/project` | `SectionLabel`, `ChoiceRow`, `WorkLine`, `.plainButton()` |

**Piece detail** (Mac side panel via `WindowModel.projectSide`, or iOS push screen): loads `GET /api/project/piece?path=&id=` via extended `WorkPiece` (`WorkCalls.swift`), reuses `LostLines` (made internal in `MainView.swift`), commits, clash files, `Open session`, `Merge into <branch>` (when `work.state == .ready` and `work.next?.action == .land`), `Remove copy` (landed session copy), and Mac `Show in Finder` / `Open Terminal`.

**Checkpoints vs today’s `restore`**: Today’s `GET/POST /api/sessions/{id}/restore` (`git_api.py`) reverts one session’s whole worktree to before a message using `refs/hypergravity/{session}/{message}`. Project checkpoints wrap `EngineKit/SavedStates.swift`, creating named manual snapshots in the project folder with single-file or full restore and scoped one-tap undo, while excluding all secret files (`looks_secret` patterns from `files/hiding.py`) and never copying `.env` / `.env.local` to `Vault/`.

## 3. Every state

| State | What is shown | Button |
| --- | --- | --- |
| Nothing there yet | No Git: `No Git in this folder`, running programs, and root `web_pages` on Mac (no Git terms, no Checks/Checkpoints). No commits: `No commits yet`. Nothing open: `Everything is in <branch>` + weekly line. | `Start Git` (no Git, when helper supports it); `New session` in bar otherwise |
| Still looking | First scan: `Scanning project` with `OrbitRing`, polls every 1.5 s until `is_looking == false`. Refresh: cached picture stays visible with quiet `Scanning project` and `OrbitRing`. | None on first scan; normal buttons stay active on cached refresh |
| Helper not reachable | Mac: `HelperNotice` banner above read-only last-known picture (or empty notice). iPhone: `OutOfReach(issue:)` when uncached; when cached, offline `NoticeLine` + timestamp above read-only rows. | `Try again` (iPhone adds `Connection`, or `Pair again` if `isFixedByPairing`) |
| One piece | Spine with `target` label and 1 row, tight height, no filter box, no fold button. | Main button if lost or ready to merge; else `New session` in bar |
| Many (200 pieces) | `Filter items` field above spine; lost folded after 20, open after 10, `To clean up` after 5, `In main` after 5 with `Show all N` and `and M older in <branch>` footer. | Same main button; `Show all N` / `Show fewer` per group |
| An error | Folder gone (404), forbidden (403), Git/engine error (409), or timeout: `WorkProblem` in `HG.bad` stating what failed, that files are unchanged, and next step. | `Try again` (or `Back` if folder no longer exists) |
| Very long name | Folder/branch names truncate middle in bar (`lineLimit(1)`) and wrap in `WorkHead`; piece titles wrap up to 2 lines in the `297 pt`+ text column without moving the spine. | Unchanged; buttons keep full label |
| Large text | `DynamicTypeSize.isAccessibilitySize`: header stacks path under name, timestamps and row actions stack below `note`, `WorkButtons` stacks vertically, min tap target stays 44 pt. | Unchanged; full-width stacked pill on iPhone |
| Phone not on same network | Over relay or Tailscale: full project page works; local `Running` ports show as text with no broken `localhost` open button. On LAN-only pairing away from home: `OfflineHome` / offline notice (`needsLocalNetwork`). | `Stop` on running programs (no `Open`); `Try again` / `Connection` if unreachable |

## 4. What each tap, click, and key does

Nothing is started, removed, committed, or sent without an explicit press. Destructive or mutating steps confirm first or create a scoped undo snapshot.

| Trigger (Mac / iPhone) | Action | While under way | On failure |
| --- | --- | --- | --- |
| Click `Projects` row, project name in session header, or `⌥⌘P` (Mac) | Opens project page (`GET /api/project`, `GET /api/project/checkpoints`) | Cached picture if any, else `Scanning project` | `WorkProblem` + `Try again` |
| `⌘K` (Mac) | Opens `SearchPanel` matching sessions and projects; `Return` opens selected | Instant local filter | None |
| Tap/click any piece row | Opens piece detail (`GET /api/project/piece`) in Mac side panel (`Esc` closes) or iOS push screen | `OrbitRing` + `Loading details` | `WorkProblem` + `Try again` |
| Press `Show missing lines` | Opens piece detail for the first `lost` piece | Same as piece tap | Same as piece tap |
| Press `Merge into <branch>` or `Merge N ready` | Sends `POST /api/sessions/{id}/do` (`{"do": "land", "why": work.why}`) only for sessions with `work.state == .ready` and `work.next?.action == .land`. `ProjectWork` tracks queued IDs against live session updates until every `work.landing` clears (`WorkLander` queues them one at a time; clashes stop in `Needs you`). | Button stays disabled (`Merging`) until all queued `work.landing` clear; refreshes project as each finishes | Any session finishing in `Needs you` (or HTTP 409) shows inline in `WorkProblem` with title and `work.line`; already-merged ones stay merged |
| Press `Remove copy` (landed session copy) | Calls `POST /api/sessions/{id}/clean-up` | Button disables (`Removing`) | `WorkProblem` with helper `detail`; copy untouched |
| Press `Open` on port or `web_pages` entry (Mac) | Opens `http://127.0.0.1:<port>` or `file://.../<page>` via `Outside.open` | Immediate browser handoff | Quiet notice if open fails |
| Press `Stop` on running program | Calls `POST /api/running/stop` (`force: false`). If `has_ended == false`, switches to `Force stop` (`force: true`, requires second press) | Button disables (`Stopping`) | Shows `Stopped.line` or `WorkProblem` |
| Toggle checks switch, save `Choose checks`, switch `lands_by`, or `Remove` allowed command | Calls `PATCH /api/project` with the single changed field | Optimistic toggle/disabled row (`Saving` / `Removing`) | Reverts local state + `WorkProblem` |
| Press `Start Git` (no-Git folder) | Inline confirmation (`Start Git in <name>?`, no commit created), then `POST /api/project/init` | Button reads `Starting Git`, disabled | Folder unchanged; `WorkProblem` |
| Tap `Save checkpoint` | Inline optional label field + `Save` calling `POST /api/project/checkpoints` | Button reads `Saving`, disabled | `WorkProblem`; no partial state |
| Tap checkpoint row | Opens restore panel/sheet, runs `POST .../preview` (`files: null`). Unticking every file disables `Restore files`. Pressing `Restore files` runs `POST .../restore` (`files: null` or selected subset); reports `moved_aside` if non-empty. One-tap `Undo` runs `POST .../checkpoints/{before.id}/restore` with `{"files": restored.files + restored.moved_aside, "is_undo": true}` (reverts only changed/quarantined paths, keeping newer edits elsewhere). | Preview: `Checking files`; restore/undo: `Restoring files`, controls disabled | Refuses 409 if agent, `WorkLander`, or Git merge runs in folder; `WorkProblem`, files untouched |

**Tap-count check against `docs/plan/README.md`**: See what needs me = 0 taps; know whether it works = 0 taps; stop a running program = 1 tap; see what changed in a piece = 1 tap; merge ready session(s) = 1 tap (cap 2); restore checkpoint = 2 taps (cap 2); undo restore = 1 tap.

## 5. Data

### Existing routes and fields used today

- `GET /api/projects` -> `projects`: `[{path, name, needs_you, ready, working, done, updated_at}]`
- `GET /api/project?path=` -> `ProjectPicture` (add optional `web_pages: list[str] = []` for shallow root `.html` files, `index.html` first; add optional `main_clash: list[str] = []` on `Piece` from `WorkKeeper` `record.facts.clash`)
- `PATCH /api/project?path=` -> `ProjectChange` (`checks`, `checks_by_itself`, `lands_by`, `no_longer_allowed`) -> `ProjectPicture`
- `GET /api/project/piece?path=&id=` -> `PieceInFull` (extend existing `WorkPiece` in `WorkCalls.swift` with all 14 fields instead of duplicating it)
- `GET /api/running`, `POST /api/running/stop` (`pid`, `started_at`, `force`) -> `Stopped`; `POST /api/sessions/{id}/do`; `POST /api/sessions/{id}/clean-up`

### What the engine and helper still lack

1. **Engine secret safety and undo (`SavedStates.swift`, `Question.swift`, `CheckpointService.swift`, `WorktreeSnapshot.swift`)**:
   - `SavedStates.swift` passes `ignoredPatterns: []` to `capture` and `backupIgnoredPatterns: []` + `isUndo: question.isUndo == true` to `restore` (`performRestore` stops hardcoding `[".env", ".env.local"]` when `backupIgnoredPatterns` is empty).
   - `WorktreeSnapshotter.snapshot` and `CheckpointService` preview/restore skip secret paths matching `files/hiding.py` (`looks_secret`: `.env*` excluding example/sample/template/dist/defaults/schema, `*.env`, SSH keys, `*.pem`/`*.p12`/`*.pfx`/`*.key`/`*.keystore`/`*.jks`/`*.kdbx`, `.netrc`/`.npmrc`/`.pypirc`/`.git-credentials`, `credentials(.json)`, `secret(s).(json|ya?ml|toml)`). Secret files never enter `Vault/`, `Quarantine/`, `refs/oovra/cp/*`, or `refs/deckel/checkpoints/*`, and stay untouched on restore.
2. **Start Git**: `POST /api/project/init?path=<abs_dir>` (empty `{}`). Refuses `403` (`words.CANNOT_INIT_HERE`) if `Path.home().is_relative_to(resolved)` (protects `~` and `/`), refuses `409` (`words.ALREADY_HAS_GIT`) if already Git. Runs `git init` (`main` if `init.defaultBranch` unset) with no commit, invalidates `WorkProjects._seen`, calls `keeper.refresh_project(root)` (updates `record.project = root`, runs `look_soon`, and refreshes `_watch` for sessions inside `root`), and returns `ProjectPicture`.
3. **Checkpoints routes**:
   - `GET /api/project/checkpoints?path=` -> wraps engine `saved`.
   - `POST /api/project/checkpoints?path=` body `{"label": str | null}` (max 120 chars) -> wraps engine `save`.
   - `POST /api/project/checkpoints/{id}/preview?path=` body `{"files": list[str] | null}` (`files` empty `[]` -> `422`, max 2,000 relative paths) -> wraps engine `look_back`.
   - `POST /api/project/checkpoints/{id}/restore?path=` body `{"files": list[str] | null, "is_undo": bool = false}` (`files` empty `[]` -> `422`) -> wraps engine `go_back`. Refuses `409` if any running session has canonical `workspace_path` equal to or inside `root`, if `lander.is_busy(root)` is true, or if `await git_merge.is_merging(root)` is true. Calls `keeper.look_soon` for sessions in `root`.

```json
// GET /api/project/checkpoints?path=/Users/me/harbor-api
{"checkpoints": [{"id": "8F2A...", "title": "Before refactor", "kind": "by_hand",
  "at": "2026-12-25T13:15:00Z", "branch": "main", "tree": "a1b2c3", "files": 4}]}
// POST /api/project/checkpoints/8F2A.../preview?path=...  body: {"files": ["router.py"]}
{"changes": [{"path": "router.py", "kind": "changed"}], "branch_moved": false}
// POST /api/project/checkpoints/8F2A.../restore?path=...  body: {"files": ["router.py"], "is_undo": false}
{"files": ["router.py"], "moved_aside": ["draft.txt"], "moved_to": ".../Quarantine/...",
 "before": {"id": "9C1D...", "title": "Before restore", "kind": "before",
  "at": "2026-12-25T14:20:00Z", "branch": "main", "tree": "d4e5f6", "files": 1}}
```

### Access control and older helper compatibility

- **Who may call**: `_folder` in `work_api.py` (used by `/api/project*` routes, not `/api/running*`, which takes no `path` and already scopes via `WorkProjects._folders(None)`) first resolves `root = await project_of(str(folder))` so copy-mode session paths resolve cleanly. For paired phones (non-Mac per `is_this_mac`), `_folder` allows access ONLY if `os.path.realpath(root)` is in `{state.work.project_of(s) for s in await state.db.list_sessions()}` (never `default_workspace`), returning `403` `words.NO_KNOWN_PROJECT` otherwise. Only this Mac may open or initialize arbitrary local folders.
- **Older helper**: Pre-step-1 helper (`404` on `/api/project` or `/api/projects`): iPhone shows `Copy.Project.updateMac`. Step-1 helper (`200` on `/api/project`, `404` on `/api/project/init` or `/api/project/checkpoints*`): core page works; `Start Git` and `Checkpoints` stay hidden; new optional fields (`web_pages`, `main_clash`) default to `[]` via `kindly(_:)`.

## 6. Words

All new texts are drafts (`# words: draft` in `server/hypergravity_server/words.py`, `// words: draft` in `shared/Design/Copy.swift` under `Copy.Project`). Existing headlines, notes, and stop sentences come from `words.py`.

| Place / key | Draft text | Max |
| --- | --- | --- |
| `Copy.Project.name` / `openProject` / `newSession` | `Projects` / `Open project` / `New session` | 20 |
| `Copy.Project.mergeReady(_ n:)` / `merging` | `Merge \(n) ready` / `Merging` | 18 |
| `Copy.Project.startGit` / `startingGit` | `Start Git` / `Starting Git` | 16 |
| `Copy.Project.startGitTitle(_ name:)` / `startGitNote` | `Start Git in \(name)?` / `Creates an empty Git repository here. No files are changed or committed.` | 120 |
| `Copy.Project.toCleanUp` / `running` / `checkpoints` / `preferences` | `To clean up` / `Running` / `Checkpoints` / `Preferences` | 20 |
| `Copy.Project.filterPlaceholder` / `moreInMain(_ n:, _ branch:)` | `Filter items` / `and \(n) older in \(branch)` | 40 |
| `Copy.Project.clashesWith(_ title:, _ files:)` | `Clashes with \(title): \(files)` | 80 |
| `Copy.Project.removeCopy` / `removing` / `openInBrowser` | `Remove copy` / `Removing` / `Open` | 16 |
| `Copy.Project.forceStop` / `stopping` / `openSession` | `Force stop` / `Stopping` / `Open session` | 16 |
| `Copy.Project.saveCheckpoint` / `saving` / `checkpointLabel` | `Save checkpoint` / `Saving` / `Optional name` | 24 |
| `Copy.Project.noCheckpoints` | `No checkpoints saved yet. Save one before a risky change.` | 90 |
| `Copy.Project.restoreTitle` / `restoreButton` | `Restore files?` / `Restore files` | 20 |
| `Copy.Project.restoreSelected(_ n:)` | `Restore \(n) files` (`Restore 1 file` for 1) | 22 |
| `Copy.Project.branchMovedNote` | `Commits stay as they are. Only the selected files change.` | 90 |
| `Copy.Project.restoredNote` | `Files restored. A safety checkpoint was saved first.` | 90 |
| `Copy.Project.movedAside(_ n:, _ folder:)` | `Moved \(n) new files to \(folder).` (`Moved 1 new file to \(folder).` for 1) | 100 |
| `Copy.Project.landsByMerge(_ branch:)` / `landsByPR` | `Merge into \(branch)` / `Open pull request` | 24 |
| `Copy.Project.alwaysAllowed` / `removeAllowed` | `Always allowed` / `Remove` | 20 |
| `Copy.Project.updateMac` | `Update Hypergravity on your Mac to view projects.` | 80 |
| `words.ALREADY_HAS_GIT` / `CANNOT_INIT_HERE` | `This folder already uses Git.` / `Can’t start Git in this folder.` | 60 |
| `words.PROJECT_BUSY` / `MERGE_IN_PROGRESS` | `An agent is working in this folder. Stop it first.` / `A merge is already in progress in this folder. Wait for it to finish.` | 90 |
| `words.NO_SUCH_CHECKPOINT` | `Checkpoint not found.` | 40 |

## 7. Pieces to build

Build waves: **Wave 1** (Pieces 1a, 2) -> **Wave 2** (Pieces 1b, 3, 4) -> **Wave 3** (Pieces 5, 6, 7). Each piece stays under 600 lines with tests and touches disjoint files. `project.pbxproj` changes happen only in Pieces 5 and 6; `tests/Package.swift` picks up `shared/` files automatically.

1a. **Engine: secret-safe checkpoints and scoped undo**
   - *Done when*: `SavedStates` skips `.env` Vault cloning (`ignoredPatterns: []`, `backupIgnoredPatterns: []`), supports `is_undo`, and `WorktreeSnapshotter` + `CheckpointService` exclude all `looks_secret` paths from refs, `Vault/`, `Quarantine/`, preview, and restore.
   - *Files*: `engine/Sources/EngineKit/{SavedStates,Question}.swift`, `engine/DeckelCore/Sources/CheckpointKit/{CheckpointService,WorktreeSnapshot}.swift`.
   - *Tests (`swift test` in `engine/`)*: `engine/Tests/EngineKitTests/SavedStatesTests.swift` (new, verifying marker secrets in `.env` and `prod.env` never enter `Vault/`, `Quarantine/`, or `refs/deckel/checkpoints/*`, stay untouched after restore, and `is_undo` scopes to passed paths).
   - *Prerequisite*: none.

1b. **Helper: Git init, checkpoints, `web_pages`, `main_clash`, and phone guard**
   - *Done when*: `POST /api/project/init` (with `Path.home` guard and `keeper.refresh_project`), `/api/project/checkpoints*` (rejecting `files: []` with 422, checking canonical subpaths + `lander.is_busy` + `is_merging` for 409), `web_pages` and `main_clash` on `ProjectPicture`/`Piece`, and known-project phone guard via `project_of` work.
   - *Files*: `server/hypergravity_server/work_checkpoints.py` (new), `work_api.py`, `work_projects.py`, `work_keeper.py`, `work_landing.py`, `words.py`.
   - *Tests (`pytest` in `server/tests/`)*: `server/tests/test_project_checkpoints.py` (new, including end-to-end secret isolation, `WorkLander` 409 race guard, copy-path phone auth, and non-session `web_pages`), `server/tests/test_work_projects.py`.
   - *Prerequisite*: Piece 1a.

2. **Shared: project models, API calls, routing helper, and view-independent state**
   - *Done when*: `WorkPiece` in `WorkCalls.swift` decodes all 14 `PieceInFull` fields (reusing `fetchPiece` and `setChecksByItself`), `ProjectModels.swift` adds `ProjectRow`, `ProjectPicture`, `ProjectPiece`, `ProjectProgram`, checkpoint models, `ProjectURL`, and `ProjectEntryRoute` (1 vs many projects), `ProjectCalls.swift` handles 404 capability flags, `ProjectWork.swift` implements strict `state == .ready && next?.action == .land` selection, async `work.landing` tracking, and checkpoint file/undo state, plus `Copy.Project` drafts.
   - *Files*: `shared/Networking/WorkCalls.swift`, `shared/Networking/ProjectCalls.swift` (new), `shared/Models/ProjectModels.swift` (new), `shared/Models/ProjectWork.swift` (new), `shared/Design/Copy.swift`.
   - *Tests (`swift test` in `tests/`)*: `tests/Tests/SharedTests/ProjectTests.swift` (new).
   - *Prerequisite*: none.

3. **Shared: main-branch picture and project page views**
   - *Done when*: `ProjectGraph` keeps all `lost` and `landed` (even `lies_around == true`) on the timeline, moves `lies_around && stage != "lost"` to `To clean up`, distinguishes `main_clash` (`HG.bad`) and peer clashes (dashed `HG.ink` arm + inner dot), folds at 1/5/40/200, and builds VoiceOver labels; `ProjectGraphView` and `ProjectPageView` use only `shared/Design` primitives (`SectionLabel`, `.switchLook()`, `ChoiceRow`, `WorkLine`) and hide `Checks` and `Checkpoints` when `has_git == false`.
   - *Files*: `shared/Models/ProjectGraph.swift` (new), `shared/Project/ProjectGraphView.swift` (new), `shared/Project/ProjectPageView.swift` (new).
   - *Tests (`swift test` in `tests/`)*: `tests/Tests/SharedTests/ProjectGraphTests.swift` (new).
   - *Prerequisite*: Piece 2.

4. **Shared: piece detail and checkpoint restore views**
   - *Done when*: `LostLines` in `MainView.swift` is internal and reused by `ProjectPieceView` for commits, missing lines, clash files, and actions; `ProjectCheckpointsView` disables `Restore files` when 0 files are selected, displays `moved_aside` notes, and sends `files = restored.files + restored.moved_aside, is_undo: true` on `Undo`.
   - *Files*: `shared/Transcript/MainView.swift`, `shared/Project/ProjectPieceView.swift` (new), `shared/Project/ProjectCheckpointsView.swift` (new).
   - *Tests (`swift test` in `tests/`)*: `tests/Tests/SharedTests/ProjectCheckpointsTests.swift` (new).
   - *Prerequisite*: Piece 2.

5. **Mac app: project page, sidebar entry, side panel, shortcuts, and `hypergravity://project`**
   - *Done when*: `AppModel` loads `projects` from `GET /api/projects`, `WindowModel` adds `.project(String)` and `projectSide` included in `hasSide`, `MainWindow` renders `ProjectView` and its right detail panel, `Sidebar`/`ConversationView`/`SessionMenu`/`SearchPanel`/`⌥⌘P`/`hypergravity://project?path=` open projects, and ports plus `web_pages` open in the browser.
   - *Files*: `mac/Hypergravity/Views/ProjectView.swift` (new), `mac/Hypergravity/Views/{MainWindow,Sidebar,ConversationView,SearchPanel}.swift`, `mac/Hypergravity/Model/{AppModel,WindowModel,AppCommand}.swift`, `mac/Hypergravity/App/{Commands,MainMenu,Main,Desk}.swift`, `mac/Hypergravity/Info.plist`, `mac/Hypergravity.xcodeproj/project.pbxproj`.
   - *Tests (`swift test` in `tests/`)*: `tests/Tests/SharedTests/ProjectURLTests.swift` (new).
   - *Prerequisite*: Pieces 3, 4 (Piece 1b for live calls).

6. **iPhone app: project list and project screen**
   - *Done when*: `AppState` loads `projects`, `HomeScreen` uses `ProjectEntryRoute` (1 project -> `.project`, 2+ -> `.projects`), `ChatScreen` header opens the session’s project, `ProjectsScreen` and `ProjectScreen` wire `ProjectPageView`/`ProjectPieceView`/`ProjectCheckpointsView`, uncached offline uses `OutOfReach` while cached offline shows read-only snapshot + `NoticeLine`, and ports show without a localhost open button.
   - *Files*: `ios/Hypergravity/Views/{ProjectsScreen,ProjectScreen}.swift` (new), `ios/Hypergravity/Views/{HomeScreen,ChatScreen}.swift`, `ios/Hypergravity/App/{AppState,Navigator,HypergravityApp}.swift`, `ios/Hypergravity.xcodeproj/project.pbxproj`.
   - *Tests (`swift test` in `tests/`)*: `ProjectEntryRoute` and 404 capability degradation covered in Piece 2 `ProjectTests.swift`.
   - *Prerequisite*: Pieces 3, 4 (Piece 1b for live calls).

7. **`hyg project`: open in app, init Git, and checkpoints**
   - *Done when*: `hyg project --open [FOLDER]` opens `hypergravity://project?path=...`, `hyg project init` calls `POST /api/project/init`, and `hyg project checkpoints`, `hyg project save [LABEL]`, and `hyg project restore <ID> [--file PATH]` work with `--json` and confirmation before restore.
   - *Files*: `server/hypergravity_server/hyg/__main__.py`, `hyg/work.py`, `hyg/words.py`.
   - *Tests (`pytest` in `server/tests/`)*: `server/tests/test_hyg.py`.
   - *Prerequisite*: Piece 1b.

## 8. What is left out on purpose, and what is not certain

**Left out on purpose**
- **Merge train and automatic clash recovery**: Queuing ready sessions uses existing `POST /api/sessions/{id}/do` (`WorkLander`). A merge train that sends clashes back to agents with both goals is step 4.
- **Deleting external Git stashes, dropped commits, or non-Hypergravity copies**: Too risky without a dedicated inspection flow; show them under `To clean up` and offer Mac Finder/Terminal.
- **Rules section**: Rules belong to step 7; no empty placeholder is shown.
- **Opening Mac `localhost` servers in iPhone browser**: Forwarding ports across devices belongs to step 8 (relay); iPhone shows ports and `Stop` only.
- **Checkpoint deletion, pinning, full diffs, and `.env` restore**: Kept out to keep step 2 light; `.env` edits stay on the `.env` page and engine checkpoints never store or touch secret files.
- **Non-Git checks and silent first commit on `Start Git`**: Engine checks require Git content hashes, and `POST /api/project/init` runs `git init` only so nothing is committed without the person.
- **Sidebar list-ordering toggle ("order by project")**: Left to the step 2 list piece so the project page stays decoupled from sidebar grouping state.

**Not certain**
- **Checkpoints in non-Git folders**: `EngineKit/SavedStates.swift` requires Git today while session `restore` supports non-Git folders via `~/.hypergravity/kept/`; hiding Checkpoints until Git exists is the simpler default.
- **Live project updates vs polling**: Polling `GET /api/project` every 1.5 s while `is_looking` is true reuses today’s route with no socket changes; a `/ws/project` stream may help later if users keep the project page open continuously.
- **Main-branch clashes for non-Hypergravity branches**: Populating `Piece.main_clash` from `WorkKeeper` covers every Hypergravity session immediately; extending it to external branches without slowing project scans is open for later.
