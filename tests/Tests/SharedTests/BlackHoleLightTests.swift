import Foundation
import simd
import Testing
@testable import Shared

/// The numbers behind the black hole, against the ones that relativity gives. The shader itself
/// cannot run here, so its rule for a ray is written out once more, step for step.
struct BlackHoleLightTests {
    private static let critical = 1.5 * 3.0.squareRoot()

    /// How far from the hole a ray is after `angle`, `nil` when it fell in or left for the sky.
    private func distance(_ b: Double, after angle: Double, steps: Int) -> Double? {
        let start = 1 / BlackHoleWorld.cameraDistance
        var u = start, v = max(1 / (b * b) - start * start + start * start * start, 0).squareRoot()
        func pull(_ u: Double) -> Double { u * (1.5 * u - 1) }
        let h = angle / Double(steps)
        for _ in 0..<steps {
            let a1 = pull(u), a2 = pull(u + h * (0.5 * v + 0.125 * h * a1)), a3 = pull(u + h * (v + 0.5 * h * a2))
            u += h * (v + h / 6 * (a1 + 2 * a2))
            v += h / 6 * (a1 + 4 * a2 + a3)
            guard u > 0, u < 1 else { return nil }
        }
        return 1 / u
    }

    @Test func aFewLongStepsGoWhereManySmallOnesGo() throws {
        for b in [1.0, 2.0, 3.0, 4.0, 6.0, 9.0] {
            for angle in [0.4, 0.9, 1.4] {
                guard let exact = distance(b, after: angle, steps: 4000), exact < 12 else { continue }
                let quick = try #require(distance(b, after: angle, steps: 8))
                #expect(abs(quick - exact) < 0.02 * exact)
            }
        }
    }

    @Test func lightInsideTheEdgeOfTheShadowFallsIn() {
        #expect(distance(Self.critical * 0.999, after: 12, steps: 8000) == nil)
        // Just outside it goes round and leaves again: at some angle it is as far away as we are.
        var angle = 3.0
        while let at = distance(Self.critical * 1.001, after: angle, steps: 8000), at < 26 { angle += 0.1 }
        #expect(angle > 2 * .pi)
    }

    /// Bardeen's numbers for the innermost stable orbit: 1.414 on the one side, 0.471 on the other.
    @Test func gasIsBrighterWhereItComesTowardsUs() {
        let sideways = 3 / (1 - 1.0 / 3).squareRoot()
        #expect(abs(BlackHoleWorld.shift(at: 3, momentum: sideways) - 2.0.squareRoot()) < 1e-9)
        #expect(abs(BlackHoleWorld.shift(at: 3, momentum: -sideways) - 2.0.squareRoot() / 3) < 1e-9)
    }

    @Test func theShaderHasTheSameNumbers() throws {
        let folder = URL(fileURLWithPath: #filePath).deletingLastPathComponent().deletingLastPathComponent()
            .deletingLastPathComponent().deletingLastPathComponent().appending(path: "shared/Shaders/BlackHoleShader.metal")
        let text = try String(contentsOf: folder, encoding: .utf8)
        #expect(text.contains("kCameraDistance = \(BlackHoleWorld.cameraDistance);"))
        #expect(text.contains("kAdvectionCycle = \(BlackHoleWorld.advectionCycle);"))
        #expect(text.contains("kAround = \(DiskGas.around);") && text.contains("kAcross = \(DiskGas.across);"))
    }

    @Test func theGasIsEvenlyRoughAndClosesAroundTheOrbit() {
        let table = [UInt8](DiskGas.table)
        #expect(table.count == DiskGas.around * DiskGas.across * 4)
        for channel in 0..<4 {
            let values = stride(from: channel, to: table.count, by: 4).map { (Double(table[$0]) - 127.5) / 42.5 }
            let mean = values.reduce(0, +) / Double(values.count)
            let width = (values.reduce(0) { $0 + ($1 - mean) * ($1 - mean) } / Double(values.count)).squareRoot()
            #expect(abs(mean) < 0.2 && width > 0.65 && width < 1.15)
        }
    }

    // MARK: The small body

    @Test func theBodyGoesBehindFirstAndThenComesTowardsUs() {
        let companion = HoleCompanion()
        func at(_ turn: Double, azimuth: Double = 0) -> SIMD3<Double> {
            companion.directions(turn: turn, elevation: 0.08, azimuth: azimuth).body
        }
        #expect(at(0).x > 0.99)
        #expect(at(0.25).z < -0.9 && at(0.25).y > 0)
        #expect(at(0.5).x < -0.99)
        #expect(at(0.75).z > 0.9 && at(0.75).y < 0)
        // A still picture shows it at the upper right.
        #expect(at(HoleCompanion.stillTurn).x > 0.6 && at(HoleCompanion.stillTurn).y > 0)
        // Somebody walks a quarter turn round the hole: what was on the right is in front of them.
        #expect(at(0, azimuth: .pi / 2).z > 0.9)
        #expect(abs(length(at(0.3, azimuth: 1)) - 1) < 1e-9)
    }

    /// In the pairing window the card with the code is a square of 232 points in the middle of a
    /// hole of 560. The picture of the body, bent as it is, stays clear of it all the way round.
    @Test func theBodyNeverMeetsTheCodeInThePairingWindow() throws {
        let companion = HoleCompanion.aroundCard
        let points = 280 / 10.5
        for step in 0..<120 {
            let body = companion.directions(turn: Double(step) / 120, elevation: 0.08, azimuth: 0).body
            let aside = hypot(body.x, body.y), angle = atan2(aside, body.z)
            var near = 0.05, far = 25.0
            for _ in 0..<60 {
                let b = (near + far) / 2
                if let at = distance(b, after: angle, steps: 400), at < companion.distance { near = b }
                else if distance(b, after: angle, steps: 400) == nil, b < 4 { near = b }
                else { far = b }
            }
            let d = BlackHoleWorld.cameraDistance
            let reach = near / (1 - near * near / (d * d)).squareRoot() * points
            // The picture is rolled by -0.16.
            let x = body.x / aside * reach, y = body.y / aside * reach, roll = -0.16
            let seen = SIMD2(abs(cos(roll) * x - sin(roll) * y), abs(sin(roll) * x + cos(roll) * y))
            // To the edge of the card, whose corners are round by 10 points.
            let gap = length(simd_max(seen - 106, .zero)) - 10
            #expect(gap > companion.radius * points * 1.25 + 4, "turn \(step): \(gap)")
        }
    }

    /// One turn is the whole of what loads, and on the way there the body never goes back.
    @Test func whileSomethingLoadsThePlaceOfTheBodySaysHowFarItIs() {
        var now = HoleCompanion.loading(0.2)
        var before = 0.2
        for _ in 0..<200 {
            now = now.moved(towards: .loading(0.6), by: 0.08)
            #expect(now.done ?? 0 >= before)
            before = now.done ?? 0
        }
        #expect(abs(before - 0.6) < 1e-3)
        #expect(HoleCompanion.loading(1.4).done == 1 && HoleCompanion.loading(-1).done == 0)
    }

    @Test func aHoleWithTheBodyMovesSmoothlyAndStillComesToRest() {
        var now = BlackHolePace.Situation()
        now.isCircled = true
        #expect(BlackHolePace.fitting(now).perSecond == 30)
        now.isAsleep = true
        #expect(BlackHolePace.fitting(now) == .still)
        now.isAsleep = false
        now.reducesMotion = true
        #expect(BlackHolePace.fitting(now) == .still)
    }
}
