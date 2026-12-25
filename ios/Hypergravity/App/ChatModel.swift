import Combine
import Foundation
import SwiftUI

/// One open conversation: its session, its live connection to the Mac, and what was typed.
/// It outlives the screens that show it, so the connection holds while an approval or the
/// changes lie on top.
@MainActor
final class ChatModel: ObservableObject, Hashable {
    static let mostPictures = 4

    @Published var session: SessionSummary
    @Published var draft = ""
    @Published var pictures: [String] = []
    @Published var isAddingPictures = false
    /// How long steps took that finished while someone was watching.
    @Published private(set) var stepSeconds: [String: Double] = [:]
    @Published private(set) var items: [TranscriptItem] = []
    /// Counts sent messages, so the conversation can move to its end.
    @Published private(set) var sentCount = 0
    /// Lines added and removed in the folder since the last commit, once known.
    @Published private(set) var changes: (added: Int, removed: Int)?
    /// A model that was asked for here and is not in memory yet.
    @Published private(set) var wantedModel: (id: String, context: Int)?
    @Published private(set) var loadProblem: String?
    /// Set to put the cursor into the message field.
    @Published var wantsTyping = false

    let socket: SessionSocket
    let client: APIClient

    private unowned let appState: AppState
    private unowned let tipJar: TipJarManager
    private var watchers: Set<AnyCancellable> = []
    private var stepStarts: [String: Date] = [:]
    /// Steps that were under way when the session was opened. When they began is not known.
    private var lateSteps: Set<String> = []
    private var isOpen = false
    private var isTipDue = false
    private var tipMessageID: String?
    private var countedMessageID: String?

    nonisolated static func == (lhs: ChatModel, rhs: ChatModel) -> Bool { lhs === rhs }
    nonisolated func hash(into hasher: inout Hasher) { hasher.combine(ObjectIdentifier(self)) }

    init?(session: SessionSummary, appState: AppState, tipJar: TipJarManager) {
        guard let client = appState.apiClient else { return nil }
        self.session = session
        self.appState = appState
        self.tipJar = tipJar
        self.client = client
        socket = SessionSocket(
            sessionID: session.id,
            apiClient: client,
            initialActivityStartedAt: session.activeStartedAt.flatMap(TimestampFormatter.parse)
        )
    }

    // MARK: - Opening and closing

    func open() {
        guard !isOpen else { return }
        isOpen = true
        listen()
        rebuild()
        socket.start()
        Task { await refreshChanges() }
    }

    func close() {
        guard isOpen else { return }
        isOpen = false
        watchers = []
        socket.disconnect()
    }

    private func listen() {
        socket.onSessionUpdated = { [weak self] updated in
            self?.session = updated
            self?.appState.upsertLocalSession(updated)
        }
        socket.onTurnCompleted = { [weak self] message, outcome in
            self?.turnEnded(message, outcome: outcome)
        }
        socket.onRunInterruptedOrFailed = { [weak self] in self?.forgetTip() }
        socket.onAutoApproveEnabled = { [weak self] in
            guard let self else { return }
            session.autoApprove = true
            appState.upsertLocalSession(session)
        }
        socket.onPendingApprovalsChanged = { [weak self] hasPending in
            guard let self else { return }
            session.hasPendingApproval = hasPending
            appState.setPendingApprovalFlag(sessionID: session.id, hasPending: hasPending)
            tellHome()
        }
        socket.onPendingQuestionsChanged = { [weak self] hasPending in
            guard let self else { return }
            session.hasPendingQuestion = hasPending
            appState.setPendingQuestionFlag(sessionID: session.id, hasPending: hasPending)
            tellHome()
        }
        socket.onModelLoaded = { [weak self] id in self?.modelLoaded(id) }
        socket.onModelLoadFailed = { [weak self] id in
            guard let self, wantedModel?.id == id else { return }
            wantedModel = nil
            loadProblem = socket.lastError ?? "The model did not load."
            socket.lastError = nil
        }

        // Every change of the connection redraws the screens that watch this model. The parts
        // that sort the conversation run once per change of the run loop at most.
        socket.objectWillChange
            .sink { [weak self] _ in self?.objectWillChange.send() }
            .store(in: &watchers)
        socket.objectWillChange
            .throttle(for: .milliseconds(60), scheduler: DispatchQueue.main, latest: true)
            // The change is announced before it happens.
            .receive(on: DispatchQueue.main)
            .sink { [weak self] _ in self?.rebuild() }
            .store(in: &watchers)
        socket.$agentState
            .removeDuplicates()
            .dropFirst()
            .receive(on: DispatchQueue.main)
            .sink { [weak self] state in
                guard state == .idle else { return }
                self?.offerTipIfDue()
            }
            .store(in: &watchers)
    }

    private func tellHome() {
        let need = socket.pendingApprovals.first.map(SessionNeed.approval)
            ?? socket.pendingQuestions.first.map(SessionNeed.question)
        appState.setNeed(need, sessionID: session.id)
    }

    // MARK: - The conversation

    private func rebuild() {
        let next = Transcript.items(
            from: socket.messages,
            state: socket.agentState,
            startedAt: socket.activityStartedAt,
            thinkingStartedAt: socket.reasoningStartedAtByMessageID,
            liveWords: liveWords,
            isPending: { [socket] tool, messageID in
                tool.status == .pendingApproval || tool.status == .waitingAnswer
                    || socket.pendingApproval(for: tool, inMessageID: messageID) != nil
                    || socket.pendingQuestion(for: tool, inMessageID: messageID) != nil
            }
        )
        timeSteps(next)
        let timed = next.map(withOwnClock)
        if timed != items { items = timed }
    }

    /// What to say while it is busy and no step says so. Waiting has a place of its own.
    private var liveWords: String? {
        switch socket.agentState {
        case .idle, .waitingApproval, .waitingAnswer: return nil
        case .loadingModel:
            let name = appState.displayName(for: wantedModel?.id ?? session.modelID)
            let progress = ModelLoad.real(socket.modelLoadProgress?.progress)
            return "Loading \(name)" + (progress.map { ", \(Int($0 * 100)) percent" } ?? "")
        case .thinking: return "Thinking"
        // The words themselves are on screen as they arrive.
        case .streaming: return socket.messages.last?.content.isEmpty == false ? nil : "Writing"
        case .runningTool: return "Working"
        }
    }

    private func timeSteps(_ next: [TranscriptItem]) {
        let now = Date()
        let isFirstLook = items.isEmpty
        for case let .activity(activity) in next {
            for step in activity.steps where step.id != "LIVE" {
                if step.isRunning {
                    if isFirstLook { lateSteps.insert(step.id) }
                    if stepStarts[step.id] == nil, !lateSteps.contains(step.id) { stepStarts[step.id] = now }
                } else if let start = stepStarts.removeValue(forKey: step.id) {
                    stepSeconds[step.id] = now.timeIntervalSince(start)
                }
            }
        }
    }

    /// Steps know only when the whole run began. A step seen from its start has its own clock.
    private func withOwnClock(_ item: TranscriptItem) -> TranscriptItem {
        guard case var .activity(activity) = item else { return item }
        for index in activity.steps.indices {
            if let start = stepStarts[activity.steps[index].id] { activity.steps[index].startedAt = start }
        }
        return .activity(activity)
    }

    var isWorking: Bool { socket.agentState.isActive }

    /// Off once the Mac has stopped answering, not while the connection is being opened.
    var isInReach: Bool {
        switch socket.connectionState {
        case .connected: return true
        case .connecting: return socket.connectionError == nil
        case .reconnecting: return false
        case .disconnected: return !isOpen
        }
    }

    func isSending(_ need: WaitingCard.Need) -> Bool {
        if case let .approval(approval) = need { return socket.submittingApprovalIDs.contains(approval.id) }
        return false
    }

    var choicesSummary: String {
        var parts = [
            session.sandboxPolicy.summary, "\(session.reasoningEffort.word.lowercased()) effort",
            ContextLengthOption.nearest(to: session.contextLength).label,
        ]
        if session.autoApprove { parts.append("approves everything") }
        return parts.joined(separator: ", ")
    }

    var plan: PlanProgress? {
        let steps = socket.planSteps.isEmpty ? session.planSteps : socket.planSteps
        return PlanProgress(steps: steps, focus: socket.currentFocus ?? session.currentFocus)
    }

    var need: WaitingCard.Need? {
        if let approval = socket.pendingApprovals.first { return .approval(approval) }
        if let question = socket.pendingQuestions.first { return .question(question) }
        return nil
    }

    func refreshChanges() async {
        guard let answer = try? await client.fetchSessionChanges(sessionID: session.id), answer.isGitRepo else { return }
        let diffs = answer.files.map { FileDiff.cached($0.diff) }
        let sum = (added: diffs.reduce(0) { $0 + $1.added }, removed: diffs.reduce(0) { $0 + $1.removed })
        if changes == nil || changes! != sum { changes = sum }
    }

    // MARK: - Sending

    var canSend: Bool {
        let hasWords = !draft.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty
        return (hasWords || !pictures.isEmpty) && !isAddingPictures
    }

    func start(with words: String) {
        guard !isWorking else { return }
        draft = words
        send()
    }

    /// Sends what was typed, and puts it back if it did not arrive.
    func send(_ steer: SteerMode? = nil) {
        guard canSend else { return }
        let words = draft, sentPictures = pictures
        draft = ""
        pictures = []
        sentCount += 1
        Task {
            let arrived: Bool
            if let steer {
                arrived = await socket.sendSteer(content: words, mode: steer, images: sentPictures)
            } else {
                arrived = await socket.sendMessage(content: words, images: sentPictures)
            }
            guard !arrived else { return }
            if draft.isEmpty { draft = words }
            if pictures.isEmpty { pictures = sentPictures }
        }
    }

    /// A message from the queue goes out at once: the Mac knows only how to take it back, so
    /// it is taken back first and then sent.
    func sendNow(_ queued: QueuedSteer) {
        Task {
            await socket.cancelSteer(steerID: queued.id)
            // Without the Mac's word that it gave the message back nothing is sent, so it
            // cannot arrive twice.
            for _ in 0..<50 where !socket.returnedSteerIDs.contains(queued.id) {
                try? await Task.sleep(for: .milliseconds(100))
            }
            guard socket.returnedSteerIDs.contains(queued.id) else { return }
            let arrived = await socket.sendSteer(content: queued.content, mode: .interrupt, images: queued.imageDataURLs)
            if !arrived, draft.isEmpty {
                draft = queued.content
                pictures = queued.imageDataURLs
            }
        }
    }

    func stop() {
        Task { await socket.stopGeneration() }
    }

    func decide(_ approval: ApprovalRequest, _ decision: ApprovalDecision) async -> Bool {
        await socket.sendApproval(approvalID: approval.id, decision: decision)
    }

    // MARK: - Choices

    func update(
        mode: AgentMode? = nil, effort: ReasoningEffort? = nil, sandbox: SandboxPolicy? = nil,
        context: Int? = nil, approvesEverything: Bool? = nil, modelID: String? = nil, folder: String? = nil
    ) async -> Bool {
        do {
            session = try await appState.updateSession(
                id: session.id, modelID: modelID, reasoningEffort: effort, agentMode: mode,
                sandboxPolicy: sandbox, contextLength: context, autoApprove: approvesEverything,
                workspacePath: folder
            )
            return true
        } catch {
            socket.lastError = appState.message(for: error)
            return false
        }
    }

    /// The session keeps its old model until the new one is in memory.
    func loadModel(id: String, context: Int) {
        wantedModel = (id, context)
        loadProblem = nil
        Task { await socket.requestModelLoad(modelID: id, contextLength: context) }
    }

    func forgetLoadProblem() { loadProblem = nil }

    private func modelLoaded(_ id: String) {
        Task {
            if let wanted = wantedModel, wanted.id == id {
                _ = await update(context: wanted.context, modelID: wanted.id)
                wantedModel = nil
            }
            await appState.refreshModelsAndStatus()
        }
    }

    // MARK: - After a turn

    private func turnEnded(_ message: ChatMessage, outcome: String?) {
        if outcome == nil || outcome == "completed" {
            if message.id != countedMessageID {
                isTipDue = true
                tipMessageID = message.id
                offerTipIfDue()
            }
        } else {
            forgetTip()
        }
        Task {
            await refreshChanges()
            await appState.refreshSessions()
            if let fresh = appState.sessions.first(where: { $0.id == session.id }) { session = fresh }
        }
    }

    private func forgetTip() {
        isTipDue = false
        tipMessageID = nil
    }

    /// Counts a finished turn once everything is quiet. The tip jar decides whether to ask.
    private func offerTipIfDue() {
        guard isTipDue, socket.connectionState.isConnected, !isWorking,
              socket.pendingApprovals.isEmpty, socket.pendingQuestions.isEmpty, socket.lastError == nil else { return }
        countedMessageID = tipMessageID
        forgetTip()
        tipJar.recordCompletedUsageTurn()
    }
}
