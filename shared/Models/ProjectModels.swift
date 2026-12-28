import Foundation

/// A folder with sessions and how many are in each state, from `GET /api/projects`.
struct ProjectRow: Decodable, Equatable, Hashable, Identifiable, Sendable {
    let path: String
    var name: String
    var missing = false
    var pinned = false
    var archived = false
    var canOrganize = false
    var needsYou = 0
    var ready = 0
    var working = 0
    var done = 0
    var updatedAt = ""

    var id: String { path }

    enum CodingKeys: String, CodingKey {
        case path, name, ready, working, done, pinned, archived, missing
        case needsYou = "needs_you"
        case updatedAt = "updated_at"
    }

    init(
        path: String,
        name: String? = nil,
        needsYou: Int = 0,
        ready: Int = 0,
        working: Int = 0,
        done: Int = 0,
        updatedAt: String = ""
    ) {
        self.path = path
        self.name = name ?? PathWords.name(path)
        self.needsYou = needsYou
        self.ready = ready
        self.working = working
        self.done = done
        self.updatedAt = updatedAt
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        path = try c.decode(String.self, forKey: .path)
        let decodedName: String? = c.kindly(.name)
        name = (decodedName?.isEmpty == false ? decodedName : nil) ?? PathWords.name(path)
        missing = c.kindly(.missing) ?? false
        canOrganize = c.contains(.pinned) && c.contains(.archived)
        pinned = c.kindly(.pinned) ?? false
        archived = c.kindly(.archived) ?? false
        needsYou = c.kindly(.needsYou) ?? 0
        ready = c.kindly(.ready) ?? 0
        working = c.kindly(.working) ?? 0
        done = c.kindly(.done) ?? 0
        updatedAt = c.kindly(.updatedAt) ?? ""
    }
}

/// One piece of work heading into the target branch of a project.
struct ProjectPiece: Decodable, Equatable, Identifiable, Sendable {
    enum Kind: String, Decodable, Equatable, Sendable {
        case branch, folder, stash, saved, dropped, direct
    }

    enum Stage: String, Decodable, Equatable, Sendable {
        case lost, committed, working, unclear, landed
    }

    struct Clash: Decodable, Equatable, Sendable {
        let piece: String
        var title: String
        var files: [String] = []

        enum CodingKeys: String, CodingKey {
            case piece, title, files
        }

        init(piece: String, title: String, files: [String] = []) {
            self.piece = piece
            self.title = title
            self.files = files
        }

        init(from decoder: Decoder) throws {
            let c = try decoder.container(keyedBy: CodingKeys.self)
            piece = try c.decode(String.self, forKey: .piece)
            title = c.kindly(.title) ?? ""
            files = c.kindly(all: .files)
        }
    }

    let id: String
    var kind: Kind
    var title: String
    var note: String
    var stage: Stage
    var liesAround: Bool
    var session: String?
    var agent: String?
    var branch: String?
    var folder: String?
    var clash: Clash?
    /// Files that clash with the target branch. Empty on older helpers.
    var mainClash: [String] = []
    var commits = 0
    var openFiles = 0
    var lostLines = 0
    var landedAt: String?
    var tip: String?
    var isComplete = true

    enum CodingKeys: String, CodingKey {
        case id, kind, title, note, stage, session, agent, branch, folder, clash, commits, tip
        case liesAround = "lies_around"
        case mainClash = "main_clash"
        case openFiles = "open_files"
        case lostLines = "lost_lines"
        case landedAt = "landed_at"
        case isComplete = "is_complete"
    }

    init(
        id: String,
        kind: Kind = .branch,
        title: String,
        note: String = "",
        stage: Stage = .working,
        liesAround: Bool = false,
        session: String? = nil,
        agent: String? = nil,
        branch: String? = nil,
        folder: String? = nil,
        clash: Clash? = nil,
        mainClash: [String] = [],
        commits: Int = 0,
        openFiles: Int = 0,
        lostLines: Int = 0,
        landedAt: String? = nil,
        tip: String? = nil,
        isComplete: Bool = true
    ) {
        self.id = id
        self.kind = kind
        self.title = title
        self.note = note
        self.stage = stage
        self.liesAround = liesAround
        self.session = session
        self.agent = agent
        self.branch = branch
        self.folder = folder
        self.clash = clash
        self.mainClash = mainClash
        self.commits = commits
        self.openFiles = openFiles
        self.lostLines = lostLines
        self.landedAt = landedAt
        self.tip = tip
        self.isComplete = isComplete
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        id = try c.decode(String.self, forKey: .id)
        kind = c.kindly(.kind) ?? .branch
        title = c.kindly(.title) ?? id
        note = c.kindly(.note) ?? ""
        stage = c.kindly(.stage) ?? .unclear
        liesAround = c.kindly(.liesAround) ?? false
        session = c.kindly(.session)
        agent = c.kindly(.agent)
        branch = c.kindly(.branch)
        folder = c.kindly(.folder)
        clash = c.kindly(.clash)
        mainClash = c.kindly(all: .mainClash)
        commits = c.kindly(.commits) ?? 0
        openFiles = c.kindly(.openFiles) ?? 0
        lostLines = c.kindly(.lostLines) ?? 0
        landedAt = c.kindly(.landedAt)
        tip = c.kindly(.tip)
        isComplete = c.kindly(.isComplete) ?? true
    }
}

/// A program running inside a folder of a project.
struct ProjectProgram: Decodable, Equatable, Identifiable, Sendable {
    let pid: Int
    var startedAt: String
    var seconds = 0
    var name: String
    var command: String
    var folder: String
    var project: String
    var session: String?
    var repoID: String?
    var ports: [Int] = []
    var cpu: Double = 0
    var memory: Int64 = 0
    var isAgent = false
    var isLeftOver = false
    var runsAway = false
    var note: String?

    /// PIDs can be reused, so the start time disambiguates a process.
    var id: String { "\(pid):\(startedAt)" }

    enum CodingKeys: String, CodingKey {
        case repoID = "repo_id"
        case pid, seconds, name, command, folder, project, session, ports, cpu, memory, note
        case startedAt = "started_at"
        case isAgent = "is_agent"
        case isLeftOver = "is_left_over"
        case runsAway = "runs_away"
    }

    init(
        pid: Int,
        startedAt: String = "",
        seconds: Int = 0,
        name: String,
        command: String = "",
        folder: String = "",
        project: String = "",
        session: String? = nil,
        ports: [Int] = [],
        cpu: Double = 0,
        memory: Int64 = 0,
        isAgent: Bool = false,
        isLeftOver: Bool = false,
        runsAway: Bool = false,
        note: String? = nil
    ) {
        self.pid = pid
        self.startedAt = startedAt
        self.seconds = seconds
        self.name = name
        self.command = command
        self.folder = folder
        self.project = project
        self.session = session
        self.ports = ports
        self.cpu = cpu
        self.memory = memory
        self.isAgent = isAgent
        self.isLeftOver = isLeftOver
        self.runsAway = runsAway
        self.note = note
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        pid = try c.decode(Int.self, forKey: .pid)
        startedAt = c.kindly(.startedAt) ?? ""
        seconds = c.kindly(.seconds) ?? 0
        name = c.kindly(.name) ?? "\(pid)"
        command = c.kindly(.command) ?? ""
        folder = c.kindly(.folder) ?? ""
        project = c.kindly(.project) ?? ""
        session = c.kindly(.session)
        repoID = c.kindly(.repoID)
        ports = c.kindly(all: .ports)
        cpu = c.kindly(.cpu) ?? 0
        memory = c.kindly(.memory) ?? 0
        isAgent = c.kindly(.isAgent) ?? false
        isLeftOver = c.kindly(.isLeftOver) ?? false
        runsAway = c.kindly(.runsAway) ?? false
        note = c.kindly(.note)
    }
}

/// Answer from `POST /api/running/stop`.
struct StoppedProgram: Decodable, Equatable, Sendable {
    var hasEnded: Bool
    var line: String

    enum CodingKeys: String, CodingKey {
        case line
        case hasEnded = "has_ended"
    }

    init(hasEnded: Bool, line: String = "") {
        self.hasEnded = hasEnded
        self.line = line
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        hasEnded = c.kindly(.hasEnded) ?? false
        line = c.kindly(.line) ?? ""
    }
}

/// Full state of one project folder from `GET /api/project`.
struct CheckpointSelection: Equatable, Sendable {
    let names: [String]

    init(_ text: String) {
        var seen = Set<String>()
        names = text.components(separatedBy: .newlines)
            .map { $0.trimmingCharacters(in: .whitespaces) }
            .filter { !$0.isEmpty && seen.insert($0).inserted }
    }
}

struct ProjectPicture: Decodable, Equatable, Sendable {
    enum LandsBy: String, Codable, Equatable, Sendable {
        case merge
        case pullRequest = "pull_request"
    }

    let path: String
    var name: String
    var hasGit: Bool
    var target: String?
    var headline: String
    var detail: String?
    var pieces: [ProjectPiece] = []
    var moreLanded = 0
    var lastMerge: WorkPiece.Commit?
    var isLooking = false
    var lookedAt: String?
    var isComplete = true
    var programs: [ProjectProgram] = []
    var runningProblem: String?
    var checks: [Check] = []
    var checksByItself = true
    var landsBy: LandsBy = .merge
    var mergeQueue: MergeQueue?
    var takesRequests = false
    var alwaysAllowed: [String] = []
    var allowedSince: [String: Double] = [:]
    /// Shallow root HTML files in the folder, `index.html` first. Empty on older helpers.
    var copyFolders: [String]?
    var checkpointIgnored: [String]?
    var webPages: [String] = []

    enum CodingKeys: String, CodingKey {
        case path, name, target, headline, detail, pieces, programs, checks
        case runningProblem = "running_problem"
        case hasGit = "has_git"
        case moreLanded = "more_landed"
        case lastMerge = "last_merge"
        case isLooking = "is_looking"
        case lookedAt = "looked_at"
        case isComplete = "is_complete"
        case checksByItself = "checks_by_itself"
        case landsBy = "lands_by"
        case mergeQueue = "merge_queue"
        case takesRequests = "takes_requests"
        case alwaysAllowed = "always_allowed"
        case allowedSince = "allowed_since"
        case copyFolders = "copy_folders"
        case checkpointIgnored = "checkpoint_ignored"
        case webPages = "web_pages"
    }

    init(
        path: String,
        name: String? = nil,
        hasGit: Bool = true,
        target: String? = nil,
        headline: String = "",
        detail: String? = nil,
        pieces: [ProjectPiece] = [],
        moreLanded: Int = 0,
        lastMerge: WorkPiece.Commit? = nil,
        isLooking: Bool = false,
        lookedAt: String? = nil,
        isComplete: Bool = true,
        programs: [ProjectProgram] = [],
        checks: [Check] = [],
        checksByItself: Bool = true,
        landsBy: LandsBy = .merge,
        takesRequests: Bool = false,
        alwaysAllowed: [String] = [],
        webPages: [String] = []
    ) {
        self.path = path
        self.name = name ?? PathWords.name(path)
        self.hasGit = hasGit
        self.target = target
        self.headline = headline
        self.detail = detail
        self.pieces = pieces
        self.moreLanded = moreLanded
        self.lastMerge = lastMerge
        self.isLooking = isLooking
        self.lookedAt = lookedAt
        self.isComplete = isComplete
        self.programs = programs
        self.checks = checks
        self.checksByItself = checksByItself
        self.landsBy = landsBy
        self.takesRequests = takesRequests
        self.alwaysAllowed = alwaysAllowed
        self.webPages = webPages
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        path = try c.decode(String.self, forKey: .path)
        let decodedName: String? = c.kindly(.name)
        name = (decodedName?.isEmpty == false ? decodedName : nil) ?? PathWords.name(path)
        hasGit = c.kindly(.hasGit) ?? false
        target = c.kindly(.target)
        headline = c.kindly(.headline) ?? ""
        detail = c.kindly(.detail)
        pieces = c.kindly(all: .pieces)
        moreLanded = c.kindly(.moreLanded) ?? 0
        lastMerge = c.kindly(.lastMerge)
        isLooking = c.kindly(.isLooking) ?? false
        lookedAt = c.kindly(.lookedAt)
        isComplete = c.kindly(.isComplete) ?? true
        runningProblem = c.kindly(.runningProblem)
        programs = c.kindly(all: .programs)
        checks = c.kindly(all: .checks)
        checksByItself = c.kindly(.checksByItself) ?? true
        landsBy = c.kindly(.landsBy) ?? .merge
        mergeQueue = c.kindly(.mergeQueue)
        takesRequests = c.kindly(.takesRequests) ?? false
        alwaysAllowed = c.kindly(all: .alwaysAllowed)
        allowedSince = c.kindly(.allowedSince) ?? [:]
        copyFolders = c.kindly(.copyFolders)
        checkpointIgnored = c.kindly(.checkpointIgnored)
        webPages = c.kindly(all: .webPages)
    }
}

/// Only non-nil fields are encoded so `PATCH /api/project` updates one setting at a time.
enum ProjectMove: Equatable, Sendable {
    case pin(Bool)
    case archive(Bool)

    var change: ProjectChange {
        var change = ProjectChange()
        switch self {
        case let .pin(value): change.pinned = value
        case let .archive(value): change.archived = value
        }
        return change
    }

    var inverse: ProjectMove {
        switch self {
        case let .pin(value): return .pin(!value)
        case let .archive(value): return .archive(!value)
        }
    }

    var verb: String {
        switch self {
        case let .pin(value): return value ? Copy.List.pinnedVerb : Copy.List.unpinnedVerb
        case let .archive(value): return value ? Copy.List.archivedVerb : Copy.List.unarchivedVerb
        }
    }
}

struct ProjectChange: Encodable, Equatable, Sendable {
    var pinned: Bool?
    var archived: Bool?
    var checks: [ChosenCheck]?
    var checksByItself: Bool?
    var landsBy: ProjectPicture.LandsBy?
    var copyFolders: [String]?
    var noLongerAllowed: [String]?

    enum CodingKeys: String, CodingKey {
        case checks, pinned, archived
        case checksByItself = "checks_by_itself"
        case landsBy = "lands_by"
        case copyFolders = "copy_folders"
        case noLongerAllowed = "no_longer_allowed"
    }

    init(
        checks: [ChosenCheck]? = nil,
        checksByItself: Bool? = nil,
        landsBy: ProjectPicture.LandsBy? = nil,
        noLongerAllowed: [String]? = nil
    ) {
        self.checks = checks
        self.checksByItself = checksByItself
        self.landsBy = landsBy
        self.noLongerAllowed = noLongerAllowed
    }
}

/// A saved project checkpoint from `/api/project/checkpoints`.
struct ProjectCheckpoint: Decodable, Equatable, Hashable, Identifiable, Sendable {
    enum Kind: String, Decodable, Equatable, Hashable, Sendable {
        case byHand = "by_hand"
        case byItself = "by_itself"
        case before
    }

    let id: String
    var title: String
    var kind: Kind = .byHand
    var at = ""
    var branch = ""
    var tree = ""
    var files = 0

    enum CodingKeys: String, CodingKey {
        case id, title, kind, at, branch, tree, files
    }

    init(
        id: String,
        title: String,
        kind: Kind = .byHand,
        at: String = "",
        branch: String = "",
        tree: String = "",
        files: Int = 0
    ) {
        self.id = id
        self.title = title
        self.kind = kind
        self.at = at
        self.branch = branch
        self.tree = tree
        self.files = files
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        id = try c.decode(String.self, forKey: .id)
        title = c.kindly(.title) ?? ""
        kind = c.kindly(.kind) ?? .byHand
        at = c.kindly(.at) ?? ""
        branch = c.kindly(.branch) ?? ""
        tree = c.kindly(.tree) ?? ""
        files = c.kindly(.files) ?? 0
    }
}

/// Files that restoring a checkpoint would touch.
struct ProjectCheckpointPreview: Decodable, Equatable, Sendable {
    enum Kind: String, Decodable, Equatable, Sendable {
        case changed, created, removed
    }

    struct Change: Decodable, Equatable, Identifiable, Sendable {
        let path: String
        var kind: Kind = .changed

        var id: String { path }

        enum CodingKeys: String, CodingKey { case path, kind }

        init(path: String, kind: Kind = .changed) {
            self.path = path
            self.kind = kind
        }

        init(from decoder: Decoder) throws {
            let c = try decoder.container(keyedBy: CodingKeys.self)
            path = try c.decode(String.self, forKey: .path)
            kind = c.kindly(.kind) ?? .changed
        }
    }

    var changes: [Change] = []
    var cannotRestore: [String] = []
    var branchMoved = false

    enum CodingKeys: String, CodingKey {
        case changes
        case cannotRestore = "cannot_restore"
        case branchMoved = "branch_moved"
    }

    init(changes: [Change] = [], branchMoved: Bool = false) {
        self.changes = changes
        self.branchMoved = branchMoved
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        changes = c.kindly(all: .changes)
        cannotRestore = c.kindly(all: .cannotRestore)
        branchMoved = c.kindly(.branchMoved) ?? false
    }
}

/// Result of restoring a checkpoint, including the safety snapshot for undo.
struct ProjectCheckpointRestore: Decodable, Equatable, Sendable {
    var files: [String] = []
    var movedAside: [String] = []
    var movedTo: String?
    var before: ProjectCheckpoint?

    enum CodingKeys: String, CodingKey {
        case files, before
        case movedAside = "moved_aside"
        case movedTo = "moved_to"
    }

    init(files: [String] = [], movedAside: [String] = [], movedTo: String? = nil, before: ProjectCheckpoint? = nil) {
        self.files = files
        self.movedAside = movedAside
        self.movedTo = movedTo
        self.before = before
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        files = c.kindly(all: .files)
        movedAside = c.kindly(all: .movedAside)
        movedTo = c.kindly(.movedTo)
        before = c.kindly(.before)
    }
}

/// Encodes and parses `hypergravity://project?path=<encoded>` URLs.
enum ProjectURL {
    static let scheme = "hypergravity"
    static let host = "project"

    static func url(for path: String) -> URL? {
        guard isValidPath(path) else { return nil }
        var parts = URLComponents()
        parts.scheme = scheme
        parts.host = host
        parts.queryItems = [URLQueryItem(name: "path", value: path)]
        // URLComponents leaves literal '+' unencoded, which query decoders treat as space.
        parts.percentEncodedQuery = parts.percentEncodedQuery?.replacingOccurrences(of: "+", with: "%2B")
        return parts.url
    }

    static func path(from url: URL) -> String? {
        guard let components = URLComponents(url: url, resolvingAgainstBaseURL: false),
              components.scheme?.lowercased() == scheme,
              components.host?.lowercased() == host,
              components.user == nil,
              components.password == nil,
              components.fragment == nil,
              components.path.isEmpty || components.path == "/",
              let items = components.queryItems else {
            return nil
        }
        let matches = items.filter { $0.name.lowercased() == "path" }
        guard matches.count == 1, let value = matches[0].value, isValidPath(value) else {
            return nil
        }
        return value
    }

    private static func isValidPath(_ path: String) -> Bool {
        !path.isEmpty &&
            path.hasPrefix("/") &&
            !path.unicodeScalars.contains(where: { CharacterSet.controlCharacters.contains($0) })
    }
}

/// Where tapping Projects on iPhone navigates: directly into a sole project, or to the list.
enum ProjectEntryRoute: Equatable, Sendable {
    case project(String)
    case projects

    init(_ projects: [ProjectRow]) {
        if projects.count == 1 && !projects[0].canOrganize {
            self = .project(projects[0].path)
        } else {
            self = .projects
        }
    }
}
