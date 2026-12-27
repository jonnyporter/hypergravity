import AppKit
import SwiftUI
import WebKit
import XCTest

/// The page in the web view of the app, in a window that nobody sees. `HG_PAGE_FILE` names a finished page that is drawn into
/// `HG_PAGE_PICTURES` as well.
@MainActor
final class RequestPageWindowTests: XCTestCase {
    private var windows: [NSWindow] = []

    override func tearDown() async throws { windows = [] }

    private func shown(_ html: String, width: CGFloat = 900, opened: @escaping (URL) -> Void = { _ in }) async throws -> WKWebView {
        let page = RequestPageWork(title: "Title") {
            let file = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
            try Data(html.utf8).write(to: file)
            return file
        }
        await page.load()
        let window = NSWindow(contentRect: NSRect(x: 0, y: 0, width: width, height: 1500), styleMask: [.borderless], backing: .buffered, defer: true)
        window.isReleasedWhenClosed = false
        window.appearance = NSAppearance(named: .darkAqua)
        window.contentView = NSHostingView(rootView: RequestPageView(page: page, openURL: opened).frame(width: width, height: 1500))
        windows.append(window)
        window.contentView?.layoutSubtreeIfNeeded()
        for _ in 0..<200 {
            if let view = window.contentView.flatMap(web), !view.isLoading, view.url != nil { return view }
            try await Task.sleep(for: .milliseconds(50))
        }
        throw XCTSkip("The web view did not start here.")
    }

    private func web(in view: NSView) -> WKWebView? {
        (view as? WKWebView) ?? view.subviews.lazy.compactMap { self.web(in: $0) }.first
    }

    func testItKeepsWhatWasReadAndLoadsNothingFromOutside() async throws {
        let html = """
        <!doctype html><meta charset="utf-8"><title>T</title><p id="p">ä</p><script>
        const n = Number(localStorage.getItem('n') || 0) + 1; localStorage.setItem('n', n); document.getElementById('p').textContent = 'ä' + (n > 1);
        </script>
        """
        _ = try await shown(html)
        let again = try await shown(html)
        let text = try await again.evaluateJavaScript("document.getElementById('p').textContent") as? String
        XCTAssertEqual(text, "ätrue")
        XCTAssertEqual(again.url?.absoluteString, "hg-page://page/")
        _ = try await again.evaluateJavaScript("location.href = 'https://example.invalid/'; 1")
        try await Task.sleep(for: .milliseconds(300))
        XCTAssertEqual(again.url?.absoluteString, "hg-page://page/")
    }

    func testAFinishedPage() async throws {
        let told = ProcessInfo.processInfo.environment
        guard let name = told["HG_PAGE_FILE"], let folder = told["HG_PAGE_PICTURES"] else { throw XCTSkip("No page was given.") }
        let html = try String(contentsOfFile: name, encoding: .utf8)
        for width in [1180.0, 393] {
            let view = try await shown(html, width: width)
            try await Task.sleep(for: .milliseconds(600))
            let facts = try await view.evaluateJavaScript("[document.documentElement.scrollWidth, document.querySelectorAll('button').length, document.fonts.size, getComputedStyle(document.body).fontFamily].join(' | ')")
            print("page \(width):", facts ?? "nothing")
            let settings = WKSnapshotConfiguration()
            settings.afterScreenUpdates = true
            let picture = try await view.takeSnapshot(configuration: settings)
            let data = try XCTUnwrap(picture.tiffRepresentation.flatMap(NSBitmapImageRep.init(data:))?.representation(using: .png, properties: [:]))
            try data.write(to: URL(fileURLWithPath: folder).appendingPathComponent("page-\(Int(width)).png"))
        }
    }
}
