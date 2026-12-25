import DeckelModel
import Foundation
import GitWorkspace

/// Step 2: the text is not in the target now. Did it ever arrive, and if so, what took it away?
extension LandedRun {
    struct Verdict: Sendable {
        /// Nil means that it never arrived, so the kind of work decides what to call it.
        var status: LandedStatus?
        var reason: String
        var commit: HistoryCommit?
        var isOldCopy = false
        var isAnnounced = false
        /// The text from before the work is back, not just the new text gone.
        var restoresOldText = false
        /// The numbers of the lines that this is about. Nil means all of them.
        var only: Set<Int>?
    }

    func explain(_ pending: [Pending], segment: Segment) async throws -> [ChangeResult] {
        let lostPaths = pending.flatMap { $0.lost.flatMap(\.historyPaths) }
        guard !lostPaths.isEmpty else { return pending.map(\.result) }
        let history = try await targetHistory(since: segment.fork, paths: lostPaths)

        var verdicts: [[Verdict]] = []
        for item in pending {
            var list: [Verdict] = []
            for lost in item.lost { list.append(try await judge(lost, history: history, segment: segment, all: pending)) }
            verdicts.append(list)
        }

        // How much of this work the target has or once had. A branch with little of it there was not merged.
        var arrived = 0, total = 0
        for (item, list) in zip(pending, verdicts) {
            total += max(1, item.lost.count)
            arrived += item.lost.isEmpty ? 1 : list.filter { $0.status != nil }.count
        }
        let mostArrived = arrived * 3 >= total

        var results: [ChangeResult] = []
        for (item, list) in zip(pending, verdicts) {
            var result = item.result
            let settled = list.map { settle($0, segment: segment, mostArrived: mostArrived, halfArrived: arrived * 2 >= total) }
            if let worst = settled.min(by: { $0.status! < $1.status! }) {
                if let hunk = item.hunk, !worst.isOldCopy {
                    // Lines next to these that were only changed later are not part of the loss.
                    let about = zip(item.lost, settled).filter { $1.status == worst.status }.map { lost, verdict in
                        var part = lost
                        if let only = verdict.only { part.lines.removeAll { !only.contains($0.number) } }
                        return part
                    }
                    result = Self.pending(item.lost[0].change, hunk, about).result
                }
                result.status = segment.isGuess ? max(worst.status!, .unclear) : worst.status!
                result.reason = worst.reason
                result.later = worst.commit
                result.isOldCopy = worst.isOldCopy
                result.isAnnounced = worst.isAnnounced
                result.isTakenBack = worst.isAnnounced && worst.commit.map(Self.isRevert) == true
                for (lost, verdict) in zip(item.lost, settled) where !lost.isDeletion {
                    // With all lines that say something, the empty ones between them have changed as well.
                    let isWhole = lost.lines.count == lost.group.added.count(where: \.isSignificant)
                    let count = verdict.only.map { lost.lines.count - $0.count } ?? (verdict.status == .changedLater ? lost.lines.count : 0)
                    result.changed += isWhole && count == lost.lines.count ? lost.group.added.count : count
                }
                if result.status == .missing, DiffParser.isLockfile(path: item.result.path) {
                    result.status = .unclear
                    result.reason += " This is a lock file that tools rewrite, so it may still be right."
                }
            }
            results.append(result)
        }
        return try await nameOrigins(of: spreadOldCopies(results), segment: segment)
    }

    /// Turns "never arrived" into a status that fits the kind of work.
    private func settle(_ verdict: Verdict, segment: Segment, mostArrived: Bool, halfArrived: Bool) -> Verdict {
        guard verdict.status == nil else { return verdict }
        var result = verdict
        func set(_ status: LandedStatus, _ reason: String) {
            result.status = status
            result.reason = verdict.reason.isEmpty ? reason : "\(reason) \(verdict.reason)"
        }
        switch segment.relation {
        case .merged(let merge):
            set(.missing, "Merge \(merge.title) brought this work in but left this part out.")
            if result.commit == nil { result.commit = merge }
        case .branch where mostArrived:
            set(.missing, "Other work from here is in \(targetName), but not this part.")
        case .branch:
            set(.neverMerged, "This work was not merged into \(targetName).")
        case .uncommitted:
            set(.uncommitted, "This change is only in the working files.")
        case .stash:
            set(.uncommitted, "This change is only in a stash.")
        case .dropped(let event, .rebase):
            set(.missing, event)
        case .dropped(let event, .reset):
            set(.unclear, event)
        case .dropped(let event, .gone):
            set(halfArrived ? .unclear : .missing, halfArrived ? "\(event) Most of it is in \(targetName), so this may be an earlier version." : event)
        case .checkpoint(let current):
            set(
                current == nil ? .missing : .unclear,
                current == nil ? "Only a checkpoint still has this change." : "Only a checkpoint still has this change. It was taken out of the worktree later, on purpose or not."
            )
        }
        return result
    }

    /// A commit that was made from an old copy undoes everything that had arrived in the meantime,
    /// so what it removed without a trace in the same go was lost in the same way.
    func spreadOldCopies(_ results: [ChangeResult]) -> [ChangeResult] {
        var oldCopies: [String: Set<String>] = [:]
        for result in results where result.isOldCopy { oldCopies[result.later?.oid ?? "", default: []].insert(result.path) }
        guard !oldCopies.isEmpty else { return results }
        return results.map { result in
            guard let later = result.later, let paths = oldCopies[later.oid], !result.isAnnounced else { return result }
            guard result.status == .unclear || (result.status == .changedLater && paths.contains(result.path)) else { return result }
            var updated = result
            updated.status = .missing
            updated.reason = "Commit \(later.title) wrote back an old copy of files that had changed since."
            return updated
        }
    }

    // MARK: - One change

    private func judge(_ lost: Lost, history: [HistoryCommit], segment: Segment, all: [Pending]) async throws -> Verdict {
        if let kind = lost.wholeFile { return try await judgeWholeFile(lost, kind: kind, history: history, segment: segment) }
        let paths = Set(lost.historyPaths)
        if lost.isDeletion { return try await judgeDeletion(lost, paths: paths, history: history, segment: segment) }

        if lost.isOldText {
            // Only spacing or order changed. When the target still has the exact old lines, the change is not there.
            let old = Set(lost.group.removed.map(\.text))
            if !lost.targetText.isEmpty, lost.targetText.allSatisfy(old.contains) { return Verdict(reason: "") }
            if try await targetHas(lost) {
                return Verdict(status: .unclear, reason: "\(targetName) has these lines, but with other spacing or in another place.")
            }
        }

        let keys = lost.tellingKeys
        if let removal = Self.newest(history, touching: paths, where: { Self.net(of: keys, in: $0) < 0 }) {
            return try await explainRemoval(removal.commit, removal.file, lost: lost, segment: segment)
        }
        // The merge that brought the work in may have written something else here, because the target had changed the same place.
        guard case .merged(let merge) = segment.relation, merge.isMerge, let decision = try await decision(of: merge, lost: lost) else {
            return try await explainAbsence(lost, paths: paths, history: history, segment: segment, all: all)
        }
        if let verdict = Self.verdict(of: merge, decision) { return verdict }
        var verdict = try await explainAbsence(lost, paths: paths, history: history, segment: segment, all: all)
        if verdict.status == .unclear { verdict = Verdict(reason: "") }
        verdict.only = decision.dropped
        return verdict
    }

    /// Nil when the merge dropped some of the lines.
    private static func verdict(of merge: HistoryCommit, _ decision: Decision) -> Verdict? {
        guard decision.dropped.isEmpty else { return nil }
        return decision.doubtful.isEmpty
            ? Verdict(status: .changedLater, reason: "Merge \(merge.title) wrote both versions into one here.", commit: merge)
            : Verdict(status: .unclear, reason: "Merge \(merge.title) resolved a conflict here with text that neither side had.", commit: merge)
    }

    /// The newest commit with a change to one of these files that passes the test.
    static func newest(
        _ history: [HistoryCommit], touching paths: Set<String>, where test: (DiffFile) -> Bool
    ) -> (commit: HistoryCommit, file: DiffFile, index: Int)? {
        for (index, commit) in history.enumerated() {
            if let file = commit.files.first(where: { paths.contains($0.path) && test($0) }) { return (commit, file, index) }
        }
        return nil
    }

    /// Added minus removed copies of these lines.
    static func net(of keys: Set<[UInt8]>, in file: DiffFile) -> Int {
        var result = 0
        for line in file.hunks.lazy.flatMap(\.lines) where line.kind == .addition || line.kind == .deletion {
            if keys.contains(Canonical.line(line.text)) { result += line.kind == .addition ? 1 : -1 }
        }
        return result
    }

    static func lines(_ kind: DiffLineKind, of hunks: some Sequence<DiffHunk>) -> [(text: String, key: [UInt8])] {
        hunks.flatMap(\.lines).filter { $0.kind == kind }.map { ($0.text, Canonical.line($0.text)) }.filter { Canonical.isSignificant($0.1) }
    }

    // MARK: - It never arrived

    private func explainAbsence(
        _ lost: Lost, paths: Set<String>, history: [HistoryCommit], segment: Segment, all: [Pending]
    ) async throws -> Verdict {
        let old = Set(lost.group.removed.map(\.key))
        let present = lost.targetText.map { (text: $0, key: Canonical.line($0)) }.filter { Canonical.isSignificant($0.key) && !old.contains($0.key) }
        let keys = Set(present.map(\.key))
        guard !keys.isEmpty else {
            // Nothing stands in its place. In a block that did arrive, a line may have been left out while it was brought in by hand.
            if lost.mostWasFound, !lost.isDeletion, !segment.isMerge {
                return Verdict(status: .unclear, reason: "The rest of this block is in \(targetName). These lines may have been left out on purpose.")
            }
            return Verdict(reason: "")
        }
        guard let writer = Self.newest(history, touching: paths, where: { Self.net(of: keys, in: $0) > 0 })?.commit else { return Verdict(reason: "") }

        // The target may simply have an earlier version of the same work.
        if let commits = segment.commits {
            let own = try await self.history([commits], options: ["--no-merges", "-U0"], paths: Array(paths))
            let written = Set(own.flatMap { commit in commit.files.flatMap { Self.lines(.addition, of: $0.hunks).map(\.key) } })
            if keys.isSubset(of: written) { return Verdict(reason: "\(targetName) has an earlier version of it.") }
        }
        if try await isLanding(writer, of: all, segment: segment) {
            return Verdict(status: .unclear, reason: "Commit \(writer.title) brought this work in with different text here.", commit: writer)
        }
        return Verdict(reason: "\(targetName) has the text from \(writer.title) there.", commit: writer)
    }

    /// True when a commit of the target brought in other parts of the same work.
    private func isLanding(_ commit: HistoryCommit, of all: [Pending], segment: Segment) async throws -> Bool {
        if case .merged(let merge) = segment.relation { return merge.oid == commit.oid }
        guard let parent = commit.parents.first else { return false }
        let own = Dictionary(
            try await rawChanges(segment.base ?? emptyTree, segment.tip).map { ($0.path, $0) }, uniquingKeysWith: { first, _ in first }
        )
        let shared = try await rawChanges(parent, commit.oid).filter { own[$0.path] != nil }
        if shared.contains(where: { $0.newOID == own[$0.path]?.newOID && !$0.isDeleted }) { return true }
        guard !shared.isEmpty else { return false }
        // Agents write similar lines, so a single one that both have proves nothing.
        var ownLines = 0, common = 0
        for file in try await git.diff(parent, commit.oid, options: ["-U0", "--no-renames"], paths: shared.map(\.path)) {
            guard let change = own[file.path] else { continue }
            let texts = try await files([change.oldOID, change.newOID])
            let novel = Set((texts[change.newOID]?.counts ?? [:]).keys.filter { Canonical.isDistinctive($0) && (texts[change.oldOID]?.count($0) ?? 0) == 0 })
            ownLines += novel.count
            common += Set(Self.lines(.addition, of: file.hunks).map(\.key)).intersection(novel).count
        }
        return common > 0 && common * 3 >= ownLines
    }

    // MARK: - It arrived and was taken away

    func explainRemoval(_ commit: HistoryCommit, _ file: DiffFile, lost: Lost, segment: Segment) async throws -> Verdict {
        guard commit.isMerge else { return try await explainEdit(commit, file, lost: lost, segment: segment) }
        let side = commit.parents[1]
        let keys = lost.tellingKeys
        let start = try await mergeBase(commit.parents[0], side)
        // The target may have renamed the file since then, and the branch still knows it by its old name.
        let oldPath = try await start == nil ? nil : rawChanges(start!, commit.parents[0]).first { $0.path == file.path }?.oldPath
        let sidePath = oldPath ?? file.path
        let knownAtStart = start == nil ? false : try await has(anyOf: keys, path: sidePath, in: start!)

        // What the merged branch did with these lines itself.
        let range = start.map { "\($0)..\(side)" } ?? side
        let paths = Set(lost.historyPaths + [sidePath])
        let own = try await history([range], options: ["--no-merges", "-U0"], paths: paths.sorted())
        if let edit = Self.newest(own, touching: paths, where: { Self.net(of: keys, in: $0) < 0 })
            ?? Self.newest(own, touching: paths, where: { Self.removesRewrapped(keys, in: $0) }) {
            return try await explainEdit(edit.commit, edit.file, lost: lost, segment: segment)
        }
        if knownAtStart {
            // The branch had the lines and none of its own commits removed them, so a merge on that branch did.
            let culprit = try await mergeThatDropped(keys, path: sidePath, in: range) ?? commit
            let decision = try await decision(of: culprit, lost: lost, path: sidePath)
            if let decision, let verdict = Self.verdict(of: culprit, decision) { return verdict }
            return Verdict(
                status: .missing, reason: "Merge \(culprit.title) dropped these lines. None of the merged commits removed them.", commit: culprit,
                only: decision?.dropped
            )
        }
        if Self.newest(own, touching: paths, where: { Self.net(of: keys, in: $0) > 0 }) != nil {
            return Verdict(status: .changedLater, reason: "Merge \(commit.title) brought in a newer version from the same work.", commit: commit)
        }
        let decision = try await decision(of: commit, lost: lost, path: file.path)
        if let decision, let verdict = Self.verdict(of: commit, decision) { return verdict }
        let isEmpty = Self.lines(.addition, of: Self.hunks(of: file, removing: keys)).isEmpty
        return Verdict(
            status: .missing,
            reason: "Merge \(commit.title) dropped these lines\(isEmpty ? "" : " and kept the text from the other side"). The merged branch never had them.",
            commit: commit, only: decision?.dropped
        )
    }

    func has(anyOf keys: Set<[UInt8]>, path: String, in commit: String) async throws -> Bool {
        guard let text = try await file(path, in: commit) else { return false }
        return keys.contains { text.countWrapped($0) > 0 }
    }

    private func mergeThatDropped(_ keys: Set<[UInt8]>, path: String, in range: String) async throws -> HistoryCommit? {
        for oid in try await git.lines(["rev-list", "--merges", "--reverse", "--max-count=50", range]) {
            guard let merge = try await git.commit(oid) else { continue }
            var parentHadIt = false
            for parent in merge.parents where !parentHadIt { parentHadIt = try await has(anyOf: keys, path: path, in: parent) }
            let stillThere = try await has(anyOf: keys, path: path, in: oid)
            if parentHadIt && !stillThere { return merge }
        }
        return nil
    }

    static func hunks(of file: DiffFile, removing keys: Set<[UInt8]>) -> [DiffHunk] { hunks(of: file.hunks, removing: keys) }

    static func hunks(of hunks: [DiffHunk], removing keys: Set<[UInt8]>) -> [DiffHunk] {
        let exact = hunks.filter { hunk in hunk.lines.contains { $0.kind == .deletion && keys.contains(Canonical.line($0.text)) } }
        return exact.isEmpty ? hunks.filter { removesRewrapped(keys, in: [$0]) } : exact
    }

    /// The same as removing these lines, when one side has them on one line and the other side has them wrapped.
    static func removesRewrapped(_ keys: Set<[UInt8]>, in file: DiffFile) -> Bool { removesRewrapped(keys, in: file.hunks) }

    private static func removesRewrapped(_ keys: Set<[UInt8]>, in hunks: [DiffHunk]) -> Bool {
        func text(_ kind: DiffLineKind) -> CanonicalFile {
            CanonicalFile(Data(hunks.flatMap(\.lines).filter { $0.kind == kind }.map(\.text).joined(separator: "\n").utf8))
        }
        let removed = text(.deletion), added = text(.addition)
        return keys.contains { removed.countWrapped($0) > added.countWrapped($0) }
    }

    /// An ordinary commit removed the lines. Most of the time that is simply later work.
    private func explainEdit(_ commit: HistoryCommit, _ file: DiffFile, lost: Lost, segment: Segment) async throws -> Verdict {
        if Self.announcesRemoval(commit) {
            return Verdict(status: .changedLater, reason: "Commit \(commit.title) took it back.", commit: commit, isAnnounced: true)
        }
        let keys = lost.tellingKeys
        let hunks = Self.hunks(of: file, removing: keys)
        let replacement = Self.lines(.addition, of: hunks)
        let joined = CanonicalFile(Data(replacement.map(\.text).joined(separator: "\n").utf8))
        if !replacement.isEmpty, lost.lines.allSatisfy({ joined.countWrapped($0.key) > 0 }) {
            return Verdict(status: .changedLater, reason: "Commit \(commit.title) reformatted these lines, and they changed again later.", commit: commit)
        }

        if let rival = try await rivalThatWon(commit, file, keys: keys, replacement: replacement.map(\.key), lost: lost, segment: segment) {
            return Verdict(
                status: .missing, reason: "Commit \(commit.title) took this file from \(rival), which never had these lines.", commit: commit, isOldCopy: true
            )
        }
        if let verdict = try await conflictWhileRebasing(commit, file, keys: keys, replacement: replacement.map(\.key)) { return verdict }

        // The same commit put the text into another file.
        if let parent = commit.parents.first {
            let elsewhere = try await wholePatch(parent, commit.oid).filter { $0.path != file.path }
            let moved = CanonicalFile(Data(elsewhere.flatMap { Self.lines(.addition, of: $0.hunks).map(\.text) }.joined(separator: "\n").utf8))
            if keys.filter({ moved.countWrapped($0) > 0 }).count * 10 >= keys.count * 6 {
                return Verdict(status: .changedLater, reason: "Commit \(commit.title) moved these lines to another file, and they changed there later.", commit: commit)
            }
        }
        // A squash merge says little, but the branch behind it may show that the removal was part of its work.
        if let origin = try await ownRemoval(of: keys, path: file.path, except: commit) {
            return Verdict(status: .changedLater, reason: "Commit \(origin.title) removed these lines, and \(commit.title) brought that in.", commit: commit)
        }
        if lost.lines.allSatisfy({ Self.isImport($0.text) }) {
            return Verdict(status: .changedLater, reason: "Commit \(commit.title) removed this import.", commit: commit)
        }
        if let verdict = try await undoing(commit, file, lost: lost) { return verdict }
        if lost.mostWasFound {
            return Verdict(status: .changedLater, reason: "Commit \(commit.title) edited this part.", commit: commit)
        }
        if file.isDeletedFile {
            return Verdict(status: .changedLater, reason: "Commit \(commit.title) deleted this file.", commit: commit)
        }
        // Whoever made a commit on top of the finished work knew it. So this was wanted, whatever the message says.
        if try await git.run(["merge-base", "--is-ancestor", segment.tip, commit.oid]).succeeded {
            return Verdict(
                status: .changedLater, reason: "Commit \(commit.title) \(replacement.isEmpty ? "removed" : "replaced") these lines.", commit: commit
            )
        }
        if replacement.isEmpty {
            return Verdict(status: .unclear, reason: "Commit \(commit.title) removed these lines and does not say why.", commit: commit)
        }
        let words = Canonical.words(lost.lines.map(\.text))
        let kept = words.intersection(Canonical.words(replacement.map(\.text)))
        if kept.count * 10 < words.count * 3 {
            return Verdict(status: .unclear, reason: "Commit \(commit.title) replaced these lines with something different.", commit: commit)
        }
        return Verdict(status: .changedLater, reason: "Commit \(commit.title) edited these lines.", commit: commit)
    }

    /// A commit of another branch, or one that no branch holds any more, that removed these lines itself.
    private func ownRemoval(of keys: Set<[UInt8]>, path: String, except commit: HistoryCommit) async throws -> HistoryCommit? {
        func removes(_ other: HistoryCommit) -> Bool {
            other.oid != commit.oid && other.identity != commit.identity && !other.isMerge
                && other.files.contains { $0.path == path && Self.net(of: keys, in: $0) < 0 }
        }
        if let found = formerCommits.values.joined().first(where: removes) { return found }
        for rival in rivals {
            if let found = try await history(["\(rival.base)..\(rival.tip)"], options: ["--no-merges", "-U0"], paths: [path]).first(where: removes) { return found }
        }
        return nil
    }

    /// Did the commit put the file back to what it was before the work? An old copy of a file does that, and so does
    /// a person who changes their mind. Only the size of it, what else the commit does and its message tell them apart.
    private func undoing(_ commit: HistoryCommit, _ file: DiffFile, lost: Lost) async throws -> Verdict? {
        guard !file.isDeletedFile, !file.isNewFile, !lost.change.isAdded else { return nil }
        let texts = try await files([lost.change.oldOID, lost.change.newOID, file.oldBlobOID, file.newBlobOID])
        guard let before = texts[lost.change.oldOID], let tip = texts[lost.change.newOID],
              let previous = texts[file.oldBlobOID], let after = texts[file.newBlobOID] else { return nil }
        let added = tip.counts.keys.filter { Canonical.isSignificant($0) && before.countWrapped($0) == 0 && previous.countWrapped($0) > 0 }
        let removed = before.counts.keys.filter { Canonical.isSignificant($0) && tip.countWrapped($0) == 0 && previous.countWrapped($0) == 0 }
        guard added.allSatisfy({ after.countWrapped($0) == 0 }), removed.allSatisfy({ after.countWrapped($0) > 0 }) else { return nil }

        let addsMore = Self.lines(.addition, of: file.hunks).contains { before.countWrapped($0.key) == 0 }
        let changesOthers = try await rawChanges(commit.parents.first ?? emptyTree, commit.oid).count > 1
        // A name that the rest of the file uses as well says nothing about these lines.
        let restOID = lost.isDeletion ? file.oldBlobOID : file.newBlobOID
        let rest = String(decoding: try await git.contents([restOID])[restOID] ?? Data(), as: UTF8.self)
        if Self.mentions(lost.lines.map(\.text), butNot: rest, in: commit) {
            return Verdict(
                status: .changedLater, reason: "Commit \(commit.title) \(lost.isDeletion ? "added these lines again" : "took these lines out"), and its message is about them.",
                commit: commit
            )
        }
        // A small change, a commit that does nothing else, or a message such as "wip" is too little to call it an accident.
        guard added.count + removed.count >= 3, addsMore || changesOthers, !Self.isVague(commit) else {
            return Verdict(
                status: .unclear, reason: "Commit \(commit.title) \(removed.isEmpty ? "removed these lines" : "put the old text back") and does not say why.",
                commit: commit, restoresOldText: !removed.isEmpty
            )
        }
        return Verdict(
            status: .missing,
            reason: "Commit \(commit.title) put this file back to its old text while changing something else, and does not mention it. That is what overwriting a file with an old copy looks like.",
            commit: commit, isOldCopy: true, restoresOldText: !removed.isEmpty
        )
    }

    /// An import that goes away was no longer needed. If it was, the program no longer builds.
    private static func isImport(_ line: String) -> Bool {
        line.trimmingCharacters(in: .whitespaces).firstMatch(of: /^(@\w+ +)?(import|#include|#import|using|use|require|from \S+ import)\b/) != nil
    }

    /// True when the message names something from these lines, or says that things were taken out or reworked.
    static func mentions(_ lines: [String], butNot rest: String, in commit: HistoryCommit) -> Bool {
        let message = parts(of: commit.subject + " " + commit.body)
        let reworking = [
            "remov", "delet", "drop", "replac", "simplif", "refactor", "rewrit", "rework", "clean", "unus", "dead", "obsolet", "deprecat", "migrat",
            "inlin", "extract", "consolidat", "revert", "undo", "restor", "strip", "prun", "instead", "back",
        ]
        if message.contains(where: { word in reworking.contains { word.hasPrefix($0) } }) { return true }
        let common: Set<String> = [
            "return", "func", "function", "import", "from", "self", "this", "value", "string", "const", "public", "private", "static", "class", "struct",
            "export", "async", "await", "void", "null", "true", "false", "none", "with", "else", "while", "guard", "throw", "throws", "data", "item", "items",
        ]
        func matches(_ name: String, _ words: Set<String>) -> Bool { words.contains { $0.hasPrefix(name) || name.hasPrefix($0) } }
        let others = parts(of: rest)
        return lines.reduce(into: Set<String>()) { $0.formUnion(parts(of: $1)) }.subtracting(common)
            .contains { matches($0, message) && !matches($0, others) }
    }

    /// True for messages that say nothing about the change.
    static func isVague(_ commit: HistoryCommit) -> Bool {
        let empty: Set<String> = [
            "update", "updates", "updated", "change", "changes", "changed", "fixes", "fixed", "more", "misc", "work", "working", "progress", "various", "stuff",
            "minor", "tweak", "tweaks", "commit", "save", "saved", "checkpoint", "final", "done", "temp", "test", "file", "files", "code", "some", "small",
            "this", "that", "with", "things", "latest", "current", "state", "next", "step", "again", "edit", "edits", "improvements", "cleanup",
            "the", "and", "for", "all", "fix", "wip", "add", "new", "now", "tmp", "etc", "its", "via", "use", "put", "set", "get", "not", "has", "was",
        ]
        // Three letters are enough here, so that "Update tax" counts as a message that says something.
        return parts(of: commit.subject + " " + commit.body, minimum: 3).subtracting(empty).isEmpty
    }

    /// Words of at least four letters unless told otherwise, with names such as `rateLimit` and `rate_limit` taken apart.
    private static func parts(of text: String, minimum: Int = 4) -> Set<String> {
        var result: Set<String> = []
        var word = ""
        func end() {
            if word.count >= minimum { result.insert(word.lowercased()) }
            word = ""
        }
        for character in text {
            if !character.isLetter { end(); continue }
            if character.isUppercase, word.last?.isLowercase == true { end() }
            word.append(character)
        }
        end()
        return result
    }

    /// Only clear statements count: a revert, or a subject that starts by saying that something goes away.
    static func announcesRemoval(_ commit: HistoryCommit) -> Bool {
        let subject = commit.subject.lowercased()
        if commit.body.contains("This reverts commit") { return true }
        for phrase in ["revert", "roll back", "rollback", "back out", "undo "] where subject.contains(phrase) { return true }
        // Skips prefixes such as "fix(ui): ".
        let plain = subject.replacing(/^[a-z]+(\([^)]*\))?!?:\s*/, with: "")
        return ["remove ", "removes ", "removed ", "delete ", "deletes ", "drop ", "drops ", "get rid of "].contains { plain.hasPrefix($0) }
    }

    /// The commit undoes another one as a whole, and does not just mention that.
    static func isRevert(_ commit: HistoryCommit) -> Bool {
        commit.body.contains("This reverts commit") || commit.subject.lowercased().hasPrefix("revert")
    }

    /// Another branch whose version of the file replaced this one, although that branch never saw this work.
    private func rivalThatWon(
        _ commit: HistoryCommit, _ file: DiffFile, keys: Set<[UInt8]>, replacement: [[UInt8]], lost: Lost, segment: Segment
    ) async throws -> String? {
        let added = Self.lines(.addition, of: file.hunks).map(\.key)
        for rival in rivals where rival.tip != segment.tip {
            guard let change = try await rawChanges(rival.base, rival.tip).first(where: { $0.path == file.path }), !change.isDeleted, !change.isSubmodule else { continue }
            let texts = try await files([change.oldOID, change.newOID])
            guard let tip = texts[change.newOID] else { continue }
            func has(_ key: [UInt8]) -> Bool { tip.countWrapped(key) > 0 }
            func isOwn(_ key: [UInt8]) -> Bool { has(key) && (texts[change.oldOID]?.countWrapped(key) ?? 0) == 0 }
            guard keys.allSatisfy({ !has($0) && (texts[change.oldOID]?.countWrapped($0) ?? 0) == 0 }) else { continue }
            // A newer version of the same work knows the lines and changed them on purpose.
            let related = lost.group.added.contains { Canonical.isDistinctive($0.key) && isOwn($0.key) }
            guard !related else { continue }
            let knew = try await history(["\(rival.base)..\(rival.tip)"], options: ["--no-merges", "-U0"], paths: [file.path])
                .contains { commit in commit.files.contains { file in file.hunks.contains { $0.lines.contains { $0.kind != .context && keys.contains(Canonical.line($0.text)) } } } }
            guard !knew else { continue }
            if file.newBlobOID == change.newOID { return rival.name }
            guard added.contains(where: isOwn) else { continue }
            if replacement.isEmpty ? added.filter(has).count * 10 >= added.count * 6 : replacement.allSatisfy(has) { return rival.name }
        }
        return nil
    }

    /// A rebased commit that removes lines which its original did not remove got that from solving a conflict.
    private func conflictWhileRebasing(
        _ commit: HistoryCommit, _ file: DiffFile, keys: Set<[UInt8]>, replacement: [[UInt8]]
    ) async throws -> Verdict? {
        for original in formerCommits[commit.identity] ?? [] where original.oid != commit.oid && !original.isMerge {
            let patch = try await git.diff(original.parents.first ?? emptyTree, original.oid, options: ["-U0", "--no-renames"], paths: [file.path])
            guard let before = patch.first, Self.net(of: keys, in: before) >= 0, !Self.removesRewrapped(keys, in: before) else { continue }
            // The original must not have known the lines either, or it was simply amended later.
            guard try await !has(anyOf: keys, path: file.path, in: original.oid) else { continue }
            let own = Set(Self.lines(.addition, of: before.hunks).map(\.key))
            if replacement.allSatisfy(own.contains) {
                return Verdict(
                    status: .missing, reason: "Commit \(commit.title) dropped these lines when it was rebased. Its original version did not touch them.", commit: commit
                )
            }
            return Verdict(status: .unclear, reason: "Commit \(commit.title) was rebased, and a conflict here was resolved with new text.", commit: commit)
        }
        return nil
    }

    // MARK: - Removed lines that are back, or still there

    private func judgeDeletion(_ lost: Lost, paths: Set<String>, history: [HistoryCommit], segment: Segment) async throws -> Verdict {
        let keys = lost.tellingKeys
        func weak(_ verdict: Verdict) -> Verdict {
            lost.isWeak ? Verdict(status: .unclear, reason: "\(targetName) still has these short lines, which may belong to something else.") : verdict
        }
        guard let back = Self.newest(history, touching: paths, where: { Self.net(of: keys, in: $0) > 0 }),
              Self.newest(Array(history[(back.index + 1)...]), touching: paths, where: { Self.net(of: keys, in: $0) < 0 }) != nil else {
            return weak(Verdict(reason: "\(targetName) still has the lines that this change removed."))
        }
        let commit = back.commit
        if commit.isMerge {
            let side = commit.parents[1]
            let range = try await mergeBase(commit.parents[0], side).map { "\($0)..\(side)" } ?? side
            let own = try await self.history([range], options: ["--no-merges", "-U0"], paths: Array(paths))
            if Self.newest(own, touching: paths, where: { Self.net(of: keys, in: $0) > 0 }) == nil {
                return weak(Verdict(status: .missing, reason: "Merge \(commit.title) brought back lines that this change had removed.", commit: commit))
            }
            return Verdict(status: .changedLater, reason: "Merge \(commit.title) added these lines again.", commit: commit)
        }
        if Self.announcesRemoval(commit) {
            return Verdict(status: .changedLater, reason: "Commit \(commit.title) took it back.", commit: commit, isAnnounced: true)
        }
        if let verdict = try await undoing(commit, back.file, lost: lost) { return verdict }
        return Verdict(status: .unclear, reason: "Commit \(commit.title) added these lines again and does not say why.", commit: commit)
    }

    // MARK: - Files as a whole

    private func judgeWholeFile(_ lost: Lost, kind: LandedChangeKind, history: [HistoryCommit], segment: Segment) async throws -> Verdict {
        let change = lost.change
        let entry = targetTree[change.path]
        let touching = history.enumerated().compactMap { index, commit in
            commit.files.first { $0.path == change.path }.map { (index: index, commit: commit, file: $0) }
        }
        switch kind {
        case .mode:
            let arrived = touching.first { $0.file.newMode == change.newMode && ($0.file.changedModes != nil || $0.file.isNewFile) }
            if arrived != nil, let later = touching.first(where: { $0.file.changedModes?.old == change.newMode }) {
                return Verdict(status: .changedLater, reason: "Commit \(later.commit.title) changed the permissions again.", commit: later.commit)
            }
            return Verdict(reason: "\(targetName) still has the old permissions.")

        case .rename:
            if let later = touching.first(where: { $0.file.isDeletedFile }) {
                return Verdict(status: .unclear, reason: "Commit \(later.commit.title) moved it back or deleted it.", commit: later.commit)
            }
            return Verdict(reason: "\(targetName) still has the file under its old name.")

        case .deletedFile:
            guard let entry else { return Verdict(status: .landed, reason: "") }
            if let deleted = touching.first(where: { $0.file.isDeletedFile }), let back = touching.first, back.index < deleted.index {
                if back.commit.isMerge { return Verdict(status: .missing, reason: "Merge \(back.commit.title) brought back a file that this change had deleted.", commit: back.commit) }
                let announced = Self.announcesRemoval(back.commit)
                return Verdict(
                    status: announced ? .changedLater : .unclear, reason: "Commit \(back.commit.title) added this file again.", commit: back.commit, isAnnounced: announced
                )
            }
            if entry.oid == change.oldOID { return Verdict(reason: "\(targetName) still has the file that this change deleted.") }
            return Verdict(status: .unclear, reason: "\(targetName) still has this file, and it was edited there since.", commit: touching.first?.commit)

        case .submodule:
            let arrived = touching.contains { $0.file.newBlobOID == change.newOID || Self.lines(.addition, of: $0.file.hunks).contains { $0.text.contains(change.newOID) } }
            if arrived || (entry != nil && entry?.oid != change.oldOID) {
                return Verdict(
                    status: arrived ? .changedLater : .unclear,
                    reason: "\(targetName) points this submodule at another commit. Deckel does not look inside submodules.", commit: touching.first?.commit
                )
            }
            return Verdict(reason: "\(targetName) still points this submodule at the old commit.")

        default:
            // Binary files, files too large for lines, and empty files.
            guard let arrived = touching.first(where: { $0.file.newBlobOID == change.newOID && !$0.file.isDeletedFile }) else {
                guard let entry, entry.oid != change.oldOID, let writer = touching.first?.commit else { return Verdict(reason: "") }
                return Verdict(reason: "\(targetName) has the version from \(writer.title).", commit: writer)
            }
            guard let later = touching.last(where: { $0.index < arrived.index }) else { return Verdict(reason: "") }
            if Self.announcesRemoval(later.commit) {
                return Verdict(status: .changedLater, reason: "Commit \(later.commit.title) took it back.", commit: later.commit, isAnnounced: true)
            }
            let older = Set(touching.filter { $0.index >= arrived.index }.map(\.file.oldBlobOID) + [change.oldOID])
            if !later.file.isDeletedFile, older.contains(later.file.newBlobOID) {
                // The exact old bytes are back. In a merge that means one side was thrown away.
                if later.commit.isMerge {
                    return Verdict(status: .missing, reason: "Merge \(later.commit.title) put the old version back.", commit: later.commit)
                }
                let others = try await rawChanges(later.commit.parents.first ?? emptyTree, later.commit.oid).count > 1
                return Verdict(
                    status: others ? .missing : .unclear, reason: "Commit \(later.commit.title) put the exact old version back\(others ? " while changing other files" : "").",
                    commit: later.commit, isOldCopy: others
                )
            }
            if later.commit.isMerge {
                let side = later.commit.parents[1]
                let range = try await mergeBase(later.commit.parents[0], side).map { "\($0)..\(side)" } ?? side
                let known = try await self.history([range], options: ["--no-merges", "-U0"], paths: [change.path])
                    .contains { $0.files.contains { $0.oldBlobOID == change.newOID || $0.newBlobOID == change.newOID } }
                if !known {
                    return Verdict(status: .missing, reason: "Merge \(later.commit.title) replaced it with a version that was made without it.", commit: later.commit)
                }
            }
            return Verdict(
                status: .changedLater, reason: "Commit \(later.commit.title) \(later.file.isDeletedFile ? "deleted" : "replaced") this file.", commit: later.commit
            )
        }
    }

    // MARK: - Where it came from

    private func nameOrigins(of results: [ChangeResult], segment: Segment) async throws -> [ChangeResult] {
        let open = results.filter { $0.status != .landed }
        guard !open.isEmpty, let commits = segment.commits else { return results }
        let own = try await history([commits], options: ["--no-merges", "-U0"], paths: open.map(\.path))
        return results.map { result in
            guard result.status != .landed else { return result }
            var named = result
            let wanted = Set(result.lines.filter(\.isMissing).map { Canonical.line($0.text) })
            let touching = own.filter { $0.files.contains { $0.path == result.path } }
            named.introducedBy = touching.first { commit in
                commit.files.contains { file in
                    file.path == result.path && file.hunks.contains { $0.lines.contains { $0.kind != .context && wanted.contains(Canonical.line($0.text)) } }
                }
            } ?? touching.first
            return named
        }
    }
}

extension Segment {
    var isMerge: Bool {
        if case .merged = relation { return true }
        return false
    }
}
