import XCTest

@MainActor
final class MessageDraftWindowTests: XCTestCase {
    func testChangingProjectsRestoresEachMessage() {
        let a = UUID().uuidString
        let b = UUID().uuidString
        defer {
            MessageDrafts.shared.put(MessageDrafts.project(a), "")
            MessageDrafts.shared.put(MessageDrafts.project(b), "")
        }
        let window = WindowModel()
        window.new.folder = a
        window.new.text = "first"
        window.new.pictures = ["photo"]
        window.new.folder = b
        XCTAssertEqual(window.new.text, "")
        XCTAssertTrue(window.new.pictures.isEmpty)
        window.new.text = "second"
        window.new.folder = a
        XCTAssertEqual(window.new.text, "first")
        XCTAssertEqual(window.new.pictures, ["photo"])
        let reopened = WindowModel()
        reopened.new.folder = b
        XCTAssertEqual(reopened.new.text, "second")
    }
}
