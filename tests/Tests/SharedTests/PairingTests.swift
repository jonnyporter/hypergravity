import XCTest
@testable import Shared

/// What a phone reads from a code, and what it keeps.
final class PairingTests: XCTestCase {
    private let one = Base64URL.encodeNoPad(Data(repeating: 7, count: 32))
    private let two = Base64URL.encodeNoPad(Data(repeating: 9, count: 32))
    private let three = Base64URL.encodeNoPad(Data(repeating: 11, count: 32))

    /// As `new_pairing_code` in the helper writes it.
    private var link: String {
        "hypergravity://pair?lan=http%3A//192.168.1.24%3A8765&tailscale=&name=Work%20%26%20Play&server_id=mac-1"
            + "&mac=\(one)&invite=\(two)&wormhole=https%3A//relay.example&room=room-0123456789abcdef&proof=\(three)"
    }

    func testTheCode() throws {
        let config = try XCTUnwrap(ConnectionConfig.parsePairingURI(link))
        XCTAssertEqual(config.macName, "Work & Play")
        XCTAssertEqual(config.lanURL, "http://192.168.1.24:8765")
        XCTAssertNil(config.tailscaleURL)
        XCTAssertEqual(config.serverID, "mac-1")
        XCTAssertEqual(config.wormholeURL, "https://relay.example")
        XCTAssertEqual(config.wormholeKey, three)
        XCTAssertEqual(config.keys?.mac, Data(repeating: 7, count: 32))
        XCTAssertEqual(config.keys?.secret, Data(repeating: 9, count: 32))
        XCTAssertTrue(config.isConfigured)
        XCTAssertFalse(config.isThisMac)
        XCTAssertEqual(ActiveRoute.allCases.filter(config.isSetUp), [.lan, .wormhole])
        XCTAssertEqual(ConnectionConfig.parsePairingURI(link), config, "A second try is the same phone")
        XCTAssertFalse(ConnectionConfig.isFromOldMac(link))
    }

    func testCodesThatAreNotWhole() {
        for part in ["&mac=\(one)", "&invite=\(two)", "&proof=\(three)"] {
            XCTAssertNil(ConnectionConfig.parsePairingURI(link.replacingOccurrences(of: part, with: "")), part)
        }
        XCTAssertNil(ConnectionConfig.parsePairingURI(link + "&mac=\(three)"))
        XCTAssertNil(ConnectionConfig.parsePairingURI(link.replacingOccurrences(of: one, with: String(one.dropLast()))))
    }

    func testACodeFromAnOldMac() {
        let old = "hypergravity://pair?lan=http://192.168.1.24:8765&tailscale=&token=abc&name=Mac&server_id=mac-1"
        XCTAssertNil(ConnectionConfig.parsePairingURI(old))
        XCTAssertTrue(ConnectionConfig.isFromOldMac(old))
        XCTAssertFalse(ConnectionConfig.isFromOldMac("https://example.com/?token=abc"))
    }

    func testTheKeyOfAnOlderVersionOpensNothing() {
        let before = ConnectionConfig(macName: "Mac", lanURL: "http://192.168.1.24:8765", token: "abc")
        XCTAssertFalse(before.isConfigured)
        XCTAssertNil(before.keys)
    }

    func testPlainHTTPStaysOnThisMac() {
        XCTAssertTrue(ConnectionConfig(macName: "Mac", lanURL: "http://127.0.0.1:8765", token: "abc").isThisMac)
        for address in ["http://192.168.1.24:8765", "http://127.0.0.1.example.com:8765", "http://localhost.example:1", ""] {
            XCTAssertFalse(ConnectionConfig(macName: "Mac", lanURL: address, token: "abc").isThisMac, address)
        }
    }
}
