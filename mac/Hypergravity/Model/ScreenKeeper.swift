import Foundation
import Observation
import Security

protocol ScreenStorage {
    func read(server: String) throws -> [String: ScreenDecision]
    func write(_ saved: [String: ScreenDecision], server: String) throws
}

/// Use only the app's private group. The default group also belongs to the widget.
struct ScreenKeychain: ScreenStorage {
    enum Failure: Error { case unavailable }

    static func query(server: String, groups: [String]) throws -> [CFString: Any] {
        guard let group = groups.first(where: { $0.hasSuffix(".net.oovra.hypergravity.mac.screen") }) else {
            throw Failure.unavailable
        }
        return [
            kSecUseDataProtectionKeychain: true, kSecAttrAccessGroup: group,
            kSecClass: kSecClassGenericPassword, kSecAttrService: "net.oovra.hypergravity.screen",
            kSecAttrAccount: server, kSecAttrSynchronizable: false,
        ]
    }

    private func query(_ server: String) throws -> [CFString: Any] {
        guard let task = SecTaskCreateFromSelf(nil),
              let groups = SecTaskCopyValueForEntitlement(task, "keychain-access-groups" as CFString, nil) as? [String]
        else { throw Failure.unavailable }
        return try Self.query(server: server, groups: groups)
    }

    func read(server: String) throws -> [String: ScreenDecision] {
        var match = try query(server)
        match[kSecReturnData] = true
        var value: CFTypeRef?
        let status = SecItemCopyMatching(match as CFDictionary, &value)
        if status == errSecItemNotFound { return [:] }
        guard status == errSecSuccess, let data = value as? Data else { throw Failure.unavailable }
        return try JSONDecoder().decode([String: ScreenDecision].self, from: data)
    }

    func write(_ saved: [String: ScreenDecision], server: String) throws {
        var match = try query(server)
        if saved.isEmpty {
            let status = SecItemDelete(match as CFDictionary)
            guard status == errSecSuccess || status == errSecItemNotFound else { throw Failure.unavailable }
            return
        }
        let attributes: [CFString: Any] = [kSecAttrAccessible: kSecAttrAccessibleAfterFirstUnlockThisDeviceOnly,
                                           kSecValueData: try JSONEncoder().encode(saved)]
        var status = SecItemUpdate(match as CFDictionary, attributes as CFDictionary)
        if status == errSecItemNotFound {
            match.merge(attributes) { _, new in new }
            status = SecItemAdd(match as CFDictionary, nil)
        }
        guard status == errSecSuccess else { throw Failure.unavailable }
    }
}

@MainActor @Observable final class ScreenKeeper {
    private let storage: any ScreenStorage
    private var server = ""
    private var saved: [String: ScreenDecision] = [:]
    private(set) var persistent = false

    init(storage: any ScreenStorage = ScreenKeychain()) { self.storage = storage }

    func open(server: String) {
        self.server = server
        let decisions = try? storage.read(server: server)
        saved = decisions ?? [:]
        persistent = decisions != nil
    }

    func remember(_ decision: ScreenDecision?, device: String, mode: String) {
        guard let decision, decision.device == device, decision.mode == mode,
              ["see", "control"].contains(mode), decision.key.count == 65 else {
            forget(device)
            persistent = false
            return
        }
        guard persistent else { return }
        saved[device] = decision
        save()
    }

    func forget(_ device: String) {
        if saved.removeValue(forKey: device) != nil { save() }
    }

    func retain(_ phones: Set<String>) {
        let before = saved.count
        saved = saved.filter { phones.contains($0.key) }
        if before != saved.count { save() }
    }

    private func save() {
        do { try storage.write(saved, server: server) }
        catch { persistent = false }
    }

    /// Only a definite revocation erases a decision. The helper may still be starting.
    func restore(_ send: (ScreenDecision) async throws -> Bool) async {
        let original = server
        for (device, choice) in saved {
            guard !Task.isCancelled, server == original else { return }
            guard choice.device == device, saved[device] == choice else { continue }
            if (try? await send(choice)) == false, server == original, saved[device] == choice {
                forget(device)
            }
        }
    }
}
