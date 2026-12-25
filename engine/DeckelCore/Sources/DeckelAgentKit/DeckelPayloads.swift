import Foundation
import DeckelCore

public enum DeckelAgentVersion {
    public static let cliVersion = "1.0.0"
    public static let schemaVersion = "1.0"
    public static let supportedMCPProtocolVersions = ["2025-03-26", "2024-11-05"]
    public static let defaultBundledCLIPath = "/Applications/Deckel.app/Contents/Helpers/deckel"
    public static let defaultBundledSkillPath = "/Applications/Deckel.app/Contents/Resources/SKILL.md"
}

public enum DeckelExitCode: Int32, Sendable, Codable {
    case success = 0
    case error = 1
    case findingsDetected = 2
    /// Nothing was found, but not everything could be checked.
    case notCertain = 3
}

// MARK: - Top-Level Deterministic CLI Envelopes

public struct CLIEnvelope<DataPayload: Codable & Sendable>: Codable, Sendable {
    public let schemaVersion: String
    public let command: String
    public let ok: Bool
    public let exitCode: Int32
    public let data: DataPayload

    public init(command: String, exitCode: DeckelExitCode, data: DataPayload) {
        self.schemaVersion = DeckelAgentVersion.schemaVersion
        self.command = command
        self.ok = (exitCode == .success)
        self.exitCode = exitCode.rawValue
        self.data = data
    }
}

public struct CLIErrorDetail: Codable, Sendable, Equatable {
    public let code: String
    public let message: String

    public init(code: String, message: String) {
        self.code = code
        self.message = message
    }
}

public struct CLIErrorEnvelope: Codable, Sendable, Equatable {
    public let schemaVersion: String
    public let command: String
    public let ok: Bool
    public let exitCode: Int32
    public let error: CLIErrorDetail

    public init(command: String, exitCode: DeckelExitCode = .error, code: String, message: String) {
        self.schemaVersion = DeckelAgentVersion.schemaVersion
        self.command = command
        self.ok = false
        self.exitCode = exitCode.rawValue
        self.error = CLIErrorDetail(code: code, message: message)
    }
}

// MARK: - Shared Domain Payloads

public struct WorktreeSummaryPayload: Codable, Sendable, Equatable {
    public let id: String
    public let repoId: String
    public let repoName: String
    public let name: String
    public let rootPath: String
    public let branch: String?
    public let displayBranch: String
    public let headOID: String?
    public let isMain: Bool
    public let isDetached: Bool
    public let isLocked: Bool
    public let isPrunable: Bool
    public let stagedCount: Int
    public let unstagedCount: Int
    public let untrackedCount: Int
    public let dirtyCount: Int
    public let isDirty: Bool
    public let conflictSeverity: String
    public let detectedAgent: String?
    public let lastActivity: Date?

    public init(worktree: Worktree, repoName: String) {
        self.id = worktree.id
        self.repoId = worktree.repoID
        self.repoName = repoName
        self.name = worktree.name
        self.rootPath = worktree.rootPath
        self.branch = worktree.branch
        self.displayBranch = worktree.displayBranch
        self.headOID = worktree.headOID
        self.isMain = worktree.isMain
        self.isDetached = worktree.isDetached
        self.isLocked = worktree.isLocked
        self.isPrunable = worktree.isPrunable
        self.stagedCount = worktree.stagedCount
        self.unstagedCount = worktree.unstagedCount
        self.untrackedCount = worktree.untrackedCount
        self.dirtyCount = worktree.dirtyCount
        self.isDirty = worktree.isDirty
        self.conflictSeverity = worktree.conflictSeverity.rawValue
        self.detectedAgent = worktree.detectedAgent?.rawValue
        self.lastActivity = worktree.lastActivity
    }
}

public struct WorkspaceSummaryPayload: Codable, Sendable, Equatable {
    public let id: String
    public let name: String
    public let watchedRootPath: String
    public let commonGitDir: String
    public let worktreeCount: Int
    public let dirtyWorktreeCount: Int
    public let totalDirtyFiles: Int
    public let maxConflictSeverity: String
    public let worktrees: [WorktreeSummaryPayload]

    public init(workspace: Workspace) {
        self.id = workspace.id
        self.name = workspace.name
        self.watchedRootPath = workspace.watchedRootPath
        self.commonGitDir = workspace.commonGitDir
        self.worktreeCount = workspace.worktrees.count
        self.dirtyWorktreeCount = workspace.worktrees.filter(\.isDirty).count
        self.totalDirtyFiles = workspace.totalDirtyFiles
        self.maxConflictSeverity = workspace.maxConflictSeverity.rawValue
        self.worktrees = workspace.worktrees.map { WorktreeSummaryPayload(worktree: $0, repoName: workspace.name) }
    }
}

public struct ConflictPayload: Codable, Sendable, Equatable {
    public let id: String
    public let repoId: String
    public let repoName: String
    public let worktreeAId: String
    public let worktreeAName: String
    public let worktreeABranch: String
    public let worktreeBId: String
    public let worktreeBName: String
    public let worktreeBBranch: String
    public let severity: String
    public let severityLabel: String
    public let paths: [String]
    public let summary: String
    public let detectedAt: Date

    public init(conflict: ConflictItem) {
        self.id = conflict.id
        self.repoId = conflict.repoID
        self.repoName = conflict.repoName
        self.worktreeAId = conflict.worktreeAID
        self.worktreeAName = conflict.worktreeAName
        self.worktreeABranch = conflict.worktreeABranch
        self.worktreeBId = conflict.worktreeBID
        self.worktreeBName = conflict.worktreeBName
        self.worktreeBBranch = conflict.worktreeBBranch
        self.severity = conflict.severity.rawValue
        self.severityLabel = conflict.severity.displayLabel
        self.paths = conflict.paths
        self.summary = conflict.summary
        self.detectedAt = conflict.detectedAt
    }
}

public struct ListeningPortPayload: Codable, Sendable, Equatable {
    public let port: UInt16
    public let address: String
    public let family: String
    public let pid: Int32
    public let processName: String
    public let toolLabel: String
    public let workspaceId: String?
    public let workspaceName: String?
    public let cwd: String?
    public let commandLine: String
    public let cpuPercent: Double
    public let rssMegabytes: Double
    public let isProtected: Bool
    public let protectedReason: String?
    public let flags: [String]

    public init(port: ListeningPort, process: ProcessRow) {
        self.port = port.port
        self.address = port.address
        self.family = port.family.rawValue
        self.pid = process.key.pid
        self.processName = process.name
        self.toolLabel = process.toolLabel
        self.workspaceId = process.workspaceID
        self.workspaceName = process.workspaceName
        self.cwd = process.cwd
        self.commandLine = process.commandLine
        self.cpuPercent = (process.cpuPercent * 10.0).rounded() / 10.0
        self.rssMegabytes = (process.rssMegabytes * 10.0).rounded() / 10.0
        self.isProtected = process.isProtected
        self.protectedReason = process.protectedReason
        self.flags = process.flags.map(\.rawValue).sorted()
    }
}

public struct ProcessPayload: Codable, Sendable, Equatable {
    public let pid: Int32
    public let ppid: Int32
    public let pgid: Int32
    public let uid: UInt32
    public let startSec: UInt64
    public let startUsec: UInt64
    public let name: String
    public let toolLabel: String
    public let executablePath: String
    public let commandLine: String
    public let cwd: String?
    public let cpuPercent: Double
    public let rssBytes: UInt64
    public let rssMegabytes: Double
    public let elapsedSeconds: Int
    public let workspaceId: String?
    public let workspaceName: String?
    public let ports: [UInt16]
    public let flags: [String]
    public let isAgent: Bool
    public let isProtected: Bool
    public let protectedReason: String?
    public let isRunaway: Bool

    public init(row: ProcessRow) {
        self.pid = row.key.pid
        self.ppid = row.ppid
        self.pgid = row.pgid
        self.uid = row.key.uid
        self.startSec = row.key.startSec
        self.startUsec = row.key.startUsec
        self.name = row.name
        self.toolLabel = row.toolLabel
        self.executablePath = row.executablePath
        self.commandLine = row.commandLine
        self.cwd = row.cwd
        self.cpuPercent = (row.cpuPercent * 10.0).rounded() / 10.0
        self.rssBytes = row.rssBytes
        self.rssMegabytes = (row.rssMegabytes * 10.0).rounded() / 10.0
        self.elapsedSeconds = row.elapsedSeconds
        self.workspaceId = row.workspaceID
        self.workspaceName = row.workspaceName
        self.ports = row.ports.map(\.port).sorted()
        self.flags = row.flags.map(\.rawValue).sorted()
        self.isAgent = row.flags.contains(.agent)
        self.isProtected = row.isProtected
        self.protectedReason = row.protectedReason
        self.isRunaway = row.isRunaway
    }
}

public struct IgnoredClonePayload: Codable, Sendable, Equatable {
    public let relativePath: String
    public let vaultPath: String
    public let byteSize: Int64
    public let usedAPFSClone: Bool

    public init(entry: IgnoredCloneEntry) {
        self.relativePath = entry.relativePath
        self.vaultPath = entry.vaultPath
        self.byteSize = entry.byteSize
        self.usedAPFSClone = entry.usedAPFSClone
    }
}

public struct CheckpointPayload: Codable, Sendable, Equatable {
    public let id: String
    public let worktreeId: String
    public let worktreePath: String
    public let branchName: String
    public let refName: String
    public let deckelRef: String
    public let commitOID: String
    public let treeOID: String
    public let shortTree: String
    public let headOID: String?
    public let indexTreeOID: String?
    public let trigger: String
    public let label: String
    public let createdAt: Date
    public let isPinned: Bool
    public let changedFileCount: Int
    public let isSafetyBackup: Bool
    public let ignoredClones: [IgnoredClonePayload]

    public init(checkpoint: Checkpoint) {
        self.id = checkpoint.id.uuidString.lowercased()
        self.worktreeId = checkpoint.worktreeID
        self.worktreePath = checkpoint.worktreePath
        self.branchName = checkpoint.branchName
        self.refName = checkpoint.refName
        self.deckelRef = checkpoint.deckelRefName
        self.commitOID = checkpoint.commitOID
        self.treeOID = checkpoint.treeOID
        self.shortTree = checkpoint.shortTree
        self.headOID = checkpoint.headOID
        self.indexTreeOID = checkpoint.indexTreeOID
        self.trigger = checkpoint.trigger.rawValue
        self.label = checkpoint.label
        self.createdAt = checkpoint.createdAt
        self.isPinned = checkpoint.isPinned
        self.changedFileCount = checkpoint.changedFileCount
        self.isSafetyBackup = checkpoint.isSafetyBackup
        self.ignoredClones = checkpoint.ignoredClones.map(IgnoredClonePayload.init)
    }
}

public struct RestoreFileChangePayload: Codable, Sendable, Equatable {
    public let path: String
    public let kind: String

    public init(change: RestoreFileChange) {
        self.path = change.path
        self.kind = change.kind.rawValue
    }
}

public struct GateSpecPayload: Codable, Sendable, Equatable {
    public let id: String
    public let workspacePath: String
    public let name: String
    public let executable: String
    public let arguments: [String]
    public let relativeCWD: String
    public let timeoutSeconds: Int
    public let preset: String
    public let commandSummary: String

    public init(spec: GateSpec) {
        self.id = spec.id.uuidString.lowercased()
        self.workspacePath = spec.workspacePath
        self.name = spec.name
        self.executable = spec.executable
        self.arguments = spec.arguments
        self.relativeCWD = spec.relativeCWD
        self.timeoutSeconds = spec.timeoutSeconds
        self.preset = spec.preset.rawValue
        self.commandSummary = spec.commandSummary
    }
}

public struct GateRunPayload: Codable, Sendable, Equatable {
    public let id: String
    public let gateId: String
    public let gateName: String
    public let worktreeId: String
    public let checkpointId: String?
    public let pinnedTreeOID: String
    public let status: String
    public let passed: Bool
    public let exitCode: Int32?
    public let signalCode: Int32?
    public let durationSeconds: Double
    public let commandSummary: String
    public let logPath: String
    public let logExcerpt: String
    public let startedAt: Date
    public let finishedAt: Date?

    public init(run: GateRun) {
        self.id = run.id.uuidString.lowercased()
        self.gateId = run.gateID.uuidString.lowercased()
        self.gateName = run.gateName
        self.worktreeId = run.worktreeID
        self.checkpointId = run.checkpointID?.uuidString.lowercased()
        self.pinnedTreeOID = run.pinnedTreeOID
        self.status = run.status.rawValue
        self.passed = (run.status == .passed)
        self.exitCode = run.exitCode
        self.signalCode = run.signalCode
        self.durationSeconds = (run.durationSeconds * 1000.0).rounded() / 1000.0
        self.commandSummary = run.commandSummary
        self.logPath = run.logPath
        self.logExcerpt = run.logExcerpt
        self.startedAt = run.startedAt
        self.finishedAt = run.finishedAt
    }
}

// MARK: - Command-Specific Data Payloads

public struct StatusSummaryCounts: Codable, Sendable, Equatable {
    public let repoCount: Int
    public let worktreeCount: Int
    public let dirtyWorktreeCount: Int
    public let totalDirtyFiles: Int
    public let conflictCount: Int
    public let mergeConflictCount: Int
    public let overlapCount: Int
    public let activeAgentCount: Int
    public let listeningPortCount: Int

    public init(
        repoCount: Int,
        worktreeCount: Int,
        dirtyWorktreeCount: Int,
        totalDirtyFiles: Int,
        conflictCount: Int,
        mergeConflictCount: Int,
        overlapCount: Int,
        activeAgentCount: Int,
        listeningPortCount: Int
    ) {
        self.repoCount = repoCount
        self.worktreeCount = worktreeCount
        self.dirtyWorktreeCount = dirtyWorktreeCount
        self.totalDirtyFiles = totalDirtyFiles
        self.conflictCount = conflictCount
        self.mergeConflictCount = mergeConflictCount
        self.overlapCount = overlapCount
        self.activeAgentCount = activeAgentCount
        self.listeningPortCount = listeningPortCount
    }
}

public struct StatusPayload: Codable, Sendable, Equatable {
    public let scannedRoots: [String]
    public let summary: StatusSummaryCounts
    public let workspaces: [WorkspaceSummaryPayload]
    public let conflicts: [ConflictPayload]
    public let agents: [ProcessPayload]
    public let listeningPorts: [ListeningPortPayload]
}

public struct WorktreesPayload: Codable, Sendable, Equatable {
    public let scannedRoots: [String]
    public let dirtyOnly: Bool
    public let count: Int
    public let worktrees: [WorktreeSummaryPayload]
}

public struct ConflictsPayload: Codable, Sendable, Equatable {
    public let scannedRoots: [String]
    public let severityFilter: String
    public let count: Int
    public let mergeConflictCount: Int
    public let overlapCount: Int
    public let conflicts: [ConflictPayload]
}

public struct CheckpointCreatePayload: Codable, Sendable, Equatable {
    public let checkpoint: CheckpointPayload
}

public struct CheckpointListPayload: Codable, Sendable, Equatable {
    public let worktreePath: String?
    public let count: Int
    public let checkpoints: [CheckpointPayload]
}

public struct CheckpointRestorePayload: Codable, Sendable, Equatable {
    public let dryRun: Bool
    public let worktreePath: String
    public let targetCheckpoint: CheckpointPayload
    public let selectedPaths: [String]?
    public let headChangedSinceCheckpoint: Bool?
    public let changes: [RestoreFileChangePayload]?
    public let ignoredClonesAvailable: [IgnoredClonePayload]?
    public let verified: Bool?
    public let safetyCheckpoint: CheckpointPayload?
    public let restoredPaths: [String]?
    public let quarantinedPaths: [String]?
    public let quarantineDirectory: String?
    public let completedAt: Date?
    /// True when the staging area was put back as well.
    public var stagingRestored: Bool? = nil
    /// Things that were left alone on purpose, and why.
    public var notes: [String]? = nil
}

public struct CheckpointDeletePayload: Codable, Sendable, Equatable {
    public let worktreePath: String
    public let deleted: Bool
    public let count: Int
    public let checkpoints: [CheckpointPayload]
}

public struct GatesPayload: Codable, Sendable, Equatable {
    public let mode: String
    public let worktreePath: String
    public let branch: String
    public let configuredGates: [GateSpecPayload]
    public let runs: [GateRunPayload]
    public let passedCount: Int
    public let failedCount: Int
    public let allPassed: Bool
}

public struct AgentsPayload: Codable, Sendable, Equatable {
    public let scannedRoots: [String]
    public let count: Int
    public let agents: [ProcessPayload]
}

public struct PortsPayload: Codable, Sendable, Equatable {
    public let scannedRoots: [String]
    public let portFilter: UInt16?
    public let count: Int
    public let listeners: [ListeningPortPayload]
}

public struct KillDeckPayload: Codable, Sendable, Equatable {
    public let scannedRoots: [String]
    public let filter: String
    public let portFilter: UInt16?
    public let processCount: Int
    public let agentCount: Int
    public let listeningPortCount: Int
    public let runawayCount: Int
    public let processes: [ProcessPayload]
    public let listeners: [ListeningPortPayload]
}

public struct PortStatePayload: Codable, Sendable, Equatable {
    public let port: UInt16
    public let state: String
    public let detail: String

    public init(port: UInt16, state: PortReleaseState) {
        self.port = port
        switch state {
        case .freed:
            self.state = "freed"
        case .stillHeld:
            self.state = "still_held"
        case .rebound:
            self.state = "rebound"
        case .unknown:
            self.state = "unknown"
        }
        self.detail = state.displayLabel
    }
}

public struct TerminationVerificationPayload: Codable, Sendable, Equatable {
    public let checkpointLabel: String
    public let processExited: Bool
    public let portStates: [PortStatePayload]

    public init(snapshot: PortVerificationSnapshot) {
        self.checkpointLabel = snapshot.checkpointLabel
        self.processExited = snapshot.processExited
        self.portStates = snapshot.portStates.keys.sorted().compactMap { port in
            snapshot.portStates[port].map { PortStatePayload(port: port, state: $0) }
        }
    }
}

public struct KillProcessPayload: Codable, Sendable, Equatable {
    public let pid: Int32
    public let dryRun: Bool
    public let confirmed: Bool
    public let signal: String
    public let signaled: Bool
    public let processExited: Bool?
    public let process: ProcessPayload
    public let verifications: [TerminationVerificationPayload]
    /// Ports the process held that are still in use after the last check, by itself or by something else.
    public var portsStillInUse: [Int]? = nil
}

public struct InstallCLIPayload: Codable, Sendable, Equatable {
    public let sourceBinary: String
    public let symlinkPath: String
    public let installed: Bool
    public let copiedMCPConfig: Bool
    public let inPATH: Bool
    public let mcpServerSnippet: JSONValue
    public let mcpConfigSnippet: JSONValue
    public let skillPath: String
}

// MARK: - Self-Describing Schema & MCP Tool Definitions

public struct CLIOptionSchema: Codable, Sendable, Equatable {
    public let flag: String
    public let type: String
    public let description: String

    public init(flag: String, type: String, description: String) {
        self.flag = flag
        self.type = type
        self.description = description
    }
}

public struct CLICommandSchema: Codable, Sendable, Equatable {
    public let name: String
    public let usage: String
    public let description: String
    public let readOnly: Bool
    public let destructive: Bool
    public let exitCodes: [Int32]
    public let options: [CLIOptionSchema]

    public init(
        name: String,
        usage: String,
        description: String,
        readOnly: Bool,
        destructive: Bool,
        exitCodes: [Int32],
        options: [CLIOptionSchema]
    ) {
        self.name = name
        self.usage = usage
        self.description = description
        self.readOnly = readOnly
        self.destructive = destructive
        self.exitCodes = exitCodes
        self.options = options
    }
}

public struct MCPToolAnnotations: Codable, Sendable, Equatable {
    public let title: String
    public let readOnlyHint: Bool
    public let destructiveHint: Bool
    public let idempotentHint: Bool
    public let openWorldHint: Bool

    public init(
        title: String,
        readOnlyHint: Bool,
        destructiveHint: Bool,
        idempotentHint: Bool,
        openWorldHint: Bool = false
    ) {
        self.title = title
        self.readOnlyHint = readOnlyHint
        self.destructiveHint = destructiveHint
        self.idempotentHint = idempotentHint
        self.openWorldHint = openWorldHint
    }
}

public struct MCPToolDefinition: Codable, Sendable, Equatable {
    public let name: String
    public let description: String
    public let inputSchema: JSONValue
    public let annotations: MCPToolAnnotations

    public init(
        name: String,
        description: String,
        inputSchema: JSONValue,
        annotations: MCPToolAnnotations
    ) {
        self.name = name
        self.description = description
        self.inputSchema = inputSchema
        self.annotations = annotations
    }
}

public struct MCPCapabilitiesSchema: Codable, Sendable, Equatable {
    public let transport: String
    public let command: String
    public let args: [String]
    public let protocolVersions: [String]
    public let tools: [MCPToolDefinition]
}

public struct DeckelSchemaPayload: Codable, Sendable, Equatable {
    public let schemaVersion: String
    public let tool: String
    public let version: String
    public let description: String
    public let exitCodes: [String: String]
    public let globalFlags: [CLIOptionSchema]
    public let commands: [CLICommandSchema]
    public let mcp: MCPCapabilitiesSchema
}

// MARK: - Single Source of Truth Catalog

public enum DeckelToolCatalog {
    public static func mcpTools() -> [MCPToolDefinition] {
        [
            MCPToolDefinition(
                name: "deckel_status",
                description: "Scan workspace roots and return Git repositories, active worktrees, dirty file counts, active coding agents, listening TCP ports, and cross-worktree file conflicts.",
                inputSchema: .object([
                    "type": .string("object"),
                    "properties": .object([
                        "paths": .object([
                            "type": .string("array"),
                            "items": .object(["type": .string("string")]),
                            "minItems": .int(1),
                            "description": .string("Optional directories or Git repository paths to scan. Defaults to Deckel configured watched roots."),
                        ]),
                        "max_depth": .object([
                            "type": .string("integer"),
                            "description": .string("Maximum directory traversal depth when scanning roots (default: 4)."),
                            "minimum": .int(0),
                            "maximum": .int(8),
                        ]),
                    ]),
                    "additionalProperties": .bool(false),
                ]),
                annotations: MCPToolAnnotations(
                    title: "Scan Workspace Status",
                    readOnlyHint: true,
                    destructiveHint: false,
                    idempotentHint: true
                )
            ),
            MCPToolDefinition(
                name: "deckel_conflicts",
                description: "Run Deckel Conflict Radar to return exact cross-worktree file overlaps and real in-memory git merge-tree conflicts across repos and branches before editing or merging.",
                inputSchema: .object([
                    "type": .string("object"),
                    "properties": .object([
                        "paths": .object([
                            "type": .string("array"),
                            "items": .object(["type": .string("string")]),
                            "minItems": .int(1),
                            "description": .string("Optional directories or repository paths to inspect. Defaults to configured watched roots."),
                        ]),
                        "severity": .object([
                            "type": .string("string"),
                            "enum": .array([.string("all"), .string("merge")]),
                            "description": .string("Filter to all overlapping files ('all') or only true in-memory merge conflicts ('merge')."),
                        ]),
                        "max_depth": .object([
                            "type": .string("integer"),
                            "description": .string("Maximum directory scan depth (default: 4)."),
                            "minimum": .int(0),
                            "maximum": .int(8),
                        ]),
                    ]),
                    "additionalProperties": .bool(false),
                ]),
                annotations: MCPToolAnnotations(
                    title: "Detect Cross-Worktree Conflicts",
                    readOnlyHint: true,
                    destructiveHint: false,
                    idempotentHint: true
                )
            ),
            MCPToolDefinition(
                name: "deckel_landed",
                description: "Check whether all finished work of every branch, worktree, checkpoint and dropped commit is really in a target branch. Compares content, so squash merges, rebases and moved code count as landed, and work that a merge threw away is found. Never changes the repository. Call it before removing worktrees or branches and after merging the work of several agents.",
                inputSchema: .object([
                    "type": .string("object"),
                    "required": .array([.string("path")]),
                    "properties": .object([
                        "path": .object([
                            "type": .string("string"),
                            "description": .string("Absolute path to the Git repository, linked worktree, or a subdirectory inside it."),
                        ]),
                        "into": .object([
                            "type": .string("string"),
                            "description": .string("Branch or commit that should contain the work (default: the repository's main branch)."),
                        ]),
                        "sources": .object([
                            "type": .string("array"),
                            "items": .object(["type": .string("string")]),
                            "minItems": .int(1),
                            "description": .string("Only compare these branches or worktrees. Leaves out dropped commits, stashes and deleted branches."),
                        ]),
                        "since_days": .object([
                            "type": .string("integer"),
                            "description": .string("How far back to look for merges and dropped commits (default: 30)."),
                            "minimum": .int(1),
                            "maximum": .int(3650),
                        ]),
                        "timeout_seconds": .object([
                            "type": .string("integer"),
                            "description": .string("Time limit. A result that was cut short says so (default: 60)."),
                            "minimum": .int(1),
                            "maximum": .int(3600),
                        ]),
                        "limit": .object([
                            "type": .string("integer"),
                            "description": .string("Maximum number of changes to return, the most urgent first (default: 50)."),
                            "minimum": .int(1),
                            "maximum": .int(1000),
                        ]),
                    ]),
                    "additionalProperties": .bool(false),
                ]),
                annotations: MCPToolAnnotations(
                    title: "Check That Work Landed",
                    readOnlyHint: true,
                    destructiveHint: false,
                    idempotentHint: true
                )
            ),
            MCPToolDefinition(
                name: "deckel_checkpoint_create",
                description: "Create a safe private-index Git snapshot (pinned under refs/deckel/checkpoints/<id> and refs/oovra/cp/<ws>/<id>) of a repository or worktree, including untracked files, without touching live .git/index or HEAD. Call before risky edits.",
                inputSchema: .object([
                    "type": .string("object"),
                    "required": .array([.string("path")]),
                    "properties": .object([
                        "path": .object([
                            "type": .string("string"),
                            "description": .string("Absolute path to the Git repository, linked worktree, or a subdirectory inside it."),
                        ]),
                        "label": .object([
                            "type": .string("string"),
                            "description": .string("Optional human-readable label describing why this checkpoint was created."),
                        ]),
                        "trigger": .object([
                            "type": .string("string"),
                            "enum": .array([.string("manual"), .string("hook"), .string("quiet"), .string("preGate")]),
                            "description": .string("Checkpoint trigger category (default: 'hook')."),
                        ]),
                        "pin": .object([
                            "type": .string("boolean"),
                            "description": .string("Pin this checkpoint against retention cleanup (default: false)."),
                        ]),
                        "include_ignored": .object([
                            "type": .string("boolean"),
                            "description": .string("Clone configured ignored files such as .env via APFS copy-on-write (default: true)."),
                        ]),
                    ]),
                    "additionalProperties": .bool(false),
                ]),
                annotations: MCPToolAnnotations(
                    title: "Create Safe Git Checkpoint",
                    readOnlyHint: false,
                    destructiveHint: false,
                    idempotentHint: false
                )
            ),
            MCPToolDefinition(
                name: "deckel_checkpoint_list",
                description: "List existing Deckel checkpoints for a Git repository/worktree, or across all tracked worktrees when path is omitted.",
                inputSchema: .object([
                    "type": .string("object"),
                    "properties": .object([
                        "path": .object([
                            "type": .string("string"),
                            "description": .string("Optional path to a Git repository or worktree. Omit to list checkpoints across all worktrees."),
                        ]),
                        "limit": .object([
                            "type": .string("integer"),
                            "description": .string("Maximum number of checkpoints to return (default: 50)."),
                            "minimum": .int(1),
                            "maximum": .int(200),
                        ]),
                        "include_safety": .object([
                            "type": .string("boolean"),
                            "description": .string("Include automatic pre-restore and pre-revert safety backups (default: true)."),
                        ]),
                    ]),
                    "additionalProperties": .bool(false),
                ]),
                annotations: MCPToolAnnotations(
                    title: "List Git Checkpoints",
                    readOnlyHint: true,
                    destructiveHint: false,
                    idempotentHint: true
                )
            ),
            MCPToolDefinition(
                name: "deckel_checkpoint_restore",
                description: "Safely restore a worktree (or specific files) to an earlier Deckel checkpoint. Pass dry_run: true to preview exact file changes without modifying disk. Real restores always seal a verified pre-restore safety backup first and quarantine extra files instead of deleting them.",
                inputSchema: .object([
                    "type": .string("object"),
                    "required": .array([.string("path"), .string("checkpoint_id")]),
                    "properties": .object([
                        "path": .object([
                            "type": .string("string"),
                            "description": .string("Absolute path to the Git repository or worktree to restore."),
                        ]),
                        "checkpoint_id": .object([
                            "type": .string("string"),
                            "description": .string("Checkpoint UUID, UUID prefix, tree OID prefix, ref name (refs/deckel/checkpoints/<id> or refs/oovra/cp/...), or 'latest' for the newest checkpoint that is not an automatic gate snapshot or safety backup."),
                        ]),
                        "dry_run": .object([
                            "type": .string("boolean"),
                            "description": .string("When true, computes and returns exact file modifications and quarantines without writing to disk (default: false)."),
                        ]),
                        "paths": .object([
                            "type": .string("array"),
                            "items": .object(["type": .string("string")]),
                            "minItems": .int(1),
                            "description": .string("Optional relative file or folder paths to restore instead of the full worktree. Leave out for a full restore; an empty list is refused."),
                        ]),
                        "restore_ignored": .object([
                            "type": .string("boolean"),
                            "description": .string("Also restore APFS-cloned ignored files such as .env (default: false)."),
                        ]),
                    ]),
                    "additionalProperties": .bool(false),
                ]),
                annotations: MCPToolAnnotations(
                    title: "Restore Git Checkpoint",
                    readOnlyHint: false,
                    destructiveHint: true,
                    idempotentHint: false
                )
            ),
            MCPToolDefinition(
                name: "deckel_run_gates",
                description: "Run configured or auto-detected verification gates (such as swift test or npm run build) inside a disposable isolated copy of a pinned workspace snapshot, returning structured pass/fail results and log excerpts.",
                inputSchema: .object([
                    "type": .string("object"),
                    "required": .array([.string("path")]),
                    "properties": .object([
                        "path": .object([
                            "type": .string("string"),
                            "description": .string("Absolute path to the Git repository or worktree."),
                        ]),
                        "gate": .object([
                            "type": .string("string"),
                            "description": .string("Optional gate name or UUID to run. Omit to run all configured or auto-detected gates."),
                        ]),
                        "command": .object([
                            "type": .string("string"),
                            "description": .string("Optional shell command to run as an ad-hoc verification gate inside the isolated materialized tree."),
                        ]),
                        "timeout_seconds": .object([
                            "type": .string("integer"),
                            "description": .string("Timeout in seconds for an ad-hoc command (default: 300)."),
                            "minimum": .int(1),
                            "maximum": .int(1800),
                        ]),
                        "list_only": .object([
                            "type": .string("boolean"),
                            "description": .string("When true, lists available gates and recent runs without executing them (default: false)."),
                        ]),
                    ]),
                    "additionalProperties": .bool(false),
                ]),
                annotations: MCPToolAnnotations(
                    title: "Run Verification Gates",
                    readOnlyHint: false,
                    destructiveHint: false,
                    idempotentHint: false
                )
            ),
            MCPToolDefinition(
                name: "deckel_kill_deck",
                description: "Read-only inspection of active AI coding agent processes, dev servers, runaway processes, and local listening TCP ports attributed to Git workspaces.",
                inputSchema: .object([
                    "type": .string("object"),
                    "properties": .object([
                        "paths": .object([
                            "type": .string("array"),
                            "items": .object(["type": .string("string")]),
                            "minItems": .int(1),
                            "description": .string("Optional workspace roots for process attribution. Defaults to configured watched roots."),
                        ]),
                        "filter": .object([
                            "type": .string("string"),
                            "enum": .array([.string("all"), .string("agents"), .string("listening"), .string("runaway")]),
                            "description": .string("Filter returned processes (default: 'all')."),
                        ]),
                        "port": .object([
                            "type": .string("integer"),
                            "description": .string("Optional TCP port number to filter listening processes."),
                            "minimum": .int(1),
                            "maximum": .int(65535),
                        ]),
                    ]),
                    "additionalProperties": .bool(false),
                ]),
                annotations: MCPToolAnnotations(
                    title: "Inspect Active Agents and Ports",
                    readOnlyHint: true,
                    destructiveHint: false,
                    idempotentHint: true
                )
            ),
            MCPToolDefinition(
                name: "deckel_stop_process",
                description: "Stop a non-protected dev process or coding agent by PID using sysctl KERN_PROC_PID verification and post-stop port release checks. Requires confirm: true. Protected system, IDE, database, and ancestor processes are always blocked.",
                inputSchema: .object([
                    "type": .string("object"),
                    "required": .array([.string("pid"), .string("confirm")]),
                    "properties": .object([
                        "pid": .object([
                            "type": .string("integer"),
                            "description": .string("Target PID inspected via deckel_kill_deck."),
                            "minimum": .int(2),
                        ]),
                        "confirm": .object([
                            "type": .string("boolean"),
                            "description": .string("Must be explicitly true to send a termination signal."),
                        ]),
                        "force": .object([
                            "type": .string("boolean"),
                            "description": .string("Send SIGKILL instead of graceful SIGTERM (default: false)."),
                        ]),
                        "verify": .object([
                            "type": .string("boolean"),
                            "description": .string("Wait briefly to verify process exit and TCP port release (default: true)."),
                        ]),
                    ]),
                    "additionalProperties": .bool(false),
                ]),
                annotations: MCPToolAnnotations(
                    title: "Stop Verified Process",
                    readOnlyHint: false,
                    destructiveHint: true,
                    idempotentHint: false
                )
            ),
        ]
    }

    public static func fullSchema(cliBinaryPath: String = DeckelAgentVersion.defaultBundledCLIPath) -> DeckelSchemaPayload {
        DeckelSchemaPayload(
            schemaVersion: DeckelAgentVersion.schemaVersion,
            tool: "deckel",
            version: DeckelAgentVersion.cliVersion,
            description: "Deckel CLI and native stdio MCP server for multi-agent Git worktree review, conflict radar, private-index checkpoints, isolated verification gates, and process/port control.",
            exitCodes: [
                "0": "Success",
                "1": "Operational or validation error",
                "2": "Findings detected (worktree conflicts found, finished work is not in the target branch, a verification gate failed, files changed while a restore was running, or a stopped process or its port is still there after 3 seconds)",
                "3": "Not certain (only 'landed': nothing is known to be missing, but a result is unclear or something could not be compared)",
            ],
            globalFlags: [
                CLIOptionSchema(flag: "--json", type: "boolean", description: "Emit stable, deterministic JSON output to stdout. Accepted before or after the subcommand."),
                CLIOptionSchema(flag: "--store <path>", type: "string", description: "Override local SQLite/vault storage directory (also honors DECKEL_STORE_DIR)."),
                CLIOptionSchema(flag: "--help, -h", type: "boolean", description: "Display command usage."),
                CLIOptionSchema(flag: "--version, -v", type: "boolean", description: "Display CLI version."),
            ],
            commands: [
                CLICommandSchema(
                    name: "status",
                    usage: "deckel status [path...] [--path <dir>] [--cwd] [--max-depth <n>] [--fail-on-conflicts] [--json]",
                    description: "Scan workspace roots and return repos, active worktrees, dirty counts, active agents, listening ports, and cross-worktree conflicts.",
                    readOnly: true,
                    destructive: false,
                    exitCodes: [0, 1, 2],
                    options: [
                        CLIOptionSchema(flag: "--path <dir>", type: "string", description: "Explicit directory or repo path to scan (repeatable)."),
                        CLIOptionSchema(flag: "--cwd", type: "boolean", description: "Scan the current working directory instead of configured watched roots."),
                        CLIOptionSchema(flag: "--max-depth <n>", type: "integer", description: "Maximum directory traversal depth (default: 4)."),
                        CLIOptionSchema(flag: "--fail-on-conflicts", type: "boolean", description: "Exit with code 2 when any conflict is detected."),
                    ]
                ),
                CLICommandSchema(
                    name: "worktrees",
                    usage: "deckel worktrees [path...] [--path <dir>] [--dirty-only] [--max-depth <n>] [--json]",
                    description: "List discovered Git worktrees, branches, dirty counts, conflict severity, and detected coding agents.",
                    readOnly: true,
                    destructive: false,
                    exitCodes: [0, 1],
                    options: [
                        CLIOptionSchema(flag: "--path <dir>", type: "string", description: "Explicit directory or repo path to scan (repeatable)."),
                        CLIOptionSchema(flag: "--dirty-only", type: "boolean", description: "Only return worktrees with uncommitted changes."),
                        CLIOptionSchema(flag: "--max-depth <n>", type: "integer", description: "Maximum directory traversal depth (default: 4)."),
                    ]
                ),
                CLICommandSchema(
                    name: "conflicts",
                    usage: "deckel conflicts [path...] [--path <dir>] [--severity all|merge] [--max-depth <n>] [--json]",
                    description: "Run Conflict Radar across linked worktrees. Exits with code 2 if conflicts are found, 0 if clean.",
                    readOnly: true,
                    destructive: false,
                    exitCodes: [0, 1, 2],
                    options: [
                        CLIOptionSchema(flag: "--path <dir>", type: "string", description: "Explicit directory or repo path to inspect (repeatable)."),
                        CLIOptionSchema(flag: "--severity all|merge", type: "string", description: "Show all overlapping edits ('all') or only true merge conflicts ('merge')."),
                        CLIOptionSchema(flag: "--max-depth <n>", type: "integer", description: "Maximum directory traversal depth (default: 4)."),
                    ]
                ),
                CLICommandSchema(
                    name: "landed",
                    usage: "deckel landed [path] [--path <dir>] [--into <branch>] [--source <name>] [--since-days <n>] [--timeout <seconds>] [--limit <n>] [--all] [--json]",
                    description: "Check whether all finished work is in a target branch, by content. Exits with 0 when it is, 2 when something is missing, never merged or not committed, and 3 when nothing is known to be missing but the result is not certain. Never changes the repository.",
                    readOnly: true,
                    destructive: false,
                    exitCodes: [0, 1, 2, 3],
                    options: [
                        CLIOptionSchema(flag: "--path <dir>", type: "string", description: "Repository or worktree path (default: current working directory)."),
                        CLIOptionSchema(flag: "--into <branch>", type: "string", description: "Branch or commit that should contain the work (default: the repository's main branch)."),
                        CLIOptionSchema(flag: "--source <name>", type: "string", description: "Only compare this branch or worktree (repeatable). Leaves out dropped commits, stashes and deleted branches."),
                        CLIOptionSchema(flag: "--since-days <n>", type: "integer", description: "How far back to look for merges and dropped commits (default: 30)."),
                        CLIOptionSchema(flag: "--timeout <seconds>", type: "integer", description: "Time limit from 1 to 3600 (default: 60). A result that was cut short says so."),
                        CLIOptionSchema(flag: "--limit <n>", type: "integer", description: "Maximum number of changes to show (default: 50)."),
                        CLIOptionSchema(flag: "--all", type: "boolean", description: "Also show work that landed and was changed later. JSON always has it."),
                    ]
                ),
                CLICommandSchema(
                    name: "checkpoint create",
                    usage: "deckel checkpoint create [path] [--path <dir>] [--label <text>] [--trigger manual|hook|quiet|preGate] [--pin] [--no-ignored] [--json]",
                    description: "Seal a private-index Git snapshot including untracked files without modifying live .git/index or HEAD.",
                    readOnly: false,
                    destructive: false,
                    exitCodes: [0, 1],
                    options: [
                        CLIOptionSchema(flag: "--path <dir>", type: "string", description: "Repository or worktree path (default: current working directory)."),
                        CLIOptionSchema(flag: "--label <text>", type: "string", description: "Human-readable checkpoint label."),
                        CLIOptionSchema(flag: "--trigger <kind>", type: "string", description: "Trigger kind: manual, hook, quiet, or preGate."),
                        CLIOptionSchema(flag: "--pin", type: "boolean", description: "Pin the checkpoint against retention cleanup."),
                        CLIOptionSchema(flag: "--no-ignored", type: "boolean", description: "Skip APFS cloning of configured ignored files (.env, .env.local)."),
                    ]
                ),
                CLICommandSchema(
                    name: "checkpoint list",
                    usage: "deckel checkpoint list [path] [--path <dir>] [--all] [--limit <n>] [--no-safety] [--json]",
                    description: "List existing Deckel checkpoints for a worktree or across all tracked worktrees.",
                    readOnly: true,
                    destructive: false,
                    exitCodes: [0, 1],
                    options: [
                        CLIOptionSchema(flag: "--path <dir>", type: "string", description: "Repository or worktree path (default: current working directory)."),
                        CLIOptionSchema(flag: "--all", type: "boolean", description: "List checkpoints across all worktrees."),
                        CLIOptionSchema(flag: "--limit <n>", type: "integer", description: "Maximum number of checkpoints to return (default: 50)."),
                        CLIOptionSchema(flag: "--no-safety", type: "boolean", description: "Exclude automatic pre-restore and pre-revert safety backups."),
                    ]
                ),
                CLICommandSchema(
                    name: "checkpoint restore",
                    usage: "deckel checkpoint restore <id|ref|latest> [path] [--path <dir>] [--id <id>] [--dry-run] [--file <relpath>] [--restore-ignored] [--trash] [--json]",
                    description: "Safely restore a worktree or specific files to a checkpoint. Seals a pre-restore safety backup first unless --dry-run is set.",
                    readOnly: false,
                    destructive: true,
                    exitCodes: [0, 1, 2],
                    options: [
                        CLIOptionSchema(flag: "--id <id>", type: "string", description: "Checkpoint UUID, prefix, tree OID prefix, ref name, or 'latest'."),
                        CLIOptionSchema(flag: "--path <dir>", type: "string", description: "Repository or worktree path (default: current working directory)."),
                        CLIOptionSchema(flag: "--dry-run", type: "boolean", description: "Preview exact changes without writing to disk."),
                        CLIOptionSchema(flag: "--file <relpath>", type: "string", description: "Restore a specific relative file or folder (repeatable)."),
                        CLIOptionSchema(flag: "--paths <p1,p2>", type: "string", description: "Comma-separated relative paths to restore surgically."),
                        CLIOptionSchema(flag: "--restore-ignored", type: "boolean", description: "Also restore APFS-cloned ignored files."),
                        CLIOptionSchema(flag: "--trash", type: "boolean", description: "Move newly added files to macOS Trash instead of Deckel quarantine."),
                    ]
                ),
                CLICommandSchema(
                    name: "checkpoint delete",
                    usage: "deckel checkpoint delete <id|ref> [path] [--path <dir>] [--id <id>] [--confirm] [--json]",
                    description: "Permanently delete one checkpoint, its hidden refs and its copies of ignored files. Requires --confirm.",
                    readOnly: false,
                    destructive: true,
                    exitCodes: [0, 1],
                    options: [
                        CLIOptionSchema(flag: "--id <id>", type: "string", description: "Checkpoint UUID, prefix or ref name."),
                        CLIOptionSchema(flag: "--path <dir>", type: "string", description: "Repository or worktree path (default: current working directory)."),
                        CLIOptionSchema(flag: "--confirm", type: "boolean", description: "Required explicit confirmation."),
                    ]
                ),
                CLICommandSchema(
                    name: "checkpoint prune",
                    usage: "deckel checkpoint prune [path] --keep <n> [--path <dir>] [--confirm] [--json]",
                    description: "Delete old checkpoints and keep the newest <n>. Pinned checkpoints and restore backups are never pruned. Without --confirm it only lists what would go.",
                    readOnly: false,
                    destructive: true,
                    exitCodes: [0, 1],
                    options: [
                        CLIOptionSchema(flag: "--keep <n>", type: "integer", description: "How many of the newest unpinned checkpoints to keep."),
                        CLIOptionSchema(flag: "--path <dir>", type: "string", description: "Repository or worktree path (default: current working directory)."),
                        CLIOptionSchema(flag: "--confirm", type: "boolean", description: "Really delete them."),
                    ]
                ),
                CLICommandSchema(
                    name: "gates",
                    usage: "deckel gates [run|list] [path] [--path <dir>] [--gate <name|id>] [--command <cmd>] [--timeout <sec>] [--list] [--json]",
                    description: "List or run configured/auto-detected verification gates in an isolated copy of a pinned snapshot. Exits 2 when any executed gate fails.",
                    readOnly: false,
                    destructive: false,
                    exitCodes: [0, 1, 2],
                    options: [
                        CLIOptionSchema(flag: "--path <dir>", type: "string", description: "Repository or worktree path (default: current working directory)."),
                        CLIOptionSchema(flag: "--gate <name|id>", type: "string", description: "Filter to a specific configured or auto-detected gate."),
                        CLIOptionSchema(flag: "--command <cmd>", type: "string", description: "Run an ad-hoc shell command inside the isolated materialized tree."),
                        CLIOptionSchema(flag: "--timeout <sec>", type: "integer", description: "Timeout in seconds for an ad-hoc command (default: 300)."),
                        CLIOptionSchema(flag: "--list", type: "boolean", description: "List configured/detected gates and recent runs without executing."),
                    ]
                ),
                CLICommandSchema(
                    name: "agents",
                    usage: "deckel agents [path...] [--path <dir>] [--json]",
                    description: "List running AI coding agents (Claude Code, Codex, Antigravity, Cursor, Aider) attributed to workspaces.",
                    readOnly: true,
                    destructive: false,
                    exitCodes: [0, 1],
                    options: [
                        CLIOptionSchema(flag: "--path <dir>", type: "string", description: "Optional workspace root for attribution (repeatable)."),
                    ]
                ),
                CLICommandSchema(
                    name: "ports",
                    usage: "deckel ports [path...] [--path <dir>] [--port <num>] [--json]",
                    description: "List local listening TCP ports and attributed processes/workspaces.",
                    readOnly: true,
                    destructive: false,
                    exitCodes: [0, 1],
                    options: [
                        CLIOptionSchema(flag: "--path <dir>", type: "string", description: "Optional workspace root for attribution (repeatable)."),
                        CLIOptionSchema(flag: "--port <num>", type: "integer", description: "Filter to a specific TCP port."),
                    ]
                ),
                CLICommandSchema(
                    name: "kill",
                    usage: "deckel kill <pid> [--pid <pid>] [--confirm] [--force] [--dry-run] [--no-verify] [--json]",
                    description: "Stop a verified non-protected process with sysctl ProcessKey checks. Requires --confirm to send a signal.",
                    readOnly: false,
                    destructive: true,
                    exitCodes: [0, 1, 2],
                    options: [
                        CLIOptionSchema(flag: "--pid <pid>", type: "integer", description: "Target process ID."),
                        CLIOptionSchema(flag: "--confirm", type: "boolean", description: "Required explicit confirmation before signaling the process."),
                        CLIOptionSchema(flag: "--force", type: "boolean", description: "Send SIGKILL instead of graceful SIGTERM."),
                        CLIOptionSchema(flag: "--dry-run", type: "boolean", description: "Inspect target process and protection guard without signaling."),
                        CLIOptionSchema(flag: "--no-verify", type: "boolean", description: "Skip post-signal exit and port-freed verification."),
                    ]
                ),
                CLICommandSchema(
                    name: "schema",
                    usage: "deckel schema [--json]",
                    description: "Print machine-readable JSON definitions for all Deckel CLI commands and MCP tools.",
                    readOnly: true,
                    destructive: false,
                    exitCodes: [0],
                    options: []
                ),
                CLICommandSchema(
                    name: "install-cli",
                    usage: "deckel install-cli [--dir <dir>] [--copy-mcp] [--json]",
                    description: "Symlink the bundled deckel CLI into /usr/local/bin or ~/.local/bin and output the ready-to-use MCP config snippet.",
                    readOnly: false,
                    destructive: false,
                    exitCodes: [0, 1],
                    options: [
                        CLIOptionSchema(flag: "--dir <dir>", type: "string", description: "Target bin directory for symlink (defaults to /usr/local/bin if writable, else ~/.local/bin)."),
                        CLIOptionSchema(flag: "--copy-mcp", type: "boolean", description: "Copy the MCP server config JSON snippet to the macOS clipboard."),
                    ]
                ),
                CLICommandSchema(
                    name: "mcp",
                    usage: "deckel mcp [--store <dir>]",
                    description: "Run Deckel's native zero-dependency newline-delimited JSON-RPC 2.0 MCP server on stdin/stdout.",
                    readOnly: false,
                    destructive: false,
                    exitCodes: [0, 1],
                    options: [
                        CLIOptionSchema(flag: "--store <dir>", type: "string", description: "Override local SQLite/vault storage directory."),
                    ]
                ),
            ],
            mcp: MCPCapabilitiesSchema(
                transport: "stdio",
                command: cliBinaryPath,
                args: ["mcp"],
                protocolVersions: DeckelAgentVersion.supportedMCPProtocolVersions,
                tools: mcpTools()
            )
        )
    }
}
