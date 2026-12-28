import SwiftUI
import XCTest

@MainActor
final class PermissionGuideTests: XCTestCase {
    func testOnlyAnOptedInPairedPhoneKeepsPower() throws {
        let defaults = try TestDefaults.make(in: self)
        let app = AppModel(preferences: Preferences(defaults: defaults))
        XCTAssertTrue(app.preferences.offeredPermissions)
        app.setConnectedForTesting(true)
        app.setPhonesForTesting([PairedPhone(id: "p", name: "Phone")])
        XCTAssertFalse(app.reachableWhilePaired)
        app.preferences.awakeForPhone = true
        XCTAssertTrue(app.reachableWhilePaired)
        XCTAssertTrue(Preferences(defaults: defaults).awakeForPhone)
        let mac = #"{"kind":"mac","id":"m","name":"Mac","model":"Mac","app":"1","paired_at":"","last_seen":"","connected":true}"#
        app.setPhonesForTesting([try JSONDecoder().decode(PairedPhone.self, from: Data(mac.utf8))])
        XCTAssertFalse(app.reachableWhilePaired)
        app.setPhonesForTesting([])
        XCTAssertFalse(app.reachableWhilePaired)
    }

    func testItsWindowNeverKeepsTheAppFromClosing() async throws {
        let app = AppModel(preferences: Preferences(defaults: try TestDefaults.make(in: self)))
        let guide = PermissionGuide(SamplePermissions())
        defer { guide.cancel() }
        let window = NSWindow(contentRect: .zero, styleMask: .borderless, backing: .buffered, defer: true)
        XCTAssertTrue(window.preventsApplicationTerminationWhenModal)
        window.contentView = NSHostingView(rootView: MacPermissionSheet(guide: guide) {}.environment(app))
        for _ in 0..<100 where window.preventsApplicationTerminationWhenModal { try await Task.sleep(for: .milliseconds(10)) }
        XCTAssertFalse(window.preventsApplicationTerminationWhenModal)
    }

    func testNoFolderIsListedUntilRequested() async throws {
        let defaults = try TestDefaults.make(in: self)
        let folders = FolderPermissions(defaults: defaults)
        let keys = ["desktop", "documents", "downloads", "one", "two"]
        folders.update(keys)
        var seen: [String] = []
        func list(_ key: String) -> Bool {
            XCTAssertTrue(defaults.bool(forKey: "Permission.folder." + key))
            seen.append(key)
            return key != "two"
        }
        _ = await folders.check(nil, list: list)
        XCTAssertTrue(seen.isEmpty)
        for item: AccessItem in [.desktop, .documents, .downloads, .drives, .drives] {
            _ = await folders.check(item, list: list)
        }
        XCTAssertEqual(seen, keys)
        var report = AccessReport()
        folders.add(to: &report)
        XCTAssertEqual(report.missing, [.drives])
        let later = FolderPermissions(defaults: defaults)
        later.update(keys + ["new"])
        seen = []
        _ = await later.check(nil, list: list)
        XCTAssertEqual(seen, keys)
    }
}
