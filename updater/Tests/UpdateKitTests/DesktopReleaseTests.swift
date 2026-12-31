import Foundation
import XCTest
@testable import UpdateKit

final class DesktopReleaseTests: XCTestCase {
    func testPublishedDownloadOnly() throws {
        func release(_ version: String, draft: Bool = false, preview: Bool = false, state: String = "uploaded",
                     suffix: String = "macos-arm64.dmg") throws -> DesktopRelease {
            let info: [String: Any] = ["tag_name": version, "draft": draft, "prerelease": preview,
                 "assets": [["name": "Hypergravity-" + version + "-" + suffix, "size": 42, "state": state,
                             "browser_download_url": "https://example.invalid/unsafe"]]]
            return try JSONDecoder().decode(DesktopRelease.self, from: JSONSerialization.data(withJSONObject: info))
        }
        for v in ["0.1.9", "0.1.10", "0.2.0-beta", "0.2.0/evil", "01.2.0", "1.2", "perigee-1.0.0"] {
            XCTAssertNil(try release(v).offer(after: "0.1.10"))
        }
        let tag = "0.2.0"
        XCTAssertNil(try release(tag, draft: true).offer(after: "0.1.9"))
        XCTAssertNil(try release(tag, preview: true).offer(after: "0.1.9"))
        XCTAssertNil(try release(tag, state: "open").offer(after: "0.1.9"))
        XCTAssertNil(try release(tag, suffix: "source.tar.gz").offer(after: "0.1.9"))
        XCTAssertEqual(try release("0.1.10").offer(after: "0.1.9")?.download.absoluteString,
            "https://github.com/jonnyporter/hypergravity/releases/download/0.1.10/Hypergravity-0.1.10-macos-arm64.dmg")
    }
}
