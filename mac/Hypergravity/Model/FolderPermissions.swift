import Foundation

@MainActor
final class FolderPermissions {
    private let defaults: UserDefaults
    private var keys: [String] = []
    private var given: [String: Bool] = [:]
    private var pending: Set<String> = []
    private static let home = ["desktop", "documents", "downloads"]

    init(defaults: UserDefaults) { self.defaults = defaults }

    func update(_ keys: [String]) {
        self.keys = keys
        given = given.filter { keys.contains($0.key) }
    }

    private func targets(_ item: AccessItem) -> [String] {
        keys.filter { item == .drives ? !Self.home.contains($0) : $0 == item.rawValue }
    }

    func add(to report: inout AccessReport) {
        for item: AccessItem in [.desktop, .documents, .downloads, .drives] {
            let folders = targets(item)
            if !folders.isEmpty { report[item] = folders.allSatisfy { given[$0] == true } }
        }
    }

    /// Returns true when the only remaining choice is in Settings.
    func check(_ item: AccessItem?, list: (String) async throws -> Bool) async -> Bool {
        var asked = false
        var refused = false
        for key in item.map(targets) ?? keys {
            guard !Task.isCancelled else { break }
            let marker = "Permission.folder." + key
            let known = defaults.bool(forKey: marker)
            guard known || item != nil, !pending.contains(key) else { continue }
            if item != nil, known, let allowed = given[key] {
                if !allowed { refused = true }
                continue
            }
            pending.insert(key)
            defaults.set(true, forKey: marker)
            asked = true
            given[key] = try? await list(key)
            pending.remove(key)
        }
        return refused && !asked
    }
}
