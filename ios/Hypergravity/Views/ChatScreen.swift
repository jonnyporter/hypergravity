import SwiftUI

/// One session: what was said, what it did, and the field to answer in.
struct ChatScreen: View {
    @ObservedObject var chat: ChatModel

    @EnvironmentObject private var appState: AppState
    @EnvironmentObject private var tipJar: TipJarManager
    @EnvironmentObject private var navigator: Navigator
    @Environment(\.scenePhase) private var scenePhase
    @Environment(\.dynamicTypeSize) private var typeSize

    @FocusState private var isTyping: Bool
    @State private var height: CGFloat = 800
    @State private var showsReach = false
    @State private var showsTip = false
    @State private var cameFromBackground = false

    private var isOnTop: Bool { navigator.path.last == .chat(chat) }

    /// While the keyboard is open on a small phone, or with very large text.
    private var isTight: Bool { isTyping && (typeSize.isAccessibilitySize || height < 440) }

    var body: some View {
        let look = WorkSteps.Look(chat.work, isHere: isOnTop && scenePhase == .active && !showsReach && !showsTip)
        VStack(spacing: 0) {
            head
            Conversation(chat: chat)
            ComposerBar(chat: chat, showsReach: $showsReach, isTyping: $isTyping, isTight: isTight)
                // It takes what it needs, the conversation gets the rest.
                .layoutPriority(1)
        }
        .onGeometryChange(for: CGFloat.self) { $0.size.height } action: { height = $0 }
        .screen()
        .environment(\.isMacInReach, chat.isInReach)
        .onAppear { chat.open() }
        .onChange(of: scenePhase) { _, phase in
            switch phase {
            case .background: cameFromBackground = true
            case .active:
                // From the background the whole app connects anew, and this session with it.
                if cameFromBackground { cameFromBackground = false } else { Task { await chat.socket.handleForegroundResume() } }
            default: break
            }
        }
        .onChange(of: appState.networkGeneration) { _, _ in chat.socket.reconnectNow() }
        .onChange(of: tipJar.shouldPresentTipPrompt) { _, _ in offerTip() }
        .onChange(of: isOnTop) { _, _ in offerTip() }
        .onChange(of: isOnTop && !showsReach, initial: true) { _, isWatched in chat.isWatched = isWatched }
        .task(id: look) {
            guard look.isDue else { return }
            try? await Task.sleep(for: WorkSteps.glance)
            if !Task.isCancelled { await chat.steps.look(at: chat.work) }
        }
        // A sheet does not always inherit these, and would crash without them.
        .sheet(isPresented: $showsReach) { ReachSheet(chat: chat).environmentObject(navigator) }
        .sheet(isPresented: $showsTip, onDismiss: tipJar.dismissPrompt) { TipScreen().environmentObject(tipJar) }
    }

    private func offerTip() {
        guard tipJar.shouldPresentTipPrompt, !tipJar.hasDonated, isOnTop, !showsReach, !chat.isWorking else { return }
        showsTip = true
    }

    private var head: some View {
        let facts = chat.work.map(WorkFact.all) ?? []
        return VStack(spacing: 0) {
            HStack(alignment: .top, spacing: 8) {
                BackButton { navigator.back() }
                VStack(alignment: .leading, spacing: 0) {
                    Text(chat.session.title)
                        .type(.bar)
                        .foregroundStyle(HG.ink)
                        .lineLimit(1)
                        .accessibilityAddTraits(.isHeader)
                    Button {
                        navigator.open(.project(ProjectWork.projectPath(of: chat.session)))
                    } label: {
                        ViewThatFits(in: .horizontal) {
                            Text(place(appState.name(chat.session.worker)))
                            // The box below names the model as well.
                            Text(place(agentName))
                        }
                        .type(.label)
                        .foregroundStyle(HG.muted)
                        .lineLimit(1)
                        .padding(.top, 2)
                        .frame(maxWidth: .infinity, minHeight: 44, alignment: .topLeading)
                        .contentShape(Rectangle())
                    }
                    .buttonStyle(.row)
                    .accessibilityElement(children: .combine)
                    .accessibilityAddTraits(.isButton)
                    .accessibilityHint(Copy.Project.openProject)
                }
                .padding(.top, 2)
                .frame(maxWidth: .infinity, alignment: .leading)
                // Otherwise it is the first of the facts.
                if facts.isEmpty { changes }
            }
            .padding(.leading, 12)
            .padding(.trailing, Space.side)
            .padding(.top, 2)
            .padding(.bottom, chat.plan == nil || isTight || !facts.isEmpty ? 0 : 6)
            if !facts.isEmpty, !isTight {
                FactLine(facts: facts) { navigator.open(.page($0, of: chat)) }
                    .padding(.horizontal, Space.side)
                    .frame(maxWidth: .infinity, alignment: .leading)
                    .overlay(alignment: .top) { Rule() }
            }
            if let plan = chat.plan, !isTight {
                PlanStrip(progress: plan).padding(.horizontal, Space.side)
            }
        }
        .frame(maxWidth: ScreenWidth.column)
        .frame(maxWidth: .infinity)
        .overlay(alignment: .bottom) { Rule() }
    }

    private var agentName: String {
        let worker = chat.session.worker
        return worker.isLocal ? appState.name(worker) : AgentInfo.name(of: worker.agentID, in: appState.agents)
    }

    private func place(_ worker: String) -> String {
        let place = "\(chat.session.workspaceName), \(worker)"
        return chat.session.isInCopy ? Copy.Head.inOwnCopy(place) : place
    }

    /// What is not committed in the folder, where the Mac says nothing about the work itself.
    @ViewBuilder
    private var changes: some View {
        if !chat.isBlank {
            Button { navigator.open(.chatFiles(chat)) } label: { FilesSign().frame(minWidth: 44, minHeight: 44).contentShape(Rectangle()) }
                .buttonStyle(.row)
                .foregroundStyle(HG.muted)
                .accessibilityLabel(Copy.Files.title)
        }
        if let changes = chat.changes, changes.added + changes.removed > 0 {
            Button { navigator.open(.chatChanges(chat)) } label: {
                ChangeCounts(added: changes.added, removed: changes.removed)
                    .frame(minWidth: 44, minHeight: 44)
            }
            .buttonStyle(.row)
            .accessibilityHint("Shows what changed")
        } else if chat.changes != nil, chat.work == nil, !chat.isBlank {
            // The only way to push from here with an older helper.
            Button("Changes") { navigator.open(.chatChanges(chat)) }
                .buttonStyle(.quiet(HG.muted, .label, alignment: .trailing))
                .fixedSize()
        }
    }
}

// MARK: - The conversation

private struct Conversation: View {
    @ObservedObject var chat: ChatModel

    @EnvironmentObject private var navigator: Navigator
    @Environment(\.accessibilityReduceMotion) private var reduceMotion

    @State private var end = PageEnd()
    @State private var window = TranscriptWindow()
    @State private var restoring: ChatMessage?

    private var isEmpty: Bool {
        chat.items.isEmpty && chat.need?.approval == nil && chat.socket.queuedSteers.isEmpty
    }

    var body: some View {
        if isEmpty {
            if chat.isBlank {
                BlankConversation(chat: chat)
            } else if chat.socket.hasHistory {
                // The first words are on their way to the screen.
                Color.clear
            } else {
                Opening(isInReach: chat.isInReach)
            }
        } else {
            let hidden = window.hidden(of: chat.items.count)
            ScrollView {
                VStack(alignment: .leading, spacing: 16) {
                    if hidden > 0 {
                        EarlierMessages(count: hidden) { showEarlier() }
                    }
                    ForEach(chat.items.dropFirst(hidden)) { item in
                        view(for: item)
                    }
                    ending
                }
                .padding(.horizontal, Space.side)
                .padding(.top, 18)
                .padding(.bottom, 17)
                .frame(maxWidth: ScreenWidth.column)
                .frame(maxWidth: .infinity)
                .standsAt(end)
            }
            .keeps(end)
            .scrollDismissesKeyboard(.interactively)
            .pullForNews { await chat.socket.refreshNow() }
            .overlay(alignment: .bottomTrailing) {
                if !end.isAtEnd {
                    Button { end.go(animated: !reduceMotion) } label: {
                        Chevron(direction: .down, width: 14, lineWidth: 1.8)
                            .foregroundStyle(HG.ink)
                            .frame(width: 44, height: 44)
                            .background { Circle().fill(HG.raised) }
                            .overlay { Circle().strokeBorder(HG.rule, lineWidth: 1) }
                    }
                    .buttonStyle(.row)
                    .padding(.trailing, Space.side)
                    .padding(.bottom, 12)
                    .accessibilityLabel("Go to end")
                }
            }
            .onChange(of: chat.items.count, initial: true) { _, count in window.changed(count: count, isAtEnd: end.isAtEnd) }
            .onChange(of: chat.sentCount) { _, _ in end.go(animated: false) }
            .onChange(of: chat.endRequests) { _, _ in end.go(animated: !reduceMotion) }
            .onChange(of: end.isAtEnd, initial: true) { _, isAtEnd in chat.isAtEnd = isAtEnd }
            .sheet(item: $restoring) { RestoreSheet(chat: chat, message: $0) }
        }
    }

    private func showEarlier() {
        end.keepPlace()
        window.showEarlier(of: chat.items.count)
    }

    @ViewBuilder
    private func view(for item: TranscriptItem) -> some View {
        switch item {
        case let .message(message):
            if message.role == .assistant {
                MessageText(text: message.content).equatable()
            } else {
                SentMessage(
                    message: message,
                    note: message.role == .steer ? "Sent while working, \(TimestampFormatter.short(message.createdAt))" : nil
                )
                .contextMenu {
                    Button("Copy") { UIPasteboard.general.string = message.content }
                    Button("Restore files to before this") { restoring = message }
                }
            }
        case let .activity(activity):
            StepList(steps: activity.steps, seconds: chat.stepSeconds)
        }
    }

    /// What it wants to do and may not yet, and what waits its turn. The answers stand in the
    /// row above the message field.
    @ViewBuilder
    private var ending: some View {
        if let approval = chat.need?.approval {
            ApprovalBox(
                approval: approval, folder: chat.session.workspacePath,
                isInSight: Binding(get: { chat.boxInSight == approval.id }, set: { chat.box(of: approval.id, isInSight: $0) })
            ) { navigator.open(.chatApproval(chat, approvalID: approval.id)) }
        }
        ForEach(Array(chat.socket.queuedSteers.enumerated()), id: \.element.id) { index, queued in
            QueuedMessage(
                text: queued.content,
                pictureCount: queued.imageDataURLs.count,
                place: index == 0 ? "Next in queue" : "Number \(index + 1) in queue",
                isBusy: chat.socket.cancellingSteerIDs.contains(queued.id),
                onSendNow: { chat.sendNow(queued) },
                onRemove: { Task { await chat.socket.cancelSteer(steerID: queued.id) } }
            )
        }
    }

}

/// Until the Mac has sent what was said so far.
private struct Opening: View {
    let isInReach: Bool

    var body: some View {
        VStack(spacing: 18) {
            if isInReach { OrbitRing(size: 44, dotSize: 12, lineWidth: 2) } else { QuietHole(size: 84) }
            Text(isInReach ? "Opening session" : "Waiting for your Mac to respond")
                .type(.small)
                .foregroundStyle(HG.muted)
                .multilineTextAlignment(.center)
        }
        .padding(.horizontal, 28)
        .frame(maxWidth: .infinity, maxHeight: .infinity)
        .accessibilityElement(children: .combine)
        .accessibilityAddTraits(.updatesFrequently)
    }
}

/// A session in which nothing has been said yet.
private struct BlankConversation: View {
    @ObservedObject var chat: ChatModel
    @EnvironmentObject private var navigator: Navigator

    var body: some View {
        GeometryReader { proxy in
            ScrollView {
                VStack(spacing: 0) {
                    Spacer(minLength: 12)
                    let size = min(230, max(120, proxy.size.height * 0.4))
                    BlackHoleView(
                        state: .idle, size: size, framing: .open, touch: .turnAndRipple,
                        isCovered: navigator.path.last != .chat(chat)
                    )
                    Text("What’s the task?")
                        .type(.title)
                        .foregroundStyle(HG.ink)
                        .padding(.top, 14)
                        .accessibilityAddTraits(.isHeader)
                    Text(chat.session.agentMode.explanation(asksForFiles: !chat.session.autoApprove))
                        .type(.small)
                        .foregroundStyle(HG.muted)
                        .multilineTextAlignment(.center)
                        .fixedSize(horizontal: false, vertical: true)
                        .padding(.top, 8)
                        .padding(.bottom, 20)
                    VStack(spacing: 0) {
                        ForEach(["Explore this project", "Review the latest changes", "Find bugs and issues"], id: \.self) { words in
                            Button { chat.start(with: words) } label: {
                                LinkRowLabel(title: words, minHeight: 48)
                            }
                            .buttonStyle(.row)
                        }
                    }
                    Spacer(minLength: 12)
                }
                .padding(.horizontal, Space.side)
                .frame(minHeight: proxy.size.height)
                .frame(maxWidth: ScreenWidth.column)
                .frame(maxWidth: .infinity)
            }
            .scrollBounceBehavior(.basedOnSize)
            .scrollDismissesKeyboard(.interactively)
        }
    }
}

// MARK: - How far it may go

/// How freely it works, for an open session.
struct ReachSheet: View {
    @ObservedObject var chat: ChatModel

    @EnvironmentObject private var navigator: Navigator
    @Environment(\.dismiss) private var dismiss
    @State private var asksForAuto = false

    var body: some View {
        if asksForAuto {
            AutoSheet(sandbox: chat.session.sandboxPolicy, folder: chat.session.workspacePath) {
                chat.choose(SessionChanges(mode: .auto))
            } onCancel: {
                asksForAuto = false
            }
        } else {
            BottomSheet(title: "Mode and access") {
                let session = chat.session
                ReachPicker(mode: session.agentMode, asksForFiles: !session.autoApprove) { mode in
                    guard mode != session.agentMode else { return }
                    if mode == .auto { asksForAuto = true } else { chat.choose(SessionChanges(mode: mode)) }
                }
                .padding(.top, 20)
                FreelyChoices(
                    mode: session.agentMode,
                    approvesFiles: Binding(get: { session.autoApprove }, set: { chat.choose(SessionChanges(approvesEverything: $0)) }),
                    sandbox: Binding(get: { session.sandboxPolicy }, set: { chat.choose(SessionChanges(sandbox: $0)) })
                )
                .padding(.top, 16)
                // A copy belongs to its session, so that one stays where it is.
                if session.copyOf == nil {
                    Button {
                        dismiss()
                        navigator.open(.chatFolder(chat))
                    } label: {
                        LinkRowLabel(title: "Folder", note: PathWords.short(session.workspacePath))
                    }
                    .buttonStyle(.row)
                }
                Button("Done") { dismiss() }
                    .buttonStyle(.pill(.outlined))
                    .padding(.top, 16)
            }
        }
    }
}

/// Below the stops: whether it asks before it changes a file, and where its commands may write.
/// The same for a new session and an open one.
struct FreelyChoices: View {
    let mode: AgentMode
    @Binding var approvesFiles: Bool
    @Binding var sandbox: SandboxPolicy

    var body: some View {
        VStack(alignment: .leading, spacing: 0) {
            Toggle(isOn: Binding(get: { !approvesFiles }, set: { approvesFiles = !$0 })) {
                RowText(title: Copy.Freely.asksForFiles, note: mode == .agent ? nil : Copy.Freely.asksForFilesRests)
            }
            .toggleStyle(SwitchStyle())
            .disabled(mode != .agent)
            .padding(.vertical, 8)
            .frame(minHeight: 62)
            .overlay(alignment: .top) { Rule() }
            SectionLabel("Where commands can write")
                .padding(.top, 18)
                .padding(.bottom, 8)
                .overlay(alignment: .top) { Rule() }
            ForEach(SandboxPolicy.allCases) { policy in
                ChoiceRow(title: policy.title, note: policy.note, isOn: sandbox == policy, minHeight: 62, hasRule: policy != SandboxPolicy.allCases.first) {
                    sandbox = policy
                }
            }
        }
    }
}
