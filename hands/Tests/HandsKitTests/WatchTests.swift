import CoreGraphics
import Testing
@testable import HandsKit

/// The person has app 1 in front, with window 10. An agent works in app 2, in window 20 at the left and its sheet 21.
@Suite struct WatchTests {
    let senses = FakeSenses()
    let heard = Heard<Watch.Event>()
    let back = Heard<pid_t>()
    let watch: Watch

    init() {
        let heard = heard, back = back
        senses.set {
            $0.front = 1
            $0.windows = [
                ScreenWindow(id: 10, pid: 1, level: 0, frame: CGRect(x: 500, y: 0, width: 400, height: 400)),
                ScreenWindow(id: 21, pid: 2, level: 0, frame: CGRect(x: 100, y: 100, width: 100, height: 100)),
                ScreenWindow(id: 20, pid: 2, level: 0, frame: CGRect(x: 0, y: 0, width: 600, height: 400)),
            ]
        }
        watch = Watch(senses: senses, focused: { $0 == 2 ? 20 : 10 }, bringBack: { back.add($0) }, tell: { heard.add($0) })
        watch.begin("a")
        watch.work(at: Watch.Place(session: "a", app: "two", pid: 2, window: 1, ids: [20, 21]), isTimed: false)
    }

    private func press(_ change: (inout FakeSenses.Facts) -> Void = { _ in }, at now: Double = 0) {
        senses.set { $0.keys += 1; change(&$0) }
        watch.look(at: now)
    }

    private func click(_ x: CGFloat, _ y: CGFloat) {
        senses.set { $0.clicks += 1; $0.pointer = CGPoint(x: x, y: y) }
        watch.look(at: 0)
    }

    @Test func leavesThePersonAloneInTheirOwnWindow() throws {
        press()
        click(550, 50)
        #expect(heard.all.isEmpty)
        try watch.check("a")
    }

    @Test(arguments: [(50.0, 50.0), (150, 150)]) func stopsWhenThePersonClicksIntoTheWindow(x: Double, y: Double) {
        click(x, y)
        click(x, y)
        #expect(heard.all == [.person(session: "a", app: "two", window: 1)])
        #expect(throws: Trouble(.person, "The person works in this window.")) { try watch.check("a") }
    }

    @Test func stopsWhenThePersonTypesIntoTheWindow() {
        senses.set { $0.sinceClick = 0.1; $0.front = 2 }
        watch.look(at: 0)
        press(at: 1)
        #expect(heard.all == [.person(session: "a", app: "two", window: 1)])
    }

    @Test func aKeyThatLandedThereByMistakeStopsNothing() throws {
        press { $0.front = 2 }
        #expect(heard.all == [.cameToFront(app: "two")])
        try watch.check("a")
    }

    @Test func goesOnWhenThePersonSaysSo() throws {
        click(50, 50)
        watch.goOn("a")
        try watch.check("a")
        // What they did before does not count again.
        watch.look(at: 1)
        try watch.check("a")
        click(50, 50)
        #expect(heard.all.count == 2)
    }

    @Test func onlyTheSessionInThisWindowStops() throws {
        watch.begin("b")
        watch.work(at: Watch.Place(session: "b", app: "one", pid: 1, window: 1, ids: [11]), isTimed: false)
        click(50, 50)
        try watch.check("b")
        #expect(throws: Trouble.self) { try watch.check("a") }
    }

    // MARK: Escape

    private func escape(at now: Double) {
        press({ $0.isEscapeDown = true }, at: now)
        senses.set { $0.isEscapeDown = false }
        watch.look(at: now + 0.05)
    }

    @Test func threeTimesEscapeStopsEverything() {
        watch.begin("b")
        watch.work(at: Watch.Place(session: "b", app: "one", pid: 1, window: 1, ids: [11]), isTimed: false)
        for time in [0, 0.3, 0.6] { escape(at: time) }
        #expect(heard.all == [.stopped(by: "escape", sessions: ["a", "b"])])
        for session in ["a", "b"] { #expect(throws: Trouble(.stopped, "The work was stopped.")) { try watch.check(session) } }
    }

    @Test func handOverHidesTheMarkButKeepsStop() {
        watch.rest("a", handOver: true)
        #expect(watch.places.isEmpty)
        #expect(throws: Trouble.self) { try watch.mustBeWatched("a") }
        for time in [0, 0.3, 0.6] { escape(at: time) }
        #expect(heard.all == [.stopped(by: "escape", sessions: ["a"])])
    }

    @Test(arguments: ["key", "menu"]) func stopWithoutAWindow(_ by: String) {
        watch.rest("a")
        watch.begin("b")
        watch.stop(nil, by: by)
        #expect(heard.all == [.stopped(by: by, sessions: ["b"])])
    }

    @Test func aStopOfAllIsLiftedForEachAlone() throws {
        watch.begin("b")
        watch.stop(nil, by: "menu")
        watch.goOn("a")
        try watch.check("a")
        #expect(throws: Trouble.self) { try watch.check("b") }
        // Ending the work and beginning again is no way around it.
        watch.rest("b")
        watch.begin("b")
        #expect(throws: Trouble.self) { try watch.check("b") }
    }

    @Test func nothingIsDoneWithoutWatch() throws {
        #expect(throws: Trouble(.unclear, "Say watch first.")) { try watch.mustBeWatched("b") }
        try watch.mustBeWatched("a")
        watch.rest("a")
        #expect(throws: Trouble.self) { try watch.mustBeWatched("a") }
        // A step that was still under way does not bring it back.
        watch.work(at: Watch.Place(session: "a", app: "two", pid: 2, window: 1, ids: [20]), isTimed: false)
        #expect(watch.places.isEmpty)
    }

    @Test func thePersonAtTheWindowStaysThereWhenTheWorkEnds() {
        click(50, 50)
        watch.rest("a")
        watch.begin("a")
        #expect(throws: Trouble(.person, "The person works in this window.")) { try watch.check("a") }
    }

    @Test func slowOrHeldEscapeDoesNothing() throws {
        for time in [0, 1.0, 2.0] { escape(at: time) }
        senses.set { $0.isEscapeDown = true }
        for time in [3, 3.1, 3.2, 3.3] { watch.look(at: time) }
        #expect(heard.all.isEmpty)
        try watch.check("a")
    }

    @Test func aPauseEndsAtOnceWhenItIsStopped() async {
        let watch = watch, start = ContinuousClock.now
        let work = Task.detached { try watch.pause(5_000, for: "a") }
        try? await Task.sleep(for: .milliseconds(60))
        watch.stop(nil, by: "menu")
        await #expect(throws: Trouble.self) { try await work.value }
        #expect(ContinuousClock.now - start < .milliseconds(500))
    }

    @Test func oneSessionCanBeStoppedAlone() throws {
        watch.stop("b", by: "helper")
        try watch.check("a")
        #expect(throws: Trouble.self) { try watch.check("b") }
        watch.goOn("b")
        try watch.check("b")
    }

    // MARK: Lock

    @Test func aLockedMacRests() throws {
        senses.set { $0.isLocked = true }
        watch.look(at: 0)
        #expect(throws: Trouble(.locked, "The screen is locked.")) { try watch.check("a") }
        senses.set { $0.isLocked = false }
        watch.look(at: 1)
        #expect(heard.all == [.locked, .unlocked])
        try watch.check("a")
    }

    // MARK: The front

    @Test func anAppThatTakesTheFrontGivesItBack() {
        // Also while the person is typing.
        senses.set { $0.front = 2; $0.idle = 0.05 }
        watch.look(at: 10)
        watch.look(at: 10.03)
        #expect(back.all == [1])
        #expect(heard.all == [.cameToFront(app: "two")])
        #expect(watch.takenCount == 1)
        // And once more, when it does it again.
        senses.set { $0.front = 1 }
        watch.look(at: 11)
        senses.set { $0.front = 2 }
        watch.look(at: 12)
        #expect(back.all == [1, 1])
    }

    @Test func aPersonWhoGoesThereStaysThere() {
        senses.set { $0.isCommandDown = true }
        watch.look(at: 10)
        senses.set { $0.isCommandDown = false; $0.front = 2 }
        watch.look(at: 10.4)
        watch.look(at: 30)
        #expect(back.all.isEmpty)
    }

    @Test func aPersonWhoClicksThereStaysThere() {
        senses.set { $0.sinceClick = 0.1; $0.front = 2 }
        watch.look(at: 10)
        senses.set { $0.sinceClick = 50 }
        watch.look(at: 60)
        #expect(back.all.isEmpty)
    }

    @Test func workInTheAppInFrontLeavesItThere() {
        let watch = Watch(senses: senses, focused: { _ in nil }, bringBack: { [back] in back.add($0) }, tell: { _ in })
        senses.set { $0.front = 2 }
        watch.begin("a")
        watch.work(at: Watch.Place(session: "a", app: "two", pid: 2, window: 1, ids: [20]), isTimed: false)
        watch.look(at: 10)
        #expect(back.all.isEmpty)
    }

    /// It may be in front before anybody knows its process.
    @Test func anAppThatOpensInFrontGivesItBackToo() {
        watch.rest("a")
        watch.begin("a")
        watch.beginOpening()
        senses.set { $0.front = 3 }
        watch.look(at: 10)
        watch.work(at: Watch.Place(session: "a", app: "three", pid: 3, window: 0, ids: []), isTimed: false)
        watch.endOpening()
        watch.look(at: 10.1)
        #expect(back.all == [1])
        #expect(heard.all == [.cameToFront(app: "three")])
    }

    // MARK: Live work

    @Test func onlyTheShortcutUsesTheRealPointer() {
        var actions: [String] = []
        func point() {
            watch.way("a").point(legacy: { actions.append("real") }, live: { actions.append("drawn") })
        }
        point()
        #expect(actions.isEmpty && !watch.way("a").worksInFront)
        watch.begin("a", inFront: true)
        point()
        #expect(actions == ["real"] && watch.way("a").worksInFront)
        watch.begin("a", inFront: true, live: true)
        point()
        #expect(actions == ["real", "drawn"] && watch.way("a").worksInFront)
        watch.rest("a")
        point()
        #expect(actions.count == 2 && watch.way("a") == .background)
    }

    @Test func theMouseAndOtherWindowsAreFreeWhileLive() throws {
        watch.begin("a", live: true)
        press()
        click(550, 50)
        senses.set { $0.front = 2 }
        for n in 1...10 { move(to: CGFloat(n * 70), at: Double(n)) }
        #expect(back.all.isEmpty && heard.all.isEmpty)
        try watch.check("a")
        escape(at: 11)
        try watch.check("a")
        escape(at: 11.4)
        escape(at: 11.8)
        #expect(heard.all == [.stopped(by: "escape", sessions: ["a"])])
        #expect(throws: Trouble.self) { try watch.check("a") }
    }

    @Test func theStepWaitsForTheLastKeyInThisWindow() throws {
        watch.begin("a", live: true)
        senses.set { $0.front = 2 }
        click(150, 150)
        #expect(throws: Trouble.self) { try watch.check("a") }
        press(at: 0.3)
        press(at: 0.6)
        watch.look(at: 0.92)
        #expect(throws: Trouble(.person, "The person works in this window.")) { try watch.check("a") }
        #expect(heard.all == [.person(session: "a", app: "two", window: 1)])
        watch.look(at: 1.1)
        try watch.check("a")
        #expect(back.all.isEmpty)
    }

    @Test func theFirstLiveStepAlsoWaitsForTyping() {
        watch.begin("a", live: true)
        senses.set { $0.front = 2; $0.idle = 0.1 }
        watch.work(at: Watch.Place(session: "a", app: "two", pid: 2, window: 1, ids: [20]), isTimed: false)
        #expect(throws: Trouble(.person, "The person works in this window.")) { try watch.check("a") }
    }

    @Test func typingInANonActivatingPanelDoesNotInterruptTheFrontApp() throws {
        watch.begin("a", live: true)
        senses.set { $0.front = 2; $0.focusedApp = 99; $0.idle = 0.05 }
        watch.work(at: Watch.Place(session: "a", app: "two", pid: 2, window: 1, ids: [20]), isTimed: false)
        try watch.check("a")
        try watch.checkLive("a")
        press(at: 0.2)
        #expect(heard.all.isEmpty)
        try watch.check("a")
        // Once focus returns to the target app, typing still pauses work there.
        senses.set { $0.focusedApp = 2 }
        press(at: 0.4)
        #expect(heard.all == [.person(session: "a", app: "two", window: 1)])
    }

    @Test func aClickBetweenTicksAlsoStopsALivePress() throws {
        watch.begin("a", live: true)
        try watch.checkLive("a")
        senses.set { $0.sinceClick = 0.01; $0.idle = 0.01; $0.pointer = CGPoint(x: 120, y: 150) }
        #expect(throws: Trouble(.person, "The person works in this window.")) { try watch.checkLive("a") }
        senses.set { $0.pointer = CGPoint(x: 610, y: 150) }
        try watch.checkLive("a")
        senses.set { $0.isLocked = true }
        #expect(throws: Trouble(.locked, "The screen is locked.")) { try watch.checkLive("a") }
        senses.set { $0.isLocked = false }
        watch.begin("a", live: true, idle: true)
        #expect(throws: Trouble.self) { try watch.checkLive("a") }
    }

    @Test func escapeWorksBetweenTasksWithoutATimer() throws {
        watch.begin("a", isTimed: true, live: true)
        #expect(!watch.isIdle)
        watch.begin("a", isTimed: true, live: true, idle: true)
        #expect(watch.isIdle && watch.places.isEmpty)
        #expect(throws: Trouble.self) { try watch.mustBeWatched("a") }
        for time in [0, 0.3, 0.6] { watch.escapeWhileIdle(at: time) }
        #expect(heard.all == [.stopped(by: "escape", sessions: ["a"])])
        watch.goOn("a")
        watch.stop(nil, by: "key")
        #expect(heard.all.last == .stopped(by: "key", sessions: ["a"]))
        watch.rest("a")
        #expect(watch.isIdle)
    }

    // MARK: Taking over the Mac

    private func takeOver() {
        watch.begin("a", inFront: true)
        for now in [0, 0.5] { watch.look(at: now) }
    }
    private func move(to x: CGFloat, at now: Double, isPerson: Bool = true) {
        senses.set { if isPerson { $0.moves += 1 }; $0.pointer = CGPoint(x: x, y: 0) }
        watch.look(at: now)
    }

    @Test func theMouseGivesTheMacBack() {
        takeOver()
        // The hands move it too, and that is no person.
        move(to: 400, at: 1, isPerson: false)
        // A bump against the table is none either.
        move(to: 404, at: 1.1)
        move(to: 400, at: 1.2)
        #expect(heard.all.isEmpty)
        move(to: 430, at: 1.3)
        move(to: 460, at: 1.4)
        #expect(heard.all == [.person(session: "a", app: "two", window: 1)])
        #expect(throws: Trouble(.person, "The person works in this window.")) { try watch.check("a") }
        // The way back from the button does not take it away again.
        watch.goOn("a")
        for step in 1...5 { move(to: 460 + CGFloat(step) * 50, at: 1.5 + Double(step) / 10) }
        #expect(heard.all.count == 1)
        watch.look(at: 2.5)
        for step in 1...3 { move(to: 710 - CGFloat(step) * 20, at: 2.5 + Double(step) / 10) }
        #expect(heard.all.count == 2)
    }

    @Test func aHandThatNeverRestsGetsItToo() {
        watch.begin("a", inFront: true)
        for step in 0...20 { move(to: CGFloat(step) * 30, at: Double(step) / 10) }
        #expect(heard.all.isEmpty)
        for step in 21...30 { move(to: CGFloat(step) * 30, at: Double(step) / 10) }
        #expect(heard.all == [.person(session: "a", app: "two", window: 1)])
    }

    @Test func soDoesAKeyInAnyWindow() {
        takeOver()
        press()
        #expect(heard.all == [.person(session: "a", app: "two", window: 1)])
    }

    @Test func oneEscapeEndsIt() {
        takeOver()
        press({ $0.isEscapeDown = true })
        #expect(heard.all == [.stopped(by: "escape", sessions: ["a"])])
    }

    @Test func itsAppStaysInFront() {
        takeOver()
        senses.set { $0.front = 2 }
        watch.look(at: 5)
        #expect(back.all.isEmpty && heard.all.isEmpty)
        // Once it works behind the person again, it does not.
        watch.begin("a")
        senses.set { $0.front = 1 }
        watch.look(at: 6)
        senses.set { $0.front = 2 }
        watch.look(at: 7)
        #expect(back.all == [1])
    }
}

extension WatchTests {
    @Test func aReadyControlDoesNotWaitOrIgnoreAStop() throws {
        var reads = 0
        let ready = try watch.wait(upTo: 20, for: "a") { reads += 1; return true }
        #expect(ready && reads == 1)
        #expect(try !watch.wait(upTo: 0, for: "a") { false })
        watch.stop("a", by: "escape")
        #expect(throws: Trouble.self) { try watch.wait(upTo: 20, for: "a") { true } }
    }

    @Test(arguments: [false, true]) func aChangeWhileWaitingCanStillTakeTheMacBack(ready: Bool) throws {
        #expect(throws: Trouble.self) {
            try watch.wait(upTo: 40, for: "a") {
                senses.set { $0.isLocked = true }
                return ready
            }
        }
    }

    @Test func longAndShortPointerMovesHaveTimeForAStop() {
        for way in [CGFloat(10), 400, 1_600] {
            let steps = Desk.pointerSteps(way)
            #expect(steps >= 3)
            #expect(Desk.pointerPause * (steps - 1) <= 20)
        }
    }
}
