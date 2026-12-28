# The first minute, and every new session after it

What happens between opening Hypergravity and the first message, on the Mac and on the iPhone, for somebody who only knows ChatGPT in a browser and for somebody with five agents and thirty projects. It is the same screen for both. A skippable [permissions sheet](permissions.md) comes first, once. It builds on [agents.md](agents.md), [models.md](models.md), [modes.md](modes.md) and [voice.md](../voice.md).

## 1. The rule

**One field first.** The page opens with the cursor in the box. Type, press Return, and it works. Everything else on the page is an offer that can be left alone:

- Who works is chosen by itself, and shown as a chip.
- Where it works is chosen by itself. "No folder" is a full answer, not a missing one.
- How freely it works is the stop that was used last, and Auto for somebody who never chose.
- What is missing never stops anybody from writing. The message waits and starts by itself.

Nothing on the page says that something is wrong with a Mac that is merely new. "No model" and "Checking for models" are gone.

## 2. Two people, counted

Clicks are counted from the open app until the answer begins. Return counts as a key. Words are all that can be read on the page without scrolling, the side list left out.

### Somebody who only knows ChatGPT in a browser

| Their Mac | Before | Now |
| --- | --- | --- |
| Nothing is installed | 69 words. `Download`, `Without a project`, `Start`: 3 clicks | 57 words. Return, then `Download`: 1 click, and it starts by itself |
| Claude Code is there and not signed in | 77 words. `Copy command`, then Terminal, paste and back again, then `Without a project`: 2 clicks here and 3 steps elsewhere | 58 words. Return, then `Sign in`: 1 click, then the page of its maker in the browser |
| One can work already | 70 words. `Without a project`: 1 click, then Return | 28 words. Return |
| A letter as a file at the end | Not possible. Without a project there were only answers | It stands at the end of the conversation, with its name, its kind and its size |
| A contract somebody got, read by the agent | On the Mac only its path stood in the text, and nobody could be sure that the agent may open it. On the iPhone not possible | On the Mac drop it and press Return. On the iPhone the paper clip, `Files`, the contract, `Open`, then the arrow |
| A new session on the iPhone | 62 words, 3 taps and a scroll, because the box stood below the edge | 30 words. The arrow. Once there is a list, 1 tap on its box before that |

### Somebody with five agents and thirty projects

| What they want | Before | Now |
| --- | --- | --- |
| A new session in the last project, Mac | 30 words. Return | 47 words. Return |
| In another of the last projects, Mac | 2 clicks, then Return | 1 click, then Return |
| Back to what waits for them in this project, Mac | Looking for it in the list | 1 click. The page names it and says why it waits |
| A new session in the last project, iPhone | 62 words, 3 taps and a scroll | 29 words. 1 tap on the box, then the arrow |
| Another agent, model, folder or stop | 1 click for each and back to the box | The same |

The page with projects says more than it did: 12 of its words name the open work and 7 the other projects. All of them can be left alone.

## 3. What one sees

### The start page on the Mac

```text
+--- Side list ------------+--- Start page ---------------------------------------------------+
| Hypergravity         (+) |                                                                  |
| (o) This Mac             |                        (  black hole  )                          |
|                          |                                                                  |
| Needs you, Ready, Done   |   +----------------------------------------------------------+   |
|                          |   | What do you want to work on?                             |   |
|                          |   |                                                          |   |
|                          |   | Auto   Claude Code   No folder        (clip) (mic) (^)  |   |
|                          |   +----------------------------------------------------------+   |
|                          |                                                                  |
|                          |     Write a document                                             |
|                          |     Make a table                                                 |
|                          |     Tidy up a folder                                             |
|                          |     Turn an idea into a plan                                     |
|                          |                                                                  |
| Search     Pair a device |     fieldnotes   atlas-web   harbor-api                          |
+--------------------------+------------------------------------------------------------------+
```

- The box is the middle of the page: at 46 percent of the height, at most 720 points wide. It grows downwards, so its first line never moves while somebody types.
- The black hole stands above it, 64 to 260 points tall as the window allows, and stays away where there is no room. In a low window the box gives way next, and only then does what is below it scroll. The box itself is never out of sight.
- Below the box stands exactly one thing: what the helper has to say, or how to get somebody who works, or a few things to begin with.
- When a session begins the box moves down to its place in the conversation, as one movement. With Reduce Motion it is simply there.
- What was sent stands above it at once, as a bubble where it stands in the conversation too, until the Mac tells the message itself. The box holds the words until they have arrived and only does not show them twice. If they do not arrive, they are in it again.
- The one filled button is the arrow. While nobody can work, the filled one is the nearest step instead, and the arrow still takes the message.

**Things to begin with** fill the box and never start anything. They step back as soon as somebody writes something of their own, so that no click can take those words away, and they are there again when the box is empty. On the Mac the names of the other projects leave with them, so the box stands alone.

A small sign stands in front of each: a document, a table, a folder, a plan, a bubble for a conversation to go on with. They come from the one family of `Icons.swift`, quieter than the words, and the same signs stand in front of the files that were made. Plans and models carry none, because there are no foreign logos here.

| Where | What stands there |
| --- | --- |
| No folder | Write a document, Make a table, Tidy up a folder (asks which one), Turn an idea into a plan |
| A project | First a session of this project that needs somebody or is ready to be looked at, and it opens. Then up to three from the helper: open changes, checks, how it works |
| An empty folder | What anybody can make: a document, a table, a plan, and a small website |
| Below, in all of them | The names of the last three projects, each one click away, and "No folder" while a project is chosen |

Dropping a file anywhere on the page attaches it, and the agent gets a copy that it can open, wherever the file lay. Dropping a folder works in it.

### Nobody can work yet

In the place of the starting points stands one short choice. It has as many rows as there are ways, and only the nearest one has the filled button.

| Row | Its button |
| --- | --- |
| Claude, with Claude Code | `Sign in`, or `Install` |
| ChatGPT, with Codex | `Sign in`, or `Install` |
| Google, with Antigravity | `Sign in`, or `Install` |
| A free model that fits this Mac, with its size and time | `Download`, and `More models` beside it |

A row says only which program the plan works through, "With Claude Code". What is missing says its button. The nearest is a plan whose program is already here and only has to be signed in to. After that comes the free model, because it needs no account. After that comes a plan whose program has to be installed first. Once a sign-in or a download runs, that stays the nearest, and nothing is filled any more: there is nothing left to do but wait.

A model that is here already and does not fit is not passed over in silence. One quiet line says that it is too large for this Mac's memory.

**What was written waits.** Return works on this page too. The line below the box then says what the message waits for, and it starts by itself with whoever is ready first: a finished sign-in, a finished download. Changing the words lets it go, so nothing half written is ever sent. Keys in the text are asked about once, when it is sent.

### Another program is in the way

Another program may already listen on Hypergravity's port. While nothing is paired nobody knows the number, so Hypergravity takes the next free one and says nothing about it. If a device is paired, the page asks once, in plain words: that another program uses the connection, and whether the phone finds this Mac again by itself, which it does over the relay, or has to be paired again. The numbers stand in small print below the button.

### The iPhone

```text
+-----------------------------------+
| <  New session                    |
|                                   |
|  Write a document                 |
|  Make a table                     |
|  Tidy up a folder                 |
|  Turn an idea into a plan         |
|                                   |
|  +-----------------------------+  |
|  | What do you want to      [] |  |
|  | work on?                    |  |
|  | Auto  Claude Code  No folder|  |
|  |                    (mic)(^) |  |
|  +-----------------------------+  |
|  [ keyboard                    ]  |
+-----------------------------------+
```

- The box stands above the keyboard, and the keyboard is up. The optional permissions sheet follows pairing.
- With the largest type, and on a phone that lies on its side, the page scrolls as a whole. The box comes first there, as on the Mac.
- Three chips: how freely, who, where. Each opens a sheet, and closing it leads back to the text.
- While nobody can work, the same short choice as on the Mac stands above the box. A program that can only be signed in to on the Mac says so in its row: "With Claude Code, sign in on your Mac".
- Without any session the home screen is this page. With sessions the same box stands closed at the foot of the list, and one tap opens it. It is one draft: what was begun on one of them stands in the other.
- What was sent stands there as a bubble from the first moment on, as on the Mac.
- What waits for a sign-in or a download goes on waiting while somebody looks at other pages. It starts while the app is open and opens nothing by itself.

A conversation in which nothing was said yet, such as one that was begun in the terminal, offers the same things to begin with, on both.

## 4. Who works

One order in both apps and in `hyg` (`FirstStartState.suggestedWorker`):

1. whoever worked last, if they still can
2. a local model that is already in memory
3. a plan that is ready: Claude Code, Codex, Antigravity, then the others
4. a local model that fits and would have to be loaded

A model that is being downloaded, does not fit or lies on a missing drive is never chosen.

**Signing in never needs the Terminal.** Every agent that can sign in has `Sign in`.

- Codex, Antigravity and Claude Code each run **their own, unchanged login**. It opens their maker's page in the browser. Hypergravity runs the program, waits, and looks again. It never sees or keeps the login.
- Claude Code runs `claude auth login` in a terminal nobody has to look at. Where a login asks something, its terminal opens in place, on this Mac only. It keeps no log.
- On the iPhone a program that offers a code can be signed in to from there. For the others the row says that it happens on the Mac.

`Install` runs the maker's own installer. `Show details` shows what it says while it works, and if it ends without the program its last words stand in the row.

## 5. Where it works

A folder is an offer, not a condition.

| | A project | No folder |
| --- | --- | --- |
| Where | the folder that was chosen | a folder of its own in `~/Hypergravity`, named by the date and the first words |
| What it may do | all five stops | all five stops |
| What is left behind | what was made | what was made. The folder goes again if nothing was made in it |

- The helper removes only empty folders, only the ones it made itself, and never one a person made or put something into. A question that needs no file leaves nothing behind.
- `~/Hypergravity` is used and never Documents or Desktop, because macOS would ask for those before anything was written. If a Git project already has that name, the place is `~/Hypergravity Files`.
- A key that stands in the first words never becomes part of the name.
- **What was made** stands at the end of the conversation as files: name, kind and size. A click opens a file here, `Open` opens it in its own app, `Show in Finder` shows it, and on the iPhone the share button hands it to any other app. The newest stand first, and what was asked for before the script that made it.
- `Make this a project` keeps the conversation and the folder as they are. From then on it is in the list of projects and is never removed.
- The question window (Option-Space) and `hyg ask --no-project` keep the old empty folder in which nothing can be written. So do sessions that began there.

An older helper only knows that old folder. The app then shows Ask and says why, instead of offering what the Mac cannot do.

**Git stands only where there is Git.** Uncommitted changes, branches, the page "Changes" and "Work in a separate copy" show for a folder that has it, and nowhere else.

## 6. How freely it works

Ask, Plan, Confirm, Auto, Bypass. The third was called Agent, which is also the word for whoever works. Its value in the protocol is still `agent`, `hyg --mode` and `/mode` take both words, and Auto is still where a new Mac begins. [modes.md](modes.md) has the rest.

Things to begin with never change the stop.

## 7. Every state

| State | Mac | iPhone |
| --- | --- | --- |
| Hypergravity is starting | The same page, and it can be written on. Return works, and the message goes out once the Mac answers | The last list, or the page as it was |
| Still looking for who can work | The box, without the chip for who. Nothing says that something is missing | The same |
| Nobody can work | The short choice below the box | The same above the box |
| Something waits | The line below the box says for what, with `Don’t start` | The same line above the box, and the keyboard makes room for the next step |
| One can work | Their chip, the starting points | The same |
| Many projects | The last three as one click, all others behind the folder chip | The last ones in the folder sheet, all others behind `Choose another folder` |
| No network | Local models work. A sign-in or a download that fails says so in its row, and the message goes on waiting | `OfflineHome` with the reason and `Try again`. What was written stays |
| The helper cannot start | Its reason and its button stand in the place of the starting points. The box can still be written in | The same as no network |
| Signing in failed | The row says what happened, with `Sign in` again | The same |
| No room for a model | The row says how much is missing, with `More models` | The same |
| An older helper | The old rows for sign-in, Ask without a project | The same |

## 8. Clicks and keys

| What | Mac | iPhone |
| --- | --- | --- |
| Start | Return, or the arrow | the arrow |
| New line | Option-Return | Return |
| A new session | Command-N | the box at the foot of the list, or the plus of a project |
| Another folder | Command-O, the chip, one of the last projects, or drop a folder | the chip |
| Attach a picture or a document | the paper clip, drop, or paste | the paper clip with `Photos`, `Camera` and `Files`, or paste a picture |
| Who, how freely | their chips | their chips |
| A thing to begin with | fills the box, the cursor stands at its end | the same |
| `Sign in` | starts the login, and `Cancel` stops it | the same |
| `Download` | starts at once, with size and time | the same |

Every control on the Mac can be reached and used with the keyboard. What stands as a picture alone has a name for VoiceOver.

### Before macOS and iOS ask on their own

Outside the [permissions sheet](permissions.md), half a sentence stands beside the control that makes the system ask, never earlier:

- **Folders in Desktop, Documents and Downloads**: never checked before the first request. The half sentence stands where a folder is chosen.
- **Other drives and network drives**: not looked into unless somebody added a folder there. The half sentence stands beside `Add folder` on This Mac.
- **The local network, Mac**: the helper shows itself on the network only once an iPhone is paired or being paired.
- **Login items**: never without a click.
- **Camera and local network, iPhone**: on the pairing page, before iOS asks. For a picture in a message iOS asks when `Camera` is chosen, and its own sentence says what for.

## 9. What the helper does for it

1. **The last projects.** `GET /api/workspaces/suggested`, for every paired phone and this Mac.
   Discovers up to 200 folders safely: scans existing session project roots (guarded by `drives.at(path)` / liveness checks so disconnected or hanging `/Volumes/*` drives never block `stat()`) plus non-TCC dev roots (`~/Developer`, `~/Projects`, `~/Code`, `~/src`, `~/repos`, `~/Sites`, `~/Workspace`, `~/work`) up to depth 2 using `follow_symlinks=False` (skipping any symlink whose real path leaves those dev roots or enters `Desktop`, `Documents`, `Downloads`, or `/Volumes/*`). Capped at 300 ms; sets `looking: true` if truncated before completion. Never runs `git status --porcelain` across 200 repos: uses cached `open_files` from `WorkKeeper` for known sessions, and runs live `git status --porcelain` (80 ms per-subprocess timeout, `proc.kill()` + `await proc.wait()` on timeout) only for the top 3 displayed folders if uncached, leaving `open_files: null` on lower rows until selected.
   ```json
   {
     "folders": [
       {"path": "/Users/sam/Developer/harbor-api", "name": "harbor-api", "short_path": "~/Developer/harbor-api", "has_git": true, "open_files": 3, "kind": "code", "updated_at": "2026-12-25T17:40:02Z", "source": "session"},
       {"path": "/Users/sam/Developer/my-site", "name": "my-site", "short_path": "~/Developer/my-site", "has_git": false, "open_files": 0, "kind": "web", "updated_at": "2026-12-24T11:05:00Z", "source": "recent"}
     ],
     "looking": false
   }
   ```
   Fields: `path: str`, `name: str`, `short_path: str`, `has_git: bool`, `open_files: int | null`, `kind: "web" | "code" | "docs" | "empty" | "other"`, `updated_at: str`, `source: "session" | "recent"`, `looking: bool`.
   Older helper: returns `404`. Mac falls back to `AppModel.folders`; iPhone falls back to `NewSessionDraft.recentFolders(sessions)` and `GET /api/workspaces` `quick_paths`.

2. **Things to begin with in a project.** `GET /api/workspaces/starters?path=<abs_path>`, for every paired phone and this Mac. Work without a project has its own four, which the apps know themselves.
   On a paired phone, allow only (a) existing session project roots (`copy_of or workspace_path`, `realpath`-matched) or (b) `realpath`-verified folders under the non-TCC dev roots up to depth 2 (rejecting symlinks resolving outside them or into `Desktop`, `Documents`, `Downloads`, or `/Volumes/*`). Everything else on a paired phone (`$HOME`, TCC folders not in a session, `~/.ssh`, paths outside `$HOME`) returns `403` (`words.NO_KNOWN_PROJECT`). On this Mac, never walk `$HOME` itself (return generic starters if `path == $HOME`). Inspects top-level and depth-2 filenames (`follow_symlinks=False`), live `git status --porcelain` (with 150 ms timeout and `kill()`/`wait()` cleanup), and check scripts (never executing commands, 200 ms cap). Always returns 3 starters from `server/hypergravity_server/words.py`.
   ```json
   {
     "path": "/Users/sam/Developer/harbor-api",
     "has_git": true,
     "open_files": 3,
     "has_checks": true,
     "kind": "code",
     "starters": [
       {"id": "uncommitted", "label": "Continue with my 3 uncommitted changes", "prompt": "Review my 3 uncommitted changes in this folder and help finish what is left.", "mode": "agent"},
       {"id": "checks", "label": "Explain why a check fails", "prompt": "Run the project checks and explain any failure you find.", "mode": "ask"},
       {"id": "overview", "label": "Explain how this project works", "prompt": "Explain the layout of this project and where the main files live.", "mode": "ask"}
     ]
   }
   ```
   Fields: `path: str`, `has_git: bool`, `open_files: int`, `has_checks: bool`, `kind: "web" | "code" | "docs" | "empty" | "other"`, `starters: list[{id: str, label: str (<=46 chars), prompt: str, mode: "ask" | "agent"}]`. The apps leave `mode` alone since the stop is never changed by a starting point. It is still sent for older ones.
   Older helper: returns `404`. Both apps render 3 deterministic fallback starters from `shared/Models/FirstStart.swift`.

3. **Work without a project.** `POST /api/sessions` with `workspace_path: "hypergravity://work"` and `first_words` makes the folder and its name. The session then carries `without_project: true` and its real path. `GET /api/status` says `work_without_project: true`, and an app only offers it then.
   `POST /api/sessions/{id}/project` makes it a project and returns the session. `404` when it is none of these.
   `GET /api/files/folder?session=<id>` lists what was made, each with `size` and `changed_at` (seconds since 1970). `404` as long as nothing was made.

4. **Signing in.** `POST /api/agents/{id}/sign-in` starts the program's own login and `DELETE` stops it, as before. `sign_in_asks` on an agent says that its login asks something. For those `POST /api/agents/{id}/sign-in/terminal`, on this Mac only, opens that login in a terminal and returns its id.

5. **Silence at launch.** Spotlight finds under Desktop, Documents, Downloads and other drives are left out unless somebody added that folder. The quick folders never look into Desktop and Documents. Bonjour (`app.state.mdns`) starts with a paired phone, an open invitation or `POST /api/pairing`.

## 10. What is left out on purpose

- **A tour, a welcome window, a question about what somebody does for a living.** The box is the tour.
- **A simple mode.** Two apps to learn instead of one, and nobody knows when to change over.
- **Starting by itself after a click on a starting point.** Whoever tries one out wants to see first what will be sent.
- **A folder in Documents.** It would be easier to find, and macOS would ask for access before the first word was answered.
- **Checking an unrequested folder at launch.** Only recheck folders already requested through the permissions sheet.
- **A starting point that changes the stop.** The page would become stricter or freer without anybody having said so.

## 11. What is not certain

- **Whether Anthropic allows another app to start the login of Claude Code.** The code said no until now. Hypergravity runs that program's own unchanged login and keeps nothing of it. That has to be read up in the terms before the first release, and the same goes for Codex and Antigravity.
- **The real logins** were only tested with stand-ins. Nobody was signed in or out for this.
- **macOS and the local network.** Whether a version of macOS asks about it as soon as the helper listens for the iPhone still has to be seen on a fresh account.
