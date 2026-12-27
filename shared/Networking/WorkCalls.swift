import Foundation

enum SurePath {
    static let mergeAll = "/api/project/merge-all"

    static func land(_ id: String) throws -> String {
        "/api/sessions/\(try ProjectPath.segment(id))/land"
    }

    static func pushAll(_ id: String) throws -> String {
        "/api/sessions/\(try ProjectPath.segment(id))/push-all"
    }

    static func requests(_ id: String) throws -> String {
        "/api/sessions/\(try ProjectPath.segment(id))/pull-requests"
    }

    static func undoMerge(_ id: String) throws -> String {
        "/api/sessions/\(try ProjectPath.segment(id))/undo-merge"
    }
}

// MARK: - What the Mac answers

/// The new state of a session after something was done with it. Some answers bring the whole
/// session, some only this.
struct WorkAnswer: Decodable, Sendable {
    let work: Work?

    private enum CodingKeys: CodingKey { case work, session }

    init(from decoder: Decoder) throws {
        if let work = try? Work(from: decoder) {
            self.work = work
            return
        }
        let c = try? decoder.container(keyedBy: CodingKeys.self)
        work = (try? c?.decode(Work.self, forKey: .work)) ?? (try? c?.decode(SessionSummary.self, forKey: .session))?.work
    }
}

/// What can be run in a project to see whether it still works.
struct CheckList: Decodable, Equatable, Sendable {
    var checks: [Check] = []
    /// The chosen ones run after every run that changed something.
    var byItself = false
    /// Maximum automatic fix rounds for this project (0 to 3).
    var rounds = 3
    var guardFindings: [GuardFinding] = []
    var proof: ProofSummary? = nil

    var chosen: [Check] { checks.filter(\.isChosen) }

    enum CodingKeys: String, CodingKey {
        case checks, rounds, proof
        case byItself = "by_itself"
        case guardFindings = "guard_findings"
    }

    init(checks: [Check] = [], byItself: Bool = false, rounds: Int = 3, guardFindings: [GuardFinding] = [], proof: ProofSummary? = nil) {
        self.checks = checks
        self.byItself = byItself
        self.rounds = min(max(rounds, 0), 3)
        self.guardFindings = guardFindings
        self.proof = proof
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        checks = c.kindly(all: .checks)
        byItself = c.kindly(.byItself) ?? false
        rounds = min(max(c.kindly(.rounds) ?? 3, 0), 3)
        guardFindings = c.kindly(all: .guardFindings)
        proof = c.kindly(.proof)
    }
}

struct Check: Decodable, Equatable, Identifiable, Sendable {
    /// How it went last.
    struct Result: Decodable, Equatable, Sendable {
        /// `running` and `waiting` while it is at it, otherwise how it ended.
        var state: Work.Checks.State = .passed
        /// Files have changed since.
        var isOld = false
        var passed = 0
        var failed = 0
        var skipped = 0
        var seconds: Double?
        var at: String?
        var firstFailure: String?
        /// The names of the single tests that failed, where the output tells them.
        var failures: [String] = []
        /// "copy" for a clean copy of the files, "folder" for the folder itself.
        var place: String?
        var output = ""
        /// One sentence of the Mac about it.
        var line: String?
        /// Why it could not come to a real end, for example because its program is missing.
        var reason: String?

        /// The sentence, where neither numbers nor a first failure tell what happened.
        var explanation: String? {
            let isUnexplained = state == .failed && failed == 0 && (firstFailure ?? "").isEmpty
            return reason != nil || isUnexplained ? line.flatMap { $0.isEmpty ? nil : $0 } : nil
        }

        enum CodingKeys: String, CodingKey {
            case state, passed, failed, skipped, seconds, at, output, failures, line, reason
            case isOld = "is_old"
            case firstFailure = "first_failure"
            case place = "where"
        }

        init(
            state: Work.Checks.State = .passed, isOld: Bool = false, passed: Int = 0, failed: Int = 0, skipped: Int = 0, seconds: Double? = nil,
            at: String? = nil, firstFailure: String? = nil, failures: [String] = [], place: String? = nil, output: String = "",
            line: String? = nil, reason: String? = nil
        ) {
            self.state = state
            self.isOld = isOld
            self.passed = passed
            self.failed = failed
            self.skipped = skipped
            self.seconds = seconds
            self.at = at
            self.firstFailure = firstFailure
            self.failures = failures
            self.place = place
            self.output = output
            self.line = line
            self.reason = reason
        }

        init(from decoder: Decoder) throws {
            let c = try decoder.container(keyedBy: CodingKeys.self)
            passed = c.kindly(.passed) ?? 0
            failed = c.kindly(.failed) ?? 0
            skipped = c.kindly(.skipped) ?? 0
            let said: Work.Checks.State? = c.kindly(.state)
            // One that is old says nothing about how it went. The numbers do.
            state = said == .old || said == nil ? (failed > 0 ? .failed : .passed) : said!
            isOld = said == .old || c.kindly(.isOld) ?? false
            seconds = c.kindly(.seconds)
            at = c.kindly(.at)
            firstFailure = c.kindly(.firstFailure)
            failures = c.kindly(.failures) ?? []
            place = c.kindly(.place)
            output = c.kindly(.output) ?? ""
            line = c.kindly(.line)
            reason = c.kindly(.reason)
        }
    }

    let id: String
    var name: String
    var command = ""
    /// Where in the project it runs, unless at the top.
    var folder: String?
    /// It runs for this project, because a person said so.
    var isChosen = false
    var result: Result?

    enum CodingKeys: String, CodingKey {
        case id, name, command, folder, result
        case isChosen = "is_chosen"
    }

    init(id: String, name: String, command: String = "", folder: String? = nil, isChosen: Bool = false, result: Result? = nil) {
        self.id = id
        self.name = name
        self.command = command
        self.folder = folder
        self.isChosen = isChosen
        self.result = result
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        id = try c.decode(String.self, forKey: .id)
        name = c.kindly(.name) ?? id
        command = c.kindly(.command) ?? ""
        let folder: String? = c.kindly(.folder)
        self.folder = folder == "." || folder == "" ? nil : folder
        isChosen = c.kindly(.isChosen) ?? false
        result = c.kindly(.result)
    }
}

/// What a person lets run in a project.
enum ChosenCheck: Encodable, Equatable, Sendable {
    /// One of the list, by its id.
    case known(String)
    /// A command somebody has typed.
    case own(String)

    private enum CodingKeys: CodingKey { case command }

    func encode(to encoder: Encoder) throws {
        switch self {
        case let .known(id):
            var c = encoder.singleValueContainer()
            try c.encode(id)
        case let .own(command):
            var c = encoder.container(keyedBy: CodingKeys.self)
            try c.encode(command, forKey: .command)
        }
    }
}

/// Where two pieces of work changed the same lines, with the text of both.
struct ClashDetail: Decodable, Equatable, Sendable {
    struct Place: Decodable, Equatable, Identifiable, Sendable {
        let id: Int
        let path: String
        /// Up to three lines that both have, just before and after.
        var before: [String] = []
        var after: [String] = []
        /// What both started from.
        var base: [String] = []
        /// This session.
        var ours: [String] = []
        var theirs: [String] = []
        /// The line number of the first line of `before` in the file of each side.
        var ourStart: Int?
        var theirStart: Int?

        enum CodingKeys: String, CodingKey {
            case id, path, before, after, base
            case ours = "first"
            case theirs = "second"
            case ourStart = "first_start"
            case theirStart = "second_start"
        }

        init(
            id: Int, path: String, before: [String] = [], base: [String] = [], ours: [String], theirs: [String], after: [String] = [],
            ourStart: Int? = nil, theirStart: Int? = nil
        ) {
            self.id = id
            self.path = path
            self.before = before
            self.base = base
            self.ours = ours
            self.theirs = theirs
            self.after = after
            self.ourStart = ourStart
            self.theirStart = theirStart
        }

        init(from decoder: Decoder) throws {
            let c = try decoder.container(keyedBy: CodingKeys.self)
            path = try c.decode(String.self, forKey: .path)
            id = c.kindly(.id) ?? path.hashValue
            before = c.kindly(.before) ?? []
            after = c.kindly(.after) ?? []
            base = c.kindly(.base) ?? []
            ours = c.kindly(.ours) ?? []
            theirs = c.kindly(.theirs) ?? []
            ourStart = c.kindly(.ourStart)
            theirStart = c.kindly(.theirStart)
        }
    }

    var places: [Place] = []
    /// Files that clash as a whole, for example because one side removed them.
    var wholeFiles: [String] = []

    enum CodingKeys: String, CodingKey {
        case places
        case wholeFiles = "whole_files"
    }

    init(places: [Place] = [], wholeFiles: [String] = []) {
        self.places = places
        self.wholeFiles = wholeFiles
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        places = c.kindly(all: .places)
        wholeFiles = c.kindly(.wholeFiles) ?? []
    }
}

/// One piece of work on its way into main, in full.
struct WorkPiece: Decodable, Equatable, Identifiable, Sendable {
    enum State: String, Decodable, Equatable, Sendable {
        case nothing, open, arrived, lost, unclear
    }

    struct Commit: Decodable, Equatable, Identifiable, Sendable {
        let id: String
        var title: String
        var author: String?
        var at: String?
        var added = 0
        var removed = 0

        enum CodingKeys: String, CodingKey {
            case title, author, at, added, removed
            case id = "commit"
        }

        init(id: String, title: String, author: String? = nil, at: String? = nil, added: Int = 0, removed: Int = 0) {
            self.id = id
            self.title = title
            self.author = author
            self.at = at
            self.added = added
            self.removed = removed
        }

        init(from decoder: Decoder) throws {
            let c = try decoder.container(keyedBy: CodingKeys.self)
            id = try c.decode(String.self, forKey: .id)
            title = c.kindly(.title) ?? ""
            author = c.kindly(.author)
            at = c.kindly(.at)
            added = c.kindly(.added) ?? 0
            removed = c.kindly(.removed) ?? 0
        }
    }

    /// Lines of one file that are not in main any more, and the commit that dropped them.
    struct Lost: Decodable, Equatable, Identifiable, Sendable {
        let path: String
        var lines: [String] = []
        var line: Int?
        /// How many more there are at this place than `lines` has.
        var more = 0
        /// The other way round: the work took these lines out, and they are there again.
        var isBack = false
        var by: Commit?

        var id: String { "\(path) \(line ?? 0) \(lines.first ?? "")" }

        enum CodingKeys: String, CodingKey {
            case path, lines, line
            case more = "more_lines"
            case isBack = "is_back"
            case by = "lost_in"
        }

        init(path: String, lines: [String], line: Int? = nil, more: Int = 0, isBack: Bool = false, by: Commit? = nil) {
            self.more = more
            self.isBack = isBack
            self.path = path
            self.lines = lines
            self.line = line
            self.by = by
        }

        init(from decoder: Decoder) throws {
            let c = try decoder.container(keyedBy: CodingKeys.self)
            path = try c.decode(String.self, forKey: .path)
            lines = c.kindly(.lines) ?? []
            line = c.kindly(.line)
            more = c.kindly(.more) ?? 0
            isBack = c.kindly(.isBack) ?? false
            by = c.kindly(.by)
        }
    }

    var id: String = ""
    var state: State = .nothing
    var branch: String?
    var folder: String?
    var commits: [Commit] = []
    var lost: [Lost] = []
    /// The merge that brought it into main.
    var landedBy: Commit?
    /// Files that clash with the target branch. `nil` when nobody could check.
    var clash: [String]?
    var files: Int?
    var added: Int?
    var removed: Int?
    var openFiles: Int?
    var behind: Int?
    var isComplete = true

    enum CodingKeys: String, CodingKey {
        case id, state, branch, folder, commits, lost, clash, files, added, removed, behind
        case landedBy = "landed_by"
        case openFiles = "open_files"
        case isComplete = "is_complete"
    }

    init(
        id: String = "",
        state: State = .nothing,
        branch: String? = nil,
        folder: String? = nil,
        commits: [Commit] = [],
        lost: [Lost] = [],
        landedBy: Commit? = nil,
        clash: [String]? = nil,
        files: Int? = nil,
        added: Int? = nil,
        removed: Int? = nil,
        openFiles: Int? = nil,
        behind: Int? = nil,
        isComplete: Bool = true
    ) {
        self.id = id
        self.state = state
        self.branch = branch
        self.folder = folder
        self.commits = commits
        self.lost = lost
        self.landedBy = landedBy
        self.clash = clash
        self.files = files
        self.added = added
        self.removed = removed
        self.openFiles = openFiles
        self.behind = behind
        self.isComplete = isComplete
    }

    init(from decoder: Decoder) throws {
        struct KindlyString: Decodable {
            let value: String?
            init(from decoder: Decoder) throws { value = try? String(from: decoder) }
        }
        let c = try decoder.container(keyedBy: CodingKeys.self)
        id = c.kindly(.id) ?? ""
        state = c.kindly(.state) ?? .nothing
        branch = c.kindly(.branch)
        folder = c.kindly(.folder)
        commits = c.kindly(all: .commits)
        lost = c.kindly(all: .lost)
        landedBy = c.kindly(.landedBy)
        // Preserve nil (unchecked) distinct from [] (checked, no clash), and treat an all-malformed
        // non-empty array as nil rather than "checked, no clash".
        let rawClash: [KindlyString]? = c.kindly(.clash)
        let clashStrings = rawClash?.compactMap(\.value)
        clash = (rawClash?.isEmpty == false && clashStrings?.isEmpty == true) ? nil : clashStrings
        files = c.kindly(.files)
        added = c.kindly(.added)
        removed = c.kindly(.removed)
        openFiles = c.kindly(.openFiles)
        behind = c.kindly(.behind)
        isComplete = c.kindly(.isComplete) ?? true
    }
}

/// Everything waiting for a person across all sessions.
struct PendingWork: Decodable, Equatable, Sendable {
    /// Another pending approval in the same project asking for the exact same command.
    struct SameCommand: Decodable, Equatable, Hashable, Sendable {
        let id: String
        let sessionID: String
        let title: String

        enum CodingKeys: String, CodingKey {
            case id, title
            case sessionID = "session_id"
        }

        init(id: String, sessionID: String, title: String) {
            self.id = id
            self.sessionID = sessionID
            self.title = title
        }

        init(from decoder: Decoder) throws {
            let c = try decoder.container(keyedBy: CodingKeys.self)
            id = try c.decode(String.self, forKey: .id)
            sessionID = try c.decode(String.self, forKey: .sessionID)
            title = c.kindly(.title) ?? ""
        }
    }

    let approvals: [ApprovalRequest]
    let questions: [UserQuestion]
    private(set) var externalRequests: [ExternalAgentRequest] = []
    /// Maps an approval ID to matching pending sandboxed commands in the same project.
    var sameInProject: [String: [SameCommand]] = [:]

    enum CodingKeys: String, CodingKey {
        case approvals, questions
        case externalRequests = "external_requests"
        case sameInProject = "same_in_project"
    }

    init(
        approvals: [ApprovalRequest] = [],
        questions: [UserQuestion] = [],
        sameInProject: [String: [SameCommand]] = [:]
    ) {
        self.approvals = approvals
        self.questions = questions
        self.sameInProject = sameInProject
    }

    private struct DynamicKey: CodingKey {
        let stringValue: String
        var intValue: Int? { nil }
        init?(stringValue: String) { self.stringValue = stringValue }
        init?(intValue: Int) { nil }
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        approvals = c.kindly(all: .approvals)
        questions = c.kindly(all: .questions)
        let requests: [ExternalAgentRequest] = c.kindly(all: .externalRequests)
        externalRequests = requests.filter { $0.status == "pending" }
        if let map = try? c.nestedContainer(keyedBy: DynamicKey.self, forKey: .sameInProject) {
            var decoded: [String: [SameCommand]] = [:]
            for key in map.allKeys {
                let items: [SameCommand] = map.kindly(all: key)
                if !items.isEmpty {
                    decoded[key.stringValue] = items
                }
            }
            sameInProject = decoded
        } else {
            sameInProject = [:]
        }
    }
}

// MARK: - Asking

/// Payload for `POST /api/sessions/{id}/do` (`StepRequest`).
struct StepRequestBody: Encodable, Equatable, Sendable {
    let `do`: String
    let why: String?
    /// The approval it is about, so that a yes is for that one and no other.
    let asks: String?
    let message: String?
    let alsoAsks: [String]?
    let hookSHA256: String?

    enum CodingKeys: String, CodingKey {
        case `do`, why, asks, message
        case alsoAsks = "also_asks"
        case hookSHA256 = "hook_sha256"
    }

    init(
        step: Work.Action,
        work: Work?,
        message: String? = nil,
        hookSHA256: String? = nil,
        asksID: String? = nil,
        alsoAsks: [String] = []
    ) {
        self.do = step.rawValue
        self.why = work?.why
        self.asks = asksID ?? work?.asks?.id
        self.message = message
        self.alsoAsks = alsoAsks.isEmpty ? nil : alsoAsks
        self.hookSHA256 = hookSHA256
    }
}

extension APIClient: AgreedHelper, ChecksHelper, MergeQueueHelper, PullRequestHelper, WhyLineHelper, MultiRepoHelper {
    /// Everything that waits for an answer, over all sessions.
    func fetchPending() async throws -> PendingWork {
        try await send(method: "GET", path: "/api/pending", timeout: 15)
    }

    /// Fetches sessions together with archive metadata (`archived_count`, `has_more`).
    func fetchSessionsList(
        includeArchived: Bool = false,
        archivedOnly: Bool = false,
        limit: Int? = nil,
        offset: Int? = nil
    ) async throws -> SessionsResponse {
        var queryItems: [URLQueryItem] = []
        if includeArchived { queryItems.append(URLQueryItem(name: "include_archived", value: "true")) }
        if archivedOnly { queryItems.append(URLQueryItem(name: "archived_only", value: "true")) }
        if let limit { queryItems.append(URLQueryItem(name: "limit", value: String(limit))) }
        if let offset { queryItems.append(URLQueryItem(name: "offset", value: String(offset))) }
        return try await send(method: "GET", path: "/api/sessions", queryItems: queryItems, timeout: 15)
    }

    /// Deletes a session, requesting a 10-second undo window when `undo` is true.
    func deleteSession(id: String, undo: Bool) async throws -> DeleteSessionResponse {
        let query = undo ? [URLQueryItem(name: "undo", value: "true")] : []
        return try await send(method: "DELETE", path: "/api/sessions/\(id)", queryItems: query, timeout: 40)
    }

    /// Restores a session soft-deleted within the helper's undo window.
    func undoDeleteSession(id: String) async throws -> SessionSummary {
        try await send(method: "POST", path: "/api/sessions/\(id)/undo-delete", timeout: 20)
    }

    /// Does one of the steps the session offers right now. When it offers something else in the
    /// meantime nothing happens, and `APIError.refused` brings what it offers instead.
    ///
    /// - Parameters:
    ///   - work: how the session stood on screen when the step was chosen.
    ///   - message: for a commit.
    func carryOut(
        _ step: Work.Action,
        sessionID: String,
        shown work: Work?,
        message: String? = nil
    ) async throws -> Work? {
        try await carryOut(step, sessionID: sessionID, shown: work, message: message, alsoAsks: [], hookSHA256: nil, asksID: nil)
    }

    /// Same as above, sending matching same-project approval IDs alongside `allow`.
    func carryOut(
        _ step: Work.Action,
        sessionID: String,
        shown work: Work?,
        message: String? = nil,
        alsoAsks: [String]
    ) async throws -> Work? {
        try await carryOut(step, sessionID: sessionID, shown: work, message: message, alsoAsks: alsoAsks, hookSHA256: nil, asksID: nil)
    }

    /// Carries out a step bound to an exact Git hook SHA-256 hash when approving a hook.
    func carryOut(
        _ step: Work.Action,
        sessionID: String,
        shown work: Work?,
        message: String? = nil,
        hookSHA256: String?,
        asksID: String? = nil
    ) async throws -> Work? {
        try await carryOut(step, sessionID: sessionID, shown: work, message: message, alsoAsks: [], hookSHA256: hookSHA256, asksID: asksID)
    }

    private func carryOut(
        _ step: Work.Action,
        sessionID: String,
        shown work: Work?,
        message: String?,
        alsoAsks: [String],
        hookSHA256: String?,
        asksID: String?
    ) async throws -> Work? {
        let answer: WorkAnswer = try await send(
            method: "POST", path: "/api/sessions/\(sessionID)/do",
            body: StepRequestBody(
                step: step,
                work: work,
                message: message,
                hookSHA256: hookSHA256,
                asksID: asksID,
                alsoAsks: alsoAsks
            ),
            timeout: 900
        )
        return answer.work
    }

    /// Someone has looked at how it stands now.
    func sawTests(_ ids: [String], sessionID: String) async {
        guard !ids.isEmpty else { return }
        let _: WorkAnswer? = try? await send(method: "POST", path: "/api/sessions/\(sessionID)/seen",
                                            body: ["tests": ids], timeout: 15)
    }

    func markSeen(sessionID: String) async throws -> Work? {
        let answer: WorkAnswer = try await send(method: "POST", path: "/api/sessions/\(sessionID)/seen", timeout: 15)
        return answer.work
    }

    func fetchChecks(sessionID: String) async throws -> CheckList {
        try await send(method: "GET", path: "/api/sessions/\(sessionID)/checks", timeout: 40)
    }

    /// Runs one, or with `nil` all that are chosen.
    func runChecks(sessionID: String, only check: String? = nil) async throws -> Work? {
        struct Body: Encodable {
            let check: String?
            func encode(to encoder: Encoder) throws {
                var c = encoder.container(keyedBy: Keys.self)
                try c.encode(check, forKey: .check)
            }
            enum Keys: CodingKey { case check }
        }
        let answer: WorkAnswer = try await send(
            method: "POST", path: "/api/sessions/\(sessionID)/checks", body: Body(check: check), timeout: 60
        )
        return answer.work
    }

    /// Chooses these for the whole project and runs them.
    func chooseChecks(sessionID: String, _ checks: [ChosenCheck]) async throws -> Work? {
        struct Body: Encodable { let trust: [ChosenCheck] }
        let answer: WorkAnswer = try await send(
            method: "POST", path: "/api/sessions/\(sessionID)/checks", body: Body(trust: checks), timeout: 60
        )
        return answer.work
    }

    func stopChecks(sessionID: String) async throws -> Work? {
        let answer: WorkAnswer = try await send(method: "DELETE", path: "/api/sessions/\(sessionID)/checks", timeout: 30)
        return answer.work
    }

    /// Whether the chosen checks of a project run after every run with changes.
    func setChecksByItself(_ isOn: Bool, project path: String) async throws {
        struct Body: Encodable {
            let isOn: Bool
            enum CodingKeys: String, CodingKey { case isOn = "checks_by_itself" }
        }
        struct Answer: Decodable {}
        let _: Answer = try await send(
            method: "PATCH", path: "/api/project", queryItems: [URLQueryItem(name: "path", value: path)], body: Body(isOn: isOn), timeout: 20
        )
    }

    /// Both sides of every place, with main or with the work of another session.
    func fetchClash(sessionID: String, with other: String?) async throws -> ClashDetail {
        let query = other.map { [URLQueryItem(name: "with", value: $0)] } ?? []
        return try await send(method: "GET", path: "/api/sessions/\(sessionID)/clash", queryItems: query, timeout: 60)
    }

    func fetchPiece(_ id: String, project path: String) async throws -> WorkPiece {
        try await send(
            method: "GET", path: "/api/project/piece",
            queryItems: [URLQueryItem(name: "path", value: path), URLQueryItem(name: "id", value: id)], timeout: 90
        )
    }

    /// Reads session changes with optional whitespace folding.
    func fetchSessionChanges(sessionID: String, ignoreSpace: Bool) async throws -> WorkspaceChangesResponse {
        let query = ignoreSpace ? [URLQueryItem(name: "ignore_space", value: "true")] : []
        return try await send(method: "GET", path: "/api/sessions/\(sessionID)/changes", queryItems: query, timeout: 20)
    }

    /// Saves the project's automatic fix round cap (clamped to 0...3).
    func setCheckRounds(_ rounds: Int, project path: String) async throws {
        struct Body: Encodable { let rounds: Int }
        struct Answer: Decodable {}
        let _: Answer = try await send(
            method: "PATCH", path: "/api/project", queryItems: [URLQueryItem(name: "path", value: path)],
            body: Body(rounds: min(max(rounds, 0), 3)), timeout: 20
        )
    }

    func fetchAgreed(sessionID: String) async throws -> Agreed {
        try await send(method: "GET", path: "/api/sessions/\(sessionID)/agreed", timeout: 20)
    }

    func updateAgreed(sessionID: String, _ update: AgreedUpdate) async throws -> Agreed {
        try await send(method: "PATCH", path: "/api/sessions/\(sessionID)/agreed", body: update, timeout: 20)
    }

    func createLineComment(sessionID: String, _ comment: LineCommentDraft) async throws -> LineComment {
        try await send(method: "POST", path: "/api/sessions/\(sessionID)/comments", body: comment, timeout: 20)
    }

    /// Rejects empty, traversal, and slash-containing IDs so `URLComponents.path` encodes once.
    static func commentPath(sessionID: String, commentID: String) throws -> String {
        guard !commentID.isEmpty, commentID != ".", commentID != "..", !commentID.contains("/") else {
            throw APIError.invalidURL("comments/\(commentID)")
        }
        return "/api/sessions/\(sessionID)/comments/\(commentID)"
    }

    func updateLineComment(sessionID: String, commentID: String, body: String) async throws -> LineComment {
        struct Body: Encodable { let body: String }
        let path = try Self.commentPath(sessionID: sessionID, commentID: commentID)
        return try await send(method: "PATCH", path: path, body: Body(body: body), timeout: 20)
    }

    func deleteLineComment(sessionID: String, commentID: String) async throws {
        struct Answer: Decodable {}
        let path = try Self.commentPath(sessionID: sessionID, commentID: commentID)
        let _: Answer = try await send(method: "DELETE", path: path, timeout: 20)
    }

    /// Starts a read-only second-agent review. Leaving `agentID` nil lets the helper respect local-model consent.
    func startReview(sessionID: String, agentID: String? = nil) async throws -> ChangeReview {
        struct Body: Encodable {
            let agentID: String?
            enum CodingKeys: String, CodingKey { case agentID = "agent_id" }
        }
        return try await send(
            method: "POST", path: "/api/sessions/\(sessionID)/review", body: Body(agentID: agentID), timeout: 30
        )
    }

    /// Whether the finished work has what was asked for. An older helper has no answer to that.
    func asked(sessionID: String) async throws -> AskedAnswer {
        try await send(method: "GET", path: "/api/sessions/\(sessionID)/asked", timeout: 40)
    }

    func checkAsked(sessionID: String) async throws -> AskedAnswer {
        try await send(method: "POST", path: "/api/sessions/\(sessionID)/asked", timeout: 60)
    }

    func stopAsked(sessionID: String) async throws -> AskedAnswer {
        try await send(method: "DELETE", path: "/api/sessions/\(sessionID)/asked", timeout: 20)
    }

    func setAskedPoint(sessionID: String, pointID: String, fine: Bool) async throws -> AskedAnswer {
        struct Body: Encodable {
            let pointID: String
            let fine: Bool
            enum CodingKeys: String, CodingKey { case pointID = "point_id", fine }
        }
        return try await send(
            method: "POST", path: "/api/sessions/\(sessionID)/asked/fine", body: Body(pointID: pointID, fine: fine), timeout: 40
        )
    }

    func cancelReview(sessionID: String) async throws -> ChangeReview {
        try await send(method: "DELETE", path: "/api/sessions/\(sessionID)/review", timeout: 20)
    }

    func undoPart(sessionID: String, _ target: PartActionTarget) async throws -> PartUndoResponse {
        guard let expectedHash = target.contentHash, !expectedHash.isEmpty else {
            throw APIError.serverError(statusCode: 409, message: Copy.Changes.partChanged)
        }
        struct Body: Encodable {
            let path: String
            let partID: String
            let expectedHash: String
            enum CodingKeys: String, CodingKey {
                case path
                case partID = "part_id"
                case expectedHash = "expected_hash"
            }
        }
        return try await send(
            method: "POST", path: "/api/sessions/\(sessionID)/parts/undo",
            body: Body(path: target.path, partID: target.partID, expectedHash: expectedHash), timeout: 40
        )
    }

    func setPartIncluded(sessionID: String, _ target: PartActionTarget, included: Bool) async throws -> PartIncludeResponse {
        struct Body: Encodable {
            let path: String
            let partID: String
            let included: Bool
            enum CodingKeys: String, CodingKey {
                case path
                case partID = "part_id"
                case included
            }
        }
        return try await send(
            method: "PATCH", path: "/api/sessions/\(sessionID)/parts/include",
            body: Body(path: target.path, partID: target.partID, included: included), timeout: 20
        )
    }

    func setFileFine(sessionID: String, path: String, contentHash: String, fine: Bool, scope: String? = nil) async throws -> FineMarkResponse {
        struct Body: Encodable {
            let path: String
            let contentHash: String
            let fine: Bool
            let scope: String?
            enum CodingKeys: String, CodingKey {
                case path
                case contentHash = "content_hash"
                case fine, scope
            }
        }
        return try await send(
            method: "PUT", path: "/api/sessions/\(sessionID)/fine",
            body: Body(path: path, contentHash: contentHash, fine: fine, scope: scope), timeout: 20
        )
    }

    // MARK: - Merge queue, pull requests, issues, and line origin

    func fetchProjectMerge(path: String) async throws -> ProjectMergeSnapshot {
        try await send(
            method: "GET", path: "/api/project",
            queryItems: [URLQueryItem(name: "path", value: path)], timeout: 30
        )
    }

    func changeProjectMergeRules(_ change: ProjectMergeRulesChange, path: String) async throws -> ProjectMergeSnapshot {
        try change.validate()
        return try await send(
            method: "PATCH", path: "/api/project",
            queryItems: [URLQueryItem(name: "path", value: path)], body: change, timeout: 30
        )
    }

    @discardableResult
    func cancelProjectLanding(sessionID: String) async throws -> Work? {
        let path = try SurePath.land(sessionID)
        let answer: WorkAnswer = try await send(method: "DELETE", path: path, timeout: 30)
        return answer.work
    }

    func startMergeAll(_ request: MergeAllRequest) async throws -> MergeAllResponse {
        let (status, data) = try await sendStatus(
            method: "POST", path: SurePath.mergeAll, body: request, timeout: 60
        )
        if status == 409 {
            let refusal = (try? JSONDecoder().decode(MergeAllRefusal.self, from: data)) ?? MergeAllRefusal()
            throw MergeAllError.refused(refusal)
        }
        guard (200...299).contains(status) else { throw failure(status, data) }
        do {
            return try JSONDecoder().decode(MergeAllResponse.self, from: data)
        } catch {
            throw APIError.decodingError(error.localizedDescription)
        }
    }

    func cancelMergeAll(path: String, batchID: String) async throws -> CancelMergeResponse {
        try await send(
            method: "DELETE", path: "/api/project/merge-all",
            queryItems: [URLQueryItem(name: "path", value: path), URLQueryItem(name: "batch_id", value: batchID)],
            timeout: 30
        )
    }

    func publishProject(_ request: PublishProjectRequest) async throws -> PublishProjectResponse {
        try await send(method: "POST", path: "/api/project/publish", body: request, timeout: 60)
    }

    func askSide(sessionID: String, question: String, retitle: Bool = false) async throws -> String {
        struct Body: Encodable { let question: String; let retitle: Bool }
        struct Reply: Decodable { let answer: String }
        let path = "/api/sessions/\(try ProjectPath.segment(sessionID))/side"
        let reply: Reply = try await send(method: "POST", path: path, body: Body(question: question, retitle: retitle), timeout: 65)
        return reply.answer
    }

    func draftGitText(sessionID: String, kind: TextDraft.Kind) async throws -> TextDraft {
        struct Body: Encodable { let kind: TextDraft.Kind }
        let path = "/api/sessions/\(try ProjectPath.segment(sessionID))/git/draft"
        return try await send(method: "POST", path: path, body: Body(kind: kind), timeout: 60)
    }

    func fetchPullRequest(sessionID: String) async throws -> PullRequestDetail {
        let path = "/api/sessions/\(try ProjectPath.segment(sessionID))/request"
        return try await send(method: "GET", path: path, timeout: 30)
    }

    func performPullRequestAction(sessionID: String, action: PullRequestAction, body: PullRequestActionBody) async throws -> PullRequestDetail {
        let path = "/api/sessions/\(try ProjectPath.segment(sessionID))/request/\(action.rawValue)"
        return try await send(method: "POST", path: path, body: body, timeout: 60)
    }

    func fetchProjectRequests(path: String, view: RequestView, page: Int = 1) async throws -> PullRequestListResponse {
        try await send(
            method: "GET", path: "/api/project/requests",
            queryItems: [
                URLQueryItem(name: "path", value: path),
                URLQueryItem(name: "view", value: view.rawValue),
                URLQueryItem(name: "page", value: "\(max(1, page))"),
            ],
            timeout: 30
        )
    }

    func openPullRequestSession(path: String, number: Int, ownCopy: Bool = true) async throws -> OpenRequestResponse {
        struct Body: Encodable {
            let path: String
            let number: Int
            let ownCopy: Bool
            enum CodingKeys: String, CodingKey {
                case path, number
                case ownCopy = "own_copy"
            }
        }
        return try await send(
            method: "POST", path: "/api/requests/open",
            body: Body(path: path, number: number, ownCopy: ownCopy), timeout: 60
        )
    }

    func fetchProjectIssues(path: String, query: String = "", state: String = "open", page: Int = 1) async throws -> IssueListResponse {
        try await send(
            method: "GET", path: "/api/project/issues",
            queryItems: [
                URLQueryItem(name: "path", value: path),
                URLQueryItem(name: "q", value: query),
                URLQueryItem(name: "state", value: state),
                URLQueryItem(name: "page", value: "\(max(1, page))"),
            ],
            timeout: 30
        )
    }

    func createProjectIssue(_ draft: IssueDraft) async throws -> ProjectIssue {
        try await send(method: "POST", path: "/api/project/issues", body: draft, timeout: 30)
    }

    func updateProjectIssue(number: Int, _ change: IssueChange) async throws -> ProjectIssue {
        guard number > 0 else { throw APIError.invalidURL("issues/\(number)") }
        return try await send(method: "PATCH", path: "/api/project/issues/\(number)", body: change, timeout: 30)
    }

    func fetchWhyLine(path: String, file: String, line: Int, sessionID: String? = nil) async throws -> WhyLine {
        var query = [
            URLQueryItem(name: "path", value: path),
            URLQueryItem(name: "file", value: file),
            URLQueryItem(name: "line", value: "\(max(1, line))"),
        ]
        if let sessionID, !sessionID.isEmpty {
            query.append(URLQueryItem(name: "session_id", value: sessionID))
        }
        return try await send(method: "GET", path: "/api/project/why-line", queryItems: query, timeout: 30)
    }

    // MARK: - Multi-repository projects

    func fetchProjectRepos(path: String) async throws -> ProjectReposSnapshot {
        try await send(
            method: "GET", path: "/api/project",
            queryItems: [URLQueryItem(name: "path", value: path)], timeout: 30
        )
    }

    func updateProjectRepos(_ choices: [ProjectRepoChoice], path: String) async throws -> ProjectReposSnapshot {
        try await send(
            method: "PATCH", path: "/api/project",
            queryItems: [URLQueryItem(name: "path", value: path)],
            body: UpdateProjectReposRequest(repos: choices), timeout: 30
        )
    }

    func fetchMultiRepoChanges(sessionID: String, ignoreSpace: Bool = false) async throws -> MultiRepoChangesResponse {
        let query = ignoreSpace ? [URLQueryItem(name: "ignore_space", value: "true")] : []
        let path = "/api/sessions/\(try ProjectPath.segment(sessionID))/changes"
        return try await send(method: "GET", path: path, queryItems: query, timeout: 20)
    }

    func fetchMultiRepoChecks(sessionID: String) async throws -> MultiRepoChecksResponse {
        let path = "/api/sessions/\(try ProjectPath.segment(sessionID))/checks"
        return try await send(method: "GET", path: path, timeout: 40)
    }

    func fetchClash(sessionID: String, repo: String?, with other: String?) async throws -> ClashDetail {
        var query: [URLQueryItem] = []
        if let repo, !repo.isEmpty { query.append(URLQueryItem(name: "repo", value: repo)) }
        if let other, !other.isEmpty { query.append(URLQueryItem(name: "with", value: other)) }
        let path = "/api/sessions/\(try ProjectPath.segment(sessionID))/clash"
        return try await send(method: "GET", path: path, queryItems: query, timeout: 60)
    }

    func commitRepos(sessionID: String, _ request: MultiRepoCommitRequest) async throws -> MultiRepoCommitResponse {
        let path = "/api/sessions/\(try ProjectPath.segment(sessionID))/git/commit"
        return try await send(method: "POST", path: path, body: request, timeout: 900)
    }

    func pushAll(sessionID: String, _ request: PushAllRequest) async throws -> PushAllResponse {
        let path = try SurePath.pushAll(sessionID)
        return try await send(method: "POST", path: path, body: request, timeout: 320)
    }

    func openPullRequests(sessionID: String, _ request: MultiRepoPullRequestsRequest) async throws -> MultiRepoPullRequestsResponse {
        let path = try SurePath.requests(sessionID)
        return try await send(method: "POST", path: path, body: request, timeout: 400)
    }

    func undoMerge(sessionID: String, _ request: UndoMergeRequest) async throws -> UndoMergeResponse {
        let path = try SurePath.undoMerge(sessionID)
        return try await send(method: "POST", path: path, body: request, timeout: 120)
    }

    func landRepos(sessionID: String, _ request: MultiRepoLandRequest) async throws -> Work? {
        let path = try SurePath.land(sessionID)
        let answer: WorkAnswer = try await send(method: "POST", path: path, body: request, timeout: 900)
        return answer.work
    }
}
