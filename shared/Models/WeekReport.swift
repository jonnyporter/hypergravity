import Foundation

// MARK: - Limits and helpers

private func nonEmptyTrimmed(_ raw: String?) -> String? {
    guard let trimmed = raw?.trimmingCharacters(in: .whitespacesAndNewlines), !trimmed.isEmpty else {
        return nil
    }
    return trimmed
}

private func finiteNonNegative(_ raw: Double?) -> Double? {
    guard let raw, raw.isFinite, raw >= 0 else { return nil }
    return raw
}

enum WeekLimits {
    static let defaultDays = 7
    static let visibleRowCap = 20
}

enum WeekMetric: String, Codable, CaseIterable, Equatable, Hashable, Sendable {
    case inMain = "in_main"
    case waiting
    case caughtByChecks = "caught_by_checks"
    case reworkByAgent = "rework_by_agent"
    case spent
}

// MARK: - Weekly report models

struct WeekInMain: Codable, Equatable, Sendable {
    var sessions: Int
    var linesVerified: Int
    var branch: String
    var sessionIDs: [String]

    enum CodingKeys: String, CodingKey {
        case sessions, branch
        case linesVerified = "lines_verified"
        case sessionIDs = "session_ids"
    }

    init(sessions: Int = 0, linesVerified: Int = 0, branch: String = "main", sessionIDs: [String] = []) {
        self.sessions = max(0, sessions)
        self.linesVerified = max(0, linesVerified)
        self.branch = nonEmptyTrimmed(branch) ?? "main"
        self.sessionIDs = sessionIDs
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        self.init(
            sessions: c.kindly(.sessions) ?? 0,
            linesVerified: c.kindly(.linesVerified) ?? 0,
            branch: c.kindly(.branch) ?? "main",
            sessionIDs: c.kindly(all: .sessionIDs)
        )
    }

    var line: String {
        Copy.Week.inMainLine(sessions: sessions, lines: linesVerified, branch: branch)
    }
}

struct WeekWaitInsight: Codable, Equatable, Sendable {
    var command: String?
    var project: String?
    var projectPath: String?
    var seconds: Double
    var count: Int
    var sessionIDs: [String]

    enum CodingKeys: String, CodingKey {
        case command, project, seconds, count
        case projectPath = "project_path"
        case sessionIDs = "session_ids"
    }

    init(
        command: String? = nil,
        project: String? = nil,
        projectPath: String? = nil,
        seconds: Double = 0,
        count: Int = 0,
        sessionIDs: [String] = []
    ) {
        self.command = nonEmptyTrimmed(command)
        self.project = nonEmptyTrimmed(project)
        self.projectPath = nonEmptyTrimmed(projectPath)
        self.seconds = finiteNonNegative(seconds) ?? 0
        self.count = max(0, count)
        self.sessionIDs = sessionIDs
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        self.init(
            command: c.kindly(.command),
            project: c.kindly(.project),
            projectPath: c.kindly(.projectPath),
            seconds: c.kindly(.seconds) ?? 0,
            count: c.kindly(.count) ?? 0,
            sessionIDs: c.kindly(all: .sessionIDs)
        )
    }

    var canAlwaysAllow: Bool { command != nil && projectPath != nil }

    var line: String? {
        guard seconds > 0 || command != nil else { return nil }
        let displayProject = project ?? projectPath.map(PathWords.name)
        return Copy.Week.waitForYou(
            duration: NightFormatting.duration(seconds: seconds),
            command: command,
            project: displayProject
        )
    }
}

private struct WeekHelperBlocker: Decodable {
    let command: String?
    let project: String?
    let project_name: String?
    let wait_seconds: Double?
    let can_always_allow: Bool?

    var insight: WeekWaitInsight {
        WeekWaitInsight(command: command, project: project_name,
                        projectPath: can_always_allow == true ? project : nil, seconds: wait_seconds ?? 0)
    }
}

struct WeekWaiting: Codable, Equatable, Sendable {
    var sessionsWaitedSeconds: Double
    var userWaitedSeconds: Double
    var userMedianWaitSeconds: Double?
    var topInsight: WeekWaitInsight?
    var sessionIDs: [String]

    enum CodingKeys: String, CodingKey {
        case sessionsWaitedSeconds = "sessions_waited_seconds"
        case userWaitedSeconds = "user_waited_seconds"
        case userMedianWaitSeconds = "user_median_wait_seconds"
        case topInsight = "top_insight"
        case sessionIDs = "session_ids"
    }

    init(
        sessionsWaitedSeconds: Double = 0,
        userWaitedSeconds: Double = 0,
        userMedianWaitSeconds: Double? = nil,
        topInsight: WeekWaitInsight? = nil,
        sessionIDs: [String] = []
    ) {
        self.sessionsWaitedSeconds = finiteNonNegative(sessionsWaitedSeconds) ?? 0
        self.userWaitedSeconds = finiteNonNegative(userWaitedSeconds) ?? 0
        self.userMedianWaitSeconds = finiteNonNegative(userMedianWaitSeconds)
        self.topInsight = topInsight
        self.sessionIDs = sessionIDs
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        enum Fields: String, CodingKey {
            case for_you_seconds, for_agents_seconds, for_agents_median_seconds, top_blocker
        }
        let fields = try decoder.container(keyedBy: Fields.self)
        let blocker: WeekHelperBlocker? = fields.kindly(.top_blocker)
        self.init(
            sessionsWaitedSeconds: c.kindly(.sessionsWaitedSeconds) ?? fields.kindly(.for_you_seconds) ?? 0,
            userWaitedSeconds: c.kindly(.userWaitedSeconds) ?? fields.kindly(.for_agents_seconds) ?? 0,
            userMedianWaitSeconds: c.kindly(.userMedianWaitSeconds) ?? fields.kindly(.for_agents_median_seconds),
            topInsight: c.kindly(.topInsight) ?? blocker?.insight,
            sessionIDs: c.kindly(all: .sessionIDs)
        )
    }

    var topBlockerLine: String? {
        if let insightLine = topInsight?.line { return insightLine }
        guard sessionsWaitedSeconds > 0 else { return nil }
        return Copy.Week.waitForYou(
            duration: NightFormatting.duration(seconds: sessionsWaitedSeconds),
            command: nil,
            project: nil
        )
    }

    var userWaitLine: String? {
        guard userWaitedSeconds > 0 else { return nil }
        let median = userMedianWaitSeconds.map { NightFormatting.duration(seconds: $0) }
        return Copy.Week.youWaited(
            duration: NightFormatting.duration(seconds: userWaitedSeconds),
            median: median
        )
    }
}

struct WeekCaughtItem: Codable, Equatable, Hashable, Identifiable, Sendable {
    var checkName: String
    var failures: Int
    var sessions: Int
    var removedTestsStopped: Int
    var sessionIDs: [String]

    var id: String { checkName }

    enum CodingKeys: String, CodingKey {
        case failures, sessions
        case checkName = "check_name"
        case removedTestsStopped = "removed_tests_stopped"
        case sessionIDs = "session_ids"
    }

    init(
        checkName: String = "",
        failures: Int = 0,
        sessions: Int = 0,
        removedTestsStopped: Int = 0,
        sessionIDs: [String] = []
    ) {
        self.checkName = checkName
        self.failures = max(0, failures)
        self.sessions = max(0, sessions)
        self.removedTestsStopped = max(0, removedTestsStopped)
        self.sessionIDs = sessionIDs
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        self.init(
            checkName: c.kindly(.checkName) ?? "",
            failures: c.kindly(.failures) ?? 0,
            sessions: c.kindly(.sessions) ?? 0,
            removedTestsStopped: c.kindly(.removedTestsStopped) ?? 0,
            sessionIDs: c.kindly(all: .sessionIDs)
        )
    }

    var line: String {
        Copy.Week.caughtLine(
            check: checkName,
            failures: failures,
            sessions: sessions,
            removedTests: removedTestsStopped
        )
    }
}

struct WeekReworkItem: Codable, Equatable, Hashable, Identifiable, Sendable {
    let agentID: String
    var agentName: String
    var inMain: Int
    var followUpFixes: Int
    var undone: Int
    var sessionIDs: [String]

    var id: String { agentID }

    enum CodingKeys: String, CodingKey {
        case undone
        case agentID = "agent_id"
        case agentName = "agent_name"
        case inMain = "in_main"
        case followUpFixes = "follow_up_fixes"
        case sessionIDs = "session_ids"
    }

    init(
        agentID: String,
        agentName: String? = nil,
        inMain: Int = 0,
        followUpFixes: Int = 0,
        undone: Int = 0,
        sessionIDs: [String] = []
    ) {
        let cleanID = nonEmptyTrimmed(agentID) ?? agentID
        self.agentID = cleanID
        self.agentName = nonEmptyTrimmed(agentName) ?? (cleanID == Worker.local ? "This computer" : cleanID)
        self.inMain = max(0, inMain)
        self.followUpFixes = max(0, followUpFixes)
        self.undone = max(0, undone)
        self.sessionIDs = sessionIDs
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        guard let rawID = nonEmptyTrimmed(c.kindly(.agentID)) else {
            throw DecodingError.dataCorruptedError(forKey: .agentID, in: c, debugDescription: "Missing agent_id.")
        }
        enum Fields: String, CodingKey { case needed_fixes }
        let helper = try decoder.container(keyedBy: Fields.self)
        self.init(
            agentID: rawID,
            agentName: c.kindly(.agentName),
            inMain: c.kindly(.inMain) ?? 0,
            followUpFixes: c.kindly(.followUpFixes) ?? helper.kindly(.needed_fixes) ?? 0,
            undone: c.kindly(.undone) ?? 0,
            sessionIDs: c.kindly(all: .sessionIDs)
        )
    }

    var line: String {
        Copy.Week.reworkLine(
            agent: agentName,
            inMain: inMain,
            followUps: followUpFixes,
            undone: undone
        )
    }
}

struct WeekSpentItem: Codable, Equatable, Hashable, Identifiable, Sendable {
    let agentID: String
    var agentName: String
    var tokensIn: Int
    var tokensCached: Int
    var estimatedUSD: Double?
    var isLocal: Bool
    var sessionIDs: [String]

    var id: String { agentID }

    enum CodingKeys: String, CodingKey {
        case agentID = "agent_id"
        case agentName = "agent_name"
        case tokensIn = "tokens_in"
        case tokensCached = "tokens_cached"
        case estimatedUSD = "estimated_usd"
        case isLocal = "is_local"
        case sessionIDs = "session_ids"
    }

    init(
        agentID: String,
        agentName: String? = nil,
        tokensIn: Int = 0,
        tokensCached: Int = 0,
        estimatedUSD: Double? = nil,
        isLocal: Bool? = nil,
        sessionIDs: [String] = []
    ) {
        let cleanID = nonEmptyTrimmed(agentID) ?? agentID
        self.agentID = cleanID
        let local = isLocal ?? (cleanID == Worker.local)
        self.isLocal = local
        self.agentName = nonEmptyTrimmed(agentName) ?? (local ? "This computer" : cleanID)
        self.tokensIn = max(0, tokensIn)
        self.tokensCached = max(0, tokensCached)
        self.estimatedUSD = finiteNonNegative(estimatedUSD)
        self.sessionIDs = sessionIDs
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        guard let rawID = nonEmptyTrimmed(c.kindly(.agentID)) else {
            throw DecodingError.dataCorruptedError(forKey: .agentID, in: c, debugDescription: "Missing agent_id.")
        }
        self.init(
            agentID: rawID,
            agentName: c.kindly(.agentName),
            tokensIn: c.kindly(.tokensIn) ?? 0,
            tokensCached: c.kindly(.tokensCached) ?? 0,
            estimatedUSD: c.kindly(.estimatedUSD),
            isLocal: c.kindly(.isLocal),
            sessionIDs: c.kindly(all: .sessionIDs)
        )
    }

    var cacheSharePercent: Int? {
        guard tokensIn > 0, tokensCached > 0 else { return nil }
        if tokensCached >= tokensIn { return 100 }
        let percent = (Double(tokensCached) / Double(tokensIn) * 100.0).rounded()
        return Int(min(max(percent, 0.0), 100.0))
    }

    var line: String {
        let read = WorkerFormatting.tokenCount(tokensIn)
        if isLocal {
            return Copy.Week.localSpentLine(agent: agentName, read: read)
        }
        return Copy.Week.spentLine(
            agent: agentName,
            read: read,
            cachePercent: cacheSharePercent,
            usd: estimatedUSD.map(WorkerFormatting.usd)
        )
    }
}

struct WeekReportResponse: Codable, Equatable, Sendable {
    var days: Int
    var projectPath: String?
    var since: String?
    var until: String?
    var inMain: WeekInMain
    var waiting: WeekWaiting
    var guardLines: [String] = []
    var caughtByChecks: [WeekCaughtItem]
    var reworkByAgent: [WeekReworkItem]
    var spent: [WeekSpentItem]

    enum CodingKeys: String, CodingKey {
        case days, since, until, waiting, spent
        case projectPath = "project_path"
        case inMain = "in_main"
        case guardLines = "guard_lines"
        case caughtByChecks = "caught_by_checks"
        case reworkByAgent = "rework_by_agent"
    }

    init(
        days: Int = WeekLimits.defaultDays,
        projectPath: String? = nil,
        since: String? = nil,
        until: String? = nil,
        inMain: WeekInMain = WeekInMain(),
        waiting: WeekWaiting = WeekWaiting(),
        caughtByChecks: [WeekCaughtItem] = [],
        reworkByAgent: [WeekReworkItem] = [],
        spent: [WeekSpentItem] = []
    ) {
        self.days = max(1, days)
        self.projectPath = nonEmptyTrimmed(projectPath)
        self.since = nonEmptyTrimmed(since)
        self.until = nonEmptyTrimmed(until)
        self.inMain = inMain
        self.waiting = waiting
        self.caughtByChecks = caughtByChecks
        self.reworkByAgent = reworkByAgent
        self.spent = spent
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        self.init(
            days: c.kindly(.days) ?? WeekLimits.defaultDays,
            projectPath: c.kindly(.projectPath),
            since: c.kindly(.since),
            until: c.kindly(.until),
            inMain: c.kindly(.inMain) ?? WeekInMain(),
            waiting: c.kindly(.waiting) ?? WeekWaiting(),
            caughtByChecks: c.kindly(all: .caughtByChecks),
            reworkByAgent: c.kindly(all: .reworkByAgent),
            spent: c.kindly(all: .spent)
        )
        // Current helpers group the rows by section. Earlier replies used flat arrays.
        enum Fields: String, CodingKey { case caught, rework, spend, checks, agents, guards, project }
        struct Finding: Decodable { let line: String }
        let sections = try decoder.container(keyedBy: Fields.self)
        projectPath = projectPath ?? sections.kindly(.project)
        guardLines = c.kindly(all: .guardLines)
        if let caught = try? sections.nestedContainer(keyedBy: Fields.self, forKey: .caught) {
            caughtByChecks = caught.kindly(all: .checks)
            let findings: [Finding] = caught.kindly(all: .guards)
            guardLines = findings.map(\.line)
        }
        if let rework = try? sections.nestedContainer(keyedBy: Fields.self, forKey: .rework) {
            reworkByAgent = rework.kindly(all: .agents)
        }
        if let spend = try? sections.nestedContainer(keyedBy: Fields.self, forKey: .spend) {
            spent = spend.kindly(all: .agents)
        }
    }

    var isEmpty: Bool {
        inMain.sessions == 0
            && waiting.sessionsWaitedSeconds == 0
            && waiting.userWaitedSeconds == 0
            && caughtByChecks.isEmpty && guardLines.isEmpty
            && reworkByAgent.isEmpty
            && spent.isEmpty
    }
}

// MARK: - Drill-down items

struct WeekDrilldownItem: Codable, Equatable, Hashable, Identifiable, Sendable {
    var sessionID: String?
    var title: String
    var project: String?
    var agentID: String?
    var detail: String?
    var at: String?
    var deleted: Bool

    var id: String {
        if let sessionID, !sessionID.isEmpty { return sessionID }
        return "\(agentID ?? ""):\(at ?? ""):\(title):\(detail ?? "")"
    }

    enum CodingKeys: String, CodingKey {
        case title, project, detail, at, deleted
        case sessionID = "session_id"
        case agentID = "agent_id"
    }

    init(
        sessionID: String? = nil,
        title: String? = nil,
        project: String? = nil,
        agentID: String? = nil,
        detail: String? = nil,
        at: String? = nil,
        deleted: Bool = false
    ) {
        self.sessionID = nonEmptyTrimmed(sessionID)
        self.deleted = deleted
        self.title = (deleted ? nil : nonEmptyTrimmed(title)) ?? Copy.Workers.deletedSession
        self.project = nonEmptyTrimmed(project)
        self.agentID = nonEmptyTrimmed(agentID)
        self.detail = nonEmptyTrimmed(detail)
        self.at = nonEmptyTrimmed(at)
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        self.init(
            sessionID: c.kindly(.sessionID),
            title: c.kindly(.title),
            project: c.kindly(.project),
            agentID: c.kindly(.agentID),
            detail: c.kindly(.detail),
            at: c.kindly(.at),
            deleted: c.kindly(.deleted) ?? false
        )
    }
}

struct WeekItemsResponse: Codable, Equatable, Sendable {
    var metric: String
    var path: String?
    var items: [WeekDrilldownItem]
    var total: Int
    var hasMore: Bool

    enum CodingKeys: String, CodingKey {
        case metric, path, items, total
        case hasMore = "has_more"
    }

    private enum LegacyKeys: String, CodingKey {
        case sessions
    }

    init(
        metric: String = "",
        path: String? = nil,
        items: [WeekDrilldownItem] = [],
        total: Int? = nil,
        hasMore: Bool? = nil
    ) {
        self.metric = metric
        self.path = nonEmptyTrimmed(path)
        self.items = items
        let resolvedTotal = max(items.count, total ?? items.count)
        self.total = resolvedTotal
        self.hasMore = hasMore ?? (items.count < resolvedTotal)
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        let legacy = try decoder.container(keyedBy: LegacyKeys.self)
        let decodedItems: [WeekDrilldownItem] = c.kindly(all: .items)
        let resolvedItems = decodedItems.isEmpty ? legacy.kindly(all: .sessions) : decodedItems
        self.init(
            metric: c.kindly(.metric) ?? "",
            path: c.kindly(.path),
            items: resolvedItems,
            total: c.kindly(.total),
            hasMore: c.kindly(.hasMore)
        )
    }
}

// MARK: - View-free Week state (200-row folding)

struct WeekSummaryState: Equatable, Sendable {
    struct Slice<Item: Equatable & Sendable>: Equatable, Sendable {
        let items: [Item]
        let total: Int
        let hiddenCount: Int
        let showsToggle: Bool
        let toggleTitle: String?
    }

    enum ContentState: Equatable, Sendable {
        case loading, unreachable, empty, content
    }

    let isSupported: Bool
    let isReachable: Bool
    let isLoading: Bool
    let cachedDimmed: Bool
    let contentState: ContentState
    let days: Int
    let projectPath: String?
    let inMain: WeekInMain
    let waiting: WeekWaiting
    let caughtSlice: Slice<WeekCaughtItem>
    let reworkSlice: Slice<WeekReworkItem>
    let spentSlice: Slice<WeekSpentItem>
    let drilldownSlice: Slice<WeekDrilldownItem>
    let suggestions: [RuleSuggestion]
    let topProblem: String?
    let showsFilledButton: Bool
    let stacksControls: Bool

    static func slice<Item: Equatable & Sendable>(
        _ items: [Item],
        isExpanded: Bool,
        cap: Int = WeekLimits.visibleRowCap
    ) -> Slice<Item> {
        let total = items.count
        guard total > cap else {
            return Slice(items: items, total: total, hiddenCount: 0, showsToggle: false, toggleTitle: nil)
        }
        if isExpanded {
            return Slice(items: items, total: total, hiddenCount: 0, showsToggle: true, toggleTitle: Copy.Week.showFewer)
        }
        return Slice(
            items: Array(items.prefix(cap)),
            total: total,
            hiddenCount: total - cap,
            showsToggle: true,
            toggleTitle: Copy.Week.showAll(total)
        )
    }

    static func make(
        report: WeekReportResponse,
        drilldown: [WeekDrilldownItem] = [],
        suggestions: [RuleSuggestion] = [],
        hasLoaded: Bool = true,
        isSupported: Bool = true,
        isReachable: Bool = true,
        problem: String? = nil,
        isAccessibilitySize: Bool = false,
        caughtExpanded: Bool = false,
        reworkExpanded: Bool = false,
        spentExpanded: Bool = false,
        drilldownExpanded: Bool = false
    ) -> WeekSummaryState {
        let hasCached = !report.isEmpty || !drilldown.isEmpty
        let isLoading = isSupported && isReachable && !hasLoaded
        let contentState: ContentState
        if !isReachable && !hasCached {
            contentState = .unreachable
        } else if isLoading && !hasCached {
            contentState = .loading
        } else if report.isEmpty {
            contentState = .empty
        } else {
            contentState = .content
        }
        let topProblem = isSupported ? nonEmptyTrimmed(problem) : Copy.Week.olderHelper
        return WeekSummaryState(
            isSupported: isSupported,
            isReachable: isReachable,
            isLoading: isLoading,
            cachedDimmed: !isReachable && hasCached,
            contentState: contentState,
            days: report.days,
            projectPath: report.projectPath,
            inMain: report.inMain,
            waiting: report.waiting,
            caughtSlice: slice(report.caughtByChecks, isExpanded: caughtExpanded),
            reworkSlice: slice(report.reworkByAgent, isExpanded: reworkExpanded),
            spentSlice: slice(report.spent, isExpanded: spentExpanded),
            drilldownSlice: slice(drilldown, isExpanded: drilldownExpanded),
            suggestions: suggestions,
            topProblem: topProblem,
            showsFilledButton: false,
            stacksControls: isAccessibilitySize
        )
    }
}

struct WeekLink: Equatable, Sendable {
    let line: String
    let metric: String
}

extension WeekReportResponse {
    func links(for section: WeekMetric) -> [WeekLink] {
        switch section {
        case .inMain:
            return [WeekLink(line: inMain.line, metric: "in_main")]
        case .waiting:
            return [
                waiting.topBlockerLine.map { WeekLink(line: $0, metric: "waiting_you") },
                waiting.userWaitLine.map { WeekLink(line: $0, metric: "waiting_agents") }
            ].compactMap { $0 }
        case .caughtByChecks:
            return caughtByChecks.map { WeekLink(line: $0.line, metric: "check:" + $0.checkName) }
                + guardLines.map { WeekLink(line: $0, metric: "guard") }
        case .reworkByAgent:
            return reworkByAgent.map { WeekLink(line: $0.line, metric: "rework:" + $0.agentID) }
        case .spent:
            return spent.map { WeekLink(line: $0.line, metric: "spend:" + $0.agentID) }
        }
    }
}
