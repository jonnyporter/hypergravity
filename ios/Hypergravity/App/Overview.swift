import Foundation

/// What a session waits for, so the home screen can say it without opening the session.
enum SessionNeed: Equatable {
    case approval(ApprovalRequest)
    case question(UserQuestion)

    var approval: ApprovalRequest? {
        if case let .approval(approval) = self { return approval }
        return nil
    }

    var question: UserQuestion? {
        if case let .question(question) = self { return question }
        return nil
    }

    var id: String {
        switch self {
        case let .approval(approval): return approval.id
        case let .question(question): return question.id
        }
    }
}

/// A model on its way into the Mac's memory.
struct ModelLoad: Equatable {
    enum Phase: Equatable {
        case running
        case done
        case stopped
        case failed(String)
    }

    let modelID: String
    let contextLength: Int
    /// 0...1, or `nil` while the Mac has not said.
    var progress: Double?
    /// Names of the models that make room for it.
    var makesRoom: [String] = []
    /// Whether the helper on the Mac can stop a load. Older ones cannot.
    var canStop = false
    var phase: Phase = .running

    /// The helper starts with small numbers of its own before the Mac reports any.
    static func real(_ progress: Double?) -> Double? {
        progress.flatMap { $0 > 0.05 ? $0 : nil }
    }
}

// MARK: - Calls that newer helpers answer

extension APIClient {
    struct Pending: Decodable, Sendable {
        let approvals: [ApprovalRequest]
        let questions: [UserQuestion]
    }

    struct Loading: Decodable, Sendable {
        struct Model: Decodable, Sendable {
            let modelID: String
            let contextLength: Int
            let progress: Double

            enum CodingKeys: String, CodingKey {
                case modelID = "model_id"
                case contextLength = "context_length"
                case progress
            }
        }

        let loading: Model?
    }

    private struct Stopped: Decodable, Sendable { let stopped: Bool }

    /// Everything that waits for an answer, over all sessions.
    func fetchPending() async throws -> Pending {
        try await send(method: "GET", path: "/api/pending", timeout: 15)
    }

    func fetchLoading() async throws -> Loading.Model? {
        let answer: Loading = try await send(method: "GET", path: "/api/models/loading", timeout: 10)
        return answer.loading
    }

    func stopLoading() async throws -> Bool {
        let answer: Stopped = try await send(method: "POST", path: "/api/models/load/cancel", timeout: 10)
        return answer.stopped
    }

    /// How long a small question to the Mac takes on the way in use, in milliseconds.
    func roundTrip() async throws -> Int {
        var best = Int.max
        // The first one may still have to open the connection.
        for _ in 0..<3 {
            let start = ContinuousClock.now
            switch activeRoute() {
            case .wormhole:
                _ = try await verifyWormholeRoute(timeout: 6)
            case .lan, .tailscale:
                guard let base = activeBaseURL() else { throw APIError.notConfigured }
                _ = try await healthCheck(baseURL: base, timeout: 3)
            }
            let time = start.duration(to: .now).components
            best = min(best, Int(time.seconds) * 1000 + Int(time.attoseconds / 1_000_000_000_000_000))
        }
        return max(best, 1)
    }
}

extension APIError {
    /// The helper on the Mac is older than this call.
    var isUnknownCall: Bool { statusCode == 404 || statusCode == 405 }
}
