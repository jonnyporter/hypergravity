# Remote desktop on iPhone

## Before leaving

1. Pair a full access phone. After the scan, the computer replaces the code with setup for that device. On iPhone, Hypergravity offers setup once per eligible device, including existing pairings. The phone offers its public key when the computer is unlocked and confirms the phone has no registered key. Screen access starts off.
2. Choose **See** or **See and control** on the computer and authenticate locally. Approve Screen Recording for Hypergravity Hands. Control also needs Accessibility. Recheck both after returning from System Settings. If setup was skipped, open **Remote desktop** on iPhone, then **Set up viewing** if offered. Resume at **Settings > Connection** beside that phone on the computer. There is no need to forget the pairing.
3. Check the relay connection and the option to keep the computer awake on power. Test over cellular from **Test remote desktop**. A granted permission alone cannot establish reachability from another network.

## Opening the screen

Remote desktop opens from Home or Computer on the iPhone. The phone refreshes while waiting for the computer. Device authentication and macOS permissions still apply. Show each waiting session and keep the screen controls separate. Show Control screen only when this phone can control the Mac. Offer View screen separately. No picture on entry. Say on the page when the Mac is locked. A phone cannot see or unlock it. Keep conversations, questions and starting work available, and hide setup and viewing. One main display, one phone at a time. No audio, files or clipboard service. Only a sleeping display can be woken.

## Access

Only a paired phone with `all` may use the page. No guest, other Mac, agent tool or loopback viewer. Rights and device kind come from the channel and the live device list. Only the Mac app that started this helper may enable access. Settings by the paired phone offers Off, See and See and control. It starts off. The signed Mac app stores each decision in its private data protection Keychain group after first unlock, on this Mac only. Builds without the group show that access ends with the helper. Off, removal and a rights downgrade revoke the decision and remove it from the Keychain. Only a revocation stamp lives with the pairing. The stamp alone grants nothing. Turning it on requires the Mac's own authentication and [one decision](asking-first.md) naming the phone, scope and risk. No older client exception.

For each start the phone uses a fresh authentication context and a Secure Enclave signing key protected by user presence (Face ID, Touch ID or passcode). The helper verifies a new challenge with the key pinned at the Mac decision. Replacing the key needs a new decision. An unlocked stolen phone can read Remote desktop and existing work. A thief taking an already open screen can use that session until stopped. Someone with the code can start again. Control can act as the owner, including in a terminal. Turn off access or remove the phone at the Mac. This trusts the phone app at setup and the signed local programs. A hostile client at setup could supply its own key. A program that can replace the helper is outside this boundary.

## Calls

All fields below are JSON unless binary. Missing facts mean unknown. Unknown permissions mean off.

| Call | Result |
| --- | --- |
| `GET /api/screen/check` (all, phone) | `locked,battery,lid_closed,question,recording,accessibility` optional booleans, `low_disk` when free space is known (below 5 GiB), `busy` for active runs, `waiting` list of `session,agent,why`, `mode` and `prepared`. No window text. |
| `POST /api/screen/key` (all, phone) | `key` base64 X9.63 P256 public key. Returns `prepared`. No grant. |
| `GET /api/screen/{device}` (mac_only) | `prepared,mode` where mode is `off`, `see` or `control`. |
| `PATCH /api/screen/{device}` (mac_only) | `mode`, same result. Enabling needs a single use code from `POST /api/sure` bound to the live grant and public key, sent in `X-Hypergravity-Code`. Enabling also returns `decision` with `device,key,mode,when` (Unix seconds) and `epoch` (revocation stamp). Off stops at once. |
| `POST /api/screen/restore` (mac_only) | Only the app that started the helper may replay its Keychain `decision` after restart. `kept:false` means delete the stale choice. Connection errors leave it intact. |
| `WS /ws/screen` (all, phone) | Only on the existing Noise channel over LAN or relay. No reconnect or upgrade in place. |

From check to challenge to viewing or controlling to ended. The Mac sends `{challenge}` (32 random bytes in base64). Within 30 s send `{mode,codec,signature}` for see or control and hevc or h264. Sign UTF-8 `screen/1|challenge|mode|codec` with ECDSA SHA256, DER in base64. The first picture follows the visible Stop mark. Choose viewing or control before authentication. A new access level requires a new start.

After checking lock, display and permissions, Hands declares remote activity and holds off idle display sleep. Wait at most two seconds for the display, then check again before showing the mark. Release both assertions on failure or end. This cannot wake a sleeping Mac or bypass a lock.

One binary message per changed frame. Byte 1 for H.264 or 2 for HEVC, then two or three parameter sets respectively, each prefixed with its four byte big endian size, then the length-prefixed sample. Reply `{ack:n}` after decoding frame n starting at 1. One outstanding frame. Keep the latest change before encoding. A reply over 120 ms drops one level. 24 consecutive replies under 65 ms restore one. The limits are 1920, 1280 and 800 pixels on the long edge, 30, 18 and 9 frames per second, and 4, 1.5 and 0.48 Mbit/s. Idle sends only `{ping:true}` from the phone every 10 s. Send `{stop:true}` to end.

Control alone accepts `{input:{kind,...}}`. `tap,right,double,dragStart,dragMove,dragEnd,drag,scroll` take `at:[x,y]` in 0 to 1 from top left. Only clicks take optional `modifiers`, a list of cmd or shift or both, for that click alone. A hold clicks right on release unless it moves. A moving hold sends the start point, the latest position up to 25 times a second and the release point. Hands releases on cancellation, refusal, another gesture, four seconds without a move or any end. A stationary finger repeats the last point each second. Older `drag` adds `to:[x,y]`, scroll adds signed pixel `dy` with magnitude 1 to 2000. `key` takes one `key` such as cmd+c up to 64 bytes, `text` takes printable `text` up to 64 characters. Check the target before each group of eight letters. Keep checking lock and secure input per letter. Pinch and pan stay on the phone. A separate instance of signed Hands accepts only the person's channel. Its events carry a separate marker. No agent session, window inspection or model record. Never extract secure text. Show only what macOS draws. Block macOS secure input, known secure fields and macOS question dialogs. An unknown Accessibility target alone does not block a tap. Check session, login window and permissions even while idle.

## Manual input

In Touch, tap the picture to click, hold for a right click or drag, swipe to scroll and pinch to zoom. In Trackpad, one finger moves a crosshair locally. A tap clicks at the crosshair and a two-finger swipe scrolls there. Slow movements allow finer adjustments. There is no hover event on the Mac. In either mode the Type button opens the keyboard. Changing modes releases a drag, clears one-shot modifiers and resets the local view. Both use the same phone input messages. Losing the connection, changing the paired computer or leaving the app ends control.

## Failure and end

| Condition | Result |
| --- | --- |
| No helper, old route or unknown facts | Offer a retry or an update. Never start from unknown lock or permission. |
| No rights, unknown phone, wrong caller, off | 403 or socket 4403. Revocation ends a live session. |
| Invalid request, stale decision or key | 422 for malformed fields, 409 to review again. |
| Authentication cancelled, bad proof or timeout | Close without capture, 4403 for refusal. |
| Another viewer | 4409. Leave them alone. |
| Locked, off console, login window, display lost | End with `locked`. Unlock there. |
| Screen Recording or needed Accessibility missing or withdrawn | End with `permission`. Review on Mac. |
| Secure input, a system question or input timeout | Refuse one input with `{"refused":"secure"}` or `{"refused":"busy"}`. No retry. Keep the viewer open. |
| Inappropriate input, malformed messages or bad acknowledgement | End with `invalid`. No replay. |
| No Hands, capture or encoder failure, no record | End with `unavailable`. No automatic restart. |
| Stop, three local Escapes in 1.5 seconds, background or disconnection | End with `stopped`. Clear the picture. |
| No phone for 60 seconds, including stalled delivery | End with `away`. |
| One hour | End with `hour`. Ask before a fresh start. |
| Helper crash | Close the private pipe. Record `interrupted` at recovery if the last entry is an open start. |

Send `{end:reason}` when possible. Close and release input on every exit. Append `at,device,mode,event` (start or end) and end `reason` in a private, locked `screen.jsonl` beside the database. A failed start entry prevents capture. Never store pictures, typed text or proof.

Plan for macOS asking again each month on the Mac for Screen Recording. Apple restricts [persistent capture](https://developer.apple.com/documentation/bundleresources/entitlements/com.apple.developer.persistent-content-capture) to approved VNC apps. Assume no entitlement and rely on current permission and [stream status](https://developer.apple.com/documentation/screencapturekit/scframestatus), never a calendar.
