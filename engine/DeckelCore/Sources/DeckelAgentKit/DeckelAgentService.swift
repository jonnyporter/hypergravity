import Darwin
import Foundation
import DeckelCore

public enum DeckelAgentError: Error, LocalizedError, Sendable, Equatable {
    case invalidArguments(String)
    case checkpointNotFound(String)
    case gateNotFound(String)
    case confirmationRequired(String)
    case installFailed(String)

    public var errorCode: String {
        switch self {
        case .invalidArguments: return "invalid_arguments"
        case .checkpointNotFound: return "checkpoint_not_found"
        case .gateNotFound: return "gate_not_found"
        case .confirmationRequired: return "confirmation_required"
        case .installFailed: return "install_failed"
        }
    }

    public var errorDescription: String? {
        switch self {
        case .invalidArguments(let msg): return msg
        case .checkpointNotFound(let id): return "Checkpoint not found: \(id)"
        case .gateNotFound(let name): return "Gate not found: \(name)"
        case .confirmationRequired(let msg): return msg
        case .installFailed(let msg): return msg
        }
    }
}

public enum DeckelErrorMapper {
    public static func map(_ error: Error) -> (code: String, message: String) {
        if let agentError = error as? DeckelAgentError {
            return (agentError.errorCode, agentError.localizedDescription)
        }
        if let deckelError = error as? DeckelError {
            let code: String
            switch deckelError {
            case .invalidPath: code = "invalid_path"
            case .notAGitRepository: code = "not_a_git_repository"
            case .commandFailed: code = "command_failed"
            case .commandTimedOut: code = "command_timed_out"
            case .gitLockPresent: code = "git_lock_present"
            case .safetyCheckpointFailed: code = "safety_checkpoint_failed"
            case .restoreVerificationFailed: code = "restore_verification_failed"
            case .patchConflict: code = "patch_conflict"
            case .protectedProcess: code = "protected_process"
            case .processIdentityMismatch: code = "process_identity_mismatch"
            case .processNotFound: code = "process_not_found"
            case .signalFailed: code = "signal_failed"
            case .databaseError: code = "database_error"
            case .gateBlocked: code = "gate_blocked"
            case .cancelled: code = "cancelled"
            }
            return (code, deckelError.localizedDescription)
        }
        return ("internal_error", error.localizedDescription)
    }
}

public struct CLIInstallStatus: Sendable, Equatable {
    public let installedPath: String?
    public let targetBinary: String?
    public let sourceBinary: String
    public let isInstalled: Bool
    public let inPATH: Bool
    public let skillPath: String

    public init(
        installedPath: String?,
        targetBinary: String?,
        sourceBinary: String,
        isInstalled: Bool,
        inPATH: Bool,
        skillPath: String
    ) {
        self.installedPath = installedPath
        self.targetBinary = targetBinary
        self.sourceBinary = sourceBinary
        self.isInstalled = isInstalled
        self.inPATH = inPATH
        self.skillPath = skillPath
    }
}

public enum DeckelCLIInstaller {
    public static func resolvedSourceBinary(currentExecutable: String? = nil) -> String {
        let fm = FileManager.default
        if fm.isExecutableFile(atPath: DeckelAgentVersion.defaultBundledCLIPath) {
            return DeckelAgentVersion.defaultBundledCLIPath
        }
        if let bundleURL = Bundle.main.bundleURL.path.hasSuffix(".app") ? Bundle.main.bundleURL : nil {
            let bundled = bundleURL.appendingPathComponent("Contents/Helpers/deckel").path
            if fm.isExecutableFile(atPath: bundled) {
                return bundled
            }
        }
        if let currentExecutable, !currentExecutable.isEmpty {
            let resolved = URL(fileURLWithPath: currentExecutable).resolvingSymlinksInPath().path
            if fm.isExecutableFile(atPath: resolved) {
                return resolved
            }
        }
        return DeckelAgentVersion.defaultBundledCLIPath
    }

    public static func resolvedSkillPath() -> String {
        let fm = FileManager.default
        if let bundled = Bundle.main.url(forResource: "SKILL", withExtension: "md")?.path,
           fm.fileExists(atPath: bundled) {
            return bundled
        }
        if fm.fileExists(atPath: DeckelAgentVersion.defaultBundledSkillPath) {
            return DeckelAgentVersion.defaultBundledSkillPath
        }
        return DeckelAgentVersion.defaultBundledSkillPath
    }

    public static func mcpServerSnippetValue(cliPath: String = DeckelAgentVersion.defaultBundledCLIPath) -> JSONValue {
        .object([
            "command": .string(cliPath),
            "args": .array([.string("mcp")]),
        ])
    }

    public static func mcpConfigSnippetValue(cliPath: String = DeckelAgentVersion.defaultBundledCLIPath) -> JSONValue {
        .object([
            "mcpServers": .object([
                "deckel": mcpServerSnippetValue(cliPath: cliPath),
            ]),
        ])
    }

    public static func mcpServerSnippetString(cliPath: String = DeckelAgentVersion.defaultBundledCLIPath) -> String {
        "{\"command\": \"\(cliPath)\", \"args\": [\"mcp\"]}"
    }

    public static func mcpConfigSnippetString(cliPath: String = DeckelAgentVersion.defaultBundledCLIPath) -> String {
        """
        {
          "mcpServers": {
            "deckel": {
              "command": "\(cliPath)",
              "args": ["mcp"]
            }
          }
        }
        """
    }

    public static func detectStatus(currentExecutable: String? = nil) -> CLIInstallStatus {
        let fm = FileManager.default
        let source = resolvedSourceBinary(currentExecutable: currentExecutable)
        let home = fm.homeDirectoryForCurrentUser.path
        let candidates = [
            "/usr/local/bin/deckel",
            (home as NSString).appendingPathComponent(".local/bin/deckel"),
        ]
        let pathEntries = Set((ProcessInfo.processInfo.environment["PATH"] ?? "").split(separator: ":").map(String.init))

        for candidate in candidates {
            if fm.fileExists(atPath: candidate) || isSymlink(atPath: candidate) {
                let target = (try? fm.destinationOfSymbolicLink(atPath: candidate)) ?? candidate
                let parentDir = (candidate as NSString).deletingLastPathComponent
                return CLIInstallStatus(
                    installedPath: candidate,
                    targetBinary: target,
                    sourceBinary: source,
                    isInstalled: true,
                    inPATH: pathEntries.contains(parentDir),
                    skillPath: resolvedSkillPath()
                )
            }
        }

        return CLIInstallStatus(
            installedPath: nil,
            targetBinary: nil,
            sourceBinary: source,
            isInstalled: false,
            inPATH: false,
            skillPath: resolvedSkillPath()
        )
    }

    public static func installCLI(
        preferredDirectory: String? = nil,
        currentExecutable: String? = nil,
        copyMCPToClipboard: Bool = false
    ) throws -> InstallCLIPayload {
        let fm = FileManager.default
        let source = resolvedSourceBinary(currentExecutable: currentExecutable)
        guard fm.isExecutableFile(atPath: source) else {
            throw DeckelAgentError.installFailed("Deckel CLI binary not found or not executable at \(source).")
        }

        let targetDir: String
        if let preferredDirectory, !preferredDirectory.isEmpty {
            targetDir = (preferredDirectory as NSString).expandingTildeInPath
        } else if fm.isWritableFile(atPath: "/usr/local/bin") {
            targetDir = "/usr/local/bin"
        } else {
            targetDir = (fm.homeDirectoryForCurrentUser.path as NSString).appendingPathComponent(".local/bin")
        }

        do {
            try fm.createDirectory(atPath: targetDir, withIntermediateDirectories: true)
        } catch {
            throw DeckelAgentError.installFailed("Failed to create directory \(targetDir): \(error.localizedDescription)")
        }

        let linkPath = (targetDir as NSString).appendingPathComponent("deckel")
        if fm.fileExists(atPath: linkPath) || isSymlink(atPath: linkPath) {
            // Only ever replace an earlier link to Deckel, never someone else's program.
            let oldTarget = isSymlink(atPath: linkPath) ? (try? fm.destinationOfSymbolicLink(atPath: linkPath)) : nil
            guard let oldTarget, (oldTarget as NSString).lastPathComponent.lowercased().hasPrefix("deckel") else {
                throw DeckelAgentError.installFailed("\(linkPath) already exists and does not belong to Deckel. Move it away or pass another folder with --dir.")
            }
            do {
                try fm.removeItem(atPath: linkPath)
            } catch {
                throw DeckelAgentError.installFailed("Cannot replace existing \(linkPath): \(error.localizedDescription)")
            }
        }

        do {
            try fm.createSymbolicLink(atPath: linkPath, withDestinationPath: source)
        } catch {
            throw DeckelAgentError.installFailed("Failed to create symlink \(linkPath) -> \(source): \(error.localizedDescription)")
        }

        let pathEntries = Set((ProcessInfo.processInfo.environment["PATH"] ?? "").split(separator: ":").map(String.init))
        let inPATH = pathEntries.contains(targetDir)

        let mcpPathForSnippet = fm.isExecutableFile(atPath: DeckelAgentVersion.defaultBundledCLIPath)
            ? DeckelAgentVersion.defaultBundledCLIPath
            : source

        var copied = false
        if copyMCPToClipboard {
            copied = copyToClipboard(mcpServerSnippetString(cliPath: mcpPathForSnippet))
        }

        return InstallCLIPayload(
            sourceBinary: source,
            symlinkPath: linkPath,
            installed: true,
            copiedMCPConfig: copied,
            inPATH: inPATH,
            mcpServerSnippet: mcpServerSnippetValue(cliPath: mcpPathForSnippet),
            mcpConfigSnippet: mcpConfigSnippetValue(cliPath: mcpPathForSnippet),
            skillPath: resolvedSkillPath()
        )
    }

    @discardableResult
    public static func copyToClipboard(_ text: String) -> Bool {
        let process = Process()
        process.executableURL = URL(fileURLWithPath: "/usr/bin/pbcopy")
        let pipe = Pipe()
        process.standardInput = pipe
        do {
            try process.run()
            pipe.fileHandleForWriting.write(Data(text.utf8))
            try? pipe.fileHandleForWriting.close()
            process.waitUntilExit()
            return process.terminationStatus == 0
        } catch {
            return false
        }
    }

    private static func isSymlink(atPath path: String) -> Bool {
        guard let attrs = try? FileManager.default.attributesOfItem(atPath: path),
              let type = attrs[.type] as? FileAttributeType else {
            return false
        }
        return type == .typeSymbolicLink
    }
}

// MARK: - High-Level Agent Service (Shared by CLI, MCP, and AppIntents)

public struct DeckelAgentService: Sendable {
    public let coordinator: DeckelCoordinator

    public init(coordinator: DeckelCoordinator) {
        self.coordinator = coordinator
    }

    public init(baseDirectoryURL: URL? = nil) throws {
        self.coordinator = try DeckelCoordinator(baseDirectoryURL: baseDirectoryURL)
    }

    // MARK: - Root Resolution

    public func resolveScanRoots(
        explicitPaths: [String]?,
        useCurrentDirectory: Bool = false
    ) async throws -> [String] {
        if let explicitPaths, !explicitPaths.isEmpty {
            return try explicitPaths.map { raw in
                let path = normalizePath(raw)
                var isDirectory: ObjCBool = false
                // "Nothing found" for a mistyped path would read as "no conflicts".
                guard !raw.isEmpty, FileManager.default.fileExists(atPath: path, isDirectory: &isDirectory), isDirectory.boolValue else {
                    throw DeckelError.invalidPath("\(raw.isEmpty ? "(empty)" : path) is not a folder")
                }
                return path
            }
        }
        if useCurrentDirectory {
            return [normalizePath(FileManager.default.currentDirectoryPath)]
        }
        let settings = try await coordinator.loadSettings()
        if !settings.watchedRoots.isEmpty {
            return settings.watchedRoots.map { normalizePath($0) }
        }
        return [normalizePath(FileManager.default.currentDirectoryPath)]
    }

    private func normalizePath(_ raw: String) -> String {
        let expanded = (raw as NSString).expandingTildeInPath
        return URL(fileURLWithPath: expanded).standardizedFileURL.path
    }

    private func discoverAnnotatedSnapshot(
        roots: [String],
        maxDepth: Int = 4,
        includeProcesses: Bool = true
    ) async -> (workspaces: [Workspace], conflicts: [ConflictItem], processes: [ProcessRow]) {
        let initialWorkspaces = await coordinator.git.discoverWorkspaces(watchedRoots: roots, maxDepth: maxDepth)
        async let conflictsTask = coordinator.git.computeConflictRadar(workspaces: initialWorkspaces)
        let sampledProcesses: [ProcessRow]
        if includeProcesses {
            sampledProcesses = await coordinator.processes.sample(workspaces: initialWorkspaces)
        } else {
            sampledProcesses = []
        }
        let conflicts = await conflictsTask
        var workspaces = initialWorkspaces

        var severityByWT: [String: ConflictSeverity] = [:]
        for conflict in conflicts {
            severityByWT[conflict.worktreeAID] = max(severityByWT[conflict.worktreeAID] ?? .none, conflict.severity)
            severityByWT[conflict.worktreeBID] = max(severityByWT[conflict.worktreeBID] ?? .none, conflict.severity)
        }

        for wi in workspaces.indices {
            for wti in workspaces[wi].worktrees.indices {
                let wtID = workspaces[wi].worktrees[wti].id
                workspaces[wi].worktrees[wti].conflictSeverity = severityByWT[wtID] ?? .none
                if workspaces[wi].worktrees[wti].detectedAgent == nil,
                   let agentProc = sampledProcesses.first(where: { $0.workspaceID == wtID && $0.flags.contains(.agent) }) {
                    switch agentProc.toolLabel {
                    case "claude": workspaces[wi].worktrees[wti].detectedAgent = .claudeCode
                    case "codex": workspaces[wi].worktrees[wti].detectedAgent = .codex
                    case "aider": workspaces[wi].worktrees[wti].detectedAgent = .aider
                    case "cursor": workspaces[wi].worktrees[wti].detectedAgent = .cursor
                    case "antigravity": workspaces[wi].worktrees[wti].detectedAgent = .antigravity
                    default: workspaces[wi].worktrees[wti].detectedAgent = .custom
                    }
                }
            }
        }

        return (workspaces, conflicts, sampledProcesses)
    }

    // MARK: - Status / Worktrees / Conflicts

    public func status(
        paths: [String]? = nil,
        useCurrentDirectory: Bool = false,
        maxDepth: Int = 4
    ) async throws -> StatusPayload {
        let roots = try await resolveScanRoots(explicitPaths: paths, useCurrentDirectory: useCurrentDirectory)
        let snapshot = await discoverAnnotatedSnapshot(roots: roots, maxDepth: maxDepth, includeProcesses: true)

        let workspacePayloads = snapshot.workspaces.map(WorkspaceSummaryPayload.init)
        let conflictPayloads = snapshot.conflicts.map(ConflictPayload.init)
        let agentRows = snapshot.processes.filter { $0.flags.contains(.agent) }
        let agentPayloads = agentRows.map(ProcessPayload.init)
        let listenerPayloads = buildListeningPortPayloads(from: snapshot.processes, portFilter: nil)

        let allWTs = snapshot.workspaces.flatMap(\.worktrees)
        let mergeCount = snapshot.conflicts.filter { $0.severity == .mergeConflict }.count
        let overlapCount = snapshot.conflicts.count - mergeCount

        let counts = StatusSummaryCounts(
            repoCount: snapshot.workspaces.count,
            worktreeCount: allWTs.count,
            dirtyWorktreeCount: allWTs.filter(\.isDirty).count,
            totalDirtyFiles: allWTs.reduce(0) { $0 + $1.dirtyCount },
            conflictCount: snapshot.conflicts.count,
            mergeConflictCount: mergeCount,
            overlapCount: overlapCount,
            activeAgentCount: agentPayloads.count,
            listeningPortCount: listenerPayloads.count
        )

        return StatusPayload(
            scannedRoots: roots,
            summary: counts,
            workspaces: workspacePayloads,
            conflicts: conflictPayloads,
            agents: agentPayloads,
            listeningPorts: listenerPayloads
        )
    }

    public func worktrees(
        paths: [String]? = nil,
        useCurrentDirectory: Bool = false,
        dirtyOnly: Bool = false,
        maxDepth: Int = 4
    ) async throws -> WorktreesPayload {
        let roots = try await resolveScanRoots(explicitPaths: paths, useCurrentDirectory: useCurrentDirectory)
        let snapshot = await discoverAnnotatedSnapshot(roots: roots, maxDepth: maxDepth, includeProcesses: true)

        var items: [WorktreeSummaryPayload] = []
        for ws in snapshot.workspaces {
            for wt in ws.worktrees {
                if dirtyOnly && !wt.isDirty { continue }
                items.append(WorktreeSummaryPayload(worktree: wt, repoName: ws.name))
            }
        }

        return WorktreesPayload(
            scannedRoots: roots,
            dirtyOnly: dirtyOnly,
            count: items.count,
            worktrees: items
        )
    }

    public func conflicts(
        paths: [String]? = nil,
        useCurrentDirectory: Bool = false,
        mergeOnly: Bool = false,
        maxDepth: Int = 4
    ) async throws -> ConflictsPayload {
        let roots = try await resolveScanRoots(explicitPaths: paths, useCurrentDirectory: useCurrentDirectory)
        let snapshot = await discoverAnnotatedSnapshot(roots: roots, maxDepth: maxDepth, includeProcesses: false)

        let filtered = mergeOnly
            ? snapshot.conflicts.filter { $0.severity == .mergeConflict }
            : snapshot.conflicts

        let payloads = filtered.map(ConflictPayload.init)
        let mergeCount = filtered.filter { $0.severity == .mergeConflict }.count
        let overlapCount = filtered.count - mergeCount

        return ConflictsPayload(
            scannedRoots: roots,
            severityFilter: mergeOnly ? "merge" : "all",
            count: payloads.count,
            mergeConflictCount: mergeCount,
            overlapCount: overlapCount,
            conflicts: payloads
        )
    }

    // MARK: - Landed Check

    public func landed(path: String, options: LandedOptions) async throws -> LandedReport {
        let (workspace, _) = try await coordinator.git.resolveWorktree(at: path)
        return try await coordinator.landed.check(workspace: workspace, options: options)
    }

    // MARK: - Checkpoints

    public func createCheckpoint(
        path: String,
        label: String? = nil,
        trigger: CheckpointTrigger = .hook,
        pin: Bool = false,
        includeIgnored: Bool = true
    ) async throws -> CheckpointCreatePayload {
        let (_, wt) = try await coordinator.git.resolveWorktree(at: path)
        let settings = try await coordinator.loadSettings()
        let patterns = includeIgnored ? settings.ignoredClonePatterns : []

        let cp = try await coordinator.checkpoints.capture(
            worktree: wt,
            trigger: trigger,
            label: label ?? "\(trigger.displayLabel) checkpoint (\(wt.displayBranch))",
            ignoredPatterns: patterns,
            isPinned: pin
        )
        return CheckpointCreatePayload(checkpoint: CheckpointPayload(checkpoint: cp))
    }

    public func listCheckpoints(
        path: String?,
        limit: Int = 50,
        includeSafety: Bool = true
    ) async throws -> CheckpointListPayload {
        let resolvedWorktreePath: String?
        let rawList: [Checkpoint]
        // Filtering comes first, or `--no-safety --limit 1` is empty when the newest one is a backup.
        let fetchLimit = includeSafety ? max(1, limit) : Int.max
        if let path, !path.isEmpty {
            let (_, wt) = try await coordinator.git.resolveWorktree(at: path)
            resolvedWorktreePath = wt.rootPath
            rawList = try await coordinator.checkpoints.listCheckpoints(for: wt.id, limit: fetchLimit)
        } else {
            resolvedWorktreePath = nil
            rawList = try await coordinator.checkpoints.listAllCheckpoints(limit: fetchLimit)
        }

        let filtered = includeSafety ? rawList : rawList.filter { !$0.isSafetyBackup }
        let payloads = filtered.prefix(max(1, limit)).map(CheckpointPayload.init)

        return CheckpointListPayload(
            worktreePath: resolvedWorktreePath,
            count: payloads.count,
            checkpoints: payloads
        )
    }

    public func restoreCheckpoint(
        path: String,
        identifier: String,
        dryRun: Bool,
        relativePaths: [String]? = nil,
        restoreIgnored: Bool = false,
        useTrash: Bool = false
    ) async throws -> CheckpointRestorePayload {
        let (_, wt) = try await coordinator.git.resolveWorktree(at: path)
        let target = try await findCheckpoint(identifier, in: wt)

        // An empty selection must never grow into a restore of everything.
        if let relativePaths, relativePaths.isEmpty || relativePaths.contains(where: {
            $0.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty
        }) {
            throw DeckelAgentError.invalidArguments("Empty file path. Leave the option out to restore everything.")
        }
        let cleanedPaths = relativePaths

        if dryRun {
            let preview = try await coordinator.checkpoints.previewRestore(
                worktree: wt,
                target: target,
                paths: cleanedPaths
            )
            return CheckpointRestorePayload(
                dryRun: true,
                worktreePath: wt.rootPath,
                targetCheckpoint: CheckpointPayload(checkpoint: target),
                selectedPaths: cleanedPaths,
                headChangedSinceCheckpoint: preview.headChangedSinceCheckpoint,
                changes: preview.changes.map(RestoreFileChangePayload.init),
                ignoredClonesAvailable: preview.ignoredClonesAvailable.map(IgnoredClonePayload.init),
                verified: nil,
                safetyCheckpoint: nil,
                restoredPaths: nil,
                quarantinedPaths: nil,
                quarantineDirectory: nil,
                completedAt: nil,
                notes: preview.notes
            )
        } else {
            let result = try await coordinator.checkpoints.restore(
                worktree: wt,
                target: target,
                paths: cleanedPaths,
                restoreIgnoredClones: restoreIgnored,
                useTrashForRemovals: useTrash
            )
            return CheckpointRestorePayload(
                dryRun: false,
                worktreePath: wt.rootPath,
                targetCheckpoint: CheckpointPayload(checkpoint: result.targetCheckpoint),
                selectedPaths: cleanedPaths,
                headChangedSinceCheckpoint: nil,
                changes: nil,
                ignoredClonesAvailable: nil,
                verified: result.verified,
                safetyCheckpoint: CheckpointPayload(checkpoint: result.safetyCheckpoint),
                restoredPaths: result.restoredPaths,
                quarantinedPaths: result.quarantinedPaths,
                quarantineDirectory: result.quarantineDirectory,
                completedAt: result.completedAt,
                stagingRestored: result.stagingRestored,
                notes: result.notes
            )
        }
    }

    /// Permanently removes one checkpoint. Only offered on the command line, not to agents over MCP.
    public func deleteCheckpoint(path: String, identifier: String, confirm: Bool) async throws -> CheckpointDeletePayload {
        let (_, wt) = try await coordinator.git.resolveWorktree(at: path)
        guard identifier.lowercased() != "latest" else {
            throw DeckelAgentError.invalidArguments("Name the checkpoint to delete by its id. 'latest' could change in the meantime.")
        }
        let target = try await findCheckpoint(identifier, in: wt)
        guard confirm else {
            throw DeckelAgentError.confirmationRequired("Deleting '\(target.label)' cannot be undone. Add --confirm to go ahead.")
        }
        try await coordinator.checkpoints.deleteCheckpoint(target, worktree: wt)
        return CheckpointDeletePayload(
            worktreePath: wt.rootPath, deleted: true, count: 1, checkpoints: [CheckpointPayload(checkpoint: target)]
        )
    }

    /// Removes all but the newest unpinned checkpoints of a worktree. Restore backups are pinned and stay.
    public func pruneCheckpoints(path: String, keep: Int, confirm: Bool) async throws -> CheckpointDeletePayload {
        let (_, wt) = try await coordinator.git.resolveWorktree(at: path)
        let old = try await coordinator.checkpoints.listCheckpoints(for: wt.id, limit: Int.max)
            .filter { !$0.isPinned }
            .dropFirst(max(0, keep))
        if confirm {
            for checkpoint in old { try await coordinator.checkpoints.deleteCheckpoint(checkpoint, worktree: wt) }
        }
        return CheckpointDeletePayload(
            worktreePath: wt.rootPath, deleted: confirm, count: old.count, checkpoints: old.map(CheckpointPayload.init)
        )
    }

    private func findCheckpoint(_ identifier: String, in worktree: Worktree) async throws -> Checkpoint {
        let list = try await coordinator.checkpoints.listCheckpoints(for: worktree.id, limit: Int.max)
        let query = identifier.trimmingCharacters(in: .whitespacesAndNewlines).lowercased()

        if query == "latest" {
            // Gate snapshots and safety backups are taken by Deckel itself. Someone who asks for the latest
            // checkpoint means the last one that was made on purpose.
            guard let latest = list.first(where: { !$0.isSafetyBackup && $0.trigger != .preGate }) else {
                throw DeckelAgentError.checkpointNotFound("latest (none was created for \(worktree.rootPath) yet)")
            }
            return latest
        }
        if let exact = list.first(where: { cp in
            [cp.id.uuidString, cp.refName, cp.deckelRefName, cp.treeOID, cp.commitOID].contains { $0.lowercased() == query }
        }) {
            return exact
        }

        guard query.count >= 4 else {
            throw DeckelAgentError.invalidArguments("'\(identifier)' is too short. Use at least 4 characters of the checkpoint id.")
        }
        let matches = list.filter { cp in
            [cp.id.uuidString, cp.treeOID, cp.commitOID].contains { $0.lowercased().hasPrefix(query) }
        }
        guard let first = matches.first else { throw DeckelAgentError.checkpointNotFound(identifier) }
        guard matches.allSatisfy({ $0.treeOID == first.treeOID }) else {
            throw DeckelAgentError.invalidArguments("'\(identifier)' fits \(matches.count) checkpoints. Use more characters of the id.")
        }
        return first
    }

    // MARK: - Verification Gates

    public func listGates(path: String) async throws -> GatesPayload {
        let (_, wt) = try await coordinator.git.resolveWorktree(at: path)
        let specs = await coordinator.gates.suggestedGates(for: wt)
        let rawRuns = try await coordinator.gates.listGateRuns(worktreeID: wt.id)
        let evaluatedRuns = await coordinator.gates.evaluateStaleness(runs: rawRuns, worktree: wt)

        let passedCount = evaluatedRuns.filter { $0.status == .passed }.count
        let failedCount = evaluatedRuns.filter { $0.status == .failed || $0.status == .timedOut || $0.status == .blocked }.count

        return GatesPayload(
            mode: "list",
            worktreePath: wt.rootPath,
            branch: wt.displayBranch,
            configuredGates: specs.map(GateSpecPayload.init),
            runs: evaluatedRuns.map(GateRunPayload.init),
            passedCount: passedCount,
            failedCount: failedCount,
            allPassed: failedCount == 0
        )
    }

    public func runGates(
        path: String,
        gateFilter: String? = nil,
        adHocCommand: String? = nil,
        timeoutSeconds: Int = 300
    ) async throws -> GatesPayload {
        let (_, wt) = try await coordinator.git.resolveWorktree(at: path)
        let configured = await coordinator.gates.suggestedGates(for: wt)

        let specsToRun: [GateSpec]
        if let adHocCommand, !adHocCommand.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty {
            let trimmed = adHocCommand.trimmingCharacters(in: .whitespacesAndNewlines)
            specsToRun = [
                GateSpec(
                    workspacePath: wt.commonDir,
                    name: "Ad-hoc Command",
                    executable: "/bin/sh",
                    arguments: ["-c", trimmed],
                    relativeCWD: ".",
                    timeoutSeconds: max(1, timeoutSeconds),
                    preset: .custom,
                    isTrusted: true
                ),
            ]
        } else if let gateFilter, !gateFilter.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty {
            let needle = gateFilter.trimmingCharacters(in: .whitespacesAndNewlines).lowercased()
            let matching = configured.filter {
                $0.id.uuidString.lowercased() == needle ||
                $0.id.uuidString.lowercased().hasPrefix(needle) ||
                $0.name.lowercased() == needle ||
                $0.name.lowercased().contains(needle)
            }
            guard !matching.isEmpty else {
                throw DeckelAgentError.gateNotFound(gateFilter)
            }
            specsToRun = matching
        } else {
            specsToRun = configured
        }

        // Seal one shared pinned checkpoint for all gates in this invocation so every gate validates the exact same tree
        let pinnedSnapshot = try await coordinator.checkpoints.capture(
            worktree: wt,
            trigger: .preGate,
            label: "Pinned tree for \(specsToRun.count) gate\(specsToRun.count == 1 ? "" : "s")",
            ignoredPatterns: [],
            isPinned: false
        )

        var runs: [GateRun] = []
        for spec in specsToRun {
            let run = try await coordinator.gates.runGate(
                spec: spec,
                worktree: wt,
                pinnedCheckpoint: pinnedSnapshot
            )
            runs.append(run)
        }

        let passedCount = runs.filter { $0.status == .passed }.count
        let failedCount = runs.count - passedCount

        return GatesPayload(
            mode: "run",
            worktreePath: wt.rootPath,
            branch: wt.displayBranch,
            configuredGates: configured.map(GateSpecPayload.init),
            runs: runs.map(GateRunPayload.init),
            passedCount: passedCount,
            failedCount: failedCount,
            allPassed: failedCount == 0
        )
    }

    // MARK: - Agents, Ports & Kill Deck

    public func agents(paths: [String]? = nil) async throws -> AgentsPayload {
        let roots = try await resolveScanRoots(explicitPaths: paths)
        let workspaces = await coordinator.git.discoverWorkspaces(watchedRoots: roots)
        let rows = await coordinator.processes.sample(workspaces: workspaces)
        let agentRows = rows.filter { $0.flags.contains(.agent) }
        return AgentsPayload(
            scannedRoots: roots,
            count: agentRows.count,
            agents: agentRows.map(ProcessPayload.init)
        )
    }

    public func ports(paths: [String]? = nil, portFilter: UInt16? = nil) async throws -> PortsPayload {
        let roots = try await resolveScanRoots(explicitPaths: paths)
        let workspaces = await coordinator.git.discoverWorkspaces(watchedRoots: roots)
        let rows = await coordinator.processes.sample(workspaces: workspaces)
        let listeners = buildListeningPortPayloads(from: rows, portFilter: portFilter)
        return PortsPayload(
            scannedRoots: roots,
            portFilter: portFilter,
            count: listeners.count,
            listeners: listeners
        )
    }

    public func killDeck(
        paths: [String]? = nil,
        filter: String = "all",
        portFilter: UInt16? = nil
    ) async throws -> KillDeckPayload {
        let roots = try await resolveScanRoots(explicitPaths: paths)
        let workspaces = await coordinator.git.discoverWorkspaces(watchedRoots: roots)
        let rows = await coordinator.processes.sample(workspaces: workspaces)

        let normalizedFilter = filter.lowercased()
        let filteredRows = rows.filter { row in
            if let portFilter, !row.ports.contains(where: { $0.port == portFilter }) {
                return false
            }
            switch normalizedFilter {
            case "agents":
                return row.flags.contains(.agent)
            case "listening":
                return !row.ports.isEmpty
            case "runaway":
                return row.isRunaway
            default:
                return true
            }
        }

        let listeners = buildListeningPortPayloads(from: filteredRows, portFilter: portFilter)
        return KillDeckPayload(
            scannedRoots: roots,
            filter: normalizedFilter,
            portFilter: portFilter,
            processCount: filteredRows.count,
            agentCount: filteredRows.filter { $0.flags.contains(.agent) }.count,
            listeningPortCount: listeners.count,
            runawayCount: filteredRows.filter(\.isRunaway).count,
            processes: filteredRows.map(ProcessPayload.init),
            listeners: listeners
        )
    }

    public func stopProcess(
        pid: Int32,
        confirm: Bool,
        force: Bool = false,
        dryRun: Bool = false,
        verify: Bool = true
    ) async throws -> KillProcessPayload {
        guard pid > 0 else {
            throw DeckelAgentError.invalidArguments("PID must be a positive integer.")
        }

        let row = try await resolveLiveProcessRow(pid: pid)
        let signalName = force ? "SIGKILL" : "SIGTERM"

        if dryRun {
            return KillProcessPayload(
                pid: pid,
                dryRun: true,
                confirmed: confirm,
                signal: signalName,
                signaled: false,
                processExited: nil,
                process: ProcessPayload(row: row),
                verifications: []
            )
        }

        guard confirm else {
            throw DeckelAgentError.confirmationRequired(
                "Refusing to send \(signalName) to PID \(pid) (\(row.name)) without explicit confirmation (pass --confirm or confirm: true)."
            )
        }

        if force {
            try await coordinator.processes.forceKill(row: row)
        } else {
            try await coordinator.processes.gracefulStop(row: row)
        }

        var verifications: [TerminationVerificationPayload] = []
        var processExited: Bool? = nil
        var portsStillInUse: [Int]? = nil
        if verify {
            // Dev servers often take a second or two to shut down. This ends early once everything is clear.
            let intervals = [250, 1000, 2000, 3000]
            let snaps = await coordinator.processes.verifyTerminationAndPorts(row: row, intervalsMs: intervals)
            verifications = snaps.map(TerminationVerificationPayload.init)
            processExited = snaps.last?.processExited
            portsStillInUse = snaps.last?.portStates.filter { $0.value != .freed }.keys.map(Int.init).sorted()
        }

        return KillProcessPayload(
            pid: pid,
            dryRun: false,
            confirmed: true,
            signal: signalName,
            signaled: true,
            processExited: processExited,
            process: ProcessPayload(row: row),
            verifications: verifications,
            portsStillInUse: portsStillInUse
        )
    }

    private func resolveLiveProcessRow(pid: Int32) async throws -> ProcessRow {
        let settings = try await coordinator.loadSettings()
        let workspaces = await coordinator.git.discoverWorkspaces(watchedRoots: settings.watchedRoots, maxDepth: 2)
        let sampled = await coordinator.processes.sample(workspaces: workspaces)
        if let found = sampled.first(where: { $0.key.pid == pid }) {
            return found
        }

        // Fall back to direct live sysctl inspection for user processes outside known dev-tool names
        guard let liveKey = ProcessDeckService.readLiveProcessKey(pid: pid) else {
            throw DeckelError.processNotFound(pid: pid)
        }
        let exePath = ProcessDeckService.readExecutablePath(pid: pid) ?? "pid-\(pid)"
        let name = (exePath as NSString).lastPathComponent
        let myUID = Darwin.getuid()
        let ancestors = ProcessDeckService.ancestorPIDsOfSelf()
        let protection = ProcessDeckService.evaluateProtection(
            pid: pid,
            uid: liveKey.uid,
            myUID: myUID,
            ancestors: ancestors,
            executablePath: exePath,
            name: name,
            ports: []
        )
        var flags: Set<ProcessFlag> = []
        if protection != nil {
            flags.insert(.protected)
        }

        return ProcessRow(
            key: liveKey,
            ppid: 0,
            pgid: pid,
            executablePath: exePath,
            name: name,
            commandLine: exePath,
            cwd: nil,
            cpuPercent: 0,
            rssBytes: 0,
            elapsedSeconds: 0,
            workspaceID: nil,
            workspaceName: nil,
            toolLabel: name,
            ports: [],
            flags: flags,
            protectedReason: protection
        )
    }

    private func buildListeningPortPayloads(from rows: [ProcessRow], portFilter: UInt16?) -> [ListeningPortPayload] {
        var result: [ListeningPortPayload] = []
        for row in rows {
            for port in row.ports {
                if let portFilter, port.port != portFilter {
                    continue
                }
                result.append(ListeningPortPayload(port: port, process: row))
            }
        }
        return result.sorted { lhs, rhs in
            if lhs.port != rhs.port { return lhs.port < rhs.port }
            return lhs.pid < rhs.pid
        }
    }
}
