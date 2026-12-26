import XCTest

@MainActor
final class GlanceWriterTests: XCTestCase {
    private final class Memory: WidgetConnectionStoring, @unchecked Sendable {
        var value: WidgetConnectionCredentials?
        func load() -> WidgetConnectionCredentials? { value }
        func save(_ credentials: WidgetConnectionCredentials) throws { value = credentials }
        func clear() throws { value = nil }
    }

    func testWidgetRefreshCoalescesAndPreservesLastSuccess() async throws {
        let suite = UUID().uuidString
        let defaults = try XCTUnwrap(UserDefaults(suiteName: suite))
        defer { defaults.removePersistentDomain(forName: suite) }
        let store = GlanceSnapshotStore(defaults: defaults)
        let credentials = Memory()
        var calls = 0
        let writer = GlanceWriter(store: store, credentials: credentials, reload: {}) {
            calls += 1
            guard calls == 1 else { throw APIError.notConfigured }
            return GlanceSnapshot(updatedAt: 100, counts: .init(needsYou: 2))
        }
        let settings = WidgetConnectionCredentials(loopbackPort: 51515, token: "private-test-token", serverID: "a")
        writer.connect(settings)
        XCTAssertEqual(credentials.load(), settings)
        let now = Date(timeIntervalSince1970: 100)
        writer.update(now: now)
        writer.update(now: now, force: true)
        await writer.task?.value
        writer.update(now: now.addingTimeInterval(14))
        await writer.task?.value
        XCTAssertEqual(calls, 1)
        XCTAssertEqual(store.load()?.counts.needsYou, 2)
        let data = try XCTUnwrap(defaults.data(forKey: GlanceSnapshotStore.snapshotKey))
        XCTAssertFalse(String(decoding: data, as: UTF8.self).contains(settings.token))
        writer.update(now: now.addingTimeInterval(15))
        await writer.task?.value
        XCTAssertEqual(calls, 2)
        XCTAssertEqual(store.load()?.lastFailedAt, 115)
        XCTAssertEqual(store.load()?.counts.needsYou, 2)
        writer.connect(.init(loopbackPort: 51516, token: "new-token", serverID: "b"))
        XCTAssertNil(store.load())
        writer.disconnect()
        XCTAssertNil(credentials.load())
        writer.connect(.init(macName: "Other", lanURL: "https://example.invalid", token: "t",
                             serverID: "b", loopbackPort: 51516))
        XCTAssertNil(credentials.load())
    }

    func testOldHelperCannotReplaceNewSnapshot() async throws {
        let suite = UUID().uuidString
        let defaults = try XCTUnwrap(UserDefaults(suiteName: suite))
        defer { defaults.removePersistentDomain(forName: suite) }
        let store = GlanceSnapshotStore(defaults: defaults)
        var resume: CheckedContinuation<GlanceSnapshot, Never>?
        let writer = GlanceWriter(store: store, credentials: Memory(), reload: {}) {
            await withCheckedContinuation { resume = $0 }
        }
        writer.connect(.init(loopbackPort: 51517, token: "old", serverID: "a"))
        writer.update()
        let old = writer.task
        while resume == nil { await Task.yield() }
        writer.connect(.init(loopbackPort: 51518, token: "new", serverID: "b"))
        resume?.resume(returning: GlanceSnapshot(updatedAt: 200))
        await old?.value
        XCTAssertNil(store.load())
    }
}
