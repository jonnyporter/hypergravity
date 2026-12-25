import CommandRunner
import DeckelModel
import Foundation

/// What was changed in a folder during a stretch of time, whoever did it. With this, what a command did can be told from
/// what a person or another program changed before and after it.
public struct TouchedFiles: Sendable, Equatable {
    public var root: String
    public var tip: String?
    /// Files that are not committed, and were written or went away then.
    public var files: Set<String> = []
    /// Files in the commits that were made then.
    public var committed: Set<String> = []
    /// Every file that is missing now, whenever that happened.
    public var gone: Set<String> = []
}

extension GitWorkspaceService {
    /// `start` is the commit the folder was on before. Without a time, only what is missing now is told.
    public func touchedFiles(in path: String, during time: ClosedRange<Date>?, from start: String? = nil) async throws -> TouchedFiles {
        let folder = try await folder(at: path)
        var result = TouchedFiles(root: folder.worktree.rootPath, tip: folder.worktree.headOID)
        for path in folder.openPaths {
            var info = stat()
            if lstat("\(result.root)/\(path)", &info) == 0 {
                // Writing, renaming and changing rights all leave this time, and no program can set it back.
                if time?.contains(info.st_ctimespec.date) == true { result.files.insert(path) }
                continue
            }
            result.gone.insert(path)
            // Nothing is left of the file itself, but the folder it was in remembers when it last lost or got a file. That can
            // have happened again since, so only the start counts.
            var parent = "\(result.root)/\(path)"
            repeat {
                parent = (parent as NSString).deletingLastPathComponent
            } while lstat(parent, &info) != 0 && parent.utf8.count > result.root.utf8.count
            if let time, info.st_mtimespec.date >= time.lowerBound { result.files.insert(path) }
        }
        if let time, let tip = result.tip, tip != start {
            result.committed = try await committedPaths(in: folder.worktree.rootURL, from: start ?? "", to: tip, during: time)
        }
        return result
    }

    /// Only when the branch simply went on. After a switch to another branch, or when commits of others came in, those are
    /// not changes that were made here.
    private func committedPaths(in root: URL, from start: String, to tip: String, during time: ClosedRange<Date>) async throws -> Set<String> {
        var commits = ["rev-list", "--first-parent", "--no-merges", "--max-count=200", "--max-age=\(Int(time.lowerBound.timeIntervalSince1970))", tip]
        if time.upperBound < .distantFuture { commits.insert("--min-age=\(Int(time.upperBound.timeIntervalSince1970.rounded(.up)))", at: 1) }
        if !start.isEmpty {
            guard try await runner.runGit(["merge-base", "--is-ancestor", start, tip], in: root, timeoutSeconds: 20).succeeded else { return [] }
            commits.append("^\(start)")
        }
        let found = try await runner.runGit(commits, in: root, timeoutSeconds: 20)
        guard found.succeeded, !found.stdout.isEmpty else { return [] }
        let files = try await runner.runGit(
            ["diff-tree", "--stdin", "--root", "-r", "--no-commit-id", "--name-only", "--no-renames", "-z"], in: root, stdinData: found.stdout, timeoutSeconds: 20
        )
        return Set(files.stdout.split(separator: 0).map { String(decoding: $0, as: UTF8.self) })
    }
}

private extension timespec {
    var date: Date { Date(timeIntervalSince1970: Double(tv_sec) + Double(tv_nsec) / 1e9) }
}
