import CheckpointKit
import CommandRunner
import DeckelModel
import Foundation
import GitWorkspace
import LocalStore

/// Finds all places that hold work, runs the comparison on each, and puts the report together.
struct LandedSurvey {
    let git: GitReader
    let workspace: Workspace
    let options: LandedOptions
    let started: Date
    let scratchObjects: URL

    struct Work: Sendable {
        var source: LandedSource
        var segments: [Segment] = []
        /// Sentence that says where to look for the change.
        var place: String
    }

    var works: [Work] = []
    private var notes: [String] = []
    private var isComplete = true
    private var timeRanOut = false
    var isShallow = false
    var targetName = ""
    var target: HistoryCommit!
    var emptyTree = ""
    /// The target's own line of commits, newest first.
    var mainline: [(oid: String, parents: [String])] = []
    private var claimedMerges: Set<String> = []
    private var targetReflogTips: [String]?

    private static let maxMainlineCommits = 300
    private static let maxFormerCommits = 300
    private static let maxCheckpointsPerWorktree = 15
    private static let parallelSegments = 4

    init(git: GitReader, workspace: Workspace, options: LandedOptions, started: Date, scratchObjects: URL) {
        self.git = git
        self.workspace = workspace
        self.options = options
        self.started = started
        self.scratchObjects = scratchObjects
    }

    // MARK: - Run

    mutating func run(checkpoints: CheckpointService, store: LocalStore) async throws -> LandedReport {
        let resolved = try await LandedWorkService.resolveTarget(git, workspace: workspace, requested: options.target)
        (targetName, target) = (resolved.name, resolved.commit)
        emptyTree = try await git.line(["hash-object", "-t", "tree", "/dev/null"]) ?? "4b825dc642cb6eb9a060e54bf8d69288fbee4904"
        isShallow = try await git.line(["rev-parse", "--is-shallow-repository"]) == "true"
        if isShallow { note("This is a shallow clone. Work older than its first commit cannot be judged.", isLimit: true) }
        try await noteUpstream(of: resolved.ref)

        let run = LandedRun(git: git, target: target, targetName: targetName, emptyTree: emptyTree, tree: try await readTargetTree())
        var results: [[ChangeResult]] = []
        var recent: [HistoryCommit] = []
        do {
            mainline = try await git.lines(["rev-list", "--first-parent", "--parents", "--max-count=20000", target.oid]).map { line in
                let fields = line.split(separator: " ").map(String.init)
                return (fields[0], Array(fields.dropFirst()))
            }
            let live = try await addLiveSources(snapshots: checkpoints)
            let isFiltered = !options.sources.isEmpty
            if !isFiltered { try await addMergedBranches() }
            let former = try await formerCommits()
            await run.setSurroundings(rivals: rivals(), former: former.all, liveTips: live.tips)
            if !isFiltered { try await addDroppedCommits(former, run: run) }
            try await addCheckpoints(store: store, live: live)
            if !isFiltered { try await addStashes() }
            results = await evaluateAll(run)
            if !isFiltered { recent = try await recentMainline() }
        } catch LandedStop.timeLimit {
            timeRanOut = true
        }
        // Whatever was found before the time ran out is still worth showing.
        while results.count < works.count {
            works[results.count].source.isComplete = false
            works[results.count].source.note = "Not compared."
            results.append([])
        }

        var (findings, sources) = assemble(results)
        if !recent.isEmpty, !timeRanOut {
            do {
                let lost = try await losses(in: recent, run: run, known: Set(results.joined().filter { $0.status != .landed }.flatMap(\.keys)))
                if let extra = lost.source {
                    sources.append(extra)
                    findings += lost.findings
                }
            } catch LandedStop.timeLimit {
                timeRanOut = true
            } catch {
                note("Commits made directly on \(targetName) could not be compared.", isLimit: true)
            }
        }
        if timeRanOut {
            note("The time limit of \(Int(options.timeLimitSeconds)) seconds was reached, so some work was not compared.", isLimit: true)
        }
        if await run.couldNotSearchEverything {
            note("Some files were too large to search for text that moved to another file.", isLimit: false)
        }
        try? await noteMovedTarget(resolved.ref)

        findings.sort { ($0.status, $0.sourceName, $0.path) < ($1.status, $1.sourceName, $1.path) }
        var counts = LandedCounts()
        for source in sources { for status in LandedStatus.allCases { counts[status] += source.counts[status] } }
        return LandedReport(
            repositoryName: workspace.name, repositoryPath: git.directory.path, target: targetName, targetCommit: target.summary,
            checkedAt: started, durationSeconds: Date().timeIntervalSince(started), isComplete: isComplete && sources.allSatisfy(\.isComplete),
            notes: notes, counts: counts, sources: sources, findings: findings
        )
    }

    private mutating func note(_ text: String, isLimit: Bool) {
        if !notes.contains(text) { notes.append(text) }
        if isLimit { isComplete = false }
    }

    func readTargetTree() async throws -> [String: TreeEntry] {
        var tree: [String: TreeEntry] = [:]
        for line in GitReader.splitNUL(try await git.data(["ls-tree", "-r", "-l", "-z", "--full-tree", target.oid])) {
            // <mode> <type> <oid> <size>\t<path>
            guard let tab = line.firstIndex(of: "\t") else { continue }
            let fields = line[..<tab].split(separator: " ")
            guard fields.count == 4 else { continue }
            tree[String(line[line.index(after: tab)...])] = TreeEntry(mode: String(fields[0]), oid: String(fields[2]), size: Int(fields[3]) ?? 0)
        }
        return tree
    }

    /// Pull requests merged on a server are not in a local branch until someone pulls.
    private mutating func noteUpstream(of ref: String?) async throws {
        guard let ref, ref.hasPrefix("refs/heads/"),
              let upstream = try await git.line(["for-each-ref", "--format=%(upstream:short)", ref]),
              let ahead = try await git.line(["rev-list", "--count", "\(target.oid)..\(upstream)", "--"]), let count = Int(ahead), count > 0 else { return }
        note("\(upstream) has \(count) commit\(count == 1 ? "" : "s") that \(targetName) does not have here. Work merged there counts as not landed. Pull first, or compare with \(upstream).", isLimit: false)
    }

    private mutating func noteMovedTarget(_ ref: String?) async throws {
        guard let ref, let now = try await git.line(["rev-parse", "--verify", "-q", "\(ref)^{commit}"]), now != target.oid else { return }
        note("\(targetName) moved to \(now.prefix(8)) during this check. The results are for \(target.short). Run it again.", isLimit: true)
    }

    // MARK: - Worktrees and branches

    struct Live {
        var tips: [String] = []
        /// Files of each worktree as they are now, by worktree id.
        var trees: [String: String] = [:]
        var branchTips: [String: String] = [:]
    }

    private func isWanted(_ worktree: Worktree) -> Bool {
        options.sources.isEmpty || options.sources.contains { [worktree.branch, worktree.name, worktree.rootPath, worktree.displayBranch].contains($0) }
    }

    private mutating func addLiveSources(snapshots: CheckpointService) async throws -> Live {
        var live = Live()
        for line in try await git.lines(["for-each-ref", "--format=%(objectname) %(refname)", "refs/heads"]) {
            let fields = line.split(separator: " ", maxSplits: 1)
            guard fields.count == 2 else { continue }
            live.branchTips[String(fields[1].dropFirst("refs/heads/".count))] = String(fields[0])
        }
        let known = Set(live.branchTips.keys).union(workspace.worktrees.flatMap { [$0.name, $0.rootPath, $0.displayBranch] })
        if let unknown = options.sources.first(where: { !known.contains($0) }) {
            throw DeckelError.invalidPath("\(unknown) is not a branch or worktree of \(workspace.name)")
        }

        for worktree in workspace.worktrees {
            // The list of worktrees can be a little older than the branches.
            let tip = worktree.branch.flatMap { live.branchTips[$0] } ?? worktree.headOID
            if let tip { live.tips.append(tip) }
            var work = Work(
                source: LandedSource(
                    id: "worktree:\(worktree.id)", name: worktree.displayBranch, kind: .worktree, agent: worktree.detectedAgent,
                    worktreePath: worktree.rootPath, tipOID: tip
                ),
                place: worktree.displayBranch
            )
            if let tip, worktree.branch != targetName { try await addCommits(of: tip, to: &work) }

            if worktree.isDirty {
                do {
                    let tree = try await snapshots.currentWorktreeTreeOID(worktree: worktree, objectDirectory: scratchObjects)
                    live.trees[worktree.id] = tree
                    live.tips.append(tree)
                    let fork: String?
                    if let tip { fork = try await git.line(["merge-base", tip, target.oid]) } else { fork = nil }
                    work.segments.append(Segment(sourceID: work.source.id, base: tip, tip: tree, relation: .uncommitted, fork: fork))
                } catch let error where !(error is LandedStop) {
                    work.source.isComplete = false
                    work.source.note = "The working files could not be read: \(error.localizedDescription)"
                }
            }
            if isWanted(worktree) { works.append(work) }
        }

        let checkedOut = Set(workspace.worktrees.compactMap(\.branch))
        for (name, tip) in live.branchTips.sorted(by: { $0.key < $1.key }) where !checkedOut.contains(name) && name != targetName {
            live.tips.append(tip)
            guard options.sources.isEmpty || options.sources.contains(name) else { continue }
            var work = Work(source: LandedSource(id: "branch:\(name)", name: name, kind: .branch, tipOID: tip), place: name)
            try await addCommits(of: tip, to: &work)
            works.append(work)
        }
        return live
    }

    /// Splits the history of a tip into the part that was not merged and the parts that merges brought in.
    private mutating func addCommits(of tip: String, to work: inout Work) async throws {
        var current = tip
        guard let fork = try await git.line(["merge-base", current, target.oid]) else {
            // No common commit. The whole content counts as its work.
            work.segments.append(Segment(
                sourceID: work.source.id, base: nil, tip: current, relation: .branch, fork: nil, commits: current, isGuess: isShallow
            ))
            work.source.note = isShallow
                ? "The commit it started from is not in this shallow clone, so nothing here is certain."
                : "It shares no history with \(targetName)."
            if isShallow { work.source.isComplete = false }
            return
        }
        if fork != current {
            work.segments.append(Segment(sourceID: work.source.id, base: fork, tip: current, relation: .branch, fork: fork, commits: "\(fork)..\(current)"))
            current = fork
        }
        for _ in 0..<20 {
            guard let merge = try await mergeThatBrought(current) else { return }
            guard let base = try await git.line(["merge-base", merge.parents[0], current]) else {
                work.segments.append(Segment(sourceID: work.source.id, base: nil, tip: current, relation: .merged(merge), fork: nil, commits: current, isGuess: isShallow))
                claimedMerges.insert("\(merge.oid) \(current)")
                return
            }
            guard base != current else { return }
            work.segments.append(Segment(sourceID: work.source.id, base: base, tip: current, relation: .merged(merge), fork: base, commits: "\(base)..\(current)"))
            claimedMerges.insert("\(merge.oid) \(current)")
            current = base
        }
    }

    /// The merge on the target's own line that made this commit part of it. Nil when the commit is on that line itself.
    mutating func mergeThatBrought(_ commit: String) async throws -> HistoryCommit? {
        guard !mainline.contains(where: { $0.oid == commit }) else { return nil }
        let after = Set(try await git.lines(["rev-list", "--ancestry-path", "\(commit)..\(target.oid)"]))
        guard let first = mainline.last(where: { after.contains($0.oid) }), first.parents.count > 1 else { return nil }
        // A later fast-forward to a copy that merged the target can put all of the
        // earlier target history on a second parent. Prefer its recorded landing.
        let tips: [String]
        if let cached = targetReflogTips {
            tips = cached
        } else {
            let log = try await git.run(["rev-list", "--walk-reflogs", "--max-count=1000", targetName, "--"])
            let parsed = log.stdoutString.split(separator: "\n").map(String.init)
            targetReflogTips = parsed
            tips = parsed
        }
        if let previous = tips.firstIndex(where: { $0 != commit && !after.contains($0) }), previous > 0 {
            let landed = tips[previous - 1]
            if landed == commit { return nil }
            if landed != first.oid, let actual = try await git.commit(landed),
               actual.parents.first == tips[previous], actual.parents.dropFirst().contains(commit) {
                return actual
            }
        }
        return try await git.commit(first.oid)
    }

    private var since: String { "--since=\(options.sinceDays).days.ago" }

    // MARK: - Branches that are gone but were merged

    private mutating func addMergedBranches() async throws {
        let merges = try await git.lines(["rev-list", "--first-parent", "--merges", since, "--max-count=\(Self.maxMainlineCommits)", target.oid])
        if merges.count == Self.maxMainlineCommits { note("Only the newest \(Self.maxMainlineCommits) merges into \(targetName) were compared.", isLimit: true) }
        for oid in merges {
            guard let entry = mainline.first(where: { $0.oid == oid }) else { continue }
            for side in entry.parents.dropFirst() where !claimedMerges.contains("\(oid) \(side)") {
                guard let merge = try await git.commit(oid) else { continue }
                let base = try await git.line(["merge-base", entry.parents[0], side])
                guard base != side else { continue }
                let name = Self.branchName(in: merge.subject) ?? "\(side.prefix(8))"
                let id = "merge:\(oid):\(side)"
                works.append(Work(
                    source: LandedSource(id: id, name: name, kind: .mergedBranch, tipOID: side),
                    segments: [Segment(
                        sourceID: id, base: base, tip: side, relation: .merged(merge), fork: base, commits: base.map { "\($0)..\(side)" } ?? side,
                        isGuess: base == nil && isShallow
                    )],
                    place: "\(name), merged by \(merge.short)"
                ))
            }
        }
    }

    static func branchName(in subject: String) -> String? {
        if let match = subject.firstMatch(of: /^Merge (?:remote-tracking )?branch '([^']+)'/) { return String(match.1) }
        if let match = subject.firstMatch(of: /^Merge pull request #\d+ from [^\/\s]+\/(\S+)/) { return String(match.1) }
        return nil
    }

    private func rivals() -> [LandedRun.Rival] {
        var seen: Set<String> = []
        return works.flatMap { work in
            work.segments.compactMap { segment -> LandedRun.Rival? in
                guard let base = segment.base, segment.commits != nil, seen.insert("\(base) \(segment.tip)").inserted else { return nil }
                return LandedRun.Rival(name: work.source.name, base: base, tip: segment.tip)
            }
        }
    }

    // MARK: - Commits that no branch holds any more

    struct Former {
        /// Newest first, with their changes.
        var all: [HistoryCommit] = []
        /// What happened after a commit according to the reflogs, and on which branch.
        var events: [String: (branch: String, event: String)] = [:]
    }

    mutating func formerCommits() async throws -> Former {
        var former = Former()
        let stashes = Set(try await stashCommits())
        let held = ["--not", "--exclude=refs/deckel/*", "--exclude=refs/oovra/*", "--exclude=refs/hypergravity/*", "--exclude=refs/stash", "--all", target.oid]
            + workspace.worktrees.filter { $0.branch == nil }.compactMap(\.headOID)
        var names = Set<String>()
        do {
            names = Set(try await git.lines(["rev-list", "--reflog", "--no-merges", since, "--max-count=5000"] + held))
        } catch let error where !(error is LandedStop) {
            note("The reflog could not be read, so commits dropped by a rebase were not looked for.", isLimit: true)
        }
        // Removing a worktree and its branch deletes the reflogs too. The commits are still in the object store for some weeks.
        let inReflog = names
        do {
            let objects = try await git.data(["cat-file", "--batch-all-objects", "--unordered", "--batch-check=%(objecttype) %(objectname)"])
            let commits = String(decoding: objects, as: UTF8.self).split(separator: "\n").filter { $0.hasPrefix("commit ") }.map { $0.dropFirst(7) }
            let input = Data((commits.joined(separator: "\n") + "\n").utf8)
            let loose = try await git.data(["rev-list", "--stdin", "--no-merges", since, "--max-count=5000"] + held, stdin: input)
            names.formUnion(String(decoding: loose, as: UTF8.self).split(separator: "\n").map(String.init))
        } catch let error where error as? LandedStop != .timeLimit {
            note("This repository has too many objects to look for commits of deleted branches. Only the reflogs were searched.", isLimit: false)
        }
        names.subtract(stashes)
        guard !names.isEmpty else { return former }

        let listed = Data((names.joined(separator: "\n") + "\n").utf8)
        let order = try await git.data(["rev-list", "--stdin", "--no-walk=sorted"], stdin: listed)
        var newest = String(decoding: order, as: UTF8.self).split(separator: "\n").map(String.init)
        if newest.count > Self.maxFormerCommits {
            newest = Array(newest.prefix(Self.maxFormerCommits))
            note("Only the newest \(Self.maxFormerCommits) commits that no branch holds any more were compared.", isLimit: true)
        }
        // Tools keep snapshots as loose commits, usually under a name of their own.
        let authors = Set(try await git.lines(["log", "--format=%ae", "--branches", "--remotes", target.oid, "--max-count=20000", "--"]))
        let internalSubjects = ["index on ", "untracked files on ", "WIP on ", "Deckel checkpoint", "Hypergravity: ", "codex snapshot"]
        former.all = try await git.history(["--no-walk=sorted"] + newest, options: ["-U0"], maxBytes: 128 * 1024 * 1024).filter { commit in
            !internalSubjects.contains { commit.subject.hasPrefix($0) } && (inReflog.contains(commit.oid) || authors.contains(commit.authorEmail))
        }
        guard !former.all.isEmpty else { return former }

        // Branch logs say more than HEAD logs, so they come first.
        var logs = try await git.lines(["for-each-ref", "--format=%(refname)", "refs/heads"]).map { (name: String($0.dropFirst("refs/heads/".count)), ref: $0, directory: git.directory) }
        logs += workspace.worktrees.map { ($0.displayBranch, "HEAD", $0.rootURL) }
        for log in logs {
            let reader = GitReader(runner: git.runner, directory: log.directory, environment: git.environment, deadline: git.deadline)
            let result = try await reader.run(["log", "-g", "--format=%H%x00%gs", log.ref, "--"])
            guard result.succeeded else { continue }
            var next: String?
            for line in result.stdoutString.split(separator: "\n") {
                let fields = line.split(separator: "\0", maxSplits: 1, omittingEmptySubsequences: false).map(String.init)
                guard fields.count == 2 else { continue }
                if let next, former.events[fields[0]] == nil {
                    // After a checkout the old branch is the one that is named in the event.
                    let left = next.firstMatch(of: /^checkout: moving from (\S+) to/).map { String($0.1) }
                    former.events[fields[0]] = (left ?? log.name, next)
                }
                next = fields[1]
            }
        }
        return former
    }

    mutating func addDroppedCommits(_ former: Former, run: LandedRun) async throws {
        guard !former.all.isEmpty else { return }
        // A rebased or amended commit lives on under a new name.
        var successors: [String: [String]] = [:]
        for line in try await git.lines(["log", "--no-merges", "--format=%H%x00%ae%x00%at%x00%s", "--branches", "--remotes", "--tags", target.oid, since, "--max-count=20000", "--"]) {
            let fields = line.split(separator: "\0", maxSplits: 1).map(String.init)
            if fields.count == 2 { successors[fields[1], default: []].append(fields[0]) }
        }
        let moment = { (identity: String) in identity.split(separator: "\0").prefix(2).joined(separator: "\0") }
        var sameMoment: [String: [String]] = [:]
        for (identity, commits) in successors { sameMoment[moment(identity), default: []] += commits }
        let needed = Set(former.all.flatMap { successors[$0.identity] ?? sameMoment[moment($0.identity)] ?? [] })
        var kept: [String: HistoryCommit] = [:]
        if !needed.isEmpty {
            for commit in try await git.history(["--no-walk"] + Array(needed), options: ["-U0"], maxBytes: 128 * 1024 * 1024) { kept[commit.oid] = commit }
        }

        func paths(_ commit: HistoryCommit) -> Set<String> { Set(commit.files.map(\.path)) }
        var open: [String: HistoryCommit] = [:]
        var shrunk: [(commit: HistoryCommit, lines: [String: Set<[UInt8]>], isPure: Bool)] = []
        for (index, commit) in former.all.enumerated() {
            if let same = successors[commit.identity]?.compactMap({ kept[$0] }), !same.isEmpty {
                // Same parent means that it was amended, not rebased.
                if same.contains(where: { $0.parents == commit.parents }) { continue }
                guard var loss = Self.lossWhileRebasing(commit, into: same) else { continue }
                // Only what was still there at the end of the old branch counts.
                var end = commit.oid
                while let child = former.all.first(where: { $0.parents.first == end }) { end = child.oid }
                for (path, lines) in loss.lines {
                    let text = end == commit.oid ? nil : try await run.file(path, in: end)
                    let survived = end == commit.oid ? lines : lines.filter { (text?.countWrapped($0) ?? 0) > 0 }
                    loss.lines[path] = survived.isEmpty ? nil : survived
                }
                if !loss.lines.isEmpty { shrunk.append((commit, loss.lines, loss.isPure)) }
                continue
            }
            // Amending changes the text and maybe the message, but not the moment.
            let others = (sameMoment[moment(commit.identity)] ?? []).compactMap { kept[$0] } + former.all[..<index].filter { moment($0.identity) == moment(commit.identity) }
            if others.contains(where: { !paths($0).isDisjoint(with: paths(commit)) }) { continue }
            if former.events[commit.oid]?.event.hasPrefix("commit (amend)") == true { continue }
            open[commit.oid] = commit
        }

        var groups: [String: Work] = [:]
        var order: [String] = []
        func add(_ segment: (String) -> Segment, tip: String, branch: String) {
            let id = "dropped:\(branch)"
            if groups[id] == nil {
                order.append(id)
                let worktree = workspace.worktrees.first { $0.displayBranch == branch }
                groups[id] = Work(
                    source: LandedSource(id: id, name: branch, kind: .droppedCommits, agent: worktree?.detectedAgent, worktreePath: worktree?.rootPath, tipOID: tip),
                    place: "no branch"
                )
            }
            groups[id]?.segments.append(segment(id))
        }

        // Commits that follow each other count as one piece of work, so that earlier drafts do not matter.
        var visited: Set<String> = []
        for tip in former.all where open[tip.oid] != nil && !visited.contains(tip.oid) {
            var first = tip
            visited.insert(tip.oid)
            while let parent = first.parents.first, let earlier = open[parent], !visited.contains(parent) {
                visited.insert(parent)
                first = earlier
            }
            let known = former.events[tip.oid]
            let branch = known?.branch ?? "deleted branch"
            let count = first.oid == tip.oid ? "commit \(tip.title)" : "the commits up to \(tip.title)"
            let relation: Segment.Relation
            if known?.event.hasPrefix("rebase") == true {
                relation = .dropped(event: "A rebase of \(branch) dropped \(count).", evidence: .rebase)
            } else if known?.event.hasPrefix("reset") == true {
                relation = .dropped(event: "A reset removed \(count) from \(branch), on purpose or not.", evidence: .reset)
            } else {
                // The commit after this one may still be there, which is what an interactive rebase leaves behind.
                let isInside = former.all.contains { $0.parents.first == tip.oid && successors[$0.identity] != nil }
                relation = isInside
                    ? .dropped(event: "A rebase dropped \(count).", evidence: .rebase)
                    : .dropped(event: "No branch holds \(count) any more.", evidence: .gone)
            }
            let fork = try await git.line(["merge-base", tip.oid, target.oid])
            let base = first.parents.first
            let guess = isShallow && base == nil
            add({ id in
                Segment(
                    sourceID: id, base: base, tip: tip.oid, relation: relation, fork: fork,
                    commits: base.map { "\($0)..\(tip.oid)" } ?? tip.oid, isGuess: guess
                )
            }, tip: tip.oid, branch: branch)
        }
        for loss in shrunk {
            let branch = former.events[loss.commit.oid]?.branch ?? "rebased branch"
            let fork = try await git.line(["merge-base", loss.commit.oid, target.oid])
            add({ id in
                Segment(
                    sourceID: id, base: loss.commit.parents.first, tip: loss.commit.oid,
                    relation: .dropped(
                        event: loss.isPure
                            ? "Commit \(loss.commit.title) lost these lines when it was rebased."
                            : "Commit \(loss.commit.title) has different text here since it was rebased or amended.",
                        evidence: loss.isPure ? .rebase : .reset
                    ),
                    fork: fork, commits: "\(loss.commit.oid)^!", paths: Array(loss.lines.keys), onlyLines: loss.lines
                )
            }, tip: loss.commit.oid, branch: branch)
        }
        works += order.compactMap { groups[$0] }
    }

    /// Lines that a commit added before it was rebased but not after. `isPure` means that nothing came in their place.
    private static func lossWhileRebasing(_ commit: HistoryCommit, into successors: [HistoryCommit]) -> (lines: [String: Set<[UInt8]>], isPure: Bool)? {
        func added(_ files: [DiffFile]) -> Set<[UInt8]> {
            Set(files.flatMap { LandedRun.lines(.addition, of: $0.hunks).map(\.key) }.filter(Canonical.isDistinctive))
        }
        let after = added(successors.flatMap(\.files))
        var lines: [String: Set<[UInt8]>] = [:]
        for file in commit.files {
            let gone = added([file]).subtracting(after)
            if !gone.isEmpty { lines[file.path] = gone }
        }
        guard !lines.isEmpty else { return nil }
        return (lines, after.isSubset(of: added(commit.files)))
    }

    // MARK: - Stashes and checkpoints

    private func stashCommits() async throws -> [String] {
        let result = try await git.run(["log", "-g", "--format=%H", "refs/stash", "--"])
        return result.succeeded ? result.stdoutString.split(separator: "\n").map(String.init) : []
    }

    mutating func addStashes() async throws {
        for (number, oid) in try await stashCommits().enumerated() {
            guard let stash = try await git.commit(oid), let base = stash.parents.first else { continue }
            let id = "stash:\(oid)"
            let fork = try await git.line(["merge-base", base, target.oid])
            var work = Work(source: LandedSource(id: id, name: "stash@{\(number)}", kind: .stash, tipOID: oid), place: "stash@{\(number)}, \(stash.subject)")
            work.segments.append(Segment(sourceID: id, base: base, tip: oid, relation: .stash, fork: fork))
            // Untracked files are kept in a commit of their own.
            if stash.parents.count > 2 { work.segments.append(Segment(sourceID: id, base: nil, tip: stash.parents[2], relation: .stash, fork: fork)) }
            works.append(work)
        }
    }

    mutating func addCheckpoints(store: LocalStore, live: Live) async throws {
        var records: [String: Checkpoint] = [:]
        for checkpoint in (try? await store.listCheckpoints(worktreeID: nil, limit: Int.max)) ?? [] { records[checkpoint.commitOID] = checkpoint }
        // The hidden refs are what keeps a checkpoint alive, so they decide what exists.
        let refs = try await git.lines([
            "for-each-ref", "--sort=-creatordate", "--format=%(objectname)%00%(tree)%00%(parent)%00%(creatordate:unix)%00%(contents:subject)", "refs/deckel/checkpoints",
        ])
        var seenTrees = Set(live.trees.values)
        var perOwner: [String: Int] = [:]
        var skipped = 0
        for line in refs {
            let fields = line.split(separator: "\0", omittingEmptySubsequences: false).map(String.init)
            guard fields.count == 5 else { continue }
            let record = records[fields[0]]
            // A safety backup holds what someone chose to replace.
            if record?.isSafetyBackup == true || fields[4].contains("Safety backup before") { continue }
            let parents = fields[2].split(separator: " ").map(String.init)
            let head = record.map(\.headOID) ?? (parents.count > 1 ? parents[0] : nil)
            let worktree = record.flatMap { item in workspace.worktrees.first { $0.id == item.worktreeID } }
            let owner = record?.branchName ?? "unknown"
            if !options.sources.isEmpty, !options.sources.contains(owner), !(worktree.map(isWanted) ?? false) { continue }
            guard seenTrees.insert(fields[1]).inserted else { continue }
            guard perOwner[owner, default: 0] < Self.maxCheckpointsPerWorktree else { skipped += 1; continue }
            perOwner[owner, default: 0] += 1

            let branchTip = live.branchTips[owner]
            // What the same place holds now. Without a later state, the checkpoint is the last word.
            let current = worktree.flatMap { live.trees[$0.id] ?? $0.headOID } ?? (branchTip != head ? branchTip : nil)
            let fork: String?
            if let head { fork = try await git.line(["merge-base", head, target.oid]) } else { fork = nil }
            // Commits under the checkpoint count as well when no branch has them any more.
            let isHeadKept = head == nil ? true : try await isReachable(head!, live: live)
            let label = record?.label ?? String(fields[4].dropFirst("Deckel checkpoint: ".count))
            let id = "checkpoint:\(fields[0])"
            works.append(Work(
                source: LandedSource(
                    id: id, name: owner == "unknown" ? label : owner, kind: .checkpoint, agent: worktree?.detectedAgent,
                    worktreePath: record?.worktreePath, tipOID: fields[0]
                ),
                segments: [Segment(sourceID: id, base: isHeadKept ? head : fork, tip: fields[1], relation: .checkpoint(current: current), fork: fork)],
                place: "checkpoint \"\(label)\" (\(record.map { String($0.id.uuidString.lowercased().prefix(8)) } ?? String(fields[0].prefix(8))))"
            ))
        }
        if skipped > 0 { note("\(skipped) older checkpoint\(skipped == 1 ? " was" : "s were") not compared.", isLimit: false) }
    }

    private func isReachable(_ commit: String, live: Live) async throws -> Bool {
        let result = try await git.run(["rev-list", "--max-count=1", commit, "--not", "--branches", "--remotes", "--tags", target.oid, "--"])
        return result.succeeded && result.stdout.isEmpty
    }

    // MARK: - Comparing

    private mutating func evaluateAll(_ run: LandedRun) async -> [[ChangeResult]] {
        enum Outcome: Sendable {
            case done([ChangeResult])
            case stopped
            case failed(String)
        }
        let jobs = works.enumerated().flatMap { index, work in work.segments.map { (index, $0) } }
        var outcomes: [[Outcome]] = works.map { _ in [] }
        var next = 0
        await withTaskGroup(of: (Int, Outcome).self) { group in
            func start() {
                guard next < jobs.count else { return }
                let (index, segment) = jobs[next]
                next += 1
                group.addTask {
                    do {
                        let found = try await run.evaluate(segment)
                        return (index, .done(try await run.withoutKept(found, segment: segment)))
                    } catch LandedStop.timeLimit {
                        return (index, .stopped)
                    } catch LandedStop.tooLarge {
                        return (index, .failed("Too many changes to compare."))
                    } catch {
                        return (index, .failed(error.localizedDescription))
                    }
                }
            }
            for _ in 0..<Self.parallelSegments { start() }
            for await (index, outcome) in group {
                outcomes[index].append(outcome)
                start()
            }
        }
        var results: [[ChangeResult]] = []
        for (index, list) in outcomes.enumerated() {
            var found: [ChangeResult] = []
            for outcome in list {
                switch outcome {
                case .done(let changes): found += changes
                case .stopped:
                    timeRanOut = true
                    works[index].source.isComplete = false
                    works[index].source.note = "Not fully compared before the time limit."
                case .failed(let message):
                    works[index].source.isComplete = false
                    works[index].source.note = "Could not be compared: \(message)"
                }
            }
            results.append(found)
        }
        return results
    }

    private mutating func assemble(_ results: [[ChangeResult]]) -> ([LandedFinding], [LandedSource]) {
        var findings: [LandedFinding] = []
        var sources: [LandedSource] = []
        // The same loss can show up in a branch, in its checkpoints and in a branch built on it.
        var holders: [Set<String>: Int] = [:]
        for (work, changes) in zip(works, results) {
            var source = work.source
            let isSecondary = [.checkpoint, .droppedCommits, .stash].contains(source.kind)
            for change in changes {
                guard change.status != .landed else { source.counts[.landed] += 1; continue }
                if !change.keys.isEmpty, let known = holders[change.keys] ?? (isSecondary ? holders.first { change.keys.isSubset(of: $0.key) }?.value : nil) {
                    let name = "\(source.name)\(source.kind == .checkpoint ? " (checkpoint)" : "")"
                    if findings[known].sourceID != source.id, findings[known].sourceName != source.name, !findings[known].alsoIn.contains(name) {
                        findings[known].alsoIn.append(name)
                    }
                    continue
                }
                holders[change.keys] = findings.count
                source.counts[change.status] += 1
                findings.append(finding(change, source: source, place: work.place, number: findings.count))
            }
            // Places without a result of their own would only make the list longer.
            if isSecondary || source.kind == .mergedBranch, source.isComplete, source.counts.total == source.counts.landed { source.counts = source.kind == .mergedBranch ? source.counts : LandedCounts() }
            if source.counts.total > 0 || !source.isComplete || source.kind == .worktree || source.kind == .branch { sources.append(source) }
        }
        return (findings, sources)
    }

    func finding(_ change: ChangeResult, source: LandedSource, place: String, number: Int) -> LandedFinding {
        let lastSeen: String
        switch source.kind {
        case .checkpoint, .stash: lastSeen = place
        case .droppedCommits: lastSeen = change.introducedBy.map { "\($0.title), which no branch holds" } ?? place
        default:
            if change.status == .uncommitted {
                lastSeen = "working files in \(source.worktreePath ?? place)"
            } else {
                lastSeen = change.introducedBy.map { "\($0.title) on \(place)" } ?? place
            }
        }
        return LandedFinding(
            id: "\(number):\(source.id):\(change.path)", status: change.status, sourceID: source.id, sourceName: source.name, agent: source.agent,
            worktreePath: source.worktreePath, path: change.path, kind: change.kind, header: change.header, lines: change.lines,
            omittedLines: change.omittedLines, reason: change.reason, lastSeen: lastSeen, lastSeenCommit: change.introducedBy?.summary,
            laterCommit: change.later?.summary, count: change.count, isTakenBack: change.isTakenBack ? true : nil
        )
    }

    // MARK: - Work that was committed on the target itself

    /// Squash merges leave no branch behind, so the target's own recent commits are looked at as well.
    mutating func recentMainline() async throws -> [HistoryCommit] {
        do {
            let commits = try await git.history(
                [target.oid], options: ["--first-parent", "--diff-merges=first-parent", "-U0", since, "--max-count=\(Self.maxMainlineCommits)"], paths: nil, maxBytes: 48 * 1024 * 1024
            )
            if commits.count == Self.maxMainlineCommits { note("Only the newest \(Self.maxMainlineCommits) commits of \(targetName) were looked at.", isLimit: false) }
            return commits
        } catch LandedStop.tooLarge {
            note("The recent commits of \(targetName) are too large to look at one by one.", isLimit: false)
            return []
        }
    }

    func losses(in commits: [HistoryCommit], run: LandedRun, known: Set<String>) async throws -> (source: LandedSource?, findings: [LandedFinding]) {
        var source = LandedSource(id: "target:\(targetName)", name: targetName, kind: .targetCommits, tipOID: target.oid)
        var findings: [LandedFinding] = []
        var seen = known
        for (_, change) in try await run.mainlineLosses(in: commits) {
            guard !change.keys.isSubset(of: seen) else { continue }
            seen.formUnion(change.keys)
            source.counts[change.status] += 1
            findings.append(finding(change, source: source, place: targetName, number: 1_000_000 + findings.count))
        }
        return (findings.isEmpty ? nil : source, findings)
    }
}
