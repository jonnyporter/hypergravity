import DeckelModel
import Foundation
import GitWorkspace

/// Lines that the work only put into another order.
///
/// A diff can tell the same swap in two ways: the first line went down, or the second one went up. The way back is often
/// told the other way round, and then nothing seems to have happened to the line that is looked for. So the place is read as
/// a whole here: its lines are in the new order, or they are in the old one again.
struct Reordering: Sendable {
    /// The lines of that place before the work and after it.
    var old: [[UInt8]], new: [[UInt8]]
    /// How often the file had them in this order then.
    var oldCount: Int, newCount: Int
    /// Those that moved, with their numbers in the work.
    var lines: [ChangeGroup.Line]
    /// The lines of the work around that place.
    var edges: [Int]

    private static let mostLines = 200

    func isThere(in file: CanonicalFile) -> Bool { file.count(of: new) >= newCount }
    func isUndone(in file: CanonicalFile) -> Bool { !isThere(in: file) && file.count(of: old) >= oldCount }

    func covers(_ group: ChangeGroup) -> Bool {
        edges[0] < group.position && group.position <= edges[1] || group.added.contains { line in lines.contains { $0.number == line.number } }
    }

    /// Lines that one part of the patch takes out and another one puts in.
    private static func moves(in groups: [ChangeGroup]) -> (taken: [[UInt8]: [Int]], put: [ChangeGroup.Line]) {
        var taken: [[UInt8]: [Int]] = [:], put: [ChangeGroup.Line] = []
        for group in groups {
            let removed = Set(group.removed.map(\.key)), added = Set(group.added.map(\.key))
            for line in group.removed where line.isSignificant && !added.contains(line.key) { taken[line.key, default: []].append(line.number) }
            put += group.added.filter { $0.isSignificant && !removed.contains($0.key) }
        }
        return (taken, put.filter { taken[$0.key] != nil })
    }

    static func areLikely(in patch: DiffFile) -> Bool { !moves(in: patch.hunks.flatMap(ChangeGroup.split)).put.isEmpty }

    static func all(in patch: DiffFile, from old: CanonicalFile, to new: CanonicalFile) -> [Reordering] {
        let groups = patch.hunks.flatMap(ChangeGroup.split), map = LineMap(groups), moves = moves(in: groups)
        var places: [(edges: [Int], lines: [ChangeGroup.Line])] = []
        for line in moves.put {
            // The nearest place that it can come from.
            let origins = (moves.taken[line.key] ?? []).map { map.edges([$0, $0]) }
            let around = origins.map { [min(line.number - 1, $0[0]), max(line.number + 1, $0[1])] }
            guard let edges = around.min(by: { $0[1] - $0[0] < $1[1] - $1[0] }), edges[1] - edges[0] <= mostLines else { continue }
            places.append((edges, [line]))
        }
        var result: [Reordering] = []
        func add(_ place: (edges: [Int], lines: [ChangeGroup.Line])) {
            let before = map.reversed.edges(place.edges)
            let (first, second) = (old.keys(between: before), new.keys(between: place.edges))
            guard first != second, first.count > 1, second.count > 1 else { return }
            result.append(Reordering(
                old: first, new: second, oldCount: old.count(of: first), newCount: new.count(of: second), lines: place.lines, edges: place.edges
            ))
        }
        var current: (edges: [Int], lines: [ChangeGroup.Line])?
        for place in places.sorted(by: { ($0.edges[0], $0.edges[1]) < ($1.edges[0], $1.edges[1]) }) {
            if let known = current, place.edges[0] < known.edges[1] - 1, max(known.edges[1], place.edges[1]) - known.edges[0] <= mostLines {
                current = ([known.edges[0], max(known.edges[1], place.edges[1])], known.lines + place.lines)
            } else {
                if let known = current { add(known) }
                current = place
            }
        }
        if let known = current { add(known) }
        return result
    }
}

extension CanonicalFile {
    /// The lines between two others, without blank ones and lone brackets.
    func keys(between edges: [Int]) -> [[UInt8]] {
        lines.indices.filter { lines[$0].isSignificant && edges[0] < lines[$0].number && lines[$0].number < edges[1] }.map(key)
    }

    /// How often these lines follow each other here. Blank ones and lone brackets between them do not matter.
    func count(of block: [[UInt8]]) -> Int {
        guard let first = block.first, let last = block.last, count(first) > 0, count(last) > 0 else { return 0 }
        let telling = lines.indices.filter { lines[$0].isSignificant }
        guard telling.count >= block.count else { return 0 }
        return (0...(telling.count - block.count)).count { start in block.indices.allSatisfy { key(telling[start + $0]) == block[$0] } }
    }
}

extension LandedRun {
    /// The places where the work changed the order. In a work with very many such files, only the first ones are looked at.
    func reorderings(in changes: [RawChange], _ patches: [String: DiffFile]) async throws -> [(path: String, order: Reordering)] {
        let moving = changes.filter { change in
            !change.isAdded && patches[change.path].map { !$0.isBinary && Reordering.areLikely(in: $0) } == true
        }.prefix(300)
        guard !moving.isEmpty else { return [] }
        let contents = try await files(moving.flatMap { [$0.oldOID, $0.newOID] })
        return moving.flatMap { change -> [(path: String, order: Reordering)] in
            guard let patch = patches[change.path], let old = contents[change.oldOID], let new = contents[change.newOID] else { return [] }
            return Reordering.all(in: patch, from: old, to: new).map { (change.path, $0) }
        }
    }

    /// Who put the lines back into their old order on the way from the finished work. Nil when nobody did, or when
    /// somebody put it right again.
    func undone(_ order: Reordering, at path: String, from start: String, to end: String, segment: Segment, depth: Int = 0) async throws -> Verdict? {
        var path = path, edits = try await self.edits(of: path, from: start, to: end), index = 0
        var result: Verdict?
        while index < edits.count {
            let edit = edits[index]
            index += 1
            var (old, new) = (edit.file.oldBlobOID, edit.file.newBlobOID)
            if edit.file.isDeletedFile {
                guard let raw = try await renamed(path, by: edit.step) else { return nil }
                (path, old, new) = (raw.path, raw.oldOID, raw.newOID)
                edits = try await self.edits(of: path, from: start, to: end).filter { $0.position > edit.position }
                index = 0
            }
            guard let before = try await text(old), let after = try await text(new) else { continue }
            if result != nil {
                if order.isThere(in: after) { result = nil }
            } else if order.isThere(in: before), order.isUndone(in: after) {
                result = try await verdict(on: order, at: path, blob: new, by: edit, from: start, segment: segment, depth: depth)
            }
        }
        return result
    }

    private func verdict(
        on order: Reordering, at path: String, blob: String, by edit: Edit, from start: String, segment: Segment, depth: Int
    ) async throws -> Verdict {
        let commit = edit.commit, step = edit.step
        guard !step.others.isEmpty else {
            if let branch = try await staleBranch(with: blob, at: path, since: commit, segment: segment), !Self.announcesRemoval(commit) {
                return Verdict(status: .missing, reason: "Commit \(commit.title) took this file from \(branch), which never had this version.", commit: commit, isOldCopy: true)
            }
            return Self.takenBack(commit) ?? Verdict(status: .changedLater, reason: "Commit \(commit.title) put these lines into their old order.", commit: commit)
        }
        let members = try await route(from: start, to: step.oid)?.members ?? []
        for side in step.others {
            if members.contains(side), depth < 20, let known = try await undone(order, at: path, from: start, to: side, segment: segment, depth: depth + 1) { return known }
            var hadIt = members.contains(side)
            if !hadIt, let there = try await cachedLine(["rev-parse", "--verify", "-q", "\(side):\(path)"]), let text = try await text(there) { hadIt = order.isThere(in: text) }
            if hadIt {
                return Verdict(status: .changedLater, reason: "Merge \(commit.title) put these lines into their old order. Both sides had the new one.", commit: commit)
            }
        }
        if case .merged(let landing) = segment.relation, landing.oid == commit.oid {
            return Verdict(reason: "\(targetName) still has these lines in their old order.", commit: commit)
        }
        return Verdict(status: .missing, reason: "Merge \(commit.title) put these lines back into their old order.", commit: commit)
    }

    /// The same for work that no merge brought in, by what the commits of the target did.
    func judge(_ order: Reordering, paths: Set<String>, history: [HistoryCommit]) async throws -> Verdict {
        for commit in history {
            for file in commit.files where paths.contains(file.path) && !file.isNewFile && !file.isDeletedFile {
                guard let before = try await text(file.oldBlobOID), let after = try await text(file.newBlobOID),
                      order.isThere(in: before), order.isUndone(in: after) else { continue }
                if commit.isMerge { return Verdict(status: .missing, reason: "Merge \(commit.title) put these lines back into their old order.", commit: commit) }
                return Self.takenBack(commit) ?? Verdict(status: .changedLater, reason: "Commit \(commit.title) put these lines into their old order.", commit: commit)
            }
        }
        return Verdict(reason: "\(targetName) has these lines in their old order.")
    }

    static func takenBack(_ commit: HistoryCommit) -> Verdict? {
        guard announcesRemoval(commit) else { return nil }
        return Verdict(status: .changedLater, reason: "Commit \(commit.title) took it back.", commit: commit, isAnnounced: true)
    }
}
