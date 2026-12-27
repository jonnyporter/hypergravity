import Foundation

/// Supported Git hosting services for pull requests, issues, and publishing.
enum HostKind: String, Codable, CaseIterable, Equatable, Hashable, Sendable {
    case github, gitlab, forgejo, bitbucket

    var displayName: String {
        switch self {
        case .github: return "GitHub"
        case .gitlab: return "GitLab"
        case .forgejo: return "Forgejo"
        case .bitbucket: return "Bitbucket"
        }
    }

    var defaultCLI: String {
        switch self {
        case .github: return "gh"
        case .gitlab: return "glab"
        case .forgejo: return "tea"
        case .bitbucket: return ""
        }
    }
}

/// Host CLI detection and account state from `GET /api/project`.
struct ProjectHost: Codable, Equatable, Hashable, Sendable {
    func signInNote(_ service: HostKind) -> String {
        if service == .bitbucket { return Copy.PullRequest.bitbucketSignIn }
        let tool = cli.flatMap { $0.isEmpty ? nil : $0 } ?? service.defaultCLI
        return Copy.PullRequest.notSignedIn(host: service.displayName, command: "\(tool) auth login")
    }

    var kind: HostKind?
    var cli: String?
    var signedIn: Bool
    var account: String?
    var accounts: [String]

    enum CodingKeys: String, CodingKey {
        case kind, cli, account, accounts
        case signedIn = "signed_in"
    }

    init(
        kind: HostKind? = nil,
        cli: String? = nil,
        signedIn: Bool = false,
        account: String? = nil,
        accounts: [String] = []
    ) {
        self.kind = kind
        self.cli = cli
        self.signedIn = signedIn
        self.account = account
        self.accounts = accounts
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        kind = c.kindly(.kind)
        cli = c.kindly(.cli)
        signedIn = c.kindly(.signedIn) ?? false
        account = c.kindly(.account)
        accounts = c.kindly(all: .accounts)
    }
}

/// Ordered merge queue state returned under `GET /api/project` (`merge_queue`).
struct MergeQueue: Codable, Equatable, Sendable {
    enum Step: String, CaseIterable, Equatable, Hashable, Sendable {
        case wait, commit, compare
        case takeIn = "take_in"
        case check, merge, prove
    }

    struct Eligible: Codable, Equatable, Hashable, Identifiable, Sendable {
        let sessionID: String
        var title: String
        var why: String
        var tip: String
        var tree: String
        var parentBranch: String?
        var behind: Int

        var id: String { sessionID }

        enum CodingKeys: String, CodingKey {
            case title, why, tip, tree, behind
            case sessionID = "session_id"
            case parentBranch = "parent_branch"
        }

        init(
            sessionID: String,
            title: String = "",
            why: String = "checked",
            tip: String = "",
            tree: String = "",
            parentBranch: String? = nil,
            behind: Int = 0
        ) {
            self.sessionID = sessionID
            self.title = title
            self.why = why
            self.tip = tip
            self.tree = tree
            self.parentBranch = parentBranch
            self.behind = behind
        }

        init(from decoder: Decoder) throws {
            let c = try decoder.container(keyedBy: CodingKeys.self)
            sessionID = try c.decode(String.self, forKey: .sessionID)
            title = c.kindly(.title) ?? sessionID
            why = c.kindly(.why) ?? ""
            tip = c.kindly(.tip) ?? ""
            tree = c.kindly(.tree) ?? ""
            parentBranch = c.kindly(.parentBranch)
            behind = c.kindly(.behind) ?? 0
        }
    }

    struct Item: Codable, Equatable, Hashable, Identifiable, Sendable {
        let sessionID: String
        var title: String
        var place: Int
        let step: String
        var line: String
        var parentBranch: String?
        var resolveRound: Int

        var id: String { sessionID }
        var knownStep: Step? { Step(rawValue: step) }
        var isWaiting: Bool { step == Step.wait.rawValue || place > 1 }
        var isFinishing: Bool { step == Step.merge.rawValue || step == Step.prove.rawValue }

        enum CodingKeys: String, CodingKey {
            case title, place, step, line
            case sessionID = "session_id"
            case parentBranch = "parent_branch"
            case resolveRound = "resolve_round"
        }

        init(
            sessionID: String,
            title: String = "",
            place: Int = 1,
            step: String = Step.wait.rawValue,
            line: String = "",
            parentBranch: String? = nil,
            resolveRound: Int = 0
        ) {
            self.sessionID = sessionID
            self.title = title
            self.place = place
            self.step = step
            self.line = line
            self.parentBranch = parentBranch
            self.resolveRound = resolveRound
        }

        init(from decoder: Decoder) throws {
            let c = try decoder.container(keyedBy: CodingKeys.self)
            sessionID = try c.decode(String.self, forKey: .sessionID)
            title = c.kindly(.title) ?? sessionID
            place = c.kindly(.place) ?? 1
            step = c.kindly(.step) ?? ""
            line = c.kindly(.line) ?? ""
            parentBranch = c.kindly(.parentBranch)
            resolveRound = max(0, c.kindly(.resolveRound) ?? 0)
        }
    }

    var batchID: String?
    var autoResolve: Bool
    var eligible: [Eligible]
    var items: [Item]

    var isEmpty: Bool { eligible.isEmpty && items.isEmpty }

    enum CodingKeys: String, CodingKey {
        case eligible, items
        case batchID = "batch_id"
        case autoResolve = "auto_resolve"
    }

    init(
        batchID: String? = nil,
        autoResolve: Bool = true,
        eligible: [Eligible] = [],
        items: [Item] = []
    ) {
        self.batchID = batchID
        self.autoResolve = autoResolve
        self.eligible = eligible
        self.items = items
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        batchID = c.kindly(.batchID)
        autoResolve = c.kindly(.autoResolve) ?? true
        eligible = c.kindly(all: .eligible)
        items = c.kindly(all: .items)
    }

    /// Shows up to `limit` titles in the confirmation sheet and counts the rest.
    static func previewTitles(for eligible: [Eligible], limit: Int = 8) -> (shown: [String], moreCount: Int) {
        let capped = max(0, limit)
        let shown = eligible.prefix(capped).map(\.title)
        return (shown, max(0, eligible.count - shown.count))
    }

    /// Hours remaining until `autoTrashAt`, rounded up. Returns `nil` when missing or invalid.
    static func trashCountdownHours(autoTrashAt: String?, now: Date = Date()) -> Int? {
        guard let autoTrashAt, let target = TimestampFormatter.parse(autoTrashAt) else { return nil }
        let seconds = target.timeIntervalSince(now)
        if seconds <= 0 { return 0 }
        return Int(ceil(seconds / 3600))
    }
}

/// Request body for `POST /api/project/merge-all`.
struct MergeAllRequest: Encodable, Equatable, Sendable {
    struct SessionRef: Encodable, Equatable, Sendable {
        let id: String
        let tip: String
        let tree: String

        init(id: String, tip: String, tree: String) {
            self.id = id
            self.tip = tip
            self.tree = tree
        }

        init(_ eligible: MergeQueue.Eligible) {
            self.init(id: eligible.sessionID, tip: eligible.tip, tree: eligible.tree)
        }
    }

    let path: String
    let target: String
    let sessions: [SessionRef]
    var autoResolve: Bool

    enum CodingKeys: String, CodingKey {
        case path, target, sessions
        case autoResolve = "auto_resolve"
    }

    init(path: String, target: String, sessions: [SessionRef], autoResolve: Bool = true) {
        self.path = path
        self.target = target
        self.sessions = sessions
        self.autoResolve = autoResolve
    }
}

/// Response body from `POST /api/project/merge-all`.
struct MergeAllResponse: Decodable, Equatable, Sendable {
    let batchID: String
    var queued: [String]

    enum CodingKeys: String, CodingKey {
        case queued
        case batchID = "batch_id"
    }

    init(batchID: String, queued: [String] = []) {
        self.batchID = batchID
        self.queued = queued
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        batchID = try c.decode(String.self, forKey: .batchID)
        queued = c.kindly(all: .queued)
    }
}

/// Structured HTTP 409 payload from `POST /api/project/merge-all`.
struct MergeAllRefusal: Decodable, Equatable, Sendable {
    var detail: String
    var eligible: [MergeQueue.Eligible]
    var reasons: [String: String]

    enum CodingKeys: CodingKey {
        case detail, message, eligible, reasons
    }

    init(detail: String = "", eligible: [MergeQueue.Eligible] = [], reasons: [String: String] = [:]) {
        self.detail = detail
        self.eligible = eligible
        self.reasons = reasons
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        let inner = try? c.nestedContainer(keyedBy: CodingKeys.self, forKey: .detail)
        detail = c.kindly(.detail) ?? inner?.kindly(.message) ?? c.kindly(.message) ?? ""
        let innerEligible: [MergeQueue.Eligible] = inner?.kindly(all: .eligible) ?? []
        eligible = innerEligible.isEmpty ? c.kindly(all: .eligible) : innerEligible
        reasons = Self.decodeReasons(from: inner) ?? Self.decodeReasons(from: c) ?? [:]
    }

    private static func decodeReasons(from container: KeyedDecodingContainer<CodingKeys>?) -> [String: String]? {
        guard let container, let raw: [String: KindlyStringValue] = container.kindly(.reasons) else { return nil }
        var result: [String: String] = [:]
        for (key, value) in raw {
            if let text = value.value { result[key] = text }
        }
        return result
    }
}

private struct KindlyStringValue: Decodable {
    let value: String?
    init(from decoder: Decoder) throws { value = try? String(from: decoder) }
}

/// Error thrown when `POST /api/project/merge-all` refuses a batch with HTTP 409.
enum MergeAllError: LocalizedError, Equatable, Sendable {
    case refused(MergeAllRefusal)

    var errorDescription: String? {
        switch self {
        case let .refused(refusal):
            return refusal.detail.isEmpty ? Copy.Row.changedMeanwhile : refusal.detail
        }
    }
}

/// Response body from `DELETE /api/project/merge-all`.
struct CancelMergeResponse: Decodable, Equatable, Sendable {
    var cancelled: [String]
    var finishing: [String]

    enum CodingKeys: CodingKey {
        case cancelled, finishing
    }

    init(cancelled: [String] = [], finishing: [String] = []) {
        self.cancelled = cancelled
        self.finishing = finishing
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        cancelled = c.kindly(all: .cancelled)
        finishing = c.kindly(all: .finishing)
    }
}

/// Step 4 merge-queue and rule fields decoded kindly from `GET` or `PATCH /api/project`.
struct ProjectMergeSnapshot: Decodable, Equatable, Sendable {
    var savedViews: [SavedView]?
    let path: String
    var target: String?
    /// `nil` on older helpers that do not expose merge queues.
    var mergeQueue: MergeQueue?
    /// Distinguishes an older helper (false) from an explicit `null` disabling auto-trash (true, nil hours).
    var hasAutoTrashSetting: Bool
    var autoTrashHours: Int?
    var stripAgentNames: Bool?
    var fetchBeforeMerge: Bool?
    var host: ProjectHost?
    /// Landed piece ID mapped to its scheduled Trash ISO timestamp.
    var pieceAutoTrashAt: [String: String]

    enum CodingKeys: String, CodingKey {
        case savedViews = "saved_views"
        case path, target, host, pieces
        case mergeQueue = "merge_queue"
        case autoTrashHours = "auto_trash_hours"
        case stripAgentNames = "strip_agent_names"
        case fetchBeforeMerge = "fetch_before_merge"
    }

    private struct PieceTrashEntry: Decodable {
        let id: String
        let autoTrashAt: String?

        enum CodingKeys: String, CodingKey {
            case id
            case autoTrashAt = "auto_trash_at"
        }

        init(from decoder: Decoder) throws {
            let c = try decoder.container(keyedBy: CodingKeys.self)
            id = try c.decode(String.self, forKey: .id)
            autoTrashAt = c.kindly(.autoTrashAt)
        }
    }

    init(
        path: String,
        target: String? = nil,
        mergeQueue: MergeQueue? = nil,
        hasAutoTrashSetting: Bool = false,
        autoTrashHours: Int? = nil,
        stripAgentNames: Bool? = nil,
        fetchBeforeMerge: Bool? = nil,
        host: ProjectHost? = nil,
        pieceAutoTrashAt: [String: String] = [:]
    ) {
        self.path = path
        self.target = target
        self.mergeQueue = mergeQueue
        self.hasAutoTrashSetting = hasAutoTrashSetting
        self.autoTrashHours = autoTrashHours
        self.stripAgentNames = stripAgentNames
        self.fetchBeforeMerge = fetchBeforeMerge
        self.host = host
        self.pieceAutoTrashAt = pieceAutoTrashAt
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        path = try c.decode(String.self, forKey: .path)
        target = c.kindly(.target)
        mergeQueue = c.kindly(.mergeQueue)
        if c.contains(.autoTrashHours) {
            if (try? c.decodeNil(forKey: .autoTrashHours)) == true {
                hasAutoTrashSetting = true
                autoTrashHours = nil
            } else if let hours: Int = c.kindly(.autoTrashHours), hours >= 1 {
                hasAutoTrashSetting = true
                autoTrashHours = hours
            } else {
                hasAutoTrashSetting = false
                autoTrashHours = nil
            }
        } else {
            hasAutoTrashSetting = false
            autoTrashHours = nil
        }
        stripAgentNames = c.kindly(.stripAgentNames)
        savedViews = c.kindly(.savedViews)
        fetchBeforeMerge = c.kindly(.fetchBeforeMerge)
        host = c.kindly(.host)
        let entries: [PieceTrashEntry] = c.kindly(all: .pieces)
        var trashMap: [String: String] = [:]
        for entry in entries {
            if let at = entry.autoTrashAt, !at.isEmpty { trashMap[entry.id] = at }
        }
        pieceAutoTrashAt = trashMap
    }
}

/// Only changed fields are encoded for Step 4 `PATCH /api/project` rules.
struct ProjectMergeRulesChange: Encodable, Equatable, Sendable {
    enum AutoTrashUpdate: Equatable, Sendable {
        case unchanged
        case disable
        case hours(Int)
    }

    enum RevokeHooks: Encodable, Equatable, Sendable {
        case all
        case named([String])

        func encode(to encoder: Encoder) throws {
            var c = encoder.singleValueContainer()
            switch self {
            case .all: try c.encode("all")
            case let .named(names): try c.encode(names)
            }
        }
    }

    var fetchBeforeMerge: Bool?
    var autoTrashHours: AutoTrashUpdate
    var stripAgentNames: Bool?
    var hostKind: HostKind?
    var hostAccount: String?
    var saveView: SavedView?
    var forgetView: SavedView?
    var revokeHooks: RevokeHooks?

    enum CodingKeys: String, CodingKey {
        case fetchBeforeMerge = "fetch_before_merge"
        case autoTrashHours = "auto_trash_hours"
        case stripAgentNames = "strip_agent_names"
        case hostKind = "host_kind"
        case hostAccount = "host_account"
        case saveView = "save_view"
        case forgetView = "forget_view"
        case revokeHooks = "revoke_hooks"
    }

    init(
        fetchBeforeMerge: Bool? = nil,
        autoTrashHours: AutoTrashUpdate = .unchanged,
        stripAgentNames: Bool? = nil,
        hostKind: HostKind? = nil,
        hostAccount: String? = nil,
        revokeHooks: RevokeHooks? = nil
    ) {
        self.fetchBeforeMerge = fetchBeforeMerge
        self.autoTrashHours = autoTrashHours
        self.stripAgentNames = stripAgentNames
        self.hostKind = hostKind
        self.hostAccount = hostAccount
        self.revokeHooks = revokeHooks
    }

    func validate() throws {
        if case let .hours(value) = autoTrashHours, value < 1 {
            throw APIError.serverError(statusCode: 400, message: Copy.Screen.labelAutoTrashIntervalMustBeAtLeast)
        }
    }

    func encode(to encoder: Encoder) throws {
        var c = encoder.container(keyedBy: CodingKeys.self)
        try c.encodeIfPresent(saveView, forKey: .saveView)
        try c.encodeIfPresent(forgetView, forKey: .forgetView)
        if let fetchBeforeMerge { try c.encode(fetchBeforeMerge, forKey: .fetchBeforeMerge) }
        switch autoTrashHours {
        case .unchanged: break
        case .disable: try c.encodeNil(forKey: .autoTrashHours)
        case let .hours(value): try c.encode(value, forKey: .autoTrashHours)
        }
        if let stripAgentNames { try c.encode(stripAgentNames, forKey: .stripAgentNames) }
        if let hostKind { try c.encode(hostKind, forKey: .hostKind) }
        if let hostAccount { try c.encode(hostAccount, forKey: .hostAccount) }
        if let revokeHooks { try c.encode(revokeHooks, forKey: .revokeHooks) }
    }
}

/// Request body for Mac-only `POST /api/project/publish`.
struct PublishProjectRequest: Encodable, Equatable, Sendable {
    enum Visibility: String, Codable, Sendable {
        case `private`, `public`
    }

    let path: String
    let name: String
    let visibility: Visibility
    var hostAccount: String?

    enum CodingKeys: String, CodingKey {
        case path, name, visibility
        case hostAccount = "host_account"
    }

    init(path: String, name: String, visibility: Visibility, hostAccount: String? = nil) {
        self.path = path
        self.name = name
        self.visibility = visibility
        self.hostAccount = hostAccount
    }
}

/// Response body from `POST /api/project/publish`.
struct PublishProjectResponse: Decodable, Equatable, Sendable {
    var url: String?
    var remote: String?
    var host: HostKind?
    var name: String?
    var visibility: String?

    enum CodingKeys: CodingKey {
        case url, remote, host, name, visibility
    }

    init(url: String? = nil, remote: String? = nil, host: HostKind? = nil, name: String? = nil, visibility: String? = nil) {
        self.url = url
        self.remote = remote
        self.host = host
        self.name = name
        self.visibility = visibility
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        url = c.kindly(.url)
        remote = c.kindly(.remote)
        host = c.kindly(.host)
        name = c.kindly(.name)
        visibility = c.kindly(.visibility)
    }
}

/// Project merge-queue endpoints. `WorkCalls.swift` conforms `APIClient`.
protocol MergeQueueHelper: AnyObject, Sendable {
    func fetchProjectMerge(path: String) async throws -> ProjectMergeSnapshot
    func changeProjectMergeRules(_ change: ProjectMergeRulesChange, path: String) async throws -> ProjectMergeSnapshot
    func startMergeAll(_ request: MergeAllRequest) async throws -> MergeAllResponse
    func cancelMergeAll(path: String, batchID: String) async throws -> CancelMergeResponse
    func publishProject(_ request: PublishProjectRequest) async throws -> PublishProjectResponse
}
