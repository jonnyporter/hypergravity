import DeckelCore
import Foundation

/// The name that a program outside sees, so with /private in front of /tmp and /var.
func realPath(_ path: String) -> String {
    guard let resolved = realpath(path, nil) else { return path }
    defer { free(resolved) }
    return String(cString: resolved)
}

struct FactsAnswer: Encodable, Sendable {
    struct File: Encodable, Sendable {
        var path: String
        var oldPath: String?
        var kind: FolderFacts.FileKind
        var added: Int?
        var removed: Int?
        var committed: Bool
    }

    /// New files in the thousands, from a build or an installation. They are in no other number.
    struct LeftOut: Encodable, Sendable {
        var files: Int
        var places: [String]

        init?(_ heaps: FileHeaps) {
            guard !heaps.isEmpty else { return nil }
            (files, places) = (heaps.count, heaps.folders.keys.sorted() + heaps.files.sorted().prefix(5))
        }
    }

    struct Landed: Encodable, Sendable {
        var state: Arrival.State
        var lines: Int
        var missing: Int
        /// Lines that arrived and were changed by something later.
        var changed: Int
        var lostIn: CommitAnswer?
        var at: Date?
        /// Where the work ended. The folder can be further on, with the work of others.
        var tip: String?
        var isComplete: Bool
    }

    var isRepo: Bool
    var root: String?
    /// The main folder of the repository, which is the same for all of its folders.
    var project: String?
    var branch: String?
    var isOwnFolder: Bool?
    var target: String?
    var targetTip: String?
    var tip: String?
    var tree: String?
    var base: String?
    var files: [File]?
    /// Files beyond the ones that are listed.
    var moreFiles: Int?
    var leftOut: LeftOut?
    var added: Int?
    var removed: Int?
    var openFiles: Int?
    var commits: Int?
    var ahead: Int?
    var behind: Int?
    var remote: String?
    var unpushed: Int?
    var clash: [String]?
    var sameFiles: [String]?
    var landed: Landed?
    /// What the checks said about exactly this content, without their output.
    var results: [ResultAnswer]?

    static let most = 2000

    init(isRepo: Bool) { self.isRepo = isRepo }

    init(_ facts: FolderFacts, of folder: Worktree) {
        self.init(isRepo: true)
        (root, project, branch, isOwnFolder) = (realPath(facts.root), folder.project, facts.branch, !folder.isMain)
        (target, targetTip, tip, tree, base) = (facts.target, facts.targetTip, facts.tip, facts.tree, facts.base)
        files = facts.files.prefix(Self.most).map {
            File(path: $0.path, oldPath: $0.oldPath, kind: $0.kind, added: $0.added, removed: $0.removed, committed: $0.isCommitted)
        }
        moreFiles = max(0, facts.files.count - Self.most)
        leftOut = LeftOut(facts.heaps)
        added = facts.files.reduce(0) { $0 + ($1.added ?? 0) }
        removed = facts.files.reduce(0) { $0 + ($1.removed ?? 0) }
        (openFiles, commits, ahead, behind) = (facts.openFiles, facts.commits, facts.ahead, facts.behind)
        (remote, unpushed, clash, sameFiles) = (facts.remote, facts.unpushed, facts.clash, facts.alsoChanged)
        landed = Landed(facts.arrival)
        landed?.tip = facts.end
    }
}

extension FactsAnswer.Landed {
    init(_ arrival: Arrival) {
        self.init(
            state: arrival.state, lines: arrival.lines, missing: arrival.missing, changed: arrival.changed, lostIn: arrival.lostIn.map { CommitAnswer($0) },
            at: arrival.arrivedWith?.date, isComplete: arrival.isComplete
        )
    }
}

private extension Worktree {
    var project: String {
        let common = URL(fileURLWithPath: commonDir)
        return realPath(isMain ? rootPath : common.lastPathComponent == ".git" ? common.deletingLastPathComponent().path : commonDir)
    }
}

struct TouchedAnswer: Encodable, Sendable {
    var isRepo: Bool
    var root: String?
    var tip: String?
    var files: [String]?
    var committed: [String]?
    var gone: [String]?
}

struct CommitAnswer: Encodable, Sendable {
    var commit: String
    var title: String
    var author: String
    var at: Date
    var added: Int?
    var removed: Int?

    init(_ commit: LandedCommit, added: Int? = nil, removed: Int? = nil) {
        (self.commit, title, author, at) = (commit.oid, commit.subject, commit.author, commit.date)
        (self.added, self.removed) = (added, removed)
    }
}

struct ClashesAnswer: Encodable, Sendable {
    enum Kind: String, Encodable { case lines, sameFile = "same_file" }

    struct Clash: Encodable, Sendable {
        var id: String
        var a: String
        var b: String
        var files: [String]
        var kind: Kind
        /// Files that both changed as well, in other lines.
        var sameFiles: [String]
    }

    var clashes: [Clash]
}

struct ClashAnswer: Encodable, Sendable {
    var places: [ClashDetail.Place]
    var wholeFiles: [String]
}

extension Engine {
    func facts(_ question: Question) async throws -> Answer {
        let deadline = Date().addingTimeInterval(question.seconds ?? 30)
        let path = try question.place()
        let folder: FolderReading
        do {
            folder = try await core.git.folder(at: path)
        } catch DeckelError.notAGitRepository {
            return FactsAnswer(isRepo: false)
        }
        let range = WorkRange(tip: question.tip, start: question.from, paths: question.files.map(Set.init))
        var facts: FolderFacts
        do {
            facts = try await core.landed.facts(of: folder, target: question.target, range: range, timeLimitSeconds: max(0.2, deadline.timeIntervalSinceNow))
        } catch DeckelError.invalidPath where question.tip != nil {
            throw Trouble("Git does not have this commit any more.", .noCommit)
        }

        let isMerging = range.tip == nil && !folder.merging.isEmpty
        let openPaths = range.paths.map(folder.openPaths.intersection) ?? folder.openPaths
        let hasOpenFiles = range.tip == nil && !openPaths.isEmpty
        if !isMerging, !hasOpenFiles {
            try await reconcileArrival(&facts, rangePaths: range.paths, deadline: deadline)
        }
        var answer = FactsAnswer(facts, of: folder.worktree)
        answer.results = try await core.gates.results(in: folder.worktree, for: facts.tree).map { ResultAnswer($0, withOutput: false) }
        return answer
    }

    func touched(_ question: Question) async throws -> Answer {
        let path = try question.place()
        let time = question.since.map { since in
            Date(timeIntervalSince1970: since)...(question.until.map { Date(timeIntervalSince1970: max(since, $0)) } ?? .distantFuture)
        }
        do {
            let found = try await core.git.touchedFiles(in: path, during: time, from: question.from)
            return TouchedAnswer(
                isRepo: true, root: realPath(found.root), tip: found.tip, files: found.files.sorted(), committed: found.committed.sorted(),
                gone: found.gone.sorted()
            )
        } catch DeckelError.notAGitRepository {
            return TouchedAnswer(isRepo: false)
        }
    }

    func clashes(_ question: Question) async throws -> Answer {
        var asked: [String: String] = [:]
        var folders: [String: [Worktree]] = [:]
        for path in question.paths ?? [] {
            // One that is gone, or not under Git, cannot clash.
            guard let folder = try? await core.git.folder(at: path).worktree, asked[folder.id] == nil else { continue }
            asked[folder.id] = path
            folders[folder.commonDir, default: []].append(folder)
        }
        let workspaces = folders.map { common, folders in
            Workspace(id: common, name: folders[0].name, watchedRootPath: folders[0].rootPath, commonGitDir: common, worktrees: folders)
        }
        let changed = question.changed.map { paths in Set(asked.filter { paths.contains($0.value) }.keys) }
        let found = await core.git.computeConflictRadar(workspaces: workspaces, changed: changed)
        return ClashesAnswer(clashes: found.compactMap { item in
            guard let a = asked[item.worktreeAID], let b = asked[item.worktreeBID], item.severity != .none else { return nil }
            return ClashesAnswer.Clash(
                id: "\(a)|\(b)", a: a, b: b, files: item.paths, kind: item.severity == .mergeConflict ? .lines : .sameFile,
                sameFiles: item.joinablePaths
            )
        })
    }

    func clash(_ question: Question) async throws -> Answer {
        let folder = try await core.git.folder(at: question.place()).worktree
        let other = try question.needed(question.other, "something to compare with")
        let side: ClashSide = other.hasPrefix("/") ? .folder(try await core.git.folder(at: Question.existing(other)).worktree) : .commit(other)
        guard let detail = try await core.git.clashDetail(of: folder, with: side) else {
            throw Trouble("Git could not compare the two.", .notComparable)
        }
        return ClashAnswer(places: detail.places, wholeFiles: detail.wholeFiles)
    }
}
