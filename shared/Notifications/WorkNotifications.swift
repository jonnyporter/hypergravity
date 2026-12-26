import Foundation

/// Adapts `Work` and `SessionSummary` to `PushPayload`, badge counts, and `LiveState`.
///
/// Kept separate from `NotificationPolicy` so notification and widget extensions do not have to
/// compile the app's session models.
enum WorkNotifications {
    struct Counts: Equatable, Sendable {
        var needsYou = 0
        var working = 0
        var ready = 0
    }

    static func effectiveState(of session: SessionSummary) -> Work.State {
        if let work = session.work {
            return work.state
        }
        if session.hasPendingApproval || session.hasPendingQuestion {
            return .needsYou
        }
        return session.isActive ? .working : .done
    }

    static func counts(for sessions: [SessionSummary]) -> Counts {
        var result = Counts()
        for session in sessions {
            switch effectiveState(of: session) {
            case .needsYou: result.needsYou += 1
            case .working: result.working += 1
            case .ready: result.ready += 1
            case .done: break
            }
        }
        return result
    }

    static func badgeCount(for sessions: [SessionSummary]) -> Int {
        NotificationPolicy.badgeCount(needsYou: counts(for: sessions).needsYou)
    }

    static func badgeLabel(for sessions: [SessionSummary]) -> String? {
        NotificationPolicy.badgeLabel(needsYou: counts(for: sessions).needsYou)
    }

    /// Derives the Lock Screen snapshot from live session summaries.
    static func liveState(
        from sessions: [SessionSummary],
        previous: LiveState? = nil,
        now: Date = Date()
    ) -> LiveState {
        let totals = counts(for: sessions)
        let activeSessions = sessions.filter {
            let state = effectiveState(of: $0)
            return state == .needsYou || state == .working
        }
        let top = activeSessions.min(by: precedes)
        let earliestStart = activeSessions
            .compactMap { $0.activeStartedAt.flatMap(TimestampFormatter.parse)?.timeIntervalSince1970 }
            .min()

        return NotificationPolicy.reduceLive(
            current: previous,
            needsYou: totals.needsYou,
            working: totals.working,
            ready: totals.ready,
            topTitle: top?.title,
            topBody: top?.work?.line,
            topSessionID: top?.id,
            startedAt: earliestStart,
            now: now
        )
    }

    static func eventID(for session: SessionSummary) -> String? {
        guard let work = session.work else { return nil }
        if let explicit = work.eventID?.trimmingCharacters(in: .whitespacesAndNewlines), !explicit.isEmpty {
            return explicit
        }
        if let asks = work.asks {
            return "\(asks.kind):\(asks.id)"
        }
        return "work:\(session.id):\(work.why):\(work.order)"
    }

    static func activeEventIDs(in sessions: [SessionSummary]) -> Set<String> {
        Set(sessions.compactMap { session in
            guard let work = session.work else { return nil }
            let isOpen = work.state == .needsYou || (work.state == .ready && !work.isSeen)
            return isOpen ? eventID(for: session) : nil
        })
    }

    static func payload(
        for session: SessionSummary,
        badge: Int,
        quiet: Bool = false,
        dismissIDs: [String] = [],
        live: LiveState? = nil
    ) -> PushPayload? {
        guard let work = session.work, let id = eventID(for: session) else { return nil }
        let body = work.line.trimmingCharacters(in: .whitespacesAndNewlines)
        return PushPayload(
            kind: .alert,
            eventID: id,
            sessionID: session.id,
            title: session.title,
            project: session.workspaceName,
            body: body.isEmpty ? nil : body,
            why: work.why,
            asksID: work.asks?.id,
            atStake: work.asks?.atStake ?? true,
            fitsBanner: work.asks?.fitsBanner ?? false,
            mayAlways: work.offers(.alwaysAllow) != nil,
            badge: badge,
            quiet: quiet || work.state == .ready,
            dismissIDs: dismissIDs,
            live: live,
            state: work.state.rawValue
        )
    }

    static func decision(
        for session: SessionSummary,
        choice: NotificationChoice,
        badge: Int,
        quiet: Bool = false,
        dismissIDs: [String] = [],
        live: LiveState? = nil,
        isMac: Bool = false
    ) -> NotificationDecision? {
        guard let work = session.work,
              NotificationPolicy.shouldAlert(state: work.state.rawValue, choice: choice),
              let payload = payload(for: session, badge: badge, quiet: quiet, dismissIDs: dismissIDs, live: live) else {
            return nil
        }
        return NotificationPolicy.decision(for: payload, isMac: isMac)
    }

    private static func precedes(_ lhs: SessionSummary, _ rhs: SessionSummary) -> Bool {
        let leftRank = rank(of: effectiveState(of: lhs))
        let rightRank = rank(of: effectiveState(of: rhs))
        if leftRank != rightRank { return leftRank < rightRank }
        let leftOrder = lhs.work?.order ?? Int.max
        let rightOrder = rhs.work?.order ?? Int.max
        if leftOrder != rightOrder { return leftOrder < rightOrder }
        if lhs.updatedAt != rhs.updatedAt { return lhs.updatedAt > rhs.updatedAt }
        return lhs.id < rhs.id
    }

    private static func rank(of state: Work.State) -> Int {
        switch state {
        case .needsYou: return 0
        case .working: return 1
        case .ready: return 2
        case .done: return 3
        }
    }
}
