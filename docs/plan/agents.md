# The agents on this Mac

For whoever builds the screens. What the helper knows about Claude Code, Codex and Antigravity, and how a person signs in to them. The code is in `server/hypergravity_server/agents/`, the routes are in `agents_api.py`, and every sentence comes from `words.py`.

**The aim:** whoever has signed in to an app of the makers, or to their program in Terminal, is ready here without a click. Everybody else sees the one thing that is missing.

## Asking

`GET /api/agents` answers at once with `{"agents": [...]}`, always all three in the same order. Programs that were installed, updated or removed since are noticed by this alone.

- **While the list of agents can be seen**, ask `GET /api/agents?in_view=true` every 2 seconds, and stop when it is gone. Only then does the helper also notice that somebody has signed in somewhere else, in Terminal for instance. It starts the programs for that, so please not from other screens.
- `?again=true` is for a button "Look again". It is hardly needed any more.

| Field | What it is |
| --- | --- |
| `id`, `name` | `claude`, `codex`, `antigravity`, and the name to show |
| `state` | See below. An app that does not know a state shows `detail` |
| `detail` | What is wrong and what helps, one sentence. `null` when it is ready or still being checked |
| `sign_in_on` | Where a button "Sign in" can be shown: `mac`, `phone`, both, or empty |
| `sign_in` | Somebody is signing in, see below. Otherwise `null` |
| `command` | For Terminal: signs in, or updates it. With a button that copies it |
| `install` | `page` of the maker for a button, and `command` for those who like Terminal. Otherwise `null` |
| `found_in` | `ChatGPT` or `Gemini` when the program is the one inside that app. Otherwise `null` |
| `plan` | "Plus", "Pro 100", "Max" and so on, if it is known. Never an account |
| `usage` | How much of the plan is used: `name`, `used` from 0 to 1, `resets_at` in seconds or `null` |
| `notes` | What does not fit although it works, a sentence each. Small, under the agent |
| `version`, `models`, `default_model` | As before. One that is ready always has a model, at least "Its default" |

On the iPhone only "Sign in" makes sense. Everything else happens on the Mac, so there the sentence stands alone.

| `state` | Shown | The one button |
| --- | --- | --- |
| `checking` | That it looks. Takes a second or two | None |
| `ready` | "Ready", with `plan`, `found_in` and `usage` | None |
| `signed_out` | `detail` | "Sign in" if this device is in `sign_in_on`. If not, "Copy" for `command` |
| `missing` | `detail` | "Get it", opens `install.page` |
| `too_old` | `detail` | "Copy" for `command`. If there is none, "Get it", opens `install.page` |
| `problem` | `detail`, it says why | None. It is tried again by itself while the list is open |

**Claude Code never gets a button that signs in.** Its maker does not allow that. Its `sign_in_on` is always empty, so nothing special is needed for it. The person copies the command, and a few seconds after they are done it is ready.

## Signing in

`POST /api/agents/{id}/sign-in` with `{"on": "mac"}` in the Mac app and `{"on": "phone"}` on the iPhone. The answer is the agent, usually after a second or two, with the `sign_in` below. Give it 30 seconds. If it takes longer, the list says how it goes on.

```json
"sign_in": {"state": "waiting", "on": "phone", "link": "https://auth.openai.com/codex/device", "code": "ABCD-1234", "line": "Open the page of OpenAI, sign in there and type this code."}
```

- `waiting` on the Mac: the page is open in the browser already. Show `line` and "Cancel". `link` is only for somebody who has lost the page, and Antigravity has none. Pressing "Sign in" again opens a new page.
- `waiting` on the phone: show `line`, the code large with "Copy", and a button that opens `link`. The code stays the same until it is used. The Mac waits, so nothing is lost while the person is in Safari.
- `starting`: `line` says that it asks for the page.
- `failed`: `line` says why, for instance because nobody signed in for ten minutes. "Sign in" starts again. The sentence goes away by itself after ten more minutes, or with `DELETE`.
- When it is done `sign_in` is `null`, and `state` goes over `checking` to `ready`. There is nothing to press.

`DELETE /api/agents/{id}/sign-in` is "Cancel", and takes away what `failed` says.

If it cannot be started, the answer is 409 with a sentence in `detail`: signed in already, not installed, or not possible from this device. Both devices see the same `sign_in`. `on` says where it was started.

## Seeing every state without signing out

Never sign anybody out for a screenshot. `server/tests/support/fake_agents.py` plays all three programs, and the browser. Put copies of it as `claude`, `codex`, `agy` and `open` into an empty folder, with the path of a Python in the first line, and start the helper with `HYPERGRAVITY_AGENTS_IN=<folder>`. Then nothing else on the Mac is looked at. Files next to them change what they are: `signed-out-codex`, `version-codex` with an old number in it, and `person` with `signs in` or `says no` for what happens on the page.
