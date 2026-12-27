import Foundation
import Testing
@testable import Shared

struct LiftTests {
    @Test func releaseStopsWithoutBouncingAndThePageStaysWithinTwoPercent() {
        let start = Date(timeIntervalSinceReferenceDate: 0)
        let event = Lift(start: start, from: 0, to: 1)
        #expect(event.value(at: start) == 0)
        #expect(event.value(at: start.addingTimeInterval(0.28)) == 1)
        #expect(event.value(at: start.addingTimeInterval(1)) == 1)
        var last = 0.0
        for ms in 0...280 {
            let level = event.value(at: start.addingTimeInterval(Double(ms) / 1000))
            #expect(level >= last && level <= 1)
            for extent in [CGFloat(44), 240, 1440] {
                let inset = Lift.retreat(extent, depth: level)
                #expect(2 * inset <= 0.02 * extent)
                #expect(hypot(inset, inset) < 2)
            }
            last = level
        }
        let now = start.addingTimeInterval(0.08)
        let release = Lift(start: now, from: event.value(at: now), to: 0)
        #expect(release.value(at: now) == event.value(at: now))
        #expect(release.value(at: now.addingTimeInterval(0.3)) == 0)
    }

    @MainActor @Test func dismissingTheLastQuestionRestoresOnlyItsWindow() {
        let first = NSObject(), second = NSObject()
        let page = ConfirmationPage(), other = ConfirmationPage()
        page.register(first)
        other.register(second)
        let one = UUID(), two = UUID()
        ConfirmationPage.find(first)?.show(one)
        page.show(two)
        page.close(one)
        #expect(page.behind)
        #expect(ConfirmationPage.find(second)?.behind == false)
        page.close(two)
        #expect(!page.behind)
        #expect(ConfirmationPage.find(nil) == nil)
    }
}
