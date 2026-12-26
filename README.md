# Hypergravity

One place for coding agents. Say what should be done, choose who does it, and follow it from the Mac, the iPhone or the terminal. The work happens on your Mac, in your folders.

- **Who works:** any model in LM Studio on this Mac, or Claude Code, Codex and Antigravity through their own programs and your own login. Hypergravity never reads or keeps their keys.
- **How far it may go:** Ask only reads. Plan writes a plan first. Agent asks before it changes a file or runs a command. Auto does not ask. Commands of local models run in the sandbox of macOS, inside the chosen folder.
- **While it works:** thoughts, steps and changes as they happen, questions with choices, and messages that wait or go in at once.
- **Its own copy:** work on a new branch in a folder of its own, so that several can work on one project at the same time. Then commit, push, open a pull request or merge it back.
- **Nothing gets lost:** the files are kept as they were before each message, and can be put back, with an undo.

## The Mac app
It has the helper and Python inside. For models on this Mac it needs LM Studio, for the others their own programs.

The app starts the helper, starts it again when it stops, and ends it when you quit. If a helper runs already, for example from `./start-hypergravity.sh`, the app uses that one and leaves it running. Both read the settings in `~/.hypergravity`, so paired phones keep working.

A phone reaches the Mac only while the app is open. Two switches keep it that way, on the welcome and in the settings: **Open when the Mac starts** opens it after every login, and **Stay in the menu bar** keeps it working after its window is closed. Only Quit ends it.

Build it with `uv` and `xcodegen`. The script downloads nothing: Python 3.13 has to be installed by `uv`, and the packages have to be in its cache.
```bash
uv python install 3.13
(cd server && uv sync --python 3.13)
./mac/make-app.sh
```
The app is then at `mac/build/Hypergravity.app`. It is signed for this Mac only. For other Macs set `SIGN_ID` to a Developer ID and have Apple notarize the result.

## In the terminal
`hyg` is inside of the app. Settings, General, Install hyg puts it where terminals find it.
```bash
hyg "fix the failing test"        # a new session in this folder
hyg ask "why is the build slow?"  # an answer, nothing is changed
hyg go "now the docs too"         # go on with the last session here
hyg -a claude --copy "add tests"  # Claude Code, in a copy of its own
git diff | hyg "review this"      # what is piped in goes along
hyg check                         # its tests and other checks
hyg clash                         # where somebody else changed the same lines
hyg fix                           # give what failed, or a clash, back to the agent
hyg land                          # into main, and look for every line there
hyg clean-up                      # remove its copy after that
hyg project                       # everything on its way to main, and what got lost
hyg running                       # servers and other programs in your projects
hyg help                          # all of it
```
It talks to the same sessions as the Mac and the phone. Without the app: `cd server && uv run python -m hypergravity_server.hyg help`.

## The iPhone app
1. Open `ios/Hypergravity.xcodeproj` in Xcode and choose your team under Signing & Capabilities.
2. Choose your iPhone and run it.
3. On the Mac choose Pair a phone, and scan the code.

At home the phone talks to the Mac on the same network. On the road it goes through the relay, encrypted from end to end, if that is on in Settings, Connection. Tailscale works too.

## Without the Mac app
```bash
./start-hypergravity.sh
```
Starts LM Studio if needed, sets up Python, shows the code for the phone and listens on port 8765.

## How it is put together
| Folder | What it is |
| --- | --- |
| `server/` | The helper: Python, one database, all of the work. Everything else asks it. |
| `server/hypergravity_server/hyg/` | The command for the terminal. |
| `engine/` | The program that the helper asks about folders: what changed, what clashes, whether every line is in main, checks, running programs. Swift, on the core that Deckel has as well. |
| `shared/` | Swift for both apps: the connection, the models, the words, colors and type. |
| `mac/`, `ios/` | The two apps. |
| `relay/` | The relay for the road. It passes on what it cannot read. |

More in [ARCHITECTURE.md](ARCHITECTURE.md).

## Tests
```bash
(cd server && uv run pytest -q)
(cd tests && swift test)
./mac/run-tests.sh
(cd mac && xcodegen generate && xcodebuild test -project Hypergravity.xcodeproj -scheme HypergravityTests -destination 'platform=macOS')
```
After a change to `ios/project.yml` or `mac/project.yml` run `xcodegen generate` in that folder.
