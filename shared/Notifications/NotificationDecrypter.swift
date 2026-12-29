import Foundation
import UserNotifications

/// A delivered notification reduced to its system request identifier and tagged event ID.
struct DeliveredNotificationRecord: Equatable, Sendable {
    let requestIdentifier: String
    let eventID: String?

    init(requestIdentifier: String, eventID: String?) {
        self.requestIdentifier = requestIdentifier
        self.eventID = eventID
    }

    init(requestIdentifier: String, userInfo: [AnyHashable: Any]) {
        self.requestIdentifier = requestIdentifier
        self.eventID = userInfo[NotificationDecrypter.eventIDKey] as? String
    }

    init(_ notification: UNNotification) {
        self.init(
            requestIdentifier: notification.request.identifier,
            userInfo: notification.request.content.userInfo
        )
    }
}

protocol DeliveredNotificationCenter: AnyObject {
    func fetchDeliveredRecords(completion: @escaping ([DeliveredNotificationRecord]) -> Void)
    func removeDeliveredNotifications(withIdentifiers identifiers: [String])
}

extension UNUserNotificationCenter: DeliveredNotificationCenter {
    func fetchDeliveredRecords(completion: @escaping ([DeliveredNotificationRecord]) -> Void) {
        getDeliveredNotifications { notifications in
            completion(notifications.map(DeliveredNotificationRecord.init))
        }
    }
}

/// Output produced by decrypting one APNs notification envelope.
struct DecryptedNotification: Equatable, Sendable {
    let didDecrypt: Bool
    let title: String
    let subtitle: String?
    let body: String
    let category: NotificationCategory
    let hasSound: Bool
    let badge: Int?
    let threadIdentifier: String?
    let eventID: String?
    let sessionID: String?
    let asksID: String?
    let why: String?
    let state: String?
    let atStake: Bool?
    let fitsBanner: Bool?
    let dismissIDs: [String]
    let payload: PushPayload?
    var serverID: String? = nil
    var computerKey: String? = nil
}

/// Decrypts `PushBox` envelopes and matches `dismiss_ids` against delivered `event_id` tags.
enum NotificationDecrypter {
    static let boxKey = "box"
    static let eventIDKey = "event_id"
    static let sessionIDKey = "session_id"
    static let asksIDKey = "asks_id"
    static let whyKey = "why"
    static let stateKey = "state"
    static let atStakeKey = "at_stake"
    static let fitsBannerKey = "fits_banner"
    static let serverIDKey = "server_id"
    static let computerKeyKey = "computer_key"

    private static let snapshotLock = NSLock()
    private static let snapshotLockURL: URL = {
        let base = FileManager.default.containerURL(
            forSecurityApplicationGroupIdentifier: GlanceSnapshotStore.defaultAppGroup
        ) ?? FileManager.default.temporaryDirectory
        return base.appendingPathComponent("glance.snapshot.lock")
    }()

    static var fallback: DecryptedNotification {
        DecryptedNotification(
            didDecrypt: false,
            title: NotificationCopy.appName,
            subtitle: nil,
            body: NotificationCopy.fallbackBody,
            category: .plain,
            hasSound: false,
            badge: nil,
            threadIdentifier: nil,
            eventID: nil,
            sessionID: nil,
            asksID: nil,
            why: nil,
            state: nil,
            atStake: nil,
            fitsBanner: nil,
            dismissIDs: [],
            payload: nil
        )
    }

    static func decrypt(userInfo: [AnyHashable: Any], keys: PhoneKeys?) -> DecryptedNotification {
        guard let box = userInfo[boxKey] as? String, !box.isEmpty, let keys else {
            return fallback
        }
        guard let payload = try? PushBox.open(PushPayload.self, from: box, keys: keys) else {
            return fallback
        }
        return makeResult(from: payload)
    }

    static func decrypt(userInfo: [AnyHashable: Any], entries: [PushKeyEntry]) -> DecryptedNotification {
        guard let box = userInfo[boxKey] as? String, !box.isEmpty, !entries.isEmpty else {
            return fallback
        }
        for entry in entries {
            guard let keys = entry.keys,
                  let payload = try? PushBox.open(PushPayload.self, from: box, keys: keys) else {
                continue
            }
            var result = makeResult(from: payload)
            result.serverID = entry.serverID
            result.computerKey = entry.computerKey
            return result
        }
        return fallback
    }

    static func decrypt(userInfo: [AnyHashable: Any], keyStore: any PushKeyReading = PushKeyStore.shared) -> DecryptedNotification {
        let entries = keyStore.loadAll()
        if !entries.isEmpty {
            return decrypt(userInfo: userInfo, entries: entries)
        }
        return decrypt(userInfo: userInfo, keys: keyStore.load())
    }

    static func makeResult(from payload: PushPayload) -> DecryptedNotification {
        if payload.kind == .clear {
            return DecryptedNotification(
                didDecrypt: true,
                title: NotificationCopy.appName,
                subtitle: nil,
                body: NotificationCopy.fallbackBody,
                category: .plain,
                hasSound: false,
                badge: payload.badge.map(NotificationPolicy.badgeCount(needsYou:)),
                threadIdentifier: nil,
                eventID: nil,
                sessionID: nil,
                asksID: nil,
                why: nil,
                state: nil,
                atStake: nil,
                fitsBanner: nil,
                dismissIDs: uniqueTrimmed(payload.dismissIDs),
                payload: payload
            )
        }

        let decision = NotificationPolicy.decision(for: payload, isMac: false)
        let eventID = trimmed(decision.eventID)
        let dismissIDs = uniqueTrimmed(decision.dismissIDs).filter { $0 != eventID }
        return DecryptedNotification(
            didDecrypt: true,
            title: decision.title,
            subtitle: decision.subtitle,
            body: decision.body,
            category: decision.category,
            hasSound: decision.hasSound,
            badge: decision.badge,
            threadIdentifier: decision.threadIdentifier,
            eventID: eventID,
            sessionID: decision.sessionID,
            asksID: decision.asksID,
            why: payload.why.flatMap(trimmed),
            state: payload.state.flatMap(trimmed),
            atStake: payload.atStake,
            fitsBanner: payload.fitsBanner,
            dismissIDs: dismissIDs,
            payload: payload
        )
    }

    static func applyFallback(to content: UNMutableNotificationContent) {
        apply(fallback, to: content)
    }

    static func apply(_ result: DecryptedNotification, to content: UNMutableNotificationContent) {
        content.title = result.title
        content.subtitle = result.subtitle ?? ""
        content.body = result.body
        content.categoryIdentifier = result.category.rawValue
        content.sound = result.hasSound ? .default : nil
        content.threadIdentifier = result.threadIdentifier ?? ""
        if let badge = result.badge {
            content.badge = NSNumber(value: badge)
        } else {
            content.badge = nil
        }

        var userInfo = content.userInfo
        // Remove ciphertext and any unauthenticated plaintext keys so fallback never exposes actions.
        userInfo.removeValue(forKey: boxKey)
        set(eventIDKey, to: result.eventID, in: &userInfo)
        set(sessionIDKey, to: result.sessionID, in: &userInfo)
        set(asksIDKey, to: result.asksID, in: &userInfo)
        set(whyKey, to: result.why, in: &userInfo)
        set(stateKey, to: result.state, in: &userInfo)
        set(atStakeKey, to: result.atStake, in: &userInfo)
        set(fitsBannerKey, to: result.fitsBanner, in: &userInfo)
        set(serverIDKey, to: result.serverID, in: &userInfo)
        set(computerKeyKey, to: result.computerKey, in: &userInfo)
        content.userInfo = userInfo
    }

    /// Maps `dismiss_ids` to the random system `request.identifier` values assigned by APNs.
    static func identifiersToRemove(
        matching dismissIDs: [String],
        in delivered: [DeliveredNotificationRecord]
    ) -> [String] {
        let targets = Set(uniqueTrimmed(dismissIDs))
        guard !targets.isEmpty else { return [] }
        var seen: Set<String> = []
        var result: [String] = []
        for record in delivered {
            guard let eventID = record.eventID.flatMap(trimmed),
                  targets.contains(eventID),
                  seen.insert(record.requestIdentifier).inserted else {
                continue
            }
            result.append(record.requestIdentifier)
        }
        return result
    }

    static func sweepDelivered(
        matching dismissIDs: [String],
        in center: any DeliveredNotificationCenter,
        completion: (() -> Void)? = nil
    ) {
        let targets = uniqueTrimmed(dismissIDs)
        guard !targets.isEmpty else {
            completion?()
            return
        }
        center.fetchDeliveredRecords { delivered in
            let identifiers = identifiersToRemove(matching: targets, in: delivered)
            if !identifiers.isEmpty {
                center.removeDeliveredNotifications(withIdentifiers: identifiers)
            }
            completion?()
        }
    }

    /// Returns true when an incoming alert push must leave the cached `top` session untouched.
    ///
    /// Guards `summary_*` reasons and lower-priority alerts whenever `payload.top` is absent.
    static func shouldPreserveTop(
        for payload: PushPayload,
        current: GlanceSnapshot,
        nextCounts: GlanceCounts
    ) -> Bool {
        guard payload.kind == .alert, payload.top == nil else {
            return false
        }
        let why = payload.why.flatMap(trimmed) ?? ""
        if why.hasPrefix("summary_") {
            return true
        }
        if let currentTop = current.top, isTopCountExhausted(currentTop, in: nextCounts) {
            return false
        }
        let state = payload.state.flatMap(trimmed) ?? ""
        if state == "ready" || state == "done" {
            return true
        }
        if state == "working" && nextCounts.needsYou > 0 {
            return true
        }
        if state.isEmpty {
            let isReadyReason = !why.isEmpty
                && NotificationPolicy.shouldAlert(why: why, choice: .alsoReady)
                && !NotificationPolicy.shouldAlert(why: why, choice: .needsYou)
            if isReadyReason {
                return true
            }
            if nextCounts.needsYou > 0 {
                let isNeedsYouReason = !why.isEmpty
                    && NotificationPolicy.shouldAlert(why: why, choice: .needsYou)
                let hasLiveNeedsYouTop = payload.live.map {
                    $0.phase == .needsYou
                        && $0.sessionID.flatMap(trimmed) != nil
                        && ($0.title.flatMap(trimmed) != nil || $0.body.flatMap(trimmed) != nil)
                } ?? false
                if !isNeedsYouReason && !hasLiveNeedsYouTop {
                    return true
                }
            }
        }
        return false
    }

    /// Merges one decrypted push payload into the cached snapshot while protecting `top` on
    /// `summary_*` and lower-priority alerts and preserving omitted `limits`, `widgets`, and `supportsPinLater`.
    static func mergeGlanceSnapshot(
        current: GlanceSnapshot?,
        payload: PushPayload,
        now: Date = Date()
    ) -> GlanceSnapshot {
        let base = current ?? .empty
        var next = base.applying(push: payload, now: now)
        let isActive = next.counts.needsYou > 0 || next.counts.working > 0
        guard !next.counts.isEmpty else {
            next.top = nil
            next.startedAt = nil
            return next
        }
        if shouldPreserveTop(for: payload, current: base, nextCounts: next.counts) {
            next.top = base.top
            next.startedAt = isActive ? (payload.live?.startedAt ?? base.startedAt ?? next.startedAt) : nil
        }
        // Clear a carried-over top session when its state count dropped to zero (for example, after a ready alert).
        if payload.kind == .alert,
           payload.top == nil,
           let currentTop = base.top,
           next.top == currentTop,
           isTopCountExhausted(currentTop, in: next.counts) {
            next.top = nil
        }
        if !isActive {
            next.startedAt = nil
        }
        return next
    }

    /// Writes the merged `GlanceSnapshot` for a decrypted notification, skipping failed decrypts.
    @discardableResult
    static func updateGlanceSnapshot(
        for result: DecryptedNotification,
        store: GlanceSnapshotStore = GlanceSnapshotStore(),
        now: Date = Date()
    ) -> GlanceSnapshot? {
        guard result.didDecrypt, let payload = result.payload else {
            return nil
        }
        return withSnapshotLock {
            let next = mergeGlanceSnapshot(current: store.load(), payload: payload, now: now)
            store.save(next)
            return next
        }
    }

    private static func isTopCountExhausted(_ top: GlanceTopSession, in counts: GlanceCounts) -> Bool {
        switch trimmed(top.state) {
        case "needs_you": return counts.needsYou == 0
        case "working": return counts.working == 0
        case "ready": return counts.ready == 0
        default: return false
        }
    }

    /// Coordinates snapshot read-modify-write sequences across threads and extension processes.
    private static func withSnapshotLock<T>(_ body: () -> T) -> T {
        snapshotLock.lock()
        defer { snapshotLock.unlock() }
        var coordError: NSError?
        var result: T?
        let coordinator = NSFileCoordinator(filePresenter: nil)
        coordinator.coordinate(writingItemAt: snapshotLockURL, options: [], error: &coordError) { _ in
            result = body()
        }
        if let result {
            return result
        }
        return body()
    }

    private static func set(_ key: String, to value: Any?, in userInfo: inout [AnyHashable: Any]) {
        if let value {
            userInfo[key] = value
        } else {
            userInfo.removeValue(forKey: key)
        }
    }

    private static func uniqueTrimmed(_ values: [String]) -> [String] {
        var seen: Set<String> = []
        var result: [String] = []
        for value in values {
            guard let clean = trimmed(value), seen.insert(clean).inserted else { continue }
            result.append(clean)
        }
        return result
    }

    private static func trimmed(_ raw: String) -> String? {
        let value = raw.trimmingCharacters(in: .whitespacesAndNewlines)
        return value.isEmpty ? nil : value
    }
}
