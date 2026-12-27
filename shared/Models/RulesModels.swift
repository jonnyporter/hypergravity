import Foundation

// MARK: - Limits and enums

private func nonEmptyTrimmed(_ raw: String?) -> String? {
    guard let trimmed = raw?.trimmingCharacters(in: .whitespacesAndNewlines), !trimmed.isEmpty else {
        return nil
    }
    return trimmed
}

private struct LossyElement<T: Decodable>: Decodable {
    let value: T?
    init(from decoder: Decoder) throws { value = try? T(from: decoder) }
}

enum RuleLimits {
    static let maxSteps = 20
    static let maxFilters = 10
    static let maxBatchEvents = 50
    static let githubIntervalRange = 60...3600
    static let defaultGitHubInterval = 300
    static let maxMinutesRange = 1...1440
    static let defaultMaxMinutes = 60
    static let maxTokensRange = 1_000...10_000_000
    static let defaultMaxTokens = 500_000
    static let maxRunsPerDayRange = 1...48
    static let defaultMaxRunsPerDay = 6
    static let maxConsecutiveFailuresRange = 1...3
    static let defaultMaxConsecutiveFailures = 3
    static let diskFloorGB = 2.0
    static let searchThreshold = 8
    static let activeCap = 20
    static let pausedCap = 5
    static let historyPageSize = 50
    static let hardGatedActions: Set<String> = ["merge", "push", "publish", "send", "buy", "delete", "change_rule"]
}

enum RuleTriggerKind: String, Codable, CaseIterable, Equatable, Hashable, Sendable {
    case schedule, local, github, webhook, unknown
}

enum RuleMissedPolicy: String, Codable, CaseIterable, Equatable, Hashable, Sendable {
    case once, skip, unknown
}

enum RuleSessionMode: String, Codable, CaseIterable, Equatable, Hashable, Sendable {
    case new, same, unknown
}

enum RuleLocalEvent: String, Codable, CaseIterable, Equatable, Hashable, Sendable {
    case checkFailed = "check_failed"
    case branchMerged = "branch_merged"
    case limitReset = "limit_reset"
    case unknown
}

enum RuleGitHubEvent: String, Codable, CaseIterable, Equatable, Hashable, Sendable {
    case issueOpened = "issue_opened"
    case issueLabeled = "issue_labeled"
    case issueUpdated = "issue_updated"
    case prOpened = "pr_opened"
    case prUpdated = "pr_updated"
    case prCheckFailed = "pr_check_failed"
    case unknown
}

enum RuleAuthorFilter: String, Codable, CaseIterable, Equatable, Hashable, Sendable {
    case any, collaborator, `self`, unknown
}

enum RuleFilterOp: String, Codable, CaseIterable, Equatable, Hashable, Sendable {
    case eq, prefix, contains, unknown
}

enum RuleWebhookFormat: String, Codable, CaseIterable, Equatable, Hashable, Sendable {
    case hmacV1 = "hmac_v1"
    case github, unknown
}

/// Rules intentionally exclude `auto`; unknown modes decode safely and cannot widen rights.
enum RulePermissionMode: String, Codable, CaseIterable, Equatable, Hashable, Sendable {
    case ask, plan, agent, unknown

    var rank: Int {
        switch self {
        case .ask: return 0
        case .plan: return 1
        case .agent: return 2
        case .unknown: return 3
        }
    }
}

enum RuleStepKind: String, Codable, CaseIterable, Equatable, Hashable, Sendable {
    case agent, command, ask, gate, notify, unknown
}

enum RuleStepEffect: String, Codable, CaseIterable, Equatable, Hashable, Sendable {
    case readOnly = "read_only"
    case localCopy = "local_copy"
    case externalOnce = "external_once"
    case unknown

    var rank: Int {
        switch self {
        case .readOnly: return 0
        case .localCopy: return 1
        case .externalOnce: return 2
        case .unknown: return 3
        }
    }

    var requiresFreshAuth: Bool { self == .externalOnce || self == .unknown }
}

enum RuleStepWhen: String, Codable, CaseIterable, Equatable, Hashable, Sendable {
    case always
    case onChange = "on_change"
    case onFailure = "on_failure"
    case unknown
}

enum RuleStepState: String, Codable, CaseIterable, Equatable, Hashable, Sendable {
    case pending, running, succeeded, failed, skipped, denied, uncertain
    case pausedDisk = "paused_disk"
    case waitingApproval = "waiting_approval"
    case waitingQuestion = "waiting_question"
    case unknown
}

enum RuleRunState: String, Codable, CaseIterable, Equatable, Hashable, Sendable {
    case pending, running, succeeded, failed, cancelled, uncertain
    case pausedDisk = "paused_disk"
    case waiting, unknown
}

enum RulePausedReason: String, Codable, CaseIterable, Equatable, Hashable, Sendable {
    case fileChanged = "file_changed"
    case diskLow = "disk_low"
    case failedThreeTimes = "failed_three_times"
    case manual
    case pausedAll = "paused_all"
    case ghSignedOut = "gh_signed_out"
    case ghMissing = "gh_missing"
    case unknown
}

enum RuleDay: String, Codable, CaseIterable, Equatable, Hashable, Sendable {
    case mon, tue, wed, thu, fri, sat, sun

    static let weekdays: [RuleDay] = [.mon, .tue, .wed, .thu, .fri]

    var shortLabel: String {
        switch self {
        case .mon: return Copy.Screen.labelMon
        case .tue: return Copy.Screen.labelTue
        case .wed: return Copy.Screen.labelWed
        case .thu: return Copy.Screen.labelThu
        case .fri: return Copy.Screen.labelFri
        case .sat: return Copy.Screen.labelSat
        case .sun: return Copy.Screen.labelSun
        }
    }

    init?(calendarWeekday: Int) {
        switch calendarWeekday {
        case 1: self = .sun
        case 2: self = .mon
        case 3: self = .tue
        case 4: self = .wed
        case 5: self = .thu
        case 6: self = .fri
        case 7: self = .sat
        default: return nil
        }
    }

    func addingDays(_ count: Int) -> RuleDay {
        let ordered: [RuleDay] = [.mon, .tue, .wed, .thu, .fri, .sat, .sun]
        guard let index = ordered.firstIndex(of: self) else { return self }
        return ordered[(index + (count % 7) + 7) % 7]
    }
}

enum RuleWaitingKind: String, Codable, CaseIterable, Equatable, Hashable, Sendable {
    case approval, question, uncertain, stopped
    case fileChanged = "file_changed"
    case diskLow = "disk_low"
    case unknown
}

enum RuleDecision: String, Codable, CaseIterable, Equatable, Hashable, Sendable {
    case allow, deny
    case markDone = "mark_done"
    case cancel
}

enum RuleSuggestionSource: String, Codable, CaseIterable, Equatable, Hashable, Sendable {
    case correction, agent, unknown
}

enum RuleSuggestionTarget: String, Codable, CaseIterable, Equatable, Hashable, Sendable {
    case agentsMD = "agents_md"
    case claudeMD = "claude_md"
    case rule, unknown
}

enum RuleSuggestionStatus: String, Codable, CaseIterable, Equatable, Hashable, Sendable {
    case pending, accepted, snoozed, dismissed, never, unknown
}

// MARK: - Declarative rule spec

struct RuleFilter: Codable, Equatable, Hashable, Sendable {
    var key: String
    var op: RuleFilterOp
    var value: String

    init(key: String = "", op: RuleFilterOp = .eq, value: String = "") {
        self.key = key
        self.op = op
        self.value = value
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        key = c.kindly(.key) ?? ""
        op = (c.kindly(.op) as String?).flatMap(RuleFilterOp.init(rawValue:)) ?? .unknown
        value = c.kindly(.value) ?? ""
    }
}

struct RuleWhen: Codable, Equatable, Hashable, Sendable {
    var kind: RuleTriggerKind
    var days: [RuleDay]
    var time: String?
    var zone: String
    var missedPolicy: RuleMissedPolicy
    var minute: String?
    var hour: String?
    var dom: String?
    var month: String?
    var dow: String?
    var event: String?
    var events: [String]
    var branch: String?
    var agent: String?
    var intervalSeconds: Int?
    var labels: [String]
    var authorFilter: RuleAuthorFilter?
    var format: RuleWebhookFormat?
    var filters: [RuleFilter]
    var acceptQueued: Bool

    enum CodingKeys: String, CodingKey {
        case kind, days, time, zone, minute, hour, dom, month, dow, event, events, branch, labels, format, filters
        case agent, scheme
        case missedPolicy = "missed_policy"
        case intervalSeconds = "interval_seconds"
        case authorFilter = "author_filter"
        case acceptQueued = "accept_queued"
    }

    init(
        kind: RuleTriggerKind = .schedule,
        days: [RuleDay] = RuleDay.weekdays,
        time: String? = "08:00",
        zone: String = TimeZone.current.identifier,
        missedPolicy: RuleMissedPolicy = .once,
        minute: String? = nil,
        hour: String? = nil,
        dom: String? = nil,
        month: String? = nil,
        dow: String? = nil,
        event: String? = nil,
        events: [String] = [],
        branch: String? = nil,
        intervalSeconds: Int? = nil,
        labels: [String] = [],
        authorFilter: RuleAuthorFilter? = nil,
        format: RuleWebhookFormat? = nil,
        filters: [RuleFilter] = [],
        acceptQueued: Bool = false
    ) {
        self.kind = kind
        self.days = days
        self.time = time
        self.zone = zone
        self.missedPolicy = missedPolicy
        self.minute = minute
        self.hour = hour
        self.dom = dom
        self.month = month
        self.dow = dow
        self.event = event
        self.events = events
        self.branch = branch
        self.intervalSeconds = intervalSeconds
        self.labels = labels
        self.authorFilter = authorFilter
        self.format = format
        self.filters = filters
        self.acceptQueued = acceptQueued
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        kind = (c.kindly(.kind) as String?).flatMap { RuleTriggerKind(rawValue: $0) ?? .unknown } ?? .schedule
        days = c.kindly(all: .days)
        time = c.kindly(.time)
        zone = c.kindly(.zone) ?? TimeZone.current.identifier
        missedPolicy = (c.kindly(.missedPolicy) as String?).flatMap { RuleMissedPolicy(rawValue: $0) ?? .unknown } ?? .once
        minute = c.kindly(.minute)
        hour = c.kindly(.hour)
        dom = c.kindly(.dom)
        month = c.kindly(.month)
        dow = c.kindly(.dow)
        event = c.kindly(.event)
        events = c.kindly(all: .events)
        branch = c.kindly(.branch)
        agent = c.kindly(.agent)
        intervalSeconds = c.kindly(.intervalSeconds)
        labels = c.kindly(all: .labels)
        authorFilter = (c.kindly(.authorFilter) as String?).flatMap { RuleAuthorFilter(rawValue: $0) ?? .unknown }
        let scheme: String? = c.kindly(.scheme) ?? c.kindly(.format)
        format = scheme.flatMap { RuleWebhookFormat(rawValue: $0) ?? .unknown }
        filters = c.kindly(all: .filters)
        acceptQueued = c.kindly(.acceptQueued) ?? false
    }

    // The editor retains other tabs' defaults. Each trigger has a strict wire schema.
    func encode(to encoder: Encoder) throws {
        var c = encoder.container(keyedBy: CodingKeys.self)
        try c.encode(kind, forKey: .kind)
        switch kind {
        case .schedule:
            try c.encode(zone, forKey: .zone)
            try c.encode(missedPolicy, forKey: .missedPolicy)
            if [minute, hour, dom, month, dow].allSatisfy({ $0 == nil }) {
                try c.encode(days, forKey: .days)
                try c.encodeIfPresent(time, forKey: .time)
            } else {
                try c.encodeIfPresent(minute, forKey: .minute)
                try c.encodeIfPresent(hour, forKey: .hour)
                try c.encodeIfPresent(dom, forKey: .dom)
                try c.encodeIfPresent(month, forKey: .month)
                try c.encodeIfPresent(dow, forKey: .dow)
            }
        case .local:
            try c.encodeIfPresent(event, forKey: .event)
            try c.encodeIfPresent(branch, forKey: .branch)
            try c.encodeIfPresent(agent, forKey: .agent)
        case .github:
            try c.encodeIfPresent(events.first ?? event, forKey: .event)
            try c.encodeIfPresent(branch, forKey: .branch)
            try c.encodeIfPresent(intervalSeconds, forKey: .intervalSeconds)
            try c.encode(labels, forKey: .labels)
            try c.encodeIfPresent(authorFilter, forKey: .authorFilter)
        case .webhook:
            try c.encode(format ?? .hmacV1, forKey: .scheme)
            try c.encode(filters, forKey: .filters)
            try c.encode(acceptQueued, forKey: .acceptQueued)
        case .unknown:
            break
        }
    }

    var localEvent: RuleLocalEvent? {
        guard let event else { return nil }
        return RuleLocalEvent(rawValue: event) ?? .unknown
    }

    var githubEvents: [RuleGitHubEvent] {
        let names = events.isEmpty ? (event.map { [$0] } ?? []) : events
        return names.map { RuleGitHubEvent(rawValue: $0) ?? .unknown }
    }
}

struct RuleWhere: Codable, Equatable, Hashable, Sendable {
    var projectRel: String
    var projectPath: String?
    var session: RuleSessionMode
    var copy: Bool

    enum CodingKeys: String, CodingKey {
        case projectRel = "project_rel"
        case projectPath = "project_path"
        case session, copy
    }

    init(projectRel: String = ".", projectPath: String? = nil, session: RuleSessionMode = .new, copy: Bool = true) {
        self.projectRel = projectRel
        self.projectPath = projectPath
        self.session = session
        self.copy = copy
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        projectRel = c.kindly(.projectRel) ?? "."
        projectPath = c.kindly(.projectPath)
        session = (c.kindly(.session) as String?).flatMap { RuleSessionMode(rawValue: $0) ?? .unknown } ?? .new
        copy = c.kindly(.copy) ?? true
    }
}

struct RuleWho: Codable, Equatable, Hashable, Sendable {
    var agent: String
    var model: String
    var effort: String?

    init(agent: String = Worker.local, model: String = Worker.anyModel, effort: String? = nil) {
        self.agent = agent
        self.model = model
        self.effort = effort
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        agent = c.kindly(.agent) ?? Worker.local
        model = c.kindly(.model) ?? Worker.anyModel
        effort = c.kindly(.effort)
    }

    var worker: Worker {
        get { Worker(agentID: agent.isEmpty ? Worker.local : agent, modelID: model.isEmpty ? Worker.anyModel : model) }
        set { (agent, model) = (newValue.agentID, newValue.modelID) }
    }

    /// Without one the helper takes the usual level.
    var level: ReasoningEffort {
        get { effort.map(ReasoningEffort.init(rawValue:)) ?? .medium }
        set { effort = newValue.rawValue }
    }

    var isExternalAgent: Bool {
        let trimmed = agent.trimmingCharacters(in: .whitespacesAndNewlines).lowercased()
        return !trimmed.isEmpty && trimmed != Worker.local
    }
}

struct RuleMayDo: Codable, Equatable, Hashable, Sendable {
    var mode: RulePermissionMode
    var commands: [String]
    var paths: [String]

    init(mode: RulePermissionMode = .ask, commands: [String] = [], paths: [String] = []) {
        self.mode = mode
        self.commands = commands
        self.paths = paths
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        mode = (c.kindly(.mode) as String?).flatMap { RulePermissionMode(rawValue: $0) ?? .unknown } ?? .ask
        commands = c.kindly(all: .commands)
        paths = c.kindly(all: .paths)
    }
}

struct RuleStop: Codable, Equatable, Hashable, Sendable {
    var maxMinutes: Int
    var maxTokens: Int
    var maxRunsPerDay: Int
    var maxConsecutiveFailures: Int

    enum CodingKeys: String, CodingKey {
        case maxMinutes = "max_minutes"
        case maxTokens = "max_tokens"
        case maxRunsPerDay = "max_runs_per_day"
        case maxConsecutiveFailures = "max_consecutive_failures"
    }

    init(
        maxMinutes: Int = RuleLimits.defaultMaxMinutes,
        maxTokens: Int = RuleLimits.defaultMaxTokens,
        maxRunsPerDay: Int = RuleLimits.defaultMaxRunsPerDay,
        maxConsecutiveFailures: Int = RuleLimits.defaultMaxConsecutiveFailures
    ) {
        self.maxMinutes = maxMinutes
        self.maxTokens = maxTokens
        self.maxRunsPerDay = maxRunsPerDay
        self.maxConsecutiveFailures = maxConsecutiveFailures
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        maxMinutes = c.kindly(.maxMinutes) ?? RuleLimits.defaultMaxMinutes
        maxTokens = c.kindly(.maxTokens) ?? RuleLimits.defaultMaxTokens
        maxRunsPerDay = c.kindly(.maxRunsPerDay) ?? RuleLimits.defaultMaxRunsPerDay
        maxConsecutiveFailures = c.kindly(.maxConsecutiveFailures) ?? RuleLimits.defaultMaxConsecutiveFailures
    }
}

struct RuleStep: Codable, Equatable, Hashable, Identifiable, Sendable {
    var id: String
    var kind: RuleStepKind
    var effect: RuleStepEffect
    var prompt: String?
    var command: String?
    var question: String?
    var options: [String]
    var action: String?
    var when: RuleStepWhen
    var retries: Int
    var timeoutSeconds: Int
    var retryFromCheckpoint: Bool

    enum CodingKeys: String, CodingKey {
        case id, kind, effect, prompt, command, question, options, action, when, retries
        case timeoutSeconds = "timeout_seconds"
        case retryFromCheckpoint = "retry_from_checkpoint"
    }

    init(
        id: String = "",
        kind: RuleStepKind = .agent,
        effect: RuleStepEffect = .readOnly,
        prompt: String? = nil,
        command: String? = nil,
        question: String? = nil,
        options: [String] = [],
        action: String? = nil,
        when: RuleStepWhen = .always,
        retries: Int = 0,
        timeoutSeconds: Int = 1800,
        retryFromCheckpoint: Bool = false
    ) {
        self.id = id
        self.kind = kind
        self.effect = effect
        self.prompt = prompt
        self.command = command
        self.question = question
        self.options = options
        self.action = action
        self.when = when
        self.retries = retries
        self.timeoutSeconds = timeoutSeconds
        self.retryFromCheckpoint = retryFromCheckpoint
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        id = c.kindly(.id) ?? ""
        kind = (c.kindly(.kind) as String?).flatMap { RuleStepKind(rawValue: $0) ?? .unknown } ?? .unknown
        effect = (c.kindly(.effect) as String?).flatMap { RuleStepEffect(rawValue: $0) ?? .unknown } ?? .unknown
        prompt = c.kindly(.prompt)
        command = c.kindly(.command)
        question = c.kindly(.question)
        options = c.kindly(all: .options)
        action = c.kindly(.action)
        when = (c.kindly(.when) as String?).flatMap { RuleStepWhen(rawValue: $0) ?? .unknown } ?? .always
        retries = c.kindly(.retries) ?? 0
        timeoutSeconds = c.kindly(.timeoutSeconds) ?? 1800
        retryFromCheckpoint = c.kindly(.retryFromCheckpoint) ?? false
    }
}

struct RuleSpec: Codable, Equatable, Hashable, Sendable {
    var schema: Int
    var id: String
    var name: String
    var sentence: String
    var when: RuleWhen
    var place: RuleWhere
    var who: RuleWho
    var mayDo: RuleMayDo
    var stop: RuleStop
    var steps: [RuleStep]

    enum CodingKeys: String, CodingKey {
        case schema, id, name, sentence, when, who, stop, steps
        case place = "where"
        case mayDo = "may_do"
    }

    init(
        schema: Int = 1,
        id: String = "",
        name: String = "",
        sentence: String = "",
        when: RuleWhen = RuleWhen(),
        place: RuleWhere = RuleWhere(),
        who: RuleWho = RuleWho(),
        mayDo: RuleMayDo = RuleMayDo(),
        stop: RuleStop = RuleStop(),
        steps: [RuleStep] = []
    ) {
        self.schema = schema
        self.id = id
        self.name = name
        self.sentence = sentence
        self.when = when
        self.place = place
        self.who = who
        self.mayDo = mayDo
        self.stop = stop
        self.steps = steps
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        schema = c.kindly(.schema) ?? 1
        id = c.kindly(.id) ?? ""
        name = c.kindly(.name) ?? ""
        sentence = c.kindly(.sentence) ?? ""
        when = c.kindly(.when) ?? RuleWhen()
        place = c.kindly(.place) ?? RuleWhere()
        who = c.kindly(.who) ?? RuleWho()
        mayDo = c.kindly(.mayDo) ?? RuleMayDo()
        stop = c.kindly(.stop) ?? RuleStop()
        steps = c.kindly(all: .steps)
    }
}

// MARK: - List, waiting, suggestions, detail, and runs

struct RuleCounts: Codable, Equatable, Hashable, Sendable {
    var active: Int
    var paused: Int
    var waiting: Int
    var suggestions: Int
    var total: Int

    private enum LegacyKeys: String, CodingKey { case on }

    init(active: Int = 0, paused: Int = 0, waiting: Int = 0, suggestions: Int = 0, total: Int? = nil) {
        self.active = max(0, active)
        self.paused = max(0, paused)
        self.waiting = max(0, waiting)
        self.suggestions = max(0, suggestions)
        self.total = max(0, total ?? (self.active + self.paused))
    }

    init(rules: [RuleSummary], waiting: [RuleWaitingItem], suggestions: [RuleSuggestion]) {
        let activeCount = rules.filter(\.isActive).count
        self.init(
            active: activeCount,
            paused: rules.count - activeCount,
            waiting: waiting.count,
            suggestions: suggestions.count,
            total: rules.count
        )
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        let legacy = try decoder.container(keyedBy: LegacyKeys.self)
        active = max(0, (c.kindly(.active) as Int?) ?? (legacy.kindly(.on) as Int?) ?? 0)
        paused = max(0, (c.kindly(.paused) as Int?) ?? 0)
        waiting = max(0, (c.kindly(.waiting) as Int?) ?? 0)
        suggestions = max(0, (c.kindly(.suggestions) as Int?) ?? 0)
        total = max(0, (c.kindly(.total) as Int?) ?? (active + paused))
    }
}

struct RuleLastRun: Codable, Equatable, Hashable, Sendable {
    var runID: String?
    var state: RuleRunState
    var hasResult: Bool
    var summary: String?
    var error: String?
    var triggerKind: String?
    var startedAt: String?
    var endedAt: String?
    var tokensUsed: Int
    var missedPolicy: RuleMissedPolicy?

    enum CodingKeys: String, CodingKey {
        case state, summary, error
        case runID = "run_id"
        case hasResult = "has_result"
        case triggerKind = "trigger_kind"
        case startedAt = "started_at"
        case endedAt = "ended_at"
        case tokensUsed = "tokens_used"
        case missedPolicy = "missed_policy"
    }

    init(
        runID: String? = nil,
        state: RuleRunState = .unknown,
        hasResult: Bool = false,
        summary: String? = nil,
        error: String? = nil,
        triggerKind: String? = nil,
        startedAt: String? = nil,
        endedAt: String? = nil,
        tokensUsed: Int = 0,
        missedPolicy: RuleMissedPolicy? = nil
    ) {
        self.runID = runID
        self.state = state
        self.hasResult = hasResult
        self.summary = summary
        self.error = error
        self.triggerKind = triggerKind
        self.startedAt = startedAt
        self.endedAt = endedAt
        self.tokensUsed = max(0, tokensUsed)
        self.missedPolicy = missedPolicy
    }

    init(from decoder: Decoder) throws {
        if let text = try? decoder.singleValueContainer().decode(String.self) {
            let trimmed = text.trimmingCharacters(in: .whitespacesAndNewlines)
            self.init(
                state: trimmed == Copy.Rules.quietNone ? .succeeded : .unknown,
                hasResult: false,
                summary: trimmed.isEmpty ? nil : trimmed
            )
            return
        }
        let c = try decoder.container(keyedBy: CodingKeys.self)
        self.init(
            runID: c.kindly(.runID),
            state: (c.kindly(.state) as String?).flatMap { RuleRunState(rawValue: $0) ?? .unknown } ?? .unknown,
            hasResult: c.kindly(.hasResult) ?? false,
            summary: c.kindly(.summary),
            error: c.kindly(.error),
            triggerKind: c.kindly(.triggerKind),
            startedAt: c.kindly(.startedAt),
            endedAt: c.kindly(.endedAt),
            tokensUsed: c.kindly(.tokensUsed) ?? 0,
            missedPolicy: (c.kindly(.missedPolicy) as String?).flatMap { RuleMissedPolicy(rawValue: $0) ?? .unknown }
        )
    }

    var isQuiet: Bool { state == .succeeded && !hasResult }
}

struct RuleSummary: Codable, Equatable, Hashable, Identifiable, Sendable {
    let id: String
    var name: String
    var sentence: String
    var summary: String
    var projectPath: String
    var filePath: String
    var enabled: Bool
    var enabledHash: String?
    var currentHash: String?
    var pausedReason: String?
    var consecutiveFailures: Int
    var alertedStop: Bool
    var lastError: String?
    var nextDueAt: String?
    var lastRun: RuleLastRun?
    var triggerKind: RuleTriggerKind?
    var waitingCount: Int
    var hasWebhook: Bool
    var updatedAt: String?

    enum CodingKeys: String, CodingKey {
        case id, name, sentence, summary, enabled
        case projectPath = "project_path"
        case filePath = "file_path"
        case enabledHash = "enabled_hash"
        case currentHash = "current_hash"
        case pausedReason = "paused_reason"
        case consecutiveFailures = "consecutive_failures"
        case alertedStop = "alerted_stop"
        case lastError = "last_error"
        case nextDueAt = "next_due_at"
        case lastRun = "last_run"
        case triggerKind = "trigger_kind"
        case waitingCount = "waiting_count"
        case hasWebhook = "has_webhook"
        case updatedAt = "updated_at"
    }

    init(
        id: String,
        name: String? = nil,
        sentence: String = "",
        summary: String = "",
        projectPath: String = "",
        filePath: String? = nil,
        enabled: Bool = false,
        enabledHash: String? = nil,
        currentHash: String? = nil,
        pausedReason: String? = nil,
        consecutiveFailures: Int = 0,
        alertedStop: Bool = false,
        lastError: String? = nil,
        nextDueAt: String? = nil,
        lastRun: RuleLastRun? = nil,
        triggerKind: RuleTriggerKind? = nil,
        waitingCount: Int = 0,
        hasWebhook: Bool = false,
        updatedAt: String? = nil
    ) {
        self.id = id
        self.name = (name?.isEmpty == false ? name : nil) ?? id
        self.sentence = sentence
        self.summary = summary
        self.projectPath = projectPath
        self.filePath = (filePath?.isEmpty == false ? filePath : nil) ?? ".hypergravity/rules/\(id).toml"
        self.enabled = enabled
        self.enabledHash = enabledHash
        self.currentHash = currentHash
        self.pausedReason = pausedReason
        self.consecutiveFailures = max(0, consecutiveFailures)
        self.alertedStop = alertedStop
        self.lastError = lastError
        self.nextDueAt = nextDueAt
        self.lastRun = lastRun
        self.triggerKind = triggerKind
        self.waitingCount = max(0, waitingCount)
        self.hasWebhook = hasWebhook
        self.updatedAt = updatedAt
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        id = try c.decode(String.self, forKey: .id)
        let rawName: String? = c.kindly(.name)
        name = (rawName?.isEmpty == false ? rawName : nil) ?? id
        sentence = c.kindly(.sentence) ?? ""
        summary = c.kindly(.summary) ?? ""
        projectPath = c.kindly(.projectPath) ?? ""
        let rawFile: String? = c.kindly(.filePath)
        filePath = (rawFile?.isEmpty == false ? rawFile : nil) ?? ".hypergravity/rules/\(id).toml"
        enabled = c.kindly(.enabled) ?? false
        enabledHash = c.kindly(.enabledHash)
        currentHash = c.kindly(.currentHash)
        pausedReason = c.kindly(.pausedReason)
        consecutiveFailures = max(0, c.kindly(.consecutiveFailures) ?? 0)
        alertedStop = c.kindly(.alertedStop) ?? false
        lastError = c.kindly(.lastError)
        nextDueAt = c.kindly(.nextDueAt)
        lastRun = c.kindly(.lastRun)
        triggerKind = (c.kindly(.triggerKind) as String?).flatMap { RuleTriggerKind(rawValue: $0) ?? .unknown }
        waitingCount = max(0, c.kindly(.waitingCount) ?? 0)
        hasWebhook = c.kindly(.hasWebhook) ?? false
        updatedAt = c.kindly(.updatedAt)
    }

    var pausedReasonKind: RulePausedReason? {
        guard let trimmed = nonEmptyTrimmed(pausedReason) else { return nil }
        return RulePausedReason(rawValue: trimmed) ?? .unknown
    }

    var isFileChanged: Bool { pausedReasonKind == .fileChanged }
    var isDiskLow: Bool { pausedReasonKind == .diskLow }
    var isFailedThreeTimes: Bool { pausedReasonKind == .failedThreeTimes }
    var isActive: Bool { enabled && pausedReasonKind == nil }

    var isApprovedForPhone: Bool {
        guard let enabledHash = nonEmptyTrimmed(enabledHash),
              let currentHash = nonEmptyTrimmed(currentHash),
              currentHash == enabledHash else {
            return false
        }
        switch pausedReasonKind {
        case nil, .manual, .pausedAll, .failedThreeTimes:
            return true
        case .fileChanged, .diskLow, .ghSignedOut, .ghMissing, .unknown:
            return false
        }
    }

    var statusLine: String? {
        let error = nonEmptyTrimmed(lastError)
        switch pausedReasonKind {
        case .fileChanged:
            return Copy.Rules.fileChanged
        case .diskLow:
            return Copy.Rules.diskLow
        case .failedThreeTimes:
            return error.map { Copy.Validation.lastError("\(Copy.Rules.failedThree)", "\($0)") } ?? Copy.Rules.failedThree
        case .ghSignedOut, .ghMissing:
            return error ?? lastRun?.summary
        case .pausedAll:
            return Copy.Rules.stoppedBanner
        case .manual:
            return lastRun?.summary ?? error
        case .unknown:
            return error ?? nonEmptyTrimmed(pausedReason) ?? lastRun?.summary
        case nil:
            return lastRun?.summary ?? error
        }
    }

    var mark: StatusMark.Kind {
        if waitingCount > 0 { return .waiting }
        switch pausedReasonKind {
        case .failedThreeTimes, .ghSignedOut, .ghMissing:
            return .failed
        case .fileChanged, .diskLow, .pausedAll, .unknown:
            return .unfinished
        case .manual:
            return .done
        case nil:
            return isActive ? .ready : .done
        }
    }
}

struct RuleWaitingItem: Codable, Equatable, Hashable, Identifiable, Sendable {
    let id: String
    var ruleID: String
    var ruleName: String
    var runID: String?
    var stepRunID: String?
    var kind: RuleWaitingKind
    var summary: String
    var action: String?
    var effect: RuleStepEffect
    var payloadPreview: String?
    var payloadSHA256: String?
    var options: [String]
    var heldSince: String?

    enum CodingKeys: String, CodingKey {
        case id, kind, summary, action, effect, options
        case ruleID = "rule_id"
        case ruleName = "rule_name"
        case runID = "run_id"
        case stepRunID = "step_run_id"
        case payloadPreview = "payload_preview"
        case payloadSHA256 = "payload_sha256"
        case heldSince = "held_since"
    }

    private enum ExtraKeys: String, CodingKey {
        case createdAt = "created_at"
        case startedAt = "started_at"
    }

    init(
        id: String,
        ruleID: String = "",
        ruleName: String = "",
        runID: String? = nil,
        stepRunID: String? = nil,
        kind: RuleWaitingKind = .approval,
        summary: String = "",
        action: String? = nil,
        effect: RuleStepEffect = .unknown,
        payloadPreview: String? = nil,
        payloadSHA256: String? = nil,
        options: [String] = [],
        heldSince: String? = nil
    ) {
        self.id = id
        self.ruleID = ruleID
        self.ruleName = ruleName
        self.runID = runID
        self.stepRunID = stepRunID
        self.kind = kind
        self.summary = summary
        self.action = action
        self.effect = effect
        self.payloadPreview = payloadPreview
        self.payloadSHA256 = payloadSHA256
        self.options = options
        self.heldSince = heldSince
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        let extra = try decoder.container(keyedBy: ExtraKeys.self)
        let decodedRuleID = nonEmptyTrimmed(c.kindly(.ruleID)) ?? ""
        let decodedRunID = nonEmptyTrimmed(c.kindly(.runID))
        let decodedStepRunID = nonEmptyTrimmed(c.kindly(.stepRunID))
        let decodedKind = (c.kindly(.kind) as String?).flatMap { RuleWaitingKind(rawValue: $0) ?? .unknown } ?? .unknown
        let decodedSummary = (c.kindly(.summary) as String?) ?? ""
        let decodedHeldSince = nonEmptyTrimmed(c.kindly(.heldSince))
            ?? nonEmptyTrimmed(extra.kindly(.createdAt))
            ?? nonEmptyTrimmed(extra.kindly(.startedAt))
        let explicitID = nonEmptyTrimmed(c.kindly(.id)) ?? decodedStepRunID ?? decodedRunID
        let resolvedID: String
        if let explicitID {
            resolvedID = explicitID
        } else if !decodedRuleID.isEmpty {
            let suffix = decodedHeldSince.map { ":\($0)" } ?? ""
            resolvedID = "\(decodedRuleID):\(decodedKind.rawValue):\(decodedSummary)\(suffix)"
        } else {
            throw DecodingError.dataCorruptedError(forKey: .id, in: c, debugDescription: "Missing waiting item ID.")
        }
        id = resolvedID
        ruleID = decodedRuleID
        ruleName = nonEmptyTrimmed(c.kindly(.ruleName)) ?? decodedRuleID
        runID = decodedRunID
        stepRunID = decodedStepRunID
        kind = decodedKind
        summary = decodedSummary
        action = c.kindly(.action)
        // Missing or unknown effect stays fail-closed so phones require fresh confirmation.
        effect = (c.kindly(.effect) as String?).flatMap { RuleStepEffect(rawValue: $0) ?? .unknown } ?? .unknown
        payloadPreview = c.kindly(.payloadPreview)
        payloadSHA256 = c.kindly(.payloadSHA256)
        options = c.kindly(all: .options)
        heldSince = decodedHeldSince
    }

    var requiresFreshAuth: Bool {
        kind == .uncertain || effect.requiresFreshAuth
    }
}

/// Shared across `r7` (rules) and `g7` (repeated-correction offers). No separate `RuleOffer.swift`.
struct RuleSuggestion: Codable, Equatable, Hashable, Identifiable, Sendable {
    struct Evidence: Codable, Equatable, Hashable, Sendable {
        var sessionID: String?
        var title: String
        var at: String?
        var excerpt: String?

        enum CodingKeys: String, CodingKey {
            case title, at, excerpt
            case sessionID = "session_id"
        }

        init(sessionID: String? = nil, title: String = "", at: String? = nil, excerpt: String? = nil) {
            self.sessionID = sessionID
            self.title = title
            self.at = at
            self.excerpt = excerpt
        }

        init(from decoder: Decoder) throws {
            if let text = try? decoder.singleValueContainer().decode(String.self) {
                self.init(title: text)
                return
            }
            let c = try decoder.container(keyedBy: CodingKeys.self)
            let decodedSessionID: String? = c.kindly(.sessionID)
            self.init(
                sessionID: decodedSessionID,
                title: (c.kindly(.title) as String?) ?? decodedSessionID ?? "",
                at: c.kindly(.at),
                excerpt: c.kindly(.excerpt)
            )
        }
    }

    let id: String
    var source: RuleSuggestionSource
    var projectPath: String
    var fingerprint: String?
    var target: RuleSuggestionTarget
    var targetPath: String?
    var title: String?
    var sentence: String
    var draftContent: String
    var evidence: [Evidence]
    var status: RuleSuggestionStatus
    var currentHash: String?
    var diffPreview: String?
    var lastOfferedAt: String?
    var snoozeUntil: String?
    var createdAt: String?

    enum CodingKeys: String, CodingKey {
        case id, source, fingerprint, target, title, sentence, evidence, status
        case projectPath = "project_path"
        case targetPath = "target_path"
        case draftContent = "draft_content"
        case currentHash = "current_hash"
        case diffPreview = "diff_preview"
        case lastOfferedAt = "last_offered_at"
        case snoozeUntil = "snooze_until"
        case createdAt = "created_at"
    }

    private enum LegacyKeys: String, CodingKey {
        case evidenceJSON = "evidence_json"
        case targetFile = "target_file"
    }

    init(
        id: String,
        source: RuleSuggestionSource = .correction,
        projectPath: String = "",
        fingerprint: String? = nil,
        target: RuleSuggestionTarget = .agentsMD,
        targetPath: String? = nil,
        title: String? = nil,
        sentence: String = "",
        draftContent: String = "",
        evidence: [Evidence] = [],
        status: RuleSuggestionStatus = .pending,
        currentHash: String? = nil,
        diffPreview: String? = nil,
        lastOfferedAt: String? = nil,
        snoozeUntil: String? = nil,
        createdAt: String? = nil
    ) {
        self.id = id
        self.source = source
        self.projectPath = projectPath
        self.fingerprint = fingerprint
        self.target = target
        self.targetPath = targetPath
        self.title = title
        self.sentence = sentence
        self.draftContent = draftContent
        self.evidence = evidence
        self.status = status
        self.currentHash = currentHash
        self.diffPreview = diffPreview
        self.lastOfferedAt = lastOfferedAt
        self.snoozeUntil = snoozeUntil
        self.createdAt = createdAt
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        let legacy = try decoder.container(keyedBy: LegacyKeys.self)
        id = try c.decode(String.self, forKey: .id)
        source = (c.kindly(.source) as String?).flatMap { RuleSuggestionSource(rawValue: $0) ?? .unknown } ?? .unknown
        projectPath = c.kindly(.projectPath) ?? ""
        fingerprint = c.kindly(.fingerprint)
        target = (c.kindly(.target) as String?).flatMap { RuleSuggestionTarget(rawValue: $0) ?? .unknown } ?? .unknown
        targetPath = c.kindly(.targetPath) ?? legacy.kindly(.targetFile)
        title = c.kindly(.title)
        sentence = c.kindly(.sentence) ?? ""
        draftContent = c.kindly(.draftContent) ?? ""
        enum SourceKeys: CodingKey { case sources }
        let nested = try? c.nestedContainer(keyedBy: SourceKeys.self, forKey: .evidence)
        let directEvidence: [Evidence] = nested?.kindly(all: .sources) ?? c.kindly(all: .evidence)
        if !directEvidence.isEmpty {
            evidence = directEvidence
        } else if let rawJSON: String = legacy.kindly(.evidenceJSON),
                  let data = rawJSON.data(using: .utf8),
                  let lossy = try? JSONDecoder().decode([LossyElement<Evidence>].self, from: data) {
            evidence = lossy.compactMap(\.value)
        } else {
            evidence = []
        }
        status = (c.kindly(.status) as String?).flatMap { RuleSuggestionStatus(rawValue: $0) ?? .unknown } ?? .pending
        currentHash = c.kindly(.currentHash)
        diffPreview = c.kindly(.diffPreview)
        lastOfferedAt = c.kindly(.lastOfferedAt)
        snoozeUntil = c.kindly(.snoozeUntil)
        createdAt = c.kindly(.createdAt)
    }

    var projectName: String { PathWords.name(projectPath) }

    var displayTargetFile: String {
        if let targetPath, !targetPath.isEmpty { return targetPath }
        switch target {
        case .agentsMD: return "AGENTS.md"
        case .claudeMD: return "CLAUDE.md"
        case .rule: return Copy.Screen.labelRuleFile
        case .unknown: return "file"
        }
    }

    var displayTitle: String {
        guard let trimmed = title?.trimmingCharacters(in: .whitespacesAndNewlines), !trimmed.isEmpty else {
            return sentence
        }
        return trimmed
    }

    var isMacOnlyToAccept: Bool { target != .rule }
    var sessionCount: Int { evidence.count }

    func sourcesLine(timeZone: TimeZone = .current) -> String? {
        RuleFormatting.sourcesLine(evidence, timeZone: timeZone)
    }
}

struct RuleSuggestionsResponse: Codable, Equatable, Sendable {
    var suggestions: [RuleSuggestion]

    init(suggestions: [RuleSuggestion] = []) { self.suggestions = suggestions }

    init(from decoder: Decoder) throws {
        if let list = try? decoder.singleValueContainer().decode([LossyElement<RuleSuggestion>].self) {
            suggestions = list.compactMap(\.value)
            return
        }
        let c = try decoder.container(keyedBy: CodingKeys.self)
        suggestions = c.kindly(all: .suggestions)
    }
}

struct RulesOverviewResponse: Codable, Equatable, Sendable {
    var pausedAll: Bool
    var diskPaused: Bool
    var counts: RuleCounts
    var waiting: [RuleWaitingItem]
    var suggestions: [RuleSuggestion]
    var rules: [RuleSummary]

    enum CodingKeys: String, CodingKey {
        case counts, waiting, suggestions, rules
        case pausedAll = "paused_all"
        case diskPaused = "disk_paused"
    }

    init(
        pausedAll: Bool = false,
        diskPaused: Bool = false,
        counts: RuleCounts? = nil,
        waiting: [RuleWaitingItem] = [],
        suggestions: [RuleSuggestion] = [],
        rules: [RuleSummary] = []
    ) {
        self.pausedAll = pausedAll
        self.diskPaused = diskPaused
        self.waiting = waiting
        self.suggestions = suggestions
        self.rules = rules
        self.counts = counts ?? RuleCounts(rules: rules, waiting: waiting, suggestions: suggestions)
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        pausedAll = c.kindly(.pausedAll) ?? false
        diskPaused = c.kindly(.diskPaused) ?? false
        waiting = c.kindly(all: .waiting)
        suggestions = c.kindly(all: .suggestions)
        rules = c.kindly(all: .rules)
        counts = c.kindly(.counts) ?? RuleCounts(rules: rules, waiting: waiting, suggestions: suggestions)
    }
}

struct RuleStepRun: Codable, Equatable, Hashable, Identifiable, Sendable {
    let stepRunID: String
    var runID: String
    var ownerKind: String
    var ownerID: String
    var stepID: String
    var attempt: Int
    var idempotencyKey: String?
    var kind: RuleStepKind
    var effect: RuleStepEffect
    var state: RuleStepState
    var sideEffectDone: Bool
    var checkpointRef: String?
    var action: String?
    var payloadPreview: String?
    var payloadSHA256: String?
    var resultJSON: String?
    var error: String?
    var startedAt: String?
    var endedAt: String?

    var id: String { stepRunID }

    enum CodingKeys: String, CodingKey {
        case attempt, kind, effect, state, action, error
        case stepRunID = "step_run_id"
        case runID = "run_id"
        case ownerKind = "owner_kind"
        case ownerID = "owner_id"
        case stepID = "step_id"
        case idempotencyKey = "idempotency_key"
        case sideEffectDone = "side_effect_done"
        case checkpointRef = "checkpoint_ref"
        case payloadPreview = "payload_preview"
        case payloadSHA256 = "payload_sha256"
        case resultJSON = "result_json"
        case startedAt = "started_at"
        case endedAt = "ended_at"
    }

    private enum ExtraKeys: String, CodingKey { case id }

    init(
        stepRunID: String,
        runID: String = "",
        ownerKind: String = "rule",
        ownerID: String = "",
        stepID: String = "",
        attempt: Int = 1,
        idempotencyKey: String? = nil,
        kind: RuleStepKind = .unknown,
        effect: RuleStepEffect = .unknown,
        state: RuleStepState = .pending,
        sideEffectDone: Bool = false,
        checkpointRef: String? = nil,
        action: String? = nil,
        payloadPreview: String? = nil,
        payloadSHA256: String? = nil,
        resultJSON: String? = nil,
        error: String? = nil,
        startedAt: String? = nil,
        endedAt: String? = nil
    ) {
        self.stepRunID = stepRunID
        self.runID = runID
        self.ownerKind = ownerKind
        self.ownerID = ownerID
        self.stepID = stepID
        self.attempt = max(1, attempt)
        self.idempotencyKey = idempotencyKey
        self.kind = kind
        self.effect = effect
        self.state = state
        self.sideEffectDone = sideEffectDone
        self.checkpointRef = checkpointRef
        self.action = action
        self.payloadPreview = payloadPreview
        self.payloadSHA256 = payloadSHA256
        self.resultJSON = resultJSON
        self.error = error
        self.startedAt = startedAt
        self.endedAt = endedAt
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        let extra = try decoder.container(keyedBy: ExtraKeys.self)
        let rawID = nonEmptyTrimmed(c.kindly(.stepRunID)) ?? nonEmptyTrimmed(extra.kindly(.id))
        guard let rawID else {
            throw DecodingError.dataCorruptedError(forKey: .stepRunID, in: c, debugDescription: "Missing step_run_id.")
        }
        stepRunID = rawID
        runID = c.kindly(.runID) ?? ""
        ownerKind = c.kindly(.ownerKind) ?? "rule"
        ownerID = c.kindly(.ownerID) ?? ""
        stepID = c.kindly(.stepID) ?? ""
        attempt = max(1, (c.kindly(.attempt) as Int?) ?? 1)
        idempotencyKey = c.kindly(.idempotencyKey)
        kind = (c.kindly(.kind) as String?).flatMap { RuleStepKind(rawValue: $0) ?? .unknown } ?? .unknown
        effect = (c.kindly(.effect) as String?).flatMap { RuleStepEffect(rawValue: $0) ?? .unknown } ?? .unknown
        state = (c.kindly(.state) as String?).flatMap { RuleStepState(rawValue: $0) ?? .unknown } ?? .unknown
        sideEffectDone = c.kindly(.sideEffectDone) ?? false
        checkpointRef = c.kindly(.checkpointRef)
        action = c.kindly(.action)
        payloadPreview = c.kindly(.payloadPreview)
        payloadSHA256 = c.kindly(.payloadSHA256)
        resultJSON = c.kindly(.resultJSON)
        error = c.kindly(.error)
        startedAt = c.kindly(.startedAt)
        endedAt = c.kindly(.endedAt)
    }

    var isUncertain: Bool { state == .uncertain }
    var isHeld: Bool { state == .waitingApproval || state == .waitingQuestion || state == .uncertain }
    var requiresFreshAuth: Bool { isUncertain || effect.requiresFreshAuth }
}

struct RuleRun: Codable, Equatable, Hashable, Identifiable, Sendable {
    let runID: String
    var ownerKind: String
    var ownerID: String
    var ruleID: String?
    var triggerKind: String
    var slotKey: String?
    var sessionID: String?
    var copyPath: String?
    var state: RuleRunState
    var hasResult: Bool
    var summary: String?
    var tokensUsed: Int
    var startedAt: String
    var endedAt: String?
    var steps: [RuleStepRun]

    var id: String { runID }

    enum CodingKeys: String, CodingKey {
        case state, summary, steps
        case runID = "run_id"
        case ownerKind = "owner_kind"
        case ownerID = "owner_id"
        case ruleID = "rule_id"
        case triggerKind = "trigger_kind"
        case slotKey = "slot_key"
        case sessionID = "session_id"
        case copyPath = "copy_path"
        case hasResult = "has_result"
        case tokensUsed = "tokens_used"
        case startedAt = "started_at"
        case endedAt = "ended_at"
    }

    private enum ExtraKeys: String, CodingKey { case id }

    init(
        runID: String,
        ownerKind: String = "rule",
        ownerID: String = "",
        ruleID: String? = nil,
        triggerKind: String = "",
        slotKey: String? = nil,
        sessionID: String? = nil,
        copyPath: String? = nil,
        state: RuleRunState = .pending,
        hasResult: Bool = false,
        summary: String? = nil,
        tokensUsed: Int = 0,
        startedAt: String = "",
        endedAt: String? = nil,
        steps: [RuleStepRun] = []
    ) {
        self.runID = runID
        self.ownerKind = ownerKind
        self.ownerID = ownerID
        self.ruleID = ruleID
        self.triggerKind = triggerKind
        self.slotKey = slotKey
        self.sessionID = sessionID
        self.copyPath = copyPath
        self.state = state
        self.hasResult = hasResult
        self.summary = summary
        self.tokensUsed = max(0, tokensUsed)
        self.startedAt = startedAt
        self.endedAt = endedAt
        self.steps = steps
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        let extra = try decoder.container(keyedBy: ExtraKeys.self)
        let rawID = nonEmptyTrimmed(c.kindly(.runID)) ?? nonEmptyTrimmed(extra.kindly(.id))
        guard let rawID else {
            throw DecodingError.dataCorruptedError(forKey: .runID, in: c, debugDescription: "Missing run_id.")
        }
        runID = rawID
        ownerKind = c.kindly(.ownerKind) ?? "rule"
        ownerID = c.kindly(.ownerID) ?? ""
        ruleID = c.kindly(.ruleID)
        triggerKind = c.kindly(.triggerKind) ?? ""
        slotKey = c.kindly(.slotKey)
        sessionID = c.kindly(.sessionID)
        copyPath = c.kindly(.copyPath)
        state = (c.kindly(.state) as String?).flatMap { RuleRunState(rawValue: $0) ?? .unknown } ?? .unknown
        hasResult = c.kindly(.hasResult) ?? false
        summary = c.kindly(.summary)
        tokensUsed = max(0, c.kindly(.tokensUsed) ?? 0)
        startedAt = c.kindly(.startedAt) ?? ""
        endedAt = c.kindly(.endedAt)
        steps = c.kindly(all: .steps)
    }

    var isQuiet: Bool {
        state == .succeeded && !hasResult && steps.allSatisfy { !$0.isHeld && $0.state != .failed }
    }
}

struct RuleRunsResponse: Codable, Equatable, Sendable {
    var runs: [RuleRun]
    var total: Int
    var limit: Int
    var offset: Int
    var hasMore: Bool

    enum CodingKeys: String, CodingKey {
        case runs, total, limit, offset
        case hasMore = "has_more"
    }

    init(
        runs: [RuleRun] = [],
        total: Int? = nil,
        limit: Int = RuleLimits.historyPageSize,
        offset: Int = 0,
        hasMore: Bool? = nil
    ) {
        self.runs = runs
        self.limit = max(1, limit)
        self.offset = max(0, offset)
        self.total = max(runs.count, total ?? runs.count)
        self.hasMore = hasMore ?? (self.offset + runs.count < self.total)
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        let decodedRuns: [RuleRun] = c.kindly(all: .runs)
        let decodedLimit = max(1, (c.kindly(.limit) as Int?) ?? RuleLimits.historyPageSize)
        let decodedOffset = max(0, (c.kindly(.offset) as Int?) ?? 0)
        let decodedTotal = max(decodedRuns.count, (c.kindly(.total) as Int?) ?? decodedRuns.count)
        runs = decodedRuns
        limit = decodedLimit
        offset = decodedOffset
        total = decodedTotal
        hasMore = c.kindly(.hasMore) ?? (decodedOffset + decodedRuns.count < decodedTotal)
    }
}

struct RuleDetail: Codable, Equatable, Identifiable, Sendable, CustomStringConvertible, CustomDebugStringConvertible {
    let id: String
    var spec: RuleSpec?
    var projectPath: String
    var filePath: String
    var enabled: Bool
    var enabledHash: String?
    var currentHash: String?
    var pausedReason: String?
    var consecutiveFailures: Int
    var alertedStop: Bool
    var lastCursor: String?
    var nextDueAt: String?
    var fileChangedDiff: String?
    var activeRun: RuleRun?
    var heldSteps: [RuleStepRun]
    var hookURL: String?
    var relaySupportsHooks: Bool?
    var updatedAt: String?

    enum CodingKeys: String, CodingKey {
        case id, spec, enabled
        case projectPath = "project_path"
        case filePath = "file_path"
        case enabledHash = "enabled_hash"
        case currentHash = "current_hash"
        case pausedReason = "paused_reason"
        case consecutiveFailures = "consecutive_failures"
        case alertedStop = "alerted_stop"
        case lastCursor = "last_cursor"
        case nextDueAt = "next_due_at"
        case fileChangedDiff = "file_changed_diff"
        case activeRun = "active_run"
        case heldSteps = "held_steps"
        case hookURL = "hook_url"
        case relaySupportsHooks = "relay_supports_hooks"
        case updatedAt = "updated_at"
    }

    private struct NestedState: Decodable {
        var enabled: Bool?
        var enabledHash: String?
        var currentHash: String?
        var pausedReason: String?
        var consecutiveFailures: Int?
        var alertedStop: Bool?
        var lastCursor: String?
        var nextDueAt: String?
        var updatedAt: String?

        enum CodingKeys: String, CodingKey {
            case enabled
            case enabledHash = "enabled_hash"
            case currentHash = "current_hash"
            case pausedReason = "paused_reason"
            case consecutiveFailures = "consecutive_failures"
            case alertedStop = "alerted_stop"
            case lastCursor = "last_cursor"
            case nextDueAt = "next_due_at"
            case updatedAt = "updated_at"
        }

        init(from decoder: Decoder) throws {
            let c = try decoder.container(keyedBy: CodingKeys.self)
            enabled = c.kindly(.enabled)
            enabledHash = c.kindly(.enabledHash)
            currentHash = c.kindly(.currentHash)
            pausedReason = c.kindly(.pausedReason)
            consecutiveFailures = c.kindly(.consecutiveFailures)
            alertedStop = c.kindly(.alertedStop)
            lastCursor = c.kindly(.lastCursor)
            nextDueAt = c.kindly(.nextDueAt)
            updatedAt = c.kindly(.updatedAt)
        }
    }

    private enum ExtraKeys: String, CodingKey { case state, diff }

    init(
        id: String,
        spec: RuleSpec? = nil,
        projectPath: String = "",
        filePath: String? = nil,
        enabled: Bool = false,
        enabledHash: String? = nil,
        currentHash: String? = nil,
        pausedReason: String? = nil,
        consecutiveFailures: Int = 0,
        alertedStop: Bool = false,
        lastCursor: String? = nil,
        nextDueAt: String? = nil,
        fileChangedDiff: String? = nil,
        activeRun: RuleRun? = nil,
        heldSteps: [RuleStepRun] = [],
        hookURL: String? = nil,
        relaySupportsHooks: Bool? = nil,
        updatedAt: String? = nil
    ) {
        self.id = id
        self.spec = spec
        self.projectPath = projectPath
        self.filePath = (filePath?.isEmpty == false ? filePath : nil) ?? ".hypergravity/rules/\(id).toml"
        self.enabled = enabled
        self.enabledHash = enabledHash
        self.currentHash = currentHash
        self.pausedReason = pausedReason
        self.consecutiveFailures = max(0, consecutiveFailures)
        self.alertedStop = alertedStop
        self.lastCursor = lastCursor
        self.nextDueAt = nextDueAt
        self.fileChangedDiff = fileChangedDiff
        self.activeRun = activeRun
        self.heldSteps = heldSteps
        self.hookURL = hookURL
        self.relaySupportsHooks = relaySupportsHooks
        self.updatedAt = updatedAt
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        let extra = try decoder.container(keyedBy: ExtraKeys.self)
        let nested: NestedState? = extra.kindly(.state)
        let decodedSpec: RuleSpec? = c.kindly(.spec)
        let resolvedID = nonEmptyTrimmed(c.kindly(.id)) ?? nonEmptyTrimmed(decodedSpec?.id)
        guard let resolvedID else {
            throw DecodingError.dataCorruptedError(forKey: .id, in: c, debugDescription: "Missing rule ID.")
        }
        spec = decodedSpec
        id = resolvedID
        projectPath = c.kindly(.projectPath) ?? decodedSpec?.place.projectPath ?? ""
        let rawFile: String? = c.kindly(.filePath)
        filePath = nonEmptyTrimmed(rawFile) ?? ".hypergravity/rules/\(resolvedID).toml"
        enabled = c.kindly(.enabled) ?? nested?.enabled ?? false
        enabledHash = c.kindly(.enabledHash) ?? nested?.enabledHash
        currentHash = c.kindly(.currentHash) ?? nested?.currentHash
        pausedReason = c.kindly(.pausedReason) ?? nested?.pausedReason
        consecutiveFailures = max(0, c.kindly(.consecutiveFailures) ?? nested?.consecutiveFailures ?? 0)
        alertedStop = c.kindly(.alertedStop) ?? nested?.alertedStop ?? false
        lastCursor = c.kindly(.lastCursor) ?? nested?.lastCursor
        nextDueAt = c.kindly(.nextDueAt) ?? nested?.nextDueAt
        fileChangedDiff = c.kindly(.fileChangedDiff) ?? extra.kindly(.diff)
        activeRun = c.kindly(.activeRun)
        heldSteps = c.kindly(all: .heldSteps)
        hookURL = c.kindly(.hookURL)
        relaySupportsHooks = c.kindly(.relaySupportsHooks)
        updatedAt = c.kindly(.updatedAt) ?? nested?.updatedAt
    }

    var pausedReasonKind: RulePausedReason? {
        guard let trimmed = nonEmptyTrimmed(pausedReason) else { return nil }
        return RulePausedReason(rawValue: trimmed) ?? .unknown
    }

    var isFileChanged: Bool { pausedReasonKind == .fileChanged }
    var isDiskLow: Bool { pausedReasonKind == .diskLow }
    var isFailedThreeTimes: Bool { pausedReasonKind == .failedThreeTimes }
    var usesExternalAgent: Bool { spec?.who.isExternalAgent ?? false }

    var description: String { "RuleDetail(id: \(id), enabled: \(enabled))" }
    var debugDescription: String { description }
}

// MARK: - Preview, mutation, hook rotation, and requests

struct RulePreviewRequest: Encodable, Equatable, Sendable {
    var sentence: String
    var projectPath: String
    var zone: String

    enum CodingKeys: String, CodingKey {
        case sentence, zone
        case projectPath = "project_path"
    }

    init(sentence: String, projectPath: String, zone: String = TimeZone.current.identifier) {
        self.sentence = sentence
        self.projectPath = projectPath
        self.zone = zone
    }
}

struct RulePreviewResponse: Codable, Equatable, Sendable {
    var parts: RuleSpec?
    var lastThreeRuns: [String]
    var dstNote: String?
    var source: String
    var parseNote: String?

    enum CodingKeys: String, CodingKey {
        case parts, source
        case lastThreeRuns = "last_three_runs"
        case dstNote = "dst_note"
        case parseNote = "parse_note"
    }

    init(
        parts: RuleSpec? = nil,
        lastThreeRuns: [String] = [],
        dstNote: String? = nil,
        source: String = "parser",
        parseNote: String? = nil
    ) {
        self.parts = parts
        self.lastThreeRuns = lastThreeRuns
        self.dstNote = dstNote
        self.source = source
        self.parseNote = parseNote
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        parts = c.kindly(.parts)
        lastThreeRuns = c.kindly(all: .lastThreeRuns)
        dstNote = c.kindly(.dstNote)
        source = c.kindly(.source) ?? "parser"
        parseNote = c.kindly(.parseNote)
    }
}

struct RuleMutationResponse: Decodable, Equatable, Sendable, CustomStringConvertible, CustomDebugStringConvertible, CustomReflectable {
    var rule: RuleDetail
    var webhookSecret: String?
    var hookURL: String?

    enum CodingKeys: String, CodingKey {
        case rule
        case webhookSecret = "webhook_secret"
        case hookURL = "hook_url"
    }

    init(rule: RuleDetail, webhookSecret: String? = nil, hookURL: String? = nil) {
        self.rule = rule
        self.webhookSecret = webhookSecret
        self.hookURL = hookURL ?? rule.hookURL
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        let secret: String? = c.kindly(.webhookSecret)
        let url: String? = c.kindly(.hookURL)
        if let nested: RuleDetail = c.kindly(.rule) {
            rule = nested
            webhookSecret = secret
            hookURL = url ?? nested.hookURL
        } else {
            let flat = try RuleDetail(from: decoder)
            rule = flat
            webhookSecret = secret
            hookURL = url ?? flat.hookURL
        }
    }

    var description: String { "RuleMutationResponse(id: \(rule.id), hasSecret: \(webhookSecret != nil))" }
    var debugDescription: String { description }
    var customMirror: Mirror {
        Mirror(self, children: ["rule": rule, "hasSecret": webhookSecret != nil, "hookURL": hookURL as Any])
    }
}

struct RuleHookRotateResponse: Decodable, Equatable, Sendable, CustomStringConvertible, CustomDebugStringConvertible, CustomReflectable {
    var hookID: String?
    var hookURL: String?
    var webhookSecret: String?

    enum CodingKeys: String, CodingKey {
        case hookID = "hook_id"
        case hookURL = "hook_url"
        case webhookSecret = "webhook_secret"
    }

    init(hookID: String? = nil, hookURL: String? = nil, webhookSecret: String? = nil) {
        self.hookID = hookID
        self.hookURL = hookURL
        self.webhookSecret = webhookSecret
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        hookID = c.kindly(.hookID)
        hookURL = c.kindly(.hookURL)
        webhookSecret = c.kindly(.webhookSecret)
    }

    var description: String { "RuleHookRotateResponse(hookID: \(hookID ?? "nil"), hasSecret: \(webhookSecret != nil))" }
    var debugDescription: String { description }
    var customMirror: Mirror {
        Mirror(self, children: ["hookID": hookID as Any, "hookURL": hookURL as Any, "hasSecret": webhookSecret != nil])
    }
}

struct RulePauseAllRequest: Encodable, Equatable, Sendable {
    let paused: Bool
}

struct RuleCreateRequest: Encodable, Equatable, Sendable {
    let projectPath: String
    let spec: RuleSpec
    var confirm: Bool

    enum CodingKeys: String, CodingKey {
        case spec, confirm
        case projectPath = "project_path"
    }

    init(projectPath: String, spec: RuleSpec, confirm: Bool = true) {
        self.projectPath = projectPath
        self.spec = spec
        self.confirm = confirm
    }
}

struct RuleUpdateRequest: Encodable, Equatable, Sendable {
    let spec: RuleSpec
    var expectedHash: String?
    var confirm: Bool

    enum CodingKeys: String, CodingKey {
        case spec, confirm
        case expectedHash = "expected_hash"
    }

    init(spec: RuleSpec, expectedHash: String? = nil, confirm: Bool = true) {
        self.spec = spec
        self.expectedHash = expectedHash
        self.confirm = confirm
    }
}

struct RuleDeleteRequest: Encodable, Equatable, Sendable {
    var removeFile: Bool
    var confirm: Bool

    enum CodingKeys: String, CodingKey {
        case confirm
        case removeFile = "remove_file"
    }

    init(removeFile: Bool = false, confirm: Bool = true) {
        self.removeFile = removeFile
        self.confirm = confirm
    }
}

struct RuleEnableRequest: Encodable, Equatable, Sendable {
    let enabled: Bool
    var expectedHash: String?

    enum CodingKeys: String, CodingKey {
        case enabled
        case expectedHash = "expected_hash"
    }

    init(enabled: Bool, expectedHash: String? = nil) {
        self.enabled = enabled
        self.expectedHash = expectedHash
    }
}

struct RuleRunRequest: Encodable, Equatable, Sendable {
    var confirm: Bool
    init(confirm: Bool = true) { self.confirm = confirm }
}

struct RuleDecideRequest: Encodable, Equatable, Sendable {
    let decision: RuleDecision
    var payloadSHA256: String?

    enum CodingKeys: String, CodingKey {
        case decision
        case payloadSHA256 = "payload_sha256"
    }

    init(decision: RuleDecision, payloadSHA256: String? = nil) {
        self.decision = decision
        self.payloadSHA256 = payloadSHA256
    }
}

struct RuleSuggestionAcceptRequest: Encodable, Equatable, Sendable {
    var confirm: Bool
    var expectedHash: String?
    var sentence: String?
    var enable: Bool

    enum CodingKeys: String, CodingKey {
        case confirm, sentence, enable
        case expectedHash = "expected_hash"
    }

    func encode(to encoder: Encoder) throws {
        var c = encoder.container(keyedBy: CodingKeys.self)
        try c.encode(confirm, forKey: .confirm)
        // A missing file is bound to an explicit null hash.
        try c.encode(expectedHash, forKey: .expectedHash)
        try c.encodeIfPresent(sentence, forKey: .sentence)
        try c.encode(enable, forKey: .enable)
    }

    init(confirm: Bool = true, expectedHash: String? = nil, sentence: String? = nil, enable: Bool = false) {
        self.confirm = confirm
        self.expectedHash = expectedHash
        self.sentence = sentence
        self.enable = enable
    }
}
