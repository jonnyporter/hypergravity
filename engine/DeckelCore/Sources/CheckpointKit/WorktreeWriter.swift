import Darwin
import DeckelModel
import Foundation

/// Applies a restore plan to the files of a worktree. It never deletes anything: removed files go to
/// quarantine or the Trash, and anything in the way that the safety checkpoint does not hold is moved aside.
struct WorktreeWriter: Sendable {
    let worktree: Worktree
    /// Folder that holds the prepared files under their relative paths.
    let stagedFiles: URL
    let quarantineRoot: URL
    let useTrashForRemovals: Bool
    /// Paths the safety checkpoint holds. Anything else in the way is ignored by Git and must be kept.
    let knownToBackup: Set<String>

    private(set) var restored: [String] = []
    private(set) var removed: [String] = []
    /// Ignored files and folders that were in the way, with the place they were moved to.
    private(set) var displaced: [IgnoredCloneEntry] = []
    /// Ignored files such as .env that were replaced. The safety checkpoint has a copy of each.
    private(set) var overwrittenIgnoredPaths: [String] = []

    private var root: String { worktree.rootPath }

    init(
        worktree: Worktree,
        stagedFiles: URL,
        quarantineRoot: URL,
        useTrashForRemovals: Bool,
        knownToBackup: Set<String>
    ) {
        self.worktree = worktree
        self.stagedFiles = stagedFiles
        self.quarantineRoot = quarantineRoot
        self.useTrashForRemovals = useTrashForRemovals
        self.knownToBackup = knownToBackup
    }

    // MARK: - Steps of a restore

    /// Moves a file that the checkpoint does not contain out of the worktree.
    mutating func remove(_ path: String) throws {
        let live = try destination(for: path)
        // A folder here is a nested repository or was never part of the plan.
        guard WorktreeSnapshotter.exists(live), !WorktreeSnapshotter.isDirectory(live) else { return }
        if !useTrashForRemovals || (try? FileManager.default.trashItem(at: URL(fileURLWithPath: live), resultingItemURL: nil)) == nil {
            try move(live, to: quarantinePath(for: path))
        }
        removed.append(path)
        removeEmptyParents(of: path)
    }

    /// Puts a prepared file into the worktree in one step, so a reader sees the old or the new file, never half of one.
    mutating func install(_ path: String, permissions: UInt16?, keepExistingPermissions: Bool) throws {
        let source = stagedFiles.appendingPathComponent(path).path
        try clearWay(to: path)
        let live = try destination(for: path)

        if WorktreeSnapshotter.isRegularFile(source) {
            if let permissions {
                chmod(source, mode_t(permissions))
            } else if keepExistingPermissions, let existing = WorktreeSnapshotter.permissions(atPath: live) {
                // Checkpoints from before modes were recorded: keep what the file has now, apart from the exec bits.
                let executable = (WorktreeSnapshotter.permissions(atPath: source) ?? 0) & 0o111
                chmod(source, (existing & ~0o111) | executable)
            }
            if WorktreeSnapshotter.isRegularFile(live) {
                // Keep Finder tags and access lists of the file being replaced.
                copyfile(live, source, nil, copyfile_flags_t(COPYFILE_XATTR | COPYFILE_ACL))
            }
        }
        try move(source, to: live)
        restored.append(path)
    }

    /// Copies back an ignored file or folder. Returns false when its copy no longer exists.
    mutating func putBack(_ entry: IgnoredCloneEntry) throws -> Bool {
        if entry.wasAbsent == true {
            overwrittenIgnoredPaths.append(entry.relativePath)
            try remove(entry.relativePath)
            return true
        }
        guard WorktreeSnapshotter.exists(entry.vaultPath) else { return false }
        let path = entry.relativePath
        if entry.wasDisplaced == true && WorktreeSnapshotter.isDirectory(entry.vaultPath) {
            try mergeFolder(from: entry.vaultPath, to: path)
        } else {
            let live = try destination(for: path)
            if entry.wasDisplaced == true {
                if WorktreeSnapshotter.exists(live) { try displace(path) }
            } else if FileManager.default.contentsEqual(atPath: entry.vaultPath, andPath: live) {
                return true
            } else {
                overwrittenIgnoredPaths.append(path)
            }
            try clearWay(to: path)
            let temporary = live + ".deckel-\(UUID().uuidString)"
            try FileManager.default.copyItem(atPath: entry.vaultPath, toPath: temporary)
            try move(temporary, to: live)
        }
        restored.append(path)
        return true
    }

    // MARK: - Helpers

    /// Makes sure `path` can be created: its parents are real folders and no folder sits at the path itself.
    private mutating func clearWay(to path: String) throws {
        let parts = path.split(separator: "/", omittingEmptySubsequences: false).map(String.init)
        var parent = ""
        for part in parts.dropLast() {
            parent += parent.isEmpty ? part : "/" + part
            let live = root + "/" + parent
            if WorktreeSnapshotter.exists(live), !WorktreeSnapshotter.isDirectory(live) { try displace(parent) }
        }
        if !parent.isEmpty {
            try FileManager.default.createDirectory(atPath: root + "/" + parent, withIntermediateDirectories: true)
        }
        let live = root + "/" + path
        if WorktreeSnapshotter.isDirectory(live) || (WorktreeSnapshotter.exists(live) && !knownToBackup.contains(path)) {
            try displace(path)
        }
    }

    /// Moves something the safety checkpoint does not hold into quarantine and remembers where it went.
    private mutating func displace(_ path: String) throws {
        let live = try destination(for: path)
        let directory = WorktreeSnapshotter.isDirectory(live)
        if directory, containsRepository(live) {
            throw DeckelError.invalidPath("\(path) contains a Git repository, so it was not replaced")
        }
        // Files can appear after the restore plan was checked.
        if WorktreeSnapshotter.looksSecret(path) || (directory && WorktreeSnapshotter.containsSecret(in: live, relativeTo: path)) {
            throw DeckelError.invalidPath("A private file is in the way. Nothing was moved from \(path).") // words: draft
        }
        let target = quarantinePath(for: path) + ".ignored"
        var info = stat()
        lstat(live, &info)
        try move(live, to: target)
        displaced.append(IgnoredCloneEntry(
            relativePath: path,
            vaultPath: target,
            byteSize: info.st_mode & S_IFMT == S_IFREG ? Int64(info.st_size) : 0,
            usedAPFSClone: false,
            wasDisplaced: true
        ))
    }

    private func containsRepository(_ folder: String) -> Bool {
        guard let walker = FileManager.default.enumerator(atPath: folder) else { return false }
        for case let item as String in walker where (item as NSString).lastPathComponent == ".git" { return true }
        return false
    }

    private mutating func mergeFolder(from source: String, to path: String) throws {
        for name in try FileManager.default.contentsOfDirectory(atPath: source) {
            let from = source + "/" + name
            let relative = path + "/" + name
            if WorktreeSnapshotter.isDirectory(from) {
                try mergeFolder(from: from, to: relative)
                continue
            }
            let live = try destination(for: relative)
            guard !WorktreeSnapshotter.exists(live) else { continue }
            try FileManager.default.createDirectory(
                atPath: (live as NSString).deletingLastPathComponent,
                withIntermediateDirectories: true
            )
            try FileManager.default.copyItem(atPath: from, toPath: live)
        }
    }

    private func quarantinePath(for path: String) -> String {
        quarantineRoot.appendingPathComponent(path).path
    }

    /// Renames, or copies and renames when the two places are on different volumes.
    private func move(_ source: String, to target: String) throws {
        let fm = FileManager.default
        try fm.createDirectory(atPath: (target as NSString).deletingLastPathComponent, withIntermediateDirectories: true)
        if rename(source, target) == 0 { return }
        let code = errno
        guard code == EXDEV else {
            throw DeckelError.commandFailed(executable: "Moving \(source)", exitCode: code, stderr: String(cString: strerror(code)))
        }
        let temporary = target + ".deckel-\(UUID().uuidString)"
        try fm.copyItem(atPath: source, toPath: temporary)
        guard rename(temporary, target) == 0 else {
            let failure = errno
            try? fm.removeItem(atPath: temporary)
            throw DeckelError.commandFailed(executable: "Moving \(source)", exitCode: failure, stderr: String(cString: strerror(failure)))
        }
        try fm.removeItem(atPath: source)
    }

    /// Absolute path of a file in the worktree. Refuses anything that would land outside it or in Git's own folder.
    private func destination(for path: String) throws -> String {
        let parts = path.split(separator: "/", omittingEmptySubsequences: false)
        guard !path.isEmpty, !path.hasPrefix("/"), !parts.contains(".."), !parts.contains("") else {
            throw DeckelError.invalidPath("Refusing unsafe restore path: \(path)")
        }
        guard !parts.contains(where: { $0.lowercased() == ".git" }) else {
            throw DeckelError.invalidPath("Refusing restore into .git metadata: \(path)")
        }
        var parent = root
        for part in parts.dropLast() {
            parent += "/" + part
            guard !WorktreeSnapshotter.isSymlink(parent) else {
                throw DeckelError.invalidPath("Restore path goes through a symbolic link: \(path)")
            }
        }
        return root + "/" + path
    }

    private func removeEmptyParents(of path: String) {
        var parent = (path as NSString).deletingLastPathComponent
        // rmdir only succeeds on an empty folder.
        while !parent.isEmpty, rmdir(root + "/" + parent) == 0 {
            parent = (parent as NSString).deletingLastPathComponent
        }
    }
}
