import Foundation

/// Filter views for `GET /api/project/requests`.
enum RequestView: String, Codable, CaseIterable, Sendable {
    case mine, review, open

    var title: String {
        switch self {
        case .mine: return Copy.PullRequest.filterMine
        case .review: return Copy.PullRequest.filterReview
        case .open: return Copy.PullRequest.filterOpen
        }
    }
}

/// Explicit pull request mutations sent to `POST /api/sessions/{id}/request/{action}`.
enum PullRequestAction: String, CaseIterable, Sendable {
    case merge, squash, ready, close, reopen, reply, reviewers, watch
    case autoMerge = "auto_merge"
    case updateBase = "update_base"

    /// Head-state mutations must bind to an exact commit SHA before leaving the client.
    var requiresHeadSHA: Bool {
        switch self {
        case .merge, .squash, .ready, .close, .reopen, .autoMerge, .updateBase:
            return true
        case .reply, .reviewers, .watch:
            return false
        }
    }
}

/// Drafted commit, branch, or pull request text from `POST /api/sessions/{id}/git/draft`.
struct TextDraft: Codable, Equatable, Sendable {
    enum Kind: String, Codable, Sendable {
        case commit
        case pullRequest = "pull_request"
        case branch
    }

    enum Source: String, Codable, Sendable {
        case local, agent, git
    }

    var title: String
    var body: String
    var source: Source?

    enum CodingKeys: CodingKey {
        case title, body, source
    }

    init(title: String = "", body: String = "", source: Source? = nil) {
        self.title = title
        self.body = body
        self.source = source
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        title = c.kindly(.title) ?? ""
        body = c.kindly(.body) ?? ""
        source = c.kindly(.source)
    }
}

/// Summary row for a pull request in `GET /api/project/requests` and `GET /api/sessions/{id}/request`.
struct PullRequestSummary: Codable, Equatable, Hashable, Identifiable, Sendable {
    let number: Int
    var title: String
    var url: String
    var state: String
    var isDraft: Bool
    var failed: Int
    var waitsFor: String?
    var unresolvedComments: Int
    var base: String?
    var headSHA: String?
    var body: String?
    var author: String?
    var host: HostKind?
    var updatedAt: String?

    var id: Int { number }
    var safeURL: URL? { WorkSteps.safeHTTPSURL(url) }

    enum CodingKeys: String, CodingKey {
        case number, title, url, state, failed, base, body, author, host
        case isDraft = "is_draft"
        case waitsFor = "waits_for"
        case unresolvedComments = "unresolved_comments"
        case headSHA = "head_sha"
        case updatedAt = "updated_at"
    }

    init(
        number: Int,
        title: String = "",
        url: String = "",
        state: String = "open",
        isDraft: Bool = false,
        failed: Int = 0,
        waitsFor: String? = nil,
        unresolvedComments: Int = 0,
        base: String? = nil,
        headSHA: String? = nil,
        body: String? = nil,
        author: String? = nil,
        host: HostKind? = nil,
        updatedAt: String? = nil
    ) {
        self.number = number
        self.title = title
        self.url = url
        self.state = state
        self.isDraft = isDraft
        self.failed = max(0, failed)
        self.waitsFor = waitsFor
        self.unresolvedComments = max(0, unresolvedComments)
        self.base = base
        self.headSHA = headSHA
        self.body = body
        self.author = author
        self.host = host
        self.updatedAt = updatedAt
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        number = try c.decode(Int.self, forKey: .number)
        title = c.kindly(.title) ?? ""
        url = c.kindly(.url) ?? ""
        state = c.kindly(.state) ?? "open"
        isDraft = c.kindly(.isDraft) ?? false
        failed = max(0, c.kindly(.failed) ?? 0)
        waitsFor = c.kindly(.waitsFor)
        unresolvedComments = max(0, c.kindly(.unresolvedComments) ?? 0)
        base = c.kindly(.base)
        headSHA = c.kindly(.headSHA)
        body = c.kindly(.body)
        author = c.kindly(.author)
        host = c.kindly(.host)
        updatedAt = c.kindly(.updatedAt)
    }

    /// Short status line for project PR rows.
    var statusSummary: String {
        let normalizedState = state.trimmingCharacters(in: .whitespacesAndNewlines).lowercased()
        if normalizedState == "merged" { return Copy.Screen.labelMerged } // words: draft
        if normalizedState == "closed" { return Copy.Screen.labelClosed } // words: draft
        guard normalizedState == "open" else { return Copy.Screen.labelWaiting } // words: draft

        let trimmedWait = waitsFor?.trimmingCharacters(in: .whitespacesAndNewlines).lowercased()
        let waitToken = (trimmedWait?.isEmpty == false) ? trimmedWait : nil

        var parts: [String] = []
        if isDraft || waitToken == "draft" {
            parts.append(Copy.Screen.labelDraft) // words: draft
        }
        if failed > 0 {
            parts.append(Copy.Screen.labelFailed2("\(trPlural("CountWords.check", failed, "{1} check", "{1} checks", CountWords.number(failed)))")) // words: draft
        }
        if waitToken == "clash" {
            parts.append(Copy.Screen.labelHasClash) // words: draft
        } else if waitToken == "changes" {
            parts.append(Copy.Screen.labelChangesRequested) // words: draft
        }
        if unresolvedComments > 0 {
            parts.append(Copy.Screen.unresolvedNotes(unresolvedComments)) // words: draft
        }
        if !parts.isEmpty {
            return parts.joined(separator: ", ")
        }
        switch waitToken {
        case nil: return Copy.Screen.labelReadyToMerge // words: draft
        case "checks": return Copy.Screen.labelChecksRunning // words: draft
        case "review": return Copy.Screen.labelNeedsReview // words: draft
        default: return Copy.Screen.labelWaiting // words: draft
        }
    }
}

/// Host CI check item inside `GET /api/sessions/{id}/request`.
struct PullRequestCheck: Codable, Equatable, Hashable, Identifiable, Sendable {
    var name: String
    var state: String
    var conclusion: String?
    var url: String?
    var at: String?
    var workflowName: String?

    var id: String {
        [workflowName ?? "", name, state, conclusion ?? "", url ?? "", at ?? ""].joined(separator: "\u{1F}")
    }
    var safeURL: URL? { WorkSteps.safeHTTPSURL(url) }

    private var statusToken: String {
        let trimmedConclusion = conclusion?.trimmingCharacters(in: .whitespacesAndNewlines) ?? ""
        let raw = trimmedConclusion.isEmpty ? state : trimmedConclusion
        return raw.trimmingCharacters(in: .whitespacesAndNewlines).lowercased()
    }

    var isFailed: Bool {
        ["failure", "failed", "error", "timed_out", "startup_failure", "action_required", "cancelled"].contains(statusToken)
    }

    var isPassed: Bool {
        ["success", "passed", "neutral", "skipped"].contains(statusToken)
    }

    /// How it ended, in one of our words. Every service has its own for it, such as "success" or "startup_failure".
    var result: String {
        if isFailed { return statusToken == "cancelled" ? Copy.Mark.stopped : Copy.Mark.failed }
        if isPassed { return statusToken == "skipped" ? Copy.Screen.labelSkipped : Copy.Sure.passed }
        return ["queued", "waiting", "requested"].contains(statusToken) ? Copy.Screen.labelWaiting : Copy.Screen.labelRunning
    }

    /// Below its name: which workflow it belongs to and how it ended.
    var summary: String {
        [workflowName, result].compactMap { $0 }.filter { !$0.isEmpty }.joined(separator: ", ")
    }

    enum CodingKeys: String, CodingKey {
        case name, state, conclusion, url, at
        case completedAt = "completed_at"
        case startedAt = "started_at"
        case workflowName = "workflow_name"
        case workflowNameCamel = "workflowName"
        case workflow
    }

    init(
        name: String,
        state: String = "",
        conclusion: String? = nil,
        url: String? = nil,
        at: String? = nil,
        workflowName: String? = nil
    ) {
        self.name = name
        self.state = state
        self.conclusion = conclusion
        self.url = url
        self.at = at
        self.workflowName = workflowName
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        name = try c.decode(String.self, forKey: .name)
        state = c.kindly(.state) ?? ""
        let result: String? = c.kindly(.conclusion)
        conclusion = result.flatMap { $0.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty ? nil : $0 }
        url = c.kindly(.url)
        at = c.kindly(.at) ?? c.kindly(.completedAt) ?? c.kindly(.startedAt)
        workflowName = c.kindly(.workflow) ?? c.kindly(.workflowName) ?? c.kindly(.workflowNameCamel)
    }

    func encode(to encoder: Encoder) throws {
        var c = encoder.container(keyedBy: CodingKeys.self)
        try c.encode(name, forKey: .name)
        try c.encode(state, forKey: .state)
        try c.encodeIfPresent(conclusion, forKey: .conclusion)
        try c.encodeIfPresent(url, forKey: .url)
        try c.encodeIfPresent(at, forKey: .at)
        try c.encodeIfPresent(workflowName, forKey: .workflowName)
    }
}

/// Review comment thread inside `GET /api/sessions/{id}/request`.
struct PullRequestThread: Codable, Equatable, Hashable, Identifiable, Sendable {
    let id: String
    var path: String?
    var line: Int?
    var author: String
    var body: String
    var resolved: Bool
    var outdated = false
    var at: String?

    var currentLine: Int? { outdated ? nil : line }

    enum CodingKeys: CodingKey {
        case id, path, line, author, body, resolved, outdated, at
    }

    init(
        id: String,
        path: String? = nil,
        line: Int? = nil,
        author: String = "",
        body: String = "",
        resolved: Bool = false,
        at: String? = nil
    ) {
        self.id = id
        self.path = path
        self.line = line
        self.author = author
        self.body = body
        self.resolved = resolved
        self.at = at
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        id = try c.decode(String.self, forKey: .id)
        path = c.kindly(.path)
        line = c.kindly(.line)
        author = c.kindly(.author) ?? ""
        body = c.kindly(.body) ?? ""
        resolved = c.kindly(.resolved) ?? false
        outdated = c.kindly(.outdated) ?? false
        at = c.kindly(.at)
    }
}

/// Full pull request view from `GET /api/sessions/{id}/request`.
struct PullRequestDetail: Codable, Equatable, Sendable {
    var request: PullRequestSummary?
    var checks: [PullRequestCheck]
    var threads: [PullRequestThread]
    var reviewers: [String]
    var base: String?
    var headSHA: String?
    var autoMerge: Bool
    var watchAutoFix: Bool
    var watchRounds: Int
    /// The helper has stopped waking the agent, since its last tries changed nothing.
    var watchStopped: Bool

    // A helper can return the individual checks without the summary counts.
    var displayRequest: PullRequestSummary? {
        guard var summary = request else { return nil }
        summary.failed = max(summary.failed, checks.filter(\.isFailed).count)
        summary.unresolvedComments = max(summary.unresolvedComments, unresolvedThreads.count)
        if summary.waitsFor?.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty != false,
           checks.contains(where: { !$0.isPassed && !$0.isFailed }) {
            summary.waitsFor = "checks"
        }
        return summary
    }

    var isOpen: Bool {
        request?.state.trimmingCharacters(in: .whitespacesAndNewlines).lowercased() == "open"
    }

    var recommendsMerge: Bool {
        guard isOpen, let summary = displayRequest, !summary.isDraft, summary.failed == 0,
              summary.unresolvedComments == 0, headSHA?.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty == false
        else { return false }
        return summary.waitsFor?.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty != false
    }

    var unresolvedThreads: [PullRequestThread] { threads.filter { !$0.resolved } }

    enum CodingKeys: String, CodingKey {
        case request, checks, threads, reviewers, base
        case headSHA = "head_sha"
        case autoMerge = "auto_merge"
        case watchAutoFix = "watch_auto_fix"
        case watchRounds = "watch_rounds"
        case watchStopped = "watch_stopped"
    }

    init(
        request: PullRequestSummary? = nil,
        checks: [PullRequestCheck] = [],
        threads: [PullRequestThread] = [],
        reviewers: [String] = [],
        base: String? = nil,
        headSHA: String? = nil,
        autoMerge: Bool = false,
        watchAutoFix: Bool = false,
        watchRounds: Int = 0,
        watchStopped: Bool = false
    ) {
        self.request = request
        self.checks = checks
        self.threads = threads
        self.reviewers = reviewers
        self.base = base ?? request?.base
        self.headSHA = headSHA ?? request?.headSHA
        self.autoMerge = autoMerge
        self.watchAutoFix = watchAutoFix
        self.watchRounds = max(0, watchRounds)
        self.watchStopped = watchStopped
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        request = c.kindly(.request)
        checks = c.kindly(all: .checks)
        threads = c.kindly(all: .threads)
        reviewers = c.kindly(all: .reviewers)
        base = c.kindly(.base) ?? request?.base
        headSHA = c.kindly(.headSHA) ?? request?.headSHA
        autoMerge = c.kindly(.autoMerge) ?? false
        watchAutoFix = c.kindly(.watchAutoFix) ?? false
        watchRounds = max(0, c.kindly(.watchRounds) ?? 0)
        watchStopped = c.kindly(.watchStopped) ?? false
    }
}

/// Request body for `POST /api/sessions/{id}/request/{action}`.
struct PullRequestActionBody: Encodable, Equatable, Sendable {
    var headSHA: String?
    var threadID: String?
    var body: String?
    var enabled: Bool?
    var base: String?
    var reviewers: [String]?

    enum CodingKeys: String, CodingKey {
        case body, enabled, base, reviewers
        case headSHA = "head_sha"
        case threadID = "thread_id"
    }

    init(
        headSHA: String? = nil,
        threadID: String? = nil,
        body: String? = nil,
        enabled: Bool? = nil,
        base: String? = nil,
        reviewers: [String]? = nil
    ) {
        self.headSHA = headSHA
        self.threadID = threadID
        self.body = body
        self.enabled = enabled
        self.base = base
        self.reviewers = reviewers
    }
}

/// Response body from `GET /api/project/requests`.
struct PullRequestListResponse: Decodable, Equatable, Sendable {
    var requests: [PullRequestSummary]
    var page: Int
    var hasMore: Bool

    enum CodingKeys: String, CodingKey {
        case requests, page
        case hasMore = "has_more"
    }

    init(requests: [PullRequestSummary] = [], page: Int = 1, hasMore: Bool = false) {
        self.requests = requests
        self.page = max(1, page)
        self.hasMore = hasMore
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        requests = c.kindly(all: .requests)
        page = max(1, c.kindly(.page) ?? 1)
        hasMore = c.kindly(.hasMore) ?? false
    }
}

/// Response body from `POST /api/requests/open`.
struct OpenRequestResponse: Decodable, Equatable, Sendable {
    let session: SessionSummary?
    let sessionID: String?

    enum CodingKeys: String, CodingKey {
        case session
        case sessionID = "session_id"
    }

    init(session: SessionSummary? = nil, sessionID: String? = nil) {
        self.session = session
        self.sessionID = sessionID ?? session?.id
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        if c.contains(.session) || c.contains(.sessionID) {
            let decodedSession: SessionSummary? = c.kindly(.session)
            session = decodedSession
            sessionID = c.kindly(.sessionID) ?? decodedSession?.id
            return
        }
        if let direct = try? SessionSummary(from: decoder) {
            session = direct
            sessionID = direct.id
            return
        }
        session = nil
        sessionID = nil
    }
}

/// Issue row from `GET /api/project/issues`.
struct ProjectIssue: Codable, Equatable, Hashable, Identifiable, Sendable {
    let number: Int
    var title: String
    var state: String
    var labels: [String]
    var url: String
    var bodyExcerpt: String

    var id: Int { number }
    var safeURL: URL? { WorkSteps.safeHTTPSURL(url) }

    enum CodingKeys: String, CodingKey {
        case number, title, state, labels, url
        case bodyExcerpt = "body_excerpt"
    }

    init(
        number: Int,
        title: String = "",
        state: String = "open",
        labels: [String] = [],
        url: String = "",
        bodyExcerpt: String = ""
    ) {
        self.number = number
        self.title = title
        self.state = state
        self.labels = labels
        self.url = url
        self.bodyExcerpt = bodyExcerpt
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        number = try c.decode(Int.self, forKey: .number)
        title = c.kindly(.title) ?? ""
        state = c.kindly(.state) ?? "open"
        labels = c.kindly(all: .labels)
        url = c.kindly(.url) ?? ""
        bodyExcerpt = c.kindly(.bodyExcerpt) ?? ""
    }
}

/// Response body from `GET /api/project/issues`.
struct IssueListResponse: Decodable, Equatable, Sendable {
    var issues: [ProjectIssue]
    var page: Int
    var hasMore: Bool

    enum CodingKeys: String, CodingKey {
        case issues, page
        case hasMore = "has_more"
    }

    init(issues: [ProjectIssue] = [], page: Int = 1, hasMore: Bool = false) {
        self.issues = issues
        self.page = max(1, page)
        self.hasMore = hasMore
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        issues = c.kindly(all: .issues)
        page = max(1, c.kindly(.page) ?? 1)
        hasMore = c.kindly(.hasMore) ?? false
    }
}

/// Body for `POST /api/project/issues`.
struct IssueDraft: Encodable, Equatable, Sendable {
    let path: String
    let title: String
    var body: String
    var labels: [String]

    init(path: String, title: String, body: String = "", labels: [String] = []) {
        self.path = path
        self.title = title
        self.body = body
        self.labels = labels
    }
}

/// Body for `PATCH /api/project/issues/{number}`.
struct IssueChange: Encodable, Equatable, Sendable {
    let path: String
    var state: String?
    var labels: [String]?

    init(path: String, state: String? = nil, labels: [String]? = nil) {
        self.path = path
        self.state = state
        self.labels = labels
    }
}

/// Pull request, draft, and issue routes. `WorkCalls.swift` conforms `APIClient`.
protocol PullRequestHelper: AnyObject, Sendable {
    func draftGitText(sessionID: String, kind: TextDraft.Kind) async throws -> TextDraft
    func fetchPullRequest(sessionID: String) async throws -> PullRequestDetail
    func performPullRequestAction(sessionID: String, action: PullRequestAction, body: PullRequestActionBody) async throws -> PullRequestDetail
    func fetchProjectRequests(path: String, view: RequestView, page: Int) async throws -> PullRequestListResponse
    func openPullRequestSession(path: String, number: Int, ownCopy: Bool) async throws -> OpenRequestResponse
    func fetchProjectIssues(path: String, query: String, state: String, page: Int) async throws -> IssueListResponse
    func createProjectIssue(_ draft: IssueDraft) async throws -> ProjectIssue
    func updateProjectIssue(number: Int, _ change: IssueChange) async throws -> ProjectIssue
}

/// View-independent state for one session's pull request tab or screen.
@MainActor
final class PullRequestWork: ObservableObject {
    @Published private(set) var detail: PullRequestDetail?
    @Published private(set) var isLoading = false
    @Published private(set) var isSending = false
    @Published private(set) var isUnsupported = false
    @Published var problem: String?
    /// Per-thread reply drafts. Kept intact across failures and HTTP 409 conflicts.
    @Published var replyDrafts: [String: String] = [:]
    @Published private(set) var textDraft: TextDraft?

    let sessionID: String
    private let client: any PullRequestHelper
    private var clock: UInt64 = 0
    private var draftClock: UInt64 = 0
    private var loadingCount = 0

    init(sessionID: String, client: any PullRequestHelper) {
        self.sessionID = sessionID
        self.client = client
    }

    func load() async {
        await refresh(clearsProblem: true)
    }

    private func refresh(clearsProblem: Bool) async {
        clock &+= 1
        let started = clock
        loadingCount += 1
        if detail == nil { isLoading = true }
        defer {
            loadingCount = max(0, loadingCount - 1)
            if loadingCount == 0 { isLoading = false }
        }
        do {
            let fresh = try await client.fetchPullRequest(sessionID: sessionID)
            guard clock == started, !isSending else { return }
            isUnsupported = false
            detail = fresh
            if clearsProblem { problem = nil }
        } catch {
            guard !error.isCancellation, clock == started, !isSending else { return }
            let apiError = error as? APIError
            isUnsupported = apiError?.isMissingRoute == true || apiError?.statusCode == 405
            if isUnsupported {
                detail = nil
                if clearsProblem { problem = nil }
                return
            }
            if clearsProblem { problem = error.localizedDescription }
        }
    }

    @discardableResult
    func perform(
        _ action: PullRequestAction,
        headSHA: String? = nil,
        enabled: Bool? = nil,
        base: String? = nil,
        reviewers: [String]? = nil
    ) async -> Bool {
        let rawSHA = headSHA ?? detail?.headSHA
        let trimmedSHA = rawSHA?.trimmingCharacters(in: .whitespacesAndNewlines)
        let resolvedSHA = (trimmedSHA?.isEmpty == false) ? trimmedSHA : nil
        if action.requiresHeadSHA, resolvedSHA == nil {
            problem = Copy.Row.changedMeanwhile
            return false
        }
        let body = PullRequestActionBody(
            headSHA: resolvedSHA,
            enabled: enabled,
            base: base,
            reviewers: reviewers
        )
        return await send(action, body: body)
    }

    @discardableResult
    func postReply(threadID: String, headSHA: String? = nil) async -> Bool {
        let submitted = replyDrafts[threadID]
        let text = (submitted ?? "").trimmingCharacters(in: .whitespacesAndNewlines)
        guard !text.isEmpty else { return false }
        let body = PullRequestActionBody(
            headSHA: headSHA ?? detail?.headSHA,
            threadID: threadID,
            body: text
        )
        let sent = await send(.reply, body: body)
        if sent, replyDrafts[threadID] == submitted {
            replyDrafts.removeValue(forKey: threadID)
        }
        return sent
    }

    @discardableResult
    func setWatch(_ enabled: Bool) async -> Bool {
        await perform(.watch, enabled: enabled)
    }

    @discardableResult
    func setAutoMerge(_ enabled: Bool) async -> Bool {
        await perform(.autoMerge, enabled: enabled)
    }

    @discardableResult
    func draft(kind: TextDraft.Kind) async -> TextDraft? {
        draftClock &+= 1
        let started = draftClock
        do {
            let result = try await client.draftGitText(sessionID: sessionID, kind: kind)
            guard draftClock == started else { return nil }
            textDraft = result
            problem = nil
            return result
        } catch {
            guard draftClock == started else { return nil }
            if !error.isCancellation { problem = error.localizedDescription }
            return nil
        }
    }

    private func send(_ action: PullRequestAction, body: PullRequestActionBody) async -> Bool {
        guard !isSending else { return false }
        clock &+= 1
        isSending = true
        var succeeded = false
        var needsRefresh = false
        do {
            let updated = try await client.performPullRequestAction(sessionID: sessionID, action: action, body: body)
            clock &+= 1
            if updated.request != nil {
                detail = updated
                isLoading = false
            } else {
                needsRefresh = true
            }
            problem = nil
            succeeded = true
        } catch {
            if !error.isCancellation {
                problem = error.localizedDescription
                needsRefresh = (error as? APIError)?.statusCode == 409
            }
        }
        isSending = false
        if needsRefresh {
            await refresh(clearsProblem: succeeded)
        }
        return succeeded
    }
}
