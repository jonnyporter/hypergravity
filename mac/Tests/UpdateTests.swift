import UpdateKit
import XCTest

@MainActor
final class UpdateTests: XCTestCase {
    func testAutomaticCheckOnceADayAndOff() {
        var state = UpdateState()
        let now = Date()
        XCTAssertTrue(MacUpdates.due(state, at: now))
        state.lastAttempt = now
        XCTAssertFalse(MacUpdates.due(state, at: now.addingTimeInterval(86399)))
        XCTAssertTrue(MacUpdates.due(state, at: now.addingTimeInterval(86400)))
        state.automatic = false
        XCTAssertFalse(MacUpdates.due(state, at: .distantFuture))
    }

    func testHelperCanRefuseTwiceButCannotAnswerForAnotherBuildOrProcess() async throws {
        var attempts = 0
        var accepted = false
        try await MacUpdates.prove(build: "20") {
            attempts += 1
            if attempts == 1 { throw URLError(.cannotConnectToHost) }
            if attempts == 2 { throw URLError(.timedOut) }
            return (12, UpdateActivity(busy: false, pid: 12, build: "20"))
        } report: { pid, build in
            XCTAssertEqual(pid, 12)
            XCTAssertEqual(build, "20")
            accepted = true
        } committed: { accepted }
        XCTAssertEqual(attempts, 3)
        XCTAssertTrue(accepted)

        for (pid, build) in [(13, "20"), (12, "21")] {
            do {
                try await MacUpdates.prove(build: "20") {
                    (12, UpdateActivity(busy: false, pid: pid_t(pid), build: build))
                } report: { _, _ in XCTFail() } committed: { XCTFail(); return true }
                XCTFail()
            } catch { XCTAssertEqual(error as? UpdateFault, .startup) }
        }
    }

    func testChecksAndNetworkProblemsStayInSettings() {
        XCTAssertFalse(UpdatePhase.readOnly.canReview)
        XCTAssertFalse(UpdatePhase.move.canReview)
        XCTAssertTrue(UpdatePhase.problem("Unavailable").canReview)
        XCTAssertNil(UpdatePhase.checking.sidebar)
        XCTAssertNil(UpdatePhase.problem("Unavailable").sidebar)
        XCTAssertNotNil(UpdatePhase.checking.line)
        XCTAssertEqual(UpdatePhase.waiting.sidebar, Copy.Updates.waiting)
        XCTAssertEqual(UpdatePhase.downloading(10).sidebar, Copy.Updates.downloading("10"))
    }

    func testCheckAgainUntilIdleAndDoNotStartAfterStop() async throws {
        var checks = 0, pauses = 0
        let pid = try await MacUpdates.whenIdle(force: false) {
            checks += 1
            return UpdateActivity(busy: checks <= 2, pid: pid_t(checks + 10), build: "1")
        } waiting: { pauses += 1 }
        XCTAssertEqual(pid, 13)
        XCTAssertEqual(pauses, 2)
        let now = try await MacUpdates.whenIdle(force: true) {
            UpdateActivity(busy: true, pid: 18, build: "1")
        } waiting: { XCTFail() }
        XCTAssertEqual(now, 18)
        do {
            _ = try await MacUpdates.whenIdle(force: false) {
                UpdateActivity(busy: true, pid: 19, build: "1")
            } waiting: { throw CancellationError() }
            XCTFail()
        } catch is CancellationError {}
    }

    func testBrowserUpdatesStartOnceOnTheUnsignedLaunchPath() async throws {
        let name = UUID().uuidString
        let prefs = try XCTUnwrap(UserDefaults(suiteName: name))
        defer { prefs.removePersistentDomain(forName: name) }
        prefs.set(true, forKey: "disableDesktopChecks")
        let updates = MacUpdates()
        defer { updates.stop() }
        updates.startBrowserChecks(prefs: prefs)
        let checker = try XCTUnwrap(updates.browser)
        updates.startBrowserChecks(prefs: prefs)
        await Task.yield()
        XCTAssertTrue(checker === updates.browser)
        XCTAssertFalse(checker.automatic)
        XCTAssertFalse(checker.checking)
        XCTAssertNil(checker.lastCheck)
    }

    func testHandBuiltCopyAndStopping() async {
        let updates = MacUpdates()
        XCTAssertEqual(updates.line, Copy.Updates.manual)
        updates.check(manual: true)
        XCTAssertFalse(updates.working)
        XCTAssertTrue(UpdatePhase.downloading(75).stoppable)
        XCTAssertTrue(UpdatePhase.waiting.stoppable)
        XCTAssertFalse(UpdatePhase.verifying.stoppable)
        XCTAssertFalse(UpdatePhase.restarting.stoppable)
    }

    func testNewsOnlyNeedsDone() {
        let news = Copy.Updates.newsPrompt("2.2", notes: ["A change"])
        XCTAssertTrue(news.isNotice)
        XCTAssertEqual(news.facts.action, Copy.Updates.done)
        XCTAssertEqual(news.facts.facts, ["A change"])
        news.closeNotice()
        XCTAssertTrue(news.finished)
        XCTAssertNil(news.choice)
        let decision = SurePrompt(Copy.Updates.connection)
        decision.closeNotice()
        XCTAssertFalse(decision.finished)
    }

    func testApplicationsDistinguishesExistingCopies() {
        XCTAssertEqual(Copy.Updates.install(.install, location: "/Applications/Hypergravity.app").action, Copy.Updates.move)
        let ready = Copy.Updates.install(.open(UpdateVersion("2.4", "20")), location: "/Applications/Hypergravity.app")
        XCTAssertTrue(ready.title.contains("2.4"))
        XCTAssertEqual(ready.action, Copy.Updates.openCopy)
        XCTAssertEqual(Copy.Updates.install(.older, location: "/Applications/Hypergravity.app").action, Copy.Updates.done)
        XCTAssertEqual(Copy.Updates.install(.foreign, location: "/Applications/Hypergravity.app").action, Copy.Updates.done)
    }

    func testReviewNeedsAnArmedChoiceAndShowsBothBuilds() async {
        let a = UpdateVersion("2.1", "20"), b = UpdateVersion("2.1", "21")
        let release = UpdateRelease(version: "2.1", build: "21", macos: "14", arch: ["arm64"],
                                    url: "https://example.invalid/a", size: 150000, sha256: "",
                                    notes: ["en": ["First change", "Second change"]], important: false)
        let facts = Copy.Updates.prompt(from: a, to: b, release: release, busy: true)
        XCTAssertTrue(facts.title.contains("20") && facts.title.contains("21"))
        XCTAssertTrue(facts.facts.contains("First change"))
        XCTAssertTrue(facts.undo.contains("14"))
        let prompt = SurePrompt(facts)
        prompt.alternatives = [Copy.Updates.now, Copy.Updates.skip]
        prompt.choose(Copy.Updates.now)
        XCTAssertFalse(prompt.finished)
        await prompt.arm()
        prompt.choose("unlisted")
        XCTAssertFalse(prompt.finished)
        prompt.choose(Copy.Updates.skip)
        XCTAssertTrue(prompt.finished)
        XCTAssertEqual(prompt.choice, Copy.Updates.skip)
        prompt.choose(Copy.Updates.now)
        XCTAssertEqual(prompt.choice, Copy.Updates.skip)
        let back = Copy.Updates.prompt(from: b, to: a, release: nil, busy: false)
        XCTAssertTrue(back.facts.isEmpty)
        XCTAssertNotEqual(facts.action, back.action)
    }
}
