import CheckpointKit
import CommandRunner
import CryptoKit
import Darwin
import Foundation
import LocalStore
import DeckelModel

public actor GateRunnerService {
    private let runner: CommandRunner
    private let checkpointService: CheckpointService
    private let store: LocalStore

    private var activeHandles: [UUID: ActiveProcessHandle] = [:]

    public init(
        runner: CommandRunner = .shared,
        checkpointService: CheckpointService,
        store: LocalStore
    ) {
        self.runner = runner
        self.checkpointService = checkpointService
        self.store = store
    }

    // MARK: - Preset Auto-Detection

    public func suggestedGates(for worktree: Worktree) async -> [GateSpec] {
        let saved = (try? await store.listGateSpecs(workspacePath: worktree.commonDir)) ?? []

        let fm = FileManager.default
        let root = worktree.rootURL
        var detected: [GateSpec] = []

        /// The id comes from what the gate is, so results can be matched to it later and
        /// `deckel gates --gate <id>` finds it in the next call.
        func suggestion(
            workspacePath: String, name: String, executable: String, arguments: [String], timeoutSeconds: Int, preset: GatePreset
        ) -> GateSpec {
            let digest = Array(SHA256.hash(data: Data("\(workspacePath)\0\(preset.rawValue)\0\(name)".utf8)))
            let id = digest.withUnsafeBytes { UUID(uuid: $0.loadUnaligned(as: uuid_t.self)) }
            return GateSpec(
                id: id, workspacePath: workspacePath, name: name, executable: executable, arguments: arguments,
                relativeCWD: ".", timeoutSeconds: timeoutSeconds, preset: preset, isTrusted: true
            )
        }

        if fm.fileExists(atPath: root.appendingPathComponent("Package.swift").path) {
            detected.append(suggestion(
                workspacePath: worktree.commonDir,
                name: "Swift Test",
                executable: "swift",
                arguments: ["test"],
                timeoutSeconds: 300,
                preset: .swiftTest
            ))
        }

        if let items = try? fm.contentsOfDirectory(atPath: root.path) {
            if let xcproj = items.first(where: { $0.hasSuffix(".xcodeproj") }) {
                let scheme = String(xcproj.dropLast(".xcodeproj".count))
                detected.append(suggestion(
                    workspacePath: worktree.commonDir,
                    name: "Xcode Build (\(scheme))",
                    executable: "xcodebuild",
                    arguments: ["-project", xcproj, "-scheme", scheme, "build"],
                        timeoutSeconds: 600,
                    preset: .xcodebuild
                ))
            }
        }

        let manifest = fm.contents(atPath: root.appendingPathComponent("package.json").path)
            .flatMap { try? JSONSerialization.jsonObject(with: $0) } as? [String: Any]
        if (manifest?["scripts"] as? [String: Any])?["build"] != nil {
            detected.append(suggestion(
                workspacePath: worktree.commonDir,
                name: "npm Build",
                executable: "npm",
                arguments: ["run", "build"],
                timeoutSeconds: 300,
                preset: .npmBuild
            ))
        }

        // The user's own gates come first and do not hide the ones found in the project.
        detected.removeAll { found in
            saved.contains { $0.executable == found.executable && $0.arguments == found.arguments && $0.relativeCWD == found.relativeCWD }
        }
        if saved.isEmpty, detected.isEmpty {
            detected.append(suggestion(
                workspacePath: worktree.commonDir,
                name: "Git Status Check",
                executable: "git",
                arguments: ["status", "--short"],
                timeoutSeconds: 30,
                preset: .custom
            ))
        }

        return saved + detected
    }

    public func savedGateIDs(for worktree: Worktree) async -> Set<UUID> {
        Set(((try? await store.listGateSpecs(workspacePath: worktree.commonDir)) ?? []).map(\.id))
    }

    public func saveGateSpec(_ spec: GateSpec) async throws {
        try await store.saveGateSpec(spec)
    }

    public func deleteGateSpec(id: UUID) async throws {
        try await store.deleteGateSpec(id: id)
    }

    public func listGateRuns(worktreeID: String) async throws -> [GateRun] {
        try await store.listGateRuns(worktreeID: worktreeID)
    }

    // MARK: - Isolated Pinned Execution

    /// Executes a `GateSpec` against a pinned `Checkpoint` (or freshly sealed snapshot) inside
    /// a disposable temporary folder so the live workspace is never mutated and results bind to an exact tree OID.
    public func runGate(
        spec: GateSpec,
        worktree: Worktree,
        pinnedCheckpoint: Checkpoint? = nil,
        runID: UUID = UUID(),
        onOutput: (@Sendable (String) -> Void)? = nil
    ) async throws -> GateRun {
        // Registered first, so the run can be cancelled while its folder is still being prepared.
        let handle = ActiveProcessHandle()
        activeHandles[runID] = handle
        defer { activeHandles.removeValue(forKey: runID) }

        let checkpoint: Checkpoint
        if let pinnedCheckpoint {
            checkpoint = pinnedCheckpoint
        } else {
            checkpoint = try await checkpointService.capture(
                worktree: worktree,
                trigger: .preGate,
                label: "Pinned tree for \(spec.name)",
                ignoredPatterns: [],
                isPinned: false
            )
        }

        let fm = FileManager.default
        let logURL = await store.logsDirectoryURL.appendingPathComponent("gate-\(runID.uuidString).log")
        let scratchRoot = fm.temporaryDirectory.appendingPathComponent("deckel-gate-\(runID.uuidString)", isDirectory: true)
        let materializedDir = scratchRoot.appendingPathComponent("tree", isDirectory: true)
        let isolatedTmp = scratchRoot.appendingPathComponent("tmp", isDirectory: true)

        try fm.createDirectory(at: isolatedTmp, withIntermediateDirectories: true)
        defer { try? fm.removeItem(at: scratchRoot) }

        var run = GateRun(
            id: runID,
            gateID: spec.id,
            gateName: spec.name,
            worktreeID: worktree.id,
            checkpointID: checkpoint.id,
            pinnedTreeOID: checkpoint.treeOID,
            status: .running,
            startedAt: Date(),
            logPath: logURL.path,
            logExcerpt: "",
            commandSummary: spec.commandSummary
        )
        try await store.saveGateRun(run)

        // Materialize exact pinned tree into disposable workspace
        try await checkpointService.materializeTree(
            worktree: worktree,
            treeOID: checkpoint.treeOID,
            into: materializedDir
        )
        try await addDependencies(from: worktree, treeOID: checkpoint.treeOID, to: materializedDir)
        try await makeDisposableRepository(at: materializedDir, checkpoint: checkpoint, worktree: worktree)

        let workingDir: URL
        if spec.relativeCWD.isEmpty || spec.relativeCWD == "." {
            workingDir = materializedDir
        } else {
            workingDir = materializedDir.appendingPathComponent(spec.relativeCWD, isDirectory: true)
        }

        guard fm.fileExists(atPath: workingDir.path) else {
            run.status = .blocked
            run.finishedAt = Date()
            run.logExcerpt = "Working directory '\(spec.relativeCWD)' does not exist in pinned tree \(checkpoint.shortTree)."
            try? run.logExcerpt.write(to: logURL, atomically: true, encoding: .utf8)
            try await store.saveGateRun(run)
            return run
        }

        // Add isolated build paths for swift/xcodebuild presets so caches never collide
        var effectiveArgs = spec.arguments
        if spec.preset == .swiftTest && !effectiveArgs.contains("--scratch-path") {
            let buildPath = scratchRoot.appendingPathComponent("swift-build").path
            effectiveArgs.append(contentsOf: ["--scratch-path", buildPath])
        } else if spec.preset == .xcodebuild && !effectiveArgs.contains("-derivedDataPath") {
            let ddPath = scratchRoot.appendingPathComponent("DerivedData").path
            effectiveArgs.append(contentsOf: ["-derivedDataPath", ddPath])
        }

        let resolvedExe = ToolResolver.shared.resolveExecutable(spec.executable)
        guard resolvedExe.hasPrefix("/"), fm.isExecutableFile(atPath: resolvedExe) else {
            run.status = .blocked
            run.finishedAt = Date()
            run.logExcerpt = "Executable '\(spec.executable)' was not found in PATH."
            try? run.logExcerpt.write(to: logURL, atomically: true, encoding: .utf8)
            try await store.saveGateRun(run)
            return run
        }

        var env = ProcessInfo.processInfo.environment
        for key in CommandRunner.repositoryEnvironmentKeys { env.removeValue(forKey: key) }
        env["PATH"] = ToolResolver.shared.resolvedPATH()
        env["TMPDIR"] = isolatedTmp.path
        env["GIT_TERMINAL_PROMPT"] = "0"

        let cmdResult: CommandResult
        do {
            cmdResult = try await runner.run(
                executable: resolvedExe,
                arguments: effectiveArgs,
                workingDirectory: workingDir,
                environment: env,
                timeoutSeconds: Double(max(1, spec.timeoutSeconds)),
                maxOutputBytes: 4 * 1024 * 1024,
                handle: handle,
                keepsEndOfOutput: true,
                stopsLeftoverProcesses: true,
                onOutput: onOutput
            )
        } catch {
            run.status = .failed
            run.finishedAt = Date()
            run.durationSeconds = Date().timeIntervalSince(run.startedAt)
            run.logExcerpt = error.localizedDescription
            try? run.logExcerpt.write(to: logURL, atomically: true, encoding: .utf8)
            try await store.saveGateRun(run)
            return run
        }

        let combinedLog = combineLog(stdout: cmdResult.stdoutString, stderr: cmdResult.stderrString)
        try? combinedLog.write(to: logURL, atomically: true, encoding: .utf8)

        run.finishedAt = Date()
        run.durationSeconds = cmdResult.durationSeconds
        run.exitCode = cmdResult.exitCode
        run.signalCode = cmdResult.signalCode
        run.logExcerpt = String(combinedLog.suffix(8000))

        if cmdResult.cancelled {
            run.status = .cancelled
        } else if cmdResult.timedOut {
            run.status = .timedOut
        } else if cmdResult.succeeded {
            run.status = .passed
        } else {
            run.status = .failed
        }

        try await store.saveGateRun(run)
        return run
    }

    // MARK: - Disposable Workspace

    /// Folders that hold installed packages. Git ignores them, but most builds need them.
    private static let dependencyFolders: [String: [String]] = [
        "package.json": ["node_modules"],
        "Podfile": ["Pods"],
        "composer.json": ["vendor"],
        "pyproject.toml": [".venv", "venv"],
        "requirements.txt": [".venv", "venv"],
    ]

    /// Copies installed packages and submodule files next to the pinned files. On APFS these are clones:
    /// quick, without using space, and whatever a gate does to them never reaches the originals.
    private func addDependencies(from worktree: Worktree, treeOID: String, to folder: URL) async throws {
        let listing = try await runner.runGit(["ls-tree", "-r", "-z", treeOID], in: worktree.rootURL, timeoutSeconds: 60)
        guard listing.succeeded else {
            throw DeckelError.commandFailed(executable: "git ls-tree", exitCode: listing.exitCode, stderr: listing.stderrString)
        }
        var wanted: [(path: String, isSubmodule: Bool)] = []
        for entry in listing.stdout.split(separator: 0) {
            let line = String(decoding: entry, as: UTF8.self)
            guard let tab = line.firstIndex(of: "\t") else { continue }
            let path = String(line[line.index(after: tab)...])
            if line.hasPrefix("160000") {
                wanted.append((path, true))
            } else if let names = Self.dependencyFolders[(path as NSString).lastPathComponent] {
                let parent = (path as NSString).deletingLastPathComponent
                wanted += names.map { ((parent as NSString).appendingPathComponent($0), false) }
            }
        }

        let fm = FileManager.default
        for (path, isSubmodule) in wanted {
            let source = worktree.rootPath + "/" + path
            let target = folder.appendingPathComponent(path).path
            var isDirectory: ObjCBool = false
            guard fm.fileExists(atPath: source, isDirectory: &isDirectory), isDirectory.boolValue else { continue }
            // Git leaves an empty folder for a submodule.
            if isSubmodule { rmdir(target) }
            guard !fm.fileExists(atPath: target) else { continue }
            try fm.createDirectory(atPath: (target as NSString).deletingLastPathComponent, withIntermediateDirectories: true)
            if clonefile(source, target, UInt32(CLONE_NOFOLLOW)) != 0 {
                try fm.copyItem(atPath: source, toPath: target)
            }
            // Its .git leads back to the live repository.
            if isSubmodule { try? fm.removeItem(atPath: target + "/.git") }
        }
    }

    /// Gives the disposable folder a repository of its own, because many build scripts ask Git for a version
    /// or a list of files. It reads the real repository's objects and can never write to it.
    private func makeDisposableRepository(at folder: URL, checkpoint: Checkpoint, worktree: Worktree) async throws {
        func git(_ arguments: [String], in directory: URL) async throws -> String {
            let result = try await runner.runGit(arguments, in: directory, timeoutSeconds: 120)
            guard result.succeeded else {
                throw DeckelError.commandFailed(executable: "git \(arguments[0])", exitCode: result.exitCode, stderr: result.stderrString)
            }
            return result.stdoutString.trimmingCharacters(in: .whitespacesAndNewlines)
        }
        let format = try await git(["rev-parse", "--show-object-format"], in: worktree.rootURL)
        _ = try await git(["init", "-q", "--template=", "--object-format=\(format)"], in: folder)
        let info = folder.appendingPathComponent(".git/objects/info", isDirectory: true)
        try FileManager.default.createDirectory(at: info, withIntermediateDirectories: true)
        try Data((worktree.commonDir + "/objects\n").utf8).write(to: info.appendingPathComponent("alternates"))
        if let head = checkpoint.headOID {
            _ = try await git(["update-ref", "--no-deref", "HEAD", head], in: folder)
            _ = try await git(["read-tree", head], in: folder)
        }
    }

    public func cancel(runID: UUID) {
        activeHandles[runID]?.terminateProcessGroup()
    }

    public func evaluateStaleness(runs: [GateRun], worktree: Worktree) async -> [GateRun] {
        guard !runs.isEmpty, let currentTree = try? await checkpointService.currentWorktreeTreeOID(worktree: worktree) else {
            return runs
        }
        return runs.map { run in
            var copy = run
            copy.status = run.effectiveStatus(currentTreeOID: currentTree)
            return copy
        }
    }

    private func combineLog(stdout: String, stderr: String) -> String {
        if stderr.isEmpty { return stdout }
        if stdout.isEmpty { return stderr }
        return stdout + "\n--- stderr ---\n" + stderr
    }
}
