import CryptoKit
import Foundation
import Security
import XCTest
import UpdateKit

final class ListTests: XCTestCase {
    let key = Curve25519.Signing.PrivateKey()
    let json = """
    {"kind":"net.oovra.hypergravity.mac.updates","format":1,"number":17,"made":"2025-01-05T18:00:00Z",
    "release":{"version":"2.1.0","build":"20270105.1800","macos":"14.0","arch":["arm64"],
    "url":"https://example.org/a.zip","size":123456,"sha256":"\(String(repeating: "a", count: 64))",
    "notes":{"en":["Hello"]},"important":false}}
    """

    func wrap(_ text: String, prefix: Bool = true, change: String = "") throws -> Data {
        let bytes = Data((text + (change == "list" ? " " : "")).utf8)
        let domain = prefix ? "net.oovra.hypergravity.updates.v1\n" : ""
        var signature = try key.signature(for: Data((domain + text).utf8))
        if change == "signature" { signature[0] ^= 1 }
        let id = change == "wrapper" ? "b" : "a"
        return Data("""
        {"list":"\(bytes.base64EncodedString())","signatures":[{"key":"\(id)","signature":"\(signature.base64EncodedString())"}]}
        """.utf8)
    }

    func read(_ data: Data, highest: Int = 0) throws -> UpdateList {
        try UpdateList.verify(data, keys: ["a": key.publicKey.rawRepresentation], highest: highest)
    }

    func testEnvelope() throws {
        for change in ["list", "wrapper", "signature"] {
            XCTAssertThrowsError(try read(wrap(json, change: change)))
        }
        XCTAssertThrowsError(try read(wrap(json, prefix: false)))
        let good = try wrap(json)
        XCTAssertThrowsError(try read(Data(repeating: 32, count: 300_000) + good))
        let deep = String(repeating: "[", count: 10000) + String(repeating: "]", count: 10000)
        XCTAssertThrowsError(try read(Data(deep.utf8)))
        XCTAssertThrowsError(try read(wrap(json.replacingOccurrences(of: "false", with: "false,\"x\":\(deep)"))))
        let first = try read(good)
        let again = try read(good, highest: first.number)
        for list in [first, again] {
            XCTAssertEqual(try list.offer(running: "20270105.900", macOS: "14", arch: "arm64"), .update)
            XCTAssertEqual(try list.offer(running: "20270105.1801", macOS: "14", arch: "arm64"), .current)
            XCTAssertEqual(try list.offer(running: "1", macOS: "13", arch: "arm64"), .incompatible)
            XCTAssertEqual(try list.offer(running: "1", macOS: "14", arch: "x86_64"), .incompatible)
        }
        for build in ["1..2", "-2", "1a", "1.", ""] {
            XCTAssertThrowsError(try first.offer(running: build, macOS: "14", arch: "arm64"))
        }
    }

    func testWithdrawalBlocksReplayEvenWithoutAnUpdate() throws {
        let bad = try wrap(json)
        let withdrawal = try wrap(json.replacingOccurrences(of: ":17,", with: ":18,")
            .replacingOccurrences(of: "1800", with: "900"))
        let first = try read(bad)
        XCTAssertEqual(try first.offer(running: "20270105.900", macOS: "14", arch: "arm64"), .update)
        let latest = try read(withdrawal, highest: first.number)
        XCTAssertEqual(try latest.offer(running: "20270105.900", macOS: "14", arch: "arm64"), .current)
        XCTAssertThrowsError(try read(bad, highest: latest.number)) { XCTAssertEqual($0 as? ListError, .replay) }
    }

    func testClock() throws {
        let list = try wrap(json)
        let made = try XCTUnwrap(ISO8601DateFormatter().date(from: read(list).made))
        let keys = ["a": key.publicKey.rawRepresentation]
        XCTAssertNoThrow(try UpdateList.verify(list, keys: keys, now: made.addingTimeInterval(-172800)))
        XCTAssertThrowsError(try UpdateList.verify(list, keys: keys, now: made.addingTimeInterval(-172801)))
    }

    func testFields() throws {
        for (old, new) in [
            ("mac.updates", "ios.updates"), ("format\":1", "format\":2"),
            ("\"release\":", "\"release\":{},\"release\":"),
            ("\"number\":", "\"n\\u0075mber\":1,\"number\":"),
            ("https:", "http:"), ("example.org", "name@example.org"), ("example.org", "example.org:444"),
            ("123456", "0"), ("123456", "4294967297"), ("aaaa", "abc"),
            ("Hello", "a\\u0001"), ("Hello", "a\\u202e"), ("Hello", "a\\u200f"),
            ("Hello", String(repeating: "X", count: 201)), ("2025-", "2999-"),
            ("aaaa", "AAAA"), ("1800", "x"), ("2.1.0", "../a"),
        ] {
            let data = try wrap(json.replacingOccurrences(of: old, with: new))
            XCTAssertThrowsError(try read(data), new)
        }
    }

    func testRoundTrip() throws {
        let text = json.replacingOccurrences(of: "false", with: "false,\"extra\":[1]")
        let list = try read(wrap(text))
        let encoded = try list.signed(by: ["a": key, "b": .init()])
        XCTAssertEqual(try read(encoded).release.build, "20270105.1800")
        XCTAssertThrowsError(try UpdateList.verify(encoded, keys: [:]))
        XCTAssertThrowsError(try UpdateList.verify(encoded, keys: ["a": Curve25519.Signing.PrivateKey().publicKey.rawRepresentation]))
        XCTAssertGreaterThan(try Build("20270105.1800"), try Build("20270105.900"))
        XCTAssertEqual(try Build("1.01"), try Build("1.1"))
    }

    func testRotationAndBoundaries() throws {
        let spare = Curve25519.Signing.PrivateKey()
        let list = try read(wrap(json))
        let both = try list.signed(by: ["a": key, "offline": spare])
        XCTAssertEqual(try UpdateList.verify(both, keys: ["offline": spare.publicKey.rawRepresentation]).number, 17)
        let old = ["a": Curve25519.Signing.PrivateKey().publicKey.rawRepresentation,
                   "offline": spare.publicKey.rawRepresentation]
        XCTAssertEqual(try UpdateList.verify(both, keys: old).number, 17)
        XCTAssertThrowsError(try list.signed(by: [:]))
        let lines = Array(repeating: "\"a\"", count: 13).joined(separator: ",")
        XCTAssertThrowsError(try read(wrap(json.replacingOccurrences(of: "\"Hello\"", with: lines))))
        let flat = try wrap(json)
        let padded = flat + Data(repeating: 32, count: UpdateList.limit - flat.count)
        XCTAssertEqual(try read(padded).number, 17)
        XCTAssertThrowsError(try read(padded + Data([32])))
        let wrapper = String(decoding: flat, as: UTF8.self)
        let repeated = wrapper.replacingOccurrences(of: "\"list\":", with: "\"list\":\"\",\"list\":")
        XCTAssertThrowsError(try read(Data(repeated.utf8)))
        let future = try wrap(json.replacingOccurrences(of: "\"format\":1", with: "\"format\":2"))
        XCTAssertThrowsError(try read(future)) { XCTAssertEqual($0 as? ListError, .manual) }
        XCTAssertNotNil(UpdateRelease.secureURL("https://example.org:443/file"))
        for invalid in ["https://example.org:", "https://host:9999999999999999999999999/a", "https:///a", "https://@host/a"] {
            XCTAssertNil(UpdateRelease.secureURL(invalid), invalid)
        }
    }

    func testRequirement() throws {
        for mode in [UpdateRequirement.Mode.release, .development, .adHoc] {
            let text = try UpdateRequirement.text(team: mode == .adHoc ? "" : "ABCDEFGHIJ", bundleID: "net.example.test", mode: mode)
            var requirement: SecRequirement?
            XCTAssertEqual(SecRequirementCreateWithString(text as CFString, [], &requirement), errSecSuccess)
            XCTAssertEqual(text.contains("notarized"), mode == .release)
            XCTAssertEqual(text.contains("subject.OU"), mode != .adHoc)
        }
        XCTAssertThrowsError(try UpdateRequirement.text(team: "bad\"", bundleID: "net.example.test"))
    }
}
