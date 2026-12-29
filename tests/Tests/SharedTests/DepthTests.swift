import SwiftUI
import Testing
@testable import Shared

struct DepthTests {
    @Test func theClockDoesNotScheduleAnyIdleFrames() {
        let start = Date(timeIntervalSinceReferenceDate: 0)
        let idle = Depth.schedule(Depth.pace(.init()))
        #expect(idle.entries(from: start, mode: .normal).first(where: { _ in true }) == nil)
        let work = Depth.schedule(Depth.pace(.init(isWorking: true)))
        let frames = work.entries(from: start, mode: .normal).prefix(31).map { $0.timeIntervalSince(start) }
        #expect(abs((frames.last ?? 0) - 1) < 0.00001)
    }

    @Test func noGracePeriodAtRest() {
        #expect(Depth.pace(.init()) == .still)
        #expect(Depth.pace(.init(isWorking: true)).perSecond == 30)
        #expect(Depth.pace(.init(isWorking: true, isTouched: true)).minimumInterval == 1.0 / 60)
        #expect(Depth.pace(.init(isTouched: true, isAsleep: true)) == .touched)
    }

    @Test func noGestureCanWakeAnInvisibleOrRestrictedView() {
        let stops: [BlackHolePace.Situation] = [
            .init(size: BlackHolePace.smallest - 1), .init(isSeen: false), .init(isInFront: false),
            .init(reducesMotion: true), .init(savesPower: true), .init(isHot: true)
        ]
        for var now in stops {
            now.isWorking = true
            #expect(Depth.pace(now) == .still)
            now.isTouched = true
            #expect(Depth.pace(now) == .still)
        }
    }
}
