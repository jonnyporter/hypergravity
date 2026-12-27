import XCTest

extension Journeys {
    func test25ManySessions() async throws {
        try await agent()
        var more: [APIClient] = []
        let client = try XCTUnwrap(mac.client)
        for _ in 0..<4 {
            let code = try await client.makePairingCode()
            var config = try XCTUnwrap(ConnectionConfig.parsePairingURI(code.link))
            config.lanURL = "http://[::1]:\(port)"
            config.tailscaleURL = ""
            let device = APIClient(config: config)
            _ = try await device.probeFastestRoute()
            _ = try await device.fetchSessions()
            more.append(device)
        }
        let all = try await client.fetchPhones()
        XCTAssertEqual(all.phones.count, 5)
        let list = try await rows()
        XCTAssertEqual(list.count, 200)
        XCTAssertEqual(Set(list.map(\.workspacePath)).count, 40)
        let start = ContinuousClock.now
        try await handoff(count: 201)
        let switched = ContinuousClock.now
        try await permissions(count: 201)
        print("Handoff \(start.duration(to: switched)), permissions \(switched.duration(to: .now))")
        for device in more { await device.disconnect() }
    }
}
