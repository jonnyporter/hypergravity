# Depth: one mass, one light

The black hole is the one motif of both apps. Everything that has depth belongs to its world: a mass bends space and light, small bodies circle it, fall in, merge and send out a wave. This page holds the light, the curves and the numbers, so that every mark, card and picture looks as if it stood in the same room. What moves says something that is true at that moment. When nothing happens, nothing moves. A screen that is better without depth gets none.

## 1. The light

There is one lamp: the disk of the hole. It stands to the upper left, a little in front of the glass. Coordinates are those of the screen: x to the right, y down, z towards the person.

- **Direction to the lamp:** L = (-0.62, -0.52, 0.59). It never moves, also not when the hole is turned.
- **Colour:** white. A body keeps its own colour from `HG`. Only the hole itself glows by temperature.
- **A ball** has the normal n = (x, y, √(1 - x² - y²)). In linear light: `colour × (0.30 + 0.70 × max(0, n·L))`. The dark side keeps 30%, so a mark can still be read by its shape. From 10 points up it gets a highlight: `+ 0.22 × max(0, n·H)^24` in white, H = (-0.35, -0.29, 0.89).
- **The same with a gradient,** for a `Canvas` or a shape: radial, centre at (-0.61, -0.51) R, end radius 1.8 R, brightness as displayed 0.99, 0.94, 0.83, 0.65, 0.58 at 0, ¼, ½, ¾ and 1. Off by less than 3% on average.
- **An edge above the ground:** near black hides shadows, so the light on the edge does the work. A line of one pixel, white at 9% on the upper left, falling to 2% on the lower right along L.
- **A shadow:** one per thing, black at 40%. Lift z moves it by (1.05, 0.88) z and blurs it by 2.4 z. Lift: card 1 point, sheet 3, something held 2. Contact shadow of a ball: an ellipse 1.1 R wide and 0.35 R high under it, black at 45%.

## 2. Orbits

All orbits in the apps lie in the plane of the disk, so they all lean the same way: up on the left.

- Leaning by 9.2° (0.16 rad), seen from 20° above the plane: the short axis is 0.34 of the long one. A mark under 16 points may open it to 0.5.
- The body goes from the left through the front to the right. In front it covers what it circles, behind it is covered. Its front half lies below the middle.
- Size 1 + 0.12 c and brightness 0.81 + 0.19 c, with c = 1 nearest to the person and -1 farthest away.
- Nearer to the mass is faster: a turn takes T × (r / r₀)^1.5. T is 3 seconds for a mark and 14 for the large ring.

## 3. Curves

| Name | Law | SwiftUI | For |
| --- | --- | --- | --- |
| fall | 1 - (1 - t)^⅔, free fall from rest far away | `timingCurve(0.90, 0.60, 1, 0.94)` | what goes in or away |
| rise | t^⅔, the same backwards | `timingCurve(0, 0.06, 0.10, 0.40)` | what comes |
| settle | critically damped, no bounce, 280 ms | `spring(response: 0.28, dampingFraction: 1)` | what is let go, pressed or lifted |
| merge | distance (1 - t)^¼, angle 1 - (1 - t)^⅝, over 540 ms | none, by the clock | two bodies that become one |
| wave | sin(2πx / λ) × e^(-x / 0.67 λ) behind its front, λ = 44 points, 1050 points a second | none, by the clock | after a merge, 360 ms |

Merge and wave together are one event of 900 ms. Each swing of the wave has 22% of the one before, as in the ring-down of a real black hole.

## 4. The numbers

- **By itself:** less than 6% of brightness away from the ground, or less than 2 points of movement. Slower than one pixel in each picture.
- **An event:** 900 ms at most, once, 6% at most. Behind text 4% at most. Text never moves, bends or fades.
- **Pictures a second:** `BlackHolePace` decides. 0 where nothing happens, 30 at most when something moves by itself, the display's speed only under a finger or the pointer. Less motion, Low Power Mode and heat give one still picture that is just as good.
- **GPU:** 2 ms a picture on an M4 Max, 3 ms on an iPhone 15, at the real size.
- **Dither:** every gradient that spreads over more than 24 points gets noise of one step of 8 bits, triangular, standing still. In a shader: `hg::dither(pixel)`.
- **Lines:** never thinner than one pixel. A thinner one keeps its pixel and loses brightness instead. No line ends hard: it fades out over 12 points.
- **Brighter than white:** only in the hottest gas of the hole, only where the display can, never next to text.

## 5. Where it stands and what it says

| Place | What one sees | What it says | When it moves |
| --- | --- | --- | --- |
| Start page and welcome, first pages of the iPhone, About, an empty session | The hole, free standing, stars behind it | This is where work starts | A slow turn after arriving, then it rests. It follows a finger, and the pointer or the phone's tilt by 2° |
| This Mac, sidebar, menu bar, iPhone home | The hole inside the ring of memory | How much of the memory is used, and whether something works | While something works, faster with more tokens a second |
| Loading a model | Matter falls in, as much as is loaded | How far it is | While it loads |
| Conversation length | A plane of thin lines, bent deeper the fuller it is | How full it is. The number comes first | Only when the number changes, with settle |
| Merged into main | Two small bodies circle and become one, one wave runs through the ground of the card | It has arrived | Once, 900 ms, on the phone with one soft tap |
| Pairing | One body circles, then two | The phone is not there yet, the phone is there | While it waits |
| Marks in rows | Five tiny bodies, five shapes | Working, needs you, ready, done, failed | Only the working one |
| Cards, sheets, questions | A hair above the ground | This can be pressed, this lies on top | Under a finger or the pointer. The page behind steps back by 2% |
| Widgets, Live Activities | One still picture from the same shader | The same as in the app | Never |

## 6. What is true about the hole

Lengths are in Schwarzschild radii, rₛ = 1. A ray of light follows u″ + u = ³⁄₂ u² with u = 1 / r. The edge of the shadow is at b = 3√3 / 2, the innermost stable orbit at r = 3. Gas on a circular orbit has the angular speed Ω = √(1 / 2r³) and is seen shifted by g = √(1 - 3 / 2r) / (1 - Ω λ), where λ is the angular momentum of the ray about the axis of the disk. A glowing body of temperature T looks like one of temperature g T, in colour and in brightness. A camera has less range than the sky, so brightness runs through one film curve that is the same for every pixel. Nothing else is adjusted. `tests/Tests/SharedTests/BlackHoleLightTests.swift` checks these numbers against the shader.

## 7. How it is judged

Off screen, at 1x, 2x and 3x, still and moving, beside what was there before. It is not good enough while one can see a step in a gradient, a line that crawls, a glow without a source, or an effect before the content.

## 8. The orange body

It is the app's dot (`HG.dot`), a small hot sphere on a real orbit. In the hole's own picture the shader draws it (`HoleCompanion`, `meetBody`). A small mark without a hole draws the same body with these numbers.

1. **Size.** Its radius is 0.22 rₛ, or 1/23 of the distance to the hole. In a mark of 18 pt it has a diameter of 5 pt, because less would not be seen.
2. **Orbit.** A circle in perspective, once in 14 s (3 s in a mark), always right, behind, left, front. Its distance is 5 rₛ and its lean against the disk 0.14 rad, so its axes stand as 1 to 0.22. Around the pairing card it is 6.8 rₛ and 0.74 rad. A mark keeps 0.34 from section 5.
3. **Nearness.** Its size and its light behind are 26 / (26 − z), z being how far it stands in front of the hole in rₛ: 1.23 in front, 0.84 behind.
4. **Colour curve.** k = 1 / (1 − 0.35 s), s = 1 on the left where it comes towards us, −1 on the right where it leaves. Its light grows with k^1.5, its warmth is that of 2600 K × k. The hot middle goes with k and 2800 K × √k, so it stays orange on the bright gas.
5. **In front and behind (k = 1).** Middle 255 197 135, edge 231 66 43, the side turned to the hole 255 213 153.
6. **On the left (k = 1.55).** 255 226 192, 252 106 72 and 255 239 208. **On the right (k = 0.74).** 249 173 85, 214 44 4 and 253 191 101.
7. **Form.** The edge has 0.42 of the dot's light, and the middle 0.45 more by √(1 − d²), plus a hot core that falls with its third power. The side turned to the hole is the hottest. In front of the hole we see its night side, behind it its day side.
8. **Tail.** On the orbit behind the body, from half its radius narrowing by e^(−a / 0.30), its light falling by e^(−a / 0.26), a in radians. After 50° nothing is left. It cools from 2600 K to 1950 K, so it ends in a dark orange and not in red.
9. **Line and glow.** The rest of the orbit is a line of one pixel with 0.8% of the dot's light. Around the body lies a glow of 3.5% that falls with (1 − d / 6)^5 and is gone after six radii.
10. **Still.** 45° after the right side, at the upper right. With 30 pictures a second it moves by itself, and it stands still with reduced motion, low power and heat.

**The hole behind a conversation** (`HolePhotograph`, `HoleBehind`, `HoleLeaving`). When the first words are sent, the hole of the start page goes out of focus in 2.8 seconds: the camera rises to 17 degrees beside its axis, the outer disk and the stars go dark, the blur grows and its time runs slower until it stands. What stays is one kept picture, 384 pixels wide, worked out once from sixteen points of light in the shape of the photograph of M87* (Event Horizon Telescope, 2017). No shader, no blur and no clock belong to it, so a conversation at rest draws nothing for it.

- It keeps the hole's own colours, at every setting: cream where the gas is hot and golden brown where it is cooler, measured on our own hole drawn out of focus. It never has the orange of that photograph.
- It begins where the hole of the start page stands, with the gas and the stars of that moment. The page that is left draws the first part of the way and the conversation the rest, and one takes the place of the other without a slide. Where the page had no hole, such as above the keyboard, it comes out of the dark.
- While only a few first words stand there it has three quarters of its light. As soon as there is something to read it steps back in 1.2 seconds, to a light on whose brightest place even `HG.dim` keeps 4.5 to 1 (`rest`, `everyWordCanBeReadOnIt`). Long first words and pictures get that light from the start.
- Reduce Motion shows the picture at once. Increase Contrast shows none.
- It stays where it is when the keyboard or a long message makes the page shorter. A session that is opened again has it at rest from the start.

**The sky around the hole of a new session** (`HoleSky`, `HoleSwarm`, `hypergravityHoleInSky`). One picture, 3.2 times as wide as the hole and 2.3 times as high, that gets lost towards the outside, sooner below the hole where words stand. Nothing of it takes room or touches. The hole and all stars run by one clock, and the same bent light goes through everything:

- *Far stars* stand behind the hole. The sky turns twice behind it while the clock of the gas goes round once, so one turn takes about 11 minutes at the speed of the start page. Each pixel looks up where its light really comes from, so stars swing round the ring and are drawn out into arcs there. Each has a size of its own, and what is magnified gets larger, not brighter.
- *Caught stars*, 10 to 22 of them, go round the hole on Kepler's orbits, 12 to 17 radii out at first, oval and tilted. In 1,280 units of the clock each sinks into the disk: its orbit gets smaller, rounder and flatter, its nearest point goes round as it does close to a hole, and the tides draw the star out into a thread that takes on the colour of the gas and ends in it. The Mac or the phone works out where the light of each arrives (three steps of Newton's method on the shader's own rays) and hands the shader ellipses and short pieces of thread, sorted into 32 by 20 tiles.
- What passes behind goes over the top of the shadow. The disk covers it, and its own speed makes it bluer and brighter on the left and redder on the right, like the gas.

It moves and rests with the hole: 12 pictures a second, none after two minutes, none when nobody sees it. The whole start page costs the graphics chip of an M4 Max 1.6 ms a picture at 1100 by 720 points.
