# Glance: widgets, watch, Shortcuts, and links

Contract for the second part of Step 8 in [the plan](README.md). Short plan name: `g8`. Owns the single `hypergravity://` link reader (`shared/Glance/DeepLink.swift`), used by all other plans. Builds on the App Group (`group.net.oovra.hypergravity`), `HypergravityWidgets`, `HypergravityNotify`, `PushKeyStore`, `LiveState`, and `NotificationCopy` from [notifications.md](notifications.md) (`n2`), `later_until`, `pinned`, `archived_at`, and `targetMessageID` from [list.md](list.md) (`l2`), `hypergravity://project` from [project-page.md](project-page.md) (`p2`), `Pacer.Outlook` limits from [limits.md](limits.md) (`l5`), and the external MCP gateway from [workers.md](workers.md) (`w5`).

## 1. What it is for

Glance lets a person see what needs them, what runs, and how much plan limit remains without opening Hypergravity, on the iPhone Home Screen, Lock Screen, StandBy, and Mac Desktop. It adds Shortcuts, Siri, and Spotlight actions to start a session, answer a waiting approval or question, ask how work stands, and open a session, plus `hypergravity://` links to a project, session, message, file line, or prepared prompt. It also defines data-driven agent widgets in four fixed native forms, while keeping Apple Watch on mirrored actionable notifications and the Smart Stack instead of a separate watchOS app.

What a person can do here that they cannot do today:
- Check `Needs you`, `Working`, `Ready`, plan limits, and up to six agent-updated status slots from widgets, StandBy, or Notification Center, with honest timestamps and redacted text on locked screens.
- Snooze (`Later`) or pin a session straight from a widget using shared Keychain credentials, keeping irreversible actions (`Allow`, `Deny`, `Always here`, `Merge into main`) inside the app or unlocked notification banners.
- Start a session, check status, answer safe sandboxed commands or questions, and jump into a session through Shortcuts, Siri, and Spotlight with authentication and explicit confirmation.
- Open `hypergravity://` links to a project, session, message, file at a line (routing all secret files to `.env`), or prepared prompt draft that never sends, raises rights, or hides its unverified source.

**Apple Watch decision:** no separate watchOS app in Step 8. On watchOS 11+, `HypergravityLiveActivity` (`n2-6`) appears in the Smart Stack automatically with counts, phase, and running clock, and mirrored notifications from `HypergravityNotify` carry `work.line`, stake wording, and `Allow`, `Deny`, or `Always here` for short safe sandboxed commands (at-stake and unsandboxed approvals route to iPhone for full command review and Face ID). Dictated prompts and status checks work through Siri App Intents on the paired iPhone. Skipping a watchOS target avoids duplicating `Noise.swift`, `PushBox.swift`, and Keychain pairing on a third platform.

## 2. What one sees

Visual style stays unchanged: near black (`HG.background`), `Newsreader` serif (`TypeStyle.brand`) only for `Hypergravity`, Geist Sans and Geist Mono for text and counts, `HG.accent` only for the one filled button per screen, thin `Rule` dividers instead of cards or boxes, no decorative icons, no badges, and no emoji. Widgets use `containerBackground(HG.background, for: .widget)` for StandBy compatibility and pure-SwiftUI `LiveMark` instead of `Turning.swift`.

### Mac (1,100 pt wide: `StartView` prepared-prompt banner, Settings Glance section, Desktop widget)

```text
+--- Sidebar (270 pt) -----------+--- StartView (830 pt) ----------------------------------------------+
| Hypergravity              (+)  |  Desktop widget (344 x 164 pt, medium, Notification Center):        |
|                                |  +----------------------------------------------------------------+ |
| (O) This Mac                   |  | Hypergravity                              Updated 2:14 PM      | |
|     Qwen3 14B                  |  | * 1 needs you, 2 working, 1 ready                              | |
|     14.2 of 36 GB free         |  | Fix router clash   Waiting to run `npm test`   [Later] [Pin]   | |
|                                |  | Claude Code 8% left (4:00 PM)   Codex 71% left (Mon)           | |
| Needs you                      |  +----------------------------------------------------------------+ |
| * Fix router clash      2:14p  |                                                                     |
|   Waiting to run `npm test`    |  Settings > General > Widgets and links                             |
|                                |  -----------------------------------------------------------------  |
| Working                        |  Show titles and file names on Lock Screen               [ off ]    |
| ~ Importer tests        2:10p  |  Hides code, commands, file names, and titles on locked screens.    |
|   Running pytest               |  -----------------------------------------------------------------  |
|                                |  Agent widgets                                    2 of 6 used       |
| Ready                          |  nightly-check   status   Ready, 2 drafts waiting         Remove    |
| o Billing cleanup       1:55p  |  route-migration progress 12 of 18 routes moved           Remove    |
|   34 checks passed             |                                                                     |
|                                |  StartView when opened from hypergravity://new:                     |
|                                |  Draft filled from link. Source not verified: example.com.   Clear  |
|                                |  +----------------------------------------------------------------+ |
|                                |  | Check why test_backoff fails in retry.py                       | |
|                                |  | Agent v   Codex v   harbor-api v                    [ Start ]  | |
| Search           Phone paired  |  +----------------------------------------------------------------+ |
+--------------------------------+---------------------------------------------------------------------+
```

### iPhone (393 pt wide: Home Screen, Lock Screen, StandBy, and Settings)

```text
Home Screen medium widget (361 x 169 pt)        Lock Screen (393 pt)
+---------------------------------------+       +---------------------------------------+
| Hypergravity          Updated 2:14 PM |       |              2:14                     |
| * 1 needs you, 2 working, 1 ready     |       |                                       |
| Fix router clash                      |       |  Inline:  1 needs you, 2 working      |
| Waiting to run `npm test`             |       |  Circular: [ * 1 ]                    |
|                        [Later]  [Pin] |       |                                       |
| Claude 8% (4:00 PM)   Codex 71% (Mon) |       |  Rectangular (privacy off, default):  |
+---------------------------------------+       |  Hypergravity               2:14 PM   |
                                                |  1 needs you, 2 working               |
Home Screen Limits small (169 x 169 pt)         |  Claude 8% left, Codex 71% left       |
+-----------------+  StandBy (locked, default)  +---------------------------------------+
| Limits   2:14 PM|  Counts, limits, and
| Claude  8% left |  "Agent widget, 2:14 PM"    In-app NotificationsScreen (below n2):
| Resets 4:00 PM  |  on near-black              ---------------------------------------
| Codex  71% left |  HG.background.             Widgets and Lock Screen
| Resets Monday   |                             Show titles and file names      [ off ]
+-----------------+                             Agent widgets  2 of 6 used            >
                                                NewSessionScreen (from hypergravity://new):
Agent widget, progress form (unlocked)          Source not verified: example.com. Clear
+-----------------+                             [ Check why test_backoff fails...     ]
| Route migration |                             (Folder, copy, model, mode, Start)
| 12 of 18        |
| [========----]  |                             Deep link error (when session gone):
| Codex, 2:14 PM  |                             That session is no longer available.
+-----------------+
```

### Parts from top to bottom

| Surface and part | Shows | Source (route and field) | `shared/Design` / shared view |
| --- | --- | --- | --- |
| Status widget (iOS small/medium, Lock Screen, StandBy, Mac small/medium) | `Hypergravity`, `Updated <time>` (adds `Couldn’t refresh` when `lastFailedAt != nil`), counts, top session (redacted when locked), `Later` / `Pin` buttons (medium unlocked only, hidden if `!supportsPinLater`) | App Group `GlanceSnapshot` (`counts`, `top`, `limits`, `updatedAt`, `lastFailedAt`, `supportsPinLater`), fed by app, NSE, `PushDelegate`, or `WidgetClient` | `TypeStyle.brand`, `TypeStyle.monoSmall`, `TypeStyle.label`, `LiveMark`, `HG.*`, `Rule` |
| Limits widget (iOS small/medium, Lock Screen rectangular, StandBy, Mac small/medium) | Agent name, `% left`, reset time, `Read <time>` from `seen_at`, optional pacing note (`Saving` / `Plenty`) | `GlanceSnapshot.limits[]` from `GET /api/glance` / `GET /api/workers` (`Pacer.Outlook`) | `TypeStyle.label`, `TypeStyle.monoSmall`, `Rule`, `HG.ink`, `HG.muted` |
| Custom agent widget (iOS/Mac small/medium, StandBy, `AppIntentConfiguration`) | 4 fixed native forms (`metric`, `progress`, `list`, `status`), `Updated by <by>, <time>`, stale label after expiry; `.privacySensitive()` and gated on `glanceShowTitlesLocked` for Lock Screen and StandBy | `GlanceSnapshot.widgets[]` from `GET /api/widgets` | `LiveMark`, `TypeStyle.rowStrong`, `TypeStyle.monoSmall`, `Rule`, `HG.accent` |
| Lock Screen privacy switch | `Show titles and file names on Lock Screen` (off by default) | Local App Group `UserDefaults` key `glanceShowTitlesLocked` | `SwitchRow` (Mac), `Toggle` + `SwitchStyle` (iOS), `Rule` |
| Agent widgets list (Mac Settings, iOS `GlanceWidgetsScreen`) | Slot ID, form, 1-line preview, `by`, `updated_at`, `Remove` button | `GET /api/widgets`, `DELETE /api/widgets/{slot}` | `MacLabel` / `SectionLabel`, `MacRowText` / `RowText`, `MacQuietStyle` / `QuietButtonStyle`, `Rule` |
| Prepared prompt banner (`StartView` / `NewSessionScreen`) | Unverified source warning (`from` sanitized, or `external link`), `Clear`, editable prompt field (`NewSessionScreen` adds one), `KeyWatch` warning | `DeepLink.newPrompt(project, prompt, from)` | `NoteBox`, `KeyNotice`, `QuietButtonStyle` / `MacQuietStyle`, `Rule` |
| Shortcuts snippets (`GetStatusIntent`, `StartSessionIntent`, `AnswerSessionIntent`) | State counts, top line, limit summary, or confirmation sentence | Live `GET /api/glance` / `GET /api/sessions/{id}` / `POST /api/sessions/{id}/do`, fallback `GlanceSnapshot` | `LiveMark`, `TypeStyle.label`, `TypeStyle.monoSmall`, `HG.*` |

## 3. Every state

| State | What is shown | Button |
| --- | --- | --- |
| Nothing there yet | Status widget shows `No sessions waiting` and `Updated <time>`; Limits shows `No limits reported yet`; Custom shows `No agent widget configured`; Settings shows `No agent widgets saved.` | `Open Hypergravity` (widget tap) |
| Still looking | First launch before pairing or first fetch shows `Pair your Mac in Hypergravity` (iOS) or `Starting Hypergravity` (Mac) | Widget tap opens app |
| Helper not reachable or old | Past 15 min without news (including while active on the Mac), widget keeps last snapshot and shows neutral `As of 2:14 PM` (never asserting `Working` or claiming unreachable without a failed fetch). When a fetch actually fails, `lastFailedAt` is recorded without altering `updatedAt` and the widget adds `Couldn’t refresh`. `hypergravity://new` still fills draft locally | `Refresh` (widget), `Try again` (in app) |
| One | Singular copy (`1 needs you`, `1 working`, `1 ready`, `1 agent widget used`); status widget fits top session title, line, and 2 limits | `Later`, `Pin` (unlocked medium only) |
| Many (200) | Exact non-snoozed, non-archived totals (`200 need you`); widget shows top 1 session (medium) or counts (small); `GlanceSnapshot` caps `limits` and `widgets` at 6; `list` form caps at 4 rows; Spotlight indexes top 200 non-archived sessions newest first | Tap opens session list (`Needs you` on top) |
| An error | Deleted link target (`404`): list + `That session is no longer available.`; invalid link path: `Couldn’t open that link.`; secret path: routes to `EnvPage`/`EnvScreen`; expired custom widget: `Out of date, updated 8:10 AM`; unknown project in `new`: `Couldn’t find project “...”. Using your current folder instead.` | `Dismiss` (in app) |
| A very long name | Titles truncate at 1 line (48 chars max in snapshot), `work.line` at 2 lines (60 chars), `from` sanitized to 40 chars; custom widget `title` (40) and `by` (32) capped server-side; `prompt` link capped at 8,000 chars | Same buttons, fixed width |
| Large text | Widgets scale to `minimumScaleFactor(0.8)` and hide secondary `work.line` before clipping counts or timestamps; Settings rows and prepared-prompt banner wrap vertically with 44 pt tap targets | Same buttons, stacked on iOS |
| Phone not on same network | `WidgetClient` tries Tailscale/relay via shared Keychain `WidgetConnectionStore` when intents run; background refreshes also arrive via NSE alert pushes and `PushDelegate` `kind: "clear"` pushes; LAN-only Macs fail cleanly keeping `updatedAt` intact | `Refresh` (retries over relay) |

## 4. What each tap, click and key does

Nothing is started, sent, removed, allowed, denied, or merged by a widget tap or link without explicit confirmation. Widget buttons run only reversible changes (`Later`, `Bring back`, `Pin`, `Unpin`, `Refresh`) through `WidgetClient` using `WidgetConnectionStore`. Every `hypergravity://new` link only fills the box, asks before replacing a non-empty unsent draft, and never applies modes or rights.

| Trigger | Does | While under way | On failure |
| --- | --- | --- | --- |
| Widget `Later` / `Bring back` (`SnoozeSessionIntent`) | Calls `PATCH /api/sessions/{id}` (`later` = +1 h ISO or `"off"`) via `WidgetClient` + shared Keychain `WidgetConnectionStore`, updates snapshot, reloads timeline (hidden if `!supportsPinLater`) | Button disables briefly (`Saving`) | Keeps `updatedAt`, sets `lastFailedAt`, leaves session unchanged |
| Widget `Pin` / `Unpin` (`PinSessionIntent`) | Calls `PATCH /api/sessions/{id}` (`pinned: true/false`) via `WidgetClient`, updates snapshot, reloads timeline (hidden if `!supportsPinLater`) | Same | Same |
| Widget `Refresh` (`RefreshGlanceIntent`) | Fetches `GET /api/glance` via `WidgetClient`, writes snapshot, calls `WidgetCenter.shared.reloadAllTimelines()` | Shows previous snapshot | Keeps real `updatedAt` untouched; records `lastFailedAt` and shows `As of <time>, couldn’t refresh` |
| Tap widget row or Spotlight result | Opens `hypergravity://session/{id}` (or `hypergravity://session` when locked or counts-only) | Cold-launches and resolves session | `404`: list + `That session is no longer available.`; offline: Home + `Can’t reach your Mac` |
| `StartSessionIntent` (Shortcuts / Siri) | `authenticationPolicy = .requiresAuthentication`. Validates `project` and `prompt` (`requestValueDialog`/`requestChoice` if missing); `StartModeEnum` allows only `ask`, `plan`, or `agent` (never `auto`). Calls `requestConfirmation` showing project, mode, and prompt, then `POST /api/sessions` + `POST /api/sessions/{id}/messages` | Runs in background (`openAppWhenRun = false`) after confirm | Speaks error (`Can’t reach your Mac`, `No ready agent`); if message POST fails after create, deletes empty session or reports its ID |
| `AnswerSessionIntent` (Shortcuts / Siri) | `authenticationPolicy = .requiresAuthentication`. Reuses `a8-4`'s `DecisionQueue` eligibility rules and dispatch targets over live `SessionDetail` / `GET /api/decisions` (`work`, `ApprovalRequest`, `UserQuestion`, or held rule step with `rule_id`/`step_run_id`/`payload_sha256`). Forbids `always_allow`. Safe short sandboxed `run_command` (`atStake == false && fitsBanner == true`): calls `requestConfirmation` showing title and verbatim command, then `POST /api/sessions/{id}/do` with `asks` and `why`. Held rule step: calls `POST /api/rules/{rule_id}/steps/{step_run_id}/decide` with `payload_sha256` (never `/api/sessions/{id}/do`). Open `question`: asks via `requestChoice` if missing, enforces `allow_custom`, posts `/api/questions/{id}`. At-stake, `fitsBanner == false`, `secret`, `land`, `delete`, or `r7` `external_once`/`change_rule`/`uncertain`: opens app (`ContinueInForeground`) to approval or `Route.ruleDetail(rule_id)` for review and fresh Face ID | Shows dialog or foregrounds app | `409`: speaks `Already answered. Nothing changed.`; unreachable leaves session untouched |
| `GetStatusIntent` (Shortcuts / Siri) | Reads live `GET /api/glance`, falls back to App Group `GlanceSnapshot` with `As of <time>`; speaks summary + snippet | Background (`openAppWhenRun = false`) | Falls back to snapshot age, or `Not paired with a Mac yet.` |
| `OpenSessionIntent` (Shortcuts / Siri) | Foreground-opens `hypergravity://session/{id}` | Launches app to session | `404`: list + `That session is no longer available.` |
| Open `hypergravity://session/{id}` (`?message=` or `?file=&line=`) | Validates via `DeepLink.parse`. With `message`, reveals via `TranscriptWindow.reveal` / `targetMessageID` (`l2`). With `file`, checks canonical path containment inside workspace; any `SecretPath.isSecret` match opens `EnvPage`/`EnvScreen` (`only: path`), else `FileDoor`/`Route.chatFile` at `line` | Cold launch queues link until `hasSessions` / `serverStatus != nil` | Invalid path, duplicate query keys, `\`, `%2e%2e`, `.git`: `Couldn’t open that link.`; `404`: list + notice |
| Open `hypergravity://new?project=&prompt=&from=` | If `window.new.text` (Mac) or `draft.prompt` (iOS) is non-empty, asks `Replace your current draft?` (`Replace`/`Keep draft`). Opens `StartView`/`NewSessionScreen` with prompt prefilled, sanitized `from` banner, and `KeyWatch`. Ignores `mode`, `auto`, `auto_approve`, `sandbox`, `agent`, `model`, `effort`, `own_copy`. Never creates a session or sends | Waits for user to tap `Start` (iOS seeds `ChatModel.draft`, still unsent) | Unreachable Mac keeps draft locally; unknown project uses current folder with notice |
| `Clear` on prepared-prompt banner | Clears prefilled prompt text and dismisses source banner | Instant | N/A |
| `Remove` on agent widget (Settings) | Confirms `Remove <slot>?`, calls `DELETE /api/widgets/{slot}`, reloads timelines | Row disables until reply | Keeps row, shows `Couldn’t remove widget.` |

**Tap-budget check (`docs/plan/README.md`):** see what needs me = **0 taps** (widgets, Smart Stack); know whether it works = **0 taps**; say yes or no = **1 tap** on Watch/iPhone notification banner for safe sandboxed commands (at-stake commands require review + Face ID); find an older session = **1 tap** (Spotlight) or Siri; start in last project = sentence + 1 tap.

## 5. Data

### Existing routes and fields reused
- `GET /api/sessions`, `GET /api/sessions/{id}`, `PATCH /api/sessions/{id}` (`pinned`, `later` from `l2-1`), `POST /api/sessions/{id}/do` (with `asks` and `why`), `POST /api/questions/{id}`, `GET /api/projects`, `GET /api/workers` (`Pacer.Outlook`: `left`, `resets_at`, `seen_at`, `runs_out_at` from `l5-1`), `GET /api/agents`.
- Existing `n2` pieces reused: `PushBox` v1, `PushKeyStore` (`group.net.oovra.hypergravity` and shared Keychain), `LiveState`, `NotificationPolicy`, `NotificationDecrypter`, `WorkNotifications`, `HypergravityNotify`, `HypergravityWidgets`, `NotificationCopy`.

### Shared Keychain and widget networking path
- `WidgetConnectionStore` (`shared/Networking/WidgetConnectionStore.swift`) mirrors `ConnectionConfig` (URLs, room ID, relay proof, `serverID`, token) into `$(AppIdentifierPrefix)net.oovra.hypergravity.shared` on iOS (`kSecAttrAccessibleAfterFirstUnlockThisDeviceOnly`, wiped on unpair/disconnect; `AppState.init` / `sceneDidBecomeActive` / `pair` mirror it just like `PushKeyStore`). On macOS, `GlanceWriter` mirrors loopback port + token into `$(AppIdentifierPrefix)net.oovra.hypergravity.shared`.
- `WidgetClient` (`shared/Networking/WidgetClient.swift`) compiles `Noise.swift`, `PhoneKeys.swift`, `PushKeyStore.swift`, `WidgetConnectionStore.swift`, and lightweight `GET /api/glance` / `PATCH /api/sessions/{id}` requests (no `APIClient.swift` or `Copy.swift`) into both `HypergravityWidgets` and `HypergravityMacWidgets`. Both targets receive `keychain-access-groups`; iOS adds `NSLocalNetworkUsageDescription`; macOS adds `com.apple.security.network.client`.

### Lock Screen and StandBy privacy, push delivery, and reload budget
- **Redaction**: `GlanceSnapshot.redactedForLockedScreen()` keeps only `counts`, `phase`, `updatedAt`, `lastFailedAt`, `startedAt`, `limits[]` (`agent_id`, `name`, `left`, `resets_at`, `seen_at`, `pace`), and custom widget slot timestamp (`Agent widget, 2:14 PM`). It strips `title`, `body`, `project`, `session_id`, file names, commands, diffs, and all custom widget text/items/`by` unless `glanceShowTitlesLocked == true` (default `false`). Applied via `.privacySensitive()` and explicit model redaction on Lock Screen **and** StandBy.
- **How updates arrive without the app**: WidgetKit extensions cannot poll on their own.
  1. `HypergravityNotify` (NSE) decrypts alert pushes (`kind: "alert"`). `PushPayload` adds optional `top` (with `session_id`, `title`, `project`, `line`, `state`, `why`, `pinned`, `at_stake`, `fits_banner`, `started_at`) and optional `limits` (using `"agent_id"`, max 3 entries), dropping `limits` first then `top` to stay under `_APNS_PAYLOAD_BUDGET`. NSE **never** overwrites `GlanceSnapshot.top` from `summary_needs_you` / `summary_ready` alerts or lower-priority alerts when `payload.top` is absent, and preserves existing `widgets[]` and `limits` when omitted.
  2. `PushDelegate.swift` (`application(_:didReceiveRemoteNotification:fetchCompletionHandler:)`) handles silent `content-available: 1` (`kind: "clear"`) pushes (because `notifications.py:66-72` omits `mutable-content: 1`, so NSE never runs for them), decrypts `PushBox`, and refreshes `GlanceSnapshot` (including `GET /api/glance` if reachable in the background window).
  3. Direct `liveactivity` APNs pushes update the Smart Stack / Lock Screen Live Activity with counts-only `live_state` (`n2`).
  4. Mac `GlanceWriter` writes `GlanceSnapshot` to `group.net.oovra.hypergravity.mac` (15 s coalesce) and calls `WidgetCenter`.
- **Freshness limits**: `notifications.py:682-683` suppresses alerts while `is_mac_active()` is true, and sends no pushes for `working` transitions, limit changes, or `PUT /api/widgets/{slot}`. Thus `widgets[]` and `limits` update on app open, intent run, or alert pushes carrying `limits`. After 15 min without news, widgets show neutral `As of 2:14 PM` (never claiming the Mac is unreachable without a failed fetch). iOS budgets roughly 40 to 70 reloads/day (timeline entries every 15 min active, 30 to 60 min idle, plus the 15 min age entry).

### Exact `hypergravity://` link grammar (single reader owned by `g8-1b`)
- `hypergravity://pair?...` (and `museremote://pair?...`): existing pairing flow (unchanged).
- `hypergravity://project?path=<pct-encoded>`: project page (`p2-5`).
- `hypergravity://session` or `hypergravity://session/{id}`: session (or list if empty).
- `hypergravity://session/{id}?message={msg_id}`: session scrolled to `msg_id`.
- `hypergravity://session/{id}?file={rel_path}&line={int}`: rejects duplicate query keys (case-insensitive), percent-decodes `file` once (rejecting double-encoded `%252e%252e` or `%2e%2e`/`%2f` traversal), rejects `\`, leading `/`, `.` and `..` segments, case-insensitive `.git`, NUL, and control/bidi chars, and checks canonical containment inside the workspace before opening. Every path matching `SecretPath.isSecret` (Swift port of `server/hypergravity_server/files/hiding.py:21-45`, tested on shared vectors) routes to `EnvPage`/`EnvScreen` with `only: path`.
- `hypergravity://new?project={path-or-name}&prompt={text}&from={label}`: rejects duplicate query keys; strips control/bidi chars; caps `prompt` at 8,000 chars and `from` at 40 chars; drops `mode`, `auto`, `auto_approve`, `sandbox`, `agent`, `model`, `effort`, `own_copy`, and unknown keys.
- `hypergravity://decisions`: opens `a8`'s `DecisionsView` / `DecisionsScreen`.
- `hypergravity://guest#<room_id>.<guest_proof>.<mac_pub>.<guest_id>.<noise_psk>`: guest link (`p8-6`); all secrets stay in `#` fragment, never query parameters.

### Agent-built widgets: rules, scrubbing, and four fixed forms
Apple forbids downloading or executing arbitrary SwiftUI, HTML, or JS in WidgetKit extensions. Agents update validated JSON data in four fixed native forms: `metric` (`title` <= 40, `value` <= 16, `note` <= 60), `progress` (`title` <= 40, `value` <= 20, `progress` 0.0..1.0, `note` <= 60), `list` (`title` <= 40, up to 4 `items` of `{"label" <= 32, "value" <= 16}`), and `status` (`title` <= 40, `status` in `waiting | ready | working | done | failed`, `note` <= 60).
- Slot ID: `^[a-z0-9][a-z0-9_-]{0,31}$`; max 6 slots; max 16 KB serialized; max 1 update per 15 s per slot; default expiry 6 h (`expires_in_seconds`).
- `by` (max 32 chars) is derived from caller identity when known (`external_mcp` client name or `"External agent"`, phone device name, `"hyg"`). Reserved labels (`"hypergravity"`, `"system"`, `"verified"`, `"mac"`, case-insensitive) return `422`.
- **Secret scrubbing**: `PUT /api/widgets/{slot}` accepts optional `project` or `session_id`, loads project `Values` via `files_with_keys` (matching `list.md` Piece 4) for that project or all known session projects when omitted (refreshed on `keys.on_change` and mtimes), and runs every text field through those `Values` plus `without_secrets`. Never relies on `agent.nets.out_of` alone (`files/net.py:216-226`).

### New helper routes and schemas

All `/api/glance` and `/api/widgets*` routes declare `allow(scope)` using `p8-1`'s `rights.py` (`verify_route_scopes(app)` fails closed) and set `Cache-Control: no-store`.

| Route | Scope | Purpose | Older helper |
| --- | --- | --- | --- |
| `GET /api/glance` | `look` | Compact snapshot excluding `later_until` (active) and `archived_at` sessions from `counts` and `top` (`null` when empty), up to 6 limits, up to 6 widgets, `updated_at` | `404`: app builds from `GET /api/sessions`, hides limits/custom, sets `supportsPinLater = (archived_count != nil)` |
| `GET /api/widgets` | `look` | Lists saved agent widget slots (`widgets[]`) | `404`: hide section |
| `PUT /api/widgets/{slot}` | `all` (or external MCP) | Validates 4-form schema, caps `title`/`by`, blocks reserved `by`, scrubs via `files_with_keys` + `without_secrets`, rate-limits 1/15 s, persists to `agent_widgets` | `404`: `hyg widget` prints update message |
| `DELETE /api/widgets/{slot}` | `all` | Deletes one agent widget slot | `404`: ignore |
| `POST /api/sessions/{id}/messages` | `all` | Body `{"content": str, "images": []}`; validates non-empty/exists/not busy, calls `agent.handle_user_message`, returns `202 {"status": "started", "message_id": ...}` (no WebSocket needed for `StartSessionIntent`) | `404`: `StartSessionIntent` falls back to `/ws/sessions/{id}` (`message_created` wait) |

```json
// GET /api/glance
{"updated_at": 1798233240, "counts": {"needs_you": 1, "working": 2, "ready": 1},
 "top": {"session_id": "550e8400-e29b-41d4-a716-446655440000", "title": "Fix router clash", "project": "harbor-api",
         "line": "Waiting to run `npm test`", "state": "needs_you", "why": "approval", "pinned": false, "at_stake": false, "fits_banner": true, "started_at": 1798233192},
 "limits": [{"agent_id": "claude", "name": "Claude Code", "left": 0.08, "resets_at": 1798240800, "seen_at": 1798233180, "pace": "saving"}],
 "widgets": [{"slot": "route-migration", "form": "progress", "title": "Route migration", "value": "12 of 18", "progress": 0.67, "note": "6 remaining in api/", "status": null, "items": [], "by": "Codex", "updated_at": 1798233240, "expires_at": 1798254840}]}

// PUT /api/widgets/route-migration  (200 stored row; 422 bad form/reserved by; 429 <15 s; 409 6 slots full)
{"form": "progress", "title": "Route migration", "value": "12 of 18", "progress": 0.67, "note": "6 remaining in api/", "project": "/work/harbor-api", "expires_in_seconds": 21600}
```

SQLite table: `agent_widgets(slot TEXT PRIMARY KEY, form TEXT NOT NULL, payload_json TEXT NOT NULL, by TEXT NOT NULL, updated_at INTEGER NOT NULL, expires_at INTEGER)`. `PushPayload.limits` uses `"agent_id"` identically to `GET /api/glance`.

`hyg` additions: `hyg widget ls`, `hyg widget set <slot> --form metric|progress|list|status ...` (`--json`, exit 0/1; used by Hypergravity's own child agents since `Callers` blocks them from `external_mcp.py`), `hyg widget rm <slot>`, and `hyg link [SESSION] [--message ID | --file PATH --line N] [--open]`. `external_mcp.py` (`w5-8a`) adds `update_widget` as a sixth tool for external agents.

## 6. Words (drafts)

Follows `docs/voice.md`. Extension strings live in standalone `enum GlanceCopy` in `shared/Design/GlanceCopy.swift` (`Foundation` only).

| Place | Draft | Max |
| --- | --- | --- |
| `GlanceCopy.statusTitle` / `limitsTitle` / `customTitle` | `Hypergravity` / `Limits` / `Agent widgets` | 20 |
| `GlanceCopy.updated(_ time:)` / `asOf(_ time:)` / `refreshFailed(_ time:)` | `Updated 2:14 PM` / `As of 2:14 PM` / `As of 2:14 PM, couldn’t refresh` | 40 |
| `GlanceCopy.outOfDate(_ time:)` / `readAt(_ time:)` | `Out of date, updated 8:10 AM` / `Read 1:40 PM` | 36 |
| `GlanceCopy.leftPercent(_ pct:)` / `resets(_ when:)` | `8% left` / `Resets 4:00 PM` | 22 |
| `GlanceCopy.noSessions` / `noLimits` / `noCustom` | `No sessions waiting` / `No limits reported yet` / `No agent widget configured` | 34 |
| `GlanceCopy.lockedCustom(_ time:)` | `Agent widget, 2:14 PM` | 28 |
| `GlanceCopy.pairFirst` / `starting` | `Pair your Mac in Hypergravity` / `Starting Hypergravity` | 34 |
| `GlanceCopy.laterButton` / `bringBackButton` / `pinButton` / `unpinButton` / `refreshButton` | `Later` / `Bring back` / `Pin` / `Unpin` / `Refresh` | 14 |
| `GlanceCopy.privacyHeading` / `privacyToggle` | `Widgets and Lock Screen` / `Show titles and file names on Lock Screen` | 46 |
| `GlanceCopy.privacyNote` | `Hides code, commands, file names, and titles on locked screens.` | 80 |
| `GlanceCopy.updatedBy(_ by:, _ time:)` / `customCount(_ n:)` / `noCustomSaved` | `Updated by Codex, 2:14 PM` / `2 of 6 used` / `No agent widgets saved.` | 36 |
| `GlanceCopy.removeWidgetAsk(_ slot:)` / `removeFailed` | `Remove route-migration?` / `Couldn’t remove widget.` | 40 |
| `GlanceCopy.linkSource(_ from:)` | `Draft filled from link. Source not verified: example.com. Review before sending.` | 100 |
| `GlanceCopy.linkSourceUnknown` | `Draft filled from an external link. Source not verified. Review before sending.` | 100 |
| `GlanceCopy.linkUnknownProject(_ name:)` | `Couldn’t find project “harbor-old”. Using your current folder instead.` | 86 |
| `GlanceCopy.linkReplaceDraftTitle` / `linkReplaceDraft` / `linkKeepDraft` | `Replace your current draft?` / `Replace` / `Keep draft` | 34 |
| `GlanceCopy.linkSessionGone` / `linkInvalid` / `linkClear` | `That session is no longer available.` / `Couldn’t open that link.` / `Clear` | 50 |
| `GlanceCopy.linkMacUnreachable` | `Can’t reach your Mac right now. Open this link again once connected.` | 76 |
| `GlanceCopy.intentAlreadyAnswered` / `intentNoAgent` / `intentNotPaired` | `Already answered. Nothing changed.` / `No ready agent on this Mac.` / `Not paired with a Mac yet.` | 50 |
| `GlanceCopy.intentNeedsScreen` / `intentCreateOnly(_ id:)` | `Review this action in Hypergravity before allowing it.` / `Created session, couldn’t send message.` | 64 |
| `GlanceCopy.intentStarted(_ title:, _ project:)` / `intentAllowed(_ cmd:, _ title:)` | `Started “Fix retry” in harbor-api` / ``Allowed `npm test` in Fix router clash`` | 60 |
| `GlanceCopy.siriStatus` / `siriStart` / `siriAnswer` / `siriOpen` | `Ask Hypergravity how things stand` / `Start a session in Hypergravity` / `Answer Hypergravity` / `Open a session in Hypergravity` | 40 |
| `words.WIDGET_TOO_FAST` / `WIDGET_TOO_FULL` / `WIDGET_BAD_FORM` / `WIDGET_BAD_BY` | `Wait 15 seconds before updating this widget.` / `Limit of 6 agent widgets reached. Remove one first.` / `Widget data doesn’t match one of the 4 allowed forms.` / `Choose a different author name for this widget.` | 70 |

## 7. Pieces to build

Short plan name: `g8`. Waves keep files disjoint; view-independent models, redaction, `SecretPath`, `DeepLink`, and `IntentPolicy` stay `Foundation`-only in `shared/Glance/`.

| # | Title | After | Files | Done when | Tests |
| --- | --- | --- | --- | --- | --- |
| 1a | Shared glance models, `WidgetClient`, and copy | none | `shared/Glance/GlanceSnapshot.swift` (new), `shared/Glance/AgentWidget.swift` (new), `shared/Networking/WidgetConnectionStore.swift` (new), `shared/Networking/WidgetClient.swift` (new), `shared/Design/GlanceCopy.swift` (new), `shared/Notifications/PushModels.swift`, `tests/Tests/SharedTests/GlanceTests.swift` (new) | `GlanceSnapshot` (`WidgetLimit` with `agent_id`, `lastFailedAt`, `supportsPinLater`, 4 widget forms) redacts locked Lock Screen + StandBy; `PushPayload` decodes `top` and `limits` (`agent_id`) kindly; `WidgetConnectionStore` + `WidgetClient` handle shared Keychain creds without `Copy.swift` | `tests/Tests/SharedTests/GlanceTests.swift` |
| 1b | Shared secret paths, `DeepLink` reader, and `IntentPolicy` | none | `shared/Glance/SecretPath.swift` (new), `shared/Glance/DeepLink.swift` (new), `shared/Glance/IntentPolicy.swift` (new), `tests/Tests/SharedTests/secret_paths.json` (new), `tests/Tests/SharedTests/GlanceLinkParserTests.swift` (new) | `SecretPath` matches `files/hiding.py:21-45` vectors; owns `DeepLink.parse` for all `hypergravity://` links (`pair`, `project`, `session`, `new`, `decisions`, `guest#...`), rejecting duplicate keys, double-encoding, `\`, `.`/`..`, `.GIT`, stripping rights keys, capping `prompt`/`from`; `IntentPolicy` omits `auto`, forbids `always_allow`, enforces `allow_custom`, and leaves decision eligibility to `a8-4` | `tests/Tests/SharedTests/GlanceLinkParserTests.swift` |
| 2 | Helper glance, widget store, message POST route, MCP tool, and push packing | p8-1, l5-1, w5-8a, l2-1 | `server/hypergravity_server/glance.py` (new), `server/hypergravity_server/glance_api.py` (new), `server/hypergravity_server/db.py`, `server/hypergravity_server/main.py`, `server/hypergravity_server/notifications.py`, `server/hypergravity_server/agents/external_mcp.py`, `server/hypergravity_server/words.py`, `server/tests/test_glance.py` (new) | Declares `allow("look")` on `GET /api/glance`, `GET /api/widgets`, and `allow("all")` on `PUT /api/widgets/{slot}`, `DELETE /api/widgets/{slot}`, `POST /api/sessions/{id}/messages` (`202`); `GET /api/glance` filters out active `later_until` and `archived_at`; `Cache-Control: no-store`; `PUT /api/widgets/{slot}` caps `title`(40)/`by`(32), rejects reserved `by`, derives `by` from caller, scrubs via `files_with_keys` + `without_secrets`, enforces 6-slot, 16 KB, and 1/15 s caps; adds 6th `update_widget` tool in `external_mcp.py`; `PushPayload` packs `top` and `limits` (`agent_id`) inside `_APNS_PAYLOAD_BUDGET` | `server/tests/test_glance.py` |
| 3 | `hyg widget` and `hyg link` commands | g8-2 | `server/hypergravity_server/hyg/widget.py` (new), `server/hypergravity_server/hyg/link.py` (new), `server/hypergravity_server/hyg/__main__.py`, `server/hypergravity_server/hyg/words.py`, `server/tests/test_hyg_glance.py` (new) | Puts `hyg widget` (`ls`, `set`, `rm`, all 4 forms, `--json`, exit 0/1, callable by Hypergravity child agents) in `hyg/widget.py` and `hyg link` in `hyg/link.py`, one line each in `__main__.py`; older helper 404 shows update message | `server/tests/test_hyg_glance.py` |
| 4 | iOS WidgetKit extension, shared Keychain intents, and NSE writes | g8-1a, n2-6, l2-2 | `ios/HypergravityWidgets/StatusWidget.swift` (new), `ios/HypergravityWidgets/LimitsWidget.swift` (new), `ios/HypergravityWidgets/CustomAgentWidget.swift` (new), `ios/HypergravityWidgets/WidgetIntents.swift` (new), `ios/HypergravityWidgets/HypergravityWidgetsBundle.swift`, `ios/HypergravityNotify/NotificationService.swift`, `shared/Notifications/NotificationDecrypter.swift`, `ios/project.yml`, `tests/Tests/SharedTests/GlanceWidgetTests.swift` (new) | `ios/project.yml` gives `HypergravityWidgets` `keychain-access-groups`, `NSLocalNetworkUsageDescription`, `Noise.swift`, `PhoneKeys.swift`, `PushKeyStore.swift`, `WidgetConnectionStore.swift`, `WidgetClient.swift`, `GlanceSnapshot.swift`, `AgentWidget.swift`, and `GlanceCopy.swift` (and `GlanceSnapshot.swift`/`AgentWidget.swift`/`GlanceCopy.swift` to `HypergravityNotify`); Status/Limits/Custom redact on Lock Screen + StandBy; `Later`/`Pin` hide when `!supportsPinLater`; failed `Refresh` keeps `updatedAt` and sets `lastFailedAt`; NSE skips overwriting `top` on `summary_*` or lower-priority alerts. By hand: add the iPhone widgets on Home Screen, Lock Screen, and StandBy and check redaction. | `tests/Tests/SharedTests/GlanceWidgetTests.swift` |
| 5a | iOS App Intents, `PushDelegate`, Spotlight, and widget settings | g8-1a, g8-1b, g8-2, g8-4, a8-4, n2-7, l2-9 | `ios/Hypergravity/Intents/HypergravityIntents.swift` (new), `ios/Hypergravity/Intents/SpotlightIndex.swift` (new), `ios/Hypergravity/Views/GlanceWidgetsScreen.swift` (new), `ios/Hypergravity/App/PushDelegate.swift`, `ios/Hypergravity/App/AppState.swift`, `ios/Hypergravity/Views/NotificationsScreen.swift`, `ios/Hypergravity/Views/ConnectionScreen.swift`, `tests/Tests/SharedTests/GlanceIntentsTests.swift` (new) | `AppState` mirrors `ConnectionConfig` to `WidgetConnectionStore` (wipes on unpair); `PushDelegate` refreshes `GlanceSnapshot` on `kind: "clear"`; `StartSessionIntent`/`AnswerSessionIntent` enforce `.requiresAuthentication`, `requestConfirmation`, `a8-4`'s `DecisionQueue` rules and dispatch targets (calling `POST /api/rules/{rule_id}/steps/{step_run_id}/decide` with `payload_sha256` for held rule steps, tested so rule holds never hit `/do`, and foreground-opening `Route.ruleDetail(rule_id)` for `external_once`/`change_rule`/`uncertain`), live `SessionDetail`, `asks`/`why`, `allow_custom`, no `auto`/`always_allow`, HTTP message send. By hand: run the Shortcuts intents and Spotlight jump on an iPhone. | `tests/Tests/SharedTests/GlanceIntentsTests.swift` |
| 5b | iOS `hypergravity://` link routing and `NewSessionScreen` draft | g8-1b, g8-2, a8-8b, p2-6, n2-7, l2-9 | `ios/Hypergravity/App/HypergravityApp.swift`, `ios/Hypergravity/App/Navigator.swift`, `ios/Hypergravity/App/NewSessionDraft.swift`, `ios/Hypergravity/App/ChatModel.swift`, `ios/Hypergravity/Views/HomeScreen.swift`, `ios/Hypergravity/Views/NewSessionScreens.swift`, `ios/Hypergravity/Views/ChatScreen.swift`, `ios/Hypergravity/Views/EnvPage.swift`, `tests/Tests/SharedTests/GlanceLinkTests.swift` (new) | Routes all `hypergravity://` links (`pair`, `project`, `session`, `new`, `decisions`, `guest`) via `g8-1b`'s `DeepLink.parse`; `NewSessionDraft`/`NewSessionScreen` add editable prompt, `KeyWatch`, source banner, `Clear`, draft-replace confirm, seeding `ChatModel.draft` unsent; `Route.chatEnv(only:)` + `EnvScreen(only:)` handle all `SecretPath.isSecret` links. By hand: open each `hypergravity://` link on an iPhone and confirm routing. | `tests/Tests/SharedTests/GlanceLinkTests.swift` |
| 6 | Mac Desktop widget extension, `ColorStore` group, and snapshot writer | g8-1a, a8-7a, l5-1, l2-2 | `mac/HypergravityMacWidgets/MacWidgetsBundle.swift` (new), `mac/HypergravityMacWidgets/MacStatusWidget.swift` (new), `mac/HypergravityMacWidgets/MacLimitsWidget.swift` (new), `mac/HypergravityMacWidgets/MacCustomAgentWidget.swift` (new), `mac/HypergravityMacWidgets/HypergravityMacWidgets.entitlements` (new), `mac/Hypergravity/Hypergravity.entitlements`, `mac/Hypergravity/Model/GlanceWriter.swift` (new), `shared/Design/Colors.swift`, `mac/project.yml`, `mac/Tests/GlanceWriterTests.swift` (new) | `ColorStore` uses `group.net.oovra.hypergravity.mac` on macOS; extends `a8-7a`'s `mac/Hypergravity/Hypergravity.entitlements` and adds widget entitlements; `mac/project.yml` bundles `shared/Fonts`, `Colors.swift`, `Typography.swift`, `LiveState.swift`, `NotificationCopy.swift`, `GlanceSnapshot.swift`, `AgentWidget.swift`, `GlanceCopy.swift`, `Noise.swift`, `PhoneKeys.swift`, `PushKeyStore.swift`, `WidgetConnectionStore.swift`, and `WidgetClient.swift` on a team-signed widget target (gated off ad-hoc `-` builds); `GlanceWriter` writes scrubbed `GlanceSnapshot` (15 s coalesce) and mirrors loopback credentials. By hand: add the team-signed Mac Desktop widgets and check refresh and redaction. | `mac/Tests/GlanceWriterTests.swift` |
| 7 | Mac App Intents, Spotlight, `hypergravity://` scheme, and Settings | g8-1a, g8-1b, g8-2, g8-6, a8-7b, p2-5, l2-8 | `mac/Hypergravity/Intents/MacHypergravityIntents.swift` (new), `mac/Hypergravity/Intents/MacSpotlightIndex.swift` (new), `mac/project.yml`, `mac/Hypergravity/Info.plist`, `mac/Hypergravity/App/Main.swift`, `mac/Hypergravity/App/Desk.swift`, `mac/Hypergravity/Model/AppModel.swift`, `mac/Hypergravity/Model/WindowModel.swift`, `mac/Hypergravity/Model/Preferences.swift`, `mac/Hypergravity/Views/StartView.swift`, `mac/Hypergravity/Views/EnvPage.swift`, `mac/Hypergravity/Views/SettingsView.swift`, `mac/Tests/GlanceLinkTests.swift` (new) | Registers `CFBundleURLTypes` (`hypergravity`) in `mac/project.yml` and `Info.plist`; `application(_:open:)` routes all links (`pair`, `project`, `session`, `new`, `decisions`, `guest`) via `g8-1b`'s `DeepLink.parse` alongside folder drops (canonical containment check, all `SecretPath.isSecret` files to `EnvSide`/`EnvPage(only:)`, draft-replace confirm on non-empty `window.new.text`, unknown-project notice); 4 Mac App Intents enforce confirmation, `a8-4` eligibility, `asks`/`why`, `allow_custom`, no `auto`/`always_allow`; `GeneralPage` adds privacy toggle and widget slot list. By hand: run the Mac Shortcuts intents, Spotlight jump, and `hypergravity://` links. | `mac/Tests/GlanceLinkTests.swift` |

## 8. What is left out on purpose, and what is not certain

**Left out on purpose:**
- **Separate watchOS app**: Smart Stack Live Activity (`n2-6`), mirrored actionable notifications, and Siri App Intents cover glance, safe yes/no, and spoken answers without a third pairing and crypto target.
- **Widget `Allow`, `Deny`, or Shortcuts `always_allow`**: irreversible approval changes belong inside the app or unlocked notification banners (`n2`).
- **Agent-generated SwiftUI, HTML, or JS widgets**: blocked by WidgetKit signing and execution rules; four fixed native forms cover custom status safely.
- **Prepared-prompt links setting mode, agent, model, or auto-send**: any web page can emit `hypergravity://new`.
- **Auto-opening secret files as plaintext from deep links**: every `SecretPath.isSecret` path opens `EnvPage`/`EnvScreen` with hidden values.

**Dependencies on sibling contracts:**
- `w5` (`workers.md`): `external_mcp.py` currently lists five tools and blocks Hypergravity's own child agents via `Callers`; `g8-2` adds `update_widget` as a sixth tool for external agents, while Hypergravity's own sessions call `hyg widget set`.
- `a8` (`speaking.md`): owns `GET /api/decisions` and `DecisionQueue` (`a8-4`); `g8` shares its eligibility rules in `AnswerSessionIntent` and routes `hypergravity://decisions` via `g8-1b`'s `DeepLink.parse`.
- `p8` (`places.md`): owns `rights.py` (`p8-1`) and routes `hypergravity://guest#...` via `g8-1b`'s `DeepLink.parse`; multi-Mac support adds `macName`/`placeID` to `GlanceSnapshot`.
- `r7` (`rules.md`) and `g7` (`night.md`): rules and the night shift write summaries via `PUT /api/widgets/{slot}`.
- `i8` (`moving-in.md`): wraps `GlanceCopy.swift` and `Copy.swift`/`words.py` last (`i8-2a..2g`).

**Not certain:**
- **Bundle ID and App Group alignment**: `ios/project.yml` uses `net.oovra.hypergravity` (`group.net.oovra.hypergravity`) while `mac/project.yml` uses `net.oovra.hypergravity.mac`; align before release and update App Groups and Keychain groups together.
- **Mac signing and sandbox container**: `mac/project.yml` uses ad-hoc signing (`CODE_SIGN_IDENTITY: "-"`) and `ENABLE_APP_SANDBOX: NO`; ad-hoc builds lack provisioning profiles for App Groups, so `HypergravityMacWidgets` must be gated behind a signed team identity and verified alongside sandboxed-widget-to-unsandboxed-app container access.
- **Widget extension memory budget**: verify `HypergravityWidgets` peak memory stays well under iOS's 30 MB WidgetKit limit once `Noise.swift`, `WidgetConnectionStore`, and `WidgetClient` are linked.
- **Push freshness and APNs budget**: `is_mac_active()` suppression, Low Power Mode silent-push throttling, and `_APNS_PAYLOAD_BUDGET` dropping `limits`/`top` mean widgets may lag while away from the app; neutral `As of <time>` prevents false unreachable claims.
