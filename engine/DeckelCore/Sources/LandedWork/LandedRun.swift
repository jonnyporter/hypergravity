import DeckelModel
import Foundation
import GitWorkspace

/// Everything one check knows about the repository, and the comparison itself.
///
/// The comparison has two steps. First: is the text in the target now? If it is not: did it ever arrive
/// there, and which commit took it away? Only the second step needs history, so most work is settled by the first.
actor LandedRun {
    let git: GitReader
    /// The same, for files that others may have made large.
    let wide: GitReader
    let target: HistoryCommit
    let targetName: String
    let emptyTree: String
    let targetTree: [String: TreeEntry]
    private let targetPathsByOID: [String: [String]]

    /// Other work that could have replaced something, for example by a file copied from another branch.
    struct Rival: Sendable {
        var name: String
        var base: String
        var tip: String
    }
    var rivals: [Rival] = []
    /// Commits that only reflogs remember, by who wrote them and when.
    var formerCommits: [String: [HistoryCommit]] = [:]
    /// Current states of all live worktrees and branches.
    var liveTips: [String] = []

    private var fileCache: [String: CanonicalFile] = [:]
    private var rawCache: [String: [RawChange]] = [:]
    private var historyCache: [String: [HistoryCommit]] = [:]
    private var lineCache: [String: String?] = [:]
    var patchCache: [String: [DiffFile]] = [:]
    private var nameCache: [String: [String]] = [:]
    /// Lines of the target's files, for finding text that moved to another file.
    private var indexedPaths: [String] = []
    private var indexedSet: Set<String> = []
    private var lineIndex: [UInt64: [Int32]] = [:]
    private var indexedBytes = 0
    private var indexing: Task<Void, any Error>?
    private(set) var couldNotSearchEverything = false

    // What is known about the way of finished work through the history. See LandedPath.swift.
    var previousTarget: [String: String]?
    var routes: [String: Route?] = [:]
    var editCache: [String: [String: [Edit]]] = [:]
    var baseCache: [String: [String]] = [:]
    var newLineCache: [String: [[UInt8]: [NewLine]]] = [:]
    /// Which line of the work has taken which new line, so that two never share one.
    var claims: [String: String] = [:]
    /// All files that are looked at, to read them in one go.
    var followed: Set<String> = []
    /// Lines that were counted for a stretch and are no part of it, by its tip and by file: the work replaced them itself
    /// before it ended, or the target did not have them yet.
    var uncounted: [String: [String: LineCount]] = [:]
    /// The files of which the target had something without a merge that names the work.
    var heldPaths: Set<String> = []
    var branches: [(tip: String, name: String)]?
    var branchBlobs: [String: [String: [Int]]] = [:]

    static let maxTextBytes = 2 * 1024 * 1024
    static let maxIndexedBytes = 96 * 1024 * 1024
    static let maxFilesPerSegment = 4000
    static let shownLines = 200

    init(git: GitReader, target: HistoryCommit, targetName: String, emptyTree: String, tree: [String: TreeEntry]) {
        var git = git
        git.attributeSource = emptyTree
        self.git = git
        var wide = git
        wide.largestText = 16
        self.wide = wide
        self.target = target
        self.targetName = targetName
        self.emptyTree = emptyTree
        self.targetTree = tree
        var byOID: [String: [String]] = [:]
        for (path, entry) in tree { byOID[entry.oid, default: []].append(path) }
        targetPathsByOID = byOID
    }

    func setSurroundings(rivals: [Rival], former: [HistoryCommit], liveTips: [String]) {
        self.rivals = rivals
        self.liveTips = liveTips
        for commit in former { formerCommits[commit.identity, default: []].append(commit) }
    }

    // MARK: - Reading, with caches

    /// All empty files are alike, so one that is gone and a new one somewhere else are never the same file under another name.
    func rawChanges(_ old: String, _ new: String) async throws -> [RawChange] {
        let key = "\(old) \(new)"
        if let known = rawCache[key] { return known }
        let result = RawChange.parse(try await git.data(["diff-tree", "-r", "--raw", "-M", "--no-rename-empty", "-z", old, new]))
        rawCache[key] = result
        return result
    }

    func files(_ oids: [String]) async throws -> [String: CanonicalFile] {
        let wanted = Set(oids.filter { !$0.allSatisfy { $0 == "0" } })
        let unknown = wanted.filter { fileCache[$0] == nil }
        for (oid, data) in try await git.contents(Array(unknown)) { fileCache[oid] = CanonicalFile(data) }
        return Dictionary(uniqueKeysWithValues: wanted.compactMap { oid in fileCache[oid].map { (oid, $0) } })
    }

    /// The file as it was in a commit or tree, nil when it did not exist.
    func file(_ path: String, in tree: String) async throws -> CanonicalFile? {
        guard let oid = try await cachedLine(["rev-parse", "--verify", "-q", "\(tree):\(path)"]) else { return nil }
        return try await files([oid])[oid]
    }

    func cachedLine(_ arguments: [String]) async throws -> String? {
        let key = arguments.joined(separator: "\0")
        if let known = lineCache[key] { return known }
        let result = try await git.line(arguments)
        lineCache[key] = .some(result)
        return result
    }

    func mergeBase(_ first: String, _ second: String) async throws -> String? {
        try await cachedLine(["merge-base", first, second])
    }

    func history(_ range: [String], options: [String], paths: [String]) async throws -> [HistoryCommit] {
        let sorted = Array(Set(paths)).sorted()
        let key = (range + options + sorted).joined(separator: "\0")
        if let known = historyCache[key] { return known }
        let result = try await git.history(range, options: options, paths: sorted)
        historyCache[key] = result
        return result
    }

    /// The target's own line of commits. A merge appears as what it changed there, so a merge that
    /// threw work away shows no trace of it.
    func targetHistory(since fork: String?, paths: [String]) async throws -> [HistoryCommit] {
        let range = fork.map { "\($0)..\(target.oid)" } ?? target.oid
        return try await history([range], options: ["--first-parent", "--diff-merges=first-parent", "-U0"], paths: paths)
    }

    /// What the target called a file before it got the name that it has now.
    func formerNames(of path: String, since fork: String?) async throws -> [String] {
        let range = fork.map { "\($0)..\(target.oid)" } ?? target.oid, key = "\(range)\0\(path)"
        if let known = nameCache[key] { return known }
        let output = try await git.data([
            "log", "--follow", "--first-parent", "--diff-merges=first-parent", "--format=", "--raw", "-M", "-z", "--diff-filter=R", range, "--", path,
        ])
        let result = RawChange.parse(output).compactMap(\.oldPath)
        nameCache[key] = result
        return result
    }

    /// Everything that one commit changed.
    func wholePatch(_ old: String, _ new: String) async throws -> [DiffFile] {
        let key = "\(old) \(new)"
        if let known = patchCache[key] { return known }
        let result = try await git.diff(old, new, options: ["-U0", "--no-renames"])
        patchCache[key] = result
        return result
    }

    // MARK: - Text that moved to another file

    /// One at a time. Otherwise a second comparison could search before the first has read the files.
    private func indexTarget(_ paths: [String]) async throws {
        let previous = indexing
        let task = Task {
            _ = await previous?.result
            try await self.addToIndex(paths)
        }
        indexing = task
        try await task.value
    }

    private func addToIndex(_ paths: [String]) async throws {
        var batches: [[String]] = [[]]
        var batchBytes = 0
        for path in paths where !indexedSet.contains(path) {
            guard let entry = targetTree[path], entry.mode != "160000" else { continue }
            guard entry.size <= Self.maxTextBytes, indexedBytes + entry.size <= Self.maxIndexedBytes else {
                couldNotSearchEverything = true
                continue
            }
            indexedBytes += entry.size
            if batchBytes + entry.size > 16 * 1024 * 1024 {
                batches.append([])
                batchBytes = 0
            }
            batches[batches.count - 1].append(path)
            batchBytes += entry.size
        }
        for batch in batches where !batch.isEmpty {
            let data = try await git.contents(batch.compactMap { targetTree[$0]?.oid })
            for path in batch {
                indexedSet.insert(path)
                guard let oid = targetTree[path]?.oid, let bytes = data[oid], !bytes.prefix(8000).contains(0) else { continue }
                let number = Int32(indexedPaths.count)
                indexedPaths.append(path)
                for line in CanonicalFile(bytes).counts.keys where Canonical.isDistinctive(line) {
                    lineIndex[Canonical.hash(line), default: []].append(number)
                }
            }
            try git.checkTime()
        }
    }

    /// Another file of the target that holds most of these lines and did not hold them before the work started.
    func findElsewhere(_ keys: [[UInt8]], since base: String, except path: String?) async throws -> (path: String, found: Set<[UInt8]>)? {
        let distinctive = Set(keys.filter(Canonical.isDistinctive))
        guard !distinctive.isEmpty else { return nil }
        let gained = Dictionary(
            try await rawChanges(base, target.oid).filter { !$0.isDeleted && !$0.isSubmodule }.map { ($0.path, $0) },
            uniquingKeysWith: { first, _ in first }
        )
        try await indexTarget(gained.keys.sorted())
        var hits: [Int32: Set<[UInt8]>] = [:]
        for key in distinctive {
            for number in lineIndex[Canonical.hash(key)] ?? [] { hits[number, default: []].insert(key) }
        }
        let ranked = hits.map { (path: indexedPaths[Int($0.key)], found: $0.value) }
            .filter { $0.path != path && gained[$0.path] != nil }
            .sorted { ($0.found.count, $1.path) > ($1.found.count, $0.path) }
        for candidate in ranked.prefix(5) {
            guard let change = gained[candidate.path] else { continue }
            let texts = try await files([change.oldOID, change.newOID])
            // Text that was there before the work started proves nothing.
            let found = candidate.found.filter { (texts[change.newOID]?.count($0) ?? 0) > (texts[change.oldOID]?.count($0) ?? 0) }
            guard found.count * 10 >= distinctive.count * 6, found.reduce(0, { $0 + $1.count }) >= 20 else { continue }
            return (candidate.path, found)
        }
        return nil
    }

    // MARK: - Step 1: is it there now?

    /// A change that the target does not have, with what is needed to explain it.
    struct Lost: Sendable {
        var change: RawChange
        var targetPath: String?
        var group = ChangeGroup()
        /// Added lines that were not found, or removed lines that are still there.
        var lines: [ChangeGroup.Line] = []
        var isDeletion = false
        /// The rest of the same block was found, here or in another file.
        var mostWasFound = false
        var foundIn: String?
        /// Other names that the target had for the file in the meantime.
        var formerNames: [String] = []
        /// What the target has in that place.
        var targetText: [String] = []
        /// The text itself is not new, only its spacing or its place.
        var isOldText = false
        /// A merge has the old text here to the letter, and so does the target.
        var isLeftOut = false
        /// The lines are there, but in the order from before the work.
        var order: Reordering?
        /// Only a short line was compared, in a file that others changed too.
        var isWeak = false
        /// For changes that are about a file as a whole.
        var wholeFile: LandedChangeKind?

        /// Lines that did not exist before this work.
        var novel: Set<[UInt8]> = []
        /// Why they are gone, when that is known already.
        var verdict: Verdict?

        /// With every line that says something, the blank ones between them are meant as well.
        var block: [ChangeGroup.Line] {
            let side = isDeletion ? group.removed : group.added
            return lines.count == side.count(where: \.isSignificant) ? side : lines
        }
        var keys: [[UInt8]] { lines.map(\.key) }
        /// The lines to look for in history. Something like "return result" is in every commit and proves nothing.
        var tellingKeys: Set<[UInt8]> {
            if !novel.isEmpty { return novel }
            let distinctive = keys.filter(Canonical.isDistinctive)
            return Set(distinctive.isEmpty ? keys : distinctive)
        }
        var historyPaths: [String] { [change.path, change.oldPath, targetPath, foundIn].compactMap { $0 } + formerNames }
    }

    /// One hunk or one whole-file change.
    struct Pending: Sendable {
        var result: ChangeResult
        var lost: [Lost]
        /// Nil for a change to a file as a whole.
        var hunk: DiffHunk?
    }

    func evaluate(_ segment: Segment) async throws -> [ChangeResult] {
        let base = segment.base ?? emptyTree
        var changes = try await rawChanges(base, segment.tip)
        if let paths = segment.paths.map(Set.init) { changes = changes.filter { paths.contains($0.path) } }
        guard changes.count <= Self.maxFilesPerSegment else { throw LandedStop.tooLarge }
        if segment.canBeFollowed { return try await explain(try await follow(changes, of: segment, base: base), segment: segment) }

        var pending: [Pending] = []
        var texts: [RawChange] = []
        var renames: [String: String]?
        for change in changes {
            let entry = targetTree[change.path]
            func whole(_ kind: LandedChangeKind) {
                pending.append(Self.whole(kind, change, Lost(change: change, targetPath: entry == nil ? nil : change.path, wholeFile: kind)))
            }
            if change.isDeleted {
                entry == nil ? pending.append(Self.found(change)) : whole(change.isSubmodule ? .submodule : .deletedFile)
                continue
            }
            if change.isSubmodule {
                entry?.oid == change.newOID ? pending.append(Self.found(change)) : whole(.submodule)
                continue
            }
            // A file that became a link is told by what it holds.
            let isOtherKind = !change.isAdded && change.oldMode.prefix(3) != change.newMode.prefix(3)
            if change.oldMode != change.newMode, !isOtherKind, let entry, entry.mode != change.newMode { whole(.mode) }
            if entry?.oid == change.newOID { pending.append(Self.found(change)); continue }
            if entry == nil {
                // The same file under another name. An empty file says nothing about names, and neither does a copy that was
                // there before the work.
                var isElsewhere = false
                for path in (targetPathsByOID[change.newOID] ?? []).prefix(20) where !isElsewhere && targetTree[path]!.size > 0 {
                    isElsewhere = try await cachedLine(["rev-parse", "--verify", "-q", "\(base):\(path)"]) != change.newOID
                }
                if isElsewhere {
                    let onlyRenamed = change.isRenamed && change.newOID == change.oldOID
                    // A rename that did not happen: the target still has the file under its old name.
                    if onlyRenamed, let old = change.oldPath, targetTree[old]?.oid == change.oldOID { whole(.rename) } else { pending.append(Self.found(change)) }
                    continue
                }
                if change.isRenamed, let old = change.oldPath, targetTree[old] != nil { whole(.rename) }
            }
            if change.newOID == change.oldOID { continue }
            // A file that became a link, or the other way round, cannot be compared by lines.
            if isOtherKind { whole(.binary); continue }
            texts.append(change)
        }

        // Where the target keeps each remaining file now.
        var targetPaths: [String: String] = [:]
        for change in texts {
            if targetTree[change.path] != nil { targetPaths[change.path] = change.path; continue }
            if renames == nil {
                let output = try await git.data(["diff-tree", "-r", "--raw", "-M", "--no-rename-empty", "-z", "--diff-filter=R", segment.tip, target.oid])
                renames = Dictionary(RawChange.parse(output).compactMap { raw in raw.oldPath.map { ($0, raw.path) } }, uniquingKeysWith: { first, _ in first })
            }
            if let new = renames?[change.path] {
                targetPaths[change.path] = new
            } else if let old = change.oldPath, targetTree[old] != nil {
                targetPaths[change.path] = old
            }
        }

        let patches = try await patches(base: base, tip: segment.tip, for: texts)
        let alignments = try await alignments(tip: segment.tip, for: texts.filter { patches[$0.path]?.isBinary == false }, targetPaths: targetPaths)
        var oids: [String] = []
        for change in texts where patches[change.path]?.isBinary == false {
            oids += [change.oldOID, change.newOID] + [targetPaths[change.path].flatMap { targetTree[$0]?.oid }].compactMap { $0 }
        }
        let contents = try await files(oids.filter { oid in (targetPathsByOID[oid]?.first).map { targetTree[$0]!.size <= Self.maxTextBytes } ?? true })

        for change in texts {
            try git.checkTime()
            let targetPath = targetPaths[change.path]
            guard let patch = patches[change.path] else { continue }
            let isSilent = !patch.hunks.contains { $0.lines.contains { $0.kind == .addition && Canonical.isSignificant(Canonical.line($0.text)) } }
            if patch.isBinary || (change.isAdded && isSilent && (patch.hunks.isEmpty || targetPath == nil)) {
                let kind: LandedChangeKind = patch.isBinary ? .binary : .newFile
                if targetPath != nil, !patch.isBinary { pending.append(Self.found(change)); continue }
                pending.append(Self.whole(kind, change, Lost(change: change, targetPath: targetPath, wholeFile: kind)))
                continue
            }
            let texts = FileTexts(
                before: contents[change.oldOID], tip: contents[change.newOID],
                target: targetPath.flatMap { targetTree[$0]?.oid }.flatMap { contents[$0] },
                alignment: alignments[change.path] ?? .noFile,
                targetIsBefore: targetPath.flatMap { targetTree[$0]?.oid } == change.oldOID
            )
            var orders: [Reordering] = []
            if let before = texts.before, let tip = texts.tip, let there = texts.target, Reordering.areLikely(in: patch) {
                orders = Reordering.all(in: patch, from: before, to: tip).filter { $0.isUndone(in: there) }
            }
            for hunk in patch.hunks {
                var lost: [Lost] = []
                for group in ChangeGroup.split(hunk) {
                    let back = orders.filter { $0.covers(group) }
                    for order in back {
                        let lines = group.added.filter { line in order.lines.contains { $0.number == line.number } }
                        if !lines.isEmpty { lost.append(Lost(change: change, targetPath: targetPath, group: group, lines: lines, order: order)) }
                    }
                    if targetPath == change.path, try await isLeftOut(group, of: change.path, segment: segment, now: texts.alignment) {
                        let isDeletion = group.added.isEmpty
                        lost.append(Lost(
                            change: change, targetPath: targetPath, group: group, lines: isDeletion ? group.removed : group.added, isDeletion: isDeletion,
                            isLeftOut: true
                        ))
                        continue
                    }
                    for var item in Self.compare(group, texts) {
                        item.change = change
                        item.targetPath = targetPath
                        item.lines.removeAll { line in back.contains { $0.lines.contains { $0.key == line.key } } }
                        if item.lines.isEmpty { continue }
                        if !item.isDeletion, item.verdict == nil, let hit = try await findElsewhere(item.keys, since: base, except: targetPath) {
                            // Short lines only count together with a neighbour that moved as well.
                            let all = group.added.filter(\.isSignificant)
                            item.lines.removeAll { line in
                                if hit.found.contains(line.key) { return true }
                                guard !Canonical.isDistinctive(line.key), let place = all.firstIndex(where: { $0.number == line.number }) else { return false }
                                return [place - 1, place + 1].contains { all.indices.contains($0) && hit.found.contains(all[$0].key) }
                            }
                            item.novel.subtract(hit.found)
                            item.foundIn = hit.path
                            item.mostWasFound = true
                        }
                        if !item.lines.isEmpty { lost.append(item) }
                    }
                }
                pending.append(Self.pending(change, hunk, lost))
            }
        }
        return try await explain(pending, segment: segment)
    }

    /// Whether a merge left out a change to blank lines or lone brackets. Without a merge nobody can tell that from
    /// what a formatter does, and a formatter does not write the exact old text either.
    func isLeftOut(_ group: ChangeGroup, of path: String, segment: Segment, now: Alignment) async throws -> Bool {
        guard group.isSilent, now.isUntouched(by: group), case .merged(let merge) = segment.relation, merge.isMerge else { return false }
        return Alignment(try await hunks(from: segment.tip, to: merge.oid, path: path)).isUntouched(by: group)
    }

    static func found(_ change: RawChange) -> Pending {
        Pending(result: ChangeResult(path: change.path, kind: .text, status: .landed), lost: [])
    }

    static func whole(_ kind: LandedChangeKind, _ change: RawChange, _ lost: Lost) -> Pending {
        let keys: Set<String> = ["\(kind.rawValue)\0\(change.path)\0\(change.newOID)"]
        return Pending(result: ChangeResult(path: change.path, kind: kind, status: .missing, header: wholeFileHeader(kind, change), keys: keys), lost: [lost])
    }

    private static func wholeFileHeader(_ kind: LandedChangeKind, _ change: RawChange) -> String {
        switch kind {
        case .rename: return "renamed from \(change.oldPath ?? "?")"
        case .mode: return "permissions \(change.isAdded ? "" : "\(change.oldMode.suffix(3)) to ")\(change.newMode.suffix(3))"
        case .deletedFile: return "file deleted"
        case .binary: return change.isAdded ? "new binary or very large file" : "binary or very large file changed"
        case .submodule: return change.isDeleted ? "submodule removed" : "submodule at \(change.newOID.prefix(8))"
        default: return "new empty file"
        }
    }

    static func pending(_ change: RawChange, _ hunk: DiffHunk, _ lost: [Lost]) -> Pending {
        let onlyRemoves = !hunk.lines.contains { $0.kind == .addition }
        var result = ChangeResult(
            path: change.path, kind: change.isAdded ? .newFile : (onlyRemoves ? .deletedLines : .text), status: lost.isEmpty ? .landed : .missing
        )
        guard !lost.isEmpty else { return Pending(result: result, lost: [], hunk: hunk) }
        let added = Set(lost.filter { !$0.isDeletion }.flatMap { $0.block.map(\.number) })
        let removed = Set(lost.filter(\.isDeletion).flatMap { $0.block.map(\.number) })
        var lines = hunk.lines.compactMap { line -> LandedLine? in
            switch line.kind {
            case .noNewline: return nil
            case .context: return LandedLine(kind: .context, text: line.text, isMissing: false)
            case .addition: return LandedLine(kind: .added, text: line.text, isMissing: added.contains(line.newLineNumber ?? -1))
            case .deletion: return LandedLine(kind: .removed, text: line.text, isMissing: removed.contains(line.oldLineNumber ?? -1))
            }
        }
        // The old line that stands in the place of a new one is part of the same loss.
        result.count = Dictionary(grouping: lost, by: \.group.position).values.reduce(0) { sum, parts in
            let new = parts.filter { !$0.isDeletion }
            return sum + (new.isEmpty ? parts : new).reduce(0) { $0 + $1.block.count }
        }
        if lines.count > shownLines {
            // Keep the part that matters in view.
            let first = max(0, (lines.firstIndex(where: \.isMissing) ?? 0) - 3)
            result.omittedLines = lines.count - min(shownLines, lines.count - first)
            lines = Array(lines[first..<min(first + shownLines, lines.count)])
        }
        result.lines = lines
        result.header = hunk.header
        result.keys = Set(lost.flatMap { item in item.keys.map { "\(item.isDeletion ? "-" : "+")\(change.path)\0\(String(decoding: $0, as: UTF8.self))" } })
        return Pending(result: result, lost: lost, hunk: hunk)
    }

    func patches(base: String, tip: String, for changes: [RawChange]) async throws -> [String: DiffFile] {
        guard !changes.isEmpty else { return [:] }
        let paths = changes.flatMap { [$0.path] + ($0.oldPath.map { [$0] } ?? []) }
        let files = try await git.diff(base, tip, options: ["-U3", "-M"], paths: paths)
        return Dictionary(files.map { ($0.path, $0) }, uniquingKeysWith: { first, _ in first })
    }

    private func alignments(tip: String, for changes: [RawChange], targetPaths: [String: String]) async throws -> [String: Alignment] {
        var result: [String: Alignment] = [:]
        let samePlace = changes.filter { targetPaths[$0.path] == $0.path && targetTree[$0.path]?.mode.prefix(3) == $0.newMode.prefix(3) }.map(\.path)
        if !samePlace.isEmpty {
            for file in try await wide.diff(tip, target.oid, options: ["-U0", "--no-renames"], paths: samePlace) {
                result[file.path] = file.isBinary ? .noFile : Alignment(file.hunks)
            }
            // No difference at all means that everything lines up.
            for path in samePlace where result[path] == nil { result[path] = Alignment([]) }
        }
        for change in changes {
            guard let moved = targetPaths[change.path], moved != change.path, let oid = targetTree[moved]?.oid else { continue }
            let output = try await git.data(["diff", "-U0"] + GitReader.diffFormat + [change.newOID, oid])
            result[change.path] = Alignment(DiffParser.parseUnifiedDiff(output, layer: .working, worktreeID: "", approvals: []).first?.hunks ?? [])
        }
        return result
    }

    struct FileTexts {
        var before: CanonicalFile?
        var tip: CanonicalFile?
        var target: CanonicalFile?
        var alignment: Alignment
        var targetIsBefore: Bool
    }

    /// Compares one block of a change with the target's version of the file, and returns what is not there. Without a common
    /// history only the text itself can tell. So a line has to stand there as a whole, or its neighbours have to hold the rest.
    private static func compare(_ group: ChangeGroup, _ texts: FileTexts) -> [Lost] {
        let nothing = RawChange(path: "", oldMode: "", newMode: "", oldOID: "", newOID: "")
        var result: [Lost] = []
        func before(_ key: [UInt8]) -> Int { texts.before?.countWrapped(key) ?? 0 }
        func tip(_ key: [UInt8]) -> Int { texts.tip?.countWrapped(key) ?? 1 }
        func now(_ key: [UInt8]) -> Int { texts.target?.countWrapped(key) ?? 0 }

        let added = group.added.filter(\.isSignificant), words = Set(added.map(\.key))
        // The work arrived when the target has fewer of the old lines, too.
        let gone = group.removed.filter { $0.isSignificant && !words.contains($0.key) && tip($0.key) < before($0.key) }
        if !gone.isEmpty, texts.target != nil {
            var stillThere = gone.filter { now($0.key) > tip($0.key) }
            if added.isEmpty {
                if stillThere.count * 2 < gone.count { stillThere = [] }
            } else {
                // Next to the new lines they stand where they stood before.
                let around = Set(texts.alignment.newText(from: group.position, to: group.position + group.added.count).map { Canonical.line($0) })
                stillThere.removeAll { !around.contains($0.key) }
            }
            if !stillThere.isEmpty {
                var lost = Lost(change: nothing, group: group, lines: stillThere, isDeletion: true)
                lost.isWeak = !texts.targetIsBefore && !stillThere.contains { Canonical.isDistinctive($0.key) }
                result.append(lost)
            }
        }

        var open = added.filter(texts.alignment.isLost)
        guard !open.isEmpty else { return result }
        var lost = Lost(change: nothing, group: group)
        lost.targetText = texts.alignment.targetText(at: open)
        var altered: [ChangeGroup.Line] = []
        open.removeAll { line in
            guard let isSame = isThere(line, texts) else { return false }
            if !isSame { altered.append(line) }
            return true
        }
        if !altered.isEmpty {
            let verdict = Verdict(status: .changedLater, reason: "These lines are there with other punctuation.")
            result.append(Lost(change: nothing, group: group, lines: altered, verdict: verdict))
        }
        guard !open.isEmpty else { return result }
        lost.lines = open
        lost.novel = Set(open.map(\.key).filter { before($0) == 0 })
        let allNovel = Set(added.map(\.key).filter { before($0) == 0 })
        lost.mostWasFound = !allNovel.isEmpty && (allNovel.count - lost.novel.count) * 2 >= allNovel.count
        lost.isOldText = open.allSatisfy { tip($0.key) <= before($0.key) }
        return result + [lost]
    }

    /// The same text with other spacing or line breaks, or further up or down. It has to be there at least as often as in
    /// the work, and it must not have been there before. False means that only its punctuation is another one.
    private static func isThere(_ line: ChangeGroup.Line, _ texts: FileTexts) -> Bool? {
        guard let tip = texts.tip, let target = texts.target, let index = tip.index(of: line.number) else { return nil }
        let letters = Canonical.letters(line.text.utf8)
        var result: Bool?
        for match in tip.same(index...index, in: target) {
            let text = tip.text(match.own), count = tip.places(of: text).count
            guard count > (texts.before?.places(of: text).count ?? 0), target.places(of: text).count >= count else { continue }
            let isWrapped = match.own.count > 1 || match.other.count > 1
            guard isWrapped || isImport(line.text) || isSamePlace(tip, index, target, match.other.lowerBound) else { continue }
            if target.hasLetters(letters, in: match.other, isWrapped: isWrapped) { return true }
            result = false
        }
        return result
    }

    /// Leaves out lines whose text is there with other line breaks.
    static func withoutRewrapped(
        _ open: [ChangeGroup.Line], of all: [ChangeGroup.Line], isThere: ([UInt8]) -> Bool
    ) -> [ChangeGroup.Line] {
        var result = open
        for run in runs(open, of: all) {
            let joined = run.flatMap(\.key)
            guard joined.count >= 8, isThere(joined) else { continue }
            let numbers = Set(run.map(\.number))
            result.removeAll { numbers.contains($0.number) }
        }
        // A short piece of a longer statement only means something together with its neighbours.
        result.removeAll { line in
            guard !Canonical.isDistinctive(line.key), let position = all.firstIndex(where: { $0.number == line.number }) else { return false }
            let joined = all[max(0, position - 1)...min(all.count - 1, position + 1)].flatMap(\.key)
            return joined.count >= 12 && isThere(joined)
        }
        return result
    }

    /// Lines that follow each other, with the brackets between them.
    private static func runs(_ open: [ChangeGroup.Line], of all: [ChangeGroup.Line]) -> [[ChangeGroup.Line]] {
        let wanted = Set(open.map(\.number))
        var result: [[ChangeGroup.Line]] = []
        var current: [ChangeGroup.Line] = []
        for line in all {
            if wanted.contains(line.number) || (!line.isSignificant && !current.isEmpty) {
                current.append(line)
            } else {
                if !current.isEmpty { result.append(current) }
                current = []
            }
        }
        if !current.isEmpty { result.append(current) }
        return result
    }

    /// True when the target has the text somewhere in the file, whatever the place.
    func targetHas(_ lost: Lost) async throws -> Bool {
        guard let path = lost.targetPath, let entry = targetTree[path], let text = try await files([entry.oid])[entry.oid] else { return false }
        return lost.lines.allSatisfy { text.countWrapped($0.key) > 0 }
    }
}
