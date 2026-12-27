import CommandRunner
import DeckelModel
import Foundation

extension GitWorkspaceService {
    /// A directory conflict may have no unmerged index entries. Git still
    /// names the paths in its NUL-separated messages after the empty field.
    package static func conflictPaths(_ output: Data) -> [String] {
        let fields = output.split(separator: 0, omittingEmptySubsequences: false).dropFirst()
        var paths = Set(fields.prefix { !$0.isEmpty }.map { String(decoding: $0, as: UTF8.self) })
        var messages = fields.drop { !$0.isEmpty }.dropFirst()
        while let field = messages.first, let count = Int(String(decoding: field, as: UTF8.self)),
              count >= 0, count <= messages.count - 3 {
            messages = messages.dropFirst()
            if messages[messages.startIndex + count].starts(with: "CONFLICT".utf8) {
                paths.formUnion(messages.prefix(count).map { String(decoding: $0, as: UTF8.self) })
            }
            messages = messages.dropFirst(count + 2)
        }
        return paths.sorted()
    }

    /// Joins two worktrees in a scratch folder and returns the places where Git cannot decide.
    /// Unsaved and uncommitted files count, as in the conflict radar. Nothing in the repository changes.
    public func clashDetail(workspace: Workspace, conflict: ConflictItem) async -> ClashDetail? {
        guard let first = workspace.worktrees.first(where: { $0.id == conflict.worktreeAID }),
              let second = workspace.worktrees.first(where: { $0.id == conflict.worktreeBID }),
              let scratch = RadarScratch(commonGitDir: workspace.commonGitDir) else { return nil }
        defer { scratch.remove() }
        guard let firstCommit = await createEphemeralSnapshotCommit(worktree: first, scratch: scratch),
              let secondCommit = await createEphemeralSnapshotCommit(worktree: second, scratch: scratch) else { return nil }
        let detail = await clashDetail(first: firstCommit, second: secondCommit, in: first.rootURL, scratch: scratch)
        return detail.flatMap { $0.isEmpty ? nil : $0 }
    }

    /// The same for two commits, which may be snapshots that only the scratch folder has. Nil when Git could not try it.
    func clashDetail(first firstCommit: String, second secondCommit: String, in directory: URL, scratch: RadarScratch) async -> ClashDetail? {
        func git(_ arguments: [String]) async -> CommandResult? {
            try? await runner.runGit(
                arguments, in: directory, extraEnvironment: ["GIT_OBJECT_DIRECTORY": scratch.objects.path], timeoutSeconds: 30
            )
        }
        guard let merge = await git([
            "-c", "merge.conflictStyle=zdiff3", "merge-tree", "--write-tree", "--name-only", "-z", "--messages", "--allow-unrelated-histories",
            firstCommit, secondCommit,
        ]), [0, 1].contains(merge.exitCode) else { return nil }
        if merge.exitCode == 0 { return ClashDetail(places: [], wholeFiles: []) }
        let tree = String(decoding: merge.stdout.prefix { $0 != 0 }, as: UTF8.self)

        var places: [ClashDetail.Place] = []
        var wholeFiles: [String] = []
        for path in Self.conflictPaths(merge.stdout) {
            func text(_ commit: String) async -> Data {
                guard let result = await git(["cat-file", "blob", "\(commit):\(path)"]), result.succeeded else { return Data() }
                return result.stdout
            }
            let found = Self.clashes(
                in: await text(tree), path: path, firstID: places.count, labels: (firstCommit, secondCommit),
                sides: (await text(firstCommit), await text(secondCommit))
            )
            if found.isEmpty { wholeFiles.append(path) } else { places += found }
        }
        return ClashDetail(places: places, wholeFiles: wholeFiles)
    }

    /// Reads the places between conflict markers. The labels are commit names, so text that only looks like a marker is left alone.
    static func clashes(
        in text: Data, path: String, firstID: Int, labels: (first: String, second: String), sides: (first: Data, second: Data), context: Int = 3
    ) -> [ClashDetail.Place] {
        let lines = self.lines(text), firstFile = self.lines(sides.first), secondFile = self.lines(sides.second)
        let open = "<<<<<<< \(labels.first)", close = ">>>>>>> \(labels.second)"
        var places: [ClashDetail.Place] = []
        var shared: [String] = []
        var index = 0
        while index < lines.count {
            guard lines[index].hasPrefix(open),
                  let middle = lines[index...].firstIndex(of: "======="),
                  let end = lines[middle...].firstIndex(where: { $0.hasPrefix(close) }) else {
                shared.append(lines[index])
                index += 1
                continue
            }
            let before = Array(shared.suffix(context))
            // The common ancestor stands between the first side and the middle.
            let ancestor = lines[index..<middle].lastIndex { $0.hasPrefix("||||||| ") }
            let first = Array(lines[(index + 1)..<(ancestor ?? middle)]), second = Array(lines[(middle + 1)..<end])
            let base = ancestor.map { Array(lines[($0 + 1)..<middle]) } ?? []
            var after = Array(lines[(end + 1)...].prefix(context).prefix { !$0.hasPrefix(open) })
            // The empty piece behind the last line break is not a line.
            if end + 1 + after.count == lines.count, after.last == "" { after.removeLast() }
            let (above, below, starts) = surroundings(before, after, around: (first, second), in: (firstFile, secondFile), near: index)
            places.append(ClashDetail.Place(
                id: firstID + places.count, path: path, before: above, base: base, first: first, second: second, after: below,
                firstStart: starts?.first, secondStart: starts?.second
            ))
            shared = []
            index = end + 1
        }
        return places
    }

    private static func lines(_ text: Data) -> [String] {
        // Split as bytes: in Swift a Windows line ending is one character of its own.
        text.split(separator: 0x0A, omittingEmptySubsequences: false).map { line in
            String(decoding: line.last == 0x0D ? line.dropLast() : line, as: UTF8.self)
        }
    }

    /// The joined file also has lines that only one side added, and its line numbers fit neither side.
    /// So only those neighbors stay that both files really have, and the numbers come from each side's own file.
    private static func surroundings(
        _ before: [String], _ after: [String], around sides: (first: [String], second: [String]), in files: (first: [String], second: [String]), near guess: Int
    ) -> (before: [String], after: [String], starts: (first: Int, second: Int)?) {
        func start(_ wanted: [String], _ file: [String]) -> Int? {
            guard !wanted.isEmpty, wanted.count <= file.count else { return nil }
            return (0...(file.count - wanted.count)).filter { Array(file[$0..<$0 + wanted.count]) == wanted }
                .min { abs($0 - guess) < abs($1 - guess) }.map { $0 + 1 }
        }
        let choices = (0...before.count).flatMap { above in (0...after.count).map { (above, $0) } }.sorted { $0.0 + $0.1 > $1.0 + $1.1 }
        for (above, below) in choices {
            let head = Array(before.suffix(above)), tail = Array(after.prefix(below))
            if let first = start(head + sides.first + tail, files.first), let second = start(head + sides.second + tail, files.second) {
                return (head, tail, (first, second))
            }
        }
        return (before, after, nil)
    }
}
