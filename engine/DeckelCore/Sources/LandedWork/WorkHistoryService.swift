import CommandRunner
import DeckelModel
import Foundation
import GitWorkspace

/// Reads the commits behind a landed report. The check itself compares content and does not need them,
/// but people know their work by its commits and by the time it was merged. It only reads.
public struct WorkHistoryService: Sendable {
    private let runner: CommandRunner

    public init(runner: CommandRunner = .shared) { self.runner = runner }

    private struct MainlineCommit {
        var commit: LandedCommit
        var parents: [String]
        var paths: Set<String>
    }

    private static let format = "%H%x00%P%x00%an%x00%ct%x00%s"

    // MARK: - Origins

    public func history(workspace: Workspace, report: LandedReport, sinceDays: Int = 30, timeLimitSeconds: Double = 30) async throws -> WorkHistory {
        let git = GitReader(runner: runner, directory: LandedWorkService.directory(of: workspace), deadline: Date().addingTimeInterval(timeLimitSeconds))
        let target = report.targetCommit.oid
        let mainline = try await self.mainline(git, target: target, sinceDays: sinceDays)
        var mergeOf: [String: LandedCommit] = [:]
        for entry in mainline where entry.parents.count > 1 {
            for side in entry.parents.dropFirst() where mergeOf[side] == nil { mergeOf[side] = entry.commit }
        }

        var origins: [String: WorkOrigin] = [:]
        var claimed: Set<String> = []
        for source in report.sources {
            guard let tip = source.tipOID else { continue }
            let origin: WorkOrigin?
            switch source.kind {
            case .worktree, .branch: origin = try await self.origin(git, source: source, tip: tip, target: target, mainline: mainline, mergeOf: mergeOf)
            case .mergedBranch: origin = try await mergedOrigin(git, tip: tip, merge: mergeOf[tip])
            case .droppedCommits: origin = Self.origin(try await commits(git, [tip, "--not", target]), landedBy: nil)
            case .stash, .checkpoint: origin = Self.origin(try await commits(git, [tip, "--max-count=1"], merges: true), landedBy: nil)
            case .targetCommits: origin = nil
            }
            guard let origin else { continue }
            origins[source.id] = origin
            if let landing = origin.landedBy { claimed.insert(landing.oid) }
        }
        return WorkHistory(
            origins: origins,
            directCommits: mainline.filter { $0.parents.count < 2 && !claimed.contains($0.commit.oid) }.map(\.commit),
            lastMerge: mainline.first { $0.parents.count > 1 }?.commit
        )
    }

    private func origin(
        _ git: GitReader, source: LandedSource, tip: String, target: String, mainline: [MainlineCommit], mergeOf: [String: LandedCommit]
    ) async throws -> WorkOrigin? {
        let open = try await commits(git, [tip, "--not", target])
        if open.isEmpty {
            // Everything is in the target. A branch that never had commits of its own has no merge either.
            var merge = mergeOf[tip]
            if merge == nil, !mainline.contains(where: { $0.commit.oid == tip }) {
                let after = Set(try await git.lines(["rev-list", "--ancestry-path", "\(tip)..\(target)"]))
                merge = mainline.last { after.contains($0.commit.oid) }.flatMap { $0.parents.count > 1 ? $0.commit : nil }
            }
            guard merge != nil else { return nil }
            return try await mergedOrigin(git, tip: tip, merge: merge)
        }
        guard source.counts.outstanding == 0, source.counts.total > 0, let last = open.first else { return Self.origin(open, landedBy: nil) }
        // The content is in the target under other commits. A squash commit is the first later one that touches all of its files.
        guard let fork = try await git.line(["merge-base", tip, target]) else { return Self.origin(open, landedBy: nil) }
        let paths = Set(GitReader.splitNUL(try await git.data(["diff-tree", "-r", "--name-only", "--no-renames", "-z", fork, tip])))
        let landing = paths.isEmpty ? nil : mainline.last { $0.commit.date >= last.date && $0.parents.count < 2 && $0.paths.isSuperset(of: paths) }
        return Self.origin(open, landedBy: landing?.commit)
    }

    private func mergedOrigin(_ git: GitReader, tip: String, merge: LandedCommit?) async throws -> WorkOrigin? {
        guard let merge else { return Self.origin(try await commits(git, [tip, "--max-count=1"]), landedBy: nil) }
        return Self.origin(try await commits(git, [tip, "--not", "\(merge.oid)^1"]), landedBy: merge)
    }

    private static func origin(_ commits: [LandedCommit], landedBy: LandedCommit?) -> WorkOrigin {
        WorkOrigin(commitCount: commits.count, first: commits.last, last: commits.first, landedBy: landedBy)
    }

    private func commits(_ git: GitReader, _ range: [String], merges: Bool = false) async throws -> [LandedCommit] {
        let result = try await git.run(["log", "-z", "--topo-order", "--format=\(Self.format)", "--max-count=500"] + (merges ? [] : ["--no-merges"]) + range + ["--"])
        // A branch that was deleted in the meantime is no reason to give up on the others.
        guard result.succeeded else { return [] }
        return Self.records(result.stdout).map(\.commit)
    }

    private func mainline(_ git: GitReader, target: String, sinceDays: Int) async throws -> [MainlineCommit] {
        // The marker sets the commit apart from the paths that follow it.
        let output = try await git.data([
            "log", "-z", "--first-parent", "--diff-merges=off", "--name-only", "--no-renames", "--format=%x01\(Self.format)",
            "--since=\(sinceDays).days.ago", "--max-count=2000", target, "--",
        ])
        var result: [MainlineCommit] = []
        for chunk in output.split(separator: 0x01) {
            // <commit> NUL <parents> NUL <author> NUL <time> NUL <subject> NUL, then a line break and the paths, each closed by NUL.
            let fields = chunk.split(separator: 0, omittingEmptySubsequences: false).map { String(decoding: $0, as: UTF8.self) }
            guard fields.count >= 5, let record = Self.record(Array(fields.prefix(5))) else { continue }
            let paths = fields.dropFirst(5).map { $0.trimmingCharacters(in: .newlines) }.filter { !$0.isEmpty }
            result.append(MainlineCommit(commit: record.commit, parents: record.parents, paths: Set(paths)))
        }
        return result
    }

    private static func records(_ data: Data) -> [(commit: LandedCommit, parents: [String])] {
        let fields = data.split(separator: 0, omittingEmptySubsequences: false).map { String(decoding: $0, as: UTF8.self) }
        return stride(from: 0, to: fields.count - 4, by: 5).compactMap { record(Array(fields[$0..<$0 + 5])) }
    }

    private static func record(_ fields: [String]) -> (commit: LandedCommit, parents: [String])? {
        guard fields.count == 5, let time = Double(fields[3]) else { return nil }
        return (
            LandedCommit(oid: fields[0], subject: fields[4], author: fields[2], date: Date(timeIntervalSince1970: time)),
            fields[1].split(separator: " ").map(String.init)
        )
    }

    // MARK: - One branch

    /// Tries the merge in a scratch folder. Nothing in the repository changes.
    public func branchDetail(workspace: Workspace, tip: String, target: String, timeLimitSeconds: Double = 20) async throws -> BranchDetail {
        let directory = LandedWorkService.directory(of: workspace)
        let scratch = try LandedWorkService.scratchObjects(for: workspace)
        defer { try? FileManager.default.removeItem(at: scratch.folder) }
        let git = GitReader(
            runner: runner, directory: directory, environment: ["GIT_OBJECT_DIRECTORY": scratch.objects.path],
            deadline: Date().addingTimeInterval(timeLimitSeconds)
        )
        let commits = try await countedCommits(git, [tip, "--not", target])
        let ahead = Int(try await git.line(["rev-list", "--count", target, "--not", tip, "--"]) ?? "") ?? 0
        var total = (added: 0, removed: 0)
        if let fork = try await git.line(["merge-base", tip, target]) {
            let stat = try await git.data(["diff-tree", "-r", "--numstat", "--no-renames", "-z", fork, tip])
            total = Self.numstat(GitReader.splitNUL(stat)[...])
        }

        let attempt = try await git.run(["merge-tree", "--write-tree", "--name-only", "-z", "--messages", target, tip])
        let merge: BranchDetail.Merge
        switch attempt.exitCode {
        case 0: merge = .clean
        case 1: merge = .conflict(paths: GitWorkspaceService.conflictPaths(attempt.stdout))
        default: merge = .unknown
        }
        return BranchDetail(commits: commits, additions: total.added, deletions: total.removed, targetAhead: ahead, merge: merge)
    }

    /// The commits between two points, newest first, whether or not the target has them. Without `start`, everything up to `tip`.
    public func commits(workspace: Workspace, from start: String?, to tip: String, timeLimitSeconds: Double = 20) async throws -> [BranchDetail.Commit] {
        let git = GitReader(runner: runner, directory: LandedWorkService.directory(of: workspace), deadline: Date().addingTimeInterval(timeLimitSeconds))
        return try await countedCommits(git, [tip] + (start.map { ["--not", $0] } ?? []))
    }

    private func countedCommits(_ git: GitReader, _ range: [String]) async throws -> [BranchDetail.Commit] {
        let output = try await git.data(
            ["log", "-z", "--no-merges", "--topo-order", "--numstat", "--no-renames", "--format=%x01\(Self.format)", "--max-count=500"] + range + ["--"]
        )
        return output.split(separator: 0x01).compactMap { chunk in
            let fields = chunk.split(separator: 0, omittingEmptySubsequences: false).map { String(decoding: $0, as: UTF8.self) }
            guard fields.count >= 5, let record = Self.record(Array(fields.prefix(5))) else { return nil }
            let (added, removed) = Self.numstat(fields.dropFirst(5))
            return BranchDetail.Commit(commit: record.commit, additions: added, deletions: removed)
        }
    }

    /// Everything a branch changed since it left the target, for reading only.
    public func branchDiff(workspace: Workspace, tip: String, target: String, timeLimitSeconds: Double = 20) async throws -> [DiffFile] {
        let git = GitReader(runner: runner, directory: LandedWorkService.directory(of: workspace), deadline: Date().addingTimeInterval(timeLimitSeconds))
        guard let fork = try await git.line(["merge-base", tip, target]) else { return [] }
        return try await git.diff(fork, tip, options: ["-M"])
    }

    /// Lines such as `12\t3\tpath`. Binary files show dashes and count as nothing.
    private static func numstat(_ lines: ArraySlice<String>) -> (added: Int, removed: Int) {
        var result = (added: 0, removed: 0)
        for line in lines {
            let fields = line.trimmingCharacters(in: .newlines).split(separator: "\t", maxSplits: 2)
            guard fields.count == 3, let added = Int(fields[0]), let removed = Int(fields[1]) else { continue }
            result.added += added
            result.removed += removed
        }
        return result
    }
}
