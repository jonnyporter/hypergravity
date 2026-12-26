import Foundation

/// The single three-stop notification preference shared across Mac and iPhone.
enum NotificationChoice: String, Codable, CaseIterable, Identifiable, Sendable {
    case needsYou = "needs_you"
    case alsoReady = "also_ready"
    case off

    var id: String { rawValue }
}

enum PushKind: String, Codable, Sendable {
    case alert
    case clear
}

/// Decrypted v1 push payload carried inside `PushBox`.
struct PushPayload: Codable, Equatable, Hashable, Sendable {
    var v: Int
    var kind: PushKind
    var eventID: String
    var sessionID: String?
    var title: String?
    var project: String?
    var body: String?
    var why: String?
    var asksID: String?
    /// Defaults to `true` when omitted so an older payload never allows a command blindly.
    var atStake: Bool
    /// Defaults to `false` when omitted so truncated or unknown commands require review.
    var fitsBanner: Bool
    var mayAlways: Bool
    var badge: Int?
    var quiet: Bool
    var dismissIDs: [String]
    var live: LiveState?
    /// Work state when sent by newer helpers (`needs_you`, `ready`, `working`, `done`).
    var state: String?
    /// Optional top session snapshot carried on encrypted pushes for widget updates.
    var top: GlanceTopSession?
    /// Optional plan limits (using `agent_id`) carried on encrypted pushes for widget updates.
    var limits: [WidgetLimit]?

    enum CodingKeys: String, CodingKey {
        case v
        case kind
        case eventID = "event_id"
        case sessionID = "session_id"
        case title
        case project
        case body
        case why
        case asksID = "asks_id"
        case atStake = "at_stake"
        case fitsBanner = "fits_banner"
        case mayAlways = "may_always"
        case badge
        case quiet
        case dismissIDs = "dismiss_ids"
        case live
        case state
        case top
        case limits
    }

    init(
        v: Int = 1,
        kind: PushKind,
        eventID: String,
        sessionID: String? = nil,
        title: String? = nil,
        project: String? = nil,
        body: String? = nil,
        why: String? = nil,
        asksID: String? = nil,
        atStake: Bool = true,
        fitsBanner: Bool = false,
        mayAlways: Bool = false,
        badge: Int? = nil,
        quiet: Bool = false,
        dismissIDs: [String] = [],
        live: LiveState? = nil,
        state: String? = nil,
        top: GlanceTopSession? = nil,
        limits: [WidgetLimit]? = nil
    ) {
        self.v = v
        self.kind = kind
        self.eventID = eventID
        self.sessionID = sessionID
        self.title = title
        self.project = project
        self.body = body
        self.why = why
        self.asksID = asksID
        self.atStake = atStake
        self.fitsBanner = fitsBanner
        self.mayAlways = mayAlways
        self.badge = badge.map { max(0, $0) }
        self.quiet = quiet
        self.dismissIDs = dismissIDs
        self.live = live
        self.state = state
        self.top = top
        self.limits = limits
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        v = (try? c.decodeIfPresent(Int.self, forKey: .v)) ?? 1
        kind = try c.decode(PushKind.self, forKey: .kind)
        eventID = (try? c.decodeIfPresent(String.self, forKey: .eventID)) ?? ""
        sessionID = try? c.decodeIfPresent(String.self, forKey: .sessionID)
        title = try? c.decodeIfPresent(String.self, forKey: .title)
        project = try? c.decodeIfPresent(String.self, forKey: .project)
        body = try? c.decodeIfPresent(String.self, forKey: .body)
        why = try? c.decodeIfPresent(String.self, forKey: .why)
        asksID = try? c.decodeIfPresent(String.self, forKey: .asksID)
        atStake = (try? c.decodeIfPresent(Bool.self, forKey: .atStake)) ?? true
        fitsBanner = (try? c.decodeIfPresent(Bool.self, forKey: .fitsBanner)) ?? false
        mayAlways = (try? c.decodeIfPresent(Bool.self, forKey: .mayAlways)) ?? false
        badge = (try? c.decodeIfPresent(Int.self, forKey: .badge)).map { max(0, $0) }
        quiet = (try? c.decodeIfPresent(Bool.self, forKey: .quiet)) ?? false
        dismissIDs = (try? c.decodeIfPresent([String].self, forKey: .dismissIDs)) ?? []
        live = try? c.decodeIfPresent(LiveState.self, forKey: .live)
        state = try? c.decodeIfPresent(String.self, forKey: .state)
        top = try? c.decodeIfPresent(GlanceTopSession.self, forKey: .top)
        if let rawLimits = try? c.decodeIfPresent([LossyWidgetLimit].self, forKey: .limits) {
            let decoded = rawLimits.compactMap(\.value)
            if rawLimits.isEmpty || !decoded.isEmpty {
                limits = Array(decoded.prefix(GlanceSnapshot.maxLimits))
            } else {
                limits = nil
            }
        } else {
            limits = nil
        }
    }
}
