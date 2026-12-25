# The engine: how Deckel's abilities get into Hypergravity

This is the technical part of the plan. What it is for stands in [README.md](README.md).

## The parts

```
iPhone  --+
Mac app --+-- HTTP and WebSocket -- helper (Python) -- JSON lines -- engine (Swift) -- Git, programs
hyg     --+
```

- The **engine** answers questions about folders. It knows Git, checks, saved states and running programs. It knows nothing about sessions, agents or phones, and it never talks to a network.
- The **helper** knows sessions and people. It asks the engine, puts the facts together into one state for each session, and does what was decided.
- The **apps and `hyg`** show what the helper says. The sentences come from the helper too, so all three say the same.

## Where the code comes from

`engine/DeckelCore` is a copy of the package `Packages/DeckelCore` from Deckel, with its tests. `engine/DECKEL` names the commit it was taken from. `engine/bring-deckel.sh <checkout>` copies a newer one and prints what is different.

Rules, so that the two apps stay one engine:
1. A fix or a new ability of the engine is made in `DeckelCore` and goes to both apps. Until it is in Deckel, it is listed in `engine/DECKEL` as a change of ours.
2. Deckel never gets agents, conversations, models or a phone. Hypergravity never gets a second way to do what the engine does.
3. The platform is lowered to macOS 14, since the app runs there.

`engine/Sources/hypergravity-engine` is the small program around it. `mac/make-app.sh` builds it, puts it next to the helper in `Contents/Resources/helper/bin` and signs it. From a checkout the helper finds it in `engine/.build`, or where `HYPERGRAVITY_ENGINE` says. Without it, everything that is there today goes on working, and the new parts are not shown.

Its own files (results of checks, saved states) are in `~/.hypergravity/engine`, never in the project.

## What is said between helper and engine

One JSON object per line. Every question has a number, every answer has the same.

```
> {"id": 7, "do": "facts", "path": "/work/harbor-api"}
< {"id": 7, "ok": {...}}
< {"id": 7, "error": "This folder is not under Git."}
< {"id": 8, "event": "output", "text": "test_importer.py ...."}      while a check runs
< {"event": "changed", "path": "/work/harbor-api"}                   after "watch"
> {"do": "cancel", "id": 8}
```

Questions run side by side. A line that cannot be read gets an error and does not end the program. When the helper closes its end, the engine stops what it started and ends.

| `do` | Asks for | Answer |
| --- | --- | --- |
| `facts` | `path`, `target` or none | One folder: `is_repo`, `root`, `branch`, `target`, `tip`, `tree` (a mark for the exact content, also of what is not committed), `files` with `path`, `kind`, `added`, `removed`, `committed` (everything that differs from where the branch left the target), `ahead`, `behind`, `clash` with the target (`files`, or none), `landed` (`state`, `lines`, `missing`, `lost_in`) |
| `clashes` | `paths` | Which of these folders change the same lines: `id`, `a`, `b`, `files`, `kind` (`lines` or `same_file`) |
| `clash` | `path`, `other` | Every place with both sides and what they came from |
| `project` | `path` | The whole picture: `target`, `pieces` (see below), `headline`, `last_merge` |
| `piece` | `path`, `id` | One piece: its commits, what merging it would do, lost lines with the commit that dropped them |
| `checks` | `path` | What can be run here: `id`, `name`, `command`, `is_ours`, `last` run and whether it is still true for the files |
| `run_check` | `path`, `check` | Runs it in a copy that is thrown away, for exactly this content. Lines as events, then the result with `passed`, `failed`, `seconds`, `first_failure` |
| `save_check`, `forget_check` | `name`, `command` | |
| `running` | `paths` | Programs and ports that belong to these folders: `pid`, `started_at`, `name`, `command`, `folder`, `ports`, `cpu`, `memory`, `is_left_over`, `runs_away` |
| `stop` | `pid`, `started_at`, `force` | Stops it with everything it started, and says whether the port is free |
| `saved`, `save`, `look_back`, `go_back` | `path`, `id`, `files` | Saved states: list, make, see what going back would change, go back. A copy is always made first |
| `parts`, `include`, `leave_out`, `undo_part`, `mark_fine` | `path`, `file`, `part` | Changes part by part |
| `watch` | `paths` | Says when files or branches there change |

A **piece** is anything on its way into the target: `id`, `kind` (`branch`, `folder`, `stash`, `saved`, `dropped`, `direct`), `title`, `branch`, `folder`, `stage` (`lost`, `committed`, `working`, `unclear`, `landed`), `note` in words, `clash`, `commits`, `open_files`, `lost_lines`, `landed_at`, `tip`.

## The state of a session

`SessionSummary` gets one new field, `work`. It is `null` from an older helper, and the apps then look as they do today.

```json
{
  "state": "ready",
  "why": "checked",
  "line": "34 checks passed, no clash.",
  "next": {"do": "land", "title": "Merge into main", "note": "Takes in 2 new commits from main first."},
  "changes": {"files": 4, "added": 55, "removed": 3, "open_files": 4, "commits": 0},
  "checks": {"state": "passed", "name": "pytest", "passed": 34, "failed": 0, "seconds": 12.1, "at": "2026-12-25T17:40:02Z", "first_failure": null},
  "clash": {"state": "none", "with": []},
  "main": {"state": "open", "branch": "main", "ahead": 1, "behind": 2, "lines": 55, "missing": 0, "at": null},
  "landing": null
}
```

`state` is one of four, and `why` says which case:

| `state` | `why` | `line`, for example | `next` |
| --- | --- | --- | --- |
| `needs_you` | `approval` | Wants to run `npm test` | answer it |
| | `question` | Asks which date format to use | answer it |
| | `limit` | Claude Code has reached its limit until 4:00 PM | go on with another worker |
| | `failed` | It stopped with an error: … | try again |
| | `checks_failed` | 2 of 34 checks failed | `fix_checks`, Let it fix them |
| | `clash` | Changes the same lines as Rate limits, in router.ts | `fix_clash`, Let it sort it out |
| | `lost` | 12 lines are missing from main | `show_lost`, Show them |
| `working` | `writing`, `checking`, `landing`, `waiting` | Runs the checks, 12 s | |
| `ready` | `unchecked` | 4 files changed, not checked yet | `check`, Run the checks |
| | `checked` | 34 checks passed, no clash | `land` or `commit` |
| | `no_checks` | 4 files changed | `land` or `commit` |
| | `committed` | 2 commits are only on this Mac | `push`, `land` or `pull_request` |
| | `request_open` | Pull request 214 is open | open it |
| `done` | `answered` | Answered | |
| | `in_main` | All 55 lines are in main | `clean_up`, only for its own copy |
| | `stopped` | Stopped after 3 of 5 steps | |

Rules:
- **A question stays a question.** Only a session that changed files gets `changes`, `checks`, `clash` and `main`. What it changed is known from the files before and after each run, so work of others in the same folder does not count as its own.
- The first line of the table that fits wins, from top to bottom.
- A result of a check counts only for exactly the content it ran on. After any change it is `old`, and the session is `unchecked` again.
- What is not known yet is said: `"state": "looking"`. Nothing is guessed.
- For work in the folder itself on the main branch, `next` is `commit`, and it is in main once it is committed there.

## Routes

| Route | Does |
| --- | --- |
| `GET /api/sessions`, `GET /api/sessions/{id}` | as before, with `work` |
| `GET /api/sessions/{id}/checks` | what can be run, the last results, the output of the last or running one |
| `POST /api/sessions/{id}/checks` | `{"check": id or null}` runs one, or all that are chosen for the project |
| `DELETE /api/sessions/{id}/checks` | stops them |
| `GET /api/sessions/{id}/clash` | both sides of every place |
| `POST /api/sessions/{id}/fix` | `{"what": "checks" or "clash"}` gives the facts to the worker as a message |
| `POST /api/sessions/{id}/land` | `{"message": …}` commits, takes in what is new in main, checks again, merges, looks whether every line arrived |
| `DELETE /api/sessions/{id}/land` | takes it out of the line, or stops before the merge |
| `POST /api/sessions/{id}/clean-up` | removes its own copy and branch, only when all of it is in main |
| `GET /api/projects` | the folders with sessions, with how many need you, work, are ready |
| `GET /api/project?path=` | the picture, what lies around, what runs, the choices for the project |
| `PATCH /api/project?path=` | `checks` (which), `checks_by_itself`, `rounds`, `lands_by` (`merge` or `pull_request`) |
| `GET /api/project/piece?path=&id=` | one piece in full |
| `GET /api/running`, `POST /api/running/stop` | programs and ports |

WebSocket of a session: `work_updated` with the new `work`, `check_output` with the lines of a running check.

## When it looks

- After a run ends, after a commit, push, merge or restore, and when the engine says that files changed, at most once a second for each folder.
- Facts of a folder come first, since they are quick. Clashes between folders of one project next. The whole picture of a project only when somebody looks at it, or once an hour.
- One question to the engine at a time for each project, so that a large repository never keeps the Mac busy. What was found is kept with `tip` and `tree`, and not asked again while both are the same.

## Landing

One at a time for each project, in the order they were sent. Every step shows as `landing: {"step": …, "line": …, "place": 2}`.

1. Commit what is open, with the message from the person or the title.
2. Look for a clash with main as it is now. If there is one, stop: `needs_you`, `clash`. Nothing was changed.
3. Take in main, if it has something new, as a merge in the copy.
4. Run the chosen checks for exactly this content. If one fails, stop: `needs_you`, `checks_failed`. Main was not touched.
5. Merge into the folder it came from. That folder has to be on main and may have open files only where the merge does not touch them.
6. Ask the engine whether every line arrived. If not: `needs_you`, `lost`, with the lines and the commit that dropped them.

If main moved between 2 and 5, it starts again at 2, three times at most.

## Letting it fix something

`fix` sends a message that the person can read in the conversation. For checks: which failed, the first failure, and that tests may not be removed or skipped to get there. For a clash: both sides of every place, what the other work is for in one sentence, and that both goals have to hold. After the run the checks run again. This repeats up to `rounds` times (3), then it is `needs_you`.

## Safety

- Checks are commands from the project. They run only after a person has chosen them once for this project, in the app or with `hyg`. Agents cannot choose them. They run in the sandbox when the session does.
- The engine gets paths only from the helper, and the helper only passes folders of sessions and their projects.
- `clean-up` asks the engine first and refuses while a line is missing or a file is open.
- `stop` needs the start time as well as the number, so that a number that was given to another program in the meantime does not end that one.

## Tests

- `DeckelCore` brings its own tests. They run with macOS 14 as the platform.
- The engine: every question against real small repositories, two at the same time, a broken line, the helper going away during a check.
- The helper: the table above, row by row, with a real engine and real repositories. Landing with main moving in between, with a clash, with failing checks, with a folder that has open files. A session that only asked. Two sessions in one folder.
- `hyg`: `hyg ls` with states, `hyg check`, `hyg land`, `hyg project`.
- Time: `facts` in a repository with 20,000 files under a second. A session list of 200 does not wait for the engine.
