import XCTest
import Foundation

final class ThisMacTests: XCTestCase {
    @MainActor func testStorageReviews() {
        func review(_ kind: String) -> Sure? {
            Sure.draft(method: "POST", path: "/api/storage", body: Data(#"{"kind":"\#(kind)"}"#.utf8))
        }
        XCTAssertNil(review("conversations"))
        XCTAssertEqual(review("kept")?.destructive, true)
        XCTAssertEqual(review("checkpoints")?.action, Copy.List.packGit)
    }

    @MainActor func testSizesAndOlderRecords() throws {
        XCTAssertTrue(SettingsPage.allCases.contains(.thisMac))
        let data = Data(#"""
        {"conversations":100,"kept":20,"projects":[
            {"path":"/one","copies":{"total_bytes":7},"checkpoints":4},
            {"path":"/two","copies":{"total_bytes":12}}
        ]}
        """#.utf8)
        let report = try JSONDecoder().decode(MacStorage.self, from: data)
        XCTAssertEqual(report.copies, 19)
        XCTAssertEqual(report.checkpoints, 4)
        XCTAssertNil(report.projects.last?.copies.clearRequest(path: "/two", confirmed: true))
    }
}
