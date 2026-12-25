import Foundation
import Security
import Darwin

// MARK: - Connection Configuration & Route

enum ActiveRoute: String, Codable, Sendable, CaseIterable {
    case lan
    case tailscale

    var displayName: String {
        switch self {
        case .lan: return "LAN"
        case .tailscale: return "Tailscale"
        }
    }

    var systemImage: String {
        switch self {
        case .lan: return "wifi"
        case .tailscale: return "network.badge.shield.half.filled"
        }
    }
}

struct ConnectionConfig: Codable, Equatable, Sendable {
    var macName: String
    var lanURL: String
    var tailscaleURL: String?
    var token: String
    var activeRoute: ActiveRoute
    var serverID: String?

    init(
        macName: String,
        lanURL: String,
        tailscaleURL: String? = nil,
        token: String,
        activeRoute: ActiveRoute = .lan,
        serverID: String? = nil
    ) {
        self.macName = macName
        self.lanURL = lanURL
        self.tailscaleURL = tailscaleURL
        self.token = token
        self.activeRoute = activeRoute
        let trimmedID = serverID?.trimmingCharacters(in: .whitespacesAndNewlines)
        self.serverID = (trimmedID?.isEmpty == false) ? trimmedID : nil
    }

    var isConfigured: Bool {
        !token.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty &&
        (!normalizedLANURL.isEmpty || !(normalizedTailscaleURL ?? "").isEmpty)
    }

    var normalizedLANURL: String {
        Self.normalizeBaseURL(lanURL)
    }

    var normalizedTailscaleURL: String? {
        guard let ts = tailscaleURL else { return nil }
        let normalized = Self.normalizeBaseURL(ts)
        return normalized.isEmpty ? nil : normalized
    }

    var preferredBaseURL: String? {
        switch activeRoute {
        case .lan:
            if !normalizedLANURL.isEmpty { return normalizedLANURL }
            return normalizedTailscaleURL
        case .tailscale:
            if let ts = normalizedTailscaleURL, !ts.isEmpty { return ts }
            return normalizedLANURL.isEmpty ? nil : normalizedLANURL
        }
    }

    private static func isValidBareIPv6(_ host: String) -> Bool {
        var addr = in6_addr()
        return host.withCString { cstr in
            inet_pton(AF_INET6, cstr, &addr) == 1
        }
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

    static func normalizeBaseURL(_ raw: String) -> String {
        validatedBaseURL(raw) ?? ""
    }

    static func parsePairingURI(_ raw: String) -> ConnectionConfig? {
        let trimmed = raw.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !trimmed.isEmpty,
              let components = URLComponents(string: trimmed),
              let scheme = components.scheme?.lowercased(),
              (scheme == "hypergravity" || scheme == "museremote"),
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

        let lan: String
        if !lanRaw.isEmpty {
            guard let validLAN = validatedBaseURL(lanRaw) else { return nil }
            lan = validLAN
        } else {
            lan = ""
        }

        let tailscale: String?
        if !tailscaleRaw.isEmpty {
            guard let validTS = validatedBaseURL(tailscaleRaw) else { return nil }
            tailscale = validTS
        } else {
            tailscale = nil
        }

        let token = (map["token"] ?? "").trimmingCharacters(in: .whitespacesAndNewlines)
        let name = (map["name"] ?? "").trimmingCharacters(in: .whitespacesAndNewlines)
        let serverIDRaw = (map["server_id"] ?? "").trimmingCharacters(in: .whitespacesAndNewlines)
        let serverID = serverIDRaw.isEmpty ? nil : serverIDRaw

        guard !token.isEmpty, (!lan.isEmpty || tailscale != nil) else {
            return nil
        }

        return ConnectionConfig(
            macName: name.isEmpty ? "My Mac" : name,
            lanURL: lan,
            tailscaleURL: tailscale,
            token: token,
            activeRoute: lan.isEmpty ? .tailscale : .lan,
            serverID: serverID
        )
    }
}

enum ConnectionStoreError: LocalizedError, Sendable {
    case encodingFailed
    case keychainWriteFailed(OSStatus)

    var errorDescription: String? {
        switch self {
        case .encodingFailed:
            return "Failed to encode Mac pairing metadata."
        case let .keychainWriteFailed(status):
            return "Could not securely store bearer token in Keychain (status \(status))."
        }
    }
}

enum ConnectionConfigStore {
    private static let defaultsKey = "net.oovra.hypergravity.connection.meta"
    private static let tokenFallbackKey = "net.oovra.hypergravity.connection.token"
    private static let keychainService = "net.oovra.hypergravity"
    private static let keychainAccount = "bearer_token"

    // Legacy fallback keys for upgrade from MuseRemote
    private static let legacyDefaultsKey = "net.oovra.museremote.connection.meta"
    private static let legacyTokenFallbackKey = "net.oovra.museremote.connection.token"
    private static let legacyKeychainService = "net.oovra.museremote"

    private struct StoredMeta: Codable {
        var macName: String
        var lanURL: String
        var tailscaleURL: String?
        var activeRoute: ActiveRoute
        var serverID: String?
    }

    static func load() -> ConnectionConfig? {
        if let data = UserDefaults.standard.data(forKey: defaultsKey),
           let meta = try? JSONDecoder().decode(StoredMeta.self, from: data) {
            if let keychainToken = readKeychainToken(service: keychainService), !keychainToken.isEmpty {
                // Clean up any leftover plaintext fallback key from older builds
                if UserDefaults.standard.object(forKey: tokenFallbackKey) != nil {
                    UserDefaults.standard.removeObject(forKey: tokenFallbackKey)
                }
                return ConnectionConfig(
                    macName: meta.macName,
                    lanURL: meta.lanURL,
                    tailscaleURL: meta.tailscaleURL,
                    token: keychainToken,
                    activeRoute: meta.activeRoute,
                    serverID: meta.serverID
                )
            }

            // One-time migration from legacy plaintext fallback into Keychain
            if let fallbackToken = UserDefaults.standard.string(forKey: tokenFallbackKey), !fallbackToken.isEmpty {
                if (try? saveKeychainToken(fallbackToken, service: keychainService)) != nil {
                    UserDefaults.standard.removeObject(forKey: tokenFallbackKey)
                    return ConnectionConfig(
                        macName: meta.macName,
                        lanURL: meta.lanURL,
                        tailscaleURL: meta.tailscaleURL,
                        token: fallbackToken,
                        activeRoute: meta.activeRoute,
                        serverID: meta.serverID
                    )
                }
            }
        }

        // Legacy MuseRemote migration
        if let data = UserDefaults.standard.data(forKey: legacyDefaultsKey),
           let meta = try? JSONDecoder().decode(StoredMeta.self, from: data) {
            let token = readKeychainToken(service: legacyKeychainService)
                ?? UserDefaults.standard.string(forKey: legacyTokenFallbackKey)
                ?? ""
            if !token.isEmpty {
                let migrated = ConnectionConfig(
                    macName: meta.macName,
                    lanURL: meta.lanURL,
                    tailscaleURL: meta.tailscaleURL,
                    token: token,
                    activeRoute: meta.activeRoute,
                    serverID: meta.serverID
                )
                if (try? save(migrated)) != nil {
                    UserDefaults.standard.removeObject(forKey: legacyDefaultsKey)
                    UserDefaults.standard.removeObject(forKey: legacyTokenFallbackKey)
                    deleteKeychainToken(service: legacyKeychainService)
                    return migrated
                }
            }
        }
        return nil
    }

    static func save(_ config: ConnectionConfig) throws {
        let meta = StoredMeta(
            macName: config.macName,
            lanURL: config.normalizedLANURL,
            tailscaleURL: config.normalizedTailscaleURL,
            activeRoute: config.activeRoute,
            serverID: config.serverID
        )
        guard let metaData = try? JSONEncoder().encode(meta) else {
            throw ConnectionStoreError.encodingFailed
        }

        // Persist secret in Keychain atomically FIRST; never fall back to UserDefaults on error.
        try saveKeychainToken(config.token, service: keychainService)

        // Commit metadata and remove any legacy plaintext token keys only after Keychain succeeds.
        UserDefaults.standard.set(metaData, forKey: defaultsKey)
        UserDefaults.standard.removeObject(forKey: tokenFallbackKey)
        UserDefaults.standard.removeObject(forKey: legacyDefaultsKey)
        UserDefaults.standard.removeObject(forKey: legacyTokenFallbackKey)
    }

    static func clear() {
        UserDefaults.standard.removeObject(forKey: defaultsKey)
        UserDefaults.standard.removeObject(forKey: tokenFallbackKey)
        UserDefaults.standard.removeObject(forKey: legacyDefaultsKey)
        UserDefaults.standard.removeObject(forKey: legacyTokenFallbackKey)
        deleteKeychainToken(service: keychainService)
        deleteKeychainToken(service: legacyKeychainService)
    }

    private static func saveKeychainToken(_ token: String, service: String) throws {
        guard let data = token.data(using: .utf8) else {
            throw ConnectionStoreError.encodingFailed
        }
        let query: [String: Any] = [
            kSecClass as String: kSecClassGenericPassword,
            kSecAttrService as String: service,
            kSecAttrAccount as String: keychainAccount
        ]
        let updateAttributes: [String: Any] = [
            kSecValueData as String: data,
            kSecAttrAccessible as String: kSecAttrAccessibleAfterFirstUnlock
        ]

        // Atomic in-place update so existing credential is never deleted before replacement succeeds.
        let updateStatus = SecItemUpdate(query as CFDictionary, updateAttributes as CFDictionary)
        if updateStatus == errSecSuccess {
            return
        }

        guard updateStatus == errSecItemNotFound else {
            throw ConnectionStoreError.keychainWriteFailed(updateStatus)
        }

        var addAttributes = query
        addAttributes[kSecValueData as String] = data
        addAttributes[kSecAttrAccessible as String] = kSecAttrAccessibleAfterFirstUnlock
        let addStatus = SecItemAdd(addAttributes as CFDictionary, nil)
        guard addStatus == errSecSuccess else {
            throw ConnectionStoreError.keychainWriteFailed(addStatus)
        }
    }

    private static func readKeychainToken(service: String) -> String? {
        let query: [String: Any] = [
            kSecClass as String: kSecClassGenericPassword,
            kSecAttrService as String: service,
            kSecAttrAccount as String: keychainAccount,
            kSecReturnData as String: true,
            kSecMatchLimit as String: kSecMatchLimitOne
        ]
        var result: AnyObject?
        let status = SecItemCopyMatching(query as CFDictionary, &result)
        guard status == errSecSuccess, let data = result as? Data else { return nil }
        return String(data: data, encoding: .utf8)
    }

    private static func deleteKeychainToken(service: String) {
        let query: [String: Any] = [
            kSecClass as String: kSecClassGenericPassword,
            kSecAttrService as String: service,
            kSecAttrAccount as String: keychainAccount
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

    var id: String { rawValue }

    var label: String {
        switch self {
        case .ask: return "Ask"
        case .plan: return "Plan"
        case .agent: return "Agent"
        case .auto: return "Auto"
        }
    }

    var systemImage: String {
        switch self {
        case .ask: return "bubble.left.and.bubble.right"
        case .plan: return "list.bullet.clipboard"
        case .agent: return "sparkles"
        case .auto: return "bolt.fill"
        }
    }

    var shortDescription: String {
        switch self {
        case .ask: return "Read-only Q&A without modifying files"
        case .plan: return "Read-only exploration with live checklist"
        case .agent: return "Auto-reads; asks approval for edits & shell"
        case .auto: return "Autonomous edits & commands inside workspace"
        }
    }
}

enum ReasoningEffort: String, Codable, CaseIterable, Identifiable, Sendable {
    case low
    case medium
    case high
    case xhigh

    var id: String { rawValue }

    var label: String {
        switch self {
        case .low: return "Low"
        case .medium: return "Med"
        case .high: return "High"
        case .xhigh: return "X-High"
        }
    }

    var fullLabel: String {
        switch self {
        case .low: return "Low"
        case .medium: return "Medium"
        case .high: return "High"
        case .xhigh: return "Extra High"
        }
    }
}

enum ContextLengthOption: Int, CaseIterable, Identifiable, Sendable {
    case k8 = 8192
    case k16 = 16384
    case k32 = 32768
    case k64 = 65536
    case k128 = 131072

    var id: Int { rawValue }

    var label: String {
        switch self {
        case .k8: return "8K"
        case .k16: return "16K"
        case .k32: return "32K"
        case .k64: return "64K"
        case .k128: return "128K"
        }
    }

    static func nearest(to value: Int) -> ContextLengthOption {
        allCases.min(by: { abs($0.rawValue - value) < abs($1.rawValue - value) }) ?? .k32
    }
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
        case .pendingApproval: return "Pending Approval"
        case .waitingAnswer: return "Waiting Answer"
        case .running: return "Running"
        case .completed: return "Done"
        case .rejected: return "Rejected"
        case .error: return "Error"
        }
    }
}

enum ApprovalDecision: String, Codable, Sendable {
    case approve
    case reject
    case approveSession = "approve_session"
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
        case .idle: return "Ready"
        case .loadingModel: return "Loading model..."
        case .thinking: return "Thinking..."
        case .streaming: return "Streaming"
        case .waitingApproval: return "Waiting for approval"
        case .waitingAnswer: return "Waiting for answer"
        case .runningTool: return "Running tool..."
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

struct QueuedSteer: Codable, Identifiable, Equatable, Sendable {
    let id: String
    let content: String
    let mode: SteerMode
    let createdAt: String

    enum CodingKeys: String, CodingKey {
        case id
        case content
        case mode
        case createdAt = "created_at"
    }

    init(id: String, content: String, mode: SteerMode = .queue, createdAt: String = "") {
        self.id = id
        self.content = content
        self.mode = mode
        self.createdAt = createdAt
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        id = try c.decode(String.self, forKey: .id)
        content = try c.decodeIfPresent(String.self, forKey: .content) ?? ""
        let rawMode = try c.decodeIfPresent(String.self, forKey: .mode) ?? "queue"
        mode = SteerMode(rawValue: rawMode) ?? .queue
        createdAt = try c.decodeIfPresent(String.self, forKey: .createdAt) ?? ""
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

    enum CodingKeys: String, CodingKey {
        case status
        case app
        case serverID = "server_id"
        case hostname
        case version
    }

    init(
        status: String,
        app: String = "Hypergravity",
        serverID: String? = nil,
        hostname: String,
        version: String
    ) {
        self.status = status
        self.app = app
        self.serverID = serverID
        self.hostname = hostname
        self.version = version
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        let decodedStatus = try c.decode(String.self, forKey: .status)
            .trimmingCharacters(in: .whitespacesAndNewlines)
        guard decodedStatus == "ok" else {
            throw DecodingError.dataCorruptedError(
                forKey: .status,
                in: c,
                debugDescription: "Expected health status 'ok', got '\(decodedStatus)'."
            )
        }

        let decodedApp = try c.decode(String.self, forKey: .app)
            .trimmingCharacters(in: .whitespacesAndNewlines)
        guard decodedApp == "Hypergravity" else {
            throw DecodingError.dataCorruptedError(
                forKey: .app,
                in: c,
                debugDescription: "Expected app 'Hypergravity', got '\(decodedApp)'."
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

        let rawServerID = try c.decodeIfPresent(String.self, forKey: .serverID)?
            .trimmingCharacters(in: .whitespacesAndNewlines)

        self.status = decodedStatus
        self.app = decodedApp
        self.serverID = (rawServerID?.isEmpty == false) ? rawServerID : nil
        self.hostname = decodedHostname
        self.version = decodedVersion
    }
}

struct ServerStatus: Codable, Equatable, Sendable {
    let serverID: String?
    let hostname: String
    let lanURL: String?
    let tailscaleURL: String?
    let lmStudioOnline: Bool
    let loadedModels: [String]
    let defaultWorkspace: String
    let memoryTotalGB: Double
    let memoryUsedGB: Double
    let memoryAvailableGB: Double
    let swapUsedGB: Double

    enum CodingKeys: String, CodingKey {
        case serverID = "server_id"
        case hostname
        case lanURL = "lan_url"
        case tailscaleURL = "tailscale_url"
        case lmStudioOnline = "lm_studio_online"
        case loadedModels = "loaded_models"
        case defaultWorkspace = "default_workspace"
        case memoryTotalGB = "memory_total_gb"
        case memoryUsedGB = "memory_used_gb"
        case memoryAvailableGB = "memory_available_gb"
        case swapUsedGB = "swap_used_gb"
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        let rawServerID = try c.decodeIfPresent(String.self, forKey: .serverID)?
            .trimmingCharacters(in: .whitespacesAndNewlines)
        serverID = (rawServerID?.isEmpty == false) ? rawServerID : nil
        hostname = try c.decodeIfPresent(String.self, forKey: .hostname) ?? "Mac"
        lanURL = try c.decodeIfPresent(String.self, forKey: .lanURL)
        tailscaleURL = try c.decodeIfPresent(String.self, forKey: .tailscaleURL)
        lmStudioOnline = try c.decodeIfPresent(Bool.self, forKey: .lmStudioOnline) ?? false
        loadedModels = try c.decodeIfPresent([String].self, forKey: .loadedModels) ?? []
        defaultWorkspace = try c.decodeIfPresent(String.self, forKey: .defaultWorkspace) ?? ""
        memoryTotalGB = try c.decodeIfPresent(Double.self, forKey: .memoryTotalGB) ?? 0
        memoryUsedGB = try c.decodeIfPresent(Double.self, forKey: .memoryUsedGB) ?? 0
        memoryAvailableGB = try c.decodeIfPresent(Double.self, forKey: .memoryAvailableGB) ?? 0
        swapUsedGB = try c.decodeIfPresent(Double.self, forKey: .swapUsedGB) ?? 0
    }

    var hasMemoryTelemetry: Bool {
        memoryTotalGB > 0
    }

    var memoryUsageRatio: Double {
        guard memoryTotalGB > 0 else { return 0 }
        return min(max(memoryUsedGB / memoryTotalGB, 0), 1)
    }
}

struct ModelsResponse: Codable, Sendable {
    let models: [ModelInfo]
}

struct ModelInfo: Codable, Identifiable, Equatable, Sendable {
    let id: String
    let displayName: String
    let architecture: String
    let paramsLabel: String
    let quantFormat: String
    let sizeBytes: Int64
    let loaded: Bool
    let isAbliterated: Bool
    let isVision: Bool
    let fitsInMemory: Bool

    enum CodingKeys: String, CodingKey {
        case id
        case displayName = "display_name"
        case architecture
        case paramsLabel = "params_label"
        case quantFormat = "quant_format"
        case sizeBytes = "size_bytes"
        case loaded
        case isAbliterated = "is_abliterated"
        case isVision = "is_vision"
        case fitsInMemory = "fits_in_memory"
    }

    init(
        id: String,
        displayName: String,
        architecture: String = "",
        paramsLabel: String = "",
        quantFormat: String = "",
        sizeBytes: Int64 = 0,
        loaded: Bool = false,
        isAbliterated: Bool = false,
        isVision: Bool = false,
        fitsInMemory: Bool = true
    ) {
        self.id = id
        self.displayName = displayName
        self.architecture = architecture
        self.paramsLabel = paramsLabel
        self.quantFormat = quantFormat
        self.sizeBytes = sizeBytes
        self.loaded = loaded
        self.isAbliterated = isAbliterated
        self.isVision = isVision
        self.fitsInMemory = fitsInMemory
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        id = try c.decode(String.self, forKey: .id)
        displayName = try c.decodeIfPresent(String.self, forKey: .displayName) ?? id
        architecture = try c.decodeIfPresent(String.self, forKey: .architecture) ?? ""
        paramsLabel = try c.decodeIfPresent(String.self, forKey: .paramsLabel) ?? ""
        quantFormat = try c.decodeIfPresent(String.self, forKey: .quantFormat) ?? ""
        sizeBytes = try c.decodeIfPresent(Int64.self, forKey: .sizeBytes) ?? 0
        loaded = try c.decodeIfPresent(Bool.self, forKey: .loaded) ?? false
        isAbliterated = try c.decodeIfPresent(Bool.self, forKey: .isAbliterated) ?? false
        isVision = try c.decodeIfPresent(Bool.self, forKey: .isVision) ?? false
        fitsInMemory = try c.decodeIfPresent(Bool.self, forKey: .fitsInMemory) ?? true
    }

    var formattedSize: String {
        guard sizeBytes > 0 else { return "" }
        let formatter = ByteCountFormatter()
        formatter.allowedUnits = [.useGB, .useMB]
        formatter.countStyle = .file
        return formatter.string(fromByteCount: sizeBytes)
    }

    var isMuseGlimmer: Bool {
        id.localizedCaseInsensitiveContains("muse") ||
        displayName.localizedCaseInsensitiveContains("muse") ||
        architecture.localizedCaseInsensitiveContains("muse")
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

    enum CodingKeys: String, CodingKey {
        case isGitRepo = "is_git_repo"
        case branch
        case files
    }

    init(isGitRepo: Bool = false, branch: String? = nil, files: [ChangedFileItem] = []) {
        self.isGitRepo = isGitRepo
        self.branch = branch
        self.files = files
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        isGitRepo = try c.decodeIfPresent(Bool.self, forKey: .isGitRepo) ?? false
        branch = try c.decodeIfPresent(String.self, forKey: .branch)
        files = try c.decodeIfPresent([ChangedFileItem].self, forKey: .files) ?? []
    }
}

struct ChangedFileItem: Codable, Identifiable, Equatable, Sendable {
    var id: String { path }
    let path: String
    let status: String
    let diff: String

    init(path: String, status: String, diff: String = "") {
        self.path = path
        self.status = status
        self.diff = diff
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        path = try c.decode(String.self, forKey: .path)
        status = try c.decodeIfPresent(String.self, forKey: .status) ?? "M"
        diff = try c.decodeIfPresent(String.self, forKey: .diff) ?? ""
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

struct SessionsResponse: Codable, Sendable {
    let sessions: [SessionSummary]
}

struct SessionSummary: Codable, Identifiable, Equatable, Hashable, Sendable {
    let id: String
    var title: String
    var workspacePath: String
    var modelID: String
    var reasoningEffort: ReasoningEffort
    var agentMode: AgentMode
    var contextLength: Int
    var autoApprove: Bool
    var planSteps: [PlanStep]
    var currentFocus: String?
    let createdAt: String
    var updatedAt: String
    var messageCount: Int
    var hasPendingApproval: Bool
    var hasPendingQuestion: Bool

    enum CodingKeys: String, CodingKey {
        case id
        case title
        case workspacePath = "workspace_path"
        case modelID = "model_id"
        case reasoningEffort = "reasoning_effort"
        case agentMode = "agent_mode"
        case contextLength = "context_length"
        case autoApprove = "auto_approve"
        case planSteps = "plan_steps"
        case currentFocus = "current_focus"
        case createdAt = "created_at"
        case updatedAt = "updated_at"
        case messageCount = "message_count"
        case hasPendingApproval = "has_pending_approval"
        case hasPendingQuestion = "has_pending_question"
    }

    init(
        id: String,
        title: String,
        workspacePath: String,
        modelID: String,
        reasoningEffort: ReasoningEffort = .medium,
        agentMode: AgentMode = .agent,
        contextLength: Int = 32768,
        autoApprove: Bool = false,
        planSteps: [PlanStep] = [],
        currentFocus: String? = nil,
        createdAt: String,
        updatedAt: String,
        messageCount: Int = 0,
        hasPendingApproval: Bool = false,
        hasPendingQuestion: Bool = false
    ) {
        self.id = id
        self.title = title
        self.workspacePath = workspacePath
        self.modelID = modelID
        self.reasoningEffort = reasoningEffort
        self.agentMode = agentMode
        self.contextLength = contextLength
        self.autoApprove = autoApprove
        self.planSteps = planSteps
        self.currentFocus = currentFocus
        self.createdAt = createdAt
        self.updatedAt = updatedAt
        self.messageCount = messageCount
        self.hasPendingApproval = hasPendingApproval
        self.hasPendingQuestion = hasPendingQuestion
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        id = try c.decode(String.self, forKey: .id)
        title = try c.decodeIfPresent(String.self, forKey: .title) ?? "New Chat"
        workspacePath = try c.decodeIfPresent(String.self, forKey: .workspacePath) ?? ""
        modelID = try c.decodeIfPresent(String.self, forKey: .modelID) ?? ""
        let effortRaw = try c.decodeIfPresent(String.self, forKey: .reasoningEffort) ?? "medium"
        reasoningEffort = ReasoningEffort(rawValue: effortRaw) ?? .medium
        let modeRaw = try c.decodeIfPresent(String.self, forKey: .agentMode) ?? "agent"
        agentMode = AgentMode(rawValue: modeRaw) ?? .agent
        contextLength = try c.decodeIfPresent(Int.self, forKey: .contextLength) ?? 32768
        autoApprove = try c.decodeIfPresent(Bool.self, forKey: .autoApprove) ?? false
        planSteps = try c.decodeIfPresent([PlanStep].self, forKey: .planSteps) ?? []
        currentFocus = try c.decodeIfPresent(String.self, forKey: .currentFocus)
        createdAt = try c.decodeIfPresent(String.self, forKey: .createdAt) ?? ""
        updatedAt = try c.decodeIfPresent(String.self, forKey: .updatedAt) ?? createdAt
        messageCount = try c.decodeIfPresent(Int.self, forKey: .messageCount) ?? 0
        hasPendingApproval = try c.decodeIfPresent(Bool.self, forKey: .hasPendingApproval) ?? false
        hasPendingQuestion = try c.decodeIfPresent(Bool.self, forKey: .hasPendingQuestion) ?? false
    }

    var workspaceName: String {
        let trimmed = workspacePath.trimmingCharacters(in: CharacterSet(charactersIn: "/"))
        if trimmed.isEmpty { return "/" }
        return (workspacePath as NSString).lastPathComponent
    }
}

struct CreateSessionRequest: Codable, Sendable {
    let title: String?
    let workspacePath: String
    let modelID: String
    let reasoningEffort: ReasoningEffort
    let agentMode: AgentMode
    let contextLength: Int
    let autoApprove: Bool

    enum CodingKeys: String, CodingKey {
        case title
        case workspacePath = "workspace_path"
        case modelID = "model_id"
        case reasoningEffort = "reasoning_effort"
        case agentMode = "agent_mode"
        case contextLength = "context_length"
        case autoApprove = "auto_approve"
    }
}

struct UpdateSessionRequest: Codable, Sendable {
    var title: String?
    var modelID: String?
    var reasoningEffort: ReasoningEffort?
    var agentMode: AgentMode?
    var contextLength: Int?
    var autoApprove: Bool?
    var workspacePath: String?

    enum CodingKeys: String, CodingKey {
        case title
        case modelID = "model_id"
        case reasoningEffort = "reasoning_effort"
        case agentMode = "agent_mode"
        case contextLength = "context_length"
        case autoApprove = "auto_approve"
        case workspacePath = "workspace_path"
    }
}

struct DeleteSessionResponse: Codable, Sendable {
    let deleted: Bool
}

struct SessionDetail: Codable, Equatable, Sendable {
    let session: SessionSummary
    let messages: [ChatMessage]
    let pendingApprovals: [ApprovalRequest]
    let pendingQuestions: [UserQuestion]
    let queuedSteers: [QueuedSteer]
    let isActive: Bool
    let activeState: AgentState

    enum CodingKeys: String, CodingKey {
        case session
        case messages
        case pendingApprovals = "pending_approvals"
        case pendingQuestions = "pending_questions"
        case queuedSteers = "queued_steers"
        case isActive = "is_active"
        case activeState = "active_state"
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        session = try c.decode(SessionSummary.self, forKey: .session)
        messages = try c.decodeIfPresent([ChatMessage].self, forKey: .messages) ?? []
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
    }
}

struct ChatMessage: Codable, Identifiable, Equatable, Sendable {
    let id: String
    let sessionID: String
    let role: MessageRole
    var content: String
    var reasoningContent: String?
    var imageDataURLs: [String]
    var toolCalls: [ToolCallItem]
    let createdAt: String

    enum CodingKeys: String, CodingKey {
        case id
        case sessionID = "session_id"
        case role
        case content
        case reasoningContent = "reasoning_content"
        case imageDataURLs = "image_data_urls"
        case toolCalls = "tool_calls"
        case createdAt = "created_at"
    }

    init(
        id: String,
        sessionID: String,
        role: MessageRole,
        content: String,
        reasoningContent: String? = nil,
        imageDataURLs: [String] = [],
        toolCalls: [ToolCallItem] = [],
        createdAt: String = ISO8601DateFormatter().string(from: Date())
    ) {
        self.id = id
        self.sessionID = sessionID
        self.role = role
        self.content = content
        self.reasoningContent = reasoningContent
        self.imageDataURLs = imageDataURLs
        self.toolCalls = toolCalls
        self.createdAt = createdAt
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        id = try c.decode(String.self, forKey: .id)
        sessionID = try c.decodeIfPresent(String.self, forKey: .sessionID) ?? ""
        let roleRaw = try c.decodeIfPresent(String.self, forKey: .role) ?? "assistant"
        role = MessageRole(rawValue: roleRaw) ?? .assistant
        content = try c.decodeIfPresent(String.self, forKey: .content) ?? ""
        reasoningContent = try c.decodeIfPresent(String.self, forKey: .reasoningContent)
        imageDataURLs = try c.decodeIfPresent([String].self, forKey: .imageDataURLs) ?? []
        toolCalls = try c.decodeIfPresent([ToolCallItem].self, forKey: .toolCalls) ?? []
        createdAt = try c.decodeIfPresent(String.self, forKey: .createdAt) ?? ""
    }
}

struct ToolCallItem: Codable, Identifiable, Equatable, Sendable {
    let id: String
    let name: String
    var argumentsJSON: String
    var status: ToolCallStatus
    var diffPreview: String?
    var output: String?
    var approvalID: String?
    var questionID: String?

    enum CodingKeys: String, CodingKey {
        case id
        case name
        case argumentsJSON = "arguments_json"
        case status
        case diffPreview = "diff_preview"
        case output
        case approvalID = "approval_id"
        case questionID = "question_id"
    }

    init(
        id: String,
        name: String,
        argumentsJSON: String,
        status: ToolCallStatus,
        diffPreview: String? = nil,
        output: String? = nil,
        approvalID: String? = nil,
        questionID: String? = nil
    ) {
        self.id = id
        self.name = name
        self.argumentsJSON = argumentsJSON
        self.status = status
        self.diffPreview = diffPreview
        self.output = output
        self.approvalID = approvalID
        self.questionID = questionID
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
        approvalID = try c.decodeIfPresent(String.self, forKey: .approvalID)
        questionID = try c.decodeIfPresent(String.self, forKey: .questionID)
    }

    var parsedArguments: [String: Any] {
        guard let data = argumentsJSON.data(using: .utf8),
              let object = try? JSONSerialization.jsonObject(with: data) as? [String: Any] else {
            return [:]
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
            return name == "git_diff" ? "working tree" : "."
        case "find_files":
            if let pattern = args["pattern"] as? String { return pattern }
        case "search_files":
            if let query = args["query"] as? String {
                if let glob = args["glob"] as? String, !glob.isEmpty, glob != "*" {
                    return "\"\(query)\" in \(glob)"
                }
                return "\"\(query)\""
            }
        case "update_focus":
            if let focus = args["focus"] as? String { return focus }
        case "update_plan":
            if let steps = args["steps"] as? [[String: Any]] {
                return "\(steps.count) plan steps"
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
    let createdAt: String

    enum CodingKeys: String, CodingKey {
        case id
        case sessionID = "session_id"
        case toolCallID = "tool_call_id"
        case toolName = "tool_name"
        case summary
        case argumentsJSON = "arguments_json"
        case diffPreview = "diff_preview"
        case command
        case createdAt = "created_at"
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

enum ClientEvent: Encodable, Sendable {
    case sendMessage(content: String, images: [String])
    case steer(content: String, mode: SteerMode)
    case cancelSteer(steerID: String)
    case approvalDecision(approvalID: String, decision: ApprovalDecision)
    case questionAnswer(questionID: String, answer: String)
    case loadModel(modelID: String, contextLength: Int)
    case stopGeneration
    case ping

    private enum CodingKeys: String, CodingKey {
        case type
        case content
        case images
        case mode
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
        case let .sendMessage(content, images):
            try c.encode("send_message", forKey: .type)
            try c.encode(content, forKey: .content)
            try c.encode(images, forKey: .images)
        case let .steer(content, mode):
            try c.encode("steer", forKey: .type)
            try c.encode(content, forKey: .content)
            try c.encode(mode, forKey: .mode)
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
        case .stopGeneration:
            try c.encode("stop_generation", forKey: .type)
        case .ping:
            try c.encode("ping", forKey: .type)
        }
    }
}

enum ServerEvent: Decodable, Sendable {
    case status(state: AgentState, detail: String?)
    case modelLoadProgress(modelID: String, progress: Double, detail: String?)
    case focusUpdated(focus: String?)
    case planUpdated(steps: [PlanStep])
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
    case toolCallUpdated(messageID: String, toolCall: ToolCallItem)
    case turnCompleted(message: ChatMessage)
    case error(message: String)
    case pong
    case unknown(String)

    private enum CodingKeys: String, CodingKey {
        case type
        case state
        case detail
        case modelID = "model_id"
        case progress
        case focus
        case steps
        case steer
        case steerID = "steer_id"
        case message
        case messageID = "message_id"
        case delta
        case toolCall = "tool_call"
        case toolCallID = "tool_call_id"
        case approval
        case approvalID = "approval_id"
        case question
        case questionID = "question_id"
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        let type = try c.decode(String.self, forKey: .type)
        switch type {
        case "status":
            let rawState = try c.decodeIfPresent(String.self, forKey: .state) ?? "idle"
            let state = AgentState(rawValue: rawState) ?? .idle
            let detail = try c.decodeIfPresent(String.self, forKey: .detail)
            self = .status(state: state, detail: detail)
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
        case "tool_call_updated":
            let messageID = try c.decode(String.self, forKey: .messageID)
            let toolCall = try c.decode(ToolCallItem.self, forKey: .toolCall)
            self = .toolCallUpdated(messageID: messageID, toolCall: toolCall)
        case "turn_completed":
            let msg = try c.decode(ChatMessage.self, forKey: .message)
            self = .turnCompleted(message: msg)
        case "error":
            let message = try c.decodeIfPresent(String.self, forKey: .message) ?? "Unknown server error"
            self = .error(message: message)
        case "pong":
            self = .pong
        default:
            self = .unknown(type)
        }
    }
}
