@_exported import CheckpointKit
@_exported import CommandRunner
@_exported import GateRunner
@_exported import GitWorkspace
@_exported import LandedWork
@_exported import LocalStore
@_exported import ProcessDeck
@_exported import DeckelModel

import Foundation

public actor DeckelCoordinator {
    public let store: LocalStore
    public let runner: CommandRunner
    public let checkpoints: CheckpointService
    public let git: GitWorkspaceService
    public let landed: LandedWorkService
    public let history: WorkHistoryService
    public let gates: GateRunnerService
    public let processes: ProcessDeckService

    /// - Parameter checkRoom: see `GateRunnerService`.
    public init(baseDirectoryURL: URL? = nil, checkRoom: URL? = nil, runner: CommandRunner = .shared) throws {
        let store = try LocalStore(baseDirectoryURL: baseDirectoryURL)
        self.store = store
        self.runner = runner
        let checkpoints = CheckpointService(runner: runner, store: store)
        self.checkpoints = checkpoints
        self.git = GitWorkspaceService(runner: runner, store: store, checkpointService: checkpoints)
        self.landed = LandedWorkService(runner: runner, store: store, checkpointService: checkpoints)
        self.history = WorkHistoryService(runner: runner)
        self.gates = GateRunnerService(runner: runner, checkpointService: checkpoints, store: store, room: checkRoom)
        self.processes = ProcessDeckService(runner: runner)
    }

    public func loadSettings() async throws -> DeckelSettings {
        try await store.loadSettings()
    }

    public func saveSettings(_ settings: DeckelSettings) async throws {
        try await store.saveSettings(settings)
    }

    public func refreshSnapshot() async throws -> (
        workspaces: [Workspace],
        conflicts: [ConflictItem],
        processes: [ProcessRow]
    ) {
        let settings = try await store.loadSettings()
        let discovered = await git.discoverWorkspaces(watchedRoots: settings.watchedRoots)
        async let conflictsTask = git.computeConflictRadar(workspaces: discovered)
        async let processesTask = processes.sample(workspaces: discovered)
        let conflicts = await conflictsTask
        let sampledProcesses = await processesTask
        var workspaces = discovered

        // Stamp max conflict severity onto each affected worktree
        var severityByWT: [String: ConflictSeverity] = [:]
        for conflict in conflicts {
            severityByWT[conflict.worktreeAID] = max(severityByWT[conflict.worktreeAID] ?? .none, conflict.severity)
            severityByWT[conflict.worktreeBID] = max(severityByWT[conflict.worktreeBID] ?? .none, conflict.severity)
        }

        // Annotate detected agents from live processes + conflict severity
        for wi in workspaces.indices {
            for wti in workspaces[wi].worktrees.indices {
                let wtID = workspaces[wi].worktrees[wti].id
                workspaces[wi].worktrees[wti].conflictSeverity = severityByWT[wtID] ?? .none
                if workspaces[wi].worktrees[wti].detectedAgent == nil {
                    if let agentProc = sampledProcesses.first(where: { $0.workspaceID == wtID && $0.flags.contains(.agent) }) {
                        switch agentProc.toolLabel {
                        case "claude": workspaces[wi].worktrees[wti].detectedAgent = .claudeCode
                        case "codex": workspaces[wi].worktrees[wti].detectedAgent = .codex
                        case "antigravity": workspaces[wi].worktrees[wti].detectedAgent = .antigravity
                        case "cursor": workspaces[wi].worktrees[wti].detectedAgent = .cursor
                        case "aider": workspaces[wi].worktrees[wti].detectedAgent = .aider
                        default: workspaces[wi].worktrees[wti].detectedAgent = .custom
                        }
                    }
                }
            }
        }

        return (workspaces, conflicts, sampledProcesses)
    }

    /// Takes a checkpoint after an agent has stopped writing, unless the newest one already holds the same files.
    /// Only the newest `keep` of these automatic checkpoints stay. Pinned ones and all others are never removed.
    public func checkpointWhenQuiet(worktree: Worktree, keep: Int = 50) async throws -> Checkpoint? {
        let settings = try await store.loadSettings()
        let existing = try await checkpoints.listCheckpoints(for: worktree.id, limit: Int.max)
        let current = try await checkpoints.currentWorktreeTreeOID(worktree: worktree)
        guard existing.first?.treeOID != current else { return nil }
        let created = try await checkpoints.capture(
            worktree: worktree, trigger: .quiet, label: nil, ignoredPatterns: settings.ignoredClonePatterns
        )
        for old in existing.filter({ $0.trigger == .quiet && !$0.isPinned }).dropFirst(max(0, keep - 1)) {
            try await checkpoints.deleteCheckpoint(old, worktree: worktree)
        }
        return created
    }

    public func checkpointAllDirty(
        workspaces: [Workspace],
        trigger: CheckpointTrigger = .manual
    ) async throws -> [Checkpoint] {
        let settings = try await store.loadSettings()
        var created: [Checkpoint] = []
        for ws in workspaces {
            for wt in ws.worktrees where wt.isDirty {
                let cp = try await checkpoints.capture(
                    worktree: wt,
                    trigger: trigger,
                    label: "Checkpoint All (\(wt.name))",
                    ignoredPatterns: settings.ignoredClonePatterns
                )
                created.append(cp)
            }
        }
        return created
    }
}
