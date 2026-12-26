import DeckelCore
import Foundation

struct ProjectAnswer: Encodable, Sendable {
    struct Piece: Encodable, Sendable {
        struct Clash: Encodable, Sendable {
            /// The other piece.
            var piece: String
            var files: [String]
        }

        var id: String
        var kind: WorkPiece.Kind
        /// Left out when neither its commits nor its branch say what it is.
        var title: String?
        var branch: String?
        var folder: String?
        var agent: String?
        var stage: WorkPiece.Stage
        var clash: Clash?
        var commits: Int
        var openFiles: Int
        var lostLines: Int
        var lostFiles: Int
        var landedAt: Date?
        var tip: String?
        var changedLater: Bool
        var isComplete: Bool
    }

    var root: String
    var target: String
    var targetTip: CommitAnswer
    var pieces: [Piece]
    /// Older ones that landed and are not listed.
    var moreLanded: Int
    var landedThisWeek: Int
    var lastMerge: CommitAnswer?
    var isComplete: Bool

    static let mostLanded = 100

    init(_ picture: ProjectPicture, root: String) {
        self.root = realPath(root)
        (target, targetTip, isComplete) = (picture.target, CommitAnswer(picture.targetCommit), picture.isComplete)
        lastMerge = picture.lastMerge.map { CommitAnswer($0) }
        let landed = picture.pieces.count { $0.stage == .landed }
        moreLanded = max(0, landed - Self.mostLanded)
        landedThisWeek = picture.pieces.count { $0.stage == .landed && ($0.landedAt ?? .distantPast).timeIntervalSinceNow > -7 * 86400 }
        // The ones that landed come last, the newest first.
        pieces = picture.pieces.dropLast(moreLanded).map { piece in
            Piece(
                id: piece.id, kind: piece.kind, title: piece.title, branch: piece.branch, folder: piece.folder.map(realPath),
                agent: piece.agent?.id, stage: piece.stage, clash: piece.clash.map { Piece.Clash(piece: $0.other, files: $0.paths) },
                commits: piece.commits, openFiles: piece.openFiles, lostLines: piece.lostLines, lostFiles: piece.lostFiles,
                landedAt: piece.landedAt, tip: piece.tip, changedLater: piece.changedLater, isComplete: piece.isComplete
            )
        }
    }
}

private extension AgentKind {
    /// The names that the helper has for them.
    var id: String? {
        switch self {
        case .claudeCode: "claude"
        case .codex: "codex"
        case .antigravity: "antigravity"
        case .cursor: "cursor"
        case .aider: "aider"
        case .custom: nil
        }
    }
}

struct PieceAnswer: Encodable, Sendable {
    /// Lines of one place in a file that are not in the target any more.
    struct Lost: Encodable, Sendable {
        var path: String
        /// Where they were, in the file as this work had it.
        var line: Int?
        var lines: [String]
        /// How many more there are than the ones that are listed.
        var moreLines: Int?
        /// The other way round: this work deleted them, and they are there again.
        var isBack: Bool
        var lostIn: CommitAnswer?
    }

    var id: String
    var branch: String?
    var folder: String?
    var state: Arrival.State
    var commits: [CommitAnswer]
    var lost: [Lost]
    var landedBy: CommitAnswer?
    /// What merging it would do. Left out where only the lines are compared, as for a stash.
    var clash: [String]?
    var files: Int?
    var added: Int?
    var removed: Int?
    var openFiles: Int?
    var behind: Int?
    var isComplete: Bool

    init(_ detail: PieceDetail) {
        let source = detail.source
        (id, folder, state) = (source.id, source.worktreePath.map(realPath), detail.arrival.state)
        branch = [.worktree, .branch].contains(source.kind) ? detail.facts?.branch ?? (source.id.hasPrefix("branch:") ? source.name : nil) : nil
        commits = detail.commits.map { CommitAnswer($0.commit, added: $0.additions, removed: $0.deletions) }
        lost = detail.arrival.findings.filter(\.isGone).map(Lost.init)
        landedBy = detail.arrival.arrivedWith.map { CommitAnswer($0) }
        if let facts = detail.facts {
            (clash, files, openFiles, behind) = (facts.clash, facts.files.count, facts.openFiles, facts.behind)
            added = facts.files.reduce(0) { $0 + ($1.added ?? 0) }
            removed = facts.files.reduce(0) { $0 + ($1.removed ?? 0) }
        }
        isComplete = detail.arrival.isComplete && source.isComplete
    }
}

private extension PieceAnswer.Lost {
    init(_ finding: LandedFinding) {
        let missing = finding.lines.filter(\.isMissing)
        let isBack = !missing.isEmpty && missing.allSatisfy { $0.kind == .removed }
        self.isBack = isBack
        lines = missing.filter { isBack || $0.kind != .removed }.map(\.text)
        moreLines = finding.count > lines.count ? finding.count - lines.count : nil
        (path, lostIn) = (finding.path, finding.laterCommit.map { CommitAnswer($0) })
        // @@ -12,7 +12,9 @@ counts the lines before and after. The deleted ones are only in the first.
        let starts = finding.header.firstMatch(of: /^@@ -(\d+)(?:,\d+)? \+(\d+)/)
        if let start = starts.flatMap({ Int(isBack ? $0.1 : $0.2) }), let first = finding.lines.firstIndex(where: \.isMissing) {
            let other: LandedLine.Kind = isBack ? .added : .removed
            line = start + finding.lines[..<first].count { $0.kind != other }
        }
    }
}

extension Engine {
    func project(_ question: Question) async throws -> Answer {
        let path = try question.place()
        let picture = try await core.picture(of: path, target: question.target, timeLimitSeconds: question.seconds ?? 60)
        return ProjectAnswer(picture, root: try await core.git.places(of: path).root)
    }

    func piece(_ question: Question) async throws -> Answer {
        let id = try question.needed(question.piece, "a piece of work")
        return PieceAnswer(try await core.piece(id, of: question.place(), target: question.target, start: question.from))
    }
}
