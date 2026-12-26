import Foundation

enum NotificationCategory: String, CaseIterable, Sendable {
    /// Safe allowlisted sandboxed command shown verbatim: Allow and Deny.
    case commandSafe = "hg_command_safe"
    /// Safe allowlisted sandboxed command shown verbatim: Allow, Deny, and Always here.
    case commandSafeAlways = "hg_command_safe_always"
    /// At-stake command shown verbatim: opens the app for review and Face ID before sending.
    case commandAtStake = "hg_command_at_stake"
    /// Truncated, multi-line, summarized, or unsandboxed approval: Review and Deny.
    case commandReview = "hg_command_review"
    /// Open question or `.env` secret request: Answer.
    case answer = "hg_answer"
    /// Informational state alert with no banner actions.
    case plain = "hg_plain"
}

enum NotificationActionID: String, CaseIterable, Sendable {
    case allow = "hg_allow"
    case alwaysAllow = "hg_always_allow"
    case review = "hg_review"
    case deny = "hg_deny"
    case answer = "hg_answer"
}

struct NotificationActionSpec: Equatable, Sendable {
    let id: NotificationActionID
    let title: String
    var requiresForeground = false
    var requiresAuthentication = false
    var isDestructive = false
}

struct NotificationDecision: Equatable, Sendable {
    let category: NotificationCategory
    let actions: [NotificationActionSpec]
    let requiresFaceID: Bool
    let allowsBackgroundAllow: Bool
    let title: String
    let subtitle: String?
    let body: String
    let hasSound: Bool
    let eventID: String
    let sessionID: String?
    let asksID: String?
    let badge: Int?
    let dismissIDs: [String]
    let threadIdentifier: String?
}

enum NotificationTapOutcome: Equatable, Sendable {
    case sendDecision(decision: String, asksID: String, sessionID: String)
    case openApproval(sessionID: String, asksID: String, requiresFaceID: Bool)
    case openSession(sessionID: String, why: String?)
    case ignore
}

/// View-independent notification rules shared by the Mac app, iPhone app, and service extension.
///
/// Depends only on `PushModels`, `LiveState`, and `NotificationCopy` so `HypergravityNotify`
/// stays well under the extension memory limit.
enum NotificationPolicy {
    static let maxBannerTitleLength = 48

    private static let needsYouReasons: Set<String> = [
        "approval", "question", "secret", "lost", "not_landed",
        "limit", "clash", "checks_failed", "failed", "stopped",
        "summary_needs_you",
    ]

    private static let readyReasons: Set<String> = [
        "ready", "checked", "unchecked", "no_checks",
        "changed", "answered", "committed", "request_open",
        "summary_ready",
    ]

    // MARK: - Choice notes

    static func title(for choice: NotificationChoice) -> String {
        switch choice {
        case .needsYou: return NotificationCopy.needsYou
        case .alsoReady: return NotificationCopy.alsoReady
        case .off: return NotificationCopy.off
        }
    }

    static func note(for choice: NotificationChoice) -> String {
        switch choice {
        case .needsYou: return NotificationCopy.needsYouNote
        case .alsoReady: return NotificationCopy.alsoReadyNote
        case .off: return NotificationCopy.offNote
        }
    }

    static func shouldAlert(state: String, choice: NotificationChoice) -> Bool {
        switch choice {
        case .off: return false
        case .needsYou: return state == "needs_you"
        case .alsoReady: return state == "needs_you" || state == "ready"
        }
    }

    static func shouldAlert(for payload: PushPayload, choice: NotificationChoice) -> Bool {
        guard choice != .off else { return false }
        if let state = payload.state.flatMap(trimmed) {
            return shouldAlert(state: state, choice: choice)
        }
        guard let why = payload.why.flatMap(trimmed) else { return false }
        return shouldAlert(why: why, choice: choice)
    }

    /// Legacy fallback when a push payload omits `state`.
    static func shouldAlert(why: String, choice: NotificationChoice) -> Bool {
        switch choice {
        case .off: return false
        case .needsYou: return needsYouReasons.contains(why)
        case .alsoReady: return needsYouReasons.contains(why) || readyReasons.contains(why)
        }
    }

    private static func isReadyOnly(for payload: PushPayload) -> Bool {
        if let state = payload.state.flatMap(trimmed) {
            return state == "ready"
        }
        return payload.why.map { readyReasons.contains($0) } ?? false
    }

    // MARK: - Categories and Face ID gating

    static func requiresFaceID(for payload: PushPayload) -> Bool {
        payload.why == "approval" && payload.atStake
    }

    static func allowsBackgroundAllow(for payload: PushPayload) -> Bool {
        payload.why == "approval"
            && !payload.atStake
            && payload.fitsBanner
            && trimmed(payload.body ?? "") != nil
            && trimmed(payload.asksID ?? "") != nil
            && trimmed(payload.sessionID ?? "") != nil
    }

    static func category(for payload: PushPayload) -> NotificationCategory {
        guard let why = payload.why else { return .plain }
        guard let cleanSessionID = payload.sessionID.flatMap(trimmed) else { return .plain }
        if why == "question" || why == "secret" {
            return .answer
        }
        guard why == "approval",
              payload.asksID.flatMap(trimmed) != nil,
              !cleanSessionID.isEmpty else {
            return .plain
        }
        if !payload.fitsBanner || trimmed(payload.body ?? "") == nil {
            return .commandReview
        }
        if payload.atStake {
            return .commandAtStake
        }
        return payload.mayAlways ? .commandSafeAlways : .commandSafe
    }

    static func actions(for category: NotificationCategory, isMac: Bool = false) -> [NotificationActionSpec] {
        switch category {
        case .commandSafe:
            return [
                NotificationActionSpec(id: .allow, title: NotificationCopy.allow, requiresAuthentication: true),
                NotificationActionSpec(
                    id: .deny,
                    title: NotificationCopy.deny,
                    requiresAuthentication: true,
                    isDestructive: true
                ),
            ]
        case .commandSafeAlways:
            return [
                NotificationActionSpec(id: .allow, title: NotificationCopy.allow, requiresAuthentication: true),
                NotificationActionSpec(
                    id: .deny,
                    title: NotificationCopy.deny,
                    requiresAuthentication: true,
                    isDestructive: true
                ),
                NotificationActionSpec(id: .alwaysAllow, title: NotificationCopy.alwaysHere, requiresForeground: true, requiresAuthentication: true),
            ]
        case .commandAtStake:
            // Route through `.review` so a tap can never bypass the full command screen and Face ID.
            return [
                NotificationActionSpec(
                    id: .review,
                    title: isMac ? NotificationCopy.review : NotificationCopy.allow,
                    requiresForeground: true,
                    requiresAuthentication: true
                ),
                NotificationActionSpec(
                    id: .deny,
                    title: NotificationCopy.deny,
                    requiresAuthentication: true,
                    isDestructive: true
                ),
            ]
        case .commandReview:
            return [
                NotificationActionSpec(
                    id: .review,
                    title: NotificationCopy.review,
                    requiresForeground: true,
                    requiresAuthentication: true
                ),
                NotificationActionSpec(
                    id: .deny,
                    title: NotificationCopy.deny,
                    requiresAuthentication: true,
                    isDestructive: true
                ),
            ]
        case .answer:
            return [
                NotificationActionSpec(
                    id: .answer,
                    title: NotificationCopy.answer,
                    requiresForeground: true,
                    requiresAuthentication: true
                ),
            ]
        case .plain:
            return []
        }
    }

    static func decision(for payload: PushPayload, isMac: Bool = false) -> NotificationDecision {
        let category = category(for: payload)
        let titleText = trimmed(payload.title ?? "").map { truncateTitle($0) } ?? NotificationCopy.appName
        let subtitleText = payload.project.flatMap { trimmed($0) }
        let bodyText = trimmed(payload.body ?? "") ?? NotificationCopy.fallbackBody
        let cleanSessionID = payload.sessionID.flatMap(trimmed)
        let cleanAsksID = payload.asksID.flatMap(trimmed)
        let hasSound = !payload.quiet && !isReadyOnly(for: payload)

        return NotificationDecision(
            category: category,
            actions: actions(for: category, isMac: isMac),
            requiresFaceID: requiresFaceID(for: payload),
            allowsBackgroundAllow: allowsBackgroundAllow(for: payload),
            title: titleText,
            subtitle: subtitleText,
            body: bodyText,
            hasSound: hasSound,
            eventID: payload.eventID,
            sessionID: cleanSessionID,
            asksID: cleanAsksID,
            badge: payload.badge.map(badgeCount(needsYou:)),
            dismissIDs: payload.dismissIDs,
            threadIdentifier: cleanSessionID
        )
    }

    static func resolveTap(
        actionID: NotificationActionID?,
        category: NotificationCategory,
        sessionID: String?,
        asksID: String?,
        why: String?,
        atStake: Bool
    ) -> NotificationTapOutcome {
        let cleanSession = sessionID.flatMap(trimmed)
        let cleanAsks = asksID.flatMap(trimmed)
        let isApprovalCategory: Bool = switch category {
        case .commandSafe, .commandSafeAlways, .commandAtStake, .commandReview: true
        case .answer, .plain: false
        }
        let needsFaceID = atStake || category == .commandAtStake

        switch actionID {
        case .allow:
            guard let cleanSession, let cleanAsks else { return .ignore }
            if (category == .commandSafe || category == .commandSafeAlways), !needsFaceID {
                return .sendDecision(decision: "allow", asksID: cleanAsks, sessionID: cleanSession)
            }
            if isApprovalCategory {
                return .openApproval(sessionID: cleanSession, asksID: cleanAsks, requiresFaceID: needsFaceID)
            }
            return .ignore
        case .alwaysAllow:
            guard isApprovalCategory, let cleanSession, let cleanAsks else { return .ignore }
            if needsFaceID || category == .commandReview {
                return .openApproval(sessionID: cleanSession, asksID: cleanAsks, requiresFaceID: needsFaceID)
            }
            guard category == .commandSafeAlways else { return .ignore }
            return .sendDecision(decision: "always_allow", asksID: cleanAsks, sessionID: cleanSession)
        case .deny:
            guard isApprovalCategory, let cleanSession, let cleanAsks else { return .ignore }
            return .sendDecision(decision: "refuse", asksID: cleanAsks, sessionID: cleanSession)
        case .review:
            if let cleanSession, let cleanAsks {
                return .openApproval(sessionID: cleanSession, asksID: cleanAsks, requiresFaceID: needsFaceID)
            }
            return cleanSession.map { .openSession(sessionID: $0, why: why) } ?? .ignore
        case .answer:
            return cleanSession.map { .openSession(sessionID: $0, why: why) } ?? .ignore
        case nil:
            if isApprovalCategory, let cleanSession, let cleanAsks {
                return .openApproval(sessionID: cleanSession, asksID: cleanAsks, requiresFaceID: needsFaceID)
            }
            return cleanSession.map { .openSession(sessionID: $0, why: why) } ?? .ignore
        }
    }

    // MARK: - Formatting and badges

    static func badgeCount(needsYou: Int) -> Int {
        max(0, needsYou)
    }

    /// Returns `nil` at zero so macOS removes the Dock badge.
    static func badgeLabel(needsYou: Int) -> String? {
        let count = badgeCount(needsYou: needsYou)
        return count > 0 ? String(count) : nil
    }

    static func truncateTitle(_ raw: String, limit: Int = maxBannerTitleLength) -> String {
        let normalized = raw
            .split(whereSeparator: { $0.isWhitespace || $0.isNewline })
            .joined(separator: " ")
        guard limit > 0 else { return "" }
        guard normalized.count > limit else { return normalized }
        if limit == 1 { return "…" }

        let target = limit - 1
        var prefix = normalized.prefix(target)
        let nextChar = normalized[normalized.index(normalized.startIndex, offsetBy: target)]
        if nextChar.isLetter || nextChar.isNumber,
           let space = prefix.lastIndex(of: " "),
           prefix.distance(from: prefix.startIndex, to: space) * 2 >= target {
            prefix = prefix[..<space]
        }
        let cleaned = prefix.trimmingCharacters(in: CharacterSet.whitespaces.union(.punctuationCharacters))
        return (cleaned.isEmpty ? String(normalized.prefix(target)) : cleaned) + "…"
    }

    static func overflowSummary(needsYouCount: Int) -> String? {
        guard needsYouCount > 0 else { return nil }
        return NotificationCopy.manyNeedYou(needsYouCount)
    }

    static func readySummary(count: Int) -> String? {
        guard count > 0 else { return nil }
        return NotificationCopy.manyReady(count)
    }

    // MARK: - LiveState reductions

    static func reduceLive(
        current: LiveState?,
        needsYou: Int,
        working: Int,
        ready: Int,
        topTitle: String?,
        topBody: String?,
        topSessionID: String?,
        startedAt: TimeInterval?,
        now: Date = Date()
    ) -> LiveState {
        let clampedNeedsYou = max(0, needsYou)
        let clampedWorking = max(0, working)
        let clampedReady = max(0, ready)
        let active = clampedNeedsYou > 0 || clampedWorking > 0
        let nowSeconds = now.timeIntervalSince1970

        let nextStartedAt: TimeInterval?
        if !active {
            nextStartedAt = nil
        } else if let startedAt {
            nextStartedAt = startedAt
        } else if let current, current.isActive {
            nextStartedAt = current.startedAt
        } else {
            nextStartedAt = nowSeconds
        }

        return LiveState(
            needsYou: clampedNeedsYou,
            working: clampedWorking,
            ready: clampedReady,
            phase: LiveState.phase(needsYou: clampedNeedsYou, working: clampedWorking, ready: clampedReady),
            updatedAt: nowSeconds,
            startedAt: nextStartedAt,
            title: active ? topTitle.flatMap(trimmed) : nil,
            body: active ? topBody.flatMap(trimmed) : nil,
            sessionID: active ? topSessionID.flatMap(trimmed) : nil
        )
    }

    static func reduce(current: LiveState?, payload: PushPayload, now: Date = Date()) -> LiveState {
        let live = payload.live
        let needsYou = live?.needsYou ?? payload.badge ?? current?.needsYou ?? 0
        let working = live?.working ?? current?.working ?? 0
        let ready = live?.ready ?? current?.ready ?? 0
        let active = needsYou > 0 || working > 0
        let hasLiveText = live?.title.flatMap(trimmed) != nil || live?.body.flatMap(trimmed) != nil

        let title: String?
        let body: String?
        let sessionID: String?
        if !active {
            title = nil
            body = nil
            sessionID = nil
        } else if payload.kind == .alert {
            let isSummary = payload.why == "summary_needs_you" || payload.why == "summary_ready"
            let isWorkingLowerThanNeedsYou = payload.state.flatMap(trimmed) == "working" && (current?.needsYou ?? 0) > 0
            let isLowerPriority = (isReadyOnly(for: payload) || isSummary || isWorkingLowerThanNeedsYou)
                && current?.isActive == true
            if hasLiveText {
                title = live?.title
                body = live?.body
                sessionID = live?.sessionID
            } else if isLowerPriority {
                title = current?.title
                body = current?.body
                sessionID = current?.sessionID
            } else {
                title = payload.title
                body = payload.body
                sessionID = payload.sessionID
            }
        } else {
            let clearedSessionID = payload.sessionID.flatMap(trimmed)
            let clearedTop = ((current?.needsYou ?? 0) > 0 && needsYou == 0)
                || (clearedSessionID != nil && clearedSessionID == current?.sessionID)
            if hasLiveText || clearedTop {
                title = live?.title
                body = live?.body
                sessionID = live?.sessionID
            } else {
                title = current?.title
                body = current?.body
                sessionID = current?.sessionID
            }
        }

        return reduceLive(
            current: current,
            needsYou: needsYou,
            working: working,
            ready: ready,
            topTitle: title,
            topBody: body,
            topSessionID: sessionID,
            startedAt: live?.startedAt,
            now: now
        )
    }

    static func liveHeadline(_ state: LiveState, now: Date = Date()) -> String {
        if state.isStale(now: now) {
            return NotificationCopy.liveStale
        }
        var parts: [String] = []
        if state.needsYou > 0 { parts.append(NotificationCopy.liveNeedsYou(state.needsYou)) }
        if state.working > 0 { parts.append(NotificationCopy.liveWorking(state.working)) }
        if parts.isEmpty, state.ready > 0 {
            parts.append(NotificationCopy.liveReady(state.ready))
        }
        return parts.joined(separator: ", ")
    }

    static func liveCompactLabel(_ state: LiveState, now: Date = Date()) -> String {
        if state.isStale(now: now) {
            return NotificationCopy.liveStale
        }
        if state.needsYou > 0 { return NotificationCopy.liveNeedsYou(state.needsYou) }
        if state.working > 0 { return NotificationCopy.liveWorking(state.working) }
        if state.ready > 0 { return NotificationCopy.liveReady(state.ready) }
        return NotificationCopy.appName
    }

    private static func trimmed(_ raw: String) -> String? {
        let value = raw.trimmingCharacters(in: .whitespacesAndNewlines)
        return value.isEmpty ? nil : value
    }
}
