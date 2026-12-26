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
        var kind: LandedChangeKind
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
        // FolderFacts leaves open findings with status .missing when neverArrived && !wasIncluded while keeping missing at 0.
        lost = detail.arrival.missing == 0 ? [] : detail.arrival.findings.filter(\.isGone).flatMap { Lost.entries(for: $0) }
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
    static func entries(for finding: LandedFinding) -> [PieceAnswer.Lost] {
        // A single -U3 hunk can hold both an added/replaced group and a separate pure-deletion group.
        // Splitting them keeps deleted lines visible with is_back instead of folding them into more_lines.
        if finding.omittedLines == 0, !finding.lines.isEmpty {
            var addedIndices: [Int] = []
            var removedIndices: [Int] = []
            var groupAdded: [Int] = []
            var groupRemoved: [Int] = []
            func flushGroup() {
                if !groupAdded.isEmpty {
                    addedIndices += groupAdded
                } else if !groupRemoved.isEmpty {
                    removedIndices += groupRemoved
                }
                groupAdded.removeAll(keepingCapacity: true)
                groupRemoved.removeAll(keepingCapacity: true)
            }
            for (index, line) in finding.lines.enumerated() {
                switch line.kind {
                case .context: flushGroup()
                case .added: if line.isMissing { groupAdded.append(index) }
                case .removed: if line.isMissing { groupRemoved.append(index) }
                }
            }
            flushGroup()
            if !addedIndices.isEmpty, !removedIndices.isEmpty,
               addedIndices.count + removedIndices.count == finding.count {
                return [
                    make(from: finding, kind: finding.kind, isBack: false, indices: addedIndices),
                    make(from: finding, kind: .deletedLines, isBack: true, indices: removedIndices),
                ]
            }
        }
        return [Self(finding)]
    }

    private static func make(
        from finding: LandedFinding, kind: LandedChangeKind, isBack: Bool, indices: [Int]
    ) -> PieceAnswer.Lost {
        let lines = indices.map { finding.lines[$0].text }
        let lostIn = finding.laterCommit.map { CommitAnswer($0) }
        let starts = finding.header.firstMatch(of: /^@@ -(\d+)(?:,\d+)? \+(\d+)/)
        var lineNumber: Int?
        if let start = starts.flatMap({ Int(isBack ? $0.1 : $0.2) }), let first = indices.first {
            let other: LandedLine.Kind = isBack ? .added : .removed
            lineNumber = start + finding.lines[..<first].count { $0.kind != other }
        }
        return PieceAnswer.Lost(
            path: finding.path, kind: kind, line: lineNumber, lines: lines,
            moreLines: nil, isBack: isBack, lostIn: lostIn
        )
    }

    init(_ finding: LandedFinding) {
        let missing = finding.lines.filter(\.isMissing)
        let isBack = missing.isEmpty ? finding.kind == .deletedLines : missing.allSatisfy { $0.kind == .removed }
        self.isBack = isBack
        lines = missing.filter { isBack || $0.kind != .removed }.map(\.text)
        moreLines = finding.count > lines.count ? finding.count - lines.count : nil
        (path, kind, lostIn) = (finding.path, finding.kind, finding.laterCommit.map { CommitAnswer($0) })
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
        let deadline = Date().addingTimeInterval(question.seconds ?? 60)
        let path = try question.place()
        var picture = try await core.picture(of: path, target: question.target, timeLimitSeconds: max(0.0, deadline.timeIntervalSinceNow))
        let (root, gitDir, commonDir) = try await core.git.places(of: path)

        // Reconcile pieces whose commits crossed an ignorant merge so `project` agrees with `facts` and `piece`.
        var didChange = false
        for index in picture.pieces.indices {
            try Task.checkCancellation()
            guard Date() < deadline else {
                picture.isComplete = false
                break
            }
            let item = picture.pieces[index]
            guard item.kind == .folder || item.kind == .branch,
                  item.openFiles == 0,
                  item.stage == .lost || item.stage == .unclear || item.stage == .landed,
                  let tip = item.tip else { continue }
            let needsCheck: Bool
            do {
                needsCheck = try await hasIgnorantMerge(in: root, from: tip, to: picture.targetCommit.oid, deadline: deadline)
            } catch CheckStop.timeLimit {
                picture.isComplete = false
                break
            } catch CheckStop.tooLarge {
                continue
            }
            guard needsCheck else { continue }
            let remaining = deadline.timeIntervalSinceNow
            guard remaining > 0 else {
                picture.isComplete = false
                break
            }
            // Query landed facts directly by tip under the remaining deadline to avoid unbudgeted git status work.
            let worktree = Worktree(
                id: root, repoID: commonDir, name: URL(fileURLWithPath: root).lastPathComponent,
                rootPath: root, gitDir: gitDir, commonDir: commonDir,
                branch: item.branch, headOID: tip, isMain: gitDir == commonDir
            )
            var facts: FolderFacts
            do {
                facts = try await core.landed.facts(
                    of: FolderReading(worktree: worktree), target: question.target,
                    range: WorkRange(tip: tip), isThorough: true, timeLimitSeconds: remaining
                )
            } catch is CancellationError {
                throw CancellationError()
            } catch DeckelError.commandTimedOut {
                picture.isComplete = false
                break
            } catch {
                continue
            }
            if facts.arrival.isComplete {
                try await reconcileArrival(&facts, rangePaths: nil, deadline: deadline)
            }

            let arrival = facts.arrival
            if !arrival.isComplete {
                var updated = item
                updated.isComplete = false
                if updated.stage == .landed {
                    updated.stage = .unclear
                    updated.landedAt = nil
                    updated.changedLater = false
                }
                if updated != item {
                    picture.pieces[index] = updated
                    didChange = true
                }
                picture.isComplete = false
                if Date() >= deadline { break }
                continue
            }
            let missing = arrival.findings.filter(\.isGone)
            var updated = item
            switch arrival.state {
            case .lost:
                updated.stage = .lost
                updated.landedAt = nil
            case .unclear:
                updated.stage = .unclear
                updated.landedAt = nil
            case .arrived:
                updated.stage = .landed
                if updated.landedAt == nil { updated.landedAt = arrival.arrivedWith?.date }
            case .open, .nothing:
                continue
            }
            updated.lostLines = missing.reduce(0) { $0 + $1.count }
            updated.lostFiles = Set(missing.map(\.path)).count
            updated.changedLater = updated.stage == .landed && arrival.changed > 0
            updated.isComplete = updated.isComplete && arrival.isComplete
            if updated != item {
                picture.pieces[index] = updated
                didChange = true
            }
        }
        if didChange {
            picture.pieces = picture.pieces.enumerated().sorted { first, second in
                let (a, b) = (first.element, second.element)
                if a.stage != b.stage { return a.stage < b.stage }
                if a.stage == .landed, a.landedAt != b.landedAt { return (a.landedAt ?? .distantPast) > (b.landedAt ?? .distantPast) }
                return first.offset < second.offset
            }.map(\.element)
        }
        return ProjectAnswer(picture, root: root)
    }

    func piece(_ question: Question) async throws -> Answer {
        let deadline = Date().addingTimeInterval(question.seconds ?? 60)
        let id = try question.needed(question.piece, "a piece of work")
        let place = try question.place()
        let git = await core.git
        let landed = await core.landed
        let workspace = try await git.resolveWorktree(at: place).workspace
        var detail = try await landed.piece(
            id, workspace: workspace, target: question.target, start: question.from,
            timeLimitSeconds: max(0.0, deadline.timeIntervalSinceNow)
        ) { try await git.folder(at: $0.rootPath) }
        if var facts = detail.facts {
            if facts.openFiles == 0 {
                try await reconcileArrival(&facts, rangePaths: nil, deadline: deadline)
            }
            detail.facts = facts
            detail.arrival = facts.arrival
        }
        return PieceAnswer(detail)
    }
}
