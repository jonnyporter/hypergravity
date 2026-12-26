import XCTest

@MainActor
final class DecisionsMacTests: XCTestCase {
    func testDecisionsHoldTheDisplayedQuestionAndNeverSendAnOldAnswer() async throws {
        let question = DecisionItem(
            sessionID: "s", title: "Question", project: "Test", why: "question",
            line: "Which?", questionID: "q", options: ["One", "Two"], allowCustom: false,
            canDecide: true, proof: .init(kind: "question", text: "Which?"), order: 1
        )
        let rule = DecisionItem(
            sessionID: "r", title: "Rule", project: "Test", why: "rule_step", line: "Ready",
            ruleID: "rule", stepRunID: "step", payloadSHA256: "abc", effect: "local_copy",
            canDecide: true, proof: .init(kind: "rule_step", text: "Test"),
            actions: [.init(name: "allow", title: "Allow")], order: 2
        )
        var sent: [DecisionDispatchTarget] = []
        let model = DecisionsModel(
            fetch: { DecisionsResponse(items: [question, rule]) },
            send: { sent.append($0) }, review: { _ in XCTFail() }, authenticate: { false }
        )
        await model.refresh()
        model.reply("One", on: question)
        XCTAssertFalse(model.busy)
        try await Task.sleep(for: ApprovalGuard.delay + .milliseconds(100))
        model.reply("Another", on: question, custom: true)
        XCTAssertFalse(model.busy)
        model.reply("Two", on: question)
        model.reply("One", on: question)
        try await Task.sleep(for: ApprovalGuard.delay + .milliseconds(100))
        XCTAssertEqual(sent, [.question(questionID: "q", answer: "Two")])
        XCTAssertEqual(model.queue.current, rule)
        model.reply("One", on: question)
        model.choose("allow", on: rule)
        while model.busy { await Task.yield() }
        XCTAssertEqual(sent.last, .ruleStepDecide(ruleID: "rule", stepRunID: "step", decision: "allow", payloadSHA256: "abc"))
        XCTAssertTrue(model.queue.isEmpty)
    }

    func testFailedReloadKeepsOldCardsDisabledEvenWithRemoteControls() async throws {
        let first = DecisionItem(sessionID: "s", why: "question", questionID: "q", options: ["First"], canDecide: true)
        let second = DecisionItem(sessionID: "t", why: "question", questionID: "q2", options: ["Second"], canDecide: true)
        var online = true
        let model = DecisionsModel(fetch: {
            guard online else { throw APIError.notConfigured }
            return DecisionsResponse(items: [first, second])
        }, send: { _ in XCTFail() }, review: { _ in XCTFail() }, authenticate: { false })
        await model.refresh()
        online = false
        await model.refresh()
        model.move()
        try await Task.sleep(for: ApprovalGuard.delay + .milliseconds(100))
        XCTAssertNotNil(model.problem)
        XCTAssertFalse(model.ready)
        XCTAssertEqual(model.queue.current, first)
        model.reply("First", on: first)
        XCTAssertFalse(model.busy)
    }

    func testChangedDecisionRefreshesBeforeAnotherAttempt() async throws {
        let item = DecisionItem(
            sessionID: "s", title: "Run", project: "Test", why: "approval", line: "ls",
            asks: .init(kind: "approval", id: "a", atStake: true, fitsBanner: false),
            canDecide: false, proof: .init(kind: "command", text: "ls"),
            actions: [.init(name: "review", title: "Review")], order: 0
        )
        var opened: DecisionReviewTarget?
        var waiting = true
        let model = DecisionsModel(
            fetch: { DecisionsResponse(items: waiting ? [item] : []) },
            send: { target in
                guard case let .sessionLater(id, date) = target else { return XCTFail() }
                XCTAssertEqual(id, "s")
                XCTAssertGreaterThan(try XCTUnwrap(ISO8601DateFormatter().date(from: date)), Date())
                waiting = false
                throw APIError.serverError(statusCode: 409, message: "")
            }, review: { opened = $0 }, authenticate: { false }
        )
        await model.refresh()
        try await Task.sleep(for: ApprovalGuard.delay + .milliseconds(100))
        model.choose("allow", on: item)
        XCTAssertEqual(opened, .sessionApproval(sessionID: "s", asksID: "a", requiresFaceID: true))
        model.choose("later", on: item)
        while model.busy { await Task.yield() }
        XCTAssertTrue(model.queue.isEmpty)
        XCTAssertEqual(model.problem, Copy.Decisions.staleError)
    }
}
