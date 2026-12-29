import Foundation
import os
import XCTest
@testable import UpdateDelivery
@testable import UpdateKit

final class FetchTests: XCTestCase {
    private let url = URL(string: "https://example.invalid/app.zip")!

    private func response(_ status: Int = 200, _ headers: [String: String] = [:]) throws -> HTTPURLResponse {
        try XCTUnwrap(HTTPURLResponse(url: url, statusCode: status, httpVersion: "HTTP/1.1", headerFields: headers))
    }

    private func release(_ size: Int) -> UpdateRelease {
        UpdateRelease(version: "1.2", build: "3", macos: "14", arch: ["arm64"], url: url.absoluteString,
                      size: size, sha256: String(repeating: "1", count: 64), notes: [:], important: false)
    }

    private func folder() throws -> UpdateFolder {
        let root = try UpdateTrial.temporary()
        try FileManager.default.createDirectory(at: root, withIntermediateDirectories: false, attributes: [.posixPermissions: 0o700])
        addTeardownBlock { try FileManager.default.removeItem(at: root) }
        return try UpdateFolder(root)
    }

    func testTooMuchTooLittleEmptyAndSlow() throws {
        for count in [0, 3, 5] {
            let file = try Transfer(archive: release(4), dir: folder(), progress: { _ in })
            try file.begin(response())
            if count > 4 {
                XCTAssertThrowsError(try file.append(Data(count: count)))
            } else {
                try file.append(Data(count: count))
                XCTAssertThrowsError(try file.finish())
            }
        }
        let start = SuspendingClock.now
        let stream = Transfer(limit: 100)
        try stream.begin(response(), now: start)
        for n in 1..<30 { try stream.append(Data([1]), now: start.advanced(by: .seconds(n))) }
        XCTAssertThrowsError(try stream.append(Data([1]), now: start.advanced(by: .seconds(30))))
        let list = Transfer(limit: UpdateList.limit)
        XCTAssertThrowsError(try list.begin(response(200, ["Content-Length": "262145"])))
    }

    func testCostPrivacyAndRedirects() throws {
        let stream = Transfer(limit: 100)
        let config = Transfer.configuration(allowCost: false)
        XCTAssertFalse(config.allowsConstrainedNetworkAccess || config.allowsExpensiveNetworkAccess)
        XCTAssertNil(config.httpCookieStorage)
        XCTAssertNil(config.urlCredentialStorage)
        XCTAssertEqual(try stream.request(url).value(forHTTPHeaderField: "User-Agent"), "Updater")
        XCTAssertThrowsError(try stream.redirect(URL(string: "http://example.invalid")!))
        for _ in 0..<4 { _ = try stream.redirect(url) }
        XCTAssertThrowsError(try stream.redirect(url))
    }

    func testInterruptedRangeAndChangedFile() throws {
        for changed in [false, true] {
            let dir = try folder()
            let one = try Transfer(archive: release(4), dir: dir, progress: { _ in })
            try one.begin(response(200, ["ETag": "\"a\""]))
            try one.append(Data([1, 2]))
            let next = try Transfer(archive: release(4), dir: dir, progress: { _ in })
            let request = try next.request(url)
            XCTAssertEqual(request.value(forHTTPHeaderField: "Range"), "bytes=2-")
            XCTAssertEqual(request.value(forHTTPHeaderField: "If-Range"), "\"a\"")
            if changed {
                try next.begin(response(200, ["ETag": "\"b\""]))
                try next.append(Data([9, 8]))
            } else {
                try next.begin(response(206, ["Content-Range": "bytes 2-3/4", "ETag": "\"a\""]))
            }
            try next.append(Data([3, 4]))
            _ = try next.finish()
            XCTAssertEqual(try dir.file("partial").readToEnd(), changed ? Data([9, 8, 3, 4]) : Data([1, 2, 3, 4]))
        }
        let unwanted = try Transfer(archive: release(4), dir: folder(), progress: { _ in })
        XCTAssertThrowsError(try unwanted.begin(response(206, ["Content-Range": "bytes 0-3/4"])))
    }

    func testNoSymlinkOrHardLinkAtDownload() throws {
        let dir = try folder()
        let fm = FileManager.default
        let other = dir.url.appending(path: "other"), file = dir.url.appending(path: "partial")
        try Data([1]).write(to: other)
        try fm.createSymbolicLink(at: file, withDestinationURL: other)
        XCTAssertThrowsError(try Transfer(archive: release(4), dir: dir, progress: { _ in }))
        try fm.removeItem(at: file)
        try fm.linkItem(at: other, to: file)
        XCTAssertThrowsError(try dir.file("partial", O_WRONLY))
        XCTAssertEqual(try Data(contentsOf: other), Data([1]))
    }

    func testTraversalEvenInOneOfTheTwoHeaders() throws {
        let trial = try UpdateTrial()
        let ordinary = try trial.archive()
        for bad in ["../traversal.app", "WrongFolderX.app"] {
            var data = ordinary
            let original = Data("Hypergravity.app".utf8)
            let replacement = Data(bad.utf8)
            XCTAssertEqual(original.count, replacement.count)
            data.replaceSubrange(try XCTUnwrap(data.range(of: original)), with: replacement)
            XCTAssertThrowsError(try trial.stage(data))
        }
        let second = trial.root.appending(path: "Other.app")
        try trial.files.copyItem(at: trial.other, to: second)
        let both = trial.root.appending(path: "both.zip")
        try trial.command("zip", ["-qr", both.path, "Hypergravity.app", "Other.app"])
        XCTAssertThrowsError(try trial.stage(Data(contentsOf: both)))
    }

    func testProgressIsThrottledByTimeDeltaAndCompletion() throws {
        let reported = OSAllocatedUnfairLock<[Int]>(initialState: [])
        let total = 600_000
        let transfer = try Transfer(archive: release(total), dir: folder(), progress: { value in
            reported.withLock { $0.append(value) }
        })
        let start = SuspendingClock.now
        try transfer.begin(response(), now: start)

        // First chunk reports immediately.
        try transfer.append(Data(count: 100), now: start)
        XCTAssertEqual(reported.withLock { $0 }, [100])

        // Rapid small chunks under 100 ms and under 256 KiB are suppressed.
        try transfer.append(Data(count: 1_000), now: start.advanced(by: .milliseconds(20)))
        try transfer.append(Data(count: 2_000), now: start.advanced(by: .milliseconds(99)))
        XCTAssertEqual(reported.withLock { $0 }, [100])

        // Reaching 100 ms emits.
        try transfer.append(Data(count: 100), now: start.advanced(by: .milliseconds(100)))
        XCTAssertEqual(reported.withLock { $0 }, [100, 3_200])

        // Reaching 256 KiB delta before 100 ms emits.
        try transfer.append(Data(count: 262_144), now: start.advanced(by: .milliseconds(120)))
        XCTAssertEqual(reported.withLock { $0 }, [100, 3_200, 265_344])

        // Completion always emits even right after a prior report.
        try transfer.append(Data(count: total - 265_344), now: start.advanced(by: .milliseconds(121)))
        _ = try transfer.finish()
        XCTAssertEqual(reported.withLock { $0.last }, total)
    }
}
