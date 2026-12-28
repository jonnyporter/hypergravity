# Step 8 contract: places and guests

Draft contract for the third part of step 8 in [the design notes](../contracts.md). Covers pairing another Mac, computers over SSH, moving work across places, remote models, single-port preview forwarding, per-device rights, and single-session guest links. Names match the codebase; user-facing drafts follow [voice.md](../voice.md).

## 1. What it is for

Places turns the **This Mac** slot into a single list of every computer that can run or show work: this Mac, other paired Macs running Hypergravity, and computers reached over SSH. Each paired device gets explicit rights (look only, answer, or everything), and a person can share one session through an expiring guest link whose replies arrive only as suggestions waiting for approval. Nothing crosses the relay except opaque encrypted packets, sizes, and times.

What a person can do afterward that they cannot today:
- Pair a second Mac or add an SSH computer (using `~/.ssh/config`, the system agent, and strict host keys), check what is missing on it before starting, and pick it inside the same agent picker.
- See models loaded on another own computer alongside models on this Mac, tagged with the place name, and open one running server port from that machine inside Preview here.
- Match projects across places by Git remote and move a session between places without secrets or split ownership.
- Look at another Mac’s work with look-only or answer rights, change any device’s rights from this Mac only, and share one session (called a thread in the feature list) via a revocable 1-day or 7-day link.

## 2. What one sees

No fifth top-level place is added (`README.md` rule 1): **This Mac** becomes **Places**, keeping the black hole next to it as this Mac’s memory ring. The look stays unchanged: near black (`HG.background`), Newsreader serif (`TypeStyle.brand`) only for `Hypergravity`, Geist and Geist Mono everywhere else, one filled `HG.accent` button per screen, thin `Rule` dividers, no cards, no decorative icons, no badges, and no emoji.

### Mac (window 1,100 pt wide)

Left sidebar (270 pt via `WindowSpace.sidebar`) and right main column (830 pt, content centered at `maxWidth: 640`).

```text
+---------------------------+---------------------------------------------------------+
| Hypergravity          (+) | Places                                    [ Add place ] |
|                           | ------------------------------------------------------- |
| (O) Places                |                  (   memory ring   )                    |
|     Studio, 22.4 GB free  |       Model 8.4 GB    Apps 12.1 GB    Free 15.5 GB      |
|     build-box over SSH    |                                                         |
|                           | Computers                                               |
| Needs you                 | ------------------------------------------------------- |
| * Fix router clash        | This Mac                            Here, Qwen3 14B     |
|   Studio, 2 checks failed | ------------------------------------------------------- |
| * Guest suggestion        | Studio                      Paired Mac, via relay     > |
|   Sam suggested a change  |   Models: Qwen3 32B (loaded), Codex ready               |
|                           | ------------------------------------------------------- |
| Ready                     | build-box                   SSH, Linux x86_64         > |
| o Import CSV              |   Helper 2.0.0, git ok, Python 3.12, Codex missing      |
|   build-box, 18 passed    |   Remove helper                                         |
|                           |                                                         |
| Working                   | Paired devices                             Pair device  |
| ~ Update docs             | ------------------------------------------------------- |
|   This Mac, writing       | iPhone                      Connected, Everything     > |
|                           | Laptop                      Offline, Look only        > |
| Done                      |                                                         |
| v Fix typo                | Guest links                                             |
|   All 12 lines in main    | ------------------------------------------------------- |
|                           | Fix router clash            Expires in 6 days  Revoke   |
| Search      Pair a device |   1 suggestion waiting for review                       |
+---------------------------+---------------------------------------------------------+
```

The message box stays at three choices (`README.md` rule 6). The chooser offers what runs on this Mac: the helper starts every session here, and work gets to another computer with **Move**. A session that is already there keeps its computer whatever is chosen. Inside a session, `Share` opens a guest link sheet and `Move to place` sits in the session header menu. Pending guest suggestions render in `ConversationView` above the message box with `Accept` and `Dismiss`.

### iPhone (393 pt wide)

`MacScreen` retitles to **Places** (no filled button on this screen; tapping a computer opens `PlaceDetailSheet`; **This device** reads `GET /api/devices/me` rather than `mac_only` `GET /api/devices`; `ConnectionScreen` keeps **Unpair your Mac**).

```text
+-----------------------------------+
| <  Places               Via relay |
|                                   |
|           ( black hole )          |
|    Model 8.4 GB   Apps 12.1 GB    |
|                                   |
| Computers                         |
| --------------------------------- |
| This Mac        Here, Qwen3 14B > |
| --------------------------------- |
| Studio       Paired Mac, relay  > |
|   Qwen3 32B loaded, Codex ready   |
| --------------------------------- |
| build-box     SSH, Linux x86_64 > |
|   Helper 2.0.0, Codex missing   > |
|                                   |
| This device                       |
| --------------------------------- |
| This iPhone              Answer   |
| Change rights on your Mac.        |
|                                   |
| Guest links                       |
| --------------------------------- |
| Fix router clash                  |
| Expires in 6 days          Revoke |
+-----------------------------------+
```

### Parts, top to bottom

| Part | Shows | Source (route and field) | `shared/Design` part |
| --- | --- | --- | --- |
| Sidebar / Home entry | `Places`, black hole for this Mac, remote summary | `GET /api/status`, `GET /api/places` (`places[]`) | `HoleOfThisMac` / `MemoryHole`, `TypeStyle.brand` on `Hypergravity` only |
| Header and action | `Places`, single filled `Add place` on Mac | Static (`Copy.Places`) | `TopBar` / `ScreenHead`, `MacPillStyle` (filled) |
| Computers list | Name, kind, route/OS, helper state, missing items, loaded models | `GET /api/places` (`places[]`: `id`, `name`, `kind`, `state`, `route`, `os`, `arch`, `helper_version`, `missing[]`, `models[]`) | `MacLabel` / `SectionLabel`, `Rule`, `MacRowText` / `RowText`, `Chevron` |
| Place detail | Preflight checklist, project remote matches, `Install helper`, `Check again`, `Remove helper`, `Forget place` | `GET /api/places/{id}` | `WorkHead`, `RowText`, `Rule`, `MacQuietStyle` / `QuietButtonStyle` |
| Paired devices (Mac) | Name, kind (`phone`, `mac`), route, rights (`Look only`, `Answer`, `Everything`), `Pair device` | `GET /api/devices` (`mac_only`) | `MacLabel`, `Rule`, `MacRowText` |
| This device (iPhone) | Own kind, rights, route, and `Change rights on your Mac.` | `GET /api/devices/me` (`look`) | `SectionLabel`, `Rule`, `RowText` |
| Pairing rights choice | `Look only`, `Answer`, `Everything` picker before QR/invite generates | `POST /api/pairing` (`kind`, `rights`) | `SegmentRow`, `Rule`, `TypeStyle.macNote` |
| Guest links section | Session title, remaining time, waiting suggestion count, `Revoke` | `GET /api/guests` (`links[]`, never secrets) | `MacLabel` / `SectionLabel`, `Rule`, `MacQuietStyle` / `QuietButtonStyle` |
| Guest suggestion banner | Guest label, text, `Accept` (`all` only), `Dismiss` (`answer` or `all`) | `GET /api/sessions/{id}` (`suggestions[]`), `POST /api/sessions/{id}/suggestions/{sid}` | `Rule`, `WorkLine`, `PillButtonStyle`, `QuietButtonStyle` |
| Worker picker places | Grouped remote places and models (`Qwen3 32B, Studio`) | `GET /api/places`, `GET /api/agents`, `GET /api/models` | `SegmentRow` / grouped `LazyVStack`, `RowText`, `ChoiceMark` |

## 3. Every state

| State | Shown | Button |
| --- | --- | --- |
| Nothing there yet | `This Mac` row only; `Pair another Mac or add an SSH computer.` No guest links row until one exists | `Add place` (filled, Mac) |
| Still looking | Cached rows keep last state; check shows `Checking computer` inline with `OrbitRing` | `Cancel` (quiet) |
| Helper not reachable | Mac shows `HelperNotice`; iPhone shows `OutOfReach` with last-known places read-only | `Try again` (filled) |
| One | Single remote place, device, or guest link with no plural phrasing or extra chrome | `Add place` / `Revoke` |
| Many (200) | `LazyVStack`; picker adds search above 6 entries; `GET /api/places` returns cached state without blocking on offline hosts | `Show all N` / `Show fewer` past 8 |
| An error | Inline `ProblemLine` (Mac) or `ProblemText` (iPhone) in `HG.bad` naming what failed and what stayed safe | `Try again` or `Dismiss` |
| Very long name | Middle truncation on paths/remotes, tail truncation on titles (1 line Mac, 2 lines iPhone), full text in `.help` and VoiceOver | Same as row |
| Large text | Rows expand without fixed height; `SegmentRow` and `ButtonPair` stack vertically; buttons wrap up to 3 lines | Same, full width |
| Phone not on same network | Paired Macs and SSH places stay reachable through the relay; callers see only permitted controls and `Change rights on your Mac.` | Actions allowed by `rights` |

## 4. What each tap, click and key does

Nothing installs, pairs, connects, moves work, forwards a port, shares a link, accepts a suggestion, or removes a helper without explicit person action.

| Action | Trigger | While under way | On failure |
| --- | --- | --- | --- |
| Pair second Mac | `Pair device` -> pick `Mac` and rights -> QR / link | Shows code with `Waiting for device`; expires in 600 s (`INVITATION_SECONDS`) | `Pairing code expired. Make a new one.` |
| Add SSH computer | `Add place` -> SSH alias from `~/.ssh/config` -> `Check` | Runs `ssh -T` preflight (no key files read, strict host keys) | Raw `ssh` stderr summary (unknown host key refused) |
| Install remote helper | Confirm path, size (~18 MB download, ~45 MB disk), OS -> `Install helper` | Streams upload/extract; cancels cleanly on `Cancel` | Deletes partial temp folder; remote unchanged |
| Remove remote helper | `Remove helper` -> confirm | Stops remote stdio process, deletes `~/.hypergravity/remote/` | Shows SSH error; marks `needs_removal` |
| Move session to place | `Move to place` -> confirm (shows project match, missing `.env` names) | Source locks read-only (`Moving to build-box`); target stays read-only until `finalize` | Before `finalize`: rollback to source; unacked `finalize`: `Fork here` (`new session_id`, incremented epoch) |
| Open remote server port | `Open` on a running remote port (`preview.md` / `v6`) | Opens single loopback tunnel `127.0.0.1:0` to that port | `Couldn’t reach port 5173 on build-box. The tunnel was closed.` |
| Change device rights | Mac only: tap device row -> `Look only`, `Answer`, or `Everything` | `PATCH /api/devices/{id}`; closes downgraded sockets | Reverts picker and shows error; old rights stay |
| Create guest link | `Share` -> `1 day` or `7 days` -> `Create link` | Generates link with `#` fragment keys; returned once | Shows error; no link stored |
| Revoke guest link | `Revoke` on row or `Share` sheet | `DELETE /api/guests/{id}`; drops sockets and relay proof hash | Keeps row and shows error |
| Accept / dismiss suggestion | `Accept` (`all` only) or `Dismiss` (`answer` or `all`) | `Accept` sends user message explicitly; never runs on arrival | Keeps suggestion pending with inline error |
| Mac keys | `⌘K` finds places and sessions; `Esc` closes sheets; `Return` confirms | Immediate | N/A |

Tap budget check against [the design notes](../contracts.md): see what needs me (0 taps), know whether it works (0 taps), say yes/no (1 tap on `Answer` or `Everything`), stop (1 tap), switch place/model (2 taps), revoke guest link (2 taps). No existing job gains a tap.

## 5. Data

### Existing code reused

- Pairing and transport: `pairing.py`, `door.py`, `channel.py`, `devices.py`, `relay.py`, `noise.py`, `cli.py`, `shared/Networking/Noise.swift`, `shared/Networking/MacChannel.swift`, `mac/Hypergravity/Model/Pairing.swift`.
- Secrets and copies: `files/hiding.py` (`looks_secret`, `looks_like_env`, `without_secrets`, `names_only`, `COULD_HOLD_KEYS`), `files/where.py` (`files_with_keys`), `files/keeping.py` (`key_of_this_mac`), `files/net.py` (`Nets`), `git_work.py` (`TOOL_FOLDERS`), `work_agreed.py` (`s3-2a`), `local_api.py` (`require_this_mac`), `files/api.py` (`may_see_keys`).

### Paired Mac outbound client and SSH stdio transport

- **Paired Mac**: uses the `HG3` Noise handshake. `devices._invitations` stores `(secret, expires_at, kind, rights)` bound server-side on `POST /api/pairing` and read inside `welcome()` (never trusting client `about`). Outbound paired Macs live in a separate mode-`0600` `<config_dir>/peers.json` (keyed by `server_id`, holding outbound X25519 keys, room ID, LAN/Tailscale/relay URLs), never colliding with `config.devices` or iOS `ConnectionConfigStore`. Add `Initiator` to `server/hypergravity_server/noise.py` (tested against `tests/Channel/Tests/ChannelTests/vector.json`) and a Python client `server/hypergravity_server/places/client.py` matching `MacChannel.swift`.
- **SSH computer (`places/ssh.py`)**: spawns `/usr/bin/ssh` using the person’s `~/.ssh/config`, `SSH_AUTH_SOCK`, and strict host keys (`-o BatchMode=yes -o StrictHostKeyChecking=yes -o ClearAllForwardings=yes`, never `StrictHostKeyChecking=no`, never `UserKnownHostsFile=/dev/null`, never reading `~/.ssh/id_*`). Unknown/changed host keys fail loudly so the person connects once in Terminal.
- **Remote helper bundle (`places/bundle.py`, `__main__.py`, `cli.py --stdio`)**: installed after one confirmation showing `~/.hypergravity/remote/<version>/`, about 18 MB download (`server/pyproject.toml` deps), about 45 MB disk, for **macOS 14+ (arm64, x86_64)** and **Linux (x86_64, arm64)** with Python 3.12+. Verifies archive SHA-256 before atomic move. Add `server/hypergravity_server/__main__.py` and `--stdio` in `cli.py` to skip `open_listening_sockets` and `uvicorn`, running length-framed JSON over stdin/stdout via `ssh -T <host> ~/.hypergravity/remote/<version>/bin/python -m hypergravity_server --stdio`. **Nothing listens on any TCP or UDP port remotely.** One-click removal kills the stdio process and deletes `~/.hypergravity/remote/`.
- **Preflight check**: reports `os`, `arch`, `python_version` (`>= 3.12`), `git_version`, free disk GB, installed/signed-in agents, and optional `hypergravity-engine` presence (`null` Git facts when absent, per `engine.md`).

### Project matching and fenced atomic session move

- **Same project**: `canonical_remote(url)` normalizes Git `origin` (lowercases host, strips scheme, userinfo, port 22/443, leading/trailing `/` and `.git`, converts `git@host:owner/repo` to `host/owner/repo`). No-remote folders stay place-scoped unless manually linked.
- **Secret-free export**: refuses with 409 while the session is working. Before exporting chat history, call `await agent.nets.begin(session_id, ...)` and scrub every message (**including `role == "user"`**) and metadata with `without_secrets` and `Nets.out_of` (do not rely on `db.py:_said`, which skips user messages). Scan Git history against `COULD_HOLD_KEYS` / `looks_secret`: if any commit tracks a secret file, refuse the move listing those paths (or strip them via explicit user choice) rather than sending a raw `git bundle`. Skip untracked/ignored `.env` files, exclude `TOOL_FOLDERS`, copy agreed state (`work_agreed.py`) and check definitions (results marked `old`), and attach `missing_env_keys` (names only).
- **Fenced two-phase move (never two writable owners)**: `session_moves` stores `session_id`, `held_by`, `epoch` (monotonic integer), `move_id`, and `move_state` (`idle`, `preparing`, `transferring`, `verifying`, `awaiting_finalize`, `committed`, `rolled_back`). Every write entry point (`agent.py`, `main.py`, `git_api.py`, `work_steps.py`, `files/api.py`) returns 409 whenever `move_state in ("transferring", "verifying", "awaiting_finalize")` or `held_by != this_place`:
  1. `preparing`: source checks target preflight, disk, remote match, and secret scan.
  2. `transferring`: source persists `move_state = "transferring"` and locks writes (409).
  3. `verifying` -> `awaiting_finalize`: target unpacks, verifies SHA-256, records `missing_env_keys`, persists `move_state = "awaiting_finalize"` (**remains strictly read-only**), and replies `ready_ack(move_id, epoch)`.
  4. `committed`: source persists `held_by = target_id`, `epoch += 1`, `move_state = "committed"` (stays read-only), then sends `finalize(move_id, new_epoch)`. Target unlocks writes only after receiving `finalize` matching `move_id` and `new_epoch`.
  5. **Drops and recovery**: if dropped before `finalize` is sent, source retries `abort(move_id)` and rolls back to `idle` (incrementing `epoch` so a late target stays fenced read-only). If `finalize` may have been sent and target is unreachable permanently, manual recovery never reclaims the same `session_id`: **Fork here** creates a new `session_id` on source from the local snapshot (leaving the old `session_id` fenced as `moved` so target’s copy stays strictly separate on reconnect).

### Remote models and single-port preview forwarding

- **Remote models**: `GET /api/places` returns cached models tagged with `place_id` and `place_name` (`Qwen3 32B, Studio`), refreshing in the background (3 s timeout) while `Places` or the picker is open. Inference streams over the existing Noise channel or SSH stdio stream; no weights copy.
- **Single-port preview (`preview.md` / `v6`)**: `POST /api/places/{id}/ports` takes explicit `port: int` (`1024..65535`, refusing privileged ports, wildcard binds, and the remote helper’s own `cfg.port`; max 4 open tunnels per place) and binds `127.0.0.1:0` locally. Paired Macs bridge via scoped remote route `WS /ws/places/tunnel/{port}` (scope `all`, forwarding strictly to remote `127.0.0.1:<port>`). SSH runs `ssh -N -o BatchMode=yes -o StrictHostKeyChecking=yes -o ExitOnForwardFailure=yes -L 127.0.0.1:<local>:127.0.0.1:<port> <host>`. Closes on Preview close, session end, helper shutdown, or `DELETE /api/places/{id}/ports/{tid}`.

### Device rights (fail-closed route registry)

`server/hypergravity_server/rights.py` defines `caller_rights(connection) -> str | None`: returns `None` for guests (`"guest" in scope`), `scope.get("rights")` for remote callers (`"phone" in scope`), and `"mac_only"` for verified loopback callers (valid bearer token, `is_this_mac`, and `Callers` check). Both `allow(scope)` and `files/api.py:may_see_keys` call `caller_rights(connection)`. `may_see_keys` allows only `("all", "mac_only")`, so loopback Mac and `hyg` work while `look`, `answer`, and `guest` get 403.

Every HTTP and WebSocket route declares `allow(scope)`. `p8-1` defines `rights.py` and tags all existing repository routes (plus `p8-1`'s device routes); `p8-1b` tags all remaining Step 2 to 5 routes from `pieces.txt` and enables `verify_route_scopes(app)` in `create_app()` (tested in `test_rights.py`, raising `RuntimeError` on any unmarked route). Step 6 to 8 feature pieces enforce `caller_rights` for their own new actions (`allow_site` in `v6-5a`/`v6-6`; `undo_merge` and `push_all` in `m6-6a`).

| Scope | Who passes | Exact routes |
| --- | --- | --- |
| `public` | Anyone | `GET /health` |
| `guest` | Valid non-expired, non-revoked guest link | `GET /api/guests/view`, `GET /api/guests/changes`, `POST /api/guests/suggest`, `WS /ws/guest` (that single session only) |
| `look` | `look`, `answer`, `all`, `mac_only` | `GET /api/status`, `/api/devices/me`, `/api/sessions`, `/api/sessions/search` (`l2-4`), `/api/sessions/{id}`, `/api/sessions/{id}/changes`, `/api/sessions/{id}/file` (secret files redacted via `names_only` unless `all`/`mac_only`), `/api/sessions/{id}/checks`, `/api/sessions/{id}/clash`, `/api/sessions/{id}/git`, `/api/sessions/{id}/restore`, `/api/sessions/{id}/agreed` (`s3-2a`), `/api/sessions/{id}/request` (`s4-7`), `/api/pending`, `/api/projects`, `/api/project`, `/api/project/piece`, `/api/project/checkpoints` (`p2-1b`), `/api/project/requests` (`s4-7`), `/api/project/issues` (`s4-7`), `/api/project/why-line` (`s4-7`), `/api/running`, `/api/workspaces/suggested` (`f2-1`), `/api/workspaces/starters` (`f2-1`), `/api/agents`, `/api/agents/mcp` (`w5-8a`), `/api/tools` (`t5-2a`), `/api/tools/servers/{id}` (`t5-2a`), `/api/tools/skills/{id}` (`t5-2a`), `/api/workers` (`l5-1`), `/api/workers/runs` (`l5-5b`), `/api/races/{race_id}` (`l5-6`), `/api/groups` (`l5-7`), `/api/groups/{group_id}` (`l5-7`), `/api/models`, `/api/models/loading`, `/api/models/settings`, `/api/models/suggested`, `/api/models/search`, `/api/models/downloads`, `/api/files/open` (`may_see_keys` hides secrets), `/api/files/names`, `/api/files/words`, `/api/files/folder`, `/api/env`, `/api/env/kept`, `/api/places`, `/api/places/{id}`, `/api/guests` (no secrets), `POST /api/sessions/{id}/seen`, `POST /api/sessions/{id}/git/draft` (`s4-7`), `POST /api/project/checkpoints/{id}/preview` (`p2-1b`), `POST /api/groups/propose` (`l5-7`), `DELETE /api/devices/me`, `WS /ws/events` (`l5-6`, read-only), `WS /ws/sessions/{id}` (`ping` only), `WS /ws/files` (watch only) |
| `answer` | `answer`, `all`, `mac_only` | `look` plus `POST /api/approvals/{id}` (rejects `approve_always` with 403), `POST /api/questions/{id}`, `POST /api/agents/mcp/requests/{id}` (`w5-8a`; `bring_in` approve checks `all`), `POST /api/sessions/{id}/do` (`allow`, `refuse`, `stop` only; others 403), `DELETE /api/sessions/{id}/checks`, `DELETE /api/sessions/{id}/land`, `DELETE /api/sessions/{id}/review` (`s3-5`), `DELETE /api/project/merge-all` (`s4-7`), `POST /api/tools/servers/{id}/stop` (`t5-2a`), `POST /api/sessions/{id}/suggestions/{sid}` (`action == "dismiss"` only), `PUT/DELETE /api/devices/me/push` (`n2-3`), `POST /api/presence` (`n2-3`), `WS /ws/sessions/{id}` (adds single-shot `approval_decision` without `approve_always`, `question_answer`, `stop_generation`) |
| `all` | `all`, `mac_only` | `answer` plus `GET /api/workspaces`, `POST /api/sessions`, `PATCH/DELETE /api/sessions/{id}`, `POST /api/sessions/{id}/undo-delete` (`l2-1`), `POST /api/sessions/{id}/do` (all steps incl. `always_allow`; `v6`/`m6` add `allow_site`/`undo_merge`/`push_all`), `POST /api/sessions/{id}/checks`, `/fix`, `/land`, `/clean-up`, `/reset-care` (`t5-2a`), `/move`, `/move/reclaim`, `/review` (`s3-5`), `/comments` (`s3-2b`), `/parts/undo` (`s3-4`), `/request/{action}` (`s4-7`), `/suggestions/{sid}` (`accept`), `PATCH /api/sessions/{id}/agreed` (`s3-2a`), `PATCH /api/sessions/{id}/comments/{cid}` (`s3-2b`), `DELETE /api/sessions/{id}/comments/{cid}` (`s3-2b`), `PATCH /api/sessions/{id}/parts/include` (`s3-4`), `PUT /api/sessions/{id}/fine` (`s3-4`), `POST /api/sessions/{id}/git/*` (except `/draft`), `POST /api/sessions/{id}/restore`, `PATCH /api/project`, `POST /api/project/checkpoints` (`p2-1b`), `POST /api/project/checkpoints/{id}/restore` (`p2-1b`), `POST /api/project/merge-all` (`s4-7`), `POST /api/requests/open` (`s4-7`), `POST /api/project/issues` (`s4-7`), `PATCH /api/project/issues/{number}` (`s4-7`), `POST /api/running/stop`, `POST/DELETE /api/agents/{id}/sign-in`, `PATCH /api/tools/web` (`t5-2a`), `POST /api/tools/web/secret` (`t5-2a`), `POST/PATCH/DELETE /api/tools/servers` and `/{id}` (`t5-2a`; `stdio`/`command`/`args`/`env_keys`/loopback check `mac_only`), `POST /api/tools/servers/{id}/retry` and `/secret` (`t5-2a`; `env` checks `mac_only`), `PATCH /api/tools/skills/{id}` (`t5-2a`), `POST /api/races` (`l5-6`), `POST /api/races/{race_id}/keep` and `/remove-loser` (`l5-6`), `POST /api/groups` (`l5-7`), `PATCH /api/groups/{group_id}` (`l5-7`), `POST /api/groups/{group_id}/start` and `/land` (`l5-7`), `POST /api/models/load`, `/unload`, `/load/cancel`, `/downloads`, `/helper`, `/downloads/{id}`, `/trash`, `PUT /api/files/save`, `POST /api/files/new`, `/rename`, `/delete`, `/undo`, `GET/POST/DELETE /api/files/dropped*`, `POST /api/env/show`, `/save`, `/paste`, `/make`, `/kept/{id}/back`, `POST /api/secrets/{id}`, `POST/DELETE /api/places/{id}/ports*`, `WS /ws/places/tunnel/{port}`, `POST/DELETE /api/guests*`, full `WS /ws/sessions/{id}` |
| `mac_only` | Verified loopback + `Callers` | `GET/PATCH /api/settings`, `GET/POST/DELETE /api/pairing`, `POST /api/pairing/rotate`, `GET/PATCH/DELETE /api/devices*` (except `/me`), `POST /api/lmstudio/start`, `PATCH /api/models/settings`, `POST/DELETE /api/models/places`, `POST /api/models/reveal`, `POST /api/project/init` (`p2-1b`), `POST /api/project/publish` (`s4-7`), `POST/DELETE /api/agents/accounts*` (`w5-7b`), `POST/DELETE /api/agents/acp*` (`w5-7b`), `POST/PATCH/DELETE /api/agents/endpoints*` (`w5-7b`), `PATCH /api/agents/mcp` and `POST /api/agents/mcp/rotate` (`w5-8a`), `POST/DELETE /api/tools/servers/{id}/sign-in` (`t5-2a`), `POST/DELETE /api/tools/skill-folders` (`t5-2a`), `POST /api/tools/skills/{id}/reveal` (`t5-2a`), `PATCH /api/workers/settings` (`l5-1`), `POST /api/places/ssh`, `POST /api/places/{id}/install`, `DELETE /api/places/{id}/helper`, `DELETE /api/places/{id}` |

`dispatch_ws_client_event` receives `caller_rights(websocket)` and returns an `error` frame for disallowed events. Legacy paired phones without a saved `rights` field migrate to `"all"`; new pairings require an explicit choice bound in `devices._invitations`. `PATCH /api/devices/{id}` closes affected sockets when rights drop.

### Guest links, Noise PSK, and relay isolation

- **Link and crypto**: `https://<relay>/guest#<room_id>.<guest_proof>.<mac_pub>.<guest_id>.<noise_psk>` (or `hypergravity://guest#<room_id>.<guest_proof>.<mac_pub>.<guest_id>.<noise_psk>`, parsed by `g8-1b`'s `DeepLink.parse`). All secrets stay in `#` (never sent in HTTP requests, query params, or logs). Because `Responder.answer()` (`noise.py:113`) needs the raw 32-byte PSK, `guest_links` stores `psk_enc` sealed with `files/keeping.py:key_of_this_mac()` (AES-GCM; guest creation refuses if the Keychain key is unavailable) plus `token_hash` (SHA-256 of the guest link token, checked via `hmac.compare_digest` inside the Noise channel). Plaintext link returns once on `POST /api/guests`.
- **Separate relay guest pool**: the guest link carries its own per-guest `guest_proof`, never the owner's `wormhole_client_proof`. On `POST /api/guests` (and `DELETE /api/guests/{id}`), the host registers (or deletes) `sha256(guest_proof)` on the relay room via `X-Wormhole-Host-Auth` (same auth model as `handlePush`). Browser WebSockets cannot set custom headers, so `role:guest` sends `guest_proof` in its **first JSON frame** after upgrade (never in URL query params). The relay keeps guests in a separate `role:guest` tag/pool with its own cap (`8`) and rate limit that can **never** evict `role:client` phones or Macs. `MAX_CLIENTS_PER_ROOM` for `role:client` rises from `4` to `16` (matching `relay.py:MAX_PEERS`).
- **Session lifecycle**: `devices.meet()` checks `guest_check` when `device_id` is absent from `config.devices`; `devices.welcome()` and `devices.gone()` use a separate `_guests: dict[str, list[Connection]]` map (never writing `config.devices` or touching `_invitations`). `channel.py:_introduce()` populates `scope["guest"]`, `scope["device_kind"] = "guest"`, and `scope["rights"] = "guest"`. Revoking deletes the relay proof hash, sets `revoked_at`, and closes live `_guests` connections at once.
- **Scrubbing and suggestions**: `GET /api/guests/view` and `/changes` call `await agent.nets.begin(session_id, ...)` before applying `without_secrets` and `Nets.out_of` (covering post-restart helpers), and exclude `looks_secret` files. `guest_suggestions` (`status`: `pending`, `accepted`, `dismissed`; 4,000-char cap; 10/min per link) never reaches an agent until an `all` caller accepts it. Relay sees only opaque frames, sizes, times, and proof hashes.

### New routes summary

| Route | Scope | Notes / Older helper |
| --- | --- | --- |
| `POST /api/pairing` | `mac_only` | Optional `kind`, `rights` stored in `_invitations` (older helper omits) |
| `GET /api/devices/me` | `look` | `{id, kind, rights, route}` for calling device (404: assume `all`) |
| `PATCH /api/devices/{id}` | `mac_only` | `{"rights": "look" \| "answer" \| "all"}` (owned by `p8-1`; `t6-3a` extends it with optional `allow_terminal: bool`, effective only when `rights == "all"`) |
| `GET /api/places`, `/api/places/{id}` | `look` | Cached places, models, preflight, remote matches (404: keeps `This Mac`) |
| `POST /api/places/ssh`, `/{id}/install`, `DELETE /{id}/helper`, `/{id}` | `mac_only` | SSH add, install, uninstall, forget (404: hides `Add place`) |
| `POST /api/sessions/{id}/move`, `/move/reclaim` | `all` | Fenced move, `missing_env_keys`, fork-on-reclaim returning new `session_id` (404: hides move) |
| `POST/DELETE /api/places/{id}/ports*`, `WS /ws/places/tunnel/{port}` | `all` | Single-port tunnel excluding `cfg.port` (404: hides remote `Open`) |
| `GET /api/guests` / `POST /api/guests` / `DELETE /api/guests/{id}` | `look` / `all` / `all` | List (no secrets), create once, revoke immediately (404: hides `Share`) |
| `POST /api/sessions/{id}/suggestions/{sid}` | `answer` (`dismiss`) / `all` (`accept`) | Explicit review before any agent sees guest text |
| `GET /api/guests/view`, `/changes`, `POST /suggest`, `WS /ws/guest` | `guest` | Single-session scrubbed view + suggestion submit |

## 6. Words (drafts)

Follows [voice.md](../voice.md): US English, sentence case, curly apostrophes (`’`) and quotes (`“ ”`), no em dashes, no exclamation marks, no periods on headings/lines/buttons, periods on notes and errors, no banned jargon. In the table, `/` separates distinct controls.

| Place | Draft text |
| --- | --- |
| Sidebar / `MacScreen` title / button | `Places` / `Add place` |
| Section headings | `Computers`, `Paired devices`, `This device`, `Guest links` |
| Empty computers note | `Pair another Mac or add an SSH computer.` |
| Place kinds / states | `This Mac`, `Paired Mac`, `SSH`, `Checking computer`, `Helper missing`, `Offline` |
| SSH trust note | `Uses your own SSH config, agent, and host keys. Hypergravity never reads key files.` |
| SSH install confirm | `Install Hypergravity helper on build-box? Uses about 45 MB at ~/.hypergravity/remote. Opens no network ports.` / `Install helper` |
| SSH remove confirm | `Remove Hypergravity helper from build-box? Sessions stay on your Mac.` / `Remove helper` |
| Missing before start | `Codex isn’t installed on build-box. Install it there or pick another agent.` |
| Device rights labels / notes | `Look only` (`View sessions and changes.`), `Answer` (`View, answer approvals, and stop runs.`), `Everything` (`Full control, including edits and keys.`) |
| iPhone rights note | `Change rights on your Mac.` |
| Move menu / confirm | `Move to place` / `Move session to build-box? Secrets and .env files stay on this Mac.` / `Move` |
| Move secret / missing notes | `Tracked secret files block moving: .env.prod.` / `Missing on build-box: OPENAI_API_KEY. Add them there before running.` |
| Move interrupted / fork | `Connection dropped during move.` / `Fork here` / `Fork this session here? Creates a separate copy on this Mac so both sides never overwrite each other.` |
| Port forward error | `Couldn’t reach port 5173 on build-box. The tunnel was closed.` |
| Guest link menu / TTL / privacy | `Share` / `1 day`, `7 days` / `Create link` / `Revoke` / `Shows this session and its changes only. Never keys, other sessions, or files outside it.` |
| Guest suggestion banner | `Sam suggested a message. Nothing runs until you accept.` / `Accept`, `Dismiss` |
| Older helper / `hyg` help | `Update Hypergravity on your Mac to manage places, device rights, and guest links.` / `hyg places`, `hyg move PLACE`, `hyg share --ttl day\|week` |

## 7. Pieces to build

Short plan name: `p8`. Each piece fits in one sitting (600 lines at most with tests).

| # | Title | After | Files | Done when | Tests |
| --- | --- | --- | --- | --- | --- |
| 1 | Rights helper, existing route scopes, and WS gating | none | `server/hypergravity_server/rights.py` (new), `server/hypergravity_server/devices.py`, `server/hypergravity_server/channel.py`, `server/hypergravity_server/local_api.py`, `server/hypergravity_server/files/api.py`, `server/hypergravity_server/main.py`, `server/hypergravity_server/work_api.py`, `server/hypergravity_server/work_steps.py`, `server/hypergravity_server/agents_api.py`, `server/hypergravity_server/git_api.py`, `server/hypergravity_server/localmodels/routes.py`, `server/tests/test_rights.py` (new) | Builds before all other route-adding pieces; defines `caller_rights(connection)` (verified loopback is `mac_only`, guests `None`), `allow(scope)`, and `verify_route_scopes(app)` (tested in `test_rights.py` over existing routes; enabled in `create_app()` by `p8-1b` once `pieces.txt` routes are tagged); `may_see_keys` allows `all`/`mac_only`; owns `GET /api/devices/me` (`look`), `DELETE /api/devices/me` (`look`), and `PATCH /api/devices/{id}` (`mac_only`, with `devices.on_change` hook reused by `t6-3a`); `devices._invitations` binds `(secret, expires_at, kind, rights)`; `dispatch_ws_client_event` and existing `always_allow`/`approve_always` enforce rights (`allow_site` moves to `v6-5a`/`v6-6`, `undo_merge`/`push_all` to `m6-6a`) | `server/tests/test_rights.py` |
| 1b | Tag Step 2 to 5 routes and enable fail-closed check | p8-1, p2-1b, n2-3, f2-1, l2-4, s3-5, l5-7 | `server/hypergravity_server/search.py`, `server/hypergravity_server/tools_api.py`, `server/hypergravity_server/workers_api.py`, `server/hypergravity_server/races.py`, `server/hypergravity_server/groups.py`, `server/hypergravity_server/work_api.py`, `server/hypergravity_server/local_api.py`, `server/hypergravity_server/agents_api.py`, `server/hypergravity_server/git_api.py`, `server/hypergravity_server/main.py`, `server/tests/test_rights.py` | Tags every Step 2 to 5 route listed in the section 5 scope table with `allow(scope)` (including `search.py`, `tools_api.py`, `workers_api.py`, `races.py`, `groups.py`, `/ws/events`, and non-`mac_only` routes across `work_api.py`/`local_api.py`/`agents_api.py`/`git_api.py`/`main.py`), enables `verify_route_scopes(app)` inside `create_app()`, and tests startup fails closed on any untagged route | `server/tests/test_rights.py` |
| 2 | Relay client cap, guest pool, and first-frame auth | none | `relay/src/index.ts`, `relay/src/guest.ts` (new), `relay/src/guest.test.ts` (new) | `MAX_CLIENTS_PER_ROOM` raised to `16`; `role:guest` uses separate pool (cap `8`, never evicts `role:client`), first-frame `guest_proof` auth (no URL query secret), host endpoints to register/revoke `sha256(guest_proof)`, and minimal static guest viewer parsing `#` fragment locally (preserving `r7-2a` hook routes in `index.ts`) | `relay/src/guest.test.ts` |
| 3 | SSH transport, `__main__.py`, `--stdio`, and bundle | p8-1 | `server/hypergravity_server/__main__.py` (new), `server/hypergravity_server/cli.py`, `server/hypergravity_server/places/__init__.py` (new), `server/hypergravity_server/places/ssh.py` (new), `server/hypergravity_server/places/bundle.py` (new), `server/tests/test_places_ssh.py` (new) | `python -m hypergravity_server --stdio` skips `open_listening_sockets` and `uvicorn`; SSH uses `StrictHostKeyChecking=yes` and `BatchMode=yes`, never reads key files, verifies SHA-256, installs/removes `~/.hypergravity/remote/<version>/`, reports missing deps/agents. By hand: install and remove the remote helper on a real SSH computer. | `server/tests/test_places_ssh.py` |
| 4 | Noise initiator, outbound peers, models, and tunnels | p8-1, p8-3 | `server/hypergravity_server/noise.py`, `server/hypergravity_server/places/client.py` (new), `server/hypergravity_server/places/registry.py` (new), `server/hypergravity_server/places/tunnels.py` (new), `server/hypergravity_server/places/api.py` (new), `server/hypergravity_server/config.py`, `server/hypergravity_server/main.py`, `server/tests/test_places_api.py` (new) | Adds `Initiator` to `noise.py` (vector-tested), Python `MacClient`, mode-`0600` `peers.json`, `/api/places*` declaring `allow("look")` / `allow("mac_only")` / `allow("all")`, canonical remotes, tagged remote models, `WS /ws/places/tunnel/{port}` (`allow("all")`, blocks `cfg.port`), and SSH `-N -L` with `BatchMode=yes`, `StrictHostKeyChecking=yes`, `ExitOnForwardFailure=yes` | `server/tests/test_places_api.py` |
| 5 | Fenced atomic move, secret scrub, and write locks | p8-4, s3-2a | `server/hypergravity_server/places/move.py` (new), `server/hypergravity_server/places/api.py`, `server/hypergravity_server/models.py`, `server/hypergravity_server/work_keeper.py`, `server/hypergravity_server/agent.py`, `server/hypergravity_server/main.py`, `server/hypergravity_server/git_api.py`, `server/hypergravity_server/work_steps.py`, `server/hypergravity_server/files/api.py`, `server/tests/test_places_move.py` (new) | Declares `allow("all")` on `/move` and `/move/reclaim`; lazy `session_moves` with `epoch`, `awaiting_finalize`, `finalize`, and fork-on-reclaim (new `session_id`); calls `agent.nets.begin()` and scrubs all messages incl. `role == "user"`; blocks tracked `looks_secret` Git history; returns 409 on every write route while transferring or not held here | `server/tests/test_places_move.py` |
| 6 | Guest links, encrypted PSK, relay proofs, and review | p8-1, p8-2, p8-5 | `server/hypergravity_server/guests.py` (new), `server/hypergravity_server/devices.py`, `server/hypergravity_server/channel.py`, `server/hypergravity_server/relay.py`, `server/hypergravity_server/words.py`, `server/hypergravity_server/main.py`, `server/tests/test_guests.py` (new) | Declares `allow(scope)` on all guest routes (`look` GET `/guests`, `all` POST/DELETE `/guests`, `answer`/`all` `/suggestions/{sid}`, `guest` `/guests/view`, `/changes`, `/suggest`, `WS /ws/guest`); lazy `guest_links` (`psk_enc` via `key_of_this_mac()`, `token_hash`) and `guest_suggestions`; `_guests` map in `devices.py` (never writes `config.devices`); `channel._introduce()` sets `guest`/`device_kind`/`rights`; registers/revokes relay `guest_proof`; calls `agent.nets.begin()` before scrubbing | `server/tests/test_guests.py` |
| 7 | Shared Swift models, networking, and decisions | w5-3, l5-8 | `shared/Models/Places.swift` (new), `shared/Networking/PlacesCalls.swift` (new), `shared/Models/Agents.swift`, `shared/Models/ProtocolModels.swift`, `shared/Design/Copy.swift`, `tests/Tests/SharedTests/PlacesTests.swift` (new) | Decodes places, `/api/devices/me`, rights, moves, guest links, suggestions kindly; includes `CanonicalRemote`, `RightsPolicy`, `PlacePickerModel`, and 200-item folding | `tests/Tests/SharedTests/PlacesTests.swift` |
| 8 | Mac Places UI, pairing rights, move, and guests | p8-4, p8-5, p8-6, p8-7, w5-9, l5-9, s4-9 | `mac/Hypergravity/Views/PlacesView.swift` (new), `mac/Hypergravity/Views/GuestShareSheet.swift` (new), `mac/Hypergravity/Views/Sidebar.swift`, `mac/Hypergravity/Views/MacView.swift`, `mac/Hypergravity/Views/PairView.swift`, `mac/Hypergravity/Views/SettingsView.swift`, `mac/Hypergravity/Views/WorkerChoice.swift`, `mac/Hypergravity/Views/ConversationView.swift`, `mac/Hypergravity/Model/AppModel.swift`, `mac/Hypergravity/Model/Pairing.swift`, `mac/Hypergravity/Model/WindowModel.swift`, `mac/Hypergravity.xcodeproj/project.pbxproj`, `mac/Tests/ModelTests.swift` | Retitles `This Mac` to `Places`, adds SSH setup/install/remove, pairing rights picker, Mac-only rights editor, move/fork sheet, remote model labels, guest share/suggestion UI, and registers new files in `project.pbxproj`. By hand: pair a second Mac, change device rights, and accept a guest suggestion in the window. | `mac/Tests/ModelTests.swift` |
| 9 | iPhone Places UI, `/devices/me`, and guest share | p8-4, p8-5, p8-6, p8-7, w5-10, l5-10, s4-10 | `ios/Hypergravity/Views/PlacesScreens.swift` (new), `ios/Hypergravity/Views/MacScreen.swift`, `ios/Hypergravity/Views/ConnectionScreen.swift`, `ios/Hypergravity/Views/WorkerPicker.swift`, `ios/Hypergravity/Views/ChatScreen.swift`, `ios/Hypergravity/App/AppState.swift`, `ios/Hypergravity/App/Navigator.swift`, `ios/Hypergravity.xcodeproj/project.pbxproj` | Retitles `Your Mac` to `Places`, calls `GET /api/devices/me` (never `GET /api/devices`), shows remote places/models, guest share/revoke, suggestion actions gated by `rights`, and registers new files in `project.pbxproj`. By hand: check Places, This device rights, and guest revoke on an iPhone. | `tests/Tests/SharedTests/PlacesTests.swift` |
| 10 | Terminal (`hyg places`, `hyg move`, `hyg share`) | p8-5, p8-6, l5-11 | `server/hypergravity_server/hyg/places.py` (new), `server/hypergravity_server/hyg/move.py` (new), `server/hypergravity_server/hyg/share.py` (new), `server/hypergravity_server/hyg/__main__.py`, `server/tests/test_hyg_places.py` (new) | Puts `hyg places`, `hyg move`, and `hyg share` in separate files with one line each in `__main__.py`, plus `hyg -P/--place`, `--json`, and TTY confirmation before helper install or work move | `server/tests/test_hyg_places.py` |

## 8. What is left out on purpose, and what is not certain

**Left out on purpose:**
- Automatic SSH key generation, reading `~/.ssh/id_*`, or bypassing `StrictHostKeyChecking`.
- Wildcard or multi-port forwarding across machines, and forwarding the remote helper’s own `cfg.port`.
- Automatic copying of `.env` files, Keychain entries, or agent logins between places.
- Windows remote SSH helper support (deferred to step 9).
- Multi-user guest editing, guest-triggered agent runs, and automatic background load balancing.

**Expectations from concurrent step 6 to 8 contracts:**
- `preview.md` (`v6`): accept a `local_url` from `POST /api/places/{id}/ports` and a `close` callback closing the tunnel when Preview closes.
- `terminal.md` (`t6`): route remote terminals through the existing Noise stream or SSH `-T` channel with no extra listening port.
- `documents.md` (`d6`), `several.md` (`m6`): key project matching on `canonical_remote` and exclude secrets during multi-repo moves.
- `rules.md` (`r7`), `night.md` (`g7`): honor `held_by` and `move_state` so scheduled/night runs skip moving sessions, and tag new routes with `allow(scope)`.
- `speaking.md` (`a8`), `glance.md` (`g8`), `moving-in.md` (`i8`): enforce `caller_rights` before Shortcuts, voice, or import writes, and tag new routes with `allow(scope)`; `g8-1b`'s `DeepLink.parse` reads `hypergravity://guest#...`; `i8-2a..2g` wraps `Copy.swift`/`words.py` last.

**Not certain:**
- Guest web viewer bundle size and WebCrypto support on older mobile Safari; keep the static `relay/` page tiny with zero third-party requests.
- Exact compressed wheel size (~18 MB target) across Linux glibc vs musl (`cryptography` native extensions); measure before shipping piece 3.
- Whether `ssh` ControlMaster multiplexing helps responsiveness without leaving stale sockets on sleep/wake; start with clean `ssh -T` sessions.
- Whether pure-script checks should stay valid across macOS/Linux moves; marking them `old` on target OS change is safer.
- Headless SSH helpers without an unlocked login Keychain cause `key_of_this_mac()` to return `None`, blocking guest-link creation there until unlocked.

## 9. cloud-1. Where a session starts

This Mac is always the default. For a GitHub project root with a named branch,
Claude Code with --cloud and a Claude account, offer Claude's cloud at start.
Keep cloud receipts separate from local agent runs. Old helpers hide the
choice. Old apps see only copies brought home. Reload on open, foreground
and periodically while visible. Never resend on reconnect.

Authenticated all rights only. JSON POST unless noted. No attachments, local tools or modes.

* GET /api/cloud/folders returns distinct receipt folders, newest first,
  for the session lists. Only /list checks the current origin. Forget hides
  a receipt on this device. It leaves consent, local copies and Claude alone.
* /api/cloud/list {folder, inspect=false} returns {repository, branch,
  available, agreed, sessions, pushed, commits, files, warning}. repository
  is owner/name. Sessions are newest first even if sign-in later fails.
  Missing facts are null. Only inspect checks origin, while visible, caching
  its heads for a minute per project. pushed means the branch exists there.
  commits counts local commits absent from that branch (from all heads if
  unpublished). files counts changed and untracked paths. Before consent
  warning flags possible keys in history. Warn once, still check each message.
* /api/cloud/push {folder, repository, branch} returns {pushed}. Require
  the usual push confirmation for the exact tip and GitHub destination.
* /api/cloud/start {folder, repository, branch, text, agree=false} returns
  {id, remote, messages, local, candidates}. id is a local UUID, remote is a session_
  or cse_ id or null, messages are the person's texts, local is the imported
  session id or null. Save consent for resolved root and repository before
  launching. Recheck identity and require the branch on origin. Save origin
  branch names and commits privately. Allow 120 seconds for --cloud.
  Ask once whether Anthropic may receive
  messages and access pushed GitHub code on the person's plan. Local files,
  edits and unpushed commits stay here. Use an empty temporary Git repository
  with a clean origin and branch so even bundle fallback has no project files.
* /api/cloud/send {id, text} returns the updated receipt after a matching
  JSON acknowledgement. Never retry an uncertain delivery.
* Inspected receipts suggest candidates [{name, commit, timestamp}] for
  new or moved branches since launch, claude/ first. Fetch objects for last
  commit time in Unix seconds. Git cannot identify who pushed or when.
  Null means unavailable, [] means nothing pushed yet. Offer one directly,
  several in a menu and manual entry under Another branch.
* /api/cloud/bring {id, branch, commit=null} checks origin again and fetches
  the selected branch. Reject a moved selection. Require shared history
  and make an ordinary session in a fresh copy
  targeting the current local branch. Return SessionSummary. No automatic
  merge, push, project script or remote stop.

No documented CLI cloud status, transcript or stop. Ask the person to check with
Open on web and Stop on web at https://claude.ai/code/<remote>. Unknown
start opens the session list instead. Never infer work or completion.
The local work list starts at import. WorkRecord.imported_branch lets the
engine review the range from the shared commit before the first local turn.
422 means invalid request. 409 means missing consent, project changed,
Claude unavailable, unsafe text or branch, no remote id or import failed.
404 means missing receipt. A start without a verified id stays unconfirmed.
502 means delivery uncertain, check on web. Connection failure keeps the
last list with a warning. Never display raw command output.

### Later. Start directly on another computer

Reuse Places identity, strict SSH and paired encrypted helper transport.
Require a reachable compatible Mac or Linux helper, explicit destination
and project mapping, its own signed-in agents and rights bounded by the caller.
Clone a pinned pushed commit there with its credentials. Never forward SSH
keys, sockets or .env. Require durable request id, single writer lease,
remote session id, event cursor and snapshot on reconnect. Stop needs
remote acknowledgement. Unreachable means unknown until resync. Bring a
verified branch into a fresh copy only on request. No provisioning or sync.
