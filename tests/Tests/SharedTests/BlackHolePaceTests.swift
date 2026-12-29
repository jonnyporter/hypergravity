import CoreGraphics
import Foundation
import Testing
@testable import Shared

/// How many pictures a second a black hole draws, and that a finger is noticed.
@MainActor
struct BlackHolePaceTests {
    private func pace(_ change: (inout BlackHolePace.Situation) -> Void = { _ in }) -> Double {
        var now = BlackHolePace.Situation()
        change(&now)
        return BlackHolePace.fitting(now).perSecond
    }

    @Test func whereNobodyCanSeeItNothingIsDrawn() {
        #expect(pace { $0.isSeen = false } == 0)
        #expect(pace { $0.isSeen = false; $0.isWorking = true; $0.isTouched = true } == 0)
    }

    @Test func itMovesSlowlyWhileNothingHappensAndStandsStillAfterAWhile() {
        #expect(pace() == 12)
        #expect(pace { $0.isInFront = false } == 0)
        #expect(pace { $0.isAsleep = true } == 0)
        #expect(pace { $0.isAsleep = true; $0.isTouched = true } == 60)
    }

    @Test func onlyTouchRunsAtTheDisplayRate() {
        #expect(pace { $0.isWorking = true } == 12)
        #expect(pace { $0.isWorking = true; $0.isInFront = false } == 0)
        #expect(pace { $0.isTouched = true } == 60)
        #expect(pace { $0.isTouched = true; $0.isHot = true } == 0)
    }

    @Test func tenSecondsOfWorkAtSixtyAndAtOneHundredTwentyHertz() {
        func frames(_ situation: BlackHolePace.Situation, hz: Int) -> Int {
            let pace = BlackHolePace.fitting(situation)
            guard pace != .still else { return 0 }
            let stride = max(1, Int(((pace.minimumInterval ?? 0) * Double(hz)).rounded()))
            return (0..<(10 * hz)).count { $0.isMultiple(of: stride) }
        }
        for hz in [60, 120] {
            #expect(frames(.init(isWorking: true), hz: hz) == 120)
            #expect(frames(.init(isInFront: false, isTouched: true), hz: hz) == 0)
            #expect(frames(.init(isSeen: false, isWorking: true), hz: hz) == 0)
            #expect(frames(.init(isWorking: true, isTouched: true), hz: hz) == 10 * 60)
            #expect(frames(.init(isHot: true), hz: hz) == 0)
        }
        #expect(BlackHolePace.restsAfter == 30.0)
    }

    @Test func aSmallCopyNeverMoves() {
        #expect(pace { $0.size = 51 } == 0)
        #expect(pace { $0.size = 51; $0.isWorking = true; $0.isTouched = true } == 0)
        // The one on the iPhone's first screen is not a copy.
        #expect(pace { $0.size = 77 } == 12)
    }

    @Test func savingPowerAndLessMotionMakeItStandStill() {
        #expect(pace { $0.savesPower = true; $0.isWorking = true } == 0)
        #expect(pace { $0.savesPower = true; $0.isTouched = true } == 0)
        #expect(pace { $0.reducesMotion = true; $0.isWorking = true; $0.isTouched = true } == 0)
    }

    @Test func aFingerOnTheScreenIsNoticedWhenItComesAndGoes() async {
        let pull = ScreenPull()
        #expect(!pull.isBusy)
        pull.move(to: CGSize(width: 3, height: 40), pace: 200)
        #expect(pull.isBusy)
        pull.move(to: nil)
        #expect(!pull.isBusy)
        await pull.whileRefreshing { #expect(pull.isBusy) }
        #expect(!pull.isBusy)
    }

    @Test func aClockTicksOnTheFullSecondAndNotWhereNobodySeesIt() {
        let start = Date(timeIntervalSinceReferenceDate: 1000)
        let now = start.addingTimeInterval(7.4)
        let ticking = TickingSchedule(start: start, isPaused: false).entries(from: now, mode: .normal)
        #expect(ticking.prefix(3).map { $0.timeIntervalSince(start) } == [7, 8, 9])
        #expect(Array(TickingSchedule(start: start, isPaused: true).entries(from: now, mode: .normal)).count == 1)
    }
}
