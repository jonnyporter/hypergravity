import XCTest

extension Journeys {
    func test10Race() async throws {
        try repository(project)
        let names = ["codex", "claude", "agy"]
        for name in names { try install(name) }
        await mac.lookForAgents()
        try await until("three agents ready") {
            mac.refresh(all: true)
            return mac.agents.filter { $0.state == .ready }.count == 3
        }
        let choices = ["codex", "claude", "antigravity"].map { CreateRaceRequest.AgentChoice(agentID: $0) }
        let race = try await mac.createRace(.init(project: project.path, prompt: "hello", agents: choices))
        XCTAssertEqual(race.entries.count, 3)
        let winner = try XCTUnwrap(race.entries.first?.sessionID)
        try await until("three answers") {
            await phone.refreshSessions()
            return phone.sessions.filter { $0.work?.why == "answered" }.count == 3
        }
        let list = try await rows()
        XCTAssertEqual(Set(list.map(\.id)), Set(race.entries.map(\.sessionID)))
        let kept = try await mac.keepRace(id: race.id, sessionID: winner)
        XCTAssertEqual(kept.keptSessionID, winner)
        let result = try await mac.removeRaceLoser(id: race.id)
        XCTAssertTrue(result.loserRemoved)
        XCTAssertEqual(result.entries.filter { !$0.copyRemoved }.map(\.sessionID), [winner])
    }

    func test11LimitedDevice() async throws {
        try await agent()
        let (conversation, chat) = try await begin("write")
        try await agree(conversation.id, .needsYou, "approval")
        await mac.lookForPhones()
        let device = try XCTUnwrap(mac.phones.first)
        let client = try XCTUnwrap(mac.client)
        _ = try await client.updateDeviceRights(id: device.id, .init(rights: .look))
        await phone.refreshDeviceIdentity()
        XCTAssertEqual(phone.deviceRights, .look)
        try await until("read-only request") { chat.socket.pendingApprovals.count == 1 }
        let request = try XCTUnwrap(chat.socket.pendingApprovals.first)
        let denied = await chat.decide(request, .approve)
        XCTAssertFalse(denied)
        try await agree(conversation.id, .needsYou, "approval")
        _ = try await client.updateDeviceRights(id: device.id, .init(rights: .answer))
        await phone.refreshDeviceIdentity()
        XCTAssertEqual(phone.deviceRights, .answer)
        let accepted = await chat.decide(request, .approve)
        XCTAssertTrue(accepted)
        try await answer("write", conversation, chat)
        await mac.remove(device)
        await phone.refreshAll()
        guard case .unauthorized = phone.connectionIssue else { return XCTFail("Still authorized") }
        XCTAssertTrue(mac.phones.isEmpty)
    }

    func test12LostPhone() async throws {
        let client = try XCTUnwrap(phone.apiClient)
        let config = await client.currentConfig()
        await mac.lookForPhones()
        let device = try XCTUnwrap(mac.phones.first)
        XCTAssertTrue(device.connected)
        await mac.remove(device)
        await phone.refreshAll()
        guard case .unauthorized = phone.connectionIssue else { return XCTFail("Still authorized") }
        let lost = APIClient(config: config)
        do {
            _ = try await lost.fetchSessions()
            XCTFail("Removed phone came back")
        } catch APIError.unauthorized {}
        await lost.disconnect()
        await mac.lookForPhones()
        XCTAssertTrue(mac.phones.isEmpty)
        let listed = try await rows()
        XCTAssertTrue(listed.isEmpty)
    }
}
