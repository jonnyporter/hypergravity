import Foundation
import Security

enum PhoneEndpointKeychainError: LocalizedError, Equatable, Sendable {
    case emptyKey
    case invalidAccount
    case invalidData
    case keychainFailed(OSStatus)

    var errorDescription: String? {
        switch self {
        case .emptyKey:
            return Copy.PhoneLocal.endpointEmptyKeyError
        case .invalidAccount:
            return "Couldn’t match this key to a saved address."
        case .invalidData:
            return "Saved key couldn’t be read. Enter it again."
        case let .keychainFailed(status):
            return Copy.PhoneLocal.endpointKeychainError(status)
        }
    }
}

protocol PhoneEndpointKeyStoring: Sendable {
    func saveKey(_ key: String, for account: String) throws
    func loadKey(for account: String) throws -> String?
    func deleteKey(for account: String) throws
    func hasKey(for account: String) -> Bool
}

protocol PhoneEndpointKeychainClient: Sendable {
    func copyMatching(_ query: [String: Any]) -> (status: OSStatus, result: AnyObject?)
    func add(_ attributes: [String: Any]) -> OSStatus
    func update(_ query: [String: Any], attributes: [String: Any]) -> OSStatus
    func delete(_ query: [String: Any]) -> OSStatus
}

struct SystemPhoneEndpointKeychainClient: PhoneEndpointKeychainClient {
    func copyMatching(_ query: [String: Any]) -> (status: OSStatus, result: AnyObject?) {
        var result: AnyObject?
        let status = SecItemCopyMatching(query as CFDictionary, &result)
        return (status, result)
    }

    func add(_ attributes: [String: Any]) -> OSStatus {
        SecItemAdd(attributes as CFDictionary, nil)
    }

    func update(_ query: [String: Any], attributes: [String: Any]) -> OSStatus {
        SecItemUpdate(query as CFDictionary, attributes as CFDictionary)
    }

    func delete(_ query: [String: Any]) -> OSStatus {
        SecItemDelete(query as CFDictionary)
    }
}

/// Device-only Keychain storage for standalone iPhone endpoint keys.
/// Keys never sync to iCloud, backups, the Mac, or the relay.
struct PhoneEndpointKeychain: PhoneEndpointKeyStoring {
    static let service = "net.oovra.hypergravity.phone-endpoints"
    static let accessible = kSecAttrAccessibleWhenUnlockedThisDeviceOnly
    static let shared = PhoneEndpointKeychain()

    let serviceName: String
    let client: any PhoneEndpointKeychainClient

    init(
        serviceName: String = PhoneEndpointKeychain.service,
        client: any PhoneEndpointKeychainClient = SystemPhoneEndpointKeychainClient()
    ) {
        self.serviceName = serviceName
        self.client = client
    }

    func saveKey(_ key: String, for account: String) throws {
        let cleanAccount = account.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !cleanAccount.isEmpty else {
            throw PhoneEndpointKeychainError.invalidAccount
        }
        let cleanKey = key.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !cleanKey.isEmpty, let data = cleanKey.data(using: .utf8) else {
            throw PhoneEndpointKeychainError.emptyKey
        }

        let query = baseQuery(account: cleanAccount)
        let updateAttributes = Self.updateAttributes(data: data)

        // Update in place so an existing key is never removed before replacement succeeds.
        var status = client.update(query, attributes: updateAttributes)
        if status == errSecSuccess {
            return
        }
        guard status == errSecItemNotFound else {
            throw PhoneEndpointKeychainError.keychainFailed(status)
        }

        let addAttributes = Self.addAttributes(service: serviceName, account: cleanAccount, data: data)
        status = client.add(addAttributes)
        if status == errSecDuplicateItem {
            status = client.update(query, attributes: updateAttributes)
        }
        guard status == errSecSuccess else {
            throw PhoneEndpointKeychainError.keychainFailed(status)
        }
    }

    func loadKey(for account: String) throws -> String? {
        let cleanAccount = account.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !cleanAccount.isEmpty else {
            throw PhoneEndpointKeychainError.invalidAccount
        }
        var query = baseQuery(account: cleanAccount)
        query[kSecReturnData as String] = true
        query[kSecMatchLimit as String] = kSecMatchLimitOne

        let (status, result) = client.copyMatching(query)
        if status == errSecItemNotFound {
            return nil
        }
        guard status == errSecSuccess else {
            throw PhoneEndpointKeychainError.keychainFailed(status)
        }
        guard let data = result as? Data,
              let key = String(data: data, encoding: .utf8)?
                  .trimmingCharacters(in: .whitespacesAndNewlines),
              !key.isEmpty else {
            throw PhoneEndpointKeychainError.invalidData
        }
        return key
    }

    func deleteKey(for account: String) throws {
        let cleanAccount = account.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !cleanAccount.isEmpty else {
            throw PhoneEndpointKeychainError.invalidAccount
        }
        let status = client.delete(baseQuery(account: cleanAccount))
        guard status == errSecSuccess || status == errSecItemNotFound else {
            throw PhoneEndpointKeychainError.keychainFailed(status)
        }
    }

    func hasKey(for account: String) -> Bool {
        let cleanAccount = account.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !cleanAccount.isEmpty else { return false }
        var query = baseQuery(account: cleanAccount)
        query[kSecReturnAttributes as String] = true
        query[kSecReturnData as String] = false
        query[kSecMatchLimit as String] = kSecMatchLimitOne

        return client.copyMatching(query).status == errSecSuccess
    }

    static func updateAttributes(data: Data) -> [String: Any] {
        [
            kSecValueData as String: data,
            kSecAttrAccessible as String: accessible,
        ]
    }

    static func addAttributes(service: String, account: String, data: Data) -> [String: Any] {
        [
            kSecClass as String: kSecClassGenericPassword,
            kSecAttrService as String: service,
            kSecAttrAccount as String: account,
            kSecAttrSynchronizable as String: false,
            kSecAttrAccessible as String: accessible,
            kSecValueData as String: data,
        ]
    }

    private func baseQuery(account: String) -> [String: Any] {
        [
            kSecClass as String: kSecClassGenericPassword,
            kSecAttrService as String: serviceName,
            kSecAttrAccount as String: account,
            kSecAttrSynchronizable as String: false,
        ]
    }
}

/// Thread-safe in-memory key store used by unit tests without touching the system Keychain.
final class InMemoryPhoneEndpointKeyStore: PhoneEndpointKeyStoring, @unchecked Sendable {
    private let lock = NSLock()
    private var storage: [String: String] = [:]

    func saveKey(_ key: String, for account: String) throws {
        let cleanAccount = account.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !cleanAccount.isEmpty else { throw PhoneEndpointKeychainError.invalidAccount }
        let cleanKey = key.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !cleanKey.isEmpty else { throw PhoneEndpointKeychainError.emptyKey }
        lock.lock()
        storage[cleanAccount] = cleanKey
        lock.unlock()
    }

    func loadKey(for account: String) throws -> String? {
        let cleanAccount = account.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !cleanAccount.isEmpty else { throw PhoneEndpointKeychainError.invalidAccount }
        lock.lock()
        defer { lock.unlock() }
        return storage[cleanAccount]
    }

    func deleteKey(for account: String) throws {
        let cleanAccount = account.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !cleanAccount.isEmpty else { throw PhoneEndpointKeychainError.invalidAccount }
        lock.lock()
        storage.removeValue(forKey: cleanAccount)
        lock.unlock()
    }

    func hasKey(for account: String) -> Bool {
        let cleanAccount = account.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !cleanAccount.isEmpty else { return false }
        lock.lock()
        defer { lock.unlock() }
        return storage[cleanAccount] != nil
    }
}
