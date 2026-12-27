# Hypergravity

Hypergravity runs coding agents in your folders on a Mac and lets you follow and direct their work from the Mac, an iPhone or the terminal.

- **Catch a misleading pass.** If an agent removes checks to make a test pass, the helper can stop the merge and show what changed. [Guard tests](server/tests/test_tests_guard_loop.py)
- **Check what reached main.** After a merge the Git engine looks for work that went missing, even across later commits. [History cases](server/tests/histories/)
- **Answer from your phone.** A paired phone reaches the helper over an encrypted channel, even through a relay that cannot read the conversation. [Relay tests](server/tests/test_relay.py)

## Get it

Download the Mac app

<!-- Download link goes here. -->

You can also build from source. The Mac app includes Python, the helper and the terminal command.

## Build

Use an Apple silicon Mac with Xcode, XcodeGen, uv and CMake. The first setup needs network access.
After it has the inputs, the packaging script works offline.

```sh
uv python install 3.13
(cd server && uv sync --python 3.13)
./vendor/get.sh
./mac/engines/build.sh
./mac/make-app.sh
```

For a smaller development build, skip the engines step and run
`ENGINES=none ./mac/make-app.sh`. The result is `mac/build/Hypergravity.app`,
signed for this Mac. For distribution use a Developer ID in `SIGN_ID` and notarize with Apple.

## The iPhone app
1. Open `ios/Hypergravity.xcodeproj` in Xcode and choose your team under Signing & Capabilities. Use your registered app and extension IDs, App Group and shared Keychain group. Match the notification topic in [your relay](WORMHOLE.md).
2. Choose your iPhone and run it.
3. On the Mac choose Pair a phone, and scan the code.

At home the phone talks to the Mac on the same network. On the road it goes through the relay, encrypted from end to end, if that is on in Settings, Connection. Tailscale works too.

## Without the Mac app
```bash
./start-hypergravity.sh
```
Starts LM Studio if needed, sets up Python, shows the code for the phone and listens on port 8765.

## Tests
```bash
(cd server && uv run pytest -q)
(cd tests && swift test)
./mac/run-tests.sh
(cd mac && xcodegen generate && xcodebuild test -project Hypergravity.xcodeproj -scheme HypergravityTests -destination 'platform=macOS')
```
After a change to `ios/project.yml` or `mac/project.yml` run `xcodegen generate` in that folder.

## How it is put together
| Folder | What it is |
| --- | --- |
| `server/` | The helper: Python, one database, all of the work. Everything else asks it. |
| `server/hypergravity_server/hyg/` | The command for the terminal. |
| `engine/` | The program that the helper asks about folders: what changed, what clashes, whether every line is in main, checks, running programs. Swift, using the shared Git core. |
| `shared/` | Swift for both apps: the connection, the models, the words, colors and type. |
| `mac/`, `ios/` | The two apps. |
| `relay/` | The relay for the road. It passes on what it cannot read. |

More in [ARCHITECTURE.md](ARCHITECTURE.md).

## How work runs

- **Who works:** any model in LM Studio on this Mac, or Claude Code, Codex and Antigravity through their own programs and your own login. Use their own sign-in flow.
- **How far it may go:** Ask only reads. Plan writes a plan first. Agent asks before it changes a file or runs a command. Auto does not ask. Commands of local models run in the sandbox of macOS, inside the chosen folder.
- **While it works:** thoughts, steps and changes as they happen, questions with choices, and messages that wait or go in at once.
- **Its own copy:** work on a new branch in a folder of its own, so that several can work on one project at the same time. Then commit, push, open a pull request or merge it back.
- **Undo:** the files are kept as they were before each message, and can be put back, with an undo.

The app starts the helper, starts it again when it stops, and ends it when you quit. If a helper runs already, for example from `./start-hypergravity.sh`, the app uses that one and leaves it running. Both read the settings in `~/.hypergravity`, so paired phones keep working.

A phone reaches the Mac only while the app is open. Two switches keep it that way, on the welcome and in the settings: **Open when the Mac starts** opens it after every login, and **Stay in the menu bar** keeps it working after its window is closed. Only Quit ends it.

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

## Limits today

The Mac must be awake with the helper running for the phone to reach it.
A standalone helper must be kept running separately. Local model availability
depends on memory, model format and the installed engines or local server.
External agents need their own programs and accounts. A passing check and a
clean merge cannot establish that a change is correct. Review it before merging.

See [security boundaries](SECURITY.md), [contributing](CONTRIBUTING.md)
and [the contracts](docs/contracts.md).
