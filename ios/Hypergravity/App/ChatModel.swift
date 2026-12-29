import Combine
import Foundation
import SwiftUI

/// One open conversation: its session, its live connection to the Mac, and what was typed.
/// It outlives the screens that show it, so the connection holds while an approval or the
/// changes lie on top.
@MainActor
final class ChatModel: ObservableObject, Hashable {
    static let mostPictures = ImageEncodingHelper.mostPictures

    /// With the choices just made, whether the Mac has confirmed them or not.
    @Published private(set) var session: SessionSummary
    @Published var sideQuestion: SideQuestion?
    @Published var linkSource: String?
    @Published var draft = "" { didSet { keepDraft() } }
    lazy var voice = VoiceControlsModel()
    @Published private(set) var sendingDraft = false

    var acceptsAudio: Bool {
        VoiceComposerPolicy.canRecordAudio(worker: session.worker, agents: appState.agents,
            models: appState.modelsWork?.rows ?? appState.models, isImportedPhoneSession: session.isImportedPhone)
    }

    func readAnswer(_ text: String) {
        let playback = SpeechPlayback.shared
        if !playback.toggleAnswer(text, sessionID: session.id), let error = playback.error {
            socket.lastError = error.message
        }
    }

    func readLastAnswer() {
        let playback = SpeechPlayback.shared
        guard VoiceComposerPolicy.lastReadableMessage(in: socket.messages) != nil else {
            socket.lastError = Copy.Speaking.nothingToRead
            return
        }
        if !playback.readLastAnswer(for: session.id, fallbackMessages: socket.messages), let error = playback.error {
            socket.lastError = error.message
        }
    }
    @Published var pictures: [String] = [] { didSet { keepDraft() } }
    /// What was pointed at in Preview and goes along with the next message.
    @Published var pins: [PreviewPin] = []
    @Published var isAddingPictures = false
    /// How long steps took that finished while someone was watching.
    @Published private(set) var stepSeconds: [String: Double] = [:]
    @Published private(set) var items: [TranscriptItem] = []
    /// Counts sent messages, so the conversation can move to its end.
    @Published private(set) var sentCount = 0
    /// Lines added and removed in the folder since the last commit, once known.
    @Published private(set) var changes: (added: Int, removed: Int)?
    /// Full changes answer including read-first data, guard findings, review, comments, and parts.
    @Published private(set) var changesResponse: WorkspaceChangesResponse? {
        didSet { changesRevision &+= 1 }
    }
    /// Monotonic counter incremented whenever `changesResponse` changes so views can memoize sorted/filtered lists cheaply.
    private(set) var changesRevision: UInt64 = 0
    @Published private(set) var changesUpdatedAt: Date?
    @Published private(set) var ignoreSpace = false
    @Published private(set) var isLoadingChanges = false
    @Published private(set) var isReloadingSpaces = false
    @Published var changesProblem: String?
    @Published var changesActionProblem: String?
    @Published var reviewProblem: String?
    @Published private(set) var isReviewBusy = false
    @Published private(set) var inFlightPartIDs: Set<String> = []
    @Published private(set) var inFlightFinePaths: Set<String> = []
    @Published private(set) var removedComment: LineComment?
    @Published private(set) var isRestoringComment = false
    @Published private(set) var isStep3Unsupported = false
    /// Set to put the cursor into the message field.
    @Published var wantsTyping = false
    /// The approval whose box in the conversation is in sight, all of it.
    @Published private(set) var boxInSight: String?
    /// Counts how often the end of the conversation was asked for.
    @Published private(set) var endRequests = 0
    /// Message requested by session search, cleared once `ChatScreen` scrolls to it.
    @Published private(set) var targetMessageID: String?
    @Published private(set) var targetMessageNonce: UInt64 = 0
    /// Key (`"nonce:messageID"`) whose single missing-target refresh has finished.
    @Published private(set) var completedTargetRefreshKey: String?
    private var attemptedTargetRefreshKey: String?
    private var targetRefreshTask: Task<Void, Never>?
    /// Told by the conversation. Nothing is drawn with it.
    var isAtEnd = true

    let socket: SessionSocket
    let client: APIClient
    /// Commits and pull requests. It stays when the screen for them is closed.
    private(set) lazy var git = GitWork(sessionID: session.id, client: client)
    /// Carries out what the row above the message field offers.
    private(set) lazy var steps = WorkSteps(socket: socket, git: git, client: client) { [weak self] approval in
        guard let self else { return false }
        let generation = self.appState.pairingGeneration
        guard try await FaceCheck.confirmHook(), self.appState.pairingGeneration == generation else { return false }
        return self.socket.pendingApprovals.contains {
            $0.id == approval.id && $0.trimmedHookSHA256 == approval.trimmedHookSHA256
        }
    }
    private(set) lazy var checks = ChecksWork(socket: socket, client: client)
    private(set) lazy var clash = ClashWork(sessionID: session.id, client: client)
    private(set) lazy var main = MainWork(client: client)
    private(set) lazy var agreed = AgreedWork(sessionID: session.id, client: client)

    struct ChangesFocus: Equatable {
        let path: String
        let line: Int?
    }

    struct ReviewTarget: Equatable, Identifiable {
        /// `nil` for local-model sessions so the helper keeps the diff on this Mac.
        let agentID: String?
        let label: String
        let buttonTitle: String
        let sheetTitle: String
        let sheetNote: String

        var id: String { agentID ?? "local" }
    }

    enum PartUndoOutcome: Equatable, Sendable {
        case success(PartUndoResponse)
        case failure(String)
    }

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
    private var lastGlance: Glance?
    private var watchers: Set<AnyCancellable> = []
    private var stepStarts: [String: Date] = [:]
    /// Steps that were under way when the session was opened. When they began is not known.
    private var lateSteps: Set<String> = []
    private var isOpen = false
    private var isTipDue = false
    private var tipMessageID: String?
    private var countedMessageID: String?
    private var latestReview: ChangeReview?
    private var pendingChangesFocus: ChangesFocus?
    private var changesClock: UInt64 = 0
    /// Guards against an older `loadChanges` reply reverting a newer comment, part, or fine mutation.
    private var changesMutationClock: UInt64 = 0
    /// Guards against an older `loadChanges` reply overwriting a newer review state.
    private var reviewClock: UInt64 = 0
    /// Counts non-silent loads so overlapping silent refreshes cannot leave `isLoadingChanges` stuck true.
    private var visibleChangesLoads = 0
    /// Latest requested whitespace-folding value so background refreshes do not cancel an explicit toggle.
    private var requestedIgnoreSpace = false
    /// Tracks user and steer message IDs already seen so only new server confirmations reconcile drafts.
    private var seenUserMessageIDs: Set<String> = []
    private var seededUserMessages = false
    private var lastReconciledRevision = -1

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
        if let saved = MessageDrafts.shared[session.id] {
            draft = saved.text
            pictures = saved.pictures
        }
    }

    private var history = PromptHistory()

    func recall(older: Bool, atStart: Bool) -> Bool {
        guard let prompt = history.move(older: older, atStart: atStart, draft: draft, messages: socket.messages)
        else { return false }
        draft = prompt
        return true
    }

    private let draftEpoch = MessageDrafts.shared.generation

    private func keepDraft() {
        guard draftEpoch == MessageDrafts.shared.generation else { return }
        MessageDrafts.shared.put(session.id, history.original ?? draft, pictures)
    }

    // MARK: - Opening and closing

    func open() {
        guard !isOpen else { return }
        isOpen = true
        listen()
        rebuild()
        socket.start()
        Task { await refreshChanges() }
        Task { await agreed.look() }
    }

    func close() {
        guard isOpen else { return }
        isOpen = false
        targetRefreshTask?.cancel()
        targetRefreshTask = nil
        watchers = []
        socket.disconnect()
    }

    private var isCurrentClient: Bool { appState.apiClient === client }

    private func listen() {
        socket.onSessionUpdated = { [weak self] updated in
            guard let self, self.isCurrentClient else { return }
            self.take(updated)
            self.appState.upsertLocalSession(updated)
        }
        socket.onTurnCompleted = { [weak self] message, outcome in
            guard let self, self.isCurrentClient else { return }
            self.turnEnded(message, outcome: outcome)
        }
        socket.onRunInterruptedOrFailed = { [weak self] in self?.forgetTip() }
        socket.onAutoApproveEnabled = { [weak self] in
            guard let self, self.isCurrentClient else { return }
            change { $0.autoApprove = true }
            appState.upsertLocalSession(confirmed)
        }
        socket.onPendingApprovalsChanged = { [weak self] hasPending in
            guard let self, self.isCurrentClient else { return }
            change { $0.hasPendingApproval = hasPending }
            appState.setPendingApprovalFlag(sessionID: session.id, hasPending: hasPending)
            tellHome()
        }
        socket.onPendingQuestionsChanged = { [weak self] hasPending in
            guard let self, self.isCurrentClient else { return }
            change { $0.hasPendingQuestion = hasPending }
            appState.setPendingQuestionFlag(sessionID: session.id, hasPending: hasPending)
            tellHome()
        }
        socket.onWorkUpdated = { [weak self] work in
            guard let self, self.isCurrentClient else { return }
            let hadChanges = confirmed.work?.changes
            let hadChecks = confirmed.work?.checks
            let hadWhy = confirmed.work?.why
            change { $0.work = work }
            appState.upsertLocalSession(confirmed)
            if work.changes != hadChanges { Task { await self.refreshChanges() } }
            if work.checks != hadChecks || work.why != hadWhy { Task { await self.agreed.look() } }
        }
        socket.onReviewUpdated = { [weak self] review in
            guard let self, self.isCurrentClient else { return }
            self.applyReview(review)
        }
        socket.onModelLoaded = { [weak self] _ in
            guard let self, self.isCurrentClient else { return }
            self.modelLoaded()
        }
        socket.onDownloadUpdated = { [weak self] download in
            guard let self, self.isCurrentClient else { return }
            self.appState.take(download)
        }

        // The connection changes with every word that arrives. The screens hear of it a few
        // times a second at most.
        socket.objectWillChange
            .throttle(for: .milliseconds(60), scheduler: DispatchQueue.main, latest: true)
            // The change is announced before it happens, so the hop ensures leading-edge events read updated state.
            .receive(on: DispatchQueue.main)
            .sink { [weak self] _ in self?.connectionChanged() }
            .store(in: &watchers)
        steps.objectWillChange
            .sink { [weak self] _ in self?.objectWillChange.send() }
            .store(in: &watchers)
        agreed.objectWillChange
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
        let review: ChangeReview?
        let isSettling: Bool
        let statusDetail: String?
        let lastRun: LastRun?
        let hasConnectionError: Bool
        let firstWords: FirstWords?
        let currentFocus: String?
    }

    private func currentGlance() -> Glance {
        Glance(
            state: socket.agentState, connection: socket.connectionState,
            approvals: socket.pendingApprovals, questions: socket.pendingQuestions,
            submitting: socket.submittingApprovalIDs.union(socket.submittingQuestionIDs),
            plan: socket.planSteps, load: socket.modelLoadProgress, notice: socket.notice,
            hasHistory: socket.hasHistory, work: socket.work, review: socket.review, isSettling: socket.isSettling,
            statusDetail: socket.statusDetail, lastRun: socket.lastRun,
            hasConnectionError: socket.connectionError != nil, firstWords: socket.firstWords,
            currentFocus: socket.currentFocus
        )
    }

    private func connectionChanged() {
        reconcileConfirmedUserMessages()
        guard isWatched else {
            let now = currentGlance()
            guard now != lastSeen else { return }
            lastSeen = now
            return refreshScreen()
        }
        refreshScreen()
    }

    private func refreshScreen() {
        let itemsChanged = rebuild()
        let glance = currentGlance()
        if glance != lastGlance { lastGlance = glance }
        // Assigning `items` already triggers `@Published`'s `objectWillChange`.
        if !itemsChanged {
            objectWillChange.send()
        }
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

    private func tellHome() {
        guard isCurrentClient else { return }
        appState.setNeed(need, sessionID: session.id)
    }

    // MARK: - The conversation

    @discardableResult
    private func rebuild() -> Bool {
        let next = Transcript.items(
            from: socket.messages,
            state: socket.agentState,
            startedAt: socket.activityStartedAt,
            thinkingStartedAt: socket.reasoningStartedAtByMessageID,
            questionAboveBox: need?.question,
            isPending: { [socket] tool, messageID in
                tool.status == .pendingApproval || tool.status == .waitingAnswer
                    || socket.pendingApproval(for: tool, inMessageID: messageID) != nil
                    || socket.pendingQuestion(for: tool, inMessageID: messageID) != nil
            }
        )
        timeSteps(next)
        let timed = next.map(withOwnClock)
        if timed != items {
            items = timed
            return true
        }
        return false
    }

    /// What it does now or how it ended, for the line above the message field.
    var runState: RunState {
        guard socket.hasHistory || isWorking else { return RunState(session: session) }
        var words: String? = socket.agentState.workWords(
            detail: socket.statusDetail, messages: socket.messages
        )
        if socket.agentState == .loadingModel {
            let progress = ModelLoad.real(socket.modelLoadProgress?.progress)
            words = Copy.Screen.labelLoading("\(appState.displayName(for: session.modelID))")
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
        guard socket.messages.isEmpty, socket.firstWords == nil, !isWorking else { return false }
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
        // Its buttons stand with it in the conversation.
        if approval.flatMap(ComputerQuestion.init)?.fitsInConversation == true {
            return WorkRow(mark: .waiting, line: Copy.Screen.labelWaitingForYourAnswer)
        }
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

    func goToEnd() {
        resetTargetRefresh()
        targetMessageID = nil
        endRequests += 1
    }

    func jump(to messageID: String?) {
        resetTargetRefresh()
        guard let messageID, !messageID.isEmpty else {
            targetMessageID = nil
            return
        }
        targetMessageNonce &+= 1
        targetMessageID = messageID
    }

    func clearTargetMessage(ifMatching messageID: String, nonce: UInt64) {
        guard targetMessageID == messageID, targetMessageNonce == nonce else { return }
        resetTargetRefresh()
        targetMessageID = nil
    }

    /// Runs at most one history refresh per `(nonce, targetID)` outside `.task(id:)` so
    /// `socket.isLoadingHistory` changes never cancel the request or trigger a retry loop.
    func refreshForTargetMessage(targetID: String, nonce: UInt64) {
        let key = "\(nonce):\(targetID)"
        guard targetMessageID == targetID,
              targetMessageNonce == nonce,
              attemptedTargetRefreshKey != key else {
            return
        }
        attemptedTargetRefreshKey = key
        targetRefreshTask?.cancel()
        targetRefreshTask = Task { @MainActor [weak self] in
            guard let self else { return }
            await self.socket.refreshNow()
            guard !Task.isCancelled,
                  self.targetMessageID == targetID,
                  self.targetMessageNonce == nonce else {
                return
            }
            // Rebuild before publishing completion so `items` matches the fetched `socket.messages`.
            self.rebuild()
            self.completedTargetRefreshKey = key
            self.targetRefreshTask = nil
        }
    }

    private func resetTargetRefresh() {
        targetRefreshTask?.cancel()
        targetRefreshTask = nil
        attemptedTargetRefreshKey = nil
        completedTargetRefreshKey = nil
    }

    enum MissingTargetAction: Equatable {
        case wait
        case refresh
        case clear
    }

    static func missingTargetAction(
        connectionState: SocketConnectionState,
        needsManualRetry: Bool,
        isLoadingHistory: Bool,
        hasHistory: Bool,
        hasAttemptedRefresh: Bool,
        hasConnectionError: Bool
    ) -> MissingTargetAction {
        guard connectionState != .disconnected else { return .wait }
        if needsManualRetry { return .wait }
        if hasAttemptedRefresh {
            return hasHistory && !hasConnectionError ? .clear : .wait
        }
        if isLoadingHistory { return .wait }
        return .refresh
    }

    static func shouldPauseFollowing(forTargetIndex index: Int, itemCount: Int) -> Bool {
        guard itemCount > 0 else { return false }
        return index < itemCount - 1
    }

    static func transcriptItemIndex(
        for messageID: String,
        in items: [TranscriptItem],
        messages: [ChatMessage] = []
    ) -> Int? {
        if let exact = items.firstIndex(where: { $0.id == messageID }) {
            return exact
        }
        if let index = items.firstIndex(where: { item in
            guard case let .activity(activity) = item else { return false }
            return activity.stepID(for: messageID) != nil
        }) { return index }
        if let directActivity = activityIndex(for: messageID, in: items) {
            return directActivity
        }
        // Short assistant remarks whose tool calls are all pending carry no ID in TranscriptItem;
        // walk back through the same assistant run to find the enclosing activity.
        let visible = messages.filter { $0.role != .tool }
        guard let msgIndex = visible.firstIndex(where: { $0.id == messageID }) else { return nil }
        let message = visible[msgIndex]
        guard message.role == .assistant,
              !message.toolCalls.isEmpty,
              msgIndex + 1 < visible.count,
              visible[msgIndex + 1].role == .assistant,
              !message.content.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty else {
            return nil
        }
        var back = msgIndex - 1
        while back >= 0 && visible[back].role == .assistant {
            let prev = visible[back]
            if let found = activityIndex(for: prev.id, in: items) {
                return found
            }
            if prev.toolCalls.isEmpty && !prev.content.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty {
                break
            }
            back -= 1
        }
        return nil
    }

    private static func activityIndex(for messageID: String, in items: [TranscriptItem]) -> Int? {
        let stepPrefix = "STEP_\(messageID)_"
        let thoughtID = "THOUGHT_\(messageID)"
        let activityID = "ACTIVITY_\(messageID)"
        let toolsActivityID = "ACTIVITY_\(messageID)_TOOLS"
        return items.firstIndex { item in
            guard case let .activity(activity) = item else { return false }
            if activity.id == activityID || activity.id == toolsActivityID { return true }
            return activity.steps.contains { step in
                step.id.hasPrefix(stepPrefix) || step.thoughts.contains { $0.id == thoughtID }
            }
        }
    }

    /// Carries out a step for what is on screen right now.
    func run(_ step: Work.Step) {
        guard let action = step.action else { return }
        let (work, approval) = (work, need?.approval)
        Task { await steps.run(action, work: work, approval: approval, agent: step.agentID, model: step.modelID) }
    }

    @discardableResult
    func refreshChanges(silent: Bool = true) async -> Bool {
        await loadChanges(ignoreSpace: requestedIgnoreSpace, silent: silent, updatesIgnoreSpace: false)
    }

    @discardableResult
    func setIgnoreSpace(_ hidden: Bool) async -> Bool {
        guard hidden != ignoreSpace, !isReloadingSpaces else { return false }
        isReloadingSpaces = true
        requestedIgnoreSpace = hidden
        defer { isReloadingSpaces = false }
        return await loadChanges(ignoreSpace: hidden, silent: false, updatesIgnoreSpace: true)
    }

    @discardableResult
    private func loadChanges(ignoreSpace requestedSpace: Bool, silent: Bool, updatesIgnoreSpace: Bool) async -> Bool {
        changesClock &+= 1
        let started = changesClock
        let mutationAtStart = changesMutationClock
        let reviewAtStart = reviewClock
        if !silent {
            visibleChangesLoads += 1
            isLoadingChanges = true
            changesProblem = nil
        }
        defer {
            if !silent {
                visibleChangesLoads = max(0, visibleChangesLoads - 1)
                isLoadingChanges = visibleChangesLoads > 0
            }
        }
        do {
            let answer = try await client.fetchSessionChanges(sessionID: session.id, ignoreSpace: requestedSpace)
            guard changesClock == started else { return false }
            if mutationAtStart != changesMutationClock {
                Task { await self.refreshChanges(silent: true) }
                return false
            }
            if requestedSpace == requestedIgnoreSpace, ignoreSpace != requestedSpace {
                ignoreSpace = requestedSpace
            }
            applyChanges(answer, reviewAtStart: reviewAtStart)
            changesProblem = nil
            return true
        } catch {
            guard changesClock == started else { return false }
            let wasSpaceToggle = requestedSpace == requestedIgnoreSpace && requestedIgnoreSpace != ignoreSpace
            if wasSpaceToggle || (updatesIgnoreSpace && requestedIgnoreSpace != ignoreSpace) {
                requestedIgnoreSpace = ignoreSpace
            }
            guard !error.isCancellation else { return false }
            if !silent || wasSpaceToggle {
                changesProblem = appState.message(for: error)
            }
            return false
        }
    }

    private func applyChanges(_ answer: WorkspaceChangesResponse, reviewAtStart: UInt64) {
        var merged = answer
        if reviewClock != reviewAtStart || answer.review == nil {
            merged.review = latestReview ?? socket.review
        } else if let review = answer.review {
            latestReview = review
        }
        changesResponse = merged
        changesUpdatedAt = Date()
        guard merged.isGitRepo else { return }
        let diffs = merged.files.map { FileDiff.cached($0.diff) }
        let sum = (added: diffs.reduce(0) { $0 + $1.added }, removed: diffs.reduce(0) { $0 + $1.removed })
        if changes == nil || changes! != sum { changes = sum }
    }

    private func applyReview(_ review: ChangeReview) {
        reviewClock &+= 1
        latestReview = review
        if changesResponse != nil, changesResponse?.review != review {
            changesResponse?.review = review
        }
    }

    var currentReview: ChangeReview? {
        changesResponse?.review ?? latestReview ?? socket.review
    }

    private static func hasStep3Metadata(in answer: WorkspaceChangesResponse) -> Bool {
        answer.tree != nil
            || answer.readFirst != nil
            || answer.review != nil
            || !answer.guardFindings.isEmpty
            || !answer.comments.isEmpty
            || answer.files.contains { $0.contentHash != nil || $0.isFine != nil || !$0.parts.isEmpty }
    }

    var supportsStep3Changes: Bool {
        guard !isStep3Unsupported, let answer = changesResponse else { return false }
        return Self.hasStep3Metadata(in: answer)
    }

    var pendingComments: [LineComment] {
        (changesResponse?.comments ?? []).filter { $0.sentInMessageID == nil }
    }

    func focusChanges(path: String, line: Int? = nil) {
        pendingChangesFocus = ChangesFocus(path: path, line: line)
    }

    func openChangesAtFirstComment() {
        guard let first = pendingComments.first else { return }
        focusChanges(path: first.path, line: first.line)
    }

    func consumeChangesFocus(ifPresentIn files: [ChangedFileItem]) -> ChangesFocus? {
        guard let focus = pendingChangesFocus,
              files.contains(where: { $0.path == focus.path }) else { return nil }
        pendingChangesFocus = nil
        return focus
    }

    func clearChangesFocusIfMissing(in files: [ChangedFileItem]) {
        guard let focus = pendingChangesFocus,
              !files.contains(where: { $0.path == focus.path }) else { return }
        pendingChangesFocus = nil
    }

    /// Reconciles draft line comments only after the server confirms a user or steer message.
    private func reconcileConfirmedUserMessages() {
        guard socket.hasHistory else { return }
        if seededUserMessages, socket.streamRevision == lastReconciledRevision { return }
        lastReconciledRevision = socket.streamRevision
        let userMessages = socket.messages.filter { $0.role == .user || $0.role == .steer }
        if !seededUserMessages {
            seenUserMessageIDs = Set(userMessages.map(\.id))
            seededUserMessages = true
            return
        }
        var updatedComments = changesResponse?.comments
        var didChangeComments = false
        var needsRefresh = false
        for message in userMessages where !seenUserMessageIDs.contains(message.id) {
            seenUserMessageIDs.insert(message.id)
            guard message.wasAsked == nil else { continue }
            if !message.comments.isEmpty, var comments = updatedComments {
                let sentIDs = Set(message.comments.map(\.id))
                for index in comments.indices where sentIDs.contains(comments[index].id) && comments[index].sentInMessageID == nil {
                    comments[index].sentInMessageID = message.id
                    didChangeComments = true
                }
                updatedComments = comments
            }
            if updatedComments?.contains(where: { $0.sentInMessageID == nil }) == true {
                needsRefresh = true
            }
        }
        if didChangeComments, let updatedComments {
            changesMutationClock &+= 1
            changesResponse?.comments = updatedComments
        }
        if needsRefresh {
            Task { await self.refreshChanges(silent: true) }
        }
    }

    var reviewTarget: ReviewTarget? {
        if session.agentID == Worker.local {
            return ReviewTarget(
                agentID: nil,
                label: appState.name(session.worker),
                buttonTitle: Copy.Review.reviewLocal,
                sheetTitle: Copy.Review.reviewSheetLocalTitle,
                sheetNote: Copy.Review.reviewSheetLocalNote
            )
        }
        let ready = appState.agents.filter { $0.state == .ready }
        guard let reviewer = ready.first(where: { $0.id != session.agentID }) ?? ready.first else {
            return nil
        }
        return ReviewTarget(
            agentID: reviewer.id,
            label: reviewer.name,
            buttonTitle: Copy.Review.reviewWith(reviewer.name),
            sheetTitle: Copy.Review.reviewSheetTitle(reviewer.name),
            sheetNote: Copy.Review.reviewSheetNote(reviewer.name)
        )
    }

    func startReview(target: ReviewTarget) async {
        guard isInReach, !isReviewBusy else { return }
        isReviewBusy = true
        reviewProblem = nil
        defer { isReviewBusy = false }
        do {
            let started = try await client.startReview(sessionID: session.id, agentID: target.agentID)
            applyReview(started)
        } catch {
            guard !error.isCancellation else { return }
            if isRouteMissing(error) {
                isStep3Unsupported = true
                return
            }
            if (error as? APIError)?.statusCode == 404 {
                Task { await self.refreshChanges(silent: true) }
            }
            reviewProblem = appState.message(for: error)
        }
    }

    func cancelReview() async {
        guard isInReach, !isReviewBusy else { return }
        isReviewBusy = true
        reviewProblem = nil
        defer { isReviewBusy = false }
        do {
            let cancelled = try await client.cancelReview(sessionID: session.id)
            applyReview(cancelled)
        } catch {
            guard !error.isCancellation else { return }
            if isRouteMissing(error) {
                isStep3Unsupported = true
                return
            }
            if (error as? APIError)?.statusCode == 404 {
                Task { await self.refreshChanges(silent: true) }
            }
            reviewProblem = appState.message(for: error)
        }
    }

    func createComment(_ anchor: DiffCommentAnchor, body: String) async -> String? {
        guard isInReach else { return Copy.Screen.labelYourMacIsnTResponding }
        do {
            let created = try await client.createLineComment(sessionID: session.id, anchor.draft(body: body))
            if changesResponse != nil, changesResponse?.comments.contains(where: { $0.id == created.id }) != true {
                changesMutationClock &+= 1
                changesResponse?.comments.append(created)
            }
            return nil
        } catch {
            guard !error.isCancellation else { return nil }
            if isRouteMissing(error) {
                isStep3Unsupported = true
            } else if (error as? APIError)?.statusCode == 404 {
                Task { await self.refreshChanges(silent: true) }
            }
            return appState.message(for: error)
        }
    }

    func updateComment(_ comment: LineComment, body: String) async -> String? {
        guard comment.sentInMessageID == nil else { return Copy.Changes.sentCommentReadOnly }
        guard isInReach else { return Copy.Screen.labelYourMacIsnTResponding }
        do {
            let updated = try await client.updateLineComment(sessionID: session.id, commentID: comment.id, body: body)
            if let index = changesResponse?.comments.firstIndex(where: { $0.id == updated.id }) {
                changesMutationClock &+= 1
                changesResponse?.comments[index] = updated
            }
            return nil
        } catch {
            guard !error.isCancellation else { return nil }
            if isRouteMissing(error) {
                isStep3Unsupported = true
            } else if (error as? APIError)?.statusCode == 404 {
                Task { await self.refreshChanges(silent: true) }
            }
            return appState.message(for: error)
        }
    }

    func deleteComment(_ comment: LineComment) async -> String? {
        guard comment.sentInMessageID == nil else { return Copy.Changes.sentCommentReadOnly }
        guard isInReach else { return Copy.Screen.labelYourMacIsnTResponding }
        do {
            try await client.deleteLineComment(sessionID: session.id, commentID: comment.id)
            if changesResponse != nil {
                changesMutationClock &+= 1
                changesResponse?.comments.removeAll { $0.id == comment.id }
            }
            removedComment = comment
            changesActionProblem = nil
            return nil
        } catch {
            guard !error.isCancellation else { return nil }
            if isRouteMissing(error) {
                isStep3Unsupported = true
            } else if (error as? APIError)?.statusCode == 404 {
                Task { await self.refreshChanges(silent: true) }
            }
            return appState.message(for: error)
        }
    }

    func dismissRemovedComment() {
        guard !isRestoringComment else { return }
        removedComment = nil
    }

    func restoreRemovedComment() async {
        guard !isRestoringComment,
              let comment = removedComment,
              comment.sentInMessageID == nil,
              isInReach else { return }
        isRestoringComment = true
        defer { isRestoringComment = false }
        do {
            let draft = LineCommentDraft(
                path: comment.path, line: comment.line, side: comment.side, excerpt: comment.excerpt, body: comment.body
            )
            let restored = try await client.createLineComment(sessionID: session.id, draft)
            if changesResponse != nil, changesResponse?.comments.contains(where: { $0.id == restored.id }) != true {
                changesMutationClock &+= 1
                changesResponse?.comments.append(restored)
            }
            removedComment = nil
            changesActionProblem = nil
        } catch {
            guard !error.isCancellation else { return }
            changesActionProblem = appState.message(for: error)
        }
    }

    func undoPart(_ target: PartActionTarget) async -> PartUndoOutcome {
        guard isInReach else { return .failure(Copy.Screen.labelYourMacIsnTResponding) }
        guard target.canUndo else { return .failure(Copy.Changes.partChanged) }
        guard !inFlightPartIDs.contains(target.partID) else { return .failure(Copy.Changes.takeBackWorking) }
        inFlightPartIDs.insert(target.partID)
        changesActionProblem = nil
        defer { inFlightPartIDs.remove(target.partID) }
        do {
            let answer = try await client.undoPart(sessionID: session.id, target)
            if let work = answer.work { socket.take(work) }
            if let current = changesResponse {
                changesMutationClock &+= 1
                changesResponse = WorkspaceChangesResponse(
                    isGitRepo: current.isGitRepo,
                    branch: current.branch,
                    files: answer.files,
                    tree: current.tree,
                    guardFindings: current.guardFindings,
                    readFirst: current.readFirst,
                    review: current.review,
                    comments: current.comments
                )
            }
            Task { await self.refreshChanges(silent: true) }
            return .success(answer)
        } catch {
            if error.isCancellation {
                return .failure(Copy.Changes.takeBackFailed)
            }
            if isRouteMissing(error) {
                isStep3Unsupported = true
            } else if let code = (error as? APIError)?.statusCode, code == 404 || code == 409 {
                Task { await self.refreshChanges(silent: true) }
            }
            let message = appState.message(for: error) ?? Copy.Changes.partChanged
            return .failure(message)
        }
    }

    func restorePartUndo(_ undoRef: String) async -> String? {
        guard isInReach else { return Copy.Screen.labelYourMacIsnTResponding }
        do {
            _ = try await client.goBack(sessionID: session.id, messageID: undoRef)
            await refreshChanges(silent: true)
            return nil
        } catch {
            guard !error.isCancellation else { return nil }
            return appState.message(for: error) ?? Copy.Restore.couldNotUndo
        }
    }

    func setPartIncluded(_ target: PartActionTarget, included: Bool) async {
        guard isInReach, !inFlightPartIDs.contains(target.partID) else { return }
        inFlightPartIDs.insert(target.partID)
        changesActionProblem = nil
        defer { inFlightPartIDs.remove(target.partID) }
        do {
            let response = try await client.setPartIncluded(sessionID: session.id, target, included: included)
            applyExcludedParts(response.excludedParts)
        } catch {
            guard !error.isCancellation else { return }
            if isRouteMissing(error) {
                isStep3Unsupported = true
                return
            }
            if (error as? APIError)?.statusCode == 404 {
                Task { await self.refreshChanges(silent: true) }
            }
            changesActionProblem = appState.message(for: error)
        }
    }

    private func applyExcludedParts(_ excluded: [String: [String]]) {
        guard let current = changesResponse else { return }
        let updatedFiles = current.files.map { file in
            let ids = Set(excluded[file.path] ?? [])
            var copy = file
            copy.parts = file.parts.map { part in
                var updated = part
                updated.excluded = ids.contains(part.id)
                return updated
            }
            return copy
        }
        changesMutationClock &+= 1
        changesResponse = WorkspaceChangesResponse(
            isGitRepo: current.isGitRepo,
            branch: current.branch,
            files: updatedFiles,
            tree: current.tree,
            guardFindings: current.guardFindings,
            readFirst: current.readFirst,
            review: current.review,
            comments: current.comments
        )
    }

    @discardableResult
    func setFileFine(_ file: ChangedFileItem, fine: Bool) async -> Bool {
        guard isInReach, !inFlightFinePaths.contains(file.path) else { return false }
        guard let hash = file.contentHash, !hash.isEmpty else {
            changesActionProblem = Copy.Changes.notFineChanged
            return false
        }
        inFlightFinePaths.insert(file.path)
        changesActionProblem = nil
        defer { inFlightFinePaths.remove(file.path) }
        do {
            let response = try await client.setFileFine(sessionID: session.id, path: file.path, contentHash: hash, fine: fine)
            if let current = changesResponse, let index = current.files.firstIndex(where: { $0.path == response.path }) {
                changesMutationClock &+= 1
                var files = current.files
                files[index].isFine = response.isFine
                if let newHash = response.contentHash { files[index].contentHash = newHash }
                changesResponse = WorkspaceChangesResponse(
                    isGitRepo: current.isGitRepo,
                    branch: current.branch,
                    files: files,
                    tree: current.tree,
                    guardFindings: current.guardFindings,
                    readFirst: current.readFirst,
                    review: current.review,
                    comments: current.comments
                )
            }
            return true
        } catch {
            guard !error.isCancellation else { return false }
            if isRouteMissing(error) {
                isStep3Unsupported = true
                return false
            }
            if let code = (error as? APIError)?.statusCode, code == 404 || code == 409 {
                Task { await self.refreshChanges(silent: true) }
            }
            changesActionProblem = appState.message(for: error)
            return false
        }
    }

    func answerQuick(_ option: String) {
        guard isInReach, let question = need?.question, running == nil else { return }
        let trimmed = option.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !trimmed.isEmpty else { return }
        Task { await socket.answerQuestion(questionID: question.id, answer: trimmed) }
    }

    private func isRouteMissing(_ error: Error) -> Bool {
        guard let code = (error as? APIError)?.statusCode else { return false }
        if code == 405 { return true }
        guard code == 404 else { return false }
        // On a Step 3 helper, 404 means the target resource is gone rather than the route missing.
        guard let answer = changesResponse else { return true }
        return !Self.hasStep3Metadata(in: answer)
    }

    // MARK: - Sending

    /// Something stands in the message box.
    var hasDraft: Bool {
        !draft.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty || !pictures.isEmpty || isAddingPictures
            || !pins.isEmpty || voice.state.attachedClip != nil
    }

    var canSend: Bool {
        !sendingDraft && !voice.isBusy && VoiceComposerPolicy.canSend(
            draft: draft, pictureCount: pictures.count, pinCount: pins.count, isAddingPictures: isAddingPictures,
            hasAudioClip: voice.state.attachedClip != nil, acceptsAudio: acceptsAudio, agentID: session.agentID
        )
    }

    /// Clear only the parts that arrived and have not changed.
    func send(_ steer: SteerMode? = nil) {
        guard canSend else { return }
        let worker = socket.turnWorker
        let words = draft, sentPictures = pictures, sentPins = pins
        let audio = voice.state.attachedClip, source = linkSource
        if audio != nil, voice.sendRefusalMessage(content: words, images: sentPictures,
            agentID: session.agentID, acceptsAudio: acceptsAudio) != nil { return }
        sendingDraft = true
        resetTargetRefresh()
        targetMessageID = nil
        sentCount += 1
        socket.says(words, pictures: sentPictures, audio: audio)
        // Somebody sends it and puts the phone away, while a document is still on its way.
        let time = PastedDraft(words).given.isEmpty ? nil : BackgroundAssertion(name: "net.oovra.hypergravity.document")
        Task {
            var arrived = false
            var keptOffline = false
            defer {
                socket.hasSaid(arrived)
                sendingDraft = false
                time?.end()
            }
            guard !session.isImportedPhone, audio == nil || acceptsAudio, socket.turnWorker == worker else { return }
            var steer = steer, isComplete = true
            if time != nil {
                // They can take a while, and what the agent does by then says how the message goes.
                isComplete = await socket.bringDocuments(of: words)
                steer = socket.agentState.canSteer ? steer ?? .queue : nil
            }
            if let kept = await socket.keepIfOffline(words, images: sentPictures, hasExtras: !sentPins.isEmpty || audio != nil, interrupt: steer == .interrupt) {
                keptOffline = true
                arrived = kept
            } else if !isComplete {
                return
            } else if !(await socket.checkWorker(worker)) {
                return
            } else if let steer {
                arrived = await socket.sendSteer(content: words, mode: steer, images: sentPictures, pins: sentPins, audio: audio, worker: worker)
            } else {
                arrived = await socket.sendMessage(content: words, images: sentPictures, pins: sentPins, audio: audio, worker: worker)
            }
            guard arrived, isCurrentClient else { return }
            if socket.turnWorker?.id == worker?.id { socket.turnWorker = nil }
            if !keptOffline { appState.requestNotificationPermissionIfNeededForFirstMessage() }
            if linkSource == source {
                draft = history.afterSend(draft, sent: words)
                linkSource = nil
            }
            if !socket.waiting.isEmpty { MessageDrafts.shared.flush() }
            if pictures == sentPictures { pictures = [] }
            pins.removeAll { sentPins.contains($0) }
            if voice.state.attachedClip == audio { voice.removeClip() }
        }
    }

    func stop() { run(Work.Step(.stop, Copy.Row.stop)) }

    func decide(_ approval: ApprovalRequest, _ decision: ApprovalDecision) async -> Bool {
        if approval.isHook {
            guard let action = decision.hookAction else { return false }
            return await steps.run(action, work: work, approval: approval)
        }
        return await socket.sendApproval(approvalID: approval.id, decision: decision)
    }

    // MARK: - Choices

    /// Shows the choice at once and tells the Mac after that. If the Mac refuses, the old one
    /// comes back with the reason.
    @discardableResult
    func update(_ change: SessionChanges) async -> Bool { await save(change).value }

    func choose(_ change: SessionChanges) { save(change) }

    /// The one that is chosen goes on with a summary instead of the whole conversation.
    func cleanHandOver(to worker: Worker) async { await steps.run(.cleanSwitch, work: work, agent: worker.agentID, model: worker.chosenAgentModel) }

    /// The folder of its own becomes a project, and the conversation stays in it.
    func makeProject() {
        Task {
            do {
                take(try await appState.makeProject(of: session.id))
            } catch {
                socket.lastError = appState.message(for: error)
            }
        }
    }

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
                    id: session.id, title: change.title, worker: change.worker, fast: change.fast, reasoningEffort: change.effort,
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

    private func modelLoaded() {
        guard isCurrentClient else { return }
        appState.noteExternalModelLoad()
        Task {
            guard self.isCurrentClient else { return }
            await self.appState.refreshModelsAndStatus()
        }
    }

    // MARK: - After a turn

    private func turnEnded(_ message: ChatMessage, outcome: String?) {
        guard isCurrentClient else { return }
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
            guard self.isCurrentClient else { return }
            await refreshChanges()
            await agreed.look()
            guard self.isCurrentClient else { return }
            await appState.refreshSessions()
            if self.isCurrentClient, let fresh = appState.session(id: session.id) { take(fresh) }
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
