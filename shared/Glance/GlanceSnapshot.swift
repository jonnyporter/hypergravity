import Foundation

/// Non-snoozed, non-archived session counts shown on widgets, Lock Screen, and StandBy.
struct GlanceCounts: Codable, Equatable, Hashable, Sendable {
    var needsYou: Int
    var working: Int
    var ready: Int

    static let zero = GlanceCounts(needsYou: 0, working: 0, ready: 0)

    enum CodingKeys: String, CodingKey {
        case needsYou = "needs_you"
        case working
        case ready
    }

    init(needsYou: Int = 0, working: Int = 0, ready: Int = 0) {
        self.needsYou = max(0, needsYou)
        self.working = max(0, working)
        self.ready = max(0, ready)
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        let decodedNeeds = (try? c.decodeIfPresent(Int.self, forKey: .needsYou)) ?? 0
        let decodedWorking = (try? c.decodeIfPresent(Int.self, forKey: .working)) ?? 0
        let decodedReady = (try? c.decodeIfPresent(Int.self, forKey: .ready)) ?? 0
        self.init(needsYou: decodedNeeds, working: decodedWorking, ready: decodedReady)
    }

    var phase: LiveState.Phase {
        LiveState.phase(needsYou: needsYou, working: working, ready: ready)
    }

    var isEmpty: Bool {
        needsYou == 0 && working == 0 && ready == 0
    }

    var summaryLine: String {
        GlanceCopy.countsSummary(needsYou: needsYou, working: working, ready: ready)
    }
}

/// Top session summary carried by `GET /api/glance` and encrypted push payloads.
struct GlanceTopSession: Codable, Equatable, Hashable, Sendable {
    var sessionID: String
    var title: String
    var project: String?
    var line: String
    var state: String
    var why: String?
    var pinned: Bool
    /// Defaults to `true` when omitted so an older payload never suggests blind approval.
    var atStake: Bool
    /// Defaults to `false` when omitted so truncated or unknown commands stay marked for review.
    var fitsBanner: Bool
    var startedAt: TimeInterval?

    enum CodingKeys: String, CodingKey {
        case sessionID = "session_id"
        case title
        case project
        case line
        case state
        case why
        case pinned
        case atStake = "at_stake"
        case fitsBanner = "fits_banner"
        case startedAt = "started_at"
    }

    init(
        sessionID: String,
        title: String,
        project: String? = nil,
        line: String = "",
        state: String = "needs_you",
        why: String? = nil,
        pinned: Bool = false,
        atStake: Bool = true,
        fitsBanner: Bool = false,
        startedAt: TimeInterval? = nil
    ) {
        self.sessionID = sessionID.trimmingCharacters(in: .whitespacesAndNewlines)
        self.title = GlanceTimestamp.cappedText(title, limit: GlanceSnapshot.maxTitleLength)
        self.project = GlanceTimestamp.optionalCappedText(project, limit: GlanceSnapshot.maxProjectLength)
        self.line = GlanceTimestamp.cappedText(line, limit: GlanceSnapshot.maxLineLength)
        self.state = state.trimmingCharacters(in: .whitespacesAndNewlines)
        self.why = why.flatMap {
            let trimmed = $0.trimmingCharacters(in: .whitespacesAndNewlines)
            return trimmed.isEmpty ? nil : trimmed
        }
        self.pinned = pinned
        self.atStake = atStake
        self.fitsBanner = fitsBanner
        self.startedAt = startedAt.flatMap { $0.isFinite && $0 > 0 ? $0 : nil }
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        let rawID = try c.decode(String.self, forKey: .sessionID).trimmingCharacters(in: .whitespacesAndNewlines)
        guard !rawID.isEmpty else {
            throw DecodingError.dataCorruptedError(forKey: .sessionID, in: c, debugDescription: "Empty session ID.")
        }
        let title = (try? c.decodeIfPresent(String.self, forKey: .title)) ?? ""
        let project = try? c.decodeIfPresent(String.self, forKey: .project)
        let line = (try? c.decodeIfPresent(String.self, forKey: .line)) ?? ""
        let state = (try? c.decodeIfPresent(String.self, forKey: .state)) ?? "needs_you"
        let why = try? c.decodeIfPresent(String.self, forKey: .why)
        let pinned = (try? c.decodeIfPresent(Bool.self, forKey: .pinned)) ?? false
        let atStake = (try? c.decodeIfPresent(Bool.self, forKey: .atStake)) ?? true
        let fitsBanner = (try? c.decodeIfPresent(Bool.self, forKey: .fitsBanner)) ?? false
        let startedAt = GlanceTimestamp.decode(c, forKey: .startedAt)
        self.init(
            sessionID: rawID,
            title: title,
            project: project,
            line: line,
            state: state,
            why: why,
            pinned: pinned,
            atStake: atStake,
            fitsBanner: fitsBanner,
            startedAt: startedAt
        )
    }

    var startedDate: Date? {
        startedAt.flatMap { $0 > 0 ? Date(timeIntervalSince1970: $0) : nil }
    }
}

/// Compact plan limit entry using `"agent_id"` in both `GET /api/glance` and `PushPayload.limits`.
struct WidgetLimit: Codable, Equatable, Hashable, Identifiable, Sendable {
    enum Pace: String, Codable, Hashable, Sendable {
        case saving
        case plenty
        case tight
        case usedUp = "used_up"

        var label: String {
            switch self {
            case .saving: return GlanceCopy.paceSaving
            case .plenty: return GlanceCopy.pacePlenty
            case .tight: return GlanceCopy.paceTight
            case .usedUp: return GlanceCopy.paceUsedUp
            }
        }
    }

    var id: String { agentID }
    var agentID: String
    var name: String
    /// Remaining share clamped to `0.0...1.0`.
    var left: Double
    var resetsAt: TimeInterval?
    var seenAt: TimeInterval?
    /// Raw pace word so newer helpers can introduce values without breaking decoding.
    var pace: String?

    enum CodingKeys: String, CodingKey {
        case agentID = "agent_id"
        case name
        case left
        case resetsAt = "resets_at"
        case seenAt = "seen_at"
        case pace
    }

    init(
        agentID: String,
        name: String? = nil,
        left: Double,
        resetsAt: TimeInterval? = nil,
        seenAt: TimeInterval? = nil,
        pace: String? = nil
    ) {
        let cleanID = agentID.trimmingCharacters(in: .whitespacesAndNewlines)
        self.agentID = cleanID
        let cleanName = name?.trimmingCharacters(in: .whitespacesAndNewlines) ?? ""
        self.name = cleanName.isEmpty ? cleanID : cleanName
        self.left = left.isFinite ? min(max(left, 0.0), 1.0) : 0.0
        self.resetsAt = resetsAt.flatMap { $0.isFinite && $0 > 0 ? $0 : nil }
        self.seenAt = seenAt.flatMap { $0.isFinite && $0 > 0 ? $0 : nil }
        self.pace = pace.flatMap {
            let trimmed = $0.trimmingCharacters(in: .whitespacesAndNewlines)
            return trimmed.isEmpty ? nil : trimmed
        }
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        let rawID = try c.decode(String.self, forKey: .agentID).trimmingCharacters(in: .whitespacesAndNewlines)
        guard !rawID.isEmpty else {
            throw DecodingError.dataCorruptedError(forKey: .agentID, in: c, debugDescription: "Empty agent ID.")
        }
        let rawLeft = try c.decode(Double.self, forKey: .left)
        guard rawLeft.isFinite else {
            throw DecodingError.dataCorruptedError(forKey: .left, in: c, debugDescription: "Non-finite limit share.")
        }
        let name = try? c.decodeIfPresent(String.self, forKey: .name)
        let resetsAt = GlanceTimestamp.decode(c, forKey: .resetsAt)
        let seenAt = GlanceTimestamp.decode(c, forKey: .seenAt)
        let pace = try? c.decodeIfPresent(String.self, forKey: .pace)
        self.init(
            agentID: rawID,
            name: name,
            left: rawLeft,
            resetsAt: resetsAt,
            seenAt: seenAt,
            pace: pace
        )
    }

    var knownPace: Pace? { pace.flatMap(Pace.init(rawValue:)) }
    func paceBesideUsage(now: Date) -> Pace? {
        guard left > 0, resetsDate.map({ $0 > now }) ?? true else { return nil }
        return knownPace
    }

    func usageWords(now: Date = .now) -> String {
        PlanReading.words(PlanReading.amount(1 - left, resetsAt: resetsAt, now: now.timeIntervalSince1970))
    }
    var resetsDate: Date? { resetsAt.flatMap { $0 > 0 ? Date(timeIntervalSince1970: $0) : nil } }
    var seenDate: Date? { seenAt.flatMap { $0 > 0 ? Date(timeIntervalSince1970: $0) : nil } }
}

/// Shared App Group snapshot driving the Status, Limits, and custom agent widgets on iOS and macOS.
struct GlanceSnapshot: Codable, Equatable, Hashable, Sendable {
    static let staleInterval: TimeInterval = LiveState.staleInterval
    static let maxLimits = 6
    static let maxPushLimits = 3
    static let maxWidgets = AgentWidget.maxSlots
    static let maxTitleLength = 48
    static let maxLineLength = 60
    static let maxProjectLength = 48

    var updatedAt: TimeInterval
    /// Recorded when a refresh actually fails without altering `updatedAt`.
    var lastFailedAt: TimeInterval?
    var counts: GlanceCounts
    var phase: LiveState.Phase
    var startedAt: TimeInterval?
    var top: GlanceTopSession?
    var limits: [WidgetLimit]
    var widgets: [AgentWidget]
    /// Defaults to `false` when omitted so widgets hide Pin and Later unless the helper confirms support.
    var supportsPinLater: Bool

    static let empty = GlanceSnapshot(
        updatedAt: 0,
        lastFailedAt: nil,
        counts: .zero,
        phase: .idle,
        startedAt: nil,
        top: nil,
        limits: [],
        widgets: [],
        supportsPinLater: false
    )

    enum CodingKeys: String, CodingKey {
        case updatedAt = "updated_at"
        case lastFailedAt = "last_failed_at"
        case counts
        case phase
        case startedAt = "started_at"
        case top
        case limits
        case widgets
        case supportsPinLater = "supports_pin_later"
    }

    init(
        updatedAt: TimeInterval = 0,
        lastFailedAt: TimeInterval? = nil,
        counts: GlanceCounts = .zero,
        phase: LiveState.Phase? = nil,
        startedAt: TimeInterval? = nil,
        top: GlanceTopSession? = nil,
        limits: [WidgetLimit] = [],
        widgets: [AgentWidget] = [],
        supportsPinLater: Bool = false
    ) {
        self.updatedAt = updatedAt.isFinite ? max(0, updatedAt) : 0
        self.lastFailedAt = lastFailedAt.flatMap { $0.isFinite && $0 > 0 ? $0 : nil }
        self.counts = counts
        self.phase = phase ?? counts.phase
        self.startedAt = (startedAt ?? top?.startedAt).flatMap { $0.isFinite && $0 > 0 ? $0 : nil }
        self.top = top
        self.limits = Array(limits.prefix(Self.maxLimits))
        self.widgets = Array(widgets.prefix(Self.maxWidgets))
        self.supportsPinLater = supportsPinLater
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        let updatedAt = GlanceTimestamp.decode(c, forKey: .updatedAt) ?? 0
        let lastFailedAt = GlanceTimestamp.decode(c, forKey: .lastFailedAt)
        let counts = (try? c.decodeIfPresent(GlanceCounts.self, forKey: .counts)) ?? .zero
        let rawPhase = try? c.decodeIfPresent(String.self, forKey: .phase)
        let phase = rawPhase.flatMap(LiveState.Phase.init(rawValue:)) ?? counts.phase
        let top = try? c.decodeIfPresent(GlanceTopSession.self, forKey: .top)
        let startedAt = GlanceTimestamp.decode(c, forKey: .startedAt) ?? top?.startedAt
        let rawLimits = (try? c.decodeIfPresent([LossyWidgetLimit].self, forKey: .limits)) ?? []
        let rawWidgets = (try? c.decodeIfPresent([LossyAgentWidget].self, forKey: .widgets)) ?? []
        let supportsPinLater = (try? c.decodeIfPresent(Bool.self, forKey: .supportsPinLater)) ?? false
        self.init(
            updatedAt: updatedAt,
            lastFailedAt: lastFailedAt,
            counts: counts,
            phase: phase,
            startedAt: startedAt,
            top: top,
            limits: rawLimits.compactMap(\.value),
            widgets: rawWidgets.compactMap(\.value),
            supportsPinLater: supportsPinLater
        )
    }

    var updatedDate: Date? { updatedAt > 0 ? Date(timeIntervalSince1970: updatedAt) : nil }
    var lastFailedDate: Date? { lastFailedAt.flatMap { $0 > 0 ? Date(timeIntervalSince1970: $0) : nil } }
    var startedDate: Date? { startedAt.flatMap { $0 > 0 ? Date(timeIntervalSince1970: $0) : nil } }
    var staleDate: Date? {
        updatedAt > 0 ? Date(timeIntervalSince1970: updatedAt + Self.staleInterval) : nil
    }

    func isStale(now: Date = Date()) -> Bool {
        guard updatedAt > 0 else { return false }
        return now.timeIntervalSince1970 >= updatedAt + Self.staleInterval
    }

    mutating func recordRefreshFailure(at date: Date = Date()) {
        let seconds = date.timeIntervalSince1970
        lastFailedAt = seconds.isFinite && seconds > 0 ? seconds : nil
    }

    var deepLinkURL: URL {
        guard let raw = top?.sessionID.trimmingCharacters(in: .whitespacesAndNewlines),
              !raw.isEmpty,
              raw != ".",
              raw != "..",
              !raw.contains("/"),
              !raw.contains("\\"),
              !raw.contains("?"),
              !raw.contains("#"),
              raw.rangeOfCharacter(from: .whitespacesAndNewlines) == nil else {
            return URL(string: "hypergravity://session")!
        }
        var components = URLComponents()
        components.scheme = "hypergravity"
        components.host = "session"
        components.path = "/\(raw)"
        return components.url ?? URL(string: "hypergravity://session")!
    }

    /// Redacts private session and agent widget text on Lock Screen and StandBy unless allowed.
    ///
    /// Keeps counts, phase, timestamps, plan limits, and each custom widget's slot timestamp.
    func redactedForLockedScreen(showTitlesLocked: Bool = false) -> GlanceSnapshot {
        if showTitlesLocked {
            return self
        }
        return GlanceSnapshot(
            updatedAt: updatedAt,
            lastFailedAt: lastFailedAt,
            counts: counts,
            phase: phase,
            startedAt: startedAt,
            top: nil,
            limits: limits,
            widgets: widgets.map(\.redactedForLockedScreen),
            supportsPinLater: false
        )
    }

    /// Neutral freshness line: never claims the Mac is unreachable unless a fetch actually failed.
    func statusTimeLine(now: Date = Date(), formatTime: (Date) -> String = GlanceSnapshot.defaultTimeString) -> String {
        guard updatedAt > 0 else {
            return lastFailedAt != nil ? GlanceCopy.refreshFailedNoTime : ""
        }
        let time = formatTime(Date(timeIntervalSince1970: updatedAt))
        if lastFailedAt != nil {
            return GlanceCopy.refreshFailed(time)
        }
        if isStale(now: now) {
            return GlanceCopy.asOf(time)
        }
        return GlanceCopy.updated(time)
    }

    /// Merges one decrypted push payload into the cached snapshot without overwriting active top
    /// session details on summary or lower-priority alerts, and preserving omitted limits and widgets.
    func applying(push payload: PushPayload, now: Date = Date()) -> GlanceSnapshot {
        let nextCounts: GlanceCounts
        if let live = payload.live {
            nextCounts = GlanceCounts(needsYou: live.needsYou, working: live.working, ready: live.ready)
        } else {
            nextCounts = GlanceCounts(
                needsYou: payload.badge ?? counts.needsYou,
                working: counts.working,
                ready: counts.ready
            )
        }
        let active = nextCounts.needsYou > 0 || nextCounts.working > 0
        let hasAny = active || nextCounts.ready > 0

        let nextTop: GlanceTopSession?
        if !hasAny {
            nextTop = nil
        } else if let pushTop = payload.top {
            nextTop = pushTop
        } else if payload.kind == .alert {
            let isSummary = payload.why == "summary_needs_you" || payload.why == "summary_ready"
            let isReadyAlert = Self.isReadyOnly(payload)
            let isDoneAlert = Self.trimmed(payload.state) == "done"
            let isWorkingLower = Self.trimmed(payload.state) == "working" && nextCounts.needsYou > 0
            if isSummary || isReadyAlert || isDoneAlert || isWorkingLower {
                nextTop = top
            } else if active, let sid = Self.trimmed(payload.sessionID) {
                nextTop = GlanceTopSession(
                    sessionID: sid,
                    title: payload.title ?? "",
                    project: payload.project,
                    line: payload.body ?? "",
                    state: Self.trimmed(payload.state) ?? "needs_you",
                    why: payload.why,
                    pinned: top?.sessionID == sid ? (top?.pinned ?? false) : false,
                    atStake: payload.atStake,
                    fitsBanner: payload.fitsBanner,
                    startedAt: payload.live?.startedAt
                )
            } else if let live = payload.live,
                      let sid = Self.trimmed(live.sessionID),
                      (Self.trimmed(live.title) != nil || Self.trimmed(live.body) != nil) {
                nextTop = GlanceTopSession(
                    sessionID: sid,
                    title: live.title ?? "",
                    project: nil,
                    line: live.body ?? "",
                    state: live.phase.rawValue,
                    why: nil,
                    pinned: top?.sessionID == sid ? (top?.pinned ?? false) : false,
                    atStake: true,
                    fitsBanner: false,
                    startedAt: live.startedAt
                )
            } else {
                nextTop = top
            }
        } else {
            let clearedSessionID = Self.trimmed(payload.sessionID)
            let clearedTop = (counts.needsYou > 0 && nextCounts.needsYou == 0)
                || (clearedSessionID != nil && clearedSessionID == top?.sessionID)
            let liveSessionID = Self.trimmed(payload.live?.sessionID)
            let liveTitle = payload.live?.title.flatMap { GlanceTimestamp.optionalCappedText($0, limit: Self.maxTitleLength) }
            let liveBody = payload.live?.body.flatMap { GlanceTimestamp.optionalCappedText($0, limit: Self.maxLineLength) }
            let hasLiveText = liveTitle != nil || liveBody != nil
            let liveTextMismatchesTop: Bool = {
                guard let currentTop = top, hasLiveText else { return false }
                if let liveTitle, liveTitle != GlanceTimestamp.optionalCappedText(currentTop.title, limit: Self.maxTitleLength) {
                    return true
                }
                if let liveBody, liveBody != GlanceTimestamp.optionalCappedText(currentTop.line, limit: Self.maxLineLength) {
                    return true
                }
                return false
            }()
            let ambiguousNeedsYouDrop = liveSessionID == nil && clearedSessionID == nil && nextCounts.needsYou < counts.needsYou
            if let live = payload.live, let sid = liveSessionID, hasLiveText {
                nextTop = GlanceTopSession(
                    sessionID: sid,
                    title: live.title ?? "",
                    project: nil,
                    line: live.body ?? "",
                    state: live.phase.rawValue,
                    why: nil,
                    pinned: top?.sessionID == sid ? (top?.pinned ?? false) : false,
                    atStake: true,
                    fitsBanner: false,
                    startedAt: live.startedAt
                )
            } else if clearedTop || liveTextMismatchesTop || ambiguousNeedsYouDrop {
                nextTop = nil
            } else {
                nextTop = top
            }
        }

        let nextStartedAt: TimeInterval?
        if !active {
            nextStartedAt = nil
        } else {
            nextStartedAt = payload.top?.startedAt ?? payload.live?.startedAt ?? startedAt ?? now.timeIntervalSince1970
        }

        return GlanceSnapshot(
            updatedAt: now.timeIntervalSince1970,
            lastFailedAt: nil,
            counts: nextCounts,
            phase: nextCounts.phase,
            startedAt: nextStartedAt,
            top: nextTop,
            limits: payload.limits ?? limits,
            widgets: widgets,
            supportsPinLater: supportsPinLater
        )
    }

    static func defaultTimeString(_ date: Date) -> String {
        let formatter = DateFormatter()
        formatter.locale = AppLanguage.locale
        formatter.dateStyle = .none
        formatter.timeStyle = .short
        return formatter.string(from: date)
    }

    private static let readyReasons: Set<String> = [
        "ready", "checked", "unchecked", "no_checks",
        "changed", "answered", "committed", "request_open",
        "summary_ready",
    ]

    private static func isReadyOnly(_ payload: PushPayload) -> Bool {
        if let state = trimmed(payload.state) {
            return state == "ready"
        }
        guard let why = trimmed(payload.why) else { return false }
        return readyReasons.contains(why)
    }

    private static func trimmed(_ raw: String?) -> String? {
        guard let value = raw?.trimmingCharacters(in: .whitespacesAndNewlines), !value.isEmpty else {
            return nil
        }
        return value
    }
}

struct LossyWidgetLimit: Decodable {
    let value: WidgetLimit?
    init(from decoder: Decoder) throws {
        value = try? WidgetLimit(from: decoder)
    }
}

/// App Group persistence for `GlanceSnapshot` and the Lock Screen privacy switch.
struct GlanceSnapshotStore {
    static let iOSAppGroup = "group.net.oovra.hypergravity"
    static let macAppGroup = "group.net.oovra.hypergravity.mac"
    static let snapshotKey = "glance.snapshot.v1"
    static let showTitlesLockedKey = "glanceShowTitlesLocked"

    static var defaultAppGroup: String {
        #if os(macOS)
        return macAppGroup
        #else
        return iOSAppGroup
        #endif
    }

    let defaults: UserDefaults

    init(defaults: UserDefaults = GlanceSnapshotStore.defaultDefaults) {
        self.defaults = defaults
    }

    static var defaultDefaults: UserDefaults {
        UserDefaults(suiteName: defaultAppGroup) ?? .standard
    }

    var showTitlesLocked: Bool {
        get { defaults.bool(forKey: Self.showTitlesLockedKey) }
        nonmutating set { defaults.set(newValue, forKey: Self.showTitlesLockedKey) }
    }

    func load() -> GlanceSnapshot? {
        guard let data = defaults.data(forKey: Self.snapshotKey) else { return nil }
        return try? JSONDecoder().decode(GlanceSnapshot.self, from: data)
    }

    func save(_ snapshot: GlanceSnapshot) {
        guard let data = try? JSONEncoder().encode(snapshot) else { return }
        defaults.set(data, forKey: Self.snapshotKey)
    }

    func recordFailure(at date: Date = Date()) {
        var snapshot = load() ?? .empty
        snapshot.recordRefreshFailure(at: date)
        save(snapshot)
    }

    func clear() {
        defaults.removeObject(forKey: Self.snapshotKey)
    }
}
