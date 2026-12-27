import XCTest

extension Journeys {
    func test20Correction() async throws {
        try await agent()
        let rule = "Use single quotes in tests."
        let client = try XCTUnwrap(mac.client)
        let (first, chat) = try await begin(rule)
        try await answer(rule, first, chat)
        let suggestion = try await client.createRuleSuggestion(.init(source: .correction, projectPath: project.path,
            target: .agentsMD, sentence: rule, draftContent: "- " + rule))
        let offers = try await chat.client.fetchRuleSuggestions(path: project.path)
        let shown = try XCTUnwrap(offers.first { $0.id == suggestion.id })
        _ = try await client.acceptRuleSuggestion(id: shown.id, .init(expectedHash: shown.currentHash))
        let (next, remote) = try await begin("quote example")
        try await answer("print('example')", next, remote)
        try await agree(next.id, .ready, "answered", count: 2)
    }
}
