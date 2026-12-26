import CryptoKit
import Darwin
import DeckelCore
import Foundation

struct PartsAnswer: Encodable, Sendable {
    struct Part: Encodable, Sendable {
        var id: String
        var header: String
        var oldStart: Int
        var oldCount: Int
        var newStart: Int
        var newCount: Int
    }

    struct File: Encodable, Sendable {
        var path: String
        var oldPath: String?
        var status: String
        var contentHash: String?
        var parts: [Part]
    }

    var isRepo: Bool
    var files: [File]
}

struct UndoPartAnswer: Encodable, Sendable {
    var path: String
    var partId: String
    var contentHash: String?
    var parts: [PartsAnswer.Part]
}

/// Extra fields for `parts` and `undo_part`, decoded separately so `Question` stays untouched.
/// `ignore_space` is intentionally ignored so part IDs always come from the canonical diff.
private struct PartQuestion: Decodable, Sendable {
    var file: String?
    var part: String?
    var partId: String?
    var hasExpectedHash: Bool
    var expectedHash: String?

    enum CodingKeys: String, CodingKey {
        case file, part, partId, expectedHash
    }

    init(from decoder: any Decoder) throws {
        let container = try decoder.container(keyedBy: CodingKeys.self)
        file = try container.decodeIfPresent(String.self, forKey: .file)
        part = try container.decodeIfPresent(String.self, forKey: .part)
        partId = try container.decodeIfPresent(String.self, forKey: .partId)
        hasExpectedHash = container.contains(.expectedHash)
        expectedHash = try container.decodeIfPresent(String.self, forKey: .expectedHash)
    }
}

private struct NoIndexChange: Error {}

private struct FileGroup {
    var path: String
    var oldPath: String?
    var status: String
    var files: [DiffFile]
    var entries: [(file: DiffFile, hunk: DiffHunk)]
}

extension Engine {
    func acquirePartLock(for key: String) async throws {
        if activePartLocks.contains(key) {
            await withCheckedContinuation { continuation in
                partWaiters[key, default: []].append(continuation)
            }
        } else {
            activePartLocks.insert(key)
        }
        do {
            try Task.checkCancellation()
        } catch {
            releasePartLock(for: key)
            throw error
        }
    }

    func releasePartLock(for key: String) {
        if var waiters = partWaiters[key], !waiters.isEmpty {
            let next = waiters.removeFirst()
            partWaiters[key] = waiters.isEmpty ? nil : waiters
            next.resume()
        } else {
            activePartLocks.remove(key)
        }
    }

    func parts(_ question: Question, rawLine: Data) async throws -> Answer {
        let extra = try Self.decodePartQuestion(rawLine)
        let path = try question.place()
        let folder: FolderReading
        do {
            folder = try await core.git.folder(at: path)
        } catch DeckelError.notAGitRepository {
            return PartsAnswer(isRepo: false, files: [])
        }
        let filter = try Self.requestedPaths(file: extra.file, files: question.files)
        let baseRef = try await canonicalDiffBase(in: folder.worktree)
        let diffFiles = try await canonicalDiffFiles(in: folder, baseRef: baseRef, filter: filter)
        let groups = Self.groupDiffFiles(diffFiles)
        var answers: [PartsAnswer.File] = []
        answers.reserveCapacity(groups.count)
        for group in groups {
            let hash = try Self.fileContentHash(in: folder.worktree, path: group.path)
            let parts = Self.canonicalParts(for: group).map(\.part)
            answers.append(PartsAnswer.File(
                path: group.path, oldPath: group.oldPath, status: group.status, contentHash: hash, parts: parts
            ))
        }
        return PartsAnswer(isRepo: true, files: answers)
    }

    func undoPart(_ question: Question, rawLine: Data) async throws -> Answer {
        let extra = try Self.decodePartQuestion(rawLine)
        let path = try question.place()
        let requestedFile = try Self.cleanRelativePath(try question.needed(extra.file, "a file"))
        let targetPartID = try question.needed(extra.partId ?? extra.part, "a part")
        guard extra.hasExpectedHash else {
            throw Trouble("This question needs an expected hash.")
        }
        let folder = try await core.git.folder(at: path)
        let lockKey = realPath(folder.worktree.rootPath)
        try await acquirePartLock(for: lockKey)
        defer { releasePartLock(for: lockKey) }

        let baseRef = try await canonicalDiffBase(in: folder.worktree)
        let diffFiles = try await canonicalDiffFiles(in: folder, baseRef: baseRef, filter: [requestedFile])
        guard let group = Self.groupDiffFiles(diffFiles).first(where: { $0.path == requestedFile }),
              let match = Self.canonicalParts(for: group).first(where: { $0.part.id == targetPartID }) else {
            throw Trouble("This part is not in the file any more.")
        }
        let actualHash = try Self.fileContentHash(in: folder.worktree, path: requestedFile)
        guard actualHash == extra.expectedHash else {
            throw Trouble("This section changed on disk. Reload changes before discarding it.")
        }
        guard group.files.count == 1, actualHash != "dir", actualHash?.hasPrefix("special:") != true else {
            throw Trouble("This file changed type. Restore the file as a whole instead of taking back one part.")
        }

        let patchData = DiffParser.buildSingleHunkPatch(file: match.file, hunk: match.hunk)
        try await applyReversePatch(
            patchData,
            file: match.file,
            requestedFile: requestedFile,
            expectedHash: extra.expectedHash,
            baseRef: baseRef,
            in: folder.worktree
        )

        let updatedHash = try Self.fileContentHash(in: folder.worktree, path: requestedFile)
        let updatedFiles = try await canonicalDiffFiles(in: folder, baseRef: baseRef, filter: [requestedFile])
        let remaining = Self.groupDiffFiles(updatedFiles).first(where: { $0.path == requestedFile }).map {
            Self.canonicalParts(for: $0).map(\.part)
        } ?? []
        return UndoPartAnswer(path: requestedFile, partId: targetPartID, contentHash: updatedHash, parts: remaining)
    }

    private func applyReversePatch(
        _ patchData: Data,
        file: DiffFile,
        requestedFile: String,
        expectedHash: String?,
        baseRef: String,
        in worktree: Worktree
    ) async throws {
        let runner = await core.runner
        let needsIndexCheck: Bool
        if file.layer != .untracked {
            needsIndexCheck = try await hasStagedChange(baseRef: baseRef, path: requestedFile, in: worktree)
        } else {
            needsIndexCheck = false
        }
        guard needsIndexCheck else {
            try await Self.applyWorkingTreeReverse(patchData, path: requestedFile, expectedHash: expectedHash, runner: runner, in: worktree)
            return
        }
        do {
            try await IndexPublisher.update(worktree: worktree) { tempIndexPath in
                let env = ["GIT_INDEX_FILE": tempIndexPath]
                let indexReverse = try await runner.runGit(
                    ["apply", "--cached", "-R", "--whitespace=nowarn", "-"],
                    in: worktree.rootURL,
                    extraEnvironment: env,
                    stdinData: patchData
                )
                if !indexReverse.succeeded {
                    let indexForwardCheck = try await runner.runGit(
                        ["apply", "--cached", "--check", "--whitespace=nowarn", "-"],
                        in: worktree.rootURL,
                        extraEnvironment: env,
                        stdinData: patchData
                    )
                    guard indexForwardCheck.succeeded else {
                        throw Trouble("This part has different staged and unstaged changes. Unstage the file before taking it back.")
                    }
                    try await Self.applyWorkingTreeReverse(patchData, path: requestedFile, expectedHash: expectedHash, runner: runner, in: worktree)
                    throw NoIndexChange()
                }
                try await Self.applyWorkingTreeReverse(patchData, path: requestedFile, expectedHash: expectedHash, runner: runner, in: worktree)
            }
        } catch is NoIndexChange {
            return
        }
    }

    private static func applyWorkingTreeReverse(
        _ patchData: Data,
        path requestedFile: String,
        expectedHash: String?,
        runner: CommandRunner,
        in worktree: Worktree
    ) async throws {
        try Task.checkCancellation()
        let currentHash = try fileContentHash(in: worktree, path: requestedFile)
        guard currentHash == expectedHash else {
            throw Trouble("This section changed on disk. Reload changes before discarding it.")
        }
        let applyRes = try await runner.runGit(
            ["apply", "-R", "--whitespace=nowarn", "-"],
            in: worktree.rootURL,
            stdinData: patchData
        )
        guard applyRes.succeeded else {
            throw applyTrouble(applyRes.stderrString)
        }
    }

    private func hasStagedChange(baseRef: String, path: String, in worktree: Worktree) async throws -> Bool {
        let result = try await core.runner.runGit(
            ["diff", "--cached", "--quiet", baseRef, "--", path],
            in: worktree.rootURL,
            timeoutSeconds: 60
        )
        if result.timedOut { throw DeckelError.commandTimedOut(executable: "git diff", timeoutSeconds: 60) }
        if result.succeeded { return false }
        if result.exitCode == 1 && !result.cancelled && result.signalCode == nil { return true }
        throw DeckelError.commandFailed(executable: "git diff", exitCode: result.exitCode, stderr: result.stderrString)
    }

    private func canonicalDiffBase(in worktree: Worktree) async throws -> String {
        // In an unborn repo, compare against the empty tree so staged-then-edited files match disk.
        if worktree.headOID != nil { return "HEAD" }
        let empty = try await core.runner.runGit(
            ["hash-object", "-t", "tree", "--stdin"],
            in: worktree.rootURL,
            stdinData: Data()
        )
        guard empty.succeeded else {
            throw DeckelError.commandFailed(executable: "git hash-object", exitCode: empty.exitCode, stderr: empty.stderrString)
        }
        return empty.stdoutString.trimmingCharacters(in: .whitespacesAndNewlines)
    }

    private func canonicalDiffFiles(in folder: FolderReading, baseRef: String, filter: Set<String>?) async throws -> [DiffFile] {
        // Diff without a pathspec so rename detection matches whether or not `file` is filtered.
        var files: [DiffFile]
        do {
            let rawDiff = try await canonicalDiffOutput([baseRef], in: folder.worktree)
            files = DiffParser.parseUnifiedDiff(rawDiff, layer: .working, worktreeID: folder.worktree.id, approvals: [])
        } catch let error as DeckelError {
            guard case .commandFailed(executable: "git diff", exitCode: _, stderr: let stderr) = error,
                  stderr.contains("unsupported file type") else {
                throw error
            }
            let specialPaths = try await specialTrackedPaths(in: folder.worktree)
            guard !specialPaths.isEmpty else { throw error }
            let excludes = specialPaths.map { ":(top,exclude,literal)\($0)" }
            let rawDiff = try await canonicalDiffOutput(
                [baseRef],
                extraArgs: ["--", "."] + excludes,
                literalPathspecs: false,
                in: folder.worktree
            )
            files = DiffParser.parseUnifiedDiff(rawDiff, layer: .working, worktreeID: folder.worktree.id, approvals: [])
            for path in specialPaths where filter == nil || filter!.contains(path) {
                files.append(try await specialDeletedDiffFile(path: path, baseRef: baseRef, in: folder.worktree))
            }
        }
        if let filter {
            files = files.filter { filter.contains($0.path) }
        }
        // `git rm --cached` leaves a file matching HEAD on disk while `git diff HEAD` reports it deleted.
        let counts = Dictionary(files.map { ($0.path, 1) }, uniquingKeysWith: +)
        let deletedCandidates = files.filter { $0.status == .deleted && counts[$0.path] == 1 }.map(\.path)
        let matchedDeleted = Set(deletedCandidates).subtracting(try await filterPathsNotMatchingHEAD(deletedCandidates, in: folder.worktree))
        if !matchedDeleted.isEmpty {
            files.removeAll { $0.status == .deleted && counts[$0.path] == 1 && matchedDeleted.contains($0.path) }
        }
        var seen = Set(files.map(\.path)).union(matchedDeleted)
        for relPath in try await untrackedPaths(in: folder, filter: filter) where seen.insert(relPath).inserted {
            if let file = try Self.untrackedDiffFile(relativePath: relPath, in: folder.worktree) {
                files.append(file)
            }
        }
        return files.sorted { $0.path < $1.path }
    }

    private func canonicalDiffOutput(
        _ options: [String],
        extraArgs: [String] = [],
        literalPathspecs: Bool = true,
        in worktree: Worktree
    ) async throws -> Data {
        let result = try await core.runner.runGit(
            ["-c", "core.quotePath=false", "diff"] + options + [
                "--no-ext-diff", "--no-textconv", "--no-color", "--full-index", "-U3", "--inter-hunk-context=0", "-M",
                "--src-prefix=a/", "--dst-prefix=b/", "--submodule=short", "--no-relative",
            ] + extraArgs,
            in: worktree.rootURL,
            timeoutSeconds: 60,
            literalPathspecs: literalPathspecs,
            maxOutputBytes: 256 * 1024 * 1024
        )
        if result.timedOut { throw DeckelError.commandTimedOut(executable: "git diff", timeoutSeconds: 60) }
        guard result.succeeded, !result.outputTruncated else {
            throw DeckelError.commandFailed(executable: "git diff", exitCode: result.exitCode, stderr: result.stderrString)
        }
        return result.stdout
    }

    private func specialTrackedPaths(in worktree: Worktree) async throws -> [String] {
        let res = try await core.runner.runGit(["ls-files", "-z"], in: worktree.rootURL, timeoutSeconds: 60)
        if res.timedOut { throw DeckelError.commandTimedOut(executable: "git ls-files", timeoutSeconds: 60) }
        guard res.succeeded, !res.outputTruncated else {
            throw DeckelError.commandFailed(executable: "git ls-files", exitCode: res.exitCode, stderr: res.stderrString)
        }
        var found: Set<String> = []
        for record in res.stdout.split(separator: 0, omittingEmptySubsequences: true) {
            let path = String(decoding: record, as: UTF8.self)
            var info = stat()
            guard lstat(worktree.rootURL.appendingPathComponent(path).path, &info) == 0 else { continue }
            let kind = info.st_mode & S_IFMT
            if kind != S_IFREG && kind != S_IFLNK && kind != S_IFDIR {
                found.insert(path)
            }
        }
        return found.sorted()
    }

    private func specialDeletedDiffFile(path: String, baseRef: String, in worktree: Worktree) async throws -> DiffFile {
        let emptyOID = "0000000000000000000000000000000000000000"
        let fallback = DiffFile(
            id: "\(DiffLayer.working.rawValue):\(path)",
            path: path,
            layer: .working,
            status: .deleted,
            oldBlobOID: emptyOID,
            newBlobOID: emptyOID
        )
        guard worktree.headOID != nil else { return fallback }
        let treeRes = try await core.runner.runGit(
            ["ls-tree", "-z", baseRef, "--", path],
            in: worktree.rootURL,
            timeoutSeconds: 60
        )
        guard treeRes.succeeded, !treeRes.outputTruncated,
              let firstRecord = treeRes.stdout.split(separator: 0, omittingEmptySubsequences: true).first else {
            return fallback
        }
        let text = String(decoding: firstRecord, as: UTF8.self)
        guard let tab = text.firstIndex(of: "\t") else { return fallback }
        let meta = text[..<tab].split(separator: " ")
        guard meta.count == 3, meta[1] == "blob" else { return fallback }
        let mode = String(meta[0])
        let oid = String(meta[2])
        let maxBytes = 512 * 1024
        let blobRes = try await core.runner.runGit(
            ["cat-file", "blob", oid],
            in: worktree.rootURL,
            timeoutSeconds: 60,
            maxOutputBytes: maxBytes + 1
        )
        guard blobRes.succeeded, !blobRes.outputTruncated, blobRes.stdout.count <= maxBytes else { return fallback }
        let data = blobRes.stdout
        guard !data.isEmpty, !data.prefix(8192).contains(0) else { return fallback }
        var rawLines = data.split(separator: UInt8(ascii: "\n"), omittingEmptySubsequences: false)
        let hasTrailingNewline = data.last == UInt8(ascii: "\n")
        if hasTrailingNewline { rawLines.removeLast() }
        let oldField = Self.gitPathField("a", path)
        let newField = Self.gitPathField("b", path)
        let range = rawLines.count == 1 ? "-1" : "-1,\(rawLines.count)"
        var patch = Data("diff --git \(oldField) \(newField)\ndeleted file mode \(mode)\nindex \(oid)..\(emptyOID)\n--- \(oldField)\t\n+++ /dev/null\n@@ \(range) +0,0 @@\n".utf8)
        for line in rawLines {
            patch.append(UInt8(ascii: "-"))
            patch.append(contentsOf: line)
            patch.append(UInt8(ascii: "\n"))
        }
        if !hasTrailingNewline {
            patch.append(contentsOf: "\\ No newline at end of file\n".utf8)
        }
        return DiffParser.parseUnifiedDiff(patch, layer: .working, worktreeID: worktree.id, approvals: []).first ?? fallback
    }

    private func untrackedPaths(in folder: FolderReading, filter: Set<String>?) async throws -> [String] {
        var found: [String] = []
        if let filter {
            let sorted = filter.sorted()
            guard !sorted.isEmpty else { return [] }
            for start in stride(from: 0, to: sorted.count, by: 500) {
                let chunk = Array(sorted[start..<min(start + 500, sorted.count)])
                found.append(contentsOf: try await listUntracked(args: chunk, in: folder.worktree))
            }
            found = found.filter { filter.contains($0) }
        } else {
            found = try await listUntracked(args: [], in: folder.worktree).filter { !folder.heaps.contains($0) }
        }
        return try await filterPathsNotMatchingHEAD(Array(Set(found)).sorted(), in: folder.worktree)
    }

    private func listUntracked(args: [String], in worktree: Worktree) async throws -> [String] {
        let command = ["ls-files", "--others", "--exclude-standard", "-z"] + (args.isEmpty ? [] : ["--"] + args)
        let result = try await core.runner.runGit(command, in: worktree.rootURL, timeoutSeconds: 60)
        if result.timedOut { throw DeckelError.commandTimedOut(executable: "git ls-files", timeoutSeconds: 60) }
        guard result.succeeded, !result.outputTruncated else {
            throw DeckelError.commandFailed(executable: "git ls-files", exitCode: result.exitCode, stderr: result.stderrString)
        }
        return result.stdout.split(separator: 0, omittingEmptySubsequences: true).map { String(decoding: $0, as: UTF8.self) }
    }

    /// Files removed from the index with `git rm --cached` still appear in `ls-files --others`, so skip
    /// any path whose working-tree mode and blob OID match HEAD.
    private func filterPathsNotMatchingHEAD(_ paths: [String], in worktree: Worktree) async throws -> [String] {
        guard worktree.headOID != nil, !paths.isEmpty else { return paths }
        let candidates = paths.filter { !$0.hasSuffix("/") }
        guard !candidates.isEmpty else { return [] }

        var headEntries: [String: (mode: String, oid: String)] = [:]
        for start in stride(from: 0, to: candidates.count, by: 500) {
            let chunk = Array(candidates[start..<min(start + 500, candidates.count)])
            let res = try await core.runner.runGit(
                ["ls-tree", "-r", "-z", "HEAD", "--"] + chunk,
                in: worktree.rootURL,
                timeoutSeconds: 60
            )
            if res.timedOut { throw DeckelError.commandTimedOut(executable: "git ls-tree", timeoutSeconds: 60) }
            guard res.succeeded, !res.outputTruncated else {
                throw DeckelError.commandFailed(executable: "git ls-tree", exitCode: res.exitCode, stderr: res.stderrString)
            }
            for record in res.stdout.split(separator: 0, omittingEmptySubsequences: true) {
                let text = String(decoding: record, as: UTF8.self)
                guard let tab = text.firstIndex(of: "\t") else { continue }
                let meta = text[..<tab].split(separator: " ")
                guard meta.count == 3, meta[1] == "blob" else { continue }
                let path = String(text[text.index(after: tab)...])
                headEntries[path] = (mode: String(meta[0]), oid: String(meta[2]))
            }
        }
        guard !headEntries.isEmpty else { return candidates }

        let rootReal = realPath(worktree.rootPath)
        var regularToHash: [String] = []
        var matched: Set<String> = []
        for path in candidates {
            guard let head = headEntries[path] else { continue }
            let fullURL = worktree.rootURL.appendingPathComponent(path)
            var info = stat()
            guard lstat(fullURL.path, &info) == 0 else { continue }
            let parentReal = realPath(fullURL.deletingLastPathComponent().path)
            guard rootReal == "/" || parentReal == rootReal || parentReal.hasPrefix(rootReal + "/") else {
                throw Trouble("This file is outside of the project.", .outside)
            }
            switch info.st_mode & S_IFMT {
            case S_IFREG:
                let mode = (info.st_mode & 0o111) != 0 ? "100755" : "100644"
                if mode == head.mode { regularToHash.append(path) }
            case S_IFLNK:
                if head.mode == "120000",
                   let target = try? Self.readSymlinkTarget(at: fullURL.path, path: path),
                   let oid = try await blobOID(forBytes: target, in: worktree),
                   oid == head.oid {
                    matched.insert(path)
                }
            default:
                continue
            }
        }
        if !regularToHash.isEmpty {
            let oids = try await blobOIDs(for: regularToHash, in: worktree)
            for path in regularToHash {
                if let oid = oids[path], oid == headEntries[path]?.oid {
                    matched.insert(path)
                }
            }
        }
        return candidates.filter { !matched.contains($0) }
    }

    private func blobOIDs(for paths: [String], in worktree: Worktree) async throws -> [String: String] {
        var result: [String: String] = [:]
        // hash-object --stdin-paths treats newlines, carriage returns, and leading quotes specially.
        let simple = paths.filter { !$0.contains("\n") && !$0.contains("\r") && !$0.hasPrefix("\"") }
        let odd = paths.filter { $0.contains("\n") || $0.contains("\r") || $0.hasPrefix("\"") }
        if !simple.isEmpty {
            let res = try await core.runner.runGit(
                ["hash-object", "--stdin-paths"],
                in: worktree.rootURL,
                stdinData: Data((simple.joined(separator: "\n") + "\n").utf8),
                timeoutSeconds: 60
            )
            let oids = res.stdoutString.split(separator: "\n", omittingEmptySubsequences: true).map(String.init)
            if res.succeeded, !res.outputTruncated, oids.count == simple.count {
                for (path, oid) in zip(simple, oids) { result[path] = oid }
            } else {
                for path in simple {
                    if let oid = try await singleBlobOID(for: path, in: worktree) { result[path] = oid }
                }
            }
        }
        for path in odd {
            if let oid = try await singleBlobOID(for: path, in: worktree) { result[path] = oid }
        }
        return result
    }

    private func singleBlobOID(for path: String, in worktree: Worktree) async throws -> String? {
        let res = try await core.runner.runGit(["hash-object", "--", path], in: worktree.rootURL, timeoutSeconds: 60)
        guard res.succeeded else { return nil }
        let oid = res.stdoutString.trimmingCharacters(in: .whitespacesAndNewlines)
        return oid.isEmpty ? nil : oid
    }

    private func blobOID(forBytes data: Data, in worktree: Worktree) async throws -> String? {
        let res = try await core.runner.runGit(["hash-object", "--no-filters", "--stdin"], in: worktree.rootURL, stdinData: data, timeoutSeconds: 60)
        guard res.succeeded else { return nil }
        let oid = res.stdoutString.trimmingCharacters(in: .whitespacesAndNewlines)
        return oid.isEmpty ? nil : oid
    }

    private static func decodePartQuestion(_ rawLine: Data) throws -> PartQuestion {
        let decoder = JSONDecoder()
        decoder.keyDecodingStrategy = .convertFromSnakeCase
        do {
            return try decoder.decode(PartQuestion.self, from: rawLine)
        } catch {
            throw Trouble("This line is not a question.")
        }
    }

    private static func requestedPaths(file: String?, files: [String]?) throws -> Set<String>? {
        if let file {
            guard !file.isEmpty else { throw Trouble("This question needs a file.") }
            return [try cleanRelativePath(file)]
        }
        guard let files else { return nil }
        var cleaned: Set<String> = []
        for path in files {
            guard !path.isEmpty else { throw Trouble("This question needs a file.") }
            cleaned.insert(try cleanRelativePath(path))
        }
        return cleaned
    }

    private static func cleanRelativePath(_ raw: String) throws -> String {
        guard !raw.isEmpty, !raw.hasPrefix("/"), !raw.contains("\0") else {
            throw Trouble("This file is outside of the project.", .outside)
        }
        var parts: [Substring] = []
        for segment in raw.split(separator: "/", omittingEmptySubsequences: true) {
            if segment == "." { continue }
            if segment == ".." || segment.lowercased() == ".git" {
                throw Trouble("This file is outside of the project.", .outside)
            }
            parts.append(segment)
        }
        guard !parts.isEmpty else {
            throw Trouble("This file is outside of the project.", .outside)
        }
        return parts.joined(separator: "/")
    }

    private static func applyTrouble(_ stderr: String) -> Trouble {
        let trimmed = stderr.trimmingCharacters(in: .whitespacesAndNewlines)
        if trimmed.isEmpty { return Trouble("This part could not be taken back cleanly.") }
        return Trouble("This part could not be taken back cleanly: \(trimmed)")
    }

    private static func groupDiffFiles(_ files: [DiffFile]) -> [FileGroup] {
        var grouped: [String: [DiffFile]] = [:]
        for file in files {
            grouped[file.path, default: []].append(file)
        }
        return grouped.keys.sorted().map { path in
            let list = grouped[path] ?? []
            let entries = list.flatMap { file in file.hunks.map { (file, $0) } }
            if list.count == 1, let only = list.first {
                return FileGroup(path: path, oldPath: only.oldPath, status: only.status.rawValue, files: list, entries: entries)
            }
            return FileGroup(
                path: path,
                oldPath: list.compactMap(\.oldPath).first,
                status: "T",
                files: list,
                entries: entries
            )
        }
    }

    private static func canonicalParts(for group: FileGroup) -> [(part: PartsAnswer.Part, file: DiffFile, hunk: DiffHunk)] {
        var occurrences: [Data: Int] = [:]
        return group.entries.map { entry in
            var removed: [String] = []
            var added: [String] = []
            for line in entry.hunk.lines {
                if line.kind == .deletion {
                    removed.append(normalizedLine(line.text))
                } else if line.kind == .addition {
                    added.append(normalizedLine(line.text))
                }
            }
            let key = partKey(path: group.path, removed: removed, added: added)
            let index = occurrences[key, default: 0]
            occurrences[key] = index + 1
            let part = PartsAnswer.Part(
                id: partID(key: key, occurrence: index),
                header: entry.hunk.header,
                oldStart: entry.hunk.oldStart,
                oldCount: entry.hunk.oldCount,
                newStart: entry.hunk.newStart,
                newCount: entry.hunk.newCount
            )
            return (part, entry.file, entry.hunk)
        }
    }

    private static func normalizedLine(_ text: String) -> String {
        text.hasSuffix("\r") ? String(text.dropLast()) : text
    }

    /// Length-prefixed encoding prevents collisions when lines hold delimiters or newlines.
    private static func partKey(path: String, removed: [String], added: [String]) -> Data {
        var data = Data()
        func appendField(_ tag: UInt8, _ text: String) {
            let bytes = Data(text.utf8)
            data.append(tag)
            var length = UInt64(bytes.count).bigEndian
            withUnsafeBytes(of: &length) { data.append(contentsOf: $0) }
            data.append(bytes)
        }
        appendField(0x50, path)
        for line in removed { appendField(0x2D, line) }
        for line in added { appendField(0x2B, line) }
        return data
    }

    private static func partID(key: Data, occurrence: Int) -> String {
        var data = key
        data.append(0x23)
        var index = UInt64(occurrence).bigEndian
        withUnsafeBytes(of: &index) { data.append(contentsOf: $0) }
        return DiffParser.sha256Hex(data)
    }

    private static func readSymlinkTarget(at path: String, path relPath: String) throws -> Data {
        var capacity = 1024
        while capacity <= 65536 {
            var buffer = [CChar](repeating: 0, count: capacity)
            let count = buffer.withUnsafeMutableBufferPointer { ptr -> Int in
                guard let base = ptr.baseAddress else { return -1 }
                return Darwin.readlink(path, base, capacity)
            }
            if count < 0 {
                throw Trouble("Could not read \(relPath).")
            }
            if count < capacity {
                return buffer.withUnsafeBytes { Data($0.prefix(count)) }
            }
            capacity *= 2
        }
        throw Trouble("Could not read \(relPath).")
    }

    private static func openRegularFile(in worktree: Worktree, relativePath: String) throws -> (fd: Int32, info: stat)? {
        let rootReal = realPath(worktree.rootPath)
        let fullURL = worktree.rootURL.appendingPathComponent(relativePath)
        let parentReal = realPath(fullURL.deletingLastPathComponent().path)
        guard rootReal == "/" || parentReal == rootReal || parentReal.hasPrefix(rootReal + "/") else {
            throw Trouble("This file is outside of the project.", .outside)
        }
        let fd = Darwin.open(fullURL.path, O_RDONLY | O_NONBLOCK | O_NOFOLLOW | O_CLOEXEC)
        guard fd >= 0 else {
            let err = errno
            if err == ENOENT || err == ENOTDIR { return nil }
            if err == ELOOP { throw Trouble("This section changed on disk. Reload changes before discarding it.") }
            throw Trouble("Could not read \(relativePath).")
        }
        var info = stat()
        guard fstat(fd, &info) == 0 else {
            Darwin.close(fd)
            throw Trouble("Could not read \(relativePath).")
        }
        guard (info.st_mode & S_IFMT) == S_IFREG else {
            Darwin.close(fd)
            throw Trouble("This section changed on disk. Reload changes before discarding it.")
        }
        return (fd, info)
    }

    private static func hashFileDescriptor(_ fd: Int32, path relPath: String) throws -> String {
        var hasher = SHA256()
        var buffer = [UInt8](repeating: 0, count: 65536)
        while true {
            let count = buffer.withUnsafeMutableBufferPointer { ptr -> Int in
                guard let base = ptr.baseAddress else { return -1 }
                return Darwin.read(fd, base, ptr.count)
            }
            if count > 0 {
                buffer.withUnsafeBytes { bytes in
                    hasher.update(bufferPointer: UnsafeRawBufferPointer(rebasing: bytes.prefix(count)))
                }
            } else if count == 0 {
                break
            } else if errno != EINTR {
                throw Trouble("Could not read \(relPath).")
            }
        }
        return hasher.finalize().map { String(format: "%02x", $0) }.joined()
    }

    private static func readFileDescriptor(_ fd: Int32, path relPath: String, maxBytes: Int) throws -> (data: Data, exceeded: Bool) {
        var data = Data()
        var buffer = [UInt8](repeating: 0, count: 65536)
        while true {
            let want = min(buffer.count, maxBytes + 1 - data.count)
            let count = buffer.withUnsafeMutableBufferPointer { ptr -> Int in
                guard let base = ptr.baseAddress else { return -1 }
                return Darwin.read(fd, base, want)
            }
            if count > 0 {
                buffer.withUnsafeBytes { data.append(contentsOf: $0.prefix(count)) }
                if data.count > maxBytes { return (Data(), true) }
            } else if count == 0 {
                return (data, false)
            } else if errno != EINTR {
                throw Trouble("Could not read \(relPath).")
            }
        }
    }

    private static func fileContentHash(in worktree: Worktree, path relPath: String) throws -> String? {
        let rootReal = realPath(worktree.rootPath)
        let fullURL = worktree.rootURL.appendingPathComponent(relPath)
        var info = stat()
        guard lstat(fullURL.path, &info) == 0 else {
            if errno == ENOENT || errno == ENOTDIR { return nil }
            throw Trouble("Could not read \(relPath).")
        }
        let parentReal = realPath(fullURL.deletingLastPathComponent().path)
        guard rootReal == "/" || parentReal == rootReal || parentReal.hasPrefix(rootReal + "/") else {
            throw Trouble("This file is outside of the project.", .outside)
        }
        switch info.st_mode & S_IFMT {
        case S_IFLNK:
            let target = try readSymlinkTarget(at: fullURL.path, path: relPath)
            return "symlink:\(DiffParser.sha256Hex(target))"
        case S_IFREG:
            guard let opened = try openRegularFile(in: worktree, relativePath: relPath) else { return nil }
            defer { Darwin.close(opened.fd) }
            return try hashFileDescriptor(opened.fd, path: relPath)
        case S_IFDIR:
            return "dir"
        default:
            return "special:\(info.st_mode & S_IFMT)"
        }
    }

    private static func untrackedDiffFile(relativePath: String, in worktree: Worktree) throws -> DiffFile? {
        let fullURL = worktree.rootURL.appendingPathComponent(relativePath)
        var info = stat()
        guard lstat(fullURL.path, &info) == 0 else { return nil }
        let rootReal = realPath(worktree.rootPath)
        let parentReal = realPath(fullURL.deletingLastPathComponent().path)
        guard rootReal == "/" || parentReal == rootReal || parentReal.hasPrefix(rootReal + "/") else {
            throw Trouble("This file is outside of the project.", .outside)
        }
        let fileType = info.st_mode & S_IFMT
        guard fileType == S_IFREG else { return nil }
        let emptyOID = "0000000000000000000000000000000000000000"
        let maxBytes = 512 * 1024
        if info.st_size > maxBytes {
            return DiffFile(
                id: "\(DiffLayer.untracked.rawValue):\(relativePath)",
                path: relativePath,
                layer: .untracked,
                status: .untracked,
                oldBlobOID: emptyOID,
                newBlobOID: "large-\(info.st_size)",
                isLarge: true
            )
        }
        guard let opened = try openRegularFile(in: worktree, relativePath: relativePath) else { return nil }
        defer { Darwin.close(opened.fd) }
        if opened.info.st_size > maxBytes {
            return DiffFile(
                id: "\(DiffLayer.untracked.rawValue):\(relativePath)",
                path: relativePath,
                layer: .untracked,
                status: .untracked,
                oldBlobOID: emptyOID,
                newBlobOID: "large-\(opened.info.st_size)",
                isLarge: true
            )
        }
        let readResult = try readFileDescriptor(opened.fd, path: relativePath, maxBytes: maxBytes)
        if readResult.exceeded {
            return DiffFile(
                id: "\(DiffLayer.untracked.rawValue):\(relativePath)",
                path: relativePath,
                layer: .untracked,
                status: .untracked,
                oldBlobOID: emptyOID,
                newBlobOID: "large",
                isLarge: true
            )
        }
        let data = readResult.data
        if data.prefix(8192).contains(0) {
            return DiffFile(
                id: "\(DiffLayer.untracked.rawValue):\(relativePath)",
                path: relativePath,
                layer: .untracked,
                status: .binary,
                oldBlobOID: emptyOID,
                newBlobOID: DiffParser.sha256Hex(data),
                isBinary: true
            )
        }
        if data.isEmpty {
            return DiffFile(
                id: "\(DiffLayer.untracked.rawValue):\(relativePath)",
                path: relativePath,
                layer: .untracked,
                status: .untracked,
                oldBlobOID: emptyOID,
                newBlobOID: DiffParser.sha256Hex(data)
            )
        }

        // Preserve exact line endings and trailing-newline markers so `git apply -R` matches on disk.
        var rawLines = data.split(separator: UInt8(ascii: "\n"), omittingEmptySubsequences: false)
        let hasTrailingNewline = data.last == UInt8(ascii: "\n")
        if hasTrailingNewline { rawLines.removeLast() }
        let oldField = gitPathField("a", relativePath)
        let newField = gitPathField("b", relativePath)
        let mode = (opened.info.st_mode & 0o111) != 0 ? "100755" : "100644"
        var patch = Data("diff --git \(oldField) \(newField)\nnew file mode \(mode)\n--- /dev/null\n+++ \(newField)\t\n@@ -0,0 +1,\(rawLines.count) @@\n".utf8)
        for line in rawLines {
            patch.append(UInt8(ascii: "+"))
            patch.append(contentsOf: line)
            patch.append(UInt8(ascii: "\n"))
        }
        if !hasTrailingNewline {
            patch.append(contentsOf: "\\ No newline at end of file\n".utf8)
        }
        guard let parsed = DiffParser.parseUnifiedDiff(patch, layer: .untracked, worktreeID: worktree.id, approvals: []).first else {
            return nil
        }
        return DiffFile(
            id: parsed.id,
            path: parsed.path,
            oldPath: parsed.oldPath,
            layer: .untracked,
            status: .untracked,
            oldBlobOID: parsed.oldBlobOID,
            newBlobOID: DiffParser.sha256Hex(data),
            isBinary: parsed.isBinary,
            isLarge: parsed.isLarge,
            isLockfile: parsed.isLockfile,
            headerLines: parsed.headerLines,
            hunks: parsed.hunks
        )
    }

    private static func gitPathField(_ side: String, _ path: String) -> String {
        let raw = Array(path.utf8)
        let needsQuoting = raw.contains { $0 < 0x20 || $0 == 0x7F || $0 == UInt8(ascii: "\"") || $0 == UInt8(ascii: "\\") }
        guard needsQuoting else { return "\(side)/\(path)" }
        var out = Array("\"\(side)/".utf8)
        for byte in raw {
            switch byte {
            case UInt8(ascii: "\\"): out += [0x5C, 0x5C]
            case UInt8(ascii: "\""): out += [0x5C, 0x22]
            case 7: out += Array("\\a".utf8)
            case 8: out += Array("\\b".utf8)
            case 9: out += Array("\\t".utf8)
            case 10: out += Array("\\n".utf8)
            case 11: out += Array("\\v".utf8)
            case 12: out += Array("\\f".utf8)
            case 13: out += Array("\\r".utf8)
            case 0..<0x20, 0x7F: out += Array(String(format: "\\%03o", byte).utf8)
            default: out.append(byte)
            }
        }
        out.append(UInt8(ascii: "\""))
        return String(decoding: out, as: UTF8.self)
    }
}