import Darwin
import Foundation
import Security

enum WidgetRoute: String, Codable, CaseIterable, Sendable {
    case lan
    case tailscale
    case wormhole
}

/// Minimal connection credentials mirrored into the shared Keychain Access Group so widget
/// extensions can talk to the Mac without compiling `ConnectionConfig` or `Copy.swift`.
struct WidgetConnectionCredentials: Codable, Equatable, Sendable, CustomStringConvertible, CustomDebugStringConvertible {
    var macName: String
    var lanURL: String
    var tailscaleURL: String?
    var wormholeURL: String?
    var wormholeRoomID: String?
    var wormholeKey: String?
    var token: String
    var activeRoute: WidgetRoute
    var serverID: String?
    var loopbackPort: Int?

    enum CodingKeys: String, CodingKey {
        case macName
        case lanURL
        case tailscaleURL
        case wormholeURL
        case wormholeRoomID
        case wormholeKey
        case token
        case activeRoute
        case serverID
        case loopbackPort
    }

    init(
        macName: String,
        lanURL: String,
        tailscaleURL: String? = nil,
        wormholeURL: String? = nil,
        wormholeRoomID: String? = nil,
        wormholeKey: String? = nil,
        token: String,
        activeRoute: WidgetRoute = .lan,
        serverID: String? = nil,
        loopbackPort: Int? = nil
    ) {
        self.macName = Self.clean(macName) ?? "My Mac"
        self.lanURL = Self.validatedBaseURL(lanURL) ?? ""
        self.tailscaleURL = tailscaleURL.flatMap(Self.validatedBaseURL)
        self.wormholeURL = wormholeURL.flatMap(Self.validatedWormholeRelayURL)
        self.wormholeRoomID = Self.clean(wormholeRoomID)
        self.wormholeKey = Self.clean(wormholeKey)
        self.token = token.trimmingCharacters(in: .whitespacesAndNewlines)
        self.activeRoute = activeRoute
        self.serverID = Self.clean(serverID)
        self.loopbackPort = loopbackPort.flatMap { (1...65535).contains($0) ? $0 : nil }
    }

    /// Convenience for macOS loopback credentials written by `GlanceWriter`.
    init(
        macName: String = "This Mac",
        loopbackPort: Int,
        token: String,
        serverID: String? = nil
    ) {
        let validPort = (1...65535).contains(loopbackPort) ? loopbackPort : nil
        self.init(
            macName: macName,
            lanURL: validPort.map { "http://127.0.0.1:\($0)" } ?? "",
            token: token,
            activeRoute: .lan,
            serverID: serverID,
            loopbackPort: validPort
        )
    }

    var description: String {
        "WidgetConnectionCredentials(mac: \(macName), route: \(activeRoute.rawValue), hasToken: \(!token.isEmpty), hasRelay: \(hasValidWormhole))"
    }

    var debugDescription: String { description }

    var keys: PhoneKeys? {
        PhoneKeys(token: token)
    }

    var effectiveLoopbackURL: String? {
        if let port = loopbackPort, (1...65535).contains(port) {
            return "http://127.0.0.1:\(port)"
        }
        guard let normalized = Self.validatedBaseURL(lanURL),
              let components = URLComponents(string: normalized),
              components.scheme == "http",
              components.host == "127.0.0.1",
              let port = components.port,
              (1...65535).contains(port) else {
            return nil
        }
        return normalized
    }

    var isThisMac: Bool {
        #if os(macOS)
        return keys == nil && !token.isEmpty && effectiveLoopbackURL != nil
        #else
        return false
        #endif
    }

    var hasValidWormhole: Bool {
        wormholeURL.flatMap(Self.validatedWormholeRelayURL) != nil
            && Self.isValidWormholeRoomID(wormholeRoomID)
            && Self.isValidWormholeKey(wormholeKey)
    }

    func isSetUp(_ route: WidgetRoute) -> Bool {
        switch route {
        case .lan: return Self.validatedBaseURL(lanURL) != nil
        case .tailscale: return tailscaleURL.flatMap(Self.validatedBaseURL) != nil
        case .wormhole: return hasValidWormhole
        }
    }

    var availableRoutes: [WidgetRoute] {
        ([activeRoute] + WidgetRoute.allCases.filter { $0 != activeRoute }).filter(isSetUp)
    }

    var isConfigured: Bool {
        isThisMac || (keys != nil && !availableRoutes.isEmpty)
    }

    static func isValidWormholeRoomID(_ raw: String?) -> Bool {
        guard let raw else { return false }
        let trimmed = raw.trimmingCharacters(in: .whitespacesAndNewlines)
        guard (16...64).contains(trimmed.count) else { return false }
        return trimmed.utf8.allSatisfy { b in
            (b >= UInt8(ascii: "A") && b <= UInt8(ascii: "Z")) ||
            (b >= UInt8(ascii: "a") && b <= UInt8(ascii: "z")) ||
            (b >= UInt8(ascii: "0") && b <= UInt8(ascii: "9")) ||
            b == UInt8(ascii: "-") ||
            b == UInt8(ascii: "_")
        }
    }

    static func isValidWormholeKey(_ raw: String?) -> Bool {
        guard let raw else { return false }
        let trimmed = raw.trimmingCharacters(in: .whitespacesAndNewlines)
        guard let decoded = Base64URL.decodeNoPad(trimmed) else { return false }
        return decoded.count == Noise.keySize
    }

    static func isLoopbackHost(_ host: String) -> Bool {
        let lowered = host
            .trimmingCharacters(in: CharacterSet(charactersIn: "[]"))
            .lowercased()
        return lowered == "127.0.0.1" || lowered == "localhost" || lowered == "::1"
    }

    static func validatedBaseURL(_ raw: String) -> String? {
        validatedOriginURL(raw, mapWebSocket: false, allowRemoteHTTP: true)
    }

    static func validatedWormholeRelayURL(_ raw: String) -> String? {
        validatedOriginURL(raw, mapWebSocket: true, allowRemoteHTTP: false)
    }

    private static func validatedOriginURL(
        _ raw: String,
        mapWebSocket: Bool,
        allowRemoteHTTP: Bool
    ) -> String? {
        var trimmed = raw.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !trimmed.isEmpty,
              trimmed.rangeOfCharacter(from: .whitespacesAndNewlines) == nil,
              !trimmed.unicodeScalars.contains(where: { CharacterSet.controlCharacters.contains($0) }) else {
            return nil
        }

        if !trimmed.contains("://") {
            let defaultScheme = mapWebSocket ? "https" : "http"
            if !trimmed.hasPrefix("["), isValidBareIPv6(trimmed) {
                trimmed = "\(defaultScheme)://[\(trimmed)]"
            } else {
                trimmed = "\(defaultScheme)://\(trimmed)"
            }
        }
        while trimmed.hasSuffix("/") {
            trimmed.removeLast()
        }

        guard var components = URLComponents(string: trimmed),
              let rawScheme = components.scheme?.lowercased() else {
            return nil
        }

        let scheme: String
        switch rawScheme {
        case "https": scheme = "https"
        case "wss" where mapWebSocket: scheme = "https"
        case "http": scheme = "http"
        case "ws" where mapWebSocket: scheme = "http"
        default: return nil
        }
        components.scheme = scheme

        guard components.user == nil,
              components.password == nil,
              components.query == nil,
              components.fragment == nil,
              components.path.trimmingCharacters(in: CharacterSet(charactersIn: "/")).isEmpty else {
            return nil
        }
        components.path = ""

        guard let host = components.host, !host.isEmpty else {
            return nil
        }
        if host.contains(":") {
            let unbracketed = host.trimmingCharacters(in: CharacterSet(charactersIn: "[]"))
            guard isValidBareIPv6(unbracketed) else { return nil }
        }
        if scheme == "http", !allowRemoteHTTP, !isLoopbackHost(host) {
            return nil
        }
        if let port = components.port, !(1...65535).contains(port) {
            return nil
        }
        guard let normalized = components.url?.absoluteString, !normalized.isEmpty else {
            return nil
        }
        return normalized
    }

    private static func isValidBareIPv6(_ host: String) -> Bool {
        var addr = in6_addr()
        return host.withCString { cstr in
            inet_pton(AF_INET6, cstr, &addr) == 1
        }
    }

    private static func clean(_ raw: String?) -> String? {
        guard let value = raw?.trimmingCharacters(in: .whitespacesAndNewlines), !value.isEmpty else {
            return nil
        }
        return value
    }
}

enum WidgetConnectionStoreError: LocalizedError, Equatable, Sendable {
    case encodingFailed
    case missingAccessGroup
    case keychainFailure(OSStatus)

    var errorDescription: String? {
        switch self {
        case .encodingFailed:
            return "Couldn’t prepare widget connection details." // words: draft
        case .missingAccessGroup:
            return "Couldn’t access the shared Keychain group." // words: draft
        case let .keychainFailure(status):
            return "Couldn’t save widget credentials on this device (\(status))." // words: draft
        }
    }
}

protocol WidgetConnectionReading: Sendable {
    func load() -> WidgetConnectionCredentials?
}

protocol WidgetConnectionStoring: WidgetConnectionReading {
    func save(_ credentials: WidgetConnectionCredentials) throws
    func clear() throws
}

/// Stores `WidgetConnectionCredentials` in the shared Keychain Access Group so widget extensions
/// can refresh `GlanceSnapshot` and run reversible actions (`Later`, `Pin`) while the app is closed.
struct KeychainWidgetConnectionStore: WidgetConnectionStoring {
    private struct StoredRecord: Codable {
        var version: Int
        var credentials: WidgetConnectionCredentials
    }

    private static let schemaVersion = 1

    let service: String
    let account: String
    let accessGroup: String?
    let requireAccessGroup: Bool
    let resolveAccessGroup: (@Sendable () -> String?)?
    let client: any PushKeychainClient

    #if os(iOS)
    static let defaultRequireAccessGroup = true
    static let defaultResolver: @Sendable () -> String? = {
        WidgetConnectionStore.lookupDefaultAccessGroup()
    }
    #else
    static let defaultRequireAccessGroup = false
    static let defaultResolver: @Sendable () -> String? = {
        WidgetConnectionStore.lookupDefaultAccessGroup()
    }
    #endif

    init(
        service: String = WidgetConnectionStore.service,
        account: String = WidgetConnectionStore.account,
        accessGroup: String? = nil,
        requireAccessGroup: Bool = KeychainWidgetConnectionStore.defaultRequireAccessGroup,
        resolveAccessGroup: (@Sendable () -> String?)? = KeychainWidgetConnectionStore.defaultResolver,
        client: any PushKeychainClient = SystemPushKeychainClient()
    ) {
        self.service = service
        self.account = account
        self.accessGroup = accessGroup
        self.requireAccessGroup = requireAccessGroup
        self.resolveAccessGroup = resolveAccessGroup
        self.client = client
    }

    func load() -> WidgetConnectionCredentials? {
        let group = resolvedAccessGroup()
        if requireAccessGroup, group == nil {
            return nil
        }
        var query = baseQuery(accessGroup: group)
        query[kSecReturnData as String] = true
        query[kSecMatchLimit as String] = kSecMatchLimitOne
        let (status, result) = client.copyMatching(query)
        guard status == errSecSuccess,
              let data = result as? Data,
              let record = try? JSONDecoder().decode(StoredRecord.self, from: data),
              !record.credentials.token.isEmpty else {
            return nil
        }
        return record.credentials
    }

    func save(_ credentials: WidgetConnectionCredentials) throws {
        let group = resolvedAccessGroup()
        if requireAccessGroup, group == nil {
            throw WidgetConnectionStoreError.missingAccessGroup
        }
        let record = StoredRecord(version: Self.schemaVersion, credentials: credentials)
        guard let data = try? JSONEncoder().encode(record) else {
            throw WidgetConnectionStoreError.encodingFailed
        }
        let query = baseQuery(accessGroup: group)
        let updateAttributes: [String: Any] = [
            kSecValueData as String: data,
            kSecAttrAccessible as String: WidgetConnectionStore.accessible,
        ]

        var status = client.update(query, attributes: updateAttributes)
        if status == errSecSuccess {
            return
        }
        guard status == errSecItemNotFound else {
            throw WidgetConnectionStoreError.keychainFailure(status)
        }

        var addAttributes = query
        addAttributes[kSecValueData as String] = data
        addAttributes[kSecAttrAccessible as String] = WidgetConnectionStore.accessible
        status = client.add(addAttributes).status
        if status == errSecDuplicateItem {
            status = client.update(query, attributes: updateAttributes)
        }
        guard status == errSecSuccess else {
            throw WidgetConnectionStoreError.keychainFailure(status)
        }
    }

    func clear() throws {
        let group = resolvedAccessGroup()
        if requireAccessGroup, group == nil {
            throw WidgetConnectionStoreError.missingAccessGroup
        }
        let status = client.delete(baseQuery(accessGroup: group))
        guard status == errSecSuccess || status == errSecItemNotFound else {
            throw WidgetConnectionStoreError.keychainFailure(status)
        }
    }

    func baseQuery(accessGroup: String?) -> [String: Any] {
        var query: [String: Any] = [
            kSecClass as String: kSecClassGenericPassword,
            kSecAttrService as String: service,
            kSecAttrAccount as String: account,
        ]
        #if os(macOS)
        query[kSecUseDataProtectionKeychain as String] = true
        #endif
        if let accessGroup {
            query[kSecAttrAccessGroup as String] = accessGroup
        }
        return query
    }

    private func resolvedAccessGroup() -> String? {
        accessGroup ?? resolveAccessGroup?()
    }
}

enum WidgetConnectionStore {
    #if os(macOS)
    static let appBundleID = "net.oovra.hypergravity.mac"
    static let accessGroupSuffix = "net.oovra.hypergravity.shared"
    static let service = "net.oovra.hypergravity.widget"
    static let seedService = "net.oovra.hypergravity.widget.seed"
    #else
    static let appBundleID = "net.oovra.hypergravity"
    static let accessGroupSuffix = "net.oovra.hypergravity.shared"
    static let service = "net.oovra.hypergravity.widget"
    static let seedService = "net.oovra.hypergravity.seed"
    #endif
    static let account = "connection_credentials"
    static let seedAccount = "bundle_seed_id"
    static let accessible = kSecAttrAccessibleAfterFirstUnlockThisDeviceOnly

    static let shared = KeychainWidgetConnectionStore()
    static let defaultAccessGroupCache = PushAccessGroupCache()

    static func load() -> WidgetConnectionCredentials? { shared.load() }
    static func save(_ credentials: WidgetConnectionCredentials) throws { try shared.save(credentials) }
    static func clear() throws { try shared.clear() }

    /// Maps the app, widget extension, or shared Keychain group to the shared group while preserving any team prefix.
    static func resolveAccessGroup(
        from fullGroup: String,
        suffix: String = accessGroupSuffix,
        bundleID: String = appBundleID
    ) -> String? {
        let known = [suffix, bundleID, "\(bundleID).widgets"]
        if known.contains(fullGroup) {
            return suffix
        }
        for candidate in known {
            let tail = ".\(candidate)"
            guard fullGroup.hasSuffix(tail) else { continue }
            let prefix = String(fullGroup.dropLast(tail.count))
            guard !prefix.isEmpty, !prefix.contains(".") else { return nil }
            return "\(prefix).\(suffix)"
        }
        return nil
    }

    static func lookupDefaultAccessGroup(
        client: any PushKeychainClient = SystemPushKeychainClient(),
        cache: PushAccessGroupCache = defaultAccessGroupCache,
        suffix: String = accessGroupSuffix,
        bundleID: String = appBundleID
    ) -> String? {
        if let cached = cache.get() {
            return cached
        }

        var readQuery: [String: Any] = [
            kSecClass as String: kSecClassGenericPassword,
            kSecAttrService as String: seedService,
            kSecAttrAccount as String: seedAccount,
            kSecReturnAttributes as String: true,
            kSecMatchLimit as String: kSecMatchLimitOne,
        ]
        #if os(macOS)
        readQuery[kSecUseDataProtectionKeychain as String] = true
        #endif
        var (status, result) = client.copyMatching(readQuery)
        if status == errSecItemNotFound {
            var addQuery: [String: Any] = [
                kSecClass as String: kSecClassGenericPassword,
                kSecAttrService as String: seedService,
                kSecAttrAccount as String: seedAccount,
                kSecValueData as String: Data(),
                kSecAttrAccessible as String: accessible,
                kSecReturnAttributes as String: true,
            ]
            #if os(macOS)
            addQuery[kSecUseDataProtectionKeychain as String] = true
            #endif
            (status, result) = client.add(addQuery)
            if status == errSecDuplicateItem {
                (status, result) = client.copyMatching(readQuery)
            }
        }
        guard status == errSecSuccess,
              let attributes = result as? [String: Any],
              let fullGroup = attributes[kSecAttrAccessGroup as String] as? String,
              let resolved = resolveAccessGroup(from: fullGroup, suffix: suffix, bundleID: bundleID) else {
            return nil
        }

        cache.set(resolved)
        return resolved
    }
}
