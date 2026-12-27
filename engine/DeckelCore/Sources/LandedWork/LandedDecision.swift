import DeckelModel
import Foundation

/// When both sides of a merge changed the same place, somebody has to decide what stands there. After that the lines of one
/// side are gone for one of two reasons: both wishes were written into one version, or the other side was taken and these
/// lines were forgotten. Only text that neither side had can be an answer to both.
extension LandedRun {
    /// What a merge did with lines that one of its sides had and that are not in its result, by the numbers of the lines.
    struct Decision: Sendable {
        /// Nothing in the new text answers to these.
        var dropped: Set<Int> = []
        /// The new text may be about these, or it may not.
        var doubtful: Set<Int> = []
    }

    /// Nil when the merge did not take these lines out of any of the files where they can be.
    func decision(of merge: HistoryCommit, lost: Lost, path known: String? = nil) async throws -> Decision? {
        let keys = lost.tellingKeys
        for path in Set([known, lost.change.path, lost.targetPath].compactMap { $0 }).sorted() {
            var own: String?
            for parent in merge.parents where own == nil {
                if try await has(anyOf: keys, path: path, in: parent) { own = parent }
            }
            guard let own else { continue }
            let hunks = try await self.hunks(from: own, to: merge.oid, path: path)
            let places = try await self.places(of: Self.hunks(of: hunks, removing: keys), among: hunks, in: merge, own: own, path: path, oldPath: path)
            guard !places.isEmpty else { continue }
            return Self.fates(of: lost.lines.map { line in (line, places.first { $0.removed.contains(line.key) } ?? places[0]) })
        }
        return nil
    }

    /// The same for lines whose place is known: `at` is their number on their own side.
    func decision(
        of merge: HistoryCommit, own: String, _ lines: [(line: ChangeGroup.Line, at: Int)], hunks: [DiffHunk], path: String, oldPath: String
    ) async throws -> Decision {
        let places = try await self.places(of: hunks, among: hunks, in: merge, own: own, path: path, oldPath: oldPath)
        return Self.fates(of: lines.map { entry in (entry.line, places.first { $0.range.contains(entry.at) }) })
    }

    private func places(
        of wanted: [DiffHunk], among hunks: [DiffHunk], in merge: HistoryCommit, own: String, path: String, oldPath: String
    ) async throws -> [Place] {
        var theirs: [CanonicalFile] = [], others: [DiffHunk] = []
        // Old text that is back is an answer to nobody.
        var old = [try await file(oldPath, in: own)]
        for parent in merge.parents where parent != own {
            var text = try await file(path, in: parent)
            // The merge may keep our new name but the other side's text.
            if text == nil, let rename = try await rawChanges(parent, merge.oid).first(where: { $0.path == path && $0.isRenamed }) {
                text = try await self.text(rename.oldOID)
                others += try await self.hunks(of: rename.oldOID, rename.newOID)
            } else {
                if text == nil { text = try await file(oldPath, in: parent) }
                others += try await self.hunks(from: parent, to: merge.oid, path: path)
            }
            if let text { theirs.append(text) }
            if let start = try await mergeBase(own, parent) { old.append(try await file(oldPath, in: start)) }
        }
        let known = old.compactMap { $0 }
        return wanted.map { hunk in
            Place(hunk, own: hunks, others: others) { key in
                func isIn(_ texts: [CanonicalFile]) -> Bool { texts.contains { $0.countWrapped(key) > 0 } }
                return isIn(theirs) ? .theirs : isIn(known) ? .old : .new
            }
        }
    }

    func hunks(from old: String, to new: String, path: String) async throws -> [DiffHunk] {
        let key = "\(old) \(new)\0\(path)"
        if patchCache[key] == nil { patchCache[key] = try await wide.diff(old, new, options: ["-U0", "--no-renames"], paths: [path]) }
        return patchCache[key]?.first?.hunks ?? []
    }

    /// Where a line in the result comes from.
    private enum Origin { case theirs, old, new }

    /// Where lines were taken out, and what stands there now.
    private struct Place {
        /// Lines by their words.
        typealias Words = Set<String>

        let removed: Set<[UInt8]>
        /// The numbers of the lines that were taken out.
        let range: Range<Int>
        /// The lines of this side that are gone.
        var gone: [Words] = []
        /// The lines that no side had.
        var new: [Words] = []
        /// What each side has here, whether or not the merge kept it.
        var mine: Words = [], theirs: Words = []
        /// True when something here is exactly as the other side has it.
        var keepsTheirs = false

        init(_ hunk: DiffHunk, own: [DiffHunk], others: [DiffHunk], origin: ([UInt8]) -> Origin) {
            func words(_ kind: DiffLineKind, _ hunks: [DiffHunk]) -> [(key: [UInt8], words: Words)] {
                LandedRun.lines(kind, of: hunks.filter { Self.isNear($0, hunk) }).map { ($0.key, LandedRun.pieces(of: $0.text)) }
            }
            removed = Set(LandedRun.lines(.deletion, of: [hunk]).map(\.key))
            range = hunk.oldStart..<(hunk.oldStart + hunk.oldCount)
            gone = words(.deletion, own).map(\.words)
            mine = gone.reduce(into: []) { $0.formUnion($1) }
            theirs = words(.deletion, others).reduce(into: []) { $0.formUnion($1.words) }
            for line in words(.addition, own) {
                switch origin(line.key) {
                case .theirs: (theirs, keepsTheirs) = (theirs.union(line.words), true)
                case .old: break
                case .new: new.append(line.words)
                }
            }
        }

        /// True when two changes with the same result are no more than a few lines apart there.
        private static func isNear(_ first: DiffHunk, _ second: DiffHunk) -> Bool {
            func range(_ hunk: DiffHunk) -> ClosedRange<Int> {
                hunk.newCount == 0 ? hunk.newStart...hunk.newStart : (hunk.newStart - 1)...(hunk.newStart - 1 + hunk.newCount)
            }
            let (a, b) = (range(first), range(second))
            return a.lowerBound <= b.upperBound + 3 && b.lowerBound <= a.upperBound + 3
        }

        enum Fate { case rewritten, doubtful, dropped, silent }

        func fate(of line: ChangeGroup.Line) -> Fate {
            guard !new.isEmpty else { return .dropped }
            let words = LandedRun.pieces(of: line.text)
            guard !words.isEmpty else { return .silent }
            // What only the other side said here. New text with these words is that side's, with something added.
            let foreign = theirs.subtracting(mine)
            // Both sides had to give way to something else.
            var isDoubtful = !keepsTheirs && new.allSatisfy { $0.isDisjoint(with: foreign) }
            for text in new {
                // A new line first of all answers to the line that it has the most in common with. What is left of it can
                // answer to others.
                let common = words.intersection(text).count
                let closest = gone.max { $0.intersection(text).count < $1.intersection(text).count } ?? []
                let isClosest = common == closest.intersection(text).count
                let own = words.subtracting(theirs).subtracting(isClosest ? [] : closest)
                let answered = own.intersection(text).count
                if answered > 0, answered * 2 >= own.count { return .rewritten }
                guard isClosest else { continue }
                let isSimilar = common * 2 >= words.count
                if isSimilar, text.isDisjoint(with: foreign) { return .rewritten }
                if answered > 0 || (own.isEmpty && isSimilar) { isDoubtful = true }
            }
            return isDoubtful ? .doubtful : .dropped
        }
    }

    private static func fates(of lines: [(line: ChangeGroup.Line, place: Place?)]) -> Decision {
        var result = Decision()
        var last = Place.Fate.silent, waiting: [Int] = []
        func note(_ numbers: [Int], _ fate: Place.Fate) {
            if fate == .dropped { result.dropped.formUnion(numbers) } else if fate != .rewritten { result.doubtful.formUnion(numbers) }
        }
        for (line, place) in lines.sorted(by: { $0.line.number < $1.line.number }) {
            let fate = place?.fate(of: line) ?? .dropped
            // A line such as "else:" says nothing by itself. It goes with the line before it, or else with the one after it.
            if fate == .silent {
                if last == .silent { waiting.append(line.number) } else { note([line.number], last) }
                continue
            }
            note(waiting + [line.number], fate)
            (last, waiting) = (fate, [])
        }
        note(waiting, .silent)
        // Where some lines were forgotten, those that are not certain belong to them more likely than not.
        if !result.dropped.isEmpty { result = Decision(dropped: result.dropped.union(result.doubtful)) }
        return result
    }

    /// The words of a line, with names such as `rateLimit` and `rate_limit` taken apart, and without those that every program is made of.
    static func pieces(of text: String) -> Set<String> {
        var result: Set<String> = []
        var word = ""
        func end() {
            if !word.isEmpty { result.insert(word.lowercased()) }
            word = ""
        }
        for character in text {
            guard character.isLetter || character.isNumber else { end(); continue }
            if character.isUppercase, let last = word.last, !last.isUppercase { end() }
            word.append(character)
        }
        end()
        return result.subtracting(everywhere)
    }

    private static let everywhere: Set<String> = [
        "return", "func", "function", "fn", "def", "let", "var", "const", "val", "if", "else", "elif", "guard", "for", "while", "in", "of", "do", "end", "then",
        "self", "this", "super", "class", "struct", "enum", "import", "from", "public", "private", "static", "final", "export", "default", "async", "await",
        "try", "catch", "except", "throw", "throws", "raise", "switch", "case", "break", "continue", "pass", "new", "true", "false", "null", "nil", "none",
        "void", "int", "string", "str", "bool", "and", "or", "not", "is", "as", "the", "a", "an", "to", "with",
    ]
}
