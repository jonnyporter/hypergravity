import SwiftUI

/// The Mac: its memory, its agents, and the models it has.
struct MacScreen: View {
    @EnvironmentObject private var appState: AppState
    @EnvironmentObject private var tipJar: TipJarManager
    @EnvironmentObject private var navigator: Navigator
    @Environment(\.scenePhase) private var scenePhase
    @Environment(\.dynamicTypeSize) private var typeSize

    @State private var agentsState: AgentsLoadState = .checking
    @State private var agentsChangeGeneration: UInt64 = 0
    @State private var isWatchingAgents = false
    @State private var agentsWatchToken = 0
    @State private var presentedAgentFallback: PresentedAgent?
    @State private var presentedPlaceFallback: PresentedPlace?
    @State private var showsAddable = false
    @State private var toolsSnapshot: ToolsSnapshot?
    @State private var isToolsSupported = false
    @State private var toolsGeneration: UInt64 = 0
    @State private var showsTools = false
    @State private var report = MorningReportAudioModel()
    @State private var workersResponse: WorkersResponse?
    @State private var workersSupport: APIClient.WorkersSupport?
    @State private var isLoadingWorkers = false
    @State private var workersProblem: String?
    @State private var workersGeneration: UInt64 = 0
    @State private var runsTarget: WorkersSheetTarget?

    private var work: ModelsWork? { appState.modelsWork }
    private var isOnTop: Bool { navigator.path.last == .mac && !showsTools }
    private var watchesLive: Bool {
        scenePhase == .active && isOnTop && !(appState.connectionIssue != nil && !appState.isConnected)
    }
    private var agentsTaskID: String {
        "\(watchesLive)-\(agentsWatchToken)-\(appState.networkGeneration)-\(appState.pairingGeneration)"
    }
    private var displayedAgents: [AgentInfo] { appState.agents }

    private var planLimits: PlanLimits {
        PlanLimits(agents: appState.agents, workers: workersResponse?.agents ?? []).leavingOutUnknown()
    }
    private var usageEntries: [WorkerEntry] {
        planLimits.usage.filter { WorkersScreenState.hasRecordedUsage($0) || ($0.record?.sessions ?? 0) > 0 }
    }
    private var effectiveAgentsState: AgentsLoadState {
        if appState.agentsUnsupported && displayedAgents.isEmpty { return .unsupported }
        if case .checking = agentsState, !displayedAgents.isEmpty { return .loaded }
        return agentsState
    }

    private var rows: [ModelInfo] {
        work?.rows ?? appState.models
    }

    var body: some View {
        VStack(spacing: 0) {
            ScreenHead(title: macName) {
                Button { navigator.open(.connection) } label: {
                    HStack(spacing: 8) {
                        Text(place)
                        Chevron().foregroundStyle(HG.dim)
                    }
                }
                .buttonStyle(.quiet(HG.muted, .label, alignment: .trailing))
                .accessibilityLabel(Copy.Screen.labelConnection2("\(place)"))
            }
            if let issue = appState.connectionIssue, !appState.isConnected {
                if PlacesScreenState.showsOfflinePlaces(
                    hasIssue: true,
                    isConnected: false,
                    cachedPlaces: appState.places
                ) {
                    offlinePlacesPage(issue: issue)
                } else {
                    OutOfReach(issue: issue)
                }
            } else {
                page
            }
        }
        .screen()
        .background {
            if let work {
                ModelsWorkWatcher(work: work, isActive: scenePhase == .active && isOnTop)
            }
        }
        .task(id: scenePhase == .active && isOnTop) {
            guard scenePhase == .active, isOnTop else { return }
            await appState.refreshModelsAndStatus()
            // Memory changes all the time. Old numbers would look like current ones.
            while !Task.isCancelled {
                try? await Task.sleep(for: .milliseconds(3500))
                guard !Task.isCancelled else { return }
                await appState.refreshLiveSilently()
            }
        }
        .task(id: "\(watchesLive)-\(appState.pairingGeneration)-\(appState.networkGeneration)") {
            if watchesLive { await loadReport() }
        }
        .task(id: agentsTaskID) {
            guard watchesLive else { return }
            await watchAgents()
        }
        .task(id: "\(watchesLive)-\(appState.pairingGeneration)-\(appState.networkGeneration)") {
            guard watchesLive else { return }
            async let toolsTask: Void = refreshToolsOnce()
            async let workersTask: Void = refreshWorkersOnce()
            async let identityTask: Void = appState.refreshDeviceIdentity()
            async let placesTask: Void = appState.refreshPlaces()
            async let guestsTask: Void = appState.refreshGuestLinks()
            _ = await (toolsTask, workersTask, identityTask, placesTask, guestsTask)
        }
        .onChange(of: appState.pairingGeneration) { _, _ in
            report.setInjectedReport(nil)
            toolsGeneration &+= 1
            toolsSnapshot = nil
            isToolsSupported = false
            showsTools = false
            workersGeneration &+= 1
            workersResponse = nil
            workersSupport = nil
            isLoadingWorkers = false
            workersProblem = nil
            runsTarget = nil
        }
        .sheet(item: $runsTarget) { target in
            WorkersSheetHost(target: target)
                .environmentObject(appState)
                .environmentObject(tipJar)
                .environmentObject(navigator)
        }
        .fullScreenCover(isPresented: $showsTools) {
            ToolsFlowView()
                .environmentObject(appState)
                .environmentObject(navigator)
        }
        .onChange(of: appState.pairingGeneration) { _, _ in
            agentsState = appState.agentsUnsupported ? .unsupported : (appState.agents.isEmpty ? .checking : .loaded)
            presentedAgentFallback = nil
            presentedPlaceFallback = nil
        }
        .onChange(of: isOnTop) { _, onTop in
            if !onTop {
                presentedAgentFallback = nil
                presentedPlaceFallback = nil
            }
        }
        .sheet(item: presentedPlace) { item in
            PlaceDetailSheet(
                placeID: item.id,
                initialPlace: item.initial,
                isOfflineReadOnly: appState.connectionIssue != nil && !appState.isConnected
            )
            .environmentObject(appState)
        }
        .sheet(item: presentedAgent) { item in
            AgentDetailSheet(
                agentID: item.id,
                initialAgent: item.initial,
                onAgentChanged: { agentsChangeGeneration &+= 1 }
            )
            .environmentObject(appState)
            .environmentObject(navigator)
        }
    }

    private var presentedPlace: Binding<PresentedPlace?> {
        Binding(
            get: {
                guard isOnTop, let id = navigator.placeDetailID else { return nil }
                if let live = appState.place(id: id) {
                    return PresentedPlace(id: id, initial: live)
                }
                if let fallback = presentedPlaceFallback, fallback.id == id {
                    return PresentedPlace(id: id, initial: fallback.initial)
                }
                return nil
            },
            set: { next in
                if next == nil {
                    navigator.closePlace()
                    presentedPlaceFallback = nil
                }
            }
        )
    }

    private func openPlace(_ place: PlaceInfo) {
        presentedPlaceFallback = PresentedPlace(id: place.id, initial: place)
        navigator.openPlace(place.id)
    }

    private var presentedAgent: Binding<PresentedAgent?> {
        Binding(
            get: {
                guard isOnTop, let id = navigator.agentDetailID else { return nil }
                if let live = appState.agent(id: id) {
                    return PresentedAgent(id: id, initial: live)
                }
                if let fallback = presentedAgentFallback, fallback.id == id {
                    return PresentedAgent(id: id, initial: fallback.initial)
                }
                return nil
            },
            set: { next in
                if next == nil {
                    navigator.closeAgent()
                    presentedAgentFallback = nil
                }
            }
        )
    }

    private var macName: String {
        appState.activeComputerTitle
    }

    private var place: String {
        guard appState.isConnected || appState.connectionIssue == nil else { return Copy.Screen.labelNotConnected }
        return (appState.connectionConfig?.activeRoute ?? .lan).place
    }

    private var currentNow: ModelNow? {
        work != nil ? work?.now : appState.serverStatus?.model
    }

    private var previousModel: LastModel? {
        work != nil ? work?.lastModel : appState.serverStatus?.lastModel
    }

    private var canGetModel: Bool {
        !(work?.hasLoaded == true && work?.supportsLocalModels == false)
    }

    private var activeLoading: (id: String, name: String, progress: Double?)? {
        if let row = rows.first(where: { $0.state == .loading }) {
            return (row.id, row.displayName, row.progress.flatMap { $0 > 0 ? $0 : nil })
        }
        if let now = currentNow, now.state == .loading {
            return (now.modelID, now.displayName, now.progress.flatMap { $0 > 0 ? $0 : nil })
        }
        return nil
    }

    private var page: some View {
        ScreenPage {
            VStack(spacing: 0) {
                memory
                hardwareSection
                if appState.activeComputerIsMac {
                    MacPermissionCheck().padding(.horizontal, Space.side)
                    if appState.deviceIdentity?.rights == .all, appState.deviceIdentity?.kind == .phone {
                        Button { navigator.open(.macCheck) } label: {
                            LinkRowLabel(title: ScreenWords.remote, note: ScreenWords.remoteDetail)
                        }
                        .buttonStyle(.row)
                        .padding(.horizontal, Space.side)
                    }
                }
                ModelDestinations(count: rows.count, library: { navigator.open(.downloadedModels) },
                                  search: canGetModel ? { navigator.open(.getModel) } : nil)
                    .padding(.horizontal, Space.side)
                    .padding(.top, 24)
                if !planLimits.isEmpty {
                    VStack(alignment: .leading, spacing: 8) {
                        SectionLabel(Copy.Limits.heading)
                        PlanLimitsTable(limits: planLimits, text: .small, note: .label, isNarrow: true)
                    }
                    .padding(.horizontal, Space.side)
                    .padding(.top, 24)
                }
                agentsSection
                    .padding(.horizontal, Space.side)
                    .padding(.top, 26)
                ComputersSection(onSelectPlace: openPlace)
                    .padding(.horizontal, Space.side)
                    .padding(.top, 26)
                MorningLink(active: watchesLive, unreadOnly: false)
                    .id(appState.pairingGeneration)
                    .padding(.horizontal, Space.side)
                if report.canReadAloud {
                    HStack {
                        Text(Copy.Speaking.morningReport).type(.row).foregroundStyle(HG.ink)
                        Spacer()
                        ReadAloudControl(target: .morningReport) { report.toggleReadAloud() }
                    }.padding(.horizontal, Space.side)
                    if let error = report.error { WorkProblem(text: error.message) }
                }
                if !usageEntries.isEmpty {
                    usageSection
                        .padding(.horizontal, Space.side)
                        .padding(.top, 26)
                }
                VStack(spacing: 0) {
                    ThisDeviceSection()
                    toolsSection
                    Rule()
                }
                .padding(.horizontal, Space.side)
                .padding(.top, 34)
                if PlacesScreenState.showsGuestLinksSection(links: appState.guestLinks, support: appState.guestsSupport) {
                    GuestLinksSection()
                        .padding(.horizontal, Space.side)
                        .padding(.top, 26)
                }
                if let client = appState.apiClient {
                    SupportReportButton(client: client, isQuiet: true)
                        .padding(.horizontal, Space.side)
                        .padding(.top, 26)
                }
            }
        }
        .pullForNews {
            await appState.refreshModelsAndStatus()
            if appState.isConnected {
                async let identityTask: Void = appState.refreshDeviceIdentity()
                async let placesTask: Void = appState.refreshPlaces()
                async let guestsTask: Void = appState.refreshGuestLinks()
                await refreshAgentsOnce(again: true)
                await refreshWorkersOnce()
                await refreshToolsOnce()
                await loadReport()
                _ = await (identityTask, placesTask, guestsTask)
            }
        }
    }

    private func offlinePlacesPage(issue: ConnectionIssue) -> some View {
        ScreenPage {
            VStack(spacing: 0) {
                VStack(spacing: 8) {
                    QuietHole(size: 140).padding(.top, 18).padding(.bottom, 8)
                    Text(issue.title).type(.title).foregroundStyle(HG.ink).accessibilityAddTraits(.isHeader)
                    Text(issue.message).type(.body).foregroundStyle(HG.muted)
                }
                .multilineTextAlignment(.center)
                .fixedSize(horizontal: false, vertical: true)
                .padding(.horizontal, 28)

                ComputersSection(isOfflineReadOnly: true, onSelectPlace: openPlace)
                    .padding(.horizontal, Space.side)
                    .padding(.top, 24)
                    .opacity(0.75)

                if PlacesScreenState.showsGuestLinksSection(links: appState.guestLinks, support: appState.guestsSupport) {
                    GuestLinksSection(isOfflineReadOnly: true)
                        .padding(.horizontal, Space.side)
                        .padding(.top, 26)
                        .opacity(0.75)
                }
            }
        } bottom: {
            if issue.isFixedByPairing {
                Button(issue.pairingActionTitle) { navigator.open(.pairAgain) }.buttonStyle(.pill())
            } else {
                Button(appState.isRefreshing ? Copy.Screen.labelRetrying2 : Copy.Screen.labelTryAgain) { Task { await appState.refreshAll() } }
                    .buttonStyle(.pill())
                    .disabled(appState.isRefreshing)
            }
        }
    }

    private var usageSection: some View {
        VStack(alignment: .leading, spacing: 0) {
            SectionLabel(Copy.Workers.usageHeading)
                .padding(.bottom, 8)
            if let workersProblem {
                NoticeLine(text: workersProblem, isProblem: true) { self.workersProblem = nil }
                    .padding(.bottom, 8)
            }
            LazyVStack(alignment: .leading, spacing: 0) {
                ForEach(Array(usageEntries.enumerated()), id: \.element.id) { index, entry in
                    usageRow(entry, hasRule: index > 0)
                }
                Rule()
            }
            .opacity(workersProblem != nil ? 0.6 : 1)
        }
    }

    @ViewBuilder
    private func usageRow(_ entry: WorkerEntry, hasRule: Bool) -> some View {
        let costLine = entry.cost?.line(isLocal: entry.isLocal) ?? Copy.Workers.noCostReported
        let name = entry.isLocal ? Copy.Places.local(on: .phone) : entry.name
        let hasHistory = WorkersScreenState.hasRecordedUsage(entry) || (entry.record?.sessions ?? 0) > 0
        if let days = entry.cost?.byDay, !days.isEmpty {
            DisclosureGroup {
                ForEach(days) { day in UsageDay(day: day, local: entry.isLocal) }
                Button(Copy.Screen.labelShowSessions) {
                    runsTarget = .workerRuns(agentID: entry.id, agentName: name, path: nil)
                }
                .plainButton()
            } label: {
                LinkRowLabel(title: name, note: costLine, minHeight: 58, hasRule: hasRule, hasArrow: false)
            }
            .type(.small)
        } else if hasHistory {
            Button {
                runsTarget = .workerRuns(agentID: entry.id, agentName: name, path: nil)
            } label: {
                LinkRowLabel(title: name, note: costLine, minHeight: 58, hasRule: hasRule)
            }
            .buttonStyle(.row)
            .accessibilityElement(children: .combine)
            .accessibilityAddTraits(.isButton)
        } else {
            LinkRowLabel(title: name, note: costLine, minHeight: 58, hasRule: hasRule, hasArrow: false)
                .accessibilityElement(children: .combine)
        }
    }

    private func refreshWorkersOnce() async {
        guard let client = appState.apiClient else { return }
        let expectedGeneration = appState.pairingGeneration
        workersGeneration &+= 1
        let requestGeneration = workersGeneration
        isLoadingWorkers = true
        defer {
            if requestGeneration == workersGeneration {
                isLoadingWorkers = false
            }
        }
        do {
            let response = try await client.fetchWorkers(days: 7)
            guard !Task.isCancelled,
                  appState.pairingGeneration == expectedGeneration,
                  appState.apiClient === client,
                  requestGeneration == workersGeneration else { return }
            workersSupport = .supported
            workersResponse = response
            appState.take(workers: response)
            workersProblem = nil
        } catch let error as APIError where error.statusCode == 404 || error.statusCode == 405 {
            guard appState.pairingGeneration == expectedGeneration,
                  appState.apiClient === client,
                  requestGeneration == workersGeneration else { return }
            workersSupport = .unsupported
            workersResponse = nil
            workersProblem = nil
        } catch {
            guard !error.isCancellation,
                  appState.pairingGeneration == expectedGeneration,
                  appState.apiClient === client,
                  requestGeneration == workersGeneration else { return }
            if workersResponse == nil {
                workersSupport = .unavailable
                workersProblem = nil
            } else {
                workersProblem = appState.message(for: error) ?? error.localizedDescription
            }
        }
    }

    @ViewBuilder
    private var toolsSection: some View {
        if isToolsSupported, let snapshot = toolsSnapshot {
            Button {
                showsTools = true
            } label: {
                LinkRowLabel(
                    title: Copy.Tools.title,
                    note: snapshot.summaryLine,
                    minHeight: 62
                )
            }
            .buttonStyle(.row)
            .accessibilityElement(children: .combine)
            .accessibilityAddTraits(.isButton)
        }
    }

    private func loadReport() async {
        guard let client = appState.apiClient else { return }
        await report.load { try? await client.fetchMorningReportSummary() }
    }

    private func refreshToolsOnce() async {
        guard let client = appState.apiClient else { return }
        let expectedGeneration = appState.pairingGeneration
        toolsGeneration &+= 1
        let requestGeneration = toolsGeneration
        do {
            let result = try await client.fetchToolsStatus()
            guard !Task.isCancelled,
                  appState.pairingGeneration == expectedGeneration,
                  appState.apiClient === client,
                  requestGeneration == toolsGeneration else { return }
            isToolsSupported = result.isSupported
            toolsSnapshot = result.snapshot
        } catch {
            // Leave the last verified state intact on transient errors; hide until supported.
            return
        }
    }

    private var agentsSection: some View {
        let present = MacPageAgents.present(displayedAgents)
        let addable = MacPageAgents.addable(displayedAgents)
        return VStack(alignment: .leading, spacing: 0) {
            SectionLabel(Copy.FirstStart.agentsHeading)
                .padding(.bottom, 8)

            if case .unsupported = effectiveAgentsState {
                agentsNotice(Copy.FirstStart.updateMacForAgents)
            } else if !displayedAgents.isEmpty {
                VStack(alignment: .leading, spacing: 0) {
                    ForEach(present) { agent in
                        agentRow(agent)
                    }
                    if !addable.isEmpty {
                        Button { showsAddable.toggle() } label: {
                            HStack(spacing: 12) {
                                Text(Copy.Agents.addAnAgent).type(.row).foregroundStyle(HG.muted)
                                Spacer(minLength: 8)
                                Chevron().foregroundStyle(HG.dim).rotationEffect(.degrees(showsAddable ? 90 : 0))
                            }
                            .frame(maxWidth: .infinity, minHeight: 54, alignment: .leading)
                            .contentShape(Rectangle())
                        }
                        .buttonStyle(.row)
                        .overlay(alignment: .top) { Rule() }
                        .accessibilityValue(showsAddable ? Copy.Agents.shown : Copy.Agents.hidden)
                        if showsAddable {
                            ForEach(addable) { agent in
                                addableRow(agent)
                            }
                        }
                    }
                    Rule()
                }
            } else {
                switch effectiveAgentsState {
                case .checking:
                    HStack(spacing: 12) {
                        StatusMark(kind: .working, size: 14)
                        Text(Copy.Agents.checking)
                            .type(.small)
                            .foregroundStyle(HG.muted)
                    }
                    .frame(maxWidth: .infinity, minHeight: 54, alignment: .leading)
                    .overlay(alignment: .top) { Rule() }
                    .overlay(alignment: .bottom) { Rule() }
                case .loaded:
                    agentsNotice(Copy.FirstStart.noAgentsFound)
                case let .failed(message):
                    ProblemText(message)
                        .padding(.vertical, 14)
                        .overlay(alignment: .top) { Rule() }
                        .overlay(alignment: .bottom) { Rule() }
                case .unsupported:
                    agentsNotice(Copy.FirstStart.updateMacForAgents)
                }
            }
        }
    }

    private func agentsNotice(_ text: String) -> some View {
        Text(text)
            .type(.small)
            .foregroundStyle(HG.muted)
            .fixedSize(horizontal: false, vertical: true)
            .padding(.vertical, 14)
            .frame(maxWidth: .infinity, alignment: .leading)
            .overlay(alignment: .top) { Rule() }
            .overlay(alignment: .bottom) { Rule() }
    }

    private func openAgent(_ agent: AgentInfo) {
        presentedAgentFallback = PresentedAgent(id: agent.id, initial: agent)
        navigator.openAgent(agent.id)
    }

    private func agentRow(_ agent: AgentInfo) -> some View {
        let advice = workersSupport == .supported
            ? workersResponse?.agents.first { $0.id == agent.id }.flatMap {
                WorkersScreenState.adviceLine(for: $0, advice: workersResponse?.advice,
                                              suggestLocalWhenLow: workersResponse?.settings.suggestLocalWhenLow ?? true)
            }
            : nil
        let inTable = planLimits.rows.contains { $0.id == agent.id }
        let line = MacPageAgents.line(for: agent, advice: advice, isInPlanTable: inTable)
        let signsIn = MacPageAgents.offersSignIn(agent, on: .phone)
        return HStack(spacing: 12) {
            Button { openAgent(agent) } label: {
                HStack(spacing: 12) {
                    VStack(alignment: .leading, spacing: 2) {
                        agentHeader(agent)
                        if let line {
                            Text(line)
                                .type(.label)
                                .foregroundStyle(HG.muted)
                                .lineLimit(typeSize.isAccessibilitySize ? nil : 2)
                                .fixedSize(horizontal: false, vertical: true)
                        }
                    }
                    .frame(maxWidth: .infinity, alignment: .leading)
                    if !signsIn { Chevron().foregroundStyle(HG.dim) }
                }
                .padding(.vertical, 12)
                .frame(maxWidth: .infinity, minHeight: 54, alignment: .leading)
                .contentShape(Rectangle())
            }
            .buttonStyle(.row)
            .accessibilityElement(children: .combine)
            .accessibilityAddTraits(.isButton)
            .accessibilityHint(Copy.Agents.detailHint)
            if signsIn {
                Button(Copy.Agents.signIn) {
                    Task {
                        // The page of the agent shows the code, the link and anything that went wrong.
                        if await appState.signIn(to: agent.id) == nil { agentsChangeGeneration &+= 1 }
                        openAgent(agent)
                        agentsWatchToken &+= 1
                    }
                }
                .buttonStyle(.quiet(HG.accentText, .small, alignment: .trailing))
                .accessibilityLabel(Copy.Agents.signInTo(agent.displayName))
                .fixedSize()
            }
        }
        .overlay(alignment: .top) { Rule() }
    }

    @ViewBuilder
    private func addableRow(_ agent: AgentInfo) -> some View {
        Group {
            if agent.kind == .builtin, agent.install != nil, let client = appState.apiClient {
                AgentProgramButton(agent: agent, client: client, openRow: { openAgent(agent) }) {
                    await appState.lookForAgents(again: true)
                    agentsChangeGeneration &+= 1
                }
            } else {
                Button { openAgent(agent) } label: {
                    HStack(spacing: 12) {
                        Text(agent.displayName)
                            .type(.rowStrong)
                            .foregroundStyle(HG.ink)
                            .frame(maxWidth: .infinity, alignment: .leading)
                        Chevron().foregroundStyle(HG.dim)
                    }
                    .frame(minHeight: 54)
                    .contentShape(Rectangle())
                }
                .buttonStyle(.row)
            }
        }
        .overlay(alignment: .top) { Rule() }
    }

    @ViewBuilder
    private func agentHeader(_ agent: AgentInfo) -> some View {
        let status = Copy.Agents.statusLabel(for: agent)
        if typeSize.isAccessibilitySize {
            stackedAgentHeader(agent, status: status)
        } else {
            ViewThatFits(in: .horizontal) {
                HStack(alignment: .firstTextBaseline, spacing: 12) {
                    Text(agent.displayName)
                        .type(.rowStrong)
                        .foregroundStyle(HG.ink)
                        .lineLimit(1)
                        .truncationMode(.tail)
                        .accessibilityAddTraits(.isHeader)
                    Spacer(minLength: 8)
                    Text(status)
                        .type(.label)
                        .foregroundStyle(HG.muted)
                        .fixedSize(horizontal: true, vertical: false)
                }
                stackedAgentHeader(agent, status: status)
            }
        }
    }

    private func stackedAgentHeader(_ agent: AgentInfo, status: String) -> some View {
        VStack(alignment: .leading, spacing: 2) {
            Text(agent.displayName)
                .type(.rowStrong)
                .foregroundStyle(HG.ink)
                .lineLimit(2)
                .accessibilityAddTraits(.isHeader)
            Text(status)
                .type(.label)
                .foregroundStyle(HG.muted)
                .fixedSize(horizontal: false, vertical: true)
        }
    }

    // Polls directly so 404, empty 200, and non-404 errors stay distinct while MacScreen is visible.
    private func watchAgents() async {
        guard let client = appState.apiClient else { return }
        isWatchingAgents = true
        defer { isWatchingAgents = false }
        let expectedGeneration = appState.pairingGeneration
        while !Task.isCancelled, appState.pairingGeneration == expectedGeneration, appState.apiClient === client {
            let requestGeneration = agentsChangeGeneration
            let appGeneration = appState.agentsGeneration
            do {
                let result = try await client.fetchAgentsExact(inView: true)
                guard !Task.isCancelled,
                      appState.pairingGeneration == expectedGeneration,
                      appState.apiClient === client else { return }
                guard requestGeneration == agentsChangeGeneration,
                      appGeneration == appState.agentsGeneration else {
                    try? await Task.sleep(for: .seconds(2))
                    continue
                }
                let previousAgents = displayedAgents
                applyAgentsResult(result)
                if case let .loaded(found) = result {
                    if workersSupport != .unsupported,
                       WorkersScreenState.shouldRefreshWorkers(
                           previousAgents: previousAgents,
                           updatedAgents: found,
                           workersAgents: workersResponse?.agents ?? []
                       ) {
                        Task { await refreshWorkersOnce() }
                    }
                    // This page also says what is left of their plans, which goes on changing.
                    await AgentInfo.pause { appState.agents }
                    continue
                }
                return
            } catch {
                guard !Task.isCancelled,
                      appState.pairingGeneration == expectedGeneration,
                      appState.apiClient === client else { return }
                if requestGeneration == agentsChangeGeneration,
                   appGeneration == appState.agentsGeneration {
                    applyAgentsError(error)
                }
                try? await Task.sleep(for: .seconds(2))
            }
        }
    }

    // Sends a single request so pull-to-refresh ends right away while watchAgents follows checks.
    private func refreshAgentsOnce(again: Bool) async {
        guard let client = appState.apiClient else { return }
        let expectedGeneration = appState.pairingGeneration
        agentsChangeGeneration &+= 1
        let requestGeneration = agentsChangeGeneration
        let appGeneration = appState.agentsGeneration
        do {
            let result = try await client.fetchAgentsExact(again: again)
            guard !Task.isCancelled,
                  appState.pairingGeneration == expectedGeneration,
                  appState.apiClient === client,
                  requestGeneration == agentsChangeGeneration,
                  appGeneration == appState.agentsGeneration else { return }
            applyAgentsResult(result)
            if case let .loaded(found) = result,
               !isWatchingAgents,
               watchesLive,
               found.contains(where: \.isAboutToChange) {
                agentsWatchToken &+= 1
            }
        } catch {
            guard !Task.isCancelled,
                  appState.pairingGeneration == expectedGeneration,
                  appState.apiClient === client,
                  requestGeneration == agentsChangeGeneration,
                  appGeneration == appState.agentsGeneration else { return }
            applyAgentsError(error)
        }
    }

    private func applyAgentsResult(_ result: AgentsFetchResult) {
        switch result {
        case let .loaded(found):
            appState.takeAgents(found, unsupported: false)
            agentsState = .loaded
        case .unsupported:
            appState.takeAgents([], unsupported: true)
            agentsState = .unsupported
        }
    }

    private func applyAgentsError(_ error: Error) {
        guard !error.isCancellation else { return }
        if displayedAgents.isEmpty {
            let message = appState.message(for: error)?.trimmingCharacters(in: .whitespacesAndNewlines)
            agentsState = .failed((message?.isEmpty == false) ? message! : Copy.FirstStart.agentsLoadFailed)
        }
    }

    @ViewBuilder
    private var memory: some View {
        let share = MemoryShare(status: appState.serverStatus, models: rows)
        let state = appState.sessions.first(where: \.isActive)?.activeState ?? .idle
        MemoryHole(
            share: share,
            state: appState.isConnected ? BlackHoleState(state) : .idle,
            size: 250, lineWidth: 5, gap: 3,
            touch: .turnAndRipple,
            isCovered: !isOnTop
        )
        .modelFlow(appState.isConnected ? currentNow : nil)
        .padding(.top, 8)
        if appState.isLegacyLoad, let load = appState.load {
            VStack(spacing: 6) {
                Text(Copy.Screen.labelLoading("\(appState.displayName(for: load.modelID))"))
                    .type(.heading)
                    .foregroundStyle(HG.ink)
                Text(load.progress.map { "\(ModelRowWords.percent($0))%" } ?? Copy.Models.preparing)
                    .type(.body)
                    .foregroundStyle(HG.muted)
                Button(Copy.Screen.labelViewProgress) { navigator.open(.loading) }
                    .buttonStyle(.quiet(HG.accentText, .small))
            }
            .multilineTextAlignment(.center)
            .padding(.horizontal, 28)
            .padding(.top, 14)
        } else if let loading = activeLoading {
            VStack(spacing: 6) {
                Text(Copy.Screen.labelLoading("\(loading.name)"))
                    .type(.heading)
                    .foregroundStyle(HG.ink)
                Text(loading.progress.map { "\(ModelRowWords.percent($0))%" } ?? Copy.Models.preparing)
                    .type(.body)
                    .foregroundStyle(HG.muted)
                Button(Copy.Models.cancel) {
                    Task { await appState.performModelOffer(.cancelLoad(modelID: loading.id)) }
                }
                .buttonStyle(.pill(.outlined, height: 44, fillsWidth: false))
                .disabled(work?.isCancellingLoad ?? false)
                .padding(.top, 4)
            }
            .multilineTextAlignment(.center)
            .padding(.horizontal, 28)
            .padding(.top, 14)
        } else {
            if let share {
                ViewThatFits(in: .horizontal) {
                    HStack(spacing: 18) { legends(share) }
                    HStack(spacing: 10) { legends(share) }
                    VStack(alignment: .leading, spacing: 6) { legends(share) }
                }
                .padding(.horizontal, Space.side)
                .padding(.top, 14)
                // The ring says the same in one sentence.
                .accessibilityHidden(true)
            }
            if let note = MemoryWords.note(status: appState.serverStatus, share: share) {
                Text(note)
                    .type(.label)
                    .foregroundStyle(HG.muted)
                    .multilineTextAlignment(.center)
                    .fixedSize(horizontal: false, vertical: true)
                    .padding(.horizontal, 28)
                    .padding(.top, 8)
            }
            if currentNow != nil || previousModel != nil {
                TimelineView(.periodic(from: .now, by: 30)) { context in
                    if let line = ModelNowLine.make(now: currentNow, lastModel: previousModel, at: context.date) {
                        CurrentModelLine(
                            line: line,
                            inUse: currentNow?.doing != nil || appState.sessions.contains(where: \.usesLoadedModel),
                            enabled: appState.isConnected && appState.deviceRights == .all && currentNow.map { work?.isBusy($0.modelID) == false } == true
                        ) {
                            guard let model = currentNow, model.doing == nil,
                                  !appState.sessions.contains(where: \.usesLoadedModel) else { return }
                            Task { await appState.performModelOffer(.unload(modelID: model.modelID)) }
                        }
                        .padding(.horizontal, 28)
                        .padding(.top, 10)
                    }
                }
            }
        }
    }

    @ViewBuilder
    private var hardwareSection: some View {
        if let hw = appState.serverStatus?.hardware {
            let gpuLine = HardwareWords.gpuLine(for: hw)
            let vramLine = HardwareWords.vramLine(for: hw)
            let memLine = HardwareWords.memoryLine(for: hw, status: appState.serverStatus)
            let sysLine = HardwareWords.systemLine(for: hw)
            if gpuLine != nil || vramLine != nil || memLine != nil || sysLine != nil {
                VStack(alignment: .leading, spacing: 0) {
                    SectionLabel(Copy.Hardware.heading)
                        .padding(.bottom, 8)
                    if let gpuLine {
                        hardwareRow(Copy.Hardware.gpu, value: gpuLine, hasRule: false)
                    }
                    if let vramLine {
                        VStack(alignment: .leading, spacing: 6) {
                            hardwareRow(Copy.Hardware.vram, value: vramLine, hasRule: gpuLine != nil)
                            if let ratio = hw.vramUsageRatio {
                                GeometryReader { proxy in
                                    ZStack(alignment: .leading) {
                                        Capsule().fill(HG.rule)
                                        Capsule().fill(HG.accent)
                                            .frame(width: max(4, proxy.size.width * ratio))
                                    }
                                }
                                .frame(height: 4)
                                .padding(.bottom, 10)
                            }
                        }
                    }
                    if let memLine {
                        hardwareRow(
                            hw.memoryUnified ? Copy.Hardware.unifiedMemory : Copy.Hardware.memory,
                            value: memLine,
                            hasRule: gpuLine != nil || vramLine != nil
                        )
                    }
                    if let sysLine {
                        hardwareRow(
                            Copy.Hardware.system,
                            value: sysLine,
                            hasRule: gpuLine != nil || vramLine != nil || memLine != nil
                        )
                    }
                    Rule()
                }
                .padding(.horizontal, Space.side)
                .padding(.top, 22)
            }
        }
    }

    private func hardwareRow(_ title: String, value: String, hasRule: Bool) -> some View {
        VStack(alignment: .leading, spacing: 2) {
            Text(title)
                .type(.label)
                .foregroundStyle(HG.dim)
            Text(value)
                .type(.row)
                .foregroundStyle(HG.ink)
                .fixedSize(horizontal: false, vertical: true)
        }
        .frame(maxWidth: .infinity, alignment: .leading)
        .padding(.vertical, 10)
        .overlay(alignment: .top) { if hasRule { Rule() } }
        .accessibilityElement(children: .combine)
    }

    @ViewBuilder
    private func legends(_ share: MemoryShare) -> some View {
        legend(HG.accent, Copy.Screen.labelModel, share.isModelKnown ? MemoryWords.short(share.model) : "?")
        legend(HG.dim, Copy.Screen.labelApps, MemoryWords.short(share.apps))
        legend(HG.rule, Copy.Screen.labelFree, MemoryWords.short(share.free))
    }

    private func legend(_ color: Color, _ title: String, _ value: String) -> some View {
        HStack(spacing: 8) {
            Circle().fill(color).frame(width: 10, height: 10)
            Text(title).type(.label).foregroundStyle(HG.muted)
            Text(value).type(.monoSmall).foregroundStyle(HG.ink)
        }
        .fixedSize()
    }
}

struct DownloadedModelsScreen: View {
    @EnvironmentObject private var appState: AppState
    @EnvironmentObject private var navigator: Navigator
    @Environment(\.scenePhase) private var scenePhase
    @Environment(\.dynamicTypeSize) private var typeSize
    @State private var filter: ModelListFilter = .all
    @State private var search = ""
    @State private var isSearching = false
    @FocusState private var searchHasFocus: Bool
    @State private var pendingUnload: ModelsWork.Offer?

    private var work: ModelsWork? { appState.modelsWork }
    private var rows: [ModelInfo] {
        work?.rows ?? appState.models
    }

    private var filtered: [ModelInfo] {
        let words = search.trimmingCharacters(in: .whitespacesAndNewlines)
        let matching = rows.filter { model in
            filter.takes(model) && (words.isEmpty
                || [model.displayName, model.id, model.architecture, model.paramsLabel, model.quantFormat]
                    .contains { $0.localizedCaseInsensitiveContains(words) })
        }
        guard work == nil else { return matching }
        return matching
            .enumerated()
            .sorted { rank($0.element) == rank($1.element) ? $0.offset < $1.offset : rank($0.element) < rank($1.element) }
            .map(\.element)
    }

    private func rank(_ model: ModelInfo) -> Int { model.loaded ? 0 : (model.fitsInMemory ? 1 : 2) }

    private var canGetModel: Bool {
        !(work?.hasLoaded == true && work?.supportsLocalModels == false)
    }

    var body: some View {
        VStack(spacing: 0) {
            ScreenHead(title: BrowserWords.library)
            ScreenPage {
                VStack(alignment: .leading, spacing: 16) {
                    if canGetModel {
                        Button(BrowserWords.search) { navigator.open(.getModel) }
                            .buttonStyle(.pill(.outlined, height: 46))
                    }
                    modelsSection
                }
                .padding(.horizontal, Space.side)
                .padding(.top, 8)
            }
            .pullForNews { await appState.refreshModelsAndStatus() }
            .scrollDismissesKeyboard(.interactively)
        }
        .screen()
        .background {
            if let work {
                ModelsWorkWatcher(work: work, isActive: scenePhase == .active && navigator.path.last == .downloadedModels)
            }
        }
        .task { await appState.refreshModelsAndStatus() }
        .modifier(UnloadConfirmation(appState: appState, pendingOffer: $pendingUnload))
    }

    @ViewBuilder
    private var modelsSection: some View {
        let list = rows
        let found = filtered
        let listNotice = ModelListNotice.make(
            modelsCount: list.count,
            places: work?.listedPlaces ?? appState.modelPlaces,
            usesLMStudio: work?.usesLMStudio ?? appState.usesLMStudio,
            lmStudioOnline: appState.serverStatus?.lmStudioOnline ?? true,
            isLooking: work?.isLooking ?? appState.isLookingForModels,
            hasLoaded: work?.hasLoaded ?? appState.hasLoadedModels,
            device: .phone
        )

        VStack(alignment: .leading, spacing: 0) {
            if let problem = work?.problem {
                NoticeLine(text: problem, isProblem: true) {
                    work?.dismissProblem()
                }
                .padding(.bottom, 12)
            }

            HStack(spacing: 0) {
                SectionLabel(filter.heading)
                Menu {
                    Picker(Copy.Screen.labelShow, selection: $filter) {
                        ForEach(ModelListFilter.allCases) { Text($0.title).tag($0) }
                    }
                } label: {
                    IconView(.filter)
                }
                .buttonStyle(.icon(isActive: filter != .all))
                .accessibilityLabel(Copy.Screen.labelFilterModels)
                .accessibilityValue(filter.title)
                IconButton(.search, isSearching ? Copy.Screen.labelCloseSearch : Copy.Screen.labelSearchModels, isActive: isSearching) {
                    isSearching.toggle()
                    search = ""
                    searchHasFocus = isSearching
                }
                .padding(.trailing, -12)
            }

            if isSearching {
                TextField("", text: $search, prompt: Text(Copy.Screen.labelNameSizeOrType).foregroundStyle(HG.dim))
                    .type(.body)
                    .foregroundStyle(HG.ink)
                    .textInputAutocapitalization(.never)
                    .autocorrectionDisabled()
                    .focused($searchHasFocus)
                    .submitLabel(.done)
                    .frame(minHeight: 44)
                    .overlay(alignment: .top) { Rule() }
                    .accessibilityLabel(Copy.Screen.labelSearchModels)
            }

            if listNotice.hasPlaceIssues {
                ModelPlacesNoticeView(notice: listNotice)
                    .padding(.vertical, 12)
                    .overlay(alignment: .top) { Rule() }
            }

            if list.isEmpty {
                if listNotice.hasPlaceIssues {
                    Rule()
                } else {
                    emptyModels(for: listNotice)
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
                        onOpen: { navigator.open(.model(model.id)) },
                        onOffer: { run($0) },
                        onDismissProblem: { work?.dismissProblem(for: model.id) }
                    )
                }
                if !found.isEmpty {
                    Rule()
                } else {
                    Text(Copy.Models.noMatch)
                        .type(.small)
                        .foregroundStyle(HG.muted)
                        .fixedSize(horizontal: false, vertical: true)
                        .frame(maxWidth: .infinity, minHeight: 62, alignment: .leading)
                        .overlay(alignment: .top) { Rule() }
                }
            }

            if let work, !work.places.isEmpty || work.supportsLocalModels,
               let summary = ModelPlacesSummary.line(places: work.places) {
                Text(summary)
                    .type(.label)
                    .foregroundStyle(HG.dim)
                    .fixedSize(horizontal: false, vertical: true)
                    .frame(maxWidth: .infinity, alignment: .leading)
                    .padding(.top, 14)
            }
        }
    }

    @ViewBuilder
    private func emptyModels(for notice: ModelListNotice) -> some View {
        let isWaitingForFirstScan = (work?.hasLoaded ?? appState.hasLoadedModels) != true
            || (work?.isLooking ?? appState.isLookingForModels)
        if isWaitingForFirstScan {
            Text(Copy.Models.looking)
                .type(.small)
                .foregroundStyle(HG.muted)
                .padding(.vertical, 14)
                .frame(maxWidth: .infinity, alignment: .leading)
                .overlay(alignment: .top) { Rule() }
        } else if let line = notice.emptyLine {
            VStack(alignment: .leading, spacing: 14) {
                Text(line)
                    .type(.small)
                    .foregroundStyle(HG.muted)
                    .fixedSize(horizontal: false, vertical: true)
            }
            .padding(.vertical, 16)
            .frame(maxWidth: .infinity, alignment: .leading)
            .overlay(alignment: .top) { Rule() }
            .overlay(alignment: .bottom) { Rule() }
        }
    }

    private func canRun(_ offer: ModelsWork.Offer) -> Bool {
        if case .load = offer, appState.isLegacyLoad { return false }
        if let work { return work.canRun(offer) }
        if case .cancelLoad = offer { return true }
        return !appState.isLegacyLoad
    }

    private func rowOffers(for model: ModelInfo) -> [ModelsWork.Offer] {
        if let work { return phoneOffers(work.offers(for: model)) }
        if model.loaded { return [.unload(modelID: model.id)] }
        if model.fitsInMemory { return [.load(modelID: model.id, contextLength: 0)] }
        return []
    }

    private func run(_ offer: ModelsWork.Offer) {
        if case .unload = offer, appState.sessions.contains(where: \.usesLoadedModel) {
            pendingUnload = offer
            return
        }
        Task { await appState.performModelOffer(offer) }
    }
}

private enum AgentsLoadState: Equatable {
    case checking
    case loaded
    case unsupported
    case failed(String)
}

private struct PresentedAgent: Identifiable {
    let id: String
    let initial: AgentInfo
}

private struct PresentedPlace: Identifiable {
    let id: String
    let initial: PlaceInfo
}

/// Shared filter options for the Mac overview and the worker picker.
enum ModelListFilter: String, CaseIterable, Identifiable {
    case all, loaded, pictures, abliterated
    var id: String { rawValue }

    var title: String {
        switch self {
        case .all: return Copy.Screen.labelAll
        case .loaded: return Copy.Screen.labelLoaded
        case .pictures: return Copy.Screen.labelImageInput
        case .abliterated: return Copy.Screen.labelAbliterated
        }
    }

    var heading: String {
        switch self {
        case .all: return Copy.Models.listHeading(on: .phone)
        case .loaded: return Copy.Screen.labelLoadedModels
        case .pictures: return Copy.Screen.labelModelsWithImageInput
        case .abliterated: return Copy.Screen.labelAbliteratedModels
        }
    }

    func takes(_ model: ModelInfo) -> Bool {
        switch self {
        case .all: return true
        case .loaded: return model.state == .loaded || model.loaded
        case .pictures: return model.isVision
        case .abliterated: return model.isAbliterated
        }
    }
}

/// In place of anything that needs the Mac to answer.
struct OutOfReach: View {
    let issue: ConnectionIssue

    @EnvironmentObject private var appState: AppState
    @EnvironmentObject private var navigator: Navigator

    var body: some View {
        ScreenPage {
            VStack(spacing: 10) {
                QuietHole(size: 200).padding(.top, 40).padding(.bottom, 24)
                Text(issue.title).type(.title).foregroundStyle(HG.ink).accessibilityAddTraits(.isHeader)
                Text(issue.message).type(.body).foregroundStyle(HG.muted)
            }
            .multilineTextAlignment(.center)
            .fixedSize(horizontal: false, vertical: true)
            .padding(.horizontal, 28)
        } bottom: {
            if issue.isFixedByPairing {
                Button(issue.pairingActionTitle) { navigator.open(.pairAgain) }.buttonStyle(.pill())
            } else {
                Button(appState.isRefreshing ? Copy.Screen.labelRetrying2 : Copy.Screen.labelTryAgain) { Task { await appState.refreshAll() } }
                    .buttonStyle(.pill())
                    .disabled(appState.isRefreshing)
            }
        }
    }
}

// MARK: - The picker list

/// All models on the Mac, with a search and a quiet filter, for choosing a session's model.
struct ModelList<Trailing: View>: View {
    typealias Filter = ModelListFilter

    /// The one that is chosen here, where that is not the loaded one.
    var selectedID: String?
    var disablesUnavailable = false
    /// False when an enclosing picker already supplies its own heading and search bar.
    var showsHeader = true
    let onChoose: (ModelInfo) -> Void
    @ViewBuilder let trailing: (ModelInfo) -> Trailing

    @EnvironmentObject private var appState: AppState
    @State private var filter: Filter = .all
    @State private var search = ""
    @State private var isSearching = false
    @FocusState private var searchHasFocus: Bool

    private var work: ModelsWork? { appState.modelsWork }

    private var sourceModels: [ModelInfo] {
        work?.rows ?? appState.models
    }

    private var models: [ModelInfo] {
        let words = search.trimmingCharacters(in: .whitespacesAndNewlines)
        let matching = sourceModels
            .filter { model in
                filter.takes(model) && (words.isEmpty
                    || [model.displayName, model.id, model.architecture, model.paramsLabel, model.quantFormat]
                        .contains { $0.localizedCaseInsensitiveContains(words) })
            }
        guard work == nil else { return matching }
        // Loaded first, too large last, otherwise as the Mac lists them.
        return matching
            .enumerated()
            .sorted { rank($0.element) == rank($1.element) ? $0.offset < $1.offset : rank($0.element) < rank($1.element) }
            .map(\.element)
    }

    private func rank(_ model: ModelInfo) -> Int { model.loaded ? 0 : (model.fitsInMemory ? 1 : 2) }

    var body: some View {
        VStack(alignment: .leading, spacing: 0) {
            if showsHeader {
                HStack(spacing: 0) {
                    SectionLabel(filter.heading)
                    Menu {
                        Picker(Copy.Screen.labelShow, selection: $filter) {
                            ForEach(Filter.allCases) { Text($0.title).tag($0) }
                        }
                    } label: {
                        IconView(.filter)
                    }
                    .buttonStyle(.icon(isActive: filter != .all))
                    .accessibilityLabel(Copy.Screen.labelFilterModels)
                    .accessibilityValue(filter.title)
                    IconButton(.search, isSearching ? Copy.Screen.labelCloseSearch : Copy.Screen.labelSearchModels, isActive: isSearching) {
                        isSearching.toggle()
                        search = ""
                        searchHasFocus = isSearching
                    }
                    .padding(.trailing, -12)
                }
                if isSearching {
                    TextField("", text: $search, prompt: Text(Copy.Screen.labelNameSizeOrType).foregroundStyle(HG.dim))
                        .type(.body)
                        .foregroundStyle(HG.ink)
                        .textInputAutocapitalization(.never)
                        .autocorrectionDisabled()
                        .focused($searchHasFocus)
                        .submitLabel(.done)
                        .frame(minHeight: 44)
                        .overlay(alignment: .top) { Rule() }
                        .accessibilityLabel(Copy.Screen.labelSearchModels)
                }
            }
            let models = models
            let listNotice = notice
            if listNotice.hasPlaceIssues {
                ModelPlacesNoticeView(notice: listNotice)
                    .padding(.vertical, 12)
                    .overlay(alignment: .top) { Rule() }
            }
            ForEach(models) { model in
                row(model)
            }
            if models.isEmpty, let emptyText = emptyText(for: listNotice) {
                Text(emptyText)
                    .type(.small)
                    .foregroundStyle(HG.muted)
                    .fixedSize(horizontal: false, vertical: true)
                    .frame(maxWidth: .infinity, minHeight: 62, alignment: .leading)
                    .overlay(alignment: .top) { Rule() }
            }
        }
    }

    private var notice: ModelListNotice {
        ModelListNotice.make(
            modelsCount: sourceModels.count,
            places: work?.listedPlaces ?? appState.modelPlaces,
            usesLMStudio: work?.usesLMStudio ?? appState.usesLMStudio,
            lmStudioOnline: appState.serverStatus?.lmStudioOnline ?? true,
            isLooking: work?.isLooking ?? appState.isLookingForModels,
            hasLoaded: work?.hasLoaded ?? appState.hasLoadedModels,
            device: .phone
        )
    }

    private func emptyText(for notice: ModelListNotice) -> String? {
        if !sourceModels.isEmpty { return Copy.Models.noMatch }
        return notice.emptyLine
    }

    private func isUnavailable(_ model: ModelInfo) -> Bool {
        guard disablesUnavailable else { return false }
        return [.downloading, .incomplete, .driveMissing, .noAccess, .unsupported].contains(model.state)
    }

    private func subtitle(for model: ModelInfo) -> String {
        if model.state == .loaded,
           MemoryShare(status: appState.serverStatus, models: sourceModels)?.isModelMostlyOnDisk == true {
            return Copy.Screen.labelLoadedMostlyMovedToDisk
        }
        return ModelRowWords.subtitle(for: model, download: work?.download(for: model))
    }

    private func row(_ model: ModelInfo) -> some View {
        let download = work?.download(for: model)
        let progress = ModelRowWords.progress(for: model, download: download)
        let unavailable = isUnavailable(model)
        return HStack(spacing: 14) {
            Button { onChoose(model) } label: {
                HStack(spacing: 14) {
                    ChoiceMark(isOn: selectedID.map { $0 == model.id } ?? model.loaded)
                    RowText(title: model.displayName, note: subtitle(for: model), isStrong: true)
                }
                .padding(.vertical, 8)
                .frame(minHeight: 62)
            }
            .buttonStyle(.row)
            .disabled(unavailable)
            .accessibilityElement(children: .combine)
            .accessibilityAddTraits(selectedID == model.id ? [.isButton, .isSelected] : .isButton)
            .accessibilityValue(model.sizeText)
            trailing(model)
            if !model.sizeText.isEmpty {
                Text(model.sizeText)
                    .type(.monoSmall)
                    .foregroundStyle(HG.muted)
                    .fixedSize()
                    .accessibilityHidden(true)
            }
        }
        .opacity(unavailable ? 0.6 : 1)
        .overlay(alignment: .top) { Rule() }
        .overlay(alignment: .bottom) {
            if let progress { ModelProgressLine(progress: progress) }
        }
    }
}

// MARK: - Loading

/// A model on its way into memory, for the Mac screen and for a session.
struct LoadingPage: View {
    let title: String
    let note: String
    let progress: Double?
    var problem: String?
    var isCovered = false
    let button: String
    let action: () -> Void

    var body: some View {
        ScreenPage {
            Group {
                if problem == nil {
                    ModelLoadingHole(progress: progress, size: 300, isCovered: isCovered)
                } else {
                    QuietHole(size: 300)
                }
            }
            .padding(.top, 34)
            VStack(spacing: 10) {
                Text(title).type(.title).foregroundStyle(HG.ink).accessibilityAddTraits(.isHeader)
                Text(problem ?? note).type(.body).foregroundStyle(problem == nil ? HG.muted : HG.bad)
            }
            .multilineTextAlignment(.center)
            .fixedSize(horizontal: false, vertical: true)
            .padding(.horizontal, 28)
            .padding(.top, 34)
        } bottom: {
            Button(button, action: action).buttonStyle(.pill(.outlined))
        }
    }

    /// "9 of 14 GB." once the Mac has said how far it is.
    static func amount(_ progress: Double?, of model: ModelInfo?) -> String {
        guard let progress, let model, model.sizeBytes > 0 else { return "" }
        return Copy.Screen.labelOf("\(MemoryWords.number(model.sizeGB * progress))", "\(model.sizeText)")
    }
}

struct LoadingScreen: View {
    @EnvironmentObject private var appState: AppState
    @EnvironmentObject private var navigator: Navigator
    @State private var isStopping = false

    var body: some View {
        VStack(spacing: 0) {
            ScreenHead(title: appState.activeComputerTitle) {
                Text((appState.connectionConfig?.activeRoute ?? .lan).place)
            }
            if let load = appState.load { page(load) }
        }
        .screen()
        .onChange(of: appState.load?.phase) { _, phase in
            // Loaded or stopped: nothing left to say here.
            if phase == .done || phase == .stopped { close() }
        }
        .onAppear {
            if appState.load == nil || appState.load?.phase == .done { close() }
        }
        .onDisappear {
            if appState.load?.phase != .running { appState.forgetLoad() }
        }
    }

    private func page(_ load: ModelLoad) -> some View {
        let name = appState.displayName(for: load.modelID)
        var problem: String?
        if case let .failed(text) = load.phase { problem = text }
        let room = load.makesRoom.isEmpty ? ""
            : Copy.Screen.labelUnloadedFirstToMakeRoom(load.makesRoom.count, "\(load.makesRoom.formatted(.list(type: .and).locale(AppLanguage.locale)))")
        let amount = LoadingPage.amount(load.progress, of: appState.models.first { $0.id == load.modelID })
        var note = (amount + room).trimmingCharacters(in: .whitespaces)
        if note.isEmpty { note = Copy.Screen.labelThisCanTakeAMinute }
        if !load.canStop, problem == nil { note += Copy.Screen.labelYouCanLeaveWhileItLoads }
        return LoadingPage(
            title: problem == nil ? Copy.Screen.labelLoading("\(name)") : Copy.Screen.labelFailedToLoad("\(name)"),
            note: note,
            progress: load.progress,
            problem: problem,
            isCovered: navigator.path.last != .loading,
            button: problem == nil && load.canStop ? (isStopping ? Copy.Screen.labelStopping : Copy.Screen.labelCancel) : Copy.Screen.labelBack
        ) {
            guard problem == nil, load.canStop else { return close() }
            isStopping = true
            Task {
                await appState.stopLoading()
                isStopping = false
            }
        }
    }

    private func close() {
        if navigator.path.last == .loading { navigator.back() }
    }
}
