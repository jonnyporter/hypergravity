import Foundation

/// Kind of child entry inside a multi-repository project.
enum RepoKind: String, Codable, Equatable, Hashable, Sendable {
    case git, submodule, plain
}

/// One repository entry configured or discovered inside a project (`GET /api/project`).
struct ProjectRepo: Codable, Equatable, Hashable, Identifiable, Sendable {
    let id: String
    var name: String
    var relPath: String
    var path: String
    var kind: String
    var target: String?
    var remote: String?
    var readOnly: Bool
    var parentRepoID: String?

    var knownKind: RepoKind? { RepoKind(rawValue: kind) }
    var isPlain: Bool { knownKind == .plain }
    var isSubmodule: Bool { knownKind == .submodule }
    var isGit: Bool { knownKind == .git || knownKind == .submodule }
    var hasRemote: Bool { !(remote?.trimmingCharacters(in: .whitespacesAndNewlines) ?? "").isEmpty }
    var isWritableGit: Bool { !readOnly && isGit }

    enum CodingKeys: String, CodingKey {
        case id, name, path, kind, target, remote
        case relPath = "rel_path"
        case readOnly = "read_only"
        case parentRepoID = "parent_repo_id"
    }

    init(
        id: String,
        name: String? = nil,
        relPath: String? = nil,
        path: String = "",
        kind: String = RepoKind.git.rawValue,
        target: String? = nil,
        remote: String? = nil,
        readOnly: Bool = false,
        parentRepoID: String? = nil
    ) {
        let resolvedRel = relPath ?? name ?? id
        let resolvedName = name ?? (resolvedRel.isEmpty ? id : PathWords.name(resolvedRel))
        self.id = id
        self.name = resolvedName
        self.relPath = resolvedRel
        self.path = path
        self.kind = kind
        self.target = target
        self.remote = remote
        self.readOnly = readOnly
        self.parentRepoID = parentRepoID
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        let rawID = try c.decode(String.self, forKey: .id)
        guard !rawID.isEmpty else {
            throw DecodingError.dataCorruptedError(forKey: .id, in: c, debugDescription: "Empty repository ID.")
        }
        let decodedRel: String? = c.kindly(.relPath)
        let decodedName: String? = c.kindly(.name)
        let resolvedRel = (decodedRel?.isEmpty == false ? decodedRel : nil)
            ?? (decodedName?.isEmpty == false ? decodedName : nil)
            ?? rawID
        let resolvedName = (decodedName?.isEmpty == false ? decodedName : nil)
            ?? PathWords.name(resolvedRel)
        id = rawID
        name = resolvedName
        relPath = resolvedRel
        path = c.kindly(.path) ?? ""
        kind = c.kindly(.kind) ?? RepoKind.git.rawValue
        target = c.kindly(.target)
        remote = c.kindly(.remote)
        readOnly = c.kindly(.readOnly) ?? false
        parentRepoID = c.kindly(.parentRepoID)
    }
}

/// Editable repository choice sent to Mac-only `PATCH /api/project` (`repos`).
struct ProjectRepoChoice: Codable, Equatable, Hashable, Identifiable, Sendable {
    let id: String
    var relPath: String
    var included: Bool
    var readOnly: Bool
    var target: String?

    enum CodingKeys: String, CodingKey {
        case id, included, target
        case relPath = "rel_path"
        case readOnly = "read_only"
    }

    init(
        id: String,
        relPath: String,
        included: Bool = true,
        readOnly: Bool = false,
        target: String? = nil
    ) {
        self.id = id
        self.relPath = relPath
        self.included = included
        self.readOnly = readOnly
        self.target = target
    }
}

/// Request body for Mac-only `PATCH /api/project` updating configured repositories.
struct UpdateProjectReposRequest: Encodable, Equatable, Sendable {
    let repos: [ProjectRepoChoice]
}

/// Multi-repository fields decoded kindly from `GET` or `PATCH /api/project`.
struct ProjectReposSnapshot: Decodable, Equatable, Sendable {
    let path: String
    var repos: [ProjectRepo]
    var discoveredRepos: [ProjectRepo]
    /// True when an up-to-date helper included either `repos` or `discovered_repos`.
    var hasMultiRepoSupport: Bool

    var isMultiRepo: Bool { repos.count >= 2 || discoveredRepos.count >= 2 }

    enum CodingKeys: String, CodingKey {
        case path, repos
        case discoveredRepos = "discovered_repos"
    }

    init(
        path: String,
        repos: [ProjectRepo] = [],
        discoveredRepos: [ProjectRepo] = [],
        hasMultiRepoSupport: Bool = false
    ) {
        self.path = path
        self.repos = repos
        self.discoveredRepos = discoveredRepos
        self.hasMultiRepoSupport = hasMultiRepoSupport
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        path = try c.decode(String.self, forKey: .path)
        hasMultiRepoSupport = c.contains(.repos) || c.contains(.discoveredRepos)
        repos = c.kindly(all: .repos)
        discoveredRepos = c.kindly(all: .discoveredRepos)
    }
}

/// Per-repository status inside `Work.repos`.
struct WorkRepo: Codable, Equatable, Hashable, Identifiable, Sendable {
    let id: String
    var name: String
    var relPath: String
    var kind: String
    var readOnly: Bool
    var remote: String?
    var changes: Work.Changes?
    var checks: Work.Checks?
    var clash: Work.Clash?
    var main: Work.Main?
    var request: Work.Request?
    var pushState: String?
    var pushError: String?
    var parentRepoID: String?
    var tip: String?
    var tree: String?
    var targetTip: String?
    var landingState: String?

    var knownKind: RepoKind? { RepoKind(rawValue: kind) }
    var isPlain: Bool { knownKind == .plain }
    var isSubmodule: Bool { knownKind == .submodule }
    var isGit: Bool { knownKind == .git || knownKind == .submodule }
    var isWritableGit: Bool { !readOnly && isGit }
    var hasRemote: Bool { !(remote?.trimmingCharacters(in: .whitespacesAndNewlines) ?? "").isEmpty }
    var hasChanges: Bool { (changes?.files ?? 0) > 0 || (changes?.commits ?? 0) > 0 }
    var isPushed: Bool { pushState == "pushed" }
    var isPushRefused: Bool { pushState == "refused" }

    enum CodingKeys: String, CodingKey {
        case id, name, kind, remote, changes, checks, clash, main, request
        case relPath = "rel_path"
        case readOnly = "read_only"
        case pushState = "push_state"
        case pushError = "push_error"
        case parentRepoID = "parent_repo_id"
        case tip, tree
        case targetTip = "target_tip"
        case landingState = "landing_state"
    }

    init(
        id: String,
        name: String? = nil,
        relPath: String? = nil,
        kind: String = RepoKind.git.rawValue,
        readOnly: Bool = false,
        remote: String? = nil,
        changes: Work.Changes? = nil,
        checks: Work.Checks? = nil,
        clash: Work.Clash? = nil,
        main: Work.Main? = nil,
        request: Work.Request? = nil,
        pushState: String? = nil,
        pushError: String? = nil,
        parentRepoID: String? = nil,
        tip: String? = nil,
        tree: String? = nil,
        targetTip: String? = nil,
        landingState: String? = nil
    ) {
        let resolvedRel = relPath ?? name ?? id
        let resolvedName = name ?? (resolvedRel.isEmpty ? id : PathWords.name(resolvedRel))
        self.id = id
        self.name = resolvedName
        self.relPath = resolvedRel
        self.kind = kind
        self.readOnly = readOnly
        self.remote = remote
        self.changes = changes
        self.checks = checks
        self.clash = clash
        self.main = main
        self.request = request
        self.pushState = pushState
        self.pushError = pushError
        self.parentRepoID = parentRepoID
        self.tip = tip
        self.tree = tree
        self.targetTip = targetTip
        self.landingState = landingState
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        let rawID = try c.decode(String.self, forKey: .id)
        guard !rawID.isEmpty else {
            throw DecodingError.dataCorruptedError(forKey: .id, in: c, debugDescription: "Empty repository ID.")
        }
        let decodedRel: String? = c.kindly(.relPath)
        let decodedName: String? = c.kindly(.name)
        let resolvedRel = (decodedRel?.isEmpty == false ? decodedRel : nil)
            ?? (decodedName?.isEmpty == false ? decodedName : nil)
            ?? rawID
        let resolvedName = (decodedName?.isEmpty == false ? decodedName : nil)
            ?? PathWords.name(resolvedRel)
        id = rawID
        name = resolvedName
        relPath = resolvedRel
        kind = c.kindly(.kind) ?? RepoKind.git.rawValue
        readOnly = c.kindly(.readOnly) ?? false
        remote = c.kindly(.remote)
        changes = c.kindly(.changes)
        checks = c.kindly(.checks)
        clash = c.kindly(.clash)
        main = c.kindly(.main)
        request = c.kindly(.request)
        pushState = c.kindly(.pushState)
        pushError = c.kindly(.pushError)
        parentRepoID = c.kindly(.parentRepoID)
        tip = c.kindly(.tip)
        tree = c.kindly(.tree)
        targetTip = c.kindly(.targetTip)
        landingState = c.kindly(.landingState)
    }
}

/// Per-repository changes returned under `GET /api/sessions/{id}/changes` (`repos[]`).
struct RepoChanges: Codable, Equatable, Identifiable, Sendable {
    let id: String
    var name: String
    var relPath: String
    var kind: String
    var branch: String?
    var target: String?
    var remote: String?
    var readOnly: Bool
    var isGitRepo: Bool
    var files: [ChangedFileItem]
    var checks: Work.Checks?
    var clash: Work.Clash?
    var main: Work.Main?
    var defaultMessage: String?
    var parentRepoID: String?
    var tip: String?
    var tree: String?
    var targetTip: String?
    var landingState: String?

    var knownKind: RepoKind? { RepoKind(rawValue: kind) }
    var isPlain: Bool { knownKind == .plain || !isGitRepo }
    var isSubmodule: Bool { knownKind == .submodule }
    var hasRemote: Bool { !(remote?.trimmingCharacters(in: .whitespacesAndNewlines) ?? "").isEmpty }
    var hasChanges: Bool { !files.isEmpty }
    var needsCommitBox: Bool { !readOnly && isGitRepo && knownKind != .plain && !files.isEmpty }

    enum CodingKeys: String, CodingKey {
        case id, name, kind, branch, target, remote, files, checks, clash, main
        case relPath = "rel_path"
        case readOnly = "read_only"
        case isGitRepo = "is_git_repo"
        case defaultMessage = "default_message"
        case parentRepoID = "parent_repo_id"
        case tip, tree
        case targetTip = "target_tip"
        case landingState = "landing_state"
    }

    init(
        id: String,
        name: String? = nil,
        relPath: String? = nil,
        kind: String = RepoKind.git.rawValue,
        branch: String? = nil,
        target: String? = nil,
        remote: String? = nil,
        readOnly: Bool = false,
        isGitRepo: Bool = true,
        files: [ChangedFileItem] = [],
        checks: Work.Checks? = nil,
        clash: Work.Clash? = nil,
        main: Work.Main? = nil,
        defaultMessage: String? = nil,
        parentRepoID: String? = nil,
        tip: String? = nil,
        tree: String? = nil,
        targetTip: String? = nil,
        landingState: String? = nil
    ) {
        let resolvedRel = relPath ?? name ?? id
        let resolvedName = name ?? (resolvedRel.isEmpty ? id : PathWords.name(resolvedRel))
        self.id = id
        self.name = resolvedName
        self.relPath = resolvedRel
        self.kind = kind
        self.branch = branch
        self.target = target
        self.remote = remote
        self.readOnly = readOnly
        self.isGitRepo = isGitRepo
        self.files = files
        self.checks = checks
        self.clash = clash
        self.main = main
        self.defaultMessage = defaultMessage
        self.parentRepoID = parentRepoID
        self.tip = tip
        self.tree = tree
        self.targetTip = targetTip
        self.landingState = landingState
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        let rawID = try c.decode(String.self, forKey: .id)
        guard !rawID.isEmpty else {
            throw DecodingError.dataCorruptedError(forKey: .id, in: c, debugDescription: "Empty repository ID.")
        }
        let decodedRel: String? = c.kindly(.relPath)
        let decodedName: String? = c.kindly(.name)
        let resolvedRel = (decodedRel?.isEmpty == false ? decodedRel : nil)
            ?? (decodedName?.isEmpty == false ? decodedName : nil)
            ?? rawID
        let resolvedName = (decodedName?.isEmpty == false ? decodedName : nil)
            ?? PathWords.name(resolvedRel)
        id = rawID
        name = resolvedName
        relPath = resolvedRel
        kind = c.kindly(.kind) ?? RepoKind.git.rawValue
        branch = c.kindly(.branch)
        target = c.kindly(.target)
        remote = c.kindly(.remote)
        readOnly = c.kindly(.readOnly) ?? false
        isGitRepo = c.kindly(.isGitRepo) ?? false
        files = c.kindly(all: .files)
        checks = c.kindly(.checks)
        clash = c.kindly(.clash)
        main = c.kindly(.main)
        defaultMessage = c.kindly(.defaultMessage)
        parentRepoID = c.kindly(.parentRepoID)
        tip = c.kindly(.tip)
        tree = c.kindly(.tree)
        targetTip = c.kindly(.targetTip)
        landingState = c.kindly(.landingState)
    }
}

/// Extended `GET /api/sessions/{id}/changes` payload preserving flattened single-repo fields.
struct MultiRepoChangesResponse: Decodable, Equatable, Sendable {
    let isGitRepo: Bool
    let branch: String?
    let files: [ChangedFileItem]
    var tree: String?
    var guardFindings: [GuardFinding]
    var readFirst: ReadFirst?
    var review: ChangeReview?
    var comments: [LineComment]
    /// `nil` on single-repo sessions or older helpers.
    var repos: [RepoChanges]?

    var isMultiRepo: Bool { (repos?.count ?? 0) >= 2 }

    var base: WorkspaceChangesResponse {
        WorkspaceChangesResponse(
            isGitRepo: isGitRepo,
            branch: branch,
            files: files,
            tree: tree,
            guardFindings: guardFindings,
            readFirst: readFirst,
            review: review,
            comments: comments
        )
    }

    enum CodingKeys: String, CodingKey {
        case isGitRepo = "is_git_repo"
        case branch, files, tree, review, comments, repos
        case guardFindings = "guard_findings"
        case readFirst = "read_first"
    }

    init(
        isGitRepo: Bool = false,
        branch: String? = nil,
        files: [ChangedFileItem] = [],
        tree: String? = nil,
        guardFindings: [GuardFinding] = [],
        readFirst: ReadFirst? = nil,
        review: ChangeReview? = nil,
        comments: [LineComment] = [],
        repos: [RepoChanges]? = nil
    ) {
        self.isGitRepo = isGitRepo
        self.branch = branch
        self.files = files
        self.tree = tree
        self.guardFindings = guardFindings
        self.readFirst = readFirst
        self.review = review
        self.comments = comments
        self.repos = repos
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
        repos = decodeKindlyOptionalArray(c, forKey: .repos)
    }
}

/// Per-repository checks returned under `GET /api/sessions/{id}/checks` (`repos[]`).
struct RepoChecks: Decodable, Equatable, Identifiable, Sendable {
    let id: String
    var name: String
    var relPath: String
    var checks: [Check]
    var byItself: Bool
    var hasChanges: Bool

    var chosen: [Check] { checks.filter(\.isChosen) }

    enum CodingKeys: String, CodingKey {
        case id, name, checks
        case relPath = "rel_path"
        case byItself = "by_itself"
        case hasChanges = "has_changes"
    }

    init(
        id: String,
        name: String? = nil,
        relPath: String? = nil,
        checks: [Check] = [],
        byItself: Bool = false,
        hasChanges: Bool = false
    ) {
        let resolvedRel = relPath ?? name ?? id
        let resolvedName = name ?? (resolvedRel.isEmpty ? id : PathWords.name(resolvedRel))
        self.id = id
        self.name = resolvedName
        self.relPath = resolvedRel
        self.checks = checks
        self.byItself = byItself
        self.hasChanges = hasChanges
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        let rawID = try c.decode(String.self, forKey: .id)
        guard !rawID.isEmpty else {
            throw DecodingError.dataCorruptedError(forKey: .id, in: c, debugDescription: "Empty repository ID.")
        }
        let decodedRel: String? = c.kindly(.relPath)
        let decodedName: String? = c.kindly(.name)
        let resolvedRel = (decodedRel?.isEmpty == false ? decodedRel : nil)
            ?? (decodedName?.isEmpty == false ? decodedName : nil)
            ?? rawID
        let resolvedName = (decodedName?.isEmpty == false ? decodedName : nil)
            ?? PathWords.name(resolvedRel)
        id = rawID
        name = resolvedName
        relPath = resolvedRel
        checks = c.kindly(all: .checks)
        byItself = c.kindly(.byItself) ?? false
        hasChanges = c.kindly(.hasChanges) ?? false
    }
}

/// Extended `GET /api/sessions/{id}/checks` payload preserving single-repo fields.
struct MultiRepoChecksResponse: Decodable, Equatable, Sendable {
    var checks: [Check]
    var byItself: Bool
    var rounds: Int
    var guardFindings: [GuardFinding]
    /// `nil` on single-repo sessions or older helpers.
    var repos: [RepoChecks]?

    var isMultiRepo: Bool { (repos?.count ?? 0) >= 2 }

    var checkList: CheckList {
        CheckList(checks: checks, byItself: byItself, rounds: rounds, guardFindings: guardFindings)
    }

    enum CodingKeys: String, CodingKey {
        case checks, rounds, repos
        case byItself = "by_itself"
        case guardFindings = "guard_findings"
    }

    init(
        checks: [Check] = [],
        byItself: Bool = false,
        rounds: Int = 3,
        guardFindings: [GuardFinding] = [],
        repos: [RepoChecks]? = nil
    ) {
        self.checks = checks
        self.byItself = byItself
        self.rounds = min(max(rounds, 0), 3)
        self.guardFindings = guardFindings
        self.repos = repos
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        checks = c.kindly(all: .checks)
        byItself = c.kindly(.byItself) ?? false
        rounds = min(max(c.kindly(.rounds) ?? 3, 0), 3)
        guardFindings = c.kindly(all: .guardFindings)
        repos = decodeKindlyOptionalArray(c, forKey: .repos)
    }
}

// MARK: - Multi-repo mutation payloads

/// Single repository entry in `POST /api/sessions/{id}/git/commit` (`repo_commits`).
struct RepoCommitItem: Codable, Equatable, Hashable, Sendable {
    let repoID: String
    let message: String

    enum CodingKeys: String, CodingKey {
        case message
        case repoID = "repo_id"
    }

    init(repoID: String, message: String) {
        self.repoID = repoID
        self.message = message
    }
}

/// Request body for multi-repo `POST /api/sessions/{id}/git/commit`.
struct MultiRepoCommitRequest: Encodable, Equatable, Sendable {
    let repoCommits: [RepoCommitItem]

    enum CodingKeys: String, CodingKey {
        case repoCommits = "repo_commits"
    }

    init(repoCommits: [RepoCommitItem]) {
        self.repoCommits = repoCommits
    }
}

/// Structured HTTP 200 partial result from multi-repo `POST /api/sessions/{id}/git/commit`.
struct MultiRepoCommitResponse: Decodable, Equatable, Sendable {
    var commits: [String: String]
    var failed: [String: String]

    var isPartial: Bool { !commits.isEmpty && !failed.isEmpty }
    var allSucceeded: Bool { failed.isEmpty }

    enum CodingKeys: CodingKey { case commits, failed }

    init(commits: [String: String] = [:], failed: [String: String] = [:]) {
        self.commits = commits
        self.failed = failed
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        commits = decodeStringMap(c, forKey: .commits)
        failed = decodeStringMap(c, forKey: .failed, fallback: "failed")
    }
}

/// Request body for `POST /api/sessions/{id}/push-all`.
struct PushAllRequest: Encodable, Equatable, Sendable {
    struct Item: Encodable, Equatable, Sendable {
        let repoID: String
        let expectedTip: String

        enum CodingKeys: String, CodingKey {
            case repoID = "repo_id"
            case expectedTip = "expected_tip"
        }

        init(repoID: String, expectedTip: String) {
            self.repoID = repoID
            self.expectedTip = expectedTip
        }
    }

    let repos: [Item]

    init(repos: [Item]) {
        self.repos = repos
    }
}

/// Structured HTTP 200 result from `POST /api/sessions/{id}/push-all`.
struct PushAllResponse: Decodable, Equatable, Sendable {
    var pushed: [String: String]
    var refused: [String: String]

    var isPartial: Bool { !pushed.isEmpty && !refused.isEmpty }
    var allSucceeded: Bool { refused.isEmpty }

    enum CodingKeys: CodingKey { case pushed, refused }

    init(pushed: [String: String] = [:], refused: [String: String] = [:]) {
        self.pushed = pushed
        self.refused = refused
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        pushed = decodeStringMap(c, forKey: .pushed)
        refused = decodeStringMap(c, forKey: .refused, fallback: "refused")
    }
}

/// Request body for `POST /api/sessions/{id}/pull-requests`.
struct MultiRepoPullRequestsRequest: Encodable, Equatable, Sendable {
    struct Item: Encodable, Equatable, Sendable {
        let repoID: String
        let title: String
        let body: String
        let draft: Bool
        let expectedTip: String

        enum CodingKeys: String, CodingKey {
            case title, body, draft
            case repoID = "repo_id"
            case expectedTip = "expected_tip"
        }

        init(repoID: String, title: String, body: String = "", draft: Bool = false, expectedTip: String) {
            self.repoID = repoID
            self.title = title
            self.body = body
            self.draft = draft
            self.expectedTip = expectedTip
        }
    }

    let items: [Item]

    init(items: [Item]) {
        self.items = items
    }
}

/// Structured HTTP 200 result from `POST /api/sessions/{id}/pull-requests`.
struct MultiRepoPullRequestsResponse: Decodable, Equatable, Sendable {
    var opened: [String: GitState.PullRequest]
    var failed: [String: String]

    var isPartial: Bool { !opened.isEmpty && !failed.isEmpty }
    var allSucceeded: Bool { failed.isEmpty }

    enum CodingKeys: CodingKey { case opened, failed }

    init(opened: [String: GitState.PullRequest] = [:], failed: [String: String] = [:]) {
        self.opened = opened
        self.failed = failed
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        opened = decodeObjectMap(c, forKey: .opened)
        failed = decodeStringMap(c, forKey: .failed, fallback: "failed")
    }
}

/// Request body for `POST /api/sessions/{id}/undo-merge`.
struct UndoMergeRequest: Encodable, Equatable, Sendable {
    let landingID: String
    let expectedTips: [String: String]
    var onlySafe: Bool

    enum CodingKeys: String, CodingKey {
        case landingID = "landing_id"
        case expectedTips = "expected_tips"
        case onlySafe = "only_safe"
    }

    init(landingID: String, expectedTips: [String: String], onlySafe: Bool = false) {
        self.landingID = landingID
        self.expectedTips = expectedTips
        self.onlySafe = onlySafe
    }
}

/// Response body from `POST /api/sessions/{id}/undo-merge`.
struct UndoMergeResponse: Decodable, Equatable, Sendable {
    var work: Work?
    var reverted: [String]
    var skipped: [String: String]
    var phase: String?

    enum CodingKeys: CodingKey { case work, reverted, skipped, phase }

    init(
        work: Work? = nil,
        reverted: [String] = [],
        skipped: [String: String] = [:],
        phase: String? = nil
    ) {
        self.work = work
        self.reverted = reverted
        self.skipped = skipped
        self.phase = phase
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        if c.contains(.work) || c.contains(.reverted) || c.contains(.skipped) || c.contains(.phase) {
            work = c.kindly(.work)
            reverted = c.kindly(all: .reverted)
            skipped = decodeStringMap(c, forKey: .skipped, fallback: "skipped")
            phase = c.kindly(.phase)
        } else {
            work = try? Work(from: decoder)
            reverted = []
            skipped = [:]
            phase = nil
        }
    }
}

/// Expected commit, tree, and target branch tip for one repository in `POST /api/sessions/{id}/land`.
struct RepoExpectedTip: Codable, Equatable, Hashable, Sendable {
    let tip: String
    let tree: String
    var targetTip: String?

    enum CodingKeys: String, CodingKey {
        case tip, tree
        case targetTip = "target_tip"
    }

    init(tip: String, tree: String, targetTip: String? = nil) {
        self.tip = tip
        self.tree = tree
        self.targetTip = targetTip
    }
}

/// Extended `POST /api/sessions/{id}/land` body for multi-repository sessions.
struct MultiRepoLandRequest: Encodable, Equatable, Sendable {
    var why: String?
    var repoMessages: [String: String]?
    var expectedTips: [String: RepoExpectedTip]?

    enum CodingKeys: String, CodingKey {
        case why
        case repoMessages = "repo_messages"
        case expectedTips = "expected_tips"
    }

    init(
        why: String? = nil,
        repoMessages: [String: String]? = nil,
        expectedTips: [String: RepoExpectedTip]? = nil
    ) {
        self.why = why
        self.repoMessages = repoMessages
        self.expectedTips = expectedTips
    }
}

// MARK: - Folding, drafts, and eligibility

/// Visible slice plus folded overflow slice for large repository lists.
struct FoldedList<Item>: Sendable where Item: Sendable {
    let visible: [Item]
    let folded: [Item]

    var hiddenCount: Int { folded.count }
    var totalCount: Int { visible.count + folded.count }
    var hasFolded: Bool { !folded.isEmpty }
}

extension FoldedList: Equatable where Item: Equatable {}

/// Partitioned Changes view grouping dirty/active repos, single-line clean siblings, and overflow.
struct FoldedRepoChanges: Equatable, Sendable {
    let expanded: [RepoChanges]
    let collapsed: [RepoChanges]
    let hiddenUnchanged: [RepoChanges]

    var hasHiddenUnchanged: Bool { !hiddenUnchanged.isEmpty }
}

/// Per-repository commit message drafts keyed by `repo_id`.
struct RepoCommitMessages: Equatable, Sendable {
    private(set) var messages: [String: String]

    init(_ messages: [String: String] = [:]) {
        self.messages = messages
    }

    subscript(repoID: String) -> String {
        get { messages[repoID] ?? "" }
        set { messages[repoID] = newValue }
    }

    /// Prefills missing or blank drafts for dirty writable Git repos without overwriting user input.
    mutating func prefill(for repos: [RepoChanges], sessionTitle: String) {
        // Mirrors GitWork.firstMessage(from:) because GitWork is MainActor-isolated.
        let fallback = sessionTitle.trimmingCharacters(in: CharacterSet(charactersIn: ".\u{2026} "))
        for repo in repos where repo.needsCommitBox {
            let current = (messages[repo.id] ?? "").trimmingCharacters(in: .whitespacesAndNewlines)
            guard current.isEmpty else { continue }
            let draft = repo.defaultMessage?.trimmingCharacters(in: .whitespacesAndNewlines)
            if let draft, !draft.isEmpty {
                messages[repo.id] = draft
            } else {
                messages[repo.id] = fallback
            }
        }
    }

    /// Dirty writable Git repos whose commit message is still blank.
    func missingMessages(for repos: [RepoChanges]) -> [RepoChanges] {
        repos.filter { repo in
            guard repo.needsCommitBox else { return false }
            return (messages[repo.id] ?? "").trimmingCharacters(in: .whitespacesAndNewlines).isEmpty
        }
    }

    /// True when at least one dirty writable Git repo exists and every one has a non-empty message.
    func canCommitAll(for repos: [RepoChanges]) -> Bool {
        let dirty = repos.filter(\.needsCommitBox)
        return !dirty.isEmpty && missingMessages(for: dirty).isEmpty
    }

    /// Ordered submodule-first commit items for dirty writable Git repos with non-empty drafts.
    func payload(for repos: [RepoChanges]) -> [RepoCommitItem] {
        MultiRepo.commitOrder(repos).compactMap { payload(for: $0) }
    }

    /// Commit item for one dirty writable Git repo, or `nil` when ineligible or blank.
    func payload(for repo: RepoChanges) -> RepoCommitItem? {
        guard repo.needsCommitBox else { return nil }
        let trimmed = (messages[repo.id] ?? "").trimmingCharacters(in: .whitespacesAndNewlines)
        guard !trimmed.isEmpty else { return nil }
        return RepoCommitItem(repoID: repo.id, message: trimmed)
    }

    /// `repo_messages` dictionary for `POST /api/sessions/{id}/land`.
    func landMessages(for repos: [RepoChanges]) -> [String: String] {
        var result: [String: String] = [:]
        for item in payload(for: repos) {
            result[item.repoID] = item.message
        }
        return result
    }

    /// Clears drafts for committed repositories while keeping drafts for failed ones.
    mutating func apply(_ response: MultiRepoCommitResponse) {
        for repoID in response.commits.keys where response.failed[repoID] == nil {
            messages.removeValue(forKey: repoID)
        }
    }

    /// Inline summary naming committed repos and the first failure, or `nil` when all succeeded.
    func partialCommitBanner(for response: MultiRepoCommitResponse, in repos: [RepoChanges]) -> String? {
        guard !response.failed.isEmpty else { return nil }
        let names = MultiRepo.displayNames(for: repos)
        let orderedIDs = repos.map(\.id)
        func ordered(_ ids: some Sequence<String>) -> [String] {
            let set = Set(ids)
            let known = orderedIDs.filter { set.contains($0) }
            let extra = set.subtracting(orderedIDs).sorted()
            return known + extra
        }
        let committedNames = ordered(response.commits.keys.filter { response.failed[$0] == nil })
            .map { names[$0] ?? $0 }
        guard let firstFailedID = ordered(response.failed.keys).first,
              let detail = response.failed[firstFailedID] else { return nil }
        let failedName = names[firstFailedID] ?? firstFailedID
        return Copy.Multi.commitPartial(committed: committedNames, failedName: failedName, detail: detail)
    }
}

/// Whether `Undo merge` is allowed for a multi-repo session without calling the helper.
enum UndoMergeEligibility: Equatable, Sendable {
    case allowed(onlySafe: Bool)
    case blocked(reason: String)

    var isAllowed: Bool {
        if case .allowed = self { return true }
        return false
    }

    var onlySafe: Bool {
        if case let .allowed(onlySafe) = self { return onlySafe }
        return false
    }

    var blockReason: String? {
        if case let .blocked(reason) = self { return reason }
        return nil
    }
}

// MARK: - Pure decisions

enum MultiRepo {
    static let discoveryLimit = 20
    static let cleanOverflowLimit = 5

    // MARK: Weakest-wins ranking

    static func mainRank(_ state: Work.Main.State?) -> Int {
        switch state {
        case .lost?: return 0
        case .open?: return 1
        case .looking?: return 2
        case .unclear?: return 3
        case .inMain?: return 4
        case nil: return 5
        }
    }

    static func checkRank(_ checks: Work.Checks?) -> Int {
        guard let checks else { return 8 }
        if checks.guardBlocked > 0, ![.waiting, .running, .looking, .old].contains(checks.state) {
            return 0
        }
        switch checks.state {
        case .failed: return 0
        case .stopped: return 1
        case .old: return 2
        case .running: return 3
        case .waiting: return 4
        case .looking: return 5
        case .passed: return 6
        case .none: return 7
        }
    }

    static func clashRank(_ clash: Work.Clash?) -> Int {
        guard let clash else { return 5 }
        switch clash.state {
        case .lines: return clash.first(.lines)?.isMain == false ? 1 : 0
        case .looking: return 2
        case .sameFile: return 3
        case .none: return 4
        }
    }

    /// Weakest repository first: `lost` < `open` < `looking` < `unclear` < `in_main`,
    /// then higher missing count for `lost`/`unclear`, push refusal, clash, checks, and disambiguated name.
    /// Non-writable/plain follow.
    static func sortedByWeakest(_ repos: [WorkRepo]) -> [WorkRepo] {
        let names = displayNames(for: repos)
        let lostRank = mainRank(.lost)
        let unclearRank = mainRank(.unclear)
        return repos.sorted { lhs, rhs in
            let lGroup = lhs.isWritableGit ? 0 : 1
            let rGroup = rhs.isWritableGit ? 0 : 1
            if lGroup != rGroup { return lGroup < rGroup }
            let lMain = mainRank(lhs.main?.state)
            let rMain = mainRank(rhs.main?.state)
            if lMain != rMain { return lMain < rMain }
            if lMain == lostRank || lMain == unclearRank {
                let lMissing = lhs.main?.missing ?? 0
                let rMissing = rhs.main?.missing ?? 0
                if lMissing != rMissing { return lMissing > rMissing }
            }
            let lPush = lhs.isPushRefused ? 0 : 1
            let rPush = rhs.isPushRefused ? 0 : 1
            if lPush != rPush { return lPush < rPush }
            let lClash = clashRank(lhs.clash)
            let rClash = clashRank(rhs.clash)
            if lClash != rClash { return lClash < rClash }
            let lCheck = checkRank(lhs.checks)
            let rCheck = checkRank(rhs.checks)
            if lCheck != rCheck { return lCheck < rCheck }
            let lName = (names[lhs.id] ?? lhs.name).lowercased()
            let rName = (names[rhs.id] ?? rhs.name).lowercased()
            if lName != rName { return lName < rName }
            return lhs.id < rhs.id
        }
    }

    /// Repositories that participate in merges (writable Git and submodules with `main`).
    static func participatingRepos(in repos: [WorkRepo]) -> [WorkRepo] {
        repos.filter { $0.isWritableGit && $0.main != nil }
    }

    /// Weakest `Work.Main.State` across participating repositories.
    static func weakestMainState(in repos: [WorkRepo]) -> Work.Main.State? {
        participatingRepos(in: repos)
            .compactMap { $0.main?.state }
            .min { mainRank($0) < mainRank($1) }
    }

    /// Weakest participating repository (first under `sortedByWeakest`).
    static func weakestRepo(in repos: [WorkRepo]) -> WorkRepo? {
        sortedByWeakest(participatingRepos(in: repos)).first
    }

    /// Weakest `Work.Checks` across writable Git repositories, summing counts for the weakest state.
    static func weakestChecks(in repos: [WorkRepo]) -> Work.Checks? {
        let checked = repos.filter { $0.isWritableGit && $0.checks != nil }.compactMap(\.checks)
        guard var weakest = checked.min(by: { checkRank($0) < checkRank($1) }) else { return nil }
        weakest.guardWarned = checked.reduce(0) { $0 + $1.guardWarned }
        weakest.guardBlocked = checked.reduce(0) { $0 + $1.guardBlocked }
        switch weakest.state {
        case .passed:
            weakest.passed = checked.filter { $0.state == .passed }.reduce(0) { $0 + $1.passed }
        case .failed:
            weakest.failed = checked.filter { $0.state == .failed }.reduce(0) { $0 + $1.failed }
        default:
            break
        }
        return weakest
    }

    /// Weakest `Work.Clash` across writable Git repositories not yet in `main`.
    static func weakestClash(in repos: [WorkRepo]) -> Work.Clash? {
        repos.filter { $0.isWritableGit && $0.main?.state != .inMain && $0.clash != nil }
            .compactMap(\.clash)
            .min { clashRank($0) < clashRank($1) }
    }

    /// Combined `Work.Changes` across writable repositories.
    static func combinedChanges(in repos: [WorkRepo]) -> Work.Changes {
        var total = Work.Changes()
        for repo in repos where !repo.readOnly {
            guard let changes = repo.changes else { continue }
            total.files += changes.files
            total.added += changes.added
            total.removed += changes.removed
            total.openFiles += changes.openFiles
            total.commits += changes.commits
        }
        return total
    }

    /// Orders repositories submodule-first while preserving original order for siblings.
    static func commitOrder(_ repos: [RepoChanges]) -> [RepoChanges] {
        topologicalChildrenFirst(repos, id: \.id, parentID: \.parentRepoID)
    }

    static func commitOrder(_ repos: [WorkRepo]) -> [WorkRepo] {
        topologicalChildrenFirst(repos, id: \.id, parentID: \.parentRepoID)
    }

    private static func topologicalChildrenFirst<T>(
        _ items: [T],
        id: KeyPath<T, String>,
        parentID: KeyPath<T, String?>
    ) -> [T] {
        guard items.count > 1 else { return items }
        var childrenByParent: [String: [Int]] = [:]
        var indexByID: [String: Int] = [:]
        for (index, item) in items.enumerated() {
            indexByID[item[keyPath: id]] = index
        }
        for (index, item) in items.enumerated() {
            if let parent = item[keyPath: parentID], indexByID[parent] != nil, parent != item[keyPath: id] {
                childrenByParent[parent, default: []].append(index)
            }
        }
        var state = Array(repeating: 0, count: items.count) // 0 unvisited, 1 visiting, 2 emitted
        var result: [T] = []
        result.reserveCapacity(items.count)

        func visit(_ index: Int) {
            if state[index] != 0 { return }
            state[index] = 1
            let itemID = items[index][keyPath: id]
            for child in childrenByParent[itemID] ?? [] {
                visit(child)
            }
            state[index] = 2
            result.append(items[index])
        }

        for index in items.indices {
            visit(index)
        }
        return result
    }

    // MARK: 200-repo folding

    /// Caps initial discovery display (default 20) until the user asks to show all.
    static func foldDiscovery<T: Sendable>(
        _ items: [T],
        limit: Int = discoveryLimit,
        showAll: Bool = false
    ) -> FoldedList<T> {
        let cap = max(0, limit)
        if showAll || items.count <= cap {
            return FoldedList(visible: items, folded: [])
        }
        return FoldedList(visible: Array(items.prefix(cap)), folded: Array(items.dropFirst(cap)))
    }

    /// Keeps changed or troubled repositories expanded and folds large clean runs behind one row.
    static func foldChanges(
        _ repos: [RepoChanges],
        showAllClean: Bool = false,
        cleanLimit: Int = cleanOverflowLimit
    ) -> FoldedRepoChanges {
        var expanded: [RepoChanges] = []
        var clean: [RepoChanges] = []
        for repo in repos {
            let needsAttention = repo.hasChanges
                || repo.clash?.state == .lines
                || repo.checks?.state == .failed
                || repo.checks?.state == .stopped
                || (repo.checks?.guardBlocked ?? 0) > 0
                || repo.main?.state == .lost
                || repo.main?.state == .unclear
                || repo.main?.state == .looking
                || (repo.main?.ahead ?? 0) > 0
            if needsAttention {
                expanded.append(repo)
            } else {
                clean.append(repo)
            }
        }
        if showAllClean || clean.count <= max(0, cleanLimit) {
            return FoldedRepoChanges(expanded: expanded, collapsed: clean, hiddenUnchanged: [])
        }
        return FoldedRepoChanges(expanded: expanded, collapsed: [], hiddenUnchanged: clean)
    }

    /// Folds quiet `WorkRepo` entries in `MainView` when a large project has many unchanged repos.
    static func foldWorkRepos(
        _ repos: [WorkRepo],
        showAll: Bool = false,
        quietLimit: Int = cleanOverflowLimit
    ) -> FoldedList<WorkRepo> {
        let sorted = sortedByWeakest(repos)
        if showAll || sorted.count <= max(0, quietLimit) {
            return FoldedList(visible: sorted, folded: [])
        }
        var active: [WorkRepo] = []
        var quiet: [WorkRepo] = []
        for repo in sorted {
            let isQuiet = !repo.hasChanges
                && !repo.isPushRefused
                && repo.clash?.state != .lines
                && repo.checks?.state != .failed
                && (repo.checks?.guardBlocked ?? 0) == 0
                && repo.main?.state != .lost
                && repo.main?.state != .unclear
                && repo.main?.state != .looking
            if isQuiet {
                quiet.append(repo)
            } else {
                active.append(repo)
            }
        }
        if quiet.count <= max(0, quietLimit) {
            return FoldedList(visible: sorted, folded: [])
        }
        return FoldedList(visible: active, folded: quiet)
    }

    // MARK: Duplicate-basename disambiguation

    /// Maps repository IDs to unique display labels, adding parent folders only where basenames collide.
    static func displayNames(for items: [(id: String, name: String, relPath: String)]) -> [String: String] {
        guard !items.isEmpty else { return [:] }
        var segmentsByID: [String: [String]] = [:]
        var labelByID: [String: String] = [:]
        var depthByID: [String: Int] = [:]

        for item in items {
            let parts = normalizedSegments(item.relPath)
            segmentsByID[item.id] = parts
            let base = item.name.isEmpty ? (parts.last ?? item.id) : item.name
            labelByID[item.id] = base
            depthByID[item.id] = 1
        }

        // Expand colliding labels one parent directory at a time until unique or path exhausted.
        while true {
            var groups: [String: [String]] = [:]
            for item in items {
                let key = (labelByID[item.id] ?? item.id).lowercased()
                groups[key, default: []].append(item.id)
            }
            var expandedAny = false
            for ids in groups.values where ids.count > 1 {
                for id in ids {
                    guard let parts = segmentsByID[id] else { continue }
                    let currentDepth = depthByID[id] ?? 1
                    if currentDepth < parts.count {
                        let nextDepth = currentDepth + 1
                        depthByID[id] = nextDepth
                        labelByID[id] = parts.suffix(nextDepth).joined(separator: "/")
                        expandedAny = true
                    }
                }
            }
            if !expandedAny { break }
        }
        return labelByID
    }

    static func displayNames(for repos: [WorkRepo]) -> [String: String] {
        displayNames(for: repos.map { ($0.id, $0.name, $0.relPath) })
    }

    static func displayNames(for repos: [RepoChanges]) -> [String: String] {
        displayNames(for: repos.map { ($0.id, $0.name, $0.relPath) })
    }

    static func displayNames(for repos: [ProjectRepo]) -> [String: String] {
        displayNames(for: repos.map { ($0.id, $0.name, $0.relPath) })
    }

    private static func normalizedSegments(_ raw: String) -> [String] {
        raw.split(separator: "/")
            .map(String.init)
            .filter { !$0.isEmpty && $0 != "." }
    }

    // MARK: Undo merge eligibility

    /// Client-side eligibility check for `Undo merge`; the helper still verifies live tips and clean files.
    static func undoMergeEligibility(for work: Work) -> UndoMergeEligibility {
        guard work.isMultiRepo, let repos = work.repos else {
            return .blocked(reason: Copy.Multi.undoNotMultiRepo)
        }
        guard work.state != .working else {
            return .blocked(reason: Copy.Multi.undoWhileWorking)
        }
        let participants = participatingRepos(in: repos)
        if participants.contains(where: { $0.main?.state == .looking }) {
            return .blocked(reason: Copy.Multi.undoWhileVerifying)
        }
        let merged = participants.filter { repo in
            if let state = repo.landingState { return state == "merged" }
            guard let state = repo.main?.state else { return false }
            return state == .inMain || state == .unclear || state == .lost
        }
        guard !merged.isEmpty else {
            return .blocked(reason: Copy.Multi.undoNothingMerged)
        }
        let isPartial = participants.contains { repo in
            if let state = repo.landingState { return state != "merged" }
            return repo.main?.state == .open
        }
        let names = displayNames(for: repos)
        let pushed = merged.filter(\.isPushed)
        if let firstPushed = pushed.first, !isPartial || pushed.count == merged.count {
            return .blocked(reason: Copy.Multi.undoBlockedPushed(repo: names[firstPushed.id] ?? firstPushed.name))
        }
        return .allowed(onlySafe: isPartial)
    }

    /// Repositories eligible for `Push all` (writable Git repos with a configured remote).
    static func pushableRepos(in repos: [WorkRepo]) -> [WorkRepo] {
        repos.filter { $0.isWritableGit && $0.hasRemote }
    }
}

extension Work {
    var isMultiRepo: Bool { (repos?.count ?? 0) >= 2 }

    var undoMergeEligibility: UndoMergeEligibility {
        MultiRepo.undoMergeEligibility(for: self)
    }
}

// MARK: - Kindly dictionary and optional-array decoding

private struct DynamicKey: CodingKey {
    let stringValue: String
    var intValue: Int? { nil }
    init?(stringValue: String) { self.stringValue = stringValue }
    init?(intValue: Int) { nil }
}

private struct KindlyElement<T: Decodable>: Decodable {
    let value: T?
    init(from decoder: Decoder) throws { value = try? T(from: decoder) }
}

private func decodeKindlyOptionalArray<K: CodingKey, T: Decodable>(
    _ container: KeyedDecodingContainer<K>,
    forKey key: K
) -> [T]? {
    guard container.contains(key), (try? container.decodeNil(forKey: key)) != true else { return nil }
    guard let raw: [KindlyElement<T>] = container.kindly(key) else { return nil }
    let decoded = raw.compactMap(\.value)
    return (decoded.isEmpty && !raw.isEmpty) ? nil : decoded
}

private func decodeStringMap<K: CodingKey>(
    _ container: KeyedDecodingContainer<K>,
    forKey key: K,
    fallback: String? = nil
) -> [String: String] {
    guard let map = try? container.nestedContainer(keyedBy: DynamicKey.self, forKey: key) else { return [:] }
    var result: [String: String] = [:]
    for entryKey in map.allKeys {
        if let value: String = map.kindly(entryKey) {
            result[entryKey.stringValue] = value
        } else if let fallback, (try? map.decodeNil(forKey: entryKey)) != true {
            result[entryKey.stringValue] = fallback
        }
    }
    return result
}

private func decodeObjectMap<K: CodingKey, V: Decodable>(
    _ container: KeyedDecodingContainer<K>,
    forKey key: K
) -> [String: V] {
    guard let map = try? container.nestedContainer(keyedBy: DynamicKey.self, forKey: key) else { return [:] }
    var result: [String: V] = [:]
    for entryKey in map.allKeys {
        if let value: V = map.kindly(entryKey) {
            result[entryKey.stringValue] = value
        }
    }
    return result
}

struct SessionRepositories: Equatable, Sendable {
    var folder: String?
    var selected: [String]?

    func ids(in path: String?) -> [String]? {
        path == folder ? selected : nil
    }

    mutating func toggle(_ id: String, in path: String, available: [String]) {
        guard available.contains(id) else { return }
        var chosen = Set(ids(in: path) ?? available).intersection(available)
        if chosen.contains(id) {
            guard chosen.count > 1 else { return }
            chosen.remove(id)
        } else {
            chosen.insert(id)
        }
        folder = path
        selected = available.filter(chosen.contains)
    }
}
