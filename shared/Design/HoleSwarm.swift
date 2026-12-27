import Foundation
import simd

/// Stars that a free standing hole has caught. Each goes round it on an orbit of its own, by the clock of the gas, and sinks a
/// little with every turn. The tides draw it out into a thread along its way, and in the end the thread lies in the disk.
///
/// The shader gets where they are seen: the light of each is followed round the hole, as the shader does it for the disk, so a
/// star that passes behind goes over the top of the shadow with everything else.
///
/// Lengths are in Schwarzschild radii, and time is that of `BlackHoleWorld`. The same time gives the same picture.
enum HoleSwarm {
    /// So long is one on its way. Three of them are `phasePeriod`, so nothing jumps where the clock starts over.
    static let life = BlackHoleWorld.phasePeriod / 3
    /// The picture in tiles. A pixel looks only at the pieces that its own tile names. Must match `threads` in the shader.
    static let columns = 32, rows = 20, places = 40
    /// So many pieces a tile can name with one byte.
    static let most = 255
    /// Where a star has become part of the gas.
    static let end = 6.6

    /// A piece of a thread, or a star that is still a point. Everything goes evenly from one end to the other, so nobody
    /// sees where two of them meet. Must match `threads` in the shader.
    struct Piece: Equatable, Sendable {
        /// Both ends on the screen, y up.
        var ends: SIMD4<Float>
        /// At each end how bright it is, and how hot.
        var light: SIMD4<Float>
        /// At each end how much of it the disk covers (0...1). Then how large a point is there, and how long a star that has no
        /// more than this one piece. That one shines in its middle.
        var place: SIMD4<Float>
    }

    /// Fewer around a small hole, where there is less room.
    static func count(around hole: Double) -> Int { Int(10 + 12 * min(max((hole - 130) / 210, 0), 1)) }

    // MARK: - Orbits

    struct Star: Equatable, Sendable {
        /// 0..<1 of its life.
        let age: Double
        /// Half the long side of its orbit, how oval that is, and how steeply it stands on the disk.
        let size, oval, tilt: Double
        /// Where the orbit crosses the disk, where on it the star comes closest, and how far round it is.
        let node, closest, mean: Double
        let kelvin, brightness: Double
        /// Half of the way round that its thread takes up, in radians.
        let spread: Double

        init(_ number: Int, of count: Int, at clock: Double) {
            var own = Dice(seed: number)
            let lives = clock / HoleSwarm.life + (Double(number) + 0.7 * own.roll()) / Double(max(count, 1))
            let life = lives.rounded(.down), age = lives - life
            var dice = Dice(seed: 1009 * (number + 1) + (Int(life) % 3 + 3) % 3)

            let outer = 12.5 + 5 * dice.roll()
            // What it loses with each turn grows as it sinks: the power 3/2 of its distance falls evenly, and with that the
            // way it has gone is known in closed form.
            let first = outer * outer.squareRoot(), last = HoleSwarm.end * HoleSwarm.end.squareRoot()
            let now = first - (first - last) * age
            size = pow(now, 2.0 / 3)
            let gone = 0.5.squareRoot() * HoleSwarm.life / (first - last) * log(first / now)
            mean = 2 * .pi * dice.roll() + gone
            // It never comes closer than the disk reaches, nor near the camera, and its way gets rounder and flatter.
            let left = 1 - age
            oval = min(1 - 7.5 / outer, 22 / outer - 1) * (0.35 + 0.65 * dice.roll()) * pow(left, 1.3)
            tilt = (0.12 + 0.75 * dice.roll()) * pow(left, 1.2)
            node = 2 * .pi * dice.roll()
            // Close to a hole an orbit does not close: its nearest point goes round, too.
            closest = 2 * .pi * dice.roll() + 1.5 * gone / (size * (1 - oval * oval))
            let warmth = dice.roll(), light = dice.roll()
            kelvin = 3600 + 7400 * warmth * warmth
            brightness = 0.18 + 0.85 * light * light * light
            spread = 0.003 + 0.8 * pow(age, 5)
            self.age = age
        }

        /// Where a part of it is, -1...1 of its thread. What runs ahead lies further in. The disk lies in x and z.
        func place(_ part: Double) -> SIMD3<Double> {
            let mean = mean + part * spread, size = size * (1 - 0.12 * part * age * age)
            var turn = mean + oval * sin(mean)
            for _ in 0..<4 { turn -= (turn - oval * sin(turn) - mean) / (1 - oval * cos(turn)) }
            let r = size * (1 - oval * cos(turn))
            let angle = atan2((1 - oval * oval).squareRoot() * sin(turn), cos(turn) - oval) + closest
            // The gas goes from the right over the far side to the left, and so do they.
            let along = SIMD3(cos(node), 0, -sin(node))
            let across = SIMD3(-sin(node) * cos(tilt), sin(tilt), -cos(node) * cos(tilt))
            return r * (cos(angle) * along + sin(angle) * across)
        }

        /// It comes out of the dark and goes over into the gas.
        var shown: Double { smooth(age / 0.06) * (1 - smooth((age - 0.86) / 0.14)) }
    }

    // MARK: - Light

    /// Where the camera stands, as the shader has it.
    struct Camera: Equatable, Sendable {
        var elevation, azimuth, roll: Double

        init(_ camera: SIMD4<Float>) {
            (elevation, azimuth, roll) = (min(max(Double(camera.x), -1.4), 1.4), Double(camera.y), Double(camera.z))
        }
    }

    /// How something is seen.
    struct Sight: Equatable, Sendable {
        /// On the screen, y up, in radii at the distance of the hole.
        let at: SIMD2<Double>
        /// How far its light passed the hole.
        let impact: Double
        /// 1 where the disk stands in front of it.
        let behind: Double
        /// How much hotter it looks for its own speed, and how much brighter for the bent light and for its distance.
        let shift, gathered: Double
    }

    /// How far out light is after an angle around the hole, and how that changes with its start. It sets out from the camera.
    static func follow(_ start: Double, to angle: Double, steps: Int = 8) -> (u: Double, change: Double) {
        func pull(_ u: SIMD2<Double>) -> SIMD2<Double> { SIMD2(u.x * (1.5 * u.x - 1), (3 * u.x - 1) * u.y) }
        var u = SIMD2(1 / BlackHoleWorld.cameraDistance, 0), v = SIMD2(start, 1)
        let h = angle / Double(steps)
        for _ in 0..<steps {
            let a = pull(u), b = pull(u + h * (0.5 * v + 0.125 * h * a)), c = pull(u + h * (v + 0.5 * h * b))
            u += h * (v + h / 6 * (a + 2 * b))
            v += h / 6 * (a + 4 * b + c)
        }
        return (u.x, u.y)
    }

    static func sight(of place: SIMD3<Double>, from camera: Camera) -> Sight {
        let far = BlackHoleWorld.cameraDistance, inner = 1 / far
        let se = sin(camera.elevation), ce = cos(camera.elevation), sa = sin(camera.azimuth), ca = cos(camera.azimuth)
        let toCamera = SIMD3(ce * sa, se, ce * ca), right = SIMD3(ca, 0, -sa), up = simd_cross(toCamera, right)
        let x = simd_dot(place, right), y = simd_dot(place, up), z = simd_dot(place, toCamera)
        let aside = max(hypot(x, y), 1e-6), way = SIMD2(x, y) / aside
        let r = simd_length(place), angle = atan2(aside, z), distance = simd_length(place - far * toCamera)

        // Without a hole its light would come straight. The lens formula says where about it comes from instead, and
        // following it from there three times gives the place.
        let straight = far * aside / max(distance, 1e-6), depth = max(0, -z), ring = 2 * far * depth / (far + depth)
        let guess = max((straight + (straight * straight + 4 * ring).squareRoot()) / 2, 1e-3)
        let lift = inner * inner * (1 - inner)
        var start = max(1 / (guess * guess) - lift, 1e-6).squareRoot()
        for _ in 0..<3 {
            let end = follow(start, to: angle), step = (end.u - 1 / r) / end.change
            start = step.isFinite ? max(start - min(max(step, -0.5 * start), 0.5 * start), 1e-4) : start * 0.7
        }
        let impact = min(1 / (start * start + lift).squareRoot(), 0.995 * far)
        let reach = impact * far / (far * far - impact * impact).squareRoot()

        let above: Double = se < 0 ? -1 : 1
        let first = atan2(max(abs(se), 1e-3), -above * ce * way.y)
        var gathered = 1.0
        if ring > 0.01 {
            let off = max(straight / ring.squareRoot(), 0.05)
            gathered = min((off * off + 2) / (2 * off * (off * off + 4).squareRoot()) + 0.5, 3)
        }
        let near = min(pow(far / max(distance, 1), 2), 2.5) * smooth((distance - 3) / 5)
        let sr = sin(camera.roll), cr = cos(camera.roll)
        return Sight(
            at: reach * SIMD2(cr * way.x - sr * way.y, sr * way.x + cr * way.y),
            impact: impact,
            behind: smooth((angle - first) * r / 0.6 + 0.5),
            shift: BlackHoleWorld.shift(at: max(r, 3), momentum: -impact * ce * way.x),
            gathered: gathered * near
        )
    }

    // MARK: - Pieces

    /// - point: the size of a point on the display, in radii.
    /// - kelvin: how hot the disk is at its inner edge.
    static func pieces(clock: Double, camera: Camera, count: Int, point: Double, kelvin: Double) -> [Piece] {
        var all: [Piece] = []
        for number in 0..<count {
            let star = Star(number, of: count, at: clock), shown = star.shown
            if shown < 0.01 { continue }
            let thread = knots(of: star, from: camera)
            guard all.count + thread.count - 1 <= most else { break }

            let long = zip(thread, thread.dropFirst()).reduce(0) { $0 + simd_distance($1.0.sight.at, $1.1.sight.at) }
            let wide = point * (0.62 + 0.45 * star.brightness) * (1 + 0.5 * star.age * star.age)
            // Thick in the middle, and it ends nowhere: along its way as across, only wider.
            let reach = (wide * wide + long * long / 16).squareRoot()
            // As much light as the point had. Drawn out, it rubs against itself and shines more, so the thread isn't lost.
            let light = star.brightness * shown * (wide + 0.15 * long) / reach
            func share(_ knot: Knot) -> Double { thread.count > 2 ? exp(-4 * knot.part * knot.part) : 1 }
            let becomesGas = smooth((star.age - 0.35) / 0.5)
            func ends(_ knot: Knot) -> (light: Float, kelvin: Float) {
                let sight = knot.sight, gas = kelvin * pow(3 / star.size, 0.75)
                return (Float(min(light * share(knot) * pow(sight.shift, 3) * sight.gathered, 2.5)),
                        Float((star.kelvin + (gas - star.kelvin) * becomesGas) * sight.shift))
            }
            for (from, to) in zip(thread, thread.dropFirst()) {
                let one = ends(from), other = ends(to), a = SIMD2<Float>(from.sight.at), b = SIMD2<Float>(to.sight.at)
                all.append(Piece(
                    ends: SIMD4(a.x, a.y, b.x, b.y),
                    light: SIMD4(one.light, other.light, one.kelvin, other.kelvin),
                    place: SIMD4(Float(from.sight.behind), Float(to.sight.behind), Float(wide), thread.count > 2 ? 0 : Float(reach))
                ))
            }
        }
        return all
    }

    /// A place on a thread, -1...1 of it.
    private struct Knot { let part: Double, sight: Sight }

    /// A short thread has only its ends. A long one has more, and most of them where the bent light draws it out: over the
    /// top of the shadow it must not get corners.
    private static func knots(of star: Star, from camera: Camera) -> [Knot] {
        func knot(_ part: Double) -> Knot { Knot(part: part, sight: sight(of: star.place(part), from: camera)) }
        let ends = (knot(-1), knot(1))
        if simd_distance(ends.0.sight.at, ends.1.sight.at) < 1.2, star.spread < 0.12 { return [ends.0, ends.1] }
        var thread = [ends.0] + [-0.7, -0.35, 0, 0.35, 0.7].map(knot) + [ends.1]
        for _ in 0..<3 {
            var finer = [thread[0]]
            for (from, to) in zip(thread, thread.dropFirst()) {
                if simd_distance(from.sight.at, to.sight.at) > 0.9, thread.count < 20 { finer.append(knot((from.part + to.part) / 2)) }
                finer.append(to)
            }
            if finer.count == thread.count { break }
            thread = finer
        }
        // Where it is seen from its end, at the sides of the disk, a few of them say the same.
        var last = thread[0].sight.at
        let inner = thread.dropFirst().dropLast().filter { knot in
            guard simd_distance(knot.sight.at, last) > 0.35 else { return false }
            last = knot.sight.at
            return true
        }
        return [thread[0]] + (inner.isEmpty ? [thread[thread.count / 2]] : inner) + [thread[thread.count - 1]]
    }

    /// For the shader: the tiles, then the pieces. `half` is half of the picture's width and height.
    static func data(_ pieces: [Piece], half: SIMD2<Double>) -> Data {
        var tiles = [UInt8](repeating: 0, count: columns * rows * places)
        let tile = SIMD2(2 * half.x / Double(columns), 2 * half.y / Double(rows))
        for (index, piece) in pieces.prefix(most).enumerated() {
            // A wave moves the picture by less than half a radius.
            let ends = SIMD4<Double>(piece.ends), room = 3 * Double(piece.place.z) + 0.5
            let left = Int(((min(ends.x, ends.z) - room + half.x) / tile.x).rounded(.down))
            let right = Int(((max(ends.x, ends.z) + room + half.x) / tile.x).rounded(.down))
            let top = Int(((half.y - max(ends.y, ends.w) - room) / tile.y).rounded(.down))
            let bottom = Int(((half.y - min(ends.y, ends.w) + room) / tile.y).rounded(.down))
            guard left < columns, right >= 0, top < rows, bottom >= 0 else { continue }
            for row in max(top, 0)...min(bottom, rows - 1) {
                for column in max(left, 0)...min(right, columns - 1) {
                    let begin = (row * columns + column) * places
                    if let free = (begin..<begin + places).first(where: { tiles[$0] == 0 }) { tiles[free] = UInt8(index + 1) }
                }
            }
        }
        var data = Data(tiles)
        pieces.prefix(most).forEach { piece in withUnsafeBytes(of: piece) { data.append(contentsOf: $0) } }
        return data
    }

    // MARK: - Parts

    private static func smooth(_ x: Double) -> Double {
        let x = min(max(x, 0), 1)
        return x * x * (3 - 2 * x)
    }

    /// The same numbers for the same star.
    private struct Dice {
        private var state: UInt64

        init(seed: Int) { state = UInt64(truncatingIfNeeded: seed) &* 0x9E37_79B9_7F4A_7C15 }

        mutating func roll() -> Double {
            state &+= 0x9E37_79B9_7F4A_7C15
            var z = state
            z = (z ^ (z >> 30)) &* 0xBF58_476D_1CE4_E5B9
            z = (z ^ (z >> 27)) &* 0x94D0_49BB_1331_11EB
            return Double((z ^ (z >> 31)) >> 11) * 0x1p-53
        }
    }
}
