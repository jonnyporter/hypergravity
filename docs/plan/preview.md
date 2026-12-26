# Step 6 contract: preview, pointing, simulators, and proof

Second part of step 6 in [README.md](README.md) (short name: `v6`). Covers the Preview page beside the conversation, pointing at elements, browser and simulator control for agents, single-site sign-in takeover, iPhone preview over the existing encrypted channel, and before-and-after proof inside `ChecksView`.

## 1. What it is for

Preview shows the app being built right beside the conversation, opens its local address as soon as the project starts a server, reloads when files change, and lets a person point at elements to put them straight into the next message. It also shows booted iOS simulators with live video and taps, and lets Hypergravity capture tied before-and-after pictures and recordings as proof inside `ChecksView`. On the iPhone app, the preview of the Mac's project server travels over the existing Wi-Fi, Tailscale, or relay connection and never opens any other port on the Mac.

Today a person has to switch to another browser or Simulator window, describe broken elements in prose, paste screenshots by hand, and trust an agent's claim about how the UI looks.

## 2. What one sees

No fifth top-level place is added. Preview is a `SidePanel` tab on Mac (after `Checks`, opened with `⌘⌥7` or automatically once per new project port) and a pushed route on iPhone (`PreviewScreen`), while proof lives inside `ChecksView` (`shared/Transcript/ChecksView.swift`). Visual rules match the app: `HG.background` near black, `TypeStyle.brand` serif only for `Hypergravity`, `HG.accent` only for the one filled button per screen, thin `Rule()` lines instead of boxes, no cards, no decorative icons, no badges, and no emoji.

### Mac (1,100 pt wide: 269 pt `Sidebar`, 391 pt `ConversationView`, 440 pt `SidePanel`)

```text
+-----------------------+---------------------------------+------------------------------------+
| Hypergravity      (+) | Checkout flow                   | Changes Checks Preview Files Env x |
|                       | harbor-web, Codex, own copy     |------------------------------------|
| (O) This Mac          | +48 -12  14 passed  not in main | < > Reload  http://127.0.0.1:5173  |
|     Qwen3 30B         |---------------------------------| App  Simulator   Find  Auto-reload |
|     18.4 of 36 GB     | [Ask] Move Save next to Cancel. |------------------------------------|
|                       |                                 | Window  Tablet  Phone  100%        |
| Needs you             | (v) Changed Checkout.tsx        | Point   Record  Sign-in  Proof     |
| * Checkout flow   2m  |                                 |------------------------------------|
|   Waiting to open     |                                 |                                    |
|   docs.stripe.com     |                                 |   Checkout                         |
|                       |                                 |   Total: $42.00                    |
| Ready                 |                                 |                                    |
| o Header contrast 8m  |                                 |   +------+  +--------+             |
|   Proof ready, 14 ok  |                                 |   |Cancel|  |  Save  |< thin frame |
|                       |                                 |   +------+  +--------+             |
| Working               |                                 |                                    |
| ~ Cart totals    0:42 |                                 |   (Checks tab, Proof section:)     |
|   Looking at preview  |---------------------------------|   Before        |        After     |
|                       | • Waiting to open               |   [old layout]  |  [new layout]    |
| Done                  |   docs.stripe.com  [Allow site] |                 |< drag line       |
| v Login form     11h  | 1 pin: The button Save,         |   Out of date after edits.         |
|   18 lines in main    |   Checkout.tsx:41            x  |                                    |
|                       | +-----------------------------+ |------------------------------------|
| Search   Phone paired | | Make it indigo              | | App running on port 5173           |
|                       | | Agent  Codex  copy  [Send]  | | Console: 0 errors, 1 failed load   |
+-----------------------+---------------------------------+------------------------------------+
```

### iPhone (393 pt wide)

```text
+---------------------------------------+     +---------------------------------------+
| <  Checkout flow            Preview   |     | <  Checkout flow                      |
|    harbor-web, Codex, own copy        |     |    127.0.0.1:5173 over relay          |
|---------------------------------------|     |---------------------------------------|
| +48 -12  14 passed  proof  main       |     | App | Simulator    Reload    Find     |
|---------------------------------------|     |---------------------------------------|
| (v) Changed Checkout.tsx              |     | Fit  Phone  Desktop   100%    Point   |
|---------------------------------------|     |---------------------------------------|
| • Waiting to open docs.stripe.com     |     |                                       |
|   [          Allow site            ]  |     |   Checkout                            |
|   Deny                                |     |   Total: $42.00                       |
|---------------------------------------|     |                                       |
| 1 pin: The button Save,               |     |   [Cancel]  [ Save ]                  |
|   Checkout.tsx:41                  x  |     |                                       |
| +-----------------------------------+ |     |---------------------------------------|
| | Make it indigo                    | |     | Proof   Console: 0 errors, 1 failed   |
| | Agent v  Codex v          [Send]  | |     | Sign-in import runs on your Mac.      |
| +-----------------------------------+ |     +---------------------------------------+
+---------------------------------------+
```

### Parts from top to bottom

| Part | Shows | Source (route and field) | `shared/Design` / view part |
| --- | --- | --- | --- |
| `Preview` tab / header button | Opens `PreviewPage` (Mac) or `PreviewScreen` (iPhone); `Checks` fact notes proof | `GET /api/running`, `GET /api/sessions/{id}/preview`, `work.checks.has_proof`, `work.proof.has_proof` | `TopBar` / `ScreenHead`, `MacQuietStyle` / `QuietButtonStyle`, `FactLine` |
| Address and history bar | Back, forward, reload, editable URL (project port or approved origin), `Find` | `GET /api/sessions/{id}/preview` (`url`, `port`, `allowed_origins`) | `TextField` (`.monoSmall`), `Chevron`, `Rule`, `CloseButton` |
| Mode and reload bar | `App` / `Simulator` segment, `Find`, `Auto-reload` switch (Mac) | `GET /api/simulators` (`simulators[]`), local `autoReload` | `SegmentRow`, `SwitchStyle` / `MacSwitchStyle`, `Rule` |
| Viewport and tool row | `Window` / `Tablet` (768x1024) / `Phone` (390x844), zoom (`75%`, `100%`, `125%`, `150%`), `Point`, `Record`, `Sign-in`, `Proof` | `PreviewSize` / `PreviewZoom`, `PreviewController` | `SegmentRow`, `MacQuietStyle` / `QuietButtonStyle`, `Rule` |
| Live surface | `WKWebView` (Mac direct or iPhone `hg-preview://` scheme handler) or booted Simulator frame; thin `1 px` `HG.accent` frame while pointing | Project server, `/api/sessions/{id}/preview/proxy/{port}/...`, `/ws/sessions/{id}/preview/stream` | `PreviewWebView`, `SimulatorView`, `PreviewPointerScript` |
| Status strip | Running port, console error count, failed request count, recording timer, taint cue (`After reading <host>`) | `PreviewController` buffer, `work.outside_read` (`t5-2b`) | `TypeStyle.monoSmall`, `RunningClock`, `StatusMark`, `Rule` |
| Message box pins | Compact rows of pointed elements (`The button Save, Checkout.tsx:41` or words, size, crop thumbnail) with `×`; max 8 per message | `Conversation.pins` / `ChatModel.pins` -> `ChatMessage.pins` | `PinLine`, `Rule`, `CloseButton`, `TypeStyle.monoSmall` |
| Transcript pins | Quiet monospace lines above user message bubble; clicking source path opens file at line via `FileDoor` | `ChatMessage.pins` | `PinLine`, `SentMessage` (`Bubbles.swift`) |
| `Proof` section / standalone view | Side-by-side `Before` and `After` images with draggable `1 px` vertical line, optional recording player, `Out of date after edits` dim state; opens directly from `Preview` on non-Git folders and clean Git repos with no Git wording | `GET /api/sessions/{id}/checks` (`proof`), `GET /api/sessions/{id}/proof`, `GET /api/sessions/{id}/proof/{artifact_id}` | `ProofView`, `SectionLabel`, `Rule`, `WorkProblem`, `WorkButtons` |

## 3. Every state

| State | Shown | Button |
| --- | --- | --- |
| Nothing there yet | `No running app found for this project.` (`Proof` still opens from `Preview` on Mac and iPhone when `work.checks` is absent) | `Enter address` (Mac), `Open simulator` (when booted), or `Proof` |
| Still looking | `Looking for a running app` with `OrbitRing`; Simulator tab shows `Checking booted simulators` | None |
| Helper not reachable | Mac: `HelperNotice` above paused last frame. iPhone: `OutOfReach` when uncached, dimmed frame with `Lost connection to Mac` when cached | `Try again` |
| One | Single project server port opens automatically once; single booted simulator is selected with no picker clutter | `Reload`, `Point`, `Record`, `Capture proof` |
| Many (200) | Console and network buffers cap at 200 newest entries (`Show older` up to 1,000); simulator list caps at 200 with search above 6; pins cap at 8 per message | `Clear`, `Show all 200` |
| An error | Inline `WorkProblem` / `ProblemText` in `HG.bad`: connection refused, server stopped, blocked port (`403`), headless WebView missing, or recording limit reached | `Reload`, `Try again`, or `Dismiss` |
| A very long name | URLs and source paths use `.truncationMode(.middle)` / `.head` on 1 line; pin labels truncate at 60 chars keeping file and line visible; full value in `.help` and VoiceOver | Buttons stay unchanged |
| Large text | Control rows wrap via `Flow` or stack vertically under `typeSize.isAccessibilitySize`; `PinLine` wraps to 3 lines; `Proof` slider buttons stay 44 pt tall | Same, full width on iPhone |
| Phone not on same network | Uses existing `MacChannel` over Tailscale or relay (`hg-preview://` scheme handler + `/ws/sessions/{id}/preview/stream`); shows `127.0.0.1:<port> over relay`; `Sign-in` takeover shows `Import sign-ins on your Mac.` | `Reload`, `Point` (taps only on Simulator) |

## 4. What each tap, click and key does

Nothing starts, boots, submits, buys, sends, imports cookies, or captures proof for an agent without the person.

| Action | Trigger | While under way | On failure |
| --- | --- | --- | --- |
| Open or toggle Preview | `⌘⌥7`, project `Open` on running port, auto-open once per new project port, or iPhone `Preview` | Opens `SidePanel(.preview)` / `PreviewScreen`; loads project URL | Shows `WorkProblem` with `Reload` |
| Change size or zoom | Click/tap `Window`, `Tablet`, `Phone`, or zoom stop | Resizes `WKWebView` viewport immediately; keeps scroll | N/A |
| Find on page | `⌘F` inside Preview or click/tap `Find` | Uses `WKWebView.find` (`↑`/`↓` steps, `Esc` closes) | Quiet `No matches` |
| Auto-reload | Toggle `Auto-reload` (default on) | Debounces 500 ms after agent file writes (10 s after manual editor saves); skips when page HMR already updated | Quiet note `Reload failed` |
| Point at element | Hold `Option` (`⌥`) and click (Mac), or toggle `Point` and click/tap | Draws `1 px` `HG.accent` hover frame; click appends `PreviewPin` to box (max 8) and keeps Point active while `Option` held or toggled | Falls back to text, role, size, and cropped image |
| Remove pin | Click `×` on pin line in message box | Removes that pin from draft immediately | N/A |
| Open pin source | Click `Checkout.tsx:41` in transcript `PinLine` | Opens file at line 41 via `FileDoor` (Mac) or `.chatFile` (iPhone) | Quiet notice if file moved or deleted |
| Record viewport | Click `Record` (Mac), then `Stop recording` (max 60 s, 20 MB) | Shows `Recording` + `RunningClock`; saves MP4 tied to `facts.tree` | Keeps previous proof; shows `WorkProblem` |
| Capture proof | Click `Save before` or `Capture proof` (app-only; never agent) | Captures viewport image tied to `before_tree` / `facts.tree` | Keeps prior pair; shows `WorkProblem` |
| Drag proof divider | Drag vertical line, or press `←`/`→` (5% steps), or VoiceOver adjust | Moves split smoothly between `Before` and `After` | Single image shown if `Before` absent |
| Allow external site | Click `Allow site` (`allow_site`) or `Deny` on `needs_you` approval row | Stores exact `scheme://host:port` in session `allowed_origins` for non-risky external-site approvals only; `Deny` blocks request | `409` refreshes `work` via `Copy.Row.changedMeanwhile` |
| Import browser sign-in | Click `Sign-in` (Mac only), pick browser + single origin, confirm sheet | Mac app reads cookies in-process into non-persistent `WKWebsiteDataStore` only (no raw cookies over loopback) and notifies helper to mark sign-in active | Shows permission error (e.g. Full Disk Access) and offers in-Preview login |
| Clear sign-in | Click `Clear sign-in` | Wipes that origin from the session's `WKWebsiteDataStore` | Shows error; keeps store isolated |
| Select / boot simulator | Open `Simulator` segment; pick booted free one or confirm new boot | Reuses any free booted simulator first; never boots a second while one is free | Shows `simctl` error; leaves booted device intact |
| Tap / type in simulator | Click/tap live frame (Mac uses `CGEvent` after Accessibility pre-prompt; iPhone proxies tap to Mac) | Maps normalized `(x, y)` to simulator points | Shows Accessibility note or `Simulator not responding` |

**Tap-budget check (`docs/plan/README.md`)**: see what needs me = 0 taps (external-site, purchase/send/sign-in, and tainted approvals sit in `Needs you`); know whether it works = 0 taps (auto-open preview, proof mark on Checks fact); say yes or no = 1 tap (`Allow site`, `Allow once`, `Deny`); stop it = 1 tap (`Stop` on recording or run); all existing tap budgets stay unchanged.

**Safety rules**:
1. **Local vs external sites**: `http://127.0.0.1:<port>` and `http://localhost:<port>` belonging to this project's `GET /api/running` ports run browser tools without prompting in `Agent` and `Auto` modes (`Ask` and `Plan` block `browser_click`, `browser_type`, `simulator_tap`, `simulator_type`, and external-origin `browser_look`, matching `tools.md`). Any other origin or Mac port needs `allow_site` (`Allow site`) once per session and exact `scheme://host:port`.
2. **Never without a person**: buying, paying, sending messages/emails/posts, deleting accounts or data, and signing in (or filling `type="password"`, `autocomplete` in `cc-*`/`one-time-code`/`current-password`/`new-password`, or submit buttons matching checkout/pay/buy/order/send/post/publish/sign in/log in/delete account) always pause for `Allow once` (`approve`) / `Deny` (`may_always: false`, `at_stake: true`), even in `Auto` and even on the project's own server. `Allow once` is strictly single-action and never widens `allowed_origins`.
3. **Outside text taint (`tools.md`)**: reading any origin outside the project's own dev server appends `browser:<host>` to `WorkRecord.tainted_by` (exposed as `Work.outside_read` from `t5-2b`), wrapped in `<external_content source="host">...</external_content>` with hidden/bidi Unicode stripped. In `browser_tools.py`, whenever `tainted_by` is non-empty, `browser_click`, `browser_type`, external or allowed-origin `browser_look`, `simulator_tap`, and `simulator_type` require fresh approval prefixed with `After reading <source>:` (covering local and external agents calling these tools via `PermissionBridge`; external agents' built-in tools stay governed by `t5-2c`).
4. **Sign-in isolation**: the Mac app reads browser cookies in-process into an in-memory `WKWebsiteDataStore` for one exact origin and one session (never over loopback HTTP, SQLite, logs, phones, `browser_network`, `browser_console`, or model prompts), and wipes them on `Clear sign-in` or session close. Non-`HttpOnly` cookies in `WKWebsiteDataStore` remain readable by that origin's own page JS (`WKContentWorld` shares `document`). While a sign-in is active, `browser_look` and `browser_screenshot` pause for explicit `Allow once` approval (`may_always: false`, `at_stake: true`), and `had_sign_in: true` proofs stay Mac-only (`403` to paired phones).
5. **Project-only phone proxy**: `/api/sessions/{id}/preview/proxy/{port}/...` allows only ports reported by `WorkProjects.running([project])` for that session or its unowned project, never Hypergravity's helper port, LM Studio, or other Mac ports.
6. **Before Mac prompts on its own**: show a plain half-sentence before requesting Screen Recording (live Simulator video), Accessibility (Simulator taps/keys), or Full Disk Access (reading Safari cookies).

## 5. Data

### Existing routes, modules, and types reused

- `GET /api/running` (`WorkProjects.running` in `work_projects.py`, engine `running` in `Engine.swift`): finds project servers and ports (`pid`, `started_at`, `folder`, `project`, `session`, `ports`).
- `POST /api/sessions/{id}/do`, `POST /api/sessions/{id}/reset-care` (`t5-2a`/`t5-2b`), `GET /api/sessions/{id}/checks` (`work_checks.py`, `CheckList`), `GET /api/sessions/{id}/changes` (`tree` from `s3-4`).
- `Work`, `Work.Checks`, `WorkAsks` (`models.py`, `Work.swift`), `WorkRecord.tainted_by` / `Work.outside_read` (`t5-2b`, `t5-1f`), `Nets` (`files/net.py`), `PermissionBridge` (`agents/bridge.py`), `MacChannel` (`channel.py`, `door.py`, `MacChannel.swift`), `ChecksView` (`shared/Transcript/ChecksView.swift`), `SentMessage` (`Bubbles.swift`), `FileDoor`.
- `WorkKeeper._ONLY_LOOKS` adds `browser_look`, `browser_console`, `browser_network`, `browser_screenshot`, `simulator_look`, `simulator_screenshot`.

### New fields and persistence

- `WorkRecord` (`work.py`, `session_work`): add `preview_url: str | None = None`, `allowed_origins: list[str] = []` (cleared on new copy or reset), `simulator_udid: str | None = None`, `proof: ProofRecord | None = None` (`before_id`, `after_id`, `recording_id`, `before_tree`, `after_tree`, `source`, `size`, `captured_at`, `had_sign_in`).
- `Work.Checks` (`models.py` / `Work.swift`): add `has_proof: bool = False`, `proof_stale: bool = False`. Add `Work.proof: ProofStatus | None = None` (`has_proof`, `proof_stale`, `had_sign_in`), emitted by `work._facts` even when `work.checks` is absent (non-Git folders and clean Git repos).
- `ApprovalDecision` (`models.py`), `Work.Action` (`Work.swift`), `work._asking` (`work.py`), `work_steps._do` (`work_steps.py`), `WorkSteps.swift`, `main.py` WS `approval_decision` allowlist, and `agent.resolve_approval`: add `allow_site` distinct from `approve`. Only non-risky external-site approvals emit `allow_site` and persist exact `scheme://host:port` into `WorkRecord.allowed_origins`; `approve` (`Allow once`) stays strictly single-action.
- `CheckList` (`work_checks.py` / `ChecksWork.swift`): add `proof: ProofSummary | None = None` (`before_url`, `after_url`, `recording_url`, `before_tree`, `after_tree`, `is_stale`, `captured_at`, `had_sign_in`).
- `ChatMessage` (`models.py` / `ProtocolModels.swift`) and `messages` table: add `pins_json TEXT` / `pins: list[PreviewPin]` (`id`, `kind`: `"dom" | "simulator"`, `label`, `source_file`, `source_line`, `selector`, `role`, `text`, `rect`: `[x, y, w, h]`, `image_data_url`). Add `pins` to `ClientEvent.sendMessage` / `steer`, `SessionSocket.sendMessage` / `sendSteer`, `dispatch_ws_client_event`, `handle_user_message`, `handle_steer`, and `_drain_steers`. After `await nets.begin(...)`, scrub `label`, `text`, `selector`, and `source_file` via `agent.nets.out_of(session_id, ...)` before saving and broadcasting, and scrub `pins_json` / `pins` in `db._said` and `Nets.events` (`files/net.py`) as defense in depth. Add `told_pins(msg)` and vision-gated pin crop `image_data_url` to `conversation.py` and `agents/run.py:prompt`.
- Proof files live in `~/.hypergravity/proof/{session_id}/{artifact_id}.{jpg|mp4}` (mode `0600`, never inside the project folder, capped at 50 MB per session pruning oldest unpinned artifacts). SQLite `ON DELETE CASCADE` removes rows only, so `proof.delete_session(session_id)` validates `session_id` has no separators or `..` before removing `~/.hypergravity/proof/{session_id}`, called from `main.py:delete_session` beside `forget_snapshots`. `before_tree` and `after_tree` use `facts.tree` on Git projects and the folder's file-list digest on non-Git folders.
- `browser_commands` and `simulator_commands`: in-memory per-session RPC futures in `preview/browser_tools.py` bridged to the Mac app over `/ws/sessions/{id}` (`ServerEvent.browserCommand` decoded in `ProtocolModels.swift` and dispatched by `SessionSocket.swift` -> `POST /api/sessions/{id}/browser/result`). Mac-only `preview_attached` / `preview_detached` events (accepted only when `"phone" not in websocket.scope`) tracked on `SessionBroadcaster` drive `has_mac_view`. `browser_command` sends solely to attached Mac sockets (never phones), enforces a 15 s timeout, and cancels pending futures on detach, disconnect, or run stop, returning `Open Preview on your Mac to use the browser.`

### New HTTP and WebSocket routes

All routes use `require_auth`; **Mac** enforces `require_this_mac` (`403` from phones) and **MacApp** also requires an ephemeral per-launch secret header (`X-HG-Mac-App`, passed in memory at helper launch and never written to `config.json`, failing closed with `403` when absent). `Callers` alone does not block Terminal, launchd, or proxy launches, returns `None` from `when_possible` on macOS mismatch and from `UNKNOWN` before the app is seen once, and has `_coalition = None` when started from Terminal. Secret/sign-in endpoints set `Cache-Control: no-store`.

| Route | Caller | Body / Query | Response |
| --- | --- | --- | --- |
| `GET /api/sessions/{id}/preview` | Mac, phone | none | `port`, `url`, `project_ports[]`, `allowed_origins[]`, `simulator_udid`, `has_mac_view` |
| `POST /api/sessions/{id}/browser/result` | **MacApp** | `{request_id, ok, payload}` | Checks `request_id` belongs to session, scrubs all text/DOM/console/header fields via `agent.nets.out_of(session_id, ...)` (calling `nets.begin` if needed), resolves waiting future |
| `GET/POST/PUT/PATCH/DELETE/HEAD/OPTIONS /api/sessions/{id}/preview/proxy/{port}/{path:path}` | Mac, phone | HTTP method + body (max 8 MB reply) | Rejects `..`, `\`, leading `//`, and decoded traversal; streams `127.0.0.1:{port}` only if `port` is in project's `running` ports; strips hop-by-hop headers, preserves multi-value headers (e.g. `Set-Cookie`), rewrites same-port `Location`, blocks other redirects; `403` otherwise |
| `WS /ws/sessions/{id}/preview/proxy/{port}/{path:path}` | Mac, phone | HMR / app WebSocket frames | Same port and traversal allowlist as HTTP proxy; preserves query strings, UTF-8 paths, `headers`, `subprotocols`, and binary frames |
| `WS /ws/sessions/{id}/preview/stream` | Mac, phone | Adaptive JPEG frames (2 to 4 fps on relay/Tailscale) | Live Simulator stream paused when view closes or backgrounds |
| `GET /api/simulators` | Mac, phone | none | `simulators[]` (`udid`, `name`, `runtime`, `state`, `in_use_by_session`, `is_free`) |
| `POST /api/simulators/boot` | Mac, phone | `{udid?, confirm_second?: bool}` | Reuses any free booted simulator (`reused: true`); returns `409` if one is free and another `udid` requested without `confirm_second` |
| `POST /api/simulators/{udid}/tap` | Mac, phone | `{x, y, text?}` (normalized `0..1`) | Dispatches tap/text on Mac (`403` if Accessibility missing) |
| `POST /api/preview/sign-in` | **MacApp** | `{session_id, browser, origin, active}` (`no-store`) | Exact `https://` or project loopback origin only (no wildcards); tracks active in-memory sign-in flag only (Mac app reads cookies in-process, so zero raw cookies cross loopback) |
| `GET /api/sessions/{id}/proof` | Mac, phone | none | `ProofSummary` (`before`, `after`, `recording`, `is_stale`, `had_sign_in`) |
| `POST /api/sessions/{id}/proof` | **MacApp** | Multipart/JSON `{kind: "before" | "after" | "recording", tree, data_url | bytes, source, had_sign_in}` | Requires `require_this_mac` and `X-HG-Mac-App`; checks JPEG/MP4 magic bytes (max 20 MB); stores under `~/.hypergravity/proof/{id}/` |
| `GET /api/sessions/{id}/proof/{artifact_id}` | Mac, phone | none (`no-store`) | Serves JPEG or MP4 proof file for that session; returns `403` to paired phones when `had_sign_in` is true |

`MacChannel` (`channel.py` and `MacChannel.swift`) splits `query_string`, decodes WS paths as UTF-8 instead of ASCII, keeps multi-value HTTP response headers instead of a `dict`, forwards WS `headers` and `subprotocols`, and adds a binary WS frame kind distinct from `M`/`T`. Because `WKURLSchemeHandler` (`hg-preview://`) does not intercept `ws://`/`wss://`, `PreviewSchemeHandler` injects a `window.WebSocket` shim forwarding same-port upgrades via `WKScriptMessageHandler` and `MacChannel` (rejecting any other host or port). On Mac, `PreviewWebView`'s `WKNavigationDelegate` enforces the project-port and `allowed_origins` allowlist across main-frame loads, redirects, iframes, and subresources, rejecting Hypergravity's helper port, LM Studio's port, and `PermissionBridge` ports.

### Example JSON payloads

```json
// GET /api/sessions/{id}/preview
{"port": 5173, "url": "http://127.0.0.1:5173", "project_ports": [5173],
 "allowed_origins": ["https://docs.stripe.com"], "simulator_udid": null, "has_mac_view": true}

// ChatMessage.pins entry
{"id": "pin_4a", "kind": "dom", "label": "The button Save, Checkout.tsx:41",
 "source_file": "src/Checkout.tsx", "source_line": 41, "selector": "footer > button.save",
 "role": "button", "text": "Save", "rect": [312, 640, 96, 44], "image_data_url": null}

// GET /api/sessions/{id}/proof
{"before_url": "/api/sessions/s1/proof/p_before", "after_url": "/api/sessions/s1/proof/p_after",
 "recording_url": null, "before_tree": "1f9a2b", "after_tree": "8c4d0e",
 "is_stale": false, "captured_at": "2026-12-26T02:14:00Z", "had_sign_in": false}

// WebSocket ServerEvent addition on /ws/sessions/{id}
{"type": "browser_command", "request_id": "br_9", "tool": "browser_click",
 "args": {"target": "e12"}, "origin": "http://127.0.0.1:5173"}
```

### Browser and simulator agent tools

Appended to the tail of `TOOL_DEFINITIONS` (preserving `t5-3a` prefix bytes) and proxied through `PermissionBridge` (`t5-3b`): `browser_look(url?, size?, scroll_to?)`, `browser_console()`, `browser_network()`, `browser_click(target)`, `browser_type(target, text, submit?)`, `browser_screenshot(label?)`, `simulator_look()`, `simulator_tap(x, y)`, `simulator_type(text)`, `simulator_screenshot(label?)`. Every tool returns text capped at 8,000 chars (`browser_console` and `browser_network` return newest 200 entries; `browser_network` always strips `Cookie`, `Set-Cookie`, and `Authorization`).

### Older helper behavior

All new fields decode kindly via `c.kindly(...)` (`pins: []`, `has_proof: false`, `proof: nil`). On `404`/`405` from `/api/sessions/{id}/preview`, `/api/simulators`, or `/api/sessions/{id}/proof`, apps hide the Simulator segment, remote proxy, and Proof section and show `Copy.Preview.updateMac` if opened directly. Mac local `WKWebView` preview still works on a manually entered local URL.

## 6. Words (drafts, voice per `docs/voice.md`)

| Place | Key | Draft text |
| --- | --- | --- |
| Tab / heading | `Copy.Preview.title` | `Preview` |
| Mode switch | `Copy.Preview.app` / `simulator` | `App` / `Simulator` |
| Size presets | `Copy.Preview.window` / `tablet` / `phone` / `fit` / `desktop` | `Window` / `Tablet` / `Phone` / `Fit` / `Desktop` |
| Toolbar actions | `Copy.Preview.point` / `record` / `stopRecording` / `signIn` / `proof` | `Point` / `Record` / `Stop recording` / `Sign-in` / `Proof` |
| Reload / find | `Copy.Preview.reload` / `autoReload` / `find` / `noMatches` | `Reload` / `Auto-reload` / `Find` / `No matches` |
| Empty / looking | `Copy.Preview.empty` / `looking` | `No running app found for this project.` / `Looking for a running app` |
| Enter URL | `Copy.Preview.enterAddress` | `Enter address` |
| Status strip | `Copy.Preview.runningOn(_ port:)` / `overRelay(_ port:)` | `App running on port \(port)` / `127.0.0.1:\(port) over relay` |
| Console summary | `Copy.Preview.console(_ errs:, _ fails:)` | `Console: \(errs) errors, \(fails) failed load` (singular handled) |
| Pin fallback | `Copy.Preview.pinFallback(_ role:, _ text:, _ w:, _ h:)` | `The \(role) “\(text)”, \(w) by \(h)` |
| Pin remove / limit | `Copy.Preview.pinLimit` | `A message can include at most 8 pointed items.` |
| Approval: site | `words.wants_to_open_site(origin)` / `ALLOW_SITE` | `Waiting to open \(origin)` / `Allow site` |
| Approval: risky UI | `words.wants_to_submit(action)` / `ALLOW_ONCE` | `Waiting to \(action) on \(origin)` / `Allow once` |
| Approval: signed-in look | `words.signed_in_look(origin)` | `Waiting to look at signed-in \(origin)` |
| Sign-in sheet | `Copy.Preview.signInTitle(_ site:)` | `Use your \(browser) sign-in for \(site)?` |
| Sign-in note | `Copy.Preview.signInNote` | `Only this site’s session is copied into Mac memory. Models never see it directly.` |
| Sign-in actions | `Copy.Preview.takeSignIn` / `clearSignIn` / `signInMacOnly` | `Take sign-in` / `Clear sign-in` / `Import sign-ins on your Mac.` |
| Sign-in error | `Copy.Preview.signInDenied` | `Couldn’t read cookies from \(browser). Sign in directly here instead.` |
| Simulator reuse | `words.SIMULATOR_ALREADY_BOOTED` | `\(name) is already booted and free. Use it to save memory.` |
| Simulator error | `Copy.Preview.noSimulator` | `No iOS simulator is available on this Mac.` |
| Pre-prompts | `Copy.Preview.askScreen` / `askAccessibility` | `macOS may ask for Screen Recording to show the simulator.` / `macOS may ask for Accessibility to tap inside the simulator.` |
| Proof section | `Copy.Proof.title` / `before` / `after` / `capture` / `saveBefore` | `Proof` / `Before` / `After` / `Capture proof` / `Save before` |
| Proof stale | `Copy.Proof.stale` / `captureAgain` / `signInWarn` / `macOnly` | `Out of date after edits.` / `Capture again` / `Captured while signed in. Keep private.` / `Captured while signed in. View it on your Mac.` |
| Proof errors | `Copy.Preview.portRefused` / `openMacView` / `updateMac` | `Only apps started by this project can open here.` / `Open Preview on your Mac to use the browser.` / `Update Hypergravity on your Mac to use Preview and Proof.` |
| VoiceOver slider | `Copy.Proof.sliderLabel` | `Compare before and after` |
| Terminal help | `hyg/words.py` `HELP_PREVIEW` | `hyg preview` and `hyg proof` (72 chars max per line) |

## 7. Pieces to build

Each piece fits in one sitting (about 600 lines at most including tests). Short plan name: `v6`.

| # | Title | After | Files | Done when | Tests |
| --- | --- | --- | --- | --- | --- |
| 1 | Preview store, pins, and proof persistence | s3-4 | `server/hypergravity_server/preview/__init__.py` (new), `server/hypergravity_server/preview/store.py` (new), `server/hypergravity_server/preview/proof.py` (new), `server/hypergravity_server/db.py`, `server/hypergravity_server/models.py`, `server/hypergravity_server/work.py`, `server/hypergravity_server/work_checks.py`, `server/tests/test_preview_proof.py` (new) | `messages.pins_json`, `ChatMessage.pins`, `db._said` `pins_json` scrubbing, `ApprovalDecision` `allow_site`, `WorkRecord` preview/proof/origin fields, `Work.Checks.has_proof`/`proof_stale`, `Work.proof`, and `~/.hypergravity/proof/{session_id}/` store (50 MB cap, `0600`, `delete_session` traversal check) persist cleanly | `server/tests/test_preview_proof.py` |
| 2 | Project-only HTTP/WS proxy and `MacChannel` fixes | none | `server/hypergravity_server/preview/proxy.py` (new), `server/hypergravity_server/channel.py`, `server/tests/test_preview_proxy.py` (new) | Proxies HTTP and WS strictly to `127.0.0.1:<port>` for `WorkProjects.running([project])` ports (403 on helper, LM Studio, or unrelated ports), rejects `..`/`\`/leading `//` traversal, rewrites same-port `Location`, caps reply at 8 MB; `channel.py` splits `query_string`, decodes UTF-8 paths, keeps multi-value headers (`Set-Cookie`), forwards WS `headers`/`subprotocols`, and adds binary WS frames | `server/tests/test_preview_proxy.py` |
| 3 | Simulator service and active sign-in tracking | none | `server/hypergravity_server/preview/simulators.py` (new), `server/hypergravity_server/preview/sign_in.py` (new), `server/tests/test_preview_simulators.py` (new) | Lists `simctl` devices, reuses any free booted simulator before booting a second (409 without `confirm_second`), dispatches Mac tap/type with Accessibility error handling; `sign_in.py` validates exact origins (no wildcards) and tracks in-memory `signed_in_origins` with zero raw cookies over loopback | `server/tests/test_preview_simulators.py` |
| 4 | Shared Swift preview, pin, socket, channel, and proof models | s3-6, t5-1f | `shared/Models/PreviewWork.swift` (new), `shared/Networking/PreviewCalls.swift` (new), `shared/Models/Work.swift`, `shared/Models/WorkSteps.swift`, `shared/Models/ChecksWork.swift`, `shared/Models/ProtocolModels.swift`, `shared/Networking/WorkCalls.swift`, `shared/Networking/SessionSocket.swift`, `shared/Networking/MacChannel.swift`, `shared/Design/Copy.swift`, `tests/Tests/SharedTests/PreviewWorkTests.swift` (new) | Kindly decodes `pins`, `proof`, `has_proof`, `Work.proof`, `PreviewInfo`, `SimulatorInfo`; adds `allow_site`, `ClientEvent.sendMessage`/`steer` `pins`, `previewAttached`/`previewDetached`, `ServerEvent.browserCommand`, and `SessionSocket` dispatch; `MacChannel.swift` adds binary WS frames, query strings, UTF-8 paths, and multi-value headers; draft strings match section 6 | `tests/Tests/SharedTests/PreviewWorkTests.swift` |
| 5 | Browser/simulator tools, pins plumbing, scrubbing, and taint | v6-1, t5-2c, t5-3a, t5-3b | `server/hypergravity_server/preview/browser_tools.py` (new), `server/hypergravity_server/tools.py`, `server/hypergravity_server/agent.py`, `server/hypergravity_server/agents/bridge.py`, `server/hypergravity_server/agents/turn.py`, `server/hypergravity_server/agents/run.py`, `server/hypergravity_server/conversation.py`, `server/hypergravity_server/files/net.py`, `server/hypergravity_server/work.py`, `server/hypergravity_server/work_steps.py`, `server/hypergravity_server/work_keeper.py`, `server/hypergravity_server/work_details.py`, `server/hypergravity_server/words.py`, `server/tests/test_preview_browser_tools.py` (new) | 6 browser + 4 simulator tools; `Ask`/`Plan` block clicks, types, simulator input, and external `browser_look`; taint (`tainted_by`) forces `After reading <source>:` approval across `browser_*`/`simulator_*`; active sign-in gates `browser_look`/`screenshot`; `allow_site` vs single-action `approve`; `pins` in `handle_user_message`/`handle_steer`/`_drain_steers`, `told_pins` + vision gating, `nets.out_of` scrubbing (`label`, `text`, `selector`, `source_file`) and `Nets.events` defense in depth; Mac-only `browser_command` routing with 15 s timeout and detach/stop cancellation; `Work.proof` emitted when `checks` is omitted | `server/tests/test_preview_browser_tools.py` |
| 6 | Preview routes, delete cleanup, and Mac-app secret | v6-1, v6-2, v6-3, v6-5 | `server/hypergravity_server/preview/api.py` (new), `server/hypergravity_server/main.py`, `server/hypergravity_server/work_api.py`, `server/hypergravity_server/work_checks.py`, `server/tests/test_preview_api.py` (new) | Registers section 5 routes; `main.py` passes `pins`, allows `allow_site`, checks `is_phone` on `preview_attached`/`detached`, and calls `proof.delete_session` in `delete_session` beside `forget_snapshots` (tested with traversal cases); requires `require_this_mac` and in-memory `X-HG-Mac-App` secret on `/sign-in`, `/browser/result`, and `POST /proof` (403 when absent); scrubs `/browser/result` via `nets.out_of`; blocks phones from `had_sign_in` proofs (403) | `server/tests/test_preview_api.py` |
| 7 | Shared proof slider and pin transcript views | v6-4, s3-7a | `shared/Transcript/ProofView.swift` (new), `shared/Transcript/PinLine.swift` (new), `shared/Transcript/ChecksView.swift`, `shared/Transcript/Bubbles.swift`, `tests/Tests/SharedTests/ProofSliderTests.swift` (new) | `ProofView` renders inside `ChecksView` and standalone (zero Git wording on non-Git folders), with draggable `Before`/`After` divider, recording player, `Out of date after edits` dim state, and `Copy.Proof.macOnly` on iPhone for `had_sign_in` proofs; `PinLine` renders clickable source pins and fallbacks | `tests/Tests/SharedTests/ProofSliderTests.swift` |
| 8a | Mac Preview web view, navigation gating, pointer, and sign-in | v6-4, v6-6 | `mac/Hypergravity/Views/PreviewPage.swift` (new), `mac/Hypergravity/Views/PreviewWebView.swift` (new), `mac/Hypergravity/Model/PreviewController.swift` (new), `mac/Hypergravity/Model/PreviewPointerScript.swift` (new), `mac/Tests/PreviewTests.swift` (new) | Non-persistent `WKWebView` with `WKNavigationDelegate` allowlisting project ports and `allowed_origins` across loads, redirects, iframes, and subresources (rejecting helper, LM Studio, and `PermissionBridge` ports); sizes, zoom, `Find`, debounced auto-reload, `Option` pointing, 60 s MP4 recording, `preview_attached`/`detached` + `browserCommand` + `X-HG-Mac-App` header, 200-entry buffers, in-process cookie reading, and `Proof` button opening `ProofView` even when `work.checks == nil` | `mac/Tests/PreviewTests.swift` |
| 8b | Mac Simulator live view and proof capture | v6-8a | `mac/Hypergravity/Views/SimulatorView.swift` (new), `mac/Hypergravity/Model/SimulatorCapture.swift` (new), `mac/Hypergravity/Model/PreviewController.swift`, `mac/Tests/PreviewTests.swift` | Live `ScreenCaptureKit` stream (fallback `simctl` screenshots), normalized tap/text dispatch with Accessibility pre-prompt, Simulator pointing, and app-only `before`/`after` proof capture tied to `before_tree`/`facts.tree` | `mac/Tests/PreviewTests.swift` |
| 8c | Mac SidePanel, Checks/Proof reachability, pins, and auto-open | v6-7, v6-8b, s3-7b, l5-9 | `mac/Hypergravity/Views/SidePanel.swift`, `mac/Hypergravity/Views/ConversationView.swift`, `mac/Hypergravity/Views/MessageBox.swift`, `mac/Hypergravity/Model/Conversation.swift`, `mac/Hypergravity/Model/WindowModel.swift`, `mac/Hypergravity/Model/AppCommand.swift`, `mac/Hypergravity/App/Commands.swift`, `mac/Hypergravity/Model/AppModel.swift`, `mac/Hypergravity.xcodeproj/project.pbxproj` | Adds `.preview` tab (`⌘⌥7`), shows/enables `Checks` (`⌘⌥4`) in `WindowModel.Side.tabs` and `Commands.swift` when `work.checks != nil || work.proof?.hasProof == true || open == .checks`, passes ephemeral `X-HG-Mac-App` secret in memory when launching helper, auto-opens once per new project port, sends up to 8 pins in `MessageBox`, opens clicked pin source via `FileDoor` | `mac/Tests/PreviewTests.swift` |
| 9 | iPhone Preview, scheme proxy, WS shim, Proof, and pins | v6-6, v6-7, s3-8, l5-10 | `ios/Hypergravity/Views/PreviewScreen.swift` (new), `ios/Hypergravity/App/PreviewSchemeHandler.swift` (new), `ios/Hypergravity/Views/ChatScreen.swift`, `ios/Hypergravity/Views/Composer.swift`, `ios/Hypergravity/Views/WorkScreen.swift`, `ios/Hypergravity/App/ChatModel.swift`, `ios/Hypergravity/App/Navigator.swift`, `ios/Hypergravity.xcodeproj/project.pbxproj` | `hg-preview://` `WKURLSchemeHandler` proxies project ports over `MacChannel` (with injected `window.WebSocket` shim forwarding same-port upgrades over `MacChannel`), supports `Fit`/`Phone`/`Desktop`, zoom, `Find`, `Proof` button opening `ProofView` even when `work.checks == nil`, Simulator JPEG stream + taps, `Point` pins in `ComposerBar`, and Mac-only note on sign-in import | `tests/Tests/SharedTests/PreviewWorkTests.swift` |
| 10 | Terminal commands (`hyg preview`, `hyg proof`) | v6-6, l5-11 | `server/hypergravity_server/hyg/preview.py` (new), `server/hypergravity_server/hyg/__main__.py`, `server/hypergravity_server/hyg/words.py`, `server/tests/test_hyg_preview.py` (new) | `hyg preview` prints running project URL, allowed origins, and booted simulators; `hyg proof` shows whether tied before/after proof matches current `facts.tree` (`--json`, exit 0 when current, 1 when stale or missing) | `server/tests/test_hyg_preview.py` |

## 8. What is left out on purpose, and what is not certain

**Left out on purpose:**
- **Bundled headless Chromium or Playwright**: adds hundreds of megabytes and breaks the no-new-packages rule; browser tools reuse the live Mac `WKWebView` the person already sees.
- **Android emulator support**: deferred to step 9 per `capabilities.md`.
- **Wildcard sign-in takeover or full cookie profile sync**: too much blast radius; sign-in takeover stays one exact origin, one session, in memory only.
- **Capturing other Mac apps' windows (`⌘⇧` + click)**: overlaps `computer.md`; `v6` covers Preview and iOS Simulators only.
- **Agent-authored proof captures or diffs**: agents never write or replace proof files, so proof always reflects what the app captured.
- **Unrestricted Mac port forwarding to iPhone**: proxy rejects every port outside the project's `GET /api/running` list.
- **New `⌘⌥` conflict**: `⌘⌥6` belongs to `l5-9` (Agreed bar toggle), so Preview takes `⌘⌥7`.

**Expectations for sibling contracts being written in parallel:**
- **`terminal.md` (`t6`)**: starts dev servers inside the session's folder so the Git engine's `running` reports their port and `session`, triggering Preview auto-open without a direct dependency on `t6` pieces.
- **`several.md` (`m6`)**: `t3.json` preview URL actions pass their declared URL/port into `GET /api/sessions/{id}/preview` and remain subject to the same project-port check.
- **`documents.md` (`d6`)**: PDF, Word, table, and slide previews stay in `Files`, not `Preview`.
- **`rules.md` (`r7`)** and **`night.md` (`g7`)**: automated and overnight runs do not get external-site approvals, sign-in imports, or purchase/send actions without a person, and may surface stale proof in morning reports.
- **`speaking.md` (`a8`)** and **`glance.md` (`g8`)**: decision batches can attach `ProofSummary` thumbnails when `work.checks.has_proof` is true and `proof_stale` is false.
- **`places.md` (`p8`)** and **`moving-in.md` (`i8`)**: remote-Mac server previews reuse the `/preview/proxy/{port}/` contract across SSH/relay in step 8; imported conversations show `pins` only when present.

**Not certain:**
- **Safari cookie import TCC friction**: in-process reads in the Mac app need Full Disk Access for Safari `Cookies.binarycookies` on current macOS, and Chromium browsers encrypt cookies under Keychain entries (`Chrome Safe Storage`) that trigger a Keychain prompt; verify UX on macOS 14+ and fall back cleanly to in-Preview sign-in when denied.
- **Framework source hints in production builds**: React `_debugSource`, Vue `__file`, and Svelte `__svelte_meta` are stripped in minified production bundles, so `Checkout.tsx:41` only works on dev servers; fallback words, selector, and crop cover the rest.
- **HMR double-reload and iPhone WebSocket shim**: Vite, Next.js, and Astro expose different HMR client events and WebSocket subprotocols; tune the 500 ms debounce, reload-skip check, and `PreviewSchemeHandler`'s injected `window.WebSocket` shim across all three during pieces `8a` and `9`.
- **Standalone helper and Mac-app secret**: when the helper starts from Terminal without the Mac app, `X-HG-Mac-App` is absent so `/sign-in`, `/browser/result`, and `POST /proof` fail closed with `403`. Confirm CLI workflows only call read routes.
- **Simulator tap injection without third-party tools**: `CGEvent` requires Accessibility permission and an unoccluded Simulator window frame; confirm coordinate mapping across Retina scale factors and rotated orientations during piece `8b`.
