import AppKit
import SwiftUI

/// This Mac: how its memory is shared out, its models, and pages for each model.
struct MacView: View {
    @Environment(AppModel.self) private var app
    @Environment(WindowModel.self) private var window
    @Environment(\.scenePhase) private var phase
    @Environment(\.isInFront) private var inFront
    private var tools: MacToolsStore { app.toolsStore }
    var morningReport: SpeechScript.MorningReport? = nil

    var body: some View {
        Group {
            switch window.macPage {
            case .overview:
                MacOverview(tools: tools, morningReport: morningReport)
            case let .model(id):
                ModelPage(modelID: id)
                    .id(id)
            case .downloadedModels:
                DownloadedModelsView()
            case .getModel:
                GetModelView()
            case .tools:
                ToolsView(store: tools)
            case let .toolServer(id):
                ToolServerDetailView(store: tools, serverID: id)
                    .id(id)
            case let .skill(id):
                SkillDetailView(store: tools, skillID: id)
                    .id(id)
            }
        }
        .background {
            if phase == .active, inFront, let work = app.modelsWork {
                ModelsWorkWatcher(work: work)
            }
        }
        .task(id: toolsSyncKey) {
            await tools.syncAndLoad(
                helper: app.client,
                isConnected: app.isConnected,
                connectionGeneration: app.connectionGeneration
            )
        }
    }

    private var toolsSyncKey: String {
        let running = app.supervisor.running
        return "\(app.connectionGeneration)|\(app.isConnected)|\(running?.port ?? 0)|\(running?.serverID ?? "")"
    }
}

/// Balances `watch()` and `leave()` for one `ModelsWork` lifetime while This Mac is open.
private struct ModelsWorkWatcher: View {
    @Environment(AppModel.self) private var app
    let work: ModelsWork

    var body: some View {
        Color.clear
            .frame(width: 0, height: 0)
            .accessibilityHidden(true)
            .onAppear {
                work.watch()
                Task { await app.refreshModels() }
            }
            .onDisappear {
                work.leave()
            }
    }
}

struct WatchAgents: ViewModifier {
    @Environment(AppModel.self) private var app
    @Environment(\.scenePhase) private var phase
    @Environment(\.isInFront) private var inFront
    var enabled = true
    /// Also while the browser is in front, where somebody signs in.
    var evenBehind = false
    /// Where it also says what is left of their plans.
    var andLimits = false

    func body(content: Content) -> some View {
        let watching = enabled && (evenBehind || phase == .active && inFront) && app.isConnected
        content.task(id: watching) {
            if watching { await app.watchAgents(andLimits: andLimits) }
        }
    }
}

private struct MacOverview: View {
    @Environment(AppModel.self) private var app
    @Environment(WindowModel.self) private var window
    @Environment(\.dynamicTypeSize) private var typeSize

    let tools: MacToolsStore

    var morningReport: SpeechScript.MorningReport? = nil

    @State private var agentsRouteReturned404 = false
    @State private var showsGuardSettings = false
    @State private var expandedWorkerIDs: Set<String> = []
    @State private var runsTarget: RunsTarget?

    private struct RunsTarget: Identifiable {
        let agentID: String?
        let title: String
        var id: String { agentID ?? "all" }
    }
    @State private var morningReportAudio = MorningReportAudioModel()

    private var work: ModelsWork? { app.modelsWork }

    private var rows: [ModelInfo] {
        work?.rows ?? app.models
    }

    private var topProblem: String? {
        work?.problem ?? app.problem
    }

    private var currentProjectPath: String? {
        window.projectPath ?? app.newestProjectPath ?? app.suggestedFolder
    }

    private var activeProjectName: String? {
        guard let filtered = app.workersPathFilter, !filtered.isEmpty else { return nil }
        return PathWords.name(filtered)
    }

    private var planLimits: PlanLimits {
        PlanLimits(agents: app.agents, workers: app.workers?.agents ?? [])
    }

    private var workersLoadKey: String {
        let running = app.supervisor.running
        return "\(app.connectionGeneration)|\(app.isConnected)|\(app.isOldHelper)|\(running?.port ?? 0)|\(running?.serverID ?? "")"
    }

    var body: some View {
        let helperNotice = HelperNotice(app.supervisor.state)
        VStack(spacing: 0) {
            TopBar(hasRule: false) {
                Text(Copy.Places.thisMac).type(.macBar).foregroundStyle(HG.ink)
                Spacer()
                if app.supportsWeek {
                    Button(Copy.Week.title) { window.showRules(tab: .week) }.buttonStyle(.macQuiet())
                }
                MorningReportReadAloudButton(model: morningReportAudio)
            }
            ScrollView {
                VStack(alignment: .leading, spacing: 0) {
                    VStack(spacing: 18) {
                        HoleOfThisMac(size: 250, touch: .turnAndRipple)
                        if let loading = app.loading {
                            loadingWords(loading)
                        } else {
                            legend
                            nowLine
                        }
                    }
                    .frame(maxWidth: .infinity)
                    .padding(.bottom, 28)

                    if !planLimits.isEmpty {
                        VStack(alignment: .leading, spacing: 8) {
                            MacLabel(Copy.Limits.heading)
                            PlanLimitsTable(limits: planLimits, text: .macRow, note: .macNote)
                        }
                        .padding(.bottom, 28)
                    }

                    if let helperNotice {
                        NoticeView(notice: helperNotice)
                            .padding(.bottom, 20)
                    } else if let problem = topProblem {
                        ProblemLine(text: problem) {
                            work?.dismissProblem()
                            app.problem = nil
                        }
                        .padding(.bottom, 20)
                    }
                    PlacesView().padding(.bottom, 28)
                    if let speechProblem = morningReportAudio.error?.message {
                        ProblemLine(text: speechProblem) {
                            morningReportAudio.clearError()
                        }
                        .padding(.bottom, 20)
                    }
                    ModelDestinations(count: rows.count, library: { window.openModelPage(.downloadedModels) },
                                      search: canGetModel ? { window.openModelPage(.getModel) } : nil)
                        .padding(.bottom, 24)
                    agentsSection
                        .padding(.bottom, app.workersSupported ? 0 : 28)
                    if app.workersSupported {
                        WorkersSwitchesSection()
                            .padding(.bottom, 28)
                        WorkersUsageSection(limits: planLimits, currentProjectPath: currentProjectPath) { agentID, title in
                            runsTarget = RunsTarget(agentID: agentID, title: title)
                        }
                        .padding(.bottom, 28)
                        WorkersGuardsSection {
                            showsGuardSettings = true
                        }
                        .padding(.bottom, 28)
                    }
                    if let work, work.hasLoaded, app.usesLMStudio, app.modelServer != .noModels {
                        ModelNotice().padding(.bottom, 20)
                    }
                    if tools.showsOverviewRow, let snapshot = tools.snapshot {
                        toolsSection(snapshot)
                            .padding(.top, 28)
                    }
                }
                .frame(maxWidth: 560)
                .padding(.horizontal, 24)
                .padding(.top, 8)
                .padding(.bottom, 40)
                .frame(maxWidth: .infinity)
            }
        }
        .onAppear { app.refresh(all: true) }
        .task(id: workersLoadKey) {
            guard app.isConnected, !app.isOldHelper else { return }
            await app.loadWorkers(days: 7, useCurrentFilter: true)
        }
        .onChange(of: app.supervisor.running) { _, _ in
            agentsRouteReturned404 = false
        }
        .onChange(of: app.isConnected) { _, connected in
            if !connected { agentsRouteReturned404 = false }
        }
        .onChange(of: app.agents.isEmpty) { _, isEmpty in
            if !isEmpty { agentsRouteReturned404 = false }
        }
        .modifier(WatchAgents(andLimits: true))
        .task(id: agentsProbeKey) {
            guard app.isConnected,
                  app.hasOverview,
                  app.agents.isEmpty,
                  !app.isOldHelper,
                  let client = app.client else {
                return
            }
            do {
                let _: AgentsResponse = try await client.send(
                    method: "GET",
                    path: "/api/agents",
                    queryItems: [],
                    timeout: 15
                )
                guard !Task.isCancelled else { return }
                agentsRouteReturned404 = false
            } catch {
                guard !Task.isCancelled else { return }
                agentsRouteReturned404 = AgentsEmptyState.isRouteMissing(error)
            }
        }
        .task(id: morningReportLoadKey) {
            if let morningReport {
                morningReportAudio.setInjectedReport(morningReport)
            } else if app.isConnected, let client = app.client {
                await morningReportAudio.load {
                    try? await client.fetchMorningReportSummary()
                }
            } else {
                morningReportAudio.setInjectedReport(nil)
            }
        }
        .onChange(of: morningReport) { _, next in
            if let next {
                morningReportAudio.setInjectedReport(next)
            }
        }
        .sheet(isPresented: $showsGuardSettings) {
            if let settings = app.workers?.settings {
                let ids = (app.workers?.agents.map(\.id) ?? app.agents.map(\.id)) + [Worker.local]
                GuardSettingsSheet(settings: settings, availableAgentIDs: ids)
            }
        }
        .sheet(item: $runsTarget) { target in
            WorkerRunsSheet(
                agentID: target.agentID,
                title: target.title,
                projectPath: app.workersPathFilter
            ) { sessionID in
                window.show(sessionID)
            }
        }
    }

    private var agentsProbeKey: String {
        let running = app.supervisor.running
        return "\(app.isConnected)|\(app.hasOverview)|\(app.agents.isEmpty)|\(app.isOldHelper)|\(running?.port ?? 0)|\(running?.serverID ?? "")"
    }

    private var morningReportLoadKey: String {
        "\(app.isConnected)|\(app.connectionGeneration)|\(morningReport != nil)"
    }

    // MARK: - Memory and live status

    private var currentNow: ModelNow? {
        work != nil ? work?.now : app.status?.model
    }

    private var previousModel: LastModel? {
        work != nil ? work?.lastModel : app.status?.lastModel
    }

    @ViewBuilder
    private var legend: some View {
        if let share = app.memory {
            let memoryNote = currentNow?.memoryNote
            VStack(spacing: 14) {
                ViewThatFits(in: .horizontal) {
                    HStack(spacing: 20) { parts(share, memoryNote: memoryNote) }
                    VStack(alignment: .leading, spacing: 6) { parts(share, memoryNote: memoryNote) }
                }
                .accessibilityHidden(true)
                if let hw = app.status?.hardware {
                    let details = [
                        HardwareWords.gpuLine(for: hw),
                        HardwareWords.vramLine(for: hw),
                        HardwareWords.systemLine(for: hw),
                    ].compactMap { $0 }.filter { !$0.isEmpty }
                    if !details.isEmpty {
                        Text(details.joined(separator: " · "))
                            .type(.macRow)
                            .foregroundStyle(HG.dim)
                            .multilineTextAlignment(.center)
                            .fixedSize(horizontal: false, vertical: true)
                            .frame(maxWidth: 460)
                    }
                }
                if let note = MemoryWords.note(status: app.status, share: share) {
                    Text(note)
                        .type(.macRow)
                        .foregroundStyle(HG.muted)
                        .multilineTextAlignment(.center)
                        .fixedSize(horizontal: false, vertical: true)
                        .frame(maxWidth: 420)
                }
            }
        }
    }

    @ViewBuilder
    private func parts(_ share: MemoryShare, memoryNote: String?) -> some View {
        part(Copy.Screen.labelModel, share.modelText, HG.accent)
            .help(memoryNote ?? "")
        part(Copy.Screen.labelApps, MemoryWords.gigabytes(share.apps), HG.dim)
        part(Copy.Screen.labelFree, MemoryWords.gigabytes(share.free), HG.rule)
    }

    private func part(_ name: String, _ amount: String, _ color: Color) -> some View {
        HStack(spacing: 8) {
            Circle().fill(color).frame(width: 8, height: 8)
            Text(name).type(.macRow).foregroundStyle(HG.muted)
            Text(amount).type(.macMono).foregroundStyle(HG.ink)
        }
        .fixedSize()
    }

    @ViewBuilder
    private var nowLine: some View {
        let current = currentNow
        let previous = previousModel
        if current != nil || previous != nil {
            TimelineView(.periodic(from: .now, by: 30)) { context in
                if let line = ModelNowLine.make(
                    now: current,
                    lastModel: previous,
                    readingProgress: app.readingProgress(for: current),
                    at: context.date
                ) {
                    CurrentModelLine(
                        line: line,
                        inUse: current?.doing != nil || app.sessions.contains(where: \.usesLoadedModel),
                        enabled: app.isConnected && current.map { work?.isBusy($0.modelID) != true } == true
                    ) {
                        guard let current, currentNow?.modelID == current.modelID, currentNow?.doing == nil,
                              !app.sessions.contains(where: \.usesLoadedModel) else { return }
                        Task { await app.unloadModels() }
                    }
                    .frame(maxWidth: 440)
                }
            }
        }
    }

    private func loadingWords(_ loading: ModelLoading) -> some View {
        VStack(spacing: 6) {
            Text(Copy.Screen.labelLoading("\(app.modelName(loading.modelID))")).type(.macTitle).foregroundStyle(HG.ink)
            Text(loading.progress > 0 ? "\(ModelRowWords.percent(loading.progress))%" : Copy.Models.preparing)
                .type(.macBody)
                .foregroundStyle(HG.muted)
            Button(Copy.Models.cancel) { Task { await app.cancelLoading() } }
                .buttonStyle(.macPill(isFilled: false))
                .padding(.top, 8)
        }
    }

    private var canGetModel: Bool {
        !(work?.hasLoaded == true && work?.supportsLocalModels == false)
    }

    // MARK: - Agents

    @ViewBuilder
    private var agentsSection: some View {
        let heading = app.workersSupported ? Copy.Workers.heading : Copy.FirstStart.agentsHeading
        VStack(alignment: .leading, spacing: 0) {
            if typeSize.isAccessibilitySize {
                VStack(alignment: .leading, spacing: 4) {
                    MacLabel(heading)
                    HStack(spacing: 12) {
                        lookAgainLink
                        manageAgentsLink
                    }
                }
                .padding(.bottom, 6)
            } else {
                HStack(alignment: .firstTextBaseline, spacing: 12) {
                    MacLabel(heading)
                    lookAgainLink
                    manageAgentsLink
                }
                .padding(.bottom, 6)
            }

            if app.agents.isEmpty {
                let emptyText = AgentsEmptyState.resolve(
                    isOldHelper: app.isOldHelper,
                    agentsRouteReturned404: agentsRouteReturned404
                ).text
                Text(emptyText)
                    .type(.macRow)
                    .foregroundStyle(HG.muted)
                    .fixedSize(horizontal: false, vertical: true)
                    .padding(.vertical, 12)
                    .frame(maxWidth: .infinity, alignment: .leading)
                    .overlay(alignment: .top) { Rule() }
                    .overlay(alignment: .bottom) { Rule() }
            } else {
                Text(Copy.Agents.note)
                    .type(.macNote)
                    .foregroundStyle(HG.muted)
                    .fixedSize(horizontal: false, vertical: true)
                    .padding(.bottom, 10)
                LazyVStack(alignment: .leading, spacing: 0) {
                    ForEach(app.agents) { agent in
                        agentRow(agent)
                    }
                }
                Rule()
            }
        }
    }

    private var lookAgainLink: some View {
        IconButton(.refresh, Copy.Screen.labelLookAgain, size: Sized.iconSmall) { // words: draft
            Task {
                await app.lookForAgents()
                await app.loadWorkers(days: 7, useCurrentFilter: true)
            }
        }
        .disabled(!app.isConnected || app.isLoadingWorkers)
        .fixedSize()
    }

    private var manageAgentsLink: some View {
        Button(Copy.Agents.manage) { Desk.shared.openSettings(.agents) }
            .buttonStyle(.macQuiet(HG.accentText))
            .fixedSize()
    }

    private func agentRow(_ agent: AgentInfo) -> some View {
        let summary = AgentRowSummary(agent)
        let workerEntry = app.workerEntry(for: agent.id)
        let isExpanded = expandedWorkerIDs.contains(agent.id)
        let advice = app.workers?.advice
        let routineLine: String? = {
            guard app.workersSupported,
                  app.workers?.settings.suggestLocalWhenLow == true,
                  let advice,
                  advice.plan == agent.id,
                  let line = advice.line,
                  !line.isEmpty else {
                return nil
            }
            return line
        }()
        let record = workerEntry?.record
        let isInTable = planLimits.rows.contains { $0.id == agent.id }
        let showsWorkerLines = app.workersSupported && agent.state == .ready
        let checkingWorkers = app.isLoadingWorkers && app.workers == nil && !app.agents.isEmpty && app.workersSupport != .unsupported

        return VStack(alignment: .leading, spacing: 8) {
            if typeSize.isAccessibilitySize {
                VStack(alignment: .leading, spacing: 2) {
                    Text(verbatim: summary.title)
                        .type(.macRowStrong)
                        .foregroundStyle(HG.ink)
                        .help(summary.title)
                        .accessibilityAddTraits(.isHeader)
                    if let standing = summary.standing {
                        Text(standing)
                            .type(.macNote)
                            .foregroundStyle(HG.muted)
                    }
                }
            } else {
                HStack(alignment: .firstTextBaseline, spacing: 16) {
                    Text(verbatim: summary.title)
                        .type(.macRowStrong)
                        .foregroundStyle(HG.ink)
                        .lineLimit(2)
                        .help(summary.title)
                        .accessibilityAddTraits(.isHeader)
                    Spacer()
                    if let standing = summary.standing {
                        Text(standing)
                            .type(.macNote)
                            .foregroundStyle(HG.muted)
                            .multilineTextAlignment(.trailing)
                    }
                }
            }
            if let endpointMeta = summary.endpointMeta {
                Text(verbatim: endpointMeta)
                    .type(.macNote)
                    .foregroundStyle(HG.muted)
                    .fixedSize(horizontal: false, vertical: true)
            }
            if let endpointDetail = summary.endpointDetail {
                Text(verbatim: endpointDetail)
                    .type(.macNote)
                    .foregroundStyle(HG.muted)
                    .fixedSize(horizontal: false, vertical: true)
            }
            if checkingWorkers && !agent.usage.isEmpty && !isInTable {
                VStack(alignment: .leading, spacing: 4) {
                    Text(Copy.Workers.checkingStatus)
                    ForEach(Array(agent.usage.enumerated()), id: \.offset) { _, usage in
                        Text(usage.words())
                            .opacity(0.6)
                    }
                }
                .type(.macNote)
                .foregroundStyle(HG.muted)
                .fixedSize(horizontal: false, vertical: true)
            } else if showsWorkerLines {
                VStack(alignment: .leading, spacing: 4) {
                    if isInTable {
                        EmptyView()
                    } else if let usageLine = workerEntry?.usageLines().first {
                        Text(usageLine)
                    } else {
                        ForEach(Array(agent.usage.enumerated()), id: \.offset) { _, usage in
                            Text(usage.words())
                        }
                    }
                    if let outlook = workerEntry?.outlook {
                        Text(outlook.paceLine())
                    }
                    if let routineLine {
                        Text(routineLine).foregroundStyle(HG.ink)
                    }
                    if let record {
                        if record.sessions > 0 {
                            Button {
                                runsTarget = RunsTarget(agentID: agent.id, title: summary.title)
                            } label: {
                                Text(record.line(projectName: activeProjectName))
                                    .multilineTextAlignment(.leading)
                            }
                            .buttonStyle(.macQuiet(HG.muted, .macNote, height: 22))
                        } else {
                            Text(Copy.Workers.noFinishedSessions)
                        }
                    }
                    if isExpanded, let cost = workerEntry?.cost {
                        Text(cost.line(isLocal: false))
                    }
                    if isExpanded {
                        ForEach(Array(agent.notes.enumerated()), id: \.offset) { _, note in
                            Text.marked(note, code: Sized.mono, HG.muted)
                        }
                    }
                    if (!isInTable && (workerEntry?.usage.count ?? 0) > 1) || workerEntry?.cost != nil || !agent.notes.isEmpty {
                        Button {
                            if isExpanded { expandedWorkerIDs.remove(agent.id) } else { expandedWorkerIDs.insert(agent.id) }
                        } label: {
                            HStack(spacing: 4) {
                                Text(isExpanded ? Copy.Screen.labelShowLess : Copy.Screen.labelShowDetails) // words: draft
                                Chevron(direction: isExpanded ? .up : .down, width: 5, lineWidth: 1.3)
                            }
                        }
                        .buttonStyle(.macQuiet(HG.dim, .macNote, height: 20))
                        if isExpanded, !isInTable, let extras = workerEntry?.usageLines().dropFirst(), !extras.isEmpty {
                            ForEach(Array(extras.enumerated()), id: \.offset) { _, line in
                                Text(line)
                            }
                        }
                    }
                }
                .type(.macNote)
                .foregroundStyle(HG.muted)
                .fixedSize(horizontal: false, vertical: true)
            } else if summary.showsUsage {
                VStack(alignment: .leading, spacing: 4) {
                    ForEach(Array((isInTable ? [] : agent.usage).enumerated()), id: \.offset) { _, usage in
                        Text(usage.words())
                    }
                    if !agent.notes.isEmpty {
                        Button {
                            if isExpanded { expandedWorkerIDs.remove(agent.id) } else { expandedWorkerIDs.insert(agent.id) }
                        } label: {
                            Text(isExpanded ? Copy.Summary.less : Copy.Summary.details) // words: draft
                        }
                        .buttonStyle(.macQuiet(HG.dim, .macNote, height: 20))
                        if isExpanded {
                            ForEach(Array(agent.notes.enumerated()), id: \.offset) { _, note in
                                Text.marked(note, code: Sized.mono, HG.muted)
                            }
                        }
                    }
                }
                .type(.macNote)
                .foregroundStyle(HG.muted)
                .fixedSize(horizontal: false, vertical: true)
            }
            if summary.showsSetup {
                AgentSetup(
                    agent: agent,
                    client: app.client,
                    isFilled: false,
                    signIn: { await app.signIn(to: agent.id) },
                    stop: { await app.stopSigningIn(to: agent.id) },
                    lookAgain: { await app.lookForAgents() }
                )
            }
            if agent.canCheckUpdate == true, let client = app.client {
                AgentProgramButton(agent: agent, client: client, updating: true) { await app.lookForAgents() }
                    .id(agent.version)
            } else if summary.showsUpdateCopy, let updateCommand = agent.updateCommand {
                VStack(alignment: .leading, spacing: 6) {
                    if let outOfDateNote = summary.outOfDateNote {
                        Text.marked(outOfDateNote, code: Sized.mono, HG.muted)
                            .type(.macNote)
                            .foregroundStyle(HG.muted)
                            .fixedSize(horizontal: false, vertical: true)
                    }
                    CopyButton(label: Copy.Agents.copyCommand) { Clipboard.copy(updateCommand) }
                }
            }
        }
        .padding(.vertical, 14)
        .frame(maxWidth: .infinity, alignment: .leading)
        .overlay(alignment: .top) { Rule() }
    }

    // MARK: - Models

    private func toolsSection(_ snapshot: ToolsSnapshot) -> some View {
        VStack(alignment: .leading, spacing: 0) {
            MacLabel(Copy.Tools.title)
                .padding(.bottom, 6)
            Button { window.macPage = .tools } label: {
                HStack(spacing: 12) {
                    MacRowText(title: Copy.Tools.title, note: snapshot.summaryLine)
                    Chevron(direction: .forward, width: 5, lineWidth: 1.5)
                        .foregroundStyle(HG.dim)
                }
                .padding(.vertical, 10)
                .frame(minHeight: 48)
                .overlay(alignment: .top) { Rule() }
                .overlay(alignment: .bottom) { Rule() }
            }
            .buttonStyle(.row)
            .accessibilityElement(children: .combine)
        }
    }
}

private struct DownloadedModelsView: View {
    @Environment(AppModel.self) private var app
    @Environment(WindowModel.self) private var window
    @Environment(\.dynamicTypeSize) private var typeSize
    @State private var search = ""
    @State private var showsFoldersSheet = false

    private var work: ModelsWork? { app.modelsWork }

    private var rows: [ModelInfo] {
        work?.rows ?? app.models
    }

    private var filtered: [ModelInfo] {
        let query = search.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !query.isEmpty else { return rows }
        return rows.filter { model in
            [model.displayName, model.id, model.architecture, model.paramsLabel, model.quantFormat]
                .contains { $0.localizedStandardContains(query) }
        }
    }

    private var canGetModel: Bool {
        !(work?.hasLoaded == true && work?.supportsLocalModels == false)
    }

    var body: some View {
        VStack(spacing: 0) {
            TopBar {
                BackBarButton(title: Copy.Models.back) { window.backFromModelPage() }
                Spacer()
                if canGetModel {
                    Button(BrowserWords.search) { window.openModelPage(.getModel) }
                        .buttonStyle(.macPill(isFilled: false))
                }
            }
            ScrollView {
                VStack(alignment: .leading, spacing: 16) {
                    Text(BrowserWords.library).type(.macTitle).foregroundStyle(HG.ink)
                        .accessibilityAddTraits(.isHeader)
                    if let problem = work?.problem ?? app.problem {
                        ProblemLine(text: problem) {
                            work?.dismissProblem()
                            app.problem = nil
                        }
                    }
                    modelsSection
                }
                .frame(maxWidth: 640, alignment: .leading)
                .padding(.horizontal, 24).padding(.top, 8).padding(.bottom, 40)
                .frame(maxWidth: .infinity)
            }
        }
        .onAppear { app.refresh(all: true) }
        .sheet(isPresented: $showsFoldersSheet) {
            if let work = app.modelsWork {
                ModelFoldersSheet(work: work)
            }
        }
    }

    private var listNotice: ModelListNotice {
        ModelListNotice.make(
            modelsCount: rows.count,
            places: app.modelPlaces,
            usesLMStudio: app.usesLMStudio,
            lmStudioOnline: app.status?.lmStudioOnline ?? true,
            isLooking: work?.isLooking ?? false,
            hasLoaded: work?.hasLoaded ?? false,
            device: .mac
        )
    }

    @ViewBuilder
    private var modelsSection: some View {
        let list = rows
        let found = filtered
        let notice = listNotice
        VStack(alignment: .leading, spacing: 0) {
            if list.count > 1 || !search.isEmpty {
                TextField("", text: $search, prompt: Text(Copy.Models.search).foregroundStyle(HG.dim))
                    .textFieldStyle(.plain)
                    .type(.macRow)
                    .foregroundStyle(HG.ink)
                    .padding(.vertical, 8)
                    .overlay(alignment: .top) { Rule() }
                    .accessibilityLabel(Copy.Models.searchLabel)
            }

            if notice.hasPlaceIssues {
                ModelPlacesNoticeView(notice: notice) {
                    Outside.openPrivacyFilesAndFolders()
                }
                .padding(.vertical, 12)
                .overlay(alignment: .top) { Rule() }
            }

            if list.isEmpty {
                if notice.hasPlaceIssues {
                    Rule()
                } else {
                    emptyModels(for: notice)
                }
            } else {
                ForEach(found) { model in
                    let offers = rowOffers(for: model)
                    ModelListRow(
                        model: model,
                        download: work?.download(for: model),
                        offers: offers,
                        disabledOffers: Set(offers.filter { !canRun($0) }),
                        problem: work?.problem(for: model),
                        onOpen: { window.openModelPage(.model(model.id)) },
                        onOffer: { run($0) },
                        onDismissProblem: { work?.dismissProblem(for: model.id) }
                    )
                }
                if !found.isEmpty {
                    Rule()
                } else {
                    Text(Copy.Models.noMatch)
                        .type(.macRow)
                        .foregroundStyle(HG.muted)
                        .padding(.vertical, 12)
                }
            }

            if let work, !work.places.isEmpty || work.supportsLocalModels {
                placesFooter(work.places)
                    .padding(.top, 14)
            }
        }
    }

    @ViewBuilder
    private func emptyModels(for notice: ModelListNotice) -> some View {
        let isWaitingForFirstScan = work?.hasLoaded != true || work?.isLooking == true
        if isWaitingForFirstScan {
            Text(Copy.Models.looking)
                .type(.macRow)
                .foregroundStyle(HG.muted)
                .padding(.vertical, 12)
                .overlay(alignment: .top) { Rule() }
        } else if let line = notice.emptyLine {
            VStack(alignment: .leading, spacing: 14) {
                Text(line)
                    .type(.macRow)
                    .foregroundStyle(HG.muted)
                    .fixedSize(horizontal: false, vertical: true)
            }
            .padding(.vertical, 16)
            .frame(maxWidth: .infinity, alignment: .leading)
            .overlay(alignment: .top) { Rule() }
            .overlay(alignment: .bottom) { Rule() }
        }
    }

    @ViewBuilder
    private func placesFooter(_ places: [ModelPlace]) -> some View {
        let summary = ModelPlacesSummary.line(places: places)
        // words: draft
        let foldersButton = Button(Copy.Screen.labelModelFolders) { showsFoldersSheet = true }
            .buttonStyle(.macQuiet(HG.accentText))
            .fixedSize()

        if typeSize.isAccessibilitySize {
            VStack(alignment: .leading, spacing: 4) {
                if let summary {
                    Text(summary)
                        .type(.macNote)
                        .foregroundStyle(HG.dim)
                        .fixedSize(horizontal: false, vertical: true)
                }
                foldersButton
            }
        } else {
            HStack(alignment: .firstTextBaseline, spacing: 12) {
                if let summary {
                    Text(summary)
                        .type(.macNote)
                        .foregroundStyle(HG.dim)
                        .fixedSize(horizontal: false, vertical: true)
                        .frame(maxWidth: .infinity, alignment: .leading)
                } else {
                    Spacer(minLength: 0)
                }
                foldersButton
            }
        }
    }

    private func canRun(_ offer: ModelsWork.Offer) -> Bool {
        if case .load = offer, app.loading != nil { return false }
        if let work { return work.canRun(offer) }
        if case .cancelLoad = offer { return true }
        return app.loading == nil
    }

    private func rowOffers(for model: ModelInfo) -> [ModelsWork.Offer] {
        if let work { return work.offers(for: model) }
        if model.loaded { return [.unload(modelID: model.id)] }
        if model.fitsInMemory { return [.load(modelID: model.id, contextLength: 0)] }
        return []
    }

    private func run(_ offer: ModelsWork.Offer) {
        if case .unload = offer, app.sessions.contains(where: \.usesLoadedModel) {
            window.ask = .unload
            return
        }
        if app.modelsWork != nil {
            Task { await app.performModelOffer(offer) }
            return
        }
        switch offer {
        case let .load(modelID, contextLength):
            Task { await app.load(modelID, contextLength: contextLength) }
        case .unload:
            Task { await app.unloadModels() }
        case .cancelLoad:
            Task { await app.cancelLoading() }
        default:
            break
        }
    }
}

/// Inline sheet for viewing, adding, and forgetting model folders from This Mac.
private struct ModelFoldersSheet: View {
    @Environment(AppModel.self) private var app
    @Environment(\.dismiss) private var dismiss
    @Environment(\.dynamicTypeSize) private var typeSize

    let work: ModelsWork

    var body: some View {
        let rows = ModelFoldersSheetModel.rows(
            from: work.listedPlaces,
            customDestination: work.settings?.folder,
            hasLoadedSettings: work.settings != nil
        )
        let folderProblem = work.settingsProblem(for: .folders)
        let generalProblem = work.generalSettingsProblem

        VStack(alignment: .leading, spacing: 0) {
            // words: draft
            Text(Copy.Screen.labelModelFolders)
                .type(.macTitle)
                .foregroundStyle(HG.ink)
                .fixedSize(horizontal: false, vertical: true)
                .accessibilityAddTraits(.isHeader)
                .padding(.bottom, 14)

            ScrollView {
                VStack(alignment: .leading, spacing: 0) {
                    if rows.isEmpty {
                        Text(work.isLooking || !work.hasLoaded ? Copy.Models.looking : Copy.Models.noFolders)
                            .type(.macRow)
                            .foregroundStyle(HG.muted)
                            .fixedSize(horizontal: false, vertical: true)
                            .padding(.vertical, 12)
                            .frame(maxWidth: .infinity, alignment: .leading)
                            .overlay(alignment: .top) { Rule() }
                    } else {
                        ForEach(rows) { row in
                            placeRowView(row)
                        }
                    }

                    if ModelFoldersSheetModel.hasForgettableRow(rows) {
                        Text(Copy.Models.forgetFolderNote)
                            .type(.macNote)
                            .foregroundStyle(HG.muted)
                            .fixedSize(horizontal: false, vertical: true)
                            .padding(.top, 10)
                            .overlay(alignment: .top) { Rule() }
                    }
                }
            }
            .frame(maxHeight: 320)
            .scrollBounceBehavior(.basedOnSize)

            if let folderProblem {
                ProblemLine(text: folderProblem) { work.dismissSettingsProblem(for: .folders) }
                    .padding(.top, 10)
            }
            if let generalProblem, generalProblem != folderProblem {
                ProblemLine(text: generalProblem) { work.dismissProblem() }
                    .padding(.top, 10)
            }

            VStack(alignment: .leading, spacing: 12) {
                Text(PermissionHint.macDrives.text)
                    .type(.macNote)
                    .foregroundStyle(HG.muted)
                    .fixedSize(horizontal: false, vertical: true)

                if typeSize.isAccessibilitySize {
                    VStack(alignment: .leading, spacing: 8) {
                        buttons
                    }
                } else {
                    HStack(spacing: 10) {
                        Spacer(minLength: 0)
                        buttons
                    }
                }
            }
            .padding(.top, 14)
            .overlay(alignment: .top) { Rule() }
            .padding(.top, 12)
        }
        .padding(26)
        .frame(width: 500, alignment: .leading)
        .background(HG.raised)
        .preferredColorScheme(.dark)
        .tint(HG.accent)
        .onAppear {
            if work.settings == nil, !work.settingsUnsupported, work.supportsLocalModels {
                Task { await app.loadModelSettings() }
            }
        }
        .onReceive(NotificationCenter.default.publisher(for: NSApplication.didBecomeActiveNotification)) { _ in
            if work.listedPlaces.contains(where: { $0.state != .there }) {
                Task { await app.refreshModels(again: true) }
            }
        }
    }

    @ViewBuilder
    private var buttons: some View {
        // words: draft
        Button(Copy.Screen.labelDone) { dismiss() }
            .buttonStyle(.macPill(isFilled: false))
            .keyboardShortcut(.cancelAction)
        Button(Copy.Models.addFolder) { addFolder() }
            .buttonStyle(.macPill(isFilled: true))
    }

    private func placeRowView(_ row: ModelFolderRow) -> some View {
        let isBusy = work.isPlaceBusy(row.path)
        let showsOpenSetting = row.offersOpenSetting

        return Group {
            if typeSize.isAccessibilitySize {
                VStack(alignment: .leading, spacing: 4) {
                    Text(verbatim: row.name)
                        .type(.macRowStrong)
                        .foregroundStyle(HG.ink)
                        .fixedSize(horizontal: false, vertical: true)
                    if let count = row.countText {
                        Text(count)
                            .type(.macNote)
                            .foregroundStyle(HG.muted)
                    }
                    placePathAndProblem(row)
                    if showsOpenSetting || row.canForget {
                        ViewThatFits(in: .horizontal) {
                            HStack(spacing: 14) { placeActions(row, showsOpenSetting: showsOpenSetting, isBusy: isBusy) }
                            VStack(alignment: .leading, spacing: 4) { placeActions(row, showsOpenSetting: showsOpenSetting, isBusy: isBusy) }
                        }
                        .padding(.top, 2)
                    }
                }
                .frame(maxWidth: .infinity, alignment: .leading)
            } else {
                HStack(alignment: .top, spacing: 14) {
                    VStack(alignment: .leading, spacing: 2) {
                        HStack(alignment: .firstTextBaseline, spacing: 10) {
                            Text(verbatim: row.name)
                                .type(.macRowStrong)
                                .foregroundStyle(HG.ink)
                            if let count = row.countText {
                                Text(count)
                                    .type(.macNote)
                                    .foregroundStyle(HG.muted)
                                    .fixedSize()
                            }
                        }
                        placePathAndProblem(row)
                    }
                    .frame(maxWidth: .infinity, alignment: .leading)

                    if showsOpenSetting || row.canForget {
                        HStack(spacing: 14) {
                            placeActions(row, showsOpenSetting: showsOpenSetting, isBusy: isBusy)
                        }
                    }
                }
            }
        }
        .padding(.vertical, 10)
        .frame(minHeight: 54, alignment: .leading)
        .overlay(alignment: .top) { Rule() }
        .accessibilityElement(children: .contain)
    }

    @ViewBuilder
    private func placePathAndProblem(_ row: ModelFolderRow) -> some View {
        Text(verbatim: row.displayPath)
            .type(.macMono)
            .foregroundStyle(HG.dim)
            .textSelection(.enabled)
            .fixedSize(horizontal: false, vertical: true)
        if let problemLine = row.problemLine {
            Text(verbatim: problemLine)
                .type(.macNote)
                .foregroundStyle(HG.muted)
                .fixedSize(horizontal: false, vertical: true)
                .padding(.top, 2)
        }
    }

    @ViewBuilder
    private func placeActions(_ row: ModelFolderRow, showsOpenSetting: Bool, isBusy: Bool) -> some View {
        if showsOpenSetting {
            Button(Copy.Models.openSetting) { openAccessSetting() }
                .buttonStyle(.macQuiet(HG.accentText, .macRow))
                .fixedSize()
                .accessibilityLabel(Copy.Phrase.openSetting("\(Copy.Models.openSetting)", "\(row.name)"))
        }
        if row.canForget {
            Button(Copy.Models.forgetFolder) {
                Task { await app.forgetModelPlace(row.path) }
            }
            .buttonStyle(.macQuiet(HG.accentText, .macRow))
            .disabled(isBusy)
            .fixedSize()
            .accessibilityLabel(Copy.Phrase.forgetFolder("\(Copy.Models.forgetFolder)", "\(row.name)"))
        }
    }

    private func openAccessSetting() {
        if let open = work.onOpenAccessSetting {
            open()
        } else {
            Outside.openPrivacyFilesAndFolders()
        }
    }

    private func addFolder() {
        let panel = NSOpenPanel()
        panel.canChooseFiles = false
        panel.canChooseDirectories = true
        panel.canCreateDirectories = true
        panel.prompt = Copy.Models.addFolderPrompt
        panel.message = Copy.Models.addFolderMessage
        guard panel.runModal() == .OK, let url = panel.url else { return }
        Task { await app.addModelPlace(url.path) }
    }
}
