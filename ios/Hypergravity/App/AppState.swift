import Foundation
import Combine

@MainActor
final class AppState: ObservableObject {
    @Published var connectionConfig: ConnectionConfig?
    @Published var serverStatus: ServerStatus?
    @Published var models: [ModelInfo] = []
    @Published var sessions: [SessionSummary] = []
    @Published var isConnected: Bool = false
    @Published var isRefreshing: Bool = false
    @Published var isSwitchingModel: Bool = false
    @Published var lastError: String?
    @Published var deepLinkBanner: String?
    @Published var pendingPairingProposal: ConnectionConfig?
    @Published private(set) var pairingGeneration: Int = 0

    private(set) var apiClient: APIClient?
    private var refreshTask: Task<Void, Never>?
    private var deepLinkTask: Task<Void, Never>?

    init() {
        if let saved = ConnectionConfigStore.load(), saved.isConfigured {
            self.connectionConfig = saved
            self.apiClient = APIClient(config: saved)
        }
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
            } catch is CancellationError {
                return
            } catch {
                self.lastError = error.localizedDescription
            }
        }
    }

    func pair(with config: ConnectionConfig) async throws {
        guard config.isConfigured else {
            throw APIError.notConfigured
        }

        let startGeneration = pairingGeneration
        var updated = config
        let client = APIClient(config: updated)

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

        // 2. Fetch authenticated status from the verified host
        let status = try await client.fetchStatus()
        guard startGeneration == pairingGeneration, !Task.isCancelled else {
            throw CancellationError()
        }

        if let statusServerID = status.serverID {
            if let expectedID = updated.serverID, expectedID != statusServerID {
                throw APIError.untrustedServer("Status response server identity does not match health check.")
            }
            updated.serverID = statusServerID
        }

        if !status.hostname.isEmpty {
            updated.macName = status.hostname
        }
        if let ts = status.tailscaleURL,
           let validTS = ConnectionConfig.validatedBaseURL(ts),
           updated.normalizedTailscaleURL == nil {
            updated.tailscaleURL = validTS
        }
        if let lan = status.lanURL,
           let validLAN = ConnectionConfig.validatedBaseURL(lan),
           updated.normalizedLANURL.isEmpty {
            updated.lanURL = validLAN
        }
        await client.updateConfig(updated)

        // 3. Persist securely to Keychain BEFORE committing active state (M06)
        try ConnectionConfigStore.save(updated)

        // 4. Advance generation & cancel any stale refresh work from a previously paired Mac (M05)
        refreshTask?.cancel()
        refreshTask = nil
        pairingGeneration += 1

        self.apiClient = client
        self.connectionConfig = updated
        self.serverStatus = status
        self.models = []
        self.sessions = []
        self.isConnected = true
        self.lastError = nil

        await refreshAll()
    }

    func disconnectAndUnpair() {
        pairingGeneration += 1
        refreshTask?.cancel()
        refreshTask = nil
        deepLinkTask?.cancel()
        deepLinkTask = nil
        pendingPairingProposal = nil

        ConnectionConfigStore.clear()
        apiClient = nil
        connectionConfig = nil
        serverStatus = nil
        models = []
        sessions = []
        isConnected = false
        isRefreshing = false
        lastError = nil
        deepLinkBanner = nil
    }

    // MARK: - Refresh & CRUD

    func refreshAll() async {
        guard let client = apiClient else { return }
        let expectedGeneration = pairingGeneration

        refreshTask?.cancel()
        let task = Task { [weak self] in
            guard let self else { return }
            self.isRefreshing = true
            defer {
                if self.pairingGeneration == expectedGeneration {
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
                        self.connectionConfig = cfg
                        await client.updateConfig(cfg)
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
                self.isConnected = true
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
                    if changed {
                        self.connectionConfig = cfg
                        await client.updateConfig(cfg)
                        try? ConnectionConfigStore.save(cfg)
                    }
                }
            } catch is CancellationError {
                return
            } catch {
                guard self.pairingGeneration == expectedGeneration, self.apiClient === client else {
                    return
                }
                self.isConnected = false
                self.lastError = error.localizedDescription
            }
        }
        refreshTask = task
        await task.value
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
            isConnected = true
            lastError = nil
        } catch is CancellationError {
            return
        } catch {
            guard pairingGeneration == expectedGeneration, apiClient === client else { return }
            lastError = error.localizedDescription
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
            self.isConnected = true
        } catch is CancellationError {
            return
        } catch {
            guard pairingGeneration == expectedGeneration, apiClient === client else { return }
            lastError = error.localizedDescription
        }
    }

    func createSession(
        title: String? = nil,
        workspacePath: String,
        modelID: String,
        reasoningEffort: ReasoningEffort,
        agentMode: AgentMode = .agent,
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
            lastError = error.localizedDescription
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
