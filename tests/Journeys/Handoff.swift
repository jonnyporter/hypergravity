import XCTest

extension Journeys {
    func test02Handoff() async throws {
        try await agent()
        try await handoff(count: 1)
    }

    func handoff(count: Int) async throws {
        let start = ContinuousClock.now
        let (conversation, chat) = try await begin("first")
        try await answer("first", conversation, chat)
        try await agree(conversation.id, .ready, "answered", count: count)
        let onPhone = ContinuousClock.now
        chat.draft = "second"
        chat.send()
        try await answer("second", conversation, chat)
        try await agree(conversation.id, .ready, "answered", count: count)
        let onCommandLine = ContinuousClock.now
        _ = try await hyg("go", "-s", conversation.id, "--detach", "third")
        try await answer("third", conversation, chat)
        try await agree(conversation.id, .ready, "answered", count: count)
        if count >= 200 {
            print("Mac \(start.duration(to: onPhone)), phone \(onPhone.duration(to: onCommandLine)), hyg \(onCommandLine.duration(to: .now))")
        }
        for socket in [conversation.socket, chat.socket] {
            let text = socket.messages.filter { $0.role == .user }.map(\.content)
            XCTAssertEqual(text, ["first", "second", "third"])
        }
    }

    func test03Permission() async throws {
        try await agent()
        try await permissions(count: 0)
    }

    func permissions(count: Int) async throws {
        for turn in 0...2 {
            let start = ContinuousClock.now
            let (conversation, chat) = try await begin("write")
            let id = conversation.id
            let work = try await agree(id, .needsYou, "approval", count: count + turn + 1)
            XCTAssertNotNil(work.next)
            try await until("both permission buttons") {
                chat.socket.pendingApprovals.count == 1 && conversation.socket.pendingApprovals.count == 1
            }
            let request = try XCTUnwrap(chat.socket.pendingApprovals.first)
            XCTAssertEqual(conversation.socket.pendingApprovals.first?.id, request.id)
            let answering = ContinuousClock.now
            let accepted: Bool
            switch turn {
            case 0:
                accepted = await chat.decide(request, .approve)
            case 1:
                accepted = await mac.decide(request, .approve)
            default:
                let other = Task { await self.mac.decide(request, .approve) }
                let here = await chat.decide(request, .approve)
                let there = await other.value
                accepted = here || there
            }
            XCTAssertTrue(accepted)
            try await until("permission gone from both conversations") {
                chat.need == nil && conversation.socket.pendingApprovals.isEmpty
            }
            try await answer("write", conversation, chat)
            let after = try await agree(id, .ready, "changed", count: count + turn + 1)
            if count >= 200 {
                print("Permission \(turn) request \(start.duration(to: answering)), answer \(answering.duration(to: .now))")
            }
            XCTAssertNil(after.asks)
            XCTAssertFalse(mac.approvals.contains { $0.id == request.id })
            let notes = try String(contentsOf: programs.appending(path: "notes.jsonl"), encoding: .utf8)
            XCTAssertEqual(notes.components(separatedBy: "\"file_allowed\": true").count, turn + 2)
            try FileManager.default.removeItem(at: project.appending(path: "hello.txt"))
        }
    }
}
