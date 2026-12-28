# How Hypergravity looks

For versions on other systems. The pictures show the Mac app at 1440 x 900 with made-up projects. The code decides, the pictures only help to compare.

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

`pages/home.png` and `pages/empty.png` are the start, `pages/conversation.png`, `working.png` and `answer.png` a conversation, `changes.png`, `checks.png` and `merge.png` the way of a change into the project.
