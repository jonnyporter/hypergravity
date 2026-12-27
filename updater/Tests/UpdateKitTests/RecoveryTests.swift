import CryptoKit
import Foundation
import XCTest
@testable import UpdateDelivery
@testable import UpdateKit

private final class Offline: URLProtocol, @unchecked Sendable {
    override class func canInit(with request: URLRequest) -> Bool { true }
    override class func canonicalRequest(for request: URLRequest) -> URLRequest { request }
    override func startLoading() {
        client?.urlProtocol(self, didFailWithError: URLError(.notConnectedToInternet))
    }
    override func stopLoading() {}
}

final class RecoveryTests: XCTestCase {
    private func configure(_ app: URL, in t: UpdateTrial, settings: [String: Any]) throws {
        let info = app.appending(path: "Contents/Info.plist")
        var plist = try t.policy.info(app)
        plist.merge(settings) { _, value in value }
        try PropertyListSerialization.data(fromPropertyList: plist, format: .xml, options: 0).write(to: info)
        try t.command("codesign", ["--force", "--sign", "-", "--timestamp=none", app.path])
    }

    private func install(_ t: UpdateTrial, _ data: Data, from source: UpdateSource) throws {
        let offer = try XCTUnwrap(t.store.offered(source))
        let input = try t.store.folder.file("partial", O_CREAT | O_EXCL | O_WRONLY)
        try input.write(contentsOf: data)
        try input.close()
        let step = try t.store.prepare(offer, from: source)
        try Exchange(t.store, source).run(step.change, start: { true })
        _ = try t.policy.check(t.installed, expected: step.version)
    }

    func testWithdrawalKeepsInstalledBuildUntilFix() throws {
        let t = try UpdateTrial()
        let prior = t.root.appending(path: "prior.zip")
        let folder = t.root.appending(path: "before")
        try t.files.createDirectory(at: folder, withIntermediateDirectories: false)
        let first = folder.appending(path: "Hypergravity.app")
        try t.files.copyItem(at: t.installed, to: first)
        try t.command("ditto", ["-c", "-k", "--norsrc", "--keepParent", first.path, prior.path])
        let archive = try t.archive()
        let bad = try t.list(data: archive)
        _ = try t.store.receive(bad, source: t.source())
        try install(t, archive, from: t.source())
        let running = t.source("2")
        _ = try t.store.receive(t.list(data: Data(contentsOf: prior), number: 2, build: "1"), source: running)
        XCTAssertNil(try t.store.offered(running, manual: true))
        XCTAssertThrowsError(try t.store.receive(bad, source: running))
        _ = try t.policy.check(t.installed, expected: running.running)
        try t.files.removeItem(at: t.other)
        try t.make(t.other, build: "3")
        let fix = try t.archive()
        _ = try t.store.receive(t.list(data: fix, number: 3, build: "3"), source: running)
        try install(t, fix, from: running)
    }

    func testMonthOffline() async throws {
        let t = try UpdateTrial()
        let source = t.source()
        let last = Date().addingTimeInterval(-31 * 86400)
        try t.store.change {
            $0.lastCheck = last
            $0.highest = 5
        }
        let saved = try t.store.state()
        let offline = UpdateDelivery(source) { _ in
            let config = URLSessionConfiguration.ephemeral
            config.protocolClasses = [Offline.self]
            return config
        }
        do {
            _ = try await offline.check(t.store, manual: false)
            XCTFail("Unexpected response")
        } catch UpdateFault.interrupted { }
        XCTAssertEqual(try t.store.state().lastCheck, saved.lastCheck)
        XCTAssertEqual(try t.store.state().highest, 5)
        _ = try t.policy.check(t.installed, expected: source.running)
        let data = try t.archive()
        XCTAssertThrowsError(try t.store.receive(t.list(data: data, number: 4), source: source))
        _ = try t.store.receive(t.list(data: data, number: 6), source: source)
        try install(t, data, from: source)
    }

    func testMovedServerStillNeedsTrustedList() throws {
        let t = try UpdateTrial()
        let stream = Transfer(limit: UpdateList.limit)
        let new = try XCTUnwrap(URL(string: "https://new.example.invalid/updates.json"))
        XCTAssertThrowsError(try stream.redirect(XCTUnwrap(URL(string: "http://new.example.invalid/updates.json"))))
        XCTAssertEqual(try stream.redirect(new).url, new)
        try configure(t.other, in: t, settings: ["HGUpdateURL": new.absoluteString])
        let data = try t.archive()
        let list = try t.list(data: data, url: "https://new.example.invalid/a.zip")
        let response = try XCTUnwrap(HTTPURLResponse(url: new, statusCode: 200, httpVersion: nil, headerFields: nil))
        try stream.begin(response)
        try stream.append(list)
        let bytes = try stream.finish()
        let stranger = try UpdateTrial()
        XCTAssertThrowsError(try t.store.receive(bytes, source: stranger.source()))
        _ = try t.store.receive(bytes, source: t.source())
        try install(t, data, from: t.source())
        XCTAssertEqual(try t.policy.info(t.installed)["HGUpdateURL"] as? String, new.absoluteString)
    }

    func testSpareBridgesActiveKeyChange() throws {
        let t = try UpdateTrial()
        let original = t.source()
        let spare = Curve25519.Signing.PrivateKey()
        let active = Curve25519.Signing.PrivateKey()
        let next = ["active": active.publicKey.rawRepresentation, "spare": spare.publicKey.rawRepresentation]
        let old = UpdateSource(url: original.url, keys: ["active": t.key.publicKey.rawRepresentation,
            "spare": spare.publicKey.rawRepresentation], running: original.running,
            number: original.number, codeHash: nil, policy: t.policy, location: t.installed)
        try configure(t.installed, in: t, settings: ["HGUpdateKeys": old.keys.mapValues { $0.base64EncodedString() }])
        try configure(t.other, in: t, settings: ["HGUpdateKeys": next.mapValues { $0.base64EncodedString() }])
        let data = try t.archive()
        let proposal = try UpdateList.verify(t.list(data: data), keys: old.keys)
        let envelope = try proposal.signed(by: ["active": active, "spare": spare])
        _ = try t.store.receive(envelope, source: old)
        try install(t, data, from: old)
        let keys = try XCTUnwrap(t.policy.info(t.installed)["HGUpdateKeys"] as? [String: String])
        XCTAssertEqual(keys, next.mapValues { $0.base64EncodedString() })
        let updated = UpdateSource(url: original.url, keys: next, running: t.source("2").running,
                                   number: proposal.number, codeHash: nil, policy: t.policy, location: t.installed)
        XCTAssertThrowsError(try t.store.receive(t.list(data: data, number: 2), source: updated))
        _ = try t.store.receive(envelope, source: updated)
    }
}
