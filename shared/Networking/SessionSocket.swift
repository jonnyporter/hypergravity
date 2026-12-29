import Foundation
import Combine

enum SocketConnectionState: Equatable {
    case disconnected
    case connecting
    case connected
    case reconnecting(attempt: Int)

    var label: String {
        switch self {
        case .disconnected: return Copy.Transport.offline
        case .connecting: return Copy.Transport.connecting
        case .connected: return Copy.Transport.connectedOther
        case let .reconnecting(attempt): return Copy.Transport.reconnecting("\(attempt)")
        }
    }

    var isConnected: Bool {
        if case .connected = self { return true }
        return false
    }
}

@MainActor
final class SessionSocket: ObservableObject {
    private static let maxWebSocketMessageBytes = 16 * 1024 * 1024 // 16 MB (H17)
    nonisolated static let maxOutgoingFrameBytes = AudioPayload.maxFrameBytes // 12 MB headroom under 16 MB transport limit
    private static let maxToolOutputCharacters = 131_072 // 128K chars cap (H08)
    private static let heartbeatIntervalNanoseconds: UInt64 = 20_000_000_000
    private static let pongTimeoutSeconds: TimeInterval = 15.0

    @Published private(set) var connectionState: SocketConnectionState = .disconnected
    @Published private(set) var agentState: AgentState = .idle
    @Published private(set) var statusDetail: String?
    @Published private(set) var guestSuggestions: [GuestSuggestion] = []
    private var reviewedSuggestions: Set<String> = []

    func receiveSuggestion(_ item: GuestSuggestion) {
        guard item.sessionID.isEmpty || item.sessionID == sessionID else { return }
        if !item.isPending { reviewedSuggestions.insert(item.id) }
        guestSuggestions.removeAll { $0.id == item.id }
        if item.isPending, !reviewedSuggestions.contains(item.id) { guestSuggestions.append(item) }
    }

    @Published var messages: [ChatMessage] = [] {
        didSet { if firstWords != nil, !messages.isEmpty { firstWords = nil } }
    }
    @Published private(set) var firstWords: FirstWords?

    /// The first message until the Mac tells it itself, or it stands among those that wait.
    var saidFirst: ChatMessage? {
        messages.isEmpty && queuedSteers.isEmpty && waiting.isEmpty ? firstWords?.message : nil
    }

    /// Something leaves the box. As the first message of a conversation it stands there at once.
    func says(_ text: String, pictures: [String], audio: AudioPayload?) {
        guard messages.isEmpty, queuedSteers.isEmpty, waiting.isEmpty else { return }
        firstWords = FirstWords(text, pictures: pictures, audio: audio)
    }

    /// What did not arrive is back in the box.
    func hasSaid(_ arrived: Bool) {
        if arrived { firstWords?.isOnItsWay = false } else { firstWords = nil }
    }
    @Published private(set) var forks: [ForkLink]?
    @Published private(set) var delivery: DeliveryAddress?
    private var conversationTitle = ""
    private var historyClock: UInt64 = 0

    var waiting: [WaitingMessage] {
        Outbox.shared.waiting(on: delivery?.serverID, in: sessionID)
    }

    /// Return nil when this message belongs on the live connection.
    func keepIfOffline(_ text: String, images: [String], hasExtras: Bool, interrupt: Bool = false) async -> Bool? {
        let box = Outbox.shared
        let worker = turnWorker
        let generation = MessageDrafts.shared.generation
        // The first draft can arrive while the socket is opening, before we know the delivery stamp.
        if !hasHistory, delivery == nil, let opening = connectTask {
            await opening.value
            guard !Task.isCancelled, generation == MessageDrafts.shared.generation, worker == turnWorker else {
                return false
            }
        }
        let online = connectionState.isConnected && hasActiveTransport && connectionError == nil
        guard !online || box.messages.contains(where: { $0.sessionID == sessionID }) else { return nil }
        guard !hasExtras, !interrupt else {
            lastError = Copy.Screen.extrasOnline
            return false
        }
        guard let serverID = await apiClient.currentConfig().serverID, !serverID.isEmpty,
              generation == MessageDrafts.shared.generation,
              let target = delivery ?? (hasHistory ? nil : DeliveryAddress(serverID: serverID, stamp: "")),
              target.serverID == serverID else {
            lastError = Copy.Screen.outboxUpdate
            return false
        }
        if online, box.waiting(on: serverID, in: sessionID).isEmpty { return nil }
        if delivery == nil { delivery = target }
        // A streaming answer may have changed while keeping the same message ID.
        let address = agentState.isActive && waiting.isEmpty ? DeliveryAddress(serverID: serverID, stamp: "") : target
        guard worker == turnWorker, worker?.blocked == nil,
              box.enqueue(text, images: images, in: sessionID, title: conversationTitle, address: address,
                          lastID: messages.last?.id, worker: turnWorker) else {
            lastError = Copy.Screen.outboxRefused
            return false
        }
        lastError = nil
        // A transfer can finish after the person leaves the page. Only that
        // case needs an immediate retry without a live socket. Ordinary offline
        // messages stay in order until a connection actually resumes.
        let leftDuringUpload = !shouldStayConnected && !PastedDraft(text).given.isEmpty
        if leftDuringUpload || (connectionState.isConnected && hasActiveTransport && connectionError == nil) {
            box.connected(apiClient)
        }
        return true
    }

    func confirm(_ row: WaitingMessage) {
        guard row.sessionID == sessionID, connectionState.isConnected, let delivery else { return }
        if Outbox.shared.approve(row, address: delivery, lastID: messages.last?.id) {
            Outbox.shared.connected(apiClient)
        }
    }

    @Published private(set) var changingHistory = false
    private(set) var historyRevision = 0
    private var quoteIDs: [String: String] = [:]

    func quotedMessage(_ id: String) -> String { quoteIDs[id] ?? id }

    func branch(_ request: BranchRequest) async -> String? {
        guard !changingHistory, forks != nil else { return nil }
        changingHistory = true
        defer { changingHistory = false }
        do {
            let made = try await apiClient.branch(sessionID: sessionID, request: request)
            await refreshHistoryNow()
            return request.lastID == nil ? made.forkID : nil
        } catch {
            if !error.isCancellation { lastError = error.localizedDescription }
            return nil
        }
    }

    @Published var pendingApprovals: [ApprovalRequest] = []
    /// What the agent does in other apps of the Mac, and what it was allowed.
    @Published private(set) var computer = ComputerModel()
    #if HG_TESTING
    var examplePicture: Data?

    func setConnectedForTesting() { connectionState = .connected }
    func setHistoryForTesting() { hasHistory = true }

    func setComputerForTesting(_ about: ComputerAbout, _ state: ComputerState) {
        computer.about = about
        computer.take(state)
    }
    #endif
    /// Pictures of windows, in memory only.
    let computerPictures = ComputerPictures()
    @Published var pendingQuestions: [UserQuestion] = []
    /// A value that an agent waits for.
    @Published var secret: SecretRequest?
    @Published var queuedSteers: [QueuedSteer] = []
    @Published var planSteps: [PlanStep] = []
    @Published var currentFocus: String?
    @Published var modelLoadProgress: ModelLoadProgress?
    @Published private(set) var modelReading: ModelReading?
    @Published private(set) var modelSpeed: ModelSpeed?
    /// Only the newest fragment. It may be a command or private file content.
    @Published private(set) var toolDraft: ToolDraft?
    @Published var turnWorker: TurnWorker?
    /// Something the agent or an action reported. Stays until it is dismissed or superseded.
    @Published var lastError: String?
    /// What to show of it. What the run's own line says already is not said twice.
    var problem: String? {
        guard let lastError, !lastError.isEmpty else { return nil }
        return agentState == .idle && lastRun?.outcome == .error && lastRun?.detail == lastError ? nil : lastError
    }

    /// Why the Mac did not take a step, in its words. Nothing went wrong, so it is not shown as if.
    @Published private(set) var refusal: String?

    /// One sentence above the message box, until somebody puts it away.
    struct Notice: Equatable {
        let text: String
        var isProblem = true
    }

    var notice: Notice? { problem.map { Notice(text: $0) } ?? refusal.map { Notice(text: $0, isProblem: false) } }

    func putAwayNotice() { (lastError, refusal) = (nil, nil) }

    /// Why the live connection is down. Clears by itself once the connection is back, and is
    /// separate so that reconnecting can never wipe out an agent error nobody has read yet.
    @Published private(set) var connectionError: Error?
    /// The server refused this session, so nothing will be retried until someone asks.
    @Published private(set) var needsManualRetry = false
    @Published private(set) var submittingApprovalIDs: Set<String> = []
    @Published private(set) var submittingQuestionIDs: Set<String> = []
    @Published private(set) var cancellingSteerIDs: Set<String> = []
    private(set) var streamRevision: Int = 0
    @Published private(set) var isLoadingHistory: Bool = false
    @Published private(set) var activityStartedAt: Date?
    /// How the last run ended. `nil` while it works, and where the Mac did not say.
    @Published private(set) var lastRun: LastRun?
    /// Where the session stands and what comes next. `nil` from a helper that does not say.
    @Published private(set) var work: Work?
    /// Latest second-agent review pushed over the socket.
    @Published private(set) var review: ChangeReview?
    /// The finished work held against what was asked, and who would read it.
    @Published private(set) var asked: AskedAnswer?
    func take(_ answer: AskedAnswer?) {
        if asked != answer { asked = answer }
    }
    /// It has just stopped working, and what comes next is not said yet.
    @Published private(set) var isSettling = false
    /// What running checks print. Apart, so that only who shows it draws again.
    let checkOutput = CheckOutput()
    /// Off until the Mac has told once what was said so far. Before that an empty
    /// conversation means nothing.
    @Published private(set) var hasHistory = false
    @Published private(set) var reasoningStartedAtByMessageID: [String: Date] = [:]

    private struct PendingToolOutputKey: Hashable {
        let messageID: String
        let toolCallID: String
    }

    private var pendingContentDeltas: [String: String] = [:]
    private var pendingContentOrder: [String] = []
    private var pendingReasoningDeltas: [String: String] = [:]
    private var pendingReasoningOrder: [String] = []
    private var pendingToolOutputDeltas: [PendingToolOutputKey: String] = [:]
    private var pendingToolOutputOrder: [PendingToolOutputKey] = []
    private var pendingThinkingSeconds: [String: Double] = [:]
    private var deltaFlushTask: Task<Void, Never>?

    let sessionID: String
    /// Also used by AskedSocket.swift.
    let apiClient: APIClient
    private let urlSession: URLSession
    private let redirectDelegate: StrictRedirectDelegate
    private var webSocketTask: URLSessionWebSocketTask?
    // The channel of a phone, whichever way it takes. The app on the Mac has a WebSocket instead.
    private var wormholeClient: MacChannel?
    private var wormholeChannelID: String?
    private var connectTask: Task<Void, Never>?
    private var receiveTask: Task<Void, Never>?
    private var heartbeatTask: Task<Void, Never>?
    private var reconnectTask: Task<Void, Never>?
    private var shouldStayConnected = false
    /// True from `start()` until `disconnect()`, including after a terminal failure.
    private var isAttached = false
    private var reconnectAttempt = 0
    private var connectionGeneration = 0
    private(set) var eventClock: UInt64 = 0
    /// Counts what the Mac said about its state, so that an older answer can't undo it.
    private var stateClock: UInt64 = 0
    /// The same for where the session stands.
    private var workClock: UInt64 = 0
    private var settling: Task<Void, Never>?
    private var awaitingPongSince: Date?
    private var lastEventReceivedAt: Date = Date()
    private var backgroundedAt: Date?
    private var activeHistoryFetchCount: Int = 0
    private var activeLoadModelID: String?
    private var isPreviewAttached = false
    private var approvalMessageIDs: [String: String] = [:]
    private var questionMessageIDs: [String: String] = [:]
    private let encoder = JSONEncoder()
    private let decoder = JSONDecoder()

    var onTurnCompleted: ((ChatMessage, String?) -> Void)?
    var onRunInterruptedOrFailed: (() -> Void)?
    var onSessionUpdated: ((SessionSummary) -> Void)?
    var onSessionPurged: ((SessionPurged) -> Void)?
    var onWorkUpdated: ((Work) -> Void)?
    var onReviewUpdated: ((ChangeReview) -> Void)?
    var onAutoApproveEnabled: (() -> Void)?
    var onPendingApprovalsChanged: ((Bool) -> Void)?
    var onPendingQuestionsChanged: ((Bool) -> Void)?
    var onModelLoaded: ((String) -> Void)?
    var onDownloadUpdated: ((ModelDownload) -> Void)?
    var onBrowserCommand: ((BrowserCommand) -> Void)?

    private var languageObserver: NSObjectProtocol?

    /// Old helpers report unknown events in the conversation. They ignore extra ping fields.
    struct LanguageHandshake {
        private var supported = false

        mutating func openingPing() throws -> Data {
            supported = false
            return try JSONEncoder().encode(ClientEvent.ping)
        }

        mutating func acceptPong(_ event: ServerEvent) -> Bool {
            guard !supported, case .pong(supportsSetLocale: true) = event else { return false }
            supported = true
            return true
        }

        func update() throws -> Data? {
            guard supported else { return nil }
            return try SessionSocket.localeFrame()
        }
    }

    private var language = LanguageHandshake()

    nonisolated static func localeFrame() throws -> Data {
        try JSONEncoder().encode(["type": "set_locale", "locale": AppLanguage.current])
    }

    private func sendLanguage() async {
        guard let frame = try? language.update() else { return }
        try? await sendEncodedEvent(frame)
    }

    init(sessionID: String, apiClient: APIClient, initialActivityStartedAt: Date? = nil) {
        self.sessionID = sessionID
        self.apiClient = apiClient
        self.activityStartedAt = initialActivityStartedAt
        self.redirectDelegate = StrictRedirectDelegate()
        let config = URLSessionConfiguration.default
        config.timeoutIntervalForRequest = 30
        self.urlSession = URLSession(
            configuration: config,
            delegate: redirectDelegate,
            delegateQueue: nil
        )
        languageObserver = NotificationCenter.default.addObserver(
            forName: AppLanguage.changed, object: nil, queue: .main
        ) { [weak self] _ in
            Task { @MainActor in await self?.sendLanguage() }
        }
    }

    deinit {
        if let languageObserver { NotificationCenter.default.removeObserver(languageObserver) }
        deltaFlushTask?.cancel()
        connectTask?.cancel()
        receiveTask?.cancel()
        heartbeatTask?.cancel()
        reconnectTask?.cancel()
        webSocketTask?.cancel(with: .goingAway, reason: nil)
        urlSession.invalidateAndCancel()
    }

    // MARK: - Scoped Card Lookup Helpers (M10)

    func owningMessageID(forApprovalID approvalID: String) -> String? {
        if let mapped = approvalMessageIDs[approvalID] {
            return mapped
        }
        return messages.last(where: { msg in
            msg.toolCalls.contains(where: { $0.approvalID == approvalID })
        })?.id
    }

    /// The message whose tool call shows this question inline, if one is loaded.
    func owningMessageID(forQuestion question: UserQuestion) -> String? {
        messages.last(where: { msg in
            msg.toolCalls.contains(where: {
                pendingQuestion(for: $0, inMessageID: msg.id)?.id == question.id
            })
        })?.id
    }

    func pendingQuestion(for toolCall: ToolCallItem, inMessageID messageID: String) -> UserQuestion? {
        if let qid = toolCall.questionID,
           let exact = pendingQuestions.first(where: { $0.id == qid }) {
            return exact
        }
        guard toolCall.status == .waitingAnswer else { return nil }
        return pendingQuestions.first(where: { question in
            guard question.toolCallID == toolCall.id else { return false }
            if let owner = questionMessageIDs[question.id] {
                return owner == messageID
            }
            // Compatibility fallback scoped only to the latest message containing this tool call ID
            return messages.last(where: { msg in
                msg.toolCalls.contains(where: { $0.id == toolCall.id })
            })?.id == messageID
        })
    }

    func pendingApproval(for toolCall: ToolCallItem, inMessageID messageID: String) -> ApprovalRequest? {
        if let aid = toolCall.approvalID,
           let exact = pendingApprovals.first(where: { $0.id == aid }) {
            return exact
        }
        guard toolCall.status == .pendingApproval else { return nil }
        return pendingApprovals.first(where: { approval in
            guard approval.toolCallID == toolCall.id else { return false }
            if let owner = approvalMessageIDs[approval.id] {
                return owner == messageID
            }
            return messages.last(where: { msg in
                msg.toolCalls.contains(where: { $0.id == toolCall.id })
            })?.id == messageID
        })
    }

    // MARK: - Lifecycle (M02)

    private func tearDownActiveTransport() {
        connectTask?.cancel()
        connectTask = nil
        reconnectTask?.cancel()
        reconnectTask = nil
        heartbeatTask?.cancel()
        heartbeatTask = nil
        receiveTask?.cancel()
        receiveTask = nil
        webSocketTask?.cancel(with: .goingAway, reason: nil)
        webSocketTask = nil
        closeActiveWormholeChannel()
        awaitingPongSince = nil
    }

    func handleBackground() {
        backgroundedAt = Date()
        heartbeatTask?.cancel()
        heartbeatTask = nil
        reconnectTask?.cancel()
        reconnectTask = nil
        awaitingPongSince = nil
    }

    func handleForegroundResume() async {
        guard isAttached, !needsManualRetry else { return }
        let elapsed = backgroundedAt.map { Date().timeIntervalSince($0) } ?? 0
        backgroundedAt = nil

        if elapsed > 3.0 || !connectionState.isConnected || !hasActiveTransport {
            // Tear down possibly-frozen iOS background socket/channel cleanly and reconnect
            // immediately without waiting for the heartbeat ping timeout.
            tearDownActiveTransport()
            reconnectAttempt = 0
            shouldStayConnected = true
            connectionState = .connecting
            connectionGeneration += 1
            let generation = connectionGeneration
            let task = Task { [weak self] in
                guard let self else { return }
                defer {
                    if self.connectionGeneration == generation {
                        self.connectTask = nil
                    }
                }
                await self.openSocket(generation: generation)
                guard !Task.isCancelled,
                      self.connectionGeneration == generation,
                      self.shouldStayConnected else {
                    return
                }
                await self.loadHistory(generation: generation)
            }
            connectTask = task
            await task.value
        } else {
            if heartbeatTask == nil { startHeartbeat(generation: connectionGeneration) }
            await refreshHistoryNow()
        }
    }

    /// Drops whatever state the connection is in and connects again now, for when the network
    /// has changed, the app has returned to the foreground, or someone tapped Retry.
    func reconnectNow() {
        guard isAttached else { return }
        backgroundedAt = nil
        tearDownActiveTransport()
        reconnectAttempt = 0
        connectionState = .connecting
        start()
    }

    /// Asks for everything again. A connection that is gone or does not answer is made anew,
    /// and this returns once that worked or failed.
    func refreshNow() async {
        guard isAttached else { return }
        if connectionState.isConnected, hasActiveTransport {
            await refreshHistoryNow()
            guard connectionError != nil else { return }
        }
        reconnectNow()
        await connectTask?.value
    }

    func start() {
        isAttached = true
        shouldStayConnected = true
        needsManualRetry = false
        if connectTask != nil || connectionState.isConnected {
            return
        }
        // From here on it is being opened, not out of reach.
        if connectionState == .disconnected { connectionState = .connecting }
        connectionGeneration += 1
        let generation = connectionGeneration
        connectTask = Task { [weak self] in
            guard let self else { return }
            defer {
                if self.connectionGeneration == generation {
                    self.connectTask = nil
                }
            }
            // Subscribe first so live events arriving during history fetch are tracked by eventClock (H15).
            await self.openSocket(generation: generation)
            guard !Task.isCancelled,
                  self.connectionGeneration == generation,
                  self.shouldStayConnected else {
                return
            }
            await self.loadHistory(generation: generation)
        }
    }

    /// Reads the state beside this session. An older helper answers nothing, and nothing of it is shown.
    func loadComputer() async {
        guard let about = try? await apiClient.fetchComputerAbout() else { return }
        computer.about = about
        if about.isThere, let state = try? await apiClient.fetchComputer(sessionID: sessionID) { computer.take(state) }
    }

    func setComputer(isOn: Bool) async {
        await computer { try await $0.setComputer(sessionID: self.sessionID, isOn: isOn) }
    }

    func allowComputer(_ app: ComputerApp, project: Bool) async {
        await computer {
            try await $0.allowComputer(sessionID: self.sessionID, app: app.id, until: project ? "project" : "session")
        }
    }

    func forbidComputer(_ what: String) async {
        await computer { try await $0.forbidComputer(sessionID: self.sessionID, what: what) }
    }

    /// A picture of a step or a question, or of the window as it is now.
    func computerPicture(_ name: String) async -> Data? {
        await computerPictures.picture(name, sessionID: sessionID, with: apiClient)
    }

    func askForComputerPermission(_ name: String) async {
        do {
            computer.about = try await apiClient.askForComputerPermission(name)
        } catch {
            lastError = error.localizedDescription
        }
    }

    private func computer(_ call: (APIClient) async throws -> ComputerState) async {
        do {
            computer.take(try await call(apiClient))
        } catch is CancellationError {
            // The person said no on the confirmation screen.
        } catch {
            lastError = error.localizedDescription
        }
    }

    func disconnect() {
        computerPictures.forget()
        modelReading = nil
        modelSpeed = nil
        toolDraft = nil
        flushPendingDeltas()
        isAttached = false
        shouldStayConnected = false
        backgroundedAt = nil
        activeHistoryFetchCount = 0
        isLoadingHistory = false
        connectionGeneration += 1
        connectTask?.cancel()
        connectTask = nil
        reconnectTask?.cancel()
        reconnectTask = nil
        heartbeatTask?.cancel()
        heartbeatTask = nil
        receiveTask?.cancel()
        receiveTask = nil
        webSocketTask?.cancel(with: .normalClosure, reason: nil)
        webSocketTask = nil
        closeActiveWormholeChannel()
        awaitingPongSince = nil
        connectionState = .disconnected

        // Release all view callback captures so dismissed views never leak or revive (M02).
        onRunInterruptedOrFailed?()
        onTurnCompleted = nil
        onRunInterruptedOrFailed = nil
        onSessionUpdated = nil
        onSessionPurged = nil
        onWorkUpdated = nil
        onReviewUpdated = nil
        onAutoApproveEnabled = nil
        onPendingApprovalsChanged = nil
        onPendingQuestionsChanged = nil
        onModelLoaded = nil
        onDownloadUpdated = nil
        onBrowserCommand = nil
        isPreviewAttached = false
    }

    func reloadHistory() async {
        let generation = connectionGeneration
        await loadHistory(generation: generation)
    }

    func refreshHistoryNow() async {
        guard isAttached else { return }
        let generation = connectionGeneration
        let clocks = clocksNow
        beginHistoryFetch()
        defer { endHistoryFetch() }

        do {
            let detail = try await apiClient.fetchSessionDetail(id: sessionID)
            guard !Task.isCancelled, isAttached, generation == connectionGeneration else { return }
            applySessionDetail(detail, askedAt: clocks)
        } catch {
            guard !error.isCancellation, isAttached else { return }
            if let apiError = error as? APIError, apiError.isTerminalAuthOrNotFound {
                stopOnTerminalError(apiError)
            } else if generation == connectionGeneration {
                connectionError = error
            }
        }
    }

    private func beginHistoryFetch() {
        activeHistoryFetchCount += 1
        isLoadingHistory = true
    }

    private func endHistoryFetch() {
        activeHistoryFetchCount = max(0, activeHistoryFetchCount - 1)
        isLoadingHistory = activeHistoryFetchCount > 0
    }

    private func loadHistory(generation: Int) async {
        guard generation == connectionGeneration, shouldStayConnected else { return }
        let clocks = clocksNow
        beginHistoryFetch()
        defer { endHistoryFetch() }

        do {
            let detail = try await apiClient.fetchSessionDetail(id: sessionID)
            guard !Task.isCancelled,
                  generation == connectionGeneration,
                  shouldStayConnected else {
                return
            }

            applySessionDetail(detail, askedAt: clocks)
        } catch {
            guard !error.isCancellation, generation == connectionGeneration else { return }
            if let apiError = error as? APIError, apiError.isTerminalAuthOrNotFound {
                stopOnTerminalError(apiError)
            } else {
                connectionError = error
            }
        }
    }

    /// How far each kind of news was when an answer was asked for.
    private struct Clocks {
        let event: UInt64
        let state: UInt64
        let work: UInt64
        let count: Int
        let history: UInt64
    }

    private var clocksNow: Clocks {
        Clocks(event: eventClock, state: stateClock, work: workClock, count: messages.count, history: historyClock)
    }

    private func applySessionDetail(_ detail: SessionDetail, askedAt: Clocks) {
        guard askedAt.history == historyClock else { return }
        // A helper installed in the meantime may predate conversation revisions.
        if detail.historyRevision == nil { historyRevision = 0 }
        flushPendingDeltas()
        guard acceptHistory(detail, previousCount: askedAt.count) else { return }
        if eventClock == askedAt.event { guestSuggestions = [] }
        for item in detail.suggestions { receiveSuggestion(item) }
        if !hasHistory { hasHistory = true }

        if eventClock == askedAt.event {
            // No live socket events arrived during the fetch: install authoritative snapshot state.
            pendingApprovals = detail.pendingApprovals
            pendingQuestions = detail.pendingQuestions
            queuedSteers = detail.queuedSteers
            cancellingSteerIDs = cancellingSteerIDs.filter { id in
                detail.queuedSteers.contains(where: { $0.id == id })
            }
            planSteps = detail.session.planSteps
            if let focus = detail.session.currentFocus,
               !focus.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty {
                currentFocus = focus
            } else {
                currentFocus = nil
            }

            // Derive authoritative agentState from SessionDetail.activeState & isActive (H15).
            if stateClock != askedAt.state {
                // The Mac has said something newer in the meantime.
            } else if detail.activeState.isActive {
                agentState = detail.activeState
                statusDetail = detail.activeDetail ?? statusDetail
            } else if !pendingApprovals.isEmpty {
                agentState = .waitingApproval
            } else if !pendingQuestions.isEmpty {
                agentState = .waitingAnswer
            } else if detail.isActive {
                agentState = .thinking
            } else {
                agentState = .idle
                statusDetail = nil
            }
            if agentState != .loadingModel && modelLoadProgress != nil {
                modelLoadProgress = nil
                activeLoadModelID = nil
            }
        } else {
            // Newer live events arrived while REST snapshot was in flight:
            // preserve live state while backfilling plan/focus if still empty (H15).
            if planSteps.isEmpty && !detail.session.planSteps.isEmpty {
                planSteps = detail.session.planSteps
            }
            if currentFocus == nil,
               let focus = detail.session.currentFocus,
               !focus.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty {
                currentFocus = focus
            }
        }

        if agentState.isActive {
            lastRun = nil
            if let raw = detail.activeStartedAt ?? detail.session.activeStartedAt,
               let parsed = TimestampFormatter.parse(raw) {
                activityStartedAt = parsed
            } else if activityStartedAt == nil {
                activityStartedAt = Date()
            }
        } else {
            activityStartedAt = nil
            if let run = detail.session.lastRun { lastRun = run }
        }

        rebuildOwnershipMaps(from: messages)
        var session = detail.session
        if workClock == askedAt.work { show(session.work) } else { session.work = work }
        onSessionUpdated?(session)
        onPendingApprovalsChanged?(!pendingApprovals.isEmpty)
        onPendingQuestionsChanged?(!pendingQuestions.isEmpty)
        connectionError = nil
    }

    /// Does one of the steps the session offers. Returns whether it was done; if not, why it was
    /// not stands in `lastError`. `nil` from a helper that cannot do them itself.
    ///
    /// - Parameters:
    ///   - shown: how the session stood on screen.
    ///   - agent: who takes over, instead of the one that was offered.
    func carryOut(_ step: Work.Action, shown: Work?, message: String? = nil, agent chosen: String? = nil, model: String? = nil) async -> Bool? {
        do {
            let reply: Work?
            if step == .switch || step == .cleanSwitch {
                let agent = chosen ?? shown?.offers(step)?.agentID ?? shown?.next?.agentID
                reply = try await apiClient.carryOutStep(
                    step,
                    sessionID: sessionID,
                    shown: shown,
                    message: message,
                    agent: agent,
                    model: model,
                    clean: step == .cleanSwitch
                )
            } else {
                reply = try await apiClient.carryOut(step, sessionID: sessionID, shown: shown, message: message)
            }
            if let new = reply { take(new) }
            putAwayNotice()
            // Without its copy the session stands in another folder.
            if step == .cleanUp { await refreshHistoryNow() }
            return true
        } catch {
            guard !error.isCancellation else { return false }
            if let code = (error as? APIError)?.statusCode, code == 404 || code == 405 { return nil }
            putAwayNotice()
            if case let .refused(reason, new)? = error as? APIError {
                take(new)
                refusal = reason
            } else {
                lastError = error.localizedDescription
            }
            return false
        }
    }

    /// News of where the session stands, from the connection or as the answer to a step.
    func take(_ new: Work) {
        workClock += 1
        show(new)
        onWorkUpdated?(new)
    }

    /// The words about the work that just ended come right after it ended. Until then what stood
    /// there stays, so that nothing flashes up in between.
    private func settle(for time: Duration = .milliseconds(1200)) {
        guard work != nil else { return }
        isSettling = true
        settling?.cancel()
        settling = Task { [weak self] in
            try? await Task.sleep(for: time)
            guard !Task.isCancelled else { return }
            self?.isSettling = false
        }
    }

    /// The run that `work` is about has just ended here, or is about to begin.
    func isBetweenRuns(_ work: Work?) -> Bool {
        isSettling || Self.isAboutToBegin(work, state: agentState, messages: messages, last: lastRun)
    }

    /// A message was sent, from here or from another device, and the Mac says already that it
    /// works. How the run before that ended is no news any more.
    nonisolated static func isAboutToBegin(_ work: Work?, state: AgentState, messages: [ChatMessage], last run: LastRun?) -> Bool {
        guard work?.isAboutTheRun == true, !state.isActive, let last = messages.last(where: { $0.role != .tool }), last.role == .user else { return false }
        guard let end = run?.endedAt.flatMap(TimestampFormatter.parse), let said = TimestampFormatter.parse(last.createdAt) else { return true }
        return said > end
    }

    private func show(_ new: Work?) {
        let isAboutTheRun = new?.isAboutTheRun == true
        let isNewRun = isAboutTheRun && work?.isAboutTheRun != true && !agentState.isActive
        if isSettling, !isAboutTheRun {
            settling?.cancel()
            isSettling = false
        }
        // It said why something was not possible as things stood then.
        if new?.why != work?.why { refusal = nil }
        // What an earlier run printed is not about this one.
        if new?.checks?.state == .running, work?.checks?.state != .running { checkOutput.clear() }
        if work != new { work = new }
        // The run itself follows in a moment. A copy of a large folder can take longer.
        if isNewRun { settle(for: .seconds(15)) }
    }

    func acceptHistory(_ detail: SessionDetail, previousCount: Int) -> Bool {
        let change = HistoryChange.decide(current: historyRevision, incoming: detail.historyRevision)
        guard change != .stale else { return false }
        historyRevision = detail.historyRevision ?? 0
        if forks != detail.forks { forks = detail.forks }
        if delivery != detail.delivery { delivery = detail.delivery }
        conversationTitle = detail.session.title
        if isAttached { Outbox.shared.connected(apiClient) }
        quoteIDs = detail.quoteIDs ?? [:]
        let fetched = detail.messages

        let localByID = Dictionary(messages.map { ($0.id, $0) }, uniquingKeysWith: { _, latest in latest })
        let fetchedIDs = Set(fetched.map(\.id))

        var merged: [ChatMessage] = []
        merged.reserveCapacity(max(fetched.count, messages.count))

        // Authoritative server order (SQLite seq ASC) is always the base order.
        for serverMsg in fetched {
            if let localMsg = localByID[serverMsg.id] {
                merged.append(mergeMessage(server: serverMsg, local: localMsg))
            } else {
                merged.append(serverMsg)
            }
        }

        // Append (never prepend) any brand-new live messages not yet in the REST snapshot.
        for localMsg in messages.dropFirst(change == .replace ? previousCount : 0) where !fetchedIDs.contains(localMsg.id) {
            merged.append(localMsg)
        }

        if merged != messages {
            streamRevision += 1
            messages = merged
            rebuildOwnershipMaps(from: messages)
        } else {
            rebuildOwnershipMaps(from: messages)
        }
        return true
    }

    func mergeMessage(server: ChatMessage, local: ChatMessage) -> ChatMessage {
        var result = server

        if local.content.count > result.content.count {
            result.content = local.content
        }
        let localReasoningCount = local.reasoningContent?.count ?? 0
        let serverReasoningCount = result.reasoningContent?.count ?? 0
        if localReasoningCount > serverReasoningCount {
            result.reasoningContent = local.reasoningContent
        }
        if local.imageDataURLs.count > result.imageDataURLs.count {
            result.imageDataURLs = local.imageDataURLs
        }
        if local.audioClips.count > result.audioClips.count {
            result.audioClips = local.audioClips
        }
        result.thinkingSeconds = server.thinkingSeconds ?? local.thinkingSeconds

        if !local.toolCalls.isEmpty {
            let localToolsByID = Dictionary(local.toolCalls.map { ($0.id, $0) }, uniquingKeysWith: { _, latest in latest })
            let serverToolIDs = Set(result.toolCalls.map(\.id))

            var mergedTools: [ToolCallItem] = []
            mergedTools.reserveCapacity(max(result.toolCalls.count, local.toolCalls.count))

            for serverTool in result.toolCalls {
                if let localTool = localToolsByID[serverTool.id] {
                    mergedTools.append(mergeToolCall(server: serverTool, local: localTool))
                } else {
                    mergedTools.append(serverTool)
                }
            }

            for localTool in local.toolCalls where !serverToolIDs.contains(localTool.id) {
                mergedTools.append(localTool)
            }

            result.toolCalls = mergedTools
        }

        return result
    }

    private func mergeToolCall(server: ToolCallItem, local: ToolCallItem) -> ToolCallItem {
        let serverRank = toolStatusRank(server.status)
        let localRank = toolStatusRank(local.status)

        var result: ToolCallItem
        if localRank > serverRank {
            result = local
            if result.diffPreview == nil { result.diffPreview = server.diffPreview }
            if result.approvalID == nil { result.approvalID = server.approvalID }
            if result.questionID == nil { result.questionID = server.questionID }
            if (server.output?.count ?? 0) > (result.output?.count ?? 0) {
                result.output = server.output
            }
            if server.argumentsJSON.count > result.argumentsJSON.count {
                result.argumentsJSON = server.argumentsJSON
            }
        } else {
            result = server
            if result.diffPreview == nil { result.diffPreview = local.diffPreview }
            if result.approvalID == nil { result.approvalID = local.approvalID }
            if result.questionID == nil { result.questionID = local.questionID }
            if localRank == serverRank && (local.output?.count ?? 0) > (result.output?.count ?? 0) {
                result.output = local.output
            }
            if local.argumentsJSON.count > result.argumentsJSON.count {
                result.argumentsJSON = local.argumentsJSON
            }
        }
        return result
    }

    private func toolStatusRank(_ status: ToolCallStatus) -> Int {
        switch status {
        case .pendingApproval, .waitingAnswer:
            return 0
        case .running:
            return 1
        case .completed, .rejected, .error:
            return 2
        }
    }

    private func rebuildOwnershipMaps(from msgs: [ChatMessage]) {
        var newApprovalOwners: [String: String] = [:]
        var newQuestionOwners: [String: String] = [:]
        for msg in msgs {
            for tc in msg.toolCalls {
                if let aid = tc.approvalID {
                    newApprovalOwners[aid] = msg.id
                }
                if let qid = tc.questionID {
                    newQuestionOwners[qid] = msg.id
                }
            }
        }
        approvalMessageIDs = newApprovalOwners
        questionMessageIDs = newQuestionOwners
    }

    private var hasActiveTransport: Bool {
        webSocketTask != nil || (wormholeClient != nil && wormholeChannelID != nil)
    }

    private func closeActiveWormholeChannel() {
        let client = wormholeClient
        let channelID = wormholeChannelID
        wormholeClient = nil
        wormholeChannelID = nil
        if let client, let channelID {
            Task {
                await client.closeChannel(channelID: channelID)
            }
        }
    }

    private func ensureConnected() async {
        if connectionState.isConnected, hasActiveTransport {
            return
        }
        if let existingTask = connectTask {
            await existingTask.value
            return
        }
        guard shouldStayConnected else { return }
        connectionGeneration += 1
        let generation = connectionGeneration
        let task = Task { [weak self] in
            guard let self else { return }
            defer {
                if self.connectionGeneration == generation {
                    self.connectTask = nil
                }
            }
            await self.openSocket(generation: generation)
        }
        connectTask = task
        await task.value
    }

    private enum WormholeOpenOutcome {
        case connected
        case cancelled
        case terminalError(Error)
        case transientError(Error)
    }

    private func openSocket(generation: Int) async {
        guard shouldStayConnected, generation == connectionGeneration, !Task.isCancelled else { return }

        receiveTask?.cancel()
        receiveTask = nil
        heartbeatTask?.cancel()
        heartbeatTask = nil
        webSocketTask?.cancel(with: .goingAway, reason: nil)
        webSocketTask = nil
        closeActiveWormholeChannel()
        awaitingPongSince = nil

        if reconnectAttempt == 0 {
            connectionState = .connecting
        } else {
            connectionState = .reconnecting(attempt: reconnectAttempt)
        }

        // Try each configured route once per connection attempt (LAN -> Tailscale -> Wormhole)
        // before applying reconnect backoff (Astra #14).
        let routes = await apiClient.sessionFailoverRoutes(preferStandardOrder: reconnectAttempt > 0)
        guard !Task.isCancelled, generation == connectionGeneration, shouldStayConnected else { return }

        guard !routes.isEmpty else {
            connectionError = APIError.notConfigured
            scheduleReconnect(generation: generation)
            return
        }

        var failures: [Error] = []

        for route in routes {
            guard !Task.isCancelled, generation == connectionGeneration, shouldStayConnected else { return }

            let transport: SessionTransportTarget
            do {
                guard let prepared = try await apiClient.prepareTransport(
                    for: route,
                    path: socketPath,
                    timeout: route == .wormhole ? 6.0 : 3.0
                ) else {
                    continue
                }
                transport = prepared
            } catch is CancellationError {
                return
            } catch {
                // Unauthenticated /health probe failure on one candidate must never halt failover.
                failures.append(error)
                continue
            }

            guard !Task.isCancelled, generation == connectionGeneration, shouldStayConnected else { return }

            switch transport {
            case let .directWebSocket(request):
                let task = urlSession.webSocketTask(with: request)
                task.maximumMessageSize = Self.maxWebSocketMessageBytes
                webSocketTask = task
                task.resume()

                do {
                    try await sendEncodedEvent(language.openingPing(), via: task)
                    guard !Task.isCancelled,
                          generation == connectionGeneration,
                          webSocketTask === task,
                          shouldStayConnected else {
                        task.cancel(with: .goingAway, reason: nil)
                        if webSocketTask === task && generation == connectionGeneration {
                            webSocketTask = nil
                        }
                        return
                    }
                    if isPreviewAttached {
                        try await sendEvent(.previewAttached, via: task)
                        guard !Task.isCancelled,
                              generation == connectionGeneration,
                              webSocketTask === task,
                              shouldStayConnected else {
                            task.cancel(with: .goingAway, reason: nil)
                            if webSocketTask === task && generation == connectionGeneration {
                                webSocketTask = nil
                            }
                            return
                        }
                    }
                    await apiClient.setActiveRoute(route)
                    guard !Task.isCancelled,
                          generation == connectionGeneration,
                          webSocketTask === task,
                          shouldStayConnected else {
                        task.cancel(with: .goingAway, reason: nil)
                        if webSocketTask === task && generation == connectionGeneration {
                            webSocketTask = nil
                        }
                        return
                    }
                    connectionState = .connected
                    reconnectAttempt = 0
                    let now = Date()
                    awaitingPongSince = now
                    lastEventReceivedAt = now
                    connectionError = nil
                    startReceiveLoop(for: task, generation: generation)
                    startHeartbeat(generation: generation)
                    return
                } catch {
                    task.cancel(with: .abnormalClosure, reason: nil)
                    guard generation == connectionGeneration else { return }
                    if webSocketTask === task {
                        webSocketTask = nil
                    }
                    if isTerminalSocketFailure(task: task, error: error) {
                        stopOnTerminalError(terminalError(for: task, fallback: error))
                        return
                    }
                    failures.append(error)
                    continue
                }

            case let .channel(client):
                let outcome = await openWormholeChannel(client: client, generation: generation)
                switch outcome {
                case .connected:
                    await apiClient.setActiveRoute(route)
                    return
                case .cancelled:
                    return
                case let .terminalError(error):
                    guard generation == connectionGeneration else { return }
                    stopOnTerminalError(error)
                    return
                case let .transientError(error):
                    failures.append(error)
                    continue
                }
            }
        }

        guard !Task.isCancelled, generation == connectionGeneration, shouldStayConnected else { return }
        failures.removeAll(where: \.isCancellation)
        connectionError = failures.isEmpty ? APIError.networkError("Couldn’t connect to your computer.") : APIClient.worst(failures)
        scheduleReconnect(generation: generation)
    }

    private var socketPath: String { "/ws/sessions/\(sessionID)" }

    private func openWormholeChannel(client: MacChannel, generation: Int) async -> WormholeOpenOutcome {
        let channelID = UUID().uuidString.lowercased()
        do {
            try await client.openChannel(channelID: channelID, path: socketPath, timeout: 8.0)

            // Verify the channel with an initial ping BEFORE publishing it into shared state,
            // and close ONLY the locally captured (client, channelID) if superseded (Astra #12).
            try await sendEncodedEvent(language.openingPing(), via: client, channelID: channelID)

            guard !Task.isCancelled,
                  generation == connectionGeneration,
                  shouldStayConnected else {
                await client.closeChannel(channelID: channelID)
                return .cancelled
            }

            wormholeClient = client
            wormholeChannelID = channelID
            connectionState = .connected
            reconnectAttempt = 0
            let now = Date()
            awaitingPongSince = now
            lastEventReceivedAt = now
            connectionError = nil
            startHeartbeat(generation: generation)
            // Only now, so that nothing it says is lost.
            await client.listen(
                channelID: channelID,
                onEvent: { [weak self] payloadData in
                    self?.handleIncomingWormholeEvent(
                        payloadData, client: client, channelID: channelID, generation: generation
                    )
                },
                onClose: { [weak self] code, reason in
                    self?.handleWormholeChannelClosed(
                        code: code, reason: reason, client: client, channelID: channelID, generation: generation
                    )
                }
            )
            return .connected
        } catch {
            await client.closeChannel(channelID: channelID)
            guard generation == connectionGeneration, !error.isCancellation else { return .cancelled }
            // Somebody on this one way could pretend that the Mac does not know this phone.
            let mayBeFalse = error as? MacChannelError == .notKnown
            let error = APIError.from(error)
            let isTerminal = (error as? APIError)?.isTerminalAuthOrNotFound == true && !mayBeFalse
            return isTerminal ? .terminalError(error) : .transientError(error)
        }
    }

    private func handleIncomingWormholeEvent(
        _ data: Data,
        client: MacChannel,
        channelID: String,
        generation: Int
    ) {
        guard generation == connectionGeneration,
              wormholeClient === client,
              wormholeChannelID == channelID,
              shouldStayConnected else {
            return
        }
        awaitingPongSince = nil
        lastEventReceivedAt = Date()
        handleIncomingData(data)
    }

    private func handleWormholeChannelClosed(
        code: Int,
        reason: String,
        client: MacChannel,
        channelID: String,
        generation: Int
    ) {
        guard generation == connectionGeneration,
              wormholeClient === client,
              wormholeChannelID == channelID else {
            return
        }
        wormholeClient = nil
        wormholeChannelID = nil

        switch code {
        case 4401:
            stopOnTerminalError(APIError.unauthorized)
        case 4403:
            stopOnTerminalError(APIError.forbidden(reason))
        case 4404:
            stopOnTerminalError(APIError.serverError(statusCode: 404, message: reason))
        default:
            handleSocketFailure(
                APIError.networkError(reason.isEmpty ? "Connection closed." : reason),
                generation: generation,
                task: nil
            )
        }
    }

    private func startReceiveLoop(for task: URLSessionWebSocketTask, generation: Int) {
        receiveTask?.cancel()
        receiveTask = Task { [weak self] in
            while !Task.isCancelled {
                do {
                    let message = try await task.receive()
                    guard let self else { break }
                    guard self.connectionGeneration == generation,
                          self.webSocketTask === task,
                          self.shouldStayConnected else {
                        break
                    }
                    self.awaitingPongSince = nil
                    self.lastEventReceivedAt = Date()
                    switch message {
                    case let .string(text):
                        if let data = text.data(using: .utf8) {
                            self.handleIncomingData(data)
                        }
                    case let .data(data):
                        self.handleIncomingData(data)
                    @unknown default:
                        break
                    }
                } catch {
                    guard let self else { break }
                    if !Task.isCancelled,
                       self.connectionGeneration == generation,
                       self.webSocketTask === task,
                       self.shouldStayConnected {
                        self.handleSocketFailure(error, generation: generation, task: task)
                    }
                    break
                }
            }
        }
    }

    private func startHeartbeat(generation: Int) {
        guard backgroundedAt == nil else { return }
        heartbeatTask?.cancel()
        heartbeatTask = Task { [weak self] in
            while !Task.isCancelled {
                try? await Task.sleep(nanoseconds: Self.heartbeatIntervalNanoseconds)
                guard !Task.isCancelled, let self else { break }
                guard self.connectionGeneration == generation,
                      self.hasActiveTransport,
                      self.shouldStayConnected else {
                    break
                }

                // Detect unresponsive connection when previous ping received no pong (M02).
                if let sentAt = self.awaitingPongSince,
                   Date().timeIntervalSince(sentAt) >= Self.pongTimeoutSeconds {
                    self.handleSocketFailure(
                        APIError.networkError("Connection to your computer timed out."),
                        generation: generation,
                        task: self.webSocketTask
                    )
                    break
                }

                // Staleness safety net: pull latest history when active and quiet for >10s.
                if self.agentState.isActive && Date().timeIntervalSince(self.lastEventReceivedAt) > 10 {
                    Task { [weak self] in
                        await self?.refreshHistoryNow()
                    }
                }

                self.awaitingPongSince = Date()
                do {
                    try await self.sendEvent(.ping)
                } catch {
                    if !Task.isCancelled,
                       self.connectionGeneration == generation,
                       self.shouldStayConnected {
                        self.handleSocketFailure(error, generation: generation, task: self.webSocketTask)
                    }
                    break
                }
            }
        }
    }

    private func handleSocketFailure(_ error: Error, generation: Int, task: URLSessionWebSocketTask?) {
        guard generation == connectionGeneration else { return }
        if let task, webSocketTask !== task, webSocketTask != nil {
            return
        }

        heartbeatTask?.cancel()
        heartbeatTask = nil
        receiveTask?.cancel()
        receiveTask = nil
        let failedTask = task ?? webSocketTask
        webSocketTask?.cancel(with: .abnormalClosure, reason: nil)
        webSocketTask = nil
        closeActiveWormholeChannel()
        awaitingPongSince = nil
        onRunInterruptedOrFailed?()

        if let failedTask, isTerminalSocketFailure(task: failedTask, error: error) {
            stopOnTerminalError(terminalError(for: failedTask, fallback: error))
            return
        }

        if shouldStayConnected {
            scheduleReconnect(generation: generation)
        } else {
            connectionState = .disconnected
        }
    }

    nonisolated static func jitteredBackoff(
        attempt: Int,
        cap: TimeInterval = 15.0,
        randomFactor: Double = Double.random(in: 0.75...1.25)
    ) -> TimeInterval {
        let base = min(pow(2.0, Double(max(0, attempt - 1))), cap)
        return base * randomFactor
    }

    nonisolated static func utf8Prefix(_ string: String, maxBytes: Int) -> String {
        guard maxBytes > 0 else { return "" }
        if string.utf8.count <= maxBytes { return string }
        let utf8 = string.utf8
        var end = utf8.index(utf8.startIndex, offsetBy: maxBytes)
        while end > utf8.startIndex, end.samePosition(in: string) == nil {
            end = utf8.index(before: end)
        }
        return String(string[..<end])
    }

    private func scheduleReconnect(generation: Int) {
        guard backgroundedAt == nil else { return }
        guard shouldStayConnected, generation == connectionGeneration else { return }
        reconnectTask?.cancel()
        reconnectAttempt += 1
        connectionState = .reconnecting(attempt: reconnectAttempt)
        let delaySeconds = Self.jitteredBackoff(attempt: reconnectAttempt)
        reconnectTask = Task { [weak self] in
            try? await Task.sleep(nanoseconds: UInt64(delaySeconds * 1_000_000_000))
            guard !Task.isCancelled, let self else { return }
            guard self.shouldStayConnected, self.connectionGeneration == generation else { return }

            self.connectionGeneration += 1
            let nextGeneration = self.connectionGeneration
            let reconnectConnectTask = Task { [weak self] in
                guard let self else { return }
                defer {
                    if self.connectionGeneration == nextGeneration {
                        self.connectTask = nil
                    }
                }
                await self.openSocket(generation: nextGeneration)
                guard !Task.isCancelled,
                      self.connectionGeneration == nextGeneration,
                      self.connectionState.isConnected else {
                    return
                }
                await self.loadHistory(generation: nextGeneration)
            }
            self.connectTask = reconnectConnectTask
            await reconnectConnectTask.value
        }
    }

    private func isTerminalSocketFailure(task: URLSessionWebSocketTask, error: Error) -> Bool {
        if let apiError = error as? APIError, apiError.isTerminalAuthOrNotFound {
            return true
        }
        if task.closeCode == .policyViolation {
            return true
        }
        if let http = task.response as? HTTPURLResponse {
            return http.statusCode == 401 || http.statusCode == 403 || http.statusCode == 404
        }
        return false
    }

    private func terminalError(for task: URLSessionWebSocketTask, fallback: Error) -> Error {
        if let http = task.response as? HTTPURLResponse {
            switch http.statusCode {
            case 401:
                return APIError.unauthorized
            case 403:
                return APIError.forbidden(Copy.Socket.yourMacDeniedAccessToThis)
            case 404:
                return APIError.serverError(statusCode: 404, message: Copy.Socket.thisSessionNoLongerExistsOn)
            default:
                break
            }
        }
        if task.closeCode == .policyViolation {
            return APIError.forbidden(Copy.Socket.yourMacClosedTheConnectionTo)
        }
        return fallback
    }

    private func stopOnTerminalError(_ error: Error) {
        shouldStayConnected = false
        needsManualRetry = true
        connectionGeneration += 1
        connectTask?.cancel()
        connectTask = nil
        reconnectTask?.cancel()
        reconnectTask = nil
        heartbeatTask?.cancel()
        heartbeatTask = nil
        receiveTask?.cancel()
        receiveTask = nil
        webSocketTask?.cancel(with: .normalClosure, reason: nil)
        webSocketTask = nil
        closeActiveWormholeChannel()
        awaitingPongSince = nil
        connectionState = .disconnected
        connectionError = error
        onRunInterruptedOrFailed?()
    }

    // MARK: - Outgoing Actions

    nonisolated static func encodeValidatedEvent(
        _ event: ClientEvent,
        using encoder: JSONEncoder = JSONEncoder()
    ) throws -> Data {
        let embeddedAudio: AudioPayload?
        switch event {
        case let .sendMessage(_, _, _, _, audio, _, _), let .steer(_, _, _, _, _, audio, _, _):
            embeddedAudio = audio
        default:
            embeddedAudio = nil
        }
        if let embeddedAudio {
            if embeddedAudio.exceedsSizeLimit {
                throw ClientEventValidationError.audioClipTooLarge
            }
            if embeddedAudio.exceedsDurationLimit {
                throw ClientEventValidationError.audioClipTooLong
            }
        }
        let data = try encoder.encode(event)
        if data.count > maxOutgoingFrameBytes {
            throw ClientEventValidationError.frameTooLarge(bytes: data.count, limit: maxOutgoingFrameBytes)
        }
        return data
    }

    private static func validationMessage(for error: ClientEventValidationError) -> String {
        switch error {
        case .audioClipTooLarge: return Copy.Speaking.audioTooLarge
        case .audioClipTooLong: return Copy.Speaking.audioTooLong
        case .frameTooLarge: return Copy.Speaking.messageTooLarge
        }
    }

    nonisolated static func outgoingSendMessageEvent(
        content: String,
        images: [String],
        attachments: [MessageAttachment] = [],
        pins: [PreviewPin] = [],
        audio: AudioPayload? = nil,
        worker: TurnWorker? = nil,
        times: LiveTimes? = nil
    ) -> ClientEvent? {
        let trimmed = content.trimmingCharacters(in: .whitespacesAndNewlines)
        let capped = MessageAttachment.capped(attachments)
        guard pins.count <= PreviewPin.maxPerMessage,
              !trimmed.isEmpty || !images.isEmpty || !capped.isEmpty || !pins.isEmpty || audio != nil else {
            return nil
        }
        return .sendMessage(content: trimmed, images: images, attachments: capped, pins: pins, audio: audio, worker: worker, times: times)
    }

    nonisolated static func outgoingSteerEvent(
        content: String,
        mode: SteerMode,
        images: [String] = [],
        attachments: [MessageAttachment] = [],
        pins: [PreviewPin] = [],
        audio: AudioPayload? = nil,
        worker: TurnWorker? = nil,
        times: LiveTimes? = nil
    ) -> ClientEvent? {
        let trimmed = content.trimmingCharacters(in: .whitespacesAndNewlines)
        let capped = MessageAttachment.capped(attachments)
        guard pins.count <= PreviewPin.maxPerMessage,
              !trimmed.isEmpty || !images.isEmpty || !capped.isEmpty || !pins.isEmpty || audio != nil else {
            return nil
        }
        return .steer(content: trimmed, mode: mode, images: images, attachments: capped, pins: pins, audio: audio, worker: worker, times: times)
    }

    /// Check again before clearing any draft, including after a reconnect to an older helper.
    func checkWorker(_ worker: TurnWorker?) async -> Bool {
        guard let worker else { return turnWorker == nil }
        let current = try? worker.refreshed(from: await apiClient.turnWorkers(sessionID))
        guard turnWorker == worker else { return false }
        if let current {
            turnWorker = current
            return current.blocked == nil
        }
        turnWorker?.blocked = Copy.Screen.workerGone
        return false
    }

    /// Takes the documents of a draft to the Mac, however long that is. False when one isn't there, and why as `lastError`.
    /// Whoever leaves the page meanwhile, or has no connection, finds the message among those that wait.
    func bringDocuments(of draft: String) async -> Bool {
        guard !PastedDraft(draft).given.isEmpty else { return true }
        if let opening = connectTask { await opening.value }
        guard connectionState.isConnected, hasActiveTransport else { return false }
        return await withDocuments(draft, []) != nil
    }

    /// A message that was taken back, as it stood in the box.
    func again(_ steer: QueuedSteer) async -> String {
        let server = await apiClient.givenServer()
        return PastedDraft.add(steer.attachments.compactMap { GivenFiles.shared.again($0, on: server) }, to: steer.content)
    }

    /// The documents of a draft go first, and the message names them. Until all of them are there it stays in the box.
    private func withDocuments(_ draft: String, _ attachments: [MessageAttachment]) async -> (String, [MessageAttachment])? {
        let parts = PastedDraft(draft)
        guard !parts.given.isEmpty else { return (draft, attachments) }
        do {
            return (parts.said, attachments + (try await GivenFiles.shared.arrived(parts.given, through: apiClient)))
        } catch {
            if !(error is CancellationError) { lastError = error.localizedDescription }
            return nil
        }
    }

    @discardableResult
    func sendMessage(
        content: String,
        images: [String],
        attachments: [MessageAttachment] = [],
        pins: [PreviewPin] = [],
        audio: AudioPayload? = nil,
        worker: TurnWorker? = nil,
        times: LiveTimes? = nil
    ) async -> Bool {
        guard pins.count <= PreviewPin.maxPerMessage else {
            lastError = Copy.Preview.pinLimit
            return false
        }
        let documents = PastedDraft(content).given
        guard let (content, attachments) = await withDocuments(content, attachments) else { return false }
        guard let event = Self.outgoingSendMessageEvent(
            content: content,
            images: images,
            attachments: attachments,
            pins: pins,
            audio: audio,
            worker: worker,
            times: times
        ) else {
            return false
        }

        let encodedData: Data
        do {
            encodedData = try Self.encodeValidatedEvent(event, using: encoder)
        } catch let error as ClientEventValidationError {
            lastError = Self.validationMessage(for: error)
            return false
        } catch {
            lastError = Copy.Socket.yourMessageIsntSentYet("\(error.localizedDescription)")
            return false
        }

        if !connectionState.isConnected {
            await ensureConnected()
        }

        let generation = connectionGeneration
        guard hasActiveTransport, connectionState.isConnected else {
            lastError = Copy.Socket.yourMacIsntRespondingYourMessage
            return false
        }

        guard !Task.isCancelled else { return false }
        do {
            try await sendEncodedEvent(encodedData)
            if activityStartedAt == nil {
                activityStartedAt = Date()
            }
            lastError = nil
            GivenFiles.shared.sent(documents)
            return true
        } catch {
            lastError = Copy.Socket.yourMessageIsntSentYet("\(error.localizedDescription)")
            handleSocketFailure(error, generation: generation, task: webSocketTask)
            return false
        }
    }

    @discardableResult
    func sendSteer(
        content: String,
        mode: SteerMode,
        images: [String] = [],
        attachments: [MessageAttachment] = [],
        pins: [PreviewPin] = [],
        audio: AudioPayload? = nil,
        worker: TurnWorker? = nil,
        times: LiveTimes? = nil
    ) async -> Bool {
        guard pins.count <= PreviewPin.maxPerMessage else {
            lastError = Copy.Preview.pinLimit
            return false
        }
        let documents = PastedDraft(content).given
        guard let (content, attachments) = await withDocuments(content, attachments) else { return false }
        guard let event = Self.outgoingSteerEvent(
            content: content,
            mode: mode,
            images: images,
            attachments: attachments,
            pins: pins,
            audio: audio,
            worker: worker,
            times: times
        ) else {
            return false
        }

        let encodedData: Data
        do {
            encodedData = try Self.encodeValidatedEvent(event, using: encoder)
        } catch let error as ClientEventValidationError {
            lastError = Self.validationMessage(for: error)
            return false
        } catch {
            lastError = Copy.Socket.yourMessageIsntSentYet("\(error.localizedDescription)")
            return false
        }

        if !connectionState.isConnected {
            await ensureConnected()
        }

        let generation = connectionGeneration
        guard hasActiveTransport, connectionState.isConnected else {
            lastError = Copy.Socket.yourMacIsntRespondingYourMessage
            return false
        }

        guard !Task.isCancelled else { return false }
        do {
            try await sendEncodedEvent(encodedData)
            lastError = nil
            GivenFiles.shared.sent(documents)
            return true
        } catch {
            lastError = Copy.Socket.yourMessageIsntSentYet("\(error.localizedDescription)")
            handleSocketFailure(error, generation: generation, task: webSocketTask)
            return false
        }
    }

    /// Marks the Mac Preview view attached on the direct local socket (never sent from phones).
    func sendPreviewAttached() async {
        isPreviewAttached = true
        guard connectionState.isConnected, let task = webSocketTask else { return }
        let generation = connectionGeneration
        do {
            try await sendEvent(.previewAttached, via: task)
        } catch {
            if webSocketTask === task {
                handleSocketFailure(error, generation: generation, task: task)
            }
        }
    }

    /// Marks the Mac Preview view detached on the direct local socket.
    func sendPreviewDetached() async {
        isPreviewAttached = false
        guard connectionState.isConnected, let task = webSocketTask else { return }
        let generation = connectionGeneration
        do {
            try await sendEvent(.previewDetached, via: task)
        } catch {
            if webSocketTask === task {
                handleSocketFailure(error, generation: generation, task: task)
            }
        }
    }

    func putBack(_ callID: String) async {
        do {
            try await apiClient.putBack(sessionID: sessionID, callID: callID)
        } catch {
            lastError = error.localizedDescription
        }
    }

    func moveSteer(_ id: String, to target: String, group: String, order: [String]) async {
        guard cancellingSteerIDs.isDisjoint(with: order),
              order == queuedSteers.filter({ $0.queueGroup == group }).map(\.id) else { return }
        cancellingSteerIDs.formUnion(order)
        defer { cancellingSteerIDs.subtract(order) }
        do {
            try await apiClient.moveSteer(sessionID: sessionID, id: id, group: group, order: order, target: target)
        } catch { lastError = error.localizedDescription }
    }

    func changeSteer(_ steer: QueuedSteer, original: String, content: String?) async -> Bool {
        guard !cancellingSteerIDs.contains(steer.id), queuedSteers.contains(steer) else { return false }
        cancellingSteerIDs.insert(steer.id)
        defer { cancellingSteerIDs.remove(steer.id) }
        do {
            try await apiClient.changeSteer(sessionID: sessionID, id: steer.id, original: original, content: content)
            return true
        } catch {
            lastError = error.localizedDescription
            return false
        }
    }

    /// Keeps the queued steer visible until the server acknowledges with `steer_cancelled` (M01).
    @discardableResult
    func cancelSteer(steerID: String) async -> Bool {
        guard !cancellingSteerIDs.contains(steerID) else { return false }
        guard hasActiveTransport, connectionState.isConnected else {
            lastError = Copy.Socket.yourMacIsntRespondingTheMessage
            return false
        }
        cancellingSteerIDs.insert(steerID)
        do {
            try await sendEvent(.cancelSteer(steerID: steerID))
            lastError = nil
            return true
        } catch {
            cancellingSteerIDs.remove(steerID)
            lastError = Copy.Socket.theMessageIsStillInLine("\(error.localizedDescription)")
            return false
        }
    }

    func stopGeneration() async {
        onRunInterruptedOrFailed?()
        guard hasActiveTransport, connectionState.isConnected else {
            lastError = Copy.Socket.notStoppedYourMacIsntResponding
            return
        }
        do {
            try await sendEvent(.stopGeneration)
        } catch {
            lastError = Copy.Socket.notStopped("\(error.localizedDescription)")
        }
    }

    /// Submits an approval decision via REST first for an authoritative HTTP 200/409
    /// confirmation before clearing pending cards or enabling session auto-approval (Astra #07).
    @discardableResult
    func sendApproval(approvalID: String, decision: ApprovalDecision) async -> Bool {
        guard !submittingApprovalIDs.contains(approvalID) else { return false }
        let isComputer = pendingApprovals.first { $0.id == approvalID }.flatMap(ComputerQuestion.init) != nil
        submittingApprovalIDs.insert(approvalID)
        defer { submittingApprovalIDs.remove(approvalID) }

        do {
            _ = try await apiClient.submitApproval(approvalID: approvalID, decision: decision)
        } catch let apiError as APIError where apiError.statusCode == 409 {
            // Authoritative conflict: the approval was already resolved or cancelled on the Mac.
            eventClock += 1
            pendingApprovals.removeAll { $0.id == approvalID }
            approvalMessageIDs.removeValue(forKey: approvalID)
            onPendingApprovalsChanged?(!pendingApprovals.isEmpty)
            lastError = apiError.localizedDescription
            await reloadHistory()
            return false
        } catch is CancellationError {
            return false
        } catch {
            lastError = Copy.Socket.yourDecisionDidntReachYourMac
            return false
        }

        eventClock += 1
        pendingApprovals.removeAll { $0.id == approvalID }
        approvalMessageIDs.removeValue(forKey: approvalID)
        if decision == .approveSession, !isComputer {
            // Turns on auto-approval for later file edits only after Mac HTTP 200 confirmation.
            onAutoApproveEnabled?()
        }
        updateToolCallStatusAfterDecision(approvalID: approvalID, decision: decision)
        onPendingApprovalsChanged?(!pendingApprovals.isEmpty)
        lastError = nil
        return true
    }

    /// Submits a question answer via REST first for an authoritative HTTP 200/409
    /// confirmation before clearing the pending question card (Astra #07).
    @discardableResult
    func answerQuestion(questionID: String, answer: String) async -> Bool {
        let trimmed = answer.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !trimmed.isEmpty else { return false }
        guard !submittingQuestionIDs.contains(questionID) else { return false }
        submittingQuestionIDs.insert(questionID)
        defer { submittingQuestionIDs.remove(questionID) }

        do {
            _ = try await apiClient.submitQuestionAnswer(questionID: questionID, answer: trimmed)
        } catch let apiError as APIError where apiError.statusCode == 409 {
            // Authoritative conflict: the question was already answered or cancelled on the Mac.
            eventClock += 1
            pendingQuestions.removeAll { $0.id == questionID }
            questionMessageIDs.removeValue(forKey: questionID)
            onPendingQuestionsChanged?(!pendingQuestions.isEmpty)
            lastError = apiError.localizedDescription
            await reloadHistory()
            return false
        } catch {
            lastError = Copy.Socket.yourAnswerDidntReachYourMac
            return false
        }

        eventClock += 1
        pendingQuestions.removeAll { $0.id == questionID }
        questionMessageIDs.removeValue(forKey: questionID)
        updateToolCallAfterQuestionAnswer(questionID: questionID, answer: trimmed)
        onPendingQuestionsChanged?(!pendingQuestions.isEmpty)
        lastError = nil
        return true
    }

    private func sendEvent(_ event: ClientEvent) async throws {
        let data = try Self.encodeValidatedEvent(event, using: encoder)
        try await sendEncodedEvent(data)
    }

    private func sendEncodedEvent(_ data: Data) async throws {
        if let task = webSocketTask {
            try await sendEncodedEvent(data, via: task)
            return
        }
        if let client = wormholeClient, let channelID = wormholeChannelID {
            try await sendEncodedEvent(data, via: client, channelID: channelID)
            return
        }
        throw APIError.networkError("Not connected to your computer.")
    }

    private func sendEncodedEvent(_ data: Data, via client: MacChannel, channelID: String) async throws {
        guard data.count <= Self.maxOutgoingFrameBytes else {
            throw APIError.serverError(statusCode: 413, message: Copy.Speaking.messageTooLarge)
        }
        do {
            try await client.sendChannelEvent(channelID: channelID, payloadData: data)
        } catch {
            throw APIError.from(error)
        }
    }

    private func sendEvent(_ event: ClientEvent, via task: URLSessionWebSocketTask) async throws {
        let data = try Self.encodeValidatedEvent(event, using: encoder)
        try await sendEncodedEvent(data, via: task)
    }

    private func sendEncodedEvent(_ data: Data, via task: URLSessionWebSocketTask) async throws {
        guard data.count <= Self.maxOutgoingFrameBytes else {
            throw APIError.serverError(statusCode: 413, message: Copy.Speaking.messageTooLarge)
        }
        guard let text = String(data: data, encoding: .utf8) else { return }
        try await task.send(.string(text))
    }

    // MARK: - Delta Coalescing (33ms / ~30Hz)

    private func scheduleDeltaFlushIfNeeded() {
        guard deltaFlushTask == nil else { return }
        deltaFlushTask = Task { [weak self] in
            try? await Task.sleep(nanoseconds: 33_000_000)
            guard !Task.isCancelled, let self else { return }
            self.flushPendingDeltas()
        }
    }

    /// Usually every delta in a flush belongs to the last message.
    struct DeltaIndex {
        private(set) var offsets: [String: Int]?

        mutating func ensure(_ id: String, sessionID: String, in messages: inout [ChatMessage]) -> Int {
            if messages.last?.id == id { return messages.count - 1 }
            if offsets == nil {
                var index: [String: Int] = [:]
                for i in messages.indices { index[messages[i].id] = i }
                offsets = index
            }
            if let existing = offsets?[id] { return existing }
            let next = messages.count
            messages.append(ChatMessage(id: id, sessionID: sessionID, role: .assistant, content: ""))
            offsets?[id] = next
            return next
        }
    }

    func flushPendingDeltas() {
        deltaFlushTask?.cancel()
        deltaFlushTask = nil

        let hasWork = !pendingReasoningOrder.isEmpty
            || !pendingContentOrder.isEmpty
            || !pendingToolOutputOrder.isEmpty
            || !pendingThinkingSeconds.isEmpty
        guard hasWork else { return }

        let reasoningOrder = pendingReasoningOrder
        let reasoningDeltas = pendingReasoningDeltas
        let contentOrder = pendingContentOrder
        let contentDeltas = pendingContentDeltas
        let toolOrder = pendingToolOutputOrder
        let toolDeltas = pendingToolOutputDeltas
        let thinkingSeconds = pendingThinkingSeconds

        pendingReasoningOrder.removeAll(keepingCapacity: true)
        pendingReasoningDeltas.removeAll(keepingCapacity: true)
        pendingContentOrder.removeAll(keepingCapacity: true)
        pendingContentDeltas.removeAll(keepingCapacity: true)
        pendingToolOutputOrder.removeAll(keepingCapacity: true)
        pendingToolOutputDeltas.removeAll(keepingCapacity: true)
        pendingThinkingSeconds.removeAll(keepingCapacity: true)

        var updatedMessages = messages
        var index = DeltaIndex()

        func indexEnsuringAssistantMessage(id: String) -> Int {
            index.ensure(id, sessionID: sessionID, in: &updatedMessages)
        }

        for messageID in reasoningOrder {
            guard let delta = reasoningDeltas[messageID], !delta.isEmpty else { continue }
            let idx = indexEnsuringAssistantMessage(id: messageID)
            if updatedMessages[idx].reasoningContent != nil {
                updatedMessages[idx].reasoningContent?.append(delta)
            } else {
                updatedMessages[idx].reasoningContent = delta
            }
        }

        for (messageID, seconds) in thinkingSeconds {
            let idx = indexEnsuringAssistantMessage(id: messageID)
            if updatedMessages[idx].thinkingSeconds == nil {
                updatedMessages[idx].thinkingSeconds = seconds
            }
        }

        for messageID in contentOrder {
            guard let delta = contentDeltas[messageID], !delta.isEmpty else { continue }
            let idx = indexEnsuringAssistantMessage(id: messageID)
            updatedMessages[idx].content.append(delta)
        }

        for key in toolOrder {
            guard let delta = toolDeltas[key], !delta.isEmpty else { continue }
            let idx = indexEnsuringAssistantMessage(id: key.messageID)
            if let callIdx = updatedMessages[idx].toolCalls.firstIndex(where: { $0.id == key.toolCallID }) {
                if updatedMessages[idx].toolCalls[callIdx].output == nil {
                    updatedMessages[idx].toolCalls[callIdx].output = ""
                }
                let currentBytes = updatedMessages[idx].toolCalls[callIdx].output?.utf8.count ?? 0
                guard currentBytes < Self.maxToolOutputCharacters else { continue }
                let remaining = Self.maxToolOutputCharacters - currentBytes
                if delta.utf8.count <= remaining {
                    updatedMessages[idx].toolCalls[callIdx].output?.append(delta)
                } else {
                    let truncated = Self.utf8Prefix(delta, maxBytes: remaining)
                    updatedMessages[idx].toolCalls[callIdx].output?.append(truncated)
                    updatedMessages[idx].toolCalls[callIdx].output?.append(Copy.Socket.outputShortened)
                }
            }
        }

        streamRevision += 1
        messages = updatedMessages
    }

    // MARK: - Event Handling

    func handleIncomingData(_ data: Data) {
        lastEventReceivedAt = Date()
        guard let event = try? decoder.decode(ServerEvent.self, from: data) else {
            return
        }

        switch event {
        case let .modelReading(reading):
            if modelReading != reading { modelReading = reading }

        case let .modelSpeed(speed):
            if modelSpeed != speed { modelSpeed = speed }

        case let .toolDraft(draft):
            if modelReading != nil { modelReading = nil }
            if toolDraft != draft { toolDraft = draft }

        case let .status(state, detail, startedAt, run):
            // Repeated streaming status must not split one batch into individual tokens.
            if state != .streaming || agentState != .streaming { flushPendingDeltas() }
            if state != .thinking, modelReading != nil { modelReading = nil }
            if state != .streaming, toolDraft != nil { toolDraft = nil }
            stateClock += 1
            let ended = state.isActive ? nil : (run ?? lastRun)
            if lastRun != ended { lastRun = ended }
            if agentState != state { agentState = state }
            let line = detail?.isEmpty == true ? nil : detail
            if statusDetail != line { statusDetail = line }
            if state.isActive {
                if let raw = startedAt, let parsed = TimestampFormatter.parse(raw) {
                    if activityStartedAt != parsed { activityStartedAt = parsed }
                } else if activityStartedAt == nil {
                    activityStartedAt = Date()
                }
            } else {
                activityStartedAt = nil
                reasoningStartedAtByMessageID.removeAll()
            }
            if state != .loadingModel && modelLoadProgress != nil {
                modelLoadProgress = nil
                activeLoadModelID = nil
            }
            if state == .idle {
                settle()
                // Reconcile pending items on idle (e.g., after Stop) and refresh snapshot safely (H02, H15).
                let hadApprovals = !pendingApprovals.isEmpty
                let hadQuestions = !pendingQuestions.isEmpty
                pendingApprovals.removeAll()
                pendingQuestions.removeAll()
                queuedSteers.removeAll { !$0.paused }
                cancellingSteerIDs.removeAll()
                approvalMessageIDs.removeAll()
                questionMessageIDs.removeAll()
                if hadApprovals { onPendingApprovalsChanged?(false) }
                if hadQuestions { onPendingQuestionsChanged?(false) }

                let generation = connectionGeneration
                Task { [weak self] in
                    await self?.loadHistory(generation: generation)
                }
            }

        case let .modelLoadProgress(modelID, progress, detail):
            if progress >= 1.0 {
                modelLoadProgress = nil
                let completedID = modelID.isEmpty ? (activeLoadModelID ?? "") : modelID
                activeLoadModelID = nil
                if !completedID.isEmpty {
                    onModelLoaded?(completedID)
                }
            } else {
                activeLoadModelID = modelID.isEmpty ? activeLoadModelID : modelID
                modelLoadProgress = ModelLoadProgress(modelID: modelID, progress: progress, detail: detail)
                if agentState == .idle {
                    agentState = .loadingModel
                }
                if activityStartedAt == nil {
                    activityStartedAt = Date()
                }
            }

        case let .focusUpdated(focus):
            if let f = focus, !f.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty {
                currentFocus = f
            } else {
                currentFocus = nil
            }

        case let .planUpdated(steps):
            planSteps = steps

        case let .steersReordered(ids):
            eventClock += 1
            let current = Dictionary(queuedSteers.map { ($0.id, $0) }, uniquingKeysWith: { a, _ in a })
            guard Set(ids).count == ids.count else { return }
            // An earlier removal or a later arrival must survive an order update.
            let known = Set(ids)
            queuedSteers = ids.compactMap { current[$0] } + queuedSteers.filter { !known.contains($0.id) }

        case let .steerQueued(steer):
            eventClock += 1
            if let index = queuedSteers.firstIndex(where: { $0.id == steer.id }) {
                queuedSteers[index] = steer
            } else {
                queuedSteers.append(steer)
            }

        case let .steerApplied(steerID, message):
            flushPendingDeltas()
            eventClock += 1
            streamRevision += 1
            queuedSteers.removeAll { $0.id == steerID }
            cancellingSteerIDs.remove(steerID)
            upsertMessage(message)

        case let .steerCancelled(steerID):
            eventClock += 1
            queuedSteers.removeAll { $0.id == steerID }
            cancellingSteerIDs.remove(steerID)

        case let .messageCreated(message):
            flushPendingDeltas()
            if message.role == .user { modelSpeed = nil }
            eventClock += 1
            streamRevision += 1
            upsertMessage(message)

        case let .reasoningDelta(messageID, delta):
            if modelReading != nil { modelReading = nil }
            eventClock += 1
            if reasoningStartedAtByMessageID[messageID] == nil {
                reasoningStartedAtByMessageID[messageID] = Date()
            }
            if pendingReasoningDeltas[messageID] == nil {
                pendingReasoningOrder.append(messageID)
            }
            pendingReasoningDeltas[messageID, default: ""] += delta
            scheduleDeltaFlushIfNeeded()

        case let .contentDelta(messageID, delta):
            eventClock += 1
            if let started = reasoningStartedAtByMessageID.removeValue(forKey: messageID) {
                if pendingThinkingSeconds[messageID] == nil {
                    pendingThinkingSeconds[messageID] = max(0.1, Date().timeIntervalSince(started))
                }
            }
            if pendingContentDeltas[messageID] == nil {
                pendingContentOrder.append(messageID)
            }
            pendingContentDeltas[messageID, default: ""] += delta
            scheduleDeltaFlushIfNeeded()

        case let .toolCallStarted(messageID, toolCall):
            toolDraft = nil
            flushPendingDeltas()
            eventClock += 1
            streamRevision += 1
            ensureAssistantMessageExists(id: messageID)
            if let started = reasoningStartedAtByMessageID.removeValue(forKey: messageID),
               let idx = messages.firstIndex(where: { $0.id == messageID }),
               messages[idx].thinkingSeconds == nil {
                messages[idx].thinkingSeconds = max(0.1, Date().timeIntervalSince(started))
            }
            upsertToolCall(toolCall, inMessageID: messageID)

        case let .toolOutputDelta(messageID, toolCallID, delta):
            eventClock += 1
            let key = PendingToolOutputKey(messageID: messageID, toolCallID: toolCallID)
            if pendingToolOutputDeltas[key] == nil {
                pendingToolOutputOrder.append(key)
            }
            pendingToolOutputDeltas[key, default: ""] += delta
            scheduleDeltaFlushIfNeeded()

        case let .approvalRequired(messageID, approval):
            flushPendingDeltas()
            eventClock += 1
            streamRevision += 1
            ensureAssistantMessageExists(id: messageID)
            if !pendingApprovals.contains(where: { $0.id == approval.id }) {
                pendingApprovals.append(approval)
            }
            approvalMessageIDs[approval.id] = messageID
            linkApproval(approval, inMessageID: messageID)
            agentState = .waitingApproval
            statusDetail = approval.summary
            if activityStartedAt == nil {
                activityStartedAt = Date()
            }
            onPendingApprovalsChanged?(true)

        case let .approvalCancelled(approvalID, toolCallID):
            flushPendingDeltas()
            eventClock += 1
            streamRevision += 1
            pendingApprovals.removeAll { $0.id == approvalID }
            let ownerMessageID = approvalMessageIDs.removeValue(forKey: approvalID)
            markApprovalCancelled(approvalID: approvalID, toolCallID: toolCallID, ownerMessageID: ownerMessageID)
            onPendingApprovalsChanged?(!pendingApprovals.isEmpty)

        case let .questionRequired(messageID, question):
            flushPendingDeltas()
            eventClock += 1
            streamRevision += 1
            ensureAssistantMessageExists(id: messageID)
            if !pendingQuestions.contains(where: { $0.id == question.id }) {
                pendingQuestions.append(question)
            }
            questionMessageIDs[question.id] = messageID
            linkQuestion(question, inMessageID: messageID)
            agentState = .waitingAnswer
            statusDetail = question.question
            if activityStartedAt == nil {
                activityStartedAt = Date()
            }
            onPendingQuestionsChanged?(true)

        case let .secretRequired(new):
            streamRevision += 1
            secret = new

        case let .secretCancelled(id):
            if secret?.id == id { secret = nil }

        case let .questionCancelled(questionID, toolCallID):
            flushPendingDeltas()
            eventClock += 1
            streamRevision += 1
            pendingQuestions.removeAll { $0.id == questionID }
            let ownerMessageID = questionMessageIDs.removeValue(forKey: questionID)
            markQuestionCancelled(questionID: questionID, toolCallID: toolCallID, ownerMessageID: ownerMessageID)
            onPendingQuestionsChanged?(!pendingQuestions.isEmpty)

        case let .toolCallUpdated(messageID, toolCall):
            flushPendingDeltas()
            eventClock += 1
            streamRevision += 1
            ensureAssistantMessageExists(id: messageID)
            upsertToolCall(toolCall, inMessageID: messageID)
            if toolCall.status != .pendingApproval {
                pendingApprovals.removeAll { approval in
                    if let aid = toolCall.approvalID {
                        return approval.id == aid
                    }
                    return approval.toolCallID == toolCall.id &&
                        (approvalMessageIDs[approval.id] == nil || approvalMessageIDs[approval.id] == messageID)
                }
                if let aid = toolCall.approvalID {
                    approvalMessageIDs.removeValue(forKey: aid)
                }
                onPendingApprovalsChanged?(!pendingApprovals.isEmpty)
            }
            if toolCall.status != .waitingAnswer {
                pendingQuestions.removeAll { question in
                    if let qid = toolCall.questionID {
                        return question.id == qid
                    }
                    return question.toolCallID == toolCall.id &&
                        (questionMessageIDs[question.id] == nil || questionMessageIDs[question.id] == messageID)
                }
                if let qid = toolCall.questionID {
                    questionMessageIDs.removeValue(forKey: qid)
                }
                onPendingQuestionsChanged?(!pendingQuestions.isEmpty)
            }

        case let .turnCompleted(message, outcome):
            // Treat turn_completed strictly as a message replacement; derive agentState from
            // authoritative `status` events and `SessionDetail.activeState` (H15).
            flushPendingDeltas()
            eventClock += 1
            streamRevision += 1
            var finalMessage = message
            let started = reasoningStartedAtByMessageID.removeValue(forKey: message.id)
            if finalMessage.thinkingSeconds == nil {
                if let existing = messages.first(where: { $0.id == message.id })?.thinkingSeconds {
                    finalMessage.thinkingSeconds = existing
                } else if let started {
                    finalMessage.thinkingSeconds = max(0.1, Date().timeIntervalSince(started))
                }
            }
            upsertMessage(finalMessage)
            onTurnCompleted?(finalMessage, outcome)

        case let .sessionPurged(notice):
            onSessionPurged?(notice)

        case let .workUpdated(new):
            take(new)

        case .conversationChanged:
            historyClock &+= 1
            Task { await refreshHistoryNow() }

        case let .guestSuggestion(item):
            receiveSuggestion(item)

        case let .reviewUpdated(new):
            if review != new { review = new }
            onReviewUpdated?(new)

        case let .askedUpdated(new):
            take(AskedAnswer(asked: new, with: asked?.with))

        case let .checkOutput(check, text):
            checkOutput.add(text, to: check)

        case let .downloadUpdated(download):
            onDownloadUpdated?(download)

        case let .browserCommand(command):
            onBrowserCommand?(command)

        case let .error(message, statusCode):
            flushPendingDeltas()
            // Without words there is nothing to show. The run's own line says that it failed.
            let words = message.trimmingCharacters(in: .whitespacesAndNewlines)
            if statusCode == 507 {
                lastError = nil
                Task { await apiClient.showDiskNotice(words) }
            } else {
                lastError = words.isEmpty ? nil : words
            }
            onRunInterruptedOrFailed?()
            activeLoadModelID = nil
            modelLoadProgress = nil

        case let .computerChanged(state):
            computer.take(state)

        case let .computerStep(step):
            streamRevision += 1
            computer.take(step)

        case let .computerPicture(_, name):
            computer.arrived(name)

        case let .workListUpdated(list):
            computer.take(list)

        case .pong:
            awaitingPongSince = nil
            // A dropped receipt need not break the live conversation.
            if isAttached { Outbox.shared.connected(apiClient) }
            if language.acceptPong(event) {
                Task { [weak self] in await self?.sendLanguage() }
            }

        case .unknown:
            break
        }
    }

    private func upsertMessage(_ message: ChatMessage) {
        if let idx = messages.firstIndex(where: { $0.id == message.id }) {
            messages[idx] = message
        } else {
            messages.append(message)
        }
        for tc in message.toolCalls {
            if let aid = tc.approvalID {
                approvalMessageIDs[aid] = message.id
            }
            if let qid = tc.questionID {
                questionMessageIDs[qid] = message.id
            }
        }
    }

    private func ensureAssistantMessageExists(id: String) {
        guard !messages.contains(where: { $0.id == id }) else { return }
        let placeholder = ChatMessage(
            id: id,
            sessionID: sessionID,
            role: .assistant,
            content: "",
            reasoningContent: nil,
            imageDataURLs: [],
            toolCalls: []
        )
        messages.append(placeholder)
    }

    private func upsertToolCall(_ toolCall: ToolCallItem, inMessageID messageID: String) {
        guard let msgIdx = messages.firstIndex(where: { $0.id == messageID }) else { return }
        if let callIdx = messages[msgIdx].toolCalls.firstIndex(where: { $0.id == toolCall.id }) {
            messages[msgIdx].toolCalls[callIdx] = toolCall
        } else {
            messages[msgIdx].toolCalls.append(toolCall)
        }
    }

    private func linkApproval(_ approval: ApprovalRequest, inMessageID messageID: String) {
        guard let msgIdx = messages.firstIndex(where: { $0.id == messageID }) else { return }
        if let callIdx = messages[msgIdx].toolCalls.firstIndex(where: { $0.id == approval.toolCallID }) {
            messages[msgIdx].toolCalls[callIdx].status = .pendingApproval
            messages[msgIdx].toolCalls[callIdx].approvalID = approval.id
            if messages[msgIdx].toolCalls[callIdx].diffPreview == nil {
                messages[msgIdx].toolCalls[callIdx].diffPreview = approval.diffPreview
            }
        } else {
            let synthetic = ToolCallItem(
                id: approval.toolCallID,
                name: approval.toolName,
                argumentsJSON: approval.argumentsJSON,
                status: .pendingApproval,
                diffPreview: approval.diffPreview,
                output: nil,
                approvalID: approval.id
            )
            messages[msgIdx].toolCalls.append(synthetic)
        }
    }

    private func linkQuestion(_ question: UserQuestion, inMessageID messageID: String) {
        guard let msgIdx = messages.firstIndex(where: { $0.id == messageID }) else { return }
        if let callIdx = messages[msgIdx].toolCalls.firstIndex(where: { $0.id == question.toolCallID }) {
            messages[msgIdx].toolCalls[callIdx].status = .waitingAnswer
            messages[msgIdx].toolCalls[callIdx].questionID = question.id
        } else {
            let synthetic = ToolCallItem(
                id: question.toolCallID,
                name: "ask_user",
                argumentsJSON: "{}",
                status: .waitingAnswer,
                diffPreview: nil,
                output: nil,
                approvalID: nil,
                questionID: question.id
            )
            messages[msgIdx].toolCalls.append(synthetic)
        }
    }

    private func markApprovalCancelled(approvalID: String, toolCallID: String?, ownerMessageID: String?) {
        for msgIdx in messages.indices {
            if let ownerMessageID, messages[msgIdx].id != ownerMessageID {
                continue
            }
            for callIdx in messages[msgIdx].toolCalls.indices {
                let tc = messages[msgIdx].toolCalls[callIdx]
                let matchesID = tc.approvalID == approvalID
                let matchesScopedTool = (tc.approvalID == nil && ownerMessageID != nil && tc.id == toolCallID)
                if (matchesID || matchesScopedTool) && tc.status == .pendingApproval {
                    messages[msgIdx].toolCalls[callIdx].status = .rejected
                }
            }
        }
    }

    private func markQuestionCancelled(questionID: String, toolCallID: String?, ownerMessageID: String?) {
        for msgIdx in messages.indices {
            if let ownerMessageID, messages[msgIdx].id != ownerMessageID {
                continue
            }
            for callIdx in messages[msgIdx].toolCalls.indices {
                let tc = messages[msgIdx].toolCalls[callIdx]
                let matchesID = tc.questionID == questionID
                let matchesScopedTool = (tc.questionID == nil && ownerMessageID != nil && tc.id == toolCallID)
                if (matchesID || matchesScopedTool) && tc.status == .waitingAnswer {
                    messages[msgIdx].toolCalls[callIdx].status = .rejected
                }
            }
        }
    }

    private func updateToolCallStatusAfterDecision(approvalID: String, decision: ApprovalDecision) {
        let newStatus: ToolCallStatus = (decision == .reject) ? .rejected : .running
        for msgIdx in messages.indices {
            for callIdx in messages[msgIdx].toolCalls.indices {
                if messages[msgIdx].toolCalls[callIdx].approvalID == approvalID {
                    messages[msgIdx].toolCalls[callIdx].status = newStatus
                }
            }
        }
    }

    private func updateToolCallAfterQuestionAnswer(questionID: String, answer: String) {
        for msgIdx in messages.indices {
            for callIdx in messages[msgIdx].toolCalls.indices {
                if messages[msgIdx].toolCalls[callIdx].questionID == questionID {
                    messages[msgIdx].toolCalls[callIdx].status = .completed
                    messages[msgIdx].toolCalls[callIdx].output = Copy.Socket.userAnswered("\(answer)")
                }
            }
        }
    }
}

// MARK: - Global /ws/events stream with polling fallback

protocol EventsHelper: AnyObject, Sendable {
    func fetchGroups() async throws -> [GroupSummary]
    func fetchRace(id: String) async throws -> RaceComparison
    func sessionFailoverRoutes(preferStandardOrder: Bool) async -> [ActiveRoute]
    func prepareTransport(for route: ActiveRoute, path: String, timeout: TimeInterval) async throws -> SessionTransportTarget?
}

@MainActor
final class EventsSocket: ObservableObject {
    enum Mode: Equatable, Sendable {
        case disconnected
        case connecting
        case socket
        case polling
    }

    static let eventsPath = "/ws/events"

    private(set) var watchesSessions = false
    var onSessionsChanged: (() -> Void)?
    @Published private(set) var mode: Mode = .disconnected {
        didSet {
            if mode != .socket && watchesSessions {
                watchesSessions = false
                onSessionsChanged?()
            }
        }
    }
    @Published private(set) var groups: [GroupSummary] = []
    @Published private(set) var races: [String: RaceComparison] = [:]
    @Published private(set) var isUnsupported = false

    var openRaceID: String?
    var onNightChange: ((NightEvent, NightShift?) -> Void)?
    var onGroupUpdated: ((GroupSummary) -> Void)?
    var onRaceUpdated: ((RaceComparison) -> Void)?
    var onSessionPurged: ((SessionPurged) -> Void)?

    private let client: any EventsHelper
    private let pollInterval: Duration
    private let urlSession: URLSession
    private let redirectDelegate: StrictRedirectDelegate
    private let decoder = JSONDecoder()
    private let encoder = JSONEncoder()

    private var webSocketTask: URLSessionWebSocketTask?
    private var wormholeClient: MacChannel?
    private var wormholeChannelID: String?
    private var connectTask: Task<Void, Never>?
    private var receiveTask: Task<Void, Never>?
    private var pollTask: Task<Void, Never>?
    private var reconnectTask: Task<Void, Never>?
    private var reconnectAttempt = 0
    private var shouldRun = false
    private var generation = 0

    init(client: any EventsHelper, pollInterval: Duration = .seconds(3)) {
        self.client = client
        self.pollInterval = pollInterval
        self.redirectDelegate = StrictRedirectDelegate()
        let config = URLSessionConfiguration.default
        config.timeoutIntervalForRequest = 30
        self.urlSession = URLSession(configuration: config, delegate: redirectDelegate, delegateQueue: nil)
    }

    deinit {
        connectTask?.cancel()
        receiveTask?.cancel()
        pollTask?.cancel()
        reconnectTask?.cancel()
        webSocketTask?.cancel(with: .goingAway, reason: nil)
        let client = wormholeClient
        let channelID = wormholeChannelID
        if let client, let channelID {
            Task { await client.closeChannel(channelID: channelID) }
        }
        urlSession.invalidateAndCancel()
    }

    func start() {
        guard !shouldRun else { return }
        shouldRun = true
        isUnsupported = false
        reconnectAttempt = 0
        generation += 1
        let current = generation
        mode = .connecting
        connectTask = Task { [weak self] in
            await self?.open(generation: current)
        }
    }

    func stop() {
        shouldRun = false
        generation += 1
        cancelTasks()
        closeChannel()
        mode = .disconnected
    }

    func clearCallbacks() {
        onSessionsChanged = nil
        onNightChange = nil
        onGroupUpdated = nil
        onRaceUpdated = nil
        onSessionPurged = nil
    }

    private func cancelTasks() {
        connectTask?.cancel()
        connectTask = nil
        receiveTask?.cancel()
        receiveTask = nil
        pollTask?.cancel()
        pollTask = nil
        reconnectTask?.cancel()
        reconnectTask = nil
        webSocketTask?.cancel(with: .normalClosure, reason: nil)
        webSocketTask = nil
    }

    private func stopForTerminalAuth() {
        shouldRun = false
        generation += 1
        cancelTasks()
        closeChannel()
        mode = .disconnected
    }

    private func stopForUnsupported() {
        shouldRun = false
        isUnsupported = true
        generation += 1
        cancelTasks()
        closeChannel()
        mode = .disconnected
    }

    func seed(groups: [GroupSummary]) {
        self.groups = groups
    }

    func seed(race: RaceComparison) {
        races[race.id] = race
    }

    /// Merges one `/ws/events` JSON payload into cached groups and races.
    func handleEventData(_ data: Data) {
        guard let event = try? decoder.decode(GlobalEvent.self, from: data) else { return }
        switch event {
        case .sessionsChanged:
            watchesSessions = true
            onSessionsChanged?()
        case let .groupUpdated(update):
            let merged: GroupSummary
            if let idx = groups.firstIndex(where: { $0.id == update.id }) {
                merged = groups[idx].merging(update)
                guard merged != groups[idx] else { return }
                groups[idx] = merged
            } else {
                merged = update
                groups.append(merged)
            }
            onGroupUpdated?(merged)
        case let .raceUpdated(update):
            let merged: RaceComparison
            if let existing = races[update.id] {
                merged = existing.merging(update)
                guard merged != existing else { return }
            } else {
                merged = update
            }
            races[update.id] = merged
            onRaceUpdated?(merged)
        case let .sessionPurged(notice):
            onSessionPurged?(notice)
        case let .nightUpdated(shift): onNightChange?(.nightUpdated, shift)
        case .ruleOfferUpdated: onNightChange?(.ruleOfferUpdated, nil)
        case .pong, .unknown:
            break
        }
    }

    /// Polls `GET /api/groups` and the open race when `/ws/events` is unavailable.
    func pollOnce() async {
        var groupsNotFound = false
        var raceNotFound = false

        do {
            let fetched = try await client.fetchGroups()
            guard !Task.isCancelled else { return }
            isUnsupported = false
            let previous = Dictionary(uniqueKeysWithValues: groups.map { ($0.id, $0) })
            groups = fetched
            for group in fetched where previous[group.id] != group {
                onGroupUpdated?(group)
            }
        } catch {
            guard !error.isCancellation else { return }
            if isTerminalAuth(error) {
                stopForTerminalAuth()
                return
            }
            if isNotFound(error) {
                groupsNotFound = true
            }
        }

        if let raceID = openRaceID {
            do {
                let fetched = try await client.fetchRace(id: raceID)
                guard !Task.isCancelled else { return }
                isUnsupported = false
                if races[raceID] != fetched {
                    races[raceID] = fetched
                    onRaceUpdated?(fetched)
                }
            } catch {
                guard !error.isCancellation else { return }
                if isTerminalAuth(error) {
                    stopForTerminalAuth()
                    return
                }
                if isNotFound(error) {
                    raceNotFound = true
                }
            }
        }

        if groupsNotFound && (openRaceID == nil || raceNotFound) {
            stopForUnsupported()
        }
    }

    private func open(generation current: Int) async {
        guard shouldRun, current == generation, !Task.isCancelled else { return }
        let routes = await client.sessionFailoverRoutes(preferStandardOrder: false)
        guard shouldRun, current == generation, !Task.isCancelled else { return }
        if routes.isEmpty {
            stop()
            return
        }

        for route in routes {
            guard shouldRun, current == generation, !Task.isCancelled else { return }
            let target: SessionTransportTarget
            do {
                guard let prepared = try await client.prepareTransport(for: route, path: Self.eventsPath, timeout: 3.5) else {
                    continue
                }
                target = prepared
            } catch {
                guard !error.isCancellation, current == generation, shouldRun else { return }
                if isNotFound(error) {
                    await startPolling(generation: current)
                    return
                }
                if isTerminalAuth(error) {
                    stopForTerminalAuth()
                    return
                }
                continue
            }

            switch target {
            case let .directWebSocket(request):
                let task = urlSession.webSocketTask(with: request)
                webSocketTask = task
                task.resume()
                do {
                    let ping = onSessionsChanged == nil ? #"{"type":"ping"}"# : #"{"type":"ping","watch_sessions":true}"#
                    try await task.send(.string(ping))
                    guard shouldRun, current == generation, webSocketTask === task else {
                        task.cancel(with: .goingAway, reason: nil)
                        return
                    }
                    reconnectAttempt = 0
                    mode = .socket
                    startReceiveLoop(for: task, generation: current)
                    return
                } catch {
                    task.cancel(with: .abnormalClosure, reason: nil)
                    if webSocketTask === task { webSocketTask = nil }
                    guard shouldRun, current == generation, !Task.isCancelled else { return }
                    if isNotFound(error, task: task) {
                        await startPolling(generation: current)
                        return
                    }
                    if isTerminalAuth(error, task: task) {
                        stopForTerminalAuth()
                        return
                    }
                    continue
                }

            case let .channel(channel):
                let channelID = UUID().uuidString.lowercased()
                do {
                    try await channel.openChannel(channelID: channelID, path: Self.eventsPath, timeout: 8.0)
                    let ping = try encoder.encode(ClientEvent.ping)
                    try await channel.sendChannelEvent(channelID: channelID, payloadData: ping)
                    guard shouldRun, current == generation, !Task.isCancelled else {
                        await channel.closeChannel(channelID: channelID)
                        return
                    }
                    reconnectAttempt = 0
                    wormholeClient = channel
                    wormholeChannelID = channelID
                    mode = .socket
                    await channel.listen(
                        channelID: channelID,
                        onEvent: { [weak self] data in
                            guard let self, self.generation == current, self.wormholeChannelID == channelID else { return }
                            self.handleEventData(data)
                        },
                        onClose: { [weak self] code, reason in
                            guard let self, self.generation == current, self.wormholeChannelID == channelID else { return }
                            self.wormholeClient = nil
                            self.wormholeChannelID = nil
                            if code == 4404 {
                                Task { await self.startPolling(generation: current) }
                            } else if code == 4401 || code == 4403 {
                                self.stopForTerminalAuth()
                            } else if self.shouldRun {
                                _ = reason
                                self.scheduleReconnect(generation: current)
                            }
                        }
                    )
                    return
                } catch {
                    await channel.closeChannel(channelID: channelID)
                    guard shouldRun, current == generation, !error.isCancellation else { return }
                    // A single rogue route can spoof `.notKnown`, so keep trying other routes.
                    let mayBeFalse = error as? MacChannelError == .notKnown
                    let mapped = APIError.from(error)
                    if isNotFound(mapped) {
                        await startPolling(generation: current)
                        return
                    }
                    if isTerminalAuth(mapped) && !mayBeFalse {
                        stopForTerminalAuth()
                        return
                    }
                    continue
                }
            }
        }

        if shouldRun, current == generation {
            scheduleReconnect(generation: current)
        }
    }

    private func scheduleReconnect(generation current: Int) {
        guard shouldRun, current == generation else { return }
        reconnectTask?.cancel()
        receiveTask?.cancel()
        receiveTask = nil
        webSocketTask?.cancel(with: .normalClosure, reason: nil)
        webSocketTask = nil
        closeChannel()
        reconnectAttempt = min(reconnectAttempt + 1, 5)
        let delaySeconds = SessionSocket.jitteredBackoff(attempt: reconnectAttempt)
        mode = .connecting
        reconnectTask = Task { [weak self] in
            try? await Task.sleep(for: .seconds(delaySeconds))
            guard let self, !Task.isCancelled, self.shouldRun, self.generation == current else { return }
            self.reconnectTask = nil
            self.generation += 1
            let next = self.generation
            self.connectTask = Task { [weak self] in
                await self?.open(generation: next)
            }
        }
    }

    private func startReceiveLoop(for task: URLSessionWebSocketTask, generation current: Int) {
        receiveTask?.cancel()
        receiveTask = Task { [weak self] in
            while !Task.isCancelled {
                do {
                    let message = try await task.receive()
                    guard let self, self.generation == current, self.webSocketTask === task, self.shouldRun else { break }
                    switch message {
                    case let .string(text):
                        if let data = text.data(using: .utf8) { self.handleEventData(data) }
                    case let .data(data):
                        self.handleEventData(data)
                    @unknown default:
                        break
                    }
                } catch {
                    guard let self, self.generation == current, self.webSocketTask === task, self.shouldRun else { break }
                    self.webSocketTask = nil
                    if self.isNotFound(error, task: task) {
                        await self.startPolling(generation: current)
                    } else if self.isTerminalAuth(error, task: task) {
                        self.stopForTerminalAuth()
                    } else {
                        self.scheduleReconnect(generation: current)
                    }
                    break
                }
            }
        }
    }

    private func startPolling(generation current: Int) async {
        guard shouldRun, current == generation, pollTask == nil else { return }
        reconnectTask?.cancel()
        reconnectTask = nil
        receiveTask?.cancel()
        receiveTask = nil
        webSocketTask?.cancel(with: .normalClosure, reason: nil)
        webSocketTask = nil
        closeChannel()
        mode = .polling
        pollTask = Task { [weak self] in
            while !Task.isCancelled {
                guard let self, self.shouldRun, self.generation == current else { break }
                await self.pollOnce()
                if self.isUnsupported || !self.shouldRun || self.generation != current { break }
                try? await Task.sleep(for: self.pollInterval)
            }
            if let self, self.generation == current { self.pollTask = nil }
        }
    }

    private func closeChannel() {
        let client = wormholeClient
        let channelID = wormholeChannelID
        wormholeClient = nil
        wormholeChannelID = nil
        if let client, let channelID {
            Task { await client.closeChannel(channelID: channelID) }
        }
    }

    private func isNotFound(_ error: Error, task: URLSessionWebSocketTask? = nil) -> Bool {
        if let apiError = error as? APIError, let code = apiError.statusCode, code == 404 || code == 405 {
            return true
        }
        if let http = task?.response as? HTTPURLResponse, http.statusCode == 404 || http.statusCode == 405 {
            return true
        }
        return false
    }

    private func isTerminalAuth(_ error: Error, task: URLSessionWebSocketTask? = nil) -> Bool {
        if let apiError = error as? APIError {
            switch apiError {
            case .unauthorized, .forbidden: return true
            case let .serverError(statusCode, _): return statusCode == 401 || statusCode == 403
            default: break
            }
        }
        if let http = task?.response as? HTTPURLResponse, http.statusCode == 401 || http.statusCode == 403 {
            return true
        }
        return false
    }
}
