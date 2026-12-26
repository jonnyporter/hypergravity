import Foundation

/// Headless presence state and throttling for `POST /api/presence` on the Mac.
struct MacPresenceModel: Equatable, Sendable {
    static let idleThreshold: TimeInterval = 60
    static let heartbeatInterval: TimeInterval = 20
    static let retryInterval: TimeInterval = 15

    private(set) var lastSent: PresenceUpdate?
    private(set) var lastSentAt: Date?
    private(set) var lastFailureAt: Date?
    private(set) var isUnsupported = false

    mutating func reset() {
        lastSent = nil
        lastSentAt = nil
        lastFailureAt = nil
        isUnsupported = false
    }

    mutating func markUnsupported() {
        isUnsupported = true
    }

    mutating func markSent(_ update: PresenceUpdate, at now: Date) {
        lastSent = update
        lastSentAt = now
        lastFailureAt = nil
    }

    mutating func markFailed(at now: Date) {
        lastFailureAt = now
    }

    func shouldSendInactiveOnStop(inFlightActive: Bool) -> Bool {
        !isUnsupported && (lastSent?.active == true || inFlightActive)
    }

    func makeUpdate(
        isAppActive: Bool,
        isScreenLocked: Bool,
        idleSeconds: TimeInterval,
        activeSessionID: String?,
        canAlertOnMac: Bool
    ) -> PresenceUpdate {
        let clampedIdle = max(0, idleSeconds.isFinite ? idleSeconds : Self.idleThreshold)
        // Only suppress phone alerts while Mac notifications can actually alert the person.
        let isActive = !isScreenLocked && clampedIdle < Self.idleThreshold && canAlertOnMac
        return PresenceUpdate(
            active: isActive,
            sessionID: isActive && isAppActive ? activeSessionID : nil,
            idleSeconds: clampedIdle
        )
    }

    func nextUpdate(
        isAppActive: Bool,
        isScreenLocked: Bool,
        idleSeconds: TimeInterval,
        activeSessionID: String?,
        canAlertOnMac: Bool,
        now: Date
    ) -> PresenceUpdate? {
        guard !isUnsupported else { return nil }
        let candidate = makeUpdate(
            isAppActive: isAppActive,
            isScreenLocked: isScreenLocked,
            idleSeconds: idleSeconds,
            activeSessionID: activeSessionID,
            canAlertOnMac: canAlertOnMac
        )
        if let lastFailureAt, now.timeIntervalSince(lastFailureAt) < Self.retryInterval {
            return nil
        }
        guard let lastSent, let lastSentAt else { return candidate }
        if candidate.active != lastSent.active || candidate.sessionID != lastSent.sessionID {
            return candidate
        }
        if candidate.active, now.timeIntervalSince(lastSentAt) >= Self.heartbeatInterval {
            return candidate
        }
        return nil
    }
}
