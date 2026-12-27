import Foundation

// MARK: - Helper models for GET /api/decisions

struct DecisionsResponse: Codable, Equatable, Sendable {
    var count: Int
    var estimatedSeconds: Int
    var items: [DecisionItem]

    enum CodingKeys: String, CodingKey {
        case count
        case estimatedSeconds = "estimated_seconds"
        case items
    }

    init(
        count: Int? = nil,
        estimatedSeconds: Int? = nil,
        items: [DecisionItem] = []
    ) {
        self.items = items
        self.count = max(0, count ?? items.count)
        self.estimatedSeconds = max(0, estimatedSeconds ?? DecisionQueue.estimateSeconds(for: items))
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        let decodedItems: [DecisionItem] = c.kindly(all: .items)
        items = decodedItems
        count = max(0, c.kindly(.count) ?? decodedItems.count)
        estimatedSeconds = max(0, c.kindly(.estimatedSeconds) ?? DecisionQueue.estimateSeconds(for: decodedItems))
    }
}

struct DecisionItem: Codable, Equatable, Hashable, Identifiable, Sendable {
    struct Proof: Codable, Equatable, Hashable, Sendable {
        var kind: String
        var text: String
        var note: String?
        var images: [String]
        var diffPreview: String?

        enum CodingKeys: String, CodingKey {
            case kind, text, note, images
            case diffPreview = "diff_preview"
        }

        init(
            kind: String = "",
            text: String = "",
            note: String? = nil,
            images: [String] = [],
            diffPreview: String? = nil
        ) {
            self.kind = kind
            self.text = text
            self.note = note
            self.images = images
            self.diffPreview = diffPreview
        }

        init(from decoder: Decoder) throws {
            let c = try decoder.container(keyedBy: CodingKeys.self)
            kind = c.kindly(.kind) ?? ""
            text = c.kindly(.text) ?? ""
            note = c.kindly(.note)
            images = c.kindly(all: .images)
            diffPreview = c.kindly(.diffPreview)
        }
    }

    struct Action: Codable, Equatable, Hashable, Identifiable, Sendable {
        let name: String
        var title: String
        var irreversible: Bool
        var isQuiet: Bool

        var id: String { name }
        var workAction: Work.Action? { Work.Action(rawValue: name) }

        enum CodingKeys: String, CodingKey {
            case name = "do"
            case title
            case irreversible
            case isQuiet = "quiet"
        }

        init(
            name: String,
            title: String,
            irreversible: Bool = false,
            isQuiet: Bool = false
        ) {
            self.name = name
            self.title = title
            self.irreversible = irreversible
            self.isQuiet = isQuiet
        }

        init(from decoder: Decoder) throws {
            let c = try decoder.container(keyedBy: CodingKeys.self)
            name = try c.decode(String.self, forKey: .name)
            title = c.kindly(.title) ?? name
            irreversible = c.kindly(.irreversible) ?? false
            isQuiet = c.kindly(.isQuiet) ?? false
        }
    }

    static let safeRuleEffects: Set<String> = ["read_only", "local_copy"]
    static let restrictedRuleEffects: Set<String> = ["external_once", "change_rule", "uncertain"]
    static let nonDecidableReasons: Set<String> = ["secret", "lost", "external_once", "change_rule", "uncertain"]
    static let ruleReasons: Set<String> = ["rule_step", "rule_hold", "external_once", "change_rule", "uncertain"]
    static let changeProofKinds: Set<String> = ["diff", "changes", "file"]
    static let nonDecidableClashKinds: Set<String> = ["clash_binary", "clash_multi", "clash_whole"]

    let sessionID: String?
    let title: String
    let project: String
    let why: String
    let line: String
    let asks: Work.Asked?
    let questionID: String?
    let options: [String]
    let allowCustom: Bool
    let ruleID: String?
    let stepRunID: String?
    let payloadSHA256: String?
    let effect: String?
    let isUncertain: Bool
    let toolName: String?
    let sandboxed: Bool?
    let diffPreview: String?
    let canDecide: Bool
    let mustReadReason: String?
    let proof: Proof
    let actions: [Action]
    let order: Int
    let place: String?

    var projectLabel: String {
        [project, place ?? ""].filter { !$0.isEmpty }.joined(separator: " · ")
    }

    var id: String {
        if let ruleID, let stepRunID {
            return "rule:\(ruleID):\(stepRunID)"
        }
        if let ruleID {
            return "rule:\(ruleID):\(why)"
        }
        if let questionID {
            return "question:\(sessionID ?? ""):\(questionID)"
        }
        if let asks {
            return "session:\(sessionID ?? ""):\(asks.kind):\(asks.id)"
        }
        return "session:\(sessionID ?? ""):\(why)"
    }

    /// True when the item came from a held rule step rather than a session.
    var isRuleStep: Bool {
        ruleID != nil
            || stepRunID != nil
            || payloadSHA256 != nil
            || effect != nil
            || isUncertain
            || Self.ruleReasons.contains(why.lowercased())
    }

    var hasCompleteRuleTarget: Bool {
        DecisionQueue.isSafePathSegment(ruleID)
            && DecisionQueue.isSafePathSegment(stepRunID)
            && payloadSHA256 != nil
    }

    var isQuestion: Bool {
        why.lowercased() == "question" && DecisionQueue.isSafePathSegment(questionID)
    }

    var isUncertainStep: Bool {
        isUncertain
            || effect?.lowercased() == "uncertain"
            || why.lowercased() == "uncertain"
    }

    var isAtStake: Bool {
        if asks?.atStake == true { return true }
        if isUncertain { return true }
        if Self.restrictedRuleEffects.contains(why.lowercased()) { return true }
        if isRuleStep {
            guard let effect, Self.safeRuleEffects.contains(effect.lowercased()) else { return true }
        }
        if why.lowercased() == "approval" && asks == nil { return true }
        return Self.hasUnsafePayload(
            toolName: toolName,
            sandboxed: sandboxed,
            diffPreview: diffPreview,
            proof: proof
        )
    }

    var requiresReview: Bool { !canDecide }

    enum CodingKeys: String, CodingKey {
        case sessionID = "session_id"
        case title, project, why, line, asks
        case questionID = "question_id"
        case options
        case allowCustom = "allow_custom"
        case ruleID = "rule_id"
        case stepRunID = "step_run_id"
        case payloadSHA256 = "payload_sha256"
        case effect
        case isUncertain = "is_uncertain"
        case toolName = "tool_name"
        case sandboxed
        case diffPreview = "diff_preview"
        case canDecide = "can_decide"
        case mustReadReason = "must_read_reason"
        case proof, actions, order, place
    }

    init(
        sessionID: String? = nil,
        title: String = "",
        project: String = "",
        why: String = "",
        line: String = "",
        asks: Work.Asked? = nil,
        questionID: String? = nil,
        options: [String] = [],
        allowCustom: Bool = false,
        ruleID: String? = nil,
        stepRunID: String? = nil,
        payloadSHA256: String? = nil,
        effect: String? = nil,
        isUncertain: Bool = false,
        toolName: String? = nil,
        sandboxed: Bool? = nil,
        diffPreview: String? = nil,
        canDecide: Bool = false,
        mustReadReason: String? = nil,
        proof: Proof = Proof(),
        actions: [Action] = [],
        order: Int = 0,
        place: String? = nil
    ) {
        let cleanSessionID = Self.nonEmpty(sessionID)
        let cleanQuestionID = Self.nonEmpty(questionID)
        let cleanRuleID = Self.nonEmpty(ruleID)
        let cleanStepRunID = Self.nonEmpty(stepRunID)
        let cleanSHA = Self.nonEmpty(payloadSHA256)
        let cleanEffect = Self.nonEmpty(effect)
        let cleanToolName = Self.nonEmpty(toolName)
        let cleanDiff = Self.nonEmpty(diffPreview)
        let cleanMustRead = Self.nonEmpty(mustReadReason)
        let cleanPlace = Self.nonEmpty(place)
        let cleanOptions = options
            .map { $0.trimmingCharacters(in: .whitespacesAndNewlines) }
            .filter { !$0.isEmpty }
        let cleanWhy = why.trimmingCharacters(in: .whitespacesAndNewlines)

        let isRule = cleanRuleID != nil
            || cleanStepRunID != nil
            || cleanSHA != nil
            || cleanEffect != nil
            || isUncertain
            || Self.ruleReasons.contains(cleanWhy.lowercased())

        let forcedCanDecide = Self.resolveCanDecide(
            requested: canDecide,
            why: cleanWhy,
            sessionID: cleanSessionID,
            asks: asks,
            questionID: cleanQuestionID,
            isRuleStep: isRule,
            ruleID: cleanRuleID,
            stepRunID: cleanStepRunID,
            payloadSHA256: cleanSHA,
            effect: cleanEffect,
            isUncertain: isUncertain,
            toolName: cleanToolName,
            sandboxed: sandboxed,
            diffPreview: cleanDiff,
            proof: proof
        )

        self.sessionID = cleanSessionID
        self.title = title
        self.project = project
        self.why = cleanWhy
        self.line = line
        self.asks = asks
        self.questionID = cleanQuestionID
        self.options = cleanOptions
        self.allowCustom = allowCustom
        self.ruleID = cleanRuleID
        self.stepRunID = cleanStepRunID
        self.payloadSHA256 = cleanSHA
        self.effect = cleanEffect
        self.isUncertain = isUncertain
        self.toolName = cleanToolName
        self.sandboxed = sandboxed
        self.diffPreview = cleanDiff
        self.canDecide = forcedCanDecide
        self.mustReadReason = forcedCanDecide
            ? cleanMustRead
            : (cleanMustRead ?? Self.fallbackMustReadReason(
                why: cleanWhy,
                asks: asks,
                isRuleStep: isRule,
                effect: cleanEffect,
                isUncertain: isUncertain,
                diffPreview: cleanDiff,
                proof: proof
            ))
        self.proof = proof
        self.actions = Self.sanitizedActions(
            actions,
            canDecide: forcedCanDecide,
            isRuleStep: isRule
        )
        self.order = order
        self.place = cleanPlace
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        let decodedWhy: String = c.kindly(.why) ?? ""
        let decodedQuestionID: String? = c.kindly(.questionID)
        let decodedCanDecide: Bool = c.kindly(.canDecide) ?? false
        let decodedProof: Proof = c.kindly(.proof) ?? Proof()
        let decodedActions: [Action] = c.kindly(all: .actions)
        let decodedOptions: [String] = c.kindly(all: .options)

        self.init(
            sessionID: c.kindly(.sessionID),
            title: c.kindly(.title) ?? "",
            project: c.kindly(.project) ?? "",
            why: decodedWhy,
            line: c.kindly(.line) ?? "",
            asks: c.kindly(.asks),
            questionID: decodedQuestionID,
            options: decodedOptions,
            allowCustom: c.kindly(.allowCustom) ?? false,
            ruleID: c.kindly(.ruleID),
            stepRunID: c.kindly(.stepRunID),
            payloadSHA256: c.kindly(.payloadSHA256),
            effect: c.kindly(.effect),
            isUncertain: c.kindly(.isUncertain) ?? false,
            toolName: c.kindly(.toolName),
            sandboxed: c.kindly(.sandboxed),
            diffPreview: c.kindly(.diffPreview),
            canDecide: decodedCanDecide,
            mustReadReason: c.kindly(.mustReadReason),
            proof: decodedProof,
            actions: decodedActions,
            order: c.kindly(.order) ?? 0,
            place: c.kindly(.place)
        )
    }

    // Recompute safety locally so a stale or permissive payload cannot enable blind approval.
    private static func resolveCanDecide(
        requested: Bool,
        why: String,
        sessionID: String?,
        asks: Work.Asked?,
        questionID: String?,
        isRuleStep: Bool,
        ruleID: String?,
        stepRunID: String?,
        payloadSHA256: String?,
        effect: String?,
        isUncertain: Bool,
        toolName: String?,
        sandboxed: Bool?,
        diffPreview: String?,
        proof: Proof
    ) -> Bool {
        guard requested else { return false }
        let loweredWhy = why.lowercased()
        let loweredEffect = effect?.lowercased()
        let loweredProofKind = proof.kind.lowercased()

        if Self.nonDecidableReasons.contains(loweredWhy) { return false }
        if isUncertain { return false }
        if let loweredEffect, Self.restrictedRuleEffects.contains(loweredEffect) { return false }
        if let asks, asks.atStake || !asks.fitsBanner { return false }
        if Self.nonDecidableClashKinds.contains(loweredProofKind) { return false }

        if isRuleStep {
            guard DecisionQueue.isSafePathSegment(ruleID),
                  DecisionQueue.isSafePathSegment(stepRunID),
                  payloadSHA256 != nil,
                  let loweredEffect,
                  Self.safeRuleEffects.contains(loweredEffect) else {
                return false
            }
            return !Self.hasUnsafePayload(
                toolName: toolName,
                sandboxed: sandboxed,
                diffPreview: diffPreview,
                proof: proof
            )
        }

        if loweredWhy == "question" {
            return DecisionQueue.isSafePathSegment(questionID)
        }

        guard DecisionQueue.isSafePathSegment(sessionID) else { return false }

        if loweredWhy == "approval" {
            guard asks != nil else { return false }
            if Self.hasUnsafePayload(
                toolName: toolName,
                sandboxed: sandboxed,
                diffPreview: diffPreview,
                proof: proof
            ) {
                return false
            }
        }
        return true
    }

    fileprivate static func hasUnsafePayload(
        toolName: String?,
        sandboxed: Bool?,
        diffPreview: String?,
        proof: Proof
    ) -> Bool {
        if let toolName, toolName != "run_command" { return true }
        if sandboxed == false { return true }
        if diffPreview != nil { return true }
        if Self.nonEmpty(proof.diffPreview) != nil { return true }
        if Self.changeProofKinds.contains(proof.kind.lowercased()) { return true }
        if proof.kind.lowercased() == "command", !proof.text.isEmpty, Self.commandNeedsReview(proof.text) {
            return true
        }
        return false
    }

    private static func commandNeedsReview(_ command: String) -> Bool {
        if command.count > 80 { return true }
        return command.unicodeScalars.contains { scalar in
            if scalar == "\n" || scalar == "\r" || scalar == "\t" { return true }
            switch scalar.properties.generalCategory {
            case .format, .control: return true
            default: return false
            }
        }
    }

    private static func fallbackMustReadReason(
        why: String,
        asks: Work.Asked?,
        isRuleStep: Bool,
        effect: String?,
        isUncertain: Bool,
        diffPreview: String?,
        proof: Proof
    ) -> String {
        let loweredWhy = why.lowercased()
        let loweredEffect = effect?.lowercased()
        if isUncertain || loweredEffect == "uncertain" || loweredWhy == "uncertain" {
            return Copy.Decisions.mustReadUncertain
        }
        if isRuleStep {
            return Copy.Decisions.mustReadRule
        }
        if loweredWhy == "secret" {
            return Copy.Decisions.mustReadSecret
        }
        if loweredWhy == "lost" {
            return Copy.Decisions.mustReadLost()
        }
        if diffPreview != nil
            || Self.nonEmpty(proof.diffPreview) != nil
            || Self.changeProofKinds.contains(proof.kind.lowercased()) {
            return Copy.Decisions.mustReadChanges
        }
        if asks?.atStake == true {
            return Copy.Decisions.mustReadAtStake
        }
        if asks?.fitsBanner == false {
            return Copy.Decisions.mustReadFull
        }
        return Copy.Decisions.mustReadAtStake
    }

    private static func sanitizedActions(
        _ raw: [Action],
        canDecide: Bool,
        isRuleStep: Bool
    ) -> [Action] {
        var result: [Action] = []
        var addedReview = false
        let hasReview = raw.contains { $0.name == "review" }

        for action in raw {
            if isRuleStep && action.name == "always_allow" {
                continue
            }
            if !canDecide {
                if action.name == "always_allow" {
                    continue
                }
                if action.name == "allow" {
                    if !hasReview && !addedReview {
                        result.append(Action(
                            name: "review",
                            title: Copy.Decisions.review,
                            irreversible: true,
                            isQuiet: false
                        ))
                        addedReview = true
                    }
                    continue
                }
            }
            result.append(action)
        }
        return result
    }

    fileprivate static func nonEmpty(_ raw: String?) -> String? {
        guard let trimmed = raw?.trimmingCharacters(in: .whitespacesAndNewlines), !trimmed.isEmpty else {
            return nil
        }
        return trimmed
    }
}

// MARK: - Dispatch targets

enum DecisionReviewTarget: Equatable, Sendable {
    case sessionApproval(sessionID: String, asksID: String?, requiresFaceID: Bool)
    case session(sessionID: String, why: String)
    case ruleDetail(ruleID: String, stepRunID: String?, requiresFaceID: Bool)
}

enum DecisionDispatchTarget: Equatable, Sendable {
    /// Calls `POST /api/sessions/{sessionID}/do`.
    case sessionDo(sessionID: String, action: String, why: String, asksID: String?)
    /// Calls `POST /api/questions/{questionID}`.
    case question(questionID: String, answer: String)
    /// Calls `POST /api/rules/{ruleID}/steps/{stepRunID}/decide`.
    case ruleStepDecide(ruleID: String, stepRunID: String, decision: String, payloadSHA256: String)
    /// Calls `PATCH /api/sessions/{sessionID}` with an ISO-8601 UTC `later` timestamp.
    case sessionLater(sessionID: String, later: String)
    /// Opens the full review screen instead of sending an action directly.
    case openReview(DecisionReviewTarget)
    /// Action cannot be dispatched safely.
    case rejected(reason: String)

    var method: String? {
        switch self {
        case .sessionDo, .question, .ruleStepDecide: return "POST"
        case .sessionLater: return "PATCH"
        case .openReview, .rejected: return nil
        }
    }

    var path: String? {
        switch self {
        case let .sessionDo(sessionID, _, _, _):
            return "/api/sessions/\(sessionID)/do"
        case let .question(questionID, _):
            return "/api/questions/\(questionID)"
        case let .ruleStepDecide(ruleID, stepRunID, _, _):
            return "/api/rules/\(ruleID)/steps/\(stepRunID)/decide"
        case let .sessionLater(sessionID, _):
            return "/api/sessions/\(sessionID)"
        case .openReview, .rejected:
            return nil
        }
    }
}

// MARK: - Single decision queue

struct DecisionQueue: Equatable, Sendable {
    /// Concrete future snooze presets for Decisions. Unlike session list presets, this excludes
    /// `"needs_you"` so every `later` call sends an ISO-8601 UTC timestamp.
    enum LaterPreset: String, CaseIterable, Equatable, Sendable {
        case oneHour
        case laterToday
        case tomorrow
        case nextMonday

        var title: String {
            switch self {
            case .oneHour: return Copy.List.laterOneHour
            case .laterToday: return Copy.List.laterToday
            case .tomorrow: return Copy.List.laterTomorrow
            case .nextMonday: return Copy.List.laterMonday
            }
        }

        static func available(now: Date = Date(), calendar: Calendar = .current) -> [LaterPreset] {
            let startOfToday = calendar.startOfDay(for: now)
            if let sixPM = calendar.date(bySettingHour: 18, minute: 0, second: 0, of: startOfToday), sixPM > now {
                return [.oneHour, .laterToday, .tomorrow, .nextMonday]
            }
            return [.oneHour, .tomorrow, .nextMonday]
        }

        func date(now: Date = Date(), calendar: Calendar = .current) -> Date {
            switch self {
            case .oneHour:
                return now.addingTimeInterval(3600)
            case .laterToday:
                let startOfToday = calendar.startOfDay(for: now)
                if let sixPM = calendar.date(bySettingHour: 18, minute: 0, second: 0, of: startOfToday), sixPM > now {
                    return sixPM
                }
                return Self.tomorrow.date(now: now, calendar: calendar)
            case .tomorrow:
                let startOfTomorrow = calendar.date(byAdding: .day, value: 1, to: calendar.startOfDay(for: now))
                    ?? now.addingTimeInterval(86_400)
                return calendar.date(bySettingHour: 9, minute: 0, second: 0, of: startOfTomorrow)
                    ?? now.addingTimeInterval(86_400)
            case .nextMonday:
                let startOfToday = calendar.startOfDay(for: now)
                let weekday = calendar.component(.weekday, from: now)
                let daysAhead = weekday == 2 ? 7 : ((9 - weekday) % 7)
                let targetDay = calendar.date(byAdding: .day, value: daysAhead, to: startOfToday)
                    ?? now.addingTimeInterval(Double(daysAhead) * 86_400)
                return calendar.date(bySettingHour: 9, minute: 0, second: 0, of: targetDay)
                    ?? targetDay.addingTimeInterval(9 * 3600)
            }
        }
    }

    static let maxUpNextRows = 8

    private static let utcFormatter: ISO8601DateFormatter = {
        let formatter = ISO8601DateFormatter()
        formatter.timeZone = TimeZone(secondsFromGMT: 0)
        formatter.formatOptions = [.withInternetDateTime]
        return formatter
    }()

    private(set) var items: [DecisionItem]
    private(set) var currentIndex: Int = 0
    private(set) var sessionIDsFilter: Set<String>?
    private var putAsideOrder: [String] = []
    private var serverEstimatedSeconds: Int?
    private var initialItemCount: Int

    var isEmpty: Bool { items.isEmpty }
    var count: Int { items.count }
    var isSingle: Bool { items.count == 1 }
    var showsSummaryRow: Bool { items.count >= 2 }

    var current: DecisionItem? {
        guard items.indices.contains(currentIndex) else { return nil }
        return items[currentIndex]
    }

    var estimatedSeconds: Int {
        if let serverEstimatedSeconds, items.count == initialItemCount {
            return serverEstimatedSeconds
        }
        return Self.estimateSeconds(for: items)
    }

    var summaryLine: String {
        Copy.Decisions.summary(count: count, estimatedSeconds: estimatedSeconds)
    }

    var indexLabel: String? {
        guard items.count > 1 else { return nil }
        return Copy.Decisions.index(currentIndex + 1, of: items.count)
    }

    var upNext: [DecisionItem] {
        guard items.count > 1 else { return [] }
        let after = items[(currentIndex + 1)...]
        let before = items[..<currentIndex]
        return Array(after) + Array(before)
    }

    var upNextPreview: [DecisionItem] {
        Array(upNext.prefix(Self.maxUpNextRows))
    }

    var upNextOverflowCount: Int {
        max(0, upNext.count - Self.maxUpNextRows)
    }

    init(
        items: [DecisionItem] = [],
        sessionIDs: Set<String>? = nil,
        estimatedSeconds: Int? = nil
    ) {
        self.sessionIDsFilter = sessionIDs
        let prepared = Self.prepare(items, sessionIDs: sessionIDs)
        self.items = prepared
        self.serverEstimatedSeconds = estimatedSeconds.map { max(0, $0) }
        self.initialItemCount = prepared.count
        self.currentIndex = 0
    }

    init(response: DecisionsResponse, sessionIDs: Set<String>? = nil) {
        let estimate = sessionIDs == nil ? response.estimatedSeconds : nil
        self.init(items: response.items, sessionIDs: sessionIDs, estimatedSeconds: estimate)
    }

    /// Older helper fallback built from `/api/sessions` and `/api/pending` when `/api/decisions` returns 404.
    static func fallback(
        sessions: [SessionSummary],
        pending: PendingWork = PendingWork(),
        ruleSteps: [DecisionItem] = [],
        sessionIDs: Set<String>? = nil
    ) -> DecisionQueue {
        let approvalsByID = Dictionary(pending.approvals.map { ($0.id, $0) }, uniquingKeysWith: { first, _ in first })
        let approvalsBySession = Dictionary(grouping: pending.approvals, by: \.sessionID)
        let questionsByID = Dictionary(pending.questions.map { ($0.id, $0) }, uniquingKeysWith: { first, _ in first })
        let questionsBySession = Dictionary(grouping: pending.questions, by: \.sessionID)

        let waiting = SessionGroups(sessions, order: .state).waiting
        var built: [DecisionItem] = []
        built.reserveCapacity(waiting.count + ruleSteps.count)

        for (position, session) in waiting.enumerated() {
            let work = session.work
            let order = work?.order ?? position
            let why = fallbackWhy(for: session)
            let asks = work?.asks

            switch why {
            case "approval":
                let approval: ApprovalRequest?
                if let asks {
                    approval = approvalsByID[asks.id]
                } else {
                    approval = approvalsBySession[session.id]?.first
                }
                built.append(fallbackApprovalItem(session: session, work: work, approval: approval, order: order))
            case "question":
                let question: UserQuestion?
                if let asks {
                    question = questionsByID[asks.id]
                } else {
                    question = questionsBySession[session.id]?.first
                }
                built.append(fallbackQuestionItem(session: session, work: work, question: question, order: order))
            case "secret":
                built.append(DecisionItem(
                    sessionID: session.id,
                    title: session.title,
                    project: session.projectName ?? "",
                    why: "secret",
                    line: work?.line ?? "",
                    asks: asks,
                    canDecide: false,
                    mustReadReason: Copy.Decisions.mustReadSecret,
                    proof: .init(kind: "secret", text: work?.line ?? ""),
                    actions: [.init(name: "review", title: Copy.Decisions.review, irreversible: false, isQuiet: false)],
                    order: order,
                    place: session.placeName
                ))
            case "lost":
                let branch = work?.main?.branch ?? "main"
                built.append(DecisionItem(
                    sessionID: session.id,
                    title: session.title,
                    project: session.projectName ?? "",
                    why: "lost",
                    line: work?.line ?? "",
                    asks: asks,
                    canDecide: false,
                    mustReadReason: Copy.Decisions.mustReadLost(branch: branch),
                    proof: .init(kind: "lost", text: work?.line ?? ""),
                    actions: [.init(name: "review", title: Copy.Decisions.review, irreversible: false, isQuiet: false)],
                    order: order,
                    place: session.placeName
                ))
            default:
                let proofKind = work?.checks?.state == .failed ? "checks" : why
                let proofText = work?.checks?.firstFailure ?? work?.line ?? ""
                let actions = (work?.steps ?? []).map { step in
                    DecisionItem.Action(
                        name: step.name,
                        title: step.title,
                        irreversible: VoiceDecisionParser.irreversibleActions.contains(step.name),
                        isQuiet: step.isQuiet
                    )
                }
                let canDecide = why != "clash" && !actions.isEmpty
                built.append(DecisionItem(
                    sessionID: session.id,
                    title: session.title,
                    project: session.projectName ?? "",
                    why: why,
                    line: work?.line ?? "",
                    asks: asks,
                    canDecide: canDecide,
                    mustReadReason: canDecide ? nil : Copy.Decisions.mustReadAtStake,
                    proof: .init(kind: proofKind, text: proofText),
                    actions: actions,
                    order: order,
                    place: session.placeName
                ))
            }
        }

        built.append(contentsOf: ruleSteps)
        return DecisionQueue(items: built, sessionIDs: sessionIDs)
    }

    // MARK: - Queue navigation and mutation

    /// Moves the active item to the end of the queue without changing helper state.
    mutating func putAside() {
        guard items.count > 1, items.indices.contains(currentIndex) else { return }
        let deferred = items.remove(at: currentIndex)
        if currentIndex >= items.count {
            currentIndex = 0
        }
        putAsideOrder.removeAll { $0 == deferred.id }
        putAsideOrder.append(deferred.id)
        items.append(deferred)
    }

    mutating func goForward() {
        guard !items.isEmpty else { return }
        currentIndex = (currentIndex + 1) % items.count
    }

    mutating func goBack() {
        guard items.count > 1 else { return }
        currentIndex = (currentIndex - 1 + items.count) % items.count
    }

    @discardableResult
    mutating func remove(id: String) -> DecisionItem? {
        guard let index = items.firstIndex(where: { $0.id == id }) else { return nil }
        let removed = items.remove(at: index)
        putAsideOrder.removeAll { $0 == id }
        if items.isEmpty {
            currentIndex = 0
        } else if index < currentIndex {
            currentIndex -= 1
        } else if currentIndex >= items.count {
            currentIndex = 0
        }
        serverEstimatedSeconds = nil
        return removed
    }

    mutating func replace(_ updated: DecisionItem) {
        guard let index = items.firstIndex(where: { $0.id == updated.id }) else { return }
        items[index] = updated
        serverEstimatedSeconds = nil
    }

    mutating func reset(to newItems: [DecisionItem], sessionIDs: Set<String>? = nil) {
        let filter = sessionIDs ?? sessionIDsFilter
        sessionIDsFilter = filter
        items = Self.prepare(newItems, sessionIDs: filter)
        putAsideOrder = []
        currentIndex = 0
        initialItemCount = items.count
        serverEstimatedSeconds = nil
    }

    /// Reconciles a fresh response while keeping deferred items at the end and the current card anchored.
    mutating func refresh(with response: DecisionsResponse) {
        let activeID = current?.id
        let filtered = Self.prepare(response.items, sessionIDs: sessionIDsFilter)
        let byID = Dictionary(uniqueKeysWithValues: filtered.map { ($0.id, $0) })
        putAsideOrder.removeAll { byID[$0] == nil }
        let deferredIDs = Set(putAsideOrder)

        let fresh = filtered.filter { !deferredIDs.contains($0.id) }
        let deferred = putAsideOrder.compactMap { byID[$0] }
        items = fresh + deferred

        if let activeID, let keptIndex = items.firstIndex(where: { $0.id == activeID }) {
            currentIndex = keptIndex
        } else if items.isEmpty || currentIndex >= items.count {
            currentIndex = 0
        }
        initialItemCount = items.count
        serverEstimatedSeconds = sessionIDsFilter == nil ? response.estimatedSeconds : nil
    }

    // MARK: - Explicit dispatch routing

    private static let approvalAliases: Set<String> = [
        "allow", "always_allow", "approve", "approve_always", "approve_session",
    ]

    /// Routes an action to `.ruleStepDecide`, `.sessionDo`, `.sessionLater`, `.openReview`, or `.rejected`.
    /// Rule holds never produce `.sessionDo`, and questions never produce `.sessionDo`.
    static func dispatch(
        action rawAction: String,
        for item: DecisionItem,
        now: Date = Date(),
        calendar: Calendar = .current
    ) -> DecisionDispatchTarget {
        let action = rawAction.trimmingCharacters(in: .whitespacesAndNewlines).lowercased()
        guard !action.isEmpty else {
            return .rejected(reason: Copy.DecisionError.missingAction)
        }

        if action == "later" {
            return laterTarget(for: item, preset: .oneHour, now: now, calendar: calendar)
        }

        if item.isRuleStep {
            return dispatchRuleStep(action: action, for: item)
        }

        if item.why.lowercased() == "question" {
            if action == "review" {
                guard let sessionID = item.sessionID, isSafePathSegment(sessionID) else {
                    return .rejected(reason: Copy.DecisionError.missingSessionId)
                }
                return .openReview(.session(sessionID: sessionID, why: item.why))
            }
            return .rejected(reason: Copy.DecisionError.questionAnswersMustGoToApi)
        }

        guard let sessionID = item.sessionID, isSafePathSegment(sessionID) else {
            return .rejected(reason: Copy.DecisionError.missingSessionId)
        }

        if action == "review" {
            return .openReview(reviewTarget(for: item, sessionID: sessionID))
        }

        let isOffered = item.actions.contains { $0.name.lowercased() == action }
        if action == "allow" || action == "always_allow" {
            guard item.canDecide else {
                return .openReview(reviewTarget(for: item, sessionID: sessionID))
            }
            guard isOffered else {
                return .rejected(reason: Copy.DecisionError.actionIsNotOfferedForThis)
            }
            return .sessionDo(sessionID: sessionID, action: action, why: item.why, asksID: item.asks?.id)
        }

        if action == "deny" || action == "refuse" {
            let allowsDeny = item.why.lowercased() == "approval"
                || item.actions.contains { $0.name.lowercased() == "refuse" || $0.name.lowercased() == "deny" }
            guard allowsDeny else {
                return .rejected(reason: Copy.DecisionError.actionIsNotOfferedForThis)
            }
            return .sessionDo(sessionID: sessionID, action: "refuse", why: item.why, asksID: item.asks?.id)
        }

        if approvalAliases.contains(action) {
            guard item.canDecide else {
                return .openReview(reviewTarget(for: item, sessionID: sessionID))
            }
            return .rejected(reason: Copy.DecisionError.unsupportedApprovalAction)
        }

        guard isOffered else {
            return .rejected(reason: Copy.DecisionError.actionIsNotOfferedForThis)
        }
        if !item.canDecide && action != "stop" {
            return .openReview(reviewTarget(for: item, sessionID: sessionID))
        }
        return .sessionDo(sessionID: sessionID, action: action, why: item.why, asksID: item.asks?.id)
    }

    static func dispatchQuestion(
        for item: DecisionItem,
        answer rawAnswer: String,
        isCustom: Bool = false
    ) -> DecisionDispatchTarget {
        guard !item.isRuleStep else {
            return .rejected(reason: Copy.DecisionError.ruleHoldsCannotBeAnsweredAs)
        }
        guard item.why.lowercased() == "question",
              let questionID = item.questionID,
              isSafePathSegment(questionID) else {
            return .rejected(reason: Copy.DecisionError.missingQuestionId)
        }
        let trimmed = rawAnswer.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !trimmed.isEmpty else {
            return .rejected(reason: Copy.DecisionError.answerCannotBeEmpty)
        }
        if let matchedOption = item.options.first(where: { $0.caseInsensitiveCompare(trimmed) == .orderedSame }), !isCustom {
            return .question(questionID: questionID, answer: matchedOption)
        }
        if item.options.contains(where: { $0 == trimmed }) {
            return .question(questionID: questionID, answer: trimmed)
        }
        guard item.allowCustom || item.options.isEmpty else {
            return .rejected(reason: Copy.DecisionError.customAnswersAreDisabledForThis)
        }
        return .question(questionID: questionID, answer: trimmed)
    }

    static func laterTarget(
        for item: DecisionItem,
        preset: LaterPreset = .oneHour,
        now: Date = Date(),
        calendar: Calendar = .current
    ) -> DecisionDispatchTarget {
        laterTarget(for: item, date: preset.date(now: now, calendar: calendar), now: now)
    }

    static func laterTarget(
        for item: DecisionItem,
        date: Date,
        now: Date = Date()
    ) -> DecisionDispatchTarget {
        guard !item.isRuleStep else {
            return .rejected(reason: Copy.DecisionError.ruleHoldsUsePutAsideInstead)
        }
        guard let sessionID = item.sessionID, isSafePathSegment(sessionID) else {
            return .rejected(reason: Copy.DecisionError.missingSessionId)
        }
        guard date > now else {
            return .rejected(reason: Copy.DecisionError.laterTimeMustBeInThe)
        }
        return .sessionLater(sessionID: sessionID, later: iso8601UTC(date))
    }

    static func laterRequest(
        preset: LaterPreset = .oneHour,
        now: Date = Date(),
        calendar: Calendar = .current
    ) -> UpdateSessionRequest {
        UpdateSessionRequest(later: iso8601UTC(preset.date(now: now, calendar: calendar)))
    }

    static func iso8601UTC(_ date: Date) -> String {
        utcFormatter.string(from: date)
    }

    static func estimateSeconds(for items: [DecisionItem]) -> Int {
        items.reduce(0) { total, item in
            if item.why.lowercased() == "question" { return total + 20 }
            if item.canDecide && item.why.lowercased() == "approval" { return total + 15 }
            if item.isRuleStep || item.isAtStake || item.why.lowercased() == "secret" { return total + 25 }
            return total + 30
        }
    }

    static func isSafePathSegment(_ raw: String?) -> Bool {
        guard let raw = raw?.trimmingCharacters(in: .whitespacesAndNewlines),
              !raw.isEmpty,
              raw != ".",
              raw != "..",
              !raw.contains("/"),
              !raw.contains("\\"),
              !raw.unicodeScalars.contains(where: { CharacterSet.controlCharacters.contains($0) }) else {
            return false
        }
        return true
    }

    // MARK: - Private helpers

    private static func dispatchRuleStep(action: String, for item: DecisionItem) -> DecisionDispatchTarget {
        let unsafeEffect = item.effect.map { !DecisionItem.safeRuleEffects.contains($0.lowercased()) } ?? true
        let unsafePayload = DecisionItem.hasUnsafePayload(
            toolName: item.toolName,
            sandboxed: item.sandboxed,
            diffPreview: item.diffPreview,
            proof: item.proof
        )
        let requiresFaceID = unsafeEffect || unsafePayload

        if action == "review" {
            guard let ruleID = item.ruleID, isSafePathSegment(ruleID) else {
                return .rejected(reason: Copy.DecisionError.missingRuleId)
            }
            return .openReview(.ruleDetail(ruleID: ruleID, stepRunID: item.stepRunID, requiresFaceID: requiresFaceID))
        }

        if action == "always_allow" {
            return .rejected(reason: Copy.DecisionError.ruleStepsCannotBeAlwaysAllowed)
        }

        guard let ruleID = item.ruleID,
              let stepRunID = item.stepRunID,
              let sha = item.payloadSHA256,
              isSafePathSegment(ruleID),
              isSafePathSegment(stepRunID) else {
            return .rejected(reason: Copy.DecisionError.missingRuleStepTargetOrPayload)
        }

        switch action {
        case "allow":
            guard item.canDecide else {
                return .openReview(.ruleDetail(ruleID: ruleID, stepRunID: stepRunID, requiresFaceID: requiresFaceID))
            }
            return .ruleStepDecide(ruleID: ruleID, stepRunID: stepRunID, decision: "allow", payloadSHA256: sha)
        case "deny", "refuse":
            return .ruleStepDecide(ruleID: ruleID, stepRunID: stepRunID, decision: "deny", payloadSHA256: sha)
        case "cancel":
            return .ruleStepDecide(ruleID: ruleID, stepRunID: stepRunID, decision: "cancel", payloadSHA256: sha)
        case "mark_done":
            guard item.canDecide else {
                return .openReview(.ruleDetail(ruleID: ruleID, stepRunID: stepRunID, requiresFaceID: requiresFaceID))
            }
            return .ruleStepDecide(ruleID: ruleID, stepRunID: stepRunID, decision: "mark_done", payloadSHA256: sha)
        default:
            return .rejected(reason: Copy.DecisionError.unsupportedRuleStepAction)
        }
    }

    private static func reviewTarget(for item: DecisionItem, sessionID: String) -> DecisionReviewTarget {
        if item.why.lowercased() == "approval" {
            return .sessionApproval(
                sessionID: sessionID,
                asksID: item.asks?.id,
                requiresFaceID: item.isAtStake
            )
        }
        return .session(sessionID: sessionID, why: item.why)
    }

    private static func prepare(_ raw: [DecisionItem], sessionIDs: Set<String>?) -> [DecisionItem] {
        var seen = Set<String>()
        var result: [DecisionItem] = []
        result.reserveCapacity(raw.count)
        for item in raw {
            if let sessionIDs {
                guard let sid = item.sessionID, sessionIDs.contains(sid) else { continue }
            }
            guard seen.insert(item.id).inserted else { continue }
            result.append(item)
        }
        // Stable sort by `order` ascending while preserving helper order on ties.
        return result.enumerated()
            .sorted { lhs, rhs in
                if lhs.element.order != rhs.element.order {
                    return lhs.element.order < rhs.element.order
                }
                return lhs.offset < rhs.offset
            }
            .map(\.element)
    }

    private static func fallbackWhy(for session: SessionSummary) -> String {
        if let why = session.work?.why, !why.isEmpty { return why }
        if session.hasPendingApproval || session.activeState == .waitingApproval { return "approval" }
        if session.hasPendingQuestion || session.activeState == .waitingAnswer { return "question" }
        return session.work?.reason?.rawValue ?? "approval"
    }

    private static func fallbackApprovalItem(
        session: SessionSummary,
        work: Work?,
        approval: ApprovalRequest?,
        order: Int
    ) -> DecisionItem {
        guard let approval else {
            // Without the approval payload, treat the missing request conservatively as at stake.
            let conservativeAsks = work?.asks.map {
                Work.Asked(kind: $0.kind, id: $0.id, atStake: true, fitsBanner: false, sameCount: $0.sameCount)
            }
            return DecisionItem(
                sessionID: session.id,
                title: session.title,
                project: session.projectName ?? "",
                why: "approval",
                line: work?.line ?? "",
                asks: conservativeAsks,
                canDecide: false,
                mustReadReason: Copy.Decisions.mustReadAtStake,
                proof: .init(kind: "approval", text: work?.line ?? ""),
                actions: [.init(name: "review", title: Copy.Decisions.review, irreversible: true, isQuiet: false)],
                order: order,
                place: session.placeName
            )
        }

        let text = ApprovalText(approval)
        let asks: Work.Asked
        if let existing = work?.asks, existing.id == approval.id {
            asks = existing
        } else {
            asks = Work.Asked(kind: "approval", id: approval.id, atStake: true, fitsBanner: false)
        }
        let hasDiff = DecisionItem.nonEmpty(approval.diffPreview) != nil
        let isSafe = approval.toolName == "run_command"
            && approval.sandboxed == true
            && !hasDiff
            && text.canApproveFromCard(approval)
            && !asks.atStake
            && asks.fitsBanner

        let proof: DecisionItem.Proof
        if text.isCommand {
            let cmd = text.command ?? ""
            let note = approval.sandboxed == true ? Copy.Approval.stays(in: nil) : Copy.Approval.anywhere
            proof = .init(kind: "command", text: cmd, note: note)
        } else if hasDiff {
            proof = .init(kind: "changes", text: text.path ?? approval.summary, diffPreview: approval.diffPreview)
        } else {
            proof = .init(kind: "approval", text: approval.summary.isEmpty ? text.line : approval.summary)
        }

        var actions: [DecisionItem.Action] = []
        if isSafe {
            actions.append(.init(name: "allow", title: work?.offers(.allow)?.title ?? Copy.Row.allow))
            actions.append(.init(name: "refuse", title: work?.offers(.refuse)?.title ?? Copy.Row.refuse, isQuiet: true))
            if let always = work?.offers(.alwaysAllow) {
                actions.append(.init(name: "always_allow", title: always.title, irreversible: true, isQuiet: true))
            }
        } else {
            actions.append(.init(name: "review", title: Copy.Decisions.review, irreversible: true))
            actions.append(.init(name: "refuse", title: work?.offers(.refuse)?.title ?? Copy.Row.refuse, isQuiet: true))
        }

        return DecisionItem(
            sessionID: session.id,
            title: session.title,
            project: session.projectName ?? "",
            why: "approval",
            line: work?.line.isEmpty == false ? work!.line : text.line,
            asks: asks,
            toolName: approval.toolName,
            sandboxed: approval.sandboxed,
            diffPreview: approval.diffPreview,
            canDecide: isSafe,
            mustReadReason: isSafe ? nil : (hasDiff ? Copy.Decisions.mustReadChanges : (asks.atStake ? Copy.Decisions.mustReadAtStake : Copy.Decisions.mustReadFull)),
            proof: proof,
            actions: actions,
            order: order,
            place: session.placeName
        )
    }

    private static func fallbackQuestionItem(
        session: SessionSummary,
        work: Work?,
        question: UserQuestion?,
        order: Int
    ) -> DecisionItem {
        guard let question else {
            return DecisionItem(
                sessionID: session.id,
                title: session.title,
                project: session.projectName ?? "",
                why: "question",
                line: work?.line ?? "",
                asks: work?.asks,
                canDecide: false,
                mustReadReason: Copy.Decisions.mustReadAtStake,
                proof: .init(kind: "question", text: work?.line ?? ""),
                actions: [.init(name: "review", title: Copy.Decisions.review)],
                order: order,
                place: session.placeName
            )
        }
        let matchedAsks = work?.asks?.id == question.id ? work?.asks : nil
        return DecisionItem(
            sessionID: session.id,
            title: session.title,
            project: session.projectName ?? "",
            why: "question",
            line: work?.line.isEmpty == false ? work!.line : question.question,
            asks: matchedAsks,
            questionID: question.id,
            options: question.choices,
            allowCustom: question.allowCustom,
            canDecide: true,
            proof: .init(kind: "question", text: question.question),
            actions: [],
            order: order,
            place: session.placeName
        )
    }
}
