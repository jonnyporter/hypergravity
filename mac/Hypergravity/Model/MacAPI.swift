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

/// A phone that was heard from since the helper started.
struct SeenPhone: Codable, Equatable, Sendable {
    let route: String
    let connected: Bool

    var place: String {
        switch route {
        case "tailscale": return "Through Tailscale"
        case "relay": return "Through the relay"
        default: return "On the same network"
        }
    }
}

struct PendingWork: Decodable, Equatable, Sendable {
    let approvals: [ApprovalRequest]
    let questions: [UserQuestion]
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

    func fetchHelperSettings() async throws -> HelperSettings {
        try await send(method: "GET", path: "/api/settings", timeout: 10)
    }

    func changeHelperSettings(_ change: HelperSettingsChange) async throws -> HelperSettings {
        try await send(method: "PATCH", path: "/api/settings", body: change, timeout: 15)
    }

    func fetchPhones() async throws -> [SeenPhone] {
        struct Phones: Decodable { let clients: [SeenPhone] }
        let answer: Phones = try await send(method: "GET", path: "/api/clients", timeout: 10)
        return answer.clients
    }

    /// Ends every pairing. The new secrets are in the settings file, not in the answer.
    func makeNewPairingCode() async throws {
        let _: Answer<String> = try await send(method: "POST", path: "/api/pairing/rotate", timeout: 20)
    }

    func fetchPairingAddresses() async throws -> PairingAddresses {
        try await send(method: "GET", path: "/api/pairing", timeout: 15)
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
