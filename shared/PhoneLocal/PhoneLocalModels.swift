import Darwin
import Foundation

// MARK: - Identifiers and validation

enum PhoneLocalBackendID {
    static let appleFoundation = "apple-foundation"
    static let endpointPrefix = "endpoint:"
    static let maxModelIDLength = 128

    static func isAppleFoundation(_ id: String) -> Bool {
        id == appleFoundation
    }

    static func isEndpoint(_ id: String) -> Bool {
        id.hasPrefix(endpointPrefix)
    }

    static func isValidEndpointID(_ id: String) -> Bool {
        guard id.hasPrefix(endpointPrefix) else { return false }
        let suffix = id.dropFirst(endpointPrefix.count)
        let trimmedSuffix = suffix.trimmingCharacters(in: .whitespacesAndNewlines)
        return !trimmedSuffix.isEmpty
            && trimmedSuffix == String(suffix)
            && !id.unicodeScalars.contains(where: { CharacterSet.controlCharacters.contains($0) })
    }

    static func sanitizedModelID(_ raw: String) -> String? {
        let trimmed = raw.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !trimmed.isEmpty,
              trimmed.count <= maxModelIDLength,
              !trimmed.unicodeScalars.contains(where: { CharacterSet.controlCharacters.contains($0) }) else {
            return nil
        }
        return trimmed
    }
}

/// Strict validator for standalone iPhone endpoint URLs: HTTPS only, no credentials,
/// query, or fragment, and an OpenAI or Anthropic `/v1` prefix.
enum PhoneEndpointURL {
    static func validate(_ raw: String) -> String? {
        let trimmed = raw.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !trimmed.isEmpty,
              !trimmed.contains("\\"),
              trimmed.rangeOfCharacter(from: .whitespacesAndNewlines) == nil,
              !trimmed.unicodeScalars.contains(where: { CharacterSet.controlCharacters.contains($0) }) else {
            return nil
        }

        guard var components = URLComponents(string: trimmed),
              let scheme = components.scheme?.lowercased(),
              scheme == "https" else {
            return nil
        }

        guard components.user == nil,
              components.password == nil,
              components.query == nil,
              components.fragment == nil else {
            return nil
        }

        guard let host = components.host, !host.isEmpty else {
            return nil
        }
        if host.contains("%")
            || host.contains("\\")
            || host.contains("/")
            || host.contains("?")
            || host.contains("#")
            || host.contains("@")
            || host.rangeOfCharacter(from: .whitespacesAndNewlines) != nil
            || host.unicodeScalars.contains(where: { $0.value <= 0x20 || $0.value == 0x7F || CharacterSet.controlCharacters.contains($0) }) {
            return nil
        }

        if host.contains(":") {
            let unbracketed = host.trimmingCharacters(in: CharacterSet(charactersIn: "[]"))
            guard isValidIPv6(unbracketed) else { return nil }
        }

        if let port = components.port {
            guard (1...65535).contains(port) else { return nil }
        }

        var encodedPath = components.percentEncodedPath
        if encodedPath.contains("//") {
            return nil
        }
        let decodedPath = components.path
        if decodedPath.contains("?")
            || decodedPath.contains("#")
            || decodedPath.contains("\\")
            || decodedPath.rangeOfCharacter(from: .whitespacesAndNewlines) != nil
            || decodedPath.unicodeScalars.contains(where: { $0.value <= 0x20 || $0.value == 0x7F || CharacterSet.controlCharacters.contains($0) }) {
            return nil
        }
        let decodedSegments = decodedPath.split(separator: "/", omittingEmptySubsequences: false)
        if decodedSegments.contains(".") || decodedSegments.contains("..") {
            return nil
        }

        while encodedPath.hasSuffix("/") {
            encodedPath.removeLast()
        }

        if encodedPath.isEmpty {
            encodedPath = "/v1"
        } else {
            guard encodedPath == "/v1" || encodedPath.hasSuffix("/v1") else {
                return nil
            }
        }

        components.scheme = "https"
        components.percentEncodedPath = encodedPath
        return components.url?.absoluteString
    }

    static func requestURL(baseURL: String, protocol endpointProtocol: AgentInfo.EndpointProtocol) -> URL? {
        guard let normalized = validate(baseURL),
              var components = URLComponents(string: normalized) else {
            return nil
        }
        switch endpointProtocol {
        case .openai:
            components.path += "/chat/completions"
        case .anthropic:
            components.path += "/messages"
        }
        return components.url
    }

    static func host(of raw: String) -> String? {
        guard let normalized = validate(raw),
              let host = URLComponents(string: normalized)?.host,
              !host.isEmpty else {
            return nil
        }
        return host
    }

    private static func isValidIPv6(_ host: String) -> Bool {
        var addr = in6_addr()
        return host.withCString { cstr in
            inet_pton(AF_INET6, cstr, &addr) == 1
        }
    }
}

// MARK: - Local conversation models

enum PhoneLocalSyncState: String, Codable, Equatable, Sendable {
    case localOnly = "local_only"
    case pendingSync = "pending_sync"
    case synced
}

enum PhoneLocalRole: String, Codable, Equatable, Sendable {
    case user
    case assistant
}

struct PhoneLocalMessage: Codable, Identifiable, Equatable, Sendable {
    var id: String { clientMessageID }

    let clientMessageID: String
    let role: PhoneLocalRole
    var content: String
    let createdAt: String
    var synced: Bool

    enum CodingKeys: String, CodingKey {
        case clientMessageID = "client_message_id"
        case role
        case content
        case createdAt = "created_at"
        case synced
    }

    init(
        clientMessageID: String = UUID().uuidString,
        role: PhoneLocalRole,
        content: String,
        createdAt: String = TimestampFormatter.iso(),
        synced: Bool = false
    ) {
        self.clientMessageID = clientMessageID
        self.role = role
        self.content = content
        self.createdAt = createdAt
        self.synced = synced
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        let rawID = try c.decode(String.self, forKey: .clientMessageID)
        guard !rawID.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty else {
            throw DecodingError.dataCorruptedError(
                forKey: .clientMessageID,
                in: c,
                debugDescription: "Empty client_message_id."
            )
        }
        clientMessageID = rawID
        let rawRole: String = c.kindly(.role) ?? PhoneLocalRole.assistant.rawValue
        role = PhoneLocalRole(rawValue: rawRole) ?? .assistant
        content = c.kindly(.content) ?? ""
        createdAt = c.kindly(.createdAt) ?? ""
        synced = c.kindly(.synced) ?? false
    }
}

struct PhoneLocalEndpoint: Codable, Identifiable, Equatable, Sendable {
    let id: String
    var name: String
    var endpointProtocol: AgentInfo.EndpointProtocol
    var baseURL: String
    var modelID: String
    var modelLabel: String

    enum CodingKeys: String, CodingKey {
        case id
        case name
        case endpointProtocol = "protocol"
        case baseURL = "base_url"
        case modelID = "model_id"
        case modelLabel = "model_label"
    }

    init(
        id: String = PhoneLocalBackendID.endpointPrefix + UUID().uuidString,
        name: String,
        endpointProtocol: AgentInfo.EndpointProtocol,
        baseURL: String,
        modelID: String,
        modelLabel: String? = nil
    ) {
        self.id = id
        self.name = name.trimmingCharacters(in: .whitespacesAndNewlines)
        self.endpointProtocol = endpointProtocol
        self.baseURL = PhoneEndpointURL.validate(baseURL) ?? baseURL.trimmingCharacters(in: .whitespacesAndNewlines)
        let cleanModel = PhoneLocalBackendID.sanitizedModelID(modelID) ?? ""
        self.modelID = cleanModel
        let trimmedLabel = modelLabel?.trimmingCharacters(in: .whitespacesAndNewlines) ?? ""
        if !trimmedLabel.isEmpty {
            self.modelLabel = trimmedLabel
        } else if !self.name.isEmpty, !cleanModel.isEmpty {
            self.modelLabel = "\(self.name), \(cleanModel)"
        } else {
            self.modelLabel = cleanModel.isEmpty ? self.name : cleanModel
        }
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        let rawID = try c.decode(String.self, forKey: .id)
        guard !rawID.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty else {
            throw DecodingError.dataCorruptedError(
                forKey: .id,
                in: c,
                debugDescription: "Empty endpoint id."
            )
        }
        id = rawID
        name = (c.kindly(.name) ?? "").trimmingCharacters(in: .whitespacesAndNewlines)
        let rawProto: String = c.kindly(.endpointProtocol) ?? AgentInfo.EndpointProtocol.openai.rawValue
        endpointProtocol = AgentInfo.EndpointProtocol(rawValue: rawProto) ?? .openai
        let rawURL: String = c.kindly(.baseURL) ?? ""
        baseURL = PhoneEndpointURL.validate(rawURL) ?? ""
        let rawModel: String = c.kindly(.modelID) ?? ""
        modelID = PhoneLocalBackendID.sanitizedModelID(rawModel) ?? ""
        let rawLabel: String = c.kindly(.modelLabel) ?? ""
        if !rawLabel.isEmpty {
            modelLabel = rawLabel
        } else if !name.isEmpty, !modelID.isEmpty {
            modelLabel = "\(name), \(modelID)"
        } else {
            modelLabel = modelID.isEmpty ? name : modelID
        }
    }

    /// Account identifier used inside `PhoneEndpointKeychain`.
    var keyAccount: String { id }

    var host: String? {
        PhoneEndpointURL.host(of: baseURL)
    }

    var isValid: Bool {
        PhoneLocalBackendID.isValidEndpointID(id)
            && !name.isEmpty
            && !modelID.isEmpty
            && PhoneEndpointURL.validate(baseURL) != nil
    }
}

struct PhoneLocalSession: Codable, Identifiable, Equatable, Sendable {
    var id: String { clientSessionID }

    let clientSessionID: String
    var title: String
    var backendID: String
    var modelID: String
    var modelLabel: String?
    let createdAt: String
    var updatedAt: String
    var messages: [PhoneLocalMessage]
    var syncState: PhoneLocalSyncState
    var remoteSessionID: String?
    var deletedOnMac: Bool

    enum CodingKeys: String, CodingKey {
        case clientSessionID = "client_session_id"
        case title
        case backendID = "backend_id"
        case modelID = "model_id"
        case modelLabel = "model_label"
        case createdAt = "created_at"
        case updatedAt = "updated_at"
        case messages
        case syncState = "sync_state"
        case remoteSessionID = "remote_session_id"
        case deletedOnMac = "deleted_on_mac"
    }

    init(
        clientSessionID: String = UUID().uuidString,
        title: String,
        backendID: String = PhoneLocalBackendID.appleFoundation,
        modelID: String = PhoneLocalBackendID.appleFoundation,
        modelLabel: String? = Copy.PhoneLocal.appleModelName,
        createdAt: String = TimestampFormatter.iso(),
        updatedAt: String? = nil,
        messages: [PhoneLocalMessage] = [],
        syncState: PhoneLocalSyncState = .localOnly,
        remoteSessionID: String? = nil,
        deletedOnMac: Bool = false
    ) {
        self.clientSessionID = clientSessionID
        self.title = title
        self.backendID = backendID
        if PhoneLocalBackendID.isAppleFoundation(backendID) {
            self.modelID = PhoneLocalBackendID.sanitizedModelID(modelID) ?? PhoneLocalBackendID.appleFoundation
        } else {
            self.modelID = PhoneLocalBackendID.sanitizedModelID(modelID) ?? ""
        }
        self.modelLabel = modelLabel
        self.createdAt = createdAt
        self.updatedAt = updatedAt ?? createdAt
        self.messages = messages
        self.syncState = syncState
        self.remoteSessionID = remoteSessionID
        self.deletedOnMac = deletedOnMac
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        let rawID = try c.decode(String.self, forKey: .clientSessionID)
        guard !rawID.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty else {
            throw DecodingError.dataCorruptedError(
                forKey: .clientSessionID,
                in: c,
                debugDescription: "Empty client_session_id."
            )
        }
        clientSessionID = rawID
        title = c.kindly(.title) ?? ""
        let decodedBackend: String = c.kindly(.backendID) ?? PhoneLocalBackendID.appleFoundation
        backendID = decodedBackend
        let rawModel: String? = c.kindly(.modelID)
        if PhoneLocalBackendID.isAppleFoundation(decodedBackend) {
            modelID = rawModel.flatMap(PhoneLocalBackendID.sanitizedModelID) ?? PhoneLocalBackendID.appleFoundation
        } else {
            modelID = rawModel.flatMap(PhoneLocalBackendID.sanitizedModelID) ?? ""
        }
        modelLabel = c.kindly(.modelLabel)
        let decodedCreated: String = c.kindly(.createdAt) ?? ""
        createdAt = decodedCreated
        updatedAt = c.kindly(.updatedAt) ?? decodedCreated
        messages = c.contains(.messages) ? try c.decode([PhoneLocalMessage].self, forKey: .messages) : []
        let rawSync: String = c.kindly(.syncState) ?? PhoneLocalSyncState.localOnly.rawValue
        syncState = PhoneLocalSyncState(rawValue: rawSync) ?? .localOnly
        remoteSessionID = c.kindly(.remoteSessionID)
        deletedOnMac = c.kindly(.deletedOnMac) ?? false
    }

    var hasUnsyncedMessages: Bool {
        messages.contains { !$0.synced }
    }

    /// Matches `buildImportBatch()` so sessions without unsynced messages never stick a copy banner.
    var isPendingCopy: Bool {
        !deletedOnMac && hasUnsyncedMessages
    }

    /// Appends a message and flips `synced` or `local_only` to `pending_sync` unless deleted on Mac.
    mutating func appendMessage(_ message: PhoneLocalMessage) {
        if messages.contains(where: { $0.clientMessageID == message.clientMessageID }) {
            return
        }
        var unsynced = message
        unsynced.synced = false
        messages.append(unsynced)
        if !unsynced.createdAt.isEmpty {
            updatedAt = unsynced.createdAt
        }
        if !deletedOnMac {
            syncState = .pendingSync
        }
    }

    static func fallbackTitle(from message: String) -> String {
        let singleLine = message
            .split(whereSeparator: { $0.isWhitespace || $0.isNewline })
            .joined(separator: " ")
            .trimmingCharacters(in: .whitespacesAndNewlines)
        guard !singleLine.isEmpty else { return Copy.PhoneLocal.screenTitle }
        return singleLine.cut(to: 48)
    }
}

struct PhoneLocalDailyUsage: Codable, Equatable, Sendable {
    var day: String
    var messageCount: Int

    enum CodingKeys: String, CodingKey {
        case day
        case messageCount = "message_count"
    }

    init(day: String, messageCount: Int = 0) {
        self.day = day
        self.messageCount = max(0, messageCount)
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        day = c.kindly(.day) ?? ""
        messageCount = max(0, c.kindly(.messageCount) ?? 0)
    }

    static func dayKey(for date: Date = Date(), calendar: Calendar = .current) -> String {
        let parts = calendar.dateComponents([.year, .month, .day], from: date)
        let year = parts.year ?? 0
        let month = parts.month ?? 0
        let day = parts.day ?? 0
        return String(format: "%04d-%02d-%02d", year, month, day)
    }
}

struct PhoneLocalDocument: Codable, Equatable, Sendable {
    static let currentVersion = 1

    var version: Int
    var sessions: [PhoneLocalSession]
    var endpoints: [PhoneLocalEndpoint]
    var autoCopy: Bool
    var dailyUsage: [PhoneLocalDailyUsage]

    enum CodingKeys: String, CodingKey {
        case version
        case sessions
        case endpoints
        case autoCopy = "auto_copy"
        case dailyUsage = "daily_usage"
    }

    init(
        version: Int = Self.currentVersion,
        sessions: [PhoneLocalSession] = [],
        endpoints: [PhoneLocalEndpoint] = [],
        autoCopy: Bool = false,
        dailyUsage: [PhoneLocalDailyUsage] = []
    ) {
        self.version = version
        self.sessions = sessions
        self.endpoints = endpoints
        self.autoCopy = autoCopy
        self.dailyUsage = dailyUsage
    }

    init(from decoder: Decoder) throws {
        if let list = try? decoder.singleValueContainer().decode([PhoneLocalSession].self) {
            self.init(sessions: list)
            return
        }
        let c = try decoder.container(keyedBy: CodingKeys.self)
        guard !c.allKeys.isEmpty else {
            throw DecodingError.dataCorrupted(
                .init(codingPath: decoder.codingPath, debugDescription: "PhoneLocalDocument has no known keys.")
            )
        }
        let version: Int = c.kindly(.version) ?? PhoneLocalDocument.currentVersion
        let sessions = c.contains(.sessions) ? try c.decode([PhoneLocalSession].self, forKey: .sessions) : []
        let endpoints = c.contains(.endpoints) ? try c.decode([PhoneLocalEndpoint].self, forKey: .endpoints) : []
        let autoCopy: Bool = c.kindly(.autoCopy) ?? false
        let dailyUsage = c.contains(.dailyUsage) ? try c.decode([PhoneLocalDailyUsage].self, forKey: .dailyUsage) : []
        self.init(
            version: version,
            sessions: sessions,
            endpoints: endpoints,
            autoCopy: autoCopy,
            dailyUsage: dailyUsage
        )
    }
}

// MARK: - POST /api/sessions/import-phone payloads

/// Exact payload matching `extra="forbid"` on the Mac helper import route.
struct PhoneImportMessagePayload: Codable, Equatable, Sendable {
    let clientMessageID: String
    let role: PhoneLocalRole
    let content: String
    let createdAt: String

    enum CodingKeys: String, CodingKey {
        case clientMessageID = "client_message_id"
        case role
        case content
        case createdAt = "created_at"
    }
}

/// Exact payload matching `extra="forbid"` on the Mac helper import route.
struct PhoneImportSessionPayload: Codable, Equatable, Sendable {
    let clientSessionID: String
    let title: String
    let modelID: String
    let modelLabel: String
    let createdAt: String
    let updatedAt: String
    let messages: [PhoneImportMessagePayload]

    enum CodingKeys: String, CodingKey {
        case clientSessionID = "client_session_id"
        case title
        case modelID = "model_id"
        case modelLabel = "model_label"
        case createdAt = "created_at"
        case updatedAt = "updated_at"
        case messages
    }
}

struct PhoneImportRequest: Codable, Equatable, Sendable {
    let sessions: [PhoneImportSessionPayload]
}

struct PhoneImportBatch: Equatable, Sendable {
    let request: PhoneImportRequest
    let sentMessageIDs: [String: Set<String>]
}

struct PhoneImportResult: Codable, Equatable, Sendable {
    enum Status: String, Codable, Equatable, Sendable {
        case created
        case existing
        case deleted
        case updated
        case unknown
    }

    let clientSessionID: String
    let sessionID: String?
    let status: Status
    let messagesAdded: Int

    enum CodingKeys: String, CodingKey {
        case clientSessionID = "client_session_id"
        case sessionID = "session_id"
        case status
        case messagesAdded = "messages_added"
    }

    init(
        clientSessionID: String,
        sessionID: String? = nil,
        status: Status,
        messagesAdded: Int = 0
    ) {
        self.clientSessionID = clientSessionID
        self.sessionID = sessionID
        self.status = status
        self.messagesAdded = messagesAdded
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        clientSessionID = try c.decode(String.self, forKey: .clientSessionID)
        sessionID = c.kindly(.sessionID)
        let rawStatus: String = c.kindly(.status) ?? ""
        status = Status(rawValue: rawStatus) ?? .unknown
        messagesAdded = max(0, c.kindly(.messagesAdded) ?? 0)
    }
}

struct PhoneImportResponse: Codable, Equatable, Sendable {
    let imported: [PhoneImportResult]

    init(imported: [PhoneImportResult] = []) {
        self.imported = imported
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        imported = c.kindly(all: .imported)
    }
}
