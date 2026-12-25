import CommandRunner
import DeckelModel
import Foundation

/// One folder of a repository with the files in it that are not committed.
public struct FolderReading: Sendable {
    public var worktree: Worktree
    public var openPaths: Set<String> = []
    /// The commits that a merge under way takes in, and the files in which Git could not decide.
    public var merging: [String] = []
    public var unmergedPaths: Set<String> = []
    /// Counted, not read, and in none of the other lists.
    public var heaps = FileHeaps()

    public init(worktree: Worktree, openPaths: Set<String> = [], heaps: FileHeaps = FileHeaps()) {
        self.worktree = worktree
        self.openPaths = openPaths
        self.heaps = heaps
    }
}

extension GitWorkspaceService {
    /// One folder by itself. Reading the whole repository runs `git status` in each of its worktrees, which takes
    /// seconds when there are many.
    public func folder(at path: String) async throws -> FolderReading {
        let (root, gitDir, commonDir) = try await places(of: path)
        let status = try await runner.runGit(
            ["status", "--porcelain=v2", "--branch", "-z", "--untracked-files=all"], in: URL(fileURLWithPath: root), timeoutSeconds: 120
        )
        guard status.succeeded else {
            throw DeckelError.commandFailed(executable: "git status", exitCode: status.exitCode, stderr: status.stderrString)
        }
        var head: [String: String] = [:]
        for field in status.stdout.split(separator: 0).prefix(4) {
            // # branch.oid <commit>, # branch.head <name>
            let words = String(decoding: field, as: UTF8.self).split(separator: " ", maxSplits: 2).map(String.init)
            if words.count == 3, words[0] == "#" { head[words[1]] = words[2] }
        }
        let files = parsePorcelainV2Status(status.stdout)
        let branch = head["branch.head"].flatMap { $0 == "(detached)" ? nil : $0 }
        let worktree = Worktree(
            id: root, repoID: commonDir, name: URL(fileURLWithPath: root).lastPathComponent, rootPath: root, gitDir: gitDir, commonDir: commonDir,
            branch: branch, headOID: head["branch.oid"].flatMap { $0 == "(initial)" ? nil : $0 }, isMain: gitDir == commonDir, isDetached: branch == nil,
            stagedCount: files.stagedPaths.count, unstagedCount: files.unstagedPaths.count, untrackedCount: files.untrackedPaths.count
        )
        let heaps = FileHeaps(among: files.untrackedPaths, below: root)
        let openPaths = heaps.isEmpty ? files.allDirtyPaths : files.allDirtyPaths.filter { !heaps.contains($0) }
        var reading = FolderReading(worktree: worktree, openPaths: openPaths, heaps: heaps)
        (reading.merging, reading.unmergedPaths) = (Self.mergeUnderWay(in: worktree), files.unmergedPaths)
        return reading
    }

    /// Where a folder has its files and what Git knows about them, without reading either.
    public func places(of path: String) async throws -> (root: String, gitDir: String, commonDir: String) {
        let given = URL(fileURLWithPath: (path as NSString).expandingTildeInPath).resolvingSymlinksInPath()
        var isDirectory: ObjCBool = false
        guard FileManager.default.fileExists(atPath: given.path, isDirectory: &isDirectory), isDirectory.boolValue else {
            throw DeckelError.invalidPath(given.path)
        }
        let places = try await runner.runGit(
            ["rev-parse", "--path-format=absolute", "--show-toplevel", "--git-dir", "--git-common-dir"], in: given, timeoutSeconds: 20
        )
        let lines = places.stdoutString.split(separator: "\n").map { URL(fileURLWithPath: String($0)).resolvingSymlinksInPath().path }
        guard places.succeeded, lines.count == 3 else { throw DeckelError.notAGitRepository(given.path) }
        return (lines[0], lines[1], lines[2])
    }

    /// The same places as in `clashDetail(workspace:conflict:)`, for a folder and any other work of its repository:
    /// another folder with its open files, or a branch or commit by name.
    public func clashDetail(of folder: Worktree, with other: ClashSide) async throws -> ClashDetail? {
        guard let scratch = RadarScratch(commonGitDir: folder.commonDir) else { return nil }
        defer { scratch.remove() }
        guard let first = await createEphemeralSnapshotCommit(worktree: folder, scratch: scratch) else { return nil }
        let second: String?
        switch other {
        case .folder(let worktree):
            guard worktree.commonDir == folder.commonDir else { throw DeckelError.invalidPath("\(worktree.rootPath) belongs to another repository") }
            second = await createEphemeralSnapshotCommit(worktree: worktree, scratch: scratch)
        case .commit(let name):
            guard !name.isEmpty, !name.hasPrefix("-") else { throw DeckelError.invalidPath("\(name) is not a branch or commit") }
            let found = try await runner.runGit(["rev-parse", "--verify", "-q", "\(name)^{commit}"], in: folder.rootURL, timeoutSeconds: 8)
            guard found.succeeded else { throw DeckelError.invalidPath("\(name) is not a branch or commit") }
            second = found.stdoutString.trimmingCharacters(in: .whitespacesAndNewlines)
        }
        guard let second else { return nil }
        return await clashDetail(first: first, second: second, in: folder.rootURL, scratch: scratch)
    }
}

/// What a folder is held against.
public enum ClashSide: Sendable {
    case folder(Worktree)
    case commit(String)
}
