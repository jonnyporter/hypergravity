import XCTest

extension Journeys {
    func test17LocalModel() async throws {
        let client = try XCTUnwrap(mac.client)
        let id = "coder-30b"
        let before = try await client.fetchModels()
        XCTAssertEqual(before.first { $0.id == id }?.loaded, false)
        _ = try await client.loadModel(modelID: id)
        try await until("model loaded") {
            mac.refresh(all: true)
            let models = try await phone.apiClient!.fetchModels()
            return [models, mac.models].allSatisfy { $0.contains { $0.id == id && $0.loaded } }
        }
        let new = NewSession(text: "hello", folder: project.path, worker: Worker(modelID: id), mode: .ask)
        let session = await mac.startSession(new)
        let started = try XCTUnwrap(session)
        try await agree(started, .ready, "answered")
        let detail = try await phone.apiClient!.fetchSessionDetail(id: started)
        XCTAssertEqual(detail.messages.last?.content, "Local answer")
        _ = try await phone.apiClient!.unloadModels()
        try await until("model unloaded") {
            let models = try await client.fetchModels()
            return models.first { $0.id == id }?.loaded == false
        }
    }

    func test24DiskFull() async throws {
        try await agent()
        let full = folder.appending(path: "full")
        try Data().write(to: full)
        let (conversation, chat) = try await begin("first words")
        let stopped = try await agree(conversation.id, .needsYou, "stopped")
        try FileManager.default.removeItem(at: full)
        let resumed = await chat.steps.run(.goOn, work: stopped)
        XCTAssertTrue(resumed)
        try await answer("first words", conversation, chat)
        try await agree(conversation.id, .ready, "answered")
        XCTAssertEqual(chat.socket.messages.filter { $0.role == .user }.map(\.content), ["first words"])
    }
}
