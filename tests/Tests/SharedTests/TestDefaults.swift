import Foundation

/// Creates an isolated `UserDefaults` suite and deletes its domain and plist file on cleanup.
enum TestDefaults {
    static func with<T>(
        name: String = "net.oovra.hypergravity.tests.\(UUID().uuidString)",
        _ body: (UserDefaults) throws -> T
    ) rethrows -> T {
        let (defaults, cleanUp) = make(name: name)
        defer { cleanUp() }
        return try body(defaults)
    }

    static func make(
        name: String = "net.oovra.hypergravity.tests.\(UUID().uuidString)"
    ) -> (defaults: UserDefaults, cleanUp: () -> Void) {
        guard let defaults = UserDefaults(suiteName: name) else {
            preconditionFailure("Could not create UserDefaults suite \(name)")
        }
        defaults.removePersistentDomain(forName: name)
        return (defaults, { cleanUp(defaults, name: name) })
    }

    static func cleanUp(_ defaults: UserDefaults, name: String) {
        defaults.removePersistentDomain(forName: name)
        defaults.synchronize()
        let plist = URL(fileURLWithPath: NSHomeDirectory())
            .appendingPathComponent("Library/Preferences/\(name).plist")
        try? FileManager.default.removeItem(at: plist)
    }
}
