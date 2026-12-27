# Step 8 contract: speaking, listening, and all decisions in a minute

Belongs to [the design notes](../contracts.md) (Step 8, idea 12 in section 4), the feature list, [notifications.md](notifications.md), [list.md](list.md), [workers.md](workers.md), [limits.md](limits.md), and [voice.md](../voice.md). Short plan name: `a8`. Owns the single decision queue (`GET /api/decisions`, `DecisionQueue`) used by `g7`, `g8`, and `r7`.

## 1. What it is for

This part lets a person talk into Hypergravity, hear answers and summaries without code or paths, clear waiting decisions across all projects in about a minute, and keep asking short questions on an iPhone with no Mac in reach. Audio for dictation never leaves the device, and anything with something at stake requires full review on Mac or Face ID on iPhone before it runs. Nothing is sent, approved, copied to the Mac, or deleted without the person.

What a person can do here that they cannot do today:
- Hold to speak or tap to start and stop dictation inside `MessageBox` (both `ConversationView` and `StartView`) and `Composer` (both `ChatScreen` and `NewSessionScreen`), with project files, functions, and branches turned into a dictionary so “use effect in checkout” becomes `` `useEffect` in `Checkout.tsx` ``, filler words removed without altering meaning, and text always left in the box before sending.
- Switch the same microphone control deliberately to **Record audio** to attach an audio clip for a model that accepts audio, or tap **Read aloud** to hear the last answer, a plain-word change summary (`ChangesPage` / `ChangesScreen`), or the morning report (`MacView` / `MacScreen`, once `g7` provides it).
- Step through every `Needs you` session across all projects in one **Decisions** queue using buttons, keyboard, or voice (“Yes”, “No, use the old name”, “Later”), plus headphone playback and skip controls, with honest deferral whenever an approval is at stake, requires reading a full diff, or asks for a secret.
- Start conversations on an iPhone without a computer using Apple’s model on the iPhone (for titles and short questions) or a direct HTTPS address with its key in the iPhone Keychain, then copy those conversations to the Mac later with no duplicates and safe delete handling.

## 2. What one sees

Look stays unchanged: `HG.background` near-black, `Newsreader` (`.brand`) only for `Hypergravity`, `HG.accent` only for the one filled button per screen, thin `Rule()` separators instead of boxes or cards, no decorative icons, no badges, and no emoji.

### Mac (1,100 pt window: `Sidebar` 270 pt + `DecisionsView` 830 pt, plus `MessageBox` mic)

```text
+----------------------------+-----------------------------------------------------------------------------+
| Hypergravity           (+) | Decisions                          3 decisions, about a minute        Close |
|                            | --------------------------------------------------------------------------- |
| (O) This Mac               | 1 of 3                                                                      |
|     Qwen3 14B              | harbor-api, Rate limits                                         Needs you   |
|     11.4 of 36 GB free     | Waiting to run `pytest -q`                                                  |
|                            |                                                                             |
| Needs you                  | Proof                                                                       |
| * 3 decisions, about 1 min | `pytest -q` (can only write inside this folder and build caches)            |
| * Rate limits              |                                                                             |
|   Waiting to run pytest    | [ Allow ]   Deny   Always here   Later   Put aside                          |
| * Checkout form            |                                                                             |
|   Needs full review        | Read aloud    Voice answer    Open session                                  |
| * Date parser              | --------------------------------------------------------------------------- |
|   2 of 34 checks failed    | Up next                                                                     |
|                            | Checkout form           At stake, open to review before allowing            |
| Ready                      | Date parser             2 of 34 checks failed                               |
| o Billing cleanup          |                                                                             |
|   34 checks passed         | Keys: 1-3 choose, Y allow, N deny, L later, S put aside, V voice, R read    |
|                            |                                                                             |
| Done                       | --------------------------------------------------------------------------- |
| v Retry backoff            | In ConversationView and StartView MessageBox footer:                        |
|   All 55 lines in main     | Agent v   Codex v   harbor-api v        Read aloud   Mic   [ Send ]         |
| Search      Phone paired   | (Listening: "Listening, project dictionary active", Stop)                   |
+----------------------------+-----------------------------------------------------------------------------+
```

### iPhone (393 pt wide: `DecisionsScreen`, `ComposerBar` dictation, and iPhone-only chat)

```text
DecisionsScreen (393 pt)                     ChatScreen / PhoneLocalChatScreen (393 pt)
+-------------------------------------+      +-------------------------------------+
| < Decisions                  1 of 3 |      | < On this iPhone        Copy to Mac |
| 3 decisions, about a minute         |      | Apple’s model, short questions only |
| ----------------------------------- |      | ----------------------------------- |
| harbor-api, Rate limits             |      | Short questions and titles stay on  |
| Waiting to run `pytest -q`          |      | this iPhone. Not suited for code    |
|                                     |      | edits, large files, or current news.|
| Proof                               |      |                                     |
| `pytest -q`                         |      | You                                 |
| Writes inside this folder only.     |      | Summarize these 3 error lines...    |
|                                     |      |                                     |
| [              Allow              ] |      | Apple’s model          Read aloud   |
| Deny    Always here                 |      | The timeout occurs before retry...  |
| Later   Put aside   Open session    |      |                                     |
| ----------------------------------- |      | ----------------------------------- |
| Read aloud   Voice answer           |      | Dictation: `useEffect` in           |
| Next: Checkout form (needs review)  |      | `Checkout.tsx`       Undo cleanup   |
|                                     |      | +---------------------------------+ |
| Headphones: Play reads, Next skips. |      | | What should be done?      [Mic] | |
+-------------------------------------+      | | Apple’s model v      [ Send ]   | |
                                             +-------------------------------------+
```

### Parts from top to bottom

| Surface and part | Shows | Source (route and field) | `shared/Design` / existing view |
| --- | --- | --- | --- |
| `Sidebar` / `HomeScreen` queue row | Quiet summary row at top of `Needs you` when >= 2 waiting (`3 decisions, about 1 min`) | `GET /api/decisions` (`count`, `estimated_seconds`) or `SessionGroups.waiting` | `MacRowText` / `RowText`, `StatusMark`, `Rule` |
| `DecisionsView` / `DecisionsScreen` head | Title, count and time estimate, index (`1 of 3`), `Close` / back | `GET /api/decisions` `count`, `estimated_seconds`, `items[]` | `TopBar` / `ScreenHead`, `TypeStyle.macBar` / `.bar`, `Rule` |
| Active decision block | Project, session title, `work.line`, `Proof` (verbatim safe command, `checks.first_failure`, clash excerpt, or `images[]` when `v6` adds them) | `items[].project`, `title`, `line`, `proof`, `options`, `allow_custom`, `can_decide`, `must_read_reason` | `SectionLabel`, `WorkLine`, `Text.marked`, `TypeStyle.monoSmall`, `Rule` |
| Decision actions | One filled button (`Allow` for safe sandboxed commands only, `Review` for `at_stake`, `Fix checks`, `Use Codex`, or first option), up to 2 outlined/quiet choices, `Later`, `Put aside`, `Open session` | `items[].actions[]` via `POST /api/sessions/{id}/do`, `POST /api/questions/{id}`, or `PATCH /api/sessions/{id}` (`later`) | `MacPillStyle` / `PillButtonStyle`, `ButtonPair`, `MacQuietStyle` / `QuietButtonStyle` |
| Voice and read controls | `Read aloud` / `Stop reading`, `Voice answer` / `Listening`, and irreversible read-back line | Local `SpeechOutput`, `SpeechInput`, `VoiceDecisionParser` | `MacQuietStyle` / `QuietButtonStyle`, `StatusMark` |
| `MessageBox` / `ComposerBar` mic control | Hold-or-tap mic (`Dictate` vs `Record audio`), inline listening status, `Undo cleanup`, clip pill; disabled note on imported `"phone"` sessions | `GET /api/sessions/{id}/dictionary` or `GET /api/projects/dictionary?path=`, local `SpeechInput` / `AudioRecorder` | `MacQuietStyle` / `QuietButtonStyle`, `StatusMark`, `Rule` |
| Answer, change, and morning report `Read aloud` | Quiet `Read aloud` on last answer (`ConversationView`/`ChatScreen`), `Read summary` on `ChangesPage`/`ChangesScreen`, and morning report button on `MacView`/`MacScreen` (only when `g7` report exists) | Local `SpeechScript` + `SpeechOutput` | `MacQuietStyle` / `QuietButtonStyle` |
| `PairScreen` / `OfflineHome` entry | Quiet `Talk on this iPhone` link keeping `Scan pairing code` or `Try again` filled | Local `PhoneLocalStore` availability | `QuietButtonStyle`, `Rule` |
| `PhoneLocalChatScreen` | Backend picker (`Apple’s model` or keyed HTTPS address), honest limit note, transcript, dictation mic, `Copy to Mac` banner | Local `PhoneLocalStore`, `AppleModelRunner`, `PhoneEndpointClient`, `POST /api/sessions/import-phone` | `ScreenHead`, `RowText`, `ChoiceRow`, `Rule`, `PillButtonStyle` |
| `ConnectionScreen` / `PhoneEndpointsScreen` | Keyed HTTPS addresses (name, protocol, host, model, `Key saved`), daily local usage count, auto-copy switch (default off) | Local `PhoneEndpointKeychain` (`ThisDeviceOnly`), `PhoneLocalStore` | `LinkRowLabel`, `SwitchStyle`, `RowText`, `Rule` |

## 3. Every state

| State | What is shown | Button |
| --- | --- | --- |
| Nothing there yet | Decisions shows `Nothing waiting for you.`; mic idle; iPhone standalone shows `No conversations on this iPhone yet.` | `Close` / `Done`, `Start` |
| Still looking | Decisions shows `Checking waiting decisions` with `OrbitRing`; mic shows `Preparing speech recognition` while loading OS 26 pack; `Read aloud` shows `Preparing voice` | `Cancel` |
| Helper not reachable | Mac shows `HelperNotice`; iPhone `OfflineHome` offers standalone chat without waiting for Mac; cached decisions read-only | `Try again` (filled), `Talk on this iPhone` (outlined) |
| One | 1 decision skips `Up next` and hides `1 of 1`; 1 phone conversation shows single row | Primary action (`Allow` / `Review` / `Copy to Mac`) |
| Many (200) | `Decisions` caps `Up next` at 8 rows with `and 192 more` in `LazyVStack`; dictionary ranks top 500 terms (100 to `SFSpeechRecognizer`); phone list uses `LazyVStack` | `Put aside`, `Open session` |
| An error | Inline `ProblemLine` / `NoticeLine` in `HG.bad` naming cause, confirming audio/files stayed safe, and next step (mic denied, missing locale pack, 409 stale, audio rejected, endpoint HTTP/Keychain error) | `Open Settings`, `Download language`, `Try again`, or `Dismiss` |
| Very long name | Titles truncate tail at 1 line in `Up next` and wrap to 2 lines on active card; paths truncate middle; full text in `.help` and VoiceOver | Unchanged |
| Large text | `ButtonPair` stacks vertically under `typeSize.isAccessibilitySize`; `Decisions` scrolls vertically with 44 pt minimum iOS targets; dictation status wraps cleanly | Full-width stacked buttons |
| Phone off local network | `Decisions`, dictionary routes, and `POST /api/sessions/import-phone` run over Tailscale or relay; `Apple’s model` and keyed HTTPS endpoints run straight from the iPhone | Same actions |

## 4. What each tap, click, and key does

Nothing starts, removes, approves, merges, or sends without the person. `ApprovalGuard.delay` (600 ms) applies whenever the active Decisions card changes, so stray double-taps cannot approve the next item.

| Control or key | Action | While under way | On failure |
| --- | --- | --- | --- |
| Mic short tap (<= 250 ms) | Toggles hands-free dictation on device (`Dictate` default); stops TTS first if speaking | `Listening`, live draft text, `Stop` | Missing permission shows `Open Settings`; missing locale never uses remote recognition |
| Mic press and hold (> 250 ms) | Records while held, runs `DictationCleaner` on release; places text in box without sending | `Listening`, release hint | Leaves prior draft intact |
| Mic mode: `Record audio` | Records AAC `.m4a` (16 kHz mono, 4 MB raw / 5 min cap); disabled unless active `ModelInfo.accepts_audio` or `AgentInfo.Model.acceptsAudio` is true | `Recording audio` + clock + `Stop` | Deletes partial file; total JSON frame (images + base64 audio) capped at 12 MB |
| `Undo cleanup` | Restores exact raw transcript before filler removal and dictionary replacement | Instant | N/A |
| `Read aloud` / `Read summary` / `⌃⌘L` / `/read` | Runs `SpeechScript` (strips code, diffs, paths) and speaks with the voice from [voices.md](voices.md), or else via `AVSpeechSynthesizer`; never opens mic unless the user explicitly tapped `Dictate` or `Voice answer` (barge-in stops TTS immediately only while user-initiated listening is active) | `Reading aloud`, `Stop reading` | Silent notice if no system voice available |
| `Decisions` (`⌥⌘J` Mac, queue row, `hypergravity://decisions` via `g8-1b`'s `DeepLink.parse`) | Opens sequential queue across all projects (`work.order` ascending), or filtered to `g7` morning-report waiting IDs | Loads `GET /api/decisions` (404 falls back to `GET /api/sessions` + `/api/pending`) | Shows `ProblemLine` + `Try again` |
| Safe approval button / `Y` / `N` | Only when `can_decide == true` (`at_stake == false`, `fits_banner == true`, `sandboxed == true`). Sends `POST /api/sessions/{id}/do` with `do`, `why`, `asks`, or `POST /api/rules/{rule_id}/steps/{step_run_id}/decide` with `{decision, payload_sha256}` for held rule steps | Disables card controls until reply | 409 refreshes card in place with `Copy.Row.changedMeanwhile` |
| `Review` / `Open session` (forced when `at_stake == true`, `fits_banner == false`, diff, `secret`, `lost`, or rule `external_once`/`change_rule`/`uncertain`) | For held rule steps: opens `WindowModel.Place.rules` (`RulesView` detail for `rule_id`) on Mac or `Route.ruleDetail(rule_id)` on iPhone (fresh non-cached `FaceCheck` before `external_once` allow). For sessions on iPhone: opens `Route.approval` (or `Route.approvalByID` per `n2-7`) with full command/diff, `ApprovalGuard.delay`, and fresh non-cached `FaceCheck(cachesResult: false)` before `allow`. On Mac: opens approval in `MainWindow` side panel before allowing. `Deny`, `Later`, and `Put aside` remain direct | Opens full view | Cancelled Face ID sends nothing; view stays open |
| Question option / `1` `2` `3` / voice answer | Renders `options` from `GET /api/decisions`. Every pick and custom answer (`allow_custom == true`) calls `POST /api/questions/{question_id}` with `{"answer": "..."}`, never `/do` | Disables options until reply | 409 refreshes card; custom text rejected if `allow_custom == false` |
| `Later` / `L` | Sends `PATCH /api/sessions/{id}` with a concrete future ISO-8601 UTC timestamp (`+1 hour` default, or `l2` preset picker: `Later today, 6:00 PM`, `Tomorrow, 9:00 AM`, `Next Monday, 9:00 AM`). Never sends `"needs_you"` | Moves item out immediately | Reverts with error |
| `Put aside` / `S` | Pass-level deferral to end of queue without altering helper state | Instant | N/A |
| `Voice answer` / `V` | Stops TTS, listens on device (`Listening` indicator active), parses via `VoiceDecisionParser`. Ambiguous speech never approves. For `at_stake == true`, refuses approval and prompts `Review`. For irreversible non-approval actions (`land`, `always_allow`, `clean_up`, `go_back`, `push`), reads back the effect, stops TTS, and waits for a second spoken “Yes” (plus fresh `FaceCheck(cachesResult: false)` on iPhone) | `Listening for answer` / `Confirming` | Timeout (8 s) or “No” cancels; nothing sent |
| Headphones (`MPRemoteCommandCenter`) | Play/Pause toggles `Read aloud`; Next puts aside; Previous goes back. Never approves any decision | Instant | Ignored if queue closed |
| `Talk on this iPhone` / `Send` | Runs `AppleModelRunner` or `PhoneEndpointClient` (HTTPS + Keychain key); appends message flipping `sync_state` from `synced` back to `pending_sync` | `Thinking`, `Stop` cancels | Plain error (eligibility, download, HTTP, Keychain); key never echoed |
| `Copy to Mac` (reconnect banner) | Sends unsynced messages to `POST /api/sessions/import-phone`; auto-copy switch defaults **off** | `Copying 2 conversations` | Keeps `pending_sync`; `"deleted"` tombstones stay deleted; 404 says update Mac |
| Mac keys (`AppCommand.swift`, `MainMenu.swift`) | `⌥⌘J` Decisions, `⌥⌘M` Dictation, `⌃⌘L` Read aloud (from the `terminal.md` section 4 key table; all listed once in `AppCommand.Group.commands`; avoids macOS `⌥⌘D` Dock shortcut). Inside Decisions (no text focus): `1`/`2`/`3`, `Y` (only safe `can_decide`), `N`, `L`, `S`, `R`/`Space`, `V`, `←`/`→`, `Esc` | Instant | Disabled during 600 ms guard or text focus |

Tap check against `README.md`: see what needs me = 0 taps; know whether it works = 0 taps; say yes or no = 1 tap for safe sandboxed commands (single-alert Lock Screen banners via `n2`; queue stepping stays in-app and is out of `a8`); stop it = 1 tap; clear multiple safe decisions = 1 tap each.

## 5. Data

### Existing routes, modules, and Apple frameworks reused

- `GET /api/sessions`, `GET /api/sessions/{id}`, `GET /api/pending`, `POST /api/sessions/{id}/do` (`why`, `asks`, `message`), `PATCH /api/sessions/{id}` (`later` ISO-8601 UTC timestamp, `l2-1`), `POST /api/questions/{id}`, `POST /api/sessions/{id}/seen`.
- `Work` / `WorkAsks` (`at_stake`, `fits_banner`, `event_id` from `n2-1`/`n2-3`), `is_at_stake`/`fits_banner` (`work_details.py:617-662`), `files_with_keys` (`files/where.py`), `without_secrets` (`files/hiding.py`), `ApprovalRequest`, `UserQuestion`, `SessionGroups` (`l2-2`).
- Apple frameworks:
  - Dictation: `Speech` (`SpeechAnalyzer`, `SpeechTranscriber`, `DictationTranscriber`, `AssetInventory`, `AnalysisContext` on **iOS 26+ / macOS 26+**; fallback `SFSpeechRecognizer` with `requiresOnDeviceRecognition = true`, `SFSpeechAudioBufferRecognitionRequest`, `contextualStrings` on **iOS 17 to 25 / macOS 14 to 25**).
  - Audio and TTS: `AVFAudio` (`AVAudioEngine`, `AVAudioRecorder`, `AVSpeechSynthesizer`, `AVSpeechUtterance`, `AVSpeechSynthesisVoice`; `AVAudioSession` guarded strictly with `#if os(iOS)`), `MediaPlayer` (`MPRemoteCommandCenter` guarded with `#if os(iOS)`).
  - iPhone local model: `FoundationModels` (`SystemLanguageModel.default`, `LanguageModelSession`, `@Generable`) on **iOS 26+ with Apple Intelligence hardware (iPhone 15 Pro or newer)**.
  - Entitlements and `Info.plist`: `NSMicrophoneUsageDescription` and `NSSpeechRecognitionUsageDescription` on Mac and iOS; `com.apple.security.device.audio-input` in `mac/Hypergravity/Hypergravity.entitlements`, passed via `--entitlements` when `mac/make-app.sh` signs `"$NEW"` (both ad-hoc and Developer ID builds).

### What the helper still lacks

1. **`GET /api/sessions/{id}/dictionary`** and **`GET /api/projects/dictionary?path=`** (`allow("look")` via `p8-1`; `/api/projects/dictionary` enforces the `p2` known-project phone guard via `project_of`).
   Builds a ranked list (max 500 terms) of file basenames, folder names, branch names, and identifier tokens (`[A-Za-z_][A-Za-z0-9_]{2,}`) from changed/open files and repo filenames. Calls `await agent.nets.begin(session_id, *folders)` (when a session exists) and loads a project-scoped `Values` cache via `files_with_keys(root)` (covering subdirectories, matching `notifications.md:128` and `list.md:236`). Skips `looks_secret(path)` AND any `EXAMPLE_WORDS` env file (`made_from(path) is not None` or env name containing `example`/`sample`/`template`/`dist`/`defaults`/`schema`). Scrubs `branch`, `files`, and every `term` through project `Values` and `without_secrets`, dropping any term modified by scrubbing.
   ```json
   {"branch": "hyg/checkout-fix", "files": ["Checkout.tsx", "useCart.ts"], "terms": ["useEffect", "Checkout", "applyDiscount"], "updated_at": "2026-12-26T09:10:00Z"}
   ```
   Older helper (`404`): apps build a smaller dictionary from `work.changes` / `GET /api/sessions/{id}/changes` and `session.workspaceName`.

2. **`GET /api/decisions`** (`allow("look")` via `p8-1`; the one decision queue across all plans, used by `g7` morning report, `g8` widgets/Shortcuts, and `r7` held rule steps).
   Returns all `needs_you` sessions ordered by `work.order`, plus held rule steps plugged in by `r7-5` (carrying optional `rule_id`, `step_run_id`, `payload_sha256`, `effect`, `is_uncertain`). Calls `await agent.nets.begin(session_id, *folders)` and scrubs every `line`, `proof.text`, `proof.note`, and `must_read_reason` through project `Values` (from `files_with_keys`, catching bare short `.env` values like `winter2026` even after restart or in subdirectories) plus `without_secrets`. Sets `can_decide: false` whenever `why == "approval"` and (`asks.at_stake == true` or `asks.fits_banner == false` or `tool_name != "run_command"` or `sandboxed is not True` or `diff_preview` non-empty), or when `why` is `"secret"` or `"lost"`, or for multi-hunk/binary clashes, or for `r7` `external_once`, `change_rule`, or `uncertain` steps. Question items include `question_id`, `options`, and `allow_custom` so all answers post to `POST /api/questions/{question_id}`. Optional `images` carries `v6` before/after preview URLs.
   ```json
   {
     "count": 3, "estimated_seconds": 55,
     "items": [
       {"session_id": "s-rate", "title": "Rate limits", "project": "harbor-api", "why": "approval",
        "line": "Waiting to run `pytest -q`",
        "asks": {"kind": "approval", "id": "a-12", "at_stake": false, "fits_banner": true},
        "can_decide": true, "must_read_reason": null,
        "proof": {"kind": "command", "text": "pytest -q", "note": "Can only write inside this folder and build caches.", "images": []},
        "actions": [{"do": "allow", "title": "Allow", "irreversible": false, "quiet": false},
                    {"do": "refuse", "title": "Deny", "irreversible": false, "quiet": true},
                    {"do": "always_allow", "title": "Always here", "irreversible": true, "quiet": true}]},
       {"session_id": "s-checkout", "title": "Checkout form", "project": "web-app", "why": "approval",
        "line": "Deletes 14 files in dist",
        "asks": {"kind": "approval", "id": "a-19", "at_stake": true, "fits_banner": true},
        "can_decide": false, "must_read_reason": "At stake. Open to review before allowing.",
        "proof": {"kind": "command", "text": "rm -rf dist", "note": "Can write anywhere on your Mac.", "images": []},
        "actions": [{"do": "review", "title": "Review", "irreversible": true, "quiet": false},
                    {"do": "refuse", "title": "Deny", "irreversible": false, "quiet": true}]},
       {"session_id": "s-date", "title": "Date format", "project": "harbor-api", "why": "question",
        "line": "Which date format should it use?", "question_id": "q-7",
        "options": ["ISO 8601", "Day first"], "allow_custom": true,
        "can_decide": true, "must_read_reason": null,
        "proof": {"kind": "question", "text": "Which date format should it use?", "note": null, "images": []},
        "actions": []}
     ]
   }
   ```
   Older helper (`404`): apps build the queue from `GET /api/sessions` + `GET /api/pending`, marking `atStake == true`, `fitsBanner == false`, file changes, secrets, and `lost` as `can_decide = false`.

3. **`POST /api/sessions/import-phone`** (`allow("all")` via `p8-1`, paired phone only; `403` on Mac loopback).
   Request models set `model_config = ConfigDict(extra="forbid")` so unexpected fields like `api_key` return `422`. Scrubs `title`, `model_label`, and ALL `user` and `assistant` message `content` via `without_secrets`. Populates required `NOT NULL` columns: `workspace_path` = dedicated empty dir `<config_dir>/phone-sessions` (created once, zero Git files), `model_id` = client-supplied non-empty ID (e.g. `"apple-foundation"`, max 128 chars), and `agent_id = "phone"`. Stores `model_label` on `imported_phone_sessions` (exposed as optional `origin_label` on `SessionSummary`). `imported_phone_sessions(phone_id, client_session_id, session_id, model_label, deleted_at, PRIMARY KEY (phone_id, client_session_id))` has NO `ON DELETE CASCADE`; deleting an imported session sets `deleted_at = utc_now()` and `session_id = NULL` so re-sending returns `"status": "deleted"` instead of resurrecting it. `imported_phone_messages(phone_id, client_message_id, message_id, PRIMARY KEY (phone_id, client_message_id))` deduplicates appended follow-ups. `"phone"` is NOT added to `ADAPTERS`; `AGENT_NAMES` and `AgentInfo.name(of:in:)` map `"phone"` to `"iPhone"`, `SessionSummary.workspaceName` returns `"iPhone"` for `agent_id == "phone"`, and both the apps and `agent.py:handle_user_message` block sending to `"phone"` until the user chooses another agent.
   ```json
   // Request
   {"sessions": [{"client_session_id": "7f3c8e12-...", "title": "Retry timeout summary",
     "model_id": "apple-foundation", "model_label": "Apple’s model on iPhone",
     "created_at": "2026-12-26T08:02:11Z", "updated_at": "2026-12-26T08:04:00Z",
     "messages": [{"client_message_id": "m-1", "role": "user", "content": "Summarize...", "created_at": "2026-12-26T08:02:11Z"}]}]}
   // Response (200)
   {"imported": [{"client_session_id": "7f3c8e12-...", "session_id": "s-phone-91a2", "status": "created", "messages_added": 1}]}
   ```
   Re-sending returns `"status": "existing"`, `"deleted"`, or `"updated"` (`messages_added: n`). Older helper (`404`): iPhone keeps conversations locally marked `Waiting for updated Mac`.

4. **Recorded audio attachments (additive on existing session socket)**:
   - `models.py`: `AudioClip(id, mime, duration_seconds, size_bytes)`, `ChatMessage.audio_clips: list[AudioClip] = []`, `ModelInfo.accepts_audio: bool = False`. `agents/checks.py` `AgentModel` and `shared/Models/Agents.swift` `AgentInfo.Model` also add `accepts_audio: bool = False` (`acceptsAudio: Bool = false`).
   - `db.py`: add `("audio_clips_json", "TEXT NOT NULL DEFAULT '[]'")` to `_MESSAGE_MIGRATIONS` and `messages` schema (metadata only; raw audio bytes are never logged or committed).
   - `main.py` (`dispatch_ws_client_event`), `agent.py` (`handle_user_message`, `handle_steer`), `ProtocolModels.swift` (`ClientEvent.sendMessage`/`.steer`, `ChatMessage`), and `SessionSocket.swift`: carry optional `audio` clip (`mime: "audio/mp4"`, max **4 MB raw / ~5.33 MB base64 / 5 min**). Enforce a **12 MB total serialized JSON frame cap** across `content` + `images` + `audio` + `pins` + `attachments` (4 MB headroom below `channel.py:30` `MAX_TEXT` and `SessionSocket.swift:27` `maxWebSocketMessageBytes` 16 MB so `_part` never drops the phone connection). If the chosen model/agent has `accepts_audio == false` or its driver lacks audio input, reject via WebSocket `{"type": "error", "message": ...}` (never HTTP `400`). Older helpers omit `accepts_audio`, so apps keep `Record audio` disabled.

5. **Local iPhone storage (no helper route)**:
   - `Application Support/PhoneLocal/sessions.json` (`#if os(iOS)` `completeUntilFirstUserAuthentication`): `client_session_id`, `title`, `backend_id`, `model_id`, `messages[]` (`client_message_id`, `role`, `content`, `created_at`, `synced: bool`), `sync_state` (`local_only | pending_sync | synced`). Appending any new message flips `synced` back to `pending_sync`.
   - `PhoneEndpointKeychain`: service `net.oovra.hypergravity.phone-endpoints`, `kSecAttrAccessibleWhenUnlockedThisDeviceOnly` (never synced to iCloud, Mac, or relay). HTTPS only, no credentials/query/fragment, OpenAI or Anthropic `/v1` prefix.

## 6. Words (drafts)

Follows [voice.md](../voice.md): US English, sentence case, curly apostrophes and quotes, no periods on headings, status lines, facts, or buttons, periods on notes and errors, no em dashes, no exclamation marks, no banned terms (`on-device`, `worker`, `chat`, `thread`, `job`, `LLM`, `context`, `token`, `quota`, `conflict`, `worktree`, `helper`, `server`, `syncing`, `land`, `rebase`, `diff`, `repo`, `workspace`, `picture`).

| Place (`Copy.Speaking`, `Copy.Decisions`, `Copy.PhoneLocal`, `words.py`) | Draft text | Max |
| --- | --- | --- |
| Mic button label / hold hint | `Dictate` / `Hold to speak, or tap to start and stop` | 48 |
| Mic mode switch | `Dictate on this device` / `Record audio` | 26 |
| Listening / preparing | `Listening` / `Preparing speech recognition` | 32 |
| Audio clip note / too large | `Audio clip, leaves this device when sent` / `This message exceeds the 12 MB limit. Remove an image or shorten the clip.` | 80 |
| Audio unsupported error | `This model can’t listen to audio. Choose another model or dictate instead.` | 80 |
| Missing dictation language | `Speech recognition isn’t installed for English (UK) on this device.` | 80 |
| Download language / settings buttons | `Download language` / `Open Settings` | 20 |
| Dictation cleanup undo | `Undo cleanup` | 16 |
| Mic permission pre-prompt | `Microphone access stays on this device unless you record an audio clip to send.` | 90 |
| Speech permission denied | `Speech recognition is off in Settings. Turn it on to dictate.` | 70 |
| Read aloud / summary / stop | `Read aloud` / `Read summary` / `Stop reading` / `Reading aloud` | 16 |
| Change summary spoken sample | `Three files changed, the biggest is Checkout.` | 60 |
| Decisions heading / empty | `Decisions` / `Nothing waiting for you.` | 30 |
| Decisions summary line | `3 decisions, about a minute` / `1 decision, under a minute` | 40 |
| Decisions index / up next | `1 of 3` / `Up next` | 12 |
| Decisions buttons | `Review`, `Later`, `Put aside`, `Open session`, `Voice answer` | 16 |
| Decisions must-read (at stake) | `At stake. Open to review before allowing.` | 60 |
| Decisions must-read (diff / secret / lost) | `Open the full changes before allowing.` / `Enter hidden values in the private .env prompt.` / `Inspect the missing lines in main before deciding.` | 60 |
| Decisions voice fallback / at stake | `Didn’t catch that. Say yes, no, later, or tap.` / `Open this item to review before allowing.` | 60 |
| Decisions irreversible read-back | `Merge Rate limits into main. Say yes again to merge, or no to cancel.` | 80 |
| Decisions stale error | `Session state changed, so nothing was done. Review the updated state.` | 80 |
| Headphones hint (iPhone) | `Headphones: Play reads, Next puts aside, Previous goes back.` | 70 |
| Imported phone session note | `Copied from your iPhone. Choose an agent to continue here.` | 70 |
| Standalone iPhone entry | `Talk on this iPhone` | 24 |
| Apple model name / limit note | `Apple’s model on this iPhone` / `Best for short questions and titles. Not suited for code edits, large files, or current news.` | 96 |
| Apple model unavailable | `Apple’s model isn’t available on this iPhone. Add an address with your own key instead.` | 96 |
| Keyed address form note | `API keys stay in this iPhone’s Keychain and are never sent to your Mac or the relay.` | 96 |
| Address URL error | `Enter an https address without a key or query in the URL.` | 70 |
| Copy to Mac banner / button | `2 iPhone conversations ready to copy to your Mac.` / `Copy to Mac` | 60 |
| Auto-copy switch | `Copy automatically when Mac connects` | 40 |
| Older Mac copy error | `Update Hypergravity on your Mac to copy iPhone conversations there.` | 80 |
| `hyg decisions` help line | `hyg decisions        review waiting decisions, --json for scripts` | 72 |

## 7. Pieces to build

Short plan name: `a8`. Each piece stays at or under 600 lines with tests.

| # | Title | After | Files | Done when | Tests |
| --- | --- | --- | --- | --- | --- |
| 1a | Helper dictionary and decisions routes | p8-1, n2-3, l2-1 | `server/hypergravity_server/speaking_api.py` (new), `server/hypergravity_server/work_details.py`, `server/hypergravity_server/main.py`, `server/tests/test_speaking_api.py` (new) | Declares `allow("look")` on `GET /api/sessions/{id}/dictionary`, `GET /api/projects/dictionary` (with `p2` phone guard), and `GET /api/decisions` (single decision queue, supporting optional `r7-5` held rule steps); skips `looks_secret` and `EXAMPLE_WORDS` env files, loads project `Values` via `files_with_keys`, scrubs `branch`/`files`/`terms` and bare `.env` values after restart and in subdirectories, marks `at_stake`/`fits_banner == false`/diffs/secrets/`lost` as `can_decide: false`, and returns `options`/`allow_custom` for questions | `server/tests/test_speaking_api.py` |
| 1b | Helper recorded audio plumbing and frame cap | a8-1a | `server/hypergravity_server/models.py`, `server/hypergravity_server/db.py`, `server/hypergravity_server/agent.py`, `server/hypergravity_server/agents/checks.py`, `server/hypergravity_server/main.py`, `server/tests/test_audio_messages.py` (new) | Adds `AudioClip`, `ModelInfo.accepts_audio`, `AgentModel.accepts_audio`, `messages.audio_clips_json`; `dispatch_ws_client_event`, `handle_user_message`, and `handle_steer` enforce 4 MB clip and 12 MB frame caps (across `content`, `images`, `audio`, `pins`, `attachments`), reject unsupported audio or drivers without audio input via WebSocket `{"type": "error"}`, store metadata, and pass bytes to supporting drivers | `server/tests/test_audio_messages.py` |
| 2 | Helper idempotent phone session import | p8-1, a8-1b, w5-1 | `server/hypergravity_server/phone_import.py` (new), `server/hypergravity_server/db.py`, `server/hypergravity_server/models.py`, `server/hypergravity_server/agent.py`, `server/hypergravity_server/agents/checks.py`, `server/hypergravity_server/main.py`, `server/tests/test_phone_import.py` (new) | Declares `allow("all")` (phone-only) on `POST /api/sessions/import-phone`; `extra="forbid"` rejects `api_key` (`422`); scrubs `title`, `model_label`, `user`, `assistant`; populates `<config_dir>/phone-sessions`, `model_id`, `origin_label`; tombstone prevents resurrecting deleted imports; `AGENT_NAMES` maps `"phone"` to `"iPhone"` (not in `ADAPTERS`); `handle_user_message` refuses sending to `"phone"` | `server/tests/test_phone_import.py` |
| 3 | Shared dictation cleaner and speech script | none | `shared/Speaking/DictationCleaner.swift` (new), `shared/Speaking/SpeechScript.swift` (new), `tests/Tests/SharedTests/SpeakingTextTests.swift` (new) | `DictationCleaner` strips fillers (`um`, `uh`, stutters), keeps `like`, maps “use effect in checkout” to `` `useEffect` in `Checkout.tsx` ``, keeps raw text for undo; `SpeechScript` turns answers, diffs, and `g7` morning reports into plain speech without code, paths, or hashes | `tests/Tests/SharedTests/SpeakingTextTests.swift` |
| 4 | Shared decision queue, voice parser, headphones | n2-1, l2-2 | `shared/Speaking/DecisionQueue.swift` (new), `shared/Speaking/VoiceDecisionParser.swift` (new), `shared/Speaking/HeadphoneAction.swift` (new), `tests/Tests/SharedTests/DecisionQueueTests.swift` (new) | Owns the single `DecisionQueue` (accepting optional session ID filter for `g7` and held rule steps from `r7` with `rule_id`, `step_run_id`, `payload_sha256`), returns explicit dispatch targets (`.sessionDo`, `.question`, or `.ruleStepDecide` calling `POST /api/rules/{rule_id}/steps/{step_run_id}/decide`, tested so rule holds never hit `/api/sessions/{id}/do`), forces `can_decide = false` for `at_stake`/`fits_banner == false`/`external_once`/`change_rule`/`uncertain`, uses ISO-8601 UTC `later`, handles `putAside` and 200 items; `VoiceDecisionParser` blocks `at_stake` voice approval and requires read-back for irreversible non-approval actions; `HeadphoneAction` never approves | `tests/Tests/SharedTests/DecisionQueueTests.swift` |
| 5 | Shared speech I/O, protocol, calls, copy | a8-3, w5-3 | `shared/Speaking/SpeechInput.swift` (new), `shared/Speaking/AudioRecorder.swift` (new), `shared/Speaking/SpeechOutput.swift` (new), `shared/Speaking/VoiceControlState.swift` (new), `shared/Speaking/SpeakingCalls.swift` (new), `shared/Models/Agents.swift`, `shared/Models/ProtocolModels.swift`, `shared/Networking/SessionSocket.swift`, `shared/Design/Copy.swift`, `tests/Tests/SharedTests/SpeechControlTests.swift` (new) | `#if os(iOS)` wraps `AVAudioSession`/`MPRemoteCommandCenter`; `SpeechAnalyzer` (OS 26+) / `SFSpeechRecognizer` (`requiresOnDeviceRecognition = true`); barge-in gated on explicit user-initiated listening; `ProtocolModels`/`SessionSocket` carry `audio`, `audioClips`, `acceptsAudio`, `originLabel`, 12 MB frame guard; `"phone"` maps to `"iPhone"` in `AgentInfo.name` and `workspaceName` | `tests/Tests/SharedTests/SpeechControlTests.swift` |
| 6 | Shared iPhone standalone store, Keychain, models | w5-3 | `shared/PhoneLocal/PhoneLocalModels.swift` (new), `shared/PhoneLocal/PhoneLocalStore.swift` (new), `shared/PhoneLocal/PhoneEndpointKeychain.swift` (new), `shared/PhoneLocal/PhoneEndpointClient.swift` (new), `shared/PhoneLocal/AppleModelRunner.swift` (new), `shared/PhoneLocal/PhoneLocalViewState.swift` (new), `tests/Tests/SharedTests/PhoneLocalTests.swift` (new) | `#if os(iOS)` wraps `FileProtectionType`; appending a message flips `sync_state` from `synced` to `pending_sync`; `PhoneEndpointKeychain` uses `ThisDeviceOnly`; `PhoneEndpointClient` enforces HTTPS; `AppleModelRunner` guards `#if canImport(FoundationModels)` and `#available(iOS 26, macOS 26, *)`; `PhoneLocalViewState` covers offline/unpaired/copy-banner logic | `tests/Tests/SharedTests/PhoneLocalTests.swift` |
| 7a | Mac dictation, recording, read aloud, signing | a8-1b, a8-5 | `mac/Hypergravity/Model/VoiceControlsModel.swift` (new), `mac/Hypergravity/Views/VoiceControls.swift` (new), `mac/Hypergravity/Views/MessageBox.swift`, `mac/Hypergravity/Views/ConversationView.swift`, `mac/Hypergravity/Views/StartView.swift`, `mac/Hypergravity/Views/SidePanel.swift`, `mac/Hypergravity/Views/MacView.swift`, `mac/Hypergravity/Info.plist`, `mac/Hypergravity/Hypergravity.entitlements` (new), `mac/project.yml`, `mac/make-app.sh`, `mac/Tests/SpeakingMacTests.swift` (new) | Wires `VoiceControlsModel` into `MessageBox` (`ConversationView` + `StartView`), `Read summary` in `ChangesPage`, reusable morning-report `Read aloud` hook in `MacView`, and `"phone"` send block; owns creating `mac/Hypergravity/Hypergravity.entitlements` (extended by `g8-6`) and passes `--entitlements mac/Hypergravity/Hypergravity.entitlements` in `mac/make-app.sh` when signing `"$NEW"`. By hand: dictate into MessageBox, record audio, and press Read aloud on the Mac. | `mac/Tests/SpeakingMacTests.swift` |
| 7b | Mac Decisions queue, menus, and shortcuts | a8-4, a8-7a, r7-6b | `mac/Hypergravity/Model/DecisionsModel.swift` (new), `mac/Hypergravity/Views/DecisionsView.swift` (new), `mac/Hypergravity/Views/Sidebar.swift`, `mac/Hypergravity/Views/MainWindow.swift`, `mac/Hypergravity/Model/WindowModel.swift`, `mac/Hypergravity/Model/AppCommand.swift`, `mac/Hypergravity/App/Commands.swift`, `mac/Hypergravity/App/MainMenu.swift`, `mac/Tests/DecisionsMacTests.swift` (new), `mac/Tests/ModelTests.swift` | `WindowModel.Place.decisions` added (supporting optional session ID filter for `g7-9`); `MainMenu.swift` installs `⌥⌘J`, `⌥⌘M`, `⌃⌘L` from the `terminal.md` section 4 key table; `AppCommand.Group.commands` lists all three once (`ModelTests` passes); `DecisionsModel` handles 600 ms guard, safe `Y`, `Review` routing for `at_stake` and held rule steps (opening `WindowModel.Place.rules` / `RulesView` detail for `rule_id`), calls `POST /api/rules/{rule_id}/steps/{step_run_id}/decide` with `payload_sha256` for rule holds, question answers via `/questions/{id}`, ISO-8601 `Later`. By hand: step through Decisions with Y, N, V, and R in the Mac window. | `mac/Tests/DecisionsMacTests.swift`, `mac/Tests/ModelTests.swift` |
| 8a | iPhone dictation, recording, and read aloud | a8-1b, a8-5, t5-4b | `ios/Hypergravity/Views/VoiceBar.swift` (new), `ios/Hypergravity/Views/Composer.swift`, `ios/Hypergravity/Views/ChatScreen.swift`, `ios/Hypergravity/Views/ChangesScreens.swift`, `ios/Hypergravity/Views/NewSessionScreens.swift`, `ios/Hypergravity/Views/MacScreen.swift`, `ios/Hypergravity/Info.plist`, `ios/project.yml` | Mic and `Record audio` sit in `Composer` and `NewSessionScreen` (project dictionary route); `/read` and `Read aloud` in `ChatScreen`, `Read summary` in `ChangesScreen`, reusable morning-report `Read aloud` hook in `MacScreen`; `"phone"` send block; missing locale offers download or Settings without remote fallback. By hand: dictate, record audio, and test Read aloud on an iPhone. | `tests/Tests/SharedTests/SpeechControlTests.swift` |
| 8b | iPhone Decisions queue, Face ID, headphones | a8-4, a8-5, r7-6c, n2-7, l2-9 | `ios/Hypergravity/Views/DecisionsScreen.swift` (new), `ios/Hypergravity/App/HeadphoneRemote.swift` (new), `ios/Hypergravity/App/Navigator.swift`, `ios/Hypergravity/Views/HomeScreen.swift` | `Route.decisions` added (supporting optional session ID filter for `g7-10`); `at_stake` session items route to `Route.approval`/`approvalByID` and held rule steps route to `Route.ruleDetail(rule_id)` (with fresh non-cached `FaceCheck(cachesResult: false)` before `allow`/`external_once`); calls `POST /api/rules/{rule_id}/steps/{step_run_id}/decide` with `payload_sha256` for rule holds; irreversible non-approval voice actions require read-back + `FaceCheck`; `MPRemoteCommandCenter` uses `HeadphoneAction`. By hand: test Face ID review and headphone Play and Next buttons on an iPhone. | `tests/Tests/SharedTests/DecisionQueueTests.swift` |
| 9 | iPhone standalone chat, Keychain, Mac copy | a8-2, a8-6, a8-8b | `ios/Hypergravity/Views/PhoneLocalScreens.swift` (new), `ios/Hypergravity/Views/PairScreens.swift`, `ios/Hypergravity/Views/HomeScreen.swift`, `ios/Hypergravity/Views/ConnectionScreen.swift`, `ios/Hypergravity/App/AppState.swift`, `ios/Hypergravity/App/Navigator.swift`, `ios/Hypergravity/App/HypergravityApp.swift` | `Route.phoneLocal` and `Route.phoneEndpoints` added; `PairScreen` and `OfflineHome` show `Talk on this iPhone`; `Apple’s model` and HTTPS Keychain addresses chat directly with honest limit note; reconnect banner offers `Copy to Mac` (auto-copy default off) handling `"deleted"` tombstones and follow-ups. By hand: chat using Apple’s model offline on an iPhone and copy the session to the Mac. | `tests/Tests/SharedTests/PhoneLocalTests.swift` |
| 10 | Terminal `hyg decisions` command | a8-1a, l2-10 | `server/hypergravity_server/hyg/decisions.py` (new), `server/hypergravity_server/hyg/__main__.py`, `server/hypergravity_server/hyg/words.py`, `server/tests/test_hyg_decisions.py` (new) | Adds `hyg decisions` in `hyg/decisions.py` with one line in `__main__.py` (`y`/`n`/`l`/`s`, ISO-8601 `Later`, questions via `/questions/{id}`, rule holds via `POST /api/rules/{rule_id}/steps/{step_run_id}/decide` with `payload_sha256`), defers `at_stake`, diff, and `external_once`/`change_rule`/`uncertain` items with `Open in app`, supports `--json` (exit 0 empty, 1 waiting), and updates `HELP` | `server/tests/test_hyg_decisions.py` |

## 8. What is left out on purpose, expects from siblings, and is not certain

**Left out on purpose:**
- **Always-on wake word (“Hey Hypergravity”) and unprompted barge-in mic**: keeps the microphone off unless the person explicitly taps `Dictate` or `Voice answer`.
- **Queue stepping, `Later`, and `Put aside` on the Lock Screen**: `notifications.md:304` keeps Live Activities button-free; `a8` reuses `n2` single-alert push banners (`Allow`/`Deny`/`Always here` for safe sandboxed commands, `Review` + Face ID for `at_stake`), leaving Lock Screen queue actions and Shortcuts to `g8` (`glance.md`).
- **Remote dictation fallback and 3B prompt rewriting**: missing languages stay offline with download/Settings guidance; deterministic filler cleanup + dictionary replacement with `Undo cleanup` preserves meaning.
- **Code editing, Git, or tool execution in standalone iPhone chat**: Apple’s model stays scoped to titles and short questions.
- **Headphone click to approve any decision**: headphone controls only read aloud, put aside, or go back.
- **Audio playback synthesis on `hyg`**: terminal stays text-only (`hyg decisions`).

**Expected from sibling Step 6 to 8 contracts:**
- **`t6` (`terminal.md`)**: none; dictation stays in the message box, not inside the raw terminal pane.
- **`v6` (`preview.md`)**: optional `before` and `after` image references for a session’s change proof so `Decisions` cards render them in `proof.images[]`.
- **`d6` (`documents.md`)**: none; spoken summaries name file and page/sheet count without reading raw document tables.
- **`m6` (`several.md`)**: multi-repo project names and changed-file lists feed the dictionary routes and `Decisions` labels.
- **`r7` (`rules.md`)**: held steps from rules flow into `a8-1a`'s `GET /api/decisions` (`r7-5` plugs them into `speaking_api.py`).
- **`g7` (`night.md`)**: exposes `GET /api/night/report` plain-text summary for `a8`'s `Read aloud` button and opens `a8`'s `DecisionsView` / `DecisionsScreen` filtered to its waiting task IDs (no second queue in `night.md`).
- **`g8` (`glance.md`)**: owns `DeepLink.parse` (`g8-1b`, including `hypergravity://decisions`) and reuses `a8-4`'s `DecisionQueue` rules for Shortcuts intents.
- **`p8` (`places.md`)**: owns `rights.py` (`p8-1`); remote SSH sessions label their place in `Decisions` and never stream dictation audio to remote Macs.
- **`i8` (`moving-in.md`)**: imported desktop conversations arrive `done`/`answered` (excluded from `Decisions`) and keep separate IDs from `imported_phone_sessions`; mirrors `t6` section 4 keys in `default-keybindings.json` and wraps `Copy.swift`/`words.py` last (`i8-2a..2g`).

**Not certain:**
- **iOS 26 `SpeechAnalyzer` / `FoundationModels` exact symbol availability on early OS builds**: verify signatures (`AnalysisContext`, `AssetInventory`, `LanguageModelSession`) against the installed Xcode SDK in pieces 5 and 6; `SFSpeechRecognizer` covers iOS 17 to 25 and macOS 14 to 25.
- **Acoustic echo cancellation during user-initiated barge-in**: `AVAudioSession` `.voiceChat` lowers speaker volume slightly on some headphones and speakers; tune thresholds on real hardware in piece 5.
- **Resuming keyed iPhone conversations on the Mac**: imported `"phone"` sessions stay read-only until the user picks a Mac agent; confirm whether matching `w5` endpoint IDs should pre-select automatically.
- **iOS XCTest target**: `ios/project.yml` currently defines no unit test target; decide whether to add one when building `a8-8a` through `a8-9`.
