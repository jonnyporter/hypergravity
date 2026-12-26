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

    static let fallback = DecryptedNotification(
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

    static func decrypt(userInfo: [AnyHashable: Any], keys: PhoneKeys?) -> DecryptedNotification {
        guard let box = userInfo[boxKey] as? String, !box.isEmpty, let keys else {
            return fallback
        }
        guard let payload = try? PushBox.open(PushPayload.self, from: box, keys: keys) else {
            return fallback
        }
        return makeResult(from: payload)
    }

    static func decrypt(userInfo: [AnyHashable: Any], keyStore: any PushKeyReading = PushKeyStore.shared) -> DecryptedNotification {
        decrypt(userInfo: userInfo, keys: keyStore.load())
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
