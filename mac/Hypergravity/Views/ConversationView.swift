import SwiftUI

/// One session: what was said and done, what it waits for, and the message box.
struct ConversationView: View {
    @Environment(AppModel.self) private var app
    @Environment(WindowModel.self) private var window
    @Environment(\.accessibilityReduceMotion) private var reduceMotion

    let conversation: Conversation
    @ObservedObject var socket: SessionSocket
    let session: SessionSummary

    @State private var end = PageEnd()
    @State private var earlier = TranscriptWindow()

    static let column: CGFloat = 720

    private var approval: ApprovalRequest? { socket.pendingApprovals.first ?? app.approval(for: session.id) }
    private var isWorking: Bool { socket.agentState.isActive }

    var body: some View {
        VStack(spacing: 0) {
            header
            if let plan, window.side != .plan || window.openApproval != nil {
                // Here the strip opens the panel at the right, not a list in place.
                Button { window.toggle(.plan) } label: { PlanStrip(progress: plan).allowsHitTesting(false) }
                    .buttonStyle(.row)
                    .accessibilityElement(children: .ignore)
                    .accessibilityLabel(plan.count.map { "\(plan.title), step \($0)" } ?? plan.title)
                    .accessibilityHint("Opens the plan")
                    .frame(maxWidth: Self.column)
                    .padding(.horizontal, 24)
                    .padding(.top, 14)
                    .frame(maxWidth: .infinity)
                    .overlay(alignment: .bottom) { Rule() }
            }
            transcript
            foot
        }
        .environment(\.isMacInReach, app.isConnected)
        .onAppear {
            app.hold(conversation)
            window.waits(approval)
            window.focus()
        }
        .onDisappear { app.letGo(conversation) }
        .task(id: session.id) { await conversation.loadChanges() }
        .onChange(of: approval?.id) { _, _ in window.waits(approval) }
        .onChange(of: socket.streamRevision) { _, _ in conversation.watchSteps() }
        .onChange(of: socket.messages) { old, new in
            conversation.watchSteps()
            // Something may have been written to the disk.
            if finishedChanges(old) != finishedChanges(new) { Task { await conversation.loadChanges() } }
        }
        .onChange(of: isWorking) { _, new in if !new { Task { await conversation.loadChanges() } } }
    }

    private func finishedChanges(_ messages: [ChatMessage]) -> Int {
        messages.suffix(4).reduce(0) { count, message in
            count + message.toolCalls.filter { $0.status == .completed && !StepWords.isLook($0.name) }.count
        }
    }

    // MARK: - Header

    private var header: some View {
        TopBar {
            VStack(alignment: .leading, spacing: 0) {
                Text(session.title).type(.macBar).foregroundStyle(HG.ink)
                Text("\(session.workspaceName), \(app.name(session.worker))")
                    .type(.macNote)
                    .foregroundStyle(HG.muted)
            }
            .lineLimit(1)
            .contextMenu { SessionMenu(session: session) }
            .accessibilityElement(children: .combine)
            Spacer(minLength: 12)
            HStack(spacing: 18) {
                Button { window.toggle(.changes) } label: {
                    HStack(spacing: 7) {
                        Text("Changes")
                        if let totals = conversation.changeTotals {
                            ChangeCounts(added: totals.added, removed: totals.removed, style: .macMono)
                        }
                    }
                }
                .buttonStyle(.macQuiet(color(.changes)))
                Button("Files") { window.toggle(.files) }
                    .buttonStyle(.macQuiet(color(.files)))
            }
            .fixedSize()
        }
    }

    private func color(_ side: WindowModel.Side) -> Color {
        window.side == side && window.openApproval == nil ? HG.ink : HG.muted
    }

    private var plan: PlanProgress? {
        let steps = socket.planSteps.isEmpty ? session.planSteps : socket.planSteps
        return steps.isEmpty ? nil : PlanProgress(steps: steps, focus: socket.currentFocus, isWorking: isWorking)
    }

    // MARK: - The conversation

    private var items: [TranscriptItem] {
        Transcript.items(
            from: socket.messages,
            state: socket.agentState,
            startedAt: socket.activityStartedAt,
            thinkingStartedAt: socket.reasoningStartedAtByMessageID,
            isPending: { socket.pendingApproval(for: $0, inMessageID: $1) != nil || socket.pendingQuestion(for: $0, inMessageID: $1) != nil }
        )
    }

    /// What it does now, or how it ended.
    private var run: RunState {
        // The list knows it before the conversation has been read.
        guard socket.hasHistory || isWorking else { return RunState(session: session) }
        var words: String? = socket.agentState.workWords(detail: socket.statusDetail, messages: socket.messages)
        if socket.agentState == .loadingModel, let load = socket.modelLoadProgress {
            words = "Loading \(app.modelName(load.modelID)), \(load.percentText)"
        }
        return RunState(
            state: socket.agentState,
            startedAt: socket.activityStartedAt,
            workWords: words,
            run: socket.lastRun ?? session.lastRun,
            steps: socket.planSteps.isEmpty ? session.planSteps : socket.planSteps,
            messages: socket.messages,
            updatedAt: session.updatedAt
        )
    }

    private var transcript: some View {
        let items = items
        let hidden = earlier.hidden(of: items.count)
        return ScrollView {
            VStack(alignment: .leading, spacing: 22) {
                if hidden > 0 {
                    EarlierMessages(count: hidden) {
                        end.keepPlace()
                        earlier.showEarlier(of: items.count)
                    }
                }
                ForEach(items.dropFirst(hidden)) { item in
                    TranscriptItemView(sessionID: session.id, item: item, seconds: conversation.seconds)
                }
                if let question = socket.pendingQuestions.first {
                    QuestionView(question: question, isSending: socket.submittingQuestionIDs.contains(question.id)) { answer in
                        await socket.answerQuestion(questionID: question.id, answer: answer)
                    }
                    .frame(maxWidth: 520, alignment: .leading)
                    .padding(.top, 8)
                }
                ForEach(Array(socket.queuedSteers.enumerated()), id: \.element.id) { index, steer in
                    QueuedMessage(
                        text: steer.content,
                        pictureCount: steer.imageDataURLs.count,
                        place: index == 0 ? "Next in line" : "Number \(index + 1) in line",
                        isBusy: socket.cancellingSteerIDs.contains(steer.id),
                        onSendNow: { Task { await conversation.sendNow(steer) } },
                        onRemove: { Task { await socket.cancelSteer(steerID: steer.id) } }
                    )
                }
            }
            .frame(maxWidth: Self.column)
            .padding(.horizontal, 24)
            .padding(.top, 24)
            .padding(.bottom, 35)
            .frame(maxWidth: .infinity)
            .standsAt(end)
        }
        .opensAtEnd()
        .onChange(of: items.count, initial: true) { _, count in earlier.changed(count: count, isAtEnd: end.isAtEnd) }
        .onChange(of: socket.messages.count) { _, _ in if socket.messages.last?.role == .user { end.go(animated: false) } }
        .onChange(of: socket.queuedSteers.count) { old, new in if new > old { end.go(animated: false) } }
        .overlay(alignment: .bottom) {
            if !end.isAtEnd, !items.isEmpty {
                Button("To the end") { end.go(animated: !reduceMotion) }
                    .buttonStyle(.macPill(isFilled: false, height: 28))
                    .background { Capsule(style: .circular).fill(HG.background) }
                    .padding(.bottom, 10)
            }
        }
        .overlay {
            if items.isEmpty, !socket.hasHistory { OpeningSession() }
        }
    }

    // MARK: - Below it

    private var foot: some View {
        VStack(alignment: .leading, spacing: 12) {
            if let approval, window.openApproval != approval.id {
                MacWaitingCard(
                    approval: approval,
                    isSending: socket.submittingApprovalIDs.contains(approval.id),
                    onLook: { window.look(at: approval) },
                    onApprove: { Task { await app.decide(approval, .approve) } }
                )
            }
            if let connection { connection }
            if session.worker.isLocal { ModelNotice() }
            if let problem = socket.problem ?? app.problem {
                ProblemLine(text: problem) {
                    socket.lastError = nil
                    app.problem = nil
                }
            }
            RunLine(
                state: run,
                isInReach: app.isConnected && socket.connectionState.isConnected,
                onStop: { Task { await socket.stopGeneration() } },
                onGoOn: { Task { await conversation.goOn() } }
            )
            .padding(.horizontal, 4)
            .padding(.bottom, -6)
            box
            if isSteering {
                Text("Return puts it in line. Steer now interrupts it.")
                    .type(.macNote)
                    .foregroundStyle(HG.dim)
                    .padding(.horizontal, 4)
                    .padding(.top, -4)
            }
        }
        .frame(maxWidth: Self.column)
        .padding(.horizontal, 24)
        .padding(.top, 8)
        .padding(.bottom, isSteering ? 10 : 24)
        .frame(maxWidth: .infinity)
    }

    private var connection: AnyView? {
        if let notice = HelperNotice(app.supervisor.state) { return AnyView(NoticeView(notice: notice)) }
        guard app.hasSessions, !app.isConnected || socket.needsManualRetry else { return nil }
        return AnyView(
            HStack(spacing: 12) {
                OrbitRing(size: 14, dotSize: 5)
                Text("Hypergravity starts again. The conversation is safe.")
                    .type(.macRow)
                    .foregroundStyle(HG.muted)
            }
            .padding(.horizontal, 4)
        )
    }

    private var isSteering: Bool { isWorking && conversation.hasDraft }

    private var box: some View {
        @Bindable var conversation = conversation
        return MessageBox(
            prompt: isWorking ? "Tell it something while it works" : "What should it do next?",
            text: $conversation.draft,
            pictures: $conversation.pictures,
            folder: session.workspacePath,
            seesPictures: session.worker.seesPictures(models: app.models),
            focusRequest: window.focusRequest,
            onSend: { send(now: false) }
        ) {
            ModeChoice(mode: session.agentMode) { mode in
                if mode == .auto {
                    if session.agentMode != .auto { window.ask = .auto(session.id) }
                } else {
                    change(SessionChanges(mode: mode))
                }
            }
            // Two answers need the room while it works, and nothing else can change then.
            if !isSteering {
                WorkerChoice(worker: session.worker, isWorking: isWorking) { change(SessionChanges(worker: $0)) }
                SessionFolder(session: session) { change(SessionChanges(folder: $0)) }
                MoreChoices(
                    worker: session.worker,
                    sandbox: value(\.sandboxPolicy) { SessionChanges(sandbox: $0) },
                    effort: value(\.reasoningEffort) { SessionChanges(effort: $0) },
                    context: value(\.contextLength) { SessionChanges(context: $0) },
                    approvesAll: value(\.autoApprove) { SessionChanges(approvesEverything: $0) }
                )
            }
        } actions: {
            if isSteering {
                Button("Queue") { send(now: false) }.buttonStyle(.macPill(isFilled: false))
                Button("Steer now") { send(now: true) }.buttonStyle(.macPill())
            } else {
                Button("Send") { send(now: false) }
                    .buttonStyle(.macPill())
                    .disabled(!conversation.hasDraft || !socket.connectionState.isConnected)
            }
        }
    }

    private func send(now: Bool) { window.send(now: now, app) }

    private func change(_ change: SessionChanges) { app.choose(session.id, change) }

    private func value<Value>(_ path: KeyPath<SessionSummary, Value>, _ request: @escaping (Value) -> SessionChanges) -> Binding<Value> {
        Binding(get: { session[keyPath: path] }, set: { change(request($0)) })
    }
}

/// While an existing session is read. A quick one shows nothing, so that nothing flashes.
struct OpeningSession: View {
    @State private var isSlow = false

    var body: some View {
        VStack(spacing: 14) {
            OrbitRing(size: 34, dotSize: 9, lineWidth: 1.5)
            Text("Opening the session").type(.macBody).foregroundStyle(HG.muted)
        }
        .opacity(isSlow ? 1 : 0)
        .frame(maxWidth: .infinity, maxHeight: .infinity)
        .accessibilityElement(children: .combine)
        .task {
            try? await Task.sleep(for: .milliseconds(200))
            isSlow = true
        }
    }
}

/// A message or what was done. Compared by value, so that only the last one is drawn again
/// while it writes.
private struct TranscriptItemView: View {
    @Environment(WindowModel.self) private var window

    let sessionID: String
    let item: TranscriptItem
    let seconds: [String: Double]

    var body: some View {
        switch item {
        case let .message(message) where message.role == .assistant:
            MessageText(text: message.content)
                .equatable()
                .contextMenu { Button("Copy Answer") { Clipboard.copy(message.content) } }
        case let .message(message):
            OwnMessage(
                text: message.content,
                pictures: message.imageDataURLs,
                note: message.role == .steer ? "Sent while it worked" : nil,
                maxWidth: 480
            )
            .contextMenu {
                Button("Copy Message") { Clipboard.copy(message.content) }
                Button("Put the Files Back to Before This…") { window.ask = .restore(sessionID, before: message.id) }
            }
        case let .activity(activity):
            StepList(steps: activity.steps, seconds: seconds)
        }
    }
}

/// The folder of a session: where it is, and what can be done there.
private struct SessionFolder: View {
    let session: SessionSummary
    let onChange: (String) -> Void

    var body: some View {
        ChoiceButton(title: session.workspaceName + (session.copyOf == nil ? "" : ", a copy"), short: session.workspaceName, label: "Folder", width: 280) { close in
            VStack(alignment: .leading, spacing: 4) {
                MacLabel(session.copyOf == nil ? "Folder on this Mac" : "Its own copy, on this Mac")
                Text(verbatim: PathWords.short(session.workspacePath))
                    .type(.macMono)
                    .foregroundStyle(HG.ink)
                    .textSelection(.enabled)
                    .padding(.vertical, 6)
                Rule()
                VStack(alignment: .leading, spacing: 0) {
                    Button("Show in Finder") {
                        close()
                        Outside.showInFinder(session.workspacePath)
                    }
                    Button("Open Terminal here") {
                        close()
                        Outside.openTerminal(in: session.workspacePath)
                    }
                    if session.copyOf == nil {
                        Button("Work in another folder") {
                            close()
                            FolderPanel.choose(from: session.workspacePath, onChange)
                        }
                        .disabled(session.isActive)
                    }
                }
                .buttonStyle(.macQuiet(HG.muted, .macRow, height: 32))
            }
        }
    }
}

/// The few words with a slash that the phone knows too.
@MainActor
enum SlashCommand {
    /// `true` when the text was one of them and nothing has to be sent.
    static func run(_ text: String, session: SessionSummary, window: WindowModel, app: AppModel) -> Bool {
        let parts = text.trimmingCharacters(in: .whitespacesAndNewlines).lowercased().split(separator: " ").map(String.init)
        guard let word = parts.first, word.hasPrefix("/"), parts.count <= 2 else { return false }
        switch word {
        case "/diff" where parts.count == 1:
            if window.side != .changes || window.openApproval != nil { window.toggle(.changes) }
        case "/model" where parts.count == 1:
            window.showMac()
        case "/stop" where parts.count == 1:
            guard let conversation = app.conversation(session.id) else { return true }
            Task { await conversation.socket.stopGeneration() }
        case "/mode" where parts.count == 2:
            guard let mode = AgentMode(rawValue: parts[1]) else {
                app.problem = "There is no mode \"\(parts[1])\". There are ask, plan, agent and auto."
                return true
            }
            if mode == .auto {
                window.ask = .auto(session.id)
            } else {
                app.choose(session.id, SessionChanges(mode: mode))
            }
        default:
            return false
        }
        return true
    }
}
