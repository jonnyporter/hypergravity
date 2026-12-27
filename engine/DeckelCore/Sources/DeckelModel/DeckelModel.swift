import Foundation

// MARK: - Errors

public enum DeckelError: Error, LocalizedError, Sendable, Equatable {
    case invalidPath(String)
    case notAGitRepository(String)
    case commandFailed(executable: String, exitCode: Int32, stderr: String)
    case commandTimedOut(executable: String, timeoutSeconds: Double)
    case gitLockPresent(String)
    case safetyCheckpointFailed(String)
    case restoreVerificationFailed(String)
    case patchConflict(String)
    case protectedProcess(pid: Int32, reason: String)
    case processIdentityMismatch(pid: Int32)
    case processNotFound(pid: Int32)
    case signalFailed(pid: Int32, errno: Int32)
    case databaseError(String)
    case gateBlocked(String)
    case cancelled

    public var errorDescription: String? {
        switch self {
        case .invalidPath(let path):
            return "Invalid path: \(path)"
        case .notAGitRepository(let path):
            return "Not a Git repository: \(path)"
        case .commandFailed(let exe, let code, let stderr):
            let trimmed = stderr.trimmingCharacters(in: .whitespacesAndNewlines)
            return trimmed.isEmpty ? "\(exe) exited with code \(code)." : "\(exe) failed (\(code)): \(trimmed)"
        case .commandTimedOut(let exe, let timeout):
            return "\(exe) timed out after \(Int(timeout))s."
        case .gitLockPresent(let path):
            return "Git index lock is held by another process (\(path)). Wait for the active agent to finish and retry."
        case .safetyCheckpointFailed(let detail):
            return "Safety checkpoint failed. Restore aborted without modifying files: \(detail)"
        case .restoreVerificationFailed(let detail):
            return "Restore verification failed: \(detail)"
        case .patchConflict(let detail):
            return "Patch could not be applied cleanly: \(detail)"
        case .protectedProcess(let pid, let reason):
            return "Blocked signal to protected PID \(pid): \(reason)"
        case .processIdentityMismatch(let pid):
            return "Process identity for PID \(pid) changed before signaling. Signal aborted."
        case .processNotFound(let pid):
            return "Process PID \(pid) is no longer running."
        case .signalFailed(let pid, let code):
            return "Failed to signal PID \(pid) (errno \(code))."
        case .databaseError(let detail):
            return "Local storage error: \(detail)"
        case .gateBlocked(let detail):
            return "Gate blocked: \(detail)"
        case .cancelled:
            return "Operation cancelled."
        }
    }
}

// MARK: - Command Result

public struct CommandResult: Sendable, Equatable {
    public let executable: String
    public let arguments: [String]
    public let exitCode: Int32
    public let signalCode: Int32?
    public let stdout: Data
    public let stderr: Data
    public let timedOut: Bool
    public let cancelled: Bool
    public let durationSeconds: Double
    /// True when the command printed more than the caller allowed and the rest was dropped.
    public let outputTruncated: Bool

    public var stdoutString: String {
        String(decoding: stdout, as: UTF8.self)
    }

    public var stderrString: String {
        String(decoding: stderr, as: UTF8.self)
    }

    public var succeeded: Bool {
        exitCode == 0 && !timedOut && !cancelled && signalCode == nil
    }

    public init(
        executable: String,
        arguments: [String],
        exitCode: Int32,
        signalCode: Int32? = nil,
        stdout: Data,
        stderr: Data,
        timedOut: Bool = false,
        cancelled: Bool = false,
        durationSeconds: Double = 0,
        outputTruncated: Bool = false
    ) {
        self.executable = executable
        self.arguments = arguments
        self.exitCode = exitCode
        self.signalCode = signalCode
        self.stdout = stdout
        self.stderr = stderr
        self.timedOut = timedOut
        self.cancelled = cancelled
        self.durationSeconds = durationSeconds
        self.outputTruncated = outputTruncated
    }
}

// MARK: - Agent & Workspace Models

public enum AgentKind: String, Codable, Sendable, CaseIterable, Hashable {
    case claudeCode = "Claude Code"
    case codex = "Codex"
    case antigravity = "Antigravity"
    case cursor = "Cursor"
    case aider = "Aider"
    case custom = "Agent"

    public var symbolName: String {
        switch self {
        case .claudeCode: return "sparkles"
        case .codex: return "terminal"
        case .antigravity: return "orbit"
        case .cursor: return "cursorarrow.rays"
        case .aider: return "cpu"
        case .custom: return "bolt.horizontal"
        }
    }
}

public enum ConflictSeverity: String, Codable, Sendable, Comparable, Hashable {
    case none
    case overlap
    case reviewRequired
    case mergeConflict

    private var rank: Int {
        switch self {
        case .none: return 0
        case .overlap: return 1
        case .reviewRequired: return 2
        case .mergeConflict: return 3
        }
    }

    public static func < (lhs: ConflictSeverity, rhs: ConflictSeverity) -> Bool {
        lhs.rank < rhs.rank
    }

    public var displayLabel: String {
        switch self {
        case .none: return "Clear"
        case .overlap: return "File Overlap"
        case .reviewRequired: return "Review Required"
        case .mergeConflict: return "Merge Conflict"
        }
    }
}

public struct Worktree: Identifiable, Codable, Sendable, Hashable {
    public let id: String
    public let repoID: String
    public let name: String
    public let rootPath: String
    public let gitDir: String
    public let commonDir: String
    public var branch: String?
    public var headOID: String?
    public var isMain: Bool
    public var isDetached: Bool
    public var isLocked: Bool
    public var isPrunable: Bool
    public var stagedCount: Int
    public var unstagedCount: Int
    public var untrackedCount: Int
    public var conflictSeverity: ConflictSeverity
    public var detectedAgent: AgentKind?
    public var lastActivity: Date?

    public var dirtyCount: Int {
        stagedCount + unstagedCount + untrackedCount
    }

    public var isDirty: Bool {
        dirtyCount > 0
    }

    public var displayBranch: String {
        if let branch, !branch.isEmpty {
            return branch
        }
        if let headOID, !headOID.isEmpty {
            return "detached@\(String(headOID.prefix(7)))"
        }
        return "unborn"
    }

    public var rootURL: URL {
        URL(fileURLWithPath: rootPath)
    }

    public init(
        id: String,
        repoID: String,
        name: String,
        rootPath: String,
        gitDir: String,
        commonDir: String,
        branch: String? = nil,
        headOID: String? = nil,
        isMain: Bool = false,
        isDetached: Bool = false,
        isLocked: Bool = false,
        isPrunable: Bool = false,
        stagedCount: Int = 0,
        unstagedCount: Int = 0,
        untrackedCount: Int = 0,
        conflictSeverity: ConflictSeverity = .none,
        detectedAgent: AgentKind? = nil,
        lastActivity: Date? = nil
    ) {
        self.id = id
        self.repoID = repoID
        self.name = name
        self.rootPath = rootPath
        self.gitDir = gitDir
        self.commonDir = commonDir
        self.branch = branch
        self.headOID = headOID
        self.isMain = isMain
        self.isDetached = isDetached
        self.isLocked = isLocked
        self.isPrunable = isPrunable
        self.stagedCount = stagedCount
        self.unstagedCount = unstagedCount
        self.untrackedCount = untrackedCount
        self.conflictSeverity = conflictSeverity
        self.detectedAgent = detectedAgent
        self.lastActivity = lastActivity
    }
}

public struct Workspace: Identifiable, Codable, Sendable, Hashable {
    public let id: String
    public let name: String
    public let watchedRootPath: String
    public let commonGitDir: String
    public var worktrees: [Worktree]

    public var totalDirtyFiles: Int {
        worktrees.reduce(0) { $0 + $1.dirtyCount }
    }

    public var maxConflictSeverity: ConflictSeverity {
        worktrees.map(\.conflictSeverity).max() ?? .none
    }

    public init(
        id: String,
        name: String,
        watchedRootPath: String,
        commonGitDir: String,
        worktrees: [Worktree]
    ) {
        self.id = id
        self.name = name
        self.watchedRootPath = watchedRootPath
        self.commonGitDir = commonGitDir
        self.worktrees = worktrees
    }
}

// MARK: - Conflict Radar

public struct ConflictItem: Identifiable, Codable, Sendable, Hashable {
    public let id: String
    public let repoID: String
    public let repoName: String
    public let worktreeAID: String
    public let worktreeAName: String
    public let worktreeABranch: String
    public let worktreeBID: String
    public let worktreeBName: String
    public let worktreeBBranch: String
    public let severity: ConflictSeverity
    public let paths: [String]
    public let summary: String
    public let detectedAt: Date
    /// Files that both changed as well, and that Git can join.
    public var joinablePaths: [String] = []

    public init(
        id: String,
        repoID: String,
        repoName: String,
        worktreeAID: String,
        worktreeAName: String,
        worktreeABranch: String,
        worktreeBID: String,
        worktreeBName: String,
        worktreeBBranch: String,
        severity: ConflictSeverity,
        paths: [String],
        summary: String,
        detectedAt: Date = Date(),
        joinablePaths: [String] = []
    ) {
        self.id = id
        self.joinablePaths = joinablePaths
        self.repoID = repoID
        self.repoName = repoName
        self.worktreeAID = worktreeAID
        self.worktreeAName = worktreeAName
        self.worktreeABranch = worktreeABranch
        self.worktreeBID = worktreeBID
        self.worktreeBName = worktreeBName
        self.worktreeBBranch = worktreeBBranch
        self.severity = severity
        self.paths = paths
        self.summary = summary
        self.detectedAt = detectedAt
    }
}

// MARK: - Checkpoints & Safe Restore

public enum CheckpointTrigger: String, Codable, Sendable, Hashable {
    case manual
    case hook
    case quiet
    case preRestore
    case preRevert
    case preGate

    public var displayLabel: String {
        switch self {
        case .manual: return "Manual"
        case .hook: return "Agent Hook"
        case .quiet: return "Auto Quiet"
        case .preRestore: return "Pre-Restore Safety"
        case .preRevert: return "Pre-Revert Safety"
        case .preGate: return "Gate Snapshot"
        }
    }
}

public struct IgnoredCloneEntry: Codable, Sendable, Hashable, Identifiable {
    public var id: String { relativePath }
    public let relativePath: String
    public let vaultPath: String
    public let byteSize: Int64
    public let usedAPFSClone: Bool
    /// True for a file or folder that a restore had to move out of the way because Git was ignoring it.
    /// Restoring the safety checkpoint always puts it back.
    public let wasDisplaced: Bool?
    /// Undo must put back the absence of a file created by a restore.
    public let wasAbsent: Bool?

    public init(
        relativePath: String,
        vaultPath: String,
        byteSize: Int64,
        usedAPFSClone: Bool,
        wasDisplaced: Bool? = nil,
        wasAbsent: Bool? = nil
    ) {
        self.relativePath = relativePath
        self.vaultPath = vaultPath
        self.byteSize = byteSize
        self.usedAPFSClone = usedAPFSClone
        self.wasDisplaced = wasDisplaced
        self.wasAbsent = wasAbsent
    }
}

public struct Checkpoint: Identifiable, Codable, Sendable, Hashable {
    public let id: UUID
    public let worktreeID: String
    public let worktreePath: String
    public let branchName: String
    public let refName: String
    public let commitOID: String
    public let treeOID: String
    public let headOID: String?
    public let indexTreeOID: String?
    public let trigger: CheckpointTrigger
    public var label: String
    public let createdAt: Date
    public var isPinned: Bool
    public let changedFileCount: Int
    public var ignoredClones: [IgnoredCloneEntry]
    public let isSafetyBackup: Bool
    /// Commit holding what a plain Git tree cannot: the staging area, exact bytes of converted files, file modes.
    /// Nil on checkpoints made before this was recorded.
    public let sidecarCommitOID: String?
    /// Fingerprint of HEAD plus any merge, rebase, cherry-pick or revert that was in progress.
    public let repositoryState: String?
    /// Submodules and nested repositories. Their contents belong to their own history and are never captured or touched.
    public let nestedRepositories: [String]?

    public var shortTree: String {
        String(treeOID.prefix(8))
    }

    public var deckelRefName: String {
        "refs/deckel/checkpoints/\(id.uuidString.lowercased())"
    }

    public init(
        id: UUID = UUID(),
        worktreeID: String,
        worktreePath: String,
        branchName: String,
        refName: String,
        commitOID: String,
        treeOID: String,
        headOID: String?,
        indexTreeOID: String?,
        trigger: CheckpointTrigger,
        label: String,
        createdAt: Date = Date(),
        isPinned: Bool = false,
        changedFileCount: Int = 0,
        ignoredClones: [IgnoredCloneEntry] = [],
        isSafetyBackup: Bool = false,
        sidecarCommitOID: String? = nil,
        repositoryState: String? = nil,
        nestedRepositories: [String]? = nil
    ) {
        self.id = id
        self.worktreeID = worktreeID
        self.worktreePath = worktreePath
        self.branchName = branchName
        self.refName = refName
        self.commitOID = commitOID
        self.treeOID = treeOID
        self.headOID = headOID
        self.indexTreeOID = indexTreeOID
        self.trigger = trigger
        self.label = label
        self.createdAt = createdAt
        self.isPinned = isPinned
        self.changedFileCount = changedFileCount
        self.ignoredClones = ignoredClones
        self.isSafetyBackup = isSafetyBackup
        self.sidecarCommitOID = sidecarCommitOID
        self.repositoryState = repositoryState
        self.nestedRepositories = nestedRepositories
    }
}

public enum RestoreChangeKind: String, Codable, Sendable, Hashable {
    case modify
    case create
    case quarantine
}

public struct RestoreFileChange: Identifiable, Codable, Sendable, Hashable {
    public var id: String { "\(kind.rawValue):\(path)" }
    public let path: String
    public let kind: RestoreChangeKind

    public init(path: String, kind: RestoreChangeKind) {
        self.path = path
        self.kind = kind
    }
}

public struct RestorePreview: Identifiable, Sendable, Equatable {
    public let liveTree: String?
    public var id: String {
        "\(targetCheckpoint.id.uuidString):\(selectedPaths?.joined(separator: ",") ?? "all")"
    }
    public let targetCheckpoint: Checkpoint
    public let selectedPaths: [String]?
    public let changes: [RestoreFileChange]
    public let headChangedSinceCheckpoint: Bool
    public let ignoredClonesAvailable: [IgnoredCloneEntry]
    /// Things the restore will deliberately leave alone, in plain language.
    public let notes: [String]

    public var isEmpty: Bool {
        changes.isEmpty && ignoredClonesAvailable.isEmpty
    }

    public init(
        targetCheckpoint: Checkpoint,
        liveTree: String? = nil,
        selectedPaths: [String]? = nil,
        changes: [RestoreFileChange],
        headChangedSinceCheckpoint: Bool,
        ignoredClonesAvailable: [IgnoredCloneEntry] = [],
        notes: [String] = []
    ) {
        self.targetCheckpoint = targetCheckpoint
        self.liveTree = liveTree
        self.selectedPaths = selectedPaths
        self.changes = changes
        self.headChangedSinceCheckpoint = headChangedSinceCheckpoint
        self.ignoredClonesAvailable = ignoredClonesAvailable
        self.notes = notes
    }
}

public struct RestoreResult: Sendable, Equatable {
    public let targetCheckpoint: Checkpoint
    public let safetyCheckpoint: Checkpoint
    public let restoredPaths: [String]
    public let quarantinedPaths: [String]
    public let quarantineDirectory: String?
    public let verified: Bool
    public let completedAt: Date
    /// True when the staging area was put back as well as the files.
    public let stagingRestored: Bool
    /// True when copies of ignored files such as .env were put back.
    public let ignoredFilesRestored: Bool
    /// Things the restore deliberately left alone, in plain language.
    public let notes: [String]

    public init(
        targetCheckpoint: Checkpoint,
        safetyCheckpoint: Checkpoint,
        restoredPaths: [String],
        quarantinedPaths: [String],
        quarantineDirectory: String?,
        verified: Bool,
        completedAt: Date = Date(),
        stagingRestored: Bool = false,
        ignoredFilesRestored: Bool = false,
        notes: [String] = []
    ) {
        self.targetCheckpoint = targetCheckpoint
        self.safetyCheckpoint = safetyCheckpoint
        self.restoredPaths = restoredPaths
        self.quarantinedPaths = quarantinedPaths
        self.quarantineDirectory = quarantineDirectory
        self.verified = verified
        self.completedAt = completedAt
        self.stagingRestored = stagingRestored
        self.ignoredFilesRestored = ignoredFilesRestored
        self.notes = notes
    }
}

// MARK: - Diff & Approvals

public enum DiffLayer: String, Codable, Sendable, CaseIterable, Hashable {
    case working = "Working"
    case staged = "Staged"
    case untracked = "Untracked"
}

public enum DiffFileStatus: String, Codable, Sendable, Hashable {
    case modified = "M"
    case added = "A"
    case deleted = "D"
    case renamed = "R"
    case untracked = "?"
    case binary = "B"
}

public enum DiffLineKind: String, Codable, Sendable, Hashable {
    case context
    case addition
    case deletion
    case noNewline
}

public struct DiffLine: Identifiable, Sendable, Hashable {
    public let id: String
    public let kind: DiffLineKind
    public let oldLineNumber: Int?
    public let newLineNumber: Int?
    public let text: String

    public init(
        id: String,
        kind: DiffLineKind,
        oldLineNumber: Int?,
        newLineNumber: Int?,
        text: String
    ) {
        self.id = id
        self.kind = kind
        self.oldLineNumber = oldLineNumber
        self.newLineNumber = newLineNumber
        self.text = text
    }
}

public struct DiffHunk: Identifiable, Sendable, Hashable {
    public let id: String
    public let filePath: String
    public let layer: DiffLayer
    public let header: String
    public let oldStart: Int
    public let oldCount: Int
    public let newStart: Int
    public let newCount: Int
    public let lines: [DiffLine]
    public let hunkHash: String
    public let oldBlobOID: String
    public let newBlobOID: String
    public let rawHunkText: String
    /// The original bytes, set only when they are not valid UTF-8 and `rawHunkText` is an approximation.
    public let rawHunkBytes: Data?
    public var isApproved: Bool

    public var additions: Int {
        lines.filter { $0.kind == .addition }.count
    }

    public var deletions: Int {
        lines.filter { $0.kind == .deletion }.count
    }

    public init(
        id: String,
        filePath: String,
        layer: DiffLayer,
        header: String,
        oldStart: Int,
        oldCount: Int,
        newStart: Int,
        newCount: Int,
        lines: [DiffLine],
        hunkHash: String,
        oldBlobOID: String,
        newBlobOID: String,
        rawHunkText: String,
        rawHunkBytes: Data? = nil,
        isApproved: Bool = false
    ) {
        self.id = id
        self.filePath = filePath
        self.layer = layer
        self.header = header
        self.oldStart = oldStart
        self.oldCount = oldCount
        self.newStart = newStart
        self.newCount = newCount
        self.lines = lines
        self.hunkHash = hunkHash
        self.oldBlobOID = oldBlobOID
        self.newBlobOID = newBlobOID
        self.rawHunkText = rawHunkText
        self.rawHunkBytes = rawHunkBytes
        self.isApproved = isApproved
    }
}

public struct DiffFile: Identifiable, Sendable, Hashable {
    public let id: String
    public let path: String
    public let oldPath: String?
    public let layer: DiffLayer
    public let status: DiffFileStatus
    public let oldBlobOID: String
    public let newBlobOID: String
    public let isBinary: Bool
    public let isLarge: Bool
    public let isLockfile: Bool
    public let headerLines: [String]
    public var hunks: [DiffHunk]

    public var additions: Int {
        hunks.reduce(0) { $0 + $1.additions }
    }

    public var deletions: Int {
        hunks.reduce(0) { $0 + $1.deletions }
    }

    public var approvedHunkCount: Int {
        hunks.filter(\.isApproved).count
    }

    public var allHunksApproved: Bool {
        !hunks.isEmpty && approvedHunkCount == hunks.count
    }

    public init(
        id: String,
        path: String,
        oldPath: String? = nil,
        layer: DiffLayer,
        status: DiffFileStatus,
        oldBlobOID: String,
        newBlobOID: String,
        isBinary: Bool = false,
        isLarge: Bool = false,
        isLockfile: Bool = false,
        headerLines: [String] = [],
        hunks: [DiffHunk] = []
    ) {
        self.id = id
        self.path = path
        self.oldPath = oldPath
        self.layer = layer
        self.status = status
        self.oldBlobOID = oldBlobOID
        self.newBlobOID = newBlobOID
        self.isBinary = isBinary
        self.isLarge = isLarge
        self.isLockfile = isLockfile
        self.headerLines = headerLines
        self.hunks = hunks
    }
}

public struct Approval: Identifiable, Codable, Sendable, Hashable {
    public let id: String
    public let worktreeID: String
    public let path: String
    public let layer: DiffLayer
    public let oldBlobOID: String
    public let newBlobOID: String
    public let hunkHash: String
    public let approvedAt: Date

    public static func makeID(
        worktreeID: String,
        path: String,
        layer: DiffLayer,
        oldBlobOID: String,
        newBlobOID: String,
        hunkHash: String
    ) -> String {
        "\(worktreeID)|\(layer.rawValue)|\(path)|\(oldBlobOID)|\(newBlobOID)|\(hunkHash)"
    }

    public init(
        worktreeID: String,
        path: String,
        layer: DiffLayer,
        oldBlobOID: String,
        newBlobOID: String,
        hunkHash: String,
        approvedAt: Date = Date()
    ) {
        self.id = Self.makeID(
            worktreeID: worktreeID,
            path: path,
            layer: layer,
            oldBlobOID: oldBlobOID,
            newBlobOID: newBlobOID,
            hunkHash: hunkHash
        )
        self.worktreeID = worktreeID
        self.path = path
        self.layer = layer
        self.oldBlobOID = oldBlobOID
        self.newBlobOID = newBlobOID
        self.hunkHash = hunkHash
        self.approvedAt = approvedAt
    }
}

// MARK: - Integration Gates

public enum GatePreset: String, Codable, Sendable, CaseIterable, Hashable {
    case swiftTest = "Swift Test"
    case xcodebuild = "Xcode Build"
    case npmBuild = "npm Build"
    case npmTest = "npm Test"
    case custom = "Custom"
}

public struct GateSpec: Identifiable, Codable, Sendable, Hashable {
    public let id: UUID
    public let workspacePath: String
    public var name: String
    public var executable: String
    public var arguments: [String]
    public var relativeCWD: String
    public var timeoutSeconds: Int
    public var preset: GatePreset
    public var isTrusted: Bool

    public var commandSummary: String {
        // A command as somebody wrote it.
        if ["/bin/zsh", "/bin/sh"].contains(executable), arguments.count == 2, arguments[0] == "-c" { return arguments[1] }
        return ([executable] + arguments).joined(separator: " ")
    }

    /// Splits typed arguments at spaces. Quotes and backslashes keep spaces, as in a shell.
    /// Nil when a quote is not closed.
    public static func splitArguments(_ text: String) -> [String]? {
        var result: [String] = []
        var current: String?
        var quote: Character?
        var isEscaped = false
        for character in text {
            if isEscaped {
                current = (current ?? "") + String(character)
                isEscaped = false
            } else if character == "\\", quote != "'" {
                isEscaped = true
            } else if let open = quote {
                if character == open { quote = nil } else { current = (current ?? "") + String(character) }
            } else if character == "'" || character == "\"" {
                quote = character
                current = current ?? ""
            } else if character.isWhitespace {
                if let done = current { result.append(done) }
                current = nil
            } else {
                current = (current ?? "") + String(character)
            }
        }
        guard quote == nil, !isEscaped else { return nil }
        return result + (current.map { [$0] } ?? [])
    }

    public init(
        id: UUID = UUID(),
        workspacePath: String,
        name: String,
        executable: String,
        arguments: [String],
        relativeCWD: String = ".",
        timeoutSeconds: Int = 300,
        preset: GatePreset = .custom,
        isTrusted: Bool = true
    ) {
        self.id = id
        self.workspacePath = workspacePath
        self.name = name
        self.executable = executable
        self.arguments = arguments
        self.relativeCWD = relativeCWD
        self.timeoutSeconds = timeoutSeconds
        self.preset = preset
        self.isTrusted = isTrusted
    }
}

public enum GateStatus: String, Codable, Sendable, Hashable {
    case queued = "Queued"
    case running = "Running"
    case passed = "Passed"
    case failed = "Failed"
    case blocked = "Blocked"
    case timedOut = "Timed Out"
    case cancelled = "Cancelled"
    case stale = "Stale"
}

public enum GateObstacle: String, Codable, Sendable, Hashable {
    case noFolder = "no_folder"
    case noProgram = "no_program"
}

public struct GateRun: Identifiable, Codable, Sendable, Hashable {
    public let id: UUID
    public let gateID: UUID
    public let gateName: String
    public let worktreeID: String
    public let checkpointID: UUID?
    public let pinnedTreeOID: String
    public var status: GateStatus
    public var exitCode: Int32?
    public var signalCode: Int32?
    public let startedAt: Date
    public var finishedAt: Date?
    public var durationSeconds: Double
    public var logPath: String
    public var logExcerpt: String
    public let commandSummary: String
    /// What the tests said. Nil in runs from before this was read.
    public var results: TestResults?
    /// It ran in the folder itself, because no copy could be made.
    public var ranInFolder: Bool?
    /// Why it could not even start, for a blocked one.
    public var obstacle: GateObstacle?

    public init(
        id: UUID = UUID(),
        gateID: UUID,
        gateName: String,
        worktreeID: String,
        checkpointID: UUID?,
        pinnedTreeOID: String,
        status: GateStatus,
        exitCode: Int32? = nil,
        signalCode: Int32? = nil,
        startedAt: Date = Date(),
        finishedAt: Date? = nil,
        durationSeconds: Double = 0,
        logPath: String,
        logExcerpt: String = "",
        commandSummary: String
    ) {
        self.id = id
        self.gateID = gateID
        self.gateName = gateName
        self.worktreeID = worktreeID
        self.checkpointID = checkpointID
        self.pinnedTreeOID = pinnedTreeOID
        self.status = status
        self.exitCode = exitCode
        self.signalCode = signalCode
        self.startedAt = startedAt
        self.finishedAt = finishedAt
        self.durationSeconds = durationSeconds
        self.logPath = logPath
        self.logExcerpt = logExcerpt
        self.commandSummary = commandSummary
    }

    public func effectiveStatus(currentTreeOID: String?) -> GateStatus {
        guard status == .passed || status == .failed else {
            return status
        }
        if let currentTreeOID, !currentTreeOID.isEmpty, currentTreeOID != pinnedTreeOID {
            return .stale
        }
        return status
    }
}

// MARK: - Process & Kill Deck Models

public struct ProcessKey: Hashable, Codable, Sendable {
    public let pid: Int32
    public let uid: UInt32
    public let startSec: UInt64
    public let startUsec: UInt64

    public init(pid: Int32, uid: UInt32, startSec: UInt64, startUsec: UInt64) {
        self.pid = pid
        self.uid = uid
        self.startSec = startSec
        self.startUsec = startUsec
    }
}

public enum IPFamily: String, Codable, Sendable, Hashable {
    case ipv4 = "IPv4"
    case ipv6 = "IPv6"
    case unknown = "TCP"
}

public struct ListeningPort: Identifiable, Codable, Sendable, Hashable {
    public var id: String { "\(pid):\(family.rawValue):\(address):\(port)" }
    public let port: UInt16
    public let address: String
    public let family: IPFamily
    public let pid: Int32
    public let processName: String

    public var pillLabel: String {
        ":\(port)"
    }

    public init(
        port: UInt16,
        address: String,
        family: IPFamily,
        pid: Int32,
        processName: String
    ) {
        self.port = port
        self.address = address
        self.family = family
        self.pid = pid
        self.processName = processName
    }
}

public enum ProcessFlag: String, Codable, Sendable, Hashable {
    case orphan
    case highCPU
    case highMemory
    case protected
    case devServer
    case agent
}

public struct ProcessRow: Identifiable, Codable, Sendable, Hashable {
    public var id: String { "\(key.pid)-\(key.startSec)-\(key.startUsec)" }
    public let key: ProcessKey
    public let ppid: Int32
    public let pgid: Int32
    public let executablePath: String
    public let name: String
    public let commandLine: String
    public let cwd: String?
    public var cpuPercent: Double
    public var rssBytes: UInt64
    public var elapsedSeconds: Int
    public var workspaceID: String?
    public var workspaceName: String?
    public var toolLabel: String
    public var ports: [ListeningPort]
    public var flags: Set<ProcessFlag>
    public var protectedReason: String?

    public var isProtected: Bool {
        flags.contains(.protected)
    }

    public var isRunaway: Bool {
        flags.contains(.highCPU) || flags.contains(.highMemory) || flags.contains(.orphan)
    }

    public var rssMegabytes: Double {
        Double(rssBytes) / (1024.0 * 1024.0)
    }

    public init(
        key: ProcessKey,
        ppid: Int32,
        pgid: Int32,
        executablePath: String,
        name: String,
        commandLine: String,
        cwd: String?,
        cpuPercent: Double,
        rssBytes: UInt64,
        elapsedSeconds: Int,
        workspaceID: String? = nil,
        workspaceName: String? = nil,
        toolLabel: String,
        ports: [ListeningPort] = [],
        flags: Set<ProcessFlag> = [],
        protectedReason: String? = nil
    ) {
        self.key = key
        self.ppid = ppid
        self.pgid = pgid
        self.executablePath = executablePath
        self.name = name
        self.commandLine = commandLine
        self.cwd = cwd
        self.cpuPercent = cpuPercent
        self.rssBytes = rssBytes
        self.elapsedSeconds = elapsedSeconds
        self.workspaceID = workspaceID
        self.workspaceName = workspaceName
        self.toolLabel = toolLabel
        self.ports = ports
        self.flags = flags
        self.protectedReason = protectedReason
    }
}

public enum PortReleaseState: Sendable, Equatable {
    case freed
    case stillHeld(pid: Int32)
    case rebound(newPID: Int32, processName: String)
    case unknown

    public var displayLabel: String {
        switch self {
        case .freed: return "Port Freed"
        case .stillHeld(let pid): return "Still Held (PID \(pid))"
        case .rebound(let newPID, let name): return "Rebound to \(name) (PID \(newPID))"
        case .unknown: return "Unknown Visibility"
        }
    }
}

public struct PortVerificationSnapshot: Sendable, Equatable, Identifiable {
    public let id: UUID
    public let pid: Int32
    public let processExited: Bool
    public let portStates: [UInt16: PortReleaseState]
    public let checkedAt: Date
    public let checkpointLabel: String

    public init(
        id: UUID = UUID(),
        pid: Int32,
        processExited: Bool,
        portStates: [UInt16: PortReleaseState],
        checkedAt: Date = Date(),
        checkpointLabel: String
    ) {
        self.id = id
        self.pid = pid
        self.processExited = processExited
        self.portStates = portStates
        self.checkedAt = checkedAt
        self.checkpointLabel = checkpointLabel
    }
}

// MARK: - Settings & Tooling

public struct ResolvedToolPath: Identifiable, Sendable, Equatable {
    public var id: String { name }
    public let name: String
    public let path: String?
    public let version: String?

    public init(name: String, path: String?, version: String? = nil) {
        self.name = name
        self.path = path
        self.version = version
    }
}

public struct DeckelSettings: Codable, Sendable, Equatable {
    public var watchedRoots: [String]
    public var ignoredClonePatterns: [String]
    public var autoCheckpointOnQuiet: Bool
    public var quietSeconds: Int
    public var defaultGateTimeoutSeconds: Int
    public var isProUnlocked: Bool
    public var licenseHolder: String?
    /// Colors for added and removed lines. Nil until someone chooses, which means green and red.
    public var changedLines: ChangedLineColors?

    public static func defaultSettings() -> DeckelSettings {
        let home = FileManager.default.homeDirectoryForCurrentUser.path
        let devRoot = (home as NSString).appendingPathComponent("Developer")
        return DeckelSettings(
            watchedRoots: [devRoot],
            ignoredClonePatterns: [".env", ".env.local"],
            autoCheckpointOnQuiet: false,
            quietSeconds: 5,
            defaultGateTimeoutSeconds: 300,
            isProUnlocked: true,
            licenseHolder: "Oovra Developer Preview"
        )
    }

    public init(
        watchedRoots: [String],
        ignoredClonePatterns: [String] = [".env", ".env.local"],
        autoCheckpointOnQuiet: Bool = false,
        quietSeconds: Int = 5,
        defaultGateTimeoutSeconds: Int = 300,
        isProUnlocked: Bool = true,
        licenseHolder: String? = "Oovra Developer Preview",
        changedLines: ChangedLineColors? = nil
    ) {
        self.watchedRoots = watchedRoots
        self.ignoredClonePatterns = ignoredClonePatterns
        self.autoCheckpointOnQuiet = autoCheckpointOnQuiet
        self.quietSeconds = quietSeconds
        self.defaultGateTimeoutSeconds = defaultGateTimeoutSeconds
        self.isProUnlocked = isProUnlocked
        self.licenseHolder = licenseHolder
        self.changedLines = changedLines
    }
}

/// How added and removed lines are colored. Colors of one's own are kept as hex text, for example `#2FA866`.
public struct ChangedLineColors: Codable, Sendable, Hashable {
    public enum Choice: String, Codable, Sendable, CaseIterable, Hashable {
        case greenRed
        case blueOrange
        case app
        case own
    }

    public static let defaultAdded = "#2FA866"
    public static let defaultRemoved = "#E0524D"

    public var choice: Choice
    public var ownAdded: String
    public var ownRemoved: String

    public init(choice: Choice = .greenRed, ownAdded: String = defaultAdded, ownRemoved: String = defaultRemoved) {
        self.choice = choice
        self.ownAdded = ownAdded
        self.ownRemoved = ownRemoved
    }

    /// Anything unknown falls back to the default, because a failure here would drop all other settings as well.
    public init(from decoder: any Decoder) throws {
        let values = try? decoder.container(keyedBy: CodingKeys.self)
        choice = (try? values?.decode(Choice.self, forKey: .choice)) ?? .greenRed
        ownAdded = (try? values?.decode(String.self, forKey: .ownAdded)) ?? Self.defaultAdded
        ownRemoved = (try? values?.decode(String.self, forKey: .ownRemoved)) ?? Self.defaultRemoved
    }
}
