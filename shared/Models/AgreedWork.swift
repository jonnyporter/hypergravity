import Foundation

/// One earlier attempt that failed, kept alongside the agreed goal so the next agent avoids it.
struct FailedTry: Codable, Equatable, Hashable, Identifiable, Sendable {
    let id: String
    var at: String
    var agentID: String
    var summary: String
    var reason: String
    var files: [String]
    var kind: String

    enum CodingKeys: String, CodingKey {
        case id, at, summary, reason, files, kind
        case agentID = "agent_id"
    }

    init(
        id: String,
        at: String = "",
        agentID: String = "",
        summary: String = "",
        reason: String = "",
        files: [String] = [],
        kind: String = ""
    ) {
        self.id = id
        self.at = at
        self.agentID = agentID
        self.summary = summary
        self.reason = reason
        self.files = files
        self.kind = kind
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        id = try c.decode(String.self, forKey: .id)
        at = c.kindly(.at) ?? ""
        agentID = c.kindly(.agentID) ?? ""
        summary = c.kindly(.summary) ?? ""
        reason = c.kindly(.reason) ?? ""
        files = c.kindly(all: .files)
        kind = c.kindly(.kind) ?? ""
    }
}

/// The pinned goal, decisions, boundaries, chosen checks, and failed tries for a session.
struct Agreed: Codable, Equatable, Sendable {
    var goal: String
    var decisions: [String]
    var boundaries: [String]
    var checks: [String]
    var revision: Int
    var updatedAt: String
    var failedTries: [FailedTry]

    var isEmpty: Bool {
        goal.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty
            && decisions.isEmpty
            && boundaries.isEmpty
            && checks.isEmpty
            && failedTries.isEmpty
    }

    enum CodingKeys: String, CodingKey {
        case goal, decisions, boundaries, checks, revision
        case updatedAt = "updated_at"
        case failedTries = "failed_tries"
    }

    init(
        goal: String = "",
        decisions: [String] = [],
        boundaries: [String] = [],
        checks: [String] = [],
        revision: Int = 1,
        updatedAt: String = "",
        failedTries: [FailedTry] = []
    ) {
        self.goal = goal
        self.decisions = decisions
        self.boundaries = boundaries
        self.checks = checks
        self.revision = revision
        self.updatedAt = updatedAt
        self.failedTries = failedTries
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        goal = c.kindly(.goal) ?? ""
        decisions = c.kindly(all: .decisions)
        boundaries = c.kindly(all: .boundaries)
        checks = c.kindly(all: .checks)
        revision = c.kindly(.revision) ?? 1
        updatedAt = c.kindly(.updatedAt) ?? ""
        failedTries = c.kindly(all: .failedTries)
    }
}

/// Fields sent to `PATCH /api/sessions/{id}/agreed`.
struct AgreedUpdate: Encodable, Equatable, Sendable {
    var goal: String?
    var decisions: [String]?
    var boundaries: [String]?
    var checks: [String]?
    var revision: Int
    var clearFailedTryID: String?

    enum CodingKeys: String, CodingKey {
        case goal, decisions, boundaries, checks, revision
        case clearFailedTryID = "clear_failed_try_id"
    }

    init(
        goal: String? = nil,
        decisions: [String]? = nil,
        boundaries: [String]? = nil,
        checks: [String]? = nil,
        revision: Int,
        clearFailedTryID: String? = nil
    ) {
        self.goal = goal
        self.decisions = decisions
        self.boundaries = boundaries
        self.checks = checks
        self.revision = revision
        self.clearFailedTryID = clearFailedTryID
    }
}

/// Talks to `/api/sessions/{id}/agreed`. `AgreedWork` depends only on this protocol so tests can
/// supply a fake helper.
protocol AgreedHelper: AnyObject, Sendable {
    func fetchAgreed(sessionID: String) async throws -> Agreed
    func updateAgreed(sessionID: String, _ update: AgreedUpdate) async throws -> Agreed
}

/// Loads and saves the agreed store for one session.
@MainActor
final class AgreedWork: ObservableObject {
    @Published private(set) var agreed: Agreed?
    @Published private(set) var isSaving = false
    @Published var problem: String?
    /// True when talking to an older helper that does not expose `/agreed`.
    @Published private(set) var isUnsupported = false

    let sessionID: String
    private let client: any AgreedHelper
    /// Guards against older `look()` replies overwriting newer `look()` or `save()` state.
    private var clock: UInt64 = 0

    init(sessionID: String, client: any AgreedHelper) {
        self.sessionID = sessionID
        self.client = client
    }

    func look() async {
        await refresh(clearsProblem: true)
    }

    private func refresh(clearsProblem: Bool) async {
        clock &+= 1
        let started = clock
        do {
            let fresh = try await client.fetchAgreed(sessionID: sessionID)
            guard clock == started, !isSaving else { return }
            isUnsupported = false
            if fresh != agreed { agreed = fresh }
            if clearsProblem { problem = nil }
        } catch {
            guard !error.isCancellation, clock == started, !isSaving else { return }
            if let code = (error as? APIError)?.statusCode, code == 404 || code == 405 {
                isUnsupported = true
                agreed = nil
                if clearsProblem { problem = nil }
                return
            }
            if clearsProblem { problem = error.localizedDescription }
        }
    }

    /// Returns false on error so editors keep unsaved draft text.
    @discardableResult
    func save(_ update: AgreedUpdate) async -> Bool {
        guard !isSaving else { return false }
        clock &+= 1
        isSaving = true
        var didSave = false
        var needsConflictRefresh = false
        do {
            let saved = try await client.updateAgreed(sessionID: sessionID, update)
            clock &+= 1
            agreed = saved
            problem = nil
            didSave = true
        } catch {
            if !error.isCancellation {
                problem = error.localizedDescription
                needsConflictRefresh = (error as? APIError)?.statusCode == 409
            }
        }
        isSaving = false
        if needsConflictRefresh {
            await refresh(clearsProblem: false)
        }
        return didSave
    }

    @discardableResult
    func clearFailedTry(id: String) async -> Bool {
        guard let agreed else { return false }
        return await save(AgreedUpdate(revision: agreed.revision, clearFailedTryID: id))
    }
}
