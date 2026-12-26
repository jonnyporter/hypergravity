import Foundation
import UserNotifications

// MARK: - Push and presence wire models

enum APNsEnvironment: String, Codable, Equatable, Sendable {
    case production
    case sandbox
}

enum PushTokenChange: Equatable, Sendable {
    case unchanged
    case set(String)
    case clear
}

struct PushRegistrationRequest: Encodable, Equatable, Sendable {
    var apnsToken: PushTokenChange = .unchanged
    var liveActivityToken: PushTokenChange = .unchanged
    var liveActivityStartToken: PushTokenChange = .unchanged
    var environment: APNsEnvironment?
    var level: NotificationChoice?

    enum CodingKeys: String, CodingKey {
        case apnsToken = "apns_token"
        case liveActivityToken = "live_activity_token"
        case liveActivityStartToken = "live_activity_start_token"
        case environment
        case level
        case locale
    }

    func encode(to encoder: Encoder) throws {
        var c = encoder.container(keyedBy: CodingKeys.self)
        try encodeToken(apnsToken, forKey: .apnsToken, in: &c)
        try encodeToken(liveActivityToken, forKey: .liveActivityToken, in: &c)
        try encodeToken(liveActivityStartToken, forKey: .liveActivityStartToken, in: &c)
        try c.encodeIfPresent(environment, forKey: .environment)
        try c.encodeIfPresent(level, forKey: .level)
        try c.encode(AppLanguage.current, forKey: .locale)
    }

    private func encodeToken(
        _ change: PushTokenChange,
        forKey key: CodingKeys,
        in container: inout KeyedEncodingContainer<CodingKeys>
    ) throws {
        switch change {
        case .unchanged:
            break
        case let .set(value):
            try container.encode(value, forKey: key)
        case .clear:
            try container.encodeNil(forKey: key)
        }
    }
}

struct PushRegistrationResponse: Decodable, Equatable, Sendable {
    let pushReady: Bool
    let relayEnabled: Bool
    let relayConnected: Bool
    let apnsConfigured: Bool
    let level: NotificationChoice

    enum CodingKeys: String, CodingKey {
        case pushReady = "push_ready"
        case relayEnabled = "relay_enabled"
        case relayConnected = "relay_connected"
        case apnsConfigured = "apns_configured"
        case level
    }

    init(
        pushReady: Bool = false,
        relayEnabled: Bool = false,
        relayConnected: Bool = false,
        apnsConfigured: Bool = false,
        level: NotificationChoice = .needsYou
    ) {
        self.pushReady = pushReady
        self.relayEnabled = relayEnabled
        self.relayConnected = relayConnected
        self.apnsConfigured = apnsConfigured
        self.level = level
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        pushReady = c.kindly(.pushReady) ?? false
        relayEnabled = c.kindly(.relayEnabled) ?? false
        relayConnected = c.kindly(.relayConnected) ?? false
        apnsConfigured = c.kindly(.apnsConfigured) ?? false
        level = c.kindly(.level) ?? .needsYou
    }
}

struct PushClearResponse: Decodable, Equatable, Sendable {
    let cleared: Bool

    enum CodingKeys: String, CodingKey {
        case cleared
    }

    init(cleared: Bool = false) {
        self.cleared = cleared
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        cleared = c.kindly(.cleared) ?? false
    }
}

struct PhonePresenceRequest: Encodable, Equatable, Sendable {
    let active: Bool
    let sessionID: String?
    let idleSeconds: Double?

    enum CodingKeys: String, CodingKey {
        case active
        case sessionID = "session_id"
        case idleSeconds = "idle_seconds"
    }

    init(active: Bool, sessionID: String? = nil, idleSeconds: Double? = nil) {
        self.active = active
        self.sessionID = sessionID
        self.idleSeconds = idleSeconds.map { max(0, $0) }
    }
}

struct PhonePresenceResponse: Decodable, Equatable, Sendable {
    let ok: Bool
    let ttlSeconds: Int

    enum CodingKeys: String, CodingKey {
        case ok
        case ttlSeconds = "ttl_seconds"
    }

    init(ok: Bool = true, ttlSeconds: Int = 60) {
        self.ok = ok
        self.ttlSeconds = max(0, ttlSeconds)
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        ok = c.kindly(.ok) ?? false
        ttlSeconds = max(0, c.kindly(.ttlSeconds) ?? 60)
    }
}

extension APIClient {
    func registerPush(
        _ request: PushRegistrationRequest,
        timeout: TimeInterval = 15
    ) async throws -> PushRegistrationResponse {
        try await send(method: "PUT", path: "/api/devices/me/push", body: request, timeout: timeout)
    }

    func clearPush(timeout: TimeInterval = 10) async throws -> PushClearResponse {
        try await send(method: "DELETE", path: "/api/devices/me/push", timeout: timeout)
    }

    func reportPhonePresence(
        _ request: PhonePresenceRequest,
        timeout: TimeInterval = 10
    ) async throws -> PhonePresenceResponse {
        try await send(method: "POST", path: "/api/presence", body: request, timeout: timeout)
    }

    /// Sends a notification banner decision (`allow`, `always_allow`, or `refuse`) over the
    /// authenticated Mac channel within the 15 s background task budget.
    func decideNotificationStep(
        _ decision: String,
        sessionID: String,
        asksID: String,
        why: String = "approval",
        timeout: TimeInterval = 15
    ) async throws -> Work? {
        struct Body: Encodable {
            let `do`: String
            let why: String
            let asks: String
        }
        let answer: WorkAnswer = try await send(
            method: "POST",
            path: "/api/sessions/\(sessionID)/do",
            body: Body(do: decision, why: why, asks: asksID),
            timeout: timeout
        )
        return answer.work
    }
}

// MARK: - Preferences and closed-app status

enum NotificationPermissionState: Equatable, Sendable {
    case unknown
    case notDetermined
    case authorized
    case denied
}

struct NotificationPreferenceStore {
    static let choiceKey = "notifications.choice"
    static let askedOnFirstMessageKey = "notifications.askedOnFirstMessage"

    let defaults: UserDefaults

    init(defaults: UserDefaults = NotificationPreferenceStore.defaultDefaults) {
        self.defaults = defaults
    }

    static var defaultDefaults: UserDefaults {
        #if os(iOS)
        UserDefaults(suiteName: PushKeyStore.appGroup) ?? .standard
        #else
        .standard
        #endif
    }

    var choice: NotificationChoice {
        get {
            guard let raw = defaults.string(forKey: Self.choiceKey),
                  let parsed = NotificationChoice(rawValue: raw) else {
                return .needsYou
            }
            return parsed
        }
        nonmutating set {
            defaults.set(newValue.rawValue, forKey: Self.choiceKey)
        }
    }

    var hasAskedOnFirstMessage: Bool {
        get { defaults.bool(forKey: Self.askedOnFirstMessageKey) }
        nonmutating set { defaults.set(newValue, forKey: Self.askedOnFirstMessageKey) }
    }
}

enum PushClosedAppStatus: Equatable, Sendable {
    case checking
    case off
    case oldMac
    case relayOff
    case relayNoKey
    case ready
    case failed(String)

    var note: String {
        switch self {
        case .checking: return NotificationCopy.checking
        case .off: return NotificationCopy.offNote
        case .oldMac: return NotificationCopy.oldMac
        case .relayOff: return NotificationCopy.relayOff
        case .relayNoKey: return NotificationCopy.relayNoKey
        case .ready: return NotificationCopy.readyRelay
        case let .failed(message): return message
        }
    }

    static func resolve(
        choice: NotificationChoice,
        isUnsupported: Bool,
        hasAPNSToken: Bool = false,
        response: PushRegistrationResponse?,
        serverStatus: ServerStatus?,
        lastError: String?
    ) -> PushClosedAppStatus {
        guard choice != .off else { return .off }
        if isUnsupported { return .oldMac }
        if let lastError, !lastError.isEmpty { return .failed(lastError) }
        if let response {
            if !response.relayEnabled { return .relayOff }
            if !response.apnsConfigured { return .relayNoKey }
            if response.pushReady && hasAPNSToken { return .ready }
            return .checking
        }
        if let serverStatus, serverStatus.wormholeURL == nil {
            return .relayOff
        }
        return .checking
    }
}

/// Tracks phone presence transitions so delayed completions from superseded requests cannot overwrite state.
struct PhonePresenceSequencer: Equatable, Sendable {
    static let heartbeatInterval: TimeInterval = 20

    private(set) var generation: UInt64 = 0
    private(set) var lastSentActive: Bool?
    private(set) var lastSentSessionID: String?
    private(set) var lastSentAt: Date?
    private(set) var isUnsupported = false

    mutating func reset() {
        generation &+= 1
        lastSentActive = nil
        lastSentSessionID = nil
        lastSentAt = nil
        isUnsupported = false
    }

    mutating func begin(
        active: Bool,
        sessionID: String?,
        force: Bool = false,
        now: Date = Date()
    ) -> UInt64? {
        guard !isUnsupported else { return nil }
        let normalizedSessionID = active ? sessionID : nil
        let unchanged = lastSentActive == active && lastSentSessionID == normalizedSessionID
        if !force, unchanged, let lastSentAt,
           now.timeIntervalSince(lastSentAt) < Self.heartbeatInterval {
            return nil
        }
        generation &+= 1
        return generation
    }

    @discardableResult
    mutating func markSent(
        generation sentGeneration: UInt64,
        active: Bool,
        sessionID: String?,
        at now: Date = Date()
    ) -> Bool {
        guard sentGeneration == generation else { return false }
        lastSentActive = active
        lastSentSessionID = active ? sessionID : nil
        lastSentAt = now
        return true
    }

    @discardableResult
    mutating func markUnsupported(generation failedGeneration: UInt64) -> Bool {
        guard failedGeneration == generation else { return false }
        isUnsupported = true
        return true
    }
}

// MARK: - Deep links

enum DeepLink: Equatable, Sendable {
    case pair(URL)
    case session(id: String?)
    case ignore
}

enum DeepLinkRouter {
    static func route(for url: URL) -> DeepLink {
        guard let scheme = url.scheme?.lowercased(),
              scheme == "hypergravity" || scheme == "museremote",
              let host = url.host?.lowercased() else {
            return .ignore
        }
        switch host {
        case "pair":
            return .pair(url)
        case "session":
            let segments = url.pathComponents.filter { $0 != "/" && !$0.isEmpty }
            guard segments.count == 1 else {
                return .session(id: nil)
            }
            let raw = segments[0].trimmingCharacters(in: .whitespacesAndNewlines)
            guard !raw.isEmpty,
                  raw != ".",
                  raw != "..",
                  !raw.contains("/"),
                  !raw.contains("\\"),
                  !raw.contains("?"),
                  !raw.contains("#"),
                  raw.rangeOfCharacter(from: .whitespacesAndNewlines) == nil else {
                return .session(id: nil)
            }
            return .session(id: raw)
        default:
            return .ignore
        }
    }
}

// MARK: - Banner actions and reconciliation

enum NotificationNavigationTarget: Equatable, Sendable {
    case approvalByID(sessionID: String, asksID: String, requiresFaceID: Bool)
    case chatQuestion(sessionID: String, questionID: String)
    case chatEnv(sessionID: String)
    case chat(sessionID: String)
}

enum NotificationActionDispatcher {
    static func resolve(
        actionIdentifier: String,
        categoryIdentifier: String,
        userInfo: [AnyHashable: Any]
    ) -> NotificationTapOutcome {
        if actionIdentifier == UNNotificationDismissActionIdentifier {
            return .ignore
        }
        let actionID: NotificationActionID?
        if actionIdentifier == UNNotificationDefaultActionIdentifier {
            actionID = nil
        } else if let known = NotificationActionID(rawValue: actionIdentifier) {
            actionID = known
        } else {
            return .ignore
        }

        let category = NotificationCategory(rawValue: categoryIdentifier) ?? .plain
        let sessionID = trimmed(userInfo[NotificationDecrypter.sessionIDKey] as? String)
        let asksID = trimmed(userInfo[NotificationDecrypter.asksIDKey] as? String)
        let why = trimmed(userInfo[NotificationDecrypter.whyKey] as? String)
        // Fail closed if notification metadata is missing.
        let atStake = (userInfo[NotificationDecrypter.atStakeKey] as? Bool) ?? true
        let fitsBanner = (userInfo[NotificationDecrypter.fitsBannerKey] as? Bool) ?? false

        let isApprovalCategory: Bool = switch category {
        case .commandSafe, .commandSafeAlways, .commandAtStake, .commandReview: true
        case .answer, .plain: false
        }

        if isApprovalCategory, (actionID == .allow || actionID == .alwaysAllow), !fitsBanner {
            guard let sessionID, let asksID else { return .ignore }
            return .openApproval(
                sessionID: sessionID,
                asksID: asksID,
                requiresFaceID: atStake || category == .commandAtStake
            )
        }

        return NotificationPolicy.resolveTap(
            actionID: actionID,
            category: category,
            sessionID: sessionID,
            asksID: asksID,
            why: why,
            atStake: atStake
        )
    }

    static func navigationTarget(
        for outcome: NotificationTapOutcome,
        asksID: String?
    ) -> NotificationNavigationTarget? {
        switch outcome {
        case let .openApproval(sessionID, approvalID, requiresFaceID):
            return .approvalByID(sessionID: sessionID, asksID: approvalID, requiresFaceID: requiresFaceID)
        case let .openSession(sessionID, why):
            if why == "question", let questionID = trimmed(asksID) {
                return .chatQuestion(sessionID: sessionID, questionID: questionID)
            }
            if why == "secret" {
                return .chatEnv(sessionID: sessionID)
            }
            return .chat(sessionID: sessionID)
        case .sendDecision, .ignore:
            return nil
        }
    }

    private static func trimmed(_ raw: String?) -> String? {
        guard let value = raw?.trimmingCharacters(in: .whitespacesAndNewlines), !value.isEmpty else {
            return nil
        }
        return value
    }
}

enum BannerSendResult: Equatable, Sendable {
    case sent
    case conflict
    case skippedDuplicate
    case cancelled
    case failed
}

/// Deduplicates concurrent banner taps for the same `asks` ID and maps HTTP responses.
actor NotificationActionCoordinator {
    private var inFlightAsksIDs: Set<String> = []

    func runDecision(
        decision: String,
        asksID: String,
        sessionID: String,
        eventID: String?,
        send: @Sendable (String, String, String) async throws -> Void,
        onDismiss: @Sendable ([String]) async -> Void,
        onFailure: @Sendable () async -> Void
    ) async -> BannerSendResult {
        let key = asksID.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !key.isEmpty, inFlightAsksIDs.insert(key).inserted else {
            return .skippedDuplicate
        }
        defer { inFlightAsksIDs.remove(key) }

        let dismissIDs = eventID.map { $0.trimmingCharacters(in: .whitespacesAndNewlines) }
            .flatMap { $0.isEmpty ? nil : [$0] } ?? []

        do {
            try await send(decision, sessionID, key)
            if !dismissIDs.isEmpty {
                await onDismiss(dismissIDs)
            }
            return .sent
        } catch let error as APIError where error.statusCode == 409 {
            if !dismissIDs.isEmpty {
                await onDismiss(dismissIDs)
            }
            return .conflict
        } catch {
            if error.isCancellation { return .cancelled }
            await onFailure()
            return .failed
        }
    }
}

enum NotificationReconciler {
    /// True when a local session update changed state that affects banners, badges, or the Live Activity.
    static func shouldSync(old: SessionSummary, new: SessionSummary) -> Bool {
        old.work != new.work
            || old.hasPendingApproval != new.hasPendingApproval
            || old.hasPendingQuestion != new.hasPendingQuestion
            || old.isActive != new.isActive
            || old.activeState != new.activeState
            || old.activeStartedAt != new.activeStartedAt
            || old.title != new.title
    }

    /// Returns system request identifiers whose `userInfo["event_id"]` is no longer active.
    /// Records without an `event_id` (such as local unreachable error notices) stay untouched.
    static func staleIdentifiers(
        in delivered: [DeliveredNotificationRecord],
        activeEventIDs: Set<String>
    ) -> [String] {
        var seen: Set<String> = []
        var result: [String] = []
        for record in delivered {
            guard let eventID = record.eventID?.trimmingCharacters(in: .whitespacesAndNewlines),
                  !eventID.isEmpty,
                  !activeEventIDs.contains(eventID),
                  seen.insert(record.requestIdentifier).inserted else {
                continue
            }
            result.append(record.requestIdentifier)
        }
        return result
    }

    static func reconcile(
        activeEventIDs: Set<String>,
        in center: any DeliveredNotificationCenter,
        completion: (() -> Void)? = nil
    ) {
        center.fetchDeliveredRecords { delivered in
            let stale = staleIdentifiers(in: delivered, activeEventIDs: activeEventIDs)
            if !stale.isEmpty {
                center.removeDeliveredNotifications(withIdentifiers: stale)
            }
            completion?()
        }
    }

    static func reconcile(
        sessions: [SessionSummary],
        in center: any DeliveredNotificationCenter,
        completion: (() -> Void)? = nil
    ) {
        reconcile(
            activeEventIDs: WorkNotifications.activeEventIDs(in: sessions),
            in: center,
            completion: completion
        )
    }
}

// MARK: - Face ID policy

/// View-independent Face ID and device passcode gate.
///
/// `.env` caches a passing check while its screen stays open; at-stake notification approvals
/// pass `cachesResult: false` so every confirmation prompts again.
@MainActor
final class FaceCheckGate {
    struct NoPasscodeError: LocalizedError, Equatable, Sendable {
        let message: String
        var errorDescription: String? { message }
    }

    let reason: String
    let noPasscodeMessage: String
    let cachesResult: Bool
    private(set) var isKnown = false

    private let canEvaluate: () -> Bool
    private let evaluate: (String) async -> Bool

    init(
        reason: String,
        noPasscodeMessage: String,
        cachesResult: Bool = true,
        canEvaluate: @escaping () -> Bool,
        evaluate: @escaping (String) async -> Bool
    ) {
        self.reason = reason
        self.noPasscodeMessage = noPasscodeMessage
        self.cachesResult = cachesResult
        self.canEvaluate = canEvaluate
        self.evaluate = evaluate
    }

    func ask() async throws -> Bool {
        if cachesResult, isKnown {
            return true
        }
        guard canEvaluate() else {
            throw NoPasscodeError(message: noPasscodeMessage)
        }
        let passed = await evaluate(reason)
        isKnown = cachesResult ? passed : false
        return passed
    }

    func forget() {
        isKnown = false
    }
}
