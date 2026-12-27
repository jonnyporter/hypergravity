import XCTest

extension Journeys {
    func test05Clash() async throws {
        try repository(project)
        try await agent()
        try change("first\n")
        let (first, firstChat) = try await begin("first", copy: true)
        try await answer("first", first, firstChat)
        try await agree(first.id, .ready, "no_checks")
        try change("second\n")
        let (second, secondChat) = try await begin("second", copy: true)
        try await answer("second", second, secondChat)
        try await agree(second.id, .ready, "no_checks", count: 2)
        let both = try await agree(first.id, .ready, "no_checks", count: 2)
        let merged = await first.steps.run(.land, work: both)
        XCTAssertTrue(merged)
        try await agree(first.id, .done, "in_main", count: 2)
        XCTAssertEqual(try contents(project), "first\n")
        let clash = try await agree(second.id, .needsYou, "clash", count: 2)
        XCTAssertEqual(clash.next?.action, .fixClash)
        try change("first\nsecond\n")
        let fixing = await secondChat.steps.run(.fixClash, work: clash)
        XCTAssertTrue(fixing)
        let solved = try await agree(second.id, .ready, "no_checks", count: 2)
        let accepted = await secondChat.steps.run(.land, work: solved)
        XCTAssertTrue(accepted)
        try await agree(second.id, .done, "in_main", count: 2)
        XCTAssertEqual(try contents(project), "first\nsecond\n")
    }
}
