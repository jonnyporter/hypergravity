import XCTest
@testable import Phone

@MainActor
final class Before: XCTestCase {
    func test23InstalledPhone() async throws {
        let helper = try await RealHelper()
        let suite = "phone-before-\(UUID())"
        let defaults = try XCTUnwrap(UserDefaults(suiteName: suite))
        ConnectionConfigStore.clear()
        SurePrompt.presenter = confirmForTest
        defer {
            SurePrompt.presenter = nil
            ConnectionConfigStore.clear()
            defaults.removePersistentDomain(forName: suite)
            helper.end()
        }
        let app = AppState(defaults: defaults)
        let link = try await helper.code()
        try await app.pair(with: XCTUnwrap(ConnectionConfig.parsePairingURI(link)))
        let environment = ProcessInfo.processInfo.environment
        let root = try XCTUnwrap(environment["HG_SOURCES"])
        let python = try XCTUnwrap(environment["HYPERGRAVITY_PYTHON"])
        let source = try String(contentsOfFile: root + "/server/tests/support/fake_agents.py", encoding: .utf8)
        let path = helper.folder.appending(path: "programs/codex")
        try ("#!\(python)\n" + source).write(to: path, atomically: true, encoding: .utf8)
        try FileManager.default.setAttributes([.posixPermissions: 0o755], ofItemAtPath: path.path)
        await app.lookForAgents(again: true)
        let created = try await helper.ask("POST", "/api/sessions", [
            "workspace_path": helper.project.path, "agent_id": "codex", "model_id": "default", "agent_mode": "agent", "title": "Before"
        ])
        let session = try XCTUnwrap(created["id"] as? String)
        await app.refreshSessions()
        let row = try XCTUnwrap(app.sessions.first { $0.id == session })
        let chat = try XCTUnwrap(ChatModel(session: row, appState: app, tipJar: tips))
        chat.open()
        defer { chat.close() }
        let end = ContinuousClock.now + .seconds(10)
        while !chat.socket.connectionState.isConnected && ContinuousClock.now < end {
            try await Task.sleep(for: .milliseconds(50))
        }
        XCTAssertTrue(chat.socket.connectionState.isConnected)
        let detail = try await chat.client.fetchSessionDetail(id: session)
        XCTAssertEqual(detail.session.title, "Before")
        chat.draft = "installed"
        chat.send()
        let limit = ContinuousClock.now + .seconds(12)
        while chat.socket.messages.last?.content != "Done with installed." && ContinuousClock.now < limit {
            try await Task.sleep(for: .milliseconds(50))
        }
        let observed = try await helper.ask("GET", "/api/sessions/\(session)")
        let messages = observed["messages"] as? [[String: Any]] ?? []
        let info = try await chat.client.fetchSessionDetail(id: session)
        XCTAssertEqual(info.session.work?.why, "answered", info.session.work?.line ?? "")
        XCTAssertEqual(messages.compactMap { $0["content"] as? String }, ["installed", "Done with installed."])
        XCTAssertEqual(chat.socket.messages.last?.content, "Done with installed.", chat.socket.lastError ?? "")
        let devices = try await helper.phones
        XCTAssertEqual(devices.count, 1)
    }

    private let tips = TipJarManager()
}
