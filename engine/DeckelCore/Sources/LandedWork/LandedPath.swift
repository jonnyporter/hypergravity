import DeckelModel
import Foundation
import GitWorkspace

/// Lines of one file that were added and removed.
struct LineCount: Sendable, Hashable {
    var added = 0, removed = 0

    static func + (first: LineCount, second: LineCount) -> LineCount {
        LineCount(added: first.added + second.added, removed: first.removed + second.removed)
    }

    static func += (first: inout LineCount, second: LineCount) { first = first + second }
}

/// Follows finished work from the commit that ended it to the target, one commit after the other.
///
/// Every line keeps its place through all that changes around it. So nobody has to guess which text is the same one: a line
/// is there, or one commit took it out, and only that commit needs an explanation. Text that only looks the same plays no part.
extension LandedRun {
    /// One commit on the way. Each of them has the finished work among its ancestors.
    struct Step: Sendable {
        var oid: String
        /// The parent through which the work came.
        var from: String
        /// The other sides of a merge.
        var others: [String]
        var isFirstParent: Bool
    }

    struct Route: Sendable {
        var steps: [Step] = []
        /// All commits up to the end that have the start among their ancestors, and the start itself.
        var members: Set<String>
    }

    /// What one step did to one file.
    struct Edit: Sendable {
        /// Which step of the way it is.
        var position: Int
        var step: Step
        var commit: HistoryCommit
        var file: DiffFile
        var map: LineMap
    }

    /// One thing that the work did to a file, and where to look for it.
    struct Item: Sendable {
        enum Kind: Sendable {
            /// A line has to be there.
            case line
            /// An old line must not come back to its place.
            case oldLine
            /// The file has these permissions, has this content, is there at all, or is not there.
            case mode, content, presence, absence
        }

        var kind: Kind
        var path: String
        /// The line as the work wrote it, or the old one.
        var line = ChangeGroup.Line(number: 0, text: "", key: [], isSignificant: false)
        /// The work took the line from another place in the same file.
        var isMoved = false
        /// How the old lines with the same words were written, when the work only changed the spacing.
        var oldTexts: Set<String> = []
        /// The lines of the file that hold it, more than one when it was wrapped. For an old line the ones above and below its place.
        var numbers: [Int] = []
        /// The permissions, or the name of the content.
        var value = ""
        /// Tells it from everything else that the work did.
        var id = ""
        /// The letters of the line as the work wrote it, and as it is now.
        var written: [UInt8] = [], letters: [UInt8] = []
        /// Who wrote the same words with other punctuation.
        var altered: HistoryCommit?
    }

    /// Something that a step took away.
    struct Gone: Sendable {
        /// What it was before that.
        var item: Item
        var edit: Edit
        /// Where the old line is now, or where the file is.
        var number: Int?
        var path: String
        /// Where following it began, and what it was there.
        var start: String
        var first: Item
    }

    enum Outcome: Sendable {
        case there(Item)
        case gone(Gone)
    }

    // MARK: - The way

    /// The commits between two, the oldest first. Nil when the first is not among the ancestors of the second.
    func route(from start: String, to end: String) async throws -> Route? {
        let key = "\(start) \(end)"
        if let known = routes[key] { return known }
        var route = Route(members: [start])
        var isThere = true
        if start != end {
            var parents: [String: [String]] = [:]
            for line in try await git.lines(["rev-list", "--ancestry-path", "--parents", "\(start)..\(end)", "--"]) {
                let fields = line.split(separator: " ").map(String.init)
                parents[fields[0]] = Array(fields.dropFirst())
            }
            route.members.formUnion(parents.keys)
            var current = end
            while current != start {
                guard let all = parents[current], var index = all.firstIndex(where: route.members.contains) else {
                    isThere = false
                    break
                }
                // A fast-forward can put the previous target on the second side.
                // Follow its edits when both parents knew the work.
                if all.dropFirst(index + 1).contains(where: route.members.contains) {
                    if previousTarget == nil {
                        let log = try await git.run(["rev-list", "--walk-reflogs", "--max-count=1000", targetName, "--"])
                        let tips = log.stdoutString.split(separator: "\n").map(String.init)
                        previousTarget = Dictionary(zip(tips, tips.dropFirst()), uniquingKeysWith: { newest, _ in newest })
                    }
                    if let prior = previousTarget?[current], route.members.contains(prior), let recorded = all.firstIndex(of: prior) {
                        index = recorded
                    }
                }
                var others = all
                others.remove(at: index)
                route.steps.append(Step(oid: current, from: all[index], others: others, isFirstParent: index == 0))
                current = all[index]
            }
            route.steps.reverse()
        }
        routes[key] = .some(isThere ? route : nil)
        return isThere ? route : nil
    }

    /// The steps that touched a file. All files of the work are read in one go.
    func edits(of path: String, from start: String, to end: String) async throws -> [Edit] {
        let key = "\(start) \(end)"
        if let known = editCache[key]?[path] { return known }
        let wanted = followed.union([path]).subtracting((editCache[key] ?? [:]).keys)
        var found = Dictionary(uniqueKeysWithValues: wanted.map { ($0, [Edit]()) })
        let steps = try await route(from: start, to: end)?.steps ?? []
        func add(_ files: [DiffFile], _ position: Int, _ commit: HistoryCommit) {
            for file in files where found[file.path] != nil {
                found[file.path]!.append(Edit(position: position, step: steps[position], commit: commit, file: file, map: LineMap(file.hunks)))
            }
        }
        var first = 0
        while first < steps.count {
            var last = first
            if steps[first].isFirstParent {
                while last + 1 < steps.count, steps[last + 1].isFirstParent { last += 1 }
                let positions = Dictionary(uniqueKeysWithValues: (first...last).map { (steps[$0].oid, $0) })
                let options = ["--first-parent", "--diff-merges=first-parent", "-U0"]
                let commits = try await wide.history(["\(steps[first].from)..\(steps[last].oid)"], options: options, paths: wanted.sorted())
                for commit in commits.reversed() {
                    if let position = positions[commit.oid] { add(commit.files, position, commit) }
                }
            } else {
                let files = try await wide.diff(steps[first].from, steps[first].oid, options: ["-U0", "--no-renames"], paths: wanted.sorted())
                if !files.isEmpty, let commit = try await git.commit(steps[first].oid) { add(files, first, commit) }
            }
            first = last + 1
        }
        editCache[key, default: [:]].merge(found) { known, _ in known }
        return editCache[key]?[path] ?? []
    }

    func follow(_ first: Item, from start: String, to end: String) async throws -> Outcome {
        var item = first
        var gone: Gone?
        var edits = try await self.edits(of: item.path, from: start, to: end)
        var index = 0
        while index < edits.count {
            let edit = edits[index]
            index += 1
            if let lost = gone {
                // Somebody may have put it right later.
                switch item.kind {
                case .line:
                    guard !edit.file.isDeletedFile, let old = try await text(lost.edit.file.oldBlobOID), let new = try await text(edit.file.newBlobOID),
                          let back = try await place(lost.item, of: old, in: new, path: item.path, hunks: edit.file.hunks, by: edit) else { continue }
                    (item, gone) = (back, nil)
                case .oldLine:
                    let isOut = edit.file.isDeletedFile || Self.numbers(of: item.line.key, .deletion, between: item.numbers, in: edit.file.hunks).first != nil
                    item.numbers = edit.map.edges(item.numbers)
                    if isOut { gone = nil }
                default:
                    if Self.isRight(item, after: edit.file) { gone = nil }
                }
                continue
            }
            let (next, number) = try await pass(item, edit)
            guard let next else {
                gone = Gone(item: item, edit: edit, number: number, path: item.path, start: start, first: first)
                if item.kind == .oldLine { item.numbers = edit.map.edges(item.numbers) }
                continue
            }
            if let number { gone = Gone(item: item, edit: edit, number: number, path: next.path, start: start, first: first) }
            if next.path != item.path {
                edits = try await self.edits(of: next.path, from: start, to: end).filter { $0.position > edit.position }
                index = 0
            }
            item = next
        }
        return gone.map(Outcome.gone) ?? .there(item)
    }

    /// Whether a file is again as the work left it.
    private static func isRight(_ item: Item, after file: DiffFile) -> Bool {
        switch item.kind {
        case .mode: return file.newMode == item.value
        case .content: return !file.isDeletedFile && file.newBlobOID == item.value
        case .presence: return file.isNewFile
        case .absence: return file.isDeletedFile
        case .line, .oldLine: return false
        }
    }

    /// The item after one step. Nil when the step took it away. A number means that an old line is back there.
    private func pass(_ item: Item, _ edit: Edit) async throws -> (next: Item?, number: Int?) {
        let file = edit.file
        var next = item
        switch item.kind {
        case .absence:
            return (file.isNewFile ? nil : item, nil)
        case .mode, .content, .presence:
            if file.isDeletedFile {
                guard let raw = try await renamed(item.path, by: edit.step) else { return (nil, nil) }
                next.path = raw.path
                return (item.kind == .content && raw.newOID != item.value || item.kind == .mode && raw.newMode != item.value ? nil : next, nil)
            }
            if item.kind == .mode, let modes = file.changedModes { return (modes.new == item.value ? item : nil, nil) }
            if item.kind == .content, file.hasBlobs { return (file.newBlobOID == item.value ? item : nil, nil) }
            return (item, nil)
        case .oldLine:
            var hunks = file.hunks
            if file.isDeletedFile {
                guard let raw = try await renamed(item.path, by: edit.step) else {
                    next.numbers = [0, 1]
                    return (next, nil)
                }
                hunks = try await self.hunks(of: raw.oldOID, raw.newOID)
                next.path = raw.path
            }
            next.numbers = LineMap(hunks).edges(item.numbers)
            for number in Self.numbers(of: item.line.key, .addition, between: next.numbers, in: hunks) {
                if try await !isTheirOwn(number, of: next.path, key: item.line.key, in: edit.step) { return (next, number) }
            }
            return (next, nil)
        case .line:
            let numbers = item.numbers.compactMap(edit.map.place)
            if numbers.count == item.numbers.count, !file.isBinary {
                next.numbers = numbers
                if numbers.count == 1 { return (next, nil) }
                // Something new can stand between the lines of a wrapped one.
                if let old = try await text(file.oldBlobOID), let new = try await text(file.newBlobOID),
                   let before = old.range(of: item.numbers), let after = new.range(of: numbers), old.text(before) == new.text(after) { return (next, nil) }
            }
            return (try await moved(item, by: edit), nil)
        }
    }

    /// The same file under another name.
    func renamed(_ path: String, by step: Step) async throws -> RawChange? {
        try await rawChanges(step.from, step.oid).first { $0.oldPath == path }
    }

    func text(_ oid: String) async throws -> CanonicalFile? { try await files([oid])[oid] }

    func hunks(of old: String, _ new: String) async throws -> [DiffHunk] {
        let key = "\(old) \(new)"
        if let known = patchCache[key] { return known.first?.hunks ?? [] }
        let output = try await wide.data(["diff", "-U0"] + GitReader.diffFormat + [old, new])
        let files = DiffParser.parseUnifiedDiff(output, layer: .working, worktreeID: "", approvals: [])
        patchCache[key] = files
        return files.first?.hunks ?? []
    }

    private static func numbers(of key: [UInt8], _ kind: DiffLineKind, between edges: [Int], in hunks: [DiffHunk]) -> [Int] {
        hunks.lazy.flatMap(\.lines).filter { $0.kind == kind }.compactMap { line in
            guard let number = kind == .addition ? line.newLineNumber : line.oldLineNumber, edges[0] < number, number < edges[1] else { return nil }
            return Canonical.line(line.text) == key ? number : nil
        }
    }

    /// Whether another side of a merge wrote a line with the same words itself, as part of something new.
    private func isTheirOwn(_ number: Int, of path: String, key: [UInt8], in step: Step) async throws -> Bool {
        for side in step.others {
            guard let there = LineMap(try await hunks(from: side, to: step.oid, path: path)).reversed.place(number) else { continue }
            for base in try await mergeBases(step.from, side) {
                let hunks = try await hunks(from: base, to: side, path: path)
                guard LineMap(hunks).reversed.place(there) == nil else { return false }
                // The old line in new clothes is still the old line.
                let own = hunks.first { $0.lines.contains { $0.kind == .addition && $0.newLineNumber == there } }
                if own?.lines.contains(where: { $0.kind == .deletion && Canonical.line($0.text) == key }) == true { return false }
            }
            return true
        }
        return false
    }

    // MARK: - The same line in another place

    /// A line after a step that took it from its place: further up or down, with other line breaks, or in another file.
    private func moved(_ item: Item, by edit: Edit) async throws -> Item? {
        let file = edit.file, step = edit.step
        guard let old = try await text(file.oldBlobOID) else { return nil }
        if file.isDeletedFile {
            if let raw = try await renamed(item.path, by: step) {
                let hunks = try await self.hunks(of: raw.oldOID, raw.newOID)
                let numbers = item.numbers.compactMap(LineMap(hunks).place)
                if numbers.count == item.numbers.count {
                    var next = item
                    (next.path, next.numbers) = (raw.path, numbers)
                    return next
                }
                if let new = try await text(raw.newOID), let found = try await place(item, of: old, in: new, path: raw.path, hunks: hunks, by: edit) { return found }
            }
        } else if let new = try await text(file.newBlobOID), let found = try await place(item, of: old, in: new, path: item.path, hunks: file.hunks, by: edit) {
            return found
        }
        return try await inOtherFile(item, of: old, by: edit)
    }

    /// Where a line of the old text stands among the new lines of a step.
    private func place(
        _ item: Item, of old: CanonicalFile, in new: CanonicalFile, path: String, hunks: [DiffHunk], by edit: Edit
    ) async throws -> Item? {
        guard let range = old.range(of: item.numbers) else { return nil }
        let added = Self.texts(.addition, of: hunks), step = edit.step
        for match in old.same(range, in: new) {
            let lines = Array(new.lines[match.other])
            guard lines.contains(where: { $0.isSignificant && added[$0.number] != nil }) else { continue }
            var next = item
            (next.path, next.numbers) = (path, lines.map(\.number))
            let isWrapped = match.own.count > 1 || lines.count > 1
            next.isNow(new.letters(match.other), says: new.hasLetters(item.written, in: match.other, isWrapped: isWrapped), since: edit.commit)
            guard !isWrapped else { return next }

            let number = lines[0].number, claim = "\(step.oid)\0\(path)\0\(number)"
            guard claims[claim] == nil || claims[claim] == item.id else { continue }
            // The work only changed the spacing, and the old one is back.
            if let text = added[number], text != item.line.text, item.oldTexts.contains(text) { continue }
            guard Self.isSamePlace(old, range.lowerBound, new, match.other.lowerBound) else { continue }
            // What another side of a merge has written is not this line, unless it says the same in the same place.
            var isNew = true
            for side in step.others where isNew {
                isNew = Self.texts(.addition, of: try await self.hunks(from: side, to: step.oid, path: path))[number] != nil
            }
            if !isNew {
                let key = old.key(range.lowerBound)
                guard new.count(key) >= old.count(key), Self.isImport(item.line.text) || old.heading(range.lowerBound) == new.heading(match.other.lowerBound) else { continue }
                // The other side can still have it where the work took it from.
                if item.isMoved, try await !isTheirOwn(number, of: path, key: key, in: step) { continue }
            }
            claims[claim] = item.id
            return next
        }
        return nil
    }

    private static func texts(_ kind: DiffLineKind, of hunks: [DiffHunk]) -> [Int: String] {
        var result: [Int: String] = [:]
        for line in hunks.lazy.flatMap(\.lines) where line.kind == kind {
            if let number = kind == .addition ? line.newLineNumber : line.oldLineNumber { result[number] = line.text }
        }
        return result
    }

    /// The same line in the same surroundings. Short ones and those that every program is full of need a neighbour that came along.
    static func isSamePlace(_ old: CanonicalFile, _ index: Int, _ new: CanonicalFile, _ other: Int) -> Bool {
        let own = old.neighbours(index), theirs = new.neighbours(other)
        if own.above != nil && own.above == theirs.above || own.below != nil && own.below == theirs.below { return true }
        if own.above == nil, own.below == nil { return true }
        return Canonical.isDistinctive(old.key(index)) && old.heading(index) == new.heading(other)
    }

    /// A line that a step wrote into some file.
    struct NewLine: Sendable {
        var path: String
        var number: Int
        var above: [UInt8]?
        var below: [UInt8]?
        var letters: [UInt8]
    }

    private func inOtherFile(_ item: Item, of old: CanonicalFile, by edit: Edit) async throws -> Item? {
        guard item.numbers.count == 1, let index = old.index(of: item.numbers[0]) else { return nil }
        let own = old.neighbours(index), key = old.key(index), step = edit.step
        for line in try await newLines(of: step)[key] ?? [] where line.path != item.path {
            let isBlock = own.above != nil && own.above == line.above || own.below != nil && own.below == line.below
            let claim = "\(step.oid)\0\(line.path)\0\(line.number)"
            guard isBlock || Canonical.isDistinctive(key), claims[claim] == nil || claims[claim] == item.id else { continue }
            claims[claim] = item.id
            var next = item
            (next.path, next.numbers) = (line.path, [line.number])
            next.isNow(line.letters, says: line.letters == item.written, since: edit.commit)
            return next
        }
        return nil
    }

    /// Everything that a step wrote and that none of its sides had, by its text.
    private func newLines(of step: Step) async throws -> [[UInt8]: [NewLine]] {
        let key = "\(step.oid) \(step.from)"
        if let known = newLineCache[key] { return known }
        var paths = Set(try await rawChanges(step.from, step.oid).filter { !$0.isDeleted && !$0.isSubmodule }.map(\.path))
        for side in step.others where !paths.isEmpty {
            paths.formIntersection(try await rawChanges(side, step.oid).filter { !$0.isDeleted }.map(\.path))
        }
        var result: [[UInt8]: [NewLine]] = [:]
        if !paths.isEmpty, paths.count <= 1000 {
            var texts: [String: [Int: String]] = [:]
            for file in try await git.diff(step.from, step.oid, options: ["-U0", "--no-renames"], paths: paths.sorted()) {
                texts[file.path] = Self.texts(.addition, of: file.hunks)
            }
            for side in step.others {
                var theirs: [String: [Int: String]] = [:]
                for file in try await git.diff(side, step.oid, options: ["-U0", "--no-renames"], paths: paths.sorted()) {
                    theirs[file.path] = Self.texts(.addition, of: file.hunks)
                }
                for path in Array(texts.keys) { texts[path] = texts[path]?.filter { theirs[path]?[$0.key] != nil } }
            }
            for (path, lines) in texts.sorted(by: { $0.key < $1.key }) {
                let file = CanonicalFile(lines.sorted { $0.key < $1.key }.map { (number: $0.key, text: $0.value) })
                for index in file.lines.indices where file.lines[index].isSignificant {
                    let around = file.neighbours(index)
                    result[file.key(index), default: []].append(NewLine(
                        path: path, number: file.lines[index].number, above: around.above, below: around.below, letters: file.letters(index...index)
                    ))
                }
            }
        }
        newLineCache[key] = result
        return result
    }

    // MARK: - What the other sides of a merge knew

    func mergeBases(_ first: String, _ second: String) async throws -> [String] {
        let key = "\(first) \(second)"
        if let known = baseCache[key] { return known }
        let result = try await git.run(["merge-base", "--all", first, second]).stdoutString.split(separator: "\n").prefix(5).map(String.init)
        baseCache[key] = result
        return result
    }

    /// What became of something on the other sides of a merge that does not have it. Nil when one of them never knew it.
    private func otherSide(of gone: Gone) async throws -> Outcome? {
        let step = gone.edit.step
        let members = try await route(from: gone.start, to: step.oid)?.members ?? []
        var kept: Item?, isUnknown = false
        for side in step.others {
            var outcome: Outcome?
            if members.contains(side) {
                outcome = try await follow(gone.first, from: gone.start, to: side)
            } else {
                for base in try await mergeBases(step.from, side) where outcome == nil {
                    guard let item = try await trace(gone.item, from: step.from, backTo: base) else { continue }
                    outcome = try await follow(item, from: base, to: side)
                }
                // It can have the same from somewhere else, for example as a copy of the commit.
                if outcome == nil, try await self.isThere(gone.item, in: side, seenFrom: step.from) { outcome = .there(gone.item) }
            }
            switch outcome {
            case .gone?: return outcome
            case .there(let item)?: kept = item
            case nil: isUnknown = true
            }
        }
        return isUnknown ? nil : kept.map(Outcome.there)
    }

    /// Whether another commit has the same in the same place, wherever it got it.
    private func isThere(_ item: Item, in side: String, seenFrom own: String) async throws -> Bool {
        let changes = try await rawChanges(own, side), change = changes.first { $0.path == item.path }
        if item.kind == .absence { return change == nil }
        guard change?.isDeleted != true else { return false }
        if change == nil, let other = changes.first(where: { $0.oldPath == item.path }) {
            // The file has another name there. Its lines can still be in their place.
            guard item.kind == .line else { return false }
            guard other.oldOID != other.newOID else { return true }
            let hunks = try await hunks(of: other.oldOID, other.newOID), map = LineMap(hunks)
            return !hunks.isEmpty && item.numbers.allSatisfy { map.place($0) != nil }
        }
        switch item.kind {
        case .oldLine, .absence: return false
        case .presence: return true
        case .mode: return change.map { $0.newMode == item.value } ?? true
        case .content: return change.map { $0.newOID == item.value } ?? true
        case .line:
            guard let change, change.oldOID != change.newOID else { return true }
            // Two different files without a line that differs: one of them is no text, and has no lines either.
            let hunks = try await hunks(from: own, to: side, path: item.path)
            guard !hunks.isEmpty else { return false }
            let map = LineMap(hunks)
            return item.numbers.allSatisfy { map.place($0) != nil }
        }
    }

    /// The same thing in an older commit, when it was there already.
    private func trace(_ item: Item, from newer: String, backTo older: String) async throws -> Item? {
        let changes = try await rawChanges(older, newer)
        if item.kind == .absence { return changes.contains { $0.path == item.path && $0.isDeleted || $0.oldPath == item.path } ? nil : item }
        guard let change = changes.first(where: { $0.path == item.path && !$0.isDeleted }) else { return item }
        guard !change.isAdded else { return nil }
        var result = item
        result.path = change.oldPath ?? change.path
        switch item.kind {
        case .absence: return nil
        case .presence: return result
        case .mode: return change.oldMode == item.value ? result : nil
        case .content: return change.oldOID == item.value ? result : nil
        case .oldLine:
            let map = LineMap(change.oldOID == change.newOID ? [] : try await hunks(of: change.oldOID, change.newOID)).reversed
            result.numbers = map.edges(item.numbers)
            let isOldThere = try await text(change.oldOID)?.numbers(of: item.line.key).contains { result.numbers[0] < $0 && $0 < result.numbers[1] }
            return isOldThere == true ? nil : result
        case .line:
            guard change.oldOID != change.newOID else { return result }
            let hunks = try await self.hunks(of: change.oldOID, change.newOID)
            guard !hunks.isEmpty else { return nil }
            let numbers = item.numbers.compactMap(LineMap(hunks).reversed.place)
            if numbers.count == item.numbers.count {
                result.numbers = numbers
                return result
            }
            // It can have had other line breaks, or another place, but not the one that the work took it from.
            guard !item.isMoved, let new = try await text(change.newOID), let old = try await text(change.oldOID), let range = new.range(of: item.numbers) else { return nil }
            let taken = Self.texts(.deletion, of: hunks)
            for match in new.same(range, in: old) {
                let lines = Array(old.lines[match.other])
                guard lines.contains(where: { $0.isSignificant && taken[$0.number] != nil }) else { continue }
                if match.own.count == 1, lines.count == 1 {
                    // A spacing edit belongs to both sides only if both wrote that spelling.
                    if !item.oldTexts.isEmpty, taken[lines[0].number] != item.line.text { continue }
                    guard Self.isSamePlace(new, range.lowerBound, old, match.other.lowerBound) else { continue }
                }
                result.numbers = lines.map(\.number)
                return result
            }
            return nil
        }
    }

    // MARK: - Why it is gone

    typealias Reason = (ids: Set<String>, verdict: Verdict)

    /// One answer for everything that went away in the same way.
    func reasons(for gone: [Gone], lost: Lost, segment: Segment, depth: Int = 0) async throws -> [Reason] {
        var result: [Reason] = []
        var groups: [[Gone]] = []
        for item in gone {
            func isSame(_ other: Gone) -> Bool {
                other.edit.step.oid == item.edit.step.oid && other.edit.step.from == item.edit.step.from && other.path == item.path && other.item.kind == item.item.kind
            }
            if let index = groups.firstIndex(where: { isSame($0[0]) }) { groups[index].append(item) } else { groups.append([item]) }
        }
        for group in groups {
            let edit = group[0].edit
            guard !edit.step.others.isEmpty else {
                result.append((Set(group.map(\.item.id)), try await explain(group, lost: lost, segment: segment)))
                continue
            }
            var unknown: [Gone] = [], earlier: [Gone] = [], known: [Gone] = []
            for item in group {
                let other: Outcome? = if depth < 20 { try await otherSide(of: item) } else { nil }
                switch other {
                case .gone(let before)?: earlier.append(before)
                case .there?: known.append(item)
                case nil: unknown.append(item)
                }
            }
            if !earlier.isEmpty { result += try await reasons(for: earlier, lost: lost, segment: segment, depth: depth + 1) }
            if !known.isEmpty {
                let verdict = Verdict(
                    status: .changedLater, reason: "Merge \(edit.commit.title) \(known[0].item.kind == .oldLine ? "wrote these lines again" : "changed this"). Both sides had it.",
                    commit: edit.commit
                )
                result.append((Set(known.map(\.item.id)), verdict))
            }
            if !unknown.isEmpty { result += try await dropped(unknown, by: edit, lost: lost, segment: segment) }
        }
        return result
    }

    /// An ordinary commit did it. Whoever made it had the finished work in front of them.
    private func explain(_ gone: [Gone], lost: Lost, segment: Segment) async throws -> Verdict {
        let edit = gone[0].edit, commit = edit.commit, item = gone[0].item
        var part = lost
        part.novel = []
        switch item.kind {
        case .line:
            guard !edit.file.isBinary else {
                return Verdict(status: .unclear, reason: "Commit \(commit.title) made this file too large to compare, or no text.", commit: commit)
            }
            // The lines as they were then. The numbers stay those of the work.
            let texts = Self.texts(.deletion, of: edit.file.hunks)
            part.lines = gone.map { entry in
                guard entry.item.numbers.count == 1, let text = texts[entry.item.numbers[0]] else { return entry.item.line }
                return ChangeGroup.Line(number: entry.item.line.number, text: text, key: Canonical.line(text), isSignificant: true)
            }
            part.isDeletion = false
            return try await explainEdit(commit, edit.file, lost: part, segment: segment)
        case .oldLine:
            part.lines = gone.map(\.item.line)
            part.isDeletion = true
            return try await explainReturn(commit, edit.file, lost: part)
        case .mode, .content, .presence, .absence:
            if Self.announcesRemoval(commit) {
                return Verdict(status: .changedLater, reason: "Commit \(commit.title) took it back.", commit: commit, isAnnounced: true)
            }
            if item.kind == .mode { return Verdict(status: .changedLater, reason: "Commit \(commit.title) changed the permissions again.", commit: commit) }
            if item.kind == .absence { return Verdict(status: .unclear, reason: "Commit \(commit.title) added this file again.", commit: commit, isKnown: true) }
            guard !edit.file.isDeletedFile, item.kind == .content else {
                return Verdict(status: .changedLater, reason: "Commit \(commit.title) deleted this file.", commit: commit)
            }
            if let branch = try await staleBranch(with: edit.file.newBlobOID, at: item.path, since: commit, segment: segment) {
                return Verdict(status: .missing, reason: "Commit \(commit.title) took this file from \(branch), which never had this version.", commit: commit, isOldCopy: true)
            }
            let before = try await edits(of: item.path, from: gone[0].start, to: edit.step.oid).map(\.file.oldBlobOID)
            if Set(before + [lost.change.oldOID]).subtracting([item.value]).contains(edit.file.newBlobOID) {
                // The exact old bytes are back.
                let others = try await rawChanges(edit.step.from, commit.oid).count > 1
                return Verdict(
                    status: others ? .missing : .unclear, reason: "Commit \(commit.title) put the exact old version back\(others ? " while changing other files" : "").",
                    commit: commit, isOldCopy: others, isKnown: true
                )
            }
            return Verdict(status: .changedLater, reason: "Commit \(commit.title) replaced this file.", commit: commit)
        }
    }

    /// A merge did it, and one of its other sides never knew of it.
    private func dropped(_ gone: [Gone], by edit: Edit, lost: Lost, segment: Segment) async throws -> [Reason] {
        let merge = edit.commit, item = gone[0].item, ids = Set(gone.map(\.item.id))
        let isLanding = if case .merged(let landing) = segment.relation { landing.oid == merge.oid } else { false }
        func missing(_ early: String, _ later: String) -> Verdict {
            isLanding ? Verdict(reason: early, commit: merge) : Verdict(status: .missing, reason: "Merge \(merge.title) \(later)", commit: merge)
        }
        switch item.kind {
        case .mode: return [(ids, missing("\(targetName) has other permissions there.", "put the old permissions back."))]
        case .absence: return [(ids, missing("\(targetName) still has the file.", "brought back a file that this change had deleted."))]
        case .presence: return [(ids, missing("", "dropped this file. The merged branch never had it."))]
        case .content: return [(ids, missing("\(targetName) has another version.", "replaced it with a version that was made without it."))]
        case .oldLine:
            var result: [Reason] = []
            for entry in gone {
                // Lines that no side had were written by hand, and an import comes back because something needs it.
                var isTheirs = false
                for side in edit.step.others where !isTheirs {
                    isTheirs = LineMap(try await hunks(from: side, to: edit.step.oid, path: entry.path)).reversed.place(entry.number ?? 0) != nil
                }
                let verdict = isTheirs && !Self.isImport(entry.item.line.text)
                    ? missing("\(targetName) still has the lines that this change removed.", "brought back lines that this change had removed.")
                    : Verdict(status: .changedLater, reason: "Merge \(merge.title) added these lines again.", commit: merge)
                if let index = result.firstIndex(where: { $0.verdict.status == verdict.status }) {
                    result[index].ids.insert(entry.item.id)
                } else {
                    result.append(([entry.item.id], verdict))
                }
            }
            return result
        case .line:
            if edit.file.isBinary {
                // There are no lines to compare in what stands there now. It is the file of another side, or nobody can tell.
                for side in edit.step.others where try await !rawChanges(side, edit.step.oid).contains(where: { $0.path == edit.file.path }) {
                    return [(ids, missing("\(targetName) has another version.", "replaced it with a version that was made without it."))]
                }
                return [(ids, Verdict(status: .unclear, reason: "Merge \(merge.title) made this file too large to compare, or no text.", commit: merge))]
            }
            var hunks = edit.file.hunks, path = edit.file.path
            if edit.file.isDeletedFile, let raw = try await renamed(path, by: edit.step) { (hunks, path) = (try await self.hunks(of: raw.oldOID, raw.newOID), raw.path) }
            if lost.group.isLayout {
                // Only the line breaks were new, and the other side changed the statement itself. The exact old text is another matter.
                let here = Set(hunks.filter { hunk in gone.contains { LineMap([hunk]).place($0.item.numbers[0]) == nil } }.flatMap { Self.texts(.addition, of: [$0]).values })
                if !here.isEmpty, lost.group.removed.contains(where: { $0.isSignificant && !here.contains($0.text) }) {
                    return [(ids, Verdict(status: .changedLater, reason: "Merge \(merge.title) changed the statement that got new line breaks here.", commit: merge))]
                }
            }
            let lines = gone.map { (line: $0.item.line, at: $0.item.numbers[0]) }
            let decision = try await decision(of: merge, own: edit.step.from, lines, hunks: hunks, path: path, oldPath: edit.file.path)
            func named(_ wanted: (Int) -> Bool) -> Set<String> { Set(gone.filter { wanted($0.item.line.number) }.map(\.item.id)) }
            var result: [Reason] = []
            if !decision.dropped.isEmpty {
                let isEmpty = !hunks.contains { $0.lines.contains { $0.kind == .addition && Canonical.isSignificant(Canonical.line($0.text)) } }
                result.append((
                    named(decision.dropped.contains), missing("", "dropped these lines\(isEmpty ? "" : " and kept the text from the other side"). The merged branch never had them.")
                ))
            }
            if !decision.doubtful.isEmpty {
                result.append((
                    named(decision.doubtful.contains),
                    Verdict(status: .unclear, reason: "Merge \(merge.title) resolved a conflict here with text that neither side had.", commit: merge)
                ))
            }
            let rest = named { !decision.dropped.contains($0) && !decision.doubtful.contains($0) }
            if !rest.isEmpty {
                result.append((rest, Verdict(status: .changedLater, reason: "Merge \(merge.title) wrote both versions into one here.", commit: merge)))
            }
            return result
        }
    }

    // MARK: - All changes of a stretch of work

    private enum Standing {
        /// Where it stands when its way to the target begins, and in which commit.
        case at(Item, String)
        /// The work changed it again itself, and what it made of it is looked at there.
        case changedAgain
        /// The target did not have it when the folder took the target in, so it did not get there at that time.
        case notHeld
    }

    private func standing(of item: Item, in segment: Segment) async throws -> Standing {
        var kept: Item?
        if let last = segment.last {
            switch try await follow(item, from: segment.tip, to: last) {
            case .there(var item):
                (item.written, item.altered) = (item.letters, nil)
                if segment.start == last { return .at(item, last) }
                kept = item
            case .gone(let gone):
                // The folder can also have taken in that somebody else had dropped it.
                if try await isOwnDoing(gone, of: segment) { return .changedAgain }
                if try await isThere(item, in: last, seenFrom: segment.tip) { return .changedAgain }
            }
        }
        guard let held = segment.heldBy else { return .at(item, segment.tip) }
        guard let before = try await trace(item, from: segment.tip, backTo: held) else { return .notHeld }
        if let kept, let last = segment.last, try await areTwo(before, kept, held: held, last: last) { return .notHeld }
        return .at(before, held)
    }

    /// Whether the target wrote the same words in another place, and the folder kept both: then its own line got there with the folder.
    private func areTwo(_ theirs: Item, _ own: Item, held: String, last: String) async throws -> Bool {
        guard own.kind == .line, theirs.path == own.path else { return false }
        let map = LineMap(try await hunks(from: held, to: last, path: own.path))
        let places = theirs.numbers.compactMap(map.place)
        return places.count == theirs.numbers.count && Set(places).isDisjoint(with: own.numbers)
    }

    /// Whether the work itself took something out later. A merge only carries on what one of its sides had done before.
    private func isOwnDoing(_ gone: Gone, of segment: Segment) async throws -> Bool {
        var gone = gone
        for _ in 0..<20 {
            guard !gone.edit.step.others.isEmpty, case .gone(let before)? = try await otherSide(of: gone) else { break }
            gone = before
        }
        return segment.later.contains(gone.edit.step.oid)
    }

    /// The same for what is not about lines.
    private func whole(_ kind: LandedChangeKind, _ item: Item, _ change: RawChange, of segment: Segment) async throws -> [Pending] {
        var item = item
        item.id = "\(kind.rawValue)\0\(change.path)"
        guard case .at(let now, let place) = try await standing(of: item, in: segment) else { return [] }
        if segment.heldBy != nil { heldPaths.insert(change.path) }
        guard case .gone(let gone) = try await follow(now, from: place, to: target.oid) else { return [Self.found(change)] }
        var lost = Lost(change: change, targetPath: targetTree[change.path] == nil ? nil : change.path, wholeFile: kind)
        return try await reasons(for: [gone], lost: lost, segment: segment).map { reason in
            lost.verdict = reason.verdict
            return Self.whole(kind, change, lost)
        }
    }

    /// What became of work that the target contains. Everything is followed from the commit where the work ended.
    func follow(_ changes: [RawChange], of segment: Segment, base: String) async throws -> [Pending] {
        let start = segment.start
        var pending: [Pending] = [], texts: [RawChange] = []
        var uncounted: [String: LineCount] = [:]

        for change in changes {
            let entry = targetTree[change.path]
            let content = Item(kind: .content, path: change.path, value: change.newOID)
            if change.isDeleted {
                if entry == nil, let other = try await otherName(of: change, base: base, start: start) {
                    var lost = Lost(change: change, wholeFile: .deletedFile)
                    lost.verdict = other
                    pending.append(Self.whole(.deletedFile, change, lost))
                } else {
                    pending += try await whole(change.isSubmodule ? .submodule : .deletedFile, Item(kind: .absence, path: change.path), change, of: segment)
                }
                continue
            }
            if change.isSubmodule { pending += try await whole(.submodule, content, change, of: segment); continue }
            let isSame = change.newOID == change.oldOID
            if change.oldMode != change.newMode, isSame || entry != nil && entry?.mode != change.newMode {
                pending += try await whole(.mode, Item(kind: .mode, path: change.path, value: change.newMode), change, of: segment)
            }
            // When both sides renamed the file, absence of the old name
            // alone does not mean the target took this copy's name.
            if let old = change.oldPath, let held = segment.heldBy,
               try await !rawChanges(base, held).contains(where: { $0.oldPath == old && $0.path == change.path }) {
                if !isSame { texts.append(change) }
                continue
            }
            if let old = change.oldPath, targetTree[old] != nil {
                pending += try await whole(.rename, Item(kind: .absence, path: old), change, of: segment)
            }
            if entry?.oid == change.newOID, start == segment.tip { pending.append(Self.found(change)); continue }
            if isSame {
                let presence = Item(kind: .presence, path: change.path)
                if entry == nil {
                    pending += try await whole(change.isRenamed ? .rename : .mode, presence, change, of: segment)
                } else if segment.heldBy != nil, case .at = try await standing(of: presence, in: segment) {
                    heldPaths.insert(change.path)
                }
                continue
            }
            // A file that became a link, or the other way round, cannot be compared by lines.
            if !change.isAdded, change.oldMode.prefix(3) != change.newMode.prefix(3) { pending += try await whole(.binary, content, change, of: segment); continue }
            texts.append(change)
        }

        struct Placed {
            var item: Item
            /// The commit in which it stands there.
            var place: String
            var isOpen = true
        }
        struct Block {
            var change: RawChange
            var hunk: DiffHunk
            var groups: [(group: ChangeGroup, items: [Placed])] = []
        }
        var blocks: [Block] = []
        let patches = try await patches(base: base, tip: segment.tip, for: texts)
        for change in texts {
            guard let patch = patches[change.path] else { continue }
            if patch.isBinary { pending += try await whole(.binary, Item(kind: .content, path: change.path, value: change.newOID), change, of: segment); continue }
            if change.isAdded, !patch.hunks.contains(where: { $0.lines.contains { $0.kind == .addition && Canonical.isSignificant(Canonical.line($0.text)) } }) {
                pending += try await whole(.newFile, Item(kind: .presence, path: change.path), change, of: segment)
                continue
            }
            let taken = Set(patch.hunks.lazy.flatMap(\.lines).filter { $0.kind == .deletion }.map { Canonical.line($0.text) })
            for hunk in patch.hunks {
                var block = Block(change: change, hunk: hunk)
                for group in ChangeGroup.split(hunk) {
                    var items: [Placed] = []
                    var missed = LineCount(), changedAgain = 0
                    let added = Set(group.added.map(\.key))
                    for line in group.added where line.isSignificant {
                        let old = Set(group.removed.filter { $0.key == line.key }.map(\.text))
                        let letters = Canonical.letters(line.text.utf8)
                        let item = Item(
                            kind: .line, path: change.path, line: line, isMoved: old.isEmpty && taken.contains(line.key), oldTexts: old,
                            numbers: [line.number], id: "+\(change.path)\0\(line.number)",
                            written: letters, letters: letters
                        )
                        switch try await standing(of: item, in: segment) {
                        case .at(let item, let place): items.append(Placed(item: item, place: place))
                        case .changedAgain: changedAgain += 1
                        case .notHeld: missed.added += 1
                        }
                    }
                    for line in group.removed where line.isSignificant && !added.contains(line.key) {
                        let edges = [group.position - 1, group.position + group.added.count]
                        let item = Item(kind: .oldLine, path: change.path, line: line, numbers: edges, id: "-\(change.path)\0\(line.number)")
                        switch try await standing(of: item, in: segment) {
                        case .at(let item, let place): items.append(Placed(item: item, place: place))
                        case .changedAgain: break
                        case .notHeld: missed.removed += 1
                        }
                    }
                    if items.isEmpty, changedAgain == 0, missed != LineCount() {
                        // Blank lines and lone brackets go with their block.
                        missed = LineCount(added: group.added.count, removed: group.removed.count)
                    }
                    uncounted[change.path, default: LineCount()] += missed
                    // In overlapping ranges a moved addition can be counted twice,
                    // but it cannot cancel a deletion from a different group.
                    let removedAgain = segment.heldBy == nil ? changedAgain : min(changedAgain, group.removed.count - missed.removed)
                    uncounted[change.path]! += LineCount(added: changedAgain, removed: removedAgain)
                    if segment.heldBy != nil, !items.isEmpty { heldPaths.insert(change.path) }
                    block.groups.append((group, items))
                }
                blocks.append(block)
            }
        }

        // Most lines are where they were. Only the others have to be followed.
        let paths = Set(blocks.flatMap { $0.groups.flatMap { $0.items.map(\.item.path) } + [$0.change.path] })
        let now = try await alignments(from: start, paths: paths), renamed = try await renamedAlignments(from: start, paths: paths.filter { now[$0] == nil })
        func isOpen(_ item: Item) -> Bool {
            guard let place = now[item.path] ?? renamed[item.path] else { return true }
            return item.kind == .line ? item.numbers.contains(where: place.lost.contains) || place.isWhole : place.isWhole || place.adds(item.line.key)
        }
        for index in blocks.indices {
            for part in blocks[index].groups.indices {
                for number in blocks[index].groups[part].items.indices {
                    let placed = blocks[index].groups[part].items[number]
                    let isOpen = placed.place == start ? isOpen(placed.item) : try await !isThere(placed.item, in: target.oid, seenFrom: placed.place)
                    blocks[index].groups[part].items[number].isOpen = isOpen
                }
            }
        }
        followed = Set(blocks.flatMap { $0.groups.flatMap { $0.items.filter(\.isOpen).map(\.item.path) } })
        var orders: [(path: String, order: Reordering)] = []
        for (path, order) in try await reorderings(in: texts, patches) {
            if let blob = targetTree[path], let there = try await text(blob.oid), order.isThere(in: there) { continue }
            // The target can acquire the move later, when the copy lands.
            // Only follow it twice if it was already there at take-in.
            if let held = segment.heldBy {
                guard let before = try await file(path, in: held), order.isThere(in: before) else { continue }
            }
            orders.append((path, order))
        }
        followed.formUnion(orders.map(\.path))
        var undone: [String: [(order: Reordering, verdict: Verdict)]] = [:]
        for (path, order) in orders {
            if let verdict = try await self.undone(order, at: path, from: start, to: target.oid, segment: segment) { undone[path, default: []].append((order, verdict)) }
        }
        var found: [[Lost]] = []
        for block in blocks {
            try git.checkTime()
            var lost: [Lost] = []
            for (group, items) in block.groups {
                var part = Lost(change: block.change, targetPath: targetTree[block.change.path] == nil ? nil : block.change.path, group: group)
                if start == segment.tip, group.isSilent, let place = now[block.change.path], place.isUntouched(by: group) {
                    let isLeftOut = try await isLeftOut(group, of: block.change.path, segment: segment, now: place)
                    if !isLeftOut, let merge = try await mergeThatUndid(group, of: block.change.path, segment: segment) {
                        part.verdict = Verdict(status: .missing, reason: "Merge \(merge.title) put the old text back there.", commit: merge)
                    }
                    if isLeftOut || part.verdict != nil {
                        (part.isDeletion, part.isLeftOut) = (group.added.isEmpty, true)
                        part.lines = part.isDeletion ? group.removed : group.added
                        lost.append(part)
                        continue
                    }
                }
                let back = (undone[block.change.path] ?? []).filter { $0.order.covers(group) }
                for (order, verdict) in back {
                    part.lines = group.added.filter { line in order.lines.contains { $0.number == line.number } }
                    (part.isDeletion, part.verdict) = (false, verdict)
                    if !part.lines.isEmpty { lost.append(part) }
                }
                var gone: [Gone] = [], altered: [Item] = []
                for placed in items where placed.isOpen {
                    let item = placed.item
                    if back.contains(where: { $0.order.lines.contains { item.kind == .line ? $0.number == item.line.number : $0.key == item.line.key } }) { continue }
                    switch try await follow(item, from: placed.place, to: target.oid) {
                    case .gone(let entry):
                        if segment.last == nil, !segment.later.isEmpty, try await isOwnDoing(entry, of: segment) {
                            if item.kind == .line { uncounted[block.change.path, default: LineCount()] += LineCount(added: 1, removed: 1) }
                        } else {
                            gone.append(entry)
                        }
                    case .there(let now): if now.altered != nil { altered.append(now) }
                    }
                }
                var reasons = gone.isEmpty ? [] : try await reasons(for: gone, lost: part, segment: segment)
                for (_, items) in Dictionary(grouping: altered, by: { $0.altered!.oid }).sorted(by: { $0.key < $1.key }) {
                    let commit = items[0].altered!, who = commit.isMerge ? "Merge" : "Commit"
                    reasons.append((
                        Set(items.map(\.id)), Verdict(status: .changedLater, reason: "\(who) \(commit.title) wrote these lines with other punctuation.", commit: commit)
                    ))
                }
                for reason in reasons {
                    let wanted = (gone.map(\.item) + altered).filter { reason.ids.contains($0.id) }
                    for isDeletion in [false, true] {
                        part.lines = wanted.filter { ($0.kind == .oldLine) == isDeletion }.map(\.line)
                        (part.isDeletion, part.verdict) = (isDeletion, reason.verdict)
                        if !part.lines.isEmpty { lost.append(part) }
                    }
                }
            }
            found.append(lost)
        }
        // A line that was moved and stands where it was before is one line that is missing, not two.
        var missing: [String: Set<[UInt8]>] = [:]
        for (block, lost) in zip(blocks, found) {
            for part in lost where !part.isDeletion && !part.isLeftOut { missing[block.change.path, default: []].formUnion(part.lines.map(\.key)) }
        }
        for (block, lost) in zip(blocks, found) {
            let once = lost.map { part in
                var part = part
                if part.isDeletion, !part.isLeftOut { part.lines.removeAll { missing[block.change.path]?.contains($0.key) == true } }
                return part
            }
            pending.append(Self.pending(block.change, block.hunk, once.filter { !$0.lines.isEmpty }))
        }
        self.uncounted[segment.tip] = uncounted
        return pending
    }

    /// A later merge that has the exact old text again where only blank lines or lone brackets had changed. What an ordinary
    /// commit does to these is not worth a word.
    private func mergeThatUndid(_ group: ChangeGroup, of path: String, segment: Segment) async throws -> HistoryCommit? {
        for edit in try await edits(of: path, from: segment.tip, to: target.oid) {
            guard Alignment(try await hunks(from: segment.tip, to: edit.step.oid, path: path)).isUntouched(by: group) else { continue }
            let members = try await route(from: segment.tip, to: edit.step.oid)?.members ?? []
            return edit.step.others.isEmpty || edit.step.others.contains(where: members.contains) ? nil : edit.commit
        }
        return nil
    }

    /// How the end of the work lines up with the target now. Files that the target does not have are left out.
    private func alignments(from start: String, paths: Set<String>) async throws -> [String: Alignment] {
        let there = paths.filter { targetTree[$0] != nil }.sorted()
        guard !there.isEmpty else { return [:] }
        var result = Dictionary(uniqueKeysWithValues: there.map { ($0, Alignment([])) })
        // A file that became a link is there twice, once as deleted.
        for file in try await wide.diff(start, target.oid, options: ["-U0", "--no-renames"], paths: there) {
            result[file.path] = file.isBinary || file.isDeletedFile || file.isNewFile ? .noFile : Alignment(file.hunks)
        }
        return result
    }

    /// The same for files that have another name in the target.
    private func renamedAlignments(from start: String, paths: Set<String>) async throws -> [String: Alignment] {
        guard !paths.isEmpty else { return [:] }
        var result: [String: Alignment] = [:]
        for change in try await rawChanges(start, target.oid) {
            guard let old = change.oldPath, paths.contains(old) else { continue }
            let hunks = change.oldOID == change.newOID ? [] : try await hunks(of: change.oldOID, change.newOID)
            result[old] = hunks.isEmpty && change.oldOID != change.newOID ? .noFile : Alignment(hunks)
        }
        return result
    }

    /// A merge can keep a file that the work deleted under the name that the other side gave it.
    private func otherName(of change: RawChange, base: String, start: String) async throws -> Verdict? {
        guard let other = try await rawChanges(base, target.oid).first(where: { $0.oldPath == change.path })?.path,
              try await cachedLine(["rev-parse", "--verify", "-q", "\(start):\(other)"]) == nil else { return nil }
        var end = target.oid
        for _ in 0..<20 {
            guard let edit = try await edits(of: other, from: start, to: end).first(where: { $0.file.isNewFile }) else { return nil }
            let members = try await route(from: start, to: edit.step.oid)?.members ?? []
            var inner: String?
            for side in edit.step.others where try await cachedLine(["rev-parse", "--verify", "-q", "\(side):\(other)"]) != nil {
                if members.contains(side) { inner = side; break }
                for base in try await mergeBases(edit.step.from, side) where try await rawChanges(base, side).contains(where: { $0.oldPath == change.path && $0.path == other }) {
                    return Verdict(status: .missing, reason: "Merge \(edit.commit.title) kept this file as \(other).", commit: edit.commit)
                }
            }
            guard let inner else { return nil }
            end = inner
        }
        return nil
    }

    // MARK: - Files from another branch

    /// A branch that wrote exactly this version of a file and never had the finished work.
    func staleBranch(with blob: String, at path: String, since commit: HistoryCommit, segment: Segment) async throws -> String? {
        guard blob.contains(where: { $0 != "0" }), !path.contains("\n"), let parent = commit.parents.first else { return nil }
        if branchBlobs[path] == nil {
            if branches == nil {
                branches = try await git.lines(["for-each-ref", "--format=%(objectname) %(refname:short)", "refs/heads", "refs/remotes"]).compactMap { line in
                    let fields = line.split(separator: " ", maxSplits: 1).map(String.init)
                    return fields.count == 2 ? (fields[0], fields[1]) : nil
                }
            }
            var found: [String: [Int]] = [:]
            let names = (branches ?? []).map { "\($0.tip):\(path)" }
            if !names.isEmpty {
                let output = try await git.data(["cat-file", "--batch-check=%(objectname)"], stdin: Data((names.joined(separator: "\n") + "\n").utf8))
                for (index, line) in String(decoding: output, as: UTF8.self).split(separator: "\n").enumerated() where !line.hasSuffix(" missing") {
                    found[String(line), default: []].append(index)
                }
            }
            branchBlobs[path] = found
        }
        for index in branchBlobs[path]?[blob] ?? [] {
            guard let branch = branches?[index] else { continue }
            var isStale = true
            for known in [segment.tip, commit.oid] where isStale { isStale = try await !git.run(["merge-base", "--is-ancestor", known, branch.tip]).succeeded }
            guard isStale, let base = try await mergeBase(branch.tip, parent) else { continue }
            if try await cachedLine(["rev-parse", "--verify", "-q", "\(base):\(path)"]) != blob { return branch.name }
        }
        return nil
    }
}

private extension LandedRun.Item {
    /// The line after somebody wrote it again.
    mutating func isNow(_ letters: [UInt8], says isSame: Bool, since commit: HistoryCommit) {
        self.letters = isSame ? written : letters
        altered = isSame ? nil : commit
    }
}

/// Where lines are after a change.
struct LineMap: Sendable {
    private var hunks: [(old: Int, oldCount: Int, new: Int, newCount: Int)]

    init(_ hunks: [DiffHunk]) {
        // Where one side has no lines, Git names the one before.
        self.hunks = hunks.map {
            ($0.oldCount == 0 ? $0.oldStart + 1 : $0.oldStart, $0.oldCount, $0.newCount == 0 ? $0.newStart + 1 : $0.newStart, $0.newCount)
        }
    }

    /// The way back.
    var reversed: LineMap {
        var result = self
        result.hunks = hunks.map { ($0.new, $0.newCount, $0.old, $0.oldCount) }
        return result
    }

    /// Nil when the line was taken out or changed.
    func place(_ number: Int) -> Int? {
        var shift = 0
        for hunk in hunks {
            if number < hunk.old { break }
            if number < hunk.old + hunk.oldCount { return nil }
            shift += hunk.newCount - hunk.oldCount
        }
        return number + shift
    }

    init(_ groups: [ChangeGroup]) {
        var shift = 0
        hunks = []
        for group in groups {
            hunks.append((group.position - shift, group.removed.count, group.position, group.added.count))
            shift += group.added.count - group.removed.count
        }
    }

    /// The same two lines, or the nearest ones above the first and below the second that are still there.
    func edges(_ numbers: [Int]) -> [Int] {
        numbers.enumerated().map { index, number in
            var shift = 0
            for hunk in hunks {
                if number < hunk.old { break }
                if number < hunk.old + hunk.oldCount { return index == 0 ? hunk.new - 1 : hunk.new + hunk.newCount }
                shift += hunk.newCount - hunk.oldCount
            }
            return number + shift
        }
    }
}
