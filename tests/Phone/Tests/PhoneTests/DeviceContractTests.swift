import XCTest
@testable import Phone

extension ContractTests {
    func testPairedDevice() async throws {
        let suite = "phone-\(UUID().uuidString)"
        let defaults = try XCTUnwrap(UserDefaults(suiteName: suite))
        ConnectionConfigStore.clear()
        defer {
            ConnectionConfigStore.clear()
            defaults.removePersistentDomain(forName: suite)
        }
        let previous = try await helper.phones
        let app = AppState(defaults: defaults)
        let pairing = PairingModel()
        let link = try await helper.code()
        pairing.use(link: link, appState: app)
        try await wait("pairing") { !pairing.isLooking }
        XCTAssertNil(pairing.problem)
        let phone = try XCTUnwrap(app.apiClient)
        let paired = try await helper.phones
        XCTAssertEqual(paired.count, previous.count + 1)
        await app.refreshAll()
        XCTAssertTrue(app.sessions.isEmpty)
        let question = try XCTUnwrap(app.externalRequests.first)
        XCTAssertNil(question.sessionID)
        XCTAssertEqual(question.projectPath, path)
        XCTAssertEqual(question.prompt, "Which fruit?")
        XCTAssertEqual(question.options, ["Pears", "Apples"])
        let response = try await phone.resolveExternal(question, with: .answer("Pears"))
        XCTAssertEqual(response.answer, "Pears")
        await app.refreshAll()
        XCTAssertTrue(app.externalRequests.isEmpty)
        let result = try await phone.registerPush(.init(
            apnsToken: .set(String(repeating: "ab", count: 32)), environment: .sandbox, level: .alsoReady
        ))
        XCTAssertEqual(result.level, .alsoReady)
        XCTAssertFalse(result.relayEnabled)
        let cleared = try await phone.clearPush()
        XCTAssertTrue(cleared.cleared)
        await app.requestUnpair()
        try await wait("phone to leave") { try await self.helper.phones == previous }
        // Removing this device closes the transport. The helper need not send an HTTP reply.
        disconnected = "DELETE /api/devices/me"
    }

    func testLostLines() async throws {
        let list = try await api.fetchSessions()
        let id = try XCTUnwrap(list.first { $0.title == "Garden" }?.id)
        let files = FilesCalls(api)
        let place = FilePlace.session(id)
        let socket = SessionSocket(sessionID: id, apiClient: api)
        socket.start()
        defer { socket.disconnect() }
        try await wait("request for a value") { socket.secret != nil }
        let card = try XCTUnwrap(socket.secret)
        XCTAssertEqual(card.name, "FRUIT_KEY")
        XCTAssertEqual(card.why, "Check the harvest")
        try await files.answer(card, "yellow")
        try await wait("request to close") { socket.secret == nil }
        let env = FileKey(place: place, path: ".env")
        let value = try await files.value(of: "FRUIT_KEY", in: env)
        XCTAssertEqual(value, "yellow")
        let kept = try await files.keptEnv(in: place)
        let old = try XCTUnwrap(kept.first)
        XCTAssertEqual(old.names, ["COLOUR"])
        try await files.putBackEnv(old.id, old.names, in: place)
        let colour = try await files.value(of: "COLOUR", in: env)
        XCTAssertEqual(colour, "green")

        let lost = try await files.dropped(in: place)
        XCTAssertEqual(lost.count, 2)
        for lines in lost {
            XCTAssertEqual(lines.who, "Codex")
            let key = FileKey(place: place, path: try XCTUnwrap(lines.path))
            if lines.path == "notes.txt" {
                let result = try await files.putBack(lines, key)
                XCTAssertEqual(result, .back)
                let restored = try await files.open(key, asText: true)
                XCTAssertTrue(restored.text?.contains("Pears") == true)
            } else {
                try await files.letGo(lines, key)
            }
        }
        let remaining = try await files.dropped(in: place)
        XCTAssertTrue(remaining.isEmpty)
    }
}
