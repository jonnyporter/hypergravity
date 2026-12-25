import Foundation
import Combine
import Network

@MainActor
final class AppState: ObservableObject {
    @Published var connectionConfig: ConnectionConfig?
    @Published var serverStatus: ServerStatus?
    @Published var models: [ModelInfo] = []
    @Published var sessions: [SessionSummary] = []
    @Published private(set) var isConnected: Bool = false
    @Published private(set) var isRefreshing: Bool = false
    @Published private(set) var isSwitchingModel: Bool = false
    /// Why the Mac can't be reached. Kept apart from `lastError`, which is for things that
    /// went wrong while the connection itself was fine.
    @Published private(set) var connectionIssue: ConnectionIssue?
    /// Advances when the network changes or the app returns to the foreground, so open
    /// sockets know to reconnect at once instead of sitting out their backoff.
    @Published private(set) var networkGeneration: Int = 0
    @Published var lastError: String?
    @Published var deepLinkBanner: String?
    @Published var pendingPairingProposal: ConnectionConfig?
    @Published private(set) var pairingGeneration: Int = 0

    private(set) var apiClient: APIClient?
    private var refreshTask: Task<Void, Never>?
    private var refreshID = 0
    private var deepLinkTask: Task<Void, Never>?
    private let pathMonitor = NWPathMonitor()
    private var network: NetworkSnapshot?
    private var wasInBackground = false

    init() {
        if let saved = ConnectionConfigStore.load(), saved.isConfigured {
            self.connectionConfig = saved
            self.apiClient = APIClient(config: saved)
        }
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

    private func networkDidChange(to snapshot: NetworkSnapshot) {
        let previous = network
        network = snapshot
        // The first report describes the network the app launched on; nothing has changed yet.
        guard let previous, previous != snapshot else { return }
        reconnect()
    }

    func sceneDidEnterBackground() {
        wasInBackground = true
    }

    func sceneDidBecomeActive() {
        guard wasInBackground else { return }
        wasInBackground = false
        reconnect()
    }

    /// Re-verifies the Mac's identity before anything else, because the network underneath
    /// may not be the one it was last verified on.
    private func reconnect() {
        guard let client = apiClient else { return }
        Task {
            await client.invalidateVerifiedRoutes()
            networkGeneration += 1
            await refreshAll()
        }
    }

    private func connectionSucceeded() {
        isConnected = true
        connectionIssue = nil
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
        guard !error.isCancellation else { return nil }
        if let issue = ConnectionIssue(error: error, network: network, config: connectionConfig) {
            return "\(issue.title). \(issue.message)"
        }
        return error.localizedDescription
    }

    var isPaired: Bool {
        connectionConfig?.isConfigured == true
    }

    var preferredDefaultModelID: String {
        if let loaded = serverStatus?.loadedModels.first, !loaded.isEmpty {
            return loaded
        }
        if let loadedModel = models.first(where: { $0.loaded }) {
            return loadedModel.id
        }
        if let standardMuse = models.first(where: { $0.isMuseGlimmer && !$0.isAbliterated }) {
            return standardMuse.id
        }
        return models.first?.id ?? "muse-glimmer-1.5-30b-mlx"
    }

    var loadedModelDisplayName: String? {
        if let loaded = models.first(where: { $0.loaded }) {
            return loaded.displayName
        }
        if let loadedID = serverStatus?.loadedModels.first {
            return loadedID
        }
        return nil
    }

    func displayName(for modelID: String) -> String {
        if let found = models.first(where: { $0.id == modelID }) {
            return found.displayName
        }
        return modelID
    }

    // MARK: - Pairing & Deep Links

    func handleIncomingURL(_ url: URL) {
        let scheme = url.scheme?.lowercased()
        guard scheme == "hypergravity" || scheme == "museremote" else {
            return
        }
        guard let parsed = ConnectionConfig.parsePairingURI(url.absoluteString) else {
            lastError = "Invalid pairing link. Expected a valid hypergravity://pair URI."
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
                self.lastError = self.pairingMessage(for: error) ?? self.lastError
            }
        }
    }

    /// Pairing errors concern the address being tried, not the Mac that is already paired.
    func pairingMessage(for error: Error) -> String? {
        guard !error.isCancellation else { return nil }
        guard let apiError = error as? APIError else { return error.localizedDescription }
        switch apiError {
        case .networkError:
            if network?.isOnline == false {
                return "You’re offline. Connect to the same network as your Mac and try again."
            }
            if network?.hasLocalLink == false {
                return "No answer from your Mac. On cellular, scan a Wormhole E2EE QR code from your Mac."
            }
            return "No answer from that address. Check that Hypergravity is running on your Mac, that both devices share a network, and that Local Network access is on in Settings."
        case .unauthorized:
            return "Your Mac answered but rejected the token. Scan a fresh QR code."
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
                    throw APIError.untrustedServer("Server identity mismatch during pairing.")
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
                    throw APIError.untrustedServer("Status response server identity does not match health check.")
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
            status = fetchedStatus
        } catch {
            await client.disconnectWormhole()
            throw error
        }

        // 4. Advance generation, cancel stale refresh work, and disconnect any previous Mac client.
        refreshTask?.cancel()
        refreshTask = nil
        pairingGeneration += 1

        let previousClient = self.apiClient
        self.apiClient = client
        self.connectionConfig = updated
        self.serverStatus = status
        self.models = []
        self.sessions = []
        connectionSucceeded()
        self.lastError = nil

        if let previousClient, previousClient !== client {
            await previousClient.disconnectWormhole()
        }

        await refreshAll()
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
        apiClient = nil
        if let previousClient {
            Task { await previousClient.disconnectWormhole() }
        }
        connectionConfig = nil
        serverStatus = nil
        models = []
        sessions = []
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

                async let statusTask = client.fetchStatus()
                async let modelsTask = client.fetchModels()
                async let sessionsTask = client.fetchSessions()

                let (status, fetchedModels, fetchedSessions) = try await (statusTask, modelsTask, sessionsTask)
                guard !Task.isCancelled,
                      self.pairingGeneration == expectedGeneration,
                      self.apiClient === client else {
                    return
                }

                if let expectedID = self.connectionConfig?.serverID,
                   let statusID = status.serverID,
                   expectedID != statusID {
                    throw APIError.untrustedServer("Connected Mac identity changed unexpectedly.")
                }

                self.serverStatus = status
                self.models = fetchedModels
                self.sessions = fetchedSessions
                self.connectionSucceeded()
                self.lastError = nil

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

    func refreshSessions() async {
        guard let client = apiClient else { return }
        let expectedGeneration = pairingGeneration
        do {
            let fetched = try await client.fetchSessions()
            guard !Task.isCancelled,
                  pairingGeneration == expectedGeneration,
                  apiClient === client else { return }
            sessions = fetched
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

            if serverStatus != status {
                serverStatus = status
            }
            if sessions != fetchedSessions {
                sessions = fetchedSessions
            }
            connectionSucceeded()
        } catch {
            // Silently ignore transient polling errors without disturbing UI state.
        }
    }

    func refreshModelsAndStatus() async {
        guard let client = apiClient else { return }
        let expectedGeneration = pairingGeneration
        do {
            async let statusTask = client.fetchStatus()
            async let modelsTask = client.fetchModels()
            let (status, fetchedModels) = try await (statusTask, modelsTask)
            guard !Task.isCancelled,
                  pairingGeneration == expectedGeneration,
                  apiClient === client else { return }
            self.serverStatus = status
            self.models = fetchedModels
            connectionSucceeded()
        } catch {
            guard pairingGeneration == expectedGeneration, apiClient === client else { return }
            requestFailed(error)
        }
    }

    func createSession(
        title: String? = nil,
        workspacePath: String,
        modelID: String,
        reasoningEffort: ReasoningEffort,
        agentMode: AgentMode = .agent,
        sandboxPolicy: SandboxPolicy = .workspace,
        contextLength: Int = 32768,
        autoApprove: Bool
    ) async throws -> SessionSummary {
        guard let client = apiClient else { throw APIError.notConfigured }
        let expectedGeneration = pairingGeneration
        let req = CreateSessionRequest(
            title: title,
            workspacePath: workspacePath,
            modelID: modelID,
            reasoningEffort: reasoningEffort,
            agentMode: agentMode,
            sandboxPolicy: sandboxPolicy,
            contextLength: contextLength,
            autoApprove: autoApprove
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
        modelID: String? = nil,
        reasoningEffort: ReasoningEffort? = nil,
        agentMode: AgentMode? = nil,
        sandboxPolicy: SandboxPolicy? = nil,
        contextLength: Int? = nil,
        autoApprove: Bool? = nil,
        workspacePath: String? = nil
    ) async throws -> SessionSummary {
        guard let client = apiClient else { throw APIError.notConfigured }
        let expectedGeneration = pairingGeneration
        let req = UpdateSessionRequest(
            title: title,
            modelID: modelID,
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
        do {
            _ = try await client.deleteSession(id: id)
            guard pairingGeneration == expectedGeneration, apiClient === client else { return }
            sessions.removeAll { $0.id == id }
        } catch {
            guard pairingGeneration == expectedGeneration, apiClient === client else { return }
            requestFailed(error)
        }
    }

    func loadModel(modelID: String, contextLength: Int = 32768) async throws {
        guard let client = apiClient else { throw APIError.notConfigured }
        let expectedGeneration = pairingGeneration
        isSwitchingModel = true
        defer { isSwitchingModel = false }
        _ = try await client.loadModel(modelID: modelID, contextLength: contextLength)
        guard pairingGeneration == expectedGeneration, apiClient === client else {
            throw CancellationError()
        }
        await refreshModelsAndStatus()
    }

    func unloadModels() async throws {
        guard let client = apiClient else { throw APIError.notConfigured }
        let expectedGeneration = pairingGeneration
        isSwitchingModel = true
        defer { isSwitchingModel = false }
        _ = try await client.unloadModels()
        guard pairingGeneration == expectedGeneration, apiClient === client else {
            throw CancellationError()
        }
        await refreshModelsAndStatus()
    }

    func upsertLocalSession(_ summary: SessionSummary) {
        if let idx = sessions.firstIndex(where: { $0.id == summary.id }) {
            sessions[idx] = summary
        } else {
            sessions.insert(summary, at: 0)
        }
    }

    func setPendingApprovalFlag(sessionID: String, hasPending: Bool) {
        if let idx = sessions.firstIndex(where: { $0.id == sessionID }) {
            sessions[idx].hasPendingApproval = hasPending
        }
    }

    func setPendingQuestionFlag(sessionID: String, hasPending: Bool) {
        if let idx = sessions.firstIndex(where: { $0.id == sessionID }) {
            sessions[idx].hasPendingQuestion = hasPending
        }
    }
}
