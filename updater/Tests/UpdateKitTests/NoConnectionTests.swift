import Foundation
import os
import XCTest
@testable import UpdateDelivery
@testable import UpdateKit

private final class Counter: URLProtocol, @unchecked Sendable {
    static let status = OSAllocatedUnfairLock(initialState: 0)
    static let requests = OSAllocatedUnfairLock(initialState: 0)

    override class func canInit(with request: URLRequest) -> Bool { true }
    override class func canonicalRequest(for request: URLRequest) -> URLRequest { request }
    override func startLoading() {
        Self.requests.withLock { $0 += 1 }
        let status = Self.status.withLock { $0 }
        if status > 0 {
            let reply = HTTPURLResponse(url: request.url!, statusCode: status, httpVersion: nil, headerFields: nil)!
            client?.urlProtocol(self, didReceive: reply, cacheStoragePolicy: .notAllowed)
            client?.urlProtocol(self, didLoad: Data("invalid".utf8))
            client?.urlProtocolDidFinishLoading(self)
            return
        }
        client?.urlProtocol(self, didFailWithError: URLError(.notConnectedToInternet))
    }
    override func stopLoading() {}
}

@MainActor
final class NoConnectionTests: XCTestCase {
    func testTerminalRenameWakesTheApp() async throws {
        let t = try UpdateTrial()
        let (events, listener) = AsyncStream<Void>.makeStream()
        let requests = try UpdateRequests(t.store) { listener.yield(()) }
        defer { withExtendedLifetime(requests) {} }
        try t.store.folder.store("request", "review")
        try await withThrowingTaskGroup(of: Void.self) { group in
            group.addTask { for await _ in events { return } }
            group.addTask { try await Task.sleep(for: .seconds(3)); throw UpdateFault.startup }
            try await group.next()
            group.cancelAll()
        }
    }

    func testTemporaryFailureKeepsTheOfferAndPartialDownload() async throws {
        defer { Counter.status.withLock { $0 = 0 } }
        for status in [403, 408, 429, 500, 503, 599, 404, 410, 200] {
            let t = try UpdateTrial()
            let source = t.source()
            let delivery = UpdateDelivery(source) { allow in
                let config = Transfer.configuration(allowCost: allow)
                config.protocolClasses = [Counter.self]
                return config
            }
            _ = try t.store.receive(t.list(data: Data([7, 8])), source: source)
            try t.store.folder.store("part", "partial")
            Counter.status.withLock { $0 = status }
            do { _ = try await delivery.check(t.store, manual: false); XCTFail() }
            catch { XCTAssertFalse(error is CancellationError) }
            let keep = [403, 408, 429].contains(status) || status >= 500
            XCTAssertEqual(try t.store.state().envelope != nil, keep, "HTTP \(status)")
            XCTAssertEqual(try t.store.folder.identity("partial") != nil, keep, "HTTP \(status)")
        }
    }

    func testBuiltByHandDoesNotConnectEvenForAManualCheck() async throws {
        let t = try UpdateTrial()
        let data = Data([7])
        let release = try t.store.receive(t.list(data: data), source: t.source()).release
        let configure: @Sendable (Bool) -> URLSessionConfiguration = { allow in
            let config = Transfer.configuration(allowCost: allow)
            config.protocolClasses = [Counter.self]
            return config
        }
        Counter.requests.withLock { $0 = 0 }
        let source = UpdateSource.current()
        XCTAssertNil(source)
        let manual = UpdateDelivery(source, configure: configure)
        for choice in [false, true] {
            do { _ = try await manual.check(t.store, manual: choice); XCTFail() }
            catch { XCTAssertEqual(error as? UpdateFault, .manual) }
            do { try await manual.download(release, storage: t.store, allowCost: choice) { _ in }; XCTFail() }
            catch { XCTAssertEqual(error as? UpdateFault, .changed) }
        }
        XCTAssertEqual(Counter.requests.withLock { $0 }, 0)
        let signed = UpdateDelivery(t.source(), configure: configure)
        do { _ = try await signed.check(t.store, manual: true); XCTFail() }
        catch { XCTAssertEqual(error as? UpdateFault, .interrupted) }
        XCTAssertEqual(Counter.requests.withLock { $0 }, 1)
    }
}
