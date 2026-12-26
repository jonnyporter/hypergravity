import SwiftUI

/// One project folder on the iPhone, backed by the shared `ProjectPageView`, actions, and disk space.
struct ProjectScreen: View {
    let path: String

    @EnvironmentObject private var appState: AppState

    var body: some View {
        if let work = appState.projectWork(for: path),
           let actionsSpace = appState.projectActionsModel(for: path) {
            ProjectScreenBody(work: work, actionsSpace: actionsSpace, path: path)
        } else {
            VStack(spacing: 0) {
                ProjectBar(title: PathWords.name(path))
                if let issue = appState.connectionIssue, !appState.isConnected {
                    OutOfReach(issue: issue)
                } else {
                    Spacer(minLength: 0)
                }
            }
            .screen()
        }
    }
}

/// Loads and updates project actions and copy disk space without breaking older helpers (404).
@MainActor
final class ProjectActionsSpaceModel: ObservableObject {
    let path: String
    private let client: any ProjectHelper & TerminalHelper

    @Published private(set) var state = ProjectActionsSpaceState()
    private var actionsGeneration = 0
    private var spaceGeneration = 0

    init(path: String, client: any ProjectHelper & TerminalHelper) {
        self.path = path
        self.client = client
    }

    func loadAll() async {
        async let actionsTask: Void = loadActions()
        async let spaceTask: Void = loadSpace()
        _ = await (actionsTask, spaceTask)
    }

    func loadActions() async {
        actionsGeneration += 1
        let generation = actionsGeneration
        state.isLoadingActions = true
        defer {
            if actionsGeneration == generation { state.isLoadingActions = false }
        }
        do {
            let result = try await client.fetchProjectActionsStatus(path: path)
            guard actionsGeneration == generation else { return }
            state.applyActionsResult(result)
        } catch {
            guard actionsGeneration == generation, !error.isCancellation else { return }
            state.applyActionsError(message: error.localizedDescription)
        }
    }

    func loadSpace() async {
        spaceGeneration += 1
        let generation = spaceGeneration
        state.isMeasuringSpace = true
        defer {
            if spaceGeneration == generation { state.isMeasuringSpace = false }
        }
        do {
            let result = try await client.fetchProjectSpaceStatus(path: path)
            guard spaceGeneration == generation else { return }
            state.applySpaceResult(result)
        } catch {
            guard spaceGeneration == generation, !error.isCancellation else { return }
            state.applySpaceError(message: error.localizedDescription)
        }
    }

    func retryFailed() async {
        let retryActions = state.actionsProblem != nil || !state.hasCheckedActions
        let retrySpace = state.spaceProblem != nil || !state.hasCheckedSpace
        if retryActions && retrySpace {
            await loadAll()
        } else if retryActions {
            await loadActions()
        } else if retrySpace {
            await loadSpace()
        }
    }

    @discardableResult
    func runAction(_ action: ProjectAction, approvedTrustHash: String?) async -> Bool {
        guard !state.startingIDs.contains(action.id) else { return false }
        state.startingIDs.insert(action.id)
        state.actionNotices[action.id] = nil
        state.actionsProblem = nil
        defer { state.startingIDs.remove(action.id) }
        do {
            let response = try await client.runProjectAction(
                id: action.id,
                action.runRequest(path: path, sessionID: nil, approvedTrustHash: approvedTrustHash)
            )
            if !response.line.isEmpty {
                state.actionNotices[action.id] = response.line
            }
            await loadActions()
            return true
        } catch let error as APIError where error.isMissingRoute {
            state.applyActionsResult(ProjectActionsResult(response: nil, isSupported: false))
            return false
        } catch {
            guard !error.isCancellation else { return false }
            state.actionNotices[action.id] = error.localizedDescription
            return false
        }
    }

    func reportMissingHash(for action: ProjectAction) {
        state.actionNotices[action.id] = Copy.Actions.needsApproval
    }

    func stopAction(_ action: ProjectAction, force: Bool) async {
        guard let running = action.running, !state.stoppingIDs.contains(action.id) else { return }
        state.stoppingIDs.insert(action.id)
        state.actionsProblem = nil
        defer { state.stoppingIDs.remove(action.id) }
        do {
            let stopped = try await client.stopProgram(pid: running.pid, startedAt: running.startedAt, force: force)
            state.applyStopResult(actionID: action.id, stopped: stopped)
            if stopped.hasEnded {
                await loadActions()
            }
        } catch {
            guard !error.isCancellation else { return }
            state.actionNotices[action.id] = error.localizedDescription
        }
    }

    func clearCaches(snapshot: ProjectSpace) async {
        guard !state.isClearingSpace,
              let request = snapshot.clearRequest(path: path, confirmed: true) else { return }
        state.isClearingSpace = true
        state.spaceProblem = nil
        defer { state.isClearingSpace = false }
        do {
            let response = try await client.clearProjectSpace(request)
            await loadSpace()
            if !response.skipped.isEmpty, !response.line.isEmpty {
                state.spaceProblem = response.line
            }
        } catch let error as APIError where error.isMissingRoute {
            state.applySpaceResult(ProjectSpaceResult(space: nil, isSupported: false))
        } catch {
            guard !error.isCancellation else { return }
            state.spaceProblem = error.localizedDescription
        }
    }
}

private struct ProjectScreenBody: View {
    @ObservedObject var work: ProjectWork
    @ObservedObject var actionsSpace: ProjectActionsSpaceModel
    let path: String

    @EnvironmentObject private var appState: AppState
    @EnvironmentObject private var navigator: Navigator
    @Environment(\.scenePhase) private var scenePhase

    @StateObject private var reposModel = MultiRepoProjectModel()
    @State private var showsReposSheet = false
    @State private var dismissedOfflineKey: String?
    @State private var selectedTab: ProjectScreenTab = .overview
    @State private var pendingTrustAction: ProjectAction?
    @State private var pendingClearSpace: ProjectSpace?

    private var isOnTop: Bool { navigator.path.last == .project(path) }
    private var offlineIssue: ConnectionIssue? { projectOfflineIssue(appState: appState, work: work) }
    private var activeTab: ProjectScreenTab {
        ProjectScreenTab.resolved(
            current: selectedTab,
            actionsSupported: actionsSpace.state.showsActionsTab,
            spaceSupported: actionsSpace.state.showsSpaceTab
        )
    }

    private var hasCachedActiveTab: Bool {
        switch activeTab {
        case .overview: return work.picture != nil
        case .actions: return actionsSpace.state.actionsResponse != nil
        case .space: return actionsSpace.state.space != nil
        }
    }

    var body: some View {
        VStack(spacing: 0) {
            ProjectBar(title: work.picture?.name ?? PathWords.name(path)) {
                if work.capabilities.projects, !work.isFolderMissing, offlineIssue == nil {
                    Button(Copy.Project.newSession) {
                        let draft = NewSessionDraft()
                        draft.folder = work.picture?.path ?? path
                        navigator.open(.newSession(draft))
                    }
                    .buttonStyle(.quiet(HG.muted, .label, alignment: .trailing))
                    .fixedSize()
                }
            }
            if actionsSpace.state.showsTabBar {
                SegmentRow(
                    label: Copy.Project.name,
                    options: actionsSpace.state.availableTabs,
                    selection: Binding(
                        get: { activeTab },
                        set: { selectedTab = $0 }
                    )
                ) { tab in
                    tab.title
                }
                .padding(.horizontal, Space.side)
                .padding(.top, 8)
                .frame(maxWidth: ScreenWidth.column)
            }
            if let issue = offlineIssue, !hasCachedActiveTab {
                OutOfReach(issue: issue)
            } else {
                if let issue = offlineIssue {
                    OfflineProjectBanner(
                        issue: issue,
                        lastUpdated: work.lastRefreshedAt ?? appState.lastHeardAt,
                        isRetrying: appState.isRefreshing || work.isLoading,
                        dismissedKey: $dismissedOfflineKey,
                        onRetry: { Task { await retryProject() } }
                    )
                }
                tabContent
            }
        }
        .screen()
        .task(id: "\(path)-\(appState.pairingGeneration)") {
            await reposModel.load(client: appState.apiClient, path: path)
        }
        .sheet(isPresented: $showsReposSheet) {
            if let snapshot = reposModel.snapshot {
                MultiRepoProjectSheet(snapshot: snapshot, isOffline: offlineIssue != nil)
            }
        }
        .onChange(of: actionsSpace.state.availableTabs) { _, _ in
            selectedTab = ProjectScreenTab.resolved(
                current: selectedTab,
                actionsSupported: actionsSpace.state.showsActionsTab,
                spaceSupported: actionsSpace.state.showsSpaceTab
            )
        }
        .onChange(of: appState.sessions, initial: true) { _, updated in
            if activeTab != .overview, work.observeSessions(updated), offlineIssue == nil {
                Task { await work.refresh() }
            }
        }
        .task(id: "\(scenePhase == .active && isOnTop)-\(ObjectIdentifier(actionsSpace))") {
            guard scenePhase == .active, isOnTop else { return }
            if work.picture != nil, offlineIssue == nil {
                await work.refresh(includeCheckpoints: true)
            }
            if offlineIssue == nil {
                await actionsSpace.loadAll()
            }
            guard !Task.isCancelled, appState.isConnected else { return }
            await appState.refreshSessions()
        }
        .task(id: scenePhase == .active && isOnTop && (work.isMerging || offlineIssue != nil)) {
            // HomeScreen stops polling while covered, so keep refreshing until merges settle or reach returns.
            guard scenePhase == .active, isOnTop, work.isMerging || offlineIssue != nil else { return }
            while !Task.isCancelled, work.isMerging || offlineIssue != nil {
                try? await Task.sleep(for: work.isMerging ? .milliseconds(2000) : .milliseconds(3500))
                guard !Task.isCancelled else { return }
                let wasConnected = appState.isConnected
                await appState.refreshLiveSilently()
                if !Task.isCancelled, wasConnected, appState.isConnected, work.connectionError != nil {
                    await work.load()
                    await actionsSpace.loadAll()
                }
            }
        }
        .onChange(of: appState.isConnected) { _, isConnected in
            if isConnected {
                dismissedOfflineKey = nil
                Task {
                    await work.load()
                    await actionsSpace.loadAll()
                    await reposModel.load(client: appState.apiClient, path: path)
                }
            }
        }
        .onChange(of: appState.isRefreshing) { wasRefreshing, isRefreshing in
            guard wasRefreshing, !isRefreshing, appState.isConnected else { return }
            let needsWork = work.picture == nil && work.connectionError != nil
            let needsActionsOrSpace = actionsSpace.state.needsRetryOnRefresh
            if needsWork || needsActionsOrSpace {
                Task {
                    if needsWork {
                        await work.load()
                        await actionsSpace.loadAll()
                    } else {
                        await actionsSpace.retryFailed()
                    }
                }
            }
        }
        .sheet(item: $pendingTrustAction) { action in
            ActionTrustSheet(
                action: action,
                projectPath: work.picture?.path ?? path,
                isBusy: actionsSpace.state.startingIDs.contains(action.id),
                problem: actionsSpace.state.actionNotices[action.id],
                onConfirm: {
                    Task {
                        let ok = await actionsSpace.runAction(action, approvedTrustHash: action.trustHash)
                        if ok { pendingTrustAction = nil }
                    }
                },
                onCancel: {
                    pendingTrustAction = nil
                }
            )
        }
        .confirmationDialog(
            pendingClearSpace?.clearConfirmationTitle ?? "",
            isPresented: Binding(
                get: { pendingClearSpace != nil },
                set: { if !$0 { pendingClearSpace = nil } }
            ),
            titleVisibility: .visible,
            presenting: pendingClearSpace
        ) { snapshot in
            Button(Copy.Space.clearCaches, role: .destructive) {
                pendingClearSpace = nil
                Task { await actionsSpace.clearCaches(snapshot: snapshot) }
            }
            Button(Copy.Files.cancel, role: .cancel) {
                pendingClearSpace = nil
            }
        } message: { _ in
            Text(Copy.Space.clearNote)
        }
    }

    @ViewBuilder
    private var tabContent: some View {
        switch activeTab {
        case .overview:
            ProjectPageView(
                work: work,
                sessions: appState.sessions,
                isHelperUnavailable: offlineIssue != nil,
                onOpenPiece: { pieceID in
                    navigator.open(.projectPiece(path: path, pieceID: pieceID))
                },
                onOpenCheckpoint: { checkpoint in
                    navigator.open(.projectCheckpoint(path: path, checkpoint: checkpoint))
                },
                onOpenURL: nil,
                onBack: { navigator.back() },
                onRetry: { Task { await retryProject() } }
            ) {
                if let client = appState.apiClient {
                    ProjectHostSections(
                        work: work, path: path, client: client,
                        connected: appState.isConnected && offlineIssue == nil && isOnTop
                    )
                    .id(ObjectIdentifier(work))
                }
            } projectExtras: {
                repositoriesRow
            }
            .disabled(offlineIssue != nil)
            .pullForNews { await retryProject() }
        case .actions:
            ScreenPage {
                if let response = actionsSpace.state.actionsResponse {
                    ProjectActionsSection(
                        response: response,
                        isReadOnly: offlineIssue != nil,
                        startingIDs: actionsSpace.state.startingIDs,
                        stoppingIDs: actionsSpace.state.stoppingIDs,
                        forceStopIDs: actionsSpace.state.forceStopIDs,
                        actionNotices: actionsSpace.state.actionNotices,
                        problem: actionsSpace.state.actionsProblem,
                        onRun: { handleRunAction($0) },
                        onStop: { action, force in
                            Task { await actionsSpace.stopAction(action, force: force) }
                        },
                        onOpenURL: nil,
                        onAdd: nil,
                        onRetry: { Task { await actionsSpace.loadActions() } }
                    )
                    .padding(.horizontal, Space.side)
                    .padding(.top, 16)
                } else if let problem = actionsSpace.state.actionsProblem, !problem.isEmpty {
                    VStack(alignment: .leading, spacing: 8) {
                        SectionLabel(Copy.Actions.title)
                        WorkProblem(text: problem)
                        Button(Copy.Files.tryAgain) {
                            Task { await actionsSpace.loadActions() }
                        }
                        .plainButton()
                        .fixedSize()
                        Rule()
                    }
                    .padding(.horizontal, Space.side)
                    .padding(.top, 16)
                }
            }
            .pullForNews { await actionsSpace.loadActions() }
        case .space:
            ScreenPage {
                ProjectSpaceSection(
                    state: ProjectSpaceSectionState(
                        space: actionsSpace.state.space,
                        isMeasuring: actionsSpace.state.isMeasuringSpace,
                        isClearing: actionsSpace.state.isClearingSpace,
                        isReadOnly: offlineIssue != nil,
                        problem: actionsSpace.state.spaceProblem
                    ),
                    onClearCaches: {
                        if let space = actionsSpace.state.space,
                           space.clearRequest(path: path, confirmed: true) != nil {
                            pendingClearSpace = space
                        }
                    },
                    onRetry: { Task { await actionsSpace.loadSpace() } }
                )
                .padding(.horizontal, Space.side)
                .padding(.top, 16)
            }
            .pullForNews { await actionsSpace.loadSpace() }
        }
    }

    /// The repositories of a project that has several. They are changed on the Mac.
    @ViewBuilder
    private var repositoriesRow: some View {
        if let snapshot = reposModel.snapshot, snapshot.isMultiRepo, !reposModel.isUnsupported {
            Button { showsReposSheet = true } label: {
                LinkRowLabel(
                    title: Copy.Multi.repositoriesHeading,
                    note: "\(Copy.Multi.repositories(MultiRepoViewLogic.allProjectRepos(in: snapshot).count)), \(Copy.Multi.changeOnMac)",
                    minHeight: 52,
                    hasRule: false
                )
                .padding(.horizontal, Space.side)
                .overlay(alignment: .bottom) { Rule() }
            }
            .buttonStyle(.row)
            .padding(.top, 28)
        }
    }

    private func handleRunAction(_ action: ProjectAction) {
        switch ActionRunDecision.evaluate(action) {
        case .runDirectly:
            Task { _ = await actionsSpace.runAction(action, approvedTrustHash: nil) }
        case .confirm:
            pendingTrustAction = action
        case .blockedMissingHash:
            actionsSpace.reportMissingHash(for: action)
        }
    }

    private func retryProject() async {
        let wasConnected = appState.isConnected
        dismissedOfflineKey = nil
        await appState.refreshAll()
        guard !Task.isCancelled, wasConnected, appState.isConnected else { return }
        await work.load()
        await actionsSpace.loadAll()
        await reposModel.load(client: appState.apiClient, path: path)
    }
}

private struct ProjectHostSections: View {
    @ObservedObject var work: ProjectWork
    let client: APIClient
    let connected: Bool
    @StateObject private var model: ProjectMergeModel
    @EnvironmentObject private var appState: AppState
    @EnvironmentObject private var navigator: Navigator
    @EnvironmentObject private var tipJar: TipJarManager
    @State private var opening = false

    init(work: ProjectWork, path: String, client: APIClient, connected: Bool) {
        self.work = work
        self.client = client
        self.connected = connected
        _model = StateObject(wrappedValue: ProjectMergeModel(path: path, client: client))
    }

    var body: some View {
        let lost = work.picture?.pieces.first { $0.stage == .lost }
        VStack(alignment: .leading, spacing: 16) {
            ProjectMergeSections(
                model: model, isConnected: connected,
                isScanning: work.picture?.isLooking == true || lost != nil,
                haltedLostLines: lost.map { max(1, $0.lostLines) } ?? 0,
                onCancelItem: cancelItem
            )
            ForEach(work.picture?.pieces ?? []) { piece in
                if piece.stage == .landed, piece.liesAround, let id = piece.session,
                   let at = model.snapshot?.pieceAutoTrashAt[piece.id] {
                    ProjectTrashRow(
                        title: piece.title, autoTrashAt: at, branch: model.targetBranch,
                        isRemoving: work.removingCopySessionIDs.contains(id), isDisabled: !connected
                    ) { Task { await work.removeCopy(sessionID: id) } }
                }
            }
            ProjectPullRequestsSection(model: model, isConnected: connected && !opening) { number in
                Task { await openRequest(number) }
            }
            ProjectIssuesSection(model: model, isConnected: connected)
            ProjectMergeRulesSection(model: model, isConnected: connected)
        }
        .task(id: connected) {
            if connected { await model.loadAll() }
        }
        .task(id: connected && !model.queueItems.isEmpty) {
            while connected && !model.queueItems.isEmpty && !Task.isCancelled {
                do { try await Task.sleep(for: .seconds(3)) } catch { return }
                await model.loadMerge()
            }
        }
    }

    private func cancelItem(_ item: MergeQueue.Item) async {
        guard connected, appState.apiClient === client else { return }
        do {
            try await client.cancelProjectLanding(sessionID: item.sessionID)
            await model.loadMerge()
        } catch {
            if !error.isCancellation { model.mergeProblem = error.localizedDescription }
        }
    }

    private func openRequest(_ number: Int) async {
        guard connected, !opening, appState.apiClient === client else { return }
        opening = true
        defer { opening = false }
        do {
            let reply = try await client.openPullRequestSession(path: model.path, number: number, ownCopy: true)
            guard let id = reply.sessionID, !id.isEmpty else { throw URLError(.cannotParseResponse) }
            let summary: SessionSummary
            if let session = reply.session { summary = session }
            else { summary = try await client.fetchSessionDetail(id: id).session }
            guard !Task.isCancelled, appState.apiClient === client,
                  navigator.path.last == .project(model.path) else { return }
            appState.upsertLocalSession(summary)
            navigator.openSession(id: id, in: appState, tipJar: tipJar)
            if let chat = navigator.path.last?.chat, chat.session.id == id { navigator.openRequest(in: chat) }
        } catch {
            if !error.isCancellation { model.requestsProblem = error.localizedDescription }
        }
    }
}

/// Detail screen for one piece of work in a project.
struct ProjectPieceScreen: View {
    let path: String
    let pieceID: String

    @EnvironmentObject private var appState: AppState

    var body: some View {
        if let work = appState.projectWork(for: path) {
            ProjectPieceBody(work: work, path: path, pieceID: pieceID)
        } else {
            VStack(spacing: 0) {
                ScreenHead(title: PathWords.name(path), isQuiet: true)
                if let issue = appState.connectionIssue, !appState.isConnected {
                    OutOfReach(issue: issue)
                } else {
                    Spacer(minLength: 0)
                }
            }
            .screen()
        }
    }
}

private struct ProjectPieceBody: View {
    @ObservedObject var work: ProjectWork
    let path: String
    let pieceID: String

    @EnvironmentObject private var appState: AppState
    @EnvironmentObject private var tipJar: TipJarManager
    @EnvironmentObject private var navigator: Navigator
    @Environment(\.scenePhase) private var scenePhase

    @State private var dismissedOfflineKey: String?
    @State private var didMountOnline = false

    private var isOnTop: Bool { navigator.path.last == .projectPiece(path: path, pieceID: pieceID) }
    private var summary: ProjectPiece? { work.picture?.pieces.first(where: { $0.id == pieceID }) }
    private var session: SessionSummary? {
        summary?.session.flatMap { id in appState.sessions.first(where: { $0.id == id }) }
    }
    private var hasLoadedThisPiece: Bool { work.selectedPieceID == pieceID && work.selectedPiece != nil }
    private var offlineIssue: ConnectionIssue? { projectOfflineIssue(appState: appState, work: work) }

    var body: some View {
        VStack(spacing: 0) {
            ScreenHead(title: work.picture?.name ?? PathWords.name(path), isQuiet: true)
            if let issue = offlineIssue, !(didMountOnline && hasLoadedThisPiece) {
                OutOfReach(issue: issue)
            } else {
                if let issue = offlineIssue {
                    OfflineProjectBanner(
                        issue: issue,
                        lastUpdated: work.lastRefreshedAt ?? appState.lastHeardAt,
                        isRetrying: appState.isRefreshing || work.isLoadingPiece,
                        dismissedKey: $dismissedOfflineKey,
                        onRetry: { Task { await retryPiece() } }
                    )
                }
                ProjectPieceView(
                    project: work,
                    pieceID: pieceID,
                    summary: summary,
                    session: session,
                    onOpenSession: session == nil ? nil : { openSession(id: $0) },
                    onMerge: { target in Task { await work.mergeSession(target) } },
                    onRemoveCopy: { sessionID in Task { await work.removeCopy(sessionID: sessionID) } },
                    onShowInFinder: nil,
                    onOpenTerminal: nil
                )
                .disabled(offlineIssue != nil)
            }
        }
        .screen()
        .onChange(of: offlineIssue == nil, initial: true) { _, isOnline in
            if isOnline { didMountOnline = true }
        }
        .onChange(of: appState.sessions, initial: true) { _, updated in
            if work.observeSessions(updated), offlineIssue == nil {
                Task { await work.refresh() }
            }
        }
        .task(id: scenePhase == .active && isOnTop && (work.isMerging || offlineIssue != nil)) {
            guard scenePhase == .active, isOnTop, work.isMerging || offlineIssue != nil else { return }
            while !Task.isCancelled, work.isMerging || offlineIssue != nil {
                try? await Task.sleep(for: work.isMerging ? .milliseconds(2000) : .milliseconds(3500))
                guard !Task.isCancelled else { return }
                let wasConnected = appState.isConnected
                await appState.refreshLiveSilently()
                if !Task.isCancelled, wasConnected, appState.isConnected, work.connectionError != nil {
                    await work.load()
                }
            }
        }
        .onChange(of: appState.isConnected) { _, isConnected in
            if isConnected {
                dismissedOfflineKey = nil
                if didMountOnline, !hasLoadedThisPiece {
                    Task { await work.loadPiece(id: pieceID) }
                }
            }
        }
        .onChange(of: appState.isRefreshing) { wasRefreshing, isRefreshing in
            if wasRefreshing, !isRefreshing, appState.isConnected, !hasLoadedThisPiece, work.pieceProblem != nil {
                Task { await work.loadPiece(id: pieceID) }
            }
        }
    }

    private func openSession(id: String) {
        if let existing = navigator.path.compactMap(\.chat).first(where: { $0.session.id == id }) {
            navigator.back(to: { $0 == .chat(existing) })
            return
        }
        guard let matched = appState.sessions.first(where: { $0.id == id }),
              let chat = ChatModel(session: matched, appState: appState, tipJar: tipJar) else {
            return
        }
        navigator.open(.chat(chat))
    }

    private func retryPiece() async {
        let wasConnected = appState.isConnected
        dismissedOfflineKey = nil
        await appState.refreshAll()
        guard !Task.isCancelled, wasConnected, appState.isConnected else { return }
        await work.loadPiece(id: pieceID)
    }
}

/// Preview, selective restore, and undo screen for one project checkpoint.
struct ProjectCheckpointScreen: View {
    let path: String
    let checkpoint: ProjectCheckpoint

    @EnvironmentObject private var appState: AppState

    var body: some View {
        if let work = appState.projectWork(for: path) {
            ProjectCheckpointBody(work: work, path: path, checkpoint: checkpoint)
        } else {
            VStack(spacing: 0) {
                ScreenHead(title: PathWords.name(path), isQuiet: true)
                if let issue = appState.connectionIssue, !appState.isConnected {
                    OutOfReach(issue: issue)
                } else {
                    Spacer(minLength: 0)
                }
            }
            .screen()
        }
    }
}

private struct ProjectCheckpointBody: View {
    @ObservedObject var work: ProjectWork
    let path: String
    let checkpoint: ProjectCheckpoint

    @EnvironmentObject private var appState: AppState
    @EnvironmentObject private var navigator: Navigator
    @Environment(\.scenePhase) private var scenePhase

    @State private var dismissedOfflineKey: String?
    @State private var didMountOnline = false

    private var isOnTop: Bool {
        navigator.path.last == .projectCheckpoint(path: path, checkpoint: checkpoint)
    }
    private var hasLoadedThisPreview: Bool {
        work.activeCheckpoint?.id == checkpoint.id && work.checkpointPreview != nil
    }
    private var offlineIssue: ConnectionIssue? { projectOfflineIssue(appState: appState, work: work) }

    var body: some View {
        VStack(spacing: 0) {
            ScreenHead(title: work.picture?.name ?? PathWords.name(path), isQuiet: true)
            if let issue = offlineIssue, !(didMountOnline && hasLoadedThisPreview) {
                OutOfReach(issue: issue)
            } else {
                if let issue = offlineIssue {
                    OfflineProjectBanner(
                        issue: issue,
                        lastUpdated: work.lastRefreshedAt ?? appState.lastHeardAt,
                        isRetrying: appState.isRefreshing,
                        dismissedKey: $dismissedOfflineKey,
                        onRetry: { Task { await retryCheckpoint() } }
                    )
                }
                ProjectCheckpointsView(
                    project: work,
                    checkpoint: checkpoint,
                    onClose: { navigator.back() }
                )
                .disabled(offlineIssue != nil)
            }
        }
        .screen()
        .onChange(of: offlineIssue == nil, initial: true) { _, isOnline in
            if isOnline { didMountOnline = true }
        }
        .task(id: scenePhase == .active && isOnTop && offlineIssue != nil) {
            guard scenePhase == .active, isOnTop, offlineIssue != nil else { return }
            while !Task.isCancelled, offlineIssue != nil {
                try? await Task.sleep(for: .milliseconds(3500))
                guard !Task.isCancelled else { return }
                let wasConnected = appState.isConnected
                await appState.refreshLiveSilently()
                if !Task.isCancelled, wasConnected, appState.isConnected, work.connectionError != nil {
                    await work.load()
                }
            }
        }
        .onChange(of: appState.isConnected) { _, isConnected in
            if isConnected {
                dismissedOfflineKey = nil
                if didMountOnline, !hasLoadedThisPreview {
                    Task { await work.openCheckpoint(checkpoint) }
                }
            }
        }
        .onChange(of: appState.isRefreshing) { wasRefreshing, isRefreshing in
            if wasRefreshing, !isRefreshing, appState.isConnected, !hasLoadedThisPreview,
               case .failed = work.checkpointPhase {
                Task { await work.openCheckpoint(checkpoint) }
            }
        }
        .onDisappear {
            if !navigator.path.contains(.projectCheckpoint(path: path, checkpoint: checkpoint)),
               work.activeCheckpoint?.id == checkpoint.id,
               work.checkpointPhase != .restoring {
                work.closeCheckpoint()
            }
        }
    }

    private func retryCheckpoint() async {
        let wasConnected = appState.isConnected
        dismissedOfflineKey = nil
        await appState.refreshAll()
        guard !Task.isCancelled, wasConnected, appState.isConnected else { return }
        await work.openCheckpoint(checkpoint)
    }
}

/// Top banner shown above a cached read-only project snapshot when the Mac cannot be reached.
struct OfflineProjectBanner: View {
    let issue: ConnectionIssue
    let lastUpdated: Date?
    let isRetrying: Bool
    @Binding var dismissedKey: String?
    let onRetry: () -> Void

    @EnvironmentObject private var navigator: Navigator
    @Environment(\.dynamicTypeSize) private var typeSize

    private var text: String {
        let timestamp = lastUpdated.map { Copy.Project.lastUpdated(TimestampFormatter.short($0)) }
        return SentenceWords.joined([issue.title, timestamp])
    }

    var body: some View {
        let layout = typeSize.isAccessibilitySize
            ? AnyLayout(VStackLayout(alignment: .leading, spacing: 0))
            : AnyLayout(HStackLayout(spacing: 16))
        VStack(alignment: .leading, spacing: 0) {
            if dismissedKey != issue.title {
                NoticeLine(text: text, isProblem: false) { dismissedKey = issue.title }
                    .padding(.horizontal, Space.side)
            }
            layout {
                if issue.isFixedByPairing {
                    Button(issue.pairingActionTitle) { navigator.open(.pairAgain) }
                        .plainButton(HG.accentText, isStrong: true)
                } else {
                    Button(isRetrying ? "Retrying" : Copy.Files.tryAgain, action: onRetry)
                        .plainButton(HG.accentText, isStrong: true)
                        .disabled(isRetrying)
                }
                Button("Connection") { navigator.open(.connection) }
                    .plainButton()
            }
            .frame(maxWidth: .infinity, alignment: .leading)
            .padding(.horizontal, Space.side)
            .overlay(alignment: .bottom) { Rule() }
        }
        .frame(maxWidth: ScreenWidth.column, alignment: .leading)
        .frame(maxWidth: .infinity)
    }
}

private struct ProjectBar<Trailing: View>: View {
    let title: String
    @ViewBuilder var trailing: Trailing

    @EnvironmentObject private var navigator: Navigator
    @Environment(\.dynamicTypeSize) private var typeSize

    var body: some View {
        VStack(alignment: .leading, spacing: 0) {
            HStack(spacing: 8) {
                BackButton { navigator.back() }
                Text(verbatim: title)
                    .type(.bar)
                    .foregroundStyle(HG.ink)
                    .lineLimit(1)
                    .truncationMode(.middle)
                    .accessibilityAddTraits(.isHeader)
                Spacer(minLength: 8)
                if !typeSize.isAccessibilitySize {
                    trailing
                        .type(.label)
                        .foregroundStyle(HG.muted)
                        .fixedSize()
                }
            }
            .frame(minHeight: 44)
            if typeSize.isAccessibilitySize {
                trailing
                    .type(.label)
                    .foregroundStyle(HG.muted)
                    .padding(.leading, 52)
            }
        }
        .padding(.top, 3)
        .padding(.leading, 12)
        .padding(.trailing, Space.side)
        .frame(maxWidth: ScreenWidth.column)
        .frame(maxWidth: .infinity)
        .overlay(alignment: .bottom) { Rule() }
    }
}

extension ProjectBar where Trailing == EmptyView {
    init(title: String) {
        self.init(title: title) { EmptyView() }
    }
}

@MainActor
private func projectOfflineIssue(appState: AppState, work: ProjectWork) -> ConnectionIssue? {
    if let issue = appState.connectionIssue, !appState.isConnected {
        return issue
    }
    if let error = work.connectionError {
        return appState.connectionIssue(for: error)
    }
    return nil
}
