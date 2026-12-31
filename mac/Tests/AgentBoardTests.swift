import SwiftUI
import XCTest

@MainActor
final class AgentBoardTests: XCTestCase {
    private func member(_ owner: Int, _ phase: String, team: String = "fares",
                        status: ToolCallStatus = .running, fields: [String: Any] = [:]) throws -> ToolCallItem {
        var args: [String: Any] = [
            "owner": owner, "team_id": team, "phase": phase, "team_size": 3, "agent": "Codex",
            "role": ["Implementation", "Tests", "Integration"][owner - 1], "model_name": "GPT-6.3-Astra",
            "provider": "codex", "effort": "max", "read_only": true
        ]
        args.merge(fields) { _, new in new }
        let data = try JSONSerialization.data(withJSONObject: args)
        return ToolCallItem(id: "\(team)-\(owner)", name: "helper", argumentsJSON: String(decoding: data, as: UTF8.self),
                            status: status, diffPreview: nil, output: nil)
    }

    private func entries(_ tools: [ToolCallItem]) -> [AgentsPanelView.Entry] {
        var message = ChatMessage(id: "reply", sessionID: "s", role: .assistant, content: "")
        message.toolCalls = tools
        return AgentsPanelView.collectCached(from: [message], parentAgentID: "codex", parentIsActive: true)
    }

    func testRepeatedModelsAreDistinctAndOnlyWorkingAgentsCount() throws {
        let team = entries(try [member(1, "Working"), member(2, "Waiting", fields: ["after": [1]]), member(3, "Ready")])
        XCTAssertEqual(team.map(\.title), ["Implementation", "Tests", "Integration"])
        XCTAssertEqual(team.map(\.activeCount), [1, 0, 0])
        XCTAssertEqual(team.map(\.model), Array(repeating: "GPT-6.3-Astra", count: 3))
        let checking = entries(try [member(1, "Cross-checking"), member(2, "Answering"), member(3, "Reviewed")])
        XCTAssertEqual(checking.map(\.activeCount), [1, 1, 0])
    }

    func testTeamGroupsOrderOwnersAndUpdateWithoutLosingTheLatestDecision() throws {
        let old = try member(1, "Reviewed", team: "old", status: .completed, fields: ["decision": "Reviews ready."])
        let second = try member(2, "Working", fields: ["after": [1]])
        let first = try member(1, "Ready", fields: ["contribution": "Fixed fares.", "files": ["fare.py"]])
        let before = TeamBoard.groups(entries([old, second, first]))
        XCTAssertEqual(before.map(\.id), ["fares", "old"])
        XCTAssertEqual(before.first?.members.map(\.evidence.owner), [1, 2])
        XCTAssertEqual(before.first?.members.first?.evidence.summary, "Fixed fares.")
        XCTAssertEqual(before.first?.size, 3)
        XCTAssertNil(before.first?.combined)
        let done = try member(2, "Reviewed", status: .completed, fields: ["decision": "Combined.", "combined": "review-id"])
        let after = TeamBoard.groups(entries([old, done, first]))
        XCTAssertEqual(after.first?.decision, "Combined.")
        XCTAssertEqual(after.first?.combined, "review-id")
        XCTAssertEqual(after.last?.decision, "Reviews ready.")
    }

    func testMessagesStayInServerOrderAcrossThreeOwnersAndPreserveIdenticalSends() throws {
        func note(_ seq: Int, _ from: Int, _ to: Int, _ text: String, challenge: Bool = false) -> [String: Any] {
            ["seq": seq, "from": from, "to": to, "text": text, "kind": challenge ? "challenge" : "note"]
        }
        let one = note(1, 2, 3, "Ready")
        let two = note(2, 1, 2, "Changed fare.py → try zero   and a fraction")
        let three = note(3, 2, 3, "Ready")
        let four = note(4, 3, 1, "The export rounds first.", challenge: true)
        let team = try [
            member(1, "Answering", fields: ["messages": [two, four], "exchange": ["ignore older display text"]]),
            member(2, "Reviewed", fields: ["messages": [one, two, three]]),
            member(3, "Reviewed", fields: ["messages": [one, three, four]])
        ]
        let board = try XCTUnwrap(TeamBoard.groups(entries(team)).first)
        XCTAssertEqual(board.notes.map(\.id), [1, 2, 3, 4])
        XCTAssertEqual(board.notes.map(\.sender), ["Tests", "Implementation", "Tests", "Integration"])
        XCTAssertEqual(board.notes.map(\.recipient), ["Integration", "Tests", "Integration", "Implementation"])
        XCTAssertEqual(board.notes.map(\.text), ["Ready", "Changed fare.py → try zero   and a fraction", "Ready", "The export rounds first."])
        XCTAssertTrue(board.needsReview)
        XCTAssertNil(board.combined)
    }

    func testLegacyMessagesMergeOverlappingHistoriesAndUnknownText() throws {
        let a = "Sonnet → Astra   Is the fare unchanged?"
        let b = "Astra → Local   Try zero."
        let c = "Local → Sonnet   Checked zero."
        let team = try [
            member(1, "Ready", fields: ["exchange": [a, c], "role": ""]),
            member(2, "Ready", fields: ["exchange": [a, b, b]]),
            member(3, "Ready", fields: ["exchange": [b, b, c, "Unstructured text"]])
        ]
        let board = try XCTUnwrap(TeamBoard.groups(entries(team)).first)
        XCTAssertEqual(board.notes.map(\.text), ["Is the fare unchanged?", "Try zero.", "Try zero.", "Checked zero.", "Unstructured text"])
        XCTAssertEqual(board.notes.first?.sender, "Sonnet")
        XCTAssertEqual(board.notes.first?.recipient, "Astra")
        XCTAssertEqual(board.members.first?.entry.title, Copy.AgentBoard.agent(1))
    }

    func testReadOnlyReviewPreservesCopyAccessHistoryAndReportedUsage() throws {
        let entry = try XCTUnwrap(entries([member(2, "Cross-checking", fields: [
            "separate_copy": true, "after": [-1, 1, 3], "reported": ["gpt-6.3-astra"],
            "tokens_in": 1500, "tokens_out": 650, "files": ["test_fare.py"]
        ])]).first)
        let item = try XCTUnwrap(entry.team)
        XCTAssertTrue(item.readOnly)
        XCTAssertTrue(item.separate)
        XCTAssertEqual(item.after, [1])
        XCTAssertEqual(item.reported, "gpt-6.3-astra")
        XCTAssertEqual(item.usage, Copy.AgentBoard.usage(1500, 650))
        XCTAssertTrue(entry.modelLabel.contains(ReasoningEffort.max.word))
        XCTAssertTrue(item.access.contains(Copy.Helpers.reader))
    }

    func testMissingOwnersAndInterruptedStepsDoNotClaimProgress() throws {
        let team = entries(try [
            member(1, "Reviewed", status: .rejected),
            member(2, "Blocked", fields: ["problem": "Task 1 stopped.", "contribution": "Earlier report."]),
            member(3, "Working", status: .error, fields: ["overlap": ["fare.py"]])
        ])
        XCTAssertEqual(team.map(\.activeCount), [0, 0, 0])
        XCTAssertEqual(team.map(\.displayStatus), [.unfinished, .failed, .failed])
        XCTAssertEqual(team[0].phaseLabel, Copy.Mark.stopped)
        XCTAssertEqual(team[1].team?.summary, "Task 1 stopped.")
        XCTAssertTrue(team[2].team?.summary.contains("fare.py") == true)
        XCTAssertNil(TeamMessage(["seq": 1, "from": 2, "to": 2, "text": "self"]))
        XCTAssertNil(TeamEvidence(["team_id": " ", "owner": 1]))
        XCTAssertNil(TeamEvidence(["team_id": "one", "owner": 4]))
    }

    func testRosterShowsTheActualContributionAndKeepsTheFullRecord() throws {
        let report = "Codex has finished.\n\nChanged files:\nfare.py\n\nAdded a check for negative trips."
        let team = entries(try [member(1, "Reviewed", fields: ["contribution": report])])
        let item = try XCTUnwrap(team.first?.team)
        XCTAssertEqual(item.result, report)
        XCTAssertEqual(item.summary, "Added a check for negative trips.")
    }
}

extension AgentBoardTests {
    func testLongReplyInSidebarRemainsReachable() async throws {
        _ = NSApplication.shared
        let client = APIClient(config: .init(macName: "Test", lanURL: "http://127.0.0.1:9", token: "test"))
        let socket = SessionSocket(sessionID: "test", apiClient: client)
        let window = NSWindow(contentRect: NSRect(x: 0, y: 0, width: 438, height: 600),
                              styleMask: [.borderless], backing: .buffered, defer: false)
        window.isReleasedWhenClosed = false
        defer { window.close() }
        let host = NSHostingView(rootView: VStack(spacing: 0) {
            ChildAgentTranscript(socket: socket)
            Rule()
            Text(Copy.Helpers.chat).frame(height: 44)
        }.background(Color.black).environment(\.colorScheme, .dark))
        window.contentView = host
        func settle() async throws {
            host.layoutSubtreeIfNeeded()
            try await Task.sleep(for: .milliseconds(180))
            host.layoutSubtreeIfNeeded()
        }
        func findScroll(_ view: NSView) -> NSScrollView? {
            if let scroll = view as? NSScrollView { return scroll }
            for subview in view.subviews {
                if let scroll = findScroll(subview) { return scroll }
            }
            return nil
        }
        socket.messages = (0..<8).map {
            ChatMessage(id: String($0), sessionID: "test", role: .assistant, content: "Reviewing section \($0)")
        }
        try await settle()
        let scroll = try XCTUnwrap(findScroll(host))
        let document = try XCTUnwrap(scroll.documentView)
        func gap() -> CGFloat { document.frame.height - scroll.contentView.bounds.maxY }
        let review = (1...24).map {
            "### Section \($0)\n\n* **Layout.** Check the mobile stage at narrower widths and make sure every label fits.\n\n"
        }.joined()
        socket.messages[7].content = review + "Final line of the review."
        try await settle()
        XCTAssertGreaterThan(document.frame.height, 2400)
        XCTAssertEqual(gap(), 0, accuracy: 2, "A growing last message should follow the bottom.")
        window.setContentSize(NSSize(width: 325, height: 410))
        try await settle()
        XCTAssertEqual(gap(), 0, accuracy: 2, "The final line should stay above the composer after reflow.")
        if let output = ProcessInfo.processInfo.environment["HG_BOARD_PROOF"],
           let bitmap = host.bitmapImageRepForCachingDisplay(in: host.bounds) {
            host.cacheDisplay(in: host.bounds, to: bitmap)
            try bitmap.representation(using: .png, properties: [:])?.write(to: URL(fileURLWithPath: output))
        }
        func scrollByHand(to position: CGFloat) {
            NotificationCenter.default.post(name: NSScrollView.willStartLiveScrollNotification, object: scroll)
            let clip = scroll.contentView
            let start = clip.bounds.minY
            for step in 1...5 {
                clip.scroll(to: NSPoint(x: 0, y: start + (position - start) * CGFloat(step) / 5))
                scroll.reflectScrolledClipView(clip)
            }
            NotificationCenter.default.post(name: NSScrollView.didEndLiveScrollNotification, object: scroll)
        }
        scrollByHand(to: 120)
        try await settle()
        let offset = scroll.contentView.bounds.minY
        XCTAssertGreaterThan(gap(), 400)
        socket.messages[7].content += "\n\nOne more finding."
        try await settle()
        XCTAssertEqual(scroll.contentView.bounds.minY, offset, accuracy: 2, "Keep the reader’s place.")
        scrollByHand(to: document.frame.height - scroll.contentView.bounds.height)
        try await settle()
        XCTAssertEqual(gap(), 0, accuracy: 2)
    }
}
