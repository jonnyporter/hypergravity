import Foundation
import DeckelCore

public struct CLIExecutionResult: Sendable, Equatable {
    public let exitCode: DeckelExitCode
    public let stdout: String
    public let stderr: String

    public init(exitCode: DeckelExitCode, stdout: String = "", stderr: String = "") {
        self.exitCode = exitCode
        self.stdout = stdout
        self.stderr = stderr
    }
}

public struct DeckelCLIRunner: Sendable {
    private let defaultStoreURL: URL?
    private let currentExecutablePath: String?

    public init(defaultStoreURL: URL? = nil, currentExecutablePath: String? = nil) {
        self.defaultStoreURL = defaultStoreURL
        self.currentExecutablePath = currentExecutablePath
    }

    /// Executes any non-interactive CLI subcommand and returns structured stdout, stderr, and exit code.
    public func run(arguments rawArguments: [String]) async -> CLIExecutionResult {
        let parsed = extractGlobalOptions(rawArguments)
        let jsonMode = parsed.jsonMode
        let storeURL = parsed.storeURL ?? defaultStoreURL
        let args = parsed.remaining

        if parsed.showVersion {
            if jsonMode {
                let payload = ["tool": "deckel", "version": DeckelAgentVersion.cliVersion, "schemaVersion": DeckelAgentVersion.schemaVersion]
                return encodeEnvelope(command: "version", exitCode: .success, data: payload)
            }
            return CLIExecutionResult(exitCode: .success, stdout: "deckel \(DeckelAgentVersion.cliVersion)\n")
        }

        guard let subcommand = args.first else {
            return helpResult(jsonMode: jsonMode)
        }

        if subcommand == "help" || parsed.showHelp {
            return helpResult(jsonMode: jsonMode)
        }

        let rest = Array(args.dropFirst())

        if subcommand == "schema" {
            let cliPath = DeckelCLIInstaller.resolvedSourceBinary(currentExecutable: currentExecutablePath)
            let schema = DeckelToolCatalog.fullSchema(cliBinaryPath: cliPath)
            do {
                let text = try DeckelJSONCoding.encodePrettyString(schema)
                return CLIExecutionResult(exitCode: .success, stdout: text + "\n")
            } catch {
                return errorResult(command: "schema", error: error, jsonMode: true)
            }
        }

        if subcommand == "install-cli" {
            do {
                return try handleInstallCLI(args: rest, jsonMode: jsonMode)
            } catch {
                return errorResult(command: "install-cli", error: error, jsonMode: jsonMode)
            }
        }

        let resolvedCommandName = subcommand == "checkpoint"
            ? checkpointCommandName(args: rest)
            : subcommand

        do {
            let service = try DeckelAgentService(baseDirectoryURL: storeURL)
            switch subcommand {
            case "status":
                return try await handleStatus(args: rest, service: service, jsonMode: jsonMode)
            case "worktrees":
                return try await handleWorktrees(args: rest, service: service, jsonMode: jsonMode)
            case "conflicts":
                return try await handleConflicts(args: rest, service: service, jsonMode: jsonMode)
            case "landed":
                return try await handleLanded(args: rest, service: service, jsonMode: jsonMode)
            case "checkpoint":
                return try await handleCheckpoint(args: rest, service: service, jsonMode: jsonMode)
            case "gates":
                return try await handleGates(args: rest, service: service, jsonMode: jsonMode)
            case "agents":
                return try await handleAgents(args: rest, service: service, jsonMode: jsonMode)
            case "ports":
                return try await handlePorts(args: rest, service: service, jsonMode: jsonMode)
            case "kill":
                return try await handleKill(args: rest, service: service, jsonMode: jsonMode)
            case "mcp":
                return errorResult(
                    command: "mcp",
                    error: DeckelAgentError.invalidArguments("Use DeckelMCPServer.runStdio() to launch the stdio MCP server."),
                    jsonMode: jsonMode
                )
            default:
                return errorResult(
                    command: subcommand,
                    error: DeckelAgentError.invalidArguments("Unknown command: \(subcommand). Run 'deckel --help' or 'deckel schema'."),
                    jsonMode: jsonMode
                )
            }
        } catch {
            return errorResult(command: resolvedCommandName, error: error, jsonMode: jsonMode)
        }
    }

    // MARK: - Global Option Parsing

    public struct GlobalParseResult: Sendable {
        public let jsonMode: Bool
        public let storeURL: URL?
        public let showHelp: Bool
        public let showVersion: Bool
        public let remaining: [String]
    }

    public func extractGlobalOptions(_ args: [String]) -> GlobalParseResult {
        var jsonMode = false
        var storePath = ProcessInfo.processInfo.environment["DECKEL_STORE_DIR"]
        var showHelp = false
        var showVersion = false
        var remaining: [String] = []
        var stopGlobal = false

        var idx = 0
        while idx < args.count {
            let arg = args[idx]
            if stopGlobal {
                remaining.append(arg)
                idx += 1
                continue
            }
            if arg == "--" {
                stopGlobal = true
                idx += 1
                continue
            }
            if arg == "--json" {
                jsonMode = true
                idx += 1
            } else if arg == "--store", idx + 1 < args.count {
                storePath = args[idx + 1]
                idx += 2
            } else if arg.hasPrefix("--store=") {
                storePath = String(arg.dropFirst("--store=".count))
                idx += 1
            } else if arg == "--help" || arg == "-h" {
                showHelp = true
                idx += 1
            } else if arg == "--version" || arg == "-v" {
                showVersion = true
                idx += 1
            } else {
                remaining.append(arg)
                idx += 1
            }
        }

        let resolvedStoreURL: URL? = storePath.flatMap { raw in
            let trimmed = raw.trimmingCharacters(in: .whitespacesAndNewlines)
            guard !trimmed.isEmpty else { return nil }
            let expanded = (trimmed as NSString).expandingTildeInPath
            return URL(fileURLWithPath: expanded, isDirectory: true)
        }

        return GlobalParseResult(
            jsonMode: jsonMode,
            storeURL: resolvedStoreURL,
            showHelp: showHelp,
            showVersion: showVersion,
            remaining: remaining
        )
    }

    // MARK: - Subcommand Handlers

    private func handleStatus(args: [String], service: DeckelAgentService, jsonMode: Bool) async throws -> CLIExecutionResult {
        let options = try CLIOptions(args, command: "status", values: ["--path", "--max-depth"], flags: ["--cwd", "--fail-on-conflicts"])
        let failOnConflicts = options.has("--fail-on-conflicts")
        let payload = try await service.status(
            paths: options.paths,
            useCurrentDirectory: options.has("--cwd"),
            maxDepth: options.number("--max-depth", in: 0...Int.max) ?? 4
        )
        let exitCode: DeckelExitCode = (failOnConflicts && !payload.conflicts.isEmpty) ? .findingsDetected : .success

        if jsonMode {
            return encodeEnvelope(command: "status", exitCode: exitCode, data: payload)
        }

        var lines: [String] = []
        lines.append("Deckel Status (\(payload.summary.repoCount) repos, \(payload.summary.worktreeCount) worktrees, \(payload.summary.totalDirtyFiles) dirty files, \(payload.summary.conflictCount) conflicts, \(payload.summary.activeAgentCount) agents, \(payload.summary.listeningPortCount) ports)")
        for ws in payload.workspaces {
            lines.append("Workspace: \(ws.name) (\(ws.worktreeCount) worktrees)")
            for wt in ws.worktrees {
                let agentSuffix = wt.detectedAgent.map { " [\($0)]" } ?? ""
                let conflictSuffix = wt.conflictSeverity == "none" ? "" : " [!\(wt.conflictSeverity)]"
                lines.append("  - \(wt.displayBranch) [\(wt.dirtyCount) dirty]\(agentSuffix)\(conflictSuffix) \(wt.rootPath)")
            }
        }
        if !payload.conflicts.isEmpty {
            lines.append("Conflict Radar (\(payload.conflicts.count)):")
            for c in payload.conflicts {
                lines.append("  [\(c.severityLabel)] \(c.repoName): \(c.worktreeABranch) <> \(c.worktreeBBranch): \(c.paths.joined(separator: ", "))")
            }
        }
        return CLIExecutionResult(exitCode: exitCode, stdout: lines.joined(separator: "\n") + "\n")
    }

    private func handleWorktrees(args: [String], service: DeckelAgentService, jsonMode: Bool) async throws -> CLIExecutionResult {
        let options = try CLIOptions(args, command: "worktrees", values: ["--path", "--max-depth"], flags: ["--cwd", "--dirty-only"])
        let payload = try await service.worktrees(
            paths: options.paths,
            useCurrentDirectory: options.has("--cwd"),
            dirtyOnly: options.has("--dirty-only"),
            maxDepth: options.number("--max-depth", in: 0...Int.max) ?? 4
        )

        if jsonMode {
            return encodeEnvelope(command: "worktrees", exitCode: .success, data: payload)
        }

        if payload.worktrees.isEmpty {
            return CLIExecutionResult(exitCode: .success, stdout: "No matching worktrees found.\n")
        }
        var lines: [String] = []
        for wt in payload.worktrees {
            let mainTag = wt.isMain ? "main" : "linked"
            lines.append("\(wt.repoName)\t\(wt.displayBranch)\t\(mainTag)\t\(wt.dirtyCount) dirty\t\(wt.conflictSeverity)\t\(wt.rootPath)")
        }
        return CLIExecutionResult(exitCode: .success, stdout: lines.joined(separator: "\n") + "\n")
    }

    private func handleConflicts(args: [String], service: DeckelAgentService, jsonMode: Bool) async throws -> CLIExecutionResult {
        let options = try CLIOptions(args, command: "conflicts", values: ["--path", "--severity", "--max-depth"], flags: ["--cwd"])
        let severity = options.value("--severity")?.lowercased() ?? "all"
        guard severity == "all" || severity == "merge" else {
            throw DeckelAgentError.invalidArguments("Invalid --severity value '\(severity)'. Expected 'all' or 'merge'.")
        }
        let payload = try await service.conflicts(
            paths: options.paths,
            useCurrentDirectory: options.has("--cwd"),
            mergeOnly: severity == "merge",
            maxDepth: options.number("--max-depth", in: 0...Int.max) ?? 4
        )
        let exitCode: DeckelExitCode = payload.conflicts.isEmpty ? .success : .findingsDetected

        if jsonMode {
            return encodeEnvelope(command: "conflicts", exitCode: exitCode, data: payload)
        }

        if payload.conflicts.isEmpty {
            return CLIExecutionResult(exitCode: .success, stdout: "No cross-worktree conflicts detected.\n")
        }
        var lines: [String] = ["Detected \(payload.count) conflict(s) (\(payload.mergeConflictCount) merge conflict, \(payload.overlapCount) overlap):"]
        for c in payload.conflicts {
            lines.append("  [\(c.severityLabel)] \(c.repoName): \(c.worktreeABranch) <> \(c.worktreeBBranch)")
            for p in c.paths {
                lines.append("    - \(p)")
            }
        }
        return CLIExecutionResult(exitCode: exitCode, stdout: lines.joined(separator: "\n") + "\n")
    }

    private func handleLanded(args: [String], service: DeckelAgentService, jsonMode: Bool) async throws -> CLIExecutionResult {
        let options = try CLIOptions(
            args, command: "landed", values: ["--path", "--into", "--source", "--since-days", "--timeout", "--limit"], flags: ["--all"]
        )
        let limit = try options.number("--limit", in: 1...Int.max) ?? 50
        let report = try await service.landed(
            path: options.singlePath(),
            options: LandedOptions(
                target: options.value("--into"),
                sources: options.all("--source"),
                sinceDays: options.number("--since-days", in: 1...3650) ?? 30,
                timeLimitSeconds: Double(options.number("--timeout", in: 1...3600) ?? 60)
            )
        )
        if jsonMode {
            return encodeEnvelope(command: "landed", exitCode: report.exitCode, data: LandedPayload(report: report, limit: limit))
        }
        return CLIExecutionResult(exitCode: report.exitCode, stdout: report.text(showAll: options.has("--all"), limit: limit))
    }

    private func checkpointCommandName(args: [String]) -> String {
        switch args.first {
        case "create": return "checkpoint.create"
        case "list": return "checkpoint.list"
        case "restore": return "checkpoint.restore"
        case "delete": return "checkpoint.delete"
        case "prune": return "checkpoint.prune"
        default: return "checkpoint.create"
        }
    }

    private func handleCheckpoint(args: [String], service: DeckelAgentService, jsonMode: Bool) async throws -> CLIExecutionResult {
        switch args.first {
        case "create":
            return try await handleCheckpointCreate(args: Array(args.dropFirst()), service: service, jsonMode: jsonMode)
        case "list":
            return try await handleCheckpointList(args: Array(args.dropFirst()), service: service, jsonMode: jsonMode)
        case "restore":
            return try await handleCheckpointRestore(args: Array(args.dropFirst()), service: service, jsonMode: jsonMode)
        case "delete", "prune":
            return try await handleCheckpointRemoval(args: args, service: service, jsonMode: jsonMode)
        default:
            // Backwards-compatible shorthand: `deckel checkpoint [path] [--label ...] [--trigger ...]`
            return try await handleCheckpointCreate(args: args, service: service, jsonMode: jsonMode)
        }
    }

    private func handleCheckpointCreate(args: [String], service: DeckelAgentService, jsonMode: Bool) async throws -> CLIExecutionResult {
        let options = try CLIOptions(
            args, command: "checkpoint create", values: ["--label", "--trigger", "--path"], flags: ["--pin", "--no-ignored"]
        )
        let triggerName = options.value("--trigger") ?? CheckpointTrigger.hook.rawValue
        guard let trigger = CheckpointTrigger(rawValue: triggerName), !["preRestore", "preRevert"].contains(triggerName) else {
            throw DeckelAgentError.invalidArguments("Invalid --trigger '\(triggerName)'. Expected manual, hook, quiet, or preGate.")
        }
        let payload = try await service.createCheckpoint(
            path: options.singlePath(),
            label: options.value("--label"),
            trigger: trigger,
            pin: options.has("--pin"),
            includeIgnored: !options.has("--no-ignored")
        )

        if jsonMode {
            return encodeEnvelope(command: "checkpoint.create", exitCode: .success, data: payload)
        }

        let cp = payload.checkpoint
        return CLIExecutionResult(
            exitCode: .success,
            stdout: "deckel: sealed checkpoint \(cp.shortTree) (\(cp.deckelRef)) for \(cp.branchName) [\(cp.changedFileCount) files]\n"
        )
    }

    private func handleCheckpointList(args: [String], service: DeckelAgentService, jsonMode: Bool) async throws -> CLIExecutionResult {
        let options = try CLIOptions(args, command: "checkpoint list", values: ["--path", "--limit"], flags: ["--all", "--no-safety"])
        let payload = try await service.listCheckpoints(
            path: options.has("--all") ? nil : options.singlePath(),
            limit: options.number("--limit", in: 1...Int.max) ?? 50,
            includeSafety: !options.has("--no-safety")
        )

        if jsonMode {
            return encodeEnvelope(command: "checkpoint.list", exitCode: .success, data: payload)
        }

        if payload.checkpoints.isEmpty {
            return CLIExecutionResult(exitCode: .success, stdout: "No checkpoints found.\n")
        }
        var lines: [String] = []
        for cp in payload.checkpoints {
            let pinTag = cp.isPinned ? " [pinned]" : ""
            lines.append("\(cp.id.prefix(8))\t\(cp.shortTree)\t\(cp.branchName)\t\(cp.trigger)\t\(cp.label)\(pinTag)")
        }
        return CLIExecutionResult(exitCode: .success, stdout: lines.joined(separator: "\n") + "\n")
    }

    private func handleCheckpointRestore(args: [String], service: DeckelAgentService, jsonMode: Bool) async throws -> CLIExecutionResult {
        let options = try CLIOptions(
            args,
            command: "checkpoint restore",
            values: ["--id", "--path", "--file", "--paths"],
            flags: ["--dry-run", "--restore-ignored", "--trash"]
        )
        var positionals = options.positionals
        let identifier = options.value("--id") ?? (positionals.isEmpty ? nil : positionals.removeFirst())
        guard let checkpointID = identifier, !checkpointID.isEmpty else {
            throw DeckelAgentError.invalidArguments("Missing checkpoint identifier. Usage: deckel checkpoint restore <id|ref|latest> [path] [--dry-run]")
        }
        let dryRun = options.has("--dry-run")
        // Empty names are kept, so that the service refuses them instead of restoring everything.
        let relativePaths = options.all("--file") + options.all("--paths").flatMap {
            $0.split(separator: ",", omittingEmptySubsequences: false).map(String.init)
        }

        let payload = try await service.restoreCheckpoint(
            path: options.singlePath(among: positionals),
            identifier: checkpointID,
            dryRun: dryRun,
            relativePaths: relativePaths.isEmpty ? nil : relativePaths,
            restoreIgnored: options.has("--restore-ignored"),
            useTrash: options.has("--trash")
        )
        // Something else wrote to the files while the restore was running.
        let exitCode: DeckelExitCode = payload.verified == false ? .findingsDetected : .success

        if jsonMode {
            return encodeEnvelope(command: "checkpoint.restore", exitCode: exitCode, data: payload)
        }

        if dryRun {
            let changes = payload.changes ?? []
            var lines = ["Dry-run restore preview for '\(payload.targetCheckpoint.label)' (\(payload.targetCheckpoint.shortTree)): \(changes.count) change(s)"]
            for c in changes {
                lines.append("  [\(c.kind.uppercased())] \(c.path)")
            }
            lines += payload.notes ?? []
            return CLIExecutionResult(exitCode: .success, stdout: lines.joined(separator: "\n") + "\n")
        }

        let restoredCount = payload.restoredPaths?.count ?? 0
        let quarantinedCount = payload.quarantinedPaths?.count ?? 0
        let safetyID = payload.safetyCheckpoint.map { String($0.id.prefix(8)) } ?? "none"
        var lines = [
            "Restored \(restoredCount) file(s), quarantined \(quarantinedCount) file(s) from \(payload.targetCheckpoint.shortTree). Pre-restore safety checkpoint: \(safetyID).",
        ]
        if payload.stagingRestored == true { lines.append("The staging area is back as well.") }
        lines += payload.notes ?? []
        if payload.verified == false {
            lines.append("Warning: some files do not match the checkpoint. Something else changed them during the restore.")
        }
        return CLIExecutionResult(exitCode: exitCode, stdout: lines.joined(separator: "\n") + "\n")
    }

    private func handleCheckpointRemoval(args: [String], service: DeckelAgentService, jsonMode: Bool) async throws -> CLIExecutionResult {
        let payload: CheckpointDeletePayload
        let isPrune = args.first == "prune"
        if isPrune {
            let options = try CLIOptions(Array(args.dropFirst()), command: "checkpoint prune", values: ["--keep", "--path"], flags: ["--confirm"])
            guard let keep = try options.number("--keep", in: 0...Int.max) else {
                throw DeckelAgentError.invalidArguments("Missing --keep. Usage: deckel checkpoint prune [path] --keep <n> [--confirm]")
            }
            payload = try await service.pruneCheckpoints(path: options.singlePath(), keep: keep, confirm: options.has("--confirm"))
        } else {
            let options = try CLIOptions(Array(args.dropFirst()), command: "checkpoint delete", values: ["--id", "--path"], flags: ["--confirm"])
            var positionals = options.positionals
            guard let identifier = options.value("--id") ?? (positionals.isEmpty ? nil : positionals.removeFirst()), !identifier.isEmpty else {
                throw DeckelAgentError.invalidArguments("Missing checkpoint identifier. Usage: deckel checkpoint delete <id> [path] --confirm")
            }
            payload = try await service.deleteCheckpoint(
                path: options.singlePath(among: positionals), identifier: identifier, confirm: options.has("--confirm")
            )
        }
        if jsonMode {
            return encodeEnvelope(command: isPrune ? "checkpoint.prune" : "checkpoint.delete", exitCode: .success, data: payload)
        }
        var lines = [payload.deleted
            ? "Deleted \(payload.count) checkpoint(s)."
            : "Would delete \(payload.count) checkpoint(s). Add --confirm to go ahead."]
        for cp in payload.checkpoints { lines.append("  \(cp.id.prefix(8))\t\(cp.shortTree)\t\(cp.trigger)\t\(cp.label)") }
        return CLIExecutionResult(exitCode: .success, stdout: lines.joined(separator: "\n") + "\n")
    }

    private func handleGates(args: [String], service: DeckelAgentService, jsonMode: Bool) async throws -> CLIExecutionResult {
        var remaining = args
        var listOnly = false
        if remaining.first == "list" {
            listOnly = true
            remaining = Array(remaining.dropFirst())
        } else if remaining.first == "run" {
            remaining = Array(remaining.dropFirst())
        }

        let options = try CLIOptions(
            remaining, command: "gates", values: ["--path", "--gate", "--command", "--timeout"], flags: ["--list", "--all"]
        )
        listOnly = listOnly || options.has("--list")
        let targetPath = try options.singlePath()
        let gateFilter = options.has("--all") ? nil : options.value("--gate")
        let adHocCommand = options.value("--command")
        let timeoutSeconds = try options.number("--timeout", in: 1...86_400) ?? 300
        for (flag, value) in [("--gate", gateFilter), ("--command", adHocCommand)]
        where value?.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty == true {
            throw DeckelAgentError.invalidArguments("\(flag) needs a value.")
        }

        let payload: GatesPayload
        let exitCode: DeckelExitCode
        if listOnly {
            payload = try await service.listGates(path: targetPath)
            exitCode = .success
        } else {
            payload = try await service.runGates(
                path: targetPath,
                gateFilter: gateFilter,
                adHocCommand: adHocCommand,
                timeoutSeconds: timeoutSeconds
            )
            exitCode = payload.allPassed ? .success : .findingsDetected
        }

        if jsonMode {
            return encodeEnvelope(command: "gates", exitCode: exitCode, data: payload)
        }

        var lines: [String] = []
        if listOnly {
            lines.append("Configured gates for \(payload.worktreePath) (\(payload.branch)):")
            for spec in payload.configuredGates {
                lines.append("  - \(spec.name): \(spec.commandSummary) (timeout \(spec.timeoutSeconds)s)")
            }
        } else {
            lines.append("Gate results for \(payload.worktreePath) (\(payload.branch)): \(payload.passedCount) passed, \(payload.failedCount) failed")
            for run in payload.runs {
                let codeStr = run.exitCode.map { "exit \($0)" } ?? "n/a"
                lines.append("  [\(run.status.uppercased())] \(run.gateName) (\(codeStr), \(String(format: "%.2fs", run.durationSeconds)))")
            }
        }
        return CLIExecutionResult(exitCode: exitCode, stdout: lines.joined(separator: "\n") + "\n")
    }

    private func handleAgents(args: [String], service: DeckelAgentService, jsonMode: Bool) async throws -> CLIExecutionResult {
        let options = try CLIOptions(args, command: "agents", values: ["--path"])
        let payload = try await service.agents(paths: options.paths)
        if jsonMode {
            return encodeEnvelope(command: "agents", exitCode: .success, data: payload)
        }

        if payload.agents.isEmpty {
            return CLIExecutionResult(exitCode: .success, stdout: "No active coding agent processes detected.\n")
        }
        var lines: [String] = []
        for proc in payload.agents {
            let ws = proc.workspaceName ?? "unassigned"
            lines.append("PID \(proc.pid)\t\(proc.toolLabel)\t\(ws)\t\(String(format: "%.1f%%", proc.cpuPercent)) CPU\t\(String(format: "%.0fMB", proc.rssMegabytes))")
        }
        return CLIExecutionResult(exitCode: .success, stdout: lines.joined(separator: "\n") + "\n")
    }

    private func handlePorts(args: [String], service: DeckelAgentService, jsonMode: Bool) async throws -> CLIExecutionResult {
        let options = try CLIOptions(args, command: "ports", values: ["--path", "--port"])
        let payload = try await service.ports(
            paths: options.paths,
            portFilter: options.number("--port", in: 1...65_535).map { UInt16($0) }
        )
        if jsonMode {
            return encodeEnvelope(command: "ports", exitCode: .success, data: payload)
        }

        if payload.listeners.isEmpty {
            return CLIExecutionResult(exitCode: .success, stdout: "No active TCP listeners detected.\n")
        }
        var lines: [String] = []
        for item in payload.listeners {
            let ws = item.workspaceName ?? "unassigned"
            lines.append(":\(item.port)\tPID \(item.pid)\t\(item.toolLabel)\t\(ws)")
        }
        return CLIExecutionResult(exitCode: .success, stdout: lines.joined(separator: "\n") + "\n")
    }

    private func handleKill(args: [String], service: DeckelAgentService, jsonMode: Bool) async throws -> CLIExecutionResult {
        let options = try CLIOptions(args, command: "kill", values: ["--pid"], flags: ["--confirm", "--force", "--dry-run", "--no-verify"])
        let given = options.all("--pid") + options.positionals
        guard given.count == 1 else {
            throw DeckelAgentError.invalidArguments(given.isEmpty
                ? "Missing PID. Usage: deckel kill <pid> --confirm [--force] [--dry-run]"
                : "Expected one PID, got \(given.count): \(given.joined(separator: " "))")
        }
        guard let targetPID = Int32(given[0]) else {
            throw DeckelAgentError.invalidArguments("Invalid PID: \(given[0])")
        }
        let dryRun = options.has("--dry-run")

        let payload = try await service.stopProcess(
            pid: targetPID,
            confirm: options.has("--confirm"),
            force: options.has("--force"),
            dryRun: dryRun,
            verify: !options.has("--no-verify")
        )

        // `deckel kill <pid> --confirm && start-server` must not go on while the port is taken.
        let busyPorts = payload.portsStillInUse ?? []
        let exitCode: DeckelExitCode = payload.processExited == false || !busyPorts.isEmpty ? .findingsDetected : .success
        if jsonMode {
            return encodeEnvelope(command: "kill", exitCode: exitCode, data: payload)
        }

        if dryRun {
            let prot = payload.process.isProtected ? "PROTECTED (\(payload.process.protectedReason ?? "blocked"))" : "stoppable"
            return CLIExecutionResult(
                exitCode: .success,
                stdout: "Dry-run: PID \(payload.pid) (\(payload.process.toolLabel)) is \(prot). Signal would be \(payload.signal).\n"
            )
        }

        let exitedStr = payload.processExited.map { $0 ? "exited" : "still running" } ?? "signaled"
        let ports = busyPorts.isEmpty ? "" : " Still in use: \(busyPorts.map { ":\($0)" }.joined(separator: ", "))."
        return CLIExecutionResult(
            exitCode: exitCode,
            stdout: "Sent \(payload.signal) to PID \(payload.pid) (\(payload.process.toolLabel)): \(exitedStr).\(ports)\n"
        )
    }

    private func handleInstallCLI(args: [String], jsonMode: Bool) throws -> CLIExecutionResult {
        let options = try CLIOptions(args, command: "install-cli", values: ["--dir"], flags: ["--copy-mcp"])
        guard options.positionals.isEmpty else {
            throw DeckelAgentError.invalidArguments("Unexpected argument for install-cli: \(options.positionals[0])")
        }

        let payload = try DeckelCLIInstaller.installCLI(
            preferredDirectory: options.value("--dir"),
            currentExecutable: currentExecutablePath,
            copyMCPToClipboard: options.has("--copy-mcp")
        )

        if jsonMode {
            return encodeEnvelope(command: "install-cli", exitCode: .success, data: payload)
        }

        var lines = [
            "Installed deckel CLI symlink: \(payload.symlinkPath) -> \(payload.sourceBinary)",
            "MCP server snippet: \(DeckelCLIInstaller.mcpServerSnippetString(cliPath: payload.sourceBinary))",
            "Bundled agent skill: \(payload.skillPath)",
        ]
        if payload.copiedMCPConfig {
            lines.append("Copied MCP snippet to clipboard.")
        }
        if !payload.inPATH {
            let dirPath = (payload.symlinkPath as NSString).deletingLastPathComponent
            lines.append("Note: add \(dirPath) to your PATH to invoke 'deckel' directly.")
        }
        return CLIExecutionResult(exitCode: .success, stdout: lines.joined(separator: "\n") + "\n")
    }

    // MARK: - Formatting Helpers

    private func encodeEnvelope<T: Codable & Sendable>(
        command: String,
        exitCode: DeckelExitCode,
        data: T
    ) -> CLIExecutionResult {
        let envelope = CLIEnvelope(command: command, exitCode: exitCode, data: data)
        do {
            let text = try DeckelJSONCoding.encodePrettyString(envelope)
            return CLIExecutionResult(exitCode: exitCode, stdout: text + "\n")
        } catch {
            return errorResult(command: command, error: error, jsonMode: true)
        }
    }

    private func errorResult(command: String, error: Error, jsonMode: Bool) -> CLIExecutionResult {
        let mapped = DeckelErrorMapper.map(error)
        if jsonMode {
            let errEnvelope = CLIErrorEnvelope(
                command: command,
                exitCode: .error,
                code: mapped.code,
                message: mapped.message
            )
            let jsonOut = (try? DeckelJSONCoding.encodePrettyString(errEnvelope)) ?? "{\"ok\":false,\"exitCode\":1}"
            return CLIExecutionResult(
                exitCode: .error,
                stdout: jsonOut + "\n",
                stderr: "deckel error [\(mapped.code)]: \(mapped.message)\n"
            )
        }
        return CLIExecutionResult(
            exitCode: .error,
            stdout: "",
            stderr: "deckel error: \(mapped.message)\n"
        )
    }

    private func helpResult(jsonMode: Bool) -> CLIExecutionResult {
        if jsonMode {
            let cliPath = DeckelCLIInstaller.resolvedSourceBinary(currentExecutable: currentExecutablePath)
            let schema = DeckelToolCatalog.fullSchema(cliBinaryPath: cliPath)
            let text = (try? DeckelJSONCoding.encodePrettyString(schema)) ?? "{}"
            return CLIExecutionResult(exitCode: .success, stdout: text + "\n")
        }

        let usage = """
        deckel \(DeckelAgentVersion.cliVersion) (Oovra Developer Tools CLI & MCP Server)

        Usage:
          deckel [--json] [--store <dir>] <command> [options]

        Commands:
          status [path...] [--cwd] [--fail-on-conflicts]   Scan repos, worktrees, conflicts, agents, ports
          worktrees [path...] [--dirty-only]               List discovered Git worktrees
          conflicts [path...] [--severity all|merge]       Detect cross-worktree overlaps & merge conflicts (exit 2 if found)
          landed [path] [--into <branch>] [--source <name>] [--timeout <s>] [--all]
                                                           Check that all finished work is in a branch (exit 2 if not)
          checkpoint create [path] [--label "..."] [--pin] Seal private-index Git snapshot including untracked files
          checkpoint list [path] [--all] [--limit <n>]     List existing Deckel checkpoints
          checkpoint restore <id|ref|latest> [path] [--dry-run] [--file <p>]
                                                           Restore a checkpoint safely (seals safety backup first)
          checkpoint delete <id> [path] --confirm          Permanently delete one checkpoint
          checkpoint prune [path] --keep <n> [--confirm]   Delete all but the newest <n> unpinned checkpoints
          gates [run|list] [path] [--gate <name>] [--command <cmd>]
                                                           Run isolated verification gates (exit 2 if any fail)
          agents [path...]                                 List running AI coding agents
          ports [path...] [--port <num>]                   List local listening TCP ports
          kill <pid> --confirm [--force] [--dry-run]       Stop a verified non-protected process
          schema                                           Print JSON tool definitions & CLI capabilities
          install-cli [--dir <dir>] [--copy-mcp]           Symlink deckel into PATH and print MCP config
          mcp                                              Run native stdio JSON-RPC 2.0 MCP server

        Exit Codes:
          0  Success
          1  Error
          2  Conflicts detected, work that did not land, verification gate failed, files changed
             during a restore, or a stopped process or its port is still there after 3 seconds
          3  landed only: nothing is known to be missing, but the result is not certain
        """
        return CLIExecutionResult(exitCode: .success, stdout: usage + "\n")
    }
}

// MARK: - Option Parsing

/// Splits the arguments of one command into options and positional arguments. Anything it does not know,
/// and any value it cannot read, is an error.
struct CLIOptions {
    let positionals: [String]
    private let command: String
    private var values: [String: [String]] = [:]
    private var flags: Set<String> = []

    init(_ arguments: [String], command: String, values valueOptions: Set<String> = [], flags flagOptions: Set<String> = []) throws {
        self.command = command
        var positionals: [String] = []
        var rest = arguments[...]
        while let argument = rest.popFirst() {
            if flagOptions.contains(argument) {
                flags.insert(argument)
            } else if valueOptions.contains(argument) {
                guard let value = rest.popFirst() else {
                    throw DeckelAgentError.invalidArguments("\(argument) needs a value.")
                }
                values[argument, default: []].append(value)
            } else if let equals = argument.firstIndex(of: "="), valueOptions.contains(String(argument[..<equals])) {
                values[String(argument[..<equals]), default: []].append(String(argument[argument.index(after: equals)...]))
            } else if argument.hasPrefix("-"), argument.count > 1 {
                throw DeckelAgentError.invalidArguments("Unknown option for \(command): \(argument)")
            } else {
                positionals.append(argument)
            }
        }
        self.positionals = positionals
    }

    func has(_ flag: String) -> Bool { flags.contains(flag) }
    func all(_ option: String) -> [String] { values[option] ?? [] }
    func value(_ option: String) -> String? { values[option]?.last }

    func number(_ option: String, in range: ClosedRange<Int>) throws -> Int? {
        guard let raw = value(option) else { return nil }
        guard let number = Int(raw), range.contains(number) else {
            let limits = range.upperBound == .max ? "of at least \(range.lowerBound)" : "from \(range.lowerBound) to \(range.upperBound)"
            throw DeckelAgentError.invalidArguments("\(option) must be a whole number \(limits), not '\(raw)'.")
        }
        return number
    }

    /// Folders to scan, nil when none were named.
    var paths: [String]? {
        let paths = all("--path") + positionals
        return paths.isEmpty ? nil : paths
    }

    /// The one repository a command works on. Falls back to the current folder.
    func singlePath(among positionals: [String]? = nil) throws -> String {
        let paths = all("--path") + (positionals ?? self.positionals)
        guard paths.count <= 1 else {
            throw DeckelAgentError.invalidArguments("Unexpected argument for \(command): \(paths[1])")
        }
        guard let path = paths.first else { return FileManager.default.currentDirectoryPath }
        guard !path.isEmpty else { throw DeckelAgentError.invalidArguments("The path is empty.") }
        return path
    }
}
