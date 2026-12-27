# The contract for the list by state

This is the contract for the Step 2 session list in [the design notes](../contracts.md). It covers the Mac sidebar (`mac/Hypergravity/Views/Sidebar.swift`), menu bar (`MenuBarPanel.swift`, `StatusItem.swift`), iPhone first screen (`ios/Hypergravity/Views/HomeScreen.swift`), terminal (`server/hypergravity_server/hyg/commands.py`), and helper (`server/hypergravity_server/`).

## 1. What it is for

The list shows every session across Mac, iPhone, and `hyg ls` in one place, ordered by the four states with **Needs you** on top so a person knows in two seconds what waits for them. Every quick decision (allow, deny, answer, fix checks, continue, merge into main) happens in the list without opening the conversation, while rows stay still under the pointer or finger. Sessions can be grouped by project in one click, pinned, put aside until a time or until they need you, archived with undo, and found across all past messages, branches, and files.

What a person can do here that they cannot do today:
- Switch between **By state** and **By project** in one click (`Sidebar.swift`, `HomeScreen.swift`, `hyg ls --project`).
- Act in the list on both devices and in `MenuBarPanel.swift`: approve or deny, approve once for all sessions waiting on the exact same command in that project, tap `Always here`, answer questions inline, and run `Fix checks`, `Resolve clash`, `Continue`, `Try again`, `Run checks`, `Merge into main`, `Use <agent>`, `Resume at <time>`, and `Stop`.
- Pin, put aside (`Later`), archive, and undo any move or deletion for six seconds (`⌘Z` on Mac).
- Search titles, branches, pull request numbers, changed files, and all message text across 5,000 sessions in under 30 ms, including archived sessions, on both Mac (`SearchPanel.swift`) and iPhone (`SessionSearchScreen.swift`), while keeping `.env` values hidden.
- Reach any list row safely without it jumping mid-click or mid-tap when states update.

## 2. What one sees

The look stays as it is: near black (`HG.background`), Newsreader serif (`TypeStyle.brand`) for `Hypergravity` only, Geist Sans and Geist Mono everywhere else, one accent color (`HG.accent`) for the single filled button per screen, thin `Rule` dividers instead of cards or boxes, no decorative icons, no badge pills, no emoji. All status sentences and button titles come verbatim from `work.line`, `work.next`, and `work.also` (`words.py`), using `docs/voice.md` names (`Fix checks`, `Continue`, `Resolve clash`, `Merge into main`, `Allow`, `Deny`, `Always here`).

### Mac (window 1,100 pt wide; `Sidebar` 270 pt via `WindowSpace.sidebar`, main pane 830 pt)

```text
+----------------------------------+------------------------------------------------------+
|  o o o                      [|]  |  Rate limits                                   ...   |
|  Hypergravity               (+)  |  harbor-api, Claude Code, in its own copy            |
|  (O) This Mac, Qwen3 30B         |  +55 -3   34 passed   no clash   not in main         |
|      18.4 of 36 GB memory free.  |                                                      |
|  [By state]   By project         |  [ conversation ... ]                                |
|  Needs you                       |                                                      |
|  * Rate limits            2:14p  |                                                      |
|    Waiting to run `npm test`,    |                                                      |
|    harbor-api                    |                                                      |
|    Same command in Auth fix      |                                                      |
|    (Allow all 2) Deny Always here|                                                      |
|  * Importer tests         2:08p  |                                                      |
|    2 of 34 checks failed, harbor |                                                      |
|    (Fix checks)  Show checks     |                                                      |
|  * Date formats           1:52p  |                                                      |
|    Which date format to use?     |                                                      |
|    (ISO) (Day first) Other…      |                                                      |
|  Pinned                          |                                                      |
|  o Billing API            1:10p  |                                                      |
|    34 checks passed, no clash    |                                                      |
|    (Merge into main)             |                                                      |
|  Ready                           |                                                      |
|  o Auth fix               1:40p  |                                                      |
|    4 files changed, checks not   |                                                      |
|    run, harbor-api               |                                                      |
|    (Run checks)  Merge into main |                                                      |
|  Working                         |                                                      |
|  C Export CSV              1:18  |                                                      |
|    Writing importer.py, step 3   |  --------------------------------------------------  |
|    of 5                          |  o 34 checks passed, no clash   [[Merge into main]]  |
|  Done                            |  +------------------------------------------------+  |
|  v Retry backoff         11:20a  |  | Message the agent                              |  |
|    All 55 lines in main          |  +------------------------------------------------+  |
|    Show all 14                   |                                                      |
|  Later, 2     Archived, 9        |                                                      |
|  ------------------------------  |                                                      |
|  Archived "Old draft"      Undo  |  (only for 6 s after moving or deleting a session)   |
|  ------------------------------  |                                                      |
|  Search         Phone connected  |                                                      |
+----------------------------------+------------------------------------------------------+
```

In the Mac window, the main pane owns the window's single filled button (`[[...]]`), so inline primary buttons in `Sidebar` are outlined (`(...)`) to preserve Rule 2.

### iPhone (393 pt wide; `HomeScreen.swift`)

```text
+---------------------------------------+
| Hypergravity              Search  (+) |
|  ( O )  Your MacBook, Qwen3 30B       |
|         18.4 of 36 GB memory free     |
| [     By state     |   By project   ] |
| Needs you                             |
| ------------------------------------- |
| * Rate limits                 2:14 PM |
|   Waiting to run `npm test`,          |
|   harbor-api                          |
|   Same command in Auth fix            |
|   [[Allow all 2]]  Deny  Always here  |
| ------------------------------------- |
| * Importer tests              2:08 PM |
|   2 of 34 checks failed, harbor-api   |
|   (Fix checks)  Show checks           |
| ------------------------------------- |
| * Date formats                1:52 PM |
|   Which date format to use?, harbor   |
|   (ISO)  (Day first)  Other…          |
| Ready                                 |
| ------------------------------------- |
| o Billing API                 1:10 PM |
|   34 checks passed, no clash, harbor  |
|   Merges 2 new commits from main first|
|   (Merge into main)                   |
| Working                               |
| ------------------------------------- |
| C Export CSV                     1:18 |
|   Writing importer.py, step 3 of 5    |
|   Stop                                |
| Done                                  |
| ------------------------------------- |
| v Retry backoff              11:20 AM |
|   All 55 lines in main                |
|   Show all 14                         |
| Later, 2    Archived, 9               |
| ------------------------------------- |
| Archived "Old draft"             Undo |
+---------------------------------------+
```

On iPhone, the first actionable row on screen holds the one filled accent button (`[[...]]`), and all lower primary buttons are outlined (`(...)`). Question options are always outlined so no answer looks pre-chosen.

### Parts from top to bottom

| Part | Shows | Value source (route and field) | `shared/Design` part |
|---|---|---|---|
| Header | `Hypergravity`, `NewButton` on the Mac (the iPhone has its box at the foot of the list), iPhone `Search` | Static (`MacWords.kind` when empty on iPhone) | `TypeStyle.brand`, `QuietButtonStyle` |
| This Mac | Memory ring, loaded model, free memory | `GET /api/status` (`memory_*`, `loaded_models`, `model`), `GET /api/models/loading` | `MemoryHole`/`LoadingHole`/`QuietHole` (`MemoryRing.swift`), `TypeStyle.macBar`/`.name` |
| Order toggle | `By state` / `By project` | Local `Preferences.listOrder` / `UserDefaults` | `SegmentRow` (`Rows.swift`), compact variant on Mac |
| Order paused line | `N updates, Reorder` (only when frozen and order differs) | `ListFreeze.pendingCount` | `MacQuietStyle` / `QuietButtonStyle` |
| Group heading | State name (`Needs you`, `Ready`, `Working`, `Done`), `Pinned`, or project name + count | `SessionGroups` from `GET /api/sessions` (`work.state`, `pinned`, `project_path`) | `MacLabel` (`MacParts.swift`) / `SectionLabel` (`Rows.swift`) |
| Session row | `StatusMark`, title, `SessionTime`/`RunningClock`, `SessionReason`, optional `work.next.note` or `same_in_project` note | `GET /api/sessions` (`SessionSummary`, `work.*`), `GET /api/pending` (`approvals`, `questions`, `same_in_project`) | `StatusMark` (`Marks.swift`), `SessionReason`, `Rule` (`Rows.swift`), `TypeStyle.macRow`/`.rowStrong`/`.macMonoSmall`/`.monoSmall` |
| Inline actions | Primary pill + up to 2 plain choices, or inline question options (`Other…` only when `allowCustom`), or hover/quiet `Stop` | `work.next`, `work.also`, `GET /api/pending` (`ApprovalRequest`, `UserQuestion`) | `MacPillStyle`/`MacQuietStyle` (`MacStyles.swift`), `PillButtonStyle`/`QuietButtonStyle`/`ButtonPair` (`Buttons.swift`), `Sized` |
| Row error | Problem sentence under that row's buttons | Last failed `/do`, `/approvals`, `/questions`, or `PATCH` error | `ProblemLine` / `ProblemText` (`HG.bad`) |
| Done fold | `Show all N` / `Show fewer` (after 5 in `By state`, after 3 per project in `By project`; open and pinned sessions stay visible) | `SessionGroups.Group.hidesSome` | `MacQuietStyle` / `QuietButtonStyle` |
| Later and Archived footers | `Later, N` and `Archived, N` disclosures (shown only when > 0); expanded rows show wake time (`Until 4:00 PM` / `Until it needs you`) and `Bring back` or `Unarchive` | `GET /api/sessions` (`later_until`, `archived_count`), `GET /api/sessions?archived_only=true` on expand | `MacQuietStyle` / `QuietButtonStyle`, `Rule` |
| Undo strip | Action summary + `Undo` (6 s, bottom overlay, never pushes rows) | `ListUndo` state in `shared/Models/ListFreeze.swift` | `NoteBox`-like raised strip (`HG.raised`, `Rule`), `MacQuietStyle` / `QuietButtonStyle` |
| Mac footer | `Search` (opens `SearchPanel`) and `PhoneButton` | `GET /api/devices` (`phones`) | `MacQuietStyle`, `Rule` |

**Menu bar (`StatusItem.swift`, `MenuBarPanel.swift`, 360 pt wide):** Icon stays `MenuBarMark.image(isWaiting:)` with the dot lighting only for non-snoozed, non-archived `Needs you` sessions; tooltip reads `Hypergravity, N need you` when > 0. The panel shows `model`, then up to 5 sessions in priority order (`Needs you`, then `Ready`, then `Working`; never `Done`, `Later`, or `Archived`) with the same inline actions, `ListFreeze` while hovered, and the first actionable row holding the panel's one filled button.

**Terminal (`hyg ls`):** Groups by `Needs you`, `Ready`, `Working`, `Done` (or by project with `--project`), shows `pinned` mark, hides `Later` unless `--later` and `Archived` unless `--archived`, prints the `next` action command hint (`Merge into main: hyg land`) on `Needs you` and `Ready` rows, caps at 15 unless `--all`, and adds `--search WORDS`. Companion commands: `hyg pin [SESSION]`, `hyg later [SESSION] [--until TIME]`, `hyg archive [SESSION]`.

## 3. Every state

- **Nothing there yet:** Mac `Sidebar` shows `This Mac` and quiet `No sessions yet.` (`StartView` shows the black hole and message box); iPhone shows `EmptyHome` (`Your Mac is ready`, `Start session` filled button); `hyg ls` prints `No sessions yet. Start one with: hyg "what should be done"`.
- **Still looking:** Before first `/api/sessions` reply, Mac shows `Starting` and iPhone shows `Connecting to your Mac` with `Start session` disabled; while the Git engine scans a session's folder (`checks`/`clash`/`main` is `"looking"`), the row shows its title and `work.line` (`3 files changed`) with no merge or destructive button.
- **Helper not reachable:** Mac shows `QuietHole` and `Not running` in `Sidebar` with `NoticeView` (`HelperNotice`) in the main pane (`Try again`, `Use port N`, or `Show log`); iPhone shows `OfflineHome` (`QuietHole`, `Can’t reach your MacBook`, `Last connected: ...`, muted last-known list) with filled `Try again` and outlined `Connection`; `hyg ls` exits 1 with `Hypergravity isn’t running on this Mac`.
- **One:** Shows only the single non-empty group heading and that row with its inline actions; hides `Show all`, `Later`, and `Archived`.
- **Many (200):** Virtualized `LazyVStack` (Mac) / `List` (iPhone); `Done` folds to 5 rows (`Show all N`, keeping the open session visible); `GET /api/sessions` excludes archived rows by default (sending `archived_count`) and never waits for the Git engine; `hyg ls` shows 15 (`N more: hyg ls --all`).
- **An error:** A row action failure shows `ProblemLine`/`ProblemText` beneath that row's buttons with `Dismiss` (on 409, refreshes the row's buttons from the returned `work` and shows `Copy.Row.changedMeanwhile`); a failed list refresh on Mac shows `ProblemLine` above the list with `Try again`.
- **A very long name:** Title truncates at 1 line on Mac (full title in `.help`) and 2 lines on iPhone; `work.line` is capped at 60 characters (`line_of`) and wraps up to 3 lines on active states (1 line on `Done`, dropping the folder first via `SessionReason`); buttons sit on their own line below text so names never crush controls.
- **Large text:** `MacHero` and `SegmentRow` stack vertically (`typeSize.isAccessibilitySize`); `StatusMark` scales up to 1.6x; title and reason drop line limits; inline buttons wrap via `ButtonPair` or vertical stacks at 44 pt minimum height so nothing clips.
- **Phone not on the same network:** If Tailscale or relay is paired, `APIClient.probeFastestRoute` fails over automatically and the list works identically; if only LAN is paired (`ConnectionIssue.needsLocalNetwork`), `OfflineHome` shows `Can’t reach your MacBook from here`, the muted read-only last-known list, filled `Scan code`, and outlined `Connection`.

## 4. What each tap, click and key does

### Preventing rows from jumping

A view-independent `ListFreeze` in `shared/Models/ListFreeze.swift` separates **displayed slot order** from **live session data**:
- **When frozen:** On Mac, while the pointer hovers inside `Sidebar` or `MenuBarPanel`, while an inline field is focused, while a context menu is open, or for 1.5 s after scrolling or clicking. On iPhone, while touching or scrolling the list, while a swipe menu, inline field, or dialog is open, or for 1.5 s after scrolling or tapping stops.
- **While frozen:** Existing rows update their `StatusMark`, `work.line`, `SessionTime`, and inline buttons **in place** without changing index. Newly created or newly woken sessions queue in `ListFreeze.pending` (never inserted above the pointer) and show `N updates, Reorder` in the fixed header bar. Actions initiated by the person (archive, snooze, delete, unarchive) apply immediately, and the Undo strip overlays the bottom so rows above never shift.
- **When unfrozen:** One clean pass applies the latest `SessionGroups` order (respecting `accessibilityReduceMotion`). Existing `kept` behavior stays: an open `Ready` session remains in `Ready` until the person leaves it.
- **Action guard:** Every inline action button except `Stop` ignores presses for `ApprovalGuard.delay` (600 ms) whenever `(session.id, work.why, work.asks?.id, action)` changes at that row. Every `/do` request sends `why` and `asks`, so the helper refuses stale clicks with 409 and changes nothing.

### Taps, clicks, and inline safety

| Trigger | Action | While under way | On failure |
|---|---|---|---|
| Tap/click row body | Opens session (`WindowModel.show` / `Navigator.open(.chat)`); for `secret` opens the private `.env` prompt | Navigates immediately | Shows error in session view |
| `Allow` / `Allow all N` | Only shown when `ApprovalText.canApproveFromCard` holds (short sandboxed command <= 80 chars, no newlines or hidden chars, or file edit with path); otherwise shows `Review` (opens full approval) + `Deny`. Sends `POST /api/sessions/{id}/do` (`do: "allow"`, `why`, `asks`, `also_asks` for matching same-project commands). Always shows exact command when `work.line` omits it | Disables row buttons, shows `Allowing` | Re-enables, shows error under row; on 409 updates `work` in place |
| `Deny` | `POST /api/sessions/{id}/do` (`do: "refuse"`, `why`, `asks`) for this session only | Disables row buttons | Shows error under row |
| `Always here` | Only for `run_command` when `work.offers(.alwaysAllow)` holds; sends `do: "always_allow"` (approves matching commands in project and saves to `project.always_allowed`) | Disables row buttons | Shows error under row |
| Question option / inline `Send` | Up to 3 short options (<= 24 chars) show as outlined pills; tapping sends `POST /api/questions/{id}`. `Other…` and the 1-line inline field + `Send` appear only when `question.allowCustom` or `choices.isEmpty`. When `allowCustom` is false with > 3 or long options, stack options (up to 4) or show `Answer` opening `QuestionForm`/`QuestionScreen` | Disables options/field, shows `Sending` | Keeps typed text, shows `Couldn’t send answer. Try again.` under row |
| `Fix checks`, `Resolve clash`, `Continue`, `Try again`, `Run checks`, `Merge into main`, `Commit`, `Push`, `Use <agent>`, `Resume at <time>`, `Remove copy` | `POST /api/sessions/{id}/do` with `do`, `why`; `work.next.note` stands above `Merge into main` when commits come in first or another session clashes | Disables row buttons; once helper responds, row updates in place to `Working` | Re-enables, shows error under row; on 409 updates `work` |
| `Show checks`, `Show clash`, `Show missing lines`, `Choose checks`, `Show changes`, `Undo changes`, `Open pull request`, `Open on GitHub` | Opens that exact tab/sheet on the session (`WorkSteps.place(of:)`), or HTTPS URL | Opens target | Shows error if session deleted |
| `Stop` | Plain red text (hover on Mac, trailing on iPhone, no 600 ms delay); `POST /api/sessions/{id}/do` (`do: "stop"`) | Shows `Stopping`, disables | Shows error under row |
| `By state` / `By project` | Switches `ListOrder`, saves locally, re-groups immediately | Instant | N/A |
| `Pin` / `Unpin` | Mac context menu or `⌥⌘P`, iPhone swipe leading / context menu; `PATCH /api/sessions/{id}` (`pinned`) + 6 s Undo strip | Optimistic via `PendingChanges` | Reverts row, shows error |
| `Later` (preset: `In 1 hour`, `Later today` or `Tomorrow, 9:00 AM`, `Next Monday, 9:00 AM`, `Until it needs you`) | Mac context menu or `⇧⌘L`, iPhone swipe trailing / context menu; `PATCH /api/sessions/{id}` (`later`) + 6 s Undo strip | Moves row out to `Later, N` immediately | Restores row, shows error |
| `Archive` / `Unarchive` | Mac context menu or `⇧⌘E`, iPhone swipe trailing / context menu; disabled while `work.state == "working"` (covers active runs, checks, and merges; helper returns 409); `PATCH /api/sessions/{id}` (`archived`) + 6 s Undo strip | Moves row to `Archived, N` immediately | Restores row, shows error |
| `Delete` | Always confirms first (`AskView` / `confirmationDialog`, never silent); calls `DELETE /api/sessions/{id}?undo=true` + 6 s Undo strip (when helper returns `undo_until`); holds `kept`/`note` until the strip expires (discarded if undone) | Removes row immediately | Restores row, shows error (409 if merge is in `GOES_TO_ITS_END`) |
| `Undo` (strip or `⌘Z`) | Reverses last pin/later/archive (`PATCH`) or calls `POST /api/sessions/{id}/undo-delete` within 6 s | Disables `Undo`, shows `Undoing` | Shows `Couldn’t undo.` |
| `Search` (`⌘K` Mac, header button iPhone) | Opens `SearchPanel` / `SessionSearchScreen`; instant local match then 120 ms debounced `GET /api/sessions/search`; choosing a hit opens the session (keeping archived sessions open via `AppModel.cachedSessions`) and scrolls `ConversationView`/`ChatScreen` to `message_id` (revealing hidden earlier items via `TranscriptWindow.reveal`) | Quiet `Searching` if > 200 ms | Falls back to local title/folder filter on 404; shows error otherwise |

**Check against the plan's tap table:** See what needs me: 0 taps. Know whether it works: 0 taps. Say yes or no (once for all asking the same): 1 tap (`Allow all N`). See what changed: 1 tap. Stop it: 1 tap. Fix a failed check: 1 tap (`Fix checks`). Start in last project: sentence + 1 tap. Find older session: 1 tap (`Search`) + word. Bring into main: 1 tap (`Merge into main`, under 2-tap cap). Give to another agent: 1 tap (`Use Codex`, under 2-tap cap).

### Mac keys (`AppCommand.swift`, `MainMenu.swift`, `Commands.swift`)

Existing keys stay unchanged (`⌘K` search, `⌘J` next needing you, `⌘1` to `⌘9` open visible sessions 1 to 9, `⌃⌘S` toggle sidebar, `⌘N` new, `⌘R` rename, `⌘Delete` delete, `⌘.` stop, `⇧⌘A` allow, `⇧⌘R` deny). New `AppCommand` keys (verified free against both `AppCommand` and hardcoded `MainMenu.swift` items in `ModelTests.testNoTwoCommandsShareAKey`):
- `⌥⌘G`: Switch list order (`By state` / `By project`).
- `⌥⌘P`: Pin or unpin selected session.
- `⇧⌘L`: Put selected session aside (opens Later preset menu).
- `⇧⌘E`: Archive or unarchive selected session.
- `⌥⌘↑` / `⌥⌘↓`: Open previous or next visible session in the current list order (`AppCommand.text` maps `.upArrow` to `↑` and `.downArrow` to `↓`, matching `KeyChoice.text`).
- `⌘Z`: Stays the single `Edit -> Undo` menu item (`MainMenu.swift:45`), never a duplicate `AppCommand`; `Desk` handles `@objc func undo(_:)` and `NSMenuItemValidation` as the responder-chain fallback when no text editor has an undoable edit and `ListUndo` is active (`KeyboardPage` lists it as an extra row like `⌥Return`).
- Inside `SearchPanel`: `Commands.swift:16` guards `where current?.finding != nil || current?.isSearching == true` so `⌘Return` never fires `Steer now`; `SearchPanel` handles `↑` / `↓`, `.onKeyPress(.return)` (`⌘Return` calls `Desk.shared.openAlone`, plain `Return` calls `Desk.shared.show`), and `Esc`.

## 5. Data

### Existing routes and fields used as-is

- `GET /api/sessions` (`sessions`: `SessionSummary` with `work`, `is_active`, `active_state`, `has_pending_approval`, `has_pending_question`, `last_run`, `copy_of`, `workspace_path`, `updated_at`), `GET /api/pending` (`approvals`, `questions`), `POST /api/sessions/{id}/do`, `POST /api/approvals/{id}`, `POST /api/questions/{id}`, `POST /api/sessions/{id}/seen`, `PATCH /api/sessions/{id}`, `DELETE /api/sessions/{id}`, `GET /api/status`, `GET /api/models/loading`, `GET /api/devices`.

### What the helper still lacks

All new routes and fields below use `require_auth` (callable by **this Mac and every paired phone**; none are Mac-only).

1. **Session organization fields (`db.py`, `models.py`, `main.py`, `work_keeper.py`):**
   - `sessions` columns via `_SESSION_MIGRATIONS`: `pinned INTEGER NOT NULL DEFAULT 0`, `later_until TEXT`, `archived_at TEXT`, `deleted_at TEXT` (server-only, never sent).
   - New fields on `SessionSummary`: `pinned: bool = False`, `later_until: str | None = None` (ISO-8601 UTC or `"needs_you"`), `archived_at: str | None = None`, `project_path: str | None = None` (from `WorkKeeper.project_of`), `branch: str | None = None` (from `WorkRecord.facts.branch`).
   - `db.get_session` and `db.list_sessions` filter `deleted_at IS NULL` by default (internal `include_deleted: bool = False` used only by `undo-delete` and startup purge), hiding soft-deleted rows across `/api/pending`, `/api/projects`, `/do`, `/git/*`, and `/ws/sessions/{id}`.
   - `GET /api/sessions?include_archived=false&archived_only=false` accepts optional `limit` and `offset`: when `archived_only=false` and `limit` is omitted, returns **all** non-deleted, non-archived sessions (never truncating `Needs you`, `Pinned`, `Ready`, `Working`, or 200 `Done` rows) plus `"archived_count": 9`. When `archived_only=true`, defaults `limit=50` newest first and adds `"has_more": bool`. `GET /api/sessions/{id}` returns archived sessions normally (404 only when `deleted_at IS NOT NULL`).
   - `PATCH /api/sessions/{id}` adds to `UpdateSessionRequest`: `pinned: bool | None = None`, `later: str | None = None` (`"off"`, `"needs_you"`, or ISO-8601 UTC timestamp), `archived: bool | None = None`. Archiving while `work.state == "working"` (active agent, running checks, or running/queued merge) returns 409 (`words.STOP_BEFORE_ARCHIVE`). Sending a user message or entering `work.state == "needs_you"` clears `later_until` automatically (and a user message clears `archived_at`). A 30-second clock check in `WorkSteps._watch_the_clock` wakes expired `later_until` timestamps, surviving restarts.
   - **Older helper:** Omits `archived_count`, `pinned`, `later_until`, `archived_at`, `project_path`, `branch`. Apps decode them kindly (`false`/`nil`), compute project path from `copyOf ?? workspacePath`, and hide Pin/Later/Archive controls when `archived_count == nil`.

2. **Batch approval for identical commands in one project (`local_api.py`, `work.py`, `work_keeper.py`, `work_steps.py`):**
   - `WorkAsks` (`models.py`, added in Piece 1) includes `same_count: int = 0` (count of other pending `run_command` approvals in the same project with exact same `command` and `sandboxed is True`).
   - `GET /api/pending` adds `same_in_project: dict[str, list[dict]]`, mapping each `approval.id` to matching siblings: `[{"id": "a2", "session_id": "s2", "title": "Auth fix"}]`.
   - `StepRequest` (`POST /api/sessions/{id}/do`) adds `also_asks: list[str] = []` (max 50). For `do == "allow"`, each extra ID is resolved only if still pending, in the same project, `run_command`, `sandboxed is True`, and exact same `command`.
   - **Older helper:** Omits `same_in_project` and `same_count`, ignores `also_asks`; apps show single `Allow`.

3. **Undoable delete (`main.py`, `db.py`, `git_work.py`, `work_keeper.py`):**
   - `DELETE /api/sessions/{id}?undo=true` rejects with 409 (`words.MERGE_IN_PROGRESS`) if `work.lander` is in `GOES_TO_ITS_END`; otherwise stops `agent`, `checker`, and `lander`, pauses `WorkKeeper` watching without calling `work.forget` (keeping `WorkRecord` intact for restore), sets `deleted_at = utc_now()`, pre-checks `why_keep_copy` and `only_in_copy` (read-only `_only_here` check in `git_work.py`) to return `{"deleted": true, "undo_until": "2026-12-25T18:00:10Z", "kept": ..., "note": ...}`, and schedules hard purge in 10 s (`work.forget`, `nets.forget`, `lmstudio.forget`, `remove_copy`, `forget_snapshots`, `db.delete_session`). If `remove_copy` later produces a new `kept`/`note`, broadcasts `{"type": "session_purged", "session_id": id, "kept": ..., "note": ...}` via `broadcaster.broadcast_all`. Bare `DELETE /api/sessions/{id}` remains immediate. Startup runs full purge (copy, snapshots, row) for any leftover `deleted_at` rows.
   - `POST /api/sessions/{id}/undo-delete` looks up with `include_deleted=True`, cancels the purge task, clears `deleted_at`, resumes `WorkKeeper` watching, and returns `SessionSummary` (or 404 `words.CANNOT_RESTORE_SESSION`).
   - **Older helper:** Ignores `?undo=true`, omits `undo_until`; apps skip the Undo strip for delete.

4. **Full-text search across 5,000 conversations (`search.py`, `db.py`, `agent.py`, `main.py`):**
   - Route: `GET /api/sessions/search?q=<text>&project=<path>&include_archived=true&limit=40` (`Cache-Control: no-store`), registered via `register_search_routes` in `create_app` before `/api/sessions/{session_id}` so `"search"` is never matched as a session ID.
   - Example JSON response:
     ```json
     {
       "results": [
         {
           "session": {"id": "s1", "title": "Rate limits", "pinned": false, "later_until": null, "archived_at": null, "project_path": "/work/harbor-api", "branch": "hyg/rate-limits", "work": {"state": "needs_you", "why": "approval", "line": "Waiting to run `npm test`"}},
           "match": {"in": "message", "text": "Clamped backoff in router.ts to 30 seconds", "at": [19, 9], "message_id": "m-42"}
         }
       ],
       "has_more": false,
       "is_indexing": false
     }
     ```
   - **How it stays fast for 5,000 conversations:** A SQLite FTS5 virtual table `search_index(session_id UNINDEXED, kind UNINDEXED, source_id UNINDEXED, title, meta, body, tokenize='unicode61 remove_diacritics 2')` in `db.py`. `title` holds `sessions.title` (BM25 weight 10), `meta` holds project name, `branch`, `target`, PR number (`#214`), and touched/changed file paths (weight 6), `body` holds user and assistant `messages.content` (weight 1; skips `image_data_urls_json` and raw tool output). Updated incrementally in the same transaction on session/message/work writes; backfilled asynchronously in batches of 100 sessions on first upgrade (`is_indexing: true` meanwhile). Query terms are quoted and prefix-matched (`"word"*`), joined with `sessions WHERE deleted_at IS NULL`, grouped to the highest-scoring hit per session, `LIMIT 40` (< 30 ms for 5,000 sessions / 200,000 messages).
   - **How hidden values stay hidden:** Because `Nets._of` is empty before `nets.begin`, during upgrade backfill, and after helper restarts (and `_Net.look()` does not discover new subdirectories), `agent.py` runs `learn_keys()` before `db.add_message(user_msg)` and `search.py` maintains a project-scoped `Values` cache loaded via `files_with_keys(root)` (covering subdirectories, refreshed on `keys.on_change` in `main.py` and file/directory mtime changes). Both backfill (per project before indexing) and query-time verification load/refresh that project cache whenever a session is absent from `Nets._of` or `.env` files change, scrubbing every indexed string (including `role == "user"`) and every snippet through project `Values`, `Nets.out_of`, and `files.hiding.without_secrets`; `.env` files and `kept_keys` are never indexed, and any `body` hit that no longer contains the query after scrubbing is dropped so search is never an existence oracle.
   - **Older helper:** Returns 404; apps fall back to local `SessionWords.matches` over loaded sessions and show `Copy.List.searchLocalOnly`.

## 6. Words (drafts)

Existing words in `words.py` and `Copy.swift` (`Needs you`, `Ready`, `Working`, `Done`, `Allow`, `Deny`, `Always here`, `Fix checks`, `Continue`, `Resolve clash`, `Merge into main`, `Show all N`, `Show fewer`) stay unchanged. New drafts follow `docs/voice.md` (sentence case, curly apostrophes and quotes, no dashes or exclamation marks, no periods on labels/buttons, periods on errors/notes):

| Place | Key | Draft text | Max |
|---|---|---|---|
| `Copy.List` | `byState` / `byProject` | `By state` / `By project` | 14 |
| `Copy.List` | `pinned` / `later` / `archived` | `Pinned` / `Later` / `Archived` | 14 |
| `Copy.List` | `laterCount(n)` / `archivedCount(n)` | `Later, N` / `Archived, N` | 20 |
| `Copy.List` | `allowAll(n)` | `Allow all N` | 14 |
| `Copy.List` | `sameCommandOne(title)` / `sameCommandMany(n)` | `Same command in <title>` / `Same command in N other sessions` | 56 |
| `Copy.List` | `otherOption` / `typeAnswer` / `sendAnswer` | `Other…` / `Type an answer` / `Send` | 20 |
| `Copy.List` | `allowing` / `sending` / `stopping` | `Allowing` / `Sending` / `Stopping` | 12 |
| `Copy.List` | `pin` / `unpin` / `archive` / `unarchive` | `Pin` / `Unpin` / `Archive` / `Unarchive` | 12 |
| `Copy.List` | `laterOneHour` / `laterToday` / `laterTomorrow` / `laterMonday` / `laterUntilNeedsYou` | `In 1 hour` / `Later today, 6:00 PM` / `Tomorrow, 9:00 AM` / `Next Monday, 9:00 AM` / `Until it needs you` | 28 |
| `Copy.List` | `untilTime(t)` / `untilNeedsYou` / `bringBack` | `Until <time>` / `Until it needs you` / `Bring back` | 24 |
| `Copy.List` | `undidMove(verb, title)` / `undo` / `undoing` | `<Verb> “<title>”` (`Archived`, `Put aside`, `Pinned`, `Deleted`) / `Undo` / `Undoing` | 48 |
| `Copy.List` | `updatesPending(n)` / `reorder` | `N updates` (`1 update`) / `Reorder` | 24 |
| `Copy.List` | `searchPlaceholder` / `searchEmpty` / `searchNoMatch` | `Search sessions, branches, messages` / `No sessions yet.` / `No matching sessions.` | 48 |
| `Copy.List` | `searchIndexing` / `searchLocalOnly` | `Indexing older messages. More results appear shortly.` / `Searching titles and folders only. Update Hypergravity on your Mac for full search.` | 110 |
| `Copy.List` | `menuBarNeedYou(n)` | `Hypergravity, N need you` (`1 needs you`) | 36 |
| `Copy.List` | `couldNotUndo` | `Couldn’t undo that change.` | 40 |
| `words.py` | `STOP_BEFORE_ARCHIVE` | `Stop this session before archiving it.` | 60 |
| `words.py` | `MERGE_IN_PROGRESS` | `Wait for the merge into main to finish before deleting.` | 64 |
| `words.py` | `CANNOT_RESTORE_SESSION` | `This session can no longer be restored.` | 60 |
| `words.py` | `BAD_LATER_TIME` | `Choose a future time, or until it needs you.` | 60 |
| `hyg/words.py` | `HELP_LIST_EXTRA` | `--project, --search WORDS, --later, --archived` | 60 |

## 7. Pieces to build

Built in two waves so unrelated files move in parallel. Every Swift decision lives in view-independent types in `shared/` (`swift test` in `tests/`); Python tests run with `pytest` in `server/tests/`.

1. **Server: pin, later, archive, and undo-delete** (Wave 1, no prerequisites)
   - Done when: `sessions` migrates cleanly; `db.get_session`/`list_sessions` hide `deleted_at` by default (`include_deleted` internal only); default `GET /api/sessions` returns all non-archived sessions plus `archived_count`, while `archived_only=true` paginates (`has_more`); `WorkAsks` carries `same_count`; `PATCH` updates `pinned`/`later`/`archived` (409 when `work.state == "working"`); auto-wake clears `later_until`; `DELETE ?undo=true` checks `GOES_TO_ITS_END` (409), stops agent/checker/lander without `work.forget`, returns `kept`/`note` via `why_keep_copy`/`only_in_copy`, purges in 10 s and on startup (copy + snapshots + row), and `POST /undo-delete` restores intact while bare `DELETE` stays immediate.
   - Files: `server/hypergravity_server/db.py`, `server/hypergravity_server/models.py`, `server/hypergravity_server/main.py`, `server/hypergravity_server/git_work.py`, `server/hypergravity_server/work_keeper.py`, `server/hypergravity_server/work_steps.py`, `server/hypergravity_server/words.py`, `server/tests/test_list_org.py`.
   - Tests: migration; 200 sessions with #60 pinned/`needs_you` all returned; `archived_only` pagination; 409 archiving during running checker/lander; 409 deleting during `GOES_TO_ITS_END`; soft-deleted hidden on `/pending`, `/projects`, `/do`, `/git`, `/ws`; `kept`/`note` pre-check and `WorkRecord` preserved on undo; startup purge removes copy/snapshots; auto-wake; bare `DELETE`.

2. **Shared Swift: grouping, freeze, undo, pending/changes, transcript reveal, and API** (Wave 1, parallel with Piece 1)
   - Done when: `SessionGroups` supports `By state`/`By project` (`Pinned`, `Later`, `Archived`, `menuBarSessions`); `ListFreeze` holds slots and queues arrivals; `ListRowActions` enforces inline rules (including `allowCustom == false` never offering `Other…` or deadlocking on > 3/long options); `ListUndo` tracks 6 s undo plus deferred `kept`/`note`; `PendingChanges` (`Words.swift`) supports optimistic `pinned`/`later`/`archived`; `WorkCalls` unifies `PendingWork` + `fetchPending()` (with `same_in_project`, removing duplicates from `MacAPI.swift` and `Overview.swift` so both targets build cleanly), `fetchSessionsList`, `deleteSession(id:undo:)`, `undoDeleteSession`, `alsoAsks`; `PageEnd.swift` adds `TranscriptWindow.reveal(index:of:)` and `PageEnd.pauseFollowing()`.
   - Files: `shared/Models/ProtocolModels.swift`, `shared/Models/Work.swift`, `shared/Models/SessionGroups.swift`, `shared/Models/ListFreeze.swift`, `shared/Networking/WorkCalls.swift`, `shared/Design/Copy.swift`, `shared/Design/Words.swift`, `shared/Transcript/PageEnd.swift`, `mac/Hypergravity/Model/MacAPI.swift`, `ios/Hypergravity/App/Overview.swift`, `tests/Tests/SharedTests/ListOrderTests.swift`.
   - Tests: state/project/pinned/`menuBarSessions` order, `ListFreeze` stability, `ApprovalGuard` reset, `allowCustom` true/false option rules, `PendingChanges` pin/later/archive, `PendingWork.sameInProject` and older-helper decoding, `TranscriptWindow.reveal`.

3. **Server: batch approval for identical project commands** (Wave 1b, depends on Piece 1)
   - Done when: `GET /api/pending` reports `same_in_project`, `WorkAsks` reports `same_count`, and `POST /api/sessions/{id}/do` (`also_asks`) approves only matching pending sandboxed commands in the same project.
   - Files: `server/hypergravity_server/local_api.py`, `server/hypergravity_server/work.py`, `server/hypergravity_server/work_keeper.py`, `server/hypergravity_server/work_steps.py`, `server/tests/test_batch_allow.py`.
   - Tests: identical command in two sessions of same project bundles; different project, different command, unsandboxed command, or file edit never bundles; stale extra ID is ignored safely.

4. **Server: FTS5 full-text search with `.env` secret scrubbing** (Wave 1b, depends on Piece 1, parallel with Piece 3)
   - Done when: `agent.py` runs `learn_keys()` before `db.add_message`; `GET /api/sessions/search` searches titles, branches, PR numbers, files, and messages via FTS5 (< 30 ms on 5,000 sessions), backfills in batches, and scrubs at index and query time using a project `Values` cache (`files_with_keys`, refreshed on `keys.on_change`/mtimes) + `Nets.out_of` + `without_secrets`.
   - Files: `server/hypergravity_server/search.py`, `server/hypergravity_server/db.py`, `server/hypergravity_server/agent.py`, `server/hypergravity_server/main.py`, `server/tests/test_search.py`.
   - Tests: diacritics, FTS operators, branch/file/archived UTF-16 `at` offsets, 5,000-session benchmark, bare short `.env` secret (`DB_PASS=s3cr3tPass9`) in first user message, during upgrade backfill, after helper restart (`Nets._of` empty), and in a newly added subdirectory `.env` returns zero indexed rows and zero hits.

5. **Shared Swift: search model, local matching, merge, and snippet clamping** (Wave 1b, depends on Piece 2, parallel with Pieces 3 and 4)
   - Done when: `enum SessionWords` (`matches`) moves into `shared/Models/SessionSearch.swift` (`SessionLists.swift` keeps Mac-only `sentence(_:)` in `extension SessionWords` so Mac, iOS, and `swift test` compile cleanly); `SessionSearch` decodes `GET /api/sessions/search`, merges 120 ms debounced hits without duplicates, clamps UTF-16 `at` ranges, and exposes the 404 fallback notice.
   - Files: `shared/Models/SessionSearch.swift`, `mac/Hypergravity/Model/SessionLists.swift`, `tests/Tests/SharedTests/SessionSearchTests.swift`.
   - Tests: `SessionWords.matches` diacritics/case, debounce cancellation, duplicate-free merge, UTF-16 clamping, archived labeling, 404 fallback notice.

6. **Mac: model, archived cache, keys, responder undo, and `MainWindow`** (Wave 2, depends on Pieces 1, 2, 3)
   - Done when: `AppModel` reads shared `PendingWork.sameInProject`, caches expanded/fetched archived sessions so `MainWindow` keeps archived sessions open across refreshes, and holds deferred delete `kept`/`note`; `Commands.swift:16` guards `current?.isSearching == true`; `AppCommand.text` renders `↑`/`↓`; `Desk` handles responder-chain `undo:` fallback for `⌘Z` (documented on `KeyboardPage`); `testNoTwoCommandsShareAKey` checks hardcoded `MainMenu` shortcuts too.
   - Files: `mac/Hypergravity/Model/AppModel.swift`, `mac/Hypergravity/Model/AppCommand.swift`, `mac/Hypergravity/Model/Preferences.swift`, `mac/Hypergravity/App/MainMenu.swift`, `mac/Hypergravity/App/Commands.swift`, `mac/Hypergravity/App/Desk.swift`, `mac/Hypergravity/Views/MainWindow.swift`, `mac/Hypergravity/Views/SettingsView.swift`, `mac/Tests/ModelTests.swift`, `mac/Tests/ListModelTests.swift`.
   - Tests: `testNoTwoCommandsShareAKey` covers `MainMenu` items; `AppCommand.text` renders `⌥⌘↑`/`⌥⌘↓`; `desk.can(.steerNow)` is false when `isSearching`; archived session survives refresh with `desk.can(.archive)` enabled; `Desk.undo` fires only when `ListUndo` is active; older helper hides unsupported actions.

7. **Mac: sidebar and menu bar UI** (Wave 2b, depends on Piece 6)
   - Done when: `Sidebar.swift`, `MenuBarPanel.swift`, and `StatusItem.swift` render `By state`/`By project`, inline approve/batch-allow/deny/always-here/question/work steps, pin/later/archive/delete with 6 s undo overlay, and hover `ListFreeze`.
   - Files: `mac/Hypergravity/Views/Sidebar.swift`, `mac/Hypergravity/Views/MenuBarPanel.swift`, `mac/Hypergravity/App/StatusItem.swift`.
   - Tests: covered by Piece 2 (`ListOrderTests.swift`) and Piece 6 (`ListModelTests.swift`).

8. **Mac: full-text search panel and transcript jump** (Wave 2b, depends on Pieces 4, 5, 6, parallel with Piece 7)
   - Done when: `SearchPanel.swift` (`⌘K`) binds `SessionSearch`, handles `.onKeyPress(.return)` (`⌘Return` opens alone via `Desk.shared.openAlone`, plain `Return` opens in main window), renders snippets/`Archived` labels, and `ConversationView.swift` wraps its transcript in `ScrollViewReader` with `.id(item.id)`, calling `earlier.reveal(index:of:)` + `end.pauseFollowing()` to scroll to `window.targetMessageID`.
   - Files: `mac/Hypergravity/Views/SearchPanel.swift`, `mac/Hypergravity/Model/WindowModel.swift`, `mac/Hypergravity/Views/ConversationView.swift`, `mac/Tests/SearchWindowTests.swift`.
   - Tests: `WindowModel` sets and clears `targetMessageID` across same and separate windows, and `⌘Return` opens alone without sending drafts.

9. **iPhone: home screen, inline actions, search, and transcript jump** (Wave 2, depends on Pieces 1 to 5, parallel with Pieces 6, 7, 8)
   - Done when: `HomeScreen.swift` supports `By state`/`By project`, inline actions (one filled button on first actionable row), swipe/context pin/later/archive/delete with 6 s undo strip (deferring `kept`/`note`), touch/scroll `ListFreeze`, and `SessionSearchScreen.swift` backed by `SessionSearch`; `ChatScreen.swift` + `ChatModel.swift` scroll via `ScrollViewReader` + `.id(item.id)` + `TranscriptWindow.reveal`.
   - Files: `ios/Hypergravity/Views/HomeScreen.swift`, `ios/Hypergravity/Views/SessionSearchScreen.swift`, `ios/Hypergravity/App/AppState.swift`, `ios/Hypergravity/App/Navigator.swift`, `ios/Hypergravity/Views/ChatScreen.swift`, `ios/Hypergravity/App/ChatModel.swift`, `tests/Tests/SharedTests/ListActionTests.swift`.
   - Tests: inline eligibility (no unsandboxed/long/hidden commands, secrets, or invalid `Other…` when `allowCustom == false`), first-filled-button rule, deferred `kept`/`note` on delete/undo, offline and older-helper states.

10. **Terminal: `hyg ls` order, search, and session organization commands** (Wave 2, depends on Pieces 1 and 4, parallel with Pieces 6 to 9)
    - Done when: `hyg ls` supports `--project`, `--search`, `--later`, `--archived`, `--here`, `--all`, `--json` and prints next-step hints; `hyg pin`, `hyg later`, and `hyg archive` work with `--off`/`--undo` (resolving archived targets via `include_archived=true` or `GET /api/sessions/{id}`).
    - Files: `server/hypergravity_server/hyg/commands.py`, `server/hypergravity_server/hyg/__main__.py`, `server/hypergravity_server/hyg/words.py`, `server/tests/test_hyg_list.py`.
    - Tests: `hyg ls --project`, `--search`, `--archived`, `--all` on > 50 sessions, `--json`, `hyg pin`, `hyg later --until`, `hyg archive` and `hyg archive --undo <id>` against a real helper.

## 8. Left out on purpose, and what is not certain

**Left out on purpose:**
- **Inline secret entry in the list:** `why == "secret"` opens the session's private `.env` prompt (Face ID over encrypted channel on iPhone per `files-contract.md`), never a plain list input.
- **Custom snooze date/time picker:** Four presets plus `Until it needs you` keep menus light; a calendar sheet adds weight for rare cases.
- **Project pinning, custom groups, and project icons:** `By project` sorts by urgency (`Needs you` first) then recent use; icons add visual noise (`capabilities.md`).
- **Regex and case-sensitive toggles in session search:** Those belong in code search (`FinderPanel.swift`), not conversation lookup.
- **Bulk multi-select mode:** Checkboxes make a calm list feel like an inbox manager; single-row archive/snooze with 6 s undo is safer.
- **Inline commit message editing in the list:** `Commit` in the list uses the session title (`WorkSteps._commit`); custom messages stay on the Changes page.
- **iPhone lock-screen and push approvals:** Separate Step 2 contract requiring the Apple Developer push key (`README.md` section 7); `POST /api/sessions/{id}/do` and `also_asks` are already shaped for it.

**Not certain:**
- **Project heading tap in `By project`:** Until the Step 2 Project page lands, clicking a project heading folds or unfolds its sessions; once the Project page exists, we should check whether tapping the name should open that page while a disclosure chevron folds.
- **Indexing failed tool output in FTS5:** Skipping raw tool stdout keeps a 5,000-session FTS5 index small and fast, but misses terminal error strings the agent did not repeat; indexing the first 1 KB of failed tool output may be worth adding after measuring real databases.
- **Bundling one-time `Allow` on destructive commands:** `Allow all N` only bundles identical `sandboxed == true` commands in the same project and names the other session first; if bundling commands like `rm` feels too broad in practice, narrow one-time bundling to non-destructive commands and keep destructive ones single-session (while `Always here` keeps bundling).
- **Undo-delete across helper crash:** Any `deleted_at` row is purged on helper startup, so a crash during the 10 s grace window finishes the confirmed deletion instead of reviving it.
