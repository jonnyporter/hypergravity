# Files and `.env`: what the helper offers to the apps

The contract between `server/hypergravity_server/files/` and `shared/Files/`. What it is for stands in [files.md](files.md). Whoever has to change it tells the other side, and changes this page in the same commit.

All routes need the key, like every other one. Each takes the place as `session=<id>` or `project=<folder>` in the query, one of the two. Paths are relative to the folder of that place and written with `/`. A path in full is taken too when it lies in there, because agents name files like that; answers have the short one, spelled as on the disk. Lines count from 1. `Change` is `{"line": 12, "count": 2, "lines": ["…"]}`: from line 12 on, two lines go and these come. A list of them is sorted from top to bottom, does not overlap, and all numbers are those of the text before. A `count` of 0 is the place in front of that line.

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

The helper compares, brings together and swaps the new file in. One save at a time for each file. `who` is an agent by name, or null: the model on this Mac, somebody else, or several who work in the same folder. A file with keys is opened as text and saved only from this Mac or through the relay, otherwise 403.

`POST /api/files/new` `{"path", "text", "is_folder"}`, `POST /api/files/rename` `{"path", "to"}` and `POST /api/files/undo` `{"undo"}` answer `{"path"}`. Folders on the way are made. `POST /api/files/delete` `{"path"}` puts it into the Trash and answers `{"undo"}`, which holds until the helper is started again or 20 others were deleted.

## While files are open

`/ws/files`. The app sends `{"watch": [{"session" or "project", "path", "version"}]}` each time its list changes, always the whole list, 100 files at most. If one has changed since that `version`, it hears so at once. Over the relay the channel is opened with `{"kind": "ws_open", "channel_id", "auth", "path": "/ws/files"}` in place of a `session_id`. `path` in what it hears is the one it asked for. It hears:

- `{"type": "changed", "session" or "project", "path", "from": version, "version", "changes", "marks", "by": "agent", "person" or "else", "who": "Codex" or null}`. `changes` is null when it has to open the file again.
  An app hears of its own saves too, before or after the answer. It leaves out a `version` it has, and opens the file again when `from` is not the one it has.
- `{"type": "gone", …, "to": new path or null}`. When it comes back, `changed` has null as `from`.
- `{"type": "branch", …, "branch"}`, before the changes that come with it. Those have null as `changes`.
- `{"type": "dropped", …, "id", "lines": ["…"], "who"}`: lines that the person typed are not in the file any more, and it was not the person who took them out. When `lines` is empty, they are there again or were let go, and the notice goes away.

What somebody typed is remembered for 30 days, also when the helper was started again. A line that was moved, also into another file, moved in, broken or joined by a formatter counts as there. Files that nobody has open are looked at when a run ends. So the session in which it happened hears `dropped` too, on its own socket.

- `GET /api/files/dropped`: `{"dropped": [{"id", "path", "lines", "who", "at"}]}`, all in the folder of the session. Right after a run it waits until the files were looked at.
- `POST /api/files/dropped/{id}/back` puts them back at their place. The answer is `saved` with `version` and `marks`, or `other_branch`, or `clash` when somebody has written something else there. That one also has `mine`, because the app did not send it. The notice stays until the lines are in the file again or were let go.
- `DELETE /api/files/dropped/{id}` lets them go.

## Finding

- `GET /api/files/names?query=&limit=`: `{"files": [{"path", "at": [2, 3, 9], "is_changed", "kind"}], "more"}`. `at` are the letters that matched. Without words: the ones that were opened or changed last. The first question in a while makes the list, after that it answers within 50 ms in a project of 50,000 files.
- `GET /api/files/words?query=&case=&regex=&whole=&limit=`: `{"places": [{"path", "line", "text", "at": [from, count]}], "more"}`, one place for each line. Of a very long line only what stands around it. Never looks into files with keys.
- `GET /api/files/folder?path=`: `{"entries": [{"name", "path", "is_folder", "is_ignored", "state": "new", "changed" or null}]}`. A folder is `changed` when something in it is new or changed.

None of the three looks through a home folder, also not when a session works in it: 403.

## `.env`

`GET /api/env`

- `files`: `[{"path", "is_ignored", "is_in_git", "names": [Name], "odd_lines": [7]}]`
- `Name`: `{"name", "value" (null when it is hidden), "is_empty", "line", "note" (the comment above it), "is_risky", "is_twice", "differs_in" (sessions whose copy has another value)}`
- `missing`: `[{"name", "into", "why": "example" or "code", "path", "line", "note"}]`
- `example`: its path or null. `can_make`: there is an example and no `.env`

`POST /api/env/show` `{"path", "name"}` answers `{"value"}` for one name. From the iPhone only over a connection that is encrypted from end to end, otherwise 403.

`POST /api/env/save` `{"path", "set": {"NAME": "value"}, "remove": ["NAME"], "only_new": false}` and `POST /api/env/paste` `{"path", "text", "replaces": ["NAME"]}` answer `{"saved": ["A"], "would_change": ["B"], "env": …}`. Pasted lines that would change a value are only named, until they stand in `replaces`.

`POST /api/env/make` copies the example. `GET /api/env/kept` has `[{"id", "at", "session", "who", "names", "is_gone"}]`: what changed there during a run. `POST /api/env/kept/{id}/back` `{"names": null for all}` puts it back.

## A key that an agent asks for

The session hears `{"type": "secret_required", "secret": {"id", "name", "why" (in the words of the agent), "who", "path", "seen_in": {"path", "line"} or null}}`. In its `work` it stands as `needs_you` with the reason `secret`. `POST /api/secrets/{id}` with `{"value"}`, or `{"refused": true}`. The agent hears "It is in .env now" or "The person said no", never the value.
