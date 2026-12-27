import Foundation
import Testing
@testable import Shared

struct DiskFlowTests {
    private func model(_ doing: ModelNow.Doing?, read: Double? = nil, write: Double? = nil,
                       state: ModelNow.State = .loaded) -> ModelNow {
        ModelNow(modelID: "local", displayName: "Local", state: state, doing: doing,
                 readPerSecond: read, writePerSecond: write)
    }

    @Test func onlyTheCurrentPhaseCanTurnTheDiskWithItsRate() throws {
        #expect(model(nil, read: 80, write: 4).diskSpeed == nil)
        #expect(model(nil, read: 80, write: 4).diskState == nil)
        #expect(model(.reading, write: 4).diskSpeed == nil)
        #expect(model(.writing, read: 80).diskSpeed == nil)
        #expect(model(.preparing, read: 80, write: 4).diskSpeed == nil)
        #expect(model(.reading, read: 80, state: .loading).diskSpeed == nil)
        #expect(model(.reading).diskState == .thinking)
        #expect(model(.writing).diskState == .streaming)
        #expect(model(nil, state: .loading).diskState == .loading)
        let slow = try #require(model(.writing, read: 80, write: 4).diskSpeed)
        let fast = try #require(model(.reading, read: 80, write: 4).diskSpeed)
        let peak = try #require(model(.writing, write: 10_000).diskSpeed)
        #expect(0 < slow && slow < fast && fast < peak && peak < 8.5)
        for rate in [0, -1, Double.infinity, .nan] {
            #expect(model(.writing, write: rate).diskSpeed == nil)
        }
    }

    @MainActor @Test func loadIsUnknownOrFallsInAsFarAsReported() {
        #expect(Infall.fraction(nil) == nil)
        #expect(Infall.fraction(.nan) == nil)
        #expect(Infall.fraction(-1) == 0)
        #expect(Infall.fraction(0.72) == 0.72)
        #expect(Infall.fraction(4) == 1)
        var last = 0.5
        for i in 0...100 {
            let point = Infall.point(Double(i) / 100)
            let radius = hypot(point.x, point.y)
            #expect(radius < last)
            last = radius
        }
        #expect(abs(last - 0.182) < 0.00001)
    }

    @MainActor @Test func theStreamEndsAtTheShadowInBothFrames() {
        let tip = Infall.point(1)
        for size: CGFloat in [62, 104, 250, 300] {
            let span = Infall.loadingSpan(size)
            let expected = size < 110 ? (size - 14) * 2.598 / 14.3 : size * 2.598 / 21
            #expect(abs(span * hypot(tip.x, tip.y) - expected) < 1 / 3.0)
        }
    }
}
