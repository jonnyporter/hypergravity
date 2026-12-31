# Hypergravity

Hypergravity runs coding agents on your computer and lets you direct the same work from your desktop, iPhone or terminal. You can pair up to 3 computers directly with your iPhone.

![The start page with the black hole, the message box and Slingshot](docs/look/pages/home.png)

![A conversation about delivery dates in the Harbor project](docs/pictures/mac.png)

[Every page as it looks today](docs/look/README.md), [Feature & Windows parity guide](docs/FEATURES.md)

- **Catch a misleading pass.** If an agent removes a test assertion, the [test guard](server/tests/test_tests_guard_loop.py) can stop the merge and show which check disappeared.
- **See what made it into main.** The [Git engine](engine/) follows changes through a merge and can flag lines that go missing in later commits.
- **Answer from your phone.** Review a change or answer an agent’s question while you’re away from your desk. The [relay](WORMHOLE.md) carries encrypted messages.

## Get Hypergravity

[Download for your computer](https://hypergravity.oovra.net/) or [choose a file on GitHub](https://github.com/jonnyporter/hypergravity/releases/latest). Hypergravity is open source under the [Apache License 2.0](LICENSE).

**These desktop downloads have no verified publisher signature.** The Mac app has an ad hoc signature and is not notarized. Windows and macOS may warn or prevent installation. Compare the file with [SHA256SUMS-desktop.txt](https://github.com/jonnyporter/hypergravity/releases/latest/download/SHA256SUMS-desktop.txt). A checksum verifies file contents, not publisher identity.

| Platform | Get started |
| --- | --- |
| Apple silicon · macOS 14+ | Open the DMG and drag Hypergravity to Applications, or [build with Xcode](#build). |
| Windows x64 | Run Setup or [choose the portable ZIP or MSI](windows/README.md#install). WebView2 is required. |
| Linux x86-64 | Choose a [DEB, RPM or AppImage](windows/README.md#linux). |
| iPhone or iPad | [Build with your signing team in Xcode](#build). There is no public iOS installer. |

### Updates

The packaged desktop apps check the public GitHub release once a day. On Windows and Linux, the automatic check runs while the session sidebar is open. To turn this off or check immediately, open **Settings → General → Updates**. GitHub receives a request for public release metadata, without your sessions, project contents or account credentials. A newer stable release must have a matching desktop download. You can choose **Download update** or **Remind me later**. The app opens your browser and leaves installation to you. Use the release notes to choose a different format, such as a portable ZIP.

The original 0.1.0 tag predates these checks. The [release notes](https://github.com/jonnyporter/hypergravity/releases/tag/0.1.0) identify the source commits for the desktop downloads. If you built the original tag, install a desktop package or rebuild from the updated code to get the checker.

The desktop app includes the local service and the `hyg` terminal command. For project merges, install Git 2.38 or newer. Install any external agents you want to use. Model weights and GPU drivers are separate.

### Local inference with Perigee

Windows supports [Perigee for Radeon](engines/perigee-hip/README.md). We tested Muse Glimmer 1.5 30B Q4_K on an RX 7900 XTX. For faster replies with a matching DFlash model, [set up the runtime](windows/README.md#run-muse-with-perigee-on-windows) and turn on **Settings → Models → Use helper models**.

[Radeon comparison](docs/benchmarks/0.1.0/README.md) · [M4 Max single-model comparison](docs/reviews/perigee-single-model.md) · [Download the data](docs/benchmarks/0.1.0/benchmarks.json) · [Repeat the tests](engines/perigee-hip/bench/PERIGEE-BENCH.md)

## Your first five minutes

1. Open a Git project on your computer. Choose an agent or local model and start in a separate copy so your current files stay put.
2. Describe one change. Try “Show the delivery date in the destination’s time zone. Run the tests.”
3. Open the changes. Read the diff and check the test results. If a case still fails, ask the agent to explain it or fix it.
4. When you’re satisfied, choose **Merge**. Check the destination branch and confirm. Look at the result on main.
5. To take the next question with you, choose **Pair a Phone** on your computer. Open Hypergravity on your iPhone and scan the code.

![The shared checks page at iPhone width beside an example terminal session for Harbor](docs/pictures/phone.png)

## How it works

The helper on your computer keeps the sessions and runs commands. A separate copy gets its own Git branch.
The desktop app, phone and terminal talk to the same helper. The phone can connect directly on your network or through a configured relay.

Use the built-in engines for local models or connect a local model server.

In **Settings > Models**, **Default context window** starts on **Automatic**. Hypergravity checks the model’s limit and available memory each time it loads a local model. Choose a fixed size to set a different target. A size picked for one model or session takes priority. Reload a running model to apply the new default.

**Web search and reading** starts on for local models. Search words go to the selected search provider and page requests go to the sites you open. Turn it off in **Settings > Models** or change providers and domain rules in **Tools**. Ask and Plan keep these tools off. External agents manage their own web access.

External agents include Claude Code, Codex, Antigravity, OpenCode, Kiro, GitHub Copilot, Pi, Muse Code, fx and Grok Build.
Hypergravity can install the ones that are missing and start their own sign-in. It never sees the login.

**Ask** answers without editing files. **Plan** proposes steps. **Confirm** asks before edits and commands by default.

**Auto** starts new sessions unless you choose another mode. Claude Code, Codex and supported ACP agents use their own automatic review. If they refer a decision to you, you see their question. With a local model, an endpoint or a program without automatic review, Hypergravity [checks the step](docs/plan/modes.md#4a-our-own-review). Tests, installs, web reads, project edits, deletions and pushes to a feature branch can run without a question. Scripts can do more than their command line shows.

**Bypass** lets the agent work without approval and can give it the same file access you have. A program can still enforce its own limits. Check the session, agent, folder and computer before turning it on. Switching back to Auto takes effect without confirmation. Choosing Bypass for one session leaves the default for new sessions unchanged.

In **Settings > General**, look for **Install hyg** or **Copy command**. Use `hyg --mode bypass "task"` for a new session or `hyg mode bypass` for the current one. Both require typing `yes` in a foreground terminal. Without `--mode`, a new session follows your computer’s **New sessions start in** setting. If you approved Bypass there, new terminal sessions on this computer skip the question. Scripts still need to choose a different mode. From a project folder, try these commands.

```sh
hyg ask "Where is the cutoff?"
hyg go "Explain what happens near midnight."
hyg mode auto
hyg ls --here
hyg help
```

See the [architecture](ARCHITECTURE.md) and [security boundaries](SECURITY.md) for details.

## Dictation, models and remote desktop

On Mac, open **Settings > Voice > Dictation**. Apple is the default. Expand **Download and manage Whisper models**, download a model and choose **Use**. Base.en and Small.en are for English. Large v3 Turbo supports multiple languages. Choose the spoken language separately and enter uncommon names separated by commas. **Test dictation** listens to one request without acting on it. Close Slingshot first. A model change takes effect the next time the microphone starts. While using Whisper, confirm permissions by hand. Control-Escape closes Slingshot.

For a model that answers messages, open the model picker and choose **Search Hugging Face**. On iPhone, tap the search icon first. Search by name or paste a repository link. Choose a compatible GGUF or MLX variant and check its size and license before downloading. A download started from the phone goes to the paired computer.

To control your Mac from a paired iPhone with full access, open **Remote desktop** on Home. Tap **Set up viewing**. In **Settings > Connection** on the Mac, choose **See and control** for this phone and follow the permission prompts. Back on iPhone, choose **Control screen** and authenticate. Touch the picture directly or use **Trackpad** to aim a crosshair, then tap to click. Tap **Stop** to disconnect. [Screen access and gestures](docs/plan/screen.md) describes viewing, setup and limits.

## Build

On an Apple silicon Mac, install Xcode, XcodeGen, uv and CMake. Open Xcode once to finish setup. From the top folder of a fresh source copy, run the following commands with an internet connection.

```sh
uv python install 3.13
(cd server && uv sync --python 3.13)
./vendor/get.sh
./mac/engines/build.sh
./mac/make-app.sh
```

Open `mac/build/Hypergravity.app`. By default the build script signs the app locally for your own Mac. Keep that copy for personal use. Distribution from a website requires separate Developer ID signing and notarization for a verified Mac download.

If you previously built only the reply engines, run `./mac/engines/build.sh whisper` once. Packaging uses this verified build offline. Speech models download separately.

For a development build without the local engines, skip the engines step and use
`ENGINES=none ./mac/make-app.sh`. The result is `mac/build/Hypergravity.app`, signed for this Mac.

For iPhone, open `ios/Hypergravity.xcodeproj` in Xcode. Choose your team and set the app and extension IDs,
App Group and shared Keychain group. Match the notification topic in [your relay](WORMHOLE.md).
Choose your iPhone and run the app.

## Tests

```sh
swift build --package-path engine
(cd server && uv run pytest -q)
(cd tests && swift test)
./mac/run-tests.sh
```

The [Windows and Linux app](windows/README.md) has its own build and tests.

After editing either app’s `project.yml`, run `xcodegen generate` in its folder.
Run `bash mac/Tests/picture-book.sh --readme` with ffmpeg installed to redraw the fictional examples.

## Limits

The phone needs an awake computer with the helper running. Local model support depends on memory,
model format and the installed engines. External agents may require accounts and charge for use.
Checks can miss mistakes. Read the changes before merging.

See [contributing](CONTRIBUTING.md) and [the contracts](docs/contracts.md).

## License

Hypergravity is open source under the [Apache License 2.0](LICENSE). Copyright 2026 Oovra Corp.
Parts made by others keep their own licenses. [NOTICE](NOTICE) names them.

[How to publish a version](docs/releases/automation.md)
