import CommandRunner
import CryptoKit
import Darwin
import DeckelModel
import Foundation

/// Everything needed to say whether two moments of a worktree are identical.
struct WorktreeSnapshot: Sendable, Equatable {
    /// Tree of all tracked and untracked files, as Git would commit them.
    var treeOID: String
    /// Files whose bytes on disk differ from what Git would check out (line endings, filters), by exact blob.
    var exactBlobs: [String: String] = [:]
    /// Permission bits that Git does not record, for example 0600 on a key file.
    var modes: [String: UInt16] = [:]
    /// Submodules and nested repositories found in the worktree.
    var nestedRepositories: [String] = []
    /// What was counted and not read.
    var heaps = FileHeaps()
}

/// What the staging area looked like when a checkpoint was taken.
struct StagingCapture: Sendable {
    var form: SidecarState.StagingForm
    /// Tree of the staged content, nil while there are unresolved conflicts.
    var treeOID: String?
    /// Exact copy of the index file, for states that a tree cannot describe.
    var rawBlobOID: String?
    /// Tree that keeps the blobs of conflicted entries alive.
    var conflictTreeOID: String?
    /// Tree of the entries without conflicts, when `treeOID` is nil.
    var resolvedTreeOID: String?
}

struct SidecarState: Codable, Sendable {
    enum StagingForm: String, Codable, Sendable {
        /// No index file existed.
        case empty
        /// Fully described by a tree.
        case tree
        /// Needs the original index file: conflicts, intent-to-add, assume-unchanged or skip-worktree entries.
        case raw
    }

    var version = 1
    var staging: StagingForm
    var modes: [String: UInt16]
}

/// Reads a worktree without ever writing to its index, HEAD or files.
struct WorktreeSnapshotter: Sendable {
    let runner: CommandRunner
    let worktree: Worktree
    /// Added to every Git call, for example to write objects somewhere else.
    var baseEnvironment: [String: String] = [:]

    /// Adding a large repository for the first time can take minutes on a cold cache.
    static let longTimeout: Double = 900

    private static let safeConfig = ["-c", "core.safecrlf=false", "-c", "core.splitIndex=false"]

    /// The permission bits a new file gets, so only unusual ones need recording.
    private static let creationMask: mode_t = {
        let mask = umask(0o022)
        umask(mask)
        return mask
    }()

    var liveIndexURL: URL {
        URL(fileURLWithPath: worktree.gitDir).appendingPathComponent("index")
    }

    // MARK: - Git plumbing

    @discardableResult
    func git(
        _ arguments: [String],
        index: URL? = nil,
        environment: [String: String] = [:],
        stdin: Data? = nil,
        literalPathspecs: Bool = true,
        maxOutputBytes: Int = 1024 * 1024 * 1024
    ) async throws -> Data {
        var env = baseEnvironment.merging(environment) { $1 }
        if let index { env["GIT_INDEX_FILE"] = index.path }
        let result = try await runner.runGit(
            Self.safeConfig + arguments,
            in: worktree.rootURL,
            extraEnvironment: env,
            stdinData: stdin,
            timeoutSeconds: Self.longTimeout,
            literalPathspecs: literalPathspecs,
            maxOutputBytes: maxOutputBytes
        )
        let name = "git \(arguments.first ?? "")"
        if result.timedOut {
            throw DeckelError.commandTimedOut(executable: name, timeoutSeconds: Self.longTimeout)
        }
        guard result.succeeded, !result.outputTruncated else {
            throw DeckelError.commandFailed(executable: name, exitCode: result.exitCode, stderr: result.stderrString)
        }
        return result.stdout
    }

    func gitLine(
        _ arguments: [String],
        index: URL? = nil,
        environment: [String: String] = [:],
        stdin: Data? = nil
    ) async throws -> String {
        let data = try await git(arguments, index: index, environment: environment, stdin: stdin)
        return String(decoding: data, as: UTF8.self).trimmingCharacters(in: .whitespacesAndNewlines)
    }

    func gitPaths(_ arguments: [String], index: URL? = nil, stdin: Data? = nil) async throws -> [String] {
        Self.splitNUL(try await git(arguments, index: index, stdin: stdin))
    }

    static func splitNUL(_ data: Data) -> [String] {
        data.split(separator: 0, omittingEmptySubsequences: true).map { String(decoding: $0, as: UTF8.self) }
    }

    static func joinNUL(_ items: some Sequence<String>) -> Data {
        var data = Data()
        for item in items {
            data.append(contentsOf: item.utf8)
            data.append(0)
        }
        return data
    }

    // MARK: - Files

    private static let envPattern = try! NSRegularExpression(
        pattern: #"(^|/)(\.envrc|\.env(\.(?!([^/]*\.)?(example|sample|template|dist|defaults|schema)(\.|$))[^/]*)?|(?!([^/]*\.)?(example|sample|template|dist|defaults|schema)(\.|$))[^/]+\.env)$"#,
        options: [.caseInsensitive]
    )
    private static let secretPattern = try! NSRegularExpression(
        pattern: #"(^|/)(id_(rsa|dsa|ecdsa|ed25519)|[^/]*\.(pem|p12|pfx|key|keystore|jks|kdbx)|\.netrc|\.npmrc|\.pypirc|\.git-credentials|credentials(\.json)?|secrets?\.(json|ya?ml|toml))$"#,
        options: [.caseInsensitive]
    )

    /// Matches `looks_secret` in `server/hypergravity_server/files/hiding.py` so secret files never enter snapshots or refs.
    static func looksSecret(_ path: String) -> Bool {
        let range = NSRange(path.startIndex..<path.endIndex, in: path)
        return envPattern.firstMatch(in: path, range: range) != nil
            || secretPattern.firstMatch(in: path, range: range) != nil
    }

    /// True when `folder` contains any entry whose relative path matches `looksSecret`.
    static func containsSecret(in folder: String, relativeTo path: String) -> Bool {
        guard let walker = FileManager.default.enumerator(atPath: folder) else { return false }
        for case let item as String in walker {
            let relative = path.isEmpty ? item : path + "/" + item
            if looksSecret(relative) { return true }
        }
        return false
    }

    /// Writes the current files into a private index and returns their tree.
    /// With `detailed`, also records what a Git tree cannot hold. The index stays when the caller says where.
    func snapshot(
        in scratch: URL,
        detailed: Bool = true,
        withoutHeaps: Bool = false,
        keptIndex: URL? = nil,
        excludingSecrets: Bool = true
    ) async throws -> WorktreeSnapshot {
        let index = keptIndex ?? scratch.appendingPathComponent("worktree-\(UUID().uuidString).index")
        defer { if keptIndex == nil { try? FileManager.default.removeItem(at: index) } }
        let hasLiveIndex = FileManager.default.fileExists(atPath: liveIndexURL.path)
        if hasLiveIndex {
            // Not a clone: macOS reports cloning as an event on the original, and the watcher would take that for a change.
            // The time has to stay the same, because Git uses it to notice files that were edited in the same moment.
            guard copyfile(liveIndexURL.path, index.path, nil, copyfile_flags_t(COPYFILE_DATA | COPYFILE_STAT)) == 0 else {
                throw CocoaError(.fileReadUnknown, userInfo: [NSFilePathErrorKey: liveIndexURL.path])
            }
            try await clearHidingFlags(in: index)
        }
        // Drop secret entries before `git add` so their bytes are never read or hashed into objects.
        if excludingSecrets {
            try await removeSecrets(in: index)
        }

        // Git reports a nested repository as one path that ends in a slash. Adding it would store only
        // a pointer to its HEAD (or fail when it has no commits), so it is left out and reported instead.
        let untracked = try await gitPaths(["ls-files", "-o", "--exclude-standard", "-z"], index: index)
        let nested = untracked.filter { $0.hasSuffix("/") }
        let visibleUntracked = untracked.filter { !$0.hasSuffix("/") && (!excludingSecrets || !Self.looksSecret($0)) }
        let heaps = withoutHeaps ? FileHeaps(among: visibleUntracked, below: worktree.rootPath) : FileHeaps()
        // Never run `git add -A` when excluding secrets, or a secret created after `ls-files` would be hashed.
        if excludingSecrets || !heaps.isEmpty {
            if hasLiveIndex {
                try await git(["add", "-u", "--sparse"], index: index)
            }
            let wanted = visibleUntracked.filter { !heaps.contains($0) }
            if !wanted.isEmpty {
                try await git(["add", "--sparse", "--pathspec-from-file=-", "--pathspec-file-nul"], index: index, stdin: Self.joinNUL(wanted))
            }
        } else if nested.isEmpty {
            try await git(["add", "-A", "--sparse"], index: index)
        } else {
            let excludes = nested.map { ":(top,exclude,literal)\($0)" }
            try await git(["add", "-A", "--sparse", "--", "."] + excludes, index: index, literalPathspecs: false)
        }

        var result = WorktreeSnapshot(treeOID: try await gitLine(["write-tree"], index: index), heaps: heaps)
        guard detailed else { return result }

        let entries = try await stagedEntries(in: index)
        let submodules = entries.filter { $0.mode == "160000" }.map(\.path)
        result.nestedRepositories = (nested.map { String($0.dropLast()) } + submodules).sorted()

        let mask = Self.creationMask
        for entry in entries where entry.mode.hasPrefix("100") {
            guard let mode = Self.permissions(atPath: absolutePath(entry.path)) else { continue }
            let usual: mode_t = (mode & 0o100 != 0 ? 0o777 : 0o666) & ~mask
            if mode != usual { result.modes[entry.path] = UInt16(mode) }
        }
        result.exactBlobs = try await storeConvertedFiles(entries: entries, index: index)
        return result
    }

    /// Removes secret entries from a private index copy so staged secrets never reach checkpoint refs.
    @discardableResult
    func removeSecrets(in index: URL) async throws -> Bool {
        guard FileManager.default.fileExists(atPath: index.path) else { return false }
        let secrets = Set(try await gitPaths(["ls-files", "-z"], index: index).filter(Self.looksSecret)).sorted()
        guard !secrets.isEmpty else { return false }
        try await git(["update-index", "--force-remove", "-z", "--stdin"], index: index, stdin: Self.joinNUL(secrets))
        return true
    }

    /// `git add` skips files marked assume-unchanged or skip-worktree. In a private index that would
    /// silently leave a user's local edits out of the checkpoint, so the marks are dropped there.
    private func clearHidingFlags(in index: URL) async throws {
        var assumed: [String] = []
        var skipped: [String] = []
        for (tag, path) in try await taggedEntries(in: index) {
            if tag.isLowercase { assumed.append(path) }
            if tag == "S" || tag == "s", Self.exists(absolutePath(path)) { skipped.append(path) }
        }
        if !assumed.isEmpty {
            try await git(["update-index", "--no-assume-unchanged", "-z", "--stdin"], index: index, stdin: Self.joinNUL(assumed))
        }
        if !skipped.isEmpty {
            try await git(["update-index", "--no-skip-worktree", "-z", "--stdin"], index: index, stdin: Self.joinNUL(skipped))
        }
    }

    /// Entries of `git ls-files -v`: a status letter and a path.
    func taggedEntries(in index: URL) async throws -> [(tag: Character, path: String)] {
        try await gitPaths(["ls-files", "-v", "-z"], index: index).compactMap { line in
            guard let tag = line.first, line.count > 2 else { return nil }
            return (tag, String(line.dropFirst(2)))
        }
    }

    private func stagedEntries(in index: URL) async throws -> [(mode: String, path: String)] {
        try await gitPaths(["ls-files", "-s", "-z"], index: index).compactMap { line in
            guard let tab = line.firstIndex(of: "\t") else { return nil }
            return (String(line.prefix(6)), String(line[line.index(after: tab)...]))
        }
    }

    // MARK: - Line endings and filters

    /// Stores the exact bytes of files that Git would write back differently from how they are now.
    private func storeConvertedFiles(
        entries: [(mode: String, path: String)],
        index: URL
    ) async throws -> [String: String] {
        let config = try await conversionSettings()
        let hasAttributes = config.hasAttributesFile || entries.contains {
            $0.path == ".gitattributes" || $0.path.hasSuffix("/.gitattributes")
        }
        guard hasAttributes || config.autocrlf == "true" || config.autocrlf == "input" else { return [:] }

        let regular = entries.filter { $0.mode.hasPrefix("100") }.map(\.path)
        async let lineEndings = gitPaths(["ls-files", "--eol", "-z"], index: index)
        async let filterAttributes = hasAttributes
            ? gitPaths(
                ["check-attr", "--stdin", "-z", "filter", "ident", "working-tree-encoding"],
                index: index,
                stdin: Self.joinNUL(regular)
            )
            : []

        var converted: Set<String> = []
        for line in try await lineEndings {
            guard let tab = line.firstIndex(of: "\t") else { continue }
            let path = String(line[line.index(after: tab)...])
            let info = line[..<tab]
            guard let attrStart = info.range(of: "attr/") else { continue }
            let columns = info[..<attrStart.lowerBound].split(separator: " ")
            guard columns.count == 2 else { continue }
            let stored = columns[0].dropFirst(2)
            let onDisk = columns[1].dropFirst(2)
            guard !onDisk.isEmpty else { continue }
            let attributes = info[attrStart.upperBound...]
            let writesCRLF = attributes.contains("eol=crlf")
                || (!attributes.contains("-text") && !attributes.contains("eol=lf")
                    && (config.autocrlf == "true" || (config.eol == "crlf" && attributes.contains("text"))))
            let expected = (stored == "lf" && writesCRLF) ? "crlf" : stored
            if onDisk != expected { converted.insert(path) }
        }

        let fields = try await filterAttributes
        for position in stride(from: 0, to: fields.count - 2, by: 3) {
            let value = fields[position + 2]
            // Git LFS always reproduces the original bytes, and its files are the ones too big to copy.
            if value != "unspecified" && value != "unset" && value != "lfs" { converted.insert(fields[position]) }
        }

        let present = converted.filter { Self.isRegularFile(absolutePath($0)) }.sorted()
        guard !present.isEmpty else { return [:] }
        // hash-object reads one path per line, so names with a line break go through on their own.
        var result: [String: String] = [:]
        let simple = present.filter { !$0.contains("\n") && !$0.contains("\r") && !$0.hasPrefix("\"") }
        if !simple.isEmpty {
            let output = try await git(
                ["hash-object", "-w", "--no-filters", "--stdin-paths"],
                stdin: Data((simple.joined(separator: "\n") + "\n").utf8)
            )
            let oids = String(decoding: output, as: UTF8.self).split(separator: "\n").map(String.init)
            guard oids.count == simple.count else {
                throw DeckelError.safetyCheckpointFailed("Git returned an unexpected number of file hashes.")
            }
            for (path, oid) in zip(simple, oids) { result[path] = oid }
        }
        for path in present where result[path] == nil {
            result[path] = try await gitLine(["hash-object", "-w", "--no-filters", "--", path])
        }
        return result
    }

    private func conversionSettings() async throws -> (autocrlf: String?, eol: String?, hasAttributesFile: Bool) {
        let result = try await runner.runGit(
            ["config", "-z", "--get-regexp", "^core\\.(autocrlf|eol|attributesfile)$"],
            in: worktree.rootURL
        )
        var values: [String: String] = [:]
        for item in Self.splitNUL(result.stdout) {
            let parts = item.split(separator: "\n", maxSplits: 1).map(String.init)
            values[parts[0].lowercased()] = (parts.count > 1 ? parts[1] : "true").lowercased()
        }
        if let raw = values["core.autocrlf"], ["yes", "on", "1"].contains(raw) { values["core.autocrlf"] = "true" }
        let environment = ProcessInfo.processInfo.environment
        let configHome = environment["XDG_CONFIG_HOME"].map { URL(fileURLWithPath: $0) }
            ?? FileManager.default.homeDirectoryForCurrentUser.appendingPathComponent(".config")
        let shared = values["core.attributesfile"] != nil
            || Self.exists(configHome.appendingPathComponent("git/attributes").path)
            || Self.exists(URL(fileURLWithPath: worktree.commonDir).appendingPathComponent("info/attributes").path)
        return (values["core.autocrlf"], values["core.eol"], shared)
    }

    // MARK: - Staging area

    func captureStaging(in scratch: URL) async throws -> StagingCapture {
        let fm = FileManager.default
        guard fm.fileExists(atPath: liveIndexURL.path) else { return StagingCapture(form: .empty) }
        let index = scratch.appendingPathComponent("staged.index")
        try fm.copyItem(at: liveIndexURL, to: index)
        // A split index keeps most entries in a second file that Git deletes later. Fold it back in.
        let gitDirNames = (try? fm.contentsOfDirectory(atPath: worktree.gitDir)) ?? []
        if gitDirNames.contains(where: { $0.hasPrefix("sharedindex.") }) {
            try await git(["update-index", "--no-split-index"], index: index)
        }
        try await removeSecrets(in: index)

        let conflicts = try await gitPaths(["ls-files", "-u", "-z"], index: index)
        if conflicts.isEmpty {
            let tree = try await gitLine(["write-tree"], index: index)
            // Version 2 of the index format cannot hold intent-to-add or skip-worktree marks.
            let header = try FileHandle(forReadingFrom: index)
            defer { try? header.close() }
            let isPlainFormat = try header.read(upToCount: 8).map { Data($0.suffix(4)) == Data([0, 0, 0, 2]) } ?? false
            let hasMarks = try await taggedEntries(in: index).contains { $0.tag != "H" }
            if isPlainFormat && !hasMarks {
                return StagingCapture(form: .tree, treeOID: tree)
            }
            let raw = try await gitLine(["hash-object", "-w", "--no-filters", "--", index.path])
            return StagingCapture(form: .raw, treeOID: tree, rawBlobOID: raw)
        }

        // Unresolved conflicts: keep the index file itself, and keep every blob it names alive.
        let raw = try await gitLine(["hash-object", "-w", "--no-filters", "--", index.path])
        var conflictEntries: [String] = []
        var conflictPaths: Set<String> = []
        for line in conflicts {
            // <mode> <oid> <stage>\t<path>
            guard let tab = line.firstIndex(of: "\t") else { continue }
            let fields = line[..<tab].split(separator: " ")
            guard fields.count == 3 else { continue }
            let path = String(line[line.index(after: tab)...])
            conflictPaths.insert(path)
            if fields[0] != "160000" {
                conflictEntries.append("\(fields[0]) \(fields[1])\t\(fields[2])/\(path)")
            }
        }
        let conflictTree = try await makeTree(entries: conflictEntries, in: scratch)
        try await git(["update-index", "--force-remove", "-z", "--stdin"], index: index, stdin: Self.joinNUL(conflictPaths))
        let resolved = try await gitLine(["write-tree"], index: index)
        return StagingCapture(form: .raw, rawBlobOID: raw, conflictTreeOID: conflictTree, resolvedTreeOID: resolved)
    }

    /// Builds a tree from `mode oid<TAB>path` lines.
    func makeTree(entries: [String], in scratch: URL) async throws -> String {
        let index = scratch.appendingPathComponent("tree-\(UUID().uuidString).index")
        defer { try? FileManager.default.removeItem(at: index) }
        try await git(["update-index", "--add", "-z", "--index-info"], index: index, stdin: Self.joinNUL(entries))
        return try await gitLine(["write-tree"], index: index)
    }

    /// HEAD plus any operation in progress. While this is unchanged the staging area can be put back safely.
    func repositoryState() async throws -> String {
        let head = try await runner.runGit(["rev-parse", "--verify", "-q", "HEAD"], in: worktree.rootURL)
        var hasher = SHA256()
        hasher.update(data: head.succeeded ? head.stdout : Data("unborn".utf8))
        let gitDir = URL(fileURLWithPath: worktree.gitDir)
        for name in [
            "MERGE_HEAD", "CHERRY_PICK_HEAD", "REVERT_HEAD",
            "rebase-merge/msgnum", "rebase-merge/onto", "rebase-apply/next",
        ] {
            hasher.update(data: Data("\0\(name)\0".utf8))
            if let data = try? Data(contentsOf: gitDir.appendingPathComponent(name)) { hasher.update(data: data) }
        }
        return hasher.finalize().map { String(format: "%02x", $0) }.joined()
    }

    // MARK: - File system helpers

    func absolutePath(_ relative: String) -> String {
        worktree.rootPath + "/" + relative
    }

    static func exists(_ path: String) -> Bool {
        var info = stat()
        return lstat(path, &info) == 0
    }

    static func isRegularFile(_ path: String) -> Bool {
        var info = stat()
        return lstat(path, &info) == 0 && info.st_mode & S_IFMT == S_IFREG
    }

    static func isDirectory(_ path: String) -> Bool {
        var info = stat()
        return lstat(path, &info) == 0 && info.st_mode & S_IFMT == S_IFDIR
    }

    static func isSymlink(_ path: String) -> Bool {
        var info = stat()
        return lstat(path, &info) == 0 && info.st_mode & S_IFMT == S_IFLNK
    }

    /// Permission bits of a regular file, nil for anything else.
    static func permissions(atPath path: String) -> mode_t? {
        var info = stat()
        guard lstat(path, &info) == 0, info.st_mode & S_IFMT == S_IFREG else { return nil }
        return info.st_mode & 0o7777
    }
}
