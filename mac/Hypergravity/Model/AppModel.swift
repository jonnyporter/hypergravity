import Combine
import Foundation
import Observation

/// Everything the windows, the menu bar item and the notifications share.
@MainActor
@Observable
final class AppModel {
    let supervisor: HelperSupervisor
    let preferences: Preferences
    let keepAwake = KeepAwake()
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
    private(set) var models: [ModelInfo] = []
    private var modelLoadedContexts: [String: Int] = [:]
    private var statusLoadedContext: LoadedContext?
    private var lastLoadedContext: LoadedContext?
    private var reading: ReadingProgress?
    /// Claude Code, Codex and Antigravity, whether they can work here or not.
    private(set) var agents: [AgentInfo] = []
    /// With the choices just made, whether the helper has confirmed them or not.
    private(set) var sessions: [SessionSummary] = []
    private(set) var groups = SessionGroups([])
    private(set) var approvals: [ApprovalRequest] = []
    private(set) var questions: [UserQuestion] = []
    private(set) var settings: HelperSettings?
    /// Every phone that may come in, connected or not.
    private(set) var phones: [PairedPhone] = []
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
    private(set) var isConnected = false
    /// It is one from before the Mac app, so some things have to be done in Terminal.
    private(set) var isOldHelper = false
    private(set) var isStartingLMStudio = false
    private(set) var notificationPermission: NotificationPermission = .unknown

    @ObservationIgnored private var knownLosses = 0

    /// Something that went wrong with what was asked for last.
    var problem: String?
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
    @ObservationIgnored var visibleWindows = 0 { didSet { if visibleWindows > oldValue { refresh() } } }

    @ObservationIgnored private(set) var client: APIClient?
    /// The files that people have open, in all windows.
    private(set) var files: OpenFiles?
    /// Everything about models on this Mac: list, downloads, places, helpers, and Trash.
    private(set) var modelsWork: ModelsWork?
    @ObservationIgnored private var connected: HelperSupervisor.Running?
    @ObservationIgnored private var conversations: [String: Conversation] = [:]
    @ObservationIgnored private var statusDetailWatches: [String: AnyCancellable] = [:]
    @ObservationIgnored private var holders: [String: Int] = [:]
    /// How a session stood when it was opened. It keeps its place in the list while it is read.
    @ObservationIgnored private var kept: [String: Work] = [:]
    @ObservationIgnored private var loop: Task<Void, Never>?
    @ObservationIgnored private var pause: Task<Void, Never>?
    @ObservationIgnored private var overviewAt: ContinuousClock.Instant?
    @ObservationIgnored private var rawApprovals: [ApprovalRequest] = []
    @ObservationIgnored private var deciding: Set<String> = []

    /// The sessions as the helper last told them.
    @ObservationIgnored private var confirmed: [SessionSummary] = []
    @ObservationIgnored private var changes: [String: PendingChanges] = [:]
    @ObservationIgnored private var deleting: Set<String> = []
    /// The last save of each session. The next one waits for it, so that they arrive in order.
    @ObservationIgnored private var saving: [String: Task<Void, Never>] = [:]
    /// Counts what was saved. A list that was asked for before that is out of date.
    @ObservationIgnored private var savedCount = 0
    /// Counts model loads, unloads, and session switches so stale polls don't overwrite them.
    @ObservationIgnored private var modelEpoch = 0
    @ObservationIgnored private var modelSettingsUnsupported = false
    @ObservationIgnored private var needsModelSettingsRefresh = true

    init(supervisor: HelperSupervisor? = nil, preferences: Preferences? = nil, login: LoginItem? = nil) {
        self.supervisor = supervisor ?? HelperSupervisor()
        self.preferences = preferences ?? Preferences()
        self.login = login ?? LoginItem()
    }

    // MARK: - Start and stop

    func start() {
        guard loop == nil else { return }
        supervisor.start()
        loop = Task { [weak self] in
            while !Task.isCancelled {
                guard let seconds = await self?.lookAndPlan() else { return }
                let pause = Task { _ = try? await Task.sleep(for: .seconds(seconds)) }
                self?.pause = pause
                await pause.value
            }
        }
    }

    func stop() async {
        loop?.cancel()
        pause?.cancel()
        keepAwake.update(false)
        statusDetailWatches.removeAll()
        reading = nil
        for conversation in conversations.values { conversation.socket.disconnect() }
        conversations = [:]
        await supervisor.stop()
    }

    /// Looks again now instead of after the pause.
    func refresh(all: Bool = false) {
        if all {
            overviewAt = nil
            needsModelSettingsRefresh = true
        }
        pause?.cancel()
    }

    private func lookAndPlan() async -> Double {
        await look()
        guard supervisor.running != nil, isConnected else { return 0.3 }
        if loading != nil { return 0.4 }
        let isWorking = sessions.contains { $0.isActive || $0.isWaiting }
        if visibleWindows > 0 { return isWorking ? 1.5 : 3 }
        return isWorking ? 3 : 8
    }

    // MARK: - Reading

    private func look() async {
        guard let running = supervisor.running else {
            if isConnected { isConnected = false }
            connected = nil
            return
        }
        if connected != running { await connect(running) }
        guard let client else { return }
        let savedCount = savedCount
        do {
            async let sessions = client.fetchSessions()
            async let pending = pending(client)
            let (newSessions, newPending) = try await (sessions, pending)
            guard supervisor.running == running else { return }
            take(savedCount == self.savedCount ? newSessions : confirmed, newPending)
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
        await lookAtModels(client)
        // Its person stands there with the phone.
        if hadPhonesBefore { await lookForPhones() }
    }

    private func connect(_ running: HelperSupervisor.Running) async {
        guard let settings = supervisor.readSettings() else { return }
        let config = settings.connection(port: running.port)
        if let client {
            await client.updateConfig(config)
            await client.invalidateVerifiedRoutes()
        } else {
            client = APIClient(config: config)
        }
        if files == nil, let client { files = .onMac(client) }
        if modelsWork == nil, let client {
            let work = ModelsWork(client)
            work.onOpenAccessSetting = { Outside.openPrivacyFilesAndFolders() }
            modelsWork = work
        }
        connected = running
        isOldHelper = false
        modelSettingsUnsupported = false
        needsModelSettingsRefresh = true
        suggestedModelsError = nil
        hasLoadedDownloads = false
        overviewAt = nil
    }

    private func lost(_ error: Error) {
        guard !error.isCancellation else { return }
        isConnected = false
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

    private func take(_ new: [SessionSummary], _ pending: PendingWork) {
        let isAfterLoss = supervisor.losses != knownLosses
        knownLosses = supervisor.losses
        rawApprovals = pending.approvals
        let open = pending.approvals.filter { !deciding.contains($0.id) }
        if approvals != open { approvals = open }
        if questions != pending.questions { questions = pending.questions }
        confirmed = new
        showSessions()
        if !hasSessions { hasSessions = true }
        onNotificationSnapshot(new, rawApprovals, pending.questions, isAfterLoss)
        updateKeepAwake()
    }

    private func showSessions() {
        let shown = confirmed
            .filter { !deleting.contains($0.id) }
            .map { changes[$0.id]?.applied(to: $0) ?? $0 }
        if sessions != shown { sessions = shown }
        keepPlaces(shown)
        let sorted = SessionGroups(shown, kept: kept)
        if groups != sorted { groups = sorted }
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
        guard let index = confirmed.firstIndex(where: { $0.id == id }), confirmed[index].work != work else { return }
        confirmed[index].work = work
        savedCount += 1
        showSessions()
        if hasSessions { onNotificationSnapshot(confirmed, rawApprovals, questions, false) }
    }

    /// Its copy was taken away or made anew, so it stands in another folder. Everything else comes
    /// with the list, which also finds out what is news.
    private func follow(_ session: SessionSummary) {
        guard let index = confirmed.firstIndex(where: { $0.id == session.id }),
              confirmed[index].workspacePath != session.workspacePath || confirmed[index].copyOf != session.copyOf else { return }
        confirmed[index].workspacePath = session.workspacePath
        confirmed[index].copyOf = session.copyOf
        savedCount += 1
        showSessions()
    }

    func updateKeepAwake() {
        // One that waits for you does nothing meanwhile, so the Mac may sleep.
        keepAwake.update(preferences.keepsAwake && sessions.contains { $0.isActive && !$0.isWaiting })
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

    /// Models, memory and phones change slowly and cost LM Studio a question each time.
    private func lookAtModels(_ client: APIClient) async {
        if loading != nil, !isOldHelper {
            let new = try? await client.fetchLoading()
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
        async let statusReply = client.fetchStatus()
        async let modelsReply = client.fetchModelsCatalog(again: false)
        async let agents = client.fetchAgents()
        let statusResult = try? await statusReply
        let modelsResult = try? await modelsReply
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
                if let work = modelsWork, work.supportsLocalModels, !modelSettingsUnsupported,
                   needsModelSettingsRefresh || work.settings == nil {
                    let version = work.settingsVersion
                    do {
                        let fetchedSettings = try await client.fetchModelSettings()
                        work.take(fetchedSettings, ifVersion: version)
                        needsModelSettingsRefresh = false
                    } catch let error as APIError where error.statusCode == 404 || error.statusCode == 405 {
                        modelSettingsUnsupported = true
                        needsModelSettingsRefresh = false
                    } catch {
                        // Transient failure: leave `needsModelSettingsRefresh` true to retry on the next poll.
                    }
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
        }
        if let new = try? await agents { take(new) }
        if !hasOverview { hasOverview = true }
        guard !isOldHelper else { return }
        async let settings = client.fetchHelperSettings()
        async let phones = client.fetchPhones()
        async let loading = client.fetchLoading()
        if let new = try? await settings, new != self.settings { self.settings = new }
        if let new = try? await phones { take(new) }
        if let new = try? await loading, (new != nil || !isLoadingHere), new != self.loading {
            self.loading = new
            modelsWork?.take(loading: self.loading.map { LoadingModel(modelID: $0.modelID, progress: $0.progress) })
        }
    }

    private func take(_ new: [AgentInfo]) {
        if new != agents { agents = new }
        // The helper is still asking them, which takes a few seconds.
        if new.contains(where: { $0.state == .checking }) { overviewAt = nil }
    }

    /// For as long as a list of them can be seen, so that it shows at once when someone has signed in
    /// or installed one.
    func watchAgents() async {
        while !Task.isCancelled {
            if let new = try? await client?.fetchAgents(inView: true) {
                take(new)
                guard new.contains(where: { $0.looksByItself || $0.state == .checking }) else { return }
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
            agents = agents.map { $0.id == changed.id ? changed : $0 }
            return nil
        } catch {
            return error.localizedDescription
        }
    }

    /// After someone has installed one or signed in to it.
    func lookForAgents() async {
        guard let client, let new = try? await client.fetchAgents(again: true) else { return }
        take(new)
        refresh()
    }

    func lookForPhones() async {
        guard let client, !isOldHelper, let new = try? await client.fetchPhones() else { return }
        take(new)
    }

    private func take(_ new: PairedPhones) {
        if new.phones != phones { phones = new.phones }
        if new.hadPhonesBefore != hadPhonesBefore { hadPhonesBefore = new.hadPhonesBefore }
        if new.isOldPhoneHere { onOldPhone() }
    }

    /// Takes a phone back. Its connections end at once.
    func remove(_ phone: PairedPhone) async {
        await attempt { try await $0.removePhone(id: phone.id) }
        await lookForPhones()
    }

    // MARK: - Words and values for the views

    func session(_ id: String) -> SessionSummary? { sessions.first { $0.id == id } }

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
            return !modelsLoaded
        }
        return FirstStartState.isEligibleLocalModel(match)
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
            guard !path.isEmpty, seen.insert(path).inserted else { continue }
            result.append(path)
            if result.count >= limit { break }
        }
        return result
    }

    private var localFolderPaths: [String] {
        Self.mergeFolders(recent: preferences.recentFolders, sessions: sessions, suggested: [])
    }

    var suggestedFolder: String? { folders.first }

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
    var busySessions: [SessionSummary] { sessions.filter { $0.isActive || $0.isWaiting } }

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
        if reading?.sessionID == id { reading = nil }
        conversations.removeValue(forKey: id)?.socket.disconnect()
        holders[id] = nil
    }

    // MARK: - Sessions

    /// Starts a session and sends its first message. `nil` when it did not work, with the
    /// reason in `problem`.
    /// - Parameter isQuick: a quick question leaves the choices for the next session alone.
    func startSession(_ new: NewSession, isQuick: Bool = false) async -> String? {
        problem = nil
        guard let client, isConnected else {
            problem = "Hypergravity is still starting. Try again in a moment."
            return nil
        }
        guard let folder = new.folder ?? suggestedFolder else {
            problem = "Choose a folder first."
            return nil
        }
        guard let worker = new.worker ?? suggestedWorker,
              Self.isWorkerStartable(
                  worker,
                  models: models,
                  agents: agents,
                  modelsLoaded: modelsWork?.hasLoaded ?? true
              ) else {
            problem = Copy.FirstStart.noWorkerToStart
            return nil
        }
        do {
            let session = try await client.createSession(CreateSessionRequest(
                title: nil,
                workspacePath: folder,
                agentID: worker.agentID,
                ownCopy: new.ownCopy,
                modelID: worker.modelID,
                reasoningEffort: new.effort,
                agentMode: new.mode,
                sandboxPolicy: new.sandbox,
                contextLength: new.contextLength,
                autoApprove: new.approvesAll
            ))
            if !isQuick {
                preferences.used(folder: folder)
                preferences.lastMode = new.mode == .auto ? .agent : new.mode
            }
            savedCount += 1
            replace(session)
            if let conversation = conversation(session.id) {
                hold(conversation)
                conversation.draft = new.text
                conversation.pictures = new.pictures
                await conversation.send()
                letGo(conversation)
            }
            refresh()
            return session.id
        } catch {
            say(error)
            return nil
        }
    }

    /// Shows a choice at once and saves it behind that. If the helper refuses, the old one comes
    /// back with the reason.
    func choose(_ id: String, _ change: SessionChanges) {
        let number = changes[id, default: PendingChanges()].add(change)
        showSessions()
        let earlier = saving[id]
        saving[id] = Task {
            await earlier?.value
            await attempt { client in
                let session = try await client.updateSession(id: id, request: UpdateSessionRequest(change))
                self.savedCount += 1
                self.replace(session, without: number)
            }
            changes[id]?.remove(number)
            if changes[id]?.isEmpty == true {
                changes[id] = nil
                saving[id] = nil
            }
            showSessions()
        }
    }

    /// The same, for whoever has to know that it is saved.
    func update(_ id: String, _ change: SessionChanges) async {
        choose(id, change)
        await saving[id]?.value
    }

    func delete(_ id: String) async {
        deleting.insert(id)
        showSessions()
        var answer: DeleteSessionResponse?
        await attempt { client in
            answer = try await client.deleteSession(id: id)
            self.savedCount += 1
            self.confirmed.removeAll { $0.id == id }
            self.drop(id)
        }
        if let kept = answer?.kept { problem = kept }
        news = answer?.note
        deleting.remove(id)
        showSessions()
        if hasSessions { onNotificationSnapshot(confirmed, rawApprovals, questions, false) }
    }

    /// - Parameter number: the choice that is part of it now.
    private func replace(_ session: SessionSummary, without number: Int? = nil) {
        if let number { changes[session.id]?.remove(number) }
        if let index = confirmed.firstIndex(where: { $0.id == session.id }) {
            confirmed[index] = session
        } else {
            confirmed.insert(session, at: 0)
        }
        showSessions()
    }

    /// Decides through the open conversation if there is one, so it shows the outcome at once.
    @discardableResult
    func decide(_ approval: ApprovalRequest, _ decision: ApprovalDecision) async -> Bool {
        guard deciding.insert(approval.id).inserted else { return false }
        defer { deciding.remove(approval.id) }
        if let conversation = conversations[approval.sessionID], conversation.socket.connectionState.isConnected {
            guard await conversation.socket.sendApproval(approvalID: approval.id, decision: decision) else {
                refresh()
                return false
            }
        } else {
            do {
                guard let client else { return false }
                _ = try await client.submitApproval(approvalID: approval.id, decision: decision)
            } catch {
                say(error)
                refresh()
                return false
            }
        }
        rawApprovals.removeAll { $0.id == approval.id }
        approvals.removeAll { $0.id == approval.id }
        if hasSessions { onNotificationSnapshot(confirmed, rawApprovals, questions, false) }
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
            _ = try await client.submitApproval(approvalID: approval.id, decision: decision)
            removeResolvedApproval(approval.id, in: approval.sessionID)
            refresh()
            return .sent
        } catch let error as APIError where error.statusCode == 409 {
            removeResolvedApproval(approval.id, in: approval.sessionID)
            refresh()
            return .conflict
        } catch {
            say(error)
            refresh()
            return .failed
        }
    }

    private func removeResolvedApproval(_ approvalID: String, in sessionID: String) {
        rawApprovals.removeAll { $0.id == approvalID }
        approvals.removeAll { $0.id == approvalID }
        conversations[sessionID]?.socket.pendingApprovals.removeAll { $0.id == approvalID }
        if hasSessions { onNotificationSnapshot(confirmed, rawApprovals, questions, false) }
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
        } catch {
            say(error)
            return false
        }
        phones = []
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
            problem = nil
        } catch {
            say(error)
        }
    }

    private func say(_ error: Error) {
        guard !error.isCancellation else { return }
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
            reasoningEffort: change.effort, agentMode: change.mode,
            sandboxPolicy: change.sandbox, contextLength: change.context, autoApprove: change.approvesEverything,
            workspacePath: change.folder
        )
    }
}

/// The choices for a session that is not there yet.
struct NewSession: Equatable {
    var text = ""
    var pictures: [String] = []
    /// `nil` for the suggested one.
    var folder: String?
    var worker: Worker?
    var ownCopy = false
    var mode: AgentMode = .agent
    var effort: ReasoningEffort = .medium
    var sandbox: SandboxPolicy = .workspace
    var contextLength = 0
    var approvesAll = false

    var isReady: Bool { !pictures.isEmpty || !text.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty }
}
