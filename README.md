# Hypergravity

Local-first agentic coding and chat platform for any local model running on your Mac via LM Studio, controlled natively from your iPhone over local Wi-Fi or privately from anywhere with Tailscale.

## Highlights
- **Any local LM Studio model on demand:** Browse every model on your Mac (MLX and GGUF), view live Mac unified memory and swap headroom, pick context length (`8K` to `128K`), and stream live load progress from your iPhone.
- **Antigravity-style mid-turn steering:** The composer stays active while the model is thinking or running tools. Queue follow-up instructions cleanly or tap **Steer Now** to interrupt and redirect mid-turn.
- **Live plans, focus, and interactive questions:** Models can publish collapsible step checklists (`update_plan`), live status updates (`update_focus`), and tappable multiple-choice cards (`ask_user`).
- **4 execution modes:** `Ask` (read-only), `Plan` (read-only + step checklist), `Agent` (auto-read, iPhone Approve/Reject with full diff and command previews), and `Auto` (explicitly confirmed autonomous mode inside the selected folder).
- **Hardened security & macOS sandboxing:** Verified `server_id` pairing before sending Bearer credentials, header-only WebSocket auth, Keychain token storage, strict workspace path and preimage checks, subtree-scoped Git diffs, and macOS `sandbox-exec` + sanitized environment + process-group cleanup for shell commands.

## 1. Start the Mac Daemon
```bash
cd /Users/alex/Developer/hypergravity
./start-hypergravity.sh
```
This starts LM Studio if needed, syncs the Python environment, prints a scannable pairing QR code (with your LAN URL, Tailscale URL if active, and verified `server_id`), and listens on port `8765`. Pass `--print-token` if you need to display the Bearer token manually.

## 2. Install the Native iOS App on Your iPhone
1. Open `ios/Hypergravity.xcodeproj` in Xcode:
   ```bash
   open /Users/alex/Developer/hypergravity/ios/Hypergravity.xcodeproj
   ```
2. Select the **Hypergravity** target, open **Signing & Capabilities**, and choose your Apple Development Team.
3. Select your iPhone and press **Run** (`Cmd+R`).
4. Tap **Scan Mac QR Code** (or scan the terminal QR code with the iOS Camera app to open `hypergravity://pair?...`).

## 3. Access From Anywhere With Tailscale
1. Install Tailscale on your Mac and iPhone and sign into the same account.
2. Restart `./start-hypergravity.sh`. Hypergravity detects your Mac's `100.x.y.z` Tailscale IP automatically and includes both LAN and Tailscale routes in the QR code.
3. Re-scan the QR code in Hypergravity. The app verifies your Mac's `server_id` and automatically fails over between LAN at home and Tailscale away from home.

## The Mac App
The Mac app is a window on the same sessions as the phone. It has the helper and Python inside, so the Mac needs only LM Studio.

It starts the helper, starts it again when it stops, and ends it when you quit. If a helper already runs, for example from `./start-hypergravity.sh`, the app uses that one and leaves it running. It reads the same settings in `~/.hypergravity`, so paired phones keep working.

The phone reaches the Mac only while the app is open. Two switches keep it that way, on the welcome and in the settings: **Open when the Mac starts** opens it after every login, and **Stay in the menu bar** keeps it working after its window is closed. Only Quit ends it.

Build it with `uv` and `xcodegen`. The script downloads nothing: Python 3.13 has to be installed by `uv`, and the packages have to be in its cache.
```bash
uv python install 3.13
(cd server && uv sync --python 3.13)
./mac/make-app.sh
```
The app is then at `mac/build/Hypergravity.app`. It is signed for this Mac only. For other Macs set `SIGN_ID` to a Developer ID and have Apple notarize the result.

App tests, without a window:
```bash
cd mac
xcodegen generate
xcodebuild test -project Hypergravity.xcodeproj -scheme HypergravityTests -destination 'platform=macOS'
```

## Testing & Development
- **Backend test suite:**
  ```bash
  cd /Users/alex/Developer/hypergravity/server
  uv run pytest -v
  ```
- **Regenerate Xcode project after editing `ios/project.yml`:**
  ```bash
  cd /Users/alex/Developer/hypergravity/ios
  xcodegen generate
  ```
- **Architecture & review docs:** See [ARCHITECTURE.md](ARCHITECTURE.md) and [docs/reviews/2026-12-24-hypergravity-review.md](docs/reviews/2026-12-24-hypergravity-review.md).
