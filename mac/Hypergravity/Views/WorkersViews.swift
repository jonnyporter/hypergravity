import SwiftUI

// MARK: - Pure decisions for limits, races, split plans, hand-over, and folding

/// Display helper for agent names that also labels local models consistently.
enum WorkerLabel {
    static func name(of id: String, in agents: [AgentInfo]) -> String {
        if id == Worker.local { return Copy.Screen.labelThisMac } // words: draft
        return AgentInfo.name(of: id, in: agents)
    }
}

/// Editable draft for the Stop guards and fallback order sheet.
struct GuardSettingsDraft: Equatable, Sendable {
    var sameErrorLimit: String
    var noProgressTurns: String
    var noProgressShare: String
    var stallSeconds: String
    var emptiedMinLines: String
    var emptiedMinBytes: String
    var minFreeDiskGB: String
    var maxRunDiskDropGB: String
    var fallbackOrder: [String]
    var unrankedAgentIDs: [String]

    init(settings: WorkerSettings, availableAgentIDs: [String] = []) {
        let g = settings.guards
        sameErrorLimit = String(g.sameErrorLimit)
        noProgressTurns = String(g.noProgressTurns)
        noProgressShare = Self.formatDecimal(g.noProgressShare)
        stallSeconds = String(g.stallSeconds)
        emptiedMinLines = String(g.emptiedMinLines)
        emptiedMinBytes = String(g.emptiedMinBytes)
        minFreeDiskGB = Self.formatDecimal(g.minFreeDiskGB)
        maxRunDiskDropGB = Self.formatDecimal(g.maxRunDiskDropGB)

        let savedOrder = Self.normalizedOrder(settings.fallbackOrder)
        fallbackOrder = savedOrder
        let savedSet = Set(savedOrder)
        unrankedAgentIDs = Self.normalizedOrder(availableAgentIDs).filter { !savedSet.contains($0) }
    }

    private static func normalizedOrder(_ ids: [String]) -> [String] {
        var order: [String] = []
        var seen: Set<String> = []
        for id in ids {
            let trimmed = id.trimmingCharacters(in: .whitespacesAndNewlines)
            guard !trimmed.isEmpty, seen.insert(trimmed).inserted else { continue }
            order.append(trimmed)
        }
        return order
    }

    private static func formatDecimal(_ value: Double) -> String {
        guard value.isFinite else { return "" }
        var text = String(value)
        if text.contains("e") || text.contains("E") {
            text = String(format: "%.10f", locale: CountWords.english, value)
        }
        while text.contains(".") && text.hasSuffix("0") {
            text.removeLast()
        }
        if text.hasSuffix(".") { text.removeLast() }
        return text
    }

    private static func parseInt(_ raw: String, in range: ClosedRange<Int>) -> Int? {
        let trimmed = raw.trimmingCharacters(in: .whitespacesAndNewlines)
        guard let value = Int(trimmed), range.contains(value) else { return nil }
        return value
    }

    private static func parseDouble(_ raw: String, in range: ClosedRange<Double>) -> Double? {
        let trimmed = raw.trimmingCharacters(in: .whitespacesAndNewlines)
        guard let value = Double(trimmed), value.isFinite, range.contains(value) else { return nil }
        return value
    }

    func parsedGuards() -> GuardSettings? {
        guard let sameError = Self.parseInt(sameErrorLimit, in: GuardSettings.sameErrorRange),
              let noProgress = Self.parseInt(noProgressTurns, in: GuardSettings.noProgressTurnsRange),
              let share = Self.parseDouble(noProgressShare, in: GuardSettings.noProgressShareRange),
              let stall = Self.parseInt(stallSeconds, in: GuardSettings.stallSecondsRange),
              let minLines = Self.parseInt(emptiedMinLines, in: GuardSettings.emptiedMinLinesRange),
              let minBytes = Self.parseInt(emptiedMinBytes, in: GuardSettings.emptiedMinBytesRange),
              let minFree = Self.parseDouble(minFreeDiskGB, in: GuardSettings.minFreeDiskGBRange),
              let maxDrop = Self.parseDouble(maxRunDiskDropGB, in: GuardSettings.maxRunDiskDropGBRange) else {
            return nil
        }
        let parsed = GuardSettings(
            sameErrorLimit: sameError,
            noProgressTurns: noProgress,
            noProgressShare: share,
            stallSeconds: stall,
            emptiedMinLines: minLines,
            emptiedMinBytes: minBytes,
            minFreeDiskGB: minFree,
            maxRunDiskDropGB: maxDrop
        )
        return parsed.isValid ? parsed : nil
    }

    func fieldErrors() -> [String: String] {
        var errors: [String: String] = [:]
        if Self.parseInt(sameErrorLimit, in: GuardSettings.sameErrorRange) == nil {
            errors["same_error_limit"] = Copy.Screen.labelEnterTo // words: draft
        }
        if Self.parseInt(noProgressTurns, in: GuardSettings.noProgressTurnsRange) == nil {
            errors["no_progress_turns"] = Copy.Screen.labelEnterTo2 // words: draft
        }
        if Self.parseDouble(noProgressShare, in: GuardSettings.noProgressShareRange) == nil {
            errors["no_progress_share"] = Copy.Screen.labelEnterTo3 // words: draft
        }
        if Self.parseInt(stallSeconds, in: GuardSettings.stallSecondsRange) == nil {
            errors["stall_seconds"] = Copy.Screen.labelEnterTo4 // words: draft
        }
        if Self.parseInt(emptiedMinLines, in: GuardSettings.emptiedMinLinesRange) == nil {
            errors["emptied_min_lines"] = Copy.Screen.labelEnterTo5 // words: draft
        }
        if Self.parseInt(emptiedMinBytes, in: GuardSettings.emptiedMinBytesRange) == nil {
            errors["emptied_min_bytes"] = Copy.Screen.labelEnterTo6 // words: draft
        }
        if Self.parseDouble(minFreeDiskGB, in: GuardSettings.minFreeDiskGBRange) == nil {
            errors["min_free_disk_gb"] = Copy.Screen.labelEnterTo7 // words: draft
        }
        if Self.parseDouble(maxRunDiskDropGB, in: GuardSettings.maxRunDiskDropGBRange) == nil {
            errors["max_run_disk_drop_gb"] = Copy.Screen.labelEnterTo8 // words: draft
        }
        return errors
    }

    var isValid: Bool { parsedGuards() != nil }

    func hasChanges(from settings: WorkerSettings) -> Bool {
        guard let guards = parsedGuards() else { return false }
        return guards != settings.guards || fallbackOrder != settings.fallbackOrder
    }

    mutating func moveFallback(from index: Int, by offset: Int) {
        let target = index + offset
        guard fallbackOrder.indices.contains(index), fallbackOrder.indices.contains(target), index != target else {
            return
        }
        let item = fallbackOrder.remove(at: index)
        fallbackOrder.insert(item, at: target)
    }

    mutating func addFallback(_ id: String) {
        guard let idx = unrankedAgentIDs.firstIndex(of: id) else { return }
        unrankedAgentIDs.remove(at: idx)
        if !fallbackOrder.contains(id) {
            fallbackOrder.append(id)
        }
    }

    mutating func removeFallback(at index: Int) {
        guard fallbackOrder.indices.contains(index) else { return }
        let removed = fallbackOrder.remove(at: index)
        if !unrankedAgentIDs.contains(removed) {
            unrankedAgentIDs.append(removed)
        }
    }

    func makeUpdate(from settings: WorkerSettings) -> WorkerSettingsUpdate? {
        guard let guards = parsedGuards() else { return nil }
        let sendGuards: GuardSettings? = guards != settings.guards ? guards : nil
        let sendOrder: [String]? = fallbackOrder != settings.fallbackOrder ? fallbackOrder : nil
        guard sendGuards != nil || sendOrder != nil else { return nil }
        return WorkerSettingsUpdate(fallbackOrder: sendOrder, guards: sendGuards)
    }
}

/// Pure validation and payload construction for starting a 2-agent race.
enum RaceDraft {
    static func availableWorkers(agents: [AgentInfo], models: [ModelInfo]) -> [Worker] {
        var result = agents.filter { $0.state == .ready }.map(\.worker)
        if let local = models.first(where: { $0.loaded }) ?? models.first(where: { $0.fitsInMemory }) {
            result.append(Worker(modelID: local.id))
        }
        return result
    }

    static func defaultPair(from workers: [Worker]) -> (first: Worker?, second: Worker?) {
        guard let first = workers.first else { return (nil, nil) }
        let second = workers.dropFirst().first { $0.agentID != first.agentID || $0.modelID != first.modelID }
        return (first, second)
    }

    static func validationMessage(
        first: Worker?,
        second: Worker?,
        prompt: String,
        isGitRepo: Bool
    ) -> String? {
        if !isGitRepo { return Copy.Workers.raceNeedsGit }
        guard let first, let second else {
            return Copy.Screen.labelChooseTwoReadyAgentsToStartA // words: draft
        }
        if first.agentID == second.agentID && first.modelID == second.modelID {
            return Copy.Screen.labelChooseTwoDifferentAgentsOrModels // words: draft
        }
        if prompt.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty {
            return Copy.Screen.labelDescribeTheTaskBeforeStartingARace // words: draft
        }
        return nil
    }

    static func canStart(
        first: Worker?,
        second: Worker?,
        prompt: String,
        isGitRepo: Bool,
        workersSupported: Bool
    ) -> Bool {
        workersSupported && validationMessage(first: first, second: second, prompt: prompt, isGitRepo: isGitRepo) == nil
    }

    static func makeRequest(
        project: String,
        prompt: String,
        first: Worker,
        second: Worker,
        mode: AgentMode = .agent
    ) -> CreateRaceRequest {
        CreateRaceRequest(
            project: project,
            prompt: prompt.trimmingCharacters(in: .whitespacesAndNewlines),
            agents: [
                .init(agentID: first.agentID, modelID: first.modelID),
                .init(agentID: second.agentID, modelID: second.modelID),
            ],
            agentMode: mode == .auto ? .agent : mode
        )
    }
}

/// Pure rules for validating draft split plans and rendering live group states.
enum SplitPlanPolicy {
    static func hasCycle(in parts: [GroupSummary.Part]) -> Bool {
        let known = Set(parts.map(\.id))
        var adj: [String: [String]] = [:]
        for part in parts {
            adj[part.id] = part.after.filter { known.contains($0) }
        }
        // 0 = unvisited, 1 = visiting, 2 = done
        var marks: [String: Int] = [:]
        func dfs(_ id: String) -> Bool {
            marks[id] = 1
            for dep in adj[id] ?? [] {
                if marks[dep] == 1 { return true }
                if marks[dep] == nil, dfs(dep) { return true }
            }
            marks[id] = 2
            return false
        }
        for part in parts where marks[part.id] == nil {
            if dfs(part.id) { return true }
        }
        return false
    }

    static func validationMessage(
        group: GroupSummary,
        readyAgentIDs: Set<String>,
        hasReadyLocalModel: Bool
    ) -> String? {
        guard !group.parts.isEmpty else {
            return Copy.Screen.labelAddAtLeastOnePartBeforeStarting // words: draft
        }
        if hasCycle(in: group.parts) {
            return Copy.Screen.labelDependenciesLoopBackOnThemselves // words: draft
        }
        for part in group.parts {
            if part.agentID == Worker.local {
                if !hasReadyLocalModel {
                    return Copy.Screen.labelNoModelOnThisMacIsReady("\(part.title)") // words: draft
                }
            } else if !readyAgentIDs.contains(part.agentID) {
                return Copy.Screen.labelSelectedAgentIsnTReadyFor("\(part.title)") // words: draft
            }
        }
        return nil
    }

    static func canStart(
        group: GroupSummary,
        readyAgentIDs: Set<String>,
        hasReadyLocalModel: Bool
    ) -> Bool {
        validationMessage(group: group, readyAgentIDs: readyAgentIDs, hasReadyLocalModel: hasReadyLocalModel) == nil
    }

    static func canLand(group: GroupSummary) -> Bool {
        if group.state == "landed" || group.state == "done" || group.state == "draft" || group.state == "landing" {
            return false
        }
        if group.workState == .ready { return true }
        return !group.parts.isEmpty && group.parts.allSatisfy {
            $0.stage == "ready" || $0.stage == "done" || $0.stage == "in_group" || $0.stage == "merged"
        }
    }

    static func assigningAgent(_ agentID: String, to part: GroupSummary.Part) -> GroupSummary.Part {
        var updated = part
        if updated.agentID != agentID {
            updated.agentID = agentID
            updated.modelID = Worker.anyModel
        }
        return updated
    }

    static func stateMark(for state: Work.State) -> StatusMark.Kind {
        switch state {
        case .needsYou: return .waiting
        case .ready: return .ready
        case .working: return .working
        case .done: return .done
        }
    }

    static func partMark(for stage: String) -> StatusMark.Kind {
        switch stage {
        case "needs_you", "failed", "blocked", "clash": return .waiting
        case "working", "starting", "landing": return .working
        case "done", "landed", "in_group", "merged": return .arrived
        default: return .ready
        }
    }
}

/// Filters Step 5 actions when `/api/workers` is unavailable on older helpers and folds split-plan entries.
enum FoldedPlanEntries {
    static let step5Actions: Set<Work.Action> = [
        .cleanSwitch, .keepRace, .removeLoser, .splitPlan, .startGroup, .landGroup,
    ]

    static func visibleSteps(_ steps: [Work.Step], workersSupported: Bool) -> [Work.Step] {
        guard !workersSupported else { return steps }
        return steps.filter { step in
            guard let action = step.action else { return true }
            return !step5Actions.contains(action)
        }
    }

    static func filteredRow(_ row: WorkRow, workersSupported: Bool) -> WorkRow {
        guard !workersSupported else { return row }
        var copy = row
        if let action = copy.next?.action, step5Actions.contains(action) {
            copy.next = nil
        }
        copy.also.removeAll { choice in
            guard let action = choice.action else { return false }
            return step5Actions.contains(action)
        }
        return copy
    }

    /// Tracks split-plan roof state and owning slot group while `ListFreeze` holds rows in place.
    struct FrozenPlans: Equatable, Sendable {
        var roofs: [String: SessionGroups.PlanRoof] = [:]
        /// Maps a plan group ID to the frozen `Group.id` that owns it when `order == .state`.
        var ownerGroupIDs: [String: String] = [:]
        var order: ListOrder = .state

        mutating func update(
            displayed: [SessionGroups.Group],
            live: SessionGroups,
            isFrozen: Bool,
            resetGroupIDs: Set<String> = []
        ) {
            if !isFrozen || order != live.order {
                roofs = [:]
                ownerGroupIDs = [:]
                order = live.order
            } else {
                for id in resetGroupIDs {
                    roofs.removeValue(forKey: id)
                    ownerGroupIDs.removeValue(forKey: id)
                }
            }

            let displayedSessions = displayed.flatMap(\.sessions)
            let displayedByGroup = Dictionary(grouping: displayedSessions.filter { $0.work?.group != nil }) {
                $0.work!.group!.id
            }

            var nextRoofs: [String: SessionGroups.PlanRoof] = [:]
            var nextOwners: [String: String] = [:]

            for (groupID, members) in displayedByGroup {
                let ordered = members.sorted { a, b in
                    let pa = a.work?.group?.part ?? 0
                    let pb = b.work?.group?.part ?? 0
                    if pa != pb { return pa < pb }
                    return (a.updatedAt, a.id) > (b.updatedAt, b.id)
                }
                let liveRoof = live.planRoof(id: groupID)
                let previousRoof = isFrozen ? roofs[groupID] : nil
                let previousOwner = isFrozen ? ownerGroupIDs[groupID] : nil
                let fallbackTitle = ordered.compactMap { $0.work?.group?.title }.first { !$0.isEmpty } ?? ordered[0].title
                let title = liveRoof?.title ?? previousRoof?.title ?? fallbackTitle
                let maxOf = ordered.compactMap { $0.work?.group?.of }.max() ?? ordered.count
                let totalParts = max(liveRoof?.totalParts ?? 0, maxOf, ordered.count)
                let summary = liveRoof?.summary ?? previousRoof?.summary ?? SessionGroups.planSummary(for: ordered)

                var ownerID: String?
                var finalState: Work.State
                if live.order == .state {
                    let matchingGroups = displayed.filter { group in
                        group.sessions.contains { $0.work?.group?.id == groupID }
                    }
                    if let previousOwner,
                       matchingGroups.contains(where: { $0.id == previousOwner }) {
                        ownerID = previousOwner
                        finalState = previousRoof?.state ?? liveRoof?.state ?? .done
                    } else if let liveRoof,
                              let preferred = matchingGroups.first(where: { SessionGroups.shouldShow(liveRoof, in: $0.kind) }) {
                        ownerID = preferred.id
                        finalState = liveRoof.state
                    } else if let first = matchingGroups.first {
                        ownerID = first.id
                        finalState = liveRoof?.state ?? first.state
                    } else {
                        finalState = previousRoof?.state ?? liveRoof?.state ?? .done
                    }
                    if let ownerID {
                        nextOwners[groupID] = ownerID
                    }
                } else {
                    finalState = previousRoof?.state ?? liveRoof?.state ?? .done
                }

                nextRoofs[groupID] = SessionGroups.PlanRoof(
                    id: groupID,
                    title: title,
                    state: finalState,
                    summary: summary,
                    sessions: ordered,
                    totalParts: totalParts
                )
            }

            roofs = nextRoofs
            ownerGroupIDs = nextOwners
        }
    }

    /// Resolves folded sidebar entries while collapsing 1-part groups into a plain row.
    static func resolve(
        in group: SessionGroups.Group,
        from snapshot: SessionGroups,
        openID: String?,
        expanded: Bool
    ) -> [SessionGroups.Entry] {
        let base = snapshot.entries(in: group, with: openID, expanded: expanded)
        return collapseSinglePart(base)
    }

    /// Resolves folded sidebar entries using frozen roof states and owning slot groups.
    static func resolve(
        in group: SessionGroups.Group,
        from plans: FrozenPlans,
        openID: String?,
        expanded: Bool
    ) -> [SessionGroups.Entry] {
        let all = allEntries(in: group, from: plans)
        let base = expanded ? all : applyLimit(all, in: group, openID: openID)
        return collapseSinglePart(base)
    }

    static func hidesSome(in group: SessionGroups.Group, from snapshot: SessionGroups, openID: String?) -> Bool {
        snapshot.hidesEntries(in: group, with: openID)
    }

    static func hidesSome(in group: SessionGroups.Group, from plans: FrozenPlans, openID: String?) -> Bool {
        let all = allEntries(in: group, from: plans)
        return applyLimit(all, in: group, openID: openID).count < all.count
    }

    static func headerTitle(for roof: SessionGroups.PlanRoof) -> String {
        let count = max(roof.totalParts, roof.sessions.count)
        guard count > 1 else { return roof.title }
        return Copy.Screen.labelParts("\(roof.title)", "\(CountWords.number(count))") // words: draft
    }

    private static func collapseSinglePart(_ entries: [SessionGroups.Entry]) -> [SessionGroups.Entry] {
        entries.flatMap { entry -> [SessionGroups.Entry] in
            switch entry {
            case .session:
                return [entry]
            case let .plan(roof):
                if roof.totalParts <= 1 && roof.sessions.count == 1 {
                    return [.session(roof.sessions[0])]
                }
                return [entry]
            }
        }
    }

    private static func applyLimit(
        _ folded: [SessionGroups.Entry],
        in group: SessionGroups.Group,
        openID: String?
    ) -> [SessionGroups.Entry] {
        let limit: Int
        let isProject: Bool
        switch group.kind {
        case .state(.done):
            limit = SessionGroups.fewDone
            isProject = false
        case .project:
            limit = SessionGroups.fewPerProject
            isProject = true
        case .state, .pinned:
            return folded
        }
        guard folded.count > limit else { return folded }
        let keptIDs = Set(folded.prefix(limit).map(\.id))
        return folded.filter { entry in
            if keptIDs.contains(entry.id) { return true }
            switch entry {
            case let .session(session):
                if session.id == openID { return true }
                return isProject && (session.pinned || group.nonDoneIDs.contains(session.id))
            case let .plan(roof):
                if let openID, roof.sessions.contains(where: { $0.id == openID }) { return true }
                return isProject && (roof.state != .done || roof.sessions.contains(where: \.pinned))
            }
        }
    }

    private static func allEntries(in group: SessionGroups.Group, from plans: FrozenPlans) -> [SessionGroups.Entry] {
        var result: [SessionGroups.Entry] = []
        var emitted: Set<String> = []
        for session in group.sessions {
            guard let groupID = session.work?.group?.id, let roof = plans.roofs[groupID] else {
                result.append(.session(session))
                continue
            }
            let visible: Bool
            if case .project = group.kind {
                visible = true
            } else if let ownerID = plans.ownerGroupIDs[groupID] {
                visible = ownerID == group.id
            } else {
                visible = SessionGroups.shouldShow(roof, in: group.kind)
            }
            guard visible else { continue }
            if emitted.insert(groupID).inserted {
                result.append(.plan(roof))
            }
        }
        return result
    }
}

/// Resolves human-readable hand-over transcript copy without attaching latest metadata to older lines.
enum HandOverTranscriptMeta {
    static func latestHandOverMessageID(in messages: [ChatMessage]) -> String? {
        messages.last(where: { $0.wasAsked?.isHandOver == true })?.id
    }

    static func summaryLine(
        asked: Asked,
        handover: Work.Handover?,
        isLatest: Bool,
        agents: [AgentInfo]
    ) -> String {
        guard isLatest, var handover, handover.auto == asked.auto else { return asked.line }
        handover.clean = asked.clean || handover.clean
        return HandOverTranscriptLine.bannerLine(handover: handover, agents: agents)
    }
}

// MARK: - This Mac: routing switches, usage, and stop guards

/// Routing switches shown below agents in `MacOverview`. Zero filled buttons.
struct WorkersSwitchesSection: View {
    @Environment(AppModel.self) private var app

    var body: some View {
        if app.workersSupported, let settings = app.workers?.settings {
            VStack(alignment: .leading, spacing: 0) {
                SwitchRow(
                    title: Copy.Workers.autoHandOver,
                    hasRule: true,
                    isOn: Binding(
                        get: { settings.handOverAuto },
                        set: { next in Task { await app.updateWorkerSwitch(handOverAuto: next) } }
                    )
                )
                .disabled(app.isSavingWorkerSettings || !app.isConnected)
                SwitchRow(
                    title: Copy.Workers.suggestLocal,
                    hasRule: true,
                    isOn: Binding(
                        get: { settings.suggestLocalWhenLow },
                        set: { next in Task { await app.updateWorkerSwitch(suggestLocalWhenLow: next) } }
                    )
                )
                .disabled(app.isSavingWorkerSettings || !app.isConnected)
                Rule()
                if let problem = app.workerSettingsProblem {
                    ProblemLine(text: problem) { app.workerSettingsProblem = nil }
                        .padding(.top, 8)
                }
            }
        }
    }
}

/// 7-day usage and API-equivalent cost summary with project filter and daily drill-down.
struct WorkersUsageSection: View {
    @Environment(AppModel.self) private var app
    @Environment(\.dynamicTypeSize) private var typeSize

    let currentProjectPath: String?
    let onOpenRuns: (String?, String) -> Void

    @State private var expandedAgents: Set<String> = []

    private var entries: [WorkerEntry] {
        (app.workers?.agents ?? []).filter { $0.cost != nil }
    }

    private var hasAnyUsage: Bool {
        entries.contains { entry in
            guard let cost = entry.cost else { return false }
            return cost.tokensIn > 0 || cost.tokensOut > 0 || cost.estimatedUSD != nil
        }
    }

    private var filterLabel: String {
        guard let filtered = app.workersPathFilter, !filtered.isEmpty else {
            return Copy.Screen.labelAllProjects // words: draft
        }
        return PathWords.name(filtered)
    }

    var body: some View {
        if app.workersSupported {
            VStack(alignment: .leading, spacing: 0) {
                header
                    .padding(.bottom, 6)

                if let problem = app.workersProblem {
                    ProblemLine(text: problem) { app.workersProblem = nil }
                        .padding(.bottom, 8)
                }

                if app.isLoadingWorkers && entries.isEmpty {
                    Text(Copy.Workers.loadingUsage)
                        .type(.macRow)
                        .foregroundStyle(HG.muted)
                        .padding(.vertical, 12)
                        .frame(maxWidth: .infinity, alignment: .leading)
                        .overlay(alignment: .top) { Rule() }
                        .overlay(alignment: .bottom) { Rule() }
                } else if !hasAnyUsage {
                    Text(Copy.Workers.noUsageRecorded)
                        .type(.macRow)
                        .foregroundStyle(HG.muted)
                        .fixedSize(horizontal: false, vertical: true)
                        .padding(.vertical, 12)
                        .frame(maxWidth: .infinity, alignment: .leading)
                        .overlay(alignment: .top) { Rule() }
                        .overlay(alignment: .bottom) { Rule() }
                } else {
                    VStack(alignment: .leading, spacing: 0) {
                        ForEach(entries) { entry in
                            usageRow(entry)
                        }
                    }
                    .opacity(app.isLoadingWorkers ? 0.55 : 1)
                    Rule()
                }
            }
        }
    }

    @ViewBuilder
    private var header: some View {
        if typeSize.isAccessibilitySize {
            VStack(alignment: .leading, spacing: 4) {
                MacLabel(Copy.Workers.usageHeading)
                if currentProjectPath != nil { filterButton }
            }
        } else {
            HStack(alignment: .firstTextBaseline, spacing: 12) {
                MacLabel(Copy.Workers.usageHeading)
                if currentProjectPath != nil { filterButton }
            }
        }
    }

    private var filterButton: some View {
        Button(filterLabel) { toggleProjectFilter() }
            .buttonStyle(.macQuiet(HG.accentText))
            .disabled(currentProjectPath == nil || app.isLoadingWorkers || !app.isConnected)
            .fixedSize()
    }

    private func usageRow(_ entry: WorkerEntry) -> some View {
        let cost = entry.cost ?? WorkerCost()
        let isExpanded = expandedAgents.contains(entry.id)
        let title = entry.isLocal ? WorkerLabel.name(of: entry.id, in: app.agents) : entry.name
        let line = cost.line(isLocal: entry.isLocal)

        return VStack(alignment: .leading, spacing: 6) {
            Button {
                if !cost.byDay.isEmpty {
                    if isExpanded { expandedAgents.remove(entry.id) } else { expandedAgents.insert(entry.id) }
                } else {
                    onOpenRuns(entry.id, title)
                }
            } label: {
                if typeSize.isAccessibilitySize {
                    VStack(alignment: .leading, spacing: 2) {
                        Text(verbatim: title).type(.macRowStrong).foregroundStyle(HG.ink)
                        Text(verbatim: line).type(.macNote).foregroundStyle(HG.muted)
                    }
                    .frame(maxWidth: .infinity, alignment: .leading)
                } else {
                    HStack(alignment: .firstTextBaseline, spacing: 12) {
                        Text(verbatim: title)
                            .type(.macRow)
                            .foregroundStyle(HG.ink)
                            .frame(minWidth: 110, alignment: .leading)
                        Text(verbatim: line)
                            .type(.macNote)
                            .foregroundStyle(HG.muted)
                            .lineLimit(2)
                            .frame(maxWidth: .infinity, alignment: .leading)
                        if !cost.byDay.isEmpty {
                            Chevron(direction: isExpanded ? .down : .forward, width: 5, lineWidth: 1.4)
                                .foregroundStyle(HG.dim)
                        }
                    }
                }
            }
            .buttonStyle(.row)

            if isExpanded && !cost.byDay.isEmpty {
                VStack(alignment: .leading, spacing: 4) {
                    ForEach(cost.byDay) { day in
                        HStack(alignment: .firstTextBaseline, spacing: 12) {
                            Text(verbatim: day.day)
                                .type(.macMonoSmall)
                                .foregroundStyle(HG.dim)
                                .frame(minWidth: 96, alignment: .leading)
                            Text(verbatim: Copy.Screen.labelRead("\(WorkerFormatting.tokenCount(day.tokensIn))"))
                                .type(.macMonoSmall)
                                .foregroundStyle(HG.muted)
                            if let usd = day.estimatedUSD {
                                Text(verbatim: entry.isLocal ? "$0" : WorkerFormatting.usd(usd))
                                    .type(.macMonoSmall)
                                    .foregroundStyle(HG.muted)
                            }
                            Spacer(minLength: 0)
                        }
                    }
                    Button(Copy.Screen.labelShowSessions) { onOpenRuns(entry.id, title) } // words: draft
                        .buttonStyle(.macQuiet(HG.accentText, .macNote, height: 24))
                        .padding(.top, 2)
                }
                .padding(.leading, 12)
                .padding(.bottom, 4)
            }
        }
        .padding(.vertical, 10)
        .frame(maxWidth: .infinity, alignment: .leading)
        .overlay(alignment: .top) { Rule() }
    }

    private func toggleProjectFilter() {
        guard let currentProjectPath else { return }
        let next: String? = app.workersPathFilter == nil ? currentProjectPath : nil
        Task { await app.loadWorkers(path: next, days: 7) }
    }
}

/// Summary line for active stop guards with a quiet `Settings` button.
struct WorkersGuardsSection: View {
    @Environment(AppModel.self) private var app
    @Environment(\.dynamicTypeSize) private var typeSize

    let onOpenSettings: () -> Void

    var body: some View {
        if app.workersSupported, let settings = app.workers?.settings {
            VStack(alignment: .leading, spacing: 0) {
                if typeSize.isAccessibilitySize {
                    VStack(alignment: .leading, spacing: 4) {
                        MacLabel(Copy.Workers.stopGuards)
                        settingsButton
                    }
                    .padding(.bottom, 6)
                } else {
                    HStack(alignment: .firstTextBaseline, spacing: 12) {
                        MacLabel(Copy.Workers.stopGuards)
                        settingsButton
                    }
                    .padding(.bottom, 6)
                }
                Text(settings.guards.summaryLine)
                    .type(.macNote)
                    .foregroundStyle(HG.muted)
                    .fixedSize(horizontal: false, vertical: true)
                    .padding(.vertical, 12)
                    .frame(maxWidth: .infinity, alignment: .leading)
                    .overlay(alignment: .top) { Rule() }
                    .overlay(alignment: .bottom) { Rule() }
            }
        }
    }

    private var settingsButton: some View {
        Button(Copy.Screen.labelSettings, action: onOpenSettings) // words: draft
            .buttonStyle(.macQuiet(HG.accentText))
            .disabled(!app.isConnected)
            .fixedSize()
    }
}

// MARK: - Sheets

/// Sheet to edit stop guard bounds and fallback order for `PATCH /api/workers/settings`.
struct GuardSettingsSheet: View {
    @Environment(AppModel.self) private var app
    @Environment(\.dismiss) private var dismiss

    let settings: WorkerSettings

    @State private var draft: GuardSettingsDraft
    @State private var errorMessage: String?
    @State private var isSaving = false

    init(settings: WorkerSettings, availableAgentIDs: [String]) {
        self.settings = settings
        _draft = State(initialValue: GuardSettingsDraft(settings: settings, availableAgentIDs: availableAgentIDs))
    }

    var body: some View {
        let errors = draft.fieldErrors()
        let canSave = !isSaving && draft.isValid && draft.hasChanges(from: settings)

        VStack(alignment: .leading, spacing: 0) {
            Text(Copy.Workers.stopGuards)
                .type(.macTitle)
                .foregroundStyle(HG.ink)
                .accessibilityAddTraits(.isHeader)
                .padding(.bottom, 14)

            ScrollView {
                VStack(alignment: .leading, spacing: 12) {
                    numericField(Copy.Screen.labelSameErrorLimitTo, text: $draft.sameErrorLimit, error: errors["same_error_limit"]) // words: draft
                    numericField(Copy.Screen.labelTurnsWithoutProgressTo, text: $draft.noProgressTurns, error: errors["no_progress_turns"]) // words: draft
                    numericField(Copy.Screen.labelMinimumProgressShareTo, text: $draft.noProgressShare, error: errors["no_progress_share"]) // words: draft
                    numericField(Copy.Screen.labelStallTimeoutSecondsTo, text: $draft.stallSeconds, error: errors["stall_seconds"]) // words: draft
                    numericField(Copy.Screen.labelEmptiedFileMinLinesTo, text: $draft.emptiedMinLines, error: errors["emptied_min_lines"]) // words: draft
                    numericField(Copy.Screen.labelEmptiedFileMinBytesTo, text: $draft.emptiedMinBytes, error: errors["emptied_min_bytes"]) // words: draft
                    numericField(Copy.Screen.labelMinimumFreeDiskGbTo, text: $draft.minFreeDiskGB, error: errors["min_free_disk_gb"]) // words: draft
                    numericField(Copy.Screen.labelMaxDiskDropPerRunGbTo, text: $draft.maxRunDiskDropGB, error: errors["max_run_disk_drop_gb"]) // words: draft

                    if !draft.fallbackOrder.isEmpty || !draft.unrankedAgentIDs.isEmpty {
                        MacLabel(Copy.Screen.labelHandOverOrder).padding(.top, 8) // words: draft
                        VStack(spacing: 0) {
                            ForEach(Array(draft.fallbackOrder.enumerated()), id: \.element) { index, id in
                                HStack(spacing: 10) {
                                    Text(verbatim: WorkerLabel.name(of: id, in: app.agents))
                                        .type(.macRow)
                                        .foregroundStyle(HG.ink)
                                        .frame(maxWidth: .infinity, alignment: .leading)
                                    Button(Copy.Screen.labelUp) { draft.moveFallback(from: index, by: -1) } // words: draft
                                        .buttonStyle(.macQuiet(HG.muted, .macNote, height: 24))
                                        .disabled(index == 0)
                                    Button(Copy.Screen.labelDown) { draft.moveFallback(from: index, by: 1) } // words: draft
                                        .buttonStyle(.macQuiet(HG.muted, .macNote, height: 24))
                                        .disabled(index == draft.fallbackOrder.count - 1)
                                    Button(Copy.Screen.labelRemove) { draft.removeFallback(at: index) } // words: draft
                                        .buttonStyle(.macQuiet(HG.muted, .macNote, height: 24))
                                }
                                .padding(.vertical, 6)
                                .overlay(alignment: .top) { if index > 0 { Rule() } }
                            }
                        }
                        if !draft.unrankedAgentIDs.isEmpty {
                            Text(Copy.Screen.labelNotInOrder).type(.macNote).foregroundStyle(HG.muted).padding(.top, 6) // words: draft
                            VStack(spacing: 0) {
                                ForEach(Array(draft.unrankedAgentIDs.enumerated()), id: \.element) { index, id in
                                    HStack(spacing: 10) {
                                        Text(verbatim: WorkerLabel.name(of: id, in: app.agents))
                                            .type(.macRow)
                                            .foregroundStyle(HG.muted)
                                            .frame(maxWidth: .infinity, alignment: .leading)
                                        Button(Copy.Screen.labelAdd) { draft.addFallback(id) } // words: draft
                                            .buttonStyle(.macQuiet(HG.accentText, .macNote, height: 24))
                                    }
                                    .padding(.vertical, 6)
                                    .overlay(alignment: .top) { if index > 0 { Rule() } }
                                }
                            }
                        }
                    }
                }
            }
            .frame(maxHeight: 380)
            .scrollBounceBehavior(.basedOnSize)

            if let errorMessage {
                ProblemLine(text: errorMessage) { self.errorMessage = nil }
                    .padding(.top, 10)
            }

            HStack(spacing: 10) {
                Spacer()
                Button(Copy.Screen.labelCancel) { dismiss() } // words: draft
                    .buttonStyle(.macPill(isFilled: false))
                    .keyboardShortcut(.cancelAction)
                Button(isSaving ? Copy.Screen.labelSaving : Copy.Screen.labelSave) { save() } // words: draft
                    .buttonStyle(.macPill(isFilled: true))
                    .keyboardShortcut(.defaultAction)
                    .disabled(!canSave)
            }
            .padding(.top, 16)
        }
        .padding(26)
        .frame(width: 480, alignment: .leading)
        .background(HG.raised)
        .preferredColorScheme(.dark)
        .tint(HG.accent)
    }

    private func numericField(_ label: String, text: Binding<String>, error: String?) -> some View {
        VStack(alignment: .leading, spacing: 3) {
            Text(label).type(.macNote).foregroundStyle(HG.muted)
            TextField("", text: text)
                .textFieldStyle(.plain)
                .type(.macMono)
                .foregroundStyle(HG.ink)
                .padding(.horizontal, 10)
                .frame(height: 32)
                .background { RoundedRectangle(cornerRadius: 8).fill(HG.code) }
                .overlay { RoundedRectangle(cornerRadius: 8).strokeBorder(error == nil ? HG.rule : HG.bad, lineWidth: 1) }
                .accessibilityLabel(label)
            if let error {
                Text(error).type(.macNote).foregroundStyle(HG.bad)
            }
        }
    }

    private func save() {
        guard let update = draft.makeUpdate(from: settings), !isSaving else { return }
        isSaving = true
        errorMessage = nil
        Task {
            defer { isSaving = false }
            if let problem = await app.saveWorkerSettings(update) {
                errorMessage = problem
            } else {
                dismiss()
            }
        }
    }
}

/// Paginated drill-down of sessions behind an agent's record or usage number.
struct WorkerRunsSheet: View {
    @Environment(AppModel.self) private var app
    @Environment(\.dismiss) private var dismiss

    let agentID: String?
    let title: String
    let projectPath: String?
    let onOpenSession: (String) -> Void

    @State private var runs: [WorkerRun] = []
    @State private var hasMore = false
    @State private var isLoading = false
    @State private var errorMessage: String?

    var body: some View {
        VStack(alignment: .leading, spacing: 0) {
            Text(title)
                .type(.macTitle)
                .foregroundStyle(HG.ink)
                .accessibilityAddTraits(.isHeader)
                .padding(.bottom, 12)

            if let errorMessage {
                VStack(alignment: .leading, spacing: 8) {
                    ProblemLine(text: errorMessage) { self.errorMessage = nil }
                    Button(Copy.Screen.labelTryAgain) { Task { await load(reset: runs.isEmpty) } } // words: draft
                        .buttonStyle(.macPill(isFilled: false, height: 28))
                }
                .padding(.bottom, 10)
            }

            ScrollView {
                VStack(alignment: .leading, spacing: 0) {
                    if isLoading && runs.isEmpty {
                        Text(Copy.Screen.labelLoadingSessions) // words: draft
                            .type(.macRow)
                            .foregroundStyle(HG.muted)
                            .padding(.vertical, 12)
                    } else if runs.isEmpty && errorMessage == nil {
                        Text(Copy.Workers.noFinishedSessions)
                            .type(.macRow)
                            .foregroundStyle(HG.muted)
                            .padding(.vertical, 12)
                    } else {
                        ForEach(runs) { run in
                            runRow(run)
                        }
                        if hasMore {
                            Button(Copy.Screen.labelShowMore) { Task { await load(reset: false) } } // words: draft
                                .buttonStyle(.macQuiet(HG.accentText))
                                .disabled(isLoading)
                                .padding(.top, 8)
                        }
                    }
                }
                .frame(maxWidth: .infinity, alignment: .leading)
            }
            .frame(maxHeight: 360)
            .scrollBounceBehavior(.basedOnSize)

            HStack {
                Spacer()
                Button(Copy.Screen.labelDone) { dismiss() } // words: draft
                    .buttonStyle(.macPill(isFilled: false))
                    .keyboardShortcut(.cancelAction)
            }
            .padding(.top, 16)
        }
        .padding(26)
        .frame(width: 500, alignment: .leading)
        .background(HG.raised)
        .preferredColorScheme(.dark)
        .tint(HG.accent)
        .task { await load(reset: true) }
    }

    @ViewBuilder
    private func runRow(_ run: WorkerRun) -> some View {
        let meta = runMeta(run)
        if !run.deleted, let sessionID = run.sessionID, !sessionID.isEmpty {
            Button {
                dismiss()
                onOpenSession(sessionID)
            } label: {
                MacRowText(title: run.displayTitle, note: meta)
                    .padding(.vertical, 8)
                    .overlay(alignment: .top) { Rule() }
            }
            .buttonStyle(.row)
        } else {
            MacRowText(title: Copy.Workers.deletedSession, note: meta)
                .padding(.vertical, 8)
                .overlay(alignment: .top) { Rule() }
        }
    }

    private func runMeta(_ run: WorkerRun) -> String? {
        var parts: [String] = []
        if let project = run.project, !project.isEmpty { parts.append(PathWords.name(project)) }
        if let outcome = run.outcome, !outcome.isEmpty { parts.append(outcome) }
        if let minutes = run.minutes { parts.append(Copy.Screen.labelMin("\(Int(max(0, minutes).rounded()))")) }
        if let rounds = run.rounds { parts.append(trPlural("CountWords.round", rounds, "{1} round", "{1} rounds", CountWords.number(rounds))) }
        if let usd = run.estimatedUSD {
            parts.append(run.agentID == Worker.local ? "$0" : WorkerFormatting.usd(usd))
        }
        return parts.isEmpty ? nil : parts.joined(separator: ", ")
    }

    private func load(reset: Bool) async {
        guard !isLoading else { return }
        isLoading = true
        errorMessage = nil
        let offset = reset ? 0 : runs.count
        defer { isLoading = false }
        do {
            let page = try await app.loadWorkerRuns(agent: agentID, path: projectPath, limit: 50, offset: offset)
            if reset {
                runs = page.runs
            } else {
                runs.append(contentsOf: page.runs)
            }
            hasMore = page.hasMore
        } catch {
            if !error.isCancellation {
                errorMessage = error.localizedDescription
            }
        }
    }
}

/// Sheet to start a 2-agent race pinned to the same commit on a Git project.
struct StartRaceSheet: View {
    @Environment(AppModel.self) private var app
    @Environment(\.dismiss) private var dismiss

    let projectPath: String
    let isGitRepo: Bool
    let onStarted: (RaceComparison) -> Void

    @State private var prompt: String
    @State private var first: Worker?
    @State private var second: Worker?
    @State private var isStarting = false
    @State private var errorMessage: String?

    init(
        projectPath: String,
        initialPrompt: String,
        isGitRepo: Bool,
        onStarted: @escaping (RaceComparison) -> Void
    ) {
        self.projectPath = projectPath
        self.isGitRepo = isGitRepo
        self.onStarted = onStarted
        _prompt = State(initialValue: initialPrompt)
    }

    var body: some View {
        let options = RaceDraft.availableWorkers(agents: app.agents, models: app.models)
        let validation = RaceDraft.validationMessage(first: first, second: second, prompt: prompt, isGitRepo: isGitRepo)
        let canStart = !isStarting && RaceDraft.canStart(
            first: first,
            second: second,
            prompt: prompt,
            isGitRepo: isGitRepo,
            workersSupported: app.workersSupported
        )

        VStack(alignment: .leading, spacing: 14) {
            Text(Copy.Workers.startRace)
                .type(.macTitle)
                .foregroundStyle(HG.ink)
                .accessibilityAddTraits(.isHeader)

            if !isGitRepo {
                Text(Copy.Workers.raceNeedsGit)
                    .type(.macRow)
                    .foregroundStyle(HG.bad)
                    .fixedSize(horizontal: false, vertical: true)
            }

            VStack(alignment: .leading, spacing: 4) {
                Text(Copy.Screen.labelTask).type(.macNote).foregroundStyle(HG.muted) // words: draft
                TextField("", text: $prompt, prompt: Text(Copy.Screen.labelDescribeWhatBothAgentsShouldDo).foregroundStyle(HG.dim), axis: .vertical) // words: draft
                    .textFieldStyle(.plain)
                    .lineLimit(2...5)
                    .type(.macRow)
                    .foregroundStyle(HG.ink)
                    .padding(10)
                    .background { RoundedRectangle(cornerRadius: 8).fill(HG.code) }
                    .overlay { RoundedRectangle(cornerRadius: 8).strokeBorder(HG.rule, lineWidth: 1) }
            }

            workerPickerRow(Copy.Screen.labelFirstAgent, selection: $first, options: options) // words: draft
            workerPickerRow(Copy.Screen.labelSecondAgent, selection: $second, options: options) // words: draft

            if let errorMessage {
                ProblemLine(text: errorMessage) { self.errorMessage = nil }
            } else if let validation, isGitRepo {
                Text(validation).type(.macNote).foregroundStyle(HG.muted)
            }

            HStack(spacing: 10) {
                Spacer()
                Button(Copy.Screen.labelCancel) { dismiss() } // words: draft
                    .buttonStyle(.macPill(isFilled: false))
                    .keyboardShortcut(.cancelAction)
                Button(isStarting ? Copy.Screen.labelStartingCopies : Copy.Workers.startRace) { start() } // words: draft
                    .buttonStyle(.macPill(isFilled: true))
                    .keyboardShortcut(.defaultAction)
                    .disabled(!canStart)
            }
            .padding(.top, 6)
        }
        .padding(26)
        .frame(width: 460, alignment: .leading)
        .background(HG.raised)
        .preferredColorScheme(.dark)
        .tint(HG.accent)
        .onAppear {
            if first == nil && second == nil {
                let pair = RaceDraft.defaultPair(from: options)
                first = pair.first
                second = pair.second
            }
        }
    }

    private func workerPickerRow(_ label: String, selection: Binding<Worker?>, options: [Worker]) -> some View {
        HStack(spacing: 12) {
            Text(label).type(.macNote).foregroundStyle(HG.muted).frame(width: 100, alignment: .leading)
            Menu {
                ForEach(options, id: \.self) { option in
                    Button(app.name(option)) { selection.wrappedValue = option }
                }
            } label: {
                HStack(spacing: 6) {
                    Text(selection.wrappedValue.map(app.name) ?? Copy.Screen.labelChoose) // words: draft
                        .type(.macRow)
                        .foregroundStyle(HG.ink)
                    Spacer(minLength: 0)
                    Chevron(direction: .down, width: 7, lineWidth: 1.4)
                        .foregroundStyle(HG.dim)
                }
                .padding(.horizontal, 10)
                .frame(height: 32)
                .background { RoundedRectangle(cornerRadius: 8).fill(HG.code) }
                .overlay { RoundedRectangle(cornerRadius: 8).strokeBorder(HG.rule, lineWidth: 1) }
            }
            .menuStyle(.borderlessButton)
            .menuIndicator(.hidden)
            .disabled(options.isEmpty)
        }
    }

    private func start() {
        guard let first, let second, !isStarting else { return }
        let request = RaceDraft.makeRequest(project: projectPath, prompt: prompt, first: first, second: second)
        isStarting = true
        errorMessage = nil
        Task {
            defer { isStarting = false }
            do {
                let race = try await app.createRace(request)
                dismiss()
                onStarted(race)
            } catch {
                if !error.isCancellation {
                    errorMessage = error.localizedDescription
                }
            }
        }
    }
}

// MARK: - Side panel: Race comparison and split plan

/// Side-by-side race comparison rendered under `Rule()` separators without cards.
struct RacePanelView: View {
    @Environment(AppModel.self) private var app
    @Environment(WindowModel.self) private var window
    @Environment(\.dynamicTypeSize) private var typeSize

    let raceID: String?
    let session: SessionSummary
    let isQuiet: Bool

    @State private var isLoading = false
    @State private var isActing = false
    @State private var errorMessage: String?
    @State private var confirmingRemoveLoser = false
    @State private var watchedRaceID: String?

    private var race: RaceComparison? {
        guard let raceID else { return nil }
        return app.racesByID[raceID]
    }

    var body: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 14) {
                if let errorMessage {
                    ProblemLine(text: errorMessage) { self.errorMessage = nil }
                }

                if let race {
                    raceContent(race)
                } else if isLoading {
                    Text(Copy.Screen.labelCheckingRace) // words: draft
                        .type(.macRow)
                        .foregroundStyle(HG.muted)
                } else if raceID == nil {
                    Text(Copy.Screen.labelNoActiveRaceForThisSession) // words: draft
                        .type(.macRow)
                        .foregroundStyle(HG.muted)
                } else {
                    Button(Copy.Screen.labelTryAgain) { Task { await load() } } // words: draft
                        .buttonStyle(.macPill(isFilled: false, height: 28))
                }
            }
            .padding(20)
            .frame(maxWidth: .infinity, alignment: .leading)
        }
        .task(id: raceID) {
            if let previous = watchedRaceID, previous != raceID {
                app.stopWatchingRace(id: previous)
                watchedRaceID = nil
            }
            guard let raceID else { return }
            watchedRaceID = raceID
            app.watchRace(id: raceID)
            await load()
        }
        .onDisappear {
            if let watchedRaceID {
                app.stopWatchingRace(id: watchedRaceID)
                self.watchedRaceID = nil
            }
        }
        .confirmationDialog(
            Copy.Screen.labelRemoveLosingCopy, // words: draft
            isPresented: $confirmingRemoveLoser,
            titleVisibility: .visible
        ) {
            Button(Copy.Workers.removeOtherCopy, role: .destructive) {
                Task { await removeLoser() }
            }
            Button(Copy.Screen.labelCancel, role: .cancel) {} // words: draft
        } message: {
            Text(Copy.Screen.labelMovesTheLosingCopyOutOfDisk) // words: draft
        }
    }

    @ViewBuilder
    private func raceContent(_ race: RaceComparison) -> some View {
        if let why = race.whyRecommended, !why.isEmpty {
            Text(why)
                .type(.macNote)
                .foregroundStyle(HG.muted)
                .fixedSize(horizontal: false, vertical: true)
        }

        Rule()

        if typeSize.isAccessibilitySize {
            VStack(alignment: .leading, spacing: 16) {
                ForEach(Array(race.entries.prefix(2).enumerated()), id: \.element.id) { index, entry in
                    if index > 0 { Rule() }
                    entryColumn(entry, in: race)
                }
            }
        } else {
            HStack(alignment: .top, spacing: 20) {
                ForEach(Array(race.entries.prefix(2).enumerated()), id: \.element.id) { index, entry in
                    if index > 0 {
                        HG.rule.frame(width: 1).accessibilityHidden(true)
                    }
                    entryColumn(entry, in: race)
                        .frame(maxWidth: .infinity, alignment: .leading)
                }
            }
        }

        Rule()

        if !race.isDecided, let first = race.entries.first {
            let preferred = race.recommendedEntry ?? first
            let winnerName = WorkerLabel.name(of: preferred.agentID, in: app.agents)
            VStack(alignment: .leading, spacing: 8) {
                Button(Copy.Workers.keepRace(winnerName)) {
                    Task { await keep(preferred.sessionID) }
                }
                .buttonStyle(.macPill(isFilled: !isQuiet))
                .disabled(isActing || !app.isConnected)

                ForEach(race.entries.prefix(2).filter { $0.sessionID != preferred.sessionID }) { other in
                    Button(Copy.Workers.keepRace(WorkerLabel.name(of: other.agentID, in: app.agents))) {
                        Task { await keep(other.sessionID) }
                    }
                    .buttonStyle(.macQuiet(HG.accentText))
                    .disabled(isActing || !app.isConnected)
                }
            }
        } else if race.isDecided {
            let hasRemovableLoser = race.entries.contains { $0.sessionID != race.keptSessionID && !$0.copyRemoved }
            if hasRemovableLoser {
                Button(isActing ? Copy.Screen.labelRemovingCopy : Copy.Workers.removeOtherCopy) { // words: draft
                    confirmingRemoveLoser = true
                }
                .buttonStyle(.macQuiet(HG.bad))
                .disabled(isActing || !app.isConnected)
            }
        }
    }

    private func entryColumn(_ entry: RaceComparison.Entry, in race: RaceComparison) -> some View {
        let name = WorkerLabel.name(of: entry.agentID, in: app.agents)
        let isRecommended = entry.sessionID == race.recommendedSessionID
        let isKept = entry.sessionID == race.keptSessionID
        return VStack(alignment: .leading, spacing: 6) {
            Text(verbatim: name)
                .type(.macRowStrong)
                .foregroundStyle(HG.ink)
            if isKept {
                Text(Copy.Screen.labelKept).type(.macNote).foregroundStyle(HG.accentText) // words: draft
            } else if isRecommended {
                Text(Copy.Screen.labelRecommended).type(.macNote).foregroundStyle(HG.muted) // words: draft
            }
            Text(entry.checksLine).type(.macRow).foregroundStyle(entry.checksFailed > 0 ? HG.bad : HG.ink)
            Text(entry.diffLine).type(.macMonoSmall).foregroundStyle(HG.muted)
            if let duration = entry.durationLine {
                Text(duration).type(.macNote).foregroundStyle(HG.muted)
            }
            if let cost = entry.costLine {
                Text(cost).type(.macNote).foregroundStyle(HG.muted)
            }
            if entry.copyRemoved {
                Text(Copy.Workers.copyRemoved).type(.macNote).foregroundStyle(HG.dim)
            } else if entry.sessionID != session.id {
                Button(Copy.Screen.labelOpen) { window.show(entry.sessionID) } // words: draft
                    .buttonStyle(.macQuiet(HG.accentText, .macNote, height: 24))
                    .padding(.top, 2)
            }
        }
    }

    private func load() async {
        guard let raceID, !isLoading else { return }
        isLoading = true
        errorMessage = nil
        defer { isLoading = false }
        do {
            _ = try await app.loadRace(id: raceID)
        } catch {
            if !error.isCancellation { errorMessage = error.localizedDescription }
        }
    }

    private func keep(_ sessionID: String) async {
        guard let raceID, !isActing else { return }
        isActing = true
        errorMessage = nil
        defer { isActing = false }
        do {
            _ = try await app.keepRace(id: raceID, sessionID: sessionID)
        } catch {
            if !error.isCancellation { errorMessage = error.localizedDescription }
        }
    }

    private func removeLoser() async {
        guard let raceID, !isActing else { return }
        isActing = true
        errorMessage = nil
        defer { isActing = false }
        do {
            _ = try await app.removeRaceLoser(id: raceID)
        } catch {
            if !error.isCancellation { errorMessage = error.localizedDescription }
        }
    }
}

/// Split-plan draft review and live group status rendered inside the `Plan` tab.
struct PlanGroupSection: View {
    @Environment(AppModel.self) private var app
    @Environment(WindowModel.self) private var window

    let session: SessionSummary
    let steps: [PlanStep]
    let groupRef: Work.Group?
    let isGitRepo: Bool
    let isQuiet: Bool

    @State private var draft: GroupSummary?
    @State private var draftEdited = false
    @State private var isWorking = false
    @State private var errorMessage: String?

    private var liveGroup: GroupSummary? {
        guard let groupRef else { return nil }
        return app.group(id: groupRef.id)
    }

    var body: some View {
        if app.workersSupported {
            VStack(alignment: .leading, spacing: 12) {
                Rule()
                    .padding(.top, 4)

                if let errorMessage {
                    ProblemLine(text: errorMessage) { self.errorMessage = nil }
                }

                if let live = liveGroup {
                    liveView(live)
                } else if let groupRef {
                    Text(groupRef.title.isEmpty ? Copy.Screen.labelLoadingParts : groupRef.title) // words: draft
                        .type(.macRow)
                        .foregroundStyle(HG.muted)
                } else if let currentDraft = draft {
                    draftView(currentDraft)
                } else if steps.count >= 2 {
                    Button(isWorking ? Copy.Screen.labelDraftingParts : Copy.Workers.splitPlan) { propose() } // words: draft
                        .buttonStyle(.macQuiet(HG.accentText))
                        .disabled(isWorking || !app.isConnected)
                }
            }
            .padding(.top, 12)
            .task(id: groupRef?.id) {
                guard let id = groupRef?.id else { return }
                await loadLive(id)
            }
        }
    }

    private func draftView(_ current: GroupSummary) -> some View {
        let readyIDs = Set(app.agents.filter { $0.state == .ready }.map(\.id))
        let hasLocal = app.models.contains { $0.loaded || $0.fitsInMemory }
        let validation = SplitPlanPolicy.validationMessage(
            group: current,
            readyAgentIDs: readyIDs,
            hasReadyLocalModel: hasLocal
        )
        let titleByID = Dictionary(uniqueKeysWithValues: current.parts.map { ($0.id, $0.title) })
        let agentOptions: [String] = Array(readyIDs).sorted() + (hasLocal ? [Worker.local] : [])

        return VStack(alignment: .leading, spacing: 10) {
            MacLabel(current.title.isEmpty ? Copy.Workers.splitPlan : current.title)

            ForEach(Array(current.parts.enumerated()), id: \.element.id) { index, part in
                VStack(alignment: .leading, spacing: 4) {
                    Text(part.title).type(.macRowStrong).foregroundStyle(HG.ink)
                    if !part.touches.isEmpty {
                        Text(part.touches.joined(separator: ", "))
                            .type(.macMonoSmall)
                            .foregroundStyle(HG.dim)
                            .lineLimit(2)
                    }
                    if !part.after.isEmpty {
                        let names = part.after.map { titleByID[$0] ?? $0 }.joined(separator: ", ")
                        Text(Copy.Screen.labelAfter("\(names)")).type(.macNote).foregroundStyle(HG.muted) // words: draft
                    }
                    Menu {
                        ForEach(agentOptions, id: \.self) { agentID in
                            Button(WorkerLabel.name(of: agentID, in: app.agents)) {
                                guard let currentParts = draft?.parts, currentParts.indices.contains(index),
                                      currentParts[index].agentID != agentID else { return }
                                draft?.parts[index] = SplitPlanPolicy.assigningAgent(agentID, to: currentParts[index])
                                draftEdited = true
                            }
                        }
                    } label: {
                        HStack(spacing: 4) {
                            Text(WorkerLabel.name(of: part.agentID, in: app.agents))
                            Chevron(direction: .down, width: 6, lineWidth: 1.3)
                        }
                    }
                    .menuStyle(.borderlessButton)
                    .menuIndicator(.hidden)
                    .foregroundStyle(HG.accentText)
                    .type(.macNote)
                }
                .padding(.vertical, 6)
                .overlay(alignment: .top) { if index > 0 { Rule() } }
            }

            if let validation {
                Text(validation).type(.macNote).foregroundStyle(HG.bad)
            }

            HStack(spacing: 12) {
                Button(Copy.Workers.startParts(current.parts.count)) {
                    Task { await start(current) }
                }
                .buttonStyle(.macPill(isFilled: !isQuiet))
                .disabled(isWorking || validation != nil || !app.isConnected)

                Button(Copy.Screen.labelCancel) { // words: draft
                    draft = nil
                    draftEdited = false
                    errorMessage = nil
                }
                .buttonStyle(.macQuiet())
                .disabled(isWorking)
            }
            .padding(.top, 4)
        }
    }

    private func liveView(_ group: GroupSummary) -> some View {
        let titleByID = Dictionary(uniqueKeysWithValues: group.parts.map { ($0.id, $0.title) })
        return VStack(alignment: .leading, spacing: 10) {
            MacLabel(group.title.isEmpty ? Copy.Workers.splitPlan : group.title)
            if !group.line.isEmpty {
                Text(group.line).type(.macNote).foregroundStyle(HG.muted)
            }
            ForEach(Array(group.parts.enumerated()), id: \.element.id) { index, part in
                HStack(alignment: .top, spacing: 10) {
                    StatusMark(kind: SplitPlanPolicy.partMark(for: part.stage), size: 12)
                        .padding(.top, 3)
                    VStack(alignment: .leading, spacing: 2) {
                        Text(part.title).type(.macRow).foregroundStyle(HG.ink)
                        if !part.after.isEmpty {
                            let names = part.after.map { titleByID[$0] ?? $0 }.joined(separator: ", ")
                            Text(Copy.Screen.labelAfter("\(names)")).type(.macNote).foregroundStyle(HG.dim) // words: draft
                        }
                        if !part.touches.isEmpty {
                            Text(part.touches.joined(separator: ", "))
                                .type(.macMonoSmall)
                                .foregroundStyle(HG.dim)
                                .lineLimit(1)
                        }
                    }
                    Spacer(minLength: 0)
                    if let partSessionID = part.sessionID, partSessionID != session.id {
                        Button(Copy.Screen.labelOpen) { window.show(partSessionID) } // words: draft
                            .buttonStyle(.macQuiet(HG.accentText, .macNote, height: 24))
                    }
                }
                .padding(.vertical, 6)
                .overlay(alignment: .top) { if index > 0 { Rule() } }
            }

            if SplitPlanPolicy.canLand(group: group) {
                Button(isWorking ? Copy.Screen.labelMerging : Copy.Workers.mergeInto(group.displayTarget)) { // words: draft
                    Task { await land(group.id) }
                }
                .buttonStyle(.macPill(isFilled: !isQuiet))
                .disabled(isWorking || !app.isConnected)
                .padding(.top, 4)
            }
        }
    }

    private func propose() {
        guard isGitRepo else {
            errorMessage = Copy.Workers.splitNeedsGit
            return
        }
        guard !isWorking else { return }
        isWorking = true
        errorMessage = nil
        Task {
            defer { isWorking = false }
            do {
                let proposed = try await app.proposeGroup(
                    GroupProposeRequest(
                        sessionID: session.id,
                        project: session.effectiveProjectPath,
                        planSteps: steps
                    )
                )
                draft = proposed
                draftEdited = false
            } catch {
                if !error.isCancellation { errorMessage = error.localizedDescription }
            }
        }
    }

    private func start(_ current: GroupSummary) async {
        guard !isWorking else { return }
        isWorking = true
        errorMessage = nil
        defer { isWorking = false }
        do {
            if draftEdited {
                _ = try await app.updateGroup(id: current.id, GroupPatchRequest(title: current.title, parts: current.parts))
            }
            _ = try await app.startGroup(id: current.id)
            draft = nil
            draftEdited = false
        } catch {
            if !error.isCancellation { errorMessage = error.localizedDescription }
        }
    }

    private func land(_ id: String) async {
        guard !isWorking else { return }
        isWorking = true
        errorMessage = nil
        defer { isWorking = false }
        do {
            _ = try await app.landGroup(id: id)
        } catch {
            if !error.isCancellation { errorMessage = error.localizedDescription }
        }
    }

    private func loadLive(_ id: String) async {
        do {
            _ = try await app.loadGroup(id: id)
        } catch {
            if !error.isCancellation { errorMessage = error.localizedDescription }
        }
    }
}

// MARK: - Conversation transcript hand-over line and Sidebar group roof

/// Quiet expandable transcript line representing an agent hand-over brief.
struct HandOverLine: View {
    let message: ChatMessage
    let asked: Asked
    let handover: Work.Handover?
    let isLatest: Bool
    let agents: [AgentInfo]

    @State private var isExpanded = false

    var body: some View {
        let line = HandOverTranscriptMeta.summaryLine(
            asked: asked,
            handover: handover,
            isLatest: isLatest,
            agents: agents
        )
        VStack(alignment: .leading, spacing: 6) {
            Button { isExpanded.toggle() } label: {
                HStack(alignment: .firstTextBaseline, spacing: 8) {
                    Text(line)
                        .type(.macNote)
                        .foregroundStyle(HG.muted)
                        .multilineTextAlignment(.leading)
                        .frame(maxWidth: .infinity, alignment: .leading)
                    if !message.content.isEmpty {
                        Chevron(direction: isExpanded ? .down : .forward, width: 5, lineWidth: 1.3)
                            .foregroundStyle(HG.dim)
                    }
                }
            }
            .buttonStyle(.row)
            .accessibilityHint(isExpanded ? Copy.Asked.closes : Copy.Asked.opens)

            if isExpanded && !message.content.isEmpty {
                Text(verbatim: message.content)
                    .type(.macMonoSmall)
                    .foregroundStyle(HG.dim)
                    .textSelection(.enabled)
                    .padding(10)
                    .frame(maxWidth: .infinity, alignment: .leading)
                    .background { RoundedRectangle(cornerRadius: 8).fill(HG.code) }
            }
        }
        .padding(.vertical, 6)
        .overlay(alignment: .top) { Rule() }
        .overlay(alignment: .bottom) { Rule() }
    }
}

/// Foldable sidebar roof row for a split plan group.
struct PlanGroupRow: View {
    let roof: SessionGroups.PlanRoof
    let summary: String
    let isExpanded: Bool
    let onToggle: () -> Void

    @State private var isOver = false

    var body: some View {
        Button(action: onToggle) {
            HStack(alignment: .firstTextBaseline, spacing: 11) {
                StatusMark(kind: SplitPlanPolicy.stateMark(for: roof.state), size: 13)
                    .alignmentGuide(.firstTextBaseline) { $0[.bottom] - 1.5 }
                VStack(alignment: .leading, spacing: 1) {
                    Text(FoldedPlanEntries.headerTitle(for: roof))
                        .type(.macRow)
                        .foregroundStyle(HG.ink)
                        .lineLimit(1)
                        .truncationMode(.tail)
                    if !summary.isEmpty {
                        Text(summary)
                            .type(.macNote)
                            .foregroundStyle(HG.muted)
                            .lineLimit(2)
                    }
                }
                .frame(maxWidth: .infinity, alignment: .leading)
                Chevron(direction: isExpanded ? .down : .forward, width: 5, lineWidth: 1.3)
                    .foregroundStyle(HG.dim)
            }
            .padding(.horizontal, 10)
            .padding(.vertical, 6)
            .frame(minHeight: 48)
            .background { RoundedRectangle(cornerRadius: 9).fill(isOver ? HG.raised : .clear) }
        }
        .buttonStyle(.row)
        .onHover { isOver = $0 }
        .accessibilityElement(children: .combine)
        .accessibilityHint(isExpanded ? Copy.Screen.labelHidesParts : Copy.Screen.labelShowsParts) // words: draft
    }
}
