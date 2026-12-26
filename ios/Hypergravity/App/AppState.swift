import Foundation
import Combine
import Network
import Observation
#if os(iOS)
import UIKit
import UserNotifications
#endif

@MainActor
final class AppState: ObservableObject {
    @Published var connectionConfig: ConnectionConfig?
    @Published var serverStatus: ServerStatus?
    @Published var models: [ModelInfo] = []
    @Published private(set) var modelPlaces: [ListedPlace] = []
    @Published private(set) var modelEngines: [String: EngineStatus] = [:]
    @Published private(set) var modelEfforts: [String: [ReasoningEffort]] = [:]
    @Published private(set) var modelRunWith: ModelSettings.RunWith?
    @Published private(set) var hasLoadedModels = false
    @Published private(set) var isLookingForModels = false
    @Published private(set) var modelsWork: ModelsWork?
    @Published private var loadedContexts = LoadedContextTracker()
    /// Agents reported by the Mac, whether they can work or not.
    @Published private(set) var agents: [AgentInfo] = []
    /// True when `/api/agents` returned 404 on an older helper.
    @Published private(set) var agentsUnsupported = false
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
    @Published var sessions: [SessionSummary] = []
    @Published private(set) var hasLoadedSessions = false
    @Published private(set) var projects: [ProjectRow] = []
    @Published private(set) var supportsProjects = true
    @Published private(set) var rulesSupport = RulesPhoneEntry.SupportState()
    var rulesOverview: RulesOverviewResponse? { rulesSupport.overview }
    var supportsRules: Bool { rulesSupport.isSupported }
    var hasCheckedRules: Bool { rulesSupport.hasChecked }
    @Published private(set) var isConnected: Bool = false
    @Published private(set) var isRefreshing: Bool = false
    @Published private(set) var isSwitchingModel: Bool = false
    /// What the sessions that wait are waiting for, by session.
    @Published private(set) var needs: [String: SessionNeed] = [:]
    @Published private(set) var externalRequests: [ExternalAgentRequest] = []
    @Published private(set) var submittingApprovalIDs: Set<String> = []
    /// The model on its way into memory, until its screen is closed.
    @Published private(set) var load: ModelLoad?
    /// When the Mac last answered.
    @Published private(set) var lastHeardAt: Date?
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
    @Published var pendingPairingProposal: ConnectionConfig?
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

    #if os(iOS)
    let liveActivity = LiveActivityController()
    #endif

    private(set) var apiClient: APIClient?
    private var projectWorks: [String: ProjectWork] = [:]
    private var shouldResetProjectCapabilities = false
    private var rulesGeneration: UInt64 = 0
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
    private var presenceSequencer = PhonePresenceSequencer()
    private var activeSessionID: String?
    private let defaults: UserDefaults

    private static let presenceHeartbeatSeconds: TimeInterval = PhonePresenceSequencer.heartbeatInterval

    private enum Key {
        static let lastHeard = "connection.lastHeard"
        static let pairedAt = "connection.pairedAt"
    }

    init(defaults: UserDefaults = .standard) {
        self.defaults = defaults
        #if os(iOS)
        let store = NotificationPreferenceStore(
            defaults: UserDefaults(suiteName: PushKeyStore.appGroup) ?? defaults
        )
        #else
        let store = NotificationPreferenceStore(defaults: defaults)
        #endif
        self.pushPrefs = store
        self.notificationChoice = store.choice
        lastHeardAt = defaults.object(forKey: Key.lastHeard) as? Date
        if let saved = ConnectionConfigStore.load() {
            if saved.isConfigured {
                #if os(iOS)
                if let keys = saved.keys {
                    try? PushKeyStore.save(keys)
                }
                #endif
                let client = APIClient(config: saved)
                let work = ModelsWork(client, device: .phone)
                self.connectionConfig = saved
                self.apiClient = client
                self.modelsWork = work
                observeModelsWork(work)
            } else {
                #if os(iOS)
                try? PushKeyStore.clear()
                #endif
                self.macBefore = MacBefore(name: saved.macName, address: saved.normalizedLANURL, token: saved.token)
            }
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
        guard let previous, previous != snapshot else { return }
        reconnect()
    }

    func sceneDidEnterBackground() {
        wasInBackground = true
        isAppActive = false
        presenceLoopTask?.cancel()
        presenceLoopTask = nil
        reportBackgroundInactivePresence()
    }

    func sceneDidBecomeActive() {
        isAppActive = true
        #if os(iOS)
        if let keys = connectionConfig?.keys, PushKeyStore.load() != keys {
            try? PushKeyStore.save(keys)
        }
        #endif
        needsReconcileDelivered = true
        Task { await refreshNotificationPermission() }
        startPresenceLoop()
        if wasInBackground {
            wasInBackground = false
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
        pushUnsupported = false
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
        if lastHeardAt.map({ now.timeIntervalSince($0) > 60 }) ?? true {
            defaults.set(now, forKey: Key.lastHeard)
        }
        lastHeardAt = now
        missedAnswers = 0
        if !isConnected { isConnected = true }
        if connectionIssue != nil { connectionIssue = nil }
    }

    /// When this pairing was made. Not known for one from an older version of the app.
    var pairedAt: Date? { defaults.object(forKey: Key.pairedAt) as? Date }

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
        guard !error.isCancellation else { return nil }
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

    var loadedModelDisplayName: String? {
        let currentModels = modelsWork?.rows ?? models
        if let loaded = currentModels.first(where: { $0.state == .loaded || $0.loaded }) {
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
        return worker.name(models: modelsWork?.rows ?? models, agents: agents)
    }

    var remotePlaces: [PlaceInfo] {
        PlacesScreenState.remotePlaces(from: places)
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
    func watchAgents() async {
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
                        guard found.contains(where: { $0.looksByItself || $0.state == .checking || $0.signIn != nil }) else { return }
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
        guard scheme == "hypergravity" || scheme == "museremote" else {
            return
        }
        guard let parsed = ConnectionConfig.parsePairingURI(url.absoluteString) else {
            lastError = ConnectionConfig.isFromOldMac(url.absoluteString)
                ? "Update Hypergravity on your Mac, then scan its new code."  // words: draft
                : "This isn’t a pairing link. Copy it again from Hypergravity on your Mac."
            return
        }

        // Never silently overwrite an existing Mac pairing from an incoming URL (M05).
        if isPaired {
            pendingPairingProposal = parsed
            return
        }

        startDeepLinkPairing(with: parsed)
    }

    func confirmPendingPairing() {
        guard let proposal = pendingPairingProposal else { return }
        pendingPairingProposal = nil
        startDeepLinkPairing(with: proposal)
    }

    func cancelPendingPairing() {
        pendingPairingProposal = nil
    }

    private func startDeepLinkPairing(with config: ConnectionConfig) {
        deepLinkTask?.cancel()
        deepLinkTask = Task { [weak self] in
            guard let self else { return }
            do {
                try await self.pair(with: config)
                guard !Task.isCancelled else { return }
                self.deepLinkBanner = "Paired with \(self.connectionConfig?.macName ?? config.macName)"
            } catch {
                self.lastError = self.pairingMessage(for: error, with: config) ?? self.lastError
            }
        }
    }

    /// Pairing errors concern the address being tried, not the Mac that is already paired.
    func pairingMessage(for error: Error, with config: ConnectionConfig) -> String? {
        guard !error.isCancellation else { return nil }
        guard let apiError = error as? APIError else { return error.localizedDescription }
        switch apiError {
        case .networkError:
            return Copy.Pairing.noAnswer(
                isOnline: network?.isOnline ?? true, isNear: network?.hasLocalLink ?? true, hasRelay: config.hasValidWormhole
            )
        case .unauthorized:
            return "Your Mac rejected the key. Scan a new code."
        default:
            return apiError.localizedDescription
        }
    }

    func pair(with config: ConnectionConfig) async throws {
        guard config.isConfigured else {
            throw APIError.notConfigured
        }

        let startGeneration = pairingGeneration
        var updated = config
        let client = APIClient(config: updated)

        let status: ServerStatus
        do {
            // 1. Verify Hypergravity server identity on /health BEFORE sending bearer token (C02)
            let (route, health) = try await client.probeFastestRoute(timeout: 3.5)
            guard startGeneration == pairingGeneration, !Task.isCancelled else {
                throw CancellationError()
            }

            updated.activeRoute = route
            if !health.hostname.isEmpty {
                updated.macName = health.hostname
            }
            if let verifiedServerID = health.serverID {
                if let expectedID = updated.serverID, expectedID != verifiedServerID {
                    throw APIError.untrustedServer("Couldn’t verify your Mac, so your key wasn’t sent. Scan a new pairing code.")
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
                    throw APIError.untrustedServer("Couldn’t verify your Mac during pairing, so nothing was saved. Scan a new pairing code.")
                }
                updated.serverID = statusServerID
            }

            if !fetchedStatus.hostname.isEmpty {
                updated.macName = fetchedStatus.hostname
            }
            if let ts = fetchedStatus.tailscaleURL,
               let validTS = ConnectionConfig.validatedBaseURL(ts),
               updated.normalizedTailscaleURL == nil {
                updated.tailscaleURL = validTS
            }
            if let lan = fetchedStatus.lanURL,
               let validLAN = ConnectionConfig.validatedBaseURL(lan),
               updated.normalizedLANURL.isEmpty {
                updated.lanURL = validLAN
            }
            await client.updateConfig(updated)

            // Recheck cancellation and pairingGeneration immediately before saving/publishing.
            guard startGeneration == pairingGeneration, !Task.isCancelled else {
                throw CancellationError()
            }

            // 3. Persist securely as ONE atomic Keychain record BEFORE committing active state
            try ConnectionConfigStore.save(updated)
            #if os(iOS)
            if let keys = updated.keys {
                try? PushKeyStore.save(keys)
            }
            #endif
            status = fetchedStatus
        } catch {
            await client.disconnect()
            throw error
        }

        // 4. Advance generation, cancel stale refresh work, and disconnect any previous Mac client.
        refreshTask?.cancel()
        refreshTask = nil
        pairingGeneration += 1

        let previousClient = self.apiClient
        let work = ModelsWork(client, device: .phone)
        self.apiClient = client
        self.modelsWork = work
        observeModelsWork(work)
        self.connectionConfig = updated
        self.macBefore = nil
        self.serverStatus = status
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
        self.sessions = []
        self.hasLoadedSessions = false
        self.needs = [:]
        self.externalRequests = []
        self.projects = []
        self.supportsProjects = true
        self.projectWorks = [:]
        self.shouldResetProjectCapabilities = false
        self.rulesSupport.reset()
        self.rulesGeneration &+= 1
        forgetLoad()
        defaults.set(Date(), forKey: Key.pairedAt)
        connectionSucceeded()
        self.lastError = nil
        #if os(iOS)
        liveActivity.start()
        #endif

        // The keys from before are over when new ones came with a new code.
        if let previousClient, previousClient !== client {
            Task { [updated] in await previousClient.leave(for: updated) }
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

    func disconnectAndUnpair() {
        pairingGeneration += 1
        refreshTask?.cancel()
        refreshTask = nil
        deepLinkTask?.cancel()
        deepLinkTask = nil
        pendingPairingProposal = nil

        let previousClient = apiClient
        ConnectionConfigStore.clear()
        #if os(iOS)
        try? PushKeyStore.clear()
        #endif
        apiClient = nil
        modelsWorkObservationID &+= 1
        modelsWork = nil
        if let previousClient {
            Task { await previousClient.leave() }
        }
        presenceLoopTask?.cancel()
        presenceLoopTask = nil
        presenceTask?.cancel()
        presenceTask = nil
        presenceSequencer.reset()
        notificationChoiceGeneration &+= 1
        notificationChoiceTask?.cancel()
        notificationChoiceTask = nil
        liveActivitySyncTask?.cancel()
        liveActivitySyncTask = nil
        pushSyncTask?.cancel()
        pushSyncTask = nil
        pushStatus = nil
        registeredAPNSToken = nil
        pushUnsupported = false
        pushError = nil
        isSyncingPush = false
        activeSessionID = nil
        lastLiveState = nil
        needsReconcileDelivered = false
        #if os(iOS)
        liveActivity.stop()
        Task { await liveActivity.end() }
        Task { try? await UNUserNotificationCenter.current().setBadgeCount(0) }
        UNUserNotificationCenter.current().removeAllDeliveredNotifications()
        #endif
        connectionConfig = nil
        macBefore = nil
        serverStatus = nil
        models = []
        modelPlaces = []
        modelEngines = [:]
        modelEfforts = [:]
        modelRunWith = nil
        hasLoadedModels = false
        isLookingForModels = false
        modelLoadWatchTask?.cancel()
        modelLoadWatchTask = nil
        modelLoadWatchID = nil
        workLoadToken = nil
        modelSettingsTask?.cancel()
        modelSettingsTask = nil
        modelSettingsGeneration &+= 1
        modelSettingsUnsupported = false
        loadedContexts.reset()
        agents = []
        agentsGeneration &+= 1
        agentsUnsupported = false
        places = []
        placesGeneration &+= 1
        placesSupport = .unknown
        isLoadingPlaces = false
        placesProblem = nil
        deviceIdentity = nil
        deviceIdentityGeneration &+= 1
        deviceIdentityUnsupported = false
        isLoadingDeviceIdentity = false
        deviceIdentityProblem = nil
        guestLinks = []
        guestsGeneration &+= 1
        guestsSupport = .unknown
        isLoadingGuests = false
        guestsProblem = nil
        sessions = []
        hasLoadedSessions = false
        needs = [:]
        externalRequests = []
        projects = []
        supportsProjects = true
        projectWorks = [:]
        shouldResetProjectCapabilities = false
        rulesSupport.reset()
        rulesGeneration &+= 1
        forgetLoad()
        lastHeardAt = nil
        defaults.removeObject(forKey: Key.lastHeard)
        defaults.removeObject(forKey: Key.pairedAt)
        isConnected = false
        isRefreshing = false
        connectionIssue = nil
        lastError = nil
        deepLinkBanner = nil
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
                    if metaChanged {
                        await client.updateConfig(cfg)
                        guard !Task.isCancelled,
                              self.refreshID == id,
                              self.pairingGeneration == expectedGeneration,
                              self.apiClient === client else {
                            return
                        }
                        self.connectionConfig = cfg
                        try? ConnectionConfigStore.save(cfg)
                    }
                }

                let epoch = self.loadedContexts.epoch
                async let statusTask = client.fetchStatus()
                async let modelsTask = client.fetchModelsCatalog()
                async let sessionsTask = client.fetchSessions()

                let (status, fetchedCatalog, fetchedSessions) = try await (statusTask, modelsTask, sessionsTask)
                guard !Task.isCancelled,
                      self.pairingGeneration == expectedGeneration,
                      self.apiClient === client else {
                    return
                }

                if let expectedID = self.connectionConfig?.serverID,
                   let statusID = status.serverID,
                   expectedID != statusID {
                    throw APIError.untrustedServer("Your Mac’s identity changed unexpectedly.")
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
                self.sessions = fetchedSessions
                self.hasLoadedSessions = true
                self.syncProjectMerges()
                self.syncNotificationsFromSessions(reconcileDelivered: true)
                self.connectionSucceeded()
                if self.shouldResetProjectCapabilities {
                    self.resetDegradedProjectWorks()
                }
                self.lastError = nil
                // Nothing on this screen waits for them.
                Task { await self.lookForAgents() }
                async let needsTask: Void = self.refreshNeeds()
                async let projectsTask: Void = self.refreshProjects()
                async let rulesTask: Void = self.refreshRules()
                async let identityTask: Void = self.refreshDeviceIdentity()
                async let placesTask: Void = self.refreshPlaces()
                async let guestsTask: Void = self.refreshGuestLinks()
                _ = await (needsTask, projectsTask, rulesTask, identityTask, placesTask, guestsTask)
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
                    if let ts = status.tailscaleURL,
                       let validTS = ConnectionConfig.validatedBaseURL(ts),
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
                        self.connectionConfig = cfg
                        try? ConnectionConfigStore.save(cfg)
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
              let advertised = status.lanURL.flatMap(ConnectionConfig.validatedBaseURL),
              advertised != config.normalizedLANURL,
              isPrivateIPv4(advertised),
              isPrivateIPv4(config.normalizedLANURL) else {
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
        do {
            let fetched = try await patiently { try await client.fetchSessions() }
            guard !Task.isCancelled,
                  pairingGeneration == expectedGeneration,
                  apiClient === client else { return }
            sessions = fetched
            if !hasLoadedSessions { hasLoadedSessions = true }

            syncProjectMerges()
            syncNotificationsFromSessions(reconcileDelivered: true)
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
                    if metaChanged {
                        await client.updateConfig(cfg)
                        guard !Task.isCancelled,
                              pairingGeneration == expectedGeneration,
                              apiClient === client,
                              !isRefreshing else {
                            return
                        }
                        connectionConfig = cfg
                        try? ConnectionConfigStore.save(cfg)
                    }
                }
            }

            let epoch = loadedContexts.epoch
            async let statusTask = client.fetchStatus()
            async let sessionsTask = client.fetchSessions()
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
            let didChangeSessions = sessions != fetchedSessions
            if didChangeSessions {
                sessions = fetchedSessions
                syncProjectMerges()
            }
            if !hasLoadedSessions { hasLoadedSessions = true }

            if didChangeSessions || needsReconcileDelivered {
                syncNotificationsFromSessions(reconcileDelivered: true)
            }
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
        do {
            let pending = try await client.fetchPending()
            requests = pending.externalRequests
            for question in pending.questions where found[question.sessionID] == nil {
                found[question.sessionID] = .question(question)
            }
            for approval in pending.approvals where found[approval.sessionID]?.approval == nil {
                found[approval.sessionID] = .approval(approval)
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
    }

    /// Answers one approval, by its own number, so nothing else can be approved with it.
    /// Returns what went wrong, if anything did.
    func decide(_ approval: ApprovalRequest, _ decision: ApprovalDecision) async -> String? {
        guard let client = apiClient, !submittingApprovalIDs.contains(approval.id) else { return nil }
        submittingApprovalIDs.insert(approval.id)
        defer { submittingApprovalIDs.remove(approval.id) }
        do {
            _ = try await client.submitApproval(approvalID: approval.id, decision: decision)
        } catch let error as APIError where error.statusCode == 409 {
            await settle(approval)
            return "Already answered. Nothing changed."
        } catch {
            return message(for: error) ?? "Couldn’t send your decision. Try again."
        }
        await settle(approval)
        return nil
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
                self.finishLoading(self.isStoppingLoad ? .stopped : .failed(self.message(for: error) ?? "Model failed to load."))
                // Whatever was loaded before is gone now.
                await self.refreshModelsAndStatus()
            }
        }
    }

    private func watchLoading(_ client: APIClient) async {
        while !Task.isCancelled {
            try? await Task.sleep(for: .milliseconds(700))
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
        reasoningEffort: ReasoningEffort,
        agentMode: AgentMode = .agent,
        sandboxPolicy: SandboxPolicy = .workspace,
        contextLength: Int = 0,
        autoApprove: Bool
    ) async throws -> SessionSummary {
        guard let client = apiClient else { throw APIError.notConfigured }
        let expectedGeneration = pairingGeneration
        let req = CreateSessionRequest(
            title: title,
            workspacePath: workspacePath,
            agentID: worker.agentID,
            ownCopy: ownCopy,
            modelID: worker.modelID,
            reasoningEffort: reasoningEffort,
            agentMode: agentMode,
            sandboxPolicy: sandboxPolicy,
            contextLength: contextLength,
            autoApprove: autoApprove,
            placeID: worker.isOnThisMac ? nil : worker.placeID
        )
        let created = try await client.createSession(req)
        guard pairingGeneration == expectedGeneration, apiClient === client else {
            throw CancellationError()
        }
        sessions.removeAll { $0.id == created.id }
        sessions.insert(created, at: 0)
        return created
    }

    func updateSession(
        id: String,
        title: String? = nil,
        worker: Worker? = nil,
        reasoningEffort: ReasoningEffort? = nil,
        agentMode: AgentMode? = nil,
        sandboxPolicy: SandboxPolicy? = nil,
        contextLength: Int? = nil,
        autoApprove: Bool? = nil,
        workspacePath: String? = nil,
        currentPlaceID: String? = nil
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
        let req = UpdateSessionRequest(
            title: title,
            agentID: worker?.agentID,
            modelID: worker?.modelID,
            reasoningEffort: reasoningEffort,
            agentMode: agentMode,
            sandboxPolicy: sandboxPolicy,
            contextLength: contextLength,
            autoApprove: autoApprove,
            workspacePath: workspacePath
        )
        let updated = try await client.updateSession(id: id, request: req)
        guard pairingGeneration == expectedGeneration, apiClient === client else {
            throw CancellationError()
        }
        upsertLocalSession(updated)
        return updated
    }

    func deleteSession(id: String) async {
        guard let client = apiClient else { return }
        let expectedGeneration = pairingGeneration
        // Gone at once, and back again if the Mac says no.
        let before = sessions
        sessions.removeAll { $0.id == id }
        do {
            let answer = try await client.deleteSession(id: id)
            guard pairingGeneration == expectedGeneration, apiClient === client else { return }
            sessions.removeAll { $0.id == id }
            syncProjectMerges()
            syncNotificationsFromSessions(reconcileDelivered: true)
            if let kept = answer.kept { lastError = kept }
            news = answer.note
        } catch {
            guard pairingGeneration == expectedGeneration, apiClient === client else { return }
            if let kept = before.first(where: { $0.id == id }), !sessions.contains(where: { $0.id == id }) { sessions.append(kept) }
            requestFailed(error)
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
        if let idx = sessions.firstIndex(where: { $0.id == summary.id }) {
            let previous = sessions[idx]
            sessions[idx] = summary
            shouldSync = NotificationReconciler.shouldSync(old: previous, new: summary)
        } else {
            sessions.insert(summary, at: 0)
            shouldSync = true
        }
        if shouldSync {
            needsReconcileDelivered = true
            syncNotificationsFromSessions(reconcileDelivered: true)
        }
        syncProjectMerges()
    }

    func setPendingApprovalFlag(sessionID: String, hasPending: Bool) {
        guard let idx = sessions.firstIndex(where: { $0.id == sessionID }),
              sessions[idx].hasPendingApproval != hasPending else { return }
        sessions[idx].hasPendingApproval = hasPending
        needsReconcileDelivered = true
        syncNotificationsFromSessions(reconcileDelivered: true)
    }

    func setPendingQuestionFlag(sessionID: String, hasPending: Bool) {
        guard let idx = sessions.firstIndex(where: { $0.id == sessionID }),
              sessions[idx].hasPendingQuestion != hasPending else { return }
        sessions[idx].hasPendingQuestion = hasPending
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
        if let badge = payload.badge {
            let applied = notificationChoice == .off ? 0 : NotificationPolicy.badgeCount(needsYou: badge)
            try? await UNUserNotificationCenter.current().setBadgeCount(applied)
        }
        if !payload.dismissIDs.isEmpty {
            await PushDelegate.sweepDelivered(matching: payload.dismissIDs)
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
            pushError = "Couldn’t update notification settings." // words: draft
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
            pushError = "Couldn’t update notification settings." // words: draft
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
        let query = [("again", again), ("in_view", inView)]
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
