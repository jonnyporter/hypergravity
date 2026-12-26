import CheckpointKit
import CommandRunner
import Darwin
import Foundation
import LocalStore
import DeckelModel

public actor GateRunnerService {
    private let runner: CommandRunner
    private let checkpointService: CheckpointService
    private let store: LocalStore
    private let room: CheckRoom

    private var activeHandles: [UUID: ActiveProcessHandle] = [:]

    /// - Parameters:
    ///   - room: a folder for the locks that keep too many checks from running at once. Everything that uses the same one
    ///     counts together. Without it, only what uses the same store does.
    ///   - isBusy: whether only one should run at a time.
    public init(
        runner: CommandRunner = .shared,
        checkpointService: CheckpointService,
        store: LocalStore,
        room: URL? = nil,
        isBusy: @escaping @Sendable () -> Bool = GateRunnerService.macIsBusy
    ) {
        self.runner = runner
        self.checkpointService = checkpointService
        self.store = store
        self.room = CheckRoom(folder: room ?? store.baseDirectoryURL.appendingPathComponent("Room", isDirectory: true), isBusy: isBusy)
    }

    /// Less than 6 GB of memory left, or more to do than there are cores.
    public static let macIsBusy: @Sendable () -> Bool = {
        var level: Int32 = 100
        var size = MemoryLayout<Int32>.size
        sysctlbyname("kern.memorystatus_level", &level, &size, nil, 0)
        var load = 0.0
        getloadavg(&load, 1)
        let info = ProcessInfo.processInfo
        return Double(info.physicalMemory) * Double(level) / 100 < 6e9 || load > Double(info.activeProcessorCount)
    }

    // MARK: - What can be run

    /// The checks somebody wrote, then the ones the project brings along, those of `folder` first.
    public func suggestedGates(for worktree: Worktree, near folder: String = "") async -> [GateSpec] {
        let saved = (try? await store.listGateSpecs(workspacePath: worktree.commonDir)) ?? []
        // A folder that was made for one piece of work has no packages of its own at first, and gets them from the main folder.
        let mainRoot = worktree.isMain || !worktree.commonDir.hasSuffix("/.git") ? nil : String(worktree.commonDir.dropLast("/.git".count))
        var found = CheckFinder(root: worktree.rootPath, mainRoot: mainRoot, workspacePath: worktree.commonDir).find()

        let places = Set(found.map(\.relativeCWD)).subtracting(["."])
        if !places.isEmpty {
            let input = Data(places.sorted().joined(separator: "\0").utf8)
            let ignored = try? await runner.runGit(["check-ignore", "-z", "--stdin"], in: worktree.rootURL, stdinData: input)
            let names = Set((ignored?.stdout ?? Data()).split(separator: 0).map { String(decoding: $0, as: UTF8.self) })
            found.removeAll { names.contains($0.relativeCWD) }
        }
        if !folder.isEmpty {
            let isNear = { (spec: GateSpec) in spec.relativeCWD == folder || spec.relativeCWD.hasPrefix(folder + "/") }
            found = found.filter(isNear) + found.filter { !isNear($0) }
        }
        // The user's own come first and do not hide the ones found in the project.
        found.removeAll { spec in saved.contains { $0.commandSummary == spec.commandSummary && $0.relativeCWD == spec.relativeCWD } }
        return saved + found.prefix(CheckFinder.most)
    }

    /// A command as somebody would type it. The same command in the same folder is always the same check.
    public static func written(_ command: String, name: String? = nil, folder: String = ".", for worktree: Worktree, timeoutSeconds: Int = 900) -> GateSpec {
        let words = command.trimmingCharacters(in: .whitespacesAndNewlines)
        let first = words.prefix { !$0.isNewline }
        return CheckFinder.spec(
            workspacePath: worktree.commonDir, name: name ?? (first.count > 60 ? first.prefix(59) + "…" : String(first)), executable: "/bin/zsh", arguments: ["-c", words], folder: folder == "." ? "" : folder,
            timeout: timeoutSeconds, preset: .custom
        )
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

    /// What the checks said about exactly this content, with the newest result of each. The mark is the one of `runCheck`.
    public func results(in worktree: Worktree, for tree: String) async throws -> [GateRun] {
        var seen: Set<UUID> = []
        return try await store.listGateRuns(worktreeID: worktree.id, tree: tree).filter { run in
            [.passed, .failed, .timedOut, .blocked].contains(run.status) && seen.insert(run.gateID).inserted
        }
    }

    public func isRunning(_ id: UUID) -> Bool { activeHandles[id] != nil }

    // MARK: - Running

    /// How a check runs that nobody saw before.
    public struct Conditions: Sendable {
        /// Rules for `sandbox-exec`. In them, FOLDER is where the files are, and SCRATCH a place for everything else.
        public var sandbox: String?
        public var environment: [String: String]
        /// Called when there is no room for it yet.
        public var onWait: @Sendable () -> Void
        /// Called when it has its place.
        public var onStart: @Sendable () -> Void

        public init(
            sandbox: String? = nil, environment: [String: String] = [:], onWait: @escaping @Sendable () -> Void = {},
            onStart: @escaping @Sendable () -> Void = {}
        ) {
            (self.sandbox, self.environment, self.onWait, self.onStart) = (sandbox, environment, onWait, onStart)
        }
    }

    /// Runs a check for a saved state, in a folder that is thrown away. The live one is never changed, and the result belongs
    /// to exactly these files. Without a saved state, one is made.
    public func runGate(
        spec: GateSpec,
        worktree: Worktree,
        pinnedCheckpoint: Checkpoint? = nil,
        runID: UUID = UUID(),
        onOutput: (@Sendable (String) -> Void)? = nil
    ) async throws -> GateRun {
        try await registered(runID, spec, worktree) { handle in
            let checkpoint: Checkpoint
            if let pinnedCheckpoint {
                checkpoint = pinnedCheckpoint
            } else {
                checkpoint = try await self.checkpointService.capture(
                    worktree: worktree, trigger: .preGate, label: "Pinned tree for \(spec.name)", ignoredPatterns: [], isPinned: false
                )
            }
            return try await self.run(spec, in: worktree, checkpoint: checkpoint, conditions: Conditions(), id: runID, handle: handle, onOutput: onOutput)
        }
    }

    /// Runs a check for the files as they are, without a trace in the repository. Files that Git was not told about, in the
    /// thousands, are there as well, but not in the mark of the result.
    public func runCheck(
        _ spec: GateSpec, in worktree: Worktree, conditions: Conditions = Conditions(), runID: UUID = UUID(), onOutput: (@Sendable (String) -> Void)? = nil
    ) async throws -> GateRun {
        try await registered(runID, spec, worktree) { handle in
            try await self.run(spec, in: worktree, checkpoint: nil, conditions: conditions, id: runID, handle: handle, onOutput: onOutput)
        }
    }

    public func cancel(runID: UUID) {
        activeHandles[runID]?.terminateProcessGroup()
    }

    /// Registered first, so the run can be cancelled while it waits and while its folder is still being prepared.
    private func registered(
        _ id: UUID, _ spec: GateSpec, _ worktree: Worktree, _ body: (ActiveProcessHandle) async throws -> GateRun
    ) async throws -> GateRun {
        let handle = ActiveProcessHandle()
        activeHandles[id] = handle
        defer { activeHandles.removeValue(forKey: id) }
        do {
            return try await body(handle)
        } catch is CancellationError {
            let run = GateRun(
                id: id, gateID: spec.id, gateName: spec.name, worktreeID: worktree.id, checkpointID: nil, pinnedTreeOID: "", status: .cancelled,
                finishedAt: Date(), logPath: logURL(of: id).path, commandSummary: spec.commandSummary
            )
            try await store.saveGateRun(run)
            return run
        }
    }

    private func logURL(of id: UUID) -> URL { store.logsDirectoryURL.appendingPathComponent("gate-\(id.uuidString).log") }

    private func run(
        _ spec: GateSpec, in worktree: Worktree, checkpoint: Checkpoint?, conditions: Conditions, id: UUID, handle: ActiveProcessHandle,
        onOutput: (@Sendable (String) -> Void)?
    ) async throws -> GateRun {
        let turn = try await room.enter(isOver: { handle.wasCancelled }, onWait: conditions.onWait)
        defer { withExtendedLifetime(turn) {} }
        conditions.onStart()

        let fm = FileManager.default
        let scratch = try Self.scratchFolder(for: worktree, id: id)
        defer { Self.remove(scratch) }
        let temporary = scratch.appendingPathComponent("tmp", isDirectory: true)
        try fm.createDirectory(at: temporary, withIntermediateDirectories: true)

        // The files, once more. Where that is not possible, the check has to run where they are.
        let tree: String, folder: URL, isCopy: Bool
        do {
            let copy = try await checkpointService.makeCopy(of: worktree, in: scratch, treeOID: checkpoint?.treeOID, withoutHeaps: checkpoint == nil)
            (tree, folder, isCopy) = (copy.treeOID, copy.folder, true)
        } catch let problem as NoClones {
            tree = try await checkpointService.currentWorktreeTreeOID(worktree: worktree, withoutHeaps: checkpoint == nil)
            guard checkpoint == nil || checkpoint?.treeOID == tree else { throw problem }
            (folder, isCopy) = (worktree.rootURL, false)
        }

        let logURL = logURL(of: id)
        var run = GateRun(
            id: id, gateID: spec.id, gateName: spec.name, worktreeID: worktree.id, checkpointID: checkpoint?.id, pinnedTreeOID: tree, status: .running,
            startedAt: Date(), logPath: logURL.path, commandSummary: spec.commandSummary
        )
        run.ranInFolder = isCopy ? nil : true
        try await store.saveGateRun(run)
        func ended(_ status: GateStatus, _ log: String) async throws -> GateRun {
            run.status = status
            run.finishedAt = Date()
            run.logExcerpt = String(log.suffix(8000))
            try? log.write(to: logURL, atomically: true, encoding: .utf8)
            try await store.saveGateRun(run)
            for old in try await store.deleteOldGateRuns(like: run) { try? fm.removeItem(atPath: old.logPath) }
            return run
        }

        let place = spec.relativeCWD == "." ? "" : spec.relativeCWD
        let directory = place.isEmpty ? folder : folder.appendingPathComponent(place, isDirectory: true)
        guard fm.fileExists(atPath: directory.path) else {
            run.obstacle = .noFolder
            return try await ended(.blocked, "The folder \(place) is not there.")
        }
        var environment = Self.environment(for: spec, in: directory, temporary: temporary).merging(conditions.environment) { $1 }
        // A program of the project itself, or one that is installed.
        var program = spec.executable.contains("/") && !spec.executable.hasPrefix("/")
            ? directory.appendingPathComponent(spec.executable).path : ToolResolver.shared.resolveExecutable(spec.executable)
        guard program.hasPrefix("/"), fm.isExecutableFile(atPath: program) else {
            run.obstacle = .noProgram
            return try await ended(.blocked, "\(spec.executable) is not installed.")
        }
        let ours = try CheckPrograms.folder(in: scratch, isInSandbox: conditions.sandbox != nil)
        environment["PATH"] = [ours.path, environment["PATH"] ?? ""].joined(separator: ":")
        if !spec.executable.contains("/"), fm.isExecutableFile(atPath: ours.appendingPathComponent(spec.executable).path) {
            program = ours.appendingPathComponent(spec.executable).path
        }

        var command = [program] + spec.arguments
        if !isCopy, spec.preset == .swiftTest, !command.contains("--scratch-path") {
            command += ["--scratch-path", scratch.appendingPathComponent("swift-build").path]
        }
        if let rules = conditions.sandbox {
            command = ["/usr/bin/sandbox-exec", "-p", rules, "-D", "FOLDER=\(folder.path)", "-D", "SCRATCH=\(scratch.path)"] + command
        }
        // People know the folder they work in, not the one that is gone when they read this.
        let names = PathNames(of: folder.path)
        let lines = WholeLines { text in onOutput?(names.shortened(TestResults.plain(text))) }
        let result: CommandResult
        do {
            result = try await runner.run(
                executable: command[0],
                arguments: Array(command.dropFirst()),
                workingDirectory: directory,
                environment: environment,
                timeoutSeconds: Double(max(1, spec.timeoutSeconds)),
                maxOutputBytes: 4 * 1024 * 1024,
                handle: handle,
                keepsEndOfOutput: true,
                stopsLeftoverProcesses: true,
                onOutput: { text in lines.take(text) }
            )
        } catch {
            run.durationSeconds = Date().timeIntervalSince(run.startedAt)
            return try await ended(.failed, error.localizedDescription)
        }
        lines.finish()

        let output = names.shortened(TestResults.plain(result.stdoutString)), errors = names.shortened(TestResults.plain(result.stderrString))
        let log = output.isEmpty || errors.isEmpty ? output + errors : output + "\n--- stderr ---\n" + errors
        run.durationSeconds = result.durationSeconds
        run.exitCode = result.exitCode
        run.signalCode = result.signalCode
        var results = TestResults(reading: log)
        // A script can lose the exit code of its tests on the way.
        let hasPassed = result.succeeded && results.failed == 0
        if !hasPassed { (results.firstFailure, results.failures) = (TestResults.firstFailure(in: log), TestResults.failures(in: log)) }
        run.results = results

        if result.cancelled { return try await ended(.cancelled, log) }
        if result.timedOut { return try await ended(.timedOut, log) }
        if !isCopy, try await checkpointService.currentWorktreeTreeOID(worktree: worktree, withoutHeaps: checkpoint == nil) != tree {
            return try await ended(.stale, log)
        }
        return try await ended(hasPassed ? .passed : .failed, log)
    }

    private static func environment(for spec: GateSpec, in directory: URL, temporary: URL) -> [String: String] {
        var environment = ProcessInfo.processInfo.environment
        for key in CommandRunner.repositoryEnvironmentKeys + ["FORCE_COLOR", "CLICOLOR_FORCE", "VIRTUAL_ENV"] { environment[key] = nil }
        environment["PATH"] = ToolResolver.shared.resolvedPATH()
        environment["TMPDIR"] = temporary.path + "/"
        environment["GIT_TERMINAL_PROMPT"] = "0"
        (environment["NO_COLOR"], environment["TERM"]) = ("1", "dumb")
        // Without it some test tools wait for changes and never end. Some builds take every warning for an error with it.
        if !spec.commandSummary.contains("build"), environment["CI"] == nil { environment["CI"] = "true" }
        // A package can be installed for everyone from the original folder. Its code has to come from this one.
        let sources = directory.appendingPathComponent("src").path
        if spec.commandSummary.contains("pytest") || spec.commandSummary.contains("unittest"), FileManager.default.fileExists(atPath: sources) {
            environment["PYTHONPATH"] = [sources, environment["PYTHONPATH"]].compactMap { $0 }.joined(separator: ":")
        }
        return environment
    }

    // MARK: - Folders that are thrown away

    private static let scratchName = "deckel-gate-"

    /// On the same disk as the project, since clones only work there. The number of this program is in the name, so that
    /// somebody can clean up after a crash.
    private static func scratchFolder(for worktree: Worktree, id: UUID) throws -> URL {
        let fm = FileManager.default
        func disk(_ path: String) -> dev_t? {
            var info = stat()
            return stat(path, &info) == 0 ? info.st_dev : nil
        }
        var parent = fm.temporaryDirectory
        if disk(parent.path) != disk(worktree.rootPath),
           let other = try? fm.url(for: .itemReplacementDirectory, in: .userDomainMask, appropriateFor: worktree.rootURL, create: true) {
            parent = other
        }
        // Programs compare paths. The real one has no links in it.
        if let real = realpath(parent.path, nil) {
            parent = URL(fileURLWithPath: String(cString: real), isDirectory: true)
            free(real)
        }
        let folder = parent.appendingPathComponent("\(scratchName)\(getpid())-\(id.uuidString)", isDirectory: true)
        try fm.createDirectory(at: folder, withIntermediateDirectories: true)
        return folder
    }

    /// Takes seconds when many packages came along, and nobody has to wait for it.
    private static func remove(_ folder: URL) {
        DispatchQueue.global(qos: .utility).async {
            // Some tools leave folders in which nothing may be deleted.
            if (try? FileManager.default.removeItem(at: folder)) == nil {
                _ = try? Process.run(URL(fileURLWithPath: "/bin/chmod"), arguments: ["-R", "u+rwx", folder.path]) { _ in
                    try? FileManager.default.removeItem(at: folder)
                }
            }
        }
    }

    /// Removes what programs left behind that ended in the middle of a check.
    public nonisolated static func removeLeftovers() {
        let parent = FileManager.default.temporaryDirectory
        for name in (try? FileManager.default.contentsOfDirectory(atPath: parent.path)) ?? [] where name.hasPrefix(scratchName) {
            guard let number = pid_t(name.dropFirst(scratchName.count).prefix { $0 != "-" }), kill(number, 0) != 0, errno == ESRCH else { continue }
            remove(parent.appendingPathComponent(name, isDirectory: true))
        }
    }

    // MARK: - Results that are no longer true

    public func evaluateStaleness(runs: [GateRun], worktree: Worktree) async -> [GateRun] {
        // Results of a saved state count all new files. The others leave out what was only counted.
        var trees: [Bool: String] = [:]
        for isSaved in Set(runs.map { $0.checkpointID != nil }) {
            trees[isSaved] = try? await checkpointService.currentWorktreeTreeOID(worktree: worktree, withoutHeaps: !isSaved)
        }
        return runs.map { run in
            var copy = run
            copy.status = run.effectiveStatus(currentTreeOID: trees[run.checkpointID != nil])
            return copy
        }
    }
}

/// The two ways in which programs write the path of a folder.
private struct PathNames: Sendable {
    let names: [String]

    init(of path: String) {
        let short = path.hasPrefix("/private/") ? String(path.dropFirst("/private".count)) : path
        names = ["/private" + short, short]
    }

    func shortened(_ text: String) -> String {
        names.reduce(text) { text, name in
            text.contains(name) ? text.replacingOccurrences(of: name + "/", with: "").replacingOccurrences(of: name, with: ".") : text
        }
    }
}

/// Passes output on in whole lines, so that no path and no letter is cut in the middle.
private final class WholeLines: @unchecked Sendable {
    private let lock = NSLock()
    private var rest = ""
    private let onLines: @Sendable (String) -> Void

    init(_ onLines: @escaping @Sendable (String) -> Void) { self.onLines = onLines }

    func take(_ text: String) {
        lock.withLock {
            rest += text
            guard let end = rest.lastIndex(where: { $0.isNewline }) else { return }
            onLines(String(rest[...end]))
            rest = String(rest[rest.index(after: end)...])
        }
    }

    func finish() {
        lock.withLock {
            if !rest.isEmpty { onLines(rest) }
            rest = ""
        }
    }
}
