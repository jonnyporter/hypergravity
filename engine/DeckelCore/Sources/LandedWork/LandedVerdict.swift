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
        /// Whoever made the commit had the lines in front of them, so a doubt is no more than that.
        var isKnown = false
        /// None of the commits of the target ever had it.
        var neverArrived = false

        /// A revert took it out again, although it had arrived.
        var isTakenBack: Bool { isAnnounced && commit.map(LandedRun.isRevert) == true }
        var isGone: Bool { status == .missing || isTakenBack }
    }

    func explain(_ pending: [Pending], segment: Segment) async throws -> [ChangeResult] {
        guard pending.contains(where: { !$0.lost.isEmpty }) else { return pending.map(\.result) }
        var pending = pending
        for index in pending.indices {
            for place in pending[index].lost.indices {
                let lost = pending[index].lost[place]
                guard lost.verdict == nil, let now = lost.targetPath, now != lost.change.path else { continue }
                pending[index].lost[place].formerNames = try await formerNames(of: now, since: segment.fork)
            }
        }
        let lostPaths = pending.flatMap { $0.lost.filter { $0.verdict == nil }.flatMap(\.historyPaths) }
        let history = lostPaths.isEmpty ? [] : try await targetHistory(since: segment.fork, paths: lostPaths)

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
            let settled = list.map { settle($0, segment: segment, mostArrived: mostArrived, halfArrived: arrived * 2 >= total) }
            if settled.isEmpty { results.append(item.result) }
            for part in Self.parts(of: Array(zip(item.lost, settled))) { results.append(Self.result(of: part, in: item, isGuess: segment.isGuess)) }
        }
        results = try await nameOrigins(of: spreadOldCopies(results), segment: segment)
        return try await markIncluded(results, pending, segment: segment)
    }

    /// Which of the missing changes were made already when the rest of the work came into the target, so somebody left
    /// them out. What was made after that is simply still open.
    private func markIncluded(_ results: [ChangeResult], _ pending: [Pending], segment: Segment) async throws -> [ChangeResult] {
        guard case .branch = segment.relation, let commits = segment.commits, results.contains(where: { $0.neverArrived && $0.status == .missing }) else { return results }
        let own = try await history([commits], options: ["--no-merges", "-U0"], paths: pending.map(\.result.path))
        var writers: [String: [[UInt8]: Int]] = [:]
        for (index, commit) in own.enumerated() {
            for file in commit.files {
                for line in Self.lines(.addition, of: file.hunks) where writers[file.path]?[line.key] == nil { writers[file.path, default: [:]][line.key] = index }
            }
        }
        // The newest commit of the work that the target got something from.
        var newest = Int.max
        for item in pending {
            guard let hunk = item.hunk else {
                if item.lost.isEmpty, let index = own.firstIndex(where: { $0.files.contains { $0.path == item.result.path } }) { newest = min(newest, index) }
                continue
            }
            let gone = Set(item.lost.filter { !$0.isDeletion }.flatMap { $0.lines.map(\.number) })
            for line in hunk.lines where line.kind == .addition && !gone.contains(line.newLineNumber ?? 0) {
                let key = Canonical.line(line.text)
                if Canonical.isDistinctive(key), let index = writers[item.result.path]?[key] { newest = min(newest, index) }
            }
        }
        return results.map { result in
            var marked = result
            marked.wasIncluded = own.firstIndex { $0.oid == result.introducedBy?.oid }.map { $0 >= newest } ?? false
            return marked
        }
    }

    /// In one hunk, a merge can drop a line, a revert take back the next one, and somebody who knew it change the one
    /// after that. So each commit that made lines go away gets a result of its own.
    private static func parts(of settled: [(lost: Lost, verdict: Verdict)]) -> [[(lost: Lost, verdict: Verdict)]] {
        var dropped: [[(lost: Lost, verdict: Verdict)]] = [], takenBack = dropped
        func add(_ item: (lost: Lost, verdict: Verdict), to parts: inout [[(lost: Lost, verdict: Verdict)]]) {
            if let same = parts.firstIndex(where: { $0[0].verdict.commit?.oid == item.verdict.commit?.oid }) { parts[same].append(item) } else { parts.append([item]) }
        }
        for item in settled where item.verdict.isGone { item.verdict.isTakenBack ? add(item, to: &takenBack) : add(item, to: &dropped) }
        let others = settled.filter { !$0.verdict.isGone }
        if dropped.isEmpty { return (others.isEmpty ? [] : [others]) + takenBack }
        dropped[0] += others
        return dropped + takenBack
    }

    private static func result(of parts: [(lost: Lost, verdict: Verdict)], in item: Pending, isGuess: Bool) -> ChangeResult {
        let worst = parts.map(\.verdict).min { ($0.status!, $0.isKnown ? 1 : 0) < ($1.status!, $1.isKnown ? 1 : 0) }!
        var result = item.result
        if let hunk = item.hunk {
            // Lines next to these that were only changed later are not part of the loss, unless an old copy undid them all.
            let about = parts.filter { worst.isOldCopy || $0.verdict.status == worst.status }.map { lost, verdict in
                var part = lost
                if !worst.isOldCopy, let only = verdict.only { part.lines.removeAll { !only.contains($0.number) } }
                return part
            }
            result = pending(item.lost[0].change, hunk, about).result
        }
        result.status = isGuess ? max(worst.status!, .unclear) : worst.status!
        result.reason = worst.reason
        result.later = worst.commit
        result.isOldCopy = worst.isOldCopy
        result.isAnnounced = worst.isAnnounced
        result.isTakenBack = worst.isTakenBack
        (result.isKnown, result.neverArrived) = (worst.isKnown, worst.neverArrived)
        for (lost, verdict) in parts where !lost.isDeletion {
            var part = lost
            let isChange = verdict.status == .changedLater || (verdict.status == .unclear && verdict.isKnown)
            part.lines.removeAll { verdict.only?.contains($0.number) ?? !isChange }
            result.changed += part.lines.isEmpty ? 0 : part.block.count
        }
        if result.status == .missing, DiffParser.isLockfile(path: item.result.path) {
            result.status = .unclear
            result.reason += " This is a lock file that tools rewrite, so it may still be right."
        }
        return result
    }

    /// Turns "never arrived" into a status that fits the kind of work.
    private func settle(_ verdict: Verdict, segment: Segment, mostArrived: Bool, halfArrived: Bool) -> Verdict {
        guard verdict.status == nil else { return verdict }
        var result = verdict
        result.neverArrived = true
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
        if let verdict = lost.verdict { return verdict }
        if let kind = lost.wholeFile { return try await judgeWholeFile(lost, kind: kind, history: history, segment: segment) }
        if lost.isLeftOut { return Verdict(reason: "\(targetName) still has the old text there.") }
        let paths = Set(lost.historyPaths)
        if let order = lost.order { return try await judge(order, paths: paths, history: history) }
        if lost.isDeletion { return try await judgeDeletion(lost, paths: paths, history: history, segment: segment) }

        if lost.isOldText {
            // Only spacing or order changed. When the target still has the exact old lines, the change is not there.
            let old = Set(lost.group.removed.map(\.text))
            let here = Dictionary(grouping: lost.targetText, by: Canonical.line)
            let untouched = lost.lines.filter { line in here[line.key]?.allSatisfy(old.contains) == true }
            if untouched.count == lost.lines.count || (!lost.targetText.isEmpty && lost.targetText.allSatisfy(old.contains)) {
                return oldSpelling(lost, paths: paths, history: history)
            }
            if lost.lines.allSatisfy({ here[$0.key] != nil }) {
                // The same words in the same place, spelled in a third way. That is what a formatter does.
                return untouched.isEmpty
                    ? Verdict(status: .changedLater, reason: "\(targetName) has these lines with other spacing.")
                    : Verdict(reason: "", only: Set(untouched.map(\.number)))
            }
            if try await targetHas(lost) {
                return Verdict(status: .unclear, reason: "\(targetName) has these lines, but with other spacing or in another place.")
            }
        }

        // A squash can leave an exact copy of this file. Follow it from there
        // when formatting and later insertions have changed both neighbours.
        if !segment.canBeFollowed, !lost.lines.isEmpty,
           let copy = Self.newest(history, touching: [lost.change.path], where: { $0.newBlobOID == lost.change.newOID }),
           try await stillThere(lost, since: copy.commit.oid) {
            return Verdict(status: .landed, reason: "")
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

    private func stillThere(_ lost: Lost, since commit: String) async throws -> Bool {
        for line in lost.lines {
            let letters = Canonical.letters(line.text.utf8)
            let item = Item(
                kind: .line, path: lost.change.path, line: line, numbers: [line.number],
                id: "+\(lost.change.path)\0\(line.number)", written: letters, letters: letters
            )
            guard case .there(let now) = try await follow(item, from: commit, to: target.oid),
                  now.altered == nil else { return false }
        }
        return true
    }

    /// The old spelling is there. The new one can have been there before that, and only the letters tell the two apart.
    private func oldSpelling(_ lost: Lost, paths: Set<String>, history: [HistoryCommit]) -> Verdict {
        let new = Set(lost.lines.map(\.text)).subtracting(lost.group.removed.map(\.text))
        func net(_ file: DiffFile) -> Int {
            file.hunks.lazy.flatMap(\.lines).filter { new.contains($0.text) }.reduce(0) { $0 + ($1.kind == .addition ? 1 : $1.kind == .deletion ? -1 : 0) }
        }
        guard !new.isEmpty, let back = Self.newest(history, touching: paths, where: { net($0) < 0 }),
              Self.newest(Array(history[(back.index + 1)...]), touching: paths, where: { net($0) > 0 }) != nil else { return Verdict(reason: "") }
        if back.commit.isMerge { return Verdict(status: .missing, reason: "Merge \(back.commit.title) wrote the old version over it.", commit: back.commit) }
        return Self.takenBack(back.commit) ?? Verdict(status: .changedLater, reason: "Commit \(back.commit.title) wrote it the old way again.", commit: back.commit)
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
    func explainEdit(_ commit: HistoryCommit, _ file: DiffFile, lost: Lost, segment: Segment) async throws -> Verdict {
        if let branch = try await staleBranch(with: file.newBlobOID, at: file.path, since: commit, segment: segment) {
            return Verdict(
                status: .missing, reason: "Commit \(commit.title) took this file from \(branch), which never had these lines.", commit: commit, isOldCopy: true
            )
        }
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
        if let verdict = try await undoing(commit, file, lost: lost, isReplaced: Self.isAnswered(lost.lines, keys: keys, in: hunks)) { return verdict }
        if lost.mostWasFound {
            return Verdict(status: .changedLater, reason: "Commit \(commit.title) edited this part.", commit: commit)
        }
        if file.isDeletedFile {
            return Verdict(status: .changedLater, reason: "Commit \(commit.title) deleted this file.", commit: commit)
        }
        // Whoever makes a commit on top of the finished work has seen it.
        if segment.canBeFollowed {
            return Verdict(
                status: .changedLater, reason: "Commit \(commit.title) \(replacement.isEmpty ? "removed" : "replaced") these lines.", commit: commit
            )
        }
        if replacement.isEmpty {
            return Verdict(status: .unclear, reason: "Commit \(commit.title) removed these lines and does not say why.", commit: commit, isKnown: true)
        }
        let words = Canonical.words(lost.lines.map(\.text))
        let kept = words.intersection(Canonical.words(replacement.map(\.text)))
        if kept.count * 10 < words.count * 3 {
            return Verdict(status: .unclear, reason: "Commit \(commit.title) replaced these lines with something different.", commit: commit, isKnown: true)
        }
        return Verdict(status: .changedLater, reason: "Commit \(commit.title) edited these lines.", commit: commit)
    }

    /// Whether the new text in these places stands for these lines, and not for others that were changed next to them.
    private static func isAnswered(_ lines: [ChangeGroup.Line], keys: Set<[UInt8]>, in hunks: [DiffHunk]) -> Bool {
        let own = lines.map { pieces(of: $0.text) }
        return hunks.contains { hunk in
            let others = Self.lines(.deletion, of: [hunk]).filter { line in !keys.contains(line.key) && !lines.contains { $0.key == line.key } }.map { pieces(of: $0.text) }
            return Self.lines(.addition, of: [hunk]).contains { line in
                let words = pieces(of: line.text)
                func most(_ texts: [Set<String>]) -> Int { texts.map { $0.intersection(words).count }.max() ?? 0 }
                return others.isEmpty || most(own) >= most(others)
            }
        }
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
    private func undoing(_ commit: HistoryCommit, _ file: DiffFile, lost: Lost, isReplaced: Bool = false) async throws -> Verdict? {
        guard !file.isDeletedFile, !file.isNewFile, !lost.change.isAdded else { return nil }
        let texts = try await files([lost.change.oldOID, lost.change.newOID, file.oldBlobOID, file.newBlobOID])
        guard let before = texts[lost.change.oldOID], let tip = texts[lost.change.newOID],
              let previous = texts[file.oldBlobOID], let after = texts[file.newBlobOID] else { return nil }
        let added = tip.counts.keys.filter { Canonical.isSignificant($0) && before.countWrapped($0) == 0 && previous.countWrapped($0) > 0 }
        let removed = before.counts.keys.filter { Canonical.isSignificant($0) && tip.countWrapped($0) == 0 && previous.countWrapped($0) == 0 }
        guard added.allSatisfy({ after.countWrapped($0) == 0 }), removed.allSatisfy({ after.countWrapped($0) > 0 }) else { return nil }
        // Something new in the place of lines that were only added is a new version of them. An old copy has nothing there.
        if removed.isEmpty, isReplaced { return nil }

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
                commit: commit, restoresOldText: !removed.isEmpty, isKnown: true
            )
        }
        return Verdict(
            status: .missing,
            reason: "Commit \(commit.title) put this file back to its old text while changing something else, and does not mention it. That is what overwriting a file with an old copy looks like.",
            commit: commit, isOldCopy: true, restoresOldText: !removed.isEmpty
        )
    }

    /// An import that goes away was no longer needed. If it was, the program no longer builds.
    static func isImport(_ line: String) -> Bool {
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
            // A mode change did not supply the text. A copy descended from
            // this edit inherited it and cannot have caused it either.
            guard change.oldOID != change.newOID, try await mergeBase(commit.oid, rival.tip) != commit.oid else { continue }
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
            if Self.newest(try await own(commit, paths: Array(paths)), touching: paths, where: { Self.net(of: keys, in: $0) > 0 }) == nil {
                return weak(Verdict(status: .missing, reason: "Merge \(commit.title) brought back lines that this change had removed.", commit: commit))
            }
            return Verdict(status: .changedLater, reason: "Merge \(commit.title) added these lines again.", commit: commit)
        }
        return try await explainReturn(commit, back.file, lost: lost)
    }

    /// An ordinary commit brought back lines that the work had taken out.
    func explainReturn(_ commit: HistoryCommit, _ file: DiffFile, lost: Lost) async throws -> Verdict {
        if Self.announcesRemoval(commit) {
            return Verdict(status: .changedLater, reason: "Commit \(commit.title) took it back.", commit: commit, isAnnounced: true)
        }
        if let verdict = try await undoing(commit, file, lost: lost) { return verdict }
        return Verdict(status: .unclear, reason: "Commit \(commit.title) added these lines again and does not say why.", commit: commit, isKnown: true)
    }

    /// The commits that a merge brought in, with what they changed in these files.
    private func own(_ merge: HistoryCommit, paths: [String]) async throws -> [HistoryCommit] {
        let side = merge.parents[1]
        let range = try await mergeBase(merge.parents[0], side).map { "\($0)..\(side)" } ?? side
        return try await history([range], options: ["--no-merges", "-U0"], paths: paths)
    }

    // MARK: - Files as a whole

    /// The commit that undid it on purpose. A merge only passes on what the commits on its other side did.
    private func takenBack(by commit: HistoryCommit, _ path: String, where undoes: (DiffFile) -> Bool) async throws -> Verdict? {
        guard commit.isMerge, !Self.announcesRemoval(commit) else { return Self.takenBack(commit) }
        return try await own(commit, paths: [path]).first { Self.oneFile($0.files.filter { $0.path == path }).map(undoes) == true }.flatMap(Self.takenBack)
    }

    /// Git writes down a file that becomes a link as a deleted one and a new one.
    private static func oneFile(_ files: [DiffFile]) -> DiffFile? {
        guard files.count == 2, let old = files.first(where: \.isDeletedFile), let new = files.first(where: \.isNewFile) else { return files.first }
        return DiffFile(
            id: new.id, path: new.path, layer: new.layer, status: .modified, oldBlobOID: old.oldBlobOID, newBlobOID: new.newBlobOID, hunks: old.hunks + new.hunks
        )
    }

    private func judgeWholeFile(_ lost: Lost, kind: LandedChangeKind, history: [HistoryCommit], segment: Segment) async throws -> Verdict {
        let change = lost.change
        let entry = targetTree[change.path]
        let touching = history.enumerated().compactMap { index, commit in
            Self.oneFile(commit.files.filter { $0.path == change.path }).map { (index: index, commit: commit, file: $0) }
        }
        switch kind {
        case .mode:
            let arrived = touching.first { $0.file.newMode == change.newMode && ($0.file.changedModes != nil || $0.file.isNewFile) }
            if arrived != nil, let later = touching.first(where: { $0.file.changedModes?.old == change.newMode })?.commit {
                if let back = try await takenBack(by: later, change.path, where: { $0.changedModes?.old == change.newMode }) { return back }
                if later.isMerge, try await !own(later, paths: [change.path]).contains(where: { $0.files.contains { $0.changedModes?.old == change.newMode } }) {
                    return Verdict(status: .missing, reason: "Merge \(later.title) put the old permissions back.", commit: later)
                }
                return Verdict(status: .changedLater, reason: "Commit \(later.title) changed the permissions again.", commit: later)
            }
            return Verdict(reason: "\(targetName) has other permissions there.")

        case .rename:
            if let later = touching.first(where: { $0.file.isDeletedFile }) {
                if let back = try await takenBack(by: later.commit, change.path, where: \.isDeletedFile) { return back }
                return Verdict(status: .unclear, reason: "Commit \(later.commit.title) moved it back or deleted it.", commit: later.commit)
            }
            return Verdict(reason: "\(targetName) still has the file under its old name.")

        case .deletedFile:
            guard let entry else { return Verdict(status: .landed, reason: "") }
            if let deleted = touching.first(where: { $0.file.isDeletedFile }), let back = touching.first, back.index < deleted.index {
                if back.commit.isMerge { return Verdict(status: .missing, reason: "Merge \(back.commit.title) brought back a file that this change had deleted.", commit: back.commit) }
                if let verdict = Self.takenBack(back.commit) { return verdict }
                let isOther = back.file.newBlobOID != change.oldOID
                return Verdict(
                    status: isOther ? .changedLater : .unclear, reason: "Commit \(back.commit.title) added \(isOther ? "another file under this name" : "this file again").",
                    commit: back.commit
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
            if let back = try await takenBack(by: later.commit, change.path, where: { $0.oldBlobOID == change.newOID }) { return back }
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
                let known = try await own(later.commit, paths: [change.path])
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
