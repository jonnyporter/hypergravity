import XCTest

@MainActor
final class GlanceLinkTests: XCTestCase {
    func testLinkedPromptResetsAutomaticPermissionsAndLeavesAnUnsentDraft() {
        let window = WindowModel()
        window.new.approvesAll = true
        window.new.mode = .auto
        window.new.pictures = ["old"]
        window.startVoice.state.attachedClip = AudioPayload(id: "old", rawData: Data([1]), durationSeconds: 1)
        window.fill(PreparedPrompt(project: "notes", prompt: "read this", from: "Mail", paths: ["/work/notes"]))
        XCTAssertEqual(window.place, .start)
        XCTAssertEqual(window.new.folder, "/work/notes")
        XCTAssertEqual(window.new.text, "read this")
        XCTAssertTrue(window.new.pictures.isEmpty)
        XCTAssertNil(window.startVoice.state.attachedClip)
        XCTAssertEqual(window.new.sandbox, .workspace)
        XCTAssertEqual(window.new.mode, .agent)
        XCTAssertFalse(window.new.approvesAll)
        XCTAssertFalse(window.isStarting)
        XCTAssertEqual(window.preparedSource, GlanceCopy.linkSource("Mail"))
        window.new.text = ""
        XCTAssertNil(window.preparedSource)
    }

    func testQuestionAndRuleShortcutsUseTheirOwnRequests() throws {
        let question = DecisionItem(sessionID: "s", why: "question", line: "Which?", questionID: "q",
                                    options: ["Old", "New"], allowCustom: false, canDecide: true)
        XCTAssertNil(ShortcutAnswer(question, answer: "Other", approval: nil))
        XCTAssertEqual(ShortcutAnswer(question, answer: "Old", approval: nil)?.target, .question(questionID: "q", answer: "Old"))
        let rule = DecisionItem(sessionID: "s", why: "rule_step", ruleID: "r", stepRunID: "p",
                                payloadSHA256: "abc", effect: "local_copy", canDecide: true,
                                proof: .init(kind: "rule_step", text: "Read notes"),
                                actions: [.init(name: "allow", title: "Allow")])
        XCTAssertEqual(ShortcutAnswer(rule, answer: "allow", approval: nil)?.target,
                       .ruleStepDecide(ruleID: "r", stepRunID: "p", decision: "allow", payloadSHA256: "abc"))
        XCTAssertNil(ShortcutAnswer(rule, answer: "always_allow", approval: nil))
    }

    func testOnlyMatchingSandboxedCommandCanBeApproved() throws {
        let item = DecisionItem(sessionID: "s", title: "Tests", why: "approval",
                                asks: .init(kind: "approval", id: "a", atStake: false, fitsBanner: true),
                                toolName: "run_command", sandboxed: true, canDecide: true,
                                proof: .init(kind: "command", text: "ls"),
                                actions: [.init(name: "allow", title: "Allow")])
        func approval(_ id: String, sandboxed: Bool) throws -> ApprovalRequest {
            let data = try JSONSerialization.data(withJSONObject: [
                "id": id, "session_id": "s", "tool_call_id": "call", "tool_name": "run_command",
                "summary": "", "arguments_json": "{}", "command": "ls", "sandboxed": sandboxed, "created_at": ""
            ])
            return try JSONDecoder().decode(ApprovalRequest.self, from: data)
        }
        XCTAssertNil(try ShortcutAnswer(item, answer: "allow", approval: approval("a", sandboxed: false)))
        XCTAssertNil(try ShortcutAnswer(item, answer: "allow", approval: approval("b", sandboxed: true)))
        let result = try XCTUnwrap(ShortcutAnswer(item, answer: "allow", approval: approval("a", sandboxed: true)))
        XCTAssertTrue(result.prompt.contains("\nls\n"))
        XCTAssertEqual(result.target, .sessionDo(sessionID: "s", action: "allow", why: "approval", asksID: "a"))
    }
}
