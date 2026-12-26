# Notifications and the lock screen

## 1. What it is for

Hypergravity tells you when a session needs a decision or hits a problem, on your Mac and on your iPhone, even when the iPhone app is closed. Every alert names what is at stake in plain words, lets you allow safe sandboxed commands or deny any approval right from the banner, asks Face ID after showing the full command when something is at stake, and disappears once answered elsewhere. A Live Activity keeps active counts and the current step on the iPhone Lock Screen, and app badges count only sessions that need you.

Today the Mac app shows local alerts for approvals, questions, and finished runs without stake wording, rate caps, presence awareness, or a Dock badge, and the iPhone app has no push alerts, no Lock Screen Live Activity, and no badge. After this work, you can lock your phone, walk away from your Mac, see live progress on the Lock Screen, approve safe sandboxed commands in one tap, review at-stake or external-agent commands and confirm them with Face ID, and stay undisturbed while you sit at your Mac looking at Hypergravity.

## 2. What one sees

The look stays as it is: near black (`HG.background`), serif (`Newsreader`) only for the word `Hypergravity`, Geist for prose, Geist Mono for code, counts, and clocks, one filled button in `HG.accent`, thin `Rule` dividers instead of boxes or cards, no decorative icons, no in-row badges, and no emoji. App icon and Dock badges show only the count of `needs_you` sessions (`0` hides the badge).

### Mac (window 1,100 pt wide, with macOS notification banner and Settings)

```text
+---------------------------------------------------------------------------------------------------------------+
|  Mac window (1,100 pt)                                                   macOS banner (top right, 344 pt)     |
| +-------------------+---------------------------------+----------------+ +----------------------------------+ |
| | Sidebar (260 pt)  | Conversation (460 pt)           | Approval (380) | | Hypergravity                 now | |
| |                   |                                 |                | | Fix router clash                 | |
| | Hypergravity  (+) | Fix router clash                | Run this       | | Deletes 14 files in dist         | |
| |                   | harbor-api, Codex, own copy     | command?       | | [Review]   [Deny]                | |
| | (o) This Mac      | +55 -3  34 passed  no clash     |                | +----------------------------------+ |
| |     Qwen3 30B     |                                 | rm -rf dist    |                                      |
| |                   | ...                             | && pytest      | Dock tile: [HG icon] (2)             |
| | Needs you         |                                 |                | Menu bar:  [black hole + dot]        |
| | * Fix router ...  | ------------------------------- | Can only write |                                      |
| |   Deletes 14 ...  | * Deletes 14 files in dist      | inside this    | Settings > General > Notifications   |
| | * Rate limits     |   [Allow]  Deny                 | folder.        | ------------------------------------ |
| |   2 of 34 failed  |                                 |                | Notifications                        |
| |                   | Message the agent               | [Allow]  Deny  | [ Needs you | Also ready | Off ]     |
| | Working           |                                 |                | Alerts only when a session waits for |
| | / Importer tests  |                                 |                | your decision or hits a problem.     |
| +-------------------+---------------------------------+----------------+                                      |
+---------------------------------------------------------------------------------------------------------------+
```

### iPhone (393 pt wide: Lock Screen and in-app Notifications screen)

```text
Lock Screen (393 pt)                         In-app NotificationsScreen (393 pt)
+---------------------------------------+    +---------------------------------------+
|              2:14                     |    | <  Notifications                      |
|      Friday, December 25              |    | ------------------------------------- |
|                                       |    |                                       |
|  Dynamic Island (compact):            |    | Alert me                              |
|  [ (*)  1 needs you          0:48 ]   |    | +-----------------------------------+ |
|                                       |    | | Needs you  | Also ready |   Off   | |
|  Live Activity (Lock Screen, 361 pt): |    | +-----------------------------------+ |
|  -----------------------------------  |    | Alerts only when a session waits for  |
|  Hypergravity                   0:48  |    | your decision or hits a problem.      |
|  * 1 needs you, 2 working             |    |                                       |
|  Fix router clash                     |    | ------------------------------------- |
|  Deletes 14 files in dist             |    | While app is closed                   |
|  -----------------------------------  |    | Ready through the relay, encrypted    |
|                                       |    | end to end.                           |
|  Banner (at stake, command summary):  |    |                                       |
|  Fix router clash                now  |    | ------------------------------------- |
|  harbor-api                           |    | Lock Screen                           |
|  Deletes 14 files, and does more      |    | Live Activity shows active work while |
|  -----------------------------------  |    | sessions run or wait for you.         |
|  [ Review ]   [ Deny ]                |    |                                       |
|                                       |    | (Only when OS permission is off:)     |
|  Safe sandboxed command variant:      |    | [ Open Settings ]                     |
|  [ Allow ]  [ Deny ]  [ Always here ] |    +---------------------------------------+
+---------------------------------------+
```

### Parts from top to bottom

| Surface & part | Shows | Route and field | `shared/Design` part |
|---|---|---|---|
| Mac & iOS app badge | Count of `needs_you` sessions (`0` hides) | `GET /api/sessions` (`work.state == "needs_you"`) or `PushPayload.badge` | System badge (`dockTile.badgeLabel`, `setBadgeCount`) |
| Mac menu bar mark | Waiting dot when any session needs you | `AppModel.groups.waiting` (`GET /api/sessions`) | `MenuBarMark` (`MenuBarPanel.swift`) |
| Mac banner | Title, stake or `work.line`, `Allow`/`Deny`/`Always here` or `Review`/`Deny` | `GET /api/sessions` (`work.line`, `work.asks`), `GET /api/pending` | System `UNNotification` (`Notifier.swift`) |
| Mac Settings Notifications | One 3-stop choice, 1-line note, OS permission line if off | `Preferences.notifications` (local) + `UNNotificationSettings` | `MacLabel`, `SegmentRow`, `Rule`, `MacQuietStyle` |
| iOS Dynamic Island | Compact: mark, count, running clock; Expanded: title, `work.line`, clock | Local `AppState`, decrypted `PushPayload`, or `live_state` | `LiveMark` (pure SwiftUI), `TypeStyle.label`, `TypeStyle.monoSmall`, `HG.*` |
| iOS Lock Screen Live Activity | `Hypergravity` (serif), running clock, state counts, top session title and line | Local `AppState`, E2EE `content-available` `box`, or counts-only `live_state` | `TypeStyle.brand`, `TypeStyle.monoSmall`, `LiveMark`, `HG.background` (`ColorStore` App Group) |
| iOS notification banner | Title, project subtitle, stake or `work.line`, action buttons | E2EE `PushPayload` decrypted in `HypergravityNotify` | System `UNNotification` + `NotificationDecrypter` |
| iOS `ConnectionScreen` row | `Notifications` and current choice or OS-off note | `NotificationChoice` + `UNNotificationSettings` | `LinkRowLabel`, `Rule` |
| iOS `NotificationsScreen` | Header, 3-stop choice, 1-line note, closed-app status, Lock Screen note, optional button | `PUT /api/devices/me/push` (`push_ready`, `relay_enabled`, `apns_configured`) | `ScreenHead`, `SectionLabel`, `SegmentRow`, `RowText`, `Rule`, `PillButtonStyle` |

## 3. Every state

| State | What is shown | Button |
|---|---|---|
| Nothing there yet | No Live Activity, no badge, no banners; `NotificationsScreen` shows `Needs you` selected and `Ready through the relay, encrypted end to end.` (on iOS 17.2+, work starting on the Mac starts a Live Activity remotely) | None (or `Allow notifications` on first opt-in) |
| Still looking | Helper connecting or push registering shows `Checking notification status.` on `NotificationsScreen`; Live Activity shows existing counts without flickering | None |
| Helper not reachable | Live Activity passes `staleDate` (15 min) and shows `Can’t reach your Mac`; tapping `Allow`/`Deny` on a banner posts local error `Couldn’t reach your Mac. Open Hypergravity to try again.` | `Try again` (in app) |
| One | Badge `1`; Live Activity shows `1 needs you`, session title, and `work.line`; banner shows `Allow`/`Deny`/`Always here` (safe allowlisted sandboxed command) or `Review`/`Allow` opening full command for Face ID confirm, plus `Deny` (at stake) | `Allow` (or `Review`), `Deny` |
| Many (200) | Badge `200`; Live Activity shows `200 need you` and top-ordered session; bursts coalesce after 2 s or 6/min cap into `4 more sessions need you` | Tap opens list (`Needs you` on top) |
| An error | OS permission off: `Notifications are off in Settings.` with button; relay missing APNs key: `Push notifications aren’t active on the relay yet.`; NSE decrypt error: `Open Hypergravity to view update.`; `409` on action: banner dismissed silently | `Open Settings` (when OS off) |
| A very long name | Session title truncates at word boundary to 48 chars in banner and 1 line in Live Activity; commands over 80 chars, multi-line, or summarized (`stake_and_more`) always use `Review` so nothing hidden is approved | `Review`, `Deny` |
| Large text | `SegmentRow` and `ButtonPair` stack vertically at Accessibility sizes; Live Activity hides secondary `work.line` before clipping counts; banners expand vertically without clipping the stake sentence | Same buttons, full width |
| Phone not on same network | Push travels helper to relay to APNs to NSE; replies go through `MacChannel` over `RelayedLine` (`POST /api/sessions/{id}/do`); if relay is off on Mac, `NotificationsScreen` states `Turn on “Reach this Mac from anywhere” on your Mac for alerts away from home.` | None on iPhone (changed on Mac) |

## 4. What each tap, click and key does

Nothing is started, removed, or sent without the person. Every decision sent from a notification goes over the existing authenticated channel (`POST /api/sessions/{id}/do` with `do`, `why`, and `asks`, or loopback HTTP on the Mac), never through APNs or a relay action route. No command may ever be approved from a banner when part of it is hidden behind a stake summary.

| Control | Does | While under way | On failure |
|---|---|---|---|
| Banner `Allow` (safe: `at_stake == false`, `fits_banner == true`) | Only for short sandboxed allowlisted commands shown verbatim in `body`. Sends `POST /api/sessions/{id}/do` (`do: "allow"`, `why: "approval"`, `asks: id`). On iOS Lock Screen, `.authenticationRequired` unlocks device first. | Action runs in background task (15 s budget); ignores duplicate taps for same `asks` ID. | `409`: clears banner silently. Network error: posts local alert `Couldn’t reach your Mac. Open Hypergravity to try again.` |
| Banner `Always here` (safe command with `may_always`) | Sends `do: "always_allow"`. Helper approves every session in the project waiting on the exact same command and dismisses their alerts. | Same as `Allow`. | Same as `Allow`. |
| Banner `Allow` (`at_stake == true`, `fits_banner == true`) or `Review` (`at_stake == true`, `fits_banner == false`) | On iPhone: `[.authenticationRequired, .foreground]` opens `Route.approvalByID(sessionID:asksID:requiresFaceID: true)` over `HomeApprovalScreen`, loads live `ApprovalRequest` via `GET /api/pending` or `fetchSessionDetail`, displays full command and reach note, enforces `ApprovalGuard.delay` (600 ms), and only after an explicit tap of `Allow` runs a fresh non-cached `FaceCheck` (`cachesResult: false`, `reason: NotificationCopy.faceReason`) before sending `allow`. On Mac: `Review` opens approval in `MainWindow`. | Shows loading state until live `ApprovalRequest` arrives, then `ApprovalScreen` with `isSending` spinner after confirm + Face ID. | Face ID cancelled or failed: nothing sent, screen stays open. No device passcode: `NotificationCopy.noPasscode`. Already answered: shows `Already answered`. |
| Banner `Deny` | Sends `POST /api/sessions/{id}/do` (`do: "refuse"`, `why: "approval"`, `asks: id`). On iOS uses `[.destructive, .authenticationRequired]`. | Background task (15 s budget); clears banner on `200`. | `409`: clears banner silently. Network error: posts local unreachable alert. |
| Banner `Answer` or tap body | Opens the session (`Desk.show(id)` + `look(at:)` on Mac; `Navigator` to `.approvalByID`, `.chatQuestion`, `.chatEnv`, or `.chat` on iPhone) and marks `seen` after 1 s glance (`WorkSteps.glance`). | App foregrounds and loads session state. | Deleted session (`404`): opens `HomeScreen` / `MainWindow` list and removes banner. |
| Tap Live Activity or Dynamic Island | Opens `hypergravity://session/{id}` (or `hypergravity://session` when counts-only). `HypergravityApp.onOpenURL` branches on `url.host?.lowercased()`: `"pair"` continues to `appState.handleIncomingURL(url)`; `"session"` resolves `SessionSummary` from `appState.sessions` or `apiClient.fetchSessionDetail(id:)`, builds `ChatModel(session:appState:tipJar:)`, and pushes `.chat(chat)` on `navigator` (empty ID or `404` calls `navigator.home()`). | App foregrounds and fetches detail if cold-launched. | Deleted session (`404`) or offline cold launch falls back to `navigator.home()`. |
| One choice (`SegmentRow`: `Needs you`, `Also ready`, `Off`) | Saves locally (`Preferences.notifications` on Mac, App Group `UserDefaults` on iPhone). On iPhone, requests OS permission if `.notDetermined` and sends `PUT /api/devices/me/push` (or `DELETE` on `Off`). | Updates choice immediately; syncs in background. | Shows error note with `Try again`; local choice stays saved and syncs on next connect. |
| `Open Settings` | Opens macOS System Settings Notifications pane (`Outside.openNotificationsSettings`) or iOS `UIApplication.openSettingsURLString`. | Leaves app to Settings. | Refreshes `UNNotificationSettings` on return. |
| Mac `⌘J`, `⌘⇧A`, `⌘⇧R`, Dock menu | Existing `AppCommand`: `⌘J` cycles `needs_you` sessions; `⌘⇧A`/`⌘⇧R` act only after `WindowModel.hasSeen(approval)`. | Unchanged. | Unchanged. |

OS permission is never requested before pairing: iOS asks only when you send your first session message on a paired phone (if `.notDetermined`) or tap `Allow notifications` on `NotificationsScreen`, and macOS asks on the first alert when the choice is not `Off`.

Tap check against `docs/plan/README.md`: see what needs you = **0 taps** (Lock Screen Live Activity, banner, badge); know whether it works = **0 taps** (Live Activity running clock, Mac menu bar); say yes or no = **1 tap** on the Lock Screen for safe sandboxed commands (`Allow`, `Deny`, `Always here`), and for at-stake or external-agent commands (`sandboxed == false` per `agents/turn.py:292`) opening the full command plus confirm and fresh Face ID so nothing hidden or unsandboxed runs unread.

## 5. Data

### Existing routes reused
`GET /api/sessions`, `GET /api/sessions/{id}`, `GET /api/pending`, `POST /api/sessions/{id}/do`, `POST /api/sessions/{id}/seen`, `GET /api/devices`, `DELETE /api/devices/{id}`, `DELETE /api/devices/me`, `GET /api/status`, `/ws/sessions/{id}`.

### What the helper still lacks

1. **`Work` and `WorkAsks` (Swift: `Work.Asked`) additions** (`server/hypergravity_server/models.py`, `work.py`, `work_details.py`, `shared/Models/Work.swift`):
   - `Work.event_id: str | None` (`approval:<id>`, `question:<id>`, `secret:<id>`, `work:<session_id>:<why>:<key>`).
   - `WorkAsks.at_stake: bool = False` and `WorkAsks.fits_banner: bool = False` (Swift `Work.Asked`: `atStake`, `fitsBanner`).
   - **Strict allowlist for `is_at_stake(approval, folder)`**: returns `False` ONLY when `approval.tool_name == "run_command"`, `approval.sandboxed is True` (external-agent commands from Claude Code, Codex, and Antigravity set `sandboxed=False` in `agents/turn.py:292` and intentionally remain `at_stake = True`), the command is a single line `<= 80` chars with no tabs/newlines/invisible/bidi chars or shell operators ``[$`<>(){}|;&]`` (except `&&` joining allowlisted segments), and every segment after unwrapping `cd` and `os.path.basename` matches a strict read/check/build/test allowlist (`pytest`, `npm test`, `npm run`, `pnpm test`, `yarn test`, `swift test`, `swift build`, `cargo test`, `cargo check`, `go test`, `make test`, `xcodebuild test`, `ruff`, `eslint`, `tsc`, `ls`, `cat`, `rg`, `git status`, `git diff`, `git log`) with no destructive or inline-exec flags (`-delete`, `-f`, `--force`, `--hard`, `-c`, `-e`, `--eval`). Every other command (including `/bin/rm`, `unlink`, `shred`, `mv`, `dd`, `find -delete`, `git clean`, `git checkout --`, `git restore`, `git -C <dir> push`, `env`/`command`/`sudo`/`xargs` wrappers, `python* -c`, `node -e`, `sh`/`bash`/`zsh -c`, remote transfers `curl`/`wget`/`ssh`/`scp`/`rsync`/`gh`/`npm publish`/`twine`), all file edits, and all `.env` secrets return `at_stake = True`. `_command_at_stake` also normalizes basenames and unwraps `env`/`command`/`sudo`/`xargs`/`git -C <dir>` so stake lines (`Deletes ...`, `Discards uncommitted changes`, `Overwrites ...`, `Sends data to <host>`) cover all of them.
   - **`fits_banner`**: `True` ONLY for single-line `run_command` of `<= 80` chars without tabs/newlines/invisible chars AND where the verbatim command appears in `body` (always `False` for `stake_and_more` or any summary that omits part of the command).
   - **Secret scrubbing**: Every outgoing notification field (`Work.line`, `PushPayload` `title`/`project`/`body`/`live.title`/`live.body`, macOS banner text) passes through `agent.nets.out_of(session_id, text)` (`files/net.py:142-148`, calling `await agent.nets.begin(session_id, folder)` first if `not agent.nets.knows(session_id)`) followed by `files.hiding.without_secrets(text)`, so plain low-entropy `.env` values never leak even without a `KEY=` prefix.
2. **`PUT /api/devices/me/push`** (paired phone only via `MacChannel`; Mac loopback gets `403` so it never collides with `404` older-helper checks):
   - Request: `{"apns_token": "<64+ hex or null>", "live_activity_token": "<hex or null>", "live_activity_start_token": "<hex or null>", "environment": "production", "level": "needs_you"}` (`level`: `"needs_you" | "also_ready" | "off"`, `environment`: `"production" | "sandbox"`).
   - Response (`200`): `{"push_ready": true, "relay_enabled": true, "relay_connected": true, "apns_configured": true, "level": "needs_you"}` (`apns_configured` comes from the relay's `GET /health`, queried on relay connect and cached).
   - Stored in SQLite `device_push(device_id PRIMARY KEY, apns_token, live_activity_token, live_activity_start_token, environment, level, updated_at)`. Deleting a device (`devices.remove`) or rotating pairing secrets deletes its rows immediately.
3. **`DELETE /api/devices/me/push`** (paired phone only; `403` on Mac loopback): clears tokens for this device and returns `{"cleared": true}`.
4. **`POST /api/presence`** (Mac loopback or paired phone; caller identity is `request.scope.get("phone") or "mac"`):
   - Request: `{"active": true, "session_id": "550e8400-...", "idle_seconds": 3}` (`idle_seconds` optional, used by Mac).
   - Response (`200`): `{"ok": true, "ttl_seconds": 60}`. Held in memory only (60 s TTL).
5. **`GET /api/status` and `GET /api/devices` additions**:
   - `GET /api/status` adds `push_ready: bool` and `push_devices: int` (`hyg status` prints one quiet line when paired phones exist).
   - Each device row in `GET /api/devices` adds `has_push: bool`.
6. **Older helper compatibility**:
   - Older helpers answer `404` or `405` (`APIError.isUnknownCall`) to `PUT/DELETE /api/devices/me/push` and `POST /api/presence`. The iPhone app stops retrying push registration until reconnect, shows `Update Hypergravity on your Mac for notifications while closed.`, and still runs local Live Activities and badges while open.
   - Missing `at_stake`/`fits_banner` decode safely to `atStake = true, fitsBanner = false` (always `Review`, never blind `Allow`). Older apps ignore new optional JSON fields.

### Delivery, suppression, deduplication, and rate caps

- **Closed-app triggering**: In `work_keeper.py`, decouple `tell()` notification dispatch and `_is_stale()` git re-checks from `broadcaster.has_listeners(session_id)` whenever any paired phone has push enabled or Mac local notifications are active, so `checks_failed`, `clash`, `lost`, `failed`, `not_landed`, and `ready` fire with all windows and apps closed.
- **Deduplication**: SQLite `notification_events(event_id PRIMARY KEY, session_id, why, sent_at, resolved_at)` (pruned after 7 days) prevents any event from firing twice across helper restarts, paired with per-event `apns-collapse-id` (`sha256(secret || event_id)[:16]` on `alert` pushes) so APNs collapses retries before delivery (no NSE-side dropping and no restricted `com.apple.developer.usernotifications.filtering` entitlement). Mac `Notifier` deduplicates locally by `event_id`.
- **Dismissal**: Resolving an approval/question/secret, calling `POST /api/sessions/{id}/seen`, starting a new run, or deleting a session sets `resolved_at`. Mac `Notifier` removes those IDs locally. On iPhone, `HypergravityNotify` stores `payload.eventID` in `content.userInfo["event_id"]`; both NSE sweeping (of `dismiss_ids` in the next alert `box`) and app foreground reconciliation call `getDeliveredNotifications()`, match `notification.request.content.userInfo["event_id"] as? String` against `dismiss_ids` (or resolved IDs), and pass the matched system `notification.request.identifier` strings to `removeDeliveredNotifications(withIdentifiers:)`. The helper also sends a coalesced E2EE `background` push (`kind: "clear"`, `dismiss_ids`, `badge`).
- **Quiet at the Mac**: While Mac presence is `active == true`, `idle_seconds < 60`, and within the 60 s TTL, the helper suppresses iPhone alert pushes (still sending silent `clear` and Live Activity updates). Mac `Notifier` stays quiet for `session_id == desk.current?.sessionID` while `NSApplication.shared.isActive`. While a phone's presence is `active == true`, the helper suppresses alert pushes to that phone.
- **Coalescing and rate caps**: Non-approval events (`checks_failed`, `clash`, `failed`, `stopped`, `limit`, `not_landed`, `ready`) coalesce over 2 s; `approval`, `question`, `secret`, and `lost` send immediately. Per session: at most 1 alert per 15 s (reset immediately when the prior approval/question is answered). Per device: at most 6 alert pushes/min and 30/hour; overflow collapses into one summary alert (`4 more sessions need you`) at the end of the 60 s window. Live Activity pushes: at most 1 per 15 s (immediate on `needs_you` or `idle`). Silent `clear` pushes: coalesced 1 s, at most 1 per 5 s.

### End-to-end encryption (`PushBox` v1)

Reuses the exact X25519 + HKDF-SHA256 + AES-256-GCM primitives from `noise.py` and `Noise.swift`, and the keys already exchanged during pairing (`mac_key`, `phone_pub`, and per-device `secret`):

- Mac generates fresh ephemeral X25519 key `ek` (`epk = public(ek)`, 32 B) per push.
- `ss_e = X25519(ek, phone_pub)`, `ss_s = X25519(mac_priv, phone_pub)`.
- `key = HKDF-SHA256(ikm = ss_e || ss_s || secret, salt = epk, info = b"HG3 push v1:" + mac_pub + phone_pub)` (32 B).
- `aad = b"HG3P\x01" + epk`, `nonce = bytes(12)` (safe because `ek` is fresh per push).
- `box = base64url_nopad(b"\x01" + epk + AES256GCM(key, nonce, json_utf8, aad))`.
- `AppState.init` (and `sceneDidBecomeActive` if missing) plus `pair()` mirror `ConnectionConfig` keys into `PushKeyStore` in the shared Keychain Access Group (`kSecAttrAccessibleAfterFirstUnlockThisDeviceOnly`) so already-paired Step 1 phones decrypt pushes without re-pairing; unpair/disconnect wipes it. `HypergravityNotify` reads `PushKeyStore` and opens `box` with the mirrored DH.

```json
{
  "v": 1,
  "kind": "alert",
  "event_id": "approval:7f3a1c",
  "session_id": "550e8400-e29b-41d4-a716-446655440000",
  "title": "Fix router clash",
  "project": "harbor-api",
  "body": "Deletes 14 files in dist, and does more",
  "why": "approval",
  "asks_id": "7f3a1c",
  "at_stake": true,
  "fits_banner": false,
  "may_always": false,
  "badge": 2,
  "quiet": false,
  "dismiss_ids": ["approval:6a1b2c"],
  "live": {"needs_you": 2, "working": 1, "ready": 0, "started_at": "2026-12-25T21:13:12Z"}
}
```

A silent clear payload uses `"kind": "clear"` with `dismiss_ids`, `badge`, and optional `live` (`title`, `body`, `needs_you`, `working`, `ready`, `started_at`) so a woken app updates the Live Activity with decrypted text. Because Apple's ActivityKit does not run a Notification Service Extension on `apns-push-type: liveactivity` pushes, direct `liveactivity` APNs pushes (`start`, `update`, `end`) carry counts and phase only (`live_state`: `{"needs_you": 2, "working": 1, "ready": 0, "phase": "needs_you", "updated_at": 1766706000, "started_at": 1766705952}`), never titles, file names, or commands.

### Relay push route and APNs stand-in (`relay/`)

- Routes on `relay/src/index.ts` (reached via the helper's `wormhole_url` base):
  - `GET /health` adds `"apns_configured": boolean` (true when `APNS_KEY_P8`, `APNS_KEY_ID`, `APNS_TEAM_ID`, and `APNS_BUNDLE_ID` are set, or `APNS_MOCK_URL` is set).
  - `POST /v1/push/{roomId}` verifies `X-Wormhole-Host-Auth` inside `WormholeRoom` (`constructor(state: DurableObjectState, env: Env)`) via `timingSafeEqualHex` against `room_state_v2.hostHash` (`401`/`403` on mismatch, `429` over 60/min per room). If `room_state_v2` does not exist yet (e.g., right after rotation or 30-day alarm expiry before host connect), returns `404 {"status": "room_not_ready"}`; the helper reconnects its host WebSocket to bind `room_state_v2` and retries once connected.
- Request body: `{"apns_token", "environment": "production" | "sandbox", "push_type": "alert" | "background" | "liveactivity", "live_event": "start" | "update" | "end" | null, "priority": 10 | 5, "collapse_id": "<16-hex>", "expiration": 1766706000, "box": "<base64url or null>", "live_state": null | {...}}`.
- `collapse_id` is `sha256(secret || event_id)[:16]` for `alert`, `sha256(secret || session_id)[:16]` for `background`, and `sha256(secret || "live")[:16]` for `liveactivity`.
- `relay/wrangler.jsonc` sets `"vars": { "APNS_BUNDLE_ID": "net.oovra.hypergravity" }`. Every APNs POST sends required `apns-topic`: `$APNS_BUNDLE_ID` for `alert`/`background`, and `$APNS_BUNDLE_ID.push-type.liveactivity` for `liveactivity`.
- Relay APNs body: for `alert`, `{"aps": {"mutable-content": 1, "alert": {"title": "Hypergravity", "body": "Open to view update."}, "sound": "default"}, "box": box}`; for `background`, `{"aps": {"content-available": 1}, "box": box}`; for `liveactivity`, `{"aps": {"timestamp": ..., "event": live_event, "content-state": live_state}}` plus `"attributes-type": "HypergravityActivityAttributes", "attributes": {}` when `live_event == "start"` (strictly rejecting any string field in `live_state` beyond `phase`).
- **Stand-in without an Apple key**: `relay/src/push.ts` selects `RealApnsSink` when `APNS_KEY_P8`, `APNS_KEY_ID`, `APNS_TEAM_ID`, and `APNS_BUNDLE_ID` are set (ES256 WebCrypto JWT cached 45 min, HTTP/2 `fetch` to `api.push.apple.com` or `api.sandbox.push.apple.com`), else `MockApnsSink` when `APNS_MOCK_URL` is set (same `/3/device/<token>` POST and APNs headers to a local test server), else returns `503 {"status": "not_configured"}`. On APNs `410` or `BadDeviceToken`, relay returns `410 {"status": "unregistered"}` and the helper clears that token. In helper tests, `HYPERGRAVITY_PUSH_URL` overrides the relay push URL directly.

### Xcode targets and entitlements (`ios/project.yml`)

- **`Hypergravity`** (`net.oovra.hypergravity`): add `Hypergravity.entitlements` (`aps-environment: development`, `com.apple.security.application-groups: [group.net.oovra.hypergravity]`, `keychain-access-groups: [$(AppIdentifierPrefix)net.oovra.hypergravity.shared]`), `Info.plist` keys `NSSupportsLiveActivities: true`, `UIBackgroundModes: [remote-notification]`, updated `NSFaceIDUsageDescription`, and embed both extensions.
- **`HypergravityNotify`** (`net.oovra.hypergravity.notify`, `app-extension`, `com.apple.usernotifications.service`): same App Group and Keychain Access Group; compiles ONLY `HypergravityNotify/`, `Noise.swift`, `PhoneKeys.swift`, `PushKeyStore.swift`, `PushBox.swift`, `PushModels.swift`, `NotificationPolicy.swift` (depends only on `PushModels`, `LiveState`, `NotificationCopy`), `NotificationDecrypter.swift`, and standalone `NotificationCopy.swift` (excludes `Copy.swift` and app models to stay well under the 24 MB NSE limit).
- **`HypergravityWidgets`** (`net.oovra.hypergravity.widgets`, `app-extension`, `com.apple.widgetkit-extension`): same App Group; compiles ONLY `HypergravityWidgets/` (pure-SwiftUI `LiveMark` instead of `Turning.swift` because WidgetKit cannot archive `UIViewRepresentable`, plus `Text(startedAt, style: .timer)`), `LiveState.swift`, standalone `NotificationCopy.swift`, `Colors.swift` (reads palette from App Group `UserDefaults`), `Typography.swift`, and `shared/Fonts/`.

### What the owner has to do (ten steps)

1. Sign in to `developer.apple.com` with the Apple Developer account that signs Hypergravity.
2. Under Identifiers, enable Push Notifications and App Groups (`group.net.oovra.hypergravity`) on `net.oovra.hypergravity`.
3. Register `net.oovra.hypergravity.notify` and `net.oovra.hypergravity.widgets` with that same App Group.
4. Under Keys, create one key, tick Apple Push Notifications service (APNs), and download the `.p8` file once.
5. Copy the 10-character Key ID from that page and your 10-character Team ID from Membership details.
6. In `relay`, run `npx wrangler secret put APNS_KEY_P8` and paste the `.p8` file contents.
7. Run `npx wrangler secret put APNS_KEY_ID` and `npx wrangler secret put APNS_TEAM_ID` with those two IDs.
8. Confirm `APNS_BUNDLE_ID` in `relay/wrangler.jsonc` matches your iOS bundle ID, then run `npx wrangler deploy` in `relay`.
9. In `ios`, run `xcodegen generate`, open `Hypergravity.xcodeproj`, and select your team on all three targets.
10. Run on a physical iPhone (Simulators cannot receive APNs pushes), close the app, and trigger an approval to verify.

## 6. Words

All draft texts follow `docs/voice.md` (US English, sentence case, curly apostrophes and quotes, no periods on headings, status lines, or buttons, periods on notes and errors). Helper strings live in `server/hypergravity_server/words.py`; app strings live in standalone `enum NotificationCopy` in `shared/Design/NotificationCopy.swift` (`import Foundation` only so both extensions compile it without `Copy.swift`).

| Place | Draft | Max |
|---|---|---|
| `NotificationCopy.title` (iOS & Mac section heading) | `Notifications` | 20 |
| `NotificationCopy.alertMe` (iOS `NotificationsScreen` section) | `Alert me` | 16 |
| `NotificationCopy.needsYou` (choice 1) | `Needs you` | 14 |
| `NotificationCopy.alsoReady` (choice 2) | `Also ready` | 14 |
| `NotificationCopy.off` (choice 3) | `Off` | 10 |
| `NotificationCopy.needsYouNote` (note under choice 1) | `Alerts only when a session waits for your decision or hits a problem.` | 90 |
| `NotificationCopy.alsoReadyNote` (note under choice 2) | `Alerts when a session needs you or finishes ready for review.` | 90 |
| `NotificationCopy.offNote` (note under choice 3) | `No alerts or badges on this device.` | 60 |
| `NotificationCopy.closedHeading` (iOS subheading) | `While app is closed` | 24 |
| `NotificationCopy.readyRelay` (iOS closed-app status) | `Ready through the relay, encrypted end to end.` | 70 |
| `NotificationCopy.checking` (iOS closed-app status) | `Checking notification status.` | 50 |
| `NotificationCopy.relayOff` (iOS closed-app status) | `Turn on “Reach this Mac from anywhere” on your Mac for alerts away from home.` | 100 |
| `NotificationCopy.relayNoKey` (iOS closed-app status) | `Push notifications aren’t active on the relay yet.` | 70 |
| `NotificationCopy.oldMac` (iOS closed-app status) | `Update Hypergravity on your Mac for notifications while closed.` | 80 |
| `NotificationCopy.osOff` (iOS & Mac permission denied) | `Notifications are off in Settings.` | 50 |
| `NotificationCopy.openSettings` (button) | `Open Settings` | 16 |
| `NotificationCopy.enable` (button, `.notDetermined`) | `Allow notifications` | 22 |
| `NotificationCopy.lockHeading` (iOS subheading) | `Lock Screen` | 20 |
| `NotificationCopy.lockNote` (iOS Live Activity note) | `Live Activity shows active work while sessions run or wait for you.` | 90 |
| `NotificationCopy.fallbackBody` (NSE decrypt failure) | `Open Hypergravity to view update.` | 50 |
| `NotificationCopy.actionFailed` (iOS unreachable reply) | `Couldn’t reach your Mac. Open Hypergravity to try again.` | 80 |
| `NotificationCopy.faceReason` (`LAContext` prompt) | `Confirm this approval` | 40 |
| `NotificationCopy.noPasscode` (iOS approval Face ID error) | `Set a passcode on this iPhone to approve this action.` | 70 |
| `NSFaceIDUsageDescription` (`ios/project.yml`) | `Face ID confirms approvals with something at stake and protects hidden values in .env.` | 100 |
| `NotificationCopy.liveNeedsYou(1)` (Live Activity, singular) | `1 needs you` | 20 |
| `NotificationCopy.liveNeedsYou(n)` (Live Activity, plural) | `200 need you` | 20 |
| `NotificationCopy.liveWorking(n)` (Live Activity, count) | `3 working` | 20 |
| `NotificationCopy.liveStale` (Live Activity after 15 min) | `Can’t reach your Mac` | 30 |
| `words.sends_data(host)` (helper stake line) | `Sends data to example.com` | 60 |
| `words.many_need_you(n)` (coalesced banner) | `4 more sessions need you` | 40 |
| `words.many_ready(n)` (coalesced banner) | `4 sessions ready` | 40 |
| `hyg status` push line (ready, 1 or many) | `Push alerts ready for 1 iPhone.` | 50 |
| `hyg status` push line (not ready) | `Push alerts waiting on the relay.` | 50 |

## 7. Pieces to build

Waves 1 and 2 maximize parallelism by touching disjoint files. Every decision stands in view-independent types in `shared/Notifications/`, `mac/Hypergravity/Model/`, or `server/hypergravity_server/notifications.py`.

1. **Shared push crypto, models, and notification logic** *(Wave 1, depends on: none)*
   - Done when: `PushBox` seals/opens v1 payloads matching the shared vector; `NotificationPolicy` (depending only on `PushModels`, `LiveState`, `NotificationCopy`) decides categories, Face ID gating, and `LiveState` reductions; `WorkNotifications` adapts `Work`/`SessionSummary`; `Work.Asked`, `Work.eventID`, and `ServerStatus` decode new fields; `ColorStore` mirrors iOS palette settings to App Group `UserDefaults`; `SegmentRow` accepts `minHeight`.
   - Files: `shared/Notifications/PushBox.swift`, `PushModels.swift`, `NotificationPolicy.swift`, `WorkNotifications.swift`, `LiveState.swift`, `shared/Models/Work.swift`, `shared/Models/ProtocolModels.swift`, `shared/Design/NotificationCopy.swift`, `shared/Design/Colors.swift`, `shared/Design/Rows.swift`, `tests/Package.swift`, `tests/Tests/SharedTests/NotificationsTests.swift`, `tests/Tests/SharedTests/push_vector.json`.
   - Tests: `swift test` in `tests/` (crypto round-trip, tamper rejection, vector match, `atStake` -> Face ID, `fitsBanner == false` -> `Review`, badge counts only `needs_you`, 200-session overflow, stale Live Activity, older-helper decoding defaults).

2. **Relay push endpoint and APNs stand-in** *(Wave 1, depends on: none)*
   - Done when: `GET /health` reports `apns_configured`, `WormholeRoom(state, env)` enforces host auth and 60/min room cap, returns `404 room_not_ready` before `room_state_v2` exists, sends `apns-topic` from `APNS_BUNDLE_ID` (`$APNS_BUNDLE_ID` vs `.push-type.liveactivity`), supports `liveactivity` `start`/`update`/`end` while rejecting plaintext fields, routes to `RealApnsSink` or `MockApnsSink`, and returns `503 not_configured` or `410 unregistered`.
   - Files: `relay/src/index.ts`, `relay/src/push.ts`, `relay/wrangler.jsonc`, `relay/src/push.test.ts`.
   - Tests: `npm run typecheck` and relay tests against a local stand-in APNs server (host WebSocket binds room, unbound room returns `404`, `apns-topic` headers, `/health` `apns_configured`, `live_state` rejection, `410`/`503`).

3. **Helper push service, stakes, presence, and routes** *(Wave 1, depends on: none)*
   - Done when: `PUT/DELETE /api/devices/me/push` (with `live_activity_start_token`), `POST /api/presence`, relay `/health` `apns_configured` probe, `404 room_not_ready` reconnect retry, strict allowlist `is_at_stake`, basename/wrapper `_command_at_stake`, verbatim `fits_banner`, `agent.nets.out_of` + `without_secrets` scrubbing, `work_keeper.py` closed-app `tell`/`_is_stale` decoupling from `has_listeners`, SQLite dedup, Mac-active suppression, rate caps, `clear` + `410` cleanup, and `hyg status` pass against a fake APNs stand-in.
   - Files: `server/hypergravity_server/push_crypto.py`, `notifications.py`, `relay.py`, `work_details.py`, `work.py`, `work_keeper.py`, `models.py`, `db.py`, `devices.py`, `local_api.py`, `main.py`, `words.py`, `hyg/commands.py`, `server/tests/test_notifications.py`.
   - Tests: `pytest` in `server/tests/` (cross-language `push_vector.json`, `/bin/rm -rf .`, `git clean -fdx`, `git checkout -- .`, `git -C . push --force`, `python3 -c '...'` all `at_stake=True`, `stake_and_more` `fits_banner=False`, `sandboxed=False` `at_stake=True`, closed-app `WorkKeeper` firing with zero listeners, plain `.env` value `winter2026` redacted without `KEY=` prefix, dedup across restart, Mac active `<60 s`, 2 s coalescing, 6/min cap, `Always here` multi-dismissal, `410` removal, `403` on Mac calling `/devices/me/push`).

4. **Mac notifications, Dock badge, presence, and one-choice settings** *(Wave 2, depends on: 1, 3)*
   - Done when: testable logic lives in `mac/Hypergravity/Model/` (`MacNotificationState`, `MacPresenceModel`) so `HypergravityTests` stays headless (`mac/project.yml:62-70`); `Notifier` and `Presence` stay thin wrappers; `Notifier` uses `event_id`, stake words, `Always here` on safe allowlisted commands, `Review` on at-stake, full dismissal, and `needs_you`-only Dock badge; `PairedPhone` decodes `hasPush`; `GeneralPage` replaces old `NotifyWaiting`/`NotifyDone` flags with one 3-stop `SegmentRow`.
   - Files: `mac/Hypergravity/Model/MacNotificationState.swift`, `MacPresenceModel.swift`, `Preferences.swift`, `AppModel.swift`, `MacAPI.swift`, `SessionLists.swift`, `Pairing.swift`, `mac/Hypergravity/App/Notifier.swift`, `Presence.swift`, `Main.swift`, `Desk.swift`, `Outside.swift`, `mac/Hypergravity/Views/SettingsView.swift`, `mac/Tests/NotificationTests.swift`.
   - Tests: `xcodebuild test` (`HypergravityTests` in `mac/`).

5. **iOS project targets, shared Keychain store, and Notification Service Extension** *(Wave 2, depends on: 1)*
   - Done when: `ios/project.yml` defines `HypergravityNotify` and `HypergravityWidgets` with clean extension-only source lists (`NotificationCopy.swift`, no `Copy.swift`), `PushKeyStore` reads/writes the shared Keychain group, and `NotificationService` decrypts `box`, writes `event_id` into `content.userInfo["event_id"]`, sets badge/category/sound, and sweeps `dismiss_ids` by matching `userInfo["event_id"]` from `getDeliveredNotifications()` to system `request.identifier`.
   - Files: `ios/project.yml`, `ios/Hypergravity/Hypergravity.entitlements`, `ios/HypergravityNotify/*`, `shared/Networking/PushKeyStore.swift`, `shared/Notifications/NotificationDecrypter.swift`, `tests/Tests/SharedTests/PushDecrypterTests.swift`.
   - Tests: `swift test` in `tests/` (decryption, unknown key fallback, `userInfo["event_id"]` tagging, `dismiss_ids` matching random system request identifiers).

6. **iOS Live Activity and Widget Extension** *(Wave 3, depends on: 1, 5)*
   - Done when: Lock Screen Live Activity and Dynamic Island (compact, minimal, expanded) render `LiveState` with App Group `ColorStore` colors, bundled fonts, pure-SwiftUI `LiveMark`, `Text(startedAt, style: .timer)`, and `staleDate` fallback; `LiveActivityController` observes `pushTokenUpdates` and `@available(iOS 17.2, *) pushToStartTokenUpdates`.
   - Files: `ios/HypergravityWidgets/*`, `ios/Hypergravity/App/LiveActivityController.swift`, `tests/Tests/SharedTests/LiveActivityStateTests.swift`.
   - Tests: `swift test` in `tests/`.

7. **iPhone push wiring, Lock Screen actions with Face ID, deep links, badge, presence, and settings** *(Wave 4, depends on: 1, 3, 5, 6)*
   - Done when: `AppState` mirrors keys to `PushKeyStore` in `init`, `sceneDidBecomeActive`, and `pair` (and wipes on unpair); registers APNs, update, and start tokens via `PUT /api/devices/me/push`; handles safe banner `Allow`/`Deny`/`Always here` over `MacChannel`; opens `Route.approvalByID` -> `HomeApprovalScreen` for at-stake banner taps with `ApprovalGuard.delay` and parameterized non-cached `FaceCheck`; branches `HypergravityApp.onOpenURL` on `url.host` (`"pair"` vs `"session"` with `fetchSessionDetail` fallback); reconciles delivered notifications via `userInfo["event_id"]`; reports `POST /api/presence`; exposes `NotificationsScreen` from `ConnectionScreen`.
   - Files: `ios/Hypergravity/App/HypergravityApp.swift`, `PushDelegate.swift`, `AppState.swift`, `Navigator.swift`, `ios/Hypergravity/Views/ConnectionScreen.swift`, `NotificationsScreen.swift`, `EnvPage.swift`, `DecisionScreens.swift`, `shared/Networking/PushCalls.swift`, `tests/Tests/SharedTests/NotificationActionTests.swift`.
   - Tests: `swift test` in `tests/` (URL routing `"pair"` vs `"session"`, `FaceCheck` non-caching policy, banner action dispatch, `userInfo["event_id"]` reconciliation).

## 8. What is left out on purpose, and what is not certain

**Left out on purpose:**
- Per-project notification overrides, quiet-hours schedules, and custom sounds: macOS and iOS Focus modes already cover schedules, and one 3-stop choice keeps settings on one screen.
- One-tap background `Allow` for external-agent commands (Claude Code, Codex, Antigravity): they arrive with `sandboxed=False` (`agents/turn.py:292`) outside Hypergravity's Seatbelt sandbox, so they always show the full command and require Face ID on iPhone (or `Review` on Mac).
- Inline text-reply fields on Lock Screen notifications for questions or `.env` keys: secrets must never enter notification UI, and questions need options and context in the app.
- Direct `Allow` from banners for multi-line commands, commands over 80 chars, hidden summaries (`stake_and_more`), invisible characters, or file diffs: nothing hidden may be approved without reading it whole.
- NSE-side duplicate dropping via Apple's restricted `com.apple.developer.usernotifications.filtering` entitlement: helper SQLite dedup and per-event `apns-collapse-id` avoid duplicate alerts without special Apple entitlement approval.
- Session titles or commands inside `apns-push-type: liveactivity` payloads: Apple skips the NSE on `liveactivity` pushes, so putting text there would let the relay read work content.
- Interactive buttons inside the Live Activity itself: the Lock Screen notification directly beneath it already offers actions, so duplicating them adds clutter and mis-taps.
- Widgets, Apple Watch, Shortcuts, and batched "All decisions in a minute": planned for Step 8 (`docs/plan/README.md`).

**Not certain:**
- iOS may throttle `content-available: 1` silent pushes under Low Power Mode or after long idle periods, delaying remote dismissal or title updates on the Live Activity; `apns-collapse-id`, NSE `dismiss_ids` sweeping via `userInfo["event_id"]`, counts-only `liveactivity` updates, and foreground reconciliation cover the gap.
- `ios/project.yml` currently uses bundle ID `net.oovra.hypergravity` while `mac/project.yml` uses `net.oovra.hypergravity.mac`; if the iOS bundle ID moves to `net.oovra.hypergravity` before release, the App Group, Keychain group, extension IDs, and `relay/wrangler.jsonc` `APNS_BUNDLE_ID` must move together.
- Remote Live Activity start (`live_activity_start_token`) requires iOS 17.2+; on iOS 17.0-17.1, a Live Activity starts once the person opens the iPhone app while work is active.
- Cloudflare Workers HTTP/2 connection reuse to APNs under burst load needs a real-device check once the owner stores the `.p8` key.
