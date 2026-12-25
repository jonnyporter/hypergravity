import CheckpointKit
import CommandRunner
import CryptoKit
import Darwin
import Foundation
import LocalStore
import DeckelModel

public actor GitWorkspaceService {
    let runner: CommandRunner
    private let store: LocalStore
    private let checkpointService: CheckpointService

    private static let ignoredScanDirs: Set<String> = [
        "node_modules", ".build", "DerivedData", "Pods", ".Trash",
        "dist", "build", "venv", ".venv", "__pycache__", "target",
        ".swiftpm", ".next", ".turbo", ".cache", "Library",
    ]

    public init(
        runner: CommandRunner = .shared,
        store: LocalStore,
        checkpointService: CheckpointService
    ) {
        self.runner = runner
        self.store = store
        self.checkpointService = checkpointService
    }

    // MARK: - Discovery

    public func discoverWorkspaces(
        watchedRoots: [String],
        processes: [ProcessRow] = [],
        maxDepth: Int = 4
    ) async -> [Workspace] {
        var repoCandidates: [(repoURL: URL, watchedRoot: String)] = []
        let fm = FileManager.default

        for rootPath in watchedRoots {
            let expanded = (rootPath as NSString).expandingTildeInPath
            let rootURL = URL(fileURLWithPath: expanded).standardizedFileURL
            var isDir: ObjCBool = false
            guard fm.fileExists(atPath: rootURL.path, isDirectory: &isDir), isDir.boolValue else {
                continue
            }
            let beforeCount = repoCandidates.count
            Self.scanForGitRepos(at: rootURL, watchedRoot: rootURL.path, currentDepth: 0, maxDepth: maxDepth, results: &repoCandidates)
            if repoCandidates.count == beforeCount, let toplevel = await resolveTopLevel(in: rootURL) {
                repoCandidates.append((toplevel, rootURL.path))
            }
        }

        // Parallel bounded discovery across all candidate repos for sub-second startup
        let discoveredWorkspaces = await withTaskGroup(of: Workspace?.self) { group in
            var activeCount = 0
            let maxConcurrent = 8
            var iterator = repoCandidates.makeIterator()
            var seenCommonDirs: Set<String> = []
            var results: [Workspace] = []

            func enqueueNext() {
                if let candidate = iterator.next() {
                    activeCount += 1
                    group.addTask {
                        guard let commonDir = await self.resolveCommonGitDir(in: candidate.repoURL) else {
                            return nil
                        }
                        let worktrees = await self.listWorktrees(
                            repoURL: candidate.repoURL,
                            commonDir: commonDir,
                            processes: processes
                        )
                        guard !worktrees.isEmpty else { return nil }
                        let mainName = worktrees.first(where: \.isMain)?.name
                            ?? URL(fileURLWithPath: commonDir).deletingLastPathComponent().lastPathComponent
                        return Workspace(
                            id: commonDir,
                            name: mainName,
                            watchedRootPath: candidate.watchedRoot,
                            commonGitDir: commonDir,
                            worktrees: worktrees
                        )
                    }
                }
            }

            for _ in 0..<maxConcurrent {
                enqueueNext()
            }

            while let maybeWS = await group.next() {
                activeCount -= 1
                if let ws = maybeWS, seenCommonDirs.insert(ws.commonGitDir).inserted {
                    results.append(ws)
                }
                enqueueNext()
            }
            return results
        }

        return discoveredWorkspaces.sorted { lhs, rhs in
            if lhs.totalDirtyFiles != rhs.totalDirtyFiles {
                return lhs.totalDirtyFiles > rhs.totalDirtyFiles
            }
            return lhs.name.localizedCaseInsensitiveCompare(rhs.name) == .orderedAscending
        }
    }

    /// How many projects a look through this folder would find. Linked worktrees belong to their project. Runs no Git.
    public static func countProjects(under path: String) -> Int {
        let root = URL(fileURLWithPath: (path as NSString).expandingTildeInPath).standardizedFileURL
        var found: [(repoURL: URL, watchedRoot: String)] = []
        scanForGitRepos(at: root, watchedRoot: root.path, currentDepth: 0, maxDepth: 4, results: &found)
        return Set(found.map { repository in
            let marker = repository.repoURL.appendingPathComponent(".git")
            guard let text = try? String(contentsOf: marker, encoding: .utf8), text.hasPrefix("gitdir:") else {
                return marker.resolvingSymlinksInPath().path
            }
            let target = text.dropFirst("gitdir:".count).trimmingCharacters(in: .whitespacesAndNewlines)
            let gitDir = URL(fileURLWithPath: target, relativeTo: repository.repoURL).resolvingSymlinksInPath()
            let parent = gitDir.deletingLastPathComponent()
            return parent.lastPathComponent == "worktrees" ? parent.deletingLastPathComponent().path : gitDir.path
        }).count
    }

    private static func scanForGitRepos(
        at url: URL,
        watchedRoot: String,
        currentDepth: Int,
        maxDepth: Int,
        results: inout [(repoURL: URL, watchedRoot: String)]
    ) {
        let fm = FileManager.default
        let gitMarker = url.appendingPathComponent(".git")
        if fm.fileExists(atPath: gitMarker.path) {
            results.append((url, watchedRoot))
            return
        }
        guard currentDepth < maxDepth else { return }

        guard let children = try? fm.contentsOfDirectory(
            at: url,
            includingPropertiesForKeys: [.isDirectoryKey, .isSymbolicLinkKey],
            options: [.skipsHiddenFiles]
        ) else {
            return
        }

        for child in children {
            let name = child.lastPathComponent
            if Self.ignoredScanDirs.contains(name) || name.hasSuffix(".app") || name.hasSuffix(".xcodeproj") || name.hasSuffix(".xcworkspace") {
                continue
            }
            guard let values = try? child.resourceValues(forKeys: [.isDirectoryKey, .isSymbolicLinkKey]),
                  values.isDirectory == true,
                  values.isSymbolicLink != true else {
                continue
            }
            scanForGitRepos(
                at: child,
                watchedRoot: watchedRoot,
                currentDepth: currentDepth + 1,
                maxDepth: maxDepth,
                results: &results
            )
        }
    }

    public func resolveWorktree(at path: String, processes: [ProcessRow] = []) async throws -> (workspace: Workspace, worktree: Worktree) {
        let expanded = (path as NSString).expandingTildeInPath
        let rawURL = URL(fileURLWithPath: expanded).resolvingSymlinksInPath()
        let fm = FileManager.default
        var isDir: ObjCBool = false
        guard fm.fileExists(atPath: rawURL.path, isDirectory: &isDir) else {
            throw DeckelError.invalidPath(rawURL.path)
        }
        let searchDir = isDir.boolValue ? rawURL : rawURL.deletingLastPathComponent()
        guard let toplevel = await resolveTopLevel(in: searchDir) else {
            throw DeckelError.notAGitRepository(searchDir.path)
        }
        let workspaces = await discoverWorkspaces(watchedRoots: [toplevel.path], processes: processes, maxDepth: 0)
        // Compared as folders, not as text, because the same folder can be spelled in different ways.
        // A near match is not good enough: a restore would then write into someone else's worktree.
        for ws in workspaces {
            if let exact = ws.worktrees.first(where: { Self.isSameFolder($0.rootPath, toplevel.path) }) {
                return (ws, exact)
            }
        }
        throw DeckelError.notAGitRepository(searchDir.path)
    }

    private static func isSameFolder(_ first: String, _ second: String) -> Bool {
        if first == second { return true }
        var a = stat(), b = stat()
        return stat(first, &a) == 0 && stat(second, &b) == 0 && a.st_dev == b.st_dev && a.st_ino == b.st_ino
    }

    private func resolveTopLevel(in dirURL: URL) async -> URL? {
        guard let res = try? await runner.runGit(
            ["rev-parse", "--show-toplevel"],
            in: dirURL,
            timeoutSeconds: 8
        ), res.succeeded else {
            return nil
        }
        let path = res.stdoutString.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !path.isEmpty else { return nil }
        return URL(fileURLWithPath: path).resolvingSymlinksInPath()
    }

    private func resolveCommonGitDir(in repoURL: URL) async -> String? {
        guard let res = try? await runner.runGit(
            ["rev-parse", "--path-format=absolute", "--git-common-dir"],
            in: repoURL,
            timeoutSeconds: 8
        ), res.succeeded else {
            return nil
        }
        let path = res.stdoutString.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !path.isEmpty else { return nil }
        return URL(fileURLWithPath: path).resolvingSymlinksInPath().path
    }

    private func resolveGitDir(in worktreeURL: URL) async -> String? {
        guard let res = try? await runner.runGit(
            ["rev-parse", "--path-format=absolute", "--git-dir"],
            in: worktreeURL,
            timeoutSeconds: 8
        ), res.succeeded else {
            return nil
        }
        let path = res.stdoutString.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !path.isEmpty else { return nil }
        return URL(fileURLWithPath: path).resolvingSymlinksInPath().path
    }

    /// The folder a submodule's Git directory points back to.
    private func configuredWorktree(gitDir: String) async -> String? {
        guard let res = try? await runner.runGit(
            ["config", "--file", gitDir + "/config", "core.worktree"],
            in: URL(fileURLWithPath: gitDir),
            timeoutSeconds: 8
        ), res.succeeded else {
            return nil
        }
        let path = res.stdoutString.trimmingCharacters(in: .newlines)
        guard !path.isEmpty else { return nil }
        return URL(fileURLWithPath: path, relativeTo: URL(fileURLWithPath: gitDir, isDirectory: true)).standardizedFileURL.path
    }

    private struct RawWorktreeEntry {
        var path: String
        var head: String?
        var branch: String?
        var isBare = false
        var isDetached = false
        var isLocked = false
        var isPrunable = false
    }

    private func listWorktrees(
        repoURL: URL,
        commonDir: String,
        processes: [ProcessRow]
    ) async -> [Worktree] {
        guard let res = try? await runner.runGit(
            ["worktree", "list", "--porcelain", "-z"],
            in: repoURL,
            timeoutSeconds: 10
        ), res.succeeded else {
            return []
        }

        var rawEntries = parseWorktreePorcelainZ(res.stdout)
        var worktrees: [Worktree] = []
        // For a submodule, or a repository whose Git folder lies elsewhere, Git lists that Git folder
        // as the main worktree instead of the folder with the files.
        if let main = rawEntries.first, !main.isBare,
           !FileManager.default.fileExists(atPath: main.path + "/.git") {
            if await resolveGitDir(in: repoURL) == commonDir {
                rawEntries[0].path = repoURL.path
            } else if let configured = await configuredWorktree(gitDir: commonDir) {
                rawEntries[0].path = configured
            } else {
                rawEntries[0].isBare = true
            }
        }

        for (index, entry) in rawEntries.enumerated() where !entry.isBare {
            let wtURL = URL(fileURLWithPath: entry.path).resolvingSymlinksInPath()
            guard FileManager.default.fileExists(atPath: wtURL.path) else { continue }
            let gitDir = await resolveGitDir(in: wtURL) ?? commonDir
            let counts = await statusCounts(in: wtURL)
            let agent = detectAgent(worktreePath: wtURL.path, processes: processes)

            let wt = Worktree(
                id: wtURL.path,
                repoID: commonDir,
                name: wtURL.lastPathComponent,
                rootPath: wtURL.path,
                gitDir: gitDir,
                commonDir: commonDir,
                branch: entry.branch,
                headOID: entry.head,
                isMain: index == 0,
                isDetached: entry.isDetached,
                isLocked: entry.isLocked,
                isPrunable: entry.isPrunable,
                stagedCount: counts.staged,
                unstagedCount: counts.unstaged,
                untrackedCount: counts.untracked,
                conflictSeverity: .none,
                detectedAgent: agent,
                lastActivity: latestModificationDate(in: wtURL)
            )
            worktrees.append(wt)
        }
        return worktrees
    }

    private func parseWorktreePorcelainZ(_ data: Data) -> [RawWorktreeEntry] {
        let tokens = data.split(separator: 0, omittingEmptySubsequences: false).map {
            String(decoding: $0, as: UTF8.self)
        }
        var entries: [RawWorktreeEntry] = []
        var current: RawWorktreeEntry?

        for token in tokens {
            if token.isEmpty {
                if let built = current {
                    entries.append(built)
                    current = nil
                }
                continue
            }
            if token.hasPrefix("worktree ") {
                if let built = current {
                    entries.append(built)
                }
                current = RawWorktreeEntry(path: String(token.dropFirst("worktree ".count)))
            } else if token.hasPrefix("HEAD ") {
                let oid = String(token.dropFirst("HEAD ".count))
                if !oid.allSatisfy({ $0 == "0" }) {
                    current?.head = oid
                }
            } else if token.hasPrefix("branch ") {
                let ref = String(token.dropFirst("branch ".count))
                current?.branch = ref.hasPrefix("refs/heads/") ? String(ref.dropFirst("refs/heads/".count)) : ref
            } else if token == "bare" {
                current?.isBare = true
            } else if token == "detached" {
                current?.isDetached = true
            } else if token == "locked" || token.hasPrefix("locked ") {
                current?.isLocked = true
            } else if token == "prunable" || token.hasPrefix("prunable ") {
                current?.isPrunable = true
            }
        }
        if let built = current {
            entries.append(built)
        }
        return entries
    }

    private func statusCounts(in worktreeURL: URL) async -> (staged: Int, unstaged: Int, untracked: Int) {
        guard let res = try? await runner.runGit(
            ["status", "--porcelain=v2", "-z", "--untracked-files=all"],
            in: worktreeURL,
            timeoutSeconds: 10
        ), res.succeeded else {
            return (0, 0, 0)
        }
        let parsed = parsePorcelainV2Status(res.stdout)
        return (parsed.stagedPaths.count, parsed.unstagedPaths.count, parsed.untrackedPaths.count)
    }

    struct PorcelainStatus {
        var stagedPaths: Set<String> = []
        var unstagedPaths: Set<String> = []
        var untrackedPaths: Set<String> = []
        /// Former names of renamed files. They count as changed, but not as extra files.
        var renamedFrom: Set<String> = []
        /// A merge is under way, and Git could not decide in these.
        var unmergedPaths: Set<String> = []

        var allDirtyPaths: Set<String> {
            stagedPaths.union(unstagedPaths).union(untrackedPaths).union(renamedFrom)
        }
    }

    nonisolated func parsePorcelainV2Status(_ data: Data) -> PorcelainStatus {
        var result = PorcelainStatus()
        let tokens = data.split(separator: 0, omittingEmptySubsequences: true).map {
            String(decoding: $0, as: UTF8.self)
        }
        var idx = 0
        while idx < tokens.count {
            let entry = tokens[idx]
            if entry.hasPrefix("? ") {
                result.untrackedPaths.insert(String(entry.dropFirst(2)))
                idx += 1
            } else if entry.hasPrefix("1 ") {
                // 1 XY sub mH mI mW hH hI path
                let fields = entry.split(separator: " ", maxSplits: 8, omittingEmptySubsequences: false)
                if fields.count == 9 {
                    let xy = Array(fields[1])
                    let path = String(fields[8])
                    if xy.count == 2 {
                        if xy[0] != "." { result.stagedPaths.insert(path) }
                        if xy[1] != "." { result.unstagedPaths.insert(path) }
                    }
                }
                idx += 1
            } else if entry.hasPrefix("2 ") {
                // 2 XY sub mH mI mW hH hI Xscore path\0origPath
                let fields = entry.split(separator: " ", maxSplits: 9, omittingEmptySubsequences: false)
                if fields.count == 10 {
                    let xy = Array(fields[1])
                    let path = String(fields[9])
                    if xy.count == 2 {
                        if xy[0] != "." { result.stagedPaths.insert(path) }
                        if xy[1] != "." { result.unstagedPaths.insert(path) }
                    }
                }
                if idx + 1 < tokens.count { result.renamedFrom.insert(tokens[idx + 1]) }
                idx += 2
            } else if entry.hasPrefix("u ") {
                let fields = entry.split(separator: " ", maxSplits: 10, omittingEmptySubsequences: false)
                if fields.count == 11 {
                    let path = String(fields[10])
                    result.stagedPaths.insert(path)
                    result.unstagedPaths.insert(path)
                    result.unmergedPaths.insert(path)
                }
                idx += 1
            } else {
                idx += 1
            }
        }
        return result
    }

    private func detectAgent(worktreePath: String, processes: [ProcessRow]) -> AgentKind? {
        for proc in processes {
            guard let cwd = proc.cwd,
                  cwd == worktreePath || cwd.hasPrefix(worktreePath + "/") else { continue }
            switch proc.toolLabel {
            case "claude": return .claudeCode
            case "codex": return .codex
            case "antigravity": return .antigravity
            case "cursor": return .cursor
            case "aider": return .aider
            default: continue
            }
        }
        let fm = FileManager.default
        if fm.fileExists(atPath: (worktreePath as NSString).appendingPathComponent(".claude")) {
            return .claudeCode
        }
        if fm.fileExists(atPath: (worktreePath as NSString).appendingPathComponent(".codex")) {
            return .codex
        }
        if fm.fileExists(atPath: (worktreePath as NSString).appendingPathComponent(".cursor")) {
            return .cursor
        }
        if fm.fileExists(atPath: (worktreePath as NSString).appendingPathComponent(".aider.chat.history.md")) {
            return .aider
        }
        return nil
    }

    private func latestModificationDate(in url: URL) -> Date? {
        try? FileManager.default.attributesOfItem(atPath: url.path)[.modificationDate] as? Date
    }

    // MARK: - Conflict Radar (Amber Path Overlap + Red In-Memory git merge-tree)

    /// With `changed`, only pairs in which one of these worktrees is. The others cannot be different from the last time.
    public func computeConflictRadar(workspaces: [Workspace], changed: Set<String>? = nil) async -> [ConflictItem] {
        var conflicts: [ConflictItem] = []

        for workspace in workspaces {
            let activeWorktrees = workspace.worktrees.filter { !$0.isPrunable }
            guard activeWorktrees.count >= 2 else { continue }

            let scratch = RadarScratch(commonGitDir: workspace.commonGitDir)
            defer { scratch?.remove() }
            // One snapshot per worktree is enough for all of its pairs.
            var snapshots: [String: String?] = [:]
            var dirtyPaths: [String: Set<String>] = [:]
            for worktree in activeWorktrees where Self.mergeUnderWay(in: worktree).isEmpty {
                dirtyPaths[worktree.id] = await uncommittedPaths(in: worktree)
            }

            for i in 0..<(activeWorktrees.count - 1) {
                for j in (i + 1)..<activeWorktrees.count {
                    let wtA = activeWorktrees[i]
                    let wtB = activeWorktrees[j]
                    if let changed, !changed.contains(wtA.id), !changed.contains(wtB.id) { continue }
                    let base = await mergeBase(wtA, wtB)
                    let pathsA = await committedPaths(in: wtA, since: base).union(dirtyPaths[wtA.id] ?? [])
                    let pathsB = await committedPaths(in: wtB, since: base).union(dirtyPaths[wtB.id] ?? [])
                    guard !pathsA.isEmpty, !pathsB.isEmpty else { continue }
                    let overlap = Self.overlappingPaths(pathsA, pathsB)

                    // Only Git knows for sure: a renamed folder can conflict without any path in common.
                    var outcome = MergeTreeOutcome.indeterminate
                    for worktree in [wtA, wtB] where snapshots[worktree.id] == nil {
                        let commit = await createEphemeralSnapshotCommit(worktree: worktree, scratch: scratch)
                        snapshots[worktree.id] = .some(commit)
                    }
                    if let scratch, let commitA = snapshots[wtA.id] ?? nil, let commitB = snapshots[wtB.id] ?? nil {
                        outcome = await mergeInMemory(commitA, commitB, in: wtA.rootURL, scratch: scratch)
                    }
                    if let item = conflictItem(workspace: workspace, wtA: wtA, wtB: wtB, overlap: overlap, outcome: outcome) {
                        conflicts.append(item)
                    }
                }
            }
        }

        return conflicts.sorted { lhs, rhs in
            if lhs.severity != rhs.severity {
                return lhs.severity > rhs.severity
            }
            return lhs.paths.count > rhs.paths.count
        }
    }

    /// Paths changed on both sides, including a file on one side that is a folder on the other.
    private static func overlappingPaths(_ first: Set<String>, _ second: Set<String>) -> [String] {
        var overlap = first.intersection(second)
        for (paths, others) in [(first, second), (second, first)] {
            for path in paths {
                var parent = (path as NSString).deletingLastPathComponent
                while !parent.isEmpty {
                    if others.contains(parent) { overlap.insert(path) }
                    parent = (parent as NSString).deletingLastPathComponent
                }
            }
        }
        return overlap.sorted()
    }

    private func mergeBase(_ wtA: Worktree, _ wtB: Worktree) async -> String? {
        guard let headA = wtA.headOID, let headB = wtB.headOID,
              let res = try? await runner.runGit(["merge-base", headA, headB], in: wtA.rootURL, timeoutSeconds: 8),
              res.succeeded else { return nil }
        let candidate = res.stdoutString.trimmingCharacters(in: .whitespacesAndNewlines)
        return candidate.isEmpty ? nil : candidate
    }

    private func conflictItem(
        workspace: Workspace,
        wtA: Worktree,
        wtB: Worktree,
        overlap: [String],
        outcome: MergeTreeOutcome
    ) -> ConflictItem? {
        if case .conflicted = outcome {} else if overlap.isEmpty { return nil }

        let id = "\(workspace.id)|\(wtA.id)|\(wtB.id)"
        switch outcome {
        case .conflicted(let conflictedPaths):
            let displayPaths = conflictedPaths.isEmpty ? overlap : conflictedPaths.sorted()
            return ConflictItem(
                id: id,
                repoID: workspace.id,
                repoName: workspace.name,
                worktreeAID: wtA.id,
                worktreeAName: wtA.name,
                worktreeABranch: wtA.displayBranch,
                worktreeBID: wtB.id,
                worktreeBName: wtB.name,
                worktreeBBranch: wtB.displayBranch,
                severity: .mergeConflict,
                paths: displayPaths,
                summary: "Real merge conflict on \(displayPaths.count) file\(displayPaths.count == 1 ? "" : "s") verified by in-memory git merge-tree.",
                joinablePaths: overlap.filter { !displayPaths.contains($0) }
            )
        case .cleanMerge:
            return ConflictItem(
                id: id,
                repoID: workspace.id,
                repoName: workspace.name,
                worktreeAID: wtA.id,
                worktreeAName: wtA.name,
                worktreeABranch: wtA.displayBranch,
                worktreeBID: wtB.id,
                worktreeBName: wtB.name,
                worktreeBBranch: wtB.displayBranch,
                severity: .overlap,
                paths: overlap,
                summary: "Overlapping edits on \(overlap.count) file\(overlap.count == 1 ? "" : "s") (clean auto-merge)."
            )
        case .indeterminate:
            return ConflictItem(
                id: id,
                repoID: workspace.id,
                repoName: workspace.name,
                worktreeAID: wtA.id,
                worktreeAName: wtA.name,
                worktreeABranch: wtA.displayBranch,
                worktreeBID: wtB.id,
                worktreeBName: wtB.name,
                worktreeBBranch: wtB.displayBranch,
                severity: .reviewRequired,
                paths: overlap,
                summary: "Overlapping edits on \(overlap.count) file\(overlap.count == 1 ? "" : "s") that Git could not test-merge."
            )
        }
    }

    private func committedPaths(in worktree: Worktree, since base: String?) async -> Set<String> {
        guard let base, let head = worktree.headOID, base != head,
              let res = try? await runner.runGit(
                  ["diff-tree", "-r", "--name-only", "--no-renames", "-z", base, head],
                  in: worktree.rootURL,
                  timeoutSeconds: 30
              ), res.succeeded else { return [] }
        return Set(res.stdout.split(separator: 0).map { String(decoding: $0, as: UTF8.self) })
    }

    private func uncommittedPaths(in worktree: Worktree) async -> Set<String> {
        guard let res = try? await runner.runGit(
            ["status", "--porcelain=v2", "-z", "--untracked-files=all"],
            in: worktree.rootURL,
            timeoutSeconds: 30
        ), res.succeeded else { return [] }
        let status = parsePorcelainV2Status(res.stdout)
        let heaps = FileHeaps(among: status.untrackedPaths, below: worktree.rootPath)
        return heaps.isEmpty ? status.allDirtyPaths : status.allDirtyPaths.filter { !heaps.contains($0) }
    }

    enum MergeTreeOutcome {
        case cleanMerge
        case conflicted([String])
        case indeterminate
    }

    /// A throwaway object store on top of the repository's own, so that nothing is written into it.
    struct RadarScratch: Sendable {
        let folder: URL
        let objects: URL

        init?(commonGitDir: String) {
            folder = FileManager.default.temporaryDirectory.appendingPathComponent("deckel-radar-\(UUID().uuidString)", isDirectory: true)
            objects = folder.appendingPathComponent("objects", isDirectory: true)
            let info = objects.appendingPathComponent("info", isDirectory: true)
            do {
                try FileManager.default.createDirectory(at: info, withIntermediateDirectories: true)
                try Data((commonGitDir + "/objects\n").utf8).write(to: info.appendingPathComponent("alternates"))
            } catch {
                try? FileManager.default.removeItem(at: folder)
                return nil
            }
        }

        func remove() { try? FileManager.default.removeItem(at: folder) }
    }

    func mergeInMemory(_ commitA: String, _ commitB: String, in directory: URL, scratch: RadarScratch) async -> MergeTreeOutcome {
        // The commits have the real HEADs as parents, so Git finds the right merge base itself.
        guard let mergeRes = try? await runner.runGit(
            ["merge-tree", "--write-tree", "--name-only", "-z", "--allow-unrelated-histories", commitA, commitB],
            in: directory,
            extraEnvironment: ["GIT_OBJECT_DIRECTORY": scratch.objects.path],
            timeoutSeconds: 30
        ) else {
            return .indeterminate
        }

        if mergeRes.exitCode == 0 {
            return .cleanMerge
        }
        if mergeRes.exitCode == 1 {
            // Output format for `git merge-tree --write-tree --name-only -z`:
            // <tree-oid>\0<path1>\0<path2>\0\0<informational messages>\0
            let rawChunks = mergeRes.stdout.split(separator: 0, omittingEmptySubsequences: false)
            var conflictedPaths: [String] = []
            if rawChunks.count > 1 {
                for chunk in rawChunks.dropFirst() {
                    if chunk.isEmpty { break } // double NUL ends path list
                    let path = String(decoding: chunk, as: UTF8.self)
                    if !path.isEmpty {
                        conflictedPaths.append(path)
                    }
                }
            }
            return .conflicted(conflictedPaths)
        }
        return .indeterminate
    }

    /// The commits that a merge under way in this folder takes in.
    static func mergeUnderWay(in worktree: Worktree) -> [String] {
        let told = try? String(contentsOfFile: worktree.gitDir + "/MERGE_HEAD", encoding: .utf8)
        return told?.split(whereSeparator: \.isNewline).map(String.init) ?? []
    }

    /// In the middle of a merge the files belong to nobody yet. Then the folder counts as it was before it.
    func createEphemeralSnapshotCommit(worktree: Worktree, scratch: RadarScratch?) async -> String? {
        if let head = worktree.headOID, !Self.mergeUnderWay(in: worktree).isEmpty { return head }
        guard let scratch,
              let treeOID = try? await checkpointService.currentWorktreeTreeOID(
                  worktree: worktree, objectDirectory: scratch.objects, withoutHeaps: true
              )
        else { return nil }
        var commitArgs = ["commit-tree", treeOID]
        if let head = worktree.headOID {
            commitArgs.append(contentsOf: ["-p", head])
        }
        commitArgs.append(contentsOf: ["-m", "ephemeral radar snapshot"])
        guard let commitRes = try? await runner.runGit(commitArgs, in: worktree.rootURL, extraEnvironment: [
            "GIT_OBJECT_DIRECTORY": scratch.objects.path,
            "GIT_AUTHOR_NAME": "Deckel Radar",
            "GIT_AUTHOR_EMAIL": "deckel@oovra.local",
            "GIT_COMMITTER_NAME": "Deckel Radar",
            "GIT_COMMITTER_EMAIL": "deckel@oovra.local",
        ], timeoutSeconds: 10), commitRes.succeeded else {
            return nil
        }
        return commitRes.stdoutString.trimmingCharacters(in: .whitespacesAndNewlines)
    }

    // MARK: - Diff Loading

    public func loadDiffFiles(for worktree: Worktree) async throws -> [DiffFile] {
        let approvalsList = (try? await store.listApprovals(worktreeID: worktree.id)) ?? []
        let approvalIDs = Set(approvalsList.map(\.id))

        async let workingTask = diffOutput([], in: worktree)
        async let stagedTask = diffOutput(["--cached"], in: worktree)
        async let statusTask = runner.runGit(
            ["status", "--porcelain=v2", "-z", "--untracked-files=all"],
            in: worktree.rootURL,
            timeoutSeconds: 60
        )

        let (working, staged, statusRes) = try await (workingTask, stagedTask, statusTask)

        var files: [DiffFile] = []
        for (output, layer) in [(working, DiffLayer.working), (staged, DiffLayer.staged)] {
            files += DiffParser.parseUnifiedDiff(output, layer: layer, worktreeID: worktree.id, approvals: approvalIDs)
        }
        if statusRes.succeeded {
            let status = parsePorcelainV2Status(statusRes.stdout)
            for relPath in status.untrackedPaths.sorted() {
                let fullURL = worktree.rootURL.appendingPathComponent(relPath)
                let diffFile = DiffParser.makeUntrackedDiffFile(
                    relativePath: relPath,
                    fileURL: fullURL,
                    worktreeID: worktree.id,
                    approvals: approvalIDs
                )
                files.append(diffFile)
            }
        }

        return files
    }

    /// The diff in one fixed form, whatever the user's own diff settings are.
    private func diffOutput(_ options: [String], in worktree: Worktree) async throws -> Data {
        let result = try await runner.runGit(
            ["-c", "core.quotePath=false", "diff"] + options + [
                "--no-ext-diff", "--no-textconv", "--no-color", "--full-index", "-U3", "--inter-hunk-context=0", "-M",
                "--src-prefix=a/", "--dst-prefix=b/", "--submodule=short", "--no-relative",
            ],
            in: worktree.rootURL,
            timeoutSeconds: 60,
            maxOutputBytes: 256 * 1024 * 1024
        )
        // An empty list would look like "nothing changed", so a failure has to be reported.
        if result.timedOut { throw DeckelError.commandTimedOut(executable: "git diff", timeoutSeconds: 60) }
        guard result.succeeded, !result.outputTruncated else {
            throw DeckelError.commandFailed(executable: "git diff", exitCode: result.exitCode, stderr: result.stderrString)
        }
        return result.stdout
    }

    // MARK: - Per-Hunk & Per-File Stage / Unstage / Revert / Approve

    /// Stages a single hunk cleanly using `git apply --cached` on a private temporary copy of the Git index,
    /// then verifies no concurrent index modification occurred before publishing atomically.
    public func stageHunk(worktree: Worktree, file: DiffFile, hunk: DiffHunk) async throws {
        guard file.layer == .working else {
            throw DeckelError.patchConflict("Only unstaged working-tree hunks can be staged.")
        }
        let patchData = DiffParser.buildSingleHunkPatch(file: file, hunk: hunk)
        try await applyCachedPatchViaTempIndex(worktree: worktree, patchData: patchData, reverse: false)
    }

    /// Unstages a single hunk cleanly using `git apply --cached -R` on a private temporary copy of the Git index,
    /// preserving all other staged hunks and the live working file.
    public func unstageHunk(worktree: Worktree, file: DiffFile, hunk: DiffHunk) async throws {
        guard file.layer == .staged else {
            throw DeckelError.patchConflict("Only staged hunks can be unstaged.")
        }
        let patchData = DiffParser.buildSingleHunkPatch(file: file, hunk: hunk)
        try await applyCachedPatchViaTempIndex(worktree: worktree, patchData: patchData, reverse: true)
    }

    public func stageFile(worktree: Worktree, path: String) async throws {
        try await mutateTempIndexAndPublish(worktree: worktree) { tempIndexPath in
            let res = try await self.runner.runGit(
                ["add", "--", path],
                in: worktree.rootURL,
                extraEnvironment: ["GIT_INDEX_FILE": tempIndexPath]
            )
            guard res.succeeded else {
                throw DeckelError.commandFailed(executable: "git add", exitCode: res.exitCode, stderr: res.stderrString)
            }
        }
    }

    public func unstageFile(worktree: Worktree, path: String) async throws {
        try await unstage([path], in: worktree)
    }

    /// Unstages a file, and for a rename the old name along with the new one.
    public func unstageFile(worktree: Worktree, file: DiffFile) async throws {
        try await unstage([file.path] + (file.oldPath.map { [$0] } ?? []), in: worktree)
    }

    private func unstage(_ paths: [String], in worktree: Worktree) async throws {
        try await mutateTempIndexAndPublish(worktree: worktree) { tempIndexPath in
            // Without "HEAD" this also works before the first commit.
            let res = try await self.runner.runGit(
                ["reset", "-q", "--"] + paths,
                in: worktree.rootURL,
                extraEnvironment: ["GIT_INDEX_FILE": tempIndexPath]
            )
            guard res.succeeded else {
                throw DeckelError.commandFailed(executable: "git reset", exitCode: res.exitCode, stderr: res.stderrString)
            }
        }
    }

    /// Reverts a single working-tree hunk after sealing a verified `preRevert` safety checkpoint.
    public func revertHunk(worktree: Worktree, file: DiffFile, hunk: DiffHunk) async throws -> Checkpoint {
        guard file.layer == .working else {
            throw DeckelError.patchConflict("Unstage this hunk before reverting working-tree edits.")
        }
        let safety = try await checkpointService.capture(
            worktree: worktree,
            trigger: .preRevert,
            label: "Safety backup before reverting hunk in \(file.path)",
            isPinned: false
        )

        let patchData = DiffParser.buildSingleHunkPatch(file: file, hunk: hunk)
        let checkRes = try await runner.runGit(
            ["apply", "--check", "-R", "--whitespace=nowarn", "-"],
            in: worktree.rootURL,
            stdinData: patchData
        )
        guard checkRes.succeeded else {
            throw DeckelError.patchConflict(checkRes.stderrString)
        }

        let applyRes = try await runner.runGit(
            ["apply", "-R", "--whitespace=nowarn", "-"],
            in: worktree.rootURL,
            stdinData: patchData
        )
        guard applyRes.succeeded else {
            throw DeckelError.patchConflict(applyRes.stderrString)
        }
        return safety
    }

    /// Reverts an entire file after sealing a verified `preRevert` safety checkpoint.
    /// A file that Git has no earlier version of is moved to quarantine.
    public func revertFile(worktree: Worktree, file: DiffFile) async throws -> Checkpoint {
        guard !file.path.hasSuffix("/") else {
            throw DeckelError.invalidPath("\(file.path) is a separate Git repository, so Deckel leaves it alone")
        }
        let safety = try await checkpointService.capture(
            worktree: worktree,
            trigger: .preRevert,
            label: "Safety backup before reverting \(file.path)",
            isPinned: false
        )
        let paths = [file.path] + (file.oldPath.map { [$0] } ?? [])
        // "Added" in the working layer means marked with `git add --intent-to-add`.
        if file.layer == .staged || (file.layer == .working && file.status == .added) {
            try await unstage(paths, in: worktree)
        }

        let known = try await runner.runGit(["ls-files", "-z", "--"] + paths, in: worktree.rootURL)
        guard known.succeeded else {
            throw DeckelError.commandFailed(executable: "git ls-files", exitCode: known.exitCode, stderr: known.stderrString)
        }
        let tracked = Set(known.stdout.split(separator: 0).map { String(decoding: $0, as: UTF8.self) })
        for path in paths where !tracked.contains(path) {
            let liveURL = worktree.rootURL.appendingPathComponent(path)
            guard (try? FileManager.default.attributesOfItem(atPath: liveURL.path)) != nil else { continue }
            let target = await store.quarantineDirectoryURL
                .appendingPathComponent(UUID().uuidString, isDirectory: true)
                .appendingPathComponent(path)
            try FileManager.default.createDirectory(at: target.deletingLastPathComponent(), withIntermediateDirectories: true)
            try FileManager.default.moveItem(at: liveURL, to: target)
        }
        if !tracked.isEmpty {
            let res = try await runner.runGit(["checkout", "-q", "--"] + tracked.sorted(), in: worktree.rootURL)
            guard res.succeeded else {
                throw DeckelError.commandFailed(executable: "git checkout", exitCode: res.exitCode, stderr: res.stderrString)
            }
        }
        return safety
    }

    public func setHunkApproved(worktree: Worktree, hunk: DiffHunk, approved: Bool) async throws {
        let approval = Approval(
            worktreeID: worktree.id,
            path: hunk.filePath,
            layer: hunk.layer,
            oldBlobOID: hunk.oldBlobOID,
            newBlobOID: hunk.newBlobOID,
            hunkHash: hunk.hunkHash
        )
        if approved {
            try await store.saveApproval(approval)
        } else {
            try await store.deleteApproval(id: approval.id)
        }
    }

    public func approveAllHunks(worktree: Worktree, file: DiffFile) async throws {
        for hunk in file.hunks {
            try await setHunkApproved(worktree: worktree, hunk: hunk, approved: true)
        }
    }

    // MARK: - Temp-Index Safe Mutation Engine

    private func applyCachedPatchViaTempIndex(
        worktree: Worktree,
        patchData: Data,
        reverse: Bool
    ) async throws {
        try await mutateTempIndexAndPublish(worktree: worktree) { tempIndexPath in
            let env = ["GIT_INDEX_FILE": tempIndexPath]
            var checkArgs = ["apply", "--cached", "--check", "--whitespace=nowarn"]
            var applyArgs = ["apply", "--cached", "--whitespace=nowarn"]
            if reverse {
                checkArgs.append("-R")
                applyArgs.append("-R")
            }
            checkArgs.append("-")
            applyArgs.append("-")

            let checkRes = try await self.runner.runGit(checkArgs, in: worktree.rootURL, extraEnvironment: env, stdinData: patchData)
            guard checkRes.succeeded else {
                throw DeckelError.patchConflict(checkRes.stderrString)
            }

            let applyRes = try await self.runner.runGit(applyArgs, in: worktree.rootURL, extraEnvironment: env, stdinData: patchData)
            guard applyRes.succeeded else {
                throw DeckelError.patchConflict(applyRes.stderrString)
            }
        }
    }

    private func mutateTempIndexAndPublish(
        worktree: Worktree,
        mutate: @Sendable (String) async throws -> Void
    ) async throws {
        try await IndexPublisher.update(worktree: worktree, prepare: mutate)
    }
}
