import DeckelModel
import Foundation
import LandedWork

/// One piece of work on its way into the main branch.
public struct WorkPiece: Identifiable, Hashable, Sendable {
    public enum Kind: String, Codable, Sendable {
        /// Only a branch, also one that nothing but its merge still remembers.
        case branch
        /// A folder of the repository, with its branch and its open files.
        case folder
        case stash
        case saved
        /// Commits that no branch holds any more.
        case dropped
        /// Made on the main branch itself.
        case direct
    }

    /// How far it got. The order is the order of urgency.
    public enum Stage: String, Codable, Sendable, CaseIterable, Comparable {
        /// It was merged or committed before, and part of it is gone.
        case lost
        case committed
        case working
        /// Main differs, and the history does not say whether that was meant.
        case unclear
        case landed

        private var rank: Int { Self.allCases.firstIndex(of: self) ?? 0 }
        public static func < (first: Stage, second: Stage) -> Bool { first.rank < second.rank }
        public var isOpen: Bool { self <= .working }
    }

    /// Another piece changes the same lines.
    public struct Clash: Hashable, Sendable {
        public let other: String
        public let paths: [String]
    }

    /// The name that `LandedWorkService.piece` knows.
    public let id: String
    public var kind: Kind
    /// From its commits, its branch or its message. Nil when none of them says what it is.
    public var title: String?
    public var branch: String?
    public var folder: String?
    public var agent: AgentKind?
    public var stage: Stage
    public var lostLines = 0
    /// Files with a loss.
    public var lostFiles = 0
    public var commits = 0
    /// Files that are not committed.
    public var openFiles = 0
    public var clash: Clash?
    public var landedAt: Date?
    public var tip: String?
    /// It arrived, and a later commit edited it.
    public var changedLater = false
    /// False when the check could not compare all of it.
    public var isComplete = true
}

/// Everything in a repository that is on its way into the main branch, or got there lately.
public struct ProjectPicture: Sendable {
    public var target: String
    public var targetCommit: LandedCommit
    /// Lost work first, then committed, then open files, then what is not certain, then what landed, the newest first.
    public var pieces: [WorkPiece]
    public var lastMerge: LandedCommit?
    /// False when the time was over before everything was compared.
    public var isComplete: Bool

    public init(report: LandedReport, history: WorkHistory, worktrees: [Worktree] = [], conflicts: [ConflictItem] = []) {
        let findings = Dictionary(grouping: report.findings, by: \.sourceID)
        var found = report.sources.filter { $0.counts.total > 0 }.map { source in
            WorkPiece(
                source, findings: findings[source.id] ?? [], origin: history.origins[source.id], target: report.target,
                worktree: worktrees.first { $0.rootPath == source.worktreePath }
            )
        }
        // Two pieces that change the same lines point at each other.
        let pieceIn = Dictionary(found.compactMap { piece in piece.folder.map { ($0, piece.id) } }, uniquingKeysWith: { first, _ in first })
        for conflict in conflicts where conflict.severity == .mergeConflict {
            let folders = [conflict.worktreeAID, conflict.worktreeBID].map { id in worktrees.first { $0.id == id }?.rootPath ?? id }
            guard let first = pieceIn[folders[0]], let second = pieceIn[folders[1]] else { continue }
            for index in found.indices where found[index].stage.isOpen && found[index].clash == nil {
                if found[index].id == first { found[index].clash = WorkPiece.Clash(other: second, paths: conflict.paths) }
                if found[index].id == second { found[index].clash = WorkPiece.Clash(other: first, paths: conflict.paths) }
            }
        }
        let direct = history.directCommits.map { commit in
            WorkPiece(
                id: "commit:\(commit.oid)", kind: .direct, title: WorkTitle.from(subject: commit.subject) ?? commit.subject, branch: report.target,
                stage: .landed, commits: 1, landedAt: commit.date, tip: commit.oid
            )
        }
        target = report.target
        targetCommit = report.targetCommit
        lastMerge = history.lastMerge
        isComplete = report.isComplete
        pieces = (found + direct).enumerated().sorted { first, second in
            let (a, b) = (first.element, second.element)
            if a.stage != b.stage { return a.stage < b.stage }
            if a.stage == .landed, a.landedAt != b.landedAt { return (a.landedAt ?? .distantPast) > (b.landedAt ?? .distantPast) }
            return first.offset < second.offset
        }.map(\.element)
    }
}

private extension WorkPiece {
    init(_ source: LandedSource, findings: [LandedFinding], origin: WorkOrigin?, target: String, worktree: Worktree?) {
        let isDetached = source.kind == .worktree && worktree?.isDetached == true
        let first = origin?.first?.subject
        var title: String?, branch: String?
        let kind: Kind
        switch source.kind {
        case .worktree, .branch, .mergedBranch, .droppedCommits:
            kind = source.kind == .worktree ? .folder : source.kind == .droppedCommits ? .dropped : .branch
            branch = isDetached ? nil : source.name
            // Open files on main itself are not named after its commits, and without a branch only those are left.
            let subject = first.flatMap(WorkTitle.from(subject:))
            if isDetached || WorkTitle.isMadeUp(source.name) { title = subject } else if source.name != target {
                title = WorkTitle.of(branch: source.name, commits: origin?.commitCount ?? 0, firstSubject: first)
            }
        case .stash: (kind, (title, branch)) = (.stash, first.map(WorkTitle.from(stash:)) ?? (nil, nil))
        case .checkpoint: (kind, title) = (.saved, first.flatMap(WorkTitle.from(checkpoint:)))
        case .targetCommits: (kind, branch) = (.direct, target)
        }

        let missing = findings.filter(\.isGone)
        let stage: Stage = switch source.status {
        case .missing: .lost
        case .changedLater where !missing.isEmpty: .lost
        case .uncommitted: source.counts.neverMerged > 0 ? .committed : .working
        case .neverMerged: .committed
        case .unclear: .unclear
        case .changedLater, .landed: .landed
        }
        self.init(
            id: source.id, kind: kind, title: title, branch: branch, folder: source.worktreePath,
            agent: source.agent ?? branch.flatMap(WorkTitle.agent(ofBranch:)), stage: stage,
            lostLines: missing.reduce(0) { $0 + $1.count }, lostFiles: Set(missing.map(\.path)).count,
            commits: source.counts.neverMerged > 0 || stage != .committed ? origin?.commitCount ?? 0 : 0,
            openFiles: Set(findings.filter { $0.status == .uncommitted }.map(\.path)).count,
            landedAt: stage == .landed ? origin?.landedBy?.date ?? origin?.last?.date : nil, tip: source.tipOID,
            changedLater: source.status == .changedLater, isComplete: source.isComplete
        )
    }
}

extension DeckelCoordinator {
    /// The whole picture of the repository that a folder belongs to. In a large one this takes many seconds.
    public func picture(of path: String, target: String? = nil, timeLimitSeconds: Double = 60) async throws -> ProjectPicture {
        let workspace = try await git.resolveWorktree(at: path).workspace
        async let conflicts = git.computeConflictRadar(workspaces: [workspace])
        let report = try await landed.check(workspace: workspace, options: LandedOptions(target: target, timeLimitSeconds: timeLimitSeconds))
        let history = try await history.history(workspace: workspace, report: report)
        return ProjectPicture(report: report, history: history, worktrees: workspace.worktrees, conflicts: await conflicts)
    }

    /// One piece of that picture in full.
    public func piece(_ id: String, of path: String, target: String? = nil, start: String? = nil) async throws -> PieceDetail {
        let workspace = try await git.resolveWorktree(at: path).workspace
        return try await landed.piece(id, workspace: workspace, target: target, start: start) { try await git.folder(at: $0.rootPath) }
    }
}
