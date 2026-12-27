# The engine: how Deckel's abilities get into Hypergravity

This is the technical part of the plan. What it is for stands in [the design notes](../contracts.md).

## The parts

```
iPhone  --+
Mac app --+-- HTTP and WebSocket -- helper (Python) -- JSON lines -- engine (Swift) -- Git, programs
hyg     --+
```

- The **engine** answers questions about folders. It knows Git, checks, saved states and running programs. It knows nothing about sessions, agents or phones, and it never talks to a network.
- The **helper** knows sessions and people. It asks the engine, puts the facts together into one state for each session, and does what was decided.
- The **apps and `hyg`** show what the helper says. The sentences come from the helper too, so all three say the same. Every text a person reads is in one file, `server/hypergravity_server/words.py`, with a comment that says when it is shown. The words in this plan are only examples, and an app never looks into them: it goes by `state`, `why` and `do`.

## Where the code comes from

`engine/DeckelCore` is a copy of the package `Packages/DeckelCore` from Deckel, with its tests. `engine/DECKEL` names the commit it was taken from. `engine/bring-deckel.sh <checkout>` copies a newer one and prints what is different.

Rules, so that the two apps stay one engine:
1. A fix or a new ability of the engine is made in `DeckelCore` and goes to both apps. Until it is in Deckel, it is listed in `engine/DECKEL` as a change of ours.
2. Deckel never gets agents, conversations, models or a phone. Hypergravity never gets a second way to do what the engine does.
3. The platform is lowered to macOS 14, since the app runs there.

`engine/Sources/hypergravity-engine` is the small program around it. `mac/make-app.sh` builds it, puts it next to the helper in `Contents/Resources/helper/bin` and signs it. From a checkout the helper finds it in `engine/.build`, or where `HYPERGRAVITY_ENGINE` says. Without it, everything that is there today goes on working: every session still has its state, and `changes`, `checks`, `clash` and `main` are `null`.

Its own files (results of checks, saved states) are in the folder `engine` next to the helper's database, normally `~/.hypergravity/engine`, never in the project. For folders without Git, the helper keeps how they were in the folder `kept` beside it.

## What is said between helper and engine

One JSON object per line. Every question has a number, every answer has the same.

```
> {"id": 7, "do": "facts", "path": "/work/harbor-api"}
< {"id": 7, "ok": {...}}
< {"id": 7, "error": "The folder is not there any more.", "why": "no_folder"}
< {"id": 8, "event": "waiting"}                                      while a check has to wait
< {"id": 8, "event": "started"}                                      when it begins
< {"id": 8, "event": "output", "text": "test_importer.py ...."}      while a check runs
< {"event": "changed", "path": "/work/harbor-api"}                   after "watch"
> {"do": "cancel", "id": 8}
```

The text of an error is for the log. `why` is for the helper: `no_folder`, `no_commit` (Git does not have the `tip` that was asked for any more), `no_check`, `not_ours` (a check that nobody wrote cannot be taken away), `outside` (of the project), `not_comparable`, `not_running`, `no_state`, or nothing.

Questions run side by side. A line that cannot be read gets an error and does not end the program. When the helper closes its end, the engine stops what it started and ends.

| `do` | Asks for | Answer |
| --- | --- | --- |
| `facts` | `path`, and if wanted `target`, `from`, `tip`, `files`, `seconds` (the longest it may take) | One folder: `is_repo`, `root`, `project` (the main folder of the repository), `branch`, `is_own_folder` (a second folder of the repository, not the main one), `target`, `target_tip`, `tip`, `tree` (a mark for the exact content, also of what is not committed), `base` (where the work starts), `files` with `path`, `old_path`, `kind`, `added`, `removed`, `committed` (2,000 at most, `more_files` counts the rest), `added` and `removed` of all, `open_files`, `commits`, `ahead`, `behind`, `remote`, `unpushed`, `clash` (the files that clash with the target, an empty list for none, left out when Git could not try it), `same_files` (changed on both sides, but not in the same lines), `landed` (`state`: `nothing`, `open`, `arrived`, `lost` or `unclear`, `lines`, `missing`, `changed`, `lost_in`, `at`, `tip` (the commit where the work ended, the folder can be further on), `is_complete`, see "What counts as arrived"), `results` (of checks, for exactly this content), `left_out` (see below). A merge under way counts as made, and its files with both sides in them are in `clash`. A folder without Git answers with `is_repo: false` and nothing else. `files` limits it to these, for a folder that several share. `from` says where the work started, for work that went into the target without a merge |
| `touched` | `path`, and if wanted `since`, `until` (seconds since 1970), `from` | What changed in a folder in that time: `files` that Git does not have like this yet, `committed` (files of the commits that were made then, after `from`), `gone` (files that are missing now), `tip`, `root`. This is how a session gets what its commands changed. Without a time it only says how the folder is, before a command runs |
| `clashes` | `paths` | Which of these folders change the same: `a`, `b`, `files` (the same lines, so Git cannot join them), `same_files` (the same files, in other lines). In the middle of a merge a folder counts as it was before |
| `clash` | `path`, `other` (a folder or a branch) | `places`, each with both sides, what they came from and the lines around it, and `whole_files` where there is only one or the other |
| `project` | `path`, `target`, `seconds` | The whole picture: `root`, `target`, `target_tip`, `pieces` (see below, 100 landed ones at most, `more_landed` counts the rest), `landed_this_week`, `last_merge`, `is_complete` |
| `piece` | `path`, `piece`, `from`, `target` | One piece: `id`, `branch`, `folder`, `state`, `commits` (`commit`, `title`, `author`, `at`, `added`, `removed`), `lost` (`path`, `kind`, `line`, `lines`, `more_lines` when the list is cut, `is_back` for lines that were deleted and are there again, `lost_in`), `landed_by`, `clash`, `files`, `added`, `removed`, `open_files`, `behind`, `is_complete` |
| `checks` | `path` | What can be run here, an empty list without Git: `id`, `name`, `command`, `folder`, `is_ours` (written by a person), `last` result and `is_current`, whether it is still true for the files |
| `run_check` | `path`, `check` or `name`, `command` and `folder`, `sandbox` | Runs it for exactly this content, with events meanwhile. Then the result: `id`, `check`, `name`, `state` (`passed`, `failed`, `stopped`, `blocked` when it could not start, `old` when files changed while it ran in the folder itself), `reason` (`time`, `no_program`, `no_folder`), `is_counted`, `passed`, `failed`, `skipped`, `seconds`, `started_at`, `ended_at`, `first_failure`, `failures` (their names), `where`, `tree`, `output` without colors |
| `save_check`, `forget_check` | `path`, `name`, `command`, `folder` or `check` | The check |
| `running` | `paths` | `programs`: one entry for a program with all it started: `pid`, `started_at`, `seconds`, `name`, `command`, `folder`, `ports`, `cpu`, `memory`, `is_agent`, `is_left_over`, `runs_away`. An error when the Mac is too busy to say |
| `stop` | `paths`, `pid`, `started_at`, `force` | Stops it with everything it started: `name`, `has_ended`, `left` (`pid`, `name`), `ports` (`port`, `is_free`, `held_by`) |
| `saved`, `save`, `look_back`, `go_back` | `path`, `label`, `state`, `files` | Saved states. List: `states` with `id`, `title`, `kind` (`by_hand`, `by_itself`, `before`), `at`, `branch`, `tree`, `files`. What going back would change: `changes` (`path`, `kind`), `branch_moved`. Go back: `files`, `moved_aside`, `moved_to`, `before`. A copy is always made first |
| `watch` | `paths` | Says when files or branches there change. A new list takes the place of the one before. That a branch moved is only seen in the main folder of the project, so the helper watches that one too, and goes on with it when the work is in main, since a merge can still drop its lines |
| *step 3:* `parts`, `include`, `leave_out`, `undo_part`, `mark_fine` | `path`, `file`, `part` | Changes part by part |

`id` is always the number of the question. What a question is about has a name of its own: `piece`, `state`, `check`.

**Folders with thousands of new files.** When Git does not know more than 500 files, or more than 100 MB of them, they are counted and not read, so that `facts` stays quick. First those in folders that tools fill (`.build`, `node_modules` and so on), then the folder with the most of them, then single large ones. `left_out` has `files` and `places`. They are never committed by themselves, and in the copy for a check they are there as a clone.

A **piece** is anything on its way into the target: `id`, `kind` (`branch`, `folder`, `stash`, `saved`, `dropped`, `direct`), `title`, `branch`, `folder`, `agent`, `stage` (`lost`, `committed`, `working`, `unclear`, `landed`, in this order), `clash` (`piece`, `files`), `commits`, `open_files`, `lost_lines`, `lost_files`, `landed_at`, `tip`, `changed_later`, `is_complete`.

### What counts as arrived

The engine never searches for text that looks the same. Work that the target contains is **followed**: from the commit where it ended, commit by commit, each line keeps its place through everything that changes around it. So a line is there, or one commit took it out, and only that commit needs an explanation. A line that moved, was wrapped by a formatter or went to another file is followed there.

- **`open`**: nothing of it, or not all of it, was merged yet. That is also the state when an earlier part went in and got lost meanwhile. The truth about that part is told as soon as everything has gone in.
- **`arrived`**: every line was in the target. What a commit on top of that changed or removed is only counted, in `changed`. Whoever made that commit had the work in front of them, so once it was there, it stays there. The same goes for a merge when both of its sides had the lines.
- **`lost`**: a merge or somebody who solved a clash left lines out that one side had never seen. A revert took them back. An old copy of a file, or the file of a branch without the work, was written over them. Or the history of the target was replaced by one without the merge. `missing` counts the lines, `lost_in` names the commit. A new line and the old one that stands in its place again are one missing line. A line that the work had moved, and that is back in its old place, counts once too.
- **All ways into the target count.** With `from` (where the work started), `facts` looks at every time that the work went in, not only at the last one: merges, moving on without a merge, and commits that were made right in the folder of the target. The helper always gives `from`.
- **Without a history to follow** (merged as one commit, picked, or only the same files), text is compared, and strictly. A line counts when it stands there as a whole line, at least as often as in the work, more often than before the work, and at the same place. An import may stand anywhere in the file. Or the same words were only wrapped differently, so the lines next to it hold the rest of the same statement. The same words inside of another line or behind a comment sign are not it.
- **A copy that took the target in** (merged it, was put on top of it or was reset to it) still has its work, also when that had gone in as one commit. From the commit of the target that the copy took in, the work is followed like any other, so a merge that drops its lines later is told (not one that drops nothing but blank lines or lone brackets, since nobody can say whose they were). What the copy and somebody else had made the same is the work of both. It is told too when the copy took in a target in which the lines were dropped already: then nobody has them any more. What the copy had before a rebase or a reset stands in Git's own record of the folder (`git reflog`). When that is gone, `facts` says `nothing`, and the helper asks once more with `tip`, the last commit whose lines it had found in the target. If Git has cleaned that commit away, the answer is `unclear`, never `arrived`.
- **What only came in is nobody's work here.** A copy that did nothing but take the target in answers `nothing`.
- **Not certain is never `arrived` with all lines.** When a commit on top of the work changed something and does not say why, the line counts as `changed`. So does a line that has other punctuation now: other quotes, a semicolon more or a comma less can be a formatter, and can be a fault. Only spacing makes no difference, and the comma after the last entry of a list that got other line breaks.
- **What a merge left out counts to the letter**, also blank lines, lone brackets, spaces and permissions, as long as exactly the old text still stands at that place. A third spelling is a formatter, and no loss. When a whole block is missing, its blank lines count too.
- **`unclear`**: the target has something else there, and the history does not say why. It is never called a loss, and never called arrived.
- **What Git is told about files plays no part.** `-diff` in `.gitattributes`, as for lock files, does not turn a text into something that cannot be compared. A clone without its old history only matters when the part is missing in which the work was made.
- **`is_complete: false`**: there was not enough time. That is no answer. The helper asks again with more time, twice, and offers nothing meanwhile that would remove the copy.

### How a check runs

- In a **copy** that is thrown away, with exactly this content, so that nobody writes into it meanwhile and the check writes nothing into the project.
- What Git ignores is needed there too: `node_modules`, `.venv`, `vendor`, `target` and so on. It comes over as a clone of the file system (`clonefile`), which takes no space and no download. What the check writes into it stays in the copy. A piece in its own copy that has no such folders uses those of the main folder.
- The copy is made on the disk of the project. Only where that disk cannot make clones, the check runs in the **folder** itself, and `where` says so. A result from there counts only if the files were the same before and after.
- With `sandbox`, a check may write only into its copy. The rules get the two places as the parameters `FOLDER` and `SCRATCH`.
- A tool that counts a failed test has failed, whatever its exit code says.
- The copy has a new path each time, so what a build notes with complete paths is built again. That is so for Swift packages and Xcode projects.
- At most two at a time on the whole Mac. One, when less than 6 GB of memory is free or the load is above the number of cores. The others wait and say so.

## The state of a session

`SessionSummary` gets one new field, `work`. It is `null` only from an older helper, and the apps then look as they do today.

```json
{
  "state": "ready",
  "why": "checked",
  "line": "34 checks passed, no clash",
  "next": {"do": "land", "title": "Merge into main", "note": "Takes in 2 new commits from main first", "quiet": false},
  "also": [{"do": "pull_request", "title": "Pull request"}],
  "order": 98237441512034,
  "seen": false,
  "asks": null,
  "changes": {"files": 4, "added": 55, "removed": 3, "open_files": 4, "commits": 0, "left_out": null},
  "checks": {"state": "passed", "name": "pytest", "passed": 34, "failed": 0, "seconds": 12.1, "at": "2026-12-25T17:40:02Z", "first_failure": null, "where": "copy"},
  "clash": {"state": "none", "with": []},
  "main": {"state": "open", "branch": "main", "ahead": 1, "behind": 2, "lines": 55, "missing": 0, "at": null, "piece": "worktree:/…/harbor-api-3f2a1c"},
  "request": null,
  "limit": null,
  "landing": null
}
```

`state` is one of four, and there is never a fifth. `why` says which case. The first line that fits wins, from top to bottom, and the order of the lines is a rule of its own: **what is under way stays `working`**, also when a clash or a used up limit turns up meanwhile. Only an open question stands above it.

| `state` | `why` | `line`, for example | `next` | `also` |
| --- | --- | --- | --- | --- |
| `needs_you` | `approval` | Deletes 14 files in dist | `allow` "Allow" | `refuse` "No", `always_allow` "Always here" |
| | `question` | Which date format should it use? | `answer` "Answer" | |
| `working` | `landing` | Looks for every line in main | `stop` "Stop" | |
| | `writing` | Writes importer.py, step 3 of 5 | `stop` "Stop" | |
| | `checking` | Runs pytest | `stop` "Stop" | |
| | `waiting` | Waits for other checks | `stop` "Stop" | |
| `needs_you` | `lost` | 12 lines did not arrive in main | `show_lost` "Show them" | |
| | `not_landed` | Not in main yet: open changes in router.ts | `land` "Try again" | |
| | `limit` | Claude Code starts again at 4:00 PM. Codex has 71% left | `switch` "Use Codex" | `wait` "Go on at 4:00 PM" |
| | `clash` | Main changed the same lines, in router.ts | `fix_clash` "Sort it out" | `show_clash` "Show both" |
| | `checks_failed` | 2 of 34 checks failed | `fix_checks` "Fix them" | `show_checks` "Show them" |
| | `failed` | Stopped: LM Studio is not running | `retry` "Try again", or `go_on` "Go on" | |
| | `stopped` | You stopped it at step 3 of 5, 2 files changed | `go_on` "Go on" | `go_back` "Undo changes" |
| `working` | `request_open` | Pull request 214 waits for a review | `open_request` "Open it", quiet | |
| `ready` | `request_open` | Pull request 214 can be merged | `open_request` "Open it" | |
| | `unchecked` | 4 files changed, not checked yet | `check` "Run checks" | `land` "Merge into main" |
| | `checked` | 34 checks passed, no clash | `land` "Merge into main", or `commit` "Commit" | `pull_request` "Pull request" |
| | `no_checks` | 4 files changed, no checks chosen | `land` or `commit` | `choose_checks` "Choose checks" |
| | `committed` | 2 commits are only on this Mac | `push` "Push", or `land` | `pull_request` "Pull request" |
| | `changed` | 2 files changed in my-site | `show_changes` "Look at them" | `go_back` "Undo changes" |
| | `answered` | Answered, not read yet | none | |
| `done` | `in_main` | All 55 lines are in main | `clean_up` "Remove its copy", quiet, only for its own copy | `push` "Push main" |
| | `changed` | 2 files changed in my-site | `show_changes` "Look at them", quiet | `go_back` "Undo changes" |
| | `answered` | Answered | none | |
| | `stopped` | You stopped it, nothing was changed | `go_on` "Go on", quiet | |
| | `new` | Nothing asked yet | none | |

Where the table says main, the words have the real name of the branch: "Merge into develop". For a copy that is the branch it was made from, otherwise the main branch of the repository.

### Rules

- **A question stays a question.** Only a session that changed files gets `changes`, `checks`, `clash` and `main`.
- **Only its own changes.** In its own copy everything counts, since nobody else is there. In a folder that is shared, a file counts when one of its tools named it, or when it changed while one of its commands ran. What a person, a build or another session changes there does not. `GET /api/sessions/{id}/changes` says it for each file: `is_own`, or `null` for a session from before this version, where nobody took notes.
- **A piece of work ends when it is in main.** The next message then begins a new one, and only what it changes counts.
- **Lost is lost, and nothing else.** What counts as arrived stands above. When the history of main was replaced, `land` is offered to merge it again. In every other case only a person can say whether the loss was meant.
- **A clash needs a person only when it is with main**, and only when Git really cannot join the lines (`kind: "lines"`). A clash with other work that is not in main yet holds nobody up, because whoever goes first has no problem: the state stays as it is, `line` says it ("34 checks passed. Clashes with Rate limits"), and the note at `land` says what follows ("Rate limits then has to take it in"). `same_file` is only a fact.
- **A result of a check counts only for exactly the content it ran on.** After any change it is `old`, and the session is `unchecked` again. A merge of main into it is a change as well.
- **What is not known yet is said**, but only inside of `checks`, `clash` and `main`: `"state": "looking"`. Nothing is guessed, and `state` itself is never "looking".
- **An answer that nobody has read is not done.** `answered` and `changed` are `ready` until a person has looked, on any device, and `done` after that. Sessions from before this version count as read. `seen` turns to false when a run ends, when a question comes up, and when a clash or lost lines turn up later. An app that has the session open sends `seen` after each `work_updated` with `seen: false`. Whoever writes a message has seen what was there.
- For work in the folder itself on the main branch, `next` is `commit`. It is in main once it is committed there, and `committed` until it is pushed, if there is a server.
- **A folder without Git gets no word about Git.** No commits, no main, no branches: `changed`, and `clash` and `main` are `null`. How the files were before is kept in a hidden store next to the helper's database, so "Undo changes" works there too. A folder that is too large for that (more than 20,000 files or 500 MB, without what tools make again) has no "Undo changes".

### Values

- `next`: `do`, `title` (three words at most), `note` (one more sentence, or `null`), `quiet` (plain words, not the filled button). `agent` for `switch`. `next` is `null` when there is nothing to do.
- `also`: the other choices beside it, two at most, in this order. Always plain words.
- `line`: 60 characters at most, no period at the end, the important words first, because the iPhone cuts the end. Code stands between backticks.
- `order`: a whole number, smaller is higher in the list. First what needs a person, the quick ones on top (`approval`, `question`, `limit`, `lost`, `not_landed`, `clash`, `checks_failed`, `failed`, `stopped`), then `ready`, `working`, `done`. Within each, the newest first.
- `asks`: what an open question is about: `kind` (`approval` or `question`) and its `id`.
- `changes`: `files`, `added`, `removed` (both `null` when nobody knows them), `open_files` (not committed), `commits`, `left_out` (`files` and `places`, or `null`).
- `checks`: `null` in a folder without Git, since a result has to belong to one content.
- `checks.state`: `none` (no checks chosen for this project), `looking`, `waiting`, `running`, `passed`, `failed`, `old` (files changed since, and `also` offers to run them again), `stopped`. `passed` and `failed` count single tests where the output tells them, and one for each check where it does not. `at` is when it ended, or when it started while it runs. `first_failure` is text, three lines at most.
- `clash`: `state` is `none`, `lines`, `same_file` or `looking`. `with` has `id` (a session, or `null`), `title`, `files`, `kind` and `is_main`.
- `main.state`: `open`, `in_main`, `lost`, `unclear` (it was merged, but the files were changed so much since that it cannot be proven. The session is `done`, `in_main`, and the line says so) or `looking` (also when a look ran out of time). `lines`, `missing`, `changed` (by later commits, which is no loss). `at` is when it arrived. `piece` is the id for `GET /api/project/piece`.
- `request`: a pull request that belongs to it: `number`, `url`, `state` (`open`, `merged`, `closed`), `failed` (checks on GitHub), `waits_for` (`checks`, `review`, `changes`, `clash`, `draft` or `null`). `pull_request` is offered only when the server is GitHub and `gh` is installed.
- `limit`: `agent`, `name`, `until` (or `null` when nobody said when), `goes_on` (true while it waits for that time).
- `landing`: `step`, `line`, `place` (1 is its turn), `at`.

### What a step does

`POST /api/sessions/{id}/do` with `{"do": "land"}` does any step that needs nothing more from a person, and answers with the new `work`. It does only what `next` and `also` offer at that moment. If something has changed meanwhile, it answers 409 with a sentence and the new `work`, and nothing happens. So an app that shows an old state cannot merge something nobody has seen. An app sends `why` along as well, the case it shows, and then the step is refused when the case is another one by now. `allow`, `refuse` and `always_allow` need `asks`, the id of the question. `message` is for `commit` and `land`.

A message that a button wrote (`fix_checks`, `fix_clash`, `go_on`) has `asked`: `do` and, for a clash, `branch`. The apps show it as what it is, not as something the person has written.

| Done by the helper | |
| --- | --- |
| `allow`, `refuse`, `always_allow` | answers the open question for a yes. The apps can use the route for approvals as well |
| `stop` | stops whatever goes on: the worker, the checks, the way into main, the waiting |
| `go_on`, `retry` | sends "Go on with what is still open." |
| `switch` | gives it to the other worker and goes on |
| `wait` | goes on by itself when the limit starts over |
| `check`, `fix_checks`, `fix_clash`, `land`, `push`, `clean_up` | see the routes |
| `commit` | with `message`, or the title |

| Opened by the app | |
| --- | --- |
| `answer`, `show_checks`, `choose_checks`, `show_clash`, `show_changes` | the place where it stands |
| `show_lost` | the piece `main.piece` |
| `go_back` | what would change, then `POST /api/sessions/{id}/restore` |
| `pull_request`, `open_request` | the sheet for a new one, or the page on the web |

## Yes and no

- An approval says **what is at stake** when that is known: "Deletes 14 files in dist". Otherwise what it wants: "Wants to run `npm test`".
- **"Always here"** is the decision `approve_always`. It is for commands only, for exactly the same text of the command, in the same project, nothing looser. It is kept for the project, stands in `GET /api/project` as `always_allowed`, and can be taken away with `PATCH`. It does not count in Ask and Plan, and never for changes to files that can start programs later. When it is given, open questions in other sessions of the same project with exactly the same command are answered too.
- **"Go on at 4:00 PM"** is offered only when that time is known. It is kept, so it also works after a restart of the helper, and right away if the time has passed meanwhile. Until then the session is `working`, `waiting`: "Goes on at 4:00 PM". If the limit is still used up then, it waits for the next time once more and says so.

## Routes

| Route | Does |
| --- | --- |
| `GET /api/sessions`, `GET /api/sessions/{id}` | as before, with `work` |
| `POST /api/sessions/{id}/do` | does one of the steps that are offered |
| `POST /api/sessions/{id}/seen` | a person has looked at the newest state |
| `GET /api/sessions/{id}/checks` | `checks`: what can be run, each with `is_ours`, `is_chosen` and its last `result`: `state`, `line` in words, `is_old`, `passed`, `failed`, `skipped`, `seconds`, `at`, `first_failure`, `failures`, `reason`, `where`, `output`. `by_itself` |
| `POST /api/sessions/{id}/checks` | `{"check": id or null}` runs one, or those of the chosen ones that have not passed for this content. `{"trust": [ids or {"name", "command", "folder"}]}` chooses them for the project and runs them. Answers with the same list |
| `DELETE /api/sessions/{id}/checks` | stops them |
| `GET /api/sessions/{id}/clash?with=` | both sides of every place, with main or with another session: `places` (`id`, `path`, `before`, `base`, `first`, `second`, `after`, `first_start`, `second_start`; `first` is always this session) and `whole_files`. 409 when there is nothing to compare |
| `POST /api/sessions/{id}/fix` | `{"what": "checks" or "clash"}` gives the facts to the worker as a message, one round |
| `POST /api/sessions/{id}/land` | `{"message": …}` commits, takes in what is new in main, checks again, merges, looks whether every line arrived |
| `DELETE /api/sessions/{id}/land` | takes it out of the line, or stops before the merge |
| `POST /api/sessions/{id}/clean-up` | removes its own copy and branch, only when all of it is in main. The conversation stays. A new message gets a new copy at the same place, and until then `workspace_path` equals `copy_of` |
| `DELETE /api/sessions/{id}` | as before. `kept` says why its copy stays, `note` that the copy is in the Trash |
| `GET /api/projects` | the folders with sessions: `path`, `name`, `needs_you`, `ready`, `working`, `done`, `updated_at` |
| `GET /api/project?path=` | the picture: `headline` and `detail` in words, `target`, `has_git`, `pieces`, `more_landed`, `last_merge`, `programs`, and the choices: `checks`, `checks_by_itself`, `lands_by`, `takes_requests`, `always_allowed`. It answers at once with what is known. `is_looking` says that a new look is under way, `looked_at` from when this one is |
| `PATCH /api/project?path=` | `checks` (the same as `trust`), `checks_by_itself`, `lands_by` (`merge` or `pull_request`), `no_longer_allowed` (commands). *Step 3:* `rounds` |
| `GET /api/project/piece?path=&id=` | one piece in full, as the engine says it |
| `GET /api/running`, `POST /api/running/stop` | `programs`, each with `project`, `session` and `note` in words. Stopping needs `pid` and `started_at`, with `force` by force, and answers `has_ended` and `line` |

A piece in the picture has besides `title` and `note` in words, `session` when it belongs to one, and `lies_around`: nobody works on it any more, and it is not in main.

WebSocket of a session: `work_updated` with the new `work`, `check_output` with `check` and the new `text` of a running check.

## Checks: chosen once, then by themselves

They are chosen in the checks of a session or on the page of the project. Both are the same. From then on they run by themselves when a run ends with changes (`checks_by_itself` is true from then on, and can be turned off). Nothing runs that a person has not chosen for this project.

What is found: the scripts for test, build, lint and types in `package.json` (npm, pnpm, yarn, bun), pytest and unittest, cargo, go, `make test`, `swift test`, an Xcode project. Also in folders further down, with the name of the folder.

## When it looks

- After a run ends, after a commit, push, merge or restore, and when the engine says that files changed, at most once a second for each folder.
- Facts of a folder come first, since they are quick. Clashes between folders of one project next. The whole picture of a project only when somebody looks at it, or once an hour.
- One question to the engine at a time for each project, so that a large repository never keeps the Mac busy. What was found is kept with `tip`, `tree` and the target's tip, and not asked again while all three are the same.
- The list of sessions never waits for the engine. It is made of what is known, also right after a start, since the last facts are in the database.
- A pull request is asked about with `gh`, once a minute while an app has the session open, every ten minutes otherwise. Merged on GitHub: the lines are looked for as after any merge, once main is here.

## Landing

One at a time for each project, in the order they were sent. Each one that waits says so. Every step shows as `landing: {"step": …, "line": …, "place": 2}`.

1. `commit`: what is open, with the message from the person or the title.
2. `compare`: look for a clash with main as it is now. If there is one, stop: `needs_you`, `clash`. Nothing was changed.
3. `take_in`: main, if it has something new, as a merge in the copy.
4. `check`: the chosen checks for exactly this content. If one fails, stop: `needs_you`, `checks_failed`. Main was not touched.
5. `merge`: exactly the commit that was checked. The two are joined without touching a file, and the result is one step forward for the folder that is on main. That folder may have open files only where the merge does not touch them, also files that Git ignores. When no folder is on main, main moves on without one. Once this has begun it goes to its end, and when Git ends in the middle (a full disk, a folder that cannot be written to), what it has written is undone.
6. `prove`: ask the engine whether every line arrived. During `merge` and `prove` nothing is offered, so `next` is null: both take a moment, and nobody can stop them half way. If not: `needs_you`, `lost`, with the lines and the commit that dropped them.

If main moved between 2 and 5, it starts again at 2, three times at most. What stops it and is neither a clash nor a check is `not_landed`, and the line says what: "Not in main yet: open changes in router.ts", "Not in main yet: main kept moving", "Not in main yet: the folder is in the middle of a merge". A clash that turns up after that takes its place. When the helper ends on the way, it says after the next start that the landing was interrupted, unless everything had arrived.

`push` after that pushes main itself. Work with a repository of its own inside of the folder is not committed and not landed, since the project would get only a pointer to it.

*Step 4:* "Merge all" for a project, and a clash that goes back to its worker by itself.

## Letting it fix something

`fix` sends a message that the person can read in the conversation. For checks: which failed, the first failure, and that tests may not be removed or skipped to get there. For a clash: main is taken into the copy first, so that the worker sees both sides in the files, then what the other work is for in one sentence, and that both goals have to hold. What is open is committed first, and the merge stays open while the worker writes. When no file has both sides in it any more, the merge is committed by itself. Marks that somebody commits still count as a clash. After the run the checks run again. That is one round, and it starts when a person asks.

*Step 3:* by themselves, for as long as each try comes closer.

## Safety

- Checks are commands from the project. They run only after a person has chosen them once for this project, in the app or with `hyg`. Agents cannot choose them. They run in the sandbox when the session does, and may then write only into their copy.
- The engine gets paths only from the helper, and the helper only passes folders of sessions and their projects.
- `clean-up` asks the engine first and refuses while a line is missing, a file is open, a program runs in the copy, or a repository lies in it.
- **Nothing that exists only in a copy is deleted.** What tools make again (`node_modules`, `.build` and so on) and files that are the same in the project go. When Git ignores a file that is only there, such as a `.env`, the whole copy goes to the Trash, and the session says so. For tests, `HYPERGRAVITY_TRASH` names another place.
- `stop` needs the start time as well as the number, so that a number that was given to another program in the meantime does not end that one. It ends only programs of the folders that were asked about.

## In the terminal

| Command | Does |
| --- | --- |
| `hyg ls` | the sessions with their state |
| `hyg check` | runs the checks of the last session here that have not passed, `--list` only shows them, `--choose` chooses which ones count. Choosing needs a key pressed in a terminal, so no agent can do it |
| `hyg clash` | both sides of every place |
| `hyg fix` | gives failed checks or a clash to the worker |
| `hyg land` | into main, step by step |
| `hyg clean-up` | removes its copy |
| `hyg project` | the picture of the project, or one piece of it |
| `hyg running` | programs and ports, `--stop PORT` ends one |

They show the lines of the helper as they are. The exit code is 0 when all is well and 1 when something needs a person, and `--json` is for scripts. `fix` and `check` with other words behind them are tasks: `hyg "fix the failing test"`. After a run, one line says what is proven.

## Tests

- `DeckelCore` brings its own tests. They run with macOS 14 as the platform.
- The engine: every question against real small repositories, two at the same time, a broken line, the helper going away during a check. A check that needs an ignored folder, and cannot change the original through its clone. More checks than there is room for.
- The helper: the table above, row by row. With a real engine and real repositories: landing with main moving in between, with a clash, with failing checks, with a folder that has open files. A session that only asked. Two sessions in one folder, with changes by a person in between. A folder without Git. "Always here" and "Go on at 4:00 PM", also over a restart.
- `hyg`: `hyg ls` with states, `hyg check`, `hyg land`, `hyg project`, `hyg running`.
- Landing against made up histories (`tests/test_torture_landing.py`): several copies, a person who commits meanwhile, clashes, merges that forget something, squashes, reverts, odd names, open files in the way, steps stopped in the middle. A ledger that asks neither Git nor the engine knows each line. Main has to be exactly what the ledger says, and the engine has to name exactly the lines that were lost. `HYPERGRAVITY_TORTURE=10` goes on for ten minutes, `HYPERGRAVITY_SEED` repeats one history.
- Time: `facts` in a repository with 20,000 files under a second. A session list of 200 does not wait for the engine.
