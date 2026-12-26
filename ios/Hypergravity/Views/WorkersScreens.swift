import SwiftUI

// MARK: - Live /ws/events controller (with polling fallback over relay)

@MainActor
final class WorkersEventsController: ObservableObject {
    @Published private(set) var groupsByID: [String: GroupSummary] = [:]
    @Published private(set) var racesByID: [String: RaceComparison] = [:]
    private(set) var groupsRevision: [String: UInt64] = [:]
    private(set) var racesRevision: [String: UInt64] = [:]

    private var socket: EventsSocket?
    private weak var boundClient: APIClient?
    private var boundPairingGeneration: Int?
    private var boundNetworkGeneration: Int?

    func attach(
        client: APIClient?,
        pairingGeneration: Int,
        networkGeneration: Int,
        isActive: Bool,
        openRaceID: String? = nil
    ) {
        guard isActive, let client else {
            stop()
            return
        }
        let clientChanged = boundClient !== client || boundPairingGeneration != pairingGeneration
        let networkChanged = boundNetworkGeneration != networkGeneration
        if clientChanged {
            groupsByID = [:]
            racesByID = [:]
            groupsRevision = [:]
            racesRevision = [:]
        }
        if clientChanged || networkChanged || socket == nil {
            socket?.clearCallbacks()
            socket?.stop()
            let next = EventsSocket(client: client)
            next.openRaceID = openRaceID
            if !groupsByID.isEmpty { next.seed(groups: Array(groupsByID.values)) }
            for race in racesByID.values { next.seed(race: race) }
            next.onGroupUpdated = { [weak self] update in
                guard let self else { return }
                self.groupsRevision[update.id, default: 0] &+= 1
                if let existing = self.groupsByID[update.id] {
                    self.groupsByID[update.id] = existing.merging(update)
                } else {
                    self.groupsByID[update.id] = update
                }
            }
            next.onRaceUpdated = { [weak self] update in
                guard let self else { return }
                self.racesRevision[update.id, default: 0] &+= 1
                if let existing = self.racesByID[update.id] {
                    self.racesByID[update.id] = existing.merging(update)
                } else {
                    self.racesByID[update.id] = update
                }
            }
            boundClient = client
            boundPairingGeneration = pairingGeneration
            boundNetworkGeneration = networkGeneration
            socket = next
            next.start()
        } else if let socket, socket.openRaceID != openRaceID {
            socket.openRaceID = openRaceID
        }
    }

    func stop() {
        socket?.clearCallbacks()
        socket?.stop()
        socket = nil
        boundNetworkGeneration = nil
    }

    func seed(group: GroupSummary) {
        if let existing = groupsByID[group.id] {
            groupsByID[group.id] = GroupViewState.merge(existing, with: group)
        } else {
            groupsByID[group.id] = group
        }
        socket?.seed(groups: Array(groupsByID.values))
    }

    func seed(race: RaceComparison) {
        if let existing = racesByID[race.id] {
            racesByID[race.id] = existing.merging(race)
        } else {
            racesByID[race.id] = race
        }
        socket?.seed(race: race)
    }
}

// MARK: - Read-only switch row for Mac-owned routing defaults

struct WorkersReadOnlySwitchRow: View {
    let title: String
    var isOn: Bool = false
    var note: String?
    var hasRule = true

    var body: some View {
        let stateWord = isOn ? Copy.Workers.readOnlyOn : Copy.Workers.readOnlyOff
        HStack(spacing: 16) {
            RowText(title: title, note: note)
            ZStack(alignment: isOn ? .trailing : .leading) {
                Capsule()
                    .fill(isOn ? HG.accentSoft : .clear)
                    .overlay {
                        if !isOn { Capsule().strokeBorder(HG.dim, lineWidth: 1.5) }
                    }
                Circle()
                    .fill(isOn ? HG.accent : HG.dim)
                    .frame(width: 20, height: 20)
                    .padding(5)
            }
            .frame(width: 52, height: 30)
            .accessibilityHidden(true)
        }
        .padding(.vertical, 10)
        .frame(minHeight: 54)
        .overlay(alignment: .top) { if hasRule { Rule() } }
        .accessibilityElement(children: .combine)
        .accessibilityLabel(title)
        .accessibilityValue(stateWord)
        .accessibilityHint(Copy.Workers.changeDefaultsOnMac)
    }
}

// MARK: - Hand-over transcript and status lines

struct HandOverMessageRow: View {
    let message: ChatMessage
    let handover: Work.Handover?
    let isLatestHandOver: Bool
    let agents: [AgentInfo]

    @State private var isExpanded = false

    var body: some View {
        let line = HandOverTranscriptLine.line(
            for: message,
            handover: handover,
            isLatestHandOver: isLatestHandOver,
            agents: agents,
            device: .phone
        )
        let hasBrief = !message.content.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty
        VStack(alignment: .leading, spacing: 8) {
            Button {
                if hasBrief { isExpanded.toggle() }
            } label: {
                HStack(alignment: .firstTextBaseline, spacing: 8) {
                    Text(line)
                        .type(.label)
                        .foregroundStyle(HG.muted)
                        .fixedSize(horizontal: false, vertical: true)
                        .frame(maxWidth: .infinity, alignment: .leading)
                    if hasBrief {
                        Chevron(direction: isExpanded ? .up : .down, width: 7, lineWidth: 1.4)
                            .foregroundStyle(HG.dim)
                    }
                }
                .padding(.vertical, 6)
                .frame(minHeight: 36)
                .contentShape(Rectangle())
            }
            .buttonStyle(.row)
            .disabled(!hasBrief)
            .accessibilityElement(children: .combine)
            .accessibilityHint(hasBrief ? (isExpanded ? Copy.Asked.closes : Copy.Asked.opens) : "")

            if isExpanded && hasBrief {
                Text(verbatim: message.content)
                    .type(.monoSmall)
                    .foregroundStyle(HG.muted)
                    .textSelection(.enabled)
                    .fixedSize(horizontal: false, vertical: true)
                    .frame(maxWidth: .infinity, alignment: .leading)
                    .padding(.horizontal, 12)
                    .padding(.vertical, 10)
                    .background { RoundedRectangle(cornerRadius: Space.cardRadius).fill(HG.raised) }
            }
        }
        .overlay(alignment: .top) { Rule() }
        .overlay(alignment: .bottom) { Rule() }
    }
}

struct HandOverNoticeLine: View {
    let handover: Work.Handover
    let agents: [AgentInfo]

    var body: some View {
        let line = HandOverTranscriptLine.bannerLine(handover: handover, agents: agents, device: .phone)
        Text(line)
            .type(.label)
            .foregroundStyle(HG.muted)
            .fixedSize(horizontal: false, vertical: true)
            .padding(.horizontal, Space.side)
            .padding(.vertical, 8)
            .frame(maxWidth: ScreenWidth.column, alignment: .leading)
            .frame(maxWidth: .infinity)
            .overlay(alignment: .bottom) { Rule() }
    }
}

struct HandingOverBanner: View {
    let targetName: String
    let step: String?

    var body: some View {
        HStack(spacing: 10) {
            StatusMark(kind: .working, size: 12)
            Text(Copy.Workers.handingOver(to: targetName, step: step))
                .type(.label)
                .foregroundStyle(HG.muted)
                .fixedSize(horizontal: false, vertical: true)
                .frame(maxWidth: .infinity, alignment: .leading)
        }
        .padding(.horizontal, Space.side)
        .padding(.vertical, 8)
        .frame(maxWidth: ScreenWidth.column, alignment: .leading)
        .frame(maxWidth: .infinity)
        .overlay(alignment: .bottom) { Rule() }
    }
}

// MARK: - Sheet host shared by HomeScreen, ChatScreen, and WorkScreen

struct WorkersSheetHost: View {
    let target: WorkersSheetTarget
    var chat: ChatModel?

    @EnvironmentObject private var appState: AppState
    @EnvironmentObject private var tipJar: TipJarManager
    @EnvironmentObject private var navigator: Navigator

    var body: some View {
        switch target {
        case let .race(id, _):
            RaceSheetView(raceID: id)
                .environmentObject(appState)
                .environmentObject(tipJar)
                .environmentObject(navigator)
        case let .startRace(project, defaultAgentID, isGitRepo):
            StartRaceSheetView(project: project, defaultAgentID: defaultAgentID, isGitRepo: isGitRepo) { started in
                navigator.openWorkersSheet(.race(id: started.id, sessionID: chat?.session.id))
            }
            .environmentObject(appState)
            .environmentObject(tipJar)
            .environmentObject(navigator)
        case let .group(id, _):
            GroupSheetView(groupID: id)
                .environmentObject(appState)
                .environmentObject(tipJar)
                .environmentObject(navigator)
        case let .splitPlan(sessionID, project, isGitRepo):
            SplitPlanSheetView(
                sessionID: sessionID,
                project: project,
                isGitRepo: isGitRepo,
                planSteps: chat.map { $0.socket.planSteps.isEmpty ? $0.session.planSteps : $0.socket.planSteps } ?? []
            )
            .environmentObject(appState)
            .environmentObject(tipJar)
            .environmentObject(navigator)
        case let .workerRuns(agentID, agentName, path):
            WorkerRunsSheetView(agentID: agentID, agentName: agentName, path: path)
                .environmentObject(appState)
                .environmentObject(tipJar)
                .environmentObject(navigator)
        }
    }
}

// MARK: - Worker runs drill-down sheet

struct WorkerRunsSheetView: View {
    let agentID: String?
    let agentName: String
    let path: String?

    @EnvironmentObject private var appState: AppState
    @EnvironmentObject private var tipJar: TipJarManager
    @EnvironmentObject private var navigator: Navigator
    @Environment(\.dismiss) private var dismiss

    @State private var runs: [WorkerRun] = []
    @State private var hasMore = false
    @State private var isLoading = false
    @State private var isUnsupported = false
    @State private var problem: String?
    @State private var generation: UInt64 = 0

    private static let pageSize = 50

    var body: some View {
        VStack(spacing: 0) {
            ScreenHead(title: agentName, onBack: { dismiss() })
            ScreenPage {
                VStack(alignment: .leading, spacing: 0) {
                    if let problem {
                        NoticeLine(text: problem, isProblem: true) { self.problem = nil }
                            .padding(.bottom, 12)
                    }
                    if isUnsupported {
                        NoteBox(text: Copy.Workers.runsUnavailable)
                            .padding(.top, 8)
                    } else if isLoading && runs.isEmpty {
                        HStack(spacing: 12) {
                            StatusMark(kind: .working, size: 14)
                            Text(Copy.Workers.loadingUsage)
                                .type(.small)
                                .foregroundStyle(HG.muted)
                        }
                        .frame(maxWidth: .infinity, minHeight: 54, alignment: .leading)
                    } else if runs.isEmpty {
                        VStack(alignment: .leading, spacing: 14) {
                            Text(Copy.Workers.noFinishedSessions)
                                .type(.small)
                                .foregroundStyle(HG.muted)
                            if problem != nil {
                                Button(Copy.Workers.tryAgain) {
                                    Task { await load(reset: true) }
                                }
                                .buttonStyle(.pill(.outlined))
                            }
                        }
                        .padding(.vertical, 14)
                    } else {
                        LazyVStack(alignment: .leading, spacing: 0) {
                            ForEach(Array(runs.enumerated()), id: \.element.id) { index, run in
                                runRow(run, hasRule: index > 0)
                            }
                            Rule()
                        }
                        if hasMore {
                            Button(isLoading ? Copy.Workers.loadingUsage : Copy.Workers.showMore) {
                                Task { await load(reset: false) }
                            }
                            .buttonStyle(.quiet(HG.accentText, .small, alignment: .leading))
                            .disabled(isLoading)
                            .padding(.top, 8)
                        }
                    }
                }
                .padding(.horizontal, Space.side)
                .padding(.top, 8)
            }
        }
        .screen()
        .presentationDetents([.medium, .large])
        .presentationDragIndicator(.visible)
        .presentationBackground(HG.background)
        .preferredColorScheme(.dark)
        .task(id: "\(appState.pairingGeneration)-\(agentID ?? "")-\(path ?? "")") {
            await load(reset: true)
        }
    }

    @ViewBuilder
    private func runRow(_ run: WorkerRun, hasRule: Bool) -> some View {
        let meta = runMeta(run)
        if !run.deleted, let sessionID = run.sessionID, !sessionID.isEmpty {
            Button {
                navigator.closeWorkersSheet()
                dismiss()
                navigator.openSession(id: sessionID, in: appState, tipJar: tipJar)
            } label: {
                LinkRowLabel(title: run.displayTitle, note: meta.isEmpty ? nil : meta, minHeight: 56, hasRule: hasRule)
            }
            .buttonStyle(.row)
            .accessibilityElement(children: .combine)
            .accessibilityAddTraits(.isButton)
        } else {
            LinkRowLabel(
                title: run.displayTitle,
                note: meta.isEmpty ? nil : meta,
                minHeight: 56,
                titleColor: HG.muted,
                hasRule: hasRule,
                hasArrow: false
            )
            .accessibilityElement(children: .combine)
        }
    }

    private func runMeta(_ run: WorkerRun) -> String {
        var parts: [String] = []
        if let project = run.project, !project.isEmpty { parts.append(PathWords.name(project)) }
        if let outcome = run.outcome, !outcome.isEmpty { parts.append(Copy.Workers.stageLabel(outcome)) }
        if let minutes = run.minutes { parts.append(Copy.Screen.labelMin("\(Int(max(0, minutes).rounded()))")) }
        if let rounds = run.rounds, rounds > 0 { parts.append(trPlural("CountWords.round", rounds, "{1} round", "{1} rounds", CountWords.number(rounds))) }
        if let usd = run.estimatedUSD { parts.append(Copy.Screen.labelEst("\(WorkerFormatting.usd(usd))")) }
        if let at = run.at, !at.isEmpty { parts.append(TimestampFormatter.short(at)) }
        return parts.joined(separator: ", ")
    }

    private func load(reset: Bool) async {
        guard let client = appState.apiClient else { return }
        let expectedGeneration = appState.pairingGeneration
        generation &+= 1
        let token = generation
        isLoading = true
        defer { if token == generation { isLoading = false } }
        let offset = reset ? 0 : runs.count
        do {
            let reply = try await client.fetchWorkerRuns(
                agent: agentID,
                path: path,
                limit: Self.pageSize,
                offset: offset
            )
            guard !Task.isCancelled,
                  appState.pairingGeneration == expectedGeneration,
                  appState.apiClient === client,
                  token == generation else { return }
            isUnsupported = false
            problem = nil
            runs = reset ? reply.runs : runs + reply.runs
            hasMore = reply.hasMore
        } catch let error as APIError where error.statusCode == 404 || error.statusCode == 405 {
            guard appState.pairingGeneration == expectedGeneration,
                  appState.apiClient === client,
                  token == generation else { return }
            isUnsupported = true
            problem = nil
        } catch {
            guard !error.isCancellation,
                  appState.pairingGeneration == expectedGeneration,
                  appState.apiClient === client,
                  token == generation else { return }
            problem = appState.message(for: error) ?? error.localizedDescription
        }
    }
}

// MARK: - Race comparison, sheet, screen, and start sheet

struct RaceSheetView: View {
    let raceID: String

    @EnvironmentObject private var appState: AppState
    @EnvironmentObject private var tipJar: TipJarManager
    @EnvironmentObject private var navigator: Navigator
    @Environment(\.dismiss) private var dismiss

    var body: some View {
        VStack(spacing: 0) {
            ScreenHead(title: Copy.Workers.raceHeading, onBack: { dismiss() })
            RaceComparisonView(raceID: raceID, isActive: true) { sessionID in
                navigator.closeWorkersSheet()
                dismiss()
                navigator.openSession(id: sessionID, in: appState, tipJar: tipJar)
            }
        }
        .screen()
        .presentationDetents([.medium, .large])
        .presentationDragIndicator(.visible)
        .presentationBackground(HG.background)
        .preferredColorScheme(.dark)
    }
}

struct RaceScreen: View {
    let raceID: String

    @EnvironmentObject private var appState: AppState
    @EnvironmentObject private var tipJar: TipJarManager
    @EnvironmentObject private var navigator: Navigator

    var body: some View {
        VStack(spacing: 0) {
            ScreenHead(title: Copy.Workers.raceHeading)
            RaceComparisonView(raceID: raceID, isActive: navigator.path.last == .race(raceID)) { sessionID in
                navigator.openSession(id: sessionID, in: appState, tipJar: tipJar)
            }
        }
        .screen()
    }
}

struct RaceComparisonView: View {
    let raceID: String
    var isActive = true
    var isQuiet = false
    var onOpenSession: ((String) -> Void)?

    @EnvironmentObject private var appState: AppState
    @Environment(\.scenePhase) private var scenePhase
    @Environment(\.dynamicTypeSize) private var typeSize
    @StateObject private var events = WorkersEventsController()

    @State private var race: RaceComparison?
    @State private var isLoading = false
    @State private var isBusy = false
    @State private var isUnsupported = false
    @State private var problem: String?
    @State private var confirmingLoser = false
    @State private var generation: UInt64 = 0

    private var isReachable: Bool { appState.isConnected || appState.connectionIssue == nil }

    var body: some View {
        Group {
            if isUnsupported {
                ScreenPage {
                    NoteBox(text: Copy.Workers.racesUnavailable)
                        .padding(.horizontal, Space.side)
                        .padding(.top, 16)
                }
            } else if let issue = appState.connectionIssue, !appState.isConnected, race == nil {
                OutOfReach(issue: issue)
            } else if let race {
                loadedContent(race)
            } else if isLoading {
                ScreenPage {
                    HStack(spacing: 12) {
                        TurningArc(size: 14, lineWidth: 1.8)
                        Text(Copy.Workers.loadingRace)
                            .type(.small)
                            .foregroundStyle(HG.muted)
                    }
                    .frame(maxWidth: .infinity, alignment: .leading)
                    .padding(.horizontal, Space.side)
                    .padding(.top, 16)
                }
            } else {
                ScreenPage {
                    VStack(alignment: .leading, spacing: 14) {
                        if let problem {
                            ProblemText(problem)
                        } else {
                            Text(Copy.Workers.racesUnavailable)
                                .type(.small)
                                .foregroundStyle(HG.muted)
                        }
                    }
                    .padding(.horizontal, Space.side)
                    .padding(.top, 16)
                } bottom: {
                    if problem != nil {
                        Button(Copy.Workers.tryAgain) { Task { await load() } }
                            .buttonStyle(.pill(.outlined))
                    }
                }
            }
        }
        .task(id: "\(isActive && scenePhase == .active)-\(appState.pairingGeneration)-\(raceID)") {
            let live = isActive && scenePhase == .active
            events.attach(
                client: appState.apiClient,
                pairingGeneration: appState.pairingGeneration,
                networkGeneration: appState.networkGeneration,
                isActive: live,
                openRaceID: raceID
            )
            if live { await load() }
        }
        .onChange(of: events.racesByID[raceID]) { _, update in
            guard let update else { return }
            let result = RaceViewState.applySocketUpdate(
                update,
                current: race,
                isLoading: isLoading,
                isBusy: isBusy,
                isUnsupported: isUnsupported,
                hasProblem: problem != nil
            )
            if result.cancelsInFlightLoad {
                generation &+= 1
                isLoading = false
            }
            if let next = result.race, next != race {
                race = next
            }
            if result.shouldReload {
                Task { await load(allowFollowUp: false) }
            }
        }
        .onDisappear { events.stop() }
        .confirmationDialog(
            Copy.Workers.removeLoserTitle,
            isPresented: $confirmingLoser,
            titleVisibility: .visible
        ) {
            Button(Copy.Workers.removeLoserConfirm, role: .destructive) {
                Task { await removeLoser() }
            }
            Button(Copy.Workers.cancel, role: .cancel) {}
        } message: {
            Text(Copy.Workers.removeLoserNote)
        }
    }

    private func loadedContent(_ race: RaceComparison) -> some View {
        let primary = RaceViewState.primaryKeepEntry(in: race)
        let secondary = RaceViewState.secondaryKeepEntries(in: race)
        let loser = RaceViewState.removableLoser(in: race)
        let stackColumns = RaceViewState.shouldStackColumns(
            entryCount: race.entries.count,
            isAccessibilitySize: typeSize.isAccessibilitySize
        )

        return ScreenPage {
            VStack(alignment: .leading, spacing: 0) {
                if !isReachable {
                    NoteBox(text: Copy.Project.offlineNote)
                        .padding(.bottom, 12)
                }
                if let problem {
                    NoticeLine(text: problem, isProblem: true) { self.problem = nil }
                        .padding(.bottom, 12)
                }
                if let why = race.whyRecommended, !why.isEmpty {
                    Text(why)
                        .type(.small)
                        .foregroundStyle(HG.muted)
                        .fixedSize(horizontal: false, vertical: true)
                        .padding(.bottom, 14)
                }
                Rule()
                if stackColumns {
                    VStack(alignment: .leading, spacing: 0) {
                        ForEach(Array(race.entries.enumerated()), id: \.element.id) { index, entry in
                            entryColumn(entry, race: race)
                                .padding(.vertical, 14)
                            if index < race.entries.count - 1 { Rule() }
                        }
                    }
                } else {
                    HStack(alignment: .top, spacing: 18) {
                        ForEach(race.entries) { entry in
                            entryColumn(entry, race: race)
                                .frame(maxWidth: .infinity, alignment: .leading)
                                .padding(.vertical, 14)
                        }
                    }
                }
                Rule()
            }
            .padding(.horizontal, Space.side)
            .padding(.top, 12)
            .opacity(isReachable ? 1 : 0.6)
        } bottom: {
            VStack(spacing: 10) {
                if let primary {
                    let name = RaceViewState.displayName(for: primary.agentID, in: appState.agents, device: .phone)
                    Button(Copy.Workers.keepRace(name)) {
                        Task { await keep(sessionID: primary.sessionID) }
                    }
                    .buttonStyle(.pill(isQuiet ? .outlined : .filled))
                    .disabled(isBusy || !isReachable)
                }
                ForEach(secondary) { entry in
                    let name = RaceViewState.displayName(for: entry.agentID, in: appState.agents, device: .phone)
                    Button(Copy.Workers.keepRace(name)) {
                        Task { await keep(sessionID: entry.sessionID) }
                    }
                    .buttonStyle(.pill(.outlined))
                    .disabled(isBusy || !isReachable)
                }
                if loser != nil {
                    Button(isBusy ? Copy.Workers.removingCopy : Copy.Workers.removeOtherCopy) {
                        confirmingLoser = true
                    }
                    .buttonStyle(.pill(.outlined))
                    .disabled(isBusy || !isReachable)
                }
            }
        }
        .pullForNews { await load() }
    }

    private func entryColumn(_ entry: RaceComparison.Entry, race: RaceComparison) -> some View {
        let name = RaceViewState.displayName(for: entry.agentID, in: appState.agents, device: .phone)
        let isRecommended = entry.sessionID == race.recommendedSessionID
        let isKept = entry.sessionID == race.keptSessionID
        let badge = Copy.Workers.raceBadge(recommended: isRecommended, kept: isKept)
        let checksColor: Color = entry.checksFailed > 0 ? HG.bad : (entry.checksPassed > 0 ? HG.ink : HG.muted)
        let body = VStack(alignment: .leading, spacing: 5) {
            Text(name)
                .type(.rowStrong)
                .foregroundStyle(HG.ink)
                .lineLimit(2)
                .truncationMode(.tail)
                .accessibilityAddTraits(.isHeader)
            if let badge {
                Text(badge)
                    .type(.label)
                    .foregroundStyle(isKept ? HG.accentText : HG.muted)
            }
            Text(entry.checksLine)
                .type(.small)
                .foregroundStyle(checksColor)
                .fixedSize(horizontal: false, vertical: true)
            Text(verbatim: entry.diffLine)
                .type(.monoSmall)
                .foregroundStyle(HG.muted)
            if let duration = entry.durationLine {
                Text(duration)
                    .type(.label)
                    .foregroundStyle(HG.muted)
            }
            if let cost = entry.costLine {
                Text(cost)
                    .type(.label)
                    .foregroundStyle(HG.muted)
            }
            if entry.copyRemoved {
                Text(Copy.Workers.copyRemoved)
                    .type(.label)
                    .foregroundStyle(HG.dim)
            }
        }
        .frame(maxWidth: .infinity, alignment: .leading)

        return Group {
            if let onOpenSession, !entry.copyRemoved {
                Button { onOpenSession(entry.sessionID) } label: { body }
                    .buttonStyle(.row)
            } else {
                body
            }
        }
    }

    private func load(allowFollowUp: Bool = true) async {
        guard let client = appState.apiClient else { return }
        let expectedGeneration = appState.pairingGeneration
        generation &+= 1
        let token = generation
        let startRev = events.racesRevision[raceID, default: 0]
        isLoading = true
        defer { if token == generation { isLoading = false } }
        do {
            let fetched = try await client.fetchRace(id: raceID)
            guard !Task.isCancelled,
                  appState.pairingGeneration == expectedGeneration,
                  appState.apiClient === client,
                  token == generation else { return }
            isUnsupported = false
            problem = nil
            let live = events.racesRevision[raceID, default: 0] != startRev ? events.racesByID[raceID] : nil
            let result = RaceViewState.resolveReply(fetched, live: live)
            race = result.race
            events.seed(race: result.race)
            if allowFollowUp && result.shouldReload {
                Task { await load(allowFollowUp: false) }
            }
        } catch let error as APIError where error.statusCode == 404 || error.statusCode == 405 {
            guard appState.pairingGeneration == expectedGeneration,
                  appState.apiClient === client,
                  token == generation else { return }
            if race == nil {
                isUnsupported = true
                problem = nil
            } else {
                problem = appState.message(for: error) ?? error.localizedDescription
            }
        } catch {
            guard !error.isCancellation,
                  appState.pairingGeneration == expectedGeneration,
                  appState.apiClient === client,
                  token == generation else { return }
            problem = appState.message(for: error) ?? error.localizedDescription
        }
    }

    private func keep(sessionID: String) async {
        guard !isBusy, let client = appState.apiClient else { return }
        let expectedGeneration = appState.pairingGeneration
        generation &+= 1
        let token = generation
        let startRev = events.racesRevision[raceID, default: 0]
        isLoading = false
        isBusy = true
        problem = nil
        defer { isBusy = false }
        do {
            let updated = try await client.keepRace(id: raceID, sessionID: sessionID)
            guard appState.pairingGeneration == expectedGeneration,
                  appState.apiClient === client,
                  token == generation else { return }
            let live = events.racesRevision[raceID, default: 0] != startRev ? events.racesByID[raceID] : nil
            let result = RaceViewState.resolveReply(updated, live: live)
            race = result.race
            events.seed(race: result.race)
            if result.shouldReload {
                Task { await load(allowFollowUp: false) }
            }
        } catch {
            guard !error.isCancellation,
                  appState.pairingGeneration == expectedGeneration,
                  appState.apiClient === client else { return }
            problem = appState.message(for: error) ?? error.localizedDescription
            if (error as? APIError)?.statusCode == 409 { await load() }
        }
    }

    private func removeLoser() async {
        guard !isBusy, let client = appState.apiClient else { return }
        let expectedGeneration = appState.pairingGeneration
        generation &+= 1
        let token = generation
        let startRev = events.racesRevision[raceID, default: 0]
        isLoading = false
        isBusy = true
        problem = nil
        defer { isBusy = false }
        do {
            let updated = try await client.removeRaceLoser(id: raceID, confirm: true)
            guard appState.pairingGeneration == expectedGeneration,
                  appState.apiClient === client,
                  token == generation else { return }
            let live = events.racesRevision[raceID, default: 0] != startRev ? events.racesByID[raceID] : nil
            let result = RaceViewState.resolveReply(updated, live: live)
            race = result.race
            events.seed(race: result.race)
            if result.shouldReload {
                Task { await load(allowFollowUp: false) }
            }
        } catch {
            guard !error.isCancellation,
                  appState.pairingGeneration == expectedGeneration,
                  appState.apiClient === client else { return }
            problem = appState.message(for: error) ?? error.localizedDescription
            if (error as? APIError)?.statusCode == 409 { await load() }
        }
    }
}

struct StartRaceSheetView: View {
    let project: String
    let defaultAgentID: String?
    let isGitRepo: Bool
    let onStarted: (RaceComparison) -> Void

    @EnvironmentObject private var appState: AppState
    @Environment(\.dismiss) private var dismiss

    @State private var prompt = ""
    @State private var firstAgentID = ""
    @State private var secondAgentID = ""
    @State private var isStarting = false
    @State private var isProbing = false
    @State private var workersSupport: APIClient.WorkersSupport?
    @State private var probeGeneration: UInt64 = 0
    @State private var problem: String?

    private var hasLocalModel: Bool {
        (appState.modelsWork?.rows ?? appState.models).contains(where: FirstStartState.isEligibleLocalModel)
    }

    private var choices: [GroupViewState.AgentChoice] {
        GroupViewState.availableAgentChoices(agents: appState.agents, hasLocalModel: hasLocalModel, device: .phone)
    }

    private var validationError: String? {
        RaceViewState.startValidationError(
            isGitRepo: isGitRepo,
            isSupported: workersSupport == .supported,
            prompt: prompt,
            firstAgentID: firstAgentID,
            secondAgentID: secondAgentID,
            availableAgentIDs: Set(choices.map(\.id))
        )
    }

    var body: some View {
        VStack(spacing: 0) {
            ScreenHead(title: Copy.Workers.startRace, onBack: { dismiss() })
            ScreenPage {
                VStack(alignment: .leading, spacing: 18) {
                    if workersSupport == .unsupported {
                        NoteBox(text: Copy.Workers.racesUnavailable)
                    } else if !isGitRepo {
                        NoteBox(text: Copy.Workers.raceNeedsGit)
                    } else if workersSupport == .unavailable {
                        ProblemText(problem ?? Copy.Screen.labelYourMacIsnTResponding) // words: draft
                    } else if isProbing && workersSupport == nil {
                        HStack(spacing: 12) {
                            TurningArc(size: 14, lineWidth: 1.8)
                            Text(Copy.Screen.labelCheckingYourMac) // words: draft
                                .type(.small)
                                .foregroundStyle(HG.muted)
                        }
                        .frame(maxWidth: .infinity, alignment: .leading)
                    } else {
                        if let problem {
                            NoticeLine(text: problem, isProblem: true) { self.problem = nil }
                        }
                        VStack(alignment: .leading, spacing: 6) {
                            SectionLabel(Copy.Workers.raceFirstAgent)
                            agentMenu(selection: $firstAgentID)
                        }
                        VStack(alignment: .leading, spacing: 6) {
                            SectionLabel(Copy.Workers.raceSecondAgent)
                            agentMenu(selection: $secondAgentID)
                        }
                        if choices.count < 2 {
                            Text(Copy.Workers.raceNeedTwoAgents)
                                .type(.small)
                                .foregroundStyle(HG.muted)
                        }
                        VStack(alignment: .leading, spacing: 6) {
                            SectionLabel(Copy.Screen.labelTask) // words: draft
                            TextField("", text: $prompt, prompt: Text(Copy.Workers.racePromptPlaceholder).foregroundStyle(HG.dim), axis: .vertical)
                                .type(.body)
                                .foregroundStyle(HG.ink)
                                .lineLimit(2...6)
                                .textFieldStyle(.plain)
                                .padding(.horizontal, 12)
                                .padding(.vertical, 10)
                                .background { RoundedRectangle(cornerRadius: Space.cardRadius).fill(HG.raised) }
                        }
                    }
                }
                .padding(.horizontal, Space.side)
                .padding(.top, 12)
            } bottom: {
                VStack(spacing: 10) {
                    if workersSupport == .unavailable && isGitRepo {
                        Button(Copy.Workers.tryAgain) {
                            Task { await probeSupport() }
                        }
                        .buttonStyle(.pill(.outlined))
                        .disabled(isProbing || !(appState.isConnected || appState.connectionIssue == nil))
                    } else {
                        Button(isStarting ? Copy.Workers.startingRace : Copy.Workers.startRace) {
                            Task { await startRace() }
                        }
                        .buttonStyle(.pill())
                        .disabled(isStarting || isProbing || validationError != nil || !(appState.isConnected || appState.connectionIssue == nil))
                    }
                    Button(Copy.Workers.cancel) { dismiss() }
                        .buttonStyle(.pill(.outlined))
                        .disabled(isStarting)
                }
            }
        }
        .screen()
        .presentationDetents([.medium, .large])
        .presentationDragIndicator(.visible)
        .presentationBackground(HG.background)
        .preferredColorScheme(.dark)
        .task(id: appState.pairingGeneration) {
            seedChoices()
            await probeSupport()
        }
        .onChange(of: choices.map(\.id)) { _, _ in
            seedChoices()
        }
    }

    private func probeSupport() async {
        guard let client = appState.apiClient else { return }
        let expectedGeneration = appState.pairingGeneration
        probeGeneration &+= 1
        let token = probeGeneration
        isProbing = true
        workersSupport = nil
        problem = nil
        defer { if token == probeGeneration { isProbing = false } }
        let result = await client.probeWorkers()
        guard !Task.isCancelled,
              appState.pairingGeneration == expectedGeneration,
              appState.apiClient === client,
              token == probeGeneration else { return }
        workersSupport = result
        if result == .unavailable {
            problem = Copy.Screen.labelYourMacIsnTResponding
        }
    }

    private func agentMenu(selection: Binding<String>) -> some View {
        let title = choices.first(where: { $0.id == selection.wrappedValue })?.name ?? Copy.FirstStart.noAgent
        return Menu {
            ForEach(choices) { choice in
                Button(choice.name) { selection.wrappedValue = choice.id }
            }
        } label: {
            LinkRowLabel(title: title, minHeight: 48, hasRule: false)
                .padding(.horizontal, 12)
                .background { RoundedRectangle(cornerRadius: Space.cardRadius).fill(HG.raised) }
        }
        .disabled(choices.isEmpty || isStarting)
    }

    private func seedChoices() {
        let resolved = RaceViewState.reconciledSelection(
            first: firstAgentID,
            second: secondAgentID,
            defaultAgentID: defaultAgentID,
            availableIDs: choices.map(\.id)
        )
        if firstAgentID != resolved.first { firstAgentID = resolved.first }
        if secondAgentID != resolved.second { secondAgentID = resolved.second }
    }

    private func modelID(for agentID: String) -> String {
        if agentID == Worker.local {
            return appState.preferredDefaultModelID ?? Worker.anyModel
        }
        return appState.agents.first { $0.id == agentID }?.defaultModel ?? Worker.anyModel
    }

    private func startRace() async {
        guard !isStarting, let client = appState.apiClient else { return }
        if let err = validationError {
            seedChoices()
            problem = err
            return
        }
        let expectedGeneration = appState.pairingGeneration
        isStarting = true
        problem = nil
        defer { isStarting = false }
        let request = CreateRaceRequest(
            project: project,
            prompt: prompt.trimmingCharacters(in: .whitespacesAndNewlines),
            agents: [
                .init(agentID: firstAgentID, modelID: modelID(for: firstAgentID)),
                .init(agentID: secondAgentID, modelID: modelID(for: secondAgentID)),
            ],
            agentMode: .agent
        )
        do {
            let started = try await client.createRace(request)
            guard appState.pairingGeneration == expectedGeneration, appState.apiClient === client else { return }
            onStarted(started)
        } catch let error as APIError where error.statusCode == 404 || error.statusCode == 405 {
            guard appState.pairingGeneration == expectedGeneration, appState.apiClient === client else { return }
            workersSupport = .unsupported
        } catch {
            guard !error.isCancellation,
                  appState.pairingGeneration == expectedGeneration,
                  appState.apiClient === client else { return }
            problem = appState.message(for: error) ?? error.localizedDescription
        }
    }
}

// MARK: - Split plan group view, sheet, screen, and propose sheet

struct GroupSheetView: View {
    let groupID: String

    @EnvironmentObject private var appState: AppState
    @EnvironmentObject private var tipJar: TipJarManager
    @EnvironmentObject private var navigator: Navigator
    @Environment(\.dismiss) private var dismiss

    var body: some View {
        VStack(spacing: 0) {
            ScreenHead(title: Copy.Workers.splitPlanHeading, onBack: { dismiss() })
            GroupDetailView(groupID: groupID, isActive: true) { sessionID in
                navigator.closeWorkersSheet()
                dismiss()
                navigator.openSession(id: sessionID, in: appState, tipJar: tipJar)
            }
        }
        .screen()
        .presentationDetents([.medium, .large])
        .presentationDragIndicator(.visible)
        .presentationBackground(HG.background)
        .preferredColorScheme(.dark)
    }
}

struct GroupScreen: View {
    let groupID: String

    @EnvironmentObject private var appState: AppState
    @EnvironmentObject private var tipJar: TipJarManager
    @EnvironmentObject private var navigator: Navigator

    var body: some View {
        VStack(spacing: 0) {
            ScreenHead(title: Copy.Workers.splitPlanHeading)
            GroupDetailView(groupID: groupID, isActive: navigator.path.last == .group(groupID)) { sessionID in
                navigator.openSession(id: sessionID, in: appState, tipJar: tipJar)
            }
        }
        .screen()
    }
}

struct SplitPlanSheetView: View {
    let sessionID: String
    let project: String
    let isGitRepo: Bool?
    let planSteps: [PlanStep]

    @EnvironmentObject private var appState: AppState
    @EnvironmentObject private var tipJar: TipJarManager
    @EnvironmentObject private var navigator: Navigator
    @Environment(\.dismiss) private var dismiss

    @State private var draftGroup: GroupSummary?
    @State private var isDrafting = false
    @State private var isUnsupported = false
    @State private var problem: String?

    var body: some View {
        VStack(spacing: 0) {
            ScreenHead(title: Copy.Workers.splitPlanHeading, onBack: { dismiss() })
            if isUnsupported {
                ScreenPage {
                    NoteBox(text: Copy.Workers.groupsUnavailable)
                        .padding(.horizontal, Space.side)
                        .padding(.top, 16)
                }
            } else if isGitRepo == false {
                ScreenPage {
                    NoteBox(text: Copy.Workers.splitNeedsGit)
                        .padding(.horizontal, Space.side)
                        .padding(.top, 16)
                }
            } else if let draftGroup {
                GroupDetailView(groupID: draftGroup.id, initialGroup: draftGroup, isActive: true) { partSessionID in
                    navigator.closeWorkersSheet()
                    dismiss()
                    navigator.openSession(id: partSessionID, in: appState, tipJar: tipJar)
                }
            } else if isDrafting {
                ScreenPage {
                    HStack(spacing: 12) {
                        TurningArc(size: 14, lineWidth: 1.8)
                        Text(Copy.Workers.draftingParts)
                            .type(.small)
                            .foregroundStyle(HG.muted)
                    }
                    .frame(maxWidth: .infinity, alignment: .leading)
                    .padding(.horizontal, Space.side)
                    .padding(.top, 16)
                }
            } else {
                ScreenPage {
                    VStack(alignment: .leading, spacing: 14) {
                        if let problem {
                            ProblemText(problem)
                        }
                    }
                    .padding(.horizontal, Space.side)
                    .padding(.top, 16)
                } bottom: {
                    Button(Copy.Workers.tryAgain) { Task { await propose() } }
                        .buttonStyle(.pill(.outlined))
                        .disabled(!(appState.isConnected || appState.connectionIssue == nil))
                }
            }
        }
        .screen()
        .presentationDetents([.medium, .large])
        .presentationDragIndicator(.visible)
        .presentationBackground(HG.background)
        .preferredColorScheme(.dark)
        .task(id: "\(appState.pairingGeneration)-\(sessionID)") {
            guard isGitRepo != false, draftGroup == nil else { return }
            await propose()
        }
    }

    private func propose() async {
        guard !isDrafting, let client = appState.apiClient else { return }
        let expectedGeneration = appState.pairingGeneration
        isDrafting = true
        problem = nil
        defer { isDrafting = false }
        let support = await client.probeWorkers()
        guard appState.pairingGeneration == expectedGeneration, appState.apiClient === client else { return }
        guard support == .supported else {
            if support == .unsupported {
                isUnsupported = true
            } else {
                problem = Copy.Screen.labelYourMacIsnTResponding
            }
            return
        }
        do {
            let proposed = try await client.proposeGroup(GroupProposeRequest(
                sessionID: sessionID,
                project: project,
                planSteps: planSteps.isEmpty ? nil : planSteps
            ))
            guard appState.pairingGeneration == expectedGeneration, appState.apiClient === client else { return }
            draftGroup = proposed
        } catch let error as APIError where error.statusCode == 404 || error.statusCode == 405 {
            guard appState.pairingGeneration == expectedGeneration, appState.apiClient === client else { return }
            isUnsupported = true
        } catch {
            guard !error.isCancellation,
                  appState.pairingGeneration == expectedGeneration,
                  appState.apiClient === client else { return }
            problem = appState.message(for: error) ?? error.localizedDescription
        }
    }
}

struct GroupDetailView: View {
    let groupID: String
    var initialGroup: GroupSummary?
    var isActive = true
    var isQuiet = false
    var onOpenSession: ((String) -> Void)?

    @EnvironmentObject private var appState: AppState
    @Environment(\.scenePhase) private var scenePhase
    @StateObject private var events = WorkersEventsController()

    @State private var group: GroupSummary?
    @State private var isLoading = false
    @State private var isBusy = false
    @State private var isUnsupported = false
    @State private var problem: String?
    @State private var generation: UInt64 = 0

    private var isReachable: Bool { appState.isConnected || appState.connectionIssue == nil }

    private var hasLocalModel: Bool {
        (appState.modelsWork?.rows ?? appState.models).contains(where: FirstStartState.isEligibleLocalModel)
    }

    private var agentChoices: [GroupViewState.AgentChoice] {
        GroupViewState.availableAgentChoices(agents: appState.agents, hasLocalModel: hasLocalModel, device: .phone)
    }

    var body: some View {
        Group {
            if isUnsupported {
                ScreenPage {
                    NoteBox(text: Copy.Workers.groupsUnavailable)
                        .padding(.horizontal, Space.side)
                        .padding(.top, 16)
                }
            } else if let issue = appState.connectionIssue, !appState.isConnected, currentGroup == nil {
                OutOfReach(issue: issue)
            } else if let current = currentGroup {
                loadedContent(current)
            } else if isLoading {
                ScreenPage {
                    HStack(spacing: 12) {
                        TurningArc(size: 14, lineWidth: 1.8)
                        Text(Copy.Workers.loadingGroup)
                            .type(.small)
                            .foregroundStyle(HG.muted)
                    }
                    .frame(maxWidth: .infinity, alignment: .leading)
                    .padding(.horizontal, Space.side)
                    .padding(.top, 16)
                }
            } else {
                ScreenPage {
                    VStack(alignment: .leading, spacing: 14) {
                        if let problem { ProblemText(problem) }
                    }
                    .padding(.horizontal, Space.side)
                    .padding(.top, 16)
                } bottom: {
                    if problem != nil {
                        Button(Copy.Workers.tryAgain) { Task { await load() } }
                            .buttonStyle(.pill(.outlined))
                    }
                }
            }
        }
        .task(id: "\(isActive && scenePhase == .active)-\(appState.pairingGeneration)-\(groupID)") {
            if group == nil, let initialGroup {
                let seeded = events.groupsByID[groupID].map { GroupViewState.merge(initialGroup, with: $0) } ?? initialGroup
                group = seeded
                events.seed(group: seeded)
            }
            let live = isActive && scenePhase == .active
            events.attach(
                client: appState.apiClient,
                pairingGeneration: appState.pairingGeneration,
                networkGeneration: appState.networkGeneration,
                isActive: live
            )
            if live && initialGroup == nil { await load() }
        }
        .onChange(of: events.groupsByID[groupID]) { _, update in
            guard let update else { return }
            let result = GroupViewState.applySocketUpdate(
                update,
                current: currentGroup,
                isLoading: isLoading,
                isBusy: isBusy,
                isUnsupported: isUnsupported,
                hasProblem: problem != nil
            )
            if result.cancelsInFlightLoad {
                generation &+= 1
                isLoading = false
            }
            if let next = result.group, next != group {
                group = next
            }
            if result.shouldReload {
                Task { await load(allowFollowUp: false) }
            }
        }
        .onDisappear { events.stop() }
    }

    private var currentGroup: GroupSummary? { group ?? initialGroup }

    private func loadedContent(_ group: GroupSummary) -> some View {
        let isDraft = GroupViewState.isDraft(group)
        let canStart = GroupViewState.canStart(group, isConnected: isReachable)
        let canMerge = GroupViewState.canMerge(group, isConnected: isReachable)
        return ScreenPage {
            VStack(alignment: .leading, spacing: 0) {
                if !isReachable {
                    NoteBox(text: Copy.Project.offlineNote)
                        .padding(.bottom, 12)
                }
                if let problem {
                    NoticeLine(text: problem, isProblem: true) { self.problem = nil }
                        .padding(.bottom, 12)
                }
                Text(Copy.Workers.planTitle(group.title.isEmpty ? Copy.Workers.splitPlanHeading : group.title, parts: group.parts.count))
                    .type(.heading)
                    .foregroundStyle(HG.ink)
                    .fixedSize(horizontal: false, vertical: true)
                    .accessibilityAddTraits(.isHeader)
                if !group.line.isEmpty {
                    Text(group.line)
                        .type(.small)
                        .foregroundStyle(HG.muted)
                        .fixedSize(horizontal: false, vertical: true)
                        .padding(.top, 4)
                }
                Text(group.integrationBranch.map { Copy.Screen.labelTarget("\($0)", "\(group.displayTarget)") } ?? group.displayTarget)
                    .type(.monoSmall)
                    .foregroundStyle(HG.dim)
                    .lineLimit(1)
                    .truncationMode(.middle)
                    .padding(.top, 6)

                LazyVStack(alignment: .leading, spacing: 0) {
                    ForEach(Array(group.parts.enumerated()), id: \.element.id) { index, part in
                        partRow(part, in: group, isDraft: isDraft, hasRule: index > 0)
                    }
                    Rule()
                }
                .padding(.top, 16)
            }
            .padding(.horizontal, Space.side)
            .padding(.top, 12)
            .opacity(isReachable ? 1 : 0.6)
        } bottom: {
            if canStart {
                Button(Copy.Workers.startParts(group.parts.count)) {
                    Task { await startGroup() }
                }
                .buttonStyle(.pill(isQuiet ? .outlined : .filled))
                .disabled(isBusy)
            } else if canMerge {
                Button(Copy.Workers.mergeInto(group.displayTarget)) {
                    Task { await landGroup() }
                }
                .buttonStyle(.pill(isQuiet ? .outlined : .filled))
                .disabled(isBusy)
            }
        }
        .pullForNews { await load() }
    }

    private func partRow(_ part: GroupSummary.Part, in group: GroupSummary, isDraft: Bool, hasRule: Bool) -> some View {
        let deps = GroupViewState.dependencyTitles(for: part, in: group.parts)
        let agentName = part.agentID == Worker.local
            ? Copy.Places.local(on: .phone)
            : AgentInfo.name(of: part.agentID, in: appState.agents)
        let label = HStack(alignment: .firstTextBaseline, spacing: 12) {
            StatusMark(kind: mark(for: part.stage), size: 13)
                .alignmentGuide(.firstTextBaseline) { $0[.bottom] - 1.5 }
            VStack(alignment: .leading, spacing: 3) {
                Text(part.title.isEmpty ? part.id : part.title)
                    .type(.rowStrong)
                    .foregroundStyle(HG.ink)
                    .lineLimit(2)
                    .truncationMode(.tail)
                Text(Copy.Phrase.agentStage("\(agentName)", "\(Copy.Workers.stageLabel(part.stage))"))
                    .type(.label)
                    .foregroundStyle(HG.muted)
                if !part.touches.isEmpty {
                    Text(Copy.Transcript.labeled(Copy.Workers.touchesLabel, part.touches.joined(separator: ", ")))
                        .type(.monoSmall)
                        .foregroundStyle(HG.dim)
                        .lineLimit(2)
                        .truncationMode(.middle)
                }
                if !deps.isEmpty {
                    Text(Copy.Transcript.labeled(Copy.Workers.afterLabel, deps.joined(separator: ", ")))
                        .type(.label)
                        .foregroundStyle(HG.dim)
                        .lineLimit(2)
                }
            }
            .frame(maxWidth: .infinity, alignment: .leading)
            if isDraft && !agentChoices.isEmpty {
                Menu {
                    ForEach(agentChoices) { choice in
                        Button(choice.name) {
                            Task { await setPartAgent(partID: part.id, agentID: choice.id) }
                        }
                    }
                } label: {
                    Text(Copy.Workers.agentLabel)
                        .type(.label)
                        .foregroundStyle(HG.accentText)
                        .frame(minWidth: 44, minHeight: 44, alignment: .trailing)
                }
                .disabled(isBusy || !isReachable)
            } else if !isDraft, onOpenSession != nil, let sessionID = part.sessionID, !sessionID.isEmpty {
                Chevron().foregroundStyle(HG.dim)
            }
        }
        .padding(.vertical, 12)
        .overlay(alignment: .top) { if hasRule { Rule() } }

        return Group {
            if !isDraft, let onOpenSession, let sessionID = part.sessionID, !sessionID.isEmpty {
                Button { onOpenSession(sessionID) } label: { label }
                    .buttonStyle(.row)
            } else {
                label
            }
        }
    }

    private func mark(for stage: String) -> StatusMark.Kind {
        switch stage {
        case "working", "landing", "starting": return .working
        case "needs_you", "blocked": return .waiting
        case "failed": return .failed
        case "done": return .done
        case "landed": return .arrived
        case "ready": return .ready
        default: return .done
        }
    }

    private func load(allowFollowUp: Bool = true) async {
        guard let client = appState.apiClient else { return }
        let expectedGeneration = appState.pairingGeneration
        generation &+= 1
        let token = generation
        let startRev = events.groupsRevision[groupID, default: 0]
        isLoading = true
        defer { if token == generation { isLoading = false } }
        do {
            let fetched = try await client.fetchGroup(id: groupID)
            guard !Task.isCancelled,
                  appState.pairingGeneration == expectedGeneration,
                  appState.apiClient === client,
                  token == generation else { return }
            isUnsupported = false
            problem = nil
            let live = events.groupsRevision[groupID, default: 0] != startRev ? events.groupsByID[groupID] : nil
            let result = GroupViewState.resolveReply(fetched, live: live)
            group = result.group
            events.seed(group: result.group)
            if allowFollowUp && result.shouldReload {
                Task { await load(allowFollowUp: false) }
            }
        } catch let error as APIError where error.statusCode == 404 || error.statusCode == 405 {
            guard appState.pairingGeneration == expectedGeneration,
                  appState.apiClient === client,
                  token == generation else { return }
            if currentGroup == nil {
                isUnsupported = true
                problem = nil
            } else {
                problem = appState.message(for: error) ?? error.localizedDescription
            }
        } catch {
            guard !error.isCancellation,
                  appState.pairingGeneration == expectedGeneration,
                  appState.apiClient === client,
                  token == generation else { return }
            problem = appState.message(for: error) ?? error.localizedDescription
        }
    }

    private func setPartAgent(partID: String, agentID: String) async {
        guard !isBusy, let client = appState.apiClient, var current = currentGroup else { return }
        guard let index = current.parts.firstIndex(where: { $0.id == partID }),
              current.parts[index].agentID != agentID else { return }
        let previous = current
        current.parts[index].agentID = agentID
        if agentID == Worker.local {
            current.parts[index].modelID = appState.preferredDefaultModelID ?? Worker.anyModel
        } else {
            current.parts[index].modelID = appState.agents.first { $0.id == agentID }?.defaultModel ?? Worker.anyModel
        }
        generation &+= 1
        let token = generation
        let startRev = events.groupsRevision[groupID, default: 0]
        isLoading = false
        group = current
        isBusy = true
        problem = nil
        defer { isBusy = false }
        let expectedGeneration = appState.pairingGeneration
        do {
            let updated = try await client.updateGroup(id: groupID, GroupPatchRequest(parts: current.parts))
            guard appState.pairingGeneration == expectedGeneration,
                  appState.apiClient === client,
                  token == generation else { return }
            let live = events.groupsRevision[groupID, default: 0] != startRev ? events.groupsByID[groupID] : nil
            let result = GroupViewState.resolveReply(updated, live: live)
            group = result.group
            events.seed(group: result.group)
            if result.shouldReload {
                Task { await load(allowFollowUp: false) }
            }
        } catch {
            guard appState.pairingGeneration == expectedGeneration, appState.apiClient === client else { return }
            if !error.isCancellation {
                problem = appState.message(for: error) ?? error.localizedDescription
            }
            if (error as? APIError)?.statusCode == 409 {
                await load()
            } else if token == generation {
                if events.groupsRevision[groupID, default: 0] != startRev,
                   let live = events.groupsByID[groupID] {
                    group = GroupViewState.merge(previous, with: live)
                } else {
                    group = previous
                }
            }
        }
    }

    private func startGroup() async {
        guard !isBusy, let client = appState.apiClient else { return }
        let expectedGeneration = appState.pairingGeneration
        generation &+= 1
        let token = generation
        let startRev = events.groupsRevision[groupID, default: 0]
        isLoading = false
        isBusy = true
        problem = nil
        defer { isBusy = false }
        do {
            let started = try await client.startGroup(id: groupID)
            guard appState.pairingGeneration == expectedGeneration,
                  appState.apiClient === client,
                  token == generation else { return }
            let live = events.groupsRevision[groupID, default: 0] != startRev ? events.groupsByID[groupID] : nil
            let result = GroupViewState.resolveReply(started, live: live)
            group = result.group
            events.seed(group: result.group)
            if result.shouldReload {
                Task { await load(allowFollowUp: false) }
            }
        } catch {
            guard !error.isCancellation,
                  appState.pairingGeneration == expectedGeneration,
                  appState.apiClient === client else { return }
            problem = appState.message(for: error) ?? error.localizedDescription
            if (error as? APIError)?.statusCode == 409 { await load() }
        }
    }

    private func landGroup() async {
        guard !isBusy, let client = appState.apiClient else { return }
        let expectedGeneration = appState.pairingGeneration
        generation &+= 1
        let token = generation
        let startRev = events.groupsRevision[groupID, default: 0]
        isLoading = false
        isBusy = true
        problem = nil
        defer { isBusy = false }
        do {
            let landed = try await client.landGroup(id: groupID)
            guard appState.pairingGeneration == expectedGeneration,
                  appState.apiClient === client,
                  token == generation else { return }
            let live = events.groupsRevision[groupID, default: 0] != startRev ? events.groupsByID[groupID] : nil
            let result = GroupViewState.resolveReply(landed, live: live)
            group = result.group
            events.seed(group: result.group)
            if result.shouldReload {
                Task { await load(allowFollowUp: false) }
            }
        } catch {
            guard !error.isCancellation,
                  appState.pairingGeneration == expectedGeneration,
                  appState.apiClient === client else { return }
            problem = appState.message(for: error) ?? error.localizedDescription
            if (error as? APIError)?.statusCode == 409 { await load() }
        }
    }
}
