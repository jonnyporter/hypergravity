import Foundation
import XCTest

/// Creates an isolated `UserDefaults` suite and deletes its domain and plist file on teardown.
enum TestDefaults {
    static func make(
        name: String = "net.oovra.hypergravity.mac.tests.\(UUID().uuidString)",
        in testCase: XCTestCase,
        file: StaticString = #filePath,
        line: UInt = #line
    ) throws -> UserDefaults {
        let defaults = try XCTUnwrap(UserDefaults(suiteName: name), file: file, line: line)
        defaults.removePersistentDomain(forName: name)
        testCase.addTeardownBlock {
            cleanUp(defaults, name: name)
        }
        return defaults
    }

    static func cleanUp(_ defaults: UserDefaults, name: String) {
        defaults.removePersistentDomain(forName: name)
        defaults.synchronize()
        let plist = URL(fileURLWithPath: NSHomeDirectory())
            .appendingPathComponent("Library/Preferences/\(name).plist")
        try? FileManager.default.removeItem(at: plist)
    }
}
