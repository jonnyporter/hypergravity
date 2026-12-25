import DeckelModel
import Foundation

/// A stretch of work: everything that changed between two states of the files.
struct Segment: Sendable {
    enum DropEvidence: Sendable {
        /// A rebase left it out.
        case rebase
        /// No branch holds it. When most of it landed, the rest is probably an earlier version.
        case gone
        /// Somebody reset the branch, which is often meant.
        case reset
    }

    enum Relation: Sendable {
        /// A branch that the target does not contain as such. It may still have been squashed or picked.
        case branch
        /// A merge commit on the target's own line that names this work as a parent.
        case merged(HistoryCommit)
        case uncommitted
        case stash
        /// Commits that no branch holds any more.
        case dropped(event: String, evidence: DropEvidence)
        /// `current` is what the same worktree or branch holds now, nil when both are gone.
        case checkpoint(current: String?)
    }

    var sourceID: String
    /// Nil when the work started from nothing.
    var base: String?
    var tip: String
    var relation: Relation
    /// Newest commit that both the work and the target know. Nil when they share no history.
    var fork: String?
    /// Range of commits that made this work, for naming the one a change came from.
    var commits: String?
    /// Results can only be "not certain", because history that would settle them is not here.
    var isGuess = false
    /// Files to look at. Nil means all.
    var paths: [String]?
    /// Only these lines matter, by file. Nil means all.
    var onlyLines: [String: Set<[UInt8]>]?
}

/// One file of a comparison between two trees.
struct RawChange: Sendable {
    var path: String
    var oldPath: String?
    var oldMode: String
    var newMode: String
    var oldOID: String
    var newOID: String

    var isAdded: Bool { oldMode == "000000" }
    var isDeleted: Bool { newMode == "000000" }
    var isRenamed: Bool { oldPath != nil }
    var isSubmodule: Bool { oldMode == "160000" || newMode == "160000" }

    static func parse(_ data: Data) -> [RawChange] {
        let fields = GitReader.splitNUL(data)
        var result: [RawChange] = []
        var position = 0
        while position + 1 < fields.count {
            // :<old mode> <new mode> <old oid> <new oid> <status>
            let columns = fields[position].dropFirst().split(separator: " ").map(String.init)
            guard fields[position].hasPrefix(":"), columns.count == 5 else { position += 1; continue }
            let isPair = columns[4].hasPrefix("R") || columns[4].hasPrefix("C")
            guard !isPair || position + 2 < fields.count else { break }
            result.append(RawChange(
                path: fields[position + (isPair ? 2 : 1)], oldPath: columns[4].hasPrefix("R") ? fields[position + 1] : nil,
                oldMode: columns[0], newMode: columns[1], oldOID: columns[2], newOID: columns[3]
            ))
            position += isPair ? 3 : 2
        }
        return result
    }
}

struct TreeEntry: Sendable {
    var mode: String
    var oid: String
    var size: Int
}

/// The result for one change, before it is put into a report.
struct ChangeResult: Sendable {
    var path: String
    var kind: LandedChangeKind
    var status: LandedStatus
    var reason = ""
    var later: HistoryCommit?
    var header = ""
    var lines: [LandedLine] = []
    var omittedLines = 0
    /// How many lines this is about, with those that are left out above.
    var count = 0
    /// Lines next to these that arrived and were changed later.
    var changed = 0
    /// Identifies the missing text, so the same loss is reported once.
    var keys: Set<String> = []
    var introducedBy: HistoryCommit?
    /// True when the later commit was made from an old copy beyond reasonable doubt.
    var isOldCopy = false
    /// True when the later commit says in its message that it takes something back.
    var isAnnounced = false
    /// True when that commit is a revert, so the lines are gone although they had arrived.
    var isTakenBack = false
}

/// Added and removed lines that stand together.
struct ChangeGroup: Sendable {
    struct Line: Sendable {
        var number: Int
        var text: String
        var key: [UInt8]
        var isSignificant: Bool
    }

    var removed: [Line] = []
    var added: [Line] = []

    static func split(_ hunk: DiffHunk) -> [ChangeGroup] {
        var groups: [ChangeGroup] = []
        var current = ChangeGroup()
        func make(_ number: Int?, _ text: String) -> Line {
            let key = Canonical.line(text)
            return Line(number: number ?? 0, text: text, key: key, isSignificant: Canonical.isSignificant(key))
        }
        for line in hunk.lines {
            switch line.kind {
            case .addition: current.added.append(make(line.newLineNumber, line.text))
            case .deletion: current.removed.append(make(line.oldLineNumber, line.text))
            case .noNewline: break
            case .context:
                if !current.added.isEmpty || !current.removed.isEmpty { groups.append(current) }
                current = ChangeGroup()
            }
        }
        if !current.added.isEmpty || !current.removed.isEmpty { groups.append(current) }
        return groups
    }
}

/// How the tip of the work lines up with the target's version of the same file.
struct Alignment: Sendable {
    /// Lines of the tip that the target does not have in that place.
    private(set) var lost: Set<Int> = []
    private var regions: [(lines: Set<Int>, targetText: [String])] = []
    /// The target has no such file, so nothing lines up.
    var isWhole = false

    init(_ file: DiffFile?) {
        for hunk in file?.hunks ?? [] {
            let gone = Set(hunk.lines.filter { $0.kind == .deletion }.compactMap(\.oldLineNumber))
            lost.formUnion(gone)
            regions.append((gone, hunk.lines.filter { $0.kind == .addition }.map(\.text)))
        }
    }

    static let noFile: Alignment = {
        var result = Alignment(nil)
        result.isWhole = true
        return result
    }()

    func isLost(_ line: ChangeGroup.Line) -> Bool { isWhole || lost.contains(line.number) }

    /// What the target has where these lines should be.
    func targetText(at lines: [ChangeGroup.Line]) -> [String] {
        let numbers = Set(lines.map(\.number))
        return regions.filter { !$0.lines.isDisjoint(with: numbers) }.flatMap(\.targetText)
    }
}
