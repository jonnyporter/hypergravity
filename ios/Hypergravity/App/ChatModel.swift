import Combine
import Foundation
import SwiftUI

/// One open conversation: its session, its live connection to the Mac, and what was typed.
/// It outlives the screens that show it, so the connection holds while an approval or the
/// changes lie on top.
@MainActor
final class ChatModel: ObservableObject, Hashable {
    static let mostPictures = 4

    /// With the choices just made, whether the Mac has confirmed them or not.
    @Published private(set) var session: SessionSummary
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
    /// The approval whose box in the conversation is in sight, all of it.
    @Published private(set) var boxInSight: String?
    /// Counts how often the end of the conversation was asked for.
    @Published private(set) var endRequests = 0
    /// Told by the conversation. Nothing is drawn with it.
    var isAtEnd = true

    let socket: SessionSocket
    let client: APIClient
    /// Commits and pull requests. It stays when the screen for them is closed.
    private(set) lazy var git = GitWork(sessionID: session.id, client: client)
    /// Carries out what the row above the message field offers.
    private(set) lazy var steps = WorkSteps(socket: socket, git: git, client: client)
    private(set) lazy var checks = ChecksWork(socket: socket, client: client)
    private(set) lazy var clash = ClashWork(sessionID: session.id, client: client)
    private(set) lazy var main = MainWork(client: client)

    private unowned let appState: AppState
    private unowned let tipJar: TipJarManager
    /// What the Mac last said about the session.
    private var confirmed: SessionSummary
    private var pending = PendingChanges()
    /// The last save. The next one waits for it, so that they arrive in order.
    private var saving: Task<Bool, Never>?
    /// Off while another screen or a sheet lies on the conversation. Its words then arrive
    /// without redrawing anything.
    var isWatched = true {
        didSet { if isWatched, !oldValue { refreshScreen() } }
    }
    private var lastSeen: Glance?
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
        confirmed = session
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
            self?.take(updated)
            self?.appState.upsertLocalSession(updated)
        }
        socket.onTurnCompleted = { [weak self] message, outcome in
            self?.turnEnded(message, outcome: outcome)
        }
        socket.onRunInterruptedOrFailed = { [weak self] in self?.forgetTip() }
        socket.onAutoApproveEnabled = { [weak self] in
            guard let self else { return }
            change { $0.autoApprove = true }
            appState.upsertLocalSession(confirmed)
        }
        socket.onPendingApprovalsChanged = { [weak self] hasPending in
            guard let self else { return }
            change { $0.hasPendingApproval = hasPending }
            appState.setPendingApprovalFlag(sessionID: session.id, hasPending: hasPending)
            tellHome()
        }
        socket.onPendingQuestionsChanged = { [weak self] hasPending in
            guard let self else { return }
            change { $0.hasPendingQuestion = hasPending }
            appState.setPendingQuestionFlag(sessionID: session.id, hasPending: hasPending)
            tellHome()
        }
        socket.onWorkUpdated = { [weak self] work in
            guard let self else { return }
            let hadChanges = confirmed.work?.changes
            change { $0.work = work }
            appState.upsertLocalSession(confirmed)
            if work.changes != hadChanges { Task { await self.refreshChanges() } }
        }
        socket.onModelLoaded = { [weak self] id in self?.modelLoaded(id) }
        socket.onModelLoadFailed = { [weak self] id in
            guard let self, wantedModel?.id == id else { return }
            wantedModel = nil
            loadProblem = socket.lastError ?? "Model failed to load."
            socket.lastError = nil
        }
        socket.onDownloadUpdated = { [weak self] download in
            self?.appState.take(download)
        }

        // The connection changes with every word that arrives. The screens hear of it a few
        // times a second at most.
        socket.objectWillChange
            .throttle(for: .milliseconds(60), scheduler: DispatchQueue.main, latest: true)
            // The change is announced before it happens.
            .receive(on: DispatchQueue.main)
            .sink { [weak self] _ in self?.connectionChanged() }
            .store(in: &watchers)
        steps.objectWillChange
            .receive(on: DispatchQueue.main)
            .sink { [weak self] _ in self?.objectWillChange.send() }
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

    /// What screens other than the conversation show of the connection.
    private struct Glance: Equatable {
        let state: AgentState
        let connection: SocketConnectionState
        let approvals: [ApprovalRequest]
        let questions: [UserQuestion]
        let submitting: Set<String>
        let plan: [PlanStep]
        let load: ModelLoadProgress?
        let notice: SessionSocket.Notice?
        let hasHistory: Bool
        let work: Work?
        let isSettling: Bool
    }

    private func connectionChanged() {
        guard isWatched else {
            let now = Glance(
                state: socket.agentState, connection: socket.connectionState,
                approvals: socket.pendingApprovals, questions: socket.pendingQuestions,
                submitting: socket.submittingApprovalIDs.union(socket.submittingQuestionIDs),
                plan: socket.planSteps, load: socket.modelLoadProgress, notice: socket.notice,
                hasHistory: socket.hasHistory, work: socket.work, isSettling: socket.isSettling
            )
            guard now != lastSeen else { return }
            lastSeen = now
            return refreshScreen()
        }
        refreshScreen()
    }

    private func refreshScreen() {
        rebuild()
        objectWillChange.send()
    }

    /// The Mac's word on the session. Choices it has not heard of yet stay as they are.
    private func take(_ updated: SessionSummary) {
        confirmed = updated
        let shown = pending.applied(to: updated)
        if shown != session { session = shown }
    }

    private func change(_ edit: (inout SessionSummary) -> Void) {
        edit(&confirmed)
        take(confirmed)
    }

    private func tellHome() { appState.setNeed(need, sessionID: session.id) }

    // MARK: - The conversation

    private func rebuild() {
        let next = Transcript.items(
            from: socket.messages,
            state: socket.agentState,
            startedAt: socket.activityStartedAt,
            thinkingStartedAt: socket.reasoningStartedAtByMessageID,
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

    /// What it does now or how it ended, for the line above the message field.
    var runState: RunState {
        guard socket.hasHistory || isWorking else { return RunState(session: session) }
        var words: String? = socket.agentState.workWords(
            detail: socket.statusDetail, messages: socket.messages
        )
        if socket.agentState == .loadingModel {
            let progress = ModelLoad.real(socket.modelLoadProgress?.progress)
            words = "Loading \(appState.displayName(for: wantedModel?.id ?? session.modelID))"
                + (progress.map { ", \(Int($0 * 100))%" } ?? "")
        }
        return RunState(
            state: socket.agentState, startedAt: socket.activityStartedAt, workWords: words,
            run: socket.lastRun, steps: planSteps, messages: socket.messages, updatedAt: session.updatedAt
        )
    }

    /// Nothing was said in it yet. Before the Mac has answered, only its count of messages
    /// tells.
    var isBlank: Bool {
        guard socket.messages.isEmpty, !isWorking else { return false }
        return socket.hasHistory || session.messageCount == 0
    }

    private func timeSteps(_ next: [TranscriptItem]) {
        let now = Date()
        let isFirstLook = items.isEmpty
        for case let .activity(activity) in next {
            for step in activity.steps {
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

    private var planSteps: [PlanStep] { socket.planSteps.isEmpty ? session.planSteps : socket.planSteps }

    var plan: PlanProgress? {
        // A focus without steps is about work under way. Nothing is under way once it stopped.
        let focus = isWorking ? socket.currentFocus ?? session.currentFocus : nil
        return PlanProgress(steps: planSteps, focus: focus, isWorking: isWorking && isInReach)
    }

    // MARK: - How it stands

    /// What the Mac says about the work: the open connection knows it first.
    var work: Work? { socket.work ?? session.work }

    /// The approval or question it waits with.
    var need: SessionNeed? {
        socket.pendingApprovals.first.map(SessionNeed.approval) ?? socket.pendingQuestions.first.map(SessionNeed.question)
    }

    /// The row above the message field.
    var row: WorkRow? {
        let approval = need?.approval
        return WorkRow(work, now: WorkRow.Now(
            run: runState, approval: approval, question: need?.question, steps: planSteps, isInReach: isInReach,
            isInSight: approval.map { ApprovalText($0).canAllow($0, isInSight: boxInSight == $0.id) } ?? false,
            isSettling: socket.isBetweenRuns(work)
        ))
    }

    /// The step under way. An answer counts from the moment it is on its way to the Mac.
    var running: Work.Action? {
        if let step = steps.running { return step }
        switch need {
        case let .approval(approval): return socket.submittingApprovalIDs.contains(approval.id) ? .allow : nil
        case let .question(question): return socket.submittingQuestionIDs.contains(question.id) ? .answer : nil
        case nil: return nil
        }
    }

    /// The box of an approval came fully into sight, or no longer is.
    func box(of id: String, isInSight: Bool) {
        if isInSight { boxInSight = id } else if boxInSight == id { boxInSight = nil }
    }

    func goToEnd() { endRequests += 1 }

    /// Carries out a step for what is on screen right now.
    func run(_ step: Work.Step) {
        guard let action = step.action else { return }
        let (work, approval) = (work, need?.approval)
        Task { await steps.run(action, work: work, approval: approval) }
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

    func stop() { run(Work.Step(.stop, Copy.Row.stop)) }

    func decide(_ approval: ApprovalRequest, _ decision: ApprovalDecision) async -> Bool {
        await socket.sendApproval(approvalID: approval.id, decision: decision)
    }

    // MARK: - Choices

    /// Shows the choice at once and tells the Mac after that. If the Mac refuses, the old one
    /// comes back with the reason.
    @discardableResult
    func update(_ change: SessionChanges) async -> Bool { await save(change).value }

    func choose(_ change: SessionChanges) { save(change) }

    @discardableResult
    private func save(_ change: SessionChanges) -> Task<Bool, Never> {
        let id = pending.add(change)
        take(confirmed)
        let earlier = saving
        let save = Task { [weak self] () -> Bool in
            _ = await earlier?.value
            guard let self else { return false }
            defer {
                pending.remove(id)
                take(confirmed)
            }
            do {
                confirmed = try await appState.updateSession(
                    id: session.id, title: change.title, worker: change.worker, reasoningEffort: change.effort,
                    agentMode: change.mode, sandboxPolicy: change.sandbox, contextLength: change.context,
                    autoApprove: change.approvesEverything, workspacePath: change.folder
                )
                return true
            } catch {
                socket.lastError = appState.message(for: error)
                return false
            }
        }
        saving = save
        return save
    }

    /// The session keeps its old model until the new one is in memory.
    func loadModel(id: String, context: Int) {
        wantedModel = (id, context)
        loadProblem = nil
        Task { await socket.requestModelLoad(modelID: id, contextLength: context) }
    }

    func forgetLoadProblem() { loadProblem = nil }

    private func modelLoaded(_ id: String) {
        appState.noteExternalModelLoad()
        Task {
            if let wanted = wantedModel, wanted.id == id {
                await update(SessionChanges(context: wanted.context, worker: Worker(modelID: wanted.id)))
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
            if let fresh = appState.sessions.first(where: { $0.id == session.id }) { take(fresh) }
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
