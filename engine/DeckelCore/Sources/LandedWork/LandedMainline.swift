import DeckelModel
import Foundation
import GitWorkspace

extension LandedRun {
    /// Work that was committed on the target and then taken away by a merge, a rebase or an old copy of the file.
    /// Ordinary later edits are not reported here, because nobody asked about every line that ever changed, and
    /// neither are lines that a later commit simply took out: on a main branch that is everyday work.
    func mainlineLosses(in commits: [HistoryCommit]) async throws -> [(HistoryCommit, ChangeResult)] {
        var restored: Set<Int> = []
        let names = Set(commits.flatMap { $0.files.map(\.path) }).filter { targetTree[$0].map { $0.size <= Self.maxTextBytes && $0.mode != "160000" } ?? false }
        let current = try await files(names.compactMap { targetTree[$0]?.oid })
        var found: [(HistoryCommit, ChangeResult)] = []
        for (index, commit) in commits.enumerated() where !commit.isMerge && index > 0 && !commit.parents.isEmpty {
            try git.checkTime()
            let segment = Segment(
                sourceID: "target", base: commit.parents[0], tip: commit.oid, relation: .branch, fork: commit.parents[0], commits: "\(commit.oid)^!"
            )
            var results: [ChangeResult] = []
            for file in commit.files where !file.isBinary && !file.isDeletedFile && file.newBlobOID != targetTree[file.path]?.oid {
                if DiffParser.isLockfile(path: file.path) { continue }
                var text = targetTree[file.path].flatMap { current[$0.oid] }
                if targetTree[file.path] == nil,
                   let renamed = try await rawChanges(commit.oid, target.oid).first(where: { $0.oldPath == file.path }), targetTree[renamed.path] != nil {
                    text = try await files([renamed.newOID])[renamed.newOID]
                }
                for hunk in file.hunks {
                    // New line breaks alone are no work that a merge could throw away.
                    guard let group = ChangeGroup.split(hunk).first, !group.isLayout else { continue }
                    let replaced = Set(group.removed.map(\.key))
                    let absent = group.added.filter { $0.isSignificant && !replaced.contains($0.key) && (text?.countWrapped($0.key) ?? 0) == 0 }
                    let gone = Self.withoutRewrapped(absent, of: group.added) { text?.places(of: $0).isEmpty == false }
                    guard gone.contains(where: { Canonical.isDistinctive($0.key) }) else { continue }
                    let keys = Set(gone.map(\.key))
                    // Most lines were edited by ordinary commits. Only the suspicious ones deserve a closer look.
                    guard let removal = Self.newest(Array(commits[..<index]), touching: [file.path], where: { Self.net(of: keys, in: $0) < 0 }) else { continue }
                    if !removal.commit.isMerge, Self.announcesRemoval(removal.commit) { continue }
                    let change = RawChange(
                        path: file.path, oldMode: file.isNewFile ? "000000" : "100644", newMode: "100644", oldOID: file.oldBlobOID, newOID: file.newBlobOID
                    )
                    var lost = Lost(change: change, targetPath: targetTree[file.path] == nil ? nil : file.path, group: group, lines: gone)
                    lost.mostWasFound = gone.count * 2 <= group.added.filter(\.isSignificant).count
                    if let hit = try await findElsewhere(lost.keys, since: commit.parents[0], except: file.path) {
                        lost.lines.removeAll { hit.found.contains($0.key) }
                        if lost.lines.isEmpty { continue }
                        lost.mostWasFound = true
                    }
                    let verdict = try await explainRemoval(removal.commit, removal.file, lost: lost, segment: segment)
                    guard let status = verdict.status else { continue }
                    let missing = verdict.only ?? Set(lost.lines.map(\.number))
                    var result = ChangeResult(path: file.path, kind: file.isNewFile ? .newFile : .text, status: status, reason: verdict.reason, later: verdict.commit)
                    result.isOldCopy = verdict.isOldCopy
                    result.isAnnounced = verdict.isAnnounced
                    if verdict.restoresOldText { restored.insert(found.count + results.count) }
                    result.header = hunk.header
                    result.lines = group.removed.map { LandedLine(kind: .removed, text: $0.text, isMissing: false) }
                        + group.added.map { LandedLine(kind: .added, text: $0.text, isMissing: missing.contains($0.number)) }
                    result.count = missing.count
                    result.omittedLines = max(0, result.lines.count - Self.shownLines)
                    result.lines = Array(result.lines.prefix(Self.shownLines))
                    result.keys = Set(lost.keys.map { "+\(file.path)\0\(String(decoding: $0, as: UTF8.self))" })
                    result.introducedBy = commit
                    results.append(result)
                }
            }
            found += results.map { (commit, $0) }
        }
        let judged = spreadOldCopies(found.map { $0.1 })
        var losses: [(HistoryCommit, ChangeResult)] = []
        for (index, result) in judged.enumerated() {
            var result = result
            if result.isOldCopy || result.status == .unclear {
                // An old copy undoes everything that came after it. One undone commit alone can be a change of mind.
                let undone = Set(judged.indices.filter { judged[$0].isOldCopy && judged[$0].later?.oid == result.later?.oid }.map { found[$0].0.oid })
                if !result.isOldCopy || undone.count < 2 {
                    let isRestored = restored.contains(index)
                    guard result.isOldCopy || isRestored else { continue }
                    result.status = .unclear
                    result.reason = "Commit \(result.later?.title ?? "") \(isRestored ? "put the old text back" : "removed these lines while changing something else") and does not say why."
                }
            }
            if result.status == .missing || result.status == .unclear { losses.append((found[index].0, result)) }
        }
        return losses
    }

    /// Leaves out what a live branch or worktree still has. It is reported there.
    func withoutKept(_ results: [ChangeResult], segment: Segment) async throws -> [ChangeResult] {
        let current: String?
        switch segment.relation {
        case .dropped: current = nil
        case .checkpoint(let state): current = state
        default: return results
        }
        var kept: [ChangeResult] = []
        for result in results {
            guard result.status != .landed else { continue }
            let keys = Set(result.lines.filter { $0.isMissing && $0.kind == .added }.map { Canonical.line($0.text) })
            if let wanted = segment.onlyLines, wanted[result.path]?.isDisjoint(with: keys) ?? true { continue }
            var isKept = false
            for tip in liveTips where !isKept {
                if keys.isEmpty {
                    // Whole files and removed lines: the same version of the file is enough.
                    let theirs = try await cachedLine(["rev-parse", "--verify", "-q", "\(tip):\(result.path)"])
                    let ours = try await cachedLine(["rev-parse", "--verify", "-q", "\(segment.tip):\(result.path)"])
                    isKept = theirs == ours
                } else if let text = try await file(result.path, in: tip) {
                    isKept = keys.allSatisfy { text.countWrapped($0) > 0 }
                }
            }
            if isKept { continue }
            // An earlier draft that the same worktree replaced with something else is not finished work.
            if let current, !keys.isEmpty, try await wasReplaced(result, keys: keys, in: current, segment: segment) { continue }
            kept.append(result)
        }
        return kept
    }

    private func wasReplaced(_ result: ChangeResult, keys: Set<[UInt8]>, in current: String, segment: Segment) async throws -> Bool {
        let files = try await git.diff(segment.tip, current, options: ["-U0", "--no-renames"], paths: [result.path])
        let old = Set(result.lines.filter { $0.kind == .removed }.map { Canonical.line($0.text) })
        return files.contains { file in
            Self.hunks(of: file, removing: keys).contains { hunk in
                Self.lines(.addition, of: [hunk]).contains { !old.contains($0.key) }
            }
        }
    }
}
