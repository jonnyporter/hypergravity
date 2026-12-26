import XCTest
@testable import Phone

@MainActor
func confirmForTest(_ prompt: SurePrompt) async throws -> Sure? {
    await prompt.load()
    if prompt.finished { return nil }
    XCTAssertTrue(prompt.ready)
    XCTAssertFalse(prompt.facts.title.isEmpty)
    XCTAssertFalse(prompt.facts.action.isEmpty)
    XCTAssertFalse(prompt.facts.undo.isEmpty)
    guard prompt.ready else { throw CancellationError() }
    return prompt.facts
}

/// No invented responses. Each check starts at a client method and ends at a value the app displays.
@MainActor
final class ContractTests: XCTestCase {
    var helper: RealHelper!
    var api: APIClient!
    var disconnected: String?
    var path: String { helper.project.path }

    override func setUp() async throws {
        SurePrompt.presenter = confirmForTest
        let fixture: String?
        if name.contains("testModelLibrary") { fixture = "library" }
        else if name.contains("testAccounts") { fixture = "accounts" }
        else if name.contains("testGitCopy") { fixture = "gitCopy" }
        else if name.contains("testLostLines") { fixture = "losses" }
        else if name.contains("testPairedDevice") { fixture = "paired" }
        else if name.contains("testBatch") { fixture = "batch" }
        else if name.contains("testExternalMerge") { fixture = "external" }
        else { fixture = nil }
        helper = try await RealHelper(contracts: true, fixture: fixture)
        api = helper.client(decoder: ReplyDecoder())
        try Data().write(to: helper.folder.appendingPathComponent("calls"))
    }

    override func tearDown() async throws {
        SurePrompt.presenter = nil
        guard let helper else { return }
        defer { helper.end() }
        var report = Data()
        if let disconnected { report.append(Data("contract disconnect \(disconnected)\n".utf8)) }
        for name in ["calls", "events", "ignored"] {
            let file = helper.folder.appendingPathComponent(name)
            guard let log = try? String(contentsOf: file, encoding: .utf8) else { continue }
            for line in Set(log.split(separator: "\n")).sorted() {
                if name == "ignored" { XCTFail("Ignored field in \(line)") }
                report.append(Data("contract \(name) \(line)\n".utf8))
            }
        }
        if let path = ProcessInfo.processInfo.environment["HYPERGRAVITY_CONTRACT_REPORT"] {
            let file = try FileHandle(forWritingTo: URL(fileURLWithPath: path))
            defer { try? file.close() }
            try file.seekToEnd()
            try file.write(contentsOf: report)
        } else {
            FileHandle.standardError.write(report)
        }
    }

    func make(_ title: String = "Orchard", agent: String = "claude") async throws -> String {
        let made = try await api.createSession(.init(
            title: title, workspacePath: path, agentID: agent, modelID: "default",
            reasoningEffort: .medium, agentMode: .agent, contextLength: 8192, autoApprove: false
        ))
        XCTAssertEqual(made.title, title)
        XCTAssertEqual(made.agentID, agent)
        XCTAssertEqual(made.workspacePath, path)
        return made.id
    }

    func wait(_ name: String, until done: () async throws -> Bool) async throws {
        for _ in 0..<200 {
            if try await done() { return }
            try await Task.sleep(for: .milliseconds(50))
        }
        XCTFail("Timed out waiting for \(name)")
        throw URLError(.timedOut)
    }

    func testListAndUndo() async throws {
        let id = try await make()
        let changed = try await api.updateSession(id: id, request: .init(title: "Apricots", pinned: true))
        XCTAssertTrue(changed.pinned)
        let search = try await api.searchSessions(query: "Apricots")
        XCTAssertEqual(search.results.first?.session.id, id)
        let list = try await api.fetchSessions()
        XCTAssertEqual(list.first?.title, "Apricots")
        let archived = try await api.updateSession(id: id, request: .init(archived: true))
        XCTAssertTrue(archived.isArchived)
        let archive = try await api.fetchSessionsList(archivedOnly: true, limit: 1, offset: 0)
        XCTAssertEqual(archive.sessions.map(\.id), [id])
        XCTAssertEqual(archive.archivedCount, 1)
        let deleted = try await api.deleteSession(id: id, undo: true)
        XCTAssertNotNil(deleted.undoUntil)
        let restored = try await api.undoDeleteSession(id: id)
        XCTAssertEqual(restored.title, "Apricots")
        let gone = try await api.deleteSession(id: id)
        XCTAssertTrue(gone.deleted)
    }

    func testAgentWrites() async throws {
        let agents = try await api.fetchAgents(again: true)
        XCTAssertTrue(agents.contains { $0.id == "claude" })
        let id = try await make()
        let socket = SessionSocket(sessionID: id, apiClient: api)
        socket.start()
        defer { socket.disconnect() }
        try await wait("history") { socket.hasHistory }
        let sent = await socket.sendMessage(content: "write", images: [])
        XCTAssertTrue(sent)
        try await wait("write approval") { !socket.pendingApprovals.isEmpty }
        let approval = try XCTUnwrap(socket.pendingApprovals.first)
        let pending = try await api.fetchPending()
        XCTAssertEqual(pending.approvals.first?.id, approval.id)
        let accepted = try await api.submitApproval(approvalID: approval.id, decision: .approve)
        XCTAssertEqual(accepted.approvalID, approval.id)
        try await wait("assistant reply") {
            socket.messages.last?.content == "Done with write." && socket.lastRun != nil && socket.agentState == .idle
        }
        let detail = try await api.fetchSessionDetail(id: id)
        XCTAssertEqual(detail.messages.last?.content, socket.messages.last?.content)
        let user = try XCTUnwrap(detail.messages.first { $0.role == .user })
        XCTAssertEqual(user.agentMode, .agent)
        let changes = try await api.fetchSessionChanges(sessionID: id)
        XCTAssertEqual(changes.files.first?.path, "hello.txt")
        let file = try await api.fetchSessionFile(sessionID: id, relativePath: "hello.txt")
        XCTAssertTrue(file.content.contains("new"))
        let git = try await api.fetchGit(sessionID: id)
        XCTAssertEqual(git.branch, "main")
        let seen = try await api.markSeen(sessionID: id)
        XCTAssertNotNil(seen)
        let asked = await socket.sendMessage(content: "ask", images: [])
        XCTAssertTrue(asked)
        try await wait("question") { !socket.pendingQuestions.isEmpty }
        let question = try XCTUnwrap(socket.pendingQuestions.first)
        let answer = try await api.submitQuestionAnswer(questionID: question.id, answer: "Red")
        XCTAssertEqual(answer.questionID, question.id)
        try await wait("question resolved") { socket.pendingQuestions.isEmpty }
    }

    func testWorkerHistory() async throws {
        let settings = try await api.updateWorkerSettings(.init(handOverAuto: true))
        XCTAssertTrue(settings.handOverAuto)
        let id = try await make()
        let socket = SessionSocket(sessionID: id, apiClient: api)
        socket.start()
        defer { socket.disconnect() }
        try await wait("history") { socket.hasHistory }
        let sent = await socket.sendMessage(content: "hello", images: [])
        XCTAssertTrue(sent)
        try await wait("record") {
            try await self.api.fetchWorkerRuns(agent: "claude", path: self.path).runs.first?.sessionID == id
        }
        let workers = try await api.fetchWorkers(path: path)
        XCTAssertTrue(workers.settings.handOverAuto)
        let worker = try XCTUnwrap(workers.agents.first { $0.id == "claude" })
        XCTAssertNotNil(worker.record)
    }
}
