import Foundation

// MARK: - Formatting helpers

enum WorkerFormatting {
    /// "1.2M", "680K", or "420"
    static func tokenCount(_ count: Int) -> String {
        let value = max(0, count)
        if value < 1_000 { return CountWords.number(value) }
        if value < 1_000_000 {
            let thousands = Int((Double(value) / 1_000.0).rounded())
            if thousands >= 1_000 { return "1M" }
            return "\(thousands)K"
        }
        let millions = Double(value) / 1_000_000.0
        let text = millions.formatted(.number.precision(.fractionLength(0...1)).locale(AppLanguage.locale))
        return "\(text)M"
    }

    /// "$0", "$0.42", "$14.20"
    static func usd(_ value: Double) -> String {
        let clamped = max(0, value)
        if clamped == 0 { return "$0" }
        return String(format: "$%.2f", locale: AppLanguage.locale, clamped)
    }

    /// "at 4:00 PM" today, "on Monday" within a week, or "on Jan 4" later. `nil` if in the past.
    static func resetTime(_ timestamp: Double, now: Date = .now, calendar: Calendar = .current) -> String? {
        let date = Date(timeIntervalSince1970: timestamp)
        guard date > now else { return nil }
        if calendar.isDate(date, inSameDayAs: now) {
            return Copy.Screen.labelAt(date.formatted(Date.FormatStyle(date: .omitted, time: .shortened).locale(AppLanguage.locale)))
        }
        let days = calendar.dateComponents([.day], from: calendar.startOfDay(for: now), to: calendar.startOfDay(for: date)).day ?? 8
        if days < 7 {
            return Copy.Screen.labelOn3(date.formatted(.dateTime.weekday(.wide).locale(AppLanguage.locale)))
        }
        return Copy.Screen.labelOn3(date.formatted(.dateTime.month(.abbreviated).day().locale(AppLanguage.locale)))
    }
}

// MARK: - One small table with the limits of every plan

/// How much of each signed-in plan is used and when it starts over. It never claims what it doesn't know.
struct PlanLimits: Equatable, Sendable {
    /// Numbers older than this say from when they are.
    static let freshFor: Double = 15 * 60
    /// Agents that always come with a plan, even before they have named a number.
    static let planAgents: Set<String> = ["claude", "codex", "antigravity"]

    enum Amount: Equatable, Sendable {
        case used(Int)
        case usedUp
        /// Its time to start over has passed and there is no newer number.
        case startedOver
        case noNumbers
    }

    struct Span: Equatable, Sendable {
        /// "Week", "5 hours", or whatever the agent calls it.
        var name: String
        var amount: Amount
        var resetsAt: Double? = nil

        var isWeek: Bool { name == "Week" }

        /// "seven day opus" reads as "Week, Opus".
        var title: String {
            let words = name.split(separator: " ")
            guard words.count > 2, words[0] == "seven", words[1] == "day" else { return isWeek ? Copy.Limits.week : name }
            return Copy.Limits.weekOf(words.dropFirst(2).map { $0.capitalized }.joined(separator: " "))
        }

        /// The longer, the higher.
        fileprivate var rank: Int {
            let lower = name.lowercased()
            if isWeek { return 6 }
            if lower.contains("month") { return 5 }
            if lower.hasPrefix("seven day") || lower.contains("week") { return 4 }
            if lower.contains("day") { return 3 }
            if lower.contains("hour") { return 2 }
            if lower.contains("minute") { return 1 }
            return 0
        }
    }

    struct Row: Equatable, Sendable, Identifiable {
        var id: String
        var name: String
        /// The number that stands in the column.
        var main: Span
        /// The other spans of the same plan.
        var others: [Span] = []
        /// When the numbers were read, if that is long ago.
        var asOf: Double? = nil
        /// At this pace the plan runs out here, before it starts over.
        var lastsUntil: Double? = nil
    }

    var rows: [Row]
    /// Usage follows the account names and order above. Keep history even without a live plan.
    let usage: [WorkerEntry]

    var isEmpty: Bool { rows.isEmpty }

    init(agents: [AgentInfo], workers: [WorkerEntry] = [], now: Date = .now) {
        let time = now.timeIntervalSince1970
        var byID = Dictionary(workers.map { ($0.id, $0) }, uniquingKeysWith: { first, _ in first })
        rows = agents.compactMap { agent in
            guard agent.kind == .builtin || agent.kind == .account,
                  agent.id != Worker.local, agent.id != Worker.phone, agent.placeID == nil || agent.placeID == PlaceInfo.localID else { return nil }
            let entry = byID[agent.id]
            let usage = agent.usage.isEmpty ? entry?.usage ?? [] : agent.usage
            // While one that was ready is looked at again, its row stays.
            guard agent.state == .ready || (agent.state == .checking && !usage.isEmpty) else { return nil }
            let outlook = entry?.outlook
            let hasPlan = !usage.isEmpty || agent.plan != nil || outlook != nil
                || Self.planAgents.contains(agent.parentID ?? agent.id)
            guard hasPlan else { return nil }

            var spans = usage.map { Self.span($0, now: time) }
            let stopped = outlook?.usedUpUntil.flatMap { $0 > time ? $0 : nil }
            if spans.isEmpty {
                if let stopped {
                    spans = [Span(name: "Week", amount: .usedUp, resetsAt: stopped)]
                } else if (outlook?.seenAt ?? 0) > 0 {
                    // Numbers were read once, and the helper drops those whose time has passed.
                    spans = [Span(name: "Week", amount: .startedOver)]
                } else {
                    spans = [Span(name: "Week", amount: .noNumbers)]
                }
            }
            var best = 0
            for index in spans.indices where spans[index].rank > spans[best].rank { best = index }
            let main = spans.remove(at: best)
            var row = Row(id: agent.id, name: agent.displayName, main: main, others: spans)
            let counts = ([main] + spans).contains {
                switch $0.amount {
                case .used, .usedUp: return true
                case .startedOver, .noNumbers: return false
                }
            }
            if counts, let seen = outlook?.seenAt, seen > 0, time - seen > Self.freshFor { row.asOf = seen }
            if stopped == nil, main.amount != .usedUp, let out = outlook?.runsOutAt, out > time,
               let ends = outlook?.resetsAt, out < ends {
                row.lastsUntil = out
            }
            return row
        }
        let planned = rows.compactMap { row -> WorkerEntry? in
            guard var entry = byID.removeValue(forKey: row.id) else { return nil }
            entry.name = row.name
            return entry
        }
        usage = planned + workers.compactMap { byID.removeValue(forKey: $0.id) }
    }

    private static func span(_ usage: AgentInfo.Usage, now: Double) -> Span {
        if let ends = usage.resetsAt, ends <= now { return Span(name: usage.name, amount: .startedOver) }
        // Only a full one says "Used up", so 99.6 percent stays 99.
        let amount: Amount = usage.used >= 1 ? .usedUp : .used(min(99, max(0, Int((usage.used * 100).rounded()))))
        return Span(name: usage.name, amount: amount, resetsAt: usage.resetsAt)
    }

    // MARK: Words

    enum MomentForm {
        /// Alone in its column: "Today, 4:00 PM".
        case column
        /// After "resets" or "until": "today at 4:00 PM".
        case sentence
        /// After "Numbers from": "today, 4:00 PM".
        case since
    }

    /// "Today, 4:00 PM", "Tomorrow, 4:00 AM", or "Tue, Dec 29, 4:00 AM", with the clock the person chose.
    static func moment(_ timestamp: Double, now: Date = .now, calendar: Calendar = .current, locale: Locale? = nil, form: MomentForm = .column) -> String {
        let date = Date(timeIntervalSince1970: timestamp)
        var parts = Locale.Components(locale: locale ?? AppLanguage.locale)
        if locale == nil { parts.hourCycle = Locale.current.hourCycle }
        let style = Date.FormatStyle(locale: Locale(components: parts), calendar: calendar, timeZone: calendar.timeZone)
        let clock = date.formatted(style.hour().minute())
        if calendar.isDate(date, inSameDayAs: now) {
            switch form {
            case .column: return Copy.Limits.today(clock)
            case .sentence: return Copy.Limits.todayAt(clock)
            case .since: return Copy.Limits.todaySince(clock)
            }
        }
        if let next = calendar.date(byAdding: .day, value: 1, to: now), calendar.isDate(date, inSameDayAs: next) {
            return form == .column ? Copy.Limits.tomorrow(clock) : Copy.Limits.tomorrowAt(clock)
        }
        return date.formatted(style.weekday(.abbreviated).month(.abbreviated).day()) + ", " + clock
    }

    /// What stands in the column. A span that is not the week says its name.
    static func column(_ span: Span) -> String {
        let value: String
        switch span.amount {
        case let .used(percent): value = Copy.Limits.percent(percent)
        case .usedUp: value = Copy.Limits.usedUp
        case .startedOver: value = Copy.Limits.startedOver
        case .noNumbers: value = Copy.Limits.noNumbers
        }
        return span.isWeek || span.amount == .noNumbers ? value : Copy.Limits.named(span.title, value)
    }

    /// "5 hours: 12% used, resets Today, 4:00 PM"
    static func line(_ span: Span, now: Date = .now, calendar: Calendar = .current, locale: Locale? = nil) -> String {
        let value: String
        switch span.amount {
        case let .used(percent): value = Copy.Limits.used(percent)
        case .usedUp: value = Copy.Limits.usedUpInLine
        case .startedOver: value = Copy.Limits.startedOverUnchecked
        case .noNumbers: value = Copy.Limits.noNumbers
        }
        let line = Copy.Limits.named(span.title, value)
        guard let resets = span.resetsAt else { return line }
        return Copy.Limits.resetsAfter(line, moment(resets, now: now, calendar: calendar, locale: locale, form: .sentence))
    }

    /// The quiet lines under a row.
    static func notes(_ row: Row, now: Date = .now, calendar: Calendar = .current, locale: Locale? = nil) -> [String] {
        var lines: [String] = []
        if row.main.amount == .startedOver { lines.append(Copy.Limits.notCheckedYet) }
        lines += row.others.map { line($0, now: now, calendar: calendar, locale: locale) }
        if let out = row.lastsUntil { lines.append(Copy.Limits.lastsUntil(moment(out, now: now, calendar: calendar, locale: locale, form: .sentence))) }
        if let seen = row.asOf { lines.append(Copy.Limits.asOf(moment(seen, now: now, calendar: calendar, locale: locale, form: .since))) }
        return lines
    }
}

// MARK: - Pacing (matches server Pacer.Outlook and Pacer.Advice)

/// Pacing outlook for a subscription plan, matching `Pacer.Outlook`.
struct WorkerOutlook: Codable, Equatable, Sendable {
    static let defaultSlack = 0.1
    static let earlyShare = 1.0 / 7.0

    var left: Double
    var resetsAt: Double?
    var toCome: Double
    var usedUpUntil: Double?
    var runsOutAt: Double?
    var seenAt: Double

    enum CodingKeys: String, CodingKey {
        case left
        case resetsAt = "resets_at"
        case toCome = "to_come"
        case usedUpUntil = "used_up_until"
        case runsOutAt = "runs_out_at"
        case seenAt = "seen_at"
    }

    init(
        left: Double = 1.0,
        resetsAt: Double? = nil,
        toCome: Double = 1.0,
        usedUpUntil: Double? = nil,
        runsOutAt: Double? = nil,
        seenAt: Double = 0
    ) {
        self.left = min(max(left, 0.0), 1.0)
        self.resetsAt = resetsAt
        self.toCome = min(max(toCome, 0.0), 1.0)
        self.usedUpUntil = usedUpUntil
        self.runsOutAt = runsOutAt
        self.seenAt = seenAt
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        left = min(max(c.kindly(.left) ?? 1.0, 0.0), 1.0)
        resetsAt = c.kindly(.resetsAt)
        toCome = min(max(c.kindly(.toCome) ?? 1.0, 0.0), 1.0)
        usedUpUntil = c.kindly(.usedUpUntil)
        runsOutAt = c.kindly(.runsOutAt)
        seenAt = c.kindly(.seenAt) ?? 0
    }

    var percentLeft: Int { Int((left * 100.0).rounded()) }

    func isUsedUp(now: Date = .now) -> Bool {
        guard let usedUpUntil else { return false }
        return usedUpUntil > now.timeIntervalSince1970
    }

    func isBehindPace(slack: Double = defaultSlack) -> Bool {
        left - toCome < -slack
    }

    func paceLine(now: Date = .now, slack: Double = defaultSlack) -> String {
        if isUsedUp(now: now) { return Copy.Workers.aheadOfPace }
        if isBehindPace(slack: slack) { return Copy.Workers.aheadOfPace }
        if left < toCome || (toCome < 1.0 - Self.earlyShare && runsOutAt != nil) {
            return Copy.Workers.paceTight
        }
        return Copy.Workers.roomForLongWork
    }
}

/// Task-level routing advice, matching `Pacer.Advice`.
struct WorkerAdvice: Codable, Equatable, Sendable {
    enum Reason: String, Codable, Sendable {
        case chosen
        case plenty
        case hard
        case saving
        case failed
        case usedUp = "used up"
        case nothing
        case unknown
    }

    var worker: String?
    var others: [String]
    var because: String
    var plan: String?
    var outlook: WorkerOutlook?
    var until: Double?
    var line: String?

    var reason: Reason? { Reason(rawValue: because) }

    init(
        worker: String? = nil,
        others: [String] = [],
        because: String = Reason.unknown.rawValue,
        plan: String? = nil,
        outlook: WorkerOutlook? = nil,
        until: Double? = nil,
        line: String? = nil
    ) {
        self.worker = worker
        self.others = others
        self.because = because
        self.plan = plan
        self.outlook = outlook
        self.until = until
        self.line = line
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        worker = c.kindly(.worker)
        others = c.kindly(all: .others)
        because = c.kindly(.because) ?? Reason.unknown.rawValue
        plan = c.kindly(.plan)
        outlook = c.kindly(.outlook)
        until = c.kindly(.until)
        line = c.kindly(.line)
    }
}

// MARK: - Track record, cost, and settings

struct WorkerRecord: Codable, Equatable, Sendable {
    var sessions: Int
    var landed: Int
    var medianMinutes: Double?
    var medianRounds: Double?
    var undone: Int

    enum CodingKeys: String, CodingKey {
        case sessions, landed, undone
        case medianMinutes = "median_minutes"
        case medianRounds = "median_rounds"
    }

    init(
        sessions: Int = 0,
        landed: Int = 0,
        medianMinutes: Double? = nil,
        medianRounds: Double? = nil,
        undone: Int = 0
    ) {
        self.sessions = sessions
        self.landed = landed
        self.medianMinutes = medianMinutes
        self.medianRounds = medianRounds
        self.undone = undone
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        sessions = max(0, c.kindly(.sessions) ?? 0)
        landed = max(0, c.kindly(.landed) ?? 0)
        medianMinutes = c.kindly(.medianMinutes)
        medianRounds = c.kindly(.medianRounds)
        undone = max(0, c.kindly(.undone) ?? 0)
    }

    func line(projectName: String? = nil) -> String {
        Copy.Workers.record(
            project: projectName,
            landed: landed,
            sessions: sessions,
            medianMinutes: medianMinutes,
            medianRounds: medianRounds
        )
    }
}

struct WorkerCost: Codable, Equatable, Sendable {
    struct Model: Codable, Equatable, Identifiable, Sendable {
        let id: String
        let tokensIn: Int
        let tokensCached: Int
        let tokensOut: Int
        let estimatedUSD: Double?

        enum CodingKeys: String, CodingKey {
            case id = "model_id"
            case tokensIn = "tokens_in"
            case tokensCached = "tokens_cached"
            case tokensOut = "tokens_out"
            case estimatedUSD = "estimated_usd"
        }

        func line(isLocal: Bool) -> String {
            let cost = WorkerCost(tokensIn: tokensIn, tokensCached: tokensCached, tokensOut: tokensOut, estimatedUSD: estimatedUSD)
            return cost.line(isLocal: isLocal) + " · " + Copy.Workers.writtenTokens(WorkerFormatting.tokenCount(tokensOut))
        }
    }

    struct Day: Codable, Equatable, Identifiable, Sendable {
        var id: String { day }
        let day: String
        var models: [Model] = []
        var tokensOut = 0
        var tokensCached = 0
        var tokensIn: Int
        var estimatedUSD: Double?

        enum CodingKeys: String, CodingKey {
            case day
            case models = "by_model"
            case tokensOut = "tokens_out"
            case tokensCached = "tokens_cached"
            case tokensIn = "tokens_in"
            case estimatedUSD = "estimated_usd"
        }

        init(day: String, tokensIn: Int = 0, estimatedUSD: Double? = nil) {
            self.day = day
            self.tokensIn = max(0, tokensIn)
            self.estimatedUSD = estimatedUSD
        }

        init(from decoder: Decoder) throws {
            let c = try decoder.container(keyedBy: CodingKeys.self)
            models = c.kindly(all: .models)
            tokensOut = max(0, c.kindly(.tokensOut) ?? 0)
            tokensCached = max(0, c.kindly(.tokensCached) ?? 0)
            day = try c.decode(String.self, forKey: .day)
            tokensIn = max(0, c.kindly(.tokensIn) ?? 0)
            estimatedUSD = c.kindly(.estimatedUSD)
        }
    }

    var tokensIn: Int
    var tokensCached: Int
    var tokensOut: Int
    var estimatedUSD: Double?
    var isEstimate: Bool
    var byDay: [Day]

    enum CodingKeys: String, CodingKey {
        case tokensIn = "tokens_in"
        case tokensCached = "tokens_cached"
        case tokensOut = "tokens_out"
        case estimatedUSD = "estimated_usd"
        case isEstimate = "is_estimate"
        case byDay = "by_day"
    }

    init(
        tokensIn: Int = 0,
        tokensCached: Int = 0,
        tokensOut: Int = 0,
        estimatedUSD: Double? = nil,
        isEstimate: Bool = true,
        byDay: [Day] = []
    ) {
        self.tokensIn = max(0, tokensIn)
        self.tokensCached = max(0, tokensCached)
        self.tokensOut = max(0, tokensOut)
        self.estimatedUSD = estimatedUSD
        self.isEstimate = isEstimate
        self.byDay = byDay
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        tokensIn = max(0, c.kindly(.tokensIn) ?? 0)
        tokensCached = max(0, c.kindly(.tokensCached) ?? 0)
        tokensOut = max(0, c.kindly(.tokensOut) ?? 0)
        estimatedUSD = c.kindly(.estimatedUSD)
        isEstimate = c.kindly(.isEstimate) ?? true
        byDay = c.kindly(all: .byDay)
    }

    var cacheSharePercent: Int? {
        guard tokensIn > 0, tokensCached > 0 else { return nil }
        return min(100, max(0, Int((Double(tokensCached) / Double(tokensIn) * 100.0).rounded())))
    }

    func line(isLocal: Bool) -> String {
        if tokensIn == 0 && tokensOut == 0 && estimatedUSD == nil {
            return Copy.Workers.noCostReported
        }
        let read = WorkerFormatting.tokenCount(tokensIn)
        if isLocal {
            return Copy.Workers.localCost(read: "\(read) read")
        }
        return Copy.Workers.apiCost(
            read: read,
            cachePercent: cacheSharePercent,
            usd: estimatedUSD.map(WorkerFormatting.usd)
        )
    }
}

struct GuardSettings: Codable, Equatable, Sendable {
    static let sameErrorRange = 2...20
    static let noProgressTurnsRange = 3...30
    static let noProgressShareRange = 0.01...0.50
    static let stallSecondsRange = 60...1800
    static let emptiedMinLinesRange = 20...5000
    static let emptiedMinBytesRange = 512...1_048_576
    static let minFreeDiskGBRange = 0.5...50.0
    static let maxRunDiskDropGBRange = 1.0...100.0

    var sameErrorLimit: Int
    var noProgressTurns: Int
    var noProgressShare: Double
    var stallSeconds: Int
    var emptiedMinLines: Int
    var emptiedMinBytes: Int
    var minFreeDiskGB: Double
    var maxRunDiskDropGB: Double

    enum CodingKeys: String, CodingKey {
        case sameErrorLimit = "same_error_limit"
        case noProgressTurns = "no_progress_turns"
        case noProgressShare = "no_progress_share"
        case stallSeconds = "stall_seconds"
        case emptiedMinLines = "emptied_min_lines"
        case emptiedMinBytes = "emptied_min_bytes"
        case minFreeDiskGB = "min_free_disk_gb"
        case maxRunDiskDropGB = "max_run_disk_drop_gb"
    }

    init(
        sameErrorLimit: Int = 4,
        noProgressTurns: Int = 7,
        noProgressShare: Double = 0.05,
        stallSeconds: Int = 180,
        emptiedMinLines: Int = 200,
        emptiedMinBytes: Int = 8192,
        minFreeDiskGB: Double = 2.0,
        maxRunDiskDropGB: Double = 5.0
    ) {
        self.sameErrorLimit = sameErrorLimit
        self.noProgressTurns = noProgressTurns
        self.noProgressShare = noProgressShare
        self.stallSeconds = stallSeconds
        self.emptiedMinLines = emptiedMinLines
        self.emptiedMinBytes = emptiedMinBytes
        self.minFreeDiskGB = minFreeDiskGB
        self.maxRunDiskDropGB = maxRunDiskDropGB
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        sameErrorLimit = c.kindly(.sameErrorLimit) ?? 4
        noProgressTurns = c.kindly(.noProgressTurns) ?? 7
        noProgressShare = c.kindly(.noProgressShare) ?? 0.05
        stallSeconds = c.kindly(.stallSeconds) ?? 180
        emptiedMinLines = c.kindly(.emptiedMinLines) ?? 200
        emptiedMinBytes = c.kindly(.emptiedMinBytes) ?? 8192
        minFreeDiskGB = c.kindly(.minFreeDiskGB) ?? 2.0
        maxRunDiskDropGB = c.kindly(.maxRunDiskDropGB) ?? 5.0
    }

    var isValid: Bool {
        Self.sameErrorRange.contains(sameErrorLimit)
            && Self.noProgressTurnsRange.contains(noProgressTurns)
            && Self.noProgressShareRange.contains(noProgressShare)
            && Self.stallSecondsRange.contains(stallSeconds)
            && Self.emptiedMinLinesRange.contains(emptiedMinLines)
            && Self.emptiedMinBytesRange.contains(emptiedMinBytes)
            && Self.minFreeDiskGBRange.contains(minFreeDiskGB)
            && Self.maxRunDiskDropGBRange.contains(maxRunDiskDropGB)
    }

    var summaryLine: String {
        Copy.Workers.guardsSummary(
            sameError: sameErrorLimit,
            noProgress: noProgressTurns,
            minFreeGB: minFreeDiskGB
        )
    }
}

struct WorkerSettings: Codable, Equatable, Sendable {
    var handOverAuto: Bool
    var suggestLocalWhenLow: Bool
    var fallbackOrder: [String]
    var guards: GuardSettings

    enum CodingKeys: String, CodingKey {
        case handOverAuto = "hand_over_auto"
        case suggestLocalWhenLow = "suggest_local_when_low"
        case fallbackOrder = "fallback_order"
        case guards
    }

    init(
        handOverAuto: Bool = false,
        suggestLocalWhenLow: Bool = true,
        fallbackOrder: [String] = [],
        guards: GuardSettings = GuardSettings()
    ) {
        self.handOverAuto = handOverAuto
        self.suggestLocalWhenLow = suggestLocalWhenLow
        self.fallbackOrder = fallbackOrder
        self.guards = guards
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        handOverAuto = c.kindly(.handOverAuto) ?? false
        suggestLocalWhenLow = c.kindly(.suggestLocalWhenLow) ?? true
        fallbackOrder = c.kindly(all: .fallbackOrder)
        guards = c.kindly(.guards) ?? GuardSettings()
    }
}

/// Only populated fields are sent to `PATCH /api/workers/settings`.
struct WorkerSettingsUpdate: Encodable, Equatable, Sendable {
    var handOverAuto: Bool?
    var suggestLocalWhenLow: Bool?
    var fallbackOrder: [String]?
    var guards: GuardSettings?

    enum CodingKeys: String, CodingKey {
        case handOverAuto = "hand_over_auto"
        case suggestLocalWhenLow = "suggest_local_when_low"
        case fallbackOrder = "fallback_order"
        case guards
    }
}

struct WorkerEntry: Codable, Equatable, Identifiable, Sendable {
    let id: String
    var name: String
    var state: AgentInfo.State
    var plan: String?
    var usage: [AgentInfo.Usage]
    var outlook: WorkerOutlook?
    var record: WorkerRecord?
    var cost: WorkerCost?

    init(
        id: String,
        name: String,
        state: AgentInfo.State = .ready,
        plan: String? = nil,
        usage: [AgentInfo.Usage] = [],
        outlook: WorkerOutlook? = nil,
        record: WorkerRecord? = nil,
        cost: WorkerCost? = nil
    ) {
        self.id = id
        self.name = name
        self.state = state
        self.plan = plan
        self.usage = usage
        self.outlook = outlook
        self.record = record
        self.cost = cost
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        id = try c.decode(String.self, forKey: .id)
        name = c.kindly(.name) ?? id
        state = (try? c.decode(AgentInfo.State.self, forKey: .state)) ?? .problem
        plan = c.kindly(.plan)
        usage = c.kindly(all: .usage)
        outlook = c.kindly(.outlook)
        record = c.kindly(.record)
        cost = c.kindly(.cost)
    }

    var isLocal: Bool { id == Worker.local }

    func usageLine(now: Date = .now, calendar: Calendar = .current) -> String? {
        if let first = usage.first {
            return first.remainingWords(now: now, calendar: calendar)
        }
        guard let outlook else { return nil }
        let reset = outlook.resetsAt.flatMap { WorkerFormatting.resetTime($0, now: now, calendar: calendar) }
        return Copy.Workers.remainingUsage(percent: outlook.percentLeft, span: "week", reset: reset)
    }
}

struct WorkersResponse: Codable, Equatable, Sendable {
    var agents: [WorkerEntry]
    var advice: WorkerAdvice?
    var settings: WorkerSettings

    init(
        agents: [WorkerEntry] = [],
        advice: WorkerAdvice? = nil,
        settings: WorkerSettings = WorkerSettings()
    ) {
        self.agents = agents
        self.advice = advice
        self.settings = settings
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        agents = c.kindly(all: .agents)
        advice = c.kindly(.advice)
        settings = c.kindly(.settings) ?? WorkerSettings()
    }
}

struct WorkerRun: Codable, Equatable, Identifiable, Sendable {
    var sessionID: String?
    var title: String?
    var agentID: String
    var project: String?
    var outcome: String?
    var minutes: Double?
    var rounds: Int?
    var undone: Bool
    var estimatedUSD: Double?
    var deleted: Bool
    var at: String?

    var id: String { sessionID ?? "\(agentID):\(at ?? ""):\(displayTitle)" }

    var displayTitle: String {
        if deleted { return Copy.Workers.deletedSession }
        if let title, !title.isEmpty { return title }
        return Copy.Workers.deletedSession
    }

    enum CodingKeys: String, CodingKey {
        case title, project, outcome, minutes, rounds, undone, deleted, at
        case sessionID = "session_id"
        case agentID = "agent_id"
        case estimatedUSD = "estimated_usd"
    }

    init(
        sessionID: String? = nil,
        title: String? = nil,
        agentID: String = "",
        project: String? = nil,
        outcome: String? = nil,
        minutes: Double? = nil,
        rounds: Int? = nil,
        undone: Bool = false,
        estimatedUSD: Double? = nil,
        deleted: Bool = false,
        at: String? = nil
    ) {
        self.sessionID = sessionID
        self.title = title
        self.agentID = agentID
        self.project = project
        self.outcome = outcome
        self.minutes = minutes
        self.rounds = rounds
        self.undone = undone
        self.estimatedUSD = estimatedUSD
        self.deleted = deleted
        self.at = at
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        sessionID = c.kindly(.sessionID)
        title = c.kindly(.title)
        agentID = c.kindly(.agentID) ?? ""
        project = c.kindly(.project)
        outcome = c.kindly(.outcome)
        minutes = c.kindly(.minutes)
        rounds = c.kindly(.rounds)
        undone = c.kindly(.undone) ?? false
        estimatedUSD = c.kindly(.estimatedUSD)
        deleted = c.kindly(.deleted) ?? false
        at = c.kindly(.at)
    }
}

struct WorkerRunsResponse: Codable, Equatable, Sendable {
    var runs: [WorkerRun]
    var total: Int?
    var hasMore: Bool

    enum CodingKeys: String, CodingKey {
        case runs, total
        case hasMore = "has_more"
    }

    init(runs: [WorkerRun] = [], total: Int? = nil, hasMore: Bool = false) {
        self.runs = runs
        self.total = total
        self.hasMore = hasMore
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        runs = c.kindly(all: .runs)
        total = c.kindly(.total)
        hasMore = c.kindly(.hasMore) ?? false
    }
}

// MARK: - Races

struct CreateRaceRequest: Encodable, Equatable, Sendable {
    struct AgentChoice: Encodable, Equatable, Sendable {
        let agentID: String
        let modelID: String

        enum CodingKeys: String, CodingKey {
            case agentID = "agent_id"
            case modelID = "model_id"
        }

        init(agentID: String, modelID: String = Worker.anyModel) {
            self.agentID = agentID
            self.modelID = modelID
        }
    }

    let project: String
    let prompt: String
    let agents: [AgentChoice]
    let agentMode: AgentMode

    enum CodingKeys: String, CodingKey {
        case project, prompt, agents
        case agentMode = "agent_mode"
    }

    init(project: String, prompt: String, agents: [AgentChoice], agentMode: AgentMode = .agent) {
        self.project = project
        self.prompt = prompt
        self.agents = agents
        self.agentMode = agentMode
    }
}

/// Side-by-side comparison of competing agent copies, from `GET /api/races/{race_id}`.
struct RaceComparison: Codable, Equatable, Identifiable, Sendable {
    struct Entry: Codable, Equatable, Identifiable, Sendable {
        var id: String { sessionID }
        let sessionID: String
        var agentID: String
        var modelID: String
        var checksPassed: Int
        var checksFailed: Int
        var added: Int
        var removed: Int
        var files: Int
        var seconds: Double?
        var estimatedUSD: Double?
        var limitShare: Double?
        var copyRemoved: Bool

        enum CodingKeys: String, CodingKey {
            case added, removed, files, seconds
            case sessionID = "session_id"
            case agentID = "agent_id"
            case modelID = "model_id"
            case checksPassed = "checks_passed"
            case checksFailed = "checks_failed"
            case estimatedUSD = "estimated_usd"
            case limitShare = "limit_share"
            case copyRemoved = "copy_removed"
        }

        init(
            sessionID: String,
            agentID: String = "",
            modelID: String = Worker.anyModel,
            checksPassed: Int = 0,
            checksFailed: Int = 0,
            added: Int = 0,
            removed: Int = 0,
            files: Int = 0,
            seconds: Double? = nil,
            estimatedUSD: Double? = nil,
            limitShare: Double? = nil,
            copyRemoved: Bool = false
        ) {
            self.sessionID = sessionID
            self.agentID = agentID
            self.modelID = modelID
            self.checksPassed = checksPassed
            self.checksFailed = checksFailed
            self.added = added
            self.removed = removed
            self.files = files
            self.seconds = seconds
            self.estimatedUSD = estimatedUSD
            self.limitShare = limitShare
            self.copyRemoved = copyRemoved
        }

        init(from decoder: Decoder) throws {
            let c = try decoder.container(keyedBy: CodingKeys.self)
            sessionID = try c.decode(String.self, forKey: .sessionID)
            agentID = c.kindly(.agentID) ?? ""
            modelID = c.kindly(.modelID) ?? Worker.anyModel
            checksPassed = max(0, c.kindly(.checksPassed) ?? 0)
            checksFailed = max(0, c.kindly(.checksFailed) ?? 0)
            added = max(0, c.kindly(.added) ?? 0)
            removed = max(0, c.kindly(.removed) ?? 0)
            files = max(0, c.kindly(.files) ?? 0)
            seconds = c.kindly(.seconds)
            estimatedUSD = c.kindly(.estimatedUSD)
            limitShare = c.kindly(.limitShare)
            copyRemoved = c.kindly(.copyRemoved) ?? false
        }

        var checksLine: String {
            if checksPassed == 0 && checksFailed == 0 { return Copy.Fact.notChecked }
            return Copy.Checks.numbers(passed: checksPassed, failed: checksFailed)
        }

        var diffLine: String { "+\(added) -\(removed)" }

        var durationLine: String? {
            seconds.map { DurationFormatter.short(seconds: $0) }
        }

        var costLine: String? {
            estimatedUSD.map { "\(WorkerFormatting.usd($0)) est." }
        }
    }

    let id: String
    var project: String
    var baseCommit: String?
    var keptSessionID: String?
    var recommendedSessionID: String?
    var whyRecommended: String?
    var loserRemoved = false
    var entries: [Entry]

    enum CodingKeys: String, CodingKey {
        case id, project, entries
        case baseCommit = "base_commit"
        case keptSessionID = "kept_session_id"
        case recommendedSessionID = "recommended_session_id"
        case whyRecommended = "why_recommended"
        case loserRemoved = "loser_removed"
    }

    init(
        id: String,
        project: String = "",
        baseCommit: String? = nil,
        keptSessionID: String? = nil,
        recommendedSessionID: String? = nil,
        whyRecommended: String? = nil,
        entries: [Entry] = []
    ) {
        self.id = id
        self.project = project
        self.baseCommit = baseCommit
        self.keptSessionID = keptSessionID
        self.recommendedSessionID = recommendedSessionID
        self.whyRecommended = whyRecommended
        self.entries = entries
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        let rawID = try c.decode(String.self, forKey: .id)
        guard !rawID.isEmpty else {
            throw DecodingError.dataCorruptedError(forKey: .id, in: c, debugDescription: "Empty race ID.")
        }
        id = rawID
        project = c.kindly(.project) ?? ""
        baseCommit = c.kindly(.baseCommit)
        keptSessionID = c.kindly(.keptSessionID)
        recommendedSessionID = c.kindly(.recommendedSessionID)
        whyRecommended = c.kindly(.whyRecommended)
        loserRemoved = c.kindly(.loserRemoved) ?? false
        entries = c.kindly(all: .entries)
    }

    var isDecided: Bool { keptSessionID != nil }

    var recommendedEntry: Entry? {
        guard let recommendedSessionID else { return nil }
        return entries.first { $0.sessionID == recommendedSessionID }
    }

    var keptEntry: Entry? {
        guard let keptSessionID else { return nil }
        return entries.first { $0.sessionID == keptSessionID }
    }

    /// Applies a partial `/ws/events` update without wiping fields omitted by the socket event.
    func merging(_ update: RaceComparison) -> RaceComparison {
        var merged = self
        if !update.project.isEmpty { merged.project = update.project }
        if let baseCommit = update.baseCommit, !baseCommit.isEmpty { merged.baseCommit = baseCommit }
        if let keptSessionID = update.keptSessionID { merged.keptSessionID = keptSessionID }
        if let recommendedSessionID = update.recommendedSessionID { merged.recommendedSessionID = recommendedSessionID }
        if let whyRecommended = update.whyRecommended { merged.whyRecommended = whyRecommended }
        if !update.entries.isEmpty { merged.entries = update.entries }
        // The event only has the aggregate flag. It means all other copies are gone.
        if update.loserRemoved, let kept = merged.keptSessionID {
            merged.loserRemoved = true
            for i in merged.entries.indices where merged.entries[i].sessionID != kept {
                merged.entries[i].copyRemoved = true
            }
        }
        return merged
    }
}

// MARK: - Split plan groups

/// A split plan and its linked parts, from `GET /api/groups`.
struct GroupSummary: Codable, Equatable, Identifiable, Sendable {
    struct Part: Codable, Equatable, Identifiable, Sendable {
        let id: String
        var sessionID: String?
        var title: String
        var prompt: String
        var agentID: String
        var modelID: String
        var touches: [String]
        var after: [String]
        var clashWith: [String] = []
        var stage: String

        enum CodingKeys: String, CodingKey {
            case id, title, prompt, touches, after, stage
            case clashWith = "clash_with"
            case sessionID = "session_id"
            case agentID = "agent_id"
            case modelID = "model_id"
        }

        init(
            id: String,
            sessionID: String? = nil,
            title: String = "",
            prompt: String = "",
            agentID: String = Worker.local,
            modelID: String = Worker.anyModel,
            touches: [String] = [],
            after: [String] = [],
            stage: String = "draft"
        ) {
            self.id = id
            self.sessionID = sessionID
            self.title = title
            self.prompt = prompt
            self.agentID = agentID
            self.modelID = modelID
            self.touches = touches
            self.after = after
            self.stage = stage
        }

        init(from decoder: Decoder) throws {
            let c = try decoder.container(keyedBy: CodingKeys.self)
            id = try c.decode(String.self, forKey: .id)
            sessionID = c.kindly(.sessionID)
            title = c.kindly(.title) ?? ""
            prompt = c.kindly(.prompt) ?? ""
            agentID = c.kindly(.agentID) ?? Worker.local
            modelID = c.kindly(.modelID) ?? Worker.anyModel
            touches = c.kindly(all: .touches)
            after = c.kindly(all: .after)
            clashWith = c.kindly(all: .clashWith)
            stage = c.kindly(.stage) ?? "draft"
        }
    }

    let id: String
    var project: String
    var title: String
    var target: String
    var integrationBranch: String?
    var sourceSessionID: String?
    var state: String
    var line: String
    var parts: [Part]

    enum CodingKeys: String, CodingKey {
        case id, project, title, target, state, line, parts
        case integrationBranch = "integration_branch"
        case sourceSessionID = "source_session_id"
    }

    init(
        id: String,
        project: String = "",
        title: String = "",
        target: String = "main",
        integrationBranch: String? = nil,
        state: String = "draft",
        line: String = "",
        parts: [Part] = []
    ) {
        self.id = id
        self.project = project
        self.title = title
        self.target = target
        self.integrationBranch = integrationBranch
        self.state = state
        self.line = line
        self.parts = parts
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        let rawID = try c.decode(String.self, forKey: .id)
        guard !rawID.isEmpty else {
            throw DecodingError.dataCorruptedError(forKey: .id, in: c, debugDescription: "Empty group ID.")
        }
        id = rawID
        project = c.kindly(.project) ?? ""
        title = c.kindly(.title) ?? ""
        target = c.kindly(.target) ?? ""
        integrationBranch = c.kindly(.integrationBranch)
        sourceSessionID = c.kindly(.sourceSessionID)
        state = c.kindly(.state) ?? ""
        line = c.kindly(.line) ?? ""
        parts = c.kindly(all: .parts)
    }

    func encode(to encoder: Encoder) throws {
        var c = encoder.container(keyedBy: CodingKeys.self)
        try c.encode(id, forKey: .id)
        try c.encode(project, forKey: .project)
        try c.encode(title, forKey: .title)
        if !target.isEmpty { try c.encode(target, forKey: .target) }
        try c.encodeIfPresent(integrationBranch, forKey: .integrationBranch)
        try c.encodeIfPresent(sourceSessionID, forKey: .sourceSessionID)
        try c.encode(state, forKey: .state)
        try c.encode(line, forKey: .line)
        try c.encode(parts, forKey: .parts)
    }

    /// Target branch for display, defaulting to `"main"` when omitted by a partial payload.
    var displayTarget: String { target.isEmpty ? "main" : target }

    var workState: Work.State {
        switch state {
        case "needs_you", "failed", "blocked": return .needsYou
        case "ready": return .ready
        case "working", "landing", "starting": return .working
        case "done", "landed": return .done
        default: return .ready
        }
    }

    /// Applies a partial `/ws/events` update without wiping fields omitted by the socket event.
    func merging(_ update: GroupSummary) -> GroupSummary {
        var merged = self
        if !update.project.isEmpty { merged.project = update.project }
        if !update.target.isEmpty { merged.target = update.target }
        if !update.title.isEmpty { merged.title = update.title }
        if let integrationBranch = update.integrationBranch, !integrationBranch.isEmpty {
            merged.integrationBranch = integrationBranch
        }
        if !update.state.isEmpty { merged.state = update.state }
        if !update.line.isEmpty || (!update.parts.isEmpty && !update.project.isEmpty) {
            merged.line = update.line
        }
        if !update.parts.isEmpty { merged.parts = update.parts }
        return merged
    }
}

struct GroupsResponse: Codable, Equatable, Sendable {
    var groups: [GroupSummary]

    init(groups: [GroupSummary] = []) {
        self.groups = groups
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        groups = c.kindly(all: .groups)
    }
}

struct GroupProposeRequest: Encodable, Equatable, Sendable {
    var sessionID: String?
    var project: String?
    var planSteps: [PlanStep]?

    enum CodingKeys: String, CodingKey {
        case project
        case sessionID = "session_id"
        case planSteps = "plan_steps"
    }

    init(sessionID: String? = nil, project: String? = nil, planSteps: [PlanStep]? = nil) {
        self.sessionID = sessionID
        self.project = project
        self.planSteps = planSteps
    }
}

/// The helper assigns the group ID and the progress of each part.
struct GroupDraft: Encodable {
    let group: GroupSummary

    struct Part: Encodable {
        let value: GroupSummary.Part

        func encode(to encoder: Encoder) throws {
            var c = encoder.container(keyedBy: GroupSummary.Part.CodingKeys.self)
            try c.encode(value.id, forKey: .id)
            try c.encode(value.title, forKey: .title)
            try c.encode(value.prompt, forKey: .prompt)
            try c.encode(value.agentID, forKey: .agentID)
            try c.encode(value.modelID, forKey: .modelID)
            try c.encode(value.touches, forKey: .touches)
            try c.encode(value.after, forKey: .after)
        }
    }

    func encode(to encoder: Encoder) throws {
        var c = encoder.container(keyedBy: GroupSummary.CodingKeys.self)
        try c.encode(group.project, forKey: .project)
        try c.encode(group.title, forKey: .title)
        if !group.target.isEmpty { try c.encode(group.target, forKey: .target) }
        try c.encodeIfPresent(group.sourceSessionID, forKey: .sourceSessionID)
        try c.encode(group.parts.map(Part.init), forKey: .parts)
    }
}

struct GroupPatchRequest: Encodable, Equatable, Sendable {
    var title: String?
    var parts: [GroupSummary.Part]?

    init(title: String? = nil, parts: [GroupSummary.Part]? = nil) {
        self.title = title
        self.parts = parts
    }

    func encode(to encoder: Encoder) throws {
        var c = encoder.container(keyedBy: GroupSummary.CodingKeys.self)
        try c.encodeIfPresent(title, forKey: .title)
        try c.encodeIfPresent(parts?.map(GroupDraft.Part.init), forKey: .parts)
    }
}

// MARK: - Global /ws/events payloads

enum GlobalEvent: Decodable, Equatable, Sendable {
    case sessionPurged(SessionPurged)
    case groupUpdated(GroupSummary)
    case raceUpdated(RaceComparison)
    case nightUpdated(NightShift?)
    case ruleOfferUpdated(RuleSuggestion?, id: String?, status: String?)
    case pong(supportsSetLocale: Bool)
    case unknown(String)

    private enum CodingKeys: String, CodingKey {
        case supportsSetLocale = "supports_set_locale"
        case type, group, race, shift, suggestion, id, status
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        let type = try c.decode(String.self, forKey: .type)
        switch type {
        case "session_purged":
            self = .sessionPurged(try SessionPurged(from: decoder))
        case "group_updated":
            self = .groupUpdated(try c.decode(GroupSummary.self, forKey: .group))
        case "race_updated":
            self = .raceUpdated(try c.decode(RaceComparison.self, forKey: .race))
        case "night_updated":
            self = .nightUpdated(try? c.decode(NightShift.self, forKey: .shift))
        case "rule_offer_updated":
            let suggestion = try? c.decode(RuleSuggestion.self, forKey: .suggestion)
            self = .ruleOfferUpdated(suggestion, id: try? c.decode(String.self, forKey: .id),
                                    status: try? c.decode(String.self, forKey: .status))
        case "pong":
            self = .pong(supportsSetLocale: (try? c.decode(Bool.self, forKey: .supportsSetLocale)) ?? false)
        default:
            self = .unknown(type)
        }
    }
}
