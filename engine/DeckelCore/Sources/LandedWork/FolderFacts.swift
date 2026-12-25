import CheckpointKit
import CommandRunner
import DeckelModel
import Foundation
import GitWorkspace

/// One folder: what was changed in it, and how that stands against the branch where it should end up.
public struct FolderFacts: Sendable {
    public enum FileKind: String, Sendable, Codable { case added, changed, deleted, renamed }

    public struct File: Sendable, Hashable {
        public var path: String
        public var oldPath: String?
        public var kind: FileKind
        /// Nil for files that are not text.
        public var added: Int?
        public var removed: Int?
        public var isCommitted: Bool
    }

    public var root: String
    public var branch: String?
    /// The commit the folder is on. Nil before the first one.
    public var tip: String?
    /// A mark for the exact content of the folder, also of what is not committed, whoever changed it.
    public var tree: String
    public var target: String?
    public var targetTip: String?
    /// Where the work starts. Everything after it counts.
    public var base: String?
    /// Commits since the work started, without merges.
    public var commits = 0
    /// Commits the target does not have, and commits of the target that are not here.
    public var ahead = 0
    public var behind = 0
    /// Name of a server, and the commits that none of its branches has.
    public var remote: String?
    public var unpushed = 0
    public var files: [File] = []
    /// New files that a build or an installation left there in the thousands. They are in no other number.
    public var heaps = FileHeaps()
    /// Files that Git could not join with the target, also those of a merge that is under way. Nil when it could not be tried.
    public var clash: [String]?
    /// Files that the target changed as well since the work left it. Git can join them, unless they are in `clash`.
    public var alsoChanged: [String] = []
    public var arrival = Arrival()

    public var openFiles: Int { files.count { !$0.isCommitted } }
}

/// Whether a piece of work is in the target.
public struct Arrival: Sendable {
    public enum State: String, Sendable, Codable {
        /// There is no work.
        case nothing
        /// It is not there yet, or not all of it.
        case open
        /// Every line is there, or was changed there later.
        case arrived
        /// It was brought in, and lines are missing.
        case lost
        /// The history does not say, or there was no time to find out.
        case unclear
    }

    public var state = State.nothing
    /// Lines that the work added.
    public var lines = 0
    /// Lines that were brought in and are not there now.
    public var missing = 0
    /// Lines that arrived and were changed there by something later.
    public var changed = 0
    /// The merge, or the last commit of the work when it went in without one.
    public var arrivedWith: LandedCommit?
    /// The commit that dropped the most of the missing lines.
    public var lostIn: LandedCommit?
    /// What is not simply there, the losses first.
    public var findings: [LandedFinding] = []
    public var isComplete = true
}

/// A stretch of work by its commits, whether or not a branch still holds them.
public struct WorkRange: Sendable, Hashable {
    /// Nil means the commit the folder is on, together with its open files.
    public var tip: String?
    /// Where it started, or empty for a repository that had no commit yet. Needed for work that went into the target
    /// without a merge, because nothing else remembers that.
    public var start: String?
    /// Only these files count, when several people or agents share a folder. Nil means all.
    public var paths: Set<String>?

    public init(tip: String? = nil, start: String? = nil, paths: Set<String>? = nil) {
        self.tip = tip
        self.start = start
        self.paths = paths
    }

    /// For a command line, which has to end somewhere.
    var pathList: [String] { paths.map { Array($0.sorted().prefix(2000)) } ?? [] }

    func includes(_ file: FolderFacts.File) -> Bool {
        guard let paths else { return true }
        return paths.contains(file.path) || file.oldPath.map(paths.contains) == true
    }
}

extension LandedWorkService {
    /// Reads one folder and nothing else of its repository, so it is quick enough to be asked after every change.
    /// With `isThorough` it also reads commits that no branch holds any more. They explain some losses better.
    public func facts(
        of folder: FolderReading, target wanted: String? = nil, range: WorkRange = WorkRange(), isThorough: Bool = false, timeLimitSeconds: Double = 30
    ) async throws -> FolderFacts {
        let worktree = folder.worktree
        let workspace = Workspace(
            id: worktree.commonDir, name: worktree.name, watchedRootPath: worktree.rootPath, commonGitDir: worktree.commonDir, worktrees: [worktree]
        )
        let (scratch, objects) = try Self.scratchObjects(for: workspace)
        defer { try? FileManager.default.removeItem(at: scratch) }
        let started = Date()
        let git = GitReader(
            runner: runner, directory: worktree.rootURL,
            environment: [
                "GIT_OBJECT_DIRECTORY": objects.path, "GIT_AUTHOR_NAME": "Deckel", "GIT_AUTHOR_EMAIL": "deckel@oovra.local",
                "GIT_COMMITTER_NAME": "Deckel", "GIT_COMMITTER_EMAIL": "deckel@oovra.local",
            ],
            deadline: started.addingTimeInterval(timeLimitSeconds)
        )
        let head = try await point(of: range, in: worktree, git: git)
        let openPaths = range.paths.map(folder.openPaths.intersection) ?? folder.openPaths
        var hasOpenFiles = range.tip == nil && !openPaths.isEmpty
        let committed: String? = if let head { try await git.data(["rev-parse", "--verify", "\(head)^{tree}"]).firstLine } else { nil }
        // The mark is for all that is in the folder, also when somebody else has open files there.
        var content = committed
        if committed == nil || range.tip == nil && !folder.openPaths.isEmpty {
            content = try await checkpointService.currentWorktreeTreeOID(worktree: worktree, objectDirectory: objects, withoutHeaps: true)
        }
        guard let tree = hasOpenFiles ? content : committed ?? content, let content else { throw DeckelError.notAGitRepository(worktree.rootPath) }
        var facts = FolderFacts(root: worktree.rootPath, branch: worktree.branch, tip: worktree.headOID, tree: content)
        if range.tip == nil, range.paths == nil { facts.heaps = folder.heaps }
        let emptyTree = try await git.line(["hash-object", "-t", "tree", "/dev/null"]) ?? "4b825dc642cb6eb9a060e54bf8d69288fbee4904"
        guard let head else {
            facts.files = try await files(from: emptyTree, to: tree, openPaths: openPaths, git: git).filter(range.includes)
            facts.arrival = Arrival(state: facts.files.isEmpty ? .nothing : .open, lines: facts.files.reduce(0) { $0 + ($1.added ?? 0) })
            return facts
        }
        async let server = server(of: range, point: head, git: git)
        // A merge under way counts as made. Otherwise all that it brings in would look like work of this folder.
        let isMerging = range.tip == nil && !folder.merging.isEmpty
        var point = head
        if isMerging {
            let parents = ([head] + folder.merging).flatMap { ["-p", $0] }
            point = try await git.data(["commit-tree", tree] + parents + ["-m", "merge under way"]).firstLine
            hasOpenFiles = false
        }
        var target = try? await Self.resolveTarget(git, workspace: workspace, requested: wanted)
        // The branch it was meant for can be gone meanwhile.
        if target == nil, wanted != nil { target = try? await Self.resolveTarget(git, workspace: workspace, requested: nil) }
        guard let target else {
            facts.base = head
            facts.files = try await files(from: head, to: tree, openPaths: openPaths, git: git).filter(range.includes)
            facts.arrival = Arrival(state: facts.files.isEmpty ? .nothing : .open, lines: facts.files.reduce(0) { $0 + ($1.added ?? 0) })
            (facts.remote, facts.unpushed) = try await server
            return facts
        }
        (facts.target, facts.targetTip) = (target.name, target.commit.oid)
        let sides = try await git.data(["rev-list", "--left-right", "--count", "\(target.commit.oid)...\(point)", "--"]).firstLine.split(separator: "\t")
        if sides.count == 2 { (facts.behind, facts.ahead) = (Int(sides[0]) ?? 0, (Int(sides[1]) ?? 0) - (isMerging ? 1 : 0)) }

        // Where the work starts. When all of it is in the target already, only a merge or the one who asks knows.
        let fork = try await git.line(["merge-base", point, target.commit.oid])
        let isContained = fork == point
        let isInside = isContained && !hasOpenFiles
        var survey = LandedSurvey(
            git: git, workspace: workspace, options: LandedOptions(target: target.name, timeLimitSeconds: timeLimitSeconds), started: started, scratchObjects: objects
        )
        var merge: HistoryCommit?
        facts.base = fork
        if isInside {
            try await survey.prepare(target: target.commit, name: target.name, emptyTree: emptyTree)
            merge = try await survey.mergeThatBrought(point)
        }
        if let merge {
            facts.base = try await git.line(["merge-base", merge.parents[0], point])
        } else if isContained, range.start == "" {
            facts.base = nil
        } else if isContained, let start = range.start, start != point, try await git.run(["merge-base", "--is-ancestor", start, point]).succeeded {
            facts.base = start
        }
        let base = facts.base ?? emptyTree
        facts.files = try await files(
            from: base, to: tree, openPaths: hasOpenFiles || isMerging ? openPaths : [], isMerging: isMerging, git: git
        ).filter(range.includes)
        facts.arrival.lines = facts.files.reduce(0) { $0 + ($1.added ?? 0) }
        (facts.remote, facts.unpushed) = try await server
        if base != point {
            let since = facts.base.map { ["^\($0)"] } ?? []
            facts.commits = Int(try await git.line(["rev-list", "--count", "--no-merges", point] + since + ["--"] + range.pathList) ?? "") ?? 0
        }
        guard !facts.files.isEmpty else {
            facts.clash = []
            return facts
        }

        if isInside || facts.behind == 0 {
            facts.clash = []
        } else {
            let commit = hasOpenFiles ? try await git.data(["commit-tree", tree, "-p", point, "-m", "open files"]).firstLine : point
            let attempt = try await git.run([
                "merge-tree", "--write-tree", "--name-only", "-z", "--no-messages", "--allow-unrelated-histories", target.commit.oid, commit,
            ])
            if attempt.exitCode == 0 { facts.clash = [] }
            if attempt.exitCode == 1 { facts.clash = Set(GitReader.splitNUL(attempt.stdout).dropFirst()).filter { range.paths?.contains($0) ?? true }.sorted() }
        }
        if isMerging, !folder.unmergedPaths.isEmpty {
            facts.clash = Set(facts.clash ?? []).union(folder.unmergedPaths.filter { range.paths?.contains($0) ?? true }).sorted()
        }

        // Nothing of it can be there while the target has not changed any of these files.
        if !isInside {
            var isUntouched = facts.behind == 0
            if !isUntouched, let fork {
                let theirs = Set(GitReader.splitNUL(try await git.data(["diff-tree", "-r", "--name-only", "--no-renames", "-z", fork, target.commit.oid])))
                facts.alsoChanged = theirs.intersection(facts.files.flatMap { [$0.path] + ($0.oldPath.map { [$0] } ?? []) }).sorted()
                isUntouched = facts.alsoChanged.isEmpty
            }
            if isUntouched {
                facts.arrival.state = .open
                return facts
            }
            try await survey.prepare(target: target.commit, name: target.name, emptyTree: emptyTree)
        }
        var segments: [Segment] = []
        if base != point {
            segments.append(Segment(
                sourceID: "work", base: facts.base, tip: point, relation: merge.map { .merged($0) } ?? .branch, fork: facts.base,
                commits: facts.base.map { "\($0)..\(point)" } ?? point
            ))
        }
        if hasOpenFiles { segments.append(Segment(sourceID: "work", base: point, tip: tree, relation: .uncommitted, fork: fork)) }
        if range.paths != nil {
            let paths = facts.files.flatMap { [$0.path] + ($0.oldPath.map { [$0] } ?? []) }
            for index in segments.indices { segments[index].paths = paths }
        }
        let source = LandedSource(id: "work", name: worktree.displayBranch, kind: .branch, worktreePath: worktree.rootPath, tipOID: point)
        facts.arrival = try await survey.arrival(of: segments, source: source, isInside: isInside, lines: facts.arrival.lines, isThorough: isThorough)
        if facts.arrival.state != .open {
            facts.arrival.arrivedWith = if let merge { merge.summary } else if isInside { try await git.commit(point)?.summary } else { nil }
        }
        return facts
    }

    private func point(of range: WorkRange, in worktree: Worktree, git: GitReader) async throws -> String? {
        guard let tip = range.tip else { return worktree.headOID }
        guard !tip.isEmpty, !tip.hasPrefix("-"), let oid = try await git.line(["rev-parse", "--verify", "-q", "\(tip)^{commit}"]) else {
            throw DeckelError.invalidPath("\(tip) is not a commit of \(worktree.name)")
        }
        return oid
    }

    private func server(of range: WorkRange, point: String, git: GitReader) async throws -> (name: String?, unpushed: Int) {
        let names = try await git.lines(["remote"])
        guard !names.isEmpty else { return (nil, 0) }
        // In a shared folder only the commits since the work started count, and only those with its files.
        let since = range.paths == nil ? [] : [range.start ?? ""].filter { !$0.isEmpty }
        let count = try await git.line(["rev-list", "--count", point, "--not", "--remotes"] + since + ["--"] + range.pathList)
        return (names.contains("origin") ? "origin" : names[0], count.flatMap(Int.init) ?? 0)
    }

    private func files(
        from base: String, to tree: String, openPaths: Set<String>, isMerging: Bool = false, git: GitReader
    ) async throws -> [FolderFacts.File] {
        let options = ["diff-tree", "-r", "-M", "-z"]
        async let raw = git.data(options + ["--raw", base, tree])
        async let stat = git.data(options + ["--numstat", base, tree])
        var counts: [String: (added: Int?, removed: Int?)] = [:]
        // <added>\t<removed>\t<path>, and for a renamed file the path is empty and both names follow.
        let fields = try await stat.split(separator: 0, omittingEmptySubsequences: false).map { String(decoding: $0, as: UTF8.self) }
        var index = 0
        while index < fields.count {
            let columns = fields[index].split(separator: "\t", maxSplits: 2, omittingEmptySubsequences: false).map(String.init)
            guard columns.count == 3 else { index += 1; continue }
            let isPair = columns[2].isEmpty && index + 2 < fields.count
            counts[isPair ? fields[index + 2] : columns[2]] = (Int(columns[0]), Int(columns[1]))
            index += isPair ? 3 : 1
        }
        var result = RawChange.parse(try await raw).map { change in
            let isOpen = openPaths.contains(change.path) || change.oldPath.map(openPaths.contains) == true
            return FolderFacts.File(
                path: change.path, oldPath: change.oldPath, kind: change.isAdded ? .added : change.isDeleted ? .deleted : change.isRenamed ? .renamed : .changed,
                added: counts[change.path]?.added, removed: counts[change.path]?.removed, isCommitted: !isOpen
            )
        }
        // A file can be back at the text it started from, and still be open because a commit in between says otherwise.
        // In a merge it is one that came from the other side.
        if isMerging { return result.sorted { $0.path < $1.path } }
        let known = Set(result.flatMap { [$0.path] + ($0.oldPath.map { [$0] } ?? []) })
        result += openPaths.subtracting(known).map { FolderFacts.File(path: $0, kind: .changed, added: 0, removed: 0, isCommitted: false) }
        return result.sorted { $0.path < $1.path }
    }
}

extension LandedSurvey {
    /// What has to be known about the target before anything can be compared with it.
    mutating func prepare(target: HistoryCommit, name: String, emptyTree: String) async throws {
        (self.target, targetName, self.emptyTree) = (target, name, emptyTree)
        isShallow = try await git.line(["rev-parse", "--is-shallow-repository"]) == "true"
        mainline = try await git.lines(["rev-list", "--first-parent", "--parents", "--max-count=20000", target.oid]).map { line in
            let fields = line.split(separator: " ").map(String.init)
            return (fields[0], Array(fields.dropFirst()))
        }
    }

    /// Compares one piece of work. What else happened in the repository is only read when something is not there:
    /// it explains a loss, and collecting it takes long in a large repository.
    mutating func arrival(of segments: [Segment], source: LandedSource, isInside: Bool, lines: Int, isThorough: Bool) async throws -> Arrival {
        var result = Arrival(state: .open, lines: lines)
        do {
            let run = LandedRun(git: git, target: target, targetName: targetName, emptyTree: emptyTree, tree: try await readTargetTree())
            func evaluate() async throws -> [ChangeResult] {
                var found: [ChangeResult] = []
                for segment in segments { found += try await run.evaluate(segment) }
                return found
            }
            var changes = try await evaluate()
            let settled: Set<LandedStatus> = [.landed, .neverMerged, .uncommitted]
            if changes.contains(where: { !settled.contains($0.status) }) {
                let fork = segments.first?.fork
                let former = isThorough ? try await formerCommits().all : []
                await run.setSurroundings(rivals: try await rivals(since: fork, except: segments.map(\.tip)), former: former, liveTips: [])
                changes = try await evaluate()
            }

            // A branch goes on after part of it was brought in. What never arrived is simply still open.
            func isLost(_ change: ChangeResult) -> Bool { change.isTakenBack || (change.status == .missing && (isInside || change.later != nil)) }
            let lost = changes.filter(isLost)
            let open = changes.filter { !isLost($0) && $0.status.isOutstanding }
            if !lost.isEmpty {
                result.state = .lost
            } else if !open.isEmpty {
                result.state = .open
            } else {
                result.state = changes.contains { $0.status == .unclear } ? .unclear : .arrived
            }
            var perCommit: [String: Int] = [:]
            for change in lost {
                let count = max(1, change.count)
                result.missing += count
                if let later = change.later { perCommit[later.oid, default: 0] += count }
            }
            let worst = perCommit.max { ($0.value, $1.key) < ($1.value, $0.key) }?.key
            result.lostIn = lost.first { $0.later?.oid == worst && worst != nil }?.later?.summary
            result.changed = changes.reduce(0) { $0 + ($1.isTakenBack ? 0 : $1.changed) }
            let ordered = lost + open + changes.filter { $0.status == .unclear || $0.status == .changedLater }
            result.findings = ordered.enumerated().map { finding($1, source: source, place: source.name, number: $0) }
        } catch LandedStop.timeLimit {
            (result.state, result.isComplete) = (.unclear, false)
        } catch LandedStop.tooLarge {
            (result.state, result.isComplete) = (.unclear, false)
        }
        if isShallow, result.state == .lost || result.state == .unclear { (result.state, result.isComplete) = (.unclear, false) }
        return result
    }

    /// Other work that went into the target since then, or is on a branch. One of them may have replaced something.
    private func rivals(since fork: String?, except tips: [String]) async throws -> [LandedRun.Rival] {
        var result: [LandedRun.Rival] = []
        let after = fork.map { fork in mainline.prefix { $0.oid != fork } } ?? mainline[...]
        for entry in after.filter({ $0.parents.count > 1 }).prefix(50) {
            for side in entry.parents.dropFirst() where !tips.contains(side) {
                guard let base = try await git.line(["merge-base", entry.parents[0], side]), base != side else { continue }
                let subject = try await git.commit(entry.oid)?.subject ?? ""
                result.append(LandedRun.Rival(name: Self.branchName(in: subject) ?? String(side.prefix(8)), base: base, tip: side))
            }
        }
        for line in try await git.lines(["for-each-ref", "--format=%(objectname) %(refname:short)", "--sort=-committerdate", "--count=30", "refs/heads"]) {
            let fields = line.split(separator: " ", maxSplits: 1).map(String.init)
            guard fields.count == 2, !tips.contains(fields[0]), fields[1] != targetName, !result.contains(where: { $0.tip == fields[0] }) else { continue }
            guard let base = try await git.line(["merge-base", fields[0], target.oid]), base != fields[0] else { continue }
            result.append(LandedRun.Rival(name: fields[1], base: base, tip: fields[0]))
        }
        return result
    }
}

private extension Data {
    var firstLine: String { String(decoding: prefix { $0 != 0x0A }, as: UTF8.self).trimmingCharacters(in: .whitespaces) }
}
