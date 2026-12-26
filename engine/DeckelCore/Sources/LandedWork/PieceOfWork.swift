import CheckpointKit
import DeckelModel
import Foundation
import GitWorkspace

/// One place that holds work, by itself.
public struct PieceDetail: Sendable {
    public var source: LandedSource
    /// What it changed. Empty for places that are only compared line by line, such as a stash.
    public var facts: FolderFacts?
    public var arrival: Arrival
    /// Newest first.
    public var commits: [BranchDetail.Commit] = []
}

extension LandedWorkService {
    /// The id is the one a report gives its sources. "range:<start>..<tip>" and "commit:<commit>" work as well, for work that no report names.
    /// `start` is where the work of a folder or a branch began. Without it only the last part counts that went into the target.
    public func piece(
        _ id: String, workspace: Workspace, target: String? = nil, start: String? = nil, timeLimitSeconds: Double = 60,
        open: @Sendable (Worktree) async throws -> FolderReading
    ) async throws -> PieceDetail {
        let parts = id.split(separator: ":", maxSplits: 1).map(String.init)
        guard parts.count == 2, let main = workspace.worktrees.first(where: \.isMain) ?? workspace.worktrees.first else { throw DeckelError.invalidPath(id) }
        let (kind, name) = (parts[0], parts[1])

        func detail(of folder: FolderReading, range: WorkRange, kind: LandedSourceKind, name: String) async throws -> PieceDetail {
            let facts = try await facts(of: folder, target: target, range: range, isThorough: true, timeLimitSeconds: timeLimitSeconds)
            let tip = range.tip ?? folder.worktree.headOID
            var detail = PieceDetail(
                source: LandedSource(id: id, name: name, kind: kind, worktreePath: kind == .worktree ? folder.worktree.rootPath : nil, tipOID: tip),
                facts: facts, arrival: facts.arrival
            )
            for stretch in facts.stretches where stretch.base != stretch.tip && !stretch.isWithin {
                detail.commits += try await WorkHistoryService(runner: runner).commits(workspace: workspace, from: stretch.base, to: stretch.tip)
            }
            return detail
        }

        // Only its commits are asked for here, so its open files are not read.
        let anywhere = FolderReading(worktree: main)
        switch kind {
        case "worktree":
            // The same folder can have two names, for example /var and /private/var.
            func plain(_ path: String) -> String { URL(fileURLWithPath: path).resolvingSymlinksInPath().path }
            guard let known = workspace.worktrees.first(where: { $0.id == name || plain($0.rootPath) == plain(name) }) else { throw DeckelError.invalidPath(name) }
            let folder = try await open(known)
            return try await detail(of: folder, range: WorkRange(start: start), kind: .worktree, name: folder.worktree.displayBranch)
        case "branch":
            return try await detail(of: anywhere, range: WorkRange(tip: "refs/heads/\(name)", start: start), kind: .branch, name: name)
        case "merge":
            // merge:<merge>:<side>
            let side = name.split(separator: ":").last.map(String.init) ?? name
            return try await detail(of: anywhere, range: WorkRange(tip: side), kind: .mergedBranch, name: String(side.prefix(8)))
        case "range":
            let ends = name.components(separatedBy: "..")
            guard ends.count == 2 else { throw DeckelError.invalidPath(id) }
            return try await detail(of: anywhere, range: WorkRange(tip: ends[1], start: ends[0]), kind: .branch, name: String(ends[1].prefix(8)))
        case "commit":
            let parent = try? await runner.runGit(["rev-parse", "--verify", "-q", "\(name)^"], in: main.rootURL)
            let start = parent?.succeeded == true ? "\(name)^" : ""
            return try await detail(of: anywhere, range: WorkRange(tip: name, start: start), kind: .targetCommits, name: String(name.prefix(8)))
        default:
            return try await rareDetail(id, workspace: workspace, target: target, timeLimitSeconds: timeLimitSeconds)
        }
    }

    /// Stashes, saved states, commits that no branch holds, and losses among the commits of the target itself.
    private func rareDetail(_ id: String, workspace: Workspace, target wanted: String?, timeLimitSeconds: Double) async throws -> PieceDetail {
        let (scratch, objects) = try Self.scratchObjects(for: workspace)
        defer { try? FileManager.default.removeItem(at: scratch) }
        let started = Date()
        let git = GitReader(
            runner: runner, directory: Self.directory(of: workspace), environment: ["GIT_OBJECT_DIRECTORY": objects.path],
            deadline: started.addingTimeInterval(timeLimitSeconds)
        )
        let target = try await Self.resolveTarget(git, workspace: workspace, requested: wanted)
        var survey = LandedSurvey(
            git: git, workspace: workspace, options: LandedOptions(target: target.name, timeLimitSeconds: timeLimitSeconds), started: started, scratchObjects: objects
        )
        let emptyTree = try await git.line(["hash-object", "-t", "tree", "/dev/null"]) ?? "4b825dc642cb6eb9a060e54bf8d69288fbee4904"
        try await survey.prepare(target: target.commit, name: target.name, emptyTree: emptyTree)
        let run = LandedRun(git: git, target: target.commit, targetName: target.name, emptyTree: emptyTree, tree: try await survey.readTargetTree())
        do {
            if id.hasPrefix("target:") {
                let (source, findings) = try await survey.losses(in: survey.recentMainline(), run: run, known: [])
                guard let source else { throw DeckelError.invalidPath(id) }
                var arrival = Arrival(state: findings.contains { $0.status == .missing } ? .lost : .unclear, findings: findings)
                arrival.missing = findings.filter { $0.status == .missing }.reduce(0) { $0 + max(1, $1.count) }
                arrival.lostIn = findings.first { $0.status == .missing }?.laterCommit
                return PieceDetail(source: source, arrival: arrival)
            }
            if id.hasPrefix("stash:") { try await survey.addStashes() }
            if id.hasPrefix("dropped:") {
                let former = try await survey.formerCommits()
                await run.setSurroundings(rivals: [], former: former.all, liveTips: [])
                try await survey.addDroppedCommits(former, run: run)
            }
            if id.hasPrefix("checkpoint:") { try await survey.addCheckpoints(store: store, live: LandedSurvey.Live()) }
            guard let work = survey.works.first(where: { $0.source.id == id }) else { throw DeckelError.invalidPath(id) }
            var changes: [ChangeResult] = []
            for segment in work.segments { changes += try await run.withoutKept(try await run.evaluate(segment), segment: segment) }
            var arrival = Arrival(findings: changes.filter { $0.status != .landed }.enumerated().map {
                survey.finding($1, source: work.source, place: work.place, number: $0)
            })
            let lost = changes.filter { $0.status == .missing }
            arrival.missing = lost.reduce(0) { $0 + max(1, $1.count) }
            arrival.lostIn = lost.first { $0.later != nil }?.later?.summary
            arrival.state = !lost.isEmpty ? .lost : changes.contains { $0.status.isOutstanding } ? .open
                : changes.contains { $0.status == .unclear } ? .unclear : .arrived
            var detail = PieceDetail(source: work.source, arrival: arrival)
            if id.hasPrefix("dropped:"), let segment = work.segments.first {
                detail.commits = try await WorkHistoryService(runner: runner).commits(workspace: workspace, from: segment.base, to: segment.tip)
            }
            return detail
        } catch LandedStop.timeLimit {
            throw DeckelError.commandTimedOut(executable: "The landed check", timeoutSeconds: timeLimitSeconds)
        } catch LandedStop.tooLarge {
            throw DeckelError.commandFailed(executable: "The landed check", exitCode: 1, stderr: "This is too large to compare.")
        }
    }
}
