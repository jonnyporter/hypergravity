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
        // A sheet does not always inherit these, and would crash without them.
        .sheet(isPresented: $showsReach) { ReachSheet(chat: chat).environmentObject(navigator) }
        .sheet(isPresented: $showsTip, onDismiss: tipJar.dismissPrompt) { TipScreen().environmentObject(tipJar) }
    }

    private func offerTip() {
        guard tipJar.shouldPresentTipPrompt, !tipJar.hasDonated, isOnTop, !showsReach, !chat.isWorking else { return }
        showsTip = true
    }

    private var head: some View {
        VStack(spacing: 0) {
            HStack(spacing: 8) {
                BackButton { navigator.back() }
                VStack(alignment: .leading, spacing: 0) {
                    Text(chat.session.title)
                        .type(.bar)
                        .foregroundStyle(HG.ink)
                        .lineLimit(1)
                        .accessibilityAddTraits(.isHeader)
                    Text("\(chat.session.workspaceName), \(appState.displayName(for: chat.session.modelID))")
                        .type(.label)
                        .foregroundStyle(HG.muted)
                        .lineLimit(1)
                }
                .frame(maxWidth: .infinity, alignment: .leading)
                if let changes = chat.changes, changes.added + changes.removed > 0 {
                    Button { navigator.open(.chatChanges(chat)) } label: {
                        ChangeCounts(added: changes.added, removed: changes.removed)
                            .frame(minWidth: 44, minHeight: 44)
                    }
                    .buttonStyle(.row)
                    .accessibilityHint("Shows what changed")
                }
            }
            .padding(.leading, 12)
            .padding(.trailing, Space.side)
            .padding(.top, 2)
            .padding(.bottom, chat.plan == nil || isTight ? 6 : 12)
            if let plan = chat.plan, !isTight {
                PlanStrip(progress: plan).padding(.horizontal, Space.side)
            }
        }
        .frame(maxWidth: ScreenWidth.column)
        .frame(maxWidth: .infinity)
        .overlay(alignment: .bottom) { Rule() }
    }
}

// MARK: - The conversation

private struct Conversation: View {
    @ObservedObject var chat: ChatModel

    @EnvironmentObject private var navigator: Navigator
    @Environment(\.accessibilityReduceMotion) private var reduceMotion

    /// Follows the end until someone scrolls up.
    @State private var follows = true
    @State private var isTouched = false
    @State private var lastOffset: CGFloat = 0
    @State private var hasSettled = false

    private static let end = "END"

    private var isEmpty: Bool {
        chat.items.isEmpty && chat.need == nil && chat.socket.queuedSteers.isEmpty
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
            ScrollViewReader { proxy in
                ScrollView {
                    LazyVStack(alignment: .leading, spacing: 16) {
                        ForEach(chat.items) { item in
                            view(for: item)
                        }
                        ending
                        Color.clear.frame(height: 1).id(Self.end)
                    }
                    .padding(.horizontal, Space.side)
                    .padding(.top, 18)
                    .frame(maxWidth: ScreenWidth.column)
                    .frame(maxWidth: .infinity)
                }
                .scrollDismissesKeyboard(.interactively)
                .pullForNews { await chat.socket.refreshNow() }
                .modifier(ScrollWatch(follows: $follows, isTouched: $isTouched, lastOffset: $lastOffset))
                .overlay(alignment: .bottomTrailing) {
                    if !follows {
                        Button {
                            follows = true
                            withAnimation(reduceMotion ? nil : .snappy(duration: 0.3)) { proxy.scrollTo(Self.end, anchor: .bottom) }
                        } label: {
                            Chevron(direction: .down, width: 14, lineWidth: 1.8)
                                .foregroundStyle(HG.ink)
                                .frame(width: 44, height: 44)
                                .background { Circle().fill(HG.raised) }
                                .overlay { Circle().strokeBorder(HG.rule, lineWidth: 1) }
                        }
                        .buttonStyle(.row)
                        .padding(.trailing, Space.side)
                        .padding(.bottom, 12)
                        .accessibilityLabel("Go to the end")
                    }
                }
                .onAppear { settle(proxy) }
                .onChange(of: chat.items) { _, _ in follow(proxy) }
                .onChange(of: chat.socket.streamRevision) { _, _ in follow(proxy) }
                .onChange(of: chat.socket.queuedSteers) { _, _ in follow(proxy) }
                .onChange(of: chat.sentCount) { _, _ in
                    follows = true
                    follow(proxy)
                }
                .onReceive(NotificationCenter.default.publisher(for: UIResponder.keyboardDidShowNotification)) { _ in
                    follow(proxy)
                }
            }
        }
    }

    private func follow(_ proxy: ScrollViewProxy) {
        guard follows, !isTouched else { return }
        // After the new lines have their height.
        DispatchQueue.main.async { proxy.scrollTo(Self.end, anchor: .bottom) }
    }

    /// Rows get their real heights as they appear, so the end is reached in a few steps.
    private func settle(_ proxy: ScrollViewProxy) {
        guard !hasSettled else { return }
        hasSettled = true
        Task {
            for wait in [0, 60, 160, 300] {
                try? await Task.sleep(for: .milliseconds(wait))
                guard follows, !isTouched else { return }
                proxy.scrollTo(Self.end, anchor: .bottom)
            }
        }
    }

    @ViewBuilder
    private func view(for item: TranscriptItem) -> some View {
        switch item {
        case let .message(message):
            if message.role == .assistant {
                MessageText(text: message.content).equatable()
            } else {
                OwnMessage(
                    text: message.content,
                    pictures: message.imageDataURLs,
                    note: message.role == .steer ? "Sent while it worked, \(TimestampFormatter.short(message.createdAt))" : nil
                )
            }
        case let .activity(activity):
            StepList(steps: activity.steps, seconds: chat.stepSeconds)
        }
    }

    /// What waits for an answer, and what waits its turn.
    @ViewBuilder
    private var ending: some View {
        if let need = chat.need {
            WaitingCard(
                need: need, isSending: chat.isSending(need),
                onLook: { look(at: need) },
                onApprove: { approval in Task { _ = await chat.decide(approval, .approve) } }
            )
        }
        ForEach(Array(chat.socket.queuedSteers.enumerated()), id: \.element.id) { index, queued in
            QueuedMessage(
                text: queued.content,
                pictureCount: queued.imageDataURLs.count,
                place: index == 0 ? "Next in line" : "Number \(index + 1) in line",
                isBusy: chat.socket.cancellingSteerIDs.contains(queued.id),
                onSendNow: { chat.sendNow(queued) },
                onRemove: { Task { await chat.socket.cancelSteer(steerID: queued.id) } }
            )
        }
    }

    private func look(at need: WaitingCard.Need) {
        switch need {
        case let .approval(approval): navigator.open(.chatApproval(chat, approvalID: approval.id))
        case let .question(question): navigator.open(.chatQuestion(chat, questionID: question.id))
        case .unknown: break
        }
    }
}

/// Until the Mac has sent what was said so far.
private struct Opening: View {
    let isInReach: Bool

    var body: some View {
        VStack(spacing: 18) {
            if isInReach { OrbitRing(size: 44, dotSize: 12, lineWidth: 2) } else { QuietHole(size: 84) }
            Text(isInReach ? "Opening the session" : "The session opens once your Mac answers")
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
                    Text("What should it do?")
                        .type(.title)
                        .foregroundStyle(HG.ink)
                        .padding(.top, 14)
                        .accessibilityAddTraits(.isHeader)
                    Text(chat.session.agentMode.explanation)
                        .type(.small)
                        .foregroundStyle(HG.muted)
                        .multilineTextAlignment(.center)
                        .fixedSize(horizontal: false, vertical: true)
                        .padding(.top, 8)
                        .padding(.bottom, 20)
                    VStack(spacing: 0) {
                        ForEach(["Look around in this project", "Review the latest changes", "Find bugs and weak spots"], id: \.self) { words in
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

/// Knows whether the end is in view and whether a finger is moving the page.
private struct ScrollWatch: ViewModifier {
    @Binding var follows: Bool
    @Binding var isTouched: Bool
    @Binding var lastOffset: CGFloat

    private struct Place: Equatable {
        let offset: CGFloat
        let content: CGFloat
        let height: CGFloat
    }

    func body(content: Content) -> some View {
        if #available(iOS 18.0, *) {
            content
                .onScrollPhaseChange { _, phase in
                    switch phase {
                    case .interacting, .decelerating: isTouched = true
                    case .tracking, .animating: break
                    default: isTouched = false
                    }
                }
                .onScrollGeometryChange(for: Place.self) { geometry in
                    Place(offset: geometry.visibleRect.minY, content: geometry.contentSize.height, height: geometry.visibleRect.height)
                } action: { _, place in
                    let below = max(0, place.content - (place.offset + place.height))
                    if isTouched {
                        if place.content > place.height + 10, place.offset < lastOffset - 2, below > 4 {
                            follows = false
                        } else if below <= 44 {
                            follows = true
                        }
                    } else if !follows, below <= 36 {
                        follows = true
                    }
                    lastOffset = place.offset
                }
        } else {
            content.simultaneousGesture(DragGesture(minimumDistance: 8).onChanged { value in
                if value.translation.height > 12 { follows = false }
            })
        }
    }
}

// MARK: - How far it may go

/// The stops from asking to working alone, for an open session.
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
            BottomSheet(title: "How far it may go alone") {
                ReachPicker(mode: chat.session.agentMode) { mode in
                    guard mode != chat.session.agentMode else { return }
                    if mode == .auto { asksForAuto = true } else { chat.choose(SessionChanges(mode: mode)) }
                }
                .padding(.top, 20)
                Button {
                    dismiss()
                    navigator.open(.chatChoices(chat))
                } label: {
                    LinkRowLabel(title: "More choices", note: chat.choicesSummary)
                }
                .buttonStyle(.row)
                .padding(.top, 20)
                Button("Done") { dismiss() }
                    .buttonStyle(.pill(.outlined))
                    .padding(.top, 12)
            }
        }
    }
}
