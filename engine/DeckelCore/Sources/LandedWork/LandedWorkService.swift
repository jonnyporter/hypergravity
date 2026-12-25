import CheckpointKit
import CommandRunner
import DeckelModel
import Foundation
import GitWorkspace
import LocalStore

public struct LandedOptions: Sendable, Equatable {
    /// Branch or commit to compare with. Nil picks the repository's main branch.
    public var target: String?
    /// Only these branches or worktrees. Empty means everything.
    public var sources: [String]
    /// How far back to look for merges, dropped commits and commits on the target itself.
    public var sinceDays: Int
    public var timeLimitSeconds: Double

    public init(target: String? = nil, sources: [String] = [], sinceDays: Int = 30, timeLimitSeconds: Double = 60) {
        self.target = target
        self.sources = sources
        self.sinceDays = sinceDays
        self.timeLimitSeconds = timeLimitSeconds
    }
}

/// Answers one question: did all finished work make it into the target branch?
///
/// It only reads. Unsaved files are looked at through a scratch folder, like in the conflict radar.
public struct LandedWorkService: Sendable {
    let runner: CommandRunner
    let store: LocalStore
    let checkpointService: CheckpointService

    public init(runner: CommandRunner = .shared, store: LocalStore, checkpointService: CheckpointService) {
        self.runner = runner
        self.store = store
        self.checkpointService = checkpointService
    }

    /// Branches to offer as a target, the likely one first.
    public func targets(in workspace: Workspace) async throws -> [String] {
        let git = GitReader(runner: runner, directory: Self.directory(of: workspace), deadline: Date().addingTimeInterval(20))
        let branches = try await git.lines(["for-each-ref", "--format=%(refname:short)", "--sort=-committerdate", "refs/heads", "refs/remotes"])
            .filter { !$0.hasSuffix("/HEAD") && $0 != "origin" }
        guard let likely = try await Self.likelyTarget(git, workspace: workspace) else { return branches }
        return [likely] + branches.filter { $0 != likely }
    }

    static func directory(of workspace: Workspace) -> URL {
        workspace.worktrees.first { $0.isMain }?.rootURL ?? workspace.worktrees.first?.rootURL ?? URL(fileURLWithPath: workspace.commonGitDir)
    }

    private static func likelyTarget(_ git: GitReader, workspace: Workspace) async throws -> String? {
        var names = ["main", "master", "trunk", "develop"]
        if let remote = try await git.line(["symbolic-ref", "-q", "--short", "refs/remotes/origin/HEAD"]) {
            names.insert(String(remote.drop { $0 != "/" }.dropFirst()), at: 0)
        }
        for name in names where try await git.line(["rev-parse", "--verify", "-q", "refs/heads/\(name)^{commit}"]) != nil { return name }
        return workspace.worktrees.first { $0.isMain }?.branch
    }

    /// An object store of its own on top of the repository's, so that nothing is written there. The caller removes the folder.
    static func scratchObjects(for workspace: Workspace) throws -> (folder: URL, objects: URL) {
        let folder = FileManager.default.temporaryDirectory.appendingPathComponent("deckel-landed-\(UUID().uuidString)", isDirectory: true)
        let objects = folder.appendingPathComponent("objects", isDirectory: true)
        try FileManager.default.createDirectory(at: objects.appendingPathComponent("info"), withIntermediateDirectories: true)
        try Data((workspace.commonGitDir + "/objects\n").utf8).write(to: objects.appendingPathComponent("info/alternates"))
        return (folder, objects)
    }

    public func check(workspace: Workspace, options: LandedOptions = LandedOptions()) async throws -> LandedReport {
        let started = Date()
        let (scratch, objects) = try Self.scratchObjects(for: workspace)
        defer { try? FileManager.default.removeItem(at: scratch) }

        let git = GitReader(
            runner: runner, directory: Self.directory(of: workspace), environment: ["GIT_OBJECT_DIRECTORY": objects.path],
            deadline: started.addingTimeInterval(options.timeLimitSeconds)
        )
        var survey = LandedSurvey(git: git, workspace: workspace, options: options, started: started, scratchObjects: objects)
        do {
            return try await survey.run(checkpoints: checkpointService, store: store)
        } catch LandedStop.timeLimit {
            // Not even the list of branches was read, so there is nothing to show.
            throw DeckelError.commandTimedOut(executable: "The landed check", timeoutSeconds: options.timeLimitSeconds)
        } catch LandedStop.tooLarge {
            throw DeckelError.commandFailed(executable: "The landed check", exitCode: 1, stderr: "This repository is too large to compare.")
        }
    }

    static func resolveTarget(_ git: GitReader, workspace: Workspace, requested: String?) async throws -> (name: String, ref: String?, commit: HistoryCommit) {
        let wanted: String
        if let requested {
            wanted = requested
        } else if let likely = try await likelyTarget(git, workspace: workspace) {
            wanted = likely
        } else {
            throw DeckelError.invalidPath("No main branch found. Name the branch to compare with.")
        }
        guard !wanted.isEmpty, !wanted.hasPrefix("-") else { throw DeckelError.invalidPath("\(wanted) is not a branch or commit") }
        for ref in ["refs/heads/\(wanted)", "refs/remotes/\(wanted)", wanted] {
            guard let oid = try await git.line(["rev-parse", "--verify", "-q", "\(ref)^{commit}"]), let commit = try await git.commit(oid) else { continue }
            return (wanted, ref == wanted ? nil : ref, commit)
        }
        throw DeckelError.invalidPath("\(wanted) is not a branch or commit in \(workspace.name)")
    }
}
