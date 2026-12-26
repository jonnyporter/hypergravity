import XCTest

@MainActor
final class ExternalRequestTests: XCTestCase {
    func testAQuestionCanArriveBeforeThereAreSessions() throws {
        let data = Data(#"""
        {"external_requests":[
            {"id":"1","kind":"ask_person","status":"pending","project_path":"/test",
             "prompt":"Which fruit?","options":["Pear"],"created_at":"2026-01-15T10:20:00Z"},
            {"id":"2","kind":"future","status":"pending","project_path":"/test",
             "prompt":"Unknown","options":[],"created_at":"2026-01-15T10:21:00Z"}
        ]}
        """#.utf8)
        let app = AppModel()
        app.take([], try JSONDecoder().decode(PendingWork.self, from: data))
        XCTAssertEqual(app.externalRequests.map(\.prompt), ["Which fruit?"])
        app.take([], PendingWork())
        XCTAssertTrue(app.externalRequests.isEmpty)
    }
}
