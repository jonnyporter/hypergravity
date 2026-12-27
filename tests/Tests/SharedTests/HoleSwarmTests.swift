import Foundation
import simd
import Testing
@testable import Shared

/// Stars that a hole has caught: that they go where gravity takes them, and that the shader gets all of them.
struct HoleSwarmTests {
    private let camera = HoleSwarm.Camera(SIMD4(0.08, 0, -0.16, 10.5))

    @Test func lightFollowsTheSameWayWithFinerSteps() {
        // Starting so far beside the hole, up to half way round it.
        for impact in [4.0, 6, 9, 14, 20] {
            let far = BlackHoleWorld.cameraDistance, start = (1 / (impact * impact) - 1 / (far * far) + 1 / (far * far * far)).squareRoot()
            for angle in [0.4, 1.2, 2.2, 3.0] {
                let quick = HoleSwarm.follow(start, to: angle), exact = HoleSwarm.follow(start, to: angle, steps: 400)
                #expect(abs(quick.u - exact.u) < 0.0015 && abs(quick.change - exact.change) < 0.02, "\(impact) \(angle)")
            }
        }
    }

    @Test func aStarIsSeenWhereItsLightComesFrom() {
        for angle in stride(from: 0.2, through: 3.1, by: 0.29) {
            for r in [7.0, 10, 14, 20] where r * cos(angle) < 20 {
                // Above the hole, as the camera sees it.
                let toCamera = SIMD3(0, sin(0.08), cos(0.08)), up = SIMD3(0, cos(0.08), -sin(0.08))
                let sight = HoleSwarm.sight(of: r * (cos(angle) * toCamera + sin(angle) * up), from: camera)
                let far = BlackHoleWorld.cameraDistance
                let start = (1 / (sight.impact * sight.impact) - 1 / (far * far) + 1 / (far * far * far)).squareRoot()
                let end = HoleSwarm.follow(start, to: angle, steps: 200)
                #expect(abs(1 / end.u - r) < 0.12 * r, "\(angle) \(r): \(1 / end.u)")
                // Its light can't have come through the hole.
                if cos(angle) < -0.3 { #expect(sight.impact > 2.598) }
            }
        }
        // Right behind it the light comes round in a ring. Without the hole the star would stand in the middle.
        let level = HoleSwarm.Camera(SIMD4(0.08, 0, 0, 10.5)), axis = SIMD3(0, sin(0.08), cos(0.08)), top = SIMD3(0, cos(0.08), -sin(0.08))
        let behind = HoleSwarm.sight(of: -14 * axis + 0.02 * top, from: level)
        #expect(behind.at.y > 3.5 && abs(behind.at.x) < 0.01 && behind.gathered > 1.2 && behind.behind > 0.99)
        let before = HoleSwarm.sight(of: 14 * axis + 0.02 * top, from: level)
        #expect(simd_length(before.at) < 0.2 && before.behind < 0.01)
    }

    @Test func theySinkTurnFasterAndGetLonger() {
        for number in 0..<8 {
            // From the beginning of a life to its end.
            var begin = 0.0
            while HoleSwarm.Star(number, of: 8, at: begin).age > 0.01 { begin += HoleSwarm.life / 400 }
            let stars = (0..<395).map { HoleSwarm.Star(number, of: 8, at: begin + Double($0) * HoleSwarm.life / 400) }
            for (now, next) in zip(stars, stars.dropFirst()) {
                #expect(next.age > now.age && next.size < now.size && next.tilt <= now.tilt && next.oval <= now.oval && next.spread >= now.spread)
                #expect(next.mean > now.mean)
                // Nothing jumps. The fastest of them needs more than 80 of these steps for one turn at the end of its life.
                #expect(simd_distance(now.place(0), next.place(0)) < 1.6)
                let r = simd_length(now.place(0))
                #expect(r > 5.5 && r < 23)
            }
            let turns = zip(stars, stars.dropFirst()).map { $1.mean - $0.mean }
            #expect(turns.last! > 1.8 * turns.first!)
            #expect(stars.first!.shown < 0.05 && stars.last!.shown < 0.05 && stars[200].shown == 1)
        }
    }

    @Test func theClockStartsOverWithoutAJump() {
        for number in 0..<22 {
            let before = HoleSwarm.Star(number, of: 22, at: BlackHoleWorld.phasePeriod - 1e-6), after = HoleSwarm.Star(number, of: 22, at: 0)
            // A star that begins its life just there is dark.
            guard before.shown > 0.01 || after.shown > 0.01 else { continue }
            #expect(simd_distance(before.place(0), after.place(0)) < 0.01)
        }
    }

    @Test func everyPieceReachesTheShader() {
        let half = SIMD2(10.5 * HoleSky.width, 10.5 * HoleSky.height)
        var most = 0, longest = 0
        for size in [148.0, 260, 340] {
            for step in 0..<400 {
                let clock = Double(step) * BlackHoleWorld.phasePeriod / 400
                let pieces = HoleSwarm.pieces(clock: clock, camera: camera, count: HoleSwarm.count(around: size), point: 21 / size, kelvin: 7000)
                #expect(pieces == HoleSwarm.pieces(clock: clock, camera: camera, count: HoleSwarm.count(around: size), point: 21 / size, kelvin: 7000))
                for piece in pieces {
                    for value in [piece.ends, piece.light, piece.place] {
                        #expect((0..<4).allSatisfy { value[$0].isFinite })
                    }
                    #expect(piece.light.x >= 0 && piece.light.x <= 4 && piece.light.z > 1500 && piece.light.z < 24_000)
                }
                let data = HoleSwarm.data(pieces, half: half), tiles = HoleSwarm.columns * HoleSwarm.rows
                #expect(data.count == tiles * HoleSwarm.places + pieces.count * 48)
                // A full tile would cut a thread off at its edge.
                for tile in 0..<tiles { most = max(most, data[tile * HoleSwarm.places..<(tile + 1) * HoleSwarm.places].filter { $0 > 0 }.count) }
                longest = max(longest, pieces.count)
            }
        }
        #expect(most < HoleSwarm.places && longest < HoleSwarm.most, "\(most) in a tile, \(longest) in all")
        print("most in a tile \(most), pieces \(longest)")
    }
}
