# Files and `.env`: what the helper offers to the apps

The contract between `server/hypergravity_server/files/` and `shared/Files/`. Whoever has to change it tells the other side, and changes this page in the same commit.

A paired phone uses the [encrypted channel](../../CHANNEL.md) at home and through the relay. The channel identifies the phone. The Mac app and local programs use a bearer header on loopback. The helper checks which program called. Both rules apply to HTTP and the file socket. The phone can work in a session or a known project. Only the Mac can open a standalone file. The helper's settings stay private even inside a project.

Each request takes the place as `session=<id>` or `project=<folder>` in the query, one of the two. Paths are relative to the folder of that place and written with `/`. A path in full is taken too when it lies in there, because agents name files like that. Answers have the short one, spelled as on the disk. Lines count from 1. `Change` is `{"line": 12, "count": 2, "lines": ["…"]}`. From line 12 on, two lines go and these come. A list of them is sorted from top to bottom, does not overlap, and all numbers are those of the text before. A `count` of 0 is the place in front of that line.

Texts go back and forth with `\n` alone and without a BOM. The helper puts the ends of the file back. In a `mixed` one a line that stays keeps its own, also when something was typed in it, and new lines get the most frequent one. Lines are what stands between two `\n`: a text with n of them has n + 1 lines, and the last one may be empty. So `"a\n"` is `["a", ""]`, and changes also say whether the last line end is there. If other line ends or a BOM are sent along, for example from a paste, the answer is `merged` and names those lines.

Places inside of a line or a name count in UTF-16 units, as `NSString` does: `at` from 0, `column` from 1.

Errors have a `detail` in words: 400 cannot be done like that (the name is taken, it is no text), 403 leads out of the place, into `.git`, no right to it, the folder belongs to no known project, or keys over a way that is not encrypted. 404 is not there, or no file. 409 is used by nobody. 413 too large. 503 somebody else writes to it all the time. 507 no room on the disk. After an error nothing was written.

## One file

`GET /api/files/open?path=`

| Field | |
| --- | --- |
| `path` | where the file really lies, when the asked one was a link inside of the place |
| `kind` | `text`, `env`, `secret`, `picture`, `binary`, `large`. `env` has names with values, one on each line. `secret` is any other file with keys, such as `server.pem` |
| `text` | only for `text`, and for `env` and `secret` with `as_text=true` |
| `version` | a sum of the bytes on the disk |
| `can_write`, `why_not` | `large`, `binary`, `encoding`, `read_only`. Over 2 MB a text can only be looked at, over 5 MB it is `large` and has no text. `alone` comes with `can_write`: the file belongs to no project, so it is only saved when somebody asks for it. Only this Mac can open such a file, as `project=<its folder>` |
| `size`, `line_end` | `lf`, `crlf`, `cr`, `mixed` |
| `is_in_copy`, `is_ignored`, `is_in_git`, `branch` | |
| `marks` | `[{"line", "count", "kind": "new" or "changed"}, {"line", "count": 0, "kind": "gone", "lines": 2}]`, against what the session began with, or the last commit. The lines of a `gone` stood in front of `line`. Empty for files with keys, for ignored ones and without Git |
| `unseen` | `[{"line", "column", "code": "202E"}]`, characters that turn text around or are not seen |

`PUT /api/files/save` with `{"path", "text", "based_on": version, "base": text or null}`. The answer has a `state`:

| `state` | |
| --- | --- |
| `saved` | `version`, `marks` |
| `merged` | somebody else had changed other lines. `changes` turn the text that was sent into the one on the disk. `version`, `marks`, `who` |
| `clash` | both changed the same or touching lines. Nothing was written. `theirs` is the text on the disk, `version` its version, `places` are `[{"mine": [line, count], "theirs": [line, count], "base": [line, count]}]`. Deciding means saving again, based on that `version` |
| `base_needed` | the helper does not have that version any more. The same again, with `base`, which then counts as the common start. Files with keys are not kept, so this comes each time somebody else has changed one |
| `other_branch` | the branch was changed since. Nothing was written. `branch` is the new one. A branch that only got another name is still the same: the first message of a session names the one of its copy |

The helper compares, brings together and swaps the new file in. One save at a time for each file. `who` is an agent by name, or null for a local model, somebody else or several working in the same folder. Only this Mac or a paired phone may open a file with keys as text or save it. Others get 403.

`POST /api/files/new` `{"path", "text", "is_folder"}`, `POST /api/files/rename` `{"path", "to"}` and `POST /api/files/undo` `{"undo"}` answer `{"path"}`. Folders on the way are made. `POST /api/files/delete` `{"path"}` puts it into the Trash and answers `{"undo"}`, which holds until the helper is started again or 20 others were deleted.

## While files are open

`/ws/files`. The app sends `{"watch": [{"session" or "project", "path", "version"}]}` each time its list changes, always the whole list, 100 files at most. If one has changed since that `version`, it hears so at once. The same list can come again as a sign of life, and a version in it that is not the one on the disk is answered in the same way. The phone opens a stream with a `W` frame carrying `/ws/files`. A session can stay open on another stream. The Mac sends its bearer header in the WebSocket handshake. No key goes in the address. `path` in what it hears is the one it asked for. The helper sends the following events.

- `{"type": "changed", "session" or "project", "path", "from": version, "version", "changes", "marks", "by": "agent", "person" or "else", "who": "Codex" or null}`. `changes` is null when it has to open the file again.
  An app hears of its own saves too, before or after the answer. It leaves out a `version` it has, and opens the file again when `from` is not the one it has.
  Of a file with keys nobody hears more than that it changed: `changes` is null and `marks` is empty.
- `{"type": "gone", …, "to": new path or null}`. When it comes back, `changed` has null as `from`.
- `{"type": "branch", …, "branch"}`, before the changes that come with it. Those have null as `changes`.
- `{"type": "dropped", …, "id", "lines": ["…"], "who"}`: lines that the person typed are not in the file any more, and it was not the person who took them out. When `lines` is empty, they are there again or were let go, and the notice goes away.

What somebody typed is remembered for 30 days, also when the helper was started again. A line that was moved, also into another file, moved in, broken or joined by a formatter counts as there. Files that nobody has open are looked at when a run ends. So the session in which it happened hears `dropped` too, on its own socket.

- `GET /api/files/dropped`: `{"dropped": [{"id", "path", "lines", "who", "at"}]}`, all in the folder of the session. Right after a run it waits until the files were looked at.
- `POST /api/files/dropped/{id}/back` puts them back at their place. The answer is `saved` with `version` and `marks`, or `other_branch`, or `clash` when somebody has written something else there. That one also has `mine`, because the app did not send it. The notice stays until the lines are in the file again or were let go.
- `DELETE /api/files/dropped/{id}` lets them go.

## What the session knows

What a person changes on a page of a session counts in its `work` like a change of the agent: files, commit, merge, checks. Checks begin once nobody has saved anything for ten seconds, and one that runs begins again. A page of a project belongs to no session.

- `by_hand` in `work`: the names that were changed since the last message, the last one at the end. It is for the line "You changed dates.py" at the end of the conversation. A name goes away when the file is as it was before. A new name for a file is two names, a folder is one.
- `by_hand` in a message, also in one of the role `steer`: the names that went to the agent with it. The line stands above it from then on, and `by_hand` in `work` is empty again.

A session without any message can have changes too. Its `work` is the state of its files then.

## Finding

- `GET /api/files/names?query=&limit=`: `{"files": [{"path", "at": [2, 3, 9], "is_changed", "kind"}], "more"}`. `at` are the letters that matched. Without words: the ones that were opened or changed last. The first question in a while makes the list, after that it answers within 50 ms in a project of 50,000 files.
- `GET /api/files/words?query=&case=&regex=&whole=&limit=`: `{"places": [{"path", "line", "text", "at": [from, count]}], "more"}`, one place for each line. Of a very long line only what stands around it. Never looks into files with keys.
- `GET /api/files/folder?path=`: `{"entries": [{"name", "path", "is_folder", "is_ignored", "state": "new", "changed" or null, "size", "changed_at" (seconds since 1970)}]}`. A folder is `changed` when something in it is new or changed. It has no size, and what a broken link points to has neither.

None of the three looks through a home folder, also not when a session works in it: 403.

## A file that goes along with a message

A contract, a table, a letter: the agent gets a copy that it can open, in every mode and without a question. What the person picked is not touched. `takes_files` in `/api/status` says that the helper knows this. Without it an app offers no files. All four calls need full rights and a safe way.

1. `POST /api/given` `{"name", "size"}` begins: `{"id", "name", "size", "has", "hides_values"}`. 413 with a sentence when this Mac has no room for it. There is no other limit.
2. `PUT /api/given/{id}?at=` with the bytes from there, 8 MB at most in one call. The apps begin with 256 KB and go on with as much as gets through in a second. The answer is the same as above. `has` is how much has arrived, and the app goes on there. The same part may come again, and one that leaves a gap changes nothing. After a lost connection `GET /api/given/{id}` says where to go on.
3. The message names it: `attachments: [{"kind": "file", "id", "title"}]`, up to 20, also in a message that waits, and in the `file_message` of the outbox. When one is missing or not whole, the message isn't taken, and the session hears `error` with a sentence. The app keeps the message then. The same message again finds its file.
4. `DELETE /api/given/{id}` takes back what was not sent. What is never sent goes after seven days.

In the message it is `{"kind": "file", "title", "source", "size", "id"}` from then on. With the same `id` it can be sent again when the message is taken back. `source` is where the agent finds it: the name alone when the session has a folder of its own, because it lies in there. Otherwise a path beside the copies, outside of the project, so it is in no list of changes and no commit. A name that is taken gets a number.

- A file with keys, by its name or by what a text says, never gets to the agent. It gets a copy with the names only, `(secrets hidden)` in its own name, and `hides_values` says so before the message is sent.
- The copies go when the session is gone for good. As long as it can be brought back they stay. In a folder of its own only the ones go that nobody has changed since, and none after it became a project.
- In `/api/files/folder` of a session without a project, `is_given` marks what came along and is unchanged, so that nobody takes it for something the agent made.
- A session that goes on from another one has copies of its own.

In the apps a document stands at the end of the draft's text (`shared/Models/GivenFile.swift`), so whatever keeps a draft keeps it too: a page that closes, a message that waits, one that could not be sent. `shared/Networking/GivenFiles.swift` has a copy of the file until its message has arrived, so the original can be moved or thrown away. The upload begins when the file is chosen. Send waits for it, and when the connection goes meanwhile, the message is one of those that wait and goes out from there. What lies in the folder where the agent works is only named, because the agent has it already.

## `.env`

`GET /api/env` answers at once with what is in the files. What the code reads is searched for meanwhile, which takes up to two seconds in a large project. While `is_searching` is true, more can be missing: ask again after half a second.

- `files`: `[{"path", "version" (for `/ws/files`), "names": [Name], "odd_lines": [7], "can_write", "problem" (in words, when nobody can read it), "is_ignored", "is_in_git"}]`
- `Name`: `{"name", "value" (null when it is hidden), "is_empty", "line", "note" (the comment above it, without anything that could be a value), "is_risky", "is_public", "is_twice", "has_unseen", "differs_in"}`
  - `is_risky`: it changes how programs start, such as `PATH` or `NODE_OPTIONS`.
  - `is_public`: by its name or its value it is a secret, and a beginning such as `NEXT_PUBLIC_` or `VITE_` puts it into what every browser gets.
  - `has_unseen`: there is a character in the value that nobody sees, for example from a page it was copied from.
  - `differs_in`: the sessions whose copy has another value. On a page of such a copy it is `["project"]` when the project has another one.
- `missing`: `[{"name", "into", "why": "example", "code" or "copy", "path", "line", "note", "is_risky", "from"}]`. With `copy` neither an example nor the code names it, but a session has it in its copy, or on a page of a copy the project has it. `from` is who has a value for it, `"project"` or a session, or null.
- `example`: its path or null. `can_make`: there is one with no file next to it. `is_in_copy`

A file with keys that is neither ignored nor in Git is ignored from then on, in `.git/info/exclude`. When both are still false in the answer, the rules of the project want it in Git.

`POST /api/env/show` `{"path", "name"}` answers `{"value"}` for one name. The helper exchanges values only with this Mac or a paired phone. Others get 403. File and key responses use `Cache-Control: no-store`.

`POST /api/env/save` `{"path", "set": {"NAME": "value"}, "remove": ["NAME"], "take": {"NAME": "project" or a session}, "everywhere": ["NAME"], "only_new": false}` and `POST /api/env/paste` `{"path", "text", "replaces": ["NAME"]}` answer `{"saved": ["A"], "would_change": ["B"], "also_in": ["project" or a session], "env": …}`, and `paste` has `odd_lines` of what was pasted too. The file is made when it is not there.

- Pasted lines that would change a value are only named, until they stand in `replaces`. So are new names that are `is_risky`.
- What came along with a copied value is left out: spaces around it, quotes, the name in front.
- A change in the project goes into all copies in which the same stood before, and a new name into all. A change in a copy stays there. `take` brings the value from another place here, `everywhere` takes the one from here to the project and all copies. No value goes to the app for that.

`POST /api/env/make` `{"path": an example, or null for the first one}` makes the file and answers like `save`. Names that are `is_risky` stay out of it.

`GET /api/env/kept` has `[{"id", "at", "session", "who", "names", "is_gone"}]`: what changed there during a run. `POST /api/env/kept/{id}/back` `{"names": null for all}` puts it back.

## What everybody but the person sees

The helper takes values out of all that it keeps or sends: words and thoughts of an agent, what its commands print, its steps, diffs, questions, titles. `(hidden: STRIPE_KEY)` stands there instead. Live text can come a few letters later for that. What a person writes in a message stays as it is.

`GET /api/sessions/{id}/file` and `/changes` show a file with keys by its names: `STRIPE_KEY=(hidden: STRIPE_KEY)`, in a diff also `(hidden: STRIPE_KEY, another one)`, and `(hidden: everything in here)` for a certificate or a private key.

A commit, landing and a pull request are refused when they would take a new file with keys along, or a new secret in one that Git has already.

## A key that an agent asks for

The session hears `{"type": "secret_required", "secret": {"id", "name", "why" (in the words of the agent), "who", "path", "seen_in": {"path", "line"} or null}}`. While a question is open, every socket that connects to the session hears `secret_required` again. In its `work` it stands as `needs_you` with the reason `secret`. `POST /api/secrets/{id}` with `{"value"}`, or `{"refused": true}`, only from this Mac or through the relay (otherwise 403, and 404 when the question is no longer open). When answered or when the run ends without an answer, every socket of the session hears `{"type": "secret_cancelled", "id"}`. The agent hears "It is in .env now" or "The person said no", never the value.
