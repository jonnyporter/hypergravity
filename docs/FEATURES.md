# Hypergravity Feature & Windows Parity Specification

**0.1.0** · The latest Mac measurements cover [Perigee on Apple silicon](plan/perigee-metal-tree.md). Windows uses the GGUF backend. The Mac timing results do not establish Windows performance. For voice input, retain a recognizer’s interrupted words as an unsent draft for review. Keep the current typed draft intact and never replay a command from withdrawn speech.

Keep the model picker steady during a selection and the confirmation sheet wide enough to show both buttons while the details load. See the [Mac sheet tests](../mac/Tests/PageSizes.swift) and the [Windows handoff](windows-build-12.md) for team coordination, the Agents panel and Slingshot.

This document is the implementation reference for every feature, screen, interaction, state machine, design token, shader constant, shortcut, protocol, API route, and security boundary in Hypergravity. It maps the existing macOS, iPhone, server, engine, hands, and relay codebase directly to Windows 11 parity requirements.

Visual references live in [docs/look/README.md](look/README.md). Writing and copy conventions live in [docs/voice.md](voice.md). Architecture and security notes live in [ARCHITECTURE.md](../ARCHITECTURE.md) and [SECURITY.md](../SECURITY.md).

---

## 1. Architecture & Process Topology

### 1.1 Cooperating Components

Hypergravity runs as four local programs plus one optional zero-knowledge Cloudflare edge relay:

| Component | Source Location | Runtime & Boundary | Responsibilities |
|---|---|---|---|
| **`hypergravity-server`** | `server/hypergravity_server/` | Python 3.12+ FastAPI/Uvicorn daemon (`cli.py`, `main.py`) | SQLite persistence, Noise `HG3` encrypted transport, local and external coding agent orchestration, MCP client and bridges, `.env` vault and streaming secret scrubber, declarative rules, Night Shift, and the `hyg` CLI (`hyg/__main__.py`). |
| **`hypergravity-engine`** | `engine/Sources/`, `engine/DeckelCore/` | Standalone Swift 6 subprocess over concurrent NDJSON stdio (`engine.py`) | Non-locking private-index Git workspace facts, cross-worktree conflict radar (`git merge-tree`), hunk-level staging and undo, checkpoints and vaults, line-provenance landed verification, copy-on-write check/gate runner, process deck inspection/termination, file watching, and standalone `deckel` CLI/MCP server. |
| **`hypergravity-hands`** | `hands/Sources/HandsKit/` | Standalone native helper (`Hypergravity Hands.app` on macOS; `hypergravity-hands.exe` on Windows) over NDJSON stdio (`computer/hands.py`, `screen_stream.py`) | Two isolated modes: (1) default background GUI automation with secret redaction and non-activating overlays; (2) `--screen` owner-only H.264/HEVC remote display streaming and normalized remote input. |
| **Local Inference Workers** | `server/hypergravity_server/localmodels/` | Bundled `llama-server` (`.gguf` over Unix domain socket on macOS/Linux or `127.0.0.1:<ephemeral>` on Windows) and `mlx_worker` (`.safetensors` over stdio on Apple Silicon) | Local LLM inference, KV-cache prefix persistence, speculative decoding, and optional fallback to external LM Studio (`lmstudio.py`). |
| **`hypergravity-wormhole`** | `relay/src/` | Cloudflare Worker + SQLite-backed Durable Object (`WormholeRoom`) | Forwards opaque base64 `HG3` packets, seals `HookBox v1` webhooks, delivers zero-knowledge APNs pushes and Live Activities, and serves static guest HTML. |

### 1.2 Local Filesystem Layout & Configuration

Default state root is `<home>/.hypergravity/` (overridable via `HYPERGRAVITY_CONFIG` and `HYPERGRAVITY_DB`).

- `config.json` (mode `0600` on POSIX; user-only ACL on Windows): `host` (default `0.0.0.0` for `Door`), `port` (default `8765`), `token` (loopback Bearer secret), `mac_key` (32-byte X25519 static private key, base64url), `devices` (paired phones and computers with X25519 public key, `secret_id`, PSK, `rights`, `allow_terminal`, `screen_epoch`, push metadata), `server_id`, `lm_studio_url`, `default_workspace`, `default_model`, `wormhole_url` (e.g., `https://oovra-relay.pages.dev`), `wormhole_room_id`, `wormhole_host_secret`, `wormhole_client_proof`, `relay_enabled`, `bypass_modes`, `work_without_project`, `workers` (fallback order, auto-handover), `peers`, and `ssh_places`.
- `hypergravity.db`: SQLite database in WAL mode (`busy_timeout = 5000`, foreign keys ON, and `PRAGMA synchronous = FULL` on rule and Night Shift journal transactions).
- `hypergravity.lock` and `commands.json`: `InstanceLock` single-daemon lock and `CommandRegistry` PID/PGID crash-cleanup journal.
- `engine/`: `deckel.sqlite`, `Vault/`, `GateLogs/`, `Quarantine/`.
- `tools-secrets/`: AES-256-GCM per-scope encrypted secret blobs (`mcp_secrets.py`).
- `rules/webhooks/` and `rules/backups/`: AES-256-GCM webhook secrets and approved TOML snapshots (`rules_store.py`).
- `kept/`: AES-256-GCM 30-day rolling backups of `.env` and secret files (`files/keeping.py`).
- `computer/`: `allowed.json`, `learned.json`, and `<session_id>/steps.jsonl` plus redacted JPEG step captures.
- `screen.jsonl`: append-only `0600` audit log of owner remote screen sessions (`screen_stream.py`).
- `mcp-token` and `mcp.json`: opt-in persistent loopback MCP credentials (`agents/external_mcp.py`).
- `keybindings.json` (mode `0600`): customized desktop keyboard shortcuts.

### 1.3 SQLite Schema Overview (`hypergravity.db`)

- **Sessions & Turns**: `sessions` (workspace, `copy_of`, `agent_id`, `model_id`, `agent_mode`, `sandbox_policy`, `auto_approve`, `bypass`, `reasoning_effort`, `fast`, `plan_steps`, `last_run`, `later_until`, `archived_at`, `pinned_at`, `deleted_at`, `without_project`), `messages`, `tool_calls`, `approvals`, `questions`, `steers`, `line_comments`, `session_work` (JSON `WorkRecord`), `work_events` (monotonic `seq` feed), `run_spans`, `session_outcomes`.
- **Search**: `session_search_fts` (FTS5 virtual table over titles, messages, files, and comments).
- **Multi-Repo, Races & Batch Landing**: `merge_batches`, `multi_landings`, `plan_groups`, `plan_parts`, `races`.
- **External Agents, Tools & Surfaces**: `agent_accounts`, `agent_acp`, `agent_endpoints`, `mcp_servers`, `mcp_tools`, `skill_overrides`, `external_mcp_requests`, `sign_ins`, `terminals`, `widgets`, `snippets`.
- **Rules & Night Shift**: `rules_globals` (`paused_all`, `disk_paused`), `rules_state` (`enabled`, `enabled_hash`, `hook_id`, `last_cursor`, `consecutive_failures`, `paused_reason`), `rule_event_queue`, `rule_webhook_dedup`, `rule_runs` (`owner_kind IN ('rule','night')`), `rule_step_runs` (`idempotency_key`, `effect`, `state`, `payload_sha256`, `result_json`), `rule_journal_events`, `rule_suggestions`, `rule_dismissals`, `night_shifts`, `night_tasks`.
- **Guests**: `guest_links` (`secret_id`, `token_hash`, `proof_hash`, `psk_enc`, `expires_at`, `revoked_at`), `guest_suggestions`.

### 1.4 Cross-Platform Helper Support

The Python server (`hypergravity-server`) already runs on macOS, Windows, and Linux, with OS guards in `mcp_secrets.py`, `files/keeping.py`, `rules_store.py`, `screen_stream.py`, `localmodels/llama.py`, and `night_power.py`. Windows parity requires replacing POSIX-only hooks (`libproc`, `kqueue`, `pty`, `sandbox-exec`, `Security.framework`, `dns-sd`) with Win32 equivalents (detailed in Section 11) and shipping native Windows builds of `hypergravity-engine.exe`, `hypergravity-hands.exe`, `llama-server.exe`, and the desktop UI shell.

---

## 2. Design System & Visual Specification

### 2.1 Color Palette Tokens (`shared/Design/Colors.swift`)

Hypergravity is dark-only. Even when importing a light VS Code theme (`EditorTheme.swift`), light surfaces are mixed 84% toward Night `#0A0A0E`. All text tokens dynamically enforce WCAG >= 4.5:1 contrast via `RGB.readable(on:ratio:)`, fills and accents enforce >= 3:1, and warning/orb colors enforce OKLab distance >= `0.10` from the active accent.

#### Surface Presets (`ColorSettings.Background`)

| Token | Night (Default) | Black | Slate | Role |
|---|---|---|---|---|
| `HG.background` | `#0A0A0E` `(10, 10, 14)` | `#000000` `(0, 0, 0)` | `#14171C` `(20, 23, 28)` | Primary window canvas |
| `HG.raised` | `#15151B` `(21, 21, 27)` | `#111116` `(17, 17, 22)` | `#1F232A` `(31, 35, 42)` | Cards, composer box, sheets, floating panels |
| `HG.rule` | `#26262D` `(38, 38, 45)` | `#232329` `(35, 35, 41)` | `#30353E` `(48, 53, 62)` | 1 logical px hairline dividers |
| `HG.code` | `#101015` `(16, 16, 21)` | `#0A0A0D` `(10, 10, 13)` | `#1A1E24` `(26, 30, 36)` | Code blocks, diff backdrops |

Imported custom editor background rules: `raised = mix(base, #FFFFFF, 0.04)`, `rule = mix(base, #FFFFFF, 0.14)`, `code = base`.

#### Text & Neutral Tokens (Default Night)

| Token | Value | RGB | Role |
|---|---|---|---|
| `HG.ink` | `#ECEAE3` | `(236, 234, 227)` | Primary text and active icons |
| `HG.muted` | `#ABA9B0` | `(171, 169, 176)` | Secondary text, notes, inactive icons |
| `HG.dim` | `#87858F` | `(135, 133, 143)` | Section labels, timestamps, placeholders, outlined button borders |
| `HG.glass` | `mix(raised, ink, 0.12)` (`#2F2F33` on Night) | `(47, 47, 51)` | Unfilled round button disc |

#### Accent Presets (`ColorSettings.Accent`)

| Name | Preset Hex | RGB |
|---|---|---|
| Indigo (default) | `#9297FF` | `(146, 151, 255)` |
| Blue | `#6FB1FF` | `(111, 177, 255)` |
| Teal | `#4CC4B0` | `(76, 196, 176)` |
| Green | `#7CCF7A` | `(124, 207, 122)` |
| Amber | `#E6B155` | `(230, 177, 85)` |
| Rose | `#F08BB0` | `(240, 139, 176)` |

Derived accent tokens (Night + Indigo defaults):
- `HG.accent`: `#9297FF` (lifted to >= 3:1 contrast against surfaces).
- `HG.accentText`: readable at >= 4.5:1 on surfaces (`#9297FF` on Night).
- `HG.accentSoft`: `#1F2040` on Night+Indigo; otherwise `mix(background, accent, 0.17)` (used for user bubbles, selected tabs/segments, active sidebar row).
- `HG.onAccent`: first of `[#0A0A0E, #FFFFFF, #000000]` achieving >= 4.5:1 against `accent` (`#0A0A0E` on Indigo).

#### Semantic, Diff, Syntax & Black Hole Kelvin Tokens

| Token | Default Value | RGB | Rules & Fallbacks |
|---|---|---|---|
| `HG.bad` | `#FF7A60` | `(255, 122, 96)` | Destructive actions, errors, bypass warnings. Falls back to `#FFB545` or `#FF86C8` if OKLab distance to accent < `0.10`. |
| `HG.badSoft` | `#38201D` | `(56, 32, 29)` | Otherwise `mix(code, bad, 0.17)`. |
| `HG.dot` | `#FF5A3C` | `(255, 90, 60)` | Working orb / black hole companion. Falls back to `#FFC53D` or `#ECEAE3` if OKLab distance < `0.10`. |
| `HG.added` / `HG.addedBack` | `#6FD394` / `#11301F` | `(111, 211, 148)` / `(17, 48, 31)` | Green & Red default. Colorblind Blue & Orange mode uses `#7DB4FF` / `#FFB067` with auto-contrast tinted backgrounds. |
| `HG.removed` / `HG.removedBack` | `#FF8A87` / `#3B191B` | `(255, 138, 135)` / `(59, 25, 27)` | `HG.muted` must maintain >= 4.5:1 over both `addedBack` and `removedBack`. |
| Syntax (`codeParts`) | Keyword `mix(accentText, ink, 0.2)` / `#A9ACF7` / `#8FB8F0`; String `#DCB98A`; Number `#86C9BD`; Key `#93BFE6`; Comment `HG.dim` | OKLab distance >= `0.055` between syntax groups. |
| Black Hole Kelvin | `5600 K` (`holeBlueness = 0`) to `26000 K` (`1.0`) | Logarithmic: `5600 * (26000 / 5600)^blueness`. Slider gradient: `#E0914A` to `#F3ECE2` to `#8FB4FF`. |

### 2.2 Typography Scale (`shared/Design/Typography.swift`, `MacStyles.swift`)

Bundled fonts in `shared/Fonts/`:
- **Newsreader** (`Newsreader-Regular.ttf`, `Newsreader-Italic.ttf`): Brand name and major hero titles only (Sidebar wordmark, Welcome, Pair, About).
- **Geist** (`Geist-Regular.ttf`, Regular 400 and Medium 500): All UI prose and controls.
- **Geist Mono** (`GeistMono-Regular.ttf`): Code, file paths, diffs, counts, shortcuts, and monospaced digits.

| Token | Face | Size (pt/dip) | Weight | Line Height | Tracking (pt) | Usage |
|---|---|---|---|---|---|---|
| `.brandLarge` | Newsreader | 46 | Regular (400) | 1.05 | -0.92 | Hero display |
| `Welcome` title | Newsreader | 42 | Regular (400) | 1.08 | -0.84 | Welcome window heading |
| `Pair` title | Newsreader | 37 | Regular (400) | 1.08 | -0.74 | Pairing window heading |
| `.serifTitle` | Newsreader | 36 | Regular (400) | 1.10 | -0.72 | About window app name |
| `.brand` | Newsreader | 28 | Regular (400) | 1.20 | -0.42 | Sidebar "Hypergravity" wordmark |
| `.macTitle` | Geist | 22 | Medium (500) | 1.25 | -0.33 | Sheet/page titles, Changes header |
| `.macBar` | Geist | 15 | Medium (500) | 1.30 | 0 | Top bar title, Slingshot header, session heading |
| `.macBody` | Geist | 15 | Regular (400) | 1.50 | 0 | Conversation prose, composer input, body text |
| `.macRowStrong` | Geist | 14 | Medium (500) | 1.35 | 0 | Selected rows, buttons, pills, strong labels |
| `.macRow` | Geist | 14 | Regular (400) | 1.35 | 0 | List rows, settings items, tray rows |
| `.macNote` | Geist | 13 | Regular (400) | 1.40 | 0 | Subtitles, section headers (`MacLabel`), timestamps, quiet buttons |
| `.macMono` | Geist Mono | 12.5 | Regular (400) | 1.40 | 0 | Code blocks, diffs, file editors, facts |
| `.macMonoSmall` | Geist Mono | 12 | Regular (400) | 1.40 | 0 | Inline code in notes, shortcut hints, trailing counts |
| `Sized.code` | Geist Mono | 24 | Medium (500) | 1.30 | +1.0 | Verification and pairing codes |

Minimum desktop font size is 12 pt/dip. Respect OS text scaling (Windows Text Scale Factor and per-monitor DPI).

### 2.3 Spacing, Radii, Controls, Lighting, Icons & Motion

- **Margins & Gaps**: `Sized.side = 20`, `Sized.top = 20`, `Space.card = 16`, `Space.bottom = 6`, `Sized.blockGap = 18`, `Sized.itemGap = 8`, Settings `PageScroll` padding `28`, Modal/Sheet padding `26`.
- **Corner Radii**: Cards and floating panels (`MenuBarPanel`, `QuickQuestion`, `SearchPanel`, `FinderPanel`): `14` continuous; `SheetBacking`: `12`; Slingshot panel: `26` continuous; Slingshot input box: `20`; Slingshot user bubble: `15`; Segment container: `13` (inner selected pill `10`, padding `3`); Text inputs/rows: `9` to `10`; Code boxes: `8`; Icon hover plate: `7`; Pills and switches: full capsule (`height / 2`).
- **Control Dimensions**:
  - **Pill button (`MacPillStyle`)**: Height `32` (compact `28`, Pair/Welcome `36`), horizontal padding `16`, outlined stroke `1px HG.dim`. **Hard rule**: at most one filled accent pill per visible screen or window.
  - **Quiet text button (`MacQuietStyle`)**: `minHeight = 28`, text shifts from `HG.muted` to `HG.ink` on hover, opacity `0.6` pressed, `0.4` disabled.
  - **Switch (`MacSwitchStyle`)**: `42 x 24` capsule, `16 x 16` knob with `4` inset; off uses `1.5` stroke `HG.dim` and `HG.muted` knob; on uses `HG.accent` fill and `HG.onAccent` knob.
  - **Icons & Dividers**: `Sized.icon = 18`, `iconSmall = 16`, `iconTiny = 12`, hit target `iconSide = 28` (`44` at large text), round send/new button `round = 30`, `roundSmall = 24`, hairline divider `Rule = 1` logical px `HG.rule`.
- **Single-Lamp Depth & Lighting Law (`docs/plan/depth.md`, `SurfaceDepth.swift`)**:
  - One fixed light source at `L = (-0.62, -0.52, 0.59)` (upper-left, slightly forward of glass; x right, y down, z toward viewer).
  - Raised surfaces (`Surface`): `HG.raised` fill, `1 physical px` border gradient from `white 9%` (top-left) to `white 2%` (bottom-right) at opacity `min(1, 0.45 + 0.25 * z)`, and drop shadow `black 40%`, offset `(1.05 * z, 0.88 * z)`, blur `2.4 * z`.
  - Lift levels: card `z = 1`, held/hovered card `z = 2`, sheet `z = 3`. Underlying page retreats by `min(1.25, 0.008 * extent)` when a confirmation sheet opens.
- **Procedural Icon System (`Icons.swift`, `IconBody.swift`)**:
  - Over 80 icons drawn from code on a 24-unit grid (20 units active, `corner = 3`, stroke `max(1, round((0.6 + size * 0.055) * scale))`).
  - Rendered offscreen at 4x supersampling (2x above 200 px) with satin-metal bevel shading and recessed dark-glass panes (`panes` path), cached per `(form, pixels, scale, hex, lie)`.
  - Four lies: `resting`, `pressed` (no shadow, `+1` dip y offset), `inset` (carved into filled buttons), and `flat` (high contrast). On Windows, port `IconPen` + `IconBody` to CPU bitmap generation (cached by key) or Direct2D/Skia so icons match pixel-for-pixel.
- **Status Marks (`MarkBody.swift`)**: 7 kinds (`working`: animated orbiting orange body over tiny black hole ring; `waiting`: lit accent sphere; `ready`: lit accent ring; `done`: dim ring with dot; `arrived`: muted checkmark; `failed`: bad X with overlapping shadow; `unfinished`: split ring).
- **Motion Curves**: `fall = cubic-bezier(0.90, 0.60, 1, 0.94)`, `rise = cubic-bezier(0, 0.06, 0.10, 0.40)`, `settle` critically damped `280 ms` (`Lift.value(at:)`), `merge = 540 ms`, `wave = 360 ms` (`900 ms` max event). Zero motion when idle or when OS Reduced Motion is enabled.

### 2.4 Window, Panel, Settings & Sheet Geometry

| Surface | Default Size (dip) | Min Size (dip) | Layout & Chrome Rules |
|---|---|---|---|
| **Main Window** | `1180 x 760` (saved frame) | `720 x 480` (`400h` with `ComputerStopBar`) | Unified titlebar, `TopBar` height `52` (or `76` with work facts). |
| **Sidebar** | `clamp(round(width * 0.245), 260, 300)` + `1px` right `HG.rule` | Auto-hidden (`givesUpList`) when `hasSide` and `width in [780, sidebar+780)` | `52` header (Newsreader wordmark + round New button), `HoleOfThisMac(62)`, State/Project segmented toggle, `26` fixed pending-updates band, scrollable list, `UpdateLine`, `44` footer (Search left; Rules if quiet; Slingshot, Phone, Settings right). |
| **Middle Column** | `flex`, content max-width `720` (`ownWidth = 480`) | `420` when side panel open | Covered by Side Panel (`sideCovers = true`) if `rest - 420 < 360`. |
| **Right Side Panel** | `440` (saved `SidePanelWidth`), draggable `9` hit strip | `360` (`SplitDiff` switches to 2 columns at `>= 760`) | `52` `TopBar` with adaptive tabs (text collapses to icon-only when narrow) + Close button. Tabs: Changes, Plan, Files, Checks, Environment (`.env`), Agreed, Preview, Agents, Pull Request, Clash, Main, Race, Work List. |
| **Separate Session Window** | `860 x 700` (cascaded `+28, +28`) | `480 x 480` | `MainWindow` with `isSingle: true` (no sidebar). |
| **Separate File Window** | `860 x 720` (cascaded `+28, +28`) | `420 x 260` | Standalone `FileWindow`. |
| **Request Page Window** | `1180 x 820` | `480 x 400` | Embedded webview (`hg-page://page/`) rendering HTML diff book (`look/pages/pull-request.png`). |
| **Settings Window** | `780 x 560` (fixed) | `780 x 560` | Standard titled bar, `216` left nav + `1px` rule + `563` detail pane. **Exact 14-section order**: (1) General, (2) Permissions, (3) Work in other apps, (4) Voice, (5) Colors, (6) Plan limits, (7) Other computers, (8) This PC / This Mac, (9) Models, (10) Agents, (11) Connection, (12) Language, (13) Keyboard, (14) Trackers. |
| **Pair Window** | `880 x >=460` (fixed) | `880 x 460` | Left `340x340` QR (`204x204` inside `14` warm cream `#E8E6DF` card) over `560` BlackHole with `HoleCompanion.aroundCard`. |
| **Welcome Window** | `920` wide (fixed) | `920` | Left `330x330` `PhoneInOrbit` over `520` masked BlackHole. |
| **About Window** | `440 x 480` (fixed) | `440 x 480` | `230` BlackHole (`190` frame height), `Newsreader 36` title, Licenses sub-view. |
| **Menu Bar / Tray Flyout** | `360` wide, auto-height | `360` | Borderless floating panel, radius `14`, `1px HG.rule`, `22` horiz / `20` top / `10` bottom padding. |
| **Slingshot Panel** | `min(340, screenW - 16)` x max `min(560, screenH - 24)` | Bottom-anchored growth | Borderless floating panel, radius `26`, `HG.raised`, top drag grip, anchored bottom-right (`maxX - W - 20`, `minY + 20`). |
| **Quick Question Panel** | `620` wide, auto-height (answer scroll `60..420`) | `620` | Borderless floating panel, radius `14`, `1px HG.rule`, centered at 20% from top of screen. |
| **Search (`Ctrl+K`) / Finder (`Ctrl+P`, `Ctrl+Shift+F`)** | `560` wide (`680` for word search), `90` from window top | Window overlay | `50%` black scrim, `HG.background` card, radius `14`, `1px HG.dim` border. |
| **Model Chooser Popover** | `190` left agents column + `1px` rule + right models column | Popover | Top search field, 2 columns, bottom dials (reasoning effort, fast toggle, context length). |
| **Confirmation Sheets (`SureSheet`, `AskView`)** | `456` max width (`420` AskView, `440..480` Agent sheets, `500` PermissionSheet) | Sheet | `SheetBacking` (radius `12`, `z = 3`), `500 ms` arming delay on destructive/confirm actions. |

### 2.5 Menu Bar / Windows System Tray Icon & `360dip` Flyout (`MenuBarPanel.swift`, `StatusItem.swift`)

- **Tray Icon (`MenuBarMark`)**: `24 x 18` dip monochrome template icon drawn tilted `-9` degrees: outer gravitational lensing arches (upper ellipse `10.8 x 10.2` at `(-5.4, -4.1)`, lower `9.7 x 9.2` at `(-4.85, -5.3)`), cleared circular event horizon (`r = 3.7`), cleared `2.6` foreground gap curve, and tapered Bezier equatorial accretion disk sweeping `x = -10.9..+10.9`. When `waitingCount > 0`, carves a `5.4` clear halo at `(17.6, 12.2)` and fills a `3.6` dot at `(18.5, 13.1)`. On Windows, switch monochrome ink between white (dark taskbar) and black (light taskbar) based on `SystemUsesLightTheme` and render crisp icons at 100%, 125%, 150%, and 200% DPI.
- **Flyout Anatomy (`360dip` wide, top to bottom)**:
  1. Optional one-time introduction banner when the last window closes explaining background persistence ("Hypergravity stays in the system tray").
  2. Header: `HoleOfThisMac(104)` on the left; loaded model status and "Choose model" / "Change model" picker on the right.
  3. Conditional `ComputerStopBar` when agents are active in other apps.
  4. Compact `PlanLimitsTable` (clicking opens This PC / This Mac).
  5. `24dip` pending-updates bar (hovering freezes row order).
  6. Up to 5 active/waiting/ready sessions (`SessionGroups.mostInMenuBar`) with inline actions (only the first actionable row receives the filled accent pill; hovering working-only rows reveals a trailing Stop icon), plus "+N more" link or idle status line.
  7. Optional Slingshot toggle row with its global shortcut label.
  8. Paired phone connection status plus "Pair a phone" / "Pair another" outlined pill (`height: 30`).
  9. `OpenAtStartRow` switch and `Keep awake while working` switch (`MacSwitchStyle`).
  10. Footer bar: `New session` (`+` icon), `Open window`, spacer, `Quit`.
- **Dismissal & Motion**: Click outside or `Esc` closes the flyout unless a child popover (such as ModelChooser) is open above it. Fade plus `6dip` vertical slide (`160 ms` ease-out open, `150 ms` ease-in-out close; instant with Reduced Motion).

### 2.6 BlackHole Metal-to-HLSL (Direct3D 12) Shader Specification

The black hole is rendered live by GPU shaders (`shared/Shaders/BlackHoleShader.metal` and `Light.h`), not pre-rendered video. On Windows, port both files line-by-line to HLSL (Direct3D 12 / DXIL rendered via WinUI 3 `SwapChainPanel` or DirectComposition) keeping exact math constants, integration order, and LUT generation:

- **Entry Points (sharing `holeAt` pixel function)**:
  1. `hypergravityBlackHole`: Standalone or ring-clipped hole (`sky = float4(0)`).
  2. `hypergravityHoleInSky`: Start page wide sky (`3.2x` width, `2.3x` height of hole size) adding gravitationally lensed background stars (`starsAt`, 2 cell grids: 11 and 23) and CPU-computed Keplerian tidal star threads (`threads`).
- **Physics & Constants**:
  - Schwarzschild units (`r_s = 1`): horizon `r = 1.0`, photon sphere `r = 1.5`, ISCO `r = 3.0`, critical impact parameter `b = 2.59807621135`, `kCameraDistance = 26.0`, disk inner/outer `2.55..9.8`, half-opening `kOpening = 0.045`, advection cycle `kAdvectionCycle = 60.0` (64 cycles = `3840.0` phase period).
  - Default `BlackHoleLook`: `exposure = 1.7`, `turbulence = 1.35`, `glare = 0.03`, `elevation = 0.08 rad`, `roll = -0.16 rad` (`9.2` deg), framing extent `10.5 r_s` (open) or `7.15 r_s` (ring).
  - Ray integration: 4th-order Nystrom ODE solver on `u'' = 1.5 u^2 - u` (`8` steps for primary image, `10` steps for secondary/tertiary images), plus closed-form exponential `rung` / `ringBand` analytical antialiasing for higher photon rings.
  - Volumetric disk: `5` layers when `size >= 180dip` and not thermally throttled; `3` layers otherwise and on secondary images.
  - Relativistic Doppler and gravitational redshift: `g = sqrt(1 - 1.5/r) / (1 - omega * momentum)` feeding Planckian blackbody polynomial `glowing(kelvin)` (`1500 K` to `40000 K`) in `Light.h`.
  - Filmic tone curve: 7% luminance crosstalk `mix(light, dot(light, (0.35, 0.45, 0.20)), 0.07) + ember`, then `film = light * (1 + light/25) / (light + 0.62)`, gamma `pow(saturate(film), 1/2.2)`, premultiplied alpha, and stationary triangular PCG dither `dither(pixel) / 255`.
- **CPU-Generated GPU Resources**:
  1. **`DiskGas` SRV Texture**: `128 x 256 x RGBA8_UNORM` (`131,072` bytes), generated once at startup (`DiskGas.make()`, deterministic xorshift64 seed `(7 * 0x9e3779b97f4a7c15) | 1`, 72 waves per channel across 4 frequency octaves with thread sharpening).
  2. **`HoleSwarm` Buffer**: Used only by `hypergravityHoleInSky`. Header holds `32 x 20 x 40` (`25,600`) `uint8` 1-based tile indices (`0` terminates), followed by up to 255 `Piece` structs (`3 x float4 = 48` bytes each: `ends`, `light`, `place`). Updated per frame on CPU with 3 Newton steps via `HoleSwarm.follow`.
  3. **Constant Buffer (`cbuffer`)**: `8 x float4` (`bounds`, `camera`, `plasma`, `effects`, `quality`, `body`, `orbit`, `colour`) plus `sky` for the wide variant.
- **Framerate & Power Discipline (`BlackHolePace`)**:
  - `0 fps` (static cached frame) when `size < 72dip`, occluded/unfocused, Reduced Motion, Battery Saver, thermal throttling, or asleep after `30 s` idle plus `5 s` spin-down.
  - `12 fps` resting/awake; `30 fps` while `HoleCompanion` orange body orbits (`14 s` period); `60 fps` cap during pointer drag/ripple (settles for `2.5 s` after release).
- **Conversation Backdrop (`HolePhotograph` / `HoleBehind`)**:
  - Pre-baked once per palette on CPU as a `384 x 384` premultiplied RGBA bitmap from 16 Gaussian light points modeled after M87* (12 ring points + 4 outer points) colored by `glowing` + film curve (never recolored orange).
  - Caches two bitmaps: `alone` (`0.75` light while only a short first user message exists) and `behind` (binary-searched `rest(palette)` so `HG.dim` holds `>= 4.55:1` contrast over its brightest pixel).
  - On first send, runs a `2.8 s` shader camera rise to `73` deg elevation + blur + crossfade into the static bitmap, costing zero GPU afterwards. Disabled under High Contrast; skips animation under Reduced Motion.

### 2.7 Keyboard Shortcuts & Windows Conflict-Free Mapping

All 46 customizable commands live in `shared/Resources/default-keybindings.json` and persist user overrides to `<home>/.hypergravity/keybindings.json` (`0600`). Windows maps macOS `Cmd` -> `Ctrl` and `Opt` -> `Alt`. Where macOS uses `Ctrl+Cmd+<key>` or system-reserved Windows chords (`Alt+Space`, `Ctrl+Esc`), Windows assigns conflict-free defaults below.

#### Global System Hotkeys (`HotKey.swift`, `Preferences.swift`)

| Action | macOS Default | Windows Default (Conflict-Free) | Notes |
|---|---|---|---|
| **Quick Question** | `Opt+Space` (disabled by default) | `Ctrl+Alt+Space` (or `Alt+Shift+Q`, configurable) | `Alt+Space` opens the Windows system menu and must not be claimed. |
| **Slingshot Toggle** | `Opt+Shift+Space` (enabled by default) | `Alt+Shift+Space` (configurable) | Registered via Win32 `RegisterHotKey`. |
| **Slingshot Emergency Stop** | `Ctrl+Esc` or triple-`Esc` within `0.7 s` | Triple-`Esc` within `0.7 s` + `Ctrl+Alt+Esc` (or `Pause`) | `Ctrl+Esc` opens the Windows Start Menu; triple-`Esc` runs via `WH_KEYBOARD_LL` only while Slingshot is active. |

#### All 46 Customizable Commands

| Group | Command ID | macOS Default | Windows Default | Context |
|---|---|---|---|---|
| **Sessions** | `newSession` | `Cmd+N` | `Ctrl+N` | everywhere |
| | `openFolder` | `Cmd+O` | `Ctrl+O` | everywhere |
| | `ownWindow` | `Shift+Cmd+O` | `Ctrl+Shift+O` | everywhere |
| | `search` | `Cmd+K` | `Ctrl+K` | everywhere |
| | `decisions` | `Opt+Cmd+J` | `Ctrl+Alt+J` | everywhere |
| | `nextWaiting` | `Cmd+J` | `Ctrl+J` | everywhere |
| | `previousSession` | `Opt+Cmd+Up` | `Ctrl+Alt+Up` | everywhere |
| | `nextSession` | `Opt+Cmd+Down` | `Ctrl+Alt+Down` | everywhere |
| | `pin` | `Ctrl+Cmd+P` | `Ctrl+Alt+I` | everywhere |
| | `later` | `Shift+Cmd+L` | `Ctrl+Shift+L` | everywhere |
| | `archive` | `Shift+Cmd+E` | `Ctrl+Shift+E` | everywhere |
| | `rename` | `Cmd+R` | `Ctrl+R` (or `F2`) | everywhere |
| | `delete` | `Cmd+Backspace` | `Ctrl+Backspace` | everywhere |
| **Message** | `dictate` | `Opt+Cmd+M` | `Ctrl+Alt+M` | everywhere |
| | `readAloud` | `Ctrl+Cmd+L` | `Ctrl+Alt+L` | everywhere |
| | `copyLastAnswer` | `Ctrl+Cmd+C` | `Ctrl+Alt+C` | everywhere |
| | `send` | `Return` | `Enter` | composer |
| | `steerNow` | `Cmd+Return` | `Ctrl+Enter` | composer |
| | `stop` | `Cmd+.` | `Ctrl+.` | everywhere |
| | `approve` | `Shift+Cmd+A` | `Ctrl+Shift+A` | everywhere |
| | `reject` | `Shift+Cmd+R` | `Ctrl+Shift+R` | everywhere |
| **Files** | `findFile` | `Cmd+P` | `Ctrl+P` | everywhere |
| | `findWords` | `Shift+Cmd+F` | `Ctrl+Shift+F` | everywhere |
| | `goToLine` | `Cmd+L` | `Ctrl+L` | files |
| | `save` | `Cmd+S` | `Ctrl+S` | files |
| **Window** | `sidebar` | `Ctrl+Cmd+S` | `Ctrl+B` (or `Ctrl+Alt+S`) | everywhere |
| | `listOrder` | `Opt+Cmd+G` | `Ctrl+Alt+G` | everywhere |
| | `changes` | `Opt+Cmd+1` | `Ctrl+Alt+1` | everywhere |
| | `plan` | `Opt+Cmd+2` | `Ctrl+Alt+2` | everywhere |
| | `files` | `Opt+Cmd+3` | `Ctrl+Alt+3` | everywhere |
| | `checks` | `Opt+Cmd+4` | `Ctrl+Alt+4` | everywhere |
| | `env` | `Opt+Cmd+5` | `Ctrl+Alt+5` | everywhere |
| | `agreed` | `Opt+Cmd+6` | `Ctrl+Alt+6` | everywhere |
| | `preview` | `Opt+Cmd+7` | `Ctrl+Alt+7` | everywhere |
| | `agents` | `Ctrl+Cmd+A` | `Ctrl+Alt+A` | everywhere |
| | `request` | `Ctrl+Cmd+B` | `Ctrl+Alt+B` | everywhere |
| | `terminal` | ``Ctrl+` `` | ``Ctrl+` `` | everywhere |
| | `copyDiff` | `Shift+Cmd+C` | `Ctrl+Shift+C` | changes |
| **This Computer** | `showInFinder` | `Opt+Cmd+R` | `Ctrl+Alt+E` | everywhere |
| | `openTerminal` | `Shift+Cmd+T` | `Ctrl+Shift+T` | everywhere |
| | `project` | `Opt+Cmd+P` | `Ctrl+Alt+P` | everywhere |
| | `rules` | `Ctrl+Cmd+R` | `Ctrl+Alt+U` | everywhere |
| | `thisMac` | `Cmd+0` | `Ctrl+0` | everywhere |
| | `pair` | `Shift+Cmd+P` | `Ctrl+Shift+P` | everywhere |
| | `keyboard` | `Cmd+/` | `Ctrl+/` | everywhere |
| | `whyLine` | `Opt+Cmd+Y` | `Ctrl+Alt+Y` | everywhere |

#### Fixed & Context Shortcuts

- Sessions 1..9: `Cmd+1..9` (`Ctrl+1..9`); Main Window: `Opt+Cmd+0` (`Ctrl+Alt+0`); Settings: `Cmd+,` (`Ctrl+,`); Undo / Redo: `Cmd+Z` / `Shift+Cmd+Z` (`Ctrl+Z` / `Ctrl+Shift+Z` or `Ctrl+Y`).
- New line in composer: `Opt+Return` on macOS, `Shift+Enter` on Windows. Close panel or overlay: `Esc`.
- Changes view: `Ctrl+F` find, `F` mark file fine, `J` / `]` next change, `K` / `[` previous change.
- Find bar: `Ctrl+F`, `Ctrl+Alt+F`, `F3` / `Ctrl+G` next, `Shift+F3` / `Ctrl+Shift+G` previous, `Ctrl+E` use selection.

---

## 3. Sessions, Conversations, Composer & Organization

### 3.1 Start Page, Modes, Sandboxing & Queued Starts

- **Window Places**: Each window tracks an independent `Place`: `.start` (black hole in wide sky + composer + Slingshot button), `.session(id)`, `.project(path)`, `.decisions(sessionIDs?)`, `.rules`, or `.mac` (This Computer: memory, models, storage, doctor, tools).
- **Agent Modes (`AgentMode`)**:
  - `ask`: Read-only answers; mutating, shell, web, and MCP tools disabled.
  - `plan`: Read-only exploration plus `update_plan` and `ask_user`; makes no file edits.
  - `agent` (UI label **Confirm**, typed `/mode confirm`): Asks before editing files or running commands unless `auto_approve` is active.
  - `auto` (default for new sessions): Runs automatically within workspace guardrails; external agents with built-in automatic review use their own reviewer, while local models and custom endpoints use Hypergravity's stakes judge.
  - `bypass`: Offered only when `/api/status` advertises `bypass_modes: true` (sent on wire as `auto` with `bypass: true`). Requires explicit confirmation; switching back to `auto` takes effect immediately.
- **Sandbox Policies (`SandboxPolicy`)**:
  - `workspace` ("Project"): Writes limited to the project folder.
  - `read_only`: Commands cannot write files anywhere.
  - `unrestricted`: Commands can write anywhere (SDKs, Docker, global package caches).
- **Reasoning Effort, Fast & Context Length**:
  - Helper-advertised effort levels (`none`, `on`, `minimal`, `low`, `medium`, `high`, `xhigh`, `max`, `ultra`, `persistent`) with nearest-level fallback (`nearest(in:)`) on worker switch.
  - Local models expose a **Conversation length** (`context_length`) dial with live RAM/VRAM estimates (`context_memory`) and an optional **Fast** toggle.
- **Work Without a Project (`WithoutProject`)**:
  - Sentinel folder `hypergravity://work` lets users start immediately without selecting a repo.
  - The helper creates `<home>/Hypergravity/YYYY-MM-DD <first words>` (or `Hypergravity Files`), removes it automatically if empty, and supports promoting it to a full project later (`POST /api/sessions/{id}/project`). Older helpers fall back to a read-only question folder in `ask` mode.
- **Queued Start While Downloading**: Picking a downloading model (`download:<id>`) queues `QueuedStart.Draft` (folder, mode, text, images, `own_copy`, repos, sandbox) and launches automatically on download completion.
- **Suggested Folders & Starters**: `GET /api/workspaces/suggested` and `GET /api/workspaces/starters` populate recent project folders and starter prompts on the Start page.

### 3.2 Composer, Steering, References, Secret Detection, Drafts & Attachments

- **Live Steering Queue**:
  - Idle Enter sends a normal turn. While active (`loading_model`, `thinking`, `streaming`, `running_tool`, `waiting_approval`, `waiting_answer`), Enter queues a **Steer** (`mode: "queue"`) and `Ctrl+Enter` (`Cmd+Return`) sends `mode: "interrupt"` ("Steer now").
  - Queued steers appear in a strip above the composer supporting edit, reorder within `queue_group`, cancel, pause when Stop is pressed (`paused: true`), and per-steer worker override.
- **Per-Turn Worker Override (`TurnWorker`)**: Typing `@agent:model:effort` (or selecting an agent row in `@` autocomplete, with quick-pick shortcuts `Ctrl+Alt+1..9` / `Opt+Cmd+1..9`) attaches a per-message worker chip without altering the session's primary worker.
- **Autocomplete References (`ComposerReferences`)**:
  - `@`: Session files/documents (excluding `.env` and secret files), other sessions (`@[Title] (id) focus`), projects, and available agents/models/efforts.
  - `#`: Open issues and pull requests in the current project.
  - `$`: Active skills (`SKILL.md`).
  - `/`: Slash commands (`/mode`, `/side`) and reusable **Snippets** (`GET`/`POST /api/snippets`, right-click "Save as snippet", secret-checked before saving).
- **Side Questions (`/side`)**: Opens a modal sheet (`POST /api/sessions/{id}/side`) asking an out-of-band question about the session without polluting the transcript. Blocked if `KeyFinder` detects a secret.
- **Next-Prompt Suggestions (`NextPrompt`)**: Optional preference (`composer.suggestNext`) displaying a one-click follow-up chip derived from `prompt_suggestion`, failed checks, trailing questions, or next pending plan step (filtering multiline text, slash commands, and secrets).
- **Client-Side Secret Detection (`KeyFinder`)**: Scans draft text in real time for private keys, Stripe/GitHub/GitLab/AWS/Anthropic/OpenAI/Google/Slack/NPM/SendGrid keys, authenticated DB URLs, named `KEY=value` assignments, and high-entropy tokens after credential keywords. Offers one-click move into `.env` replacing the draft text with the variable name.
- **Per-Computer Drafts, Prompt History & Offline Outbox**:
  - `MessageDrafts` persists unsent text and images per session ID, per start-screen project folder, and for Quick Question (`quick:question`). Switching folders swaps drafts cleanly.
  - `PromptHistory` recalls prior user prompts with Up/Down arrows.
  - `Outbox` queues plain text/image messages when the connection drops mid-send and flushes automatically on reconnect.
- **Rich Attachments**:
  - **Images**: Paste, drag-and-drop, file picker, or mobile camera/photo library (capped at `ImageEncodingHelper.mostPictures`; disabled/warned for non-vision local models).
  - **Documents (`GivenFile`)**: Up to 20 files embedded via hidden draft markers (`~~~File-<uuid>`), uploaded via `/api/given` with progress, size, and secret-redaction indicator (`hidesValues`).
  - **Window Captures**: Up to 4 captured app windows per message (screenshot + up to 16 KB sanitized AX/UIA or OCR text).
  - **Preview Pins (`PreviewPin`)**: Up to 8 pinned DOM elements or device regions per message.
  - **Audio Clips (`AudioPayload`)**: Recorded audio messages when the selected worker advertises `accepts_audio: true`.

### 3.3 Transcript, Forks, Agreed Goal, Finished-Work Check & Quick Question

- **Rich Transcript (`Timeline`, `MessageText`)**:
  - Groups tool calls, `reasoningContent` thoughts (with elapsed timer), and brief transitional lines into collapsible `TranscriptActivity` blocks.
  - Coalesces consecutive read-only "look" calls and nests sub-agent tool trees by `parent_call_id` (with cycle breaking).
  - Renders Markdown, syntax-highlighted `CodeBlock`s (with icon-only copy button), LaTeX math (`MathParser` / `MathView`), inline generated media (`InlineMediaView`), and sandboxed interactive **MCP App Cards** (`ui://` resources fetched from `GET /api/tools/mcp-app`, mount-budget pooled, tool calls routed via `POST /api/tools/mcp-app/call` with approval mediation).
  - Displays structured `Asked` badges for automated turns (`fix_checks` with round count, `fix_clash`, `go_on`, `hand_over`, `clean` hand-over, inter-agent `help`).
- **Forks & Rewinds (`ConversationForks`)**:
  - Per-message and per-step context menu: **Fork after this message** (`POST /api/sessions/{id}/fork`), **Rewind before this message** (`POST /api/sessions/{id}/rewind`), or **Rewind conversation and files** (`files: true`).
  - Displays clickable `ForkLink` badges jumping between parent and child sessions at the branch point.
- **Agreed Goal Store (`AgreedWork`, `Ctrl+Alt+6` / `Opt+Cmd+6`)**:
  - Tracks pinned **Goal**, **Decisions**, **Boundaries**, **Chosen checks**, and **Failed tries** (`FailedTry` with per-entry clear). Enforces optimistic locking (`revision`, refreshing on `409`).
- **Finished-Work Check (`AskedCheck`, `asked/judge.py`)**:
  - Verifies completed work against verbatim user requirements (`Said`), unified diff line numbers (`Changed`), and passing check names (`Check`). Produces per-point verdicts (`done`, `partly`, `missing`, `unsure`, `set_aside`), file:line citations, unexpected extras (including unreferenced deletions), and a one-click **Finish what's missing** draft. Downgrades unproven `"done"` claims to `"unsure"`. Configurable in Settings (`check_finished_work`: `off`, `free`, `always`).
- **Quick Question Floating HUD (`QuickQuestion`)**:
  - Global hotkey opens a `620dip` floating ask bar from any app, launches a read-only `ask` session with `low` effort, streams the answer inline (`60..420dip` scroll), supports follow-ups, and offers **Open in window**.

### 3.4 Grouping, List Freeze, Pin/Later/Archive & Full-Text Search

- **Grouping & Ordering (`SessionGroups`, `ListOrder`)**:
  - Toggles between **By state** (`Needs you` -> `Pinned` -> `Ready` -> `Working` -> `Done`) and **By project** (ordered by `Needs you`, pinned projects, urgency, recency).
  - Folds `Done` after 5 rows and per-project groups after 3 rows (never folding open, pinned, or non-done sessions).
  - Collapses linked Split-Plan sessions under one **Plan Roof** row positioned at the plan's highest urgency.
- **List Freeze (`MacListFreeze`)**: Freezes row reordering during hover or inline edit in the sidebar and tray panel, reserving a fixed `26dip` (`24dip` in tray) bar showing `"N updates pending"` and a **Reorder** button.
- **Pin, Later (Snooze), Archive & Undo**:
  - Pin (`pin`), Archive (`archive`), Rename (`rename`), Delete (`delete` with `SureSheet`), and Later (`later`) with concrete presets: `1 hour`, `Later today` (`18:00`, shown before `17:00`) or `Tomorrow` (`09:00`, shown at/after `17:00`), `Next Monday` (`09:00`), and `Until it needs you` (`"needs_you"`).
  - Archived list paginates at 50 per page with live count; opening an archived session caches it so list refreshes keep it visible. `ListUndo` offers a toast strip reverting recent Pin/Later/Archive changes.
- **Full-Text Search (`SessionSearch`, `Ctrl+K`)**:
  - Combines instant local filtering with `120 ms` debounced FTS5 backend search (`GET /api/sessions/search`, limit 40, max query 500 scalars, optional project and archived filters).
  - Matches across `title`, `branch`, `file`, `pr`, `project`, and `message`, with UTF-16 grapheme-safe range highlighting and direct scroll to `message_id`.

---

## 4. Slingshot & Computer Use

### 4.1 Slingshot Floating Side-Chat UX (`Slingshot`, `SlingshotPanel`)

- **Activation & Chrome**: Triggered via global shortcut, tray panel, or sidebar icon. Borderless, non-activating `340dip` wide (up to `560dip` tall) floating panel with `26dip` continuous radius, `HG.raised` surface, top drag grip, and per-monitor saved position. Joins all virtual desktops and never steals focus from the user's foreground app unless the user clicks into the input box.
- **Header & Controls**: Animated Black Hole state indicator (`opening`/`listening`, `thinking`, `running`/`working`, `waiting`), status label, worker/effort/context/fast chooser (before first turn) or **Open in window** (once active), bottom composer with microphone toggle and always-visible red **Stop** pill.
- **Continuous Live Session**: Remains open across unlimited turns until stopped; mouse movement, typing, errors, task completion, or silence never auto-close Slingshot. Automatically suspends mic, TTS, and live control on screen lock, sleep, or helper disconnect, resuming cleanly on unlock/reconnect.

### 4.2 Instant Reflexes, Speculative Focus & Fast Startup

- **Local commands** run through [computer/reflex.py](../server/hypergravity_server/computer/reflex.py). The parser handles app focus, single navigation commands, corrections and up to two linked viewport movements. It checks the entire request before acting. It verifies the foreground app, process and window before continuing. See the [build 12 guard conditions](windows-build-12.md#slingshot).
- **Speculative Focus**: For compound tasks ("Open Chrome and check..."), extracts the leading app or browser intent and focuses it in parallel while the opening screen observation runs.
- **Early Warmup & Single-Roundtrip Start**:
  - Opening Slingshot sends `POST /api/models/ready` with `live: true` so local models pre-load instructions and tools on the first word spoken or typed.
  - `POST /api/slingshot` creates a projectless session, grants live control, and submits the first turn in one request (cancellable mid-flight via `DELETE /api/slingshot/{ticket}`).
  - Logs latency milestones (`LiveTimes`: speech end, submitted, session created, ready, look, prompt, first word, first/last tool) into `timing.jsonl`.

### 4.3 Hands-Free Voice Loop & Live Status

- **End-of-Speech Detection (`SlingshotEar`, `SlingshotPause`)**: Starts on-device speech recognition immediately when `listensSlingshot` is enabled (hardware mic toggleable in-panel). Combines RMS threshold (`0.018`), word-change stillness, and finalized segments: sends after `~0.7 s` silence for complete utterances or `~1.5 s` if ending on localized unfinished connectors/punctuation; ignores filler noise ("um", "uh", coughs, bracketed tags).
- **Localized Voice Stop**: Saying `"stop"`, `"wait"`, or `"cancel"` alone (localized across all 11 languages) halts the active run immediately without calling a model while keeping Slingshot open.
- **Streaming TTS & Echo Suppression (`SlingshotReader`)**: Speaks completed sentences as they stream (up to 12 queued sentences) when `readsSlingshot` is enabled. Pairs OS voice processing with a fuzzy 3-of-4-word LCS echo filter (`repeats`) so the mic ignores Hypergravity's own speech; real user speech immediately barges in and silences TTS.
- **Live Status Bar**: Single-line pulsing accent dot showing active Computer action (`socket.computer.state.now`), active tool description, model load progress, draft tool name, or latest cleaned streaming reasoning line (clears once visible answer prose streams).

### 4.4 Agent Pointer Overlay, Stakes, Approval Cards & General Computer Use

- **Separate Agent Pointer (`Pointer`)**: Click-through transparent topmost overlay excluded from screenshots (`WDA_EXCLUDEFROMCAPTURE` on Windows). Accent-colored (`#9297FF`) glowing cursor glides along a smooth `120..280 ms` distance-scaled curve, ripples on click, and breathes gently while thinking (teleports without motion under Reduced Motion). Never warps the hardware cursor and pauses automatically if the user interacts with the same window.
- **Stakes & Approval Cards (`ComputerQuestion`, `ComputerCard`)**:
  - 8 card kinds: `app`, `site`, `files`, `clipboard`, `typing`, `script`, `step`, `other`, displaying app/window metadata, form fields, full text/script, target URL/file, and screenshot with normalized click-target `frame` rect.
  - In Slingshot live mode, routine app/site/folder/clipboard/typing steps run without prompting; high-stakes actions (`send`, `buy`, `delete`, `publish`, `give access`) always display an approval card and are read aloud.
  - Spoken `"yes"`/`"no"` answers only low-stakes `.app` permission cards; high-stakes cards require an explicit click or Return after `ApprovalGuard.delay` so ambient voices cannot approve them.
- **General Computer Use (`ComputerWork`)**: Master switch (`is_on`), global ask policy (`ComputerAsks`: `each`, `serious`, `never`), per-session switch, **Work List** side tab (done / active / open items), revocable **Allowed** grants (`run`, `session`, `project` scopes), and `ComputerStep` audit log (sequence number, timestamp, app, action, stakes, answer, before/after/asked screenshots).

### 4.5 Security, Hard Denylists, Redaction & `HandsKit` Protocol

- **Process Isolation (`Own.swift`)**: Refuses to run sandboxed; verifies parent (`hypergravity-helper`) and grandparent (`Hypergravity.app`) code signing against the same publisher identity; re-execs once with `responsibility_spawnattrs_setdisclaim` (`--again`) on macOS so Accessibility and Screen Recording grants belong solely to `Hypergravity Hands.app`. Auto-exits after `600 s` idle (`_REST_AFTER`).
- **Hard Denylists & Multi-Layer Secret Redaction (`Rules.swift`)**:
  - Hard-blocks password managers (1Password, Bitwarden, Keychain Access, Passwords, KeePassXC, Dashlane, LastPass, Enpass, NordPass, Proton Pass), crypto/banking keywords, terminals/IDEs/launchers/other agents (Terminal, iTerm2, Warp, Ghostty, Kitty, Alacritty, WezTerm, Windows Terminal, PowerShell, cmd, VS Code, Cursor, Zed, Windsurf, Xcode, Visual Studio, JetBrains, Raycast, Alfred, Claude, Codex, Antigravity, Hypergravity), sensitive system security/credential panes, and executable/hidden system directories.
  - Scrubs password fields (`AXSecureTextField` / `IsPassword`), fields adjacent to secret labels in 20+ languages, API tokens, PEM keys, JWTs, and Luhn-valid payment cards (`role: "password", is_secret: true`), blacks out their bounding rects (`+4` dip padding) in JPEG captures, and checks the window's 12-hex-char SHA-256 `mark` before and after screenshot capture so mid-frame repaints are discarded.
- **15 Model Tools (`computer/tools.py`)**: `app_do` (batched up to 25 steps + `then` post-condition verifier + `learned.py` workflow replay), `app_open`, `app_look`, `list_apps`, `app_press`, `app_write`, `app_choose`, `app_scroll`, `app_keys`, `app_drag`, `app_wait`, `app_script` (sandboxed automation; shell/keystroke/System Events banned), `app_picture`, `hand_over`, `work_list`.
- **NDJSON Request Verbs & Events (`Question.swift`)**:
  - Requests: `mac_check`, `permissions`, `apps`, `allow`, `forbid`, `watch`, `open`, `look`, `picture` (`most`: `64..2560`), `press`, `write`, `choose`, `scroll`, `drag`, `keys`, `wait_for`, `stop`, `go_on`, `cancel`.
  - Unsolicited events: `stopped` (`by: "escape"|"key"|"menu"|"badge"|"helper"`, `sessions`), `person` (human clicked/typed in target window or moved cursor `>= 24dip` in `0.6 s` during `front` mode), `came_to_front`, `locked`, `unlocked`.
  - Semantic tree (`Reader.swift`, `Numbers.swift`): Walks up to 400 visible elements in reading order within `1.5 s`, assigns stable monotonic IDs (`e1`, `e2`, ...) across re-renders, detects blank `<canvas>` via 96 px variance, computes 12-char `mark` ignoring `restless` clocks/counters (`>= 3` unprompted changes), and emits `+` / `-` / `~` structural diffs. Prefers background accessibility actions before PID-targeted synthetic events tagged with `0x48797065` (`"Hype"`), aborting (`cut: "person"|"locked"|"stopped"|"secret"`) on secure input or human interference.

### 4.6 Owner Remote Screen Streaming (`--screen`) & Windows `hypergravity-hands.exe` Parity

- **Owner Screen Protocol (`screen.py`, `screen_stream.py`, `ScreenOwner.swift`)**:
  - Accessible only to a paired `phone` with `all` rights after a physical two-step `sure` grant on the host (`PATCH /api/screen/{device}` issues a `screen_epoch`-bound P-256 `Grant`; gated by Touch ID on macOS and Windows Hello on Windows).
  - Over `WS /ws/screen`, server sends a 32-byte `challenge`; phone signs `"screen/1|<challenge>|<mode>|<codec>"` with ECDSA-SHA256. Hard limits: 1 active viewer (`4409` otherwise), audited in `screen.jsonl`, `3600 s` (`HOUR`) max duration, `60 s` (`AWAY`) keepalive, screen-saver-level `"Your phone controls/sees this PC"` Stop banner, and 1-hour display-wake assertion.
  - **Pull-Based Adaptive Video (`Pace`)**: Level `0` (`1920px @ 30fps / 4 Mbps`), Level `1` (`1280px @ 18fps / 1.5 Mbps`), Level `2` (`800px @ 9fps / 480 kbps`). Adjusts on per-frame `{"ack": N}` RTT (`> 120 ms` steps down, 24 consecutive `< 65 ms` steps up); at most 1 unacknowledged frame in flight. Emits `{"idle": true}` after `2 s` without dirty rects.
  - **Binary WS Frame Layout**: `[1B codec: 1=H.264, 2=HEVC] || [4B BE paramSetLen || paramSet]... (keyframes) || [4B BE naluLen || NALU]...` (low-latency, zero B-frames).
  - **Normalized `0..1` Input**: `tap`, `right`, `double` (with modifiers), `dragStart`/`dragMove`/`dragEnd` (`4 s` auto-release watchdog), `drag`, `scroll`, `key`, `text`. Refuses (`{"refused": "secure"}`) over secure input, password fields, or UAC/security dialogs.
- **Windows `hypergravity-hands.exe` Implementation Blueprint**:
  - **Lineage & UIPI**: Verify parent/grandparent image paths (`NtQueryInformationProcess` / `QueryFullProcessImageNameW`) and Authenticode signer (`WinVerifyTrust`); run inside a kill-on-close Job Object with `uiAccess=false` (never automates UAC/Winlogon Secure Desktop). When foreground app is elevated (Administrator), UIPI blocks standard-integrity UIA/SendInput; surface a clear inline notice in `ComputerCard` and `ComputerSettingsPage`.
  - **App Discovery & UIA**: Enumerate non-cloaked top-level `HWND`s (`EnumWindows`, `DWMWA_CLOAKED`) + `PKEY_AppUserModel_ID`. Walk trees in an MTA thread (`CUIAutomation8` + `IUIAutomationCacheRequest`, `1.5 s` budget); trigger Chromium/Electron accessibility via `WM_GETOBJECT` (`OBJID_CLIENT`). Execute background `Invoke`, `Toggle`, `SelectionItem`, `ExpandCollapse`, `Value`, `Scroll`, and `ItemContainer` patterns before `PostMessageW` or `SendInput` (`dwExtraInfo = 0x48797065`).
  - **Capture & Overlays**: Capture windows with `Windows.Graphics.Capture` (`CreateFromWindowId`) or `PrintWindow(..., PW_RENDERFULLCONTENT)`, paint `+4dip` black rects over `secrets`, verify `mark` pre/post, encode JPEG via WIC. Render `Badge` and `Pointer` with `WS_EX_LAYERED | WS_EX_TRANSPARENT | WS_EX_TOPMOST | WS_EX_NOACTIVATE | WS_EX_TOOLWINDOW` + `SetWindowDisplayAffinity(WDA_EXCLUDEFROMCAPTURE)`.
  - **Human Interference, Lock & Power**: Monitor `WH_MOUSE_LL` / `WH_KEYBOARD_LL` ignoring `dwExtraInfo == 0x48797065`; track lock/unlock via `WTSRegisterSessionNotification` (`WTS_SESSION_LOCK`/`UNLOCK`), power via `GetSystemPowerStatus`, lid via `GUID_LIDSWITCH_STATE_CHANGE`.
  - **Mode B (`--screen`)**: Capture monitor via DXGI Desktop Duplication (`IDXGIOutputDuplication::AcquireNextFrame` with dirty rects), encode low-latency zero-B-frame H.264/HEVC via Media Foundation hardware MFT (`CODECAPI_AVLowLatencyMode = TRUE`, `CODECAPI_AVEncMPVDefaultBPictureCount = 0`), hold `SetThreadExecutionState(ES_CONTINUOUS | ES_DISPLAY_REQUIRED | ES_SYSTEM_REQUIRED)`, inject via `SendInput` (`MOUSEEVENTF_ABSOLUTE | MOUSEEVENTF_VIRTUALDESK`), and refuse on UAC desktop (`OpenInputDesktop`) or UIA `IsPassword == TRUE`.

---

## 5. Git, Deckel Engine & Code Review

### 5.1 `hypergravity-engine` (`DeckelCore`) NDJSON Stdio Protocol & Non-Locking Git Facts

- **Protocol (`engine.py`, `EngineKit`)**: Invoked as `hypergravity-engine <store_dir>`. Concurrent requests send `{"id": N, "do": "<verb>", ...}` and receive `{"id": N, "ok": {...}}` or `{"id": N, "error": "...", "why": "..."}`, with mid-flight `{"id": N, "event": "waiting"|"started"|"output", "text": "..."}`, unsolicited `{"event": "changed", "path": "..."}`, and `{"id": N, "do": "cancel"}`. Read-only verbs auto-retry once after an engine restart; mutating verbs (`run_check`, `save`, `go_back`, `stop`) never auto-retry.
- **Non-Locking Private-Index Git Facts (`GitWorkspaceService.swift`, `Projects.swift`, `Folders.swift`)**:
  - `facts`: Computes repo root, main worktree project path, branch, target branch/tip, `HEAD` tip, and content `tree` OID using a private `GIT_INDEX_FILE` and throwaway `GIT_OBJECT_DIRECTORY` linked via `objects/info/alternates`. Never creates `.git/index.lock` in the user's repository.
  - Bounds untracked directory scans (`FileHeaps`: skips directories with `> 500` untracked files or files `> 100 MB`, reporting `left_out`), lists up to 2,000 changed files with line counts, ahead/behind/unpushed counts, and cached check results tied to the exact `tree` OID.
  - `touched`: Lists files modified, committed, or deleted within `[since, until]` relative to `from` commit so shared-folder sessions claim only their own edits.

### 5.2 Diff Viewer, Hunk Controls, Mark File Fine & Line Comments

- **Split & Unified Diff (`SplitDiff`, `PartWork`)**: Side-by-side Split Diff on desktop when side panel width is `>= 760dip`, unified diff when narrower or on mobile; rendered in 120-row chunks. Includes race-safe **Ignore Whitespace** toggle (`IgnoreSpaceState`), **In-Changes Find** (`ChangesFilter` searching paths, diff lines, test-guard findings, read-first places/touches/folded notes, review notes, and line comments), and **Copy All Changes** (`Ctrl+Shift+C` / `Cmd+Shift+C`).
- **Hunk-Level Include, Exclude & Undo (`FilePart`, `Parts.swift`)**:
  - Engine parses canonical `-U3 --inter-hunk-context=0 -M` diffs into length-prefixed SHA-256 `part_id` hunks stable across line shifts and whitespace toggles.
  - **Include / Exclude from commit** (`PATCH /api/sessions/{id}/parts/include`) omits specific hunks from the next commit.
  - **Take back / Undo hunk** (`POST /api/sessions/{id}/parts/undo`) atomically reverses a single hunk across staged and working trees after `O_NOFOLLOW` `content_hash` verification (returning `409` if changed meanwhile) and offers a reversible `undo_ref` (`goBack`).
- **Mark File Fine (`PUT /api/sessions/{id}/fine`)**: Per-file checkmark bound to `content_hash` (keyboard `F` in Changes) demoting reviewed files into the `.fine` bucket.
- **Line Comments (`LineComment`, `DiffCommentDraftStore`)**: Click any old, new, or context line (or hunk header) to comment. Drafts persist across layout/whitespace toggles; supports edit, delete, and undo-delete. Unsent comments (`sentInMessageID == nil`) show a pending badge and drain automatically into the user's next message or steer.

### 5.3 Review Intelligence (Buckets, Test Guard, Read-First, Second-Agent Review & Why-Line)

- **Deterministic Review Buckets (`ReviewOrder`)**: Orders changed files into 5 groups: `Blocked` (clear Test Guard findings) -> `Flagged` (Read-First places/touches) -> `Other` -> `Fine` (marked fine) -> `Folded` (boilerplate/generated). Inline lists fold at 20 with "Show all".
- **Test Guard (`tests_guard/`, `GuardFinding`)**: AST/lexer analyzer comparing base vs head test files to detect deleted test cases, weakened assertions, skipped decorators, or reversed expectations (`reversed` vs `changed`). Clear findings (`clear: true`) block landing (`why: "tests_bent"`) and auto-fix loops until fixed or confirmed via `sure`.
- **Read-First Touch Analyzer (`ReadFirst`)**: Deterministically flags high-risk hunks, folded noise, and 11 sensitive touch categories (`auth`, `money`, `key`, `database`, `command`, `network`, `packages`, `build`, `agent`, `deleted`, `interface`) with caller references.
- **Second-Agent Read-Only Review (`ChangeReview`)**: One-click **Review** (`POST /api/sessions/{id}/review`) sends the diff and Agreed goal to a second read-only reviewer. Defaults to a local model for local sessions (never silently sending local work to the cloud) or a distinct ready agent for cloud sessions. Streams `idle`/`running`/`done`/`failed`/`cancelled`, summary, and `file:line` notes; flags stale when git tree hash changes; cancellable via `DELETE`.
- **Why-Line Provenance (`WhyLine`, `LineOrigin`, `Ctrl+Alt+Y` / `Opt+Cmd+Y`)**: Popover/sheet on any line in Changes or Files showing origin (`step`, `hand`, or `git`), confidence (`exact`, `inferred`, `around`), commit SHA, author, PR number, worker, check snapshot, and **Open message** deep link. Respects fail-closed `is_held_back` privacy redaction.

### 5.4 Checks & Gates CoW Runner (`GateRunnerService`, `CheckFinder`, `CheckRoom`, `ChecksWork`)

- **Auto-Discovery (`CheckFinder.swift`)**: Finds up to 24 checks (depth <= 3) across Node (`npm`/`pnpm`/`yarn`/`bun`), Python (`pytest`/`unittest`/`django`/`mypy`/`ruff`), Swift (`swift test`/`xcodebuild`), Rust (`cargo`), Go, JVM (`gradle`/`mvn`), Elixir (`mix`), Ruby (`rspec`/`rails`), PHP (`phpunit`), Deno, Dart/Flutter, .NET (`.sln`/`.slnx` `dotnet test`), and `Makefile`, plus custom user shell commands (sanitizing smart quotes/dashes).
- **Copy-on-Write Isolation & Concurrency (`FolderCopy.swift`, `CheckRoom.swift`)**:
  - Clones the workspace in milliseconds via APFS `clonefile(2)` on macOS (or ReFS `FSCTL_DUPLICATE_EXTENTS_TO_FILE` / directory junctions on Windows, falling back to in-folder execution with pre/post `tree` OID staleness checks) with a lightweight `.git` alternates pointer and relocated `.venv` / `.build/workspace-state.json`.
  - `CheckRoom` coordinates cross-process lock slots (`<temp>/net.oovra.check-room/{first,second}`, `flock` on POSIX / `LockFileEx` on Windows): max 2 concurrent checks, throttled to 1 when free RAM `< 6 GB` or CPU load `> core_count`.
- **Controls**: Run all, Run single check, Stop, toggle **Run by themselves** (`checks_by_itself`), and **Auto-fix rounds** (0 to 3). Reports pass/fail counts, duration, execution place, first failure excerpt, Test Guard blocks, and attached Proof artifacts (`ProofSummary`).

### 5.5 Branches, Landing Pipeline, Landed Verifier, Conflict Radar & Undo Merge

- **Git Operations (`GitWork`)**: Commit (with AI-drafted message via `POST /api/sessions/{id}/git/draft`), Create Branch (AI-drafted name), Push, Open PR (AI-drafted title/body), and Incoming Updates check (`GET`/`POST /api/sessions/{id}/git/incoming`, "Take in").
- **Guided Landing Pipeline (`MainWork`, `WorkLander`)**: Per-project serialized FIFO merge queue running `commit` (stripping excluded hunks and optional agent co-author trailers) -> `compare` -> `take_in` -> `check` (chosen checks + `tests_guard`) -> `prepare_merges` / `merge` / `apply_local` -> `prove`. Steps `("merge", "apply_local", "prove")` run to completion (`GOES_TO_ITS_END`).
- **Landed Line-Provenance Verifier (`LandedWorkService.swift`, `LandedVerifier`)**:
  - Tracks added/changed lines from branches, worktrees, stashes, checkpoints, and reflogs into `target` across renames, formatting edits, squash merges, and cherry-picks.
  - Multi-pass ignorant-merge reconciliation: Pass 1 clears false alarms on novel verbatim lines and traces post-merge edits/reverts; Pass 2 resolves rename-blind conflicts; Pass 2b catches deleted imports resurrected by an ignorant merge parent; Pass 3 catches dropped file modes and omitted hunks.
  - Verdicts: `nothing`, `open`, `arrived`/`in_main` (with line count, timestamp, check count, later-changed count), `lost` (missing line count, lost lines list, `lost_in` commit SHA), `unclear`, `looking`.
- **Conflict Radar & Clash Tab (`computeConflictRadar`, `ClashWork`)**: Snapshots dirty worktrees in `RadarScratch` and runs in-memory `git merge-tree --write-tree --name-only -z --allow-unrelated-histories` pairwise across active worktrees and against `main`, classifying `"lines"` (true conflict) vs `"same_file"` (clean auto-merge) with both-sides hunk previews. The **Clash** tab opens automatically on conflicts with one-click **Fix clash**.
- **Undo Merge (`POST /api/sessions/{id}/undo-merge`)**: Reverts a landed merge bound to `landing_id` and `expected_tips`, with `only_safe` option skipping branches that moved afterward.

### 5.6 Pull Requests, Git Hosts, Issue Trackers, Worktrees, Multi-Repo, Checkpoints, Process Deck & `deckel`

- **Pull Request Tab (`PullRequestWork`, `Ctrl+Alt+B` / `Ctrl+Cmd+B`)**: Displays PR number, state, draft badge, base branch, normalized CI checks with HTTPS links, reviewers, and review threads (resolved vs unresolved, outdated lines). All mutations bind to `head_sha` (refusing stale merges): Merge, Squash, Ready for review, Close, Reopen, Auto-merge, Update base, Thread replies (preserving unsent drafts on `409`), and **Watch PR** (`watch_auto_fix`, stopping via `watch_stopped` when retries stop changing output).
- **Git Hosts & Issue Trackers (`TrackerWork`)**:
  - Git hosts: **GitHub** (`gh`), **GitLab** (`glab`), **Forgejo** (`tea`), **Bitbucket**.
  - Pure issue trackers: **Linear**, **Jira**, **Azure DevOps**.
  - Supports separate Git host vs issue tracker per project, CLI/OAuth/write-only API token auth, PR list filters (`Mine`, `To review`, `Open`, **Open in session**), issue create/update/link-PR (`tainted: true` on external issue text), and **Publish Project** (`POST /api/project/publish`).
- **Isolated Worktree Copies ("Own Copy")**: Start sessions in isolated Git worktrees (`own_copy: true`) so parallel agents never clobber the main checkout. **Copy Setup Strip** (`SetupStatus`) runs setup commands (requiring `trust_hashes` approval for untrusted commands), links to setup terminal output, and retries on failure. Landed copies show an auto-trash countdown (`auto_trash_hours`) and manual **Clean up**.
- **Multi-Repo Workspaces (`MultiRepo`, `WorkMultiLander`)**: Discovers child repos (`git`, `submodule`, `plain`) with per-repo `included`, `read_only`, and target branch settings. Coordinates two-phase Commit (`repo_commits` with partial-success reporting), Push All (`expected_tip`), Multi-Repo PRs, Coordinated Land (`multi_landings`), and Undo Merge across `>= 2` repos.
- **Checkpoints & Quarantine Restore (`CheckpointService`, `ProjectCheckpoint`)**: Stores private-index Git snapshots under `refs/oovra/cp/<projectHash>/<uuid>` (and `refs/deckel/checkpoints/<uuid>`) with a second-parent sidecar commit holding `state.json` (POSIX modes, staging state, raw index/unfiltered blobs) plus `Vault/` CoW backups of selected ignored paths (excluding secrets via `looksSecret`). Restore previews created/changed/removed/non-restorable files and branch moves, verifies `expectedTree`, takes a mandatory `preRestore` safety checkpoint, journals progress in SQLite `restore_journal`, and moves displaced untracked files to `Quarantine/`.
- **Process Deck (`ProcessDeckService`, `ProjectProgram`)**: Attributes listening TCP ports, dev servers, test runners, and orphan agents to project worktrees (`running`). Termination (`stop`) verifies `ProcessKey` (PID + UID/SID + start timestamp + executable path against a system-process protection list) before terminating descendants and confirming port release.
- **Standalone `deckel` CLI & `DeckelMCPServer`**:
  - `deckel` subcommands: `status`, `worktrees`, `conflicts`, `landed`, `checkpoint create|list|restore|delete|prune`, `gates`, `agents`, `ports`, `kill`, `schema`, `install-cli`, `mcp`. Exit codes: `0` ok, `1` error, `2` conflicts/unlanded/failed gate, `3` uncertain.
  - `DeckelMCPServer`: Zero-dependency stdio JSON-RPC 2.0 server (`2024-11-05` & `2025-03-26`) exposing `deckel_status`, `deckel_conflicts`, `deckel_landed`, `deckel_checkpoint_create`, `deckel_checkpoint_list`, `deckel_checkpoint_restore`, `deckel_run_gates`, `deckel_kill_deck`, `deckel_stop_process`.
- **Session `Work` State Machine & Runtime Guards (`work.py`, `guards.py`)**:
  - 4 top-level `WorkState`s: `needs_you` (ordered: `approval`, `question`, `secret`, `limit`, `guard`, `lost`, `tests_bent`, `not_landed`, `clash`, `checks_failed`, `failed`, `stopped`, `rule_step`), `ready` (`checked`, `no_checks`, `unchecked`, `committed`, `request_open`, `in_main`), `working` (`writing`, `checking`, `landing`, `waiting_limit`), `done` (`in_main`, `pushed`, `answered`, `new`, `cleaned_up`).
  - Deterministic runtime guards: `file_emptied` (blocks shrinking a file `>= 200` lines or `>= 8,192` bytes to `<= 5%` bytes, or `<= 5%` lines and `<= 10%` bytes), `same_error` / `no_progress` (hashes normalized args + volatile-stripped outputs across cycles `1..3`, nudging every `same_error_limit` default 4 repeats and halting after 3 unheeded nudges; steps `>= 20 s` excluded), and `disk_low` (5 s polling, pauses below `min_free_disk_gb`, default `2.0 GiB`).

---

## 6. Files, Editor, `.env` Vault, Live Preview, Terminal & Capture

### 6.1 File Browser, Collaborative 3-Way-Merge Editor & Previews (`FileWork`, `DocumentWork`)

- **Navigation**: Folder tree (remembering expanded state per place), **Go to File** (`Ctrl+P`), **Find Words** (`Ctrl+Shift+F`), **Go to Line** (`Ctrl+L`), **Show in File Manager** (`Ctrl+Alt+E` / `Opt+Cmd+R`), and standalone `FileWindow`s.
- **Collaborative Code Editor**:
  - Syntax highlighting, Git gutter marks, and cursor/scroll reading-place memory.
  - Auto-saves after `1.5 s` typing pause (projectless files require explicit `Ctrl+S`) and flushes on leave/quit.
  - Subscribes to live disk events over `WS /ws/files` (`kqueue` on macOS, `ReadDirectoryChangesW` on Windows) and runs three-way line merges around the user's cursor when an agent edits the same file.
  - **Conflict & Recovery Prompts (`FileWork.Question`)**: Per-hunk clash picker (`Mine`, `Theirs`, `Both`), branch-changed-while-unsaved prompt, replaced-by-binary/deleted-on-disk prompt, and **Dropped Lines Recovery** (`GET /api/files/dropped`, offering **Put back** or **Let go** when an agent deletes lines the user typed).
  - **Crash-Safe Local Drafts (`FileDrafts`)**: Atomically persists unsaved non-secret text edits with hashed filenames in a `0700` dir; never writes `.env` or secret files to drafts.
- **Rich File Previews**:
  - **Tables (`TablePreviewView`)**: Paginated CSV/TSV/spreadsheet viewer (`GET /api/files/table`) with headers, row/column counts, truncated-cell notice, multi-sheet switcher, and **Edit as text**.
  - **Documents & Media (`DocumentPreviewView`, `MediaPreviewView`)**: Native PDF (with page count), document, image, audio, and video (with duration) previews.
  - **Safe Archive Viewer (`ArchivePreviewView`)**: Paginated zip/tar listing (`GET /api/files/archive`) with fail-closed `is_safe` flag (defaults `false` when missing) blocking path traversal and symlinks; safe entries open read-only with secret masking (`GET /api/files/archive/entry`).

### 6.2 Secret-Safe `.env` Editor & Zero-Disclosure Vault (`EnvWork`, `files/hiding.py`, `files/keeping.py`)

- **UI & Clipboard Safety (`Ctrl+Alt+5` / `Opt+Cmd+5`)**:
  - Lists `.env*` files with values masked by default; never caches hidden values to disk; fetches plaintext only on explicit reveal (biometric-gated on mobile) and re-hides + clears undo memory on panel close or app background.
  - **Copy Secret**: Uses concealed clipboard flags (`org.nspasteboard.ConcealedType` on macOS; `ExcludeClipboardContentFromMonitorProcessing` and `CanIncludeInClipboardHistory = 0` on Windows).
  - Supports add/edit/remove key, single-step in-memory Undo, multi-line `.env` paste (auto-saving new keys, confirming overwrites and risky loader vars), codebase scan for **Missing environment variables** (`files/reads.py`), worktree sync ("Take from project/session" server-side + **Use everywhere**), structured `SecretRequest` answers directly into `.env`, and post-run audit (`kept` / `news`) with **Put back**.
- **Zero-Disclosure Model Substitution & Streaming Scrubber**:
  - Models reading or diffing `.env` / `.env.*` / `.envrc` see structural placeholders (`STRIPE_KEY="(hidden: STRIPE_KEY)"`, or `(hidden: everything in here)` for PEM/P12/key files).
  - Edits restore real bytes behind matching `(hidden: NAME)` tokens via `put_back` without exposing secrets, while blocking risky loader variables (`LD_*`, `DYLD_*`, `NODE_OPTIONS`, `PYTHON*`, `GIT_*`, `PATH` in `env.is_risky`).
  - `Stream` and `Nets` (`files/hiding.py`, `files/net.py`) perform streaming prefix-hold redaction across all WebSocket events, tool outputs, terminal excerpts, and branch titles (catching half-printed, URL-encoded, and double-JSON-escaped secrets).
  - Automatically adds `.env` files to `.git/info/exclude` and rolls pre-change secret files into 30-day AES-256-GCM encrypted `kept/` storage.

### 6.3 Isolated Live Preview Webview, Element Picker & Proof Recorder (`PreviewController`, `Ctrl+Alt+7`)

- **Isolation & Network Allowlist**:
  - One deterministic, isolated browser data store per project path (dedicated WebView2 user-data directory per project on Windows).
  - Strictly allows only `http://`/`ws://` on the session's verified loopback `project_ports` plus explicitly allowed `https://`/`wss://` origins. Blocks the helper port, LM Studio port (`1234`), permission-bridge ports, non-HTTPS external URLs, wildcard hosts, and credentialed URLs.
  - **Origin-Only Cookie Sync**: Reads cookie domains strictly to notify the helper which origins are signed in (`POST /api/preview/sign-in`); never logs, stores, or transmits cookie names or values. Offers per-origin "Clear site data".
- **Viewports, DevTools & Smart Auto-Reload**:
  - Presets: `Window`, `Tablet` (`768x1024`), `Phone` (`390x844`), `Fit`, `Desktop`; zoom `75%`, `100%`, `125%`, `150%`.
  - Console and Network inspector retains up to 1,000 entries (displaying last 200 with "Show older"), scrubbing invisible Unicode and sensitive HTTP headers.
  - Debounces reload after agent edits (`500 ms`) and manual saves (`10 s`), skipping reload when HMR (`noteHMRUpdate`) already updated the page.
- **DOM Element Picker (`PreviewPin`) & Proof Capture**:
  - Pointer mode highlights hovered DOM elements in accent color; clicking captures role, selector, visible text, bounding rect, source `file:line`, and cropped screenshot (omitted when sign-in cookies are active) as a composer chip (up to 8 pins/message).
  - Captures Before/After Proof screenshots (`POST /api/sessions/{id}/proof` authenticated via `X-HG-Mac-App` header) and records MP4 viewport clips capped at **60 seconds / 20 MB at 8 fps** (`PreviewViewportRecorder`). Handles agent browser RPCs (`POST /api/sessions/{id}/browser/result`) scoped to the active preview.

### 6.4 Embedded Terminal Drawer, Simulator Capture & Fail-Closed Window Capture

- **Multi-Tab Terminal Drawer (`TerminalWork`, ``Ctrl+` ``)**:
  - Up to **12 active PTYs** per session (Ghostty / `VTGrid` on macOS; ConPTY via `CreatePseudoConsole` on Windows), folding closed history tabs past 8.
  - Shows live listening port badges (`1 dev (3000)`), confirms before closing live tabs, persists scrubbed scrollback logs (`GET /api/terminals/{id}/log`), and exposes **Ask About This** (captures selection or last 40 lines via `POST /api/terminals/{id}/excerpt`, server-scrubbed and capped at `16,384` chars, inserted into composer without auto-sending).
  - Mobile uses a two-row touch key bar (`Esc`, `Tab`, sticky `Ctrl`/`Alt`, `^C`, `^D`, `^Z`, `|`, `~`, `/`, `-`, arrows). Phone terminal access is disabled by default and requires both `rights == "all"` and per-phone `allow_terminal`.
- **Simulator Capture (`SimulatorCapture`)**: Discovers simulators (`GET /api/simulators`, cap 200) with per-session leases, streams display sub-rect at `20 fps` (up to `1600px`), and maps taps to normalized `PreviewPin` coordinates (macOS-only; omit on Windows or bind to Android Emulator using the same contract).
- **Fail-Closed Window Capture (`WindowCapture`)**:
  - Armed from composer ("Capture window"); waits for `Cmd+Shift+Click` (`Ctrl+Shift+Click` on Windows) or `Esc` cancel.
  - Hard-blocks Hypergravity itself, password managers (1Password, Bitwarden, Dashlane, LastPass, KeePassXC, Proton Pass, NordPass, Keeper, Authy, Keychain/Passwords), and security/credential Settings panes. Fails closed if the accessibility/UIA tree cannot be verified or contains any password field. Attaches PNG + sanitized UIA/AX text (falling back to local OCR `hypergravity-docs`, 1 MB output cap).

---

## 7. Projects, Races, Split Groups, Workers, Decisions & Week View

### 7.1 Project Page, Visual Branch Graph, Running Programs & Merge All (`ProjectView`, `Ctrl+Alt+P`)

- **Visual Main-Branch Graph (`ProjectGraph`)**: Vertical spine for target branch (`main`) with branching arms for `branch`, `folder`, `stash`, `saved`, `dropped`, and `direct` pieces. Visual states: recent/older landed spine dots, broken ring for `unclear`, red halo dot for `lost`, dashed peer-clash arm, solid red main-clash arm. Filter bar appears above 12 pieces; folds `lost` at 20, `open` above 15 (showing 10), `landed` at 5, and `To clean up` at 5.
- **Running Programs Monitor (`ProjectProgram`)**: Lists PID, uptime, CPU, memory, clickable `http://127.0.0.1:<port>` links, agent/leftover/runaway tags, and **Stop** (`POST /api/running/stop`).
- **Merge All Queue (`MergeQueue`, `POST /api/project/merge-all`)**: Batch-merges eligible checked sessions in topological branch order with confirmation preview (up to 8 titles + count), `auto_resolve` toggle (detaching clashing sessions into background resolution up to `IDLE_ROUNDS = 2` non-improving rounds while siblings continue), live step indicators, `409` breakdown, **Cancel merge queue**, and immediate halt if any landed line is reported missing.
- **Project Settings & Cache Clearing**: Pin/archive project (with undo), landing mode (`merge` vs `pull_request`), checks & auto-run, fetch before merge, `auto_trash_hours`, strip agent co-author trailers, copy folders, checkpoint ignore patterns, saved views, revoke always-allowed commands/hooks, shallow root HTML viewer, and **Clear Caches** (`POST /api/project/space/clear`).

### 7.2 Races & Split Plan Groups (`WorkersViews`, `races.py`, `groups.py`)

- **Races (`RaceDraft`, `RaceComparison`)**: Runs the same prompt across **2 or 3 workers** simultaneously in isolated Git worktrees (modes capped below `auto`, shared effort with nearest fallback). Streams live comparison in the **Race** side tab via `WS /ws/events` (`race_updated`): checks passed/failed, `+added -removed` lines, file count, elapsed time, estimated USD, plan share, and helper recommendation. Actions: **Keep** winner and **Remove loser copy**.
- **Split Plan Groups (`GroupSummary`)**: Proposes decomposing a multi-step plan (`POST /api/groups/propose`) with editable title, per-part prompts, workers, file `touches`, `after` dependencies, and `clash_with` warnings. Launches parts in dependency order (tracking `waiting_for_memory` under local RAM/VRAM limits), collapses them under one sidebar **Plan Roof** row, and lands the group via an `integration_branch` (`POST /api/groups/{id}/land`).

### 7.3 Workers Telemetry, Pacing, Cost Ledger & Stop Guards (`WorkersResponse`)

- **Track Record (`WorkerRecord`)**: Total sessions, landed count, median minutes, median rounds, undone count.
- **Cost Ledger (`WorkerCost`)**: Tokens read, cached %, tokens written, estimated USD (never fabricated for local models), daily/per-model breakdown, and drill-down **Worker Runs** (`GET /api/workers/runs`).
- **Pacing Outlook (`WorkerOutlook`, `WorkerAdvice`)**: Tracks remaining subscription share vs time remaining (`aheadOfPace`, `paceTight`, `roomForLongWork`, `usedUp`) with optional hints to use local models when limits run low.
- **Worker Controls & Stop Guards (`GuardSettings`)**: `hand_over_auto`, `suggest_local_when_low`, custom `fallback_order`, **Clean Hand-Over** (dropping prior failed history on switch), and configurable guard limits: `same_error_limit` (`2..20`, default `4`), `emptied_min_lines` (`20..5000`, default `200`), `emptied_min_bytes` (`512 B..1 MB`, default `8 KB`), and `min_free_disk_gb` (`0.5..50 GB`, default `2 GB`).

### 7.4 Decisions Queue & Week 7-Day Digest

- **Decisions Queue (`DecisionQueue`, `Ctrl+Alt+J` / `Opt+Cmd+J`)**: Single-focus triage queue aggregating all waiting items across sessions (approvals, questions, secrets, lost work, failed checks, clashes) and held Rule steps, sorted by urgency with estimated triage time and Up Next preview (capped at 8 rows).
  - **Strict Client-Side Safety Check (`canDecide`)**: Independently disables one-click approval for `secret`, `lost`, `external_once`, `change_rule`, `uncertain` rule steps, unsandboxed commands, non-`run_command` tools, diffs, multi-line/control-char commands, or commands `> 80` chars. Unsafe items force **Review** in the full screen (biometric-gated on mobile).
  - Supports concrete future snooze presets (`1 hour`, `Later today`, `Tomorrow`, `Next Monday`), spoken answering (`VoiceDecisionParser`), and Bluetooth/wired headphone button controls (`HeadphoneRemote`).
- **Week View (`WeekReportResponse`)**: 7-day digest (filterable by project, folding each section at 20 rows, drill-down via `GET /api/week/items`): (1) Landed in main, (2) Waiting (user wait time + top blocking command with 1-click **Always allow**, plus agent wait time/median), (3) Caught by checks & guard, (4) Rework by agent, (5) Spent (tokens, cache %, estimated USD).

---

## 8. Autonomous Workflows: Declarative Rules & Night Shift

### 8.1 Declarative Rules Engine (`rules_file.py`, `rules_store.py`, `rules_runner.py`, `rules_triggers.py`)

- **TOML Contract (`.hypergravity/rules/<slug>.toml`, schema v1)**:
  - Strictly declarative fields: `id`, `name`, `sentence`, `[when]`, `[where]` (`project_rel`, `session: "new"|"same"`, `copy: bool`), `[who]` (`agent`, `model`, `effort`), `[may_do]` (`mode: "ask"|"plan"|"agent"` only, never `auto`; `commands`, `paths`), `[stop]` (`max_minutes` `1..1440` default `60`, `max_tokens` `1K..10M` default `500K`, `max_runs_per_day` `1..48` default `6`, `max_consecutive_failures` `1..3` default `3`), and up to 20 `[[steps]]` (`kind: "agent"|"command"|"ask"|"gate"|"notify"`, `effect: "read_only"|"local_copy"|"external_once"`, `when: "always"|"on_change"|"on_failure"`, `retries`, `retry_from_checkpoint`, `timeout_seconds` default `1800`).
  - Rejects secrets or local runtime state (`enabled`, `enabled_hash`, `hook_id`, `webhook_secret`, cursors) inside TOML so `git pull` can never auto-enable a rule.
- **4 Trigger Kinds (`RuleTriggerKind`)**:
  1. `schedule`: Days of week + `HH:MM` or 5-field cron, IANA `zone`, `missed_policy: "once"|"skip"`.
  2. `local`: `check_failed`, `branch_merged`, `limit_reset` (optional branch/agent filter).
  3. `github`: `issue_opened`, `issue_labeled`, `issue_updated`, `pr_opened`, `pr_updated`, `pr_check_failed`; polling interval `60..3600 s` (default `300 s`), label and author filters (`any`, `collaborator`, `self`).
  4. `webhook`: `hmac_v1` or `github` signature verification over Wormhole **HookBox v1**, up to 10 dotted-key payload filters (`eq`, `prefix`, `contains`), optional `accept_queued`, 50-event batch cap.
- **Hard Gates, Idempotent WAL Journal & Safety**:
  - `HARD_GATED_ACTIONS = {"merge", "push", "publish", "send", "buy", "delete", "change_rule"}` require `kind = "gate"`, `effect = "external_once"`, `retries = 0`, pausing in `waiting_approval` with canonical `payload_sha256` in `/api/decisions`.
  - Every step writes `idempotency_key = SHA256(run_id:step_id:attempt)` under `PRAGMA synchronous = FULL`. Crash recovery: `read_only` retries with backoff; `local_copy` restores pre-step checkpoint if configured; `external_once` moves to `uncertain` and never re-executes without human `mark_done` / `cancel`.
  - **Tamper Pause**: Editing an enabled rule on disk or widening permissions invalidates `enabled_hash`, pausing the rule (`paused_reason = "file_changed"`) until re-approved.
  - External GitHub/webhook inputs coalesce over `60 s`, are scrubbed and wrapped in `<external_content>`, and taint the rule session before turn 1. Free disk `< 2.0 GiB` globally pauses rules (`disk_paused`, resuming above `2.5 GiB` hysteresis).
- **Rule Suggestions (`RuleSuggestion`)**: Detects repeated user corrections and offers banners to save them to `AGENTS.md`, `CLAUDE.md`, or a new Rule (Accept / Snooze / Dismiss / Never).

### 8.2 Night Shift (`night_power.py`, `night_plan.py`, `night_runner.py`, `night_report.py`)

- **Task Queue & Capacity Planner**: Queues Git-backed tasks (from composer, issues, or open `asked` points). `GET /api/night/plan` computes `plan_hash`, classifies tasks into `fits` vs `waits` against plan limits and `morning_hour` (`0..23`, default `7`), and lists `not_touched` items. Executes every task in an isolated Git copy (`make_copy`).
- **Power, Thermal, Memory, Idle & Disk Gates (`PowerProbe`)**:
  - Requires AC power (pauses on battery; holds idle system sleep assertion only while working on AC, releasing immediately on pause/stop/complete), free disk `>= 5.0 GiB` (configurable `disk_floor_gb` `1..100 GB`), non-critical thermals (`nominal`/`fair`/`serious`/`critical`), and `>= 3.0 GiB` available RAM for local models.
  - Runs up to `2` parallel tasks when user HID idle `>= 300 s` and thermals/memory are nominal, dropping to `1` when active or constrained.
- **Non-External Boundary & Morning Report**: Taints issue/PR tasks before turn 1, runs chosen checks + `tests_guard`, and never merges, pushes, or posts externally. **Morning Report** groups results into **Ready** (with proof), **Needs You** (question/images), **Not Done** (with reason), and **Per-Agent Cost**, with **Read Aloud** audio briefing (`MorningReportAudioModel`).

---

## 9. Tools, MCP Servers, Skills, External Agents & Local Models

### 9.1 Core Tool Suite, File Safety, Shell Sandboxing & Taint/Stakes

- **Core Tools (`tools.py`, 31+ definitions)**:
  - *Read-only*: `list_dir`, `find_files`, `read_file`, `search_files`, `git_status`, `git_diff`, `describe_tool`, `use_skill`, `suggest_rule`, `read_document` (PDF/DOCX/XLSX/PPTX/archives with local OCR), `browser_look`, `browser_console`, `browser_network`, `browser_screenshot`, `simulator_look`, `simulator_screenshot`.
  - *Coordination*: `update_plan`, `update_focus`, `ask_user`, `ask_for_key`.
  - *Mutating / External*: `edit_file`, `write_file`, `write_document` (safe OOXML writer), `run_command`, `web_search`, `web_fetch`, `call_tool`, `browser_click`, `browser_type`, `browser_press`, `browser_scroll`, `browser_navigate`, `simulator_tap`, plus the 15 `COMPUTER_TOOLS`.
- **TOCTOU-Safe File Mutations (`FileMutationPlan`, `files/spots.py`, `files/disk.py`)**: Resolves every path component with `O_DIRECTORY | O_NOFOLLOW` (on Windows, checking `FILE_ATTRIBUTE_REPARSE_POINT`), blocking symlinks escaping root, `.git` internals, `config.json`, rule files (`.hypergravity/rules/*`, `AGENTS.md`, `CLAUDE.md`), and hook paths (`.git`, `.husky`, `.githooks`, `.mcp.json`, `.claude`, `.codex`, `.gemini`, `.agents`). Verifies `expected_sha256` under `_WORKSPACE_COMMIT_LOCKS` before atomic write + barrier fsync + `os.replace`.
- **Shell Sandboxing**: Strips sensitive env vars (`OPENAI_*`, `ANTHROPIC_*`, `AWS_*`, `GH_*`, `HYPERGRAVITY_*`, `*_TOKEN`, `*_SECRET`, `*_API_KEY`, `*_PASSWORD`). Runs child shells under `sandbox-exec` (`workspace` or `read_only` on macOS; restricted token/AppContainer + Job Object + deny DACLs on Windows), blocking `config.json`, `~/.hypergravity/computer`, update binaries, IPC/pasteboard/AppleEvents, `.git/hooks`, `.git/config`, `.git/modules`, worktree `commondir` configs, and read-only multi-repo folders.
- **Taint Tracking & Stakes Judge (`stakes/policy.py`, `work_keeper.py`)**: Reading external content (`web_fetch`, `web_search`, `call_tool`, untrusted docs, external browser origins, `outside` GUI windows) appends the source to `WorkRecord.tainted_by` (up to 10; resettable via `POST /api/sessions/{id}/reset-care`). Once tainted, `always_allow`, `allow_site`, and command bundling disable, and `judge` parses shell ASTs, file targets, git ops, and app actions into stake categories (`buys`, `sends`, `publishes`, `gives_access`, `deletes`, `changes_setting`, `unclear`) requiring explicit human confirmation.

### 9.2 SSRF-Pinned Web Search/Fetch, MCP Client & Skills

- **SSRF-Pinned Web Tools (`tools_web.py`)**: Validates IDNA hostnames; blocks `.local`, credentials, loopback, RFC1918, link-local, multicast, IPv4-mapped/NAT64/6to4/Teredo IPv6, and Tailscale CGNAT (`100.64.0.0/10`). Resolves DNS once per hop and pins TCP directly to the validated IP (`Connection: close` + explicit TLS `sni_hostname`), re-validating up to 5 redirects and stripping auth headers across origins. Strips hidden/invisible/bidi DOM content and wraps output in `<external_content source="...">`. Supports DuckDuckGo Lite HTML and Custom JSON search (with write-only secret cleared on origin change, domain allowlist and blocklist).
- **MCP Client (`mcp_client.py`, `mcp_oauth.py`, `mcp_secrets.py`)**:
  - Supports `stdio` (desktop-only, process-group managed, 10 min idle stop, max 3 restarts in 5 min, 4 MiB line cap) and Streamable HTTP (`MCP_PROTOCOL_VERSION = "2025-06-18"`, JSON + SSE, 1 MiB cap, zero cookies, no keepalive pooling, DNS pinning).
  - Caps at **64 tools/server** (`too_many_tools` flag), pins SHA-256 `schema_hash` (any schema or fingerprint change invalidates "always allow" and raises a **Schema Changed** tamper warning), defaults unknown tool trust to `ask` (`ask`/`allow`/`blocked`), displays `read_only_hint`, live PID/RSS, and 4-agent coverage (`local`, `claude`, `codex`, `antigravity`).
  - **OAuth PKCE `S256`**: Implements RFC 9728, RFC 8414, Dynamic Client Registration, ephemeral `127.0.0.1:<port>/callback` listener (rejecting browser `Origin` headers and host mismatches), and refresh token rotation.
  - **`McpSecrets`**: Stores web keys, headers, env vars, and OAuth tokens in `tools-secrets/<sha256>` encrypted with AES-256-GCM under the host master key (`keeping.key_of_this_mac`), feeding all variants into `SecretValues`.
- **Skills (`skills.py`, `ToolSkill`)**: Read-only `O_NOFOLLOW` scanner over `project`, `hypergravity`, `claude`, `codex`, `antigravity`, `agents`, and user-added folders. Parses YAML frontmatter (`name`, `description`, `allowed-tools`), computes shadowing (`project > hypergravity > agent > added`), flags unseen/bidi characters (`has_unseen`), and surfaces static capability cues (`commands`, `network`, `outside_files`).

### 9.3 External Agents, Multi-Accounts, ACP, Endpoints, External MCP, Plan Limits & Imports

- **Built-In External CLI Agents (`AgentCatalog`)**:
  - **Claude Code (`claude`)**: Stream-JSON protocol wired to `--permission-prompt-tool` over `PermissionBridge`.
  - **Codex (`codex`)**: `codex app-server` JSON-RPC with bundled computer-use disabled so GUI actions route through Hypergravity's guarded `Hands`.
  - **ACP JSON-RPC Agents (`acp.py`)**: `Antigravity` (`agy`), `OpenCode`, `Kiro`, `GitHub Copilot`, `fx`, `Grok Build`, plus user-added custom absolute-path ACP binaries (`agent_acp`).
  - **Native RPC Agents (`native.py`)**: `Pi` (RPC) and `Muse Code` (MSP).
  - Supports in-app OAuth or interactive terminal-question sign-in (`SignInQuestions`), version/plan display, current vs collapsible "Older versions" models, and one-click install/update.
- **Isolated Multi-Accounts (`inventory.py`)**: Creates separate credential homes (`CLAUDE_CONFIG_DIR`, `CODEX_HOME`, `XDG_CONFIG_HOME`/`XDG_DATA_HOME`) for labeled secondary accounts (e.g., "Work", "Personal") with automatic rate-limit handover.
- **Custom OpenAI & Anthropic Endpoints (`remote_api.py`)**: HTTPS streaming adapters executing Hypergravity's local tool suite; base URL strips credentials/query/fragment; API keys stored in OS secure storage (Keychain / Windows Credential Manager) and scrubbed via ANSI-aware `_SecretStreamFilter`; live **Test Connection**.
- **Ephemeral `PermissionBridge` (`agents/bridge.py`)**: Per-run `127.0.0.1:<ephemeral>/mcp` HTTP/SSE bridge with single-run Bearer token exposing `ask_person`, `ask_for_key`, `web_search`, `web_fetch`, `describe_tool`, `call_tool`, `use_skill`, `read_document`, `write_document`, preview/simulator tools, `suggest_rule`, `ask_agent`/`wait_for_agent`, and `COMPUTER_TOOLS`.
- **External MCP Server Mode (`agents/external_mcp.py`, `hyg mcp`)**: Opt-in loopback MCP server gated by `mcp-token` + `Callers` PID verification, exposing 7 workspace tools (`check_clash`, `run_checks`, `make_checkpoint`, `ask_person`, `bring_in`, `update_widget`, `wait_events`) plus `resources/read`, copyable JSON config, and **Reset Access Key**.
- **Plan Limits Table (`PlanLimits`)**: Displays multi-span subscription usage (`5 hours`, `Week`, `Week, Opus`), reset timestamps, `runs_out_at` pace warnings, and stale-reading markers (`> 15 min`).
- **Moving In / Conversation Import (`ImportedWork`, `imports/api.py`)**: Scans past local transcripts from `Claude Code`, `Codex`, `Pi`, and `t3code` (desktop-only scan and clear-index; viewable/continuable from phone). Continues via native resume (`claude --resume` / `thread/resume`) or redacted summary draft (automatic fallback for worktree copies or deleted originals).

### 9.4 Local Models, Downloads, Hardware/VRAM Telemetry, Storage & Doctor

- **Inference Backends (`localmodels/service.py`)**:
  - **`LlamaEngine` (`llama.py`)**: Runs `.gguf` models via bundled `llama-server` over private Unix domain socket (`s.sock`, falling back to `127.0.0.1:<ephemeral>` on Windows). Supports unified KV across `--parallel` slots, `--ctx-checkpoints`, speculative decoding (`--spec-type ngram-mod` or paired `--model-draft` helper GGUF), and slot KV save/restore. Built with CUDA, Vulkan, and DirectML/hipBLAS on Windows.
  - **`MlxEngine` (`mlx.py`, `mlx_worker/`)**: Apple Silicon `.safetensors` engine over NDJSON stdio (macOS arm64 only; disabled on Windows) supporting vision, XGrammar structured tool calling, 8-bit KV packing above 131K tokens, disk-backed prefix KV cache (`keep_read_gb`, default 8 GB), and speculative file drafting.
  - **`LMStudioClient` (`lmstudio.py`)**: Optional external LM Studio toggle (`run_with`: `own` vs `lmstudio`); auto-unloads idle LM Studio models when `own` needs RAM.
  - **Inference Sandboxing (`localmodels/sandbox.py`)**: Denies all network access and subprocess spawning, allows read-only access to weights, and restricts writes to ephemeral `run/<pid>-<hex>` + shader cache.
- **Discovery, Catalog & Downloads (`find.py`, `downloads.py`, `fit.py`)**:
  - Zero-copy scans `~/.hypergravity/models`, LM Studio, Hugging Face cache, Ollama, `llama.cpp`, Jan, GPT4All, Msty, and user-added folders (skipping protected Desktop/Documents/Downloads/external drives unless added).
  - Parses GGUF/MLX headers (`fit.py`) for exact weight + KV footprint (`yes`/`tight`/`no`).
  - Resumable multi-file Hugging Face downloads into `.part` files with HTTP Range resume, SHA-256 verification, pause/resume/cancel, bytes/sec, ETA, paired draft helper models (`use_helper_models`), filters (`All`, `Loaded`, `Image input`, `Abliterated`), idle auto-unload (`idle_minutes`, default 15), and Trash deletion.
- **Hardware, GPU & VRAM Telemetry (`hardware.py`, `HardwareInfo`, `MemoryHole`)**: Reports OS, arch, CPU, unified vs discrete memory (total/used/available GB), GPU model(s) (with `2x` / `+` multi-GPU summary), compute backend (`CUDA`, `ROCm`, `Vulkan`, `DirectML`, `Metal`), and discrete GPU VRAM (total/used/available GB + usage bar). Interactive `MemoryHole` ring displays Model vs Apps vs Free memory and swapping warnings.
- **Storage & Doctor (`ThisMacPage`, `DoctorSection`)**: `GET`/`POST /api/doctor` runs health diagnostics, applies safe one-click fixes, clears kept states, stops leftover processes, reveals problem folders, and generates a redacted **Support Report**. `GET`/`POST /api/storage` measures and reclaims DB, worktree build caches, packed Git checkpoints, and kept states.

---

## 10. Transport, Pairing, Relay, Sharing, Push, Widgets, Voice, Localization, `hyg` CLI & Updates

### 10.1 Dual-Socket Split, Loopback Verification, Route Scopes & `sure` Confirmation

- **Socket Split (`cli.py`, `door.py`, `before.py`)**:
  - Loopback HTTP (`127.0.0.1:<port>`, `proxy_headers=False`): `Authorization: Bearer <token>` (or `hg_widget_*` strictly for `PUT /api/widgets/{slot}`).
  - Network `Door` (`<host>:<port>`, e.g. `0.0.0.0:8765`): Raw TCP carrying 2-byte big-endian length-prefixed `HG3` Noise frames. Plain HTTP hitting `Door` gets `HTTP 426 Upgrade Required` (`Upgrade: HG3`), except `/health`.
  - `--stdio` mode: Length-framed ASGI over stdin/stdout with zero listening sockets (used by SSH Places).
  - mDNS (`MdnsController`): Advertises `_hypergravity._tcp`.
- **Loopback Caller Verification (`callers.py`)**: Resolves peer PID of every `127.0.0.1` connection (`libproc` on macOS; `GetExtendedTcpTable` + process tree / Job Object check on Windows). Rejects any descendant of the helper or same-coalition/job process other than the verified desktop app PID (authenticated via 32-byte `HYPERGRAVITY_APP_PIPE` secret) with `HTTP 403` (`FROM_AN_AGENT`).
- **Fail-Closed Route Scopes (`rights.py`)**: Verified at startup (`verify_route_scopes`). Hierarchy: `public`, `guest`, `look` (rank 1), `answer` (rank 2), `all` (rank 3), `mac_only` (rank 4, local loopback non-agent desktop app only). Unknown rights fail closed.
- **Two-Step Confirmation (`sure/api.py`)**: High-impact mutations (landing with bent tests, deleting files/models, checkpoint restore, bypass mode, remote screen grant, creating/widening rules) hash `(caller, route, params, body)` + live workspace facts with BLAKE2s. Missing a matching one-time `X-Hypergravity-Code` receipt (TTL `300 s`, max `1,024` active, previewable via `POST /api/sure`) returns `HTTP 409` with `{detail, sure: {facts, code}}` (`warning_code: "moved"|"changed"` if Git tips or files changed before confirmation).

### 10.2 Noise `HG3` Multiplexed Channel & Pairing URI (`noise.py`, `channel.py`, `pairing.py`)

All remote traffic uses `Noise_IKpsk2_25519_AESGCM_SHA256` (Noise rev 34, prologue `b"HG3"`):
1. **Handshake**:
   - Message 1 (Initiator -> Host, `115 B`): `"HG3"` (3B) + ephemeral X25519 pub `e` (32B) + encrypted static pub `s` (32B+16B) + encrypted `secret_id` (`SHA256("HG3 secret" || secret)[:16]`, 16B+16B). Wrong host key drops silently; unknown/expired/revoked `(s, secret_id)` returns `0x00` (`NOT_KNOWN`) and closes.
   - Message 2 (Host -> Initiator, `80 B`): ephemeral `e` (32B) + encrypted host static pub (32B+16B), mixing 32-byte PSK (`secret`: 10-min invite or paired device/guest PSK).
   - **Replay-Safe Commit**: Invites (`INVITATION_SECONDS = 600`, max 16 active) and device registration commit only after frame `N` decrypts under split transport keys.
2. **Transport & Rekeying**: Split directional AES-256-GCM; 2-byte BE length (`1..65535`); 12-byte nonce (`0^4 || 8B BE counter`); automatic Noise `REKEY` every `1,024` packets. Any AEAD failure permanently poisons receive state and closes the socket.
3. **Multiplexed Framing (`kind (1B) || stream_id (4B BE) || payload`)**:
   - Stream `0` (Control): `N` client info JSON (`<= 1,024 B`), `P`/`Q` ping/pong (`75 s` idle timeout), `X` close (`2B BE code`, e.g. `4401` revoked).
   - Client Streams (`stream_id >= 1`, monotonic, max `128` concurrent else `X 1013`): HTTP (`H` headers JSON, `D` body chunk, `E` final chunk); WebSocket (`W` open/accept, `M`/`T` text `<= 16 MiB`, `B`/`F` binary, `X` close); Flow Control (`G` credit delta, `1 MiB` initial window per direction, `256 + len(payload)` charge, replenish after `>= 256 KiB` consumed, `64 MiB` max unread buffer).
4. **Pairing URI**: `hypergravity://pair?lan=192.0.2.24:8765&tailscale=...&name=Workstation&server_id=<id>&os=windows&mac=<b64url_pub>&invite=<b64url_32B>&token=0[&relay=https://oovra-relay.pages.dev&place=<room_id>&proof=<client_proof>]`.

### 10.3 Cloudflare Wormhole Relay (`relay/src/`, `WORMHOLE.md`)

- **Durable Object (`WormholeRoom`)**: One SQLite-backed DO per `roomId` (`16..64` base64url chars) with WebSocket Hibernation (`wormhole_ping` / `wormhole_pong`) and 30-day sliding TTL. Stores only SHA-256 hex digests (`hostHash`, `clientHash`) after verifying host auth (`HKDF-SHA256(wormhole_host_secret, "hypergravity-wormhole-host-v1:" + roomId)`) != client proof.
- **Endpoints & Caps**:
  - `GET /health`: Service health and `apns_configured`.
  - `WS /v1/wormhole/{roomId}`: Host (`X-Wormhole-Role: host`; superseding closes old host with `4009` and clients/guests with `1012`), Client (max `16` concurrent, LRU eviction `1012`, unicast `wormhole_frame` by `peer_id`, max `163,840 B`), Guest (`?role=guest`, rejects query/header auth with `400`, requires `guest_auth` frame within `10 s`, max `8` active guests, `16` pending, `64` registered proofs/room, `120` frames/min/proof, `90,000 B` max frame).
  - `POST /v1/guests/{roomId}` & `DELETE /v1/guests/{roomId}/{proofHash}`: Register/revoke SHA-256 guest proof hashes (default 7d, max 30d TTL).
  - `GET|HEAD /guest`: Zero-secret static HTML (`Referrer-Policy: no-referrer`, strict SHA-256 CSP, rejects secret query params); parses `#<roomId>.<guestProof>.<macPub>.<guestId>.<noisePsk>` in memory, clears URL hash via `history.replaceState`, and hands off to `hypergravity://guest#...`.
  - `POST /v1/push/{roomId}`: Zero-knowledge APNs gateway (`60/min/room`, cached 45m ES256 JWT, maps APNs `410` to HTTP `410`) supporting E2EE `alert` (`mutable-content: 1` + opaque `box`), `background` (`content-available: 1`), and `liveactivity` (`start`/`update`/`end` integer counters only, zero user strings).
  - `POST /v1/hooks/{roomId}/{hookId}`: Max 100 registered hooks; validates `X-Hypergravity-Delivery` (`hmac_v1`, timestamp `+/-300 s`) or `X-GitHub-Delivery`, body `<= 64 KiB`, headers `<= 4 KiB`, limits `30/min/hook` and `60/min/room`. Seals immediately into **HookBox v1** (`0x01 || epk_X25519(32B) || AES-256-GCM(key=HKDF-SHA256(X25519(esk, host_pub), salt=epk, info="HG3 hook v1:" || host_pub), nonce=0^12, aad="HG3H\x01" || epk)`), drops plaintext at edge, forwards to online host (`200`) or queues up to `20` boxes for `24 h` (`202`).

### 10.4 Multi-Computer Pairing, Remote Places, Guest Sharing, Push, Widgets, Voice, Localization & Updates

- **Multi-Computer Pairing (Up to 3 on iPhone)**: Stored in one atomic device-only Keychain envelope with per-computer isolation, OS-aware labels (`Mac`, `Windows PC`, `Linux PC`), saved hardware summaries (`RTX 4090, 24 GB VRAM`), 3-route failover (**LAN**, **Tailscale**, **Wormhole Relay**), auto-refreshing pairing QR at half-TTL, per-device `rights`, and per-phone `allow_terminal`.
- **Remote / Borrowed Places (`PlacesView`)**: Manages additional paired computers and SSH hosts (`--stdio`), preflight checks, canonical Git URL project matching, **Borrowed Models** (`far:<place>:<model>` running remote inference while files stay local), **Fenced Session Moves** (`preparing` -> `transferring` -> `verifying` -> `awaiting_finalize` -> `committed` -> `moved`, blocking `blocked_secret_files` and warning `missing_env_keys`, with **Fork Here** reclaim), and up to 4 loopback-only **Single-Port Tunnels** (`1024..65535`, blocking helper port).
- **Guest Sharing (`GuestShareSheet`)**: Read-only single-session links (`1 day` or `7 days` TTL), secret held strictly in URL fragment, concealed clipboard copy, revocable anytime; guests can submit suggestions (`<= 4,000` chars) for owner Accept/Dismiss.
- **Notifications, Presence & Live Activities**: 3-stop preference (`Needs you` default, `Also ready`, `Off`); desktop `POST /api/presence` every `10 s` (focus, idle, lock/sleep, active session) suppresses redundant phone pushes; E2EE push decryption on phone (`PushBox`); actionable categories (`commandSafe`, `commandSafeAlways`, `commandAtStake`, `commandReview`, `answer`, `plain`); stale notification auto-dismissal; taskbar/dock badge count; iOS Live Activities.
- **Widgets, Glance, Shortcuts & System Search**: Status Widget, Plan Limits Widget, up to 6 **Agent Widgets** (`metric`, `progress`, `list` max 4 items, `status`, `16 KB` max, `15 s` min interval, `6 h` default expiry, reserved author names blocked), Lock Screen redaction (`showTitlesLocked = false` default), App Intents (`Check work`, `Start a session`, `Answer a waiting decision`), and secret-filtered system search indexing (up to 200 recent sessions).
- **Voice, Dictation, TTS & iPhone Standalone**: Tap (`<= 0.25 s`) toggles listening, hold (`> 0.25 s`) dictates until release; **Dictation Cleanup** with project dictionary and 1-click **Undo cleanup** (never auto-sends); **Record Audio** mode when worker accepts audio; host neural TTS (`MacVoices`, fallback to OS voices) with barge-in arbitration; iPhone Standalone mode (Apple Intelligence Foundation Model + HTTPS-only Keychain custom endpoints + `POST /api/sessions/import-phone` sync).
- **11-Language Localization (`AppLanguage`)**: `en`, `de`, `es`, `fr`, `ja`, `ko`, `pl`, `pt-BR`, `ru`, `sv`, `zh` with in-app picker, Slavic/East Asian plural rules, localized formatting, and localized Slingshot stop/unfinished/yes/no phrases.
- **Power, Startup & Self-Updater**: Keep Awake on AC while working/Night Shift/phone connected (`SetThreadExecutionState` on Windows); Launch at Startup (`StartupTask` / `HKCU\...\Run`); daily update check with metered-network consent, cryptographic verification, idle-wait handoff (with "Update now" override), `GET /api/updates/activity` 120 s startup health check, and rollback.

### 10.5 HTTP API, WebSocket & `hyg` CLI Contract Summary

- **WebSocket Channels**:
  - `WS /ws/sessions/{id}` (`look` subscribe; `answer`/`all` commands): Client sends `send_message`, `steer`, `stop`, `approve`, `answer_question`, `set_locale`; server streams `status`, `message_created`, `content_delta`, `reasoning_delta`, `message_updated`, `message_completed`, `tool_call_*`, `plan_updated`, `focus_updated`, `approval_*`, `question_*`, `secret_*`, `steer_*`, `session_updated`, `work_updated`, `computer_*`, `guest_suggestion_*`, `turn_completed`, `error` (bounded `256`-msg queue, `5 s` send timeout, `12 MiB` frame cap).
  - `WS /ws/events` (`look`): Global feed (`work_event`, `download_updated`, `night_updated`, `rules_paused_changed`, `rules_disk_paused`, `rules_disk_resumed`, `race_updated`).
  - `WS /ws/files` (`look`): Live file diff/version push.
  - `WS /ws/guest` (`guest`): Scrubbed read-only session stream.
  - `WS /ws/terminal/{id}` (`all` + `allow_terminal`): Scrubbed PTY I/O (`input`, `resize`, `output`, `exit`).
  - `WS /ws/screen` (`all` + P-256 `Grant`): Challenge/signature -> binary H.264/HEVC NALUs + `ack`/`ping`/`stop`/`input`/`refused`/`end`.
  - `WS /ws/sessions/{id}/preview/stream` (`look`), `WS /ws/sessions/{id}/preview/proxy/{port}/{path}` (`all`), `WS /ws/places/tunnel/{port}` (`all`), `WS <model_wire.PATH>` (`all`).
- **REST Route Groups (All Scope-Checked)**: Health/Status/Glance/Decisions/Sure/Settings/Doctor/Storage/Permissions/Widgets/Snippets (`/api/status`, `/api/sure`, `/api/doctor`, `/api/storage`, `/api/widgets`, `/api/snippets`); Pairing/Devices/Presence/Guests (`/api/pairing`, `/api/devices`, `/api/presence`, `/api/guests`); Sessions/Search/Fork/Rewind/Slingshot/Imports (`/api/sessions*`, `/api/approvals/*`, `/api/questions/*`, `/api/slingshot`, `/api/imports*`); Work/Git/Review/Checks/Landing/Projects/Checkpoints/Running/Races/Groups (`/api/sessions/{id}/{agreed,comments,parts,fine,review,asked,checks,clash,fix,land,clean-up,git,request,restore,undo-merge}`, `/api/project*`, `/api/running*`, `/api/races*`, `/api/groups*`); Models/Agents/Hosts/Voices/Tools/Files/Env (`/api/models*`, `/api/agents*`, `/api/workers*`, `/api/hosts*`, `/api/voices*`, `/api/tools*`, `/api/files*`, `/api/given*`, `/api/env*`, `/api/secrets/*`); Rules/Night/Week/Places/Terminals/Preview/Computer/Screen (`/api/rules*`, `/api/night*`, `/api/week*`, `/api/places*`, `/api/cloud/*`, `/api/terminals*`, `/api/simulators*`, `/api/computer*`, `/api/screen*`).
- **`hyg` & `hypergravity-server` CLI (`hyg/__main__.py`, `hyg/more.py`)**:
  - `hypergravity-server`: `--host`, `--port`, `--save-port`, `--no-qr`, `--no-lms-autostart`, `--app-owned`, `--stdio` (exits: `0` ok, `2` bad settings, `3` already running, `4` port in use).
  - `hyg`: Sessions (`run`, `ask`, `plan`, interactive REPL, `go --clean`, `side`, `mode`, `ls`, `decisions`, `watch`, `stop`, `pin`, `later`, `archive`, `retitle`, `snip`, `quiet`, `fork`, `rewind`, `back`), Git/Work (`new`, `diff`, `commit`, `push`, `incoming`, `merge`, `pr`, `check`, `clash`, `fix`, `land --all/--undo/--group`, `clean-up`, `project`, `running`, `agreed`, `review`, `asked`, `why <file:line>`, `issue`, `views`, `theme`, `workers`, `race`, `split`), Files/Tools/Preview (`edit`, `env` with no-echo prompt refusing argv secrets, `keys`, `docs`, `tools`, `mcp`, `widget`, `preview`, `proof`, `terminal`, `actions`, `setup`, `computer`), Automation/Fleet (`rules`, `night`, `week`, `places`, `move`, `share`, `agents`, `limits`, `models`, `load`, `unload`, `get`, `downloads`, `trash`, `pair`, `doctor`, `space`, `report`, `status`, `link`, `imports`, `open`, plus 95 structured two-word routes in `hyg/more.py`).

### 10.6 Non-Negotiable Security & Privacy Invariants

1. Plain HTTP is restricted to `127.0.0.1` loopback with Bearer token + kernel peer-PID caller verification; every remote connection uses `Noise_IKpsk2_25519_AESGCM_SHA256`.
2. Secrets (`.env` values, API keys, host tokens, guest fragments, cookies) are never logged, never saved to draft/backup caches, never exposed to models unless explicitly intended, and copied only with clipboard-history exclusion flags.
3. All privilege boundaries fail closed: unknown `DeviceRights`, unknown `ToolTrust`, unknown `ArchiveEntry.isSafe`, unverified Window Capture trees, `is_held_back` Why-Line origins, and high-stakes `DecisionItem` one-click approvals default to restricted/review.
4. Password managers, OS security panes, Hypergravity itself, and password fields are strictly blocked from both Window Capture and Computer Use.

---

## 11. Complete Windows Parity Engineering Matrix

### 11.1 Subsystem Mapping: macOS -> Windows 11

| Subsystem | macOS Implementation | Windows 11 Target Implementation |
|---|---|---|
| **Desktop UI Shell** | SwiftUI + AppKit (`MainWindow`, `SettingsView`, `FloatingPanel`) | WinUI 3 (Windows App SDK) + Win32 borderless/topmost window styling (`AppWindow`, `OverlappedPresenter`, `WS_EX_TOOLWINDOW \| WS_EX_NOACTIVATE` for Slingshot/tray/Quick Question). |
| **BlackHole Renderer** | Metal (`BlackHoleShader.metal` + `Light.h`) | Direct3D 12 HLSL (DXIL) on WinUI 3 `SwapChainPanel` or DirectComposition surface; exact port of Nystrom ODE, `DiskGas` `128x256` RGBA8 SRV, `HoleSwarm`, `BlackHolePace`, and `384x384` `HolePhotograph`. |
| **Procedural Icons** | CoreGraphics offscreen 4x supersampled `IconPen` + `IconBody` | Direct2D / Skia or CPU offscreen 4x bitmap generator cached by `(form, pixels, scale, hex, lie)` with identical 24-unit geometry and single-lamp bevel shading. |
| **Menu Bar / System Tray** | `NSStatusItem` (`MenuBarMark`) + `360pt` `MenuBarPanel` | `Shell_NotifyIconW` (dynamic white/black icon matching `SystemUsesLightTheme` across 100%-200% DPI + waiting dot badge) + `360dip` borderless flyout anchored above taskbar. Copy uses "system tray" and "This PC". |
| **Taskbar Badge, Jump List & Icons** | `dockTile.badgeLabel`, `applicationDockMenu`, `AppIconRow` | `ITaskbarList3::SetOverlayIcon` (1..9+ count badge), `ICustomDestinationList` Jump List (up to 5 waiting sessions + New session), multi-size `.ico` (`16..256`) from `look/icon/AppIcon*.png` via `WM_SETICON`. |
| **Permissions & UIPI** | macOS TCC onboarding (`PermissionSheet`: Folders, Accessibility, Screen Recording, Local Network) | Show only real Windows gates: Windows Firewall / Private Network, Microphone (`ms-settings:privacy-microphone`), Notifications (`ms-settings:notifications`), Run at Startup, Keep Awake. Display inline UIPI notice when target app is elevated (Administrator). |
| **Credential Storage & Biometrics** | macOS Data Protection Keychain (`SecItem*`) + `LAContext` Touch ID | Windows Credential Manager (`CredWriteW`/`CredReadW`) or per-user DPAPI (`CryptProtectData`); Windows Hello (`UserConsentVerifier.RequestVerificationAsync`) for remote screen grant. |
| **Clipboard Secret Protection** | `org.nspasteboard.ConcealedType` | Set clipboard formats `ExcludeClipboardContentFromMonitorProcessing` and `CanIncludeInClipboardHistory = 0` on `.env` secrets, guest links, and pairing links. |
| **Notifications & Presence** | `UNUserNotificationCenter`, `CGEventSource`, `NSWorkspace` | Windows App SDK `AppNotificationManager` (Allow/Deny/Open inline actions, `RemoveByTagAsync` keyed by `event_id`); `GetLastInputInfo`, `WTSRegisterSessionNotification` (`WTS_SESSION_LOCK`/`UNLOCK`), `RegisterPowerSettingNotification` (`GUID_CONSOLE_DISPLAY_STATE`, suspend/resume). |
| **OS Integrations & `hyg` CLI** | Finder reveal, Terminal.app, `SMAppService`, `/usr/local/bin/hyg` | `explorer.exe /select,"<path>"`, Windows Terminal (`wt.exe -d "<folder>"`, fallback PowerShell/`cmd.exe`), `ShellExecuteEx` with executable-extension guard (`.exe`/`.bat`/`.cmd`/`.ps1`/`.vbs` open in text editor), MSIX `StartupTask` or `HKCU\...\Run`, `%LOCALAPPDATA%\Hypergravity\bin\hyg.exe` added to User `PATH`. Omit macOS `FirstInstall` move-to-Applications and iOS `SimulatorView`. |
| **Loopback Peer PID Check (`callers.py`)** | `libproc` (`proc_listallpids`, `proc_pidinfo` coalition/FD) | `GetExtendedTcpTable(..., TCP_TABLE_OWNER_PID_ALL)` + parent PID tree walk (`CreateToolhelp32Snapshot`) + Job Object membership check. |
| **mDNS Discovery (`main.py`)** | `dns-sd -R` | `dnssd.dll` / WinRT `Windows.Networking.ServiceDiscovery.Dnssd` or Python `zeroconf`. |
| **Safe File I/O & Locks** | `O_DIRECTORY \| O_NOFOLLOW`, `dir_fd`, `fcntl.flock`, `F_BARRIERFSYNC` | `os.lstat` + `FILE_ATTRIBUTE_REPARSE_POINT` junction/symlink guard, `LockFileEx` / `msvcrt.locking`, `os.fsync`. |
| **Live File Watcher (`files/watching.py`)** | `select.kqueue` (`KQ_FILTER_VNODE`) | `ReadDirectoryChangesW` (or `watchfiles`) on watched directories. |
| **Shell & Model Sandboxing** | `/usr/bin/sandbox-exec` SBPL profiles | AppContainer or restricted token + Job Object (`JOB_OBJECT_UILIMIT_HANDLES`, `JOB_OBJECT_UILIMIT_GLOBALATOMS`), deny DACLs on `config.json` and `.git/hooks`, outbound firewall/WFP block for local model workers. |
| **Embedded Terminals (`terminal.py`)** | POSIX `pty.openpty`, `termios`, `TIOCSWINSZ` | Windows **ConPTY** (`CreatePseudoConsole`, `ResizePseudoConsole`, `ClosePseudoConsole`). |
| **Live Preview Webview** | `WKWebView` with per-project `WKWebsiteDataStore` | **WebView2** with deterministic per-project user-data folder, strict navigation/resource allowlist, origin-only cookie sync, `PreviewPointerScript` DOM picker, and MP4 viewport recorder. |
| **Power, Thermal & Hardware Telemetry** | `pmset`, `ioreg`, `NSProcessInfo.thermalState`, `sysctl` | `GetSystemPowerStatus`, `GetLastInputInfo`, `GlobalMemoryStatusEx`, DXGI `IDXGIAdapter3::QueryVideoMemoryInfo` / NVML (discrete VRAM), WMI thermal zones, `SetThreadExecutionState(ES_CONTINUOUS \| ES_SYSTEM_REQUIRED)`. |
| **Local Inference (`localmodels/`)** | `llama-server` (UDS `s.sock`) + `mlx_worker` (arm64) | Ship `llama-server.exe` (CUDA, Vulkan, DirectML/hipBLAS) over `127.0.0.1:<ephemeral>` (or Windows `AF_UNIX`); disable `MlxEngine` on Windows. |
| **Engine (`hypergravity-engine.exe`)** | Swift 6 `DeckelCore` (`clonefile`, `FSEventStream`, `flock`, `ps`/`lsof`) | Swift 6 Windows build (or Rust equivalent): ReFS `FSCTL_DUPLICATE_EXTENTS_TO_FILE` / junctions (with existing `NoClones` fallback), `LockFileEx`, `ReadDirectoryChangesW`, `CreateToolhelp32Snapshot` + `GetProcessTimes` + `GetExtendedTcpTable`, `cmd.exe /d /s /c` or `pwsh`. |
| **Hands (`hypergravity-hands.exe`)** | Swift 6 `HandsKit` (`AXUIElement`, `CGEvent`, `ScreenCaptureKit`, `VideoToolbox`) | Native C++/WinRT or Rust/C# helper speaking exact Section 4.5/4.6 NDJSON over `IUIAutomation` (`CUIAutomation8`), `Windows.Graphics.Capture`, DXGI Desktop Duplication, Media Foundation low-latency H.264/HEVC MFT, `SendInput` (`0x48797065`), `WinVerifyTrust`, and `WDA_EXCLUDEFROMCAPTURE` layered overlays. |

### 11.2 Prioritized Windows Parity Checklist

1. **P0 (Core Foundation & Security)**:
   - Port `hypergravity-server` Windows hooks: `callers.py` (`GetExtendedTcpTable`), DPAPI/Credential Manager master key & API keychains, `ReadDirectoryChangesW` live file watcher, ConPTY terminal backend, reparse-point-safe `spots.py`/`disk.py`, and `llama-server.exe` GPU backends.
   - Port `hypergravity-engine.exe` (`DeckelCore` non-locking Git facts, Conflict Radar, Checkpoints, LandedVerifier, CoW/in-folder Checks, Process Deck, `deckel` CLI/MCP).
   - Build WinUI 3 shell with exact Design System tokens (Night/Black/Slate, Newsreader/Geist/Geist Mono, single-lamp depth, procedural icons, status marks, conflict-free keyboard shortcuts) and core Start + Conversation + Composer (modes, steering, `@`/`#`/`$`/`/`, `KeyFinder`, drafts, forks, Agreed, AskedCheck, Search `Ctrl+K`, List Freeze).
2. **P1 (Code Review, Files, Preview, Projects & Multi-Computer)**:
   - Full Right Side Panel suite: Split/Unified Changes (hunk include/undo, line comments, Test Guard, Read-First, Second-Agent Review, Why-Line), Checks, collaborative 3-way-merge Editor + Tables/PDF/Archive previews, secret-safe `.env` editor (concealed clipboard), WebView2 isolated Live Preview + DOM element picker + Proof recorder, ConPTY Terminal Drawer, Pull Request + Git hosts/trackers, Multi-Repo, Clash, Main landing.
   - Project visual branch graph, Running Programs, Merge All queue, Races, Split Plan Groups, Workers/Cost/Guards, Decisions Queue (with strict local `canDecide`), Week View, Pairing Window (QR + Noise `HG3` + Wormhole), Places/Borrowed Models, Guest Sharing, and `This PC` (Hardware/VRAM telemetry, Models/Downloads, Storage, Doctor).
3. **P2 (BlackHole Shader, System Tray, Slingshot & `hypergravity-hands.exe`)**:
   - Direct3D 12 HLSL port of `BlackHoleShader.metal` + `Light.h` (`DiskGas`, `HoleSwarm`, `BlackHolePace`, `HolePhotograph`).
   - Windows System Tray icon (`MenuBarMark` light/dark DPI-aware) + `360dip` flyout, Taskbar badge & Jump List, Windows App SDK interactive notifications & Presence.
   - Slingshot floating side-chat, hands-free voice loop + echo-suppressed TTS, Quick Question HUD, fail-closed Window Capture, and `hypergravity-hands.exe` (both UIA/WGC automation mode with UIPI notice and `--screen` DXGI + Media Foundation owner screen streaming gated by Windows Hello).
4. **P3 (Autonomous Workflows, Polish & Ecosystem)**:
   - Declarative Rules UI/editor/suggestions, Night Shift + `PowerProbe` Windows battery/thermal/idle/sleep gates + Morning Report, Tools (MCP stdio/HTTP/OAuth, Skills, External MCP server), all external CLI agents + multi-account + ACP + custom endpoints + Moving In imports, 11-language localization, `hyg.exe` PATH installer, and staged self-updater with rollback.

### 11.3 Visual Reference Index (`docs/look/`)

All 142 macOS, desktop parity, and iPhone synthetic screenshots (rendered December 28, 2026 with zero personal data) are indexed in [docs/look/README.md](look/README.md):

- **Start, Onboarding, Pairing & Windows**: [home.png](look/pages/home.png), [empty.png](look/pages/empty.png), [codex.png](look/pages/codex.png), [signed-out.png](look/pages/signed-out.png), [oversize.png](look/pages/oversize.png), [cloud-several.png](look/pages/cloud-several.png), [welcome.png](look/pages/welcome.png), [permissions-some.png](look/pages/permissions-some.png), [scan.png](look/pages/scan.png), [pair.png](look/pages/pair.png), [paired.png](look/pages/paired.png), [about-window.png](look/pages/about-window.png), [separate-session.png](look/pages/separate-session.png).
- **Conversation, Popovers & Agents**: [conversation.png](look/pages/conversation.png), [working.png](look/pages/working.png), [steering.png](look/pages/steering.png), [answer.png](look/pages/answer.png), [asking.png](look/pages/asking.png), [suggestion.png](look/pages/suggestion.png), [handover.png](look/pages/handover.png), [snippets.png](look/pages/snippets.png), [failed.png](look/pages/failed.png), [limit.png](look/pages/limit.png), [lost.png](look/pages/lost.png), [agents.png](look/pages/agents.png), [split.png](look/pages/split.png), [race.png](look/pages/race.png), [model-chooser-full.png](look/pages/model-chooser-full.png), [borrowed.png](look/pages/borrowed.png), [mode-popover.png](look/pages/mode-popover.png), [why-line-popover.png](look/pages/why-line-popover.png), [import-sheet.png](look/pages/import-sheet.png), [guest.png](look/pages/guest.png).
- **Side Panels, Code Review, Files, Preview & Terminal**: [scale.png](look/pages/scale.png), [side-changes-split.png](look/pages/side-changes-split.png), [changes.png](look/pages/changes.png), [checks.png](look/pages/checks.png), [side-pr.png](look/pages/side-pr.png), [pull-request.png](look/pages/pull-request.png), [side-main.png](look/pages/side-main.png), [side-clash.png](look/pages/side-clash.png), [files.png](look/pages/files.png), [editor.png](look/pages/editor.png), [side-env.png](look/pages/side-env.png), [preview.png](look/pages/preview.png), [drawer.png](look/pages/drawer.png), [side-race.png](look/pages/side-race.png), [side-computer-list.png](look/pages/side-computer-list.png), [side-computer-approval.png](look/pages/side-computer-approval.png).
- **Projects, Rules, Night Shift, Week & Decisions**: [project-overview.png](look/pages/project-overview.png), [project-checkpoints.png](look/pages/project-checkpoints.png), [project-merge-queue.png](look/pages/project-merge-queue.png), [space.png](look/pages/space.png), [rules-list.png](look/pages/rules-list.png), [rule-editor.png](look/pages/rule-editor.png), [night-shift.png](look/pages/night-shift.png), [week-digest.png](look/pages/week-digest.png), [decisions-queue.png](look/pages/decisions-queue.png).
- **This Computer, PC Hardware / VRAM, Models & Tools**: [this-mac-overview.png](look/pages/this-mac-overview.png), [this-pc-hardware.png](look/pages/this-pc-hardware.png), [models.png](look/pages/models.png), [model-detail.png](look/pages/model-detail.png), [get-model.png](look/pages/get-model.png), [tools-overview.png](look/pages/tools-overview.png), [tool-server-detail.png](look/pages/tool-server-detail.png), [skill-detail.png](look/pages/skill-detail.png).
- **Menu Bar / System Tray, Slingshot, Quick Question & Overlays**: [menu-bar-panel.png](look/menubar/menu-bar-panel.png), [menu-bar-intro.png](look/menubar/menu-bar-intro.png), [menu-bar-icon-idle.png](look/menubar/menu-bar-icon-idle.png), [menu-bar-icon-waiting.png](look/menubar/menu-bar-icon-waiting.png), [slingshot/ready.png](look/slingshot/ready.png), [listening.png](look/slingshot/listening.png), [thinking.png](look/slingshot/thinking.png), [working.png](look/slingshot/working.png), [answer.png](look/slingshot/answer.png), [approval.png](look/slingshot/approval.png), [permission.png](look/slingshot/permission.png), [error.png](look/slingshot/error.png), [quick-question.png](look/pages/quick-question.png), [search-panel.png](look/pages/search-panel.png), [finder-files.png](look/pages/finder-files.png), [finder-words.png](look/pages/finder-words.png).
- **All 14 Settings Tabs**: [general.png](look/settings/general.png), [permissions.png](look/settings/permissions.png), [computer.png](look/settings/computer.png), [voice.png](look/settings/voice.png), [colors.png](look/settings/colors.png), [limits.png](look/settings/limits.png), [places.png](look/settings/places.png), [this-mac.png](look/settings/this-mac.png), [models.png](look/settings/models.png), [agents.png](look/settings/agents.png), [connection.png](look/settings/connection.png), [language.png](look/settings/language.png), [keyboard.png](look/settings/keyboard.png), [trackers.png](look/settings/trackers.png) (plus [settings-general.png](look/pages/settings-general.png), [colors.png](look/pages/colors.png), [icons.png](look/pages/icons.png), [voices-ready.png](look/pages/voices-ready.png), [keyboard.png](look/pages/keyboard.png), [computers-add.png](look/pages/computers-add.png), [login.png](look/pages/login.png)).
- **Confirmation Sheets, BlackHole & App Icons**: [merge.png](look/pages/merge.png), [discard.png](look/pages/discard.png), [delete.png](look/pages/delete.png), [restore.png](look/pages/restore.png), [access.png](look/pages/access.png), [night.png](look/pages/night.png), [install.png](look/pages/install.png), [undo.png](look/pages/undo.png); [hole/moving.png](look/hole/moving.png), [rest-1.png](look/hole/rest-1.png) through [rest-3.png](look/hole/rest-3.png), [hole/phone.png](look/hole/phone.png); [icon/AppIcon.png](look/icon/AppIcon.png), [AppIconLens.png](look/icon/AppIconLens.png), [AppIconWaves.png](look/icon/AppIconWaves.png).
- **iPhone Reference**: [docs/look/phone/](look/phone/main.png) (`main`, `new`, `first-new`, `chat`, `chat-thinks`, `chat-picture`, `changes`, `checks`, `files`, `project`, `queue`, `rules`, `getmodel`, `settings`).
