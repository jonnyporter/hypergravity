import XCTest

extension Journeys {
    func test07PlanStopResume() async throws {
        try await agent()
        let says = programs.appending(path: "says")
        try "Done with idea.".write(to: says, atomically: true, encoding: .utf8)
        let (conversation, chat) = try await begin("idea", mode: .plan)
        try await answer("idea", conversation, chat)
        try await agree(conversation.id, .ready, "answered")
        try FileManager.default.removeItem(at: says)
        let changed = await chat.update(SessionChanges(mode: .agent))
        XCTAssertTrue(changed)
        chat.draft = "long"
        chat.send()
        try await until("working") { conversation.socket.agentState.isActive && chat.socket.agentState.isActive }
        conversation.draft = "later"
        await conversation.send()
        try await until("one waiting message") { chat.socket.queuedSteers.count == 1 }
        chat.stop()
        let stop = try await agree(conversation.id, .done, "stopped")
        try await until("stop holds the message on both devices") {
            [chat.socket, conversation.socket].allSatisfy {
                $0.queuedSteers.count == 1 && $0.queuedSteers.first?.paused == true
                    && $0.queuedSteers.first?.content == "later"
            }
        }
        let paused = try XCTUnwrap(chat.socket.queuedSteers.first)
        XCTAssertEqual(conversation.socket.queuedSteers.first?.id, paused.id)
        let cancelled = await chat.socket.cancelSteer(steerID: paused.id)
        XCTAssertTrue(cancelled)
        try await until("explicit cancellation reaches both devices") {
            [chat.socket, conversation.socket].allSatisfy { $0.queuedSteers.isEmpty }
        }
        let resumed = await conversation.steps.run(.goOn, work: stop)
        XCTAssertTrue(resumed)
        try await agree(conversation.id, .ready, "answered")
        let history = try await chat.client.fetchSessionDetail(id: conversation.id)
        XCTAssertFalse(history.messages.contains { $0.content == "later" })
        XCTAssertEqual(history.messages.filter { $0.asked?.step == "go_on" }.count, 1)
        conversation.draft = "later"
        await conversation.send()
        try await answer("later", conversation, chat)
        try await agree(conversation.id, .ready, "answered")
    }

    func test08ForkRewindRestore() async throws {
        try repository(project)
        try await agent()
        let (conversation, chat) = try await begin("first", copy: true)
        try await answer("first", conversation, chat)
        try await agree(conversation.id, .ready, "answered")
        chat.draft = "silent edit"
        try await until("ready for the second turn") { chat.canSend && !chat.socket.agentState.isActive }
        chat.send()
        try await answer("silent edit", conversation, chat)
        let id = conversation.id
        try await agree(id, .ready, "no_checks")
        await chat.socket.refreshHistoryNow()
        let messages = chat.socket.messages
        let first = try XCTUnwrap(messages.first { $0.content == "Done with first." })
        let second = try XCTUnwrap(messages.first { $0.content == "silent edit" })
        let last = try XCTUnwrap(messages.last)
        let fork = await chat.socket.branch(.init(messageID: first.id, lastID: nil, files: false))
        let child = try XCTUnwrap(fork, chat.socket.lastError ?? "No fork")
        let detail = try await mac.client!.fetchSessionDetail(id: child)
        XCTAssertEqual(detail.messages.map(\.content), ["first", "Done with first."])
        let restore = RestoreWork(sessionID: id, messageID: second.id, client: mac.client!)
        await restore.look()
        await restore.goBack()
        // A socket change can supersede the first fetch while it is in flight.
        try await until("phone reads restored files") {
            guard await chat.refreshChanges() else { return false }
            return chat.changes?.added == 0
        }
        XCTAssertEqual(chat.changes?.added, 0)
        await restore.undo()
        try await until("phone reads the undone restore") {
            guard await chat.refreshChanges() else { return false }
            return chat.changes?.added == 1
        }
        XCTAssertEqual(chat.changes?.added, 1)
        _ = await conversation.socket.branch(.init(messageID: second.id, lastID: last.id, files: false))
        await chat.socket.refreshHistoryNow()
        XCTAssertEqual(chat.socket.messages.map(\.content), detail.messages.map(\.content))
        let saved = try XCTUnwrap(chat.socket.forks?.first { $0.saved })
        let snapshot = try await chat.client.fetchSessionDetail(id: saved.sessionID)
        XCTAssertEqual(snapshot.messages.map(\.content), messages.map(\.content))
        let list = try await rows()
        XCTAssertTrue(list.contains { $0.id == child })
    }

    func test14Secret() async throws {
        try await agent()
        let (conversation, chat) = try await begin("hello")
        try await answer("hello", conversation, chat)
        let secret = UUID().uuidString
        let values = EnvWork(.session(conversation.id), FilesCalls(chat.client))
        guard case .saved = await values.put("ONLY_HERE", secret, replaces: false) else {
            throw Failure("Cannot save a value from the phone")
        }
        conversation.draft = "key"
        await conversation.send()
        try await until("request for the key") { chat.socket.secret != nil }
        let request = try XCTUnwrap(chat.socket.secret)
        let error = await values.answer(request, secret)
        XCTAssertNil(error)
        try await answer("key", conversation, chat)
        try await until("request closed") { chat.socket.secret == nil && conversation.socket.secret == nil }
        let stored = try String(contentsOf: project.appending(path: ".env"), encoding: .utf8)
        XCTAssertTrue(stored.contains(secret))
        let listing = try await hyg("ls", "--json")
        let detail = try await mac.client!.fetchSessionDetail(id: conversation.id)
        let keys = try await hyg("env")
        XCTAssertTrue(String(decoding: keys, as: UTF8.self).contains("ONLY_HERE"))
        for name in ["helper.db", "helper.db-wal", "helper.db-shm"] {
            let file = folder.appending(path: name)
            if FileManager.default.fileExists(atPath: file.path) {
                XCTAssertNil(try Data(contentsOf: file).range(of: Data(secret.utf8)))
            }
        }
        for bytes in [keys, listing, try JSONEncoder().encode(detail),
                      try Data(contentsOf: folder.appending(path: "helper.log")),
                      try Data(contentsOf: programs.appending(path: "notes.jsonl"))] {
            XCTAssertNil(bytes.range(of: Data(secret.utf8)))
        }
    }
}
