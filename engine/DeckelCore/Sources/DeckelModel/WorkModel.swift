import Foundation

// MARK: - Where Work Comes From

/// The commits behind one place that the landed check found, and the commit that brought them into the target.
public struct WorkOrigin: Codable, Sendable, Hashable {
    /// Commits made for this work, without merges.
    public let commitCount: Int
    public let first: LandedCommit?
    public let last: LandedCommit?
    /// The merge, or the squash commit. Nil when the work is not in the target, or when Git does not say how it got there.
    public let landedBy: LandedCommit?

    public init(commitCount: Int = 0, first: LandedCommit? = nil, last: LandedCommit? = nil, landedBy: LandedCommit? = nil) {
        self.commitCount = commitCount
        self.first = first
        self.last = last
        self.landedBy = landedBy
    }
}

public struct WorkHistory: Codable, Sendable, Hashable {
    /// By the id of the source in the landed report.
    public let origins: [String: WorkOrigin]
    /// Commits made on the target itself, newest first. Squash commits of a branch that is still there are left out.
    public let directCommits: [LandedCommit]
    /// The newest merge into the target.
    public let lastMerge: LandedCommit?

    public init(origins: [String: WorkOrigin] = [:], directCommits: [LandedCommit] = [], lastMerge: LandedCommit? = nil) {
        self.origins = origins
        self.directCommits = directCommits
        self.lastMerge = lastMerge
    }
}

/// A branch that is not merged, commit by commit, and what merging it would do.
public struct BranchDetail: Codable, Sendable, Hashable {
    public struct Commit: Codable, Sendable, Hashable, Identifiable {
        public var id: String { commit.oid }
        public let commit: LandedCommit
        public let additions: Int
        public let deletions: Int

        public init(commit: LandedCommit, additions: Int, deletions: Int) {
            self.commit = commit
            self.additions = additions
            self.deletions = deletions
        }
    }

    public enum Merge: Codable, Sendable, Hashable {
        case clean
        case conflict(paths: [String])
        /// Git could not try it.
        case unknown
    }

    /// Newest first.
    public let commits: [Commit]
    /// Difference between the branch and the commit it started from.
    public let additions: Int
    public let deletions: Int
    /// Commits the target got since the branch started.
    public let targetAhead: Int
    public let merge: Merge

    public init(commits: [Commit], additions: Int, deletions: Int, targetAhead: Int, merge: Merge) {
        self.commits = commits
        self.additions = additions
        self.deletions = deletions
        self.targetAhead = targetAhead
        self.merge = merge
    }
}

// MARK: - Clashes

/// The places where two worktrees change the same lines, with the text of both.
public struct ClashDetail: Codable, Sendable, Hashable {
    public struct Place: Codable, Sendable, Hashable, Identifiable {
        public let id: Int
        public let path: String
        /// Up to three lines that both sides have, just before the clash.
        public let before: [String]
        /// What both sides started from.
        public let base: [String]
        public let first: [String]
        public let second: [String]
        public let after: [String]
        /// Line number of the first line in `before`, in the file of each side. Nil when it cannot be told.
        public let firstStart: Int?
        public let secondStart: Int?

        public init(id: Int, path: String, before: [String], base: [String] = [], first: [String], second: [String], after: [String], firstStart: Int?, secondStart: Int?) {
            self.id = id
            self.path = path
            self.before = before
            self.base = base
            self.first = first
            self.second = second
            self.after = after
            self.firstStart = firstStart
            self.secondStart = secondStart
        }
    }

    public let places: [Place]
    /// Files that clash as a whole, for example because one side deleted them.
    public let wholeFiles: [String]

    public var isEmpty: Bool { places.isEmpty && wholeFiles.isEmpty }

    public init(places: [Place], wholeFiles: [String]) {
        self.places = places
        self.wholeFiles = wholeFiles
    }
}
