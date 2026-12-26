import XCTest

@MainActor
final class NightModelTests: XCTestCase {
    func testPauseAndMinimalSuggestionEvents() throws {
        let pause = Data(#"{"type":"night_updated","shift":{"id":"s","state":"paused"}}"#.utf8)
        let offer = Data(#"{"type":"rule_offer_updated","id":"a","status":"pending"}"#.utf8)
        let decoder = JSONDecoder()
        guard case let .nightUpdated(shift) = try decoder.decode(GlobalEvent.self, from: pause) else {
            return XCTFail("Missing pause")
        }
        XCTAssertEqual(shift?.state, .paused)
        XCTAssertEqual(try decoder.decode(GlobalEvent.self, from: offer), .ruleOfferUpdated(nil, id: "a", status: "pending"))
    }

    func testNightPowerChangesAndPause() {
        var pluggedIn = false
        let awake = KeepAwake(onAC: { pluggedIn })
        var night = NightOverviewResponse(shift: .init(id: "a", state: .running), nightKeepAwake: true)
        awake.update(true, night: night)
        XCTAssertFalse(awake.isHeld)
        pluggedIn = true
        awake.powerChanged()
        XCTAssertTrue(awake.isHeld)
        pluggedIn = false
        awake.powerChanged()
        XCTAssertFalse(awake.isHeld)
        pluggedIn = true
        awake.update(false, night: night)
        XCTAssertTrue(awake.isHeld)
        night.shift?.state = .paused
        awake.update(false, night: night)
        XCTAssertFalse(awake.isHeld)
    }

    func testMorningReviewReturnsToNightAndNeverTakesSimilarCommands() {
        let window = WindowModel()
        window.showRules(tab: .night)
        window.showDecisions(sessionIDs: ["a", "b"])
        XCTAssertEqual(window.place, .decisions(["a", "b"]))
        window.closeDecisions()
        XCTAssertEqual(window.place, .rules)
        XCTAssertEqual(window.rulesTab, .night)
        XCTAssertTrue(WindowModel.isTonight("/tonight fix the test"))
        XCTAssertFalse(WindowModel.isTonight("/tonightly fix the test"))
    }
    func testHelperSectionsAndDeniedAlwaysAllow() throws {
        let json = """
        {"waiting":{"for_you_seconds":20,"top_blocker":{"project":"/a","command":"test","can_always_allow":false}},
         "caught":{"checks":[{"check_name":"build","failures":2}],"guards":[{"line":"Stopped"}]},
         "rework":{"agents":[{"agent_id":"codex","needed_fixes":1}]},"spend":{"agents":[{"agent_id":"local"}]}}
        """
        let report = try JSONDecoder().decode(WeekReportResponse.self, from: Data(json.utf8))
        XCTAssertEqual(report.waiting.topInsight?.canAlwaysAllow, false)
        XCTAssertEqual(report.waiting.sessionsWaitedSeconds, 20)
        XCTAssertEqual(report.caughtByChecks.first?.failures, 2)
        XCTAssertEqual(report.guardLines, ["Stopped"])
        XCTAssertEqual(report.reworkByAgent.first?.followUpFixes, 1)
        XCTAssertEqual(report.spent.first?.agentID, "local")
    }
}
