import Accelerate
import Foundation
import simd

/// Lengths around the black hole are in Schwarzschild radii, and its clock is the phase of the
/// disk: one unit is the time in which light travels one of them.
enum BlackHoleWorld {
    /// How far away the camera stands. Must match `kCameraDistance` in BlackHoleShader.metal.
    static let cameraDistance = 26.0
    /// One pattern of the gas lives so long. Must match `kAdvectionCycle` there.
    static let advectionCycle = 60.0
    /// The patterns come back after 64 of them, so the phase starts over here without a jump.
    static let phasePeriod = advectionCycle * 64
    /// The moment that every still picture shows.
    static let stillPhase = 412.0

    /// What a circular orbit at this distance turns by in one unit of time, in radians.
    static func orbitSpeed(at distance: Double) -> Double {
        0.5.squareRoot() / (distance * distance.squareRoot())
    }

    /// How much hotter (above 1) or cooler a body on such an orbit looks. `momentum` is that of
    /// its light about the axis of the orbit, positive where the body comes towards us.
    static func shift(at distance: Double, momentum: Double) -> Double {
        (1 - 1.5 / distance).squareRoot() / (1 - orbitSpeed(at: distance) * momentum)
    }
}

/// The small hot body that circles the hole where something is being waited for.
struct HoleCompanion: Equatable, Sendable {
    /// From the hole, in Schwarzschild radii.
    var distance = 5.0
    /// Between its orbit and the disk, in radians. The flatter, the longer the arcs behind the hole.
    var tilt = 0.14
    var radius = 0.22
    /// How bright the thin line of its orbit is.
    var line = 0.008
    /// Off while something is awaited: it goes on until that is there.
    var rests = true
    /// Where it stands, 0...1 of a turn, when that says how far something is. What it has done
    /// of its way stays lit. `nil` where it just goes round.
    var done: Double?

    /// Around a card that covers the hole: it stays in sight above and below the card.
    static let aroundCard = HoleCompanion(distance: 6.8, tilt: 0.74, rests: false)

    /// Something loads, and one turn is all of it.
    static func loading(_ part: Double) -> HoleCompanion {
        HoleCompanion(distance: 5.6, tilt: 0.52, radius: 0.24, line: 0.035, rests: false, done: min(max(part, 0), 1))
    }

    /// Seconds for one turn.
    static let period = 14.0
    /// Where it stands in a still picture: an eighth of a turn on, at the upper right.
    static let stillTurn = 0.125

    /// Part of the way (0...1) to another orbit.
    func moved(towards other: HoleCompanion, by part: Double) -> HoleCompanion {
        func between(_ a: Double, _ b: Double) -> Double { abs(b - a) < 1e-4 ? b : a + (b - a) * part }
        return HoleCompanion(
            distance: between(distance, other.distance), tilt: between(tilt, other.tilt),
            radius: between(radius, other.radius), line: between(line, other.line), rests: other.rests,
            done: other.done.map { between(done ?? 0, $0) }
        )
    }

    /// Towards the body, and towards the axis of its orbit. x is to the right, y up and z to the
    /// camera, before the picture is rolled. A turn starts on the right and goes behind the hole
    /// first, as the gas does.
    func directions(turn: Double, elevation: Double, azimuth: Double) -> (body: SIMD3<Double>, axis: SIMD3<Double>) {
        let angle = 2 * .pi * turn
        let body = SIMD3(cos(angle), sin(angle) * sin(tilt), -sin(angle) * cos(tilt))
        let axis = SIMD3(0, cos(tilt), sin(tilt))
        let back = SIMD3(cos(elevation) * sin(azimuth), sin(elevation), cos(elevation) * cos(azimuth))
        let right = SIMD3(cos(azimuth), 0, -sin(azimuth))
        let up = cross(back, right)
        func seen(_ v: SIMD3<Double>) -> SIMD3<Double> { SIMD3(dot(v, right), dot(v, up), dot(v, back)) }
        return (seen(body), seen(axis))
    }

    /// A colour of the app (0...1, as written in a style) as light before the shader's film.
    static func light(of colour: SIMD3<Double>) -> SIMD3<Double> {
        func one(_ encoded: Double) -> Double {
            let shown = pow(min(max(encoded, 0), 1), 2.2)
            return 12.5 * (((1 - shown) * (1 - shown) + 0.0992 * shown).squareRoot() - (1 - shown))
        }
        return SIMD3(one(colour.x), one(colour.y), one(colour.z))
    }
}

/// The turbulence of the disk, as a table that the shader reads: around the orbit to the right,
/// the logarithm of the radius downwards, and one range of sizes in each of four bytes. It is a
/// sum of waves with whole numbers of turns, so it closes in both directions. Made once, in
/// about two milliseconds.
enum DiskGas {
    /// Must match `kAround` and `kAcross` in BlackHoleShader.metal.
    static let around = 128, across = 256

    static let table = make()

    private struct Range {
        let turns: ClosedRange<Double>
        let rings: ClosedRange<Double>
        /// How much it is drawn out into thin bright threads.
        let threads: Float
    }

    private static let ranges = [
        Range(turns: 1...4, rings: 1...5, threads: 0),
        Range(turns: 2...8, rings: 7...16, threads: 0.3),
        Range(turns: 4...16, rings: 20...40, threads: 0.5),
        Range(turns: 8...30, rings: 48...84, threads: 0.5),
    ]

    static func make() -> Data {
        var state: UInt64 = 7 &* 0x9e37_79b9_7f4a_7c15 | 1
        func chance(_ range: ClosedRange<Double>) -> Double {
            state ^= state << 13
            state ^= state >> 7
            state ^= state << 17
            return range.lowerBound + Double(state >> 11) / Double(1 << 53) * (range.upperBound - range.lowerBound)
        }
        let waves = 72
        var table = Data(count: around * across * 4)
        for (channel, range) in ranges.enumerated() {
            var down = [Float](repeating: 0, count: across * waves * 2)
            var along = [Float](repeating: 0, count: waves * 2 * around)
            for wave in 0..<waves {
                let ring = chance(range.rings).rounded()
                let turn = chance(range.turns).rounded() * (chance(0...1) < 0.5 ? -1 : 1)
                let start = chance(0...(2 * .pi))
                for y in 0..<across {
                    let angle = 2 * .pi * ring * Double(y) / Double(across) + start
                    down[(y * waves + wave) * 2] = Float(cos(angle))
                    down[(y * waves + wave) * 2 + 1] = Float(sin(angle))
                }
                for x in 0..<around {
                    let angle = 2 * .pi * turn * Double(x) / Double(around)
                    along[wave * 2 * around + x] = Float(cos(angle))
                    along[(wave * 2 + 1) * around + x] = Float(-sin(angle))
                }
            }
            var field = [Float](repeating: 0, count: across * around)
            vDSP_mmul(down, 1, along, 1, &field, 1, vDSP_Length(across), vDSP_Length(around), vDSP_Length(waves * 2))
            // A normal distribution of width 1, three widths to each side of the middle.
            let scale = 1 / Float(Double(waves) / 2).squareRoot()
            for i in field.indices {
                var value = field[i] * scale
                value = value * (1 - range.threads) + (1.13 - 2 * abs(value)) * 0.83 * range.threads
                table[i * 4 + channel] = UInt8(max(0, min(255, 127.5 + value * 42.5)))
            }
        }
        return table
    }
}
