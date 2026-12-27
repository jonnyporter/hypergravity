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
