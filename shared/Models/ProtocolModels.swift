import Foundation
import Security
import Darwin

// MARK: - Connection Configuration & Route

enum ActiveRoute: String, Codable, Sendable, CaseIterable {
    case lan
    case tailscale
    case wormhole

    var displayName: String {
        switch self {
        case .lan: return Copy.Screen.labelLan
        case .tailscale: return "Tailscale"
        case .wormhole: return Copy.Screen.labelRelay
        }
    }
}

struct ConnectionConfig: Codable, Equatable, Sendable {
    var macName: String
    var lanURL: String
    var tailscaleURL: String?
    var wormholeURL: String?
    var wormholeRoomID: String?
    /// Opens the room at the relay and nothing on the host computer.
    var wormholeKey: String?
    /// On a phone all of its keys in one text, see `PhoneKeys`. In the desktop app the key of
    /// the local helper.
    var token: String
    var activeRoute: ActiveRoute
    var serverID: String?
    /// Operating system reported by the paired computer ("darwin", "windows", "linux"), when known.
    var hostOS: String?
    /// Short saved hardware summary (for example "RTX 4090, 24 GB VRAM" or "Apple M3 Max, 36 GB"), when known.
    var hardwareSummary: String?

    init(
        macName: String,
        lanURL: String,
        tailscaleURL: String? = nil,
        wormholeURL: String? = nil,
        wormholeRoomID: String? = nil,
        wormholeKey: String? = nil,
        token: String,
        activeRoute: ActiveRoute = .lan,
        serverID: String? = nil,
        hostOS: String? = nil,
        hardwareSummary: String? = nil
    ) {
        self.macName = macName
        self.lanURL = lanURL
        self.tailscaleURL = tailscaleURL
        let trimmedWH = wormholeURL?.trimmingCharacters(in: .whitespacesAndNewlines)
        self.wormholeURL = (trimmedWH?.isEmpty == false) ? trimmedWH : nil
        let trimmedRoom = wormholeRoomID?.trimmingCharacters(in: .whitespacesAndNewlines)
        self.wormholeRoomID = (trimmedRoom?.isEmpty == false) ? trimmedRoom : nil
        let trimmedKey = wormholeKey?.trimmingCharacters(in: .whitespacesAndNewlines)
        self.wormholeKey = (trimmedKey?.isEmpty == false) ? trimmedKey : nil
        self.token = token
        self.activeRoute = activeRoute
        let trimmedID = serverID?.trimmingCharacters(in: .whitespacesAndNewlines)
        self.serverID = (trimmedID?.isEmpty == false) ? trimmedID : nil
        let trimmedOS = hostOS?.trimmingCharacters(in: .whitespacesAndNewlines).lowercased()
        self.hostOS = (trimmedOS?.isEmpty == false) ? trimmedOS : nil
        let trimmedHW = hardwareSummary?.trimmingCharacters(in: .whitespacesAndNewlines)
        self.hardwareSummary = (trimmedHW?.isEmpty == false) ? trimmedHW : nil
    }

    /// Stable identifier for this paired computer across route and address updates.
    var computerKey: String {
        if let id = serverID?.trimmingCharacters(in: .whitespacesAndNewlines), !id.isEmpty {
            return "server:\(id)"
        }
        if let keys {
            return "host:\(Base64URL.encodeNoPad(keys.mac))"
        }
        return "token:\(token)"
    }

    /// True when two configs refer to the same paired computer.
    func matchesComputer(_ other: ConnectionConfig) -> Bool {
        if let lhs = serverID?.trimmingCharacters(in: .whitespacesAndNewlines), !lhs.isEmpty,
           let rhs = other.serverID?.trimmingCharacters(in: .whitespacesAndNewlines), !rhs.isEmpty {
            return lhs == rhs
        }
        if let lhs = keys?.mac, let rhs = other.keys?.mac {
            return lhs == rhs
        }
        return token == other.token
    }

    private static let placeholderNames: Set<String> = ["my mac", "mac", "my computer", "computer"]

    /// Display title for this computer, using its real name instead of hardcoding "Mac".
    var displayName: String {
        let trimmed = macName.trimmingCharacters(in: .whitespacesAndNewlines)
        if !trimmed.isEmpty, !Self.placeholderNames.contains(trimmed.lowercased()) {
            return trimmed
        }
        return Copy.Screen.labelYourMac
    }

    /// Friendly display title for lists and headers (e.g. "Your Windows PC", "Your Linux PC", or the host's real name).
    var resolvedTitle: String {
        let trimmed = macName.trimmingCharacters(in: .whitespacesAndNewlines)
        if !trimmed.isEmpty, !Self.placeholderNames.contains(trimmed.lowercased()) {
            return trimmed
        }
        return Copy.List.yourMac(MacWords.kind(macName, os: hostOS))
    }

    var isConfigured: Bool {
        isThisMac || keys != nil && ActiveRoute.allCases.contains(where: isSetUp)
    }

    /// Nil for a phone that was paired before version 3. It has to read a new code once.
    var keys: PhoneKeys? { PhoneKeys(token: token) }

    /// The app on the Mac with the helper beside it. Only there anything goes in plain HTTP.
    var isThisMac: Bool {
        #if os(macOS)
        keys == nil && !token.isEmpty && URL(string: normalizedLANURL)?.host == "127.0.0.1"
        #else
        false
        #endif
    }

    func isSetUp(_ route: ActiveRoute) -> Bool {
        switch route {
        case .lan: return !normalizedLANURL.isEmpty
        case .tailscale: return normalizedTailscaleURL != nil
        case .wormhole: return hasValidWormhole
        }
    }

    /// A new connection on this way.
    func line(_ route: ActiveRoute) -> (any MacLine)? {
        switch route {
        case .lan:
            return HomeLine(base: normalizedLANURL)
        case .tailscale:
            return normalizedTailscaleURL.flatMap { HomeLine(base: $0) }
        case .wormhole:
            guard let relay = normalizedWormholeURL, let room = wormholeRoomID, let proof = wormholeKey else { return nil }
            return RelayedLine(relay: relay, room: room, proof: proof)
        }
    }

    var normalizedLANURL: String {
        Self.normalizeBaseURL(lanURL)
    }

    var normalizedTailscaleURL: String? {
        guard let ts = tailscaleURL else { return nil }
        let normalized = Self.normalizeBaseURL(ts)
        return normalized.isEmpty ? nil : normalized
    }

    var normalizedWormholeURL: String? {
        guard let wh = wormholeURL else { return nil }
        return Self.validatedWormholeRelayURL(wh)
    }

    var hasValidWormhole: Bool {
        normalizedWormholeURL != nil &&
        Self.isValidWormholeRoomID(wormholeRoomID) &&
        Self.isValidWormholeKey(wormholeKey)
    }

    var preferredBaseURL: String? {
        switch activeRoute {
        case .lan:
            if !normalizedLANURL.isEmpty { return normalizedLANURL }
            if let ts = normalizedTailscaleURL, !ts.isEmpty { return ts }
            return normalizedWormholeURL
        case .tailscale:
            if let ts = normalizedTailscaleURL, !ts.isEmpty { return ts }
            if !normalizedLANURL.isEmpty { return normalizedLANURL }
            return normalizedWormholeURL
        case .wormhole:
            if let wh = normalizedWormholeURL, !wh.isEmpty { return wh }
            if !normalizedLANURL.isEmpty { return normalizedLANURL }
            return normalizedTailscaleURL
        }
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
        return decoded.count == 32
    }

    private static func isValidBareIPv6(_ host: String) -> Bool {
        var addr = in6_addr()
        return host.withCString { cstr in
            inet_pton(AF_INET6, cstr, &addr) == 1
        }
    }

    static func isLoopbackHost(_ host: String) -> Bool {
        let lowered = host
            .trimmingCharacters(in: CharacterSet(charactersIn: "[]"))
            .lowercased()
        return lowered == "127.0.0.1" || lowered == "localhost" || lowered == "::1"
    }

    /// Strictly validates and normalizes a Wormhole relay origin URL.
    /// Converts `wss://` or bare hostnames to `https://`. Rejects `http://` and `ws://`
    /// for all hosts outside explicit loopback (`127.0.0.1`, `localhost`, `::1`).
    static func validatedWormholeRelayURL(_ raw: String) -> String? {
        var trimmed = raw.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !trimmed.isEmpty else { return nil }

        if trimmed.rangeOfCharacter(from: .whitespacesAndNewlines) != nil ||
            trimmed.unicodeScalars.contains(where: { CharacterSet.controlCharacters.contains($0) }) {
            return nil
        }

        if !trimmed.contains("://") {
            if !trimmed.hasPrefix("["), isValidBareIPv6(trimmed) {
                trimmed = "https://[\(trimmed)]"
            } else {
                trimmed = "https://\(trimmed)"
            }
        }

        while trimmed.hasSuffix("/") {
            trimmed.removeLast()
        }

        guard var components = URLComponents(string: trimmed),
              let rawScheme = components.scheme?.lowercased() else {
            return nil
        }

        let normalizedScheme: String
        switch rawScheme {
        case "https", "wss":
            normalizedScheme = "https"
        case "http", "ws":
            normalizedScheme = "http"
        default:
            return nil
        }
        components.scheme = normalizedScheme

        guard components.user == nil,
              components.password == nil,
              components.query == nil,
              components.fragment == nil else {
            return nil
        }

        let cleanPath = components.path.trimmingCharacters(in: CharacterSet(charactersIn: "/"))
        guard cleanPath.isEmpty else {
            return nil
        }
        components.path = ""

        guard let host = components.host, !host.isEmpty else {
            return nil
        }

        if host.contains(":") {
            let unbracketed = host.trimmingCharacters(in: CharacterSet(charactersIn: "[]"))
            guard isValidBareIPv6(unbracketed) else {
                return nil
            }
        }

        if normalizedScheme == "http", !isLoopbackHost(host) {
            return nil
        }

        if let port = components.port {
            guard (1...65535).contains(port) else { return nil }
        }

        guard let normalizedURL = components.url?.absoluteString, !normalizedURL.isEmpty else {
            return nil
        }

        return normalizedURL
    }

    /// Strictly validates and normalizes a base HTTP(S) URL.
    /// Rejects non-http(s) schemes, empty hosts, invalid ports, userinfo, queries, fragments,
    /// and non-root paths. Properly brackets bare IPv6 literals while preserving `[ipv6]:port`.
    static func validatedBaseURL(_ raw: String) -> String? {
        var trimmed = raw.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !trimmed.isEmpty else { return nil }

        // Reject whitespace or control characters inside the URL string
        if trimmed.rangeOfCharacter(from: .whitespacesAndNewlines) != nil ||
            trimmed.unicodeScalars.contains(where: { CharacterSet.controlCharacters.contains($0) }) {
            return nil
        }

        if !trimmed.contains("://") {
            // If the entire input is a bare IPv6 literal (e.g., fd00::1), bracket it.
            // IPv6 with port must already be bracketed (e.g., [fd00::1]:8765).
            if !trimmed.hasPrefix("["), isValidBareIPv6(trimmed) {
                trimmed = "http://[\(trimmed)]"
            } else {
                trimmed = "http://\(trimmed)"
            }
        }

        while trimmed.hasSuffix("/") {
            trimmed.removeLast()
        }

        guard var components = URLComponents(string: trimmed) else {
            return nil
        }

        guard let scheme = components.scheme?.lowercased(),
              scheme == "http" || scheme == "https" else {
            return nil
        }
        components.scheme = scheme

        // Reject userinfo, query, fragment, and non-empty path on base URLs
        guard components.user == nil,
              components.password == nil,
              components.query == nil,
              components.fragment == nil else {
            return nil
        }

        let cleanPath = components.path.trimmingCharacters(in: CharacterSet(charactersIn: "/"))
        guard cleanPath.isEmpty else {
            return nil
        }
        components.path = ""

        guard let host = components.host, !host.isEmpty else {
            return nil
        }

        // If host contains colons (IPv6), ensure it is a valid IPv6 literal (not an unbracketed ipv6:port)
        if host.contains(":") {
            let unbracketed = host.trimmingCharacters(in: CharacterSet(charactersIn: "[]"))
            guard isValidBareIPv6(unbracketed) else {
                return nil
            }
        }

        if let port = components.port {
            guard (1...65535).contains(port) else { return nil }
        }

        guard let normalizedURL = components.url?.absoluteString, !normalizedURL.isEmpty else {
            return nil
        }

        return normalizedURL
    }

    static func isUnspecifiedHost(_ host: String) -> Bool {
        let lowered = host
            .trimmingCharacters(in: CharacterSet(charactersIn: "[]"))
            .lowercased()
        return lowered == "0.0.0.0" || lowered == "::"
    }

    /// Validates a remote host URL. On iOS, rejects loopback (`127.0.0.1`, `localhost`, `::1`)
    /// and unspecified (`0.0.0.0`, `::`) addresses because those always point back to the phone itself.
    static func validatedRemoteBaseURL(_ raw: String) -> String? {
        guard let valid = validatedBaseURL(raw) else { return nil }
        #if os(iOS)
        if let host = URL(string: valid)?.host, isLoopbackHost(host) || isUnspecifiedHost(host) {
            return nil
        }
        #endif
        return valid
    }

    static func normalizeBaseURL(_ raw: String) -> String {
        validatedBaseURL(raw) ?? ""
    }

    /// The code of a Mac that still has version 2 or older. No phone can use it any more: that Mac has to be
    /// updated first, and shows a new code then.
    static func isFromOldMac(_ raw: String) -> Bool {
        guard let link = URLComponents(string: raw.trimmingCharacters(in: .whitespacesAndNewlines)),
              link.scheme?.lowercased() == "hypergravity", link.host?.lowercased() == "pair" else { return false }
        let names = Set((link.queryItems ?? []).map { $0.name.lowercased() })
        return names.contains("token") && !names.contains("mac")
    }

    static func parsePairingURI(_ raw: String) -> ConnectionConfig? {
        let trimmed = raw.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !trimmed.isEmpty,
              let components = URLComponents(string: trimmed),
              let scheme = components.scheme?.lowercased(),
              scheme == "hypergravity",
              components.host?.lowercased() == "pair",
              components.user == nil,
              components.password == nil,
              components.fragment == nil,
              components.path.isEmpty || components.path == "/",
              let items = components.queryItems,
              !items.isEmpty else {
            return nil
        }

        // Reject duplicate query keys (case-insensitive)
        var map: [String: String] = [:]
        var seenKeys: Set<String> = []
        for item in items {
            let key = item.name.lowercased()
            if seenKeys.contains(key) {
                return nil
            }
            seenKeys.insert(key)
            if let value = item.value {
                map[key] = value
            }
        }

        let lanRaw = (map["lan"] ?? "").trimmingCharacters(in: .whitespacesAndNewlines)
        let tailscaleRaw = (map["tailscale"] ?? "").trimmingCharacters(in: .whitespacesAndNewlines)
        let wormholeRaw = (map["relay"] ?? "").trimmingCharacters(in: .whitespacesAndNewlines)
        let roomRaw = (map["place"] ?? "").trimmingCharacters(in: .whitespacesAndNewlines)
        let proofRaw = (map["proof"] ?? "").trimmingCharacters(in: .whitespacesAndNewlines)

        let wormholeURL: String?
        let wormholeRoomID: String?
        let wormholeKey: String?
        let hasAnyWormholeField = !wormholeRaw.isEmpty || !roomRaw.isEmpty || !proofRaw.isEmpty
        if hasAnyWormholeField {
            guard let validWH = validatedWormholeRelayURL(wormholeRaw),
                  isValidWormholeRoomID(roomRaw),
                  isValidWormholeKey(proofRaw) else {
                return nil
            }
            wormholeURL = validWH
            wormholeRoomID = roomRaw
            wormholeKey = proofRaw
        } else {
            wormholeURL = nil
            wormholeRoomID = nil
            wormholeKey = nil
        }

        let tailscale: String?
        if !tailscaleRaw.isEmpty {
            guard let validTS = validatedRemoteBaseURL(tailscaleRaw) else { return nil }
            tailscale = validTS
        } else {
            tailscale = nil
        }

        let lan: String
        if !lanRaw.isEmpty {
            if let validLAN = validatedRemoteBaseURL(lanRaw) {
                lan = validLAN
            } else if validatedBaseURL(lanRaw) != nil, (tailscale != nil || wormholeURL != nil) {
                // Drop loopback fallback (e.g. 127.0.0.1 from an offline PC) when another route is available.
                lan = ""
            } else {
                return nil
            }
        } else {
            lan = ""
        }

        let name = (map["name"] ?? "").trimmingCharacters(in: .whitespacesAndNewlines)
        let serverIDRaw = (map["server_id"] ?? "").trimmingCharacters(in: .whitespacesAndNewlines)
        let serverID = serverIDRaw.isEmpty ? nil : serverIDRaw
        let osRaw = (map["os"] ?? "").trimmingCharacters(in: .whitespacesAndNewlines).lowercased()
        let hostOS = osRaw.isEmpty ? nil : osRaw

        let hasAnyEndpoint = !lan.isEmpty || tailscale != nil || wormholeURL != nil
        guard hasAnyEndpoint, let mac = map["mac"], let invite = map["invite"],
              let keys = PhoneKeys.forCode(mac: mac, invite: invite) else {
            return nil
        }

        let initialRoute: ActiveRoute
        if !lan.isEmpty {
            initialRoute = .lan
        } else if tailscale != nil {
            initialRoute = .tailscale
        } else {
            initialRoute = .wormhole
        }

        return ConnectionConfig(
            macName: name.isEmpty ? "My computer" : name,
            lanURL: lan,
            tailscaleURL: tailscale,
            wormholeURL: wormholeURL,
            wormholeRoomID: wormholeRoomID,
            wormholeKey: wormholeKey,
            token: keys.token,
            activeRoute: initialRoute,
            serverID: serverID,
            hostOS: hostOS
        )
    }
}

enum ConnectionStoreError: LocalizedError, Sendable {
    case encodingFailed
    case keychainWriteFailed(OSStatus)

    var errorDescription: String? {
        switch self {
        case .encodingFailed:
            return Copy.Screen.labelCouldnTPreparePairingDetails
        case let .keychainWriteFailed(status):
            return Copy.Screen.labelCouldnTSaveTheKeyOnThis("\(status)")
        }
    }
}

enum ConnectionConfigStore {
    static let maxPairedComputers = 3
    private static let currentSchemaVersion = 3
    private static let keychainService = "net.oovra.hypergravity"
    private static let keychainConfigAccount = "connection_config"
    /// Not in a backup and not on the next phone, which gets keys of its own.
    private static let accessible = kSecAttrAccessibleAfterFirstUnlockThisDeviceOnly

    // Older versions kept their keys in these places. They open nothing any more, so they only go.
    private static let oldDefaults = [
        "net.oovra.hypergravity.connection.meta", "net.oovra.hypergravity.connection.token",
    ]
    private static let oldKeychainServices = [keychainService]
    private static let oldKeychainAccount = "bearer_token"

    private struct StoredConnectionRecord: Codable {
        var version: Int
        var macName: String
        var lanURL: String
        var tailscaleURL: String?
        var wormholeURL: String?
        var wormholeRoomID: String?
        var wormholeKey: String?
        var token: String
        var activeRoute: ActiveRoute
        var serverID: String?
        var hostOS: String?
        var hardwareSummary: String?

        func toConfig() -> ConnectionConfig {
            ConnectionConfig(
                macName: macName,
                lanURL: lanURL,
                tailscaleURL: tailscaleURL,
                wormholeURL: wormholeURL,
                wormholeRoomID: wormholeRoomID,
                wormholeKey: wormholeKey,
                token: token,
                activeRoute: activeRoute,
                serverID: serverID,
                hostOS: hostOS,
                hardwareSummary: hardwareSummary
            )
        }

        init(config: ConnectionConfig) {
            self.version = ConnectionConfigStore.currentSchemaVersion
            self.macName = config.macName
            self.lanURL = config.normalizedLANURL
            self.tailscaleURL = config.normalizedTailscaleURL
            self.wormholeURL = config.normalizedWormholeURL
            self.wormholeRoomID = config.wormholeRoomID
            self.wormholeKey = config.wormholeKey
            self.token = config.token
            self.activeRoute = config.activeRoute
            self.serverID = config.serverID
            self.hostOS = config.hostOS
            self.hardwareSummary = config.hardwareSummary
        }
    }

    private struct StoredComputersEnvelope: Codable {
        var version: Int
        var activeKey: String?
        var computers: [StoredConnectionRecord]
    }

    struct StoredState: Equatable, Sendable {
        var computers: [ConnectionConfig]
        var activeKey: String?

        var active: ConnectionConfig? {
            if let activeKey, let match = computers.first(where: { $0.computerKey == activeKey }) {
                return match
            }
            return computers.first
        }
    }

    static func loadState() -> StoredState {
        removeOldKeys()
        guard let data = readRawKeychainData() else {
            return StoredState(computers: [], activeKey: nil)
        }
        if let envelope = try? JSONDecoder().decode(StoredComputersEnvelope.self, from: data),
           envelope.version >= 3 {
            let valid = deduplicated(envelope.computers.filter { !$0.token.isEmpty }.map { $0.toConfig() })
            let active = envelope.activeKey.flatMap { key in valid.contains(where: { $0.computerKey == key }) ? key : nil }
                ?? valid.first?.computerKey
            return StoredState(computers: valid, activeKey: active)
        }
        if let legacy = try? JSONDecoder().decode(StoredConnectionRecord.self, from: data),
           !legacy.token.isEmpty {
            let config = legacy.toConfig()
            return StoredState(computers: [config], activeKey: config.computerKey)
        }
        return StoredState(computers: [], activeKey: nil)
    }

    static func loadAll() -> [ConnectionConfig] {
        loadState().computers
    }

    static func load() -> ConnectionConfig? {
        loadState().active
    }

    static func saveAll(_ computers: [ConnectionConfig], activeKey: String?) throws {
        let valid = deduplicated(computers.filter { !$0.token.isEmpty })
        guard !valid.isEmpty else {
            clear()
            return
        }
        let resolvedActive = activeKey.flatMap { key in valid.contains(where: { $0.computerKey == key }) ? key : nil }
            ?? valid.first?.computerKey
        let envelope = StoredComputersEnvelope(
            version: currentSchemaVersion,
            activeKey: resolvedActive,
            computers: valid.map(StoredConnectionRecord.init)
        )
        guard let data = try? JSONEncoder().encode(envelope) else {
            throw ConnectionStoreError.encodingFailed
        }
        // Persist all paired computers, active selection, routes, and secrets in ONE atomic Keychain write.
        try saveKeychainData(data, service: keychainService, account: keychainConfigAccount)
    }

    static func save(_ config: ConnectionConfig) throws {
        let state = loadState()
        if !config.isConfigured {
            try saveAll([config], activeKey: config.computerKey)
            return
        }
        var computers = state.computers.filter(\.isConfigured)
        if let idx = computers.firstIndex(where: { $0.matchesComputer(config) }) {
            computers[idx] = config
        } else if computers.count < maxPairedComputers {
            computers.append(config)
        } else if let activeIdx = state.activeKey.flatMap({ key in computers.firstIndex(where: { $0.computerKey == key }) }) {
            computers[activeIdx] = config
        } else {
            computers[0] = config
        }
        try saveAll(computers, activeKey: config.computerKey)
    }

    @discardableResult
    static func remove(computerKey: String) throws -> StoredState {
        var state = loadState()
        state.computers.removeAll { $0.computerKey == computerKey }
        if state.computers.isEmpty {
            clear()
            return StoredState(computers: [], activeKey: nil)
        }
        let nextActive = state.activeKey == computerKey ? state.computers.first?.computerKey : state.activeKey
        try saveAll(state.computers, activeKey: nextActive)
        return StoredState(computers: state.computers, activeKey: nextActive)
    }

    static func clear() {
        deleteKeychainItem(service: keychainService, account: keychainConfigAccount)
        removeOldKeys()
    }

    private static func deduplicated(_ items: [ConnectionConfig]) -> [ConnectionConfig] {
        var result: [ConnectionConfig] = []
        for item in items {
            if let existing = result.firstIndex(where: { $0.matchesComputer(item) }) {
                result[existing] = item
            } else if result.count < maxPairedComputers {
                result.append(item)
            }
        }
        return result
    }

    private static func removeOldKeys() {
        oldDefaults.forEach(UserDefaults.standard.removeObject)
        oldKeychainServices.forEach { deleteKeychainItem(service: $0, account: oldKeychainAccount) }
    }

    private static func saveKeychainData(_ data: Data, service: String, account: String) throws {
        let query: [String: Any] = [
            kSecClass as String: kSecClassGenericPassword,
            kSecAttrService as String: service,
            kSecAttrAccount as String: account
        ]
        let updateAttributes: [String: Any] = [
            kSecValueData as String: data,
            kSecAttrAccessible as String: accessible
        ]

        // Atomic in-place update so existing pairing data is never deleted before replacement succeeds.
        let updateStatus = SecItemUpdate(query as CFDictionary, updateAttributes as CFDictionary)
        if updateStatus == errSecSuccess {
            return
        }

        guard updateStatus == errSecItemNotFound else {
            throw ConnectionStoreError.keychainWriteFailed(updateStatus)
        }

        var addAttributes = query
        addAttributes[kSecValueData as String] = data
        addAttributes[kSecAttrAccessible as String] = accessible
        let addStatus = SecItemAdd(addAttributes as CFDictionary, nil)
        guard addStatus == errSecSuccess else {
            throw ConnectionStoreError.keychainWriteFailed(addStatus)
        }
    }

    private static func readRawKeychainData() -> Data? {
        let query: [String: Any] = [
            kSecClass as String: kSecClassGenericPassword,
            kSecAttrService as String: keychainService,
            kSecAttrAccount as String: keychainConfigAccount,
            kSecReturnData as String: true,
            kSecMatchLimit as String: kSecMatchLimitOne
        ]
        var result: AnyObject?
        let status = SecItemCopyMatching(query as CFDictionary, &result)
        guard status == errSecSuccess, let data = result as? Data else { return nil }
        return data
    }

    private static func deleteKeychainItem(service: String, account: String) {
        let query: [String: Any] = [
            kSecClass as String: kSecClassGenericPassword,
            kSecAttrService as String: service,
            kSecAttrAccount as String: account
        ]
        SecItemDelete(query as CFDictionary)
    }
}

// MARK: - Enums

enum AgentMode: String, Codable, CaseIterable, Identifiable, Sendable {
    case ask
    case plan
    case agent
    case auto
    case bypass

    static func offered(bypass: Bool) -> [Self] {
        bypass ? allCases : [.ask, .plan, .agent, .auto]
    }

    static func session(_ word: String?, bypass: Bool?) -> Self {
        if word == "auto", bypass == true { return .bypass }
        return offered(bypass: false).first { $0.rawValue == word } ?? .agent
    }

    var wire: Self { self == .bypass ? .auto : self }

    var id: String { rawValue }

    /// How it is typed, as in "/mode confirm". The wire keeps the older word, and so may whoever types it.
    var word: String { self == .agent ? "confirm" : rawValue }

    static func typed(_ word: String) -> Self? {
        allCases.first { $0.word == word.lowercased() } ?? Self(rawValue: word.lowercased())
    }

    var label: String {
        switch self {
        case .ask: return Copy.Screen.labelAsk
        case .plan: return Copy.Screen.labelPlan
        case .agent: return Copy.Freely.confirmLabel
        case .auto: return Copy.Screen.labelAuto
        case .bypass: return Copy.Freely.bypassLabel
        }
    }

    var shortDescription: String {
        switch self {
        case .ask: return Copy.Screen.labelReadsAndAnswersMakesNoChanges
        case .plan: return Copy.Screen.labelReadsAndPlansFirstMakesNoChanges
        case .agent: return Copy.Screen.labelAsksBeforeEditingFilesOrRunningCommands
        case .auto, .bypass: return explanation()
        }
    }
}

enum SandboxPolicy: String, Codable, CaseIterable, Identifiable, Sendable {
    case workspace
    case readOnly = "read_only"
    case unrestricted

    var id: String { rawValue }

    var label: String {
        switch self {
        case .workspace: return Copy.Screen.labelProject
        case .readOnly: return Copy.Screen.labelReadOnly
        case .unrestricted: return Copy.Screen.labelUnrestricted
        }
    }

    var shortDescription: String {
        switch self {
        case .workspace: return Copy.Screen.labelCommandsCanOnlyWriteInYourProject
        case .readOnly: return Copy.Screen.labelCommandsCanTWriteFilesAnywhere
        case .unrestricted: return Copy.Screen.labelCommandsCanWriteAnywhereXcodeDockerHomebrew
        }
    }
}

/// How hard a model or agent thinks before answering. Accepts any word the helper sends so
/// new levels show up without breaking the list.
struct ReasoningEffort: RawRepresentable, Codable, Hashable, Identifiable, Sendable {
    let rawValue: String

    var id: String { rawValue }

    static let none = ReasoningEffort(rawValue: "none")
    static let on = ReasoningEffort(rawValue: "on")
    static let minimal = ReasoningEffort(rawValue: "minimal")
    static let low = ReasoningEffort(rawValue: "low")
    static let medium = ReasoningEffort(rawValue: "medium")
    static let high = ReasoningEffort(rawValue: "high")
    static let xhigh = ReasoningEffort(rawValue: "xhigh")
    static let max = ReasoningEffort(rawValue: "max")
    static let ultra = ReasoningEffort(rawValue: "ultra")
    static let persistent = ReasoningEffort(rawValue: "persistent")

    /// Known levels from least to most.
    static let knownOrder: [ReasoningEffort] = [
        .none, .on, .minimal, .low, .medium, .high, .xhigh, .max, .ultra, .persistent,
    ]

    /// Fallback for an older helper that sends no `efforts` for models on this Mac.
    static let fallbackLevels: [ReasoningEffort] = [.low, .medium, .high, .xhigh]

    init(rawValue: String) {
        self.rawValue = rawValue
    }

    init(_ rawValue: String) {
        self.rawValue = rawValue
    }

    init(from decoder: Decoder) throws {
        let raw = try decoder.singleValueContainer().decode(String.self)
            .trimmingCharacters(in: .whitespacesAndNewlines)
        guard !raw.isEmpty else {
            throw DecodingError.dataCorrupted(
                .init(codingPath: decoder.codingPath, debugDescription: "Empty reasoning effort.")
            )
        }
        rawValue = raw
    }

    func encode(to encoder: Encoder) throws {
        var container = encoder.singleValueContainer()
        try container.encode(rawValue)
    }

    /// The nearest level among `available`: the same level, else the next one up in `knownOrder`,
    /// else the highest there is. For `["none", "on"]`, `on` matches every level except `none`.
    func nearest(in available: [ReasoningEffort]) -> ReasoningEffort? {
        guard !available.isEmpty else { return nil }
        if available.contains(self) { return self }
        if Set(available) == [.none, .on] { return self == .none ? ReasoningEffort.none : ReasoningEffort.on }
        if let wished = Self.knownOrder.firstIndex(of: self) {
            let higher = available.compactMap { level -> (Int, ReasoningEffort)? in
                guard let rank = Self.knownOrder.firstIndex(of: level), rank >= wished else { return nil }
                return (rank, level)
            }
            if let nextUp = higher.min(by: { $0.0 < $1.0 }) {
                return nextUp.1
            }
        }
        return available.last
    }

    /// Deduplicates raw effort words while keeping the helper's order.
    static func unique(_ raw: [String]) -> [ReasoningEffort] {
        var seen: Set<String> = []
        var result: [ReasoningEffort] = []
        for entry in raw {
            let trimmed = entry.trimmingCharacters(in: .whitespacesAndNewlines)
            guard !trimmed.isEmpty, seen.insert(trimmed).inserted else { continue }
            result.append(ReasoningEffort(rawValue: trimmed))
        }
        return result
    }

    var label: String { word }

    var fullLabel: String { word }
}

enum MessageRole: String, Codable, Sendable {
    case user
    case assistant
    case tool
    case steer
}

enum ToolCallStatus: String, Codable, Sendable {
    case pendingApproval = "pending_approval"
    case waitingAnswer = "waiting_answer"
    case running
    case completed
    case rejected
    case error

    var displayLabel: String {
        switch self {
        case .pendingApproval: return Copy.Screen.labelNeedsApproval
        case .waitingAnswer: return Copy.Screen.labelWaitingForYou
        case .running: return Copy.Screen.labelRunning
        case .completed: return Copy.Screen.labelDone
        case .rejected: return Copy.Screen.labelDenied
        case .error: return Copy.Screen.labelFailed
        }
    }
}

enum ApprovalDecision: String, Codable, Sendable {
    case approve
    case reject
    case approveSession = "approve_session"
    /// The same command, in this project, from now on.
    case approveAlways = "approve_always"
    /// The same Git hook file hash, in this project, from now on.
    case approveHook = "approve_hook"
    /// Allow one external origin for this session only (non-risky browser requests).
    case allowSite = "allow_site"
}

enum SteerMode: String, Codable, Sendable {
    case queue
    case interrupt
}

enum PlanStepStatus: String, Codable, Hashable, Sendable {
    case pending
    case inProgress = "in_progress"
    case done
    case failed
    case skipped
}

enum AgentState: String, Codable, Sendable {
    case idle
    case loadingModel = "loading_model"
    case thinking
    case streaming
    case waitingApproval = "waiting_approval"
    case waitingAnswer = "waiting_answer"
    case runningTool = "running_tool"

    var isActive: Bool {
        self != .idle
    }

    var canSteer: Bool {
        switch self {
        case .loadingModel, .thinking, .streaming, .runningTool, .waitingApproval, .waitingAnswer:
            return true
        case .idle:
            return false
        }
    }

    var defaultLabel: String {
        switch self {
        case .idle: return Copy.Screen.labelReady
        case .loadingModel: return Copy.Screen.labelLoadingModel
        case .thinking: return Copy.Screen.labelThinking
        case .streaming: return Copy.Screen.labelWriting
        case .waitingApproval: return Copy.Screen.labelWaitingForApproval
        case .waitingAnswer: return Copy.Screen.labelWaitingForYou
        case .runningTool: return Copy.Screen.labelRunningATool
        }
    }
}

// MARK: - Plan, Steering, Questions

struct PlanStep: Codable, Identifiable, Equatable, Hashable, Sendable {
    var id: String { "\(title)::\(status.rawValue)" }
    let title: String
    let status: PlanStepStatus

    init(title: String, status: PlanStepStatus = .pending) {
        self.title = title
        self.status = status
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        title = try c.decodeIfPresent(String.self, forKey: .title) ?? ""
        let raw = try c.decodeIfPresent(String.self, forKey: .status) ?? "pending"
        status = PlanStepStatus(rawValue: raw) ?? .pending
    }
}

struct TurnWorker: Codable, Identifiable, Hashable, Sendable {
    let agentID: String
    let modelID: String
    let name: String
    let modelName: String
    var blocked: String?

    var effort: String?
    var efforts: [String]?

    var id: String { [agentID, modelID, effort].compactMap { $0 }.joined(separator: "\n") }
    var title: String { [name, name == modelName ? nil : modelName, effort].compactMap { $0 }.joined(separator: " · ") }

    func refreshed(from workers: [TurnWorker]) -> TurnWorker? {
        guard var current = workers.first(where: { $0.agentID == agentID && $0.modelID == modelID }),
              effort.map({ current.efforts?.contains($0) == true }) ?? true else { return nil }
        current.effort = effort
        return current
    }

    enum CodingKeys: String, CodingKey {
        case agentID = "agent_id", modelID = "model_id", modelName = "model_name"
        case name, blocked, effort, efforts
    }
}

struct QueuedSteer: Codable, Identifiable, Equatable, Sendable {
    /// Only messages delivered together can trade places. Older helpers omit this.
    var queueGroup: String?
    var worker: TurnWorker?
    let id: String
    let content: String
    var canChange = false
    /// A Stop came before it was sent. Only a person sends it now.
    var paused = false
    let mode: SteerMode
    var imageDataURLs: [String]
    var audioClips: [AudioClip] = []
    // Only the helper has the queued bytes. Cancelling to resend would discard them.
    var canResend: Bool { audioClips.isEmpty }
    let createdAt: String
    var pins: [PreviewPin] = []
    var attachments: [MessageAttachment] = []

    enum CodingKeys: String, CodingKey {
        case id
        case content
        case worker
        case queueGroup = "queue_group"
        case canChange = "can_change"
        case paused
        case mode
        case imageDataURLs = "image_data_urls"
        case audioClips = "audio_clips"
        case createdAt = "created_at"
        case pins, attachments
    }

    init(
        id: String,
        content: String,
        mode: SteerMode = .queue,
        imageDataURLs: [String] = [],
        createdAt: String = "",
        attachments: [MessageAttachment] = []
    ) {
        self.id = id
        self.content = content
        self.mode = mode
        self.imageDataURLs = imageDataURLs
        self.createdAt = createdAt
        self.attachments = attachments
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        id = try c.decode(String.self, forKey: .id)
        content = try c.decodeIfPresent(String.self, forKey: .content) ?? ""
        worker = c.kindly(.worker)
        queueGroup = c.kindly(.queueGroup)
        canChange = try c.decodeIfPresent(Bool.self, forKey: .canChange) ?? false
        let rawMode = try c.decodeIfPresent(String.self, forKey: .mode) ?? "queue"
        paused = try c.decodeIfPresent(Bool.self, forKey: .paused) ?? false
        mode = SteerMode(rawValue: rawMode) ?? .queue
        imageDataURLs = try c.decodeIfPresent([String].self, forKey: .imageDataURLs) ?? []
        audioClips = c.kindly(all: .audioClips)
        createdAt = try c.decodeIfPresent(String.self, forKey: .createdAt) ?? ""
        pins = Array(c.kindly(all: .pins).prefix(PreviewPin.maxPerMessage))
        attachments = MessageAttachment.capped(c.kindly(all: .attachments))
    }
}

struct UserQuestion: Codable, Identifiable, Equatable, Sendable {
    let id: String
    let sessionID: String
    let toolCallID: String
    let question: String
    let options: [String]
    let allowCustom: Bool
    let createdAt: String

    enum CodingKeys: String, CodingKey {
        case id
        case sessionID = "session_id"
        case toolCallID = "tool_call_id"
        case question
        case options
        case allowCustom = "allow_custom"
        case createdAt = "created_at"
    }

    init(
        id: String,
        sessionID: String,
        toolCallID: String,
        question: String,
        options: [String],
        allowCustom: Bool = true,
        createdAt: String = ""
    ) {
        self.id = id
        self.sessionID = sessionID
        self.toolCallID = toolCallID
        self.question = question
        self.options = options
        self.allowCustom = allowCustom
        self.createdAt = createdAt
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        id = try c.decode(String.self, forKey: .id)
        sessionID = try c.decodeIfPresent(String.self, forKey: .sessionID) ?? ""
        toolCallID = try c.decodeIfPresent(String.self, forKey: .toolCallID) ?? ""
        question = try c.decodeIfPresent(String.self, forKey: .question) ?? ""
        options = try c.decodeIfPresent([String].self, forKey: .options) ?? []
        allowCustom = try c.decodeIfPresent(Bool.self, forKey: .allowCustom) ?? true
        createdAt = try c.decodeIfPresent(String.self, forKey: .createdAt) ?? ""
    }
}

struct ModelLoadProgress: Equatable, Sendable {
    let modelID: String
    let progress: Double
    let detail: String?

    var clampedProgress: Double {
        min(max(progress, 0.0), 1.0)
    }

    var percentText: String {
        "\(Int((clampedProgress * 100.0).rounded()))%"
    }
}

// MARK: - REST Response & Request Models

struct HealthResponse: Codable, Sendable {
    let status: String
    let app: String
    let serverID: String?
    let hostname: String
    let version: String
    let os: String?
    let arch: String?
    let modelStream: Int?

    enum CodingKeys: String, CodingKey {
        case status
        case app
        case serverID = "server_id"
        case hostname
        case version
        case os
        case arch
        case modelStream = "model_stream"
    }

    init(
        status: String = "ok",
        app: String = "Hypergravity",
        serverID: String? = nil,
        hostname: String,
        version: String,
        os: String? = nil,
        arch: String? = nil,
        modelStream: Int? = nil
    ) {
        self.status = status
        self.app = app
        self.serverID = serverID
        self.hostname = hostname
        self.version = version
        self.os = os
        self.arch = arch
        self.modelStream = modelStream
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        let rawServerID = try c.decodeIfPresent(String.self, forKey: .serverID)?
            .trimmingCharacters(in: .whitespacesAndNewlines)
        let serverID = (rawServerID?.isEmpty == false) ? rawServerID : nil
        let rawOS = try c.decodeIfPresent(String.self, forKey: .os)?
            .trimmingCharacters(in: .whitespacesAndNewlines).lowercased()
        let decodedOS = (rawOS?.isEmpty == false) ? rawOS : nil
        let rawArch = try c.decodeIfPresent(String.self, forKey: .arch)?
            .trimmingCharacters(in: .whitespacesAndNewlines).lowercased()
        let decodedArch = (rawArch?.isEmpty == false) ? rawArch : nil
        let decodedModelStream = try c.decodeIfPresent(Int.self, forKey: .modelStream)
        let isMinimalComputerProfile = serverID != nil && (decodedModelStream != nil || decodedOS != nil)

        let decodedStatus: String
        if let rawStatus = try c.decodeIfPresent(String.self, forKey: .status)?
            .trimmingCharacters(in: .whitespacesAndNewlines) {
            guard rawStatus == "ok" else {
                throw DecodingError.dataCorruptedError(
                    forKey: .status,
                    in: c,
                    debugDescription: "Expected health status 'ok', got '\(rawStatus)'."
                )
            }
            decodedStatus = rawStatus
        } else if isMinimalComputerProfile {
            decodedStatus = "ok"
        } else {
            throw DecodingError.keyNotFound(
                CodingKeys.status,
                .init(codingPath: c.codingPath, debugDescription: "Missing health status.")
            )
        }

        let decodedApp: String
        if let rawApp = try c.decodeIfPresent(String.self, forKey: .app)?
            .trimmingCharacters(in: .whitespacesAndNewlines) {
            guard rawApp == "Hypergravity" else {
                throw DecodingError.dataCorruptedError(
                    forKey: .app,
                    in: c,
                    debugDescription: "Expected app 'Hypergravity', got '\(rawApp)'."
                )
            }
            decodedApp = rawApp
        } else if isMinimalComputerProfile {
            decodedApp = "Hypergravity"
        } else {
            throw DecodingError.keyNotFound(
                CodingKeys.app,
                .init(codingPath: c.codingPath, debugDescription: "Missing app identifier.")
            )
        }

        let decodedHostname = try c.decode(String.self, forKey: .hostname)
            .trimmingCharacters(in: .whitespacesAndNewlines)
        guard !decodedHostname.isEmpty else {
            throw DecodingError.dataCorruptedError(
                forKey: .hostname,
                in: c,
                debugDescription: "Health response missing non-empty hostname."
            )
        }

        let decodedVersion = try c.decode(String.self, forKey: .version)
            .trimmingCharacters(in: .whitespacesAndNewlines)
        guard !decodedVersion.isEmpty else {
            throw DecodingError.dataCorruptedError(
                forKey: .version,
                in: c,
                debugDescription: "Health response missing non-empty version."
            )
        }

        self.status = decodedStatus
        self.app = decodedApp
        self.serverID = serverID
        self.hostname = decodedHostname
        self.version = decodedVersion
        self.os = decodedOS
        self.arch = decodedArch
        self.modelStream = decodedModelStream
    }
}

struct GPUInfo: Codable, Equatable, Sendable, Identifiable {
    let name: String
    let vendor: String?
    let backend: String?
    let memoryTotalGB: Double?
    let memoryUsedGB: Double?
    let memoryAvailableGB: Double?
    let unified: Bool

    var id: String { "\(vendor ?? "")|\(name)|\(memoryTotalGB ?? 0)" }

    enum CodingKeys: String, CodingKey {
        case name
        case vendor
        case backend
        case memoryTotalGB = "memory_total_gb"
        case memoryUsedGB = "memory_used_gb"
        case memoryAvailableGB = "memory_available_gb"
        case unified
    }

    init(
        name: String,
        vendor: String? = nil,
        backend: String? = nil,
        memoryTotalGB: Double? = nil,
        memoryUsedGB: Double? = nil,
        memoryAvailableGB: Double? = nil,
        unified: Bool = false
    ) {
        self.name = name
        self.vendor = vendor
        self.backend = backend
        self.memoryTotalGB = memoryTotalGB
        self.memoryUsedGB = memoryUsedGB
        self.memoryAvailableGB = memoryAvailableGB
        self.unified = unified
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        name = try c.decodeIfPresent(String.self, forKey: .name) ?? ""
        vendor = try c.decodeIfPresent(String.self, forKey: .vendor)
        backend = try c.decodeIfPresent(String.self, forKey: .backend)
        memoryTotalGB = try c.decodeIfPresent(Double.self, forKey: .memoryTotalGB)
        memoryUsedGB = try c.decodeIfPresent(Double.self, forKey: .memoryUsedGB)
        memoryAvailableGB = try c.decodeIfPresent(Double.self, forKey: .memoryAvailableGB)
        unified = try c.decodeIfPresent(Bool.self, forKey: .unified) ?? false
    }
}

struct HardwareInfo: Codable, Equatable, Sendable {
    let os: String?
    let osName: String?
    let arch: String?
    let cpu: String?
    let memoryUnified: Bool
    let memoryTotalGB: Double?
    let memoryUsedGB: Double?
    let memoryAvailableGB: Double?
    let gpuName: String?
    let gpuVendor: String?
    let gpuBackend: String?
    let gpuCount: Int
    let gpuMemoryTotalGB: Double?
    let gpuMemoryUsedGB: Double?
    let gpuMemoryAvailableGB: Double?
    let gpus: [GPUInfo]

    enum CodingKeys: String, CodingKey {
        case os
        case osName = "os_name"
        case arch
        case cpu
        case memoryUnified = "memory_unified"
        case memoryTotalGB = "memory_total_gb"
        case memoryUsedGB = "memory_used_gb"
        case memoryAvailableGB = "memory_available_gb"
        case gpuName = "gpu_name"
        case gpuVendor = "gpu_vendor"
        case gpuBackend = "gpu_backend"
        case gpuCount = "gpu_count"
        case gpuMemoryTotalGB = "gpu_memory_total_gb"
        case gpuMemoryUsedGB = "gpu_memory_used_gb"
        case gpuMemoryAvailableGB = "gpu_memory_available_gb"
        case gpus
    }

    init(
        os: String? = nil,
        osName: String? = nil,
        arch: String? = nil,
        cpu: String? = nil,
        memoryUnified: Bool = false,
        memoryTotalGB: Double? = nil,
        memoryUsedGB: Double? = nil,
        memoryAvailableGB: Double? = nil,
        gpuName: String? = nil,
        gpuVendor: String? = nil,
        gpuBackend: String? = nil,
        gpuCount: Int = 0,
        gpuMemoryTotalGB: Double? = nil,
        gpuMemoryUsedGB: Double? = nil,
        gpuMemoryAvailableGB: Double? = nil,
        gpus: [GPUInfo] = []
    ) {
        self.os = os
        self.osName = osName
        self.arch = arch
        self.cpu = cpu
        self.memoryUnified = memoryUnified
        self.memoryTotalGB = memoryTotalGB
        self.memoryUsedGB = memoryUsedGB
        self.memoryAvailableGB = memoryAvailableGB
        self.gpuName = gpuName
        self.gpuVendor = gpuVendor
        self.gpuBackend = gpuBackend
        self.gpuCount = gpuCount
        self.gpuMemoryTotalGB = gpuMemoryTotalGB
        self.gpuMemoryUsedGB = gpuMemoryUsedGB
        self.gpuMemoryAvailableGB = gpuMemoryAvailableGB
        self.gpus = gpus
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        os = try c.decodeIfPresent(String.self, forKey: .os)?.trimmingCharacters(in: .whitespacesAndNewlines).lowercased()
        osName = try c.decodeIfPresent(String.self, forKey: .osName)?.trimmingCharacters(in: .whitespacesAndNewlines)
        arch = try c.decodeIfPresent(String.self, forKey: .arch)?.trimmingCharacters(in: .whitespacesAndNewlines).lowercased()
        cpu = try c.decodeIfPresent(String.self, forKey: .cpu)?.trimmingCharacters(in: .whitespacesAndNewlines)
        memoryUnified = try c.decodeIfPresent(Bool.self, forKey: .memoryUnified) ?? false
        memoryTotalGB = try c.decodeIfPresent(Double.self, forKey: .memoryTotalGB)
        memoryUsedGB = try c.decodeIfPresent(Double.self, forKey: .memoryUsedGB)
        memoryAvailableGB = try c.decodeIfPresent(Double.self, forKey: .memoryAvailableGB)
        gpuName = try c.decodeIfPresent(String.self, forKey: .gpuName)?.trimmingCharacters(in: .whitespacesAndNewlines)
        gpuVendor = try c.decodeIfPresent(String.self, forKey: .gpuVendor)?.trimmingCharacters(in: .whitespacesAndNewlines).lowercased()
        gpuBackend = try c.decodeIfPresent(String.self, forKey: .gpuBackend)?.trimmingCharacters(in: .whitespacesAndNewlines).lowercased()
        gpuCount = max(0, try c.decodeIfPresent(Int.self, forKey: .gpuCount) ?? 0)
        gpuMemoryTotalGB = try c.decodeIfPresent(Double.self, forKey: .gpuMemoryTotalGB)
        gpuMemoryUsedGB = try c.decodeIfPresent(Double.self, forKey: .gpuMemoryUsedGB)
        gpuMemoryAvailableGB = try c.decodeIfPresent(Double.self, forKey: .gpuMemoryAvailableGB)
        gpus = try c.decodeIfPresent([GPUInfo].self, forKey: .gpus) ?? []
    }

    var hasDiscreteGPU: Bool {
        !memoryUnified && (gpuName?.isEmpty == false) && (gpuMemoryTotalGB == nil || (gpuMemoryTotalGB ?? 0) >= 2.0)
    }

    var hasDiscreteVRAM: Bool {
        !memoryUnified && (gpuMemoryTotalGB ?? 0) >= 2.0
    }

    var vramUsageRatio: Double? {
        guard hasDiscreteVRAM, let total = gpuMemoryTotalGB, total > 0 else { return nil }
        if let used = gpuMemoryUsedGB {
            return min(max(used / total, 0), 1)
        }
        if let avail = gpuMemoryAvailableGB {
            return min(max((total - avail) / total, 0), 1)
        }
        return nil
    }
}

struct ServerStatus: Codable, Equatable, Sendable {
    let bypassModes: Bool
    /// Work without a project gets a folder of its own there. An older helper only answers questions.
    let workWithoutProject: Bool
    let startsAgentsEarly: Bool
    let startsLive: Bool
    /// Documents can go along with a message. An older helper takes only pictures.
    let takesFiles: Bool
    let serverID: String?
    let hostname: String
    let os: String?
    let arch: String?
    let hardware: HardwareInfo?
    let lanURL: String?
    let tailscaleURL: String?
    let wormholeURL: String?
    let wormholeConnected: Bool
    let lmStudioOnline: Bool
    let loadedModels: [String]
    let defaultWorkspace: String
    let memoryTotalGB: Double
    let memoryUsedGB: Double
    let memoryAvailableGB: Double
    let swapUsedGB: Double
    /// What the loaded model takes in all, as the host measures it. `nil` where it can't tell.
    let modelMemoryGB: Double?
    /// The part of that which the host has moved out of memory because nobody used it.
    let modelMovedOutGB: Double?
    /// What the loaded or loading model does at this moment. `nil` when none or from an older helper.
    let model: ModelNow?
    /// The model that was loaded before, and why it went out of memory.
    let lastModel: LastModel?
    /// Whether push alerts can be sent through the relay for paired phones.
    let pushReady: Bool
    /// Number of paired phones registered for push alerts.
    let pushDevices: Int

    enum CodingKeys: String, CodingKey {
        case serverID = "server_id"
        case hostname
        case os
        case arch
        case hardware
        case lanURL = "lan_url"
        case tailscaleURL = "tailscale_url"
        case wormholeURL = "wormhole_url"
        case wormholeConnected = "wormhole_connected"
        case lmStudioOnline = "lm_studio_online"
        case loadedModels = "loaded_models"
        case defaultWorkspace = "default_workspace"
        case memoryTotalGB = "memory_total_gb"
        case memoryUsedGB = "memory_used_gb"
        case memoryAvailableGB = "memory_available_gb"
        case swapUsedGB = "swap_used_gb"
        case modelMemoryGB = "model_memory_gb"
        case modelMovedOutGB = "model_moved_out_gb"
        case model
        case lastModel = "last_model"
        case bypassModes = "bypass_modes"
        case workWithoutProject = "work_without_project"
        case startsAgentsEarly = "starts_agents_early"
        case startsLive = "starts_live"
        case takesFiles = "takes_files"
        case pushReady = "push_ready"
        case pushDevices = "push_devices"
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        let rawServerID = try c.decodeIfPresent(String.self, forKey: .serverID)?
            .trimmingCharacters(in: .whitespacesAndNewlines)
        serverID = (rawServerID?.isEmpty == false) ? rawServerID : nil
        hostname = try c.decodeIfPresent(String.self, forKey: .hostname) ?? "Computer"
        let rawOS = try c.decodeIfPresent(String.self, forKey: .os)?
            .trimmingCharacters(in: .whitespacesAndNewlines).lowercased()
        os = (rawOS?.isEmpty == false) ? rawOS : nil
        let rawArch = try c.decodeIfPresent(String.self, forKey: .arch)?
            .trimmingCharacters(in: .whitespacesAndNewlines).lowercased()
        arch = (rawArch?.isEmpty == false) ? rawArch : nil
        hardware = c.kindly(.hardware)
        lanURL = try c.decodeIfPresent(String.self, forKey: .lanURL)
        tailscaleURL = try c.decodeIfPresent(String.self, forKey: .tailscaleURL)
        wormholeURL = try c.decodeIfPresent(String.self, forKey: .wormholeURL)
        wormholeConnected = try c.decodeIfPresent(Bool.self, forKey: .wormholeConnected) ?? false
        lmStudioOnline = try c.decodeIfPresent(Bool.self, forKey: .lmStudioOnline) ?? false
        loadedModels = try c.decodeIfPresent([String].self, forKey: .loadedModels) ?? []
        defaultWorkspace = try c.decodeIfPresent(String.self, forKey: .defaultWorkspace) ?? ""
        memoryTotalGB = try c.decodeIfPresent(Double.self, forKey: .memoryTotalGB) ?? 0
        memoryUsedGB = try c.decodeIfPresent(Double.self, forKey: .memoryUsedGB) ?? 0
        memoryAvailableGB = try c.decodeIfPresent(Double.self, forKey: .memoryAvailableGB) ?? 0
        swapUsedGB = try c.decodeIfPresent(Double.self, forKey: .swapUsedGB) ?? 0
        modelMemoryGB = try c.decodeIfPresent(Double.self, forKey: .modelMemoryGB)
        modelMovedOutGB = try c.decodeIfPresent(Double.self, forKey: .modelMovedOutGB)
        model = c.kindly(.model)
        lastModel = c.kindly(.lastModel)
        bypassModes = c.kindly(.bypassModes) ?? false
        workWithoutProject = c.kindly(.workWithoutProject) ?? false
        startsAgentsEarly = c.kindly(.startsAgentsEarly) ?? false
        startsLive = c.kindly(.startsLive) ?? false
        takesFiles = c.kindly(.takesFiles) ?? false
        pushReady = c.kindly(.pushReady) ?? false
        pushDevices = max(0, c.kindly(.pushDevices) ?? 0)
    }

    var hasMemoryTelemetry: Bool {
        memoryTotalGB > 0
    }

    var memoryUsageRatio: Double {
        guard memoryTotalGB > 0 else { return 0 }
        return min(max(memoryUsedGB / memoryTotalGB, 0), 1)
    }
}

struct LoadModelRequest: Codable, Sendable {
    let modelID: String
    let contextLength: Int

    enum CodingKeys: String, CodingKey {
        case modelID = "model_id"
        case contextLength = "context_length"
    }
}

struct LoadModelResponse: Codable, Sendable {
    let status: String
    let modelID: String
    let contextLength: Int?

    enum CodingKeys: String, CodingKey {
        case status
        case modelID = "model_id"
        case contextLength = "context_length"
    }
}

struct UnloadModelResponse: Codable, Sendable {
    let status: String
}

struct WorkspaceResponse: Codable, Equatable, Sendable {
    let currentPath: String
    let parentPath: String?
    let quickPaths: [QuickPath]
    let entries: [WorkspaceEntry]

    enum CodingKeys: String, CodingKey {
        case currentPath = "current_path"
        case parentPath = "parent_path"
        case quickPaths = "quick_paths"
        case entries
    }
}

struct QuickPath: Codable, Identifiable, Equatable, Sendable {
    var id: String { path }
    let name: String
    let path: String
}

struct WorkspaceEntry: Codable, Identifiable, Equatable, Sendable {
    var id: String { path }
    let name: String
    let path: String
    let isDir: Bool

    enum CodingKeys: String, CodingKey {
        case name
        case path
        case isDir = "is_dir"
    }
}

struct WorkspaceChangesResponse: Codable, Equatable, Sendable {
    let isGitRepo: Bool
    let branch: String?
    let files: [ChangedFileItem]
    var tree: String?
    var guardFindings: [GuardFinding]
    var readFirst: ReadFirst?
    var review: ChangeReview?
    var comments: [LineComment]

    enum CodingKeys: String, CodingKey {
        case isGitRepo = "is_git_repo"
        case branch
        case files
        case tree
        case guardFindings = "guard_findings"
        case readFirst = "read_first"
        case review
        case comments
    }

    init(
        isGitRepo: Bool = false,
        branch: String? = nil,
        files: [ChangedFileItem] = [],
        tree: String? = nil,
        guardFindings: [GuardFinding] = [],
        readFirst: ReadFirst? = nil,
        review: ChangeReview? = nil,
        comments: [LineComment] = []
    ) {
        self.isGitRepo = isGitRepo
        self.branch = branch
        self.files = files
        self.tree = tree
        self.guardFindings = guardFindings
        self.readFirst = readFirst
        self.review = review
        self.comments = comments
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        isGitRepo = c.kindly(.isGitRepo) ?? false
        branch = c.kindly(.branch)
        files = c.kindly(all: .files)
        tree = c.kindly(.tree)
        guardFindings = c.kindly(all: .guardFindings)
        readFirst = c.kindly(.readFirst)
        review = c.kindly(.review)
        comments = c.kindly(all: .comments)
    }
}

struct ChangedFileItem: Codable, Identifiable, Equatable, Sendable {
    var id: String { path }
    let path: String
    let status: String
    let diff: String
    /// Whether this session changed it. `nil` from a helper that does not say.
    var isOwn: Bool?
    var contentHash: String?
    /// `nil` from a helper that does not track fine marks.
    var isFine: Bool?
    /// Canonical server hunks; empty from an older helper.
    var parts: [FilePart]
    /// Structural word diff sentences for binary documents; empty from an older helper.
    var docDiff: [String]
    /// Additional document diff lines beyond `docDiff`.
    var docDiffMore: Int

    /// What changed in a document, one sentence a line, and how much more there is.
    var docLines: [String] {
        docDiffMore > 0 && !docDiff.isEmpty ? docDiff + [Copy.Docs.moreDiffLines(docDiffMore)] : docDiff
    }

    enum CodingKeys: String, CodingKey {
        case path, status, diff, parts
        case isOwn = "is_own"
        case contentHash = "content_hash"
        case isFine = "is_fine"
        case docDiff = "doc_diff"
        case docDiffMore = "doc_diff_more"
    }

    init(
        path: String,
        status: String,
        diff: String = "",
        isOwn: Bool? = nil,
        contentHash: String? = nil,
        isFine: Bool? = nil,
        parts: [FilePart] = [],
        docDiff: [String] = [],
        docDiffMore: Int = 0
    ) {
        self.path = path
        self.status = status
        self.diff = diff
        self.isOwn = isOwn
        self.contentHash = contentHash
        self.isFine = isFine
        self.parts = parts
        self.docDiff = docDiff
        self.docDiffMore = docDiffMore
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        path = try c.decode(String.self, forKey: .path)
        status = c.kindly(.status) ?? "M"
        diff = c.kindly(.diff) ?? ""
        isOwn = c.kindly(.isOwn)
        contentHash = c.kindly(.contentHash)
        isFine = c.kindly(.isFine)
        parts = c.kindly(all: .parts)
        docDiff = (c.kindly(all: .docDiff) as [String]).filter { !$0.isEmpty }
        docDiffMore = max(0, c.kindly(.docDiffMore) ?? 0)
    }

    var fileName: String {
        (path as NSString).lastPathComponent
    }

    var parentDir: String {
        let dir = (path as NSString).deletingLastPathComponent
        return dir == "." ? "" : dir
    }
}

struct WorkspaceFileContent: Codable, Equatable, Sendable {
    let path: String
    let content: String
    let lineCount: Int

    enum CodingKeys: String, CodingKey {
        case path
        case content
        case lineCount = "line_count"
    }
}

struct SessionsResponse: Codable, Equatable, Sendable {
    let sessions: [SessionSummary]
    /// Number of archived sessions on the helper. `nil` from an older helper without archive support.
    var archivedCount: Int? = nil
    /// Whether more rows remain when querying a paginated slice such as `archived_only=true`.
    var hasMore: Bool? = nil

    enum CodingKeys: String, CodingKey {
        case sessions
        case archivedCount = "archived_count"
        case hasMore = "has_more"
    }

    init(sessions: [SessionSummary], archivedCount: Int? = nil, hasMore: Bool? = nil) {
        self.sessions = sessions
        self.archivedCount = archivedCount
        self.hasMore = hasMore
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        sessions = try c.decodeIfPresent([SessionSummary].self, forKey: .sessions) ?? []
        archivedCount = c.kindly(.archivedCount)
        hasMore = c.kindly(.hasMore)
    }

    /// Pin, later, and archive controls appear only when the helper reports archive metadata.
    var supportsOrganization: Bool { archivedCount != nil }
}

enum RunOutcome: String, Codable, Sendable {
    case completed
    /// It ended its turn without a word.
    case empty
    case cutOff = "cut_off"
    case stopped
    case error
    case turnLimit = "turn_limit"
    /// The helper ended while it worked.
    case interrupted
}

/// How the work on the last message ended.
struct LastRun: Codable, Equatable, Hashable, Sendable {
    let outcome: RunOutcome
    var detail: String?
    var startedAt: String?
    var endedAt: String?

    enum CodingKeys: String, CodingKey {
        case outcome
        case detail
        case startedAt = "started_at"
        case endedAt = "ended_at"
    }
}

struct SessionSummary: Codable, Identifiable, Equatable, Hashable, Sendable {
    let id: String
    var title: String
    var workspacePath: String
    /// "local" for a model on the Mac.
    var agentID: String = Worker.local
    /// The repository its own copy was made from.
    var copyOf: String? = nil
    /// The session whose agent asked this one for help. It works for that one, in the same folder.
    var helperOf: String? = nil
    var modelID: String
    var fast = false
    var reasoningEffort: ReasoningEffort
    var agentMode: AgentMode
    var sandboxPolicy: SandboxPolicy
    var contextLength: Int
    var autoApprove: Bool
    var planSteps: [PlanStep]
    var currentFocus: String?
    let createdAt: String
    var updatedAt: String
    var messageCount: Int
    var hasPendingApproval: Bool
    var hasPendingQuestion: Bool
    var isActive: Bool = false
    var activeState: AgentState = .idle
    var activeStartedAt: String? = nil
    /// `nil` before the first run, and from a helper that does not keep it.
    var lastRun: LastRun? = nil
    /// Where it stands and what comes next. `nil` from a helper that does not say.
    var work: Work? = nil
    var pinned: Bool = false
    /// ISO-8601 UTC timestamp or `"needs_you"`. `nil` when not put aside.
    var laterUntil: String? = nil
    /// ISO-8601 UTC timestamp when archived, or `nil`.
    var archivedAt: String? = nil
    /// Canonical project root path from the helper. `nil` from an older helper.
    var projectPath: String? = nil
    /// Active Git branch from the helper. `nil` when unavailable or from an older helper.
    var branch: String? = nil
    /// Place running this session. `nil` for this Mac or an older helper.
    var placeID: String? = nil
    var placeName: String? = nil
    /// Fenced move metadata when a session has moved or is moving across places.
    var move: SessionMove? = nil
    /// Human-readable origin model label for sessions imported from iPhone.
    var originLabel: String? = nil
    /// It works in a folder of its own that the Mac made for it. See `WithoutProject`.
    var withoutProject = false

    enum CodingKeys: String, CodingKey {
        case id
        case title
        case workspacePath = "workspace_path"
        case agentID = "agent_id"
        case copyOf = "copy_of"
        case helperOf = "helper_of"
        case modelID = "model_id"
        case fast
        case reasoningEffort = "reasoning_effort"
        case bypass
        case agentMode = "agent_mode"
        case sandboxPolicy = "sandbox_policy"
        case contextLength = "context_length"
        case autoApprove = "auto_approve"
        case planSteps = "plan_steps"
        case currentFocus = "current_focus"
        case createdAt = "created_at"
        case updatedAt = "updated_at"
        case messageCount = "message_count"
        case hasPendingApproval = "has_pending_approval"
        case hasPendingQuestion = "has_pending_question"
        case isActive = "is_active"
        case activeState = "active_state"
        case activeStartedAt = "active_started_at"
        case lastRun = "last_run"
        case work
        case pinned
        case laterUntil = "later_until"
        case archivedAt = "archived_at"
        case projectPath = "project_path"
        case branch
        case placeID = "place_id"
        case placeName = "place_name"
        case move
        case heldBy = "held_by"
        case epoch
        case moveID = "move_id"
        case moveState = "move_state"
        case missingEnvKeys = "missing_env_keys"
        case blockedSecretFiles = "blocked_secret_files"
        case targetID = "target_id"
        case targetName = "target_name"
        case originLabel = "origin_label"
        case withoutProject = "without_project"
    }

    init(
        id: String,
        title: String,
        workspacePath: String,
        agentID: String = Worker.local,
        copyOf: String? = nil,
        modelID: String,
        reasoningEffort: ReasoningEffort = .medium,
        agentMode: AgentMode = .agent,
        sandboxPolicy: SandboxPolicy = .workspace,
        contextLength: Int = 32768,
        autoApprove: Bool = false,
        planSteps: [PlanStep] = [],
        currentFocus: String? = nil,
        createdAt: String,
        updatedAt: String,
        messageCount: Int = 0,
        hasPendingApproval: Bool = false,
        hasPendingQuestion: Bool = false,
        isActive: Bool = false,
        activeState: AgentState = .idle,
        activeStartedAt: String? = nil,
        lastRun: LastRun? = nil,
        work: Work? = nil,
        pinned: Bool = false,
        laterUntil: String? = nil,
        archivedAt: String? = nil,
        projectPath: String? = nil,
        branch: String? = nil,
        placeID: String? = nil,
        placeName: String? = nil,
        move: SessionMove? = nil,
        originLabel: String? = nil,
        withoutProject: Bool = false
    ) {
        self.id = id
        self.title = title
        self.workspacePath = workspacePath
        self.agentID = agentID
        self.copyOf = copyOf
        self.modelID = modelID
        self.reasoningEffort = reasoningEffort
        self.agentMode = agentMode
        self.sandboxPolicy = sandboxPolicy
        self.contextLength = contextLength
        self.autoApprove = autoApprove
        self.planSteps = planSteps
        self.currentFocus = currentFocus
        self.createdAt = createdAt
        self.updatedAt = updatedAt
        self.messageCount = messageCount
        self.hasPendingApproval = hasPendingApproval
        self.hasPendingQuestion = hasPendingQuestion
        self.isActive = isActive
        self.activeState = activeState
        self.activeStartedAt = activeStartedAt
        self.lastRun = lastRun
        self.work = work
        self.pinned = pinned
        self.laterUntil = laterUntil
        self.archivedAt = archivedAt
        self.projectPath = projectPath
        self.branch = branch
        self.placeID = placeID
        self.placeName = placeName
        self.move = move
        self.originLabel = originLabel
        self.withoutProject = withoutProject
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        id = try c.decode(String.self, forKey: .id)
        title = try c.decodeIfPresent(String.self, forKey: .title) ?? Copy.Socket.newSession
        workspacePath = try c.decodeIfPresent(String.self, forKey: .workspacePath) ?? ""
        agentID = try c.decodeIfPresent(String.self, forKey: .agentID) ?? Worker.local
        copyOf = try c.decodeIfPresent(String.self, forKey: .copyOf)
        helperOf = c.kindly(.helperOf)
        modelID = try c.decodeIfPresent(String.self, forKey: .modelID) ?? ""
        fast = try c.decodeIfPresent(Bool.self, forKey: .fast) ?? false
        let effortRaw = try c.decodeIfPresent(String.self, forKey: .reasoningEffort)?
            .trimmingCharacters(in: .whitespacesAndNewlines)
        reasoningEffort = (effortRaw?.isEmpty == false) ? ReasoningEffort(rawValue: effortRaw!) : .medium
        agentMode = .session(c.kindly(.agentMode), bypass: c.kindly(.bypass))
        let sandboxRaw = try c.decodeIfPresent(String.self, forKey: .sandboxPolicy) ?? "workspace"
        sandboxPolicy = SandboxPolicy(rawValue: sandboxRaw) ?? .workspace
        contextLength = try c.decodeIfPresent(Int.self, forKey: .contextLength) ?? 32768
        autoApprove = try c.decodeIfPresent(Bool.self, forKey: .autoApprove) ?? false
        planSteps = try c.decodeIfPresent([PlanStep].self, forKey: .planSteps) ?? []
        currentFocus = try c.decodeIfPresent(String.self, forKey: .currentFocus)
        createdAt = try c.decodeIfPresent(String.self, forKey: .createdAt) ?? ""
        updatedAt = try c.decodeIfPresent(String.self, forKey: .updatedAt) ?? createdAt
        messageCount = try c.decodeIfPresent(Int.self, forKey: .messageCount) ?? 0
        hasPendingApproval = try c.decodeIfPresent(Bool.self, forKey: .hasPendingApproval) ?? false
        hasPendingQuestion = try c.decodeIfPresent(Bool.self, forKey: .hasPendingQuestion) ?? false
        let decodedActiveState: AgentState
        if let rawState = try c.decodeIfPresent(String.self, forKey: .activeState),
           let parsed = AgentState(rawValue: rawState) {
            decodedActiveState = parsed
        } else {
            decodedActiveState = .idle
        }
        activeState = decodedActiveState
        isActive = try c.decodeIfPresent(Bool.self, forKey: .isActive) ?? decodedActiveState.isActive
        activeStartedAt = try c.decodeIfPresent(String.self, forKey: .activeStartedAt)
        // One this version does not know is as good as none.
        lastRun = try? c.decodeIfPresent(LastRun.self, forKey: .lastRun)
        work = try? c.decodeIfPresent(Work.self, forKey: .work)
        pinned = c.kindly(.pinned) ?? false
        let rawLater: String? = c.kindly(.laterUntil)
        laterUntil = (rawLater?.isEmpty == false) ? rawLater : nil
        let rawArchived: String? = c.kindly(.archivedAt)
        archivedAt = (rawArchived?.isEmpty == false) ? rawArchived : nil
        let rawProject: String? = c.kindly(.projectPath)
        projectPath = (rawProject?.isEmpty == false) ? rawProject : nil
        let rawBranch: String? = c.kindly(.branch)
        branch = (rawBranch?.isEmpty == false) ? rawBranch : nil
        let rawOrigin = (c.kindly(.originLabel) as String?)?.trimmingCharacters(in: .whitespacesAndNewlines)
        originLabel = (rawOrigin?.isEmpty == false) ? rawOrigin : nil
        withoutProject = c.kindly(.withoutProject) ?? false

        let rawPlaceID: String? = c.kindly(.placeID)
        let trimmedPlaceID = rawPlaceID?.trimmingCharacters(in: .whitespacesAndNewlines)
        placeID = (trimmedPlaceID?.isEmpty == false) ? trimmedPlaceID : nil
        let rawPlaceName: String? = c.kindly(.placeName)
        let trimmedPlaceName = rawPlaceName?.trimmingCharacters(in: .whitespacesAndNewlines)
        placeName = (trimmedPlaceName?.isEmpty == false) ? trimmedPlaceName : nil
        let hasMoveKey = c.contains(.move) && !((try? c.decodeNil(forKey: .move)) ?? false)
        if let nestedMove: SessionMove = c.kindly(.move) {
            move = nestedMove
        } else if hasMoveKey {
            // A present but undecodable move object must fail closed so writes stay locked.
            move = SessionMove(sessionID: id, moveState: .unknown)
        } else {
            let flatHeldBy: String? = c.kindly(.heldBy)
            let flatTargetID: String? = c.kindly(.targetID)
            let flatTargetName: String? = c.kindly(.targetName)
            let flatEpoch: Int? = c.kindly(.epoch)
            let flatMoveID: String? = c.kindly(.moveID)
            let hasFlatMoveState = c.contains(.moveState) && !((try? c.decodeNil(forKey: .moveState)) ?? false)
            let flatMoveState: String? = c.kindly(.moveState)
            let flatMissingEnv: [String] = c.kindly(all: .missingEnvKeys)
            let flatBlocked: [String] = c.kindly(all: .blockedSecretFiles)
            let hasFlatMove = flatHeldBy != nil || flatTargetID != nil || flatTargetName != nil
                || flatEpoch != nil || flatMoveID != nil || hasFlatMoveState
                || !flatMissingEnv.isEmpty || !flatBlocked.isEmpty
            move = hasFlatMove
                ? SessionMove.fromFlatContainer(
                    sessionID: id,
                    heldBy: flatHeldBy,
                    targetID: flatTargetID,
                    targetName: flatTargetName,
                    epoch: flatEpoch,
                    moveID: flatMoveID,
                    moveState: flatMoveState,
                    missingEnvKeys: flatMissingEnv,
                    blockedSecretFiles: flatBlocked,
                    hasMoveState: hasFlatMoveState
                )
                : nil
        }
    }

    func encode(to encoder: Encoder) throws {
        var c = encoder.container(keyedBy: CodingKeys.self)
        try c.encode(id, forKey: .id)
        try c.encode(title, forKey: .title)
        try c.encode(workspacePath, forKey: .workspacePath)
        try c.encode(agentID, forKey: .agentID)
        try c.encodeIfPresent(copyOf, forKey: .copyOf)
        try c.encodeIfPresent(helperOf, forKey: .helperOf)
        try c.encode(modelID, forKey: .modelID)
        if fast { try c.encode(fast, forKey: .fast) }
        try c.encode(reasoningEffort, forKey: .reasoningEffort)
        try c.encode(agentMode.wire, forKey: .agentMode)
        try c.encode(agentMode == .bypass, forKey: .bypass)
        try c.encode(sandboxPolicy, forKey: .sandboxPolicy)
        try c.encode(contextLength, forKey: .contextLength)
        try c.encode(autoApprove, forKey: .autoApprove)
        try c.encode(planSteps, forKey: .planSteps)
        try c.encodeIfPresent(currentFocus, forKey: .currentFocus)
        try c.encode(createdAt, forKey: .createdAt)
        try c.encode(updatedAt, forKey: .updatedAt)
        try c.encode(messageCount, forKey: .messageCount)
        try c.encode(hasPendingApproval, forKey: .hasPendingApproval)
        try c.encode(hasPendingQuestion, forKey: .hasPendingQuestion)
        try c.encode(isActive, forKey: .isActive)
        try c.encode(activeState, forKey: .activeState)
        try c.encodeIfPresent(activeStartedAt, forKey: .activeStartedAt)
        try c.encodeIfPresent(lastRun, forKey: .lastRun)
        try c.encodeIfPresent(work, forKey: .work)
        try c.encode(pinned, forKey: .pinned)
        try c.encodeIfPresent(laterUntil, forKey: .laterUntil)
        try c.encodeIfPresent(archivedAt, forKey: .archivedAt)
        try c.encodeIfPresent(projectPath, forKey: .projectPath)
        try c.encodeIfPresent(branch, forKey: .branch)
        try c.encodeIfPresent(placeID, forKey: .placeID)
        try c.encodeIfPresent(placeName, forKey: .placeName)
        try c.encodeIfPresent(move, forKey: .move)
        try c.encodeIfPresent(originLabel, forKey: .originLabel)
        if withoutProject { try c.encode(withoutProject, forKey: .withoutProject) }
    }

    /// It works in a folder of its own. Once its work is in main that copy can be taken away. Then
    /// it stands in the folder it was made from, until the next message brings a new one.
    var isInCopy: Bool { copyOf != nil && copyOf != workspacePath }
    /// Works for another session, which shows it. In the list it only stands while it waits for the person.
    var helpsUnseen: Bool {
        helperOf != nil && (isArchived || !(hasPendingApproval || hasPendingQuestion || work?.state == .needsYou))
    }

    var isArchived: Bool { archivedAt != nil }

    var isLater: Bool { laterUntil != nil && !isArchived }

    var isMoving: Bool { move?.moveState.isInFlight == true }

    var isWritableHere: Bool { move?.isWritable() ?? true }

    var isImportedPhone: Bool { agentID == Worker.phone }

    var effectiveProjectPath: String { projectPath ?? copyOf ?? workspacePath }

    var workspaceName: String {
        if isImportedPhone { return "iPhone" }
        if hasNoProject { return Copy.Screen.labelNoFolder }
        let trimmed = workspacePath.trimmingCharacters(in: CharacterSet(charactersIn: "/"))
        if trimmed.isEmpty { return "/" }
        // A copy is known by the folder it was made from.
        return ((copyOf ?? workspacePath) as NSString).lastPathComponent
    }
}

struct CreateSessionRequest: Codable, Sendable {
    var readyID: String?
    let title: String?
    let workspacePath: String
    var agentID = Worker.local
    var ownCopy = false
    let modelID: String
    let reasoningEffort: ReasoningEffort
    let agentMode: AgentMode
    var sandboxPolicy: SandboxPolicy
    let contextLength: Int
    let autoApprove: Bool
    var repos: [String]?
    var placeID: String? = nil
    /// Names the folder of work without a project.
    var firstWords: String?
    /// The faster service of the plan. Only sent when it is wanted, since an older helper doesn't know it.
    var fast = false

    enum CodingKeys: String, CodingKey {
        case readyID = "ready_id"
        case title
        case firstWords = "first_words"
        case fast
        case workspacePath = "workspace_path"
        case agentID = "agent_id"
        case ownCopy = "own_copy"
        case modelID = "model_id"
        case reasoningEffort = "reasoning_effort"
        case bypass
        case agentMode = "agent_mode"
        case sandboxPolicy = "sandbox_policy"
        case contextLength = "context_length"
        case autoApprove = "auto_approve"
        case repos
        case placeID = "place_id"
    }

    init(
        title: String?,
        workspacePath: String,
        agentID: String = Worker.local,
        ownCopy: Bool = false,
        modelID: String,
        reasoningEffort: ReasoningEffort,
        agentMode: AgentMode,
        sandboxPolicy: SandboxPolicy = .workspace,
        contextLength: Int,
        autoApprove: Bool,
        repos: [String]? = nil,
        placeID: String? = nil,
        firstWords: String? = nil,
        fast: Bool = false,
        readyID: String? = nil
    ) {
        self.readyID = readyID
        self.title = title
        self.fast = fast
        self.workspacePath = workspacePath
        // The helper takes no more than it needs for a name.
        self.firstWords = workspacePath == WithoutProject.folder ? firstWords.map { String(PastedDraft.name(of: $0).prefix(400)) } : nil
        self.agentID = agentID
        self.ownCopy = ownCopy
        self.repos = repos
        self.modelID = modelID
        self.reasoningEffort = reasoningEffort
        self.agentMode = agentMode
        self.sandboxPolicy = sandboxPolicy
        self.contextLength = contextLength
        self.autoApprove = autoApprove
        let trimmedPlace = placeID?.trimmingCharacters(in: .whitespacesAndNewlines)
        self.placeID = (trimmedPlace?.isEmpty == false) ? trimmedPlace : nil
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        readyID = c.kindly(.readyID)
        title = try c.decodeIfPresent(String.self, forKey: .title)
        workspacePath = try c.decode(String.self, forKey: .workspacePath)
        agentID = try c.decodeIfPresent(String.self, forKey: .agentID) ?? Worker.local
        repos = c.kindly(.repos)
        ownCopy = try c.decodeIfPresent(Bool.self, forKey: .ownCopy) ?? false
        modelID = try c.decode(String.self, forKey: .modelID)
        reasoningEffort = try c.decode(ReasoningEffort.self, forKey: .reasoningEffort)
        agentMode = .session(c.kindly(.agentMode), bypass: c.kindly(.bypass))
        let sandboxRaw = try c.decodeIfPresent(String.self, forKey: .sandboxPolicy) ?? "workspace"
        sandboxPolicy = SandboxPolicy(rawValue: sandboxRaw) ?? .workspace
        contextLength = try c.decode(Int.self, forKey: .contextLength)
        autoApprove = try c.decode(Bool.self, forKey: .autoApprove)
        let rawPlace: String? = c.kindly(.placeID)
        let trimmedPlace = rawPlace?.trimmingCharacters(in: .whitespacesAndNewlines)
        placeID = (trimmedPlace?.isEmpty == false) ? trimmedPlace : nil
        firstWords = c.kindly(.firstWords)
        fast = c.kindly(.fast) ?? false
    }

    func encode(to encoder: Encoder) throws {
        var c = encoder.container(keyedBy: CodingKeys.self)
        try c.encodeIfPresent(readyID, forKey: .readyID)
        if fast { try c.encode(true, forKey: .fast) }
        try c.encodeIfPresent(title, forKey: .title)
        try c.encodeIfPresent(firstWords, forKey: .firstWords)
        try c.encode(workspacePath, forKey: .workspacePath)
        try c.encode(agentID, forKey: .agentID)
        try c.encode(ownCopy, forKey: .ownCopy)
        try c.encode(modelID, forKey: .modelID)
        try c.encode(reasoningEffort, forKey: .reasoningEffort)
        try c.encode(agentMode.wire, forKey: .agentMode)
        if agentMode == .bypass { try c.encode(true, forKey: .bypass) }
        try c.encode(sandboxPolicy, forKey: .sandboxPolicy)
        try c.encode(contextLength, forKey: .contextLength)
        try c.encode(autoApprove, forKey: .autoApprove)
        try c.encodeIfPresent(repos, forKey: .repos)
        try c.encodeIfPresent(placeID, forKey: .placeID)
    }
}

struct UpdateSessionRequest: Codable, Sendable {
    var title: String?
    var agentID: String?
    var modelID: String?
    var fast: Bool? = nil
    var reasoningEffort: ReasoningEffort?
    var agentMode: AgentMode?
    var sandboxPolicy: SandboxPolicy?
    var contextLength: Int?
    var autoApprove: Bool?
    var workspacePath: String?
    var pinned: Bool? = nil
    /// `"off"`, `"needs_you"`, or an ISO-8601 UTC timestamp.
    var later: String? = nil
    var archived: Bool? = nil

    enum CodingKeys: String, CodingKey {
        case fast
        case title
        case agentID = "agent_id"
        case modelID = "model_id"
        case reasoningEffort = "reasoning_effort"
        case bypass
        case agentMode = "agent_mode"
        case sandboxPolicy = "sandbox_policy"
        case contextLength = "context_length"
        case autoApprove = "auto_approve"
        case workspacePath = "workspace_path"
        case pinned
        case later
        case archived
    }

    func encode(to encoder: Encoder) throws {
        var c = encoder.container(keyedBy: CodingKeys.self)
        try c.encodeIfPresent(title, forKey: .title)
        try c.encodeIfPresent(agentID, forKey: .agentID)
        try c.encodeIfPresent(modelID, forKey: .modelID)
        try c.encodeIfPresent(fast, forKey: .fast)
        try c.encodeIfPresent(reasoningEffort, forKey: .reasoningEffort)
        if let agentMode {
            try c.encode(agentMode.wire, forKey: .agentMode)
            try c.encode(agentMode == .bypass, forKey: .bypass)
        }
        try c.encodeIfPresent(sandboxPolicy, forKey: .sandboxPolicy)
        try c.encodeIfPresent(contextLength, forKey: .contextLength)
        try c.encodeIfPresent(autoApprove, forKey: .autoApprove)
        try c.encodeIfPresent(workspacePath, forKey: .workspacePath)
        try c.encodeIfPresent(pinned, forKey: .pinned)
        try c.encodeIfPresent(later, forKey: .later)
        try c.encodeIfPresent(archived, forKey: .archived)
    }
}

extension UpdateSessionRequest {
    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        title = c.kindly(.title)
        agentID = c.kindly(.agentID)
        modelID = c.kindly(.modelID)
        fast = c.kindly(.fast)
        reasoningEffort = c.kindly(.reasoningEffort)
        if let word: String = c.kindly(.agentMode) { agentMode = .session(word, bypass: c.kindly(.bypass)) }
        sandboxPolicy = c.kindly(.sandboxPolicy)
        contextLength = c.kindly(.contextLength)
        autoApprove = c.kindly(.autoApprove)
        workspacePath = c.kindly(.workspacePath)
        pinned = c.kindly(.pinned)
        later = c.kindly(.later)
        archived = c.kindly(.archived)
    }
}

struct DeleteSessionResponse: Codable, Equatable, Sendable {
    let deleted: Bool
    /// Why its own copy of the folder is still there.
    var kept: String? = nil
    /// What became of it, where that is worth knowing: it can be in the Trash.
    var note: String? = nil
    /// ISO-8601 UTC deadline until which `undo-delete` can restore it. `nil` from an older helper
    /// or an immediate delete.
    var undoUntil: String? = nil

    enum CodingKeys: String, CodingKey {
        case deleted, kept, note
        case undoUntil = "undo_until"
    }

    init(deleted: Bool, kept: String? = nil, note: String? = nil, undoUntil: String? = nil) {
        self.deleted = deleted
        self.kept = kept
        self.note = note
        self.undoUntil = undoUntil
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        deleted = c.kindly(.deleted) ?? false
        kept = c.kindly(.kept)
        note = c.kindly(.note)
        let rawUndo: String? = c.kindly(.undoUntil)
        undoUntil = (rawUndo?.isEmpty == false) ? rawUndo : nil
    }
}

struct SessionDetail: Codable, Equatable, Sendable {
    let session: SessionSummary
    let messages: [ChatMessage]
    var forks: [ForkLink]?
    var historyRevision: Int?
    var delivery: DeliveryAddress?
    var quoteIDs: [String: String]?
    let pendingApprovals: [ApprovalRequest]
    let pendingQuestions: [UserQuestion]
    let queuedSteers: [QueuedSteer]
    let isActive: Bool
    let activeState: AgentState
    /// What it does right now, in the Mac's words.
    let activeDetail: String?
    let activeStartedAt: String?
    /// Guest replies waiting for review or already resolved on this session.
    let suggestions: [GuestSuggestion]
    /// Fenced move metadata when present on the detail response.
    let move: SessionMove?

    var waitingSuggestions: [GuestSuggestion] {
        suggestions.filter(\.isPending)
    }

    enum CodingKeys: String, CodingKey {
        case session
        case messages
        case forks
        case historyRevision = "history_revision"
        case delivery
        case quoteIDs = "quote_ids"
        case pendingApprovals = "pending_approvals"
        case pendingQuestions = "pending_questions"
        case queuedSteers = "queued_steers"
        case isActive = "is_active"
        case activeState = "active_state"
        case activeDetail = "active_detail"
        case activeStartedAt = "active_started_at"
        case suggestions
        case move
    }

    init(
        session: SessionSummary,
        messages: [ChatMessage] = [],
        pendingApprovals: [ApprovalRequest] = [],
        pendingQuestions: [UserQuestion] = [],
        queuedSteers: [QueuedSteer] = [],
        isActive: Bool = false,
        activeState: AgentState = .idle,
        activeDetail: String? = nil,
        activeStartedAt: String? = nil,
        suggestions: [GuestSuggestion] = [],
        move: SessionMove? = nil
    ) {
        self.session = session
        self.messages = messages
        self.pendingApprovals = pendingApprovals
        self.pendingQuestions = pendingQuestions
        self.queuedSteers = queuedSteers
        self.isActive = isActive
        self.activeState = activeState
        self.activeDetail = activeDetail
        self.activeStartedAt = activeStartedAt
        self.suggestions = suggestions
        self.move = move ?? session.move
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        session = try c.decode(SessionSummary.self, forKey: .session)
        messages = try c.decodeIfPresent([ChatMessage].self, forKey: .messages) ?? []
        forks = try c.decodeIfPresent([ForkLink].self, forKey: .forks)
        historyRevision = try c.decodeIfPresent(Int.self, forKey: .historyRevision)
        delivery = try c.decodeIfPresent(DeliveryAddress.self, forKey: .delivery)
        quoteIDs = try c.decodeIfPresent([String: String].self, forKey: .quoteIDs)
        pendingApprovals = try c.decodeIfPresent([ApprovalRequest].self, forKey: .pendingApprovals) ?? []
        pendingQuestions = try c.decodeIfPresent([UserQuestion].self, forKey: .pendingQuestions) ?? []
        queuedSteers = try c.decodeIfPresent([QueuedSteer].self, forKey: .queuedSteers) ?? []
        let decodedActiveState: AgentState
        if let rawState = try c.decodeIfPresent(String.self, forKey: .activeState),
           let parsed = AgentState(rawValue: rawState) {
            decodedActiveState = parsed
        } else {
            decodedActiveState = .idle
        }
        activeState = decodedActiveState
        isActive = try c.decodeIfPresent(Bool.self, forKey: .isActive) ?? decodedActiveState.isActive
        activeDetail = try c.decodeIfPresent(String.self, forKey: .activeDetail)
        activeStartedAt = try c.decodeIfPresent(String.self, forKey: .activeStartedAt)
        suggestions = c.kindly(all: .suggestions)
        let hasMoveKey = c.contains(.move) && !((try? c.decodeNil(forKey: .move)) ?? false)
        if let nestedMove: SessionMove = c.kindly(.move) {
            move = nestedMove
        } else if hasMoveKey {
            move = SessionMove(sessionID: session.id, moveState: .unknown)
        } else {
            move = session.move
        }
    }
}

/// Metadata for a recorded audio clip attached to a message. Raw audio bytes stay out of history.
struct AudioClip: Codable, Identifiable, Equatable, Hashable, Sendable {
    let id: String
    let mime: String
    let durationSeconds: Double
    let sizeBytes: Int

    enum CodingKeys: String, CodingKey {
        case id, mime
        case durationSeconds = "duration_seconds"
        case sizeBytes = "size_bytes"
    }

    init(
        id: String,
        mime: String = AudioPayload.defaultMIME,
        durationSeconds: Double,
        sizeBytes: Int
    ) {
        self.id = id
        self.mime = mime
        self.durationSeconds = durationSeconds.isFinite ? max(0, durationSeconds) : 0
        self.sizeBytes = max(0, sizeBytes)
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        id = try c.decode(String.self, forKey: .id)
        mime = c.kindly(.mime) ?? AudioPayload.defaultMIME
        let rawDuration: Double = c.kindly(.durationSeconds) ?? 0
        durationSeconds = rawDuration.isFinite ? max(0, rawDuration) : 0
        sizeBytes = max(0, c.kindly(.sizeBytes) ?? 0)
    }
}

/// Outgoing recorded audio clip sent on a session socket event.
struct AudioPayload: Codable, Equatable, Sendable {
    static let defaultMIME = "audio/mp4"
    static let maxRawBytes = 4 * 1024 * 1024
    static let maxBase64Bytes = ((maxRawBytes + 2) / 3) * 4
    static let maxDurationSeconds: Double = 300
    /// 4 MB headroom below the 16 MB channel and WebSocket limit so chunked relay traffic stays open.
    static let maxFrameBytes = 12 * 1024 * 1024

    let id: String
    let mime: String
    let dataBase64: String
    let durationSeconds: Double
    let sizeBytes: Int

    enum CodingKeys: String, CodingKey {
        case id, mime
        case dataBase64 = "data"
        case durationSeconds = "duration_seconds"
        case sizeBytes = "size_bytes"
    }

    init(
        id: String = UUID().uuidString.lowercased(),
        mime: String = AudioPayload.defaultMIME,
        dataBase64: String,
        durationSeconds: Double,
        sizeBytes: Int
    ) {
        self.id = id
        self.mime = mime
        self.dataBase64 = dataBase64
        self.durationSeconds = durationSeconds.isFinite ? max(0, durationSeconds) : .infinity
        self.sizeBytes = max(0, sizeBytes)
    }

    init(
        id: String = UUID().uuidString.lowercased(),
        mime: String = AudioPayload.defaultMIME,
        rawData: Data,
        durationSeconds: Double
    ) {
        self.init(
            id: id,
            mime: mime,
            dataBase64: rawData.base64EncodedString(),
            durationSeconds: durationSeconds,
            sizeBytes: rawData.count
        )
    }

    var exceedsSizeLimit: Bool {
        sizeBytes > Self.maxRawBytes || dataBase64.utf8.count > Self.maxBase64Bytes
    }

    var exceedsDurationLimit: Bool {
        !durationSeconds.isFinite || durationSeconds > Self.maxDurationSeconds
    }

    var exceedsClipLimits: Bool {
        exceedsSizeLimit || exceedsDurationLimit
    }

    var clipMetadata: AudioClip {
        AudioClip(id: id, mime: mime, durationSeconds: durationSeconds, sizeBytes: sizeBytes)
    }
}

enum ClientEventValidationError: Error, Equatable, Sendable {
    case audioClipTooLarge
    case audioClipTooLong
    case frameTooLarge(bytes: Int, limit: Int)
}

struct ChatMessage: Codable, Identifiable, Equatable, Sendable {
    var worker: TurnWorker?
    var promptSuggestion: String? = nil
    let id: String
    let sessionID: String
    let role: MessageRole
    /// The mode when this message was sent, before any later changes to the session.
    var agentMode: AgentMode?
    var content: String
    var reasoningContent: String?
    var imageDataURLs: [String]
    var toolCalls: [ToolCallItem]
    let createdAt: String
    var thinkingSeconds: Double? = nil
    /// The button that wrote it. `nil` for what someone typed.
    var asked: Asked? = nil
    /// Files changed by hand before this message and sent along to the agent.
    var byHand: [String] = []
    /// Line comments attached when this message was sent.
    var comments: [LineComment] = []
    /// Structured attachments (such as captured windows) sent with this message.
    var attachments: [MessageAttachment] = []
    /// Metadata for recorded audio clips attached when this message was sent.
    var audioClips: [AudioClip] = []
    /// Preview elements pointed at and attached to this message.
    var pins: [PreviewPin] = []

    enum CodingKeys: String, CodingKey {
        case id
        case sessionID = "session_id"
        case role
        case agentMode = "agent_mode"
        case asked
        case byHand = "by_hand"
        case comments
        case attachments
        case audioClips = "audio_clips"
        case pins
        case content
        case reasoningContent = "reasoning_content"
        case imageDataURLs = "image_data_urls"
        case toolCalls = "tool_calls"
        case createdAt = "created_at"
        case worker
        case promptSuggestion = "prompt_suggestion"
        case thinkingSeconds = "thinking_seconds"
    }

    init(
        id: String,
        sessionID: String,
        role: MessageRole,
        content: String,
        reasoningContent: String? = nil,
        imageDataURLs: [String] = [],
        toolCalls: [ToolCallItem] = [],
        createdAt: String = ISO8601DateFormatter().string(from: Date()),
        thinkingSeconds: Double? = nil,
        byHand: [String] = [],
        comments: [LineComment] = [],
        attachments: [MessageAttachment] = [],
        audioClips: [AudioClip] = [],
        pins: [PreviewPin] = []
    ) {
        self.id = id
        self.sessionID = sessionID
        self.role = role
        self.content = content
        self.reasoningContent = reasoningContent
        self.imageDataURLs = imageDataURLs
        self.toolCalls = toolCalls
        self.createdAt = createdAt
        self.thinkingSeconds = thinkingSeconds
        self.byHand = byHand
        self.comments = comments
        self.attachments = attachments
        self.audioClips = audioClips
        self.pins = pins
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        id = try c.decode(String.self, forKey: .id)
        sessionID = try c.decodeIfPresent(String.self, forKey: .sessionID) ?? ""
        let roleRaw = try c.decodeIfPresent(String.self, forKey: .role) ?? "assistant"
        agentMode = try? c.decodeIfPresent(AgentMode.self, forKey: .agentMode)
        role = MessageRole(rawValue: roleRaw) ?? .assistant
        content = try c.decodeIfPresent(String.self, forKey: .content) ?? ""
        reasoningContent = try c.decodeIfPresent(String.self, forKey: .reasoningContent)
        imageDataURLs = try c.decodeIfPresent([String].self, forKey: .imageDataURLs) ?? []
        toolCalls = try c.decodeIfPresent([ToolCallItem].self, forKey: .toolCalls) ?? []
        createdAt = try c.decodeIfPresent(String.self, forKey: .createdAt) ?? ""
        worker = c.kindly(.worker)
        promptSuggestion = c.kindly(.promptSuggestion)
        thinkingSeconds = try c.decodeIfPresent(Double.self, forKey: .thinkingSeconds)
        asked = try? c.decodeIfPresent(Asked.self, forKey: .asked)
        byHand = (c.kindly(all: .byHand) as [String]).filter { !$0.isEmpty }
        comments = c.kindly(all: .comments)
        attachments = MessageAttachment.capped(c.kindly(all: .attachments))
        audioClips = c.kindly(all: .audioClips)
        pins = c.kindly(all: .pins)
    }
}

struct ToolCallItem: Codable, Identifiable, Equatable, Sendable {
    let id: String
    let name: String
    var argumentsJSON: String
    var status: ToolCallStatus
    var diffPreview: String?
    var output: String?
    var timedOut: Bool?
    var stopReason: String?
    var approvalID: String?
    var questionID: String?
    var parentCallID: String?
    var helperName: String?
    /// The text a file had before this step emptied it is kept, and can be put back.
    var kept: String?

    enum CodingKeys: String, CodingKey {
        case id
        case name
        case argumentsJSON = "arguments_json"
        case status
        case diffPreview = "diff_preview"
        case output
        case timedOut = "timed_out"
        case stopReason = "stop_reason"
        case approvalID = "approval_id"
        case questionID = "question_id"
        case parentCallID = "parent_call_id"
        case helperName = "helper_name"
        case kept
    }

    init(
        id: String,
        name: String,
        argumentsJSON: String,
        status: ToolCallStatus,
        diffPreview: String? = nil,
        output: String? = nil,
        approvalID: String? = nil,
        questionID: String? = nil,
        parentCallID: String? = nil,
        helperName: String? = nil
    ) {
        self.id = id
        self.name = name
        self.argumentsJSON = argumentsJSON
        self.status = status
        self.diffPreview = diffPreview
        self.output = output
        self.approvalID = approvalID
        self.questionID = questionID
        self.parentCallID = parentCallID
        self.helperName = helperName
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        id = try c.decode(String.self, forKey: .id)
        name = try c.decode(String.self, forKey: .name)
        argumentsJSON = try c.decodeIfPresent(String.self, forKey: .argumentsJSON) ?? "{}"
        let statusRaw = try c.decodeIfPresent(String.self, forKey: .status) ?? "running"
        status = ToolCallStatus(rawValue: statusRaw) ?? .running
        diffPreview = try c.decodeIfPresent(String.self, forKey: .diffPreview)
        output = try c.decodeIfPresent(String.self, forKey: .output)
        timedOut = c.kindly(.timedOut)
        stopReason = c.kindly(.stopReason)
        approvalID = try c.decodeIfPresent(String.self, forKey: .approvalID)
        questionID = try c.decodeIfPresent(String.self, forKey: .questionID)
        let rawParent = (c.kindly(.parentCallID) as String?)?.trimmingCharacters(in: .whitespacesAndNewlines)
        parentCallID = (rawParent?.isEmpty == false) ? rawParent : nil
        let rawHelper = (c.kindly(.helperName) as String?)?.trimmingCharacters(in: .whitespacesAndNewlines)
        helperName = (rawHelper?.isEmpty == false) ? rawHelper : nil
        kept = c.kindly(.kept)
    }

    private static let maxCachedArgumentsBytes = 64 * 1024
    private static let argumentsCache: NSCache<NSString, NSDictionary> = {
        let cache = NSCache<NSString, NSDictionary>()
        cache.countLimit = 512
        cache.totalCostLimit = 4 * 1024 * 1024
        return cache
    }()

    var parsedArguments: [String: Any] {
        let byteCount = argumentsJSON.utf8.count
        let cacheKey = argumentsJSON as NSString
        if byteCount <= Self.maxCachedArgumentsBytes,
           let cached = Self.argumentsCache.object(forKey: cacheKey) as? [String: Any] {
            return cached
        }
        guard let data = argumentsJSON.data(using: .utf8),
              let object = try? JSONSerialization.jsonObject(with: data) as? [String: Any] else {
            return [:]
        }
        if byteCount <= Self.maxCachedArgumentsBytes {
            Self.argumentsCache.setObject(object as NSDictionary, forKey: cacheKey, cost: byteCount)
        }
        return object
    }

    var conciseSummary: String {
        let args = parsedArguments
        switch name {
        case "run_command":
            if let cmd = args["command"] as? String { return cmd }
        case "edit_file", "write_file", "read_file", "list_dir", "git_diff":
            if let path = args["path"] as? String, !path.isEmpty { return path }
            return name == "git_diff" ? "all changes" : "."
        case "find_files":
            if let pattern = args["pattern"] as? String { return pattern }
        case "search_files":
            if let query = args["query"] as? String {
                if let glob = args["glob"] as? String, !glob.isEmpty, glob != "*" {
                    return Copy.Screen.labelIn2("\(query)", "\(glob)")
                }
                return "\"\(query)\""
            }
        case "update_focus":
            if let focus = args["focus"] as? String { return focus }
        case "update_plan":
            if let steps = args["steps"] as? [[String: Any]] {
                return steps.count == 1 ? "1 plan step" : "\(steps.count) plan steps"
            }
        case "ask_user":
            if let question = args["question"] as? String { return question }
        case "git_status":
            return "git status"
        default:
            break
        }
        return argumentsJSON
    }
}

struct ApprovalRequest: Codable, Identifiable, Equatable, Sendable {
    let id: String
    let sessionID: String
    let toolCallID: String
    let toolName: String
    let summary: String
    let argumentsJSON: String
    let diffPreview: String?
    let command: String?
    /// Whether the command will run inside the Mac's sandbox. `nil` from older servers and for
    /// tools that are not shell commands.
    let sandboxed: Bool?
    /// Git hook metadata when the approval guards a hook script.
    let hookName: String?
    let hookSummary: String?
    let hookSHA256: String?
    let createdAt: String

    var trimmedHookSHA256: String? {
        guard let trimmed = hookSHA256?.trimmingCharacters(in: .whitespacesAndNewlines), !trimmed.isEmpty else {
            return nil
        }
        return trimmed
    }
    var hasHookSHA256: Bool { trimmedHookSHA256 != nil }
    var isHook: Bool {
        toolName == "git_hook" || !(hookName?.trimmingCharacters(in: .whitespacesAndNewlines) ?? "").isEmpty || hasHookSHA256
    }

    enum CodingKeys: String, CodingKey {
        case id
        case sessionID = "session_id"
        case toolCallID = "tool_call_id"
        case toolName = "tool_name"
        case summary
        case argumentsJSON = "arguments_json"
        case diffPreview = "diff_preview"
        case command
        case sandboxed
        case hookName = "hook_name"
        case hookSummary = "hook_summary"
        case hookSHA256 = "hook_sha256"
        case createdAt = "created_at"
    }

    init(
        id: String,
        sessionID: String,
        toolCallID: String,
        toolName: String,
        summary: String,
        argumentsJSON: String,
        diffPreview: String? = nil,
        command: String? = nil,
        sandboxed: Bool? = nil,
        hookName: String? = nil,
        hookSummary: String? = nil,
        hookSHA256: String? = nil,
        createdAt: String = ""
    ) {
        self.id = id
        self.sessionID = sessionID
        self.toolCallID = toolCallID
        self.toolName = toolName
        self.summary = summary
        self.argumentsJSON = argumentsJSON
        self.diffPreview = diffPreview
        self.command = command
        self.sandboxed = sandboxed
        self.hookName = hookName
        self.hookSummary = hookSummary
        self.hookSHA256 = hookSHA256
        self.createdAt = createdAt
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        id = try c.decode(String.self, forKey: .id)
        sessionID = try c.decode(String.self, forKey: .sessionID)
        toolCallID = try c.decode(String.self, forKey: .toolCallID)
        toolName = try c.decode(String.self, forKey: .toolName)
        summary = c.kindly(.summary) ?? ""
        argumentsJSON = c.kindly(.argumentsJSON) ?? "{}"
        diffPreview = c.kindly(.diffPreview)
        command = c.kindly(.command)
        sandboxed = c.kindly(.sandboxed)
        hookName = c.kindly(.hookName)
        hookSummary = c.kindly(.hookSummary)
        hookSHA256 = c.kindly(.hookSHA256)
        createdAt = c.kindly(.createdAt) ?? ""
    }
}

struct ApprovalDecisionRequest: Codable, Sendable {
    let decision: ApprovalDecision
}

struct ApprovalDecisionResponse: Codable, Sendable {
    let approvalID: String
    let decision: ApprovalDecision

    enum CodingKeys: String, CodingKey {
        case approvalID = "approval_id"
        case decision
    }
}

struct QuestionAnswerRequest: Codable, Sendable {
    let answer: String
}

struct QuestionAnswerResponse: Codable, Sendable {
    let questionID: String
    let answer: String

    enum CodingKeys: String, CodingKey {
        case questionID = "question_id"
        case answer
    }
}

// MARK: - WebSocket Events

/// RPC command pushed over `/ws/sessions/{id}` to an attached Mac Preview view.
struct BrowserCommand: Codable, Equatable, Hashable, Sendable {
    let requestID: String
    let tool: String
    var args: [String: JSONValue]
    var origin: String?

    enum CodingKeys: String, CodingKey {
        case tool, args, origin
        case requestID = "request_id"
    }

    init(requestID: String, tool: String, args: [String: JSONValue] = [:], origin: String? = nil) {
        self.requestID = requestID
        self.tool = tool
        self.args = args
        self.origin = origin
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        let rawID = try c.decode(String.self, forKey: .requestID).trimmingCharacters(in: .whitespacesAndNewlines)
        guard !rawID.isEmpty else {
            throw DecodingError.dataCorruptedError(forKey: .requestID, in: c, debugDescription: "Empty browser command ID.")
        }
        let rawTool = try c.decode(String.self, forKey: .tool).trimmingCharacters(in: .whitespacesAndNewlines)
        guard !rawTool.isEmpty else {
            throw DecodingError.dataCorruptedError(forKey: .tool, in: c, debugDescription: "Empty browser command tool.")
        }
        requestID = rawID
        tool = rawTool
        args = c.kindly(.args) ?? [:]
        origin = (c.kindly(.origin) as String?)
            .map { $0.trimmingCharacters(in: .whitespacesAndNewlines) }
            .flatMap { $0.isEmpty ? nil : $0 }
    }
}

/// Seconds on this Mac's clock. Omitted outside the side chat.
struct LiveTimes: Encodable, Sendable {
    var speech: TimeInterval?
    var submitted: TimeInterval = Date().timeIntervalSince1970
    var session: TimeInterval?
}

enum ClientEvent: Encodable, Sendable {
    case sendMessage(content: String, images: [String], attachments: [MessageAttachment], pins: [PreviewPin], audio: AudioPayload?, worker: TurnWorker? = nil, times: LiveTimes? = nil)
    case steer(content: String, mode: SteerMode, images: [String], attachments: [MessageAttachment], pins: [PreviewPin], audio: AudioPayload?, worker: TurnWorker? = nil, times: LiveTimes? = nil)
    case cancelSteer(steerID: String)
    case approvalDecision(approvalID: String, decision: ApprovalDecision)
    case questionAnswer(questionID: String, answer: String)
    case loadModel(modelID: String, contextLength: Int)
    case previewAttached
    case previewDetached
    case stopGeneration
    case setMode(AgentMode, bypass: Bool, code: String?)
    case ping

    /// Keeps existing two- and three-argument call sites working without Swift enum defaults.
    static func sendMessage(content: String, images: [String], pins: [PreviewPin] = []) -> ClientEvent {
        .sendMessage(content: content, images: images, attachments: [], pins: pins, audio: nil)
    }

    static func sendMessage(content: String, images: [String], attachments: [MessageAttachment]) -> ClientEvent {
        .sendMessage(content: content, images: images, attachments: attachments, pins: [], audio: nil)
    }

    static func sendMessage(content: String, images: [String], audio: AudioPayload?) -> ClientEvent {
        .sendMessage(content: content, images: images, attachments: [], pins: [], audio: audio)
    }

    static func steer(content: String, mode: SteerMode, images: [String], pins: [PreviewPin] = []) -> ClientEvent {
        .steer(content: content, mode: mode, images: images, attachments: [], pins: pins, audio: nil)
    }

    static func steer(content: String, mode: SteerMode, images: [String], attachments: [MessageAttachment]) -> ClientEvent {
        .steer(content: content, mode: mode, images: images, attachments: attachments, pins: [], audio: nil)
    }

    static func steer(content: String, mode: SteerMode, images: [String], audio: AudioPayload?) -> ClientEvent {
        .steer(content: content, mode: mode, images: images, attachments: [], pins: [], audio: audio)
    }

    private enum CodingKeys: String, CodingKey {
        case agentMode = "agent_mode"
        case bypass, code
        case previewRPC = "preview_rpc"
        case times = "live_times"
        case locale
        case type
        case content
        case images
        case attachments
        case audio
        case pins
        case mode
        case worker
        case steerID = "steer_id"
        case approvalID = "approval_id"
        case decision
        case questionID = "question_id"
        case answer
        case modelID = "model_id"
        case contextLength = "context_length"
    }

    func encode(to encoder: Encoder) throws {
        var c = encoder.container(keyedBy: CodingKeys.self)
        switch self {
        case let .sendMessage(content, images, attachments, pins, audio, worker, times):
            try c.encode("send_message", forKey: .type)
            try c.encodeIfPresent(times, forKey: .times)
            try c.encodeIfPresent(worker, forKey: .worker)
            try c.encode(content, forKey: .content)
            try c.encode(images, forKey: .images)
            if !attachments.isEmpty {
                try c.encode(MessageAttachment.capped(attachments), forKey: .attachments)
            }
            if !pins.isEmpty { try c.encode(pins, forKey: .pins) }
            if let audio {
                try c.encode(audio, forKey: .audio)
            }
        case let .steer(content, mode, images, attachments, pins, audio, worker, times):
            try c.encode("steer", forKey: .type)
            try c.encodeIfPresent(times, forKey: .times)
            try c.encodeIfPresent(worker, forKey: .worker)
            try c.encode(content, forKey: .content)
            try c.encode(mode, forKey: .mode)
            try c.encode(images, forKey: .images)
            if !attachments.isEmpty {
                try c.encode(MessageAttachment.capped(attachments), forKey: .attachments)
            }
            if let audio {
                try c.encode(audio, forKey: .audio)
            }
            if !pins.isEmpty { try c.encode(pins, forKey: .pins) }
        case let .cancelSteer(steerID):
            try c.encode("cancel_steer", forKey: .type)
            try c.encode(steerID, forKey: .steerID)
        case let .approvalDecision(approvalID, decision):
            try c.encode("approval_decision", forKey: .type)
            try c.encode(approvalID, forKey: .approvalID)
            try c.encode(decision, forKey: .decision)
        case let .questionAnswer(questionID, answer):
            try c.encode("question_answer", forKey: .type)
            try c.encode(questionID, forKey: .questionID)
            try c.encode(answer, forKey: .answer)
        case let .loadModel(modelID, contextLength):
            try c.encode("load_model", forKey: .type)
            try c.encode(modelID, forKey: .modelID)
            try c.encode(contextLength, forKey: .contextLength)
        case .previewAttached:
            try c.encode("preview_attached", forKey: .type)
            try c.encode(true, forKey: .previewRPC)
        case .previewDetached:
            try c.encode("preview_detached", forKey: .type)
        case .stopGeneration:
            try c.encode("stop_generation", forKey: .type)
        case let .setMode(mode, bypass, code):
            try c.encode("set_mode", forKey: .type)
            try c.encode(mode.wire, forKey: .agentMode)
            try c.encode(mode == .bypass || bypass, forKey: .bypass)
            try c.encodeIfPresent(code, forKey: .code)
        case .ping:
            try c.encode("ping", forKey: .type)
            try c.encode(AppLanguage.current, forKey: .locale)
        }
    }
}

struct SessionPurged: Decodable, Equatable, Sendable {
    let sessionID: String
    let kept: String?
    let note: String?

    enum CodingKeys: String, CodingKey {
        case sessionID = "session_id"
        case kept, note
    }
}

struct ModelReading: Decodable, Equatable, Sendable {
    let progress: Double
    let tokens, total: Int
    let secondsLeft: Double?

    enum CodingKeys: String, CodingKey {
        case progress, tokens, total
        case secondsLeft = "seconds_left"
    }
}

struct ModelSpeed: Decodable, Equatable, Sendable {
    let messageID: String
    let kept, read, written, guessed: Int
    let readSeconds, writeSeconds: Double

    enum CodingKeys: String, CodingKey {
        case messageID = "message_id"
        case kept, read, written, guessed
        case readSeconds = "read_seconds"
        case writeSeconds = "write_seconds"
    }
}

struct ToolDraft: Decodable, Equatable, Sendable {
    let messageID: String
    let call: Int
    let toolName, path, field, text: String

    enum CodingKeys: String, CodingKey {
        case messageID = "message_id"
        case toolName = "tool_name"
        case call, path, field, text
    }
}

enum ServerEvent: Decodable, Sendable {
    case modelReading(ModelReading)
    case modelSpeed(ModelSpeed)
    case toolDraft(ToolDraft)
    case sessionPurged(SessionPurged)
    case status(state: AgentState, detail: String?, startedAt: String?, lastRun: LastRun?)
    case modelLoadProgress(modelID: String, progress: Double, detail: String?)
    case focusUpdated(focus: String?)
    case planUpdated(steps: [PlanStep])
    case steersReordered([String])
    case steerQueued(steer: QueuedSteer)
    case steerApplied(steerID: String, message: ChatMessage)
    case steerCancelled(steerID: String)
    case messageCreated(message: ChatMessage)
    case reasoningDelta(messageID: String, delta: String)
    case contentDelta(messageID: String, delta: String)
    case toolCallStarted(messageID: String, toolCall: ToolCallItem)
    case toolOutputDelta(messageID: String, toolCallID: String, delta: String)
    case approvalRequired(messageID: String, approval: ApprovalRequest)
    case approvalCancelled(approvalID: String, toolCallID: String?)
    case questionRequired(messageID: String, question: UserQuestion)
    case questionCancelled(questionID: String, toolCallID: String?)
    case secretRequired(SecretRequest)
    case secretCancelled(id: String)
    case toolCallUpdated(messageID: String, toolCall: ToolCallItem)
    case turnCompleted(message: ChatMessage, outcome: String?)
    case workUpdated(Work)
    case conversationChanged
    case reviewUpdated(ChangeReview)
    case askedUpdated(AskedCheck?)
    case guestSuggestion(GuestSuggestion)
    case checkOutput(check: String, text: String)
    case downloadUpdated(ModelDownload)
    case browserCommand(BrowserCommand)
    case computerChanged(ComputerState)
    case computerStep(ComputerStep)
    case computerPicture(step: Int, name: String)
    case workListUpdated(ComputerWorkList)
    case error(message: String, statusCode: Int? = nil)
    case pong(supportsSetLocale: Bool)
    case unknown(String)

    private enum CodingKeys: String, CodingKey {
        case supportsSetLocale = "supports_set_locale"
        case type
        case state
        case detail
        case startedAt = "started_at"
        case modelID = "model_id"
        case progress
        case focus
        case steps
        case steer, ids
        case steerID = "steer_id"
        case message
        case statusCode = "status_code"
        case messageID = "message_id"
        case delta
        case toolCall = "tool_call"
        case toolCallID = "tool_call_id"
        case approval
        case approvalID = "approval_id"
        case question
        case questionID = "question_id"
        case outcome
        case lastRun = "last_run"
        case work, check, text, download, review, suggestion, asked
        case computer, step, name
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        let type = try c.decode(String.self, forKey: .type)
        switch type {
        case "guest_suggestion_created":
            self = .guestSuggestion(try c.decode(GuestSuggestion.self, forKey: .suggestion))
        case "guest_suggestion_updated":
            self = .guestSuggestion(try c.decode(GuestSuggestion.self, forKey: .suggestion))
        case "session_purged":
            self = .sessionPurged(try SessionPurged(from: decoder))
        case "model_reading":
            self = .modelReading(try ModelReading(from: decoder))
        case "model_speed":
            self = .modelSpeed(try ModelSpeed(from: decoder))
        case "tool_draft":
            self = .toolDraft(try ToolDraft(from: decoder))
        case "status":
            let rawState = try c.decodeIfPresent(String.self, forKey: .state) ?? "idle"
            let state = AgentState(rawValue: rawState) ?? .idle
            let detail = try c.decodeIfPresent(String.self, forKey: .detail)
            let startedAt = try c.decodeIfPresent(String.self, forKey: .startedAt)
            let lastRun = try? c.decodeIfPresent(LastRun.self, forKey: .lastRun)
            self = .status(state: state, detail: detail, startedAt: startedAt, lastRun: lastRun)
        case "model_load_progress":
            let modelID = try c.decodeIfPresent(String.self, forKey: .modelID) ?? ""
            let progress = try c.decodeIfPresent(Double.self, forKey: .progress) ?? 0
            let detail = try c.decodeIfPresent(String.self, forKey: .detail)
            self = .modelLoadProgress(modelID: modelID, progress: progress, detail: detail)
        case "focus_updated":
            let focus = try c.decodeIfPresent(String.self, forKey: .focus)
            self = .focusUpdated(focus: focus)
        case "plan_updated":
            let steps = try c.decodeIfPresent([PlanStep].self, forKey: .steps) ?? []
            self = .planUpdated(steps: steps)
        case "steers_reordered":
            self = .steersReordered(try c.decode([String].self, forKey: .ids))
        case "steer_queued":
            let steer = try c.decode(QueuedSteer.self, forKey: .steer)
            self = .steerQueued(steer: steer)
        case "steer_applied":
            let steerID = try c.decodeIfPresent(String.self, forKey: .steerID) ?? ""
            let message = try c.decode(ChatMessage.self, forKey: .message)
            self = .steerApplied(steerID: steerID, message: message)
        case "steer_cancelled":
            let steerID = try c.decode(String.self, forKey: .steerID)
            self = .steerCancelled(steerID: steerID)
        case "message_created":
            let msg = try c.decode(ChatMessage.self, forKey: .message)
            self = .messageCreated(message: msg)
        case "reasoning_delta":
            let messageID = try c.decode(String.self, forKey: .messageID)
            let delta = try c.decodeIfPresent(String.self, forKey: .delta) ?? ""
            self = .reasoningDelta(messageID: messageID, delta: delta)
        case "content_delta":
            let messageID = try c.decode(String.self, forKey: .messageID)
            let delta = try c.decodeIfPresent(String.self, forKey: .delta) ?? ""
            self = .contentDelta(messageID: messageID, delta: delta)
        case "tool_call_started":
            let messageID = try c.decode(String.self, forKey: .messageID)
            let toolCall = try c.decode(ToolCallItem.self, forKey: .toolCall)
            self = .toolCallStarted(messageID: messageID, toolCall: toolCall)
        case "tool_output_delta":
            let messageID = try c.decode(String.self, forKey: .messageID)
            let toolCallID = try c.decode(String.self, forKey: .toolCallID)
            let delta = try c.decodeIfPresent(String.self, forKey: .delta) ?? ""
            self = .toolOutputDelta(messageID: messageID, toolCallID: toolCallID, delta: delta)
        case "approval_required":
            let messageID = try c.decode(String.self, forKey: .messageID)
            let approval = try c.decode(ApprovalRequest.self, forKey: .approval)
            self = .approvalRequired(messageID: messageID, approval: approval)
        case "approval_cancelled":
            let approvalID = try c.decode(String.self, forKey: .approvalID)
            let toolCallID = try c.decodeIfPresent(String.self, forKey: .toolCallID)
            self = .approvalCancelled(approvalID: approvalID, toolCallID: toolCallID)
        case "question_required":
            let messageID = try c.decode(String.self, forKey: .messageID)
            let question = try c.decode(UserQuestion.self, forKey: .question)
            self = .questionRequired(messageID: messageID, question: question)
        case "question_cancelled":
            let questionID = try c.decode(String.self, forKey: .questionID)
            let toolCallID = try c.decodeIfPresent(String.self, forKey: .toolCallID)
            self = .questionCancelled(questionID: questionID, toolCallID: toolCallID)
        case "secret_required":
            struct Box: Decodable { let secret: SecretRequest }
            self = .secretRequired(try Box(from: decoder).secret)
        case "secret_cancelled":
            struct Box: Decodable { let id: String }
            self = .secretCancelled(id: try Box(from: decoder).id)
        case "tool_call_updated":
            let messageID = try c.decode(String.self, forKey: .messageID)
            let toolCall = try c.decode(ToolCallItem.self, forKey: .toolCall)
            self = .toolCallUpdated(messageID: messageID, toolCall: toolCall)
        case "turn_completed":
            let msg = try c.decode(ChatMessage.self, forKey: .message)
            let outcome = try c.decodeIfPresent(String.self, forKey: .outcome)
            self = .turnCompleted(message: msg, outcome: outcome)
        case "work_updated":
            self = .workUpdated(try c.decode(Work.self, forKey: .work))
        case "conversation_changed":
            self = .conversationChanged
        case "review_updated":
            self = .reviewUpdated(try c.decode(ChangeReview.self, forKey: .review))
        case "asked_updated":
            self = .askedUpdated(try c.decodeIfPresent(AskedCheck.self, forKey: .asked))
        case "check_output":
            let check = try c.decodeIfPresent(String.self, forKey: .check) ?? ""
            self = .checkOutput(check: check, text: try c.decodeIfPresent(String.self, forKey: .text) ?? "")
        case "download_updated":
            self = .downloadUpdated(try c.decode(ModelDownload.self, forKey: .download))
        case "computer_changed":
            self = .computerChanged(try c.decode(ComputerState.self, forKey: .computer))
        case "computer_step":
            self = .computerStep(try c.decode(ComputerStep.self, forKey: .step))
        case "computer_picture":
            let step = try c.decodeIfPresent(Int.self, forKey: .step) ?? 0
            self = .computerPicture(step: step, name: try c.decodeIfPresent(String.self, forKey: .name) ?? "")
        case "work_list_updated":
            struct Box: Decodable { var items: [ComputerWorkList.Item]?; var words: String?; var counts: [String: Int]? }
            let box = try Box(from: decoder)
            self = .workListUpdated(ComputerWorkList(items: box.items ?? [], words: box.words ?? ""))
        case "browser_command":
            self = .browserCommand(try BrowserCommand(from: decoder))
        case "error":
            let message = try c.decodeIfPresent(String.self, forKey: .message) ?? Copy.Socket.failedWithNoDetails
            self = .error(message: message, statusCode: try c.decodeIfPresent(Int.self, forKey: .statusCode))
        case "pong":
            self = .pong(supportsSetLocale: (try? c.decode(Bool.self, forKey: .supportsSetLocale)) ?? false)
        default:
            self = .unknown(type)
        }
    }
}
