# How Hypergravity looks

For **0.1.0 (12)** see the [swarm composer](pages/swarm-composer.png), [active team](pages/team-active.png), [disagreement](pages/team-review.png) and [combined review](pages/team-complete.png). These views use synthetic data. The [Windows handoff](../windows-build-12.md) describes the behavior behind them.

**This is the current look, drawn on December 28, 2026 from `main` using 100% synthetic fixture data (Harbor, FieldNotes, Windward, Studio, Workstation).** Pictures in older commits, on other branches, or in copies made before that day show an older design. Fetch `main` first.

For complete feature, protocol, shader, design-token, and Windows adaptation details, see **[docs/FEATURES.md](../FEATURES.md)**. The code decides; these pictures help compare every screen, panel, settings tab, popover, and state across platforms.

![The start page](pages/home.png)

## Regenerating the screenshots

All screenshots are rendered offscreen via Swift tests with zero live helper, user account, or personal data:

```sh
# Core picture book (1440x900 desktop & shared views)
bash mac/Tests/picture-book.sh

# Full Windows parity gallery (menu bar, all 14 Settings tabs, desktop screens, overlays, Slingshot)
bash mac/run-tests.sh --build-pictures
HG_PARITY_BOOK="$PWD/docs/look" \
HG_BOOK_LIBRARY="${TMPDIR:-/tmp}/hypergravity-mac-tests/HypergravityTests.xctest/Contents/Resources/default.metallib" \
  xcrun xctest -XCTest HypergravityTests.ParityBookTests/testParityGallery \
  "${TMPDIR:-/tmp}/hypergravity-mac-tests/HypergravityTests.xctest"
```

## What the older design still had

| Older | Now |
|---|---|
| The words "Send" and "Dictate" in the message box | Icons: attach, microphone and an arrow in a circle |
| The words "Search" and "Pair a device" at the foot of the sidebar | Icons: search on the left, Slingshot, phone and settings on the right |
| An empty ring beside "This Mac" | The black hole, small |
| A start page without the hole | The hole with its stars above the message box, no border around it |
| No Slingshot | A Slingshot button below the message box and its icon in the sidebar |
| Mode "Agent" | Ask, Plan, Confirm, Auto and Bypass. New sessions start in Auto |
| Settings opened with This Mac and Models | General, Permissions, Work in other apps, Voice, Colors, Plan limits, Other computers, then the rest |
| "Not started: ..." above a conversation | "2 of 3 done, next: ..." |
| The word "Copy" on code | An icon |

## The black hole

It is drawn by shader; there is no static image of it in the app.

| Part | File |
|---|---|
| The hole, its disc and its light | `shared/Shaders/BlackHoleShader.metal` (`shared/Shaders/Light.h`) |
| Size, speed, dragging, rest | `shared/Design/BlackHoleView.swift`, `BlackHolePace.swift`, `BlackHoleWorld.swift` |
| The stars and how gravity bends their way | `shared/Design/HoleSwarm.swift` |
| Out of focus and at rest while a conversation goes on | `shared/Design/HolePhotograph.swift` |

Metal only exists on Apple systems. On Windows, port the shader line by line to HLSL for Direct3D 12 (see Section 2.6 of [docs/FEATURES.md](../FEATURES.md)). Keep its numbers, colours and order of steps.

- `hole/moving.png`: the hole at three times its size.
- `hole/rest-1.png`, `hole/rest-2.png`, `hole/rest-3.png`, `hole/phone.png`: how it settles out of focus once the first message is sent (drawn once and static at rest).

## Icons

- App icons (1024 x 1024): `icon/AppIcon.png`, `icon/AppIconLens.png`, `icon/AppIconWaves.png` (source layers in `mac/Hypergravity/AppIcon.icon/Assets/*.svg` and `ios/Hypergravity`). Generate multi-size Windows `.ico` assets from these.
- Tray / menu bar icon: `menubar/menu-bar-icon-idle.png` and `menubar/menu-bar-icon-waiting.png` (drawn from `MenuBarMark` in `mac/Hypergravity/Views/MenuBarPanel.swift`).
- Small UI icons: `pages/icons.png`, drawn procedurally from `shared/Design/Icons.swift`, `IconBody.swift`, and `IconButton.swift`.

## Type, colour, space

`shared/Fonts` has the fonts: Newsreader for brand titles, Geist for all UI copy, Geist Mono for code and metrics. Colours, sizes, radii, single-lamp depth, and motion curves are specified in `shared/Design`, `docs/plan/depth.md`, `docs/voice.md`, and Section 2 of [docs/FEATURES.md](../FEATURES.md).

## Complete UI Gallery

### Start, Onboarding, Pairing & Windows
- Start states: [home.png](pages/home.png), [empty.png](pages/empty.png), [codex.png](pages/codex.png), [signed-out.png](pages/signed-out.png), [oversize.png](pages/oversize.png), [cloud-several.png](pages/cloud-several.png)
- Onboarding, pairing & windows: [welcome.png](pages/welcome.png), [permissions-some.png](pages/permissions-some.png), [scan.png](pages/scan.png), [pair.png](pages/pair.png), [paired.png](pages/paired.png), [about-window.png](pages/about-window.png), [separate-session.png](pages/separate-session.png)

### Conversation, Composer & Popovers
- Active states: [conversation.png](pages/conversation.png), [working.png](pages/working.png), [steering.png](pages/steering.png), [answer.png](pages/answer.png), [asking.png](pages/asking.png), [suggestion.png](pages/suggestion.png), [handover.png](pages/handover.png), [snippets.png](pages/snippets.png), [failed.png](pages/failed.png), [limit.png](pages/limit.png), [lost.png](pages/lost.png)
- Popovers & sheets: [model-chooser-full.png](pages/model-chooser-full.png), [borrowed.png](pages/borrowed.png), [mode-popover.png](pages/mode-popover.png), [why-line-popover.png](pages/why-line-popover.png), [import-sheet.png](pages/import-sheet.png), [guest.png](pages/guest.png)

### Side Panels, Code Review, Files, Preview & Terminal
- Diff & Git review: [scale.png](pages/scale.png), [side-changes-split.png](pages/side-changes-split.png), [changes.png](pages/changes.png), [checks.png](pages/checks.png), [side-pr.png](pages/side-pr.png), [pull-request.png](pages/pull-request.png), [side-main.png](pages/side-main.png), [side-clash.png](pages/side-clash.png)
- Files, `.env`, preview & terminal: [files.png](pages/files.png), [editor.png](pages/editor.png), [side-env.png](pages/side-env.png), [preview.png](pages/preview.png), [drawer.png](pages/drawer.png)
- Agents, plans, races & computer use: [agents.png](pages/agents.png), [split.png](pages/split.png), [side-race.png](pages/side-race.png), [race.png](pages/race.png), [side-computer-list.png](pages/side-computer-list.png), [side-computer-approval.png](pages/side-computer-approval.png)

### Projects, Rules, Night Shift, Decisions & Week
- Projects & merge queue: [project-overview.png](pages/project-overview.png), [project-checkpoints.png](pages/project-checkpoints.png), [project-merge-queue.png](pages/project-merge-queue.png), [space.png](pages/space.png)
- Automation & triage: [rules-list.png](pages/rules-list.png), [rule-editor.png](pages/rule-editor.png), [night-shift.png](pages/night-shift.png), [week-digest.png](pages/week-digest.png), [decisions-queue.png](pages/decisions-queue.png)

### This Computer, PC Hardware / VRAM, Models & Tools
- Computer overview & hardware: [this-mac-overview.png](pages/this-mac-overview.png), [this-pc-hardware.png](pages/this-pc-hardware.png)
- Local models & downloads: [models.png](pages/models.png), [model-detail.png](pages/model-detail.png), [get-model.png](pages/get-model.png)
- Tools, MCP servers & skills: [tools-overview.png](pages/tools-overview.png), [tool-server-detail.png](pages/tool-server-detail.png), [skill-detail.png](pages/skill-detail.png)

### Menu Bar / System Tray, Slingshot, Quick Question & Overlays
- System tray / menu bar: [menubar/menu-bar-panel.png](menubar/menu-bar-panel.png), [menubar/menu-bar-intro.png](menubar/menu-bar-intro.png), [menubar/menu-bar-icon-idle.png](menubar/menu-bar-icon-idle.png), [menubar/menu-bar-icon-waiting.png](menubar/menu-bar-icon-waiting.png)
- Slingshot floating panel: [slingshot/ready.png](slingshot/ready.png), [slingshot/listening.png](slingshot/listening.png), [slingshot/thinking.png](slingshot/thinking.png), [slingshot/working.png](slingshot/working.png), [slingshot/answer.png](slingshot/answer.png), [slingshot/approval.png](slingshot/approval.png), [slingshot/permission.png](slingshot/permission.png), [slingshot/error.png](slingshot/error.png)
- Quick Question & command overlays: [quick-question.png](pages/quick-question.png), [search-panel.png](pages/search-panel.png), [finder-files.png](pages/finder-files.png), [finder-words.png](pages/finder-words.png)

### Settings (All 14 Sections in Navigation Order)
1. [General](settings/general.png) (plus full-window [settings-general.png](pages/settings-general.png))
2. [Permissions](settings/permissions.png)
3. [Work in other apps](settings/computer.png)
4. [Voice](settings/voice.png) (plus [voices-ready.png](pages/voices-ready.png))
5. [Colors](settings/colors.png) (plus [colors.png](pages/colors.png))
6. [Plan limits](settings/limits.png)
7. [Other computers](settings/places.png) (plus [computers-add.png](pages/computers-add.png))
8. [This computer (Doctor & Storage)](settings/this-mac.png)
9. [Models](settings/models.png)
10. [Agents](settings/agents.png) (plus sign-in [login.png](pages/login.png))
11. [Connection](settings/connection.png)
12. [Language](settings/language.png)
13. [Keyboard](settings/keyboard.png) (plus [keyboard.png](pages/keyboard.png))
14. [Task tools / Trackers](settings/trackers.png)

### Confirmation Sheets & Contact Sheets
- Confirmation dialogs (`SureSheet`): [merge.png](pages/merge.png), [discard.png](pages/discard.png), [delete.png](pages/delete.png), [restore.png](pages/restore.png), [access.png](pages/access.png), [night.png](pages/night.png), [install.png](pages/install.png), [undo.png](pages/undo.png)
- Multi-view contact sheets: [sheet-mac.png](pages/sheet-mac.png), [sheet-starts.png](pages/sheet-starts.png), [sheet-states.png](pages/sheet-states.png), [sheet-shared.png](pages/sheet-shared.png), [sheet-finished.png](pages/sheet-finished.png), [sheet-questions.png](pages/sheet-questions.png), [sheet-pairing.png](pages/sheet-pairing.png), [sheet-workers.png](pages/sheet-workers.png), [sheet-tools.png](pages/sheet-tools.png)

### iPhone Reference (`phone/`)
- [main.png](phone/main.png), [new.png](phone/new.png), [first-new.png](phone/first-new.png), [chat.png](phone/chat.png), [chat-thinks.png](phone/chat-thinks.png), [chat-picture.png](phone/chat-picture.png), [changes.png](phone/changes.png), [checks.png](phone/checks.png), [files.png](phone/files.png), [project.png](phone/project.png), [queue.png](phone/queue.png), [rules.png](phone/rules.png), [getmodel.png](phone/getmodel.png), [settings.png](phone/settings.png)
