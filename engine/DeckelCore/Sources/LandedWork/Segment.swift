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
    /// Where the work went on to after this. What it changed itself until then is no longer part of it.
    var last: String?
    /// The commits that it made after this.
    var later: Set<String> = []
    /// The target has the tip among its ancestors although no merge names it.
    var isContained = false
    /// A commit of the target that had this work without a merge that names it, because it was merged as one commit or picked.
    /// What that commit did not have is no part of this.
    var heldBy: String?
    /// The commit where the way to the target begins, unless it is the tip.
    var entry: String?

    /// True when every line can be followed from one commit to the next, up to the target.
    var canBeFollowed: Bool {
        if case .merged = relation { return true }
        return isContained || heldBy != nil
    }

    var start: String { heldBy ?? entry ?? tip }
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
    /// True when whoever made the later commit had these lines in front of them.
    var isKnown = false
    /// True when none of the commits of the target ever had it.
    var neverArrived = false
    /// True when the target got something from the same commit, or from a later one of the work.
    var wasIncluded = false

    /// It arrived, and somebody who knew it changed it.
    var isChange: Bool { status == .changedLater || (status == .unclear && isKnown) }
}

/// Added and removed lines that stand together.
struct ChangeGroup: Sendable {
    struct Line: Sendable {
        var number: Int
        var text: String
        var key: [UInt8]
        var isSignificant: Bool
    }

    /// The line of the new file where the group begins.
    var position = 0
    var removed: [Line] = []
    var added: [Line] = []

    /// Only blank lines and lone brackets.
    var isSilent: Bool { !removed.contains(where: \.isSignificant) && !added.contains(where: \.isSignificant) }

    /// The same words as before, with other line breaks, spacing or brackets.
    var isLayout: Bool {
        func words(_ lines: [Line]) -> [UInt8] { lines.flatMap(\.key).filter { !"()[]{}".utf8.contains($0) } }
        return !removed.isEmpty && !added.isEmpty && words(removed) == words(added)
    }

    static func split(_ hunk: DiffHunk) -> [ChangeGroup] {
        var groups: [ChangeGroup] = []
        // Where the new file has no lines, Git names the one before.
        var next = hunk.newCount == 0 ? hunk.newStart + 1 : hunk.newStart
        var current = ChangeGroup(position: next)
        func make(_ number: Int?, _ text: String) -> Line {
            let key = Canonical.line(text)
            return Line(number: number ?? 0, text: text, key: key, isSignificant: Canonical.isSignificant(key))
        }
        for line in hunk.lines {
            switch line.kind {
            case .addition:
                current.added.append(make(line.newLineNumber, line.text))
                next += 1
            case .deletion: current.removed.append(make(line.oldLineNumber, line.text))
            case .noNewline: break
            case .context:
                if !current.added.isEmpty || !current.removed.isEmpty { groups.append(current) }
                next += 1
                current = ChangeGroup(position: next)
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
    private var regions: [(position: Int, lines: Set<Int>, targetText: [String])] = []
    private var added: Set<[UInt8]> = []
    /// The target has no such file, so nothing lines up.
    var isWhole = false

    init(_ hunks: [DiffHunk]) {
        for hunk in hunks {
            let gone = Set(hunk.lines.filter { $0.kind == .deletion }.compactMap(\.oldLineNumber))
            lost.formUnion(gone)
            let position = hunk.oldCount == 0 ? hunk.oldStart + 1 : hunk.oldStart
            let texts = hunk.lines.filter { $0.kind == .addition }.map(\.text)
            regions.append((position, gone, texts))
            added.formUnion(texts.map { Canonical.line($0) })
        }
    }

    static let noFile: Alignment = {
        var result = Alignment([])
        result.isWhole = true
        return result
    }()

    func isLost(_ line: ChangeGroup.Line) -> Bool { isWhole || lost.contains(line.number) }

    /// True when the target has, to the letter, what stood here before this change.
    func isUntouched(by group: ChangeGroup) -> Bool {
        let added = Set(group.added.map(\.number)), old = group.removed.map(\.text)
        return regions.contains { $0.position == group.position && $0.lines == added && $0.targetText == old }
    }

    /// What the target has between two lines of the tip, and next to them.
    func newText(from first: Int, to end: Int) -> [String] {
        regions.filter { $0.position <= end && $0.position + $0.lines.count >= first }.flatMap(\.targetText)
    }

    /// True when the target has a new line with these words somewhere in the file.
    func adds(_ key: [UInt8]) -> Bool { added.contains(key) }

    /// What the target has where these lines should be.
    func targetText(at lines: [ChangeGroup.Line]) -> [String] {
        let numbers = Set(lines.map(\.number))
        return regions.filter { !$0.lines.isDisjoint(with: numbers) }.flatMap(\.targetText)
    }
}
