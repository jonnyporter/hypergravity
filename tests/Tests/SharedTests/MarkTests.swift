import SwiftUI
import Testing
@testable import Shared

struct MarkTests {
    @Test func largeSpinnersKeepASmallHotCore() {
        for (size, diameter) in [(12, 3.5), (18, 5), (24, 6), (40, 7), (60, 8), (100, 8)] {
            #expect(MarkOrbit.diameter(at: CGFloat(size)) == CGFloat(diameter))
        }
    }

    @Test func theOrbitComesAcrossTheFrontAndDisappearsBehindTheBody() {
        let front = MarkOrbit(seconds: 0)
        let right = MarkOrbit(seconds: 0.75)
        let back = MarkOrbit(seconds: 1.5)
        let left = MarkOrbit(seconds: 2.25)
        #expect(front.isNear && !back.isNear)
        #expect(front.y > 0 && back.y < 0)
        #expect(right.x > 0 && left.x < 0)
        #expect(front.scale > back.scale && front.opacity > back.opacity)
        #expect(abs(front.scale - 26.0 / 21) < 1e-6)
        #expect(abs(back.scale - 26.0 / 31) < 1e-6)
        #expect(left.shift > front.shift && right.shift < front.shift)
        for frame in 0..<90 {
            let point = MarkOrbit(seconds: Double(frame) / 30)
            #expect((0..<0.06).contains(point.opacity))
            #expect(abs(point.x) <= 1.01)
        }
    }
}
