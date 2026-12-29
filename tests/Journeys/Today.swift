import XCTest

extension Journeys {
    func test23PreviousHelper() async throws {
        try await agent()
        let (conversation, chat) = try await begin("first")
        try await answer("first", conversation, chat)
        try await agree(conversation.id, .ready, "answered")
        chat.draft = "second"
        chat.send()
        try await answer("second", conversation, chat)
        XCTAssertNil(chat.socket.delivery)
        chat.socket.disconnect()
        chat.draft = "third"
        chat.send()
        try await until("old helper notice") { !chat.sendingDraft }
        XCTAssertEqual(chat.socket.lastError, Copy.Screen.outboxUpdate)
        XCTAssertEqual(chat.draft, "third")
        XCTAssertTrue(chat.socket.waiting.isEmpty)
        chat.socket.start()
        try await until("reconnect") { chat.socket.connectionState.isConnected }
        XCTAssertEqual(chat.draft, "third")
        XCTAssertTrue(chat.canSend)
        chat.send()
        try await until("send after reconnect") { !chat.sendingDraft }
        XCTAssertEqual(chat.draft, "", chat.socket.lastError ?? "No delivery acknowledgement")
        try await answer("third", conversation, chat)
        XCTAssertEqual(conversation.socket.messages.filter { $0.role == .user }.map(\.content),
                       ["first", "second", "third"])
    }
}
