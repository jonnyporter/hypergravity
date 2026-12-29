import Foundation
import Security

enum PushKeyStoreError: LocalizedError, Equatable, Sendable {
    case missingAccessGroup
    case keychainFailure(OSStatus)

    var errorDescription: String? {
        switch self {
        case .missingAccessGroup:
            return NotificationCopy.pushKeychain // words: draft
        case let .keychainFailure(status):
            return NotificationCopy.pushSaveError("\(status)") // words: draft
        }
    }
}

struct PushKeyEntry: Codable, Equatable, Sendable {
    let computerKey: String?
    let serverID: String?
    let token: String

    var keys: PhoneKeys? { PhoneKeys(token: token) }
}

private struct PushKeyEnvelope: Codable {
    let version: Int
    let activeToken: String?
    let entries: [PushKeyEntry]
}

protocol PushKeyReading: Sendable {
    func load() -> PhoneKeys?
    func loadAll() -> [PushKeyEntry]
}

extension PushKeyReading {
    func loadAll() -> [PushKeyEntry] {
        guard let keys = load() else { return [] }
        return [PushKeyEntry(computerKey: nil, serverID: nil, token: keys.token)]
    }
}

protocol PushKeyStoring: PushKeyReading {
    func save(_ keys: PhoneKeys) throws
    func saveAll(_ entries: [PushKeyEntry], activeToken: String?) throws
    func clear() throws
}

extension PushKeyStoring {
    func saveAll(_ entries: [PushKeyEntry], activeToken: String?) throws {
        if let activeToken, let keys = PhoneKeys(token: activeToken) {
            try save(keys)
        } else if let first = entries.first?.keys {
            try save(first)
        } else {
            try clear()
        }
    }
}

protocol PushKeychainClient: Sendable {
    func copyMatching(_ query: [String: Any]) -> (status: OSStatus, result: AnyObject?)
    func add(_ attributes: [String: Any]) -> (status: OSStatus, result: AnyObject?)
    func update(_ query: [String: Any], attributes: [String: Any]) -> OSStatus
    func delete(_ query: [String: Any]) -> OSStatus
}

struct SystemPushKeychainClient: PushKeychainClient {
    func copyMatching(_ query: [String: Any]) -> (status: OSStatus, result: AnyObject?) {
        var result: AnyObject?
        let status = SecItemCopyMatching(query as CFDictionary, &result)
        return (status, result)
    }

    func add(_ attributes: [String: Any]) -> (status: OSStatus, result: AnyObject?) {
        var result: AnyObject?
        let status = SecItemAdd(attributes as CFDictionary, &result)
        return (status, result)
    }

    func update(_ query: [String: Any], attributes: [String: Any]) -> OSStatus {
        SecItemUpdate(query as CFDictionary, attributes as CFDictionary)
    }

    func delete(_ query: [String: Any]) -> OSStatus {
        SecItemDelete(query as CFDictionary)
    }
}

/// Mirrors `PhoneKeys` into the shared Keychain Access Group so `HypergravityNotify` can decrypt
/// incoming push payloads without sharing the main app's `ConnectionConfig`.
struct KeychainPushKeyStore: PushKeyStoring {
    let service: String
    let account: String
    let accessGroup: String?
    let requireAccessGroup: Bool
    let resolveAccessGroup: (@Sendable () -> String?)?
    let client: any PushKeychainClient

    #if os(iOS)
    static let defaultRequireAccessGroup = true
    static let defaultResolver: @Sendable () -> String? = {
        PushKeyStore.lookupDefaultAccessGroup()
    }
    #else
    static let defaultRequireAccessGroup = false
    static let defaultResolver: @Sendable () -> String? = { nil }
    #endif

    init(
        service: String = PushKeyStore.service,
        account: String = PushKeyStore.account,
        accessGroup: String? = nil,
        requireAccessGroup: Bool = KeychainPushKeyStore.defaultRequireAccessGroup,
        resolveAccessGroup: (@Sendable () -> String?)? = KeychainPushKeyStore.defaultResolver,
        client: any PushKeychainClient = SystemPushKeychainClient()
    ) {
        self.service = service
        self.account = account
        self.accessGroup = accessGroup
        self.requireAccessGroup = requireAccessGroup
        self.resolveAccessGroup = resolveAccessGroup
        self.client = client
    }

    func load() -> PhoneKeys? {
        guard let data = loadRawData() else { return nil }
        if let envelope = try? JSONDecoder().decode(PushKeyEnvelope.self, from: data) {
            if let active = envelope.activeToken, let keys = PhoneKeys(token: active) {
                return keys
            }
            return envelope.entries.compactMap(\.keys).first
        }
        guard let token = String(data: data, encoding: .utf8) else { return nil }
        return PhoneKeys(token: token)
    }

    func loadAll() -> [PushKeyEntry] {
        guard let data = loadRawData() else { return [] }
        if let envelope = try? JSONDecoder().decode(PushKeyEnvelope.self, from: data) {
            return envelope.entries.filter { $0.keys != nil }
        }
        guard let token = String(data: data, encoding: .utf8), PhoneKeys(token: token) != nil else {
            return []
        }
        return [PushKeyEntry(computerKey: nil, serverID: nil, token: token)]
    }

    private func loadRawData() -> Data? {
        let group = resolvedAccessGroup()
        if requireAccessGroup, group == nil {
            return nil
        }
        var query = baseQuery(accessGroup: group)
        query[kSecReturnData as String] = true
        query[kSecMatchLimit as String] = kSecMatchLimitOne
        let (status, result) = client.copyMatching(query)
        guard status == errSecSuccess, let data = result as? Data else {
            return nil
        }
        return data
    }

    func save(_ keys: PhoneKeys) throws {
        try saveRawData(Data(keys.token.utf8))
    }

    func saveAll(_ entries: [PushKeyEntry], activeToken: String?) throws {
        let valid = entries.filter { $0.keys != nil }
        guard !valid.isEmpty else {
            try clear()
            return
        }
        let active = activeToken.flatMap { PhoneKeys(token: $0)?.token } ?? valid.first?.token
        let envelope = PushKeyEnvelope(version: 2, activeToken: active, entries: valid)
        let data = try JSONEncoder().encode(envelope)
        try saveRawData(data)
    }

    private func saveRawData(_ data: Data) throws {
        let group = resolvedAccessGroup()
        if requireAccessGroup, group == nil {
            throw PushKeyStoreError.missingAccessGroup
        }
        let query = baseQuery(accessGroup: group)
        let updateAttributes: [String: Any] = [
            kSecValueData as String: data,
            kSecAttrAccessible as String: PushKeyStore.accessible,
        ]

        var status = client.update(query, attributes: updateAttributes)
        if status == errSecSuccess {
            return
        }
        guard status == errSecItemNotFound else {
            throw PushKeyStoreError.keychainFailure(status)
        }

        var addAttributes = query
        addAttributes[kSecValueData as String] = data
        addAttributes[kSecAttrAccessible as String] = PushKeyStore.accessible
        status = client.add(addAttributes).status
        if status == errSecDuplicateItem {
            status = client.update(query, attributes: updateAttributes)
        }
        guard status == errSecSuccess else {
            throw PushKeyStoreError.keychainFailure(status)
        }
    }

    func clear() throws {
        let group = resolvedAccessGroup()
        if requireAccessGroup, group == nil {
            throw PushKeyStoreError.missingAccessGroup
        }
        let status = client.delete(baseQuery(accessGroup: group))
        guard status == errSecSuccess || status == errSecItemNotFound else {
            throw PushKeyStoreError.keychainFailure(status)
        }
    }

    func baseQuery(accessGroup: String?) -> [String: Any] {
        var query: [String: Any] = [
            kSecClass as String: kSecClassGenericPassword,
            kSecAttrService as String: service,
            kSecAttrAccount as String: account,
        ]
        if let accessGroup {
            query[kSecAttrAccessGroup as String] = accessGroup
        }
        return query
    }

    private func resolvedAccessGroup() -> String? {
        accessGroup ?? resolveAccessGroup?()
    }
}

final class PushAccessGroupCache: @unchecked Sendable {
    private let lock = NSLock()
    private var value: String?

    func get() -> String? {
        lock.lock()
        defer { lock.unlock() }
        return value
    }

    func set(_ newValue: String) {
        lock.lock()
        defer { lock.unlock() }
        value = newValue
    }
}

enum PushKeyStore {
    static let appBundleID = "net.oovra.hypergravity"
    static let appGroup = "group.net.oovra.hypergravity"
    static let accessGroupSuffix = "net.oovra.hypergravity.shared"
    static let service = "net.oovra.hypergravity.push"
    static let account = "push_keys"
    static let seedService = "net.oovra.hypergravity.seed"
    static let seedAccount = "bundle_seed_id"
    /// Available to the notification extension while the device is locked after first unlock.
    static let accessible = kSecAttrAccessibleAfterFirstUnlockThisDeviceOnly

    static let shared = KeychainPushKeyStore()
    static let defaultAccessGroupCache = PushAccessGroupCache()

    static func load() -> PhoneKeys? { shared.load() }
    static func loadAll() -> [PushKeyEntry] { shared.loadAll() }
    static func save(_ keys: PhoneKeys) throws { try shared.save(keys) }
    static func saveAll(_ entries: [PushKeyEntry], activeToken: String?) throws {
        try shared.saveAll(entries, activeToken: activeToken)
    }
    static func clear() throws { try shared.clear() }

    /// Maps the app's own or shared Keychain group to the shared group, preserving any team prefix.
    static func resolveAccessGroup(from fullGroup: String, suffix: String = accessGroupSuffix) -> String? {
        if fullGroup == suffix || fullGroup == appBundleID {
            return suffix
        }
        for known in [suffix, appBundleID] {
            let tail = ".\(known)"
            guard fullGroup.hasSuffix(tail) else { continue }
            let prefix = String(fullGroup.dropLast(tail.count))
            guard !prefix.isEmpty, !prefix.contains(".") else { return nil }
            return "\(prefix).\(suffix)"
        }
        return nil
    }

    /// Reads the app identifier prefix through a Keychain item attribute because iOS does not
    /// expose `SecTaskCopyValueForEntitlement`.
    static func lookupDefaultAccessGroup(
        client: any PushKeychainClient = SystemPushKeychainClient(),
        cache: PushAccessGroupCache = defaultAccessGroupCache
    ) -> String? {
        if let cached = cache.get() {
            return cached
        }

        let readQuery: [String: Any] = [
            kSecClass as String: kSecClassGenericPassword,
            kSecAttrService as String: seedService,
            kSecAttrAccount as String: seedAccount,
            kSecReturnAttributes as String: true,
            kSecMatchLimit as String: kSecMatchLimitOne,
        ]
        var (status, result) = client.copyMatching(readQuery)
        if status == errSecItemNotFound {
            let addQuery: [String: Any] = [
                kSecClass as String: kSecClassGenericPassword,
                kSecAttrService as String: seedService,
                kSecAttrAccount as String: seedAccount,
                kSecValueData as String: Data(),
                kSecAttrAccessible as String: accessible,
                kSecReturnAttributes as String: true,
            ]
            (status, result) = client.add(addQuery)
            if status == errSecDuplicateItem {
                (status, result) = client.copyMatching(readQuery)
            }
        }
        guard status == errSecSuccess,
              let attributes = result as? [String: Any],
              let fullGroup = attributes[kSecAttrAccessGroup as String] as? String,
              let resolved = resolveAccessGroup(from: fullGroup) else {
            return nil
        }

        cache.set(resolved)
        return resolved
    }
}
