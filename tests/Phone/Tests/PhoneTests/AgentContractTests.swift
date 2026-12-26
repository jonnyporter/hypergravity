import XCTest
@testable import Phone

/// The Mac settings methods are private to AppModel. Use their request factories and reply types here.
extension ContractTests {
    func testAccounts() async throws {
        _ = try await api.fetchAgents(again: true)
        let body = try AddAccountRequest.make(kind: "codex", label: " Work ").get()
        let route = "/api/agents/accounts"
        let account: AgentInfo = try await api.send(method: "POST", path: route, body: body, timeout: 20)
        XCTAssertEqual(account.parentID, "codex")
        XCTAssertEqual(account.label, "Work")
        let signing = try await api.signIn(agent: account.id)
        XCTAssertEqual(signing.signIn?.state, "waiting")
        let stopped = try await api.stopSigningIn(agent: account.id)
        XCTAssertNil(stopped.signIn)
        let removed: DeleteAgentResponse = try await api.send(
            method: "DELETE", path: "\(route)/\(account.id)", timeout: 20
        )
        XCTAssertTrue(removed.deleted)
        XCTAssertNotNil(removed.envDir)

        let program = helper.folder.appendingPathComponent("programs/agy").path
        let acp = try AddACPRequest.make(name: "Orchard", command: program, argsText: "").get()
        let custom: AgentInfo = try await api.send(method: "POST", path: "/api/agents/acp", body: acp, timeout: 20)
        XCTAssertEqual(custom.name, "Orchard")
        XCTAssertEqual(custom.kind, .acp)
        let gone: DeleteAgentResponse = try await api.send(
            method: "DELETE", path: "/api/agents/acp/\(custom.id)", timeout: 20
        )
        XCTAssertTrue(gone.deleted)
    }

    func testAgentEndpoint() async throws {
        let route = "/api/agents/endpoints"
        let url = "https://example.test/a"
        let create = try AddEndpointRequest.make(
            name: "Orchard", endpointProtocol: .openai, baseURL: url + "/v1", defaultModel: "pear",
            extraModelsText: "apple", apiKey: "sample"
        ).get()
        let added: AgentInfo = try await api.send(method: "POST", path: route, body: create, timeout: 20)
        XCTAssertEqual(added.baseURL, url)
        XCTAssertTrue(added.hasKey)
        XCTAssertEqual(added.endpointProtocol, .openai)
        XCTAssertTrue(added.models.contains { $0.id == "apple" })
        let edit = try UpdateEndpointRequest.make(
            name: "Fruit", endpointProtocol: .openai, baseURL: url, defaultModel: "apple",
            extraModelsText: "pear", apiKey: "", clearKey: false
        ).get()
        let path = "\(route)/\(added.id)"
        let changed: AgentInfo = try await api.send(method: "PATCH", path: path, body: edit, timeout: 20)
        XCTAssertEqual(changed.defaultModel, "apple")
        XCTAssertTrue(changed.hasKey)
        let result: EndpointTestResponse = try await api.send(method: "POST", path: path + "/test", timeout: 20)
        XCTAssertTrue(result.ok)
        XCTAssertEqual(result.models, ["pear"])
        XCTAssertEqual(changed.state, .ready)
        let session = try await api.createSession(.init(
            title: "Basket", workspacePath: self.path, agentID: changed.id, modelID: "apple",
            reasoningEffort: .medium, agentMode: .ask, contextLength: 8192, autoApprove: false
        ))
        let socket = SessionSocket(sessionID: session.id, apiClient: api)
        socket.start()
        defer { socket.disconnect() }
        try await wait("endpoint history") { socket.hasHistory }
        let sent = await socket.sendMessage(content: "Count them", images: [])
        XCTAssertTrue(sent)
        try await wait("endpoint reply") { socket.lastRun != nil && socket.agentState == .idle }
        XCTAssertEqual(socket.messages.last?.content, "Four pears")
        let gone: DeleteAgentResponse = try await api.send(method: "DELETE", path: path, timeout: 20)
        XCTAssertTrue(gone.deleted)
    }

    func testExternalMCP() async throws {
        let path = "/api/agents/mcp"
        let before: ExternalMCPState = try await api.send(method: "GET", path: path, timeout: 10)
        XCTAssertFalse(before.enabled)
        XCTAssertFalse(before.tools.isEmpty)
        let change = ExternalMCPUpdateRequest(enabled: false)
        let after: ExternalMCPState = try await api.send(method: "PATCH", path: path, body: change, timeout: 10)
        XCTAssertEqual(after.tools, before.tools)
        let rotated: ExternalMCPRotateResponse = try await api.send(method: "POST", path: path + "/rotate", timeout: 10)
        XCTAssertNil(rotated.state)
    }
}
