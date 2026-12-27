import CommandRunner
import CryptoKit
import Darwin
import Foundation
import LocalStore
import DeckelModel

public struct RestoreTreeChanged: Error {}

public actor CheckpointService {
    let runner: CommandRunner
    private let store: LocalStore

    public init(runner: CommandRunner = .shared, store: LocalStore) {
        self.runner = runner
        self.store = store
    }

    // MARK: - Ephemeral Tree Inspection (Never Touches Live .git/index)

    /// Captures the current full worktree tree OID (tracked + staged + non-ignored untracked)
    /// into a private temporary GIT_INDEX_FILE without modifying the live index or HEAD.
    /// New objects go to `objectDirectory` when the caller wants to use them, otherwise they are thrown away.
    public func currentWorktreeTreeOID(
        worktree: Worktree,
        objectDirectory: URL? = nil,
        withoutHeaps: Bool = false,
        excludingSecrets: Bool = true
    ) async throws -> String {
        try await inspect(worktree) { snapshotter, scratch in
            var snapshotter = snapshotter
            if let objectDirectory { snapshotter.baseEnvironment["GIT_OBJECT_DIRECTORY"] = objectDirectory.path }
            return try await snapshotter.snapshot(
                in: scratch,
                detailed: false,
                withoutHeaps: withoutHeaps,
                excludingSecrets: excludingSecrets
            ).treeOID
        }
    }

    /// For looking only. The cockpit does this on every change, and the repository must not grow by a copy
    /// of each unsaved version. Objects are written to a scratch folder that reads through to the repository.
    private func inspect<T: Sendable>(
        _ worktree: Worktree, _ body: (WorktreeSnapshotter, URL) async throws -> T
    ) async throws -> T {
        try await withScratchDirectory { scratch in
            let objects = scratch.appendingPathComponent("objects", isDirectory: true)
            let info = objects.appendingPathComponent("info", isDirectory: true)
            try FileManager.default.createDirectory(at: info, withIntermediateDirectories: true)
            try Data((worktree.commonDir + "/objects\n").utf8).write(to: info.appendingPathComponent("alternates"))
            return try await body(
                WorktreeSnapshotter(runner: runner, worktree: worktree, baseEnvironment: ["GIT_OBJECT_DIRECTORY": objects.path]),
                scratch
            )
        }
    }

    // Foundation may return the login user's folder even when the helper has a private TMPDIR.
    private var temporaryDirectory: URL {
        if let path = ProcessInfo.processInfo.environment["TMPDIR"], path.hasPrefix("/") {
            return URL(fileURLWithPath: path, isDirectory: true)
        }
        return FileManager.default.temporaryDirectory
    }

    private func withScratchDirectory<T: Sendable>(_ body: (URL) async throws -> T) async throws -> T {
        let fm = FileManager.default
        let scratch = temporaryDirectory.appendingPathComponent("deckel-tree-\(UUID().uuidString)", isDirectory: true)
        try fm.createDirectory(at: scratch, withIntermediateDirectories: true)
        defer { try? fm.removeItem(at: scratch) }
        return try await body(scratch)
    }

    // MARK: - Instant Private-Index Checkpoint Capture

    public func capture(
        worktree: Worktree,
        trigger: CheckpointTrigger = .manual,
        label: String? = nil,
        ignoredPatterns: [String] = [],
        isPinned: Bool = false
    ) async throws -> Checkpoint {
        try await sealCheckpoint(
            worktree: worktree,
            trigger: trigger,
            label: label,
            ignoredPatterns: ignoredPatterns,
            isPinned: isPinned
        ).checkpoint
    }

    private func sealCheckpoint(
        worktree: Worktree,
        trigger: CheckpointTrigger,
        label: String?,
        ignoredPatterns: [String],
        isPinned: Bool
    ) async throws -> (checkpoint: Checkpoint, snapshot: WorktreeSnapshot) {
        try await withScratchDirectory { scratch in
            let snapshotter = WorktreeSnapshotter(runner: runner, worktree: worktree)
            let checkpointID = UUID()

            // 1. Staging area, files and any operation in progress, all read through private index copies.
            let repositoryState = try await snapshotter.repositoryState()
            async let stagingTask = snapshotter.captureStaging(in: scratch)
            async let snapshotTask = snapshotter.snapshot(in: scratch)
            let (staging, snapshot) = try await (stagingTask, snapshotTask)

            // 2. Resolve HEAD (if the repo has commits)
            let headRes = try await runner.runGit(["rev-parse", "--verify", "HEAD"], in: worktree.rootURL)
            let headOID: String? = headRes.succeeded
                ? headRes.stdoutString.trimmingCharacters(in: .whitespacesAndNewlines)
                : nil

            // 3. Commit without moving HEAD. The second parent holds what a plain tree cannot, and being
            //    reachable from the checkpoint ref is what protects the staged content from `git gc`.
            // A label becomes a command line argument, and those have a size limit.
            let trimmedLabel = String((label ?? "").trimmingCharacters(in: .whitespacesAndNewlines).prefix(500))
            let resolvedLabel = trimmedLabel.isEmpty
                ? "\(trigger.displayLabel) checkpoint (\(worktree.displayBranch))"
                : trimmedLabel
            let sidecarOID = try await commitSidecar(staging: staging, snapshot: snapshot, snapshotter: snapshotter, scratch: scratch)
            var commitArgs = ["commit-tree", snapshot.treeOID]
            if let headOID { commitArgs += ["-p", headOID] }
            commitArgs += ["-p", sidecarOID, "-m", "Deckel checkpoint: \(resolvedLabel)"]
            let commitOID = try await snapshotter.gitLine(commitArgs, environment: Self.authorEnvironment)

            // 4. Pin the commit under hidden refs so git gc keeps its objects
            let slug = checkpointID.uuidString.lowercased()
            let refName = "refs/oovra/cp/\(shortHash(worktree.id))/\(slug)"
            let deckelRefName = "refs/deckel/checkpoints/\(slug)"
            do {
                try await snapshotter.git(["update-ref", refName, commitOID])
                // Also pin under refs/deckel/checkpoints/<id> for direct CLI/MCP inspection
                try await snapshotter.git(["update-ref", deckelRefName, commitOID])
                guard try await snapshotter.gitLine(["rev-parse", "--verify", refName]) == commitOID else {
                    throw DeckelError.safetyCheckpointFailed("Failed to verify pinned ref \(refName)")
                }

                // 5. Count changed files against HEAD
                let countArgs = headOID.map { ["diff-tree", "-r", "--name-only", "-z", $0, snapshot.treeOID] }
                    ?? ["ls-tree", "-r", "--name-only", "-z", snapshot.treeOID]
                let changedCount = try await snapshotter.gitPaths(countArgs)
                    .filter { !WorktreeSnapshotter.looksSecret($0) }
                    .count

                // 6. Optional APFS clonefile(2) backup of selected non-secret ignored files
                let ignoredClones = try await cloneSelectedIgnoredFiles(
                    worktreeRoot: worktree.rootURL,
                    checkpointID: checkpointID,
                    patterns: ignoredPatterns
                )

                let checkpoint = Checkpoint(
                    id: checkpointID,
                    worktreeID: worktree.id,
                    worktreePath: worktree.rootPath,
                    branchName: worktree.displayBranch,
                    refName: refName,
                    commitOID: commitOID,
                    treeOID: snapshot.treeOID,
                    headOID: headOID,
                    indexTreeOID: staging.treeOID,
                    trigger: trigger,
                    label: resolvedLabel,
                    createdAt: Date(),
                    isPinned: isPinned || trigger == .preRestore,
                    changedFileCount: changedCount,
                    ignoredClones: ignoredClones,
                    isSafetyBackup: trigger == .preRestore || trigger == .preRevert,
                    sidecarCommitOID: sidecarOID,
                    repositoryState: repositoryState,
                    nestedRepositories: snapshot.nestedRepositories
                )
                try await store.saveCheckpoint(checkpoint)
                return (checkpoint, snapshot)
            } catch {
                // A checkpoint nobody can find must not keep objects alive.
                _ = try? await runner.runGit(["update-ref", "-d", refName], in: worktree.rootURL)
                _ = try? await runner.runGit(["update-ref", "-d", deckelRefName], in: worktree.rootURL)
                throw error
            }
        }
    }

    private static let authorEnvironment: [String: String] = [
        "GIT_AUTHOR_NAME": "Deckel Checkpoint",
        "GIT_AUTHOR_EMAIL": "deckel@oovra.local",
        "GIT_COMMITTER_NAME": "Deckel Checkpoint",
        "GIT_COMMITTER_EMAIL": "deckel@oovra.local",
    ]

    private func commitSidecar(
        staging: StagingCapture,
        snapshot: WorktreeSnapshot,
        snapshotter: WorktreeSnapshotter,
        scratch: URL
    ) async throws -> String {
        let encoder = JSONEncoder()
        encoder.outputFormatting = .sortedKeys
        let state = try encoder.encode(SidecarState(staging: staging.form, modes: snapshot.modes))
        let stateOID = try await snapshotter.gitLine(["hash-object", "-w", "--stdin"], stdin: state)

        var entries = ["100644 blob \(stateOID)\tstate.json"]
        if let tree = staging.treeOID { entries.append("040000 tree \(tree)\tstaged") }
        if let tree = staging.resolvedTreeOID { entries.append("040000 tree \(tree)\tstaged-resolved") }
        if let tree = staging.conflictTreeOID { entries.append("040000 tree \(tree)\tstaged-conflicts") }
        if let blob = staging.rawBlobOID { entries.append("100644 blob \(blob)\tindex") }
        if !snapshot.exactBlobs.isEmpty {
            let lines = snapshot.exactBlobs.map { "100644 \($0.value)\t\($0.key)" }
            entries.append("040000 tree \(try await snapshotter.makeTree(entries: lines, in: scratch))\texact")
        }
        let tree = try await snapshotter.gitLine(["mktree", "-z"], stdin: WorktreeSnapshotter.joinNUL(entries))
        return try await snapshotter.gitLine(["commit-tree", tree, "-m", "Deckel checkpoint data"], environment: Self.authorEnvironment)
    }

    // MARK: - Diff Checkpoint Against Live Workspace

    public func diffAgainstLive(worktree: Worktree, checkpoint: Checkpoint) async throws -> String {
        try await inspect(worktree) { snapshotter, scratch in
            let live = try await snapshotter.snapshot(in: scratch, detailed: false).treeOID
            let res = try await runner.runGit(
                ["diff", "--no-ext-diff", "--no-textconv", "--no-color", "--submodule=short", checkpoint.treeOID, live],
                in: worktree.rootURL,
                extraEnvironment: snapshotter.baseEnvironment
            )
            guard res.succeeded else {
                throw DeckelError.commandFailed(executable: "git diff", exitCode: res.exitCode, stderr: res.stderrString)
            }
            return res.stdoutString
        }
    }

    // MARK: - Restore Plan

    /// What a checkpoint holds, read back from the repository.
    private struct RestoreTarget: Sendable {
        var treeOID: String
        /// Nil on checkpoints made before exact bytes and modes were recorded.
        var exactBlobs: [String: String]?
        var modes: [String: UInt16]?
        var staging: SidecarState.StagingForm?
    }

    private struct PlannedInstall: Sendable {
        var path: String
        var gitMode: String
        var kind: RestoreChangeKind
        var exactBlob: String?
        var permissions: UInt16?
    }

    private struct RestorePlan: Sendable {
        var installs: [PlannedInstall] = []
        var removals: [String] = []
        /// Submodules or nested repositories that differ. They are reported and never touched.
        var nestedRepositories: [String] = []
        /// Secret paths or folders containing secrets that a restore would displace. They are left untouched.
        var skippedSecrets: Set<String> = []

        var isEmpty: Bool { installs.isEmpty && removals.isEmpty }
        var touchedPaths: [String] { installs.map(\.path) + removals }
    }

    private func loadTarget(_ checkpoint: Checkpoint, snapshotter: WorktreeSnapshotter) async throws -> RestoreTarget {
        let type = try await runner.runGit(["cat-file", "-t", checkpoint.treeOID], in: snapshotter.worktree.rootURL)
        guard type.succeeded, type.stdoutString.trimmingCharacters(in: .whitespacesAndNewlines) == "tree" else {
            throw DeckelError.restoreVerificationFailed("The checkpoint's files are no longer in this repository.")
        }
        guard let sidecar = checkpoint.sidecarCommitOID else {
            return RestoreTarget(treeOID: checkpoint.treeOID)
        }
        let stateData = try await snapshotter.git(["cat-file", "blob", "\(sidecar):state.json"])
        let state = try JSONDecoder().decode(SidecarState.self, from: stateData)
        var exact: [String: String] = [:]
        if try await !snapshotter.gitPaths(["ls-tree", "-z", sidecar, "exact"]).isEmpty {
            for line in try await snapshotter.gitPaths(["ls-tree", "-r", "-z", "\(sidecar):exact"]) {
                // <mode> blob <oid>\t<path>
                guard let tab = line.firstIndex(of: "\t"), let oid = line[..<tab].split(separator: " ").last else { continue }
                exact[String(line[line.index(after: tab)...])] = String(oid)
            }
        }
        return RestoreTarget(treeOID: checkpoint.treeOID, exactBlobs: exact, modes: state.modes, staging: state.staging)
    }

    private func makePlan(
        from live: WorktreeSnapshot,
        to target: RestoreTarget,
        selection: PathSelection?,
        snapshotter: WorktreeSnapshotter
    ) async throws -> RestorePlan {
        var plan = RestorePlan()
        var planned: Set<String> = []
        // Each change is ":<old mode> <new mode> <old oid> <new oid> <status>" followed by the path.
        let fields = try await snapshotter.gitPaths(["diff-tree", "-r", "--raw", "--no-renames", "-z", live.treeOID, target.treeOID])
        for position in stride(from: 0, to: fields.count - 1, by: 2) {
            let columns = fields[position].dropFirst().split(separator: " ").map(String.init)
            let path = fields[position + 1]
            guard columns.count == 5, !WorktreeSnapshotter.looksSecret(path), selection?.contains(path) ?? true else { continue }
            planned.insert(path)
            if columns[0] == "160000" || columns[1] == "160000" {
                plan.nestedRepositories.append(path)
            } else if columns[4] == "D" {
                plan.removals.append(path)
            } else if let secret = Self.secretCollision(for: path, in: snapshotter.worktree.rootPath) {
                plan.skippedSecrets.insert(secret)
            } else {
                plan.installs.append(PlannedInstall(
                    path: path,
                    gitMode: columns[1],
                    kind: columns[4] == "A" ? .create : .modify,
                    exactBlob: target.exactBlobs?[path],
                    permissions: target.modes?[path]
                ))
            }
        }

        // Files Git considers equal can still differ in line endings or permissions.
        var subtle: Set<String> = []
        if let exact = target.exactBlobs {
            subtle.formUnion(Set(exact.keys).union(live.exactBlobs.keys).filter { exact[$0] != live.exactBlobs[$0] })
        }
        if let modes = target.modes {
            subtle.formUnion(Set(modes.keys).union(live.modes.keys).filter { modes[$0] != live.modes[$0] })
        }
        subtle.subtract(planned)
        subtle = subtle.filter { !WorktreeSnapshotter.looksSecret($0) }
        if let selection { subtle = subtle.filter(selection.contains) }
        if !subtle.isEmpty {
            for line in try await snapshotter.gitPaths(["ls-tree", "-r", "-z", target.treeOID]) {
                guard let tab = line.firstIndex(of: "\t") else { continue }
                let path = String(line[line.index(after: tab)...])
                guard subtle.contains(path) else { continue }
                if let secret = Self.secretCollision(for: path, in: snapshotter.worktree.rootPath) {
                    plan.skippedSecrets.insert(secret)
                    continue
                }
                plan.installs.append(PlannedInstall(
                    path: path,
                    gitMode: String(line.prefix(6)),
                    kind: .modify,
                    exactBlob: target.exactBlobs?[path],
                    permissions: target.modes?[path]
                ))
            }
        }
        return plan
    }

    /// Returns the secret file or folder holding a secret that installing `path` would displace, or nil when safe.
    private static func secretCollision(for path: String, in root: String) -> String? {
        let parts = path.split(separator: "/").map(String.init)
        var parent = ""
        for part in parts.dropLast() {
            parent = parent.isEmpty ? part : parent + "/" + part
            let live = root + "/" + parent
            if WorktreeSnapshotter.looksSecret(parent), WorktreeSnapshotter.exists(live), !WorktreeSnapshotter.isDirectory(live) {
                return parent
            }
        }
        let live = root + "/" + path
        if WorktreeSnapshotter.isDirectory(live), WorktreeSnapshotter.containsSecret(in: live, relativeTo: path) {
            return path
        }
        return nil
    }

    /// Files or folders chosen for a partial restore.
    private struct PathSelection: Sendable {
        let paths: Set<String>

        init(_ raw: [String], worktree: Worktree) throws {
            var cleaned: Set<String> = []
            for item in raw {
                var path = item
                if path.hasPrefix(worktree.rootPath + "/") { path = String(path.dropFirst(worktree.rootPath.count + 1)) }
                while path.hasPrefix("./") { path = String(path.dropFirst(2)) }
                while path.hasSuffix("/") { path = String(path.dropLast()) }
                guard !path.isEmpty, path != ".", !path.hasPrefix("/"), !path.split(separator: "/").contains("..") else {
                    throw DeckelError.invalidPath("\(item) is not a file or folder inside \(worktree.rootPath)")
                }
                cleaned.insert(path)
            }
            paths = cleaned
        }

        /// True for a selected file and for everything inside a selected folder.
        func contains(_ path: String) -> Bool {
            Self.withParents(path).contains(where: paths.contains)
        }

        static func withParents(_ path: String) -> [String] {
            var result = [path]
            var parent = (path as NSString).deletingLastPathComponent
            while !parent.isEmpty {
                result.append(parent)
                parent = (parent as NSString).deletingLastPathComponent
            }
            return result
        }
    }

    // Git does not include ignored files in its tree. Bind their versions to the preview too.
    private func reviewTree(_ tree: String, _ worktree: Worktree, _ state: Checkpoint) -> String {
        let paths = state.ignoredClones.filter { $0.wasDisplaced != true }.map(\.relativePath)
        guard !paths.isEmpty else { return tree }
        var hash = SHA256()
        hash.update(data: Data(tree.utf8))
        for path in paths.sorted() {
            let file = worktree.rootURL.appendingPathComponent(path)
            var info = stat()
            let present = lstat(file.path, &info) == 0
            let mark = "\(path):\(present):\(info.st_ino):\(info.st_size):\(info.st_mtimespec):\(info.st_ctimespec)"
            hash.update(data: Data(mark.utf8))
        }
        return hash.finalize().map { String(format: "%02x", $0) }.joined()
    }

    // MARK: - Restore Preview

    public func previewRestore(
        worktree: Worktree,
        target: Checkpoint,
        paths: [String]? = nil
    ) async throws -> RestorePreview {
        try requireSameWorktree(worktree, target)
        return try await inspect(worktree) { snapshotter, scratch in
            try await preview(target, of: worktree, paths: paths, snapshotter: snapshotter, scratch: scratch)
        }
    }

    private func preview(
        _ target: Checkpoint, of worktree: Worktree, paths: [String]?, snapshotter: WorktreeSnapshotter, scratch: URL
    ) async throws -> RestorePreview {
        let selection = try paths.map { try PathSelection($0, worktree: worktree) }
        let loaded = try await loadTarget(target, snapshotter: snapshotter)
        let live = try await snapshotter.snapshot(in: scratch)
        let plan = try await makePlan(from: live, to: loaded, selection: selection, snapshotter: snapshotter)
        if let selection {
            try await requireKnownPaths(selection, checkpoint: target, live: live, snapshotter: snapshotter)
        }

        var changes = plan.installs.map { RestoreFileChange(path: $0.path, kind: $0.kind) }
            + plan.removals.map { RestoreFileChange(path: $0, kind: .quarantine) }
        var shown = Set(changes.map(\.path))
        for item in target.ignoredClones {
            let path = item.relativePath
            guard item.wasDisplaced != true, selection?.contains(path) ?? true,
                  !WorktreeSnapshotter.looksSecret(path), shown.insert(path).inserted else { continue }
            let local = worktree.rootURL.appendingPathComponent(path).path
            if item.wasAbsent == true {
                if WorktreeSnapshotter.exists(local) { changes.append(RestoreFileChange(path: path, kind: .quarantine)) }
            } else if WorktreeSnapshotter.isRegularFile(item.vaultPath),
                      !FileManager.default.contentsEqual(atPath: local, andPath: item.vaultPath) {
                changes.append(RestoreFileChange(path: path, kind: WorktreeSnapshotter.exists(local) ? .modify : .create))
            }
        }
        let headRes = try await runner.runGit(["rev-parse", "--verify", "HEAD"], in: worktree.rootURL)
        let liveHead = headRes.succeeded ? headRes.stdoutString.trimmingCharacters(in: .whitespacesAndNewlines) : nil

        var notes = Self.notes(for: plan)
        if paths == nil, try await stagingObstacle(target: target, loaded: loaded, snapshotter: snapshotter) != nil {
            notes.append(Self.stagingLeftAloneNote)
        }
        return RestorePreview(
            targetCheckpoint: target,
            liveTree: reviewTree(live.treeOID, worktree, target),
            selectedPaths: paths,
            changes: changes.sorted { $0.path < $1.path },
            headChangedSinceCheckpoint: liveHead != target.headOID,
            ignoredClonesAvailable: target.ignoredClones.filter { !WorktreeSnapshotter.looksSecret($0.relativePath) },
            notes: notes
        )
    }

    private static let stagingLeftAloneNote =
        "The staging area stays as it is, because commits, a merge or a rebase changed since this checkpoint."

    private static func notes(for plan: RestorePlan) -> [String] {
        var result: [String] = []
        if !plan.nestedRepositories.isEmpty {
            result.append("Submodules and nested repositories were left as they are: \(plan.nestedRepositories.sorted().joined(separator: ", "))")
        }
        if !plan.skippedSecrets.isEmpty {
            result.append("Secret files and folders containing them were left as they are: \(plan.skippedSecrets.sorted().joined(separator: ", "))")
        }
        return result
    }

    /// A checkpoint of one worktree must never be written over another one.
    private func requireSameWorktree(_ worktree: Worktree, _ checkpoint: Checkpoint) throws {
        guard checkpoint.worktreeID == worktree.id else {
            throw DeckelError.invalidPath("This checkpoint belongs to \(checkpoint.worktreePath), not \(worktree.rootPath)")
        }
    }

    /// Catches typing mistakes: a selected path has to exist now or in the checkpoint.
    private func requireKnownPaths(
        _ selection: PathSelection,
        checkpoint: Checkpoint,
        live: WorktreeSnapshot,
        snapshotter: WorktreeSnapshotter
    ) async throws {
        var unknown = selection.paths
            .subtracting(checkpoint.ignoredClones.map(\.relativePath))
            .filter { !WorktreeSnapshotter.looksSecret($0) }
        for tree in [checkpoint.treeOID, live.treeOID] where !unknown.isEmpty {
            for path in try await snapshotter.gitPaths(["ls-tree", "-r", "-z", "--name-only", tree]) {
                unknown.subtract(PathSelection.withParents(path))
            }
        }
        if let path = unknown.min() {
            throw DeckelError.invalidPath("\(path) is not in this checkpoint or in the worktree")
        }
    }

    // MARK: - Mandatory Safe Restore + Undo Support

    /// Restores either specific files (`paths != nil`) or the full workspace (`paths == nil`) to `target`.
    /// ALWAYS seals and verifies a `preRestore` safety checkpoint first; aborts untouched if safety capture fails.
    /// A full restore also puts the staging area back when HEAD and any merge or rebase are where they were.
    public func restore(
        worktree: Worktree,
        target: Checkpoint,
        paths: [String]? = nil,
        restoreIgnoredClones: Bool = false,
        useTrashForRemovals: Bool = false,
        simulateSafetyFailure: Bool = false,
        backupIgnoredPatterns: [String] = [],
        isUndo: Bool = false,
        expectedTree: String? = nil
    ) async throws -> RestoreResult {
        try await performRestore(
            worktree: worktree,
            target: target,
            paths: paths,
            restoreStaging: paths == nil,
            restoreIgnoredClones: restoreIgnoredClones,
            useTrashForRemovals: useTrashForRemovals,
            simulateSafetyFailure: simulateSafetyFailure,
            backupIgnoredPatterns: backupIgnoredPatterns,
            isUndo: isUndo,
            expectedTree: expectedTree
        )
    }

    /// Takes back one restore. Only what that restore changed is put back, so files edited since then
    /// keep their edits. The current state is sealed first, like for any other restore.
    public func undoRestore(worktree: Worktree, result: RestoreResult) async throws -> RestoreResult {
        try await performRestore(
            worktree: worktree,
            target: result.safetyCheckpoint,
            paths: result.restoredPaths + result.quarantinedPaths,
            restoreStaging: result.stagingRestored,
            restoreIgnoredClones: result.ignoredFilesRestored,
            useTrashForRemovals: false,
            simulateSafetyFailure: false,
            backupIgnoredPatterns: [],
            isUndo: true
        )
    }

    private func performRestore(
        worktree: Worktree,
        target: Checkpoint,
        paths: [String]?,
        restoreStaging: Bool,
        restoreIgnoredClones: Bool,
        useTrashForRemovals: Bool,
        simulateSafetyFailure: Bool,
        backupIgnoredPatterns: [String] = [],
        isUndo: Bool = false,
        expectedTree: String? = nil
    ) async throws -> RestoreResult {
        try requireSameWorktree(worktree, target)
        // Another Git command is writing right now. Wait for it instead of racing it.
        try IndexPublisher.requireUnlocked(worktree: worktree)
        let snapshotter = WorktreeSnapshotter(runner: runner, worktree: worktree)
        let selection = try paths.map { try PathSelection($0, worktree: worktree) }
        let loaded = try await loadTarget(target, snapshotter: snapshotter)

        let txnID = UUID()
        // Inside the Git directory, so files move into place on the same volume.
        let stagingRoot = URL(fileURLWithPath: worktree.gitDir)
            .appendingPathComponent("deckel-restore-\(txnID.uuidString)", isDirectory: true)
        defer { try? FileManager.default.removeItem(at: stagingRoot) }

        // 1. MANDATORY: seal the live state first, then plan and extract from that sealed state. If an agent
        //    writes in the meantime, start over, so nothing can be overwritten that the backup does not hold.
        var sealed: (checkpoint: Checkpoint, snapshot: WorktreeSnapshot)
        var plan: RestorePlan
        var attempt = 0
        while true {
            attempt += 1
            do {
                if simulateSafetyFailure {
                    throw DeckelError.safetyCheckpointFailed("Simulated safety capture failure")
                }
                let overwrittenClones = target.ignoredClones
                    .filter { (selection?.contains($0.relativePath) ?? true) && ($0.wasDisplaced == true || restoreIgnoredClones) }
                    .map(\.relativePath)
                let safetyPatterns = Array(
                    Set(backupIgnoredPatterns + overwrittenClones)
                        .filter { !WorktreeSnapshotter.looksSecret($0) }
                ).sorted()
                sealed = try await sealCheckpoint(
                    worktree: worktree,
                    trigger: .preRestore,
                    label: "Safety backup before restoring '\(target.label)'",
                    // Whatever non-secret ignored file this restore may overwrite has to be in the backup too.
                    ignoredPatterns: safetyPatterns,
                    isPinned: true
                )
            } catch {
                throw DeckelError.safetyCheckpointFailed(error.localizedDescription)
            }
            do {
                if let expectedTree, reviewTree(sealed.snapshot.treeOID, worktree, target) != expectedTree { throw RestoreTreeChanged() }
                plan = try await makePlan(from: sealed.snapshot, to: loaded, selection: selection, snapshotter: snapshotter)
                if let selection, !isUndo {
                    try await requireKnownPaths(selection, checkpoint: target, live: sealed.snapshot, snapshotter: snapshotter)
                }
                try? FileManager.default.removeItem(at: stagingRoot)
                try await extract(plan.installs, from: loaded, into: stagingRoot, snapshotter: snapshotter)
                let now = try await withScratchDirectory { try await snapshotter.snapshot(in: $0) }
                if let expectedTree, reviewTree(now.treeOID, worktree, target) != expectedTree { throw RestoreTreeChanged() }
                if now == sealed.snapshot { break }
            } catch {
                // Nothing in the worktree was changed yet, so this backup has no purpose.
                try? await deleteCheckpoint(sealed.checkpoint, worktree: worktree)
                throw error
            }
            try? await deleteCheckpoint(sealed.checkpoint, worktree: worktree)
            guard attempt < 4 else {
                throw DeckelError.safetyCheckpointFailed("Files keep changing in \(worktree.rootPath). Pause the agent working there and try again.")
            }
        }

        var safety = sealed.checkpoint
        let quarantineRoot = await store.quarantineDirectoryURL.appendingPathComponent(txnID.uuidString, isDirectory: true)
        if restoreIgnoredClones {
            let backedUp = Set(safety.ignoredClones.map(\.relativePath))
            for entry in target.ignoredClones where entry.wasDisplaced != true {
                let path = entry.relativePath
                guard selection?.contains(path) ?? true, !backedUp.contains(path),
                      !WorktreeSnapshotter.looksSecret(path) else { continue }
                let file = worktree.rootURL.appendingPathComponent(path)
                guard !WorktreeSnapshotter.exists(file.path), file.resolvingSymlinksInPath().path == file.path else {
                    throw DeckelError.safetyCheckpointFailed(path)
                }
                safety.ignoredClones.append(IgnoredCloneEntry(
                    relativePath: path, vaultPath: "", byteSize: 0, usedAPFSClone: false, wasAbsent: true
                ))
            }
            if safety.ignoredClones.count != backedUp.count { try await store.saveCheckpoint(safety) }
        }
        let safetyID = safety.id
        func journal(_ state: String, _ detail: String) async throws {
            try await store.recordRestoreJournal(
                txnID: txnID,
                worktreeID: worktree.id,
                targetCheckpointID: target.id,
                safetyCheckpointID: safetyID,
                state: state,
                detail: detail
            )
        }
        try await journal("started", paths == nil ? "Full workspace restore" : "Partial restore (\(paths?.count ?? 0) selected)")

        // 2. Apply the plan. Any failure puts the sealed state back before it is reported.
        var writer = WorktreeWriter(
            worktree: worktree,
            stagedFiles: stagingRoot,
            quarantineRoot: quarantineRoot,
            useTrashForRemovals: useTrashForRemovals,
            knownToBackup: Set(plan.installs.filter { $0.kind == .modify }.map(\.path))
        )
        var stagingRestored = false
        var ignoredFilesRestored = false
        var notes = Self.notes(for: plan)
        do {
            for path in plan.removals { try writer.remove(path) }
            for item in plan.installs {
                try writer.install(item.path, permissions: item.permissions, keepExistingPermissions: loaded.modes == nil)
            }
            for entry in target.ignoredClones {
                let selected = selection?.contains(entry.relativePath) ?? true
                guard selected, !WorktreeSnapshotter.looksSecret(entry.relativePath), entry.wasDisplaced == true || restoreIgnoredClones else { continue }
                if try writer.putBack(entry) { ignoredFilesRestored = ignoredFilesRestored || entry.wasDisplaced != true }
            }
            // Record moved files with the backup before anything else can fail, so undo always finds them.
            if !writer.displaced.isEmpty {
                safety.ignoredClones += writer.displaced
                try await store.saveCheckpoint(safety)
            }
            if restoreStaging {
                if try await stagingObstacle(target: target, loaded: loaded, snapshotter: snapshotter) == nil {
                    try await publishStaging(of: target, loaded: loaded, snapshotter: snapshotter)
                    stagingRestored = true
                } else {
                    notes.append(Self.stagingLeftAloneNote)
                }
            }
        } catch {
            let undone = await rollBack(to: safety, writer: writer, worktree: worktree, scratch: stagingRoot)
            try? await journal(undone ? "rolled_back" : "failed", error.localizedDescription)
            let outcome = undone
                ? "Your files were put back the way they were."
                : "Some files were already changed. Restore safety checkpoint \(safety.id.uuidString.lowercased()) to get everything back."
            throw DeckelError.restoreVerificationFailed("\(error.localizedDescription) \(outcome)")
        }

        // 3. Read everything back and compare it with the checkpoint.
        let after = try await withScratchDirectory { try await snapshotter.snapshot(in: $0) }
        let verified = try await makePlan(from: after, to: loaded, selection: selection, snapshotter: snapshotter)
            .touchedPaths.allSatisfy { path in target.ignoredClones.contains { $0.relativePath == path } }
        try await journal(
            verified ? "completed" : "mismatch",
            "Restored \(writer.restored.count), quarantined \(writer.removed.count)"
        )
        return RestoreResult(
            targetCheckpoint: target,
            safetyCheckpoint: safety,
            restoredPaths: writer.restored,
            quarantinedPaths: writer.removed,
            quarantineDirectory: FileManager.default.fileExists(atPath: quarantineRoot.path) ? quarantineRoot.path : nil,
            verified: verified,
            stagingRestored: stagingRestored,
            ignoredFilesRestored: ignoredFilesRestored,
            notes: notes
        )
    }

    /// Writes the planned files into `folder` exactly as they must appear in the worktree.
    private func extract(
        _ installs: [PlannedInstall],
        from target: RestoreTarget,
        into folder: URL,
        snapshotter: WorktreeSnapshotter
    ) async throws {
        let fm = FileManager.default
        try fm.createDirectory(at: folder, withIntermediateDirectories: true)
        let regular = installs.filter { $0.exactBlob == nil }.map(\.path)
        if !regular.isEmpty {
            let index = folder.appendingPathComponent(".deckel-extract.index")
            defer { try? fm.removeItem(at: index) }
            try await snapshotter.git(["read-tree", target.treeOID], index: index)
            try await snapshotter.git(
                ["checkout-index", "-f", "--prefix=\(folder.path)/", "-z", "--stdin"],
                index: index,
                // Convert by the rules stored in the checkpoint, not by today's .gitattributes.
                environment: ["GIT_ATTR_SOURCE": target.treeOID],
                stdin: WorktreeSnapshotter.joinNUL(regular)
            )
        }
        for item in installs {
            let url = folder.appendingPathComponent(item.path)
            if let blob = item.exactBlob {
                try fm.createDirectory(at: url.deletingLastPathComponent(), withIntermediateDirectories: true)
                try await snapshotter.git(["cat-file", "blob", blob]).write(to: url)
                if item.gitMode == "100755" { try fm.setAttributes([.posixPermissions: 0o755], ofItemAtPath: url.path) }
            }
            guard WorktreeSnapshotter.exists(url.path) else {
                throw DeckelError.restoreVerificationFailed("Git could not produce \(item.path) from the checkpoint.")
            }
        }
    }

    /// Why the staging area cannot be put back, or nil when it can.
    private func stagingObstacle(
        target: Checkpoint,
        loaded: RestoreTarget,
        snapshotter: WorktreeSnapshotter
    ) async throws -> String? {
        guard loaded.staging != nil, let captured = target.repositoryState else { return "not recorded" }
        return try await snapshotter.repositoryState() == captured ? nil : "repository moved"
    }

    private func publishStaging(
        of target: Checkpoint,
        loaded: RestoreTarget,
        snapshotter: WorktreeSnapshotter
    ) async throws {
        guard let sidecar = target.sidecarCommitOID, let form = loaded.staging else { return }
        try await IndexPublisher.update(worktree: snapshotter.worktree) { path in
            let index = URL(fileURLWithPath: path)
            // Keep current secret index entries and their flags intact because checkpoints omit them.
            var secretEntries: [String] = []
            var assumedSecrets: [String] = []
            var skippedSecrets: [String] = []
            var intentToAddSecrets: [String] = []
            if WorktreeSnapshotter.exists(path) {
                secretEntries = try await snapshotter.gitPaths(["ls-files", "-s", "-z"], index: index).filter { line in
                    guard let tab = line.firstIndex(of: "\t") else { return false }
                    return WorktreeSnapshotter.looksSecret(String(line[line.index(after: tab)...]))
                }
                let secretTags = try await snapshotter.taggedEntries(in: index).filter { WorktreeSnapshotter.looksSecret($0.path) }
                assumedSecrets = Array(Set(secretTags.filter { $0.tag.isLowercase }.map(\.path))).sorted()
                skippedSecrets = Array(Set(secretTags.filter { $0.tag == "S" || $0.tag == "s" }.map(\.path))).sorted()
                let status = try await snapshotter.gitPaths(["--no-optional-locks", "status", "--porcelain=v2", "-z", "-uno"], index: index)
                var idx = 0
                while idx < status.count {
                    let entry = status[idx]
                    if entry.hasPrefix("2 ") {
                        idx += 2
                        continue
                    }
                    if entry.hasPrefix("1 .A ") {
                        let fields = entry.split(separator: " ", maxSplits: 8, omittingEmptySubsequences: false)
                        if fields.count == 9 {
                            let filePath = String(fields[8])
                            if WorktreeSnapshotter.looksSecret(filePath) { intentToAddSecrets.append(filePath) }
                        }
                    }
                    idx += 1
                }
            }
            if form == .tree, !secretEntries.isEmpty {
                // Drop secret entries before read-tree --reset so skip-worktree entries do not fail up-to-date checks.
                try await snapshotter.removeSecrets(in: index)
            }
            switch form {
            case .raw:
                try await snapshotter.git(["cat-file", "blob", "\(sidecar):index"]).write(to: index)
            case .tree:
                // Keeps what Git remembers about unchanged files, so the next status stays fast.
                try await snapshotter.git(["read-tree", "--reset", "\(sidecar):staged"], index: index)
            case .empty:
                try await snapshotter.git(["read-tree", "--empty"], index: index)
            }
            try await snapshotter.removeSecrets(in: index)
            if !secretEntries.isEmpty {
                try await snapshotter.git(["update-index", "-z", "--index-info"], index: index, stdin: WorktreeSnapshotter.joinNUL(secretEntries))
            }
            if !intentToAddSecrets.isEmpty {
                try await snapshotter.git(["update-index", "--force-remove", "-z", "--stdin"], index: index, stdin: WorktreeSnapshotter.joinNUL(intentToAddSecrets))
                for secretPath in intentToAddSecrets where WorktreeSnapshotter.exists(snapshotter.absolutePath(secretPath)) {
                    try await snapshotter.git(["add", "-f", "-N", "--", secretPath], index: index)
                }
            }
            if !assumedSecrets.isEmpty {
                try await snapshotter.git(["update-index", "--assume-unchanged", "-z", "--stdin"], index: index, stdin: WorktreeSnapshotter.joinNUL(assumedSecrets))
            }
            if !skippedSecrets.isEmpty {
                try await snapshotter.git(["update-index", "--skip-worktree", "-z", "--stdin"], index: index, stdin: WorktreeSnapshotter.joinNUL(skippedSecrets))
            }
            // Exits with 1 when files have unstaged edits, which is expected here.
            _ = try await snapshotter.runner.runGit(
                ["update-index", "-q", "--refresh"],
                in: snapshotter.worktree.rootURL,
                extraEnvironment: ["GIT_INDEX_FILE": path],
                timeoutSeconds: WorktreeSnapshotter.longTimeout
            )
        }
    }

    /// Best effort return to the sealed state after a failed restore.
    private func rollBack(to safety: Checkpoint, writer failed: WorktreeWriter, worktree: Worktree, scratch: URL) async -> Bool {
        let snapshotter = WorktreeSnapshotter(runner: runner, worktree: worktree)
        do {
            let target = try await loadTarget(safety, snapshotter: snapshotter)
            let live = try await withScratchDirectory { try await snapshotter.snapshot(in: $0) }
            let plan = try await makePlan(from: live, to: target, selection: nil, snapshotter: snapshotter)
            let folder = scratch.appendingPathComponent("rollback", isDirectory: true)
            try await extract(plan.installs, from: target, into: folder, snapshotter: snapshotter)
            var writer = WorktreeWriter(
                worktree: worktree,
                stagedFiles: folder,
                quarantineRoot: failed.quarantineRoot.appendingPathComponent("rollback", isDirectory: true),
                useTrashForRemovals: false,
                knownToBackup: Set(plan.installs.filter { $0.kind == .modify }.map(\.path))
            )
            for path in plan.removals { try writer.remove(path) }
            for item in plan.installs { try writer.install(item.path, permissions: item.permissions, keepExistingPermissions: false) }
            for entry in failed.displaced { _ = try writer.putBack(entry) }
            for path in failed.overwrittenIgnoredPaths {
                if let entry = safety.ignoredClones.first(where: { $0.relativePath == path }) { _ = try writer.putBack(entry) }
            }
            let after = try await withScratchDirectory { try await snapshotter.snapshot(in: $0) }
            return try await makePlan(from: after, to: target, selection: nil, snapshotter: snapshotter).isEmpty
        } catch {
            return false
        }
    }

    // MARK: - Materialize Pinned Tree into Disposable Folder (for GateRunner)

    public func materializeTree(
        worktree: Worktree,
        treeOID: String,
        into destination: URL
    ) async throws {
        let fm = FileManager.default
        try fm.createDirectory(at: destination, withIntermediateDirectories: true)
        let tempIndex = temporaryDirectory.appendingPathComponent("deckel-mat-\(UUID().uuidString).index")
        defer { try? fm.removeItem(at: tempIndex) }

        let readRes = try await runner.runGit(
            ["read-tree", treeOID],
            in: worktree.rootURL,
            extraEnvironment: ["GIT_INDEX_FILE": tempIndex.path],
            timeoutSeconds: WorktreeSnapshotter.longTimeout
        )
        guard readRes.succeeded else {
            throw DeckelError.commandFailed(executable: "git read-tree", exitCode: readRes.exitCode, stderr: readRes.stderrString)
        }

        let prefix = "--prefix=\(destination.path)/"
        let outRes = try await runner.runGit(
            ["checkout-index", "-a", "-f", prefix],
            in: worktree.rootURL,
            extraEnvironment: ["GIT_INDEX_FILE": tempIndex.path, "GIT_ATTR_SOURCE": treeOID],
            timeoutSeconds: WorktreeSnapshotter.longTimeout
        )
        guard outRes.succeeded else {
            throw DeckelError.commandFailed(executable: "git checkout-index", exitCode: outRes.exitCode, stderr: outRes.stderrString)
        }
    }

    // MARK: - Retention & Pinning

    public func togglePin(_ checkpoint: Checkpoint) async throws -> Checkpoint {
        var updated = checkpoint
        updated.isPinned.toggle()
        try await store.saveCheckpoint(updated)
        return updated
    }

    /// Removes one checkpoint for good: its record, both hidden refs and its copies of ignored files.
    /// Git frees the objects itself the next time it cleans up.
    public func deleteCheckpoint(_ checkpoint: Checkpoint, worktree: Worktree) async throws {
        try requireSameWorktree(worktree, checkpoint)
        let snapshotter = WorktreeSnapshotter(runner: runner, worktree: worktree)
        for ref in [checkpoint.refName, checkpoint.deckelRefName] {
            try await snapshotter.git(["update-ref", "-d", ref])
        }
        try await store.deleteCheckpoint(id: checkpoint.id)
        try? FileManager.default.removeItem(
            at: await store.vaultDirectoryURL.appendingPathComponent(checkpoint.id.uuidString, isDirectory: true)
        )
    }

    public func listCheckpoints(for worktreeID: String, limit: Int = 200) async throws -> [Checkpoint] {
        try await store.listCheckpoints(worktreeID: worktreeID, limit: limit)
    }

    public func listAllCheckpoints(limit: Int = 200) async throws -> [Checkpoint] {
        try await store.listCheckpoints(worktreeID: nil, limit: limit)
    }

    // MARK: - Private Helpers

    private func cloneSelectedIgnoredFiles(
        worktreeRoot: URL,
        checkpointID: UUID,
        patterns: [String]
    ) async throws -> [IgnoredCloneEntry] {
        guard !patterns.isEmpty else { return [] }
        let fm = FileManager.default
        let vaultRoot = await store.vaultDirectoryURL.appendingPathComponent(checkpointID.uuidString, isDirectory: true)
        var entries: [IgnoredCloneEntry] = []

        for rawPattern in patterns {
            let trimmed = rawPattern.trimmingCharacters(in: .whitespacesAndNewlines)
            guard !trimmed.isEmpty,
                  !trimmed.contains(".."),
                  !trimmed.hasPrefix("/"),
                  !trimmed.hasPrefix(".git"),
                  !WorktreeSnapshotter.looksSecret(trimmed) else { continue }

            let srcURL = worktreeRoot.appendingPathComponent(trimmed)
            guard srcURL.resolvingSymlinksInPath().path == srcURL.path,
                  WorktreeSnapshotter.isRegularFile(srcURL.path) else { continue }
            var isDir: ObjCBool = false
            guard fm.fileExists(atPath: srcURL.path, isDirectory: &isDir), !isDir.boolValue, !WorktreeSnapshotter.isSymlink(srcURL.path) else {
                continue
            }

            let dstURL = vaultRoot.appendingPathComponent(trimmed)
            try fm.createDirectory(at: dstURL.deletingLastPathComponent(), withIntermediateDirectories: true)

            let size = (try? fm.attributesOfItem(atPath: srcURL.path)[.size] as? NSNumber)?.int64Value ?? 0
            // Try APFS CoW clonefile(2) first
            let rc = Darwin.clonefile(srcURL.path, dstURL.path, 0)
            if rc == 0 {
                entries.append(IgnoredCloneEntry(
                    relativePath: trimmed,
                    vaultPath: dstURL.path,
                    byteSize: size,
                    usedAPFSClone: true
                ))
            } else {
                // Only fall back to explicit byte copy if EXDEV / ENOTSUP and file is small (< 10 MB)
                if size < 10 * 1024 * 1024 {
                    try fm.copyItem(at: srcURL, to: dstURL)
                    entries.append(IgnoredCloneEntry(
                        relativePath: trimmed,
                        vaultPath: dstURL.path,
                        byteSize: size,
                        usedAPFSClone: false
                    ))
                }
            }
        }
        return entries
    }

    private func shortHash(_ input: String) -> String {
        let digest = SHA256.hash(data: Data(input.utf8))
        return digest.prefix(8).map { String(format: "%02x", $0) }.joined()
    }
}
