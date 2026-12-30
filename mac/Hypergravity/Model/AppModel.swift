import Combine
import Foundation
import Observation

/// Everything the windows, the menu bar item and the notifications share.
@MainActor
@Observable
final class AppModel {
    let supervisor: HelperSupervisor
    let preferences: Preferences
    @ObservationIgnored lazy var permissions = makePermissionGuide()
    private var permissionTask: Task<Void, Never>?
    let keepAwake = KeepAwake()
    let screens = ScreenKeeper()
    @ObservationIgnored private var screenSync: Task<Void, Never>?
    private(set) var night: NightOverviewResponse?
    private(set) var supportsWeek = true
    private var nightGeneration = 0
    private var nextNightCheck = Date.distantPast

    func weekUnavailable() { supportsWeek = false }

    func refreshNight() async {
        guard let client, isConnected else { return }
        nightGeneration += 1
        let token = nightGeneration
        let generation = connectionGeneration
        let response = try? await client.fetchNightOverviewIfSupported()
        guard token == nightGeneration, generation == connectionGeneration, isConnected else { return }
        night = response
        updateKeepAwake()
    }

    func releaseNight() {
        nightGeneration += 1
        night?.nightKeepAwake = false
        updateKeepAwake()
    }
    let login: LoginItem

    private struct LoadedContext: Equatable {
        let modelID: String
        let length: Int?
        let wished: Int?
    }

    private struct ReadingProgress: Equatable {
        let sessionID: String
        let progress: Double
    }

    private(set) var status: ServerStatus?
    /// Where documents go before their message, once the helper takes them.
    var takesDocuments: APIClient? { status?.takesFiles == true ? client : nil }
    private(set) var models: [ModelInfo] = []
    var hasPairedComputers = false
    var borrowedModels: [ModelInfo] = []
    var chooserModels: [ModelInfo] { (modelsWork?.rows ?? models) + borrowedModels }

    func refreshBorrowedModels() async {
        let generation = connectionGeneration
        guard let places = try? await client?.fetchPlaces(),
              generation == connectionGeneration, !Task.isCancelled else { return }
        hasPairedComputers = places.contains { $0.kind == .mac }
        let found = places.borrowedModels
        if borrowedModels != found { borrowedModels = found }
    }
    private var modelLoadedContexts: [String: Int] = [:]
    private var statusLoadedContext: LoadedContext?
    private var lastLoadedContext: LoadedContext?
    private var reading: ReadingProgress?
    /// Claude Code, Codex and Antigravity, whether they can work here or not.
    private(set) var agents: [AgentInfo] = []
    /// Project folders with session counts from `GET /api/projects`.
    private(set) var rulesList: RulesListModel?
    var rulesSummary: String? {
        guard let list = rulesList, list.isSupported, list.hasLoaded else { return nil }
        return list.overview().summaryLine
    }

    func watchRules() async {
        guard let list = rulesList else { return }
        while !Task.isCancelled && list === rulesList {
            if isConnected && !list.isLoading && !list.isTogglingAll &&
                list.togglingRuleIDs.isEmpty && list.busySuggestionIDs.isEmpty {
                await list.load()
                if !list.isSupported { return }
            }
            do { try await Task.sleep(for: .seconds(30)) } catch { return }
        }
    }

    private(set) var projects: [ProjectRow] = []
    /// False when `/api/projects` returned 404 on an older helper.
    private(set) var supportsProjects = true
    private(set) var hasLoadedProjects = false
    /// Incremented whenever `client` is created or reconnected so views drop stale per-project state.
    @ObservationIgnored private var previewGeneration = -1
    @ObservationIgnored private var syncedProjects: Set<String> = []

    private func syncPreviewStores() {
        guard let client, let secret = supervisor.previewSecret else { return }
        let generation = connectionGeneration
        if previewGeneration != generation {
            previewGeneration = generation
            syncedProjects.removeAll()
        }
        let pending = sessions.filter { syncedProjects.insert($0.effectiveProjectPath).inserted }
        guard !pending.isEmpty else { return }
        Task {
            let transport = LivePreviewMacAppClient(apiClient: client, macAppSecret: secret)
            for session in pending {
                guard generation == connectionGeneration else { return }
                let path = session.effectiveProjectPath
                do {
                    let status = try await client.fetchPreviewStatus(sessionID: session.id)
                    guard generation == connectionGeneration, status.isSupported else { return }
                    _ = await PreviewController.syncOnStartup(
                        projectPath: path, sessionID: session.id, projectPorts: Set(status.value?.projectPorts ?? []),
                        dataStore: WebKitPreviewDataStore(projectPath: path), macAppClient: transport
                    )
                } catch {
                    if generation == connectionGeneration { syncedProjects.remove(path) }
                }
            }
        }
    }

    private(set) var connectionGeneration = 0
    private(set) var externalMCP: ExternalMCPState?
    private(set) var isLoadingExternalMCP = false
    private(set) var isExternalMCPBusy = false
    private(set) var externalMCPProblem: String?
    private(set) var externalMCPNotice: String?
    private(set) var externalMCPUnsupported = false
    private(set) var agentManagementUnsupported = true
    private(set) var isMutatingAgent = false
    private(set) var testingEndpointIDs: Set<String> = []
    private(set) var endpointTestResults: [String: EndpointTestResponse] = [:]
    /// Live pacing, outcome record, cost ledger, and stop guard settings from `GET /api/workers`.
    private(set) var workers: WorkersResponse?
    private(set) var workersSupport: APIClient.WorkersSupport = .unavailable
    var workersSupported: Bool { workersSupport == .supported }
    private(set) var isLoadingWorkers = false
    private(set) var workersPathFilter: String?
    var workersProblem: String?
    private(set) var isSavingWorkerSettings = false
    var workerSettingsProblem: String?
    private(set) var planGroups: [GroupSummary] = []
    private(set) var groupsSupported = false
    private(set) var racesByID: [String: RaceComparison] = [:]
    private(set) var racesSupported = false
    /// With the choices just made, whether the helper has confirmed them or not.
    private(set) var sessions: [SessionSummary] = []
    private(set) var groups = SessionGroups([])
    private let groupCache = SessionGroups.Cache()
    static let archivedPageSize = 50

    private(set) var approvals: [ApprovalRequest] = []
    private(set) var questions: [UserQuestion] = []
    private(set) var externalRequests: [ExternalAgentRequest] = []
    /// Maps an approval ID to matching pending sandboxed commands in the same project.
    private(set) var sameInProject: [String: [PendingWork.SameCommand]] = [:]
    /// Archived session count reported by the helper; `nil` on older helpers without archive support.
    private(set) var archivedCount: Int?
    /// True when the helper reports `archived_count`, enabling Pin, Later, and Archive controls.
    var supportsOrganization: Bool { archivedCount != nil }
    private(set) var archivedSessions: [SessionSummary] = []
    private(set) var archivedHasMore = false
    private(set) var isLoadingArchived = false
    private(set) var hasLoadedArchived = false
    var archivedError: String?
    /// Cached archived sessions (fetched on expand or opened from search) so refreshes keep them open.
    private(set) var cachedSessions: [String: SessionSummary] = [:]
    private(set) var listUndo = ListUndo()
    var canUndoList: Bool { listUndo.isActive && !listUndo.isUndoing }
    private(set) var settings: HelperSettings?
    /// Every phone that may come in, connected or not.
    private(set) var phones: [PairedPhone] = [] {
        didSet { updateKeepAwake() }
    }
    private(set) var updatingPhoneTerminalIDs: Set<String> = []
    private(set) var phoneTerminalProblem: String?
    /// After the update to version 3, until a phone is paired. The old key of a phone opens nothing any
    /// more, so its person has to scan a code once.
    private(set) var hadPhonesBefore = false
    private(set) var loading: ModelLoading?
    /// The sessions have been read at least once.
    private(set) var hasSessions = false
    /// The first status, models, and agents check finished so `StartView` avoids an empty-Mac flash.
    private(set) var hasOverview = false
    /// Recent folders offered by `GET /api/workspaces/suggested` (or local fallback on older helpers).
    private(set) var suggestedFolders: [SuggestedFolder] = []
    private(set) var isLookingForFolders = false
    private(set) var hasSuggestedFolders = false
    /// Error from `GET /api/models/suggested` when built-in engines return 409.
    private(set) var suggestedModelsError: Error?
    /// Tracks whether `GET /api/models/downloads` succeeded at least once for first-start cleanup.
    private(set) var hasLoadedDownloads = false
    /// The helper answers.
    private(set) var isConnected = false {
        didSet { if !isConnected { night = nil; keepAwake.update(false) } }
    }
    /// It is one from before the Mac app, so some things have to be done in Terminal.
    private(set) var isOldHelper = false
    private(set) var isStartingLMStudio = false
    private(set) var notificationPermission: NotificationPermission = .unknown

    @ObservationIgnored private var knownLosses = 0

    /// Something that went wrong with what was asked for last.
    var problem: String? {
        didSet {
            if problem != deleteKeptNotice {
                deleteKeptNotice = nil
            }
        }
    }
    /// Something to know about it that is no problem.
    var news: String?

    /// Called with the live snapshot for Mac notifications and the Dock badge.
    @ObservationIgnored var onNotificationSnapshot: ([SessionSummary], [ApprovalRequest], [UserQuestion], Bool) -> Void = { _, _, _, _ in }
    /// Called when the local notification choice changes.
    @ObservationIgnored var onNotificationsChanged: () -> Void = {}
    /// Called when Settings needs the latest macOS notification permission status.
    @ObservationIgnored var onRefreshNotificationPermission: () -> Void = {}
    /// Called again and again while a phone from before version 3 is near and waits for a new code.
    @ObservationIgnored var onOldPhone: () -> Void = {}

    /// Counts windows that are on screen. Without any, the helper is asked less often.
    @ObservationIgnored var visibleWindows = 0 {
        didSet {
            if visibleWindows > oldValue {
                if oldValue == 0 { overviewAt = nil }
                if projectsFailureCount == 0 { projectsNextAt = nil }
                refresh()
            }
        }
    }

    private(set) var client: APIClient?
    @ObservationIgnored private var events: EventsSocket?
    @ObservationIgnored private var lastPurge: SessionPurged?
    /// The files that people have open, in all windows.
    private(set) var files: OpenFiles?
    /// Everything about models on this Mac: list, downloads, places, helpers, and Trash.
    private(set) var modelsWork: ModelsWork?
    /// Settings and Tools share one web preference and any pending save.
    let toolsStore = MacToolsStore()
    @ObservationIgnored private var connected: HelperSupervisor.Running?
    @ObservationIgnored private var conversations: [String: Conversation] = [:]
    @ObservationIgnored private var projectWorks: [String: ProjectWork] = [:]
    @ObservationIgnored private var projectExtrasByPath: [String: ProjectExtrasWork] = [:]
    @ObservationIgnored private var projectsEpoch = 0
    @ObservationIgnored private var projectsTask: Task<Void, Never>?
    @ObservationIgnored private var projectsNextAt: ContinuousClock.Instant?
    @ObservationIgnored private var projectsFailureCount = 0
    @ObservationIgnored private var statusDetailWatches: [String: AnyCancellable] = [:]
    @ObservationIgnored private var socketErrorWatches: [String: AnyCancellable] = [:]
    @ObservationIgnored private var holders: [String: Int] = [:]
    /// How a session stood when it was opened. It keeps its place in the list while it is read.
    @ObservationIgnored private var kept: [String: Work] = [:]
    @ObservationIgnored private var loop: Task<Void, Never>?
    @ObservationIgnored private var wake: AsyncStream<Void>.Continuation?
    @ObservationIgnored private var overviewTask: Task<Void, Never>?
    @ObservationIgnored private var overviewAt: ContinuousClock.Instant?
    @ObservationIgnored private var rawApprovals: [ApprovalRequest] = []
    @ObservationIgnored private var deciding: Set<String> = []

    /// The sessions as the helper last told them.
    @ObservationIgnored private var confirmed: [SessionSummary] = []
    @ObservationIgnored private var changes: [String: PendingChanges] = [:]
    @ObservationIgnored private var deleting: Set<String> = []
    @ObservationIgnored private var deleteGenerations: [String: Int] = [:]
    @ObservationIgnored private var verifyingDropped: Set<String> = []
    /// Tracks a surfaced delete `kept` warning so unrelated request successes do not clear it.
    @ObservationIgnored private var deleteKeptNotice: String?
    /// The last save of each session. The next one waits for it, so that they arrive in order.
    @ObservationIgnored private var saving: [String: Task<Void, Never>] = [:]
    /// Counts what was saved. A list that was asked for before that is out of date.
    @ObservationIgnored private var savedCount = 0
    /// Counts model loads, unloads, and session switches so stale polls don't overwrite them.
    @ObservationIgnored private var modelEpoch = 0
    @ObservationIgnored private var modelSettingsUnsupported = false
    @ObservationIgnored private var needsModelSettingsRefresh = true
    @ObservationIgnored private var archivedGeneration = 0
    @ObservationIgnored private var undoExpiryTask: Task<Void, Never>?
    @ObservationIgnored private var undoingSessionIDs: [String: Int] = [:]
    @ObservationIgnored private var phoneTerminalSeq = 0
    @ObservationIgnored private var phoneTerminalTokens: [String: Int] = [:]
    @ObservationIgnored private var phonesFetchSeq = 0
    @ObservationIgnored private var phoneMutationSeqByID: [String: Int] = [:]
    @ObservationIgnored private var eventsSocket: EventsSocket?
    @ObservationIgnored private var workersLoadEpoch = 0
    @ObservationIgnored private var workerSettingsEpoch = 0
    @ObservationIgnored private var activeWorkersDays = 7
    @ObservationIgnored private var pendingWorkersPathFilter: String?
    @ObservationIgnored private var hasPendingWorkersPathFilter = false
    @ObservationIgnored private var openRaceWatchers: [String: Int] = [:]

    init(supervisor: HelperSupervisor? = nil, preferences: Preferences? = nil, login: LoginItem? = nil) {
        self.supervisor = supervisor ?? HelperSupervisor()
        self.preferences = preferences ?? Preferences()
        self.login = login ?? LoginItem()
    }

    #if HG_TESTING
    func setOffersForTesting() {
        guard let client else { return }
        let work = ModelsWork(client)
        work.take(ModelsResponse(models: models, engines: ["mlx": EngineStatus(there: true)]))
        work.setOfferForTesting()
        modelsWork = work
    }

    func setOverviewForTesting(models: [ModelInfo], agents: [AgentInfo]) {
        self.models = models
        self.agents = agents
        hasOverview = true
        isConnected = true
    }

    func setStatusForTesting(_ status: ServerStatus?) { self.status = status }

    func setFilesForTesting(_ files: OpenFiles?) { self.files = files }

    func setClientForTesting(_ client: APIClient?) {
        self.client = client
        projectWorks = [:]
        projectExtrasByPath = [:]
        updatingPhoneTerminalIDs = []
        phoneTerminalTokens = [:]
        phoneMutationSeqByID = [:]
        phoneTerminalProblem = nil
        connectionGeneration += 1
    }

    func setPhonesForTesting(_ phones: [PairedPhone]) {
        self.phones = phones
    }

    func setOldHelperForTesting(_ isOld: Bool) {
        isOldHelper = isOld
    }

    func currentPhonesFetchSeqForTesting() -> Int {
        phonesFetchSeq
    }

    func setConnectedForTesting(_ connected: Bool) {
        isConnected = connected
    }

    func setEventsSocketForTesting(_ socket: EventsSocket?) {
        eventsSocket?.clearCallbacks()
        eventsSocket?.stop()
        eventsSocket = socket
    }

    func eventsSocketIsUnsupportedForTesting() -> Bool {
        eventsSocket?.isUnsupported == true
    }

    func setHolderForTesting(_ id: String, count: Int) {
        holders[id] = count > 0 ? count : nil
    }

    func setDecidingForTesting(_ ids: Set<String>) {
        deciding = ids
    }

    func isDecidingForTesting(_ id: String) -> Bool {
        deciding.contains(id)
    }

    func deleteGenerationForTesting(_ id: String) -> Int {
        deleteGenerations[id, default: 0]
    }

    func archivedGenerationForTesting() -> Int {
        archivedGeneration
    }

    func setWorkersForTesting(_ response: WorkersResponse?, support: APIClient.WorkersSupport) {
        workers = response
        workersSupport = support
        if support == .supported {
            groupsSupported = true
            racesSupported = true
        }
    }

    func setPlanGroupsForTesting(_ groups: [GroupSummary], supported: Bool = true) {
        planGroups = groups
        groupsSupported = supported
    }

    func setRacesForTesting(_ races: [String: RaceComparison], supported: Bool = true) {
        racesByID = races
        racesSupported = supported
    }
    #endif

    // MARK: - Start and stop

    @ObservationIgnored private var activityTask: Task<Void, Never>?
    var activeApps: [ComputerActivity] = []
    var slingshotIsOn = false
    var isTestingDictation = false
    @ObservationIgnored var stopSlingshot: () -> Void = {}

    /// The session can be on a phone or in a closed window. Keep Stop through a brief connection loss.
    private func readActivity() async -> Duration {
        guard let client else { return .seconds(1) }
        do {
            guard let result = try await client.activeComputer(wait: activeApps.isEmpty) else { return .seconds(30) }
            if activeApps != result.active { activeApps = result.active }
        } catch {
            return .seconds(1)
        }
        return .milliseconds(activeApps.isEmpty ? 50 : 400)
    }

    func stopApps() {
        stopSlingshot()
        guard let client else { return }
        Task {
            do { activeApps = try await client.stopComputer().active }
            catch { problem = error.localizedDescription }
        }
    }

    func appName(for session: String, beside line: String) -> String? {
        guard let name = activeApps.first(where: { $0.session == session })?.name,
              !name.isEmpty, !line.contains(name) else { return nil }
        return name
    }

    private let launchStore = LaunchListStore()
    private(set) var launchList: LaunchList?
    private(set) var returning = false

    #if HG_TESTING
    func showLaunchListForTesting(_ list: LaunchList) {
        launchList = list
        returning = true
    }
    #endif

    func start() {
        guard loop == nil else { return }
        supervisor.onChange = { [weak self] in self?.refresh() }
        if supervisor.running == nil { supervisor.start() }
        launchList = launchStore.read(serverID: supervisor.readSettings()?.serverID)
        returning = launchList != nil
        permissionTask = Task { [weak self] in
            var reported: Int?
            while !Task.isCancelled {
                if let self, self.isConnected {
                    if reported != self.connectionGeneration {
                        reported = self.connectionGeneration
                        await self.permissions.refresh()
                    }
                    if self.preferences.awakeForPhone { await self.lookForPhones() }
                } else {
                    reported = nil
                }
                try? await Task.sleep(for: .seconds(10))
            }
        }
        activityTask = Task { [weak self] in
            while !Task.isCancelled, let delay = await self?.readActivity() {
                try? await Task.sleep(for: delay)
            }
        }
        loop = Task { [weak self] in
            while !Task.isCancelled {
                // Arm before reading. A change during the read must wake the next pass too.
                let (stream, signal) = AsyncStream<Void>.makeStream()
                guard self != nil else { return }
                self?.wake = signal
                let seconds = await self?.lookAndPlan()
                let timer = seconds.map { delay in
                    Task {
                        try await Task.sleep(for: .seconds(delay))
                        signal.finish()
                    }
                }
                for await _ in stream {}
                timer?.cancel()
            }
        }
    }

    func stop() async {
        permissionTask?.cancel()
        permissions.cancel()
        activityTask?.cancel()
        loop?.cancel()
        wake?.finish()
        undoExpiryTask?.cancel()
        undoExpiryTask = nil
        keepAwake.update(false)
        statusDetailWatches.removeAll()
        socketErrorWatches.removeAll()
        verifyingDropped.removeAll()
        reading = nil
        projectsTask?.cancel()
        projectsTask = nil
        for conversation in conversations.values { conversation.socket.disconnect() }
        events?.stop()
        events = nil
        conversations = [:]
        projectWorks = [:]
        projectExtrasByPath = [:]
        stopEventsSocket()
        await supervisor.stop()
    }

    /// Looks again now instead of after the pause.
    func refresh(all: Bool = false) {
        if all {
            overviewAt = nil
            projectsNextAt = nil
            needsModelSettingsRefresh = true
        }
        wake?.finish()
    }

    private func lookAndPlan() async -> Double? {
        await look()
        guard supervisor.running != nil else { return nil }
        guard isConnected else { return 0.3 }
        if visibleWindows > 0, loading != nil { return 0.4 }
        let isWorking = sessions.contains { $0.isActive || $0.isWaiting }
        return Self.nextRead(visible: visibleWindows > 0, working: isWorking,
                             watching: events?.watchesSessions == true, oldPhones: hadPhonesBefore,
                             checking: agents.contains { $0.state == .checking })
    }

    static func nextRead(visible: Bool, working: Bool, watching: Bool, oldPhones: Bool, checking: Bool = false) -> Double? {
        // No event tells when the helper has asked them all. Without a window nobody would look again.
        if checking { return 1.5 }
        if visible { return working ? 1.5 : 3 }
        if watching && !oldPhones { return nil }
        return working ? 3 : 8
    }

    // MARK: - Reading

    #if HYPERGRAVITY_WIDGETS
    @ObservationIgnored let glanceWriter = GlanceWriter()
    #endif

    private func look() async {
        guard let running = supervisor.running else {
            #if HYPERGRAVITY_WIDGETS
            if connected != nil { glanceWriter.disconnect() }
            #endif
            if isConnected { isConnected = false }
            screenSync?.cancel()
            connected = nil
            return
        }
        if connected != running { await connect(running) }
        #if HYPERGRAVITY_WIDGETS
        if connected == running { glanceWriter.update() }
        #endif
        guard let client else { return }
        let savedCount = savedCount
        let visible = visibleWindows > 0
        if visible { scheduleProjectsRefresh(client, running: running) }
        async let overview: Void = readOverview(client)
        do {
            async let sessionsReply = client.fetchSessionsList()
            async let pending = pending(client)
            let (newSessionsReply, newPending) = try await (sessionsReply, pending)
            guard supervisor.running == running else { return }
            let useFresh = savedCount == self.savedCount
            take(
                useFresh ? newSessionsReply.sessions : confirmed,
                newPending,
                archivedCount: useFresh ? newSessionsReply.archivedCount : archivedCount
            )
            if !isConnected {
                isConnected = true
                for conversation in conversations.values where holders[conversation.id, default: 0] > 0 {
                    conversation.socket.reconnectNow()
                }
            }
        } catch {
            lost(error)
            return
        }
        if Date() >= nextNightCheck {
            nextNightCheck = Date().addingTimeInterval(20)
            Task { await refreshNight() }
        }
        await overview
        // Its person stands there with the phone.
        if hadPhonesBefore { await lookForPhones() }
    }

    private func connect(_ running: HelperSupervisor.Running) async {
        guard let settings = supervisor.readSettings() else { return }
        if let launchList, launchList.serverID != running.serverID {
            self.launchList = nil
            returning = false
            launchStore.clear()
        }
        let config = settings.connection(port: running.port)
        #if HYPERGRAVITY_WIDGETS
        glanceWriter.connect(.init(macName: config.macName, loopbackPort: running.port,
                                   token: config.token, serverID: running.serverID))
        #endif
        if let client {
            await client.updateConfig(config)
            await client.invalidateVerifiedRoutes()
        } else {
            client = APIClient(config: config)
        }
        events?.stop()
        if let client {
            rulesList = RulesListModel(client: client, device: .mac)
            events = EventsSocket(client: client)
            events?.onSessionsChanged = { [weak self] in
                guard let self, self.visibleWindows == 0 else { return }
                self.refresh()
            }
            events?.onSessionPurged = { [weak self] in self?.receivePurge($0) }
            nextNightCheck = .distantPast
            supportsWeek = true
            night = nil
            events?.onNightChange = { [weak self] event, shift in
                guard let self else { return }
                switch event {
                case .nightUpdated:
                    if shift?.state != .running { self.releaseNight() }
                    Task { await self.refreshNight() }
                case .ruleOfferUpdated: Task { await self.rulesList?.load() }
                case .unknown: break
                }
            }
            events?.start()
        }
        if files == nil, let client { files = .onMac(client) }
        if modelsWork == nil, let client {
            let work = ModelsWork(client)
            work.onOpenAccessSetting = { Outside.openPrivacyFilesAndFolders() }
            modelsWork = work
        }
        connected = running
        screenSync?.cancel()
        if running.owner == .app, let client {
            screens.open(server: running.serverID)
            screenSync = Task { [weak self] in
                while !Task.isCancelled, self?.supervisor.running == running {
                    await self?.screens.restore { try await client.restoreScreen($0) }
                    try? await Task.sleep(for: .seconds(20))
                }
            }
        }
        MacVoices.shared.isReachable = { [weak self] in self?.connected != nil }
        MacVoices.shared.connect(client)
        isOldHelper = false
        modelSettingsUnsupported = false
        needsModelSettingsRefresh = true
        suggestedModelsError = nil
        hasLoadedDownloads = false
        overviewAt = nil
        archivedCount = nil
        archivedSessions = []
        cachedSessions = [:]
        verifyingDropped.removeAll()
        archivedHasMore = false
        hasLoadedArchived = false
        isLoadingArchived = false
        archivedError = nil
        archivedGeneration += 1
        projectsTask?.cancel()
        projectsTask = nil
        projectsEpoch += 1
        projectsNextAt = nil
        projectsFailureCount = 0
        supportsProjects = true
        hasLoadedProjects = false
        projects = []
        projectWorks = [:]
        projectExtrasByPath = [:]
        sameInProject = [:]
        externalRequests = []
        connectionGeneration += 1
        updatingPhoneTerminalIDs = []
        phoneTerminalTokens = [:]
        phoneMutationSeqByID = [:]
        phoneTerminalProblem = nil
        externalMCP = nil
        isLoadingExternalMCP = false
        isExternalMCPBusy = false
        externalMCPProblem = nil
        externalMCPNotice = nil
        externalMCPUnsupported = false
        agentManagementUnsupported = true
        isMutatingAgent = false
        testingEndpointIDs = []
        endpointTestResults = [:]
        workersLoadEpoch += 1
        workerSettingsEpoch += 1
        workers = nil
        workersSupport = .unavailable
        isLoadingWorkers = false
        workersPathFilter = nil
        pendingWorkersPathFilter = nil
        hasPendingWorkersPathFilter = false
        workersProblem = nil
        isSavingWorkerSettings = false
        workerSettingsProblem = nil
        planGroups = []
        groupsSupported = false
        racesByID = [:]
        racesSupported = false
        openRaceWatchers = [:]
        stopEventsSocket()
    }

    private func lost(_ error: Error) {
        guard !error.isCancellation, (error as? APIError)?.statusCode != 507 else { return }
        isConnected = false
        overviewAt = nil
        if case APIError.unauthorized? = error as? APIError {
            // New secrets were made, perhaps in Terminal. They are in the settings file.
            connected = nil
        }
    }

    /// What waits for an answer. An old helper has no list of it, so its sessions are asked.
    private func pending(_ client: APIClient) async throws -> PendingWork {
        if !isOldHelper {
            do {
                return try await client.fetchPending()
            } catch let error as APIError where error.statusCode == 404 {
                isOldHelper = true
            }
        }
        var approvals: [ApprovalRequest] = []
        var questions: [UserQuestion] = []
        for session in sessions.filter(\.isWaiting).prefix(5) {
            guard let detail = try? await client.fetchSessionDetail(id: session.id) else { continue }
            approvals += detail.pendingApprovals
            questions += detail.pendingQuestions
        }
        return PendingWork(approvals: approvals, questions: questions)
    }

    func take(_ new: [SessionSummary], _ pending: PendingWork, archivedCount: Int? = nil) {
        let isAfterLoss = supervisor.losses != knownLosses
        knownLosses = supervisor.losses
        rawApprovals = pending.approvals
        let open = pending.approvals.filter { !deciding.contains($0.id) }
        if approvals != open { approvals = open }
        if questions != pending.questions { questions = pending.questions }
        if externalRequests != pending.externalRequests { externalRequests = pending.externalRequests }
        let openIDs = Set(open.map(\.id))
        let openSame = pending.sameInProject.reduce(into: [String: [PendingWork.SameCommand]]()) { result, pair in
            guard openIDs.contains(pair.key) else { return }
            let siblings = pair.value.filter { $0.id != pair.key && !deciding.contains($0.id) }
            if !siblings.isEmpty { result[pair.key] = siblings }
        }
        if sameInProject != openSame { sameInProject = openSame }
        let newIDs = Set(new.map(\.id))
        MessageDrafts.shared.reconcile(newIDs, archived: archivedCount, client: client)
        Outbox.shared.connected(client)
        let previousArchivedCount = self.archivedCount
        let archivedGrew: Bool
        if let newCount = archivedCount {
            archivedGrew = previousArchivedCount.map { newCount > $0 } ?? (newCount > 0)
        } else {
            archivedGrew = false
        }
        var toVerify: [String] = []
        for session in confirmed where !newIDs.contains(session.id) {
            if let pending = changes[session.id]?.applied(to: session), pending.isArchived {
                cachedSessions[session.id] = pending
            } else if session.isArchived {
                cachedSessions[session.id] = session
            } else if archivedGrew,
                      holders[session.id, default: 0] > 0,
                      !deleting.contains(session.id),
                      cachedSessions[session.id] == nil {
                // Keep the open session visible while checking whether it was archived or deleted remotely.
                cachedSessions[session.id] = session
                toVerify.append(session.id)
            }
        }
        for id in newIDs {
            cachedSessions.removeValue(forKey: id)
            archivedSessions.removeAll { $0.id == id }
            verifyingDropped.remove(id)
        }
        if archivedCount == nil {
            if !cachedSessions.isEmpty { cachedSessions = [:] }
            if !archivedSessions.isEmpty { archivedSessions = [] }
            if !verifyingDropped.isEmpty { verifyingDropped.removeAll() }
            if archivedHasMore { archivedHasMore = false }
            if hasLoadedArchived { hasLoadedArchived = false }
        } else if archivedCount == 0 {
            let kept = cachedSessions.filter { changes[$0.key] != nil }
            if kept != cachedSessions { cachedSessions = kept }
            if !archivedSessions.isEmpty { archivedSessions = [] }
            if archivedHasMore { archivedHasMore = false }
        }
        if self.archivedCount != archivedCount { self.archivedCount = archivedCount }
        if confirmed.count != new.count || Set(confirmed.map(\.effectiveProjectPath)) != Set(new.map(\.effectiveProjectPath)) {
            if projectsFailureCount == 0 { projectsNextAt = nil }
        }
        confirmed = new
        showSessions()
        if !hasSessions {
            hasSessions = true
            launchList = nil
            if connected != nil { saveLaunchList() }
        }
        onNotificationSnapshot(new, rawApprovals, pending.questions, isAfterLoss)
        updateKeepAwake()
        for id in toVerify {
            verifyDroppedSession(id)
        }
    }

    private func showSessions(workOnly: Bool = false) {
        let activeIDs = Set(confirmed.map(\.id))
        let unarchiving = cachedSessions.values.filter { cached in
            !activeIDs.contains(cached.id)
                && !deleting.contains(cached.id)
                && changes[cached.id]?.applied(to: cached).isArchived == false
        }
        let shown = (confirmed + unarchiving)
            .filter { !deleting.contains($0.id) }
            .map { changes[$0.id]?.applied(to: $0) ?? $0 }
        let changed = sessions != shown
        // The Mac indexes title, folder and date. A line of progress changes none of them.
        if !hasSessions || (changed && !workOnly) { MacSpotlightIndex.update(shown) }
        if changed {
            groupCache.changed(from: sessions, to: shown)
            sessions = shown
        }
        #if !HG_JOURNEYS
        syncPreviewStores()
        #endif
        keepPlaces(shown)
        let sorted = groupCache.groups(order: preferences.listOrder, kept: kept) {
            SessionGroups(shown, kept: kept, order: preferences.listOrder, projects: projects)
        }
        if groups != sorted {
            groups = sorted
            if hasSessions, connected != nil { saveLaunchList() }
        }
        // Reconcile queued merges even when neither ProjectView nor ProjectSidePanel is mounted.
        for work in projectWorks.values where work.isMerging {
            work.syncSessions(shown)
        }
    }

    private func saveLaunchList() {
        guard let connected, supervisor.running == connected else { return launchStore.clear() }
        launchStore.save(LaunchList(serverID: connected.serverID, groups: groups))
    }

    func setListOrder(_ order: ListOrder) {
        guard preferences.listOrder != order else { return }
        preferences.listOrder = order
        showSessions()
    }

    func toggleListOrder() {
        setListOrder(preferences.listOrder == .state ? .project : .state)
    }

    func canUndoList(at now: Date) -> Bool {
        listUndo.isActive(at: now) && !listUndo.isUndoing
    }

    private func keepPlaces(_ shown: [SessionSummary]) {
        for id in Set(kept.keys).union(holders.keys) {
            let work = shown.first { $0.id == id }?.work
            guard holders[id, default: 0] > 0, let work else { kept[id] = nil; continue }
            switch work.state {
            case .ready: kept[id] = work
            case .done: break
            case .needsYou, .working: kept[id] = nil
            }
        }
    }

    /// What an open session says about its work, a moment before the list does.
    private func take(_ work: Work, for id: String) {
        if let index = confirmed.firstIndex(where: { $0.id == id }) {
            guard confirmed[index].work != work else { return }
            confirmed[index].work = work
            savedCount += 1
            showSessions(workOnly: true)
            if hasSessions { onNotificationSnapshot(confirmed, rawApprovals, questions, false) }
            return
        }
        if var cached = cachedSessions[id], cached.work != work {
            cached.work = work
            cachedSessions[id] = cached
            if let index = archivedSessions.firstIndex(where: { $0.id == id }) {
                archivedSessions[index] = cached
            }
        }
    }

    /// Its copy was taken away or made anew, so it stands in another folder. Everything else comes
    /// with the list, which also finds out what is news.
    private func follow(_ session: SessionSummary) {
        if let index = confirmed.firstIndex(where: { $0.id == session.id }) {
            guard confirmed[index].workspacePath != session.workspacePath || confirmed[index].copyOf != session.copyOf else { return }
            confirmed[index].workspacePath = session.workspacePath
            confirmed[index].copyOf = session.copyOf
            savedCount += 1
            showSessions()
            return
        }
        if session.isArchived {
            guard cachedSessions[session.id] != session else { return }
            cachedSessions[session.id] = session
            if let index = archivedSessions.firstIndex(where: { $0.id == session.id }) {
                archivedSessions[index] = session
            }
        } else if cachedSessions[session.id] != nil {
            replace(session)
        }
    }

    var reachableWhilePaired: Bool {
        isConnected && preferences.awakeForPhone && phones.contains { $0.kind == .phone }
    }

    func updateKeepAwake() {
        // One that waits for you does nothing meanwhile, so the Mac may sleep.
        guard isConnected else { keepAwake.update(false); return }
        let working = preferences.keepsAwake && sessions.contains { $0.isActive && !$0.isWaiting }
        keepAwake.update(working || reachableWhilePaired, night: preferences.keepsAwake ? night : nil)
    }

    func setNotificationPermission(_ permission: NotificationPermission) {
        if notificationPermission != permission { notificationPermission = permission }
    }

    func refreshNotificationPermission() {
        onRefreshNotificationPermission()
    }

    func notificationsPreferenceChanged() {
        onNotificationsChanged()
    }

    /// A hidden Mac needs one snapshot per connection or explicit refresh.
    /// A pending agent check alone does not need another model scan.
    func readOverview(_ client: APIClient) async {
        if let overviewTask { return await overviewTask.value }
        if visibleWindows == 0, overviewAt != nil {
            if agents.contains(where: { $0.state == .checking }),
               let reply = try? await client.fetchAgentsResponse() { take(reply) }
            return
        }
        let task = Task { await lookAtModels(client) }
        overviewTask = task
        await task.value
        overviewTask = nil
    }

    func shortcutFolder(_ named: String, client: APIClient) async throws -> String? {
        if named.isEmpty { return status?.workWithoutProject == true ? WithoutProject.folder : nil }
        let rows = try await client.fetchProjects()
        return PreparedPrompt(project: named, prompt: "", from: nil, paths: rows.filter { !$0.missing }.map(\.path)).folder
    }

    func prepareStart(_ client: APIClient, worker: Worker? = nil) async {
        if !hasOverview || overviewAt == nil || overviewTask != nil { await readOverview(client) }
        for _ in 0..<20 {
            let choice = worker ?? suggestedWorker
            guard !Task.isCancelled, agents.contains(where: {
                $0.state == .checking && (choice == nil || $0.id == choice?.agentID)
            }) else { break }
            if let reply = try? await client.fetchAgentsResponse() { take(reply) }
            if agents.contains(where: { $0.state == .checking }) { try? await Task.sleep(for: .milliseconds(400)) }
        }
    }

    /// Models, memory and phones change slowly and cost LM Studio a question each time.
    private func lookAtModels(_ client: APIClient) async {
        if loading != nil, !isOldHelper {
            let new: ModelLoading? = try? await client.fetchLoading()
            if new == nil { overviewAt = nil }
            if new != nil || !isLoadingHere {
                loading = new
                modelsWork?.take(loading: new.map { LoadingModel(modelID: $0.modelID, progress: $0.progress) })
            }
        }
        let limit: Double = visibleWindows > 0 ? (status?.model?.doing != nil ? 2 : 10) : 60
        if let overviewAt, ContinuousClock.now - overviewAt < .seconds(limit) { return }
        overviewAt = .now
        let epoch = modelEpoch
        let shouldFetchModelSettings = modelsWork != nil
            && !modelSettingsUnsupported
            && (needsModelSettingsRefresh || modelsWork?.settings == nil)
        let modelSettingsVersion = modelsWork?.settingsVersion ?? 0
        async let statusReply = client.fetchStatus()
        async let modelsReply = client.fetchModelsCatalog(again: false)
        async let agents = client.fetchAgentsResponse()
        async let modelSettingsReply: Result<ModelSettings, Error>? = shouldFetchModelSettings
            ? {
                do { return .success(try await client.fetchModelSettings()) }
                catch { return .failure(error) }
            }()
            : nil
        let statusResult = try? await statusReply
        let modelsResult = try? await modelsReply
        let agentsResult = try? await agents
        if epoch == modelEpoch {
            var readingSessionToFetch: String?
            if let status = statusResult {
                if status != self.status { self.status = status }
                modelsWork?.take(status)
                if status.model?.state == .loading, !isLoadingHere, let active = status.model {
                    let nextLoading = ModelLoading(modelID: active.modelID, progress: active.progress ?? 0)
                    if nextLoading != self.loading { self.loading = nextLoading }
                } else if status.model?.state != .loading, !isLoadingHere, self.loading != nil {
                    self.loading = nil
                }
                let next: LoadedContext? = status.model.flatMap { loaded in
                    guard let length = loaded.contextLength, length > 0 else { return nil }
                    return LoadedContext(modelID: loaded.modelID, length: length, wished: nil)
                }
                if next != statusLoadedContext { statusLoadedContext = next }
                if status.loadedModels.isEmpty, next == nil, lastLoadedContext != nil {
                    lastLoadedContext = nil
                }
                if status.model?.state == .loaded, status.model?.doing == .reading,
                   let sessionID = status.model?.sessionID {
                    if let open = conversations[sessionID], open.socket.connectionState.isConnected {
                        takeReadingDetail(open.socket.statusDetail, for: sessionID)
                    } else if visibleWindows > 0 {
                        readingSessionToFetch = sessionID
                    }
                } else if reading != nil {
                    reading = nil
                }
            }
            if let catalog = modelsResult {
                modelsWork?.take(catalog)
                let reply = catalog.response
                let newModels = modelsWork?.rows ?? reply.models
                if newModels != self.models { self.models = newModels }
                var lengths: [String: Int] = [:]
                for model in reply.models where model.loaded {
                    if let length = model.contextLength, length > 0 { lengths[model.id] = length }
                }
                if lengths != modelLoadedContexts { modelLoadedContexts = lengths }
                if let last = lastLoadedContext {
                    let stillLoaded = reply.models.contains { $0.id == last.modelID && $0.loaded }
                    let reported = lengths[last.modelID] ?? (statusLoadedContext?.modelID == last.modelID ? statusLoadedContext?.length : nil)
                    if !stillLoaded || (reported != nil && last.length != nil && reported != last.length) {
                        lastLoadedContext = nil
                    }
                }
            }
            if let new = agentsResult { take(new) }
            if !hasOverview { hasOverview = true }
            if let work = modelsWork, work.supportsLocalModels, !modelSettingsUnsupported,
               let fetched = await modelSettingsReply {
                switch fetched {
                case let .success(fetchedSettings):
                    work.take(fetchedSettings, ifVersion: modelSettingsVersion)
                    needsModelSettingsRefresh = false
                case let .failure(error as APIError) where error.statusCode == 404 || error.statusCode == 405:
                    modelSettingsUnsupported = true
                    needsModelSettingsRefresh = false
                case .failure:
                    break
                }
            }
            if let sessionID = readingSessionToFetch,
               let detail = try? await client.fetchSessionDetail(id: sessionID),
               self.status?.model?.doing == .reading,
               self.status?.model?.sessionID == sessionID {
                takeReadingDetail(detail.activeDetail, for: sessionID)
            }
        } else {
            // A load, unload, or session switch finished mid-flight; poll again with fresh state.
            overviewAt = nil
            if let new = agentsResult { take(new) }
            if !hasOverview { hasOverview = true }
        }
        let shouldLoadWorkers = visibleWindows > 0 && workersSupport != .unsupported && !isSavingWorkerSettings && !isLoadingWorkers
        let shouldLoadDetails = !isOldHelper
        let phonesGeneration = connectionGeneration
        let phonesSeq = phonesFetchSeq
        Task { [weak self] in
            guard let self else { return }
            async let workersTask: Void = shouldLoadWorkers
                ? loadWorkers(days: activeWorkersDays, useCurrentFilter: true, silent: true)
                : ()
            if shouldLoadDetails {
                async let settings = client.fetchHelperSettings()
                async let phones = client.fetchPhones()
                async let loading: ModelLoading? = client.fetchLoading()
                if let new = try? await settings, new != self.settings { self.settings = new }
                if let new = try? await phones { take(new, startedAt: phonesSeq, generation: phonesGeneration) }
                if let new = try? await loading, (new != nil || !isLoadingHere), new != self.loading {
                    self.loading = new
                    modelsWork?.take(loading: self.loading.map { LoadingModel(modelID: $0.modelID, progress: $0.progress) })
                }
            }
            await workersTask
        }
    }

    private func take(_ response: AgentsResponse) {
        agentManagementUnsupported = response.supportsManagement != true
        take(response.agents)
    }

    private func take(_ new: [AgentInfo]) {
        if new != agents { agents = new }
        // The helper is still asking them, which takes a few seconds.
        if visibleWindows > 0, new.contains(where: { $0.state == .checking }) { overviewAt = nil }
    }

    /// For as long as a list of them can be seen, so that it shows at once when someone has signed in
    /// or installed one. `andLimits` where it also says what is left of their plans, which goes on changing.
    func watchAgents(andLimits: Bool = false) async {
        while !Task.isCancelled {
            if let new = try? await client?.fetchAgentsResponse(inView: true) {
                take(new)
                guard andLimits || new.agents.contains(where: \.isAboutToChange) else { return }
                await AgentInfo.pause { agents }
                continue
            }
            try? await Task.sleep(for: .seconds(2))
        }
    }

    /// Says what went wrong, if something did.
    func signIn(to agent: String) async -> String? { await change { try await $0.signIn(agent: agent) } }

    func stopSigningIn(to agent: String) async -> String? { await change { try await $0.stopSigningIn(agent: agent) } }

    private func change(_ call: (APIClient) async throws -> AgentInfo) async -> String? {
        guard let client else { return nil }
        do {
            let changed = try await call(client)
            upsertAgent(changed)
            return nil
        } catch {
            return error.localizedDescription
        }
    }

    private func upsertAgent(_ changed: AgentInfo) {
        if agents.contains(where: { $0.id == changed.id }) {
            agents = agents.map { $0.id == changed.id ? changed : $0 }
        } else {
            agents.append(changed)
        }
    }

    // MARK: - Accounts, custom ACP, endpoints, and external MCP

    func addAccount(kind: String, label: String) async -> String? {
        let request: AddAccountRequest
        switch AddAccountRequest.make(kind: kind, label: label) {
        case let .success(valid): request = valid
        case let .failure(error): return error.message
        }
        guard let client else {
            return Copy.Agents.notConnected
        }
        guard !isOldHelper else {
            agentManagementUnsupported = true
            return Copy.Agents.olderHelper
        }
        isMutatingAgent = true
        defer { isMutatingAgent = false }
        do {
            let created = try await client.addAgentAccount(request)
            agentManagementUnsupported = false
            upsertAgent(created)
            refresh()
            return nil
        } catch {
            if AgentManagementSupport.isRouteMissing(error) {
                agentManagementUnsupported = true
            }
            return AgentManagementSupport.errorMessage(for: error)
        }
    }

    func removeAccount(id: String) async -> String? {
        guard let client else {
            return Copy.Agents.notConnected
        }
        guard !isOldHelper else {
            agentManagementUnsupported = true
            return Copy.Agents.olderHelper
        }
        isMutatingAgent = true
        defer { isMutatingAgent = false }
        do {
            _ = try await client.removeAgentAccount(id: id)
            agentManagementUnsupported = false
            agents.removeAll { $0.id == id }
            refresh()
            return nil
        } catch {
            return AgentManagementSupport.errorMessage(for: error)
        }
    }

    func addACP(name: String, command: String, argsText: String) async -> String? {
        let request: AddACPRequest
        switch AddACPRequest.make(name: name, command: command, argsText: argsText) {
        case let .success(valid): request = valid
        case let .failure(error): return error.message
        }
        guard let client else {
            return Copy.Agents.notConnected
        }
        guard !isOldHelper else {
            agentManagementUnsupported = true
            return Copy.Agents.olderHelper
        }
        isMutatingAgent = true
        defer { isMutatingAgent = false }
        do {
            let created = try await client.addCustomACP(request)
            agentManagementUnsupported = false
            upsertAgent(created)
            refresh()
            return nil
        } catch {
            if AgentManagementSupport.isRouteMissing(error) {
                agentManagementUnsupported = true
            }
            return AgentManagementSupport.errorMessage(for: error, fallback: Copy.Agents.acpProbeFailed)
        }
    }

    func removeACP(id: String) async -> String? {
        guard let client else {
            return Copy.Agents.notConnected
        }
        guard !isOldHelper else {
            agentManagementUnsupported = true
            return Copy.Agents.olderHelper
        }
        isMutatingAgent = true
        defer { isMutatingAgent = false }
        do {
            _ = try await client.removeCustomACP(id: id)
            agentManagementUnsupported = false
            agents.removeAll { $0.id == id }
            refresh()
            return nil
        } catch {
            return AgentManagementSupport.errorMessage(for: error)
        }
    }

    func addEndpoint(_ request: AddEndpointRequest) async -> String? {
        guard let client else {
            return Copy.Agents.notConnected
        }
        guard !isOldHelper else {
            agentManagementUnsupported = true
            return Copy.Agents.olderHelper
        }
        isMutatingAgent = true
        defer { isMutatingAgent = false }
        do {
            let created = try await client.addCustomEndpoint(request)
            agentManagementUnsupported = false
            upsertAgent(created)
            refresh()
            return nil
        } catch {
            if AgentManagementSupport.isRouteMissing(error) {
                agentManagementUnsupported = true
            }
            return AgentManagementSupport.errorMessage(for: error)
        }
    }

    func updateEndpoint(id: String, _ request: UpdateEndpointRequest) async -> String? {
        guard let client else {
            return Copy.Agents.notConnected
        }
        guard !isOldHelper else {
            agentManagementUnsupported = true
            return Copy.Agents.olderHelper
        }
        isMutatingAgent = true
        defer { isMutatingAgent = false }
        do {
            let updated = try await client.updateCustomEndpoint(id: id, request)
            agentManagementUnsupported = false
            upsertAgent(updated)
            endpointTestResults.removeValue(forKey: id)
            refresh()
            return nil
        } catch {
            return AgentManagementSupport.errorMessage(for: error)
        }
    }

    func removeEndpoint(id: String) async -> String? {
        guard let client else {
            return Copy.Agents.notConnected
        }
        guard !isOldHelper else {
            agentManagementUnsupported = true
            return Copy.Agents.olderHelper
        }
        isMutatingAgent = true
        defer { isMutatingAgent = false }
        do {
            _ = try await client.removeCustomEndpoint(id: id)
            agentManagementUnsupported = false
            agents.removeAll { $0.id == id }
            endpointTestResults.removeValue(forKey: id)
            refresh()
            return nil
        } catch {
            return AgentManagementSupport.errorMessage(for: error)
        }
    }

    func testEndpoint(id: String) async {
        guard let client else {
            endpointTestResults[id] = EndpointTestResponse(ok: false, rawMessage: Copy.Agents.notConnected)
            return
        }
        guard !isOldHelper else {
            agentManagementUnsupported = true
            endpointTestResults[id] = EndpointTestResponse(ok: false, rawMessage: Copy.Agents.olderHelper)
            return
        }
        guard testingEndpointIDs.insert(id).inserted else { return }
        defer { testingEndpointIDs.remove(id) }
        endpointTestResults.removeValue(forKey: id)
        do {
            let result = try await client.testCustomEndpoint(id: id)
            agentManagementUnsupported = false
            endpointTestResults[id] = result
        } catch {
            guard !error.isCancellation else { return }
            endpointTestResults[id] = EndpointTestResponse(
                ok: false,
                rawMessage: AgentManagementSupport.errorMessage(for: error)
            )
        }
    }

    func dismissEndpointTest(id: String) {
        endpointTestResults.removeValue(forKey: id)
    }

    @discardableResult
    func loadExternalMCP(surfaceError: Bool = false) async -> Bool {
        if isOldHelper {
            externalMCP = nil
            externalMCPUnsupported = true
            externalMCPProblem = nil
            return false
        }
        guard let client, isConnected else {
            return false
        }
        guard !isLoadingExternalMCP else {
            return false
        }
        isLoadingExternalMCP = true
        defer { isLoadingExternalMCP = false }
        do {
            let state = try await client.fetchExternalMCP()
            externalMCP = state
            externalMCPUnsupported = false
            externalMCPProblem = nil
            return true
        } catch {
            guard !error.isCancellation else { return false }
            if AgentManagementSupport.isRouteMissing(error) {
                externalMCP = nil
                externalMCPUnsupported = true
                externalMCPProblem = nil
            } else if surfaceError || externalMCP == nil {
                externalMCPProblem = AgentManagementSupport.errorMessage(for: error)
            }
            return false
        }
    }

    func setExternalMCP(enabled: Bool) async {
        guard let client, !isOldHelper, !externalMCPUnsupported, !isExternalMCPBusy else { return }
        isExternalMCPBusy = true
        defer { isExternalMCPBusy = false }
        externalMCPProblem = nil
        externalMCPNotice = nil
        do {
            externalMCP = try await client.setExternalMCP(enabled: enabled)
            externalMCPUnsupported = false
        } catch {
            guard !error.isCancellation else { return }
            if AgentManagementSupport.isRouteMissing(error) {
                externalMCP = nil
                externalMCPUnsupported = true
            } else {
                externalMCPProblem = AgentManagementSupport.errorMessage(for: error)
            }
        }
    }

    func rotateExternalMCPKey() async {
        guard let client, !isOldHelper, !externalMCPUnsupported, !isExternalMCPBusy else { return }
        isExternalMCPBusy = true
        defer { isExternalMCPBusy = false }
        externalMCPProblem = nil
        externalMCPNotice = nil
        do {
            if let updated = try await client.rotateExternalMCPToken() {
                externalMCP = updated
                externalMCPNotice = Copy.Agents.externalAgentsResetDone
            } else if await loadExternalMCP(surfaceError: true) {
                externalMCPNotice = Copy.Agents.externalAgentsResetDone
            }
        } catch {
            guard !error.isCancellation else { return }
            if AgentManagementSupport.isRouteMissing(error) {
                externalMCP = nil
                externalMCPUnsupported = true
            } else {
                externalMCPProblem = AgentManagementSupport.errorMessage(for: error)
            }
        }
    }

    func dismissExternalMCPProblem() {
        externalMCPProblem = nil
    }

    func dismissExternalMCPNotice() {
        externalMCPNotice = nil
    }

    /// After someone has installed one or signed in to it.
    func lookForAgents() async {
        guard let client, let new = try? await client.fetchAgentsResponse(again: true) else { return }
        take(new)
        refresh()
    }

    func lookForPhones() async {
        guard let client, !isOldHelper else { return }
        let generation = connectionGeneration
        let fetchSeq = phonesFetchSeq
        guard let new = try? await client.fetchPhones() else { return }
        take(new, startedAt: fetchSeq, generation: generation)
    }

    func take(_ new: PairedPhones, startedAt fetchSeq: Int? = nil, generation: Int? = nil) {
        if let generation, generation != connectionGeneration { return }
        let mergedPhones: [PairedPhone]
        if let fetchSeq {
            let localByID = Dictionary(phones.map { ($0.id, $0) }, uniquingKeysWith: { _, latest in latest })
            mergedPhones = new.phones.map { incoming in
                if let local = localByID[incoming.id],
                   phoneMutationSeqByID[incoming.id, default: 0] > fetchSeq {
                    return local
                }
                return incoming
            }
            let survivingIDs = Set(mergedPhones.map(\.id))
            phoneMutationSeqByID = phoneMutationSeqByID.filter { survivingIDs.contains($0.key) }
        } else {
            mergedPhones = new.phones
        }
        if supervisor.running?.owner == .app {
            screens.retain(Set(mergedPhones.filter(\.hasFullRights).map(\.id)))
        }
        if mergedPhones != phones { phones = mergedPhones }
        if new.hadPhonesBefore != hadPhonesBefore { hadPhonesBefore = new.hadPhonesBefore }
        if new.isOldPhoneHere { onOldPhone() }
    }

    /// Takes a phone back. Its connections end at once.
    func remove(_ phone: PairedPhone) async {
        guard let client else { return }
        let generation = connectionGeneration
        do {
            try await client.removePhone(id: phone.id)
            guard connectionGeneration == generation else { return }
            screens.forget(phone.id)
            clearRequestProblem()
            phoneTerminalTokens[phone.id] = nil
            updatingPhoneTerminalIDs.remove(phone.id)
            phoneMutationSeqByID.removeValue(forKey: phone.id)
        } catch {
            guard connectionGeneration == generation else { return }
            say(error)
        }
        await lookForPhones()
    }

    func dismissPhoneTerminalProblem() {
        phoneTerminalProblem = nil
    }

    static func phoneTerminalGuardError(
        existing: PairedPhone?,
        isOldHelper: Bool,
        hasClient: Bool,
        allowed: Bool
    ) -> String? {
        guard hasClient else { return Copy.Actions.notConnected }
        guard !isOldHelper else { return Copy.Terminal.updateMac }
        guard let existing else { return Copy.Terminal.phoneNotPaired }
        if !existing.supportsTerminal {
            return Copy.Terminal.updateMac
        }
        if allowed && !existing.hasFullRights {
            return Copy.Terminal.phoneNeedsFullAccess
        }
        return nil
    }

    static func phoneTerminalError(for error: Error) -> String {
        if let apiError = error as? APIError {
            if apiError.isMissingRoute || apiError.statusCode == 501 {
                return Copy.Terminal.updateMac
            }
            if case let .serverError(422, message) = apiError,
               message.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty {
                return Copy.Terminal.updateMac
            }
        }
        return AgentManagementSupport.errorMessage(for: error)
    }

    func applyPhoneTerminalUpdate(_ updated: PairedPhone, requested allowed: Bool, generation: Int) {
        guard connectionGeneration == generation else { return }
        guard let index = phones.firstIndex(where: { $0.id == updated.id }) else { return }
        phonesFetchSeq += 1
        phoneMutationSeqByID[updated.id] = phonesFetchSeq
        phones[index] = updated
        if updated.allowTerminal != allowed {
            if allowed {
                phoneTerminalProblem = updated.hasFullRights ? Copy.Terminal.updateMac : Copy.Terminal.phoneNeedsFullAccess
            } else {
                phoneTerminalProblem = Copy.Terminal.couldNotTurnOff
            }
        } else {
            phoneTerminalProblem = nil
        }
    }

    func setPhoneTerminal(id: String, allowed: Bool) async {
        guard !updatingPhoneTerminalIDs.contains(id) else { return }
        let existing = phones.first(where: { $0.id == id })
        if let guardError = Self.phoneTerminalGuardError(
            existing: existing,
            isOldHelper: isOldHelper,
            hasClient: client != nil,
            allowed: allowed
        ) {
            phoneTerminalProblem = guardError
            return
        }
        guard let client else { return }
        let generation = connectionGeneration
        phoneTerminalSeq += 1
        let token = phoneTerminalSeq
        phoneTerminalTokens[id] = token
        phoneTerminalProblem = nil
        updatingPhoneTerminalIDs.insert(id)
        defer {
            if self.connectionGeneration == generation, self.phoneTerminalTokens[id] == token {
                self.phoneTerminalTokens[id] = nil
                self.updatingPhoneTerminalIDs.remove(id)
            }
        }
        do {
            let updated = try await client.setPhoneTerminal(id: id, allowed: allowed)
            applyPhoneTerminalUpdate(updated, requested: allowed, generation: generation)
        } catch {
            guard connectionGeneration == generation, !error.isCancellation else { return }
            phoneTerminalProblem = Self.phoneTerminalError(for: error)
            await lookForPhones()
        }
    }

    // MARK: - Workers, limits, races, and groups

    func workerEntry(for agentID: String) -> WorkerEntry? {
        workers?.agents.first { $0.id == agentID }
    }

    func group(id: String) -> GroupSummary? {
        planGroups.first { $0.id == id }
    }

    func loadWorkers(
        path: String? = nil,
        days: Int = 7,
        useCurrentFilter: Bool = false,
        silent: Bool = false
    ) async {
        guard let client, !isOldHelper else {
            if isOldHelper {
                workers = nil
                workersSupport = .unsupported
                workersProblem = nil
            }
            return
        }
        if silent && isLoadingWorkers { return }
        let targetPath = useCurrentFilter
            ? (hasPendingWorkersPathFilter ? pendingWorkersPathFilter : workersPathFilter)
            : path
        let generation = connectionGeneration
        workersLoadEpoch += 1
        let epoch = workersLoadEpoch
        let settingsEpoch = workerSettingsEpoch
        if !silent {
            isLoadingWorkers = true
            pendingWorkersPathFilter = targetPath
            hasPendingWorkersPathFilter = true
            workersProblem = nil
        }
        defer {
            if workersLoadEpoch == epoch && connectionGeneration == generation {
                isLoadingWorkers = false
                hasPendingWorkersPathFilter = false
                pendingWorkersPathFilter = nil
            }
        }
        do {
            let response = try await client.fetchWorkers(path: targetPath, days: days)
            guard workersLoadEpoch == epoch && connectionGeneration == generation, !Task.isCancelled else { return }
            var merged = response
            // Keep an in-flight or just-applied optimistic settings update instead of overwriting it with an older poll.
            if workerSettingsEpoch != settingsEpoch, let existing = workers {
                merged.settings = existing.settings
            }
            workers = merged
            workersSupport = .supported
            workersPathFilter = targetPath
            activeWorkersDays = days
            if !silent { workersProblem = nil }
            ensureEventsSocket()
        } catch let error as APIError where error.statusCode == 404 || error.statusCode == 405 {
            guard workersLoadEpoch == epoch && connectionGeneration == generation else { return }
            workers = nil
            workersSupport = .unsupported
            workersProblem = nil
            groupsSupported = false
            racesSupported = false
            stopEventsSocket()
        } catch {
            guard !error.isCancellation, workersLoadEpoch == epoch && connectionGeneration == generation else { return }
            if !silent {
                workersProblem = error.localizedDescription
            }
        }
    }

    func updateWorkerSwitch(handOverAuto: Bool? = nil, suggestLocalWhenLow: Bool? = nil) async {
        guard workersSupported, let client, let current = workers, !isSavingWorkerSettings else { return }
        let generation = connectionGeneration
        let previous = current.settings
        var optimistic = previous
        if let handOverAuto { optimistic.handOverAuto = handOverAuto }
        if let suggestLocalWhenLow { optimistic.suggestLocalWhenLow = suggestLocalWhenLow }
        workers?.settings = optimistic
        workerSettingsProblem = nil
        isSavingWorkerSettings = true
        workerSettingsEpoch += 1
        let update = WorkerSettingsUpdate(
            handOverAuto: handOverAuto,
            suggestLocalWhenLow: suggestLocalWhenLow
        )
        defer {
            if connectionGeneration == generation { isSavingWorkerSettings = false }
        }
        do {
            let saved = try await client.updateWorkerSettings(update)
            guard connectionGeneration == generation else { return }
            workers?.settings = saved
        } catch {
            guard connectionGeneration == generation else { return }
            workers?.settings = previous
            if !error.isCancellation {
                if let code = (error as? APIError)?.statusCode, code == 403 || code == 404 || code == 405 {
                    workerSettingsProblem = Copy.Workers.changeDefaultsOnMac
                } else {
                    workerSettingsProblem = error.localizedDescription
                }
            }
        }
    }

    func saveWorkerSettings(_ update: WorkerSettingsUpdate) async -> String? {
        guard workersSupported, let client else { return Copy.Workers.changeDefaultsOnMac }
        if let guards = update.guards, !guards.isValid {
            return Copy.Screen.labelCheckGuardLimitsAndTryAgain // words: draft
        }
        let generation = connectionGeneration
        isSavingWorkerSettings = true
        workerSettingsEpoch += 1
        defer {
            if connectionGeneration == generation { isSavingWorkerSettings = false }
        }
        do {
            let saved = try await client.updateWorkerSettings(update)
            guard connectionGeneration == generation else { return nil }
            workers?.settings = saved
            workerSettingsProblem = nil
            return nil
        } catch {
            guard !error.isCancellation else { return nil }
            if let code = (error as? APIError)?.statusCode, code == 403 || code == 404 || code == 405 {
                return Copy.Workers.changeDefaultsOnMac
            }
            return error.localizedDescription
        }
    }

    func loadWorkerRuns(
        agent: String?,
        path: String?,
        limit: Int = 50,
        offset: Int = 0
    ) async throws -> WorkerRunsResponse {
        guard workersSupported, let client else {
            throw APIError.serverError(statusCode: 404, message: "")
        }
        return try await client.fetchWorkerRuns(agent: agent, path: path, limit: limit, offset: offset)
    }

    @discardableResult
    func cleanHandOver(sessionID: String, to worker: Worker, conversation: Conversation) async -> Bool {
        guard workersSupported, let client else { return false }
        let targetName = worker.isLocal ? Copy.Summary.thisMac : AgentInfo.name(of: worker.agentID, in: agents)
        let shown = conversation.socket.work ?? session(sessionID)?.work
        do {
            if let updated = try await client.carryOutStep(
                .cleanSwitch,
                sessionID: sessionID,
                shown: shown,
                agent: worker.agentID,
                model: worker.chosenAgentModel,
                clean: true
            ) {
                conversation.socket.take(updated)
                take(updated, for: sessionID)
            }
            conversation.socket.putAwayNotice()
            clearRequestProblem()
            refresh()
            return true
        } catch APIError.refused(let reason, let updated) {
            conversation.socket.take(updated)
            take(updated, for: sessionID)
            problem = reason.isEmpty ? Copy.Row.changedMeanwhile : reason
            refresh()
            return false
        } catch {
            guard !error.isCancellation else { return false }
            let message = error.localizedDescription.trimmingCharacters(in: .whitespacesAndNewlines)
            problem = message.isEmpty ? Copy.Workers.handOverFailed(targetName) : message
            refresh()
            return false
        }
    }

    func createRace(_ request: CreateRaceRequest) async throws -> RaceComparison {
        guard workersSupported, let client else {
            throw APIError.serverError(statusCode: 404, message: "")
        }
        let generation = connectionGeneration
        let created = try await client.createRace(request)
        guard connectionGeneration == generation else { return created }
        racesSupported = true
        racesByID[created.id] = created
        ensureEventsSocket(forceRetry: true)
        eventsSocket?.seed(race: created)
        var fetched: [SessionSummary] = []
        for entry in created.entries {
            if let detail = try? await client.fetchSessionDetail(id: entry.sessionID) {
                fetched.append(detail.session)
            }
        }
        if connectionGeneration == generation, !fetched.isEmpty {
            savedCount += 1
            for session in fetched.reversed() where !deleting.contains(session.id) {
                replace(session)
            }
        }
        refresh()
        return created
    }

    func loadRace(id: String) async throws -> RaceComparison {
        guard let client else {
            throw APIError.notConfigured
        }
        do {
            let fetched = try await client.fetchRace(id: id)
            racesSupported = true
            racesByID[fetched.id] = fetched
            ensureEventsSocket(forceRetry: true)
            eventsSocket?.seed(race: fetched)
            return fetched
        } catch let error as APIError where error.statusCode == 404 || error.statusCode == 405 {
            if error.isMissingRoute || error.statusCode == 405 {
                racesSupported = false
            }
            throw error
        }
    }

    func keepRace(id: String, sessionID: String) async throws -> RaceComparison {
        guard let client else { throw APIError.notConfigured }
        let updated = try await client.keepRace(id: id, sessionID: sessionID)
        racesByID[updated.id] = updated
        eventsSocket?.seed(race: updated)
        refresh()
        return updated
    }

    func removeRaceLoser(id: String) async throws -> RaceComparison {
        guard let client else { throw APIError.notConfigured }
        let updated = try await client.removeRaceLoser(id: id, confirm: true)
        racesByID[updated.id] = updated
        eventsSocket?.seed(race: updated)
        refresh()
        return updated
    }

    func watchRace(id: String) {
        openRaceWatchers[id, default: 0] += 1
        ensureEventsSocket(forceRetry: true)
        eventsSocket?.openRaceID = id
    }

    func stopWatchingRace(id: String) {
        let next = max(0, openRaceWatchers[id, default: 0] - 1)
        if next == 0 {
            openRaceWatchers.removeValue(forKey: id)
        } else {
            openRaceWatchers[id] = next
        }
        if eventsSocket?.openRaceID == id {
            eventsSocket?.openRaceID = openRaceWatchers.keys.sorted().first
        }
    }

    func loadGroups() async {
        guard let client, !isOldHelper else { return }
        let generation = connectionGeneration
        do {
            let fetched = try await client.fetchGroups()
            guard connectionGeneration == generation, !Task.isCancelled else { return }
            groupsSupported = true
            planGroups = fetched
            ensureEventsSocket(forceRetry: true)
            eventsSocket?.seed(groups: fetched)
        } catch let error as APIError where error.statusCode == 404 || error.statusCode == 405 {
            guard connectionGeneration == generation else { return }
            groupsSupported = false
            planGroups = []
        } catch {
            // Keep existing groups across transient failures.
        }
    }

    func loadGroup(id: String) async throws -> GroupSummary {
        guard let client else { throw APIError.notConfigured }
        do {
            let fetched = try await client.fetchGroup(id: id)
            groupsSupported = true
            upsertPlanGroup(fetched)
            ensureEventsSocket(forceRetry: true)
            return fetched
        } catch let error as APIError where error.statusCode == 404 || error.statusCode == 405 {
            if error.isMissingRoute || error.statusCode == 405 {
                groupsSupported = false
            }
            throw error
        }
    }

    func proposeGroup(_ request: GroupProposeRequest) async throws -> GroupSummary {
        guard workersSupported, let client else {
            throw APIError.serverError(statusCode: 404, message: "")
        }
        let draft = try await client.proposeGroup(request)
        groupsSupported = true
        upsertPlanGroup(draft)
        return draft
    }

    func updateGroup(id: String, _ patch: GroupPatchRequest) async throws -> GroupSummary {
        guard let client else { throw APIError.notConfigured }
        let updated = try await client.updateGroup(id: id, patch)
        upsertPlanGroup(updated)
        return updated
    }

    func startGroup(id: String) async throws -> GroupSummary {
        guard let client else { throw APIError.notConfigured }
        let started = try await client.startGroup(id: id)
        upsertPlanGroup(started)
        ensureEventsSocket(forceRetry: true)
        refresh()
        return started
    }

    func landGroup(id: String) async throws -> GroupSummary {
        guard let client else { throw APIError.notConfigured }
        let updated = try await client.landGroup(id: id)
        upsertPlanGroup(updated)
        refresh()
        return updated
    }

    private func upsertPlanGroup(_ updated: GroupSummary) {
        if let idx = planGroups.firstIndex(where: { $0.id == updated.id }) {
            planGroups[idx] = planGroups[idx].merging(updated)
        } else {
            planGroups.append(updated)
        }
        eventsSocket?.seed(groups: planGroups)
    }

    static func shouldStartEventsSocket(isUnsupported: Bool, forceRetry: Bool) -> Bool {
        forceRetry || !isUnsupported
    }

    private func ensureEventsSocket(forceRetry: Bool = false) {
        guard let client, isConnected, workersSupported || groupsSupported || racesSupported else { return }
        if !Self.shouldStartEventsSocket(isUnsupported: eventsSocket?.isUnsupported == true, forceRetry: forceRetry) {
            return
        }
        if eventsSocket == nil {
            let socket = EventsSocket(client: client)
            socket.seed(groups: planGroups)
            for race in racesByID.values {
                socket.seed(race: race)
            }
            socket.openRaceID = openRaceWatchers.keys.sorted().first
            socket.onGroupUpdated = { [weak self] updated in
                guard let self else { return }
                if let idx = self.planGroups.firstIndex(where: { $0.id == updated.id }) {
                    self.planGroups[idx] = self.planGroups[idx].merging(updated)
                } else {
                    self.planGroups.append(updated)
                }
                self.refresh()
            }
            socket.onRaceUpdated = { [weak self] updated in
                guard let self else { return }
                if let existing = self.racesByID[updated.id] {
                    self.racesByID[updated.id] = existing.merging(updated)
                } else {
                    self.racesByID[updated.id] = updated
                }
            }
            eventsSocket = socket
        }
        eventsSocket?.start()
    }

    private func stopEventsSocket() {
        eventsSocket?.clearCallbacks()
        eventsSocket?.stop()
        eventsSocket = nil
    }

    // MARK: - Words and values for the views

    func session(_ id: String) -> SessionSummary? {
        if let live = sessions.first(where: { $0.id == id }) { return live }
        guard !deleting.contains(id), let cached = cachedSessions[id] else { return nil }
        return changes[id]?.applied(to: cached) ?? cached
    }

    /// Active and cached archived session IDs that remain openable across refreshes.
    var openableSessionIDs: [String] {
        let activeIDs = sessions.map(\.id)
        let activeSet = Set(activeIDs)
        let cachedIDs = cachedSessions.keys.filter { !activeSet.contains($0) && !deleting.contains($0) }.sorted()
        return activeIDs + cachedIDs
    }

    func keepsOpen(_ id: String) -> Bool {
        session(id) != nil
    }

    func sameCommands(for approvalID: String) -> [PendingWork.SameCommand] {
        sameInProject[approvalID] ?? []
    }

    func openedRequest(_ session: SessionSummary) {
        savedCount += 1
        replace(session)
    }

    func cacheSession(_ session: SessionSummary) {
        cachedSessions[session.id] = session
    }

    func loadArchivedSessions(reset: Bool = false) async {
        guard let client, supportsOrganization else { return }
        if !reset, isLoadingArchived || !archivedHasMore { return }
        if reset { archivedGeneration += 1 }
        let generation = archivedGeneration
        let offset = reset ? 0 : archivedSessions.count
        isLoadingArchived = true
        archivedError = nil
        defer {
            if archivedGeneration == generation { isLoadingArchived = false }
        }
        do {
            let response = try await client.fetchSessionsList(
                archivedOnly: true,
                limit: Self.archivedPageSize,
                offset: offset
            )
            guard !Task.isCancelled, archivedGeneration == generation else { return }
            applyArchivedPage(response, reset: reset)
        } catch {
            guard !error.isCancellation, archivedGeneration == generation else { return }
            archivedError = error.localizedDescription
        }
    }

    func applyArchivedPage(_ response: SessionsResponse, reset: Bool) {
        guard response.supportsOrganization || supportsOrganization else { return }
        if reset {
            archivedSessions = []
        }
        let onlyArchived = response.sessions.filter(\.isArchived)
        let fetchedIDs = Set(onlyArchived.map(\.id))
        if reset, !(response.hasMore ?? false) {
            cachedSessions = cachedSessions.filter { id, _ in
                fetchedIDs.contains(id) || changes[id] != nil || verifyingDropped.contains(id)
            }
        }
        var seen = Set(archivedSessions.map(\.id))
        for session in onlyArchived {
            cachedSessions[session.id] = session
            if seen.insert(session.id).inserted {
                archivedSessions.append(session)
            }
        }
        archivedHasMore = response.hasMore ?? false
        if let count = response.archivedCount {
            archivedCount = count
        }
        hasLoadedArchived = true
    }

    enum VerifiedSessionOutcome: Equatable, Sendable {
        case loaded(SessionSummary)
        case notFound
        case failed
    }

    private func verifyDroppedSession(_ id: String) {
        guard let client, verifyingDropped.insert(id).inserted else { return }
        let deleteGen = deleteGenerations[id, default: 0]
        let archivedGen = archivedGeneration
        Task { [weak self] in
            guard let self else { return }
            let outcome: VerifiedSessionOutcome
            do {
                let detail = try await client.fetchSessionDetail(id: id)
                outcome = .loaded(detail.session)
            } catch let error as APIError where error.statusCode == 404 {
                outcome = .notFound
            } catch {
                outcome = .failed
            }
            self.applyVerifiedSession(outcome, for: id, deleteGeneration: deleteGen, archivedGeneration: archivedGen)
        }
    }

    func applyVerifiedSession(
        _ outcome: VerifiedSessionOutcome,
        for id: String,
        deleteGeneration: Int,
        archivedGeneration: Int
    ) {
        verifyingDropped.remove(id)
        guard self.archivedGeneration == archivedGeneration,
              deleteGenerations[id, default: 0] == deleteGeneration,
              !deleting.contains(id) else { return }
        switch outcome {
        case let .loaded(session):
            if session.isArchived {
                cachedSessions[id] = session
                if hasLoadedArchived || !archivedSessions.isEmpty {
                    upsertArchivedSession(session)
                }
            } else {
                replace(session)
            }
        case .notFound:
            guard changes[id] == nil else { return }
            MessageDrafts.shared.put(id, "")
            cachedSessions.removeValue(forKey: id)
            archivedSessions.removeAll { $0.id == id }
        case .failed:
            break
        }
    }

    func handleSocketError(_ error: Error, for id: String) {
        guard (error as? APIError)?.statusCode == 404,
              changes[id] == nil else { return }
        MessageDrafts.shared.put(id, "")
        cachedSessions.removeValue(forKey: id)
        archivedSessions.removeAll { $0.id == id }
    }

    private func upsertArchivedSession(_ session: SessionSummary) {
        archivedSessions.removeAll { $0.id == session.id }
        archivedSessions.append(session)
        archivedSessions.sort {
            (($0.archivedAt ?? $0.updatedAt), $0.id) > (($1.archivedAt ?? $1.updatedAt), $1.id)
        }
    }

    func approval(for id: String) -> ApprovalRequest? { approvals.first { $0.sessionID == id } }

    func question(for id: String) -> UserQuestion? { questions.first { $0.sessionID == id } }

    func name(_ worker: Worker) -> String { worker.name(models: models, agents: agents) }

    func modelName(_ id: String) -> String { models.first { $0.id == id }?.displayName ?? PathWords.name(id) }

    var loadedModel: ModelInfo? {
        models.first(where: \.loaded) ?? models.first { status?.loadedModels.contains($0.id) == true }
    }

    /// The loaded conversation length reported for a model, when known.
    func loadedContext(of id: String) -> Int? {
        if let known = modelLoadedContexts[id], known > 0 { return known }
        if statusLoadedContext?.modelID == id, let known = statusLoadedContext?.length, known > 0 { return known }
        if lastLoadedContext?.modelID == id, let known = lastLoadedContext?.length, known > 0 { return known }
        return nil
    }

    /// What this app last asked to load `id` with, for helpers that don't report loaded lengths.
    func requestedContext(of id: String) -> Int? {
        lastLoadedContext?.modelID == id ? lastLoadedContext?.wished : nil
    }

    /// Live reading progress (0...1) for the loaded model's active session, if known.
    func readingProgress(for now: ModelNow?) -> Double? {
        guard let now, now.state == .loaded, now.doing == .reading else { return nil }
        if let progress = now.progress { return progress }
        guard let reading, let sessionID = now.sessionID, reading.sessionID == sessionID else { return nil }
        return reading.progress
    }

    private func takeReadingDetail(_ detail: String?, for sessionID: String) {
        if let progress = ModelNowLine.readingProgress(from: detail) {
            let next = ReadingProgress(sessionID: sessionID, progress: progress)
            if reading != next { reading = next }
        } else if reading?.sessionID == sessionID {
            reading = nil
        }
    }

    var memory: MemoryShare? { MemoryShare(status: status, models: models) }

    var modelEfforts: [String: [ReasoningEffort]] {
        modelsWork?.modelEfforts ?? [:]
    }

    var modelPlaces: [ListedPlace] {
        modelsWork?.listedPlaces ?? []
    }

    /// True only when the helper runs models with LM Studio.
    var usesLMStudio: Bool {
        modelsWork?.usesLMStudio ?? false
    }

    var modelServer: ModelServer {
        if !usesLMStudio {
            guard let status else { return .unknown }
            if !status.loadedModels.isEmpty || models.contains(where: \.loaded) { return .ready }
            if models.isEmpty {
                return modelsWork?.hasLoaded == true ? .noModels : .unknown
            }
            return .noneLoaded
        }
        return ModelServer.read(status: status, models: models, address: settings?.lmStudioURL, isInstalled: LMStudio.app != nil)
    }

    /// Who works in a new session, until someone chooses.
    var suggestedWorker: Worker? {
        Self.chooseSuggestedWorker(
            sessions: sessions,
            agents: agents,
            models: models,
            defaultModelID: settings?.defaultModel
        )
    }

    static func chooseSuggestedWorker(
        sessions: [SessionSummary],
        agents: [AgentInfo],
        models: [ModelInfo],
        defaultModelID: String? = nil
    ) -> Worker? {
        FirstStartState.suggestedWorker(
            sessions: sessions,
            agents: agents,
            models: models,
            defaultModelID: defaultModelID
        )
    }

    var readySummary: MacReadySummary {
        MacReadySummary(agents: agents, models: models)
    }

    var firstStartLayout: FirstStartState.Layout {
        FirstStartState.layout(
            hasLoaded: hasSessions && hasOverview,
            sessions: sessions,
            agents: agents,
            models: models
        )
    }

    /// True when a worker can start a session now (a ready agent or an eligible loaded/ready local
    /// model present in `models`).
    static func isWorkerStartable(
        _ worker: Worker,
        models: [ModelInfo],
        agents: [AgentInfo]? = nil,
        modelsLoaded: Bool = true
    ) -> Bool {
        guard worker.isLocal else {
            guard let agents else { return true }
            return agents.contains { $0.id == worker.agentID && $0.state == .ready }
        }
        guard FirstStartState.isEligibleModelID(worker.modelID) else { return false }
        guard let match = models.first(where: { $0.id == worker.modelID }) else {
            return worker.lender == nil && !modelsLoaded
        }
        return FirstStartState.isEligibleLocalModel(match) || (worker.lender != nil && match.state == .loading)
    }

    /// Folders to choose from: the last used first, then earlier sessions, then suggested folders.
    var folders: [String] {
        Self.mergeFolders(
            recent: preferences.recentFolders,
            sessions: sessions,
            suggested: suggestedFolders
        )
    }

    static func mergeFolders(
        recent: [String],
        sessions: [SessionSummary],
        suggested: [SuggestedFolder],
        limit: Int = FirstStartState.maxFolders
    ) -> [String] {
        guard limit > 0 else { return [] }
        var seen = Set<String>()
        let sessionRoots = sessions.sorted { $0.updatedAt > $1.updatedAt }.map { $0.copyOf ?? $0.workspacePath }
        let all = recent + sessionRoots + suggested.map(\.path)
        var result: [String] = []
        result.reserveCapacity(min(all.count, limit))
        for path in all {
            guard !path.isEmpty, !WithoutProject.covers(path), seen.insert(path).inserted else { continue }
            result.append(path)
            if result.count >= limit { break }
        }
        return result
    }

    private var localFolderPaths: [String] {
        Self.mergeFolders(recent: preferences.recentFolders, sessions: sessions, suggested: [])
    }

    var suggestedFolder: String? { folders.first }

    /// Where a new session works until somebody chooses.
    var startFolder: String { StartPage.folder(sessions) }

    /// Somebody who has never worked with Git is not asked about it.
    var knowsGit: Bool { suggestedFolders.contains(where: \.hasGit) || sessions.contains { $0.branch != nil } }

    /// Loads suggested folders for first start and `FolderChoice`, retrying briefly while the
    /// helper reports `looking: true` and clearing the flag when retries end or cancel.
    func loadSuggestedFolders(maxAttempts: Int = 5, retryDelay: Duration = .milliseconds(400)) async {
        guard let client, isConnected else { return }
        let attempts = max(1, maxAttempts)
        let fallback = localFolderPaths
        isLookingForFolders = true
        defer { isLookingForFolders = false }
        for attempt in 0..<attempts {
            guard !Task.isCancelled else { return }
            do {
                let result = try await client.loadSuggestedFolders(fallbackPaths: fallback, useQuickPaths: false)
                if result.folders != suggestedFolders { suggestedFolders = result.folders }
                hasSuggestedFolders = true
                if !result.looking { return }
            } catch {
                guard !error.isCancellation else { return }
                if suggestedFolders.isEmpty {
                    suggestedFolders = FirstStartState.fallbackFolders(from: fallback)
                }
                hasSuggestedFolders = true
                return
            }
            if attempt + 1 < attempts {
                try? await Task.sleep(for: retryDelay)
            }
        }
    }

    /// Refreshes downloads and returns the server's list when the fetch succeeds, so first-start
    /// tracking can distinguish vanished downloads from failed requests without changing `ModelsWork`.
    func fetchDownloadsForStart() async -> [ModelDownload]? {
        guard let client, isConnected else { return nil }
        await modelsWork?.refreshDownloads()
        do {
            let fresh = try await client.fetchDownloads().filter { $0.state != .cancelled }
            hasLoadedDownloads = true
            return fresh
        } catch {
            guard !error.isCancellation else { return nil }
            return nil
        }
    }

    /// Loads three tailored starter sentences for `folder`, falling back deterministically.
    func loadFolderStarters(for folder: SuggestedFolder) async -> FolderStartersResponse {
        guard let client, isConnected else {
            return FirstStartState.fallbackStarters(
                for: folder.path,
                kind: folder.kind,
                openFiles: folder.openFiles
            )
        }
        do {
            return try await client.loadFolderStarters(
                for: folder.path,
                kind: folder.kind,
                openFiles: folder.openFiles
            ).response
        } catch {
            return FirstStartState.fallbackStarters(
                for: folder.path,
                kind: folder.kind,
                openFiles: folder.openFiles
            )
        }
    }

    /// Fetches suggested models for first start, capturing 409 engine-missing responses that
    /// `ModelsWork.loadSuggested()` skips when no built-in engine is reported.
    func loadSuggestedModels() async {
        guard let client, isConnected else { return }
        if let work = modelsWork, work.supportsLocalModels {
            suggestedModelsError = nil
            await work.loadSuggested()
            return
        }
        do {
            _ = try await client.fetchSuggestedModels()
            suggestedModelsError = nil
            await modelsWork?.loadSuggested()
        } catch {
            guard !error.isCancellation else { return }
            if SuggestedModelRow.isLocalEngineUnavailable(error) {
                suggestedModelsError = error
            } else if let work = modelsWork {
                suggestedModelsError = nil
                await work.loadSuggested()
            } else {
                suggestedModelsError = error
            }
        }
    }

    /// Which sessions work on something, for the question before quitting.
    var usingVoice: Bool {
        slingshotIsOn || conversations.values.contains {
            switch $0.voice.state.phase {
            case .idle, .failed: false
            default: true
            }
        }
    }

    var busySessions: [SessionSummary] { sessions.filter { $0.isActive || $0.isWaiting } }

    var newestProjectPath: String? {
        projects.max(by: { a, b in
            switch (TimestampFormatter.parse(a.updatedAt), TimestampFormatter.parse(b.updatedAt)) {
            case let (da?, db?): return da < db
            case (nil, _?): return true
            case (_?, nil): return false
            default: return a.updatedAt < b.updatedAt
            }
        })?.path
    }

    func projectWork(for path: String) -> ProjectWork? {
        let key = WindowModel.normalizedProjectPath(path)
        if let existing = projectWorks[key] { return existing }
        guard let client else { return nil }
        let work = ProjectWork(path: key, client: client)
        projectWorks[key] = work
        return work
    }

    func projectExtras(for path: String) -> ProjectExtrasWork? {
        let key = WindowModel.normalizedProjectPath(path)
        if let existing = projectExtrasByPath[key] { return existing }
        guard let client else { return nil }
        let extras = ProjectExtrasWork(path: key, terminal: client, project: client)
        extras.onProgramsChanged = { [weak self] in
            guard let work = self?.projectWorks[key] else { return }
            Task { await work.refresh() }
        }
        projectExtrasByPath[key] = extras
        return extras
    }

    func loadProjects() async {
        guard let client, supportsProjects else { return }
        let epoch = projectsEpoch
        do {
            let result = try await client.fetchProjectList()
            guard epoch == projectsEpoch else { return }
            applyProjects(result)
        } catch {
            // Keep the last known project list across transient failures.
        }
    }

    func applyProjects(_ result: ProjectListResult) {
        if supportsProjects != result.isSupported { supportsProjects = result.isSupported }
        if result.isSupported {
            if projects != result.projects {
                projects = result.projects
                groupCache.invalidate()
                showSessions()
            }
        } else if !projects.isEmpty {
            projects = []
        }
        if !hasLoadedProjects { hasLoadedProjects = true }
    }

    static func projectsBackoffSeconds(failures: Int) -> Double {
        min(pow(2.0, Double(max(0, failures - 1))) * 5.0, 60.0)
    }

    private func scheduleProjectsRefresh(_ client: APIClient, running: HelperSupervisor.Running) {
        guard supportsProjects, projectsTask == nil else { return }
        if let projectsNextAt, ContinuousClock.now < projectsNextAt { return }
        let epoch = projectsEpoch
        projectsTask = Task { [weak self] in
            defer {
                if let self, self.projectsEpoch == epoch {
                    self.projectsTask = nil
                }
            }
            do {
                let result = try await client.fetchProjectList()
                guard let self,
                      !Task.isCancelled,
                      self.supervisor.running == running,
                      self.projectsEpoch == epoch else {
                    return
                }
                self.projectsFailureCount = 0
                let interval: Double = self.visibleWindows > 0 ? 5 : 60
                self.projectsNextAt = .now + .seconds(interval)
                self.applyProjects(result)
            } catch {
                guard let self,
                      !error.isCancellation,
                      self.supervisor.running == running,
                      self.projectsEpoch == epoch else {
                    return
                }
                self.projectsFailureCount += 1
                self.projectsNextAt = .now + .seconds(Self.projectsBackoffSeconds(failures: self.projectsFailureCount))
            }
        }
    }

    // MARK: - Open conversations

    func conversation(_ id: String) -> Conversation? {
        if let conversation = conversations[id] { return conversation }
        guard let client else { return nil }
        let conversation = Conversation(id: id, client: client, startedAt: session(id)?.startedAt)
        conversations[id] = conversation
        return conversation
    }

    /// A window shows it from now on.
    func hold(_ conversation: Conversation) {
        holders[conversation.id, default: 0] += 1
        let socket = conversation.socket
        let id = conversation.id
        // Disconnecting takes these away, so they are set again each time.
        socket.onTurnCompleted = { [weak self] _, _ in
            if self?.reading?.sessionID == id { self?.reading = nil }
            self?.refresh()
        }
        socket.onSessionUpdated = { [weak self] in self?.follow($0) }
        socket.onSessionPurged = { [weak self] in self?.receivePurge($0) }
        socket.onPendingApprovalsChanged = { [weak self] _ in self?.refresh() }
        socket.onPendingQuestionsChanged = { [weak self] _ in self?.refresh() }
        socket.onModelLoaded = { [weak self] _ in
            guard let self else { return }
            self.modelEpoch += 1
            self.lastLoadedContext = nil
            self.refresh(all: true)
        }
        socket.onDownloadUpdated = { [weak self] download in
            self?.modelsWork?.take(download)
            self?.syncModelsFromWork()
        }
        socket.onWorkUpdated = { [weak self] in self?.take($0, for: id) }
        statusDetailWatches[id] = socket.$statusDetail.sink { [weak self] detail in
            self?.takeReadingDetail(detail, for: id)
        }
        socketErrorWatches[id] = socket.$connectionError.sink { [weak self] error in
            guard let error else { return }
            self?.handleSocketError(error, for: id)
        }
        socket.start()
    }

    /// No longer. The connection goes a little later, since people switch back and forth.
    func letGo(_ conversation: Conversation) {
        holders[conversation.id, default: 1] -= 1
        showSessions()
        Task { [weak self] in
            try? await Task.sleep(for: .seconds(20))
            guard let self, self.holders[conversation.id, default: 0] <= 0,
                  self.conversations[conversation.id] === conversation else { return }
            if conversation.hasDraft {
                conversation.socket.disconnect()
            } else {
                self.drop(conversation.id)
            }
        }
    }

    private func drop(_ id: String) {
        statusDetailWatches.removeValue(forKey: id)
        socketErrorWatches.removeValue(forKey: id)
        if reading?.sessionID == id { reading = nil }
        conversations.removeValue(forKey: id)?.socket.disconnect()
        holders[id] = nil
    }

    // MARK: - Sessions

    var startMode: AgentMode {
        preferences.lastMode.starting(on: status, approved: preferences.bypassDefault)
    }

    func setStartMode(_ mode: AgentMode) async {
        guard mode != startMode else { return }
        if mode != .bypass {
            preferences.bypassDefault = nil
            preferences.lastMode = mode
            return
        }
        guard let status, let client else { return }
        do {
            let id = try await status.confirmBypassDefault(using: client, worker: suggestedWorker, folder: suggestedFolder)
            guard self.client === client, self.status?.serverID == id else { return }
            preferences.bypassDefault = id
        } catch { say(error) }
    }

    /// Starts a session and sends its first message. `nil` when it did not work, with the
    /// reason in `problem`.
    /// - Parameter isQuick: a quick question leaves the choices for the next session alone.
    /// Slingshot sends its own first message once the helper has confirmed live control.
    func startSession(
        _ new: NewSession, isQuick: Bool = false, audio: AudioPayload? = nil, readyID: String? = nil,
        sendFirst: Bool = true, liveStart: (UUID, LiveTimes)? = nil
    ) async -> String? {
        problem = nil
        guard let client, isConnected else {
            problem = Copy.Screen.labelHypergravityIsStillStartingTryAgainIn
            return nil
        }
        let folder = new.folder ?? startFolder
        let generation = connectionGeneration
        let resolvedWorker = new.worker ?? suggestedWorker
        let hasReadyWorker = hasOverview && resolvedWorker.map {
            Self.isWorkerStartable(
                $0,
                models: chooserModels,
                agents: agents,
                modelsLoaded: modelsWork?.hasLoaded ?? true
            )
        } == true
        let needsPrepare = !hasReadyWorker && (isQuick || resolvedWorker == nil || agents.contains(where: { $0.state == .checking }))
        if needsPrepare {
            await prepareStart(client, worker: new.worker)
        }
        guard !Task.isCancelled, isConnected, generation == connectionGeneration else { return nil }
        guard let worker = new.worker ?? suggestedWorker,
              Self.isWorkerStartable(
                  worker,
                  models: chooserModels,
                  agents: agents,
                  modelsLoaded: modelsWork?.hasLoaded ?? true
              ) else {
            problem = Copy.FirstStart.noWorkerToStart
            return nil
        }
        if audio != nil && !worker.acceptsAudio(agents: agents, models: models) {
            problem = Copy.Speaking.audioUnsupported
            return nil
        }
        let start = WithoutProject.start(folder, mode: new.mode, on: status)
        do {
            let options = CreateSessionRequest(
                title: nil,
                workspacePath: start.path,
                agentID: worker.agentID,
                ownCopy: new.ownCopy,
                modelID: worker.modelID,
                reasoningEffort: new.effort,
                agentMode: start.mode,
                sandboxPolicy: new.sandbox,
                contextLength: new.contextLength,
                autoApprove: new.approvesAll,
                repos: new.repositories.ids(in: folder),
                firstWords: new.text,
                fast: new.isFast && worker.fastPrice(agents: agents) != nil,
                readyID: !worker.isLocal && status?.startsAgentsEarly == true ? readyID : nil
            )
            let session: SessionSummary
            if let (ticket, times) = liveStart {
                session = try await client.startLive(LiveStart(
                    ticket: ticket, session: options, content: new.text, liveTimes: times, strict: preferences.slingshotStrict
                ))
            } else {
                session = try await client.createSession(options, bypassDefault: startMode == .bypass ? preferences.bypassDefault : nil)
            }
            if !isQuick, !WithoutProject.covers(folder) { preferences.used(folder: folder) }
            if !isQuick { preferences.lastMode = preferences.lastMode.remembered(after: start.mode, in: start.path) }
            savedCount += 1
            replace(session)
            guard sendFirst && liveStart == nil else { return session.id }
            if let conversation = conversation(session.id) {
                hold(conversation)
                conversation.draft = new.text
                conversation.pictures = new.pictures
                conversation.voice.state.attachedClip = audio
                if audio == nil || session.worker.acceptsAudio(agents: agents, models: models) {
                    await conversation.send(audio: audio)
                }
                letGo(conversation)
            }
            refresh()
            return session.id
        } catch {
            say(error)
            return nil
        }
    }

    /// Hands the Mac over to a session, with the app that the person has in front. `nil` takes it back.
    @discardableResult
    func takeOver(_ id: String, from front: String?) -> Task<Void, Never>? {
        guard let client else { return nil }
        return Task {
            do { try await client.takeOver(id, front: front) } catch { if front != nil { say(error) } }
        }
    }

    /// Shows a choice at once and saves it behind that. If the helper refuses, the old one comes
    /// back with the reason.
    func choose(_ id: String, _ change: SessionChanges) {
        if let path = change.folder, let row = session(id), row.workspacePath != path {
            let displaced = listUndo.push(sessionID: id, title: row.title, action: .folder(previous: row.workspacePath))
            applyDeleteNotices(displaced)
            scheduleUndoExpiry()
            saveOrganizationChange(id, change, undoToken: listUndo.current?.token)
            return
        }
        let number = changes[id, default: PendingChanges()].add(change)
        let deleteGen = deleteGenerations[id, default: 0]
        showSessions()
        let earlier = saving[id]
        saving[id] = Task {
            await earlier?.value
            if let client {
                do {
                    let session = try await client.updateSession(id: id, request: UpdateSessionRequest(change))
                    if self.applySessionSaveReply(session, without: number, deleteGeneration: deleteGen),
                       let mode = change.mode, mode == session.agentMode {
                        preferences.lastMode = preferences.lastMode.remembered(after: mode, in: session.workspacePath)
                    }
                } catch {
                    if self.deleteGenerations[id, default: 0] == deleteGen {
                        self.say(error)
                    }
                }
            }
            changes[id]?.remove(number)
            if changes[id]?.isEmpty == true {
                changes[id] = nil
                saving[id] = nil
            }
            showSessions()
        }
    }

    /// The folder of its own becomes a project, and the conversation stays in it.
    func makeProject(of id: String) async {
        let deletions = deleteGenerations[id, default: 0]
        await attempt { client in
            _ = self.applySessionSaveReply(try await client.makeProject(of: id), without: nil, deleteGeneration: deletions)
            self.showSessions()
            await self.loadProjects()
        }
    }

    /// The same, for whoever has to know that it is saved.
    func update(_ id: String, _ change: SessionChanges) async {
        choose(id, change)
        await saving[id]?.value
    }

    func organize(_ project: ProjectRow, _ move: ProjectMove) async {
        guard project.canOrganize, let service = client else { return }
        do {
            _ = try await service.changeProject(move.change, path: project.path)
            guard client === service else { return }
            let displaced = listUndo.push(sessionID: project.path, title: project.name, action: .project(move))
            applyDeleteNotices(displaced)
            scheduleUndoExpiry()
            await loadProjects()
        } catch {
            guard client === service else { return }
            say(error)
        }
    }

    func setPinned(_ id: String, _ pinned: Bool, now: Date = Date()) {
        guard supportsOrganization, let current = session(id) else { return }
        let displaced = listUndo.push(
            sessionID: id,
            title: current.title,
            action: .pin(previous: current.pinned),
            now: now
        )
        applyDeleteNotices(displaced)
        scheduleUndoExpiry()
        saveOrganizationChange(id, SessionChanges(pinned: pinned), undoToken: listUndo.current?.token)
    }

    func setLater(_ id: String, _ later: String, now: Date = Date()) {
        guard supportsOrganization, let current = session(id), !current.isArchived else { return }
        let displaced = listUndo.push(
            sessionID: id,
            title: current.title,
            action: .later(previous: current.laterUntil, isOff: later == "off"),
            now: now
        )
        applyDeleteNotices(displaced)
        scheduleUndoExpiry()
        saveOrganizationChange(id, SessionChanges(later: later), undoToken: listUndo.current?.token)
    }

    func setArchived(_ id: String, _ archived: Bool, now: Date = Date()) {
        guard supportsOrganization, let current = session(id) else { return }
        if archived, !ListRowActions.canArchive(current) { return }
        let displaced = listUndo.push(
            sessionID: id,
            title: current.title,
            action: .archive(previous: current.isArchived),
            now: now
        )
        applyDeleteNotices(displaced)
        scheduleUndoExpiry()
        saveOrganizationChange(id, SessionChanges(archived: archived), undoToken: listUndo.current?.token)
    }

    private func saveOrganizationChange(_ id: String, _ change: SessionChanges, undoToken: Int?) {
        let number = changes[id, default: PendingChanges()].add(change)
        let deleteGen = deleteGenerations[id, default: 0]
        showSessions()
        let earlier = saving[id]
        saving[id] = Task {
            await earlier?.value
            if let client {
                do {
                    let session = try await client.updateSession(id: id, request: UpdateSessionRequest(change))
                    _ = self.applySessionSaveReply(session, without: number, deleteGeneration: deleteGen)
                } catch {
                    if self.deleteGenerations[id, default: 0] == deleteGen {
                        self.say(error)
                        if let undoToken, self.listUndo.current?.token == undoToken, !self.listUndo.isUndoing {
                            self.undoExpiryTask?.cancel()
                            self.undoExpiryTask = nil
                            _ = self.listUndo.dismiss()
                        }
                    }
                }
            } else if let undoToken, self.listUndo.current?.token == undoToken, !self.listUndo.isUndoing {
                self.undoExpiryTask?.cancel()
                self.undoExpiryTask = nil
                _ = self.listUndo.dismiss()
            }
            changes[id]?.remove(number)
            if changes[id]?.isEmpty == true {
                changes[id] = nil
                saving[id] = nil
            }
            showSessions()
        }
    }

    @discardableResult
    func applySessionSaveReply(_ session: SessionSummary, without number: Int?, deleteGeneration: Int) -> Bool {
        if let number { changes[session.id]?.remove(number) }
        guard deleteGenerations[session.id, default: 0] == deleteGeneration else {
            if changes[session.id]?.isEmpty == true {
                changes[session.id] = nil
                saving[session.id] = nil
            }
            return false
        }
        savedCount += 1
        clearRequestProblem()
        replace(session, without: number)
        return true
    }

    func delete(_ id: String) async {
        let snapshot = session(id)
        deleting.insert(id)
        showSessions()
        await saving[id]?.value
        let latestSnapshot = cachedSessions[id] ?? confirmed.first(where: { $0.id == id }) ?? snapshot
        var answer: DeleteSessionResponse?
        await attempt { client in
            answer = try await client.deleteSession(id: id, undo: self.supportsOrganization)
        }
        if let answer {
            applyDeleteResponse(answer, for: id, snapshot: latestSnapshot)
        }
        deleting.remove(id)
        showSessions()
        if hasSessions { onNotificationSnapshot(confirmed, rawApprovals, questions, false) }
    }

    func applyDeleteResponse(_ answer: DeleteSessionResponse, for id: String, snapshot: SessionSummary?, now: Date = Date()) {
        guard answer.deleted else {
            if let kept = answer.kept { showDeleteKept(kept) }
            if let note = answer.note { news = note }
            return
        }
        MessageDrafts.shared.put(id, "")
        savedCount += 1
        deleteGenerations[id, default: 0] += 1
        let wasArchived = (cachedSessions[id]?.isArchived == true || snapshot?.isArchived == true)
            && !confirmed.contains(where: { $0.id == id })
        confirmed.removeAll { $0.id == id }
        cachedSessions.removeValue(forKey: id)
        archivedSessions.removeAll { $0.id == id }
        verifyingDropped.remove(id)
        if wasArchived, let count = archivedCount { archivedCount = max(0, count - 1) }
        drop(id)
        showSessions()
        if let rawUntil = answer.undoUntil, let deadline = TimestampFormatter.parse(rawUntil) {
            let displaced = listUndo.push(
                sessionID: id,
                title: snapshot?.title ?? Copy.Summary.thisSession,
                action: .delete(kept: answer.kept, note: answer.note),
                now: now,
                serverDeadline: deadline
            )
            applyDeleteNotices(displaced)
            scheduleUndoExpiry()
        } else {
            if let kept = answer.kept { showDeleteKept(kept) }
            if let note = answer.note { news = note }
        }
    }

    private func receivePurge(_ notice: SessionPurged) {
        // Older helpers only send this to conversations. Newer ones also tell the list.
        guard lastPurge != notice else { return }
        lastPurge = notice
        applySessionPurged(sessionID: notice.sessionID, kept: notice.kept, note: notice.note)
    }

    /// Merges late `kept`/`note` fields from a helper `session_purged` event into the active undo entry,
    /// or displays them immediately when the undo window is no longer holding that session.
    func applySessionPurged(sessionID: String, kept: String?, note: String?) {
        launchStore.forget(sessionID)
        if launchList?.rows.contains(where: { $0.id == sessionID }) == true { launchList = nil }
        listUndo.updateDeleteNotice(sessionID: sessionID, kept: kept, note: note)
        let isHeld = listUndo.current?.sessionID == sessionID || undoingSessionIDs[sessionID, default: 0] > 0
        if !isHeld && session(sessionID) == nil {
            if let kept { showDeleteKept(kept) }
            if let note { news = note }
        }
    }

    @discardableResult
    func triggerUndo(at now: Date = Date()) -> Bool {
        guard let entry = beginUndo(at: now) else { return false }
        Task { await performUndo(entry) }
        return true
    }

    func undoLastListAction(at now: Date = Date()) async {
        guard let entry = beginUndo(at: now) else { return }
        await performUndo(entry)
    }

    private func beginUndo(at now: Date) -> ListUndo.Entry? {
        guard let entry = listUndo.beginUndo(at: now) else { return nil }
        undoExpiryTask?.cancel()
        undoExpiryTask = nil
        undoingSessionIDs[entry.sessionID, default: 0] += 1
        return entry
    }

    func dismissListUndo() {
        undoExpiryTask?.cancel()
        undoExpiryTask = nil
        if let notice = listUndo.dismiss() {
            applyDeleteNotices([notice])
        }
    }

    func expireListUndo(at now: Date = Date()) {
        if let notice = listUndo.expire(at: now) {
            applyDeleteNotices([notice])
        }
    }

    private func performUndo(_ entry: ListUndo.Entry) async {
        defer {
            let remaining = undoingSessionIDs[entry.sessionID, default: 1] - 1
            undoingSessionIDs[entry.sessionID] = remaining > 0 ? remaining : nil
        }
        let change: SessionChanges?
        switch entry.action {
        case let .project(move):
            guard let service = client else {
                handleUndoFailure(entry.token, error: APIError.notConfigured)
                return
            }
            do {
                _ = try await service.changeProject(move.inverse.change, path: entry.sessionID)
                guard client === service else { return }
                listUndo.finishUndo(entry.token)
                await loadProjects()
            } catch {
                guard client === service else { return }
                handleUndoFailure(entry.token, error: error)
            }
            return
        case let .folder(previous):
            change = SessionChanges(folder: previous)
        case let .pin(previous):
            change = SessionChanges(pinned: previous)
        case let .later(previous, _):
            change = SessionChanges(later: previous ?? "off")
        case let .archive(previous):
            change = SessionChanges(archived: previous)
        case .delete:
            change = nil
        }
        guard let client else {
            handleUndoFailure(entry.token, error: APIError.networkError(Copy.List.couldNotUndo))
            return
        }
        if let change {
            let number = changes[entry.sessionID, default: PendingChanges()].add(change)
            let deleteGen = deleteGenerations[entry.sessionID, default: 0]
            showSessions()
            let earlier = saving[entry.sessionID]
            let task = Task { [weak self] in
                await earlier?.value
                guard let self else { return }
                do {
                    let updated = try await client.updateSession(id: entry.sessionID, request: UpdateSessionRequest(change))
                    _ = self.applySessionSaveReply(updated, without: number, deleteGeneration: deleteGen)
                    self.listUndo.finishUndo(entry.token)
                } catch {
                    if self.deleteGenerations[entry.sessionID, default: 0] == deleteGen {
                        self.handleUndoFailure(entry.token, error: error)
                    } else {
                        self.listUndo.finishUndo(entry.token)
                    }
                }
                self.changes[entry.sessionID]?.remove(number)
                if self.changes[entry.sessionID]?.isEmpty == true {
                    self.changes[entry.sessionID] = nil
                    self.saving[entry.sessionID] = nil
                }
                self.showSessions()
            }
            saving[entry.sessionID] = task
            await task.value
        } else {
            do {
                let restored = try await client.undoDeleteSession(id: entry.sessionID)
                savedCount += 1
                clearRequestProblem()
                if restored.isArchived {
                    let isNewToCache = cachedSessions[restored.id] == nil
                    cachedSessions[restored.id] = restored
                    if hasLoadedArchived || !archivedSessions.isEmpty {
                        upsertArchivedSession(restored)
                    }
                    if isNewToCache, let count = archivedCount { archivedCount = count + 1 }
                } else {
                    replace(restored)
                }
                listUndo.finishUndo(entry.token)
                if hasSessions { onNotificationSnapshot(confirmed, rawApprovals, questions, false) }
                refresh()
            } catch {
                handleUndoFailure(entry.token, error: error)
            }
        }
    }

    private func handleUndoFailure(_ token: Int, error: Error) {
        let displaced = listUndo.failUndo(token)
        if let displaced {
            applyDeleteNotices([displaced])
            return
        }
        if !error.isCancellation {
            if case let APIError.serverError(_, message)? = error as? APIError, !message.isEmpty {
                problem = message
            } else {
                problem = Copy.List.couldNotUndo
            }
        }
        if listUndo.isActive {
            scheduleUndoExpiry()
        } else {
            expireListUndo()
        }
    }

    private func applyDeleteNotices(_ outcomes: [ListUndo.Outcome]) {
        for outcome in outcomes {
            if let kept = outcome.kept { showDeleteKept(kept) }
            if let note = outcome.note { news = note }
        }
    }

    private func showDeleteKept(_ kept: String) {
        deleteKeptNotice = kept
        problem = kept
    }

    func clearRequestProblem() {
        if deleteKeptNotice == nil {
            problem = nil
        }
    }

    private func scheduleUndoExpiry() {
        undoExpiryTask?.cancel()
        guard let entry = listUndo.current else { return }
        let delay = max(0, entry.expiresAt.timeIntervalSinceNow)
        undoExpiryTask = Task { [weak self] in
            try? await Task.sleep(for: .seconds(delay))
            guard !Task.isCancelled else { return }
            self?.expireListUndo()
        }
    }

    /// - Parameter number: the choice that is part of it now.
    private func replace(_ session: SessionSummary, without number: Int? = nil) {
        if let number { changes[session.id]?.remove(number) }
        if session.isArchived {
            let wasInConfirmed = confirmed.contains { $0.id == session.id }
            confirmed.removeAll { $0.id == session.id }
            let wasInCache = cachedSessions[session.id]?.isArchived == true
            cachedSessions[session.id] = session
            if hasLoadedArchived || !archivedSessions.isEmpty {
                upsertArchivedSession(session)
            }
            if wasInConfirmed && !wasInCache, let count = archivedCount {
                archivedCount = count + 1
            }
        } else {
            let wasArchived = cachedSessions.removeValue(forKey: session.id)?.isArchived == true
            archivedSessions.removeAll { $0.id == session.id }
            if let index = confirmed.firstIndex(where: { $0.id == session.id }) {
                confirmed[index] = session
            } else {
                confirmed.insert(session, at: 0)
            }
            if wasArchived, let count = archivedCount {
                archivedCount = max(0, count - 1)
            }
        }
        showSessions()
    }

    /// Builds the `Work` snapshot sent to `POST /api/sessions/{id}/do` so `asks` always matches `approvalID`.
    static func batchApprovalShownWork(current: Work?, approvalID: String) -> Work {
        if var work = current {
            if work.reason != .approval || work.asks?.id != approvalID {
                work.why = Work.Reason.approval.rawValue
                work.asks = Work.Asked(kind: "approval", id: approvalID)
            }
            return work
        }
        return Work(
            state: .needsYou,
            why: Work.Reason.approval.rawValue,
            line: "",
            next: nil,
            asks: Work.Asked(kind: "approval", id: approvalID),
            changes: nil,
            checks: nil,
            clash: nil,
            main: nil,
            request: nil,
            limit: nil,
            landing: nil
        )
    }

    /// Decides through the open conversation if there is one, so it shows the outcome at once.
    @discardableResult
    func decide(_ approval: ApprovalRequest, _ decision: ApprovalDecision, alsoAsks: [String] = []) async -> Bool {
        guard deciding.insert(approval.id).inserted else { return false }
        let extras: [String]
        if decision == .approve, !approval.isHook {
            var seen = Set([approval.id])
            extras = Array(alsoAsks.filter { !deciding.contains($0) && seen.insert($0).inserted }.prefix(ListRowActions.maxBatchApprovals))
        } else {
            extras = []
        }
        let claimedExtras = !isOldHelper ? extras : []
        deciding.formUnion(claimedExtras)
        defer {
            deciding.remove(approval.id)
            deciding.subtract(claimedExtras)
        }
        if !extras.isEmpty, !isOldHelper {
            guard let client else { return false }
            do {
                let shown = Self.batchApprovalShownWork(
                    current: conversations[approval.sessionID]?.socket.work ?? session(approval.sessionID)?.work,
                    approvalID: approval.id
                )
                if let work = try await client.carryOut(
                    .allow,
                    sessionID: approval.sessionID,
                    shown: shown,
                    alsoAsks: extras
                ) {
                    conversations[approval.sessionID]?.socket.take(work)
                    take(work, for: approval.sessionID)
                }
                clearRequestProblem()
            } catch let error as APIError where error.statusCode == 404 || error.statusCode == 405 {
                do {
                    try await client.submitDecision(decision, for: approval)
                    clearRequestProblem()
                } catch {
                    say(error)
                    refresh()
                    return false
                }
            } catch APIError.refused(let reason, let work) {
                conversations[approval.sessionID]?.socket.take(work)
                take(work, for: approval.sessionID)
                problem = reason.isEmpty ? Copy.Row.changedMeanwhile : reason
                refresh()
                return false
            } catch {
                say(error)
                refresh()
                return false
            }
        } else if !approval.isHook, let conversation = conversations[approval.sessionID], conversation.socket.connectionState.isConnected {
            guard await conversation.socket.sendApproval(approvalID: approval.id, decision: decision) else {
                refresh()
                return false
            }
        } else {
            do {
                guard let client else { return false }
                try await client.submitDecision(decision, for: approval)
                clearRequestProblem()
            } catch {
                say(error)
                refresh()
                return false
            }
        }
        removeResolvedApproval(approval.id, in: approval.sessionID, decision: decision)
        refresh()
        return true
    }

    enum ApprovalOutcome: Equatable, Sendable {
        case sent, conflict, failed
    }

    /// Submits a notification banner decision without writing 409 conflict messages to UI errors.
    func decideFromNotification(_ approval: ApprovalRequest, _ decision: ApprovalDecision) async -> ApprovalOutcome {
        guard deciding.insert(approval.id).inserted else { return .failed }
        defer { deciding.remove(approval.id) }
        guard let client else { return .failed }
        do {
            try await client.submitDecision(decision, for: approval)
            removeResolvedApproval(approval.id, in: approval.sessionID, decision: decision)
            refresh()
            return .sent
        } catch let error as APIError where error.statusCode == 409 {
            if !approval.isHook {
                removeResolvedApproval(approval.id, in: approval.sessionID, decision: decision)
            }
            refresh()
            return .conflict
        } catch {
            say(error)
            refresh()
            return .failed
        }
    }

    func removeResolvedApproval(_ approvalID: String, in sessionID: String, decision: ApprovalDecision = .approve) {
        rawApprovals.removeAll { $0.id == approvalID }
        approvals.removeAll { $0.id == approvalID }
        removeSameCommandReferences(to: approvalID)
        if let socket = conversations[sessionID]?.socket {
            socket.pendingApprovals.removeAll { $0.id == approvalID }
            let newStatus: ToolCallStatus = (decision == .reject) ? .rejected : .running
            var didUpdateTool = false
            var messages = socket.messages
            for msgIdx in messages.indices {
                for callIdx in messages[msgIdx].toolCalls.indices {
                    if messages[msgIdx].toolCalls[callIdx].approvalID == approvalID,
                       messages[msgIdx].toolCalls[callIdx].status != newStatus {
                        messages[msgIdx].toolCalls[callIdx].status = newStatus
                        didUpdateTool = true
                    }
                }
            }
            if didUpdateTool { socket.messages = messages }
        }
        if hasSessions { onNotificationSnapshot(confirmed, rawApprovals, questions, false) }
    }

    private func removeSameCommandReferences(to approvalID: String) {
        var updated: [String: [PendingWork.SameCommand]] = [:]
        for (key, siblings) in sameInProject where key != approvalID {
            let remaining = siblings.filter { $0.id != approvalID }
            if !remaining.isEmpty { updated[key] = remaining }
        }
        if sameInProject != updated { sameInProject = updated }
    }

    // MARK: - Models

    @ObservationIgnored private var isLoadingHere = false
    @ObservationIgnored private var hasCancelledLoading = false
    @ObservationIgnored private var loadToken: UUID?

    func load(_ model: String, contextLength: Int, reloading: Bool = false) async {
        guard let client, loading == nil else { return }
        let token = UUID()
        loadToken = token
        problem = nil
        isLoadingHere = true
        hasCancelledLoading = false
        loading = ModelLoading(modelID: model, progress: 0)
        refresh()
        do {
            let modelInfo = models.first { $0.id == model }
            if reloading, ContextChooserModel.shouldUnloadBeforeReload(
                chosen: contextLength,
                loaded: loadedContext(of: model),
                most: modelInfo?.contextMax
            ) {
                _ = try await client.unloadModels()
                modelEpoch += 1
                lastLoadedContext = nil
                modelLoadedContexts = [:]
                statusLoadedContext = nil
            }
            let answer = try await client.loadModel(modelID: model, contextLength: contextLength)
            if loadToken == token {
                let actual = answer.contextLength.flatMap { $0 > 0 ? $0 : nil }
                modelEpoch += 1
                lastLoadedContext = LoadedContext(modelID: model, length: actual, wished: contextLength)
                statusLoadedContext = nil
                modelLoadedContexts = actual.map { [model: $0] } ?? [:]
            }
        } catch {
            // Stopping it is an answer, not a mistake.
            if !hasCancelledLoading { say(error) }
        }
        if loadToken == token {
            loadToken = nil
            isLoadingHere = false
            loading = nil
            refresh(all: true)
        }
    }

    func cancelLoading() async {
        let token = loadToken
        hasCancelledLoading = true
        if let work = modelsWork, let id = loading?.modelID ?? work.loadingModelID ?? work.now?.modelID {
            let stopped = await work.cancelLoad(for: id)
            if stopped {
                if loadToken == token {
                    loadToken = nil
                    isLoadingHere = false
                    loading = nil
                }
                modelEpoch += 1
                syncModelsFromWork()
                refresh(all: true)
            } else {
                hasCancelledLoading = false
                syncModelsFromWork()
            }
            return
        }
        await attempt { try await $0.cancelLoading() }
    }

    func unloadModels() async {
        if let work = modelsWork,
           let loadedID = work.now?.modelID ?? work.rows.first(where: { $0.state == .loaded })?.id {
            await performModelOffer(.unload(modelID: loadedID))
            return
        }
        await attempt {
            _ = try await $0.unloadModels()
            self.modelEpoch += 1
            self.lastLoadedContext = nil
            self.modelLoadedContexts = [:]
            self.statusLoadedContext = nil
            self.reading = nil
            self.modelsWork?.clearNow()
        }
        await modelsWork?.refresh()
        syncModelsFromWork()
        refresh(all: true)
    }

    func refreshModels(again: Bool = false) async {
        guard let work = modelsWork else {
            refresh(all: true)
            return
        }
        await work.refresh(again: again)
        syncModelsFromWork()
        refresh(all: true)
    }

    func performModelOffer(_ offer: ModelsWork.Offer) async {
        guard let work = modelsWork else { return }
        switch offer {
        case let .load(modelID, contextLength):
            guard loading == nil, !work.isAnyModelLoading else { return }
            let token = UUID()
            loadToken = token
            problem = nil
            isLoadingHere = true
            hasCancelledLoading = false
            loading = ModelLoading(modelID: modelID, progress: 0)
            refresh()
            await work.do(offer)
            let isCurrent = loadToken == token
            if isCurrent {
                loadToken = nil
                isLoadingHere = false
                loading = nil
                modelEpoch += 1
                let actual = work.currentLoadedContext(for: modelID)
                if work.rows.contains(where: { $0.id == modelID && $0.state == .loaded }) {
                    lastLoadedContext = LoadedContext(modelID: modelID, length: actual, wished: contextLength)
                    statusLoadedContext = nil
                    modelLoadedContexts = actual.map { [modelID: $0] } ?? [:]
                }
            }
            syncModelsFromWork()
            if isCurrent { refresh(all: true) }

        case let .cancelLoad(modelID):
            let token = loadToken
            hasCancelledLoading = true
            let stopped = await work.cancelLoad(for: modelID)
            if stopped {
                if loadToken == token {
                    loadToken = nil
                    isLoadingHere = false
                    loading = nil
                }
                modelEpoch += 1
                syncModelsFromWork()
                refresh(all: true)
            } else {
                hasCancelledLoading = false
                syncModelsFromWork()
            }

        case .unload:
            await work.do(offer)
            modelEpoch += 1
            lastLoadedContext = nil
            modelLoadedContexts = [:]
            statusLoadedContext = nil
            reading = nil
            syncModelsFromWork()
            refresh(all: true)

        default:
            await work.do(offer)
            syncModelsFromWork()
        }
    }

    func confirmTrashModel() async {
        guard let work = modelsWork else { return }
        await work.confirmTrash()
        modelEpoch += 1
        syncModelsFromWork()
        refresh(all: true)
    }

    func revealModel(_ model: ModelInfo) async {
        if let work = modelsWork, work.supportsLocalModels {
            await work.reveal(model.id)
        } else if let folder = model.folder, !folder.isEmpty {
            Outside.showInFinder(folder)
        }
    }

    func openGetModel() {
        modelsWork?.openOffers()
    }

    func retryModelOffersIfNeeded() {
        modelsWork?.retryOffersIfNeeded()
    }

    @discardableResult
    func downloadModel(repo: String, variant: String?) async -> ModelDownload? {
        guard let work = modelsWork else { return nil }
        let started = await work.download(repo: repo, variant: variant)
        syncModelsFromWork()
        return started
    }

    func syncModelsFromWork() {
        guard let work = modelsWork, work.hasLoaded else { return }
        let rows = work.rows
        if rows != models { models = rows }
    }

    func loadModelSettings() async {
        guard let work = modelsWork else { return }
        if !work.hasLoaded {
            await work.refresh(again: false)
            syncModelsFromWork()
            await work.loadSettings()
        } else {
            async let settingsLoad: Void = work.loadSettings()
            await work.refresh(again: false)
            syncModelsFromWork()
            await settingsLoad
        }
    }

    func changeModelSettings(_ change: ModelSettingsChange) async {
        guard let work = modelsWork else { return }
        await work.changeSettings(change)
        syncModelsFromWork()
        if change.runWith != nil {
            modelEpoch += 1
            lastLoadedContext = nil
            modelLoadedContexts = [:]
            statusLoadedContext = nil
            reading = nil
            refresh(all: true)
        } else if change.useHelperModels != nil || change.defaultContextLength != nil {
            refresh(all: true)
        }
    }

    /// Opts in or out of helper models, and starts fetching the helper if turning on for a model whose helper is missing.
    func setHelperModels(enabled: Bool, for modelID: String) async {
        guard let work = modelsWork else { return }
        await changeModelSettings(ModelSettingsChange(useHelperModels: enabled))
        guard enabled, work.settings?.useHelperModels == true else { return }
        if let row = work.rows.first(where: { $0.id == modelID }), row.helper?.state == .missing {
            await performModelOffer(.getHelper(modelID: modelID))
        }
    }

    func addModelPlace(_ path: String) async {
        guard let work = modelsWork else { return }
        await work.addPlace(path)
        syncModelsFromWork()
    }

    func forgetModelPlace(_ path: String) async {
        guard let work = modelsWork else { return }
        await work.forgetPlace(path)
        syncModelsFromWork()
    }

    /// Saves a new LM Studio address and returns the helper's refusal line if it fails.
    func changeLMStudioURL(_ url: String) async -> String? {
        guard let client else { return nil }
        do {
            settings = try await client.changeHelperSettings(HelperSettingsChange(lmStudioURL: url))
            refresh(all: true)
            if let work = modelsWork {
                Task { [weak self] in
                    await work.refresh(again: false)
                    self?.syncModelsFromWork()
                }
            }
            return nil
        } catch {
            guard !error.isCancellation else { return nil }
            if case let APIError.serverError(_, message)? = error as? APIError, !message.isEmpty {
                return message
            }
            return error.localizedDescription
        }
    }

    /// Asks the helper to start LM Studio's server, or opens the app when that is not enough.
    func startLMStudio() async {
        guard LMStudio.app != nil else {
            LMStudio.open()
            return
        }
        isStartingLMStudio = true
        defer { isStartingLMStudio = false }
        var answer: LMStudioStart?
        if let client, !isOldHelper { answer = try? await client.startLMStudio() }
        switch answer {
        case .running, .started: break
        case .remote, .missing, .failed, nil: LMStudio.open()
        }
        refresh(all: true)
    }

    // MARK: - Settings and pairing

    func change(_ change: HelperSettingsChange) async {
        await attempt { self.settings = try await $0.changeHelperSettings(change) }
        refresh(all: true)
    }

    /// A new code for one phone.
    func pairingCode() async -> PairingCode? { try? await client?.makePairingCode() }

    func forgetPairingCodes() async { try? await client?.forgetPairingCodes() }

    /// Every paired phone has to be paired again afterwards.
    func endAllPairings() async -> Bool {
        guard let client else { return false }
        do {
            try await client.endAllPairings()
            screens.retain([])
            MessageDrafts.shared.erase()
        } catch {
            say(error)
            return false
        }
        phones = []
        updatingPhoneTerminalIDs = []
        phoneTerminalTokens = [:]
        phoneMutationSeqByID = [:]
        phoneTerminalProblem = nil
        connectionGeneration += 1
        connected = nil
        isConnected = false
        refresh()
        return true
    }

    // MARK: - Problems

    private func attempt(_ work: (APIClient) async throws -> Void) async {
        guard let client else { return }
        do {
            try await work(client)
            clearRequestProblem()
        } catch {
            say(error)
        }
    }

    func say(_ error: Error) {
        guard !error.isCancellation, (error as? APIError)?.statusCode != 507 else { return }
        deleteKeptNotice = nil
        if case let APIError.serverError(_, message)? = error as? APIError, !message.isEmpty {
            problem = message
        } else {
            problem = error.localizedDescription
        }
    }
}

extension UpdateSessionRequest {
    init(_ change: SessionChanges) {
        self.init(
            title: change.title, agentID: change.worker?.agentID, modelID: change.worker?.modelID,
            fast: change.fast, reasoningEffort: change.effort, agentMode: change.mode,
            sandboxPolicy: change.sandbox, contextLength: change.context, autoApprove: change.approvesEverything,
            workspacePath: change.folder,
            pinned: change.pinned,
            later: change.later,
            archived: change.archived
        )
    }
}

/// The choices for a session that is not there yet.
struct NewSession: Equatable {
    var text = ""
    var pictures: [String] = []
    /// `nil` for the suggested one.
    var folder: String?
    var worker: Worker? {
        // Another one starts at the usual speed, since the faster one costs more.
        didSet { if worker != oldValue { isFast = false } }
    }
    /// The faster service of the plan, which not every model has.
    var isFast = false
    var ownCopy = false
    var repositories = SessionRepositories()
    var mode: AgentMode = .auto
    var effort: ReasoningEffort = .medium
    var sandbox: SandboxPolicy = .workspace
    var contextLength = 0
    var approvesAll = false

    var isReady: Bool { !pictures.isEmpty || !text.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty }
}

private extension APIClient {
    func addAgentAccount(_ body: AddAccountRequest) async throws -> AgentInfo {
        try await send(method: "POST", path: "/api/agents/accounts", body: body, timeout: 20)
    }

    func removeAgentAccount(id: String) async throws -> DeleteAgentResponse {
        try await send(method: "DELETE", path: "/api/agents/accounts/\(AgentManagementSupport.pathSegment(id))", timeout: 20)
    }

    func addCustomACP(_ body: AddACPRequest) async throws -> AgentInfo {
        try await send(method: "POST", path: "/api/agents/acp", body: body, timeout: 50)
    }

    func removeCustomACP(id: String) async throws -> DeleteAgentResponse {
        try await send(method: "DELETE", path: "/api/agents/acp/\(AgentManagementSupport.pathSegment(id))", timeout: 20)
    }

    func addCustomEndpoint(_ body: AddEndpointRequest) async throws -> AgentInfo {
        try await send(method: "POST", path: "/api/agents/endpoints", body: body, timeout: 20)
    }

    func updateCustomEndpoint(id: String, _ body: UpdateEndpointRequest) async throws -> AgentInfo {
        try await send(method: "PATCH", path: "/api/agents/endpoints/\(AgentManagementSupport.pathSegment(id))", body: body, timeout: 20)
    }

    func removeCustomEndpoint(id: String) async throws -> DeleteAgentResponse {
        try await send(method: "DELETE", path: "/api/agents/endpoints/\(AgentManagementSupport.pathSegment(id))", timeout: 20)
    }

    func testCustomEndpoint(id: String) async throws -> EndpointTestResponse {
        try await send(method: "POST", path: "/api/agents/endpoints/\(AgentManagementSupport.pathSegment(id))/test", timeout: 30)
    }

    func fetchExternalMCP() async throws -> ExternalMCPState {
        try await send(method: "GET", path: "/api/agents/mcp", timeout: 10)
    }

    func setExternalMCP(enabled: Bool) async throws -> ExternalMCPState {
        try await send(method: "PATCH", path: "/api/agents/mcp", body: ExternalMCPUpdateRequest(enabled: enabled), timeout: 15)
    }

    func rotateExternalMCPToken() async throws -> ExternalMCPState? {
        let reply: ExternalMCPRotateResponse = try await send(method: "POST", path: "/api/agents/mcp/rotate", timeout: 15)
        return reply.state
    }
}
