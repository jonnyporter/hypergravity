import Foundation
import UpdateKit
import XCTest

final class FirstInstallTests: XCTestCase {
    @MainActor func testDecliningDoesNotAskAgainUntilRequested() async throws {
        let path = FileManager.default.temporaryDirectory.appending(path: "Applications/Hypergravity.app")
        var asked = false
        var count = 0
        let declined = try await FirstInstall.confirm(.install, destination: path, first: true, asked: asked) {
            asked = true
        } present: { proposal in
            count += 1
            XCTAssertTrue(asked)
            XCTAssertFalse(proposal.acceptsReturn)
            XCTAssertTrue(proposal.facts.contains(PathWords.short(path.path)))
            return false
        }
        XCTAssertFalse(declined)
        let again = try await FirstInstall.confirm(.install, destination: path, first: true, asked: asked) {
            XCTFail()
        } present: { _ in count += 1; return true }
        XCTAssertFalse(again)
        XCTAssertEqual(count, 1)
        let accepted = try await FirstInstall.confirm(.install, destination: path, first: false, asked: asked) {
            XCTFail()
        } present: { _ in true }
        XCTAssertTrue(accepted)
        let ready = Applications.Offer.open(UpdateVersion("2.1", "42"))
        let open = try await FirstInstall.confirm(ready, destination: path, first: false, asked: asked) {
            XCTFail()
        } present: { proposal in
            XCTAssertEqual(proposal.action, Copy.Updates.openCopy)
            XCTAssertEqual(proposal.title, Copy.Updates.openTitle("2.1"))
            XCTAssertFalse(proposal.acceptsReturn)
            return true
        }
        XCTAssertTrue(open)
    }
}
