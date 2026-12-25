import Foundation

// MARK: - Landed Check

/// Where one finished change stands compared with the target branch. The order is the order of urgency.
public enum LandedStatus: String, Codable, Sendable, CaseIterable, Hashable, Comparable {
    /// The work was merged, or was once part of a branch, and the target does not have it.
    case missing
    /// Only in working files or in a stash.
    case uncommitted
    /// On a branch that was not merged.
    case neverMerged
    /// The target differs and the history does not say whether that was meant.
    case unclear
    /// It reached the target, and a later commit edited or removed it.
    case changedLater
    /// The target has it, also when it was squashed, rebased, moved or reformatted.
    case landed

    private var rank: Int { Self.allCases.firstIndex(of: self) ?? 0 }

    public static func < (lhs: LandedStatus, rhs: LandedStatus) -> Bool { lhs.rank < rhs.rank }

    /// True when this alone means that not all work is in the target.
    public var isOutstanding: Bool { self <= .neverMerged }

    public func label(target: String) -> String {
        switch self {
        case .missing: return "Not found in \(target)"
        case .uncommitted: return "Not committed"
        case .neverMerged: return "Never merged"
        case .unclear: return "Not certain"
        case .changedLater: return "Landed, changed later"
        case .landed: return "Landed"
        }
    }
}

public struct LandedCounts: Codable, Sendable, Hashable {
    public private(set) var missing = 0
    public private(set) var uncommitted = 0
    public private(set) var neverMerged = 0
    public private(set) var unclear = 0
    public private(set) var changedLater = 0
    public private(set) var landed = 0

    public init() {}

    public var outstanding: Int { missing + uncommitted + neverMerged }
    public var total: Int { outstanding + unclear + changedLater + landed }

    public subscript(status: LandedStatus) -> Int {
        get {
            switch status {
            case .missing: return missing
            case .uncommitted: return uncommitted
            case .neverMerged: return neverMerged
            case .unclear: return unclear
            case .changedLater: return changedLater
            case .landed: return landed
            }
        }
        set {
            switch status {
            case .missing: missing = newValue
            case .uncommitted: uncommitted = newValue
            case .neverMerged: neverMerged = newValue
            case .unclear: unclear = newValue
            case .changedLater: changedLater = newValue
            case .landed: landed = newValue
            }
        }
    }
}

public struct LandedCommit: Codable, Sendable, Hashable {
    public let oid: String
    public let subject: String
    public let author: String
    public let date: Date

    public var short: String { String(oid.prefix(8)) }

    public init(oid: String, subject: String, author: String, date: Date) {
        self.oid = oid
        self.subject = subject
        self.author = author
        self.date = date
    }
}

public enum LandedSourceKind: String, Codable, Sendable, Hashable {
    case worktree
    case branch
    /// A branch that only its merge commit still remembers.
    case mergedBranch
    /// Commits that a rebase, a reset or a deleted branch left behind.
    case droppedCommits
    case checkpoint
    case stash
    /// Commits made on the target itself, for example squash merges.
    case targetCommits
}

/// One place where finished work was found.
public struct LandedSource: Identifiable, Codable, Sendable, Hashable {
    public let id: String
    public let name: String
    public let kind: LandedSourceKind
    public let agent: AgentKind?
    public let worktreePath: String?
    public let tipOID: String?
    public var counts: LandedCounts
    /// False when the time limit, a size limit or missing history kept part of it from being compared.
    public var isComplete: Bool
    public var note: String?

    /// The most urgent result found here.
    public var status: LandedStatus {
        LandedStatus.allCases.first { counts[$0] > 0 } ?? .landed
    }

    public init(
        id: String, name: String, kind: LandedSourceKind, agent: AgentKind? = nil, worktreePath: String? = nil,
        tipOID: String? = nil, counts: LandedCounts = LandedCounts(), isComplete: Bool = true, note: String? = nil
    ) {
        self.id = id
        self.name = name
        self.kind = kind
        self.agent = agent
        self.worktreePath = worktreePath
        self.tipOID = tipOID
        self.counts = counts
        self.isComplete = isComplete
        self.note = note
    }
}

public enum LandedChangeKind: String, Codable, Sendable, Hashable {
    case text
    case newFile
    case deletedLines
    case deletedFile
    case rename
    case mode
    case binary
    case submodule
}

public struct LandedLine: Codable, Sendable, Hashable {
    public enum Kind: String, Codable, Sendable, Hashable {
        case context
        case added
        case removed
    }

    public let kind: Kind
    public let text: String
    /// True for the lines that the result is about.
    public let isMissing: Bool

    public init(kind: Kind, text: String, isMissing: Bool) {
        self.kind = kind
        self.text = text
        self.isMissing = isMissing
    }

    public var marker: String {
        switch kind {
        case .context: return " "
        case .added: return "+"
        case .removed: return "-"
        }
    }
}

/// One change that is not simply "landed".
public struct LandedFinding: Identifiable, Codable, Sendable, Hashable {
    public let id: String
    public var status: LandedStatus
    public let sourceID: String
    public let sourceName: String
    public let agent: AgentKind?
    public let worktreePath: String?
    public let path: String
    public let kind: LandedChangeKind
    public let header: String
    public let lines: [LandedLine]
    public let omittedLines: Int
    /// How many lines this is about, with those that are left out above. 0 for a change to a file as a whole.
    public let count: Int
    /// Why Deckel says so, in one or two plain sentences.
    public var reason: String
    /// Where the change can still be found.
    public let lastSeen: String
    public let lastSeenCommit: LandedCommit?
    /// The commit on the way to the target that changed, replaced or left out this work.
    public var laterCommit: LandedCommit?
    /// Other places that hold the same change.
    public var alsoIn: [String]
    /// It had arrived, and the later commit is a revert.
    public var isTakenBack: Bool?

    /// The target does not have it any more, or never had it.
    public var isGone: Bool { status == .missing || isTakenBack == true }

    public init(
        id: String, status: LandedStatus, sourceID: String, sourceName: String, agent: AgentKind?, worktreePath: String?,
        path: String, kind: LandedChangeKind, header: String, lines: [LandedLine], omittedLines: Int, reason: String,
        lastSeen: String, lastSeenCommit: LandedCommit?, laterCommit: LandedCommit?, alsoIn: [String] = [], count: Int = 0,
        isTakenBack: Bool? = nil
    ) {
        self.id = id
        self.status = status
        self.sourceID = sourceID
        self.sourceName = sourceName
        self.agent = agent
        self.worktreePath = worktreePath
        self.path = path
        self.kind = kind
        self.header = header
        self.lines = lines
        self.omittedLines = omittedLines
        self.count = count
        self.reason = reason
        self.lastSeen = lastSeen
        self.lastSeenCommit = lastSeenCommit
        self.laterCommit = laterCommit
        self.alsoIn = alsoIn
        self.isTakenBack = isTakenBack
    }
}

public struct LandedReport: Codable, Sendable, Hashable {
    public let repositoryName: String
    public let repositoryPath: String
    public let target: String
    public let targetCommit: LandedCommit
    public let checkedAt: Date
    public let durationSeconds: Double
    public let isComplete: Bool
    /// Limits of this run and anything that could make a result misleading.
    public let notes: [String]
    public let counts: LandedCounts
    public let sources: [LandedSource]
    /// Most urgent first. Landed changes are only counted.
    public let findings: [LandedFinding]

    /// True when every change was compared and none is outstanding.
    public var everythingLanded: Bool { isComplete && counts.outstanding == 0 }

    public init(
        repositoryName: String, repositoryPath: String, target: String, targetCommit: LandedCommit, checkedAt: Date,
        durationSeconds: Double, isComplete: Bool, notes: [String], counts: LandedCounts, sources: [LandedSource],
        findings: [LandedFinding]
    ) {
        self.repositoryName = repositoryName
        self.repositoryPath = repositoryPath
        self.target = target
        self.targetCommit = targetCommit
        self.checkedAt = checkedAt
        self.durationSeconds = durationSeconds
        self.isComplete = isComplete
        self.notes = notes
        self.counts = counts
        self.sources = sources
        self.findings = findings
    }
}
