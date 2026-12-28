import Security
import XCTest

@MainActor final class ScreenKeeperTests: XCTestCase {
    final class Storage: ScreenStorage {
        var entries: [String: [String: ScreenDecision]] = [:]
        var available = true

        func read(server: String) throws -> [String: ScreenDecision] {
            guard available else { throw ScreenKeychain.Failure.unavailable }
            return entries[server] ?? [:]
        }

        func write(_ saved: [String: ScreenDecision], server: String) {
            entries[server] = saved
        }
    }

    private func decision(_ id: String, _ mode: String = "see") -> ScreenDecision {
        ScreenDecision(device: id, mode: mode, key: Data(repeating: 1, count: 65), when: 1, epoch: String(repeating: "a", count: 32))
    }

    func testPrivateGroupOnly() throws {
        let shared = "TEAM.net.oovra.hypergravity.shared"
        let group = "TEAM.net.oovra.hypergravity.mac.screen"
        XCTAssertThrowsError(try ScreenKeychain.query(server: "one", groups: [shared]))
        let query = try ScreenKeychain.query(server: "one", groups: [shared, group])
        XCTAssertEqual(query[kSecAttrAccessGroup] as? String, group)
        XCTAssertEqual(query[kSecUseDataProtectionKeychain] as? Bool, true)
        XCTAssertEqual(query[kSecAttrSynchronizable] as? Bool, false)
    }

    func testOnlyRememberedPhonesOfThisHelperAreRestored() async {
        let storage = Storage(), keeper = ScreenKeeper(storage: storage)
        keeper.open(server: "one")
        keeper.remember(decision("a", "control"), device: "a", mode: "control")
        keeper.remember(decision("b"), device: "b", mode: "see")
        keeper.forget("b")
        let next = ScreenKeeper(storage: storage)
        next.open(server: "two")
        await next.restore { _ in XCTFail(); return false }
        next.open(server: "one")
        await next.restore { _ in throw CancellationError() }
        var sent: [ScreenDecision] = []
        await next.restore { sent.append($0); return true }
        XCTAssertEqual(sent, [decision("a", "control")])
        next.retain(["b"])
        XCTAssertEqual(storage.entries["one"], [:])
    }

    func testRevocationAndRacingChoice() async {
        let storage = Storage(), keeper = ScreenKeeper(storage: storage)
        keeper.open(server: "one")
        keeper.remember(decision("a"), device: "a", mode: "see")
        await keeper.restore { _ in
            keeper.remember(self.decision("a", "control"), device: "a", mode: "control")
            return false
        }
        XCTAssertEqual(storage.entries["one"]?["a"]?.mode, "control")
        await keeper.restore { _ in false }
        XCTAssertEqual(storage.entries["one"], [:])
        storage.available = false
        keeper.open(server: "two")
        keeper.remember(decision("a"), device: "a", mode: "see")
        XCTAssertFalse(keeper.persistent)
        await keeper.restore { _ in XCTFail(); return false }
        XCTAssertNil(storage.entries["two"])
    }
}
