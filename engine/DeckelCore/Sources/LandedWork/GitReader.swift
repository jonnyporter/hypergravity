import CommandRunner
import DeckelModel
import Foundation
import GitWorkspace

enum LandedStop: Error, Equatable {
    case timeLimit
    /// Git printed more than this check is prepared to hold.
    case tooLarge
}

/// Runs Git commands that only read, within one shared time limit.
///
/// Every command used here is one that looks at objects, refs or logs. Nothing takes the index lock,
/// and objects made for unsaved files go to a scratch folder through `environment`.
struct GitReader: Sendable {
    let runner: CommandRunner
    let directory: URL
    var environment: [String: String] = [:]
    let deadline: Date

    /// The user's own diff and log settings must not change the results, and a file can be named like a pattern.
    private static let fixedConfig = [
        "--literal-pathspecs", "-c", "core.quotePath=false", "-c", "log.showSignature=false", "-c", "diff.renameLimit=1000",
    ]
    /// Text files that are larger than this many megabytes are compared as a whole, not line by line.
    var largestText = 2
    /// The empty tree, when `.gitattributes` must not decide which files are text. Many projects say `-diff` for their lock files,
    /// and Git still merges them line by line.
    var attributeSource: String?
    static let diffFormat = [
        "--no-ext-diff", "--no-textconv", "--no-color", "--full-index", "--src-prefix=a/", "--dst-prefix=b/",
        "--submodule=short", "--inter-hunk-context=0",
    ]
    static let pathBatch = 300

    func checkTime() throws {
        try Task.checkCancellation()
        if Date() >= deadline { throw LandedStop.timeLimit }
    }

    func run(_ arguments: [String], stdin: Data? = nil, maxBytes: Int = 64 * 1024 * 1024) async throws -> CommandResult {
        try checkTime()
        var environment = environment, config = Self.fixedConfig + ["-c", "core.bigFileThreshold=\(largestText)m"]
        if let attributeSource, let command = arguments.first, ["diff", "diff-tree", "log"].contains(command) {
            environment["GIT_ATTR_SOURCE"] = attributeSource
            config += ["-c", "core.attributesFile=/dev/null"]
        }
        let result = try await runner.runGit(
            config + arguments, in: directory, extraEnvironment: environment, stdinData: stdin,
            timeoutSeconds: max(0.2, deadline.timeIntervalSinceNow), maxOutputBytes: maxBytes
        )
        if result.timedOut { throw LandedStop.timeLimit }
        return result
    }

    func data(_ arguments: [String], stdin: Data? = nil, maxBytes: Int = 64 * 1024 * 1024) async throws -> Data {
        let result = try await run(arguments, stdin: stdin, maxBytes: maxBytes)
        if result.outputTruncated { throw LandedStop.tooLarge }
        guard result.succeeded else {
            throw DeckelError.commandFailed(
                executable: "git \(arguments.first ?? "")", exitCode: result.exitCode, stderr: String(result.stderrString.prefix(400))
            )
        }
        return result.stdout
    }

    /// One line of output, or nil when Git has no answer.
    func line(_ arguments: [String]) async throws -> String? {
        let result = try await run(arguments)
        guard result.succeeded else { return nil }
        let text = result.stdoutString.trimmingCharacters(in: .whitespacesAndNewlines)
        return text.isEmpty ? nil : text
    }

    func lines(_ arguments: [String]) async throws -> [String] {
        String(decoding: try await data(arguments), as: UTF8.self).split(separator: "\n").map(String.init)
    }

    static func splitNUL(_ data: Data) -> [String] {
        data.split(separator: 0, omittingEmptySubsequences: true).map { String(decoding: $0, as: UTF8.self) }
    }

    // MARK: - Diffs

    /// Differences between two trees, commits or tags, for all files or for the named ones.
    func diff(_ old: String, _ new: String, options: [String], paths: [String]? = nil) async throws -> [DiffFile] {
        var files: [DiffFile] = []
        for batch in Self.batches(paths) {
            let output = try await data(
                ["diff-tree", "-r", "-p"] + Self.diffFormat + options + [old, new] + (batch.map { ["--"] + $0 } ?? [])
            )
            try checkTime()
            files += DiffParser.parseUnifiedDiff(output, layer: .working, worktreeID: "", approvals: [])
        }
        return files
    }

    private static func batches(_ paths: [String]?) -> [[String]?] {
        guard let paths else { return [nil] }
        return stride(from: 0, to: paths.count, by: pathBatch).map { Array(paths[$0..<min($0 + pathBatch, paths.count)]) }
    }

    // MARK: - History

    private static let historyFormat = "--format=%x01%H%x00%P%x00%ae%x00%at%x00%an%x00%ct%x00%s%x00%b%x02"

    /// Commits of a range with their changes, newest first.
    func history(_ range: [String], options: [String], paths: [String]? = nil, maxBytes: Int = 64 * 1024 * 1024) async throws -> [HistoryCommit] {
        var commits: [HistoryCommit] = []
        var positions: [String: Int] = [:]
        for batch in Self.batches(paths) {
            let output = try await data(
                ["log", "-p", "--no-renames", Self.historyFormat] + Self.diffFormat + options + range + (batch.map { ["--"] + $0 } ?? ["--"]),
                maxBytes: maxBytes
            )
            try checkTime()
            for commit in HistoryCommit.parse(output) {
                if let known = positions[commit.oid] {
                    commits[known].files += commit.files
                } else {
                    positions[commit.oid] = commits.count
                    commits.append(commit)
                }
            }
        }
        // Batches of paths can each start with a different commit, so restore the order.
        if let paths, paths.count > Self.pathBatch {
            let order = try await lines(["rev-list"] + options.filter { $0 == "--first-parent" || $0 == "--no-merges" } + range + ["--"])
            let rank = Dictionary(order.enumerated().map { ($1, $0) }, uniquingKeysWith: { first, _ in first })
            commits.sort { rank[$0.oid] ?? .max < rank[$1.oid] ?? .max }
        }
        return commits
    }

    func commit(_ name: String) async throws -> HistoryCommit? {
        let result = try await run(["log", "-1", "--no-patch", Self.historyFormat, name, "--"])
        return result.succeeded ? HistoryCommit.parse(result.stdout).first : nil
    }

    // MARK: - Objects

    /// Contents of many blobs in one go. A name that does not exist is left out of the result.
    func contents(_ names: [String]) async throws -> [String: Data] {
        let unique = Array(Set(names.filter { !$0.contains("\n") && !$0.contains("\r") }))
        guard !unique.isEmpty else { return [:] }
        let output = try await data(
            ["cat-file", "--batch"], stdin: Data((unique.joined(separator: "\n") + "\n").utf8), maxBytes: 192 * 1024 * 1024
        )
        return Self.parseBatchOutput(output, names: unique)
    }

    static func parseBatchOutput(_ output: Data, names: [String]) -> [String: Data] {
        var result: [String: Data] = [:]
        var position = output.startIndex
        for name in names {
            guard position < output.endIndex,
                  let end = output[position...].firstIndex(of: 0x0A) else { break }
            // <oid> <type> <size>, or <name> missing
            let header = String(decoding: output[position..<end], as: UTF8.self)
            position = output.index(after: end)
            let fields = header.split(separator: " ")
            guard !header.hasSuffix(" missing"), !header.hasSuffix(" ambiguous"), fields.count == 3 else { continue }
            guard let size = Int(fields[2]),
                  size >= 0,
                  output.distance(from: position, to: output.endIndex) > size else { break }
            let stop = output.index(position, offsetBy: size)
            if fields[1] == "blob" { result[name] = Data(output[position..<stop]) }
            position = output.index(after: stop)
        }
        return result
    }
}

/// A commit together with what it changed.
struct HistoryCommit: Sendable {
    let oid: String
    let parents: [String]
    let authorEmail: String
    let authorTime: String
    let author: String
    let date: Date
    let subject: String
    let body: String
    var files: [DiffFile] = []

    var isMerge: Bool { parents.count > 1 }
    /// Stays the same when a commit is rebased or cherry-picked. Several agents often share one author and can
    /// commit in the same second, so the subject is part of it.
    var identity: String { "\(authorEmail)\0\(authorTime)\0\(subject)" }
    var short: String { String(oid.prefix(8)) }
    var summary: LandedCommit { LandedCommit(oid: oid, subject: subject, author: author, date: date) }
    /// Short name and subject for a sentence.
    var title: String { "\(short) \"\(subject.prefix(80))\"" }

    /// The marker byte cannot start a line of a patch, so it always starts a commit.
    static func parse(_ data: Data) -> [HistoryCommit] {
        var commits: [HistoryCommit] = []
        var starts: [Data.Index] = []
        var atLineStart = true
        for index in data.indices {
            if atLineStart, data[index] == 0x01 { starts.append(index) }
            atLineStart = data[index] == 0x0A
        }
        for (number, start) in starts.enumerated() {
            let end = number + 1 < starts.count ? starts[number + 1] : data.endIndex
            guard let headerEnd = data[start..<end].firstIndex(of: 0x02) else { continue }
            let fields = data[data.index(after: start)..<headerEnd].split(separator: 0, omittingEmptySubsequences: false)
                .map { String(decoding: $0, as: UTF8.self) }
            guard fields.count >= 8 else { continue }
            let patch = Data(data[data.index(after: headerEnd)..<end])
            commits.append(HistoryCommit(
                oid: fields[0], parents: fields[1].split(separator: " ").map(String.init), authorEmail: fields[2], authorTime: fields[3],
                author: fields[4], date: Date(timeIntervalSince1970: Double(fields[5]) ?? 0), subject: fields[6], body: fields[7],
                files: DiffParser.parseUnifiedDiff(patch, layer: .working, worktreeID: "", approvals: [])
            ))
        }
        return commits
    }
}

extension DiffFile {
    private func header(_ prefix: String) -> String? {
        headerLines.first { $0.hasPrefix(prefix) }.map { String($0.dropFirst(prefix.count)) }
    }

    var isNewFile: Bool { header("new file mode ") != nil }
    var isDeletedFile: Bool { header("deleted file mode ") != nil }
    /// Mode after the change, when the patch names one.
    var newMode: String? {
        header("new file mode ") ?? header("new mode ")
            ?? (isDeletedFile ? nil : header("index ")?.split(separator: " ").dropFirst().first.map(String.init))
    }
    var changedModes: (old: String, new: String)? {
        guard let old = header("old mode "), let new = header("new mode ") else { return nil }
        return (old, new)
    }
    var isSubmodule: Bool { newMode == "160000" || header("deleted file mode ") == "160000" }
    /// A pure mode change or a pure rename has no blob names in its patch.
    var hasBlobs: Bool { header("index ") != nil }
}
