import Foundation

/// Counts, phase, and optional decrypted text for the iPhone Lock Screen and Dynamic Island.
///
/// Direct APNs `liveactivity` updates carry counts, phase, and timestamps only because ActivityKit
/// skips the Notification Service Extension on those pushes.
struct LiveState: Codable, Hashable, Sendable {
    enum Phase: String, Codable, Hashable, Sendable {
        case idle
        case working
        case needsYou = "needs_you"
        case ready
    }

    var needsYou: Int
    var working: Int
    var ready: Int
    var phase: Phase
    /// Unix epoch seconds when this snapshot was produced.
    var updatedAt: TimeInterval
    /// Unix epoch seconds when active work started, if known.
    var startedAt: TimeInterval?
    /// Decrypted top-session title; populated only from local state or end-to-end encrypted pushes.
    var title: String?
    /// Decrypted top-session line; populated only from local state or end-to-end encrypted pushes.
    var body: String?
    /// Top session identifier for deep linking; populated only from local state or encrypted pushes.
    var sessionID: String?

    /// After 15 minutes without an update, the Lock Screen shows the unreachable line.
    static let staleInterval: TimeInterval = 15 * 60

    static let empty = LiveState(needsYou: 0, working: 0, ready: 0, phase: .idle, updatedAt: 0)

    enum CodingKeys: String, CodingKey {
        case needsYou = "needs_you"
        case working
        case ready
        case phase
        case updatedAt = "updated_at"
        case startedAt = "started_at"
        case title
        case body
        case sessionID = "session_id"
    }

    init(
        needsYou: Int = 0,
        working: Int = 0,
        ready: Int = 0,
        phase: Phase? = nil,
        updatedAt: TimeInterval = 0,
        startedAt: TimeInterval? = nil,
        title: String? = nil,
        body: String? = nil,
        sessionID: String? = nil
    ) {
        self.needsYou = max(0, needsYou)
        self.working = max(0, working)
        self.ready = max(0, ready)
        self.phase = phase ?? Self.phase(needsYou: self.needsYou, working: self.working, ready: self.ready)
        self.updatedAt = updatedAt
        self.startedAt = startedAt
        self.title = title
        self.body = body
        self.sessionID = sessionID
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        let decodedNeedsYou = max(0, (try? c.decodeIfPresent(Int.self, forKey: .needsYou)) ?? 0)
        let decodedWorking = max(0, (try? c.decodeIfPresent(Int.self, forKey: .working)) ?? 0)
        let decodedReady = max(0, (try? c.decodeIfPresent(Int.self, forKey: .ready)) ?? 0)
        needsYou = decodedNeedsYou
        working = decodedWorking
        ready = decodedReady
        let rawPhase = try? c.decodeIfPresent(String.self, forKey: .phase)
        phase = rawPhase.flatMap(Phase.init(rawValue:))
            ?? Self.phase(needsYou: decodedNeedsYou, working: decodedWorking, ready: decodedReady)
        updatedAt = Self.decodeTimestamp(c, forKey: .updatedAt) ?? 0
        startedAt = Self.decodeTimestamp(c, forKey: .startedAt)
        title = try? c.decodeIfPresent(String.self, forKey: .title)
        body = try? c.decodeIfPresent(String.self, forKey: .body)
        sessionID = try? c.decodeIfPresent(String.self, forKey: .sessionID)
    }

    static func phase(needsYou: Int, working: Int, ready: Int) -> Phase {
        if needsYou > 0 { return .needsYou }
        if working > 0 { return .working }
        if ready > 0 { return .ready }
        return .idle
    }

    var isActive: Bool { needsYou > 0 || working > 0 }
    var shouldShow: Bool { needsYou > 0 || working > 0 }

    var startedDate: Date? { startedAt.map(Date.init(timeIntervalSince1970:)) }
    var updatedDate: Date { Date(timeIntervalSince1970: updatedAt) }
    var staleDate: Date? {
        updatedAt > 0 ? Date(timeIntervalSince1970: updatedAt + Self.staleInterval) : nil
    }

    func isStale(now: Date = Date()) -> Bool {
        guard updatedAt > 0 else { return false }
        return now.timeIntervalSince1970 >= updatedAt + Self.staleInterval
    }

    var deepLinkURL: URL { Self.sessionLink(sessionID) }

    static func cleanSessionID(_ raw: String) -> String? {
        let trimmed = raw.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !trimmed.isEmpty,
              trimmed != ".",
              trimmed != "..",
              !trimmed.contains("/"),
              !trimmed.contains("\\"),
              !trimmed.contains("?"),
              !trimmed.contains("#"),
              !trimmed.contains("%"),
              trimmed.rangeOfCharacter(from: .whitespacesAndNewlines) == nil,
              !trimmed.unicodeScalars.contains(where: { CharacterSet.controlCharacters.contains($0) }) else {
            return nil
        }
        return trimmed
    }

    static func sessionLink(_ id: String?) -> URL {
        guard let sessionID = id.flatMap(cleanSessionID) else {
            return URL(string: "hypergravity://session")!
        }
        var components = URLComponents()
        components.scheme = "hypergravity"
        components.host = "session"
        components.path = "/\(sessionID)"
        return components.url ?? URL(string: "hypergravity://session")!
    }

    /// Strips text fields so direct APNs `liveactivity` payloads stay counts-only.
    var countsOnly: LiveState {
        LiveState(
            needsYou: needsYou,
            working: working,
            ready: ready,
            phase: phase,
            updatedAt: updatedAt,
            startedAt: startedAt
        )
    }

    private static func decodeTimestamp(
        _ c: KeyedDecodingContainer<CodingKeys>,
        forKey key: CodingKeys
    ) -> TimeInterval? {
        if let seconds = try? c.decodeIfPresent(Double.self, forKey: key) {
            return seconds
        }
        if let intSeconds = try? c.decodeIfPresent(Int.self, forKey: key) {
            return Double(intSeconds)
        }
        if let raw = try? c.decodeIfPresent(String.self, forKey: key) {
            return parseISO8601(raw)?.timeIntervalSince1970
        }
        return nil
    }

    private static func parseISO8601(_ raw: String) -> Date? {
        let trimmed = raw.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !trimmed.isEmpty else { return nil }
        let fractional = ISO8601DateFormatter()
        fractional.formatOptions = [.withInternetDateTime, .withFractionalSeconds]
        if let date = fractional.date(from: trimmed) { return date }
        let plain = ISO8601DateFormatter()
        plain.formatOptions = [.withInternetDateTime]
        return plain.date(from: trimmed)
    }
}
