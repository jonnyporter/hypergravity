# Step 3 contract: Checked, not claimed

## 1. What it is for

Step 3 turns check results and code review from agent claims into verified proof that holds across restarts, edits, and merges. Failed checks go back to the agent automatically for up to three rounds, a test guard stops removed, skipped, weakened, or emptied tests from counting as passed, and the agreed goal, decisions, and chosen checks stay pinned at the top of the conversation where the person can edit them. Reviewers read flagged high-risk lines first, can ask a second agent to compare the changes against the task, leave comments on lines for the next message, take back or exclude single parts of a change, and mark unchanged files as fine.

Today a person has to press `Fix checks` manually each round, can miss silently weakened tests, cannot pin or edit what was agreed, reads diffs in alphabetical order, cannot comment on lines, cannot mark files fine, and can only restore whole files rather than single parts.

## 2. What one sees

No new sidebar place and no new side-panel tab are added. Everything lives inside `ConversationView`, `ChangesPage`, and `ChecksView` (Mac), and `ChatScreen`, `ChangesScreen`, and `WorkScreen` (iPhone). Look stays as it is: `HG.background`, `TypeStyle.brand` serif for the word `Hypergravity` only, one `HG.accent` filled button per screen, thin `Rule()` lines, no cards, no decorative icons, no badges, no emoji.

### Mac (1,100 pt wide: 270 pt `Sidebar`, 420 pt `ConversationView`, 410 pt `SidePanel`)

```
Hypergravity           (+)  Fix importer dates                 Changes  Checks  Files  x
                            harbor-api, Codex, in its own copy
This Mac                    +420 -18  32 passed, 2 blocked  no clash  not in main
Codex, 71% left             ────────────────────────────────────────────────────────────
                            Agreed  Keep dates before 1970, fail loudly, pytest     Edit
Needs you                   ────────────────────────────────────────────────────────────
• Fix importer dates        [Ask]  Fix date parsing in importer.py.
  Stopped: 2 checks removed
  in auth.test.ts           Asked agent to fix failed checks, round 2 of 3             v
• Rate limits               (✓) Ran 4 steps                                            v
  2 of 34 checks failed     ────────────────────────────────────────────────────────────
                            Changes: 6 files, 40 lines to read first
Ready                       Read first  2 new packages, auth, 1 untested branch
○ Parser cleanup            Review with Claude Code  Hide spaces  Find
  34 checks passed          ────────────────────────────────────────────────────────────
                            v auth.test.ts  2 checks removed  +2 -14                Fine
Working                       @@ line 42              Take back part  Leave out  Comment
◔ Log export                  -42  -  expect(valid).toBe(true)
  Running pytest              +42  +  expect(true).toBe(true)
                            ────────────────────────────────────────────────────────────
Done                        > parse.py  Fine, +18 -2  (moved code folded)
✓ Date format docs          > package.json  New package  +2 -0                      Fine
                            ────────────────────────────────────────────────────────────
                            • Stopped: 2 checks removed in auth.test.ts  [Fix checks]
                            1 line comment   Edit message or send next
Search        Phone paired  [What should be done?]             Agent  Codex  copy  Send
```

### iPhone (393 pt wide)

```
<  Fix importer dates
   harbor-api, Codex, in its own copy
─────────────────────────────────────────────
+420 -18   2 blocked   no clash   not in main
─────────────────────────────────────────────
Agreed  Keep dates before 1970, pytest   Edit
─────────────────────────────────────────────
Asked agent to fix failed checks, round 2 of 3

Changes sheet (tap "+420 -18" or Changes)
<  Fix importer dates                    Find
6 files changed
40 lines to read first
New packages, auth, 1 untested branch
Review with Claude Code   Hide spaces
─────────────────────────────────────────────
auth.test.ts   2 checks removed   +2 -14
  @@ line 42
  -42 expect(valid).toBe(true)
  +42 expect(true).toBe(true)
  Comment: "Restore the real assertion"
  Take back part   Leave out   Comment   Fine
─────────────────────────────────────────────
parse.py   Fine, +18 -2   moved code folded
─────────────────────────────────────────────
[Fix checks]   (single filled button)
─────────────────────────────────────────────
Message bar (back in ChatScreen)
• Stopped: 2 checks removed in auth.test.ts
1 line comment
[What should be done?]   [Send]
```

### Parts, top to bottom

1. **Fact strip (`FactLine`)**: existing `+420 -18`, checks, clash, main facts from `SessionSummary.work`. When `work.checks.guard_blocked > 0`, the checks fact reads `2 blocked` in `HG.bad` (`Sized.note`) and opens `ChecksView` / `WorkScreen(.checks)`.
2. **Agreed strip (new shared view inside `ConversationView` / `ChatScreen`)**: pinned under the header `Rule()`, one line showing `agreed.goal`, count of `agreed.decisions`, and chosen check names from `GET /api/sessions/{id}/agreed`. Styled with `Sized.note`, `HG.muted`, and a trailing `Edit` button (`.plainButton()`). Expands on tap to edit `goal`, `decisions`, and `checks`, and view `agreed.failed_tries`.
3. **Question quick answers (in `WorkRowView` / `QuestionForm`)**: up to 3 short `options` from `UserQuestion` (from `SessionDetail.pending_questions` and `question_required`) appear as outlined buttons (`.mainButton(isFilled: false, size: .small)`) above the message box when `work.why == "question"`.
4. **Auto-fix transcript separator (`AskedMessage`)**: reuses `Bubbles.swift` (`Rule()`, `.buttonStyle(.quiet(HG.muted, .label))`, `Chevron`) with `Asked.do == "fix_checks"` and optional `round` / `of_rounds` fields so each automatic retry reads `Asked agent to fix failed checks, round 2 of 3`.
5. **Read-first summary header (top of `ChangesPage` / `ChangesScreen`)**: built with `WorkHead`, `Sized.note`, and `HG.muted`. Shows total changed lines, `first_lines`, and comma-joined flag labels from `read_first` on `GET /api/sessions/{id}/changes`. Plain actions (`.plainButton()`): recipient-named `Review with {Agent}` (or `Review locally` for local-model sessions), `Hide spaces`, `Find`.
6. **File list in `ChangesPage` / `ChangesScreen`**: ordered with `tests_guard` blocks first, then `read_first` flagged files, then remaining files, then files marked `Fine` and pure moved code folded at the bottom. Reuses `ChangedFile` / `FileRow` (`Rule()`, `Chevron`, `TypeStyle.monoSmall`, `ChangeCounts`) with a quiet `HG.bad` or `HG.muted` reason line.
7. **Part controls inside an open file (`DiffLines` / `SplitDiffLines` / `OpenFile`)**: each server hunk in `files[].parts` gets plain actions (`.plainButton()`): `Take back part`, `Include` / `Leave out`, and `Comment`. Never attach part actions to client-split `FileDiff.stops` (`OpenFile` keeps `diff.stops` for scrolling between places only). Tapping any diff line opens an inline comment field bound to `(path, line, side)`. Comments draw directly below that line with a top `Rule()` and `HG.code` background. Per-file `Fine` button stands in the file action row.
8. **Second-agent review note (under `Read first` header)**: uses `Sized.note`, `HG.muted`, and a bottom `Rule()` to show one summary sentence and inline line notes tied to `(path, line)` from `review` on `GET /api/sessions/{id}/changes`, dimming when `review.is_stale` is true (or `review.tree` differs from `changes.tree`).
9. **Pending line comments summary (above `MessageBox` / `ComposerBar`)**: one quiet `Sized.note` row (`2 line comments`) with `.buttonStyle(.row)` that opens `Changes` at the first commented line. Clears only when the person sends a message or steer.
10. **Checks guard section (top of `ChecksView`)**: renders `guard_findings` from `GET /api/sessions/{id}/checks` using `WorkHead` in `HG.bad`, `CodeLines` with `before_text` and `after_text`, `FileLink`, and reason. Auto-fix stops immediately when `severity == "block"`.
11. **Project rounds row (in `ChecksView` beside `checks_by_itself`)**: one quiet `RowText` + `SegmentRow` (`0`, `1`, `2`, `3`, default `3`) reading `rounds` from `GET /api/sessions/{id}/checks` and saving through `PATCH /api/project` (`rounds`).

## 3. Every state

- **Nothing there yet**: `Agreed` reads `No agreed goal yet` with `Edit`; `Changes` reads `No changes` with no review buttons; line comments strip is hidden.
- **Still looking**: `FactLine` shows `checking the rest` (`WorkFact`); `Changes` shows `Checking changes and tests` with no `Fine` or `Take back part` button until loaded.
- **Helper not reachable**: `WorkRowView` shows `Lost connection to Mac while working` or offline notice; Step 3 edit buttons disable; existing `Try again` and `Connection` buttons stay visible.
- **One**: singular phrasing (`1 check removed`, `1 line comment`, `1 file changed`, `round 1 of 3`); buttons `Take back part`, `Comment`, `Leave out`, and `Fine` act on that one item.
- **Many (200 files, comments, or findings)**: `Changes` groups by bucket (blocked, flagged, other, fine and moved folded), renders `DiffLines` in 120-line `LazyVStack` blocks, caps inline `tests_guard` and `read_first` lists at 20 with button `Show 180 more`.
- **An error**: `WorkProblem` / `ProblemLine` shows the helper sentence in `HG.bad`, leaves files untouched, keeps unsaved draft text, offers `Try again` or `Dismiss`.
- **Very long name**: file paths use `.truncationMode(.head)` in headers and `.middle` on `FileRow`; `agreed.goal` truncates at 1 line collapsed and wraps when expanded; branch names truncate `.middle`; existing buttons stay unchanged.
- **Large text**: Accessibility Dynamic Type stacks `Agreed`, `Read first` actions, file action rows, and `ButtonPair` vertically (`VStackLayout`), wraps status and comment lines without fixed heights, keeps 44 pt tap targets on iOS; buttons wrap up to 3 lines via `PillButtonStyle`.
- **Phone not on the same network**: works identically over Tailscale and encrypted relay via `MacChannel`; offline shows cached snapshot read-only with `As of <time>`, disables `Take back part` and `Merge into main`, offers `Try again` and `Connection`.
- **Extra Step 3 states**: `tests_bent` blocks `Merge into main` with `Fix checks` (and `Show changes`, `Show checks`); `rounds_exhausted` shows `Needs you` with `{failed} of {total} checks failed after {n} rounds` (only when `rounds > 0` and `fix_round >= rounds`), filled `Fix checks` and plain `Show checks`; `stale_review` dims the review note with `Out of date after edits` and `Review again`.

## 4. Taps, clicks, and keys

Nothing starts, removes, commits, or sends without the person (except auto-fix rounds after eligible failed checks, bounded by project `rounds`, default `3`, editable to `0`).

| Control | Mac key / click | iPhone tap | In flight | On failure |
| --- | --- | --- | --- | --- |
| Edit agreed | Click `Edit` in Agreed strip | Tap `Edit` | Sheet/inline editor, `Save` disables with `Saving` | Keeps draft text, shows `WorkProblem` |
| Jump to read-first | Click flag or `Read first` | Tap `Read first` | Opens first flagged file and scrolls to line | No-op if none |
| Ask second agent | Click `Review with {Agent}` | Tap `Review with {Agent}` | Shows target agent before sending; `Reviewing`, `Stop` cancels | `ProblemLine` with reason, prior note kept |
| Add line comment | Click line number or `Comment` | Tap line or `Comment` | Opens inline input; `Save` persists | Keeps typed comment, shows error |
| Edit/delete comment | Click comment row | Tap comment row | Inline edit or `Remove` with undo | Restores row on error |
| Take back part | Click `Take back part` on hunk | Tap `Take back part` on hunk | Confirm sheet first; saves `part-{undo_id}` copy; offers `Undo` | Leaves file intact, shows `WorkProblem` |
| Include / leave out | Click `Include` / `Leave out` on hunk | Tap toggle on hunk | Dimmed label until helper confirms | Reverts toggle, shows error |
| Mark file `Fine` | Click `Fine` (or `F` in Changes) | Tap `Fine` | Collapses row after confirm | Re-opens row, shows error |
| Toggle spaces | Click `Hide spaces` | Tap `Hide spaces` | Reloads diff (`ignore_space=true`); hunk controls stay bound to canonical `part_id` | Keeps previous diff, shows error |
| Find in changes | `⌘F` in Changes (`⌘⇧F` stays project search) | Tap `Find` | Filters/highlights matches in memory | Empty state `No matches` |
| Open Changes / Checks | `⌘⌥1` / `⌘⌥4` (existing `AppCommand`) | Tap fact strip | Opens panel or sheet | Shows error in panel |
| Next/prev stop | `]` / `[` or `J` / `K` in Changes | Tap `1 of 3 places` | Moves selection | Stays on current stop |
| Quick question answer | Click option button | Tap option button | Disables buttons, sends answer | Re-enables, shows `ProblemLine` |
| Auto-fix stop | Click `Stop` (`⌘.`) | Tap `Stop` | Cancels check/agent and clears `auto_fix_eligible` | Shows `Stopped` or error |
| Clear guard false alarm | Not auto-bypassed; fix test, or `Fine` for `warn` only | Same | `block` requires editing test and re-running | 409 refuses `land` while `block` remains |

**Tap-budget check (`docs/plan/README.md`)**: see what needs me 0 taps (blocked tests and exhausted rounds sit at top of `Needs you`); know whether it works 0 taps; say yes or no 1 tap; see what changed 1 tap (opens `Changes` sorted to `Read first`); stop it 1 tap; fix a failed check 1 tap (0 taps during auto-fix rounds 1 to 3); start in last project sentence + 1 tap; find older work 1 tap + word; merge into main 2 taps; restore before a message 2 taps; give to another agent 2 taps (unchanged).

## 5. Data

### Existing routes and types reused

- `GET /api/sessions`, `GET /api/sessions/{id}`, `POST /api/sessions/{id}/do`, `POST /api/sessions/{id}/seen`, WebSocket `/ws/sessions/{id}` (`work_updated`, `check_output`).
- `GET / POST / DELETE /api/sessions/{id}/checks`, `GET /api/sessions/{id}/clash`, `POST /api/sessions/{id}/fix`, `POST / DELETE /api/sessions/{id}/land`, `GET / PATCH /api/project`, `POST /api/sessions/{id}/restore`.
- `GET /api/sessions/{id}/changes` (extended), `POST /api/sessions/{id}/git/commit` (passes `only` and `excluded_parts`).
- Swift: `Work`, `WorkFact`, `WorkRow`, `WorkSteps`, `ChecksWork`, `ChecksWords`, `ClashWork`, `MainWork`, `Asked`, `ChangedFileItem`, `FileDiff`, `DiffPlace`, `DiffLine`.
- Python: `WorkRecord`, `Facts`, `CheckResult`, `Project`, `ProjectChange`, `WorkProjects`, `CheckList`, `Asked`, `ChatMessage`, `WorkChecks`, `WorkSteps`, `get_workspace_git_changes`.

### Integration of the two existing Python modules (on separate branches, not joined yet)

1. **`tests_guard.py`**: exposes `compare(before, after, task)` returning an object with `findings`.
   - **Called at**: `WorkChecker._round` (after checks end, before `WorkKeeper._look_now` finishes) and `WorkLander._checked` / `_land` (right before `merge`, against the checked `tree`).
   - **Inputs and scoping**: call `await agent.nets.begin(session.id, session.workspace_path)` first. If `record.start in (None, "")` (unborn repo), skip `compare` and store empty findings for `tree`. When `not record.is_copy`, pass only `record.touched` files so unrelated edits in shared folders never block a session. Always exclude `looks_secret(path)` paths. `task` is `agreed.goal` if set, else the first user message text.
   - **Required output (`findings`)**: items with `id: str`, `path: str`, `line: int | None`, `kind: "removed" | "skipped" | "weakened" | "emptied" | "xfailed" | "other"`, `severity: "block" | "warn"`, `summary: str`, `before_text: str`, `after_text: str`. Scrub `before_text`, `after_text`, and `summary` via `agent.nets.out_of(session.id, ...)`.
   - **Persistence and enforcement**: store `guard_tree` and `guard_findings` in `WorkRecord` (do not alter `engine/LocalStore` `CheckResult`, which reloads from the engine on refresh). Apply `guard_findings` in `work._checks` and `work._case` only when `record.guard_tree == facts.tree`. Any `"block"` finding takes precedence before `_failed_checks` and `_own_work`, sets `state: "needs_you"`, `why: "tests_bent"`, `next: "fix_checks"`, `also: ["show_changes", "show_checks"]`, and keeps `checks.state: "failed"` with `guard_blocked: n` so older apps decode `Work.Checks.State`.
   - **`Fix checks` and landing**: `WorkChecker.fix` includes active `guard_findings` in `words.fix_checks_message(...)` even when every command returned `"passed"`, raising `CheckProblem(words.NOT_OFFERED)` only when both command failures and active `guard_findings` are empty. For `POST /api/sessions/{id}/land`, `_is_offered` in `work_steps.py` rejects synchronously (raising `StepRefused`, returned as HTTP 409) when already `tests_bent`; if a block turns up mid-land inside `WorkLander._land`, it saves `guard_tree`/`guard_findings`, clears `landing_pending`, sets `is_news`, leaves `main` untouched, and exits asynchronously into `tests_bent`.
2. **"Read first" module** (exact module filename on its branch, see section 8): deterministic analyzer with no model call.
   - **Called at**: `WorkKeeper._look_now` (cached by `(base, tip, tree)` in `WorkRecord`) and returned on `GET /api/sessions/{id}/changes`.
   - **Inputs**: `before` = `record.start` / `facts.base`, `after` = current working `tree` (scoped to `record.touched` when `not record.is_copy`, excluding `looks_secret` paths), optional diff and test-file map.
   - **Required output**: `total_lines: int`, `first_lines: int`, `flags: list[{id, path, start_line, end_line, line_count, kind, summary, is_folded}]` where `kind` is `"packages" | "database" | "auth" | "network" | "untested_branch" | "moved"`. `moved` defaults to `is_folded: true`.

### Auto-fix round rules (in `work_keeper.py` and `work_checks.py`)

- Add ephemeral `Live.auto_fix_eligible: bool = False`. Set `True` only in `WorkChecker.after_run` (after a completed agent run with changed files). Clear to `False` in `after_typing`, `WorkLander._checked`, `WorkChecker.stop`, `checks_were_stopped`, and `Stop` (`⌘.`).
- Fire auto-fix only when all hold: `live.auto_fix_eligible`, `project.rounds > 0`, `record.fix_round < project.rounds`, `session.agent_mode not in ("ask", "plan")`, `record.limit is None`, no `"block"` finding for `facts.tree`, no clash with `main`, and failing checks are not `state == "blocked"` or `reason in ("no_program", "no_folder", "time", "old", "stopped")`.
- Reset `record.fix_round = 0` and `record.fix_tree = None` only when a person sends a message (`asked is None`, adding optional `asked: Asked | None = None` to `WorkKeeper.before_message`), when all chosen checks pass with no `"block"` finding, or when `record.start` advances. Never reset on `asked.auto == True`.
- On auto-fix: increment `record.fix_round`, set `fix_tree = facts.tree`, set `checks_follow = True` and `auto_fix_eligible = True`, and call `handle_user_message(..., asked=Asked(do="fix_checks", round=record.fix_round, of_rounds=project.rounds, auto=True))`.

### Part IDs, partial commits, and landing with excluded parts

- **Canonical `part_id`**: computed by the engine on real Git hunks (`-U3`, non-`ignore_space` diff) as SHA-256 of `(path, normalized_removed_lines, normalized_added_lines, occurrence_index)` without `@@` header offsets. Unrelated line shifts above the hunk and `?ignore_space=true` toggles keep the same `part_id`.
- **Single-part commit (`git_work.commit`)**: add optional `excluded_parts: dict[str, list[str]] | None = None`. Build the commit in a temporary `GIT_INDEX_FILE` initialized from `HEAD` (never altering the real repo index in shared folders): stage only `only` paths when given, apply only non-excluded hunks via `git apply --cached`, verify no secrets or nested repos, and commit. `git_api.py` passes `only=(None if session.is_in_copy else keeper.own_files(session.id))` and `excluded_parts=record.excluded_parts`.
- **Landing with excluded parts**: if `record.excluded_parts` is non-empty, `WorkLander._land` stops immediately before `commit` and raises `_NotLanded` naming the left-out file(s), with `also: ["show_changes"]` and `next: "land"`, never retrying `_TRIES` at `work_landing.py:228`. This keeps the working tree clean before `main` advances.
- **Undo for `undo_part`**: `POST /api/sessions/{id}/parts/undo` calls `take_snapshot(folder, session_id, f"part-{undo_id}")` (ref `refs/hypergravity/{session_id}/part-{undo_id}`), reverses only that server hunk via `git apply -R` after verifying `expected_hash`, and returns `undo_ref: "part-{undo_id}"`. `POST /api/sessions/{id}/restore` accepts `message_id: "part-{undo_id}"` (already valid under `^[A-Za-z0-9-]{1,64}$`).

### New fields, single stores, and secret redaction

- **`Project` (`projects.py`), `ProjectChange` and `ProjectPicture` (`work_projects.py`)**: add `rounds: int = 3` (clamped `0..3`; optional on `ProjectChange`). Include `"rounds"` in `WorkProjects.change`'s `model_dump(include=...)`.
- **`CheckList` (`work_checks.py` / `WorkCalls.swift`)**: add `rounds: int = 3` and `guard_findings: list[GuardFinding] = []` so `ChecksView` has both without loading `changes`.
- **`WorkRecord` (`work.py`, `session_work` table)**: add `fix_round: int = 0`, `fix_tree: str | None = None`, `agreed: Agreed | None = None`, `failed_tries: list[FailedTry] = []`, `guard_tree: str | None = None`, `guard_findings: list[GuardFinding] = []`, `read_first: ReadFirst | None = None`, `review: ChangeReview | None = None`, `fine_marks: dict[str, str] = {}` (`path -> sha256`, single authoritative store so `GET /changes` never blocks on the engine when offline), `excluded_parts: dict[str, list[str]] = {}`.
- **`Work.Checks` (`models.py` / `Work.swift`)**: add `guard_blocked: int = 0`, `guard_warned: int = 0`, `fix_round: int = 0`, `fix_rounds: int = 3`.
- **`Work._ORDER` (`work.py`)**: insert `"tests_bent"` right after `"lost"`.
- **`Asked` (`models.py` / `Asked.swift`)**: add `round: int | None = None`, `of_rounds: int | None = None`, `auto: bool = False`.
- **`line_comments` SQLite table (single authoritative store; no `messages.line_comments_json`)**: `(id TEXT PRIMARY KEY, session_id TEXT NOT NULL, path TEXT NOT NULL, line INTEGER, side TEXT NOT NULL, excerpt TEXT NOT NULL, body TEXT NOT NULL, created_at TEXT NOT NULL, sent_in_message_id TEXT, FOREIGN KEY (session_id) REFERENCES sessions(id) ON DELETE CASCADE)`. Index `(session_id, sent_in_message_id)`. Drafts have `sent_in_message_id IS NULL`. `agent.handle_user_message` and `_drain_steers` attach and mark drafts sent inside `BEGIN IMMEDIATE` **only when `asked is None`**. `db.list_messages` and `_row_to_message` join sent rows onto `ChatMessage.comments`.
- **Both local and external agents**: `conversation.py` adds `told_agreed(agreed)` and `told_comments(msg)` alongside `told_by_hand(msg)`. `conversation.write_out` includes them for local models, and `agents/run.py` (`prompt` and `catching_up`) includes them for Claude Code, Codex, and Antigravity.
- **Secret redaction and local consent**: reject/blank `excerpt` when `looks_secret(path)` on `POST /comments`, run `agent.nets.out_of(session.id, ...)` on `line_comments.excerpt`, outbound `work_review` prompts, and stored/broadcast `ChangeReview` fields. For `session.agent_id == "local"`, `POST /review` defaults to the local model and never sends a local session's diff to a cloud agent unless the person explicitly supplies `agent_id`.

### New and extended HTTP routes

All routes use `require_auth` (available on this Mac and every paired phone over the encrypted channel; agents launched by the helper get `403` via `callers`).

| Route | Auth | Body / Query | Response |
| --- | --- | --- | --- |
| `GET /api/sessions/{id}/changes` | mac + phone | `?ignore_space=bool` | Existing fields plus `tree`, `guard_findings`, `read_first`, `review` (with `is_stale: bool`), `comments`, `files[].content_hash`, `files[].is_fine`, `files[].parts` (`id`, `header`, `old_start`, `old_count`, `new_start`, `new_count`, `excluded`) |
| `GET /api/sessions/{id}/agreed` | mac + phone | none | `Agreed` (`goal`, `decisions`, `checks`, `updated_at`) + `failed_tries` |
| `PATCH /api/sessions/{id}/agreed` | mac + phone | `goal`, `decisions`, `checks`, `clear_failed_try_id` | Updated `Agreed` + `failed_tries` (`checks` updates project checks via `choose_in`) |
| `POST /api/sessions/{id}/comments` | mac + phone | `{path, line, side, excerpt, body}` | Created `LineComment` (scrubbed via `nets.out_of`) |
| `PATCH /api/sessions/{id}/comments/{cid}` | mac + phone | `{body}` | Updated `LineComment` |
| `DELETE /api/sessions/{id}/comments/{cid}` | mac + phone | none | `{"deleted": true}` |
| `POST /api/sessions/{id}/review` | mac + phone | `{agent_id?: str}` | `202` + `ChangeReview` (`state: "running"`), broadcasts `review_updated` |
| `DELETE /api/sessions/{id}/review` | mac + phone | none | Cancels running review, returns `ChangeReview` |
| `POST /api/sessions/{id}/parts/undo` | mac + phone | `{path, part_id, expected_hash}` | Saves `part-{undo_id}`, returns `{work, files, undo_ref}` (409 on hash mismatch) |
| `PATCH /api/sessions/{id}/parts/include` | mac + phone | `{path, part_id, included: bool}` | `{excluded_parts}` |
| `PUT /api/sessions/{id}/fine` | mac + phone | `{path, content_hash, fine: bool}` | `{path, is_fine, content_hash}` (409 if hash changed on disk) |

**JSON examples**

```json
// GET /api/sessions/{id}/agreed
{
  "goal": "Keep dates before 1970 and fail loudly on invalid input",
  "decisions": ["Use ISO-8601 strings in CSV", "Do not drop empty rows"],
  "checks": ["pytest"],
  "updated_at": "2026-12-25T17:40:02Z",
  "failed_tries": [{"id": "ft1", "summary": "Changed parser to int timestamps", "reason": "2 of 34 checks failed", "at": "2026-12-25T17:38:10Z"}]
}
```

```json
// Extra fields on GET /api/sessions/{id}/changes
{
  "tree": "9f2a1c",
  "guard_findings": [{"id": "g1", "path": "auth.test.ts", "line": 42, "kind": "weakened", "severity": "block", "summary": "Assertion replaced with constant true", "before_text": "expect(valid).toBe(true)", "after_text": "expect(true).toBe(true)"}],
  "read_first": {"total_lines": 420, "first_lines": 40, "flags": [{"id": "r1", "path": "package.json", "start_line": 12, "end_line": 14, "line_count": 3, "kind": "packages", "summary": "2 new packages", "is_folded": false}]},
  "review": {"state": "done", "agent_id": "claude", "tree": "9f2a1c", "is_stale": false, "summary": "Matches goal except empty dates silently return null.", "notes": [{"path": "importer.py", "line": 88, "kind": "gap", "text": "Empty date skips the error check."}]},
  "comments": [{"id": "c1", "path": "auth.test.ts", "line": 42, "side": "new", "excerpt": "expect(true).toBe(true)", "body": "Restore the real assertion", "created_at": "2026-12-25T17:42:00Z"}],
  "files": [{"path": "auth.test.ts", "status": "M", "diff": "...", "content_hash": "a1b2c3", "is_fine": false, "parts": [{"id": "h7f9", "header": "@@ -40,5 +40,5 @@", "old_start": 40, "old_count": 5, "new_start": 40, "new_count": 5, "excluded": false}]}]
}
```

```json
// WebSocket ServerEvent addition
{"type": "review_updated", "review": {"state": "running", "agent_id": "claude", "tree": "9f2a1c", "is_stale": false, "summary": "", "notes": []}}
```

### Engine commands (`engine/Sources/EngineKit/Engine.swift`)

Per `docs/plan/engine.md`, add `parts` and `undo_part` (plus optional `include` / `leave_out` helpers for Deckel parity) to `Engine.answer(_:id:)`. `parts` returns canonical server hunks with stable `part_id` values computed from normalized changed lines only. `undo_part` reverses one patch hunk via `git apply -R` after verifying `expected_hash`.

### Older helper behavior

All new fields decode with `c.kindly(...)` defaults (`nil` or `[]`). When an older helper omits them or returns `404`/`405` on new routes, apps hide the Step 3 controls and keep Step 1 and Step 2 views unchanged.

## 6. Words (drafts, voice per `docs/voice.md`)

| Place | Key / Name | Draft words |
| --- | --- | --- |
| `words.py` / `work.line` | `tests_bent` (1) | `Stopped: 1 check removed in {file}` |
| `words.py` / `work.line` | `tests_bent` (n) | `Stopped: {n} checks changed in {files}` |
| `words.py` / `work.line` | `rounds_exhausted` | `{failed} of {total} checks failed after {n} rounds` |
| `words.py` / `work.line` | `part_excluded` | `Not merged into {branch}, {n} part left out in {files}` |
| `words.py` / `Asked` | `fix_checks_auto` | `Asked agent to fix failed checks, round {r} of {max}` |
| `words.py` / `Asked` | `fix_checks_message` | Add: `Round {r} of {max}. Keep agreed decisions and do not weaken tests.` |
| `words.py` / sentence | `NOT_FINE_CHANGED` | `File changed since it was marked fine.` |
| `words.py` / sentence | `PART_CHANGED` | `This part changed on disk. Reload changes before taking it back.` |
| `Copy.Fact` | `guardBlocked` | `{n} blocked` |
| `Copy.Agreed` | `label` / `empty` / `edit` | `Agreed` / `No agreed goal yet` / `Edit` |
| `Copy.Agreed` | `goal` / `decisions` / `failed` | `Goal` / `Decisions` / `Tried and failed` |
| `Copy.Agreed` | `checks` / `save` / `cancel` | `Checks` / `Save` / `Cancel` |
| `Copy.Review` | `readFirst` | `{first} of {total} lines to read first` |
| `Copy.Review` | `packages` / `database` / `auth` | `New packages` / `Database change` / `Sign-in change` |
| `Copy.Review` | `network` / `untested` / `moved` | `New network address` / `Untested branch` / `Moved code folded` |
| `Copy.Review` | `reviewWith` / `reviewLocal` | `Review with {agent}` / `Review locally` |
| `Copy.Review` | `reviewing` / `stale` | `Reviewing changes against goal` / `Out of date after edits` |
| `Copy.Review` | `reviewAgain` / `stop` | `Review again` / `Stop` |
| `Copy.Review` | `noAgent` | `No ready agent on this Mac to review these changes.` |
| `Copy.Review` | `rounds` / `roundsNote` | `Automatic fix rounds` / `Sends failed checks back to the agent up to this many times.` |
| `Copy.Changes` | `hideSpaces` / `showSpaces` / `find` | `Hide spaces` / `Show spaces` / `Find` |
| `Copy.Changes` | `comment` / `commentCount` | `Comment` / `{n} line comment` (`comments`) |
| `Copy.Changes` | `takeBack` / `takeBackAsk` | `Take back part` / `Take back this part of {file}?` |
| `Copy.Changes` | `takeBackNote` | `Removes these uncommitted lines. A copy is saved first so you can undo.` |
| `Copy.Changes` | `undoPart` / `include` / `leaveOut` | `Undo` / `Include` / `Leave out` |
| `Copy.Changes` | `fine` / `unmark` | `Fine` / `Clear fine` |
| `hyg/words.py` | `HELP_EXT` | `hyg agreed`, `hyg review` (see piece 9 flags) |

## 7. Pieces to build

Each piece fits in one sitting (600 lines at most with tests). Pieces without shared dependencies run in parallel.

1. **Engine part operations** (`depends on: none`)
   - Done when: `parts` returns canonical non-`ignore_space` Git hunks with offset-independent `part_id`, and `undo_part` reverses one hunk via `git apply -R` after verifying `expected_hash`.
   - Files: `engine/Sources/EngineKit/Engine.swift`, `engine/Sources/EngineKit/Parts.swift` (new), `engine/DECKEL`, `engine/Tests/EngineKitTests/PartsTests.swift` (new).
   - Tests: `swift test` in `engine/` (single hunk undo, line-shift above preserves `part_id`, stale hash rejected, split-stop hunk stays one server hunk).
2. **Agreed state, `line_comments`, `rounds`, and agent injection** (`depends on: none`)
   - Done when: `agreed`, `failed_tries`, `line_comments` (single table joined onto `ChatMessage.comments`), and `Project.rounds` persist; `PATCH /api/project` saves `rounds`; `PATCH /agreed` edits `checks`; `line_comments` drain only when `asked is None` with `nets.out_of` redaction; both `conversation.py` and `agents/run.py` inject `agreed` and `comments`.
   - Files: `server/hypergravity_server/db.py`, `server/hypergravity_server/projects.py`, `server/hypergravity_server/work_projects.py`, `server/hypergravity_server/work_checks.py`, `server/hypergravity_server/models.py`, `server/hypergravity_server/work.py`, `server/hypergravity_server/work_agreed.py` (new), `server/hypergravity_server/work_api.py`, `server/hypergravity_server/agent.py`, `server/hypergravity_server/agents/run.py`, `server/hypergravity_server/conversation.py`, `server/tests/test_agreed.py` (new).
   - Tests: `pytest` in `server/tests/` (CRUD, `rounds` saved via `PATCH /api/project`, `asked` auto-fix leaves draft comments intact, external agent prompt includes `agreed` and `comments`, `looks_secret` excerpt blanked, agent caller gets 403).
3. **Join `tests_guard.py` and auto-fix rounds** (`depends on: 2`)
   - Done when: `tests_guard.compare` runs scoped to `record.touched` (skips unborn repos, scrubs via `nets.out_of`), stores `guard_tree`/`guard_findings` in `WorkRecord`, overrides `work._checks`/`work._case` into `tests_bent`, `WorkChecker.fix` sends guard findings when all commands pass, sync 409 and async abort block `land`, and `auto_fix_eligible` drives up to `Project.rounds` with proper reset rules.
   - Files: `server/hypergravity_server/tests_guard.py` (joined from its branch), `server/hypergravity_server/work_checks.py`, `server/hypergravity_server/work_keeper.py`, `server/hypergravity_server/work_landing.py`, `server/hypergravity_server/work_steps.py`, `server/hypergravity_server/words.py`, `server/tests/test_tests_guard_loop.py` (new).
   - Tests: `pytest` in `server/tests/` (20 bent shown and clear ones blocked, 20 honest pass, passing tests with block still send via `Fix checks`, shared folder ignores untouched file, unborn repo skipped, manual edit/land/ask/plan/stop/no_program never auto-fix, `fix_round` reset rules, exhausted wording gated).
4. **Join "read first" module, `changes` extensions, partial commits, and `fine`** (`depends on: 1, 2`)
   - Done when: `GET /changes` returns `tree`, `guard_findings`, `read_first`, `comments`, `content_hash`, `is_fine`, and canonical `parts` (with `?ignore_space=bool` in `tools.py`); `parts/undo` saves `part-{undo_id}` and restores via `/restore`; `git_work.commit` uses a temp `GIT_INDEX_FILE` honoring `only` and `excluded_parts`; `git_api.py` passes both; `WorkLander` aborts cleanly on `excluded_parts`; `WorkRecord.fine_marks` is the single store.
   - Files: read-first module (joined from its branch), `server/hypergravity_server/tools.py`, `server/hypergravity_server/main.py`, `server/hypergravity_server/git_api.py`, `server/hypergravity_server/git_work.py`, `server/hypergravity_server/work_landing.py`, `server/hypergravity_server/work_api.py`, `server/hypergravity_server/work_review.py` (new), `server/tests/test_review_parts.py` (new).
   - Tests: `pytest` in `server/tests/` (ordering, moved folding, `fine` cleared on 1-byte edit, `undo_part` hash mismatch 409 and `restore` undo, `ignore_space` keeps `part_id`, manual `git/commit` honors `only`/`excluded_parts`, `WorkLander` aborts without looping).
5. **Second-agent review route and prompt** (`depends on: 2, 4`)
   - Done when: `POST /review` runs read-only review respecting local-model consent, scrubs outbound/stored text via `nets.out_of`, emits `review_updated`, and computes `is_stale`.
   - Files: `server/hypergravity_server/work_review.py`, `server/hypergravity_server/work_api.py`, `server/hypergravity_server/words.py`, `server/tests/test_second_review.py` (new).
   - Tests: `pytest` in `server/tests/` (local session never routes to cloud without explicit `agent_id`, secret redacted, cancel stops agent, tree edit sets `is_stale`).
6. **Shared Swift models, API calls, and view-independent logic** (`depends on: none`, mirrors section 5 JSON)
   - Done when: `ReviewWork.swift`, `AgreedWork.swift`, `PartWork.swift`, and `ChecksWork.swift` decode kindly (`CheckList.rounds`, `CheckList.guardFindings`), `ChecksWords.init` reports `.blocked` before `.passed`, and part actions bind to server `part.id`.
   - Files: `shared/Models/Work.swift`, `shared/Models/WorkFacts.swift`, `shared/Models/Asked.swift`, `shared/Models/ProtocolModels.swift`, `shared/Models/ChecksWork.swift`, `shared/Models/AgreedWork.swift` (new), `shared/Models/ReviewWork.swift` (new), `shared/Models/PartWork.swift` (new), `shared/Networking/WorkCalls.swift`, `shared/Networking/SessionSocket.swift`, `shared/Design/Copy.swift`, `tests/Tests/SharedTests/ReviewWorkTests.swift` (new).
   - Tests: `swift test` in `tests/` (kind decoding, `ChecksWords` blocked over passed, `is_stale` review, server-hunk mapping independent of `FileDiff.stops`, round labels, comment batching).
7. **Shared transcript and Mac UI** (`depends on: 6`)
   - Done when: `ConversationView` renders Agreed strip, round labels, comment summary, and quick answers; `ChangesPage` renders Read first, recipient-named `Review with {Agent}`, Hide spaces, Find, line comments, server-hunk `Take back part` (`WindowModel.Ask.undoPart` + `Undo`), `Include`/`Leave out`, and `Fine`; `ChecksView` shows `guard_findings` and `rounds` picker.
   - Files: `shared/Transcript/ChecksView.swift`, `shared/Transcript/Bubbles.swift`, `shared/Transcript/WorkRowView.swift`, `shared/Transcript/Diff.swift`, `mac/Hypergravity/Views/ConversationView.swift`, `mac/Hypergravity/Views/SidePanel.swift`, `mac/Hypergravity/Views/SplitDiff.swift`, `mac/Hypergravity/Model/Conversation.swift`, `mac/Hypergravity/Model/WindowModel.swift`.
   - Tests: `xcodebuild test` in `mac/` (`ModelTests` for `WindowModel` / `Conversation` comment and part actions).
8. **iPhone UI** (`depends on: 6`, parallel with 7)
   - Done when: `ChatScreen` shows Agreed strip, quick answers, round labels, and pending comment count; `ChangesScreen` and `OpenFile` offer Read first, recipient-named `Review with {Agent}`, Hide spaces, Find, line comments, server-hunk `Take back part` sheet with `Undo`, `Include`/`Leave out`, and `Fine`.
   - Files: `ios/Hypergravity/Views/ChatScreen.swift`, `ios/Hypergravity/Views/ChangesScreens.swift`, `ios/Hypergravity/Views/WorkScreen.swift`, `ios/Hypergravity/App/ChatModel.swift`.
   - Tests: shared logic verified in piece 6 plus manual simulator check for Dynamic Type and 393 pt width.
9. **Terminal commands (`hyg`)** (`depends on: 2, 5`)
   - Done when: `hyg agreed [--goal TEXT] [--decision TEXT]... [--clear-failed ID] [--json] [SESSION]` reads or edits agreed state; `hyg review [--agent NAME] [--run] [--json] [SESSION]` prints `tests_guard` findings, `read_first` flags, and review notes (`--run` starts a review), exiting `0` when unblocked and `1` on any `"block"` finding or failure; `HELP` lists both.
   - Files: `server/hypergravity_server/hyg/__main__.py`, `server/hypergravity_server/hyg/work.py`, `server/hypergravity_server/hyg/words.py`, `server/tests/test_hyg_checked.py` (new).
   - Tests: `pytest` in `server/tests/` (flags, exit codes `0`/`1`, `--json`, agent caller refused).

## 8. Left out on purpose and open questions

- **Left out on purpose**: automatic second-agent review after every turn (would burn subscription limits silently; kept as one button); automatic clash resolution rounds (clashes involve two goals and stay person-triggered); a `"Done when"` input inside the message box (keeps the box at three choices per `README.md` rule 6; checks are edited in the Agreed strip or `ChecksView`); a new sidebar item or side-panel tab; a quiet-view settings screen; `clonefile` session copy setup (deferred to Step 6).
- **Open questions to settle when joining branches**:
  1. Exact filename and function signature of the "read first" module on its branch (must map to section 5 fields without adding a model call).
  2. Whether `tests_guard.compare(before, after, task)` accepts a `task` string or dict and how its `findings` serialize `"block"` vs `"warn"`; tune against the 20 bent / 20 honest corpus before enabling hard stops.
