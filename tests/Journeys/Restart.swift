import XCTest

extension Journeys {
    func test22InterruptedAnswer() async throws {
        try await agent()
        let (conversation, chat) = try await begin("long")
        let id = conversation.id
        try await until("partial answer") {
            [conversation.socket, chat.socket].allSatisfy {
                $0.messages.contains { $0.content.contains("Working on it") }
            }
        }
        let supervisor = mac.supervisor
        let pid = try XCTUnwrap(supervisor.ownedPID)
        XCTAssertEqual(kill(pid, SIGKILL), 0)
        try await until("a replacement helper") {
            guard let next = supervisor.ownedPID else { return false }
            return next != pid && supervisor.running?.port == port
        }
        await chat.socket.refreshNow()
        let interrupted = try await agree(id, .needsYou, "failed")
        XCTAssertNotNil(interrupted.next)
        await mac.stop()
        let isolated = environment
        let launcher = BundledHelper(executable: python, arguments: ["-B", "-m", "hypergravity_server.cli",
            "--no-lms-autostart"], files: supervisor.files, environment: { isolated })
        let next = HelperSupervisor(files: supervisor.files, launcher: launcher)
        let keeper = LoginItem.Keeper(read: { .off }, add: {}, remove: {}, openSettings: {})
        mac = AppModel(supervisor: next, preferences: mac.preferences, login: LoginItem(keeper: keeper))
        next.start(newPort: port)
        try await until("app restarted") { next.running?.port == port }
        mac.visibleWindows = 1
        mac.start()
        try await until("Mac back") { mac.isConnected }
        await chat.socket.refreshNow()
        let after = try await agree(id, .needsYou, "failed")
        XCTAssertEqual(after.line, interrupted.line)
        let detail = try await chat.client.fetchSessionDetail(id: id)
        XCTAssertEqual(detail.messages.filter { $0.role == .user }.map(\.content), ["long"])
        let reopened = try XCTUnwrap(mac.conversation(id))
        mac.hold(reopened)
        chat.draft = "continue"
        chat.send()
        try await answer("continue", reopened, chat)
        try await agree(id, .ready, "answered")
    }
}
