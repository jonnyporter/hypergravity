import SwiftUI
import XCTest

extension PictureBookTests {
    func testReviewPages() async throws {
        guard ProcessInfo.processInfo.environment["HG_NEW_PICTURES"] != nil else { return }
        try Self.registerFonts()
        let request = RequestPageWork(title: "Review") { throw APIError.serverError(statusCode: 404, message: "") }
        for scene in ["loading", "missing"] {
            if scene == "missing" { await request.load() }
            for phone in [false, true] {
                try drawPage("request-" + scene, phone: phone) { RequestPageView(page: request) { _ in } }
            }
        }
    }
}
