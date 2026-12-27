import Foundation

/// A test-guard finding comparing tests before and after the agent's changes.
struct GuardFinding: Codable, Equatable, Hashable, Identifiable, Sendable {
    let id: String
    let path: String
    var name: String
    var kind: String
    /// True blocks landing and auto-fix; false warns only.
    var clear: Bool
    var before: String
    var after: String
    var beforeLine: Int?
    var afterLine: Int?
    var fact: String

    var isWarning: Bool { clear || kind == "reversed" }
    var line: Int? { afterLine ?? beforeLine }

    enum CodingKeys: String, CodingKey {
        case id, path, name, kind, clear, before, after, fact
        case beforeLine = "before_line"
        case afterLine = "after_line"
    }

    init(
        id: String,
        path: String,
        name: String = "",
        kind: String = "",
        clear: Bool = false,
        before: String = "",
        after: String = "",
        beforeLine: Int? = nil,
        afterLine: Int? = nil,
        fact: String = ""
    ) {
        self.id = id
        self.path = path
        self.name = name
        self.kind = kind
        self.clear = clear
        self.before = before
        self.after = after
        self.beforeLine = beforeLine
        self.afterLine = afterLine
        self.fact = fact
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        path = try c.decode(String.self, forKey: .path)
        name = c.kindly(.name) ?? ""
        kind = c.kindly(.kind) ?? ""
        clear = c.kindly(.clear) ?? false
        before = c.kindly(.before) ?? ""
        after = c.kindly(.after) ?? ""
        beforeLine = c.kindly(.beforeLine)
        afterLine = c.kindly(.afterLine)
        fact = c.kindly(.fact) ?? ""
        id = c.kindly(.id) ?? "\(path):\(name):\(kind):\(beforeLine ?? 0):\(afterLine ?? 0)"
    }
}

/// What the deterministic read-first analyzer flagged in a diff.
struct ReadFirst: Codable, Equatable, Sendable {
    struct Fact: Codable, Equatable, Hashable, Sendable {
        var reason: String
        var weight: Int

        init(reason: String = "", weight: Int = 0) {
            self.reason = reason
            self.weight = weight
        }

        init(from decoder: Decoder) throws {
            let c = try decoder.container(keyedBy: CodingKeys.self)
            reason = c.kindly(.reason) ?? ""
            weight = c.kindly(.weight) ?? 0
        }
    }

    struct Place: Codable, Equatable, Hashable, Identifiable, Sendable {
        let path: String
        var first: Int
        var last: Int
        var reason: String
        var facts: [Fact]
        var weight: Int
        var side: String

        var id: String { "\(path):\(side):\(first)-\(last)" }

        init(
            path: String,
            first: Int = 1,
            last: Int = 1,
            reason: String = "",
            facts: [Fact] = [],
            weight: Int = 0,
            side: String = "head"
        ) {
            self.path = path
            self.first = first
            self.last = last
            self.reason = reason
            self.facts = facts
            self.weight = weight
            self.side = side
        }

        init(from decoder: Decoder) throws {
            let c = try decoder.container(keyedBy: CodingKeys.self)
            path = try c.decode(String.self, forKey: .path)
            first = c.kindly(.first) ?? 1
            last = c.kindly(.last) ?? first
            reason = c.kindly(.reason) ?? ""
            facts = c.kindly(all: .facts)
            weight = c.kindly(.weight) ?? 0
            side = c.kindly(.side) ?? "head"
        }
    }

    struct Folded: Codable, Equatable, Hashable, Identifiable, Sendable {
        let path: String
        var lines: Int
        var why: String
        var detail: String

        var id: String { "\(path):\(why):\(lines):\(detail)" }

        init(path: String, lines: Int = 0, why: String = "", detail: String = "") {
            self.path = path
            self.lines = lines
            self.why = why
            self.detail = detail
        }

        init(from decoder: Decoder) throws {
            let c = try decoder.container(keyedBy: CodingKeys.self)
            path = try c.decode(String.self, forKey: .path)
            lines = c.kindly(.lines) ?? 0
            why = c.kindly(.why) ?? ""
            detail = c.kindly(.detail) ?? ""
        }
    }

    struct Touch: Codable, Equatable, Hashable, Identifiable, Sendable {
        var kind: String
        let path: String
        var line: Int
        var detail: String
        var callers: [String]

        var id: String { "\(kind):\(path):\(line):\(detail)" }

        var label: String {
            switch kind {
            case "auth": return Copy.Review.auth
            case "money": return Copy.Review.money
            case "key": return Copy.Review.key
            case "database": return Copy.Review.database
            case "command": return Copy.Review.command
            case "address": return Copy.Review.network
            case "package": return Copy.Review.packages
            case "build": return Copy.Review.build
            case "agent": return Copy.Review.agent
            case "deleted": return Copy.Review.deleted
            case "interface": return Copy.Review.interface
            default: return detail.isEmpty ? kind : detail
            }
        }

        init(kind: String = "", path: String, line: Int = 1, detail: String = "", callers: [String] = []) {
            self.kind = kind
            self.path = path
            self.line = line
            self.detail = detail
            self.callers = callers
        }

        init(from decoder: Decoder) throws {
            let c = try decoder.container(keyedBy: CodingKeys.self)
            path = try c.decode(String.self, forKey: .path)
            kind = c.kindly(.kind) ?? ""
            line = c.kindly(.line) ?? 1
            detail = c.kindly(.detail) ?? ""
            callers = c.kindly(all: .callers)
        }
    }

    var total: Int
    var places: [Place]
    var folded: [Folded]
    var touches: [Touch]

    var isEmpty: Bool { places.isEmpty && folded.isEmpty && touches.isEmpty }

    /// Unique touch labels in the order they appear.
    var touchLabels: [String] {
        var seen: Set<String> = []
        return touches.compactMap { touch in
            let label = touch.label
            guard !label.isEmpty, seen.insert(label).inserted else { return nil }
            return label
        }
    }

    init(total: Int = 0, places: [Place] = [], folded: [Folded] = [], touches: [Touch] = []) {
        self.total = total
        self.places = places
        self.folded = folded
        self.touches = touches
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        total = c.kindly(.total) ?? 0
        places = c.kindly(all: .places)
        folded = c.kindly(all: .folded)
        touches = c.kindly(all: .touches)
    }
}

/// Output of a second-agent read-only review against the agreed goal.
struct ChangeReview: Codable, Equatable, Sendable {
    enum State: String, Codable, Sendable {
        case idle, running, done, failed, cancelled
    }

    struct Note: Codable, Equatable, Hashable, Identifiable, Sendable {
        let path: String
        var line: Int?
        var kind: String
        var text: String

        var id: String { "\(path):\(line ?? 0):\(kind):\(text)" }

        init(path: String, line: Int? = nil, kind: String = "", text: String = "") {
            self.path = path
            self.line = line
            self.kind = kind
            self.text = text
        }

        init(from decoder: Decoder) throws {
            let c = try decoder.container(keyedBy: CodingKeys.self)
            path = try c.decode(String.self, forKey: .path)
            line = c.kindly(.line)
            kind = c.kindly(.kind) ?? ""
            text = c.kindly(.text) ?? ""
        }
    }

    var state: State
    var agentID: String?
    var tree: String?
    var isStale: Bool
    var summary: String
    var notes: [Note]

    enum CodingKeys: String, CodingKey {
        case state, tree, summary, notes
        case agentID = "agent_id"
        case isStale = "is_stale"
    }

    init(
        state: State = .idle,
        agentID: String? = nil,
        tree: String? = nil,
        isStale: Bool = false,
        summary: String = "",
        notes: [Note] = []
    ) {
        self.state = state
        self.agentID = agentID
        self.tree = tree
        self.isStale = isStale
        self.summary = summary
        self.notes = notes
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        state = c.kindly(.state) ?? .idle
        agentID = c.kindly(.agentID)
        tree = c.kindly(.tree)
        isStale = c.kindly(.isStale) ?? false
        summary = c.kindly(.summary) ?? ""
        notes = c.kindly(all: .notes)
    }

    /// True when the helper marked it stale or the diff moved to another tree.
    func isOutOfDate(for changesTree: String?) -> Bool {
        if isStale { return true }
        guard let tree, let changesTree else { return false }
        return tree != changesTree
    }
}

/// A comment attached to a diff line, sent with the person's next message or steer.
struct LineComment: Codable, Equatable, Hashable, Identifiable, Sendable {
    enum Side: String, Codable, Sendable {
        case old, new, context
    }

    let id: String
    let path: String
    var line: Int?
    var side: Side
    var excerpt: String
    var body: String
    var createdAt: String
    var sentInMessageID: String?

    enum CodingKeys: String, CodingKey {
        case id, path, line, side, excerpt, body
        case createdAt = "created_at"
        case sentInMessageID = "sent_in_message_id"
    }

    init(
        id: String,
        path: String,
        line: Int? = nil,
        side: Side = .new,
        excerpt: String = "",
        body: String = "",
        createdAt: String = "",
        sentInMessageID: String? = nil
    ) {
        self.id = id
        self.path = path
        self.line = line
        self.side = side
        self.excerpt = excerpt
        self.body = body
        self.createdAt = createdAt
        self.sentInMessageID = sentInMessageID
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        id = try c.decode(String.self, forKey: .id)
        path = try c.decode(String.self, forKey: .path)
        line = c.kindly(.line)
        side = c.kindly(.side) ?? .new
        excerpt = c.kindly(.excerpt) ?? ""
        body = c.kindly(.body) ?? ""
        createdAt = c.kindly(.createdAt) ?? ""
        sentInMessageID = c.kindly(.sentInMessageID)
    }
}

/// Payload for creating a new line comment.
struct LineCommentDraft: Encodable, Equatable, Sendable {
    let path: String
    let line: Int?
    let side: LineComment.Side
    let excerpt: String
    let body: String
}

/// Display order buckets for changed files in review lists.
enum ReviewBucket: Int, Comparable, Sendable {
    case blocked, flagged, other, fine, folded

    static func < (lhs: Self, rhs: Self) -> Bool { lhs.rawValue < rhs.rawValue }
}

enum ReviewOrder {
    static func bucket(
        for file: ChangedFileItem,
        guardFindings: [GuardFinding],
        readFirst: ReadFirst?
    ) -> ReviewBucket {
        if guardFindings.contains(where: { $0.path == file.path && $0.clear }) {
            return .blocked
        }
        // A file marked fine drops below flagged work even if read_first ranked it.
        if file.isFine == true {
            return .fine
        }
        if let readFirst {
            if readFirst.places.contains(where: { $0.path == file.path })
                || readFirst.touches.contains(where: { $0.path == file.path }) {
                return .flagged
            }
            if readFirst.folded.contains(where: { $0.path == file.path }) {
                return .folded
            }
        }
        return .other
    }

    static func sort(
        _ files: [ChangedFileItem],
        guardFindings: [GuardFinding],
        readFirst: ReadFirst?
    ) -> [ChangedFileItem] {
        files.enumerated()
            .map { (offset: $0.offset, file: $0.element, bucket: bucket(for: $0.element, guardFindings: guardFindings, readFirst: readFirst)) }
            .sorted { ($0.bucket, $0.offset) < ($1.bucket, $1.offset) }
            .map(\.file)
    }
}
