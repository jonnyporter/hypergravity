import Foundation
import Combine
import Network
import Observation
#if os(iOS)
import UIKit
import Accessibility
import UserNotifications
import WidgetKit
#endif

enum PairingLimitError: LocalizedError, Sendable {
    case limitReached(Int)

    var errorDescription: String? {
        switch self {
        case let .limitReached(max):
            return Copy.Pairing.computerLimitReached(max)
        }
    }
}

@MainActor
final class AppState: ObservableObject {
    static let maxPairedComputers = ConnectionConfigStore.maxPairedComputers

    @Published var connectionConfig: ConnectionConfig?
    /// All paired computers stored on this phone (up to `maxPairedComputers`).
    @Published private(set) var pairedComputers: [ConnectionConfig] = []
    @Published var serverStatus: ServerStatus?
    @Published var models: [ModelInfo] = []
    @Published private(set) var modelPlaces: [ListedPlace] = []
    @Published private(set) var modelEngines: [String: EngineStatus] = [:]
    @Published private(set) var modelEfforts: [String: [ReasoningEffort]] = [:]
    @Published private(set) var modelRunWith: ModelSettings.RunWith?
    @Published private(set) var hasLoadedModels = false
    @Published private(set) var isLookingForModels = false
    @Published private(set) var modelsWork: ModelsWork? {
        didSet { modelsWork?.setInBackground(wasInBackground) }
    }
    private let progressReaders = ProgressReaders()
    @Published private var loadedContexts = LoadedContextTracker()
    /// Agents reported by the Mac, whether they can work or not.
    @Published private(set) var agents: [AgentInfo] = []
    /// True when `/api/agents` returned 404 on an older helper.
    @Published private(set) var agentsUnsupported = false
    /// What is left of the plans, for whoever chooses an agent. `nil` until somebody asked, and with an older helper.
    @Published private(set) var workers: WorkersResponse?
    /// Cached computers from `GET /api/places` (read-only on iPhone and kept while offline).
    @Published private(set) var places: [PlaceInfo] = []
    @Published private(set) var placesSupport: PlacesFeatureSupport = .unknown
    @Published private(set) var isLoadingPlaces = false
    @Published private(set) var placesProblem: String?
    /// Calling device details from `GET /api/devices/me` (never `GET /api/devices`).
    @Published private(set) var deviceIdentity: DeviceIdentity?
    @Published private(set) var deviceIdentityUnsupported = false
    @Published private(set) var isLoadingDeviceIdentity = false
    @Published private(set) var deviceIdentityProblem: String?
    /// Active guest share metadata from `GET /api/guests` (never contains link secrets).
    @Published private(set) var guestLinks: [GuestLink] = []
    @Published private(set) var guestsSupport: PlacesFeatureSupport = .unknown
    @Published private(set) var isLoadingGuests = false
    @Published private(set) var guestsProblem: String?
    @Published var sessions: [SessionSummary] = [] {
        didSet { groupCache.changed(from: oldValue, to: sessions) }
    }
    private let groupCache = SessionGroups.Cache()
    var sessionGroups: SessionGroups {
        groupCache.groups(order: listOrder) { SessionGroups(sessions, order: listOrder, projects: projects) }
    }
    private let launchStore = LaunchListStore()
    @Published private(set) var launchList: LaunchList?
    @Published private(set) var hasLoadedSessions = false
    @Published private(set) var listOrder: ListOrder
    /// Archived session count reported by the helper; `nil` on older helpers without organization support.
    @Published private(set) var archivedCount: Int?
    var supportsOrganization: Bool { archivedCount != nil }
    @Published private(set) var archivedSessions: [SessionSummary] = []
    @Published private(set) var archivedHasMore = false
    @Published private(set) var isLoadingArchived = false
    @Published private(set) var hasLoadedArchived = false
    @Published var archivedError: String?
    /// Cached archived sessions so open conversations and search hits survive list refreshes.
    @Published private(set) var cachedSessions: [String: SessionSummary] = [:]
    @Published private(set) var listUndo = ListUndo()
    @Published private(set) var projects: [ProjectRow] = [] { didSet { groupCache.invalidate() } }
    @Published private(set) var supportsProjects = true
    @Published private(set) var rulesSupport = RulesPhoneEntry.SupportState()
    var rulesOverview: RulesOverviewResponse? { rulesSupport.overview }
    var supportsRules: Bool { rulesSupport.isSupported }
    var hasCheckedRules: Bool { rulesSupport.hasChecked }

    /// Availability of `/api/terminals` discovered for this paired Mac helper.
    @Published private(set) var terminalSupport: TerminalRouteSupport = .unknown
    /// Cached redacted past conversations and host/tracker status (read-only on iPhone).
    @Published private(set) var importsSupport = MovingInPhoneEntry.ImportsSupportState()
    var importsSnapshot: ImportsSnapshot? { importsSupport.snapshot }
    var supportsImports: Bool { importsSupport.isSupported }
    @Published private(set) var trackersSupport = MovingInPhoneEntry.TrackersSupportState()
    var trackersSnapshot: HostsSnapshot? { trackersSupport.snapshot }
    var supportsTrackers: Bool { trackersSupport.isSupported }
    @Published private(set) var isConnected: Bool = false {
        didSet { if isConnected, !oldValue { Task { await MacVoices.shared.look() } } }
    }
    @Published private(set) var isRefreshing: Bool = false
    @Published private(set) var isSwitchingModel: Bool = false
    /// What the sessions that wait are waiting for, by session.
    @Published private(set) var needs: [String: SessionNeed] = [:]
    @Published private(set) var externalRequests: [ExternalAgentRequest] = []
    /// Maps an approval ID to matching pending sandboxed commands in the same project.
    @Published private(set) var sameInProject: [String: [PendingWork.SameCommand]] = [:]
    @Published private(set) var submittingApprovalIDs: Set<String> = []
    /// The model on its way into memory, until its screen is closed.
    @Published private(set) var load: ModelLoad?
    /// When the Mac last answered.
    // Shown when a connection fails. A successful poll need not redraw every screen.
    private(set) var lastHeardAt: Date?
    private var savedHeardAt: Date?
    /// Why the Mac can't be reached. Kept apart from `lastError`, which is for things that
    /// went wrong while the connection itself was fine.
    @Published private(set) var connectionIssue: ConnectionIssue?
    /// Advances when the network changes or the app returns to the foreground, so open
    /// sockets know to reconnect at once instead of sitting out their backoff.
    @Published private(set) var networkGeneration: Int = 0
    @Published var lastError: String?
    /// Something to know about what was asked for last that is no problem.
    @Published var news: String?
    @Published var deepLinkBanner: String?
    /// The Mac this phone was paired with before version 3, until it is paired anew. The connection
    /// at home was not encrypted then, so the code has to be scanned once.
    @Published private(set) var macBefore: MacBefore?
    /// It is there, and still runs a version from then. It has to be updated before its code is good.
    @Published private(set) var isMacBeforeOld = false
    @Published private(set) var pairingGeneration: Int = 0
    @Published private(set) var notificationChoice: NotificationChoice
    @Published private(set) var notificationPermission: NotificationPermissionState = .unknown
    @Published private(set) var pushStatus: PushRegistrationResponse?
    @Published private(set) var pushUnsupported = false
    @Published private(set) var pushError: String?
    @Published private(set) var isSyncingPush = false
    @Published private(set) var phoneLocalSessions: [PhoneLocalSession] = []
    @Published private(set) var phoneLocalEndpoints: [PhoneLocalEndpoint] = []
    @Published private(set) var phoneLocalKeyPresence: [String: Bool] = [:]
    @Published private(set) var phoneLocalAutoCopy = false
    @Published private(set) var phoneLocalDailyUsage = 0
    @Published private(set) var phoneLocalIsCopying = false
    @Published private(set) var phoneLocalImportUnsupported = false
    @Published private(set) var phoneLocalLastCopyError: String?
    @Published private(set) var phoneLocalLoadError: String?
    @Published private(set) var phoneLocalAppleAvailability: AppleModelAvailability = AppleModelRunner().availability()
    @Published private(set) var hasLoadedPhoneLocal = false

    let phoneLocalStore = PhoneLocalStore()
    let phoneEndpointKeychain: any PhoneEndpointKeyStoring = PhoneEndpointKeychain.shared
    @Published private(set) var glanceUnsupported = false
    @Published private(set) var widgetsUnsupported = false
    @Published private(set) var agentWidgets: [AgentWidget] = []
    /// Buffered rule detail route requested by `OpenHypergravityReviewIntent` until `RootView` opens it.
    @Published var pendingRuleDetailID: String?

    #if os(iOS)
    let liveActivity = LiveActivityController()
    #endif

    @Published private(set) var apiClient: APIClient? {
        didSet { MacVoices.shared.connect(apiClient) }
    }
    /// Where documents go before their message, once the helper takes them.
    var takesDocuments: APIClient? { serverStatus?.takesFiles == true ? apiClient : nil }
    private var projectWorks: [String: ProjectWork] = [:]
    private var projectActionsModels: [String: ProjectActionsSpaceModel] = [:]
    private var shouldResetProjectCapabilities = false
    private var rulesGeneration: UInt64 = 0
    private var importsGeneration: UInt64 = 0
    private var trackersGeneration: UInt64 = 0
    private var refreshTask: Task<Void, Never>?
    private var refreshID = 0
    private var deepLinkTask: Task<Void, Never>?
    private let pathMonitor = NWPathMonitor()
    private var network: NetworkSnapshot?
    private var wasInBackground = false
    private var isAppActive = false
    private var missedAnswers = 0
    private var loadTask: Task<Void, Never>?
    private var isStoppingLoad = false
    private var workLoadToken: UUID?
    private var modelLoadWatchTask: Task<Void, Never>?
    private var modelLoadWatchID: UUID?
    private var modelSettingsTask: Task<Void, Never>?
    private var modelSettingsGeneration: UInt64 = 0
    private var modelSettingsUnsupported = false
    private(set) var agentsGeneration: UInt64 = 0
    private var placesGeneration: UInt64 = 0
    private var deviceIdentityGeneration: UInt64 = 0
    private var guestsGeneration: UInt64 = 0
    private var modelsWorkObservationID: UInt64 = 0
    private let pushPrefs: NotificationPreferenceStore
    private var apnsToken: String?
    private var registeredAPNSToken: String?
    private var liveActivityToken: String?
    private var liveActivityStartToken: String?
    private var lastLiveState: LiveState?
    private var notificationChoiceTask: Task<Void, Never>?
    private var notificationChoiceGeneration: UInt64 = 0
    private var liveActivitySyncTask: Task<Void, Never>?
    private var pushSyncTask: Task<Void, Never>?
    private var needsReconcileDelivered = false
    private var presenceLoopTask: Task<Void, Never>?
    private var presenceTask: Task<Void, Never>?
    private var phoneLocalCopyTask: Task<Void, Never>?
    private var phoneLocalCopyID: UInt64 = 0
    private var presenceSequencer = PhonePresenceSequencer()
    private var activeSessionID: String?
    private var lastSupportsPinLater = false
    private var glanceRefreshTask: Task<Void, Never>?
    private let defaults: UserDefaults
    private var confirmedSessions: [SessionSummary] = []
    private var pendingOrgChanges: [String: PendingChanges] = [:]
    private var orgSaving: [String: Task<Void, Never>] = [:]
    @Published private(set) var deleting: Set<String> = []
    private var deleteGenerations: [String: Int] = [:]
    private var undoingSessionIDs: [String: Int] = [:]
    private var undoExpiryTask: Task<Void, Never>?
    private var deleteKeptNotice: String?
    private var savedCount = 0
    private var archivedGeneration = 0

    static let archivedPageSize = 50
    private static let presenceHeartbeatSeconds: TimeInterval = PhonePresenceSequencer.heartbeatInterval

    private enum Key {
        static let lastHeard = "connection.lastHeard"
        static let pairedAt = "connection.pairedAt"
        static let listOrder = "sessions.listOrder"

        static func lastHeard(for key: String) -> String { "connection.lastHeard.\(key)" }
        static func pairedAt(for key: String) -> String { "connection.pairedAt.\(key)" }
    }

    init(defaults: UserDefaults = .standard) {
        self.defaults = defaults
        self.lastMode = AgentMode.lastChoice(in: defaults)
        self.bypassDefault = defaults.string(forKey: "BypassDefault")
        self.listOrder = defaults.string(forKey: Key.listOrder).flatMap(ListOrder.init) ?? .state
        #if os(iOS)
        let store = NotificationPreferenceStore(
            defaults: UserDefaults(suiteName: PushKeyStore.appGroup) ?? defaults
        )
        #else
        let store = NotificationPreferenceStore(defaults: defaults)
        #endif
        self.pushPrefs = store
        self.notificationChoice = store.choice
        let stored = ConnectionConfigStore.loadState()
        let configured = stored.computers.filter(\.isConfigured)
        if let saved = stored.active, saved.isConfigured {
            let client = APIClient(config: saved)
            let work = ModelsWork(client, device: .phone)
            self.pairedComputers = configured
            self.connectionConfig = saved
            #if os(iOS)
            syncPushKeyStore()
            try? WidgetConnectionStore.save(saved.widgetCredentials)
            PhoneFiles.setActiveComputer(key: saved.computerKey)
            #endif
            MessageDrafts.shared.switchComputer(
                to: saved.computerKey,
                allowLegacyMigration: configured.count <= 1
            )
            self.lastHeardAt = defaults.object(forKey: Key.lastHeard(for: saved.computerKey)) as? Date
                ?? defaults.object(forKey: Key.lastHeard) as? Date
            launchList = launchStore.read(serverID: saved.serverID)
            self.apiClient = client
            self.modelsWork = work
            observeModelsWork(work)
        } else if let legacy = stored.active {
            #if os(iOS)
            try? PushKeyStore.clear()
            try? WidgetConnectionStore.clear()
            GlanceSnapshotCoordinator.clear()
            SpotlightIndex.clear()
            #endif
            self.lastHeardAt = defaults.object(forKey: Key.lastHeard) as? Date
            self.macBefore = MacBefore(name: legacy.macName, address: legacy.normalizedLANURL, token: legacy.token)
        } else {
            #if os(iOS)
            try? WidgetConnectionStore.clear()
            #endif
            self.lastHeardAt = defaults.object(forKey: Key.lastHeard) as? Date
        }
        #if os(iOS)
        liveActivity.onPushToken = { [weak self] token in
            self?.didReceiveLiveActivityToken(token)
        }
        liveActivity.onPushToStartToken = { [weak self] token in
            self?.didReceiveLiveActivityStartToken(token)
        }
        if isPaired {
            liveActivity.start()
        }
        #endif
        pathMonitor.pathUpdateHandler = { [weak self] path in
            let snapshot = NetworkSnapshot(path)
            Task { @MainActor [weak self] in
                self?.networkDidChange(to: snapshot)
            }
        }
        pathMonitor.start(queue: DispatchQueue(label: "net.oovra.hypergravity.path"))
        Task { [weak self] in
            await self?.reloadPhoneLocal()
        }
        MacVoices.shared.isReachable = { [weak self] in self?.isConnected == true }
        MacVoices.shared.connect(apiClient)
    }

    deinit {
        pathMonitor.cancel()
    }

    // MARK: - Connectivity

    /// For as long as somebody looks at the first screen. Once it has heard this phone, the Mac can
    /// show its code by itself.
    func callMacBefore() async {
        while let mac = macBefore, !Task.isCancelled {
            if let version = await mac.call() { isMacBeforeOld = version == .before }
            try? await Task.sleep(for: .seconds(4))
        }
    }

    private func networkDidChange(to snapshot: NetworkSnapshot) {
        let previous = network
        network = snapshot
        // The first report describes the network the app launched on; nothing has changed yet.
        guard !wasInBackground, let previous, previous != snapshot else { return }
        reconnect()
    }

    func sceneDidEnterBackground() {
        #if os(iOS)
        let task = UIApplication.shared.beginBackgroundTask()
        Task {
            await MessageDrafts.shared.finish()
            if task != .invalid { UIApplication.shared.endBackgroundTask(task) }
        }
        #endif
        wasInBackground = true
        progressReaders.paused = true
        modelsWork?.setInBackground(true)
        isAppActive = false
        presenceLoopTask?.cancel()
        presenceLoopTask = nil
        reportBackgroundInactivePresence()
    }

    func sceneDidBecomeActive() {
        isAppActive = true
        #if os(iOS)
        if let config = connectionConfig, config.isConfigured {
            syncPushKeyStore()
            let creds = config.widgetCredentials
            if WidgetConnectionStore.load() != creds {
                try? WidgetConnectionStore.save(creds)
            }
        } else {
            try? WidgetConnectionStore.clear()
        }
        #endif
        needsReconcileDelivered = true
        phoneLocalAppleAvailability = AppleModelRunner().availability()
        Task { await refreshNotificationPermission() }
        Task { await loadPhoneLocalIfNeeded() }
        startPresenceLoop()
        if wasInBackground {
            wasInBackground = false
            progressReaders.paused = false
            modelsWork?.setInBackground(false)
            reconnect()
        } else {
            reportPresence(active: true, sessionID: activeSessionID, force: true)
        }
    }

    /// Re-verifies the Mac's identity before anything else, because the network underneath
    /// may not be the one it was last verified on.
    private func reconnect() {
        guard let client = apiClient else { return }
        modelSettingsUnsupported = false
        agentsGeneration &+= 1
        agentsUnsupported = false
        placesGeneration &+= 1
        placesSupport = .unknown
        placesProblem = nil
        deviceIdentityGeneration &+= 1
        deviceIdentityUnsupported = false
        deviceIdentityProblem = nil
        guestsGeneration &+= 1
        guestsSupport = .unknown
        guestsProblem = nil
        supportsProjects = true
        shouldResetProjectCapabilities = true
        rulesSupport.markDisconnectedForReconnect()
        rulesGeneration &+= 1
        terminalSupport = .unknown
        importsSupport.markDisconnectedForReconnect()
        importsGeneration &+= 1
        trackersSupport.markDisconnectedForReconnect()
        trackersGeneration &+= 1
        pushUnsupported = false
        glanceUnsupported = false
        widgetsUnsupported = false
        phoneLocalImportUnsupported = false
        phoneLocalLastCopyError = nil
        presenceTask?.cancel()
        presenceTask = nil
        presenceSequencer.reset()
        needsReconcileDelivered = true
        let expectedGeneration = pairingGeneration
        Task {
            await client.invalidateVerifiedRoutes()
            networkGeneration += 1
            await refreshAll()
            guard pairingGeneration == expectedGeneration, apiClient === client else { return }
            if isAppActive {
                reportPresence(active: true, sessionID: activeSessionID, force: true)
            }
            await syncPushRegistration(fullSnapshot: true)
        }
    }

    private func connectionSucceeded() {
        let now = Date()
        // Written to disk once a minute at most, since the home screen asks every few seconds.
        if savedHeardAt.map({ now.timeIntervalSince($0) > 60 }) ?? true {
            savedHeardAt = now
            defaults.set(now, forKey: Key.lastHeard)
            if let key = connectionConfig?.computerKey {
                defaults.set(now, forKey: Key.lastHeard(for: key))
            }
        }
        lastHeardAt = now
        missedAnswers = 0
        let didReconnect = !isConnected
        if didReconnect { isConnected = true }
        if connectionIssue != nil { connectionIssue = nil }
        if didReconnect {
            Task { [weak self] in
                await self?.maybeAutoCopyPhoneLocal()
            }
        }
    }

    /// When this pairing was made. Not known for one from an older version of the app.
    var pairedAt: Date? { pairedAt(for: connectionConfig) }

    func pairedAt(for config: ConnectionConfig?) -> Date? {
        guard let config else { return nil }
        if let specific = defaults.object(forKey: Key.pairedAt(for: config.computerKey)) as? Date {
            return specific
        }
        if config.matchesComputer(connectionConfig ?? config) {
            return defaults.object(forKey: Key.pairedAt) as? Date
        }
        return nil
    }

    var canPairMoreComputers: Bool {
        pairedComputers.count < Self.maxPairedComputers
    }

    var activeComputerOS: String? {
        connectionConfig?.hostOS ?? serverStatus?.os
    }

    /// False when the active paired computer reports Windows or Linux, so Mac-only features stay hidden.
    var activeComputerIsMac: Bool {
        if let os = activeComputerOS?.lowercased() {
            return os == "darwin"
        }
        let plain = (connectionConfig?.macName ?? "").lowercased().filter(\.isLetter)
        return ["macbook", "macmini", "macstudio", "macpro", "imac"].contains { plain.contains($0) }
    }

    /// Display name for the active paired computer.
    var activeComputerTitle: String {
        guard let config = connectionConfig else { return Copy.Screen.labelYourMac }
        let name = config.displayName
        if name != Copy.Screen.labelYourMac {
            return name
        }
        return Copy.List.yourMac(MacWords.kind(config.macName, os: activeComputerOS))
    }

    private func requestFailed(_ error: Error) {
        guard !error.isCancellation else { return }
        if let issue = ConnectionIssue(error: error, network: network, config: connectionConfig) {
            isConnected = false
            connectionIssue = issue
        } else {
            lastError = error.localizedDescription
        }
    }

    /// Wording for an error shown next to the action that caused it. `nil` when there is
    /// nothing to say because the work was simply cancelled.
    func message(for error: Error) -> String? {
        guard !error.isCancellation, (error as? APIError)?.statusCode != 507 else { return nil }
        if let issue = ConnectionIssue(error: error, network: network, config: connectionConfig) {
            return "\(issue.title). \(issue.message)"
        }
        return error.localizedDescription
    }

    var isPaired: Bool {
        connectionConfig?.isConfigured == true
    }

    /// True only when the helper runs models with LM Studio.
    var usesLMStudio: Bool {
        ModelListNotice.usesLMStudio(
            engines: modelEngines,
            runWith: modelRunWith,
            hasLoadedModels: hasLoadedModels
        )
    }

    var preferredDefaultModelID: String? {
        let eligible = (modelsWork?.rows ?? models).filter(FirstStartState.isEligibleLocalModel)
        if let loaded = serverStatus?.loadedModels.first,
           eligible.contains(where: { $0.id == loaded }) {
            return loaded
        }
        if let loadedModel = eligible.first(where: { $0.state == .loaded }) {
            return loadedModel.id
        }
        if let standardMuse = eligible.first(where: { $0.isMuseGlimmer && !$0.isAbliterated }) {
            return standardMuse.id
        }
        return eligible.first?.id
    }

    /// On the Mac, together with those that are still downloading.
    var localModels: [ModelInfo] { modelsWork?.rows ?? models }
    var chooserModels: [ModelInfo] { localModels + places.borrowedModels }

    var loadedModelDisplayName: String? {
        if let loaded = localModels.first(where: { $0.state == .loaded || $0.loaded }) {
            return loaded.displayName
        }
        if let loadedID = serverStatus?.loadedModels.first {
            return loadedID
        }
        return nil
    }

    func name(_ worker: Worker) -> String {
        if !worker.isOnThisMac, let place = place(id: worker.placeID) {
            if worker.isLocal {
                let modelName = place.models.first(where: { $0.id == worker.modelID })?.name ?? PathWords.name(worker.modelID)
                return Copy.Places.remoteModelLabel(model: modelName, place: place.name)
            }
            return worker.name(models: modelsWork?.rows ?? models, agents: agents + place.agents, placeName: place.name)
        }
        return worker.name(models: chooserModels, agents: agents)
    }

    var remotePlaces: [PlaceInfo] {
        PlacesScreenState.remotePlaces(from: places)
    }

    @Published private(set) var lastMode: AgentMode {
        didSet { defaults.set(lastMode.rawValue, forKey: "LastMode") }
    }

    @Published private var bypassDefault: String? {
        didSet { defaults.set(bypassDefault, forKey: "BypassDefault") }
    }
    @Published private(set) var startModeProblem: String?

    var startMode: AgentMode {
        offersBypass ? lastMode.starting(on: serverStatus, approved: bypassDefault) : lastMode
    }

    func setStartMode(_ mode: AgentMode) async {
        guard mode != startMode else { return }
        startModeProblem = nil
        if mode != .bypass {
            bypassDefault = nil
            lastMode = mode
            return
        }
        guard offersBypass, let status = serverStatus, let client = apiClient else { return }
        let generation = pairingGeneration
        do {
            let id = try await status.confirmBypassDefault(using: client, worker: suggestedWorker, folder: nil)
            guard generation == pairingGeneration, apiClient === client, offersBypass,
                  serverStatus?.serverID == id else { return }
            bypassDefault = id
        } catch { startModeProblem = message(for: error) }
    }

    var offersBypass: Bool {
        serverStatus?.bypassModes == true && deviceRights == .all
    }

    var deviceRights: DeviceRights {
        PlacesScreenState.effectiveRights(deviceIdentity)
    }

    func place(id: String?) -> PlaceInfo? {
        guard let id, !id.isEmpty else { return nil }
        return places.first { $0.id == id }
    }

    /// Who works in a new session, until someone chooses.
    var suggestedWorker: Worker? {
        FirstStartState.suggestedWorker(
            sessions: sessions,
            agents: agents,
            models: modelsWork?.rows ?? models,
            defaultModelID: preferredDefaultModelID
        )
    }

    /// Stores a live agents list while preserving whether an older helper returned 404.
    func takeAgents(_ found: [AgentInfo], unsupported: Bool = false) {
        if agentsUnsupported != unsupported { agentsUnsupported = unsupported }
        if agents != found { agents = found }
    }

    func agent(id: String) -> AgentInfo? {
        agents.first { $0.id == id }
    }

    /// Asks what is left of the plans. What was known stays when the Mac gives no answer.
    func refreshWorkers() async {
        guard let client = apiClient else { return }
        let expectedGeneration = pairingGeneration
        guard let found = try? await client.fetchWorkers(days: 7),
              pairingGeneration == expectedGeneration, apiClient === client else { return }
        take(workers: found)
    }

    func take(workers found: WorkersResponse) {
        if workers != found { workers = found }
    }

    /// Asks until the Mac has looked at all of them, which takes a few seconds the first time.
    func lookForAgents(again: Bool = false) async {
        guard let client = apiClient else { return }
        let expectedGeneration = pairingGeneration
        for attempt in 0..<8 {
            let requestGeneration = agentsGeneration
            guard let result = try? await client.fetchAgentsExact(again: again && attempt == 0),
                  !Task.isCancelled, pairingGeneration == expectedGeneration, apiClient === client else { return }
            guard requestGeneration == agentsGeneration else { return }
            switch result {
            case let .loaded(found):
                takeAgents(found, unsupported: false)
                guard found.contains(where: { $0.state == .checking }) else { return }
            case .unsupported:
                takeAgents([], unsupported: true)
                return
            }
            try? await Task.sleep(for: .seconds(1.5))
        }
    }

    /// For as long as a list of them can be seen, so that it shows at once when someone has signed in.
    /// `andLimits` where it also says what is left of their plans, which goes on changing.
    func watchAgents(andLimits: Bool = false) async {
        let expectedGeneration = pairingGeneration
        while !Task.isCancelled, pairingGeneration == expectedGeneration {
            if let client = apiClient {
                let requestGeneration = agentsGeneration
                if let result = try? await client.fetchAgentsExact(inView: true),
                   pairingGeneration == expectedGeneration, apiClient === client {
                    guard requestGeneration == agentsGeneration else {
                        try? await Task.sleep(for: .seconds(2))
                        continue
                    }
                    switch result {
                    case let .loaded(found):
                        takeAgents(found, unsupported: false)
                        guard andLimits || found.contains(where: \.isAboutToChange) else { return }
                        await AgentInfo.pause { agents }
                        continue
                    case .unsupported:
                        takeAgents([], unsupported: true)
                        return
                    }
                }
            }
            try? await Task.sleep(for: .seconds(2))
        }
    }

    /// Says what went wrong, if something did.
    func signIn(to agent: String) async -> String? { await change { try await $0.signIn(agent: agent) } }

    func stopSigningIn(to agent: String) async -> String? { await change { try await $0.stopSigningIn(agent: agent) } }

    private func change(_ call: (APIClient) async throws -> AgentInfo) async -> String? {
        guard let client = apiClient else { return nil }
        let expectedGeneration = pairingGeneration
        do {
            let changed = try await call(client)
            guard pairingGeneration == expectedGeneration, apiClient === client else { return nil }
            agentsGeneration &+= 1
            if let index = agents.firstIndex(where: { $0.id == changed.id }) {
                agents[index] = changed
            } else {
                agents.append(changed)
            }
            return nil
        } catch {
            guard pairingGeneration == expectedGeneration, apiClient === client else { return nil }
            return message(for: error)
        }
    }

    func displayName(for modelID: String) -> String {
        if let found = (modelsWork?.rows ?? models).first(where: { $0.id == modelID }) {
            return found.displayName
        }
        return modelID
    }

    /// The loaded conversation length reported for a model, when known.
    func loadedContext(of id: String) -> Int? {
        loadedContexts.loadedContext(of: id, status: serverStatus, models: models)
    }

    /// What this app last asked to load `id` with, for helpers that don't report loaded lengths.
    func requestedContext(of id: String) -> Int? {
        loadedContexts.requestedContext(of: id)
    }

    /// Clears cached load assumptions when a session loads a model over its own socket.
    func noteExternalModelLoad() {
        loadedContexts.noteExternalModelLoad()
    }

    // MARK: - Pairing & Deep Links

    func handleIncomingURL(_ url: URL) {
        let scheme = url.scheme?.lowercased()
        guard scheme == "hypergravity" else {
            return
        }
        guard let parsed = ConnectionConfig.parsePairingURI(url.absoluteString) else {
            lastError = ConnectionConfig.isFromOldMac(url.absoluteString)
                ? Copy.Screen.labelUpdateHypergravityOnYourMacThenScan  // words: draft
                : Copy.Screen.labelThisIsnTAPairingLinkCopy
            return
        }

        startDeepLinkPairing(with: parsed)
    }

    @MainActor
    private final class Departure {
        var decision: Sure.Decision?

        func load(_ question: Sure, on client: APIClient) async throws -> Sure {
            do {
                let reviewed = try await client.reviewDeparture(question)
                decision = reviewed
                return reviewed.facts
            } catch {
                guard !error.isCancellation else { throw error }
                var local = question
                local.warning = Copy.Sure.localOnly
                return local
            }
        }
    }

    private func reviewPairing(with next: ConnectionConfig?, removing target: ConnectionConfig? = nil) async throws -> Sure.Decision? {
        let isUnpairing = next == nil
        let existing = next.flatMap { candidate in pairedComputers.first { $0.matchesComputer(candidate) } }
        let replacing = existing != nil && next != nil
            && (existing?.token != next?.token || existing?.serverID != next?.serverID)
        let addingAnother = !isUnpairing && existing == nil && !pairedComputers.isEmpty
        let subject = isUnpairing ? (target ?? connectionConfig) : existing
        let title = isUnpairing ? Copy.Sure.forget : Copy.Sure.pairTitle
        let action = isUnpairing ? Copy.Screen.labelUnpair2 : Copy.Screen.labelPair
        let host = next?.preferredBaseURL.flatMap { URL(string: $0)?.host }
        var facts: [String] = []
        if isUnpairing {
            if let name = subject?.displayName, !name.isEmpty { facts.append(name) }
            facts.append(Copy.Screen.labelThisDeviceForgetsYourMacAndIts)
        } else if replacing {
            facts.append(contentsOf: [subject?.displayName, next?.displayName, host].compactMap { $0 }.filter { !$0.isEmpty })
            facts.append(Copy.Sure.replaceMac)
        } else {
            facts.append(contentsOf: [next?.displayName, host].compactMap { $0 }.filter { !$0.isEmpty })
            if addingAnother { facts.append(Copy.Sure.addComputer) }
        }
        let undo = isUnpairing || replacing ? Copy.Sure.pairAgain : Copy.Sure.pairUndo
        let question = Sure(title: title, action: action, facts: facts, undo: undo,
                            reversible: false, destructive: replacing || isUnpairing)
        let departure = Departure()
        let prompt: SurePrompt
        let needsDeparture = (isUnpairing || replacing) && subject?.keys != nil && subject?.token != next?.token
        if needsDeparture, let subject {
            if let apiClient, connectionConfig?.matchesComputer(subject) == true {
                prompt = SurePrompt(question) { try await departure.load(question, on: apiClient) }
            } else {
                let transient = APIClient(config: subject)
                prompt = SurePrompt(question) {
                    defer { Task { await transient.disconnect() } }
                    return try await departure.load(question, on: transient)
                }
            }
        } else {
            prompt = SurePrompt(question)
        }
        guard let present = SurePrompt.presenter, try await present(prompt) != nil else { throw CancellationError() }
        try Task.checkCancellation()
        return departure.decision
    }

    func requestUnpair(_ target: ConnectionConfig? = nil) async {
        let computer = target ?? connectionConfig
        guard let computer else { return }
        let before = pairingGeneration
        do {
            let departure = try await reviewPairing(with: nil, removing: computer)
            guard pairingGeneration == before else { return }
            if pairedComputers.count <= 1 {
                Sure.$approval.withValue(departure) { disconnectAndUnpair() }
            } else {
                Sure.$approval.withValue(departure) { disconnectAndUnpair(computer) }
            }
        } catch {
            requestFailed(error)
        }
    }

    /// Mirrors all paired computers' push keys into the shared Keychain Access Group so the
    /// notification extension can decrypt pushes from any paired computer, not only the active one.
    private func syncPushKeyStore() {
        #if os(iOS)
        let entries = pairedComputers.compactMap { cfg -> PushKeyEntry? in
            guard cfg.keys != nil else { return nil }
            return PushKeyEntry(computerKey: cfg.computerKey, serverID: cfg.serverID, token: cfg.token)
        }
        if entries.isEmpty {
            try? PushKeyStore.clear()
        } else {
            try? PushKeyStore.saveAll(entries, activeToken: connectionConfig?.token)
        }
        #endif
    }

    /// Switches active computer if a tapped notification originated from another paired computer.
    func switchComputerForNotification(serverID: String?, computerKey: String?) {
        let target = pairedComputers.first { cfg in
            if let computerKey, !computerKey.isEmpty, cfg.computerKey == computerKey { return true }
            if let serverID, !serverID.isEmpty, cfg.serverID == serverID { return true }
            return false
        }
        if let target, connectionConfig?.matchesComputer(target) != true {
            switchComputer(to: target)
        }
    }

    /// Switches the active computer on this iPhone without affecting any other paired computer's keys, drafts, or waiting messages.
    func switchComputer(to target: ConnectionConfig) {
        guard let matched = pairedComputers.first(where: { $0.matchesComputer(target) }) else { return }
        guard connectionConfig?.matchesComputer(matched) != true else { return }

        try? ConnectionConfigStore.saveAll(pairedComputers, activeKey: matched.computerKey)
        self.connectionConfig = matched
        #if os(iOS)
        syncPushKeyStore()
        try? WidgetConnectionStore.save(matched.widgetCredentials)
        GlanceSnapshotCoordinator.clear()
        SpotlightIndex.clear()
        WidgetCenter.shared.reloadAllTimelines()
        liveActivity.stop()
        Task { await liveActivity.end() }
        Task { try? await UNUserNotificationCenter.current().setBadgeCount(0) }
        UNUserNotificationCenter.current().removeAllDeliveredNotifications()
        PhoneFiles.reset()
        PhoneFiles.setActiveComputer(key: matched.computerKey)
        #endif

        refreshTask?.cancel()
        refreshTask = nil
        deepLinkTask?.cancel()
        deepLinkTask = nil
        pairingGeneration += 1

        let previousClient = self.apiClient
        let client = APIClient(config: matched)
        let work = ModelsWork(client, device: .phone)
        self.apiClient = client
        self.modelsWork = work
        observeModelsWork(work)
        self.macBefore = nil
        MessageDrafts.shared.switchComputer(
            to: matched.computerKey,
            allowLegacyMigration: pairedComputers.count <= 1
        )
        self.launchList = launchStore.read(serverID: matched.serverID)
        self.lastHeardAt = defaults.object(forKey: Key.lastHeard(for: matched.computerKey)) as? Date
        self.savedHeardAt = nil
        self.isConnected = false
        self.connectionIssue = nil
        self.lastError = nil
        self.deepLinkBanner = nil
        resetActiveComputerSessionState()
        #if os(iOS)
        liveActivity.start()
        #endif

        if let previousClient, previousClient !== client {
            Task { await previousClient.disconnect() }
        }

        let expectedGeneration = pairingGeneration
        Task { [weak self] in
            guard let self else { return }
            await self.refreshAll()
            guard self.pairingGeneration == expectedGeneration, self.apiClient === client else { return }
            await self.refreshNotificationPermission()
            guard self.pairingGeneration == expectedGeneration, self.apiClient === client else { return }
            await self.syncPushRegistration(fullSnapshot: true)
            guard self.pairingGeneration == expectedGeneration, self.apiClient === client else { return }
            if self.isAppActive {
                self.reportPresence(active: true, sessionID: self.activeSessionID, force: true)
            }
        }
    }

    private func startDeepLinkPairing(with config: ConnectionConfig) {
        deepLinkTask?.cancel()
        deepLinkTask = Task { [weak self] in
            guard let self else { return }
            do {
                try await self.pair(with: config, incomingLink: true)
                guard !Task.isCancelled else { return }
                self.deepLinkBanner = Copy.Screen.labelPairedWith("\(self.connectionConfig?.displayName ?? config.displayName)")
            } catch {
                self.lastError = self.pairingMessage(for: error, with: config) ?? self.lastError
            }
        }
    }

    /// Pairing errors concern the computer being tried, not another computer that is already paired.
    func pairingMessage(for error: Error, with config: ConnectionConfig) -> String? {
        guard !error.isCancellation else { return nil }
        if let limitError = error as? PairingLimitError {
            return limitError.localizedDescription
        }
        guard let apiError = error as? APIError else { return error.localizedDescription }
        switch apiError {
        case .networkError:
            return Copy.Pairing.noAnswer(
                isOnline: network?.isOnline ?? true, isNear: network?.hasLocalLink ?? true, hasRelay: config.hasValidWormhole
            )
        case .relay(.macNotThere):
            if !config.normalizedLANURL.isEmpty && (network?.hasLocalLink ?? true) {
                return Copy.Pairing.noAnswerDirectOrRelay
            }
            return apiError.localizedDescription
        case .unauthorized:
            return Copy.Screen.labelYourMacRejectedTheKeyScanA
        default:
            return apiError.localizedDescription
        }
    }

    func pair(with config: ConnectionConfig, incomingLink: Bool = false) async throws {
        guard config.isConfigured else {
            throw APIError.notConfigured
        }

        let existing = pairedComputers.first { $0.matchesComputer(config) }
        if existing == nil, pairedComputers.count >= Self.maxPairedComputers {
            throw PairingLimitError.limitReached(Self.maxPairedComputers)
        }

        let startGeneration = pairingGeneration
        let departure: Sure.Decision?
        if !incomingLink, existing?.token == config.token, existing?.serverID == config.serverID {
            departure = nil
        } else {
            departure = try await reviewPairing(with: config)
            guard startGeneration == pairingGeneration else { throw CancellationError() }
        }
        var updated = config
        let client = APIClient(config: updated)

        let status: ServerStatus
        var nextComputers: [ConnectionConfig]
        do {
            // 1. Verify Hypergravity server identity on /health BEFORE sending credentials (C02)
            let (route, health) = try await client.probeFastestRoute(timeout: 5.0)
            guard startGeneration == pairingGeneration, !Task.isCancelled else {
                throw CancellationError()
            }

            updated.activeRoute = route
            if !health.hostname.isEmpty {
                updated.macName = health.hostname
            }
            if let os = health.os, !os.isEmpty {
                updated.hostOS = os
            }
            if let verifiedServerID = health.serverID {
                if let expectedID = updated.serverID, expectedID != verifiedServerID {
                    throw APIError.untrustedServer(Copy.Screen.labelCouldnTVerifyYourMacSoYour)
                }
                updated.serverID = verifiedServerID
            }
            await client.updateConfig(updated)
            guard startGeneration == pairingGeneration, !Task.isCancelled else {
                throw CancellationError()
            }

            // 2. Fetch authenticated status from the verified host
            let fetchedStatus = try await client.fetchStatus()
            guard startGeneration == pairingGeneration, !Task.isCancelled else {
                throw CancellationError()
            }

            if let statusServerID = fetchedStatus.serverID {
                if let expectedID = updated.serverID, expectedID != statusServerID {
                    throw APIError.untrustedServer(Copy.Screen.labelCouldnTVerifyYourMacDuringPairing)
                }
                updated.serverID = statusServerID
            }

            if !fetchedStatus.hostname.isEmpty {
                updated.macName = fetchedStatus.hostname
            }
            if let os = fetchedStatus.os, !os.isEmpty {
                updated.hostOS = os
            }
            if let summary = HardwareWords.savedSummary(for: fetchedStatus.hardware) {
                updated.hardwareSummary = summary
            }
            if let ts = fetchedStatus.tailscaleURL,
               let validTS = ConnectionConfig.validatedRemoteBaseURL(ts),
               updated.normalizedTailscaleURL == nil {
                updated.tailscaleURL = validTS
            }
            if let lan = fetchedStatus.lanURL,
               let validLAN = ConnectionConfig.validatedRemoteBaseURL(lan),
               updated.normalizedLANURL.isEmpty {
                updated.lanURL = validLAN
            }
            await client.updateConfig(updated)

            // Recheck cancellation and pairingGeneration immediately before saving/publishing.
            guard startGeneration == pairingGeneration, !Task.isCancelled else {
                throw CancellationError()
            }

            // Recompute list after serverID/hostname are verified from /health and /api/status.
            nextComputers = pairedComputers
            if let existingIndex = nextComputers.firstIndex(where: { $0.matchesComputer(updated) }) {
                nextComputers[existingIndex] = updated
            } else if nextComputers.count < Self.maxPairedComputers {
                nextComputers.append(updated)
            } else {
                throw PairingLimitError.limitReached(Self.maxPairedComputers)
            }

            // 3. Persist securely as ONE atomic Keychain record BEFORE committing active state
            try ConnectionConfigStore.saveAll(nextComputers, activeKey: updated.computerKey)
            #if os(iOS)
            let pushEntries = nextComputers.compactMap { cfg -> PushKeyEntry? in
                guard cfg.keys != nil else { return nil }
                return PushKeyEntry(computerKey: cfg.computerKey, serverID: cfg.serverID, token: cfg.token)
            }
            try? PushKeyStore.saveAll(pushEntries, activeToken: updated.token)
            try? WidgetConnectionStore.save(updated.widgetCredentials)
            #endif
            status = fetchedStatus
        } catch {
            await client.disconnect()
            throw error
        }

        // 4. Advance generation, cancel stale refresh work, and disconnect any previous client.
        refreshTask?.cancel()
        refreshTask = nil
        pairingGeneration += 1

        let previousClient = self.apiClient
        let previousActive = self.connectionConfig
        let replacedSameComputer = existing != nil && existing?.token != updated.token
        let work = ModelsWork(client, device: .phone)
        self.apiClient = client
        self.modelsWork = work
        observeModelsWork(work)
        if replacedSameComputer, let previous = existing, previous.computerKey != updated.computerKey {
            bypassDefault = nil
            MessageDrafts.shared.eraseComputer(previous.computerKey)
            if previous.serverID != nil, previous.serverID != previous.computerKey {
                MessageDrafts.shared.eraseComputer(previous.serverID)
            }
            #if os(iOS)
            PhoneFiles.reset(erasing: previous.computerKey)
            #endif
            launchStore.clear(serverID: previous.serverID)
            launchList = nil
            Outbox.shared.forget(serverID: previous.serverID)
        } else {
            launchList = launchStore.read(serverID: updated.serverID)
        }
        #if os(iOS)
        if previousActive?.matchesComputer(updated) != true {
            GlanceSnapshotCoordinator.clear()
            SpotlightIndex.clear()
            WidgetCenter.shared.reloadAllTimelines()
            PhoneFiles.reset()
        }
        PhoneFiles.setActiveComputer(key: updated.computerKey)
        #endif
        MessageDrafts.shared.switchComputer(
            to: updated.computerKey,
            allowLegacyMigration: nextComputers.count <= 1
        )
        self.pairedComputers = nextComputers
        self.connectionConfig = updated
        self.macBefore = nil
        self.serverStatus = status
        resetActiveComputerSessionState()
        let now = Date()
        defaults.set(now, forKey: Key.pairedAt)
        defaults.set(now, forKey: Key.pairedAt(for: updated.computerKey))
        connectionSucceeded()
        self.lastError = nil
        #if os(iOS)
        liveActivity.start()
        #endif

        // Only revoke the old device entry on the host when replacing keys for that same computer.
        // Adding a 2nd or 3rd computer leaves the previously active computer paired on its host.
        if let previousClient, previousClient !== client {
            let shouldLeavePrevious = replacedSameComputer && previousActive?.matchesComputer(updated) == true
            Task { [updated] in
                if shouldLeavePrevious, let departure {
                    await Sure.$approval.withValue(departure) { await previousClient.leave(for: updated) }
                } else {
                    await previousClient.disconnect()
                }
            }
        } else if replacedSameComputer, let oldConfig = existing, let departure {
            let transient = APIClient(config: oldConfig)
            Task { [updated] in
                await Sure.$approval.withValue(departure) { await transient.leave(for: updated) }
            }
        }

        await refreshAll()
        let expectedGeneration = pairingGeneration
        Task {
            await refreshNotificationPermission()
            guard pairingGeneration == expectedGeneration, apiClient === client else { return }
            await syncPushRegistration(fullSnapshot: true)
            guard pairingGeneration == expectedGeneration, apiClient === client else { return }
            if isAppActive {
                reportPresence(active: true, sessionID: activeSessionID, force: true)
            }
        }
    }

    private func resetActiveComputerSessionState() {
        self.serverStatus = self.serverStatus?.serverID == self.connectionConfig?.serverID ? self.serverStatus : nil
        self.models = []
        self.modelPlaces = []
        self.modelEngines = [:]
        self.modelEfforts = [:]
        self.modelRunWith = nil
        self.hasLoadedModels = false
        self.isLookingForModels = false
        self.modelLoadWatchTask?.cancel()
        self.modelLoadWatchTask = nil
        self.modelLoadWatchID = nil
        self.workLoadToken = nil
        self.modelSettingsTask?.cancel()
        self.modelSettingsTask = nil
        self.modelSettingsGeneration &+= 1
        self.modelSettingsUnsupported = false
        self.pushStatus = nil
        self.registeredAPNSToken = nil
        self.pushUnsupported = false
        self.pushError = nil
        self.isSyncingPush = false
        self.glanceUnsupported = false
        self.widgetsUnsupported = false
        self.agentWidgets = []
        self.pendingRuleDetailID = nil
        self.lastSupportsPinLater = false
        self.glanceRefreshTask?.cancel()
        self.glanceRefreshTask = nil
        self.notificationChoiceGeneration &+= 1
        self.notificationChoiceTask?.cancel()
        self.notificationChoiceTask = nil
        self.liveActivitySyncTask?.cancel()
        self.liveActivitySyncTask = nil
        self.pushSyncTask?.cancel()
        self.pushSyncTask = nil
        self.presenceTask?.cancel()
        self.presenceTask = nil
        self.presenceSequencer.reset()
        self.lastLiveState = nil
        self.needsReconcileDelivered = true
        self.loadedContexts.reset()
        self.agents = []
        self.agentsGeneration &+= 1
        self.agentsUnsupported = false
        self.workers = nil
        self.places = []
        self.placesGeneration &+= 1
        self.placesSupport = .unknown
        self.isLoadingPlaces = false
        self.placesProblem = nil
        self.deviceIdentity = nil
        self.deviceIdentityGeneration &+= 1
        self.deviceIdentityUnsupported = false
        self.isLoadingDeviceIdentity = false
        self.deviceIdentityProblem = nil
        self.guestLinks = []
        self.guestsGeneration &+= 1
        self.guestsSupport = .unknown
        self.isLoadingGuests = false
        self.guestsProblem = nil
        self.confirmedSessions = []
        self.sessions = []
        self.hasLoadedSessions = false
        self.resetOrganizationState()
        self.needs = [:]
        self.externalRequests = []
        self.sameInProject = [:]
        self.projects = []
        self.supportsProjects = true
        self.terminalSupport = .unknown
        self.projectWorks = [:]
        self.projectActionsModels = [:]
        self.shouldResetProjectCapabilities = false
        self.rulesSupport.reset()
        self.rulesGeneration &+= 1
        self.importsSupport.reset()
        self.importsGeneration &+= 1
        self.trackersSupport.reset()
        self.trackersGeneration &+= 1
        self.resetPhoneLocalCopyState()
        forgetLoad()
    }

    private func disconnectAndUnpair(_ target: ConnectionConfig) {
        let remaining = pairedComputers.filter { !$0.matchesComputer(target) }
        if remaining.isEmpty {
            disconnectAndUnpair()
            return
        }
        let removingActive = connectionConfig.map { target.matchesComputer($0) } ?? true

        Outbox.shared.forget(serverID: target.serverID)
        MessageDrafts.shared.eraseComputer(target.computerKey)
        if target.serverID != nil, target.serverID != target.computerKey {
            MessageDrafts.shared.eraseComputer(target.serverID)
        }
        #if os(iOS)
        PhoneFiles.reset(erasing: target.computerKey)
        #endif
        launchStore.clear(serverID: target.serverID)
        defaults.removeObject(forKey: Key.lastHeard(for: target.computerKey))
        defaults.removeObject(forKey: Key.pairedAt(for: target.computerKey))

        if !removingActive {
            pairedComputers = remaining
            try? ConnectionConfigStore.saveAll(remaining, activeKey: connectionConfig?.computerKey)
            syncPushKeyStore()
            #if os(iOS)
            PhoneFiles.setActiveComputer(key: connectionConfig?.computerKey)
            #endif
            let transient = APIClient(config: target)
            Task {
                if Sure.approval != nil {
                    await transient.leave()
                } else {
                    await transient.disconnect()
                }
            }
            return
        }

        if let next = remaining.first {
            // Unpairing the active computer while another paired computer remains: leave the removed host and switch cleanly.
            let previousClient = apiClient
            pairedComputers = remaining
            connectionConfig = next
            try? ConnectionConfigStore.saveAll(remaining, activeKey: next.computerKey)
            #if os(iOS)
            syncPushKeyStore()
            try? WidgetConnectionStore.save(next.widgetCredentials)
            GlanceSnapshotCoordinator.clear()
            SpotlightIndex.clear()
            WidgetCenter.shared.reloadAllTimelines()
            liveActivity.stop()
            Task { await liveActivity.end() }
            Task { try? await UNUserNotificationCenter.current().setBadgeCount(0) }
            UNUserNotificationCenter.current().removeAllDeliveredNotifications()
            PhoneFiles.setActiveComputer(key: next.computerKey)
            #endif

            if bypassDefault == target.serverID { bypassDefault = nil }
            MessageDrafts.shared.switchComputer(
                to: next.computerKey,
                allowLegacyMigration: remaining.count <= 1
            )
            launchList = launchStore.read(serverID: next.serverID)
            pairingGeneration += 1
            refreshTask?.cancel()
            refreshTask = nil
            deepLinkTask?.cancel()
            deepLinkTask = nil

            let client = APIClient(config: next)
            let work = ModelsWork(client, device: .phone)
            apiClient = client
            modelsWork = work
            observeModelsWork(work)
            macBefore = nil
            serverStatus = nil
            resetActiveComputerSessionState()
            lastHeardAt = defaults.object(forKey: Key.lastHeard(for: next.computerKey)) as? Date
            savedHeardAt = nil
            isConnected = false
            isRefreshing = false
            connectionIssue = nil
            lastError = nil
            deepLinkBanner = nil
            #if os(iOS)
            liveActivity.start()
            #endif

            if let previousClient {
                Task {
                    if Sure.approval != nil {
                        await previousClient.leave()
                    } else {
                        await previousClient.disconnect()
                    }
                }
            }

            let expectedGeneration = pairingGeneration
            Task { [weak self] in
                guard let self else { return }
                await self.refreshAll()
                guard self.pairingGeneration == expectedGeneration, self.apiClient === client else { return }
                await self.refreshNotificationPermission()
                guard self.pairingGeneration == expectedGeneration, self.apiClient === client else { return }
                await self.syncPushRegistration(fullSnapshot: true)
                guard self.pairingGeneration == expectedGeneration, self.apiClient === client else { return }
                if self.isAppActive {
                    self.reportPresence(active: true, sessionID: self.activeSessionID, force: true)
                }
            }
            return
        }
    }

    private func disconnectAndUnpair() {
        if let removed = connectionConfig {
            Outbox.shared.forget(serverID: removed.serverID)
            MessageDrafts.shared.eraseComputer(removed.computerKey)
            if removed.serverID != nil, removed.serverID != removed.computerKey {
                MessageDrafts.shared.eraseComputer(removed.serverID)
            }
            #if os(iOS)
            PhoneFiles.reset(erasing: removed.computerKey)
            #endif
            launchStore.clear(serverID: removed.serverID)
            defaults.removeObject(forKey: Key.lastHeard(for: removed.computerKey))
            defaults.removeObject(forKey: Key.pairedAt(for: removed.computerKey))
        }
        // Unpairing the last computer clears everything and returns to the pairing screen.
        MessageDrafts.shared.erase()
        bypassDefault = nil
        launchStore.clear()
        launchList = nil
        pairingGeneration += 1
        refreshTask?.cancel()
        refreshTask = nil
        deepLinkTask?.cancel()
        deepLinkTask = nil

        let previousClient = apiClient
        pairedComputers = []
        ConnectionConfigStore.clear()
        #if os(iOS)
        try? PushKeyStore.clear()
        try? WidgetConnectionStore.clear()
        GlanceSnapshotCoordinator.clear()
        SpotlightIndex.clear()
        WidgetCenter.shared.reloadAllTimelines()
        #endif
        apiClient = nil
        modelsWorkObservationID &+= 1
        modelsWork = nil
        if let previousClient {
            Task {
                if Sure.approval != nil {
                    await previousClient.leave()
                } else {
                    await previousClient.disconnect()
                }
            }
        }
        presenceLoopTask?.cancel()
        presenceLoopTask = nil
        activeSessionID = nil
        #if os(iOS)
        liveActivity.stop()
        Task { await liveActivity.end() }
        Task { try? await UNUserNotificationCenter.current().setBadgeCount(0) }
        UNUserNotificationCenter.current().removeAllDeliveredNotifications()
        #endif
        connectionConfig = nil
        macBefore = nil
        serverStatus = nil
        resetActiveComputerSessionState()
        lastHeardAt = nil
        savedHeardAt = nil
        defaults.removeObject(forKey: Key.lastHeard)
        defaults.removeObject(forKey: Key.pairedAt)
        isConnected = false
        isRefreshing = false
        connectionIssue = nil
        lastError = nil
        deepLinkBanner = nil
    }

    private func persistUpdatedActiveConfig(_ cfg: ConnectionConfig) {
        let oldKey = connectionConfig?.computerKey
        connectionConfig = cfg
        if let index = pairedComputers.firstIndex(where: { $0.matchesComputer(cfg) }) {
            pairedComputers[index] = cfg
        } else if pairedComputers.count < Self.maxPairedComputers {
            pairedComputers.append(cfg)
        }
        if let oldKey, oldKey != cfg.computerKey {
            if let oldPaired = defaults.object(forKey: Key.pairedAt(for: oldKey)) as? Date {
                defaults.set(oldPaired, forKey: Key.pairedAt(for: cfg.computerKey))
                defaults.removeObject(forKey: Key.pairedAt(for: oldKey))
            }
            if let oldHeard = defaults.object(forKey: Key.lastHeard(for: oldKey)) as? Date {
                defaults.set(oldHeard, forKey: Key.lastHeard(for: cfg.computerKey))
                defaults.removeObject(forKey: Key.lastHeard(for: oldKey))
            }
            MessageDrafts.shared.switchComputer(
                to: cfg.computerKey,
                allowLegacyMigration: pairedComputers.count <= 1
            )
            #if os(iOS)
            PhoneFiles.setActiveComputer(key: cfg.computerKey)
            #endif
        }
        try? ConnectionConfigStore.saveAll(pairedComputers, activeKey: cfg.computerKey)
        syncPushKeyStore()
    }

    // MARK: - Refresh & CRUD

    func refreshAll() async {
        guard let client = apiClient else { return }
        let expectedGeneration = pairingGeneration

        // A newer refresh replaces an older one. The ID keeps the older one from reporting its
        // own cancellation as a lost connection, or from hiding the newer one's spinner.
        refreshTask?.cancel()
        refreshID += 1
        let id = refreshID
        let task = Task { [weak self] in
            guard let self else { return }
            self.isRefreshing = true
            defer {
                if self.refreshID == id {
                    self.isRefreshing = false
                }
            }

            do {
                let (route, health) = try await client.probeFastestRoute(timeout: 3.0)
                guard !Task.isCancelled,
                      self.pairingGeneration == expectedGeneration,
                      self.apiClient === client else {
                    return
                }

                if var cfg = self.connectionConfig {
                    var metaChanged = false
                    if cfg.activeRoute != route {
                        cfg.activeRoute = route
                        metaChanged = true
                    }
                    if cfg.serverID == nil, let discoveredID = health.serverID {
                        cfg.serverID = discoveredID
                        metaChanged = true
                    }
                    if let os = health.os, !os.isEmpty, cfg.hostOS != os {
                        cfg.hostOS = os
                        metaChanged = true
                    }
                    if metaChanged {
                        await client.updateConfig(cfg)
                        guard !Task.isCancelled,
                              self.refreshID == id,
                              self.pairingGeneration == expectedGeneration,
                              self.apiClient === client else {
                            return
                        }
                        self.persistUpdatedActiveConfig(cfg)
                        #if os(iOS)
                        try? WidgetConnectionStore.save(cfg.widgetCredentials)
                        #endif
                    }
                }

                let epoch = self.loadedContexts.epoch
                let startedSavedCount = self.savedCount
                async let statusTask = client.fetchStatus()
                async let modelsTask = client.fetchModelsCatalog()
                async let sessionsTask = client.fetchSessionsList()

                let (status, fetchedCatalog, fetchedSessions) = try await (statusTask, modelsTask, sessionsTask)
                guard !Task.isCancelled,
                      self.pairingGeneration == expectedGeneration,
                      self.apiClient === client else {
                    return
                }

                if let expectedID = self.connectionConfig?.serverID,
                   let statusID = status.serverID,
                   expectedID != statusID {
                    throw APIError.untrustedServer(Copy.Screen.labelYourMacSIdentityChangedUnexpectedly)
                }

                if self.loadedContexts.canApply(epoch: epoch) {
                    self.serverStatus = status
                    self.applyModelsCatalog(fetchedCatalog, status: status, from: client, generation: expectedGeneration, refreshSettings: true)
                    self.loadedContexts.applySnapshot(
                        epoch: epoch,
                        status: status,
                        models: fetchedCatalog.response.models,
                        modelsRefreshed: true
                    )
                }
                self.applySessionsSnapshot(fetchedSessions, startedSavedCount: startedSavedCount)
                self.syncProjectMerges()
                self.syncNotificationsFromSessions(reconcileDelivered: true)
                #if os(iOS)
                self.syncGlanceAndSpotlight()
                #endif
                self.connectionSucceeded()
                if self.shouldResetProjectCapabilities {
                    self.resetDegradedProjectWorks()
                }
                self.clearRequestError()
                // Nothing on this screen waits for them.
                Task { await self.lookForAgents() }
                async let needsTask: Void = self.refreshNeeds()
                async let projectsTask: Void = self.refreshProjects()
                async let rulesTask: Void = self.refreshRules()
                async let identityTask: Void = self.refreshDeviceIdentity()
                async let placesTask: Void = self.refreshPlaces()
                async let guestsTask: Void = self.refreshGuestLinks()
                async let importsTask: Void = self.refreshImports()
                async let trackersTask: Void = self.refreshTrackers()
                _ = await (needsTask, projectsTask, rulesTask, identityTask, placesTask, guestsTask, importsTask, trackersTask)
                if (self.pushStatus == nil || (self.apnsToken != nil && self.registeredAPNSToken != self.apnsToken)),
                   !self.pushUnsupported,
                   self.notificationChoice != .off {
                    Task { await self.syncPushRegistration(fullSnapshot: true) }
                }

                if var cfg = self.connectionConfig {
                    var changed = false
                    if cfg.serverID == nil, let statusID = status.serverID {
                        cfg.serverID = statusID
                        changed = true
                    }
                    if !status.hostname.isEmpty && cfg.macName != status.hostname {
                        cfg.macName = status.hostname
                        changed = true
                    }
                    if let os = status.os, !os.isEmpty, cfg.hostOS != os {
                        cfg.hostOS = os
                        changed = true
                    }
                    if let summary = HardwareWords.savedSummary(for: status.hardware),
                       cfg.hardwareSummary != summary {
                        cfg.hardwareSummary = summary
                        changed = true
                    }
                    if let ts = status.tailscaleURL,
                       let validTS = ConnectionConfig.validatedRemoteBaseURL(ts),
                       cfg.normalizedTailscaleURL == nil {
                        cfg.tailscaleURL = validTS
                        changed = true
                    }
                    if let movedLAN = Self.updatedLANAddress(in: status, for: cfg) {
                        cfg.lanURL = movedLAN
                        changed = true
                    }
                    if changed {
                        await client.updateConfig(cfg)
                        guard !Task.isCancelled,
                              self.refreshID == id,
                              self.pairingGeneration == expectedGeneration,
                              self.apiClient === client else {
                            return
                        }
                        self.persistUpdatedActiveConfig(cfg)
                        #if os(iOS)
                        try? WidgetConnectionStore.save(cfg.widgetCredentials)
                        #endif
                    }
                }
            } catch {
                guard !Task.isCancelled,
                      self.refreshID == id,
                      self.pairingGeneration == expectedGeneration,
                      self.apiClient === client else {
                    return
                }
                self.requestFailed(error)
            }
        }
        refreshTask = task
        await task.value
    }

    /// The Mac's current LAN address, when its router has given it a new one since pairing.
    ///
    /// Only trusted when it arrives over Tailscale from the server whose identity is already
    /// pinned, and only to replace one private IPv4 address with another. The new address must
    /// still pass identity verification before it is sent a token.
    private static func updatedLANAddress(
        in status: ServerStatus,
        for config: ConnectionConfig
    ) -> String? {
        guard (config.activeRoute == .tailscale || config.activeRoute == .wormhole),
              let pinnedID = config.serverID,
              status.serverID == pinnedID,
              let advertised = status.lanURL.flatMap(ConnectionConfig.validatedRemoteBaseURL),
              advertised != config.normalizedLANURL,
              isPrivateIPv4(advertised),
              config.normalizedLANURL.isEmpty || isPrivateIPv4(config.normalizedLANURL) else {
            return nil
        }
        return advertised
    }

    private static func isPrivateIPv4(_ baseURL: String) -> Bool {
        guard let host = URL(string: baseURL)?.host, let address = IPv4Address(host) else {
            return false
        }
        let bytes = [UInt8](address.rawValue)
        switch (bytes[0], bytes[1]) {
        case (10, _), (192, 168), (172, 16...31): return true
        default: return false
        }
    }

    /// Asks a second time before it gives up. One lost answer is no lost connection.
    private func patiently<Answer: Sendable>(_ ask: () async throws -> Answer) async throws -> Answer {
        do {
            return try await ask()
        } catch {
            guard !error.isCancellation, (error as? APIError)?.statusCode == nil else { throw error }
            try await Task.sleep(for: .milliseconds(500))
            return try await ask()
        }
    }

    func refreshSessions() async {
        guard let client = apiClient else { return }
        let expectedGeneration = pairingGeneration
        let startedSavedCount = savedCount
        do {
            let fetched = try await patiently { try await client.fetchSessionsList() }
            guard !Task.isCancelled,
                  pairingGeneration == expectedGeneration,
                  apiClient === client else { return }
            applySessionsSnapshot(fetched, startedSavedCount: startedSavedCount)

            syncProjectMerges()
            syncNotificationsFromSessions(reconcileDelivered: true)
            #if os(iOS)
            syncGlanceAndSpotlight()
            #endif
            connectionSucceeded()
        } catch {
            guard pairingGeneration == expectedGeneration, apiClient === client else { return }
            requestFailed(error)
        }
    }

    /// Lightweight background poll for Home live status. Never flashes `isRefreshing`
    /// and never interrupts an active user pull-to-refresh or wipes `lastError`.
    func refreshLiveSilently() async {
        guard let client = apiClient, !isRefreshing else { return }
        let expectedGeneration = pairingGeneration

        do {
            if !isConnected {
                let (route, health) = try await client.probeFastestRoute(timeout: 2.5)
                guard !Task.isCancelled,
                      pairingGeneration == expectedGeneration,
                      apiClient === client,
                      !isRefreshing else {
                    return
                }
                if var cfg = connectionConfig {
                    var metaChanged = false
                    if cfg.activeRoute != route {
                        cfg.activeRoute = route
                        metaChanged = true
                    }
                    if cfg.serverID == nil, let discoveredID = health.serverID {
                        cfg.serverID = discoveredID
                        metaChanged = true
                    }
                    if let os = health.os, !os.isEmpty, cfg.hostOS != os {
                        cfg.hostOS = os
                        metaChanged = true
                    }
                    if metaChanged {
                        await client.updateConfig(cfg)
                        guard !Task.isCancelled,
                              pairingGeneration == expectedGeneration,
                              apiClient === client,
                              !isRefreshing else {
                            return
                        }
                        persistUpdatedActiveConfig(cfg)
                        #if os(iOS)
                        try? WidgetConnectionStore.save(cfg.widgetCredentials)
                        #endif
                    }
                }
            }

            let epoch = loadedContexts.epoch
            let startedSavedCount = savedCount
            async let statusTask = client.fetchStatus()
            async let sessionsTask = client.fetchSessionsList()
            let (status, fetchedSessions) = try await (statusTask, sessionsTask)

            guard !Task.isCancelled,
                  pairingGeneration == expectedGeneration,
                  apiClient === client,
                  !isRefreshing else {
                return
            }

            if let expectedID = connectionConfig?.serverID,
               let statusID = status.serverID,
               expectedID != statusID {
                return
            }

            var shouldFetchModels = false
            if loadedContexts.canApply(epoch: epoch) {
                let hasOtherModel = serverStatus.map {
                    $0.loadedModels != status.loadedModels
                        || $0.lmStudioOnline != status.lmStudioOnline
                        || $0.model?.modelID != status.model?.modelID
                        || $0.model?.contextLength != status.model?.contextLength
                        || $0.model?.state != status.model?.state
                } ?? true
                if hasOtherModel {
                    loadedContexts.markModelsDirty()
                }
                shouldFetchModels = ModelListNotice.shouldPollModels(
                    models: modelsWork?.rows ?? models,
                    places: modelsWork?.listedPlaces ?? modelPlaces,
                    hasLoaded: modelsWork?.hasLoaded ?? hasLoadedModels,
                    isLooking: modelsWork?.isLooking ?? isLookingForModels,
                    hasModelChange: hasOtherModel,
                    needsSync: loadedContexts.needsModelsSync
                )
                if serverStatus != status {
                    serverStatus = status
                    modelsWork?.take(status, scheduleRefresh: !shouldFetchModels)
                    syncModelsFromWork()
                }
            }
            let previousSessions = sessions
            applySessionsSnapshot(fetchedSessions, startedSavedCount: startedSavedCount)
            let didChangeSessions = sessions != previousSessions
            if didChangeSessions {
                syncProjectMerges()
            }

            if didChangeSessions || needsReconcileDelivered {
                syncNotificationsFromSessions(reconcileDelivered: true)
            }
            #if os(iOS)
            if didChangeSessions {
                syncGlanceAndSpotlight()
            }
            #endif
            connectionSucceeded()
            async let needsTask: Void = refreshNeeds()
            if supportsProjects {
                await refreshProjects()
            }
            if rulesSupport.shouldPoll {
                await refreshRules()
            }
            await needsTask
            guard !Task.isCancelled,
                  pairingGeneration == expectedGeneration,
                  apiClient === client,
                  !isRefreshing,
                  loadedContexts.canApply(epoch: epoch) else {
                return
            }
            // Which one is loaded can change on the Mac as well.
            var modelsRefreshed = false
            if shouldFetchModels,
               let fetchedCatalog = try? await client.fetchModelsCatalog(),
               !Task.isCancelled, pairingGeneration == expectedGeneration, apiClient === client,
               !isRefreshing,
               loadedContexts.canApply(epoch: epoch) {
                applyModelsCatalog(fetchedCatalog, status: status, from: client, generation: expectedGeneration, refreshSettings: modelRunWith == nil)
                modelsRefreshed = true
            }
            if loadedContexts.canApply(epoch: epoch) {
                loadedContexts.applySnapshot(
                    epoch: epoch,
                    status: status,
                    models: models,
                    modelsRefreshed: modelsRefreshed
                )
            }
        } catch {
            guard !error.isCancellation,
                  pairingGeneration == expectedGeneration,
                  apiClient === client,
                  !isRefreshing else { return }
            // One missed answer is nothing. After two, clocks and free memory on screen would
            // be made up.
            missedAnswers += 1
            guard missedAnswers >= 2,
                  let issue = ConnectionIssue(error: error, network: network, config: connectionConfig) else { return }
            isConnected = false
            connectionIssue = issue
        }
    }

    // MARK: - Places, device identity, and guest links

    enum PlaceDetailOutcome: Equatable, Sendable {
        case loaded(PlaceInfo)
        case unsupported
        case failed(String)
    }

    enum MoveOutcome: Equatable, Sendable {
        case updated(MoveSessionResponse)
        case unsupported
        case failed(String)
    }

    enum SuggestionOutcome: Equatable, Sendable {
        case updated(GuestSuggestion)
        case unsupported
        case failed(String)
    }

    /// Reads only `GET /api/devices/me`. Never calls `mac_only` `GET /api/devices`.
    func refreshDeviceIdentity() async {
        guard let client = apiClient else { return }
        let expectedGeneration = pairingGeneration
        deviceIdentityGeneration &+= 1
        let requestGeneration = deviceIdentityGeneration
        isLoadingDeviceIdentity = true
        defer {
            if requestGeneration == deviceIdentityGeneration {
                isLoadingDeviceIdentity = false
            }
        }
        do {
            let identity = try await client.fetchDeviceIdentity()
            guard !Task.isCancelled,
                  pairingGeneration == expectedGeneration,
                  apiClient === client,
                  requestGeneration == deviceIdentityGeneration else { return }
            deviceIdentity = identity
            deviceIdentityUnsupported = false
            deviceIdentityProblem = nil
        } catch let error where PlacesFeatureSupport.isUnsupportedRoute(error) {
            guard pairingGeneration == expectedGeneration,
                  apiClient === client,
                  requestGeneration == deviceIdentityGeneration else { return }
            deviceIdentity = .legacyDefault()
            deviceIdentityUnsupported = true
            deviceIdentityProblem = nil
        } catch {
            guard !error.isCancellation,
                  pairingGeneration == expectedGeneration,
                  apiClient === client,
                  requestGeneration == deviceIdentityGeneration else { return }
            deviceIdentityProblem = message(for: error) ?? Copy.Places.rightsLoadFailed
        }
    }

    func refreshPlaces() async {
        guard let client = apiClient else { return }
        let expectedGeneration = pairingGeneration
        placesGeneration &+= 1
        let requestGeneration = placesGeneration
        isLoadingPlaces = true
        defer {
            if requestGeneration == placesGeneration {
                isLoadingPlaces = false
            }
        }
        do {
            let fetched = try await client.fetchPlaces()
            guard !Task.isCancelled,
                  pairingGeneration == expectedGeneration,
                  apiClient === client,
                  requestGeneration == placesGeneration else { return }
            places = fetched
            placesSupport = .supported
            placesProblem = nil
        } catch let error where PlacesFeatureSupport.isUnsupportedRoute(error) {
            guard pairingGeneration == expectedGeneration,
                  apiClient === client,
                  requestGeneration == placesGeneration else { return }
            places = []
            placesSupport = .unsupported
            placesProblem = nil
        } catch {
            guard !error.isCancellation,
                  pairingGeneration == expectedGeneration,
                  apiClient === client,
                  requestGeneration == placesGeneration else { return }
            if places.isEmpty {
                placesSupport = .unavailable
            }
            placesProblem = message(for: error) ?? error.localizedDescription
        }
    }

    func fetchPlaceDetail(id: String) async -> PlaceDetailOutcome {
        guard let client = apiClient else {
            return .failed(Copy.Places.olderHelper)
        }
        let expectedGeneration = pairingGeneration
        do {
            let detail = try await client.fetchPlace(id: id)
            guard !Task.isCancelled,
                  pairingGeneration == expectedGeneration,
                  apiClient === client else {
                return .failed("")
            }
            if let index = places.firstIndex(where: { $0.id == detail.id }) {
                places[index] = detail
            }
            placesSupport = .supported
            return .loaded(detail)
        } catch let error where PlacesFeatureSupport.isUnsupportedRoute(error) {
            guard pairingGeneration == expectedGeneration, apiClient === client else { return .unsupported }
            placesSupport = .unsupported
            return .unsupported
        } catch {
            if error.isCancellation { return .failed("") }
            return .failed(message(for: error) ?? error.localizedDescription)
        }
    }

    func refreshGuestLinks() async {
        guard let client = apiClient else { return }
        let expectedGeneration = pairingGeneration
        guestsGeneration &+= 1
        let requestGeneration = guestsGeneration
        isLoadingGuests = true
        defer {
            if requestGeneration == guestsGeneration {
                isLoadingGuests = false
            }
        }
        do {
            let fetched = try await client.fetchGuestLinks()
            guard !Task.isCancelled,
                  pairingGeneration == expectedGeneration,
                  apiClient === client,
                  requestGeneration == guestsGeneration else { return }
            guestLinks = fetched
            guestsSupport = .supported
            guestsProblem = nil
        } catch let error where PlacesFeatureSupport.isUnsupportedRoute(error) {
            guard pairingGeneration == expectedGeneration,
                  apiClient === client,
                  requestGeneration == guestsGeneration else { return }
            guestLinks = []
            guestsSupport = .unsupported
            guestsProblem = nil
        } catch {
            guard !error.isCancellation,
                  pairingGeneration == expectedGeneration,
                  apiClient === client,
                  requestGeneration == guestsGeneration else { return }
            if guestLinks.isEmpty {
                guestsSupport = .unavailable
            }
            guestsProblem = message(for: error) ?? error.localizedDescription
        }
    }

    /// Creates a one-time guest link without persisting its secret URL in app state or logs.
    func createGuestLink(sessionID: String, ttl: GuestTTL, label: String?) async throws -> CreatedGuestLink {
        guard guestsSupport == .supported else {
            throw APIError.serverError(statusCode: 501, message: Copy.Places.olderHelper)
        }
        guard RightsPolicy.canManageGuests(deviceRights) else {
            throw APIError.forbidden(Copy.Places.changeRightsOnMac)
        }
        guard let client = apiClient else { throw APIError.notConfigured }
        let expectedGeneration = pairingGeneration
        let created = try await client.createGuestLink(
            CreateGuestLinkRequest(sessionID: sessionID, ttl: ttl, label: label)
        )
        guard pairingGeneration == expectedGeneration, apiClient === client else {
            throw CancellationError()
        }
        guestsGeneration &+= 1
        isLoadingGuests = false
        guestLinks.removeAll { $0.id == created.link.id }
        guestLinks.insert(created.link, at: 0)
        guestsProblem = nil
        return created
    }

    /// Revokes a guest link and removes it only after the helper confirms deletion.
    func revokeGuestLink(id: String) async -> String? {
        guard guestsSupport == .supported else { return Copy.Places.olderHelper }
        guard RightsPolicy.canManageGuests(deviceRights) else { return Copy.Places.changeRightsOnMac }
        guard let client = apiClient else { return APIError.notConfigured.localizedDescription }
        let expectedGeneration = pairingGeneration
        do {
            try await client.revokeGuestLink(id: id)
            guard pairingGeneration == expectedGeneration, apiClient === client else { return nil }
            guestsGeneration &+= 1
            isLoadingGuests = false
            guestLinks.removeAll { $0.id == id }
            guestsProblem = nil
            return nil
        } catch let error where PlacesFeatureSupport.isUnsupportedRoute(error) {
            guard pairingGeneration == expectedGeneration, apiClient === client else { return nil }
            guestsGeneration &+= 1
            isLoadingGuests = false
            guestsSupport = .unsupported
            guestLinks = []
            return Copy.Places.olderHelper
        } catch {
            guard !error.isCancellation, pairingGeneration == expectedGeneration, apiClient === client else {
                return nil
            }
            return message(for: error) ?? Copy.Places.revokeFailed
        }
    }

    func moveSession(
        id: String,
        targetPlaceID: String,
        confirm: Bool,
        stripSecrets: Bool? = nil
    ) async -> MoveOutcome {
        guard placesSupport == .supported else { return .unsupported }
        guard RightsPolicy.canMoveSession(deviceRights) else { return .failed(Copy.Places.changeRightsOnMac) }
        guard confirm else { return .failed(Copy.Places.moveFailed) }
        guard let client = apiClient else { return .failed(APIError.notConfigured.localizedDescription) }
        let expectedGeneration = pairingGeneration
        do {
            let reply = try await client.moveSession(
                id: id,
                MoveSessionRequest(targetPlaceID: targetPlaceID, confirm: true, stripSecrets: stripSecrets)
            )
            guard pairingGeneration == expectedGeneration, apiClient === client else { return .failed("") }
            await refreshSessions()
            return .updated(reply)
        } catch let error where PlacesFeatureSupport.isUnsupportedRoute(error) {
            guard pairingGeneration == expectedGeneration, apiClient === client else { return .unsupported }
            return .unsupported
        } catch {
            if error.isCancellation { return .failed("") }
            return .failed(message(for: error) ?? Copy.Places.moveFailed)
        }
    }

    func reclaimSession(id: String) async -> MoveOutcome {
        guard RightsPolicy.canMoveSession(deviceRights) else { return .failed(Copy.Places.changeRightsOnMac) }
        guard let client = apiClient else { return .failed(APIError.notConfigured.localizedDescription) }
        let expectedGeneration = pairingGeneration
        do {
            let reply = try await client.reclaimSession(id: id)
            guard pairingGeneration == expectedGeneration, apiClient === client else { return .failed("") }
            await refreshSessions()
            return .updated(reply)
        } catch let error where PlacesFeatureSupport.isUnsupportedRoute(error) {
            guard pairingGeneration == expectedGeneration, apiClient === client else { return .unsupported }
            return .unsupported
        } catch {
            if error.isCancellation { return .failed("") }
            return .failed(message(for: error) ?? Copy.Places.forkFailed)
        }
    }

    func decideSuggestion(
        sessionID: String,
        suggestionID: String,
        action: SuggestionAction
    ) async -> SuggestionOutcome {
        let allowed = action == .accept
            ? RightsPolicy.canAcceptSuggestion(deviceRights)
            : RightsPolicy.canDismissSuggestion(deviceRights)
        guard allowed else { return .failed(Copy.Places.changeRightsOnMac) }
        guard let client = apiClient else { return .failed(APIError.notConfigured.localizedDescription) }
        let expectedGeneration = pairingGeneration
        do {
            let updated = try await client.decideSuggestion(
                sessionID: sessionID,
                suggestionID: suggestionID,
                action: action
            )
            guard pairingGeneration == expectedGeneration, apiClient === client else { return .failed("") }
            return .updated(updated)
        } catch let error where PlacesFeatureSupport.isUnsupportedRoute(error) {
            guard pairingGeneration == expectedGeneration, apiClient === client else { return .unsupported }
            guestsGeneration &+= 1
            isLoadingGuests = false
            guestsSupport = .unsupported
            return .unsupported
        } catch {
            if error.isCancellation { return .failed("") }
            let fallback = action == .accept ? Copy.Places.acceptFailed : Copy.Places.dismissFailed
            return .failed(message(for: error) ?? fallback)
        }
    }

    /// Updates cached suggestion counts immediately while preventing older `/api/guests` replies from reverting them.
    func decrementWaitingSuggestions(sessionID: String, guestID: String?) {
        let matchingIndices = guestLinks.indices.filter { index in
            let link = guestLinks[index]
            return link.sessionID == sessionID && !link.isRevoked && link.waitingSuggestions > 0
        }
        let targetIndex: Int?
        if let guestID, !guestID.isEmpty {
            targetIndex = matchingIndices.first { guestLinks[$0].id == guestID }
        } else if matchingIndices.count == 1 {
            targetIndex = matchingIndices[0]
        } else {
            targetIndex = nil
        }
        guard let targetIndex else { return }
        guestsGeneration &+= 1
        isLoadingGuests = false
        let link = guestLinks[targetIndex]
        guestLinks[targetIndex] = GuestLink(
            id: link.id,
            sessionID: link.sessionID,
            sessionTitle: link.sessionTitle,
            label: link.label,
            createdAt: link.createdAt,
            expiresAt: link.expiresAt,
            revokedAt: link.revokedAt,
            waitingSuggestions: link.waitingSuggestions - 1
        )
    }

    // MARK: - Projects

    func connectionIssue(for error: Error) -> ConnectionIssue? {
        ConnectionIssue(error: error, network: network, config: connectionConfig)
    }

    func projectWork(for path: String) -> ProjectWork? {
        guard let client = apiClient else { return nil }
        let key = Self.normalizedProjectPath(path)
        if let existing = projectWorks[key] { return existing }
        let work = ProjectWork(path: path, client: client)
        projectWorks[key] = work
        return work
    }

    func projectActionsModel(for path: String) -> ProjectActionsSpaceModel? {
        guard let client = apiClient else { return nil }
        let key = Self.normalizedProjectPath(path)
        if let existing = projectActionsModels[key] { return existing }
        let model = ProjectActionsSpaceModel(path: path, client: client)
        projectActionsModels[key] = model
        return model
    }

    func setTerminalSupport(_ support: TerminalRouteSupport) {
        if terminalSupport != support {
            terminalSupport = support
        }
    }

    /// Probes `/api/terminals?session=` without creating a shell or reading logs.
    @discardableResult
    func refreshTerminalSupport(sessionID: String) async -> TerminalRouteSupport {
        guard let client = apiClient else {
            return terminalSupport
        }
        let expectedGeneration = pairingGeneration
        do {
            let result = try await client.fetchTerminalList(sessionID: sessionID)
            guard !Task.isCancelled,
                  pairingGeneration == expectedGeneration,
                  apiClient === client else {
                return terminalSupport
            }
            let next: TerminalRouteSupport = result.isSupported ? .supported : .unsupported
            setTerminalSupport(next)
            return next
        } catch {
            guard !Task.isCancelled,
                  !error.isCancellation,
                  pairingGeneration == expectedGeneration,
                  apiClient === client else {
                return terminalSupport
            }
            let classified = TerminalRouteSupport.classify(error)
            if classified == .unsupported || classified.phoneNotAllowedMessage != nil {
                setTerminalSupport(classified)
                return classified
            }
            return terminalSupport.showsEntry ? terminalSupport : .unavailable
        }
    }

    func refreshProjects() async {
        guard let client = apiClient else { return }
        let expectedGeneration = pairingGeneration
        do {
            let result = try await client.fetchProjectList()
            guard !Task.isCancelled, pairingGeneration == expectedGeneration, apiClient === client else { return }
            if projects != result.projects { projects = result.projects }
            if supportsProjects != result.isSupported { supportsProjects = result.isSupported }
        } catch {
            return
        }
    }

    // MARK: - Rules

    var rulesSummary: String? {
        rulesSupport.summary
    }

    func takeRulesOverview(_ overview: RulesOverviewResponse) {
        rulesGeneration &+= 1
        var next = rulesSupport
        next.takeOverview(overview)
        if rulesSupport != next { rulesSupport = next }
    }

    func markRulesUnsupported() {
        rulesGeneration &+= 1
        var next = rulesSupport
        next.markUnsupported()
        if rulesSupport != next { rulesSupport = next }
    }

    func refreshRules() async {
        guard let client = apiClient else { return }
        let expectedGeneration = pairingGeneration
        let requestGeneration = rulesGeneration
        do {
            let result = try await client.fetchRulesStatus()
            guard !Task.isCancelled,
                  pairingGeneration == expectedGeneration,
                  apiClient === client,
                  requestGeneration == rulesGeneration else { return }
            var next = rulesSupport
            next.apply(result)
            if rulesSupport != next { rulesSupport = next }
        } catch {
            return
        }
    }

    // MARK: - Past conversations and trackers

    func takeImportsSnapshot(_ snapshot: ImportsSnapshot) {
        importsGeneration &+= 1
        var next = importsSupport
        next.takeSnapshot(snapshot)
        if importsSupport != next { importsSupport = next }
    }

    func markImportsUnsupported() {
        importsGeneration &+= 1
        var next = importsSupport
        next.markUnsupported()
        if importsSupport != next { importsSupport = next }
    }

    func refreshImports() async {
        guard let client = apiClient else { return }
        let expectedGeneration = pairingGeneration
        let requestGeneration = importsGeneration
        do {
            let result = try await client.fetchImportsStatus(query: "", source: nil, offset: 0, limit: 50)
            guard !Task.isCancelled,
                  pairingGeneration == expectedGeneration,
                  apiClient === client,
                  requestGeneration == importsGeneration else { return }
            var next = importsSupport
            next.apply(result)
            if importsSupport != next { importsSupport = next }
        } catch {
            return
        }
    }

    func takeTrackersSnapshot(_ snapshot: HostsSnapshot) {
        trackersGeneration &+= 1
        var next = trackersSupport
        next.takeSnapshot(snapshot)
        if trackersSupport != next { trackersSupport = next }
    }

    func markTrackersUnsupported() {
        trackersGeneration &+= 1
        var next = trackersSupport
        next.markUnsupported()
        if trackersSupport != next { trackersSupport = next }
    }

    func refreshTrackers() async {
        guard let client = apiClient else { return }
        let expectedGeneration = pairingGeneration
        let requestGeneration = trackersGeneration
        do {
            let result = try await client.fetchHostsStatus()
            guard !Task.isCancelled,
                  pairingGeneration == expectedGeneration,
                  apiClient === client,
                  requestGeneration == trackersGeneration else { return }
            var next = trackersSupport
            next.apply(result)
            if trackersSupport != next { trackersSupport = next }
        } catch {
            return
        }
    }

    private func syncProjectMerges() {
        for work in projectWorks.values {
            _ = work.observeSessions(sessions)
        }
    }

    private func resetDegradedProjectWorks() {
        // Only drop degraded entries after a live reconnect so offline snapshots stay intact.
        projectWorks = projectWorks.filter { _, work in
            work.capabilities == ProjectCapabilities() || work.isMerging
        }
        projectActionsModels = projectActionsModels.filter { _, model in
            model.state.shouldKeepAcrossReconnect
        }
        if projectWorks.values.allSatisfy({ $0.capabilities == ProjectCapabilities() }) {
            shouldResetProjectCapabilities = false
        }
    }

    private static func normalizedProjectPath(_ raw: String) -> String {
        var value = raw
        while value.count > 1 && value.hasSuffix("/") {
            value.removeLast()
        }
        return value
    }

    // MARK: - What waits for you

    /// Asks what the waiting sessions are waiting for. An older helper is asked session by
    /// session.
    private func refreshNeeds() async {
        guard let client = apiClient else { return }
        let expectedGeneration = pairingGeneration
        // External questions can be waiting even on a Mac without sessions.
        var requests: [ExternalAgentRequest] = []
        var found: [String: SessionNeed] = [:]
        var foundSame: [String: [PendingWork.SameCommand]] = [:]
        do {
            let pending = try await client.fetchPending()
            requests = pending.externalRequests
            for question in pending.questions where found[question.sessionID] == nil {
                found[question.sessionID] = .question(question)
            }
            for approval in pending.approvals where found[approval.sessionID]?.approval == nil {
                found[approval.sessionID] = .approval(approval)
            }
            let activeIDs = Set(pending.approvals.map(\.id).filter { !submittingApprovalIDs.contains($0) })
            for (key, siblings) in pending.sameInProject where activeIDs.contains(key) {
                let filtered = siblings.filter { $0.id != key && !submittingApprovalIDs.contains($0.id) }
                if !filtered.isEmpty {
                    foundSame[key] = filtered
                }
            }
        } catch let error as APIError where error.isUnknownCall {
            for session in sessions where session.hasPendingApproval || session.hasPendingQuestion {
                guard let detail = try? await client.fetchSessionDetail(id: session.id) else { continue }
                if let approval = detail.pendingApprovals.first {
                    found[session.id] = .approval(approval)
                } else if let question = detail.pendingQuestions.first {
                    found[session.id] = .question(question)
                }
            }
        } catch {
            return
        }
        guard !Task.isCancelled, pairingGeneration == expectedGeneration, apiClient === client else { return }
        if needs != found { needs = found }
        if externalRequests != requests { externalRequests = requests }

        if sameInProject != foundSame { sameInProject = foundSame }
    }

    func sameCommands(for approvalID: String) -> [PendingWork.SameCommand] {
        sameInProject[approvalID] ?? []
    }

    private func removeSameCommandReferences(to approvalID: String) {
        var updated: [String: [PendingWork.SameCommand]] = [:]
        for (key, siblings) in sameInProject where key != approvalID {
            let remaining = siblings.filter { $0.id != approvalID }
            if !remaining.isEmpty { updated[key] = remaining }
        }
        if sameInProject != updated { sameInProject = updated }
    }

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

    /// Answers one approval, or a batch of matching sandboxed commands in the same project.
    /// Returns what went wrong, if anything did.
    func decide(_ approval: ApprovalRequest, _ decision: ApprovalDecision,
                alsoAsks: [String] = [], authenticatedHook: Bool = false) async -> String? {
        guard let client = apiClient, !submittingApprovalIDs.contains(approval.id) else { return nil }
        let extras: [String]
        if decision == .approve, !approval.isHook {
            var seen = Set([approval.id])
            extras = Array(
                alsoAsks
                    .filter { !submittingApprovalIDs.contains($0) && seen.insert($0).inserted }
                    .prefix(ListRowActions.maxBatchApprovals)
            )
        } else {
            extras = []
        }
        let expectedGeneration = pairingGeneration
        submittingApprovalIDs.insert(approval.id)
        submittingApprovalIDs.formUnion(extras)
        defer {
            submittingApprovalIDs.remove(approval.id)
            submittingApprovalIDs.subtract(extras)
        }
        if !extras.isEmpty {
            do {
                let shown = Self.batchApprovalShownWork(current: session(id: approval.sessionID)?.work, approvalID: approval.id)
                if let updated = try await client.carryOut(.allow, sessionID: approval.sessionID, shown: shown, alsoAsks: extras) {
                    guard pairingGeneration == expectedGeneration, apiClient === client else { return nil }
                    applyWork(updated, for: approval.sessionID)
                }
            } catch let error as APIError where error.isUnknownCall {
                do {
                    try await client.submitDecision(decision, for: approval)
                } catch let fallbackError as APIError where fallbackError.statusCode == 409 {
                    guard pairingGeneration == expectedGeneration, apiClient === client else { return nil }
                    removeSameCommandReferences(to: approval.id)
                    await settle(approval)
                    return Copy.Screen.labelAlreadyAnsweredNothingChanged
                } catch {
                    guard pairingGeneration == expectedGeneration, apiClient === client else { return nil }
                    return message(for: error) ?? Copy.Screen.labelCouldnTSendYourDecisionTryAgain
                }
            } catch APIError.refused(let reason, let updated) {
                guard pairingGeneration == expectedGeneration, apiClient === client else { return nil }
                applyWork(updated, for: approval.sessionID)
                if WorkSteps.shouldRemoveApproval(approval.id, afterRefusal: updated) {
                    if needs[approval.sessionID]?.approval?.id == approval.id {
                        needs[approval.sessionID] = nil
                    }
                    setPendingApprovalFlag(sessionID: approval.sessionID, hasPending: false)
                    removeSameCommandReferences(to: approval.id)
                }
                await refreshLiveSilently()
                return reason.isEmpty ? Copy.Row.changedMeanwhile : reason
            } catch {
                guard pairingGeneration == expectedGeneration, apiClient === client else { return nil }
                await refreshLiveSilently()
                return message(for: error) ?? Copy.Screen.labelCouldnTSendYourDecisionTryAgain
            }
            guard pairingGeneration == expectedGeneration, apiClient === client else { return nil }
            removeSameCommandReferences(to: approval.id)
            await settle(approval)
            return nil
        }
        do {
            if approval.isHook && decision != .reject && !authenticatedHook {
                guard try await FaceCheck.confirmHook(), !Task.isCancelled,
                      pairingGeneration == expectedGeneration, apiClient === client else {
                    return Copy.Row.changedMeanwhile
                }
            }
            try await client.submitDecision(decision, for: approval)
        } catch let error as APIError where error.statusCode == 409 {
            guard pairingGeneration == expectedGeneration, apiClient === client else { return nil }
            if approval.isHook {
                await refreshLiveSilently()
                return Copy.Row.changedMeanwhile
            }
            removeSameCommandReferences(to: approval.id)
            await settle(approval)
            return Copy.Screen.labelAlreadyAnsweredNothingChanged
        } catch {
            guard pairingGeneration == expectedGeneration, apiClient === client else { return nil }
            return message(for: error) ?? Copy.Screen.labelCouldnTSendYourDecisionTryAgain
        }
        guard pairingGeneration == expectedGeneration, apiClient === client else { return nil }
        removeSameCommandReferences(to: approval.id)
        await settle(approval)
        return nil
    }

    func answerQuestionInline(questionID: String, answer: String, sessionID: String) async -> String? {
        let trimmed = answer.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !trimmed.isEmpty, let client = apiClient else { return nil }
        let expectedGeneration = pairingGeneration
        do {
            _ = try await client.submitQuestionAnswer(questionID: questionID, answer: trimmed)
            guard pairingGeneration == expectedGeneration, apiClient === client else { return nil }
            if needs[sessionID]?.question?.id == questionID {
                needs[sessionID] = nil
                setPendingQuestionFlag(sessionID: sessionID, hasPending: false)
            }
            await refreshLiveSilently()
            return nil
        } catch let error as APIError where error.statusCode == 409 {
            guard pairingGeneration == expectedGeneration, apiClient === client else { return nil }
            if needs[sessionID]?.question?.id == questionID {
                needs[sessionID] = nil
                setPendingQuestionFlag(sessionID: sessionID, hasPending: false)
            }
            await refreshLiveSilently()
            return Copy.Row.changedMeanwhile
        } catch {
            guard pairingGeneration == expectedGeneration, apiClient === client else { return nil }
            return message(for: error) ?? Copy.Screen.labelCouldnTSendAnswerTryAgain // words: draft
        }
    }

    func carryOutRowStep(_ step: Work.Step, session: SessionSummary) async -> String? {
        guard let action = step.action, let client = apiClient else { return nil }
        let expectedGeneration = pairingGeneration
        let shown = action == .stop ? nil : session.work
        do {
            let updated: Work?
            if action == .switch || action == .cleanSwitch {
                let agent = step.agentID ?? shown?.offers(action)?.agentID ?? shown?.next?.agentID
                updated = try await client.carryOutStep(
                    action,
                    sessionID: session.id,
                    shown: shown,
                    message: nil,
                    agent: agent,
                    model: step.modelID,
                    clean: action == .cleanSwitch
                )
            } else {
                updated = try await client.carryOut(action, sessionID: session.id, shown: shown)
            }
            if let updated {
                guard pairingGeneration == expectedGeneration, apiClient === client else { return nil }
                applyWork(updated, for: session.id)
            }
            guard pairingGeneration == expectedGeneration, apiClient === client else { return nil }
            await refreshLiveSilently()
            return nil
        } catch APIError.refused(let reason, let updated) {
            guard pairingGeneration == expectedGeneration, apiClient === client else { return nil }
            applyWork(updated, for: session.id)
            await refreshLiveSilently()
            return reason.isEmpty ? Copy.Row.changedMeanwhile : reason
        } catch {
            guard pairingGeneration == expectedGeneration, apiClient === client else { return nil }
            await refreshLiveSilently()
            let fallback = action == .stop
                ? Copy.Screen.labelCouldnTStopSessionTryAgain // words: draft
                : Copy.Screen.labelCouldnTRunThatStepTryAgain // words: draft
            return message(for: error) ?? fallback
        }
    }

    private func settle(_ approval: ApprovalRequest) async {
        if needs[approval.sessionID]?.approval?.id == approval.id {
            needs[approval.sessionID] = nil
            setPendingApprovalFlag(sessionID: approval.sessionID, hasPending: false)
        }
        await refreshLiveSilently()
    }

    // MARK: - Loading a model

    /// True only when a load started via `startLoading` (not `modelsWork` or the Mac) owns `load`.
    var isLegacyLoad: Bool { loadTask != nil && load?.phase == .running }

    /// Loads a model and keeps `load` up to date while it does.
    func startLoading(modelID: String, contextLength: Int, reloading: Bool = false) {
        guard let client = apiClient, load?.phase != .running, modelsWork?.isAnyModelLoading != true else { return }
        let others = models.filter { $0.loaded && $0.id != modelID }.map(\.displayName)
        load = ModelLoad(modelID: modelID, contextLength: contextLength, makesRoom: others)
        isStoppingLoad = false
        loadTask?.cancel()
        loadTask = Task { [weak self] in
            let watch = Task { [weak self] in await self?.watchLoading(client) }
            defer { watch.cancel() }
            do {
                try await self?.loadModel(modelID: modelID, contextLength: contextLength, reloading: reloading)
                guard !Task.isCancelled else { return }
                self?.finishLoading(.done)
            } catch {
                guard let self, !Task.isCancelled else { return }
                // A load that is stopped ends with an error as well.
                self.finishLoading(self.isStoppingLoad ? .stopped : .failed(self.message(for: error) ?? Copy.Screen.labelModelFailedToLoad))
                // Whatever was loaded before is gone now.
                await self.refreshModelsAndStatus()
            }
        }
    }

    private func watchLoading(_ client: APIClient) async {
        while !Task.isCancelled {
            try? await Task.sleep(for: .milliseconds(700))
            await progressReaders.wait()
            guard !Task.isCancelled, load?.phase == .running else { return }
            do {
                let current: APIClient.Loading.Model? = try await client.fetchLoading()
                guard !Task.isCancelled, let current, current.modelID == load?.modelID else { continue }
                load?.canStop = true
                if let progress = ModelLoad.real(current.progress) { load?.progress = progress }
            } catch let error as APIError where error.isUnknownCall {
                return
            } catch {
                continue
            }
        }
    }

    func stopLoading() async {
        guard let client = apiClient, load?.phase == .running else { return }
        if workLoadToken != nil, let modelID = load?.modelID, modelsWork != nil {
            _ = await performModelOffer(.cancelLoad(modelID: modelID))
            return
        }
        isStoppingLoad = true
        guard (try? await client.stopLoading()) == true else {
            isStoppingLoad = false
            return
        }
        finishLoading(.stopped)
    }

    private func finishLoading(_ phase: ModelLoad.Phase) {
        guard load?.phase == .running else { return }
        load?.phase = phase
    }

    func forgetLoad() {
        loadTask?.cancel()
        loadTask = nil
        workLoadToken = nil
        load = nil
    }

    private func syncLoadMirror(status: ServerStatus?) {
        guard loadTask == nil, workLoadToken == nil else { return }
        if let active = status?.model, active.state == .loading {
            if load?.modelID != active.modelID || load?.phase != .running {
                var mirrored = ModelLoad(modelID: active.modelID, contextLength: active.contextLength ?? 0, makesRoom: [])
                mirrored.canStop = true
                load = mirrored
            }
            if let progress = active.progress.flatMap(ModelLoad.real) {
                load?.progress = progress
            }
        } else if let loadingRow = modelsWork?.rows.first(where: { $0.state == .loading }) {
            if load?.modelID != loadingRow.id || load?.phase != .running {
                var mirrored = ModelLoad(modelID: loadingRow.id, contextLength: loadingRow.contextLength ?? 0, makesRoom: [])
                mirrored.canStop = true
                load = mirrored
            }
            if let progress = loadingRow.progress.flatMap(ModelLoad.real) {
                load?.progress = progress
            }
        } else if load?.phase == .running {
            load = nil
        }
    }

    private func applyModelsCatalog(
        _ catalog: ModelsCatalog,
        status: ServerStatus? = nil,
        from client: APIClient,
        generation: Int,
        refreshSettings: Bool
    ) {
        if let status {
            modelsWork?.take(status: status, catalog: catalog)
        } else {
            modelsWork?.take(catalog)
        }
        let fetchedModels = modelsWork?.rows ?? catalog.response.models
        if models != fetchedModels { models = fetchedModels }
        let fetchedPlaces = modelsWork?.listedPlaces ?? catalog.places
        if modelPlaces != fetchedPlaces { modelPlaces = fetchedPlaces }
        if modelEngines != catalog.response.engines { modelEngines = catalog.response.engines }
        if modelEfforts != catalog.modelEfforts { modelEfforts = catalog.modelEfforts }
        isLookingForModels = catalog.response.looking
        hasLoadedModels = true
        syncLoadMirror(status: status ?? serverStatus)
        if catalog.response.engines.isEmpty {
            modelSettingsTask?.cancel()
            modelSettingsTask = nil
            modelSettingsGeneration &+= 1
            modelRunWith = nil
            return
        }
        guard !modelSettingsUnsupported, refreshSettings || modelRunWith == nil else { return }
        modelSettingsTask?.cancel()
        modelSettingsGeneration &+= 1
        let settingsGen = modelSettingsGeneration
        let settingsVersion = modelsWork?.settingsVersion
        modelSettingsTask = Task { [weak self] in
            do {
                let settings = try await client.fetchModelSettings()
                guard let self,
                      !Task.isCancelled,
                      self.pairingGeneration == generation,
                      self.apiClient === client,
                      self.modelSettingsGeneration == settingsGen else { return }
                self.modelRunWith = settings.runWith
                self.modelsWork?.take(settings, ifVersion: settingsVersion)
            } catch let error as APIError where error.statusCode == 404 || error.statusCode == 405 {
                guard let self,
                      self.pairingGeneration == generation,
                      self.apiClient === client,
                      self.modelSettingsGeneration == settingsGen else { return }
                self.modelSettingsUnsupported = true
            } catch {
                // Transient errors retry on the next refresh.
            }
        }
    }

    /// Mirrors background `ModelsWork` updates into `appState.models` so screens reading
    /// `appState.models` directly stay in sync with `modelsWork.rows`.
    private func observeModelsWork(_ work: ModelsWork) {
        modelsWorkObservationID &+= 1
        let observationID = modelsWorkObservationID
        trackModelsWork(work, observationID: observationID)
    }

    private func trackModelsWork(_ work: ModelsWork, observationID: UInt64) {
        withObservationTracking {
            _ = work.rows
            _ = work.listedPlaces
            _ = work.engines
            _ = work.modelEfforts
            _ = work.isLooking
            _ = work.hasLoaded
        } onChange: { [weak self, weak work] in
            Task { @MainActor [weak self, weak work] in
                guard let self, let work,
                      self.modelsWork === work,
                      self.modelsWorkObservationID == observationID else { return }
                self.syncModelsFromWork()
                self.trackModelsWork(work, observationID: observationID)
            }
        }
    }

    func syncModelsFromWork() {
        guard let work = modelsWork, work.hasLoaded else { return }
        let rows = work.rows
        if models != rows { models = rows }
        if modelPlaces != work.listedPlaces { modelPlaces = work.listedPlaces }
        if modelEngines != work.engines { modelEngines = work.engines }
        if modelEfforts != work.modelEfforts { modelEfforts = work.modelEfforts }
        if isLookingForModels != work.isLooking { isLookingForModels = work.isLooking }
        if !hasLoadedModels { hasLoadedModels = true }
        syncLoadMirror(status: serverStatus)
    }

    func take(_ download: ModelDownload) {
        modelsWork?.take(download)
        syncModelsFromWork()
    }

    func refreshModels(again: Bool = false) async {
        guard let work = modelsWork else {
            await refreshModelsAndStatus()
            return
        }
        await work.refresh(again: again)
        syncModelsFromWork()
        await refreshModelsAndStatus()
    }

    @discardableResult
    func performModelOffer(_ offer: ModelsWork.Offer) async -> ModelsWork.Outcome {
        guard let work = modelsWork else { return .failed }
        let expectedGeneration = pairingGeneration
        let client = apiClient
        switch offer {
        case let .load(modelID, contextLength):
            guard !isLegacyLoad, !work.isAnyModelLoading else { return .busy }
            let token = UUID()
            let watchID = UUID()
            workLoadToken = token
            let others = models.filter { $0.loaded && $0.id != modelID }.map(\.displayName)
            var mirrored = ModelLoad(modelID: modelID, contextLength: contextLength, makesRoom: others)
            mirrored.canStop = true
            load = mirrored
            modelLoadWatchTask?.cancel()
            modelLoadWatchID = watchID
            if let client {
                modelLoadWatchTask = Task { [weak self, weak work] in
                    while !Task.isCancelled {
                        try? await Task.sleep(for: .milliseconds(700))
                        await self?.progressReaders.wait()
                        guard !Task.isCancelled,
                              let self, let work,
                              self.pairingGeneration == expectedGeneration,
                              self.apiClient === client,
                              self.modelLoadWatchID == watchID,
                              work.loadingModelID == modelID else { return }
                        do {
                            let current: APIClient.Loading.Model? = try await client.fetchLoading()
                            guard !Task.isCancelled,
                                  self.pairingGeneration == expectedGeneration,
                                  self.apiClient === client,
                                  self.modelLoadWatchID == watchID,
                                  work.loadingModelID == modelID else { return }
                            if let current, current.modelID == modelID {
                                let progress = ModelLoad.real(current.progress)
                                work.take(loading: LoadingModel(
                                    modelID: current.modelID,
                                    progress: progress ?? 0
                                ))
                                if self.workLoadToken == token, let progress {
                                    self.load?.progress = progress
                                }
                                self.syncModelsFromWork()
                            }
                        } catch let error as APIError where error.isUnknownCall {
                            return
                        } catch {
                            continue
                        }
                    }
                }
            }
            let outcome = await work.runOffer(offer)
            if modelLoadWatchID == watchID {
                modelLoadWatchTask?.cancel()
                modelLoadWatchTask = nil
                modelLoadWatchID = nil
            }
            guard pairingGeneration == expectedGeneration, apiClient === client else { return .cancelled }
            if workLoadToken == token {
                workLoadToken = nil
                if loadTask == nil { load = nil }
            }
            if outcome == .succeeded {
                let actual = work.currentLoadedContext(for: modelID)
                if work.rows.contains(where: { $0.id == modelID && $0.state == .loaded }) {
                    loadedContexts.noteLoad(modelID: modelID, actual: actual, wished: contextLength)
                }
            }
            syncModelsFromWork()
            if outcome != .busy {
                await refreshModelsAndStatus()
            }
            return outcome

        case let .cancelLoad(modelID):
            let stopped = await work.cancelLoad(for: modelID)
            guard pairingGeneration == expectedGeneration, apiClient === client else { return .cancelled }
            if stopped {
                if loadTask == nil, load?.modelID == modelID {
                    workLoadToken = nil
                    load = nil
                }
                syncModelsFromWork()
                await refreshModelsAndStatus()
                return .succeeded
            }
            syncModelsFromWork()
            return .failed

        case .unload:
            let outcome = await work.runOffer(offer)
            guard pairingGeneration == expectedGeneration, apiClient === client else { return .cancelled }
            if outcome == .succeeded {
                loadedContexts.noteUnload()
                if loadTask == nil {
                    workLoadToken = nil
                    load = nil
                }
                syncModelsFromWork()
                await refreshModelsAndStatus()
            } else {
                syncModelsFromWork()
            }
            return outcome

        default:
            let outcome = await work.runOffer(offer)
            guard pairingGeneration == expectedGeneration, apiClient === client else { return .cancelled }
            syncModelsFromWork()
            return outcome
        }
    }

    func confirmTrashModel() async {
        guard let work = modelsWork else { return }
        let expectedGeneration = pairingGeneration
        let client = apiClient
        await work.confirmTrash()
        guard pairingGeneration == expectedGeneration, apiClient === client else { return }
        syncModelsFromWork()
        await refreshModelsAndStatus()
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

    func refreshModelsAndStatus() async {
        guard let client = apiClient else { return }
        let expectedGeneration = pairingGeneration
        let epoch = loadedContexts.epoch
        do {
            let (status, fetchedCatalog) = try await patiently {
                async let statusTask = client.fetchStatus()
                async let modelsTask = client.fetchModelsCatalog()
                return try await (statusTask, modelsTask)
            }
            guard !Task.isCancelled,
                  pairingGeneration == expectedGeneration,
                  apiClient === client else { return }
            if loadedContexts.canApply(epoch: epoch) {
                self.serverStatus = status
                self.applyModelsCatalog(fetchedCatalog, status: status, from: client, generation: expectedGeneration, refreshSettings: true)
                self.loadedContexts.applySnapshot(
                    epoch: epoch,
                    status: status,
                    models: fetchedCatalog.response.models,
                    modelsRefreshed: true
                )
            }
            if let work = modelsWork, work.supportsLocalModels || work.hasUnfinishedDownloads {
                await work.refreshDownloads()
                guard !Task.isCancelled,
                      pairingGeneration == expectedGeneration,
                      apiClient === client else { return }
                syncModelsFromWork()
            }
            connectionSucceeded()
        } catch {
            guard pairingGeneration == expectedGeneration, apiClient === client else { return }
            requestFailed(error)
        }
    }

    func createSession(
        title: String? = nil,
        workspacePath: String,
        worker: Worker,
        ownCopy: Bool = false,
        repositories: SessionRepositories = .init(),
        reasoningEffort: ReasoningEffort,
        isFast: Bool = false,
        agentMode: AgentMode = .agent,
        sandboxPolicy: SandboxPolicy = .workspace,
        contextLength: Int = 0,
        autoApprove: Bool,
        firstWords: String? = nil,
        readyID: String? = nil
    ) async throws -> SessionSummary {
        guard let client = apiClient else { throw APIError.notConfigured }
        let expectedGeneration = pairingGeneration
        let start = WithoutProject.start(workspacePath, mode: agentMode, on: serverStatus)
        let req = CreateSessionRequest(
            title: title,
            workspacePath: start.path,
            agentID: worker.agentID,
            ownCopy: ownCopy,
            modelID: worker.modelID,
            reasoningEffort: reasoningEffort,
            agentMode: start.mode,
            sandboxPolicy: sandboxPolicy,
            contextLength: contextLength,
            autoApprove: autoApprove,
            repos: repositories.ids(in: workspacePath),
            placeID: worker.isOnThisMac ? nil : worker.placeID,
            firstWords: firstWords,
            // Not every model has it, and it costs more.
            fast: isFast && worker.fastPrice(agents: agents) != nil,
            readyID: worker.isOnThisMac && !worker.isLocal && serverStatus?.startsAgentsEarly == true ? readyID : nil
        )
        let created = try await client.createSession(req, bypassDefault: startMode == .bypass ? bypassDefault : nil)
        guard pairingGeneration == expectedGeneration, apiClient === client else {
            throw CancellationError()
        }
        savedCount += 1
        lastMode = lastMode.remembered(after: start.mode, in: start.path)
        confirmedSessions.removeAll { $0.id == created.id }
        confirmedSessions.insert(created, at: 0)
        applyConfirmedSessions()
        return created
    }

    func updateSession(
        id: String,
        title: String? = nil,
        worker: Worker? = nil,
        fast: Bool? = nil,
        reasoningEffort: ReasoningEffort? = nil,
        agentMode: AgentMode? = nil,
        sandboxPolicy: SandboxPolicy? = nil,
        contextLength: Int? = nil,
        autoApprove: Bool? = nil,
        workspacePath: String? = nil,
        currentPlaceID: String? = nil,
        pinned: Bool? = nil,
        later: String? = nil,
        archived: Bool? = nil
    ) async throws -> SessionSummary {
        guard let client = apiClient else { throw APIError.notConfigured }
        if let worker,
           !PlacesScreenState.allowsSessionWorkerUpdate(
               explicitPlaceID: currentPlaceID,
               knownSession: sessions.first(where: { $0.id == id }),
               requestedPlaceID: worker.placeID
           ) {
            throw APIError.serverError(statusCode: 400, message: Copy.Places.switchPlaceInMove)
        }
        let expectedGeneration = pairingGeneration
        let deleteGen = deleteGenerations[id, default: 0]
        let priorFolder = session(id: id)?.workspacePath
        let req = UpdateSessionRequest(
            title: title,
            agentID: worker?.agentID,
            modelID: worker?.modelID,
            fast: fast, reasoningEffort: reasoningEffort,
            agentMode: agentMode,
            sandboxPolicy: sandboxPolicy,
            contextLength: contextLength,
            autoApprove: autoApprove,
            workspacePath: workspacePath,
            pinned: pinned,
            later: later,
            archived: archived
        )
        let updated = try await client.updateSession(id: id, request: req)
        guard pairingGeneration == expectedGeneration, apiClient === client else {
            throw CancellationError()
        }
        guard deleteGenerations[id, default: 0] == deleteGen else {
            return updated
        }
        if workspacePath != nil, let priorFolder, priorFolder != updated.workspacePath {
            let displaced = listUndo.push(sessionID: id, title: updated.title, action: .folder(previous: priorFolder))
            applyDeleteNotices(displaced)
            scheduleUndoExpiry()
        }
        if let agentMode, updated.agentMode == agentMode {
            lastMode = lastMode.remembered(after: agentMode, in: updated.workspacePath)
        }
        upsertLocalSession(updated)
        return updated
    }

    /// The folder of its own becomes a project, and the conversation stays in it.
    func makeProject(of id: String) async throws -> SessionSummary {
        guard let client = apiClient else { throw APIError.notConfigured }
        let generation = pairingGeneration, deletions = deleteGenerations[id, default: 0]
        let updated = try await client.makeProject(of: id)
        guard pairingGeneration == generation, apiClient === client else { throw CancellationError() }
        if deleteGenerations[id, default: 0] == deletions { upsertLocalSession(updated) }
        await refreshProjects()
        return updated
    }

    // MARK: - List order, organization, and undo

    func setListOrder(_ order: ListOrder) {
        guard listOrder != order else { return }
        listOrder = order
        defaults.set(order.rawValue, forKey: Key.listOrder)
        if hasLoadedSessions { saveLaunchList() }
    }

    func session(id: String) -> SessionSummary? {
        sessions.first(where: { $0.id == id })
            ?? cachedSessions[id]
            ?? archivedSessions.first(where: { $0.id == id })
    }

    var allKnownSessions: [SessionSummary] {
        var seen = Set<String>()
        var combined: [SessionSummary] = []
        let sortedCached = cachedSessions.values.sorted {
            (($0.archivedAt ?? $0.updatedAt), $0.id) > (($1.archivedAt ?? $1.updatedAt), $1.id)
        }
        for item in sessions + archivedSessions + sortedCached where seen.insert(item.id).inserted {
            combined.append(item)
        }
        return combined
    }

    func cacheSession(_ summary: SessionSummary) {
        cachedSessions[summary.id] = summary
    }

    func loadArchivedSessions(reset: Bool = true) async {
        guard supportsOrganization, let client = apiClient else { return }
        if isLoadingArchived && !reset { return }
        let expectedGeneration = pairingGeneration
        archivedGeneration &+= 1
        let requestGen = archivedGeneration
        let startedSavedCount = savedCount
        let offset = reset ? 0 : archivedSessions.count
        isLoadingArchived = true
        archivedError = nil
        defer {
            if archivedGeneration == requestGen, pairingGeneration == expectedGeneration {
                isLoadingArchived = false
            }
        }
        do {
            let reply = try await client.fetchSessionsList(
                archivedOnly: true,
                limit: Self.archivedPageSize,
                offset: offset
            )
            guard !Task.isCancelled,
                  pairingGeneration == expectedGeneration,
                  apiClient === client,
                  archivedGeneration == requestGen else {
                return
            }
            if reset {
                archivedSessions = reply.sessions
            } else {
                var seen = Set(archivedSessions.map(\.id))
                for item in reply.sessions where seen.insert(item.id).inserted {
                    archivedSessions.append(item)
                }
            }
            for item in reply.sessions {
                cachedSessions[item.id] = item
            }
            if savedCount == startedSavedCount, let count = reply.archivedCount {
                archivedCount = count
            }
            archivedHasMore = reply.hasMore ?? false
            hasLoadedArchived = true
            archivedError = nil
        } catch {
            guard !error.isCancellation,
                  pairingGeneration == expectedGeneration,
                  apiClient === client,
                  archivedGeneration == requestGen else {
                return
            }
            archivedError = message(for: error)
        }
    }

    func organize(_ project: ProjectRow, _ move: ProjectMove) async {
        guard project.canOrganize, let service = apiClient else { return }
        do {
            _ = try await service.changeProject(move.change, path: project.path)
            guard apiClient === service else { return }
            let displaced = listUndo.push(sessionID: project.path, title: project.name, action: .project(move))
            applyDeleteNotices(displaced)
            scheduleUndoExpiry()
            await refreshProjects()
        } catch {
            guard apiClient === service else { return }
            lastError = message(for: error)
        }
    }

    func setPinned(_ id: String, _ pinned: Bool, now: Date = Date()) {
        guard supportsOrganization, let current = session(id: id) else { return }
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
        guard supportsOrganization, let current = session(id: id), !current.isArchived else { return }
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
        guard supportsOrganization, let current = session(id: id) else { return }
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
        guard let client = apiClient else {
            if let undoToken, listUndo.current?.token == undoToken, !listUndo.isUndoing {
                undoExpiryTask?.cancel()
                undoExpiryTask = nil
                _ = listUndo.dismiss()
            }
            return
        }
        let expectedGeneration = pairingGeneration
        let deleteGen = deleteGenerations[id, default: 0]
        let token = pendingOrgChanges[id, default: PendingChanges()].add(change)
        applyConfirmedSessions()
        let earlier = orgSaving[id]
        let task = Task { [weak self] in
            await earlier?.value
            guard let self else { return }
            defer {
                if self.pairingGeneration == expectedGeneration, self.apiClient === client {
                    self.pendingOrgChanges[id]?.remove(token)
                    if self.pendingOrgChanges[id]?.isEmpty == true {
                        self.pendingOrgChanges[id] = nil
                        self.orgSaving[id] = nil
                    }
                    self.applyConfirmedSessions()
                }
            }
            do {
                let req = UpdateSessionRequest(
                    title: nil,
                    agentID: nil,
                    modelID: nil,
                    reasoningEffort: nil,
                    agentMode: nil,
                    sandboxPolicy: nil,
                    contextLength: nil,
                    autoApprove: nil,
                    workspacePath: nil,
                    pinned: change.pinned,
                    later: change.later,
                    archived: change.archived
                )
                let updated = try await client.updateSession(id: id, request: req)
                guard self.pairingGeneration == expectedGeneration, self.apiClient === client else { return }
                self.pendingOrgChanges[id]?.remove(token)
                guard self.deleteGenerations[id, default: 0] == deleteGen else { return }
                self.savedCount += 1
                self.clearRequestError()
                self.upsertLocalSession(updated)
            } catch {
                guard self.pairingGeneration == expectedGeneration, self.apiClient === client else { return }
                guard self.deleteGenerations[id, default: 0] == deleteGen else { return }
                if let undoToken, self.listUndo.current?.token == undoToken, !self.listUndo.isUndoing {
                    self.undoExpiryTask?.cancel()
                    self.undoExpiryTask = nil
                    _ = self.listUndo.dismiss()
                }
                self.requestFailed(error)
            }
        }
        orgSaving[id] = task
    }

    func deleteSession(id: String, now: Date = Date()) async {
        guard let client = apiClient, !deleting.contains(id) else { return }
        let expectedGeneration = pairingGeneration
        let snapshot = session(id: id)
        deleting.insert(id)
        applyConfirmedSessions()
        await orgSaving[id]?.value
        guard pairingGeneration == expectedGeneration, apiClient === client else {
            deleting.remove(id)
            return
        }
        let latestSnapshot = cachedSessions[id] ?? confirmedSessions.first(where: { $0.id == id }) ?? snapshot
        do {
            let answer = try await client.deleteSession(id: id, undo: supportsOrganization)
            guard pairingGeneration == expectedGeneration, apiClient === client else { return }
            applyDeleteResponse(answer, for: id, snapshot: latestSnapshot, now: now)
            deleting.remove(id)
            applyConfirmedSessions()
            syncProjectMerges()
            syncNotificationsFromSessions(reconcileDelivered: true)
        } catch {
            guard pairingGeneration == expectedGeneration, apiClient === client else { return }
            deleting.remove(id)
            applyConfirmedSessions()
            requestFailed(error)
        }
    }

    private func applyDeleteResponse(_ answer: DeleteSessionResponse, for id: String, snapshot: SessionSummary?, now: Date) {
        guard answer.deleted else {
            if let kept = answer.kept { showDeleteKept(kept) }
            if let note = answer.note { news = note }
            return
        }
        MessageDrafts.shared.put(id, "")
        savedCount += 1
        deleteGenerations[id, default: 0] += 1
        let wasArchived = (cachedSessions[id]?.isArchived == true || snapshot?.isArchived == true)
            && !confirmedSessions.contains(where: { $0.id == id })
        confirmedSessions.removeAll { $0.id == id }
        cachedSessions.removeValue(forKey: id)
        archivedSessions.removeAll { $0.id == id }
        if wasArchived, let count = archivedCount {
            archivedCount = max(0, count - 1)
        }
        if let rawUntil = answer.undoUntil, let deadline = TimestampFormatter.parse(rawUntil) {
            let displaced = listUndo.push(
                sessionID: id,
                title: snapshot?.title ?? Copy.Screen.labelThisSession,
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

    /// Merges late `kept`/`note` fields from a helper `session_purged` event into the active undo
    /// entry, or displays them immediately when the undo window no longer holds that session.
    func applySessionPurged(sessionID: String, kept: String?, note: String?) {
        launchStore.forget(sessionID)
        if launchList?.rows.contains(where: { $0.id == sessionID }) == true { launchList = nil }
        listUndo.updateDeleteNotice(sessionID: sessionID, kept: kept, note: note)
        let isHeld = listUndo.current?.sessionID == sessionID || undoingSessionIDs[sessionID, default: 0] > 0
        if !isHeld && session(id: sessionID) == nil {
            if let kept { showDeleteKept(kept) }
            if let note { news = note }
        }
    }

    func undoLastListAction(at now: Date = Date()) async {
        guard let entry = listUndo.beginUndo(at: now) else { return }
        undoExpiryTask?.cancel()
        undoExpiryTask = nil
        undoingSessionIDs[entry.sessionID, default: 0] += 1
        let expectedGeneration = pairingGeneration
        defer {
            if pairingGeneration == expectedGeneration {
                let remaining = undoingSessionIDs[entry.sessionID, default: 1] - 1
                undoingSessionIDs[entry.sessionID] = remaining > 0 ? remaining : nil
            }
        }
        guard let client = apiClient else {
            handleUndoFailure(entry.token, error: APIError.networkError(Copy.List.couldNotUndo))
            return
        }
        let change: SessionChanges?
        switch entry.action {
        case let .project(move):
            guard let service = apiClient else {
                handleUndoFailure(entry.token, error: APIError.notConfigured)
                return
            }
            do {
                _ = try await service.changeProject(move.inverse.change, path: entry.sessionID)
                guard apiClient === service else { return }
                listUndo.finishUndo(entry.token)
                await refreshProjects()
            } catch {
                guard apiClient === service else { return }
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
        if let change {
            let deleteGen = deleteGenerations[entry.sessionID, default: 0]
            let token = pendingOrgChanges[entry.sessionID, default: PendingChanges()].add(change)
            applyConfirmedSessions()
            let earlier = orgSaving[entry.sessionID]
            let task = Task { [weak self] in
                await earlier?.value
                guard let self else { return }
                defer {
                    if self.pairingGeneration == expectedGeneration, self.apiClient === client {
                        self.pendingOrgChanges[entry.sessionID]?.remove(token)
                        if self.pendingOrgChanges[entry.sessionID]?.isEmpty == true {
                            self.pendingOrgChanges[entry.sessionID] = nil
                            self.orgSaving[entry.sessionID] = nil
                        }
                        self.applyConfirmedSessions()
                    }
                }
                do {
                    let req = UpdateSessionRequest(
                        title: nil,
                        agentID: nil,
                        modelID: nil,
                        reasoningEffort: nil,
                        agentMode: nil,
                        sandboxPolicy: nil,
                        contextLength: nil,
                        autoApprove: nil,
                        workspacePath: change.folder,
                        pinned: change.pinned,
                        later: change.later,
                        archived: change.archived
                    )
                    let updated = try await client.updateSession(id: entry.sessionID, request: req)
                    guard self.pairingGeneration == expectedGeneration, self.apiClient === client else { return }
                    self.pendingOrgChanges[entry.sessionID]?.remove(token)
                    if self.deleteGenerations[entry.sessionID, default: 0] == deleteGen {
                        self.savedCount += 1
                        self.clearRequestError()
                        self.upsertLocalSession(updated)
                    }
                    self.listUndo.finishUndo(entry.token)
                } catch {
                    guard self.pairingGeneration == expectedGeneration, self.apiClient === client else { return }
                    if self.deleteGenerations[entry.sessionID, default: 0] == deleteGen {
                        self.handleUndoFailure(entry.token, error: error)
                    } else {
                        self.listUndo.finishUndo(entry.token)
                    }
                }
            }
            orgSaving[entry.sessionID] = task
            await task.value
        } else {
            do {
                let restored = try await client.undoDeleteSession(id: entry.sessionID)
                guard pairingGeneration == expectedGeneration, apiClient === client else { return }
                savedCount += 1
                clearRequestError()
                if restored.isArchived {
                    let isNewToCache = cachedSessions[restored.id] == nil
                    cachedSessions[restored.id] = restored
                    if hasLoadedArchived || !archivedSessions.isEmpty {
                        upsertArchivedSession(restored)
                    }
                    if isNewToCache, let count = archivedCount { archivedCount = count + 1 }
                } else {
                    upsertLocalSession(restored)
                }
                listUndo.finishUndo(entry.token)
                await refreshLiveSilently()
            } catch {
                guard pairingGeneration == expectedGeneration, apiClient === client else { return }
                handleUndoFailure(entry.token, error: error)
            }
        }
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

    private func handleUndoFailure(_ token: Int, error: Error) {
        if let displaced = listUndo.failUndo(token) {
            applyDeleteNotices([displaced])
            return
        }
        if !error.isCancellation {
            lastError = message(for: error) ?? Copy.List.couldNotUndo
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
        lastError = kept
    }

    private func clearRequestError() {
        if let kept = deleteKeptNotice, lastError == kept {
            return
        }
        deleteKeptNotice = nil
        lastError = nil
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

    private func resetOrganizationState() {
        undoExpiryTask?.cancel()
        undoExpiryTask = nil
        listUndo = ListUndo()
        undoingSessionIDs = [:]
        pendingOrgChanges = [:]
        orgSaving = [:]
        deleting = []
        deleteGenerations = [:]
        deleteKeptNotice = nil
        savedCount = 0
        archivedCount = nil
        archivedSessions = []
        archivedHasMore = false
        isLoadingArchived = false
        hasLoadedArchived = false
        archivedError = nil
        archivedGeneration &+= 1
        cachedSessions = [:]
    }

    private func applySessionsSnapshot(_ reply: SessionsResponse, startedSavedCount: Int) {
        guard startedSavedCount == savedCount else { return }
        let first = !hasLoadedSessions
        hasLoadedSessions = true
        launchList = nil
        let new = reply.sessions
        let newIDs = Set(new.map(\.id))
        MessageDrafts.shared.reconcile(newIDs, archived: reply.archivedCount, client: apiClient)
        if deviceRights == .all { Outbox.shared.connected(apiClient) }
        for session in confirmedSessions where !newIDs.contains(session.id) {
            if let pending = pendingOrgChanges[session.id]?.applied(to: session), pending.isArchived {
                cachedSessions[session.id] = pending
            } else if session.isArchived {
                cachedSessions[session.id] = session
            }
        }
        for id in newIDs {
            cachedSessions.removeValue(forKey: id)
            archivedSessions.removeAll { $0.id == id }
        }
        if reply.archivedCount == nil {
            if !cachedSessions.isEmpty { cachedSessions = [:] }
            if !archivedSessions.isEmpty { archivedSessions = [] }
            if archivedHasMore { archivedHasMore = false }
            if hasLoadedArchived { hasLoadedArchived = false }
            if archivedError != nil { archivedError = nil }
        } else if reply.archivedCount == 0 {
            let kept = cachedSessions.filter { pendingOrgChanges[$0.key] != nil }
            if kept != cachedSessions { cachedSessions = kept }
            if !archivedSessions.isEmpty { archivedSessions = [] }
            if archivedHasMore { archivedHasMore = false }
        }
        if archivedCount != reply.archivedCount {
            archivedCount = reply.archivedCount
        }
        confirmedSessions = new
        applyConfirmedSessions()
        if first { saveLaunchList() }
    }

    private func applyConfirmedSessions() {
        let activeIDs = Set(confirmedSessions.map(\.id))
        let unarchiving = cachedSessions.values.filter { cached in
            !activeIDs.contains(cached.id)
                && !deleting.contains(cached.id)
                && pendingOrgChanges[cached.id]?.applied(to: cached).isArchived == false
        }
        let shown = (confirmedSessions + unarchiving)
            .filter { !deleting.contains($0.id) }
            .map { pendingOrgChanges[$0.id]?.applied(to: $0) ?? $0 }
        if sessions != shown {
            #if os(iOS)
            if hasLoadedSessions, UIAccessibility.isVoiceOverRunning, UIApplication.shared.applicationState == .active,
               let id = activeSessionID, let work = shown.first(where: { $0.id == id })?.work,
               let line = work.announcement(after: sessions.first(where: { $0.id == id })?.work) {
                AccessibilityNotification.Announcement(line).post()
            }
            #endif
            sessions = shown
            if hasLoadedSessions { saveLaunchList() }
        }
    }

    private func saveLaunchList() {
        guard let serverID = connectionConfig?.serverID else { return }
        launchStore.save(LaunchList(serverID: serverID, groups: sessionGroups))
    }

    private func upsertArchivedSession(_ summary: SessionSummary) {
        if let idx = archivedSessions.firstIndex(where: { $0.id == summary.id }) {
            archivedSessions[idx] = summary
        } else {
            archivedSessions.insert(summary, at: 0)
        }
        archivedSessions.sort {
            (($0.archivedAt ?? $0.updatedAt), $0.id) > (($1.archivedAt ?? $1.updatedAt), $1.id)
        }
    }

    private func applyWork(_ work: Work, for sessionID: String) {
        if let idx = confirmedSessions.firstIndex(where: { $0.id == sessionID }) {
            guard confirmedSessions[idx].work != work else { return }
            confirmedSessions[idx].work = work
            savedCount += 1
            applyConfirmedSessions()
            syncNotificationsFromSessions(reconcileDelivered: true)
        } else if var cached = cachedSessions[sessionID], cached.work != work {
            cached.work = work
            cachedSessions[sessionID] = cached
            if let idx = archivedSessions.firstIndex(where: { $0.id == sessionID }) {
                archivedSessions[idx] = cached
            }
        }
    }

    func loadModel(modelID: String, contextLength: Int = 0, reloading: Bool = false) async throws {
        guard let client = apiClient else { throw APIError.notConfigured }
        let expectedGeneration = pairingGeneration
        isSwitchingModel = true
        defer { isSwitchingModel = false }
        if reloading, ContextChooserModel.shouldUnloadBeforeReload(
            chosen: contextLength,
            loaded: loadedContext(of: modelID),
            most: models.first { $0.id == modelID }?.contextMax
        ) {
            _ = try await client.unloadModels()
            guard pairingGeneration == expectedGeneration, apiClient === client else {
                throw CancellationError()
            }
            loadedContexts.noteUnload()
        }
        let answer = try await client.loadModel(modelID: modelID, contextLength: contextLength)
        guard pairingGeneration == expectedGeneration, apiClient === client else {
            throw CancellationError()
        }
        loadedContexts.noteLoad(modelID: modelID, actual: answer.contextLength, wished: contextLength)
        await refreshModelsAndStatus()
    }

    func unloadModels() async throws {
        guard let client = apiClient else { throw APIError.notConfigured }
        if let work = modelsWork {
            let loadedID = work.now?.state == .loaded
                ? work.now?.modelID
                : work.rows.first(where: { $0.state == .loaded })?.id
            if let loadedID, work.isBusy(loadedID) {
                throw APIError.serverError(statusCode: 409, message: Copy.Models.busy)
            }
        }
        let expectedGeneration = pairingGeneration
        isSwitchingModel = true
        defer { isSwitchingModel = false }
        _ = try await client.unloadModels()
        guard pairingGeneration == expectedGeneration, apiClient === client else {
            throw CancellationError()
        }
        loadedContexts.noteUnload()
        modelsWork?.clearNow()
        syncModelsFromWork()
        await refreshModelsAndStatus()
    }

    func upsertLocalSession(_ summary: SessionSummary) {
        let shouldSync: Bool
        if summary.isArchived {
            let wasInConfirmed = confirmedSessions.contains { $0.id == summary.id }
            confirmedSessions.removeAll { $0.id == summary.id }
            let wasInCache = cachedSessions[summary.id]?.isArchived == true
            cachedSessions[summary.id] = summary
            if hasLoadedArchived || !archivedSessions.isEmpty {
                upsertArchivedSession(summary)
            }
            if wasInConfirmed && !wasInCache, let count = archivedCount {
                archivedCount = count + 1
            }
            shouldSync = wasInConfirmed
        } else {
            let wasArchived = cachedSessions.removeValue(forKey: summary.id)?.isArchived == true
            archivedSessions.removeAll { $0.id == summary.id }
            if let idx = confirmedSessions.firstIndex(where: { $0.id == summary.id }) {
                let previous = confirmedSessions[idx]
                confirmedSessions[idx] = summary
                shouldSync = NotificationReconciler.shouldSync(old: previous, new: summary)
            } else {
                confirmedSessions.insert(summary, at: 0)
                shouldSync = true
            }
            if wasArchived, let count = archivedCount {
                archivedCount = max(0, count - 1)
            }
        }
        applyConfirmedSessions()
        if shouldSync {
            needsReconcileDelivered = true
            syncNotificationsFromSessions(reconcileDelivered: true)
        }
        syncProjectMerges()
    }

    func setPendingApprovalFlag(sessionID: String, hasPending: Bool) {
        var didChange = false
        if let idx = confirmedSessions.firstIndex(where: { $0.id == sessionID }),
           confirmedSessions[idx].hasPendingApproval != hasPending {
            confirmedSessions[idx].hasPendingApproval = hasPending
            didChange = true
        }
        if let idx = sessions.firstIndex(where: { $0.id == sessionID }),
           sessions[idx].hasPendingApproval != hasPending {
            sessions[idx].hasPendingApproval = hasPending
            didChange = true
        }
        guard didChange else { return }
        needsReconcileDelivered = true
        syncNotificationsFromSessions(reconcileDelivered: true)
    }

    func setPendingQuestionFlag(sessionID: String, hasPending: Bool) {
        var didChange = false
        if let idx = confirmedSessions.firstIndex(where: { $0.id == sessionID }),
           confirmedSessions[idx].hasPendingQuestion != hasPending {
            confirmedSessions[idx].hasPendingQuestion = hasPending
            didChange = true
        }
        if let idx = sessions.firstIndex(where: { $0.id == sessionID }),
           sessions[idx].hasPendingQuestion != hasPending {
            sessions[idx].hasPendingQuestion = hasPending
            didChange = true
        }
        guard didChange else { return }
        needsReconcileDelivered = true
        syncNotificationsFromSessions(reconcileDelivered: true)
    }

    /// Kept in step with an open conversation, which hears of it first.
    func setNeed(_ need: SessionNeed?, sessionID: String) {
        if needs[sessionID] != need { needs[sessionID] = need }
    }

    // MARK: - Notifications, Live Activity, and Presence

    var currentActiveSessionID: String? { activeSessionID }

    var closedAppPushStatus: PushClosedAppStatus {
        PushClosedAppStatus.resolve(
            choice: notificationChoice,
            isUnsupported: pushUnsupported,
            hasAPNSToken: apnsToken != nil && registeredAPNSToken == apnsToken,
            response: pushStatus,
            serverStatus: serverStatus,
            lastError: pushError
        )
    }

    func setActiveSessionID(_ sessionID: String?) {
        guard activeSessionID != sessionID else { return }
        activeSessionID = sessionID
        if isAppActive, isPaired {
            reportPresence(active: true, sessionID: sessionID)
        }
    }

    func setNotificationChoice(_ choice: NotificationChoice) {
        guard notificationChoice != choice else { return }
        notificationChoiceGeneration &+= 1
        let expectedChoiceGeneration = notificationChoiceGeneration
        notificationChoiceTask?.cancel()
        notificationChoice = choice
        pushPrefs.choice = choice
        pushError = nil
        updateBadge()
        if choice == .off {
            lastLiveState = nil
            notificationChoiceTask = Task { [weak self] in
                guard let self else { return }
                await self.scheduleLiveActivityEnd(expectedChoiceGeneration: expectedChoiceGeneration)
                guard !Task.isCancelled,
                      self.notificationChoiceGeneration == expectedChoiceGeneration,
                      self.notificationChoice == .off else {
                    return
                }
                await self.scheduleClearPush()
            }
        } else {
            notificationChoiceTask = Task { [weak self] in
                guard let self else { return }
                await self.refreshNotificationPermission()
                guard !Task.isCancelled,
                      self.notificationChoiceGeneration == expectedChoiceGeneration,
                      self.notificationChoice != .off else {
                    return
                }
                if self.notificationPermission == .notDetermined {
                    _ = await self.requestNotificationPermission()
                } else {
                    #if os(iOS)
                    if self.notificationPermission == .authorized, self.isPaired {
                        UIApplication.shared.registerForRemoteNotifications()
                    }
                    #endif
                    await self.syncPushRegistration(fullSnapshot: true)
                }
                guard !Task.isCancelled,
                      self.notificationChoiceGeneration == expectedChoiceGeneration,
                      self.notificationChoice != .off else {
                    return
                }
                self.syncNotificationsFromSessions(reconcileDelivered: false)
            }
        }
    }

    func refreshNotificationPermission() async {
        #if os(iOS)
        let settings = await UNUserNotificationCenter.current().notificationSettings()
        guard !Task.isCancelled else { return }
        let next: NotificationPermissionState
        switch settings.authorizationStatus {
        case .notDetermined: next = .notDetermined
        case .denied: next = .denied
        case .authorized, .provisional, .ephemeral: next = .authorized
        @unknown default: next = .unknown
        }
        if notificationPermission != next {
            notificationPermission = next
        }
        if next == .authorized, isPaired, notificationChoice != .off {
            UIApplication.shared.registerForRemoteNotifications()
        }
        #endif
    }

    func requestNotificationPermission() async -> Bool {
        guard isPaired, notificationChoice != .off else { return false }
        #if os(iOS)
        let granted = (try? await UNUserNotificationCenter.current().requestAuthorization(options: [.alert, .sound, .badge])) ?? false
        guard !Task.isCancelled else { return granted }
        await refreshNotificationPermission()
        guard !Task.isCancelled, isPaired, notificationChoice != .off else { return granted }
        if granted {
            UIApplication.shared.registerForRemoteNotifications()
            await syncPushRegistration(fullSnapshot: true)
        }
        return granted
        #else
        return false
        #endif
    }

    func requestNotificationPermissionIfNeededForFirstMessage() {
        guard isPaired, notificationChoice != .off, !pushPrefs.hasAskedOnFirstMessage else { return }
        let expectedChoiceGeneration = notificationChoiceGeneration
        Task {
            await refreshNotificationPermission()
            guard !Task.isCancelled,
                  notificationChoiceGeneration == expectedChoiceGeneration,
                  notificationPermission == .notDetermined,
                  !pushPrefs.hasAskedOnFirstMessage,
                  isPaired,
                  notificationChoice != .off else {
                return
            }
            pushPrefs.hasAskedOnFirstMessage = true
            _ = await requestNotificationPermission()
        }
    }

    func retryPushRegistration() async {
        pushError = nil
        pushUnsupported = false
        await syncPushRegistration(fullSnapshot: true)
    }

    func didReceiveAPNsToken(_ token: String) {
        let clean = token.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !clean.isEmpty else { return }
        guard apnsToken != clean || registeredAPNSToken != clean || pushStatus == nil else { return }
        apnsToken = clean
        guard isPaired, notificationChoice != .off, !pushUnsupported else { return }
        schedulePushSync(fullSnapshot: true, apns: .set(clean))
    }

    func didReceiveLiveActivityToken(_ token: String?) {
        let clean = token?.trimmingCharacters(in: .whitespacesAndNewlines)
        let normalized = (clean?.isEmpty == false) ? clean : nil
        guard liveActivityToken != normalized else { return }
        liveActivityToken = normalized
        guard isPaired, notificationChoice != .off, !pushUnsupported else { return }
        schedulePushSync(fullSnapshot: false, live: normalized.map(PushTokenChange.set) ?? .clear)
    }

    func didReceiveLiveActivityStartToken(_ token: String?) {
        let clean = token?.trimmingCharacters(in: .whitespacesAndNewlines)
        let normalized = (clean?.isEmpty == false) ? clean : nil
        guard liveActivityStartToken != normalized else { return }
        liveActivityStartToken = normalized
        guard isPaired, notificationChoice != .off, !pushUnsupported else { return }
        schedulePushSync(fullSnapshot: false, start: normalized.map(PushTokenChange.set) ?? .clear)
    }

    func handleSilentPush(_ payload: PushPayload) async {
        #if os(iOS)
        let updatedSnapshot = NotificationDecrypter.updateGlanceSnapshot(
            for: NotificationDecrypter.makeResult(from: payload)
        )
        if let badge = payload.badge {
            let applied = notificationChoice == .off ? 0 : NotificationPolicy.badgeCount(needsYou: badge)
            try? await UNUserNotificationCenter.current().setBadgeCount(applied)
        }
        if !payload.dismissIDs.isEmpty {
            await PushDelegate.sweepDelivered(matching: payload.dismissIDs)
        }
        var refreshedLive = false
        if payload.kind == .clear {
            refreshedLive = await refreshGlanceFromMacForSilentPush()
        }
        if updatedSnapshot != nil || refreshedLive {
            WidgetCenter.shared.reloadAllTimelines()
        }
        #endif
        guard notificationChoice != .off else { return }
        #if os(iOS)
        let current = lastLiveState ?? PushDelegate.currentActivityState()
        #else
        let current = lastLiveState
        #endif
        guard payload.live != nil || (payload.kind == .clear && current != nil) else { return }
        let next = NotificationPolicy.reduce(current: current, payload: payload)
        lastLiveState = next
        await scheduleLiveActivitySync(with: next, expectedChoiceGeneration: notificationChoiceGeneration)
    }

    #if os(iOS)
    private func syncGlanceAndSpotlight() {
        SpotlightIndex.update(sessions: sessions)
        if glanceUnsupported {
            saveFallbackGlanceSnapshot(supportsPinLater: lastSupportsPinLater)
            return
        }
        guard glanceRefreshTask == nil else { return }
        glanceRefreshTask = Task { [weak self] in
            defer { self?.glanceRefreshTask = nil }
            await self?.refreshGlanceSnapshot()
        }
    }

    private func saveFallbackGlanceSnapshot(supportsPinLater: Bool) {
        let store = GlanceSnapshotStore()
        let next = GlanceSnapshotBuilder.fromSessions(sessions, supportsPinLater: supportsPinLater)
        let didChange = GlanceSnapshotCoordinator.withLock { () -> Bool in
            let changed = GlanceSnapshotCoordinator.hasVisibleChange(from: store.load(), to: next)
            store.save(next)
            return changed
        }
        if didChange {
            WidgetCenter.shared.reloadAllTimelines()
        }
    }

    func refreshGlanceSnapshot() async {
        guard let client = apiClient else { return }
        let expectedGeneration = pairingGeneration
        do {
            let result = try await client.fetchGlanceExact()
            guard !Task.isCancelled, pairingGeneration == expectedGeneration, apiClient === client else { return }
            let snapshot: GlanceSnapshot
            switch result {
            case let .loaded(live):
                glanceUnsupported = false
                lastSupportsPinLater = live.supportsPinLater
                agentWidgets = live.widgets
                snapshot = live
            case let .unsupported(fallback):
                glanceUnsupported = true
                lastSupportsPinLater = fallback.supportsPinLater
                snapshot = fallback
            }
            let store = GlanceSnapshotStore()
            let didChange = GlanceSnapshotCoordinator.withLock { () -> Bool in
                let changed = GlanceSnapshotCoordinator.hasVisibleChange(from: store.load(), to: snapshot)
                store.save(snapshot)
                return changed
            }
            if didChange {
                WidgetCenter.shared.reloadAllTimelines()
            }
        } catch {
            // Keep the previous snapshot timestamp intact when /api/glance fails transiently.
            return
        }
    }

    private func refreshGlanceFromMacForSilentPush() async -> Bool {
        if let client = apiClient {
            let expectedGeneration = pairingGeneration
            if let live = try? await client.fetchGlanceSnapshot(timeout: 5),
               !Task.isCancelled,
               pairingGeneration == expectedGeneration,
               apiClient === client {
                GlanceSnapshotCoordinator.save(live)
                return true
            }
        }
        let widgetClient = WidgetClient(
            credentialsStore: WidgetConnectionStore.shared,
            snapshotStore: nil,
            timeout: 5
        )
        guard let live = try? await widgetClient.fetchGlance() else {
            return false
        }
        GlanceSnapshotCoordinator.save(live)
        return true
    }

    func refreshAgentWidgets() async {
        guard let client = apiClient else { return }
        let expectedGeneration = pairingGeneration
        do {
            let result = try await client.fetchWidgetsExact()
            guard !Task.isCancelled, pairingGeneration == expectedGeneration, apiClient === client else { return }
            switch result {
            case let .loaded(widgets):
                widgetsUnsupported = false
                agentWidgets = widgets
                let store = GlanceSnapshotStore()
                GlanceSnapshotCoordinator.withLock {
                    guard var snapshot = store.load() else { return }
                    snapshot.widgets = widgets
                    store.save(snapshot)
                }
                WidgetCenter.shared.reloadAllTimelines()
            case .unsupported:
                widgetsUnsupported = true
                agentWidgets = []
            }
        } catch {
            return
        }
    }

    func removeAgentWidget(slot: String) async -> String? {
        guard let client = apiClient else { return GlanceCopy.removeFailed }
        let expectedGeneration = pairingGeneration
        do {
            _ = try await client.deleteAgentWidget(slot: slot)
            guard pairingGeneration == expectedGeneration, apiClient === client else { return nil }
            agentWidgets.removeAll { $0.slot == slot }
            let store = GlanceSnapshotStore()
            GlanceSnapshotCoordinator.withLock {
                guard var snapshot = store.load() else { return }
                snapshot.widgets.removeAll { $0.slot == slot }
                store.save(snapshot)
            }
            WidgetCenter.shared.reloadAllTimelines()
            return nil
        } catch {
            guard !error.isCancellation, pairingGeneration == expectedGeneration, apiClient === client else {
                return nil
            }
            return GlanceCopy.removeFailed
        }
    }
    #endif

    private func scheduleLiveActivitySync(with state: LiveState, expectedChoiceGeneration: UInt64) async {
        #if os(iOS)
        let prior = liveActivitySyncTask
        let task = Task { [weak self] in
            await prior?.value
            guard !Task.isCancelled,
                  let self,
                  self.notificationChoiceGeneration == expectedChoiceGeneration,
                  self.notificationChoice != .off else {
                return
            }
            await self.liveActivity.sync(with: state)
        }
        liveActivitySyncTask = task
        await task.value
        #endif
    }

    private func scheduleLiveActivityEnd(expectedChoiceGeneration: UInt64) async {
        #if os(iOS)
        let prior = liveActivitySyncTask
        let task = Task { [weak self] in
            await prior?.value
            guard !Task.isCancelled,
                  let self,
                  self.notificationChoiceGeneration == expectedChoiceGeneration,
                  self.notificationChoice == .off else {
                return
            }
            await self.liveActivity.end()
        }
        liveActivitySyncTask = task
        await task.value
        #endif
    }

    func languageChanged() {
        #if os(iOS)
        UNUserNotificationCenter.current().setNotificationCategories(PushDelegate.categories())
        WidgetCenter.shared.reloadAllTimelines()
        if notificationChoice != .off {
            schedulePushSync(fullSnapshot: true)
            Task { await liveActivity.refreshLanguage() }
        }
        #endif
        Task { await refreshSessions() }
    }

    private func schedulePushSync(
        fullSnapshot: Bool,
        apns: PushTokenChange = .unchanged,
        live: PushTokenChange = .unchanged,
        start: PushTokenChange = .unchanged
    ) {
        let prior = pushSyncTask
        pushSyncTask = Task { [weak self] in
            await prior?.value
            guard let self else { return }
            await self.performPushSync(fullSnapshot: fullSnapshot, apns: apns, live: live, start: start)
        }
    }

    private func scheduleClearPush() async {
        let prior = pushSyncTask
        let task = Task { [weak self] in
            await prior?.value
            guard !Task.isCancelled, let self, self.notificationChoice == .off else { return }
            await self.clearRemotePush()
        }
        pushSyncTask = task
        await task.value
    }

    func syncPushRegistration(
        fullSnapshot: Bool = false,
        apns: PushTokenChange = .unchanged,
        live: PushTokenChange = .unchanged,
        start: PushTokenChange = .unchanged
    ) async {
        let prior = pushSyncTask
        let task = Task { [weak self] in
            await prior?.value
            guard let self else { return }
            await self.performPushSync(fullSnapshot: fullSnapshot, apns: apns, live: live, start: start)
        }
        pushSyncTask = task
        await task.value
    }

    private func performPushSync(
        fullSnapshot: Bool,
        apns: PushTokenChange,
        live: PushTokenChange,
        start: PushTokenChange
    ) async {
        guard isPaired, let client = apiClient, !pushUnsupported else { return }
        if notificationChoice == .off {
            await clearRemotePush()
            return
        }
        let expectedGeneration = pairingGeneration
        let effectiveAPNS: PushTokenChange = fullSnapshot && apns == .unchanged
            ? (apnsToken.map(PushTokenChange.set) ?? .unchanged)
            : apns
        #if os(iOS)
        let environment = PushDelegate.currentEnvironment
        #elseif DEBUG
        let environment = APNsEnvironment.sandbox
        #else
        let environment = APNsEnvironment.production
        #endif
        let request = PushRegistrationRequest(
            apnsToken: effectiveAPNS,
            liveActivityToken: fullSnapshot && live == .unchanged ? (liveActivityToken.map(PushTokenChange.set) ?? .unchanged) : live,
            liveActivityStartToken: fullSnapshot && start == .unchanged ? (liveActivityStartToken.map(PushTokenChange.set) ?? .unchanged) : start,
            environment: environment,
            level: notificationChoice
        )
        isSyncingPush = true
        defer {
            if pairingGeneration == expectedGeneration {
                isSyncingPush = false
            }
        }
        do {
            let response = try await client.registerPush(request)
            guard !Task.isCancelled,
                  pairingGeneration == expectedGeneration,
                  apiClient === client,
                  notificationChoice != .off else {
                return
            }
            pushStatus = response
            if case let .set(sentToken) = effectiveAPNS {
                registeredAPNSToken = sentToken
            } else if case .clear = effectiveAPNS {
                registeredAPNSToken = nil
            }
            pushError = nil
            pushUnsupported = false
        } catch let error as APIError where error.isUnknownCall {
            guard pairingGeneration == expectedGeneration, apiClient === client else { return }
            pushUnsupported = true
            pushStatus = nil
            registeredAPNSToken = nil
            pushError = nil
        } catch {
            guard !error.isCancellation,
                  pairingGeneration == expectedGeneration,
                  apiClient === client,
                  notificationChoice != .off else {
                return
            }
            pushError = Copy.Screen.labelCouldnTUpdateNotificationSettings // words: draft
        }
    }

    private func clearRemotePush() async {
        guard isPaired, let client = apiClient, !pushUnsupported, notificationChoice == .off else { return }
        let expectedGeneration = pairingGeneration
        isSyncingPush = true
        defer {
            if pairingGeneration == expectedGeneration {
                isSyncingPush = false
            }
        }
        do {
            _ = try await client.clearPush()
            guard !Task.isCancelled,
                  pairingGeneration == expectedGeneration,
                  apiClient === client,
                  notificationChoice == .off else {
                return
            }
            pushStatus = nil
            registeredAPNSToken = nil
            pushError = nil
        } catch let error as APIError where error.isUnknownCall {
            guard pairingGeneration == expectedGeneration, apiClient === client else { return }
            pushUnsupported = true
            pushStatus = nil
            registeredAPNSToken = nil
            pushError = nil
        } catch {
            guard !error.isCancellation,
                  pairingGeneration == expectedGeneration,
                  apiClient === client,
                  notificationChoice == .off else {
                return
            }
            pushError = Copy.Screen.labelCouldnTUpdateNotificationSettings // words: draft
        }
    }

    private func syncNotificationsFromSessions(reconcileDelivered: Bool) {
        updateBadge()
        if notificationChoice != .off {
            let expectedChoiceGeneration = notificationChoiceGeneration
            let next = WorkNotifications.liveState(from: sessions, previous: lastLiveState)
            lastLiveState = next
            Task { [weak self] in
                await self?.scheduleLiveActivitySync(with: next, expectedChoiceGeneration: expectedChoiceGeneration)
            }
        }
        if reconcileDelivered {
            needsReconcileDelivered = false
            #if os(iOS)
            NotificationReconciler.reconcile(sessions: sessions, in: UNUserNotificationCenter.current())
            #endif
        }
    }

    private func updateBadge() {
        #if os(iOS)
        let count = notificationChoice == .off ? 0 : WorkNotifications.badgeCount(for: sessions)
        Task { try? await UNUserNotificationCenter.current().setBadgeCount(count) }
        #endif
    }

    private func startPresenceLoop() {
        presenceLoopTask?.cancel()
        presenceLoopTask = Task { [weak self] in
            while !Task.isCancelled {
                try? await Task.sleep(for: .seconds(Self.presenceHeartbeatSeconds))
                guard !Task.isCancelled, let self, self.isAppActive else { break }
                self.reportPresence(active: true, sessionID: self.activeSessionID)
            }
        }
    }

    private func reportPresence(active: Bool, sessionID: String?, force: Bool = false) {
        enqueuePresence(active: active, sessionID: sessionID, force: force, timeout: 10, useBackgroundAssertion: false)
    }

    private func reportBackgroundInactivePresence() {
        enqueuePresence(active: false, sessionID: nil, force: true, timeout: 5, useBackgroundAssertion: true)
    }

    private func enqueuePresence(
        active: Bool,
        sessionID: String?,
        force: Bool,
        timeout: TimeInterval,
        useBackgroundAssertion: Bool
    ) {
        guard isPaired, let client = apiClient else { return }
        let normalizedSessionID = active ? sessionID : nil
        let now = Date()
        guard let seq = presenceSequencer.begin(
            active: active,
            sessionID: normalizedSessionID,
            force: force,
            now: now
        ) else {
            return
        }
        let expectedGeneration = pairingGeneration
        let prior = presenceTask
        prior?.cancel()
        let assertion = useBackgroundAssertion
            ? PresenceBackgroundAssertion(name: "net.oovra.hypergravity.presence")
            : nil
        let request = PhonePresenceRequest(active: active, sessionID: normalizedSessionID)
        presenceTask = Task { [weak self] in
            defer { assertion?.end() }
            await prior?.value
            guard !Task.isCancelled,
                  let self,
                  self.presenceSequencer.generation == seq,
                  self.pairingGeneration == expectedGeneration,
                  self.apiClient === client else {
                return
            }
            do {
                _ = try await client.reportPhonePresence(request, timeout: timeout)
                guard !Task.isCancelled,
                      self.pairingGeneration == expectedGeneration,
                      self.apiClient === client else {
                    return
                }
                self.presenceSequencer.markSent(
                    generation: seq,
                    active: active,
                    sessionID: normalizedSessionID,
                    at: now
                )
            } catch let error as APIError where error.isUnknownCall {
                guard !Task.isCancelled,
                      self.pairingGeneration == expectedGeneration,
                      self.apiClient === client else {
                    return
                }
                self.presenceSequencer.markUnsupported(generation: seq)
            } catch {
                // Transient errors retry on the next heartbeat or transition.
            }
        }
    }
}

enum AgentsFetchResult: Equatable, Sendable {
    case loaded([AgentInfo])
    case unsupported
}

extension APIClient {
    /// Distinguishes an older helper (404) from an empty agent list or a transport error.
    func fetchAgentsExact(again: Bool = false, inView: Bool = false) async throws -> AgentsFetchResult {
        let query = [("again", again), ("in_view", inView), ("installable", true)]
            .filter(\.1)
            .map { URLQueryItem(name: $0.0, value: "true") }
        do {
            let answer: AgentsResponse = try await send(
                method: "GET",
                path: "/api/agents",
                queryItems: query,
                timeout: 15
            )
            return .loaded(answer.agents)
        } catch let error as APIError where error.statusCode == 404 {
            return .unsupported
        }
    }
}

// MARK: - Standalone iPhone conversations

extension AppState {
    var phoneLocalViewState: PhoneLocalViewState {
        PhoneLocalViewState(
            sessions: phoneLocalSessions,
            endpoints: phoneLocalEndpoints,
            endpointKeyPresence: phoneLocalKeyPresence,
            appleAvailability: phoneLocalAppleAvailability,
            isPaired: isPaired,
            isConnectedToMac: isConnected,
            autoCopyEnabled: phoneLocalAutoCopy,
            isCopying: phoneLocalIsCopying,
            macImportUnsupported: phoneLocalImportUnsupported,
            lastCopyError: phoneLocalLastCopyError,
            dailyUsageCount: phoneLocalDailyUsage
        )
    }

    private func resetPhoneLocalCopyState() {
        phoneLocalCopyTask?.cancel()
        phoneLocalCopyTask = nil
        phoneLocalCopyID &+= 1
        phoneLocalIsCopying = false
        phoneLocalImportUnsupported = false
        phoneLocalLastCopyError = nil
    }

    func loadPhoneLocalIfNeeded() async {
        phoneLocalAppleAvailability = AppleModelRunner().availability()
        if !hasLoadedPhoneLocal {
            await reloadPhoneLocal()
        }
    }

    func reloadPhoneLocal() async {
        phoneLocalAppleAvailability = AppleModelRunner().availability()
        do {
            _ = try await phoneLocalStore.load()
            let sessions = try await phoneLocalStore.allSessions()
            let endpoints = try await phoneLocalStore.endpoints()
            let autoCopy = try await phoneLocalStore.autoCopy()
            let dailyUsage = try await phoneLocalStore.dailyUsage()
            var presence: [String: Bool] = [:]
            for endpoint in endpoints {
                presence[endpoint.id] = phoneEndpointKeychain.hasKey(for: endpoint.keyAccount)
            }
            phoneLocalSessions = sessions
            phoneLocalEndpoints = endpoints
            phoneLocalKeyPresence = presence
            phoneLocalAutoCopy = autoCopy
            phoneLocalDailyUsage = dailyUsage
            phoneLocalLoadError = nil
            hasLoadedPhoneLocal = true
        } catch {
            phoneLocalLoadError = error.localizedDescription
            hasLoadedPhoneLocal = true
        }
    }

    func dismissPhoneLocalCopyError() {
        phoneLocalLastCopyError = nil
    }

    func setPhoneLocalAutoCopy(_ enabled: Bool) async -> String? {
        do {
            try await phoneLocalStore.setAutoCopy(enabled)
            phoneLocalAutoCopy = enabled
            return nil
        } catch {
            return error.localizedDescription
        }
    }

    func deletePhoneLocalSession(id: String) async -> String? {
        do {
            try await phoneLocalStore.deleteSession(id: id)
            await reloadPhoneLocal()
            return nil
        } catch {
            return error.localizedDescription
        }
    }

    func savePhoneLocalEndpoint(
        _ endpoint: PhoneLocalEndpoint,
        isNew: Bool,
        newKey: String?
    ) async -> String? {
        if isNew {
            guard let newKey else {
                return Copy.PhoneLocal.endpointEmptyKeyError
            }
            do {
                try phoneEndpointKeychain.saveKey(newKey, for: endpoint.keyAccount)
            } catch {
                return error.localizedDescription
            }
            do {
                _ = try await phoneLocalStore.saveEndpoint(endpoint)
            } catch {
                try? phoneEndpointKeychain.deleteKey(for: endpoint.keyAccount)
                return error.localizedDescription
            }
        } else {
            do {
                _ = try await phoneLocalStore.saveEndpoint(endpoint)
            } catch {
                return error.localizedDescription
            }
            if let newKey {
                do {
                    try phoneEndpointKeychain.saveKey(newKey, for: endpoint.keyAccount)
                } catch {
                    await reloadPhoneLocal()
                    return error.localizedDescription
                }
            }
        }
        await reloadPhoneLocal()
        return nil
    }

    func removePhoneLocalEndpointKey(id: String) async -> String? {
        guard let endpoint = phoneLocalEndpoints.first(where: { $0.id == id }) else {
            return nil
        }
        do {
            try phoneEndpointKeychain.deleteKey(for: endpoint.keyAccount)
            await reloadPhoneLocal()
            return nil
        } catch {
            return error.localizedDescription
        }
    }

    func deletePhoneLocalEndpoint(id: String) async -> String? {
        let keyAccount = phoneLocalEndpoints.first(where: { $0.id == id })?.keyAccount
        do {
            try await phoneLocalStore.deleteEndpoint(id: id)
        } catch {
            return error.localizedDescription
        }
        var keyError: String?
        if let keyAccount {
            do {
                try phoneEndpointKeychain.deleteKey(for: keyAccount)
            } catch {
                keyError = error.localizedDescription
            }
        }
        await reloadPhoneLocal()
        return keyError
    }

    private func maybeAutoCopyPhoneLocal() async {
        await loadPhoneLocalIfNeeded()
        guard phoneLocalViewState.shouldAutoCopy else { return }
        await copyPhoneLocalToMac(isAutomatic: true)
    }

    func copyPhoneLocalToMac(isAutomatic: Bool = false) async {
        guard !phoneLocalIsCopying, isPaired, isConnected, !phoneLocalImportUnsupported, let client = apiClient else {
            return
        }
        if isAutomatic {
            guard phoneLocalViewState.shouldAutoCopy else { return }
        }
        let expectedGeneration = pairingGeneration
        phoneLocalCopyID &+= 1
        let copyID = phoneLocalCopyID
        phoneLocalIsCopying = true
        phoneLocalLastCopyError = nil

        let store = phoneLocalStore
        let task = Task { [weak self] in
            let outcome = await PhoneLocalCopyCoordinator.copyPending(
                from: store,
                isPaired: true,
                isConnectedToMac: true,
                macImportUnsupported: false,
                isStillCurrent: { @MainActor [weak self] in
                    guard let self else { return false }
                    return self.pairingGeneration == expectedGeneration
                        && self.apiClient === client
                        && self.isPaired
                        && self.isConnected
                        && self.phoneLocalCopyID == copyID
                },
                send: { request in
                    try await client.importPhoneSessions(request)
                }
            )
            guard let self, self.phoneLocalCopyID == copyID else { return }
            self.phoneLocalIsCopying = false
            self.phoneLocalCopyTask = nil
            guard self.pairingGeneration == expectedGeneration, self.apiClient === client else { return }
            switch outcome {
            case .nothingPending:
                await self.reloadPhoneLocal()
            case .unsupported:
                self.phoneLocalImportUnsupported = true
                self.phoneLocalLastCopyError = nil
            case let .failed(message):
                self.phoneLocalLastCopyError = message
            case let .copied(added, updated, deleted, partialError):
                self.phoneLocalLastCopyError = partialError
                await self.reloadPhoneLocal()
                if added + updated + deleted > 0 {
                    await self.refreshSessions()
                }
            case .cancelled:
                break
            }
        }
        phoneLocalCopyTask = task
        await task.value
    }
}

@MainActor
private final class PresenceBackgroundAssertion {
    #if os(iOS)
    private var identifier: UIBackgroundTaskIdentifier = .invalid

    init(name: String) {
        identifier = UIApplication.shared.beginBackgroundTask(withName: name) { [weak self] in
            self?.end()
        }
    }

    func end() {
        guard identifier != .invalid else { return }
        let current = identifier
        identifier = .invalid
        UIApplication.shared.endBackgroundTask(current)
    }
    #else
    init(name: String) {}
    func end() {}
    #endif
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
