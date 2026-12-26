import SwiftUI

/// One session: what was said and done, what it waits for, and the message box.
struct ConversationView: View {
    @Environment(AppModel.self) private var app
    @Environment(WindowModel.self) private var window
    @Environment(\.accessibilityReduceMotion) private var reduceMotion
    @Environment(\.isInFront) private var isInFront
    @Environment(\.scenePhase) private var scenePhase

    let conversation: Conversation
    @ObservedObject var socket: SessionSocket
    let session: SessionSummary

    @State private var end = PageEnd()
    @State private var earlier = TranscriptWindow()

    static let column: CGFloat = 720

    private var isWorking: Bool { socket.agentState.isActive }

    var body: some View {
        let now = Standing(session, socket, window, app)
        let look = WorkSteps.Look(now.work, isHere: isInFront && scenePhase == .active)
        VStack(spacing: 0) {
            header(now)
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
            transcript(now)
            foot(now)
        }
        .environment(\.isMacInReach, app.isConnected)
        .onAppear {
            app.hold(conversation)
            window.waits(now.approval)
            window.focus()
        }
        .onDisappear { app.letGo(conversation) }
        .task(id: session.id) { await conversation.loadChanges() }
        .task(id: look) {
            guard look.isDue else { return }
            try? await Task.sleep(for: WorkSteps.glance)
            if !Task.isCancelled { await conversation.steps.look(at: socket.work ?? session.work) }
        }
        // A commit changes them too, and so does work beside this one.
        .onChange(of: now.work?.changes) { _, _ in Task { await conversation.loadChanges() } }
        .onChange(of: now.approval?.id) { _, _ in window.waits(now.approval) }
        .onChange(of: window.answerRequest) { _, _ in end.go(animated: !reduceMotion) }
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

    private func header(_ now: Standing) -> some View {
        let facts = now.work.map(WorkFact.all) ?? []
        let workerName = app.name(session.worker)
        let suffix = session.isInCopy ? Copy.Head.inOwnCopy(", \(workerName)") : ", \(workerName)"
        return TopBar(height: facts.isEmpty ? 52 : 76) {
            VStack(alignment: .leading, spacing: 0) {
                VStack(alignment: .leading, spacing: 0) {
                    Text(session.title).type(.macBar).foregroundStyle(HG.ink)
                    HStack(spacing: 0) {
                        if app.supportsProjects {
                            Button {
                                let path = session.effectiveProjectPath
                                if window.isSingle { Desk.shared.showProject(path) } else { window.showProject(path) }
                            } label: {
                                Text(session.workspaceName)
                                    .lineLimit(1)
                                    .truncationMode(.middle)
                            }
                            .buttonStyle(.macQuiet(HG.muted, .macNote, height: 18))
                            .help(Copy.Project.openProject)
                            .accessibilityHint(Copy.Project.openProject)
                            Text(suffix)
                                .type(.macNote)
                                .foregroundStyle(HG.muted)
                                .lineLimit(1)
                        } else {
                            let place = "\(session.workspaceName), \(workerName)"
                            Text(session.isInCopy ? Copy.Head.inOwnCopy(place) : place)
                                .type(.macNote)
                                .foregroundStyle(HG.muted)
                                .lineLimit(1)
                        }
                    }
                }
                .lineLimit(1)
                .contextMenu { SessionMenu(session: session) }
                .accessibilityElement(children: app.supportsProjects ? .contain : .combine)
                if !facts.isEmpty { FactLine(facts: facts) { window.toggle(WindowModel.Side($0)) } }
            }
            .frame(maxWidth: .infinity, alignment: .leading)
            // Once the panel shows one of them, it has the same names at its own top.
            if window.side == nil || window.openApproval != nil {
                HStack(spacing: 18) {
                    // The facts have the numbers already.
                    Button { window.toggle(.changes) } label: { ChangesName(totals: facts.isEmpty ? conversation.changeTotals : nil) }
                    Button(WindowModel.Side.files.title()) { window.toggle(.files) }
                }
                .buttonStyle(.macQuiet())
                .fixedSize()
            }
        }
    }

    private var plan: PlanProgress? {
        let steps = Standing.plan(session, socket)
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

    private func transcript(_ now: Standing) -> some View {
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
                // The buttons for both stand in the row above the message box.
                if let approval = now.approval, window.openApproval != approval.id {
                    ApprovalBox(approval: approval, folder: session.workspacePath, isInSight: inSight(approval.id)) { window.look(at: approval) }
                }
                if let question = now.question {
                    QuestionForm(question: question, draft: conversation.answer, focusRequest: window.answerRequest)
                        .disabled(now.sending != nil)
                        .padding(.top, 8)
                }
                ForEach(Array(socket.queuedSteers.enumerated()), id: \.element.id) { index, steer in
                    QueuedMessage(
                        text: steer.content,
                        pictureCount: steer.imageDataURLs.count,
                        place: index == 0 ? "Next in queue" : "Number \(index + 1) in queue",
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
        .keeps(end)
        .onChange(of: items.count, initial: true) { _, count in earlier.changed(count: count, isAtEnd: end.isAtEnd) }
        .onChange(of: socket.messages.count) { _, _ in if socket.messages.last?.role == .user { end.go(animated: false) } }
        .onChange(of: socket.queuedSteers.count) { old, new in if new > old { end.go(animated: false) } }
        .overlay(alignment: .bottom) {
            if !end.isAtEnd, !items.isEmpty {
                Button("Go to end") { end.go(animated: !reduceMotion) }
                    .buttonStyle(.macPill(isFilled: false, height: 28))
                    .background { Capsule(style: .circular).fill(HG.background) }
                    .padding(.bottom, 10)
            }
        }
        .overlay {
            if isBlank { BlankSession(session: session) } else if items.isEmpty, !socket.hasHistory { OpeningSession() }
        }
    }

    /// Nothing was said in it yet. Before the Mac has answered, only its count of messages tells.
    private var isBlank: Bool {
        guard socket.messages.isEmpty, socket.queuedSteers.isEmpty, !isWorking else { return false }
        return socket.hasHistory || session.messageCount == 0
    }

    private func inSight(_ id: String) -> Binding<Bool> {
        Binding(get: { window.boxInSight == id }, set: { window.box(of: id, isInSight: $0) })
    }

    /// First where it stands in the conversation. At its end already, or too long for that, it
    /// opens at the right.
    private func look(at approval: ApprovalRequest) {
        if !end.isAtEnd, ApprovalBox.fits(approval) {
            end.go(animated: !reduceMotion)
        } else {
            window.look(at: approval)
        }
    }

    // MARK: - Below it

    private func foot(_ now: Standing) -> some View {
        VStack(alignment: .leading, spacing: 12) {
            if let connection { connection }
            if session.worker.isLocal { ModelNotice() }
            let news = app.news.map { SessionSocket.Notice(text: $0, isProblem: false) }
            if let notice = app.problem.map({ SessionSocket.Notice(text: $0) }) ?? socket.notice ?? news {
                ProblemLine(text: notice.text, isProblem: notice.isProblem) {
                    socket.putAwayNotice()
                    (app.problem, app.news) = (nil, nil)
                }
            }
            NextStep(now: now, conversation: conversation, steps: conversation.steps, answer: conversation.answer, onLook: look)
                .padding(.horizontal, 4)
                .padding(.bottom, -4)
            if let files = app.files {
                let env = files.env(.session(session.id))
                RunNotices(files: files, place: .session(session.id)) { path in window.openFile(path) }.padding(.horizontal, 4)
                if let byHand = now.work?.byHand, byHand.contains(where: { !$0.isEmpty }) {
                    ByHandLine(paths: byHand).padding(.horizontal, 4)
                }
                if let secret = socket.secret { SecretCard(secret: secret, env: env) { socket.secret = nil }.id(secret.id) }
                KeyNotice(text: Bindable(conversation).draft, keys: window.keys, env: env) { send(now: false) }.padding(.horizontal, 4)
            }
            box(now)
                .looksForKeys(in: conversation.draft, window.keys)
                .task(id: isWorking) { app.files?.runChanged(in: .session(session.id), isWorking: isWorking) }
            if isSteering {
                Text("Return queues this. Steer now interrupts the agent.")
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
                StatusMark(kind: .working, size: 14)
                Text("Reconnecting to Hypergravity. Your conversation is safe.")
                    .type(.macRow)
                    .foregroundStyle(HG.muted)
            }
            .padding(.horizontal, 4)
        )
    }

    private var isSteering: Bool { isWorking && conversation.hasDraft }

    private func box(_ now: Standing) -> some View {
        @Bindable var conversation = conversation
        // There is one filled button on the page, and the next step comes first.
        let isFilled = now.row?.filled == nil
        return MessageBox(
            prompt: ChoiceWords.prompt(isWorking: isWorking, isWaiting: now.approval != nil || now.question != nil),
            text: $conversation.draft,
            pictures: $conversation.pictures,
            folder: session.workspacePath,
            seesPictures: session.worker.seesPictures(models: app.models),
            focusRequest: window.focusRequest,
            onSend: { send(now: false) }
        ) {
            ModeChoice(
                mode: session.agentMode,
                approvesFiles: value(\.autoApprove) { SessionChanges(approvesEverything: $0) },
                sandbox: value(\.sandboxPolicy) { SessionChanges(sandbox: $0) }
            ) { mode in
                if mode == .auto {
                    if session.agentMode != .auto { window.ask = .auto(session.id) }
                } else {
                    change(SessionChanges(mode: mode))
                }
            }
            // Two answers need the room while it works, and nothing else can change then.
            if !isSteering {
                WorkerChoice(
                    worker: session.worker,
                    isWorking: isWorking,
                    effort: value(\.reasoningEffort) { SessionChanges(effort: $0) },
                    context: value(\.contextLength) { SessionChanges(context: $0) }
                ) { change(SessionChanges(worker: $0)) }
                SessionFolder(session: session) { change(SessionChanges(folder: $0)) }
            }
        } actions: {
            if isSteering {
                Button("Queue") { send(now: false) }.buttonStyle(.macPill(isFilled: false))
                Button("Steer now") { send(now: true) }.buttonStyle(.macPill(isFilled: isFilled))
            } else {
                let canSend = conversation.hasDraft && socket.connectionState.isConnected
                // Without anything to send it stays an outline.
                Button("Send") { send(now: false) }
                    .buttonStyle(.macPill(isFilled: isFilled && canSend))
                    .disabled(!canSend)
            }
        }
    }

    private func send(now: Bool) { window.send(now: now, app) }

    private func change(_ change: SessionChanges) { app.choose(session.id, change) }

    private func value<Value>(_ path: KeyPath<SessionSummary, Value>, _ request: @escaping (Value) -> SessionChanges) -> Binding<Value> {
        Binding(get: { session[keyPath: path] }, set: { change(request($0)) })
    }
}

/// The row above the message box: how it stands and what can be done about it. A view of its
/// own, so that an answer being typed draws this again and not the conversation.
private struct NextStep: View {
    @Environment(AppModel.self) private var app
    @Environment(WindowModel.self) private var window

    let now: Standing
    let conversation: Conversation
    @ObservedObject var steps: WorkSteps
    @ObservedObject var answer: AnswerDraft
    let onLook: (ApprovalRequest) -> Void

    var body: some View {
        if let row = now.row {
            WorkRowView(
                row: row,
                running: steps.running ?? now.sending,
                isInReach: now.isInReach,
                subject: now.approval?.id ?? now.question?.id,
                isReady: isReady,
                onOpen: more.map { more in { more() } }
            ) { choice in
                switch choice {
                case let .step(step): window.take(step, now, in: conversation, app)
                case .look: if let approval = now.approval { onLook(approval) }
                }
            }
        }
    }

    /// Something has to be chosen or typed before it can be sent.
    private func isReady(_ choice: WorkRow.Choice) -> Bool {
        guard choice.action == .answer, let question = now.question else { return true }
        return answer.answer(to: question) != nil
    }

    /// What a click on the sentence shows, where there is more to see than the sentence.
    private var more: (() -> Void)? {
        if let approval = now.approval {
            return window.openApproval == approval.id ? nil : { onLook(approval) }
        }
        guard now.question == nil, let side = now.work?.opens.map(WindowModel.Side.init) else { return nil }
        // It only opens here. What closes it stands at the top of the panel.
        return window.side == side && window.openApproval == nil ? nil : { window.open(side) }
    }
}

/// A session in which nothing was said yet, such as one that was begun on the iPhone or in the
/// terminal.
private struct BlankSession: View {
    let session: SessionSummary

    var body: some View {
        ViewThatFits(in: .vertical) {
            VStack(spacing: 14) {
                BlackHoleView(state: .idle, size: 230, framing: .open, touch: .turnAndRipple)
                words
            }
            words
        }
        .padding(24)
        .frame(maxWidth: .infinity, maxHeight: .infinity)
    }

    private var words: some View {
        VStack(spacing: 6) {
            Text("What’s the task?")
                .type(.macTitle)
                .foregroundStyle(HG.ink)
                .accessibilityAddTraits(.isHeader)
            Text(session.agentMode.explanation(asksForFiles: !session.autoApprove))
                .type(.macBody)
                .foregroundStyle(HG.muted)
                .multilineTextAlignment(.center)
                .fixedSize(horizontal: false, vertical: true)
        }
        .frame(maxWidth: 420)
    }
}

/// While an existing session is read. A quick one shows nothing, so that nothing flashes.
struct OpeningSession: View {
    @State private var isSlow = false

    var body: some View {
        VStack(spacing: 14) {
            OrbitRing(size: 34, dotSize: 9, lineWidth: 1.5)
            Text("Opening session").type(.macBody).foregroundStyle(HG.muted)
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
                .contextMenu { Button("Copy answer") { Clipboard.copy(message.content) } }
        case let .message(message):
            SentMessage(
                message: message,
                note: message.role == .steer ? "Sent while working" : nil,
                maxWidth: 480
            )
            .contextMenu {
                Button("Copy message") { Clipboard.copy(message.content) }
                Button("Restore files to before this…") { window.ask = .restore(sessionID, before: message.id) }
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
        ChoiceButton(choice: .folder, title: session.workspaceName + (session.isInCopy ? ", copy" : ""), short: session.workspaceName, label: "Folder", width: 280) { close in
            VStack(alignment: .leading, spacing: 4) {
                MacLabel(session.isInCopy ? "Session copy on this Mac" : "Folder on this Mac")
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
                    // A copy belongs to its session, so that one stays where it is.
                    if session.copyOf == nil {
                        Button("Change folder") {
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
            window.open(.changes)
        case "/model" where parts.count == 1:
            window.showMac()
        case "/stop" where parts.count == 1:
            guard let conversation = app.conversation(session.id) else { return true }
            Task { await conversation.steps.run(.stop, work: conversation.socket.work ?? session.work) }
        case "/mode" where parts.count == 2:
            guard let mode = AgentMode(rawValue: parts[1]) else {
                app.problem = "Unknown mode “\(parts[1])”. Use ask, plan, agent, or auto."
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
