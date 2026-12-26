import XCTest
@testable import Phone

extension ContractTests {
    func testComments() async throws {
        let id = try await make()
        let comment = try await api.createLineComment(sessionID: id, .init(
            path: "notes.txt", line: 1, side: .context, excerpt: "Read me", body: "Check"
        ))
        XCTAssertEqual(comment.side, .context)
        let updated = try await api.updateLineComment(sessionID: id, commentID: comment.id, body: "Checked")
        XCTAssertEqual(updated.body, "Checked")
        try await api.deleteLineComment(sessionID: id, commentID: comment.id)
    }
}
