import Foundation
import Testing
@testable import Shared

@MainActor
struct RequestPageTests {
    @Test func onlyATouchedSafeLinkLeavesThePage() {
        func way(_ text: String, touched: Bool = true, main: Bool = true) -> RequestPageAddress.Way {
            RequestPageAddress.way(to: URL(string: text), isTouched: touched, isMainFrame: main)
        }
        #expect(way("hg-page://page/", touched: false) == .stay)
        #expect(way("hg-page://page/#file-3") == .stay)
        #expect(way("hg-page://page/", main: false) == .nowhere)
        #expect(way("hg-page://other/") == .nowhere)
        #expect(way("hg-page://page/other") == .nowhere)
        #expect(way("https://example.com/pull/7") == .outside(URL(string: "https://example.com/pull/7")!))
        #expect(way("https://example.com/pull/7", touched: false) == .nowhere)
        for bad in ["http://example.com", "file:///etc/hosts", "javascript:alert(1)", "hypergravity://pair", "https://name:word@example.com", "https:///x"] {
            #expect(way(bad) == .nowhere, "\(bad)")
        }
    }

    @Test func theFileIsNamedAfterItsTitle() {
        #expect(RequestPageWork.fileName("Refund orders: paid in parts/2") == "Refund-orders-paid-in-parts-2.html")
        #expect(RequestPageWork.fileName("../../etc") == "etc.html")
        #expect(RequestPageWork.fileName("Größe ändern") == "Größe-ändern.html")
        #expect(RequestPageWork.fileName(" … ") == "changes.html")
        #expect(RequestPageWork.fileName(String(repeating: "word ", count: 40)).count < 66)
    }

    @Test func aLateWebFailureCannotCoverTheNewPage() async throws {
        let page = RequestPageWork(title: "Changes") {
            let file = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
            try Data("change".utf8).write(to: file)
            return file
        }
        await page.load()
        let first = try #require(page.file)
        page.failedToDraw(first)
        #expect(page.problem == Copy.Docs.previewNotShown)
        await page.load()
        page.failedToDraw(first)
        #expect(page.problem == nil)
        #expect(page.file != first)
    }

    @Test func aPageIsKeptUntilTheNextOneIsThere() async throws {
        var answers: [Result<String, Error>] = [
            .success("one"), .failure(APIError.serverError(statusCode: 409, message: "No changes.")), .success("two"),
        ]
        let page = RequestPageWork(title: "Title") {
            let text = try answers.removeFirst().get()
            let file = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
            try Data(text.utf8).write(to: file)
            return file
        }
        await page.load()
        let first = try #require(page.file)
        #expect(try String(contentsOf: first, encoding: .utf8) == "one")
        #expect(first.lastPathComponent == "Title.html")
        await page.load()
        #expect(page.file == first)
        #expect(page.problem != nil)
        await page.load()
        #expect(page.problem == nil)
        #expect(try String(contentsOf: #require(page.file), encoding: .utf8) == "two")
        #expect(!FileManager.default.fileExists(atPath: first.path))
    }
}
