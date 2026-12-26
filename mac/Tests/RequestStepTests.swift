import XCTest

@MainActor
final class RequestStepTests: XCTestCase {
    func testOpenGoesToTheRequestAndCreateGoesToTheForm() throws {
        let client = APIClient(config: .init(macName: "Test", lanURL: "http://127.0.0.1:9", token: "test"))
        let app = AppModel()
        let window = WindowModel(session: "s")
        let conversation = Conversation(id: "s", client: client, startedAt: nil)
        let session = try JSONDecoder().decode(SessionSummary.self, from: Data(#"{"id":"s"}"#.utf8))
        let now = Standing(session, conversation.socket, window, app)

        window.take(.init(.openRequest, "Open"), now, in: conversation, app)
        XCTAssertEqual(window.side, .request)
        window.take(.init(.pullRequest, "Create"), now, in: conversation, app)
        XCTAssertEqual(window.side, .changes)
        XCTAssertEqual(window.gitForm, .pullRequest)
    }
}
