import Foundation

/// macOS notification authorization state mirrored for Settings without importing UserNotifications.
enum NotificationPermission: Equatable, Sendable {
    case unknown
    case notDetermined
    case authorized
    case denied
}

/// View-independent notification rules, deduplication, dismissal, and Dock badge state for the Mac app.
struct MacNotificationState: Sendable {
    struct Snapshot: Equatable, Sendable {
        var sessions: [SessionSummary]
        var approvals: [ApprovalRequest]
        var questions: [UserQuestion]
        var isAfterLoss = false
        var choice: NotificationChoice
        var isAppActive: Bool
        var activeSessionID: String?
        var now = Date()
    }

    struct Told: Equatable, Sendable {
        let eventID: String
        let sessionID: String
        let state: String
        let why: String?
        let atStake: Bool
        let approval: ApprovalRequest?
        let decision: NotificationDecision
    }

    struct Update: Equatable, Sendable {
        var toPost: [Told] = []
        var toDismiss: [String] = []
        var badgeLabel: String?
        var activeEventIDs: Set<String> = []
        var alertableEventIDs: Set<String> = []
    }

    struct CategorySpec: Equatable, Sendable {
        let identifier: String
        let actions: [NotificationActionSpec]
    }

    enum ActionResult: Equatable, Sendable {
        case decide(ApprovalRequest, ApprovalDecision)
        case open(sessionID: String, approval: ApprovalRequest?)
        case ignore
    }

    private struct Candidate {
        let told: Told
        let state: String
        let order: Int
        let isFallbackForNewHelper: Bool
        let replacesFallback: Bool
    }

    static let workGraceInterval: TimeInterval = 5
    private static let maxRememberedEventIDs = 2_000

    private(set) var isSeeded = false
    private(set) var activeEventIDs: Set<String> = []
    private(set) var alertableEventIDs: Set<String> = []
    private var told: [String: Told] = [:]
    private var liveApprovals: [String: (sessionID: String, approval: ApprovalRequest)] = [:]
    private var sentEventIDs: Set<String> = []
    private var sentOrder: [String] = []
    private var unseenEventIDs: Set<String> = []
    private var dismissedBySeen: Set<String> = []
    private var awaitingWorkSince: [String: Date] = [:]
    private var fallbackPosted: Set<String> = []
    private var previousSessions: [SessionSummary] = []
    private var legacyActiveBySession: [String: String] = [:]

    static var categories: [CategorySpec] {
        NotificationCategory.allCases.map { category in
            CategorySpec(
                identifier: category.rawValue,
                actions: NotificationPolicy.actions(for: category, isMac: true)
            )
        }
    }

    static func badgeLabel(for sessions: [SessionSummary], choice: NotificationChoice) -> String? {
        guard choice != .off else { return nil }
        return WorkNotifications.badgeLabel(for: sessions)
    }

    static func staleDeliveredIdentifiers(
        delivered: [(identifier: String, eventID: String?)],
        activeEventIDs: Set<String>
    ) -> [String] {
        delivered.compactMap { item in
            let key = item.eventID.flatMap(trimmed) ?? item.identifier
            return activeEventIDs.contains(key) ? nil : item.identifier
        }
    }

    func isActive(_ eventID: String) -> Bool {
        activeEventIDs.contains(eventID)
    }

    mutating func process(_ snapshot: Snapshot) -> Update {
        let badge = Self.badgeLabel(for: snapshot.sessions, choice: snapshot.choice)
        let needsYouCount = WorkNotifications.counts(for: snapshot.sessions).needsYou
        let previousByID = Dictionary(
            previousSessions.map { ($0.id, $0) },
            uniquingKeysWith: { first, _ in first }
        )

        var candidates: [Candidate] = []
        var nextActive: Set<String> = []
        var nextAlertable: Set<String> = []
        var currentEventIDs: Set<String> = []
        var nextLiveApprovals: [String: (sessionID: String, approval: ApprovalRequest)] = [:]
        var nextAwaitingWork: [String: Date] = [:]
        var nextLegacyActive: [String: String] = [:]
        let needsYouState = Work.State.needsYou.rawValue

        for session in snapshot.sessions {
            let order = session.work?.order ?? Int.max

            for approval in snapshot.approvals where approval.sessionID == session.id {
                let matchingWork = (session.work?.asks?.kind == "approval" && session.work?.asks?.id == approval.id)
                    ? session.work : nil
                let eventID = matchingWork.flatMap { Self.trimmed($0.eventID) } ?? "approval:\(approval.id)"
                currentEventIDs.insert(eventID)
                guard isStillActive(eventID: eventID, isSeen: matchingWork?.isSeen) else { continue }
                nextActive.insert(eventID)
                nextLiveApprovals[eventID] = (session.id, approval)
                if NotificationPolicy.shouldAlert(state: needsYouState, choice: snapshot.choice) {
                    nextAlertable.insert(eventID)
                }

                // Wait briefly for the helper's scrubbed stake wording on newer helpers before falling back.
                var replacesFallback = false
                if matchingWork != nil {
                    replacesFallback = fallbackPosted.contains(eventID)
                } else if session.work != nil, isSeeded {
                    let firstSeen = awaitingWorkSince[eventID] ?? snapshot.now
                    nextAwaitingWork[eventID] = firstSeen
                    if snapshot.now.timeIntervalSince(firstSeen) < Self.workGraceInterval {
                        continue
                    }
                }

                let rawBody = matchingWork.map(\.line) ?? SessionWords.sentence(approval)
                let cleanBody = Self.trimmed(rawBody.withoutMarks)
                let isSandboxed = approval.sandboxed == true
                let atStake = (matchingWork?.asks?.atStake ?? true) || !isSandboxed
                let fitsBanner = matchingWork != nil && (matchingWork?.asks?.fitsBanner ?? false) && isSandboxed
                let mayAlways = !atStake && fitsBanner && (matchingWork?.offers(.alwaysAllow) != nil)
                let payload = PushPayload(
                    kind: .alert,
                    eventID: eventID,
                    sessionID: session.id,
                    title: session.title,
                    project: session.workspaceName,
                    body: cleanBody,
                    why: "approval",
                    asksID: approval.id,
                    atStake: atStake,
                    fitsBanner: fitsBanner,
                    mayAlways: mayAlways,
                    badge: NotificationPolicy.badgeCount(needsYou: needsYouCount),
                    quiet: false,
                    state: needsYouState
                )
                let decision = NotificationPolicy.decision(for: payload, isMac: true)
                candidates.append(Candidate(
                    told: Told(
                        eventID: eventID,
                        sessionID: session.id,
                        state: needsYouState,
                        why: "approval",
                        atStake: atStake,
                        approval: approval,
                        decision: decision
                    ),
                    state: needsYouState,
                    order: order,
                    isFallbackForNewHelper: matchingWork == nil && session.work != nil,
                    replacesFallback: replacesFallback
                ))
            }

            for question in snapshot.questions where question.sessionID == session.id {
                let matchingWork = (session.work?.asks?.kind == "question" && session.work?.asks?.id == question.id)
                    ? session.work : nil
                let eventID = matchingWork.flatMap { Self.trimmed($0.eventID) } ?? "question:\(question.id)"
                currentEventIDs.insert(eventID)
                guard isStillActive(eventID: eventID, isSeen: matchingWork?.isSeen) else { continue }
                nextActive.insert(eventID)
                if NotificationPolicy.shouldAlert(state: needsYouState, choice: snapshot.choice) {
                    nextAlertable.insert(eventID)
                }

                var replacesFallback = false
                if matchingWork != nil {
                    replacesFallback = fallbackPosted.contains(eventID)
                } else if session.work != nil, isSeeded {
                    let firstSeen = awaitingWorkSince[eventID] ?? snapshot.now
                    nextAwaitingWork[eventID] = firstSeen
                    if snapshot.now.timeIntervalSince(firstSeen) < Self.workGraceInterval {
                        continue
                    }
                }

                let rawBody = matchingWork.map(\.line) ?? question.question
                let payload = PushPayload(
                    kind: .alert,
                    eventID: eventID,
                    sessionID: session.id,
                    title: session.title,
                    project: session.workspaceName,
                    body: Self.trimmed(rawBody.withoutMarks),
                    why: "question",
                    asksID: question.id,
                    badge: NotificationPolicy.badgeCount(needsYou: needsYouCount),
                    quiet: false,
                    state: needsYouState
                )
                let decision = NotificationPolicy.decision(for: payload, isMac: true)
                candidates.append(Candidate(
                    told: Told(
                        eventID: eventID,
                        sessionID: session.id,
                        state: needsYouState,
                        why: "question",
                        atStake: true,
                        approval: nil,
                        decision: decision
                    ),
                    state: needsYouState,
                    order: order,
                    isFallbackForNewHelper: matchingWork == nil && session.work != nil,
                    replacesFallback: replacesFallback
                ))
            }

            if let work = session.work {
                // Approvals and questions post only alongside their live request objects above.
                if work.asks?.kind == "approval" || work.asks?.kind == "question" { continue }
                guard work.state == .needsYou || work.state == .ready else { continue }
                guard let eventID = WorkNotifications.eventID(for: session) else { continue }
                currentEventIDs.insert(eventID)
                if work.state == .ready, work.isSeen { continue }
                guard isStillActive(eventID: eventID, isSeen: work.isSeen) else { continue }
                guard var payload = WorkNotifications.payload(for: session, badge: needsYouCount) else { continue }
                payload.body = payload.body.flatMap { Self.trimmed($0.withoutMarks) }
                nextActive.insert(eventID)
                if NotificationPolicy.shouldAlert(state: work.state.rawValue, choice: snapshot.choice) {
                    nextAlertable.insert(eventID)
                }
                let decision = NotificationPolicy.decision(for: payload, isMac: true)
                candidates.append(Candidate(
                    told: Told(
                        eventID: eventID,
                        sessionID: session.id,
                        state: work.state.rawValue,
                        why: work.why,
                        atStake: payload.atStake,
                        approval: nil,
                        decision: decision
                    ),
                    state: work.state.rawValue,
                    order: order,
                    isFallbackForNewHelper: false,
                    replacesFallback: false
                ))
            } else if let was = previousByID[session.id], was.isActive, !session.isActive, !session.isWaiting {
                let legacy = Self.legacyCandidate(
                    session: session,
                    isAfterLoss: snapshot.isAfterLoss,
                    badge: needsYouCount
                )
                currentEventIDs.insert(legacy.told.eventID)
                nextActive.insert(legacy.told.eventID)
                if NotificationPolicy.shouldAlert(state: legacy.state, choice: snapshot.choice) {
                    nextAlertable.insert(legacy.told.eventID)
                }
                nextLegacyActive[session.id] = legacy.told.eventID
                candidates.append(legacy)
            } else if !session.isActive, !session.isWaiting, let existing = legacyActiveBySession[session.id] {
                currentEventIDs.insert(existing)
                nextActive.insert(existing)
                let legacyState = existing.hasPrefix("done:") ? Work.State.ready.rawValue : needsYouState
                if NotificationPolicy.shouldAlert(state: legacyState, choice: snapshot.choice) {
                    nextAlertable.insert(existing)
                }
                nextLegacyActive[session.id] = existing
            }
        }

        previousSessions = snapshot.sessions
        legacyActiveBySession = nextLegacyActive
        activeEventIDs = nextActive
        alertableEventIDs = nextAlertable
        liveApprovals = nextLiveApprovals
        awaitingWorkSince = nextAwaitingWork
        unseenEventIDs.formIntersection(nextActive)
        dismissedBySeen.formIntersection(currentEventIDs)
        fallbackPosted.formIntersection(nextActive)

        if !isSeeded {
            isSeeded = true
            for eventID in nextActive { rememberSent(eventID) }
            pruneRemembered(keeping: nextActive)
            return Update(
                toPost: [],
                toDismiss: [],
                badgeLabel: badge,
                activeEventIDs: nextActive,
                alertableEventIDs: nextAlertable
            )
        }

        var toDismiss: [String] = []
        for (eventID, item) in told
        where !nextActive.contains(eventID) || !NotificationPolicy.shouldAlert(state: item.state, choice: snapshot.choice) {
            toDismiss.append(eventID)
        }
        for eventID in toDismiss {
            told.removeValue(forKey: eventID)
            fallbackPosted.remove(eventID)
        }

        var toPost: [Told] = []
        let ordered = candidates.sorted { lhs, rhs in
            if lhs.order != rhs.order { return lhs.order < rhs.order }
            return lhs.told.eventID < rhs.told.eventID
        }
        for candidate in ordered {
            let eventID = candidate.told.eventID
            guard candidate.replacesFallback || !sentEventIDs.contains(eventID) else { continue }
            if candidate.replacesFallback { fallbackPosted.remove(eventID) }
            rememberSent(eventID)

            let isLookingHere = snapshot.isAppActive && snapshot.activeSessionID == candidate.told.sessionID
            if isLookingHere { continue }
            guard NotificationPolicy.shouldAlert(state: candidate.state, choice: snapshot.choice) else { continue }
            if candidate.isFallbackForNewHelper { fallbackPosted.insert(eventID) }
            told[eventID] = candidate.told
            toPost.append(candidate.told)
        }

        pruneRemembered(keeping: nextActive)
        return Update(
            toPost: toPost,
            toDismiss: toDismiss.sorted(),
            badgeLabel: badge,
            activeEventIDs: nextActive,
            alertableEventIDs: nextAlertable
        )
    }

    func handleAction(
        eventID: String,
        actionID: NotificationActionID?,
        userInfoSessionID: String?
    ) -> ActionResult {
        guard let item = told[eventID] else {
            // Banners surviving an app restart keep working safely against live approvals.
            if let live = liveApprovals[eventID] {
                switch actionID {
                case .allow, .alwaysAllow, .review, nil:
                    return .open(sessionID: live.sessionID, approval: live.approval)
                case .deny:
                    return .decide(live.approval, .reject)
                case .answer:
                    return .open(sessionID: live.sessionID, approval: nil)
                }
            }
            switch actionID {
            case .review, .answer, nil:
                if let sessionID = Self.trimmed(userInfoSessionID) {
                    return .open(sessionID: sessionID, approval: nil)
                }
                return .ignore
            case .allow, .alwaysAllow, .deny:
                return .ignore
            }
        }

        let outcome = NotificationPolicy.resolveTap(
            actionID: actionID,
            category: item.decision.category,
            sessionID: item.sessionID,
            asksID: item.decision.asksID,
            why: item.why,
            atStake: item.atStake
        )
        switch outcome {
        case let .sendDecision(decision, _, _):
            guard let approval = item.approval else { return .ignore }
            switch decision {
            case "allow":
                guard item.decision.allowsBackgroundAllow, !item.atStake, approval.sandboxed == true else {
                    return .open(sessionID: item.sessionID, approval: approval)
                }
                return .decide(approval, .approve)
            case "always_allow":
                guard item.decision.allowsBackgroundAllow,
                      item.decision.category == .commandSafeAlways,
                      !item.atStake,
                      approval.sandboxed == true else {
                    return .open(sessionID: item.sessionID, approval: approval)
                }
                return .decide(approval, .approveAlways)
            case "refuse":
                return .decide(approval, .reject)
            default:
                return .ignore
            }
        case let .openApproval(sessionID, _, _):
            return .open(sessionID: sessionID, approval: item.approval)
        case let .openSession(sessionID, _):
            return .open(sessionID: sessionID, approval: nil)
        case .ignore:
            return .ignore
        }
    }

    // MARK: - Helpers

    /// Dismisses an event only after observing `seen` flip from `false` to `true`, so an older
    /// payload omitting `seen` (which defaults to `true`) stays active until resolved.
    private mutating func isStillActive(eventID: String, isSeen: Bool?) -> Bool {
        guard let isSeen else { return true }
        if !isSeen {
            unseenEventIDs.insert(eventID)
            dismissedBySeen.remove(eventID)
            return true
        }
        if unseenEventIDs.remove(eventID) != nil {
            dismissedBySeen.insert(eventID)
            return false
        }
        return !dismissedBySeen.contains(eventID)
    }

    private mutating func rememberSent(_ eventID: String) {
        if sentEventIDs.insert(eventID).inserted {
            sentOrder.append(eventID)
        }
    }

    private mutating func pruneRemembered(keeping active: Set<String>) {
        guard sentOrder.count > Self.maxRememberedEventIDs else { return }
        var dropCount = sentOrder.count - Self.maxRememberedEventIDs
        var kept: [String] = []
        kept.reserveCapacity(sentOrder.count)
        for id in sentOrder {
            if dropCount > 0 && !active.contains(id) {
                sentEventIDs.remove(id)
                dropCount -= 1
            } else {
                kept.append(id)
            }
        }
        sentOrder = kept
    }

    private static func legacyCandidate(
        session: SessionSummary,
        isAfterLoss: Bool,
        badge: Int
    ) -> Candidate {
        let eventID: String
        let state: String
        let why: String
        let body: String
        if isAfterLoss {
            eventID = "cutoff:\(session.id):\(session.updatedAt)"
            state = Work.State.needsYou.rawValue
            why = "failed"
            body = Copy.Screen.labelInterruptedBeforeFinishing // words: draft
        } else if case let .ended(ending) = RunState(session: session), ending.offersToGoOn {
            eventID = "stopped:\(session.id):\(session.updatedAt)"
            state = Work.State.needsYou.rawValue
            why = "stopped"
            body = [ending.title, ending.detail].compactMap { $0 }.joined(separator: ". ") + "."
        } else {
            eventID = "done:\(session.id):\(session.updatedAt)"
            state = Work.State.ready.rawValue
            why = "answered"
            body = Copy.Screen.labelDone2 // words: draft
        }
        let payload = PushPayload(
            kind: .alert,
            eventID: eventID,
            sessionID: session.id,
            title: session.title,
            project: session.workspaceName,
            body: body,
            why: why,
            badge: NotificationPolicy.badgeCount(needsYou: badge),
            quiet: state == Work.State.ready.rawValue,
            state: state
        )
        let decision = NotificationPolicy.decision(for: payload, isMac: true)
        return Candidate(
            told: Told(
                eventID: eventID,
                sessionID: session.id,
                state: state,
                why: why,
                atStake: false,
                approval: nil,
                decision: decision
            ),
            state: state,
            order: Int.max,
            isFallbackForNewHelper: false,
            replacesFallback: false
        )
    }

    private static func trimmed(_ raw: String?) -> String? {
        guard let value = raw?.trimmingCharacters(in: .whitespacesAndNewlines), !value.isEmpty else {
            return nil
        }
        return value
    }
}
