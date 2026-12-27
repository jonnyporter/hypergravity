# First start: the contract for the first minute

This contract specifies the first minute of Hypergravity on Mac, on iPhone, in `hyg`, and in the helper (`server/hypergravity_server`). It builds on [the design notes](../contracts.md), [agents.md](agents.md), [models.md](models.md), and [voice.md](../voice.md).

## 1. What it is for

Hypergravity has no tour and no setup settings before the first task. A person who has never seen the app opens it, sees who can work on this Mac and which folder to work in, and sends a first task within two minutes without help. Someone on an empty Mac with no coding agent gets a free model that fits this Mac with an honest size and download time, and can write their first task while it downloads.

What a person can do with this that they cannot do today:
- Start straight in `StartView` on Mac instead of hitting the separate `WelcomeView` phone-settings window at launch.
- See Claude Code, Codex, Antigravity, and models on this Mac inline on first start, each showing `Ready` or the one missing step, with automatic detection of `claude auth login` in Terminal and one-click `Sign in` for Codex and Antigravity.
- Download a suggested free model directly from first start with its disk size and estimated time, write a task (including images and options) while it downloads, and queue it with `Start when ready`.
- Pick from recently modified folders (Git or plain folders) discovered safely without triggering macOS permission dialogs, and click one of three tailored starter sentences to fill the box.
- Pair an iPhone with clear instructions on what the Mac needs, clear handling when not on the same network, and send a first task immediately on `HomeScreen` after pairing.
- Add a second agent, add a model folder, or download another model later from `This Mac` (`MacView` and `MacScreen`) using the exact same rows.

## 2. What one sees

Visual look stays unchanged: near black (`HG.background`), `Newsreader` serif (`TypeStyle.brand` / `brandLarge`) only for `Hypergravity` and the `PairView` heading, `Geist` (`TypeStyle`) for UI, `Geist Mono` for paths, sizes, and commands, one accent filled button (`HG.accent`) per screen always in the same action slot, thin `Rule()` lines instead of boxes or cards, no decorative icons, no badges, and no emoji.

Decision: wait until the first sessions/status fetch finishes (`app.hasSessions` on Mac, `appState.serverStatus != nil` on iPhone) before deciding whether to show the inline `Who` and `Where` lists, rendering only the quiet black hole / loading view until then so returning users never see an empty-Mac flash. Once loaded, when `sessions` is non-empty and at least one agent or eligible model (`state == .loaded || .ready`) is ready, `StartView` hides inline `Who` and `Where` and keeps the hole, three starters, and `MessageBox`, so starting in the last project takes only the sentence and one tap.

### Mac: first start (`MainWindow`, 1,100 pt wide)

```text
+--- Sidebar (270 pt) -----------+--- StartView (830 pt, content maxWidth 720) --------------------------+
|                           [|]  |                                                                       |
| Hypergravity              (+)  |                            (  black hole  )                           |
|                                |                                                                       |
| (o) This Mac                   |  Who should work for you?                                             |
|     No agent or model          |  -------------------------------------------------------------------  |
|     19.4 of 36 GB free         |  ( ) Claude Code       Not signed in. Run `claude auth login` in      |
|                                |                        Terminal, and it connects automatically.       |
| Your sessions will be          |                        [ Copy command ]                               |
| listed here.                   |  -------------------------------------------------------------------  |
|                                |  ( ) Codex             Not signed in. Sign in here or in the          |
|                                |                        ChatGPT app.                       [ Sign in ] |
|                                |  -------------------------------------------------------------------  |
|                                |  ( ) Antigravity       Not installed on your Mac.    [ Open website ] |
|                                |  -------------------------------------------------------------------  |
|                                |  ( ) Qwen3.5 9B        Free model on this Mac, 6.0 GB, about 2 to     |
|                                |                        10 min   More models                  [ Get ]  |
|                                |  -------------------------------------------------------------------  |
|                                |                                                                       |
|                                |  Where?                                                               |
|                                |  -------------------------------------------------------------------  |
|                                |  (*) harbor-api        ~/Developer/harbor-api, 3 uncommitted changes  |
|                                |  ( ) my-site           ~/Developer/my-site                            |
|                                |  ( ) Choose a folder   macOS may ask for access so Hypergravity can   |
|                                |                        read and edit files there.                     |
|                                |  -------------------------------------------------------------------  |
|                                |                                                                       |
|                                |  Try starting with                                                    |
|                                |  “Continue with my 3 uncommitted changes”                             |
|                                |  “Explain why a check fails”                                          |
|                                |  “Explain how this project works”                                     |
|                                |                                                                       |
|                                |  +-----------------------------------------------------------------+  |
|                                |  | What should be done?                                            |  |
|                                |  |                                                                 |  |
|                                |  | Agent v   No agent v   harbor-api v              [ Start ]      |  |
|  ----------------------------  |  +-----------------------------------------------------------------+  |
|  Search          Pair a phone  |                                                                       |
+--------------------------------+-----------------------------------------------------------------------+

While Qwen3.5 9B downloads (the person can already write their first task):
  (*) Qwen3.5 9B   Downloading, 2.1 of 6.0 GB, 42 MB a second, 1 min 30 s left       [ Pause ]  Cancel
  Box footer:      Agent v   Qwen3.5 9B v   harbor-api v                         [ Start when ready ]
```

### iPhone: unpaired (`PairScreen`, 393 pt) and first task after pairing (`HomeScreen`, 393 pt)

```text
+--- PairScreen (393 pt) --------------+   +--- HomeScreen, 0 sessions (393 pt) ---+
|                                      |   | Hypergravity                 Your Mac |
|            ( black hole )            |   |                                       |
|             (orbit ring)             |   | Who should work for you?              |
|                                      |   | ------------------------------------- |
| Hypergravity                         |   | (*) Codex           Ready, Plus       |
| Run agents and models on your Mac,   |   | ( ) Claude Code     Sign in on Mac    |
| where your projects live.            |   | ( ) Qwen3.5 9B      6.0 GB, 2 to 10   |
|                                      |   |                     min       [ Get ] |
| Open Hypergravity on your Mac and    |   | ------------------------------------- |
| choose Pair a phone to show a code.  |   | Where?                                |
|                                      |   | ------------------------------------- |
| [        Scan pairing code        ]  |   | (*) harbor-api  3 uncommitted changes |
| [        Paste pairing link       ]  |   | ( ) my-site     ~/Developer/my-site   |
|                                      |   | Choose another folder               > |
| Your camera is only used to scan the |   | ------------------------------------- |
| code. iOS may ask for local network  |   | “Continue with my 3 uncommitted…”     |
| access to reach your Mac on Wi-Fi.   |   | “Explain why a check fails”           |
|                                      |   | “Explain how this project works”      |
|                                      |   | +-----------------------------------+ |
|                                      |   | | What should be done?         [img]| |
|                                      |   | | Agent v  Codex v        [ Start ] | |
+--------------------------------------+   +---------------------------------------+
```

### Parts from top to bottom

| Screen and part | Shows | Route and field | `shared/Design` / view part |
| --- | --- | --- | --- |
| Mac `Sidebar` header | `Hypergravity`, `+`, `This Mac`, loaded model or ready agent summary (`MacSentence` via `MacReadySummary`), free memory | `GET /api/status`, `GET /api/models`, `GET /api/agents` | `TypeStyle.brand`, `HoleOfThisMac`, `MacLines` |
| Mac `StartView` hole | Compact black hole (120 pt in first-start mode, up to 420 pt after) | `AppModel.isConnected`, `status` | `BlackHoleView(.opening)` / `QuietHole` |
| Mac/iPhone `Who` heading | `Who should work for you?` | Static (`Copy.FirstStart`) | `MacLabel` / `SectionLabel`, `Rule` |
| Mac/iPhone `Who` agent rows | Claude Code, Codex, Antigravity: `Ready, <plan>, from the <app> app` + usage, or `detail` + action; runs `watchAgents()` while visible | `GET /api/agents?in_view=true` (`state`, `plan`, `found_in`, `usage`, `detail`, `command`, `install`, `sign_in_on`, `sign_in`) | `ChoiceMark`, `MacRowText`/`RowText`, `AgentSetup(isFilled: false)`, `Rule` |
| Mac/iPhone `Who` local model row | Eligible `.loaded`/`.ready` model if present; on empty Mac top suggested model with decimal GB size + estimated time (`Get`, `More models`), `Open page` if `gated`, `room_line` if disk full, or memory/engine notice (`models: []` or `409`); live progress row while downloading | `GET /api/models`, `GET /api/models/suggested`, `GET /api/models/downloads` (`state`, `size_bytes`, `helper_bytes`, `gated`, `gated_line`, `page`, `room_line`, `progress`, `bytes_per_second`, `left_line`) | `ChoiceMark`, `ModelListRow`, `ModelProgressLine`, `MacPillStyle(isFilled: false)` / `PillButtonStyle(.outlined)` |
| Mac/iPhone `Where` list | Up to 3 recent folders (with uncommitted count if Git), plus `Choose a folder` + macOS folder permission half-sentence | `GET /api/workspaces/suggested` (`path`, `name`, `short_path`, `open_files`); fallback `AppModel.folders` / `GET /api/workspaces` | `MacChoiceRow` / `ChoiceRow`, `Rule`, `MacQuietStyle` / `LinkRowLabel` |
| Mac/iPhone starter sentences | 3 tappable sentences tailored to the chosen folder | `GET /api/workspaces/starters?path=` (`starters[].label`, `.prompt`, `.mode`) | `MacQuietStyle(HG.muted, .macRow)` / `QuietButtonStyle`, `Rule` |
| Mac `MessageBox` | Prompt, images, `ModeChoice`, `WorkerChoice`, `FolderChoice` (up to 200 folders), and the one filled button (`Start` or `Start when ready`) | Local draft + `POST /api/sessions` + WebSocket `send_message` | `MessageBox`, `KeyNotice`, `MacPillStyle(isFilled: true)` |
| iPhone `PairScreen` | Black hole + `OrbitRing`, `Hypergravity`, Mac requirement, filled `Scan pairing code`, outlined `Paste pairing link`, camera/Wi-Fi half-sentence | `AppState.macBefore`, `lastError` | `BlackHoleView`, `OrbitRing`, `TypeStyle.brandLarge`, `PillButtonStyle` |
| iPhone `ScanScreen` | Live QR finder, connecting status + Wi-Fi half-sentence, error line, `Paste pairing link` | `GET /health`, `GET /api/status` via `AppState.pair` | `ScreenHead`, `OrbitRing`, `StatusMark`, `PillButtonStyle` |
| iPhone `HomeScreen` (0 sessions) | Compact `Who`, `Where`, 3 starters, inline box (`Mode`, `Who`, image button, filled `Start` / `Start when ready`; `Where` only here per Rule 6) | Same routes as Mac | `ScreenPage`, `ChoiceRow`, `AgentSetup`, `PillButtonStyle` |
| Mac `MacView` and iPhone `MacScreen` (`This Mac`) | Memory ring + `ModelNowText`, `Agents` section (same 3 rows + `watchAgents()`), `Models on this Mac` + `Get a model` (`MacView` keeps `GetModelView` and adds inline `Model folders` footer/sheet with `Add folder` + drives pre-prompt; `MacScreen` adds `GetModelScreen` on `.phone` mode) | `GET /api/status`, `GET /api/agents?in_view=true`, `GET /api/models`, `GET /api/models/downloads`, `GET /api/models/suggested`, `POST/DELETE /api/models/places` | `MemoryHole`, `ModelNowText`, `AgentSetup(isFilled: false)`, `ModelListRow`, `ModelPlacesNoticeView` |
| Mac `PairView` | QR code in `OrbitRing`, serif `Scan with your iPhone`, ready agent + eligible model count (replaces LM Studio text), phone status, `OpenAtStartRow`, local-network half-sentence, `Copy pairing link`, `New code` | `POST /api/pairing`, `GET /api/devices`, `GET /api/agents`, `GET /api/models`, `GET /api/settings` | `OrbitRing`, `QRView`, `ChoiceMark`, `MacRowText`, `OpenAtStartRow` |

## 3. Every state

| State | What is shown | Button |
| --- | --- | --- |
| Nothing there yet (empty Mac) | All 3 agents show `detail` (`Sign in` / `Copy command` / `Open website`); local model row shows top fitting suggestion (size + time + `Get`), or `gated_line` (`Open page`), or `room_line` (no `Get`), or helper's `models: []` memory note, or `409` missing-engine note; `Where?` shows `Choose a folder` if no recent folders exist | Outlined `Get` / `Open page` / `Sign in` / `Copy command` per row; `Start` dimmed until eligible worker + folder + text (or `Start when ready` while downloading) |
| Still looking | Before initial `hasSessions` / `serverStatus != nil`: quiet black hole / loading view only (never flashes empty-Mac lists). Inside first-start: `Checking status` on `checking` agents; `Looking for models` while `models.looking`; `Looking for folders` while `workspaces/suggested` loads | None on looking rows; `Start` enabled as soon as an eligible worker + folder + text are ready |
| Helper not reachable | Mac: `NoticeView` (`HelperNotice` explains port taken, damaged settings, repeated crash, or failed start) with `QuietHole`. iPhone: `OfflineHome` (`ConnectionIssue` title, last connected time, message) | Mac: filled `Try again` / `Use port N` / `Show in Finder` + `Show log`. iPhone: filled `Try again` (or `Pair again`) + outlined `Connection` |
| One | Single ready agent or `.loaded`/`.ready` model selected with filled `ChoiceMark`; single folder selected; 3 starters for that folder | Filled `Start` in box |
| Many (200) | Sidebar/Home shows 4 states (Done collapsed to 5 with `Show all N`); `Where?` shows top 3 recent folders (full scrollable list behind `FolderChoice` / `FolderScreen`, capped at 200); `This Mac` shows search field when models > 6 | `Show all N`, `Choose a folder`, `Search` |
| An error | Agent sign-in failure renders in `HG.ink` inside `AgentSetup` (`Sign in` / `Dismiss`). Download (`507` disk full, `503` offline, `409`), folder, pairing, and session errors render in red `ProblemLine` / `NoticeLine` stating what happened, what stayed safe, and next step | Row retry (`Sign in`, `Resume`, `Try again`), `Dismiss`, or `Paste pairing link` |
| A very long name | Folder, model, or Mac names truncate tail at 1 line (`lineLimit(1)`) in headers and picker labels, wrap to 2 lines in rows; action buttons use `fixedSize()` so they never clip; full name in `.help` and VoiceOver | Same as normal row |
| Large text (`isAccessibilitySize`) | Horizontal rows stack vertically via `ViewThatFits` / `AnyLayout`; `ScreenPage` moves bottom buttons into `ScrollView`; `StartView` scrolls cleanly above `MessageBox` so the field stays reachable | Same buttons, full width where needed |
| Phone not on the same network | Pairing with relay on Mac: `probeFastestRoute` falls back from `lan` to `tailscale` to `wormhole` and pairs automatically. Pairing with relay off: `Copy.Pairing.noAnswer` says this code has no relay and names Wi-Fi or turning on Relay on Mac. Paired phone away without relay: `ConnectionIssue.needsLocalNetwork` | `Try again`, `Scan code`, or `Connection` |

## 4. What each tap, click, and key does

Nothing is started, removed, or sent without the person. Clicking a starter sentence never sends it; it only fills the box and focuses the cursor at the end. While `Who` is visible, `StartView` and `HomeScreen` run `watchAgents()` continuously (polling `GET /api/agents?in_view=true` every 2 s while any agent has `looksByItself` or `.checking`), so running `claude auth login` directly in Terminal updates the row even without clicking `Copy command`.

| Action | Trigger | While under way | On failure |
| --- | --- | --- | --- |
| Click/tap a ready `Who` row | Selects that agent or `.loaded`/`.ready` model in `window.new.worker` / `draft.worker` (disarms any `QueuedStart`) | Instant local state | None |
| Click `Sign in` (Codex on Mac/iPhone; Antigravity on Mac) | `POST /api/agents/{id}/sign-in` (`{"on": "mac"}` or `"phone"`) | Row shows `sign_in.line`, browser page opens (Mac) or large code + `Copy code` + `Open sign-in page` (iPhone); `watchAgents()` detects completion; `Cancel` calls `DELETE` | Row shows `sign_in.line` in `HG.ink` with `Sign in` and `Dismiss` |
| Click `Copy command` (Claude Code `claude auth login` or `too_old` update) | Copies `command` to clipboard; button reads `Copied` for 2 s | `watchAgents()` notices sign-in or update automatically | User can copy again or click `Check again` on older helpers |
| Click `Open website` (`missing` agent) or `Open page` (`gated` model) | Opens validated `https` URL in browser | `watchAgents()` notices install automatically | System browser error |
| Click `Get` on suggested free model | `POST /api/models/downloads` with `repo` and chosen `variant`; activates `ModelsWork.watch()` on `StartView`/`HomeScreen` | Row becomes `ModelListRow` with `ModelProgressLine`, decimal GB progress, `ModelRowWords.speedText` (`42 MB a second`), `left_line`, `Pause`, and `Cancel`; `Where?` and box stay live | Row shows helper error (`507`, `503`, `409`) with `Dismiss` |
| Click `More models` | Opens `GetModelView` (Mac) or `GetModelScreen` (iPhone) | Loads `GET /api/models/suggested` and search | Shows `onOfferLine` |
| Click/tap a `Where` row | Selects folder (disarms any `QueuedStart`), calls `GET /api/workspaces/starters?path=` | Keeps previous starters faded until fresh 3 arrive (<200 ms) | Falls back to 3 generic starters; folder stays selected |
| Click `Choose a folder` | Mac: `NSOpenPanel` (`FolderPanel.choose`, `canCreateDirectories = true`). iPhone: opens `FolderScreen` | Native panel / `Loading folders` | Panel cancelled = no change; iPhone 403/404 shows `ProblemText` |
| Click/tap a starter sentence | Fills box text (sets suggested `mode` only if unchanged), focuses box (disarms any `QueuedStart`) | Instant; never auto-sends | None |
| Click `Start` / press Return (Mac) or tap `Start` (iPhone) | Requires eligible worker + folder + text; checks `KeyWatch.maySend` and confirms Bypass if needed; calls `POST /api/sessions` then sends message. On iPhone `HomeScreen`, creates `ChatModel(session:)`, seeds `draft`/`pictures`, calls `chat.open()`, pushes `.chat(chat)` on the same main-actor turn, and calls `chat.send()` | Button reads `Starting` and disables; navigates to `ConversationView` / `ChatScreen` | Mac: `ProblemLine`, keeps draft. iPhone: `POST` failure keeps `EmptyHome` draft; WebSocket failure restores `draft`/`pictures` in `ChatScreen` |
| Click `Start when ready` (or press Return while downloading) | Checks `KeyWatch.maySend` and confirms Bypass if needed, then arms `QueuedStart` with full draft (`download_id`, `repo`, `variant`, `folder`, `mode`, `text`, `pictures`, `ownCopy`, `sandbox`, `effort`, `contextLength`, `approvesAll`); keeps `ModelsWork.watch()` active until resolved | Above box: `Starts once <model> finishes downloading` + `Cancel` (or paused/offline notice + `Resume`/`Cancel`). Editing text/images/options or switching worker/folder disarms `QueuedStart` keeping edits intact. On `.done`, waits for non-empty arrived `modelID` in refreshed `models` (`.ready`/`.loaded`, never `"download:<id>"`) before `POST /api/sessions` + send | Download failed/cancelled clears `QueuedStart`, keeps full draft intact, shows reason |
| Tap `Scan pairing code` (iPhone) | Opens `PairByCamera` (`ScanScreen`), requests camera if `.notDetermined`, verifies `/health` (`server_id`) before `fetchStatus()` and Keychain save | `StatusMark(.working)` + `Connecting to your Mac`; switches to `HomeScreen` on success | Shows `PairingModel.problem` and re-arms scanner after 1.5 s |
| Keys on Mac (`Commands.swift`) | `Return` sends (or arms `Start when ready`); `Option-Return` newline; `Command-O` `FolderPanel`; `Command-N` `StartView`; `Command-0` `This Mac`; `Command-Shift-P` `PairView`; `Esc` closes popovers/sheets | Same as clicks | Same as clicks |

Check against the plan tap table (`docs/plan/README.md`):
- `Start something in the last project`: last/top folder and eligible ready worker are pre-selected and box is focused, meeting "the sentence and 1 tap".
- `See what needs me` / `Know whether it works`: once any session exists, `HomeScreen` (iPhone) and `Sidebar` (Mac) show the 4-state list with 0 taps.

### Before macOS and iOS ask on their own

Each system prompt is preceded by half a sentence right next to the control that triggers it:
- **macOS folders (`Desktop`, `Documents`, `Downloads`)**: never probed at launch (`find.py` ignores Spotlight hits under these paths unless user-added; `main.py` `_build_quick_paths` stops probing `Desktop`/`Documents`); half-sentence sits under `Choose a folder` in `StartView`.
- **macOS external and network drives (`/Volumes/*`)**: ignored by Spotlight in `find.py` unless user-added; half-sentence stands beside `Add folder` in `MacView`'s inline `Model folders` footer/sheet, and `ModelPlacesNoticeView` shows `Open the setting` (`Outside.openPrivacyFilesAndFolders()`) on `no_access` / `drive_silent`.
- **macOS local network (`_hypergravity._tcp`)**: deferred via locked `app.state.mdns` controller until paired phones, startup invitations (`cli.py`), or `POST /api/pairing`; half-sentence stands in `PairView` beside the phone row.
- **macOS Login Items**: never registered without a click; `OpenAtStartRow` in `PairView` and `SettingsView` explains why, and `LoginTrouble` links to Login Items if macOS requires approval.
- **iOS camera**: shown on `PairScreen` below `Scan pairing code` before `AVCaptureDevice.requestAccess`.
- **iOS local network**: shown on `PairScreen` and `ScanScreen` while probing Wi-Fi before iOS shows its local network dialog.

## 5. Data

### Existing routes reused and shared rules

- **Eligible workers and unified priority**: only local models with `state == .loaded || state == .ready` (never `.downloading`, `.incomplete`, `.driveMissing`, `.noAccess`, `.tooLarge`, `.unsupported`, or synthetic `"download:<id>"`) may be selected as ready or counted in `PairView`/`MacReadySummary`. Mac (`AppModel`), iPhone (`AppState`, removing `"muse-glimmer-1.5-30b-mlx"` so `suggestedWorker` returns `Worker?`), and `hyg` (`choose_worker`) share one priority order (implemented in `FirstStartState.suggestedWorker`, keeping `Worker.suggested` intact for `AgentTests.swift`): (1) last session's worker if still usable; (2) currently `.loaded` local model; (3) first ready agent (`claude`, `codex`, `antigravity`); (4) default/last-used/first `.ready` fitting local model; (5) `nil`.
- **Agents (`agents_api.py`)**: `GET /api/agents?in_view=true&again=true`, `POST /api/agents/{id}/sign-in` (`{"on": "mac" | "phone"}`), `DELETE /api/agents/{id}/sign-in`. Uses `id`, `name`, `state`, `detail`, `command`, `install`, `sign_in_on`, `sign_in`, `found_in`, `plan`, `models`, `default_model`, `usage`, `notes`.
- **Models (`localmodels/routes.py`, `GetModelView.swift`)**: `GET /api/models?again=1`, `GET /api/models/suggested` (`409` `ENGINE_MISSING` when built-in engines are absent, treated as local-engine-unavailable rather than offline), `GET /api/models/search?q=`, `GET /api/models/downloads`, `POST /api/models/downloads`, `POST /api/models/downloads/{id}`, `POST/DELETE /api/models/places`. `DownloadEstimate` in `shared/` formats pre-download size in decimal Finder GB (`1e9`, matching `localmodels/words.py` `Downloading, X of Y GB` so sizes never jump, while keeping `ModelRowWords.sizeText`'s existing GiB unit for `GetModelTests`/`ModelPageTests`) and estimates time at 10 to 50 MB a second until live `bytes_per_second` and `left_line` arrive.
- **Pairing and status (`main.py`, `pairing.py`)**: `GET /health`, `GET /api/status`, `GET /api/workspaces?path=`, `POST /api/sessions`, `POST /api/pairing`, `DELETE /api/pairing`, `GET /api/devices`, `DELETE /api/devices/{id}`, `GET /api/settings`, `PATCH /api/settings`.
- **`hyg` (`hyg/commands.py`, `hyg/words.py`)**: reuses `hyg agents`, `hyg agents sign-in <name>`, `hyg get`, `hyg pair`, `hyg status`. `choose_worker` follows the unified priority order above (filtering out non-ready/downloading models); when neither a ready agent nor an eligible local model exists, raises `HygProblem(words.FIRST_START_NO_WORKER)` naming `hyg agents` and `hyg get`.

### What the helper still lacks

1. **`GET /api/workspaces/suggested`** (who may call: every paired phone and this Mac, `Depends(require_auth)`).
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

2. **`GET /api/workspaces/starters?path=<abs_path>`** (who may call: every paired phone and this Mac, `Depends(require_auth)`).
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
   Fields: `path: str`, `has_git: bool`, `open_files: int`, `has_checks: bool`, `kind: "web" | "code" | "docs" | "empty" | "other"`, `starters: list[{id: str, label: str (<=46 chars), prompt: str, mode: "ask" | "agent"}]`.
   Older helper: returns `404`. Both apps render 3 deterministic fallback starters from `shared/Models/FirstStart.swift`.

3. **Helper TCC silence and locked deferred Bonjour** (`main.py`, `devices.py`, `localmodels/find.py`; no route change).
   - `localmodels/find.py`: skip Spotlight hits under `~/Desktop`, `~/Documents`, `~/Downloads`, and `/Volumes/*` unless the file lies inside an explicit user-added `Place`.
   - `main.py` `_build_quick_paths`: remove `~/Desktop` and `~/Documents` probes (keep `default_workspace`, `~/Developer`, `~`).
   - `main.py` + `devices.py`: replace local `mdns_proc` with an `asyncio.Lock`-guarded `MdnsController` on `app.state.mdns`, torn down in `lifespan`'s `finally` block. Start `dns-sd -R` only when `devices.summary()`, `before.kept`, or `devices.has_invitations` (covering terminal QR in `cli.py`) is truthy at startup, or when `POST /api/pairing` runs.

## 6. Words

All drafts follow [voice.md](../voice.md): US English, sentence case, curly quotes and apostrophes, no periods on headings, status lines, or buttons, periods on notes and errors, no banned terms, no slashes. App strings live in `shared/Design/Copy.swift` (`Copy.FirstStart`), starter labels and prompts in `server/hypergravity_server/words.py`, and the `hyg` line in `server/hypergravity_server/hyg/words.py`.

| Place | Draft | Max |
| --- | --- | --- |
| `StartView` / `HomeScreen` section 1 heading | `Who should work for you?` | 30 |
| `StartView` / `HomeScreen` section 2 heading | `Where?` | 12 |
| `StartView` / `HomeScreen` starters heading | `Try starting with` | 24 |
| `StartView` / `HomeScreen` empty box prompt | `What should be done?` | 28 |
| Empty Mac free-model row subtitle | `Free model on this Mac, <size>, about <min> to <max> min` | 60 |
| Empty Mac free-model row subtitle (under 1 min) | `Free model on this Mac, <size>, under 1 min` | 50 |
| Empty Mac quiet link beside suggested model | `More models` | 16 |
| Box button while selected model downloads | `Start when ready` | 20 |
| Queued start status line above box (running) | `Starts once <model> finishes downloading` | 56 |
| Queued start status line above box (paused/offline) | `Waiting for <model> download to resume` | 56 |
| Queued start cancelled after download failure | `Session not started because <model> didn’t finish downloading.` | 90 |
| Folder row subtitle (Git with uncommitted files) | `<short_path>, 1 uncommitted change` / `<short_path>, <N> uncommitted changes` | 60 |
| Folder row while discovering | `Looking for folders` | 24 |
| Starter: uncommitted changes (`open_files > 0`) | `Continue with my 1 uncommitted change` / `Continue with my <N> uncommitted changes` | 46 |
| Starter: website (`kind == "web"`) | `Change the colors on the main page` / `Make this page work better on a phone` / `Explain how this site is put together` | 46 |
| Starter: project with checks (`has_checks`) | `Explain why a check fails` / `Add tests for the newest changes` / `Explain how this project works` | 46 |
| Starter: empty folder (`kind == "empty"`) | `Create a small website here` / `Start a Python script in this folder` / `Set up a new project here` | 46 |
| Starter: general / docs / fallback | `Summarize the files in this folder` / `Clean up and organize these files` / `Explain how this project works` | 46 |
| Pre-prompt: macOS folders (`Choose a folder` note) | `macOS may ask for access so Hypergravity can read and edit files there.` | 80 |
| Pre-prompt: macOS drives (`MacView` `Model folders` `Add folder` note) | `macOS may ask for drive access so Hypergravity can read projects or models there.` | 90 |
| Pre-prompt: macOS local network (`PairView` note) | `macOS may ask for local network access so your iPhone can connect on Wi-Fi.` | 86 |
| Pre-prompt: iOS camera (`PairScreen` note) | `Your camera is only used to scan the code.` | 50 |
| Pre-prompt: iOS local network (`PairScreen` / `ScanScreen`) | `iOS may ask for local network access to reach your Mac on Wi-Fi.` | 74 |
| `PairScreen` Mac requirement line | `Open Hypergravity on your Mac and choose Pair a phone to show a code.` | 80 |
| `This Mac` (`MacView` / `MacScreen`) agents heading | `Agents` | 14 |
| `This Mac` empty agents note (older helper) | `Update Hypergravity on your Mac to manage agents here.` | 64 |
| `Sidebar` `This Mac` subtitle without loaded model | `No agent or model` / `<Agent> ready` / `<N> agents ready` | 30 |
| `PairView` ready-agents row (replaces LM Studio line) | `Ready to work` (`1 agent ready` / `<N> agents ready`, `1 model ready` / `<N> models ready`) or `No agent or model ready` (`Sign in or get a model on your Mac.`) | 60 |
| `hyg` no-worker error (`hyg/words.py`) | `No agent or model is ready on this Mac. Run hyg agents to sign in, or hyg get to download a model.` | 110 |

## 7. Pieces to build

Each piece stays at or under 600 lines including tests. Every piece's tests exercise code changed by that piece and fail without it. Wave 1 (P1, P2, P3) runs in parallel; Wave 2 (P4, P6) runs in parallel after P2; Wave 3 (P5 after P4, P7 after P6) runs in parallel with disjoint files.

| Piece | Done when | Files it may change | Tests and verification | After |
| --- | --- | --- | --- | --- |
| **P1: Helper suggestions, starters, TCC silence, and locked Bonjour** | `GET /api/workspaces/suggested` scans dev roots (`follow_symlinks=False`, silent-drive guard, top-3 `git status` cap with timeout kill, `looking: true` on 300 ms cutoff); `GET /api/workspaces/starters` enforces phone allowlist (session roots + realpath-verified depth-2 dev folders, 403 elsewhere); `find.py` and `_build_quick_paths` skip unadded TCC paths; locked `app.state.mdns` starts on paired devices, `devices.has_invitations`, or `POST /api/pairing` | `server/hypergravity_server/first_start.py` (new), `server/hypergravity_server/main.py`, `server/hypergravity_server/devices.py`, `server/hypergravity_server/localmodels/find.py`, `server/hypergravity_server/words.py`, `server/tests/test_first_start.py` (new) | `pytest server/tests/test_first_start.py`: folder kinds, 200-cap + `looking: true`, top-3 `git status` + subprocess kill, symlink escape + silent drive, phone starter 200 (0-session dev folder) vs 403 (`~/Desktop`, `~/.ssh`, `$HOME`, symlink, outside `$HOME`), Spotlight + `_build_quick_paths` TCC exclusion, concurrent pairing + `has_invitations` mDNS lifecycle | none |
| **P2: Shared first-start model, `.phone` model filtering, calls, and copy** | `FirstStartState` (initial-load gate, unified `suggestedWorker` rejecting `"download:<id>"` and non-ready models, `409`/empty/`room_line`/`gated` rows), `DownloadEstimate` (decimal GB), `QueuedStart` (full draft, `KeyWatch` and Bypass confirmation, pause/edit disarm, arrived-`modelID`), `MacReadySummary`, `PermissionHint`, 404 fallbacks, `Copy.FirstStart`, and `.phone` filtering on `ModelsWork`/`GetModelRow` (no `.openAccessSetting`) | `shared/Models/FirstStart.swift` (new), `shared/Networking/FirstStartCalls.swift` (new), `shared/Design/Copy.swift`, `shared/Models/ModelsWork.swift`, `shared/Design/ModelParts.swift`, `mac/Hypergravity.xcodeproj/project.pbxproj`, `ios/Hypergravity.xcodeproj/project.pbxproj`, `tests/Tests/SharedTests/FirstStartTests.swift` (new) | `cd tests && swift test` (`FirstStartTests`: load gate, worker priority rejecting downloading/incomplete/driveMissing, `409`/empty/`room_line`/`gated` offers, decimal GB + time range, `QueuedStart` full lifecycle, `MacReadySummary`, 404 fallbacks, `.phone` `ModelsWork`/`GetModelRow` offer filtering) | none |
| **P3: `hyg` unified worker default and empty-Mac guidance** | `choose_worker` uses the unified priority order (ignoring downloading/unusable models); on an empty Mac with no ready agent or eligible model, prints `FIRST_START_NO_WORKER` naming `hyg agents` and `hyg get` and exits 1 | `server/hypergravity_server/hyg/commands.py`, `server/hypergravity_server/hyg/words.py`, `server/tests/test_hyg.py` | `pytest server/tests/test_hyg.py`: empty Mac prints guidance and exits 1; 0 sessions with ready Claude/Codex picks agent; skips unusable local models; loaded local model still wins | none |
| **P4: Mac first start, `PairView`, and retiring `WelcomeView` launch** | Launches straight into `StartView`; extracts `LaunchPolicy` into `mac/Hypergravity/Model/` dropping `openWelcome()` and the `isWelcomed` guard on `onOldPhone`; `StartView` gates on `hasSessions`, runs `watchAgents()` + `ModelsWork.watch()`, shows inline `Who`/`Where`/starters + `QueuedStart`; `Commands.swift` handles `Return` arming; `Choices.swift` shows up to 200 folders; `AppModel` uses `FirstStartState.suggestedWorker`; `PairView` counts ready agents + `.loaded`/`.ready` models + local-network note; `ReachHint` only when paired | `mac/Hypergravity/Views/StartView.swift`, `mac/Hypergravity/Views/PairView.swift`, `mac/Hypergravity/Views/PhoneHints.swift`, `mac/Hypergravity/Views/Choices.swift`, `mac/Hypergravity/App/Main.swift`, `mac/Hypergravity/App/Desk.swift`, `mac/Hypergravity/App/Commands.swift`, `mac/Hypergravity/Model/AppModel.swift`, `mac/Hypergravity/Model/WindowModel.swift`, `mac/Hypergravity/Model/Preferences.swift`, `mac/Tests/ModelTests.swift` | `xcodebuild test -project mac/Hypergravity.xcodeproj -scheme HypergravityTests` (`ModelTests.swift` verifies `LaunchPolicy` no-welcome + `onOldPhone` without `isWelcomed`, updated `isWelcomed` expectations, `AppModel`/`WindowModel` `QueuedStart` + eligible worker) and `xcodebuild build -project mac/Hypergravity.xcodeproj -scheme Hypergravity` | P2 |
| **P6: iPhone first start and `AppState.modelsWork`** | `AppState` owns `modelsWork: ModelsWork?` and removes `"muse-glimmer-1.5-30b-mlx"` (`suggestedWorker: Worker?`); `PairScreen`/`ScanScreen` add Mac requirement + camera/Wi-Fi notes; `HomeScreen` gates on `serverStatus != nil`, runs `watchAgents()` + `ModelsWork.watch()`, renders inline `Who`/`Where`/starters + `Start when ready`, and on `Start` seeds `ChatModel`, calls `chat.open()`, pushes `.chat(chat)`, and calls `chat.send()` so send failures keep draft; `NewSessionScreen` uses suggested folders | `ios/Hypergravity/Views/PairScreens.swift`, `ios/Hypergravity/Views/ScanScreen.swift`, `ios/Hypergravity/Views/HomeScreen.swift`, `ios/Hypergravity/Views/NewSessionScreens.swift`, `ios/Hypergravity/App/AppState.swift` | `xcodebuild build -project ios/Hypergravity.xcodeproj -scheme Hypergravity -destination 'generic/platform=iOS Simulator'` (all view-independent `.phone` decisions are tested via `cd tests && swift test` in P2; `ios/project.yml` defines no unit test target) | P2 |
| **P5: Mac `This Mac` keeps Agents, `Model folders`, and `MacSentence`** | `MacView` displays `Agents` above `Models on this Mac` and replaces the dead `Folders` Settings button with an inline `Model folders` footer/sheet (`Add folder` with macOS drives pre-prompt -> `ModelsWork.addPlace`, `Forget`); `SettingsView` drops duplicate `AgentsPage`; `MacSentence` moves into `mac/Hypergravity/Model/Standing.swift` delegating to `MacReadySummary` | `mac/Hypergravity/Views/MacView.swift`, `mac/Hypergravity/Views/SettingsView.swift`, `mac/Hypergravity/Views/Sidebar.swift`, `mac/Hypergravity/Model/Standing.swift`, `mac/Tests/ModelTests.swift` | `xcodebuild test -project mac/Hypergravity.xcodeproj -scheme HypergravityTests` (`ModelTests.swift` tests `MacSentence` for empty Mac, ready agents, loaded model, and helper errors) and `xcodebuild build -project mac/Hypergravity.xcodeproj -scheme Hypergravity` | P4 |
| **P7: iPhone `Your Mac` keeps Agents and `GetModelScreen`** | `MacScreen` adds `Agents` section (`watchAgents()`) and `Get a model` entry to `GetModelScreen`, reusing `appState.modelsWork` (P6) and `.phone` mode (P2) with no `Show in Finder` or `Open the setting` | `ios/Hypergravity/Views/MacScreen.swift`, `ios/Hypergravity/Views/GetModelScreen.swift` (new), `ios/Hypergravity/App/Navigator.swift`, `ios/Hypergravity/App/HypergravityApp.swift`, `ios/Hypergravity.xcodeproj/project.pbxproj` | `xcodebuild build -project ios/Hypergravity.xcodeproj -scheme Hypergravity -destination 'generic/platform=iOS Simulator'` (`.phone` row and offer logic tested via `cd tests && swift test` in P2) | P6 |

## 8. What is left out on purpose, and what is not certain

Left out on purpose:
- **Separate `WelcomeView` launch window**: conflicts with "No tour and no settings"; login item and menu bar controls stay in `PairView` and `SettingsView`.
- **Auto-sending a clicked starter sentence**: conflicts with "Nothing is started, removed or sent without the person"; filling and focusing the box keeps the person in control.
- **Starting without a folder (auto-creating a scratch folder)**: adds hidden disk state on minute one; `Choose a folder` already allows creating a folder explicitly, so scratch projects wait for a later step.
- **Scanning `Desktop`, `Documents`, `Downloads`, or external drives on launch**: would trigger unsolicited macOS permission prompts before the person acts; both Spotlight discovery (`find.py`) and `_build_quick_paths` (`main.py`) explicitly skip them unless user-added.
- **Changing `ModelRowWords.sizeText`'s GiB unit**: existing `GetModelTests` and `ModelPageTests` assert binary GiB (`1_073_741_824`); `DownloadEstimate` uses decimal Finder GB (`1e9`) to match `localmodels/words.py` without changing existing tests.
- **Historical per-project success stats on `This Mac`**: belongs to Step 5; Step 2 `This Mac` keeps agent readiness, plan, `found_in`, usage limits, setup actions, local models, and model folders.
- **Auto-installing Claude Code, Codex, or Antigravity**: makers require their own apps or installers, so Hypergravity opens `install.page` or copies `command`.
- **Bandwidth probe before downloading**: adds delay and unsolicited network traffic; a transparent 10 to 50 MB a second estimate switches to live measured speed once downloading begins.
- **New iOS XCTest target**: `ios/project.yml` currently has no unit test target, so all view-independent iPhone logic stays in `shared/` tested by `cd tests && swift test`.

Not certain:
- **Commercial sign-in terms for Codex and Claude Code**: still requires owner confirmation before paid release (Section 7 of `README.md`).
- **macOS Local Network prompt on inbound `Door` socket**: deferring `dns-sd` avoids mDNS prompts at launch, but whether macOS 26 triggers a prompt on `Door` binding `0.0.0.0` before a phone connects must be verified on a fresh macOS install during P1.
- **Retiring `WelcomeView.swift` file**: P4 stops launching it automatically; confirm with the owner whether to delete the file completely or keep it unreachable.
- **Pre-download estimate bounds (10 to 50 MB a second)**: conservative for broadband, slow on metered links; adjust once live `bytes_per_second` telemetry from users is observed.
