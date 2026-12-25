import Foundation
import Combine

enum SocketConnectionState: Equatable {
    case disconnected
    case connecting
    case connected
    case reconnecting(attempt: Int)

    var label: String {
        switch self {
        case .disconnected: return "Offline"
        case .connecting: return "Connecting..."
        case .connected: return "Connected"
        case let .reconnecting(attempt): return "Reconnecting (\(attempt))..."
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
    private static let maxToolOutputCharacters = 131_072 // 128K chars cap (H08)
    private static let heartbeatIntervalNanoseconds: UInt64 = 20_000_000_000
    private static let pongTimeoutSeconds: TimeInterval = 15.0

    @Published private(set) var connectionState: SocketConnectionState = .disconnected
    @Published private(set) var agentState: AgentState = .idle
    @Published private(set) var statusDetail: String?
    @Published var messages: [ChatMessage] = []
    @Published var pendingApprovals: [ApprovalRequest] = []
    @Published var pendingQuestions: [UserQuestion] = []
    @Published var queuedSteers: [QueuedSteer] = []
    @Published var planSteps: [PlanStep] = []
    @Published var currentFocus: String?
    @Published var modelLoadProgress: ModelLoadProgress?
    @Published var lastError: String?
    @Published private(set) var submittingApprovalIDs: Set<String> = []
    @Published private(set) var submittingQuestionIDs: Set<String> = []
    @Published private(set) var cancellingSteerIDs: Set<String> = []
    @Published private(set) var streamRevision: Int = 0
    @Published private(set) var isLoadingHistory: Bool = false

    let sessionID: String
    private let apiClient: APIClient
    private let urlSession: URLSession
    private let redirectDelegate: StrictRedirectDelegate
    private var webSocketTask: URLSessionWebSocketTask?
    private var connectTask: Task<Void, Never>?
    private var receiveTask: Task<Void, Never>?
    private var heartbeatTask: Task<Void, Never>?
    private var reconnectTask: Task<Void, Never>?
    private var shouldStayConnected = false
    private var reconnectAttempt = 0
    private var connectionGeneration = 0
    private var eventClock: UInt64 = 0
    private var awaitingPongSince: Date?
    private var activeLoadModelID: String?
    private var approvalMessageIDs: [String: String] = [:]
    private var questionMessageIDs: [String: String] = [:]
    private let encoder = JSONEncoder()
    private let decoder = JSONDecoder()

    var onTurnCompleted: ((ChatMessage) -> Void)?
    var onSessionUpdated: ((SessionSummary) -> Void)?
    var onAutoApproveEnabled: (() -> Void)?
    var onPendingApprovalsChanged: ((Bool) -> Void)?
    var onPendingQuestionsChanged: ((Bool) -> Void)?
    var onModelLoaded: ((String) -> Void)?
    var onModelLoadFailed: ((String) -> Void)?

    init(sessionID: String, apiClient: APIClient) {
        self.sessionID = sessionID
        self.apiClient = apiClient
        self.redirectDelegate = StrictRedirectDelegate()
        let config = URLSessionConfiguration.default
        config.timeoutIntervalForRequest = 30
        self.urlSession = URLSession(
            configuration: config,
            delegate: redirectDelegate,
            delegateQueue: nil
        )
    }

    deinit {
        connectTask?.cancel()
        receiveTask?.cancel()
        heartbeatTask?.cancel()
        reconnectTask?.cancel()
        webSocketTask?.cancel(with: .goingAway, reason: nil)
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

    func start() {
        shouldStayConnected = true
        if connectTask != nil || connectionState.isConnected {
            return
        }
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

    func disconnect() {
        shouldStayConnected = false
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
        awaitingPongSince = nil
        connectionState = .disconnected

        // Release all view callback captures so dismissed views never leak or revive (M02).
        onTurnCompleted = nil
        onSessionUpdated = nil
        onAutoApproveEnabled = nil
        onPendingApprovalsChanged = nil
        onPendingQuestionsChanged = nil
        onModelLoaded = nil
        onModelLoadFailed = nil
    }

    func reloadHistory() async {
        let generation = connectionGeneration
        await loadHistory(generation: generation)
    }

    private func loadHistory(generation: Int) async {
        guard generation == connectionGeneration, shouldStayConnected else { return }
        let clockBeforeFetch = eventClock
        isLoadingHistory = true
        defer {
            if self.connectionGeneration == generation {
                self.isLoadingHistory = false
            }
        }

        do {
            let detail = try await apiClient.fetchSessionDetail(id: sessionID)
            guard !Task.isCancelled,
                  generation == connectionGeneration,
                  shouldStayConnected else {
                return
            }

            if eventClock == clockBeforeFetch {
                // No live socket events arrived during the fetch: install authoritative snapshot cleanly.
                messages = detail.messages
                pendingApprovals = detail.pendingApprovals
                pendingQuestions = detail.pendingQuestions
                queuedSteers = detail.queuedSteers
                cancellingSteerIDs = cancellingSteerIDs.filter { id in
                    detail.queuedSteers.contains(where: { $0.id == id })
                }
                rebuildOwnershipMaps(from: detail.messages)
                planSteps = detail.session.planSteps
                if let focus = detail.session.currentFocus,
                   !focus.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty {
                    currentFocus = focus
                } else {
                    currentFocus = nil
                }

                // Derive authoritative agentState from SessionDetail.activeState & isActive (H15).
                if detail.activeState.isActive {
                    agentState = detail.activeState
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
            } else {
                // Newer live events arrived while REST snapshot was in flight:
                // merge missing historical messages without clobbering live state (H15).
                mergeHistoricalMessages(detail.messages)
                if planSteps.isEmpty && !detail.session.planSteps.isEmpty {
                    planSteps = detail.session.planSteps
                }
                if currentFocus == nil,
                   let focus = detail.session.currentFocus,
                   !focus.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty {
                    currentFocus = focus
                }
            }

            onSessionUpdated?(detail.session)
            onPendingApprovalsChanged?(!pendingApprovals.isEmpty)
            onPendingQuestionsChanged?(!pendingQuestions.isEmpty)
            lastError = nil
        } catch is CancellationError {
            return
        } catch {
            guard generation == connectionGeneration else { return }
            lastError = error.localizedDescription
            if let apiError = error as? APIError, apiError.isTerminalAuthOrNotFound {
                stopOnTerminalError(apiError.localizedDescription)
            }
        }
    }

    private func mergeHistoricalMessages(_ fetched: [ChatMessage]) {
        guard !fetched.isEmpty else { return }
        let existingIDs = Set(messages.map(\.id))
        let missing = fetched.filter { !existingIDs.contains($0.id) }
        guard !missing.isEmpty else { return }
        // Historical messages precede live-streamed messages.
        messages = missing + messages
        rebuildOwnershipMaps(from: messages)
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

    private func ensureConnected() async {
        if connectionState.isConnected, webSocketTask != nil {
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

    private func openSocket(generation: Int) async {
        guard shouldStayConnected, generation == connectionGeneration, !Task.isCancelled else { return }

        receiveTask?.cancel()
        receiveTask = nil
        heartbeatTask?.cancel()
        heartbeatTask = nil
        webSocketTask?.cancel(with: .goingAway, reason: nil)
        webSocketTask = nil
        awaitingPongSince = nil

        if reconnectAttempt == 0 {
            connectionState = .connecting
        } else {
            connectionState = .reconnecting(attempt: reconnectAttempt)
        }

        if reconnectAttempt > 0 {
            do {
                _ = try await apiClient.probeFastestRoute(timeout: 2.5)
            } catch let apiError as APIError where apiError.isTerminalAuthOrNotFound {
                guard generation == connectionGeneration, shouldStayConnected else { return }
                stopOnTerminalError(apiError.localizedDescription)
                return
            } catch {
                // Continue to verifiedWebSocketRequest which will surface or retry
            }
            guard !Task.isCancelled, generation == connectionGeneration, shouldStayConnected else { return }
        }

        let request: URLRequest
        do {
            request = try await apiClient.verifiedWebSocketRequest(sessionID: sessionID, timeout: 3.5)
        } catch let apiError as APIError {
            guard !Task.isCancelled, generation == connectionGeneration, shouldStayConnected else { return }
            if apiError.isTerminalAuthOrNotFound {
                stopOnTerminalError(apiError.localizedDescription)
            } else {
                lastError = apiError.localizedDescription
                scheduleReconnect(generation: generation)
            }
            return
        } catch {
            guard !Task.isCancelled, generation == connectionGeneration, shouldStayConnected else { return }
            lastError = error.localizedDescription
            scheduleReconnect(generation: generation)
            return
        }

        guard !Task.isCancelled, generation == connectionGeneration, shouldStayConnected else { return }

        let task = urlSession.webSocketTask(with: request)
        task.maximumMessageSize = Self.maxWebSocketMessageBytes
        webSocketTask = task
        task.resume()

        do {
            try await sendEvent(.ping, via: task)
            guard !Task.isCancelled,
                  generation == connectionGeneration,
                  webSocketTask === task,
                  shouldStayConnected else {
                task.cancel(with: .goingAway, reason: nil)
                return
            }
            connectionState = .connected
            reconnectAttempt = 0
            awaitingPongSince = Date()
            lastError = nil
            startReceiveLoop(for: task, generation: generation)
            startHeartbeat(for: task, generation: generation)
        } catch {
            task.cancel(with: .abnormalClosure, reason: nil)
            guard generation == connectionGeneration else { return }
            if webSocketTask === task {
                webSocketTask = nil
            }
            if isTerminalSocketFailure(task: task, error: error) {
                stopOnTerminalError(terminalErrorMessage(for: task, fallback: error))
            } else if shouldStayConnected {
                scheduleReconnect(generation: generation)
            }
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

    private func startHeartbeat(for task: URLSessionWebSocketTask, generation: Int) {
        heartbeatTask?.cancel()
        heartbeatTask = Task { [weak self] in
            while !Task.isCancelled {
                try? await Task.sleep(nanoseconds: Self.heartbeatIntervalNanoseconds)
                guard !Task.isCancelled, let self else { break }
                guard self.connectionGeneration == generation,
                      self.webSocketTask === task,
                      self.shouldStayConnected else {
                    break
                }

                // Detect unresponsive connection when previous ping received no pong (M02).
                if let sentAt = self.awaitingPongSince,
                   Date().timeIntervalSince(sentAt) >= Self.pongTimeoutSeconds {
                    self.handleSocketFailure(
                        APIError.networkError("Connection heartbeat timed out."),
                        generation: generation,
                        task: task
                    )
                    break
                }

                self.awaitingPongSince = Date()
                do {
                    try await self.sendEvent(.ping, via: task)
                } catch {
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
        awaitingPongSince = nil

        if let failedTask, isTerminalSocketFailure(task: failedTask, error: error) {
            stopOnTerminalError(terminalErrorMessage(for: failedTask, fallback: error))
            return
        }

        if shouldStayConnected {
            scheduleReconnect(generation: generation)
        } else {
            connectionState = .disconnected
        }
    }

    private func scheduleReconnect(generation: Int) {
        guard shouldStayConnected, generation == connectionGeneration else { return }
        reconnectTask?.cancel()
        reconnectAttempt += 1
        connectionState = .reconnecting(attempt: reconnectAttempt)
        let delaySeconds = min(pow(2.0, Double(reconnectAttempt - 1)), 15.0)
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

    private func terminalErrorMessage(for task: URLSessionWebSocketTask, fallback: Error) -> String {
        if let http = task.response as? HTTPURLResponse {
            switch http.statusCode {
            case 401:
                return APIError.unauthorized.localizedDescription
            case 403:
                return "Access denied for this session (403)."
            case 404:
                return "Session not found on Mac (404)."
            default:
                break
            }
        }
        if task.closeCode == .policyViolation {
            return "WebSocket authentication or policy error (1008). Re-pair or verify session."
        }
        return fallback.localizedDescription
    }

    private func stopOnTerminalError(_ message: String) {
        shouldStayConnected = false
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
        awaitingPongSince = nil
        connectionState = .disconnected
        lastError = message
    }

    // MARK: - Outgoing Actions

    @discardableResult
    func sendMessage(content: String, images: [String]) async -> Bool {
        let trimmed = content.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !trimmed.isEmpty || !images.isEmpty else { return false }

        if !connectionState.isConnected {
            await ensureConnected()
        }

        let generation = connectionGeneration
        guard let task = webSocketTask, connectionState.isConnected else {
            lastError = "Not connected to Mac. Your draft was preserved."
            return false
        }

        do {
            try await sendEvent(.sendMessage(content: trimmed, images: images), via: task)
            lastError = nil
            return true
        } catch {
            lastError = "Failed to send message: \(error.localizedDescription)"
            handleSocketFailure(error, generation: generation, task: task)
            return false
        }
    }

    @discardableResult
    func sendSteer(content: String, mode: SteerMode) async -> Bool {
        let trimmed = content.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !trimmed.isEmpty else { return false }

        if !connectionState.isConnected {
            await ensureConnected()
        }

        let generation = connectionGeneration
        guard let task = webSocketTask, connectionState.isConnected else {
            lastError = "Not connected to Mac. Your steering note was preserved."
            return false
        }

        do {
            try await sendEvent(.steer(content: trimmed, mode: mode), via: task)
            lastError = nil
            return true
        } catch {
            lastError = "Failed to send steering note: \(error.localizedDescription)"
            handleSocketFailure(error, generation: generation, task: task)
            return false
        }
    }

    /// Keeps the queued steer visible until the server acknowledges with `steer_cancelled` (M01).
    func cancelSteer(steerID: String) async {
        guard !cancellingSteerIDs.contains(steerID) else { return }
        guard let task = webSocketTask, connectionState.isConnected else {
            lastError = "Offline: cannot cancel queued steer until reconnected."
            return
        }
        cancellingSteerIDs.insert(steerID)
        do {
            try await sendEvent(.cancelSteer(steerID: steerID), via: task)
            lastError = nil
        } catch {
            cancellingSteerIDs.remove(steerID)
            lastError = "Failed to cancel queued steer: \(error.localizedDescription)"
        }
    }

    func requestModelLoad(modelID: String, contextLength: Int) async {
        activeLoadModelID = modelID
        if !connectionState.isConnected {
            await ensureConnected()
        }

        if let task = webSocketTask, connectionState.isConnected {
            do {
                modelLoadProgress = ModelLoadProgress(modelID: modelID, progress: 0.02, detail: "Starting load...")
                try await sendEvent(.loadModel(modelID: modelID, contextLength: contextLength), via: task)
                lastError = nil
                return
            } catch {
                // Fall back to REST below
            }
        }

        do {
            modelLoadProgress = ModelLoadProgress(modelID: modelID, progress: 0.1, detail: "Loading via REST...")
            _ = try await apiClient.loadModel(modelID: modelID, contextLength: contextLength)
            modelLoadProgress = nil
            activeLoadModelID = nil
            onModelLoaded?(modelID)
        } catch {
            modelLoadProgress = nil
            activeLoadModelID = nil
            lastError = "Failed to load model: \(error.localizedDescription)"
            onModelLoadFailed?(modelID)
        }
    }

    func stopGeneration() async {
        guard let task = webSocketTask, connectionState.isConnected else {
            lastError = "Not connected to Mac. Reconnect to confirm Stop."
            return
        }
        do {
            try await sendEvent(.stopGeneration, via: task)
        } catch {
            lastError = "Failed to stop generation: \(error.localizedDescription)"
        }
    }

    func sendApproval(approvalID: String, decision: ApprovalDecision) async {
        guard !submittingApprovalIDs.contains(approvalID) else { return }
        submittingApprovalIDs.insert(approvalID)
        defer { submittingApprovalIDs.remove(approvalID) }

        var delivered = false

        if connectionState.isConnected, let task = webSocketTask {
            do {
                try await sendEvent(.approvalDecision(approvalID: approvalID, decision: decision), via: task)
                delivered = true
            } catch {
                delivered = false
            }
        }

        if !delivered {
            do {
                _ = try await apiClient.submitApproval(approvalID: approvalID, decision: decision)
                delivered = true
            } catch {
                lastError = "Could not submit approval: \(error.localizedDescription)"
                return
            }
        }

        if delivered {
            eventClock += 1
            pendingApprovals.removeAll { $0.id == approvalID }
            approvalMessageIDs.removeValue(forKey: approvalID)
            if decision == .approveSession {
                pendingApprovals.removeAll()
                approvalMessageIDs.removeAll()
                onAutoApproveEnabled?()
            }
            updateToolCallStatusAfterDecision(approvalID: approvalID, decision: decision)
            onPendingApprovalsChanged?(!pendingApprovals.isEmpty)
            lastError = nil
        }
    }

    func answerQuestion(questionID: String, answer: String) async {
        let trimmed = answer.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !trimmed.isEmpty else { return }
        guard !submittingQuestionIDs.contains(questionID) else { return }
        submittingQuestionIDs.insert(questionID)
        defer { submittingQuestionIDs.remove(questionID) }

        var delivered = false

        if connectionState.isConnected, let task = webSocketTask {
            do {
                try await sendEvent(.questionAnswer(questionID: questionID, answer: trimmed), via: task)
                delivered = true
            } catch {
                delivered = false
            }
        }

        if !delivered {
            do {
                _ = try await apiClient.submitQuestionAnswer(questionID: questionID, answer: trimmed)
                delivered = true
            } catch {
                lastError = "Could not submit answer: \(error.localizedDescription)"
                return
            }
        }

        if delivered {
            eventClock += 1
            pendingQuestions.removeAll { $0.id == questionID }
            questionMessageIDs.removeValue(forKey: questionID)
            updateToolCallAfterQuestionAnswer(questionID: questionID, answer: trimmed)
            onPendingQuestionsChanged?(!pendingQuestions.isEmpty)
            lastError = nil
        }
    }

    private func sendEvent(_ event: ClientEvent, via task: URLSessionWebSocketTask) async throws {
        let data = try encoder.encode(event)
        guard let text = String(data: data, encoding: .utf8) else { return }
        try await task.send(.string(text))
    }

    // MARK: - Event Handling

    private func handleIncomingData(_ data: Data) {
        guard let event = try? decoder.decode(ServerEvent.self, from: data) else {
            return
        }

        switch event {
        case let .status(state, detail):
            agentState = state
            statusDetail = (detail?.isEmpty == true) ? nil : detail
            if state != .loadingModel && modelLoadProgress != nil {
                modelLoadProgress = nil
                activeLoadModelID = nil
            }
            if state == .idle {
                // Reconcile pending items on idle (e.g., after Stop) and refresh snapshot safely (H02, H15).
                let hadApprovals = !pendingApprovals.isEmpty
                let hadQuestions = !pendingQuestions.isEmpty
                pendingApprovals.removeAll()
                pendingQuestions.removeAll()
                queuedSteers.removeAll()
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
            }

        case let .focusUpdated(focus):
            if let f = focus, !f.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty {
                currentFocus = f
            } else {
                currentFocus = nil
            }

        case let .planUpdated(steps):
            planSteps = steps

        case let .steerQueued(steer):
            eventClock += 1
            if !queuedSteers.contains(where: { $0.id == steer.id }) {
                queuedSteers.append(steer)
            }

        case let .steerApplied(steerID, message):
            eventClock += 1
            queuedSteers.removeAll { $0.id == steerID }
            cancellingSteerIDs.remove(steerID)
            upsertMessage(message)
            streamRevision += 1

        case let .steerCancelled(steerID):
            eventClock += 1
            queuedSteers.removeAll { $0.id == steerID }
            cancellingSteerIDs.remove(steerID)

        case let .messageCreated(message):
            eventClock += 1
            upsertMessage(message)
            streamRevision += 1

        case let .reasoningDelta(messageID, delta):
            eventClock += 1
            ensureAssistantMessageExists(id: messageID)
            if let idx = messages.firstIndex(where: { $0.id == messageID }) {
                let existing = messages[idx].reasoningContent ?? ""
                messages[idx].reasoningContent = existing + delta
                streamRevision += 1
            }

        case let .contentDelta(messageID, delta):
            eventClock += 1
            ensureAssistantMessageExists(id: messageID)
            if let idx = messages.firstIndex(where: { $0.id == messageID }) {
                messages[idx].content += delta
                streamRevision += 1
            }

        case let .toolCallStarted(messageID, toolCall):
            eventClock += 1
            ensureAssistantMessageExists(id: messageID)
            upsertToolCall(toolCall, inMessageID: messageID)
            streamRevision += 1

        case let .toolOutputDelta(messageID, toolCallID, delta):
            eventClock += 1
            ensureAssistantMessageExists(id: messageID)
            appendToolOutput(delta: delta, toolCallID: toolCallID, inMessageID: messageID)
            streamRevision += 1

        case let .approvalRequired(messageID, approval):
            eventClock += 1
            ensureAssistantMessageExists(id: messageID)
            if !pendingApprovals.contains(where: { $0.id == approval.id }) {
                pendingApprovals.append(approval)
            }
            approvalMessageIDs[approval.id] = messageID
            linkApproval(approval, inMessageID: messageID)
            agentState = .waitingApproval
            statusDetail = approval.summary
            onPendingApprovalsChanged?(true)
            streamRevision += 1

        case let .approvalCancelled(approvalID, toolCallID):
            eventClock += 1
            pendingApprovals.removeAll { $0.id == approvalID }
            let ownerMessageID = approvalMessageIDs.removeValue(forKey: approvalID)
            markApprovalCancelled(approvalID: approvalID, toolCallID: toolCallID, ownerMessageID: ownerMessageID)
            onPendingApprovalsChanged?(!pendingApprovals.isEmpty)
            streamRevision += 1

        case let .questionRequired(messageID, question):
            eventClock += 1
            ensureAssistantMessageExists(id: messageID)
            if !pendingQuestions.contains(where: { $0.id == question.id }) {
                pendingQuestions.append(question)
            }
            questionMessageIDs[question.id] = messageID
            linkQuestion(question, inMessageID: messageID)
            agentState = .waitingAnswer
            statusDetail = question.question
            onPendingQuestionsChanged?(true)
            streamRevision += 1

        case let .questionCancelled(questionID, toolCallID):
            eventClock += 1
            pendingQuestions.removeAll { $0.id == questionID }
            let ownerMessageID = questionMessageIDs.removeValue(forKey: questionID)
            markQuestionCancelled(questionID: questionID, toolCallID: toolCallID, ownerMessageID: ownerMessageID)
            onPendingQuestionsChanged?(!pendingQuestions.isEmpty)
            streamRevision += 1

        case let .toolCallUpdated(messageID, toolCall):
            eventClock += 1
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
            streamRevision += 1

        case let .turnCompleted(message):
            // Treat turn_completed strictly as a message replacement; derive agentState from
            // authoritative `status` events and `SessionDetail.activeState` (H15).
            eventClock += 1
            upsertMessage(message)
            onTurnCompleted?(message)
            streamRevision += 1

        case let .error(message):
            lastError = message
            if let failedModel = activeLoadModelID {
                activeLoadModelID = nil
                modelLoadProgress = nil
                onModelLoadFailed?(failedModel)
            } else {
                modelLoadProgress = nil
            }

        case .pong:
            awaitingPongSince = nil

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

    private func appendToolOutput(delta: String, toolCallID: String, inMessageID messageID: String) {
        guard let msgIdx = messages.firstIndex(where: { $0.id == messageID }) else { return }
        if let callIdx = messages[msgIdx].toolCalls.firstIndex(where: { $0.id == toolCallID }) {
            let existing = messages[msgIdx].toolCalls[callIdx].output ?? ""
            guard existing.count < Self.maxToolOutputCharacters else { return }
            let remaining = Self.maxToolOutputCharacters - existing.count
            if delta.count <= remaining {
                messages[msgIdx].toolCalls[callIdx].output = existing + delta
            } else {
                let truncated = String(delta.prefix(remaining))
                messages[msgIdx].toolCalls[callIdx].output = existing + truncated + "\n[output truncated on device]"
            }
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
                if messages[msgIdx].toolCalls[callIdx].approvalID == approvalID ||
                    (decision == .approveSession && messages[msgIdx].toolCalls[callIdx].status == .pendingApproval) {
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
                    messages[msgIdx].toolCalls[callIdx].output = "User answered: \(answer)"
                }
            }
        }
    }
}
