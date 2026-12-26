import Foundation

// MARK: - Device capabilities

struct RulesCapabilities: Equatable, Sendable {
    let device: AgentInfo.Device
    let canPauseAll: Bool
    let canToggleApprovedRule: Bool
    let canEnableUnapprovedOrChanged: Bool
    let canEditSchedule: Bool
    let canEditCommandsPathsOrBudgets: Bool
    let canApproveExternalOnce: Bool
    let requiresFaceIDForExternalOnce: Bool
    let canAcceptAgentsMD: Bool
    let canManageWebhookSecrets: Bool
    let macOnlyNote: String?

    static func forDevice(_ device: AgentInfo.Device, isReachable: Bool = true) -> RulesCapabilities {
        guard isReachable else {
            return RulesCapabilities(
                device: device,
                canPauseAll: false,
                canToggleApprovedRule: false,
                canEnableUnapprovedOrChanged: false,
                canEditSchedule: false,
                canEditCommandsPathsOrBudgets: false,
                canApproveExternalOnce: false,
                requiresFaceIDForExternalOnce: device == .phone,
                canAcceptAgentsMD: false,
                canManageWebhookSecrets: false,
                macOnlyNote: nil
            )
        }
        let isMac = device == .mac
        return RulesCapabilities(
            device: device,
            canPauseAll: true,
            canToggleApprovedRule: true,
            canEnableUnapprovedOrChanged: isMac,
            canEditSchedule: true,
            canEditCommandsPathsOrBudgets: isMac,
            canApproveExternalOnce: true,
            requiresFaceIDForExternalOnce: !isMac,
            canAcceptAgentsMD: isMac,
            canManageWebhookSecrets: isMac,
            macOnlyNote: isMac ? nil : Copy.Rules.finishOnMac
        )
    }

    func canEnable(_ rule: RuleSummary) -> Bool {
        guard canToggleApprovedRule else { return false }
        return device == .mac || rule.isApprovedForPhone
    }
}

// MARK: - Sorting, filtering, and folding

enum RulesList {
    struct Slice<Item: Equatable & Sendable>: Equatable, Sendable {
        let items: [Item]
        let total: Int
        let hiddenCount: Int
        let showsToggle: Bool
        let toggleTitle: String?
    }

    struct Sections: Equatable, Sendable {
        let showsSearch: Bool
        let active: Slice<RuleSummary>
        let paused: Slice<RuleSummary>
        let totalFilteredCount: Int
        let isNoMatch: Bool
    }

    static func showsSearch(totalRules: Int) -> Bool {
        totalRules > RuleLimits.searchThreshold
    }

    static func sortActive(_ rules: [RuleSummary]) -> [RuleSummary] {
        rules.sorted { lhs, rhs in
            if (lhs.waitingCount > 0) != (rhs.waitingCount > 0) {
                return lhs.waitingCount > 0
            }
            let leftDue = lhs.nextDueAt.flatMap(TimestampFormatter.parse)
            let rightDue = rhs.nextDueAt.flatMap(TimestampFormatter.parse)
            switch (leftDue, rightDue) {
            case let (l?, r?) where l != r: return l < r
            case (_?, nil): return true
            case (nil, _?): return false
            default: break
            }
            let order = lhs.name.localizedCaseInsensitiveCompare(rhs.name)
            return order != .orderedSame ? order == .orderedAscending : lhs.id < rhs.id
        }
    }

    static func sortPaused(_ rules: [RuleSummary]) -> [RuleSummary] {
        rules.sorted { lhs, rhs in
            let leftRank = pausedRank(lhs)
            let rightRank = pausedRank(rhs)
            if leftRank != rightRank { return leftRank < rightRank }
            let order = lhs.name.localizedCaseInsensitiveCompare(rhs.name)
            return order != .orderedSame ? order == .orderedAscending : lhs.id < rhs.id
        }
    }

    private static func pausedRank(_ rule: RuleSummary) -> Int {
        switch rule.pausedReasonKind {
        case .fileChanged: return 0
        case .failedThreeTimes: return 1
        case .diskLow: return 2
        case .ghSignedOut, .ghMissing: return 3
        case .pausedAll, .manual, .unknown, nil: return 4
        }
    }

    static func sortWaiting(_ items: [RuleWaitingItem]) -> [RuleWaitingItem] {
        items.sorted { lhs, rhs in
            let leftRank = waitingRank(lhs.kind)
            let rightRank = waitingRank(rhs.kind)
            if leftRank != rightRank { return leftRank < rightRank }
            let leftDate = lhs.heldSince.flatMap(TimestampFormatter.parse)
            let rightDate = rhs.heldSince.flatMap(TimestampFormatter.parse)
            switch (leftDate, rightDate) {
            case let (l?, r?) where l != r: return l < r
            case (_?, nil): return true
            case (nil, _?): return false
            default: break
            }
            let order = lhs.ruleName.localizedCaseInsensitiveCompare(rhs.ruleName)
            return order != .orderedSame ? order == .orderedAscending : lhs.id < rhs.id
        }
    }

    private static func waitingRank(_ kind: RuleWaitingKind) -> Int {
        switch kind {
        case .uncertain: return 0
        case .approval: return 1
        case .question: return 2
        case .stopped: return 3
        case .fileChanged: return 4
        case .diskLow: return 5
        case .unknown: return 6
        }
    }

    static func sortSuggestions(_ items: [RuleSuggestion]) -> [RuleSuggestion] {
        items.sorted { lhs, rhs in
            let leftDate = (lhs.lastOfferedAt ?? lhs.createdAt).flatMap(TimestampFormatter.parse)
            let rightDate = (rhs.lastOfferedAt ?? rhs.createdAt).flatMap(TimestampFormatter.parse)
            switch (leftDate, rightDate) {
            case let (l?, r?) where l != r: return l > r
            case (_?, nil): return true
            case (nil, _?): return false
            default: return lhs.id < rhs.id
            }
        }
    }

    static func filter(_ rules: [RuleSummary], query: String) -> [RuleSummary] {
        let needle = query.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !needle.isEmpty else { return rules }
        return rules.filter { rule in
            [
                rule.name,
                rule.id,
                rule.sentence,
                rule.summary,
                PathWords.name(rule.projectPath),
                rule.projectPath,
                rule.pausedReason ?? "",
                rule.lastError ?? "",
                rule.lastRun?.summary ?? "",
            ].contains { $0.localizedStandardContains(needle) }
        }
    }

    static func slice<Item: Equatable & Sendable>(
        _ items: [Item],
        isSearching: Bool,
        isExpanded: Bool,
        cap: Int
    ) -> Slice<Item> {
        let total = items.count
        guard !isSearching, total > cap else {
            return Slice(items: items, total: total, hiddenCount: 0, showsToggle: false, toggleTitle: nil)
        }
        if isExpanded {
            return Slice(items: items, total: total, hiddenCount: 0, showsToggle: true, toggleTitle: Copy.Rules.showFewer)
        }
        return Slice(
            items: Array(items.prefix(cap)),
            total: total,
            hiddenCount: total - cap,
            showsToggle: true,
            toggleTitle: Copy.Rules.showAll(total)
        )
    }

    static func sections(
        rules: [RuleSummary],
        query: String = "",
        activeExpanded: Bool = false,
        pausedExpanded: Bool = false
    ) -> Sections {
        let isSearching = !query.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty
        let filtered = filter(rules, query: query)
        let active = sortActive(filtered.filter(\.isActive))
        let paused = sortPaused(filtered.filter { !$0.isActive })
        return Sections(
            showsSearch: showsSearch(totalRules: rules.count),
            active: slice(active, isSearching: isSearching, isExpanded: activeExpanded, cap: RuleLimits.activeCap),
            paused: slice(paused, isSearching: isSearching, isExpanded: pausedExpanded, cap: RuleLimits.pausedCap),
            totalFilteredCount: filtered.count,
            isNoMatch: !rules.isEmpty && isSearching && filtered.isEmpty
        )
    }
}

struct RulesOverview: Equatable, Sendable {
    enum PrimaryAction: Equatable, Sendable {
        case newRule(isFilled: Bool)
        case tryAgain
    }

    enum ContentState: Equatable, Sendable {
        case loading, unreachable, empty, list, noMatch
    }

    let isReachable: Bool
    let isLoading: Bool
    let cachedRowsDimmed: Bool
    let isReadOnly: Bool
    let pausedAll: Bool
    let diskPaused: Bool
    let stoppedBanner: String?
    let diskLowBanner: String?
    let summaryLine: String
    let topProblem: String?
    let waiting: [RuleWaitingItem]
    let suggestions: [RuleSuggestion]
    let sections: RulesList.Sections
    let contentState: ContentState
    let primaryAction: PrimaryAction
    let capabilities: RulesCapabilities
    let titleLineLimit: Int
    let stacksControls: Bool

    static func make(
        response: RulesOverviewResponse,
        query: String = "",
        activeExpanded: Bool = false,
        pausedExpanded: Bool = false,
        hasLoaded: Bool = true,
        isReachable: Bool = true,
        problem: String? = nil,
        device: AgentInfo.Device = .this,
        isAccessibilitySize: Bool = false
    ) -> RulesOverview {
        let isLoading = isReachable && !hasLoaded
        let hasCached = !response.rules.isEmpty || !response.waiting.isEmpty || !response.suggestions.isEmpty
        let sections = RulesList.sections(
            rules: response.rules,
            query: query,
            activeExpanded: activeExpanded,
            pausedExpanded: pausedExpanded
        )
        let waiting = RulesList.sortWaiting(response.waiting)
        let suggestions = RulesList.sortSuggestions(response.suggestions)
        let contentState: ContentState
        if !isReachable && !hasCached {
            contentState = .unreachable
        } else if isLoading && !hasCached {
            contentState = .loading
        } else if sections.isNoMatch {
            contentState = .noMatch
        } else if response.rules.isEmpty && waiting.isEmpty && suggestions.isEmpty {
            contentState = .empty
        } else {
            contentState = .list
        }
        let onCount = response.rules.isEmpty ? response.counts.active : response.rules.filter(\.isActive).count
        let waitCount = waiting.isEmpty ? response.counts.waiting : waiting.count
        let trimmedProblem = problem?.trimmingCharacters(in: .whitespacesAndNewlines)
        return RulesOverview(
            isReachable: isReachable,
            isLoading: isLoading,
            cachedRowsDimmed: !isReachable && hasCached,
            isReadOnly: !isReachable,
            pausedAll: response.pausedAll,
            diskPaused: response.diskPaused,
            stoppedBanner: response.pausedAll ? Copy.Rules.stoppedBanner : nil,
            diskLowBanner: response.diskPaused ? Copy.Rules.diskLow : nil,
            summaryLine: Copy.Rules.summary(onCount, waitCount, pausedAll: response.pausedAll || response.diskPaused),
            topProblem: (trimmedProblem?.isEmpty == false) ? trimmedProblem : nil,
            waiting: waiting,
            suggestions: suggestions,
            sections: sections,
            contentState: contentState,
            primaryAction: isReachable ? .newRule(isFilled: hasLoaded) : .tryAgain,
            capabilities: .forDevice(device, isReachable: isReachable),
            titleLineLimit: 2,
            stacksControls: isAccessibilitySize
        )
    }
}

// MARK: - Draft validation

enum RuleDraftValidation {
    enum Field: String, Equatable, Hashable, Sendable {
        case name, slug, time, zone, days, interval, filters, mayDo, steps
        case maxMinutes = "max_minutes"
        case maxTokens = "max_tokens"
        case maxRunsPerDay = "max_runs_per_day"
        case maxConsecutiveFailures = "max_consecutive_failures"
    }

    struct ValidationError: Equatable, Hashable, Identifiable, Sendable {
        let field: Field
        let message: String
        var id: String { "\(field.rawValue):\(message)" }
    }

    static func isValidSlug(_ raw: String) -> Bool {
        let bytes = Array(raw.utf8)
        guard (1...63).contains(bytes.count), isSlugLead(bytes[0]) else { return false }
        return bytes.allSatisfy { isSlugLead($0) || $0 == 45 }
    }

    static func slug(from name: String) -> String {
        var result: [UInt8] = []
        var lastWasDash = true
        for byte in name.lowercased().utf8 {
            if isSlugLead(byte) {
                result.append(byte)
                lastWasDash = false
            } else if !lastWasDash && !result.isEmpty {
                result.append(45)
                lastWasDash = true
            }
            if result.count == 63 { break }
        }
        while result.last == 45 { result.removeLast() }
        return String(decoding: result, as: UTF8.self)
    }

    static func parseWallTime(_ raw: String) -> (hour: Int, minute: Int)? {
        let bytes = Array(raw.utf8)
        guard bytes.count == 5, bytes[2] == 58 else { return nil }
        for idx in [0, 1, 3, 4] where !(48...57).contains(bytes[idx]) { return nil }
        let hour = Int(bytes[0] - 48) * 10 + Int(bytes[1] - 48)
        let minute = Int(bytes[3] - 48) * 10 + Int(bytes[4] - 48)
        guard (0...23).contains(hour), (0...59).contains(minute) else { return nil }
        return (hour, minute)
    }

    static func validateBudgets(_ stop: RuleStop) -> [ValidationError] {
        var errors: [ValidationError] = []
        if !RuleLimits.maxMinutesRange.contains(stop.maxMinutes) {
            errors.append(ValidationError(field: .maxMinutes, message: Copy.Rules.budgetMinutesError))
        }
        if !RuleLimits.maxTokensRange.contains(stop.maxTokens) {
            errors.append(ValidationError(field: .maxTokens, message: Copy.Rules.budgetWorkError))
        }
        if !RuleLimits.maxRunsPerDayRange.contains(stop.maxRunsPerDay) {
            errors.append(ValidationError(field: .maxRunsPerDay, message: Copy.Rules.budgetRunsError))
        }
        if !RuleLimits.maxConsecutiveFailuresRange.contains(stop.maxConsecutiveFailures) {
            errors.append(ValidationError(field: .maxConsecutiveFailures, message: Copy.Rules.budgetFailuresError))
        }
        return errors
    }

    static func validate(_ spec: RuleSpec, requireSteps: Bool = false) -> [ValidationError] {
        var errors: [ValidationError] = []
        if spec.name.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty {
            errors.append(ValidationError(field: .name, message: Copy.Rules.nameRequiredError))
        }
        if !spec.id.isEmpty && !isValidSlug(spec.id) {
            errors.append(ValidationError(field: .slug, message: Copy.Rules.slugInvalidError))
        }
        switch spec.when.kind {
        case .schedule:
            if TimeZone(identifier: spec.when.zone) == nil {
                errors.append(ValidationError(field: .zone, message: Copy.Rules.zoneInvalidError))
            }
            let cronSpecs: [(String?, ClosedRange<Int>, Bool)] = [
                (spec.when.minute, 0...59, false),
                (spec.when.hour, 0...23, false),
                (spec.when.dom, 1...31, false),
                (spec.when.month, 1...12, false),
                (spec.when.dow, 0...7, true),
            ]
            let hasAnyCron = cronSpecs.contains { $0.0 != nil }
            if hasAnyCron {
                for (value, range, allowNames) in cronSpecs {
                    if let value, !isValidCronField(value, range: range, allowDayNames: allowNames) {
                        errors.append(ValidationError(field: .time, message: Copy.Rules.cronInvalidError))
                        break
                    }
                }
            } else {
                if let time = spec.when.time, parseWallTime(time) == nil {
                    errors.append(ValidationError(field: .time, message: Copy.Rules.timeInvalidError))
                } else if spec.when.time == nil {
                    errors.append(ValidationError(field: .time, message: Copy.Rules.timeRequiredError))
                }
                if spec.when.days.isEmpty {
                    errors.append(ValidationError(field: .days, message: Copy.Rules.daysRequiredError))
                }
            }
        case .local:
            if spec.when.localEvent == nil || spec.when.localEvent == .unknown {
                errors.append(ValidationError(field: .days, message: Copy.Rules.localEventInvalidError))
            }
        case .github:
            let events = spec.when.githubEvents
            if events.count != 1 || events.contains(.unknown) {
                errors.append(ValidationError(field: .days, message: Copy.Rules.githubEventInvalidError))
            }
            if let interval = spec.when.intervalSeconds, !RuleLimits.githubIntervalRange.contains(interval) {
                errors.append(ValidationError(field: .interval, message: Copy.Rules.intervalInvalidError))
            }
        case .webhook:
            if spec.when.format == .unknown {
                errors.append(ValidationError(field: .filters, message: Copy.Rules.webhookFormatInvalidError))
            }
            if spec.when.filters.count > RuleLimits.maxFilters {
                errors.append(ValidationError(field: .filters, message: Copy.Rules.filtersLimitError))
            }
            if spec.when.filters.contains(where: {
                $0.key.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty
                    || $0.op == .unknown
                    || $0.value.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty
            }) {
                errors.append(ValidationError(field: .filters, message: Copy.Rules.filterInvalidError))
            }
        case .unknown:
            errors.append(ValidationError(field: .days, message: Copy.Rules.triggerInvalidError))
        }
        if spec.mayDo.mode == .unknown {
            errors.append(ValidationError(field: .mayDo, message: Copy.Rules.mayDoInvalidError))
        }
        errors.append(contentsOf: validateBudgets(spec.stop))
        if spec.steps.count > RuleLimits.maxSteps {
            errors.append(ValidationError(field: .steps, message: Copy.Rules.stepsLimitError))
        } else if requireSteps && spec.steps.isEmpty {
            errors.append(ValidationError(field: .steps, message: Copy.Rules.stepsRequiredError))
        }
        var seenIDs: Set<String> = []
        var reportedID = false
        var reportedKind = false
        var reportedContent = false
        var reportedTiming = false
        for step in spec.steps {
            let trimmedID = step.id.trimmingCharacters(in: .whitespacesAndNewlines)
            if !reportedID && (trimmedID.isEmpty || !seenIDs.insert(trimmedID).inserted) {
                errors.append(ValidationError(field: .steps, message: Copy.Rules.stepIDError))
                reportedID = true
            }
            if !reportedKind && (step.kind == .unknown || step.effect == .unknown || step.when == .unknown) {
                errors.append(ValidationError(field: .steps, message: Copy.Rules.stepKindError))
                reportedKind = true
            }
            if !reportedContent && !hasRequiredStepContent(step) {
                errors.append(ValidationError(field: .steps, message: Copy.Rules.stepContentError))
                reportedContent = true
            }
            if !reportedTiming && (step.retries < 0 || step.timeoutSeconds <= 0) {
                errors.append(ValidationError(field: .steps, message: Copy.Rules.stepTimingError))
                reportedTiming = true
            }
        }
        return errors
    }

    static func widensPermissions(from old: RuleSpec, to new: RuleSpec) -> Bool {
        if new.place.projectRel != old.place.projectRel { return true }
        let oldPath = old.place.projectPath?.trimmingCharacters(in: .whitespacesAndNewlines)
        let newPath = new.place.projectPath?.trimmingCharacters(in: .whitespacesAndNewlines)
        if let oldPath, !oldPath.isEmpty, let newPath, !newPath.isEmpty, oldPath != newPath { return true }
        if !new.place.copy && old.place.copy { return true }
        if old.mayDo.mode == .unknown && new.mayDo.mode != .ask { return true }
        if new.mayDo.mode.rank > old.mayDo.mode.rank { return true }
        if !Set(new.mayDo.commands).subtracting(old.mayDo.commands).isEmpty { return true }
        if !Set(new.mayDo.paths).subtracting(old.mayDo.paths).isEmpty { return true }
        if new.stop.maxMinutes > old.stop.maxMinutes { return true }
        if new.stop.maxTokens > old.stop.maxTokens { return true }
        if new.stop.maxRunsPerDay > old.stop.maxRunsPerDay { return true }
        if new.stop.maxConsecutiveFailures > old.stop.maxConsecutiveFailures { return true }
        for oldGate in old.steps where oldGate.kind == .gate {
            let kept = new.steps.contains {
                $0.id == oldGate.id && $0.kind == .gate && $0.action == oldGate.action
                    && $0.when == oldGate.when && $0.effect == oldGate.effect
            }
            if !kept { return true }
        }
        let oldByID = Dictionary(old.steps.map { ($0.id, $0) }, uniquingKeysWith: { first, _ in first })
        for step in new.steps {
            if let prior = oldByID[step.id] {
                if step.kind == .unknown && prior.kind != .unknown { return true }
                if prior.kind == .unknown && step.kind != .notify && step.kind != .ask { return true }
                if prior.kind != .command && step.kind == .command { return true }
                if step.effect.rank > prior.effect.rank { return true }
            } else if step.kind == .command || step.kind == .unknown || step.effect != .readOnly {
                return true
            }
        }
        let oldCommands = old.steps.filter { $0.kind == .command }.map(CommandKey.init)
        for step in new.steps where step.kind == .command {
            let candidate = CommandKey(step)
            let matchesPrior = oldCommands.contains { prior in
                prior.id == candidate.id && prior.command == candidate.command && prior.when == candidate.when
                    && candidate.retries <= prior.retries && candidate.timeoutSeconds <= prior.timeoutSeconds
            }
            if !matchesPrior { return true }
        }
        return false
    }

    private struct CommandKey: Hashable {
        let id: String
        let command: String
        let when: RuleStepWhen
        let retries: Int
        let timeoutSeconds: Int

        init(_ step: RuleStep) {
            id = step.id
            command = step.command ?? ""
            when = step.when
            retries = step.retries
            timeoutSeconds = step.timeoutSeconds
        }
    }

    private static func hasRequiredStepContent(_ step: RuleStep) -> Bool {
        switch step.kind {
        case .command: return !(step.command?.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty ?? true)
        case .ask: return !(step.question?.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty ?? true)
        case .gate: return !(step.action?.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty ?? true)
        case .agent, .notify, .unknown: return true
        }
    }

    static func isValidCronField(_ raw: String, range: ClosedRange<Int>, allowDayNames: Bool = false) -> Bool {
        let trimmed = raw.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !trimmed.isEmpty else { return false }
        let parts = trimmed.split(separator: ",", omittingEmptySubsequences: false)
        return !parts.isEmpty && parts.allSatisfy { isValidCronPart(String($0), range: range, allowDayNames: allowDayNames) }
    }

    private static func isValidCronPart(_ part: String, range: ClosedRange<Int>, allowDayNames: Bool) -> Bool {
        let stepSplit = part.split(separator: "/", omittingEmptySubsequences: false)
        guard stepSplit.count <= 2 else { return false }
        if stepSplit.count == 2 {
            guard let step = Int(stepSplit[1]), step > 0 else { return false }
        }
        let base = String(stepSplit[0])
        if base == "*" { return true }
        let bounds = base.split(separator: "-", omittingEmptySubsequences: false)
        if bounds.count == 1 {
            guard let value = cronValue(String(bounds[0]), allowDayNames: allowDayNames) else { return false }
            return range.contains(value)
        }
        if bounds.count == 2 {
            guard let start = cronValue(String(bounds[0]), allowDayNames: allowDayNames),
                  let end = cronValue(String(bounds[1]), allowDayNames: allowDayNames),
                  range.contains(start), range.contains(end), start <= end else {
                return false
            }
            return true
        }
        return false
    }

    private static func cronValue(_ raw: String, allowDayNames: Bool) -> Int? {
        if let number = Int(raw), !raw.isEmpty, raw.utf8.allSatisfy({ (48...57).contains($0) }) {
            return number
        }
        guard allowDayNames else { return nil }
        switch raw.lowercased() {
        case "sun": return 0
        case "mon": return 1
        case "tue": return 2
        case "wed": return 3
        case "thu": return 4
        case "fri": return 5
        case "sat": return 6
        default: return nil
        }
    }

    private static func isSlugLead(_ byte: UInt8) -> Bool {
        (97...122).contains(byte) || (48...57).contains(byte)
    }
}

// MARK: - Formatting helpers

enum RuleFormatting {

    static func lastThreeRuns(_ isoTimestamps: [String], zoneIdentifier: String? = nil) -> String? {
        let dates = isoTimestamps.compactMap(TimestampFormatter.parse)
        let zone = zoneIdentifier.flatMap(TimeZone.init(identifier:)) ?? .current
        return lastThreeRunDates(dates, zone: zone)
    }

    static func lastThreeRunDates(_ dates: [Date], zone: TimeZone = .current) -> String? {
        let sample = Array(dates.prefix(3))
        guard !sample.isEmpty else { return nil }
        let formatter = DateFormatter()
        formatter.calendar = Calendar(identifier: .gregorian)
        formatter.timeZone = zone
        AppLanguage.format(formatter, english: "EEE MMM d 'at' h:mm a", template: "EEEMMMdjmm")
        return Copy.Rules.lastThree(sample.map(formatter.string(from:)).joined(separator: ", "))
    }

    static func dstNote(for raw: String?) -> String? {
        guard let trimmed = raw?.trimmingCharacters(in: .whitespacesAndNewlines), !trimmed.isEmpty else {
            return nil
        }
        switch trimmed.lowercased() {
        case "gap", "spring_forward", "spring_gap": return Copy.Rules.dstGapNote
        case "fold", "fall_back", "fall_fold": return Copy.Rules.dstFoldNote
        default: return trimmed
        }
    }

    /// Detects whether a weekday/time schedule hits a spring gap or fall fold within the next year.
    static func dstNote(
        days: [RuleDay],
        time: String?,
        zoneIdentifier: String,
        referenceDate: Date = Date()
    ) -> String? {
        guard !days.isEmpty,
              let time,
              let wall = RuleDraftValidation.parseWallTime(time),
              let zone = TimeZone(identifier: zoneIdentifier) else {
            return nil
        }
        let daySet = Set(days)
        let scheduled = wall.hour * 3600 + wall.minute * 60
        let horizon = referenceDate.addingTimeInterval(400 * 86_400)
        var cursor = referenceDate
        for _ in 0..<16 {
            guard let transition = zone.nextDaylightSavingTimeTransition(after: cursor),
                  transition <= horizon else {
                break
            }
            let before = zone.secondsFromGMT(for: transition.addingTimeInterval(-1))
            let after = zone.secondsFromGMT(for: transition)
            let shift = after - before
            if shift != 0 {
                // Gap starts at the first skipped local second (old offset); fold starts at the repeated local second (new offset).
                let anchorOffset = shift > 0 ? before : after
                if let (startSeconds, weekday) = wallSecondsAndDay(of: transition, offset: anchorOffset),
                   let note = dstTransitionNote(
                       startSeconds: startSeconds,
                       startWeekday: weekday,
                       shift: shift,
                       scheduledSeconds: scheduled,
                       daySet: daySet
                   ) {
                    return note
                }
            }
            cursor = transition.addingTimeInterval(1)
        }
        return nil
    }

    static func dstTransitionNote(
        startSeconds: Int,
        startWeekday: RuleDay,
        shift: Int,
        scheduledSeconds: Int,
        daySet: Set<RuleDay>
    ) -> String? {
        guard shift != 0 else { return nil }
        let delta = (scheduledSeconds - startSeconds + 86_400) % 86_400
        guard delta < abs(shift) else { return nil }
        let dayOffset = (startSeconds + delta) / 86_400
        guard daySet.contains(startWeekday.addingDays(dayOffset)) else { return nil }
        return shift > 0 ? Copy.Rules.dstGapNote : Copy.Rules.dstFoldNote
    }

    static func heldDuration(since raw: String?, now: Date = Date()) -> String? {
        guard let raw, let date = TimestampFormatter.parse(raw) else { return nil }
        let seconds = max(0, Int(now.timeIntervalSince(date)))
        if seconds < 60 { return Copy.Rules.heldFor("\(max(seconds, 1))s") }
        let minutes = seconds / 60
        if minutes < 60 { return Copy.Rules.heldFor("\(minutes)m") }
        let hours = minutes / 60
        if hours < 24 { return Copy.Rules.heldFor("\(hours)h") }
        return Copy.Rules.heldFor("\(hours / 24)d")
    }

    static func shortRunTime(_ raw: String?, now: Date = Date(), zone: TimeZone = .current) -> String? {
        guard let raw, let date = TimestampFormatter.parse(raw) else { return nil }
        var calendar = Calendar(identifier: .gregorian)
        calendar.timeZone = zone
        let clock = DateFormatter()
        clock.calendar = calendar
        clock.timeZone = zone
        AppLanguage.format(clock, english: "h:mm a", template: "jmm")
        if calendar.isDate(date, inSameDayAs: now) {
            return Copy.Screen.labelToday("\(clock.string(from: date))")
        }
        if let yesterday = calendar.date(byAdding: .day, value: -1, to: now),
           calendar.isDate(date, inSameDayAs: yesterday) {
            return Copy.Screen.labelYesterday("\(clock.string(from: date))")
        }
        let day = DateFormatter()
        day.calendar = calendar
        day.timeZone = zone
        let sameYear = calendar.isDate(date, equalTo: now, toGranularity: .year)
        AppLanguage.format(day, english: sameYear ? "MMM d" : "MMM d, yyyy", template: sameYear ? "MMMd" : "yMMMd")
        return day.string(from: date)
    }

    static func sourcesLine(_ evidence: [RuleSuggestion.Evidence], timeZone: TimeZone = .current) -> String? {
        guard !evidence.isEmpty else { return nil }
        let day = DateFormatter()
        day.calendar = Calendar(identifier: .gregorian)
        day.timeZone = timeZone
        AppLanguage.format(day, english: "MMM d", template: "MMMd")
        let parts = evidence.compactMap { item -> String? in
            let title = item.title.trimmingCharacters(in: .whitespacesAndNewlines)
            guard !title.isEmpty else { return nil }
            guard let at = item.at, let date = TimestampFormatter.parse(at) else { return title }
            return "\(title) (\(day.string(from: date)))"
        }
        return parts.isEmpty ? nil : Copy.Rules.fromSources(parts.joined(separator: ", "))
    }

    private static func wallSecondsAndDay(of date: Date, offset: Int) -> (Int, RuleDay)? {
        guard let fixedZone = TimeZone(secondsFromGMT: offset) else { return nil }
        var calendar = Calendar(identifier: .gregorian)
        calendar.timeZone = fixedZone
        let comps = calendar.dateComponents([.weekday, .hour, .minute, .second], from: date)
        guard let weekday = comps.weekday.flatMap(RuleDay.init(calendarWeekday:)),
              let hour = comps.hour, let minute = comps.minute, let second = comps.second else {
            return nil
        }
        return (hour * 3600 + minute * 60 + second, weekday)
    }
}
