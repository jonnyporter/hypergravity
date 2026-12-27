# Step 8 contract: moving in, languages, keys, and trackers

Contract for the final part of step 8 in [the design notes](../contracts.md). Covers continuing past conversations from Claude Code, Codex, Pi, and T3 Code, localizing the apps and helper into the eleven T3 Code languages, conditional custom key commands, and pluggable issue and pull request adapters.

## 1. What it is for

This part lets people bring existing work from other AI coding tools into Hypergravity, read the app in their own language, rebind every command in the `⌘K` list with a view condition, and connect projects to GitLab, Linear, Jira, Bitbucket, or Azure DevOps without sharing a password. Nothing is scanned outside Hypergravity until the person asks, external transcripts are only read and redacted before display or storage, and every tracker plugs in as one small adapter file with its own test file. Together these remove the remaining switching costs for moving daily work into Hypergravity.

What a person can do here that they cannot do today:
- Click `Continue from another tool` to scan local Claude Code, Codex, Pi, and readable T3 Code histories on this Mac, search 5,000 conversations quickly, and resume natively (`claude --resume`, Codex `thread/resume`) with a stored summary fallback on `SessionGone` or in a separate copy.
- Read Mac, iPhone, and `hyg` text in their device language (eleven target locales) with live switching, proper plurals, per-subscriber WebSocket and push rendering, and English fallback when a string is missing.
- Open `⌘K` to run or rebind any `AppCommand` with a condition (`everywhere`, `composer`, `changes`, `files`, `checks`, `list`), get instant clash and macOS-reserved warnings, reset defaults in one click, copy `~/.hypergravity/keybindings.json` to another Mac, and inspect bindings via `hyg keys`.
- Bring in issues and open pull requests across GitLab, Linear, Jira, Bitbucket, and Azure DevOps using official CLIs, OAuth PKCE, or Keychain-stored scoped tokens, without Hypergravity ever seeing a password.

## 2. What one sees

No new top-level place is added (Rule 1). Past conversations open as a sheet from `StartView` (`Continue from another tool`) or `SearchPanel` (`⌘K`); `Language`, `Keyboard`, and `Trackers` sit inside `SettingsView` on Mac and `ConnectionScreen` (plus `ImportScreen` from `HomeScreen` / `MacScreen`) on iPhone. The look stays near black (`HG.background`), `Newsreader` serif (`TypeStyle.brand`) only for `Hypergravity`, `Geist` and `Geist Mono` everywhere else, one filled `HG.accent` button per screen, thin `Rule()` lines, no cards, no decorative icons, no badges, and no emoji.

### Mac (window 1,100 pt wide: 270 pt `Sidebar`, 830 pt sheet / settings pane)

```text
+--------------------------+-------------------------------------------------------------------+
| Hypergravity         (+) | < Back   Continue from another tool                Scan again     |
|                          |-------------------------------------------------------------------|
| (O) This Mac             | Search 1,482 conversations                        All sources v   |
|     Qwen3 14B            |-------------------------------------------------------------------|
|     15.4 of 36 GB free   | Read-only. External passwords and settings are never opened.      |
|                          |                                                                   |
| Needs you                | harbor-api                                             342 items  |
| * Rate limits      2:14p | ----------------------------------------------------------------- |
|   2 of 34 checks failed  | (*) Fix retry backoff on 429                 Dec 24   48 msgs   |
|                          |     Claude Code, native resume                                    |
| Ready                    | ( ) Add cursor pagination                    Dec 21   19 msgs   |
| o Billing export   1:05p |     Codex, native resume                                          |
|   12 checks passed       | ( ) Notes on webhook retries                 Dec 18   12 msgs   |
|                          |     Pi, starts with summary and file link                       |
| Working                  | ( ) Debug OAuth redirect                     Dec 12   27 msgs   |
| ~ Docs refresh     0:38  |     T3 Code, starts with summary and file link                    |
|   Writing index.md       |                                                                   |
|                          | fieldnotes                                              89 items  |
| Done                     | ----------------------------------------------------------------- |
| v Fix typo         Dec   | ( ) Clean up date parser                     Dec 19   14 msgs   |
|   All 8 lines in main    |     Claude Code, already in Hypergravity                          |
|                          | ----------------------------------------------------------------- |
|                          | Selected: Fix retry backoff on 429 (48 msgs, Claude Code)         |
|                          | Opens in ~/Developer/harbor-api using claude --resume.            |
| Search      Phone paired | Clear index                                  [ Continue session ] |
+--------------------------+-------------------------------------------------------------------+

SettingsView (780 x 560 pt): General | Agents | Models | Colors | Connection | Language | Keyboard | Trackers
  Keyboard:  Filter commands | Reset all shortcuts | Export | Import | file: ~/.hypergravity/keybindings.json
             Changes   Show or hide changes   ⌥⌘1   everywhere   Change   Reset
             Send      Send message           Return in message box   Change
  Language:  System default (English) | English, Deutsch, 日本語, 简体中文, Español, …
             Changes apply at once on this Mac. Replies follow each device language.
  Trackers:  GitLab (glab signed in), Linear (MCP, Sign in), Jira (API key), Bitbucket, Azure DevOps
```

### iPhone (393 pt wide)

```text
+---------------------------------------+   +---------------------------------------+
| <  Continue from another tool         |   | <  Connection                         |
|---------------------------------------|   |---------------------------------------|
| Search 1,482 conversations            |   | [ existing routes and pairing rows ]  |
|---------------------------------------|   |                                       |
| Scanned on your Mac. Secrets removed. |   | Preferences                           |
|                                       |   | Colors                             >  |
| harbor-api                            |   |   Accent, black hole, changed lines   |
| ------------------------------------- |   | Language                           >  |
| (*) Fix retry backoff on 429          |   |   English (System default)            |
|     Claude Code, Dec 24, 48 msgs      |   | Trackers                           >  |
| ( ) Add cursor pagination             |   |   GitLab ready, Linear not signed in  |
|     Codex, Dec 21, 19 msgs            |   | Past conversations                 >  |
| ( ) Notes on webhook retries          |   |   1,482 found on your Mac             |
|     Pi, Dec 18, 12 msgs, summary only |   | Support Hypergravity               >  |
| ------------------------------------- |   |                                       |
| fieldnotes                            |   | ------------------------------------- |
| ------------------------------------- |   |            Unpair your Mac            |
| ( ) Clean up date parser              |   +---------------------------------------+
|     Already in Hypergravity           |
| ------------------------------------- |
| [         Continue session          ] |
+---------------------------------------+
```

### Parts from top to bottom

| Surface and part | Shows | Source (route and field) | `shared/Design` / existing view |
| --- | --- | --- | --- |
| Entry link (`StartView`, `SearchPanel`, `HomeScreen`, `ConnectionScreen`) | `Continue from another tool` (quiet link, or count after scan) | `GET /api/imports` (`total`, `scanned_at`) | `MacQuietStyle` / `LinkRowLabel`, `Rule()` |
| Import bar and search | Back, title, `Scan again` (Mac only), search box, source filter | `GET /api/imports?q=&source=&offset=&limit=50` | `TopBar` / `ScreenHead`, plain `TextField`, `MacChoiceRow`, `Rule()` |
| Import privacy note | Distinguishes unopened tool credentials from in-memory `.env` redaction | Static (`Copy.MovingIn.importNote`) | `TypeStyle.macNote` / `.label`, `HG.muted` |
| Import project groups | Project name + count; rows with `ChoiceMark`, title, date, length, source, resume mode or `Already in Hypergravity` | `groups[].project`, `items[]` (`id`, `source`, `title`, `updated_at`, `message_count`, `resume_kind`, `existing_session_id`, `summary`) | `MacLabel` / `SectionLabel`, `ChoiceMark`, `RowText` / `MacRowText`, `Rule()` |
| Import footer | Selected summary, resume line, quiet `Clear index` (Mac), filled `Continue session` (or `Open session`) | `POST /api/imports/{id}/continue` | `MacPillStyle(isFilled: true)` / `PillButtonStyle(.filled)`, `MacQuietStyle` |
| `⌘K` palette (`SearchPanel.swift`) | Sessions plus matching `AppCommand` rows with active shortcut + condition | `AppCommand.allCases`, `KeymapStore` | `SearchPanel`, `SessionRow`, `TypeStyle.macMonoSmall`, `Rule()` |
| `KeyboardPage` (`SettingsView.swift`) | Filter, `Reset all shortcuts`, `Export`, `Import`, portable path, grouped rows with shortcut, `KeyContext`, `Change`, `Reset` | `KeymapStore` + `~/.hypergravity/keybindings.json` | `PageScroll`, `MacLabel`, `KeyRecorder`, `MacChoiceRow`, `MacPillStyle`, `Rule()` |
| `Language` (`SettingsPage.language`, `LanguageScreen`) | `System default` plus supported locales in native names, live redraw | `AppLanguage` (App Group on iOS), `Accept-Language`, `set_locale` | `PageScroll`, `ChoiceRow` / `MacChoiceRow`, `Rule()` |
| `Trackers` (`SettingsPage.trackers`, `TrackersScreen`) | One row per adapter: name, capabilities, sign-in state, project binding, `Sign in` / `Copy command` / `Save key` | `GET /api/hosts`, `GET /api/project` (`host_*`, `tracker_*`) | `PageScroll`, `MacRowText` / `RowText`, `MacPillStyle(isFilled: false)`, `Rule()` |

## 3. Every state

| State | What is shown | Button |
| --- | --- | --- |
| Nothing there yet | Imports: `Nothing scanned yet. Hypergravity only looks in other tools when you ask.` Trackers: `No trackers connected.` Keyboard: all defaults listed, no custom rows. | `Scan this Mac` (Mac filled), `Sign in` (outlined) |
| Still looking | Imports: `Scanning Claude Code, Codex, Pi, and T3 Code` with `TurningArc`, progressive count, never blocks sidebar or launch. Trackers: `Checking sign-in status`. | `Cancel` (quiet) |
| Helper not reachable | Mac: `HelperNotice` in sheet; iPhone: `OutOfReach` with cached read-only imports/trackers dimmed; `Language` and `Keyboard` still work locally. | `Try again` (filled) |
| One | Single import row selected with honest resume line; single tracker row with capability text; single custom keybinding highlighted with `Reset`. | `Continue session` (filled) |
| Many (200 or 5,000) | Imports paginate 50 per request in `LazyVStack` with FTS5 search (`< 30 ms` at 5,000 items); `⌘K` caps command hits at 8; `KeyboardPage` filters live. | `Show more` (quiet), `Continue session` (filled) |
| An error | Inline `ProblemLine` / `NoticeLine` in `HG.bad` naming the source/file, confirming external files stayed untouched, and next step. | `Try again`, `Replace` (on key clash only), or `Dismiss` |
| Very long name | Titles truncate tail at 1 line in rows (`.help` on Mac) and wrap up to 3 lines in selection footer; paths use `.truncationMode(.middle)`; German buttons wrap up to 2 lines without ellipsis. | Same label, no fixed width |
| Large text | Rows expand vertically with no fixed heights; `ButtonPair` stacks on `typeSize.isAccessibilitySize`; `KeyboardPage` stacks shortcut and condition below command; iPhone `ScreenPage` scrolls footer. | Same buttons, 44 pt min height on iOS |
| Phone off same network | Reads already-scanned redacted import list and tracker status over relay; `Scan this Mac`, `Clear index`, local keymap edits, CLI sign-ins, and Keychain token entry show `Do this on your Mac.`; `Language` updates live on the phone. | `Continue session` (indexed items only) |

## 4. What each tap, click and key does

Nothing scans external tool folders, starts a session, modifies a keymap, signs in, posts to a tracker, or writes a file without explicit person action.

| Action | Trigger | While under way | On failure |
| --- | --- | --- | --- |
| Scan external tools | Click `Scan this Mac` / `Scan again` (`hyg import --scan`) | `POST /api/imports/scan` (`require_this_mac`); allowlisted read-only scan, FTS5 upsert, per-source counts | Failed source records plain error; others complete; external files untouched |
| Continue conversation | Select row, click `Continue session` (`hyg import --continue ID`) | `POST /api/imports/{id}/continue`; checks `imported_from` uniqueness first, stores scrubbed summary + link even for `native` resume (used on `SessionGone` or copy mode) | 404 if file removed offers `Start with summary` when cached; never duplicates |
| Clear import index | Click `Clear index`, confirm | `DELETE /api/imports/index` (`require_this_mac`); clears SQLite rows only, leaves external files and existing sessions alone | Keeps list, shows `ProblemLine` |
| Search / run in `⌘K` | Press `⌘K`, type, `↑`/`↓`, `Return` | Matches sessions (FTS5) and `AppCommand` rows; `Return` opens session or calls `Desk.shared.perform(command)` | Disabled command stays dimmed with reason |
| Rebind command | Click `Change`, pick `KeyContext`, press keys | `KeymapValidator` checks `SystemKeys`, editing keys, non-printing rules, and overlapping `KeyContext` immediately | Reserved key blocked; clash offers `Replace` or `Cancel`; old binding stays |
| Reset shortcuts | Click row `Reset`, or `Reset all shortcuts`, confirm | Writes `~/.hypergravity/keybindings.json` atomically (`0600`), updates `MainMenu` and `Commands` at once | Keeps previous file, shows error |
| Export / Import keymap | Click `Export` / `Import` (`NSSavePanel` / `NSOpenPanel`) | Export writes copy; Import validates schema, reserved keys, and clashes before replacing | Invalid file rejected with detail; old file unchanged |
| Change language | Pick locale in `Language` | Saves `"AppLanguage"` (App Group on iOS, standard `UserDefaults` on Mac), updates observable `AppLanguage` (instant redraw), sends `Accept-Language`, WS `set_locale`, and `PUT /api/devices/me/push` `locale` | Missing key falls back silently to English |
| Sign in / bind tracker | Click `Sign in`, `Copy command`, or `Save key` | CLI hosts watch login; MCP hosts run `mcp_oauth.py` (`t5-4`); token hosts store in `KeychainStore(service="net.oovra.hypergravity.hosts")` (`no-store`) and merge into global `Values` | Scrubbed reason shown; origin change wipes stored token/OAuth state |
| Link issue / PR URL | Click `Start session` on issue, `Open pull request`, or `Link PR to issue` | Issue imports append source to `tainted_by` (`t5-2b`/`t5-2c`); pure trackers delegate PR creation to `Project.host_kind` and post PR URL back only on explicit `POST .../link-pr` tap | 401/403 prompts re-auth; nothing posted without explicit tap |

Tap check against [the design notes](../contracts.md): see what needs me (0), know whether it works (0), say yes/no (1), find older work (1 tap `⌘K` + word), change a key (2 taps in Settings or via `⌘K`), continue an imported session (2 taps after scan).

## 5. Data

### Existing code and routes reused
- `agents/claude_code.py:167` (`--resume <ref>`), `agents/codex.py:186-187` (`thread/resume` with `threadId` and `excludeTurns: True`), `agents/run.py:67-74` (`SessionGone` fallback), `agents/keychain.py:16` (`KeychainStore`), `mcp_oauth.py:233-271` (RFC 9728 PKCE), `files/hiding.py` (`without_secrets`, `Values`), `files/net.py:42` (`set_global_values`), `files/where.py:25,54-64` (`files_with_keys`), `search.py` (`l2-4`), `hosts/` (`s4-4`), `work_keeper.py:841-863`, `agent.py:354-419` (`SessionBroadcaster`), `work.py:252-262`, `test_work.py:358-371`, `MacChannel.swift:460`, `channel.py:249-251`, `hyg/mac.py:48`, `ios/project.yml:78-150`, `tests/Package.swift:12`, `AppCommand.swift:120-121,136`, `MainMenu.swift:194`, `config.py` (`_write_private_file`, `HYPERGRAVITY_CONFIG`), `local_api.py` (`require_this_mac`).

### Importing old conversations (read-only allowlist)

Zero scanning runs at launch, startup, or `GET /api/sessions`. Only `POST /api/imports/scan` (`require_this_mac`) opens files, checking `os.lstat` (refusing symlinks) and `os.O_RDONLY | os.O_NOFOLLOW`, with `realpath` verified inside the allowlisted subdirectory.

| Source | Exact files read (allowlist) | Never opened or `stat`-ed | Continue behavior |
| --- | --- | --- | --- |
| Claude Code | `~/.claude/projects/<encoded-cwd>/<uuid>.jsonl` | `settings.json`, `settings.local.json`, `.credentials.json`, `~/.claude.json`, `history.jsonl`, `CLAUDE.md`, `statsig/`, `todos/`, `ide/`, `plugins/` | Native: `claude --resume <uuid>` when running in the matching project folder (never in a separate copy where `copy_of` is set); summary + link otherwise or on `SessionGone` |
| Codex | `~/.codex/sessions/YYYY/MM/DD/rollout-*.jsonl`, `~/.codex/archived_sessions/rollout-*.jsonl` | `auth.json`, `config.toml`, `credentials*`, `history.jsonl`, `log/`, `internal_storage*` | Native: `thread/resume` (`codex.py:186`; `excludeTurns: True` shows a quiet note until first reply); summary + link on `SessionGone` |
| Pi | `~/.pi/agent/sessions/<encoded-cwd>/*.jsonl` | `auth.json`, `settings.json`, `models.json`, any non-`.jsonl` file | Summary + file link (no native Pi driver in `agents/adapters.py` today) |
| T3 Code | Readable unencrypted SQLite DB only (`~/.t3/userdata/state.sqlite` or `~/Library/Application Support/T3 Code/` DB), verified thread/message tables | `Cookies`, `Local Storage`, `Preferences`, auth/token/account/settings tables, encrypted stores | Guarded with `lstat` (refuses symlinks) then opened via URI `?mode=ro` (no `immutable=1`, checking existing `-wal` sidecar); skips cleanly if locked or unrecognized |

- **Secret scrubbing before storage and at query time**: Never call `Nets.out_of` with an unknown `session_id` (returns unchanged per `net.py:216-225`). Build and cache one `Values` map per existing project root (merged with `_GLOBAL_VALUES` from MCP and tracker secrets) and run `without_secrets` + that `Values` map before writing SQLite/FTS5 and again on returned snippets at query time so rotated `.env` secrets stop showing immediately. Guard `files_with_keys(root)` (`where.py:54-64`): skip `~/Desktop`, `~/Documents`, `~/Downloads`, and unmounted/silent `/Volumes/*` paths, enforce a 1.5 s per-project timeout, and cap non-Git scans instead of walking 50,000 files.
- **No doubles and safe `SessionGone` fallback**: `imported_conversations` enforces `UNIQUE(source, source_id)` with `(source_mtime_ns, source_size)` incremental rescanning. `sessions` gets `imported_from TEXT` (unique partial index `WHERE imported_from IS NOT NULL AND deleted_at IS NULL`), `imported_summary TEXT`, and `imported_source_path TEXT`. Even when `resume_kind == "native"`, `continue` persists the scrubbed extractive summary (first prompt, last turns, mentioned files, max 1,200 chars) and `file://` source link; `agents/run.py` injects it on `SessionGone` when `catching_up(before, None)` is empty.
- **Fast search (5,000 items)**: Dedicated FTS5 table `import_search(import_id UNINDEXED, project, title, excerpt, tokenize='unicode61 remove_diacritics 2')`, prefix queries (`"word"*`), `LIMIT 50`, under 30 ms at 5,000 conversations. Raw tool outputs are never indexed.

### Languages (eleven locales, live switching)

- **Target 11 locales (decided)**: `en` (source), `de`, `es`, `fr`, `ja`, `ko`, `pl`, `pt-BR`, `ru`, `sv`, `zh` (simplified). Wave 1 (`i8-2e`): `de`, `es`, `fr`, `ja`, `zh`. Wave 2 (`i8-2f`): `ko`, `pl`, `pt-BR`, `ru`, `sv`.
- **Order**: the pieces that make `shared/Design/Copy.swift`, `NotificationCopy.swift`, `GlanceCopy.swift`, `Words.swift`, `words.py`, and `work.py` translatable (`i8-2a..2g`) run after all other pieces of the ten plans (excluding the two `(needs the library)` pieces `t6-9` and `d6-5`), and nothing outside `i8-2a..2g` waits for them.
- **Swift (live switching + extension safety)**: `Copy.swift`, `NotificationCopy.swift`, `GlanceCopy.swift`, and `Words.swift` switch localized entries to **computed `static var` properties** (and `static func`), never `static let`, reading `AppLanguage.shared` (`Foundation`-only observable/versioned holder; `UserDefaults(suiteName: "group.net.oovra.hypergravity")` on iOS, and `UserDefaults(suiteName: "group.net.oovra.hypergravity.mac")` on macOS with `.standard` fallback on ad-hoc builds without the App Group entitlement, matching `ColorStore` in `g8-6`). Inject `AppLanguage` into SwiftUI environment so switching language redraws views without relaunch. Add `shared/Design/Localize.swift` (`Foundation`-only) and `shared/Resources/NotificationStrings.xcstrings` to `HypergravityNotify` and `HypergravityWidgets` in `ios/project.yml` AND to `HypergravityMacWidgets` in `mac/project.yml` and `mac/Hypergravity.xcodeproj/project.pbxproj`. Update `tests/Package.swift` to exclude `"Resources"` from `Shared` and read `.xcstrings` JSON in `SharedTests` via a lookup override in `Localize.swift`.
- **Python (lazy per-request resolution)**: `i18n.py` provides `t(key, default, **values)`, `tn(key, n, forms, **values)`, `contextvars.ContextVar` (`CURRENT_LOCALE`), stdlib CLDR plurals (all 6 categories), and UTF-8 JSON catalogs (`locales/<lang>.json`). Turn `words.py` module constants (`NOTHING_ASKED`, `ANSWERED_UNREAD`, `ANSWERED`, and others) into callables; move `work.py:252-262` (`_STOP` through `_OPEN_REQUEST`) inside `work_of`; update `test_work.py:_texts()` for callables and `locales/en.json`.
- **Transport across HTTP, `MacChannel` WS, broadcast, push, and `hyg`**:
  - `APIClient.swift` sends `Accept-Language: <active-locale>` on HTTP/direct WS. Because `MacChannel.swift:460` and `channel.py:249-251` strip headers/query strings on `"W"` frames, `SessionSocket.swift` sends `{"type": "set_locale", "locale": "<tag>"}` right after open and on language change (backward-compatible; older helpers ignore unknown events, no `"W"` wire break).
  - `SessionBroadcaster` (`agent.py:354-419`) stores `ws -> locale` (`set_locale(session_id, ws, locale)`); `on_connect` and `work_keeper.py` `tell` render `work_updated` per distinct active locale (comparing canonical `"en"` work in `live.told` so locale differences never drop or duplicate updates). `device_push.locale` renders push text per device inside `notifications.py`. `hyg/mac.py:48` sends `Accept-Language` from `HYPERGRAVITY_LANG`, `LC_ALL`, or `LANG`.
- **Fallback, German fit, tests, and review**: Missing key, empty string, or bad placeholder returns `"en"`, never a raw key. Buttons wrap up to 2 lines with no fixed width (`<= 28` chars / 4 words German); non-English `line` allows up to 78 chars (`en <= 60`). Official Apple macOS button terms apply (`Einstellungen…`, `Widerrufen`, `Beenden`, `Erlauben`, `Ablehnen`, `In den Papierkorb legen`, `Im Finder zeigen`). A first model translates with `Copy.swift` comments and `docs/voice.md` glossary; a second reviews every string. `test_i18n.py` (AST) and `LocalizationTests.swift` catch unwrapped literals, placeholder/plural mismatches, voice violations (no em dashes, no exclamation marks, no banned terms), German lengths, and raw-key leaks.

### Key commands with conditions

- **`KeyContext`**: `everywhere`, `composer`, `changes`, `files`, `checks`, `list`. Bindings clash only when contexts overlap (`everywhere` overlaps all).
- **Reserved and non-printing key rules (`SystemKeys` / `KeymapValidator`)**:
  - Always reject `⌘Q`, `⌘H`, `⌥⌘H`, `⌘W`, `⌘M`, `⌘,`, `⌃⌘F`, `⌘Tab`, `⇧⌘Tab`, `⌘Space`, `⌃Space`, `⌃⌘Space`, and unmodified printing keys in all contexts; reject `Esc` (reserved for closing panels/recorders).
  - Reject `⌘Z`, `⇧⌘Z`, `⌘X`, `⌘C`, `⌘V`, `⌘A` in `everywhere`, `composer`, and `files`; flag fixed `MainMenu.swift` clashes (`⌘F`, `⌥⌘F`, `⌘G`, `⇧⌘G`, `⌘E`, `⌥⌘0`, `⌘1` to `⌘9`).
  - Bare `Return`: allowed only in `composer` (`send` default), `list`, and `checks`. Bare `Delete`: allowed only in `list`. Bare arrow keys: allowed only in `list` and `checks`.
- **Shared defaults manifest**: `shared/Resources/default-keybindings.json` mirrors the single clash-free key table owned by `terminal.md` (`t6`) section 4 (`AppCommand` ID, key, modifiers, `when`). `KeybindingsTests.swift` asserts parity with `AppCommand.allCases`, and `keys_api.py` reads the same file (zero drift).
- **Portable file and dispatch**: `~/.hypergravity/keybindings.json` (`0600`, atomic rename, honors `HYPERGRAVITY_CONFIG`) stores overrides only (`"key": null` unbinds). `MainMenu.menuKey` (`MainMenu.swift:194`) drops `self == .send ? "" : "\r"` and omits the menu `keyEquivalent` whenever a binding is scoped (`when != .everywhere`) or uses bare `Return`/`Delete`/arrows; scoped bindings dispatch via local `NSEvent` monitor gated by `WindowModel.activeKeyContext`. `SearchPanel.swift` (`⌘K`) searches `AppCommand.allCases` alongside sessions. `hyg keys` calls `GET /api/keys` (`--custom`, `--check`, `--json`).

### Trackers (one file + one test per adapter)

- **Plugin registry (`hosts/__init__.py`)**: `pkgutil.iter_modules` discovers modules exposing `ADAPTER: HostAdapter` (`id`, `name`, `priority`, `supports_issues`, `supports_pull_requests`, `auth_kind`, `matches_remote(url)`). Adding a tracker means adding `hosts/<name>.py` and `server/tests/test_host_<name>.py`, nothing else.
- **Coexisting Git host and tracker on `Project`**: Keep `host_kind`, `host_account`, and optional `host_url` for Git PRs, and add separate tracker fields: `tracker_kind: str | None = None`, `tracker_project: str | None = None` (Linear team, Jira project key, Azure DevOps org/project), `tracker_url: str | None = None`, and `tracker_account: str | None = None`. Validate in `PATCH /api/project` (`require_this_mac` for URL changes; origin change wipes stored tracker token and OAuth state).
- **Order and auth**: (1) **GitLab** (`s4-4` hardening, `glab auth login`); (2) **Linear** (official MCP `https://mcp.linear.app/mcp`, RFC 9728 PKCE via `mcp_oauth.py`); (3) **Jira** (Atlassian MCP if RFC 9728 compliant, else write-only scoped Keychain token, ADF stripped); (4) **Bitbucket** (Cloud REST v2, scoped Keychain token); (5) **Azure DevOps** (`az login` or scoped Keychain token, REST v7.1). Non-MCP OAuth 2.0 (without mandatory RFC 9728 required by `mcp_oauth.py:233-271`) waits on a dedicated helper (see Part 8).
- **Isolated Keychain + global redaction**: Instantiate `KeychainStore(service="net.oovra.hypergravity.hosts")` (separate from `keychain.py:16`'s `.endpoints` service). Reuse `r7-2b`'s `set_global_source(name, values)` in `files/net.py` with source `"hosts_trackers"` so MCP secrets (`t5-1c`), rule webhook secrets (`r7-2b`), and tracker tokens all feed `Nets` without overwriting each other; scrub `POST /api/hosts/{id}/token` replies and adapter stderr/errors directly.
- **Issues and PR links**: `GET`/`POST`/`PATCH /api/project/issues` gain optional `tracker: str | None = None` (query param on `GET`, body field on `POST`/`PATCH`, defaulting to `tracker_kind`, else `host_kind`). Pure trackers link issues (`LIN-42`, `PAY-108`) and delegate PR opening to `Project.host_kind`; `POST /api/project/issues/{number}/link-pr` posts the PR URL back only after an explicit tap. All fetched text strips HTML/ADF/invisible chars, scrubs secrets, and appends source to `tainted_by` (`t5-2b`/`t5-2c`).

### New and extended helper routes

All routes declare `allow(scope)` using `p8-1`'s `rights.py` (`verify_route_scopes(app)` fails closed).

| Route | Scope | Purpose | Older helper |
| --- | --- | --- | --- |
| `GET /api/imports?q=&source=&offset=&limit=50` | `look` | Cached redacted index grouped by project (`total`, `scanned_at`, `sources`, `groups[]`) | `404`: hide entry link |
| `POST /api/imports/scan` | `mac_only` | Read-only allowlisted scan, per-project `Values` scrub, FTS5 upsert | `404`/`403`: Mac-only note |
| `POST /api/imports/{id}/continue` | `all` | Idempotent create/return session; always stores scrubbed summary + link | `404`: show update note |
| `DELETE /api/imports/index` | `mac_only` | Clears cached index only (external files untouched) | `404`/`403`: Mac-only note |
| `GET /api/keys`, `PUT /api/keys` | `GET`: `look`; `PUT`: `mac_only` | Reads merged defaults + overrides + clashes; atomically writes `~/.hypergravity/keybindings.json` | `404`: `hyg keys` reads file |
| `GET /api/hosts`, `POST /api/hosts/{id}/sign-in`, `DELETE /api/hosts/{id}/sign-in`, `POST /api/hosts/{id}/token` | `GET`: `look`; writes: `mac_only` (`no-store`) | Lists plugins and status; RFC 9728 OAuth or `hosts` Keychain token (never echoed) | `404`: `s4` hosts only |
| `GET`/`POST`/`PATCH /api/project/issues` (`tracker`), `POST /api/project/issues/{number}/link-pr` | `GET`: `look`; writes: `all` | Selects tracker vs Git host for issues; links PR URL back explicitly | `404`: Git host only |
| `PUT /api/devices/me/push` (`locale`), WS `set_locale` | `answer` / WS | Renders push notifications and WS `work_updated` in each device locale | Ignored safely |

```json
// GET /api/imports?q=retry&limit=50
{"total": 1482, "scanned_at": "2026-12-26T02:10:00Z", "is_scanning": false,
 "sources": [{"id": "claude", "count": 910, "error": null}, {"id": "t3code", "count": 0, "error": "Couldn’t read T3 Code’s local store on this Mac."}],
 "groups": [{"project": "/Users/sam/Developer/harbor-api", "name": "harbor-api", "items": [
   {"id": "imp_7f3a1c", "source": "claude", "source_id": "9a1c-...", "title": "Fix retry backoff on 429",
    "updated_at": "2026-12-24T19:02:00Z", "message_count": 48, "resume_kind": "native",
    "summary": "Debugged 429 retry loop in client.py.", "existing_session_id": null, "source_path": "/Users/sam/.claude/projects/-Users-sam-Developer-harbor-api/9a1c.jsonl"}]}]}

// ~/.hypergravity/keybindings.json (overrides default ⌥⌘1 for changes and adds ⌃Return for send in composer)
{"version": 1, "bindings": [
  {"command": "changes", "key": "d", "modifiers": ["command", "option"], "when": "everywhere"},
  {"command": "send", "key": "return", "modifiers": ["control"], "when": "composer"}]}
```

## 6. Words (drafts)

Follows [voice.md](../voice.md): US English, sentence case, curly apostrophes and quotes, no em dashes, no exclamation marks, no banned terms, periods on notes and errors only. Placed in `shared/Design/Copy.swift` (`Copy.MovingIn`, computed `static var`) and `server/hypergravity_server/words.py` via `tr`/`trPlural` and `t`/`tn`.

| Place | Draft text |
| --- | --- |
| Import link / heading | `Continue from another tool` |
| Import privacy note | `External passwords, keys, and settings aren’t opened. Project .env values are read only in memory to hide matching secrets.` |
| Import empty / scan button | `Nothing scanned yet. Hypergravity only looks in other tools when you ask.` / `Scan this Mac` |
| Import scanning / rescan | `Scanning Claude Code, Codex, Pi, and T3 Code` / `Scan again` |
| Import resume labels | `Native resume` / `Starts with summary and file link` / `Already in Hypergravity` |
| Import footer note (native / copy) | `Opens in {folder} using {command}.` / `Opens a copy with a redacted summary and file link.` |
| Import footer note (summary / Codex) | `Starts a new session with a redacted summary and link to the original file.` / `Earlier turns stay in Codex until your next reply.` |
| Import buttons | `Continue session` / `Open session` / `Clear index` |
| Import clear confirm | `Clear imported conversation list?` / `Removes cached entries from Hypergravity only. Original tool files and existing sessions stay unchanged.` / `Clear index` |
| Import T3 Code error / Mac-only | `Couldn’t read T3 Code’s local store on this Mac. Other tools were still scanned.` / `Do this on your Mac.` |
| Language settings title / row / note | `Language` / `System default` / `Changes apply at once on this Mac. Replies from your Mac follow each device language.` |
| Keyboard controls | `Filter commands` / `Reset all shortcuts` / `Export` / `Import` / `Change` / `Reset` |
| Keyboard reset confirm | `Reset all shortcuts to defaults?` / `Clears custom bindings in keybindings.json. You can export a copy first.` / `Reset` |
| Keyboard contexts | `Everywhere` / `In message box` / `In Changes` / `In Files` / `In Checks` / `In session list` |
| Keyboard errors / replace | `{keys} belongs to macOS and can’t be changed.` / `{keys} is used for editing text in this view.` / `Already used by {command} ({context}).` / `Replace` |
| Keyboard modifier / file errors | `Add Command, Option, or Control so this doesn’t block typing.` / `Couldn’t load keybindings.json. Previous shortcuts stay active.` |
| Trackers heading / empty / link PR | `Trackers` / `No trackers connected.` / `Link pull request to issue` |
| Trackers capabilities / Bitbucket | `Issues and pull requests` / `Issues only, pull requests use your Git host` / `Issues aren’t enabled on this Bitbucket repository.` |
| Trackers auth note | `Signs in with the maker’s tool, OAuth, or a scoped key saved in Keychain. Hypergravity never sees your password.` |
| `hyg` help lines (<= 80 cols) | `hyg import           list or continue past tool conversations` / `hyg keys             show shortcuts, --custom, --check, --json` |

## 7. Pieces to build

Each piece fits in one sitting (<= 600 lines with tests). Short plan name: `i8`.

| # | Title | After | Files | Done when | Tests |
| --- | --- | --- | --- | --- | --- |
| 1a | Read-only import readers and allowlist | none | `server/hypergravity_server/imports/__init__.py` (new), `server/hypergravity_server/imports/readers.py` (new), `server/hypergravity_server/imports/t3code.py` (new), `server/tests/test_imports_readers.py` (new) | Allowlisted JSONL reads with `lstat` + `O_NOFOLLOW`; T3 Code checks `lstat` then `?mode=ro` (no `immutable=1`, WAL-aware); refuses symlink escapes and never opens auth, credential, config, or history files | `server/tests/test_imports_readers.py` |
| 1b | Import store, scrubbing, FTS5, `SessionGone`, routes | p8-1, i8-1a, l2-4 | `server/hypergravity_server/imports/store.py` (new), `server/hypergravity_server/imports/api.py` (new), `server/hypergravity_server/db.py`, `server/hypergravity_server/agents/run.py`, `server/hypergravity_server/main.py`, `server/tests/test_imports_api.py` (new) | Declares `allow(scope)` (`look` GET, `all` continue, `mac_only` scan/clear); `UNIQUE(source, source_id)` + `imported_from` prevent doubles; per-project `Values` (skipping TCC/`/Volumes/*`, 1.5 s cap) + query-time re-scrub; 5,000-item FTS5 `< 30 ms`; stores summary on `native` sessions; `run.py` injects summary on `SessionGone`; copy mode skips Claude `--resume` | `server/tests/test_imports_api.py` |
| 1c | `hyg import` and `hyg keys` | i8-1b, i8-3a | `server/hypergravity_server/hyg/imports.py` (new), `server/hypergravity_server/hyg/keys.py` (new), `server/hypergravity_server/hyg/__main__.py`, `server/hypergravity_server/hyg/words.py`, `server/tests/test_hyg_moving_in.py` (new) | Puts `hyg import` (`--scan`, `--search`, `--continue`, `--json`) in `hyg/imports.py` and `hyg keys` (`--custom`, `--check`, `--json`) in `hyg/keys.py`, one line each in `__main__.py`, with exit codes and local `keybindings.json` fallback | `server/tests/test_hyg_moving_in.py` |
| 3a | Shared key defaults, validator, and routes | p8-1 | `shared/Resources/default-keybindings.json` (new), `shared/Models/Keybindings.swift` (new), `server/hypergravity_server/keys_api.py` (new), `server/hypergravity_server/main.py`, `server/tests/test_keys_api.py` (new), `tests/Tests/SharedTests/KeybindingsTests.swift` (new) | Single defaults manifest mirroring the `terminal.md` section 4 key table; enforces reserved, editing, non-printing, and context overlap rules; atomic `~/.hypergravity/keybindings.json` (`0600`); `GET /api/keys` (`allow("look")`) and `PUT /api/keys` (`allow("mac_only")`) | `server/tests/test_keys_api.py`, `tests/Tests/SharedTests/KeybindingsTests.swift` |
| 4a | Host registry, tracker fields, `hosts` Keychain, `Nets` source, GitLab | p8-1, s4-4, s4-7, t5-2c, r7-2b | `server/hypergravity_server/hosts/__init__.py`, `server/hypergravity_server/hosts/base.py`, `server/hypergravity_server/hosts/gitlab.py`, `server/hypergravity_server/hosts/github.py`, `server/hypergravity_server/hosts/forgejo.py`, `server/hypergravity_server/projects.py`, `server/hypergravity_server/work_projects.py`, `server/hypergravity_server/work_api.py`, `server/hypergravity_server/work_requests.py`, `server/hypergravity_server/files/net.py`, `server/hypergravity_server/main.py`, `server/tests/test_host_gitlab.py` (new) | `pkgutil` `ADAPTER` registry (covering `github.py` and `forgejo.py` too); separate `host_*` and `tracker_*` fields; `KeychainStore(service="net.oovra.hypergravity.hosts")` + `r7-2b`'s `set_global_source("hosts_trackers", ...)`; origin-change wipe; `tracker` selector + `POST .../link-pr` (`allow("all")`); `/api/hosts` routes declare `allow("look")` / `allow("mac_only")`; GitLab hardened | `server/tests/test_host_gitlab.py` |
| 4b | Linear tracker adapter | i8-4a, t5-4 | `server/hypergravity_server/hosts/linear.py` (new), `server/tests/test_host_linear.py` (new) | Drop-in file + test only; Linear MCP (`https://mcp.linear.app/mcp`, RFC 9728 PKCE) issue fetch/link + explicit PR URL link-back, taint | `server/tests/test_host_linear.py` |
| 4c | Jira tracker adapter | i8-4a, w5-2 | `server/hypergravity_server/hosts/jira.py` (new), `server/tests/test_host_jira.py` (new) | Drop-in file + test only; scoped `hosts` Keychain token (or RFC 9728 Atlassian MCP if available), ADF stripping, explicit PR URL link-back, taint | `server/tests/test_host_jira.py` |
| 4d | Bitbucket tracker adapter | i8-4a, w5-2 | `server/hypergravity_server/hosts/bitbucket.py` (new), `server/tests/test_host_bitbucket.py` (new) | Drop-in file + test only; Cloud REST v2 PRs/build statuses/optional issues, scoped `hosts` Keychain token, taint | `server/tests/test_host_bitbucket.py` |
| 4e | Azure DevOps tracker adapter | i8-4a, w5-2 | `server/hypergravity_server/hosts/azure_devops.py` (new), `server/tests/test_host_azure_devops.py` (new) | Drop-in file + test only; `az` CLI or scoped `hosts` Keychain token, REST v7.1 work items and PRs/threads/policies, taint | `server/tests/test_host_azure_devops.py` |
| 5a | Shared Swift import and tracker models | i8-1b, i8-4a | `shared/Models/ImportedWork.swift` (new), `shared/Models/TrackerWork.swift` (new), `shared/Networking/MovingInCalls.swift` (new), `shared/Design/Copy.swift`, `tests/Tests/SharedTests/MovingInModelsTests.swift` (new) | Kindly decoding, 404 older-helper flags, `Copy.MovingIn` Import/Keyboard/Trackers drafts (plain `static let` before `i8-2d`), view-independent filtering/grouping/selection across 200+ items | `tests/Tests/SharedTests/MovingInModelsTests.swift` |
| 5b | Mac imports UI | i8-5a, f2-4 | `mac/Hypergravity/Views/ImportView.swift` (new), `mac/Hypergravity/Views/StartView.swift`, `mac/Hypergravity/Views/MainWindow.swift`, `mac/Hypergravity/Model/WindowModel.swift`, `mac/Tests/ImportModelTests.swift` (new) | `StartView` link opens `ImportView` sheet; progressive scan, search, source filter, resume explanation, copy-mode fallback, `Clear index` confirm. By hand: scan local tool histories and resume a conversation in the Mac window. | `mac/Tests/ImportModelTests.swift` |
| 5c | Mac `⌘K` commands and conditional keybindings UI | i8-3a, i8-5b, l2-8, f2-5 | `mac/Hypergravity/Model/AppCommand.swift`, `mac/Hypergravity/Model/KeymapStore.swift` (new), `mac/Hypergravity/App/MainMenu.swift`, `mac/Hypergravity/App/Commands.swift`, `mac/Hypergravity/Views/SearchPanel.swift`, `mac/Hypergravity/Views/SettingsView.swift`, `mac/Hypergravity/Views/MainWindow.swift`, `mac/Hypergravity/Model/WindowModel.swift`, `mac/Tests/KeybindingsModelTests.swift` (new) | Parity test against `default-keybindings.json`; generalized `MainMenu.menuKey`; `WindowModel.activeKeyContext` monitor; `SearchPanel` runs `AppCommand`; `KeyboardPage` rebind/clash/reset/export/import. By hand: rebind a scoped shortcut, test a clash warning, and run a command from `⌘K`. | `mac/Tests/KeybindingsModelTests.swift` |
| 5d | Mac `Trackers` settings | i8-5a, i8-5c | `mac/Hypergravity/Views/SettingsView.swift`, `mac/Hypergravity/Views/TrackersSettingsView.swift` (new), `mac/Tests/SettingsMovingInTests.swift` (new) | `Trackers` auth, `tracker_*` project binding, and explicit PR link-back (`Language` UI sits in `i8-2g` after all other pieces). By hand: connect a tracker with CLI or Keychain token in Mac Settings. | `mac/Tests/SettingsMovingInTests.swift` |
| 5e | iPhone UI: imports and trackers | i8-5a, f2-6 | `ios/Hypergravity/App/HypergravityApp.swift`, `ios/Hypergravity/App/Navigator.swift`, `ios/Hypergravity/App/AppState.swift`, `ios/Hypergravity/Views/ConnectionScreen.swift`, `ios/Hypergravity/Views/HomeScreen.swift`, `ios/Hypergravity/Views/ImportScreen.swift` (new), `ios/Hypergravity/Views/TrackersScreen.swift` (new) | Cached redacted imports over relay with Mac-only note on scan/clear; read-only `TrackersScreen` (`Language` UI sits in `i8-2g` after all other pieces). By hand: view cached past conversations and tracker status on an iPhone. | `tests/Tests/SharedTests/MovingInModelsTests.swift` |
| 2a | Helper i18n engine, `words.py`, `work.py` callables | t6-6a, t6-6b, t6-7, t6-8, v6-8c, v6-9, v6-10, d6-2d, d6-4b, d6-4c, m6-6b, m6-8, m6-9, r7-7, g7-7, g7-9, g7-10, a8-8a, a8-9, a8-10, g8-3, g8-5a, g8-5b, g8-7, p8-1b, p8-8, p8-9, p8-10, i8-1c, i8-4b, i8-4c, i8-4d, i8-4e, i8-5d, i8-5e | `server/hypergravity_server/i18n.py` (new), `server/hypergravity_server/words.py`, `server/hypergravity_server/work.py`, `server/hypergravity_server/locales/en.json` (new), `server/tests/test_i18n.py` (new), `server/tests/test_work.py` | Runs last (nothing outside `i8-2a..2g` waits for it); `t()`/`tn()` with `ContextVar` and stdlib CLDR plurals; `words.py` constants become callables; `work.py` builds `_STOP`..`_OPEN_REQUEST` inside `work_of`; English fallback never leaks keys; `test_work.py:_texts()` and AST test pass | `server/tests/test_i18n.py`, `server/tests/test_work.py` |
| 2b | HTTP, WS `set_locale`, broadcast, push, and `hyg` locale | i8-2a | `server/hypergravity_server/agent.py`, `server/hypergravity_server/work_keeper.py`, `server/hypergravity_server/notifications.py`, `server/hypergravity_server/db.py`, `server/hypergravity_server/main.py`, `server/hypergravity_server/hyg/mac.py`, `server/tests/test_i18n_transport.py` (new) | `Accept-Language` middleware; `SessionBroadcaster` tracks `ws -> locale` via `set_locale`; `work_keeper.tell` renders per subscriber locale (canonical `"en"` `live.told`); `device_push.locale` localizes push text; `hyg/mac.py` sends `Accept-Language` | `server/tests/test_i18n_transport.py` |
| 2c | Swift `AppLanguage`, extensions, `Package.swift`, core `Copy` | n2-5, t6-6a, t6-6b, t6-7, t6-8, v6-8c, v6-9, v6-10, d6-2d, d6-4b, d6-4c, m6-6b, m6-8, m6-9, r7-7, g7-7, g7-9, g7-10, a8-8a, a8-9, a8-10, g8-3, g8-5a, g8-5b, g8-7, p8-1b, p8-8, p8-9, p8-10, i8-1c, i8-4b, i8-4c, i8-4d, i8-4e, i8-5d, i8-5e | `shared/Design/Localize.swift` (new), `shared/Design/Copy.swift`, `shared/Design/NotificationCopy.swift`, `shared/Design/GlanceCopy.swift`, `shared/Design/Words.swift`, `shared/Networking/APIClient.swift`, `shared/Networking/SessionSocket.swift`, `shared/Resources/Localizable.xcstrings` (new), `shared/Resources/NotificationStrings.xcstrings` (new), `ios/project.yml`, `mac/project.yml`, `mac/Hypergravity.xcodeproj/project.pbxproj`, `tests/Package.swift`, `tests/Tests/SharedTests/LocalizationTests.swift` (new) | Runs last (nothing outside `i8-2a..2g` waits for it); computed `static var` backed by observable `AppLanguage` (App Group `group.net.oovra.hypergravity` on iOS, `group.net.oovra.hypergravity.mac` with `.standard` fallback on macOS); `Localize.swift` (`Foundation`-only) and `NotificationStrings.xcstrings` added to both iOS extensions AND `HypergravityMacWidgets` in `mac/project.yml`/`project.pbxproj`; `tests/Package.swift` excludes `Resources`; `Accept-Language` + `set_locale` wired | `tests/Tests/SharedTests/LocalizationTests.swift` |
| 2d | Remaining `Copy.swift` wrap (`static var`) and `Language` copy | i8-2c | `shared/Design/Copy.swift`, `shared/Resources/Localizable.xcstrings`, `tests/Tests/SharedTests/LocalizationTests.swift` | Wraps remaining `Copy` sections (incl. `Copy.MovingIn`) as computed `static var`/`func`, adds `Language` strings; scan finds zero bare UI literals or `static let` localized entries | `tests/Tests/SharedTests/LocalizationTests.swift` |
| 2e | Wave 1 translations (`de`, `es`, `fr`, `ja`, `zh`) | i8-2a, i8-2d | `server/hypergravity_server/locales/de.json` (new), `server/hypergravity_server/locales/es.json` (new), `server/hypergravity_server/locales/fr.json` (new), `server/hypergravity_server/locales/ja.json` (new), `server/hypergravity_server/locales/zh.json` (new), `shared/Resources/Localizable.xcstrings`, `shared/Resources/NotificationStrings.xcstrings` | Simplified Chinese `zh`; two-model review against `docs/voice.md` and Apple macOS terms; passes placeholder, plural, voice, and German length checks | `server/tests/test_i18n.py`, `tests/Tests/SharedTests/LocalizationTests.swift` |
| 2f | Wave 2 translations (`ko`, `pl`, `pt-BR`, `ru`, `sv`) | i8-2e | `server/hypergravity_server/locales/ko.json` (new), `server/hypergravity_server/locales/pl.json` (new), `server/hypergravity_server/locales/pt-BR.json` (new), `server/hypergravity_server/locales/ru.json` (new), `server/hypergravity_server/locales/sv.json` (new), `shared/Resources/Localizable.xcstrings`, `shared/Resources/NotificationStrings.xcstrings` | All 11 target locales complete (`en`, `de`, `es`, `fr`, `ja`, `ko`, `pl`, `pt-BR`, `ru`, `sv`, `zh`); covers Slavic plurals; passes both i18n tests | `server/tests/test_i18n.py`, `tests/Tests/SharedTests/LocalizationTests.swift` |
| 2g | Mac and iPhone `Language` settings UI | i8-2b, i8-2d | `mac/Hypergravity/App/Main.swift`, `mac/Hypergravity/Model/Preferences.swift`, `mac/Hypergravity/Views/SettingsView.swift`, `mac/Hypergravity/Views/LanguageSettingsView.swift` (new), `ios/Hypergravity/App/HypergravityApp.swift`, `ios/Hypergravity/App/Navigator.swift`, `ios/Hypergravity/App/AppState.swift`, `ios/Hypergravity/Views/ConnectionScreen.swift`, `ios/Hypergravity/Views/LanguageScreen.swift` (new), `mac/Tests/LanguageSettingsTests.swift` (new) | Injects observable `AppLanguage` on Mac (`group.net.oovra.hypergravity.mac` with `.standard` fallback, reloading Desktop widgets) and iPhone (App Group) for instant redraw, sends `Accept-Language`, WS `set_locale`, and push `locale`. By hand: switch language on Mac and iPhone and confirm instant redraw and widget locale. | `mac/Tests/LanguageSettingsTests.swift` |

## 8. What is left out on purpose

- **Automatic import, background watching, or two-way transcript sync**: Scanning only runs on explicit click or `hyg import --scan`; external files remain read-only.
- **Plain OAuth 2.0 helper without RFC 9728**: `mcp_oauth.py:233-271` requires RFC 9728 discovery, so non-MCP hosts use CLI login (`glab`, `az`) or scoped `hosts` Keychain tokens until a plain PKCE helper is added.
- **Cloud keymap sync, custom CSS, macro scripting**: Portable `keybindings.json` (`Export` / `Import`) replaces sync; six `KeyContext` values cover collisions without scripting.
- **Runtime machine translation and full RTL layout mirroring**: Pre-generated, two-model-reviewed catalogs only; none of the eleven decided locales is RTL.
- **Smaller trackers beyond the five named**: Deferred; `pkgutil` discovery lets each drop in as one file plus one test.

**What is not certain:**
- **T3 Code local DB path/schema and Pi session path**: Verify on real installs before enabling `imports/t3code.py` and Pi discovery; both skip safely if unrecognized.
- **Bare secrets from deleted or moved projects**: Values absent from any reachable `.env` file and shorter than 20 mixed chars cannot be matched by `without_secrets`.
- **Atlassian Jira/Bitbucket remote MCP parity**: Verify which Cloud actions advertise RFC 9728 OAuth versus requiring scoped Keychain tokens.

**Expectations from sibling step 6 to 8 contracts:**
- `t6` (terminal): owns the single key table (section 4); `i8-3a` mirrors `⌃\`` and all other entries in `default-keybindings.json`.
- `v6` (preview): register new `AppCommand` entries in `default-keybindings.json`, localize via `Copy.swift`, and add `.preview` only if scoped keys are needed.
- `d6` (documents): localize viewer strings via `Copy.swift` and leave `⌘K` unobstructed.
- `m6` (several repos): resolve imported session paths to their matching root repo and support per-repo `host_*` / `tracker_*` bindings.
- `r7` (rules): `i8-4a` reuses `r7-2b`'s `set_global_source("hosts_trackers", ...)`; localize rule strings in `words.py` via `t()`/`tn()`; never auto-scan external tool folders or auto-post to trackers from scheduled rules.
- `g7` (night shift): localize report strings via `t()`/`tn()` and skip external conversation scanning overnight.
- `a8` (speaking): honor `AppLanguage` for dictation and speech output; keep microphone shortcuts in `default-keybindings.json`.
- `g8` (glance / widgets / Shortcuts): read `AppLanguage` from App Group `group.net.oovra.hypergravity` (now written by `i8-2c`/`i8-2g`) and keep imported summaries off lock-screen widgets.
- `p8` (places / SSH): owns `rights.py` (`p8-1`); run `POST /api/imports/scan` only on the Mac where those tool folders live, forward `Accept-Language` and `set_locale` across remote helper hops, and leave `keybindings.json` local to the primary Mac.
