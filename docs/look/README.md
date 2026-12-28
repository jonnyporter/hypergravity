# How Hypergravity looks

**This is the current look, drawn on December 28, 2026 from the version on `main`.** Pictures in older commits, on other branches or in a copy made before that day show an older design. Don't build from them. Fetch `main` first.

For versions on other systems. The pictures show the app with made-up projects, the Mac pages at 1440 x 900. The code decides, the pictures only help to compare.

![The start page](pages/home.png)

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

It is drawn, there is no picture of it in the app.

| Part | File |
|---|---|
| The hole, its disc and its light | `shared/Shaders/BlackHoleShader.metal` |
| Size, speed, dragging, rest | `shared/Design/BlackHoleView.swift`, `BlackHolePace.swift`, `BlackHoleWorld.swift` |
| The stars and how gravity bends their way | `shared/Design/HoleSwarm.swift` |
| Out of focus and at rest while a conversation goes on | `shared/Design/HolePhotograph.swift` |

Metal only exists on Apple systems. On Windows the shader has to be written again in HLSL for Direct3D 12, line by line from the Metal file. Keep its numbers, colours and order of steps. A drawing or a video in its place is not the same.

`hole/moving.png` is the hole at three times its size. `hole/rest-1.png` to `rest-3.png` and `hole/phone.png` show how it goes out of focus when the first message is sent. After that it costs nothing: it is drawn once and stands still. It is never recoloured.

## Icons

- App icon: `mac/Hypergravity/AppIcon.icon/Assets/*.svg` are its layers, `icon.json` their order. The finished picture is `icon/AppIcon.png`, 1024 x 1024: make the `.ico` from it. Lens and Waves are the other two choices, their layers are in `ios/Hypergravity`.
- Small icons (Send, Attach, Dictate, Search and the others) are drawn from code: `shared/Design/Icons.swift` has the lines, `IconBody.swift` the depth, `IconButton.swift` size and touch.

## Type, colour, space

`shared/Fonts` has the fonts: Newsreader for the name only, Geist for everything else, Geist Mono for code. Colours, sizes and distances are in `shared/Design`. `docs/plan/depth.md` says how much depth is allowed, `docs/voice.md` how the app speaks.

## Pages

- **Start:** `pages/home.png` with work, `pages/empty.png` the first time.
- **Conversation:** `pages/conversation.png`, `working.png`, `answer.png`, `asking.png` when one agent asks another.
- **Agents that work together:** `pages/agents.png`, the panel beside a conversation: the list, and one of them opened.
- **A change on its way into the project:** `pages/changes.png`, `checks.png`, `merge.png`, `pull-request.png`.
- **Slingshot:** `slingshot/ready.png`, `listening.png`, `thinking.png`, `working.png`, `answer.png`, `error.png`. The window has round corners and nothing behind them. It asks only before it sends, buys, deletes, publishes or gives access.
- **Settings:** `pages/settings-general.png` shows all pages in their order. `pages/colors.png`, `pages/voices-ready.png`.
- **First start:** `pages/permissions-some.png`, one permission after the other.
- **Other computers and the cloud:** `pages/computers-add.png`, `borrowed.png`, `cloud-several.png`.
- **iPhone:** everything in `phone/`.
