import Foundation

/// The helper's own settings, which only this Mac may read and change.
struct HelperSettings: Codable, Equatable, Sendable {
    let version: String
    let startedBy: String?
    let port: Int
    let defaultWorkspace: String
    let defaultModel: String
    let lmStudioURL: String
    let relayEnabled: Bool
    let relayConnected: Bool

    enum CodingKeys: String, CodingKey {
        case version, port
        case startedBy = "started_by"
        case defaultWorkspace = "default_workspace"
        case defaultModel = "default_model"
        case lmStudioURL = "lm_studio_url"
        case relayEnabled = "relay_enabled"
        case relayConnected = "relay_connected"
    }
}

/// Only what is set is changed.
struct HelperSettingsChange: Encodable, Sendable {
    var defaultWorkspace: String?
    var defaultModel: String?
    var lmStudioURL: String?
    var relayEnabled: Bool?

    enum CodingKeys: String, CodingKey {
        case defaultWorkspace = "default_workspace"
        case defaultModel = "default_model"
        case lmStudioURL = "lm_studio_url"
        case relayEnabled = "relay_enabled"
    }
}

struct PendingWork: Decodable, Equatable, Sendable {
    let approvals: [ApprovalRequest]
    let questions: [UserQuestion]
}

struct PresenceUpdate: Encodable, Equatable, Sendable {
    let active: Bool
    let sessionID: String?
    let idleSeconds: Double?

    enum CodingKeys: String, CodingKey {
        case active
        case sessionID = "session_id"
        case idleSeconds = "idle_seconds"
    }

    init(active: Bool, sessionID: String? = nil, idleSeconds: Double? = nil) {
        self.active = active
        self.sessionID = sessionID
        self.idleSeconds = idleSeconds.map { max(0, $0) }
    }
}

struct PresenceResponse: Decodable, Equatable, Sendable {
    let ok: Bool
    let ttlSeconds: Int

    enum CodingKeys: String, CodingKey {
        case ok
        case ttlSeconds = "ttl_seconds"
    }
}

struct ModelLoading: Decodable, Equatable, Sendable {
    let modelID: String
    let progress: Double

    enum CodingKeys: String, CodingKey {
        case progress
        case modelID = "model_id"
    }
}

/// How starting LM Studio's server went.
enum LMStudioStart: String, Decodable, Sendable {
    case running, started, remote, missing, failed
}

private struct Answer<Value: Decodable>: Decodable { let status: Value }

extension APIClient {
    func fetchPending() async throws -> PendingWork {
        try await send(method: "GET", path: "/api/pending", timeout: 10)
    }

    func reportPresence(_ update: PresenceUpdate, timeout: TimeInterval = 10) async throws -> PresenceResponse {
        try await send(method: "POST", path: "/api/presence", body: update, timeout: timeout)
    }

    func fetchHelperSettings() async throws -> HelperSettings {
        try await send(method: "GET", path: "/api/settings", timeout: 10)
    }

    func changeHelperSettings(_ change: HelperSettingsChange) async throws -> HelperSettings {
        try await send(method: "PATCH", path: "/api/settings", body: change, timeout: 15)
    }

    func fetchPhones() async throws -> PairedPhones {
        try await send(method: "GET", path: "/api/devices", timeout: 10)
    }

    /// Its connections have ended when this returns, and it cannot come back without a new code.
    func removePhone(id: String) async throws {
        let _: Answer<String> = try await send(method: "DELETE", path: "/api/devices/\(id)", timeout: 10)
    }

    /// For one phone. Codes from before stay good until they are used or their time is over.
    func makePairingCode() async throws -> PairingCode {
        try await send(method: "POST", path: "/api/pairing", timeout: 15)
    }

    /// Codes that nobody has used are good for nothing any more.
    func forgetPairingCodes() async throws {
        let _: Answer<String> = try await send(method: "DELETE", path: "/api/pairing", timeout: 10)
    }

    /// Starts over: every phone, every code and the key of this app stop working. The new one is in
    /// the settings file, not in the answer.
    func endAllPairings() async throws {
        let _: Answer<String> = try await send(method: "POST", path: "/api/pairing/rotate", timeout: 20)
    }

    func startLMStudio() async throws -> LMStudioStart {
        let answer: Answer<LMStudioStart> = try await send(method: "POST", path: "/api/lmstudio/start", timeout: 30)
        return answer.status
    }

    func fetchLoading() async throws -> ModelLoading? {
        struct Loading: Decodable { let loading: ModelLoading? }
        let answer: Loading = try await send(method: "GET", path: "/api/models/loading", timeout: 10)
        return answer.loading
    }

    func cancelLoading() async throws {
        struct Stopped: Decodable { let stopped: Bool }
        let _: Stopped = try await send(method: "POST", path: "/api/models/load/cancel", timeout: 10)
    }
}
