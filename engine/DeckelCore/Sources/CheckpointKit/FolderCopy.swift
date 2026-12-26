import CommandRunner
import Darwin
import DeckelModel
import Foundation

/// The files of a folder once more, for something that may do with them what it wants. All of it is a clone: made in a
/// second also for a hundred thousand files, without using space, and what is written on one side never shows on the other.
public struct FolderCopy: Sendable {
    public let folder: URL
    /// A mark for the content, the same as the folder had at that moment.
    public let treeOID: String
}

/// The disk cannot make clones, or the copy would be on another one.
public struct NoClones: LocalizedError {
    public var errorDescription: String? { "This disk cannot make a copy of the folder without using space for all of it." }
}

extension CheckpointService {
    /// Makes a copy with exactly the files of this moment, and with what Git ignores next to them, because most programs
    /// need the installed packages. The copy has a repository of its own that reads the real one's objects.
    ///
    /// - Parameter wanted: the tree of an earlier moment, when the copy should have those files instead.
    public nonisolated func makeCopy(of worktree: Worktree, in scratch: URL, treeOID wanted: String? = nil, withoutHeaps: Bool = true) async throws -> FolderCopy {
        let fm = FileManager.default
        let copy = scratch.appendingPathComponent(worktree.rootURL.lastPathComponent, isDirectory: true)
        let index = copy.appendingPathComponent(".git/index")
        try await makeRepository(for: worktree, at: copy)

        // First the mark, then the files. What was written in between is put right afterwards.
        let original = WorktreeSnapshotter(
            runner: runner, worktree: worktree, baseEnvironment: ["GIT_OBJECT_DIRECTORY": copy.appendingPathComponent(".git/objects").path]
        )
        let snapshot = try await original.snapshot(in: scratch, detailed: false, withoutHeaps: withoutHeaps, keptIndex: index)
        var added = try await bringFiles(of: worktree, to: copy)

        // Git compares by size and time, and a clone has both from its original. Only the number on the disk is another.
        let git = WorktreeSnapshotter(runner: runner, worktree: Self.disposable(at: copy, like: worktree))
        if let wanted, wanted != snapshot.treeOID {
            for path in try await git.gitPaths(["diff-tree", "-r", "--name-only", "--no-renames", "--diff-filter=D", "-z", snapshot.treeOID, wanted]) {
                try? fm.removeItem(atPath: "\(copy.path)/\(path)")
            }
            try await git.git(["read-tree", "-i", "-m", wanted])
        }
        let changed = try await git.gitPaths([
            "-c", "core.checkStat=minimal", "-c", "core.trustctime=false", "diff-files", "--name-only", "--no-renames", "--ignore-submodules=all", "-z",
        ])
        if !changed.isEmpty { try await git.git(["checkout-index", "-f", "-z", "--stdin"], stdin: WorktreeSnapshotter.joinNUL(changed)) }
        // Repositories inside of this one end in a slash.
        var later = try await git.gitPaths(["ls-files", "-o", "--exclude-standard", "-z"]).filter { path in
            !path.hasSuffix("/") && !snapshot.heaps.contains(path) && !added.contains { path.hasPrefix($0 + "/") }
        }
        if !later.isEmpty {
            // It can also be ignored by a rule that only the original knows.
            let known = try await runner.runGit(["check-ignore", "-z", "--stdin"], in: worktree.rootURL, stdinData: WorktreeSnapshotter.joinNUL(later))
            added = Set(WorktreeSnapshotter.splitNUL(known.stdout))
            later.removeAll(where: added.contains)
        }
        for path in later { try? fm.removeItem(atPath: "\(copy.path)/\(path)") }

        // The .git of a submodule is a file that leads back to the real repository.
        let inner = try await git.gitPaths(["ls-files", "-o", "--directory", "--exclude-standard", "-z"]).filter { $0.hasSuffix("/") }.map { String($0.dropLast()) }
        let modules = try await git.gitPaths(["ls-files", "-s", "-z"]).compactMap { $0.hasPrefix("160000") ? $0.split(separator: "\t", maxSplits: 1).last : nil }
        for path in inner + modules.map(String.init) where Cloner.kind(of: "\(copy.path)/\(path)/.git") == S_IFREG { unlink("\(copy.path)/\(path)/.git") }
        // The staging area as in a fresh folder, so that Git shows there what is not committed.
        if let head = worktree.headOID { try await git.git(["read-tree", "-i", "-m", head]) } else { try? fm.removeItem(at: index) }
        // A historical check must not inherit today's ignored credentials from a directory clone.
        if wanted != nil { try Self.removePrivateFiles(from: copy.path) }
        return FolderCopy(folder: copy, treeOID: wanted ?? snapshot.treeOID)
    }

    private static func removePrivateFiles(from folder: String) throws {
        let fm = FileManager.default
        var pending = [folder]
        while let directory = pending.popLast() {
            try Task.checkCancellation()
            for name in try fm.contentsOfDirectory(atPath: directory) {
                if directory == folder && name == ".git" { continue }
                let path = directory + "/" + name
                if WorktreeSnapshotter.looksSecret(name) {
                    try fm.removeItem(atPath: path)
                } else if Cloner.kind(of: path) == S_IFDIR {
                    // lstat keeps traversal inside the disposable copy, even with linked packages.
                    pending.append(path)
                }
            }
        }
    }

    /// Many programs ask Git for a version, a branch or a list of files. Here they can, and never write to the real repository.
    private nonisolated func makeRepository(for worktree: Worktree, at copy: URL) async throws {
        let fm = FileManager.default
        try fm.createDirectory(at: copy, withIntermediateDirectories: true)
        let format = try await runner.runGit(["rev-parse", "--show-object-format"], in: worktree.rootURL)
        let name = format.stdoutString.trimmingCharacters(in: .whitespacesAndNewlines)
        let made = try await runner.runGit(["init", "-q", "--template=", "--object-format=\(name.isEmpty ? "sha1" : name)"], in: copy)
        guard made.succeeded else { throw DeckelError.commandFailed(executable: "git init", exitCode: made.exitCode, stderr: made.stderrString) }
        let repository = copy.path + "/.git", real = worktree.commonDir
        try fm.createDirectory(atPath: repository + "/objects/info", withIntermediateDirectories: true)
        try fm.createDirectory(atPath: repository + "/info", withIntermediateDirectories: true)
        try Data((real + "/objects\n").utf8).write(to: URL(fileURLWithPath: repository + "/objects/info/alternates"))
        for name in ["exclude", "attributes"] { _ = clonefile("\(real)/info/\(name)", "\(repository)/info/\(name)", UInt32(CLONE_NOFOLLOW)) }
        // Branches and tags, unless this repository keeps them in another way.
        guard !fm.fileExists(atPath: real + "/reftable") else {
            if let head = worktree.headOID { _ = try await runner.runGit(["update-ref", "--no-deref", "HEAD", head], in: copy) }
            return
        }
        try? fm.removeItem(atPath: repository + "/refs")
        _ = clonefile(real + "/refs", repository + "/refs", UInt32(CLONE_NOFOLLOW))
        try fm.createDirectory(atPath: repository + "/refs", withIntermediateDirectories: true)
        _ = clonefile(real + "/packed-refs", repository + "/packed-refs", UInt32(CLONE_NOFOLLOW))
        if let head = fm.contents(atPath: worktree.gitDir + "/HEAD") { try head.write(to: URL(fileURLWithPath: repository + "/HEAD")) }
    }

    private static func disposable(at copy: URL, like worktree: Worktree) -> Worktree {
        let repository = copy.path + "/.git"
        return Worktree(
            id: copy.path, repoID: repository, name: worktree.name, rootPath: copy.path, gitDir: repository, commonDir: repository, branch: worktree.branch,
            headOID: worktree.headOID, isMain: true, isDetached: worktree.isDetached
        )
    }

    // MARK: - Files

    /// The path without links in it, as Git and most programs write it.
    private static func real(_ path: String) -> String {
        guard let found = realpath(path, nil) else { return path }
        defer { free(found) }
        return String(cString: found)
    }

    /// Folders that a tool fills with what the project needs.
    private static let packageFolders: Set<String> = [
        "node_modules", ".venv", "venv", "vendor", "Pods", "Carthage", "bower_components", "deps", "target", ".build", ".bundle",
    ]

    /// Clones everything, and returns the folders that are not simply the same as in the original.
    private nonisolated func bringFiles(of worktree: Worktree, to copy: URL) async throws -> Set<String> {
        func paths(_ arguments: [String], in root: URL) async throws -> [String] {
            let result = try await runner.runGit(arguments, in: root, timeoutSeconds: 120)
            guard result.succeeded else {
                throw DeckelError.commandFailed(executable: "git \(arguments[0])", exitCode: result.exitCode, stderr: result.stderrString)
            }
            return WorktreeSnapshotter.splitNUL(result.stdout)
        }
        func name(_ path: String) -> String { (path as NSString).lastPathComponent }
        let folders = try await paths(["ls-files", "-o", "--directory", "-z"], in: worktree.rootURL).filter { $0.hasSuffix("/") }.map { String($0.dropLast()) }
        let root = Self.real(worktree.rootPath)
        let copies = try await paths(["worktree", "list", "--porcelain", "-z"], in: worktree.rootURL).compactMap { line in
            line.hasPrefix("worktree ") ? Self.real(String(line.dropFirst("worktree ".count))) : nil
        }
        // Other copies of the repository are not needed, and paths of the original stand everywhere in what Swift and Xcode built.
        let builds = folders.filter { name($0) == ".build" }
        let apart = [".git"] + builds + folders.filter { name($0) == "DerivedData" } + copies.compactMap { path in
            path.hasPrefix(root + "/") ? String(path.dropFirst(root.count + 1)) : nil
        }
        let own = Cloner(source: root, target: copy.path, apart: Set(apart))
        for name in try FileManager.default.contentsOfDirectory(atPath: root).sorted() { try own.bring(name) }
        for path in builds { own.bringPackages(ofBuild: path) }
        for path in folders where [".venv", "venv"].contains(name(path)) { own.moveEnvironment(path) }

        guard !worktree.isMain, let main = copies.first, main != root else { return Set(builds) }
        // A folder that was made for one piece of work has no packages of its own at first. The main folder has them.
        let spare = Cloner(source: main, target: copy.path, apart: [])
        let ignored = (try? await paths(["ls-files", "-o", "-i", "--exclude-standard", "--directory", "-z"], in: URL(fileURLWithPath: main))) ?? []
        var brought = Set(builds)
        for path in ignored.filter({ $0.hasSuffix("/") }).map({ String($0.dropLast()) }) where Self.packageFolders.contains(name(path)) && spare.hasRoom(for: path) {
            brought.insert(path)
            if name(path) == ".build" { spare.bringPackages(ofBuild: path) } else { try spare.bring(path) }
            if [".venv", "venv"].contains(name(path)) { spare.moveEnvironment(path) }
        }
        return brought
    }

    /// Brings files from one folder into another as clones.
    private struct Cloner {
        let source: String
        let target: String
        /// Paths that are not brought like the others.
        let apart: Set<String>
        private let around: Set<String>

        init(source: String, target: String, apart: Set<String>) {
            (self.source, self.target, self.apart) = (source, target, apart)
            around = Set(apart.flatMap { path in
                sequence(first: path) { path in path.lastIndex(of: "/").map { String(path[..<$0]) } }.dropFirst()
            })
        }

        static func kind(of path: String) -> mode_t? {
            var info = stat()
            return lstat(path, &info) == 0 ? info.st_mode & S_IFMT : nil
        }

        /// Whether nothing is there yet, but the folder around it.
        func hasRoom(for path: String) -> Bool {
            let parent = ("\(target)/\(path)" as NSString).deletingLastPathComponent
            return Self.kind(of: "\(target)/\(path)") == nil && Self.kind(of: parent) == S_IFDIR
        }

        func bring(_ path: String) throws {
            guard !apart.contains(path) else { return }
            var from = "\(source)/\(path)"
            let to = "\(target)/\(path)"
            if CheckpointService.packageFolders.contains((path as NSString).lastPathComponent), Self.kind(of: from) == S_IFLNK {
                // Some people link to the packages of another folder. A check must not write there.
                from = CheckpointService.real(from)
            }
            if !around.contains(path) {
                if clonefile(from, to, UInt32(CLONE_NOFOLLOW)) == 0 { return }
                let problem = errno
                if problem == ENOTSUP || problem == EXDEV, let kind = Self.kind(of: from), kind == S_IFREG || kind == S_IFLNK { throw NoClones() }
            }
            // Something in there cannot be cloned, such as a socket, or should not be. So one by one, without what cannot be read.
            guard Self.kind(of: from) == S_IFDIR else { return }
            try Task.checkCancellation()
            try? FileManager.default.removeItem(atPath: to)
            guard mkdir(to, 0o755) == 0, let names = try? FileManager.default.contentsOfDirectory(atPath: from) else { return }
            for name in names { try bring("\(path)/\(name)") }
        }

        /// What `swift build` downloaded, without what it built.
        func bringPackages(ofBuild path: String) {
            guard hasRoom(for: path), mkdir("\(target)/\(path)", 0o755) == 0 else { return }
            for name in ["checkouts", "repositories", "artifacts", "workspace-state.json"] {
                _ = clonefile("\(source)/\(path)/\(name)", "\(target)/\(path)/\(name)", UInt32(CLONE_NOFOLLOW))
            }
            move("\(target)/\(path)/workspace-state.json")
        }

        /// A virtual environment of Python has it written down where it is, and where the code is of a project that was
        /// installed from its own folder. Without this, a test would load the code of the original.
        func moveEnvironment(_ path: String) {
            func names(in folder: String) -> [String] { (try? FileManager.default.contentsOfDirectory(atPath: folder)) ?? [] }
            let root = "\(target)/\(path)"
            for name in names(in: root + "/bin") { move("\(root)/bin/\(name)") }
            for version in names(in: root + "/lib") {
                let packages = "\(root)/lib/\(version)/site-packages"
                for name in names(in: packages) where name.hasSuffix(".pth") || name.hasSuffix(".egg-link") || name.hasPrefix("__editable__") {
                    move("\(packages)/\(name)")
                }
            }
        }

        /// Writes the path of the copy where the original's stands in a small file.
        private func move(_ file: String) {
            var info = stat()
            guard lstat(file, &info) == 0, info.st_mode & S_IFMT == S_IFREG, info.st_size < 1_000_000, let data = FileManager.default.contents(atPath: file),
                  let text = String(data: data, encoding: .utf8) else { return }
            // Some tools leave out the first part, because without it a link leads there. A longer name is another folder.
            let names = [source] + (source.hasPrefix("/private/") ? [String(source.dropFirst("/private".count))] : [])
            let moved = names.reduce(text) { text, name in
                text.replacingOccurrences(
                    of: "(?<![\\w.-])" + NSRegularExpression.escapedPattern(for: name) + "(?![\\w.-])", with: NSRegularExpression.escapedTemplate(for: target),
                    options: .regularExpression
                )
            }
            // Into the same file, so that it can still be started.
            if moved != text { try? Data(moved.utf8).write(to: URL(fileURLWithPath: file), options: []) }
        }
    }
}
