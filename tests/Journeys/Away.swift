import XCTest

extension Journeys {
    func test06Away() async throws {
        try await agent()
        let (conversation, chat) = try await begin("hello")
        try await answer("hello", conversation, chat)
        try await agree(conversation.id, .ready, "answered")
        phone.sceneDidEnterBackground()
        chat.socket.disconnect()
        await chat.client.disconnect()
        let words = ["one", "two", "three"]
        for (index, word) in words.enumerated() {
            chat.draft = word
            chat.send()
            try await until("stored \(word)") { !chat.sendingDraft && chat.socket.waiting.count == index + 1 }
        }
        let before = try await mac.client!.fetchSessionDetail(id: conversation.id)
        XCTAssertEqual(before.messages.filter { $0.role == .user }.map(\.content), ["hello"])
        conversation.socket.handleBackground()
        XCTAssertEqual(conversation.socket.messages.filter { $0.role == .user }.map(\.content), ["hello"])
        await conversation.socket.handleForegroundResume()
        phone.sceneDidBecomeActive()
        chat.socket.start()
        try await answer("three", conversation, chat)
        XCTAssertTrue(chat.socket.waiting.isEmpty)
        for socket in [conversation.socket, chat.socket] {
            XCTAssertEqual(socket.messages.filter { $0.role == .user }.map(\.content), ["hello"] + words)
        }
        try await agree(conversation.id, .ready, "answered")
    }
}
