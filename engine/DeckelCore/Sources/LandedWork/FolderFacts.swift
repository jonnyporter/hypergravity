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

        public init(path: String, oldPath: String? = nil, kind: FileKind, added: Int? = nil, removed: Int? = nil, isCommitted: Bool) {
            (self.path, self.oldPath, self.kind) = (path, oldPath, kind)
            (self.added, self.removed, self.isCommitted) = (added, removed, isCommitted)
        }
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
    /// The commits of the work, the newest first. What the folder had taken in in between is the work of others and in none of them.
    public var stretches: [Stretch] = []
    /// The newest commit of the work. The folder can be further on, with the work of others.
    public var end: String?

    public var openFiles: Int { files.count { !$0.isCommitted } }

    /// One of the times that work went into the target, or what has not gone there yet.
    public struct Stretch: Sendable {
        /// Nil when the work started from nothing.
        public var base: String?
        public var tip: String
        var merge: HistoryCommit?
        var isContained = true
        /// Whether what was made here after this belongs to the same work, so that it could change its own lines again.
        var goesOn = true
        /// The commit of the target that already had this when the folder took it in, without a merge that names it.
        public var heldBy: String?
        /// Whether a newer stretch has the same commits. They are counted there.
        public var isWithin = false
        /// Whether the folder was put somewhere else after this, so that its history does not have it any more.
        var isLeftBehind = false
    }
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

    /// Nothing was made, so nothing had to arrive.
    public static var none: Arrival { Arrival() }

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
        var range = range
        // A fast-forward has no merge to name the work in a copy. Only trust an actual
        // creation entry, since the oldest remaining entry can be much newer.
        if isThorough, isContained, range.start == nil, range.tip == nil, !worktree.isMain,
           let branch = worktree.branch, branch != target.name {
            let log = try await git.run(["log", "-g", "--max-count=1000", "--format=%H %gs", "refs/heads/\(branch)", "--"])
            if let first = log.stdoutString.split(separator: "\n").last,
               let space = first.firstIndex(of: " "), first[space...].hasPrefix(" branch: Created from ") {
                let origin = String(first[..<space])
                if origin != point, try await Self.isAncestor(origin, of: point, git: git) { range.start = origin }
            }
        }
        let hasTakenIn = fork != nil && range.start != nil && range.start != fork && (isMerging || worktree.branch != target.name)
        var survey = LandedSurvey(
            git: git, workspace: workspace, options: LandedOptions(target: target.name, timeLimitSeconds: timeLimitSeconds), started: started, scratchObjects: objects
        )
        var stretches: [FolderFacts.Stretch] = []
        if !isContained { stretches.append(FolderFacts.Stretch(base: fork, tip: point, isContained: false)) }
        // Most of the time a folder has nothing in the target yet, and then this does not have to be looked for.
        // A turn starting at an already merged tip has no earlier work to count.
        let hasLanded = (isInside && range.start != point) || (range.start != nil && range.start != fork && (isContained || fork != nil))
        let moments = hasLanded || hasTakenIn ? try await moments(of: range, git: git) : []
        if hasLanded {
            try await survey.prepare(target: target.commit, name: target.name, emptyTree: emptyTree)
            stretches += try await landed(
                before: isContained ? nil : fork, point: point, range: range, branch: worktree.branch, moments: moments, survey: survey, git: git
            )
        }
        if hasTakenIn, let start = range.start { stretches = try await withHeld(stretches, since: start, moments: moments, target: target.commit.oid, git: git) }
        (facts.base, facts.stretches) = (stretches.isEmpty ? fork : stretches[0].base, stretches)
        facts.end = stretches.first.map { $0.tip == point ? head : $0.tip }
        // The newest commit of the target can be a merge of somebody else.
        let isNewest = stretches.first.map { $0.tip == point } ?? true
        facts.files = try await files(
            from: (isNewest ? facts.base : point) ?? emptyTree, to: tree, openPaths: hasOpenFiles || isMerging ? openPaths : [], isMerging: isMerging, git: git
        )
        // The target can have all that is here. Then only what came before says anything.
        let newestPaths = Set(facts.files.map(\.path))
        var known = newestPaths
        var chainPaths = Dictionary(facts.files.map { file in
            (file.path, Set([file.path] + (file.oldPath.map { [$0] } ?? [])))
        }, uniquingKeysWith: { $0.union($1) })
        for stretch in stretches.dropFirst(isNewest ? 1 : 0) {
            let older = try await files(from: stretch.base ?? emptyTree, to: "\(stretch.tip)^{tree}", openPaths: [], git: git)
            if stretch.heldBy == nil { known.formUnion(older.map(\.path)) }
            facts.files = Self.joined(facts.files, after: older, known: &known, chainPaths: &chainPaths)
        }
        if let first = stretches.last, !first.goesOn { facts.base = first.base }
        facts.files = facts.files.filter(range.includes)
        let isOpen = isContained ? hasOpenFiles : facts.files.contains { !newestPaths.isDisjoint(with: chainPaths[$0.path] ?? [$0.path]) }
        facts.arrival.lines = facts.files.reduce(0) { $0 + ($1.added ?? 0) }
        (facts.remote, facts.unpushed) = try await server
        for stretch in stretches where stretch.base != stretch.tip && !stretch.isWithin {
            let since = stretch.base.map { ["^\($0)"] } ?? []
            facts.commits += Int(try await git.line(["rev-list", "--count", "--no-merges", stretch.tip] + since + ["--"] + range.pathList) ?? "") ?? 0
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
        if isOpen {
            var isUntouched = facts.behind == 0
            if !isUntouched, let fork {
                let theirs = Set(GitReader.splitNUL(try await git.data(["diff-tree", "-r", "--name-only", "--no-renames", "-z", fork, target.commit.oid])))
                let ours = facts.files.flatMap { [$0.path] + ($0.oldPath.map { [$0] } ?? []) }
                facts.alsoChanged = theirs.intersection(ours).sorted()
                // The files can also be as before because the work was there and somebody took it back.
                isUntouched = facts.alsoChanged.isEmpty
                if isUntouched {
                    let range = ["\(fork)..\(target.commit.oid)", "--"] + ours.prefix(2000)
                    isUntouched = try await git.line(["rev-list", "--first-parent", "--max-count=1"] + range) == nil
                }
            }
            if isUntouched {
                facts.arrival.state = .open
                return facts
            }
        }
        if !hasLanded { try await survey.prepare(target: target.commit, name: target.name, emptyTree: emptyTree) }
        var segments: [Segment] = [], later: Set<String> = []
        for (index, stretch) in stretches.enumerated() where stretch.base != stretch.tip {
            var segment = Segment(
                sourceID: "work", base: stretch.base, tip: stretch.tip, relation: stretch.merge.map { .merged($0) } ?? .branch, fork: stretch.base,
                commits: stretch.base.map { "\($0)..\(stretch.tip)" } ?? stretch.tip
            )
            (segment.isContained, segment.heldBy) = (stretch.isContained, stretch.heldBy)
            if index > 0, stretch.goesOn {
                segment.later = later
                if !stretch.isLeftBehind { segment.last = point }
                if isContained, !stretch.isLeftBehind { segment.entry = point }
            }
            segments.append(segment)
            if index + 1 < stretches.count, !stretch.isWithin {
                later.formUnion(try await git.lines(["rev-list", "--max-count=5000", stretch.tip] + (stretch.base.map { ["^\($0)"] } ?? []) + ["--"]))
            }
        }
        if hasOpenFiles { segments.append(Segment(sourceID: "work", base: point, tip: tree, relation: .uncommitted, fork: fork)) }
        if range.paths != nil {
            let paths = Array(Set(facts.files.flatMap {
                (chainPaths[$0.path] ?? [$0.path]).union($0.oldPath.map { [$0] } ?? [])
            })).sorted()
            for index in segments.indices { segments[index].paths = paths }
        }
        let source = LandedSource(id: "work", name: worktree.displayBranch, kind: .branch, worktreePath: worktree.rootPath, tipOID: point)
        let (arrival, uncounted, held) = try await survey.arrival(of: segments, source: source, lines: facts.arrival.lines, isThorough: isThorough)
        facts.arrival = arrival
        for index in facts.files.indices {
            guard let count = uncounted[facts.files[index].path] else { continue }
            facts.files[index].added = facts.files[index].added.map { max(0, $0 - count.added) }
            facts.files[index].removed = facts.files[index].removed.map { max(0, $0 - count.removed) }
        }
        if arrival.isComplete { facts.files.removeAll { !known.contains($0.path) && !held.contains($0.path) } }
        if facts.files.isEmpty {
            // The work gave up all of its own for what the target has.
            facts.arrival = Arrival()
        } else if facts.arrival.state != .open, let first = stretches.first, first.isContained {
            facts.arrival.arrivedWith = if let merge = first.merge { merge.summary } else { try await git.commit(first.tip)?.summary }
        }
        return facts
    }

    /// The parts of the work that the target contains, the newest first. What the folder had taken in in between, by a merge
    /// or a rebase, is the work of others. Without a start, only merged stretches off the target line are followed.
    private func landed(
        before fork: String?, point: String, range: WorkRange, branch: String?, moments: [Moment], survey: LandedSurvey, git: GitReader
    ) async throws -> [FolderFacts.Stretch] {
        let start = range.start
        var result: [FolderFacts.Stretch] = [], current = point
        /// The newest commit that was made here before this one, but after the start.
        func next(before base: String) async throws -> String? {
            guard let start, start != base else { return nil }
            let own = Set(try await git.lines(["rev-list", base] + (start.isEmpty ? [] : ["^\(start)"]) + ["--"]))
            if !moments.isEmpty {
                return moments.first { $0.isMadeHere && own.contains($0.commit) }?.commit
            }
            // Without a reflog, follow this commit's first-parent line for earlier merged stretches off mainline.
            let chain = try await git.lines(["rev-list", "--first-parent", "--max-count=1000", point] + (start.isEmpty ? [] : ["^\(start)"]) + ["--"])
            let mainline = Set(survey.mainline.map(\.oid))
            return chain.first { own.contains($0) && !mainline.contains($0) }
        }
        // The folder can also have been put where the target is. Then only what was made here before that is its work.
        let times = moments.filter { $0.commit == point }
        let hasOnlyCome = branch != survey.targetName && !times.isEmpty && !times.contains(where: \.isMadeHere)
        if let fork {
            guard let before = try await next(before: fork) else { return [] }
            current = before
        } else if hasOnlyCome, try await survey.mergeThatBrought(point) == nil {
            guard let before = try await next(before: point) else { return [] }
            current = before
        }
        for _ in 0..<20 {
            let merge = try await survey.mergeThatBrought(current)
            guard let start else {
                guard let merge else { return result }
                let base = try await git.line(["merge-base", merge.parents[0], current])
                if base != current { result.append(FolderFacts.Stretch(base: base, tip: current, merge: merge)) }
                guard let base, base != current else { return result }
                current = base
                continue
            }
            if start == current {
                guard let merge else { return result }
                return result + [FolderFacts.Stretch(base: try await git.line(["merge-base", merge.parents[0], current]), tip: current, merge: merge)]
            }
            var base: String?
            let isOnTarget = merge == nil && (range.tip != nil || branch == survey.targetName)
            if let merge {
                base = try await git.line(["merge-base", merge.parents[0], current])
                // What was there before the start belongs to something else.
                if let known = base, known != start, !start.isEmpty, try await Self.isAncestor(known, of: start, git: git),
                   try await Self.isAncestor(start, of: current, git: git) { base = start }
            } else if start.isEmpty {
                base = nil
            } else {
                guard try await Self.isAncestor(start, of: current, git: git) else { return result }
                // What is committed on the target itself is all that was made since then.
                base = isOnTarget ? start : try await self.base(of: current, after: start, survey: survey, git: git)
            }
            if isOnTarget {
                // Others bring their work in here as well. What was there before such a merge has to come out of it again.
                let merges = try await git.lines(["rev-list", "--first-parent", "--merges", "--parents", "--max-count=20", current] + (base.map { ["^\($0)"] } ?? []) + ["--"])
                for fields in merges.map({ $0.split(separator: " ").map(String.init) }) {
                    if fields[0] != current { result.append(FolderFacts.Stretch(base: fields[0], tip: current, goesOn: false)) }
                    current = fields[1]
                }
                if base != current { result.append(FolderFacts.Stretch(base: base, tip: current, goesOn: false)) }
            } else if base != current {
                result.append(FolderFacts.Stretch(base: base, tip: current, merge: merge))
            }
            guard let base, let before = try await next(before: base), before != current else { return result }
            current = before
        }
        return result
    }

    /// Where a stretch of work starts when the target was simply put where the branch is. Only the reflogs still know what the
    /// target had before that.
    private func base(of tip: String, after start: String, survey: LandedSurvey, git: GitReader) async throws -> String {
        let server = try await git.line(["rev-parse", "--abbrev-ref", "\(survey.targetName)@{upstream}"])
        let after = Set(try await git.lines(["rev-list", "--ancestry-path", "\(tip)..\(survey.target.oid)"])).union([tip])
        var best: String?
        for name in [survey.targetName] + (server.map { [$0] } ?? []) {
            let told = try await git.run(["rev-list", "--walk-reflogs", "--max-count=1000", name, "--"]).stdoutString.split(separator: "\n").map(String.init)
            guard let old = told.first(where: { !after.contains($0) }), let base = try await git.line(["merge-base", old, tip]) else { continue }
            if let known = best, try await !Self.isAncestor(known, of: base, git: git) { continue }
            best = base
        }
        guard let best, try await Self.isAncestor(start, of: best, git: git) else { return start }
        return best
    }

    /// One of the commits that the folder was on.
    private struct Moment {
        var commit: String
        /// How it got there.
        var action: String
        /// Whether it was made in this folder, and did not just come there.
        var isMadeHere: Bool
    }

    /// What the folder remembers since the work started, the newest first.
    private func moments(of range: WorkRange, git: GitReader) async throws -> [Moment] {
        guard range.tip == nil, let start = range.start else { return [] }
        let told = try await git.run(["log", "--walk-reflogs", "--max-count=1000", "--format=%H %gs", "HEAD", "--"]).stdoutString.split(separator: "\n")
        let entries = told.map { $0.split(separator: " ", maxSplits: 1) }.filter { $0.count == 2 }
        let end = entries.lastIndex { $0[0] == start } ?? entries.endIndex
        var result = entries[..<end].map { Moment(commit: String($0[0]), action: String($0[1]), isMadeHere: Self.isMadeThere($0[1])) }
        // Whoever merges the target into this branch somewhere else, as the helper does, moves the folder on to that merge.
        let moved = Set(result.filter { !$0.isMadeHere && $0.action.hasSuffix("Fast-forward") }.map(\.commit))
        guard !moved.isEmpty else { return result }
        var parents: [String: [String]] = [:]
        for line in try await git.lines(["rev-list", "--no-walk=unsorted", "--parents"] + moved.sorted() + ["--"]) {
            let fields = line.split(separator: " ").map(String.init)
            parents[fields[0]] = Array(fields.dropFirst())
        }
        for index in result.indices.dropLast().reversed() where moved.contains(result[index].commit) && result[index + 1].isMadeHere {
            guard let sides = parents[result[index].commit], sides.count > 1, sides[0] == result[index + 1].commit else { continue }
            result[index].isMadeHere = true
        }
        return result
    }

    /// The same stretches, and what the target already had of the work each time that the folder took it in. Work that was
    /// merged as one commit or picked has no merge that names it, and from then on nothing between the two shows it.
    private func withHeld(
        _ stretches: [FolderFacts.Stretch], since start: String, moments: [Moment], target: String, git: GitReader
    ) async throws -> [FolderFacts.Stretch] {
        var seen: Set<String> = []
        func files(_ old: String, _ new: String) async throws -> Set<String> {
            Set(GitReader.splitNUL(try await git.data(["diff-tree", "-r", "--name-only", "--no-renames", "-z", old, new])))
        }
        func held(_ tip: String, by other: String, isLeftBehind: Bool = false) async throws -> [FolderFacts.Stretch] {
            guard !seen.contains(tip), var base = try await git.line(["merge-base", tip, other]), base != tip, base != other else { return [] }
            let theirs = try await files(base, other)
            // What was there before the start belongs to something else.
            if base != start, !start.isEmpty, try await Self.isAncestor(base, of: start, git: git),
               try await Self.isAncestor(start, of: tip, git: git) { base = start }
            // Most of the time the target has not touched any of these files.
            guard base != tip, try await !files(base, tip).isDisjoint(with: theirs) else { return [] }
            seen.insert(tip)
            var stretch = FolderFacts.Stretch(base: base, tip: tip, isContained: false)
            (stretch.heldBy, stretch.isWithin, stretch.isLeftBehind) = (other, !isLeftBehind, isLeftBehind)
            return [stretch]
        }
        func takenIn(before tip: String, since base: String) async throws -> [FolderFacts.Stretch] {
            var result: [FolderFacts.Stretch] = []
            let limits = Set([base, start]).filter { !$0.isEmpty }.map { "^\($0)" }
            for line in try await git.lines(["rev-list", "--first-parent", "--merges", "--parents", "--max-count=20", tip] + limits + ["--"]) {
                let parents = line.split(separator: " ").dropFirst().map(String.init)
                for side in parents.dropFirst() {
                    guard side == base ? true : try await Self.isAncestor(side, of: base, git: git) else { continue }
                    result += try await held(parents[0], by: side)
                }
            }
            return result
        }
        var result: [FolderFacts.Stretch] = []
        for stretch in stretches {
            result.append(stretch)
            if stretch.goesOn, let base = stretch.base { result += try await takenIn(before: stretch.tip, since: base) }
        }
        // After a rebase, or when the folder was put where the target is, only its memory still has what was there before.
        let jumps = zip(moments, moments.dropFirst()).filter { !$0.isMadeHere && !$0.action.hasSuffix("Fast-forward") && $0.commit != $1.commit }
        for (now, before) in jumps.prefix(20) {
            guard let there = try await git.line(["merge-base", now.commit, target]) else { continue }
            let found = try await held(before.commit, by: there, isLeftBehind: true)
            result += found
            if let base = found.first?.base { result += try await takenIn(before: before.commit, since: base) }
        }
        return result
    }

    /// Two stretches of the same work as one, by file.
    private static func joined(
        _ newer: [FolderFacts.File], after older: [FolderFacts.File],
        known: inout Set<String>, chainPaths: inout [String: Set<String>]
    ) -> [FolderFacts.File] {
        // Keep older entries separate from joined output so chained renames in newer cannot overwrite or consume each other.
        var olderByPath = Dictionary(older.map { ($0.path, $0) }, uniquingKeysWith: { first, _ in first })
        var olderChains = Dictionary(older.map { file in
            (file.path, Set([file.path] + (file.oldPath.map { [$0] } ?? [])))
        }, uniquingKeysWith: { $0.union($1) })
        var nextResult: [String: FolderFacts.File] = [:]
        var nextChains: [String: Set<String>] = [:]
        func sum(_ first: Int?, _ second: Int?) -> Int? { first == nil && second == nil ? nil : (first ?? 0) + (second ?? 0) }
        func put(_ entry: FolderFacts.File, chain: Set<String>, preferEntry: Bool) {
            guard let existing = nextResult[entry.path] else {
                nextResult[entry.path] = entry
                nextChains[entry.path] = chain
                return
            }
            var combined = existing
            if existing.kind == .deleted, entry.kind == .added {
                combined = entry
                (combined.kind, combined.oldPath) = (.changed, nil)
                (combined.added, combined.removed) = (sum(existing.added, entry.added), sum(existing.removed, entry.removed))
                combined.isCommitted = existing.isCommitted && entry.isCommitted
            } else if existing.kind == .added, entry.kind == .deleted {
                (combined.kind, combined.oldPath) = (.changed, nil)
                (combined.added, combined.removed) = (sum(existing.added, entry.added), sum(existing.removed, entry.removed))
                combined.isCommitted = existing.isCommitted && entry.isCommitted
            } else if existing.kind == .deleted, entry.kind == .renamed {
                combined = entry
                (combined.added, combined.removed) = (sum(existing.added, entry.added), sum(existing.removed, entry.removed))
                combined.isCommitted = existing.isCommitted && entry.isCommitted
            } else if existing.kind == .renamed, entry.kind == .deleted {
                (combined.added, combined.removed) = (sum(existing.added, entry.added), sum(existing.removed, entry.removed))
                combined.isCommitted = existing.isCommitted && entry.isCommitted
            } else if existing.kind == entry.kind, existing.oldPath == entry.oldPath {
                // A file added or renamed before taking in the target can occur in
                // both ranges. The lines the target did not hold come off below.
                (combined.added, combined.removed) = (sum(existing.added, entry.added), sum(existing.removed, entry.removed))
            } else if preferEntry {
                combined = entry
            }
            nextResult[entry.path] = combined
            nextChains[entry.path] = (nextChains[entry.path] ?? []).union(chain)
        }
        // Process non-added entries first so a rename or delete out of a path consumes older's entry before a new file takes its place.
        let ordered = newer.filter { $0.kind != .added } + newer.filter { $0.kind == .added }
        for file in ordered {
            let newerChain = chainPaths[file.path] ?? Set([file.path] + (file.oldPath.map { [$0] } ?? []))
            let lookupKey = file.oldPath ?? file.path
            guard let candidate = olderByPath[lookupKey], file.kind != .added || candidate.kind == .deleted,
                  let before = olderByPath.removeValue(forKey: lookupKey) else {
                put(file, chain: newerChain, preferEntry: true)
                continue
            }
            let olderChain = olderChains.removeValue(forKey: lookupKey) ?? Set([before.path] + (before.oldPath.map { [$0] } ?? []))
            let mergedChain = olderChain.union(newerChain)
            // What came and went within the work is nothing.
            if before.kind == .added, file.kind == .deleted { continue }
            var both = file
            (both.added, both.removed) = (sum(before.added, file.added), sum(before.removed, file.removed))
            if before.kind == .added {
                (both.kind, both.oldPath) = (.added, nil)
            } else if before.kind == .renamed, let old = before.oldPath {
                if file.kind == .deleted {
                    if known.contains(file.path) { known.insert(old) }
                    (both.path, both.oldPath, both.kind) = (old, nil, .deleted)
                } else if file.path == old {
                    (both.kind, both.oldPath) = (.changed, nil)
                } else {
                    (both.kind, both.oldPath) = (.renamed, old)
                }
            } else if before.kind == .deleted, file.kind == .added {
                (both.kind, both.oldPath) = (.changed, nil)
            }
            put(both, chain: mergedChain, preferEntry: true)
        }
        for (path, leftover) in olderByPath {
            let chain = olderChains[path] ?? Set([leftover.path] + (leftover.oldPath.map { [$0] } ?? []))
            put(leftover, chain: chain, preferEntry: false)
        }
        chainPaths = nextChains
        return nextResult.values.sorted { $0.path < $1.path }
    }

    /// Whether an entry of the reflog says that a commit was made in this folder, and did not just come there.
    private static func isMadeThere(_ entry: Substring) -> Bool {
        !entry.hasSuffix("Fast-forward") && !["checkout:", "reset:", "branch:", "clone:"].contains(where: entry.hasPrefix)
            && !["(start)", "(finish)", "(abort)"].contains { entry.contains($0) }
    }

    private static func isAncestor(_ first: String, of second: String, git: GitReader) async throws -> Bool {
        try await git.run(["merge-base", "--is-ancestor", first, second]).succeeded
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
        let options = ["diff-tree", "-r", "-B", "-M", "-z"]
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
        let parsed = RawChange.parse(try await raw)
        var result = parsed.map { change in
            let isOpen = openPaths.contains(change.path) || change.oldPath.map(openPaths.contains) == true
            return FolderFacts.File(
                path: change.path, oldPath: change.oldPath, kind: change.isAdded ? .added : change.isDeleted ? .deleted : change.isRenamed ? .renamed : .changed,
                added: counts[change.path]?.added, removed: counts[change.path]?.removed, isCommitted: !isOpen
            )
        }
        // Git's -B skips files under 400 bytes, so moving a small file and placing another file at its path stays M + A (or D + M + A).
        var addedByOID: [String: [(idx: Int, lines: Int)]] = [:]
        var deletedByOID: [String: [Int]] = [:]
        var brokenAdded: [(idx: Int, oid: String)] = []
        for idx in parsed.indices where !parsed[idx].isSubmodule {
            if parsed[idx].isAdded, let lines = result[idx].added, lines > 0 {
                addedByOID[parsed[idx].newOID, default: []].append((idx, lines))
            } else if parsed[idx].isDeleted {
                deletedByOID[parsed[idx].oldOID, default: []].append(idx)
            }
        }
        var modifiedIndices = parsed.indices.filter {
            !parsed[$0].isAdded && !parsed[$0].isDeleted && !parsed[$0].isRenamed && !parsed[$0].isSubmodule
                && parsed[$0].oldOID != parsed[$0].newOID
        }
        var madeProgress = true
        while madeProgress {
            madeProgress = false
            var remaining: [Int] = []
            for idx in modifiedIndices {
                let change = parsed[idx]
                guard var candidates = addedByOID[change.oldOID], !candidates.isEmpty,
                      let removed = result[idx].removed else {
                    remaining.append(idx)
                    continue
                }
                let match = candidates.removeFirst()
                guard removed * 2 >= match.lines else {
                    remaining.append(idx)
                    continue
                }
                addedByOID[change.oldOID] = candidates
                let movedOpen = openPaths.contains(result[match.idx].path) || openPaths.contains(change.path)
                result[match.idx] = FolderFacts.File(
                    path: result[match.idx].path, oldPath: change.path, kind: .renamed,
                    added: 0, removed: 0, isCommitted: !movedOpen
                )
                let newLines = result[idx].added
                result[idx] = FolderFacts.File(
                    path: change.path, oldPath: nil, kind: .added,
                    added: newLines, removed: 0, isCommitted: !openPaths.contains(change.path)
                )
                if let newLines, newLines > 0 {
                    addedByOID[change.newOID, default: []].append((idx, newLines))
                }
                brokenAdded.append((idx, change.newOID))
                madeProgress = true
            }
            modifiedIndices = remaining
        }
        var droppedDeleted: Set<Int> = []
        for item in brokenAdded where result[item.idx].kind == .added {
            guard var deletions = deletedByOID[item.oid], !deletions.isEmpty else { continue }
            let delIdx = deletions.removeFirst()
            deletedByOID[item.oid] = deletions
            let oldPath = parsed[delIdx].path
            let movedOpen = openPaths.contains(result[item.idx].path) || openPaths.contains(oldPath)
            result[item.idx] = FolderFacts.File(
                path: result[item.idx].path, oldPath: oldPath, kind: .renamed,
                added: 0, removed: 0, isCommitted: !movedOpen
            )
            droppedDeleted.insert(delIdx)
        }
        if !droppedDeleted.isEmpty {
            result = result.enumerated().filter { !droppedDeleted.contains($0.offset) }.map(\.element)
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
    /// it explains a loss, and collecting it takes long in a large repository. The other two answers are the lines of each
    /// file that are no part of it after all, and the files of which the target had something without a merge.
    mutating func arrival(
        of segments: [Segment], source: LandedSource, lines: Int, isThorough: Bool
    ) async throws -> (Arrival, uncounted: [String: LineCount], held: Set<String>) {
        var result = Arrival(state: .open, lines: lines)
        var uncounted: [String: LineCount] = [:], held: Set<String> = []
        do {
            let run = LandedRun(git: git, target: target, targetName: targetName, emptyTree: emptyTree, tree: try await readTargetTree())
            func evaluate() async throws -> [(segment: Segment, change: ChangeResult)] {
                var found: [(segment: Segment, change: ChangeResult)] = []
                for segment in segments { found += try await run.evaluate(segment).map { (segment, $0) } }
                return found
            }
            var changes = try await evaluate()
            let settled: Set<LandedStatus> = [.landed, .neverMerged, .uncommitted]
            if changes.contains(where: { !settled.contains($0.change.status) }) {
                let fork = segments.last?.fork
                let former = isThorough ? try await formerCommits().all : []
                await run.setSurroundings(rivals: try await rivals(since: fork, except: segments.map(\.tip)), former: former, liveTips: [])
                changes = try await evaluate()
            }

            // A branch goes on after part of it was brought in. What never arrived is simply still open.
            func isLost(_ segment: Segment, _ change: ChangeResult) -> Bool {
                if case .uncommitted = segment.relation { return false }
                return change.isTakenBack || (change.status == .missing && (segment.canBeFollowed || !change.neverArrived || change.wasIncluded))
            }
            func isOpen(_ segment: Segment, _ change: ChangeResult) -> Bool {
                if case .uncommitted = segment.relation { return change.isTakenBack || ![.landed, .changedLater].contains(change.status) }
                return !isLost(segment, change) && change.status.isOutstanding
            }
            let lost = changes.filter(isLost).map(\.change), open = changes.filter(isOpen).map(\.change)
            let others = changes.filter { !isLost($0.segment, $0.change) && !isOpen($0.segment, $0.change) }.map(\.change)
            if !open.isEmpty {
                // Bringing it in can still put right what was lost before.
                result.state = .open
            } else if !lost.isEmpty {
                result.state = .lost
            } else {
                result.state = others.contains { $0.status == .unclear && !$0.isKnown } ? .unclear : .arrived
            }
            var perCommit: [String: Int] = [:]
            for change in lost {
                let count = max(1, change.count)
                result.missing += count
                if let later = change.later { perCommit[later.oid, default: 0] += count }
            }
            let worst = perCommit.max { ($0.value, $1.key) < ($1.value, $0.key) }?.key
            result.lostIn = lost.first { $0.later?.oid == worst && worst != nil }?.later?.summary
            result.changed = changes.reduce(0) { $0 + ($1.change.isTakenBack ? 0 : $1.change.changed) }
            // A change that never arrived is still open, even alongside a real loss.
            let outstanding = open.map { change in
                var change = change
                if change.status == .missing { change.status = .neverMerged }
                return change
            }
            let ordered = lost + outstanding + others.filter { $0.status == .unclear || $0.status == .changedLater }
            result.findings = ordered.enumerated().map { finding($1, source: source, place: source.name, number: $0) }
            for counts in await run.uncounted.values { uncounted.merge(counts, uniquingKeysWith: +) }
            held = await run.heldPaths
            result.lines = max(0, lines - uncounted.values.reduce(0) { $0 + $1.added })
            if isShallow, result.state == .lost || result.state == .unclear, try await isCut(segments) { (result.state, result.isComplete) = (.unclear, false) }
        } catch LandedStop.timeLimit {
            (result.state, result.isComplete) = (.unclear, false)
        } catch LandedStop.tooLarge {
            (result.state, result.isComplete) = (.unclear, false)
        }
        return (result, uncounted, held)
    }

    /// Whether the history that matters here ends in a commit whose parents were left out when this was cloned.
    private func isCut(_ segments: [Segment]) async throws -> Bool {
        guard let place = try await git.line(["rev-parse", "--git-path", "shallow"]),
              let told = try? String(contentsOf: URL(fileURLWithPath: place, relativeTo: git.directory), encoding: .utf8) else { return true }
        let ends = Set(told.split(separator: "\n").map(String.init))
        for segment in segments {
            guard let base = segment.base else { return true }
            if case .uncommitted = segment.relation { continue }
            if try await git.lines(["rev-list", target.oid, segment.tip, "^\(base)", "--"]).contains(where: ends.contains) { return true }
        }
        return false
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
