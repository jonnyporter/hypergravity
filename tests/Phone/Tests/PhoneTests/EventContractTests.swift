import Combine
import XCTest
@testable import Phone

extension ContractTests {
    func testModelEvents() async throws {
        let models = try await api.fetchModels()
        let model = try XCTUnwrap(models.first)
        _ = try await api.loadModel(modelID: model.id, contextLength: 8192)
        let session = try await api.createSession(.init(
            title: "Local", workspacePath: path, agentID: "local", modelID: model.id,
            reasoningEffort: .medium, agentMode: .agent, contextLength: 8192, autoApprove: false
        ))
        let socket = SessionSocket(sessionID: session.id, apiClient: api)
        var readings = [ModelReading]()
        var drafts = [ToolDraft]()
        let progress = socket.$modelReading.compactMap { $0 }.sink { readings.append($0) }
        let draft = socket.$toolDraft.compactMap { $0 }.sink { drafts.append($0) }
        socket.start()
        defer { progress.cancel(); draft.cancel(); socket.disconnect() }
        try await wait("local history") { socket.hasHistory }
        let sent = await socket.sendMessage(content: "Hello", images: [])
        XCTAssertTrue(sent)
        try await wait("local answer") { socket.lastRun != nil && socket.agentState == .idle }
        let reply = try XCTUnwrap(socket.messages.last)
        XCTAssertEqual(reply.content, "An answer")
        XCTAssertEqual(readings.first, .init(progress: 0.25, tokens: 10, total: 40, secondsLeft: 1.5))
        XCTAssertEqual(drafts.first, .init(messageID: reply.id, call: 0, toolName: "write_file",
                                          path: "notes.txt", field: "content", text: "Green"))
        XCTAssertEqual(socket.modelSpeed, .init(messageID: reply.id, kept: 10, read: 40, written: 9,
                                               guessed: 3, readSeconds: 2.5, writeSeconds: 1.2))
        XCTAssertNil(socket.modelReading)
        XCTAssertNil(socket.toolDraft)
    }

    func testFileWatch() async throws {
        let key = FileKey(place: .session(try await make()), path: "notes.txt")
        let files = FilesCalls(api)
        let before = try await files.open(key, asText: true)
        let socket = FilesSocket(api)
        let news = await socket.news()
        var versions = [String]()
        let listener = Task {
            for await item in news {
                if case let .about(found, .changed(_, version, _, _, _)) = item, found == key {
                    versions.append(version)
                }
            }
        }
        defer { listener.cancel() }
        await socket.watch([key: before.version])
        do {
            let answer = try await files.save(key, "Green\n", basedOn: before.version, base: before.text)
            guard case let .saved(version, _) = answer else { throw URLError(.badServerResponse) }
            try await wait("file version") { versions.contains(version) }
        } catch {
            await socket.watch([:])
            throw error
        }
        await socket.watch([:])
    }

    func testLateNoticeAndFutureEvents() throws {
        let socket = EventsSocket(client: api)
        var notices: [SessionPurged] = []
        socket.onSessionPurged = { notices.append($0) }
        let future = Data(#"{"type":"future","path":"old","session":"a"}"#.utf8)
        socket.handleEventData(future)
        XCTAssertTrue(notices.isEmpty)
        XCTAssertNil(FilesSocket.read(future))
        guard case .unknown("future") = try JSONDecoder().decode(ServerEvent.self, from: future) else {
            return XCTFail("Unrecognized session event")
        }
        let notice = Data(#"{"type":"session_purged","session_id":"a","kept":"copy","note":"folder"}"#.utf8)
        socket.handleEventData(notice)
        XCTAssertEqual(notices, [.init(sessionID: "a", kept: "copy", note: "folder")])
        guard case let .sessionPurged(also) = try JSONDecoder().decode(ServerEvent.self, from: notice) else {
            return XCTFail("Missing session notice")
        }
        XCTAssertEqual(also, notices.first)
        socket.clearCallbacks()
        socket.handleEventData(notice)
        XCTAssertEqual(notices.count, 1)
    }

    func testUnknownActionCannotHideTheSession() async throws {
        let id = try await make()
        var detail = try await helper.ask("GET", "/api/sessions/\(id)")
        var summary = try XCTUnwrap(detail["session"] as? [String: Any])
        var work = try XCTUnwrap(summary["work"] as? [String: Any])
        work["next"] = ["do": "future_action", "title": "Future"]
        summary["work"] = work
        detail["session"] = summary
        let decoded = try JSONDecoder().decode(SessionDetail.self, from: JSONSerialization.data(withJSONObject: detail))
        XCTAssertEqual(decoded.session.work?.next?.name, "future_action")
        XCTAssertNil(decoded.session.work?.next?.action)
        XCTAssertEqual(decoded.session.id, id)
    }
}
