# Windows 11, first PC

Target the 24 GB RX 7900 XTX. No PC run yet. Keep the Python helper and the iPhone protocol. Start with a read-only window and compare engines before committing to a GPU stack. Keep autonomous execution off until isolation passes.

The first helper change selects `system/mac.py` or `system/windows.py` once. The Windows import test hides Unix facilities on a Mac. Windows lock, ACL, login, job and console calls still need real tests. Job and console handles await a broker. No Windows shell, interactive terminal, agent login or startup integration is enabled.

## Where the boundary falls

Paths below start in `server/hypergravity_server` unless marked. Keep means reuse the logic, subject to PC tests. Adapt means add a Windows implementation. Replace means the platform facility has to change.

| Part | Decision |
| --- | --- |
| Work and pairing | Keep SQLite and `rights.py` route policy, `pairing.py:new_pairing_code`, `relay.py:Room.reconnect`, encrypted envelopes, rights, QR and guest proofs. Replace `callers.py:_Mac.holds` and coalition checks with a local ACL-protected named pipe, client token and process identity checks. Never grant app rights merely for loopback. |
| State and credentials | Adapt `config.py:_write_private_file`, `lifecycle.py:InstanceLock.acquire` and `mcp_secrets.py` with local per-user storage, protected DACLs and a reserved lock byte. Replace `agents/keychain.py:KeychainStore.set/get` with Credential Manager for small credentials or user-scoped [DPAPI](https://learn.microsoft.com/en-us/windows/win32/api/dpapi/nf-dpapi-cryptprotectdata) blobs. Same-user processes still need isolation. |
| Commands | `tools.py:command_profile` refuses Windows including rules, bypass and unrestricted. Replace sandbox-exec with a broker launching in [AppContainer](https://learn.microsoft.com/en-us/windows/security/book/application-security-application-isolation), no network capability, explicit working copy and scratch grants, read-only toolchain. Keep keys and Git control files outside writable grants. [Restricted tokens](https://learn.microsoft.com/en-us/windows/win32/secauthz/restricted-tokens) can reduce privileges but do not by themselves enforce the network policy. |
| Lifetime and terminal | Adapt `lifecycle.py:_kill_group`, `agents/process.py:AgentProcess.start`, `places/ssh.py:run_ssh` to [jobs](https://learn.microsoft.com/en-us/windows/win32/procthread/job-objects). Assign before first instruction, prohibit breakaway, close on helper loss with kill-on-close. Replace PID recovery with owned handles. Replace `terminal.py:TerminalSession` and `agents/setup.py:_as_typed` PTY plumbing with [ConPTY](https://learn.microsoft.com/en-us/windows/console/createpseudoconsole), separate blocking pipe workers, resize and drain through close. Keep transcript, masking and replay. |
| hyg | Keep `hyg/work.py:_outcome` and HTTP calls. Adapt `check_before_open` locking, `hyg/mac.py:open_app` to registered activation, `screen.py:Keyboard.find`, `terminal.py:_attach_live` and `files.py:_read_secret` to foreground console handles, VT mode and no-echo input with restoration. Replace `hyg/updates.py:_report` file handshake. |
| Files | Replace `files/spots.py:held`, `disk.py:put_back` and `watching.py:Watcher._open` with handle-based containment, same-volume replacement with backup and ReadDirectoryChangesW. Reject junction escapes, device paths, alternate streams, drive-relative paths, trailing dots/spaces and [reserved names](https://learn.microsoft.com/en-us/windows/win32/fileio/naming-a-file) including CON.txt. Validate drive and UNC roots, compare file IDs and respect per-directory case. Preserve original line endings. Test longPathAware packaging and every tool past 260 characters, fail explicitly on incompatible volumes. |
| Engine and Git | Keep `engine/Sources/EngineKit/Engine.swift:take` JSON contract and `Projects.swift:project` logic. SwiftPM targets macOS 14. Port DeckelCore `CommandRunner.swift:runSpawned/runGit` to explicit Git for Windows exe, argv quoting, pipes and jobs. Keep `git_run.py:start` prompt and fsmonitor guards. Replace `WorktreeWatcher.swift` FSEvents, `WorktreeWriter.swift:install` and `Parts.swift:applyWorkingTreeReverse` Darwin operations. Route `Checks.swift:runCheck` through the broker. Test hooks, worktrees, symlinks, case-only renames and CRLF with .gitattributes and autocrlf on/off. |
| Login and power | Keep Mac `Model/LoginItem.swift:Keeper` and SMAppService. For unpackaged Windows use `system/windows.py:open_at_login` with consent and [HKCU Run](https://learn.microsoft.com/en-us/windows/win32/setupapi/run-and-runonce-registry-keys), or StartupTask when packaged. One helper per user. Replace `night_power.py:read_pmset_batt/read_hid_idle_seconds` with GetSystemPowerStatus/GetLastInputInfo. On WM_POWERBROADCAST resume recheck time, jobs and relay, deduplicate missed rules. Unknown thermal state stays unknown. |
| Hands and media | Rewrite `hands/Sources/HandsKit/Reader.swift:walk`, `Events.swift:takeKeyboard` and `Pictures.swift:take` with UI Automation, foreground-checked SendInput and Windows Graphics Capture. Deny elevated and secure desktops. Disable `computer/scripts.py:run` and Xcode `preview/simulators.py:parse_simctl_devices` workflows. Replace `voices/service.py:Voices.start` MLX worker with a Windows speech provider. |
| Release and tools | Replace `updater/Sources/UpdateKit/Signature.swift:check`, `Archive.swift:ditto`, `Exchange.swift:prepare` and `tools/release/release.py:notarize/disk_image` with signed MSIX, publisher and version verification, staged recovery and a separate channel. Keep `tools/catalogues.py:check`, `tools/public/export.py:check_links` and `server/tools/suggested.py:_short` as build tools. Leave `tools/voices/learn.py:learn` on the training host. |

### Discovery

Adapt `agents/programs.py:search_path/find_places` and `agents/adapters.py:ADAPTERS`. Treat `mcp_client.py:StdioMcpClient._start_locked` and project actions as broker clients too. Use user PATH split on semicolons and verified absolute executables. Ignore the project directory and shell shims. Offer the vendor's PowerShell installer with consent. Re-discover and check versions and auth in separate user profiles. Verify actual install paths and CLI flags on the PC.

* [Claude Code](https://code.claude.com/docs/en/setup) uses claude.ai/install.ps1. Start `claude auth login`, then `claude -p` with stream-json both ways as in `agents/claude_code.py:_arguments`. Verify shell and Git Bash availability.
* [Codex](https://github.com/openai/codex/blob/main/README.md) uses chatgpt.com/codex/install.ps1. Keep `agents/codex.py:start_codex` and `codex app-server` over stdio. Check Windows-native paths separately from WSL.
* [Antigravity](https://antigravity.google/docs/getting-started/?tab=cli) uses antigravity.google/cli/install.ps1. Verify `agy login` and `agy acp` with `agents/acp.py:start_acp`.

Keep `localmodels/find.py:known_places/describe_gguf`. Under the user profile try LM Studio downloadsFolder and .lmstudio/models, confirm with `lms ls`. Check [Ollama](https://docs.ollama.com/faq) OLLAMA_MODELS or .ollama/models and follow manifest digests to blobs. For [Hugging Face](https://huggingface.co/docs/hub/local-cache) prefer HF_HUB_CACHE, HF_HOME/hub, then .cache/huggingface/hub. Deduplicate snapshot copies and links. Replace Spotlight and /Volumes probes with configured roots.

## Muse on Radeon

[Run the kit](../../tools/radeon/README.md) against the same GGUF in [Studio](https://lmstudio.ai/docs/cli/local-models/load) and [official builds](https://github.com/ggml-org/llama.cpp/releases). Treat 7 guesses as a hypothesis. Compare code, prose and edit separately. About 15.7 GB plus 1.6 GB leaves nominally 6.7 GB for KV, checkpoints, scratch, driver and display. Measure dedicated and shared memory before picking context or parallelism.

* Keep `localmodels/llama.py:save/restore/_slot` and erase on bad restore. Replace clonefile and private s.sock in `_open` with private file copies and a brokered transport. Test named pipe proxy or authenticated loopback with private random key, no remote bind. Windows server socket support is open. Apply the same private transport to `voices/service.py` if the replacement worker stays out of process.
* Keep `_guessing` ngram-mod copying and `read_ahead` zero-output prefill while typing. Reapply and test the portable server changes in `mac/engines/llama.patch` including pin_checkpoint and slot scheduling. Metal residency and attention kernels do not transfer.
* `_Reader.extra` collects accepted drafts. `_guessing` sets a fixed cap. Verify draft-dflash support in each build. Build a controller using accepted fraction and measured time per output token, backing off to zero on regressions. Verify per-request cap changes before relying on them. MLX workers stay on Apple.

## Window

Recommend **one web client in a small WebView2 shell**. Reuse it on Linux with another host and in a browser with authenticated transport. Keep Swift on Apple. Share route fixtures, words, states and screenshot scenarios. Keep local privileges out of the DOM.

| Choice | Startup and memory | Rendering, input and parity |
| --- | --- | --- |
| WebView2 | One implementation across desktop hosts. One persistent view, defer editor and math. [Edge processes](https://learn.microsoft.com/en-us/microsoft-edge/webview2/concepts/performance) add startup and memory. | Port BlackHoleShader.metal to WebGPU with still fallback. VT canvas with accessible text, virtualized code and MathML. Test Narrator focus and live updates. One more view codebase. |
| C# WinUI 3 | Native controls avoid a browser for the list. Measure .NET startup and any embedded renderers. | Direct3D ring, custom VT and code controls, math renderer and UI Automation peers for Narrator. Separate Windows views and release tests. |
| Swift on Windows | Measure Swift runtime and native bridge. No SwiftUI window. Reusing types may help maintenance. | Still needs a Win32 or XAML host, Direct3D, terminal, code and math controls and Narrator peers. Share model logic only after compiling dependencies. |

Of 265 Swift files in `shared/`, 156 lack `import SwiftUI`. Models 56, Networking 31, Speaking 18, Files 15, Design 11, PhoneLocal 7, Glance and Notifications 6 each, Transcript 3, Terminal 2, Documents 1. Some still import Darwin, Network or Security. `Design/BlackHoleView.swift`, `Terminal/GhosttyView.swift`, `Files/CodeLayout.swift` and `Transcript/SwiftMathView.swift` need new views in all three.

## PC proof in order

1. Run both Radeon rounds. Require correct edits, matching input sizes and repeatable lower agent time than Studio with no shared-memory spill. Retest the winner with copying, warm restore and prefill separately.
2. Install helper and read-only window under a standard user. Measure cold launch to typing and total private bytes including child processes. Test Narrator, keyboard, reduced motion, login, second instance, user isolation, iPhone pairing and sleep reconnect.
3. Prove file containment, lock contention and safe recovery after forced exit. Replay Git fixtures with long, spaced, Unicode and conflicting names. Compare staged and unstaged bytes.
4. Attempt denied writes, network, secret reads and child escape. Require zero surviving grandchildren after cancel and helper crash. Then exercise ConPTY resize, Ctrl+C, hidden input and each agent's approve, deny and resume flow.
5. Test hands permissions, signed update rejection, interrupted update recovery and rollback with existing work and pairing intact.
